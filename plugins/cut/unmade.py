"""要送出去的一份文件里，有没有「要遮、可是没遮好」的几秒（打码、去水印、消除）。只提醒，不拦。

规矩只有一条：这几秒有人要求过遮挡，就要说。只有两种情况不说：
1. 这一份画面里确实带着那处码：一层层数下去，每一层都对得上当时用的那一份（footage.py）。别处做成了、项目里另有一份做成了，都不算。
2. 用户看着最后那一次要求的结果，自己点了「不用遮了」或「退回」。点过以后又跑过一次的，哪怕 做.py 一个字没改，也不算（masked.py 的 _tag）。
说不清的一律说：来历查不到、活.json 坏了、文件夹没了、草稿区没跟着拷走。
窗口那边（shell/cut/post-undone.cjs、post-loose.cjs）是同一条规矩，tests/test_mask_told.py 拿同一批场景两边对着核。项目里没做过后期的，看一眼就回去。

谁来问：core/for_model/kit.py 每跑完一条成员或用户的命令，经 desk_side.py 的 sent 问到这里（after），发到飞书、网盘、平台、浏览器里的都经过那一处。
"""
import json
import os
import re
from datetime import datetime
from pathlib import Path

from . import footage, masked, raw_kept
from .footage import BOOK, BROKEN, IMAGE, VIDEO

WANT = {'打码': '要打码', '去水印': '要去水印', '消除': '要擦掉东西', '去掉': '要去掉东西'}
DONE = {'打码': '打过码', '去水印': '去过水印', '消除': '擦掉过东西', '去掉': '去掉过东西'}
SENDS = ('feishu', 'netdisk', 'publish', 'browser', 'deliver')   # 把写着的文件送出去的
APART = ('cut', 'post', 'draftout', 'nleout')   # 时间线上的、做遮挡的：各有自己的一句（shell/cut/post-loose.cjs）
WORDS_ONLY = ('doc', 'fit', 'lint', 'style', 'clips')   # deliver 里只出字和声音的几条
MOST = 6


# ---- 项目里要求过的每一件遮挡，最后那一次怎么样了 ----
_tag = masked._tag


def worked(work):
    """这个项目做没做过后期。没做过的，看一眼就回去。"""
    return any((Path(work) / x / masked.HOME).is_dir() for x in ('', '.creator/scratch'))


def _ran(work):
    """草稿区里留着记录、跑过的那几件：文件夹后来被删了也看得出来。"""
    left = Path(work) / '.creator/scratch' / masked.HOME
    return {p.parent.name for x in ('开跑.json', '脚本.json') for p in left.glob('*/' + x)}


def _plain(work, no):
    """活.json 没了、读不出来，可开跑的记录里写着它不是遮挡（降噪、防抖这些）。"""
    run = masked._run(work, no)
    return 'note' in run and not masked._hides(dict(note=run['note'], intent=dict(what=run.get('what'))))


def _time(text):
    """写着的时间；读不出来的，和谁比都不成立。"""
    try:
        return datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()
    except (ValueError, OSError, OverflowError):
        return float('nan')


def _said(work, name, top=None):
    """用户对这一件定的：只认用户文件夹里那一份（shell/post-store.cjs），项目里的是副本，成员也写得到。没有用户文件夹的（项目拷到别处）才看副本。"""
    box = raw_kept.home(work, top)
    try:
        got = masked._json(box / f'{name}.json' if box and box.is_dir() else Path(work) / masked.HOME / name / '你的决定.json')
        return got if got['state'] in ('用', '退回') and len(got['output_sha256']) == 64 and len(got['spec_sha256']) == 64 else {}
    except BROKEN:
        return {}


def _withdrawn(work, top=None):
    """用户自己在后期页点过「不用遮了」的（shell/cut/post.cjs 的 withdraw），记在用户文件夹里，成员写不到。"""
    try:
        got = json.loads((raw_kept.home(work, top) / '用原片.json').read_text(encoding='utf-8'))
        return {x[0] for x in got if isinstance(x, list) and x and str(x[0]).startswith('没做成|')}
    except (AttributeError, *BROKEN):
        return set()


def _made(work, name, out, said, covers):
    """最后那一次要求做成了没有：成片就是照现在的 活.json、做.py，最后那一次跑出来的，是 True；不是，False；记录不在了、对不上，说不清，None。post-undone.cjs 的 madeOf 是同一套。"""
    home, script, run = Path(work) / masked.HOME / name, masked._script(work, name), masked._run(work, name)
    if not out:
        return None if said.get('state') == '用' and covers else False   # 点过「用」、成片又不见了
    try:
        note = masked._json(Path(work) / '.creator/scratch' / masked.HOME / name / '脚本.json')
        if note['film'] == out:
            return False if run and run.get('end') != '成' else None if not script else note.get('script') == masked._sha(script) and note.get('spec') in (None, masked._sha(home / '活.json'))
    except BROKEN:
        pass
    film = (home / '成片.mp4').stat().st_mtime
    if run:   # 跑过、没做成；做成了、放着的又不是做出来的那一份
        return None if run.get('end') == '成' or film > float(run.get('at') or 0) + 2 else False
    if not script:
        return None
    if said and str(said['output_sha256']).lower() == out and film > _time(said.get('at')) + 2:   # 以前的版本没记是照哪一份做的，只好比时间；成片比用户点头还晚的，是同步、解压弄乱了时间
        return True
    return script.stat().st_mtime <= film + 1


