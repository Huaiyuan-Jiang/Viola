"""gfx mark：定格加标注。停在素材的某一帧，在画面上画圈、框、箭头、打字。
定格那一帧用时间线自己的 freeze 片段放（剪辑页里还能改），标注是一张和画布一样大的透明 PNG，叠在它上面。"""
import argparse
import math
import re
from pathlib import Path

from . import draw, masked, traced
from .common import staging, publish
from .common import STYLE_FILE, Bad, arg_error, call, color, first_time, grab, inside, load_style, masked_along, out_path, pick_canvas, placed_rect, probe, scale_filter, secs

STILL = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff')
USAGE = ('gfx mark 素材 [--frame 帧号，图片不用写] [--circle x,y,r] [--ellipse x,y,rx,ry] [--box x,y,w,h[/x,y,w,h][=框旁的字]] [--find "图上的字[@第几处][=框旁的字]"] [--arrow x1,y1,x2,y2] [--text x,y,字] '
         '[--color 颜色如e11d48] [--width 线宽] [--size 字号像素] [--bake] [--together] [--grid] [--ep 集名] [--at 秒] [--dur 秒] [--name 文件名] 竖屏图片加 --bake 时，每个 --find 或 --box 单出一张。跨行原文连写，同屏对照才加 --together。')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(arg_error(message, USAGE))


def parser():
    p = Parser(prog='gfx mark', add_help=False, allow_abbrev=False)
    p.add_argument('media')
    p.add_argument('--frame', default=None)
    for k in ('circle', 'ellipse', 'box', 'find', 'arrow', 'text'):
        p.add_argument(f'--{k}', action='append', default=[])
    p.add_argument('--color', default='')
    p.add_argument('--width', default='')
    p.add_argument('--size', default='')
    p.add_argument('--bake', action='store_true')
    p.add_argument('--together', action='store_true')
    p.add_argument('--grid', action='store_true')
    p.add_argument('--ep', default='')
    p.add_argument('--at', default='秒')
    p.add_argument('--dur', default='3')
    p.add_argument('--name', default='')
    p.add_argument('--style', default='')
    return p


def nums(text, count, what):
    try:
        vals = [float(x) for x in text.split(',')]
    except ValueError:
        raise Bad(f'{what} 写 {count} 个用逗号隔开的数，你写的是 {text!r}。')
    if not all(math.isfinite(v) for v in vals):
        raise Bad(f'{what} 里不能有 nan 或 inf，写具体的数，你写的是 {text!r}。')
    if len(vals) != count:
        raise Bad(f'{what} 要 {count} 个数（用逗号隔开），你写了 {len(vals)} 个：{text!r}。')
    return vals


def check_rows(data, items, path=None):
    """检查竖屏成组的手画框。边线穿过字行或整段都入框时，先让成员改用原文。"""
    from . import find
    width, height = data['width'], data['height']
    rows = [find.span(line['words']) for line in data['lines'] if line['words']]
    for item in items:
        boxes = [nums(s, 4, '--box') for s in item.partition('=')[0].split('/')]
        ratio = max(abs(v) for box in boxes for v in box) <= 1
        for x, y, w, h in boxes:
            if ratio:
                x, y, w, h = x * width, y * height, w * width, h * height
            nearby = [(top, size) for left, top, span, size in rows
                      if min(left + span, x + w) - max(left, x) >= min(w, span) * .5]
            # 只在框紧挨字行、中心却没有字时查一次底图。不能把识别器没读出的图标当成空白。
            if (path and draw.Image and 0 <= x < x + w <= width and 0 <= y < y + h <= height
                    and w >= 12 and h >= 12 and any(abs(y + h / 2 - top - size / 2) < 2 * size for top, size in nearby)
                    and not any(y < top + size / 2 < y + h for top, size in nearby)):
                with draw.Image.open(path) as source:
                    if source.size == (width, height):
                        center = source.crop((x + w * .05, y + h * .2, x + w * .95, y + h * .8))
                        if all(hi - lo < 8 for lo, hi in center.convert('RGB').getextrema()):
                            raise Bad(f'手画框 {item} 中间只有纯色，没框到字。请用 --find "完整原文"。图上认出的字：\n'
                                      + '\n'.join(find.lines_text(data)))
            crossed = any(top + size * .15 < edge < top + size * .85
                          for top, size in nearby for edge in (y, y + h))
            if crossed or sum(y < top + size / 2 < y + h for top, size in nearby) > 2:
                raise Bad(f'手画框 {item} 穿过字行或圈了一整段。这次没出图。每句写一个 --find "完整原文"，跨行也连写。图上认出的字：\n'
                          + '\n'.join(find.lines_text(data)))


def join_boxes(items):
    """旧版把跨行的句子写成两次 --box。只接回尺寸相近、在行尾折回行首的紧邻框。"""
    merged, prev = [], None
    for item in items:
        if '=' in item or '/' in item:
            prev = None
            merged.append(item)
            continue
        x, y, w, h = nums(item, 4, '--box')
        if max(abs(x), abs(y), abs(w), abs(h)) > 1:
            prev = None
            merged.append(item)
            continue
        if prev:
            a, b, c, d = prev
            if (a > .5 and a + c >= .8 and x <= .2 and .8 * d <= h <= 1.2 * d
                    and .8 * d <= y - b <= 1.25 * d):
                merged[-1] += '/' + item
                prev = None
                continue
        merged.append(item)
        prev = (x, y, w, h)
    return merged


