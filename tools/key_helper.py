"""Keep route keys in the current Windows user's Generic Credentials vault."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import hmac
import os
import re
import secrets
import sys
import threading
import time

SAFE_ID = re.compile(r'[a-z0-9][a-z0-9-]{0,63}\Z')
GENERIC, LOCAL_MACHINE, NOT_FOUND, MAX_BYTES = 1, 2, 1168, 2560


def _onmac():
    """macOS: the login keychain, through core/onmac.py. Loaded by its path: the apiKeyHelper runs isolated (-I), where nothing of the software is importable."""
    if _onmac.module is None:
        import importlib.util
        from pathlib import Path
        spec = importlib.util.spec_from_file_location('creator_onmac', Path(__file__).resolve().parents[1] / 'core' / 'onmac.py')
        _onmac.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_onmac.module)
    return _onmac.module


_onmac.module = None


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
        if sys.platform == 'darwin':
            _onmac().keychain_set(target, key)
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
        if sys.platform == 'darwin':
            found = _onmac().keychain_get(target)
            return found is not None if exists else found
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
        if sys.platform == 'darwin':
            return _onmac().keychain_delete(target)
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
