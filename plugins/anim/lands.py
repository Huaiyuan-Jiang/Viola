"""数字卡、柱状图上的数，在嘴上说到它的那一刻，画面上必须已经是它。

说到的时刻由 cut 算（cut said 的请求里写 words，回来带着那几秒的逐词时间）。放进时间线的时候知道这张卡从成片第几秒出现，两边一减，
就是数字在卡里最晚第几毫秒要停稳：提前 AHEAD 停住，前面的时间拿来滚，最多滚 MOST；不够 LEAST 的不滚，一出来就是整数。
那几秒没说到这个数的（只在画面上出现），照 QUIET 滚一小会儿。没转写过、接不上剪辑的，也照 QUIET。
每一场的 roll 记在分镜里：数字卡是滚多少毫秒（0 是不滚），柱状图是每根柱子的数最晚第几毫秒要看得见（没说到的是 null）。
没有 roll 的是以前做的，照以前的样子出，不改。"""
import json
import re

from . import figures
from . import work as W

AHEAD = 200     # 说到以前这么多毫秒就停稳。转写记的时刻比真出声晚：拿音量量过 45 个停顿后开口的字，中间那个晚 70 毫秒，最多晚 160
LEAST = 350     # 能滚的时间不到这么多毫秒，就不滚了：一晃而过看不清，还不如直接出整数
MOST = 1200     # 最多滚这么久
QUIET = 800     # 没说到这个数、或者不知道说没说到的，滚这么久
BEFORE = 2.0    # 卡出来以前这么多秒以内说过的，也算说到了：一出来就要是整数
WINDOW = 8      # 一个数最多由这么多个词拼成（三 百 九 十 九 点 五）
TEMPLATES = ('数字', '柱状')
DIGIT = '0-9零〇一二两三四五六七八九十百千万亿点'
TIMES = {'十': 10, '百': 100, '千': 1000, '万': 1e4, '亿': 1e8}


def plain(text):
    return re.sub(r'(?<!\d)\.|\.(?!\d)|[^\w%.]|_', '', figures.plain(text))


def same(value, unit, text):
    """这几个字说的是不是这个数：400 和「四百」「四百块」，3.5 配单位「万」和「三万五」，35 配「%」和「百分之三十五」。"""
    said = re.fullmatch(r'(\d+(?:\.\d+)?)(\D*)', plain(text))
    if not said:
        return False
    number, tail = float(said[1]), said[2]
    want = abs(float(value))
    if '%' in tail and '%' not in plain(f'1{unit}'):
        return False
    times = next((v for k, v in TIMES.items() if str(unit).startswith(k)), 1)
    return abs(number - want * times) < 1e-6 or times != 1 and abs(number - want) < 1e-6 and tail[:1] == str(unit)[:1]


def goes_on(before, after):
    """后一个词是不是接着前一个词在说同一个数：四百 接 五十，三万 接 五千。隔了 0.3 秒以上的不算。"""
    return after[0] - before[1] < 0.3 and bool(re.search(f'[{DIGIT}]$', before[2])) and bool(re.match(f'[{DIGIT}%％]', after[2]))


def said_at(words, value, unit=''):
    """这个数头一次从成片第几秒开始说，没说到回 None。words 是 [(起, 止, 词)]。只是更长的一个数里的一截的不算（四百五十里的四百）。"""
    for i in range(len(words)):
        if i and goes_on(words[i - 1], words[i]):
            continue
        for j in range(i, min(len(words), i + WINDOW)):
            if j > i and words[j][0] - words[j - 1][1] > 0.6:
                break
            if same(value, unit, ''.join(w for *_, w in words[i:j + 1])) and not (j + 1 < len(words) and goes_on(words[j], words[j + 1])):
                return words[i][0]
    return None


def pieces(a, b, text, spread=True):
    """一个词里数字和别的字连在一起的拆开（一共卖了400份），时间照字数摊；字幕一整句的不摊，都算从句首开始说。"""
    out, at = [], 0
    for x in re.findall(f'[{DIGIT}.%％]+|[^{DIGIT}.%％]+', text):
        start = a + (b - a) * at / len(text) * spread
        out.append((round(start, 3), round(a + (b - a) * (at + len(x)) / len(text), 3) if spread else round(start, 3), x))
        at += len(x)
    return out


