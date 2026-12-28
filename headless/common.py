"""Shared pieces of headless mode: exit codes, the fake/real decision, path fences, child environments and the bridge loader.

Standard library only; parses as Python 3.11. Nothing here imports core: like the desktop bridge, headless reaches core through its
command line and on-disk records, and reuses shell/interface_bridge.py by import (never by editing it)."""
import ctypes
import enum
import functools
import importlib
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if sys.platform == 'darwin':   # 从终端、从别的 AI 软件起来的没有窗口替它补这两样：和 shell/mac-runtime.cjs、core/onmac.py 是同一处
    os.environ.setdefault('APPDATA', str(Path.home() / 'Library' / 'Application Support'))
    os.environ.setdefault('LOCALAPPDATA', str(Path.home() / 'Library' / 'Application Support' / '小薇' / '本机'))
VERSION = '0.1.0-headless'
# The plugins headless runs, one list for the command line and the controller: OWN have a command of their own, GENERIC go through `plugin`.
OWN_PLUGINS = ('material', 'gen', 'assets', 'usage')
GENERIC_PLUGINS = ('look', 'why', 'wc', 'draftcheck', 'sfx', 'fetch', 'netdisk', 'cut', 'timer', 'anim', 'gfx')
QUOTE_TAG = re.compile(r'（报价单 (Q[0-9a-f]{10})）')   # the same pattern as plugins/gen/store.py TAG_FOUND
USER_DIR_NAME = '小薇'   # the same folder name core/bases/base.py user_dir uses
FAKE_ONLY_WHY = '测试/自查保护模式下（CREATOR_FAKE_ONLY 或 CREATOR_SMOKE）禁止启用真实模型底座。'
LINK_WHY = '路径上有符号链接或目录联接（可能指到外面），无头模式不跟着它读写。'
OUTSIDE_WHY = '路径不在项目文件夹里。'
META_WHY = '项目里的 .creator 指到了项目文件夹外面（符号链接或目录联接），无头模式没有读写它。'
# Identity a member's programs carry. Owner actions taken by headless never pass them on (core turns a member's approve or waive down),
# and a process that carries one may not act as the owner through headless at all (assert_owner_caller).
MEMBER_KEYS = ('CREATOR_SEAT', 'CREATOR_KIT_TOKEN', 'CREATOR_KIT_PASS', 'CREATOR_JOB')
MEMBER_WHY = '成员进程不能以宿主身份调用无头模式或执行用户审批。'
MODE_KEYS = ('CREATOR_BASES', 'CREATOR_FAKE_ONLY')
TELEMETRY_KEY = 'CREATOR_TELEMETRY'   # on or off, always decided by headless (on unless the caller said --telemetry off; the window's own switch is honoured by shell/telemetry.py)
SECRET_ENV_KEYS = ('CREATOR_HEADLESS_TOKEN',)
SECRET_PREFIX = 'CREATOR_HEADLESS_'   # the server's own credentials: never handed to any child (a model could read them)
LOCK_HELD = '另一个窗口正在使用这个项目。'   # shell/interface_bridge.py Bridge.select, when owner.lock is held elsewhere
CUT_APP_KEY = 'CREATOR_CUT_APP'   # [program, app folder]: the software's own program plugins/cut starts to export (a window gets it from shell/main.cjs)
OVERRIDABLE = ('CREATOR_USER_DIR', 'CREATOR_TRANSCRIBE_MODE', TELEMETRY_KEY, CUT_APP_KEY)   # the only variables a session may set for its children
# A Claude Code session that started this process leaves these behind (names only; core/bases/claude.py drops ten of them for its
# members, external launcher scripts that start the software drop the rest). None of them belongs to the software's children: started from a
# Claude session, the members would otherwise work with that session's effort, compaction and messaging settings. ELECTRON_RUN_AS_NODE
# would make the export program (an Electron) run as plain Node.
SESSION_MARKS = ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_CHILD_SESSION', 'CLAUDE_CODE_SESSION_ATTENDED',
                 'CLAUDE_CODE_MESSAGING_SOCKET', 'CLAUDE_CODE_MESSAGING_TOKEN', 'CLAUDE_PID', 'CLAUDE_AGENT_SDK_VERSION', 'CLAUDE_CODE_EXECPATH',
                 'CLAUDE_CODE_CHILD_NOTES_DIR', 'AI_AGENT', 'CLAUDE_EFFORT', 'CLAUDE_CODE_IDLE_COMPACT_MIN_TOKENS')
