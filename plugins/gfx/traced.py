"""做出来的图是哪份素材的第几秒，和「手里这张图是不是遮挡以前的」。只提醒，不拦。

- keep：图做好以后记一笔，放在 .creator/来历/图/，按图的内容找，改了名、挪了地方都认得。片段和定格标注的来历还是 masked.note_from 那一套，两边都看。
- made：命令里做出来的图，照这条命令到现在用过的东西记（mind 问过的图、used 报过的片子）。
- mind：要拿一张图去用时问一声，要提醒的话先记下，照样往下做。
- fresh：刚从片子里取了画面（keep、used 里会叫它），这几秒在别处遮过、这一份上没有的，也记一句。图照给。
- told：包在命令外面，把记下的话接在回话后面。没做过遮挡的项目一个字都不多。

规矩只有一条：项目里做过要遮的，就把这张图用到的每一处一层层往下数，数到「这一秒现在遮没遮好」说得清才不出声。没遮着、那件没做满、没做出来、成片不见了的，说清是哪一件；数不下去、绕回自己、对不上的，说认不出。图和片子一样算。
有两种不算数不下去：用户放东西那几处的片子，当成用户的原片；带着相机信息的照片。用户放东西那几处的图，看不出是不是从片子里截的，一个项目里一张只说一次。
遮挡打在切出来的片段、导出的成片上的，那几秒在原片上也算没遮（_lifts）；那几秒放的是一张图的，那张图也算。那份成片对不回原片的，说认不出。
软件自己做出来的片子放在哪里都不是用户的原片：补帧放进 素材/补帧 的，导出以后又拖回来的，照内容认（_again、_ours）。
看那一刻的遮挡带没带着，用的是 masked 的同一套规矩。look、cover、gfx 各有这一份，内容一字不差（有考题核对）：插件之间不能互相引用。
"""
import contextvars
import functools
import hashlib
import importlib.util
import json
import math
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

from . import masked

HOME = masked.FROM + '/图'
TOLD = HOME + '/说过'   # 只说一次的那几张，说过一张放一个空文件
KINDS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
THEIRS = ('素材', '加进来的素材', '拖进来的文件')   # 用户放东西的几处，和 core/gate/originals.py 的 ROOTS 一样
WORKS = ('导出', '交付', '归档', '时间线', '动画', '封面', '生成', '后期', '.creator')   # 软件放成品的几处：里面的片子都是做出来的
OURS = re.compile(r'(^|/)(look_[0-9a-f]{12}|witness-[^/]+)/|(^|/)(frame_\d+_\d+|raw_tile_|sheet_\d+|gallery_\d+|overview_\d+|compose_[0-9a-f]{12}|挑段总览_|字幕条_|示波器_|全貌_)[^/]*$')   # 软件取图时起的名字
DRAWN = re.compile(r'gfx (card|chart|chapters|credit|style)\b(?!.*\.(png|jpe?g|webp|bmp|gif|tiff?|mp4|mov|mkv|webm)\b)', re.I | re.S)   # 这几样是画出来的，没拿图垫底的，里面没有片子的画面
EDITED = re.compile(rb'HandBrake|Adobe Premiere|Adobe Media Encoder|Adobe After Effects|DaVinci Resolve|com\.apple\.proapps')   # 剪辑、转码软件写在片子里的名字
CODED = re.compile(rb'Lavf\d|x264 - core|x265 \(build')   # 编码程序写的：做出来的片子大多有，录屏软件和网站下载的也有
SMALL = 8 << 20   # 比这大的片子只记大小和几段的指纹，不为记一笔把片子整份读一遍（自己有来历的除外）
SMOOTH = '素材/补帧'   # cut smooth 补好帧的片子放在这里
BOOK = '.creator/成片来历'   # 导出时记的：那条成片从头到尾用了哪份素材的哪几秒，名字是成片的 _quick 前 16 位（shell/cut/post-film.cjs）
FILMS = {'.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.ts', '.mts', '.flv', '.wmv', '.mpg', '.mpeg'}
MOST, LISTED = 8, 30
NOW = '这次取的画面'
BAG = contextvars.ContextVar('traced_bag', default=None)


# ---- 来历只翻一遍 ----
def _at(folder):
    try:
        return folder.stat().st_mtime_ns
    except OSError:
        return 0


@functools.lru_cache(maxsize=4)
def _sizes(folder, changed):
    """.creator/来历 里记过的每一份新文件：按大小找，值是指纹开头。读不出来的那几份单放，免得当成没记过。"""
    known, odd = {}, set()
    for f in Path(folder).glob('*.json'):
        try:
            got = masked._json(f)
            if got['kind'] == 'creator.from' and got['sha256'][:16] == f.stem:
                known.setdefault(got['size'], set()).add(f.stem)
                continue
        except masked.BROKEN:
            pass
        odd.add(f.stem)
    return known, odd


def _notes(work):
    folder = Path(work) / masked.FROM
    return _sizes(str(folder), _at(folder))


def _find(work, media, size, quick):
    """没记整份指纹的 media 可能有来历时，回它的指纹；肯定没有，或者现在放着的已经不是当时那一份（同名重做过），回 None。"""
    path = Path(work) / str(media)
    try:
        now = path.stat().st_size
        if size and now != size or quick and masked._quick(path) != quick:
            return None
        known, odd = _notes(work)
        return masked._sha(path) if now in known or odd or path.suffix.lower() in KINDS else None   # 图的来历另记在 图 里，照指纹找
    except OSError:
        return None


@functools.lru_cache(maxsize=1)
def _own():
    """自己用的一份 masked：找来历先按大小查那一遍翻好的，不为每一格画面重新翻。插件里别处用的那份不动，取画面时照旧现翻。"""
    where = importlib.util.spec_from_file_location(f'{__package__}.masked_by_size', masked.__file__)
    own = importlib.util.module_from_spec(where)
    where.loader.exec_module(own)
    own._read, own._parts, walk = masked._read, masked._parts, own._roots   # 指纹算过的不再算

    def roots(work, media, lo, hi, sha='', size=0, quick='', chain=(), stale=(), exact=True, made=(), deep=0):
        post = own._name(media)
        if not sha and not post:
            sha = _find(work, media, size, quick) or ''
        rows = walk(work, media, lo, hi, sha, size, quick, chain, stale, exact, made, deep) if sha or post else [
            dict(file=str(media), sha='', size=size, quick=quick, lo=lo, hi=hi, chain=list(chain), stale=list(stale), exact=exact, made=list(made), last=True)]
        if post or len(rows) > 1 or deep >= 64:
            return rows
        for p in _again(work, rows[0]):   # 片段来历里没有它：抄到别处的遮好的成片、导出的成片，接着往下数
            a, b = max(lo, p['at']), min(hi, p['at'] + p['long'])
            if b > a:
                x, y = ((p['at'] + p['long'] - t if p['reverse'] else t - p['at']) * p['speed'] + p['from'] for t in ((b, a) if p['reverse'] else (a, b)))
                if p.get('whole'):
                    x, y = p['from'], p['from'] + p['seconds']
                elif p['rough']:   # 只记了用过，不能按取图的秒数去截原片
                    x, y = 0.0, math.inf
                below = own._roots(work, p['file'], x, max(y, x + .001), p['sha256'], p['size'], p['quick'], chain, stale, exact and not (p['rough'] or p.get('whole')), (*made, str(media)), deep + 1)   # 定格的算那一刻
                rows += [dict(r, rough=True) for r in below] if p['rough'] else below
        rows[0]['last'] = len(rows) == 1
        return rows
    own._roots = roots
    return own


