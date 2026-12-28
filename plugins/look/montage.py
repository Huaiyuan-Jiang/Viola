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
import os
import math
import re
import time
import uuid
from array import array
from pathlib import Path

from . import beat_table, beatgrid, jobs, media, traced
from .beatgrid import downbeat, pace, steadiness, verdict   # noqa: F401 - 后两个考题从这里用
from .new_files import save_new
from .outputs import kept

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
AROUND = 1000        # 快慢一直在变的歌，用户定的拍子只往前后各 10 秒贴（一格 10 毫秒）
RESERVE = 45         # 后台挑段给拼总览图、写结果留的秒数（前台留 25）：挑完了但拼图拖过时限，结果被当成失败丢掉


class Parser(argparse.ArgumentParser):
    def __init__(self, *a, usage_text='', **k):
        super().__init__(*a, add_help=False, **k)
        self.usage_text = usage_text

    def error(self, message):
        raise media.LookError(f'参数写法不对（{message}）。写法：{self.usage_text}')


BEATS_USAGE = ('look beats 音乐 [--from 秒] [--to 秒] [--bpm 速度] [--length 秒] [--near 秒,秒…] [--tsv 拍点.tsv]；'
               '用户自己定拍子：--marks 集名（他在剪辑页跟着歌按 M 打的标记），或 --tap 秒,秒,秒,秒，或 --first 第一拍在第几秒 [--bpm 速度]')
ASK = ('请用户自己定拍子，软件照他定的排。最省事的是让他在剪辑页放着这首歌，跟着拍子连按 8 下以上 M 打标记，再 look beats 音乐 --marks 集名；'
       '他说得出第一拍在第几秒、每分钟多少拍，就 look beats 音乐 --first 秒 --bpm 速度；手里有几拍的秒数，就 look beats 音乐 --tap 秒,秒,秒,秒。')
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


