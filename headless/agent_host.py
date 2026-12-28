"""接入后台: the one background service every other AI program's entry (headless/mcp.py) talks to.

Why a service of its own and not the MCP process itself: an MCP server lives only as long as the program that started it (a closed
Codex window, a cancelled tool call), and headless stops the work it started when it ends. The work is the user's, so it runs here,
started detached (not under the host's job), and the entries only hand words over and read.

Same project in the window: a project the window has open is the window's; asked to change it, this service answers at once that it is
open in the window (headless/mcp.py LOCK_HELD_SAID), it never waits for it. When the window opens one this service holds
(shell/agent_letgo.py -> /v1/agent/let-go): idle, it is let go; with work going, the work is stopped here, the project let go, and the
window carries it on (HANDOVER) where the user is looking. Reads never take the lock.

It ends by itself after IDLE_EXIT seconds with nothing open and nothing asked. Its state file (address and token) sits in the window's
own folder, which members' fence keeps them out of (core/gate/facts.py shell_dirs)."""
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from . import link
from .common import (LOCK_HELD, MEMBER_KEYS, NEVER_PASSED, ROOT, SECRET_PREFIX, Conflict, fenced_meta_path, folder_key, normalize_folder,
                     resolve_real_mode)
from .engine import _ib
from .server import HeadlessServer, state_file_owner

STATE_FILE = '接入后台.json'
IDLE_EXIT = 600.0
TICK = 3.0
SESSION_IDLE = 60.0   # a project this service opened and nobody used for this long is closed, so its lock is free again
HANDOVER_WAIT = 30.0   # shell/agent_letgo.py WAIT covers this plus engine.CLOSE_WAIT
YIELD_GRACE = 30.0   # after letting a project go to the window: requests to change it are refused while the window takes it
# requests that change a project or start work in it: refused while another process (the window) holds it. Reads, and plugins such as
# export (which run beside whoever holds it), are not.
WRITES = {('POST', '/v1/projects/' + x) for x in ('open', 'ask', 'tell', 'answer', 'cancel', 'resume', 'waive', 'run', 'answer_and_run',
                                                  'rules', 'rename')} | {('POST', '/v1/seats/' + x) for x in ('add', 'set', 'remove')} | {
    ('POST', '/v1/presets/apply')}
