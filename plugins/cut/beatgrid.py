"""一首歌的拍子落在哪：look beats、成片模板（用户自己的歌）、追踪拼贴用同一套办法。只用标准库，有 numpy 时快一些，算出来一样。

plugins/look、plugins/cut、plugins/post 里的 beatgrid.py 是同一份（插件之间不互相引用，有考题核对一字不差）。

只听高频时，最响的常是两下底鼓中间的镲，照它排拍子会整首差半拍；十六分音符的镲敲得密，又会显得哪一下都不重、量不出拍子。
所以这里把底鼓和军鼓那一段（低频、中低频）单独量一遍，和高频合成一条起音强度，速度、第一拍、有没有把握都照它定。"""
import math
from itertools import accumulate
from operator import mul

try:   # 可选：有就用它算得快，没有用纯 Python
    import numpy as np
except ImportError:   # pragma: no cover - 没装 numpy 的电脑
    np = None

RATE, HOP = 8000, 80   # 声音每秒几个采样；几个采样算一格（10 毫秒）
SLOW = 8               # 听低频先降到每秒 1000 个采样
FPS = RATE / HOP
AROUND = 200           # 起音强度和前后各多少格的平均比


# ---- 起音强度 ----

def biquad(kind, freq):
    """一节滤波（high 只留 freq 赫兹以上，low 只留以下），采样率是降过的那个。"""
    w = 2 * math.pi * freq * SLOW / RATE
    a, c = math.sin(w) / math.sqrt(2), math.cos(w)
    b = 1 + c if kind == 'high' else 1 - c
    return b / 2 / (1 + a), (-b if kind == 'high' else b) / (1 + a), -2 * c / (1 + a), (1 - a) / (1 + a)


def levels(samples):
    """底鼓和贝斯那一段（35 到 120 赫兹）、底鼓敲下去那一声和军鼓鼓身那一段（170 到 500 赫兹），每一格各多响。
    先降到每秒 1000 个采样再滤，逐个采样算的活只剩八分之一。"""
    a0, a1, a2, a3 = biquad('high', 35)
    b0, b1, b2, b3 = biquad('low', 120)
    c0, c1, c2, c3 = biquad('high', 170)
    p1 = p2 = q1 = q2 = r1 = r2 = s1 = s2 = 0.0
    low, mid, total, block = [], [], len(samples) // HOP, 1000 * HOP
    for at in range(0, total * HOP, block):   # 十秒一块，长歌也不占内存
        part = samples[at:min(at + block, total * HOP) + 2 * SLOW - 1]
        count = min(block, total * HOP - at) // SLOW
        part = part.tolist() + [0] * (count * SLOW + 2 * SLOW - 1 - len(part))
        run = list(accumulate(accumulate(part), initial=0))   # 三角窗平均：两次累加再隔着相减
        k = 0
        x_low = x_mid = 0.0
        for u, v, w in zip(run[0::SLOW], run[SLOW::SLOW], run[2 * SLOW::SLOW]):
            x = (u - 2 * v + w) / 64
            y = a0 * x + p1
            p1, p2 = a1 * x - a2 * y + p2, a0 * x - a3 * y
            z = b0 * y + q1
            q1, q2 = b1 * y - b2 * z + q2, b0 * y - b3 * z
            y = b0 * z + r1
            r1, r2 = b1 * z - b2 * y + r2, b0 * z - b3 * y
            x_low += y * y
            y = c0 * x + s1
            s1, s2 = c1 * x - c2 * y + s2, c0 * x - c3 * y
            x_mid += y * y
            k += 1
            if k == HOP // SLOW:
                low.append(math.sqrt(x_low / k))
                mid.append(math.sqrt(x_mid / k))
                k = 0
                x_low = x_mid = 0.0
    return low, mid


def envelopes(samples):
    """每 10 毫秒一格：(响度 dB, 高频能量的对数涨了多少)。看高频是因为镲和敲击声的头最清楚。montage.envelopes 算的是同一样东西，有考题核对。"""
    n = len(samples) // HOP
    if np is not None:
        x = np.asarray(samples[:n * HOP], dtype=np.float64).reshape(n, HOP)
        lh = np.log((np.diff(x, axis=1) ** 2).mean(axis=1) + 1.0)
        return (10 * np.log10((x * x).mean(axis=1) / 32768.0 ** 2 + 1e-10)).tolist(), np.maximum(0.0, np.diff(lh, prepend=lh[:1])).tolist()
    loud, flux, prev = [], [], None
    for k in range(n):
        seg = samples[k * HOP:(k + 1) * HOP]
        loud.append(10 * math.log10(sum(v * v for v in seg) / HOP / 32768.0 ** 2 + 1e-10))
        lh = math.log(sum((b - a) ** 2 for a, b in zip(seg, seg[1:])) / (HOP - 1) + 1.0)
        flux.append(0.0 if prev is None else max(0.0, lh - prev))
        prev = lh
    return loud, flux