def save_table(path, rows):
    return path.with_name(save_new(path, '\n'.join(rows) + '\n'))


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
    for own in ('--bpm', '--first', '--tap', '--marks'):
        p.add_argument(own, default=None)
    p.add_argument('--length', default=None)
    p.add_argument('--near', default=None)
    p.add_argument('--tsv', default='')
    a = p.parse_args(args)
    near = [] if a.near is None else [x for x in re.split(r'[,，、\s]+', a.near) if x]
    if a.near is not None and not near:
        raise media.LookError('--near 写这首歌里的秒数，几个用逗号隔开（比如 --near 131.05,163.08）。')
    a.near = [number(x, '--near', 0, 360000) for x in near[:20]]
    if sum(x is not None for x in (a.first, a.tap, a.marks)) > 1 or a.bpm is not None and (a.tap is not None or a.marks is not None):
        raise media.LookError('--marks、--tap、--first 三样写一样就够了；--bpm 只跟 --first 一起写，或者单独写。')
    a.first = number(a.first, '--first', 0, 360000) if a.first is not None else None
    a.tap = [number(x, '--tap', 0, 360000) for x in re.split(r'[,，、\s]+', a.tap) if x] if a.tap is not None else None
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
    cmd += ['-dts_delta_threshold', '1000000', *seek, '-i', str(path), '-af', cut]
    if length:
        cmd += ['-t', f'{length:.3f}']
    cmd += ['-vn', '-ac', '1', '-ar', str(RATE), '-f', 's16le', '-']
    code, out, err = media.run(cmd, timeout=600, binary=True)
    if code != 0:
        raise media.LookError(f'解不开这段声音：{err.decode("utf-8", "replace").strip()[-200:]}')
    if np is not None:
        return np.frombuffer(out, dtype='<i2', count=len(out) // 2)
    samples = array('h')
    samples.frombytes(out[:len(out) // 2 * 2])
    return samples


def envelopes(samples):
    """每 10 毫秒一格：(响度 dB, 起音强度)。起音强度看高频（相邻采样差）能量的对数涨了多少，鼓点最明显。"""
    n = len(samples) // HOP
    if np is not None:
        # 分批保留 10 毫秒窗的能量。整条算一次相邻差，跨批次的起音也算在内。
        raw = np.frombuffer(samples, dtype='<i2', count=n * HOP).reshape(n, HOP)
        full, high = np.empty(n), np.empty(n)
        for i in range(0, n, 1024):
            piece = slice(i, i + 1024)
            x = raw[piece].astype(np.float64)
            full[piece] = (x * x).mean(axis=1)
            d = np.diff(x, axis=1)
            high[piece] = (d * d).mean(axis=1)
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


def marked(work, name, src, ctx):
    """用户在剪辑页跟着这首歌按 M 打的标记，换成歌里的第几秒。按 M 打的没有名字，所以只要有没名字的，就不拿起了名字的那些。"""
    from . import strip
    doc = strip.episode(work, name, paths().source_of)
    song = src.relative_to(work).as_posix()
    laid = [c for kind in ('audio', 'video') for _, _, c in strip.clips(doc, kind) if c.get('media') == song and not c.get('freeze') and not c.get('reverse')]
    if not laid:
        raise media.LookError(f'「{name}」这一集里没有放 {song}，对不上标记落在歌的第几秒。先 cut add 集名 {paths().arg(song, ctx)} --track a1 --at 0 把它放进时间线，再请用户跟着歌打标记。')
    marks = [x for x in doc.get('markers') or [] if isinstance(x, dict) and isinstance(x.get('t'), (int, float))]
    marks = [x for x in marks if not str(x.get('label') or '').strip()] or marks
    return [strip.src_time(c, x['t']) for x in marks for c in laid[:1 if len(laid) == 1 else None] if c['start'] <= x['t'] < c['start'] + c['duration']]


def own_beat(a, work, src, ctx):
    """用户自己点的拍子：(一拍几秒, 其中一拍在歌里第几秒)。没点回 None。"""
    if a.tap is None and a.marks is None:
        return None
    times = a.tap if a.marks is None else marked(work, a.marks, src, ctx)
    what = '给的秒数' if a.marks is None else f'「{a.marks}」里落在这首歌上的标记'
    got = beatgrid.tapped(times)
    if got is None:
        raise media.LookError(f'{what}只有 {len(times)} 下，算不准一拍多长。连着点 8 下以上最稳，至少要 4 下。')
    beat, at, worst = got
    if not .25 <= beat <= 1.5:
        raise media.LookError(f'{what}算出来是每分钟 {secs(round(60 / beat, 1))} 拍，不像一拍一下。跟着平时打拍子的快慢点，一拍点一下（每分钟 40 到 240 拍）。')
    if worst > .25:
        raise media.LookError(f'{what}间隔忽长忽短，听不出是多快，没有写拍点表。请用户从头再点一次：一拍一下，连着点，多出来的标记先删掉。')
    return beat, at


def piece(turn):
    """快慢变来变去的歌要截短了做：截多长。"""
    return '一次 10 分钟以内' if turn['long'] else '每段 20 秒左右'


def missed(heard, period):
    """heard 是 pace 听出来的拍子：听得清楚，和 period 这个速度差一点、又不是同一个，差 1.5% 到 12%。差得更多的是数法不同（一拍半、三连音），不算。"""
    return heard['grade'] != '低' and .015 <= abs(period / beatgrid.octave(heard['period'], period) - 1) < .12


def settle(line, loud, flux, kick, period, middle):
    """用户定的拍子往声音上贴。中间换了速度、快慢一直在变的歌，只在他定的那一截里贴，别让另一截拉歪。
    回 dict(period, middle, stuck 贴上没有, held 对得上的是从第几格到第几格, turn 快慢怎么变的, broken 大约在第几格错开了, whole 整首自己听出来的拍子)。"""
    whole, said = pace(line, loud, None, flux, kick), (period, middle)
    turn, lo, hi = whole['turn'], 0, len(line)
    if turn and turn['at'] is None:
        lo, hi = max(lo, int(middle) - AROUND), min(hi, int(middle) + AROUND)
    elif turn:
        lo, hi = (lo, turn['at']) if middle < turn['at'] else (turn['at'], hi)
    period, middle, stuck = beatgrid.follow(line[lo:hi], period, middle - lo)
    middle += lo
    if stuck and missed(whole, period):   # 鼓和镲敲得密的歌，照哪个速度踩都碰得到几下，不算贴上
        (period, middle), stuck = said, False
    broken = beatgrid.slips(line, period, middle % period) if stuck and not turn else None
    if broken:
        lo, hi = (lo, broken) if middle < broken else (broken, hi)
    return dict(period=period, middle=middle, stuck=stuck, held=(lo, hi), turn=turn, broken=broken, whole=whole)


def why_off(line, loud, flux, kick, period, middle, held, start, hop_s, whole=None):
    """用户定的拍子贴不上声音：听他定的那一带（前后各 15 秒）自己的拍子，说清是快慢对不上、位置差得多，还是真没有清楚的鼓点。"""
    vague = '他定的那一带听不出清楚的鼓点，没法替他对准，原样照他说的排，离那一处越远越可能偏。放一遍确认，后面偏了就用 --from、--to 分段，每段各定一次。'
    lo, hi = max(held[0], int(middle) - 1500), min(held[1], int(middle) + 1500)
    near = pace(line[lo:hi], loud[lo:hi], None, flux[lo:hi], kick[lo:hi]) if hi - lo >= 800 and max(line[lo:hi]) > 0 else None
    if not near or near['grade'] == '低' or (near['other'] or near['apart']) and not missed(near, period):
        if not whole or not missed(whole, period):
            return vague
        near, lo = whole, 0   # 近处这一小段听不清、整首听得清是另一个速度的，照整首的说
    beat = lo + near['phase'] + round((middle - lo - near['phase']) / near['period']) * near['period']   # 离他说的那一拍最近的一下鼓点
    step = beatgrid.octave(near['period'], period)   # 一拍数成两拍的，照他的数法说
    his, heard = (secs(round(60 / hop_s / p, 1)) for p in (period, step))
    gap, same = abs(beat - middle), abs(period / step - 1)
    near_by = gap <= min(6, step / 6)   # follow 肯挪的最多就这么远
    way = f'--first {secs(round(start + ((beat if near_by or same < .015 else middle) + .5) * hop_s, 3))} --bpm {heard}'   # 只有速度对不上的，他定的那一拍不动
    if same < .015 and not near_by:
        return (f'可是他定的那一拍离最近的鼓点差 {secs(round(gap * hop_s, 2))} 秒，差得多，没有替他挪，原样照他说的排。'
                f'放一遍给他听：该落在鼓点上就加 {way} 重排，就是要落在这里就用这一张。')
    if same < .001:
        return vague
    return (f'可是那一带的鼓点听着约每分钟 {heard} 拍，和他定的 {his} 拍对不上，没有替他对准，原样照他说的排。'
            f'放一遍给他听：是 {heard} 拍就加 {way} 重排，就是要 {his} 拍就用这一张。')


def beats(args, ctx, background=False, deadline=None):
    """look beats 音乐 [--from 秒] [--to 秒] [--bpm 速度] [--first 秒 | --tap 秒,秒… | --marks 集名] [--length 秒] [--tsv 拍点.tsv]"""
    a = beats_args(args)
    main = paths()
    work = Path(ctx['work']).resolve()
    src = main.source_of(work, a.src, '音乐')
    if not src.is_file():
        raise media.LookError(f'项目里没有 {a.src}。')
    mine = own_beat(a, work, src, ctx)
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
    if len(flux) < 400 or max(flux) <= 0 and not (mine or a.first is not None and a.bpm):
        raise media.LookError(f'{a.src} 这一段几乎没有起伏（静音或一直一个音），找不到拍子。')
    (line, kick), hop_s = beatgrid.hits(samples, flux), HOP / RATE
    del samples
    if mine is None and not (a.first is not None and a.bpm):
        found = pace(line, loud, a.bpm, flux, kick)
        if found['grade'] == '低' and not a.bpm:
            turn = found['turn']
            at = turn and turn['at'] and round(a.start + turn['at'] * hop_s)
            raise media.LookError(f'{a.src} 这一段量不出节拍：{beatgrid.told(turn, a.start) if turn else found["why"]}。没有写拍点表，这时报出的速度不可信，不要照它卡点。'
                                  + (f'放一遍找准换的那一下，前后分开量：前一截 look beats {main.arg(a.src, ctx)}{f" --from {secs(a.start)}" if a.start else ""} --to {at}，后一截 look beats {main.arg(a.src, ctx)} --from {at}{f" --to {secs(a.to)}" if a.to else ""}，各存一份拍点表，两截里的镜头各照各的切。还是量不出，就' if at else
                                     f'截短了一段一段量：{piece(turn)}，加 --from 秒 --to 秒，各存一份拍点表。还是量不出，就' if turn else
                                     f'错开的地方大约在第 {round(a.start + found["broken"] * hop_s)} 秒前后，放一遍找准，前后分开量：前一截加 --to 秒，后一截加 --from 秒，各存一份拍点表。还是量不出，就' if found['broken'] else
                                     '纯音、人声、一直铺着的配乐都会这样，可以换一段有鼓点的（--from、--to）。这首歌明明有拍子的，') + ASK + '只知道速度就加 --bpm 速度，按你给的速度排拍点。')
    else:
        found = None
    if a.first is not None:
        if found and found['other']:
            raise media.LookError(f'第一拍有了，速度还拿不准：每分钟 {secs(round(RATE / HOP * 60 / found["period"], 1))} 拍和 {secs(round(found["other"], 1))} 拍都有可能。照歌词手册或波形定准，再加 --bpm 写上是哪一个。')
        mine = (found['period'] * hop_s if found else 60 / a.bpm), a.first
    own = None
    if mine:
        if not a.start <= mine[1] < end:
            raise media.LookError(f'用户定的那一拍在第 {secs(round(mine[1], 3))} 秒，不在分析的这一段（第 {secs(a.start)} 到 {secs(round(end, 3))} 秒）里。')
        own = settle(line, loud, flux, kick, mine[0] / hop_s, (mine[1] - a.start) / hop_s - .5)
        period, middle, stuck, turn, broken = (own[k] for k in ('period', 'middle', 'stuck', 'turn', 'broken'))
        found = dict(period=period, phase=max(0.0, middle) if a.first is not None else middle % period, tempos=[60 / period / hop_s], other=None, twin=False, apart=False, contrast=0.0, grade='用户定', why='')
    period, phase, candidates, contrast, grade, why = (found[k] for k in ('period', 'phase', 'tempos', 'contrast', 'grade', 'why'))
    count = int((len(flux) - phase) / period) + 1
    sure = '没把握' if grade == '低' or found['other'] or found['apart'] else grade   # 记进拍点表：后面照它切的命令先看这一列
    head = 0 if a.first is not None else downbeat(line, loud, period, phase, count, kick)
    bpm = RATE / HOP * 60 / period
    times = [a.start + (phase + k * period + 0.5) * hop_s for k in range(count)]   # 起音落在那 10 毫秒的一格里，取格子中间
    song = src.relative_to(work).as_posix()
    lo, hi = (own['held'] if own['stuck'] else (0, -1)) if own else (0, len(flux))   # 从第几格到第几格是贴上了的
    loose = 0   # 几拍没贴上鼓点
    rows = ['第几拍\t秒\t小节头\t强度\t把握\t歌']
    peak = max(line) or 1
    for k, t in enumerate(times):
        i = min(len(flux) - 1, int(round(phase + k * period)))
        off = own is not None and not lo <= i <= hi
        loose += off
        rows.append(f'{k + 1}\t{secs(round(t, 3))}\t{"是" if k % 4 == head else ""}\t{round(max(line[max(0, i - 1):i + 2]) / peak, 2)}\t{sure + "，" + beat_table.LOOSE if off else sure}\t{song if k == 0 else ""}')   # 是哪首歌的只写在头一行，够认了
    asked = out_table(work, ctx, a.tsv, '拍点.tsv')
    table = save_table(asked, rows)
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
    at = next((t for t, r in zip(times, rows[1:]) if float(r.split('\t')[3]) >= .3), times[0])   # 报给用户听的那一拍：头一个听得见的
    half = period * hop_s / 2

    def fix(t):
        return f'--first {secs(round(t, 3))} --bpm {secs(round(bpm, 1))}'
    if grade == '用户定':
        beyond = beatgrid.told(turn, a.start) if turn else ''
        if turn and stuck:
            beyond = (f'只是{beyond}：他定的只管得了{"前" if middle < turn["at"] else "后"}面那一截，另一截对不上，要分开做：用 --from、--to 在换的那一下截开，另一截请他再定一次。' if turn['at'] else
                      f'只是{beyond}：他定的只管得了那一处前后各 10 秒，再远就对不上了，要截短了一段一段做，{piece(turn)}，每段各定一次。')
        elif turn:
            beyond = f'另外，{beyond}，定一次管不了整首：' + ('用 --from、--to 在换的那一下截开，前后各定一次。' if turn['at'] else f'用 --from、--to 截短了一段一段做，{piece(turn)}，每段各定一次。')
        trust = ('拍子照用户定的排，' + (f'已经贴到声音里的鼓点上（他定的那一拍挪了 {secs(round(abs(middle - (mine[1] - a.start) / hop_s + .5) * hop_s, 3))} 秒）。'
                 + (f'只是大约第 {round(a.start + broken * hop_s)} 秒前后音乐自己的拍子错开了，另一截对不上，要分开做：用 --from、--to 各截一段，每段各定一次。' if broken else '' if turn else '放一遍确认，不对就请他重新定。') if stuck else
                 why_off(line, loud, flux, kick, period, middle, own['held'], a.start, hop_s, own['whole'])) + beyond
                 + (f'这 {count} 拍里有 {loose} 拍没贴上鼓点，拍点表里都记着：照样照他说的切，检查时会说出来。' if loose else ''))
    elif grade == '低':
        trust = (f'节拍可信度：低（{beatgrid.told(found["turn"], a.start) if found["turn"] else why}）。速度是你给的 {secs(round(bpm, 1))} BPM，拍点只是照它排的，不代表音乐里真有这个拍子。'
                 '拍点表里记了「没把握」，卡拍和检查的命令不会照它办。知道第一拍在第几秒就加 --first 秒，照用户定的排。')
    else:
        trust = (f'节拍可信度：{grade}（拍上比拍间强 {round(min(contrast, 99.0), 1)} 倍）。'
                 + (f'光听轻重分不出一拍该怎么数，速度拿不准：{secs(round(bpm, 1))} 和 {secs(round(found["other"], 1))} 都有可能，拍点是照前一个排的，拍点表里记了「没把握」，先别照它切。'
                    f'放一遍给用户听，是前一个就加 --bpm {secs(round(bpm, 1))} 重排，是后一个就加 --bpm {secs(round(found["other"], 1))} 重排。' if found['other'] else
                    f'速度听得准，拍子落在哪一下拿不准：像底鼓的低音和更响的敲击正好错开半拍。拍点先照第 {secs(round(at, 3))} 秒那一下排，拍点表里记了「没把握」，先别照它切。'
                    f'放一遍给用户听，拍子在第 {secs(round(at, 3))} 秒那一下就加 {fix(at)} 重排，在第 {secs(round(at + half, 3))} 秒那一下就加 {fix(at + half)} 重排。' if found['apart'] else
                    '拍子清楚，速度和拍点可以直接用。' if grade == '高' else '拍子有，但不算突出，卡点前先核对波形。'
                    + (f'两拍正中间还有一下差不多一样重的，用户听着每一刀都差半拍的话，加 {fix(at + half)} 重排就挪过去了。' if found['twin'] else '')))
    lines = [f'{a.src}：速度约 {secs(round(bpm, 1))} BPM（每拍 {secs(round(period * hop_s, 3))} 秒，每小节四拍 {secs(round(bar, 3))} 秒）'
             + (f'，拿不准时也可能是 {secs(round(others[0], 1))} BPM' if others and not a.bpm else '') + '。',
             f'第一拍在第 {secs(round(times[0], 3))} 秒，第一个小节头在第 {secs(round(heads[0], 3)) if heads else "?"} 秒（按四拍一小节估的，'
             f'对不上就以歌词手册或波形为准）；分析的是第 {secs(a.start)} 到 {secs(round(end, 3))} 秒，共 {count} 拍。',
             trust,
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
            say += (f'从这一段开头起截，用前一个小节头（不切掉开头的字）截 {want} 小节到第 {secs(round(stop, 3))} 秒：cut add 集名 {main.arg(a.src, ctx)} '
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
                         f'（{want} 小节，{secs(round(best[1] - best[0], 2))} 秒，从小节头起）。放音乐：cut add 集名 {main.arg(a.src, ctx)} --track a1 '
                         f'--in {secs(round(best[0], 3))} --dur {secs(round(best[1] - best[0], 3))} --at 0；时间线上第 t 秒对应这首歌的第 t+{secs(round(best[0], 3))} 秒。'
                         '这是只看响度挑的，有歌词手册或段落表时，起止挪到最近的段落开头（也落在小节头上）：'
                         '再跑一次加 --near 段落开头的秒数，回话直接给那里的小节头和截法，不用自己拿 BPM 算。')
    if sure == '没把握' and (a.near or a.length):
        lines.append('上面这些小节头和截法都是照没把握的拍子算的，先把拍子定下来再用。')
    rel, his = table.relative_to(work).as_posix(), beat_table.his_own(table)
    lines.append(f'拍点表：{rel}（每行：第几拍、秒（这首歌自己的秒数）、是不是小节头、强度 0 到 1、把握，头一行还写着是哪首歌的）。卡点剪辑照它定每个镜头的长短：'
                 '一镜一拍、两拍或一小节，镜头的切点落在拍点上。')
    lines += filter(None, [f'{his.relative_to(work).as_posix()} 是用户自己定的拍子，还在：后面的命令照旧写那一张，他说改用软件听的才写这次的 {rel}。' if his else kept(asked.relative_to(work).as_posix(), rel, True)])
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
           'dur': ('用几秒', 'dur', '长度'), 'near': ('靠近第几秒', 'near', '靠近'), 'why': ('为什么', 'why', '理由'), 'origin': ('原行号',)}


def read_list(work, rel, origins=None):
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
        if origins is not None and get('origin'):
            origins[n] = get('origin')
        out.append((n, get('src'), get('lo'), get('hi'), get('dur'), get('near'), get('why')))
    if len(out) > 200:
        raise media.LookError(f'{rel} 有 {len(out)} 行，一次最多 200 行，分成几张单子。')
    return out


def pick_jobs(work, a, origins=None):
    """要挑的每一段：(行号或 0, 起, 止, 用几秒, 靠近第几秒, 为什么) 再加上片子，统一成 [(片子, 起, 止, 长度, 靠近, (行号, 为什么))]。"""
    main = paths()
    if a.listing:
        jobs_ = []
        for n, src, lo, hi, dur, near, why in read_list(work, a.listing, origins):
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
        cmd = [media.find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', *head, '-dts_delta_threshold', '1000000', '-ss', f'{lo:.3f}', '-i', str(film),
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
    sheets, shown = [], set()
    try:
        origins = {}
        todo = pick_jobs(work, a, origins)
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
            sheets, shown = contact(work, ctx, [(line, film, got[0][1] + dur / 2) for film, lo, hi, dur, line, why, got, miss in results if got])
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
        lines.append(f'放进时间线：cut add 集名 {main.arg(rel(film), ctx)} --in {secs(round(start, 2))} --dur {secs(dur)} --at 秒。要看一眼画面：look sheet {main.arg(rel(film), ctx)} --range {secs(round(start, 2))}..{secs(round(start + dur, 2))} --n 4。')
        return '\n'.join(lines + scans), 0
    asked = out_table(work, ctx, a.tsv, '画面单子.tsv')
    rows = ['素材\t从第几秒\t用几秒\t放在第几秒\t为什么' + ('\t原行号' if origins else '')]
    ok, bad, lines = 0, [], []
    for film, lo, hi, dur, line, why, got, miss in results:
        if got:
            ok += 1
            start = got[0][1]
            note = why or f'挑的：{motion_word(got[0][2])}'
            rows.append(f'{rel(film)}\t{secs(round(start, 2))}\t{secs(dur)}\t\t{note}' + ('\t' + origins.get(line, '') if origins else ''))
        else:
            bad.append(f'第 {line} 行（{rel(film)} {secs(lo)} 到 {secs(round(hi, 3))} 秒）：{miss}')
    table = save_table(asked, rows)
    out = table.relative_to(work).as_posix()
    lines.append(f'挑好了 {ok} 段，没挑出来的 {len(bad)} 段。画面单子：{out}（素材、从第几秒、用几秒、放在第几秒空着、为什么）。')
    lines += filter(None, [kept(asked.relative_to(work).as_posix(), out, True)])
    if bad:
        lines.append('没挑出来的（放宽这一行的范围或把用几秒写短，再挑一次）：' + '；'.join(bad) + '。')
    skipped = len(todo) - len(results)
    if skipped:
        lines.append(f'时限到了，后面 {skipped} 行没挑；把它们另存一张单子再挑一次。')
    unseen = [str(line) for _, _, _, _, line, _, got, _ in results if got and line not in shown]
    if unseen:
        lines.append(f'总览取到 {len(shown)} 段，第 ' + ' 行、第 '.join(unseen) +
                     ' 行未取到图。把这些行连表头每 48 行另存一份，再用 look pick --list 下一批.tsv。')
    if sheets:
        prefix = '每段中间一帧拼成了总览：' if not unseen else '已拼好的总览：'
        numbers = '、'.join(str(line) for _, _, _, _, line, _, _, _ in results if line in shown)
        lines.append(prefix + '、'.join(sheets) + f'（按顺序对应单子里的行号 {numbers}）。放之前打开看一眼内容对不对：'
                     '人不对、是片尾字卡、和这句不搭的，改那一行的范围或写上靠近第几秒再挑，挑对了再放，比放完出片再换省事。')
    lines.append(f'照单子一段接一段放：cut add 集名 --rows {main.arg(out, ctx)} --track v1 --packed --why "卡点镜头"。')
    if callable(ctx.get('emit')):
        ctx['emit']('evidence', command='pick', source=rel(results[0][0]) if results else '', files=[out] + sheets)
    return '\n'.join(lines + scans), 0 if ok else 1


SHEET_TILES = 24   # 一张总览几格（和 look gallery 一样）
SHEET_MAX = 2      # 最多几张


def contact(work, ctx, picks):
    """--list 挑好的每一段取中间一帧，拼成带行号的总览图（只挑干净不看内容时，常常出片以后才发现有几格人不对、是片尾字卡，
    再一格一格换）。交回总览图的相对路径；取不出、超时就交回空的，不耽误画面单子。"""
    if not picks:
        return [], set()
    from . import video
    main = paths()
    width = min(1200, int(ctx.get('max_width') or 1200))
    cols = 6
    tile_w = video.tile_width_for(cols, width, 400)
    tile_h = tile_w * 9 // 16 // 2 * 2
    out = main.own_folder(work, str(main.own_folder(work, ctx['scratch']) / ('look_' + uuid.uuid4().hex[:12])))
    out.mkdir(parents=True, exist_ok=True)
    made, shown = [], set()
    try:
        for s in range(0, min(len(picks), SHEET_TILES * SHEET_MAX), SHEET_TILES):
            fit = (f'showinfo=checksum=0,scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,'
                   f'pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2:color=0x202020,format=yuvj420p')

            def grab(item):
                from . import masked
                line, film, at = item
                rel, at, _ = masked.still(work, film, at, '挑段总览', media.LookError, media.find_tool('ffmpeg'))
                film = Path(work) / rel
                tile = out / f'tile_{line:04d}.jpg'
                try:
                    code, _, err = media.ffmpeg(['-ss', f'{at:.3f}', '-i', str(film), '-vf', fit + ',' + video._label_filter(str(line), tile_w),
                                                 '-frames:v', '1', '-q:v', '3', '-y', str(tile)], timeout=60, loglevel='level+info')
                    if code != 0 or not tile.is_file():   # 字体出问题时不印号码
                        code, _, err = media.ffmpeg(['-ss', f'{at:.3f}', '-i', str(film), '-vf', fit, '-frames:v', '1', '-q:v', '3', '-y', str(tile)], timeout=60, loglevel='level+info')
                except media.LookError:
                    return None
                return (str(tile), (film, media.landed(err, round(at, 3)))) if code == 0 and tile.is_file() else None   # 记取到的那一帧自己的时间
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=4) as pool:   # 四路并着取，比一格一格顺序取等得少；每路带上同一个时限
                futures = [pool.submit(contextvars.copy_context().run, grab, it) for it in picks[s:s + SHEET_TILES]]   # 时限在这一线程里，复制给每一路
                batch = [(line, f.result()) for (line, _, _), f in zip(picks[s:s + SHEET_TILES], futures)]
                tiles = [tile[0] for _, tile in batch if tile]
            if tiles:
                sheet, _ = video.sheet_from_tiles(tiles, str(out), f'挑段总览_{len(made) + 1}', cols, 'jpg', width, tile_w)
                traced.keep(work, sheet, [tile[1] for _, tile in batch if tile], '挑段总览')
                made.append(Path(sheet).relative_to(work).as_posix())
                shown.update(line for line, tile in batch if tile)
            for t in tiles:
                Path(t).unlink(missing_ok=True)
    except media.LookError:
        pass
    return made, shown
