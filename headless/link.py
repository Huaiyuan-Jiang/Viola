"""Other AI programs (Claude Code, Codex, …) driving the software: the pieces both sides share.

- The entry other programs write in their configuration: a small program at a fixed place (entry_dir()) that reads
  which copy of the software is current (POINTER, rewritten each time the window or `mcp-entry` runs) and starts its Python with
  `-m headless mcp`. A full package unpacked somewhere else, a hot update or a source checkout never changes that command.
- Where a project came from (register()): one small file per project in the user folder, read by the window's home page.
- Whether this process runs under one of the software's own members (under_member()): then it must not offer the software back.

Standard library only."""
import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .common import ROOT, MEMBER_KEYS, effective_user_dir, folder_key

NAME = 'xiaowei'   # the one name in every other program's configuration; members switch exactly this one off
STUB = 'xiaowei.exe' if os.name == 'nt' else 'xiaowei'
STUB_SOURCE = ROOT / 'shell' / 'launcher' / 'xiaowei.cs'
POINTER = '指向.txt'   # python=…, root=…, version=… (one per line, UTF-8): what the stub starts
VIA_ENTRY = 'XIAOWEI_VIA_ENTRY'   # set by the entry for `xiaowei.exe cli …` (headless/cli.py entry_cli)
STUB_MARK = 'xiaowei.ver'   # the stub source's hash the exe was built from, and the exe's own hash (a replaced exe is rebuilt)
FROM = {'claude-code': 'Claude Code', 'codex': 'Codex', 'gemini-cli': 'Gemini CLI', 'opencode': 'OpenCode',
        'cursor': 'Cursor', 'trae': 'Trae', 'codebuddy': 'CodeBuddy', 'dsh': 'DeepSeek Harness', 'other': '别的 AI'}
# what an MCP host says it is (clientInfo.name, lower case) when no --from was written: a best guess, never more than a label
CLIENT_NAMES = (('claude', 'claude-code'), ('codex', 'codex'), ('gemini', 'gemini-cli'), ('opencode', 'opencode'),
                ('cursor', 'cursor'), ('trae', 'trae'), ('codebuddy', 'codebuddy'), ('dsh', 'dsh'))
REGISTER = ('接入', '来源')   # in the user folder
SEAT_JOB = 'Local\\XiaoweiSeat-{pid}'   # tools/seat_job.py: the job object a member's harness runs in is named after its pid


