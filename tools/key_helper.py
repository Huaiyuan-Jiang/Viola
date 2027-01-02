"""Keep route keys in the current user's credential store (Windows Credential Manager, or 0600 XDG file on POSIX)."""
import contextlib
import ctypes as c
from ctypes import wintypes as w
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import threading
import time

SAFE_ID = re.compile(r'[a-z0-9][a-z0-9-]{0,63}\Z')
GENERIC, LOCAL_MACHINE, NOT_FOUND, MAX_BYTES = 1, 2, 1168, 2560
_FILE_LOCK = threading.Lock()


def _vault_file():
    """POSIX private credential file path under the user's config dir (respects CREATOR_USER_DIR, macOS Application Support, and XDG_CONFIG_HOME)."""
    given = os.environ.get('CREATOR_USER_DIR')
    if given:
        base = Path(given)
    else:
        if os.environ.get('APPDATA'):
            cfg = os.environ['APPDATA']
        elif sys.platform == 'darwin':
            cfg = str(Path.home() / 'Library' / 'Application Support')
        else:
            cfg = os.environ.get('XDG_CONFIG_HOME') or str(Path.home() / '.config')
        base = Path(cfg) / '小薇'
    return base / '插件密钥' / 'route_secrets.json'


def _secure_posix_dir(folder):
    if folder.is_symlink():
        raise OSError('凭据目录是符号链接，拒绝访问。')
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    dir_fd = os.open(folder, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0))
    try:
        st = os.fstat(dir_fd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            raise OSError('凭据目录类型或所有者不安全，拒绝访问。')
        os.fchmod(dir_fd, 0o700)
    finally:
        os.close(dir_fd)


@contextlib.contextmanager
def _posix_lock(path):
    import fcntl
    folder = path.parent
    _secure_posix_dir(folder)
    lock_path = folder / f'.{path.name}.lock'
    if lock_path.is_symlink():
        raise OSError('凭据锁文件是符号链接，拒绝访问。')
    with _FILE_LOCK:
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
                raise OSError('凭据锁文件类型或所有者不安全，拒绝访问。')
            os.fchmod(fd, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _posix_read_all(path):
    if path.is_symlink():
        raise OSError('凭据文件是符号链接，拒绝读取。')
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    except FileNotFoundError:
        return {}
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise OSError('凭据文件不是普通文件。')
        if st.st_uid != os.getuid() or (st.st_mode & 0o077) != 0:
            raise OSError('凭据文件所有者或权限不安全（要求仅当前用户可读写 0600），拒绝读取。')
        with os.fdopen(fd, 'r', encoding='utf-8') as f:
            fd = -1
            data = json.load(f)
    except ValueError:
        raise OSError('凭据文件格式已损坏。') from None
    finally:
        if fd >= 0:
            os.close(fd)
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise OSError('凭据文件内容格式无效。')
    return data


def _posix_write_all(path, data):
    folder = path.parent
    if path.is_symlink():
        raise OSError('凭据路径包含符号链接，拒绝写入。')
    _secure_posix_dir(folder)
    tmp = folder / f'.{path.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp'
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            fd = -1
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        tmp.unlink(missing_ok=True)
        raise


class Credential(c.Structure):
    _fields_ = [
        ('Flags', w.DWORD), ('Type', w.DWORD), ('TargetName', w.LPWSTR),
        ('Comment', w.LPWSTR), ('LastWritten', w.FILETIME), ('CredentialBlobSize', w.DWORD),
        ('CredentialBlob', c.POINTER(c.c_ubyte)), ('Persist', w.DWORD),
        ('AttributeCount', w.DWORD), ('Attributes', c.c_void_p),
        ('TargetAlias', w.LPWSTR), ('UserName', w.LPWSTR),
    ]


class Vault:
    def __init__(self, scope, *, memory=False):
        self.scope = self._part(scope)
        self.memory = {} if memory or os.getenv('CREATOR_FAKE_ONLY') == '1' else None

    @staticmethod
    def _part(value):
        if not isinstance(value, str) or not SAFE_ID.fullmatch(value):
            raise ValueError('凭据编号无效。')
        return value

    def target(self, slot):
        return f'creator-route/{self.scope}/{self._part(slot)}'

    @staticmethod
    def clean(key):
        if not isinstance(key, str):
            raise ValueError('请粘贴 API Key。')
        key = key.strip()
        if not key or not key.isascii() or any(not 33 <= ord(ch) <= 126 for ch in key) or len(key) > MAX_BYTES:
            raise ValueError('请重新复制 API Key。')
        return key

    @staticmethod
    def _api():
        if os.name != 'nt':
            raise OSError('此设备没有 Windows 凭据管理器。')
        api = c.WinDLL('Advapi32', use_last_error=True)
        api.CredWriteW.argtypes = (c.POINTER(Credential), w.DWORD)
        api.CredReadW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(c.POINTER(Credential)))
        api.CredDeleteW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD)
        for name in ('CredWriteW', 'CredReadW', 'CredDeleteW'):
            getattr(api, name).restype = w.BOOL
        api.CredFree.argtypes = (c.c_void_p,)
        api.CredFree.restype = None
        return api

    @staticmethod
    def _failure():
        raise OSError(c.get_last_error(), '无法访问 Windows 凭据管理器。')

    def save(self, slot, key):
        target, key = self.target(slot), self.clean(key)
        if self.memory is not None:
            self.memory[target] = key
            return
        if os.name != 'nt':
            path = _vault_file()
            with _posix_lock(path):
                data = _posix_read_all(path)
                data[target] = key
                _posix_write_all(path, data)
            return
        raw = key.encode('ascii')
        buffer = (c.c_ubyte * len(raw)).from_buffer_copy(raw)
        record = Credential(Type=GENERIC, TargetName=target, CredentialBlobSize=len(raw),
                            CredentialBlob=buffer, Persist=LOCAL_MACHINE)
        try:
            if not self._api().CredWriteW(c.byref(record), 0):
                self._failure()
        finally:
            c.memset(buffer, 0, len(raw))

    def _read(self, slot, *, exists=False):
        target = self.target(slot)
        if self.memory is not None:
            return target in self.memory if exists else self.memory.get(target)
        if os.name != 'nt':
            path = _vault_file()
            if not path.parent.exists():
                return False if exists else None
            with _posix_lock(path):
                data = _posix_read_all(path)
            return target in data if exists else data.get(target)
        api, record = self._api(), c.POINTER(Credential)()
        if not api.CredReadW(target, GENERIC, 0, c.byref(record)):
            if c.get_last_error() == NOT_FOUND:
                return False if exists else None
            self._failure()
        try:
            if exists:
                return True
            return c.string_at(record.contents.CredentialBlob, record.contents.CredentialBlobSize).decode('ascii')
        finally:
            api.CredFree(record)

    def read(self, slot):
        return self._read(slot)

    def exists(self, slot):
        return self._read(slot, exists=True)

    def delete(self, slot):
        target = self.target(slot)
        if self.memory is not None:
            return self.memory.pop(target, None) is not None
        if os.name != 'nt':
            path = _vault_file()
            if not path.exists() and not path.is_symlink():
                return False
            with _posix_lock(path):
                data = _posix_read_all(path)
                if target not in data:
                    return False
                del data[target]
                _posix_write_all(path, data)
            return True
        if self._api().CredDeleteW(target, GENERIC, 0):
            return True
        if c.get_last_error() == NOT_FOUND:
            return False
        self._failure()