def talk(work, ctx, name, episode, a, b):
    """成片 a 到 b 秒的逐词：[(起, 止, 词)]。没转写过、只有字幕的，一句当一个词（最早从这一句开头算说到了）。接不上、没人说话、读不出来都回 None。"""
    hand = ctx.get('anim_said')
    if not callable(hand):
        return None
    request = W.folder(work, W.HOME) / f'.讲话_{name}.json'
    W.write_text(request, json.dumps({'from': max(0.0, a), 'to': b, 'words': True}, ensure_ascii=False))
    try:
        _, code = hand(episode, W.rel_of(work, request))
        got = json.loads(request.read_text(encoding='utf-8'))
        words = [one for x, y, w in got.get('words') or [] for one in pieces(float(x), float(y), str(w))]
        lines = [one for s in got.get('sentences') or [] if s.get('by') for one in pieces(float(s['start']), float(s['end']), str(s['text']), False)]
    except (OSError, ValueError, KeyError, TypeError, W.Bad):
        return None
    finally:
        try:
            request.unlink()
        except OSError:
            pass
    return sorted(words + lines, key=lambda w: w[0]) or None


def joined(words, a, b):
    """a 到 b 秒里讲的，连成一句：词和词隔得开的地方断开，免得两个数连成一个。"""
    out, last = '', None
    for x, y, w in words or []:
        if y > a and x < b:
            out += ('，' if last is not None and x - last > 0.5 else '') + w
            last = y
    return out


def numbers_of(scene):
    """这一场上要对的数：[(数, 单位)]。"""
    from . import templates as T
    text = scene.get('text') or {}
    if scene.get('template') == '数字':
        return [(T.number_of(text.get('value')), str(text.get('unit') or '').strip()[:6])]
    return [(T.fmt(v), p) for _, v, p in T.bars_of(text.get('bars'))]


def named(scene):
    """这一场上的数带着名字：[(数, 单位, 名字)]。数字卡的名字是底下那行说明。"""
    from . import templates as T
    text = scene.get('text') or {}
    names = [str(text.get('label') or '')] if scene.get('template') == '数字' else [n for n, _, _ in T.bars_of(text.get('bars'))]
    return [(v, u, n) for (v, u), n in zip(numbers_of(scene), names)]


def figures_on(plan):
    """这段动画现在的每一个数：[[场号, 300份], …]。记在分镜里，放过以后没改过数的不再对。"""
    return [[str(s['id']), f'{v}{u}'] for s in plan['scenes'] if s.get('template') in TEMPLATES for v, u in numbers_of(s)]


def spot(place, second):
    """动画里第几秒，是成片第几秒。place 是 (放在成片第几秒, 从动画第几秒开始放, 速度)。"""
    start, inn, speed = place
    return start + (second - inn) / speed


def check(work, ctx, plan, name, episode, places, settled=()):
    """放进时间线以前：数字卡、柱状图上的数和它在画面上那几秒讲的对一遍。放在几处的（places）每一处都对：换上去是一起换的。
    回 (对不上的 [(场号, 卡上写的, 为什么)], 哪一处都没讲到的 [场号和数], 有没有对成)。
    用户自己说过的数、settled（已经在片子里、数没改过的）不对。"""
    from . import card_lines
    asked = ctx.get('heard')
    asked = list(asked()) if callable(asked) else []
    spans, wrong, unsaid, done = W.spans(plan), [], [], True
    for s in plan['scenes'] if callable(ctx.get('anim_said')) else ():
        if s.get('template') not in TEMPLATES:
            continue
        cards = [x for x in named(s) if [str(s['id']), f'{x[0]}{x[1]}'] not in settled and not card_lines.wanted(f'{x[0]}{x[1]}', asked)]
        if not cards:
            continue
        off, quiet, heard = {}, [], False
        for place in places:
            a, b = (spot(place, x) for x in spans[str(s['id'])])
            words = talk(work, ctx, name, episode, a - BEFORE, b + 0.6)
            heard = heard or words is not None
            bad, still = figures.off_talk(cards, joined(words, a - 0.3, b + 0.6), joined(words, a - BEFORE, b + 0.6))
            for x, y in bad:
                off.setdefault(x, []).append((f'成片第 {round(a, 1):g} 秒那一处' if len(places) > 1 else '那几秒') + f'讲的是 {"、".join(y)}')
            quiet.append(still)
        done = done and heard
        wrong += [(str(s['id']), x, f'第 {s["id"]} 场写的是 {x}，{"，".join(y)}') for x, y in off.items()]
        unsaid += [f'第 {s["id"]} 场的 {x}' for x in quiet[0] if x not in off and all(x in y for y in quiet)]
    return wrong, unsaid, done


