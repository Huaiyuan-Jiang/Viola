"""定时事项的存放：用户文件夹里的 定时/<项目路径的哈希>/<编号>.json。项目里的成员写不到用户文件夹，所以改不了时间也改不了要做的话
（和发布插件的台账同一个办法）。每一项里记着项目文件夹的位置，宿主不用先打开项目就知道哪些项目有定时。"""
import hashlib
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

FOLDER = '定时'
ID = re.compile(r'T\d{1,5}')
MAX_ITEMS = 20   # 一个项目最多这么多项


def user_dir(explicit=None):
    """用户文件夹：调用的人给的（base），或者环境变量 CREATOR_USER_DIR 指的地方；都没有就是 None（不猜）。成员的命令是核心桌子替它设的变量，
    无头服务把它当 base 传进来，窗口的桥接进程起来时自己设（shell/interface_bridge.py 的 give_user_folder）。"""
    raw = str(explicit) if explicit else os.environ.get('CREATOR_USER_DIR', '').strip()
    return Path(raw) if raw else None


def link(path):
    """符号链接或 Windows 目录联接。"""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction:
        return isjunction(path)
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003
    except OSError:
        return False


def identity(work):
    try:
        outer = Path(work).stat()
        home = (Path(work) / '.creator').stat()
        if outer.st_ino and home.st_ino:
            return ':'.join(map(str, (outer.st_dev, outer.st_ino, home.st_dev, home.st_ino, getattr(home, 'st_birthtime_ns', 0))))
    except OSError:
        pass
    return None


def belongs(work, row):
    if row.get('project_id'):
        return row['project_id'] == identity(work)
    return _was_here(work, row)


def _was_here(work, row):
    """0.1.35 和更早定的事项没有记是哪个项目。这个位置上的项目在定它以前就有，就还是那个项目，照常做。后来在同一个位置新建的项目不认。"""
    made = row.get('created_at')
    if isinstance(made, bool) or not isinstance(made, (int, float)):
        return False
    try:
        home = (Path(work) / '.creator').stat()
    except OSError:
        return False
    born = getattr(home, 'st_birthtime', None)
    if born is None and os.name == 'nt':
        born = home.st_ctime   # 早一点的 Python 在 Windows 上把建立的时刻放在这里
    return born is not None and born <= made + 1   # 事项里的时刻是四舍五入到秒的


def key(work):
    return hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24]


def folder(work, base=None):
    """这个项目的事项文件夹；用户文件夹不明、或路上有链接就是 None（不信）。"""
    base = user_dir(base)
    if base is None or not base.is_dir():
        return None
    mine = base / FOLDER / key(work)
    return None if any(link(p) for p in (base / FOLDER, mine)) else mine


def _path(work, ident, base=None):
    place = folder(work, base)
    return place / f'{ident}.json' if place is not None and ID.fullmatch(str(ident)) else None


def read(work, ident, base=None):
    path = _path(work, ident, base)
    try:
        if path is None or link(path) or not path.is_file():
            return None
        row = json.loads(path.read_text(encoding='utf-8'))
        return row if isinstance(row, dict) and row.get('id') == ident else None
    except (OSError, ValueError):
        return None


def items(work, base=None):
    """{编号: 事项}，按编号顺序。"""
    place = folder(work, base)
    found = {}
    if place is not None and place.is_dir():
        for path in sorted(place.glob('T*.json'), key=lambda p: (len(p.stem), p.stem)):
            row = read(work, path.stem, base)
            if row:
                found[path.stem] = row
    return found


def write(work, row, base=None, *, create=False):
    """False：用户文件夹写不进去（不明或路上有链接）。先写临时文件再整个换上，写到一半不会留下半份。"""
    path = _path(work, row['id'], base)
    if path is None:
        return False
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if link(path.parent) or link(path):
            return False
        tmp = path.with_name(f'.{path.stem}.{os.getpid()}.{secrets.token_hex(3)}.tmp')   # 两个宿主、或宿主和用户的命令同时写，各写各的临时文件
        tmp.write_bytes(json.dumps(row, ensure_ascii=False, indent=2).encode('utf-8'))
        if not create:
            os.replace(tmp, path)
        elif os.name == 'nt':
            os.rename(tmp, path)
        else:
            os.link(tmp, path)
        return True
    except OSError:   # 只读、被别的程序占着：说「没写成」，由调用的人决定怎么办
        return False
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def delete(work, ident, base=None):
    path = _path(work, ident, base)
    try:
        if path is None or link(path) or not path.is_file():
            return False
        path.unlink()
        return True
    except OSError:
        return False


