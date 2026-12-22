"""Optional local shot cache. Only an explicit index request decodes the source."""
import bisect
import math
import time
import subprocess
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import story_db, story_vision as vision

RATE = 6
WINDOW = 24


@contextmanager
def cache(host, work, film):
    file = host.store(work) / ('edit-' + story_db.video_key(work, film) + '.sqlite3')
    for suffix in ('', '-wal', '-shm', '-journal'):
        path = Path(str(file) + suffix)
        if host.is_link(path) or path.exists() and (suffix or not path.is_file() or path.stat().st_nlink > 1):
            raise ValueError('片库位置不安全，请检查本机项目。')
    db = sqlite3.connect(file, timeout=4)
    try:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA journal_mode=MEMORY')
        db.execute('CREATE TABLE IF NOT EXISTS samples(k integer primary key, stop real)')
        db.execute('CREATE TABLE IF NOT EXISTS shown_edges(t real primary key)')
        db.execute('CREATE TABLE IF NOT EXISTS boundaries(t real primary key, score real)')
        db.execute('CREATE TABLE IF NOT EXISTS pictures(t real primary key, thumb blob, vector blob)')
        yield db
    finally:
        db.close()


def analyze(db, start, stop, frames):
    cv2, np = vision.cv2, vision.np
    # Local contrast around each change suppresses camera motion and flashes.
    tiny = np.asarray([cv2.resize(im, (64, 36), interpolation=cv2.INTER_AREA) for im in frames])
    score = np.r_[0., np.abs(np.diff(tiny.astype('int16'), axis=0)).mean(axis=(1, 2, 3))]
    cuts = []
    for i, d in enumerate(score):
        if d < 14 or d < max(score[max(0,i-2):i+3]):
            continue
        nearby = np.r_[score[max(0,i-4):i],score[i+1:i+5]]
        if len(nearby) and d >= np.median(nearby)*1.65 + 5:
            cuts.append((start+i/RATE, float(d)))
    previews = []
    for i in range(0,len(frames),2):
        image = frames[i]
        ok, jpg = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not ok:
            raise ValueError('画面缩略图写入失败。')
        previews.append((start+i/RATE, jpg.tobytes(), vision.signature(image)))
    with db:
        db.executemany('INSERT OR REPLACE INTO pictures VALUES(?,?,?)', previews)
        db.executemany('INSERT OR REPLACE INTO boundaries VALUES(?,?)', cuts)
        db.execute('INSERT OR REPLACE INTO samples VALUES(?,?)', (start,stop))


