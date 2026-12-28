"""只读项目里的普通文件。先逐层检查，再核对打开的文件。"""
import hashlib
import os
import re
import stat
from contextlib import contextmanager
from pathlib import Path

from . import live
from .main import Bad, junction_or_link
from .ops import project_entry

UNSAFE = '请使用项目里的普通文件和文件夹。'
WHOLE = {}   # 整份读过的指纹（whole_print）


def _plain(path, directory, names=False):
    info = path.lstat()
    if (getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or stat.S_ISLNK(info.st_mode) or junction_or_link(path)):
        raise Bad(UNSAFE)
    if directory:
        if not stat.S_ISDIR(info.st_mode):
            raise Bad(UNSAFE)
    elif names and stat.S_ISREG(info.st_mode):
        return info
    elif stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
        from .link_words import two_names
        raise Bad(two_names(path.name))
    elif not live.plain_file(path) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise Bad(UNSAFE)
    return info


def root(work):
    work = Path(work)
    if not work.is_absolute() or work.drive.startswith('\\\\') or '..' in work.parts:
        raise Bad(UNSAFE)
    for part in reversed([work, *work.parents]):
        _plain(part, True)
    return work


def checked(work, rel, directory=False, names=False):
    """names：这份文件在电脑上有别的名字（硬链接）也行。只给看素材画面用，和 cut add、cut export 收的一样；要写的文件、时间线和记录一律不行。"""
    parts = str(rel).replace('\\', '/').split('/')
    here = root(work)
    for i, name in enumerate(parts):
        if (not name or name.endswith((' ', '.')) or re.search(r'[<>:"|?*\x00-\x1f]', name)
                or re.fullmatch(r'(?i)(con|aux|nul|prn|conin\$|conout\$|com[0-9¹²³]|lpt[0-9¹²³])',
                                name.split('.')[0].rstrip(' '))):
            raise Bad(UNSAFE)
        here /= name
        info = _plain(here, directory or i < len(parts) - 1, names)
    if project_entry(work, here.relative_to(work)) != here:
        raise Bad(UNSAFE)
    return here, info


@contextmanager
def opened(work, rel):
    path, before = checked(work, rel)
    with path.open('rb') as f:
        actual = os.fstat(f.fileno())
        if (actual.st_nlink != 1 or not os.path.samestat(before, actual)
                or not os.path.samestat(actual, checked(work, rel)[1])):
            raise Bad(UNSAFE)
        yield f


def read(work, rel, limit):
    with opened(work, rel) as f:
        if os.fstat(f.fileno()).st_size > limit:
            raise Bad('文件太大，无法预览。')
        data = f.read(limit + 1)
        if len(data) > limit:
            raise Bad('文件太大，无法预览。')
        return data


def text(work, rel):
    return read(work, rel, 16 << 20).decode('utf-8-sig')


def manifests(work):
    """不要用递归 glob。先确认是普通目录，才列下一层。"""
    found = []
    pending = [Path('.creator/scratch')]
    while pending:
        rel = pending.pop()
        try:
            directory, _ = checked(work, rel, True)
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name == 'manifest.json' and rel.parent.name == 'material':
                        try:
                            item = rel / entry.name
                            found.append((checked(work, item)[1].st_mtime_ns, item))
                        except (OSError, Bad):
                            continue
                    elif entry.is_dir(follow_symlinks=False):
                        pending.append(rel / entry.name)
        except (OSError, Bad):
            continue
    return [item for _, item in sorted(found)]


def stream_print(f):
    size = os.fstat(f.fileno()).st_size
    h = hashlib.sha1(str(size).encode())
    h.update(f.read(1 << 20))
    if size > 2 << 20:
        f.seek(-(1 << 20), 2)
        h.update(f.read(1 << 20))
    return h.hexdigest()


def fingerprint(work, media):
    with opened(work, media) as f:
        return stream_print(f)


def still(work, media, row, full, short):
    """media 现在的内容是不是修音记这一笔时的那份（和 material 的 sheet.still 同一个规矩）。有整份指纹就比整份；
    老记录只有头尾的就比头尾；都没记的核不了，照旧认。文件已经不在的也照旧认：没有别的录音顶着它的名字。"""
    path = root(work) / media
    if not os.path.lexists(path) and path.resolve().is_relative_to(root(work).resolve()):
        return True
    with opened(work, media) as f:
        if row.get(full):
            return whole_print(f) == row[full]
        return not row.get(short) or stream_print(f) == row[short]


def whole_print(f):
    """打开着的这份文件整份的指纹。几个 GB 的视频读一遍要几十秒，文件号、大小、修改时间都没变就用上次算好的。"""
    def mark():
        info = os.fstat(f.fileno())
        return f.name, info.st_ino, info.st_size, info.st_mtime_ns
    key = mark()
    if key in WHOLE:
        return WHOLE[key]
    f.seek(0)
    got = hashlib.file_digest(f, 'sha256').hexdigest()
    if mark() == key:   # 读的时候还有人在写：这次算的不留
        WHOLE[key] = got
    return got


def ends_print(f):
    """老版 material 给 64 MB 以上的录音记的指纹：大小和头尾各 4 MB（plugins/material/main.py _old_trace）。没那么大的当时就是整份，回空。"""
    size, part = os.fstat(f.fileno()).st_size, 4 << 20
    if size <= 64 << 20:
        return ''
    h = hashlib.sha256(str(size).encode())
    for at in (0, size - part):
        f.seek(at)
        h.update(f.read(part))
    return h.hexdigest()


def material_print(work, media):
    """和 material 转写时记在清单里的指纹同一个算法（plugins/material/main.py fingerprint）：不管多大都是整份。"""
    with opened(work, media) as f:
        return whole_print(f)


def transcribed(work, media, info):
    """这份转写清单（info）写的是不是 media 现在的内容。先比便宜的：老版只记了头尾的，读 8 MB 就认得出，认不出才整份读。
    用户说过没换过的（confirmed_sha256）只认那时记下的整份：头尾一样、中间后来换了的不算。"""
    given, sure = info.get('fingerprint'), info.get('confirmed_sha256')
    with opened(work, media) as f:
        return bool(not sure and given and ends_print(f) == given) or whole_print(f) in (given, sure)


def save_new(work, name, data):
    """文件名由插件生成。只在已核实的项目根目录新建，不建中间目录。"""
    if not re.fullmatch(r'(?:口播清单_[0-9a-f]{16}\.tsv|剪口试听_[0-9a-f]{16}\.wav)', name):
        raise Bad(UNSAFE)
    path = root(work) / name
    if not live.plain_file(path) or os.path.lexists(path) or project_entry(work, name) != path:
        raise Bad('文件已存在，没有覆盖。')
    with path.open('xb') as f:
        info = checked(work, name)[1]
        if not os.path.samestat(os.fstat(f.fileno()), info):
            raise Bad(UNSAFE)
        f.write(data)
    return name
