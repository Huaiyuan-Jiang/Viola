"""Members at low integrity (Windows), off unless the user turned it on: a member's harness and all it starts run with a copy of this
process's token lowered to Low (S-1-16-4096), so the system itself keeps it out of the folders labelled for it, however a command is
spelled. Off (no 低完整性.json in the user's folder, the default), spawn() never comes here and nothing changes.

On, these get a mandatory label, each one written first into 低完整性_清单.json in the user's folder with its whole security descriptor
as it was, so `python -B -m core.bases.lowbox off` puts every one back exactly:
  the user's folder and the preference folders    no read, write or execute below Medium (KEEP_OUT)
  this software's own folder for members           Low may write (LET_WRITE): their temporary folder and each harness's own settings folder
  each project folder, before its first member     Low may write
A harness with no variable to move its settings folder into ours is not started at all while it is on (never quietly started as before).
"""
import ctypes
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from .base import Stop, bind, programs_dir, user_dir, user_file, user_places

SWITCH, LIST = '低完整性.json', '低完整性_清单.json'   # both in the user's folder, which members at low integrity can neither read nor write
GONE = '文件夹已经不在了，从清单里去掉'   # said of a folder that was deleted: nothing is left to put back
KEEP_OUT, LET_WRITE = 'S:(ML;OICI;NRNWNX;;;ME)', 'S:(ML;OICI;NW;;;LW)'
LABELS = dict(keep_out=KEEP_OUT, let_write=LET_WRITE, shut='S:(ML;;NW;;;ME)', let_write_one='S:(ML;;NW;;;LW)')   # the last two: this one only
# A harness whose settings folder members could otherwise write (a settings.json there turns the hooks off, or its login check run by
# the software itself reads it): its root stays Medium, so nothing can be added, swapped or removed there, and only what it writes is open.
# Claude Code runs a whole turn this way; the root files it cannot write (policy and remote settings caches) it does without.
LAYOUT = dict(claude=(('projects', 'sessions', 'session-env', 'shell-snapshots', 'plugins', 'backups', 'cache', 'debug', 'file-history', 'ide',
                       'paste-cache', 'teams', 'todos', 'statsig', 'telemetry', 'tasks', 'image-cache', 'uploads'), ('.claude.json',)))
HOMES = dict(claude='CLAUDE_CONFIG_DIR', codex='CODEX_HOME', gemini='GEMINI_CLI_HOME', codebuddy='CODEBUDDY_CONFIG_DIR',
             dsh='DSH_HOME', fake='FAKE_HOME')   # the variable that moves each harness's own settings folder (core/bases/<name>.py home())
SAFE = (*LAYOUT, 'fake')   # started at low integrity only where its settings folder is shut at the root; fake: the tests' script
LINUX_LAYOUT = dict(
    claude=LAYOUT['claude'],
    codex=(('sessions', 'log', 'cache', 'tmp', 'skills'), ('history.jsonl', 'auth.json')),
    dsh=(('sessions', 'logs', 'cache', 'tmp'), ()),
)
LINUX_SAFE = ('claude', 'codex', 'opencode', 'dsh', 'fake')
MACOS_SAFE = ('claude', 'codex', 'opencode', 'dsh', 'fake')
SEATBELT_BIN = '/usr/bin/sandbox-exec'
BWRAP_CANDIDATES = ('/usr/bin/bwrap', '/bin/bwrap', '/usr/local/bin/bwrap')
BWRAP_ISOLATION = ('--die-with-parent', '--new-session', '--unshare-pid', '--unshare-ipc', '--unshare-uts')
BWRAP_RUNTIME = (
    '/usr', '/bin', '/sbin', '/lib', '/lib64', '/lib32',
    '/etc/alternatives', '/etc/ssl', '/etc/ca-certificates', '/etc/pki',
    '/etc/ld.so.cache', '/etc/ld.so.conf', '/etc/ld.so.conf.d',
    '/etc/passwd', '/etc/group', '/etc/nsswitch.conf', '/etc/hosts',
    '/etc/resolv.conf', '/etc/localtime', '/etc/timezone',
)
BWRAP_SYSTEM_ROOTS = frozenset({'/', '/tmp', '/usr', '/bin', '/sbin', '/lib', '/lib64', '/lib32', '/etc', '/usr/bin', '/usr/lib'})
WHERE = '「设置 → 通用 → 安全隔离」'   # where the user turns it off (shell/ui/settings.js isolationSection)
OFF_COST = '关掉以后，AI 能读到这台电脑上你的账号能读的其他文件，不限于当前项目；设置、密钥这些软件仍会先拦下、每轮核对'
NOT_YET = ('安全隔离开着，{name} 在隔离里起不来（它的设置文件夹还没收好，成员能往里写设置，软件自己查登录时会读到），软件没有起它，也不会不加限制地起它。'
           '要用它：到' + WHERE + '把安全隔离关掉，马上就能用，不用重开软件。' + OFF_COST + '。隔离开着时，只有 Claude Code 的成员能起，而且要另外登录。')
BAD = '{path} 的格式不对：要写成 {{"on": true}} 或 {{"on": false}}。'
OVER = '安全隔离开着，{path} 里面有软件自己的程序、它用的 Python 或用户文件夹，不能让隔离里的成员写，软件没有起它。换一个项目文件夹再试，或到' + WHERE + '把安全隔离关掉。' + OFF_COST + '。'
NOT_OURS = ('{path} 写着打开低完整性，但用户文件夹上没有软件打开时贴的标签，这一份不是在软件里打开时写下的（可能是成员在开关关着时写的），'
            '软件当它关着，成员照常起。要打开，在软件里重新打开一次。')
STRAY = '{path} 在打开低完整性之前就有了，不是这次打开时写的，软件没有照它办：每个文件夹都按现在真实的样子重新记、重新贴。'
OUTSIDE = '安全隔离开着，这条命令的工作文件夹不在已经给隔离里的成员放开的项目里，软件没有起它。要在项目以外的地方干活，到' + WHERE + '把安全隔离关掉。' + OFF_COST + '。'
IN_ON = ('【安全隔离：开着】你现在跑在 Windows 的「低完整性」隔离里：读不到也写不了软件的用户文件夹和「创作者偏好」（设置、密钥、发布账号、你记下的偏好都在里面），'
         '写只能写当前项目文件夹和软件给你的临时文件夹；碰这些地方出现「拒绝访问」「找不到文件」，是安全隔离挡的，不是软件坏了，也不一定是你的命令写错了。'
         '用户让你做的事因为这个做不了时，大白话告诉用户：「这一步被安全隔离挡住了，你可以在软件' + WHERE + '把它关掉再试」，并说清代价：' + OFF_COST + '。'
         '不要自己想办法绕开隔离，也不要劝用户关掉它去做用不着关的事。')
IN_OFF = ('【安全隔离：关着】严格的安全隔离现在是关着的：你能直接读到这台电脑上当前 Windows 账号能读的文件，不限于当前项目。软件的设置、密钥、发布账号和用户的「不用问」，'
          '你要碰时软件会先拦下、每轮结束再核对。用户问起安全或隐私，照实说这个；用户想要更严的隔离，告诉他在软件' + WHERE + '可以打开，'
          '打开以后只有 Claude Code 的成员能用，其他家的 AI 成员（DeepSeek、MiniMax、Codex 等）在隔离里起不来，要另外登录。')
IN_ON_LINUX = ('【安全隔离：开着】你现在跑在 Linux 的 Bubblewrap（bwrap）命名空间沙箱隔离里：根文件系统采用空根白名单挂载，读不到也写不了软件的用户文件夹、'
               '「创作者偏好」、SSH/GPG/云密钥以及宿主目录里的其他文件，写只能写当前项目文件夹和软件给你的临时文件夹；碰这些地方出现「找不到文件」「只读文件系统」「拒绝访问」，'
               '是安全隔离挡的，不是软件坏了，也不一定是你的命令写错了。'
               '用户让你做的事因为这个做不了时，大白话告诉用户：「这一步被安全隔离挡住了，你可以在软件' + WHERE + '把它关掉再试」，并说清代价：' + OFF_COST + '。'
               '不要自己想办法绕开隔离，也不要劝用户关掉它去做用不着关的事。')
IN_OFF_LINUX = ('【安全隔离：关着】Linux Bubblewrap（bwrap）沙箱隔离现在是关着的：你能直接读到这台电脑上当前用户能读的文件，不限于当前项目。软件的设置、密钥、发布账号和用户的「不用问」，'
                '你要碰时软件会先拦下、每轮结束再核对。用户问起安全或隐私，照实说这个；用户想要更严的隔离，告诉他在软件' + WHERE + '可以打开，'
                '打开以后 Claude Code、Codex、OpenCode、DeepSeek 会在独立配置目录与 bwrap 沙箱里运行。')
NOT_YET_LINUX = ('安全隔离开着，{name} 暂不支持在 Linux 沙箱隔离里启动，软件没有起它，也不会不加限制地起它。'
                 '要用它：到' + WHERE + '把安全隔离关掉，马上就能用，不用重开软件。' + OFF_COST + '。')