def run(args, ctx):
    a = parser().parse_args(args)
    work = ctx['work']
    if not any((a.circle, a.ellipse, a.box, a.find, a.arrow, a.text)) and not a.grid:
        raise Bad('一样标注也没写。--circle x,y,r、--box x,y,w,h、--arrow x1,y1,x2,y2、--text x,y,字 至少写一样。'
                  '还不知道坐标就先只写 --grid：出一张带坐标格子的图，照格子上的数写。')
    rel, path = inside(work, a.media, what='素材')
    info = probe(path)
    if a.frame is None:   # 图片只有一帧，不写 --frame 就是第 0 帧（模型档里的示例「gfx mark 截图 --box … --bake」没写，照抄会被拒）
        if Path(rel).suffix.lower() not in STILL:
            raise Bad('视频要写 --frame 帧号（素材里第几帧，从 0 数；look sheet 素材 --range 起..止 能看到帧号）。图片不用写。')
        a.frame = '0'
    try:
        frame = int(a.frame)
    except ValueError:
        raise Bad(f'--frame 要写整数（素材里第几帧，从 0 数），你写的是 {a.frame!r}。')
    if frame < 0 or (info['frames'] and frame > info['frames'] - 1):
        raise Bad(f'{rel} 只有 {info["frames"]} 帧（从 0 数到 {max(0, info["frames"] - 1)}），--frame {frame} 不在里面。')
    canvas = pick_canvas(work, a.ep, (info['width'], info['height'], info['fps'], f"画布照素材 {info['width']}×{info['height']}（没写 --ep 集名）"))
    W, H = canvas[:2]
    screenshot = H >= 1.5 * W and info['width'] / info['height'] > .7 and Path(rel).suffix.lower() in STILL
    if screenshot and a.box:
        from . import find
        try:
            data = find.read(work, rel, path, info, frame)
        except Bad:
            data = None  # 没有 Windows 识字服务时仍可用格子图手工标注。
        if data:
            check_rows(data, a.box, path)
    # 竖屏截图按口播换图。显式组合、透明层、图形和视频保留原来的成组画法。
    if (a.bake and not a.together and screenshot
            and len(a.find) + len(a.box) > 1 and not (a.arrow or a.ellipse or a.circle)):
        if a.find and a.box:
            raise Bad('竖屏截图按句分图。请用 --find 替换手画的 --box，每句写一段完整原文。需要同屏对照才加 --together。')
        items = a.find or a.box
        if len(items) > 16:
            raise Bad('一次最多分 16 张图，请分批标注。')
        ocr = None
        if a.find:
            from . import find
            ocr = find.read(work, rel, path, info, frame)
            items = find.join_wrapped(ocr, items)
        if a.text:
            hint = ' '.join(f'--find "{item}"' for item in items) if a.find else '每句一个 --find "完整原文"'
            context = '\n请对照原文补全动作对象和限定词：\n' + '\n'.join(find.lines_text(ocr)) if ocr else ''
            raise Bad(f'竖屏截图按句分图。独立的 --text 没指定跟哪句，容易挡字。去掉 --text，标注部分写 {hint}。确实要同屏对照才加 --together。' + context)
        if not a.find:
            items = join_boxes(items)
        reports, insides = [], []
        specs = find.boxes_for(ocr, items, reports=reports, source=(work,path), insides=insides) if ocr else items
        result = ['每句已单独出图。只把下面的合成图放主轨，按对应口播切换，不要再叠透明层。把每条的起秒和时长换成对应字幕的时间。']
        if reports:
            result.append(find.CHECK)
        for i, (item, spec) in enumerate(zip(items, specs), 1):
            part = argparse.Namespace(**vars(a))
            part.box = [spec]
            part.find = []
            part.name = f'{a.name or "标注_" + Path(rel).stem}_{i:02d}'
            part.inside = insides[i - 1:i] if len(insides) == len(items) else []
            reply, _ = render(part, ctx, rel, path, info, frame, canvas, ocr=ocr, batch=True)
            detail = reports[i - 1] if reports else item
            result.append(f'{i}. {detail}\n{reply}')
        return '\n'.join(result), 0
    return render(a, ctx, rel, path, info, frame, canvas)


