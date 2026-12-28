"""gfx frames：逐帧演示。先原速放一遍，再慢放、一帧一帧停，每帧标「新」（和上一帧比换了画）或「同」（和上一帧一样），
可以带帧号和一条 24 格的小时间轴。按帧号取帧，不插帧、不重影；新同按像素差判，判出来的表交给 AI 核对，可以逐帧改。"""
import argparse
import math
import operator
import re
from fractions import Fraction
from pathlib import Path

from . import draw, masked
from .common import staging, publish
from .common import (CPU, EVEN, Bad, arg_error, FRAME_LIMIT, cpu_said, Spool, encode, stream, inside, load_style, masked_along, out_path, pick_canvas, probe, secs, show_rate,
                     scale_filter, placed_rect)

try:
    import numpy as np
except ImportError:   # 没装 numpy：新同照样判，只是不先对齐整体平移
    np = None

NEW, SAME = '新', '同'
AW = 160          # 判新同时每个区域缩到最宽这么多像素再比
SHIFT = 2         # 比之前先在 ±2 像素里找整体平移（摄影机在动、人没换画时不误判成新）
RENDER_LIMIT = 600
USAGE = ('gfx frames 素材 [--from 帧] [--to 帧] [--slow 4] [--region 名:x,y,w,h[:拍数]] [--pattern 拍数] [--threshold 数] '
         '[--set 帧号=新|同] [--number 原片帧号起点|none] [--strip on|off] [--normal on|off] [--ep 集名] [--table] [--name 文件名]')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(arg_error(message, USAGE))


def parser():
    p = Parser(prog='gfx frames', add_help=False, allow_abbrev=False)
    p.add_argument('media')
    p.add_argument('--from', dest='a', default='')
    p.add_argument('--to', dest='b', default='')
    p.add_argument('--slow', default='4')
    p.add_argument('--normal', default='on', choices=['on', 'off'])
    p.add_argument('--region', action='append', default=[])
    p.add_argument('--pattern', default='')
    p.add_argument('--threshold', default='')
    p.add_argument('--set', dest='sets', action='append', default=[])
    p.add_argument('--number', default='auto')
    p.add_argument('--strip', default='on', choices=['on', 'off'])
    p.add_argument('--tag', default='on', choices=['on', 'off'])
    p.add_argument('--box', default='auto', choices=['auto', 'on', 'off'])
    p.add_argument('--ep', default='')
    p.add_argument('--fit', default='fit', choices=['fit', 'fill'])
    p.add_argument('--table', action='store_true')
    p.add_argument('--name', default='')
    p.add_argument('--style', default='')
    return p


def whole(text, what):
    try:
        v = float(text)
    except (TypeError, ValueError):
        raise Bad(f'{what} 要写一个整数（第几帧，从 0 数），你写的是 {text!r}。')
    if not math.isfinite(v) or v != int(v) or v < 0:
        raise Bad(f'{what} 要写不小于 0 的整数（第几帧，从 0 数），你写的是 {text!r}。')
    return int(v)


def slow_of(text):
    """--slow 4、--slow 1/4、--slow 0.25 都是四分之一速：回每帧放慢几倍（大于 1）。"""
    t = str(text).strip()
    try:
        v = float(Fraction(t))
    except (ValueError, ZeroDivisionError):
        raise Bad(f'--slow 写放慢几倍，比如 4（四分之一速，也可以写 1/4），你写的是 {text!r}。')
    if v <= 0:
        raise Bad('--slow 要大于 0。')
    v = 1 / v if v < 1 else v
    if not 1 <= v <= 24:
        raise Bad('--slow 在 1 到 24 倍之间（1 是不放慢，只标新同）。')
    return v


