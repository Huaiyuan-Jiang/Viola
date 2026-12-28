"""The headless engine: many projects at once, each with its own bridge, lock, environment and event feed.

HeadlessBridge is the desktop Bridge (shell/interface_bridge.py) with these differences: every child process it starts gets the
environment of its own session (HeadlessBridge.child_env, read from the engine at the moment the child starts) instead of this
process's os.environ, so two projects never share a transcription mode, user folder or fake/real decision; every core child runs in
its own kill-on-close job (start_contained); in fake mode core runs behind a small bootstrap that leaves it the fake harness only (so a
project.json changed after the check still cannot start a real model) and no plugins; and its poll reads every record through the
.creator fence, file by file, anchored to the project root it opened. Nothing in shell/ or core/ is edited; core is reached only
through its command line.

Sessions have one lifecycle under the registry lock: opening, open (borrowed by each call while it runs), closing and sealed (no new
borrower at all, readers included; close waits for the borrowers to leave, then closes while still sealed) and closed. A session
whose close fails stays registered and keeps its lock. A message handed to a project (ask, tell, answer, resume) reserves the project
in the same lock step that checks it may (see _talk), so an unattended task and a message never both get in."""
import ctypes
import json
import os
import queue
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .common import (CUT_APP_KEY, LOCK_HELD, META_WHY, TELEMETRY_KEY, Conflict, NotFound, assert_owner_caller, child_env, close_guard, contain_process,
                     effective_user_dir, fenced_meta_path, find_cut_app, folder_key, inside_project, linked, load_bridge_module, normalize_folder,
                     quote_tag_ids, resolve_real_mode, RULES_MAX, start_contained)
from .plugins_ctl import PluginsController
from .spend import own_key
from core.desk.priced import NOT_HERS, spend_key

_ib = load_bridge_module()
os.environ.setdefault('CREATOR_APP_RUN', uuid.uuid4().hex)   # this opening of the app, for the processes it starts (core says some things once per opening)
Bridge = _ib.Bridge


def payment_key():
    window = window_key()
    return spend_key(window, _ib.SPEND_KEY or getattr(sys.modules.get('core'), 'SPEND_KEY', '')) if window else own_key()


def window_key():
    """The window's key, when the window started this engine (the phone's); '' else."""
    return _ib.WINDOW_KEY or getattr(sys.modules.get('core'), 'WINDOW_KEY', '')


POLL_INTERVAL = 0.15
LATER_EVERY = 1.0    # how often the poller moves a pending extra stop (Bridge.later_stop) on, whoever listens
FEED_MAX = 2048
MIN_CORE_WAIT = 20   # several projects at once keep the machine busy: a core command gets at least this long before it counts as slow
OPEN_WAIT = 120      # how long a call waits for the same project to finish opening
TALK_WAIT = OPEN_WAIT   # how long an unattended task waits for a message still being handed to the same project
CLOSE_WAIT = 30      # how long a close waits for the calls still using the project
BORROW_WAIT = 10     # how long a shutdown waits for a call still using a project before it reports that project instead of closing it
CARD_TRIES = 5       # how many polls retry removing a task card that could not be removed at once
RECORD_MAX = 20 * 1024 * 1024   # maximum bytes per event line or single read
JOB_MAX = 5_000_000
OUTPUT_MAX = 1_000_000
TEXT_LIMIT = 16000   # the longest text one live event or question frame carries
CLOSED_WHY = '无头引擎已经关了。'
CLOSING_WHY = '这个项目正在关闭，稍后再试。'
TASK_BUSY = '这个项目有一件无人值守的任务在跑：现在只能 answer 它等你回答的问题、tell 补一句，或 cancel；等它结束再 ask 或 resume。'
TALK_PENDING = '这个项目还有一次交话没送完，稍后再开无人值守任务。'
ELSEWHERE_IDLE = '另一个进程正在用这个项目，而它现在没有在干活的台子，这句话交不过去：等它结束后再发。'
SIDE_OK = ('answer', 'tell')   # what may still be handed over while an unattended task owns the project
SENT_OK = ('done', 'handed', 'noted')   # the statuses core's send ends with exit 0 (core/__main__.py)
FAKE_SEAT = '无头模式现在只允许假底座（fake），不起真模型：要真底座请用 --real 启动，且不能在测试或自查保护模式下。'
# The plugins a fake member may still call: they run on this machine only, reach no service and cost nothing (cut edits and exports
# the timeline with the software's own program and ffmpeg; look, wc, why, draftcheck and post read or make local files). With them the
# whole chain from a message to an exported cut can be tried on the fake base. Never material, gen, assets, usage, sfx, fetch, netdisk,
# mcp or skills: those reach real services, real transcribers or the user's paid accounts.
FAKE_PLUGINS = ('cut', 'look', 'wc', 'why', 'draftcheck', 'post')
FAKE_PLUGINS_WHY = '模拟模式下不能开启联网或花钱的插件，只能开启不联网、不花钱的插件：' + '、'.join(FAKE_PLUGINS) + '。要用其他插件，请改用真实 AI。'
CHECKS_MOVED = '检查清单在确认以后、交话之前又变了，这句话没有交出去，等你重新确认。'
DEMO = dict(turns=[dict(write={'shell-demo.txt': '假底座已运行。'}, sleep=1, say='假底座已完成这句话的演示。')])
# The fields of one record line that leave the session in a live event: plain values only (nested data such as a task card, file
# lists, tool arguments or anything else a record carries stays on disk), strings cut to TEXT_LIMIT.
EVENT_KEEP = ('t', 'kind', 'job', 'seat', 'model', 'id', 'sender', 'to', 'ask', 're', 'text', 'say', 'why', 'status', 'group', 'code', 'run',
              'action', 'tool', 'canon', 'ok', 'name', 'state', 'by', 'pid', 'seq')
# Fake mode, run before core does anything: only the fake harness exists and a model is offered only the local, free plugins
# (FAKE_PLUGINS), so whatever the project's configuration says by the time core reads it, nothing real starts (an unknown harness is
# an error inside core) and no plugin reaches a real service.
FAKE_PRELUDE = r'''
from core import bases as _bases
for _name in [n for n in _bases.CLASSES if n != 'fake']:
    del _bases.CLASSES[_name]
from core.for_model import kit as _kit
_kit_plugins = _kit.plugins
_kit.plugins = lambda *_a, **_kw: {_n: _s for _n, _s in _kit_plugins(*_a, **_kw).items() if _n in %r}
'''% (FAKE_PLUGINS,)
FAKE_CORE_BOOT = FAKE_PRELUDE + "import runpy\nrunpy.run_module('core', run_name='__main__', alter_sys=True)\n"
DESK_UP_WAIT = 15   # seconds a note or an answer waits for the desk this session's own run is still starting (a fast reader no longer hides that moment)
# The resident reader (shell/core_worker.py) of a fake engine: the same lines first, then core run each time as FAKE_CORE_BOOT runs it
FAKE_WORKER_BOOT = FAKE_PRELUDE + ("import runpy, sys\nsys.path.insert(0, 'shell')\nimport core_worker\n"
                                   "core_worker.main(lambda: runpy.run_module('core', run_name='__main__', alter_sys=True))\n")
# A fixed entry for scripts that need data larger than a command line may carry (a team close to 1 MB): script and data both
# arrive on stdin as one JSON object, the data as the global PAYLOAD. Windows limits a command line to 32,767 characters.
STDIN_ENTRY = ("import json, sys\n_d = json.loads(sys.stdin.buffer.read().decode('utf-8'))\n"
               "exec(compile(_d['script'], '<headless>', 'exec'), {'__name__': '__main__', 'PAYLOAD': _d['payload']})\n")
# Make or change a project the way `python -m core project` does (core's own setup), but able to say "no plugins": core's command
# line gives a new project the default plugins, which a fake-only engine must not enable. The team arrives as data, already checked
# by the host (never as a path read a second time). Run in a child through STDIN_ENTRY.
SETUP_PY = r'''
import json, sys
a = PAYLOAD
from core.desk import project
try:
    if a.get('name') and (project.home_of(a['folder']) / 'project.json').exists():
        raise project.No('项目已经建好了，改名用 rename。', 'bad_input')
    team = a['team'] if isinstance(a.get('team'), dict) else None
    out = project.setup(a['folder'], a.get('base'), a.get('model'), team, a.get('plugins'), a.get('title'), a.get('trade'), a.get('name'))
except project.No as no:
    out = dict(error=str(no))
except Exception as e:
    out = dict(error=str(e) or type(e).__name__)
sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode('utf-8'))
'''
_LOCAL = threading.local()   # the deadline of the unattended task this thread works for (see deadline)


class CoreRefused(ValueError):
    """Core said no in words for a person, with its short word (`code`) to decide by (the code was dropped here and `--json` gave none)."""
    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code if isinstance(code, str) and code else None


class ChecksMoved(ValueError):
    """The project's checks changed between the last approval the task saw and the moment it would hand its message over."""


@contextmanager
def deadline(at, replace=False):
    """Every core command and wait this thread starts inside the block ends by the monotonic time `at` (TimeoutError past it).
    replace: `at` even when an outer deadline is earlier (the few seconds of clean-up a run gets once its own time is up)."""
    before = getattr(_LOCAL, 'at', None)
    _LOCAL.at = at if before is None or replace else min(before, at)
    try:
        yield
    finally:
        _LOCAL.at = before


def budget(normal):
    """Seconds a core command may take: `normal` (at least MIN_CORE_WAIT), never past this thread's deadline. TimeoutError when that
    deadline has passed."""
    at = getattr(_LOCAL, 'at', None)
    wait = max(float(normal), MIN_CORE_WAIT)
    if at is None:
        return wait
    left = at - time.monotonic()
    if left <= 0:
        raise TimeoutError('时间用完了。')
    return min(wait, left)


def past_deadline():
    """Whether this thread works for a deadline that has passed."""
    at = getattr(_LOCAL, 'at', None)
    return at is not None and time.monotonic() >= at


def wait_until(normal_end):
    """The monotonic end of a wait that would normally end at `normal_end`, never past this thread's deadline."""
    at = getattr(_LOCAL, 'at', None)
    return normal_end if at is None else min(normal_end, at)


