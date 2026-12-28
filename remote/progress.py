"""How far the latest piece of work in a project has got, for the phone's first screen and the Android widget.

The steps are the real ones, the same rules as the desktop's progress card (shell/lite/lite.js `planOf` and `model`):
- the core does not plan steps ahead; Viola reports "分 N 步：1. … 2. …" when it starts and "现在做第 N 步" as it goes
  (core/for_model/说明.md), so those are the steps, named in its own words;
- before it reports a plan, the steps are what really happened: each teammate it asked, done when that one answered;
- the last cell is the film: full only when a video came back after the owner's latest request.
Nothing is guessed: no plan and no teammates yet means `looking` (Viola is looking at the material), and an idle project with
no request has no bar at all."""
import re

VIDEO = re.compile(r'\.(mp4|mov|m4v|webm|mkv)$', re.I)
RAW = re.compile(r'[/\\`@]|\.creator(?![A-Za-z0-9])|\.[A-Za-z][A-Za-z0-9]{1,4}(?![A-Za-z0-9])|--|\bpython\b|tool\.py|https?:', re.I)
OLDDIR = re.compile(r'(^|/)(旧版|old|archive|备份|剪映草稿)/', re.I)
PREVIEW = re.compile(r'(?:^|[/\\_\-. ])(?:[1-6]\d{2}p|preview|小样|预览)(?:[_\-. ](?:v\d+|\d{3,4}p))*\.[a-z0-9]+$', re.I)
PLAN = re.compile(r'分\s*(\d+)\s*步[做走]?[：:]')
AT = re.compile(r'(?:现在|正在|接着)\s*(?:开始|在做|做|进行)?\s*第\s*(\d+)\s*步')


def clip(text, n):
    s = re.sub(r'\s+', ' ', str(text or '')).strip()
    return s[:n] + '…' if len(s) > n else s


def safe_line(text, other):
    s = str(text or '').strip()
    return s if s and not RAW.search(s) else other


def base(path):
    return re.split(r'[\\/]', str(path or ''))[-1]


def plan_of(texts):
    """(steps, now) from what Viola said, or None. Same reading as planOf in shell/lite/lite.js."""
    steps, now = None, 0
    for s in texts:
        s = str(s or '')
        m = PLAN.search(s)
        if m and 2 <= int(m.group(1)) <= 12:
            n, rest, got = int(m.group(1)), s[m.end():], []
            for i in range(1, n + 1):
                x = re.search(r'(?:^|[\s。；;，,])' + str(i) + r'\s*[.、．)）]\s*([^。；;\n]+)', rest)
                if not x:
                    break
                got.append(x.group(1).strip())
                rest = rest[x.end():]
            if len(got) == n:
                steps, now = got, 1
        c = steps and AT.search(s)
        if c and int(c.group(1)) <= len(steps):
            now = max(now, int(c.group(1)))
    if not steps:
        return None
    return [clip(safe_line(x, f'第 {i + 1} 步'), 20) for i, x in enumerate(steps)], now


def pick_film(videos, text):
    """The film among the videos a reply brought back: not old versions or previews, named in the reply first, newest version."""
    fresh = [f for f in videos if not OLDDIR.search(str(f).replace('\\', '/'))]
    ok = [f for f in fresh if not PREVIEW.search(f)]
    if not ok:
        return None
    named = [f for f in ok if base(f) in str(text or '')]
    ok = named or ok

    def ver(f):
        m = re.findall(r'v(\d+)', re.sub(r'\.[^.]+$', '', base(f)), re.I)
        return int(m[-1]) if m else -1
    best = ok[0]
    for f in ok[1:]:
        if ver(f) >= ver(best):
            best = f
    return best


def replies(event):
    covered = event.get('covers')
    return [n for n in [event.get('re'), *(covered if isinstance(covered, list) else [])] if isinstance(n, (int, str))]