_URL = re.compile(r'^http://127\.0\.0\.1:([1-9]\d{0,4})$')
HANDOVER = link.HANDOVER
# what never goes from the host program (Codex, Claude Code, …) into this service: keys the window hands its own children only
HOST_ONLY = ('CREATOR_WINDOW_RELAY', 'CREATOR_WINDOW_RELAY_TOKEN', 'CREATOR_WINDOW_KEY', 'CREATOR_SPEND_KEY', 'CREATOR_USERS_OWN', 'CREATOR_BROWSER')
# where the user's things are: taken from the caller (a test's fake home stays fake), everything else from the user's own environment
PLACES = ('APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'HOME', 'HOMEDRIVE', 'HOMEPATH', 'TEMP', 'TMP', 'XDG_DATA_HOME', 'XDG_CONFIG_HOME')
# when the user's own environment cannot be had (elsewhere than Windows, or the call fails): only these of the host's, never all of it
BASIC = ('PATH', 'PATHEXT', 'SystemRoot', 'SYSTEMROOT', 'windir', 'WINDIR', 'ComSpec', 'COMSPEC', 'SystemDrive', 'SYSTEMDRIVE', 'OS',
         'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS', 'USERNAME', 'USERDOMAIN', 'LANG', 'LC_ALL', 'LC_CTYPE', 'SHELL', 'USER', 'LOGNAME')
if sys.platform == 'darwin':   # 苹果没有「重新登录时的环境」可问：临时文件夹和代理照起它的那个程序的，不然成员在要代理的网络里连不上
    PLACES += ('TMPDIR',)
    BASIC += tuple(k for name in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY') for k in (name, name.lower()))
ATTACHED = '接入后台.随宿主'   # next to the state file: the service could not leave the host program's job (it ends with that program)


def window_dir(env=None):
    """The window's own folder (shell/main.cjs userData): CREATOR_USER_DATA when a check gives one, else where remote/auth.py looks."""
    env = os.environ if env is None else env
    if env.get('CREATOR_USER_DATA'):
        return Path(env['CREATOR_USER_DATA'])
    from remote.auth import state_dir
    return state_dir()


def state_path(env=None):
    return window_dir(env) / STATE_FILE


REFUSED, RECEIPTS_KEPT = ('blocked', 'cancelled'), 50


class AgentHost:
    def __init__(self, real, user_dir=None, state_file=None, idle_exit=IDLE_EXIT):
        self.server = HeadlessServer(state_file=state_file or state_path(), real=real, user_dir=user_dir)
        self.engine = self.server.engine
        self.server.pre_route = self.route
        self.idle_exit = idle_exit
        self.last = time.monotonic()
        self.yielded = {}   # folder key -> when it was let go to the window
        self.receipts = {}   # 项目 -> {编号: 回执}，每次交话各记一份，新的在后
        self.said = {}   # 编号 -> 这句话、给谁的和交出去时项目记录写到哪了（只在这里用，不回给人）
        self.read_off = set()   # 回执是照项目记录认的那几句：真的回执来了以它为准
        self._ticker = threading.Thread(target=self._tick, name='agent-host-tick', daemon=True)

    def serve_forever(self):
        self._ticker.start()
        self.server.serve_forever()

    def start(self):   # tests
        self.server.start()
        self._ticker.start()
        return self

    def route(self, method, path, params, usual):
        self.last = time.monotonic()
        if path == '/v1/agent/let-go' and method == 'POST':
            return self.let_go(params.get('folder'), params.get('take') is True)
        if path == '/v1/agent/hello':
            return dict(ok=True, version=link.version(), root=str(ROOT), mode='real' if self.engine.real else 'fake')
        if path == '/v1/agent/retire' and method == 'POST':   # another version of the software wants to serve: only when nothing is going
            self.close_idle(0)
            if self.engine.list_sessions() or self.engine.busy_any() or self.engine.plugins.try_close(refuse=True):
                return dict(ok=True, retiring=False)
            self.server.shutdown_async(stop_jobs=False)
            return dict(ok=True, retiring=True)
        if path == '/v1/agent/telemetry' and method == 'POST':   # 接进来的那个 AI 的配置里写了 --telemetry off（headless/mcp.py）：这个后台从现在起到退出都不记不发
            if params.get('on') is False:
                self.engine.telemetry = False
                _ib.telemetry.mute()
            return dict(ok=True, telemetry='on' if self.engine.telemetry else 'off')
        if path == '/v1/agent/held':   # headless/mcp.py asks before writing into a project itself (xiaowei_add_files)
            return dict(ok=True, held=self.held_elsewhere(params.get('folder')))
        if path == '/v1/agent/asked':
            return self._asked(params.get('folder'), params.get('run'))
        if (method, path) in WRITES and self.held_elsewhere(params.get('folder')):
            raise ValueError(LOCK_HELD)
        if method == 'POST' and link.only_user(params.get('text')):   # another program's words are kept as the user's: a plugin would take these for the user's own yes
            raise ValueError(link.ONLY_USER)
        if (method, path) == ('POST', '/v1/projects/cancel'):   # that program stops it itself (headless/mcp.py xiaowei_stop); marked first: a window opening now must not carry it on
            try:
                link.mark(normalize_folder(params.get('folder')), 'stop', jobs=self._jobs(params.get('folder')))
            except OSError:   # no room, no right to write: stopped all the same
                pass
        if method == 'POST' and path in ('/v1/projects/ask', '/v1/projects/answer'):
            key = self._key(params.get('folder'))
            whom = dict(to=params.get('to') or 'viola') if path.endswith('/ask') else dict(question=params.get('question'))
            before, said = self._last_job(params.get('folder')), _ib.said_at(key, params.get('text'), **whom) if key else None
            got = usual()
            sent, run = self.receipts.setdefault(key, {}), got.get('run') or uuid.uuid4().hex
            self.said[run] = said and (*said[:4], got.get('run') or '')
            sent[run] = dict({k: got[k] for k in ('status', 'run', 'why') if k in got},
                                                            **({'after': before} if path.endswith('/ask') else {}))   # 这句话以前最新的是第几件活，后面的才算它的
            for old in list(sent)[:-RECEIPTS_KEPT]:
                sent.pop(old, None)
                self.said.pop(old, None)
                self.read_off.discard(old)
            return got
        return usual()

    def _asked(self, folder, run=None):
        """receipt：带编号就是那一次的回执，没有这次的记录是 {}；不带编号是最近一句没被拒收的。
        refused：比它更晚、被拒收的那一句。拒收的一句从来不顶掉前面那句的回执。"""
        sent = self._late(folder)
        rows = list(sent.values())
        taken = [x for x in rows if x.get('status') not in REFUSED]
        got = (sent.get(run) if run else taken[-1] if taken else None) or {}
        refused = {} if run or not rows or rows[-1].get('status') not in REFUSED else rows[-1]
        return dict(ok=True, after_job=got.get('after'), receipt=got, refused=refused)

    def _late(self, folder):
        """这个项目的回执，晚到的先收进来。核心那边的随项目收起来就没了，所以收起以前也要来一次；哪边都没有的，看项目记录：
        这句话已经交到某件活手里，就是收下了，别的话开出来的活不算。"""
        key = self._key(folder)
        sent = self.receipts.get(key) or {}
        if waiting := [r for r, x in list(sent.items()) if x.get('status') == 'pending' or r in self.read_off]:
            got = self.engine._read(folder, lambda b: {r: b.sends.get(r) for r in waiting})
            for r in waiting:
                if late := got.get(r):
                    self.read_off.discard(r)
                elif late := _ib.in_record(key, self.said.get(r)):
                    self.read_off.add(r)
                sent[r].update(late or {})
        return sent

    def _keep(self, folder):
        try:
            self._late(folder)
        except Exception:   # 收不到的，以后还能照项目记录认
            pass

    @staticmethod
    def _key(folder):
        try:
            return folder_key(normalize_folder(folder)) if isinstance(folder, str) and folder.strip() else None
        except (OSError, ValueError):
            return None

    def _last_job(self, folder):
        try:
            last = ((self.engine.state(folder) or {}).get('project') or {}).get('last') or {}
        except Exception:
            return 0
        return last.get('job') if type(last.get('job')) is int else 0

    def _jobs(self, folder):
        """The numbers of the work going (or waiting for an answer) in this project now."""
        try:
            return [s['job'] for s in (self.engine.state(str(folder)) or {}).get('seats') or [] if s.get('code') != 'idle' and type(s.get('job')) is int]
        except Exception:
            return []

    def _stopped_for_the_user(self, folder, jobs):
        """Whether core's own record says this work was stopped for the user (by them, or by that program: xiaowei_stop) before the software's stop
        reached it: core keeps the first. So a mark that could not be written never gets stopped work carried on."""
        try:
            ends = [s.get('last') or {} for s in (self.engine.state(str(folder)) or {}).get('seats') or []]
        except Exception:
            return False
        return any(e.get('job') in jobs and e.get('status') == 'cancelled' and e.get('why') == link.YOU_STOPPED for e in ends)

    def held_elsewhere(self, folder):
        """Whether another process (the window) holds this project now, or it was just let go to the window (YIELD_GRACE)."""
        key = self._key(folder)
        if key is None:
            return False
        at = self.yielded.get(key)
        if at is not None and time.monotonic() - at < YIELD_GRACE:
            return True
        self.yielded.pop(key, None)
        if self.engine.is_open(folder) or key in self.engine._opening:   # this service has it, or is opening it right now
            return False
        return lock_held(folder)

    def let_go(self, folder, take):
        """The window wants this project. Idle here: closed, so the window takes the lock. Work going here and `take`: stopped, then
        closed; the window says HANDOVER to carry it on, unless that program has just stopped it itself. released=False only when it is
        busy and the window did not ask to take it."""
        if not isinstance(folder, str) or not folder.strip():
            raise ValueError('缺少项目文件夹。')
        target = normalize_folder(folder)
        key = folder_key(target)
        who = source_label(target)
        with self.engine._registry_cv:   # opening here right now: wait until it is registered, so it is closed below, not missed
            end = time.monotonic() + HANDOVER_WAIT
            while key in self.engine._opening and time.monotonic() < end:
                self.engine._registry_cv.wait(0.3)
            if key in self.engine._opening:   # still opening (it holds the lock): never said to be let go
                return dict(ok=True, released=False, busy=True, who=who)
            if not self.engine.is_open(str(target)):
                self.yielded[key] = time.monotonic()
                return dict(ok=True, released=True, who=who)
        busy, jobs = self.engine.busy(str(target))['busy'], self._jobs(target)
        if busy and not take:
            return dict(ok=True, released=False, busy=True, who=who)
        if busy:
            try:
                # the software moves it: not told as stopped by the user. Stopped by that program just now: a stop for the user, so nothing scheduled takes it up again
                self.engine.cancel(str(target), '', 'owner' if link.stopped(link.marks(target), jobs) else 'desk')
            except Exception:
                pass
            end = time.monotonic() + HANDOVER_WAIT
            while self.engine.busy(str(target))['busy'] and time.monotonic() < end:
                time.sleep(0.3)
        halted = busy and self._stopped_for_the_user(target, jobs)
        self._keep(folder)
        try:
            self.engine.close_project(str(target), stop_jobs=True)
        except Conflict:
            return dict(ok=True, released=False, busy=True, who=who)
        with self.engine._registry_cv:
            released = not self.engine.is_open(str(target)) and key not in self.engine._opening
            if released:
                self.yielded[key] = time.monotonic()
        carry = busy and released and not halted and not link.stopped(link.marks(target), jobs)
        if carry:
            try:
                link.mark(target, 'move', jobs=jobs)   # before the window looks whether the user stopped them (link.called_off)
            except OSError:
                pass   # only for how the stop is shown, and for a stop on the home page at this very moment
        return dict(ok=True, released=released, who=who, carry_on=HANDOVER if carry else None)

    def _tick(self):
        """Projects idle for SESSION_IDLE are closed (their lock freed for the command line, timers, another service). With nothing
        open, no plugin work (an export) still running and nothing asked for IDLE_EXIT seconds, this service ends."""
        while not self.server.stopping.wait(TICK):
            try:
                self.close_idle()
                if (not self.engine.list_sessions() and not self.engine.busy_any() and self.server.httpd.active == 0
                        and not self.engine.plugins.try_close(refuse=True) and time.monotonic() - self.last > self.idle_exit):
                    self.server.shutdown_async(stop_jobs=False)
                    return
            except Exception:   # a closing engine: try again next tick, stop when told
                continue

    def close_idle(self, idle=None):
        idle = SESSION_IDLE if idle is None else idle
        for s in self.engine.list_sessions():
            folder = s.get('folder')
            if not isinstance(folder, str) or time.time() - (s.get('last_active_t') or 0) < idle:
                continue
            try:
                if self.engine.busy(folder)['busy'] or self.engine.listening(folder_key(normalize_folder(folder))):
                    continue
                self._keep(folder)
                self.engine.close_project(folder, only_if_auto=True)
            except Exception:   # still in use: next tick
                continue


def lock_held(folder):
    """Whether some process (the window, this service) has this project open: its lock is taken. Only tried, never kept."""
    try:
        lock = fenced_meta_path(normalize_folder(folder), 'shell', 'owner.lock')
    except (OSError, ValueError):
        return False
    if not lock.is_file():
        return False
    try:
        handle = open(lock, 'r+b')
    except OSError:
        return False
    try:
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(handle, fcntl.LOCK_UN)
        return False
    finally:
        handle.close()


def source_label(folder):
    key = folder_key(normalize_folder(folder))
    for got in link.registered():
        try:
            if folder_key(normalize_folder(got['folder'])) == key:
                return got.get('label')
        except (OSError, ValueError):
            continue
    return None


# ---- the entry's side: find the service, start it when it is not there --------------------------------------------------

def running(path=None):
    """{base_url, token, mode} of the service that runs now, or None."""
    path = Path(path) if path else state_path()
    pid, alive = state_file_owner(path)
    if not alive:
        return None
    try:
        got = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    ok = isinstance(got, dict) and local_url(got.get('base_url')) and isinstance(got.get('token'), str)
    return got if ok else None


def local_url(url):
    """Only this machine's loopback address with a port that can be one."""
    got = _URL.match(url) if isinstance(url, str) else None
    return bool(got) and int(got.group(1)) <= 65535


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):   # the service never redirects: anything that does is not it, the token stays here
        return None


def _ask(got, method, path, body=None, timeout=10.0):
    req = urllib.request.Request(got['base_url'] + path, data=json.dumps(body or {}).encode('utf-8') if method == 'POST' else None,
                                 method=method, headers={'Authorization': 'Bearer ' + got['token'], 'Content-Type': 'application/json'})
    with urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect).open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode('utf-8') or '{}')


