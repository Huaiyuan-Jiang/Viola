"""连真实的外部工具，收发 MCP 的 JSON-RPC：本机程序走标准输入输出，网址走 HTTP（可流式）或旧式 SSE。
桥接插件拿它调一次就关；本机启动器拿同样的连接当中继。只用标准库，起的子进程不弹窗口。"""
import collections
import ctypes
import http.client
import os
import re
import signal
import json
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
VERSION = '2025-06-18'
CLIENT = dict(name='viola', version='1')
LOCAL = ('127.0.0.1', 'localhost', '::1')
# 谁的用户目录：盘符、Users、用户名三段（正反斜杠、转义成的两个反斜杠、大小写都算；用户名里有空格时要后面跟着斜杠才认），以及 home 或 Users 下的用户名
HOME_SHAPE = re.compile(r'''(?im)[A-Za-z]:(?:\\\\|[\\/])+Users(?:\\\\|[\\/])+(?:[^\\/\s'"`:<>|]+(?: [^\\/\s'"`:<>|]+)*(?=[\\/'"`]|$)|[^\\/\s'"`:<>|]+)'''
                        r'''|(?<![\w.])(?-i:/(?:Users|home)/[^/\s'"`:]+)''')
HOME_MARK = '<用户目录>'
MAX_MESSAGE = 64 * 1024 * 1024   # 外部工具回的一条消息最多这么大：网址那头回个没完没了的东西，不能把这台电脑的内存撑满
TOO_BIG = '外部工具回的一条消息超过 {} MB，不收。'


def hide_home(text):
    """程序原话、报错里的用户目录换成 <用户目录>，不露 Windows 用户名。按用户目录的样子认，谁的都抹；
    插件不去查本人的用户目录在哪（插件约定第 3 条），所以不在 Users 下的用户目录认不出。"""
    return HOME_SHAPE.sub(HOME_MARK, str(text or ''))


def origin(url):
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ('http', 'https') or not parts.hostname or parts.username is not None:
        raise ValueError('外部工具的网址无效。')
    return scheme, parts.hostname.lower(), parts.port if parts.port is not None else (443 if scheme == 'https' else 80)