def share(values, part):
    """从小到大排，排在 part 处的那个数。"""
    return sorted(values)[min(len(values) - 1, int(part * len(values)))] if values else 0.0


def rises(level):
    """每一格比前两格里低的那一格高出多少，拿这一段里最猛的那些当 1；猛过头的按 1.5 算。平平的声音（起伏不到自己响度的几成）不放大成鼓点。"""
    if len(level) < 3:
        return [0.0] * len(level)
    return scaled([0.0, max(0.0, level[1] - level[0])] + [max(0.0, c - min(a, b)) for a, b, c in zip(level, level[1:], level[2:])], level)


def swells(level):
    """每一格起的 40 毫秒比它前面的 30 毫秒响多少：底鼓的低音要响上一阵子，和弦、拨弦起头那一下也带一点低音，只有几毫秒。"""
    run, n = list(accumulate((v * v for v in level), initial=0.0)), len(level)
    return scaled([0.0] + [max(0.0, math.sqrt((run[min(n, k + 4)] - run[k]) / (min(n, k + 4) - k)) - math.sqrt(max(0.0, run[k] - run[max(0, k - 3)]) / min(3, k))) for k in range(1, n)], level)


def scaled(up, level):
    most = max(share(up, .98), .3 * share(level, .5), 1.0)
    return [min(1.5, v / most) for v in up]


def hits(samples, flux):
    """两条起音强度：(line, kick)。line 是底鼓军鼓的敲击声（中低频）为主，低频占四成，高频（flux，每一格高频能量的对数涨了多少）占一点，
    再减去前后两秒平均值的一倍半：一直在响的贝斯和铺底不留下，只留一下一下的。低频不能占多，贝斯常常自己走一套，不在拍上。
    kick 是低频响了一阵子、又带着敲击声的那些：底鼓两样都有，贝斯多半只有低频，军鼓、和弦只有敲击声。"""
    low, mid = levels(samples)
    body, mid = swells(low), rises(mid)
    most, n = max(share(flux, .98), .5), min(len(low), len(flux))
    line = [b + .4 * a + .35 * min(1.5, c / most) for a, b, c in zip(rises(low), mid, flux)]
    run = list(accumulate(line, initial=0.0))
    line = [max(0.0, v - 1.5 * (run[min(n, k + AROUND)] - run[max(0, k - AROUND)]) / (min(n, k + AROUND) - max(0, k - AROUND))) for k, v in enumerate(line)]
    return line, [min(v, max(mid[max(0, k - 1):k + 2])) for k, v in enumerate(body[:n])]


# ---- 速度 ----

def likeness(line, lags):
    """隔 lag 格自己和自己有多像（1 是一模一样）：{lag: 多像}。"""
    n, mean = len(line), sum(line) / len(line)
    flat = [v - mean for v in line]
    power = sum(map(mul, flat, flat)) / n or 1.0
    if np is not None:
        flat = np.asarray(flat)
        return {lag: float(np.dot(flat[:-lag], flat[lag:])) / (n - lag) / power for lag in lags if 0 < lag < n}
    return {lag: sum(map(mul, flat, flat[lag:])) / (n - lag) / power for lag in lags if 0 < lag < n}


def taste(lag):
    """差不多像的时候，偏向每分钟 90 到 160 拍（流行、混剪最常见），避免报成一半或两倍。"""
    return math.exp(-0.5 * (math.log2(FPS * 60 / lag / 120.0) / 0.9) ** 2)


def paces(line):
    """每分钟 60 到 200 拍里每一种速度有多像：隔一拍、两拍、四拍都像才算，一拍半、三分之二拍在隔四拍那里对不上。回 {每拍几格: 多像}。"""
    lags = range(int(FPS * 60 / 200), int(FPS * 60 / 60) + 1)
    ac = likeness(line, sorted({m * lag + d for lag in lags for m, d in ((1, 0), (2, -1), (2, 0), (2, 1), (4, -2), (4, -1), (4, 0), (4, 1), (4, 2))}))
    near = lambda lag, d: max((ac.get(lag + k, 0.0) for k in range(-d, d + 1)))   # noqa: E731
    return {lag: (ac[lag] + near(2 * lag, 1) + near(4 * lag, 2)) / 3 for lag in lags if 4 * lag + 2 in ac}


