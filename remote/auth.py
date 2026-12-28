"""Passcode, sessions, one-time pairing codes, login rate limit and CSRF checks for the remote daemon (standard library only).

Secrets live in the Windows Credential Manager (generic credentials, this user only). Where that is not available they fall back to
a file only this user can read (headless.server.write_state_file: a protected DACL on Windows, 0600 elsewhere). Tests use the
in-memory store. A secret never goes into source, a log or a public API answer."""
import ctypes
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from ctypes import wintypes as w
from pathlib import Path

COOKIE = 'creator_remote_session'
CSRF_HEADER = 'X-Creator-Client'
CSRF_VALUE = 'mobile-pwa'
SESSION_SECONDS = 14 * 24 * 3600
PAIR_SECONDS = 300
WINDOW_SECONDS = 60.0
MAX_FAILURES = 5            # per client address inside the window
MAX_GLOBAL_FAILURES = 25    # all addresses together (a client behind a proxy can choose what it claims to be)
MAX_SESSIONS = 200
MUTATING = ('POST', 'PUT', 'PATCH', 'DELETE')
PASSCODE_SLOT = 'passcode'
READ_AGAIN_SECONDS = 1.0     # how long a passcode that could not be read is tried again before everyone is signed out
TARGET_PREFIX = 'creator-remote/'

GENERIC, LOCAL_MACHINE, NOT_FOUND = 1, 2, 1168


def state_dir():
    """Where the desktop keeps its own files (shell/main.cjs: %LOCALAPPDATA%/小薇/窗口 since the old %APPDATA%/creator-shell
    while that could not be moved); CREATOR_REMOTE_STATE_DIR overrides it."""
    given = os.environ.get('CREATOR_REMOTE_STATE_DIR')
    if given:
        return Path(given)
    old = Path(os.environ.get('APPDATA') or Path.home() / '.config') / 'creator-shell'
    mine = Path(os.environ['LOCALAPPDATA']) / '小薇' / '窗口' if os.environ.get('LOCALAPPDATA') else old
    return old if old.is_dir() and not mine.is_dir() else mine


class _Credential(ctypes.Structure):
    _fields_ = [('Flags', w.DWORD), ('Type', w.DWORD), ('TargetName', w.LPWSTR), ('Comment', w.LPWSTR), ('LastWritten', w.FILETIME),
                ('CredentialBlobSize', w.DWORD), ('CredentialBlob', ctypes.POINTER(ctypes.c_ubyte)), ('Persist', w.DWORD),
                ('AttributeCount', w.DWORD), ('Attributes', ctypes.c_void_p), ('TargetAlias', w.LPWSTR), ('UserName', w.LPWSTR)]


def _advapi():
    if os.name != 'nt':
        raise OSError('这台设备没有 Windows 凭据管理器。')
    api = ctypes.WinDLL('advapi32', use_last_error=True)
    api.CredWriteW.argtypes = (ctypes.POINTER(_Credential), w.DWORD)
    api.CredReadW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.POINTER(_Credential)))
    api.CredDeleteW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD)
    for name in ('CredWriteW', 'CredReadW', 'CredDeleteW'):
        getattr(api, name).restype = w.BOOL
    api.CredFree.argtypes = (ctypes.c_void_p,)
    api.CredFree.restype = None
    return api


@contextmanager
def state_lock(path):
    """Serialise read-modify-write across the desktop commands and the running daemon."""
    from core import events
    hold = events.claim(path)
    if hold is None:
        raise RuntimeError('远控设置正在保存，请稍后再试。')
    try:
        yield
    finally:
        events.let_go(hold)


