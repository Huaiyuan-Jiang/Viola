"""飞书开放平台的网络层：取令牌、令牌过期自动重取一次、JSON 和分段表单请求。只用标准库，令牌只放内存。"""
import http.client
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

REAL = 'https://open.feishu.cn/open-apis'
OFFICIAL = ('feishu.cn', 'larksuite.com', 'larkoffice.com')
KEY_FILE = Path('插件密钥') / 'feishu'
MAX_BODY = 128 * 1024 * 1024   # 飞书自己的下载上限是 100 MB；回得比这大的就不收，免得把内存撑满
EXPIRED = (99991663, 99991661, 99991668)   # 令牌无效或过期
HINTS = {
    99991672: '应用没开这项权限。照上面飞书给的权限名，请用户在开放平台的权限管理里开通并发布新版本。',
    99991679: '应用没开这项权限。请用户在开放平台的权限管理里开通并发布新版本。',
    230002: '机器人不在这个会话里，或者会话号写错了。请用户把机器人拉进群，再核对会话号。',
}


class Bad(Exception):
    """要原样告诉成员的错误（缺什么、下一步怎么办）。"""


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


def base_url():
    """环境变量只给测试和私有部署用；不是本机地址就必须是 https，免得令牌明文出门。"""
    url = os.environ.get('CREATOR_FEISHU_BASE', '').strip().rstrip('/') or REAL
    if not host_ok(url, OFFICIAL):
        raise Bad('CREATOR_FEISHU_BASE 只能是飞书官方的 https 地址或本机地址。')
    return url


class _Redirect(urllib.request.HTTPRedirectHandler):
    """跳转只许到飞书自己的地址（或本机），换了主机就不带 Authorization：urllib 默认把请求头原样带到跳转的新地址去，令牌就跟着出门了。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not host_ok(newurl, OFFICIAL):
            return None   # 不跟，调用的人看到的是这个跳转状态码的错误
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).netloc != urllib.parse.urlsplit(req.full_url).netloc:
            for name in [n for n in new.headers if n.lower() == 'authorization']:
                del new.headers[name]
        return new


opener = urllib.request.build_opener(_Redirect)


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


def read_credentials(user_dir):
    if not user_dir:
        raise Bad('不知道用户文件夹在哪（没有 CREATOR_USER_DIR），找不到飞书应用的凭据。请从软件里打开项目再用。')
    path = Path(user_dir) / KEY_FILE
    try:
        lines = [l.strip() for l in key_text(path).splitlines() if l.strip()] if path.is_file() else []
    except OSError:
        lines = []
    if len(lines) < 2:
        raise Bad('还没有配飞书应用的凭据。请用户在飞书开放平台建一个自建应用并开通机器人，把应用的 App ID 写在第一行、App Secret 写在第二行，'
                  f'存进用户文件夹的 {KEY_FILE.as_posix()}（只这两行）。')
    return lines[0], lines[1]


def multipart(fields, file=None):
    """file = (表单名, 文件名, 字节)。回 (内容类型, 字节)。"""
    boundary = '----creator' + uuid.uuid4().hex
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode('utf-8') for k, v in fields.items()]
    if file:
        name, filename, data = file
        quoted = urllib.parse.quote(filename)
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{quoted}"; filename*=UTF-8\'\'{quoted}\r\n'
                     'Content-Type: application/octet-stream\r\n\r\n'.encode('utf-8') + data + b'\r\n')
    parts.append(f'--{boundary}--\r\n'.encode())
    return f'multipart/form-data; boundary={boundary}', b''.join(parts)


class Client:
    def __init__(self, user_dir):
        self.user_dir = user_dir
        self._token = None

    def token(self):
        if self._token:
            return self._token
        app_id, secret = read_credentials(self.user_dir)
        answer = self._send('POST', '/auth/v3/tenant_access_token/internal', None, None, {'app_id': app_id, 'app_secret': secret}, None)
        token = answer.get('tenant_access_token')
        if not token:
            raise Bad('飞书没有给出令牌。请用户核对 App ID 和 App Secret 是不是同一个应用的。')
        self._token = token
        return token

    def _send(self, method, path, token, query, body, form):
        url = base_url() + path + ('?' + urllib.parse.urlencode(query) if query else '')
        headers = {}
        data = None
        if form:
            headers['Content-Type'], data = form
        elif body is not None:
            headers['Content-Type'] = 'application/json; charset=utf-8'
            data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        if token:
            headers['Authorization'] = 'Bearer ' + token
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with opener.open(request, timeout=600) as answer:
                return self._parse(self._body(answer), answer.headers)
        except urllib.error.HTTPError as error:
            try:
                return self._parse(self._body(error, 1 << 20), error.headers, error.code)
            except OSError:
                raise Bad(f'飞书回了错误 {error.code}。')
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, http.client.HTTPException) as error:   # 回到一半断了、回的不是 HTTP，也是这一句
            raise Bad(f'连不上飞书（{getattr(error, "reason", None) or type(error).__name__}）。检查网络后再试。')

    @staticmethod
    def _body(answer, limit=MAX_BODY):
        """The answer's bytes, no more than `limit` (an answer that says it is bigger, or turns out to be, is refused before it fills the memory)."""
        said = answer.headers.get('Content-Length', '')
        if said.isdigit() and int(said) > limit:
            raise Bad(f'飞书回的内容有 {int(said) / 1048576:.0f} MB，超过 {limit / 1048576:.0f} MB，不收。请用户直接从飞书里下载。')
        data = answer.read(limit + 1)
        if len(data) > limit:
            raise Bad(f'飞书回的内容超过 {limit / 1048576:.0f} MB，不收。请用户直接从飞书里下载。')
        return data

    @staticmethod
    def _parse(payload, headers, status=200):
        kind = headers.get('Content-Type', '')
        if 'json' not in kind:
            if status >= 300:   # 没跟的跳转（3xx）也是错误：不是约好要的内容
                raise Bad(f'飞书回了错误 {status}。')
            return {'_raw': payload, '_type': kind}
        try:
            got = json.loads(payload)
        except (ValueError, RecursionError):
            raise Bad(f'飞书回了读不懂的内容（{status}）。')
        if not isinstance(got, dict):   # 回了 null、数、列表：不是接口该回的样子
            raise Bad(f'飞书回了读不懂的内容（{status}）。')
        return got

    def call(self, method, path, query=None, body=None, form=None):
        """回 data 部分。令牌过期自动重取一次；其余错误翻成给成员的话。"""
        for attempt in (1, 2):
            answer = self._send(method, path, self.token(), query, body, form)
            if '_raw' in answer:
                return answer
            code = answer.get('code', 0)
            if code in EXPIRED and attempt == 1:
                self._token = None
                continue
            if code:
                hint = HINTS.get(code, '')
                raise Bad(f'飞书拒绝了这次请求（{code}）：{answer.get("msg", "")}。{hint}'.rstrip())
            data = answer.get('data') or {}
            if not isinstance(data, dict):
                raise Bad('飞书回了读不懂的内容（data 不是对象）。')
            return data
