"""look beats、look pick：卡点混剪要的两样，只用 ffmpeg 和 Python 标准库（装了 numpy 会快一些，没装照样能用）。

模型为找鼓点常先查本机有没有 librosa（用户电脑多半没装），再自己写脚本；
挑「运动足、没黑场、没静帧、不跨镜头切口的 2 秒」也常自己写脚本反复改，很费时间。

- beats：音乐解成 8 kHz 单声道，每 10 毫秒算一次响度起伏（起音强度），自相关定速度，梳状求和定第一拍和小节头，每 8 小节一段算平均响度；
  拍点表存成 .tsv。--length 给出最响的一整段（从小节头起、整小节）。
- pick：画面缩成 64×36 的灰度、每秒 10 格，逐格算亮度和相邻格差；差特别大的是镜头切口，太暗的是黑场，几乎不动的连成段是静帧；
  在给的范围里找长度够、不跨切口、没黑场没静帧、动得最多的几段。--list 一张单子一次挑完，交回能直接 cut add --rows 的画面单子。
"""
import argparse
import contextvars
import math
import re
import time
import uuid
from array import array
from pathlib import Path

from . import jobs, media

try:   # 可选：有就用它算得快，没有用纯 Python
    import numpy as np
except ImportError:   # pragma: no cover - 没装 numpy 的电脑
    np = None

RATE = 8000          # 解码采样率
HOP = 80             # 10 毫秒一格
FPS = 10             # pick 每秒取几格
PW, PH = 64, 36      # pick 的小图尺寸
BLACK = 24           # 平均亮度低于它、而且亮暗几乎没有起伏（SPREAD 以内）才算黑场（0 到 255）；暗场里有人有灯的不算
SPREAD = 6           # 一格里亮度的标准差低于它算「一片」
PITCH = 6            # 平均亮度低于它不管起伏都算黑
STILL = 0.6          # 相邻格平均差低于它算没动
STILL_RUN = 0.5      # 连着这么多秒没动才算静帧
BEATS_SLOW = 900     # 音乐超过这么多秒转后台
PICK_SLOW = 120      # 要扫的画面加起来超过这么多秒转后台（实测约半倍速，前台 100 秒只够一两分钟的画面，前台会撞上时限）
PICK_MAX = 1200      # 加起来超过这么多秒，后台五分钟也扫不完，先拒（再多转后台也只会白等；
                    # 闲的时候显卡解码约八倍速，几件活一起跑时会慢很多）
RESERVE = 45         # 后台挑段给拼总览图、写结果留的秒数（前台留 25）：挑完了但拼图拖过时限，结果被当成失败丢掉


class Parser(argparse.ArgumentParser):
    def __init__(self, *a, usage_text='', **k):
        super().__init__(*a, add_help=False, **k)
        self.usage_text = usage_text

    def error(self, message):
        raise media.LookError(f'参数写法不对（{message}）。写法：{self.usage_text}')


BEATS_USAGE = 'look beats 音乐 [--from 秒] [--to 秒] [--bpm 速度] [--length 秒] [--near 秒,秒…] [--tsv 拍点.tsv]'
PICK_USAGE = ('look pick 视频 --dur 秒 [--clean] [--from 秒] [--to 秒] [--near 秒] [--n 3] [--tsv 存成.tsv]；'
              '一次挑很多段：look pick --list 单子.tsv [--tsv 画面单子.tsv]（单子每行：素材、从第几秒、到第几秒、用几秒，可加 靠近第几秒、为什么）')


def secs(t):
    return f'{round(float(t), 3) + 0.0:.3f}'.rstrip('0').rstrip('.')


def number(text, what, low, high):
    try:
        v = float(text)
    except (TypeError, ValueError):
        raise media.LookError(f'{what} 写一个数，你写的是 {text!r}。') from None
    if not (math.isfinite(v) and low <= v <= high):
        raise media.LookError(f'{what} 要在 {secs(low)} 到 {secs(high)} 之间，你写的是 {text!r}。')
    return v


def paths():
    from . import main   # main 也 import 这里，放到用时再取，免得互相引用
    return main


def out_table(work, ctx, given, default_name):
    """表存到哪：--tsv 给了就照它（项目里、.tsv 结尾、不进 .creator 内部），没给放草稿区自己的一格。"""
    main = paths()
    if given:
        if not given.lower().endswith('.tsv'):
            raise media.LookError('--tsv 写一个 .tsv 文件名，比如 .creator/scratch/拍点.tsv。')
        table = main.inside(work, given)
    else:
        folder = main.own_folder(work, str(main.own_folder(work, ctx['scratch']) / ('look_' + uuid.uuid4().hex[:12])))
        table = folder / default_name
    table.parent.mkdir(parents=True, exist_ok=True)
    return table


def deadline_token(background, deadline):
    return media.DEADLINE.set(deadline if deadline is not None else time.monotonic() + (jobs.MAX_SECONDS if background else 100))


def too_slow(cmd, args, ctx):
    """估计要一分多钟的转后台：交回一句原因，快的交回 None。"""
    try:
        work = Path(ctx['work']).resolve()
        if cmd == 'beats':
            a = beats_args(args)
            info = media.probe(str(paths().source_of(work, a.src, '音乐')))
            span = min(a.to or 1e9, info.get('duration') or 0) - (a.start or 0)
            return f'音乐有 {secs(round(span))} 秒' if span > BEATS_SLOW else None
        a = pick_args(args)
        total = sum(max(0.0, hi - lo) for _, lo, hi, _, _, _ in pick_jobs(work, a))
        return f'要看的画面加起来 {secs(round(total))} 秒' if PICK_SLOW < total <= PICK_MAX else None   # 太多的前台马上拒，不转后台白等
    except media.LookError:
        return None   # 写错的参数交给命令本身去说


