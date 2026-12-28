"""百度网盘列目录和下载（开放平台 xpan 接口，只用标准库）。授权令牌由用户自己放进用户文件夹；这里只读，从不续期、不刷新。"""
import contextlib
import errno
import hashlib
import hmac
import http.client
import json
import os
import queue
import secrets
import stat
import sys
import tempfile
import threading
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path, PurePosixPath

from .cleanup import can_remove, locked

FILE_API = 'https://pan.baidu.com/rest/2.0/xpan/file'
META_API = 'https://pan.baidu.com/rest/2.0/xpan/multimedia'
UA = {'User-Agent': 'pan.baidu.com'}   # 下载地址只认这个
TOKEN_FILE = Path('插件密钥') / 'baidu_netdisk_token.txt'
OUT = Path('素材') / '网盘'
EXPIRED = '网盘登录过期了，请重新授权。'
EXPIRED_ERRNO = (-6, 111)   # 身份验证失败、令牌失效
CHUNK = 1024 * 1024
PCS_API = 'https://d.pcs.baidu.com/rest/2.0/pcs/superfile2'   # 分片上传
MCP_BASE = 'https://mcp-pan.baidu.com'                        # 建分享走百度网盘的 MCP 接口
UPLOAD_CHUNK = 4 * 1024 * 1024    # 百度对普通账号的分片上限，所有账号都能用
TOKEN_DAYS = 30                   # 令牌自放进去起大约这么多天有效
WARN_DAYS = 7
STATE = 'netdisk_upload'          # 在 scratch 里：断点续传记录和「自己传过什么」的账
DAYS_OK = (0, 1, 7, 30)           # 分享有效期：0 是永久
opener = urllib.request.build_opener()   # 新增的上传、分享、删除都从这里出去；测试换成不走代理的
pause = time.sleep
now = time.time


class Bad(Exception):
    pass


class Missing(Bad):
    """网盘里没有这个位置（errno -9）。"""


def open_url(url, timeout=30):
    """打开一个地址（流式读）。测试把它换掉。"""
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout)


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


def read_token(user_dir):
    if not user_dir:
        raise Bad('不知道用户文件夹在哪（没有 CREATOR_USER_DIR），找不到网盘授权。请从软件里打开项目再用。')
    path = Path(user_dir) / TOKEN_FILE
    try:
        token = key_text(path).strip().splitlines()[0].strip() if path.is_file() else ''
    except (OSError, IndexError):
        token = ''
    if not token:
        raise Bad('还没有网盘授权。在百度网盘开放平台授权后，把令牌写进用户文件夹的 插件密钥/baidu_netdisk_token.txt（只写一行）。')
    left = days_left(user_dir)
    if left is not None and left[1] and left[0] < 0:
        raise Bad(f'{EXPIRED}（令牌文件里写的到期日已经过了。）')
    return token


def days_left(user_dir):
    """(还剩几天, 到期日是不是令牌文件第二行写明的)。没写到期日就按文件放进去的时间加 30 天估。读不到回 None。"""
    path = Path(user_dir or '.') / TOKEN_FILE
    try:
        lines = key_text(path).splitlines()
        said = re.search(r'(\d{4})-(\d{2})-(\d{2})', ' '.join(lines[1:]))
        if said:
            end = time.mktime((int(said[1]), int(said[2]), int(said[3]), 23, 59, 59, 0, 0, -1))
            return (end - now()) / 86400, True
        return TOKEN_DAYS - (now() - path.stat().st_mtime) / 86400, False
    except (OSError, ValueError, OverflowError, Bad):
        return None


def expiry_note(user_dir):
    """每条命令回话末尾的一句：令牌剩不到七天就说还剩几天。"""
    left = days_left(user_dir)
    if left is None or left[0] >= WARN_DAYS:
        return ''
    days, exact = left
    if days < 0:
        return '提醒：令牌放进去已经超过 30 天，可能已经过期；如果接口报登录过期，请用户重新授权。'
    return f'提醒：网盘登录{"还剩" if exact else "大约还剩"} {max(int(days), 0)} 天到期，请提醒用户到期前重新授权。'


UNREADABLE = '网盘接口回的不是能读的结果，稍后再试。'


def whole(value, default=0):
    """接口回的数：整数或能变成整数的，别的（文字、列表、nan、一大串）当 default。"""
    try:
        return default if isinstance(value, bool) else int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def dicts(value):
    """接口回的一串东西里，只留是对象的；整个不是列表（回了个数、文字）就当没有。"""
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def call(api, params, token):
    """调一次接口，回 JSON。令牌过期就说过期，不续。"""
    url = api + '?' + urllib.parse.urlencode(dict(params, access_token=token))
    try:
        with open_url(url) as answer:
            said = json.loads(answer.read(8 * 1024 * 1024).decode('utf-8'))
    except urllib.error.HTTPError as error:
        raise Bad(EXPIRED if error.code in (401, 403) else f'网盘接口回了错误 {error.code}，稍后再试。') from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        raise Bad(f'连不上百度网盘（{getattr(error, "reason", None) or type(error).__name__}）。检查网络后再试。') from None
    except (ValueError, RecursionError):
        raise Bad(UNREADABLE) from None
    if not isinstance(said, dict):   # 回的是 null、数、列表：不是接口该回的样子
        raise Bad(UNREADABLE)
    return answered(said)


