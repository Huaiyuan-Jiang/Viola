"""What macOS does differently from Windows, in one place for core, headless, remote and shell: which processes belong together and
how they are stopped (Windows has job objects), who a process is (path, start time), and where a secret is kept (the login keychain).
Standard library only; every call goes to a library that is part of macOS. On other systems nothing here is used.

Folders need nothing here: shell/mac-runtime.cjs sets LOCALAPPDATA and APPDATA before anything starts, and `folders()` does the same for
the command line started without the window."""
import ctypes
import errno
import os
import signal
import struct
import sys
import time
from pathlib import Path

IS_MAC = sys.platform == 'darwin'
ACCOUNT = 'xiaowei'   # the account every secret of this software is filed under; the service is the name Windows would use
_libproc = None
_security = None


def folders(env=None):
    """The two Windows folder variables the rest of the code builds its paths from, set to the user's Library (same rule as shell/mac-runtime.cjs)."""
    env = os.environ if env is None else env
    if IS_MAC:
        support = Path.home() / 'Library' / 'Application Support'
        env.setdefault('APPDATA', str(support))
        env.setdefault('LOCALAPPDATA', str(support / '小薇' / '本机'))
    return env


def for_plugins(env=None):
    """The two places in the user's home a plugin needs on a Mac, handed on by name as a plugin may not look for a home folder: the fonts the user
    installed, and Movies, where JianYing and CapCut keep their drafts."""
    env = os.environ if env is None else env
    if IS_MAC:
        env.setdefault('CREATOR_USER_FONTS', str(Path.home() / 'Library' / 'Fonts'))
        env.setdefault('CREATOR_MOVIES_DIR', str(Path.home() / 'Movies'))
    return env


PLACES = (('Desktop', '「桌面」'), ('Documents', '「文稿」'), ('Downloads', '「下载」'), ('Library/Mobile Documents', '「iCloud 云盘」'), ('Library/CloudStorage', '云盘'))


def not_allowed(error, where, home=None):
    """What to tell the user when macOS itself refused a folder the user has not allowed (Desktop, Documents, Downloads, external and
    network disks): the refusal is EPERM, an ordinary missing right is EACCES. '' for anything else. Same words as shell/mac-allow.cjs."""
    if not IS_MAC or getattr(error, 'errno', None) != errno.EPERM:
        return ''
    where, home = str(where), str(home or Path.home())
    name = next((n for d, n in PLACES if (where + '/').startswith(f'{home}/{d}/')), '移动硬盘或网络硬盘' if where.startswith('/Volumes/') else '')
    return name and f'系统没让小薇用{name}里的文件。打开「系统设置」，点「隐私与安全性」，再点「文件与文件夹」，把「小薇」下面对应的开关打开，然后退出小薇，重新打开再试。'


def _proc():
    global _libproc
    if _libproc is None:
        _libproc = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True)
    return _libproc


def _info(pid):
    """(parent, group, started) of a running process, or None. started is seconds since 1970, to the microsecond."""
    buf = ctypes.create_string_buffer(136)   # struct proc_bsdinfo
    if _proc().proc_pidinfo(int(pid), 3, ctypes.c_uint64(0), buf, 136) != 136:
        return None
    parent = struct.unpack_from('=I', buf.raw, 16)[0]
    status = struct.unpack_from('=I', buf.raw, 4)[0]
    group = struct.unpack_from('=I', buf.raw, 100)[0]
    sec, usec = struct.unpack_from('=QQ', buf.raw, 120)
    return None if status == 5 else (parent, group, sec + usec / 1e6)   # 5: a zombie, over already


def alive(pid):
    """Whether the process still runs (a zombie nobody has waited for does not count)."""
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False
    return _info(pid) is not None


def started(pid):
    """When the process began, or None. The same number with the same start time is the same process; a number alone gets used again."""
    got = _info(pid)
    return got[2] if got else None


def exe_of(pid):
    """Full path of the program a process runs, or ''."""
    buf = ctypes.create_string_buffer(4096)
    n = _proc().proc_pidpath(int(pid), buf, 4096)
    return buf.raw[:n].decode('utf-8', 'replace') if n > 0 else ''


def pids():
    """Every process id on this Mac."""
    p = _proc()
    n = p.proc_listallpids(None, 0)
    if n <= 0:
        return []
    arr = (ctypes.c_int * (n + 64))()
    n = p.proc_listallpids(arr, ctypes.sizeof(arr))
    return [arr[i] for i in range(max(0, n)) if arr[i] > 0]


def tree(pid):
    """The process and everything started from it, parents first."""
    kids = {}
    for p in pids():
        got = _info(p)
        if got:
            kids.setdefault(got[0], []).append(p)
    out, todo = [], [int(pid)]
    while todo:
        p = todo.pop(0)
        if p not in out:
            out.append(p)
            todo += kids.get(p, [])
    return out


def kill_tree(pid, wait=3.0, also_group=True):
    """Stop a process and everything started from it: asked first, then forced. Each is stopped only while it is still the same process.
    True when all are gone. Never touches this process or its parents."""
    mine, spare = os.getpid(), {0, 1, os.getpid(), os.getppid()}
    if int(pid) in spare:
        return False
    found = {}
    for p in tree(pid):
        got = _info(p)
        if got and p not in spare:
            found[p] = got[2]
    if also_group:   # what a shell left behind in the group the process leads: its parent is gone, the tree no longer shows it
        for p in pids():
            got = _info(p)
            if got and got[1] == int(pid) and p not in spare and os.getpgid(mine) != int(pid):
                found[p] = got[2]

    def left():
        return [p for p, at in found.items() if started(p) == at]

    def send(sig):
        for p in left():
            try:
                os.kill(p, sig)
            except OSError:
                pass
    send(signal.SIGTERM)
    end = time.monotonic() + max(0.0, wait)
    while left() and time.monotonic() < end:
        time.sleep(0.05)
    if left():
        send(signal.SIGKILL)
        end = time.monotonic() + 2
        while left() and time.monotonic() < end:
            time.sleep(0.05)
    return not left()


