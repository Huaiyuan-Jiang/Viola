"""The remote daemon: one loopback HTTP server that wraps the headless engine for a phone (or another computer), behind a login.

It listens on 127.0.0.1 only. The ways in from outside are Tailscale Serve on :8443 and, with a passcode, a Cloudflare Tunnel; both
land here as local connections. Routes: /api/auth/*, /api/nodes, and
/api/nodes/<node>/(v1|api)/... where <node> is this machine (answered here, the headless route table is reused) or a paired
computer (forwarded, event streams included, with that computer's token)."""
import hmac
import json
import mimetypes
import secrets
import os
import queue
import re
import socket
import stat
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from core.for_model.kit import side
from headless.common import USER_DIR_NAME, VERSION, effective_user_dir, linked, process_started
from headless.engine import HeadlessEngine
from headless.server import ROUTES, HttpError, api_call, error_info, heard, state_file_owner, write_state_file

from . import auth as authmod
from . import handoff
from . import peers as peermod
from .progress import film_progress
from .tunnels import TunnelError, Tunnels

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = Path(__file__).resolve().parent / 'web'
DEFAULT_PORT = 18443
MAX_BODY = 2 * 1024 * 1024
REQUEST_TIMEOUT = 30.0
PING_SECONDS = 15
STATIC = {'/': 'index.html', '/index.html': 'index.html', '/manifest.webmanifest': 'manifest.webmanifest', '/sw.js': 'sw.js',
          '/app.css': 'app.css', '/app.js': 'app.js'}
STATIC_TYPES = {'.html': 'text/html; charset=utf-8', '.webmanifest': 'application/manifest+json; charset=utf-8', '.js': 'text/javascript; charset=utf-8',
                '.css': 'text/css; charset=utf-8', '.png': 'image/png', '.webp': 'image/webp', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
                '.svg': 'image/svg+xml', '.ico': 'image/x-icon', '.json': 'application/json; charset=utf-8'}
RAW_TYPES = {'.webp': 'image/webp', '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.bmp': 'image/bmp',
             '.mp4': 'video/mp4', '.m4v': 'video/mp4', '.mov': 'video/quicktime', '.webm': 'video/webm', '.mkv': 'video/x-matroska',
             '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.m4a': 'audio/mp4', '.aac': 'audio/aac', '.flac': 'audio/flac', '.ogg': 'audio/ogg',
             '.pdf': 'application/pdf', '.json': 'application/json', '.txt': 'text/plain; charset=utf-8', '.md': 'text/plain; charset=utf-8',
             '.csv': 'text/plain; charset=utf-8', '.srt': 'text/plain; charset=utf-8', '.log': 'text/plain; charset=utf-8'}
ACTIVE_TYPES = ('.html', '.htm', '.xhtml', '.svg', '.xml', '.js', '.mjs', '.css')   # never served as themselves from this origin
AVATAR_FILE = re.compile(r'^[a-zA-Z0-9_-]+\.(webp|png|jpg)$')
RANGE = re.compile(r'^bytes=(\d*)-(\d*)$')
NODE_PATH = re.compile(r'^/api/nodes/([^/]+)/(v1|api)(/.*)?$')
MUTATING = authmod.MUTATING
CAME_THROUGH = ('x-forwarded-', 'x-real-ip', 'forwarded', 'via', 'cf-', 'cdn-loop', 'tailscale-', peermod.HOP_HEADER.lower())   # what a tunnel or another computer adds
# 从外面进来的（手机网页、安卓壳里的同一个网页、联机的另一台电脑）只叫得到这几条，别的一律 403。加手机功能时要来这里加，
# 加之前想一遍：丢了的手机也叫得到它。考题 tests/test_phone_door.py 拿网页里写的接口和这张名单对，漏了、多了都会红。
FROM_OUTSIDE = frozenset((
    '/v1/health', '/v1/bases', '/v1/events', '/v1/projects', '/v1/projects/open', '/v1/projects/init', '/v1/projects/state', '/v1/projects/timeline',
    '/v1/projects/talk', '/v1/projects/ask', '/v1/projects/tell', '/v1/projects/answer', '/v1/projects/cancel', '/v1/projects/waive', '/v1/projects/files',
    '/v1/projects/find', '/v1/projects/mobile/timeline', '/v1/projects/mobile/previs', '/v1/checks/approve', '/v1/seats/add', '/v1/seats/set',
    '/v1/seats/remove', '/api/projects/recent', '/api/progress', '/api/widget-key', '/api/files/raw', '/api/files/unmade', '/api/tunnels/status',
    '/api/tunnels/tailscale', '/api/tunnels/cloudflare'))   # 和 /api/avatars/ 下面的头像
NOT_OPEN = '这个文件夹不是已打开或最近的项目。'
NEW_HERE = '手机上新建项目，只能放在电脑上小薇的项目文件夹里。请把新项目建在这里面：'   # 后面接那个文件夹
NONE_YET = '手机上新建项目，只能放在电脑上小薇的项目文件夹里。这个文件夹还没有，先在电脑上用小薇建一个项目就有了，再到手机上新建。'
PHONE_READS = ('.creator', '手机只读')   # the one hidden folder the phone page reads (headless/mobile.py)
KEYS = '插件密钥'
REPARSE = 0x400


class Unsatisfiable(Exception):
    pass


def parse_range(header, size):
    """(start, end) for one byte range, None when the header is absent or not a single range (the whole file is sent), or
    Unsatisfiable."""
    if not header:
        return None
    match = RANGE.match(header.strip())
    if not match or match.groups() == ('', ''):
        return None
    if size == 0:
        return None   # an empty file: the whole (empty) file with 200, not 416 (the phone asks every text file for bytes=0-262143)
    first, last = match.groups()
    if first == '':
        count = int(last)
        if count == 0 or size == 0:
            raise Unsatisfiable
        return max(0, size - count), size - 1
    start = int(first)
    end = min(int(last), size - 1) if last else size - 1
    if start >= size or start > end:
        raise Unsatisfiable
    return start, end


def _norm(path):
    return os.path.normcase(os.path.abspath(path))


def _below(path, top):
    return _norm(path).startswith(_norm(top).rstrip('\\/') + os.sep)


def is_linked(path):
    try:
        st = os.lstat(path)
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & REPARSE) or linked(path)


def manifest_reads(pack):
    """Whether an avatar pack's manifest.json is a readable JSON object with characters (no link on the way)."""
    try:
        if is_linked(pack) or is_linked(pack / 'manifest.json'):
            return False
        m = json.loads((pack / 'manifest.json').read_text(encoding='utf-8'))
        return isinstance(m, dict) and isinstance(m.get('characters'), dict) and bool(m['characters'])
    except (OSError, ValueError):
        return False