NEVER_PASSED = SESSION_MARKS + ('ELECTRON_RUN_AS_NODE',)
CLAUDE_DIR_KEY = 'CLAUDE_CONFIG_DIR'   # which Claude Code login a Claude member uses (core/bases/claude.py home(): unset means ~/.claude)
KEEP_CLAUDE_DIR_KEY = 'CREATOR_KEEP_CLAUDE_CONFIG_DIR'   # 1: keep a CLAUDE_CONFIG_DIR that came with a Claude session (--keep-claude-config-dir)
# Fake mode: no real transcriber and no real model program, whatever this machine has configured.
FAKE_STRIP = ('CREATOR_TRANSCRIBE_CMD', 'CREATOR_TRANSCRIBE_TIMED_CMD', 'CREATOR_TRANSCRIBE_TEXT_CMD')
FAKE_SENTINEL = ('CREATOR_CLAUDE', 'CREATOR_CODEX', 'CREATOR_OPENCODE', 'CREATOR_DSH')
NOWHERE = str(ROOT / '.headless-fake-only' / 'no-such-program')
FENCE_MARKS = (LINK_WHY, META_WHY, OUTSIDE_WHY, '指到了项目文件夹外面', '符号链接或目录联接', '链接或目录联接')
RULES_MAX = 20 * 1024   # .creator/规矩.md written by --rules: at most this many bytes
_IMPORT = threading.Lock()
# Controlled words for errors that leave this process (HTTP answers, unattended results): a code and a fixed sentence, never the
# raw exception text (it can carry paths or core's own output).
ERROR_WORDS = dict(
    fence='路径上有链接或目录联接，或指到了项目外面，没有读写。',
    conflict='项目正忙，稍后再试。',
    slow='软件后台太久没回应，电脑可能很忙，稍后再试。',
    core_failed='软件后台运行出错了。',
    refused='请求没有被接受。',
    timeout='时间用完了。',
    internal='内部错误。')


class ExitCode(enum.IntEnum):
    DONE = 0
    ERROR = 1
    WAITING_OWNER = 2   # a question waits for the owner (a paid-generation quote among them)
    QUOTA = 3           # a seat stopped at its quota
    BLOCKED = 4         # unapproved checks, a check that failed, unfinished or stuck work, or a folder fence refusal
    CANCELLED = 5
    TIMEOUT = 124


class NotFound(ValueError):
    """A folder, job or file that is not there (HTTP 404)."""


class Conflict(RuntimeError):
    """The project is busy in a way the caller has to resolve first (HTTP 409)."""


def protected(env=None):
    env = os.environ if env is None else env
    return env.get('CREATOR_SMOKE') == '1' or env.get('CREATOR_FAKE_ONLY') == '1'


def resolve_real_mode(requested_real=None, env=None, default_real=False):
    """Whether real bases may start. Test and smoke runs (CREATOR_FAKE_ONLY or CREATOR_SMOKE) never: asking for real there is an error.
    Otherwise what was asked for, else CREATOR_BASES (real or fake), else `default_real`: the engine as a library keeps fake as its
    default, the command line a person types passes True (cli.mode_of)."""
    env = os.environ if env is None else env
    if protected(env):
        if requested_real is True:
            raise ValueError(FAKE_ONLY_WHY)
        return False
    if requested_real is not None:
        return bool(requested_real)
    said = str(env.get('CREATOR_BASES') or '').strip().lower()
    if said in ('real', 'fake'):
        return said == 'real'
    return bool(default_real)


