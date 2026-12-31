"""cut 改时间线时的三样旁边的东西：锁、现场记录、谁在剪。都放在项目的 .creator/cut/ 里。

- 锁 <集名>.lock：一次只让一条命令改这一集。用系统的文件锁（和核心 events.claim 同一个做法），拿着它的程序死了锁自己就没了，不会留下没人放的锁。
- 现场记录 <集名>.live.jsonl：一行一条，只往后加；aim 是要去改哪里了，done 是改完了，fail 是没改成。why 是这一步为什么这么做（fail 行是没改成的原因）。
  页面靠它画光标、写「在做什么、为什么」。
- 谁在剪 <集名>.busy.json：每位成员一条，记它这一轮活的编号、动过哪几条轨。页面靠它（加上活还在不在跑）决定用户能不能改；
  命令靠它判轨道归属：别人这一轮活还在跑、又动过的轨，你不能改。
"""
import json
import os
import time
import uuid
from copy import deepcopy
from itertools import chain
from pathlib import Path

from .main import Bad

try:
    import msvcrt
except ImportError:   # 不是 Windows
    msvcrt = None
    import fcntl

HOME = '.creator'
ROTATE = 2000     # 现场记录多过这么多行，前面的挪进 <集名>.live.1.jsonl
BEAT_S = 30       # 活的心跳文件多少秒没改过就算那件活不在了（和核心 events.alive 一样）
TITLES = {'viola': 'Viola'}


def folder(work):
    """项目的 .creator/cut/。它（或 .creator）是指到项目外面的链接、目录联接时不用它：插件只写工作目录里面（插件约定第 3 条）。"""
    root = Path(os.path.realpath(work))
    box = Path(work) / HOME / 'cut'
    for part in (Path(work) / HOME, box):
        if part.exists() and not Path(os.path.realpath(part)).is_relative_to(root):
            raise Bad(f'项目里的 {part.relative_to(work).as_posix()} 指到了项目外面，改时间线的命令不往那里写。请用户把它换成普通文件夹。')
    box.mkdir(parents=True, exist_ok=True)
    if not Path(os.path.realpath(box)).is_relative_to(root):
        raise Bad('项目里的 .creator/cut 指到了项目外面，改时间线的命令不往那里写。请用户把它换成普通文件夹。')
    return box


def plain_file(path):
    """要写的这个文件是不是项目里自己的一份：不存在、或者是只有一个名字的普通文件（不是链接、不是硬链接到别处的）。"""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return True
    import stat
    return stat.S_ISREG(st.st_mode) and st.st_nlink <= 1


def pace_s():
    """单步放锁后或连续落段之间留给光标的时间。CREATOR_CUT_PACE_MS 能改，测试里设 0。"""
    try:
        return max(0.0, float(os.environ.get('CREATOR_CUT_PACE_MS', '200')) / 1000)
    except ValueError:
        return 0.2


def wait_s():
    try:
        return max(0.1, float(os.environ.get('CREATOR_CUT_WAIT_S', '10')))
    except ValueError:
        return 10.0


class Busy(Exception):
    """等了这么久还拿不到锁。"""


class Lock:
    """with Lock(work, 集名): 这一段里只有这一条命令在改这一集。等不到就抛 Busy。"""

    def __init__(self, work, name, wait=None):
        self.path, self.wait, self.file = folder(work) / f'{name}.lock', wait_s() if wait is None else wait, None

    def __enter__(self):
        end = time.monotonic() + self.wait
        while True:
            try:
                f = open(self.path, 'a+b')
            except PermissionError:   # 软件那一半（shell/cut/project-take.cjs）锁着这一集时，锁文件一时打不开：和锁不上一样，等
                if time.monotonic() >= end:
                    raise Busy() from None
                time.sleep(0.02)
                continue
            try:
                f.seek(0)
                if msvcrt:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.file = f
                return self
            except OSError:
                f.close()
            if time.monotonic() >= end:
                raise Busy()
            time.sleep(0.02)

    def __exit__(self, *_):
        f, self.file = self.file, None
        try:
            f.seek(0)
            if msvcrt:
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            pass
        f.close()