def regions_of(items, sw, sh):
    """[(名, x, y, w, h, 拍数或 None)]，坐标是素材画面的像素；全部写成 0 到 1 的小数时按画面的比例算。"""
    out = []
    for n, item in enumerate(items, 1):
        parts = item.split(':')
        if len(parts) == 1:
            name, rest, beat = '', parts[0], ''
        elif len(parts) == 2:
            name, rest, beat = ('', parts[0], parts[1]) if ',' in parts[0] else (parts[0], parts[1], '')
        elif len(parts) == 3:
            name, rest, beat = parts
        else:
            raise Bad(f'--region 写成 名:x,y,w,h 或 名:x,y,w,h:拍数，你写的是 {item!r}。')
        try:
            x, y, w, h = [float(v) for v in rest.split(',')]
            if not all(math.isfinite(v) for v in (x, y, w, h)):
                raise ValueError
        except ValueError:
            raise Bad(f'--region 写成 名:x,y,w,h（素材画面的像素，左上角起；也可以写 0 到 1 的比例），可以在最后加 :拍数。你写的是 {item!r}。')
        if max(x, y, w, h) <= 1:
            x, y, w, h = x * sw, y * sh, w * sw, h * sh
        if w < 8 or h < 8 or x < 0 or y < 0 or x + w > sw + 0.5 or y + h > sh + 0.5:
            raise Bad(f'--region {item} 不在画面里（素材是 {sw}×{sh}），或者小于 8 像素。')
        out.append((name.strip() or f'区域{n}', int(x), int(y), int(w), int(h), beat_of(beat) if beat else None))
    return out


def beat_of(text):
    try:
        v = int(str(text).strip())
    except ValueError:
        raise Bad(f'拍数写 1（一拍一）、2（一拍二）、3（一拍三）这样的整数，你写的是 {text!r}。')
    if not 1 <= v <= 8:
        raise Bad('拍数在 1 到 8 之间。')
    return v


def residual(prev, cur, w, h):
    """两帧的平均绝对差（灰度 0 到 255）。有 numpy 时先在 ±2 像素里找最合适的整体平移再比。"""
    if np is not None and w > 4 * SHIFT + 4 and h > 4 * SHIFT + 4:
        A = np.frombuffer(prev, np.uint8).reshape(h, w).astype(np.int16)
        B = np.frombuffer(cur, np.uint8).reshape(h, w).astype(np.int16)
        s = SHIFT
        core = B[s:h - s, s:w - s]
        return float(min(np.abs(A[s + dy:h - s + dy, s + dx:w - s + dx] - core).mean() for dy in range(-s, s + 1) for dx in range(-s, s + 1)))
    return sum(map(abs, map(operator.sub, prev, cur))) / max(1, len(prev))


def measure(path, info, a, b, regions):
    """每组共用一次解码，先在各自原尺寸裁剪、缩放，再补到同宽。保留第 a 帧的上一帧。"""
    diffs = {r[0]: [None] if a == 0 else [] for r in regions}
    for start in range(0, len(regions), 8):
        group = regions[start:start + 8]
        widths = [min(AW, r[3]) for r in group]
        stride = max(widths)
        sizes, filters = [], []
        for i, (_, x, y, w, h, _) in enumerate(group):
            rw, rh = widths[i], max(8, round(h * widths[i] / w))
            sizes.append((rw, rh))
            crop = f'crop={w}:{h}:{x}:{y},scale={rw}:{rh}:flags=area,format=gray'
            filters.append(f'[s{i}]{crop},pad={stride}:ih:0:0[g{i}]')
        count = len(group)
        if count == 1:
            chain = crop
        else:
            inputs = ''.join(f'[s{i}]' for i in range(count))
            outputs = ''.join(f'[g{i}]' for i in range(count))
            chain = ';'.join([f'split={count}{inputs}', *filters, f'{outputs}vstack=inputs={count}'])
        size = stride * sum(h for _, h in sizes)
        previous = {}
        for raw in stream(path, info, max(0, a - 1), b, chain, size, fmt='gray'):
            pos = 0
            for region, (rw, rh) in zip(group, sizes):
                name = region[0]
                end = pos + rh * stride
                cur = raw[pos:end] if rw == stride else b''.join(raw[j:j + rw] for j in range(pos, end, stride))
                if name in previous:
                    diffs[name].append(residual(previous[name], cur, rw, rh))
                previous[name] = cur
                pos = end
    return diffs