def answered(said):
    """看接口回的 errno：过期、没有这个位置、别的错，都说清；没错就原样回。"""
    errno = said.get('errno', 0)
    if errno in EXPIRED_ERRNO:
        raise Bad(EXPIRED)
    if errno == -9:
        raise Missing('网盘里没有这个位置（errno -9）。先用 netdisk list 看看路径。')
    if errno:
        raise Bad(f'网盘接口报错 errno {errno}，稍后再试。')
    return said


def remote(path):
    """网盘路径一律以 / 开头、用 /，不许 .. 。"""
    path = '/' + str(path or '/').replace('\\', '/').strip('/')
    if '..' in PurePosixPath(path).parts:
        raise Bad('网盘路径里不能有 ..。')
    return path


PAGE = 1000
MAX_ROWS = 50000


def _version(row):
    ident = whole(row.get('fs_id'))
    stamp = whole(row.get('server_mtime', row.get('mtime')))
    digest = row.get('md5')
    if ident > 0 and stamp > 0 and isinstance(digest, str) and digest:
        return [ident, stamp, digest]


def listing(path, token):
    """[dict(path, name, size, folder, fs_id)]。百度一次最多回 PAGE 项，满一页就接着往后取，直到取完或到 MAX_ROWS。"""
    rows, start = [], 0
    while True:
        said = call(FILE_API, dict(method='list', dir=remote(path), start=start, limit=PAGE, order='name'), token)
        got = said.get('list')
        if not isinstance(got, list) or any(not isinstance(e, dict) or not isinstance(e.get('path'), str)
                                            or not e['path'] for e in got):
            raise Bad(UNREADABLE)
        rows += [dict(path=e.get('path'), name=e.get('server_filename'), size=whole(e.get('size')), folder=bool(e.get('isdir')), fs_id=e.get('fs_id'),
                      version=_version(e) if e.get('isdir') == 0 else None)
                 for e in dicts(got)]
        if len(got) < PAGE:
            return rows
        if len(rows) >= MAX_ROWS:
            raise Bad(f'{remote(path)} 里的项目超过 {MAX_ROWS} 个，不再往后取。分子文件夹整理后再试。')
        start += PAGE


def find(path, token):
    path = remote(path)
    parent = str(PurePosixPath(path).parent)
    hit = next((e for e in listing(parent, token) if e['path'] == path), None)
    if not hit:
        raise Bad(f'网盘里找不到 {path}。请用 netdisk list 查看所在目录，目录名是「{parent}」。')
    if hit['folder']:
        raise Bad(f'{path} 是文件夹。先用 netdisk list 查看这个目录，再一个个文件下。')
    return hit


def check_spelling(name):
    # 在 Win32 规范化路径前检查每一层，避免把「底稿.」打开成「底稿」。
    if any(part != '..' and part.endswith((' ', '.')) for part in Path(name).parts):
        raise Bad('本机文件或文件夹名末尾有点或空格，可能认成另一个名字。请重新选择。')


def checked_folder(work, relative, create=True):
    check_spelling(relative)
    root = Path(os.path.abspath(work))
    folder = Path(os.path.abspath(root / relative))
    if not folder.is_relative_to(root):
        raise Bad('只能下进工作目录里面。')
    try:   # 按真实位置看（大小写、8.3 短名都算）：.creator 是软件自己的内部文件夹，.creator/scratch 除外，不往里面下东西
        inner = Path(os.path.realpath(folder)).relative_to(Path(os.path.realpath(root))).parts
    except ValueError:
        inner = ()
    if inner and inner[0].lower() == '.creator' and not (len(inner) > 1 and inner[1].lower() == 'scratch'):
        raise Bad('不能下进 .creator 里面，那是软件自己的内部文件夹（.creator/scratch 除外）。换一个项目里的普通文件夹。')
    for part in [*reversed(folder.parents), folder]:
        if create and part != root and part.is_relative_to(root) and not os.path.lexists(part):
            part.mkdir(exist_ok=True)
        if part != root and not part.is_relative_to(root):
            continue   # 项目文件夹本身和它上面的各层不归这里管（项目可以在目录联接或 OneDrive 后面）；只查项目里面的
        info = part.lstat()
        if not stat.S_ISDIR(info.st_mode) or (part != root and (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003)):   # 联接看「挂载点」标记；不看 0x400 那一位，OneDrive 占位文件也有它
            raise Bad('素材目录包含链接或目录联接。')
    if Path(os.path.realpath(folder)) != Path(os.path.realpath(root)) / folder.relative_to(root):
        raise Bad('素材目录不在工作目录内。')
    return folder


