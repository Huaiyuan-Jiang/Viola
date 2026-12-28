"""The two ways out to the phone: Tailscale Serve on its own port 8443 (main), and a Cloudflare Tunnel (backup, only with a passcode).

Port 8443 is used instead of 443 so as not to clash with another HTTPS service on the same computer: nothing here ever asks
Tailscale for 443 or for the root of the machine's HTTPS address. Both controllers take a `runner` / `spawn` so tests can watch the exact commands without starting anything."""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

TAILSCALE_PORT = 8443
NO_WINDOW = 0x08000000 if os.name == 'nt' else 0
TRY_URL = re.compile(r'https://[a-z0-9][a-z0-9-]*\.trycloudflare\.com')
TAILSCALE_PATHS = (r'C:\Program Files\Tailscale\tailscale.exe', r'C:\Program Files (x86)\Tailscale\tailscale.exe', '/usr/bin/tailscale',
                   '/usr/local/bin/tailscale', '/Applications/Tailscale.app/Contents/MacOS/Tailscale')
CLOUDFLARED_PATHS = (r'C:\Program Files\cloudflared\cloudflared.exe', r'C:\Program Files (x86)\cloudflared\cloudflared.exe',
                     r'C:\Program Files (x86)\cloudflared\cloudflared.exe', '/usr/local/bin/cloudflared', '/usr/bin/cloudflared')

if sys.platform == 'darwin':   # 苹果芯片上 Homebrew 装在 /opt/homebrew
    TAILSCALE_PATHS = ('/opt/homebrew/bin/tailscale', '/usr/local/bin/tailscale', '/Applications/Tailscale.app/Contents/MacOS/Tailscale',
                       os.path.expanduser('~/Applications/Tailscale.app/Contents/MacOS/Tailscale'))
    CLOUDFLARED_PATHS = ('/opt/homebrew/bin/cloudflared', '/usr/local/bin/cloudflared', os.path.expanduser('~/.local/bin/cloudflared'))


class TunnelError(RuntimeError):
    def __init__(self, message, link=''):
        super().__init__(message)
        self.link = link   # a login.tailscale.com page that turns on what serve needs (HTTPS for this tailnet), when Tailscale gave one


def serve_fix_link(text):
    """The admin page Tailscale names when serve is not allowed yet (HTTPS certificates off for the tailnet); only its own domain."""
    m = re.search(r'https://login\.tailscale\.com/[^\s\'"<>]*', text or '')
    return m.group(0) if m else ''


def find_tool(name, extra):
    found = shutil.which(name)
    if found:
        return found
    local = os.environ.get('LOCALAPPDATA')
    candidates = list(extra) + ([os.path.join(local, 'Microsoft', 'WinGet', 'Links', name + '.exe'), os.path.join(local, 'cloudflared', name + '.exe')]
                                if local else [])
    return next((c for c in candidates if os.path.isfile(c)), None)


def default_runner(args, timeout=20):
    env = dict(os.environ, TAILSCALE_BE_CLI='1') if sys.platform == 'darwin' else None   # 苹果上命令行就是 Tailscale.app 里那个程序：不说清楚它会去开窗口
    done = subprocess.run(args, capture_output=True, timeout=timeout, creationflags=NO_WINDOW, encoding='utf-8', errors='replace', env=env)
    return done.returncode, done.stdout, done.stderr


def _version_key(path):
    # .../cloudflared/<ver>/win32-x64/cloudflared.exe: sort by the numeric parts of <ver>, newest first.
    ver = os.path.basename(os.path.dirname(os.path.dirname(path)))
    return tuple(int(n) for n in re.findall(r'\d+', ver))


