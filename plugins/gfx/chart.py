"""gfx chart：说明用的图。bars 柱状图（也能分组）、beats 24 格拍数卡、timeline 时间轴、chain 来源链。
数据从命令行参数或项目里一份小 JSON 给；出一张画布大小的 PNG（默认纯色底，也能透明或用一张图当底）。画好的图在剪辑页里改不了字，改数据重跑会另存新文件。"""
import argparse
import json
import math
import re
from decimal import Decimal

from . import draw
from .common import Bad, arg_error, inside, load_style, out_path, pick_canvas, secs

KINDS = ('bars', 'beats', 'timeline', 'chain')
USAGE = ('gfx chart bars|beats|timeline|chain [--data 数据.json] [--item 名=数] [--series 甲,乙] [--highlight 名] [--unit 单位] '
         '[--beats 1,2,3] [--labels 左标签|…] [--notes 右备注|…] [--event 时间=说明] [--node 名[:小注]] [--title 标题] '
         '[--bg 透明|颜色如1d2f9c|底图] [--ep 集名|--size 1920x1080] [--name 文件名] [--style 样式.json]')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(arg_error(message, USAGE))


def parser():
    p = Parser(prog='gfx chart', add_help=False, allow_abbrev=False)
    p.add_argument('kind')
    p.add_argument('--data', default='')
    p.add_argument('--item', action='append', default=[])
    p.add_argument('--series', default='')
    p.add_argument('--highlight', action='append', default=[])
    p.add_argument('--unit', default='')
    p.add_argument('--beats', default='')
    p.add_argument('--labels', default='')
    p.add_argument('--notes', default='')
    p.add_argument('--event', action='append', default=[])
    p.add_argument('--node', action='append', default=[])
    p.add_argument('--title', default='')
    p.add_argument('--bg', default='')
    p.add_argument('--ep', default='')
    p.add_argument('--size', default='')
    p.add_argument('--name', default='')
    p.add_argument('--style', default='')
    return p


def load_data(work, given):
    if not given:
        return {}
    rel, path = inside(work, given, what='数据文件')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):   # 同类
        raise Bad(f'{rel} 不是能读的 JSON。')
    if not isinstance(data, dict):
        raise Bad(f'{rel} 要是一个对象，比如 {{"items": [{{"label": "对白", "value": 0.5}}]}}。')
    return data


BIGGEST, SMALLEST = 1e15, 1e-9   # 柱状图里最大的那个数要在这个范围里（全是 0 也行）


def number(v, what):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or abs(v) == math.inf:
        raise Bad(f'{what} 要是一个数，你写的是 {v!r}。')
    return float(v)


def nice_ticks(v):
    """纵轴的刻度步长和格数：步长取 1、2、2.5、5、10 的整倍，格数在 3 到 6 之间。回 (步长, 格数)。"""
    if v <= 0:
        return 1.0, 4
    mag = 10 ** math.floor(math.log10(v))
    for m in (1, 2, 2.5, 5, 10, 20, 25, 50):
        step = m * mag / 10
        n = math.ceil(v / step - 1e-9)
        if 3 <= n <= 6:
            return step, n
    step = mag * 2
    return step, math.ceil(v / step)


def fmt(v):
    return f'{v:.3g}' if abs(v) < 1000 else f'{v:,.0f}'


def exact(v):
    """柱子头上的数就是给的那个：999.9 不写成 1e+03，1234.5 不写成 1,234。除不尽的一长串才收短，整数部分一位不少。"""
    d = Decimal(repr(float(v)))
    d = d if len(d.as_tuple().digits) <= 10 else round(d, max(2, 5 - d.adjusted()))
    return f'{v:,.0f}' if float(v).is_integer() else f'{d.normalize():,f}'


