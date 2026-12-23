"""A second look at an episode that is already on the timeline. It believes only what was written there, the real film, the real recording and
the transcript, never a time the arranging code worked out for itself. What does not fit is listed, what could not be read is said to be unread."""
import bisect
import difflib
import functools
import hashlib
import json
import math
import re
import subprocess
import tempfile
import time
from pathlib import Path

from . import edit_frames, edit_source, edit_voice, story_vision as vision

SLACK = .3        # a caption may be this far off its own words
HOLD = 1.         # and may stay this long after them while nobody speaks
HZ = 200          # the recording in steps of 5 ms
LATE = .05        # when its sound begins later than this the words are timed wrong by more than a cut may be off (.03) and a word is rounded (.02)
SECONDS = 60      # for reading pictures, each time
BLACK = 24        # of 255, brightest of 64 x 36 areas. The film's own subtitle and a mark in a corner do not make it a picture
FLAT = 3          # and all of them alike: nothing there at all. With more than that between them it is a very dark scene
DIM = 40          # hardly anything to see. Counted, never listed one by one
SHOWN = 40        # findings written out in the reply, all of them are in the file


def num(x, other=0.):
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) else other


def stamp(doc):
    """What the episode shows and sounds like, on what canvas. Notes and revision numbers do not count."""
    size = [(doc.get('canvas') or {}).get(k) for k in ('fps', 'width', 'height')]
    return hashlib.sha256(json.dumps([doc.get('tracks'), size], ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def record(host, work, name):
    return host.store(work) / ('check-' + hashlib.sha256(name.encode()).hexdigest()[:14] + '.json')


# ---------- what is on the timeline ----------

def curved(name, p0, p1, s):
    """How far along a curve is, or the stretch of it from p0 to p1: `curve` and `part` in shell/cut/model.js."""
    bend = {'in': lambda p: p**3, 'out': lambda p: 1-(1-p)**3, 'in_out': lambda p: 4*p**3 if p < .5 else 1-4*(1-p)**3, 'power_up': lambda p: math.sin(math.pi*p/2), 'power_down': lambda p: 1-math.cos(math.pi*p/2)}.get(name)
    if str(name).startswith('bezier:'):
        x, y = map(float, name.split(':')[1:3])
        bend = lambda p: p*(3*(1-p)*((1-p)*x+p*y)+p*p)   # noqa: E731
    a, b = (bend(p0), bend(p1)) if bend else (0., 0.)
    return (bend(p0+(p1-p0)*s)-a)/(b-a) if b-a > 1e-12 else s


def level(c, t, prop='volume', fade='fade'):
    """How loud a clip is at a moment of the timeline, or how much of it is to be seen: `gainAt` and `alphaAt` in shell/cut/model.js."""
    at, d, v = t-num(c.get('start')), num(c.get('duration')), num(c.get(prop), 1.)
    rows = sorted((r for r in (c.get('keys') or {}).get(prop) or () if len(r) > 1), key=lambda r: r[0]) if isinstance(c.get('keys'), dict) else []
    if rows:
        i = next((i for i, r in enumerate(rows) if r[0] >= at), len(rows))
        a, b = rows[max(0, i-1)], rows[min(i, len(rows)-1)]
        v, (name, p0, p1) = b[1], (list(a[2:5])+[None]*3)[:3]
        if b[0]-a[0] > 1e-6:
            x, y = [20*math.log10(max(r[1], .001)) for r in (a, b)] if prop == 'volume' and name in ('in', 'out', 'in_out') and at < b[0] else (a[1], b[1])
            v = x+(y-x)*curved(name, p0 or 0., 1. if p1 is None else p1, (at-a[0])/(b[0]-a[0]))
            v = v if x == a[1] and y == b[1] else 10**(v/20)
    first, last = num(c.get(fade+'_in')), num(c.get(fade+'_out'))
    if first > 0 and at < first:
        low = num(c.get(fade+'_in_from'))
        v *= low+(1-low)*curved(c.get(fade+'_in_curve'), num(c.get(fade+'_in_part')), 1., max(0., at/first))
    if last > 0 and d-at < last:
        v *= 1-(1-num(c.get(fade+'_out_to')))*curved(c.get(fade+'_out_curve'), 0., num(c.get(fade+'_out_part'), 1.), 1-max(0., (d-at)/last))
    return v


def playing(c):
    """The clip, or the pieces of it that are left between silent parts (-60 dB), each as a clip of its own."""
    a, d, v = num(c.get('start')), num(c.get('duration')), num(c.get('speed'), 1.)
    if num(c.get('volume'), 1.) > .001 and not c.get('keys') and max(num(c.get('fade_in')), num(c.get('fade_out'))) <= .1:
        return [c]
    off = [z for z in join([(i/HZ, min(d, (i+1)/HZ)) for i in range(math.ceil(d*HZ)) if level(c, a+i/HZ) <= .001], 1e-6) if z[1]-z[0] > .012]
    return [dict(c, start=a+x, duration=y-x, **{'in': num(c.get('in'))+x*v}) for x, y in holes(off, d, .012)] if off else [c]


def clips(doc, kind):
    """(track, clip, start, end) of everything of this kind that really plays. A sound that falls silent on the way counts as its pieces."""
    out = []
    for t in doc.get('tracks') or ():
        if not isinstance(t, dict) or kind == 'sound' and (t.get('kind') == 'text' or t.get('muted')) or kind != 'sound' and (t.get('kind') != kind or t.get('hidden')):
            continue
        for c in t.get('clips') or ():
            if num(c.get('duration')) <= 0 or c.get('hidden'):
                continue
            if kind == 'sound' and (not c.get('media') or c.get('solid') or c.get('freeze')):
                continue
            if kind == 'video' and not (c.get('media') or c.get('solid')):
                continue
            if kind == 'text' and not str(c.get('text') or '').strip():
                continue
            for p in playing(c) if kind == 'sound' else [c]:
                out.append((t, p, num(p.get('start')), num(p.get('start'))+num(p.get('duration'))))
    return sorted(out, key=lambda r: r[2])


def used(c):
    """From where to where in its own file a clip plays."""
    a = num(c.get('in'))
    return (max(0., a-.02), a+.05) if c.get('freeze') else (a, a+num(c.get('duration'))*num(c.get('speed'), 1.))


def holes(spans, end, least):
    out, at = [], 0.
    for a, b in sorted(spans):
        if a-at > least:
            out.append((at, a))
        at = max(at, b)
    if end-at > least:
        out.append((at, end))
    return out


# ---------- pictures ----------

def rate(host, path):
    """Pictures in a second, and how many stretches may be opened at once: each holds a dozen or more full pictures in memory, 4K four times as much."""
    r = subprocess.run([host.tools()[1], '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height,avg_frame_rate', '-of', 'csv=p=0', str(path)],
                       capture_output=True, timeout=25, creationflags=host.HIDE)
    try:
        w, h, fps = r.stdout.decode('ascii', 'replace').split()[0].strip(',').split(',')[:3]
        a, _, b = fps.partition('/')
        return max(5., min(60., float(a)/float(b or 1))), max(1, min(6, 6*1920*1088//max(1, int(w)*int(h))))
    except (ValueError, IndexError, ZeroDivisionError):
        return 25., 2


@functools.lru_cache(8)
def ticking(probe, hide, path, changed):
    """The clock of a file: where it begins in us, the length of a tick, how much later than asked for a picture may be and still be taken (slackOf in
    shell/cut/export.cjs, only for a clock too coarse for the pictures, the ms of an mkv), and how long the file is."""
    r = subprocess.run([probe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=time_base,r_frame_rate:format=start_time,duration', '-of', 'json', path],
                       capture_output=True, timeout=25, creationflags=hide)
    d = json.loads(r.stdout.decode('utf-8', 'replace') or '{}')
    v, whole = (d.get('streams') or [{}])[0], d.get('format') or {}

    def number(k):
        try:
            return float(whole.get(k) or 0)
        except ValueError:
            return 0.
    try:
        (a, b), (n, m) = (map(int, v[k].split('/')) for k in ('time_base', 'r_frame_rate'))
        tick = a/b
        slack = 0. if tick > 2e-3 or n > 0 and m > 0 and m*b % (n*a) == 0 else tick/2
    except (KeyError, ValueError, ZeroDivisionError):
        tick = slack = 0.
    return round(number('start_time')*1e6), tick, slack, number('duration')


def clock_of(host, path):
    return ticking(host.tools()[1], host.HIDE, str(path), Path(path).stat().st_mtime_ns)


def missing(spans, done, least=1e-4):       # one picture played slowly is a few ms of its film
    """The parts of `spans` that are not in `done`."""
    out = []
    for a, b in spans:
        for x, y in sorted(done):
            if y <= a or x >= b:
                continue
            if x-a > least:
                out.append((a, x))
            a = max(a, y)
        if b-a > least:
            out.append((a, b))
    return out


def join(spans, gap=0.):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1]+gap:
            out[-1][1] = max(b, out[-1][1])
        else:
            out.append([a, b])
    return [tuple(x) for x in out]


def open_book(db):
    db.execute('CREATE TABLE IF NOT EXISTS shot_spans(a real, b real)')
    db.execute('CREATE TABLE IF NOT EXISTS shot_found(a real, b real, what text)')


def watch(host, work, path, spans, until, stopping):
    """Read every picture that is up at some moment of `spans`, the one already standing when a span begins too.
    Returns ([(from, to, what)], [(from, to)] not read), each picture from its own moment to the next one's. What was read once is kept."""
    np = vision.np
    vision.require_libs()
    with edit_frames.cache(host, work, path) as db:
        open_book(db)
        done = join(db.execute('SELECT a,b FROM shot_spans').fetchall(), .001)
    want = missing(join(spans, 4.), done)      # reading on through a short gap costs less than finding the next place
    if want:
        fps, most_at_once = rate(host, path)
        plain = np.zeros((36, 64), bool)
        plain[:27], plain[:7, :10], plain[:7, 54:] = True, False, False
        plain = plain.ravel()
        queue = [(a+i*20, min(b, a+(i+1)*20)) for a, b in want for i in range(max(1, math.ceil((b-a)/20-1e-6)))]
        ahead = early(path)
        speed = 2.        # seconds of film for every second that passes, a slow machine and a large picture. Measured after the first batch
        while queue and until-time.monotonic() > 1 and not stopping():
            batch, most = [queue.pop(0)], speed*min(20., .7*(until-time.monotonic()))
            while queue and speed and len(batch) < most_at_once and sum(b-a for a, b in batch)+queue[0][1]-queue[0][0] <= most:
                batch.append(queue.pop(0))
            t = time.monotonic()
            try:
                got = pictures(host, work, path, [(max(0., a-ahead), b) for a, b in batch], fps, until-t)
                for i, ((a, b), (T, _)) in enumerate(zip(batch, got)):      # a ts begins at its next whole picture, and one picture may stand for long: read more on both sides
                    if not len(T) or T[0] > a and start(a, fps) or T[-1]+3/fps < b:
                        got[i], = pictures(host, work, path, [(max(0., a-12), b+12)], fps, until-time.monotonic())
            except (subprocess.SubprocessError, OSError, ValueError):
                if len(batch) == 1:
                    break
                queue, speed = batch+queue, 0.    # one at a time from here on
                continue
            speed = sum(b-a for a, b in batch)/max(.05, time.monotonic()-t) if speed else 0.
            with edit_frames.cache(host, work, path) as db, db:
                open_book(db)
                for (a, b), (T, X) in zip(batch, got):
                    n = max(0, sum(t <= start(a, fps) for t in T)-1)      # what was read only to get there does not count
                    T, X = T[n:], X[n:]
                    if a > 12 and (T[0] > a if len(T) else a < clock_of(host, path)[3]):
                        continue                 # what stands there began even earlier: not read
                    last = T[-1]+1/fps if len(T) else a
                    T = [*(min(a, t) for t in T[:1]), *T[1:]]      # before its first picture a film shows that one
                    for t, u, x in zip(T, [*T[1:], last if last < b-2/fps else max(last, b)], X):
                        most, mid = int(x.max()), x[plain]
                        k = ('near' if int(mid.max())-int(mid.min()) > FLAT else 'black' if most <= BLACK and most-int(x.min()) <= FLAT else 'words') if mid.max() <= BLACK else (
                            'dim' if x.mean() <= 10 and np.percentile(x, 99) <= DIM else '')
                        if k:
                            db.execute('INSERT INTO shot_found VALUES(?,?,?)', (t, u, k))
                    if last < b-2/fps:
                        db.execute('INSERT INTO shot_found VALUES(?,?,?)', (last, b, 'ended'))
                    db.execute('INSERT INTO shot_spans VALUES(?,?)', (a, b))
    with edit_frames.cache(host, work, path) as db:
        open_book(db)
        done = join(db.execute('SELECT a,b FROM shot_spans').fetchall(), .001)
        found = [(a, b, k) for k in ('black', 'words', 'ended', 'near', 'dim') for a, b in join(db.execute('SELECT a,b FROM shot_found WHERE what=?', (k,)).fetchall(), .001)]
    return found, missing(join(spans), done)


def pictures(host, work, path, batch, fps, seconds):
    np = vision.np
    with tempfile.TemporaryDirectory(dir=host.store(work)) as d:
        cmd = [host.tools()[0], '-v', 'error', '-nostdin', '-y']
        for a, b in batch:
            cmd += ['-protocol_whitelist', 'file', '-threads', '2', '-skip_loop_filter', 'all', '-ss', f'{start(a, fps):.6f}', '-t', f'{b-start(a, fps):.6f}', '-i', str(path)]
        cmd += ['-filter_complex', ';'.join(f'[{i}:v:0]scale=64:36:flags=area:out_range=full,format=gray,split[p{i}][t{i}]' for i in range(len(batch)))]
        begin, tick, *_ = clock_of(host, path)
        for i in range(len(batch)):
            same = ['-fps_mode', 'passthrough', '-enc_time_base', '1:1000000', '-c:v', 'rawvideo']      # the pictures, and the moment of each in us, by the file's own clock
            cmd += ['-map', f'[p{i}]', *same, '-f', 'rawvideo', str(Path(d)/f'{i}.raw'), '-map', f'[t{i}]', *same, '-f', 'framecrc', str(Path(d)/f'{i}.txt')]
        cmd.insert(cmd.index('-y')+1, '-copyts')
        r = subprocess.run(cmd, capture_output=True, timeout=max(1., seconds), creationflags=host.HIDE)
        if r.returncode:
            raise ValueError('读不出画面')
        out = []
        for i, (a, _) in enumerate(batch):
            X = np.fromfile(Path(d)/f'{i}.raw', np.uint8).reshape(-1, 64*36)
            rows = (Path(d)/f'{i}.txt').read_text('ascii').splitlines()
            clock = next((r.split(':')[1].split('/') for r in rows if r.startswith('#tb 0:')), None)
            if clock is None:
                raise ValueError('画面的时刻读不出来')
            T = [int(r.split(',')[2])*int(clock[0])/int(clock[1]) for r in rows if r[:1] not in ('#', '')]
            T = [(round(t/tick)*tick if tick > 1e-6 else t)-begin/1e6 for t in T]
            if len(T) != len(X):
                raise ValueError('画面和时刻对不上')
            out.append((T, X))
        return out


def start(a, fps):
    return max(0., a-1.5/fps)


def rational(fps):
    """Frames in a second as the export writes them: 23.976 stands for 24000/1001."""
    near = round(fps)
    if near >= 10 and abs(fps-near) > 2e-3 and abs(fps-near*1000/1001) < 2e-3:
        return near*1000, 1001
    return (near, 1) if abs(fps-near) < 1e-6 else (round(fps*1000), 1000)


def grid(doc):
    n, d = rational(num((doc.get('canvas') or {}).get('fps'), 25.) or 25.)
    return n/d


def frames(a, b, fps):
    """The first and the last frame of a stretch of the timeline, by the very sum shell/cut/export.cjs does (trackSlots), so that both agree to the last bit."""
    n, d = rational(fps)
    return math.ceil((a-1e-6)*n/d), math.ceil((b-1e-6)*n/d)-1


def spot(c, t):
    """The moment of its file a clip stands at, `t` on the timeline."""
    return num(c.get('in')) if c.get('freeze') else num(c.get('in'))+(t-num(c.get('start')))*min(10., max(.1, num(c.get('speed'), 1.)))


def total(doc, fps):
    """How many frames the export has: it goes on to the end of the last clip, seen and heard or not."""
    return math.floor(max([num(c.get('start'))+num(c.get('duration')) for t in doc['tracks'] for c in t.get('clips') or ()], default=0.)*fps+.5)


def slots(doc, fps):
    """{number of a clip object: (its first frame, its last, where in the film the export may have jumped to for it)}: trackSlots in shell/cut/export.cjs.
    Clips of one film that follow each other are read in one go, from the place the first of them asks for."""
    out, n = {}, total(doc, fps)
    for t in doc['tracks']:
        up = sorted((c for c in t.get('clips') or () if not c.get('hidden') and num(c.get('duration')) > 1e-6), key=lambda c: num(c.get('start')))
        at = [frames(num(c.get('start')), num(c.get('start'))+num(c.get('duration')), fps) for c in up]
        jumps, before = [], None
        for c, (a, b), (then, _) in zip(up, at, [*at[1:], (math.inf, 0)]):
            b = min(b, then-1, n-1)
            if b >= a:
                jumps = [spot(c, a/fps)] if c.get('freeze') or before != (c.get('media'), a-1) else [*jumps, spot(c, a/fps)]
                before = c.get('media'), b
                out[id(c)] = a, b, jumps
    return out


def early(path):
    """How many seconds before the moment asked for a file has to be read from, here and in the export. In a ts or mpg a jump lands between two whole
    pictures, and what HEVC shows until the next one is broken."""
    return 12. if Path(str(path)).suffix.lower() in ('.ts', '.mts', '.m2ts', '.mpg', '.mpeg') else 0.


def taken(c, on, first, fps, jumps, ticks, known):
    """[(from, to, what, its first frame on the timeline, its last)]: the stretches `known` of its file a clip puts on the timeline, in the frames where it is to be seen.
    The export takes the last picture that is not later than the moment asked for, 2 us allowed and `slack` more. But it reads on from a second before the first moment,
    and that jump is rounded to a tick of the file's own clock: all that comes after is off by as much, up to half a tick, 39 us in most mp4, half a picture in an avi.
    It jumps anew every 300 seconds."""
    np, (begin, tick, slack, length), last = vision.np, ticks, first+len(on)-1
    up, off, part, out = np.array([spot(c, n/fps) for n in range(first, last+1)]), set(), round(300*fps), []
    for s in [*jumps, *(spot(c, n/fps) for n in range((first//part+1)*part, last+1, part))]:
        jump = max(0., max(0., min(s-1, length-2 if length > 0 else math.inf))-early(c.get('media')))
        off.add(round((math.floor((round(jump*1e6)+begin)/1e6/tick+.5)*tick-begin/1e6-jump if tick else 0.)+2e-6*max(1., num(c.get('speed'), 1.))+slack, 9)+1e-9)
    for x, y, k in known:
        hit = np.flatnonzero(on & np.any([(x <= up+z) & (up+z < y) for z in off], axis=0))
        if len(hit):
            out.append((x, y, k, first+int(hit[0]), first+int(hit[-1])))
    return out


# ---------- the recording ----------

def late(host, path):
    """Seconds between the beginning of a file and its first sound. Words written down from it are counted from that first sound and not from the
    beginning, in every kind of file, so with this much they are too early. A file that gives no clock at all (wav) begins with its sound. Unknown is late."""
    try:
        r = subprocess.run([host.tools()[1], '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'stream=start_time:format=start_time', '-of', 'json', str(path)],
                           capture_output=True, timeout=25, creationflags=host.HIDE)
        d = json.loads(r.stdout.decode('utf-8', 'replace'))
        sound, whole = (x.get('start_time') if x.get('start_time') != 'N/A' else None for x in (d['streams'][0], d['format']))
        return 0. if sound is whole is None else float(sound)-float(whole)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return math.inf


def levels(host, path, center):
    """Loudness of every 5 ms, and where it is above what counts as quiet there."""
    np = vision.np
    r = subprocess.run([host.tools()[0], '-v', 'error', '-nostdin', '-protocol_whitelist', 'file', '-i', str(path), '-map', '0:a:0', '-vn', '-sn', '-dn',
                        '-af', ('pan=mono|c0=FC,' if center else '')+'highpass=f=70,aresample=8000:async=1:first_pts=0', '-ac', '1', '-ar', '8000', '-f', 's16le', '-'],
                       capture_output=True, timeout=60, creationflags=host.HIDE)
    x = np.frombuffer(r.stdout[:len(r.stdout)//2*2], '<i2').astype('f4')
    n = len(x)//(8000//HZ)
    if r.returncode or not n:
        raise ValueError('录音读不出来')
    db = 10*np.log10(np.maximum((x[:n*(8000//HZ)].reshape(n, -1)**2).mean(axis=1), .001)/32768**2)
    out = np.zeros(n, bool)
    for i in range(0, n, 20):
        near = np.sort(db[max(0, i-108):i+128])
        out[i:i+20] = db[i:i+20] > min(-35., max(-59., float(near[int(.9*len(near))])-17))
    return out


def noises(loud, a, b, least=.1):
    """Stretches with sound between a and b, short dips bridged."""
    i, end, out = max(0, int(a*HZ)), min(len(loud), int(b*HZ)), []
    for k in range(i, end):
        if loud[k]:
            if out and k-out[-1][1] <= 10:
                out[-1][1] = k+1
            else:
                out.append([k, k+1])
    return [(x/HZ, y/HZ) for x, y in out if (y-x)/HZ >= least]


def characters(groups):
    """(from, to, character, first of its word, last of its word, length of the word)."""
    out = []
    for g in groups:
        for a, b, text in g['words']:
            s = edit_source.norm(text)
            out += [(a+(b-a)*j/len(s), a+(b-a)*(j+1)/len(s), c, not j, j == len(s)-1, b-a) for j, c in enumerate(s)]
    return out


def owners(lines, heard, loud):
    """Whose is each word of the recording, from the script and the transcript alone.
    Returns (index into `heard` for every script character or None, line of every heard character or None, places where nobody can tell)."""
    texts = [edit_source.norm(r['text']) for r in lines]
    ref, said = ''.join(texts), ''.join(h[2] for h in heard)
    if not ref or not said or len(ref)*len(said) > 220_000_000:
        raise ValueError('稿子和转写太长，没法逐字核')
    pairs = {}
    for a, b, n in ([(0, 0, len(ref))] if ref == said else difflib.SequenceMatcher(None, ref, said, autojunk=False).get_matching_blocks()):
        pairs.update((a+i, b+i) for i in range(n))
    at, start = [None]*len(ref), []
    solid = []
    for i, s in enumerate(texts):
        a = start[-1]+len(texts[i-1]) if start else 0
        start.append(a)
        hit = [k for k in range(a, a+len(s)) if k in pairs]
        if len(hit)*3 < len(s):    # one common word in a line that did not match is no match
            continue
        solid.append(i)
        for k in hit:
            at[k] = pairs[k]
    own, places = [None]*len(heard), []
    for i in solid:
        a, z = start[i], start[i]+len(texts[i])
        hit = [k for k in range(a, z) if at[k] is not None]
        for k in range(at[hit[0]], at[hit[-1]]+1):
            own[k] = i
        for x, y in zip(hit, hit[1:]):     # misheard inside a line: spread over what was heard there
            for k in range(x+1, y):
                at[k] = min(at[y], at[x]+max(0, round((at[y]-at[x])*(k-x)/(y-x))))
    for x, y in zip([None, *solid], [*solid, None]):
        a = start[x]+len(texts[x]) if x is not None else 0
        z = start[y] if y is not None else len(ref)
        while x is not None and at[a-1] is None:
            a -= 1
        while y is not None and at[z] is None:
            z += 1
        h0, h1 = at[a-1]+1 if x is not None else 0, at[z] if y is not None else len(heard)
        lost, free = z-a, h1-h0
        left, right = heard[h0-1][1] if h0 else 0., heard[h1][0] if h1 < len(heard) else (len(loud)/HZ if loud is not None else heard[-1][1])
        between = [i for i in range(x+1 if x is not None else 0, y if y is not None else len(lines)) if texts[i]]
        if not lost:
            continue               # words nobody wrote stay without an owner
        if lost == free:           # as many words as are missing: each is one of them, only misheard
            for k in range(lost):
                at[a+k] = h0+k
                own[h0+k] = next(i for i in range(len(lines)-1, -1, -1) if start[i] <= a+k and texts[i])
            continue
        tail, head = start[x]+len(texts[x])-a if x is not None else 0, z-start[y] if y is not None else 0
        sound = noises(loud, left+.10, right-.06) if loud is not None and not free else []
        if not between and not (tail and head) and not sound and (not free or heard[h1-1][1]-heard[h0][0] < SLACK):
            for k in range(min(lost, free)):      # those next to the line. The rest have no time of their own
                at[z-1-k if head else a+k] = h1-1-k if head else h0+k
            for k in range(h0, h1):
                own[k] = y if head else x
            continue
        ids = [lines[i]['id'] for i in ([x] if tail else [])+between+([y] if head else [])]
        places.append(dict(lines=ids, a=heard[h0][0] if free else left, b=heard[h1-1][1] if free else right, heard=''.join(h[2] for h in heard[h0:h1])[:24], none=[lines[i]['id'] for i in between]))
    return at, own, places, start, texts


# ---------- the check itself ----------

def clock(t):
    return f'{t:.2f}'


def r_id(line):
    return line['id']


def some(ids, most=8):
    return '、'.join(map(str, ids[:most]))+(f' 等 {len(ids)} 行' if len(ids) > most else '')


def voice_part(info, voice, heard, loud, wanted, find, unsure, notes):
    """Every wanted line there, once, in order. No cut inside a word, next to a word whose owner is unknown, or next to a sound nobody wrote down."""
    lines = info['lines']
    at, own, places, start, texts = owners(lines, heard, loud)
    name = {r['id']: i for i, r in enumerate(lines)}

    def where(t):
        return [(s+(t-a)/v) for s, a, b, v, _ in voice if a <= t < b]
    first, silent = {}, [r['id'] for i, r in enumerate(lines) if texts[i] and all(at[k] is None for k in range(start[i], start[i]+len(texts[i])))]
    for i, r in enumerate(lines):
        known = [k for k in range(start[i], start[i]+len(texts[i])) if at[k] is not None]
        if not known:
            continue
        spots = [where((heard[at[k]][0]+heard[at[k]][1])/2) for k in known]
        gone, twice = [k for k, s in zip(known, spots) if not s], sum(len(s) > 1 for s in spots)
        if len(gone) < len(known):
            first[r['id']] = min(s[0] for s in spots if s)
        if wanted is None:
            continue
        when = f"录音 {clock(heard[at[known[0]]][0])} 到 {clock(heard[at[known[-1]]][1])} 秒"
        if r['id'] not in wanted:
            if len(gone)*2 < len(known):
                find.append((first[r['id']], f"第 {r['id']} 行没选，却放上去了（{when}，时间线 {clock(first[r['id']])} 秒）。"))
        elif len(gone) == len(known):
            find.append((-1., f"第 {r['id']} 行整句没放上去（{when}，「{r['text'][:16]}」）。"))
        elif gone:
            words = ''.join(heard[at[k]][2] for k in gone)[:12]
            find.append((first[r['id']], f"第 {r['id']} 行少了 {len(gone)} 个字「{words}」（{when}，时间线 {clock(first[r['id']])} 秒）。"))
        if twice*2 > len(known):
            find.append((first[r['id']], f"第 {r['id']} 行放了不止一次（{when}，时间线 {'、'.join(clock(t) for t in next(s for s in spots if len(s) > 1)[:4])} 秒）。"))
    if wanted is not None:
        late, most = [], -1.
        for k in wanted:
            if k in first and first[k] < most-.02:
                late.append(k)
            most = max(most, first.get(k, most))
        if late:
            find.append((-1., f'第 {some(late)} 行的次序和要的不一样。'))
    # cuts
    edges = []
    for i, (s, a, b, v, _) in enumerate(voice):
        end = s+(b-a)/v
        before, after = voice[i-1] if i else None, voice[i+1] if i+1 < len(voice) else None
        if a > .02 and not (before and abs(before[0]+(before[2]-before[1])/before[3]-s) < .02 and abs(before[2]-a) < .02):
            edges.append((a, s, 'in'))
        if b < info['voice_duration']-.02 and not (after and abs(after[0]-end) < .02 and abs(after[1]-b) < .02):
            edges.append((b, end, 'out'))
    middles = [(h[0]+h[1])/2 for h in heard]
    gaps = [(x[1], y[0]) for x, y in zip(heard, heard[1:]) if y[0]-x[1] >= .3]
    noisy = loud is not None and len(gaps) >= 5 and sum(bool(noises(loud, a+.10, b-.06)) for a, b in gaps)*2 > len(gaps)
    if noisy:
        notes.append('这条录音的停顿里多半也有声音（底噪、音乐或环境声），切口没法用波形核，只按转写核了。')
    heads = {}                                # a pause with speech in it that nobody wrote down: the words beside it are not where the transcript has them
    for i in range(len(lines)):
        known = [at[k] for k in range(start[i], start[i]+len(texts[i])) if at[k] is not None]
        if known:
            heads.setdefault(known[0]-1, []).append((r_id(lines[i]), '开头前面'))
            heads.setdefault(known[-1], []).append((r_id(lines[i]), '末尾后面'))
    for k, who in heads.items() if loud is not None and not noisy else ():
        a, b = heard[k][1] if k >= 0 else 0., heard[k+1][0] if k+1 < len(heard) else info['voice_duration']
        extra = noises(loud, a+.10, b-.06, .25) if b-a >= .4 else []
        if b-a >= .4 and not extra:            # one or two words with a short stop between them
            extra = noises(loud, a+.10, b-.06, .15)
            extra = extra if sum(y-x for x, y in extra) >= .3 else []
        here = [t for x, y in extra for t in where((x+y)/2)]
        if here:
            unsure.append((here[0], '，'.join(f'第 {i} 行{side}' for i, side in who)+'，录音 '+'、'.join(f'{clock(x)} 到 {clock(y)}' for x, y in extra[:4])+f' 秒有人声大小的声音，转写里没有字（时间线 {clock(here[0])} 秒）。'
                           '可能是转写把这句记晚或记早了，字幕会跟着偏；也可能是没写下来的话。请听这一处，听不了就告诉用户。'))
    cuts, told = [], {}
    for t, tl, side in edges:
        cuts.append(tl)
        k = bisect.bisect_right(middles, t)      # the first word on the far side
        l, r = k-1, k
        inside = next((h for h in heard[max(0, k-2):k+2] if h[0]+.03 < t < h[1]-.03), None)
        while l >= 0 and own[l] is None:
            l -= 1
        while r < len(heard) and own[r] is None:
            r += 1
        why = []
        if inside:
            why.append(f'切在「{inside[2]}」字中间')
        elif loud is not None and not noisy and loud[max(0, int(t*HZ)-2):int(t*HZ)+2].any():
            why.append('切口上有声音')
        spare = heard[l+1:r]
        for words, cut in ((spare[:max(0, k-l-1)], side == 'in'), (spare[max(0, k-l-1):], side == 'out')):
            if words:
                text = ''.join(w[2] for w in words)[:12]
                why.append(f"旁边的「{text}」（录音 {clock(words[0][0])} 到 {clock(words[-1][1])} 秒）不知道是哪句的，"+('被切掉了' if cut else '留在这一边'))
        if loud is not None and not noisy:
            left, right = heard[l][1] if l >= 0 else 0., heard[r][0] if r < len(heard) else info['voice_duration']
            points = [left+.10, *(z for w in spare for z in (w[0]-.06, w[1]+.10)), right-.06]
            loose = [n for a, b in zip(points[::2], points[1::2]) for n in noises(loud, a, b)]
            if loose:
                why.append('旁边有声音，转写里没有字（录音 '+'、'.join(f'{clock(a)} 到 {clock(b)}' for a, b in loose[:4])+' 秒）')
        if not why:
            continue
        key = round(t, 2)
        if key in told:
            continue
        told[key] = 1
        near = [lines[own[z]]['id'] for z in (l, r) if 0 <= z < len(heard)]
        quiet = None
        if len(why) == 1 and not spare and loud is not None and l >= 0 and r < len(heard):
            free = [x/HZ for x in range(int((heard[l][1]+.03)*HZ), int((heard[r][0]-.03)*HZ)) if not loud[max(0, x-6):x+6].any()]
            quiet = min(free, key=lambda x: abs(x-t)) if free else None
        fix = f'挪到录音 {clock(quiet)} 秒是静的。' if quiet else f"把第 {'、'.join(map(str, dict.fromkeys(near)))} 行连着留，或者听过再定切在哪。" if near else '听过再定切在哪。'
        find.append((tl, f"切口，时间线 {clock(tl)} 秒（录音 {clock(t)} 秒）："+'；'.join(why)+'。'+fix))
    for z in places:
        kept = [w for i in z['lines'] for w in [first.get(i)] if w is not None] or where((z['a']+z['b'])/2)
        if wanted is not None and not set(z['lines']) & set(wanted):
            continue
        unsure.append((min(kept) if kept else -1., f"第 {some(z['lines'])} 行，录音 {clock(z['a'])} 到 {clock(z['b'])} 秒"+(f"，转写成「{z['heard']}」" if z['heard'] else '，转写里没有字')
                       +'：分不清这几个字是哪一句的'+(f"，第 {some(z['none'])} 行念没念也看不出来" if z['none'] else '')+'。请听这一处，听不了就告诉用户。'))
    return at, own, places, start, texts, cuts, where, silent, name


def caption_part(doc, info, voice, heard, found, find, unsure, notes, episode):
    """Each caption against the moment its own first and last word are spoken."""
    at, own, places, start, texts, _, where, silent, _ = found
    spoken = []
    for s, a, b, v, _ in voice:
        for i in range(len(texts)):
            for k in range(start[i], start[i]+len(texts[i])):
                if at[k] is None:
                    continue
                h = heard[at[k]]
                if a <= (h[0]+h[1])/2 < b:
                    spoken.append((texts[i][k-start[i]], s+(h[0]-a)/v, s+(h[1]-a)/v, 0. if h[3] else h[5], 0. if h[4] else h[5], i))
    tracks = {}
    for t, c, a, b in clips(doc, 'text'):
        tracks.setdefault(id(t), []).append((c, a, b, edit_source.norm(c['text'])))
    over = lambda a, b: sum(max(0., min(b, s+(y-x)/v)-max(a, s)) for s, x, y, v, _ in voice)
    begins = sorted((s+(h[0]-a)/v, s+(h[1]-a)/v) for s, a, b, v, _ in voice for h in heard if a <= (h[0]+h[1])/2 < b)
    shown, any_track = set(), False
    for rows in tracks.values():
        ref, who = ''.join(r[3] for r in rows), [n for n, r in enumerate(rows) for _ in r[3]]
        said = ''.join(x[0] for x in spoken)
        if not ref or not said or len(ref)*len(said) > 220_000_000:
            continue
        hit = {}
        for a, b, n in difflib.SequenceMatcher(None, ref, said, autojunk=False).get_matching_blocks():
            for i in range(n):
                hit.setdefault(who[a+i], []).append((a+i, b+i))
        first = {}
        for i, n in enumerate(who):
            first.setdefault(n, i)
        good = {n for n, h in hit.items() if len(h)*2 >= len(rows[n][3])}
        if len(good)*3 < sum(over(a, b)*2 > b-a for _, a, b, _ in rows):   # titles, not the words of the recording
            continue
        any_track = True
        for n, (c, a, b, text) in enumerate(rows):
            if n not in good:
                if text and over(a, b)*2 > b-a:
                    unsure.append((a, f"字幕「{str(c['text'])[:14]}」，时间线 {clock(a)} 到 {clock(b)} 秒：和这时候念的对不上字，没法核它准不准。"))
                continue
            (r0, s0), (r1, s1) = hit[n][0], hit[n][-1]
            head, tail = r0-first[n], first[n]+len(text)-1-r1
            x, y = spoken[s0], spoken[s1]
            one = max(.05, min(.4, (y[2]-x[1])/max(1, s1-s0+1)))
            begin, end = x[1]-head*one, y[2]+tail*one
            shown.update(z[5] for z in spoken[s0:s1+1])
            early, late = a-begin, b-end
            other = sum(max(0., min(b, q)-max(end+.02, p)) for p, q in begins[bisect.bisect_left(begins, (end-.5,)):bisect.bisect_left(begins, (b,))])
            wrong = []
            if abs(early) > SLACK+x[3]-.001:
                wrong.append(f"{'晚' if early > 0 else '早'}出来 {abs(early):.2f} 秒")
            if late < -SLACK-y[4]+.001:
                wrong.append(f'早收了 {-late:.2f} 秒')
            elif late > SLACK+y[4]-.001 and (other > .15 or late > HOLD+y[4]):
                wrong.append(f'多挂了 {late:.2f} 秒')
            if wrong:
                find.append((a, f"字幕「{str(c['text'])[:14]}」，时间线 {clock(a)} 到 {clock(b)} 秒："+'，'.join(wrong)+f'，应当是 {clock(begin)} 到 {clock(end)} 秒。'
                             f'跑 cut trim "{episode}" {c.get("id")} --dur {max(.1, end-begin):.2f} 和 cut move "{episode}" {c.get("id")} --at {max(0., begin):.2f}。'))
    if not any_track:
        notes.append('这一集没有口播字幕，字幕没核。')
        return False
    bare = [r['id'] for i, r in enumerate(info['lines']) if i not in shown and texts[i] and r['id'] not in silent
            and any(where((heard[at[k]][0]+heard[at[k]][1])/2) for k in range(start[i], start[i]+len(texts[i])) if at[k] is not None)]
    if bare:
        unsure.append((-1., f'第 {some(bare, 20)} 行念了，没有对上的字幕。'))
    return True


def film_part(doc, info, wanted, find):
    """The sound taken from the film: every piece that was asked for is there, and none starts or stops in the middle of a line of dialogue."""
    here = [(s, *used(c)) for _, c, s, _ in clips(doc, 'sound') if c.get('media') == info['film']]
    given = []                       # seconds the user wrote, or a short reaction: free to start and stop anywhere
    wanted = [(*w, None)[:5] for w in wanted or ()]       # from, to, group, kind, where it was put
    pairs = sorted((abs(s-(at if at is not None else s)), i, n) for i, (a, b, _, kind, at) in enumerate(wanted) for n, (s, x, y) in enumerate(here)
                   if (min(b, y)-max(a, x) > .3 if kind == 'reaction' else x-.05 <= a and b <= y+.05))
    got = {}
    for _, i, n in pairs:        # the same moment asked for twice has to be there twice
        if i not in got and not any(m == n and min(wanted[i][1], wanted[j][1])-max(wanted[i][0], wanted[j][0]) > .05 for j, m in got.items()):
            got[i] = n
    for i, (a, b, group, kind, _) in enumerate(wanted):
        same = [here[got[i]][1:]] if i in got else []
        if not same:
            find.append((-1., f'第 {group} 组原声没放上去，或者只放了一部分（原片 {clock(a)} 到 {clock(b)} 秒）。'))
        elif kind != 'voice':
            given += [z for z in same if kind == 'reaction' or abs(z[0]-a) < .05 and abs(z[1]-b) < .05]
    for s, a, b in here:
        for t, tl in ((a, s), (b, s+b-a)):
            if (a, b) in given or any(abs(t-z) < .02 for _, x, y in here if (x, y) != (a, b) for z in (x, y)):
                continue
            c = next((c for c in info['cues'] if c[0]+.15 < t < c[1]-.15), None)
            if c:
                find.append((tl, f"原声切口，时间线 {clock(tl)} 秒（原片 {clock(t)} 秒）：切在原片字幕「{str(c[2])[:20]}」的中间（{clock(c[0])} 到 {clock(c[1])} 秒）。"))


FILMED = re.compile(r'原声|现场声|同期声|原片|对白', re.I)
LAID = re.compile(r'音乐|配乐|背景乐|音效|效果|bgm|music|sfx|口播|旁白|配音|解说|voice', re.I)


def mute(host, work, media):
    """A file that has no sound in it at all. What cannot be asked counts as having some."""
    try:
        r = subprocess.run([host.tools()[1], '-v', 'error', '-show_entries', 'stream=codec_type', '-of', 'csv=p=0', str(host.inside(work, media, '画面'))],
                           capture_output=True, timeout=25, creationflags=host.HIDE)
    except (ValueError, host.Bad, OSError, subprocess.SubprocessError):
        return False
    kinds = r.stdout.decode('ascii', 'replace').replace(',', ' ').split()
    return r.returncode == 0 and 'video' in kinds and 'audio' not in kinds


def under_part(host, work, doc, info, voice, find, notes, episode):
    """While the recording speaks the film keeps quiet. What stays to be heard is named."""
    talk = join([(s, s+(b-a)/v) for s, a, b, v, _ in voice], .05)
    both, alone, silent = [], [], {}
    for t, c, a, b in clips(doc, 'sound'):
        if c.get('media') == info['voice'] or t.get('kind') == 'audio' and not (c.get('media') == info['film'] or FILMED.search(str(t.get('name') or '')) or
                                                                               Path(str(c.get('media'))).suffix.lower() in host.VIDEO and not LAID.search(str(t.get('name') or ''))):
            continue
        if silent.setdefault(c['media'], None) is None:
            silent[c['media']] = mute(host, work, c['media'])
        if silent[c['media']]:
            continue
        long = sum(max(0., min(b, y)-max(a, x)) for x, y in talk)
        (both if long >= .3 else alone).append((a, b, c.get('id'), t.get('id'), long < b-a-.3))
    for a, b, i, lane, part in both:
        how = f'只静解说开口的那几秒，跑 cut duck "{episode}" {lane} --db -60；' if part else f'静掉跑 cut set "{episode}" {i} volume=0；'
        find.append((a, f'时间线 {clock(a)} 到 {clock(b)} 秒，原片的声音和解说一起响。{how}用户点名要一起听的才留，交片时说明。'))
    hushed = sum(b > a and not any(i == z[2] for z in both+alone) for _, c, a, b in clips(doc, 'video') for i in [c.get('id')] if Path(str(c.get('media') or '')).suffix.lower() in host.VIDEO)
    notes.append(f'原片的声音：{hushed} 段画面是静的'+('，留着听的是时间线 '+'、'.join(f'{clock(a)} 到 {clock(b)} 秒' for a, b in join([z[:2] for z in alone], .05)[:20])+'。' if alone else '，没有留着听的。'))


def picture_part(host, work, doc, info, asked, find, notes, until, stopping, episode):
    """Every picture that is really used, and every moment without one. Returns how many clips are not fully read."""
    shown = clips(doc, 'video')
    np, fps, ons = vision.np, grid(doc), {}
    placed, lit = slots(doc, fps), np.zeros(total(doc, fps)+1, bool)
    lit[-1] = True
    for _, c, _, _ in shown:
        if id(c) in placed:
            first, last, _ = placed[id(c)]
            moves = any(c.get(k) for k in ('keys', 'alpha_in', 'alpha_out'))
            ons[id(c)] = np.array([level(c, n/fps, 'opacity', 'alpha') for n in range(first, last+1 if moves else first+1)]) > .1      # less than that leaves white itself black
            ons[id(c)] = np.resize(ons[id(c)], last-first+1)
            lit[first:last+1] |= ons[id(c)]
    for i in np.flatnonzero(~lit & np.append(True, lit[:-1])):
        a, b = i/fps, (i+int(np.argmax(lit[i:])))/fps
        there = [str(c.get('id')) for _, c, x, y in shown if x < b-1e-6 and y > a+1e-6]
        find.append((a, f'时间线 {clock(a)} 到 {clock(b)} 秒没有画面，出来是黑的'+(f"（片段 {'、'.join(there)} 在这里淡到或调到看不见）" if there else '')+'。请看一眼，故意的就留着；不是就补一段画面、把后面的往前接上，或者改不透明度。'))
    files, blind = {}, []
    order = {id(t): i for i, t in enumerate(doc['tracks'])}
    plain = [(order[id(t)], a, b) for t, c, a, b in shown if not any(c.get(k) for k in ('keys', 'alpha_in', 'alpha_out', 'crop', 'mask', 'scale', 'x', 'y', 'blend', 'angle', 'rotate')) and num(c.get('opacity'), 1.) > .98]
    find += [(b, f"时间线 {clock(b-num(c['transition'].get('duration'), .5)/2)} 到 {clock(b+num(c['transition'].get('duration'), .5)/2)} 秒是闪黑转场，中间是黑的。请看一眼，故意的就留着。")
             for _, c, _, b in shown if isinstance(c.get('transition'), dict) and c['transition'].get('kind') == 'black']
    dim, near, stills = 0, [], []
    for t, c, a, b in shown:
        if any(o > order[id(t)] and x <= a+.001 and b <= y+.001 for o, x, y in plain):
            continue                 # another full picture lies on top of it
        if not ons.get(id(c), lit[:0]).any():
            continue                 # nobody will see it
        if c.get('solid'):
            if str(c['solid']).lower() in ('#000', '#000000', 'black'):
                find.append((a, f"时间线 {clock(a)} 到 {clock(b)} 秒放的是一块纯黑。故意的就留着。"))
            continue
        media = str(c.get('media') or '')
        if Path(media).suffix.lower() not in host.VIDEO:
            try:
                if not host.inside(work, media, '图片').is_file():
                    raise OSError
                stills.append((a, b))
            except (ValueError, host.Bad, OSError):
                blind.append((c, a, b, '找不到文件的'))
            continue
        if c.get('reverse') or c.get('speed_curve'):
            blind.append((c, a, b, '倒放的' if c.get('reverse') else '变速曲线的'))
            continue
        files.setdefault(media, []).append((c, a, b))
    for media, rows in files.items():
        try:
            path = host.inside(work, media, '画面')
            ticks = clock_of(host, path)
            known, unread = watch(host, work, path, [(x, y+ticks[1]/2) for x, y in (used(c) for c, _, _ in rows)], until, stopping)
        except (ValueError, host.Bad, OSError, subprocess.SubprocessError, vision.cv2.error if vision.cv2 else ValueError):
            blind += [(c, a, b, '读不出来的') for c, a, b in rows]
            continue
        for c, a, b in rows:
            lo, hi = used(c)
            if any(min(hi, y)-max(lo, x) > 1e-4 for x, y in unread):
                blind.append((c, a, b, ''))
            bad = taken(c, ons[id(c)], placed[id(c)][0], fps, placed[id(c)][2], ticks, known)
            if c.get('freeze'):          # it stands on one picture: black there is black all the way
                still = next((k for _, _, k, *_ in sorted(bad, key=lambda z: z[2] in ('near', 'dim'))), '')
                if still in ('black', 'words', 'ended'):
                    find.append((a, f'时间线 {clock(a)} 到 {clock(b)} 秒是定格，停的那一帧（原片 {clock(num(c.get("in")))} 秒）是黑的。换一帧来停，或者换一个镜头。'))
                elif still == 'near':
                    near.append((a, b))
                dim += still == 'dim'
                continue
            dim += any(z[2] == 'dim' for z in bad)
            near += [(i/fps, (j+1)/fps) for *_, k, i, j in bad if k == 'near']
            bad = [z for z in bad if z[2] not in ('near', 'dim')]
            if not bad:
                continue
            what = '；'.join(f"时间线 {clock(i/fps)} 到 {clock((j+1)/fps)} 秒（原片 {clock(max(lo, x))} 到 {clock(min(hi, y))} 秒）"+dict(black='全黑', words='除了片源自带的字幕或角标，全黑', ended='片源已经没有画面')[k] for x, y, k, i, j in bad)
            mine = next((r for r in asked or () if media == info['film'] and abs(r['at']-a) < .05), None)
            new, left = None, []
            if mine and mine['hi']-mine['lo'] >= hi-lo-.001:
                found, left = watch(host, work, path, [(mine['lo'], mine['hi'])], until, stopping)
                stay = [(x, y) for x, y, k in found if k not in ('near', 'dim')]+left
                tries = [mine['lo'], mine['hi']-(hi-lo), *(z for x, y in stay for z in (y+.02, x-(hi-lo)-.02))]
                fits = [z for z in tries if mine['lo']-.001 <= z <= mine['hi']-(hi-lo)+.001 and not any(min(z+hi-lo, y)-max(z, x) > .001 for x, y in stay)]
                new = min(fits, key=lambda z: abs(z-lo)) if fits else None
            row = f"第 {'、'.join(map(str, mine['lines'][:8]))} 行的画面，" if mine and mine.get('lines') else ''
            find.append((a, f"{row}{what}。"+(f'同一句里从原片 {clock(new)} 秒起没有黑，跑 cut swap "{episode}" {c.get("id")} "{media}" --in {new:.3f}。' if new is not None else
                                              '所选的范围还没读完，再跑一次核对，看里面有没有不黑的地方。' if left else '所选的范围里躲不开，请换一个镜头。' if mine else '请换一个起点或换一个镜头。')))
        for r in asked or ():
            c = next((c for c, a, _ in rows if media == info['film'] and abs(r['at']-a) < .05 and abs(num(c.get('in'))-r['src']) < .02), None)
            if c and r.get('exact') and (r['src'] < r['lo']-.05 or used(c)[1] > r['hi']+.05) and used(c)[1]-used(c)[0] <= r['hi']-r['lo']+.001:
                find.append((r['at'], f"第 {'、'.join(map(str, r['lines'][:8]))} 行的画面用到了没选的地方（选的是原片 {clock(r['lo'])} 到 {clock(r['hi'])} 秒，放的是 {clock(r['src'])} 到 {clock(used(c)[1])} 秒）。"))
    if near:
        notes.append('画面暗得几乎看不见，但不是全黑，请看一眼：时间线 '+'、'.join(f'{clock(a)} 到 {clock(b)}' for a, b in join(near, .1))+' 秒。')
    if stills:
        notes.append(f'有 {len(stills)} 段放的是图片，这里只看视频，图片请自己看一眼：时间线 '+'、'.join(f'{clock(a)} 到 {clock(b)}' for a, b in stills[:20])+(' 秒。' if len(stills) <= 20 else ' 秒等。'))
    if dim:
        notes.append(f'另有 {dim} 段画面很暗，不是全黑，没有逐条列。')
    return blind


UNHEARD = '选的行有没有放全、切口有没有切到声音、字幕和念的字对不对得上'


def check(host, work, info, words, voice_path, episode, asked, save, stopping, seconds=SECONDS):
    """`asked` is what the build was told to make: lines, inserts, pictures. Without it, what is missing altogether cannot be seen."""
    path = host.inside(work, f'时间线/{episode}.json', '时间线')
    if not path.is_file() or path.stat().st_size > 64 << 20:
        raise ValueError(f'找不到时间线 {episode}。')
    doc = json.loads(path.read_text('utf-8-sig'))
    vision.require_libs()
    find, unsure, notes, cuts, missed, mark = [], [], [], [], [], stamp(doc)
    doc, may = edit_voice.recognise(host, work, doc, info, voice_path, [(t, c, *used(c)) for t, c, _, _ in clips(doc, 'sound')])
    if any(c.get('speed_curve') for _, c, _, _ in clips(doc, 'sound') if c.get('media') == info['voice']):
        missed.append('录音上有变速曲线，那几段念的字、切口和字幕没法核')
    voice = sorted((s, *used(c), num(c.get('speed'), 1.) or 1., c.get('id')) for _, c, s, _ in clips(doc, 'sound') if c.get('media') == info['voice'])
    if not voice:
        find.append((-1., '时间线上听不到这条录音：没放上去，或者那条轨被静音了。'))
        missed.append(UNHEARD+'、原片的声音有没有和解说一起响，都没查')
    elif may:
        missed.append(f'这条录音换过文件，没核，因为时间线上放的是「{"」「".join(may[:4])}」，软件认不出和原来那份是不是同一条。{UNHEARD}，都没查，请自己从头听一遍，对着字幕看')
    elif (behind := late(host, voice_path)) > LATE:
        missed.append('录音这份素材没查，念的字、切口和字幕对不对都不知道：'+(f'它的声音比文件开头晚 {behind:.2f} 秒' if behind < math.inf else '它的声音从第几秒开始读不出来')+'，转写里每个字的时间都不准，拿来核会冤枉也会放过。请自己从头听一遍，对着字幕看')
    else:
        loud = None
        try:
            loud = levels(host, voice_path, info.get('voice_center'))
        except (ValueError, OSError, subprocess.SubprocessError):
            missed.append('录音的波形没读出来，切口有没有切到声音没查')
        heard = characters(edit_source.read_timing(words, info['voice_duration']))
        if len(heard) > 20 and sum(h[3] for h in heard)*4 < len(heard):
            notes.append('录音只有整句的时间，没有逐词时间，句子里面切在哪、字幕准不准只能核个大概。')
        wanted = asked.get('lines') if asked else None
        if wanted is None:
            missed.append('这一集没有「留哪几行」的单子，有没有整句或整段原声丢掉没查')
        found = voice_part(info, voice, heard, loud, wanted, find, unsure, notes)
        cuts = sorted({round(t, 2) for t in found[5]})
        captioned = caption_part(doc, info, voice, heard, found, find, unsure, notes, episode)
    film_part(doc, info, asked.get('sounds') if asked else None, find)
    under_part(host, work, doc, info, voice, find, notes, episode)
    blind = picture_part(host, work, doc, info, asked.get('pictures') if asked else None, find, notes, time.monotonic()+seconds, stopping, episode)
    find.sort(key=lambda r: r[0])
    unsure.sort(key=lambda r: r[0])
    out = []
    try:
        later = stamp(json.loads(path.read_text('utf-8-sig')))
    except (OSError, ValueError):
        later = ''
    if later != mark:
        out.append(f'核对的时候时间线又改了，下面说的是改之前那一版，现在这一版没核。再跑一次 reel edit check {info["key"]} --episode "{episode}"。')
    if blind:
        out.append(f'核对没做完：还有 {len(blind)} 段画面没查，不能说没有黑画面。没查的在时间线 '+'、'.join(f"{clock(a)} 到 {clock(b)} 秒{'（'+why.rstrip('的')+'）' if why else ''}" for _, a, b, why in blind[:12])
                   +('' if len(blind) <= 12 else f' 等 {len(blind)} 段')+'。'+(f'再跑一次 reel edit check {info["key"]} --episode "{episode}" 会接着查。' if any(not r[3] for r in blind) else '这几段请自己看。'))
    if missed:
        out.append(('核对没做完：' if not blind else '另外，')+'；'.join(missed)+'。')
    if find or unsure:
        out.append('核对：'+('，'.join(filter(None, [f'{len(find)} 处要改' if find else '', f'{len(unsure)} 处说不准' if unsure else ''])))+'。改完再跑一次 '+f'reel edit check {info["key"]} --episode "{episode}"。剩下不改的，交片时逐条告诉用户。')
    elif not blind and not missed and later == mark:
        out.append('核对：画面、录音的切口'+('和字幕' if captioned else '')+'都对着原片和录音查过，没有对不上的。')
    lines = [f'要改 {i}. {s}' for i, (_, s) in enumerate(find, 1)]+[f'说不准 {i}. {s}' for i, (_, s) in enumerate(unsure, 1)]
    out += lines[:SHOWN]
    if cuts:
        notes.append('切口旁多念的单个字查不全，请听一遍这几个切口（听不了就告诉用户）：时间线 '+'、'.join(f'{t:.1f}' for t in cuts[:80])+(' 秒。' if len(cuts) <= 80 else f' 秒，一共 {len(cuts)} 个，每一个的时刻都在 '+save('-切口.txt', '\n'.join(f'{t:.2f}' for t in cuts))+'。'))
    out += notes
    if len(lines) > SHOWN:
        out.append(f'这里只写了前 {SHOWN} 条，全部在 '+save('-核对.txt', '\n'.join(lines+notes))+'。')
    keep = dict(asked or {}, episode=episode, key=info['key'], stamp=mark, left=len(blind), missed=missed, wrong=len(find), unsure=len(unsure))
    return '\n'.join(out), keep, dict(find=find, unsure=unsure, blind=len(blind), notes=notes)
