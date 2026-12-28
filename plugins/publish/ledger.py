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
from datetime import datetime
from pathlib import Path

from . import grant
from .checks import BJ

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


def identity(cfg):
    name = str(cfg.get('账号编号') or cfg.get('页面上的账号名') or '').strip()
    return hashlib.sha256(name.encode()).hexdigest() if name else ''


def copy_of(work, sid):
    """项目里发布单的副本。只拿来认是哪条片，不拿来放行。"""
    try:
        got = json.loads((Path(work) / '发布' / f'{sid}.json').read_text(encoding='utf-8'))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _film(row, copy, sheet):
    """这一行记的是不是 sheet 这条片：True、False，看不出是 None。"""
    digest = sheet['files'][sheet['video']][-1]
    if row.get('video_hash'):
        return row['video_hash'] == digest
    if not copy:
        return None
    try:
        was = copy['files'][copy['video']][-1]
    except (KeyError, TypeError, IndexError):
        was = None
    if isinstance(was, str):
        return was == digest
    return copy.get('title') == sheet['title'] or copy.get('video') == sheet['video']


def made_at(row):
    """这份发布单什么时候做的。早先的台账没有记到秒，用它写着的分钟。"""
    if isinstance(row.get('prepared_at'), (int, float)):
        return row['prepared_at']
    try:
        return datetime.strptime(str(row.get('created')), '%Y-%m-%d %H:%M').replace(tzinfo=BJ).timestamp()
    except ValueError:
        return 0


def earlier(work, sheet, cfg):
    """同一条片在这个账号上点过发布的记录，用户所有的项目都看：结果还没查清的、用户看过说没有的（cleared 是记下的时间）、
    做好这张单以后已经发出去的（sent）。别的片、别的账号不算。
    读不出来的记录只影响它自己的项目；早先没记成片指纹的，也只在自己的项目里能认出是哪条。"""
    place = folder(work)
    if place is None or not place.parent.is_dir():
        raise OSError('ledger')
    rows, digest = entries(work), sheet['files'][sheet['video']][-1]
    made = made_at(rows.get(sheet['id'], {}))
    known = {tuple(k[:3]): k[-1] for row in rows.values() if row.get('video_hash') == digest for k in row.get('cleared') or [] if len(k) == 4}
    found = []
    for project in sorted(place.parent.iterdir()):
        mine = project.name == place.name
        try:
            if not project.is_dir() or grant._link(project):
                continue
            paths = sorted(project.glob('*.json'))
        except OSError:
            if mine:
                raise
            continue
        for path in paths:
            row, copy = None, copy_of(work, path.stem) if mine else {}
            try:
                if not grant._link(path):
                    row = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError, RecursionError):
                pass
            broken = not isinstance(row, dict)
            if broken:
                if not mine or copy and copy.get('platform') != sheet['platform']:
                    continue
                row = {}
            elif row.get('platform') != sheet['platform'] or not (row.get('account') == sheet['account'] or row.get('user_hash') and row['user_hash'] == identity(cfg)):
                continue
            same, since, state = _film(row, copy, sheet), _sent_at(row, path), row.get('state')
            sent = state in ('sent', 'scheduled') and since > made and (same or row.get('title') == sheet['title'])
            cleared = row.get('cleared_at') if state == 'prepared' else known.get((project.name, path.stem, since))
            if not sent and (same is False or same is None and not mine or not (broken or cleared or state in ('sending', 'sent_unconfirmed'))):
                continue
            found.append(dict(path=path, sid=path.stem, place=project.name, mine=mine, broken=broken, same=same and not broken, since=since, row=row, sent=sent, cleared=cleared,
                              title=row.get('title') or copy.get('title') or (sheet['title'] if same else ''),
                              project=Path(work).name if mine else str(row.get('project') or '')))
    return found


def _sent_at(row, path):
    if isinstance(row.get('sent_t'), (int, float)):
        return row['sent_t']
    try:
        return datetime.strptime(str(row.get('sent_at')), '%Y-%m-%d %H:%M:%S').replace(tzinfo=BJ).timestamp()
    except ValueError:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0


def busy(one):
    """这条记录的那张单，是不是还有任务正拿着（正在等平台的结果）。"""
    try:
        return time.time() - (one['path'].parent / f'.{one["sid"]}.lock').stat().st_mtime <= STALE_LOCK_S
    except OSError:
        return False


def clear(work, sheet, found, now):
    """用户去平台看过，这条片没发出去：同一条片的记录改回还没发，认不出是哪条片的只对这条片不再拦。回有没有都记下。"""
    done, skip = True, []
    for one in found:
        if one['same']:
            done = _put(one['path'], dict(one['row'], state='prepared', sent_at='', time='', sent_t=one['since'], cleared_at=now)) and done
        else:
            skip.append([one['place'], one['sid'], one['since'], now])
    if skip:
        row = read(work, sheet['id']) or {}
        done = mark(work, sheet['id'], video_hash=sheet['files'][sheet['video']][-1], cleared=(row.get('cleared') or []) + skip) and done
    return done


def write(work, row, create=False):
    """False when the user's folder cannot be written (then the sheet cannot be sent either)."""
    path = _path(work, row['id'])
    return path is not None and _put(path, row, create)


def _put(path, row, create=False):
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if grant._link(path.parent) or grant._link(path):
            return False
        tmp = path.with_name(f'.{path.stem}.{os.getpid()}.{secrets.token_hex(3)}.tmp')   # 两个任务同时写同一份，各写各的临时文件
        try:
            tmp.write_bytes(json.dumps(row, ensure_ascii=False, indent=2).encode('utf-8'))
            if not create:
                os.replace(tmp, path)
            elif os.name == 'nt':
                os.rename(tmp, path)
            else:
                os.link(tmp, path)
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
                tag = hashlib.sha256(platform.encode('utf-8')).hexdigest()[:24]  # 同一账号可能起了不同的别名
                path = place.parent / f'.acct_{tag}.lock'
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