def auto_threshold(diffs):
    vals = sorted(d for d in diffs if d is not None)
    if not vals:
        return 1.0
    low = vals[int(0.2 * (len(vals) - 1))]
    return round(min(max(1.8 * low + 0.1, 0.6), 2.5), 2)


def judge(d, thr):
    """量出来的新同：差大于阈值算新；没到阈值、但比前后两帧都明显大（1.5 倍以上）的也算新（人动得小、换了画）。
    回 (判定, 拿不准的帧)：离阈值很近的、比前后大一些但不到 1.5 倍的，列出来让 AI 自己看。"""
    out, near = [], []
    for i, v in enumerate(d):
        if v is None:
            out.append(NEW)
            continue
        nb = [x for x in (d[i - 1] if i > 0 else None, d[i + 1] if i + 1 < len(d) else None) if x is not None]
        ratio = v / max(max(nb), 0.05) if nb else 1.0
        new = v > thr or (ratio >= 1.5 and v >= 0.45)
        out.append(NEW if new else SAME)
        if abs(v - thr) < 0.25 * thr or (not new and ratio >= 1.15 and v >= 0.35):
            near.append(i)
    return out, near


def by_pattern(diffs, beat):
    """按拍数排新同（每 beat 帧换一张），从哪一帧起换由量出来的差定：选让「新」那些帧的差最大的起点。"""
    best, phase = None, 0
    for ph in range(beat):
        new = [d for i, d in enumerate(diffs) if d is not None and (i + ph) % beat == 0]
        rest = [d for i, d in enumerate(diffs) if d is not None and (i + ph) % beat != 0]
        score = (sum(new) / len(new) if new else 0) - (sum(rest) / len(rest) if rest else 0)
        if best is None or score > best:
            best, phase = score, ph
    return [NEW if (i + phase) % beat == 0 else SAME for i in range(len(diffs))]


def apply_sets(items, labels, names, base_no):
    """--set 帧号=新、帧号-帧号=同、区域名@帧号=新（帧号是表里显示的那个号）。"""
    count = 0
    for item in items:
        for part in re.split(r'[,，\s]+', item.strip()):
            if not part:
                continue
            m = re.fullmatch(r'(?:(.+?)@)?(\d+)(?:-(\d+))?=(新|同)', part)
            if not m:
                raise Bad(f'--set 写成 帧号=新、帧号=同、帧号-帧号=同，几个区域时写 区域名@帧号=新。你写的是 {part!r}。')
            who = [m[1]] if m[1] else names
            for w in who:
                if w not in names:
                    raise Bad(f'--set 里的区域 {w} 不存在，现有：{"、".join(names)}。')
            lo, hi = int(m[2]), int(m[3] or m[2])
            if hi < lo:
                lo, hi = hi, lo
            n = len(labels[names[0]])
            if lo < base_no or hi > base_no + n - 1:
                raise Bad(f'--set {part} 的帧号不在这一段里（这一段是 {base_no} 到 {base_no + n - 1}）。')
            for w in who:
                for k in range(lo - base_no, hi - base_no + 1):
                    labels[w][k] = m[4]
                    count += 1
    return count


def number_base(arg, media, info):
    """显示的帧号 = 素材里的第几帧 + 这个数。auto：文件名里有「帧A-B」并且帧数对得上时用 A。回 (数, 说明)。"""
    if arg == 'none':
        return None, '不显示帧号'
    if arg != 'auto':
        return whole(arg, '--number'), f'帧号按原片算（素材第 0 帧是原片第 {arg} 帧）'
    m = re.search(r'帧(\d+)-(\d+)', Path(media).stem)
    if m and abs((int(m[2]) - int(m[1]) + 1) - info['frames']) <= 1:
        return int(m[1]), f'帧号按原片算（文件名里的「帧{m[1]}-{m[2]}」，素材第 0 帧是原片第 {m[1]} 帧）'
    return 0, '帧号是素材里的第几帧（从 0 数）；要显示原片帧号加 --number 原片帧号起点'