def contained_run(argv, input=None, timeout=None, env=None, text=False):
    """subprocess.run in its own kill-on-close job: nothing the child starts outlives the call. On a timeout the whole job is ended
    first and the pipes are drained for at most 5 seconds (a grandchild holding them cannot hang it)."""
    kwargs = dict(encoding='utf-8', errors='replace') if text else {}
    proc, guard = start_contained(argv, cwd=_ib.ROOT, stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, env=env, **kwargs)
    try:
        out, err = proc.communicate(input, timeout=timeout)
    except subprocess.TimeoutExpired:
        close_guard(guard)
        guard = None
        try:
            proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            proc.kill()
        raise
    except BaseException:
        close_guard(guard)
        guard = None
        proc.kill()
        raise
    finally:
        close_guard(guard)
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


class Feed(queue.Queue):
    """A bounded event queue: when full, the oldest item is dropped and counted, so a slow reader never blocks the poller."""

    def __init__(self, folder=None):
        super().__init__(maxsize=FEED_MAX)
        self.folder, self.dropped = folder, 0

    def offer(self, item):
        while True:
            try:
                self.put_nowait(item)
                return
            except queue.Full:
                try:
                    self.get_nowait()
                    self.dropped += 1
                except queue.Empty:
                    pass


def identity(path):
    """(device, file id) of a path itself (a link is not followed), or None."""
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return None
    return st.st_dev, st.st_ino


def _root_ok(root, anchor):
    return anchor is None or (not linked(root) and identity(root) == tuple(anchor))


class _RecordCursor:
    """One poll of a checked file. Keep only its stamp, next physical row and a short splice check."""
    def __init__(self, previous, job=False):
        self.previous = previous
        self.job = job
        self.offset = self.line = 0
        self.same = self.skipping = False
        self.seam = b''

    def seek(self, f, st):
        self.mark = st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns
        old = self.previous
        if old and self.mark == old[0]:
            self.same = True
            return 0
        # Logs are append-only. A rewrite, a replaced file or a broken splice restarts at physical row zero.
        if not self.job and old and st.st_ino and self.mark[:2] == old[0][:2] and st.st_size > old[0][2] and old[1]:
            _, offset, line, seam = old[:4]
            f.seek(offset - len(seam))
            if f.read(len(seam)) == seam:
                self.offset, self.line, self.seam = offset, line, seam
                self.skipping = len(old) > 4 and old[4]
            else:
                f.seek(0)
        return st.st_size - self.offset

    def read(self, f, st):
        size = self.seek(f, st)
        data = f.read(size) if size else b''
        if len(data) != size:
            raise OSError('文件在读取时变短了')
        return data

    def finish(self, data):
        if self.same:
            return self.previous
        # An incomplete UTF-8 character may straddle writes. Only count through the last newline.
        end = data.rfind(b'\n') + 1
        seam = data[max(0, end - 48):end] if end else self.seam
        return self.mark, self.offset + end, self.line + data.count(b'\n'), seam


def _read_fenced(root, parts, limit, anchor=None, stream=None, *, cursor=None):
    """The bytes of <root>/.creator/<parts>: fenced before and after opening, the opened file the one at the path (no link, a regular
    file), at most `limit` bytes actually read. anchor: the (device, file id) the project root had when its session opened; a root
    that is now another folder or a link raises ValueError (nothing is read). None when the file is missing or refused; ValueError
    when it is larger than the limit, unless a bounded stream reader was provided."""
    if not _root_ok(root, anchor):
        raise ValueError(META_WHY)
    try:
        path = fenced_meta_path(root, *parts)
    except ValueError:
        return None
    if not os.path.lexists(path) or linked(path):
        return None
    try:
        with open(path, 'rb') as f:
            st = os.fstat(f.fileno())
            fenced_meta_path(root, *parts)
            if not stat.S_ISREG(st.st_mode) or not os.path.samestat(st, os.lstat(path)) or linked(path):
                return None
            if stream and st.st_size > limit:
                if not _root_ok(root, anchor):
                    raise ValueError(META_WHY)
                stream(f, cursor.seek(f, st) if cursor else st.st_size)
                if not _root_ok(root, anchor):
                    raise ValueError(META_WHY)
                return None
            if st.st_size > limit:
                raise ValueError('项目记录太大，没有读：' + path.name)
            data = cursor.read(f, st) if cursor else f.read(limit + 1)
    except (FileNotFoundError, PermissionError, IsADirectoryError):
        return None
    except OSError:
        return None
    if len(data) > limit:
        raise ValueError('项目记录太大，没有读：' + path.name)
    if not _root_ok(root, anchor):
        raise ValueError(META_WHY)
    return data


def _answer_of(raw):
    """The one JSON object a core command prints last (its answer), or None."""
    text = raw.decode('utf-8', 'replace').strip()
    for candidate in (text, text.rsplit('\n', 1)[-1].strip()):
        try:
            value = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return value
    return None


def _parse_rows(content, name):
    """An event record read the way core reads it (core/events.py events_of): whole lines only, each an event object; a line that is
    not one (cut off by a crash or a power cut, which core's next write leaves in the middle for good) is skipped, never the end of
    the reading. Raising here once stopped every live event of the project for good and published an error every poll."""
    out = []
    for i, line in enumerate(content.split(b'\n')[:-1]):   # never a half-written last line, not even half a character
        try:
            event = json.loads(line.decode('utf-8'))
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict) and isinstance(event.get('t'), (int, float)) and isinstance(event.get('kind'), str):
            out.append((i, event))
    return out


def clean_event(event):
    """One record line as it may leave the session: EVENT_KEEP fields with plain values only."""
    out = {}
    for key in EVENT_KEEP:
        if key not in event:
            continue
        value = event[key]
        if value is None or isinstance(value, (bool, int, float)):
            out[key] = value
        elif isinstance(value, str):
            out[key] = value[:TEXT_LIMIT]
    return out


def write_rules(root, text):
    """Write `text` as the project's .creator/规矩.md (the rules core gives every seat): at most RULES_MAX bytes, through the .creator
    fence, never through a link, replaced in one step (a reader sees the old file or the new one, never half)."""
    if not isinstance(text, str):
        raise ValueError('规矩要是一段文字。')
    data = text.encode('utf-8')
    if len(data) > RULES_MAX:
        raise ValueError('规矩文件最多 20 KB。')
    target = fenced_meta_path(root, '规矩.md')
    target.parent.mkdir(exist_ok=True)
    temp = fenced_meta_path(root, f'规矩.{uuid.uuid4().hex}.part')
    if os.path.lexists(target) and (linked(target) or not stat.S_ISREG(os.lstat(target).st_mode)):
        raise ValueError('项目里的 规矩.md 是链接或不是普通文件，没有写。')
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        fenced_meta_path(root, '规矩.md')   # nothing on the way was swapped for a link while it was written
        if os.path.lexists(target) and linked(target):
            raise ValueError('项目里的 规矩.md 是链接，没有写。')
        os.replace(temp, target)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return dict(ok=True, path='.creator/规矩.md', bytes=len(data))


class ContainedWorker(_ib.CoreWorker):
    """The bridge's resident reader of state, timeline and the read-only CORE_PY steps, in its own kill-on-close job like every child here."""
    guard = None

    def popen(self, argv, **kwargs):
        proc, self.guard = start_contained(argv, **kwargs)
        return proc

    def close(self, wait=1.0):
        try:
            super().close(wait)
        finally:
            guard, self.guard = self.guard, None
            close_guard(guard)


NO_SWAP = ContextVar('no_swap', default=False)
NOT_USER = ContextVar('not_user', default=False)   # what is asked right now came from another AI program (headless/cli.py users_own): never the user's own word, whoever started this service


