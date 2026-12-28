"""直链文件（图片、视频、音频、压缩包的 http 地址）：能续传、有大小上限、查类型、不取本机和内网。

判断内网的办法：先把主机名解析出来，每个地址都得是公网地址才连；连的就是查过的那个地址，不再让系统重新解析一遍。
这台电脑开着代理时，域名会被解析成 198.18.0.0/15 这一段的假地址，真正的目的地由代理去解析。主机名解析到这一段时放行；
网址里直接写这一段的数字地址不放行；写成 localhost、没有点的内网名、.local 之类的名字也不放行（代理可能把它们也变成假地址）。"""
import hashlib
import http.client
import ipaddress
import json
import os
import re
import shutil
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .common import OUT, Bad, checked_folder, human_size, put_new, read_record, safe_url, sha256_of, write_record

FAKE_IP = ipaddress.ip_network('198.18.0.0/15')
NAT64 = ipaddress.ip_network('64:ff9b::/96')
LOCAL_SUFFIX = ('.localhost', '.local', '.internal', '.lan', '.home.arpa', '.intranet', '.corp', '.home', '.localdomain')
DEFAULT_MB, MOST_MB = 1024, 20480   # 一个文件默认最大 1 GB，用户明说才能加到 20 GB
KEEP_FREE = 2 << 30                 # 下完以后磁盘至少还剩这么多
READ_TIMEOUT = 20
PARTS = OUT + '/.fetch-续传'
AGENT = 'CreatorFetch/1.0 (personal video tool)'
DIRECT_EXT = {'jpg', 'jpeg', 'png', 'gif', 'webp', 'avif', 'heic', 'tif', 'tiff', 'mp4', 'mov', 'm4v', 'mkv', 'webm', 'avi', 'flv',
              'ts', 'mpg', 'mpeg', 'wmv', 'mp3', 'm4a', 'aac', 'wav', 'flac', 'ogg', 'opus', 'zip', '7z', 'rar', 'gz', 'tgz', 'tar'}
FAMILY = {**dict.fromkeys(('jpg', 'jpeg', 'png', 'gif', 'webp', 'avif', 'heic', 'tif', 'tiff'), 'image'),
          **dict.fromkeys(('mp4', 'mov', 'm4v', 'mkv', 'webm', 'avi', 'flv', 'ts', 'mpg', 'mpeg', 'wmv'), 'video'),
          **dict.fromkeys(('mp3', 'm4a', 'aac', 'wav', 'flac', 'ogg', 'opus'), 'audio'),
          **dict.fromkeys(('zip', '7z', 'rar', 'gz', 'tgz', 'tar'), 'archive')}
RESERVED = {'con', 'prn', 'aux', 'nul', *(f'com{i}' for i in range(1, 10)), *(f'lpt{i}' for i in range(1, 10))}
GENERIC = ('application/octet-stream', 'binary/octet-stream', 'application/download', 'application/force-download', 'application/x-download')
ARCHIVE_TYPES = ('application/zip', 'application/x-zip-compressed', 'application/x-7z-compressed', 'application/x-rar-compressed',
                 'application/vnd.rar', 'application/gzip', 'application/x-gzip', 'application/x-tar')
HUMAN = re.compile(r'cf-chl|just a moment|captcha|are you (a )?human|verify you are|attention required|人机验证|安全验证|请完成验证|滑动验证|geetest', re.I)
LOGIN = re.compile(r'type=["\']?password|sign in|log in|login|登录|登入|请先登录', re.I)