IN_ON_MACOS = ('【安全隔离：开着】你现在跑在 macOS Seatbelt（sandbox-exec）安全沙箱隔离里：读不到也写不了软件的用户文件夹、'
               '「创作者偏好」、SSH/GPG/云密钥等敏感目录，写只能写当前项目文件夹和软件给你的临时文件夹；碰这些地方出现「Operation not permitted」「拒绝访问」，'
               '是安全隔离挡的，不是软件坏了，也不一定是你的命令写错了。'
               '用户让你做的事因为这个做不了时，大白话告诉用户：「这一步被安全隔离挡住了，你可以在软件' + WHERE + '把它关掉再试」，并说清代价：' + OFF_COST + '。'
               '不要自己想办法绕开隔离，也不要劝用户关掉它去做用不着关的事。')
IN_OFF_MACOS = ('【安全隔离：关着】macOS Seatbelt（sandbox-exec）沙箱隔离现在是关着的：你能直接读到这台电脑上当前用户能读的文件，不限于当前项目。软件的设置、密钥、发布账号和用户的「不用问」，'
                '你要碰时软件会先拦下、每轮结束再核对。用户问起安全或隐私，照实说这个；用户想要更严的隔离，告诉他在软件' + WHERE + '可以打开，'
                '打开以后 Claude Code、Codex、OpenCode、DeepSeek 会在独立配置目录与 Seatbelt 沙箱里运行。')
NOT_YET_MACOS = ('安全隔离开着，{name} 暂不支持在 macOS Seatbelt 沙箱隔离里启动，软件没有起它，也不会不加限制地起它。'
                 '要用它：到' + WHERE + '把安全隔离关掉，马上就能用，不用重开软件。' + OFF_COST + '。')
IN_BAD = '【安全隔离：读不出来】软件读不出安全隔离的开关，这一轮当作不确定；不要替用户判断，让用户到' + WHERE + '看一眼。'
_lock, _on, NOTICES = threading.Lock(), [None], []   # NOTICES: what the user is to be told (the switch or the list was not the software's)
_on_dir = [None]
_bwrap_cache = [None]   # None or (Path | None, reason_str)
_seatbelt_cache = [None]   # None or (Path | None, reason_str)


def _is_linux():
    return sys.platform.startswith('linux')


def _is_darwin():
    return sys.platform == 'darwin'


def _safe_names():
    if _is_linux():
        return LINUX_SAFE
    if _is_darwin():
        return MACOS_SAFE
    return SAFE


def _reset_cache():
    """清空进程内缓存（主要用于测试切换 CREATOR_USER_DIR 时重新读取）。"""
    _on[0] = None
    _on_dir[0] = None
    _bwrap_cache[0] = None
    _seatbelt_cache[0] = None


def own_dir():
    """This software's own folder for members, beside its programs (outside the user's folder): their temp folder and harness settings."""
    return programs_dir().parent / '低完整性'


def sealed():
    """Whether the user's folder carries the label the software puts on when the user turns this on. Members at low integrity can neither
    write the switch nor take this label off; with the switch off they could write the switch but not make the label mean anything more
    than the user turning it on would."""
    try:
        return bool(mine(sddl(user_dir()), 'keep_out'))
    except OSError:
        return False


def mine(text, kind):
    """The software's label of `kind` among the explicit label entries of `text`, as written there (the system may order its rights
    differently from LABELS: NWNRNX), or None."""
    def norm(entry):
        flags, rights, level = re.match(r'\(ML;([A-Z]*);([A-Z]*);;;([\w-]+)\)', entry).groups()
        return flags, frozenset(rights[i:i + 2] for i in range(0, len(rights), 2)), level
    want = norm(LABELS[kind][2:]) if kind in LABELS else None
    return next((e for e in re.findall(r'\(ML;[^)]*\)', _part(text, 'S')[1]) if norm(e) == want), None)


def on():
    """Whether members start in the OS sandbox: the user's switch, read once in this process (a change counts from the next start).
    Windows: only a switch beside the label `on` put on counts (sealed). Linux: switch file inside user_dir() (hidden from bwrap sandboxes)."""
    udir = user_dir()
    if _on_dir[0] != udir:
        _on[0] = None
        _on_dir[0] = udir
    if _on[0] and not (udir / SWITCH).exists():   # turned off while this process runs (the settings page, `lowbox off`): members start as before at once, no restart
        _on[0] = False
    if _on[0] is None:
        path = udir / SWITCH
        if _is_linux() or _is_darwin():
            if not path.exists():
                _on[0] = False
                return False
            try:
                got = user_file(SWITCH, {})
            except Stop as why:
                raise OSError(0, str(why)) from why
            if not isinstance(got, dict) or not isinstance(got.get('on', False), bool):
                raise OSError(0, BAD.format(path=path))
            _on[0] = got.get('on', False)
            return _on[0]
        if os.name != 'nt' or not path.exists():
            _on[0] = False
            return False
        if not sealed():   # off, whatever it says; said unless it says off itself
            try:
                quiet = user_file(SWITCH, {}) == {'on': False}
            except Stop:
                quiet = False
            quiet or NOTICES.append(NOT_OURS.format(path=path))
            _on[0] = False
            return False
        try:
            got = user_file(SWITCH, {})
        except Stop as why:
            raise OSError(0, str(why)) from why
        if not isinstance(got, dict) or not isinstance(got.get('on', False), bool):
            raise OSError(0, BAD.format(path=path))
        _on[0] = got.get('on', False)
    return _on[0]


TITLES = dict(dsh='DeepSeek')   # the name the user knows it by where the harness's own title is its program's


def _title(name):
    if name in TITLES:
        return TITLES[name]
    try:
        from . import get
        return get(name).title or name
    except Exception:   # a name no base has: said by itself
        return name


def told():
    """What a member is told about the isolation when its session starts (desk.opening): on or off, and where the user changes it."""
    if _is_linux():
        try:
            lit = on()
        except OSError:
            return IN_BAD
        if lit:
            return IN_ON_LINUX
        bwrap_path, _ = probe_bwrap()
        return IN_OFF_LINUX if bwrap_path else ''
    if _is_darwin():
        try:
            lit = on()
        except OSError:
            return IN_BAD
        if lit:
            return IN_ON_MACOS
        sb_path, _ = probe_seatbelt()
        return IN_OFF_MACOS if sb_path else ''
    if os.name != 'nt':
        return ''
    try:
        return IN_ON if on() else IN_OFF
    except OSError:
        return IN_BAD


def status():
    """For the settings page: the switch, and which harnesses start while it is on (by the title the user knows them by)."""
    try:
        lit, bad = on(), ''
    except OSError as why:
        lit, bad = False, str(why)
    from . import ALL
    names = [n for n in ALL if n != 'fake']
    if _is_linux():
        bwrap_path, bwrap_reason = probe_bwrap()
        supported = bool(bwrap_path)
        safe = _safe_names()
        return dict(
            ok=True, on=lit, pending=False,
            works=[_title(n) for n in names if n in safe],
            stops=[_title(n) for n in names if n not in safe],
            login='隔离里的 AI 成员使用独立配置目录，需要单独登录',
            notes=list(NOTICES), problem=bad,
            windows=False, supported=supported,
            backend='bwrap' if supported else None,
            bwrap=str(bwrap_path) if bwrap_path else '',
            bwrap_reason=bwrap_reason,
        )
    if _is_darwin():
        sb_path, sb_reason = probe_seatbelt()
        supported = bool(sb_path)
        safe = _safe_names()
        return dict(
            ok=True, on=lit, pending=False,
            works=[_title(n) for n in names if n in safe],
            stops=[_title(n) for n in names if n not in safe],
            login='隔离里的 AI 成员使用独立配置目录，需要单独登录',
            notes=list(NOTICES), problem=bad,
            windows=False, supported=supported,
            backend='seatbelt' if supported else None,
            seatbelt=str(sb_path) if sb_path else '',
            seatbelt_reason=sb_reason,
        )
    return dict(ok=True, on=lit, pending=not lit and _list_path().exists(), works=[_title(n) for n in names if n in SAFE], stops=[_title(n) for n in names if n not in SAFE],
                login='隔离里的 Claude Code 要另外登录', notes=list(NOTICES), problem=bad, windows=os.name == 'nt',
                supported=os.name == 'nt', backend='windows' if os.name == 'nt' else None)


def home(name):
    """Where harness `name` keeps its settings and records while members start in isolation, for the software's own reads of them
    (records, its login look-up); None when off. The software's own environment is never changed."""
    try:
        if name not in _safe_names() or not on():
            return None
        if (_is_linux() or _is_darwin()) and name == 'opencode':
            return own_dir() / 'opencode' / 'config' / 'opencode'
        return own_dir() / name
    except OSError:
        return None


def _project(cwd):
    """The project folder `cwd` lies in, when one already was opened to members at low integrity (its label is there now)."""
    for folder in [Path(cwd).resolve(), *Path(cwd).resolve().parents]:
        try:
            if mine(sddl(folder), 'let_write'):
                return folder
        except OSError:
            continue
    return None


