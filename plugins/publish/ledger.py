"""发布台账：放在用户自己的文件夹里（项目里的 AI 写不到），记下每份发布单做出来时的封印和发出去的状态。
项目里「发布」文件夹下的发布单只是副本：封印对不上台账、台账里没有这一份、台账说已经发过，都不发。每天发了几条也数台账，
删掉或改写项目里的发布单抹不掉。"""
import hashlib
import json
import os
import re
import secrets
import time
from contextlib import contextmanager
from pathlib import Path

from . import grant

FOLDER = '发布台账'
SID = re.compile(r'[0-9A-Za-z_.-]{1,80}')


def folder(work):
    """这个项目的台账文件夹；用户文件夹不明、或路上有链接就是 None（不信）。"""
    base = grant.user_dir()
    if base is None or not base.is_dir():
        return None
    mine = base / FOLDER / hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24]
    if any(grant._link(p) for p in (base / FOLDER, mine)):
        return None
    return mine


def _path(work, sid):
    place = folder(work)
    return place / f'{sid}.json' if place is not None and SID.fullmatch(str(sid)) and str(sid) not in ('.', '..') else None


def read(work, sid):
    path = _path(work, sid)
    try:
        if path is None or grant._link(path) or not path.is_file():
            return None
        row = json.loads(path.read_text(encoding='utf-8'))
        return row if isinstance(row, dict) and row.get('id') == sid else None
    except (OSError, ValueError):
        return None


def entries(work):
    place = folder(work)
    found = {}
    if place is not None and place.is_dir():
        for path in sorted(place.glob('*.json')):
            row = read(work, path.stem)
            if row:
                found[path.stem] = row
    return found


def write(work, row):
    """False when the user's folder cannot be written (then the sheet cannot be sent either)."""
    path = _path(work, row['id'])
    if path is None:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if grant._link(path.parent) or grant._link(path):
            return False
        tmp = path.with_name(f'.{path.stem}.{os.getpid()}.{secrets.token_hex(3)}.tmp')   # 两个任务同时写同一份，各写各的临时文件
        try:
            tmp.write_bytes(json.dumps(row, ensure_ascii=False, indent=2).encode('utf-8'))
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return True
    except OSError:
        return False


STALE_LOCK_S = 3600   # 一次发布最长：传视频 25 分钟，等跳转 10 分钟，再多是进程已经死了
ACCOUNT_LOCK_STALE_S = 60   # 同账号核对每日限额并登记发送的短锁，只包住毫秒级读数+落盘，不包上传


@contextmanager
def account_lock(work, platform, account, wait_s=15.0):
    """同一平台同一账号的每日限额核对与占额锁：防止同日不同发布单并发各自读到未超限、各自点发布。"""
    place = folder(work)
    path, got = None, False
    try:
        if place is not None:
            place.mkdir(parents=True, exist_ok=True)
            if not grant._link(place):
                tag = hashlib.sha256(f'{platform}\0{account}'.encode('utf-8')).hexdigest()[:24]
                path = place / f'.acct_{tag}.lock'
                deadline = time.monotonic() + max(0.1, wait_s)
                while True:
                    try:
                        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                        got = True
                        break
                    except OSError:
                        try:
                            if time.time() - path.stat().st_mtime > ACCOUNT_LOCK_STALE_S:
                                path.unlink(missing_ok=True)
                                continue
                        except OSError:
                            pass
                        if time.monotonic() >= deadline:
                            break
                        time.sleep(0.02)
    except OSError:
        got = False
    try:
        yield got
    finally:
        if got and path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass


@contextmanager
def sending(work, sid):
    """一张发布单同一时刻只许一个任务在发（或预检）：两个宿主、或同一条命令被交给后台两次，各自读到「还没发」，各自上传、各自点投稿，就发了两条。
    拿到了回 True，别人正拿着（一小时内的）回 False。拿锁的进程崩了，一小时后算过期。用户文件夹不明或写不进去也回 False：这时反正发不出去。"""
    place = folder(work)
    path, got = None, False
    try:
        if place is not None and SID.fullmatch(str(sid)) and str(sid) not in ('.', '..'):
            place.mkdir(parents=True, exist_ok=True)
            if not grant._link(place):
                path = place / f'.{sid}.lock'
                for _ in range(2):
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
                        break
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


def mark(work, sid, **fields):
    """The state of a sheet changed (sending, sent, …): written down here too."""
    row = read(work, sid)
    return bool(row) and write(work, dict(row, **fields))
