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


def numbers_of(scene):
    """这一场上要对的数：[(数, 单位)]。"""
    from . import templates as T
    text = scene.get('text') or {}
    if scene.get('template') == '数字':
        return [(T.number_of(text.get('value')), str(text.get('unit') or '').strip()[:6])]
    return [(T.fmt(v), p) for _, v, p in T.bars_of(text.get('bars'))]


def rolling(said, start):
    """数字卡滚多少毫秒：said 是成片第几秒说到（None 是没说到），start 是这张卡从成片第几秒出现。"""
    if said is None:
        return QUIET
    room = int(round((said - start) * 1000)) - AHEAD
    return 0 if room < LEAST else min(room, MOST)


def settle(work, ctx, plan, name, episode, at, by_hand=lambda scene: False):
    """放进时间线以前：照说到每个数的那一刻，重定每一场的 roll。只管新做的（分镜里有 roll 的）。
    by_hand：这一场的场景文件成员手改过。手改过的不动（重出会把改的冲掉），只说第几秒说到，请成员自己对。
    回 (改了哪几场, 给成员的话)；成员的话只说数字卡和柱状图说到的是第几秒、停在第几秒。"""
    mine = [s for s in plan['scenes'] if s.get('template') in TEMPLATES and 'roll' in s]
    if not mine:
        return [], ''
    spans, changed, told = W.spans(plan), [], []
    for s in mine:
        a, b = (x + at for x in spans[str(s['id'])])
        words = talk(work, ctx, name, episode, a - BEFORE, b)
        times = [said_at(words, v, u) if words else None for v, u in numbers_of(s)]
        if by_hand(s):
            some = [f'{v}{u} 第 {round(t, 2):g} 秒' for (v, u), t in zip(numbers_of(s), times) if t is not None]
            if some:
                told.append(f'第 {s["id"]} 场你手改过，软件没动它，口播在成片这几秒说到：{"、".join(some)}，请自己对一下，那一刻画面上要已经是这个数')
            continue
        if s['template'] == '数字':
            roll, said, (value, unit) = rolling(times[0], a), times[0], numbers_of(s)[0]
            if said is not None:
                told.append(f'第 {s["id"]} 场的 {value}{unit}：成片第 {round(said, 2):g} 秒说到，' + (f'第 {round(a + roll / 1000, 2):g} 秒就停稳了' if roll else '来不及滚，一出来就是整数'))
        else:
            roll = [None if t is None else max(0, int(round((t - a) * 1000)) - AHEAD) for t in times]
            some = [f'{v}{u}（第 {round(t, 2):g} 秒）' for (v, u), t in zip(numbers_of(s), times) if t is not None]
            if some:
                told.append(f'第 {s["id"]} 场照说到的时刻出数：{"、".join(some)}，说到以前都已经在画面上')
        if roll != s['roll']:
            s['roll'] = roll
            changed.append(s)
    return changed, '数字对着口播：' + '；'.join(told) + '。' if told else ''