def _number(text):
    try:
        return tuple(int(x) for x in str(text).split('.'))
    except ValueError:
        return ()


def _replaces(hello):
    """Whether this copy should serve instead of the one that answered `hello`: the entry points at this copy (the window of the copy
    the user opens last writes it), or, with no entry yet (run from the source), this copy is newer. An older copy never pushes the
    current one out (its MCP processes live on until their host closes them)."""
    if hello.get('version') == link.version() and hello.get('root') == str(ROOT):
        return False
    pointed = link.read_pointer().get('root')
    if pointed:
        return os.path.normcase(os.path.abspath(pointed)) == os.path.normcase(str(ROOT))
    return _number(link.version()) > _number(hello.get('version'))


def _retired(got):
    """The running service is of another copy of the software that this one replaces (_replaces): asked to end when idle, waited for.
    True when it has ended. One with work going stays and serves; the next call asks again. A service of a copy from before retiring
    existed is ended only when it has no project open."""
    try:
        if not _replaces(_ask(got, 'GET', '/v1/agent/hello')):
            return False
        try:
            if not _ask(got, 'POST', '/v1/agent/retire').get('retiring'):
                return False
        except urllib.error.HTTPError as error:
            if error.code != 404 or _ask(got, 'GET', '/v1/projects').get('sessions'):
                return False
            _ask(got, 'POST', '/v1/shutdown', dict(stop_jobs=False))
    except (OSError, ValueError):
        return False
    end = time.monotonic() + 15
    while running() and time.monotonic() < end:
        time.sleep(0.2)
    return running() is None