def key_digest(nonce, key):
    return hashlib.sha256(f'{nonce}:{key}'.encode('utf-8')).hexdigest()


PIPE = re.compile(r'creator-key-[0-9a-f]{32}\Z')
HANDS = ('cmd.exe', 'node.exe', 'claude.exe')   # what stands between Claude Code and the apiKeyHelper it runs (cmd /d /s /c, a .cmd shim, node)


def process_table():
    """{pid: (parent pid, program name in lower case)} of every process now, from a Toolhelp snapshot."""
    class Entry(c.Structure):
        _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('th32ProcessID', w.DWORD), ('th32DefaultHeapID', c.c_void_p),
                    ('th32ModuleID', w.DWORD), ('cntThreads', w.DWORD), ('th32ParentProcessID', w.DWORD), ('pcPriClassBase', c.c_long),
                    ('dwFlags', w.DWORD), ('szExeFile', c.c_wchar * 260)]
    k = c.WinDLL('kernel32', use_last_error=True)
    k.CreateToolhelp32Snapshot.restype, k.CreateToolhelp32Snapshot.argtypes = w.HANDLE, (w.DWORD, w.DWORD)
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = (w.HANDLE, c.POINTER(Entry))
    k.CloseHandle.argtypes = (w.HANDLE,)
    snap, entry, table = k.CreateToolhelp32Snapshot(2, 0), Entry(), {}
    if snap in (None, w.HANDLE(-1).value):
        return table
    try:
        entry.dwSize = c.sizeof(Entry)
        more = k.Process32FirstW(snap, c.byref(entry))
        while more:
            table[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile.lower())
            more = k.Process32NextW(snap, c.byref(entry))
    finally:
        k.CloseHandle(snap)
    return table


def handed_by(client, owner, table, hops=4):
    """Whether `owner` (the Claude Code process the desk started) runs `client` the way it runs its apiKeyHelper: from the client's parent up
    to the owner only cmd, node or claude. A member's own command goes through the shell its tools use (bash, PowerShell) and is not."""
    pid = client
    for _ in range(hops):
        parent = table.get(pid, (None, ''))[0]
        if not parent or parent == pid:
            return False
        if parent == owner:
            return True
        if table.get(parent, (0, ''))[1] not in HANDS:
            return False
        pid = parent
    return False


