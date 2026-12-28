"""贴纸库的命令。

cut sticker list [分类]               看全部贴纸（表情、箭头、标注、综艺、节日、常用）
cut sticker search 词 [词 …]          按用途、样子、意思搜（近义词也认），收藏的排前面
cut sticker 集名 名字 [--at 秒 | --on 片段编号] [--dur 秒] [--pos 右上|左上|右下|左下|上|下|中|左|右|x,y] [--size 0.2] [--anim 入场,循环,出场|none]
cut sticker 集名 auto [--track 字幕轨] [--most 5]   按字幕里说的话配贴纸（笑死→笑哭、注意→感叹号、价格→爆款……），一步加完一次 undo 全撤
贴纸是透明 PNG，第一次用时画进项目的 素材/贴纸/，放在画面轨「贴纸」上（在别的画面上面），动画用 cut style 的画面入场、循环、出场。
"""
import re
import uuid
from copy import deepcopy
from pathlib import Path

from . import looks, looks_find, ops, sticker_draw, user_store
from .ops import Bad, r6

FOLDER = '素材/贴纸'
DEFAULT_ANIM = {'表情': ['in-pop', 'loop-hop', 'out-shrink'], '箭头': ['in-left', 'loop-sidestep', 'out-fade'], '标注': ['in-wipe-left', 'out-fade'],
                '综艺': ['in-slam', 'loop-shake-burst', 'out-pop'], '节日': ['in-drop', 'loop-sway', 'out-fade'], '常用': ['in-pop', 'loop-pulse', 'out-shrink']}
POS_WORDS = {'右上': (1, 1), '左上': (-1, 1), '右下': (1, -1), '左下': (-1, -1), '上': (0, 1), '下': (0, -1), '中': (0, 0), '中间': (0, 0), '左': (-1, 0), '右': (1, 0),
             'tr': (1, 1), 'tl': (-1, 1), 'br': (1, -1), 'bl': (-1, -1), 'top': (0, 1), 'bottom': (0, -1), 'center': (0, 0), 'left': (-1, 0), 'right': (1, 0)}

# 字幕里说到什么配什么（auto 用）：正则 → 贴纸，按顺序先对上的算
SAY = [   # 只收说得出意思的词，不收单字：「元」会对上「单元」，「火」会对上「火车」，「牛」会对上「牛肉」
    (r'哈哈|笑死|笑出|绷不住|好好笑|太搞笑', 'face-lol'), (r'震惊|竟然|居然|没想到|不敢相信|天哪|我的天', 'face-shock'), (r'喜欢|爱了|心动|好美|好看|太美', 'face-love'),
    (r'注意|小心|警告|千万别|一定要|切记|别忘', 'mark-exclaim'), (r'为什么|怎么回事|什么意思|\?|？', 'mark-question'), (r'推荐|必买|好用|值得|闭眼入', 'pop-thumb'),
    (r'便宜|价格|折扣|优惠|只要\s*\d|\d+\s*(?:块钱|块|元)|促销|秒杀', 'pop-hot'), (r'新品|上新|首发|刚出', 'pop-new'), (r'第一名|冠军|最强|顶级', 'pop-crown'),
    (r'看这里|就是这里|就是这个|看这个', 'arrow-down'), (r'对的|正确|没错|成功了', 'mark-check'), (r'错了|不对|别买|踩雷|避雷|不要买', 'mark-cross'),
    (r'生日', 'fest-cake'), (r'新年|过年|春节|拜年', 'fest-fu'), (r'礼物|惊喜|抽奖', 'fest-gift'), (r'加油|冲鸭|冲冲冲|冲啊|出发', 'word-go'),
    (r'尴尬|社死|冷场', 'face-awkward'), (r'生气|气死|离谱', 'face-angry'), (r'哭了|难过|伤心|破防|泪目', 'face-sob'), (r'好困|困了|犯困|睡觉|熬夜|晚安', 'face-sleepy'),
    (r'好吃|真香|美味', 'word-yum'), (r'厉害|太牛|好牛|真牛|牛啊|绝了|太强', 'word-wow'), (r'超火|好火|火了|爆火|爆款|热门', 'pop-fire'), (r'音乐|唱歌|这首歌|歌曲', 'pop-note'),
]


def lib():
    return sticker_draw.LIB