def download(work, paths, token, into=None, until=None):
    """把网盘文件下进工作目录（默认 素材/网盘/）。until 是 time.monotonic() 的期限，到了就停，半截文件删掉。
    回 (下好的 [相对路径], 失败的 [(网盘路径, 原因)], 没轮到的 [网盘路径])。令牌过期直接抛 Bad(EXPIRED)。"""
    top = Path(work).absolute()
    folder = checked_folder(top, into or OUT)
    done, failed, left = [], [], []
    for i, path in enumerate(paths):
        if until is not None and time.monotonic() >= until:
            left = list(paths[i:])
            break
        try:
            hit = find(path, token)
            name = hit['name']
            if (not isinstance(name, str) or not name or re.search(r'[\\/:*?"<>|\x00-\x1f]|[. ]$', name)
                    or getattr(os.path, 'isreserved', lambda n: False)(name)):
                raise Bad('网盘文件名不能安全保存到工作目录。')
            target = folder / name
            if os.path.lexists(target):
                raise Bad(f'{name} 已存在，保留原文件。')
            meta = call(META_API, dict(method='filemetas', fsids=json.dumps([hit['fs_id']]), dlink=1), token)
            link = ((meta.get('list') or [{}])[0]).get('dlink')
            if not link:
                raise Bad('网盘没给下载地址，稍后再试。')
            host = (urllib.parse.urlsplit(link).hostname or '').lower()
            if urllib.parse.urlsplit(link).scheme != 'https' or not any(host == d or host.endswith('.' + d) for d in DOWNLOAD_HOSTS):
                raise Bad('网盘给的下载地址不是百度自己的 https 地址，没有下载，令牌也没有发过去。稍后再试。')
            if not save(link + ('&' if '?' in link else '?') + urllib.parse.urlencode(dict(access_token=token)), top, target, hit['size'], until):
                left = list(paths[i:])
                break
            done.append(target.relative_to(top).as_posix())
        except Bad as error:
            if str(error) == EXPIRED:
                raise
            failed.append((path, str(error)))
    return done, failed, left


def put_new(part, target):
    """苹果上把写完整的临时文件放到正式名字，已经有了就报 FileExistsError，不覆盖。盘不支持硬链接（移动硬盘常用的 exFAT）时先占住名字再换上去。
    写完临时文件可能还在，由调用的人收。"""
    try:
        os.link(part, target)
        return
    except FileExistsError:
        raise
    except OSError as error:
        if isinstance(error, PermissionError) and error.errno != errno.EPERM:
            raise
    os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
    try:
        os.replace(part, target)
    except BaseException:
        os.unlink(target)
        raise


def save(url, work, target, size, until):
    """写完并核对大小后发布，原有文件保留。"""
    folder = checked_folder(work, target.parent, create=False)
    fd, name = tempfile.mkstemp(prefix='.netdisk-', dir=folder)
    part = Path(name)
    try:
        whole = False
        with os.fdopen(fd, 'wb') as out, open_url(url, timeout=60) as answer:
            checked_folder(work, folder, create=False)
            info = part.lstat()
            if info.st_nlink != 1 or not os.path.samestat(info, os.fstat(out.fileno())):
                raise Bad('下载暂存文件刚被换过。')
            while until is None or time.monotonic() < until:
                block = answer.read(CHUNK)
                if not block:
                    whole = True
                    break
                out.write(block)
        if not whole:
            return False
        if size and part.stat().st_size != size:
            raise Bad(f'{target.name} 下到的大小和网盘里的不一样，没有保存，稍后再试。')
        checked_folder(work, folder, create=False)
        try:
            publish = os.rename if os.name == 'nt' else put_new if sys.platform == 'darwin' else os.link
            publish(part, target)
        except FileExistsError:
            raise Bad(f'{target.name} 已存在，保留原文件。') from None
        return True
    except urllib.error.HTTPError as error:
        raise Bad(EXPIRED if error.code in (401, 403) else f'下载时网盘回了错误 {error.code}，稍后再试。') from None
    except (ValueError, http.client.InvalidURL):   # 下载地址里有空格、换行这类字：http.client 的原话里是整个地址，带着令牌，不往外说
        raise Bad('网盘给的下载地址写法不对，没有下载。稍后再试。') from None
    except http.client.HTTPException:   # 回到一半断了（IncompleteRead）、回的不是 HTTP
        raise Bad('下载断了（网盘回的内容不完整），稍后再试。') from None
    except OSError as error:
        if getattr(error, 'filename', None):   # 本机写文件出的错：原话里有本机完整路径（带用户名），只说文件名
            why = '没有权限，或者被别的软件（比如杀毒软件）占着' if isinstance(error, PermissionError) else '磁盘满了或写不进去'
            raise Bad(f'{target.name} 下好了但存不进去（{why}），没有保存。请用户看一下后再下一次。') from None
        raise Bad(f'下载断了（{getattr(error, "reason", error)}），稍后再试。') from None
    finally:
        if checked_folder(work, folder, create=False) == part.parent:
            part.unlink(missing_ok=True)


# ---------- 上传、核对、列目录、删除、分享 ----------

def is_link(path):
    """符号链接或 Windows 目录联接。Python 3.11 的 os.path 没有 isjunction，联接就看有没有「挂载点」这种重解析标记。"""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction:
        return isjunction(path)
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003   # IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