def spawn(name, args, work=None, **kw):
    """Start a member's harness `name` (None: a member's own command, a check it wrote) inside the OS sandbox (Windows Low integrity,
    Linux Bubblewrap, or macOS Seatbelt). Popen-compatible."""
    if _is_linux():
        return _spawn_linux(name, args, work=work, **kw)
    if _is_darwin():
        return _spawn_macos(name, args, work=work, **kw)
    if name is not None and name not in SAFE:
        raise Blocked(0, NOT_YET.format(name=_title(name)))
    if open_to_low := [p for p in kept() if p.exists() and low_may_write(p)]:   # unpacked where Low may write (LocalLow, a labelled folder)
        raise Blocked(0, OVER.format(path=open_to_low[0]))
    own = own_dir()
    own.mkdir(parents=True, exist_ok=True)
    ensure(own, 'let_write')
    for place in user_places():
        if place.is_dir():
            ensure(place, 'keep_out')
            relabel(place)
    if work:
        ensure(work, 'let_write')
        kw['cwd'] = kw.get('cwd') or str(work)   # the caller's own choice (a check's unpacked folder), never one a request names
    elif not kw.get('cwd') or not _project(kw['cwd']):
        raise Blocked(0, OUTSIDE)
    tmp = own / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)
    moved = {}
    if name is not None:
        moved = {HOMES[name]: str(own / name)}
        (own / name).mkdir(parents=True, exist_ok=True)
        if name in LAYOUT:
            shut(own / name, *LAYOUT[name])
    env = dict(kw.pop('env', None) or os.environ, TEMP=str(tmp), TMP=str(tmp), **moved)
    return Low(args, env=env, **kw)


def relabel(folder):
    """Hand the folder's label down again to all it holds: a file made elsewhere and moved in (same drive) keeps its own descriptor and
    no label, which Low may read by its full path. Writing the label back has the system work out every inherited entry anew."""
    _write(folder, label=(False, _part(sddl(folder), 'S')[1]))


# ---- security descriptors ------------------------------------------------------------------------------------------------------------

def _api():
    from ctypes import wintypes as W
    adv, k32 = ctypes.WinDLL('advapi32', use_last_error=True), ctypes.WinDLL('kernel32', use_last_error=True)
    adv.GetNamedSecurityInfoW.argtypes = [W.LPCWSTR, ctypes.c_int, W.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    adv.SetNamedSecurityInfoW.argtypes = [W.LPWSTR, ctypes.c_int, W.DWORD, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    adv.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [ctypes.c_void_p, W.DWORD, W.DWORD, ctypes.POINTER(W.LPWSTR), ctypes.c_void_p]
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [W.LPCWSTR, W.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    adv.GetSecurityDescriptorDacl.argtypes = adv.GetSecurityDescriptorSacl.argtypes = [ctypes.c_void_p, ctypes.POINTER(W.BOOL), ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(W.BOOL)]
    adv.InitializeAcl.argtypes = [ctypes.c_void_p, W.DWORD, W.DWORD]
    adv.OpenProcessToken.argtypes = [W.HANDLE, W.DWORD, ctypes.POINTER(W.HANDLE)]
    adv.DuplicateTokenEx.argtypes = [W.HANDLE, W.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(W.HANDLE)]
    adv.SetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    adv.GetTokenInformation.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD)]
    adv.ConvertStringSidToSidW.argtypes = [W.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(W.LPWSTR)]
    adv.GetLengthSid.argtypes = [ctypes.c_void_p]
    adv.CreateProcessAsUserW.argtypes = [W.HANDLE, W.LPCWSTR, W.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, W.BOOL, W.DWORD, ctypes.c_void_p, W.LPCWSTR,
                                         ctypes.c_void_p, ctypes.c_void_p]
    k32.GetCurrentProcess.restype = W.HANDLE
    k32.CloseHandle.argtypes = k32.ResumeThread.argtypes = [W.HANDLE]
    k32.TerminateProcess.argtypes = [W.HANDLE, W.UINT]
    k32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, W.DWORD, W.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    k32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, W.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    return W, adv, k32


ALL_SI, LABEL_SI = 0x1 | 0x2 | 0x4 | 0x10, 0x10   # owner, group, DACL, label
DACL_SI, P_DACL, U_DACL = 0x4, 0x80000000, 0x20000000


def _fail(code, what):
    raise ctypes.WinError(code, what)


def sddl(path):
    """The folder's owner, group, permissions and integrity label as SDDL text (inherited entries included)."""
    W, adv, _ = _api()
    sd = ctypes.c_void_p()
    if code := adv.GetNamedSecurityInfoW(str(path), 1, ALL_SI, None, None, None, None, ctypes.byref(sd)):
        _fail(code, f'GetNamedSecurityInfo {path}')
    text = W.LPWSTR()
    if not adv.ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, ALL_SI, ctypes.byref(text), None):
        _fail(ctypes.get_last_error(), 'ConvertSecurityDescriptorToStringSecurityDescriptor')
    return text.value


def _part(text, kind, inherited=False):
    """(protected, entries as SDDL) of the D: or S: part of `text`: the explicit ones, inherited (ID) ones too when asked (left out when
    writing back: the parent gives those)."""
    depth, at = 0, {}
    for i, ch in enumerate(text):   # O: G: D: S: outside any entry; a SID or alias before them never holds a colon
        depth += (ch == '(') - (ch == ')')
        if not depth and ch in 'OGDS' and text[i + 1:i + 2] == ':':
            at[ch] = i
    if kind not in at:
        return False, ''
    part = text[at[kind] + 2:min([j for j in at.values() if j > at[kind]] or [len(text)])]
    aces = [a for a in re.findall(r'\(([^)]*)\)', part) if inherited or 'ID' not in a.split(';')[1]]
    return 'P' in re.match(r'[A-Z]*', part).group(0), ''.join(f'({a})' for a in aces)


def same(a, b):
    """Whether two descriptors say the same: owner, permissions in order, label. An empty label written back reads S:AINO_ACCESS_CONTROL
    where there was no S: part before, both no label; a DACL that inherits nothing may come back marked protected, the same entries."""
    def norm(text):
        return re.match(r'O:(.*?)(?:G:|D:|S:|$)', text).group(1), _part(text, 'D', True)[1], _part(text, 'S', True)[1]
    return norm(a) == norm(b)


def _write(path, dacl=None, label=None):
    """Write the explicit DACL and/or label given as (protected, SDDL entries); the inherited ones the system recomputes."""
    W, adv, _ = _api()
    keep, info, dl, sl = [], 0, None, None
    for kind, part in (('D', dacl), ('S', label)):
        if part is None:
            continue
        protected, aces = part
        if aces or kind == 'D':
            sd = ctypes.c_void_p()
            if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(f'{kind}:{"P" if protected else ""}{aces}', 1, ctypes.byref(sd), None):
                _fail(ctypes.get_last_error(), f'ConvertStringSecurityDescriptor {kind}')
            acl, present, defaulted = ctypes.c_void_p(), W.BOOL(), W.BOOL()
            (adv.GetSecurityDescriptorDacl if kind == 'D' else adv.GetSecurityDescriptorSacl)(sd, ctypes.byref(present), ctypes.byref(acl), ctypes.byref(defaulted))
            keep.append(sd)
        else:   # no label of its own: an empty one, so only what the parent gives is left
            buf = ctypes.create_string_buffer(64)
            adv.InitializeAcl(buf, 64, 2)
            keep.append(buf)
            acl = ctypes.cast(buf, ctypes.c_void_p)
        if kind == 'D':
            dl, info = acl, info | DACL_SI | (P_DACL if protected else U_DACL)
        else:
            sl, info = acl, info | LABEL_SI   # never the SACL's protection bit: that one needs the audit privilege (1314)
    if code := adv.SetNamedSecurityInfoW(str(path), 1, info, None, None, dl, sl):
        _fail(code, f'SetNamedSecurityInfo {path}')


def _me():
    W, adv, k32 = _api()
    h, n = W.HANDLE(), W.DWORD()
    adv.OpenProcessToken(k32.GetCurrentProcess(), 0x8, ctypes.byref(h))   # TOKEN_QUERY
    adv.GetTokenInformation(h, 1, None, 0, ctypes.byref(n))
    buf = ctypes.create_string_buffer(n.value)
    ok = adv.GetTokenInformation(h, 1, buf, n, ctypes.byref(n))
    k32.CloseHandle(h)
    if not ok:
        _fail(ctypes.get_last_error(), 'GetTokenInformation TokenUser')
    text = W.LPWSTR()
    adv.ConvertSidToStringSidW(ctypes.c_void_p(ctypes.c_void_p.from_buffer(buf).value), ctypes.byref(text))   # TOKEN_USER starts with the SID's address
    return text.value