def tune(line, period):
    """把每拍几格算细：隔 2、4、8……拍去比，隔得越远，一拍的误差越小。"""
    many, most = 1, None
    while 2 * many * period < .6 * len(line) and many < 128:
        many *= 2
        middle = int(round(many * period))
        ac = likeness(line, range(middle - 3, middle + 4))
        best = max(range(middle - 2, middle + 3), key=lambda lag: ac.get(lag, -1.0))
        if best - 1 not in ac or best + 1 not in ac or most is not None and ac[best] < .35 * most:   # 隔这么远已经是别的段落，不像了
            break
        most = max(most or 0.0, ac[best])
        a, c, e = ac[best - 1], ac[best], ac[best + 1]
        period = (best + (max(-1.0, min(1.0, .5 * (a - e) / (a - 2 * c + e))) if a - 2 * c + e < 0 else 0.0)) / many
    return period


def frange(a, b, step):
    x = a
    while x < b:
        yield x
        x += step


def comb(flux, period, phase):
    """在 phase、phase+period、… 这些格上的起音强度之和（每拍看前后各 1 格里最大的）。"""
    total, t, n = 0.0, phase, len(flux)
    while t < n:
        k = int(round(t))
        total += max(flux[max(0, k - 1):k + 2])
        t += period
    return total


def refine(flux, lag, least, tight=False):
    """在 lag 附近细找踩得最准的周期。tight 是用户给了速度：就在它附近找，不受 200 BPM 那条线限制（否则高 BPM 的歌找不到候选周期，或被压到低速）。"""
    best = None
    for k in range(-60, 61):
        period = lag + k * 0.02
        if period < (1.0 if tight else least * 0.9):
            continue
        score = max(comb(flux, period, ph) for ph in frange(0, period, max(1.0, period / 16)))
        if best is None or score > best[1]:
            best = (period, score)
    return best[0]


def tempo(flux, given=None):
    """速度：(每拍几格, 候选速度列表)。given 是用户给的速度，就在它附近细找。"""
    if given:
        lag = refine(flux, FPS * 60 / given, FPS * 60 / 200, True)
        fine = tune(flux, lag)
        return fine if abs(fine - lag) <= .03 else lag, [given]
    like = paces(flux)
    ranked = sorted(like, key=lambda lag: like[lag] * taste(lag), reverse=True)
    top, lags = like[ranked[0]] * taste(ranked[0]), [ranked[0]]
    for lag in ranked[1:]:   # 别的候选只在和最好的差不多强时才提
        if all(abs(lag - x) > 2 for x in lags) and like[lag] * taste(lag) >= .8 * top:
            lags.append(lag)
        if len(lags) == 3:
            break
    return tune(flux, lags[0]), [FPS * 60 / x for x in lags]


def on_beat(flux, period):
    return max(frange(0, period, 0.25), key=lambda ph: comb(flux, period, ph))


def tread(flux, step):
    """每隔 step 格踩一下，平均踩到多强（挑踩得最准的起点）。"""
    return max(comb(flux, step, ph) for ph in frange(0, step, max(0.5, step / 16))) * step / len(flux)


def by_threes(flux, period):
    """报出来的一拍会不会其实是一拍半：一拍里分三份比分两份踩得准，而缩到三分之二以后，每一拍照样踩在声音上。
    鼓点踩「三三二」的歌（街舞、陷阱、雷鬼常见）会这样，三连音每一下都敲的歌也会这样，两种靠 split 分。"""
    return tread(flux, period / 3) > 1.2 * tread(flux, period / 2) and tread(flux, period * 2 / 3) >= .82 * tread(flux, period)