def _covers(work, name, said, tag):
    """用户的决定说的是不是最后那一次要求。以前的版本没记点的时候是哪一次：活.json 没变、做.py 在那以后没动过、也没再跑过，就算。"""
    if said.get('asked'):
        return said['asked'] == tag
    script, run, at = masked._script(work, name), masked._run(work, name), _time(said.get('at')) + 2
    return said['spec_sha256'].lower() == masked._sha(Path(work) / masked.HOME / name / '活.json') and (not script or script.stat().st_mtime <= at) and (not run or float(run.get('at') or 0) <= at)


def _coverage(work, name, out, spec):
    """编码成功后才查露脸和跟丢。只取这份成片、这份活的遮挡结论，不把声音等别的检查算进来。"""
    home = Path(work) / masked.HOME / name
    scratch = Path(work) / '.creator/scratch' / masked.HOME / name
    path = scratch / '遮挡检查.json'
    if not (path.is_file() or spec.get('needs_coverage')):
        return ''
    version = [out, masked._sha(home / '活.json')]
    label = '人脸遮挡' if (spec.get('ask') or {}).get('face') else '遮挡'

    def detail(text):
        clean = ' '.join(text.split())[:500]
        return f'软件当时检查整版{label}的结果是「{clean}」。' if clean else ''

    try:
        saved = masked._json(path)
        if saved.get('version') == version and isinstance(saved.get('problem'), str):
            return detail(saved['problem'])
    except BROKEN:
        pass
    if spec.get('needs_coverage'):
        for folder in (home, scratch):
            try:
                report = masked._json(folder / '检查.json')
                if [report.get('output_sha256'), report.get('spec_sha256')] == version:
                    for item in report['items']:
                        if item.get('name') == '遮挡检查' and item.get('passed') is False and isinstance(item.get('detail'), str):
                            return detail(item['detail'])
            except BROKEN:
                pass
    return ''


def _unchecked(work, name):
    """用户还没点过头的这一份，软件有没有查过。没有结果的说差在哪（重新做过的，masked 会先自己补查一遍）。post-undone.cjs 的 unchecked 是同一套。"""
    why = masked._pending(work, name)
    return '现在这一版还没检查完，说不准有没有遮住。' if why else ''


def _job(work, name, spec, gone, top):
    film, said, tag = Path(work) / masked.HOME / name / '成片.mp4', _said(work, name, top), masked._tag(work, name)
    out = masked._sha(film) if film.is_file() else ''
    state = said.get('state', '') if said and (not out or str(said['output_sha256']).lower() == out) else ''   # 后来又重做过的，那次点的不是现在这一份
    covers, born = bool(state) and _covers(work, name, said, tag), _time(spec.get('created'))
    made = _made(work, name, out, said if state else {}, covers)
    if made is None and out and state == '用' and covers and said.get('asked'):
        made = True   # 记录不在了，可用户是看着现在这一份点的「用」
    drop, stale = made is False and f'没做成|{name}|{tag}' in gone, made is False and bool(out) and state != '退回'
    if drop and stale:   # 「就用上一次的」：不再要新的，可上一次的还是要带着
        made, drop, stale = True, False, False
    old = [x for x in (spec.get('redo') if isinstance(spec.get('redo'), list) else [spec.get('redo')]) if isinstance(x, str) and x.strip()][:64]
    # 项目里的决定是副本。遮挡检查明说有问题时，只认用户自己留在用户目录的选择。
    box = raw_kept.home(work, top)
    accepted = state == '用' and covers and box and box.is_dir()
    problem = _coverage(work, name, out, spec) or not state and _unchecked(work, name) if out and made is not False and not accepted else ''
    return dict(name=name, spec=spec, title=str(spec.get('name') or '') or name[4:] or name, kind=masked._hides(spec), tag=tag, made=made, problem=problem, stale=stale, used=state == '用', closed=drop or state == '退回' and covers,
                redo=old, born=(born if born == born else 0, name), long=float(spec['range']['frames']) * float(spec['range']['frame_dur']), step=float(spec['range']['frame_dur']))


# ---- 哪一件遮的就是另一件要遮的那一处 ----
def _text(work, name):
    try:
        return masked._script(work, name).read_text(encoding='utf-8')
    except (AttributeError, *BROKEN):
        return ''


def _vague(spec):
    """以前的版本给人脸打码，还没认完脸就停了的：只写了整幅画面，说不出是谁。"""
    box, src = (spec.get('intent') or {}).get('boxes') or [], spec['source']
    return not spec.get('ask') and len(box) == 1 and box[0][:2] == [0, 0] and box[0][2] >= (src.get('width') or float('inf')) and box[0][3] >= (src.get('height') or float('inf'))


def _places(work, m):
    """每一帧遮着哪几个框，每个框一串，每帧一格。还没认出在哪就停了的、说不准的回 None。post-undone.cjs 的 placesOf 是同一套。"""
    if 'places' not in m:
        m['places'] = _boxes(_text(work, m['name']), m['spec'])
    return m['places']