def _label(path, item, items):
    """Put the label on. Where this user may not change the label (on a second drive a user has Modify, not full control), first give
    this user full control of the folder itself, which an owner may always do: written into the list before it is done."""
    try:
        return _write(path, label=(False, LABELS[item['kind']][2:]))
    except OSError as error:
        if getattr(error, 'winerror', None) != 5:
            raise
    item['widened'] = True
    _save(items)
    _write(path, dacl=_dacl(sddl(path), f'(A;OICI;FA;;;{_me()})'))
    _write(path, label=(False, LABELS[item['kind']][2:]))


def _dacl(text, more=''):
    """The explicit DACL of `text` to write back, `more` after any explicit deny as the order wants; kept protected when it inherits
    nothing (written unprotected it would take in what the parent hands down)."""
    protected, aces = _part(text, 'D')
    return protected or aces == _part(text, 'D', True)[1], aces + more


# ---- the list of what was labelled, and putting it back ------------------------------------------------------------------------------

def _list_path():
    return user_dir() / LIST


def load():
    """What was labelled, as written in the list (the software's own file); none when there is no list."""
    try:
        return json.loads(_list_path().read_text(encoding='utf-8'))['items']
    except FileNotFoundError:
        return []


def _save(items):
    path = _list_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'{LIST}.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(dict(version=1, items=items), ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, path)


def kept():
    """What a folder members may write must never hold: this software's own code (from the repository or installed), the Python it runs
    on, the user's folder. Members change nothing of the software that the software then runs at its own level."""
    return [Path(__file__).resolve().parents[2], Path(sys.prefix), Path(sys.executable).parent, user_dir()]


def shut(home, folders, files):
    """A settings folder members may not add to or change at its root (LAYOUT); what was written there before it was shut goes."""
    for name in ('settings.json', 'settings.local.json'):   # the software never writes these: one there is not ours
        (home / name).unlink(missing_ok=True)
    ensure(home, 'shut')
    for name in folders:
        (home / name).mkdir(exist_ok=True)
        ensure(home / name, 'let_write')
    for name in files:
        if not (home / name).exists():
            (home / name).write_text('{}', encoding='utf-8')
        ensure(home / name, 'let_write_one')


def low_may_write(path):
    """Whether its label (its own or handed down) lets a Low process write it; no label is Medium, which keeps Low from writing."""
    return any(lv in ('LW', 'S-1-16-4096', 'S-1-16-0') and 'NW' in rights for rights, lv in
               re.findall(r'\(ML;[A-Z]*;([A-Z]*);;;([\w-]+)\)', _part(sddl(path), 'S', True)[1]))


def ensure(folder, kind):
    """Label `folder` (keep_out / let_write), its descriptor written to the list first. Labelled before (done): nothing. Left half done by a
    crash (pending): labelled again, the descriptor kept from before the first try. Safe to call again any time."""
    path = Path(folder).resolve()
    if kind == 'let_write' and any(Path(p).resolve().is_relative_to(path) for p in kept()):
        raise Blocked(0, OVER.format(path=path))
    with _lock:
        items = load()
        item = next((i for i in items if os.path.normcase(i['path']) == os.path.normcase(str(path))), None)
        if item and item['state'] == 'done' and item.get('kind') == kind:
            if mine(sddl(path), kind):
                return
            NOTICES.append(f'清单里说 {path} 已经贴好，文件夹上其实没有软件的标签，清单被改过；这次照文件夹真实的样子贴上了。')
            item.update(before=sddl(path), widened=False, state='pending')   # listed as done, not labelled: a list a member wrote while the switch was
            _save(items)   # off; what the folder holds now is what a restore puts back, never what that list says
        if item and item.get('kind') != kind:   # a folder labelled one way now wanted the other: labelled again, its first descriptor kept for the restore
            item.update(kind=kind, state='pending')
            _save(items)
        if not item:
            item = dict(path=str(path), kind=kind, before=sddl(path), widened=False, state='pending')
            items.append(item)
            _save(items)
        _label(path, item, items)
        item['state'] = 'done'
        _save(items)


def restore():
    """Take off every folder in the list what labelling it added, last labelled first: the software's own label and, where it had to widen
    first, the one full-control entry it gave this user. Nothing the list says a folder was is ever written back (a member can
    write the list while the switch is off). Each one taken off is taken off the list, and so is a folder that was deleted; one whose disk
    or place on the network is away stays on it, for the next try. Returns (path, why) of what could not be, and of a
    folder that now differs from what the list says it was before (the list or the folder changed meanwhile): said, never written."""
    problems = []
    with _lock:
        items = load()
        for item in reversed(list(items)):
            path = Path(item['path'])
            if not path.exists():
                if Path(path.anchor).exists():   # the drive or the share it was on is here, the folder is not
                    items.remove(item)
                    problems.append((item['path'], GONE))
                else:
                    problems.append((item['path'], '暂时找不到文件夹，已保留还原记录。请接回硬盘后重试。'))
                continue
            try:
                now = sddl(path)
                ours = mine(now, item.get('kind'))
                theirs = not ours   # never labelled by the software: nothing of it is touched
                if not theirs:
                    _write(path, label=(False, _part(now, 'S')[1].replace(ours, '', 1)))
                elif item.get('state') == 'done':   # pending: a crash before its label went on, nothing to take off
                    problems.append((item['path'], '清单说软件给它贴过标签，文件夹上没有软件的标签，清单可能被改过；没有动它，从清单里去掉'))
                given = f'(A;OICI;FA;;;{_me()})'
                if not theirs and item.get('widened') and given in _part(now, 'D')[1]:
                    _write(path, dacl=(lambda p, a: (p, a.replace(given, '', 1)))(*_dacl(now)))
                if not theirs and item.get('before') and not same(after := sddl(path), item['before']):
                    problems.append((item['path'], f'摘掉软件的标签以后，和清单里记的贴之前的样子对不上（清单或这个文件夹的权限后来被改过），没有照清单写回：清单记的 {item["before"]}，现在 {after}'))
            except OSError as error:
                problems.append((item['path'], f'还原不了：{error}'))
                continue
            items.remove(item)
        if items:
            _save(items)
        else:
            _list_path().unlink(missing_ok=True)
    return problems


def turn_on():
    """The user's command: enable OS isolation (Windows mandatory labels + switch, Linux bwrap, or macOS Seatbelt)."""
    if _is_linux():
        bwrap_path, reason = probe_bwrap(force=True)
        if not bwrap_path:
            raise Blocked(0, f'Linux 安全隔离不可用：{reason}')
        own = own_dir()
        (own / 'tmp').mkdir(parents=True, exist_ok=True)
        udir = user_dir()
        udir.mkdir(parents=True, exist_ok=True)
        path = udir / SWITCH
        tmp = path.with_name(f'{SWITCH}.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(dict(on=True, backend='bwrap'), ensure_ascii=False), encoding='utf-8')
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
        _on[0] = True
        _on_dir[0] = udir
        return
    if _is_darwin():
        sb_path, reason = probe_seatbelt(force=True)
        if not sb_path:
            raise Blocked(0, f'macOS Seatbelt 安全隔离不可用：{reason}')
        own = own_dir()
        (own / 'tmp').mkdir(parents=True, exist_ok=True)
        udir = user_dir()
        udir.mkdir(parents=True, exist_ok=True)
        path = udir / SWITCH
        tmp = path.with_name(f'{SWITCH}.{os.getpid()}.tmp')
        tmp.write_text(json.dumps(dict(on=True, backend='seatbelt'), ensure_ascii=False), encoding='utf-8')
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
        _on[0] = True
        _on_dir[0] = udir
        return
    own = own_dir()
    (own / 'tmp').mkdir(parents=True, exist_ok=True)
    user_dir().mkdir(parents=True, exist_ok=True)
    if _list_path().exists() and not sealed():   # a list from before it was on is not the software's: each folder judged by its own label
        NOTICES.append(STRAY.format(path=_list_path()))
    ensure(own, 'let_write')
    for place in user_places():
        if place.is_dir():
            ensure(place, 'keep_out')
    (user_dir() / SWITCH).write_text(json.dumps(dict(on=True)), encoding='utf-8')


def turn_off():
    """The user's command: the switch removed first, then everything in the list put back."""
    (user_dir() / SWITCH).unlink(missing_ok=True)
    _on[0] = False
    _on_dir[0] = user_dir()
    if _is_linux() or _is_darwin():
        return []
    return restore()


# ---- starting a process at low integrity ---------------------------------------------------------------------------------------------

def _low_token():
    W, adv, k32 = _api()
    h, dup, sid = W.HANDLE(), W.HANDLE(), ctypes.c_void_p()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x02000000, ctypes.byref(h)):   # MAXIMUM_ALLOWED
        _fail(ctypes.get_last_error(), 'OpenProcessToken')
    try:
        if not adv.DuplicateTokenEx(h, 0x02000000, None, 2, 1, ctypes.byref(dup)):   # SecurityImpersonation, TokenPrimary
            _fail(ctypes.get_last_error(), 'DuplicateTokenEx')
    finally:
        k32.CloseHandle(h)
    adv.ConvertStringSidToSidW('S-1-16-4096', ctypes.byref(sid))
    label = (ctypes.c_void_p * 2)(sid.value, 0x20)   # TOKEN_MANDATORY_LABEL: the SID and SE_GROUP_INTEGRITY
    if not adv.SetTokenInformation(dup, 25, label, ctypes.sizeof(label) + adv.GetLengthSid(sid)):   # TokenIntegrityLevel
        k32.CloseHandle(dup)
        _fail(ctypes.get_last_error(), 'SetTokenInformation TokenIntegrityLevel')
    return dup