def mode_reason(requested_real=None, env=None):
    """Why this run is real or fake, as one of: protected (a test or smoke run), flag (--real or --fake), env (CREATOR_BASES), default."""
    env = os.environ if env is None else env
    if protected(env):
        return 'protected'
    if requested_real is not None:
        return 'flag'
    if str(env.get('CREATOR_BASES') or '').strip().lower() in ('real', 'fake'):
        return 'env'
    return 'default'


def electron_program(root=None):
    """The Electron that comes with the software, shell/node_modules/electron/dist/<the name in path.txt> (the same file
    require('electron') reads), in a repository checkout and in a release package alike (the release script copies that folder).
    None when it is not there."""
    package = Path(root or ROOT) / 'shell' / 'node_modules' / 'electron'
    try:
        named = (package / 'path.txt').read_text(encoding='utf-8').strip()
    except (OSError, UnicodeDecodeError):
        named = ''
    for name in dict.fromkeys(n for n in (named, 'electron.exe' if os.name == 'nt' else 'electron') if n):
        rel = Path(name)
        if rel.is_absolute() or '..' in rel.parts:
            continue
        exe = package / 'dist' / rel
        if exe.is_file():
            return exe
    return None


def _given_cut_app(value):
    """A CREATOR_CUT_APP someone set by hand: a JSON list of non-empty strings whose first item is a file. None otherwise."""
    try:
        app = json.loads(value)
    except (TypeError, ValueError):
        return None
    if isinstance(app, list) and app and all(isinstance(a, str) and a for a in app) and Path(app[0]).is_file():
        return app
    return None


def find_cut_app(env=None, root=None):
    """What plugins/cut needs to export from headless: dict(app=[program, app folder] or None, source='env'|'found'|None,
    ignored=True when a hand-set CREATOR_CUT_APP was unusable, missing=[what is not there]). A window gets this value from
    shell/main.cjs ([electron, shell folder] outside a single-file build); headless finds the same two from where it is installed."""
    env = os.environ if env is None else env
    root = Path(root or ROOT)
    given = env.get(CUT_APP_KEY)
    if given:
        app = _given_cut_app(given)
        if app is not None:
            return dict(app=app, source='env', ignored=False, missing=[])
    if sys.platform == 'darwin' and (macos := root.parents[1] / 'MacOS').is_dir():   # root is 小薇.app/Contents/Resources/app: the app's own program, alone (as shell/main.cjs does when packed)
        own = next((p for p in sorted(macos.iterdir()) if p.is_file() and os.access(p, os.X_OK)), None)
        if own is not None:
            return dict(app=[str(own)], source='found', ignored=bool(given), missing=[])
    shell = root / 'shell'
    exe = electron_program(root)
    missing = [] if exe is not None else [str(shell / 'node_modules' / 'electron' / 'dist' / ('electron.exe' if os.name == 'nt' else 'electron'))]
    missing += [str(p) for p in (shell / 'main.cjs', shell / 'cut' / 'headless.cjs') if not p.is_file()]
    if missing:
        return dict(app=None, source=None, ignored=bool(given), missing=missing)
    return dict(app=[str(exe), str(shell)], source='found', ignored=bool(given), missing=[])


def assert_owner_caller(env=None):
    """PermissionError when this process carries a member's identity: it may not act as the owner (approve, answer, waive, serve)."""
    env = os.environ if env is None else env
    if any(str(env.get(k) or '').strip() for k in MEMBER_KEYS):
        raise PermissionError(MEMBER_WHY)


def _withheld(key, real):
    k = key.upper()
    return (k in MEMBER_KEYS + MODE_KEYS + NEVER_PASSED or k.startswith(SECRET_PREFIX) or k in ('CREATOR_TRANSCRIBE_MODE', TELEMETRY_KEY)
            or (not real and (k in FAKE_STRIP or k in FAKE_SENTINEL)))