class SecretStore:
    """slot name -> secret text. backend: 'wcm' (Credential Manager, falling back to the private file when it fails), 'file', or
    'memory' (tests). Reads never raise: a missing or unreadable secret is None."""

    def __init__(self, directory=None, backend=None):
        self.directory = Path(directory) if directory else state_dir()
        if backend is None:
            fake = os.environ.get('CREATOR_REMOTE_FAKE_VAULT')   # 1: memory (tests); file: the private file in this state folder (checks on a shared machine)
            backend = 'memory' if fake == '1' else 'file' if fake == 'file' else ('wcm' if os.name == 'nt' else 'keychain' if sys.platform == 'darwin' else 'file')
        self.backend = backend
        self.memory = {}
        self._lock = threading.Lock()
        self.last_error = ''
        self.read_failed = False   # distinguish an unreadable store from first use

    @property
    def file(self):
        return self.directory / 'remote_secrets.json'

    @staticmethod
    def target(slot):
        if not isinstance(slot, str) or not slot or len(slot) > 80 or any(c in slot for c in '\\/\0'):
            raise ValueError('凭据名不对。')
        return TARGET_PREFIX + slot

    def _wcm_write(self, slot, value):
        raw = value.encode('utf-16-le')
        buffer = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
        record = _Credential(Type=GENERIC, TargetName=self.target(slot), CredentialBlobSize=len(raw), CredentialBlob=buffer,
                             Persist=LOCAL_MACHINE, UserName='creator-remote')
        try:
            if not _advapi().CredWriteW(ctypes.byref(record), 0):
                raise OSError(ctypes.get_last_error(), '写不进 Windows 凭据管理器。')
        finally:
            ctypes.memset(buffer, 0, len(raw))

    def _wcm_read(self, slot):
        api, record = _advapi(), ctypes.POINTER(_Credential)()
        if not api.CredReadW(self.target(slot), GENERIC, 0, ctypes.byref(record)):
            if ctypes.get_last_error() == NOT_FOUND:
                return None
            raise OSError(ctypes.get_last_error(), '读不了 Windows 凭据管理器。')
        try:
            size = record.contents.CredentialBlobSize
            return ctypes.string_at(record.contents.CredentialBlob, size).decode('utf-16-le') if size else ''
        finally:
            api.CredFree(record)

    def _wcm_delete(self, slot):
        if not _advapi().CredDeleteW(self.target(slot), GENERIC, 0) and ctypes.get_last_error() != NOT_FOUND:
            raise OSError(ctypes.get_last_error(), '删不掉 Windows 凭据管理器里的条目。')

    def _file_read_all(self):
        try:
            data = json.loads(self.file.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict) or not all(isinstance(v, str) for v in data.values()):
            raise ValueError('读不到已保存的口令，请稍后再试。')
        return data

    def _file_write_all(self, data):
        from headless.server import write_state_file
        write_state_file(self.file, data)

    def set(self, slot, value):
        if not isinstance(value, str):
            raise ValueError('凭据要是文字。')
        self.target(slot)
        with self._lock:
            if self.backend == 'memory':
                self.memory[slot] = value
                return
            try:
                with state_lock(self.directory / 'remote-secrets.lock'):
                    self._save(slot, value)
                    fresh = SecretStore(self.directory, self.backend)
                    if fresh.get(slot) != value:
                        raise ValueError
            except (OSError, ValueError, RecursionError):
                raise RuntimeError('无法确认口令已保存，请稍后再试。') from None

    def _keychain_save(self, slot, value, data):
        """苹果的登录钥匙串。软件换过版本以后，旧版存的那条可能不让新版改：拿掉重存一条；钥匙串不答应，就存进只有本人能读的文件。"""
        from core import onmac
        for _ in range(2):
            try:
                onmac.keychain_set(self.target(slot), value)
                if onmac.keychain_get(self.target(slot)) == value:
                    if data.pop(slot, None) is not None:
                        self._file_write_all(data)
                    return
            except OSError as error:
                self.last_error = str(error)
            try:
                onmac.keychain_delete(self.target(slot))
            except OSError:
                break
        data[slot] = value
        self._file_write_all(data)

    def _keychain_read(self, slot):
        """钥匙串里的，没有或者不给就看文件里有没有；两边都没有、钥匙串又报错，才算读不到。"""
        from core import onmac
        trouble = None
        try:
            found = onmac.keychain_get(self.target(slot))
        except OSError as error:
            found, trouble = None, error
        kept = self._file_read_all().get(slot)   # 文件里还有，就是上次钥匙串没收下，那份才是新的
        if kept is None and trouble:
            raise trouble
        return found if kept is None else kept

    def _save(self, slot, value):
        data = self._file_read_all()
        if self.backend == 'keychain':
            return self._keychain_save(slot, value, data)
        if self.backend == 'wcm':
            primary = self._wcm_read(slot)
            if primary is not None:
                # Remove any obsolete fallback while the authoritative value is still valid.
                if slot in data:
                    del data[slot]
                    self._file_write_all(data)
                    if slot in self._file_read_all():
                        raise ValueError
                self._wcm_write(slot, value)
                return
            if slot not in data:
                try:
                    self._wcm_write(slot, value)
                    return
                except OSError:
                    if self._wcm_read(slot) is not None:
                        raise
        # Keep file-only entries in place. Never shadow an existing system credential.
        data[slot] = value
        self._file_write_all(data)

    def get(self, slot):
        with self._lock:
            self.target(slot)
            self.read_failed = False
            if self.backend == 'memory':
                return self.memory.get(slot)
            try:
                if self.backend == 'keychain':
                    return self._keychain_read(slot)
                if self.backend == 'wcm':
                    found = self._wcm_read(slot)
                    if found is not None:
                        return found
                return self._file_read_all().get(slot)
            except (OSError, ValueError, RecursionError) as error:
                self.last_error = str(error)
                self.read_failed = True
                return None

    def delete(self, slot):
        with self._lock:
            self.target(slot)
            if self.backend == 'memory':
                self.memory.pop(slot, None)
                return
            with state_lock(self.directory / 'remote-secrets.lock'):
                if self.backend == 'keychain':   # 读只读钥匙串：先删它，删不掉就报错，不能只删了文件里那条、密码其实还在用
                    from core import onmac
                    onmac.keychain_delete(self.target(slot))
                data = self._file_read_all()
                if slot in data:
                    del data[slot]
                    self._file_write_all(data)
                if self.backend == 'wcm':
                    self._wcm_delete(slot)