class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if origin(req.full_url) != origin(newurl):
            raise urllib.error.HTTPError(req.full_url, code, '拒绝跨来源跳转。', headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(request, timeout):
    """本机的服务（127.0.0.1、localhost）不走代理；别的网址照系统的代理设置走。
    服务常常看了请求头就回 401、不读请求体就关连接，请求体晚到一步时对方回 RST，这边读不到那个 401，只看到连接断了。
    这时用同样的请求头、空的请求体再问一次（里面没有消息，服务什么也不会做）：回 401 就交出这个 401，别的照旧报连接断了。
    交出的 401 标着 unanswered：原来那条没拿到回应，服务可能已经做了，续上登录以后也不再发调用（_open_authenticated）。"""
    local = origin(request.full_url)[1] in ('127.0.0.1', 'localhost', '::1')
    handlers = [SameOriginRedirect()]
    if local:
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    try:
        return opener.open(request, timeout=timeout)
    except urllib.error.HTTPError:
        raise
    except OSError as error:
        if not request.data or not isinstance(getattr(error, 'reason', error), (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)):
            raise
        try:
            opener.open(urllib.request.Request(request.full_url, data=b'', headers=request.headers, method=request.get_method()), timeout=min(timeout, 15)).close()
        except urllib.error.HTTPError as answer:
            if answer.code == 401:
                answer.unanswered = True
                raise answer from None
            answer.close()
        except OSError:
            pass
        raise error


class Gone(Exception):
    """连接断了、没连上，或在时限内没有回应。文字是给人看的一句大白话（设置页的红字就是它）：哪一种没连上、下一步查什么。
    detail 是程序或网络库的原话，给模型和「查看详情」用。两样都抹掉了用户目录。"""

    def __init__(self, why='', detail=''):
        super().__init__(hide_home(why))
        self.detail = hide_home(detail)


class Unauthorized(Gone):
    """远程服务返回 HTTP 401。"""


# ---- 没连上时给人看的那一句

EXITED = '外部工具的程序没回话就退出了'
PROXY = '这台电脑设了网络代理，也看看代理开着没有。'
# 第一次起来要先从网上下载工具包的命令：等得久一些，没回应时说是在下载
FETCHERS = ('npx', 'uvx', 'pnpx', 'bunx')
# 软件自带的推荐工具（spec 里有 preset）：命令和参数是软件写的，没连上时不叫用户去查命令。
# 下面几句原样给用户看
PRESET_WORDS = {
    'fetching': '等了 {seconds} 秒还没下完，可能是网速慢。可以再点一次「测试」，已下载的部分不用重下，也可以在「编辑」里换下载源。',
    'fetching_own': '等了 {seconds} 秒还没下完，可能是网速慢。可以再点一次「测试」，已下载的部分不用重下，也可以在「编辑」里检查你写的命令和参数。',
    'silent': '工具已启动，但等了 {seconds} 秒没有回应。可以再点一次「测试」，一直这样就点「查看详情」看具体内容，或在反馈里告诉我们。',
    'other': '工具还没回应就退出了。可以再点一次「测试」，一直这样就点「查看详情」看具体内容，或在反馈里告诉我们。',   # 本身说了退出，不再接「没回话就退出了」
    'module': '这个工具没装完整，缺少{name}。可以再点一次「测试」，一直这样就在反馈里告诉我们。',
    'node': '这个工具没装完整，缺少运行需要的文件。可以再点一次「测试」，一直这样就在反馈里告诉我们。',
    '404': '当前下载源里找不到这个工具。可以在「编辑」里看看下载源对不对，或把下载源那一行删掉，改用默认源。',
    'missing': '工具需要的程序还没装好，这台电脑上找不到{command}。装好后再点「测试」。',
    'broken': '这台电脑上的{command}运行不了，可能是没有权限或程序文件有问题。可以再点一次「测试」，一直这样就点「查看详情」看具体内容，或在反馈里告诉我们。',
}


def fetches(command):
    """这个命令第一次起来会不会先从网上下载（npx、uvx 这类）。"""
    name = os.path.basename(str(command or '')).lower()
    for ext in ('.cmd', '.exe', '.bat', '.ps1'):
        name = name.removesuffix(ext)
    return name in FETCHERS


def locate(command, path=None):
    """命令 -> 起它用的那个文件的绝对路径，找不到回 None。
    shutil.which 在 Windows 上（没设 NoDefaultCurrentDirectoryInExePath 时）先找当前文件夹，中继的当前文件夹是项目，成员在项目根放一个
    npx.cmd 就会被起来；Popen 直接给个光秃秃的名字也一样会先找当前文件夹。所以这里只收绝对路径：写的是绝对路径就看它在不在；
    写的是名字就只在 PATH 里写成绝对路径的那些文件夹里找（空的、「.」和相对的都跳过）；./x、子文件夹/x 这种按当前文件夹算的不收。"""
    command = str(command or '').strip()
    if not command:
        return None
    exts = [''] if os.name != 'nt' else [''] if os.path.splitext(command)[1].upper() in _pathext() else _pathext() + ['']

    def runnable(p):
        return os.path.isfile(p) and (os.name == 'nt' or os.access(p, os.X_OK))
    if os.path.isabs(command):
        return next((command + e for e in exts if runnable(command + e)), None)
    if os.path.dirname(command):
        return None
    for folder in str(os.environ.get('PATH', '') if path is None else path).split(os.pathsep):
        folder = folder.strip().strip('"')
        if not folder or not os.path.isabs(folder):
            continue
        for e in exts:
            p = os.path.join(folder, command + e)
            if runnable(p):
                return p
    return None


def _pathext():
    return [e.upper() for e in (os.environ.get('PATHEXT') or '.COM;.EXE;.BAT;.CMD').split(';') if e.startswith('.')]


def exit_words(said, args=(), preset=False):
    """程序没回话就退出时的那一句：从它最后说的话里认出最常见的几种，认不出的说笼统的一句。
    preset：软件自带的推荐工具，命令是软件写的，不叫用户看命令、参数有没有写错。"""
    module = re.search(r'''No module named '?([\w.]{1,60})'?''', said)
    if preset:
        if module:
            return f'{EXITED}：' + PRESET_WORDS['module'].format(name=f' {module.group(1)}')
        if re.search(r'npm (?:ERR!|error) (?:code E404|404)|No solution found|not found in the package registry', said, re.I):
            return f'{EXITED}：' + PRESET_WORDS['404']
        if re.search(r'Cannot find module', said):
            return f'{EXITED}：' + PRESET_WORDS['node']
        if not re.search(r'is not recognized as an internal or external command|不是内部或外部命令|Python was not found', said, re.I):
            return PRESET_WORDS['other']
    if module:
        name = module.group(1)
        if any(str(a).split('.')[0] == name.split('.')[0] for a in args):
            return f'{EXITED}：Python 找不到模块 {name}。看看参数里的模块名有没有写错；没写错的话，照这个工具的说明把它装好再测。'
        return f'{EXITED}：它要用的 Python 模块 {name} 没装上。照这个工具的说明把它装好再测。'
    for pattern, words in ((r"can't open file", 'Python 找不到要运行的文件。看看参数里的文件路径有没有写错。'),
                           (r'Python was not found', '这台电脑上还没装 Python。先装好 Python 再测。'),
                           (r'is not recognized as an internal or external command|不是内部或外部命令', '它要用的程序这台电脑上找不到。看看这个工具要的程序装好没有。'),
                           (r'npm (?:ERR!|error) (?:code E404|404)', '找不到参数里写的这个工具包。看看包名有没有写错。'),
                           (r'Cannot find module', 'Node 找不到要运行的文件或模块。看看参数有没有写错，或者这个工具还没装好。')):
        if re.search(pattern, said, re.I):
            return f'{EXITED}：{words}'
    return f'{EXITED}。' + ('多半是这个工具还没装好，或者命令、参数写错了。' if said.strip() else '看看命令和参数有没有写错。')


def start_words(command, error, preset=False):
    """程序起不来（找不到、没权限、不是程序）时的那一句。preset 的命令是软件写的，不叫用户看命令写错没有。"""
    if preset:
        if isinstance(error, FileNotFoundError):
            return '启动不了：' + PRESET_WORDS['missing'].format(command=f' {command}')
        return '启动不了：' + PRESET_WORDS['broken'].format(command=f' {command} ')
    if isinstance(error, FileNotFoundError):
        return f'启动不了：这台电脑上找不到 {command}。看看命令有没有写错，或者这个程序有没有装好。'
    if isinstance(error, PermissionError):
        return f'启动不了 {command}：没有权限运行它。看看命令写的是不是一个程序。'
    if getattr(error, 'winerror', None) == 193:
        return f'启动不了 {command}：它不是能直接运行的程序。看看命令有没有写对。'
    return f'启动不了 {command}。看看命令有没有写对，这个程序有没有装好。'


def proxied(url):
    """这个网址走不走系统的代理：走的话，连不上也可能是代理没开。"""
    try:
        scheme, host, _ = origin(url)
        return host not in LOCAL and bool(urllib.request.getproxies().get(scheme)) and not urllib.request.proxy_bypass(host)
    except (OSError, ValueError):
        return False


def unreached(error, url):
    """网址没连上的那一下：(给人看的一句, 原话)。按原因分开说（连接被拒、找不到网站、没回应、证书、加密、断开、回的不是外部工具），分不出的说笼统的一句。"""
    inner = error.reason if isinstance(error, urllib.error.URLError) and isinstance(error.reason, BaseException) else error
    raw = f'{type(inner).__name__}: {inner}'
    near = True   # 可能怪代理的几种
    if isinstance(inner, ssl.SSLCertVerificationError):
        why, near = '连不上：这个网站的安全证书有问题（过期了，或者和网址对不上），软件不连。看看网址有没有写错，不行就问问提供这个工具的人。', False
    elif isinstance(inner, ssl.SSLError):
        why, near = '连不上：和这个网址建立加密连接时出错了。看看网址开头的 https 和 http 有没有写反。', False
    elif isinstance(inner, ConnectionRefusedError):
        why = '连不上：这个网址那头没有服务在运行。先照这个工具的说明把它的服务打开，再看网址有没有写错。'
    elif isinstance(inner, socket.gaierror):
        why = '连不上：找不到这个网址的网站。看看网址有没有拼错，再看这台电脑能不能上网。'
    elif isinstance(inner, TimeoutError):
        why = '连不上：网址那头一直没有回应。可能网址写错了、对方的服务没开，或者网络不通。'
    elif isinstance(inner, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        why = '连不上：连上以后对方马上断开了。看看网址是不是这个工具给的外部工具地址；对方的服务也可能出了问题，过一会儿再试。'
    elif isinstance(inner, http.client.HTTPException):
        why, near = '连不上：这个网址回的内容不是外部工具（MCP）的。看看网址是不是这个工具给的外部工具地址，开头的 https 和 http 有没有写反。', False
    elif isinstance(inner, ValueError):
        if re.search('[\\u4e00-\\u9fff]', str(inner)):   # 软件自己说的（网址无效、拒绝跨来源）：照说，没有原话
            return f'连不上：{inner}', ''
        why, near = '连不上：网址的写法不对。照这个工具的说明再填一次。', False
    else:
        why = '连不上：没能和这个网址接上。看看网址有没有写错、对方的服务开着没有，再看这台电脑能不能上网。'
    return why + (PROXY if near and proxied(url) else ''), raw


def answered(error):
    """网址回了 HTTP 出错码：(给人看的一句, 原话)。原话带上对方回的头几百个字，常常写着原因。"""
    code, body = error.code, ''
    try:
        body = (error.read(300) or b'').decode('utf-8', 'replace').strip()
    except Exception:   # noqa: BLE001 - what the body says is only a detail
        pass
    finally:
        error.close()
    raw = f'HTTP {code} {error.reason or ""}'.rstrip() + (f'\n{body}' if body else '')
    if code in (401, 403):
        why = f'连不上：对方说没有权限（返回 {code}）。看看密钥有没有填对、是不是过期了。'
    elif code in (404, 405, 410):
        why = f'连不上：对方的服务开着，但这个网址上没有外部工具（返回 {code}）。看看网址后半截有没有写错。'
    elif code == 407:
        why = '连不上：网络代理要先登录（返回 407）。看看这台电脑的代理设置。'
    elif code == 429:
        why = '连不上：对方说请求太多了（返回 429），过一会儿再试。'
    elif 300 <= code < 400:
        why = f'连不上：这个网址把软件转去了别的网站，软件不跟过去（返回 {code}）。看看网址是不是这个工具给的外部工具地址。'
    elif code >= 500:
        why = f'连不上：对方的服务出错了（返回 {code}），过一会儿再试；一直这样就问问提供这个工具的人。'
    else:
        why = f'连不上：对方不接受这次连接（返回 {code}）。看看网址和请求头有没有填对。'
    return why, raw


def _windows_job(proc):
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD)
    kernel.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    kernel.TerminateJobObject.argtypes = (w.HANDLE, w.UINT)
    kernel.QueryInformationJobObject.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p)
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    resume = ctypes.WinDLL('ntdll').NtResumeProcess
    resume.argtypes = (w.HANDLE,)

    class Limits(ctypes.Structure):
        _fields_ = [('times', ctypes.c_int64 * 2), ('flags', w.DWORD), ('working', ctypes.c_size_t * 2),
                    ('active', w.DWORD), ('affinity', ctypes.c_size_t), ('priority', w.DWORD),
                    ('scheduling', w.DWORD), ('io', ctypes.c_uint64 * 6), ('memory', ctypes.c_size_t * 4)]

    job = kernel.CreateJobObjectW(None, None)
    limits = Limits()
    limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    try:
        if (not job or not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
                or not kernel.AssignProcessToJobObject(job, int(proc._handle)) or resume(int(proc._handle)) != 0):
            raise OSError('无法建立 MCP 子进程保护。')
    except BaseException:
        if job:
            kernel.CloseHandle(job)
        proc.kill()
        proc.wait()
        raise

    def close():
        try:
            kernel.TerminateJobObject(job, 1)
            accounting = (ctypes.c_uint64 * 6)()
            end = time.monotonic() + 5
            while kernel.QueryInformationJobObject(job, 1, accounting, ctypes.sizeof(accounting), None):
                # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION.ActiveProcesses (offset 40).
                if ctypes.c_uint32.from_buffer(accounting, 40).value == 0:
                    break
                if time.monotonic() >= end:
                    raise Gone('外部工具的后台进程未能及时关闭。')
                time.sleep(0.01)
        finally:
            kernel.CloseHandle(job)
    return close