def need_pillow():
    if not sticker_draw.ok():
        raise Bad('这台电脑的 Python 缺 Pillow，贴纸画不出来。贴纸先用表情文字代替（cut text 集名 "😂" 再 cut set 改字体 Segoe UI Emoji）。')


def ensure_png(work, name):
    """把这张贴纸画进项目（已经有就直接用），回相对路径。"""
    need_pillow()
    rel = f'{FOLDER}/{name}.png'
    path = Path(work) / rel
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f'.{name}.{uuid.uuid4().hex}.tmp.png')
        sticker_draw.draw(name).save(tmp)
        tmp.replace(path)
    return rel


def overlay_track(doc, name='贴纸'):
    """叫这个名字的画面轨；没有就在所有画面轨最上面加一条。"""
    for t in doc['tracks']:
        if t.get('kind') == 'video' and t.get('name') == name:
            return t
    used = {t.get('id') for t in doc['tracks']}
    n = 2
    while f'v{n}' in used:
        n += 1
    t = dict(id=f'v{n}', kind='video', name=name, muted=False, hidden=False, locked=False, clips=[])
    last = max((i for i, x in enumerate(doc['tracks']) if x.get('kind') == 'video'), default=-1)
    doc['tracks'].insert(last + 1, t)
    return t


def text_track(doc, name):
    for t in doc['tracks']:
        if t.get('kind') == 'text' and t.get('name') == name:
            return t
    used = {t.get('id') for t in doc['tracks']}
    n = 1
    while f't{n}' in used:
        n += 1
    t = dict(id=f't{n}', kind='text', name=name, muted=False, hidden=False, locked=False, clips=[])
    doc['tracks'].append(t)
    return t


def _free(t, c):
    return not any(c['start'] < x['start'] + x['duration'] - 1e-6 and c['start'] + c['duration'] > x['start'] + 1e-6 for x in t['clips'])


def put(doc, kind, name, clip):
    """放进叫 name（或 name2、name3…）的轨里第一条那段时间空着的；都占着就再开一条。同一条轨上片段不能重叠（剪辑页会把重叠的挪走）。"""
    k = 1
    while True:
        tn = name if k == 1 else f'{name}{k}'
        t = overlay_track(doc, tn) if kind == 'video' else text_track(doc, tn)
        if _free(t, clip):
            ops.place(t, clip)
            return t
        k += 1


def position(pos, size, canvas):
    """位置词或 x,y → 画布坐标（中心偏多少，1 是半个画布）。贴纸边离画面边留 6%，竖屏上下多留一些给平台的标题和按钮。"""
    W, H = float(canvas.get('width') or 1920), float(canvas.get('height') or 1080)
    if isinstance(pos, (tuple, list)):
        return float(pos[0]), float(pos[1])
    pos = str(pos or '右上').strip()
    if re.fullmatch(r'-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?', pos):
        x, y = (float(v) for v in pos.split(','))
        return x, y
    if pos not in POS_WORDS:
        raise Bad(f'--pos 写 {"、".join(k for k in POS_WORDS if not k.isascii())} 之一，或者 x,y（-1 到 1，向右、向上为正），你写的是 {pos!r}。')
    sx, sy = POS_WORDS[pos]
    side = size * min(W, H)
    tall = H >= 1.5 * W
    hx = min(1.0, side / W + 0.08)   # 贴纸大到放不进那个角时贴着中线放，不翻到另一边
    hy = min(1.0, side / H + (0.22 if tall else 0.1))
    return round(sx * (1 - hx), 4), round(sy * (1 - hy), 4)


def make_clip(doc, cid, rel, start, dur, x, y, size, anim, strict=False):
    """strict：动画是用户点名的，放不下就照实说；按种类默认配的，片段太短放不下循环就去掉循环，再放不下就不加动画。"""
    c = dict(id=cid, start=r6(start), duration=r6(dur), media=rel, freeze=True, x=x, y=y, scale=round(size, 4), opacity=1, volume=0, **{'in': 0})
    tries = [list(anim)] if strict else [list(anim), [a for a in anim if not a.startswith('loop')], []]
    for names in tries:
        if not names:
            break
        try:
            c, _ = looks.apply('video', dict(c), names)
            break
        except ValueError as e:
            if strict:
                raise Bad(f'贴纸动画写错了：{e}')
    ops.remember(doc, rel, dict(kind='image', width=512, height=512, duration=0, has_audio=False))
    return c


