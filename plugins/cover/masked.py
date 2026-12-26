"""素材里哪几秒打过码、去过水印、消除过东西，要拿这份素材另外做一份新文件时，怎么让遮住的地方跟着走。

- dressed：要用的这几秒遮过，就改用遮好的那份成片，回话里说一句带着哪几件；带不了的说清楚为什么、怎么办。没遮过的原样交回，一句不说。
- laid：遮挡只盖着其中几秒、或者前后换了几件的，回每一份遮好的成片要铺在新文件的哪几秒（会自己合画面的命令用：切片段）。
- note_from：新文件做好以后记一笔它是哪份素材的哪几秒，放上时间线、导出时认得出里面有没有带着遮挡。

规矩只有一条：说带着某件遮挡，要一层层往下核到每一件现在的那一份，指纹对得上才算。对不上、读不出、没记指纹的，一律当没带着，照实说，不猜（_roots 的 chain 和 stale、_covered、_same）。

只看项目里 后期/<编号>/活.json 和 .creator/来历/。cut、clips、gfx、cover、post 各有这一份，内容一字不差（有考题核对）：插件之间不能互相引用。
"""
import functools
import hashlib
import json
import os
import re
from pathlib import Path

HOME = '后期'
FROM = '.creator/来历'
HIDES = {'打码': '码会没', '去水印': '水印会回来', '消除': '擦掉的东西会回来', '去掉': '去掉的东西会回来'}
BIG = 200 << 20   # 比这大的素材不为了记一笔来历整份读一遍：记大小加头、中、尾几段的指纹（_quick），两边都有就照它比
BROKEN = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)   # 活.json 读不出来、少东西、套了几千层


def _name(media):
    """后期/<编号>/成片.mp4 里的编号，抠像出的那一层也算（它才是放上时间线的）；不是后期做出来的回空的。"""
    hit = re.fullmatch(rf'{HOME}/([^/]+)/(?:成片\.mp4|人物层\.mov)', str(media), re.I)
    return hit[1] if hit else ''


def _sha(path):
    at = Path(path).stat()
    return _read(str(path), at.st_size, at.st_mtime_ns)


@functools.lru_cache(maxsize=256)
def _read(path, size, changed):
    """整份读一遍算指纹。一次命令里问好几遍的只读一次；大小、修改时间变了就重算。"""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def _quick(path):
    """大文件的指纹：大小，加上均匀取的五段各 1 MB（第一段是开头，最后一段是结尾）。shell/cut/post-loose.cjs 的 quick 是同一种算法。"""
    at = Path(path).stat()
    return _parts(str(path), at.st_size, at.st_mtime_ns)