def next_id(work, base=None):
    place = folder(work, base)
    used = [int(p.stem[1:]) for p in place.iterdir()
            if p.suffix.lower() == '.json' and ID.fullmatch(p.stem.upper())] if place and place.is_dir() else []
    if max(used, default=0) >= 99999:
        return ''
    return f'T{max(used, default=0) + 1}'


def claim(work, ident, due, base=None):
    """这一次（某事项的某个钟点）谁先建成这个文件谁做；建不成就是别的宿主已经在做。"""
    place = folder(work, base)
    if place is None:
        return False
    try:
        place = place / '.认领'
        place.mkdir(parents=True, exist_ok=True)
        if link(place):
            return False
        if not re.fullmatch(r'T\d{1,5}(?:-[0-9a-f]{32})?', ident):
            return False
        fd = os.open(place / f'{ident}-{int(due)}', os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except OSError:
        return False
    prune(place)
    return True


def unclaim(work, ident, due, base=None):
    """这一次没做成（事项文件写不进去）：把认领还回去，下一轮还能再试。不还的话这一项会永远卡在这个钟点上。"""
    place = folder(work, base)
    try:
        if re.fullmatch(r'T\d{1,5}(?:-[0-9a-f]{32})?', ident) and place is not None and not link(place / '.认领'):
            (place / '.认领' / f'{ident}-{int(due)}').unlink(missing_ok=True)
    except OSError:
        pass


KEEP_CLAIMS_S = 3 * 86400


def prune(place):
    """认领文件做完就没用了（下次的钟点已经往后挪），每个钟点留一个，不清的话每 5 分钟一次的事项一天攒两百多个。"""
    try:
        old = time.time() - KEEP_CLAIMS_S
        for path in place.iterdir():
            if not path.name.endswith('.lock') and path.stat().st_mtime < old:
                path.unlink(missing_ok=True)
    except OSError:
        pass


STALE_LOCK_S = 30


@contextmanager
def locked(work, name, base=None, wait=3.0):
    """改一项事项（或新建）的那几毫秒里只许一个人：宿主在做完记账、用户在暂停或删除，两边读了写、写了读，后写的会盖掉先写的。
    拿到了回 True；等了 wait 秒还是别人拿着就回 False（调用的人决定放弃还是重来）。拿锁的进程崩了，30 秒以后算过期，可以直接换掉。"""
    place = folder(work, base)
    path, got = None, False
    try:
        if place is not None:
            place = place / '.认领'
            place.mkdir(parents=True, exist_ok=True)
            if not link(place):
                path = place / f'{name}.lock'
                end = time.monotonic() + wait
                while True:
                    try:
                        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                        got = True
                        break
                    except OSError:
                        try:
                            if time.time() - path.stat().st_mtime > STALE_LOCK_S:
                                path.unlink()
                                continue
                        except OSError:
                            pass
                        if time.monotonic() >= end:
                            break
                        time.sleep(0.02)
    except OSError:
        got = False
    try:
        yield got
    finally:
        if got:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


def append_line(path, line):
    """往 .jsonl 末尾加一行。上一次写到一半（最后一行没有换行）先补一个换行，不然新的一行和那半行粘在一起，两行都读不出来。"""
    lead = b''
    try:
        with open(path, 'rb') as old:
            if old.seek(0, 2):
                old.seek(-1, 2)
                lead = b'' if old.read(1) == b'\n' else b'\n'
    except OSError:
        pass
    with open(path, 'ab') as f:
        f.write(lead + line.encode('utf-8') + b'\n')


def projects(base=None):
    """用户文件夹里有定时事项的所有项目：[(项目文件夹, {编号: 事项})]。事项文件里写着项目的位置。"""
    base = user_dir(base)
    top = None if base is None else base / FOLDER
    out = []
    try:
        if top is None or not top.is_dir() or link(top):
            return out
        for mine in sorted(top.iterdir()):
            if not mine.is_dir() or link(mine):
                continue
            rows = {}
            for path in sorted(mine.glob('T*.json')):
                try:
                    if link(path):
                        continue
                    row = json.loads(path.read_text(encoding='utf-8'))
                except (OSError, ValueError):
                    continue
                if isinstance(row, dict) and row.get('id') == path.stem and ID.fullmatch(path.stem) and isinstance(row.get('work'), str):
                    rows[path.stem] = row
            if rows:
                out.append((next(iter(rows.values()))['work'], rows))
    except OSError:
        pass
    return out
