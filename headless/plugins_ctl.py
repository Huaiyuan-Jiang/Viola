"""First-class headless control of the plugins (material, gen, assets, usage, look, why, wc, cut, anim, gfx, ...) without touching core.

Each call runs the plugin's own main.py `run(args, ctx)` in a child Python, started suspended in its own kill-on-close job, with the
owner's environment (no member identity, the fake/real decision explicit, the user's folder named). The child gets its script on
stdin and its arguments inside that script, never on a long command line; it answers one JSON object. Every safety rule stays the
plugin's own: gen still checks the owner's recorded answer (store.approval) before it registers anything.

Fake mode (no real bases allowed) also keeps the plugins off real backends: material fetches no web page and runs no configured
transcriber, gen sees only the services named in CREATOR_GEN_SERVICES (never its built-in providers) and never executes a job, and
usage never asks a service live, and anim downloads none of its parts (what it renders, it renders on this computer: a hidden browser and
ffmpeg, offline, as an export does)."""
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from core.for_model.kit import MAX_WIDTH, side   # the width a plugin that makes pictures is told: the one the desk hands a member's call
from .common import (GENERIC_PLUGINS, OWN_PLUGINS, ROOT, Conflict, NotFound, assert_owner_caller, child_env, close_guard, effective_user_dir, fenced_gen_path,
                     fenced_meta_path, job_active, _withheld, linked, normalize_folder, resolve_real_mode, start_contained)

