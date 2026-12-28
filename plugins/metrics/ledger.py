"""项目里的账：数据回收/跟踪单.json（要跟踪哪些作品）和 数据回收/账本.jsonl（每次取到的数，一行一条，只往后加）。
这是数据，不是授权：成员改了账不会让软件多做任何对外的事。"""
import contextlib
import json
import math
import os
import secrets
import time
from pathlib import Path

from .fetch import FIELDS

FOLDER = '数据回收'
TRACKS = '跟踪单.json'
LEDGER = '账本.jsonl'


class Bad(Exception):
    """文字直接回给调用的人。"""


def linked(path):
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction:
        return isjunction(path)
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003
    except OSError:
        return False


def folder(work, make=False):
    top = Path(work) / FOLDER
    if linked(top):   # 只查项目里面的这一层；项目文件夹自己在联接后面是用户的放法，不拦
        raise Bad(f'项目里的「{FOLDER}」是一个链接，不往里写。')
    if make:
        top.mkdir(exist_ok=True)
    return top


STALE_LOCK_S = 60


@contextlib.contextmanager
def editing(work, wait=10.0):
    """改跟踪单（读出来、加一项、存回去）的这一段只许一个命令在做：两个同时 add 或 import，后存的会把先存的那一项盖掉。
    锁是数据回收文件夹里的一个 .跟踪单.lock（建出来就算拿到），拿锁的命令崩了，一分钟后算过期。等了 wait 秒还拿不到就说一句让用户稍后再试。"""
    top = folder(work, make=True)
    path = top / '.跟踪单.lock'
    end = time.monotonic() + wait
    while True:
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except OSError:
            try:
                if time.time() - path.stat().st_mtime > STALE_LOCK_S:
                    path.unlink()
                    continue
            except OSError:
                pass
            if time.monotonic() >= end:
                raise Bad('另一个 metrics 命令正在改跟踪单，等几秒再试一次。') from None
            time.sleep(0.02)
    try:
        yield
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def clean_track(ident, row):
    """跟踪单里的一项：不是对象的丢掉；发布时间不是一个正常的数就当没写（None）；几个文字字段不是文字就当空的。手改坏了也不让别的命令崩。"""
    if not isinstance(row, dict):
        return None
    out = dict(row, id=ident, published=row.get('published') if number(row.get('published')) else None)
    for key in ('title', 'group', 'experiment'):
        out[key] = row.get(key) if isinstance(row.get(key), str) else ''
    out['platform'] = row.get('platform') if isinstance(row.get('platform'), str) and row.get('platform') else 'douyin'
    return out


def tracks(work, *, writing=False):
    path = folder(work) / TRACKS
    try:
        if linked(path):
            raise Bad('跟踪单是一个链接，不读。')
        got = json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        raise Bad('跟踪单读不出来，原文件已保留。请检查文件是否被占用或损坏。') from None
    if not isinstance(got, dict):
        raise Bad('跟踪单格式不对，原文件已保留。请检查后重试。')
    cleaned = {k: clean_track(k, v) for k, v in got.items()}
    if writing and any(not k or cleaned[k] is None or any(cleaned[k][key] != value for key, value in row.items())
                       for k, row in got.items()):
        raise Bad('跟踪单里有损坏的条目，原文件已保留。请修好后再登记或导入。')
    return {k: v for k, v in cleaned.items() if v is not None}


def save_tracks(work, rows):
    top = folder(work, make=True)
    tmp = top / f'.{TRACKS}.{os.getpid()}.{secrets.token_hex(3)}.tmp'   # 两个命令同时存，各写各的临时文件，不会写进同一个文件里
    try:
        tmp.write_bytes(json.dumps(rows, ensure_ascii=False, indent=2).encode('utf-8'))
        os.replace(tmp, top / TRACKS)
    finally:
        tmp.unlink(missing_ok=True)


def snapshots(work):
    """账本里的每一条（读不出的行跳过）。"""
    return list(iter_snapshots(work))


def iter_snapshots(work):
    path = folder(work) / LEDGER
    if linked(path):
        raise Bad('账本是一个链接，不读。')
    try:
        stream = path.open(encoding='utf-8', errors='replace')
    except FileNotFoundError:
        return
    except OSError:
        raise Bad('打不开账本，请检查文件权限后重试。') from None
    try:
        with stream as source:
            for line in source:
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, dict) and isinstance(row.get('id'), str) and number(row.get('fetched')):
                    for name in FIELDS + ('age_h',):   # 手改坏了的数（文字、负数、nan）去掉这个字段，不当成 0 也不让报告崩
                        if name in row and not (number(row[name]) and row[name] >= 0):
                            del row[name]
                    row['settled'] = row.get('settled') is True
                    if 'plays' in row:   # 没有播放数的一行没法用，也不能显示成播放 0
                        yield row
    except OSError:
        raise Bad('账本没有读完，请检查磁盘后重试。') from None


def append(work, row):
    append_many(work, [row])


def append_many(work, rows):
    """一次写进去。上一次写到一半被打断，最后一行没有换行，先补一个，不然新的一行会和那半行连在一起，两行都读不出来。"""
    top = folder(work, make=True)
    path = top / LEDGER
    if linked(path):
        raise Bad('账本是一个链接，不写。')
    lead = b''
    try:
        with open(path, 'rb') as old:
            if old.seek(0, 2):
                old.seek(-1, 2)
                lead = b'' if old.read(1) == b'\n' else b'\n'
    except OSError:
        pass
    with open(path, 'ab') as f:
        f.write(lead + ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows).encode('utf-8'))


def latest(rows, settled=True):
    """每条作品最近的一次（settled：只算满 72 小时的）：{编号: 行}。"""
    out = {}
    for row in rows:
        if settled and not row.get('settled'):
            continue
        update_latest(out, row)
    return out


def update_latest(out, row):
    if row['id'] not in out or row['fetched'] >= out[row['id']]['fetched']:
        out[row['id']] = row