class KeyPipe:
    """A key handed over a named pipe of this turn, never on a command line (the apiKeyHelper's --nonce and --digest could be read off
    the process list and replayed). Each client that connects is looked at with `allowed(its pid)`: no, and it reads nothing. The first one
    allowed gets it and the pipe closes: Claude Code asks as it starts, before the model can run anything."""
    OUT, FIRST, REJECT_REMOTE, CONNECTED = 2, 0x80000, 8, 535

    def __init__(self, key, allowed):
        self.name, self.key, self.allowed, self.closing = 'creator-key-' + secrets.token_hex(16), key, allowed, False
        self.path = '\\\\.\\pipe\\' + self.name
        self.k = c.WinDLL('kernel32', use_last_error=True)
        self.k.CreateNamedPipeW.restype, self.k.CreateNamedPipeW.argtypes = w.HANDLE, (w.LPCWSTR, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.DWORD, c.c_void_p)
        for name, args in (('ConnectNamedPipe', (w.HANDLE, c.c_void_p)), ('GetNamedPipeClientProcessId', (w.HANDLE, c.POINTER(w.ULONG))),
                           ('WriteFile', (w.HANDLE, c.c_char_p, w.DWORD, c.POINTER(w.DWORD), c.c_void_p)), ('FlushFileBuffers', (w.HANDLE,)),
                           ('DisconnectNamedPipe', (w.HANDLE,)), ('CloseHandle', (w.HANDLE,))):
            getattr(self.k, name).argtypes = args
        self.thread = threading.Thread(target=self._serve, name='key-pipe', daemon=True)
        self.thread.start()

    def _serve(self):
        k = self.k
        while not self.closing:   # one instance at a time, made with FIRST: nobody else holds this name meanwhile
            handle = k.CreateNamedPipeW(self.path, self.OUT | self.FIRST, self.REJECT_REMOTE, 1, 4096, 4096, 0, None)
            if handle in (None, w.HANDLE(-1).value):
                return
            try:
                if not (k.ConnectNamedPipe(handle, None) or c.get_last_error() == self.CONNECTED) or self.closing:
                    continue
                pid = w.ULONG()
                if k.GetNamedPipeClientProcessId(handle, c.byref(pid)) and self.allowed(pid.value):
                    data, done = (self.key + '\n').encode('ascii'), w.DWORD()
                    if k.WriteFile(handle, data, len(data), c.byref(done), None) and done.value == len(data):
                        k.FlushFileBuffers(handle)
                        self.closing, self.key = True, ''   # handed once, then the pipe is gone (a member that made Claude Code
                        # its parent, low integrity too, read it again while the turn went on); Claude Code keeps it for the turn (HELPER_TTL)
            finally:
                k.DisconnectNamedPipe(handle)
                k.CloseHandle(handle)

    def close(self):
        self.closing, self.key = True, ''
        try:   # wakes the wait for a client
            open(self.path, 'rb').close()
        except OSError:
            pass
        self.thread.join(2)


def from_pipe(name, tries=100):
    """The key the pipe of this turn hands this process, or ''. Busy (another client on it): tried again for a few seconds."""
    for _ in range(tries):
        try:
            pipe = open('\\\\.\\pipe\\' + name, 'rb', buffering=0)
        except FileNotFoundError:
            return ''
        except OSError:
            time.sleep(0.05)
            continue
        data = b''
        with pipe:
            while not data.endswith(b'\n') and len(data) <= MAX_BYTES:
                try:
                    chunk = pipe.read(MAX_BYTES + 2)
                except OSError:   # the desk let go: turned down, or all of it sent
                    break
                if not chunk:
                    break
                data += chunk
        return data.decode('ascii', 'replace').strip() if data.endswith(b'\n') else ''
    return ''


def main(args):
    """Private stdout protocol for the CLI's apiKeyHelper command only. On Windows only `--pipe <name>`: the key comes from the desk over this
    turn's pipe, to the helper Claude Code itself runs. Elsewhere the form with --nonce and --digest: the digest proves the caller
    already holds this very key, so a member that calls it by hand gets nothing (the bare three-word form is gone)."""
    if len(args) == 2 and args[0] == '--pipe' and PIPE.fullmatch(args[1]) and os.name == 'nt':
        key = from_pipe(args[1])
        if not key:
            return 1
        sys.stdout.write(key + '\n')
        return 0
    if (os.name == 'nt' or len(args) != 7 or args[0] != '--read' or args[3::2] != ['--nonce', '--digest']
            or not re.fullmatch('[0-9a-f]{32}', args[4]) or not re.fullmatch('[0-9a-f]{64}', args[6])):
        return 2
    try:
        key = Vault(args[1]).read(args[2])
        if key is None or not hmac.compare_digest(key_digest(args[4], key), args[6]):
            return 1
        sys.stdout.write(key + '\n')
        return 0
    except (OSError, ValueError):
        return 1


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