def _same(a, b):
    return secrets.compare_digest(a.encode('utf-8'), b.encode('utf-8'))


class AuthManager:
    """The one passcode (also the Bearer token of peers and command-line callers), browser sessions and one-time pairing codes.

    Fail closed: `enabled=True` (the default) means authentication is required. Only a test passing `enabled=False` switches it off.
    When the passcode cannot be read (Credential Manager error, missing secret) nothing is let in: identify() answers None."""

    def __init__(self, store, enabled=True, clock=time.time):
        self.store = store
        self.clock = clock
        self.required = bool(enabled)
        self._lock = threading.RLock()
        self._sessions = {}    # session token -> expiry
        self._pairs = {}       # pairing code -> expiry
        self._failures = {}    # address -> [times]
        self._global = []
        self._seen = None
        self._epoch = 0        # grows whenever the passcode changes; a sign-in only counts inside the epoch it was checked in
        self._streams = set()
        self._unread = False   # the last look at the passcode failed to the end: the next ones do not wait again
        if self.required:
            try:
                self.ensure_passcode()
            except Exception:   # noqa: BLE001 - the secret store is broken: stay closed
                pass

    # ---- passcode

    @property
    def epoch(self):
        # Desktop rotation runs in a separate process. Refresh at the point of use, even between watcher ticks.
        return self._snapshot()[0] if self.required else self._epoch

    def _look(self):
        """The saved passcode, '' when there is none. A read that fails is tried again while whoever asked waits, so one failed read neither
        signs a phone out nor cuts its film, and nothing goes out before the passcode is known to be the same; one that keeps failing is ''."""
        until = time.monotonic() + READ_AGAIN_SECONDS
        while True:
            try:
                value = self.store.get(PASSCODE_SLOT)
                failed = value is None and getattr(self.store, 'read_failed', False)
            except Exception:   # noqa: BLE001
                value, failed = None, True
            if not failed or self._unread or time.monotonic() >= until:
                self._unread = failed
                return value if isinstance(value, str) else ''
            time.sleep(0.05)

    def _snapshot(self):
        """(epoch, passcode) read together; a passcode that differs from the last one seen starts a new epoch."""
        dropped = []
        with self._lock:
            value = self._look()
            if self._seen is not None and value != self._seen:   # changed from outside (the desktop or the command line): everyone signs in again
                self._epoch += 1
                self._sessions.clear()
                self._pairs.clear()
                dropped = self._take_streams()
            self._seen = value
            epoch = self._epoch
        self._close_all(dropped)
        return epoch, value

    def passcode(self):
        return self._snapshot()[1]

    @property
    def enabled(self):
        """True when a passcode is set and readable."""
        return bool(self.passcode().strip())

    def ensure_passcode(self):
        """The passcode, made on first use: 24 random bytes (192 bits) in URL-safe text. A store that could not be read never gets a new one."""
        current = self.passcode()
        if not current.strip():
            if getattr(self.store, 'read_failed', False):
                return ''
            current = secrets.token_urlsafe(24)
            self.store.set(PASSCODE_SLOT, current)
        return current

    def rotate(self):
        """A new passcode; every browser session, pairing code and open event stream from before is dropped."""
        value = secrets.token_urlsafe(24)
        self.store.set(PASSCODE_SLOT, value)
        if self.store.get(PASSCODE_SLOT) != value:
            raise RuntimeError('无法确认口令已保存，请稍后再试。')
        with self._lock:
            self._epoch += 1
            self._sessions.clear()
            self._pairs.clear()
            self._seen = value
            dropped = self._take_streams()
        self._close_all(dropped)
        return value

    def check_bearer(self, value):
        code = self.passcode()
        return bool(code) and isinstance(value, str) and bool(value) and _same(value.strip(), code)

    # ---- the phone's desktop widget: a key that only reads progress (server.py /api/widget/progress), nothing else.
    # Worked out from the passcode, so it is not stored anywhere and changing the passcode takes every widget's key back.

    def widget_key(self):
        code = self.passcode()
        return 'wg_' + hmac.new(code.encode('utf-8'), b'creator-remote-widget-v1', hashlib.sha256).hexdigest()[:40] if code else None

    def check_widget(self, value):
        key = self.widget_key()
        return bool(key) and isinstance(value, str) and bool(value) and _same(value.strip(), key)

    # ---- live event streams (local and proxied) that a sign-out or a new passcode must cut

    def open_stream(self, token=None, close=None, epoch=None):
        """Register a stream; the caller checks handle.alive() and calls handle.release() in a finally. `epoch` is the one the request
        was identified in (a passcode change since then makes the stream dead on arrival)."""
        handle = Stream(self, token, self._epoch if epoch is None else epoch, close)
        with self._lock:
            self._streams.add(handle)
        return handle

    def _take_streams(self, token=None):
        with self._lock:
            hit = [h for h in self._streams if token is None or h.token == token]
            for h in hit:
                self._streams.discard(h)
            return hit

    @staticmethod
    def _close_all(handles):
        for h in handles:
            h.cancel()

    def close_streams(self):
        """Cut every open stream (daemon shutdown)."""
        self._close_all(self._take_streams())

    # ---- rate limit

    def _prune(self, times, now):
        while times and now - times[0] > WINDOW_SECONDS:
            times.pop(0)

    def _wait(self, mine, now):
        wait = 0.0
        if len(mine) >= MAX_FAILURES:
            wait = max(wait, mine[0] + WINDOW_SECONDS - now)
        if len(self._global) >= MAX_GLOBAL_FAILURES:
            wait = max(wait, self._global[0] + WINDOW_SECONDS - now)
        return int(wait) + 1 if wait > 0 else 0

    def retry_after(self, ip):
        """Seconds until `ip` may try again (0 when it may now)."""
        now = self.clock()
        with self._lock:
            mine = self._failures.setdefault(ip, [])
            self._prune(mine, now)
            self._prune(self._global, now)
            wait = self._wait(mine, now)
            if not mine:
                self._failures.pop(ip, None)
            return wait

    def _reserve(self, ip):
        """Check the limit and, in the same lock hold, book an attempt: (0, stamp) when allowed, (wait seconds, None) when limited.
        The booking stays unless the attempt succeeds (_release), so parallel guesses cannot all slip under the threshold."""
        now = self.clock()
        with self._lock:
            mine = self._failures.setdefault(ip, [])
            self._prune(mine, now)
            self._prune(self._global, now)
            wait = self._wait(mine, now)
            if wait:
                if not mine:
                    self._failures.pop(ip, None)
                return wait, None
            mine.append(now)
            self._global.append(now)
            if len(self._failures) > 5000:
                self._failures = {k: v for k, v in self._failures.items() if v and now - v[-1] <= WINDOW_SECONDS}
            return 0, now

    def _release(self, ip, stamp):
        with self._lock:
            times = self._failures.get(ip)
            if times is not None and stamp in times:
                times.remove(stamp)
                if not times:
                    del self._failures[ip]
            if stamp in self._global:
                self._global.remove(stamp)

    # ---- login

    def login(self, ip, body):
        """(status, answer dict, session token or None). 200 with a new session, 401 for a wrong secret, 429 while limited."""
        wait, stamp = self._reserve(ip)
        if wait:
            return 429, dict(ok=False, error='尝试过于频繁，请稍后再试', retryAfter=wait), None
        passcode = body.get('passcode') if isinstance(body, dict) else None
        pair = body.get('pairToken') if isinstance(body, dict) else None
        token = None
        epoch, code = self._snapshot()
        if self.required and not code.strip():
            token = None   # no readable passcode: nobody signs in, not even with a pairing code
        elif isinstance(pair, str) and pair:
            token = self._issue(epoch, lambda: self._consume_pair_locked(pair))
        elif isinstance(passcode, str) and passcode and code and _same(passcode.strip(), code):
            token = self._issue(epoch, lambda: True)
        if token is None:
            wait = self.retry_after(ip)
            if wait:
                return 429, dict(ok=False, error='尝试过于频繁，请稍后再试', retryAfter=wait), None
            return 401, dict(ok=False, error='口令不正确'), None
        self._release(ip, stamp)
        return 200, dict(ok=True), token

    def _issue(self, epoch, check):
        """Verify and sign a session in one lock hold; refused when the passcode changed since `epoch` was read."""
        with self._lock:
            if self._epoch != epoch or not check():
                return None
            token, dropped = self._new_session_locked()
        self._close_all(dropped)
        return token

    def new_session(self):
        with self._lock:
            token, dropped = self._new_session_locked()
        self._close_all(dropped)
        return token

    def _new_session_locked(self):
        token = secrets.token_urlsafe(32)
        now = self.clock()
        dropped = []
        for key in [k for k, v in self._sessions.items() if v <= now]:
            dropped.extend(self._remove_session_locked(key))
        while len(self._sessions) >= MAX_SESSIONS:
            dropped.extend(self._remove_session_locked(min(self._sessions, key=self._sessions.get)))
        self._sessions[token] = now + SESSION_SECONDS
        return token, dropped

    def _remove_session_locked(self, token):
        self._sessions.pop(token, None)
        return self._take_streams(token) if token else []

    def valid_session(self, token):
        if not isinstance(token, str) or not token:
            return False
        now = self.clock()
        with self._lock:
            found = None
            for key, expiry in self._sessions.items():
                if secrets.compare_digest(key.encode(), token.encode()):
                    found = (key, expiry)
            if not found:
                return False
            if found[1] > now:
                return True
            dropped = self._remove_session_locked(found[0])
        self._close_all(dropped)
        return False

    def revoke(self, token):
        with self._lock:
            dropped = self._remove_session_locked(token)
        self._close_all(dropped)

    # ---- pairing codes

    def mint_pair(self, epoch=None):
        if epoch is not None and self.epoch != epoch:
            return None
        token = 'pt_' + secrets.token_urlsafe(24)
        expires = self.clock() + PAIR_SECONDS
        with self._lock:
            if epoch is not None and self._epoch != epoch:
                return None
            now = self.clock()
            for key in [k for k, v in self._pairs.items() if v <= now]:
                del self._pairs[key]
            self._pairs[token] = expires
        return token, expires

    def _consume_pair_locked(self, token):
        now = self.clock()
        match = None
        for key in self._pairs:
            if secrets.compare_digest(key.encode(), token.encode()):
                match = key
        if match is None:
            return False
        expiry = self._pairs.pop(match)
        return expiry > now

    def consume_pair(self, token):
        """True once for a live code: it is gone as soon as it is looked at, right or wrong time."""
        with self._lock:
            return self._consume_pair_locked(token)

    # ---- request checks

    @staticmethod
    def cookie_value(header):
        for part in (header or '').split(';'):
            name, _, value = part.strip().partition('=')
            if name == COOKIE:
                return value
        return None

    def identify(self, headers):
        """'bearer', 'cookie' or None for a request's headers. Only a manager built with enabled=False (tests) lets everyone in;
        otherwise a missing or unreadable passcode refuses every request."""
        if not self.required:
            return 'bearer'
        if not self.enabled:
            return None
        given = headers.get('Authorization') or ''
        scheme, _, value = given.partition(' ')
        if scheme.lower() == 'bearer' and self.check_bearer(value):
            return 'bearer'
        if self.valid_session(self.cookie_value(headers.get('Cookie'))):
            return 'cookie'
        return None