def leader_is_viola(pack):
    """Whether an avatar pack gives the leader (assign viola / Viola) the character named 小薇. Unreadable counts as no: the
    built-in pack answers instead (the desktop falls back to it as well when a pack cannot be read)."""
    try:
        m = json.loads((pack / 'manifest.json').read_text(encoding='utf-8'))
        assign, chars = m.get('assign') or {}, m.get('characters') or {}
        ch = chars.get(assign.get('viola') or assign.get('Viola'))
        return isinstance(ch, dict) and ch.get('name') == '小薇'
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def fenced_file(folder, rel, allowed):
    """(path, size) of a regular file inside an allowed project folder: no `..`, no absolute or drive part, no stream suffix, no
    link or junction on the way down, and the real path still inside. HttpError otherwise."""
    if not isinstance(folder, str) or not folder or '\0' in folder or not os.path.isabs(folder):
        raise HttpError(400, 'folder 要是完整的文件夹路径。', 'refused')
    base = os.path.abspath(folder)
    if not os.path.isdir(base):
        raise HttpError(404, '没有这个文件夹。', 'not_found')
    if _norm(base) not in allowed:
        raise HttpError(403, NOT_OPEN, 'forbidden')
    if not isinstance(rel, str) or not rel or '\0' in rel or len(rel) > 1000:
        raise HttpError(400, 'rel 要写文件在项目里的相对路径。', 'refused')
    text = rel.replace('\\', '/')
    if text.startswith('/') or re.match(r'^[A-Za-z]:', text):
        raise HttpError(403, '路径越出了项目文件夹。', 'fence')
    here = base
    for part in [p for p in text.split('/') if p not in ('', '.')]:
        if part == '..' or ':' in part or part.endswith(('.', ' ')):
            raise HttpError(403, '路径越出了项目文件夹。', 'fence')
        here = os.path.join(here, part)
        if not os.path.lexists(here):
            raise HttpError(404, '没有这个文件。', 'not_found')
        if is_linked(here):
            raise HttpError(403, '路径经过链接或目录联接，不读。', 'fence')
    if _norm(here) == _norm(base):
        raise HttpError(404, '这不是一个文件。', 'not_found')
    real_base, real_file = os.path.realpath(base), os.path.realpath(here)
    if os.path.commonpath([os.path.normcase(real_base), os.path.normcase(real_file)]) != os.path.normcase(real_base):
        raise HttpError(403, '路径越出了项目文件夹。', 'fence')
    st = os.lstat(here)
    if not stat.S_ISREG(st.st_mode):
        raise HttpError(404, '这不是一个文件。', 'not_found')
    return here, st.st_size


def _inside(root, target):
    """True when the real path of `target` is `root` itself or below it."""
    try:
        base, real = os.path.normcase(os.path.realpath(root)), os.path.normcase(os.path.realpath(target))
        return os.path.commonpath([base, real]) == base
    except ValueError:
        return False


def shown_outside(folder, rel, listed=False):
    """Whether something in a project may be seen from outside this computer: nothing hidden and no plugin keys, by the name asked for and
    by what is really there (a short name, a link), save the phone's own .creator/手机只读. listed: a name in a list of files, where only
    the folder it is in has to be inside."""
    def plain(parts):
        rest = parts[2:] if tuple(parts[:2]) == PHONE_READS else parts
        return not any(p.startswith('.') or p.rstrip('. ') == KEYS for p in rest)
    asked = [p for p in rel.replace('\\', '/').split('/') if p not in ('', '.')]
    if '\0' in rel or ':' in rel or not plain(asked):
        return False
    try:
        there = os.path.relpath(os.path.realpath(os.path.join(folder, *(asked[:-1] if listed else asked))), os.path.realpath(folder))
    except (OSError, ValueError):
        return False
    return there == '.' or plain(there.split(os.sep))


def proxy_policy(kind, rest, query):
    """What a route answered by another computer may look like. That computer's Content-Type and CSP are not taken at its word."""
    rest = (rest or '').split('?')[0]
    if kind == 'v1':
        return dict(sse=True) if rest == '/events' else dict(types=('application/json',))
    if rest == '/files/raw':
        return dict(force_type=content_type(str(query.get('rel') or '')))   # the same whitelist as a local file; html, svg, js, xml become text/plain
    if rest == '/avatars/manifest.json':
        return dict(types=('application/json',), sandbox=True)
    if rest.startswith('/avatars/'):
        return dict(types=('image/webp', 'image/png', 'image/jpeg'), sandbox=True)
    return dict(types=('application/json',))


def content_type(path, table=RAW_TYPES):
    ext = os.path.splitext(path)[1].lower()
    if ext in ACTIVE_TYPES:
        return 'text/plain; charset=utf-8'
    return table.get(ext) or mimetypes.guess_type(path)[0] or 'application/octet-stream'


def slug_host():
    name = socket.gethostname() or 'pc'
    return name


def renamed(directory, name):
    """The name the user gave this computer in the settings: kept with its id in remote_node.json, read by the service as it answers."""
    name = str(name or '').strip()
    if not 0 < len(name) <= 60:
        raise ValueError('名字要写 1 到 60 个字。')
    nid = node_identity(directory)[0]
    Path(directory).mkdir(parents=True, exist_ok=True)
    (Path(directory) / 'remote_node.json').write_text(json.dumps(dict(nodeId=nid, nodeName=name), ensure_ascii=False), encoding='utf-8')
    return nid, name


def node_identity(directory, node_id=None, node_name=None):
    """(id, name): given, else saved in remote_node.json, else made from this computer's name and saved."""
    file = Path(directory) / 'remote_node.json'
    saved = {}
    try:
        saved = json.loads(file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        pass
    host = slug_host()
    nid = node_id or saved.get('nodeId') or peermod.slug(host, 'pc')
    name = node_name or saved.get('nodeName') or host
    if not peermod.ID_RE.match(str(nid)):
        nid = peermod.slug(nid, 'pc')
    if (node_id or node_name) and (saved.get('nodeId'), saved.get('nodeName')) != (nid, name):
        try:
            Path(directory).mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps(dict(nodeId=nid, nodeName=name), ensure_ascii=False), encoding='utf-8')
        except OSError:
            pass
    return nid, str(name)[:60]