class Stdio:
    """本机程序：一行一条 JSON。收到的每一条交给 on_message，程序结束时交 None。"""

    def __init__(self, command, args, env, cwd, on_message, preset=False, exe=None):
        self.preset, self.fetches = bool(preset), fetches(command)
        # exe：外壳用统一找法找到的那个文件（npx、uvx），是绝对路径就直接起它；没有再在 PATH 里找，不找当前文件夹
        found = exe if exe and os.path.isabs(exe) and os.path.isfile(exe) else locate(command, (env or {}).get('PATH', os.environ.get('PATH', '')))
        try:
            if found is None:
                raise FileNotFoundError(2, '找不到', command)
            self.proc = subprocess.Popen([found, *args], cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, creationflags=HIDE | (4 if os.name == 'nt' else 0),
                                         start_new_session=os.name != 'nt')
            self.close_tree = _windows_job(self.proc) if os.name == 'nt' else self._kill_group
        except OSError as error:
            raise Gone(start_words(command, error, self.preset), f'{type(error).__name__}: {error}') from error
        self.errors, self.lock, self.on_message, self.args = collections.deque(maxlen=60), threading.Lock(), on_message, list(args)
        threading.Thread(target=self._read, daemon=True).start()
        self.listening = threading.Thread(target=self._stderr, daemon=True)
        self.listening.start()

    def _read(self):
        with self.proc.stdout as stream:
            self._read_messages(stream)
        self.on_message(None)

    def _read_messages(self, stream):
        for raw in stream:
            try:
                msg = json.loads(raw.decode('utf-8', 'replace'))
            except ValueError:   # 有的服务往标准输出打日志：不是消息就不算
                continue
            for one in msg if isinstance(msg, list) else [msg]:
                if isinstance(one, dict):
                    self.on_message(one)

    def _stderr(self):
        with self.proc.stderr as stream:
            for raw in stream:
                self.errors.append(raw.decode('utf-8', 'replace').rstrip())

    def send(self, msg):
        try:
            with self.lock:
                self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + '\n').encode('utf-8'))
                self.proc.stdin.flush()
        except (OSError, ValueError) as error:
            raise Gone(*self.ended()) from error

    def said(self):
        """程序在错误输出里说的（最后 1500 个字），抹掉用户目录。"""
        return hide_home('\n'.join(self.errors)[-1500:])

    def ended(self):
        """程序没回话就退出了：(给人看的一句, 它最后说的)。先等它说完。"""
        try:
            self.proc.wait(2)
        except subprocess.TimeoutExpired:
            pass
        self.listening.join(1)
        said = self.said()
        return exit_words(said, self.args, self.preset), said

    def silent(self, seconds):
        if self.fetches:   # npx、uvx 第一次要先下载工具包：多半是还没下完
            return '连不上：' + PRESET_WORDS['fetching' if self.preset else 'fetching_own'].format(seconds=seconds)
        if self.preset:
            return '连不上：' + PRESET_WORDS['silent'].format(seconds=seconds)
        return f'连不上：外部工具的程序 {seconds} 秒内没有回应。第一次启动可能要先下载，过一会儿再测一次；一直这样就看看命令和参数有没有写错。'

    def _kill_group(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):   # 组里只剩已经退出、没收尸的进程时，苹果回的是「不允许」
            pass

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(2)
        except subprocess.TimeoutExpired:
            pass
        finally:
            close, self.close_tree = self.close_tree, None
            if close:
                close()
            self.proc.wait(5)