class HeadlessBridge(Bridge):
    """The desktop bridge with a per-session child environment instead of the process-wide os.environ. env_overrides: a dict, or a
    function giving one, read each time a child starts (one source for the transcription mode, the engine's)."""

    def __init__(self, emit, real=False, env_overrides=None, auto_prepare=True, users=False):
        self.users = users
        super().__init__(emit, real=real)
        if callable(env_overrides):
            self._env_source = env_overrides
        else:
            fixed = {k: v for k, v in (env_overrides or {}).items() if v is not None}
            self._env_source = lambda: dict(fixed)
        self.auto_prepare = auto_prepare is not False
        self.ended = {}   # run -> how the core command it started ended: dict(code, status, why), the last 20
        self.root_id = None   # (device, file id) of the project root when it was opened: every record read is anchored to it
        self.record_errors = set()
        self.cleanup_pending = {}   # task card path -> [identity, tries]: removals that failed, retried by poll
        self._hold_prepare = False
        self.worker = ContainedWorker(None if self.real else [sys.executable, '-B', '-c', FAKE_WORKER_BOOT], self.child_env)   # the same environment a child gets

    @property
    def env_overrides(self):
        return {k: v for k, v in (self._env_source() or {}).items() if v is not None}

    def child_env(self, extra=None):
        env = dict(child_env(self.real, self.env_overrides, extra), CREATOR_USERS_OWN='1' if self.users and not NOT_USER.get() else '')   # this one, the spending key and the window's are all taken out of the environment as core loads
        if NO_SWAP.get():
            env['CREATOR_SWAP_AI'] = '0'
        key = window_key()
        return dict(env, CREATOR_SPEND_KEY=payment_key(), **({'CREATOR_WINDOW_KEY': key} if key else {}))   # the window's: its receipts are the window's

    _child_env = child_env

    def cli(self, *args):
        """core's command line; in fake mode behind FAKE_CORE_BOOT (the fake harness only, no plugins)."""
        if self.real:
            return [sys.executable, '-B', '-m', 'tools.runtime_boot', *map(str, args)]
        return [sys.executable, '-B', '-c', FAKE_CORE_BOOT, *map(str, args)]

    def _script(self, body):
        return body if self.real else FAKE_PRELUDE + body

    def transcribe_mode(self, mode):
        raise ValueError('转写模式由无头引擎统一保存，请用引擎的 transcribe_mode。')

    def attach_readonly(self, folder):
        """Look at a project without opening it: no owner.lock, nothing written. Every .creator path the bridge reads is fenced first."""
        target = normalize_folder(folder)
        for parts in _ib.META_PATHS:
            _ib.meta_path(target, *parts)
        self.folder = target
        return self

    def select(self, folder, raw_events=True, name=None):
        """Bridge.select; with auto_prepare off, a new folder is not given core's default team on opening (an explicit init follows).
        The project root's identity is kept: the records are read from that folder only."""
        self._hold_prepare = not self.auto_prepare
        try:
            target = Path(folder).resolve(strict=True)
            self.root_id = identity(target)
            return super().select(folder, raw_events, name)
        finally:
            self._hold_prepare = False

    def from_agent(self, target):
        """Bridge.select asks the background service other AI programs use to let a project go (shell/agent_letgo.py): that is the
        window's way in. Here (the service itself, or a command line) a project held elsewhere is held elsewhere, as before."""
        raise ValueError(LOCK_HELD)

    def fake_only(self, config):
        if not self.real and config and (any(s.get('base') != 'fake' for s in config.get('seats', {}).values())
                                         or any(p not in FAKE_PLUGINS for p in config.get('plugins') or [])):
            raise ValueError(FAKE_SEAT)

    def setup_project(self, base=None, model=None, team=None, plugins=None, title=None, trade=None, name=None):
        """core's project setup for this folder, in a child with this session's environment (see SETUP_PY). team: the team as data,
        handed over on stdin (never on the command line)."""
        if team is not None and not isinstance(team, dict):
            raise ValueError('团队要写成 {"名字": {"base": ..., "model": ...}}。')
        payload = dict(folder=str(self.folder), base=base, model=model, team=team, plugins=plugins, title=title, trade=trade, name=name)
        data = json.dumps(dict(script=self._script(SETUP_PY), payload=payload), ensure_ascii=False).encode('utf-8')
        wait = budget(60)
        try:
            with self.unlocked():
                r = contained_run([sys.executable, '-B', '-c', STDIN_ENTRY], input=data, timeout=wait, env=self.child_env())
        except subprocess.TimeoutExpired:
            raise _ib.CoreSlow(f'软件 {round(wait)} 秒没反应，电脑可能很忙，稍后再试。') from None
        try:
            out = json.loads(r.stdout.decode('utf-8'))
        except ValueError:
            raise _ib.CoreFailed(r.stderr.decode('utf-8', 'replace')[-600:]) from None
        if isinstance(out, dict) and isinstance(out.get('error'), str):
            raise CoreRefused(out['error'], out.get('code'))
        self.history.get(str(self.folder), {}).pop('mark', None)
        return out

    def prepare(self, name=None):
        """Bridge.prepare, except that a new folder in fake mode gets the scripted demo viola and no plugins."""
        if self._hold_prepare:
            return
        if not self.folder:
            raise ValueError('先选项目文件夹。')
        if self.real or _ib.load(self.home / 'project.json'):
            return super().prepare(name)
        script = fenced_meta_path(self.folder, 'shell', 'demo.json')
        _ib.save(script, DEMO)
        try:
            self.setup_project('fake', str(script), plugins=[], name=name)
        except Exception as error:
            raise _ib.StepProject(str(error)) from None

    def _run(self, args, timeout, text=True):
        wait = budget(timeout)
        with self.unlocked():
            if text and args and args[0] in _ib.WORKER_OPS and (done := self.worker.run(args, wait)) is not None:   # as the window's bridge: the resident reader first
                return subprocess.CompletedProcess(self.cli(*args), *done)
            return contained_run(self.cli(*args), timeout=wait, env=self.child_env(), text=text)

    def query(self, *args, as_json=True, timeout=5):
        try:
            result = self._run(args, timeout)
        except subprocess.TimeoutExpired:
            raise _ib.CoreSlow(f'软件 {max(timeout, MIN_CORE_WAIT)} 秒没反应，电脑可能很忙，稍后再试。') from None
        if result.returncode not in (0, 2):
            try:   # the core says in its own words what is wrong with the project (a file broken, a name taken): those are for the person, not hidden behind "try again"
                said = json.loads(result.stdout)
                said = str(said.get('error') or '') if isinstance(said, dict) else ''
            except ValueError:
                said = ''
            if said and _ib.for_people(said):
                raise ValueError(said)
            raise _ib.CoreFailed((result.stderr or result.stdout)[-600:])
        if not result.stdout.strip():
            raise RuntimeError('软件没有回应，请再试一次。')
        return json.loads(result.stdout) if as_json else result.stdout.splitlines()

    def core_new(self, *args, timeout=30):
        try:
            r = self._run(args, timeout)
        except subprocess.TimeoutExpired:
            raise _ib.CoreSlow(f'软件 {max(timeout, MIN_CORE_WAIT)} 秒没反应，电脑可能很忙，稍后再试。') from None
        if r.returncode == 2 and ('invalid choice' in r.stderr or 'unrecognized arguments' in r.stderr):
            return None
        try:
            out = json.loads(r.stdout)
        except ValueError:
            raise _ib.CoreFailed((r.stderr or r.stdout)[-600:]) from None
        if r.returncode != 0 or (isinstance(out, dict) and out.get('error')):
            raise CoreRefused(out.get('error'), out.get('code')) if isinstance(out, dict) and out.get('error') else ValueError('没做成，请再试一次。')
        return out

    def core_py(self, op, *args, timeout=12):
        wait = budget(timeout)
        try:
            with self.unlocked():
                done = self.worker.run([op, json.dumps(args)], wait, _ib.CORE_PY) if _ib.worker_py(op, args) else None   # its prelude ran when it started
                if done is None:
                    r = contained_run([sys.executable, '-B', '-', op, json.dumps(args)], input=self._script(_ib.CORE_PY).encode('utf-8'), timeout=wait,
                                      env=self.child_env())
                    done = r.returncode, r.stdout.decode('utf-8', 'replace'), r.stderr.decode('utf-8', 'replace')
        except subprocess.TimeoutExpired:
            raise _ib.CoreSlow(f'软件 {round(wait)} 秒没反应，电脑可能很忙，稍后再试。') from None
        try:
            out = json.loads(done[1])
        except ValueError:
            raise _ib.CoreFailed(done[2][-600:]) from None
        if isinstance(out, dict) and isinstance(out.get('error'), str) and len(out) == 1:
            raise ValueError(out['error'])
        return out

    def caps(self):
        if getattr(self, 'caps_seen', None) is not None:
            return self.caps_seen
        def helptext(*args):
            try:
                r = self._run(args, 30)
                return r.stdout if r.returncode == 0 else ''
            except (OSError, subprocess.TimeoutExpired, TimeoutError):
                return None
        top, bases = helptext('--help'), helptext('bases', '--help')
        if top is None or bases is None:
            return dict(seat=False, bases=False, defaults=False, rename=False, why='问不到软件后台有哪些功能。')
        choices = set(re.findall(r'[a-z_]+', (re.search(r'\{([a-z_,]+)\}', top) or [None, ''])[1]))
        self.caps_seen = dict(seat='seat' in choices, bases='--json' in bases, fresh='--fresh' in bases, defaults='defaults' in choices, rename='rename' in choices)
        return self.caps_seen

    def ask(self, text, question=None, to='viola', card=None, shown=''):
        """Bridge.ask, plus an optional task card (core's --card) written into the project's .creator/headless/ for core to read;
        the card file goes away once the command that read it has ended (or did not start), and only while it is still the file
        written (its identity is kept)."""
        if card is None or question is not None:
            return super().ask(text, question, to, shown)
        if not isinstance(text, str) or not text.strip() or len(text) > 16000:
            raise ValueError('请输入 1 到 16000 字。')
        if not isinstance(card, dict):
            raise ValueError('任务卡要是一个 JSON 对象。')
        with self.handing(to):
            self.prepare()
            if to not in self.state()['names'] or to in ('owner', 'desk'):
                raise ValueError('项目里没有这位成员。')
            self.mark_refs(text)
            path = fenced_meta_path(self.folder, 'headless', f'card-{uuid.uuid4().hex}.json')
            path.parent.mkdir(parents=True, exist_ok=True)
            fenced_meta_path(self.folder, 'headless', path.name)   # the folder was not swapped for a link while it was made
            ident = None
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0), 0o600)
                with os.fdopen(fd, 'wb') as f:
                    f.write(json.dumps(card, ensure_ascii=False).encode('utf-8'))
                    f.flush()
                    st = os.fstat(f.fileno())
                    ident = (st.st_dev, st.st_ino)
                result = self.launch('ask', '--to', to, '--card', str(path), '--', text)   # the words after --: 「-_-」「--help」are no options (as in the window)
            except BaseException:
                self._drop_card(path, ident)
                raise
            run = result.get('run') if isinstance(result, dict) else None
            if run in self.runs:
                self.runs[run]['card'] = (path, ident)
            elif not self._drop_card(path, ident):
                self.cleanup_pending[str(path)] = [ident, 0]
            return result

    def _drop_card(self, path, ident):
        """Remove a task card if it is still the very file written. True when it is gone (or is not ours any more), False when the
        removal failed and should be retried."""
        path = Path(path)
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        if ident is not None and ((st.st_dev, st.st_ino) != tuple(ident) or linked(path)):
            return True   # another file now: not ours to remove
        try:
            path.unlink()
            return True
        except FileNotFoundError:
            return True
        except OSError:
            return False

    def _retry_cards(self):
        for name, entry in list(self.cleanup_pending.items()):
            if self._drop_card(name, entry[0]):
                del self.cleanup_pending[name]
            else:
                entry[1] += 1
                if entry[1] >= CARD_TRIES:
                    del self.cleanup_pending[name]
                    self.note('shell.note', why='任务卡删不掉，留在 .creator/headless/ 里了。')

    def launch(self, action, *args):
        """Bridge.launch with the session's own child environment and a job that is closed again when it cannot be set up."""
        self.prepare(); self.poll()
        now = self.state()
        waited = time.monotonic() + DESK_UP_WAIT
        while action != 'ask' and not now['desk']['alive'] and time.monotonic() < waited and any(
                r.get('mayOwnDesk') and r['proc'].poll() is None for r in self.runs.values()):   # this session's own run is still setting up the desk:
            with self.unlocked():                                                           # a note or an answer goes to that desk, never starts one
                time.sleep(0.1)
            now = self.state()
        run = uuid.uuid4().hex
        if action != 'resume': args = ('--run', run, *args)   # goes into the record with the words (_ib.in_record)
        output = _ib.meta_path(self.folder, 'shell', f'process-{run}.log').open('w+b')
        env = self.child_env(dict(FAKE_HOME=str(self.home / 'shell' / 'fake'), PYTHONIOENCODING='utf-8'))
        if self.sending is not None and self.stop_asked is self.sending:
            self.stop_asked = None; output.close(); (self.home / 'shell' / f'process-{run}.log').unlink(missing_ok=True)
            return dict(submitted=False, status='cancelled', why='你让它停下了，这句话没有交出去。')
        proc, guard, said = None, None, _ib.said_by(self.folder, action, args)
        try:
            proc = subprocess.Popen(self.cli(action, self.folder, *args), cwd=_ib.ROOT, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                    creationflags=_ib.FLAGS | (4 if os.name == 'nt' else 0), env=env, start_new_session=os.name != 'nt')
            if os.name == 'nt':
                guard = contain_process(int(proc._handle))
                resume = ctypes.WinDLL('ntdll').NtResumeProcess; resume.argtypes = [ctypes.c_void_p]
                if resume(int(proc._handle)) != 0:
                    raise RuntimeError('没能启动 AI，请再发一次消息。')
            else:
                guard = ('pg', proc.pid)   # its own session: the whole group ends with it (close_guard)
        except Exception:
            if proc: proc.kill(); proc.wait()
            close_guard(guard); output.close(); raise
        self.runs[run] = dict(proc=proc, guard=guard, output=output, action=action, mayOwnDesk=not now['desk']['alive'], handing=True, said=said)
        try:
            self.note('shell.start', run=run, pid=proc.pid, action=action, mayOwnDesk=not now['desk']['alive'], status='running', why='已向项目递交命令。')
            result = dict(run=run, pid=proc.pid, submitted=True, interruptsTurn=False, delivery=_ib.DELIVERY, status='started', why='这条命令自己起了台子，正在干活。')
            if now['desk']['alive']:
                try:
                    with self.unlocked(): proc.wait(timeout=_ib.HANDOFF_WAIT)
                except subprocess.TimeoutExpired: pass
                if proc.poll() is None:
                    result.update(status='pending', why='还没确认递到。')
                    self.runs[run]['pendingSend'] = True
                else:
                    output.seek(0)
                    got = _answer_of(output.read(OUTPUT_MAX))
                    result.update(_ib.in_hand(got) if got is not None else _ib.in_record(self.folder, said) or _ib.no_answer(proc.returncode))
                if result['status'] not in ('started', 'handed'):
                    result['submitted'] = False
        finally:
            self.runs[run].pop('handing', None)
        self.poll()
        return result

    def cancel(self, seat='', by='owner'):
        """Bridge.cancel; an extra stop still pending from an earlier cancel is let go (its process ended) before a new one is noted."""
        self._drop_later()
        return super().cancel(seat, by)

    def later_stop(self, key, members):
        """Bridge.later_stop with the session's own child environment; the extra cancel runs in its own job, ended with the session."""
        sl = self.stop_later
        if not sl or sl['folder'] != key: return None
        if sl['fired'] is None:
            if not self.sends_alive() and not self.started(members, sl['seat']) or time.monotonic() - sl['at'] > 900:
                self._drop_later(); return None
            if not self.started(members, sl['seat']): return sl['seat']
            sl['fired'] = time.monotonic()
            try: sl['proc'], sl['guard'] = start_contained(self.cli('cancel', self.folder, *([sl['seat']] if sl['seat'] else [])), cwd=_ib.ROOT,
                                                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=self.child_env())
            except OSError: sl['fired'] -= _ib.LATER_SETTLE
            return sl['seat']
        if sl.get('proc') and sl['proc'].poll() not in (None, 0, 2): sl['proc'] = None; sl['fired'] -= _ib.LATER_SETTLE
        if not self.started(members, sl['seat']) or time.monotonic() - sl['fired'] > _ib.LATER_SETTLE:
            self._drop_later(); return None
        return sl['seat']

    def _drop_later(self):
        sl, self.stop_later = self.stop_later, None
        if sl and sl.get('guard'):
            close_guard(sl['guard'])

    def poll(self):
        """Bridge.poll with every record read through the .creator fence, anchored to the root opened: each file checked before and
        after it is opened, no link, at most RECORD_MAX bytes per read. How each run's command ended is kept (ended) and its task card removed
        after the end is written (a removal that fails is retried by later polls)."""
        self.worker.idle()
        if not self.folder: return
        # Read-only bridges also poll for snapshots and cancellation. They never own the project's turns.
        if self.lock is not None and not self.lock.closed and self.env_overrides.get(TELEMETRY_KEY) == 'on':
            self._telemetry = _ib.telemetry.kick(self.home, self.lock, 'headless', self.child_env())
        self._retry_cards()
        for run, item in list(self.runs.items()):
            if item.get('handing'): continue
            proc = item['proc']
            if proc.poll() is None: continue
            code = proc.returncode
            item['output'].seek(0)
            answer = _answer_of(item['output'].read(OUTPUT_MAX))
            if answer is None:
                answer = (item.get('pendingSend') and _ib.in_record(self.folder, item.get('said'))) or (_ib.no_answer(code) if item.get('pendingSend') or code not in (0, 2) else {})
            if item.get('pendingSend'):
                answer = _ib.in_hand(answer)
                self.sends[run] = dict(status=answer.get('status') or 'unconfirmed', why=answer.get('why') or '不确定这句话发出去没有。')
                for old in list(self.sends)[:-10]: del self.sends[old]
            self.ended[run] = dict(code=code, status=answer.get('status'), why=answer.get('why'))
            for old in list(self.ended)[:-20]: del self.ended[old]
            close_guard(item['guard']); item['output'].close(); del self.runs[run]
            if item['mayOwnDesk'] and code not in (0, 2) and self.meta_ok('kit', 'box', 'alive'):
                (self.home / 'kit' / 'box' / 'alive').unlink(missing_ok=True)
            self.note('shell.end', run=run, code=code, status='stopped' if self.stopping else 'exited' if code in (0, 2) else 'crashed',
                      why='窗口关闭，已通过核心停止后台。' if self.stopping else '后台命令已退出。' if code in (0, 2) else '后台命令异常退出。')
            if item.get('card'):
                path, ident = item['card']
                if not self._drop_card(path, ident):
                    self.cleanup_pending[str(path)] = [ident, 0]
            self.emit(dict(type='busy', busy=bool(self.runs)))
        if not self.raw_events: return
        if not _root_ok(self.folder, self.root_id):
            raise ValueError(META_WHY)
        sources = [(('events.jsonl',), 'project', {})]
        try:
            jobs = fenced_meta_path(self.folder, 'jobs')
            numbers = sorted(p.name for p in jobs.iterdir() if p.name.isdigit()) if jobs.is_dir() and not linked(jobs) else []
        except (OSError, ValueError):
            numbers = []
        # select() installs a fresh seen set on a different project. Retire vanished sources each poll.
        previous = getattr(self, '_record_cache', None)
        old = previous[1] if previous and previous[0] is self.seen else {}
        current = {}
        for number in numbers:
            parts = ('jobs', number, 'job.json')
            cursor = _RecordCursor(old.get(parts), job=True)
            try:
                raw = _read_fenced(self.folder, parts, JOB_MAX, self.root_id, cursor=cursor)
                if raw is None:
                    continue
                if cursor.same:
                    meta = cursor.previous[1]
                else:
                    job = json.loads(raw.decode('utf-8'))
                    if not isinstance(job, dict):
                        continue
                    meta = dict(job=number, seat=job.get('seat'), model=job.get('model'))
            except ValueError:
                if not _root_ok(self.folder, self.root_id):
                    raise
                continue
            if all(v is None or isinstance(v, str) and len(v) <= 256 for v in meta.values()):
                current[parts] = cursor.mark, meta
            sources.append((('jobs', number, 'events.jsonl'), 'jobs/' + number, meta))
        sources.append((('shell', 'events.jsonl'), 'shell', {}))
        fresh = []

        def flush():
            if not _root_ok(self.folder, self.root_id):
                raise ValueError(META_WHY)
            for item in sorted(fresh, key=lambda v: (v['event']['t'], v['id'])):
                self.emit(dict(type='event', **item))
                self.seen.add(item['id'])
            fresh.clear()

        def warn():
            if source not in self.record_errors:
                self.record_errors.add(source)
                self.emit(dict(type='event', source=source, id=source + ':warning',
                               event=dict(t=time.time(), kind='condition', text='有一部分历史记录没能读取，其他进度照常显示。')))

        def collect(content, offset=0):
            for i, e in _parse_rows(content, parts[-1]):
                key = source + ':' + str(offset + i)
                if key not in self.seen: fresh.append(dict(id=key, source=source, event=dict(meta, **e)))

        def stream(f, remaining):
            if cursor.same:
                current[parts] = cursor.previous
                return
            i, size, offset, seam = cursor.line, 0, cursor.offset, cursor.seam
            while remaining:
                line = f.readline(min(RECORD_MAX, remaining))
                if not line:
                    raise OSError('文件在读取时变短了')
                remaining -= len(line)
                ended = line.endswith(b'\n')
                if cursor.skipping or (not ended and remaining):
                    warn()
                    cursor.skipping = not ended
                elif not ended:
                    break  # This last row is not complete yet. Re-read it on the next append.
                elif source + ':' + str(i) not in self.seen:
                    collect(line, i)
                    size += len(line)
                    if size >= RECORD_MAX or len(fresh) >= FEED_MAX:
                        flush()
                        size = 0
                if ended:
                    i += 1
                offset += len(line)
                seam = line[-48:]
            current[parts] = cursor.mark, offset, i, seam, cursor.skipping

        for parts, source, meta in sources:
            cursor = _RecordCursor(old.get(parts))
            try:
                content = _read_fenced(self.folder, parts, RECORD_MAX, self.root_id, stream, cursor=cursor)
                if content is not None:
                    current[parts] = cursor.finish(content)
                    if content:
                        collect(content, cursor.line)
            except (ValueError, OSError):
                if not _root_ok(self.folder, self.root_id):
                    raise
                warn()
        flush()
        self._record_cache = self.seen, current