def save(path, data):
    """先写临时文件再换名：读的人永远读到一整份。页面正好在读、换名一时不成时，等一下再试。"""
    path = Path(path)
    tmp = path.with_name(f'{path.name}.{uuid.uuid4().hex[:8]}.tmp')   # 换名换掉的是名字本身：原来是链接的，换完就是项目里自己的一份
    tmp.write_bytes(data)
    for n in range(100):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if n == 99:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.03)


def load(path, default=None):
    """读一份 JSON；没有、读坏了回 default。别人正好在换名换上新的一份时（Windows 上一时打不开）等一下再读，最多一秒。"""
    for n in range(40):
        try:
            return json.loads(Path(path).read_text(encoding='utf-8-sig'))
        except PermissionError:
            if n == 39:
                return default
            time.sleep(0.025)
        except (OSError, ValueError):
            return default


def _clips(doc):
    """编号必须能唯一定位。遇到旧工程重号，不把改动猜给其中一个片段。"""
    tracks, clips = set(), {}
    for track in doc['tracks']:
        tid = track['id']
        if tid in tracks:
            return None
        tracks.add(tid)
        for clip in track['clips']:
            cid = clip['id']
            if cid in clips:
                return None
            clips[cid] = (tid, clip)
    return clips


def snapshot(doc, me):
    """在集锁内、试算前留住旧值。只为有任务号的成员记录落点。"""
    if not me.get('seat') or me['seat'] == 'owner' or type(me.get('job')) is not int or me['job'] < 1:
        return None
    if doc is None:
        return 0, {}
    try:
        return doc['revision'], deepcopy(_clips(doc))
    except RecursionError:
        # 旧工程的附加字段可能嵌套很深。无法核对时不标归属，剪辑命令照常执行。
        return None


def clip_changes(before, doc):
    """只描述这一版实际变动的编号和时间线位置，不把片段内容写进现场记录。"""
    if before is None:
        return {}
    rev, old = before
    new = _clips(doc)
    if old is None or new is None or doc['revision'] != rev + 1:
        return {}
    changes, count, size = [], 0, 0
    # 和页面 diffDocs 一样，先按新时间线顺序列新增和修改，再按旧顺序列删除。
    for cid in chain(new, (k for k in old if k not in new)):
        if old.get(cid) == new.get(cid):
            continue
        count += 1
        # store.live 首次读最后 64 KiB，后续分块读。大批量也不能让一整行卡住读取。
        if len(changes) >= 128 or size >= 32768:
            continue
        prev_track, prev = old.get(cid, (None, {}))
        track, clip = new.get(cid, (prev_track, prev))
        if cid not in new:
            kind = op = 'remove'
        elif cid not in old:
            kind = op = 'add'
        else:
            kind = 'change'
            if prev.get('media') != clip.get('media'):
                op = 'swap'
            elif prev['duration'] != clip['duration'] or prev.get('in', 0) != clip.get('in', 0):
                op = 'trim'
            elif prev_track != track or prev['start'] != clip['start']:
                op = 'move'
            else:
                op = 'set'
        item = dict(type=kind, op=op, clip=cid, track=track, at=clip['start'], dur=clip['duration'],
                    fromTrack=prev_track, fromAt=prev.get('start'), fromDur=prev.get('duration'))
        size += len(json.dumps(item)) + 2
        if size <= 32768:
            changes.append(item)
    return dict(baseRev=rev, changeCount=count, changes=changes)


def note(work, name, me, phase, op, track=None, clip=None, at=None, dur=None, what='', why='', **more):
    """往现场记录里加一行。要在拿着这一集的锁时调：几位同时写也不会两行搅在一起，换文件也不会丢行。"""
    path = folder(work) / f'{name}.live.jsonl'
    if not plain_file(path):   # 链接、硬链接：往里追加会写到别处去。换成项目里自己的一份再写（原来那份留着改名，不删）
        os.replace(path, path.with_name(f'{name}.live.{uuid.uuid4().hex[:6]}.linked'))
    row = dict(t=round(time.time(), 3), seat=me['seat'], title=me['title'], job=me['job'], phase=phase, op=op, track=track, clip=clip,
               at=at, dur=dur, what=what, why=why or '', **more)
    try:
        if path.stat().st_size > ROTATE * 60:
            with path.open('rb') as f:
                full = sum(1 for _ in f) >= ROTATE
            if full:
                os.replace(path, path.with_name(f'{name}.live.1.jsonl'))
    except OSError:
        pass
    with open(path, 'a', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(row, ensure_ascii=False) + '\n')
    return row


