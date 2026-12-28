"""The list of other computers this daemon can reach, the address allowlist that keeps it from being aimed at anything else, and
the transparent proxy (REST and event streams) to them.

remote_peers.json holds id, name, url and the name of the secret slot (cred) only. A peer's token is kept in the secret store (Credential Manager), never in that file
and never in any answer."""
import http.client
import ipaddress
import json
import os
import queue
import re
import socket
import ssl
import threading
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from .auth import SecretStore, state_dir, state_lock

HOP_HEADER = 'X-Creator-Proxy-Hop'
SELF_ALIASES = ('self', 'local')
ID_RE = re.compile(r'^[a-z0-9][a-z0-9-]{0,31}$')
TAILNET = ipaddress.ip_network('100.64.0.0/10')
PROBE_SECONDS = 3.0
CONNECT_SECONDS = 10.0
RESPONSE_SECONDS = 30.0
STREAM_IDLE_SECONDS = 120.0
FORWARD_REQUEST_HEADERS = ('Content-Type', 'Accept', 'Range', 'If-None-Match', 'If-Range', 'Last-Event-ID', 'X-Creator-Expected-Mode')
FORWARD_RESPONSE_HEADERS = ('Content-Range', 'Accept-Ranges', 'Cache-Control', 'ETag', 'Last-Modified')   # never Content-Type, CSP or Content-Disposition: see forward_to_peer
BAD_SUFFIXES = ('.internal', '.local', '.localdomain', '.lan', '.home', '.corp', '.intranet')


class PeerError(ValueError):
    code = 'peer_unreachable'


class PeerAuthError(PeerError):
    code = 'peer_auth_failed'


def slug(text, fallback='pc'):
    value = re.sub(r'[^a-z0-9]+', '-', str(text or '').lower()).strip('-')[:32].strip('-')
    return value if ID_RE.match(value) else fallback


def _unmap(ip):
    """An IPv4-mapped IPv6 address (::ffff:a.b.c.d) is judged as the IPv4 address it stands for."""
    mapped = getattr(ip, 'ipv4_mapped', None)
    return mapped if mapped is not None else ip


def _literal_ip(host):
    try:
        return _unmap(ipaddress.ip_address(host.strip('[]').split('%')[0]))
    except ValueError:
        return None


def check_peer_url(url):
    """The normalized origin (scheme://host:port) of a peer address, or a PeerError saying why it is refused.
    Allowed: a Tailnet address (100.64.0.0/10), *.ts.net, localhost / 127.0.0.1 / ::1 over http or https, and any other https
    address that is a public name or public IP. Never: link-local (169.254.x.x), private LAN ranges, metadata names, other schemes,
    user info, odd ports."""
    if not isinstance(url, str) or not url.strip() or len(url) > 300:
        raise PeerError('要写电脑的地址，例如 https://电脑名.xxxx.ts.net:8443。')
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        raise PeerError('地址写得不对（端口要在 1 到 65535 之间）。') from None
    if parts.scheme not in ('http', 'https'):
        raise PeerError('地址只能以 http:// 或 https:// 开头。')
    if parts.username or parts.password:
        raise PeerError('地址里不能带用户名和密码。')
    host = (parts.hostname or '').lower().rstrip('.')
    if not host:
        raise PeerError('地址里没有主机名。')
    if port is None:
        port = 443 if parts.scheme == 'https' else 80
    if port < 1 or port > 65535:
        raise PeerError('端口不对。')
    ip = _literal_ip(host)
    if ip is not None:
        if ip.is_loopback or (ip.version == 4 and ip in TAILNET):
            pass
        elif parts.scheme == 'https' and ip.is_global and not ip.is_multicast:
            pass
        else:
            raise PeerError('这个地址不在允许的范围内（只能是 Tailnet、本机，或写明 https:// 的公网地址）。')
    elif host == 'localhost' or host.endswith('.localhost'):
        pass
    elif host.endswith('.ts.net'):
        pass
    elif parts.scheme == 'https' and '.' in host and not host.endswith(BAD_SUFFIXES) and 'metadata' not in host:
        pass
    else:
        raise PeerError('这个地址不在允许的范围内（只能是 Tailnet、本机，或写明 https:// 的公网地址）。')
    shown = (f'[{ip.compressed}]' if ip.version == 6 else str(ip)) if ip is not None else host
    return f'{parts.scheme}://{shown}:{port}'