def session_marks(env=None):
    """The names of the Claude Code session variables in `env` (this process was started from inside a Claude session when any)."""
    env = os.environ if env is None else env
    return sorted(k for k in env if k.upper() in SESSION_MARKS)


def inherited_claude_dir(env=None):
    """CLAUDE_CONFIG_DIR when it came with a Claude session (session_marks) and the owner did not ask to keep it: that is the session's
    own login, not the one the software uses when opened by a double click (~/.claude), so children do not get it. None otherwise."""
    env = os.environ if env is None else env
    given = str(env.get(CLAUDE_DIR_KEY) or '').strip()
    if given and session_marks(env) and env.get(KEEP_CLAUDE_DIR_KEY) != '1':
        return given
    return None


def claude_login(env=None, now=None):
    """Which Claude Code login a Claude member started from `env` (as child_env passes it on) would use, and whether it can be
    used, from the login file alone: no program started, nothing sent, no secret read out (only whether the two tokens are there and
    their expiry times). credentials: ok, expired, missing (no file or no token) or unknown (unreadable, a token in the environment
    instead, or macOS where the login is in the Keychain)."""
    env = os.environ if env is None else env
    now = time.time() if now is None else now
    dropped = inherited_claude_dir(env)
    given = '' if dropped else str(env.get(CLAUDE_DIR_KEY) or '').strip()
    try:
        folder = Path(given).expanduser() if given else Path.home() / '.claude'   # the rule of core/bases/claude.py home()
    except RuntimeError:   # no home folder known to this process
        folder = None
    out = dict(config_dir=str(folder) if folder else '', source='env' if given else 'default', dropped=dropped, exists=bool(folder and folder.is_dir()),
               credentials='unknown', expires_at=None, session_marks=session_marks(env), token_env=bool(env.get('CLAUDE_CODE_OAUTH_TOKEN')))
    if out['token_env'] or sys.platform == 'darwin' or folder is None:
        return out
    try:
        data = json.loads((folder / '.credentials.json').read_text(encoding='utf-8'))
    except FileNotFoundError:
        return dict(out, credentials='missing')
    except (OSError, ValueError):
        return out
    login = data.get('claudeAiOauth') if isinstance(data, dict) else None
    if not isinstance(login, dict) or not (login.get('accessToken') or login.get('refreshToken')):
        return dict(out, credentials='missing')

    def when(key):
        value = login.get(key)
        return value / 1000 if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None
    access, refresh = when('expiresAt'), when('refreshTokenExpiresAt')
    alive = bool(access and access > now) or bool(login.get('refreshToken') and (refresh is None or refresh > now))
    end = refresh or access
    return dict(out, credentials='ok' if alive else 'expired', expires_at=local_time(end, '%Y-%m-%d %H:%M') if end else None)


def local_time(t, fmt):
    """`t` (seconds since the epoch) as local time in `fmt`, or None when this system cannot show it (Windows stops at the year 3000:
    a login file or a quota record that says 9999 raised OSError and took the whole check down)."""
    try:
        return time.strftime(fmt, time.localtime(t))
    except (OverflowError, OSError, ValueError):
        return None


def child_env(real, overrides=None, extra=None, base=None):
    """The environment for one child process started on the owner's behalf: no member identity, no server credential, no inherited
    transcription track, the fake/real decision made explicit (CREATOR_FAKE_ONLY=1 whenever real bases are not allowed; then also no
    real transcriber and every real model program pointed at nothing), then the session's own variables, then `extra`."""
    source = os.environ if base is None else base
    env = {k: v for k, v in source.items() if not _withheld(k, real)}
    if inherited_claude_dir(source):
        env = {k: v for k, v in env.items() if k.upper() != CLAUDE_DIR_KEY}
    if real:
        env['CREATOR_BASES'] = 'real'
    else:
        env['CREATOR_FAKE_ONLY'] = '1'
        env.update({k: NOWHERE for k in FAKE_SENTINEL})
    env.update({k: str(v) for k, v in (overrides or {}).items() if k in OVERRIDABLE and v is not None})
    env.update({k: str(v) for k, v in (extra or {}).items() if not _withheld(k, real) and k.upper() not in OVERRIDABLE})
    env.setdefault('PYTHONIOENCODING', 'utf-8')
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    return env