def rolling(said, place, first):
    """数字卡在动画里滚多少毫秒：said 是成片第几秒说到（None 是没说到），first 是这一场从动画第几秒开始。片段变过速的，滚的时间跟着换算。"""
    speed = place[2]
    if said is None:
        return int(round(QUIET * speed))
    room = (said - spot(place, first)) * 1000 - AHEAD   # 观众看到的毫秒
    return 0 if room < LEAST else int(round(min(room, MOST) * speed))


def mine(plan):
    """归这里管的几场：新做的数字卡、柱状图（分镜里有 roll 的）。"""
    return [s for s in plan['scenes'] if s.get('template') in TEMPLATES and 'roll' in s]


def earlier(now, before):
    """有没有哪个数现在说到得比上次放的时候早（差 50 毫秒以内不算）。"""
    return any(x is not None and (y is None or x < y - 50) for x, y in zip(now or [], before or [None] * len(now or [])))


def settle(work, ctx, plan, name, episode, places, by_hand=lambda scene: False):
    """放进时间线以前：照说到每个数的那一刻，重定每一场的 roll。只管新做的（分镜里有 roll 的）。
    by_hand：这一场的场景文件成员手改过。手改过的不动（重出会把改的冲掉），只说第几秒说到，请成员自己对。
    places：这个动画在时间线上放着的每一处 [(放在成片第几秒, 从动画第几秒开始放, 速度)]。放了几处的照最早说到的那一处定，哪一处都不会晚。
    回 (改了哪几场, 给成员的话)；成员的话只说数字卡和柱状图说到的是第几秒、停在第几秒。"""
    if not mine(plan):
        return [], ''
    spans, changed, told = W.spans(plan), [], []
    for s in mine(plan):
        first, end = spans[str(s['id'])]
        heard = []   # 每一处：每个数是成片第几秒说到的
        for place in places:
            a, b = spot(place, first), spot(place, end)
            words = talk(work, ctx, name, episode, a - BEFORE, b)
            heard.append([said_at(words, v, u) if words else None for v, u in numbers_of(s)])
        times, a = heard[0], spot(places[0], first)
        s['said'] = [min((int(round((t - spot(p, first)) * 1000 * p[2])) for p, ts in zip(places, heard) if (t := ts[k]) is not None), default=None) for k in range(len(times))]   # 动画里第几毫秒说到
        if by_hand(s):
            some = [f'{v}{u} 第 {round(t, 2):g} 秒' for (v, u), t in zip(numbers_of(s), times) if t is not None]
            if some:
                told.append(f'第 {s["id"]} 场你手改过，软件没动它，口播在成片这几秒说到：{"、".join(some)}，请自己对一下，那一刻画面上要已经是这个数')
            continue
        if s['template'] == '数字':
            roll, said, (value, unit) = min(rolling(ts[0], p, first) for p, ts in zip(places, heard)), times[0], numbers_of(s)[0]
            if said is not None:
                told.append(f'第 {s["id"]} 场的 {value}{unit}：成片第 {round(said, 2):g} 秒说到，' + (f'第 {round(a + roll / 1000 / places[0][2], 2):g} 秒就停稳了' if roll else '来不及滚，一出来就是整数'))
        else:
            roll = [None if t is None else max(0, int(t - AHEAD * places[0][2])) for t in s['said']]
            some = [f'{v}{u}（第 {round(t, 2):g} 秒）' for (v, u), t in zip(numbers_of(s), times) if t is not None]
            if some:
                told.append(f'第 {s["id"]} 场照说到的时刻出数：{"、".join(some)}，说到以前都已经在画面上')
        if roll != s['roll']:
            s['roll'] = roll
            changed.append(s)
    return changed, '数字对着口播：' + '；'.join(told) + '。' if told else ''
