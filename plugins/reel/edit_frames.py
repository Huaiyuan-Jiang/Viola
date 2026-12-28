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
VECTOR_BYTES = 20 * 12 * 3   # vision.signature


@contextmanager
def cache(host, work, film):
    from . import masked
    picked, _, _ = masked.safe(work, film, 0, None, '核对片库缓存')
    if (Path(work) / picked).resolve() != Path(film).resolve():
        raise ValueError(f'请改用带遮挡的 {picked} 建片库。')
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
        db.execute('CREATE TABLE IF NOT EXISTS stuck(k integer primary key)')
        db.execute('CREATE TABLE IF NOT EXISTS boundaries(t real primary key, score real)')
        db.execute('CREATE TABLE IF NOT EXISTS pictures(t real primary key, thumb blob, vector blob)')
        db.execute('CREATE TABLE IF NOT EXISTS edges(k integer primary key, head blob, tail blob)')
        # 旧片库每隔一帧有一份小图。只补缺少的首尾，不重读整部片子。
        if vision.np is not None:
            old = list(db.execute('SELECT k, stop FROM samples WHERE stop>k AND k NOT IN (SELECT k FROM edges)'))
            with db:
                for k, stop in old:
                    def side(order):
                        rows = db.execute(f'SELECT vector FROM pictures WHERE t>=? AND t<? ORDER BY t {order} LIMIT 5', (k, stop))
                        return [v for v, in rows if isinstance(v, bytes) and len(v) == VECTOR_BYTES]
                    save_edges(db, k, side('ASC'), side('DESC')[::-1])
        yield db
    finally:
        db.close()


def is_cut(score, i):
    np = vision.np
    d = score[i]
    if d < 14 or d < max(score[max(0,i-2):i+3]):
        return False
    nearby = np.r_[score[max(0,i-4):i],score[i+1:i+5]]
    return len(nearby) and d >= np.median(nearby)*1.65 + 5


def save_edges(db, k, head, tail):
    # 每张是 signature 的 20 × 12 三通道缩图。两边哪边后到，都补算交界。
    np = vision.np
    db.execute('INSERT OR REPLACE INTO edges VALUES(?,?,?)', (k, b''.join(head), b''.join(tail)))
    for t in (k, k + WINDOW):
        pair = db.execute('SELECT a.tail,b.head FROM edges a,edges b WHERE a.k=? AND b.k=?', (t-WINDOW, t)).fetchone()
        if not pair or not all(isinstance(v, bytes) and 0 < len(v) <= 5 * VECTOR_BYTES and len(v) % VECTOR_BYTES == 0 for v in pair):
            continue
        frames = np.frombuffer(pair[0] + pair[1], dtype='uint8').reshape(-1, VECTOR_BYTES)
        score = np.abs(np.diff(frames.astype('int16'), axis=0)).mean(axis=1)
        i = len(pair[0]) // VECTOR_BYTES - 1
        if is_cut(score, i):
            db.execute('INSERT OR REPLACE INTO boundaries VALUES(?,?)', (t, float(score[i])))


def analyze(db, start, stop, frames):
    cv2, np = vision.cv2, vision.np
    # Local contrast around each change suppresses camera motion and flashes.
    tiny = np.asarray([cv2.resize(im, (64, 36), interpolation=cv2.INTER_AREA) for im in frames])
    score = np.r_[0., np.abs(np.diff(tiny.astype('int16'), axis=0)).mean(axis=(1, 2, 3))]
    cuts = [(start+i/RATE, float(d)) for i, d in enumerate(score) if is_cut(score, i)]
    previews = []
    for i in range(0,len(frames),2):
        image = frames[i]
        ok, jpg = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 82])
        if not ok:
            raise ValueError('画面缩略图写入失败。')
        previews.append((start+i/RATE, jpg.tobytes(), vision.signature(image)))
    with db:
        save_edges(db, start, [vision.signature(im) for im in frames[:5]], [vision.signature(im) for im in frames[-5:]])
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


def look(host, work, film, info, spans, seconds, stopping):
    """Sample the blocks under `spans` for at most `seconds`: (how many there was no time for, [(from, to)] that cannot be sampled).
    A block that will not open, or that takes longer than a whole round, is remembered, so asking again always gets further."""
    until = time.monotonic()+seconds
    wanted = sorted({k for a,b in spans if a < min(b,info['dur']) for k in range(int(a//WINDOW)*WINDOW,math.ceil(min(b,info['dur'])),WINDOW)})
    with cache(host,work,film) as db:
        done = {k for (k,) in db.execute('SELECT k FROM samples')}
        stuck = {k for (k,) in db.execute('SELECT k FROM stuck')}
    late,tried = 0,False
    for k in wanted:
        if k in done or k in stuck:
            continue
        left = int(until-time.monotonic())
        if left < 1 or stopping():
            late += 1
            continue
        whole,tried = not tried,True
        try:
            if not index(host,work,film,info,left,stopping,k,min(k+WINDOW,info['dur']))[1]:
                continue
            slow = whole and not stopping() and time.monotonic() >= until-1
        except (ValueError,OSError,subprocess.SubprocessError):
            slow = True
        if not slow:
            late += 1
            continue
        stuck.add(k)
        with cache(host,work,film) as db, db:
            db.execute('INSERT OR REPLACE INTO stuck VALUES(?)',(k,))
    return late,[(k,min(k+WINDOW,info['dur'])) for k in wanted if k in stuck and k not in done]


def cuts(db):
    """Every recorded change of picture, also the ones too close together to split a shot at. The time is the first sample that shows the
    new picture, so the cut itself lies within one sample before it."""
    return [t for (t,) in db.execute('SELECT t FROM boundaries ORDER BY t')]


def unseen(db, duration):
    """The parts of the film that were never sampled: [(from, to)]. Nobody knows whether they are black."""
    done, out = {k for (k,) in db.execute('SELECT k FROM samples')}, []
    for k in range(0,math.ceil(duration),WINDOW):
        if k in done:
            continue
        if out and out[-1][1] == k:
            out[-1][1] = min(k+WINDOW,duration)
        else:
            out.append([k,min(k+WINDOW,duration)])
    return [tuple(x) for x in out]


def ended(db, duration):
    """Where the file goes on without a picture: [(from, to)]. The last picture lies within one sample before the end that was recorded."""
    rows = [(k,stop) for k,stop in db.execute('SELECT k,stop FROM samples') if min(k+WINDOW,duration)-stop > 1/RATE]
    return [(max(k,stop-1/RATE),min(k+WINDOW,duration)) for k,stop in rows]


def dark(db, spans):
    """Black stretches in the sampled pictures around `spans`: [(from, to)]. A title card or a fade between two scenes is no picture for a line."""
    cv2, np = vision.cv2, vision.np
    out, last = [], -1.
    for a, b in sorted(spans):
        a = max(a, last)
        for t, thumb in db.execute('SELECT t,thumb FROM pictures WHERE t>=? AND t<? ORDER BY t', (a,b)):
            image = cv2.imdecode(np.frombuffer(thumb,np.uint8),cv2.IMREAD_GRAYSCALE)
            if image is None or image.mean() > 6 or np.percentile(image,99) > 24:
                continue
            if out and t-out[-1][1] < .01:
                out[-1][1] = t+2/RATE
            else:
                out.append([t,t+2/RATE])
        last = max(last,b)
    return [tuple(x) for x in out]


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