# ---- 软件自己做出来的片子 ----
def _kept(key, find):
    """一条命令里只找一遍。"""
    bag = BAG.get()
    if bag is None:
        return find()
    if key not in bag['kept']:
        bag['kept'][key] = find()
    return bag['kept'][key]


def _alike(work, f, rel):
    """f 记着的那一份（没记指纹的，就是现在放着的那一份），内容和项目里的 rel 一样不一样。"""
    try:
        if f['quick'] or not f['sha']:
            return masked._quick(work / rel) == (f['quick'] or masked._quick(work / f['file']))
        return masked._sha(work / rel) == f['sha']
    except OSError:
        return False


def _size(work, f):
    try:
        return f['size'] or (work / f['file']).stat().st_size
    except OSError:
        return 0


def _posts(work):
    out = {}
    for d in (work / masked.HOME).glob('*'):
        for name in ('成片.mp4', '人物层.mov'):
            try:
                out.setdefault((d / name).stat().st_size, []).append(f'{masked.HOME}/{d.name}/{name}')
            except OSError:
                continue
    return out


def _again(work, f):
    """f 没有片段来历的，再看两处，回它用到的每一截：内容和 后期 里现在的某一份成片一样的（抄到了别处、改了名），和导出时记的那一笔。都没有是空的；那一笔写坏了会报错，照读不出来的办。"""
    if Path(f['file']).suffix.lower() in KINDS:
        return []
    work = Path(work)

    def find():
        size, path = _size(work, f), work / f['file']
        for rel in _kept('后期', lambda: _posts(work)).get(size, ()):
            if _alike(work, f, rel):
                return [dict(file=rel, sha256=f['sha'], size=size, quick=f['quick'] or masked._quick(work / rel), at=0.0, long=math.inf, speed=1.0, reverse=False, rough=False, **{'from': 0.0})]
        if not size or not _kept('成片来历', (work / BOOK).is_dir):
            return []
        quick = f['quick']
        if not quick and path.is_file() and path.stat().st_size == size and (not f['sha'] or masked._sha(path) == f['sha']):
            quick = masked._quick(path)
        note = work / BOOK / f'{quick[:16]}.json'
        if not quick or not note.is_file():
            return []
        got = masked._json(note)
        if (got.get('kind') != 'creator.film' or got.get('version') != 1 or got.get('quick') != quick or got.get('size') != size
                or not isinstance(got.get('pieces'), list) or not got['pieces']):
            raise ValueError('成片来历不完整')
        return [_piece(work, p, bool(got.get('rough'))) for p in got['pieces']]
    return _kept(('用了', f['file'], f['sha'], f['size'], f['quick']), find)


def _piece(work, p, rough):
    """后期可能已同名重做，只认导出时记的指纹。旧记录缺指纹时，不能凭大小认定带着现在这版遮挡。"""
    size, quick, sha = p['size'], p.get('quick', ''), p.get('sha256', '')
    span = {k: float(p[k]) for k in ('from', 'at', 'long', 'speed')}
    if (not isinstance(p['file'], str) or not p['file'].strip() or not isinstance(size, int) or size < 0
            or not all(0 <= v < math.inf for v in span.values()) or not span['long']
            or any(x != '' and not re.fullmatch('[a-f0-9]{64}', x) for x in (quick, sha))):
        raise ValueError('成片来历里的片段不完整')
    if p.get('whole'):
        seconds = float(p['seconds'])
        if not 0 < seconds < math.inf:
            raise ValueError('画面时长不明确')
        span.update(whole=True, seconds=seconds)
    return dict(span, file=p['file'], sha256=sha, size=size, quick=quick, reverse=p.get('reverse') is True, rough=rough)


def _parts(work, f):
    """另外做出来的 f 从头到尾用了哪几截，一层；不是做出来的回空的。whole 的是说不准对着哪一刻的（变过速、当背景用的）。"""
    def find():
        own, name = _own(), masked._name(f['file'])
        if not name:
            sha = f['sha'] or _find(work, f['file'], f['size'], f['quick']) or ''
            return (own._pieces(work, f['file'], sha) if sha else []) or _again(work, f)
        spec = masked._spec(work, name)
        src, rng, same = spec['source'], spec['range'], ((spec.get('intent') or {}).get('time') or {}).get('mode', '不变') == '不变'
        rows = [(src, float(rng['first']) - float(src.get('start') or 0), not same), *((x, 0.0, True) for x in masked.backgrounds(spec))]
        return [dict(file=x['file'], sha256=x['sha256'], size=x.get('size') or 0, quick=x.get('quick') or '', at=0.0, long=float(rng['frames']) * float(rng['frame_dur']), speed=1.0, whole=whole, **{'from': a})
                for x, a, whole in rows]
    return _kept(('一层', f['file'], f['sha'], f['size'], f['quick']), find)


def _next(work, f, t):
    """f 第 t 秒放着的那一格，下一格第几秒出来：往后没有画面了是 inf；片子不在了、换过了、读不出来的是 None。"""
    path = work / f['file']
    try:
        now = path.stat()
        if f['size'] and now.st_size != f['size']:
            return None
        on = masked._landed(os.environ.get('LOOK_FFMPEG') or 'ffmpeg', str(path), now.st_size, now.st_mtime_ns, t + .002)
    except (*masked.BROKEN, masked.subprocess.SubprocessError):
        return None
    return math.inf if on is None else on