class Sheet:
    """一张图的画板：画布、样式、字体、尺度。"""

    def __init__(self, work, style, W, H, bg):
        self.work, self.style, self.W, self.H = work, style, W, H
        self.u = H / 1080 * style['scale']
        self.im, self.bg_note = draw.background(work, W, H, bg, style)
        self.clear = bg in ('透明', 'none', 'transparent')
        self.tc = style['text']

    def font(self, px, bold=False):
        return draw.font(self.work, self.style, px * self.u, bold=bold)

    def text(self, words, px, col=None, bold=False, align='left', max_w=None):
        f = self.font(px, bold)
        if max_w:
            words = draw.wrap(f, words, max_w)
        return draw.text_layer(f, words, col or self.tc, align=align, stroke=2 if self.clear else 0, stroke_fill=self.style['stroke'], spacing=0.2)

    def put(self, layer, x, y):
        draw.put(self.im, layer, x, y)

    def put_center(self, layer, cx, cy):
        draw.put(self.im, layer, cx - layer.width / 2, cy - layer.height / 2)

    def panel_if_clear(self):
        if self.clear:
            pad = 40 * self.u
            draw.rounded(self.im, pad, pad, self.W - pad, self.H - pad, 20 * self.u, self.style['panel'], self.style['panel_alpha'])

    def title(self, words):
        if not words:
            return 0
        t = self.text(words, 56, bold=True)
        self.put(t, 90 * self.u, 70 * self.u)
        return 70 * self.u + t.height + 20 * self.u


def series_colors(style, n):
    base = [style['accent'], style['same'], style['text'], style['muted']]
    return [base[i % len(base)] for i in range(n)]