PLUGINS = ROOT / 'plugins'
GENERIC = GENERIC_PLUGINS
ALLOWED = OWN_PLUGINS + GENERIC
IN_PROJECT = ('cut', 'anim', 'gfx')   # they read and write the project's own files: never run without a folder
HANDING = ('anim', 'gfx')   # what their plugin.json hands to another plugin's command is handed here too (the desk's Desk.hand, for a member's call)
NETWORKED = ('sfx', 'fetch', 'netdisk')   # they reach a real service on every call: never in fake mode
REAP_EVERY = 30   # seconds between two looks at the background plugin work kept alive (a guard whose work ended is closed)
DRAIN_SECONDS = 5   # after a plugin child is ended, at most this long to collect what its pipes still hold
GEN_OPS = ('list', 'models', 'quote', 'submit', 'status', 'keep')
ASSET_OPS = ('scan', 'find', 'dupes', 'unused', 'info', 'note', 'roots', 'lineage')
SCRATCH = '.creator/headless/scratch'
# cut works in the members' own scratch (.creator/scratch/cut/<编号>/), so `plugin cut wait <编号>` also picks up an export a member
# started; export and wait are told to wait as long as the call may last (the plugin's own WAIT is 90 seconds, made for a member's turn),
# and an export still running when the call returns keeps its job alive (like a background transcription) until it ends.
CUT_SCRATCH = '.creator/scratch'
CUT_WAITING = ('export', 'wait')
CUT_MARGIN = 15   # seconds of a call's timeout kept back from the plugin's wait, for starting and answering
QUOTE_ID = re.compile(r'Q[0-9a-f]{10}')
QUOTE_LINE = re.compile(r'报价单 (Q[0-9a-f]{10})')
JOB_LINE = re.compile(r'已登记任务 (J[0-9a-f]{10}(?:-[A-Za-z0-9_]+)?)')
JOB_ID = re.compile(r'J[0-9a-f]{10}(?:-[A-Za-z0-9_]+)?')   # plugins/gen/store.py JOB_ID
MATERIAL_JOB = re.compile(r'material job ([\w一-鿿.-]{1,80}-[0-9a-f]{10})')   # a transcription still running in the background
MATERIAL_JOB_ID = re.compile(r'[\w一-鿿.-]{1,80}-[0-9a-f]{10}')
MAX_ARGS, MAX_ARG = 200, 20000
TIMEOUT_MAX = 2_000_000   # seconds, like a run's longest finite wait (unattended.WAIT_MAX)
JOB_MAX = 1_000_000
USER_SAID = '用户的同意只认用户在窗口（或 headless answer）里对那条问话的答复，--user-said 不算，也不传给插件。'
THERE = '这一单登记在正开着这个项目的小薇里，要由那边的成员往下交，这条命令没有执行它。'
FAKE_PLUGIN = '假底座模式下插件不连真实的服务：'
BOOT = r'''
import importlib.util, json, sys
p = json.loads(__PAYLOAD__)
real_out = sys.stdout.buffer
sys.stdout = sys.stderr   # whatever a plugin prints never breaks the one JSON answer
events = []
def emit(kind, **fields):
    events.append(dict(fields, kind=kind))
def load(name):
    folder = Path(p['plugins']) / name
    spec = importlib.util.spec_from_file_location('creator_plugin_' + name, folder / 'main.py', submodule_search_locations=[str(folder)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return spec, module
def hand(entry):   # a file this plugin wrote, given to another plugin's command (Desk.hand): only one in the folder its plugin.json names, no link on the way
    def go(name, file):
        work, rel = Path(p['ctx']['work']), Path(str(file).replace(chr(92), '/'))
        full, under = work / rel, work / entry['under'].strip('/')
        if (not str(name).strip() or rel.is_absolute() or rel.drive or '..' in rel.parts or rel.suffix.lower() not in entry['types']
                or not full.resolve().is_relative_to(under.resolve()) or full.resolve() != work.resolve() / rel or not full.is_file()):
            return '交接的文件不在约定的文件夹里，没有交出去。', 1
        out = load(entry['to'])[1].run([a.replace('{name}', str(name)).replace('{file}', rel.as_posix()) for a in entry['argv']], dict(p['ctx'], scratch=entry['scratch'], emit=emit))
        text, code = out if isinstance(out, tuple) else (str(out), 0)
        if entry['as'] == 'check_card' and code == 2 and text.startswith('{'):
            # a member is sent back once and may send the same command again to keep its words; nobody is there to be sent back here: the card is made, what differs is said with it
            text, code = json.dumps(dict(notice='differs', message=json.loads(text).get('note', '')), ensure_ascii=False), 0
        return text, code
    return go
try:
    from pathlib import Path
    spec, module = load(p['name'])
    for name, value in (p.get('set') or {}).items():   # a module setting for this one call (cut: how long export and wait wait)
        setattr(module, name, value)
    if p.get('fake'):   # no real backend in fake mode, whatever this machine has configured
        hear = sys.modules.get(spec.name + '.hear')
        if hear is not None:
            hear._source = lambda *_a, **_kw: None
        store = sys.modules.get(spec.name + '.store')
        if store is not None:
            def own_only(work=None, _orig=store.services, _store=store):
                saved = _store.HERE
                _store.HERE = Path(p['nowhere'])
                try:
                    good, bad = _orig(work)
                finally:
                    _store.HERE = saved
                return {k: v for k, v in good.items() if v.get('test_double') is True}, bad
            store.services = own_only
    out = module.run(p['args'], dict(p['ctx'], emit=emit, **{h['as']: hand(h) for h in p.get('hands') or []}))
    text, code = out if isinstance(out, tuple) else (str(out), 0)
    if p.get('desk') and any(e['kind'] == 'elsewhere' for e in events):   # the user's yes was given to another opening of the software: the one that has this project open now can tell it, and registers the job itself
        sys.path.insert(0, str(Path(p['plugins']).parent))
        from core.desk import project
        try:
            there = project.hand(p['ctx']['work'], [p['name'], *p['args']])
        except project.No:
            there = None
        if there and there['code'] == 0:
            text, code = there['text'], 0
            events.append(dict(kind='handed'))
    result = dict(text=str(text), code=int(code), events=events)
except BaseException as error:
    result = dict(error=type(error).__name__, events=events)
real_out.write(json.dumps(result, ensure_ascii=False, default=str).encode('utf-8'))
'''


