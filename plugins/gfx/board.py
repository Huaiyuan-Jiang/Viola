"""gfx board：图片卡。把一到六张图（官方公告截图、人物照、作品海报、标志）摆进画面的安全区，做成一张整屏的 PNG。
竖屏照片的默认版式：深蓝渐变底，图摆在画面高 45% 处、左右留 60 像素，下面留给字幕；横屏下沿留出字幕带。
原来模型自己写脚本把图放到 9:16 卡上，卡都贴着上边放，成片下面四成是空的深色底。"""
import argparse
import re
import statistics
import uuid
from . import find
from pathlib import Path

from . import draw
from .card import canvas_size, gradient, tall, unit
from .common import Bad, arg_error, color, inside, load_style, out_path
from .mark import STILL, margins

USAGE = ('gfx board 图 [图 …最多 6 张] [--layout auto|stack|row|grid] [--bg 渐变|模糊|颜色如1d2f9c] [--caption "图下面一行说明字"] '
         '[--ep 集名|--size 1080x1920] [--name 文件名] [--style 样式.json]')
GAP = 28          # 图和图之间（1080 高时的像素，按画面大小放大缩小）


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(arg_error(message, USAGE))


def parser():
    p = Parser(prog='gfx board', add_help=False, allow_abbrev=False)
    p.add_argument('pictures', nargs='+')
    p.add_argument('--layout', default='auto', choices=['auto', 'stack', 'row', 'grid'])
    p.add_argument('--bg', default='')
    p.add_argument('--caption', default='')
    p.add_argument('--ep', default='')
    p.add_argument('--size', default='')
    p.add_argument('--name', default='')
    p.add_argument('--style', default='')
    p.add_argument('--min-px', type=int)
    p.add_argument('--subtitle-top', type=float)
    return p


def arrange(sizes, layout, bw, bh, gap):
    """在 bw×bh 的框里摆 sizes 这几张图：回 [(x, y, w, h)]（相对框左上角）和总宽高。按 stack（一列）、row（一行）、grid（两列）里
    图加起来最大的那种摆，或照 layout 指定的。"""
    def plan(kind):
        n = len(sizes)
        cols = {'stack': 1, 'row': n, 'grid': 2 if n > 1 else 1}[kind]
        rows = (n + cols - 1) // cols
        cells = [sizes[i:i + cols] for i in range(0, n, cols)]
        # 一行里的图等高并排，各行等宽：先算每行在高 1 时有多宽，再统一缩放
        widths = [sum(w / h for w, h in row) for row in cells]
        scale = min((bw - gap * (len(row) - 1)) / wid for row, wid in zip(cells, widths))   # 每行塞满框宽时的行高
        total_h = scale * rows + gap * (rows - 1)
        if total_h > bh:
            scale = (bh - gap * (rows - 1)) / rows
        out, y = [], 0.0
        for row in cells:
            row_w = sum(w / h * scale for w, h in row) + gap * (len(row) - 1)
            x = (bw - row_w) / 2
            for w, h in row:
                out.append((x, y, w / h * scale, scale))
                x += w / h * scale + gap
            y += scale + gap
        return out, (max(r[0] + r[2] for r in out) - min(r[0] for r in out), y - gap)
    kinds = [layout] if layout != 'auto' else ['stack', 'row', 'grid']
    best = max((plan(k) + (k,) for k in kinds), key=lambda p: sum(r[2] * r[3] for r in p[0]))
    return best