class ProjectSession:
    """One open project: its bridge (holding owner.lock), the lock every call takes (Bridge.held), and a poller that runs only while
    work is running, someone listens to its events or an extra stop is pending. borrows, closing, sealed, closed and explicit_open
    are kept by the engine under its registry lock."""

    def __init__(self, engine, folder, auto_prepare=True):
        self.engine, self.folder, self.key = engine, folder, folder_key(folder)
        self.bridge = HeadlessBridge(self._emit, engine.real, lambda: engine.env_overrides(self.key), auto_prepare, engine.users)
        self.last_active_t = time.time()
        self.borrows, self.closing, self.sealed, self.closed, self.explicit_open = 0, False, False, False, False
        self._owner_questions = set()   # numbers of the questions to the owner seen so far (history included), to know a closing one
        self._priming, self._stop, self._wake, self._poller = False, threading.Event(), threading.Event(), None

    def _questions(self, inner):
        """The question frames one record line makes: a question to the owner opens one, an answer or withdrawal (re) to one closes it.
        Field by field, never the record itself."""
        if inner.get('kind') != 'msg':
            return []
        qid, re_id = inner.get('id'), inner.get('re')
        if inner.get('to') == 'owner' and inner.get('ask') and type(qid) is int:
            self._owner_questions.add(qid)
            text = inner.get('text') if isinstance(inner.get('text'), str) else ''
            return [('question', dict(id=qid, sender=str(inner.get('sender') or ''), text=text[:TEXT_LIMIT], quote_ids=quote_tag_ids(text)))]
        if type(re_id) is int and re_id in self._owner_questions:
            self._owner_questions.discard(re_id)
            return [('question.closed', dict(id=re_id, by=str(inner.get('sender') or '')))]
        return []

    def _emit(self, value):
        """Only these leave the session, field by field: an event record line (EVENT_KEEP), a question to the owner opened or closed,
        the busy flag, a reset."""
        if not isinstance(value, dict):
            return
        kind = value.get('type')
        if kind == 'event':
            inner = value['event'] if isinstance(value.get('event'), dict) else {}
            frames = self._questions(inner)   # kept even while priming: a later answer must find the question it closes
            if self._priming and not str(value.get('id', '')).endswith(':warning'):
                return   # the history already on disk when the project opened is not news
            self.engine.publish(self.key, str(self.folder), 'event', dict(id=str(value.get('id')), source=str(value.get('source')), event=clean_event(inner)))
            for frame, data in frames:
                self.engine.publish(self.key, str(self.folder), frame, data)
            return
        if self._priming:
            return
        if kind == 'busy':
            data = dict(busy=bool(value.get('busy')))
        elif kind == 'reset':
            data = {}
        else:
            return
        self.engine.publish(self.key, str(self.folder), kind, data)

    def open(self):
        self._priming = True
        sheet = Path(self.folder) / '.creator' / 'project.json'
        try:
            was = sheet.exists()
            with self.bridge.held():
                self.bridge.select(str(self.folder), raw_events=True)
            if not was and sheet.exists():   # 新文件夹一打开就建成了项目
                self.engine.did('project', 'project')
            self._priming = False
            self._poller = threading.Thread(target=self._poll_loop, name='headless-poll', daemon=True)
            self._poller.start()
        except BaseException:
            self._priming = False
            self.bridge.stop_telemetry()
            raise

    def call(self, fn, *args, **kwargs):
        self.last_active_t = time.time()
        try:
            with self.bridge.held():
                if self.closed or self.bridge.folder is None:
                    raise Conflict('这个项目已经关了，请再打开。')
                return fn(*args, **kwargs)
        finally:
            self.last_active_t = time.time()
            self._wake.set()

    def busy(self):
        return bool(self.bridge.runs)

    def _poll_loop(self):
        last_later = 0.0
        while not self._stop.is_set():
            pending_stop = self.bridge.stop_later is not None
            if self.bridge.runs or self.engine.listening(self.key) or pending_stop:
                try:
                    with self.bridge.held():
                        if self.bridge.folder is not None and not self.closed:
                            self.bridge.poll()
                            if self.bridge.stop_later is not None and time.monotonic() - last_later >= LATER_EVERY:
                                last_later = time.monotonic()   # moved on here, not only by a snapshot call (nobody may make one)
                                self.bridge.later_stop(str(self.bridge.folder), self.bridge.state()['seats'])
                except Exception:   # a half-written record now is read whole next time
                    self.engine.publish(self.key, str(self.folder), 'error', dict(message='读项目记录时出错，下一轮再读。'))
                self._stop.wait(POLL_INTERVAL)
            else:
                self._wake.wait(1.0)
                self._wake.clear()

    def info(self):
        return dict(folder=str(self.folder), busy=self.busy(), subscriber_count=self.engine.listening(self.key),
                    transcribe_mode=self.engine.mode_of(self.key), last_active_t=self.last_active_t,
                    mode='real' if self.bridge.real else 'fake', explicit_open=self.explicit_open, closing=self.closing)

    def close(self, stop_jobs=False):
        """Let the project go: owner.lock released at once so another window or process can open it. Raises (and keeps everything,
        lock included) when work still runs and stop_jobs is not set, or when it could not be stopped."""
        with self.bridge.held():
            if self.closed:
                return
            try:
                self.bridge.poll()
            except ValueError:
                pass   # a damaged record does not keep the project from closing; the runs were reaped before the records were read
            if self.bridge.runs and not stop_jobs:
                raise Conflict('这个项目还有活在做：要停下再关就带上 stop_jobs。')
            if self.bridge.runs:
                self.bridge.stop()
            self.bridge._drop_later()
            self.bridge.stop_telemetry()
            lock, self.bridge.lock = self.bridge.lock, None
            if lock:
                lock.close()
            self.bridge.folder = None
            self.bridge.worker.close()
            self.closed = True
        self._stop.set()
        self._wake.set()
        if self._poller and self._poller is not threading.current_thread():
            self._poller.join(5)