def local_path(work, text):
    """项目文件夹里的文件或文件夹（相对路径从工作目录起算）。项目外面的、符号链接、.creator 这类点开头的内部文件夹一律不传。"""
    root = Path(os.path.abspath(work)).resolve()
    check_spelling(text)
    path = Path(text)
    path = path if path.is_absolute() else root / path
    if not path.exists():
        raise Bad(f'本机找不到 {path.name}。请重新选择文件，相对路径是从工作目录起算的。')
    real = path.resolve()
    if real != root and root not in real.parents:
        raise Bad(f'{Path(text).name} 在项目文件夹外面，不传。网盘只收项目里的文件；请用户把它复制进项目再传。')
    if any(part.startswith('.') for part in real.relative_to(root).parts):
        raise Bad(f'{Path(text).name} 在 .creator 这类点开头的内部文件夹里，不传。')
    if is_link(path):
        raise Bad(f'{Path(text).name} 是链接，不传。传链接指向的真实文件。')
    return path


def pairs(local, remote_dir):
    """[(本机文件, 它该在的网盘目录)]。文件夹连同自己的名字一起传过去，里面的层级照样。"""
    remote_dir = remote(remote_dir)
    if local.is_file():
        return [(local, remote_dir)]
    top = remote_dir.rstrip('/') + '/' + local.name
    found = []
    for folder, dirs, files in os.walk(local):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and not is_link(Path(folder) / d))   # 不进链接和点开头的内部文件夹
        rel = Path(folder).relative_to(local).as_posix()
        for name in sorted(files):
            check_spelling(Path(folder) / name)
            if is_link(Path(folder) / name):
                continue
            found.append((Path(folder) / name, top if rel == '.' else top + '/' + rel))
    return found


def send(url, params, token, form=None, body=None, content_type=None, timeout=60):
    """向网盘发一次 POST，回 JSON。过期、网络断了、回的不是 JSON 都说清，不续期。"""
    url = url + '?' + urllib.parse.urlencode(dict(params, access_token=token))
    data = body if body is not None else urllib.parse.urlencode(form or {}).encode('utf-8')
    request = urllib.request.Request(url, data=data, headers=dict(UA, **{'Content-Type': content_type or 'application/x-www-form-urlencoded'}))
    try:
        with opener.open(request, timeout=timeout) as answer:
            said = json.loads(answer.read(8 * 1024 * 1024).decode('utf-8'))
    except urllib.error.HTTPError as error:
        raise Bad(EXPIRED if error.code in (401, 403) else f'网盘接口回了错误 {error.code}，稍后再试。') from None
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        raise Bad(f'连不上百度网盘（{getattr(error, "reason", None) or type(error).__name__}）。检查网络后再试。') from None
    except (ValueError, RecursionError):
        raise Bad(UNREADABLE) from None
    if not isinstance(said, dict):
        raise Bad(UNREADABLE)
    return said


def entry(path, token):
    """网盘上这个路径的条目（文件或文件夹），没有就回 None。"""
    path = remote(path)
    if path == '/':
        return dict(path='/', name='', size=0, folder=True, fs_id=None)
    try:
        rows = listing(str(PurePosixPath(path).parent), token)
    except Missing:
        return None
    return next((e for e in rows if e['path'] == path), None)


def state_dir(work, scratch):
    folder = Path(work) / (scratch or '.creator/scratch') / STATE
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def load_json(path, default):
    try:
        return json.loads(path.read_bytes().decode('utf-8'))
    except (OSError, ValueError, RecursionError):   # 几千层套着的也当读不出来
        return default


def check_stop(stopping):
    if stopping and stopping():
        raise Bad('已停止上传，传过的分片已保留。')


def block_md5s(f, until, stopping):
    md5s = []
    while True:
        check_stop(stopping)
        if until is not None and time.monotonic() >= until:
            return None
        block = f.read(UPLOAD_CHUNK)
        if not block:
            return md5s
        md5s.append(hashlib.md5(block).hexdigest())


def multipart(data):
    mark = uuid.uuid4().hex
    body = (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="blob"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
            + data + f'\r\n--{mark}--\r\n'.encode())
    return body, f'multipart/form-data; boundary={mark}'


def identity(st):
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


class SourceChanged(Bad):
    def __init__(self, file):
        super().__init__(f'{Path(file).name} 和排队时的文件清单不一致，已停止。请重新选择文件。')


def upload_file(local, remote_dir, token, folder, overwrite=False, until=None, stopping=None, expected=None):
    """传一个文件。回 (结果, 远端路径, 说明)：结果是 done、exists、later 之一，出错抛 Bad。done 的说明是创建回执。
    分片传，每传完一片记进 folder 里的续传记录；同样的命令再发就从没传的那片接着传。"""
    size = local.stat().st_size
    target = remote(remote_dir).rstrip('/') + '/' + local.name
    if size == 0:
        raise Bad(f'{local.name} 是空文件，网盘不收，没有传。')
    there = entry(target, token)
    if there and there['folder']:
        raise Bad(f'网盘上 {target} 是个文件夹，不能用同名文件顶替。')
    if there and not overwrite:
        return 'exists', target, f'网盘上已经有 {target}（{there["size"]} 字节），没有覆盖。要覆盖请在命令里加 --overwrite。'
    # 大文件直接交后台，不在前台先把整部影片读一遍。
    if until is not None and size >= 1 << 30:
        return 'later', target, '大文件交给后台校验和上传。'
    with open(local, 'rb') as f:
        if expected is not None and identity(os.fstat(f.fileno())) != expected:
            raise SourceChanged(local)
        return _send_file(f, local, target, token, folder, overwrite, until, stopping)


