"""配音插件的网络和排队：同一个账号同一时刻只发一条请求（跨进程文件锁），失败按间隔重试。只用标准库。"""
import contextlib
import hashlib
import os
import socket
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPException   # 不能写成 http.client：下面的函数 http 会盖住模块名，except 那一行自己就抛 AttributeError
from pathlib import Path

try:
    import msvcrt
except ImportError:      # 不是 Windows
    msvcrt = None
    import fcntl

OFFICIAL = ('elevenlabs.io', 'minimax.io', 'minimaxi.com')
MAX_AUDIO = 256 * 1024 * 1024   # 一句话的声音不会比这大；回得更大的不收，免得把内存撑满
TRIES = 3            # 一条请求最多试几次
WAIT = 3.0           # 第 n 次失败后等 n × WAIT 秒再试
LOCK_WAIT = 900.0    # 等别人用完账号最多等多少秒
RETRY_CODES = (408, 425, 429, 500, 502, 503, 504)
MAYBE_DONE = (502, 504)   # 网关等不及了，后面的服务可能已经出了声、扣了字符
PAID_NOTE = '这一下服务商可能已经做了、扣了字符，为了不重复花钱没有重发'
KEY_FILE = Path('插件密钥')


class Bad(Exception):
    """要原样告诉成员的错误（缺什么、下一步怎么办）。"""


class Fail(Exception):
    """一次请求失败。retry 为真时值得再试。"""
    def __init__(self, message, retry=False):
        super().__init__(message)
        self.retry = retry


def sleep(seconds):
    """测试把它换掉。"""
    time.sleep(seconds)


def key_text(path):
    """A key file the user wrote, as text: UTF-8 with or without a BOM, or UTF-16 with its BOM, which PowerShell's `echo … > file` writes
    (that one threw a bare UnicodeDecodeError). Bad, said plainly, for anything else."""
    raw = path.read_bytes()
    try:
        return raw.decode('utf-16') if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        if sys.platform == 'darwin':
            at = f'~/Library/Application Support/小薇/{path.parent.name}/{path.name}'   # 用户文件夹在苹果上的位置（core/onmac.py）
            raise Bad(f'密钥文件 {at} 读不出来（编码不对，或存成了带格式的文档）。这个位置在访达里平时看不见，请用户在访达里按 Shift（⇧）+ Command（⌘）+ G，把路径粘进去按回车找到它，用「文本编辑」打开。如果顶部菜单「格式」里有「制作纯文本」就先点一下，清空内容后把密钥重新粘贴进去；再点顶部菜单「文件」，按住 Option（⌥）就会出现「存储为…」，点它，把「纯文本编码」选成「Unicode (UTF-8)」，存储并替换原文件，再试一次。') from None
        raise Bad(f'用户文件夹里的 {path.parent.name}/{path.name} 不是能读的文字（编码不对）。请用户用记事本打开它，'
                  '把密钥重新粘贴进去，另存时编码选 UTF-8，再试一次。') from None


def read_key(user_dir, file_name, who):
    if not user_dir:
        raise Bad('不知道用户文件夹在哪（没有 CREATOR_USER_DIR），找不到密钥。请从软件里打开项目再用。')
    path = Path(user_dir) / KEY_FILE / file_name
    try:
        lines = key_text(path).strip().splitlines() if path.is_file() else []
    except OSError:
        lines = []
    if not lines or not lines[0].strip():
        raise Bad(f'还没有 {who} 的密钥。请用户在 {who} 账号里生成 API Key，写进用户文件夹的 插件密钥/{file_name}（只写一行）。')
    return lines[0].strip()


def host_ok(url, official):
    """http 只许本机（主机名必须正好是 127.0.0.1、localhost 或 ::1，localhost.evil.com 不算）；https 只许官方域名及其子域名。"""
    try:
        parts = urllib.parse.urlsplit(url)
        host = (parts.hostname or '').lower()
    except ValueError:
        return False
    if parts.scheme == 'http':
        return host in ('127.0.0.1', 'localhost', '::1')
    return parts.scheme == 'https' and any(host == d or host.endswith('.' + d) for d in official)