class HeadlessEngine:
    def __init__(self, real=None, user_dir=None, max_sessions=16, telemetry='on', users=False):
        """users: only the user speaks through this engine (their phone, their own command line). Not said, as by the service other AI programs drive:
        what comes in is not taken for the user's own word where only that counts (core/desk/priced.py proof)."""
        assert_owner_caller()
        self.users = users is True
        self.real = resolve_real_mode(real, os.environ)
        self.user_dir = effective_user_dir(user_dir)
        self.max_sessions = max(1, int(max_sessions))
        # 匿名用量统计默认开着（docs/headless.md）：明说 off 或 False 的这一次不发；窗口的设置里关了，这边跟着关（shell/telemetry.py 的 state）
        self.telemetry = telemetry not in (False, 'off') and os.environ.get(TELEMETRY_KEY) != 'off'
        self.came_from = None   # cli、serve、phone；接入后台没有，那边由 headless/mcp.py 自己记
        self._registry_lock = threading.RLock()
        self._registry_cv = threading.Condition(self._registry_lock)
        self._sessions, self._opening = {}, set()
        self._feeds, self._feed_lock, self._seq = set(), threading.Lock(), 0
        self._modes = {}      # folder key -> transcription mode: the one source, read whenever a child starts (under the registry lock)
        self._tasks = set()   # folder keys with a run_task in progress
        self._talks = {}      # folder key -> messages being handed to it now (ask, tell, answer, resume)
        self._task_answers = {}   # folder key -> question numbers answered while its unattended task runs
        self._last_shutdown = None
        # the software's own program for exporting (plugins/cut): a window hands it to core (shell/main.cjs), headless finds it next
        # to itself, once; found['app'] is None when it is not there (cli says so, the unattended note tells the model not to fall back)
        self.cut_app = find_cut_app()
        self.plugins = PluginsController(env_for=self._plugin_env, real=self.real, user_dir=self.user_dir, key=payment_key())
        self.closed = False

    # ---- 匿名用量统计（shell/telemetry.py）

    def counting(self):
        return _ib.telemetry.one('headless', child_env(self.real, self.env_overrides())) if self.telemetry else None

    def came(self, source=None):
        self.came_from = source or self.came_from
        if self.came_from and (me := self.counting()):
            me.came(self.came_from)

    def did(self, act, step=None):
        """用户那一头做了什么（名单里 act 那组的名字），做成以后才叫。记不下来就算了，不影响干活。"""
        if me := self.counting():
            self.came()
            me.note('n', 'act.' + act)
            if step:
                me.note('step', step)

    def said(self, kind, sent):
        """用户的一句话（kind：say、answer）交出去了。真交到了才记；核心还没回话（pending）、对方闲着先记下（noted）的也算交到了。"""
        sent = sent if isinstance(sent, dict) else {}
        if sent.get('status') not in ('pending', 'noted') and (sent.get('submitted') is False or sent.get('ok') is False or sent.get('status') in ('blocked', 'cancelled', 'crashed', 'unconfirmed')):
            return
        self.did(kind, 'say' if kind == 'say' else None)

    def telemetry_notice(self):
        """头一次没有窗口就用起来的：回一段说明，请调用的那个 AI 转告用户；说过了、关了的回空。只有真的会给人看到时才调。"""
        me = self.counting()
        return me.words() if me else ''

    # ---- environment, sessions, events

    def env_overrides(self, key=None):
        out = dict(CREATOR_USER_DIR=str(self.user_dir))
        out[TELEMETRY_KEY] = 'on' if self.telemetry else 'off'
        if self.cut_app.get('app'):
            out[CUT_APP_KEY] = json.dumps(self.cut_app['app'], ensure_ascii=False)
        mode = self.mode_of(key) if key else None
        if mode:
            out['CREATOR_TRANSCRIBE_MODE'] = mode
        return out

    def mode_of(self, key):
        with self._registry_lock:
            return self._modes.get(key)

    def _plugin_env(self, folder):
        key = folder_key(folder) if folder else None
        return child_env(self.real, self.env_overrides(key))

    def publish(self, key, folder, kind, data):
        with self._feed_lock:
            self._seq += 1
            item = dict(seq=self._seq, t=time.time(), folder=folder, type=kind, data=data)
            for feed in list(self._feeds):
                if feed.folder is None or feed.folder == key:
                    feed.offer(item)

    def subscribe(self, folder=None):
        feed = Feed(folder_key(normalize_folder(folder)) if folder is not None else None)
        with self._feed_lock:
            self._feeds.add(feed)
        with self._registry_lock:
            sessions = list(self._sessions.values())
        for session in sessions:
            session._wake.set()
        return feed

    def unsubscribe(self, feed):
        with self._feed_lock:
            self._feeds.discard(feed)

    def listening(self, key):
        with self._feed_lock:
            return sum(1 for f in self._feeds if f.folder in (None, key))

    def is_open(self, folder):
        key = folder_key(normalize_folder(folder))
        with self._registry_lock:
            return key in self._sessions

    def _acquire(self, folder, create=True, reading=False, auto_prepare=True):
        """(session borrowed for one call, opened now) or (None, False) when it is not open and `create` is off. A reader may borrow a
        session that is closing but not yet sealed; nobody borrows a sealed one. Waits while the same folder is being opened."""
        target = normalize_folder(folder)
        key = folder_key(target)
        end = wait_until(time.monotonic() + OPEN_WAIT)
        with self._registry_cv:
            while True:
                if self.closed:
                    raise Conflict(CLOSED_WHY)
                s = self._sessions.get(key)
                if s is not None:
                    if s.sealed or (s.closing and not reading):
                        raise Conflict(CLOSING_WHY)
                    s.borrows += 1
                    return s, False
                if key not in self._opening:
                    if not create:
                        return None, False
                    break
                left = end - time.monotonic()
                if left <= 0:
                    raise Conflict('这个项目正在打开，等太久了，稍后再试。')
                self._registry_cv.wait(min(left, 0.5))
            if len(self._sessions) + len(self._opening) >= self.max_sessions:
                self._close_idle()
            if len(self._sessions) + len(self._opening) >= self.max_sessions:
                raise Conflict(f'同时打开的项目最多 {self.max_sessions} 个，先关掉一个。')
            self._opening.add(key)
        try:   # opened outside the registry lock: a slow first open of one project never holds up another
            fresh = ProjectSession(self, target, auto_prepare)
            fresh.open()
        except BaseException:
            with self._registry_cv:
                self._opening.discard(key)
                self._registry_cv.notify_all()
            raise
        with self._registry_cv:
            late = self.closed
            if not late:
                self._opening.discard(key)
                fresh.borrows = 1
                self._sessions[key] = fresh
            self._registry_cv.notify_all()
        if late:   # the engine shut down while this one was opening: never publish it; shutdown waits for this close (still opening)
            try:
                fresh.close(stop_jobs=True)
            finally:
                with self._registry_cv:
                    self._opening.discard(key)
                    self._registry_cv.notify_all()
            raise Conflict(CLOSED_WHY)
        return fresh, True

    def _release(self, session):
        with self._registry_cv:
            session.borrows -= 1
            self._registry_cv.notify_all()

    @contextmanager
    def borrow(self, folder, create=True, reading=False, auto_prepare=True):
        """The session for the length of a with block: (session or None, opened now). A borrowed session is never closed under it."""
        s, created = self._acquire(folder, create, reading, auto_prepare)
        try:
            yield s, created
        finally:
            if s is not None:
                self._release(s)

    def session(self, folder, create=True, auto_prepare=True):
        """The open session for a folder, opened (owner.lock taken) when `create`. auto_prepare=False: a new folder opened now is not
        given core's default team on the way (an explicit project_init follows and builds it once)."""
        with self.borrow(folder, create, auto_prepare=auto_prepare) as (s, _):
            return s

    def _close_idle(self):
        """Close the longest idle session nobody uses and nobody opened explicitly (called with the registry lock held)."""
        for key, s in sorted(self._sessions.items(), key=lambda kv: kv[1].last_active_t):
            if s.explicit_open or s.borrows or s.closing or s.busy() or key in self._tasks or self._talks.get(key) or self.listening(key):
                continue
            s.closing = s.sealed = True
            try:
                s.close()
            except Exception:
                s.closing = s.sealed = False
                continue
            self._sessions.pop(key, None)
            self._registry_cv.notify_all()
            return

    @contextmanager
    def _ephemeral(self, folder=None):
        key = folder_key(folder) if folder else None
        bridge = HeadlessBridge(lambda _: None, self.real, lambda: self.env_overrides(key), users=self.users)
        try:
            yield bridge.attach_readonly(folder) if folder is not None else bridge
        finally:
            # 临时查询没有常驻会话来收尾。查询失败或目录检查失败时也得释放读取进程。
            bridge.worker.close()

    def _read(self, folder, op):
        """A read: through the live session when the folder is open (its in-memory runs and sends count), else lock-free."""
        target = normalize_folder(folder)
        with self.borrow(target, create=False, reading=True) as (live, _):
            if live is not None:
                return live.call(op, live.bridge)
        with self._ephemeral(target) as bridge:
            return op(bridge)

    def _write(self, folder, op, auto_prepare=True):
        with self.borrow(folder, create=True, auto_prepare=auto_prepare) as (s, _):
            return s.call(op, s.bridge)

    def _talk(self, folder, kind, op, from_task=False, elsewhere=None, checks_version=None):
        """Hand a message to a project (kind: ask, tell, answer or resume). Whether it may go in and the reservation that keeps an
        unattended task from starting meanwhile are one step under the registry lock; the reservation lasts until the message is
        handed over (begin_task waits for it). While an unattended task owns the project only answer and tell get in (SIDE_OK).
        elsewhere(bridge): what to do when another process holds the project (answer and tell only: hand it to that process's
        running desk through core). checks_version: the approval version the task saw; a check list that moved since stops it."""
        target = normalize_folder(folder)
        key = folder_key(target)
        with self._registry_cv:
            if self.closed:
                raise Conflict(CLOSED_WHY)
            if key in self._tasks and not from_task and kind not in SIDE_OK:
                raise Conflict(TASK_BUSY)
            self._talks[key] = self._talks.get(key, 0) + 1

        def go(b):
            if checks_version is not None:
                now = b.checks_workshop('list', str(b.folder))
                if now.get('needs_approval') or now.get('approval_version') != checks_version:
                    raise ChecksMoved(CHECKS_MOVED)
            return op(b)
        try:
            try:
                with self.borrow(target) as (s, _):
                    return s.call(go, s.bridge)
            except ValueError as error:
                if str(error) != LOCK_HELD or elsewhere is None or kind not in SIDE_OK:
                    raise
            with self._ephemeral(target) as bridge:
                return elsewhere(bridge)
        finally:
            with self._registry_cv:
                left = self._talks.get(key, 1) - 1
                if left > 0:
                    self._talks[key] = left
                else:
                    self._talks.pop(key, None)
                self._registry_cv.notify_all()

    def _hand(self, b, argv):
        """Hand an answer or a note to the desk another process runs for this folder, through core (core/desk/project.py hand), as the
        owner: nothing is opened here and owner.lock is not touched."""
        now = b.state()
        if not now or not now['desk']['alive']:
            raise Conflict(ELSEWHERE_IDLE)
        r = b._run(argv, 30)
        got = _answer_of((r.stdout or '').encode('utf-8')) or {}
        status = got.get('status') if isinstance(got.get('status'), str) else 'unconfirmed'
        return dict(submitted=status in SENT_OK, status=status, why=got.get('why') or '不确定这句话交到没有。', elsewhere=True)

    # ---- project lifecycle

    def open_project(self, folder, *, keep_open=True):
        target = normalize_folder(folder)
        with self.borrow(target) as (s, created):
            if keep_open:
                with self._registry_lock:
                    s.explicit_open = True
            return dict(ok=True, folder=str(s.folder), mode='real' if self.real else 'fake', real=self.real, already_open=not created,
                        initialized=(s.folder / '.creator' / 'project.json').exists())

    def close_project(self, folder, stop_jobs=False, only_if_auto=False):
        """Close an open project: sealed at once (no new borrower, readers included), the calls using it are waited for, then core's
        lock is released while it is still sealed. A failed close leaves the session registered (and its lock held). only_if_auto:
        leave it open if someone opened it explicitly or still uses it (how a run lets go of a project it opened)."""
        target = normalize_folder(folder)
        key = folder_key(target)
        deadline_at = time.monotonic() + CLOSE_WAIT
        with self._registry_cv:
            while key in self._opening:
                left = deadline_at - time.monotonic()
                if left <= 0:
                    raise Conflict('这个项目正在打开，稍后再关。')
                self._registry_cv.wait(min(left, 0.5))
            s = self._sessions.get(key)
            if s is None:
                return dict(ok=True, folder=str(target), closed=False)
            if only_if_auto and (s.explicit_open or s.borrows or s.closing):
                return dict(ok=True, folder=str(target), closed=False, kept_open=True)
            if s.closing:
                raise Conflict('这个项目正在关闭。')
            if not stop_jobs and (s.busy() or key in self._tasks or self._talks.get(key)):
                raise Conflict('这个项目还有活在做：要停下再关就带上 stop_jobs。')
            s.closing = s.sealed = True
        try:
            if stop_jobs and (s.busy() or key in self._tasks):
                try:
                    s.call(s.bridge.cancel, '', 'owner')
                except Exception:
                    pass   # close itself stops what still runs, through core
            with self._registry_cv:
                while s.borrows > 0:
                    left = deadline_at - time.monotonic()
                    if left <= 0:
                        raise Conflict('这个项目还有请求在用，稍后再关。')
                    self._registry_cv.wait(min(left, 0.5))
            s.close(stop_jobs)
        except BaseException:
            with self._registry_cv:
                s.closing = s.sealed = False
                self._registry_cv.notify_all()
            raise
        with self._registry_cv:
            if self._sessions.get(key) is s:
                self._sessions.pop(key)
            self._registry_cv.notify_all()
        return dict(ok=True, folder=str(target), closed=True)

    def list_sessions(self):
        with self._registry_lock:
            sessions = list(self._sessions.values())
        return [s.info() for s in sessions]

    def project_init(self, folder, name=None, base=None, model=None, team_file=None, plugins=None, title=None, trade=None, rules=None):
        """Make the folder a project: the default team (fake mode: a scripted fake viola), or exactly what is named, through core. The
        team file is read once here and handed to core as data. rules: text written as the project's .creator/规矩.md."""
        named = any(v is not None for v in (base, model, team_file, plugins, title, trade))
        team = _team(team_file) if team_file is not None else None
        if not self.real:
            if base not in (None, 'fake'):
                raise ValueError(FAKE_SEAT)
            if isinstance(plugins, list) and any(p not in FAKE_PLUGINS for p in plugins):
                raise ValueError(FAKE_PLUGINS_WHY)
            if team is not None and any(not isinstance(i, dict) or i.get('base') != 'fake' for i in team.values()):
                raise ValueError(FAKE_SEAT)
        if plugins is not None and (not isinstance(plugins, list) or not all(isinstance(p, str) and p for p in plugins)):
            raise ValueError('plugins 要是插件名的列表。')
        if rules is not None and (not isinstance(rules, str) or len(rules.encode('utf-8')) > RULES_MAX):
            raise ValueError('规矩要是一段文字，最多 20 KB。')
        def go(b):
            exists = (b.home / 'project.json').exists()
            if not exists and not named:
                try:
                    b.prepare()
                except _ib.StepProject as error:
                    raise RuntimeError(error.reason) from None
            elif named:
                use_model, use_base = model, base
                if not exists and not self.real:
                    use_base = 'fake'   # a fake engine's new project: a fake viola, never the default real team
                    if not model:
                        script = fenced_meta_path(b.folder, 'shell', 'demo.json')
                        _ib.save(script, DEMO)
                        use_model = str(script)
                b.setup_project(use_base, use_model, team, plugins if plugins is not None else ([] if not self.real and not exists else None),
                                title, trade, name if not exists else None)
            if not exists and (b.home / 'project.json').exists():
                self.did('project', 'project')
            if name and (exists or not named):
                b.core_new('rename', b.folder, name, '--json')
            wrote = write_rules(b.folder, rules) if rules is not None else None
            out = dict(ok=True, folder=str(b.folder), initialized=(b.home / 'project.json').exists(), state=b.state())
            if wrote:
                out['rules'] = wrote
            return out
        return self._write(folder, go, auto_prepare=not named)

    def set_rules(self, folder, text):
        """Write the project's .creator/规矩.md (see write_rules)."""
        return self._write(folder, lambda b: write_rules(b.folder, text))

    def project_rename(self, folder, name):
        if not isinstance(name, str) or not name.strip() or len(name) > 60:
            raise ValueError('名字不能是空的，最多 60 个字。')
        return self._write(folder, lambda b: dict(ok=True, **(b.core_new('rename', b.folder, name, '--json') or {})))

    # ---- state and inspection

    def state(self, folder):
        return self._read(folder, lambda b: b.state())

    def snapshot(self, folder, known=None):
        return self._read(folder, lambda b: b.snapshot(False, known) if (b.home / 'project.json').exists() else None)

    def timeline(self, folder, after=None):
        return self._read(folder, lambda b: b.timeline(after) if (b.home / 'project.json').exists() else dict(events=[], cursor=None))

    def talk(self, folder, known=None):
        return self._read(folder, lambda b: b.talk(known) if (b.home / 'project.json').exists() else None)

    def goal_card(self, folder):
        return self._read(folder, lambda b: b.goal_card(str(b.folder)))

    def files_list(self, folder, rel='', offset=0, limit=1000):
        def go(b):
            inside_project(b.folder, rel)   # no link on the way, nothing hidden, never outside
            return b.list(rel, offset, limit)
        return self._read(folder, go)

    def mobile_timeline(self, folder, episode=None, wait=0.0):
        """手机只读的时间线摘要（headless/mobile.py，格式 docs/手机只读数据.md）。只认项目文件夹，现读现拼；缩略图在后台出，不等。"""
        from . import mobile
        root = self._read(folder, lambda b: Path(b.folder))
        return mobile.timeline_summary(root, episode, wait)

    def mobile_previs(self, folder):
        """手机只读的白模清单：只指向 previs 已经出好的图和小片，不出图。"""
        from . import mobile
        return mobile.previs_summary(self._read(folder, lambda b: Path(b.folder)))

    def files_exists(self, folder, rel=''):
        def go(b):
            try:
                inside_project(b.folder, rel)
            except ValueError:
                return dict(exists=False, dir=False)
            return b.exists(rel)
        return self._read(folder, go)

    def files_find(self, folder, query='', limit=40):
        return self._read(folder, lambda b: b.find(str(query or '')[:200], max(1, min(int(limit), 100))))

    find = files_find

    def refs(self, folder, texts):
        if not isinstance(texts, list):
            raise ValueError('texts 要是一个列表。')
        return self._read(folder, lambda b: b.refs(texts))

    def asset_lineage(self, folder, rel=''):
        def go(b):
            inside_project(b.folder, rel)
            return b.asset_lineage(str(b.folder), rel)
        return self._read(folder, go)

    lineage = asset_lineage

    def _folders(self, folders):
        if not isinstance(folders, list) or len(folders) > 3:
            raise ValueError('最近项目最多三个。')
        return [str(normalize_folder(f)) for f in folders]

    def recent_states(self, folders):
        with self._ephemeral() as bridge:
            return bridge.recent_states(self._folders(folders))

    def recents_summary(self, folders):
        with self._ephemeral() as bridge:
            return bridge.recents_summary(self._folders(folders))

    def plan_peek(self, folders):
        with self._ephemeral() as bridge:
            return bridge.plan_peek(self._folders(folders))

    # ---- team and configuration

    def bases(self, fresh=False):
        with self._ephemeral() as bridge:
            return bridge.bases(fresh is True)

    def caps(self):
        with self._ephemeral() as bridge:
            return bridge.caps()

    def defaults(self):
        with self._ephemeral() as bridge:
            return bridge.defaults()

    def defaults_set(self, data):
        with self._ephemeral() as bridge:
            return bridge.defaults_set(data)

    def defaults_reset(self):
        with self._ephemeral() as bridge:
            return bridge.defaults_reset()

    def presets(self):
        with self._ephemeral() as bridge:
            return bridge.presets()

    def preset_apply(self, folder, role_id, base=None, model=None):
        if not self.real and (base != 'fake' or not model):
            raise ValueError(FAKE_SEAT + '按岗位预设加人时要写 base=fake 和 model。')
        return self._write(folder, lambda b: b.preset_apply(str(b.folder), role_id, base, model))

    def seat(self, folder, op, seat=None, base=None, model=None, title=None, stop=False, trade=None, about=None, read_only=None):
        if not self.real and op in ('add', 'set') and base not in (None, 'fake'):
            raise ValueError(FAKE_SEAT)
        return self._write(folder, lambda b: b.seat(op, seat, base, model, title, stop is True, trade, about, read_only))

    # ---- messages and work

    def ask(self, folder, text, to='viola', card=None, from_task=False, checks_version=None):
        at = time.time()
        got = self._talk(folder, 'ask', lambda b: b.ask(text, to=to or 'viola', card=card), from_task, checks_version=checks_version)
        from . import link
        if link.ENTRY_ASKS and isinstance(got, dict) and got.get('submitted'):   # turned down: no mark, the same words said by the user next are the user's
            try:
                link.mark(folder, 'ask', at=at, who='', words=text)
                link.mark(folder, 'taken', at=at)
            except OSError:
                pass
        return got

    def tell(self, folder, text, to='viola', from_task=False, checks_version=None):
        """A note for a seat. While an unattended task runs it still gets in: core passes it to a seat at work with the next thing it
        sees, and only records it for an idle one (a note never starts work)."""
        to = to or 'viola'

        def elsewhere(b):
            now = b.state() or {}
            if to not in (now.get('names') or {}) or to in ('owner', 'desk'):
                raise ValueError('项目里没有这位成员。')
            if not isinstance(text, str) or not text.strip() or len(text) > 16000:
                raise ValueError('请输入 1 到 16000 字。')
            return self._hand(b, ('tell', b.folder, '--', to, text))
        return self._talk(folder, 'tell', lambda b: b.tell(text, to), from_task, elsewhere, checks_version)

    def answer(self, folder, question, text, to=None, from_task=False, checks_version=None):
        """Answer a question an agent put to the owner. Only a question that is waiting now: core records the answer as the owner's
        (plugins/gen reads exactly that record before anything paid is sent). Allowed while an unattended task runs; when another
        process holds the project, handed to its running desk through core."""
        assert_owner_caller()
        if isinstance(question, str) and question.isdigit():
            question = int(question)
        if type(question) is not int or question < 1:
            raise ValueError('问题编号无效。')
        if not isinstance(text, str) or not text.strip() or len(text) > 16000:
            raise ValueError('请输入 1 到 16000 字。')

        def waiting(b):
            asked = next((m for m in ((b.state() or {}).get('for_owner') or []) if m.get('id') == question), None)
            if asked is None:
                raise ValueError(f'没有等你回答的 {question} 号问题（可能已经答过，或编号不对）。')
            if asked.get('only_user') and (NOT_USER.get() or not self.users):   # the desk turns it down as well; said here at once, whether a desk is at work or not
                raise ValueError(NOT_HERS)
            return asked

        def go(b):
            asked = waiting(b)
            return b.ask(text, question, to=to if isinstance(to, str) else asked.get('sender'))

        def elsewhere(b):
            waiting(b)
            return self._hand(b, ('answer', b.folder, '--', question, text))
        got = self._talk(folder, 'answer', go, from_task, elsewhere, checks_version)
        key = folder_key(normalize_folder(folder))
        with self._registry_lock:
            if key in self._task_answers and (not isinstance(got, dict) or got.get('submitted', True)):
                self._task_answers[key].append(question)
        return got

    def cancel(self, folder, seat='', by='owner'):
        if by not in ('owner', 'desk'):
            raise ValueError('by 只能是 owner 或 desk。')
        return self._read(folder, lambda b: b.cancel(seat or '', by))

    def resume(self, folder, from_task=False, checks_version=None):
        return self._talk(folder, 'resume', lambda b: b.resume(), from_task, checks_version=checks_version)

    def waive(self, folder, name, reason='', scope=None):
        assert_owner_caller()
        return self._read(folder, lambda b: b.waive(name, reason or '', **({'scope': scope} if scope is not None else {})))

    def busy(self, folder):
        key = folder_key(normalize_folder(folder))
        with self._registry_lock:
            s = self._sessions.get(key)
        return dict(busy=bool(s and s.busy()))

    def busy_any(self):
        """The folders with work running or an unattended run in progress (a shutdown that keeps jobs must not drop them)."""
        with self._registry_lock:
            return sorted(str(s.folder) for k, s in self._sessions.items() if s.busy() or k in self._tasks)

    # ---- checks, profile, transcription

    def checks_workshop(self, folder, op, template_id=None, enabled=None, title=None, rule=None, version=None):
        """list, toggle, draft, approve. approve goes to core as the owner (a child without member identity) with the version the
        caller looked at; core itself refuses a link or an oversized check folder."""
        if op not in ('list', 'toggle', 'draft', 'approve'):
            raise ValueError('不认识的操作。')
        if op != 'list':
            assert_owner_caller()
        target = normalize_folder(folder)
        return self._read(target, lambda b: b.checks_workshop(op, str(b.folder), template_id, enabled, title, rule, version))

    def checks_list(self, folder):
        return self.checks_workshop(folder, 'list')

    def user_profile(self, op, item_id=None):
        assert_owner_caller()
        with self._ephemeral() as bridge:
            return bridge.user_profile(op, item_id)

    def transcribe_mode(self, folder, mode=None):
        """The transcription mode of a project: one value, kept here and read by every child started afterwards (core, plugins)."""
        target = normalize_folder(folder)
        key = folder_key(target)
        if mode is not None and mode not in ('timed', 'text'):
            raise ValueError('转写只有 timed（带时间）和 text（纯文字）两种。')
        with self._registry_lock:
            if mode is not None:
                self._modes[key] = mode
            got = self._modes.get(key)
        return dict(ok=True, folder=str(target), mode=got, effective=got or 'timed')

    # ---- plugins

    def material(self, folder, argv, mode=None, timeout=180):
        target = normalize_folder(folder)
        return self.plugins.material(target, argv, mode, None, timeout)

    def gen(self, folder, argv, execute=False, wait_timeout=180):
        return self.plugins.gen(normalize_folder(folder), argv, None, execute, wait_timeout)

    def assets(self, folder, argv, timeout=180):
        return self.plugins.assets(normalize_folder(folder), argv, None, timeout)

    def usage(self, argv, timeout=120):
        return self.plugins.usage(argv, None, timeout)

    def plugin(self, name, folder, argv, timeout=120):
        return self.plugins.run_generic(name, normalize_folder(folder), argv, None, timeout)

    # ---- tasks and shutdown

    def begin_task(self, folder):
        """Own the project for one unattended task. A message still being handed to it is waited for (TALK_WAIT, never past this
        thread's deadline); one that does not finish in time is a Conflict, so a task and a message never both get in."""
        key = folder_key(normalize_folder(folder))
        end = wait_until(time.monotonic() + TALK_WAIT)
        with self._registry_cv:
            while True:
                if self.closed:
                    raise Conflict(CLOSED_WHY)
                if key in self._tasks:
                    raise Conflict('这个项目已经有一件无人值守的任务在跑。')
                if not self._talks.get(key):
                    break
                left = end - time.monotonic()
                if left <= 0:
                    raise Conflict(TALK_PENDING)
                self._registry_cv.wait(min(left, 0.5))
            self._tasks.add(key)
            self._task_answers[key] = []
        return key

    def task_answers(self, key):
        with self._registry_lock:
            return list(self._task_answers.get(key) or [])

    def end_task(self, key):
        with self._registry_cv:
            self._tasks.discard(key)
            self._task_answers.pop(key, None)
            self._registry_cv.notify_all()

    def in_flight(self, pending=0):
        """What still works in this engine (called with the registry lock held): projects opening, unattended tasks, messages being
        handed over, sessions with work or a call using them, and `pending` requests a server accepted but has not answered."""
        out = [f'正在打开：{Path(k).name}' for k in self._opening]
        out += [f'无人值守任务：{Path(k).name}' for k in self._tasks]
        out += [f'正在交话：{Path(k).name}' for k, n in self._talks.items() if n]
        for k, s in self._sessions.items():
            if s.busy():
                out.append(f'有活在做：{s.folder.name}')
            elif s.borrows:
                out.append(f'有请求在用：{s.folder.name}')
        if pending:
            out.append(f'还有 {pending} 个请求没答完')
        return out

    def shutdown(self, stop_jobs=True, pending=0):
        """One state change under the registry lock: with stop_jobs off, anything still working (see in_flight, plugin children and
        background plugin work included) keeps everything as it is and returns kept=True; otherwise no new call gets in, the opening
        sessions settle, and every session is closed (its work stopped through core when stop_jobs). A session still used by a call
        after BORROW_WAIT, or one that cannot be closed, stays registered with its lock and is listed in problems. The result is kept:
        a second call returns it again once nothing is left."""
        with self._registry_cv:
            if not self.closed:
                busy = self.in_flight(pending)
                plugin_work = self.plugins.try_close(force=stop_jobs, refuse=not stop_jobs and bool(busy))
                if not stop_jobs and (busy or plugin_work):
                    return dict(ok=False, kept=True, busy=busy + plugin_work, problems=[], still_open=[str(s.folder) for s in self._sessions.values()],
                                why='还有工作在进行，没有关：要停下再关就带上 stop_jobs。')
                self.closed = True
            elif self._last_shutdown is not None and not self._sessions:
                return self._last_shutdown
        problems = []
        with self._registry_cv:
            end = time.monotonic() + OPEN_WAIT
            while self._opening and time.monotonic() < end:
                self._registry_cv.wait(0.5)
            if self._opening:
                problems.append('有项目一直没打开完。')
            sessions = list(self._sessions.items())
        for key, s in sessions:
            with self._registry_cv:
                if s.closing:
                    problems.append(f'{s.folder.name}：正在关闭。')
                    continue
                s.closing = s.sealed = True
                end = time.monotonic() + BORROW_WAIT
                while s.borrows > 0 and time.monotonic() < end:
                    self._registry_cv.wait(0.2)
                if s.borrows > 0:   # never closed under a call still using it: reported, kept with its lock
                    s.closing = s.sealed = False
                    self._registry_cv.notify_all()
                    problems.append(f'{s.folder.name}：还有请求在用这个项目，没有关。')
                    continue
            try:
                s.close(stop_jobs)
            except Exception as error:
                problems.append(f'{s.folder.name}：{safe_text(error)}')
                with self._registry_cv:
                    s.closing = s.sealed = False
                    self._registry_cv.notify_all()
                continue
            with self._registry_cv:
                if self._sessions.get(key) is s:
                    self._sessions.pop(key)
                self._registry_cv.notify_all()
        self.plugins.close()
        if me := self.counting():
            me.close()
        with self._registry_lock:
            kept = [str(s.folder) for s in self._sessions.values()]
            self._last_shutdown = dict(ok=not problems, kept=False, problems=problems, still_open=kept)
            return dict(self._last_shutdown)


