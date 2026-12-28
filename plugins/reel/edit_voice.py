"""Which files on the timeline are the chosen recording under another name: a copy, a cleaned one, one saved in another format.
Only a file that keeps the recording's own times may stand in for it. One that may be it but cannot be trusted that far is named, never judged."""
import copy
import filecmp
import hashlib
import json
import re
import subprocess
import threading
from pathlib import Path

from . import story_vision as vision

LEDGER = '.creator/scratch/audiofix/来源.jsonl'   # what audiofix made out of what: plugins/audiofix/main.py remember()
SAME = .05        # seconds a file may be longer or shorter than the one it was made from
STEP = 100        # loudness, so many times a second
WINDOW = 10       # seconds compared at a time
SHIFT = 5         # steps a window may lie beside its place, as much as edit_check.LATE lets pass. Taking noise away alone moves the sound by 2 or 3
LOST = 10         # steps in a row that are loud in the recording and silent in the file: a word was taken out
EACH, MOST = .7, .85     # how alike every window, and half of them, have to be at their own place
BRIEF, PART = 150, .55   # and how alike every second and a half with words in it: another sentence hardly shows in ten seconds
FOUND = .8        # and how alike one is that lies somewhere else in the recording
FILES = 6         # so many are listened to
SPOKEN = re.compile(r'口播|旁白|录音|配音|人声|解说|讲解|主讲|voice|\bvo\b|narrat|speech', re.I)
MUSIC = re.compile(r'音乐|配乐|背景乐|音效|效果|bgm|music|sfx', re.I)


def print_of(path):
    """Size and both ends of a file, the way audiofix writes it down."""
    size = path.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with open(path, 'rb') as f:
        h.update(f.read(1 << 20))
        if size > 2 << 20:
            f.seek(-(1 << 20), 2)
            h.update(f.read())
    return h.hexdigest()


def ledger(host, work):
    try:
        path = host.inside(work, LEDGER, '来源')
        if path.stat().st_size > 5 << 20:
            return []
        rows = []
        for line in path.read_text('utf-8').splitlines():
            try:
                rows.append(json.loads(line))
            except (ValueError, RecursionError):
                continue
        return [r for r in rows if isinstance(r, dict)]
    except (OSError, ValueError, host.Bad):
        return []


def descent(host, work, rows, media, wanted, original, mark):
    """'same': the recording itself, or made from it in steps that kept its length. 'made': made from it, the length is another. '' when nothing says so."""
    same = True
    try:
        path = host.inside(work, media, '录音')
        here = print_of(path)
        if here == mark:             # that looked at both ends only
            return 'same' if filecmp.cmp(path, original, shallow=False) else ''
        for _ in range(6):
            if here == mark:
                return 'same' if same else 'made'
            row = next((r for r in reversed(rows) if r.get('print') == here), None)
            if row is None:
                return ''
            same = same and abs(float(row['src_s'])-float(row['out_s'])) <= SAME
            source = str(row.get('src') or '').replace('\\', '/')
            here = row.get('source_print') or (mark if source == wanted else print_of(host.inside(work, source, '录音')))
    except (OSError, ValueError, KeyError, TypeError, host.Bad):
        pass
    return ''


def energy(host, path, center, cutoff, step):
    np = vision.np
    args = [host.tools()[0], '-v', 'error', '-nostdin', '-protocol_whitelist', 'file', '-dts_delta_threshold', '1000000', '-i', str(path),
            '-map', '0:a:0', '-vn', '-sn', '-dn', '-af',
            ('pan=mono|c0=FC,' if center else '') + f'highpass=f={cutoff},aresample=8000:async=1:first_pts=0',
            '-ac', '1', '-ar', '8000', '-f', 's16le', '-']
    size = 8000 // step
    blocks, rest = [], b''
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=host.HIDE) as proc:
        timer = threading.Timer(60, proc.kill)
        timer.daemon = True
        timer.start()
        try:
            while chunk := proc.stdout.read(2 * size * 1024):
                buf = rest + chunk
                n = len(buf) // (2 * size) * size
                rest = buf[n*2:]
                if n:
                    x = np.frombuffer(buf, '<i2', count=n).astype('f4')
                    blocks.append((x.reshape(-1, size)**2).mean(axis=1))
            if proc.wait() or not blocks:
                raise ValueError('录音读不出来')
        finally:
            timer.cancel()
            if proc.poll() is None:
                proc.kill()
    return np.concatenate(blocks)


def loudness(host, path, center=False):
    np = vision.np
    db = 10*np.log10(np.maximum(energy(host, path, center, 100, STEP), .1))
    return np.maximum(db-np.percentile(db, 95), -30.)


def alike(w, x):
    """How alike a stretch is to every place of x it can lie on, -1 to 1."""
    np = vision.np
    n = len(w)
    if len(x) < n:
        return np.zeros(1)
    w, x = w-w.mean(), x.astype('f8')-x.mean()
    size = 1 << int(np.ceil(np.log2(len(x)+n)))
    both = np.fft.irfft(np.fft.rfft(x, size)*np.conj(np.fft.rfft(w, size)), size)[:len(x)-n+1]
    s, q = (np.concatenate(([0.], np.cumsum(z))) for z in (x, x*x))
    spread = np.sqrt(np.maximum(q[n:]-q[:-n]-(s[n:]-s[:-n])**2/n, 0.)*(w*w).sum())
    return both/np.maximum(spread, n)          # two silences are not alike