def bars(sh, data, a):
    unit = a.unit or data.get('unit', '')
    names = [s for s in (a.series.split(',') if a.series else data.get('series') or []) if str(s).strip()]
    items = []
    for it in a.item:
        label, sep, vals = it.rpartition('=')
        if not sep or not label.strip():
            raise Bad(f'--item 写成 名=数（分组的写 名=数,数），你写的是 {it!r}。')
        try:
            nums = [float(x) for x in vals.split(',')]
            if not all(math.isfinite(x) for x in nums):
                raise ValueError
            items.append((label.strip(), nums))
        except ValueError:
            raise Bad(f'--item {it!r} 的值要是有限的数（不能是 nan 或 inf）。')
    for it in data.get('items') or []:
        if not isinstance(it, dict) or not str(it.get('label', '')).strip():
            raise Bad('数据文件里每个 items 要有 label（名字）和 value（数）或 values（分组的数）。')
        vals = it.get('values') if 'values' in it else [it.get('value')]
        if not isinstance(vals, list) or not vals:
            raise Bad(f'{it.get("label")} 缺 value 或 values。')
        items.append((str(it['label']).strip(), [number(v, f'{it["label"]} 的数') for v in vals]))
    if not items:
        raise Bad('柱状图没有数据：--item 名=数，或者 --data 文件里写 items。')
    width = len(items[0][1])
    if any(len(v) != width for _, v in items):
        raise Bad('每一项的数一样多才能分组（比如都是两个：改前、改后）。')
    if width > 4:
        raise Bad('一组最多 4 根柱子。')
    if any(v < 0 for _, vs in items for v in vs):
        raise Bad('柱状图从 0 画起，数不能是负的。')
    most = max(v for _, vs in items for v in vs)
    if most > BIGGEST or 0 < most < SMALLEST:   # 太大算刻度会溢出成无穷大，太小会变成 0，都画不了
        raise Bad(f'柱子上最大的数是 {most:g}，{"太大" if most > BIGGEST else "太小"}了，纵轴的刻度算不出来。换个单位（比如写成 万、亿，或者 毫、微）再画，单位用 --unit 写。')
    if width > 1 and len(names) != width:
        raise Bad(f'一组有 {width} 根柱子，要用 --series 甲,乙 写出每根叫什么（写了 {len(names)} 个）。')
    if len(items) > 12:
        raise Bad('一张图最多 12 组，再多拆成两张。')
    hi = set(a.highlight) | set(data.get('highlight') or [])
    unknown = hi - {l for l, _ in items}
    if unknown:
        raise Bad(f'--highlight 里的 {"、".join(sorted(unknown))} 不在数据里。')
    u, st = sh.u, sh.style
    top = sh.title(a.title or data.get('title', '')) or 90 * u
    left, right, bottom = 150 * u, sh.W - 110 * u, sh.H - 130 * u
    top = max(top + 70 * u, 150 * u)
    step, ticks = nice_ticks(max(v for _, vs in items for v in vs))
    peak = step * ticks
    cols = series_colors(st, width)
    # 纵轴和横线
    for k in range(ticks + 1):
        y = bottom - (bottom - top) * k / ticks
        draw.rounded(sh.im, left, y - 1 * u, right, y + 1 * u, 1 * u, st['muted'], 0.35 if k else 0.8)
        lab = sh.text(fmt(step * k), 26, st['muted'])
        sh.put(lab, left - 14 * u - lab.width, y - lab.height / 2)
    if unit:
        sh.put(sh.text(unit, 26, st['muted']), left - 60 * u, top - 56 * u)
    slot = (right - left) / len(items)
    bw = slot * 0.62 / width
    for i, (label, vals) in enumerate(items):
        gx = left + slot * i + slot * 0.19
        for j, v in enumerate(vals):
            h = (bottom - top) * v / peak
            col = cols[j] if width > 1 else (st['accent'] if (not hi or label in hi) else st['same'])   # 分组的按系列上色，要突出哪一根只在单系列里用 --highlight
            x0 = gx + bw * j
            if h > 0:
                draw.rounded(sh.im, x0 + 2 * u, bottom - h, x0 + bw - 2 * u, bottom, 6 * u, col, 1.0)
            t = sh.text(exact(v), 32, bold=True)
            sh.put_center(t, x0 + bw / 2, bottom - h - 26 * u)
        t = sh.text(label, 30, max_w=slot * 0.95, align='center')
        sh.put_center(t, left + slot * (i + 0.5), bottom + 20 * u + t.height / 2)
    if width > 1:
        for j, nm in enumerate(names):
            t = sh.text(str(nm), 28)
            lx = sh.W - 110 * u - sum(sh.text(str(n), 28).width + 60 * u for n in names[j:])
            draw.rounded(sh.im, lx, 84 * u, lx + 26 * u, 110 * u, 5 * u, cols[j], 1.0)
            sh.put(t, lx + 38 * u, 97 * u - t.height / 2)
    return f'{len(items)} 组' + (f'、每组 {width} 根（{"、".join(map(str, names))}）' if width > 1 else '') + f'，纵轴 0 到 {fmt(peak)}{unit}'