def _send_file(f, local, target, token, folder, overwrite, until, stopping):
    before = os.fstat(f.fileno())
    size, mtime = before.st_size, before.st_mtime_ns
    md5s = block_md5s(f, until, stopping)
    if md5s is None:
        return 'later', target, '校验还没完成。'

    def unchanged():
        check_stop(stopping)
        st = local.stat()
        if not size or not os.path.samestat(before, st) or (st.st_size, st.st_mtime_ns) != (size, mtime):
            raise Bad(f'{local.name} 在上传中变了，请重新上传。')

    unchanged()
    key = folder / (hashlib.sha1(f'{target}\0{local.resolve()}'.encode('utf-8')).hexdigest()[:20] + '.json')
    mine = load_json(key, {})
    if not (mine.get('uploadid') and mine.get('size') == size and mine.get('mtime') == mtime and mine.get('md5s') == md5s):
        mine = {}
    resumed = bool(mine)
    rtype = 3 if overwrite else 0
    if not mine:
        said = answered(send(FILE_API, dict(method='precreate'), token,
                             form=dict(path=target, size=size, isdir=0, autoinit=1, rtype=rtype, block_list=json.dumps(md5s))))
        if not said.get('uploadid'):
            raise Bad('网盘没给上传编号，稍后再试。')
        mine = dict(uploadid=said['uploadid'], size=size, mtime=mtime, md5s=md5s, done=[])
        key.write_bytes(json.dumps(mine).encode('utf-8'))
    for i in range(len(md5s)):
        check_stop(stopping)
        if i in mine['done']:
            continue
        if until is not None and time.monotonic() >= until:
            return 'later', target, f'{local.name} 传了 {len(mine["done"])}/{len(md5s)} 片，时间到了，已传好的记下了。'
        f.seek(i * UPLOAD_CHUNK)
        body, kind = multipart(f.read(UPLOAD_CHUNK))
        for attempt in range(3):
            check_stop(stopping)
            try:
                said = send(PCS_API, dict(method='upload', type='tmpfile', path=target, uploadid=mine['uploadid'], partseq=i), token,
                            body=body, content_type=kind, timeout=300)
                if said.get('md5') == md5s[i]:
                    break
                answered(said)
                raise Bad(f'第 {i + 1} 片网盘收到的和本机的对不上。')
            except Bad as error:
                if str(error).startswith(EXPIRED):
                    raise
                if attempt == 2:
                    if resumed:
                        key.unlink(missing_ok=True)
                    raise Bad(f'{local.name} 传到第 {i + 1}/{len(md5s)} 片断了（{error}）。' +
                              ('旧的续传记录可能失效了，已清掉，再发一次同样的命令会重新传。' if resumed else
                               f'已传好的 {len(mine["done"])} 片记下了，再发一次同样的命令会接着传。')) from None
                pause(2 * (attempt + 1))
        mine['done'].append(i)
        key.write_bytes(json.dumps(mine).encode('utf-8'))
    unchanged()
    try:
        made = answered(send(FILE_API, dict(method='create'), token,
                             form=dict(path=target, size=size, isdir=0, rtype=rtype, uploadid=mine['uploadid'], block_list=json.dumps(md5s))))
    except Bad as error:
        if 'errno -8' in str(error) and not overwrite:
            key.unlink(missing_ok=True)
            return 'exists', target, f'网盘上已经有 {target}，没有覆盖。要覆盖请在命令里加 --overwrite。'
        raise
    if whole(made.get('size'), -1) != size:
        raise Bad(f'{local.name} 传完了，但网盘记的大小（{made.get("size")}）和本机（{size}）不一样，请用 netdisk check 再核对。')
    try:
        key.unlink(missing_ok=True)
    except OSError:   # 网盘已经确认创建，清理分片记录失败也不能把这份再传一遍
        pass
    return 'done', made.get('path') or target, dict(made, blocks=md5s)


DOWNLOAD_HOSTS = ('baidu.com', 'baidupcs.com', 'bcebos.com', 'baidubce.com')


def _sig(book, token):
    body = json.dumps(book, ensure_ascii=False, sort_keys=True).encode('utf-8')
    return hmac.new(hashlib.sha256(('netdisk-ledger:' + token).encode('utf-8')).digest(), body, hashlib.sha256).hexdigest()


def ledger_read(folder, token):
    """账本带签名，签名用授权令牌算：项目里的文件成员写得进去，自己改的账本过不了签名，当作没有账。"""
    raw = load_json(folder / 'ledger.json', {})
    book = raw.get('book') if isinstance(raw, dict) else None
    if isinstance(book, dict) and isinstance(raw.get('sig'), str) and hmac.compare_digest(raw['sig'], _sig(book, token)):
        return book
    return {}


def ledger_write(folder, book, token):
    tmp = folder / f'.{uuid.uuid4().hex}.tmp'
    try:
        tmp.write_bytes(json.dumps(dict(book=book, sig=_sig(book, token)), ensure_ascii=False).encode('utf-8'))
        tmp.replace(folder / 'ledger.json')
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def ledger_change(folder, token):
    # 只锁读改写这一步，不占着锁等网盘回话。
    with open(folder / 'ledger.lock', 'a+b') as f:
        if os.name == 'nt':
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX)
        book = ledger_read(folder, token)
        yield book
        ledger_write(folder, book, token)