def _mode_checked(got, real):
    """The service only when it runs in the mode wanted here (fake members only, or the user's real ones)."""
    if got.get('mode') not in ('real', 'fake') or (got['mode'] == 'real') != real:
        now, want = ('真成员' if got.get('mode') == 'real' else '假成员'), ('真成员' if real else '假成员')
        raise ValueError(f'小薇的后台正在用{now}运行，这次要的是{want}，没有交给它。等它闲下来自己退出（最多 10 分钟）再试。')
    return got


def connect(wait=25.0, env=None):
    """The running service, started first when none runs. ValueError in plain words when it does not come up, or when the one that
    runs is in the other mode (fake members only / the user's real ones) than this call wants."""
    env = os.environ if env is None else env
    real = resolve_real_mode(None, env, default_real=True)
    got = running()
    if got:
        _mode_checked(got, real)   # before anything is sent to it
        if not _retired(got):
            return got
        got = running()   # it was of an older copy (the software was updated) and stepped down: a new one starts below
        if got:
            return _mode_checked(got, real)
    argv = [link.this_python(), '-X', 'utf8', '-B', '-m', 'headless', 'agent-host', *([] if real else ['--fake'])]
    hide = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    detached = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    proc, attached = None, False
    for flags in (detached | hide | 0x01000000, detached | hide):   # CREATE_BREAKAWAY_FROM_JOB: a host whose job forbids it refuses the first
        try:
            proc = subprocess.Popen(argv, cwd=str(ROOT), env=service_env(env), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, creationflags=flags if os.name == 'nt' else 0, start_new_session=os.name != 'nt')
            break
        except OSError:
            attached = True
            continue
    if proc is None:
        raise ValueError('小薇的后台没能启动。')
    try:   # said to the other AI (headless/mcp.py attached): closing that program stops what is not done yet
        if attached:
            attached_path().write_text(str(proc.pid), encoding='utf-8')
        else:
            attached_path().unlink(missing_ok=True)
    except OSError:
        pass
    end = time.monotonic() + wait
    while time.monotonic() < end:
        got = running()
        if got:
            return _mode_checked(got, real)
        if proc.poll() is not None:   # another entry started one at the same moment: that one won the state file
            time.sleep(0.3)
            got = running()
            if got:
                return _mode_checked(got, real)
            raise ValueError('小薇的后台没能启动。')
        time.sleep(0.15)
    raise ValueError('小薇的后台太久没起来，电脑可能很忙，等一会儿再试。')