def clean_args(argv):
    if not isinstance(argv, (list, tuple)) or len(argv) > MAX_ARGS or not all(isinstance(a, str) and len(a) <= MAX_ARG and '\x00' not in a for a in argv):
        raise ValueError('插件参数要写成字符串列表（最多 200 个，每个最多 20000 字）。')
    return list(argv)


def _user_said(arg):
    """--user-said in any spelling argparse would take: whole, with '=', or any unambiguous prefix (--u, --us, --user, ...)."""
    name = arg.split('=', 1)[0]
    return name.startswith('--u') and '--user-said'.startswith(name)


class PluginsController:
    """env_for(folder or None) gives the child environment for a project (the engine passes its sessions' own); without one, the
    environment is built from this process with the given user folder and fake/real decision."""

    def __init__(self, env_for=None, real=None, user_dir=None, key=''):
        self.spend_key = key   # as a desk hands it to a plugin that costs money (core/desk/priced.py): how it tells the user's own yes
        self.real = resolve_real_mode(real)
        self.user_dir = effective_user_dir(user_dir)
        self.env_for = env_for
        self.kept = []       # guards of material calls whose background transcription still runs; never outlive this controller
        self._active = {}    # id -> [process, guard] of every plugin child running now
        self._lock = threading.Lock()
        self._closed = False
        self._reaper = None  # the thread that closes kept guards once their background work ended (runs while any are kept)
        self._wake = threading.Event()

    def _env(self, folder, user_dir=None, extra=None):
        base = self.env_for(folder) if self.env_for else child_env(self.real, dict(CREATOR_USER_DIR=str(self.user_dir)))
        env = dict(base)
        if user_dir:
            env['CREATOR_USER_DIR'] = str(effective_user_dir(user_dir))
        env.setdefault('CREATOR_USER_DIR', str(self.user_dir))
        env.update({k: str(v) for k, v in (extra or {}).items() if not _withheld(k, self.real)})
        return env

    def _prune(self):
        """Close the kept guards whose background work has ended (called with the lock held)."""
        for guard in [g for g in self.kept if not job_active(g)]:
            self.kept.remove(guard)
            close_guard(guard)

    def _reap_loop(self):
        """While anything is kept: every REAP_EVERY seconds, close the guards whose work ended (a server left idle never keeps them)."""
        while True:
            self._wake.wait(REAP_EVERY)
            self._wake.clear()
            with self._lock:
                if self._closed:
                    return
                self._prune()
                if not self.kept:
                    self._reaper = None
                    return

    def _child(self, argv, env, timeout, script=None, keep=None):
        """(exit code, stdout, stderr). keep(stdout) says whether the call left background work that must outlive it. On a timeout
        the child's whole job (or process group) is ended first, then its pipes are drained for at most DRAIN_SECONDS."""
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not 0 < timeout <= TIMEOUT_MAX:   # a wait past ~49 days overflows Windows' wait
            raise ValueError(f'timeout 要是 1 到 {TIMEOUT_MAX} 之间的秒数。')
        with self._lock:
            if self._closed:
                raise Conflict('无头引擎已经关了。')
            self._prune()
            proc, guard = start_contained(argv, cwd=str(ROOT), stdin=subprocess.PIPE if script else subprocess.DEVNULL,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            entry = [proc, guard]
            self._active[id(entry)] = entry
        try:
            out, err = proc.communicate(script.encode('utf-8') if script else None, timeout=timeout)
        except subprocess.TimeoutExpired:
            self._end(entry)
            raise TimeoutError(f'插件 {timeout} 秒没做完，已经停掉。') from None
        except BaseException:
            self._end(entry)
            raise
        self._release(entry, bool(keep and keep(out)))
        return proc.returncode, out, err

    def _end(self, entry):
        """End a plugin child and everything it started, then collect its pipes with a bound (a grandchild holding them cannot hang)."""
        with self._lock:
            mine = self._active.pop(id(entry), None) is not None
        proc, guard = entry
        if mine:
            close_guard(guard)
        try:
            proc.kill()
        except OSError:
            pass
        try:
            proc.communicate(timeout=DRAIN_SECONDS)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass

    def _release(self, entry, hold):
        with self._lock:
            mine = self._active.pop(id(entry), None) is not None   # gone: close() already ended it and closed its guard
            if not mine:
                return
            guard = entry[1]
            if hold and guard and not self._closed and job_active(guard):
                self.kept.append(guard)
                if self._reaper is None:
                    self._reaper = threading.Thread(target=self._reap_loop, name='headless-plugin-reaper', daemon=True)
                    self._reaper.start()
            else:
                close_guard(guard)   # kill-on-close: nothing the call started outlives it

    def try_close(self, force=False, refuse=False):
        """One step under the lock: the plugin work still running (children and kept background work). When `refuse`, or when there
        is such work and not `force`, nothing changes and that work is returned; otherwise no new call is taken from now on ([])."""
        with self._lock:
            self._prune()
            work = [f'插件在跑：{len(self._active)} 个'] if self._active else []
            work += [f'插件后台工作：{len(self.kept)} 个'] if self.kept else []
            if refuse or (work and not force):
                return work
            self._closed = True
            return []

    def call(self, name, folder, argv, user_dir=None, timeout=120, extra_env=None, more=None):
        """{"ok", "exit_code", "plugin", "text", "events"} for one plugin command in `folder` (None: the user's folder, for usage). `more` goes into its ctx."""
        assert_owner_caller()
        if name not in ALLOWED:
            raise ValueError('不认识的插件：只能用 ' + '、'.join(ALLOWED) + '。')
        here = PLUGINS / name
        if linked(here) or not (here / 'main.py').is_file() or linked(here / 'main.py'):
            raise NotFound(f'插件 {name} 不在。')
        args = clean_args(argv)
        if name in NETWORKED and not self.real:
            raise ValueError(FAKE_PLUGIN + f'{name} 每次都要连真实的服务，假底座模式下不跑。')
        work = normalize_folder(folder) if folder is not None else effective_user_dir(user_dir) if user_dir else self.user_dir
        cut = name == 'cut'
        if cut and folder is None:
            raise ValueError('跑剪辑插件 cut 时没有传 folder。剪辑要读写项目时间线，请在请求里加上 folder，填项目文件夹路径。')   # shown to the user word for word
        if name in IN_PROJECT and folder is None:
            raise ValueError(f'跑插件 {name} 时没有传 folder。它要读写项目里的文件，请在请求里加上 folder，填项目文件夹路径。')
        if name == 'anim' and not self.real and any(a.split('=', 1)[0].startswith('--d') and '--download'.startswith(a.split('=', 1)[0]) for a in args):
            raise ValueError(FAKE_PLUGIN + '不能下载动画工具，使用 --download 需要真底座模式。')
        if folder is not None:
            fenced_meta_path(work, *(('scratch',) if cut else ('headless', 'scratch')))
            if name == 'anim':   # what it renders is put on the timeline by cut, in cut's own scratch
                fenced_meta_path(work, 'scratch')
        payload = dict(plugins=str(PLUGINS), name=name, args=args, ctx=dict(work=str(work), scratch=CUT_SCRATCH if cut else SCRATCH, max_width=MAX_WIDTH),
                       fake=not self.real, nowhere=str(ROOT / '.headless-fake-only'))
        payload['ctx'].update(more or {})
        if name == 'gen':
            payload['ctx'].update(spend_key=self.spend_key, outside=True)
            payload['desk'] = self.real   # a call in fake mode never reaches a window that may work for real
        if name == 'anim':   # no `later` here to hand a render over to: it is waited for to its end, and a call out of time ends it with everything it started
            payload['ctx']['wait_s'] = TIMEOUT_MAX
        if name in HANDING:
            payload['hands'] = [dict(h, scratch=CUT_SCRATCH if h['to'] == 'cut' else SCRATCH) for h in json.loads((here / 'plugin.json').read_text(encoding='utf-8')).get('hands') or []
                                if h.get('to') in ALLOWED and (PLUGINS / h['to'] / 'main.py').is_file()]
        if cut and args[:1] and args[0] in CUT_WAITING:
            # the plugin's own wait, and the time the whole call answers by (starting an export can take long on a slow computer)
            payload['set'] = dict(WAIT=max(5, int(timeout) - CUT_MARGIN), CALL_END=time.time() + max(5, timeout - CUT_MARGIN))
        since = time.time()
        script = BOOT.replace('__PAYLOAD__', repr(json.dumps(payload, ensure_ascii=False)))
        env = self._env(str(work) if folder is not None else None, user_dir, extra_env)
        if name == 'usage':   # nobody else's key gets into the process that reads quotas
            keep = {'DEEPSEEK_API_KEY', *json.loads((here / 'env.json').read_text(encoding='utf-8'))['keep']}
            env = {k: v for k, v in env.items() if k.upper() in keep}
        if cut:   # this call answers within `timeout` (WAIT above): never the queue's hold until the export ends (plugins/cut/main.py holds_slot)
            env['CREATOR_CUT_HOLD'] = '0'
        if not self.real:
            env['CREATOR_GEN_FAKE'] = '1'   # gen's own I/O boundary: only services marked as test doubles, in any spelling of the call
        keep = (lambda out: _pending_material(out)) if name == 'material' else (lambda out: _pending_cut(out)) if name == 'cut' else None
        code, out, err = self._child([sys.executable, '-B', '-'], env, timeout, script, keep=keep)
        try:
            got = json.loads(out.decode('utf-8'))
        except ValueError:
            raise RuntimeError(f'插件 {name} 异常结束（退出码 {code}）。') from None
        if 'error' in got:
            raise RuntimeError(f'插件 {name} 出错了（{str(got["error"])[:80]}）。')
        text = got['text'] if folder is None else side('sent', name, args, str(work), since, got['text'], top=env['CREATOR_USER_DIR'], other=got['text'])   # as the desk's own calls (core/for_model/kit.py run_plugin)
        return dict(ok=got['code'] == 0, exit_code=got['code'], plugin=name, text=text, events=got.get('events') or [])

    def material(self, folder, argv, mode=None, user_dir=None, timeout=180):
        args = clean_args(argv)
        if not args:
            raise ValueError('material 后面要写文件、网址、sources 或 job 编号。')
        if not self.real:
            if args[0] == 'sources':
                raise ValueError(FAKE_PLUGIN + '不查这台电脑上的转写来源。')
            if any(re.match(r'\s*https?://', a, re.I) for a in args):
                raise ValueError(FAKE_PLUGIN + '不取网页。')
        if mode is not None:
            if mode not in ('timed', 'text'):
                raise ValueError('转写只有 timed（带时间）和 text（纯文字）两种。')
            if not any(a == '--mode' or a.startswith('--mode=') for a in args):
                args += ['--mode', mode]
        return self.call('material', folder, args, user_dir, timeout)

    def gen(self, folder, argv, user_dir=None, execute=False, wait_timeout=180):
        args = clean_args(argv)
        if not args or args[0] not in GEN_OPS:
            raise ValueError('gen 只认 ' + '、'.join(GEN_OPS) + '。')
        if any(_user_said(a) for a in args):
            raise ValueError(USER_SAID)
        if args[0] == 'submit' and not (len(args) in (2, 3) and QUOTE_ID.fullmatch(args[1]) and args[2:] in ([], ['--again'])):
            raise ValueError('gen submit 只认：submit <报价单号> [--again]。' + USER_SAID)
        if execute and not self.real:
            raise ValueError(FAKE_PLUGIN + '不执行生成任务（--execute 要真底座模式）。')
        root = normalize_folder(folder)
        out = self.call('gen', root, args, user_dir, timeout=max(30, min(int(wait_timeout), 600)))
        if args[0] == 'quote' and out['ok']:
            found = QUOTE_LINE.search(out['text'])
            quote = self.read_quote(root, found.group(1)) if found else None
            within = '在用户写的免问范围内' in out['text']
            out.update(quote_id=found.group(1) if found else None, quote=quote, within_limits=within, requires_owner_approval=not within)
        if args[0] == 'submit':
            job = JOB_LINE.search(out['text']) if out['ok'] else None
            job_id = job.group(1) if job and JOB_ID.fullmatch(job.group(1)) else None
            rel = f'生成/.gen/jobs/{job_id}.json' if job_id else None
            out.update(job_id=job_id, job_file=rel, submitted=dict(ok=bool(out['ok'] and job_id), exit_code=out['exit_code']),
                       executed=dict(ok=False, exit_code=None, ran=False))
            there = any(e.get('kind') == 'handed' for e in out['events'])
            if there:
                out['text'] += '\n' + THERE
            if execute:
                if there:
                    out.update(ok=False, executed=dict(ok=False, exit_code=None, ran=False, why=THERE))
                elif not job_id:
                    out.update(ok=False, executed=dict(ok=False, exit_code=None, ran=False, why='gen 没有给出任务号，没有执行。'))
                else:
                    done = self.execute_gen(root, job_id, user_dir, wait_timeout)
                    out.update(job_result=done, executed=dict(ok=bool(done.get('ok')), exit_code=done.get('exit_code'), ran=True,
                                                              state=done.get('state')), ok=bool(done.get('ok')))
        return out

    def read_quote(self, root, qid):
        """The project's copy of a quote, as data (never trusted for approval: gen keeps its own copy in the user's folder)."""
        if not QUOTE_ID.fullmatch(str(qid or '')):
            return None
        try:
            path = fenced_gen_path(root, '.gen', 'quotes', f'{qid}.json')
        except ValueError:
            return None
        data = _bounded_json(path, JOB_MAX)
        if not isinstance(data, dict) or data.get('id') != qid:
            return None
        keep = ('id', 'service', 'title', 'model', 'kind', 'prompt', 'params', 'price', 'unit', 'at')
        return {k: data.get(k) for k in keep} | dict(refs=[Path(r.get('path', '')).name for r in data.get('refs') or [] if isinstance(r, dict)])

    def execute_gen(self, root, job_id, user_dir=None, timeout=180):
        """Send the job gen registered (after the owner's real approval) through gen's own waiter, as `later @gen` would. The job
        file comes from the verified job id alone, fenced inside the project's 生成 folder before and after the waiter runs."""
        assert_owner_caller()
        if not self.real:
            raise ValueError(FAKE_PLUGIN + '不执行生成任务（要真底座模式）。')
        if not JOB_ID.fullmatch(str(job_id or '')):
            raise ValueError('任务号不是 gen 给的样子。')
        parts = ('.gen', 'jobs', f'{job_id}.json')
        before = _bounded_json(fenced_gen_path(root, *parts), JOB_MAX)
        if not isinstance(before, dict) or before.get('id') not in (None, job_id):
            return dict(ok=False, exit_code=None, text='找不到 gen 登记的这个任务。', state=None, files=None)
        waiter = PLUGINS / 'gen' / 'wait.py'
        code, out, err = self._child([sys.executable, '-B', str(waiter), str(root), '生成/' + '/'.join(parts)],
                                     dict(self._env(str(root), user_dir), **(dict(CREATOR_SPEND_KEY=self.spend_key) if self.spend_key else {})),
                                     max(5, int(timeout)))
        text = out.decode('utf-8', 'replace').strip()[-4000:]
        try:
            job = _bounded_json(fenced_gen_path(root, *parts), JOB_MAX)
        except ValueError:
            job = None
        verified = isinstance(job, dict) and job.get('id') == job_id   # the final word comes from the job record itself, its id checked
        state = job.get('state') if verified else None
        why = '' if verified else '任务记录不见了、读不出来或编号对不上，不能确认做成。'
        if verified and state != 'done':
            why = f'任务的最后状态是 {state}，不是做完。'
        return dict(ok=code == 0 and verified and state == 'done', exit_code=code, text=text, state=state, files=job.get('files') if verified else None,
                    verified=verified, why=why)

    def assets(self, folder, argv, user_dir=None, timeout=180):
        args = clean_args(argv)
        if not args or args[0] not in ASSET_OPS:
            raise ValueError('assets 只认 ' + '、'.join(ASSET_OPS) + '。')
        out = self.call('assets', folder, args, user_dir, timeout)
        if args[0] == 'lineage' and '--json' in args and out['ok']:
            try:
                out['data'] = json.loads(out['text'])
            except ValueError:
                out['data'] = None
        return out

    def usage(self, argv, user_dir=None, timeout=120):
        args = clean_args(argv)
        if not args or args[0] not in ('status', 'advise', 'session'):
            raise ValueError('usage 只认 status、advise、session。')
        if not self.real and any(a.split('=', 1)[0] in ('--live', '--liv', '--li', '--l') for a in args):
            raise ValueError(FAKE_PLUGIN + '不在线查询额度（--live 要真底座模式）。')
        out = self.call('usage', None, args, user_dir, timeout, more=dict(may='*'))   # asked for by the owner here: the window's answer about looking is for the window
        try:
            out['data'] = json.loads(out['text'])
        except ValueError:
            out['data'] = None
        return out

    def run_generic(self, plugin_name, folder, argv, user_dir=None, timeout=120):
        if plugin_name not in GENERIC:
            raise ValueError('这里只能跑 ' + '、'.join(GENERIC) + '；素材、生成、素材索引、额度各有自己的命令。')
        return self.call(plugin_name, folder, argv, user_dir, timeout)

    def close(self):
        """Refuse new calls, then end every plugin child still running and every kept background job."""
        with self._lock:
            self._closed = True
            active, self._active = list(self._active.values()), {}
            kept, self.kept = list(self.kept), []
        self._wake.set()
        for proc, guard in active:
            close_guard(guard)
            try:
                proc.kill()
            except OSError:
                pass
            try:
                proc.wait(10)
            except (OSError, subprocess.TimeoutExpired):
                pass
        for guard in kept:
            close_guard(guard)


CUT_RUNNING = re.compile(r'还在出片（编号 [0-9a-f]{8}')   # plugins/cut/main.py wait(): an export that goes on after the call returned


def _pending_cut(out):
    """Whether a cut answer says its export is still running (it then names the export's number)."""
    try:
        got = json.loads(out.decode('utf-8'))
    except ValueError:
        return False
    return isinstance(got, dict) and 'error' not in got and got.get('code') == 0 and bool(CUT_RUNNING.search(str(got.get('text') or '')))


def _pending_material(out):
    """Whether a material answer handed back a job number for a transcription still running. Only a structured job number counts:
    the answer names one, or a transcribing event carries one."""
    try:
        got = json.loads(out.decode('utf-8'))
    except ValueError:
        return False
    if not isinstance(got, dict) or 'error' in got:
        return False
    named = bool(MATERIAL_JOB.search(str(got.get('text') or '')))
    return named or any(isinstance(e, dict) and e.get('kind') == 'transcribing' and isinstance(e.get('job'), str) and MATERIAL_JOB_ID.fullmatch(e['job'])
                        for e in got.get('events') or [])


def _bounded_json(path, limit):
    """JSON from a file that is no link and at most `limit` bytes (what was actually read, not only the size it had when opened);
    None otherwise."""
    try:
        if linked(path):
            return None
        with open(path, 'rb') as f:
            st = os.fstat(f.fileno())
            if not os.path.samestat(st, os.lstat(path)) or st.st_size > limit:
                return None
            data = f.read(limit + 1)
        if len(data) > limit:
            return None
        return json.loads(data.decode('utf-8-sig'))
    except (OSError, ValueError):
        return None