def run(args, ctx):
    a = parser().parse_args(args)
    work = ctx['work']
    rel, path = inside(work, a.media, what='素材')
    info = probe(path)
    if info['vfr']:
        raise Bad(f'{rel} 不是固定帧率（每帧的时长不一样），按帧号取帧会对不准。先转成固定帧率再做（{EVEN}）。')
    total = info['frames']
    lo = whole(a.a, '--from') if a.a != '' else 0
    hi = whole(a.b, '--to') if a.b != '' else total - 1
    if hi < lo:
        raise Bad(f'--to（{hi}）要不小于 --from（{lo}）。')
    if total and hi > total - 1:
        raise Bad(f'{rel} 只有 {total} 帧（从 0 数到 {total - 1}），--to {hi} 超出了。帧号是素材里的第几帧，从 0 数；'
                  '原片帧号要减去素材在原片里的起点。')
    n = hi - lo + 1
    if n > FRAME_LIMIT:
        raise Bad(f'一次最多 {FRAME_LIMIT} 帧，这一段 {n} 帧。拆成几段做。')
    if not a.table and n > RENDER_LIMIT:
        raise Bad(f'做成视频一次最多 {RENDER_LIMIT} 帧（慢放以后太长，两分钟内做不完），这一段 {n} 帧。拆成几段做，或者只取要讲的那几帧。')
    sw, sh = info['width'], info['height']
    regions = regions_of(a.region, sw, sh) if a.region else [('整个画面', 0, 0, sw, sh, None)]
    names = [r[0] for r in regions]
    if len(set(names)) != len(names):
        raise Bad('--region 的名字重了，每个区域起一个不一样的名字。')
    beat = beat_of(a.pattern) if a.pattern else None
    if a.threshold:
        try:
            thr_given = float(a.threshold)
        except ValueError:
            raise Bad(f'--threshold 写一个数（灰度差，常见 0.5 到 3），你写的是 {a.threshold!r}。')
        if not 0 < thr_given < 255:
            raise Bad('--threshold 在 0 到 255 之间。')
    else:
        thr_given = None
    base, number_note = number_base(a.number, a.media, info)
    shown = base if base is not None else 0
    slow = slow_of(a.slow)

    # 判新同
    diffs = measure(path, info, lo, hi, regions)
    labels, thresholds, unsure = {}, {}, {}
    for r in regions:
        d = diffs[r[0]]
        thr = thr_given if thr_given is not None else auto_threshold(d)
        measured, near = judge(d, thr)
        rb = r[5] or beat
        labels[r[0]] = by_pattern(d, rb) if rb else list(measured)
        if lo == 0:
            labels[r[0]][0] = NEW
        thresholds[r[0]] = thr
        unsure[r[0]] = near if not rb else [i for i, (x, y) in enumerate(zip(measured, labels[r[0]])) if x != y and d[i] is not None]
    changed = apply_sets(a.sets, labels, names, shown + lo)
    table = report_table(regions, diffs, labels, thresholds, unsure, shown + lo, beat, a.sets)

    if a.table:
        return '\n'.join([f'{rel} 第 {lo} 到第 {hi} 帧（{n} 帧）的新同判定，没做视频。{number_note}。'] + table
                         + ['确认好以后去掉 --table 做成视频；要改哪一帧加 --set 帧号=新 或 --set 帧号=同。']), 0

    draw.need()
    style, style_note = load_style(work, a.style)
    W, H, F, canvas_note = pick_canvas(work, a.ep, (sw, sh, info['fps'], f'照素材的画面 {sw}×{sh}、{show_rate(info["fps"])} 帧/秒（没写 --ep 集名）'))
    fs = info['fps']
    hold = max(1, round(float(F / fs) * slow))
    eff = hold * float(fs / F)
    normal_counts = counts(n, fs, F) if a.normal == 'on' else [0] * n
    n_normal = sum(normal_counts)
    total_out = n_normal + n * hold
    source = re.sub(r'_?帧\d+-\d+$', '', Path(rel).stem)[:20]
    stem = a.name or f'逐帧_{source}_{shown + lo}-{shown + hi}'
    out_rel, out_abs = out_path(work, stem, '.mp4')
    ox, oy, k = placed_rect(sw, sh, W, H, a.fit)
    painter = Painter(work, style, W, H, regions, names, labels, shown + lo, (ox, oy, k), slow_text(eff),
                      show_box=(a.box == 'on' or (a.box == 'auto' and bool(a.region))), strip=a.strip == 'on',
                      tag=a.tag == 'on', numbers=base is not None, source_fps=fs)
    # 新同在素材原样上判，画面用遮好的那份：打过码、去过水印的几秒，做出来还遮着
    drel, dpath, dinfo, dlo, at, masks, bare = masked_along(work, rel, path, info, lo, n, '做逐帧演示')
    spool = Spool(ctx, dpath, dinfo, dlo, dlo + n - 1, scale_filter(sw, sh, W, H, a.fit), W * H * 3)
    try:
        def feed(writer):
            if n_normal:
                normal_layer = painter.normal()
                for i, rgbf in enumerate(spool.frames()):
                    if normal_counts[i]:
                        writer.put(compose(rgbf, normal_layer, W, H), normal_counts[i])
            for i, rgbf in enumerate(spool.frames()):
                writer.put(compose(rgbf, painter.slow(i), W, H), hold)
        draft = staging(work, out_abs)
        used = encode(draft, W, H, F, feed)
    finally:
        spool.drop()
    t1 = n_normal / float(F)
    t2 = total_out / float(F)
    long = n / float(fs)
    publish(work, draft, out_abs, [dict(file=drel, at=x, long=y - x, speed=long / (y - x), **{'from': at}) for x, y in ((0, t1), (t1, t2)) if y > x], '逐帧演示')
    ctx['emit']('made', what='逐帧演示', file=out_rel, seconds=round(total_out / float(F), 3))
    lines = [*([f'先看这个：{bare}'] if bare else []), f'做好了逐帧演示：{out_rel}',
             f'- {W}×{H}，{show_rate(F)} 帧/秒，共 {secs(t2)} 秒（{total_out} 格），没有声音。{canvas_note}。',
             (f'- 0 到 {secs(t1)} 秒是原速放一遍（{n} 帧）；{secs(t1)} 到 {secs(t2)} 秒是慢放，每一帧停 {hold} 格（{slow_text(eff)}），'
              f'共 {n * hold} 格。' if n_normal else f'- 全程慢放，每一帧停 {hold} 格（{slow_text(eff)}），共 {n * hold} 格。')
             + ('' if abs(eff - slow) < 0.02 else f'（画布帧率和素材不一样，慢放倍数取最近的整格数，实际是 {secs(eff)} 倍）'),
             f'- 素材第 {lo} 到第 {hi} 帧，一帧不插、不重影。{number_note}。{style_note}。'] + (['- ' + cpu_said(total_out, W, H)] if used == CPU else []) + table
    if masks:
        lines.append(f'- 这几秒做过 {"、".join(masks)}，画面用的是遮好的那份，遮住的地方还遮着。')
    if changed:
        lines.append(f'- 照 --set 改了 {changed} 处。')
    lines += [f'- 放进时间线：cut add 集名 {out_rel} --at 秒（画面大小和画布一样，不用再缩放）。原速那一遍要原声，就把原片段另外 cut add 到音频轨。',
              '- 这一段是做好再放进来的：剪辑页里改不了里面的标注、慢放和帧号。要改就改参数再跑一次 gfx frames，会另存一个新文件，不盖掉旧的；'
              '时间线上换成新文件要先 cut rm 旧的那段。']
    return '\n'.join(lines), 0