def _boxes(text, spec):
    hit = re.search(r"^RECTS = json\.loads\('([^']*)'\)", text, re.M)
    if hit or re.search(r'^RECTS\s*=', text, re.M):
        try:
            got = json.loads(hit[1])
            return got if isinstance(got, list) and got and all(isinstance(one, list) and len(one) == spec['range']['frames']
                                                               and all(r is None or _rect(r) for r in one) for one in got) else None
        except (ValueError, TypeError):
            return None
    boxes = (spec['intent'].get('boxes') or []) if text and spec['intent'].get('where') == 'box' and not spec.get('ask') and not _vague(spec) else []
    return [[b] * spec['range']['frames'] for b in boxes] if boxes and all(map(_rect, boxes)) else None


def _rect(r):
    return isinstance(r, list) and len(r) == 4 and all(footage._number(p) for p in r) and min(r[2:]) > 0


def _on_top(book, z, m):
    """z 就是接着 m 现在这份成片做的：画面里本来就带着 m，位置不用再比，回 m 的那几秒。哪一件最后那次没做成、检查没过，或者 m 后来又换过成片的，都不算。post-undone.cjs 的 onTop 是同一套。"""
    src, rng = z['spec']['source'], z['spec']['range']
    at = float(rng['first']) - float(src.get('start') or 0)
    if (any(x['made'] is not True or x['problem'] for x in (z, m)) or z['spec']['intent']['time']['mode'] != '不变'
            or str(src['file']).casefold() != f'{masked.HOME}/{m["name"]}/成片.mp4'.casefold()
            or not book.fits(src['file'], src['sha256'], src.get('size') or 0, src.get('quick') or '')):
        return []
    return [(dict(lo=0.0, hi=m['long'], at=0.0, k=1.0), dict(lo=at, hi=at + z['long']))]


def _holds(work, book, z, m, own):
    """只回核过的同一画面、同一位置的重叠段。合成片里用过同一份原片，不能说明画面上的位置也一样。"""
    a, b, one, two = m['spec'].get('ask') or {}, z['spec'].get('ask') or {}, m['spec']['source'], z['spec']['source']
    if z['kind'] != m['kind'] or any(not one.get(k) or one[k] != two.get(k) for k in ('width', 'height')):
        return []
    if top := _on_top(book, z, m):
        return top
    pairs = [(x, y) for x in own(m) if x['aligned'] and x['exact'] and x['k'] and not x['lost']
             for y in own(z) if y['aligned'] and y['exact'] and y['k'] and not y['lost']
             and min(x['hi'], y['hi']) > max(x['lo'], y['lo']) and book.same(x, y, sure=True)]
    if not pairs:
        return []
    new, old = _places(work, z), _places(work, m)
    if old is None:
        # 还没有具体位置的认脸要求，只有明确遮了所有人的那件能接替。
        everyone = b.get('face') and (b.get('who') == 'all' or not b.get('who') and not b.get('boxes'))
        return pairs if a.get('face') and not a.get('boxes') and everyone else []
    if new is None:
        return []
    seen = False
    for k in range(m['spec']['range']['frames']):
        for x, y in pairs:
            v = x['lo'] + (k * m['step'] - x['at']) / x['k']
            if not max(x['lo'], y['lo']) - 1e-6 <= v < min(x['hi'], y['hi']) - 1e-6:
                continue
            i = int((y['at'] + (v - y['lo']) * y['k']) / z['step'] + 0.5)
            if not 0 <= i < z['spec']['range']['frames']:
                return []
            boxes = [line[i] for line in new if line[i]]
            for left, top, w, h in (line[k] for line in old if line[k]):
                seen = True
                if not any(a <= left and b <= top and a + c >= left + w and b + d >= top + h for a, b, c, d in boxes):
                    return []
    return pairs if seen else []