def find_cloudflared(env=None):
    """Order: CREATOR_CLOUDFLARED_PATH, PATH, <repo>/tools, common install folders."""
    env = os.environ if env is None else env
    given = env.get('CREATOR_CLOUDFLARED_PATH')
    if given and os.path.isfile(given):
        return given
    found = shutil.which('cloudflared')
    if found:
        return found
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for name in ('cloudflared.exe', 'cloudflared'):
        bundled = os.path.join(root, 'tools', name)
        if os.path.isfile(bundled):
            return bundled
    home = env.get('USERPROFILE') or os.path.expanduser('~')
    pattern = os.path.join(glob.escape(home), '.t3', 'tools', 'cloudflared', '*', 'win32-x64', 'cloudflared.exe')
    versions = sorted(glob.glob(pattern), key=_version_key, reverse=True)
    if versions:
        return versions[0]
    return find_tool('cloudflared', CLOUDFLARED_PATHS)


class Tailscale:
    """tailscale serve --bg --https=8443 http://127.0.0.1:<port>  /  tailscale serve --https=8443 off  /  serve status --json."""

    def __init__(self, runner=None, exe=None):
        self.runner = runner or default_runner
        self._exe = exe
        self.started = False   # started through this daemon (its own proxy headers can be trusted)

    @property
    def exe(self):
        if self._exe is None:
            given = os.environ.get('CREATOR_TAILSCALE_PATH')   # checks point this at a stand-in, so they never touch the machine's real Tailscale
            self._exe = '' if given == 'none' else given if given and os.path.isfile(given) else find_tool('tailscale', TAILSCALE_PATHS) or ''   # none: act as not installed
        return self._exe

    def _run(self, *args, timeout=20):
        try:
            return self.runner([self.exe, *args], timeout)
        except subprocess.TimeoutExpired as error:   # serve waits for HTTPS to be turned on; what it printed so far names the page
            text = lambda v: v.decode('utf-8', 'replace') if isinstance(v, bytes) else (v or '')
            return 1, text(error.stdout), text(error.stderr) or str(error)
        except OSError as error:
            return 1, '', str(error)

    def identity(self):
        """(dns name, first tailnet IP, backend state) from tailscale status --json."""
        code, out, err = self._run('status', '--json')
        if code != 0 and not out.strip():
            lines = (err or '').strip().splitlines()
            raise TunnelError(lines[-1] if lines else 'Tailscale 没有回应。')
        try:
            data = json.loads(out)
        except (ValueError, RecursionError):
            raise TunnelError('读不懂 tailscale status 的回答。') from None
        if not isinstance(data, dict) or not isinstance(data.get('Self') or {}, dict):   # null, a list, a Self that is no object
            raise TunnelError('读不懂 tailscale status 的回答。')
        me = data.get('Self') or {}
        ips = data.get('TailscaleIPs') or me.get('TailscaleIPs') or []
        return (str(me.get('DNSName') or '').rstrip('.'), ips[0] if ips else '', str(data.get('BackendState') or ''))

    def mounted(self, serve_json):
        """True when :8443 is served; nothing else about the machine's other ports is reported."""
        if not isinstance(serve_json, dict):
            return False
        tcp = serve_json.get('TCP') or {}
        if str(TAILSCALE_PORT) in tcp:
            return True
        return any(str(key).rsplit(':', 1)[-1] == str(TAILSCALE_PORT) for key in (serve_json.get('Web') or {}))

    def target_port(self, serve_json, host=None):
        """Only one root handler, on this host and pointing straight at the local daemon."""
        if not isinstance(serve_json, dict):
            return 0
        web = serve_json.get('Web')
        tcp = serve_json.get('TCP') or {}
        if not isinstance(web, dict) or not isinstance(tcp, dict):
            return 0
        if str(TAILSCALE_PORT) in tcp and tcp[str(TAILSCALE_PORT)] != {'HTTPS': True}:
            return 0
        keys = [k for k in web if k.endswith(f':{TAILSCALE_PORT}')]
        if len(keys) != 1 or (host is not None and keys[0].lower() != f'{host}:{TAILSCALE_PORT}'.lower()):
            return 0
        conf = web[keys[0]]
        handlers = conf.get('Handlers') if isinstance(conf, dict) else None
        if not isinstance(handlers, dict) or set(handlers) != {'/'}:
            return 0
        root = handlers['/']
        if not isinstance(root, dict) or set(root) != {'Proxy'}:
            return 0
        match = re.fullmatch(r'http://(?:127\.0\.0\.1|localhost):(\d{1,5})/?', str(root['Proxy']))
        return int(match[1]) if match else 0

    def status(self, port=None):
        # reason: what is in the way, for the pages to word it (missing / login / stopped / unread / serve); '' when nothing is
        out = dict(installed=bool(self.exe), running=False, port=TAILSCALE_PORT, url='', tailnetIp='', error='', reason='')
        if not self.exe:
            out.update(error='没有找到 Tailscale。请先安装并登录。', reason='missing')
            return out
        try:
            dns, ip, backend = self.identity()
        except TunnelError as error:
            out.update(error=str(error), reason='unread')
            return out
        out['tailnetIp'] = ip
        if backend and backend != 'Running':
            out.update(error='Tailscale 没有登录或没有联网。', reason='login' if backend.startswith('Needs') or backend == 'NoState' else 'stopped')
            return out
        host = dns or ip
        shown = f'https://{host}:{TAILSCALE_PORT}' if host else ''
        code, text, err = self._run('serve', 'status', '--json')
        try:
            serve = json.loads(text)
        except (ValueError, RecursionError):
            serve = None
        if code != 0 or not host or not isinstance(serve, dict) or any(
                serve.get(k) is not None and not isinstance(serve[k], dict) for k in ('TCP', 'Web')):
            out.update(error='读不到 Tailscale Serve 的状态。', reason='unread')
            return out
        if self.mounted(serve):
            aimed = self.target_port(serve, host)
            if not aimed or port and aimed != port:   # no port given: the service is off, an entry of our kind left from last time counts as on
                out.update(error='手机入口已被占用，请检查通道设置。', reason='serve')
                return out
            out['running'] = True
        out['url'] = shown if out['running'] else ''
        out['suggestedUrl'] = shown
        return out

    def start(self, port):
        if not self.exe:
            raise TunnelError('没有找到 Tailscale。请先安装并登录。')
        port = int(port)
        if not 1 <= port <= 65535 or port == 443:
            raise TunnelError('本机服务端口不对。')
        current = self.status(port)
        if current['reason']:
            raise TunnelError(current['error'])
        if current['running']:
            return current
        code, out, err = self._run('serve', '--bg', f'--https={TAILSCALE_PORT}', f'http://127.0.0.1:{port}', timeout=30)
        if code != 0:
            raise TunnelError((err.strip().splitlines() or ['Tailscale Serve 没有开起来。'])[-1], serve_fix_link(out + ' ' + err))
        current = self.status(port)
        if not current['running']:
            raise TunnelError(current['error'] or 'Tailscale Serve 没有开起来。')
        self.started = True
        return current

    def stop(self, port=None):
        current = self.status(port)
        if current['reason']:
            raise TunnelError(current['error'])
        if not current['running']:
            return current
        code, _, err = self._run('serve', f'--https={TAILSCALE_PORT}', 'off', timeout=30)
        if code != 0 and 'no serve config' not in err.lower():
            raise TunnelError((err.strip().splitlines() or ['Tailscale Serve 没有关掉。'])[-1])
        self.started = False
        return self.status(port)