def linked(path):
    """A symbolic link or any reparse point (a junction too), read without following it; works on Python 3.11."""
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)


def normalize_folder(folder):
    """The real path of an existing project folder that is not itself a link. ValueError (NotFound when missing) otherwise."""
    if not isinstance(folder, (str, os.PathLike)) or not str(folder).strip() or '\x00' in str(folder) or len(str(folder)) > 1000:
        raise ValueError('项目文件夹无效。')
    raw = Path(folder)
    if linked(raw):
        raise ValueError('项目文件夹本身是' + LINK_WHY)
    try:
        path = raw.resolve(strict=True)
    except (OSError, RuntimeError):
        raise NotFound('项目文件夹找不到。') from None
    if not path.is_dir():
        raise ValueError('项目路径不是文件夹。')
    return path


def folder_key(folder):
    return os.path.normcase(str(Path(folder).resolve()))


def _plain(part):
    return isinstance(part, str) and part not in ('', '.', '..') and '\x00' not in part and not re.search(r'[\\/:]', part)


def _walk_fence(top, start, parts, why):
    """Every existing step from `start` down `parts` is no link and resolves inside `top`."""
    here = start
    for part in (None, *parts):
        here = here if part is None else here / part
        if not os.path.lexists(here):
            break
        if linked(here):
            raise ValueError(why)
        try:
            real = here.resolve()
        except (OSError, RuntimeError):
            raise ValueError(why) from None
        if real != top and top not in real.parents:
            raise ValueError(why)
    return start.joinpath(*parts)


def fenced_meta_path(root, *parts):
    """<root>/.creator/<parts>, refused (ValueError) when any existing step is a link or resolves outside the project root."""
    root = Path(root).resolve()
    if not all(_plain(p) for p in parts):
        raise ValueError(META_WHY)
    return _walk_fence(root, root / '.creator', parts, META_WHY)


def fenced_gen_path(root, *parts):
    """<root>/生成/<parts>, checked the same way (the folder plugins/gen keeps its quotes and jobs in)."""
    root = Path(root).resolve()
    if not all(_plain(p) for p in parts):
        raise ValueError(OUTSIDE_WHY)
    return _walk_fence(root, root / '生成', parts, LINK_WHY)


def inside_project(root, rel):
    """A project-relative path inside the project: no empty, nul, '..' or hidden ('.') component, no link on the way, never outside."""
    if not isinstance(rel, str) or len(rel) > 400 or '\x00' in rel:
        raise ValueError('路径无效。')
    root = Path(root).resolve()
    parts = [p for p in rel.replace('\\', '/').split('/') if p not in ('', '.')]
    if any(p == '..' or p.startswith('.') or ':' in p for p in parts):
        raise ValueError(OUTSIDE_WHY)
    return _walk_fence(root, root, parts, LINK_WHY)


def effective_user_dir(user_dir=None, env=None):
    """The user's own folder: the one given, else CREATOR_USER_DIR, else the same default core uses."""
    env = os.environ if env is None else env
    if user_dir:
        return Path(user_dir).resolve()
    if env.get('CREATOR_USER_DIR'):
        return Path(env['CREATOR_USER_DIR']).resolve()
    from core import old_folders   # the folder under the earlier product name moves here the first time
    old_folders.folders(env)
    return Path(env.get('APPDATA') or Path.home() / '.config') / USER_DIR_NAME


def fenced_words(message):
    """Whether an error's words say a folder fence refused it (a link, a junction, outside the project)."""
    return any(mark in str(message or '') for mark in FENCE_MARKS)