def ledger_add(folder, path, size, is_folder=False, token='', version=None, local='', blocks=None):
    with ledger_change(folder, token) as book:
        book[path] = dict(size=size, folder=is_folder, version=version, local=local, blocks=blocks, at=time.strftime('%Y-%m-%d %H:%M:%S'))


def upload_plan(work, paths, dest, stopping=None):
    plan = []
    for text in paths:
        check_stop(stopping)
        local = local_path(work, text)
        plan.append([text, local.is_dir(), [[str(p), where, identity(os.stat(p))] for p, where in pairs(local, dest)]])
    return plan


def upload(work, scratch, plan, remote_dir, token, overwrite=False, until=None, stopping=None, skip=0, finished=None):
    """把几个本机文件或文件夹传上去。回 (传好的 [(路径, 大小)], 已有没覆盖的 [说明], 失败的 [(名, 原因)], 时间到了没传完的清单和组内位置)。"""
    folder = state_dir(work, scratch)
    done, kept, failed, left = [], [], [], []
    for n, (text, directory, files) in enumerate(plan):
        check_stop(stopping)
        top = remote(remote_dir).rstrip('/') + '/' + local_path(work, text).name
        fresh = directory and entry(top, token) is None
        for i, (name, where, expected) in enumerate(files):
            if (not n and i < skip) or (finished is not None and (n, i) in finished):
                continue
            if until is not None and time.monotonic() >= until:
                return done, kept, failed, (plan[n:], i)
            one = local_path(work, name)
            try:
                what, path, said = upload_file(one, where, token, folder, overwrite, until, stopping, expected)
            except SourceChanged:
                raise
            except Bad as error:
                check_stop(stopping)
                if str(error).startswith(EXPIRED):
                    raise
                failed.append((one.name, str(error)))
                continue
            if what == 'later':
                return done, kept, failed, (plan[n:], i)
            if finished is not None:
                finished.add((n, i))   # 同一批中间失败后，后面也可能已经传好了
            if what == 'exists':
                kept.append(said)
                continue
            size = int(said['size'])
            done.append((path, size))
            ledger_add(folder, path, size, token=token, version=_version(said),
                       local=one.resolve().relative_to(Path(work).resolve()).as_posix(), blocks=said['blocks'])
        if fresh and not failed:
            ledger_add(folder, top, 0, True, token=token)
    return done, kept, failed, left


def compare(work, locals_, remote_dir, token):
    """核对：回 [(本机文件, 网盘路径, 本机大小, 网盘大小或 None)]。"""
    cache, rows = {}, []
    for text in locals_:
        for one, where in pairs(local_path(work, text), remote_dir):
            if where not in cache:
                try:
                    cache[where] = {e['path']: e for e in listing(where, token)}
                except Missing:
                    cache[where] = {}
            path = where.rstrip('/') + '/' + one.name
            there = cache[where].get(path)
            rows.append((one, path, one.stat().st_size, None if not there or there['folder'] else there['size']))
    return rows


def remove(work, scratch, paths, token):
    """只列经核对的清单。保留旧返回格式，已删除的列表永远为空。"""
    folder = state_dir(work, scratch)
    book = ledger_read(folder, token)
    ok, refused = [], []
    # 按路径删除、改名都可能影响核对后换来的文件或整个目录，不发写请求。
    candidates = {}
    for path in paths:
        if path not in book:
            refused.append((path, '不是这个插件传上去的（账里没有），不删。要删别的请用户自己在网盘里删。'))
        elif book[path]['folder']:
            children = {k: v for k, v in book.items() if k.startswith(path + '/') and not v['folder']}
            candidates.update(children)
            if not children:
                refused.append((path, '没有能核对的上传记录，保留文件夹。'))
        else:
            candidates[path] = book[path]
    # 同目录只查一次。清单仅供用户在网盘里再次核对。
    listed = {}
    for path, old in candidates.items():
        parent = str(PurePosixPath(path).parent)
        if parent not in listed:
            try:
                listed[parent] = {e['path']: e for e in listing(parent, token)}
            except Missing:
                listed[parent] = None
        if listed[parent] is None:
            refused.append((path, '查不到所在目录，之前的删除结果不确定，请到网盘看一眼。'))
            continue
        initial = listed[parent].get(path)
        if not initial:
            refused.append((path, '网盘里已经没有这个文件了。'))
            continue
        if not old.get('version') or not old.get('local') or not old.get('blocks'):
            refused.append((path, '缺少完整上传记录，请到网盘核对。'))
            continue
        if initial['version'] != old['version']:
            refused.append((path, '无法确认还是上传时的文件，请保留。'))
            continue
        with contextlib.ExitStack() as stack:
            try:
                local = local_path(work, old['local'])
                f = stack.enter_context(locked(local))
                outside = [hashlib.md5(block).hexdigest() for block in iter(lambda: f.read(UPLOAD_CHUNK), b'')]
            except (Bad, OSError):
                refused.append((path, '本机原件无法核对，请保留。'))
                continue
            if (initial['folder'] or initial['size'] != old['size']
                    or not can_remove(old['version'], initial['version'], old['blocks'], outside)):
                refused.append((path, '网盘文件或本机原件无法核对，请保留。'))
                continue
            refused.append((path, '与上传记录相符，请到网盘核对后手动删除。'))

    def details(path):
        row = candidates.get(path)
        if not row:
            return ''
        size = f'{row["size"]} 字节' if row.get('size') is not None else '未记录'
        return f'上传时大小为 {size}，上传时间为 {row.get("at") or "未记录"}。'

    return ok, [(path, note + details(path)) for path, note in refused]