def _allowed_resolution(ip, loopback_ok=False):
    if ip.is_loopback:
        return loopback_ok
    return (ip.version == 4 and ip in TAILNET) or (ip.is_global and not ip.is_multicast)


def resolve_peer(origin):
    """The address to connect to, checked at the moment of use (names are looked up again: a name that now points at a LAN, link-local
    or loopback address is refused; only a literal loopback address or localhost may be loopback). A name that cannot be resolved is
    refused too. The connection is then made to exactly this address (see _connect), so a second lookup cannot change the answer."""
    parts = urlsplit(origin)
    host = (parts.hostname or '').lower().rstrip('.')
    literal = _literal_ip(host)
    if literal is not None:
        if not _allowed_resolution(literal, True):
            raise PeerError('这个地址不在允许的范围内。')
        return str(literal)
    named_loopback = host == 'localhost' or host.endswith('.localhost')
    try:
        found = [item[4][0] for item in socket.getaddrinfo(host, parts.port, type=socket.SOCK_STREAM)]
    except (OSError, UnicodeError):
        raise PeerError('解析不了这台电脑的名字，不连。') from None
    chosen = None
    for address in found:
        ip = _literal_ip(address)
        if ip is None or not _allowed_resolution(ip, named_loopback):
            raise PeerError('这个名字现在指向了不允许的地址，不连。')
        chosen = chosen or str(ip)
    if chosen is None:
        raise PeerError('解析不了这台电脑的名字，不连。')
    return chosen


def check_resolution(origin):
    resolve_peer(origin)