def anim_of(given, cat):
    if given is None:
        return DEFAULT_ANIM.get(cat, ['in-pop', 'out-fade'])
    if given.strip().lower() in ('none', '无', '不要', ''):
        return []
    names = [x.strip() for x in re.split(r'[,，\s]+', given) if x.strip()]
    for n in names:
        if n.startswith('text-') or n not in looks.LIB or looks.LIB[n]['part'] not in ('in', 'out', 'loop'):
            raise Bad(f'--anim 里的 {n} 不是画面的入场、出场或循环动画。cut style list clip-in（clip-out、clip-loop）看名字，比如 in-pop,loop-float,out-fade。')
    return names


# ---------- 列表和搜索 ----------

def listing(work, cat=''):
    if cat and cat not in sticker_draw.CATS:
        raise Bad(f'贴纸分类写 {"、".join(sticker_draw.CATS)} 之一，你写的是 {cat!r}。')
    fav = set(user_store.favs(work).get('sticker', []))
    out = [f'贴纸 {len(lib())} 张，{len(sticker_draw.CATS)} 类（小薇自己画的透明贴纸，第一次用时画进 素材/贴纸/）：']
    for c in sticker_draw.CATS:
        if cat and c != cat:
            continue
        rows = [n for n, s in lib().items() if s['cat'] == c]
        out.append(f'【{c}】{len(rows)} 张：' + '、'.join(f'{"★" if n in fav else ""}{n} {lib()[n]["label"]}' for n in rows))
    out.append('放上去：cut sticker 集名 名字 --at 秒 --pos 右上（--on 字幕编号 跟着那句字幕出现）；按字幕自动配：cut sticker 集名 auto；搜：cut sticker search 笑死。')
    return '\n'.join(out)


def search(work, words):
    words = [w for w in words if w.strip()]
    if not words:
        raise Bad('写要搜的词，比如 cut sticker search 笑、cut sticker search 箭头 重点。')
    fav = set(user_store.favs(work).get('sticker', []))
    found = []
    for n, s in lib().items():
        hay = f'{n} {s["label"]} {s["cat"]} {s["tags"]}'.lower()
        score = 0
        for w in words:
            alts = looks_find.expand(w)
            best = max((3 if a in s['label'].lower() or a in n else 2 if a in s['cat'] else 1 if a in hay else 0) * (1 if a == w.lower() else 0.6) for a in alts)
            if not best:
                break
            score += best
        else:
            found.append((-(score + (0.5 if n in fav else 0)), n))
    if not found:
        return f'没搜到「{" ".join(words)}」的贴纸。换个说法（用途：重点、指向、片尾；情绪：笑、哭、震惊；节日：生日、春节），或者 cut sticker list 看全部。'
    found.sort()
    out = [f'搜「{" ".join(words)}」找到 {len(found)} 张，最贴的排前面（★ 是收藏的）：']
    for _, n in found[:20]:
        s = lib()[n]
        out.append(f'- {"★" if n in fav else ""}{n} {s["label"]}（{s["cat"]}）：{s["tags"]}')
    out.append('放上去：cut sticker 集名 名字 --at 秒 [--pos 右上] [--size 0.2]；收藏：cut fav add 名字。')
    return '\n'.join(out)


# ---------- 放 ----------

def opts(argv):
    o = dict(at=None, on='', dur=None, pos=None, size=None, anim=None, why='', force=False, track='', most=5)
    rest, i = [], 0
    while i < len(argv):
        a = argv[i]
        key, eq, val = a.partition('=')
        if a == '--force':
            o['force'] = True
        elif key in ('--at', '--on', '--dur', '--pos', '--size', '--anim', '--why', '--track', '--most'):
            if not eq:
                if i + 1 >= len(argv):
                    raise Bad(f'{a} 后面要写值。写法：{USAGE}')
                val = argv[i + 1]
                i += 1
            o[key[2:]] = val
        elif a.startswith('--'):
            raise Bad(f'cut sticker 没有 {a} 这个选项。写法：{USAGE}')
        else:
            rest.append(a)
        i += 1
    return rest, o