def mcp_call(tool, args, token, timeout=60):
    """调百度网盘 MCP（SSE）：先连 /sse 拿到消息地址，再 POST 请求，答复从 SSE 流里回来。"""
    box = queue.Queue()

    def explain(error):
        if isinstance(error, urllib.error.HTTPError):
            return Bad(EXPIRED if error.code in (401, 403) else f'网盘分享接口回了错误 {error.code}，稍后再试。')
        return Bad(f'连不上百度网盘的分享接口（{getattr(error, "reason", None) or type(error).__name__}）。检查网络后再试。')

    try:
        stream = opener.open(urllib.request.Request(MCP_BASE + '/sse?' + urllib.parse.urlencode(dict(access_token=token)),
                                                    headers=dict(UA, Accept='text/event-stream')), timeout=timeout)
    except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
        raise explain(error) from None

    def read():
        kind = None
        try:
            for raw in stream:
                line = raw.decode('utf-8', 'replace').rstrip('\r\n')
                if line.startswith('event:'):
                    kind = line[6:].strip()
                elif line.startswith('data:'):
                    box.put((kind, line[5:].strip()))
        except (OSError, ValueError):
            pass
        box.put(('end', ''))

    threading.Thread(target=read, daemon=True).start()

    def wait(want):
        end = time.monotonic() + timeout
        while True:
            try:
                kind, data = box.get(timeout=max(end - time.monotonic(), 0.01))
            except queue.Empty:
                raise Bad('网盘分享接口一直没回话，稍后再试。') from None
            if kind == 'end':
                raise Bad('网盘分享接口中途断了，稍后再试。')
            if want is None and kind == 'endpoint':
                return data
            if want is not None and kind == 'message':
                try:
                    said = json.loads(data)
                except (ValueError, RecursionError):
                    continue
                if isinstance(said, dict) and said.get('id') == want:
                    return said

    def post(message):
        target = urllib.parse.urljoin(MCP_BASE, endpoint)
        home = urllib.parse.urlsplit(MCP_BASE)
        there = urllib.parse.urlsplit(target)
        if (there.scheme, there.netloc) != (home.scheme, home.netloc) or there.username or there.password:   # the address the server names must stay on the server we connected to: the token goes with it
            raise Bad('网盘分享接口给了一个别的网站的地址，没有照它发（登录凭据会跟着过去）。稍后再试。')
        request = urllib.request.Request(target, data=json.dumps(message).encode('utf-8'),
                                         headers=dict(UA, **{'Content-Type': 'application/json'}))
        try:
            opener.open(request, timeout=timeout).close()
        except (urllib.error.URLError, OSError, http.client.HTTPException) as error:
            raise explain(error) from None

    try:
        endpoint = wait(None)
        post(dict(jsonrpc='2.0', id=1, method='initialize',
                  params=dict(protocolVersion='2024-11-05', capabilities={}, clientInfo=dict(name='creator-netdisk', version='1'))))
        wait(1)
        post(dict(jsonrpc='2.0', method='notifications/initialized'))
        post(dict(jsonrpc='2.0', id=2, method='tools/call', params=dict(name=tool, arguments=args)))
        said = wait(2)
    finally:
        stream.close()
    result = said.get('result')
    text = ' '.join(str(c.get('text', '')) for c in dicts(result.get('content') if isinstance(result, dict) else None))
    try:
        got = json.loads(text)
    except (ValueError, RecursionError):
        raise Bad(f'网盘分享接口回的不是能读的结果：{text[:200]}') from None
    if not isinstance(got, dict):
        raise Bad(f'网盘分享接口回的不是能读的结果：{text[:200]}')
    return got


def new_pwd():
    return ''.join(secrets.choice('abcdefghjkmnpqrstuvwxyz23456789') for _ in range(4))


def share(paths, token, days=0, pwd=None):
    """给网盘上的文件或文件夹建分享。回 (链接, 提取码)。"""
    if days not in DAYS_OK:
        raise Bad(f'分享有效期只能是 {"、".join(map(str, DAYS_OK))} 天之一（0 是永久）。')
    if pwd is not None and not re.fullmatch(r'[0-9a-zA-Z]{4}', pwd):
        raise Bad('提取码要正好 4 位，只能是字母和数字。不写就自动生成一个。')
    pwd = pwd or new_pwd()
    ids = []
    for path in paths:
        hit = entry(path, token)
        if not hit or not hit['fs_id']:
            raise Bad(f'网盘里找不到 {remote(path)}，没建分享。先用 netdisk list 看看名字。')
        ids.append(str(hit['fs_id']))
    said = answered(mcp_call('file_sharelink_set', dict(fsid_list=json.dumps(ids), period=days, pwd=pwd), token))
    data = said.get('data')
    short = data.get('short_url') if isinstance(data, dict) else None
    if not short:
        raise Bad('网盘没给分享链接，稍后再试。')
    return f'https://pan.baidu.com/s/1{short}?pwd={pwd}', pwd