def beats(sh, data, a):
    spec = a.beats or ','.join(str(x) for x in data.get('beats') or [])
    try:
        rows = [int(x) for x in spec.split(',') if x.strip()]
    except ValueError:
        raise Bad('--beats 写成 1,2,3（每行几拍：一拍一、一拍二、一拍三）。')
    if not rows:
        raise Bad('拍数卡要写有几行：--beats 1,2,3。')
    if not all(1 <= r <= 12 for r in rows) or len(rows) > 6:
        raise Bad('--beats 每个数在 1 到 12 之间，最多 6 行。')
    zh = '零一二三四五六七八九十'
    labels = [x.strip() for x in a.labels.split('|')] if a.labels else data.get('labels') or [f'一拍{zh[r] if r <= 10 else r}' for r in rows]
    notes = [x.strip() for x in a.notes.split('|')] if a.notes else data.get('notes') or [f'每秒 {24 / r:g} 张画' for r in rows]
    if len(labels) != len(rows) or len(notes) != len(rows):
        raise Bad(f'--labels、--notes 的个数要和行数（{len(rows)}）一样，用 | 隔开。')
    u, st = sh.u, sh.style
    top = sh.title(a.title or data.get('title') or '24 格 = 1 秒')
    row_h = min(210 * u, (sh.H - top - 100 * u) / len(rows))
    top += max(0, (sh.H - top - row_h * len(rows)) / 2 - 60 * u)
    cell = (sh.W - 200 * u - 280 * u - 330 * u) / 24
    gap = cell * 0.14
    x0 = 100 * u + 280 * u
    for k, (r, lab, note) in enumerate(zip(rows, labels, notes)):
        cy = top + row_h * (k + 0.5) + 30 * u
        t = sh.text(lab, 44, bold=True)
        sh.put(t, 100 * u, cy - t.height / 2)
        for i in range(24):
            x = x0 + cell * i
            new = i % r == 0
            draw.rounded(sh.im, x + gap / 2, cy - cell * 0.6, x + cell - gap / 2, cy + cell * 0.6, 5 * u, st['accent'] if new else st['same'], 1.0 if new else 0.55)
        t = sh.text(note, 34, st['muted'])
        sh.put(t, x0 + cell * 24 + 30 * u, cy - t.height / 2)
    return f'{len(rows)} 行（' + '、'.join(f'{r} 拍' for r in rows) + '），每行 24 格'


def timeline(sh, data, a):
    events = []
    for it in a.event:
        at, sep, words = it.partition('=')
        if not sep or not words.strip():
            raise Bad(f'--event 写成 时间=说明，你写的是 {it!r}。')
        events.append((at.strip(), words.strip()))
    for it in data.get('events') or []:
        if not isinstance(it, dict) or not str(it.get('at', '')).strip() or not str(it.get('label', '')).strip():
            raise Bad('数据文件里每个 events 要有 at（时间）和 label（说明）。')
        events.append((str(it['at']).strip(), str(it['label']).strip()))
    if len(events) < 2:
        raise Bad('时间轴至少要两个事件：--event 1942=《某某》。')
    if len(events) > 12:
        raise Bad('一条时间轴最多 12 个事件，多了拆成两张。')
    try:
        nums = [float(re.match(r'-?\d+(?:\.\d+)?', at)[0]) for at, _ in events]
    except TypeError:
        nums = None   # 时间不是数（比如「第一天」）就等距排
    if nums and not all(math.isfinite(n) for n in nums):
        nums = None   # 一长串数字读出来是无穷大，算不出位置：也等距排
    if nums and any(nums[i] > nums[i + 1] for i in range(len(nums) - 1)):
        raise Bad('事件的时间要从早到晚写。')
    u, st = sh.u, sh.style
    top = sh.title(a.title or data.get('title', ''))
    left, right = 170 * u, sh.W - 170 * u
    cy = top + (sh.H - top) / 2
    draw.rounded(sh.im, left - 40 * u, cy - 3 * u, right + 40 * u, cy + 3 * u, 3 * u, st['muted'], 0.9)
    lo, hi = (nums[0], nums[-1]) if nums and nums[-1] > nums[0] else (0, len(events) - 1)
    for i, (at, words) in enumerate(events):
        v = nums[i] if nums and nums[-1] > nums[0] else i
        x = left + (right - left) * (v - lo) / (hi - lo)
        up = i % 2 == 0
        draw.rounded(sh.im, x - 2 * u, (cy - 150 * u) if up else cy, x + 2 * u, cy if up else (cy + 150 * u), 2 * u, st['muted'], 0.7)
        r = 16 * u
        draw.ring(sh.im, x, cy, r, r, 10 * u, st['accent'])
        tt = sh.text(at, 44, st['accent'], bold=True)
        tw = sh.text(words, 32, max_w=(right - left) / len(events) * 1.7, align='center')
        base = cy - 150 * u - 12 * u if up else cy + 150 * u + 12 * u
        if up:
            sh.put_center(tw, min(max(x, 130 * u + tw.width / 2), sh.W - 130 * u - tw.width / 2), base - tw.height / 2 - tt.height - 8 * u)
            sh.put_center(tt, min(max(x, 130 * u + tt.width / 2), sh.W - 130 * u - tt.width / 2), base - tt.height / 2)
        else:
            sh.put_center(tt, min(max(x, 130 * u + tt.width / 2), sh.W - 130 * u - tt.width / 2), base + tt.height / 2)
            sh.put_center(tw, min(max(x, 130 * u + tw.width / 2), sh.W - 130 * u - tw.width / 2), base + tt.height + 8 * u + tw.height / 2)
    return f'{len(events)} 个事件（{events[0][0]} 到 {events[-1][0]}）'