def _up(work, r, f, step, deep=0):
    """r 那一刻的画面，放在另外做出来的 f 里是第几秒到第几秒：[(从, 到, 准不准)]。没用到它的是空的。"""
    out, parts = [], _parts(work, f) if deep < 8 else []
    for i, p in enumerate(parts):
        low = dict(file=p['file'], sha=p['sha256'], size=p['size'], quick=p.get('quick') or '')
        for lo, hi, exact in [*([(r['lo'], r['hi'], r['exact'])] if _own()._same(work, dict(r), low) else []), *_up(work, r, low, step, deep + 1)]:
            at, long, k = p['at'], p['long'], p['speed']
            if p.get('whole') or p.get('rough'):
                out.append((at, at + long, False))
            elif Path(p['file']).suffix.lower() in KINDS:   # 放的是一张图：从头到尾都是它。底下还垫着别的画面的（角标、贴图），说不准遮的是不是它。先记的在下面
                out.append((at, at + long, exact and not any(min(at + long, q['at'] + q['long']) - max(at, q['at']) > .002 for q in parts[:i])))
            elif lo < p['from'] + max(long * k, .001):
                if hi <= p['from'] - step:   # 差不到一帧的算挨着。再早的，成片这一截可能是从片源两格中间放起的，放出来的还是前一格：早不到一秒的才去问，不然每张图都要解一次码
                    hi = _next(work, low, lo) if 'rough' in p and p['from'] - hi < 1 else hi
                    if hi is None:
                        out.append((at, at + long, False))
                        continue
                    if hi <= p['from'] + .0006:   # 离下一格不到半毫秒的，导出放的是下一格（shell/cut/export.cjs 的 slackOf）
                        continue
                    lo, hi = p['from'], min(hi, p['from'] + long * k)
                a, b = ((lo - p['from']) / k, (hi - p['from']) / k) if k else (0.0, long)   # k 是 0 的：这一刻停住，一直放着
                out.append((*((at + long - b, at + long - a) if p.get('reverse') else (at + a, at + b)), exact and not p.get('rough')))
    return out


def _lifts(work, r, bag):
    """r 这一刻的画面、这张图，也在哪几份打过遮挡的片子（切出来的片段、导出的成片）里、是那一份的第几秒：当成是从那一份里取的，再看一遍带没带着。raw 是它本来在哪份素材的第几秒。"""
    return [dict(r, file=f['file'], sha=f['sha'], size=f['size'], quick=f['quick'], lo=lo, hi=hi, exact=exact, last=False, raw=(r['file'], r['lo']))
            for f in bag['tops'] for lo, hi, exact in _up(work, r, f, bag['step'])]


def _shelf(work):
    """放成品的几处和补帧那一处，现在有哪些片子 {大小: [在哪]}；导出、交付里那些 {叫什么: [(在哪, 多大)]}；软件导出过的每一份多大（导出的任务记录，那份片子删了还在）。"""
    rows, names, sizes = {}, {}, set()
    todo = [work / x for x in (*(x for x in WORKS if x != '.creator'), '.creator/scratch', SMOOTH)]
    while todo:
        try:
            with os.scandir(todo.pop()) as got:
                found = list(got)
            inside = {e.name for e in found}
            if 'draft_meta_info.json' in inside and inside & {'draft_content.json', 'draft_info.json'}:   # 剪映草稿：里面的片子是照原样抄进去的素材
                continue
            for e in found:
                if e.is_dir(follow_symlinks=False):
                    if not getattr(e, 'is_junction', bool)():   # 联接指到别处去了
                        todo.append(e.path)
                elif os.path.splitext(e.name)[1].lower() in FILMS:
                    rel, size = Path(e.path).relative_to(work).as_posix(), e.stat(follow_symlinks=False).st_size
                    rows.setdefault(size, []).append(rel)
                    if rel.startswith(('导出/', '交付/')):
                        names.setdefault(Path(rel).stem.casefold(), []).append((rel, size))
        except OSError:
            continue
    for box in (work / '.creator/scratch/cut').glob('*/result.json'):
        try:
            got = masked._json(box)
            sizes |= {int(x['stamp']['size']) for x in (got, *(got.get('more') or [])) if isinstance(x.get('stamp'), dict)}
        except masked.BROKEN:
            continue
    return rows, names, sizes


def _ours(work, r):
    """这份片子是不是软件自己做出来的：在放成品的几处、补帧那一处；内容和那几处里的某一份一样（导出以后又拖回来的）；大小和导出过的某一份一个字节不差（导出的那份后来删了）。
    软件也会把用户的原片抄进草稿包、归档里：那一份是后来才有的、或者是同一个文件的两个名字，不算。"""
    file = r['file']
    if file.split('/')[0] in WORKS or file.startswith(SMOOTH + '/'):
        return True
    size, path, mine = _size(work, r), work / file, None
    try:
        mine = path.stat()
        if not _signs(str(path), mine.st_size, mine.st_mtime_ns)[1]:   # 手机、相机拍的：软件做的都带着编码程序的名字
            return False
    except OSError:   # 取图以后删了、改名了
        pass
    rows, _, sizes = _kept('成品', lambda: _shelf(work))
    born = lambda st: getattr(st, 'st_birthtime', st.st_ctime)   # noqa: E731
    for rel in rows.get(size, ()):
        try:
            its = (work / rel).stat()
        except OSError:
            continue
        if not (rel.startswith('生成/') and (work / (rel + '.json')).is_file()) and not (mine and (os.path.samestat(its, mine) or born(its) > born(mine))) and _alike(work, r, rel):
            return True
    return size in sizes


def _namesake(work, r):
    """叫的名字和导出过的成片、项目里的一集一样。内容也一样的不算：先后 _ours 刚核过，那一份是软件后来照原名从它抄出去的。"""
    stem, size = Path(r['file']).stem, _size(work, r)
    same = _kept('成品', lambda: _shelf(work))[1].get(stem.casefold(), ())
    return any(big != size or not _alike(work, r, rel) for rel, big in same) or (work / f'时间线/{stem}.json').is_file()


# ---- 记 ----
def _row(work, file, at, till=None):
    path = (work / file).resolve()
    size = path.stat().st_size
    small = path.suffix.lower() in KINDS or size <= SMALL
    whole = small or size in _notes(work)[0]   # 它自己有来历的（切出来的片段）记整份的指纹：以后改名、删掉、同名重切，照样数得下去
    at = None if at is None else round(float(at), 6)
    return {'file': path.relative_to(work).as_posix(), 'sha256': masked._sha(path) if whole else '', 'size': size, 'quick': '' if small else masked._quick(path), 'from': at,
            **({'till': round(float(till), 6)} if till is not None and at is not None and till > at else {})}