class Blocked(OSError):
    """The software did not start a member because the isolation is on (every case in spawn()); its words are for the user as they are."""


class Low(subprocess.Popen):
    """subprocess.Popen whose child runs at low integrity: pipes, wait, exit code, kill as usual. Started suspended, put into its own job
    object (base.bind: a stop ends the whole tree) and only then let go, so nothing it starts is ever outside the job; it inherits only its
    three standard handles."""

    def _execute_child(self, args, executable, preexec_fn, close_fds, pass_fds, cwd, env, startupinfo, creationflags, shell,
                       p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite, *unused):
        W, adv, k32 = _api()

        class SI(ctypes.Structure):
            _fields_ = [('cb', W.DWORD), ('r', W.LPWSTR), ('desk', W.LPWSTR), ('title', W.LPWSTR), *[(f'd{i}', W.DWORD) for i in range(7)],
                        ('flags', W.DWORD), ('show', W.WORD), ('r2', W.WORD), ('r3', ctypes.c_void_p), ('stdin', W.HANDLE), ('stdout', W.HANDLE),
                        ('stderr', W.HANDLE), ('attrs', ctypes.c_void_p)]

        class PI(ctypes.Structure):
            _fields_ = [('process', W.HANDLE), ('thread', W.HANDLE), ('pid', W.DWORD), ('tid', W.DWORD)]

        line = ctypes.create_unicode_buffer(args if isinstance(args, str) else subprocess.list2cmdline(args), 32768)
        si, pi = SI(cb=ctypes.sizeof(SI)), PI()
        given = [int(h) for h in (p2cread, c2pwrite, errwrite) if h not in (-1, None)]
        std = bool(given)   # any one given (stdout piped while there is no stdin, in a window): the child gets those, never none of them
        flags = creationflags | 0x4 | 0x400 | 0x80000   # CREATE_SUSPENDED, CREATE_UNICODE_ENVIRONMENT, EXTENDED_STARTUPINFO_PRESENT
        handles = self._filter_handle_list(given) if std else []
        size = ctypes.c_size_t()
        k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attrs = ctypes.create_string_buffer(size.value)
        listed = (W.HANDLE * max(len(handles), 1))(*handles)
        if handles:
            if not (k32.InitializeProcThreadAttributeList(attrs, 1, 0, ctypes.byref(size)) and
                    k32.UpdateProcThreadAttribute(attrs, 0, 0x20002, listed, ctypes.sizeof(W.HANDLE) * len(handles), None, None)):   # HANDLE_LIST
                _fail(ctypes.get_last_error(), 'UpdateProcThreadAttribute')
            si.attrs = ctypes.cast(attrs, ctypes.c_void_p)
            si.flags, si.stdin, si.stdout, si.stderr = 0x100, *(0 if h in (-1, None) else int(h) for h in (p2cread, c2pwrite, errwrite))   # STARTF_USESTDHANDLES
        text = ''.join(f'{k}={v}\0' for k, v in sorted((env if env is not None else os.environ).items(), key=lambda kv: kv[0].upper())) + '\0'
        block = ctypes.create_unicode_buffer(text, len(text))
        sys.audit('subprocess.Popen', executable, line.value, cwd, env)
        token = _low_token()
        try:
            ok = adv.CreateProcessAsUserW(token, executable and os.fsdecode(executable), line, None, None, bool(handles), flags, block,
                                          cwd and os.fsdecode(cwd), ctypes.byref(si), ctypes.byref(pi))
            error = ctypes.get_last_error()
        finally:
            k32.CloseHandle(token)
            handles and k32.DeleteProcThreadAttributeList(attrs)
            self._close_pipe_fds(p2cread, p2cwrite, c2pread, c2pwrite, errread, errwrite)
        if not ok:
            _fail(error, 'CreateProcessAsUser')
        self._child_created, self._handle, self.pid = True, subprocess.Handle(pi.process), pi.pid
        try:
            bind(self)
            k32.ResumeThread(pi.thread)
        except BaseException:   # never left suspended and outside its job
            k32.TerminateProcess(pi.process, 1)
            raise
        finally:
            k32.CloseHandle(pi.thread)


# ---- Linux Bubblewrap (bwrap) sandbox ------------------------------------------------------------------------------------------------

def _runtime_mount_args(network=True):
    """空根白名单下的最小系统运行时只读挂载参数。"""
    out = []
    for p in BWRAP_RUNTIME:
        if not network and p == '/etc/resolv.conf':
            continue
        if os.path.exists(p):
            out.extend(('--ro-bind', p, p))
    return out


def trusted_binary(candidate):
    """校验系统 bwrap 可执行文件及所有祖先目录的类型、所有者与写权限（防 PATH/目录投毒）。"""
    cand = Path(candidate)
    if not os.path.lexists(cand) or not os.path.exists(cand):
        raise FileNotFoundError(2, 'not found', str(candidate))
    real = Path(os.path.realpath(cand))
    system_owner = os.stat('/').st_uid
    parts = [real, *real.parents]
    for part in parts:
        st = os.lstat(part)
        expected = stat.S_ISREG(st.st_mode) if part == real else stat.S_ISDIR(st.st_mode)
        if not expected or (st.st_mode & 0o022) != 0 or st.st_uid not in (0, system_owner):
            raise PermissionError(f'沙箱程序路径类型、所有者或权限不可信：{part}')
    return real