def resolve(host, port):
    """主机名对应的全部地址（字符串）。找不到时抛 OSError。测试把它换成假的。"""
    return sorted({info[4][0].split('%')[0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})


def dial(ip, port, timeout):
    """连到一个已经查过的地址。测试把它换成连本机的假站点。"""
    return socket.create_connection((ip, port), timeout)


def _literal(host):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    try:
        return ipaddress.ip_address(socket.inet_aton(host))   # 2130706433、127.1、0x7f.1 这些老写法
    except (OSError, ValueError):
        return None


def refused(ip, named):
    """这个地址不能连：不是公网地址。从主机名解析出来的 198.18.0.0/15 是代理的假地址，放行。"""
    ip = ipaddress.ip_address(ip)
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.version == 6 and ip in NAT64:
        ip = ipaddress.IPv4Address(ip.packed[-4:])
    if named and ip in FAKE_IP:
        return False
    return not ip.is_global or ip.is_multicast


def public_addresses(host, port):
    """host 解析出来的地址列表；有一个不是公网（或名字本身是内网名）就抛 Bad。"""
    name = host.strip('[]').rstrip('.').lower()
    literal = _literal(name)
    if literal is None and ('.' not in name or name == 'localhost' or name.endswith(LOCAL_SUFFIX)):
        raise Bad(f'这个网址指向本机或内网（{name}），不去取。要用的话请用户把文件下好放进 素材/。')
    try:
        addresses = [str(literal)] if literal is not None else resolve(name, port)
    except (OSError, UnicodeError):
        raise Bad(f'找不到这个网址的主机（{name}），可能写错了，或者这台电脑没联网。') from None
    if not addresses:
        raise Bad(f'找不到这个网址的主机（{name}）。')
    if any(refused(ip, literal is None) for ip in addresses):
        raise Bad(f'这个网址指向本机或内网地址（{name}），不去取。要用的话请用户把文件下好放进 素材/。')
    return addresses


HOST_NAME = re.compile(r'(?!.*\.\.)[\w-]+(\.[\w-]+)*|[0-9a-fA-F.]*:[0-9a-fA-F:.]*')   # 域名（含中文）、IPv4、IPv6（含 ::ffff:127.0.0.1 这种）


def check_url(url, lookup=True):
    """http(s)、有主机、没带账号密码、主机在公网上（lookup=False 时不解析，只查写法）。返回拆开的网址。"""
    if re.search(r'[\x00-\x20\x7f]', str(url).strip()):
        raise Bad('网址的写法不对（有空格或控制字符），请核对后再给。')
    parts = urlsplit(str(url).strip())
    if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
        raise Bad(f'只取 http 和 https 的网址，这个不行：{safe_url(url)[:120] or str(url)[:60]}')
    if parts.username or parts.password:
        raise Bad('网址里带了账号密码，不取（密码会留在记录里）。去掉账号密码；要登录的话照「要登录」那条办。')
    try:
        port = parts.port or (443 if parts.scheme.lower() == 'https' else 80)
    except ValueError:
        raise Bad('网址里的端口不对。') from None
    if not HOST_NAME.fullmatch(parts.hostname.rstrip('.')):   # 不解析的那两家也要是像样的主机名
        raise Bad(f'网址里的主机名写法不对：{safe_url(url)[:120]}')
    if lookup:
        public_addresses(parts.hostname, port)
    return parts


def _guarded(address, timeout=None, source_address=None):
    host, port = address
    last = None
    for ip in public_addresses(host, port):
        try:
            return dial(ip, port, timeout)
        except OSError as error:
            last = error
    raise last or OSError('连不上')


class _Http(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _guarded


class _Https(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _guarded


class _HttpHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_Http, req)


class _HttpsHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Https, req)


class _Hop(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and (urlsplit(new.full_url).hostname != urlsplit(req.full_url).hostname
                                or (urlsplit(req.full_url).scheme == 'https' and urlsplit(new.full_url).scheme != 'https')):
            for key in [k for k in new.headers if k.lower() in ('cookie', 'authorization')]:
                new.headers.pop(key, None)   # 换了主机、或从 https 掉到 http，就不带登录状态
        return new


def _opener():
    opener = urllib.request.OpenerDirector()
    for handler in (_HttpHandler(), _HttpsHandler(), _Hop(), urllib.request.HTTPErrorProcessor(), urllib.request.HTTPDefaultErrorHandler()):
        opener.add_handler(handler)   # 没有 ProxyHandler：不绕道环境变量里的代理，连的就是查过的地址
    return opener


OPENER = _opener()


def request(url, headers=None, timeout=READ_TIMEOUT):
    """GET 一次，返回响应（出错的状态码也当响应返回）。每一跳转都重新查过地址。"""
    req = urllib.request.Request(url, headers={'User-Agent': AGENT, 'Accept-Encoding': 'identity', **(headers or {})})
    try:
        return OPENER.open(req, timeout=timeout)
    except urllib.error.HTTPError as error:
        return error
    except urllib.error.URLError as error:
        raise Bad(f'连不上这个网址：{str(error.reason)[:150]}。检查网址和网络后再试。') from None
    except (OSError, http.client.HTTPException) as error:
        raise Bad(f'连不上这个网址：{str(error)[:150]}。检查网址和网络后再试。') from None
    except ValueError:
        raise Bad('网址的写法不对，请核对后再给。') from None


def status_of(response):
    return getattr(response, 'status', None) or response.code


# ---------- 登录状态：用户放好的 Cookie 文件（只读，不打印，不写回）----------

def cookie_path(host):
    base = os.environ.get('CREATOR_USER_DIR', '').strip()
    if not base:
        return None
    name = (host or '').lower().rstrip('.')
    if not HOST_NAME.fullmatch(name):   # 斜杠、反斜杠、.. 这类拼进路径会走出 cookies 文件夹
        return None
    while '.' in name:
        path = Path(base) / '插件密钥' / 'cookies' / f'{name}.txt'
        if path.is_file():
            return path
        name = name.split('.', 1)[1]
    return None


def cookie_header(url):
    """这个网址用得上的 Cookie（Netscape 格式文件里的），没有就是 None。内容不进任何回话和记录。"""
    parts = urlsplit(url)
    path = cookie_path(parts.hostname)
    if not path:
        return None
    pairs, host = [], (parts.hostname or '').lower()
    try:
        lines = path.read_bytes().decode('utf-8', 'replace').splitlines()
    except OSError:
        return None
    for line in lines:
        line = line.removeprefix('#HttpOnly_')
        fields = line.split('\t')
        if line.startswith('#') or len(fields) < 7:
            continue
        domain, _, where, secure, expires, name, value = fields[:7]
        domain = domain.lstrip('.').lower()
        if not (host == domain or host.endswith('.' + domain)) or not (parts.path or '/').startswith(where):
            continue
        if (secure.upper() == 'TRUE' and parts.scheme != 'https') or (expires.isdigit() and 0 < int(expires) < time.time()):
            continue
        pairs.append(f'{name}={value}')
    return '; '.join(pairs) or None


# ---------- 类型检查 ----------

def sniff(head):
    """从开头几个字节认类型，返回（大类, 扩展名），认不出是 (None, None)。"""
    h, brand = head, head[8:12]
    table = (
        (h.startswith(b'\x89PNG\r\n\x1a\n'), 'image', 'png'), (h.startswith(b'\xff\xd8\xff'), 'image', 'jpg'),
        (h[:6] in (b'GIF87a', b'GIF89a'), 'image', 'gif'), (h[:4] == b'RIFF' and brand == b'WEBP', 'image', 'webp'),
        (h[:4] in (b'II*\x00', b'MM\x00*'), 'image', 'tif'), (h[:4] == b'RIFF' and brand == b'WAVE', 'audio', 'wav'),
        (h[:4] == b'RIFF' and brand == b'AVI ', 'video', 'avi'),
        (h[4:8] == b'ftyp' and brand in (b'avif', b'avis'), 'image', 'avif'),
        (h[4:8] == b'ftyp' and brand in (b'heic', b'heix', b'mif1', b'msf1'), 'image', 'heic'),
        (h[4:8] == b'ftyp' and brand in (b'M4A ', b'M4B '), 'audio', 'm4a'), (h[4:8] == b'ftyp' and brand == b'qt  ', 'video', 'mov'),
        (h[4:8] == b'ftyp', 'video', 'mp4'), (h[:4] == b'\x1a\x45\xdf\xa3', 'video', 'mkv'), (h[:4] == b'OggS', 'audio', 'ogg'),
        (h[:4] == b'fLaC', 'audio', 'flac'), (h[:3] == b'ID3', 'audio', 'mp3'), (h[:4] == b'FLV\x01', 'video', 'flv'),
        (h[:4] in (b'\x00\x00\x01\xba', b'\x00\x00\x01\xb3'), 'video', 'mpg'), (h[:8] == b'0&\xb2u\x8ef\xcf\x11', 'video', 'wmv'),
        (len(h) > 1 and h[0] == 0xFF and h[1] & 0xE0 == 0xE0, 'audio', 'mp3'),
        (h[:4] in (b'PK\x03\x04', b'PK\x05\x06'), 'archive', 'zip'), (h[:6] == b'7z\xbc\xaf\x27\x1c', 'archive', '7z'),
        (h[:6] == b'Rar!\x1a\x07', 'archive', 'rar'), (h[:2] == b'\x1f\x8b', 'archive', 'gz'),
        (h[257:262] == b'ustar', 'archive', 'tar'), (len(h) > 188 and h[0] == 0x47 and h[188] == 0x47, 'video', 'ts'),
    )
    for hit, family, ext in table:
        if hit:
            return family, ext
    return None, None


def declared_family(ctype):
    ctype = (ctype or '').split(';')[0].strip().lower()
    if ctype.split('/')[0] in ('image', 'video', 'audio'):
        return ctype.split('/')[0]
    if ctype in ARCHIVE_TYPES:
        return 'archive'
    return None if ctype in GENERIC or not ctype else '?'


def page_kind(head, headers=None):
    """是网页时看它是哪种：human（人机验证）、login（要登录）、page（普通网页）。不是网页返回 None。"""
    text = head[:65536].decode('utf-8', 'replace')
    ctype = (headers.get('Content-Type') or '') if headers else ''
    challenge = bool(headers and headers.get('cf-mitigated'))
    html = 'html' in ctype.lower() or re.match(r'\s*(<!doctype html|<html|<head|<body|<\?xml)', text, re.I)
    if not html and not challenge:
        return None
    if challenge or HUMAN.search(text):
        return 'human'
    return 'login' if LOGIN.search(text) else 'page'


HUMAN_TEXT = ('这一步要人：对方网站有人机验证（点一下、拖滑块这类），无人值守做不了，这个插件也不去绕。请用户用自己的浏览器打开页面、'
              '通过验证、把文件另存进工作目录的 素材/，然后告诉你文件名。')


def login_text(url):
    host = (urlsplit(url).hostname or '这个站').lower().removeprefix('www.')
    return (f'这个地址要登录才能取。这个插件不替用户登录，也不弹窗口等人。请用户先在自己的浏览器里登录 {host}，'
            f'把登录状态导出成 Cookie 文件（Netscape 格式的 .txt），放到「用户文件夹/插件密钥/cookies/{host}.txt」'
            '（用户文件夹是软件设置里写的那个，环境变量 CREATOR_USER_DIR 里也有），再重试一遍；也可以用户自己把文件下好放进 素材/。')


def explain_status(code, url, head, headers):
    """出错状态或不是文件的网页：返回人话和下一步；没有要说的返回 None。"""
    kind = page_kind(head, headers)
    if kind == 'human':
        return HUMAN_TEXT
    if code == 401 or kind == 'login':
        return login_text(url)
    if code == 403:
        return '对方拒绝了这次下载（403）：可能要登录，也可能不让直接取。' + login_text(url)
    if code in (404, 410):
        return f'这个网址打不开（{code}）：文件不在了或者网址写错了。请先在浏览器里确认链接能看。'
    if code == 429:
        return '对方限流了（429）：短时间请求太多。等十几分钟再试，一次只取一个。'
    if code == 451:
        return '对方因为地区或法律原因不给看（451）。请用户自己想办法拿到文件放进 素材/。'
    if code >= 500:
        return f'对方网站这会儿出问题了（{code}）。过一阵再试。'
    if code >= 400:
        return f'对方回了 {code}，没法下载。检查网址后再试。'
    return None


PAGE_TEXT = ('这个地址给回来的是一个普通网页，不是图片、视频、音频或压缩包文件。要取网页里的视频，给视频页面本身的网址；'
             '要取网页里的图片，找到图片文件的地址再给我；找不到的话请用户把文件另存进 素材/。')


# ---------- 文件名 ----------

def clean_name(raw):
    name = unquote(raw or '').replace('\\', '/').rsplit('/', 1)[-1]
    name = re.sub(r'[\x00-\x1f<>:"|?*]', '_', name).strip(' .')
    stem, dot, ext = name.rpartition('.')
    if not dot:
        stem, ext = name, ''
    stem = stem[:80].rstrip(' .') or 'download'
    if stem.lower() in RESERVED:
        stem = '_' + stem   # Windows 不许叫 CON、NUL 这类名字
    return stem + (('.' + ext[:8]) if ext else '')


def _disposition(value):
    if not value:
        return None
    star = re.search(r"filename\*\s*=\s*[\w-]+''([^;]+)", value, re.I)
    if star:
        return unquote(star.group(1).strip().strip('"'))
    plain = re.search(r'filename\s*=\s*(?:"([^"]*)"|([^;]+))', value, re.I)
    return (plain.group(1) if plain.group(1) is not None else plain.group(2).strip()) if plain else None


def final_name(url, headers, ext, family=None):
    """名字取对方给的或网址里的；扩展名和认出来的内容对不上时，补上认出来的那个扩展名。"""
    name = clean_name(_disposition(headers.get('Content-Disposition')) or urlsplit(url).path)
    have = name.rpartition('.')[2].lower() if '.' in name else ''
    if have != ext and (have not in DIRECT_EXT or (family and FAMILY.get(have) != family)):
        name = name + '.' + ext
    return name


def _identity(url, headers):
    # 展示地址删去了查询参数，不能据此认定是同一份素材。
    resource = urlsplit(url)._replace(fragment='').geturl()
    tag = headers.get('ETag') or ''
    return dict(resource=hashlib.sha256(resource.encode()).hexdigest(),
                version=hashlib.sha256(tag.encode()).hexdigest() if tag and not tag.startswith('W/') else None)


def _already(target, identity, total):
    if not identity['version'] or target.is_symlink() or not target.is_file():
        return False
    record = read_record(target)
    return (isinstance(record, dict) and all(record.get(k) == v for k, v in identity.items())
            and record.get('大小') == target.stat().st_size == total and record.get('sha256') == sha256_of(target))


def _meta_load(path):
    try:
        return json.loads(path.read_bytes().decode('utf-8'))
    except (OSError, ValueError, RecursionError):
        return {}


# ---------- 看和下 ----------

def probe_file(url):
    """不下，只看：返回字典（大类、扩展名、大小、能不能续传）。是网页或出错时抛 Bad。"""
    check_url(url)
    asked = {'Range': 'bytes=0-4095'}
    cookie = cookie_header(url)
    if cookie:
        asked['Cookie'] = cookie
    response = request(url, asked)
    code = status_of(response)
    head = response.read(4096)
    response.close()
    said = explain_status(code, url, head, response.headers) or (PAGE_TEXT if page_kind(head, response.headers) else None)
    if said:
        raise Bad(said)
    family, ext = sniff(head)
    total = None
    match = re.match(r'bytes \d+-\d+/(\d+)', response.headers.get('Content-Range') or '')
    if match:
        total = int(match.group(1))
    elif code == 200 and response.headers.get('Content-Length', '').isdigit():
        total = int(response.headers['Content-Length'])
    return {'family': family, 'ext': ext, 'size': total, 'resume': code == 206 or response.headers.get('Accept-Ranges', '').lower() == 'bytes', 'ctype': response.headers.get('Content-Type', '')}


def fetch_file(url, work, max_mb=DEFAULT_MB, deadline=None):
    """下一个直链文件。返回字典：state 是 ok、have（本来就有）、later（没下完，部分留着，再来一遍会续上）。出错抛 Bad。"""
    try:
        return _fetch_file(url, work, max_mb, deadline)
    finally:
        try:
            (Path(work) / PARTS).rmdir()   # 续传目录空了就收掉，不留空文件夹
        except OSError:
            pass


def _fetch_file(url, work, max_mb, deadline):
    max_mb = int(max_mb)
    if not 1 <= max_mb <= MOST_MB:
        raise Bad(f'--max-mb 要在 1 到 {MOST_MB} 之间。')
    limit = max_mb << 20
    check_url(url)
    folder = checked_folder(work, OUT)
    parts = Path(work).absolute() / PARTS
    if os.path.lexists(parts):
        checked_folder(work, PARTS, create=False)
    key = hashlib.sha1(urlsplit(url)._replace(fragment='').geturl().encode('utf-8')).hexdigest()[:16]
    part, meta_path = parts / f'{key}.part', parts / f'{key}.json'
    meta = _meta_load(meta_path) if part.exists() else {}
    start = part.stat().st_size if meta else 0
    if not start:   # 首块落盘前就断了，空文件也要先清掉，再用 xb 独占创建。
        part.unlink(missing_ok=True)
    base = {}
    cookie = cookie_header(url)
    if cookie:
        base['Cookie'] = cookie
    for _ in range(2):
        asked = dict(base)
        if start:
            asked['Range'] = f'bytes={start}-'
            if meta.get('etag') or meta.get('modified'):
                asked['If-Range'] = meta.get('etag') or meta.get('modified')
        response = request(url, asked)
        code = status_of(response)
        if start and code == 416:
            response.close()
            part.unlink(missing_ok=True)
            meta, start = {}, 0
            continue
        if start and code == 206:
            match = re.match(r'bytes (\d+)-', response.headers.get('Content-Range') or '')
            if not match or int(match.group(1)) != start:
                response.close()
                part.unlink(missing_ok=True)
                meta, start = {}, 0
                continue
        break
    headers = response.headers
    if code >= 400:
        head = response.read(65536)
        response.close()
        raise Bad(explain_status(code, url, head, headers))
    if start and code == 200:   # 对方不认续传，从头来
        start = 0
        part.unlink(missing_ok=True)
    first = response.read(4096)
    if start == 0:
        kind = page_kind(first, headers)
        if kind:
            response.close()
            raise Bad(explain_status(code, url, first, headers) or PAGE_TEXT)
        family, ext = sniff(first)
        if not family:
            response.close()
            raise Bad('取回来的内容认不出是图片、视频、音频或压缩包，没有保存。确认这个地址真的是文件本身。')
        declared = declared_family(headers.get('Content-Type'))
        if declared == '?' or (declared and declared != family):
            response.close()
            raise Bad(f'对方声明的类型（{(headers.get("Content-Type") or "").split(";")[0]}）和内容对不上，没有保存。')
        meta = {'url': safe_url(url), 'etag': headers.get('ETag'), 'modified': headers.get('Last-Modified'), 'ext': ext, 'family': family}
    ext = meta.get('ext', 'bin')
    total = None
    if code == 206:
        match = re.match(r'bytes \d+-\d+/(\d+)', headers.get('Content-Range') or '')
        total = int(match.group(1)) if match else None
    elif headers.get('Content-Length', '').isdigit():
        total = int(headers['Content-Length'])
    if total is not None and total > limit:
        response.close()
        part.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        raise Bad(f'文件有 {human_size(total)}，超过上限 {max_mb} MB，没有下。用户确认要下这么大的，再加 --max-mb 大一点的数。')
    need = (total or 0) - start
    if need and shutil.disk_usage(folder).free < need + KEEP_FREE:
        response.close()
        raise Bad(f'磁盘剩的地方不够下这个文件（要 {human_size(need)}，下完得至少还剩 2 GB）。先清出地方。')
    name = final_name(url, headers, ext, meta.get('family'))
    identity = _identity(url, headers)
    if (folder / name).exists():
        response.close()
        if not _already(folder / name, identity, total):
            raise Bad(f'{name} 已存在，无法确认是同一份素材，保留原文件。请先改名再取。')
        part.unlink(missing_ok=True)
        meta_path.unlink(missing_ok=True)
        return {'state': 'have', 'file': f'{OUT}/{name}'}
    meta['name'] = name
    checked_folder(work, PARTS)
    meta_path.write_bytes(json.dumps(meta, ensure_ascii=False).encode('utf-8'))
    got, interrupted = start, None
    try:
        digest = hashlib.sha256()
        with open(part, 'r+b' if start else 'xb') as handle:
            if start:
                if os.fstat(handle.fileno()).st_size != start:
                    raise Bad('续传文件大小变了，请重新下载。')
                while block := handle.read(1 << 20):
                    digest.update(block)
                if handle.tell() != start:
                    raise Bad('续传文件大小变了，请重新下载。')
            chunk = first
            while chunk:
                got += len(chunk)
                if got > limit:
                    handle.close()
                    part.unlink(missing_ok=True)
                    meta_path.unlink(missing_ok=True)
                    raise Bad(f'文件超过上限 {max_mb} MB，已停下、没有保留。用户确认要下这么大的，再加 --max-mb 大一点的数。')
                handle.write(chunk)
                digest.update(chunk)
                if total is not None and got >= total:
                    break
                if deadline is not None and time.monotonic() > deadline and got - start >= 1 << 18:   # 每次至少往前走一块
                    interrupted = '时间到了'
                    break
                chunk = response.read(1 << 18)
            handle.flush()
            written = os.fstat(handle.fileno())
    except Bad:
        raise
    except FileExistsError:
        raise Bad('续传文件已被其他下载占用，请等它结束后重试。') from None
    except (OSError, http.client.HTTPException) as error:
        interrupted = f'连接断了（{str(error)[:80]}）'
    finally:
        response.close()
    if total is not None and not interrupted and got != total:
        if got > total:
            part.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            raise Bad('收到的字节比对方说的还多，没有保存。')
        interrupted = '对方提前结束了'
    if interrupted:
        return {'state': 'later', 'got': got, 'total': total, 'why': interrupted}
    target = folder / name

    def verify(path):
        st = path.lstat()
        if st.st_size != got or not os.path.samestat(written, st):
            raise Bad('下载文件已被替换或大小变了，没有写来源记录。')

    verify(part)
    try:
        (os.rename if os.name == 'nt' else put_new if sys.platform == 'darwin' else os.link)(part, target)
    except FileExistsError:
        raise Bad(f'{name} 已存在，保留原文件。') from None
    verify(target)
    if os.name != 'nt':
        part.unlink(missing_ok=sys.platform == 'darwin')
    meta_path.unlink(missing_ok=True)
    try:
        parts.rmdir()
    except OSError:
        pass
    # 不提供文件编号的卷无法用编号确认交付身份，保留原来的读回校验。
    checksum = digest.hexdigest() if written.st_ino else sha256_of(target)
    write_record(target, url, '直链', info={'title': name}, sha256=checksum, 类型=meta.get('family'), **identity)
    return {'state': 'ok', 'file': f'{OUT}/{name}', 'size': got}