# ---- 还要说的是哪几件、哪几秒 ----
def asks(work, top=None, book=None):
    """项目里每一件要求过、用户没有了结的遮挡：([一件一条], [记录读不出来的后期])。每一条：
    dict(name, title, kind, made 最后那一次做成了没有（False 没做成、None 说不清）, stale 放着的是上一次的成片, was 它要重做的是哪几件, by 哪几件的画面里也带着这一处, step 一帧多长, root 打在哪份素材上,
    spans 那份素材的哪几秒, all 从那份素材一直到原片每一层的 (那一层, 哪几秒), blind 数不到原片)。码打在切好的片段上的，片段后来同名重切、另切一段、改放原片，照原片的那几秒认。
    写明重做的也要核位置。只让后来那件接替确实盖住的那几秒。post-undone.cjs 的 asks 是同一套。"""
    every, bad = {}, []
    if not worked(work):
        return [], []
    book, gone, ran, home = book or footage.Book(work), _withdrawn(work, top), _ran(work), Path(work) / masked.HOME
    for no in sorted(ran | {p.name for p in home.glob('*') if p.is_dir()}):
        try:
            spec = book.spec(no)
            if masked._hides(spec) and not spec.get('auto'):
                every[no] = _job(work, no, spec, gone, top)
        except BROKEN:
            if re.fullmatch(r'\d{3,}(_.+)?', no) and (no in ran or (home / no / '成片.mp4').is_file() or masked._script(work, no)) and not _plain(work, no):
                bad.append(no)
    lows = {}

    def own(m):
        if m['name'] not in lows:
            lows[m['name']] = list(book.layers(f'{masked.HOME}/{m["name"]}/成片.mp4', 0.0, m['long']))
        return lows[m['name']]

    def same_ask(z, no):
        """z 写明重做 no 的时候，no 的要求就是现在这一版：后来又要过一次的，z 说的不是那一次。以前的版本没记，比 活.json、做.py 和时间。"""
        over, then = z['spec'].get('over'), (Path(work) / masked.HOME / z['name'] / '活.json').stat().st_mtime
        if isinstance(over, dict) and over.get(no):
            return over[no] == every[no]['tag']
        was, script, run = (z['spec'].get('took') or {}).get(no) or {}, masked._script(work, no), masked._run(work, no)
        return was.get('spec') in (None, masked._sha(Path(work) / masked.HOME / no / '活.json')) and (not script or script.stat().st_mtime <= then) and (not run or float(run.get('at') or 0) <= then)

    def down(name, still, got=()):
        """它写明重做的，一件件往下。still：只算那以后没再要过的。"""
        for no in every[name]['redo'] if name in every else []:
            if no not in got and no != name and (not still or no not in every or same_ask(every[name], no)):
                got = down(no, still, (*got, no))
        return got
    out = []
    for m in every.values():
        if m['closed']:
            continue
        try:
            mine, was, by, left = own(m), list(down(m['name'], False)), set(), [(0.0, m['long'])]   # left：还要说的几秒，照它自己做出来该是第几秒算
            for z in every.values():
                if z is m or z['name'] in was:
                    continue
                told = m['name'] in down(z['name'], True)
                covered = z['made'] is True and not z['problem']
                if not told and not covered:
                    continue
                pairs = _holds(work, book, z, m, own)
                if pairs and covered:
                    by.add(z['name'])
                if not (told and not (z['closed'] and m['used']) or not z['closed'] and z['born'] > m['born']):
                    continue
                for x, y in pairs:
                    a, b = sorted(x['at'] + (v - x['lo']) * x['k'] for v in (max(x['lo'], y['lo']), min(x['hi'], y['hi'])))
                    left = [(p, q) for u, v in left for p, q in ((u, min(v, a)), (max(u, b), v)) if q - p > 1e-6]
            layers = []
            for x in mine:
                known = x['exact'] and x['k']
                u, v = sorted((x['at'], x['at'] + (x['hi'] - x['lo']) * x['k'])) if known else (0.0, float('inf'))
                if spans := [(max(p, u), min(q, v)) for p, q in left if min(q, v) > max(p, u)]:
                    layers.append((x, [tuple(sorted(x['lo'] + (t - x['at']) / x['k'] for t in s)) for s in spans] if known else [(x['lo'], x['hi'])]))
            if layers:
                out.append(dict({k: m[k] for k in ('name', 'title', 'kind', 'made', 'problem', 'stale', 'step')}, was=was, by=by, root=mine[0], spans=layers[0][1] if layers[0][0] is mine[0] else [], all=layers,
                                blind=any(x['lost'] for x, _ in layers)))
        except BROKEN:
            bad.append(m['name'])
    return out, bad


def undone(work, top=None):
    """最后那一次没做成的那几件。"""
    return [m for m in asks(work, top)[0] if m['made'] is False]


# ---- 一份文件里没遮好的 ----
OURS = re.compile(r'^(?:导出|交付)/')   # 软件出片、交活放的地方
HAND = re.compile(r'^(?!素材/|\.creator/)')   # 不是用户放素材的地方


def _shows(m, x, have):
    """这一层的画面里带没带着 m：带着最后要的那一版，回 None；不是的回 (怎么样, 带着的是哪几件以前的)。shell/cut/post-undone.cjs 的 shows 是同一套。"""
    if m['by'] & set(x['chain']):
        return None
    if m['problem']:
        return ('coverage' if m['name'] in have else 'without', [])
    if m['name'] in have:
        return None if m['made'] else ('old' if m['made'] is False else 'unsure', [m['name']])
    if m['name'] in x['stale']:
        return ('old' if m['made'] is False else 'older' if m['made'] else 'unsure', [m['name']])
    old = [no for no in m['was'] if no in have or no in x['stale']]
    return (('old' if old else 'bare') if m['made'] is False else 'older' if old else 'left', old)


def _touch(x, a, b, step):
    """这一层带没带到素材的第 a 到 b 秒：叠着不到半帧的不算。切出来的片段是一帧一帧切的，切到哪一秒，那以前开始的每一帧都在里面：末尾只带进一帧也算露，开头落在一帧中间的那一帧不在里面。post-footage.cjs 的 touch 是同一套。"""
    p, q = max(a, x['lo']), min(b, x['hi'])
    if a == b:   # 要遮的是定格取的那一帧。普通片段含开头，不含结尾。
        if x['hi'] == x['lo']:
            return (a, a) if abs(x['lo'] - a) < 1e-6 else None
        return (a, min(a + step, x['hi'])) if x['lo'] <= a < x['hi'] else None
    if x['hi'] <= x['lo']:   # 停住的那一刻
        return (x['lo'], x['lo']) if a - 0.002 <= x['lo'] < b - 5e-6 else None
    near = 0.5 * step if not x['cut'] else 0.002 if x['tail'] and p > x['lo'] else 0.98 * step if x['head'] and q < x['hi'] else 0.5 * step
    return (p, q) if q - p > min(near, 0.6 * (x['hi'] - x['lo'])) else None