def read_rules_file(path):
    """The text of a rules file named on the command line: a regular file that is no link (never followed), at most RULES_MAX bytes,
    the bytes read from the very file checked."""
    raw = Path(path)
    if linked(raw):
        raise ValueError('规矩文件是' + LINK_WHY)
    try:
        with open(raw, 'rb') as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or not os.path.samestat(st, os.lstat(raw)) or linked(raw):
                raise ValueError('规矩文件要是一个普通文件。')
            data = f.read(RULES_MAX + 1)
    except OSError:
        raise ValueError('规矩文件读不出来。') from None
    if len(data) > RULES_MAX:
        raise ValueError('规矩文件最多 20 KB。')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ValueError('规矩文件要是 UTF-8 文字。') from None


def process_started(pid):
    """When process `pid` was created (seconds since the epoch, rounded to 0.01), or None when it is not running or cannot be read.
    A pid with another creation time is another process that reused the number."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    if os.name == 'nt':
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        k.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            code = ctypes.c_ulong()
            if not k.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code)) or code.value != 259:   # STILL_ACTIVE
                return None
            times = [ctypes.c_ulonglong() for _ in range(4)]
            if not k.GetProcessTimes(ctypes.c_void_p(handle), *[ctypes.byref(t) for t in times]):
                return None
            return round((times[0].value - 116444736000000000) / 1e7, 2)
        finally:
            k.CloseHandle(handle)
    if sys.platform == 'darwin':   # 苹果没有 /proc
        from core import onmac
        began = onmac.started(pid)
        return round(began, 2) if began else None
    try:
        os.kill(pid, 0)
    except PermissionError:
        pass
    except OSError:
        return None
    try:
        ticks = os.sysconf('SC_CLK_TCK')
        start = int(Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19]) / ticks
        boot = next(float(line.split()[1]) for line in Path('/proc/stat').read_text().splitlines() if line.startswith('btime'))
        return round(boot + start, 2)
    except (OSError, ValueError, IndexError, StopIteration):
        return 0.0   # running, creation time unknown on this system


def same_process(pid, started):
    """Whether `pid` still runs and is the process created at `started` (within a second)."""
    now = process_started(pid)
    if now is None:
        return False
    if not isinstance(started, (int, float)) or not now:
        return True
    return abs(now - float(started)) <= 1.0


def quote_tag_ids(text):
    """The paid-generation quote ids a question names, in order, each once."""
    return list(dict.fromkeys(QUOTE_TAG.findall(text if isinstance(text, str) else '')))


def flags_no_window():
    return subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


def load_bridge_module():
    """shell/interface_bridge.py as a module, without editing shell/ and without leaving shell/ on sys.path. Its top-level
    `from process_support import ...` needs shell/ importable while it loads; a different module already registered under either
    name is refused rather than silently reused."""
    with _IMPORT:
        shell = ROOT / 'shell'
        for name in ('process_support', 'interface_bridge'):
            have = sys.modules.get(name)
            if have is not None and Path(getattr(have, '__file__', '') or '.').resolve() != (shell / f'{name}.py').resolve():
                raise ImportError(f'已经载入了另一个 {name}，无头模式不混用。')
        if 'interface_bridge' in sys.modules:
            return sys.modules['interface_bridge']
        added = str(shell) not in sys.path
        if added:
            sys.path.insert(0, str(shell))
        try:
            importlib.import_module('process_support')
            return importlib.import_module('interface_bridge')
        finally:
            if added:
                try:
                    sys.path.remove(str(shell))
                except ValueError:
                    pass


@functools.lru_cache(maxsize=1)
def _kernel32():
    from ctypes import wintypes as w
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    k.QueryInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p]
    k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    k.CloseHandle.argtypes = [w.HANDLE]
    return k


def contain_process(process_handle):
    """A new kill-on-close Windows job holding `process_handle` (and everything it starts). The handle is closed again when any
    step fails, so a refused start leaks nothing. None off Windows."""
    if os.name != 'nt':
        return None
    from ctypes import wintypes as w

    class BASIC(ctypes.Structure):
        _fields_ = [('a', ctypes.c_int64), ('b', ctypes.c_int64), ('flags', w.DWORD), ('min', ctypes.c_size_t), ('max', ctypes.c_size_t),
                    ('count', w.DWORD), ('affinity', ctypes.c_size_t), ('priority', w.DWORD), ('scheduling', w.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ('r', 'w', 'o', 'rb', 'wb', 'ob')]

    class EXT(ctypes.Structure):
        _fields_ = [('basic', BASIC), ('io', IO), ('process', ctypes.c_size_t), ('job', ctypes.c_size_t), ('peakprocess', ctypes.c_size_t),
                    ('peakjob', ctypes.c_size_t)]
    k = _kernel32()
    handle = k.CreateJobObjectW(None, None)
    if not handle:
        raise OSError(ctypes.get_last_error(), '无法建立后台进程保护，拒绝启动任务。')
    info = EXT()
    info.basic.flags = 0x2000 | 0x800   # KILL_ON_JOB_CLOSE；BREAKAWAY_OK：只有明说 CREATE_BREAKAWAY_FROM_JOB 的进程（material 的准备进程）才不跟着收
    if not k.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)) or not k.AssignProcessToJobObject(handle, process_handle):
        error = ctypes.get_last_error()
        k.CloseHandle(handle)
        raise OSError(error, '无法建立后台进程保护，拒绝启动任务。')
    return handle


def job_active(guard):
    """Whether anything still runs under a guard: the job's active process count on Windows, the process group on POSIX."""
    if not guard:
        return False
    if isinstance(guard, tuple):
        try:
            os.killpg(guard[1], 0)
            return True
        except (OSError, AttributeError):
            return False

    class ACCOUNTING(ctypes.Structure):   # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        _fields_ = [('user', ctypes.c_int64), ('kernel', ctypes.c_int64), ('this_user', ctypes.c_int64), ('this_kernel', ctypes.c_int64),
                    ('faults', ctypes.c_uint32), ('total', ctypes.c_uint32), ('active', ctypes.c_uint32), ('ended', ctypes.c_uint32)]
    info = ACCOUNTING()
    if not _kernel32().QueryInformationJobObject(guard, 1, ctypes.byref(info), ctypes.sizeof(info), None):
        return True   # unknown: keep the handle rather than kill what may still be working
    return info.active > 0