def dark_cutout(im):
    """透明底（至少一成像素是透明的）、不透明的部分平均很暗的图，比如黑色、深褐色的标志。"""
    alpha = im.getchannel('A')
    small = im.resize((max(1, im.width // 4), max(1, im.height // 4)))
    a = list(small.getchannel('A').getdata())
    if not a or sum(1 for v in a if v < 30) < len(a) * 0.1 or alpha.getextrema()[1] < 30:
        return False
    lum = [l for l, v in zip(small.convert('L').getdata(), a) if v > 128]
    return bool(lum) and sum(lum) / len(lum) < 80


def reading(work, rel, region, scale, limit, bw, bh, W, H):
    """量裁后仍可见的识别框，不拿截图宽度冒充字高。"""
    _, path = inside(work, rel)
    with draw.Image.open(path) as original:
        size = dict(width=original.width, height=original.height)
    try:
        data = find.read(work, rel, path, size, 0)
    except (Bad, OSError) as exc:
        return f'{rel} 正文字高未核，{exc}。请打开原图对照。'
    l,t,r,b = region
    rows = []
    for number, line in enumerate(data['lines'],1):
        words = [v for v in line['words'] if v['h'] > 0 and v['text'].strip()
                 and l <= v['x'] < r and t <= v['y'] < b]
        if words:
            rows.append((statistics.median(w['h'] for w in words), number, line['text'], find.span(words)))
    if not rows:
        return f'{rel} 正文字高未核，没认出文字。请放大原图检查。'
    low = min(rows, key=lambda row:row[0])
    typical = statistics.median(row[0] for row in rows)
    detail = f'{rel} 正文字高估计中位 {typical*scale:.1f} px，最小行 {low[0]*scale:.1f} px，要求至少 {limit} px。'
    small = [f'第 {i} 行「{text[:48]}」{height*scale:.1f} px' for height,i,text,_ in rows if height*scale < limit]
    if not small:
        return detail + '已识别行达到要求。'
    # 只裁一个示例，保留原图。宽行分列阅读，不能拿局部当全文。
    x,y,w,h = low[3]
    k = limit / low[0]
    cw, ch = min(r-l,max(1,int(bw/k))), min(b-t,max(1,int(bh/k)))
    left = min(r-cw,max(l,int(x)-8))
    top = min(b-ch,max(t,int(y+h/2-ch/2)))
    dst = find.own_folder(work, '.creator/scratch/gfx/放大') / (uuid.uuid4().hex+'.png')
    with draw.Image.open(path) as original:
        original.crop((left,top,left+cw,top+ch)).save(dst)
    name = dst.relative_to(Path(work).resolve()).as_posix()
    return detail + '字太小：' + '；'.join(small) + f'。局部放大候选只含部分原文，请核对断句并分页。试用 gfx board {name} --size {W}x{H} --min-px {limit}。'


def run(args, ctx):
    a = parser().parse_args(args)
    if len(a.pictures) > 6:
        raise Bad(f'一张卡最多 6 张图，你给了 {len(a.pictures)} 张；分成两张卡。')
    draw.need()
    try:
        from PIL import ImageEnhance, ImageFilter
    except ImportError:
        raise Bad('这台电脑的 Python 没装 Pillow（画图用的库），图片卡做不了。装上再试：python -m pip install pillow。') from None
    work = ctx['work']
    style, style_note = load_style(work, a.style)
    pics, regions = [], []
    for given in a.pictures:
        rel, path = inside(work, given, what='图')
        if Path(rel).suffix.lower() not in STILL:
            raise Bad(f'{rel} 不是图片。视频里的一帧先 look frames 取出来，或者用 gfx mark 素材 --frame 帧 --bake --grid。')
        try:
            im = draw.Image.open(path)
            im.load()
        except (OSError, ValueError):
            raise Bad(f'{rel} 打不开，不像一张图片。') from None
        im = im.convert('RGBA')
        trim = margins(path, im.width, im.height)
        corner = im.convert('L').getpixel((0, 0))
        cut = trim != (0, 0, im.width, im.height) and corner < 50 and im.getpixel((0, 0))[3] > 200   # 透明底的角不是黑边
        regions.append(trim if cut else (0,0,im.width,im.height))
        if cut:   # 截图四周的黑边裁掉（和 gfx mark 一样）；浅色边的海报、横幅不裁，不然几张并排宽窄不一
            im = im.crop(trim)
        pics.append((rel, im, cut))
    W, H, size_note = canvas_size(work, a)
    u = unit(W, H, style)
    upright = tall(W, H)
    limit = a.min_px if a.min_px is not None else max(1, round(min(W,H)*.03))
    boundary = a.subtitle_top if a.subtitle_top is not None else (.70 if upright else .83)
    if not 1 <= limit <= min(W,H) or not 0 < boundary <= 1:
        raise Bad(f'--min-px {limit} 要在 1 到 {min(W,H)} 之间，--subtitle-top {boundary} 要大于 0 且不超过 1。例：--min-px 24 --subtitle-top 0.7。')
    bg = a.bg.strip()
    if bg in ('', '渐变', 'gradient'):
        base, bg_note = (gradient(W, H, '#1d2f9c', '#14113f'), '深蓝渐变底（竖屏默认版式）') if upright else (draw.canvas(W, H, style['background'], 255), f'纯色底 {style["background"]}')
    elif bg in ('模糊', 'blur'):
        first = pics[0][1].convert('RGB')
        k = max(W / first.width, H / first.height)
        bed = first.resize((max(W, round(first.width * k)), max(H, round(first.height * k))))
        bed = bed.crop(((bed.width - W) // 2, (bed.height - H) // 2, (bed.width - W) // 2 + W, (bed.height - H) // 2 + H))
        base = ImageEnhance.Brightness(bed.filter(ImageFilter.GaussianBlur(max(8, W / 27)))).enhance(0.55).convert('RGBA')
        bg_note = f'第一张图 {pics[0][0]} 放大模糊压暗当底'
    else:
        base, bg_note = draw.canvas(W, H, color(bg, '--bg'), 255), f'纯色底 {color(bg)}'
    gap = GAP * u
    cap = None
    if a.caption.strip():
        f = draw.font(work, style, 50 * u, bold=True)
        words = draw.wrap_soft(f, a.caption.replace('\\n', '\n'), W * (0.70 if upright else 0.84))
        cap = draw.text_layer(f, words, style['text'], align='center', spacing=0.3,
                              stroke=max(2, round(50 * u / 16)), stroke_fill='#000000')
    # 安全区：竖屏左右各 60 像素、高最多占画面 44%，整块（连说明字）的中心在画面高 45% 处；横屏左右各 7%、上 6%，下沿 17% 留给字幕
    if upright:
        side = 60 * W / 1080
        bw, bh, mid = W - 2 * side, H * 0.44 - (cap.height + gap if cap else 0), H * 0.45
    else:
        bw, bh, mid = W * 0.86, H * 0.74 - (cap.height + gap if cap else 0), H * 0.44
    if bh < H * 0.15:   # 说明字太长、占了大半个安全区，图要被缩成一两个像素，别照样说做好了
        raise Bad('--caption 太长了，折行以后占了大半个安全区，图只剩不到画面高 15% 的地方。说明字写短一点（一两行），长的话放进字幕或 gfx card。')
    rects, (tw, th), kind = arrange([(im.width, im.height) for _, im, _ in pics], a.layout, bw, bh, gap)
    block_h = th + (gap + cap.height if cap else 0)
    ox, oy = (W - bw) / 2, mid - block_h / 2
    spots = []
    plated = []
    for (rel, im, _), (x, y, w, h) in zip(pics, rects):
        x0, y0, w, h = round(ox + x), round(oy + y), max(1, round(w)), max(1, round(h))
        under = base.crop((max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h))).convert('L').resize((16, 16))
        shade = draw.canvas(W, H)
        draw.rounded(shade, x0 + 6 * u, y0 + 14 * u, x0 + w + 6 * u, y0 + h + 14 * u, 10 * u, '#000000', 0.55)
        base.alpha_composite(shade.filter(ImageFilter.GaussianBlur(max(4, 16 * u))))
        if dark_cutout(im) and sum(under.getdata()) / 256 < 100:   # 深色的透明底标志直接放在深色底上，字母和底融在一起
            pad = 28 * u
            draw.rounded(base, x0 - pad, y0 - pad, x0 + w + pad, y0 + h + pad, 18 * u, '#f3f4f6', 1.0)
            plated.append(rel)
        base.alpha_composite(im.resize((w, h), draw.Image.LANCZOS), (x0, y0))
        spots.append((rel, x0, y0, x0 + w, y0 + h, w / im.width))
    if cap:
        draw.put(base, cap, (W - cap.width) / 2, oy + th + gap)
    stem = a.name or '图片卡_' + re.sub(r'[\s_]+', '', '+'.join(Path(r).stem for r, _, _ in pics))[:24]
    out_rel, out_abs = out_path(work, stem, '.png')
    lettering = []
    if cap:
        x, y = round((W - cap.width) / 2), round(oy + th + gap)
        lettering.append([words, f.size, x, y, x + cap.width, y + cap.height])
    draw.save_png(base, out_abs, lettering)
    ctx['emit']('made', what='图片卡', file=out_rel)
    names = {'stack': '一列上下排', 'row': '一行左右排', 'grid': '两列排'}
    lines = [f'做好了图片卡：{out_rel}（{W}×{H} 的 PNG，{len(pics)} 张图{names[kind]}，{bg_note}）。{size_note}。{style_note}。',
             '- 每张图在画面上（像素）：' + '；'.join(f'{r} 在 x {l} 到 {rr}、y {t} 到 {b}（缩放 {k:.2f}）' for r, l, t, rr, b, k in spots) + '。']
    small = [r for r, l, t, rr, b, k in spots if (rr - l) < W * 0.3 and (b - t) < H * 0.12]
    if small:
        lines.append(f'- {"、".join(small)} 放得很小，手机上看不清；图多就拆成两张卡，或者 --layout 换一种排法。')
    if any(cut for _, _, cut in pics):
        lines.append('- 截图四周的黑边裁掉了，只放正文。')
    if plated:
        lines.append(f'- {"、".join(plated)} 是透明底、颜色很深（像深色标志），直接放在深色底上看不清，垫了一块浅灰圆角底板。')
    bottom = max([b for _,_,_,_,b,_ in spots] + [y[5] for y in lettering])
    top = round(H*boundary)
    if bottom > top:
        lines.append(f'压住字幕区 {bottom-top} px，字幕区从第 {top} 像素开始。请缩短说明或分图。')
    else:
        lines.append(f'已避开预留字幕区（从第 {top} 像素开始），间隔 {top-bottom} px。实际字幕位置请用 look layout 集名 核对。')
    if upright or a.min_px is not None:
        for (rel,x,y,right,b,_), region in zip(spots,regions):
            lines.append(reading(work,rel,region,(b-y)/(region[3]-region[1]),limit,bw,bh,W,H))
    if upright:
        lines.append(f'- 竖屏：整块的中心在画面高 45% 处（第 {round(H * 0.45)} 像素），最下到第 {round(oy + block_h)} 像素。')
    lines += [f'- 放进时间线：cut add 集名 {out_rel} --at 秒 --dur 秒（整屏不透明，放主轨）；要慢慢推近，放完整条轨 cut motion 集名 --track v1 --style push --zoom 1.04。',
              '- 几张卡用同一个 --bg（默认就是同一套渐变底），整条片子的样子才统一；图要换就重跑这条命令（另存新文件，不盖旧的）。']
    return '\n'.join(lines), 0