def _at(x, a=None, b=None):
    """这一层的第 a 到 b 秒，是送出去的那一份的第几秒；说不准的回它最多落在哪几秒里，连这个也说不出的回 (None, None)。"""
    if not x['exact']:
        return x['span'] or (None, None)
    return tuple(sorted((x['at'], x['end']) if x['end'] is not None else (x['at'] + ((x['lo'] if a is None else a) - x['lo']) * x['k'], x['at'] + ((x['hi'] if b is None else b) - x['lo']) * x['k'])))


def _find(work, book, found, got, where, film=True):
    """found 是一层层数出来的，got 是 asks 回的。回一处一条，照先后排。"""
    (wants, bad), out, lost, carried, dark = got, [], [], {}, {}
    for x in found:
        if x['chain'] not in carried:
            carried[x['chain']] = masked._covered(work, x['chain'], only_auto=True)
        shows = [(m, how) for m in wants if (how := _shows(m, x, carried[x['chain']]))]
        for m, (how, old) in shows:
            for low, spans in m['all']:
                hits = [hit for s in spans if (hit := _touch(x, *s, m['step']))]
                for hit in hits if hits and book.same(x, low) else []:
                    s, e = _at(x, *hit)
                    out.append({'from': s, 'to': e, 'name': m['name'], 'title': m['title'], 'kind': m['kind'], 'old': old, 'how': how,
                                **({'problem': m['problem']} if m['problem'] else {})})
            if m['blind'] and x['last']:
                dark[m['name']] = m
        # 说不清是用什么做的：记过的那一份对不上了、坏了；或者从来没记过（以前的版本导出的、别的软件做的）。没记过的只看软件自己出片、交活的地方，用户自己的素材不说；内容就是哪一件遮挡用的那份素材的，上面已经说准了
        place = OURS if x['deep'] else where
        if shows and (x['lost'] or x['last'] and Path(x['file']).suffix.lower() in VIDEO and place and place.match(x['file']) and not any(book.same(x, low) for m in wants for low, _ in m['all'])):
            s, e = _at(x) if x['deep'] else (None, None)
            lost.append({'from': s, 'to': e, 'name': '', 'title': '', 'kind': '', 'old': [], 'how': 'lost', 'lost': x['file'], 'jobs': [(m['name'], m['title'], m['kind'], m['made']) for m, _ in shows]})
    lost = _join(lost, lambda r: r['lost'])
    told = {no for r in lost for no, *_ in r['jobs']}
    whole = lambda name, how, m=None: {'from': None, 'to': None, 'name': name, 'title': m['title'] if m else name[4:] or name, 'kind': m['kind'] if m else '', 'old': [], 'how': how}   # noqa: E731
    more = [whole(no, 'blind', m) for no, m in dark.items() if film and no not in told] + [whole(no, 'bad') for no in bad if film and not any(r['lost'].startswith(f'{masked.HOME}/{no}/') for r in lost)]
    return _join(out, lambda r: (r['name'], r['how'], r['old'])) + lost + more


def _join(rows, key):
    """挨着的、叠着的并成一段。"""
    out = []
    for r in sorted(rows, key=lambda r: (r['from'] is None, r['from'] or 0, r['to'] or 0)):
        last = next((x for x in reversed(out) if key(x) == key(r)), None)
        if last and (last['from'] is None or r['from'] is not None and r['from'] <= last['to'] + 0.05):
            last['to'] = None if last['from'] is None else max(last['to'], r['to'])
        else:
            out.append(r)
    return out


def rows(work, path, got=None, where=HAND, book=None):
    """这份文件里没遮好的：[dict(from, to 是这份文件的第几秒（说不准的是 None）, name, title, kind, old 带着的是哪几件以前的, how)]，按时间先后。how：
    bare 没做成、完全没遮；old 没做成、用着上一次的；left 做好了、这一份里没带着；older 做好了、带着的是重做以前的；unsure 带着的是不是最后那一版，查不出来；
    coverage 这版遮挡查出问题；without 没带上这版且这版也查出问题；lost 这一截查不到是用什么做的；blind 认不出这一件要遮的是原片的哪几秒；bad 那件后期的记录读不出来。where 给空的，这一份自己没记过来历的不说。"""
    path, top, book = Path(path).resolve(), Path(work).resolve(), book or footage.Book(work)
    got = asks(work, book=book) if got is None else got
    if not any(got):
        return []
    found = list(book.layers(path.relative_to(top).as_posix() if top in path.parents else path))   # 拿到项目外面去的，照内容认是哪一份
    return _find(work, book, found, got, where, len(found) > 1 or path.suffix.lower() in VIDEO)


def _s(x):
    return f'{round(x, 1):g}'


def _what(file):
    """说给人听的名字：后期的成片都叫 成片.mp4，说是哪一件。"""
    return masked._name(file) or file.split('/')[-1]


LOOK = '发出去之前，请自己从头看一遍。'