def try_probe(bwrap_path):
    """2 秒超时探针：执行最小 bwrap 命名空间隔离验证内核 userns 可用。"""
    true_bin = '/bin/true' if os.path.exists('/bin/true') else '/usr/bin/true'
    cmd = [
        str(bwrap_path), *BWRAP_ISOLATION,
        *_runtime_mount_args(network=False),
        '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp',
        '--', true_bin,
    ]
    proc = subprocess.Popen(
        cmd,
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        rc = proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.kill()
        except OSError:
            pass
        proc.wait()
        raise TimeoutError('bwrap 探针超时（2 秒）') from None
    return rc == 0


def probe_bwrap(force=False):
    """探测并返回 (可信 bwrap 路径或 None, 失败原因)。结果在进程内缓存。"""
    if not _is_linux():
        return None, '当前平台不是 Linux，不支持 Bubblewrap 沙箱'
    if not force and _bwrap_cache[0] is not None:
        return _bwrap_cache[0]
    reason = '系统安装目录中未找到 bwrap（请安装 bubblewrap）'
    for candidate in BWRAP_CANDIDATES:
        try:
            path = trusted_binary(candidate)
        except FileNotFoundError:
            continue
        except OSError as exc:
            reason = f'拒绝使用 {candidate}（{exc}）'
            continue
        try:
            if try_probe(path):
                _bwrap_cache[0] = (path, '')
                return _bwrap_cache[0]
            reason = 'bwrap 探针失败，可能受用户命名空间或容器限制'
        except (OSError, TimeoutError) as exc:
            reason = f'无法完成 bwrap 探针（{exc}）'
    _bwrap_cache[0] = (None, reason)
    return _bwrap_cache[0]


def _linux_project(cwd):
    """未显式传入 work 时，向上找所属的 Viola 项目目录（含 .creator/project.json）。"""
    try:
        cur = Path(cwd).resolve()
    except OSError:
        return None
    for folder in (cur, *cur.parents):
        if (folder / '.creator' / 'project.json').is_file():
            return folder
    return None


def _is_broad_user_dir(path, home_real):
    """绝不把宿主根目录或整个 $HOME/.local/.config 作为只读工具根目录挂进沙箱。"""
    p = Path(path)
    broad = {
        Path('/'), Path('/home'), Path('/root'), Path('/tmp'), Path('/var'), Path('/run'),
        home_real, home_real / '.local', home_real / '.local' / 'share',
        home_real / '.config', home_real / '.cache',
    }
    return p in broad


def _tool_mount_root(exe_path, home_real):
    """为宿主非系统目录中的可执行文件挑选最小安全的只读挂载根（绝不挂载整个 $HOME）。"""
    p = Path(exe_path)
    if not p.exists():
        return None
    for sys_root in ('/usr', '/bin', '/sbin', '/lib', '/lib64', '/lib32'):
        try:
            if p.is_relative_to(Path(sys_root)):
                return None   # 已由系统运行时挂载覆盖
        except ValueError:
            pass
    parent = p.parent
    # 若可执行文件位于 .../bin/xxx，向上取一层（例如 ~/.nvm/versions/node/v22.x 或 ~/.local/share/uv/python/cpython-...）
    if parent.name == 'bin' and not _is_broad_user_dir(parent.parent, home_real):
        return parent.parent
    if not _is_broad_user_dir(parent, home_real):
        return parent
    return p   # 退化为只挂单个可执行文件本身


def _linux_ro_mounts(argv, env, home_real):
    """收集沙箱内需要的只读挂载（Viola 仓库、.venv、uv Python 安装含符号链接中间层、programs_dir、目标 CLI）。"""
    mounts = []

    def add(p, resolve=True):
        if p is None:
            return
        try:
            rp = Path(p).resolve() if resolve else Path(os.path.abspath(p))
        except OSError:
            return
        if not rp.exists() or _is_broad_user_dir(rp, home_real):
            return
        for sys_root in ('/usr', '/bin', '/sbin', '/lib', '/lib64', '/lib32'):
            try:
                if rp.is_relative_to(Path(sys_root)):
                    return
            except ValueError:
                pass
        mounts.append(rp)

    def add_exe_chain(exe_path):
        """追踪可执行文件的符号链接链（含 uv 的 cpython-3.13 -> cpython-3.13.18 中间层链接），全部只读挂载。"""
        cur = Path(os.path.abspath(exe_path))
        seen = set()
        for _ in range(16):
            key = str(cur)
            if key in seen or not os.path.lexists(cur):
                break
            seen.add(key)
            # 先挂载未 resolve 的路径根（保留中间符号链接路径名），再挂载 resolve 后的真实目标根
            root_raw = _tool_mount_root(cur, home_real)
            if root_raw is not None:
                add(root_raw, resolve=False)
            if cur.exists():
                real_p = Path(os.path.realpath(cur))
                root_real = _tool_mount_root(real_p, home_real)
                if root_real is not None:
                    add(root_real, resolve=True)
            if cur.is_symlink():
                target = os.readlink(cur)
                cur = Path(os.path.abspath(target if os.path.isabs(target) else cur.parent / target))
            else:
                break

    # Viola 仓库与当前 Python / .venv / uv 真实安装目录
    add(Path(__file__).resolve().parents[2])
    add(Path(sys.prefix), resolve=False)
    add(Path(sys.prefix), resolve=True)
    add(Path(sys.base_prefix), resolve=False)
    add(Path(sys.base_prefix), resolve=True)
    add_exe_chain(sys.executable)

    # 软件代装程序目录（如 programs/opencode、programs/dsh、programs/ffmpeg、programs/asr）
    pdir = programs_dir()
    if pdir.is_dir():
        add(pdir)

    # 被调用的 CLI 及其 symlink 链
    if argv:
        first = str(argv[0])
        resolved = first if os.path.isabs(first) else shutil.which(first, path=env.get('PATH'))
        if resolved and os.path.lexists(resolved):
            add_exe_chain(resolved)

    # 排序去重，跳过已被祖先目录覆盖的子路径
    unique = []
    for m in sorted(set(mounts), key=lambda x: len(x.parts)):
        if any(m.is_relative_to(prev) for prev in unique):
            continue
        unique.append(m)
    return unique


def _linux_prepare_member_home(name, own):
    """为指定 AI 成员准备隔离配置目录，返回 (env_updates, ro_binds, rw_binds)。"""
    if name is None:
        return {}, [], []
    if name == 'opencode':
        base = own / 'opencode'
        cfg, data, cache, state = base / 'config', base / 'data', base / 'cache', base / 'state'
        for d in (cfg / 'opencode', data, cache, state):
            d.mkdir(parents=True, exist_ok=True)
        env_up = {
            'XDG_CONFIG_HOME': str(cfg),
            'XDG_DATA_HOME': str(data),
            'XDG_CACHE_HOME': str(cache),
            'XDG_STATE_HOME': str(state),
        }
        # config 目录只读挂载（防篡改 opencode.json 关闭约束），data/cache/state 可写
        return env_up, [cfg], [data, cache, state]
    mdir = own / name
    mdir.mkdir(parents=True, exist_ok=True)
    env_up = {HOMES[name]: str(mdir)}
    if name in LINUX_LAYOUT:
        folders, files = LINUX_LAYOUT[name]
        if name == 'claude':
            for bad_cfg in ('settings.json', 'settings.local.json'):
                (mdir / bad_cfg).unlink(missing_ok=True)
        rw = []
        for sub in folders:
            sd = mdir / sub
            sd.mkdir(parents=True, exist_ok=True)
            rw.append(sd)
        for fname in files:
            fp = mdir / fname
            if not fp.exists():
                fp.write_text('{}' if fname.endswith('.json') else '', encoding='utf-8')
            rw.append(fp)
        # 根目录只读挂载，仅白名单子目录/状态文件可写
        return env_up, [mdir], rw
    return env_up, [], [mdir]


def _linux_sensitive_paths(home_real):
    """返回 (explicit_paths, default_paths)：必须对沙箱不可见的敏感目录。
    注：~/.local/share/小薇 下的 programs（只读工具）和 低完整性（隔离成员自己的 tmp/配置）除外，
    其余（如 ~/.config/小薇、~/.local/share/小薇/窗口 浏览器登录态、接入入口目录、创作者偏好）均严格隔离。"""
    explicit = list(user_places())
    explicit.extend([
        home_real / '.config' / '小薇',
        home_real / '.local' / 'share' / '小薇' / '窗口',
        programs_dir().parent / '接入',
    ])
    xdg_cfg = os.environ.get('XDG_CONFIG_HOME')
    if xdg_cfg and os.path.isabs(xdg_cfg):
        explicit.append(Path(xdg_cfg) / '小薇')
    xdg_data = os.environ.get('XDG_DATA_HOME')
    if xdg_data and os.path.isabs(xdg_data):
        explicit.append(Path(xdg_data) / '小薇' / '窗口')
    defaults = [
        Path('/run/user'),
        home_real / '.ssh',
        home_real / '.gnupg',
        home_real / '.aws',
    ]
    return explicit, defaults


def _linux_mask_args(work_real, cwd_real, mounted_roots, home_real):
    """绑定后再遮蔽：敏感区与工作区重叠直接拒绝或强制遮蔽；已挂树下的敏感路径用 tmpfs / /dev/null 遮蔽。"""
    explicit, defaults = _linux_sensitive_paths(home_real)
    candidates = [(p, True) for p in explicit] + [(p, False) for p in defaults]
    masks = []
    for raw_p, is_explicit in candidates:
        try:
            exists = raw_p.exists() or raw_p.is_symlink()
            canon = Path(os.path.realpath(raw_p)) if exists else Path(os.path.abspath(raw_p))
        except OSError:
            continue
        inside_sens = work_real.is_relative_to(canon) or cwd_real.is_relative_to(canon)
        contains_sens = canon.is_relative_to(work_real)
        if inside_sens:
            raise Blocked(0, OVER.format(path=work_real))
        if is_explicit and contains_sens:
            raise Blocked(0, OVER.format(path=work_real))
        if str(canon) in BWRAP_SYSTEM_ROOTS:
            continue
        if contains_sens and not exists:
            # 工作区包含默认敏感目录（如 ~/.ssh）的规划位置但目录尚不存在：拒绝而非放任沙箱内创建
            raise Blocked(0, OVER.format(path=work_real))
        if not exists:
            continue
        # 仅当该敏感路径位于某个已挂载根之下（包含工作区为敏感目录祖先的情形）时显式遮蔽
        if any(canon.is_relative_to(root) for root in mounted_roots):
            masks.append(canon)
    masks.sort(key=lambda p: len(p.parts))
    covered = []
    out = []
    for path in masks:
        if any(path.is_relative_to(parent) for parent in covered):
            continue
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            out.extend(('--tmpfs', str(path)))
        elif stat.S_ISREG(st.st_mode):
            out.extend(('--ro-bind', '/dev/null', str(path)))
        else:
            raise Blocked(0, f'无法隐藏特殊文件：{path}')
        covered.append(path)
    return out


def _spawn_linux(name, args, work=None, **kw):
    """在 Linux Bubblewrap 空根白名单命名空间沙箱中启动子进程。Popen 兼容。"""
    if name is not None and name not in LINUX_SAFE:
        raise Blocked(0, NOT_YET_LINUX.format(name=_title(name)))
    bwrap_path, reason = probe_bwrap()
    if not bwrap_path:
        raise Blocked(0, f'安全隔离开着，但 Linux bwrap 沙箱不可用（{reason}），软件未启动该成员。')
    if isinstance(args, (str, os.PathLike)):
        argv = [os.fspath(args)]
    else:
        argv = [os.fspath(a) for a in args]
    if not argv:
        raise Blocked(0, '命令为空，无法在安全隔离中启动。')

    raw_cwd = kw.pop('cwd', None)
    kw.pop('creationflags', None)
    if work is not None:
        work_real = Path(work).resolve()
        cwd_real = Path(raw_cwd).resolve() if raw_cwd else work_real
        if not cwd_real.is_relative_to(work_real):
            raise Blocked(0, OUTSIDE)
    else:
        if not raw_cwd:
            raise Blocked(0, OUTSIDE)
        cwd_real = Path(raw_cwd).resolve()
        work_real = _linux_project(cwd_real)
        if work_real is None:
            raise Blocked(0, OUTSIDE)

    if not work_real.is_dir() or work_real == Path('/'):
        raise Blocked(0, OVER.format(path=work_real))
    # 检查工作区是否包住了软件代码、Python 或用户配置目录
    for protected in kept():
        try:
            prot_real = Path(protected).resolve()
            if prot_real.is_relative_to(work_real):
                raise Blocked(0, OVER.format(path=work_real))
        except OSError:
            continue

    own = own_dir().resolve()
    tmp = own / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)

    base_env = dict(kw.pop('env', None) or os.environ)
    home_real = Path(os.path.realpath(base_env.get('HOME') or str(Path.home())))
    member_env, member_ro, member_rw = _linux_prepare_member_home(name, own)
    env = dict(base_env, TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp), **member_env)

    ro_mounts = _linux_ro_mounts(argv, env, home_real)
    # 排除与 work_real 或敏感区冲突的只读挂载
    explicit_sens, _ = _linux_sensitive_paths(home_real)
    explicit_real = []
    for sp in explicit_sens:
        try:
            explicit_real.append(Path(os.path.realpath(sp)))
        except OSError:
            pass
    ro_mounts = [m for m in ro_mounts if m != work_real and not any(m.is_relative_to(s) for s in explicit_real)]

    bwrap_cmd = [str(bwrap_path), *BWRAP_ISOLATION]
    bwrap_cmd.extend(_runtime_mount_args(network=True))
    bwrap_cmd.extend(('--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp'))

    mounted_roots = []
    for p in ro_mounts:
        bwrap_cmd.extend(('--ro-bind', str(p), str(p)))
        mounted_roots.append(p)
    for p in member_ro:
        rp = p.resolve()
        bwrap_cmd.extend(('--ro-bind', str(rp), str(rp)))
        mounted_roots.append(rp)

    # 可写挂载：当前项目目录、独立临时目录、成员白名单子目录
    for p in (work_real, tmp, *[x.resolve() for x in member_rw]):
        bwrap_cmd.extend(('--bind', str(p), str(p)))
        mounted_roots.append(p)

    # 必须在最后一次绑定之后遮蔽敏感路径
    bwrap_cmd.extend(_linux_mask_args(work_real, cwd_real, mounted_roots, home_real))
    bwrap_cmd.extend(('--chdir', str(cwd_real), '--', *argv))

    kw.setdefault('start_new_session', True)
    return subprocess.Popen(bwrap_cmd, env=env, **kw)