def close_guard(guard):
    """End everything under a guard: close the kill-on-close job (Windows) or kill the process group (POSIX)."""
    if not guard:
        return
    if isinstance(guard, tuple):
        try:
            os.killpg(guard[1], 9)
        except (OSError, AttributeError):
            pass
        return
    _kernel32().CloseHandle(guard)


def start_contained(argv, **kwargs):
    """Popen started suspended, put in its own kill-on-close job (so nothing it starts outlives that handle), then resumed:
    (process, guard). On POSIX the guard is ('pg', process group) of a new session. End it with close_guard once done."""
    flags = kwargs.pop('creationflags', 0) | flags_no_window()
    if os.name != 'nt':
        proc = subprocess.Popen(argv, creationflags=flags, start_new_session=True, **kwargs)
        return proc, ('pg', proc.pid)
    proc, guard = subprocess.Popen(argv, creationflags=flags | 4, **kwargs), None   # 4: CREATE_SUSPENDED
    try:
        guard = contain_process(int(proc._handle))
        resume = ctypes.WinDLL('ntdll').NtResumeProcess
        resume.argtypes = [ctypes.c_void_p]
        if resume(int(proc._handle)) != 0:
            raise OSError('子进程没能启动。')
    except BaseException:
        proc.kill()
        proc.wait()
        close_guard(guard)
        raise
    return proc, guard