def num(v, what, lo=None, hi=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise Bad(f'{what} 要写数，你写的是 {v!r}。')
    if (lo is not None and x < lo) or (hi is not None and x > hi):
        raise Bad(f'{what} 要在 {lo:g} 到 {hi:g} 之间，你写的是 {x:g}。')
    return x


def place(work, me, episode, names, o):
    for n in names:
        if n not in lib():
            hit = search(work, [n]) if n.strip() else ''
            raise Bad(f'没有叫 {n} 的贴纸。' + (hit.split('\n')[1] if hit.count('\n') > 1 and hit.startswith('搜') else '') + ' 用 cut sticker search 词 或 cut sticker list 找名字。')
    name, rel_ep, path = ops.episode(work, episode)
    size = num(o['size'], '--size', 0.03, 1) if o['size'] is not None else None
    rels = {n: ensure_png(work, n) for n in names}

    def plan(doc):
        canvas = doc.get('canvas') or {}
        if o['on']:
            tr, ref = ops.clip_of(doc, o['on'])
            at, dur = float(ref['start']), num(o['dur'], '--dur', 0.2, 600) if o['dur'] else float(ref['duration'])
        else:
            if o['at'] is None:
                raise Bad(f'写贴纸在第几秒出现：--at 秒，或者 --on 字幕编号 跟着那句字幕（cut show {name} 看编号）。')
            at = num(o['at'], '--at', 0, 36000)
            dur = num(o['dur'], '--dur', 0.2, 600) if o['dur'] else 2.5
        ids, said, used = [], [], []
        W = float(canvas.get('width') or 1920)
        for k, n in enumerate(names):
            s = lib()[n]
            sz = size or (0.22 if s['cat'] == '综艺' else 0.18)
            pos = o['pos'] or ('右上' if k == 0 else ['左上', '右下', '左下'][(k - 1) % 3])
            x, y = position(pos, sz, canvas)
            if o['pos'] and k:   # 几张写了同一个位置：沿着同一条边往画面中间错开，不叠在一起
                step = 2 * sz * min(W, float(canvas.get('height') or 1080)) / W + 0.04
                x = round(x - (1 if x > 0 else -1 if x < 0 else (-1) ** k) * step * k, 4)
            start = at
            cid = ops.new_id(doc)
            clip = make_clip(doc, cid, rels[n], start, dur, x, y, sz, anim_of(o['anim'], s['cat']), strict=o['anim'] is not None)
            t = put(doc, 'video', '贴纸', clip)
            used += [t['id']] if t['id'] not in used else []
            ids.append(cid)
            said.append(f'{cid}：{n} {s["label"]}，在 {t["id"]} 的 {start:g} 到 {start + dur:g} 秒，位置 x={x:g} y={y:g}，大小 {sz:g}（画面短边的几成）')
        what = f'加了 {len(names)} 张贴纸'
        return dict(what=what, track=t['id'], at=at, dur=dur, tracks=used, new=ids[0], apply=lambda d: d,
                    say=lambda d: '加好了：\n' + '\n'.join(said) + f'\n动画按贴纸种类配好了（--anim 可改，none 不要动画）；挪位置 cut set {name} {ids[0]} x=0.5 y=0.6，换大小 scale=0.25。' + ops.rev(d))

    def plan_wrap(doc):
        work_copy = deepcopy(doc)   # 在副本上排好，存的时候整份换上；查不过就什么都没动
        c = plan(work_copy)
        c['apply'] = lambda d: work_copy
        return c
    return ops.step(work, me, name, 'add', plan_wrap, o['why'], o['force'])


def auto(work, me, episode, o):
    name, _, path = ops.episode(work, episode)
    most = int(num(o['most'], '--most', 1, 30))
    doc0 = ops.load_doc(path, f'时间线/{name}.json')
    tracks = [t for t in doc0['tracks'] if t.get('kind') == 'text' and (not o['track'] or t.get('id') == o['track'] or t.get('name') == o['track'])]
    if not o['track'] and any('字幕' in str(t.get('name') or '') and t['clips'] for t in tracks):   # 有字幕轨就只对着字幕配，标题、片头片尾的字不算
        tracks = [t for t in tracks if '字幕' in str(t.get('name') or '')]
    if not tracks:
        raise Bad(f'这一集没有文字轨可以对着配贴纸。先放字幕（cut subs 或 cut words），或者用 cut sticker {name} 名字 --at 秒 手放。')
    picks, used = [], set()
    for c in sorted((c for t in tracks for c in t['clips']), key=lambda c: c['start']):
        if len(picks) >= most:
            break
        text = re.sub(r'[ \t　]*[\r\n]+[ \t　]*', '', str(c.get('text') or ''))
        hits = []
        for pat, st in SAY:
            if st in used:
                continue
            for m in re.finditer(pat, text):
                if st in ('pop-thumb', 'word-yum', 'face-love', 'word-wow', 'pop-crown', 'mark-check', 'pop-fire'):
                    if re.search(r'(?:[不没无未非]|(?<!特)别|没有|不太|不够|不算|不怎么|谈不上|算不上)$', text[:m.start()].rstrip(' 　')):
                        continue
                hits.append((m[0], st))
                break
        if hits:   # 一句话里对上几种说法，取对上的字最长的那种（「看这里」比「这」具体）
            word, st = max(hits, key=lambda h: len(h[0]))
            picks.append((c, st, word))
            used.add(st)
    if not picks:
        return (f'字幕里没对上要配贴纸的说法（笑、震惊、注意、推荐、价格、生日之类），没有加。想加就点名：cut sticker {name} 名字 --on 字幕编号；'
                'cut sticker search 词 找名字。')
    rels = {st: ensure_png(work, st) for _, st, _ in picks}

    def plan(doc):
        canvas = doc.get('canvas') or {}
        said, ids, used = [], [], []
        for k, (ref, st, word) in enumerate(picks):
            s = lib()[st]
            sz = 0.2 if s['cat'] == '综艺' else 0.16
            x, y = position('右上' if k % 2 == 0 else '左上', sz, canvas)
            start, dur = float(ref['start']), max(1.0, min(3.0, float(ref['duration'])))
            cid = ops.new_id(doc)
            t = put(doc, 'video', '贴纸', make_clip(doc, cid, rels[st], start, dur, x, y, sz, DEFAULT_ANIM[s['cat']]))
            used += [t['id']] if t['id'] not in used else []
            ids.append(cid)
            said.append(f'{ref["id"]}「{str(ref.get("text"))[:16]}」说到「{word}」→ {cid} {st} {s["label"]}（{start:g} 秒起 {dur:g} 秒）')
        return dict(what=f'按字幕配了 {len(ids)} 张贴纸', track=t['id'], at=picks[0][0]['start'], dur=1, tracks=used, new=ids[0], apply=lambda d: d,
                    say=lambda d: f'按字幕说的话配了 {len(ids)} 张贴纸：\n' + '\n'.join(said) + f'\n不合适的 cut rm {name} 编号 去掉；整批撤销 cut undo {name}。' + ops.rev(d))

    def plan_wrap(doc):
        work_copy = deepcopy(doc)   # 在副本上排好，存的时候整份换上；查不过就什么都没动
        c = plan(work_copy)
        c['apply'] = lambda d: work_copy
        return c
    return ops.step(work, me, name, 'add', plan_wrap, o['why'], o['force'])


def command(work, me, argv):
    if not argv or argv[0] in ('-h', '--help', 'help'):
        return f'写法：{USAGE}\n{HOW}'
    if argv[0] == 'list':
        return listing(work, argv[1] if len(argv) > 1 else '')
    if argv[0] == 'search':
        return search(work, argv[1:])
    rest, o = opts(argv)
    if len(rest) < 2:
        raise Bad(f'写集名和贴纸名，比如 cut sticker 第1集 face-lol --at 3。写法：{USAGE}')
    if rest[1] == 'auto':
        return auto(work, me, rest[0], o)
    return place(work, me, rest[0], rest[1:], o)


USAGE = ('cut sticker list [表情|箭头|标注|综艺|节日|常用]；cut sticker search 词；'
         'cut sticker 集名 名字 [更多名字] [--at 秒 | --on 片段编号] [--dur 秒] [--pos 右上|左上|右下|左下|上|下|中|x,y] [--size 0.2] [--anim 入场,循环,出场|none]；'
         'cut sticker 集名 auto [--track 字幕轨] [--most 5]（按字幕里说的话配贴纸）')
EXAMPLE = 'cut sticker 第1集 face-lol --on c_ab12 --pos 右上'
HOW = (f'贴纸库：小薇自己画的 {len(sticker_draw.LIB)} 张透明贴纸（表情、箭头、标注、综艺字、节日、常用），放在画面轨「贴纸」上，'
       '跟画面片段一样能挪、缩放、加动画（默认按种类配好入场、循环、出场）。auto 照字幕内容配，回话写每张对着哪句、哪个词。')


from . import batch4 as _batch4   # noqa: E402  先 import 这个文件时，ops 里还没接上的命令在这里接上（见 batch4.register）
getattr(_batch4, 'retry', lambda: None)()