def slow_text(eff):
    r = round(eff, 2)
    return f'{secs(r)} 分之一速' if r != int(r) else ('原速' if r == 1 else f'{int(r)} 分之一速')


def counts(n, fs, F):
    """原速放：画布第 j 格放素材里时刻不晚于它的最后一帧（和导出器取帧的办法一样）。回每一帧放几格。"""
    if fs == F:
        return [1] * n
    total = round(n * F / fs)
    out = [0] * n
    for j in range(total):
        out[min(n - 1, int(math.floor(j * fs / F + 1e-9)))] += 1
    return out


def compose(rgbf, layer, W, H):
    if layer is None:
        return rgbf
    im = draw.Image.frombytes('RGB', (W, H), rgbf).convert('RGBA')
    im.alpha_composite(layer)
    return im.convert('RGB').tobytes()


def report_table(regions, diffs, labels, thresholds, unsure, first_no, beat, sets):
    out = []
    for r in regions:
        name, rb = r[0], r[5] or beat
        how = (f'按{["", "一拍一", "一拍二", "一拍三"][rb] if rb <= 3 else f"一拍{rb}"}排（--pattern），量出来的差只用来定从哪一帧起换'
               if rb else f'和上一帧比的平均灰度差大于 {secs(thresholds[name])} 算新' + ('（自动定的阈值）' if True else ''))
        method = '，比之前先对齐了 ±2 像素的整体平移' if np is not None else '，没装 numpy，没先对齐整体平移'
        head = f'- {name}（{r[1]},{r[2]} 起 {r[3]}×{r[4]}）：{how}{method}。'
        cells = []
        for i, (lab, d) in enumerate(zip(labels[name], diffs[name])):
            cells.append(f'{first_no + i} {lab}' + ('(起)' if d is None else f' {d:.1f}'))
        rows = ['    ' + ' · '.join(cells[j:j + 8]) for j in range(0, len(cells), 8)]
        news = sum(1 for x in labels[name] if x == NEW)
        tail = f'    共 {len(cells)} 帧：新 {news}，同 {len(cells) - news}。'
        if unsure[name]:
            nums = '、'.join(str(first_no + i) for i in unsure[name][:30]) + ('…' if len(unsure[name]) > 30 else '')
            tail += (f' 和量出来的不一样的帧：{nums}，自己看一眼。' if rb else f' 拿不准（差离阈值很近）：{nums}，自己看一眼。')
        out += [head, *rows, tail]
    out.append('  要改某一帧：--set 帧号=新 或 --set 帧号=同（几个区域时写 区域名@帧号=新）；整段是固定拍数可以写 --pattern 2；'
               '阈值不合适写 --threshold 数。先只看表不做视频加 --table。')
    return out