def safe_text(error):
    """Words about an error that are safe to show anyone: the controlled message of headless's own errors, else only its kind."""
    if isinstance(error, (Conflict, NotFound, PermissionError, TimeoutError, _ib.CoreSlow)):
        return str(error).split(_ib.RAW)[0][:300]
    if isinstance(error, _ib.CoreFailed):
        return _ib.CORE_FAILED.rstrip('：') + '。'
    return f'内部错误（{type(error).__name__}）。'


def _team(path):
    try:
        raw = Path(path)
        if linked(raw) or raw.stat().st_size > 1_000_000:
            raise ValueError
        data = json.loads(raw.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        raise ValueError('团队文件读不出来。') from None
    if not isinstance(data, dict):
        raise ValueError('团队文件要写成 {"名字": {"base": ..., "model": ...}}。')
    return data


def job_numbers(folder):
    """The job numbers recorded in a project (fenced: a .creator/jobs that leads out is read as none)."""
    try:
        jobs = fenced_meta_path(folder, 'jobs')
    except ValueError:
        return []
    if not jobs.is_dir() or linked(jobs):
        return []
    return sorted(int(p.name) for p in jobs.iterdir() if p.name.isdigit() and (p / 'job.json').is_file())


def job_files(folder, number):
    """(job.json, result.json) of one job as data; None for what is missing, refused or unreadable."""
    out = []
    for name in ('job.json', 'result.json'):
        try:
            raw = _read_fenced(folder, ('jobs', str(int(number)), name), JOB_MAX)
            out.append(json.loads(raw.decode('utf-8')) if raw is not None else None)
        except ValueError:
            out.append(None)
    return tuple(out)


def job_marks(folder):
    """{job number: (identity and size of its result.json or None, size of its events record or None)}: what a run compares before
    and after to know which jobs it touched (a new result, a result gone, or a job that moved on and left no result)."""
    marks = {}
    for n in job_numbers(folder):
        mark = []
        for name in ('result.json', 'events.jsonl'):
            try:
                st = os.lstat(fenced_meta_path(folder, 'jobs', str(n), name))
                mark.append((st.st_ino, st.st_size, st.st_mtime_ns) if name == 'result.json' else st.st_size)
            except (OSError, ValueError):
                mark.append(None)
        marks[n] = tuple(mark)
    return marks


__all__ = ['HeadlessBridge', 'ProjectSession', 'HeadlessEngine', 'Feed', 'job_numbers', 'job_files', 'job_marks', 'safe_text', 'NotFound', 'Conflict',
           'write_rules', 'deadline', 'budget', 'clean_event', 'contained_run', 'ChecksMoved']