def node_of(it):
    if isinstance(it, dict):
        label, note = str(it.get('label', '')).strip(), str(it.get('note', '')).strip()
    else:
        label, _, note = str(it).partition(':')
        label, note = label.strip(), note.strip()
    if not label:
        raise Bad('来源链里每个节点要有名字（label）。')
    return label, note


def chain(sh, data, a):
    nodes = [node_of(n) for n in a.node] + [node_of(n) for n in data.get('nodes') or []]
    side = data.get('side') or {}
    side_nodes = [node_of(n) for n in side.get('nodes') or []]
    if len(nodes) < 2:
        raise Bad('来源链至少两个节点：--node "来源甲:2020，无来源" --node "来源乙:2023"。名字和小注之间用冒号。')
    if len(nodes) > 8 or len(side_nodes) > 4:
        raise Bad('来源链最多 8 个节点，对照栏最多 4 个。')
    u, st = sh.u, sh.style
    top = sh.title(a.title or data.get('title', '')) + 20 * u
    main_w = sh.W * (0.62 if side_nodes else 0.84)
    x_left = (sh.W - main_w - (sh.W * 0.3 if side_nodes else 0)) / 2 if side_nodes else (sh.W - main_w) / 2
    x_left = max(x_left, 80 * u)
    box_w, box_h = min(main_w, 640 * u), 150 * u
    avail = sh.H - top - 60 * u
    step = min(box_h + 70 * u, avail / len(nodes))
    if step < box_h * 0.9:
        box_h = step * 0.85
    cx = x_left + main_w / 2
    for i, (label, note) in enumerate(nodes):
        y = top + step * i
        draw.rounded(sh.im, cx - box_w / 2, y, cx + box_w / 2, y + box_h, 16 * u, st['panel'], 1.0 if not sh.clear else st['panel_alpha'])
        draw.rounded(sh.im, cx - box_w / 2, y, cx + box_w / 2, y + box_h, 16 * u, st['muted'], 0.9, width=max(2, 3 * u))
        t = sh.text(label, 36, bold=True, max_w=box_w * 0.9, align='center')
        n = sh.text(note, 26, st['muted'], max_w=box_w * 0.9, align='center') if note else None
        total = t.height + (n.height + 8 * u if n else 0)
        sh.put_center(t, cx, y + (box_h - total) / 2 + t.height / 2)
        if n:
            sh.put_center(n, cx, y + (box_h - total) / 2 + t.height + 8 * u + n.height / 2)
        if i + 1 < len(nodes):
            draw.arrow(sh.im, cx, y + box_h + 6 * u, cx, y + step - 6 * u, 6 * u, st['accent'])
    if side_nodes:
        sx = x_left + main_w + 80 * u
        sw = sh.W - sx - 80 * u
        t = sh.text(str(side.get('title', '对照')), 40, st['accent'], bold=True)
        sh.put(t, sx, top - 10 * u)
        ys = top + t.height + 20 * u
        for i, (label, note) in enumerate(side_nodes):
            y = ys + (box_h + 30 * u) * i
            draw.rounded(sh.im, sx, y, sx + sw, y + box_h, 16 * u, st['accent'], 0.18)
            draw.rounded(sh.im, sx, y, sx + sw, y + box_h, 16 * u, st['accent'], 1.0, width=max(2, 3 * u))
            tl = sh.text(label, 34, bold=True, max_w=sw * 0.9, align='center')
            nl = sh.text(note, 26, st['muted'], max_w=sw * 0.9, align='center') if note else None
            total = tl.height + (nl.height + 8 * u if nl else 0)
            sh.put_center(tl, sx + sw / 2, y + (box_h - total) / 2 + tl.height / 2)
            if nl:
                sh.put_center(nl, sx + sw / 2, y + (box_h - total) / 2 + tl.height + 8 * u + nl.height / 2)
    return f'{len(nodes)} 个节点' + (f'，旁边一栏对照 {len(side_nodes)} 个' if side_nodes else '')