def line(name, r):
    """一处一句，用户看的。name 是文件名。"""
    still, how = Path(name).suffix.lower() in IMAGE, r['how']
    if how == 'lost':
        kinds, most = r['jobs'], [x for x in r['jobs'] if x[3] is not False]
        jobs = '、'.join(f'{no[:3]}「{title}」{WANT[kind]}' for no, title, kind, _ in kinds[:3]) + (f'等 {len(kinds)} 件' if len(kinds) > 3 else '')
        inside = '' if r['lost'].split('/')[-1] == name.split('/')[-1] else (f'第 {_s(r["from"])} 秒到 {_s(r["to"])} 秒' if r['from'] is not None and not still else '里') + f'用的「{_what(r["lost"])}」'
        return f'「{name}」{inside}查不到是用哪几段素材做的，软件看不出里面有没有要遮的画面。这个项目里 {jobs}' + ('' if most else f'，最近一次{"都" if len(kinds) > 1 else ""}没有做成') + f'。{LOOK}'
    if how == 'bad':
        return f'「{name}」里有没有要遮的画面，软件看不全：后期里「{r["name"]}」的记录读不出来，不知道它要处理的是哪几秒。{LOOK}'
    at = f'「{name}」' + ('' if still else f'第 {_s(r["from"])} 秒到 {_s(r["to"])} 秒' if r['from'] is not None else '里有几秒')
    who = f'（{r["name"][:3]}「{r["title"]}」）'
    if how in ('coverage', 'without'):
        used = '用的是' if how == 'coverage' else '没有带上'
        return f'{at}{used}这版遮挡{who}。{r["problem"]}{LOOK}'
    if how == 'blind':
        return f'「{name}」里有没有要遮的画面，软件看不出来：{r["name"][:3]}「{r["title"]}」{WANT[r["kind"]]}，它是接着别的画面做的，那一份找不到了，认不出是哪几秒。{LOOK}'
    if how == 'unsure':
        return f'{at}{WANT[r["kind"]]}{who}，里面带着的是不是最后要的那一版，软件查不出来。{LOOK}'
    if how == 'old':
        again = '改过以后没有重新做成' if r['old'] == [r['name']] else '重做的这一次没有做成'
        return f'{at}{WANT[r["kind"]]}{who}，{again}，{"" if still else "这几秒"}用的是上一次的遮罩，后来要改的地方没有改到。'
    if how == 'older':
        return f'{at}{DONE[r["kind"]]}{who}，可里面带着的是重做以前的那一份，后来改过的没有带上。'
    if how == 'left':
        return f'{at}{DONE[r["kind"]]}{who}，可是这一份里没有带着，遮住的东西会露出来。'
    return f'{at}{WANT[r["kind"]]}{who}，可是没有做成，画面里完全没有遮，要遮的东西会露出来。'


TAIL = ('交片时照实告诉用户。要遮着，就照原来的要求把它重新做成，命令里加上 --redo 和它的编号，换上以后再出一份。用户不要遮了，要他自己到后期页给它点「不用遮了」'
        '（用着上一次遮罩的，按钮叫「就用上一次的」），你转述的不算。')
KEEP = ('交片时照实告诉用户。已经做好的，拿遮好的画面重新出一份再发，不用重做。用户不要这个处理了，要他自己到后期页给它点「退回原片」，你转述的不算。')
SEE = '交片时把上面这几句照实告诉用户，不要替软件说没有问题。'


def tail(said):
    """跟在这几句后面说给成员听的：接下来怎么办。"""
    text = '\n'.join(said)
    unmade, kept = re.search('没有(?:重新)?做成', text), re.search('这一份里没有带着|重做以前的那一份', text)
    return '\n'.join(x for x, on in ((TAIL, unmade), (KEEP, kept), (SEE, not unmade and not kept)) if on)


ENDS = '要遮的东西会露出来|后来要改的地方没有改到|遮住的东西会露出来|后来改过的没有带上|发出去之前，请自己从头看一遍'
SAID = re.compile(rf'^((?:第|这一集).+?(?:{ENDS})。)', re.M)   # shell/cut/post-loose.cjs、post-undone.cjs 的 line：导工程的回话里已经有的
PROJECT = dict(draftout='jianying', nleout='nle', deliver='pr')


# ---- 命令跑完以后 ----
def _inside(work, folder):
    """文件夹里的文件。只看项目里面的：网盘目录写成 /，在这台电脑上就是整个盘。"""
    top, here, out = Path(work).resolve(), folder.resolve(), []
    if top not in here.parents:
        return out
    for at, dirs, names in os.walk(here):
        dirs[:] = [d for d in dirs if not d.startswith('.')]
        out += [Path(at) / n for n in names if Path(n).suffix.lower() in VIDEO | IMAGE]
        if len(out) > 2000:
            break
    return out


def _listed(work, path):
    """清单 json 里写着的图和视频（对照 PDF、分镜表）。"""
    out, left = [], [json.loads(path.read_text(encoding='utf-8-sig'))]
    while left and len(out) < 2000:
        x = left.pop()
        if isinstance(x, (dict, list)):
            left += x.values() if isinstance(x, dict) else x
        elif isinstance(x, str) and len(x) < 1000 and Path(x).suffix.lower() in VIDEO | IMAGE:
            out.append(next((p for p in (Path(work) / x, path.parent / x) if p.is_file()), Path(work) / x))
    return out