def keep(work, made, sources, how):
    """made 是刚做好的图（一张或几张），sources 是里面用到的每一处 (素材, 第几秒[, 要的是第几秒])：秒数是这一帧自己的时间，不舍位；素材是图片时写 0，说不准是第几秒写 None。
    同一张图从几处取过，几处都留着。记不下来不影响交图：以后再用到它，会当成认不出来历的提醒。"""
    try:
        work = Path(work).resolve()
        sources = list(dict.fromkeys((str(f), *more) for f, *more in sources))
        fresh(work, sources)
        rows = [_row(work, *x) for x in sources]
        home = work / HOME
        home.mkdir(parents=True, exist_ok=True)
        if home.resolve() != home:   # 路上有链接，指到别处去了
            return False
        way = hashlib.sha256(json.dumps([how, rows], ensure_ascii=False).encode()).hexdigest()[:12]
        for pic in [made] if isinstance(made, (str, os.PathLike)) else made:
            sha = masked._sha(work / pic)
            note = home / f'{sha[:16]}-{way}.json'
            if note.is_file() or any(r['sha256'] == sha for r in rows):   # 记过了；或者它就是用到的那一张，原样交回来的：它原来的来历才是真的
                continue
            half = home / f'.{uuid.uuid4().hex}.写到一半'
            half.write_text(json.dumps(dict(kind='creator.picture', version=1, how=how, sha256=sha, pieces=rows), ensure_ascii=False), encoding='utf-8')
            try:
                os.replace(half, note)
            except PermissionError:   # 别的命令正读着同一份：内容一样，留着它那份
                half.unlink(missing_ok=True)
                if not note.is_file():
                    raise
        return True
    except (*masked.BROKEN, OverflowError):
        return False


def used(work, file, at, till=None, final=False):
    """这条命令用了 file 第 at 秒的画面：后面做出来的图都记着它。final：直接拿它做成品（封面），见 fresh。"""
    bag = BAG.get()
    if bag is not None:
        bag['work'] = Path(work).resolve()
        bag['used'].append(((Path(work) / file).resolve(), at, till))
        if final:
            fresh(work, [(file, at, till)])


def made(work, pics, how):
    """这条命令做出来的图。什么都没用过的（画出来的卡）也记，以后知道里面没有片子的画面。work 不写就是报过素材的那个项目。"""
    bag = BAG.get()
    work = work or bag and bag.get('work')
    return bool(bag is not None and work) and keep(work, pics, bag['used'], how)


@functools.lru_cache(maxsize=4)
def _names(folder, changed):
    out = {}
    for name in sorted(os.listdir(folder)) if changed else ():
        if re.fullmatch(r'[0-9a-f]{16}(-[0-9a-f]{12})?\.json', name):
            out.setdefault(name[:16], []).append(name)
    return out


def _ways(work, sha):
    """这张图每一次做出来时记的那一笔 (怎么做的, 用到的每一处)。没记过是空的，读不出来的那一笔是 None。"""
    home, out = Path(work) / HOME, []
    for name in _names(str(home), _at(home)).get(sha[:16], ()) if sha else ():
        try:
            got = masked._json(home / name)
            if got['sha256'] == sha:   # 不等的是指纹开头碰巧一样的另一张图
                out.append((got['how'], [dict(p, **{'from': None if p['from'] is None else float(p['from'])}) for p in got['pieces']]))
        except masked.BROKEN:
            out.append(None)
    return out


def kind(work, path):
    """这张图是哪一条做出来的（记的时候写的 how），做过几次的有一次是图册就算图册；没记过的回空的。"""
    try:
        hows = [w[0] for w in _ways(work, masked._sha(Path(path))) if w]
    except masked.BROKEN:
        return ''
    return '图册' if '图册' in hows else hows[-1] if hows else ''


# ---- 数 ----
def _blank(work, name, spec):
    """打码的时候没认出要遮的是谁，停下了，留下的那件空的：框是占位的整张画面，做.py 还是建的时候那份起步的。它说不出要遮什么，不算一件。"""
    boxes, src = (spec.get('intent') or {}).get('boxes') or [], spec['source']
    if not re.fullmatch('打码 (马赛克|模糊)', spec.get('note') or '') or len(boxes) != 1 or boxes[0][:2] != [0, 0] or boxes[0][2] < src.get('width', math.inf) or boxes[0][3] < src.get('height', math.inf):
        return False
    return all('这件活怎么做由你写' in p.read_text(encoding='utf-8')[:200] for p in (work / x / masked.HOME / name / '做.py' for x in ('', '.creator/scratch')) if p.is_file())


def _inside(was, now):
    """每个旧框都要完整地落在新框里。"""
    return bool(was) and all(w > 0 and h > 0 and any(
        p <= x and q <= y and p + r >= x + w and q + t >= y + h for p, q, r, t in now) for x, y, w, h in was)


def _tracks(work, name, spec):
    """只读做.py 里保存的逐帧位置，不运行脚本。"""
    path = work / masked.HOME / name / '做.py'
    if not path.is_file():
        path = work / '.creator/scratch' / masked.HOME / name / '做.py'
    if not path.resolve().is_relative_to(work):
        raise ValueError('跟踪框不在项目里')
    text = path.read_text(encoding='utf-8') if path.is_file() else ''
    if not spec.get('needs_coverage') and not re.search(r'^RECTS\s*=', text, re.M):
        return None
    hit = re.search(r"^RECTS = json\.loads\('([^']*)'\)", text, re.M)
    lines = json.loads(hit[1]) if hit else None
    if not isinstance(lines, list) or not lines or not all(isinstance(row, list) and len(row) == spec['range']['frames'] for row in lines):
        raise ValueError('跟踪框不全')
    return [[box for box in frame if box is not None] for frame in zip(*lines)]


def _replaced(work, name, spec, root, m):
    """缺成片的这一件，后来确实在同一处遮好了才不再提醒。编号按建活顺序递增，同一秒建的也分得开。"""
    new, other = m['spec'], m['root']
    try:
        if m['auto'] or m['kind'] != masked._hides(spec):
            return False
        a, b = spec.get('created'), new.get('created')
        if a and b and a != b:
            if datetime.fromisoformat(b) <= datetime.fromisoformat(a):
                return False
        elif int(m['name'].split('_')[0]) <= int(name.split('_')[0]):
            return False
        if not _own()._same(work, root, other, sure=True):
            return False
        step = float(spec['range']['frame_dur'])
        # 总框、说明甚至重做编号都不能说明每一帧遮的是谁。按原片时间对齐，旧的一帧跨到新片两帧时两帧都核。
        if not root['exact'] or not other['exact'] or root['stale'] or other['stale']:
            return False
        if any(spec['source'].get(k) != new['source'].get(k) for k in ('width', 'height')):
            return False
        was, now = ((s.get('intent') or {}).get('boxes') or [] for s in (spec, new))
        old_frames = _kept(('逐帧框', name), lambda: _tracks(work, name, spec))
        new_frames = _kept(('逐帧框', m['name']), lambda: _tracks(work, m['name'], new))
        if old_frames is None and new_frames is None:
            # 旧版固定遮挡没记框，仍按原来完全相同的要求核。只要记了框就得盖全。
            same = not was and not now and all(new.get(k) == spec.get(k) for k in ('note', 'intent'))
            return other['lo'] <= root['lo'] + 1e-6 and other['hi'] >= root['hi'] - 1e-6 and (same or _inside(was, now))
        before = old_frames.__getitem__ if old_frames is not None else lambda i: was
        after = new_frames.__getitem__ if new_frames is not None else lambda i: now
        stride, count = float(new['range']['frame_dur']), int(new['range']['frames'])
        if not (step > 0 and stride > 0):
            return False
        seen = False
        for i in range(int(spec['range']['frames'])):
            boxes = before(i)
            if not boxes:
                continue
            seen = True
            at = root['lo'] - other['lo'] + i * step
            first, end = math.floor((at + 1e-6) / stride), math.ceil((at + step - 1e-6) / stride)
            if not 0 <= first < end <= count or not all(_inside(boxes, after(j)) for j in range(first, end)):
                return False
        return seen
    except (*masked.BROKEN, OverflowError, IndexError):
        return False


