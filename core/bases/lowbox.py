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
import json
import os
import re
import subprocess
import sys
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
IN_BAD = '【安全隔离：读不出来】软件读不出安全隔离的开关，这一轮当作不确定；不要替用户判断，让用户到' + WHERE + '看一眼。'
_lock, _on, NOTICES = threading.Lock(), [None], []   # NOTICES: what the user is to be told (the switch or the list was not the software's)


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
    """Whether members start at low integrity: the user's switch, read once in this process (a change counts from the next start).
    Only a switch beside the label `on` put on counts (sealed): one written while it was off (by a member) is taken as off and said,
    never acted on. A switch that is there, sealed, but cannot be read stops the member (OSError), never taken as off."""
    if _on[0] and not (user_dir() / SWITCH).exists():   # turned off while this process runs (the settings page, `lowbox off`): members start as before at once, no restart
        _on[0] = False
    if _on[0] is None:
        path = user_dir() / SWITCH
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
    """What a member is told about the isolation when its session starts (desk.opening): on or off, and where the user changes it. Not on
    Windows only: elsewhere there is no such thing, nothing is said."""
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
    return dict(ok=True, on=lit, pending=not lit and _list_path().exists(), works=[_title(n) for n in names if n in SAFE], stops=[_title(n) for n in names if n not in SAFE],
                login='隔离里的 Claude Code 要另外登录', notes=list(NOTICES), problem=bad, windows=os.name == 'nt')


def home(name):
    """Where harness `name` keeps its settings and records while members start at low integrity, for the software's own reads of them
    (records, its login look-up); None when off. The software's own environment is never changed."""
    try:
        return own_dir() / name if name in SAFE and on() else None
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
    """Start a member's harness `name` (None: a member's own command, a check it wrote) at low integrity, labelling what it needs first
    (see the top). `work`: the project, labelled for members first; without it, the working folder must lie in a project already labelled
    (a command handed over by a member at work), never a folder the request names. Popen-compatible."""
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
    """The user's command: label the user's own folders and ours (each in the list first), then write the switch."""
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


def main(argv):
    sys.stdout.reconfigure(encoding='utf-8')
    what = argv[0] if argv else 'status'
    if what == 'on':
        turn_on()
        print(*NOTICES, f'开好了：贴了标签的文件夹记在 {_list_path()}，重开软件后成员以低完整性起。关掉并全部还原：python -B -m core.bases.lowbox off', sep='\n')
    elif what == 'off':
        print('还原前先停掉所有在干活的成员：项目的标签去掉以后，正在跑的成员就写不了项目了。')
        problems = turn_off()
        print('\n'.join(f'{p}：{why}' for p, why in problems) or '关好了，清单里的文件夹都照原样还原了。')
        return 1 if any(why != GONE for _, why in problems) else 0
    elif what == 'status' and '--json' in argv:
        print(json.dumps(status(), ensure_ascii=False))
    else:
        items, lit = load(), on()
        print(*NOTICES, f'开关：{"开" if lit else "关"}；清单里 {len(items)} 个文件夹', sep='\n')
        print('\n'.join(f'  {i["state"]}  {i["kind"]}  {i["path"]}' for i in items))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