JOBS = '.creator/scratch/netdisk_jobs'
MISMATCH = '后台文件清单不一致、已失效或找不到，本次没有传输。请重新选择文件和目标目录。'


def handoff(work, token, cmd, **options):
    """只交给后台一个编号。签名同时绑定工作目录、方向、所有文件和选项。"""
    key = secrets.token_hex(32)
    job = dict(work=str(Path(work).resolve()), cmd=cmd, nonce=key, finished=[], **options)
    job['sig'] = _sig(job, 'job:' + token)
    path = checked_folder(work, JOBS) / (key + '.json')
    with path.open('x', encoding='utf-8') as f:
        json.dump(job, f, ensure_ascii=False)
    return f'later @netdisk {cmd} {key}'


def later_main(argv, user_dir=None):
    """只接收前台交出的清单。没有原始清单的旧命令无法核对，必须重新选择。"""
    if len(argv) != 3 or argv[1] not in ('get', 'put') or not re.fullmatch('[0-9a-f]{64}', argv[2]):
        print('用法：later @netdisk get 或 put 加前台给的清单编号。' + MISMATCH)
        return 1
    work, cmd, key = argv
    try:
        token = read_token(user_dir or os.environ.get('CREATOR_USER_DIR', '').strip())
        path = checked_folder(work, JOBS, create=False) / (key + '.json')
        active = path.with_suffix('.running')
        if is_link(path) or not path.is_file() or os.path.lexists(active):
            raise Bad('这份清单正在执行或上次意外中断，请先核对网盘里的文件。' if os.path.lexists(active) else MISMATCH)
        try:
            path.rename(active)   # 同一目录原子改名，只有取得这张清单的进程才能开始
        except (FileNotFoundError, FileExistsError):
            raise Bad('这份清单正在执行或已完成，没有重复传输。') from None
        finished, job, failed = set(), {}, True
        try:
            failed = run_job(active, work, cmd, key, token, job, finished)
        finally:
            if failed:
                if finished and sorted(finished) != list(map(tuple, job['finished'])):
                    job['finished'] = sorted(finished)
                    job['sig'] = _sig(job, 'job:' + token)
                    save_progress(active, job)
                active.rename(path)
        if failed:
            return 1
        try:
            active.unlink()
        except OSError:
            print('已完成，编号已作废，但未能清理后台清单。')
        return 0
    except Bad as error:
        print(error)
        return 1
    except (OSError, ValueError, RecursionError):
        print('无法读取后台清单或工作文件，请检查文件和权限后重新选择。')
        return 1


def save_progress(active, job):
    # 先写完整再替换。写不进时原清单停在 .running，不能用旧进度重传。
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=active.parent, delete=False, mode='w', encoding='utf-8') as f:
            tmp = Path(f.name)
            json.dump(job, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(active)
    except OSError:
        raise Bad('没能保存上传进度，已停用这个编号。请先核对网盘里的文件。') from None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def run_job(path, work, cmd, key, token, job, finished):
    data = None if is_link(path) else load_json(path, None)
    if not isinstance(data, dict):
        raise Bad(MISMATCH)
    sig = data.pop('sig', None)
    # 老下载清单用原签名作编号。没有文件身份的老上传清单必须重选。
    if sig is None and cmd == 'get':
        sig = key
    elif data.get('nonce') != key:
        raise Bad(MISMATCH)
    if (not isinstance(sig, str) or not re.fullmatch('[0-9a-f]{64}', sig)
            or not hmac.compare_digest(sig, _sig(data, 'job:' + token))
            or data.get('work') != str(Path(work).resolve()) or data.get('cmd') != cmd):
        raise Bad(MISMATCH)
    job.update(data)
    finished.update(map(tuple, job.get('finished', [])))
    if cmd == 'put':
        plan, skip = job['left']
        current = upload_plan(work, [row[0] for row in plan], job['to'])
        if current != plan:
            present = {p: stamp for _, _, files in current for p, _, stamp in files}
            for _, _, files in plan:
                for row in files:
                    if len(row) != 3 or present.get(row[0]) != row[2]:
                        raise SourceChanged(row[0])
            raise Bad(MISMATCH)
        scratch = job['scratch']
        try:
            checked_folder(work, Path(scratch or '.creator/scratch') / STATE, create=False)
        except OSError:
            raise Bad('找不到原来的续传目录，请在前台重新上传。') from None
        done, kept, failed, _ = upload(work, scratch, current, job['to'], token, overwrite=job['overwrite'], skip=skip, finished=finished)
        print('\n'.join([f'传好了 {p}（{n} 字节）' for p, n in done] + kept + [f'没传成 {p}：{why}' for p, why in failed]) or '没有要传的。')
    else:
        done, failed, _ = download(work, job['paths'], token, into=job['into'])
        print('\n'.join([f'下好了 {p}' for p in done] + [f'没下成 {p}：{why}' for p, why in failed]) or '没有要下的。')
    return failed