def _withdrawn(work):
    """后期页的「不用遮了」只认用户目录里对这一次要求的选择，和 cut/unmade.py 同一笔。"""
    top = os.environ.get('CREATOR_USER_DIR', '').strip()
    if not top:
        return set()
    try:
        key = hashlib.sha256(os.path.normcase(str(work.resolve())).encode('utf-8')).hexdigest()[:16]
        rows = masked._json(Path(top) / '后期决定' / key / '用原片.json')
        return {r[0] for r in rows if isinstance(r, list) and r and isinstance(r[0], str) and r[0].startswith('没做成|')}
    except masked.BROKEN:
        return set()


def _open(work, masks):
    """建好了、现在却没有成片的每一件遮挡（还没做出来的，和做出来过又不见了的），和记录读不出来的那几件。用户退回了的、空的、后来做成了的（照同样的要求，或者换了做法、遮的还是那几处）不算。"""
    rows, odd, own, withdrawn = [], [], _own(), _withdrawn(work)
    for d in sorted((work / masked.HOME).glob('*')):
        if (d / '成片.mp4').is_file() or not (d / '活.json').exists():
            continue
        try:
            decision = masked._json(d / '你的决定.json')
            said, asked = decision.get('state'), decision.get('asked')
        except masked.BROKEN:   # 用户还没点过
            said, asked = '', ''
        try:
            spec = masked._spec(work, d.name)
            if said == '退回' and (not asked or asked == masked._tag(work, d.name)):
                continue
            if not masked._hides(spec) or spec.get('auto') or said != '用' and _blank(work, d.name, spec):
                continue
            if withdrawn and f'没做成|{d.name}|{masked._tag(work, d.name)}' in withdrawn:
                continue
            root = own._roots(work, f'{masked.HOME}/{d.name}/成片.mp4', 0.0, float('inf'))[0]
            if not any(_replaced(work, d.name, spec, root, m) for m in masks):
                rows.append(dict(name=d.name, kind=masked._hides(spec), spec=spec, root=root, has={d.name}, used=False, auto=False, gone=said == '用'))
                root.setdefault('open', root['lo'])
        except masked.BROKEN:
            odd.append(d.name)
    return rows, odd


def _lame(work, masks):
    """成片还在，活.json 损坏、丢失或前一件找不到，都说不清遮的是哪几秒。用户退回了的不算。"""
    out = masked._unread(work)
    found = {m['name'] for m in masks} | set(out)
    for d in sorted((work / masked.HOME).glob('*')):
        if d.name in found or not (d / '成片.mp4').is_file():
            continue
        try:
            spec = masked._spec(work, d.name)
            if not (masked._hides(spec) or spec.get('auto')):
                continue
        except masked.BROKEN:   # 旧的退回不能替代丢失的要求
            out.append(d.name)
            continue
        if masked._said(work, d.name) != '退回':
            out.append(d.name)
    return out


def _wide(masks):
    """头尾各放宽一帧：取图的那一刻和码的边上差不到一帧时，宁可多说一句。"""
    out = []
    for m in masks:
        step = float(m['spec']['range']['frame_dur'])
        out.append(dict(m, root=dict(m['root'], lo=m['root']['lo'] - step, hi=m['root']['hi'] + step, open=m['root'].get('open', m['root']['lo']) - step)))   # open：从第几秒起算遮着，有的比 lo 早一点
    return out


def _ready(bag, work):
    """项目里每一件要遮的，一条命令里只数一遍。回有没有。"""
    if 'masks' not in bag:
        own = _own()
        bag['masks'] = own._masks(work)
        bag['open'], odd = _open(work, bag['masks'])
        bag['unread'] = odd + _lame(work, bag['masks'])
        bag['wide'] = [_wide(bag[k]) for k in ('masks', 'open')]
        tops, bag['step'] = {}, 0.0
        for m in (m for k in ('masks', 'open') for m in bag[k] if not m['auto']):
            try:
                m['rows'] = own._roots(work, f'{masked.HOME}/{m["name"]}/成片.mp4', 0.0, float('inf'))   # 它遮着的那几秒，一直数到原片
                bag['step'] = max(bag['step'], float(m['spec']['range']['frame_dur']))
                if _parts(work, m['root']):
                    tops[m['root']['file'], m['root']['sha'] or m['root']['quick']] = m['root']
            except masked.BROKEN:
                m['rows'] = [m['root']]
                bag['unread'].append(m['name'])
        bag['tops'] = list(tops.values())
    return bool(bag['unread'] or bag['open'] or any(not m['auto'] for m in bag['masks']))


def _layers(work, p, deep):
    lo = p['from'] or 0.0
    hi = float('inf') if p['from'] is None else max(lo, p.get('till') or 0.0) + (.001 if not deep else 1e-6)
    try:
        return _own()._roots(work, p['file'], lo, hi, p['sha256'], p['size'], p['quick'], deep=deep)
    except masked.BROKEN:   # 中间一层读不出来：照记下的这一份算，再说一句认不出
        return [dict(file=p['file'], sha=p['sha256'], size=p['size'], quick=p['quick'], lo=lo, hi=hi, chain=[], stale=[], exact=True, made=[], last=True, broken=True)]


@functools.lru_cache(maxsize=256)
def _signs(path, size, changed):
    """片子开头 4 MB 和结尾 2 MB 里，有没有剪辑软件的名字、有没有编码程序的名字。"""
    with open(path, 'rb') as f:
        data = f.read(4 << 20)
        f.seek(max(0, size - (2 << 20)))
        data += b'\n' + f.read()
    return bool(EDITED.search(data)), bool(EDITED.search(data) or CODED.search(data))