def accents(flux, loud, unit):
    """一小格一小格地踩（一小格是半拍或三分之一拍），记每格起音多强、有多响。每 20 秒左右重新对一次起点，免得越走越偏。"""
    n, floor, size, rows = len(flux), max(loud) - 45, int(max(2000, 26 * unit)), []
    for a in range(0, max(1, n - size // 2), size):
        b = min(n, a + size)
        if b - a < 14 * unit:
            continue

        def grid(phase):
            return [min(n - 1, int(round(a + phase + k * unit))) for k in range(int((b - 1 - a - phase) / unit) + 1)]
        at = grid(max(frange(0, unit, .5), key=lambda phase: sum(flux[i] + .5 * max(flux[max(0, i - 2):i + 3]) for i in grid(phase))))
        rows.append(([max(flux[max(0, i - 2):i + 3]) for i in at], [max(floor, *loud[max(0, i - 1):i + 7]) for i in at]))
    return rows


def split(flux, loud, unit):
    """一拍里分两份还是分三份：2、3，听不出来回 0。看轻重隔几小格重复一遍：分两份的歌四拍一小节，隔 8、16、32 格像；
    分三份的（三连音、12/8、6/8）隔 6、12 格像，隔 8 格反而对不上。起音和响度各看一遍，用分得更开的那一样。"""
    rows, best, sure = accents(flux, loud, unit), 0, 0.0
    for which in (0, 1):
        parts = []
        for row in rows:
            mean = sum(row[which]) / len(row[which])
            parts.append([v - mean for v in row[which]])
        count = sum(len(p) for p in parts)
        power = sum(v * v for p in parts for v in p) / max(1, count)
        if count < 40 or power < 1e-9:
            continue

        def alike(gap):
            pairs = sum(max(0, len(p) - gap) for p in parts)
            return sum(x * y for p in parts for x, y in zip(p, p[gap:])) / pairs / power if pairs >= 20 else 0.0
        two, three = max(alike(8), alike(16), alike(32)), max(alike(6), alike(12))
        lean = (alike(3) + alike(9) - alike(2) - alike(4)) / 2
        if three >= .2 and three - two >= .25 and lean > .1:
            got, much = 3, three - two
        elif two >= .3 and (two - three >= .12 or lean < -.4):
            got, much = 2, max(two - three, -lean / 2)
        else:
            continue
        if much > sure:
            best, sure = got, much
    return best


def downbeat(flux, loud, period, phase, beats, kick=None):
    """四拍一小节时第几拍是小节头：四个起点里，拍上响度加起音强度最大的那个。kick 是底鼓那条，小节头多半有底鼓，第二、四拍多半是军鼓。"""
    scores, lines = [], [flux] + ([kick] if kick else [])
    for m in range(4):
        idx = [int(round(phase + k * period)) for k in range(m, beats, 4)]
        idx = [i for i in idx if i < len(flux)]
        if not idx:
            scores.append(-1e9)
            continue
        scores.append(sum(max(line[max(0, i - 1):i + 3], default=0.0) for line in lines for i in idx) / len(idx) + sum(max(loud[i:i + 4]) for i in idx) / len(idx) / 20)
    return max(range(4), key=lambda m: scores[m])


def steadiness(flux, period, phase, strict=False):
    """这段音乐的拍子有多清楚：(拍上比拍间强几倍, 隔一拍的相似度, 起音峰值是平均的几倍)。
    纯音、噪声、一直铺着的和弦、说话，三个数里至少有一个很低；真有鼓点的音乐三个都高。"""
    n = len(flux)
    mean = sum(flux) / n
    on = comb(flux, period, phase)
    quarter, half, last = (comb(flux, period, (phase + period * f) % period) for f in (0.25, 0.5, 0.75))
    var = sum((v - mean) ** 2 for v in flux) / n

    def alike(gap):
        got, lag = 0.0, int(round(gap))
        for lg in (lag - 1, lag, lag + 1):
            if var > 0 and 0 < lg < n // 2:
                got = max(got, sum((flux[i] - mean) * (flux[i + lg] - mean) for i in range(n - lg)) / (n - lg) / var)
        return got
    r = alike(period)
    # 半拍上也一下一下地敲（八分的镲、军鼓，流行和街舞都有）不算拍子不清楚，这时只跟四分之一、四分之三拍那两处空着的比。
    # 说话碰巧也会半拍很强，所以隔一拍或一拍半得真的相像才这么算。strict 是三处都比，半拍上一样响就算不清楚
    eighths = not strict and half >= 0.5 * on and max(r, alike(period * 1.5)) >= 0.2
    off = (quarter + last) / 2 if eighths else (quarter + half + last) / 3
    return on / (off + 1e-9), r, max(flux) / (mean + 1e-9)


def verdict(contrast, r, spike, least=15):
    """('高' | '中' | '低', 理由)。低 = 量不出节拍。"""
    if spike < least:
        return '低', '音量一直很平，没有一下一下的鼓点或敲击'
    if contrast < 3.3:
        return '低', '拍上和拍间一样强，没有哪个时刻是重的'
    if r < 0.2 and contrast < 5:
        return '低', '每一拍之间不相像，不成规律'
    if contrast >= 8 and r >= 0.3:
        return '高', ''
    return '中', ''


def heft(flux, period, phase):
    """从 phase 起每隔 period 格踩一下，平均踩到多强。"""
    return comb(flux, period, phase % period) * period / len(flux)


def pair_up(flux, period):
    """隔一下空一下的，其实两下才是一拍：回 (每拍几格, 另一个可能的每拍几格或 None)。
    并成很慢的一拍以后，三等分的地方也有声音，就和一小节三拍的快圆舞曲听起来一样，两个都写。"""
    phase = on_beat(flux, period)
    light, heavy = sorted(heft(flux, 2 * period, phase + k * period) for k in (0, 1))
    if light >= .12 * heavy or 2 * period > FPS * 60 / 50:
        return period, None
    period *= 2
    phase = on_beat(flux, period)
    thirds = min(heft(flux, period, phase + period * k / 3) for k in (1, 2))
    return period, period / 3 if thirds >= .25 * heft(flux, period, phase) and period / 3 >= FPS * 60 / 210 else None


def halved(flux, period, phase):
    """报出来的慢歌（每分钟不到 100 拍），两拍正中间照样重重一下，三等分的地方却没有：其实半拍才是一拍。"""
    on, half, *thirds = (heft(flux, period, phase + period * f) for f in (0, .5, 1 / 3, 2 / 3))
    return period > FPS * 60 / 100 and half >= .7 * on and max(thirds) < .5 * on


def edge(flux, period, phase):
    """拍子算在声音起来的那一刻：把每一拍前后几格叠在一起，取最重的那一坨的正中间，算在那一格的开头。"""
    at = [phase + k * period for k in range(int((len(flux) - 6 - phase) / period) + 1)]
    at = [(t, int(round(t))) for t in at if t >= 3]
    near = [sum(flux[i + d] for _, i in at) for d in range(-3, 5)]
    near = [max(0.0, v - .3 * max(near)) for v in near]
    if not sum(near):
        return phase
    return phase + sum(i - t for t, i in at) / len(at) + sum(d * v for d, v in zip(range(-3, 5), near)) / sum(near) - .5


def slips(flux, period, phase):
    """速度没变、中间有没有错开过（剪过的歌）：每 16 拍一段，记整拍、四分之一拍、半拍、四分之三拍四处各有多重。
    前几段照一处、后几段照另一处，比整首照同一处重出一成半以上，就回大约在第几格错开的；整首拍子没断过的歌怎么分都重不了多少，回 None。"""
    rows, n = [], len(flux)
    for a in range(int((n - phase) / period / 16 + .5)):
        rows.append([sum(max(flux[max(0, i - 1):i + 2], default=0.0) for i in (int(round(phase + (16 * a + k + f) * period)) for k in range(16)) if i < n) for f in (0, .25, .5, .75)])
    if len(rows) < 2:
        return None
    head = list(accumulate(rows, lambda x, y: [u + v for u, v in zip(x, y)]))
    best, k = max((max(h) + max(t - u for t, u in zip(head[-1], h)), k) for k, h in enumerate(head[:-1]))
    if not best >= 1.15 * max(head[-1]) > 0:
        return None
    first, second = (max(range(4), key=lambda f: row[f]) for row in (head[k], [t - u for t, u in zip(head[-1], head[k])]))
    return seam(flux, (period, phase + first * period / 4), (period, phase + second * period / 4))


def seam(flux, first, second):
    """前面照 first、后面照 second 踩（都是每拍几格、其中一拍在第几格），从第几格起换过去踩得最准。"""
    n, runs = len(flux), []
    for period, at in (first, second):
        got = [0.0] * (n // 25 + 2)   # 每四分之一秒记一次，踩到的按一拍多长折算，快慢不同的才好比
        for t in frange(at % period, n, period):
            k = int(round(t))
            got[int(t) // 25 + 1] += max(flux[max(0, k - 1):k + 2], default=0.0) * period
        runs.append(list(accumulate(got)))
    one, two = runs
    return min(n, 25 * max(range(1, len(one)), key=lambda k: one[k] + two[-1] - two[k]))


# ---- 中途换速度、渐快、忽快忽慢 ----

SPAN, STRIDE = 2000, 1000   # 20 秒一块，隔 10 秒一块：短了听不准快慢，长了分不清在哪儿变的
CLEAR = .2                  # 一块里隔一拍、两拍、四拍要这么像，它自己的快慢才作数
MANY = 180                  # 听了超过这么多块（半小时）的歌不细找在哪儿换的：一处一处试，歌长一倍要算八倍久，一个多小时的长串烧会算到超时
MUCH = 1.4                  # 照自己的快慢踩，比照整首那把尺子踩重出这么多倍，才算对不上


def pieces(flux):
    """每 20 秒一块各自找一遍拍子：[(从第几格起, 每拍几格, 其中一拍在第几格)]。鼓点不清楚的那几块不算。"""
    found = []
    for a in range(0, max(1, len(flux) - SPAN // 2), STRIDE):
        part = flux[a:a + SPAN]
        like = paces(part) if max(part) > 0 else {}
        lag = max(like, key=lambda x: like[x] * taste(x), default=0)
        if lag and like[lag] >= CLEAR:
            period = tune(part, lag)
            found.append((a, period, a + on_beat(part, period)))
    return found


def octave(own, period):
    """一拍数成两拍、两拍数成一拍的，折到和 period 最近的那一种。"""
    return own * 2 ** round(math.log2(period / own))


def stray(flux, period, phase, piece):
    """这一块是不是另一个速度：快慢和整首那把尺子差出千分之三，有三成以上的拍子落在它的拍和半拍以外，照自己的踩又重得多。"""
    a, own, at = piece
    part, half = flux[a:a + SPAN], period / 2
    if abs(octave(own, period) / period - 1) < .003:
        return False
    gaps = [abs((t - phase + half / 2) % half - half / 2) for t in frange(at, a + len(part), own)]
    return sum(g > 6 for g in gaps) >= .3 * len(gaps) and heft(part, own, at - a) >= MUCH * max(heft(part, period, phase - a), heft(part, period, phase - a + half))


def alike(own, period):
    """两块是不是一样快：差不到千分之二（一块自己量出来的，九成九差不到千分之半）；一拍数成两拍的也算。"""
    return abs(octave(own, period) / period - 1) <= .002


def usual(some):
    """好几块里最常见的那个快慢。"""
    return max(some, key=lambda m: (sum(alike(p, m) for p in some), sum(abs(p / m - 1) <= .002 for p in some)))


def turned(flux, period, phase, given=False):
    """中途换过速度、快慢一直在变的歌，一把尺子（period、phase）量不了整首：
    回 dict(at 大约从第几格起换的，一直在变的写 None, before 前面每拍几格, after 后面每拍几格；一直在变的，这两个是最慢和最快,
    long 太长了，没有细找)。一个速度到底的回 None。
    各块其实一样快，只是都和这把尺子对不上的（给的速度报偏了），不算变过：at 是 None，before 和 after 是同一个数。
    只有一块对不上不算（那一段换了鼓的打法也会这样），要连着两块。given 是照给的速度排的：只偏一点的，中间那几块碰巧对得上，头和尾各偏一边，不连着也算。"""
    rows = pieces(flux)
    off = [stray(flux, period, phase, row) for row in rows]
    if sum(off) < 2:
        return None
    own, best, long = [p for _, p, _ in rows], None, len(rows) > MANY
    common = usual(own)
    steady = not alike(common, period) and sum(alike(p, common) for p in own) >= .75 * len(own)   # 各块一样快，只是都不是这把尺子的速度
    if not any(a and b for a, b in zip(off, off[1:])) and not (given and steady):
        return None
    for k in range(1, 0 if long else len(rows)):
        for gap in (0, 1, 2):   # 换的那一下正好在块里的，头尾两个速度混着，不算
            one, two = own[:k], own[k + gap:]
            if not two:
                continue
            before, after = usual(one), usual(two)
            same = [sum(alike(p, m) for p in some) for some, m in ((one, before), (two, after))]
            if abs(octave(before, after) / after - 1) >= .01 and same[0] >= .75 * len(one) and same[1] >= .75 * len(two) and (best is None or sum(same) > best[0]):
                best = sum(same), k, k + gap, before, after
    if not best:
        if steady:
            return dict(at=None, before=common, after=common, long=long)
        some = sorted(octave(p, common) for p in own)
        return dict(at=None, before=some[-1 - len(some) // 8], after=some[len(some) // 8], long=long)
    _, k, j, before, after = best
    left = [r for r in rows[:k] if alike(r[1], before)][-1]   # 离换的那一下最近的两块，拿它们的拍子往中间接
    right = [r for r in rows[j:] if alike(r[1], after)][0]
    return dict(at=seam(flux, (before, left[2]), (after, right[2])), before=before, after=after, long=long)


def told(turn, start=0.0):
    """turned 听出来的，说成一句话。start 是这一段从歌的第几秒起。"""
    before, after = (FPS * 60 / p for p in (turn['before'], turn['after']))
    before, after = (f'{round(v) if abs(before - after) >= 1.5 else round(v, 1):g}' for v in (before, after))   # 差得少的多写一位，免得两个数看着一样
    return (f'前后快慢不一样，约每分钟 {before} 到 {after} 拍，这一段太长，没有细找在哪儿换的' if turn['long'] else
            f'音乐自己的快慢一直在变，约每分钟 {before} 到 {after} 拍' if turn['at'] is None else
            f'大约第 {start + turn["at"] / FPS:.0f} 秒前后换了速度，前面约每分钟 {before} 拍，后面约每分钟 {after} 拍')


def solid(flux, period, phase):
    """鼓敲得密，拍上不比拍间重出好几倍，可整首一直是同一个样子：拍上那一下够重，四分之一、四分之三拍处比它轻一大截，隔一两拍、一两小节很像。"""
    on, a, b = (heft(flux, period, phase + period * f) for f in (0, .25, .75))
    return on >= .5 and max(a, b) <= .6 * on and max(likeness(flux, [int(round(period * k)) for k in (1, 2, 4, 8)]).values(), default=0.0) >= .25


def clear(high, period, phase):
    """只听高频，拍子是不是也清楚、也落在 phase 这一处（两条起音强度最重的那一格会差一两格，先对准）。"""
    at = max(frange(phase - 2, phase + 2.25, .25), key=lambda x: comb(high, period, x % period))
    contrast, r, _ = steadiness(high, period, at % period)
    return contrast >= 2.8 and r >= .2


def pace(flux, loud, given=None, high=None, kick=None):
    """速度、拍点和可信度：dict(period 每拍几格, phase 第一拍在第几格, tempos 候选速度, other 分不清时另一个可能的速度, twin 两拍正中间那一下差不多一样重,
    apart 底鼓和更响的敲击错开半拍、分不清哪个是拍子, broken 大约在第几格拍子错开了, turn 中途换过速度或者一直在变（turned 回的）, contrast, grade, why)。
    flux 是起音强度。hits 合出来的那条要连着 high（只听高频的那条）和 kick 一起给，只有一条就只看这一条。
    tempo 报的一拍有两种会差一半：「三三二」鼓点的歌把一拍半认成一拍，三连音的歌把三分之二拍认成一拍。
    听得出一拍分几份才改；分不清的，另一个速度也写出来，不说可信度高。"""
    period, tempos = tempo(flux, given)
    least, other = FPS * 60 / 200, None
    if not given:
        moved, other = pair_up(flux, period)
        if moved == period and period * 2 / 3 >= least and by_threes(flux, period):
            parts = split(flux, loud, period / 3)
            moved, other = (period * 2 / 3, None) if parts == 2 else (period, None if parts == 3 else period * 2 / 3)
        elif moved == period:
            phase = on_beat(flux, period)
            slow = halved(flux, period, phase)
            if slow or verdict(*steadiness(flux, period, phase, True))[0] == '低' and verdict(*steadiness(flux, period, phase))[0] != '低':   # 半拍上也一样响，才算得出拍子的
                parts, fast = split(flux, loud, period / 2), period / 2
                if parts == 3:   # 一拍分三份的慢歌，和一小节三拍的快圆舞曲听起来一样：快的那个还在 210 以内就也写上
                    moved, other = period * 1.5, fast if FPS * 60 / fast <= 210 else None
                elif slow:
                    moved = fast
                elif not parts:
                    other = period * 1.5
        if moved != period:
            period = tune(flux, moved)
        now, other = FPS * 60 / period, other and FPS * 60 / other
        tempos = [now] + ([other] if other else []) + [x for x in tempos if abs(x - now) > 3 and not (other and abs(x - other) <= 3)]
    phase = on_beat(flux, period)
    twin = heft(flux, period, phase + period / 2) >= .7 * heft(flux, period, phase)
    here, there = (heft(kick or [0.0], period, at) for at in (phase, phase + period / 2))
    if twin and high and (there > here if max(here, there) >= max(.28, 2.5 * min(here, there)) else heft(high, period, phase + period / 2) > heft(high, period, phase)):
        # 两处差不多重：底鼓只在其中一处就跟底鼓；两处都有底鼓（切分多的歌）就听镲，镲在正拍上敲得重
        phase = max(frange(phase + period * .375, phase + period * .625, .25), key=lambda at: comb(flux, period, at % period)) % period
    contrast, r, spike = steadiness(flux, period, phase)
    if high:   # 镲敲得密，高频那条的平均就高，峰值显不出来，线放低一点；一直铺着的声音只有它的一半
        spike = max(high) * len(high) / (sum(high) + 1e-9)
    grade, why = verdict(contrast, r, spike, 12 if high else 15)
    if high and spike >= 12 and grade == '低' and solid(flux, period, phase) and (contrast >= 2.3 or clear(high, period, phase)):
        grade, why = '中', ''
    turn = turned(flux, period, phase, bool(given)) if high else None
    if turn and turn['before'] == turn['after']:
        heard, ruler = (f'{round(FPS * 60 / p, 1):g}' for p in (octave(turn['before'], period), FPS * 60 / given if given else period))
        grade, why, other, turn = '低', f'鼓点听着约每分钟 {heard} 拍，和{"给的" if given else "整首量出来的"} {ruler} 拍对不上', None, None
    elif turn:
        grade, why, other = '低', told(turn), None
    broken = slips(flux, period, phase) if high and grade != '低' else None
    if broken:
        grade, why = '低', '中间有一处拍子错开了，前后两截对不上同一把尺子（剪过的歌会这样）'
    apart = not turn and not twin and there >= max(.28, 1.75 * here)
    if grade == '高' and (other or twin or apart):
        grade = '中'
    phase = edge(flux, period, phase)
    return dict(period=period, phase=phase if phase >= -.5 else phase + period, tempos=tempos, other=other, twin=twin, apart=apart and grade != '低', broken=broken, turn=turn, contrast=contrast, grade=grade, why=why)


# ---- 用户自己定的拍子 ----

def tapped(times):
    """用户跟着歌点的几下（秒）：(一拍几秒, 其中一拍在第几秒, 点得最偏的一下差几拍)。
    不到 0.12 秒的连着两下算一下；中间漏点一两下照样排得上。点得不够四下回 None。"""
    kept = []
    for t in sorted(times):
        if not kept or t - kept[-1] >= .12:
            kept.append(t)
    if len(kept) < 4:
        return None
    beat = sorted(b - a for a, b in zip(kept, kept[1:]))[(len(kept) - 1) // 2]
    for _ in range(3):   # 先拿中间那个间隔数一遍是第几拍，再拿算出来的一拍重数
        counts = [0]
        for a, b in zip(kept, kept[1:]):
            counts.append(counts[-1] + max(1, round((b - a) / beat)))
        k, t = sum(counts) / len(counts), sum(kept) / len(kept)
        beat = sum((c - k) * (x - t) for c, x in zip(counts, kept)) / sum((c - k) ** 2 for c in counts)
    start = t - k * beat
    return beat, start, max(abs(x - start - c * beat) for c, x in zip(counts, kept)) / beat


def follow(flux, period, middle):
    """用户定的拍子往声音上贴：手点的总有前后几十毫秒的出入，说的速度也只准到个位。middle 是他说的其中一拍在第几格。
    先只在那一处前后 8 拍里找踩得最准的，挪动不超过 60 毫秒（那里正好没有鼓就看到前后 16、32 拍）；贴上了再一倍一倍往两头接，把一拍的长短算细。
    回 (每拍几格, 其中一拍在第几格, 贴上了没有)。听不出鼓点，或者他要的本来就不在鼓点上，就原样照他说的。"""
    n, base, said = len(flux), sum(flux) / max(1, len(flux)), (period, middle, False)

    def best(span, reach, stretch):
        """前后 span 拍里踩得最准的：起点前后挪 reach 格以内，每拍长短差 stretch 格以内。都踩不准回 None。"""
        fine, tries = max(1, math.ceil(stretch * span / 1.5)), []
        for d in (stretch * k / fine for k in range(-fine, fine + 1)):
            for o in (reach * k / 6 for k in range(-6, 7)):
                at = [int(round(middle + o + k * (period + d))) for k in range(-span, span + 1)]
                got = [max(flux[max(0, i - 1):i + 2]) for i in at if 0 <= i < n]
                tries.append((sum(got) / max(1, len(got)), -abs(o) - span * abs(d), period + d, middle + o))
        top = max(tries)
        return top[2:] if top[0] >= 3 * base + .05 else None
    span, got, reach = 8, None, min(6.0, period / 6)
    while not got and span <= 32:
        got = best(span, reach, reach / 8)
        span *= 2
    if not got:
        return said
    while got:
        period, middle = got
        if span / 2 * period >= max(middle, n - middle):
            break
        got = best(span, 2.0, 2.0 / span * 2)
        span *= 2
    if heft(flux, period, middle) < max(.25, 2 * sum(map(max, flux, flux[1:], flux[2:])) / n):   # 在几十拍里挑来挑去，噪声里也挑得出碰巧重一点的：整首看，拍上没有比随便哪一处重一倍，就不算贴上
        return said
    start = middle % period
    return period, middle + max(-2.0, min(2.0, edge(flux, period, start) - start)), True