def index(host, work, film, info, seconds, stopping, begin=0, end=None):
    vision.require_libs()
    ff = host.tools()[0]
    end = min(info['dur'], end if end is not None else info['dur'])
    if not 0 <= begin < end <= 86400 or not 1 <= seconds <= 60:
        raise ValueError('请用有效的片内范围，每次最多处理 60 秒钟。')
    limit = time.monotonic()+seconds
    with cache(host, work, film) as db:
        done = {row[0] for row in db.execute('SELECT k FROM samples')}
        needed = [k for k in range(int(begin//WINDOW)*WINDOW,math.ceil(end),WINDOW) if k not in done]
        count = 0
        for k in needed:
            remain = limit-time.monotonic()
            if remain < .2 or stopping():
                break
            stop = min(info['dur'], k+WINDOW)
            try:
                tail = stop == info['dur']
                frames = vision.decode(ff,film,info,k,stop-k,RATE,remain,allow_empty_tail=tail and k>0)
            except subprocess.TimeoutExpired:
                break
            if not tail and len(frames)+1 < (stop-k)*RATE:
                raise ValueError(f'{k} 秒附近的画面没有读全，请核对源文件。')
            if tail:
                stop = min(stop,k+len(frames)/RATE)
            if stopping():
                break
            try:
                if len(frames):
                    analyze(db,k,stop,frames)
                else:
                    # A container can have sound after the last picture.
                    with db:
                        db.execute('INSERT OR REPLACE INTO samples VALUES(?,?)',(k,k))
            except sqlite3.OperationalError as error:
                if 'locked' not in str(error):
                    raise
                return '片库正被读取，本批已保存的取样可复用。稍后继续取样。', len(needed)-count
            count += 1
        left = len(needed)-count
        summary = f'本地取样新增 {count} 段，范围内还剩 {left} 段。每段最多 {WINDOW} 秒。'
        if left and count:
            summary += f'本机估计还需 {math.ceil((time.monotonic()+seconds-limit)*left/count)} 秒。'
        if not left:
            last = db.execute('SELECT max(stop) FROM samples WHERE stop>k').fetchone()[0]
            if end == info['dur'] and (last is None or end-last > 1/RATE):
                summary += '容器尾部未读到画面，只使用实际读到的范围。'
        return summary, left


def scenes(db, duration):
    """IDs are the start frame plus one on the sampling grid, stable as other windows arrive."""
    # Do not join across a boundary that has already been offered for selection.
    saved = {x[0] for x in db.execute('SELECT t FROM shown_edges')}
    ranges = []
    for a, b in db.execute('SELECT k,stop FROM samples ORDER BY k'):
        if b<=a:
            continue
        if ranges and a not in saved and abs(a - ranges[-1][1]) < .01:
            ranges[-1][1] = b
        else:
            ranges.append([a,b])
    added = {t for span in ranges for t in span}-saved
    if added:
        with db:
            db.executemany('INSERT OR IGNORE INTO shown_edges VALUES(?)',((t,) for t in added))
    result = {}
    for start, stop in ranges:
        edges = [start]
        for (pt,) in db.execute('SELECT t FROM boundaries WHERE t>? AND t<? ORDER BY t', (start,stop)):
            if pt-edges[-1] >= .45 and stop-pt >= .45:
                edges.append(pt)
        edges.append(min(stop,duration))
        for a, b in zip(edges,edges[1:]):
            # Keep long uninterrupted takes searchable, without forcing a cut between them.
            pieces = max(1, math.ceil((b-a)/9))
            for j in range(pieces):
                p = a + j*(b-a)/pieces
                q = a + (j+1)*(b-a)/pieces
                if q > p:
                    result[round(p*RATE)+1] = [round(p,5),round(q,5)]
    return result


def near(shots, t):
    ids = list(shots)
    if not ids:
        return None
    k = bisect.bisect_right(ids,t,key=lambda key:shots[key][0])-1
    return ids[k] if k >= 0 and shots[ids[k]][0] <= t < shots[ids[k]][1] else None


def grid(db, shots, ids):
    """At most twelve pictures per contact sheet. Do not crop vertical footage."""
    vision.require_libs()
    cv2, np = vision.cv2, vision.np
    if not 1 <= len(ids) <= 12:
        raise ValueError('一页只放 1 至 12 格。')
    tiles = []
    for k in ids:
        a,b = shots[k]
        t = (a+b)/2
        row = db.execute('SELECT thumb FROM pictures WHERE t>=? AND t<? ORDER BY abs(t-?) LIMIT 1',
                         (a,b,t)).fetchone()
        if not row or not isinstance(row[0],bytes) or len(row[0]) > 512000:
            raise ValueError(f'镜头 {k} 缺少取样，请重新取样。')
        fr = cv2.imdecode(np.frombuffer(row[0],np.uint8),cv2.IMREAD_COLOR)
        if fr is None:
            raise ValueError('取样已损坏。')
        h,w = fr.shape[:2]
        scale = min(256/w,144/h)
        tile = np.zeros((144,256,3),np.uint8)
        x,y = max(1,round(w*scale)),max(1,round(h*scale))
        left,top = (256-x)//2,(144-y)//2
        tile[top:top+y,left:left+x] = cv2.resize(fr,(x,y),interpolation=cv2.INTER_AREA)
        for width, colour in ((4,(0,0,0)), (1,(30,255,255))):
            cv2.putText(tile,str(k),(4,20),cv2.FONT_HERSHEY_SIMPLEX,.62,colour,width,cv2.LINE_AA)
        tiles.append(tile)
    columns = min(4,len(ids))
    while len(tiles)%columns:
        tiles.append(np.zeros_like(tiles[0]))
    pixels = np.vstack([np.hstack(tiles[p:p+columns]) for p in range(0,len(tiles),columns)])
    return cv2.imencode('.jpg',pixels,[cv2.IMWRITE_JPEG_QUALITY,86])[1].tobytes()