def render(a, ctx, rel, path, info, frame, canvas, ocr=None, batch=False):
    work = ctx['work']
    manual = 0 if ocr else len(a.box)
    reports, inside = [], list(getattr(a, 'inside', []))
    if a.find:
        from . import find
        given = [v for item in a.box for v in item.partition('=')[0].replace('/', ',').split(',') if v.strip()] + [v for item in a.circle + a.ellipse + a.arrow for v in item.split(',')] + [v for t in a.text for v in t.split(',', 2)[:2]]
        try:
            pixels = any(abs(float(v)) > 1 for v in given)
        except ValueError:
            pixels = False
        ocr = find.read(work, rel, path, info, frame)
        a.box = list(a.box) + find.boxes_for(ocr, a.find, pixels, reports=reports, source=(work,path), insides=inside)
    # 先把所有标注读完、查完，再动手画
    circles = [nums(x, 3, '--circle') for x in a.circle]
    ellipses = [nums(x, 4, '--ellipse') for x in a.ellipse]
    labels = {}   # 第几个框 -> 框旁边的说明字（--box x,y,w,h=字）
    specs = []
    for item in a.box:
        spec, eq, words = item.partition('=')
        if eq and not words.strip():
            raise Bad(f'--box 的等号后面写框旁边的说明字，比如 --box 0.2,0.3,0.4,0.07=官方声明；你写的是 {item!r}。')
        if words.strip():
            labels[len(specs)] = words.strip().replace('\\n', '\n')   # 一句话折成两行时写 x,y,w,h/x,y,w,h=字：画两个框，说明字只标在第一个上面
        specs += [s for s in spec.split('/') if s.strip()] or [spec]
    manual_boxes = sum(len(item.partition("=")[0].split("/")) for item in a.box[:manual])
    boxes = [nums(x, 4, '--box') for x in specs]
    arrows = [nums(x, 4, '--arrow') for x in a.arrow]
    texts = []
    for item in a.text:
        parts = item.split(',', 2)
        if len(parts) != 3 or not parts[2].strip():
            raise Bad(f'--text 写成 x,y,字（x、y 是字的左上角，素材画面里的位置），你写的是 {item!r}。')
        try:
            texts.append((float(parts[0]), float(parts[1]), parts[2].replace('\\n', '\n')))
        except ValueError:
            raise Bad(f'--text 的 x、y 要是数，你写的是 {item!r}。')
    draw.need()
    style, style_note = load_style(work, a.style)
    sw, sh = info['width'], info['height']
    W, H, _, canvas_note = canvas
    ox, oy, k = placed_rect(sw, sh, W, H)
    # 竖屏的集里，横的、方的截图不撑满一屏宽高，放进画面高 45% 处的安全框（宽留 60 像素边，高最多 44%），下面留给字幕（字幕 y=-0.44 上下）
    still = Path(rel).suffix.lower() in STILL
    boxed = H >= 1.5 * W and sw / sh > 0.7
    trim = (0, 0, sw, sh)   # 截图四周的纯色边裁掉以后的正文范围（素材像素）；坐标照旧按整张原图算
    if boxed:
        fit_k = k
        if still:
            trim = margins(path, sw, sh)
        tl, tt, tr, tb = trim
        tw, th = tr - tl, tb - tt
        k = min((W - 120) / tw, H * 0.44 / th)
        ox, oy = (W - tw * k) / 2 - tl * k, H * 0.45 - th * k / 2 - tt * k
        lift = round((H / 2 - H * 0.45) / (H / 2), 3)
        zoom = round(k / fit_k, 3)
    trimmed = trim != (0, 0, sw, sh)
    col = color(a.color, '--color') if a.color else style['line']
    u = H / 1080 * style['scale']
    try:
        lw = float(a.width) if a.width else 6 * u
        size = float(a.size) if a.size else 52 * u
    except ValueError:
        raise Bad('--width、--size 写一个数（像素）。')
    if not (0 < lw <= H / 4 and 8 <= size <= H):   # 这样写 nan 也不过
        raise Bad(f'--width 要大于 0、不超过 {H / 4:.0f}，--size 在 8 到 {H} 之间（像素），不能是 nan 或 inf。')
    everything = [v for row in circles + ellipses + boxes + arrows for v in row] + [v for t in texts for v in t[:2]]
    # 全部不超过 1 时当成画面的比例（0.5,0.5 是正中间），不然是素材画面的像素
    ratio = bool(everything) and max(abs(v) for v in everything) <= 1
    tl, tt, tr, tb = trim
    body = '截图正文' if trimmed else '素材画面'
    span = f'{body}在原图的比例 x {tl / sw:.2f} 到 {tr / sw:.2f}、y {tt / sh:.2f} 到 {tb / sh:.2f}（像素 x {tl} 到 {tr}、y {tt} 到 {tb}）'
    grid_rel = grid_told = ''
    if a.grid:   # 模型自己裁图画格子量坐标，从裁过的图换算回原图时算错，框悬在截图下面的模糊底上
        grid_rel, (gw, gh), grid_told = grid_sheet(ctx, path, info, frame, trim, source_marks(circles, ellipses, boxes, arrows, texts, ratio, sw, sh), style)
    if not everything:
        return '\n'.join([
            *([f'先看这个：{grid_told}'] if grid_told else []),
            f'做好了坐标格子图：{grid_rel}（{gw}×{gh}，只画了{"截图正文那一块，四周的纯色边裁掉了" if trimmed else "整个画面"}）。{span}。',
            '- 格子上标的数是整张原图的比例（0.35 就是原图宽或高的 35%），照着直接写进标注：--box x,y,w,h 的 x、y 是框的左上角，w、h 是宽和高，'
            '都写比例；--circle x,y,r 的 x、y 是圆心。打开这张图读坐标就行，不用自己裁图、画格子、换算。',
            f'- 写好标注再跑 gfx mark {rel} --frame {frame} --box …；那时也加 --grid，标注会画在格子图上（红色），核对位置用。']), 0

    def at(x, y):
        return ox + x * (sw if ratio else 1) * k, oy + y * (sh if ratio else 1) * k

    def wide(v):
        return v * (sw if ratio else 1) * k

    def high(v):
        return v * (sh if ratio else 1) * k
    # 没指定样式时，官网截图的白底会把默认白框吃掉。只测目标区域，避开网页四周的黑边。
    if (still and boxes and not a.color and not a.style and not (Path(work) / STYLE_FILE).is_file()
            and not (circles or ellipses or arrows or texts)):
        x, y, w, h = boxes[0]
        if ratio:
            x, y, w, h = x * sw, y * sh, w * sw, h * sh
        if w > 0 and h > 0 and x < sw and y < sh and x + w > 0 and y + h > 0:
            with draw.Image.open(path) as source:
                patch = source.crop((max(0, x), max(0, y), min(sw, x + w), min(sh, y + h)))
                if patch.width and patch.height and patch.convert('L').resize((1, 1), draw.Image.BOX).getpixel((0, 0)) > 160:
                    col = '#e11d48'
    layer = draw.canvas(W, H)
    shapes = []
    spots = []   # (名字, 左, 上, 右, 下, 是不是线)：画布上落在哪，回话里照实说，不让模型自己量像素
    for n, (x, y, r) in enumerate(circles, 1):
        cx, cy = at(x, y)
        rr = r * (min(sw, sh) if ratio else 1) * k
        if rr < 2:
            raise Bad('--circle 的半径太小了（不到 2 像素）。')
        draw.ring(layer, cx, cy, rr, rr, lw, col)
        shapes.append(f'圈 ({secs(x)},{secs(y)}) 半径 {secs(r)}')
        spots.append((f'圈 {n}', cx - rr, cy - rr, cx + rr, cy + rr, True))
    for x, y, rx, ry in ellipses:
        cx, cy = at(x, y)
        draw.ring(layer, cx, cy, wide(rx), high(ry), lw, col)
        shapes.append('椭圆')
        spots.append(('椭圆', cx - wide(rx), cy - high(ry), cx + wide(rx), cy + high(ry), True))
    for n, (x, y, w, h) in enumerate(boxes, 1):
        x0, y0 = at(x, y)
        if w <= 0 or h <= 0:
            raise Bad('--box 的宽和高要大于 0。')
        # Pillow 的框线向内画。认字框两侧常只剩几像素空隙，线中心落在空隙里。
        stroke = lw
        if n > manual_boxes:
            stroke = min(lw, max(1, high(h) * .075))
            x0 -= stroke / 2
            y0 -= stroke / 2
            w += stroke / wide(1)
            h += stroke / high(1)
        draw.rounded(layer, x0, y0, x0 + wide(w), y0 + high(h), 4 * u, col, 1.0, width=stroke)
        shapes.append(f'框 ({secs(x)},{secs(y)}) {secs(w)}×{secs(h)}')
        spots.append((f'框 {n}', x0, y0, x0 + wide(w), y0 + high(h), True))
    for x1, y1, x2, y2 in arrows:
        (p1x, p1y), (p2x, p2y) = at(x1, y1), at(x2, y2)
        if abs(p1x - p2x) + abs(p1y - p2y) < 4:
            raise Bad('--arrow 的起点和终点几乎重合，画不出箭头。坐标要么全写素材画面的像素，要么全写 0 到 1 的比例，不要混着写（有一个数超过 1 就都当像素）。')
        draw.arrow(layer, p1x, p1y, p2x, p2y, lw, col)
        shapes.append('箭头')
        spots.append(('箭头', min(p1x, p2x), min(p1y, p2y), max(p1x, p2x), max(p1y, p2y), True))
    f = draw.font(work, style, size, bold=True)
    for x, y, words in texts:
        t = draw.text_layer(f, words, col, stroke=max(2, round(size / 14)), stroke_fill=style['stroke'])
        tx, ty = at(x, y)
        draw.put(layer, t, tx, ty)
        shapes.append(f'字「{words[:8]}」')
        spots.append((f'字「{words[:8]}」', tx, ty, tx + t.width, ty + t.height, False))
    px0, py0, px1, py1 = ox + tl * k, oy + tt * k, ox + tr * k, oy + tb * k
    protected = []
    if still and boxed:
        protected = [(px0, py0, px1, py1)]
    elif ocr and labels:
        protected = [(ox + wd['x'] * k, oy + wd['y'] * k, ox + (wd['x'] + wd['w']) * k, oy + (wd['y'] + wd['h']) * k)
                     for line in ocr['lines'] for wd in line['words']]
    for n, words in labels.items():
        x, y, w, h = boxes[n]
        x0, y0 = at(x, y)
        x1, y1 = x0 + wide(w), y0 + high(h)
        t = draw.text_layer(f, words, '#111111' if luma(col) > 160 else '#ffffff')   # 浅色牌子配深色字
        pad = max(4, round(size * 0.22))
        gap = max(4, lw)
        bw, bh = t.width + 2 * pad, t.height + 2 * pad
        taken = protected + [s[1:5] for s in spots if s[0].startswith(('字「', '框'))]
        if still and boxed:
            # 给上方标题、下方字幕和轻微推近留出位置。即使牌子放不下也不能退回正文。
            ys = [py0 - gap - bh, py1 + gap]
            if y0 + y1 > py0 + py1:
                ys.reverse()
            tries = [(cx, cy) for cy in ys for cx in (x0, x1 - bw, px0, px1 - bw)]
            margin, top, bottom = W * .06, H * .17, H * .69
        else:
            tries = [(x0, y0 - gap - bh), (x0, y1 + gap), (x1 - bw, y0 - gap - bh), (x1 - bw, y1 + gap)]
            margin, top, bottom = 0, 0, H
        for cx, ty in tries:
            tx = min(max(margin, cx), W - margin - bw)
            if tx < margin or ty < top or ty + bh > bottom:
                continue
            if not any(tx < r and l < tx + bw and ty < b and t < ty + bh for l, t, r, b in taken):
                break
        else:
            if protected:
                raise Bad('说明牌放不下，会挡住原文。这次没出图。去掉等号和说明字，每句单用一个 --find，换句换图。')
            tx, ty = min(max(0, x0), W - bw), max(0, min(y0 - gap - bh, H - bh))
        draw.rounded(layer, tx, ty, tx + bw, ty + bh, pad * 0.6, col, 1.0)
        draw.put(layer, t, tx + pad, ty + pad)
        shapes.append(f'框 {n + 1} 的说明字「{words[:8]}」')
        spots.append((f'字「{words[:8]}」', tx, ty, tx + bw, ty + bh, False))
    # 圈、椭圆、框的中间落在素材画面（竖屏截图是裁过边的正文）外面：框不到东西，直接拒，不出文件（只提醒一句，模型照放
    # 红框悬在截图下面的模糊底上，很久以后还在写脚本藏多余的标注轨）。擦出边一点不算，照旧在回话里提醒。
    off = [name for name, l, t, r, b, is_line in spots
           if is_line and name != '箭头' and not (px0 - 0.5 <= (l + r) / 2 <= px1 + 0.5 and py0 - 0.5 <= (t + b) / 2 <= py1 + 0.5)]
    if off:
        raise Bad(f'{"、".join(off)} 的中间落在{body}外面，框不到东西，这次没出文件。{span}；坐标按整张原图算，不是按裁过或缩过的图。'
                  + (f'照坐标格子图 {grid_rel} 上的数重写。' if grid_rel else '文字请用 --find "完整原文"，跨行连写。其他目标加 --grid 再跑一次，会出一张带坐标格子的图，照格子上的数重写。'))
    stem = a.name or f'标注_{re.sub(r"_?帧[0-9]+-[0-9]+$", "", Path(rel).stem)[:16]}_第{frame}帧'
    out_rel, out_abs = out_path(work, stem, '.png')
    draw.save_png(layer, out_abs)
    ctx['emit']('made', what='定格标注', file=out_rel)
    if inside and isinstance(ctx.get('inside'), dict):   # 框内认出的原文跟着文件记进图形来源
        ctx['inside'][out_rel] = inside
    extra = ''
    # 打过码、去过水印的那一帧，底图用遮好的：合成图里不能又露出来
    shot = (rel, path, info, frame, 0.0, [], '') if still else masked_along(work, rel, path, info, frame, 1, '做定格标注')
    try:   # 底下那一帧：看线和底色分不分得清；--bake 时顺便合成
        if boxed:   # 原样取那一帧，自己摆：上下空处铺同一张图放大模糊的底（不留黑底）
            try:
                from PIL import ImageFilter, ImageEnhance
            except ImportError:
                raise Bad('这台电脑的 Python 没装 Pillow（画图用的库），标注的底图做不了。装上再试：python -m pip install pillow（软件自带的 Python 也能这样装）。') from None
            pic = draw.Image.frombytes('RGB', (sw, sh), grab(shot[1], shot[2], shot[3], shot[3], f'scale={sw}:{sh}', sw * sh * 3)[0]).crop(trim)
            pw, ph = pic.size
            inner = pic.crop((pw // 12, ph // 12, pw - pw // 12, ph - ph // 12)) if trim != (0, 0, sw, sh) else pic   # 模糊底只取正文里面，不带边
            big = max(W / inner.width, H / inner.height)
            bed = inner.resize((max(W, round(inner.width * big)), max(H, round(inner.height * big))))
            bed = bed.crop(((bed.width - W) // 2, (bed.height - H) // 2, (bed.width - W) // 2 + W, (bed.height - H) // 2 + H))
            under = ImageEnhance.Brightness(bed.filter(ImageFilter.GaussianBlur(max(8, W / 27)))).enhance(0.7)
            under.paste(pic.resize((round(pw * k), round(ph * k)), draw.Image.LANCZOS), (round(ox + trim[0] * k), round(oy + trim[1] * k)))
        else:
            under = draw.Image.frombytes('RGB', (W, H), grab(shot[1], shot[2], shot[3], shot[3], scale_filter(sw, sh, W, H), W * H * 3)[0])
    except Bad:
        under = None
    if a.bake and under is None:
        raise Bad('取不出这一帧，合不成 --bake 的核对图。去掉 --bake 再试，或者换一帧。')
    if a.bake:
        base = under.convert('RGBA')
        base.alpha_composite(layer)
        b_rel, b_abs = out_path(work, stem + '_合成', '.png')
        draft = staging(work, b_abs)
        draw.save_png(base, draft)
        publish(work, draft, b_abs, [dict(file=shot[0], at=0, long=86400, speed=1e-6, **{'from': shot[4] if shot[0] != rel else shown_at(shot[1], shot[2], shot[3])})], '定格标注')
        ctx['emit']('made', what='定格标注合成图', file=b_rel)
        if inside and isinstance(ctx.get('inside'), dict):
            ctx['inside'][b_rel] = inside
        extra = f'- 另外合好了一张不透明的定格加标注：{b_rel}（给你自己核对位置用；放进时间线请用下面分开的做法，剪辑页里才能改）。'
    if batch:
        notes = where(spots, ratio, (px0, py0, px1, py1), W, H, under, col).splitlines()[1:]
        cmd = f'cut add "{a.ep or "集名"}" "{b_rel}" --at 起秒 --dur 时长'
        return '\n'.join([cmd, *notes]), 0
    start = a.at
    lines = [f'做好了定格标注层：{out_rel}（{W}×{H} 的透明 PNG，标了：{"、".join(shapes)}；颜色 {col}，线宽 {lw:g} 像素）。{canvas_note}。{style_note}。',
             where(spots, ratio, (ox + trim[0] * k, oy + trim[1] * k, ox + trim[2] * k, oy + trim[3] * k), W, H, under, col),
             extra,
             f'- 坐标格子图（标注用红色画在上面，核对位置用，不放进时间线）：{grid_rel}' if grid_rel else '',
             (f'- 截图四周的纯色边裁掉了（只留素材第 {trim[0]} 到 {trim[2]} 列、第 {trim[1]} 到 {trim[3]} 行的正文），照原图放对不上标注，'
              f'放进时间线就用合成图：先加 --bake 出合成图（没加就重跑一次），cut add 集名 合成图 --dur {a.dur} --at {start}，标注已经画在上面，不用再叠一层。'
              if trimmed else '- 放进时间线分两步，两段用同样的 --at 和 --dur（把「秒」换成时间线上的位置）：'),
             ('' if trimmed else
              f'  1. 底下的图（主轨或画面轨，是图片，不写 --in 和 freeze；竖屏照标注的位置缩小上移）：cut add 集名 {rel} --dur {a.dur} --at {start} scale={zoom:g} y={lift:g}' if still and boxed else
              f'  1. 底下的图（主轨或画面轨，是图片，不写 --in 和 freeze）：cut add 集名 {rel} --dur {a.dur} --at {start}' if still else
              f'  1. 定格那一帧（主轨或画面轨）：cut add 集名 {rel} --in {frame}f --dur {a.dur} --at {start} freeze=true' + (f' scale={zoom:g} y={lift:g}' if boxed else '')),
             '' if trimmed else (f'  2. 叠在上面的标注（先 cut track 集名 add video --name 标注 加一条在上面的画面轨）：'
                                 f'cut add 集名 {out_rel} --track 那条轨 --at {start} --dur {a.dur} alpha_in=0.25 alpha_in_curve=in_out'),
             '- 定格片段在剪辑页里还能改位置和长短；标注是做好的图，改要重跑 gfx mark（另存新文件，不盖旧的）。',
             ('- 竖屏：素材放在画面高 45% 处的安全框里（宽 ' + str(round((trim[2] - trim[0]) * k)) + '、高 ' + str(round((trim[3] - trim[1]) * k)) + f' 像素，scale={zoom:g} y={lift:g}），'
              '下面留给字幕（y=-0.44 上下）；最省事是把 --bake 出的合成图直接放主轨，它的上下已经铺好同一张图放大模糊的底，不是黑边。' if boxed else
              '- 标注的位置是按素材「整个放进画布、缩放 1、居中」算的；定格那一段要是改了缩放或位置，标注也要跟着改成一样。')]
    if still and a.bake:
        # 同时说“合成图只作核对”和“把合成图放主轨”曾让成员重复上轨。
        lines = [f'已把标注画进 {b_rel}（{W}×{H}）。放进时间线只用这一张：cut add {a.ep or "集名"} {b_rel} --dur {a.dur} --at {start}。'
                 f'不要再叠透明层 {out_rel}，否则推拉时框会错位。', lines[1], lines[3]]
        if trimmed:
            lines.append('截图四周的纯色边裁掉了。')
        elif boxed:
            lines.append(f'底图已经按 scale={zoom:g} y={lift:g} 摆好，合成图无需再缩放。')
        if boxed and len(a.box) > 1:
            lines.append('这张有多处重点。若口播分开说，每句只留一个完整短语，分别出图，换句换图。')
    if a.bake and shot[5]:
        lines.append(f'- 这一帧做过 {"、".join(shot[5])}，合成图用的是遮好的画面。')
    if told := a.bake and shot[6] or grid_told:
        lines.insert(0, f'先看这个：{told}')
    if reports:
        lines[:0] = [*reports, find.CHECK]
    return '\n'.join(x for x in lines if x), 0


def where(spots, ratio, picture, W, H, under, col):
    """每样标注落在画布的哪里，加上要留神的地方：出了画布、落在素材外的黑边上、字压在框上、线和底下的颜色分不清。"""
    out = ['- ' + ('坐标都不超过 1，按素材画面的比例算（0.5,0.5 是素材正中间）。' if ratio else '坐标按素材画面的像素算。') + '落在画布上的位置（像素）：'
           + '；'.join(f'{name} 在画布 x {round(l)} 到 {round(r)}、y {round(t)} 到 {round(b)}' for name, l, t, r, b, _ in spots) + '。']
    px0, py0, px1, py1 = picture
    boxes = [s for s in spots if s[0].startswith('框')]
    line_l = luma(col)
    for name, l, t, r, b, is_line in spots:
        if l < -0.5 or t < -0.5 or r > W + 0.5 or b > H + 0.5:
            out.append(f'- {name} 超出画布（画布 {W}×{H}），出界的部分会被裁掉，往里挪或者把字改小（--size）。')
        elif is_line and (l < px0 - 0.5 or t < py0 - 0.5 or r > px1 + 0.5 or b > py1 + 0.5):
            out.append(f'- {name} 有一部分落在素材画面外面（素材在画布 x {round(px0)} 到 {round(px1)}、y {round(py0)} 到 {round(py1)}），出去的那截框的是空处。')
        if not is_line:
            for bn, bl, bt, br, bb, _ in boxes:
                cover = max(0, min(r, br) - max(l, bl)) * max(0, min(b, bb) - max(t, bt))
                if cover > 0.15 * max(1, (r - l) * (b - t)):   # 擦到一点边不算，真挡住框里的字才说
                    out.append(f'- {name} 压在{bn} 上，会挡住框里的字；放到框的上面或下面。')
        elif under is not None:
            c = under.crop((max(0, int(l)), max(0, int(t)), min(W, int(r) + 1), min(H, int(b) + 1)))
            if c.width and c.height:
                bg = c.convert('L').resize((1, 1), draw.Image.BOX).getpixel((0, 0))
                if abs(bg - line_l) < 60:
                    out.append(f'- {name} 的颜色 {col} 和底下的画面差不多亮（底色亮度约 {round(bg)}，线约 {round(line_l)}，满分 255），看不清；'
                               f'换一个反差大的颜色，比如浅底用 --color e11d48，深底用 --color ffd400。')
    return '\n'.join(out)


def source_marks(circles, ellipses, boxes, arrows, texts, ratio, sw, sh):
    """各样标注换成原图的像素：[(种类, 数...)]，画在坐标格子图上核对用。"""
    fx, fy, fr = (sw, sh, min(sw, sh)) if ratio else (1, 1, 1)
    return ([('ellipse', x * fx, y * fy, r * fr, r * fr) for x, y, r in circles]
            + [('ellipse', x * fx, y * fy, rx * fx, ry * fy) for x, y, rx, ry in ellipses]
            + [('box', x * fx, y * fy, w * fx, h * fy) for x, y, w, h in boxes]
            + [('line', x1 * fx, y1 * fy, x2 * fx, y2 * fy) for x1, y1, x2, y2 in arrows]
            + [('dot', x * fx, y * fy) for x, y, _ in texts])


def shown_at(path, info, frame):
    """第 frame 帧自己是第几秒（从文件开头数），记来历用：画面比声音晚开始的片子，第 0 帧不在 0 秒。图片回 0。"""
    if Path(path).suffix.lower() in traced.KINDS or not info.get('fps'):
        return 0.0
    done = call(['ffprobe', '-v', 'error', '-show_entries', 'format=start_time', '-of', 'csv=p=0', str(path)], timeout=30)
    try:
        begin = float(done.stdout.decode('utf-8', 'replace').strip())
    except ValueError:
        begin = 0.0
    return max(0.0, (first_time(path) if info.get('t0') is None else info['t0']) - begin) + frame / float(info['fps'])


def grid_sheet(ctx, path, info, frame, trim, marks, style):
    """坐标格子图：那一帧（截图只取裁掉纯色边的正文），缩到不超过 1200 宽、1600 高，每 0.05 一条线、每 0.1 标一个数，
    数是整张原图的比例，直接能写进 --box。放在 .creator/scratch/gfx/（不进时间线）。回 (相对路径, (宽, 高), 遮挡没做满、没过检查时要先说的话)。"""
    import os
    from .common import clean, own_folder
    sw, sh = info['width'], info['height']
    rel = Path(path).relative_to(ctx['work']).as_posix()
    took, path, info, frame, at, _, told = masked_along(ctx['work'], rel, path, info, frame, 1, '画坐标格子')
    try:
        raw = grab(path, info, frame, frame, f'scale={sw}:{sh}', sw * sh * 3)[0]
    except Bad:
        raise Bad('取不出这一帧，画不了坐标格子。换一帧（--frame）再试。') from None
    l, t, r, b = trim
    cw, ch = r - l, b - t
    ml, mt = 58, 34   # 左边、上边留白写刻度；连留白整张不超过 1200 宽、1600 高（MiniMax 模型档限的看图大小），底座给的看图宽度更小就照它（不小于 480）
    side = max(480, min(1200, int(ctx.get('max_width') or 1200)))
    s = min((side - ml - 10) / cw, (side * 4 // 3 - mt - 10) / ch, max(1.0, min(800, side - ml - 10) / cw))
    gw, gh = max(1, round(cw * s)), max(1, round(ch * s))
    sheet = draw.Image.new('RGB', (ml + gw + 10, mt + gh + 10), (255, 255, 255))
    sheet.paste(draw.Image.frombytes('RGB', (sw, sh), raw).crop(trim).resize((gw, gh), draw.Image.LANCZOS), (ml, mt))
    over = draw.Image.new('RGBA', sheet.size, (0, 0, 0, 0))
    d = draw.ImageDraw.Draw(over)
    f = draw.font(ctx['work'], style, 17)
    gx = lambda X: ml + (X - l) * s   # noqa: E731
    gy = lambda Y: mt + (Y - t) * s   # noqa: E731
    for i in range(21):
        v, major = i / 20, i % 2 == 0
        X, Y = v * sw, v * sh
        if l - 0.5 <= X <= r + 0.5:
            x = gx(X)
            d.line([(x, mt), (x, mt + gh)], fill=(0, 150, 255, 210 if major else 120), width=2 if major else 1)
            if major or sw * s / 20 >= 46:
                d.text((x - 16, 8), f'{v:.2f}', font=f, fill=(0, 0, 0, 255))
        if t - 0.5 <= Y <= b + 0.5:
            y = gy(Y)
            d.line([(ml, y), (ml + gw, y)], fill=(0, 150, 255, 210 if major else 120), width=2 if major else 1)
            if major or sh * s / 20 >= 26:
                d.text((6, y - 10), f'{v:.2f}', font=f, fill=(0, 0, 0, 255))
    red = (255, 0, 60, 255)
    for kind, *n in marks:
        if kind == 'box':
            d.rectangle([gx(n[0]), gy(n[1]), gx(n[0] + n[2]), gy(n[1] + n[3])], outline=red, width=3)
        elif kind == 'ellipse':
            d.ellipse([gx(n[0] - n[2]), gy(n[1] - n[3]), gx(n[0] + n[2]), gy(n[1] + n[3])], outline=red, width=3)
        elif kind == 'line':
            d.line([(gx(n[0]), gy(n[1])), (gx(n[2]), gy(n[3]))], fill=red, width=3)
        else:
            d.ellipse([gx(n[0]) - 5, gy(n[1]) - 5, gx(n[0]) + 5, gy(n[1]) + 5], fill=red)
    sheet = draw.Image.alpha_composite(sheet.convert('RGBA'), over).convert('RGB')
    folder = own_folder(ctx['work'], f'{ctx.get("scratch") or ".creator/scratch"}/gfx')
    name = f'网格_{clean(Path(path).stem)[:30]}_第{frame}帧.jpg'
    tmp = folder / (name + '.part')
    sheet.save(tmp, 'JPEG', quality=85)
    os.replace(tmp, folder / name)
    traced.keep(ctx['work'], folder / name, [(took, at if took != rel else shown_at(path, info, frame))], '坐标格子')
    return f'{(ctx.get("scratch") or ".creator/scratch").strip("/")}/gfx/{name}', (sheet.width, sheet.height), told


def luma(hexcolor):
    h = hexcolor.lstrip('#')
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.299 * r + 0.587 * g + 0.114 * b


def margins(path, sw, sh):
    """截图四周的纯色边（四个角颜色一样、差不到 24 的那一圈）：交回正文的 (左, 上, 右, 下)，外面留 0.5% 的边；
    边加起来不到画面的一成、或者看不出四角同色，交回整张。官网截图四周大片黑边，模型写脚本量有效区域。"""
    try:
        im = draw.Image.open(path).convert('RGB')
    except (OSError, ValueError):
        return (0, 0, sw, sh)
    if im.size != (sw, sh):
        return (0, 0, sw, sh)
    small = im.resize((max(1, sw // 4), max(1, sh // 4)))
    px = small.load()
    w4, h4 = small.size
    corners = [px[0, 0], px[w4 - 1, 0], px[0, h4 - 1], px[w4 - 1, h4 - 1]]
    ref = corners[0]
    near = lambda c: max(abs(c[i] - ref[i]) for i in range(3)) < 24   # noqa: E731
    if not all(near(c) for c in corners):
        return (0, 0, sw, sh)
    rows = [y for y in range(h4) if any(not near(px[x, y]) for x in range(0, w4, 2))]
    cols = [x for x in range(w4) if any(not near(px[x, y]) for y in range(0, h4, 2))]
    if not rows or not cols:
        return (0, 0, sw, sh)
    l, t, r, b = cols[0] * 4, rows[0] * 4, min(sw, (cols[-1] + 1) * 4), min(sh, (rows[-1] + 1) * 4)
    padx, pady = round(sw * 0.005), round(sh * 0.005)
    l, t, r, b = max(0, l - padx), max(0, t - pady), min(sw, r + padx), min(sh, b + pady)
    if (r - l) * (b - t) > 0.9 * sw * sh or r - l < sw * 0.1 or b - t < sh * 0.1:
        return (0, 0, sw, sh)
    return (l, t, r, b)