# ---- macOS Seatbelt (/usr/bin/sandbox-exec) sandbox ---------------------------------------------------------------------------------

def _canonical_or_raw(path):
    """解析路径（若目标尚不存在，规范解析最近已存在的祖先目录再拼接尾段）。"""
    p = Path(path)
    try:
        if p.exists():
            return Path(os.path.realpath(p))
    except OSError:
        pass
    cur = Path('/') if p.is_absolute() else Path.cwd()
    for part in p.parts:
        if part in ('/', ''):
            continue
        if part == '.':
            continue
        if part == '..':
            try:
                if cur.exists():
                    cur = Path(os.path.realpath(cur))
            except OSError:
                pass
            cur = cur.parent
        else:
            cur = cur / part
            try:
                if cur.exists():
                    cur = Path(os.path.realpath(cur))
            except OSError:
                pass
    return cur


def _sbpl_escape(path, label):
    raw = os.fspath(path)
    if not raw or not os.path.isabs(raw) or any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        raise Blocked(0, f'Seatbelt 路径无效（{label}）：{raw!r}')
    return raw.replace('\\', '\\\\').replace('"', '\\"')


def _sbpl_variants(path):
    """返回路径的规范形式与原始绝对路径（如 /private/tmp 与 /tmp 不同时两者都覆盖）。"""
    abs_p = Path(os.path.abspath(os.fspath(path)))
    canon = _canonical_or_raw(abs_p)
    out = [canon]
    if abs_p != canon:
        out.append(abs_p)
    return out