def base_url(env_name, default):
    """服务地址。环境变量只用于测试和换区域；不是本机地址就必须是 https，免得密钥明文出门。"""
    url = os.environ.get(env_name, '').strip().rstrip('/') or default
    if not host_ok(url, OFFICIAL):
        raise Bad(f'{env_name} 只能是服务商官方的 https 地址或本机地址。')
    return url


class _Redirect(urllib.request.HTTPRedirectHandler):
    """跳转只许到服务商自己的地址（或本机），而且换了主机就不带密钥：urllib 默认把请求头（xi-api-key、Authorization）原样带到跳转的新地址去，
    服务商的接口万一被指到别处，密钥就跟着出门了。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not host_ok(newurl, OFFICIAL):
            return None   # 不跟，调用的人看到的是这个跳转状态码的错误
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            for name in [n for n in new.headers if n.lower() in ('authorization', 'xi-api-key')]:
                del new.headers[name]
        return new


opener = urllib.request.build_opener(_Redirect)


def never_sent(error):
    """连接根本没建起来（对方拒绝、找不到主机）：请求没发出去，重试不会重复花钱。"""
    reason = getattr(error, 'reason', error)
    return isinstance(reason, (ConnectionRefusedError, socket.gaierror))


def http(method, url, headers, body=None, timeout=180, paid=False):
    """发一条请求，回字节。错误话里不带地址和请求头，免得带出密钥。
    paid：这一下要花钱（合成）。发出去以后没拿到回话（断了、超时、网关 502/504），服务商可能已经做了，不算可重试，免得一句扣几遍。"""
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with opener.open(request, timeout=timeout) as answer:
            data = answer.read(MAX_AUDIO + 1)
            if len(data) > MAX_AUDIO:
                raise Fail('服务商回的声音大得不像一句话，不收。', False)
            return data
    except urllib.error.HTTPError as error:
        try:
            text = error.read(300).decode('utf-8', 'replace').strip()
        except OSError:
            text = ''
        if error.code in (401, 403):
            raise Bad('服务商不认这个密钥（401/403）。请用户检查 插件密钥 里的密钥是否对、是否有这项权限。')
        if paid and error.code in MAYBE_DONE:
            raise Fail(f'服务商回了错误 {error.code}：{text}。{PAID_NOTE}，稍后再跑同一条命令', False)
        raise Fail(f'服务商回了错误 {error.code}：{text}', error.code in RETRY_CODES)
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, HTTPException, ValueError) as error:   # 回到一半断了、回的不是 HTTP、地址里有控制字符，也是这一句
        said = f'连不上服务商（{getattr(error, "reason", None) or type(error).__name__}）'
        if paid and not never_sent(error) and not isinstance(error, ValueError):
            raise Fail(f'{said}，请求发出去以后没拿到回话。{PAID_NOTE}，稍后再跑同一条命令', False)
        raise Fail(said, True)


@contextlib.contextmanager
def account_lock(name, key):
    """同一个账号（按密钥取指纹，不记密钥）一次只让一个进程发请求。拿不到就排队等。"""
    folder = Path(os.environ.get('CREATOR_VOICE_LOCK_DIR') or Path(tempfile.gettempdir()) / 'creator-voice-locks')
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{name}-{hashlib.sha256(key.encode()).hexdigest()[:16]}.lock'
    with open(path, 'a+b') as handle:
        if not path.stat().st_size:
            handle.write(b'0')
            handle.flush()
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            try:
                handle.seek(0)
                if msvcrt:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise Bad('等了很久，同一个账号的别的请求一直没结束，这次没发。稍后再试，或检查有没有卡住的配音进程。')
                time.sleep(0.05)
        try:
            yield
        finally:
            handle.seek(0)
            if msvcrt:
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def call(name, key, action):
    """在账号锁里跑 action()；Fail 且可重试就等一会再来（等的时候不占锁），超过次数照实说。"""
    for attempt in range(1, TRIES + 1):
        try:
            with account_lock(name, key):
                return action()
        except Fail as error:
            if not error.retry:
                raise Bad(str(error))
            if attempt == TRIES:
                raise Bad(f'试了 {TRIES} 次都没成功，已停下：{error}。稍后再试，或请用户查服务商状态和额度。')
            sleep(WAIT * attempt)