def compare(mine, original, spans):
    """'same' when all that is played of a file lies at its own place in the recording, 'made' when half of it is found somewhere in there, or ''."""
    np = vision.np
    here, windows, cut = [], [], False
    end = len(original) if 0 < len(mine)-len(original) <= .1*STEP else len(mine)      # a format may add a little at the end
    for a, b in spans:
        a, b = max(0, int(a*STEP)), min(end, int(b*STEP))
        k = max(1, round((b-a)/(WINDOW*STEP)))
        windows += [(a+(b-a)*i//k, a+(b-a)*(i+1)//k) for i in range(k)]
    windows = [(a, b) for a, b in windows if b-a >= STEP and max(z[a:b].std() if len(z) >= b else 0. for z in (mine, original)) > 2]
    if sum(b-a for a, b in windows) < 2*STEP:
        return ''
    wide = np.pad(original, 2*SHIFT, constant_values=-30.)
    for a, b in windows:
        around = alike(mine[a:b], wide[a:b+4*SHIFT])
        here.append(around.max() if abs(int(around.argmax())-2*SHIFT) <= SHIFT else -1.)
        x, y = original[a:b], mine[a:b][:len(original[a:b])]
        for gone in ((x > -12) & (y < -27), (y > -12) & (x < -27)):          # words taken out, words put in
            cut = cut or len(gone) >= LOST and np.convolve(gone, np.ones(LOST), 'valid').max() >= LOST
    for a, b in spans:
        for i in range(max(0, int(a*STEP)), min(end, int(b*STEP))-BRIEF+1, BRIEF//6):
            if cut:
                break
            w, x = mine[i:i+BRIEF], wide[i+SHIFT:i+3*SHIFT+BRIEF]
            cut = max((w > -12).sum(), (x > -12).sum()) >= LOST and max(w.std(), x.std()) > 2 and alike(w, x).max() < PART     # loud noise in a pause is no words
    if min(here) >= EACH and np.median(here) >= MOST and not cut:
        return 'same'
    some = [w for w in windows if w[1]-w[0] >= 3*STEP]           # shorter sounds are alike by chance
    some = some[::max(1, -(-len(some)//12))]
    return 'made' if some and sum(alike(mine[a:b], original).max() >= FOUND for a, b in some)*2 >= len(some) else ''


def over(c, spans):
    """Whether more than half of a clip plays while one of `spans` does."""
    a, d = float(c.get('start') or 0), float(c.get('duration') or 0)
    return sum(max(0., min(a+d, y)-max(a, x)) for x, y in spans) > d/2


def recognise(host, work, doc, info, original, playing):
    """`playing`: (track, clip, from, to in its own file) of all that is heard. Returns the timeline with the recording's own name in place of every file
    that is it or may be it, and the names of those that only may be. When it is nowhere, whatever a narration track plays may be it.
    What sounds together with the recording is a layer on it, not in its place."""
    wanted, files, may, strange = info['voice'], {}, [], []
    spans = lambda rows: [(float(c.get('start') or 0), float(c.get('start') or 0)+float(c.get('duration') or 0)) for c in rows]   # noqa: E731
    here = spans(c for _, c, _, _ in playing if c['media'] == wanted)
    other = [r for r in playing if r[0].get('kind') == 'audio' and r[1]['media'] not in (wanted, info['film']) and not over(r[1], here)]
    for t, c, a, b in other:
        files.setdefault(c['media'], []).append((str(t.get('name') or ''), a, b))
    if not files:
        return doc, may
    try:
        mark = print_of(original)
    except OSError:
        mark = None
    rows = ledger(host, work)
    kin = {m: descent(host, work, rows, m, wanted, original, mark) if mark else '' for m in files}
    sure = {m for m in files if kin[m] == 'same'}
    alone = not sure and not here
    spoken = {m: any(SPOKEN.search(n) for n, _, _ in z) for m, z in files.items()}
    asked = [m for m, z in files.items() if m not in sure and (kin[m] or spoken[m] or Path(m).suffix.lower() not in host.VIDEO and (alone or not any(MUSIC.search(n) for n, _, _ in z)))]
    asked.sort(key=lambda m: (not kin[m], not spoken[m], -sum(b-a for _, a, b in files[m])))
    voice = None
    for i, m in enumerate(asked):
        found = None
        if i < FILES:
            try:
                path = host.inside(work, m, '录音')
                if path.is_file():
                    voice = loudness(host, original, info.get('voice_center')) if voice is None else voice
                    found = compare(loudness(host, path), voice, [(a, b) for _, a, b in files[m]])
            except (OSError, ValueError, subprocess.SubprocessError, host.Bad):
                pass
        if found == 'same':
            sure.add(m)
        elif found == 'made' or kin[m]:
            may.append(m)
        elif spoken[m]:
            strange.append(m)
    if not here:
        may += strange
    put = []         # (track, clip, start) of all that is taken for the recording: of two files that sound together only the surer one
    for m in sorted(sure, key=lambda m: -sum(b-a for _, a, b in files[m]))+may:
        mine = [(t, c) for t, c, _, _ in other if c['media'] == m and not over(c, here)]
        here = here+spans(c for _, c in mine)
        put += [(id(t), m, *spans([c])[0]) for t, c in mine]
    may = [m for m in may if any(x[1] == m for x in put)]
    if put:
        old, doc = doc, copy.deepcopy(doc)
        for t, new in zip(old['tracks'], doc['tracks']):
            for c in new.get('clips') or () if isinstance(new, dict) else ():
                a, b = spans([c])[0]
                if any(n == id(t) and m == c.get('media') and a-.001 <= x and y <= b+.001 for n, m, x, y in put):
                    c['media'] = wanted
    return doc, may