def probe_seatbelt(force=False):
    """探测并返回 (可信 /usr/bin/sandbox-exec 路径或 None, 失败原因)。结果在进程内缓存。"""
    if not _is_darwin():
        return None, '当前平台不是 macOS，不支持 Seatbelt 沙箱'
    if not force and _seatbelt_cache[0] is not None:
        return _seatbelt_cache[0]
    try:
        path = trusted_binary(SEATBELT_BIN)
    except OSError as exc:
        _seatbelt_cache[0] = (None, f'无法使用 {SEATBELT_BIN}（{exc}）')
        return _seatbelt_cache[0]
    proc = subprocess.Popen(
        [str(path), '-p', '(version 1)(allow default)', '--', '/usr/bin/true'],
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        rc = proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        try:
            proc.kill()
        except OSError:
            pass
        proc.wait()
        _seatbelt_cache[0] = (None, 'Seatbelt 探针超时（2 秒）')
        return _seatbelt_cache[0]
    if rc == 0:
        _seatbelt_cache[0] = (path, '')
    else:
        _seatbelt_cache[0] = (None, f'Seatbelt 探针失败（退出码 {rc}）')
    return _seatbelt_cache[0]


def _macos_sensitive_paths(home_real):
    """返回 (explicit_paths, default_paths)：macOS Seatbelt 下必须拒绝读写的敏感目录。"""
    explicit = list(user_places())
    app_support = home_real / 'Library' / 'Application Support' / '小薇'
    explicit.extend([
        app_support,
        app_support / '窗口',
        programs_dir().parent / '接入',
    ])
    defaults = [
        home_real / '.ssh',
        home_real / '.gnupg',
        home_real / '.aws',
        home_real / 'Library' / 'Keychains',
    ]
    return explicit, defaults


def _render_seatbelt_profile(
    writable_dirs,
    writable_files,
    denied_dirs,
    read_exceptions,
    write_dir_exceptions,
    write_file_exceptions,
):
    """渲染 macOS Seatbelt Scheme (.sb) 策略文本（后匹配规则覆盖先匹配规则）。"""
    lines = [
        '(version 1)',
        '(deny default)',
        '(allow process*)',
        '(allow signal (target self))',
        '(allow sysctl-read)',
        '(allow mach-lookup)',
        '(allow ipc-posix-shm*)',
        '(allow file-read*)',
        '(allow file-write* (literal "/dev/null") (literal "/dev/zero") (literal "/dev/tty") (literal "/dev/dtracehelper"))',
    ]
    seen_wdirs = set()
    for d in writable_dirs:
        for v in _sbpl_variants(d):
            esc = _sbpl_escape(v, 'writable_dir')
            if esc not in seen_wdirs:
                seen_wdirs.add(esc)
                lines.append(f'(allow file-write* (subpath "{esc}"))')

    seen_wfiles = set()
    for f in writable_files:
        for v in _sbpl_variants(f):
            esc = _sbpl_escape(v, 'writable_file')
            if esc not in seen_wfiles:
                seen_wfiles.add(esc)
                lines.append(f'(allow file-write* (literal "{esc}"))')

    # 敏感路径拒访规则放在放行之后：后匹配覆盖先匹配
    seen_denied = set()
    for d in denied_dirs:
        for v in _sbpl_variants(d):
            esc = _sbpl_escape(v, 'denied_dir')
            if esc not in seen_denied:
                seen_denied.add(esc)
                lines.append(f'(deny file-read* file-write* (subpath "{esc}"))')

    # 受控例外（例如当 own_dir 或 programs_dir 位于 ~/Library/Application Support/小薇 之下时，仅放行这些最小子目录）
    seen_rexc = set()
    for d in read_exceptions:
        for v in _sbpl_variants(d):
            esc = _sbpl_escape(v, 'allowed_read_exception')
            if esc not in seen_rexc:
                seen_rexc.add(esc)
                lines.append(f'(allow file-read* (subpath "{esc}"))')

    seen_wexc = set()
    for d in write_dir_exceptions:
        for v in _sbpl_variants(d):
            esc = _sbpl_escape(v, 'allowed_write_exception')
            if esc not in seen_wexc:
                seen_wexc.add(esc)
                lines.append(f'(allow file-read* file-write* (subpath "{esc}"))')

    seen_wfexc = set()
    for f in write_file_exceptions:
        for v in _sbpl_variants(f):
            esc = _sbpl_escape(v, 'allowed_write_file_exception')
            if esc not in seen_wfexc:
                seen_wfexc.add(esc)
                lines.append(f'(allow file-read* file-write* (literal "{esc}"))')

    lines.append('(allow network*)')
    return '\n'.join(lines) + '\n'


def _write_seatbelt_profile(profile_text):
    """将渲染好的 .sb 策略原子写入用户私有目录下的缓存文件（0700 目录、0600 文件，严格校验属主与权限并拒绝符号链接）。"""
    uid = os.getuid() if hasattr(os, 'getuid') else 0
    cache_dir = own_dir() / 'seatbelt'
    if os.path.islink(cache_dir):
        raise Blocked(0, f'Seatbelt 策略目录是符号链接，拒绝使用：{cache_dir}')
    try:
        cache_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        dir_fd = os.open(cache_dir, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0))
        try:
            os.fchmod(dir_fd, 0o700)
            dst = os.fstat(dir_fd)
        finally:
            os.close(dir_fd)
        lst = os.lstat(cache_dir)
    except OSError as exc:
        raise Blocked(0, f'无法创建或保护 Seatbelt 策略目录 {cache_dir}：{exc}') from exc
    if (not stat.S_ISDIR(lst.st_mode) or not stat.S_ISDIR(dst.st_mode)
            or lst.st_ino != dst.st_ino or lst.st_dev != dst.st_dev
            or dst.st_uid != uid or (dst.st_mode & 0o077) != 0):
        raise Blocked(0, f'Seatbelt 策略目录类型、所有者或权限不安全：{cache_dir}')
    digest = hashlib.sha256(profile_text.encode('utf-8')).hexdigest()[:16]
    target = cache_dir / f'profile-{digest}.sb'
    raw = profile_text.encode('utf-8')
    if os.path.lexists(target):
        try:
            rfd = os.open(target, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        except OSError as exc:
            raise Blocked(0, f'Seatbelt 策略文件不可安全读取（拒绝符号链接）：{target}') from exc
        try:
            st = os.fstat(rfd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != uid or (st.st_mode & 0o077) != 0:
                raise Blocked(0, f'Seatbelt 策略文件类型、所有者或权限不安全：{target}')
            with os.fdopen(rfd, 'rb') as fh:
                rfd = -1
                if fh.read() == raw:
                    return target
        finally:
            if rfd >= 0:
                os.close(rfd)
    tmp = cache_dir / f'.profile-{digest}.{os.getpid()}.{secrets.token_hex(6)}.tmp'
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as fh:
            fd = -1
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        tmp.unlink(missing_ok=True)
        raise
    return target


def _spawn_macos(name, args, work=None, **kw):
    """在 macOS Seatbelt（/usr/bin/sandbox-exec）安全沙箱中启动子进程。Popen 兼容。"""
    if name is not None and name not in MACOS_SAFE:
        raise Blocked(0, NOT_YET_MACOS.format(name=_title(name)))
    sb_path, reason = probe_seatbelt()
    if not sb_path:
        raise Blocked(0, f'安全隔离开着，但 macOS Seatbelt 沙箱不可用（{reason}），软件未启动该成员。')
    if isinstance(args, (str, os.PathLike)):
        argv = [os.fspath(args)]
    else:
        argv = [os.fspath(a) for a in args]
    if not argv:
        raise Blocked(0, '命令为空，无法在安全隔离中启动。')

    raw_cwd = kw.pop('cwd', None)
    kw.pop('creationflags', None)
    if work is not None:
        work_real = Path(work).resolve()
        cwd_real = Path(raw_cwd).resolve() if raw_cwd else work_real
        if not cwd_real.is_relative_to(work_real):
            raise Blocked(0, OUTSIDE)
    else:
        if not raw_cwd:
            raise Blocked(0, OUTSIDE)
        cwd_real = Path(raw_cwd).resolve()
        work_real = _linux_project(cwd_real)
        if work_real is None:
            raise Blocked(0, OUTSIDE)

    if not work_real.is_dir() or work_real == Path('/'):
        raise Blocked(0, OVER.format(path=work_real))
    for protected in kept():
        try:
            prot_real = Path(protected).resolve()
            if prot_real.is_relative_to(work_real):
                raise Blocked(0, OVER.format(path=work_real))
        except OSError:
            continue

    own = own_dir().resolve()
    tmp = own / 'tmp'
    tmp.mkdir(parents=True, exist_ok=True)

    base_env = dict(kw.pop('env', None) or os.environ)
    home_real = Path(os.path.realpath(base_env.get('HOME') or str(Path.home())))
    member_env, _member_ro, member_rw = _linux_prepare_member_home(name, own)
    env = dict(base_env, TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp), **member_env)

    explicit_sens, default_sens = _macos_sensitive_paths(home_real)
    denied_dirs = []
    for raw_p, is_explicit in [(p, True) for p in explicit_sens] + [(p, False) for p in default_sens]:
        canon = _canonical_or_raw(raw_p)
        inside_sens = work_real.is_relative_to(canon) or cwd_real.is_relative_to(canon)
        contains_sens = canon.is_relative_to(work_real)
        if inside_sens:
            raise Blocked(0, OVER.format(path=work_real))
        if is_explicit and contains_sens:
            raise Blocked(0, OVER.format(path=work_real))
        if str(canon) in ('/', '/tmp', '/private/tmp', '/Users', str(home_real)):
            continue
        denied_dirs.append(canon)

    writable_dirs = [work_real, tmp]
    writable_files = []
    for p in member_rw:
        rp = _canonical_or_raw(p)
        if rp.is_file():
            writable_files.append(rp)
        else:
            writable_dirs.append(rp)

    # 若 programs_dir 或 own_dir 落在某个 denied_dirs（如 ~/Library/Application Support/小薇）下，
    # 仅放行它们自身，绝不放行 user_dir() 或敏感根目录本身。
    def _inside_denied(candidate):
        return any(candidate != d and candidate.is_relative_to(d) for d in denied_dirs)

    read_exceptions = []
    pdir = _canonical_or_raw(programs_dir())
    if pdir.is_dir() and _inside_denied(pdir):
        read_exceptions.append(pdir)
    if _inside_denied(own):
        read_exceptions.append(own)

    write_dir_exceptions = [d for d in writable_dirs if d != work_real and _inside_denied(d)]
    write_file_exceptions = [f for f in writable_files if _inside_denied(f)]

    profile_text = _render_seatbelt_profile(
        writable_dirs=writable_dirs,
        writable_files=writable_files,
        denied_dirs=denied_dirs,
        read_exceptions=read_exceptions,
        write_dir_exceptions=write_dir_exceptions,
        write_file_exceptions=write_file_exceptions,
    )
    profile_path = _write_seatbelt_profile(profile_text)
    sb_cmd = [str(sb_path), '-f', str(profile_path), '--', *argv]

    kw.setdefault('start_new_session', True)
    return subprocess.Popen(sb_cmd, cwd=str(cwd_real), env=env, **kw)


def main(argv):
    sys.stdout.reconfigure(encoding='utf-8')
    what = argv[0] if argv else 'status'
    if what == 'on':
        try:
            turn_on()
        except (Blocked, OSError) as exc:
            print(str(exc))
            return 1
        if _is_linux():
            print(*NOTICES, f'开好了（Linux Bubblewrap 沙箱隔离）：开关写在 {user_dir() / SWITCH}，重开软件后成员将在 bwrap 命名空间隔离中运行。关掉：python -B -m core.bases.lowbox off', sep='\n')
        elif _is_darwin():
            print(*NOTICES, f'开好了（macOS Seatbelt 沙箱隔离）：开关写在 {user_dir() / SWITCH}，重开软件后成员将在 sandbox-exec 隔离中运行。关掉：python -B -m core.bases.lowbox off', sep='\n')
        else:
            print(*NOTICES, f'开好了：贴了标签的文件夹记在 {_list_path()}，重开软件后成员以低完整性起。关掉并全部还原：python -B -m core.bases.lowbox off', sep='\n')
    elif what == 'off':
        if _is_linux():
            turn_off()
            print('关好了，Linux Bubblewrap 安全隔离已关闭。')
            return 0
        if _is_darwin():
            turn_off()
            print('关好了，macOS Seatbelt 安全隔离已关闭。')
            return 0
        print('还原前先停掉所有在干活的成员：项目的标签去掉以后，正在跑的成员就写不了项目了。')
        problems = turn_off()
        print('\n'.join(f'{p}：{why}' for p, why in problems) or '关好了，清单里的文件夹都照原样还原了。')
        return 1 if any(why != GONE for _, why in problems) else 0
    elif what == 'status' and '--json' in argv:
        print(json.dumps(status(), ensure_ascii=False))
    else:
        lit = on()
        if _is_linux():
            bwrap_path, reason = probe_bwrap()
            info = f'bwrap：{bwrap_path}' if bwrap_path else f'bwrap 不可用（{reason}）'
            print(*NOTICES, f'开关：{"开" if lit else "关"}；{info}', sep='\n')
        elif _is_darwin():
            sb_path, reason = probe_seatbelt()
            info = f'sandbox-exec：{sb_path}' if sb_path else f'sandbox-exec 不可用（{reason}）'
            print(*NOTICES, f'开关：{"开" if lit else "关"}；{info}', sep='\n')
        else:
            items = load()
            print(*NOTICES, f'开关：{"开" if lit else "关"}；清单里 {len(items)} 个文件夹', sep='\n')
            print('\n'.join(f'  {i["state"]}  {i["kind"]}  {i["path"]}' for i in items))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