class RemoteDaemon:
    def __init__(self, engine=None, host='127.0.0.1', port=DEFAULT_PORT, real=None, directory=None, secrets_store=None, node_id=None,
                 node_name=None, user_dir=None, runner=None, spawn=None, web_dir=None, avatars_dir=None, auth_enabled=True,
                 write_state=True, tailscale_exe=None, cloudflared_exe=None, trust_proxy=None, window=False):
        if host not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('远控服务只监听本机（127.0.0.1）；对外请用 Tailscale Serve 或带口令的 Cloudflare 通道。')
        self.directory = Path(directory) if directory else authmod.state_dir()
        self.secrets = secrets_store or authmod.SecretStore(self.directory)
        self.auth = authmod.AuthManager(self.secrets, enabled=auth_enabled)   # authentication is on unless a test says otherwise
        self._probe_key = secrets.token_bytes(32)
        self._progress_lock, self._progress_cache = threading.Lock(), None   # progress(): one answer for a few seconds
        given = os.environ.get('CREATOR_REMOTE_TRUST_PROXY') if trust_proxy is None else ('1' if trust_proxy else '0')
        self._trust = None if given not in ('0', '1') else given == '1'   # None: believe proxy headers only while a tunnel started here is up
        self.node_id, self.started_as = node_identity(self.directory, node_id, node_name)
        self.peers = peermod.PeerStore(self.directory, self.secrets, self.node_id)
        self.web_dir = Path(web_dir) if web_dir else WEB_DIR
        self.avatars_dir = Path(avatars_dir) if avatars_dir else None
        self.write_state = write_state
        self.state_file = self.directory / 'remote_state.json'
        self.stopping = threading.Event()
        # the window that started this daemon, if any (handoff.py); its token leaves os.environ before the engine starts any program
        self.window = handoff.WindowRelay.from_env(os.environ) if window is False else window
        self.engine = engine or HeadlessEngine(real=real, user_dir=user_dir, users=True)   # who comes in here has the user's passcode
        self.engine.came_from = 'phone'   # 匿名用量统计：手机上真的做了事才记，只是开着不记
        self._own_engine = engine is None
        self._watches = handoff.Watches(self.engine)
        self._bases = (0.0, 0)
        self._state_ident = None
        family = socket.AF_INET6 if host == '::1' else socket.AF_INET

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            allow_reuse_address = sys.platform == 'darwin'   # 苹果上关掉再开，端口要等一分钟才让用；Windows 上开着它会和别人抢同一个端口
            address_family = family
            request_queue_size = 64

            def handle_error(self, request, client_address):
                pass
        self.httpd = Server(('::1' if host == '::1' else '127.0.0.1', int(port)), self._handler())
        self.port = self.httpd.server_address[1]
        self.tunnels = Tunnels(self.port, lambda: self.auth.enabled, runner, spawn, self.secrets, tailscale_exe, cloudflared_exe)
        self._thread = None
        self._watcher = None
        self._closed = threading.Event()
        self._lock = threading.Lock()

    def trust_proxy(self):
        """Whether X-Forwarded-For / X-Forwarded-Proto from a loopback caller are believed: set by CREATOR_REMOTE_TRUST_PROXY=1|0, otherwise
        only while a Tailscale Serve or Cloudflare tunnel that this daemon started is up (then every loopback caller is that proxy)."""
        return self._trust if self._trust is not None else self.tunnels.proxied()

    def _watch(self):
        """Notices a passcode changed or lost behind our back: cuts the streams of the old one and closes the public tunnel."""
        while not self.stopping.wait(2.0):
            try:
                self.auth.passcode()
                self.tunnels.guard()
            except Exception:   # noqa: BLE001
                pass

    def _start_watch(self):
        if self._watcher is None:
            self._watcher = threading.Thread(target=self._watch, name='remote-watch', daemon=True)
            self._watcher.start()

    # ---- life

    @property
    def node_name(self):
        """As saved now: the user may rename this computer in the settings while the service runs; else as it started."""
        try:
            saved = json.loads((Path(self.directory) / 'remote_node.json').read_text(encoding='utf-8')).get('nodeName')
        except (OSError, ValueError, AttributeError):
            saved = None
        return saved.strip()[:60] if isinstance(saved, str) and saved.strip() else self.started_as

    def info(self):
        return dict(pid=os.getpid(), pid_started=process_started(os.getpid()), port=self.port, nodeId=self.node_id, nodeName=self.node_name,
                    host='127.0.0.1', startedAt=time.time(), mode='real' if self.engine.real else 'fake', version=VERSION)

    def _write_state(self):
        if not self.write_state:
            return
        pid, alive = state_file_owner(self.state_file)
        if alive and pid != os.getpid():
            raise ValueError(f'远控服务已经在运行（进程 {pid}）。')
        self._state_ident = write_state_file(self.state_file, self.info())

    def _remove_state(self):
        if not self.write_state or self._state_ident is None:
            return
        try:
            data = json.loads(self.state_file.read_text(encoding='utf-8'))
            if data.get('pid') == os.getpid() and data.get('port') == self.port:
                self.state_file.unlink()
        except (OSError, ValueError):
            pass

    def start(self):
        self._write_state()
        self._start_watch()
        self._thread = threading.Thread(target=self._serve, name='remote-http', daemon=True)
        self._thread.start()
        return self

    def serve_forever(self):
        self._write_state()
        self._start_watch()
        try:
            self._serve()
        except KeyboardInterrupt:
            self.shutdown()

    def _serve(self):
        try:
            self.httpd.serve_forever(poll_interval=0.2)
        finally:
            self._cleanup()

    def watch(self, folder):
        """Follow a project this daemon may not have open (handoff.Watches); the caller releases it."""
        return self._watches.hold(folder)

    def shutdown(self):
        self.stopping.set()
        self._watches.stop()
        self.auth.close_streams()
        if self._thread is not None or not self._closed.is_set():
            try:
                self.httpd.shutdown()
            except Exception:   # noqa: BLE001 - not serving yet
                pass
        if self._thread and self._thread is not threading.current_thread():
            self._thread.join(15)
        self._cleanup()

    def shutdown_async(self):
        threading.Thread(target=self.shutdown, name='remote-shutdown', daemon=True).start()

    def _cleanup(self):
        with self._lock:
            if self._closed.is_set():
                return
            self.stopping.set()
            self.auth.close_streams()
            try:
                self.httpd.server_close()
            except OSError:
                pass
            try:
                self.tunnels.close()
            finally:
                try:
                    if self._own_engine:
                        self.engine.shutdown(True)
                finally:
                    self._remove_state()
                    self._closed.set()

    # ---- data the routes answer with

    def recent_folders(self):
        """Folders from the desktop's local.json / recent.json plus the sessions open in the engine, newest first, without repeats."""
        out, seen = [], set()

        def add(item):
            folder = item.get('folder') if isinstance(item, dict) else item
            if isinstance(folder, str) and folder and os.path.isabs(folder) and _norm(folder) not in seen:
                seen.add(_norm(folder))
                out.append(dict(folder=os.path.abspath(folder), name=str(item.get('name') or '') if isinstance(item, dict) else ''))
        for session in self.engine.list_sessions():
            add(session.get('folder'))
        try:
            local = json.loads((self.directory / 'local.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            local = {}
        for key in ('recentFolders', 'recents', 'recent', 'recentProjects'):
            for item in local.get(key) or [] if isinstance(local, dict) else []:
                add(item)
        try:
            listed = json.loads((self.directory / 'recent.json').read_text(encoding='utf-8'))
            for item in listed if isinstance(listed, list) else [listed]:
                add(item)
        except (OSError, ValueError):
            pass
        return out

    def allowed_folders(self):
        """Project roots a phone may read files from: listed as open or recent, and themselves not a link, junction or reparse point."""
        return {_norm(item['folder']) for item in self.recent_folders() if not is_linked(item['folder'])}

    # ---- the door: what a phone, a web page or another computer may name on this one

    def door(self, path, params):
        """(params, the folder's key) for a request from outside this computer, or HttpError. Every folder in it has to be a project this
        computer has open or lists as recent, and is passed on as this computer writes it, not as it was asked for. All requests come
        through here (Handler._here), so a route added later is behind it as long as it calls its folder `folder` or `folders`."""
        if path not in FROM_OUTSIDE and not path.startswith('/api/avatars/') and (path.startswith('/api/') or any(p == path for _, p in ROUTES)):
            raise HttpError(403, '没有权限。', 'forbidden')   # one there is none of goes on to its 404: the page tells an older computer by it
        params, key = dict(params), None
        if params.get('team_file') is not None:   # a file anywhere on this computer
            raise HttpError(403, '路径越出了项目文件夹。', 'fence')
        if params.get('folders') is not None:
            if not isinstance(params['folders'], list):
                raise HttpError(400, 'folder 要是完整的文件夹路径。', 'refused')
            params['folders'] = [self.known_project(f) for f in params['folders']]
        if params.get('folder') not in (None, ''):
            params['folder'] = self.known_project(params['folder'], new=path == '/v1/projects/init')
            key = _norm(params['folder'])
            rel = params.get('rel')
            if isinstance(rel, str) and not shown_outside(params['folder'], rel):
                raise HttpError(403, '路径越出了项目文件夹。', 'fence')
        return params, key

    def known_project(self, given, new=False):
        """The folder of a project a request from outside may touch, or HttpError. Taken: a 小薇 project (.creator/project.json) that is open
        or recent here, or sits in the folder new projects go into (where the ones made from the phone are). new: also a folder in there
        that is not a project yet. Never a whole drive or share, nor 小薇's own data. An address on the network that is not one of
        these is refused before anything is sent to it."""
        if not isinstance(given, str) or '\0' in given or len(given) > 1000 or not os.path.isabs(given):
            raise HttpError(400, 'folder 要是完整的文件夹路径。', 'refused')
        where = self.new_projects_in() if new else ''
        no = HttpError(403, (NEW_HERE + where if where else NONE_YET) if new else NOT_OPEN, 'forbidden')
        asked = os.path.abspath(given)
        listed = {_norm(item['folder']): item['folder'] for item in self.recent_folders()}
        roots = self.project_roots()
        named = _norm(asked) in listed or any(_below(asked, r) for r in roots)
        if os.name == 'nt' and (':' in os.path.splitdrive(asked)[1] or asked.startswith('\\\\') and not named):
            raise no
        try:
            real = os.path.realpath(asked, strict=True)
        except (OSError, ValueError):
            raise HttpError(404, '没有这个文件夹。', 'not_found') if named else no from None
        folder = listed.get(_norm(asked)) or listed.get(_norm(real))
        root = None if folder and not new else next((r for r in map(os.path.realpath, roots) if _below(real, r) and shown_outside(r, os.path.relpath(real, r))), None)
        if folder is None and root:
            folder = real
        if folder is None or is_linked(asked) or is_linked(folder) or not os.path.isdir(real) or os.path.dirname(real) == real:
            raise no
        own = [self.engine.user_dir, self.directory] + [os.path.join(os.environ[k], USER_DIR_NAME) for k in ('APPDATA', 'LOCALAPPDATA') if os.environ.get(k)]
        if any(_inside(d, real) or _inside(real, d) for d in own):
            raise no
        meta = os.path.join(real, '.creator')
        if os.path.isfile(os.path.join(meta, 'project.json')) and not is_linked(meta) and not is_linked(os.path.join(meta, 'project.json')):
            return folder
        if not new or not root:
            raise no
        from headless.mcp import _too_broad
        if _too_broad(Path(root)) and any(n != '.creator' for n in os.listdir(real)):   # new projects go straight onto a drive or the desktop: only an empty folder there
            raise HttpError(403, NOT_OPEN, 'forbidden')
        return folder

    def project_roots(self):
        """Where new projects go on this computer (shell/main.cjs projectsDir): the folder set in the settings, else the one of its own under
        文档 or the user's folder (shell/projects.cjs defaultRoot chooses between the two; either is only ever ours)."""
        try:
            given = json.loads((self.directory / 'shell-settings.json').read_text(encoding='utf-8')).get('projectsDir')
        except (OSError, ValueError, AttributeError):
            given = None
        given = given if isinstance(given, str) and os.path.isabs(given) else os.environ.get('CREATOR_PROJECTS_DIR')
        if given:
            return [os.path.abspath(given)]
        parents = [Path.home(), Path.home() / 'Documents']
        if os.name == 'nt':
            import winreg
            try:   # 文档 moved to another place
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders') as k:
                    parents.append(Path(os.path.expandvars(winreg.QueryValueEx(k, 'Personal')[0])))
            except (OSError, TypeError):
                pass
        return [str(p / n) for p in parents if p.is_absolute() for n in ('小薇项目', '创作者项目')]

    def new_projects_in(self):
        """The one of them that is there, to tell the phone; '' when none has been made yet."""
        return next((r for r in self.project_roots() if os.path.isdir(r)), '')

    def progress(self, limit=3):
        """How far the latest work has got in the most recent projects (remote/progress.py), busiest first: the phone's first screen
        and the widget read this. Only real progress: a project that cannot be read is left out, not guessed. Cached for a few seconds,
        since it reads each project's whole chat history."""
        now = time.time()
        with self._progress_lock:
            hit = self._progress_cache
            if hit and now - hit[0] < 8:
                return hit[1]
        out = []
        for item in self.recent_folders()[:limit + 2]:
            folder = item['folder']
            try:
                state = self.engine.state(folder)
                if not state:
                    continue
                events = (self.engine.timeline(folder) or {}).get('events') or []
            except Exception:   # noqa: BLE001 - a broken or missing project must not hide the rest
                continue
            got = film_progress(state, events)
            got.update(folder=folder, name=str((state.get('project') or {}).get('name') or item['name'] or os.path.basename(folder.rstrip('\\/')) or folder))
            out.append(got)
        rank = {'working': 0, 'waiting': 1, 'done': 2, 'idle': 3}
        out.sort(key=lambda p: (rank.get(p['phase'], 4), -(p['last'] or 0)))
        result = dict(ok=True, projects=out[:limit], at=now, node=self.node_id, nodeName=self.node_name)
        with self._progress_lock:
            self._progress_cache = (now, result)
        return result

    def projects_recent(self):
        items = self.recent_folders()[:40]
        open_now = {_norm(s['folder']): s for s in self.engine.list_sessions() if isinstance(s.get('folder'), str)}
        summary = {}
        try:
            got = api_call(self.engine, 'POST', '/v1/projects/recents', dict(folders=[i['folder'] for i in items]))
            for p in got.get('projects') or []:
                summary[_norm(p.get('folder', ''))] = p
        except Exception:   # noqa: BLE001 - a broken project must not hide the rest
            pass
        projects = []
        for item in items:
            key = _norm(item['folder'])
            known = summary.get(key, {})
            session = open_now.get(key)
            try:
                updated = float(session.get('last_active_t')) if session else os.stat(item['folder']).st_mtime
            except (OSError, TypeError, ValueError):
                updated = 0.0
            seats = 0
            if session:
                try:
                    seats = len((self.engine.state(item['folder']) or {}).get('seats') or [])
                except Exception:   # noqa: BLE001
                    seats = 0
            projects.append(dict(folder=item['folder'], name=str(known.get('name') or item['name'] or os.path.basename(item['folder'].rstrip('\\/')) or item['folder']),
                                 open=session is not None, running=int(known.get('active_seats') or 0), waiting=int(known.get('pending_questions') or 0),
                                 seats=seats, updated=updated))
        return dict(ok=True, projects=projects, newProjectsIn=self.new_projects_in())

    def self_node(self):
        sessions = self.engine.list_sessions()
        return dict(id=self.node_id, name=self.node_name, self=True, url='', online=True,
                    activeJobs=sum(1 for s in sessions if s.get('busy')), openProjects=len(sessions), basesReady=self.bases_ready(), error='')

    def bases_ready(self):
        stamp, value = self._bases
        if time.monotonic() - stamp < 30 and stamp:
            return value
        try:
            got = self.engine.bases(False)
            value = count_ready(got)
        except Exception:   # noqa: BLE001
            value = 0
        self._bases = (time.monotonic(), value)
        return value

    def peer_node(self, peer, token=None):
        out = dict(id=peer['id'], name=peer['name'], self=False, url=peer['url'], online=False, activeJobs=0, openProjects=0, basesReady=0, error='')
        if token is None:
            token = self.peers.token(peer['id'])
        try:
            status, health = peermod.peer_json(peer['url'], token, 'GET', '/api/nodes/self/v1/health')
            if status == 401:
                out['error'] = '那台电脑不认这个口令。'
            elif status != 200:
                out['error'] = f'那台电脑回了 {status}。'
            else:
                out['online'] = True
                out['activeJobs'], out['openProjects'] = peermod.summarize_health(health)
                try:
                    code, bases = peermod.peer_json(peer['url'], token, 'GET', '/api/nodes/self/v1/bases?fresh=0')
                    out['basesReady'] = count_ready(bases) if code == 200 else 0
                except (OSError, peermod.PeerError):
                    pass
        except (OSError, peermod.PeerError) as error:
            out['error'] = str(error) if isinstance(error, peermod.PeerError) else '连不上那台电脑。'
        except Exception:   # noqa: BLE001
            out['error'] = '连不上那台电脑。'
        return out

    def nodes(self):
        try:
            shots = self.peers.snapshot(strict=True)   # keep the last list on the phone during a read error
        except peermod.PeerError as error:
            raise HttpError(503, str(error), 'peers_unreadable') from None
        peers = [p for p, _ in shots]
        results = [None] * len(peers)

        def work(i, p, token):
            results[i] = self.peer_node(p, token)
        threads = [threading.Thread(target=work, args=(i, p, t), daemon=True) for i, (p, t) in enumerate(shots)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(8)
        done = [r or dict(id=p['id'], name=p['name'], self=False, url=p['url'], online=False, activeJobs=0, openProjects=0, basesReady=0, error='超时了。')
                for r, p in zip(results, peers)]
        return dict(ok=True, self=self.node_id, nodes=[self.self_node(), *done])

    def tunnels_status(self):
        """What a signed-in phone sees about the two ways in. Where cloudflared sits on this computer (a path with the user's name in
        it) is not part of it: only the desktop's own command line reports that."""
        cloudflare = dict(self.tunnels.cloudflare.status())
        cloudflare.pop('path', None)
        return dict(ok=True, daemon=dict(running=True, port=self.port, nodeId=self.node_id, nodeName=self.node_name, authEnabled=self.auth.enabled),
                    tailscale=self.tunnels.tailscale.status(self.port), cloudflare=cloudflare)

    def avatar_root(self):
        candidates = []
        if self.avatars_dir:
            candidates.append(self.avatars_dir)
        if os.environ.get('CREATOR_REMOTE_AVATARS'):
            candidates.append(Path(os.environ['CREATOR_REMOTE_AVATARS']))
        # The pack the desktop actually uses: shell/main.cjs writes it to avatar-pack-used.json each time it opens, after reading and
        # checking the pack (a picked pack it could not read is already swapped for the built-in 小薇 there). The phone follows that.
        used = self.directory / 'avatar-pack-used.json'
        try:
            rec = json.loads(used.read_text(encoding='utf-8')) if not is_linked(used) else None
        except (OSError, ValueError):
            rec = None
        if isinstance(rec, dict):
            # A record from an earlier run can outlive the pack (manifest broken since): then the built-in one, as the desktop's next open.
            if rec.get('ok') and isinstance(rec.get('where'), str) and rec['where'] and manifest_reads(Path(rec['where'])):
                candidates.append(Path(rec['where']))
        else:
            # The desktop has not opened since this version: settings' pack, chosen as shell/pack.cjs effectivePack does (picked in
            # settings, or its leader is 小薇), and only when its manifest reads at all; otherwise the built-in one.
            try:
                local = json.loads((self.directory / 'local.json').read_text(encoding='utf-8'))
                where = local.get('avatarPack') if isinstance(local, dict) else None
                if isinstance(where, str) and where and manifest_reads(Path(where)) and (local.get('avatarPackPicked') == where or leader_is_viola(Path(where))):
                    candidates.append(Path(where))
            except (OSError, ValueError):
                pass
        candidates.append(ROOT / 'shell' / '头像包')
        return next((c for c in candidates if (c / 'manifest.json').is_file() and not is_linked(c) and not is_linked(c / 'manifest.json')), None)

    # ---- the handler

    def entry_proof(self, challenge):
        if challenge and re.fullmatch('[a-f0-9]{64}', challenge):
            return hmac.digest(self._probe_key, challenge.encode('ascii'), 'sha256').hex()
        return None

    def _handler(self):
        daemon = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            server_version = 'creator-remote'
            sys_version = ''
            timeout = REQUEST_TIMEOUT

            def log_message(self, format, *args):
                pass

            # -- small senders

            def _security(self):
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Referrer-Policy', 'no-referrer')

            def _current(self):
                return self._epoch0 is None or self._epoch0 == daemon.auth.epoch

            def _send(self, code, value, cookies=(), close=False):
                if code < 400 and not self._current():
                    return self._fail(401, '需要先登录。', 'unauthorized', close=True)
                body = json.dumps(value, ensure_ascii=False).encode('utf-8')
                self.send_response(code)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Cache-Control', 'no-store')
                self._security()
                for cookie in cookies:
                    self.send_header('Set-Cookie', cookie)
                if close:
                    self.send_header('Connection', 'close')
                    self.close_connection = True
                self.end_headers()
                if self.command != 'HEAD':
                    self.wfile.write(body)

            def _fail(self, code, message, kind=None, close=False):
                self._send(code, dict(ok=False, code=kind or f'http_{code}', error=message), close=close or code in (400, 408, 413))

            def _trusted(self):
                """A loopback caller counts as a trusted reverse proxy only when the daemon is set up to believe one (see trust_proxy)."""
                return self.client_address[0] in ('127.0.0.1', '::1') and daemon.trust_proxy()

            def _secure(self):
                return authmod.is_https(self.headers, trusted=self._trusted())

            def _client_ip(self):
                return authmod.client_address(self.client_address[0], self.headers, self._trusted())

            def _open_stream(self, close=None):
                """Register an event stream under the sign-in that opened this request; a sign-out or a new passcode cuts it."""
                token = self._cookie_token() if self._who == 'cookie' else None
                handle = daemon.auth.open_stream(token, close, epoch=self._epoch0)
                if (self._who == 'cookie' and not daemon.auth.valid_session(token)) or not handle.alive():
                    handle.cancel()
                return handle

            def _body_bytes(self):
                raw = self.headers.get('Content-Length')
                if self.headers.get('Transfer-Encoding'):
                    raise HttpError(400, '不支持分块上传，请写 Content-Length。', 'refused')
                if raw is None:
                    return b''
                if not (raw.isascii() and raw.isdigit()) or len(raw) > 10:
                    raise HttpError(400, 'Content-Length 不对。', 'refused')
                length = int(raw)
                if length > MAX_BODY:
                    raise HttpError(413, '请求太大（最多 2 MiB）。', 'too_large')
                data = self.rfile.read(length) if length else b''
                if len(data) != length:
                    raise HttpError(400, '请求体比 Content-Length 短。', 'refused')
                return data

            def _sink(self):
                """A refused request's body is still on its way in: take it and throw it away before closing. Closed with bytes unread, Windows
                resets the connection and the caller never gets to read why it was refused. Only a plainly stated small one, two seconds at most."""
                lengths = self.headers.get_all('Content-Length') or []
                size = lengths[0].strip() if len(lengths) == 1 and not self.headers.get('Transfer-Encoding') else ''
                left = int(size) if size.isascii() and size.isdigit() and len(size) < 6 else 0
                end = time.monotonic() + 2
                try:
                    while left > 0 and (wait := end - time.monotonic()) > 0:
                        self.connection.settimeout(wait)
                        got = self.rfile.read1(left)
                        if not got:
                            return
                        left -= len(got)
                except OSError:   # gone, or too slow: closing is all that is left to do
                    pass

            def _json_body(self, data):
                if not data:
                    return {}
                try:
                    value = json.loads(data.decode('utf-8'))
                except (UnicodeDecodeError, ValueError, RecursionError):   # RecursionError: arrays nested thousands deep
                    raise HttpError(400, '请求体不是合法的 JSON。', 'refused') from None
                if not isinstance(value, dict):
                    raise HttpError(400, '请求体要是一个 JSON 对象。', 'refused')
                return value

            # -- entry

            def _route(self):
                self._epoch0 = None
                try:
                    parts = urlsplit(self.path)
                    path = parts.path
                    method = self.command
                    # a body this request does not read must not stay in the stream: behind Tailscale Serve or cloudflared the next
                    # request on this connection may be someone else's, and leftover bytes would be parsed as a request of their own
                    self._body_read = not self.headers.get('Transfer-Encoding') and (self.headers.get('Content-Length') or '0').strip() in ('0', '')
                    lengths = self.headers.get_all('Content-Length') or []
                    if len(lengths) > 1 or any(',' in v for v in lengths):   # two lengths are two readings of where this request ends
                        self._body_read = False                                # (a proxy may read the other): refused, the connection closed
                        raise HttpError(400, 'Content-Length 不对。', 'refused')
                    if method in ('GET', 'HEAD') and self._static(path):
                        return
                    query = {k: v[-1] for k, v in parse_qs(parts.query, keep_blank_values=True).items()}
                    known = path in ('/api/health', '/api/auth/me') and daemon.auth.identify(self.headers) is not None   # one not signed
                    mine = dict(nodeId=daemon.node_id, nodeName=daemon.node_name) if known else {}   # in learns only that the service is up and wants
                    if path == '/api/health' and method in ('GET', 'HEAD'):   # a sign-in: no computer's or user's name, no version (a quick tunnel is public)
                        if known and (proof := daemon.entry_proof(query.get('probe'))):
                            return self._send(200, dict(proof=proof))
                        return self._send(200, dict(ok=True, **mine, **(dict(version=VERSION) if known else {})))
                    if path == '/api/auth/me' and method in ('GET', 'HEAD'):
                        return self._send(200, dict(authenticated=known, authEnabled=daemon.auth.required, **mine))
                    if path == '/api/auth/login':
                        if method != 'POST':
                            raise HttpError(405, '这个地址只收 POST。', 'http_405')
                        return self._login()
                    if not (path.startswith('/api/') or path.startswith('/v1/')):
                        raise HttpError(404, '没有这个地址。', 'not_found')
                    daemon.tunnels.guard()
                    self._epoch0 = daemon.auth.epoch
                    if path == '/api/widget/progress':   # the phone's desktop widget: its own read-only key, this one address only
                        return self._widget(method)
                    who = self._who = daemon.auth.identify(self.headers)
                    if who is None:
                        raise HttpError(401, '需要先登录。', 'unauthorized')
                    if who == 'cookie' and method in MUTATING and not authmod.csrf_ok(method, self.headers):
                        raise HttpError(403, '请求缺少 X-Creator-Client 或来源不对。', 'csrf')
                    body = self._body_bytes() if method in MUTATING else b''
                    self._body_read = self._body_read or method in MUTATING
                    if daemon.stopping.is_set():
                        raise HttpError(503, '服务正在关闭。', 'busy')
                    if not self._current():
                        raise HttpError(401, '需要先登录。', 'unauthorized')
                    return self._authed(method, path, parts.query, query, body)
                except HttpError as error:
                    self._fail(error.code, str(error), error.kind, close=not self._body_read)
                except peermod.PeerError as error:
                    self._fail(502, str(error), getattr(error, 'code', 'peer_unreachable'))
                except (BrokenPipeError, ConnectionError, TimeoutError, socket.timeout):
                    self.close_connection = True
                except Exception as error:   # noqa: BLE001
                    code, kind, text = error_info(error)
                    try:
                        self._fail(code, text, kind)
                    except OSError:
                        self.close_connection = True
                finally:
                    if not getattr(self, '_body_read', False):
                        self.close_connection = True
                        self._sink()

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _route

            def _widget(self, method):
                if method != 'GET':
                    raise HttpError(405, '这个地址只收 GET。', 'http_405')
                scheme, _, value = (self.headers.get('Authorization') or '').partition(' ')
                if scheme.lower() != 'widget' or not daemon.auth.check_widget(value):
                    raise HttpError(401, '小组件的钥匙不对，在手机网页里重新点一次「放到桌面小组件」。', 'unauthorized')
                got = daemon.progress()
                keep = ('name', 'phase', 'planned', 'looking', 'waiting', 'last', 'steps')
                top = [dict({k: p.get(k) for k in keep}, film=dict(name=p['film']['name']) if p.get('film') else None) for p in got['projects'][:1]]
                self._send(200, dict(ok=True, projects=top, at=got['at'], nodeName=daemon.node_name))   # no folder paths: a widget shows names only

            def do_OPTIONS(self):
                self._fail(405, '不接受这种请求。', close=True)

            # -- static

            def _static(self, path):
                name = STATIC.get(path)
                if name is None and path.startswith('/icons/'):
                    leaf = unquote(path[len('/icons/'):])
                    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,80}', leaf) or '..' in leaf:
                        raise HttpError(404, '没有这个文件。', 'not_found')
                    name = 'icons/' + leaf
                if name is None:
                    return False
                root = daemon.web_dir
                target = root / name
                if not target.is_file() or is_linked(target) or not str(target.resolve()).startswith(str(root.resolve())):
                    raise HttpError(404, '没有这个文件。', 'not_found')
                data = target.read_bytes()
                ext = target.suffix.lower()
                self.send_response(200)
                self.send_header('Content-Type', STATIC_TYPES.get(ext, 'application/octet-stream'))
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-cache' if ext in ('.html', '.js', '.css', '.webmanifest') else 'public, max-age=86400')
                if name == 'sw.js':
                    self.send_header('Service-Worker-Allowed', '/')
                if name == 'index.html':
                    self.send_header('X-Frame-Options', 'DENY')
                    proof = daemon.entry_proof(self.headers.get('X-Creator-Probe'))
                    if proof:
                        self.send_header('X-Creator-Proof', proof)
                self._security()
                self.end_headers()
                if self.command != 'HEAD':
                    self.wfile.write(data)
                return True

            # -- auth

            def _login(self):
                body = self._json_body(self._body_bytes())
                self._body_read = True
                status, answer, token = daemon.auth.login(self._client_ip(), body)
                if status == 200:
                    answer.update(nodeId=daemon.node_id, nodeName=daemon.node_name)
                    return self._send(200, answer, cookies=[authmod.cookie_header(token, self._secure())])
                self._send(status, answer)

            def _cookie_token(self):
                return daemon.auth.cookie_value(self.headers.get('Cookie'))

            def _from_here(self):
                """This computer's own command line (python -m remote): the passcode, straight to the loopback address. A phone and a web page
                have a cookie; what comes through a tunnel or from another computer carries their headers and the outside name."""
                host = re.fullmatch(r'(127\.0\.0\.1|localhost|\[::1\])(:\d+)?', (self.headers.get('Host') or '').strip().lower())
                return self._who == 'bearer' and bool(host) and not any(k.lower().startswith(CAME_THROUGH) for k in self.headers.keys())

            # -- authenticated routes

            def _authed(self, method, path, raw_query, query, body):
                if path == '/api/auth/logout' and method == 'POST':
                    token = self._cookie_token()
                    if token:
                        daemon.auth.revoke(token)
                    return self._send(200, dict(ok=True), cookies=[authmod.clear_cookie_header(self._secure())])
                if path == '/api/auth/pair-token' and method == 'POST':
                    issued = daemon.auth.mint_pair(epoch=self._epoch0)
                    if not issued:
                        raise HttpError(401, '需要先登录。', 'unauthorized')
                    token, expires = issued
                    return self._send(200, dict(ok=True, pairToken=token, expiresAt=expires))
                if path == '/api/admin/shutdown' and method == 'POST':
                    if not self._from_here():
                        raise HttpError(403, '不能通过远控关掉电脑上的服务。', 'forbidden')
                    self._send(200, dict(ok=True, shuttingDown=True, pid=os.getpid()), close=True)
                    daemon.shutdown_async()
                    return
                if path == '/api/nodes':
                    if method == 'GET':
                        return self._send(200, daemon.nodes())
                    if method == 'POST':
                        return self._add_node(self._json_body(body))
                    raise HttpError(405, '这个地址不接受这种请求。', 'http_405')
                match = re.fullmatch(r'/api/nodes/([a-z0-9][a-z0-9-]{0,31})', path)
                if match and method == 'DELETE':
                    if match.group(1) in (daemon.node_id, *peermod.SELF_ALIASES):
                        raise HttpError(400, '不能删本机。', 'refused')
                    if not daemon.peers.remove(match.group(1)):
                        raise HttpError(404, '没有这台电脑。', 'not_found')
                    return self._send(200, dict(ok=True))
                if path.startswith('/v1/'):
                    return self._here(method, 'v1', path[3:], query, body)
                match = NODE_PATH.match(path)
                if not match:
                    raise HttpError(404, '没有这个地址。', 'not_found')
                node, kind, rest = match.group(1), match.group(2), match.group(3) or ''
                if node in (daemon.node_id, *peermod.SELF_ALIASES):
                    return self._here(method, kind, rest, query, body)
                peer, token = daemon.peers.credentials(node)   # address and token from one state of the peer list
                if peer is None:
                    raise HttpError(404, '没有这台电脑。', 'not_found')
                if self.headers.get(peermod.HOP_HEADER):
                    raise HttpError(508, '请求在电脑之间绕圈了，已停下。', 'loop_detected')
                target = f'/api/nodes/self/{kind}{rest}' + (f'?{raw_query}' if raw_query else '')
                policy = proxy_policy(kind, rest, query)
                stream = self._open_stream()
                try:
                    peermod.forward_to_peer(self, peer['url'], token, target, body if method in MUTATING else None, policy, stream)
                finally:
                    stream.release()

            def _add_node(self, body):
                wanted = body.get('id') if isinstance(body.get('id'), str) and body.get('id') else None
                try:
                    saved = peermod.add_peer(daemon.peers, body.get('name'), body.get('url'), body.get('token'), wanted)
                except peermod.PeerError as error:
                    raise HttpError(getattr(error, 'status', 400), str(error), 'peer_unreachable' if getattr(error, 'status', 400) == 502 else 'refused') from None
                self._send(200, dict(ok=True, node=daemon.peer_node(saved)))

            # -- this machine: the one way in to everything below

            def _here(self, method, kind, rest, query, body):
                params, key = self._json_body(body) if method == 'POST' else dict(query), None
                outside = not self._from_here()
                if outside:
                    params, key = daemon.door(f'/{kind}{rest}', params)
                if kind == 'v1':
                    return self._local_v1(method, '/v1' + rest, params, outside)
                return self._local_api(method, rest, params, {key} if key else None)

            # -- this machine: the headless route table

            def _local_v1(self, method, path, params, outside):
                if path == '/v1/shutdown':
                    raise HttpError(403, '不能通过远控关掉电脑上的服务。', 'forbidden')
                expected = self.headers.get('X-Creator-Expected-Mode')
                if expected is not None:
                    mine = 'real' if daemon.engine.real else 'fake'
                    if expected.strip().lower() not in ('fake', 'real'):
                        raise HttpError(400, 'X-Creator-Expected-Mode 只能是 fake 或 real。', 'refused')
                    if expected.strip().lower() != mine:
                        raise HttpError(409, f'模式不一致：当前服务是 {mine} 模式。', 'conflict')
                if method == 'GET' and path == '/v1/events':
                    return self._events(params)
                if method not in ('GET', 'POST'):
                    raise HttpError(405, '这个地址不接受这种请求。', 'http_405')
                if 'listenPick' in params and (self._who != 'cookie' or path != '/v1/projects/answer'):
                    raise HttpError(403, '请在电脑或登录后的手机上点听音卡。', 'forbidden')
                usual = lambda: api_call(daemon.engine, method, path, params, {})   # noqa: E731
                result = handoff.route(daemon, daemon.engine, method, path, params, usual)
                if result is None and 'listenPick' in params:
                    raise HttpError(409, '没能把选择交给小薇，请在电脑上点听音卡。', 'window_unavailable')
                if result is None:
                    result = usual()
                elif path != '/v1/projects/init':   # 窗口接走了：没经过 api_call，在这里记（新建项目是 route 自己走的 api_call）
                    heard(daemon.engine, path, result)
                if outside and path in ('/v1/projects/files', '/v1/projects/find'):
                    result['items'] = [i for i in result['items'] if shown_outside(params['folder'], i['path'], True)]
                self._send(200, result if isinstance(result, dict) else dict(ok=True, result=result))

            def _events(self, query):
                from headless.common import normalize_folder
                folder = query.get('folder')
                feed = daemon.engine.subscribe(normalize_folder(folder) if folder else None)
                watch = daemon.watch(folder) if folder else None   # a project the window runs: say when its records move
                handle = self._open_stream()
                try:
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                    self.send_header('Cache-Control', 'no-cache')
                    self.send_header('X-Accel-Buffering', 'no')
                    self.send_header('Connection', 'close')
                    self._security()
                    self.close_connection = True
                    self.end_headers()
                    self.wfile.write(b': connected\n\n')
                    self.wfile.flush()
                    last = time.monotonic()
                    dropped = 0
                    while not daemon.stopping.is_set() and handle.alive():
                        try:
                            item = feed.get(timeout=0.5)
                        except queue.Empty:
                            if time.monotonic() - last >= PING_SECONDS:
                                self.wfile.write(b': ping\n\n')
                                self.wfile.flush()
                                last = time.monotonic()
                            continue
                        if not handle.alive():
                            break
                        if feed.dropped != dropped:
                            dropped = feed.dropped
                            self.wfile.write(f'event: overflow\ndata: {json.dumps(dict(dropped=dropped))}\n\n'.encode('utf-8'))
                        data = json.dumps(item, ensure_ascii=False)
                        self.wfile.write(f'id: {item["seq"]}\nevent: {item["type"]}\ndata: {data}\n\n'.encode('utf-8'))
                        self.wfile.flush()
                        last = time.monotonic()
                except OSError:
                    pass
                finally:
                    handle.release()
                    if watch is not None:
                        watch.release()
                    daemon.engine.unsubscribe(feed)

            # -- this machine: remote-only endpoints

            def _local_api(self, method, rest, query, let_in):   # let_in: the folder the door let through, if it did
                if rest == '/projects/recent' and method == 'GET':
                    return self._send(200, daemon.projects_recent())
                if rest == '/progress' and method == 'GET':
                    return self._send(200, daemon.progress())
                if rest == '/widget-key' and method == 'GET':   # signed in on the phone: hand the widget app its read-only key
                    return self._send(200, dict(ok=True, key=daemon.auth.widget_key(), nodeName=daemon.node_name))
                if rest == '/files/raw' and method in ('GET', 'HEAD'):
                    return self._file_raw(query, let_in)
                if rest == '/files/unmade' and method == 'GET':   # said over the film before it is saved or passed on from the phone
                    path, _ = fenced_file(query.get('folder'), query.get('rel'), let_in or daemon.allowed_folders())
                    return self._send(200, dict(ok=True, said=side('passed_on', os.path.abspath(query.get('folder')), path, str(effective_user_dir()), other=[])))
                if rest == '/avatars/manifest.json' and method in ('GET', 'HEAD'):
                    root = daemon.avatar_root()
                    if root is None:
                        raise HttpError(404, '没有头像包。', 'not_found')
                    if is_linked(root) or is_linked(root / 'manifest.json'):
                        raise HttpError(404, '没有头像包。', 'not_found')
                    return self._serve_file(root / 'manifest.json', 'application/json; charset=utf-8', public=True, root=root)
                found = re.fullmatch(r'/avatars/([a-z][a-z0-9_-]{0,15})/([^/]+)', rest)
                if found and method in ('GET', 'HEAD'):
                    name = unquote(found.group(2))
                    root = daemon.avatar_root()
                    if root is None or not AVATAR_FILE.match(name):
                        raise HttpError(404, '没有这个头像。', 'not_found')
                    folder = root / found.group(1)
                    target = folder / name
                    if is_linked(root) or is_linked(folder) or not target.is_file() or is_linked(target) or not _inside(root, target):
                        raise HttpError(404, '没有这个头像。', 'not_found')
                    return self._serve_file(target, content_type(str(target)), public=True, root=root)
                if rest == '/tunnels/status' and method == 'GET':
                    return self._send(200, daemon.tunnels_status())
                if rest == '/tunnels/tailscale' and method == 'POST':
                    return self._tunnel_action(query, 'tailscale')
                if rest == '/tunnels/cloudflare' and method == 'POST':
                    return self._tunnel_action(query, 'cloudflare')
                raise HttpError(404, '没有这个地址。', 'not_found')

            def _tunnel_action(self, body, which):
                action = body.get('action')
                if action not in ('start', 'stop'):
                    raise HttpError(400, 'action 要是 start 或 stop。', 'refused')
                try:
                    if which == 'tailscale':
                        result = daemon.tunnels.tailscale.start(daemon.port) if action == 'start' else daemon.tunnels.tailscale.stop(daemon.port)
                    else:
                        cf = daemon.tunnels.cloudflare
                        if action == 'start':
                            if not daemon.auth.enabled:
                                raise HttpError(403, '没有设置口令，不开 Cloudflare 公网通道。', 'auth_required')
                            result = cf.start(daemon.port, body.get('mode') or 'quick', body.get('tunnelToken'), str(body.get('hostname') or ''))
                        else:
                            result = cf.stop()
                except TunnelError as error:
                    refused = 'cloudflare' == which and not daemon.auth.enabled
                    raise HttpError(403 if refused else 409, str(error), 'auth_required' if refused else 'tunnel_failed') from None
                self._send(200, dict(ok=True, **{which: result}))

            def _file_raw(self, query, let_in):
                path, size = fenced_file(query.get('folder'), query.get('rel'), let_in or daemon.allowed_folders())
                self._serve_file(Path(path), content_type(path), size=size, ranged=True, root=os.path.abspath(query.get('folder')))

            def _serve_file(self, path, ctype, size=None, ranged=False, public=False, root=None):
                flags = os.O_RDONLY | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
                try:
                    fd = os.open(path, flags)
                except OSError:
                    raise HttpError(404, '没有这个文件。', 'not_found') from None
                with os.fdopen(fd, 'rb') as f:
                    st = os.fstat(f.fileno())
                    if not stat.S_ISREG(st.st_mode) or (not public and not os.path.samestat(st, os.lstat(path))):
                        raise HttpError(403, '文件刚被换掉了。', 'fence')
                    if root is not None and (is_linked(root) or not _inside(root, path)):   # checked again with the file already open
                        raise HttpError(403, '文件刚被换掉了。', 'fence')
                    size = st.st_size
                    try:
                        window = parse_range(self.headers.get('Range'), size) if ranged else None
                    except Unsatisfiable:
                        self.send_response(416)
                        self.send_header('Content-Range', f'bytes */{size}')
                        self.send_header('Content-Length', '0')
                        self.end_headers()
                        return
                    start, end = window if window else (0, size - 1)
                    length = max(0, end - start + 1) if size else 0
                    self.send_response(206 if window else 200)
                    self.send_header('Content-Type', ctype)
                    self.send_header('Content-Length', str(length))
                    self.send_header('Accept-Ranges', 'bytes')
                    if window:
                        self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
                    self.send_header('Cache-Control', 'private, no-store' if ranged else 'public, max-age=3600')
                    self.send_header('Content-Disposition', 'inline')
                    self.send_header('Content-Security-Policy', "default-src 'none'; sandbox")
                    self._security()
                    self.end_headers()
                    if self.command == 'HEAD':
                        return
                    f.seek(start)
                    left = length
                    while left > 0:
                        chunk = f.read(min(65536, left))
                        if not chunk or not self._current():
                            self.close_connection = True
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)

        return Handler


def count_ready(bases):
    """How many harnesses a /v1/bases answer lists as usable."""
    items = bases.get('bases') if isinstance(bases, dict) else None
    if isinstance(items, dict):
        items = list(items.values())
    count = 0
    for b in items if isinstance(items, list) else []:
        if isinstance(b, dict) and not (b.get('ready') is False or b.get('available') is False or b.get('installed') is False):
            count += 1
    return count