def _film(work, r, bag):
    """数到底是一份片子，上面又没有对得上的遮挡：说得清回 True；说不清回 False；说不清、只说一次的回 'once'；有一件遮挡打在软件做的片子上、又对不回原片的，回那一件和那份片子。"""
    own, every = _own(), [m for m in (*bag['masks'], *bag['open']) if not m['auto']]
    if bag['unread'] or r['stale'] or any(masked._failed(work, x) for x in r['chain']):
        return False
    top, have = r['file'].split('/')[0], own._covered(work, r['chain'])
    apart = [m for m in every if m['name'] not in have and not any(own._same(work, r, x) for x in m['rows'])]   # 打在这份片子上的、从它另外做出来的片子上的，刚才已经看过这一秒
    if not apart or top == '生成' and (work / (r['file'] + '.json')).is_file():
        return True
    if _ours(work, r):   # 做出来的片子，没记用了原片的哪几秒
        return False
    for m in apart:
        for x in m['rows']:
            if x['last'] and Path(x['file']).suffix.lower() not in KINDS and _kept(('软件做的', x['file'], x['sha'] or x['quick']), lambda: _ours(work, x)):   # noqa: B023 当场就用
                return m['name'], x['file']
    if len(apart) < len(every):   # 码就是直接打在它上面的：它是原片
        return True
    if any(x['file'].casefold() == r['file'].casefold() for m in apart for x in m['rows']):   # 名字一样，已经不是取图时那一份
        return False
    try:
        path = work / r['file']
        at = path.stat()
        edited, coded = _signs(str(path), at.st_size, at.st_mtime_ns)
    except OSError:
        edited = coded = None
    if top in (*THEIRS, '白模'):
        return 'once' if edited or coded and _namesake(work, r) else True
    return coded is False


def _theirs(work, rel):
    """没有登记的图：看得出是用户拍的、或者不是从片子里来的回 True；软件取图时起的名字、别处放进来的回 False；用户放东西那几处的回 'once'。"""
    if OURS.search(rel):
        return False
    top = rel.split('/')[0]
    if top == '白模' or top == '生成' and (work / (rel + '.json')).is_file():
        return True
    try:
        if rel.startswith('时间线/处理过的素材/'):
            rows = [json.loads(x) for x in (work / '时间线/处理过的素材/图形来源.jsonl').read_text(encoding='utf-8').splitlines() if rel in x]
            return bool(rows) and all(r.get('文件') != rel or DRAWN.match(str(r.get('命令'))) for r in rows)
        from PIL import Image
        with Image.open(work / rel) as im:   # 相机、手机拍的照片写着是哪台机器
            if any(im.getexif().get(k) for k in (271, 272)):
                return True
    except Exception:   # noqa: BLE001 看不出来就照实说认不出
        pass
    return 'once' if top in THEIRS else False


def _look(work, r, bag):
    """这一处：(没带着的每一件, 没有成片的每一件, 没做满的 {哪一件: 叫什么})。"""
    own = _own()
    lost, none = tight = [own._lost(work, r, bag[k]) for k in ('masks', 'open')]
    sure, room = {m['name'] for m in lost}, 0
    if not any(masked._hides(masked._spec(work, x)) for x in r['chain']):   # 从遮好的成片里取的，秒数和成片对得齐，不放宽
        lost, none = (own._lost(work, r, rows) or got for rows, got in zip(bag['wide'], tight))
        room = max((float(m['spec']['range']['frame_dur']) for m in bag['masks']), default=0) * 1.5   # _thin 自己要收半帧
    thin = own._thin(work, [dict(r, lo=r['lo'] - room, hi=r['hi'] + room)], bag['masks'], {*r['chain'], *sure})
    return [dict(m, edge=m['name'] not in sure) for m in lost if m['name'] in sure or m['name'] not in thin], none, thin


def _check(work, p, deep, bag):
    """图用到的一处，数下去的每一层：[(哪份的第几秒, 没带着的, 没有成片的, 没做满的, 说不说得清)]。说不说得清：True、False、'once'、是哪一件对不回原片（_film），是一张图、要接着数的是 None。"""
    key = (p['file'], p['sha256'] or p['quick'], p['from'], p.get('till'), bool(deep))
    if key in bag['done']:
        return bag['done'][key]
    out, said = [], set()
    for r in _layers(work, p, deep):
        try:
            got, known, more = _look(work, r, bag), True, []
            if r.get('rough') and any(got):   # 只记了用过这份片子（分句素材）：碰没碰到遮挡的那几秒说不准，不能说成就是那一刻
                got, known = ([], [], {}), False
            said |= {m['name'] for m in (*got[0], *got[1])} | {*got[2]}
            pic = Path(r['file']).suffix.lower() in KINDS
            for x in _lifts(work, r, bag) if r['last'] or pic else ():
                lost, none, thin = _look(work, x, bag)
                new = [m for m in lost if m['name'] not in said], [m for m in none if m['name'] not in said], {k: v for k, v in thin.items() if k not in said}   # 上面几层说过的不再说
                if any(new) and not x['exact']:   # 说不准对着哪一刻
                    known = False
                elif any(new):
                    said |= {m['name'] for m in (*new[0], *new[1])} | {*new[2]}
                    more.append((x, *new, True))
            if p['from'] is None and (any(got) or more):   # 不知道是第几秒，这份片子又有几秒是要遮的
                got, known, more = ([], [], {}), False, []
            elif pic and not r.get('broken'):   # 这张图放在别处的说完了，还要接着看它是从哪里取的
                if not known and (not (ways := _ways(work, r['sha'])) or any(w is None or w[1] for w in ways)):   # 说不准的：看不出来历的只说一次，软件自己画的字卡里没有片子的画面，不说
                    more.append((r, [], [], {}, False if ways else 'once'))
                known = None if r['last'] else True
            elif r['last'] and known and not any(got) and not more:
                known = False if r.get('broken') else _film(work, r, bag)
            out += [(r, *got, known), *more]
        except masked.BROKEN:
            out.append((r, [], [], {}, False))
    bag['done'][key] = out
    return out