def attached_path():
    return state_path().with_name(ATTACHED)


def attached(got):
    """Whether the running service `got` had to stay in the host program's job when it was started."""
    try:
        return attached_path().read_text(encoding='utf-8').strip() == str(got.get('pid'))
    except OSError:
        return False


def service_env(env=None):
    """The service's environment: the user's own (as when the window is opened by a double-click), not the host program's. A host's
    API keys, its session variables and a stripped-down list (Codex passes its MCP servers only a few) never reach the members; the
    places of the user's things and the software's own settings (CREATOR_*) are taken from the caller."""
    env = os.environ if env is None else env
    base = user_environment()
    out = dict(base) if base else {k: env[k] for k in BASIC if env.get(k)}
    if base:
        _add_host_path(out, env)
    for k in PLACES:
        if env.get(k):
            out[k] = env[k]
    if sys.platform == 'darwin' and not out.get('LANG') and not out.get('LC_ALL'):
        out['LANG'] = 'zh_CN.UTF-8'   # 从访达打开的程序没有，命令行程序会把中文当乱码
    for k, v in env.items():
        if k.startswith('CREATOR_') and k not in MEMBER_KEYS and k not in HOST_ONLY and not k.startswith(SECRET_PREFIX):
            out[k] = v
    for k in (*NEVER_PASSED, *MEMBER_KEYS, *HOST_ONLY):
        out.pop(k, None)
    from .asr import extend_path
    extend_path(out)   # last: the programs the software installed for the user (ffmpeg, the AI programs), on no PATH of the system's; as the window and the command line have them
    link.own_python_first(out)
    return out