def entry_dir(env=None):
    """The fixed folder of the entry: %LOCALAPPDATA%\\小薇\\接入 (elsewhere ~/.local/share/小薇/接入). CREATOR_LINK_DIR overrides it (tests)."""
    env = os.environ if env is None else env
    if env.get('CREATOR_LINK_DIR'):
        return Path(env['CREATOR_LINK_DIR'])
    if os.name == 'nt' and env.get('LOCALAPPDATA'):
        return Path(env['LOCALAPPDATA']) / '小薇' / '接入'
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / '小薇' / '接入'
    return Path(env.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / '小薇' / '接入'


def version():
    try:
        got = json.loads((ROOT / 'shell' / 'package.json').read_text(encoding='utf-8')).get('version')
        return got if isinstance(got, str) else ''
    except (OSError, ValueError):
        return ''


def this_python():
    """The Python this copy runs on: the packaged runtime\\python when it is there, else the one running now."""
    packaged = ROOT / 'runtime' / 'python' / ('python.exe' if os.name == 'nt' else 'bin/python3')
    return str(packaged) if packaged.is_file() else sys.executable


def write_pointer(directory=None, python=None, root=None):
    """Point the entry at this copy of the software (atomically; unchanged files are not rewritten)."""
    directory = Path(directory) if directory else entry_dir()
    directory.mkdir(parents=True, exist_ok=True)
    text = f'python={python or this_python()}\nroot={root or ROOT}\nversion={version()}\n'
    target = directory / POINTER
    try:
        if target.read_text(encoding='utf-8') == text:
            return target
    except OSError:
        pass
    _atomic(target, text.encode('utf-8'))
    return target


def read_pointer(directory=None):
    directory = Path(directory) if directory else entry_dir()
    try:
        lines = (directory / POINTER).read_text(encoding='utf-8-sig').splitlines()
    except OSError:
        return {}
    return {k.strip(): v.strip() for k, _, v in (line.partition('=') for line in lines) if k.strip()}


def _atomic(target, data):
    fd, temp = tempfile.mkstemp(dir=str(target.parent), prefix='.' + target.name + '.')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for n in range(20):
            try:
                os.replace(temp, target)
                break
            except PermissionError:   # someone reads it this moment (Windows): a little later
                if n == 19:
                    raise
                time.sleep(0.03)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def _csc():
    if not os.environ.get('WINDIR'):
        return None
    root = Path(os.environ['WINDIR']) / 'Microsoft.NET'
    for sub in ('Framework64', 'Framework'):
        csc = root / sub / 'v4.0.30319' / 'csc.exe'
        if csc.is_file():
            return csc
    return None


def _source_hash():
    return hashlib.sha256(STUB_SOURCE.read_bytes()).hexdigest()[:16] if STUB_SOURCE.is_file() else ''


def ensure_stub(directory=None):
    """The entry program at its fixed place, built from this copy's source when it is missing or older. Returns its path.
    Windows: a console exe made by the C# compiler that comes with Windows (the same one shell/make_launcher.py uses), or the one a
    release ships next to the source. Elsewhere: a shell script. ValueError with plain words when it cannot be made."""
    directory = Path(directory) if directory else entry_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stub = directory / STUB
    if os.name != 'nt':
        text = ('#!/bin/sh\n# 小薇给别的 AI 软件用的入口：照「指向.txt」起当前这一版的小薇\nd="$(cd "$(dirname "$0")" && pwd)"\n'
                'py="$(sed -n \'s/^python=//p\' "$d/指向.txt")"; root="$(sed -n \'s/^root=//p\' "$d/指向.txt")"\n'
                '[ -x "$py" ] && [ -d "$root" ] || { echo "小薇没找到：先打开一次小薇。" >&2; exit 1; }\n'
                'cd "$root" || exit 1\nif [ "$1" = cli ]; then shift; exec "$py" -X utf8 -B -m headless "$@"; fi\n'
                'exec "$py" -X utf8 -B -m headless mcp "$@"\n')
        if not stub.is_file() or stub.read_text(encoding='utf-8', errors='replace') != text:
            _atomic(stub, text.encode('utf-8'))
        stub.chmod(0o755)
        return stub
    want = _source_hash()
    mark = directory / STUB_MARK
    try:
        have = mark.read_text(encoding='utf-8').split()
    except OSError:
        have = []
    if stub.is_file() and have == [want, _file_hash(stub)]:
        return stub
    shipped = STUB_SOURCE.with_suffix('.exe')   # a release builds it next to its source (shell/make_launcher.py)
    fresh = directory / f'.{STUB}.{os.getpid()}.new'   # two entries making it at once do not write the same file
    if shipped.is_file() and _shipped_matches(shipped, want):
        shutil.copyfile(shipped, fresh)
    else:
        csc = _csc()
        if csc is None or not STUB_SOURCE.is_file():
            if stub.is_file():
                return stub   # an older one still starts the current copy through the pointer
            raise ValueError('这台电脑上做不出小薇的入口程序（没找到 Windows 自带的 C# 编译器）。')
        r = subprocess.run([str(csc), '/nologo', '/target:exe', '/codepage:65001', '/optimize+', '/out:' + str(fresh), str(STUB_SOURCE)],
                           capture_output=True, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=120)
        if r.returncode != 0 or not fresh.is_file():
            if stub.is_file():
                return stub
            raise ValueError('小薇的入口程序没做出来。')
    _swap(fresh, stub)
    _atomic(mark, f'{want} {_file_hash(stub)}'.encode('utf-8'))
    return stub


def _file_hash(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ''


def _shipped_matches(exe, want):
    try:
        return (exe.with_suffix('.ver')).read_text(encoding='utf-8').strip() == want
    except OSError:
        return False


def _swap(fresh, stub):
    """Put the new exe in place. One that runs (another program's session uses it) cannot be overwritten but can be renamed aside."""
    try:
        os.replace(fresh, stub)
        return
    except OSError:
        pass
    aside = stub.with_name(f'.{stub.name}.{int(time.time())}.old')
    os.replace(stub, aside)
    os.replace(fresh, stub)
    for old in stub.parent.glob(f'.{stub.name}.*.old'):   # the ones no longer running
        try:
            old.unlink()
        except OSError:
            pass


def entry(source, directory=None):
    """What another program's configuration gets for this source (an id of FROM): {name, command, args}. Makes sure the entry
    program and the pointer are in place."""
    if source not in FROM:
        raise ValueError(f'不认识的来源：{source}。')
    directory = Path(directory) if directory else entry_dir()
    stub = ensure_stub(directory)
    write_pointer(directory)
    return dict(name=NAME, command=str(stub), args=['--from', source])


def source_of(given, client_name=None):
    """The id the caller is known by: --from when it is one of FROM, else a guess from the MCP host's own name, else 'other'."""
    if isinstance(given, str) and given in FROM:
        return given
    low = (client_name or '').lower() if isinstance(client_name, str) else ''
    return next((sid for word, sid in CLIENT_NAMES if word in low), 'other')


# ---- where a project came from -------------------------------------------------------------------------------------------

def register_dir(user_dir=None):
    return effective_user_dir(user_dir).joinpath(*REGISTER)


def register(folder, source, user_dir=None, name=None, made=False):
    """Note that `source` created (made=True) or carried on with this project (one file per project; the newest note wins). A project
    made elsewhere stays made when another program carries on with it; one the user made in the window is only ever carried on."""
    folder = str(Path(folder).resolve())
    directory = register_dir(user_dir)
    directory.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(folder_key(folder).encode('utf-8')).hexdigest()[:16]
    target = directory / f'{key}.json'
    try:
        old = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        old = {}
    now = time.time()
    data = dict(folder=folder, name=name or Path(folder).name, source=source, label=FROM.get(source, FROM['other']),
                first=old.get('first') if isinstance(old.get('first'), (int, float)) else now, at=now,
                made=bool(made) or old.get('made') is True)
    _atomic(target, json.dumps(data, ensure_ascii=False).encode('utf-8'))
    return data


def registered(user_dir=None, limit=200):
    """Every noted project, newest first (unreadable notes skipped)."""
    out = []
    directory = register_dir(user_dir)
    try:
        files = [p for p in directory.iterdir() if re.fullmatch(r'[0-9a-f]{16}\.json', p.name)]
    except OSError:
        return []
    for p in files:
        try:
            got = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(got, dict) and isinstance(got.get('folder'), str) and isinstance(got.get('at'), (int, float)):
            out.append(got)
    return sorted(out, key=lambda x: -x['at'])[:limit]


# ---- run under one of the software's own members? ------------------------------------------------------------------------

def under_member(env=None):
    """True when this process belongs to a member's turn: its environment carries a member's identity, or (Windows) it runs inside
    the job object core gave that member's harness. The second covers hosts that pass their MCP servers only a few variables (Codex)."""
    return member_reason(env) is not None


def member_reason(env=None):
    """'env', 'container' (an AppContainer: a member in the isolation, or a host that sandboxes its servers that way) or 'job'; None
    when this process is not under a member."""
    env = os.environ if env is None else env
    if any(env.get(k) for k in MEMBER_KEYS):
        return 'env'
    if os.name != 'nt':
        return None
    return 'container' if _in_app_container() else 'job' if _in_seat_job() else None


def _in_app_container():
    """A member's harness in the isolation (core/bases/lowbox.py) runs in an AppContainer, where a job's name is looked up in the
    container's own namespace: there, being in a container at all is the sign."""
    try:
        from ctypes import wintypes as w
        a = ctypes.WinDLL('advapi32', use_last_error=True)
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.GetCurrentProcess.restype = w.HANDLE
        a.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
        a.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
        k.CloseHandle.argtypes = [w.HANDLE]
        token = w.HANDLE()
        if not a.OpenProcessToken(k.GetCurrentProcess(), 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
            return False
        try:
            got, size = w.DWORD(0), w.DWORD(0)
            return bool(a.GetTokenInformation(token, 29, ctypes.byref(got), 4, ctypes.byref(size)) and got.value)   # TokenIsAppContainer
        finally:
            k.CloseHandle(token)
    except (OSError, AttributeError, ValueError):
        return False


def _in_seat_job():
    try:
        from ctypes import wintypes as w
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenJobObjectW.restype = w.HANDLE
        k.OpenJobObjectW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
        k.IsProcessInJob.argtypes = [w.HANDLE, w.HANDLE, ctypes.POINTER(w.BOOL)]
        k.GetCurrentProcess.restype = w.HANDLE
        k.CloseHandle.argtypes = [w.HANDLE]
        me = k.GetCurrentProcess()
        for pid in ancestors():
            job = k.OpenJobObjectW(0x0004, False, SEAT_JOB.format(pid=pid))   # JOB_OBJECT_QUERY
            if not job:
                continue
            try:
                inside = w.BOOL(False)
                if k.IsProcessInJob(me, job, ctypes.byref(inside)) and inside.value:
                    return True
            finally:
                k.CloseHandle(job)
    except (OSError, AttributeError, ValueError):
        return False
    return False


class _Entry(ctypes.Structure):
    _fields_ = [('dwSize', ctypes.c_uint32), ('cntUsage', ctypes.c_uint32), ('th32ProcessID', ctypes.c_uint32),
                ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', ctypes.c_uint32), ('cntThreads', ctypes.c_uint32),
                ('th32ParentProcessID', ctypes.c_uint32), ('pcPriClassBase', ctypes.c_long), ('dwFlags', ctypes.c_uint32),
                ('szExeFile', ctypes.c_wchar * 260)]


def ancestors(limit=16):
    """This process's parent, grandparent, … (Windows), from one snapshot of the process list."""
    if os.name != 'nt':
        return []
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Entry)]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    snap = k.CreateToolhelp32Snapshot(2, 0)   # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return []
    parent = {}
    try:
        e = _Entry()
        e.dwSize = ctypes.sizeof(_Entry)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            parent[e.th32ProcessID] = e.th32ParentProcessID
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    out, pid, seen = [], os.getpid(), set()
    while len(out) < limit:
        pid = parent.get(pid)
        if not pid or pid in seen:
            break
        seen.add(pid)
        out.append(pid)
    return out