def _judge(work, first, bag):
    """first 是用到的几处。回 (没遮好的，同一处的几层放一起 [[(哪一层, 没带着的, 没有成片的, 没做满的)]], 认不出的 [(哪份, 是不是片子)], 认不出、只说一次的 {记号: 哪份}, 对不回原片的 [(哪份, 哪一件, 它打在哪份片子上)])。"""
    bad, lone, once, adrift, seen, asked = [], [], {}, [], set(), set()
    todo = [(p, 0, ()) for p in first]
    while todo:
        p, deep, way = todo.pop(0)
        rows = _check(work, p, deep, bag)
        if hits := [x[:4] for x in rows if any(x[1:4])]:
            bad.append(hits)
        for r, *got, known in rows:
            ways = []
            if known is None:   # 是一张图：看它每一次是从哪里来的
                me = r['sha'] or r['file']
                if me in seen:
                    continue
                seen.add(me)
                ways, up = _ways(work, r['sha']), (*way, me)
                good = [w[1] for w in ways if w and not any(x['sha256'] in up for x in w[1])]   # 绕回自己的那一笔等于没说
                known = _theirs(work, r['file']) if not ways else None not in ways and bool(good) and deep < 64
                if known is True:
                    for x in (x for w in good for x in w):
                        key = (x['file'], x['sha256'] or x['quick'], x['from'], x.get('till'))
                        if key not in asked:
                            asked.add(key)
                            todo.append((x, deep + 1, up))
            if known is False:
                lone.append((r['file'], Path(r['file']).suffix.lower() not in KINDS))
            elif known == 'once':
                once[hashlib.sha256(f'{r["file"]}|{r["sha"] or r["quick"]}'.encode()).hexdigest()[:16]] = r['file']
            elif known is not True:
                adrift.append((r['file'], *known))
    return bad, lone, once, adrift


def fresh(work, places):
    """刚从片子里取了 places 这几处的画面，写法同 keep 的 sources。没遮好、还没做完、认不出来历的，第一次交图就说。"""
    bag = BAG.get()
    if bag is None:
        return
    try:
        work = bag['work'] = Path(work).resolve()
        places = [x for x in places if Path(x[0]).suffix.lower() not in KINDS]
        if not places or not (work / masked.HOME).is_dir() or not _ready(bag, work):
            return
        rows = [p for p in (_row(work, *x) for x in places) if (p['file'], p['from']) not in bag['fresh']]
        bag['fresh'] |= {(p['file'], p['from']) for p in rows}
        bad, lone, once, adrift = _judge(work, rows, bag)
        bad = [[(r, [m for m in lost if 'raw' in r or not m['edge']], none, thin) for r, lost, none, thin in x] for x in bad]   # 直接打在这一份上的，刚才 safe 核过，挨着边上的那一帧不念
        bad = [y for y in ([x for x in rows if any(x[1:])] for rows in bad) if y]
    except (*masked.BROKEN, OverflowError):
        return
    bag['now'] += bad
    _note(bag, work, NOW, lone, once, adrift)


def _note(bag, work, rel, lone, once, adrift):
    """认不出的记下来，一张图只记一样：说不清的在先，对不回原片的在后，只说一次的最后。"""
    films = list(dict.fromkeys(f for f, film in lone if film))
    if lone:
        bag['lone'].append((rel, films[0] if films else ''))
    elif adrift:
        bag['adrift'].append((rel, *adrift[0]))
    if rel == NOW or not (lone or adrift):   # 同一条取图命令可能还用了别的片子
        for key, file in once.items():
            if not (work / TOLD / key).exists():
                pics = bag['once'].setdefault(key, (file, []))[1]
                if rel not in pics:
                    pics.append(rel)


def mind(work, path, guess=True):
    """要拿 path 这张图去用。项目里没有要遮的、不是图片的，不出声。guess=False：模板、标志这类，认不出来历的不提醒。"""
    bag = BAG.get()
    if bag is None or Path(path).suffix.lower() not in KINDS:
        return
    used(work, path, 0)
    work = Path(work).resolve()
    if not (work / masked.HOME).is_dir():
        return
    try:
        rel = Path(path).resolve().relative_to(work).as_posix()
        if rel in bag['seen']:
            return
        bag['seen'].add(rel)
        if not _ready(bag, work):
            return
        path = work / rel
        bad, lone, once, adrift = _judge(work, [{'file': rel, 'sha256': masked._sha(path), 'size': path.stat().st_size, 'quick': '', 'from': 0.0}], bag)
    except masked.BROKEN:
        bad, lone, once, adrift = [], [(str(path), False)], {}, []
        rel = Path(path).name
    if bad:
        bag['old'].append(_line(work, rel, bad, bag))
    elif guess:
        _note(bag, work, rel, lone, once, adrift)


# ---- 说 ----
def _secs(x):
    return f'{x:.3f}'.rstrip('0').rstrip('.') or '0'


def _instead(work, hits, bag):
    """同一刻遮好的画面在哪份成片的第几秒：换成它以后照同一条规矩再数一遍，原来没带着的一件都不少才算；没有就回空的。挨着边上一帧的，给它最靠边的那一帧。"""
    gone, masks = {m['name'] for _, lost, _, _ in hits for m in lost}, bag['masks']
    for m in sorted(masks, key=lambda m: (masked._left(work, m) != m['name'], m['auto'], m['name'])):
        its = m['root']
        try:
            step = float(m['spec']['range']['frame_dur'])
            for r, lost, _, _ in hits:
                if lost and {x['name'] for x in lost} <= m['has'] and masked._plain(work, m) and its['lo'] - step <= r['hi' if r['exact'] else 'lo'] + .002 and r['lo'] < its['hi'] + step and _own()._same(work, r, its):
                    on = min(max(0., r['lo'] - its['lo']), its['hi'] - its['lo'] - step)
                    film, on = f'{masked.HOME}/{m["name"]}/成片.mp4', math.ceil(max(0., on) * 1000 - .01) / 1000   # 往后凑到毫秒，不会落到前一帧
                    if len(hits) == 1 and gone <= m['has'] or not gone & {x['name'] for row in _check(work, {'file': film, 'sha256': '', 'size': 0, 'quick': '', 'from': on}, 0, bag) for x in row[1]}:
                        return film, on
        except masked.BROKEN:
            continue
    return None