def run(args, ctx):
    a = parser().parse_args(args)
    if a.kind not in KINDS:
        raise Bad(f'图的种类写 bars（柱状图）、beats（24 格拍数卡）、timeline（时间轴）、chain（来源链）之一，你写的是 {a.kind!r}。')
    work = ctx['work']
    data = load_data(work, a.data)
    draw.need()
    style, style_note = load_style(work, a.style)
    if a.size:
        m = re.fullmatch(r'(\d{2,5})[x×*](\d{2,5})', a.size.strip())
        if not m:
            raise Bad(f'--size 写成 1920x1080，你写的是 {a.size!r}。')
        W, H, note = int(m[1]), int(m[2]), f'{m[1]}×{m[2]}'
        if not (16 <= min(W, H) and max(W, H) <= 8192 and W * H <= 16777216):   # 00x00 画不出、99999x99999 要几十 GB，和 card 同一个上下限
            raise Bad("画布每边要在 16 到 8192 像素之间，面积最多 16777216 像素。")
    else:
        W, H, _, note = pick_canvas(work, a.ep, (1920, 1080, 30, '画面 1920×1080（没写 --ep 集名，也可以写 --size）'))
    tall = H >= 1.5 * W   # 竖屏上图画在中间一块（中心在 45% 高），上面留给标题、下面留给字幕和平台按钮
    sh = Sheet(work, style, W, W if tall else H, a.bg.strip())
    sh.panel_if_clear()
    what = {'bars': bars, 'beats': beats, 'timeline': timeline, 'chain': chain}[a.kind](sh, data, a)
    if tall:
        full, _ = draw.background(work, W, H, a.bg.strip(), style)
        top = round(H * 0.45 - W / 2)
        full.alpha_composite(sh.im.convert('RGBA'), (0, top))
        sh.im = full
        what += f'；竖屏：图画在画面中间第 {top} 到 {top + W} 像素，上面留给标题、下面留给字幕'
    label = {'bars': '柱状图', 'beats': '拍数卡', 'timeline': '时间轴', 'chain': '来源链'}[a.kind]
    first = re.sub(r'\s+', '', a.title or data.get('title', '') or a.kind)[:12]
    out_rel, out_abs = out_path(work, a.name or f'{label}_{first}', '.png')
    draw.save_png(sh.im, out_abs)
    ctx['emit']('made', what=label, file=out_rel)
    clear = sh.clear
    lines = [f'做好了{label}：{out_rel}（{W}×{H} 的 PNG，{sh.bg_note}，{what}）。{note}。{style_note}。',
             f'- 放进时间线：cut add 集名 {out_rel} --at 秒 --dur 秒'
             + (' --track 那条叠在上面的画面轨（先 cut track 集名 add video --name 图形 加一条）；透明底，叠在视频上。' if clear else '（不透明，整个盖住画面；要叠在视频上就用 --bg 透明 重做）。'),
             '- 这是做好的图：剪辑页里改不了里面的字和数；改数据重跑 gfx chart，会另存新文件，不盖旧的。',
             '- 数据对不对要自己核对：图是照你给的数画的，软件不知道数从哪来；出处写在图里或口播里。']
    return '\n'.join(lines), 0