def _add_host_path(out, env):
    """The user's own PATH first, then the host's folders it lacks: a program the host could run (ffmpeg put on the PATH of the terminal
    or launcher the host was started from) is found by the members too, the user's own copy still first."""
    host = next((k for k in env if k.upper() == 'PATH'), None)
    if not host:
        return
    key = next((k for k in out if k.upper() == 'PATH'), host)
    have = [p for p in str(out.get(key) or '').split(os.pathsep) if p]
    seen = {os.path.normcase(os.path.normpath(p)) for p in have}
    for p in str(env[host]).split(os.pathsep):
        k = os.path.normcase(os.path.normpath(p)) if p else None
        if k and k not in seen:
            seen.add(k)
            have.append(p)
    out[key] = os.pathsep.join(have)


def user_environment():
    """Windows: the user's environment as a fresh logon has it (CreateEnvironmentBlock, without this process's own). {} elsewhere."""
    if os.name != 'nt':
        return {}
    try:
        from ctypes import wintypes as w
        u = ctypes.WinDLL('userenv', use_last_error=True)
        a = ctypes.WinDLL('advapi32', use_last_error=True)
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.GetCurrentProcess.restype = w.HANDLE
        a.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
        u.CreateEnvironmentBlock.argtypes = [ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.BOOL]
        u.DestroyEnvironmentBlock.argtypes = [ctypes.c_void_p]
        k.CloseHandle.argtypes = [w.HANDLE]
        token = w.HANDLE()
        if not a.OpenProcessToken(k.GetCurrentProcess(), 0x0008 | 0x0002, ctypes.byref(token)):   # TOKEN_QUERY | TOKEN_DUPLICATE
            return {}
        block = ctypes.c_void_p()
        try:
            if not u.CreateEnvironmentBlock(ctypes.byref(block), token, False):
                return {}
        finally:
            k.CloseHandle(token)
        try:
            out, at = {}, block.value
            while True:
                item = ctypes.wstring_at(at)
                if not item:
                    break
                at += (len(item) + 1) * 2
                name, sep, value = item.partition('=')
                if sep and name:   # per-drive entries (the name starts with "=") have no name
                    out[name] = value
            return out
        finally:
            u.DestroyEnvironmentBlock(block)
    except (OSError, AttributeError, ValueError):
        return {}


def main(real, user_dir=None):
    host = AgentHost(real, user_dir=user_dir)
    host.serve_forever()
    return 0