def running(work, job, seat=None):
    """这一轮活还在不在跑：项目的 .creator/jobs/<编号>/ 里还没有 result.json，那里 job.json 写的心跳文件 30 秒内改过、里面是进程号。
    和页面上的退回读法是同一条。给了 seat 时还要那件活就是这一位的（编号万一被别的活用了，不把轨算到别人头上）。"""
    if not isinstance(job, int) or isinstance(job, bool):
        return False
    record = Path(work) / HOME / 'jobs' / str(job)
    if not record.is_dir() or (record / 'result.json').exists():
        return False
    info = load(record / 'job.json') or {}
    if seat is not None and info.get('seat') != seat:
        return False
    beat = info.get('beat')
    try:
        if not beat or time.time() - os.path.getmtime(beat) >= BEAT_S:
            return False
        return type(json.loads(Path(beat).read_text(encoding='utf-8-sig'))) is int
    except PermissionError:   # 心跳正被写着、一时打不开：是新的，算在跑（和核心 events.owner 一样）
        return True
    except (OSError, ValueError):
        return False


def owners(work, name, me, tracks):
    """{轨: 那位成员的记录}：别的成员这一轮活还在跑、又动过的轨。"""
    seats = (load(folder(work) / f'{name}.busy.json') or {}).get('seats') or {}
    out = {}
    for seat, info in seats.items():
        if seat == me['seat'] or not isinstance(info, dict) or not running(work, info.get('job'), seat):
            continue
        for t in info.get('tracks') or []:
            if t in tracks:
                out[t] = dict(info, seat=seat)
    return out


def register(work, name, me, tracks=()):
    """这位成员在剪这一集：第一次登记进来，之后刷新 last，加上它这次动的轨。换了一轮活（编号不同）就重新记。
    用户自己在命令行发的（核心给的 seat 是 owner）不登记：用户不是「在剪的成员」，页面不该因为它上锁。"""
    if not me['seat'] or me['seat'] == 'owner':
        return
    path = folder(work) / f'{name}.busy.json'
    doc = load(path) or {}
    seats = doc.get('seats') if isinstance(doc.get('seats'), dict) else {}
    now = round(time.time(), 3)
    old = seats.get(me['seat'])
    if not isinstance(old, dict) or old.get('job') != me['job']:
        old = dict(since=now, tracks=[])
    mine = [t for t in old.get('tracks') or [] if isinstance(t, str)]
    mine += [t for t in tracks if t and t not in mine]
    seats[me['seat']] = dict(title=me['title'], job=me['job'], since=old.get('since', now), last=now, tracks=mine)
    save(path, json.dumps(dict(seats=seats), ensure_ascii=False, indent=1).encode('utf-8'))


def who(ctx, work):
    """{seat, title, job}：是哪位成员、这一轮活的编号、用户看到的称呼。
    先认 ctx 里的 seat、job、title（核心在 serve 里给；用户自己发的 seat 是 owner）；老的核心没给时
    从 ctx['emit'] 绑着的那件活的记录目录（.creator/jobs/<编号>/）反查 job.json 里的 seat。
    都没有（不是成员在干活时发的）就是空的：照样能改，只是不登记谁在剪。"""
    seat, job, title = ctx.get('seat'), ctx.get('job'), ctx.get('title')
    if not seat or job is None:
        record = record_of(ctx.get('emit'))
        if record is not None:
            job = int(record.name) if job is None else job
            seat = seat or (load(record / 'job.json') or {}).get('seat')
    job = int(job) if isinstance(job, (int, str)) and str(job).isdigit() else None
    if seat and not title:
        info = ((load(Path(work) / HOME / 'project.json') or {}).get('seats') or {}).get(seat)
        title = (info or {}).get('title') if isinstance(info, dict) else None
        title = title or TITLES.get(seat) or seat
    return dict(seat=seat or None, title=title or 'AI', job=job)


def record_of(emit):
    """核心给的 emit 是 `lambda kind, **f: record and events.emit(record, …)`：record 是这件活的记录目录，名字是活的编号。"""
    for cell in getattr(emit, '__closure__', None) or ():
        try:
            value = cell.cell_contents
        except ValueError:
            continue
        if isinstance(value, Path) and value.name.isdigit() and value.parent.name == 'jobs':
            return value
    return None