@functools.lru_cache(maxsize=256)
def _parts(path, size, changed):
    h, one = hashlib.sha256(str(size).encode()), 1 << 20
    with open(path, 'rb') as f:
        for k in range(5):
            f.seek(max(0, size - one) * k // 4)
            h.update(f.read(one))
    return h.hexdigest()


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def _spec(work, name):
    return _json(Path(work) / HOME / name / '活.json')


def _kind(spec):
    return str(spec.get('note') or '').split(' ')[0]


def _hides(spec):
    """这一件是不是遮挡：打码、去水印、消除，和自己写脚本声明了「去掉」的。是就回叫什么，不是回空的。"""
    kind = _kind(spec)
    return kind if kind in HIDES else '去掉' if (spec.get('intent') or {}).get('what') == '去掉' else ''


def _unread(work):
    """后期里有成片、记录（活.json）却读不出来的是哪几件：写坏了，或者正被占着。看不出它遮没遮、遮的是哪几秒，不能当成没有。用户退回了的不算。"""
    out = []
    for d in sorted((Path(work) / HOME).glob('*')):
        if not (d / '成片.mp4').is_file() or not (d / '活.json').exists() or _said(work, d.name) == '退回':
            continue
        try:
            spec = _spec(work, d.name)
            if _hides(spec) or spec.get('auto'):
                [float(spec['range'][k]) for k in ('first', 'frames', 'frame_dur')], spec['source']['file'], spec['source']['sha256']
        except BROKEN:
            out.append(d.name)
    return out


# ---- 从素材另外做出来的新文件：是哪份素材的哪几秒 ----
def note_from(work, made, pieces, how, bared=()):
    """记一笔：made 是刚做出来的新文件（项目里的相对路径），pieces 是它从头到尾用了哪几截：dict(file, from 素材第几秒起, at 新文件第几秒起, long 在新文件里多长, speed)。bared 是记录读不出来、写了原因没带的那几件。记不下来就算了。"""
    try:
        path = Path(work) / made
        sha, rows = _sha(path), []
        for p in pieces:
            low = Path(work) / p['file']
            big = low.stat().st_size > BIG
            rows.append(dict(file=p['file'], sha256='' if big else _sha(low), size=low.stat().st_size, **({'quick': _quick(low)} if big else {}), **{k: round(float(p[k]), 6) for k in ('from', 'at', 'long', 'speed')}))
        home = Path(work) / FROM
        home.mkdir(parents=True, exist_ok=True)
        note = home / f'{sha[:16]}.json'
        half = note.with_name(f'.{note.stem}.{os.getpid()}.写到一半')   # 先写旁边再换名：断电、盘满了也不会留下半份
        half.write_text(json.dumps(dict(kind='creator.from', version=1, how=how, sha256=sha, size=path.stat().st_size, pieces=rows, **({'bared': list(bared)} if bared else {})), ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(half, note)
    except BROKEN:
        pass


def _note(work, media, sha=''):
    """这份素材是从别的素材做出来的：做它的时候记的那一笔（note_from）。没记过的回空的。sha 是已经知道的指纹，不知道就先比大小再算。"""
    home, path = Path(work) / FROM, Path(work) / str(media)
    for f in [home / f'{sha[:16]}.json'] if sha else sorted(home.glob('*.json')) if home.is_dir() else []:
        try:
            got = _json(f) if f.is_file() else {}
            if got.get('kind') == 'creator.from' and (got['sha256'] == sha if sha else path.stat().st_size == got['size'] and _sha(path) == got['sha256']):
                return dict(got, pieces=list(got['pieces']))
        except BROKEN:   # 坏了的那一份跳过，别的照认
            continue
    return {}


def _pieces(work, media, sha=''):
    """它用了哪几截。"""
    return _note(work, media, sha).get('pieces') or []


def _now(work, media, sha, size, quick):
    """上面记着它用的是 media 的哪一份（指纹），项目里现在放着的还是不是那一份。"""
    path = Path(work) / str(media)
    try:
        if sha:
            return _sha(path) == sha
        return bool(quick) and path.stat().st_size == size and _quick(path) == quick
    except BROKEN:
        return False


def _roots(work, media, lo, hi, sha='', size=0, quick='', chain=(), stale=(), exact=True, made=(), deep=0):
    """media 的第 lo 到 hi 秒（从文件开头数），一层层数下去是哪份素材的哪几秒。平常只有一条，就是原片；切片段、逐帧演示这类另外做出来的新文件，它自己一条，它用到的每一截素材再各一条（码可能就打在那一层上）。
    每一条：dict(file, sha 指纹、还没算过是空的, size, quick, lo, hi, chain 它上面核得上指纹的是哪几件后期, stale 再往下核不上的那几件（现在的已经不是当时用的那一份）,
    exact 秒数对不对得上, made 它上面隔着哪几份新文件, last 是不是最底下那一层)。第一条总是后期这一串底下的那份素材。"""
    name = _name(media)
    if name and name not in chain and name not in stale and deep < 64:
        spec = _spec(work, name)
        src, rng = spec['source'], spec['range']
        if stale or (deep and not _now(work, media, sha, size, quick)):   # 直接问的这一份就是现在的；往下每一层都要核
            stale = (*stale, name)
        else:
            chain = (*chain, name)
        first, long = float(rng['first']) - float(src.get('start') or 0), float(rng['frames']) * float(rng['frame_dur'])
        if ((spec.get('intent') or {}).get('time') or {}).get('mode', '不变') != '不变':   # 变过速的，秒数对不上了：整段都算
            lo, hi, exact = 0.0, long, False
        return _roots(work, src['file'], first + lo, first + min(hi, long), src['sha256'], src.get('size') or 0, src.get('quick') or '', chain, stale, exact, made, deep + 1)
    out = []
    for p in _pieces(work, media, sha) if deep < 64 else []:
        a, b, k = max(lo, p['at']), min(hi, p['at'] + p['long']), p['speed']
        if b > a:
            out += _roots(work, p['file'], p['from'] + (a - p['at']) * k, p['from'] + (b - p['at']) * k, p['sha256'], p['size'], p.get('quick') or '', chain, stale, exact, (*made, str(media)), deep + 1)
    return [dict(file=str(media), sha=sha, size=size, quick=quick, lo=lo, hi=hi, chain=list(chain), stale=list(stale), exact=exact, made=list(made), last=not out), *out]


def _covered(work, chain):
    """画面里带着哪几件遮挡：一路上核得上的每一件，和它们写明重做的（post --redo，建活时逐帧核过遮的是同一处）。
    旧的那件后来又改过、又重跑过的不算重做：说不准遮的还是不是同一处。没记旧的是哪一份的（以前的版本），一样说不准，也不算。"""
    got = set(chain)
    for name in chain:
        try:
            spec = _spec(work, name)
            for old in spec.get('redo') or []:
                was, home = (spec.get('took') or {}).get(old), f'{HOME}/{old}/'
                if was and _now(work, home + '活.json', was['spec'], 0, '') and _now(work, home + '成片.mp4', was.get('out') or '', 0, ''):
                    got.add(old)
        except BROKEN:
            continue
    return got


def _said(work, name):
    """用户在后期页对现在这一份成片点了什么：'用'、'退回'，还没点过、点的是旧的那份都是空的。没做出成片回 None。"""
    film = Path(work) / HOME / name / '成片.mp4'
    if not film.is_file():
        return None
    try:
        said = _json(film.parent / '你的决定.json')
        return said.get('state') if said.get('output_sha256') == _sha(film) else ''
    except BROKEN:   # 用户还没点过
        return ''


def _failed(work, name):
    """软件查过现在这一份成片、没过，用户也没点过「用」：遮没遮住说不准，用它的时候要说一声。"""
    try:
        got = next(_json(p) for p in (Path(work) / HOME / name / '检查.json', Path(work) / '.creator/scratch' / HOME / name / '检查.json') if p.is_file())
        return got.get('passed') is False and _said(work, name) != '用' and got.get('output_sha256') == _sha(Path(work) / HOME / name / '成片.mp4')
    except (StopIteration, *BROKEN):
        return False


def _masks(work):
    """项目里还作数的每一件遮挡：[dict(name, kind, spec, root 它打在哪份素材的哪几秒上, has 成片里带着哪几件, used 用户点过「用」, auto 软件合起来当底用的)]。"""
    out = []
    for d in sorted((Path(work) / HOME).glob('*')):
        try:
            spec = _spec(work, d.name)
            if not (_hides(spec) or spec.get('auto')) or (said := _said(work, d.name)) in (None, '退回'):
                continue
            root = _roots(work, f'{HOME}/{d.name}/成片.mp4', 0.0, float('inf'))[0]
            out.append(dict(name=d.name, kind=_hides(spec), spec=spec, root=root, has=_covered(work, root['chain']), used=said == '用', auto=bool(spec.get('auto'))))
        except BROKEN:
            continue
    return out


def _same(work, one, two, sure=False):
    """两份素材是不是同一份。有指纹的照指纹；没有整份指纹的（很大的素材）照 _quick 比，再不行才整份算。
    文件找不着了、比不出来的，大小一样就当是同一份：多提醒一句不要紧，不能不说。sure：要拿另一份顶上去用的，比不出来一律不算。"""
    if one['sha'] and two['sha']:
        return one['sha'] == two['sha']
    try:
        size = [x['size'] or (Path(work) / x['file']).stat().st_size for x in (one, two)]
    except OSError:   # 没记过大小、文件也不在：什么都没有，不会是同一份
        return False
    try:
        if size[0] != size[1]:
            return False
        if not sure and one['file'].casefold() == two['file'].casefold():
            return True
        for x in (one, two):   # 直接问的这一份，现在放着的就是它；记下来的，先核现在放着的还是不是它
            if not x['sha'] and not x['quick'] and not x['size']:
                x['quick'] = _quick(Path(work) / x['file'])
        if one['quick'] and two['quick']:
            return one['quick'] == two['quick']
        for x, y in ((one, two), (two, one)):
            if x['sha']:
                continue
            for file in (x['file'], y['file']):   # 改过名的，照另一份写的地方找
                path = Path(work) / file
                if path.is_file() and path.stat().st_size == size[0] and (not x['quick'] or _quick(path) == x['quick']):
                    x['sha'] = _sha(path)
                    break
        if one['sha'] and two['sha']:
            return one['sha'] == two['sha']
    except BROKEN:
        pass
    return not sure


def _over(work, root, m, x):
    """这一截里 m 遮着的那几秒，x 从头到尾都带着它。"""
    near = float(m['spec']['range']['frame_dur']) / 2
    return x is not m and m['name'] in x['has'] and _same(work, x['root'], m['root']) and x['root']['lo'] <= max(root['lo'], m['root']['lo']) + near and x['root']['hi'] >= min(root['hi'], m['root']['hi']) - near


def _remade(work, root, m):
    """m 打在一份另外做出来的文件（切片段、补帧）上，那份文件后来用同一个名字重新做过：指纹对不上了，那处码不在现在这份里。
    只认软件自己记过来历的那一份；用户换了一份别的素材、两份素材对调了名字的，不算。"""
    was = m['root']
    if not was['sha'] or root['file'].casefold() != was['file'].casefold() or not (Path(work) / FROM / f'{was["sha"][:16]}.json').is_file():
        return False
    return (root['sha'] or _sha(Path(work) / root['file'])) != was['sha']


def _lost(work, root, masks, skip=()):
    """这一截里没带着的遮挡。秒数除不尽：叠着不到半帧的不算，够一帧就算（和做后期那边 tile_cover.py 的 missing 同一个标准）。"""
    have, out = _covered(work, root['chain']), []
    for m in masks:
        near = min(float(m['spec']['range']['frame_dur']) / 2, 0.6 * (root['hi'] - root['lo']))   # 定格、只有一两帧的：余量跟着变小
        if m['auto'] or m['name'] in have or m['name'] in skip or not (_same(work, root, m['root']) or _remade(work, root, m)) or m['root']['lo'] >= root['hi'] - near or m['root']['hi'] <= root['lo'] + near:
            continue
        out.append(m)
    return [m for m in out if not any(_over(work, root, m, x) for x in out)]   # 已经被后来那件整个接过去的，只说后来那件；只接了其中几秒的，两件都说


def _thin(work, roots, masks, without=()):
    """以前的版本没做满的码：要管的那几秒里，后面（前面）有一截没做出来，正好落在 roots 这几秒里的是哪几件。后来 --redo 补上了的不算。
    和做后期那边带不带是同一套（post 的 checker.uncovered、carry.short）。"""
    out = {}
    for m in masks:
        rng, src, root = m['spec']['range'], m['spec']['source'], m['root']
        asked, start, whole = rng.get('asked'), float(src.get('start') or 0), float(src.get('duration') or 0)
        if m['auto'] or m['name'] in without or not root['exact'] or not (isinstance(asked, list) and len(asked) == 2 and all(isinstance(x, (int, float)) for x in asked)):
            continue
        (a, b), first, step = asked, float(rng['first']), float(rng['frame_dur'])
        last, until = first + float(rng['frames']) * step, start + whole if whole else None
        if start > 0.1 and not rng.get('from_head'):   # 更早的版本把从头数的秒直接当成帧的时间
            a, b = a if abs(a - start) <= 0.002 else a + start, b if until and b >= until - 0.02 else b + start
        b = b if until is None else min(b, until)
        holes = [(a, min(first, b))] if first - a > 0.1 + 1e-6 else []
        if b - last > (0.1 + 1e-6 if until is not None and until - b <= 0.02 else step / 2 + 0.005):
            holes.append((max(last, a), b))
        holes = [(x - first + root['lo'], y - first + root['lo']) for x, y in holes]
        for z in masks:
            if z['name'] != m['name'] and m['name'] in z['has'] and m['name'] not in z['root']['chain'] and _same(work, z['root'], root):
                holes = [(p, q) for x, y in holes for p, q in ((x, min(y, z['root']['lo'])), (max(x, z['root']['hi']), y)) if q > p]
        if any(min(y, r['hi']) - max(x, r['lo']) > min(step / 2, 0.6 * (r['hi'] - r['lo'])) for r in roots if _same(work, r, root) for x, y in holes):
            out[m['name']] = m['kind']
    return out


def _plain(work, m):
    """这件的成片和它底下那份素材（root）除了遮住的地方都一样：一路上只有遮挡，声音没换，位置对得上。"""
    at = m['root']
    return at['exact'] and (m['spec']['intent'].get('sound') or {}).get('mode', '不变') == '不变' and all(
        _hides(s) or s.get('auto') for s in (_spec(work, x) for x in (*at['chain'], *at['stale'])))


def _left(work, m):
    """拿 m 的成片去用时说它叫什么。软件检查没过的，它是接着用户退回了的那件做的、那一处还在画面里的，要说清。"""
    fail = [x for x in dict.fromkeys((m['name'], *sorted(m['has']))) if _failed(work, x)]
    back = [x for x in m['root']['chain'] if x != m['name'] and _hides(_spec(work, x)) and _said(work, x) == '退回']
    return m['name'] + (f'（{"、".join(fail)} 软件检查没过，遮没遮住要先看一眼）' if fail else '') + (f'（里面还留着用户退回了的 {"、".join(back)}：不要它，就直接拿 {m["root"]["file"]} 把 {m["name"]} 重做一次，加上 --redo {m["name"].split("_")[0]}）' if back else '')


def _meet(here, a, b, step):
    """这一截（a 到 b，不到一帧半）里要遮的两件，是不是真的前后接着打：一件到这里结束，另一件从这里开始。"""
    return len(here) == 2 and any(x is not y and x['root']['hi'] <= b + step / 2 and y['root']['lo'] >= a - step / 2 for x in here for y in here)


def laid(work, media, start, seconds):
    """直接拿原片做、遮挡只盖着这几秒里的一截，或者前后换了几件的：回 (要一层层铺上去的, 带着哪几件)。
    每一层：dict(file 遮好的成片, at 它的第 0 秒放在新文件的第几秒（可以是负的）, 从, 到 新文件的哪几秒用它)。几个数都已经往前挪了不到一帧，铺的时候取显示时间不晚于这一帧的最后一张就对。从、到说的是这一份自己的帧挪过以后的时间。a、b 是没挪过的（真遮着新文件的哪几秒），起 是它的第 0 秒本来对着新文件的第几秒：记来历用这三个。
    同一刻有几件码的，要有一份里都带着才行；只有前后接着打的两件，接头那一帧可以只铺一件，那一层多一个 缺：[[新文件第几秒, 没遮的是哪几件]]。认不准回 ([], [])，照 dressed 说的办。"""
    try:
        masks = _masks(work)
        roots = _roots(work, media, start, start + seconds) if masks else []
        r = roots[0] if len(roots) == 1 else {}   # 素材自己又是另外做出来的，不在这里铺
        if not r or r['chain'] or r['stale'] or not r['exact'] or r['file'] != str(media):
            return [], []
        near = [m for m in masks if m['root']['lo'] < r['hi'] and m['root']['hi'] > r['lo'] and _same(work, r, m['root'])]
        if any(_remade(work, r, m) for m in _lost(work, r, masks)):   # 有一件对不上现在这份了：不能只铺别的几件
            return [], []
        want = [m for m in near if not m['auto']]
        fit = lambda m: _plain(work, m) and _same(work, r, m['root'], sure=True)   # noqa: E731
        if not want or not all(fit(m) for m in want):
            return [], []
        films = [m for m in near if fit(m)]
        cuts, rows = sorted({r['lo'], r['hi'], *(min(r['hi'], max(r['lo'], m['root'][k])) for m in want for k in ('lo', 'hi'))}), []
        for a, b in zip(cuts, cuts[1:]):
            here = [m for m in want if m['root']['lo'] <= a and m['root']['hi'] >= b]
            step = float((here or want)[0]['spec']['range']['frame_dur'])
            if not here:
                continue
            fits = [m for m in films if m['root']['lo'] <= a + 0.002 and m['root']['hi'] >= b - 0.002 and all(x['name'] in m['has'] for x in here)]
            seam = not fits and b - a >= step / 2
            if not fits and (not seam or b - a < step * 1.5 and _meet(here, a, b, step)):   # 紧挨着的两段都带上了切点那一帧
                fits = here
            if not fits:
                return [], []
            m = rows[-1]['m'] if rows and any(rows[-1]['m'] is x for x in fits) else max(fits, key=lambda m: (not m['auto'], len(m['has']), m['name']))
            if rows and rows[-1]['m'] is m and rows[-1]['b'] >= a - 0.002:
                rows[-1]['b'] = b
            else:
                rows.append(dict(m=m, a=a, b=b, seam=[]))
            if seam:
                rows[-1]['seam'].append([round(a - r['lo'], 6), [x['name'] for x in here if x['name'] not in m['has']]])
        out = []
        for i, x in enumerate(rows):
            rng = _spec(work, x['m']['root']['chain'][-1])['range']
            step = float(rng['frame_dur'])
            early = step - 0.002 if rng.get('fill') is not None else step / 2   # 有补帧的那种，一格放的是那一刻正显示着的那一帧，比原片那一帧晚不到一帧
            joined = i + 1 < len(rows) and rows[i + 1]['a'] <= x['b'] + 0.002 or x['m']['root']['hi'] > x['b'] + step / 2   # 后面紧接着另一份的，和这一份自己还有后文的，多铺一帧，收尾那一下不露空
            out.append({'file': f'{HOME}/{x["m"]["name"]}/成片.mp4', 'at': round(x['m']['root']['lo'] - r['lo'] - early, 6),
                        '从': round(x['a'] - r['lo'] - early, 6), '到': round(x['b'] - r['lo'] - early + (step if joined else 0), 6),
                        'a': round(x['a'] - r['lo'], 6), 'b': round(x['b'] - r['lo'], 6), '起': round(x['m']['root']['lo'] - r['lo'], 6), **({'缺': x['seam']} if x['seam'] else {})})
        return out, [_left(work, m) for m in want]
    except BROKEN:
        return [], []


def dressed(work, media, start, seconds, what='补帧'):
    """要拿这几秒去另外做一份新文件（what 叫什么：补帧、切）：前面打过的码、去过的水印要跟着走。回 (改用哪份素材, 从它的第几秒起, 带着哪几件, 带不了时要说的话)。没遮过的原样交回，一句不说。"""
    try:
        masks = _masks(work)
        roots = _roots(work, media, start, start + seconds) if masks else []
        lost = list({m['name']: m for r in roots for m in _lost(work, r, masks)}.values())
        half = _thin(work, roots, masks) if what != '切' else {}   # 切片段自己另外看，那边是不交
        if half:
            every, nos = {**half, **{m['name']: m['kind'] for m in lost}}, '、'.join('--redo ' + x.split('_')[0] for x in half)
            return media, start, list(every), (f'这几秒做过 {"、".join(f"{x}（{k}）" for x, k in every.items())}，{"、".join(half)} 当时没做满，这里有一截没做出来，{what}没能带上，遮住的东西会露出来。'
                                               f'要遮着：先照原来的要求把没做满的从头到尾重做一次，加上 {nos}，再{what}。用户说不用遮，才照这样用。')
        if not lost:
            return media, start, [], ''
        names, at = [m['name'] for m in lost], roots[0]
        old = list(dict.fromkeys(m['name'] for r in roots for m in lost if _remade(work, r, m)))   # 对不上现在这份了的：别的码的成片里没有它，不能拿来顶
        # 找一件码，它是拿同一份素材（at）做的、盖得住这几秒：换成它的成片以后，照同一条规矩再数一遍，一件都不少才换
        if not old and at['exact'] and all(_hides(s) or s.get('auto') for s in (_spec(work, x) for x in (*at['chain'], *at['stale']))):   # 底下做过防抖这类的，换成码那份就丢了那一处
            for m in sorted(masks, key=lambda m: (_left(work, m) != m['name'], m['auto'], m['name'])):   # 里面留着退回了的那处的、检查没过的，别的都不行才用
                its, near = m['root'], float(m['spec']['range']['frame_dur']) * 1.5
                if not _plain(work, m) or not _same(work, at, its, sure=True) or its['lo'] > at['lo'] + 0.002 or its['hi'] < at['hi'] - near:
                    continue
                film, on = f'{HOME}/{m["name"]}/成片.mp4', max(0.0, at['lo'] - its['lo'])
                got = _roots(work, film, on, on + seconds)
                keep = {x for r in roots for x in _covered(work, r['chain']) if _hides(_spec(work, x)) and _said(work, x) != '退回'}
                if not any(_lost(work, r, masks) for r in got) and keep <= {x for r in got for x in _covered(work, r['chain'])}:
                    return film, on, [_left(work, m) if x == m['name'] else x for x in names], ''
    except BROKEN:
        return media, start, [], ''
    said = '、'.join(f'{m["name"]}（{m["kind"]}）' for m in lost)
    made = [(r['made'][-1], r['file']) for r in roots if r['made'] and _lost(work, r, masks)]
    behind = [m for m in lost if any(x in m['root']['stale'] for x in names)]
    more = (f'{made[0][0]} 是从 {made[0][1]} 另外做出来的，做的时候还没有这几处。先照原来的命令把它重新做一次，软件会自动带上，再{what}。' if made else
            f'{"、".join(old)} 是打在以前那份 {media} 上的，{media} 后来重新做过，对不上了。先拿现在的 {media} 照原来的要求把这几处重新遮一遍（不写 --redo），再请用户在后期页把 {"、".join(old)} 点退回，再{what}。' if old else
            f'{behind[0]["name"]} 是接着以前那一份 {"、".join(x for x in behind[0]["root"]["stale"] if x in names)} 做的，那一件后来重做过：先拿 {HOME}/{[x for x in behind[0]["root"]["stale"] if x in names][0]}/成片.mp4 当素材，把 {behind[0]["name"]} 照原来的要求重做一次，加上 --redo {behind[0]["name"].split("_")[0]}，再{what}。' if behind else
            f'先照着要{what}的起止把这几处遮进同一份画面，一件接一件做，后一件拿前一件的 成片.mp4 当素材，命令里加上 --redo 和旧的编号，再{what}。' if len(lost) > 1 or what != '补帧' else
            '码只盖着其中几秒的，先在码开头和结尾的地方用 cut split 切开，再一段一段补帧；这一段做过防抖这类后期的，先拿做好码的那份重做它，再补帧。')
    return media, start, names, f'这几秒做过 {said}，{what}没能带上，遮住的东西会露出来。要遮着：{more}用户说不用遮，才照这样用。'