class Painter:
    """画在每一帧上的东西：慢放标签、每个区域的新同、帧号、24 格小时间轴、区域框。"""

    def __init__(self, work, style, W, H, regions, names, labels, first_no, place, slow_label, show_box, strip, tag, numbers, source_fps):
        self.W, self.H, self.style, self.names, self.labels, self.first_no = W, H, style, names, labels, first_no
        self.u = H / 1080 * style['scale']
        u = self.u
        ox, oy, k = place
        self.boxes = [(name, ox + x * k, oy + y * k, w * k, h * k) for name, x, y, w, h, _ in regions]
        self.multi = len(regions) > 1 or regions[0][0] != '整个画面'
        self.show_box, self.strip, self.tag, self.numbers = show_box, strip, tag, numbers
        self.f_label = draw.font(work, style, (44 if self.multi else 64) * u, bold=True)
        self.f_small = draw.font(work, style, 30 * u)
        self.f_tiny = draw.font(work, style, 22 * u)
        self.pills = {}
        for lab, bgc, fg in ((NEW, style['accent'], style['panel']), (SAME, style['same'], style['text'])):
            t = draw.text_layer(self.f_label, lab, fg)
            pw, ph = t.width + 28 * u, t.height + 12 * u
            im = draw.canvas(int(pw + 2), int(ph + 2))
            draw.rounded(im, 0, 0, pw, ph, 10 * u, bgc, 0.95)
            draw.put(im, t, (pw - t.width) / 2, (ph - t.height) / 2 - 2 * u)
            self.pills[lab] = im
        self.static = draw.canvas(W, H)
        if self.tag:
            self._tag(self.static, slow_label)
        if self.show_box:
            for _, x, y, w, h in self.boxes:
                draw.rounded(self.static, x, y, x + w, y + h, 6 * u, style['line'], 0.85, width=max(2, 3 * u))
        self.cell, self.gap = 26 * u, 6 * u
        rows = len(self.boxes) if self.strip else 0
        self.strip_w = 24 * self.cell + 23 * self.gap
        self.strip_x = (W - self.strip_w) / 2
        self.row_h = self.cell + 10 * u
        self.strip_y = H - 44 * u - rows * self.row_h
        if self.strip:
            pad = 14 * u
            left = self.strip_x - pad - (120 * u if self.multi else 0)
            draw.rounded(self.static, left, self.strip_y - pad - 26 * u, self.strip_x + self.strip_w + pad, self.strip_y + rows * self.row_h + pad - 10 * u,
                         12 * u, style['panel'], style['panel_alpha'])
            cap = draw.text_layer(self.f_tiny, f'原片 24 格 = {secs(24 / float(source_fps))} 秒', style['muted'])
            draw.put(self.static, cap, self.strip_x, self.strip_y - 30 * u)
            for r, (name, *_rest) in enumerate(self.boxes):
                y = self.strip_y + r * self.row_h
                if self.multi:
                    t = draw.text_layer(self.f_tiny, name, style['muted'])
                    draw.put(self.static, t, self.strip_x - 12 * u - t.width, y + (self.cell - t.height) / 2)
                for c in range(24):
                    x = self.strip_x + c * (self.cell + self.gap)
                    draw.rounded(self.static, x, y, x + self.cell, y + self.cell, 4 * u, style['muted'], 0.55, width=max(1, 2 * u))

    def _tag(self, im, words):
        u = self.u
        t = draw.text_layer(self.f_small, words, self.style['text'])
        pw, ph = t.width + 28 * u, t.height + 14 * u
        draw.rounded(im, 40 * u, 36 * u, 40 * u + pw, 36 * u + ph, 10 * u, self.style['panel'], self.style['panel_alpha'])
        draw.put(im, t, 40 * u + 14 * u, 36 * u + (ph - t.height) / 2 - 2 * u)

    def normal(self):
        if not self.tag:
            return None
        im = draw.canvas(self.W, self.H)
        self._tag(im, '原速')
        return im

    def slow(self, i):
        u, st = self.u, self.style
        im = self.static.copy()
        for r, (name, x, y, w, h) in enumerate(self.boxes):
            lab = self.labels[name][i]
            pill = self.pills[lab]
            if self.multi:
                draw.put(im, pill, x + 10 * u, y + 10 * u)
            else:
                draw.put(im, pill, self.W - 40 * u - pill.width, 36 * u)
            if self.strip:
                page = i // 24
                yy = self.strip_y + r * self.row_h
                for j in range(page * 24, i + 1):
                    c = j - page * 24
                    xx = self.strip_x + c * (self.cell + self.gap)
                    col = st['accent'] if self.labels[name][j] == NEW else st['same']
                    draw.rounded(im, xx, yy, xx + self.cell, yy + self.cell, 4 * u, col, 1.0)
                xx = self.strip_x + (i - page * 24) * (self.cell + self.gap)
                draw.rounded(im, xx - 3 * u, yy - 3 * u, xx + self.cell + 3 * u, yy + self.cell + 3 * u, 6 * u, st['line'], 1.0, width=max(2, 3 * u))
        if self.numbers:
            t = draw.text_layer(self.f_small, f'帧 {self.first_no + i}', st['text'])
            pw, ph = t.width + 28 * u, t.height + 14 * u
            x0 = 40 * u
            y0 = self.H - 44 * u - ph
            draw.rounded(im, x0, y0, x0 + pw, y0 + ph, 10 * u, st['panel'], st['panel_alpha'])
            draw.put(im, t, x0 + 14 * u, y0 + (ph - t.height) / 2 - 2 * u)
        return im