class PeerStore:
    """remote_peers.json: id, name, url and `cred` (the name of the secret slot holding that entry's token). Every save of a peer
    gets a new `cred`: the new token is written first, then the file is replaced in one step, then the old slot is deleted, so a
    reader of one file snapshot never pairs the new token with the old address (or the old token with the new one)."""

    def __init__(self, directory=None, secrets_store=None, self_id=''):
        self.directory = Path(directory) if directory else state_dir()
        self.secrets = secrets_store or SecretStore(self.directory)
        self.self_id = self_id
        self._lock = threading.RLock()

    @property
    def file(self):
        return self.directory / 'remote_peers.json'

    def _read(self, strict=False):
        try:
            data = json.loads(self.file.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return []
        except (OSError, ValueError, RecursionError):
            if strict:
                raise PeerError('读不到电脑列表，请稍后再试。') from None
            return []
        items = data.get('peers') if isinstance(data, dict) else data
        if strict and not isinstance(items, list):
            raise PeerError('读不到电脑列表，请稍后再试。')
        out = []
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and isinstance(item.get('id'), str) and ID_RE.fullmatch(item['id']) and isinstance(item.get('url'), str) and item['url']:
                cred = item.get('cred') if isinstance(item.get('cred'), str) and re.fullmatch(r'peer-[a-z0-9-]{1,75}', item['cred']) else f'peer-{item["id"]}'   # older files, or a slot name the store refuses: one per id
                out.append(dict(id=item['id'], name=str(item.get('name') or item['id'])[:60], url=item['url'], cred=cred))
        if strict and (len(out) != len(items) or len({p['id'] for p in out}) != len(out)
                       or any('cred' in item and item['cred'] != p['cred'] for item, p in zip(items, out))):
            raise PeerError('电脑列表不完整，请检查后再试。')
        return out

    def _write(self, peers):
        self.directory.mkdir(parents=True, exist_ok=True)
        temp = self.file.with_name(self.file.name + f'.{os.getpid()}.part')
        temp.write_text(json.dumps(dict(peers=[dict(id=p['id'], name=p['name'], url=p['url'], cred=p['cred']) for p in peers]), ensure_ascii=False, indent=1),
                        encoding='utf-8')
        os.replace(temp, self.file)

    @staticmethod
    def _public(entry):
        return dict(id=entry['id'], name=entry['name'], url=entry['url'])

    def list(self):
        with self._lock:
            return [self._public(p) for p in self._read(strict=True)]

    def get(self, peer_id):
        return next((p for p in self.list() if p['id'] == peer_id), None)

    def snapshot(self, strict=False):
        """[(peer, token)] read from one state of the file: each token belongs to the url next to it."""
        with self._lock:
            return [(self._public(p), self.secrets.get(p['cred']) or '') for p in self._read(strict=strict)]

    def credentials(self, peer_id):
        """(peer, token) of one peer from one state of the file, or (None, '')."""
        with self._lock:
            entry = next((p for p in self._read() if p['id'] == peer_id), None)
            if entry is None:
                return None, ''
            return self._public(entry), self.secrets.get(entry['cred']) or ''

    def token(self, peer_id):
        return self.credentials(peer_id)[1]

    def add(self, name, url, token, peer_id=None):
        if not isinstance(token, str) or not token.strip():
            raise PeerError('要填那台电脑的口令。')
        origin = check_peer_url(url)
        name = str(name or '').strip()[:60]
        if not name and not peer_id:
            raise PeerError('要给这台电脑起个名字。')
        with self._lock, state_lock(self.directory / 'remote-peers.lock'):
            peers = self._read(strict=True)
            # Display names can coincide. Keep the route for an existing address, including legacy pairings.
            pid = peer_id or next((p['id'] for p in peers if p['url'] == origin), None)
            if not pid:
                used = {self.self_id, *(p['id'] for p in peers)}
                pid = uuid.uuid4().hex
                while pid in used:
                    pid = uuid.uuid4().hex
            if not isinstance(pid, str) or not ID_RE.match(pid):
                raise PeerError('电脑编号只能用小写字母、数字和短横线，最长 32 个字符。')
            if pid in SELF_ALIASES or pid == self.self_id:
                raise PeerError('这个编号已经是本机的了，换一个。')
            old = next((p for p in peers if p['id'] == pid), None)
            peers = [p for p in peers if p['id'] != pid]
            cred = f'peer-{pid}-{uuid.uuid4().hex}'
            peers.append(dict(id=pid, name=name or pid, url=origin, cred=cred))
            self.secrets.set(cred, token.strip())      # 1. the new token under a new name
            try:
                self._write(peers)                      # 2. the file switches to it in one step
            except OSError:
                self.secrets.delete(cred)
                raise
            if old is not None:
                self.secrets.delete(old['cred'])        # 3. only now the old token goes
        return dict(id=pid, name=name or pid, url=origin)

    def remove(self, peer_id):
        with self._lock, state_lock(self.directory / 'remote-peers.lock'):
            peers = self._read(strict=True)
            keep = [p for p in peers if p['id'] != peer_id]
            if len(keep) == len(peers):
                return False
            self._write(keep)
            for p in peers:
                if p['id'] == peer_id:
                    self.secrets.delete(p['cred'])
            return True


class _PinnedHTTP(http.client.HTTPConnection):
    """Connects to an address that was already checked; the Host header and everything else keep the original name."""

    def __init__(self, host, port, pin, **kw):
        super().__init__(host, port, **kw)
        self._pin = pin

    def connect(self):
        self.sock = socket.create_connection((self._pin, self.port), self.timeout)
        try:
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass


class _PinnedHTTPS(http.client.HTTPSConnection):
    """Same, and the TLS handshake still uses the original name for SNI and for checking the certificate."""

    def __init__(self, host, port, pin, **kw):
        super().__init__(host, port, **kw)
        self._pin = pin

    def connect(self):
        sock = socket.create_connection((self._pin, self.port), self.timeout)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def _connect(origin, timeout):
    """A connection to the checked address of `origin`. Never follows redirects (http.client does not); PeerError when refused."""
    parts = urlsplit(origin)
    pin = resolve_peer(origin)
    if parts.scheme == 'https':
        return _PinnedHTTPS(parts.hostname, parts.port, pin, timeout=timeout, context=ssl.create_default_context())
    return _PinnedHTTP(parts.hostname, parts.port, pin, timeout=timeout)


def _kill(sock):
    """Wake a thread blocked reading from `sock` (called from another thread). http.client drops conn.sock once the answer is
    announced as `Connection: close`, so the socket itself is what gets kept and shut down."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except (OSError, AttributeError):
        pass


def _pump(handler, resp, conn, stream):
    """Copy a long-lived answer to the phone. A read that waits on the peer cannot be woken on every system, so a helper thread does
    the reading and this one checks the stream every half second: a sign-out, a new passcode or a closed phone connection ends it.
    The helper closes the upstream answer and connection itself when its read returns (closing from here would wait for that read)."""
    chunks = queue.Queue()
    stop = threading.Event()

    def pump():
        try:
            while not stop.is_set():
                chunk = resp.read1(16384)
                chunks.put(chunk)
                if not chunk:
                    return
        except (OSError, ValueError, http.client.HTTPException):
            chunks.put(b'')
        finally:
            for closer in (resp, conn):
                try:
                    closer.close()
                except OSError:
                    pass
    threading.Thread(target=pump, name='peer-stream', daemon=True).start()
    try:
        while stream.alive():
            try:
                chunk = chunks.get(timeout=0.5)
            except queue.Empty:
                continue
            if not chunk or not stream.alive():
                break
            handler.wfile.write(chunk)
            handler.wfile.flush()
    finally:
        stop.set()


def peer_request(origin, token, method, path, body=None, headers=None, timeout=PROBE_SECONDS):
    """One whole request to a peer (not streamed): (status, headers dict, bytes). Raises OSError/PeerError when unreachable."""
    check_peer_url(origin)
    conn = _connect(origin, timeout)
    try:
        sent = {'Authorization': 'Bearer ' + token, HOP_HEADER: '1', 'Accept': 'application/json'}
        sent.update(headers or {})
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode('utf-8')
            sent.setdefault('Content-Type', 'application/json')
        conn.request(method, path, body=data, headers=sent)
        resp = conn.getresponse()
        return resp.status, dict(resp.getheaders()), resp.read(4 * 1024 * 1024)
    finally:
        conn.close()


def peer_json(origin, token, method, path, body=None, timeout=PROBE_SECONDS):
    status, _, raw = peer_request(origin, token, method, path, body, timeout=timeout)
    try:
        value = json.loads(raw.decode('utf-8'))
    except ValueError:
        value = {}
    return status, value if isinstance(value, dict) else {}


def summarize_health(health):
    """(activeJobs, openProjects) from a /v1/health answer."""
    sessions = health.get('sessions') if isinstance(health, dict) else None
    sessions = sessions if isinstance(sessions, list) else []
    active = sum(1 for s in sessions if isinstance(s, dict) and s.get('busy'))
    return active, len(sessions)


def forward_to_peer(handler, origin, token, path, body, policy=None, stream=None):
    """Send the caller's request on to the peer and stream the answer back chunk by chunk (event streams too), flushing each chunk.

    What the peer says is not trusted: its Content-Type and CSP are never passed on blindly. `policy` (from the server) says what this
    route may be: types (allowed content-type prefixes, default JSON), sse (an event stream, with a long timeout from the start),
    force_type (a file: the type the local whitelist gives, with a sandbox CSP). A 401 from the peer is peer_auth_failed (the phone's
    own sign-in stays), a redirect is refused. `stream` (an AuthManager stream handle) lets a sign-out or a new passcode cut this
    upstream connection at once."""
    policy = policy or {}
    sse = bool(policy.get('sse'))
    conn = None
    resp = None
    try:
        conn = _connect(origin, CONNECT_SECONDS)
        conn.connect()
        if conn.sock is not None:
            conn.sock.settimeout(STREAM_IDLE_SECONDS if sse else RESPONSE_SECONDS)   # before the headers are read: a quiet stream must not time out at 10 s
        if stream is not None and conn.sock is not None:
            stream.bind(lambda sock=conn.sock: _kill(sock))
        sent = {'Authorization': 'Bearer ' + token, HOP_HEADER: '1'}
        for name in FORWARD_REQUEST_HEADERS:
            value = handler.headers.get(name)
            if value:
                sent[name] = value
        if body is not None:
            sent['Content-Length'] = str(len(body))
        conn.request(handler.command, path, body=body, headers=sent)
        resp = conn.getresponse()
    except (OSError, PeerError, http.client.HTTPException) as error:
        if conn is not None:
            conn.close()
        if isinstance(error, PeerError):
            raise PeerError('连不上那台电脑：' + str(error)) from None
        raise PeerError('连不上那台电脑：' + type(error).__name__) from None
    handed_off = False
    try:
        if resp.status == 401:
            raise PeerAuthError('该电脑口令已失效，请重新配对。')
        if resp.status in (301, 302, 303, 307, 308):
            raise PeerError('那台电脑想把请求转去别处，不跟随。')
        length = resp.getheader('Content-Length')
        kind = (resp.getheader('Content-Type') or '').split(';')[0].strip().lower()
        has_body = resp.status not in (204, 304) and length != '0'
        body_ok = resp.status in (200, 206)
        force = policy.get('force_type') if body_ok else None
        if has_body and not force:
            if sse and body_ok:
                allowed = ('text/event-stream',)
            elif body_ok:
                allowed = tuple(policy.get('types') or ('application/json',))
            else:
                allowed = ('application/json',)
            if not any(kind.startswith(t) for t in allowed):
                raise PeerError('那台电脑回的内容类型不对，不转发。')
        streaming = kind.startswith('text/event-stream') and not force
        handler.send_response(resp.status)
        if force:
            handler.send_header('Content-Type', force)
            handler.send_header('Content-Security-Policy', "default-src 'none'; sandbox")
            handler.send_header('Content-Disposition', 'inline')
        elif has_body:
            handler.send_header('Content-Type', resp.getheader('Content-Type'))
            if policy.get('sandbox'):
                handler.send_header('Content-Security-Policy', "default-src 'none'; sandbox")
        for name in FORWARD_RESPONSE_HEADERS:
            value = resp.getheader(name)
            if value:
                handler.send_header(name, value)
        handler.send_header('X-Content-Type-Options', 'nosniff')
        handler.send_header('Referrer-Policy', 'no-referrer')
        if streaming:
            handler.send_header('Cache-Control', 'no-cache')
            handler.send_header('X-Accel-Buffering', 'no')
        if length is not None and not streaming:
            handler.send_header('Content-Length', length)
        else:
            handler.send_header('Connection', 'close')
            handler.close_connection = True
        handler.end_headers()
        if handler.command == 'HEAD' or resp.status in (204, 304):
            return resp.status
        if conn.sock is not None:
            conn.sock.settimeout(STREAM_IDLE_SECONDS)
        try:
            if stream is None or not sse:
                while True:
                    chunk = resp.read1(16384)
                    if not chunk:
                        break
                    if stream is not None and not stream.alive():
                        handler.close_connection = True
                        break
                    handler.wfile.write(chunk)
                    handler.wfile.flush()
            else:
                handed_off = True
                _pump(handler, resp, conn, stream)
        except (OSError, ValueError, http.client.HTTPException):
            handler.close_connection = True   # the phone left or the peer went away: close both ends
        return resp.status
    finally:
        if not handed_off:
            try:
                resp.close()
            except OSError:
                pass
            conn.close()


def add_peer(store, name, url, token, wanted_id=None, probe=True):
    """Check the address, ask the peer who it is (and whether it accepts the token), then save it. Returns the saved {id, name, url}.
    Raises PeerError (words for the user); `.status` is the HTTP status a server should answer with."""
    def refuse(text, status=400):
        error = PeerError(text)
        error.status = status
        return error
    if not isinstance(token, str) or not token.strip():
        raise refuse('要填那台电脑的口令。')
    try:
        origin = check_peer_url(url)
        check_resolution(origin)
    except PeerError as error:
        error.status = 400
        raise
    remote_id = remote_name = ''
    if probe:
        try:
            status, _ = peer_json(origin, token.strip(), 'GET', '/api/nodes/self/v1/health')
        except (OSError, PeerError, http.client.HTTPException):
            raise refuse('连不上那台电脑，请检查地址和那边的远控服务。', 502) from None
        if status == 401:
            raise refuse('那台电脑不认这个口令。')
        if status != 200:
            raise refuse(f'那台电脑回了 {status}，不像是远控服务。', 502)
        try:
            _, info = peer_json(origin, token.strip(), 'GET', '/api/health')
            remote_id, remote_name = str(info.get('nodeId') or ''), str(info.get('nodeName') or '')
        except (OSError, PeerError, http.client.HTTPException):
            pass
    name = str(name or '').strip() or remote_name
    try:
        with store._lock:
            previous = store.get(wanted_id) if wanted_id else None
            if previous and previous['url'] != origin:
                raise PeerError('这个简称已经给另一台电脑用了，请换一个。')
            return store.add(name or wanted_id or remote_id or 'pc', origin, token, wanted_id)
    except PeerError as error:
        error.status = 400
        raise
