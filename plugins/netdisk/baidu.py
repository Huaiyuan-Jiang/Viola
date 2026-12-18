"""百度网盘列目录和下载（开放平台 xpan 接口，只用标准库）。授权令牌由用户自己放进用户文件夹；这里只读，从不续期、不刷新。"""
import hashlib
import hmac
import http.client
import json
import os
import queue
import secrets
import stat
import tempfile
import threading
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path, PurePosixPath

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


def listing(path, token):
    """[dict(path, name, size, folder, fs_id)]。百度一次最多回 PAGE 项，满一页就接着往后取，直到取完或到 MAX_ROWS。"""
    rows, start = [], 0
    while True:
        said = call(FILE_API, dict(method='list', dir=remote(path), start=start, limit=PAGE, order='name'), token)
        got = said.get('list') or []
        if not isinstance(got, list):
            raise Bad(UNREADABLE)
        rows += [dict(path=e.get('path'), name=e.get('server_filename'), size=whole(e.get('size')), folder=bool(e.get('isdir')), fs_id=e.get('fs_id'))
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
        raise Bad(f'网盘里找不到 {path}。先用 netdisk list {parent} 看看名字。')
    if hit['folder']:
        raise Bad(f'{path} 是文件夹。先用 netdisk list {path} 看里面有什么，再一个个文件下。')
    return hit


def checked_folder(work, relative, create=True):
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
            publish = os.rename if os.name == 'nt' else os.link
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
    path = Path(text)
    path = path if path.is_absolute() else root / path
    if not path.exists():
        raise Bad(f'本机找不到 {text}。检查名字，相对路径是从工作目录起算的。')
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


def block_md5s(path):
    md5s = []
    with open(path, 'rb') as f:
        while block := f.read(UPLOAD_CHUNK):
            md5s.append(hashlib.md5(block).hexdigest())
    return md5s


def multipart(data):
    mark = uuid.uuid4().hex
    body = (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="blob"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode()
            + data + f'\r\n--{mark}--\r\n'.encode())
    return body, f'multipart/form-data; boundary={mark}'


def upload_file(local, remote_dir, token, folder, overwrite=False, until=None):
    """传一个文件。回 (结果, 远端路径, 说明)：结果是 done、exists、later 之一，出错抛 Bad。done 的说明是大小（字符串）。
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
    mtime = local.stat().st_mtime_ns
    md5s = block_md5s(local)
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
    with open(local, 'rb') as f:
        for i in range(len(md5s)):
            if i in mine['done']:
                continue
            if until is not None and time.monotonic() >= until:
                return 'later', target, f'{local.name} 传了 {len(mine["done"])}/{len(md5s)} 片，时间到了，已传好的记下了。'
            f.seek(i * UPLOAD_CHUNK)
            body, kind = multipart(f.read(UPLOAD_CHUNK))
            for attempt in range(3):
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
    key.unlink(missing_ok=True)
    return 'done', made.get('path') or target, str(size)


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
    (folder / 'ledger.json').write_bytes(json.dumps(dict(book=book, sig=_sig(book, token)), ensure_ascii=False).encode('utf-8'))


def ledger_add(folder, path, size, is_folder=False, token=''):
    book = ledger_read(folder, token)
    book[path] = dict(size=size, folder=is_folder, at=time.strftime('%Y-%m-%d %H:%M:%S'))
    ledger_write(folder, book, token)


def upload(work, scratch, locals_, remote_dir, token, overwrite=False, until=None):
    """把几个本机文件或文件夹传上去。回 (传好的 [(路径, 大小)], 已有没覆盖的 [说明], 失败的 [(名, 原因)], 时间到了没传完的 [本机路径])。"""
    folder = state_dir(work, scratch)
    done, kept, failed, left = [], [], [], []
    for n, text in enumerate(locals_):
        local = local_path(work, text)
        top = remote(remote_dir).rstrip('/') + '/' + local.name
        fresh = local.is_dir() and entry(top, token) is None
        cut = False
        for one, where in pairs(local, remote_dir):
            if until is not None and time.monotonic() >= until:
                cut = True
                break
            try:
                what, path, said = upload_file(one, where, token, folder, overwrite, until)
            except Bad as error:
                if str(error).startswith(EXPIRED):
                    raise
                failed.append((one.name, str(error)))
                continue
            if what == 'later':
                cut = True
                break
            if what == 'exists':
                kept.append(said)
                continue
            done.append((path, int(said)))
            ledger_add(folder, path, int(said), token=token)
        if cut:
            return done, kept, failed, [text] + list(locals_[n + 1:])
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
    """只删这个插件自己传上去、记在账里的东西。回 (删掉的, 不让删的 [(路径, 原因)])。"""
    folder = state_dir(work, scratch)
    book = ledger_read(folder, token)
    ok, refused = [], []
    for path in paths:
        if path in book:
            ok.append(path)
        else:
            refused.append((path, '不是这个插件传上去的（账里没有），不删。要删别的请用户自己在网盘里删。'))
    if ok:
        said = answered(send(FILE_API, dict(method='filemanager', opera='delete', **{'async': 0}), token, form=dict(filelist=json.dumps(ok))))
        bad = [i for i in dicts(said.get('info')) if i.get('errno') and i.get('errno') != -9]
        if bad:
            raise Bad(f'网盘没删成（errno {bad[0].get("errno")}），稍后再试。')
        for path in ok:
            for k in [k for k in book if k == path or k.startswith(path.rstrip('/') + '/')]:
                del book[k]
        ledger_write(folder, book, token)
    return ok, refused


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


def later_main(argv, user_dir=None):
    """later.py 用：WORK get 网盘路径… [--into 文件夹]，或 WORK put 本机路径… --to 网盘目录 [--overwrite]。不设期限一直做完。"""
    user_dir = user_dir or os.environ.get('CREATOR_USER_DIR', '').strip()
    rest = list(argv[2:])
    over = '--overwrite' in rest
    if over:
        rest.remove('--overwrite')
    opts = {}
    for name in ('--into', '--to'):
        if name in rest and rest.index(name) + 1 < len(rest):
            at = rest.index(name)
            opts[name] = rest[at + 1]
            del rest[at:at + 2]
    cmd = argv[1] if len(argv) > 1 else ''
    if len(argv) < 3 or cmd not in ('get', 'put') or not rest or (cmd == 'put' and '--to' not in opts):
        print('用法：later.py 工作目录 get 网盘路径… [--into 文件夹]；later.py 工作目录 put 本机路径… --to 网盘目录 [--overwrite]')
        return 1
    try:
        token = read_token(user_dir)
        if cmd == 'put':
            done, kept, failed, _ = upload(argv[0], None, rest, opts['--to'], token, overwrite=over)
            print('\n'.join([f'传好了 {p}（{n} 字节）' for p, n in done] + kept + [f'没传成 {p}：{why}' for p, why in failed]) or '没有要传的。')
            return 1 if failed else 0
        done, failed, _ = download(argv[0], [remote(p) for p in rest], token, into=opts.get('--into'))
    except Bad as error:
        print(error)
        return 1
    print('\n'.join([f'下好了 {p}' for p in done] + [f'没下成 {p}：{why}' for p, why in failed]) or '没有要下的。')
    return 1 if failed else 0