def _sec():
    global _security
    if _security is None:
        s = ctypes.CDLL('/System/Library/Frameworks/Security.framework/Security')
        u32, ptr = ctypes.c_uint32, ctypes.c_void_p
        s.SecKeychainSetUserInteractionAllowed.argtypes = [ctypes.c_ubyte]
        s.SecKeychainFindGenericPassword.argtypes = [ptr, u32, ctypes.c_char_p, u32, ctypes.c_char_p, ctypes.POINTER(u32), ctypes.POINTER(ptr), ctypes.POINTER(ptr)]
        s.SecKeychainAddGenericPassword.argtypes = [ptr, u32, ctypes.c_char_p, u32, ctypes.c_char_p, u32, ctypes.c_char_p, ctypes.POINTER(ptr)]
        s.SecKeychainItemModifyAttributesAndData.argtypes = [ptr, ptr, u32, ctypes.c_char_p]
        s.SecKeychainItemFreeContent.argtypes = [ptr, ptr]
        s.SecKeychainItemDelete.argtypes = [ptr]
        s.SecKeychainGetStatus.argtypes = [ptr, ctypes.POINTER(u32)]
        for f in ('SecKeychainSetUserInteractionAllowed', 'SecKeychainFindGenericPassword', 'SecKeychainAddGenericPassword',
                  'SecKeychainItemModifyAttributesAndData', 'SecKeychainItemFreeContent', 'SecKeychainItemDelete', 'SecKeychainGetStatus'):
            getattr(s, f).restype = ctypes.c_int32
        s.SecKeychainSetUserInteractionAllowed(0)   # a locked keychain answers with an error; nothing waits for a dialog nobody sees
        _security = s
    return _security


NOT_FOUND = -25300   # errSecItemNotFound
REFUSED = (-25293, -25308, -25315, -128)   # the keychain would have to ask the user first


def _find(target, want_data=True):
    """(code, the bytes kept, None), or with want_data off (code, None, the entry itself, which the caller gives back with _drop)."""
    s, name, who = _sec(), str(target).encode('utf-8'), ACCOUNT.encode()
    n, data, item = ctypes.c_uint32(), ctypes.c_void_p(), ctypes.c_void_p()
    code = s.SecKeychainFindGenericPassword(None, len(name), name, len(who), who, ctypes.byref(n) if want_data else None,
                                            ctypes.byref(data) if want_data else None, None if want_data else ctypes.byref(item))
    value = None
    if code == 0 and want_data:
        value = ctypes.string_at(data, n.value) if data and n.value else b''
        if data:
            s.SecKeychainItemFreeContent(None, data)
    return code, value, item


def _drop(item):
    if item:
        cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        cf.CFRelease.argtypes, cf.CFRelease.restype = [ctypes.c_void_p], None
        cf.CFRelease(item)


def _unlocked():
    state = ctypes.c_uint32()
    return _sec().SecKeychainGetStatus(None, ctypes.byref(state)) == 0 and bool(state.value & 1)


def keychain_get(target):
    """The secret kept under this name (str), or None when there is none. OSError when the keychain itself would not answer (it is locked).
    An entry is read only by the program that made it, told by its signature. One an app with another Python left behind can never be read
    without a dialog: that counts as none, and keeping the secret again puts it right."""
    code, value, _ = _find(target)
    if code == NOT_FOUND or code in REFUSED and _unlocked():
        return None
    if code:
        raise OSError(errno.EACCES, f'没能从钥匙串读出这一条（错误 {code}）。')
    return value.decode('utf-8')


def keychain_set(target, secret):
    """Keep a secret in the login keychain, over the one there may be. It goes from memory to the keychain, never through a command line or a file."""
    s, name, who = _sec(), str(target).encode('utf-8'), ACCOUNT.encode()
    raw = secret if isinstance(secret, bytes) else str(secret).encode('utf-8')
    code, _, item = _find(target, want_data=False)
    try:
        if code == 0:
            code = s.SecKeychainItemModifyAttributesAndData(item, None, len(raw), raw)
            if _unlocked() and (code or _find(target)[1] != raw):   # another signature's entry: written over it still could not be read, so a new one takes its place
                code = s.SecKeychainItemDelete(item) or NOT_FOUND
        if code == NOT_FOUND:
            code = s.SecKeychainAddGenericPassword(None, len(name), name, len(who), who, len(raw), raw, None)
    finally:
        _drop(item)
    if code:
        raise OSError(errno.EACCES, f'没能存进钥匙串（错误 {code}）。')
    return True


def keychain_delete(target):
    """Take the secret out. True when it was there."""
    code, _, item = _find(target, want_data=False)
    if code == NOT_FOUND:
        return False
    if code == 0:
        code = _sec().SecKeychainItemDelete(item)
        _drop(item)
    if code:
        raise OSError(errno.EACCES, f'没能从钥匙串删掉这一条（错误 {code}）。')
    return True


folders()
for_plugins()