def _files(work, plugin, words):
    """命令里写着的视频和图：文件夹的看里面的，发布单的看单子上写的，一样的只留一份。"""
    out = []
    for word in words:
        word = str(word).strip().strip('"\'')
        if not word or len(word) > 1000 or '://' in word:
            continue
        for text in dict.fromkeys((word, word.partition('=')[2] if word.startswith('--') else word)):
            if not text:
                continue
            try:
                p = Path(text) if Path(text).is_absolute() else Path(work) / text
                sheet = Path(work) / '发布' / (p.name if p.suffix == '.json' else p.name + '.json') if plugin == 'publish' and not p.is_dir() else None
                if sheet and sheet.is_file():
                    got = json.loads(sheet.read_text(encoding='utf-8'))
                    found = [Path(work) / str(got[k]) for k in ('video', 'cover_h', 'cover_v') if got.get(k)]
                elif p.is_dir():
                    found = _inside(work, p)
                elif plugin == 'deliver' and p.suffix.lower() == '.json' and p.is_file() and p.parent != Path(work) / '时间线':   # 时间线上写着的不是交出去的：打过码的几段，放进工程、分镜表的是遮好的那一份，它们自己会说
                    found = _listed(work, p)
                else:
                    found = [p]
            except (OSError, ValueError, AttributeError, RecursionError):
                continue
            out += [q for q in found if q.suffix.lower() in VIDEO | IMAGE and q.is_file()]
    return list(dict.fromkeys(out))


def _made_now(work, text, since, args=()):
    """回话里点了名、这一条命令刚做出来的视频和图。草稿区里的不算：还没到能送出去的地方。
    有的回话只写放在哪个文件夹、每一份叫什么（切片段）：到那个文件夹里认。上次做好、这次没重做的也认，用户拿到的就是它们。"""
    out, places = [], []
    for word in [*re.findall(r'[^\s「」『』（）()，。；：、"\'<>|*?]+/', text), *map(str, args)]:
        try:
            p = Path(work) / word.partition('=')[2] if word.startswith('--') and '=' in word else Path(work) / word
            if len(word) < 1000 and p.is_dir() and Path(work).resolve() in p.resolve().parents and p.resolve().relative_to(Path(work).resolve()).parts[0] not in ('.creator', '素材'):
                places.append(p)
        except (OSError, ValueError):
            continue
    places = list(dict.fromkeys(places))
    for hit in re.findall(r'[^\s「」『』（）()，。；：、"\'<>|*?]+\.[A-Za-z0-9]{2,4}', text):
        p = Path(hit) if Path(hit).is_absolute() else Path(work) / hit
        try:
            if p.suffix.lower() in VIDEO | IMAGE and p.is_file() and p.stat().st_mtime >= since - 1 and '.creator' not in p.parts:
                out.append(p)
            elif p.suffix.lower() in VIDEO | IMAGE and '/' not in hit and '\\' not in hit:
                out += [at / hit for at in places if (at / hit).is_file()]
        except (OSError, ValueError):
            continue
    for at in places:
        out += [p for p in _inside(work, at) if p.stat().st_mtime >= since - 0.05]
    for top in ('导出', '交付'):   # 名字里带括号、空格的，从回话里认不全
        out += [p for p in _inside(work, Path(work) / top) if p.stat().st_mtime >= since - 0.05] if (Path(work) / top).is_dir() else []
    return list(dict.fromkeys(p.resolve() for p in out))


def _rows(work, path, got, book, where=HAND):
    try:
        return rows(work, path, got, where, book)
    except BROKEN:
        return []


def after(plugin, args, text, work, since, user=False, top=None):
    """一条命令跑完：它送出去的、做出来的文件里有没遮好的几秒，回要接在回话后面的话；没有回空的。user：用户自己跑的，直接说给他听。top：用户文件夹。"""
    if plugin in ('cut', 'post') or not work or not worked(work):   # 剪辑出片的在 film 里说；做遮挡的自己会说
        return ''
    if plugin in PROJECT and (heads := list(dict.fromkeys(SAID.findall(text)))):   # 导工程的：回话里已经说了，这里只记下来，交片时软件自己再对用户说
        raw_kept.keep(work, PROJECT[plugin], '', heads, top)
        return ''
    if plugin in APART or plugin == 'deliver' and args[:1] and args[0] in WORDS_ONLY:
        return ''
    sends, given, made = plugin in SENDS, _files(work, plugin, args), _made_now(work, text, since, args)
    look = list(dict.fromkeys([*(given if sends else []), *made]))
    if not look:
        return ''
    book = footage.Book(work)
    got = asks(work, top, book)
    if not any(got):
        return ''
    said = []   # (说的话, 那一条)
    for path in look:
        said += [(line(path.name, r), r) for r in _rows(work, path, got, book, HAND if sends and path in given else None)]   # 刚做出来的自己没记来历，下面照它是拿什么做的说
    fresh, made_of = [p for p in made if p not in given and not book.known(p)], [p for p in given if p not in made]
    if fresh and made_of:   # 做出来的新文件没记来历（按句分镜、封面这类）：看它是拿什么做的，照实说是哪一份里的；也记一笔，以后送它出去时认得出来
        if not said:
            for path in made_of:
                said += [(f'「{fresh[0].name}」{f"等 {len(fresh)} 份" if len(fresh) > 1 else ""}是拿下面这份素材做的：' + line(path.name, r), r) for r in _rows(work, path, got, book, OURS)]
        derive(work, fresh, made_of)
    if not said:
        return ''
    seen = {x: r for x, r in reversed(said)}
    every = list(dict.fromkeys(x for x, _ in said))
    cut = lambda lines: lines[:MOST] + ([f'另外还有 {len(lines) - MOST} 处也是这样。'] if len(lines) > MOST else [])   # noqa: E731
    if user:
        return '\n'.join(cut(every))
    raw_kept.keep(work, 'sent' if sends else 'made', '、'.join(dict.fromkeys(p.name for p in look))[:200], cut(every), top)
    apart = '、'.join(re.findall(r'照写的原因（.*?）没带 ([^，\n]*)，', text, re.S)).split('、')   # 切片段写了原因、照用户说的没带的那几件：再劝去退回，整条片子的码就都没了
    new = [x for x in every if not (seen[x]['how'] in ('left', 'older') and ('没能带上' in text and seen[x]['name'] in text or seen[x]['name'] in apart))]   # 做它的时候自己已经说过这一件带不上的，不对成员再说一遍
    return '\n'.join([*cut(new), tail(new)]) if new else ''


