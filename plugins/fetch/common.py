"""fetch 各模块共用的小东西：错误类型、素材目录的安全检查、来源记录。"""
import errno
import hashlib
import json
import os
import stat
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

OUT = '素材'
RECORD = '.来源.json'   # 接在文件名后面：素材/名字.mp4.来源.json
KEEP_QUERY = ('v', 'p')   # 网址的问号后面只留这两个（视频编号、分 P），别的常带访问凭据


class Bad(Exception):
    pass


def checked_folder(work, relative, create=True):
    root = Path(os.path.abspath(work))
    folder = Path(os.path.abspath(root / relative))
    if not folder.is_relative_to(root):
        raise Bad('只能写入工作目录。')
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


def safe_url(url):
    """能写进记录、说给人听的网址：去掉账号密码、# 后面的部分，问号后面只留 v、p。"""
    parts = urlsplit(str(url).strip())
    host = parts.hostname or ''
    host = f'[{host}]' if ':' in host else host
    try:
        port = parts.port
    except ValueError:
        port = None
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k in KEEP_QUERY])
    return urlunsplit((parts.scheme, host + (f':{port}' if port else ''), parts.path, query, ''))


def now_text():
    return time.strftime('%Y-%m-%dT%H:%M:%S%z')


def human_size(count):
    for unit, size in (('GB', 2 ** 30), ('MB', 2 ** 20), ('KB', 2 ** 10)):
        if count >= size:
            return f'{count / size:.1f} {unit}'
    return f'{count} 字节'


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for block in iter(lambda: handle.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def write_record(target, url, how, info=None, **more):
    """在素材旁边写一份来源记录：网址、时间、标题、许可或版权方（页面上有才写，没有就明说没找到）。"""
    info = info or {}
    absent = '页面上没找到'
    record = {
        '网址': safe_url(info.get('webpage_url') or url),
        '取回时间': now_text(),
        '取法': how,
        '标题': info.get('title') or Path(target).name,
        '上传者': info.get('uploader') or info.get('channel') or absent,
        '许可': info.get('license') or absent,
        '版权方': info.get('copyright') or absent,
        '文件': Path(target).name,
        '大小': Path(target).stat().st_size,
        **more,
    }
    path = Path(str(target) + RECORD)
    path.write_bytes((json.dumps(record, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
    return path


def read_record(target):
    try:
        return json.loads(Path(str(target) + RECORD).read_bytes().decode('utf-8'))
    except (OSError, ValueError, RecursionError):
        return {}