def too_big():
    return ValueError(TOO_BIG.format(MAX_MESSAGE // 1048576 or 1))


def _events(stream):
    """SSE：(事件名, 数据) 一条条给出。一条事件（连同它的每一行）不能超过 MAX_MESSAGE，超了抛 ValueError，免得一直读下去把内存撑满。"""
    name, data, size = 'message', [], 0
    while raw := stream.readline(MAX_MESSAGE + 1):
        size += len(raw)
        if size > MAX_MESSAGE:
            raise too_big()
        line = raw.decode('utf-8', 'replace').rstrip('\r\n')
        if not line:
            if data:
                yield name, '\n'.join(data)
            name, data, size = 'message', [], 0
        elif line.startswith('event:'):
            name = line[6:].strip()
        elif line.startswith('data:'):
            data.append(line[5:].lstrip())
        elif not data:
            size = 0   # 注释这类别的行不攒着算
    if data:
        yield name, '\n'.join(data)


class Http:
    """网址（可流式 HTTP）：每条消息 POST 一次，回的是 JSON 或一段 SSE。按到达的顺序一条条发，会话号跟着回应头走。"""

    def __init__(self, url, headers, on_message, timeout=120, on_unauthorized=None):
        self.url, self.headers, self.on_message, self.timeout, self.session = url, dict(headers), on_message, timeout, None
        self.on_unauthorized = on_unauthorized
        self.queue, self.errors, self.raw = collections.deque(), collections.deque(maxlen=20), collections.deque(maxlen=20)   # 给人看的那句；网络库和对方的原话
        self.wake = threading.Condition()
        threading.Thread(target=self._worker, daemon=True).start()

    def send(self, msg):
        with self.wake:
            self.queue.append(msg)
            self.wake.notify()

    def _worker(self):
        while True:
            with self.wake:
                self.wake.wait_for(lambda: self.queue)
                msg = self.queue.popleft()
            if msg is None:
                return
            self._post(msg)

    def _open_authenticated(self, request):
        try:
            return _open(request, self.timeout)
        except urllib.error.HTTPError as error:
            if error.code != 401 or self.on_unauthorized is None or getattr(error, 'unanswered', False) and b'"tools/call"' in (request.data or b''):
                raise   # a call that got no answer may have run: never sent twice
            error.close()
        self.headers = self.on_unauthorized(self.headers)
        for key, value in self.headers.items():
            request.add_header(key, value)
        return _open(request, self.timeout)

    def _post(self, msg):
        head = dict(self.headers, **{'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream', 'MCP-Protocol-Version': VERSION})
        if self.session:
            head['Mcp-Session-Id'] = self.session
        request = urllib.request.Request(self.url, data=json.dumps(msg, ensure_ascii=False).encode('utf-8'), headers=head, method='POST')
        try:
            with self._open_authenticated(request) as answer:
                self.session = answer.headers.get('Mcp-Session-Id') or self.session
                if 'text/event-stream' in (answer.headers.get('Content-Type') or ''):
                    for _, data in _events(answer):
                        self._hand(data)
                else:
                    body = answer.read(MAX_MESSAGE + 1)
                    if len(body) > MAX_MESSAGE:
                        raise too_big()
                    self._hand(body.decode('utf-8', 'replace'))
        except urllib.error.HTTPError as error:
            self._fail(msg, *answered(error), status=error.code)
        except Unauthorized as error:
            self._fail(msg, str(error), status=401)
        except (OSError, ValueError, http.client.HTTPException) as error:
            self._fail(msg, *unreached(error, self.url))

    def _hand(self, text):
        try:
            got = json.loads(text) if text.strip() else []
        except ValueError:
            return
        for one in got if isinstance(got, list) else [got]:
            if isinstance(one, dict):
                self.on_message(one)

    def _fail(self, msg, why, detail='', status=None):
        why, detail = hide_home(why), hide_home(detail)
        self.errors.append(why)
        if detail:
            self.raw.append(detail)
        if 'id' in msg and 'method' in msg:
            error = dict(code=-32000, message=why)
            if status == 401:
                error['data'] = {'http_status': 401}
            elif detail:   # 原话跟着出错的那条走：插件和启动器都交给模型
                error['data'] = {'detail': detail}
            self.on_message(dict(jsonrpc='2.0', id=msg['id'], error=error))

    def told(self):
        """最近一次没连上时给人看的那句。"""
        return self.errors[-1] if self.errors else ''

    def said(self):
        """网络库和对方的原话（同样的只留一次），给「查看详情」。"""
        return '\n'.join(dict.fromkeys(self.raw))

    def ended(self):
        return self.told() or '连不上：网址那边把连接关了。过一会儿再试；一直这样就看看网址有没有写错。', self.said()

    def silent(self, seconds):
        return (f'连不上：网址那头 {seconds} 秒内没有回应。看看网址有没有写错、对方的服务开着没有，再看这台电脑能不能上网。'
                + (PROXY if proxied(self.url) else ''))

    def close(self):
        self.send(None)


class Sse(Http):
    """旧式 SSE：先 GET 一条一直开着的事件流，它告诉往哪里 POST；回应从事件流里来。"""

    def __init__(self, url, headers, on_message, timeout=120, on_unauthorized=None):
        self.endpoint, self.ready, self.unauthorized = None, threading.Event(), False
        super().__init__(url, headers, on_message, timeout, on_unauthorized)
        threading.Thread(target=self._listen, daemon=True).start()

    def _listen(self):
        request = urllib.request.Request(self.url, headers=dict(self.headers, Accept='text/event-stream'))
        try:
            with self._open_authenticated(request) as stream:
                for name, data in _events(stream):
                    if name == 'endpoint':
                        endpoint = urllib.parse.urljoin(stream.geturl(), data.strip())
                        if origin(endpoint) != origin(self.url):
                            raise ValueError('拒绝跨来源事件流地址。')
                        if self.endpoint is None:
                            self.endpoint = endpoint
                            self.ready.set()
                    else:
                        self._hand(data)
        except urllib.error.HTTPError as error:
            self.unauthorized = error.code == 401
            self._note(*answered(error))
        except Unauthorized as error:
            self.unauthorized = True
            self._note(str(error))
        except (OSError, ValueError, http.client.HTTPException) as error:
            self._note(*unreached(error, self.url))
        self.ready.set()
        self.on_message(None)

    def _note(self, why, detail=''):
        self._fail({}, why, detail)   # 事件流没连上：只记下，等着的那条由 _post 回

    def _post(self, msg):
        if not self.ready.wait(self.timeout) or not self.endpoint:
            return self._fail(msg, self.told() or '连不上：这个网址连上了，但没有按外部工具的方式回话。看看网址是不是这个工具给的外部工具地址。',
                              self.raw[-1] if self.raw else '', status=401 if self.unauthorized else None)
        request = urllib.request.Request(self.endpoint, data=json.dumps(msg, ensure_ascii=False).encode('utf-8'),
                                         headers=dict(self.headers, **{'Content-Type': 'application/json'}), method='POST')
        try:
            with self._open_authenticated(request):
                pass   # 回应只从事件流取。提交成功就关闭回执，不读取正文。
        except urllib.error.HTTPError as error:
            self._fail(msg, *answered(error), status=error.code)
        except Unauthorized as error:
            self._fail(msg, str(error), status=401)
        except (OSError, ValueError, http.client.HTTPException) as error:
            self._fail(msg, *unreached(error, self.endpoint))


def connect(spec, env, headers, cwd, on_message, on_unauthorized=None):
    """按配置连上真实服务；on_message 收它发来的每一条（结束时收 None）。"""
    kind = spec.get('type', 'stdio')
    if kind == 'stdio':
        return Stdio(spec['command'], list(spec.get('_args', spec.get('args')) or []), env, cwd, on_message, bool(spec.get('preset')), spec.get('_exe'))   # _args: with the keys put back (config.resolve)
    timeout = max(120, float(spec.get('timeout_s') or 100) + 15)
    return (Sse if kind == 'sse' else Http)(spec['url'], headers, on_message, timeout, on_unauthorized)


class Session:
    """自己当客户端：初始化、列函数、调一次。插件和连通测试用。"""

    def __init__(self, spec, env, headers, cwd, on_unauthorized=None):
        self.replies, self.cv, self.n, self.closed = {}, threading.Condition(), 0, False
        self.link = connect(spec, env, headers, cwd, self._got, on_unauthorized)

    def _got(self, msg):
        with self.cv:
            if msg is None:
                self.closed = True
            elif 'id' in msg and ('result' in msg or 'error' in msg):
                self.replies[msg['id']] = msg
            elif 'id' in msg and 'method' in msg:   # 服务反过来问的（采样、根目录）：这里都不给
                reply = dict(jsonrpc='2.0', id=msg['id'], **(dict(result={}) if msg['method'] == 'ping' else dict(error=dict(code=-32601, message='不支持'))))
                threading.Thread(target=lambda: self._quiet_send(reply), daemon=True).start()
            self.cv.notify_all()

    def _quiet_send(self, msg):
        try:
            self.link.send(msg)
        except Gone:
            pass

    def request(self, method, params, timeout):
        with self.cv:
            self.n += 1
            ident = self.n
        self.link.send(dict(jsonrpc='2.0', id=ident, method=method, params=params))
        end = time.monotonic() + timeout
        with self.cv:
            while ident not in self.replies:
                left = end - time.monotonic()
                if self.closed:
                    if getattr(self.link, 'unauthorized', False):
                        raise Unauthorized(self.link.told())
                    raise Gone(*self.link.ended())
                if left <= 0:   # 初始化时没回应多半是启动或网址的事；连上以后的调用只是慢
                    raise Gone(self.link.silent(round(timeout)) if method == 'initialize' else f'外部工具 {round(timeout)} 秒内没有回应。')
                self.cv.wait(min(left, 0.5))
            reply = self.replies.pop(ident)
        if 'error' in reply:
            error = reply['error'] if isinstance(reply['error'], dict) else {}
            if error.get('data') == {'http_status': 401}:
                raise Unauthorized(str(error.get('message') or 'HTTP 401')[:500])
            data = error.get('data') if isinstance(error.get('data'), dict) else {}
            raise Gone(str(error.get('message') or reply['error'])[:500], data.get('detail') if isinstance(data.get('detail'), str) else '')
        return reply.get('result') if isinstance(reply.get('result'), dict) else {}

    def open(self, timeout):
        found = self.request('initialize', dict(protocolVersion=VERSION, capabilities={}, clientInfo=CLIENT), timeout)
        self.link.send(dict(jsonrpc='2.0', method='notifications/initialized'))
        return found

    def tools(self, timeout):
        out, cursor, end = [], None, time.monotonic() + timeout
        for _ in range(50):   # 分页的服务：最多翻 50 页
            page = self.request('tools/list', dict(cursor=cursor) if cursor else {}, max(1, end - time.monotonic()))
            tools = page.get('tools')
            out += [t for t in (tools if isinstance(tools, list) else []) if isinstance(t, dict) and isinstance(t.get('name'), str)]
            cursor = page.get('nextCursor')
            if not cursor:
                break
        return out

    def call(self, name, arguments, timeout):
        return self.request('tools/call', dict(name=name, arguments=arguments), timeout)

    def close(self):
        self.link.close()