def film(work, files, skip=()):
    """剪辑出好了成片：里面有没遮好的几秒，记下来，交片时软件自己对用户说（给成员的那一句由 shell/cut/post-loose.cjs 说过了）。
    skip：成员写了原因、照样用没处理过的画面的那几秒 [(从, 到)]，那一处另有一句（raw_kept.py），不说两遍。"""
    try:
        book = footage.Book(work)
        got = asks(work, book=book)
        for file in files:
            path = Path(work) / str(file)
            found = rows(work, path, got, book=book) if path.is_file() else []
            raw_kept.keep(work, 'film', str(file), [line(path.name, r) for r in found if not (r['how'] in ('left', 'older') and r['from'] is not None and any(a <= r['from'] + 0.1 and b >= r['to'] - 0.1 for a, b in skip))])
    except BROKEN:
        pass


def told(work, path, top=None):
    """要把这一份交出去以前，用户该听到的话，一处一句（手机上、直接送文件）。"""
    book = footage.Book(work)
    return [line(Path(path).name, r) for r in rows(work, path, asks(work, top, book), book=book)]


def still(work, doc, at, rel, said='', sources=None):
    """cut still --save 存的一张图：这一秒放着的画面里有没遮好的，照实说，也记下来，以后把图送出去时还认得。doc 是真拿去画的那一份时间线。said：存图的时候已经说过的话，里面点过名的不再说。"""
    try:
        if sources is None:
            # 直接查时间线。保存截图时调用方会给出实际取到的帧，含转场和换上的遮挡。
            sources = []
            for t in doc['tracks']:
                for c in t['clips'] if t['kind'] == 'video' and not t.get('hidden') else []:
                    if c.get('hidden') or c.get('solid') or not c.get('media') or not c['start'] <= at < c['start'] + c['duration']:
                        continue
                    speed = 0 if c.get('freeze') else float(c.get('speed', 1) or 1)
                    when = float(c.get('in', 0) or 0) + ((c['start'] + c['duration'] - at) if c.get('reverse') else (at - c['start'])) * speed
                    sources.append(dict(file=c['media'], at=0, long=1, speed=0, **{'from': when}))
        path, book = Path(work) / rel, footage.Book(work)
        try:
            pieces = [dict(p, **_which(work, p['file'])) for p in sources]
            _write(work, path, pieces)   # 还没要过遮挡的也记：以后才要的，送这张图时认得出来
        except BROKEN:
            pass   # 图已经存好了，当场照时间线查，不靠这份记录
        got = asks(work, book=book)
        found = [dict(x, deep=x['deep'] + 1) for p in sources
                 for x in book.layers(p['file'], p['from'], p['from'] + p.get('seconds', 0), 0.0, 0.0, 1.0)] if any(got) else []
        return list(dict.fromkeys(line(path.name, r) for r in _find(work, book, found, got, None) if not (r['name'] and r['name'] in said)))
    except BROKEN:
        return []


def _which(work, rel):
    """记的时候写清用的是哪一份：用户的素材记大小就够，软件做出来的会重做、重切，多记一个指纹。"""
    path = Path(work) / rel
    return dict(file=rel, size=path.stat().st_size, **({} if rel.startswith('素材/') else {'quick': masked._quick(path)}))


def _write(work, path, pieces, **more):
    home, quick = Path(work) / BOOK, masked._quick(path)
    home.mkdir(parents=True, exist_ok=True)
    half = home / f'.{quick[:16]}.{os.getpid()}.写到一半'
    half.write_text(json.dumps(dict(kind='creator.film', version=1, file=path.resolve().relative_to(Path(work).resolve()).as_posix(), size=path.stat().st_size, quick=quick, pieces=pieces, **more),
                               ensure_ascii=False), encoding='utf-8')
    os.replace(half, home / f'{quick[:16]}.json')


def derive(work, made, sources):
    """新做出来的文件用了 sources，是哪几秒不知道：记一笔，以后送它出去时也认得出来。"""
    try:
        top = Path(work).resolve()
        pieces = [dict(_which(work, p.resolve().relative_to(top).as_posix()), **{'from': 0, 'at': 0, 'long': 1e6, 'speed': 1}) for p in sources if top in p.resolve().parents]
        for path in made if pieces else []:
            _write(work, path, pieces, rough=True)
    except BROKEN:
        pass