def _line(work, rel, bad, bag):
    found, here, above, films, none, stale, edge, near = {}, {}, {}, {}, False, True, True, True
    for hits in bad:
        for r, lost, _, _ in hits:
            file, at = r.get('raw') or (r['file'], r['lo'])
            found.setdefault(file, []).append(_secs(at))
            if not lost:
                continue
            if 'raw' in r:   # 遮在另外做出来的那一份上
                above.setdefault((r['file'], file), {}).update((m['name'], m['kind']) for m in lost)
                near = near and all(m['edge'] for m in lost)
            else:
                here.update((m['name'], m['kind']) for m in lost)
                stale, edge = stale and all(m['name'] in r['stale'] for m in lost), edge and all(m['edge'] for m in lost)
        if any(x[1] for x in hits):
            new = _instead(work, hits, bag)
            none = none or not new
            if new:
                films.setdefault(new[0], []).append(new[1])
    pic = lambda f: Path(f).suffix.lower() in KINDS   # noqa: E731
    found = {f: t for f, t in found.items() if f != rel} or found
    where = '、'.join(f'{f} 里' if pic(f) else f'{f} 第 {"、".join(dict.fromkeys(t[:4]))}{" 等几" if len(set(t)) > 4 else ""} 秒' for f, t in list(found.items())[:3])
    names, kinds = '、'.join(here), '、'.join(dict.fromkeys(here.values()))
    if not here:
        said = f'{rel} 是从 {where}取的。' if rel not in found else '' if above else f'{rel} '
    elif stale:
        said = f'{rel} 用的是 {names} 重做以前的那一份（{where}），现在要遮的地方不一定遮得住。'
    elif edge:
        said = f'{rel} 是{kinds}以前从 {where}取的，正好挨着 {names} 的边上，要遮的东西在图里可能还看得见。'
    else:
        said = f'{rel} 是{kinds}以前从 {where}取的，{names} 要遮的东西在图里还看得见。'
    for (film, raw), jobs in list(above.items())[:3]:
        who = f'{"、".join(jobs)}（{"、".join(dict.fromkeys(jobs.values()))}）做在'
        said += (f'{who} {film} 里，{raw} 虽然也在里面，但这张图没遮' if pic(raw) else f'{who} {film} 上，{raw} 的这一刻没有遮') + f'，要遮的东西{"可能还" if near else "还"}看得见。'
    if none:
        said += '现在还没有遮好的画面能换，要换得先把这一处遮好，再重新取。'
    elif films:
        how = '、'.join(f'look frames {json.dumps(f, ensure_ascii=False) if " " in f else f}' + (f' --at {",".join(map(_secs, sorted(set(t))))}' if len(set(t)) <= 24 else '（同样的几秒）') for f, t in films.items())
        said += f'要换成遮好的：先运行 {how} 重新取画面，再照原来的做法做一次。'
    flat = [x for hits in bad for x in hits]
    thin = {k: v for _, _, _, x in flat for k, v in x.items()}
    if thin:
        said += (f'这一刻做过 {"、".join(f"{x}（{k}）" for x, k in thin.items())}，当时没做满，这里有一截没做出来，要遮的东西在图里可能还看得见。'
                 f'要遮着：先照原来的要求把没做满的从头到尾重做一次，加上 {"、".join("--redo " + x.split("_")[0] for x in thin)}，再重新取画面。')
    for gone in (True, False):
        names = '、'.join(dict.fromkeys(f'{m["name"]}（{m["kind"]}）' for _, _, x, _ in flat for m in x if m['gone'] is gone))
        if names:
            said += f'这一刻做过 {names}，已选用的成片不见了，说不准要遮的东西遮没遮住。要遮着：先把它重新做出来，再重新取画面。' if gone else f'这一刻有 {names}，但还没做出来，要遮的东西在图里还看得见。要遮着：先把它做完，再重新取画面。'
    return said


def _said(bag):
    """回 (要接在回话后面的几行, 这次说到的、以后不再说的那几张的记号)。"""
    old, lone, once, adrift = bag['old'], dict(bag['lone']), bag['once'], {rel: more for rel, *more in bag['adrift']}
    try:
        now = [_line(bag['work'], NOW, bag['now'], bag)] if bag['now'] else []
    except masked.BROKEN:
        now, lone[NOW] = [], ''
    if not old and not lone and not once and not adrift and not now:
        return [], []
    many = len(old) + len({*lone, *adrift, *(x for _, pics in once.values() for x in pics)} - {NOW})
    out = [f'有 {many} 张用到的图要先看一眼：' if many else f'{NOW}要先看一眼：', *(f'- {x}' for x in (*now, *old[:MOST]))]
    if len(old) > MOST:
        out.append(f'- 另外还有 {len(old) - MOST} 张也是遮挡以前取的。')
    if lone:
        names = '、'.join(f'{x}（取自 {film}）' if film else x for x, film in list(lone.items())[:MOST])
        out.append(f'- {names}{f" 等 {len(lone)} 张" if len(lone) > MOST else ""} 认不出是从哪里来的，这个项目里做过遮挡，说不准图里有没有该遮住的东西，请用户打开看一眼。'
                   + ('写着取自哪份片子的，是说不准它在原片的第几秒。' if any(lone.values()) else ''))
    for name, film in dict.fromkeys(map(tuple, (x[1:] for x in adrift.values()))):
        pics = [f'{rel}（取自 {raw}）' for rel, (raw, *more) in adrift.items() if tuple(more) == (name, film)]
        out.append(f'- {"、".join(pics[:MOST])}{f" 等 {len(pics)} 张" if len(pics) > MOST else ""} 说不准里面有没有该遮住的东西：{name} 做在 {film} 上，认不出那份片子用的是原片的哪几秒。请用户打开看一眼。')
    done, films = [], [k for k, (file, _) in once.items() if Path(file).suffix.lower() not in KINDS]   # 图是一张说一次；片子是整份说一次，这回用到的几张都写上
    for keys, how in (([k for k in once if k not in films], '可能是用户自己的，也可能是遮挡以前从片子里截的，请用户打开看一眼。同一张图在这个项目里只提醒这一次。'),
                      (films, '用到的片子可能是用户自己的原片，也可能是剪好、转好以后又放进来的，请用户打开看一眼。从这份片子里取的图，在这个项目里只提醒这一次。')):
        names = '、'.join('、'.join(pics[:MOST]) + (f' 等 {len(pics)} 张' if len(pics) > MOST else '') + ('' if pics == [file] else f'（用了 {file}）') for file, pics in (once[k] for k in keys[:LISTED]))
        if keys:
            done += keys[:LISTED]
            out.append(f'- {names}{f" 等 {len(keys)} 份" if len(keys) > LISTED else ""} 认不出是从哪里来的：{how}')
    return [*out, '这次照样做了，没有停下来。请告诉用户是哪几张' + ('，用户说换就照上面写的换。' if old or now else '。')], done


def told(run):
    """命令外面包一层：跑的时候 mind 记下的话，接在回话后面。回话是 JSON 的放进 notes。"""
    @functools.wraps(run)
    def wrapped(*args, **kwargs):
        bag = dict(seen=set(), old=[], lone=[], once={}, used=[], done={}, kept={}, now=[], adrift=[], fresh=set())
        token = BAG.set(bag)
        try:
            text, code = run(*args, **kwargs)
            said, once = _said(bag)
        finally:
            BAG.reset(token)
        if not said:
            return text, code
        if once and not code:   # 没做成的，下次再说一遍
            try:
                (bag['work'] / TOLD).mkdir(parents=True, exist_ok=True)
                for key in once:
                    (bag['work'] / TOLD / key).touch()
            except OSError:   # 记不下来就多说一次
                pass
        if str(text).lstrip().startswith('{'):
            try:
                whole = json.loads(text)
                whole['notes'] = [*(whole.get('notes') or []), *said]
                return json.dumps(whole, ensure_ascii=False), code
            except (ValueError, TypeError):
                pass
        return '\n'.join([str(text).rstrip('\n'), *said]), code
    return wrapped