# ---------------- beats ----------------

def beats_args(args):
    p = Parser(prog='look beats', usage_text=BEATS_USAGE)
    p.add_argument('src')
    p.add_argument('--from', dest='start', default=None)
    p.add_argument('--to', default=None)
    p.add_argument('--bpm', default=None)
    p.add_argument('--length', default=None)
    p.add_argument('--near', default=None)
    p.add_argument('--tsv', default='')
    a = p.parse_args(args)
    near = [] if a.near is None else [x for x in re.split(r'[,，、\s]+', a.near) if x]
    if a.near is not None and not near:
        raise media.LookError('--near 写这首歌里的秒数，几个用逗号隔开（比如 --near 131.05,163.08）。')
    a.near = [number(x, '--near', 0, 360000) for x in near[:20]]
    a.start = number(a.start, '--from', 0, 360000) if a.start is not None else 0.0
    a.to = number(a.to, '--to', 0, 360000) if a.to is not None else None
    a.bpm = number(a.bpm, '--bpm', 40, 240) if a.bpm is not None else None
    a.length = number(a.length, '--length', 4, 3600) if a.length is not None else None
    if a.to is not None and a.to <= a.start + 4:
        raise media.LookError('--to 要比 --from 至少多 4 秒。')
    return a


def pcm(path, start, length):
    """音乐解成 8 kHz 单声道 16 位整数（array 'h'）。"""
    cmd = [media.find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error']
    from .audio import hear_from
    seek, cut = hear_from(path, round(start, 3))   # 早跳 1 秒再截准
    cmd += [*seek, '-i', str(path), '-af', cut]
    if length:
        cmd += ['-t', f'{length:.3f}']
    cmd += ['-vn', '-ac', '1', '-ar', str(RATE), '-f', 's16le', '-']
    code, out, err = media.run(cmd, timeout=600, binary=True)
    if code != 0:
        raise media.LookError(f'解不开这段声音：{err.decode("utf-8", "replace").strip()[-200:]}')
    samples = array('h')
    samples.frombytes(out[:len(out) // 2 * 2])
    return samples


def envelopes(samples):
    """每 10 毫秒一格：(响度 dB, 起音强度)。起音强度看高频（相邻采样差）能量的对数涨了多少，鼓点最明显。"""
    n = len(samples) // HOP
    if np is not None:
        x = np.frombuffer(samples.tobytes(), dtype=np.int16).astype(np.float64)[:n * HOP].reshape(n, HOP)
        full = (x * x).mean(axis=1)
        d = np.diff(x, axis=1)
        high = (d * d).mean(axis=1)
        loud = 10 * np.log10(full / 32768.0 ** 2 + 1e-10)
        lh = np.log(high + 1.0)
        flux = np.maximum(0.0, np.diff(lh, prepend=lh[:1]))
        return loud.tolist(), flux.tolist()
    loud, flux, prev = [], [], None
    for k in range(n):
        seg = samples[k * HOP:(k + 1) * HOP]
        full = sum(v * v for v in seg) / HOP
        high = sum((seg[i] - seg[i - 1]) ** 2 for i in range(1, HOP)) / (HOP - 1)
        loud.append(10 * math.log10(full / 32768.0 ** 2 + 1e-10))
        lh = math.log(high + 1.0)
        flux.append(0.0 if prev is None else max(0.0, lh - prev))
        prev = lh
    return loud, flux


def comb(flux, period, phase):
    """在 phase、phase+period、… 这些格上的起音强度之和（每拍看前后各 1 格里最大的）。"""
    total, t, n = 0.0, phase, len(flux)
    while t < n:
        k = int(round(t))
        total += max(flux[max(0, k - 1):k + 2])
        t += period
    return total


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


def on_beat(flux, period):
    return max(frange(0, period, 0.25), key=lambda ph: comb(flux, period, ph))


def pace(flux, loud, given=None):
    """速度、拍点和可信度：dict(period 每拍几格, phase 第一拍在第几格, tempos 候选速度, other 分不清时另一个可能的速度, contrast, grade, why)。
    tempo 报的一拍有两种会差一半：「三三二」鼓点的歌把一拍半认成一拍，三连音的歌把三分之二拍认成一拍。
    听得出一拍分几份才改；分不清的，另一个速度也写出来，不说可信度高。"""
    period, tempos = tempo(flux, given)
    least, other, moved = int(RATE / HOP * 60 / 200), None, period
    if not given:
        if period * 2 / 3 >= least and by_threes(flux, period):
            parts = split(flux, loud, period / 3)
            moved, other = (period * 2 / 3, None) if parts == 2 else (period, None if parts == 3 else period * 2 / 3)
        else:
            phase = on_beat(flux, period)
            if verdict(*steadiness(flux, period, phase, True))[0] == '低' and verdict(*steadiness(flux, period, phase))[0] != '低':   # 半拍上也一样响，才算得出拍子的
                parts, fast = split(flux, loud, period / 2), period / 2
                if parts == 3:   # 一拍分三份的慢歌，和一小节三拍的快圆舞曲听起来一样：快的那个还在 210 以内就也写上
                    moved, other = period * 1.5, fast if RATE / HOP * 60 / fast <= 210 else None
                elif not parts:
                    other = period * 1.5
        if moved != period:
            period = refine(flux, moved, least)
        now, other = RATE / HOP * 60 / period, other and RATE / HOP * 60 / other
        tempos = [now] + ([other] if other else []) + [x for x in tempos if abs(x - now) > 3 and not (other and abs(x - other) <= 3)]
    phase = on_beat(flux, period)
    contrast, r, spike = steadiness(flux, period, phase)
    grade, why = verdict(contrast, r, spike)
    return dict(period=period, phase=phase, tempos=tempos, other=other, contrast=contrast, grade='中' if other and grade == '高' else grade, why=why)


def tempo(flux, given=None):
    """速度：(每拍几格, 候选速度列表)。自相关挑整数格，再在附近细找；偏向 120 左右的那一倍，避免报成一半或两倍。"""
    n = len(flux)
    mean = sum(flux) / n
    o = [v - mean for v in flux]
    lo, hi = int(RATE / HOP * 60 / 200), int(RATE / HOP * 60 / 60) + 1   # 200 到 60 BPM
    if given:
        lag0 = RATE / HOP * 60 / given
        lags = [lag0]
    else:
        if np is not None:
            arr = np.asarray(o)
            ac = {lag: float(np.dot(arr[:-lag], arr[lag:])) / (n - lag) for lag in range(lo, min(hi, n // 2))}
        else:
            ac = {lag: sum(o[i] * o[i + lag] for i in range(n - lag)) / (n - lag) for lag in range(lo, min(hi, n // 2))}
        if not ac:
            raise media.LookError('音乐太短，至少要 4 秒才定得出速度。')

        def weight(lag):   # 偏好 90 到 160 BPM（流行、鬼畜、混剪最常见）
            bpm = RATE / HOP * 60 / lag
            return math.exp(-0.5 * (math.log2(bpm / 120.0) / 0.9) ** 2)
        ranked = sorted(ac, key=lambda lag: ac[lag] * weight(lag), reverse=True)
        top = ac[ranked[0]] * weight(ranked[0])
        lags = [ranked[0]]
        for lag in ranked[1:]:   # 别的候选只在和最好的差不多强时才提
            if all(abs(lag - x) > 2 for x in lags) and ac[lag] * weight(lag) >= 0.8 * top:
                lags.append(lag)
            if len(lags) == 3:
                break

    return refine(flux, lags[0], lo, bool(given)), [RATE / HOP * 60 / x for x in lags]


def frange(a, b, step):
    x = a
    while x < b:
        yield x
        x += step


def downbeat(flux, loud, period, phase, beats):
    """四拍一小节时第几拍是小节头：四个起点里，拍上响度加起音强度最大的那个。"""
    scores = []
    for m in range(4):
        idx = [int(round(phase + k * period)) for k in range(m, beats, 4)]
        idx = [i for i in idx if i < len(flux)]
        if not idx:
            scores.append(-1e9)
            continue
        scores.append(sum(flux[i] for i in idx) / len(idx) + sum(loud[i] for i in idx) / len(idx) / 20)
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


def verdict(contrast, r, spike):
    """('高' | '中' | '低', 理由)。低 = 量不出节拍。"""
    if spike < 15:
        return '低', '音量一直很平，没有一下一下的鼓点或敲击'
    if contrast < 3.3:
        return '低', '拍上和拍间一样强，没有哪个时刻是重的'
    if r < 0.2 and contrast < 5:
        return '低', '每一拍之间不相像，不成规律'
    if contrast >= 8 and r >= 0.3:
        return '高', ''
    return '中', ''


def beats(args, ctx, background=False, deadline=None):
    """look beats 音乐 [--from 秒] [--to 秒] [--bpm 速度] [--length 秒] [--tsv 拍点.tsv]"""
    a = beats_args(args)
    main = paths()
    work = Path(ctx['work']).resolve()
    src = main.source_of(work, a.src, '音乐')
    if not src.is_file():
        raise media.LookError(f'项目里没有 {a.src}。')
    token = deadline_token(background, deadline)
    try:
        info = media.probe(str(src))
        if not info.get('audio'):
            raise media.LookError(f'{a.src} 里没有声音。')
        whole = float(info.get('duration') or 0)
        end = min(a.to, whole) if a.to else whole
        if end - a.start < 4:
            raise media.LookError(f'{a.src} 从第 {secs(a.start)} 秒起不到 4 秒（整段 {secs(whole)} 秒），定不出速度。')
        samples = pcm(src, a.start, end - a.start if a.to else 0)
    finally:
        media.DEADLINE.reset(token)
    loud, flux = envelopes(samples)
    if len(flux) < 400 or max(flux) <= 0:
        raise media.LookError(f'{a.src} 这一段几乎没有起伏（静音或一直一个音），找不到拍子。')
    found = pace(flux, loud, a.bpm)
    period, phase, candidates, contrast, grade, why = (found[k] for k in ('period', 'phase', 'tempos', 'contrast', 'grade', 'why'))
    count = int((len(flux) - phase) / period) + 1
    if grade == '低' and not a.bpm:
        raise media.LookError(f'{a.src} 这一段量不出节拍：{why}（拍上比拍间强 {round(contrast, 1)} 倍，真有鼓点的一般 3.3 倍以上）。'
                              '纯音、人声、一直铺着的配乐都会这样，这时报出的速度不可信，没有写拍点表；换一段有鼓点的，或已知速度时加 --bpm 速度，按你给的速度排拍点。')
    head = downbeat(flux, loud, period, phase, count)
    hop_s = HOP / RATE
    bpm = RATE / HOP * 60 / period
    times = [a.start + (phase + k * period + 0.5) * hop_s for k in range(count)]   # 起音落在那 10 毫秒的一格里，取格子中间
    rows = ['第几拍\t秒\t小节头\t强度']
    peak = max(flux) or 1
    for k, t in enumerate(times):
        i = min(len(flux) - 1, int(round(phase + k * period)))
        rows.append(f'{k + 1}\t{secs(round(t, 3))}\t{"是" if k % 4 == head else ""}\t{round(max(flux[max(0, i - 1):i + 2]) / peak, 2)}')
    table = out_table(work, ctx, a.tsv, '拍点.tsv')
    table.write_text('\n'.join(rows) + '\n', encoding='utf-8')
    bar = 4 * period * hop_s
    heads = [t for k, t in enumerate(times) if k % 4 == head]
    # 每 8 小节一段：平均响度和起音密度
    blocks = []
    for j in range(0, len(heads), 8):
        s = heads[j]
        e = heads[j + 8] if j + 8 < len(heads) else end
        lo_i, hi_i = int((s - a.start) / hop_s), int((e - a.start) / hop_s)
        seg = loud[lo_i:hi_i] or [-90.0]
        energy = 10 * math.log10(sum(10 ** (v / 10) for v in seg) / len(seg) + 1e-12)
        blocks.append((s, e, energy, sum(flux[lo_i:hi_i]) / max(1, hi_i - lo_i)))
    loudest = sorted(blocks, key=lambda b: b[2], reverse=True)[:3]
    others = [c for c in candidates[1:] if abs(c - bpm) > 3]
    if grade == '低':
        sure = f'节拍可信度：低（{why}）。速度是你给的 {secs(round(bpm, 1))} BPM，拍点只是照它排的，不代表音乐里真有这个拍子。'
    else:
        sure = (f'节拍可信度：{grade}（拍上比拍间强 {round(contrast, 1)} 倍）。'
                + (f'光听轻重分不出一拍该怎么数，速度拿不准：{secs(round(bpm, 1))} 和 {secs(round(found["other"], 1))} 都有可能，拍点是照前一个排的。'
                   f'卡点前听一遍，要用后一个就加 --bpm {secs(round(found["other"], 1))} 重排。' if found['other'] else
                   '拍子清楚，速度和拍点可以直接用。' if grade == '高' else '拍子有，但不算突出，卡点前最好听一遍确认。'))
    lines = [f'{a.src}：速度约 {secs(round(bpm, 1))} BPM（每拍 {secs(round(period * hop_s, 3))} 秒，每小节四拍 {secs(round(bar, 3))} 秒）'
             + (f'，拿不准时也可能是 {secs(round(others[0], 1))} BPM' if others and not a.bpm else '') + '。',
             f'第一拍在第 {secs(round(times[0], 3))} 秒，第一个小节头在第 {secs(round(heads[0], 3)) if heads else "?"} 秒（按四拍一小节估的，'
             f'听着不对就以歌词手册或自己听为准）；分析的是第 {secs(a.start)} 到 {secs(round(end, 3))} 秒，共 {count} 拍。',
             sure,
             '最响的几段（每段 8 小节）：' + '；'.join(f'{secs(round(s, 1))} 到 {secs(round(e, 1))} 秒 {round(en, 1)} dB' for s, e, en, _ in loudest) + '。']
    # --near：歌词手册给的段落开头这类秒数，直接回前后两个小节头和最近的一拍，模型不用拿 BPM 和第一个小节头自己推
    # （手算这一步很费思考，还容易算错）
    for t in a.near:
        if not heads or not times[0] - bar <= t <= end + bar:
            lines.append(f'第 {secs(t)} 秒不在分析的这一段（第 {secs(a.start)} 到 {secs(round(end, 3))} 秒）里，找不到它前后的小节头。')
            continue
        before = max((h for h in heads if h <= t + 1e-6), default=None)
        after = min((h for h in heads if h >= t - 1e-6), default=None)
        if after is None and before is not None and before + bar <= end + bar / 2:
            after = before + bar   # 最后一个小节头后面按小节长推一个
        near_head = min((h for h in (before, after) if h is not None), key=lambda h: abs(h - t))
        beat = min(times, key=lambda b: abs(b - t))
        parts = [f'前一个 {secs(round(before, 3))} 秒' if before is not None else '', f'后一个 {secs(round(after, 3))} 秒' if after is not None else '']
        say = (f'第 {secs(t)} 秒附近的小节头：{"、".join(p for p in parts if p)}，最近的是 {secs(round(near_head, 3))} 秒'
               f'（差 {secs(round(abs(near_head - t), 2))} 秒）；最近的一拍在 {secs(round(beat, 3))} 秒。')
        if a.length:   # 从一段开头起截：用不晚于它的那个小节头，开头的字不被切掉
            want = max(1, round(a.length / bar))
            go = before if before is not None else after
            stop = min(end, go + want * bar)
            say += (f'从这一段开头起截，用前一个小节头（不切掉开头的字）截 {want} 小节到第 {secs(round(stop, 3))} 秒：cut add 集名 {main.arg(a.src)} '
                    f'--track a1 --in {secs(round(go, 3))} --dur {secs(round(stop - go, 3))} --at 0。')
        lines.append(say)
    if a.length:
        want = max(1, round(a.length / bar))
        best = None
        for j in range(0, max(1, len(heads) - want + 1)):
            s = heads[j]
            e = heads[j + want] if j + want < len(heads) else min(end, s + want * bar)
            lo_i, hi_i = int((s - a.start) / hop_s), int((e - a.start) / hop_s)
            seg = loud[lo_i:hi_i]
            if not seg:
                continue
            energy = 10 * math.log10(sum(10 ** (v / 10) for v in seg) / len(seg) + 1e-12)
            if best is None or energy > best[2]:
                best = (s, e, energy)
        if best:
            lines.append(f'要截 {secs(a.length)} 秒左右：最响的一整段是第 {secs(round(best[0], 3))} 到 {secs(round(best[1], 3))} 秒'
                         f'（{want} 小节，{secs(round(best[1] - best[0], 2))} 秒，从小节头起）。放音乐：cut add 集名 {main.arg(a.src)} --track a1 '
                         f'--in {secs(round(best[0], 3))} --dur {secs(round(best[1] - best[0], 3))} --at 0；时间线上第 t 秒对应这首歌的第 t+{secs(round(best[0], 3))} 秒。'
                         '这是只看响度挑的，有歌词手册或段落表时，起止挪到最近的段落开头（也落在小节头上）：'
                         '再跑一次加 --near 段落开头的秒数，回话直接给那里的小节头和截法，不用自己拿 BPM 算。')
    rel = table.relative_to(work).as_posix()
    lines.append(f'拍点表：{rel}（每行：第几拍、秒（这首歌自己的秒数）、是不是小节头、强度 0 到 1）。卡点剪辑照它定每个镜头的长短：'
                 '一镜一拍、两拍或一小节，镜头的切点落在拍点上。')
    if callable(ctx.get('emit')):
        ctx['emit']('evidence', command='beats', source=src.relative_to(work).as_posix(), files=[rel])
    return '\n'.join(lines), 0


# ---------------- pick ----------------

def pick_args(args):
    p = Parser(prog='look pick', usage_text=PICK_USAGE)
    p.add_argument('--clean', action='store_true')
    p.add_argument('src', nargs='?', default='')
    p.add_argument('--dur', default=None)
    p.add_argument('--from', dest='start', default=None)
    p.add_argument('--to', default=None)
    p.add_argument('--near', default=None)
    p.add_argument('--n', default='3')
    p.add_argument('--list', dest='listing', default='')
    p.add_argument('--tsv', default='')
    a = p.parse_args(args)
    if bool(a.src) == bool(a.listing):
        raise media.LookError(f'给一个视频，或者用 --list 给一张单子，二选一。写法：{PICK_USAGE}')
    a.n = int(number(a.n, '--n', 1, 10))
    if a.tsv and not a.listing:
        raise media.LookError('--tsv 只跟 --list 一起用（一张单子挑完存成画面单子）；挑一部片子时回话里直接给 cut add 的写法。')
    return a


COLUMNS = {'src': ('素材', 'media', '视频'), 'lo': ('从第几秒', 'from', '起'), 'hi': ('到第几秒', 'to', '止'),
           'dur': ('用几秒', 'dur', '长度'), 'near': ('靠近第几秒', 'near', '靠近'), 'why': ('为什么', 'why', '理由')}


def read_list(work, rel):
    """--list 单子：每行 素材、从第几秒、到第几秒、用几秒（可加 靠近第几秒、为什么）；有表头就按表头认列。"""
    main = paths()
    path = main.source_of(work, rel, '单子')
    if path.suffix.lower() not in ('.tsv', '.csv', '.txt'):
        raise media.LookError('--list 给一张 .tsv（Tab 隔开）或 .csv 单子。')
    text = media.read_text(str(path)).lstrip('\ufeff')   # Excel、PowerShell 5.1 存的单子开头带 BOM，表头会变成「\ufeff素材」
    sep = '\t' if path.suffix.lower() != '.csv' else ','
    rows = [[c.strip() for c in line.split(sep)] for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]
    if not rows:
        raise media.LookError(f'{rel} 是空的。')
    order = ['src', 'lo', 'hi', 'dur', 'near', 'why']
    head = rows[0]
    named = {}
    for i, cell in enumerate(head):
        for key, names in COLUMNS.items():
            if cell.lower() in [x.lower() for x in names]:
                named[key] = i
    if 'src' in named and 'hi' not in named and any(c in ('放在第几秒', 'at') for c in head):
        raise media.LookError(f'{rel} 是画面单子（look pick 交回的那种：素材、从第几秒、用几秒、放在第几秒），每行已经挑好了，'
                              f'直接 cut add 集名 --rows {rel} --track v1 --packed 放，不用再 look pick。要重挑就写挑段单子：'
                              '表头 素材、从第几秒、到第几秒、用几秒，每行给这个镜头前后 20 到 60 秒的范围。')
    if 'src' in named:
        rows = rows[1:]
    else:
        named = {k: i for i, k in enumerate(order)}
    out = []
    for n, r in enumerate(rows, 2 if 'src' in named and head else 1):
        get = lambda k: r[named[k]] if k in named and named[k] < len(r) else ''   # noqa: E731
        if not get('src') or not get('dur'):
            raise media.LookError(f'{rel} 第 {n} 行要写 素材 和 用几秒（从第几秒、到第几秒不写就是整部）。')
        out.append((n, get('src'), get('lo'), get('hi'), get('dur'), get('near'), get('why')))
    if len(out) > 200:
        raise media.LookError(f'{rel} 有 {len(out)} 行，一次最多 200 行，分成几张单子。')
    return out


def pick_jobs(work, a):
    """要挑的每一段：(行号或 0, 起, 止, 用几秒, 靠近第几秒, 为什么) 再加上片子，统一成 [(片子, 起, 止, 长度, 靠近, (行号, 为什么))]。"""
    main = paths()
    if a.listing:
        jobs_ = []
        for n, src, lo, hi, dur, near, why in read_list(work, a.listing):
            film = main.source_of(work, src, f'第 {n} 行的素材')
            if not film.is_file():
                raise media.LookError(f'{a.listing} 第 {n} 行：项目里没有 {src}。')
            info = probed(film)
            length = float(info.get('duration') or 0)
            l = number(lo, f'第 {n} 行的从第几秒', 0, 360000) if lo else 0.0
            h = min(length, number(hi, f'第 {n} 行的到第几秒', 0, 360000)) if hi else length
            d = number(dur, f'第 {n} 行的用几秒', 0.2, 60)
            nr = number(near, f'第 {n} 行的靠近第几秒', 0, 360000) if near else None
            jobs_.append((film, l, h, d, nr, (n, why)))
        return jobs_
    film = main.source_of(work, a.src, '要挑的视频')
    if not film.is_file():
        raise media.LookError(f'项目里没有 {a.src}。')
    if a.dur is None:
        raise media.LookError(f'要写 --dur（这一段用几秒）。写法：{PICK_USAGE}')
    info = media.probe(str(film))
    length = float(info.get('duration') or 0)
    lo = number(a.start, '--from', 0, 360000) if a.start is not None else 0.0
    hi = min(length, number(a.to, '--to', 0, 360000)) if a.to is not None else length
    return [(film, lo, hi, number(a.dur, '--dur', 0.2, 60), number(a.near, '--near', 0, 360000) if a.near is not None else None, (0, ''))]


def too_much(todo, a, work):
    """要看的画面加起来超过 PICK_MAX 秒：先拒，说清是哪几行范围大、该怎么缩。"""
    total = sum(max(0.0, hi - lo) for _, lo, hi, _, _, _ in todo)
    if total <= PICK_MAX:
        return
    if not a.listing:
        film, lo, hi = todo[0][:3]
        raise media.LookError(f'{film.name} 第 {secs(round(lo))} 到 {secs(round(hi))} 秒一共 {secs(round(total))} 秒，太长了，挑一段扫不完。'
                              '先 look overview 整部挑出候选秒数，再用 --from、--to 只给那个镜头前后 20 到 60 秒（look shots 片子 --around 秒数 能查出那一镜从哪到哪）。')
    big = sorted(todo, key=lambda t: t[1] - t[2])[:4]
    rows = '；'.join(f'第 {t[5][0]} 行 {t[0].name} {secs(round(t[2] - t[1]))} 秒' for t in big)
    raise media.LookError(f'单子上要看的画面加起来 {secs(round(total))} 秒，后台五分钟最多扫得完约 {PICK_MAX} 秒，这样一定超时，没开始挑。'
                          f'范围最大的几行：{rows}。每行只给这个镜头前后 20 到 60 秒：「从第几秒」「到第几秒」照镜头表或 look shots 片子 --around 秒数 查到的那一镜写；'
                          '没写「到第几秒」的行按整部片子算。行数多就分成两三张单子。')


_PROBED = {}      # 片子路径 -> probe 的结果（一张单子里同一部片子几十行，只查一次）
_NO_CUDA = set()  # 显卡解不了的片子：后面的行直接用处理器解，不再每行先试一遍显卡


def probed(film):
    key = str(film)
    if key not in _PROBED:
        _PROBED[key] = media.probe(key)
    return _PROBED[key]


def frames(film, lo, hi):
    """lo 到 hi 秒的画面缩成 64×36 灰度、每秒 10 格：[(秒, 亮度, 和上一格的差)]。能用显卡解码就用。"""
    info = probed(film)
    if not info.get('video'):
        raise media.LookError(f'{film.name} 没有画面。')
    size = PW * PH
    last = ''
    for head in ([] if str(film) in _NO_CUDA or info['video'].get('codec') == 'av1' else [['-hwaccel', 'cuda']]) + [[]]:   # AV1 只用处理器解，缘由见 main.py 的 cut_times
        cmd = [media.find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', *head, '-ss', f'{lo:.3f}', '-i', str(film),
               '-t', f'{hi - lo:.3f}', '-an', '-vf', f'fps={FPS},scale={PW}:{PH},format=gray', '-f', 'rawvideo', '-']
        code, out, err = media.run(cmd, timeout=1800, binary=True)
        if code == 0 and len(out) >= size:
            break
        if head:
            _NO_CUDA.add(str(film))
        last = err.decode('utf-8', 'replace') if isinstance(err, bytes) else str(err)
    else:
        raise media.LookError(f'读不出 {film.name} 第 {secs(lo)} 到 {secs(hi)} 秒的画面：{last.strip()[-200:]}')
    count = len(out) // size
    if np is not None and count:
        x = np.frombuffer(out[:count * size], dtype=np.uint8).reshape(count, size).astype(np.int16)
        bright = x.mean(axis=1)
        diff = np.concatenate([[0.0], np.abs(np.diff(x, axis=0)).mean(axis=1)])
        spread = x.std(axis=1)
        return [(lo + k / FPS, float(bright[k]), float(diff[k]), float(spread[k])) for k in range(count)]
    got, prev = [], None
    for k in range(count):
        f = out[k * size:(k + 1) * size]
        bright = sum(f) / size
        diff = 0.0 if prev is None else sum(abs(x - y) for x, y in zip(f, prev)) / size
        spread = (sum((v - bright) ** 2 for v in f) / size) ** 0.5
        got.append((lo + k / FPS, bright, diff, spread))
        prev = f
    return got


def windows(grid, dur, near, n):
    """在 grid 里找 n 段不重叠的、长 dur 秒的干净窗口：不跨切口、没黑场、没静帧，动得多的在前（给了 near 就离它近的优先）。"""
    if not grid:
        return [], '这一段读不出画面'
    diffs = sorted(g[2] for g in grid[1:]) or [0.0]
    median = diffs[len(diffs) // 2]
    cut_at = max(24.0, median * 5)
    cuts = [i for i in range(1, len(grid)) if grid[i][2] >= cut_at]
    black = [g[1] < PITCH or (g[1] < BLACK and g[3] < SPREAD) for g in grid]
    still = [False] * len(grid)
    run_start = None
    for i in range(1, len(grid) + 1):
        moving = i == len(grid) or grid[i][2] >= STILL
        if not moving and run_start is None:
            run_start = i
        if moving and run_start is not None:
            if (i - run_start) / FPS >= STILL_RUN:
                for j in range(run_start, i):
                    still[j] = True
            run_start = None
    width = max(1, int(round(dur * FPS)))
    cands = []
    for s in range(0, len(grid) - width + 1):
        e = s + width
        if any(s < c < e for c in cuts) or any(black[s:e]) or any(still[s:e]):
            continue
        motion = sum(g[2] for g in grid[s + 1:e]) / max(1, width - 1)
        start = grid[s][0]
        score = (-abs(start + dur / 2 - near) + motion * 0.01) if near is not None else motion   # 给了 near：离它近的优先，动得多只在同样近时分先后
        edge = min([abs(start - grid[c][0]) for c in cuts] + [abs(start + dur - grid[c][0]) for c in cuts] + [99])
        cands.append((score, start, motion, sum(g[1] for g in grid[s:e]) / width, edge))
    cands.sort(reverse=True)
    chosen = []
    for c in cands:
        if all(abs(c[1] - x[1]) >= dur for x in chosen):
            chosen.append(c)
        if len(chosen) == n:
            break
    if chosen:
        return chosen, ''
    why = []
    if cuts and len(grid) / FPS < dur * 2:
        why.append('范围里有镜头切口、剩下的整段不够长')
    if any(black):
        why.append(f'有 {secs(round(sum(black) / FPS, 1))} 秒黑场')
    if any(still):
        why.append(f'有 {secs(round(sum(still) / FPS, 1))} 秒画面不动')
    return [], '、'.join(why) or '没有一段够长又干净的'


def motion_word(m):
    return '动得多' if m >= 12 else '动得中等' if m >= 5 else '动得少'


def pick(args, ctx, background=False, deadline=None):
    """look pick 视频 --dur 秒 [--from][--to][--near][--n] 或 look pick --list 单子.tsv：挑干净、动得足的一段。"""
    a = pick_args(args)
    main = paths()
    scans, samples = [], []
    work = Path(ctx['work']).resolve()
    token = deadline_token(background, deadline)
    _PROBED.clear()
    sheets = []
    try:
        todo = pick_jobs(work, a)
        too_much(todo, a, work)
        results = []
        end = media.DEADLINE.get()
        reserve = RESERVE if background else 25
        for film, lo, hi, dur, near, (line, why) in todo:
            if a.listing and results and end and end - time.monotonic() < reserve:
                break   # 留出拼总览、写结果的时间：挑好的先交，后面的行回话里说没挑
            if hi - lo < dur:
                results.append((film, lo, hi, dur, line, why, [], f'范围只有 {secs(round(hi - lo, 2))} 秒，不够 {secs(dur)} 秒'))
                continue
            try:
                limit = 1 if a.listing else a.n
                got, miss = windows(frames(film, lo, hi), dur, near, max(6, 2*limit) if a.clean else limit)
                if a.clean and got:
                    from . import clean
                    folder = main.own_folder(work, ctx['scratch']) / ('look_' + uuid.uuid4().hex[:12])
                    got, miss, files = clean.screen(work, folder, film, probed(film).get('video') or {},
                                                    got, dur, limit)
                    samples.extend(files)
                    if got:
                        scans.append((f'第 {line} 行：' if line else '') + miss)
            except media.TimeUp:
                results.append((film, lo, hi, dur, line, why, None, '时限到了没看完'))
                break
            results.append((film, lo, hi, dur, line, why, got, miss))
        if a.listing:   # 总览也在时限里拼，拼不完就交已经拼好的，不让整件活过了时限被丢掉
            sheets = contact(work, ctx, [(line, film, got[0][1] + dur / 2) for film, lo, hi, dur, line, why, got, miss in results if got])
    finally:
        media.DEADLINE.reset(token)
    rel = lambda x: x.relative_to(work).as_posix()   # noqa: E731
    if samples and callable(ctx.get('emit')):
        ctx['emit']('evidence', command='pick', source=a.listing or rel(results[0][0]), files=samples)
    if not a.listing:
        film, lo, hi, dur, _, _, got, miss = results[0]
        if a.clean and not got:
            return f'{rel(film)} 未选到可用窗口。{miss}。请换素材或用 --from 和 --to 另选范围。', 1
        if not got:
            return (f'{rel(film)} 第 {secs(lo)} 到 {secs(round(hi, 3))} 秒里挑不出 {secs(dur)} 秒干净的一段：{miss}。'
                    '放宽范围（--from、--to），或者把 --dur 写短一点。'), 1
        lines = [f'{rel(film)} 第 {secs(lo)} 到 {secs(round(hi, 3))} 秒里，{secs(dur)} 秒候选（不跨镜头切口、没黑场、没静帧），好的在前：'] if a.clean else [
            f'{rel(film)} 第 {secs(lo)} 到 {secs(round(hi, 3))} 秒里，{secs(dur)} 秒干净（不跨镜头切口、没黑场、没静帧）的几段，好的在前：']
        for k, (_, start, motion, bright, edge) in enumerate(got, 1):
            lines.append(f'{k}. 从第 {secs(round(start, 2))} 秒起用 {secs(dur)} 秒，{motion_word(motion)}，亮度 {round(bright)}'
                         + ('，正好从一个镜头的开头起' if edge < 0.15 else f'，离最近的切口 {secs(round(edge, 1))} 秒' if edge < 99 else '') + '。')
        start = got[0][1]
        lines.append(f'放进时间线：cut add 集名 {main.arg(rel(film))} --in {secs(round(start, 2))} --dur {secs(dur)} --at 秒。要看一眼画面：look sheet {main.arg(rel(film))} --range {secs(round(start, 2))}..{secs(round(start + dur, 2))} --n 4。')
        return '\n'.join(lines + scans), 0
    table = out_table(work, ctx, a.tsv, '画面单子.tsv')
    rows = ['素材\t从第几秒\t用几秒\t放在第几秒\t为什么']
    ok, bad, lines = 0, [], []
    for film, lo, hi, dur, line, why, got, miss in results:
        if got:
            ok += 1
            start = got[0][1]
            note = why or f'挑的：{motion_word(got[0][2])}'
            rows.append(f'{rel(film)}\t{secs(round(start, 2))}\t{secs(dur)}\t\t{note}')
        else:
            bad.append(f'第 {line} 行（{rel(film)} {secs(lo)} 到 {secs(round(hi, 3))} 秒）：{miss}')
    table.write_text('\n'.join(rows) + '\n', encoding='utf-8')
    out = table.relative_to(work).as_posix()
    lines.append(f'挑好了 {ok} 段，没挑出来的 {len(bad)} 段。画面单子：{out}（素材、从第几秒、用几秒、放在第几秒空着、为什么）。')
    if bad:
        lines.append('没挑出来的（放宽这一行的范围或把用几秒写短，再挑一次）：' + '；'.join(bad) + '。')
    skipped = len(todo) - len(results)
    if skipped:
        lines.append(f'时限到了，后面 {skipped} 行没挑；把它们另存一张单子再挑一次。')
    if sheets:
        lines.append('每段中间一帧拼成了总览：' + '、'.join(sheets) + '（格子左上角的号码是单子的第几行）。放之前打开看一眼内容对不对：'
                     '人不对、是片尾字卡、和这句不搭的，改那一行的范围或写上靠近第几秒再挑，挑对了再放，比放完出片再换省事。')
    lines.append(f'照单子一段接一段放：cut add 集名 --rows {main.arg(out)} --track v1 --packed --why "卡点镜头"。')
    if callable(ctx.get('emit')):
        ctx['emit']('evidence', command='pick', source=rel(results[0][0]) if results else '', files=[out] + sheets)
    return '\n'.join(lines + scans), 0 if ok else 1


SHEET_TILES = 24   # 一张总览几格（和 look gallery 一样）
SHEET_MAX = 2      # 最多几张


def contact(work, ctx, picks):
    """--list 挑好的每一段取中间一帧，拼成带行号的总览图（只挑干净不看内容时，常常出片以后才发现有几格人不对、是片尾字卡，
    再一格一格换）。交回总览图的相对路径；取不出、超时就交回空的，不耽误画面单子。"""
    if not picks:
        return []
    from . import video
    main = paths()
    width = min(1200, int(ctx.get('max_width') or 1200))
    cols = 6
    tile_w = video.tile_width_for(cols, width, 400)
    tile_h = tile_w * 9 // 16 // 2 * 2
    out = main.own_folder(work, str(main.own_folder(work, ctx['scratch']) / ('look_' + uuid.uuid4().hex[:12])))
    out.mkdir(parents=True, exist_ok=True)
    made = []
    try:
        for s in range(0, min(len(picks), SHEET_TILES * SHEET_MAX), SHEET_TILES):
            fit = (f'scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,'
                   f'pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2:color=0x202020,format=yuvj420p')

            def grab(item):
                line, film, at = item
                tile = out / f'tile_{line:04d}.jpg'
                try:
                    code, _, _ = media.ffmpeg(['-ss', f'{at:.3f}', '-i', str(film), '-vf', fit + ',' + video._label_filter(str(line), tile_w),
                                               '-frames:v', '1', '-q:v', '3', '-y', str(tile)], timeout=60)
                    if code != 0 or not tile.is_file():   # 字体出问题时不印号码
                        code, _, _ = media.ffmpeg(['-ss', f'{at:.3f}', '-i', str(film), '-vf', fit, '-frames:v', '1', '-q:v', '3', '-y', str(tile)], timeout=60)
                except media.LookError:
                    return None
                return str(tile) if code == 0 and tile.is_file() else None
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=4) as pool:   # 四路并着取，比一格一格顺序取等得少；每路带上同一个时限
                futures = [pool.submit(contextvars.copy_context().run, grab, it) for it in picks[s:s + SHEET_TILES]]   # 时限在这一线程里，复制给每一路
                tiles = [t for t in (f.result() for f in futures) if t]
            if tiles:
                sheet, _ = video.sheet_from_tiles(tiles, str(out), f'挑段总览_{len(made) + 1}', cols, 'jpg', width, tile_w)
                made.append(Path(sheet).relative_to(work).as_posix())
            for t in tiles:
                Path(t).unlink(missing_ok=True)
    except media.LookError:
        return made
    return made