def film_progress(state, events):
    """dict(phase, steps, looking, film, waiting, since, last) for one project.

    phase: working (someone is on it), done (a film came back for the latest request), waiting (a question waits for you),
    idle (nothing asked yet, or the work ended without a film). steps: [{label, done, now}], the film cell not included."""
    state = state if isinstance(state, dict) else {}
    project = state.get('project') or {}
    names = state.get('names') or {}
    seats = {s.get('seat'): s for s in state.get('seats') or [] if isinstance(s, dict)}
    waiting = len(state.get('for_owner') or [])
    chat = [e for e in events or [] if isinstance(e, dict) and e.get('layer') == 'chat']
    answered = {n for e in chat for n in replies(e)}
    requests = [e for e in chat if e.get('seat') == 'owner' and e.get('re') is None and e.get('kind') not in ('waive', 'tell')]
    last_owner = requests[-1] if requests else None
    last = max([float(e.get('t') or 0) for e in chat] or [0])
    out = dict(phase='idle', steps=[], planned=False, looking=False, film=None, waiting=waiting, since=float(last_owner.get('t') or 0) if last_owner else None, last=last or None)
    if not last_owner:
        out['phase'] = 'waiting' if waiting else 'idle'
        return out
    t0 = float(last_owner.get('t') or 0)

    def name_of(seat):
        return str(names.get(seat) or (seats.get(seat) or {}).get('name') or seat or '')

    def role_of(seat):
        about = re.sub(r'\s+', ' ', str((seats.get(seat) or {}).get('about') or '')).strip()
        r = re.split(r'[。！？；，、,;!?]', about)[0].strip()
        r = clip(r, 12) if r and not RAW.search(about) else ''
        return r if r and r not in (name_of(seat), seat) else ''

    film = None
    for e in chat:
        if float(e.get('t') or 0) < t0 or e.get('seat') == 'owner' or e.get('audience') == 'team' or e.get('kind') == 'ask':
            continue
        ids = replies(e)
        if ids:
            if last_owner.get('msg') not in ids:
                continue
        elif len(requests) != 1 or last_owner.get('msg') is not None or last_owner.get('to') not in (None, e.get('seat')):
            continue  # Only a single unnumbered legacy request is unambiguous.
        vids = [f for f in e.get('files') or [] if isinstance(f, str) and VIDEO.search(f) and not f.startswith('.')]
        rel = pick_film(vids, e.get('text'))
        if rel:
            film = dict(rel=rel, name=base(rel), t=float(e.get('t') or 0))
    steps = []
    for e in chat:
        if e.get('audience') != 'team' or e.get('kind') != 'ask' or float(e.get('t') or 0) < t0 or not e.get('to'):
            continue
        done = e.get('msg') in answered
        steps.append(dict(label=role_of(e['to']) or f'请 {name_of(e["to"])} 帮忙', done=done, now=not done))
    times = {}
    for s in steps:
        times[s['label']] = n = times.get(s['label'], 0) + 1
        if n > 1:
            s['label'] = f'{s["label"]}（第 {n} 次）'
    viola = next((s.get('seat') for s in seats.values() if s.get('viola')), 'viola')
    plan = plan_of([e.get('text') for e in chat if e.get('audience') != 'team' and e.get('seat') == viola and float(e.get('t') or 0) >= t0])
    working = project.get('code') == 'working'
    if plan:
        labels, now = plan
        finished = bool(film) and not working
        steps = [dict(label=x, done=finished or i + 1 < now, now=not finished and i + 1 == now) for i, x in enumerate(labels)]
    elif working and not steps:
        out['looking'] = True   # no plan reported, nobody asked yet: Viola is looking at the material
    elif working and all(s['done'] for s in steps):   # everyone it asked has answered: what Viola itself is doing now
        steps.append(dict(label=clip(safe_line((seats.get(viola) or {}).get('doing'), '小薇在接着做'), 20), done=False, now=True))
    if film and not working:
        for s in steps:
            s.update(done=True, now=False)
    out.update(steps=steps, film=film, planned=bool(plan))   # planned: the steps are the ones Viola announced (numbered), not just who it asked
    out['phase'] = 'working' if working else 'done' if film else 'waiting' if waiting else 'idle'
    return out