class Stream:
    """One open event stream. cancel() (a sign-out, a new passcode, daemon shutdown) wakes it; release() takes it off the list."""

    def __init__(self, manager, token, epoch, close):
        self.manager, self.token, self.epoch, self.close_hook = manager, token, epoch, close
        self.cancelled = threading.Event()

    def cancel(self):
        self.cancelled.set()
        hook, self.close_hook = self.close_hook, None
        if hook:
            try:
                hook()
            except Exception:   # noqa: BLE001
                pass

    def bind(self, close):
        """Set what cancel() closes (the upstream connection, known only after it is made); closes it now if already cancelled."""
        self.close_hook = close
        if self.cancelled.is_set():
            self.cancel()

    def alive(self):
        if self.cancelled.is_set() or self.manager.epoch != self.epoch:
            return False
        if self.token is None:
            return True
        with self.manager._lock:
            expiry = self.manager._sessions.get(self.token)
            if expiry is not None and expiry > self.manager.clock():
                return True
        self.manager.revoke(self.token)
        return False

    def release(self):
        with self.manager._lock:
            self.manager._streams.discard(self)


def csrf_ok(method, headers):
    """A cookie-authenticated write must name the app and, when it names an origin, that origin's host must be the one asked."""
    if method.upper() not in MUTATING:
        return True
    if (headers.get(CSRF_HEADER) or '').strip().lower() != CSRF_VALUE:
        return False
    origin = headers.get('Origin')
    if origin is not None:
        from urllib.parse import urlsplit
        try:
            host = (urlsplit(origin).netloc or '').lower()
        except ValueError:
            return False
        if not host or host != (headers.get('Host') or '').strip().lower():
            return False
    return True


def is_https(headers, tls=False, trusted=False):
    """True for a TLS connection, or when a *trusted* reverse proxy says it spoke HTTPS. An untrusted caller cannot claim it."""
    if tls:
        return True
    if not trusted:
        return False
    proto = (headers.get('X-Forwarded-Proto') or '').split(',')[0].strip().lower()
    return proto == 'https'


def client_address(peer, headers, trusted=False):
    """The caller's address for rate limiting: the last X-Forwarded-For entry, and only when the connection comes from a trusted proxy."""
    if trusted and headers.get('X-Forwarded-For'):
        last = headers.get('X-Forwarded-For').split(',')[-1].strip()
        if last:
            return last[:64]
    return peer


def cookie_header(token, secure=False, max_age=SESSION_SECONDS):
    text = f'{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}'
    return text + '; Secure' if secure else text


def clear_cookie_header(secure=False):
    return cookie_header('', secure, 0)