class _Job:
    """A Windows job object that kills what is put in it when this process ends, so a crashed daemon leaves no cloudflared behind."""

    def __init__(self):
        self.handle = None
        if os.name != 'nt':
            return
        try:
            import ctypes
            from ctypes import wintypes as w

            class BASIC(ctypes.Structure):
                _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64), ('LimitFlags', w.DWORD),
                            ('MinimumWorkingSetSize', ctypes.c_size_t), ('MaximumWorkingSetSize', ctypes.c_size_t),
                            ('ActiveProcessLimit', w.DWORD), ('Affinity', ctypes.c_size_t), ('PriorityClass', w.DWORD), ('SchedulingClass', w.DWORD)]

            class IO(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ('a', 'b', 'c', 'd', 'e', 'f')]

            class EXT(ctypes.Structure):
                _fields_ = [('Basic', BASIC), ('Io', IO), ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                            ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            k.CreateJobObjectW.restype = w.HANDLE
            k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
            k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
            handle = k.CreateJobObjectW(None, None)
            info = EXT()
            info.Basic.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if handle and k.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
                self.handle, self._k, self._w = handle, k, w
        except Exception:   # noqa: BLE001 - best effort only
            self.handle = None

    def add(self, process):
        """True when the process is in the job (or there is no job to put it in); False when Windows refused it."""
        if not self.handle:
            return True
        try:
            return bool(self._k.AssignProcessToJobObject(self.handle, self._w.HANDLE(int(process._handle))))
        except Exception:   # noqa: BLE001
            return False


class Cloudflare:
    """cloudflared as a child process. start() refuses unless the passcode is on (auth_enabled() is True)."""

    def __init__(self, auth_enabled, spawn=None, exe=None, wait_seconds=25.0, secrets_store=None):
        self.auth_enabled = auth_enabled
        self.spawn = spawn or self._spawn
        self._exe = exe
        self.wait_seconds = wait_seconds
        self.secrets = secrets_store
        self.process = None
        self.mode = ''
        self.url = ''
        self.error = ''
        self._lock = threading.RLock()
        self._job = None
        self._ver = None

    @property
    def exe(self):
        if self._exe is None:
            self._exe = find_cloudflared() or ''
        return self._exe

    def _version(self):
        if self._ver is None:
            self._ver = ''
            if self.exe and os.path.isfile(self.exe):
                try:
                    done = subprocess.run([self.exe, '--version'], capture_output=True, timeout=5, creationflags=NO_WINDOW, encoding='utf-8', errors='replace')
                    found = re.search(r'version\s+(\S+)', done.stdout or '')
                    self._ver = found.group(1) if found else ''
                except (OSError, subprocess.SubprocessError):
                    pass
        return self._ver

    def _spawn(self, args, env):
        if self._job is None:
            self._job = _Job()
        if sys.platform == 'darwin':   # 苹果没有作业对象，由 keep.py 看着：软件没了，公网通道也跟着关
            from core.bases import keep
            args = keep.command(args)
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env, creationflags=NO_WINDOW,
                                   text=True, encoding='utf-8', errors='replace')
        if not self._job.add(process):
            # not in the job means a crashed daemon would leave it running: do not keep it
            try:
                process.kill()
                process.wait(5)
            except (OSError, subprocess.SubprocessError):
                pass
            stream = getattr(process, 'stderr', None)
            try:
                if stream is not None and hasattr(stream, 'close'):
                    stream.close()
            except OSError:
                pass
            raise OSError('cloudflared 没能放进随进程退出的作业里，已经收掉。')
        return process

    def running(self):
        return self.process is not None and self.process.poll() is None

    def guard(self):
        """Stop the public tunnel at once when the passcode is gone or unreadable (never leave an open door without a lock).

        Every request runs this. While start() holds the lock (it waits up to wait_seconds for cloudflared's address) it does not
        wait: start() checked the passcode itself, and the next request or the 2-second watcher checks again once it is done."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if self.running() and not self.auth_enabled():
                self._reap()
                self.url, self.mode = '', ''
                self.error = '口令不可用，已经关掉 Cloudflare 公网通道。'
                return True
            return False
        finally:
            self._lock.release()

    def status(self):
        with self._lock:
            self.guard()
            if self.process is not None and self.process.poll() is not None:
                self.error = self.error or 'cloudflared 已经退出了。'
                self.process, self.url = None, ''
            return dict(installed=bool(self.exe), running=self.running(), mode=self.mode if self.running() else '', url=self.url if self.running() else '',
                        error=self.error, path=self.exe, version=self._version())

    def start(self, port, mode='quick', tunnel_token=None, hostname=''):
        with self._lock:
            if not self.auth_enabled():
                raise TunnelError('没有设置口令，不开 Cloudflare 公网通道。请先在设置里生成口令。')
            if self.running():
                return self.status()
            if mode not in ('quick', 'named'):
                raise TunnelError('通道模式只能是 quick 或 named。')
            if not self.exe:
                raise TunnelError('没有找到 cloudflared。请先安装 Cloudflare 的 cloudflared。')
            env = dict(os.environ)
            env.pop('TUNNEL_TOKEN', None)
            if mode == 'quick':
                args = [self.exe, 'tunnel', '--no-autoupdate', '--url', f'http://127.0.0.1:{int(port)}']
            else:
                token = (tunnel_token or '').strip() or (self.secrets.get('cloudflare-tunnel-token') if self.secrets else '')
                if not token:
                    raise TunnelError('命名通道要填 Cloudflare 的通道令牌。')
                if self.secrets and tunnel_token:
                    self.secrets.set('cloudflare-tunnel-token', token)
                env['TUNNEL_TOKEN'] = token   # in the child's environment, not on its command line
                args = [self.exe, 'tunnel', '--no-autoupdate', 'run']
            self.error, self.url, self.mode = '', '', mode
            try:
                self.process = self.spawn(args, env)
            except OSError as error:
                self.process = None
                raise TunnelError('cloudflared 起不来：' + str(error)) from None
            found = threading.Event()
            threading.Thread(target=self._read, args=(self.process, found, mode, hostname), name='cloudflared-log', daemon=True).start()
            deadline = time.monotonic() + self.wait_seconds
            while time.monotonic() < deadline and not found.is_set() and self.process.poll() is None:
                found.wait(0.1)
            if self.process.poll() is not None and not found.is_set():
                code = self.process.returncode
                self._reap()
                self.error = f'cloudflared 退出了（{code}）。'
                raise TunnelError(self.error)
            if not found.is_set():
                self.stop()
                self.error = '等了一会儿，cloudflared 还没给出公网地址。'
                raise TunnelError(self.error)
            return self.status()

    def _read(self, process, found, mode, hostname):
        """Read cloudflared's own log (stderr) for the address; the log itself is never kept or printed (it can hold the token)."""
        if mode == 'named':
            self.url = ('https://' + hostname.strip().replace('https://', '').strip('/')) if hostname else ''
        stream = process.stderr
        try:
            for line in stream or ():
                if mode == 'quick' and not self.url:
                    match = TRY_URL.search(line)
                    if match:
                        self.url = match.group(0)
                        found.set()
                elif mode == 'named' and not found.is_set() and re.search(r'Registered tunnel connection', line):
                    found.set()
        except (OSError, ValueError):
            pass

    def _reap(self):
        process, self.process = self.process, None
        if process is None:
            return
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(5)
        except OSError:
            pass
        for stream in (getattr(process, 'stderr', None),):
            try:
                if stream is not None and hasattr(stream, 'close'):
                    stream.close()
            except OSError:
                pass

    def stop(self):
        with self._lock:
            self._reap()
            self.url, self.mode = '', ''
            return self.status()


class Tunnels:
    """What the daemon holds: both controllers, told which port the daemon listens on."""

    def __init__(self, port, auth_enabled, runner=None, spawn=None, secrets_store=None, tailscale_exe=None, cloudflared_exe=None):
        self.port = port
        self.tailscale = Tailscale(runner, tailscale_exe)
        self.cloudflare = Cloudflare(auth_enabled, spawn, cloudflared_exe, secrets_store=secrets_store)

    def guard(self):
        return self.cloudflare.guard()

    def proxied(self):
        """True while a tunnel started by this daemon is up: only then is a loopback caller known to be a proxy."""
        return self.cloudflare.running() or self.tailscale.started

    def close(self):
        self.cloudflare.stop()
