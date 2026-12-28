"""用 Pillow 画：字、底板、圈、框、箭头。每样东西先画成一层（透明底、不预乘），再一层层叠，所以透明图的边上不会有黑边。
Pillow 是可选的：没装时 need() 照实说少了什么、怎么装。"""
import json
import re
import sys

from .common import Bad, font_file, rgb
from . import words

try:
    from PIL import Image, ImageDraw, ImageFont, PngImagePlugin
except ImportError:   # 没装 Pillow：画图的命令照实说，判新同这类只用 ffmpeg 的照常
    Image = ImageDraw = ImageFont = None

SS = 4   # 圈、箭头、圆角先放大 4 倍画再缩回来，边是平滑的


def need():
    if Image is None:
        raise Bad('这台电脑的 Python 没装 Pillow（画图用的库），图形命令画不了字和图。装上再试：python -m pip install pillow'
                  '（软件自带的 Python 也能这样装）。逐帧演示的新同判定（gfx frames … --table）不用它，照样能做。')


_FONTS = {}


def face(path, bold=False):
    """字体合集（.ttc）里用第几个。苹果自带的多半是合集，头一个常是繁体或者细的：先挑简体，再照要不要粗挑。别的系统照旧用头一个。"""
    if sys.platform != 'darwin' or path.suffix.lower() != '.ttc':
        return 0
    best, most = 0, None
    for i in range(40):
        try:
            family, style = (x or '' for x in ImageFont.truetype(str(path), 12, index=i).getname())
        except OSError:
            break
        heavy = 2 if re.search(r'bold|heavy|black|\bW[6-9]\b', style, re.I) else 1 if re.search('medium', style, re.I) else 0
        plain = 2 if re.fullmatch(r'regular|roman|book|W3', style, re.I) else 1 if not heavy else 0
        score = (bool(re.search(r'(?:^|\s)(?:SC|CN|GB)(?:\s|$)', family)), not family.startswith('.'), heavy if bold else plain)
        if most is None or score > most:
            best, most = i, score
    return best


def font(work, style, px, bold=False):
    key = (style.get('font_bold') if bold and style.get('font_bold') else style.get('font'), bold, int(px))
    if key not in _FONTS:
        path = font_file(work, key[0], bold=bold and not style.get('font_bold'))
        try:
            _FONTS[key] = ImageFont.truetype(str(path), max(4, int(px)), index=face(path, bold))
        except OSError:
            raise Bad(f'字体文件 {path.name} 打不开（不是字体，或者坏了）。换一个字体文件。')
    return _FONTS[key]


def text_size(f, text, stroke=0, spacing=0.25):
    lines = str(text).split('\n')
    asc, desc = f.getmetrics()
    lh = asc + desc
    widths = [f.getlength(line) for line in lines]
    return int(max(widths or [0]) + stroke * 2 + 0.999), int(lh * len(lines) + lh * spacing * (len(lines) - 1) + stroke * 2 + 0.999)


def text_layer(f, text, fill, stroke=0, stroke_fill='#000000', align='left', spacing=0.25):
    """一块字画成透明图（刚好包住字和描边）。描边和字各画成一张遮罩，再按遮罩上色叠起来。"""
    w, h = text_size(f, text, stroke, spacing)
    w, h = max(w, 1), max(h, 1)
    asc, desc = f.getmetrics()
    lh = asc + desc
    out = Image.new('RGBA', (w, h), rgb(fill, 0))
    for layer_color, sw in ([(stroke_fill, stroke)] if stroke > 0 else []) + [(fill, 0)]:
        mask = Image.new('L', (w, h), 0)
        d = ImageDraw.Draw(mask)
        for i, line in enumerate(str(text).split('\n')):
            lw = f.getlength(line)
            x = stroke + ((w - 2 * stroke - lw) / 2 if align == 'center' else (w - 2 * stroke - lw) if align == 'right' else 0)
            y = stroke + i * lh * (1 + spacing)
            d.text((x, y), line, font=f, fill=255, stroke_width=sw, stroke_fill=255 if sw else None)
        paint(out, mask, layer_color)
    return out


def paint(base, mask, hexcolor, alpha=1.0):
    """按遮罩把一个颜色叠到 base 上（不预乘）。"""
    if alpha < 1:
        mask = mask.point(lambda v: int(v * alpha + 0.5))
    layer = Image.new('RGBA', base.size, rgb(hexcolor, 0))
    layer.putalpha(mask)
    base.alpha_composite(layer)


def put(base, layer, x, y):
    """把一层贴到 base 的 (x, y)（左上角，可以在画面外，超出的部分裁掉）。"""
    x, y = int(round(x)), int(round(y))
    l, t = max(0, -x), max(0, -y)
    r, b = min(layer.width, base.width - x), min(layer.height, base.height - y)
    if r <= l or b <= t:
        return
    piece = layer if (l, t, r, b) == (0, 0, layer.width, layer.height) else layer.crop((l, t, r, b))
    base.alpha_composite(piece, (x + l, y + t))


def shape(base, hexcolor, draw_fn, alpha=1.0):
    """画一个形状：draw_fn(d, k) 在放大 k 倍的遮罩上画，缩回来上色叠到 base 上。"""
    big = Image.new('L', (base.width * SS, base.height * SS), 0)
    draw_fn(ImageDraw.Draw(big), SS)
    paint(base, big.resize(base.size, Image.LANCZOS), hexcolor, alpha)


def shape_at(base, box, hexcolor, draw_fn, alpha=1.0):
    """同 shape，但只在 box=(左, 上, 右, 下) 这一块里放大画（快很多）；draw_fn 拿到的坐标原点是这一块的左上角。"""
    l, t, r, b = [int(v) for v in (max(0, box[0]), max(0, box[1]), min(base.width, box[2] + 1), min(base.height, box[3] + 1))]
    if r <= l or b <= t:
        return
    big = Image.new('L', ((r - l) * SS, (b - t) * SS), 0)
    draw_fn(ImageDraw.Draw(big), SS, l, t)
    small = big.resize((r - l, b - t), Image.LANCZOS)
    layer = Image.new('RGBA', (r - l, b - t), rgb(hexcolor, 0))
    if alpha < 1:
        small = small.point(lambda v: int(v * alpha + 0.5))
    layer.putalpha(small)
    base.alpha_composite(layer, (l, t))


def rounded(base, x0, y0, x1, y1, radius, hexcolor, alpha=1.0, width=0):
    """圆角矩形：width=0 是实心，大于 0 是这么粗的边框。"""
    pad = width + 2

    def fn(d, k, ox, oy):
        box = [(x0 - ox) * k, (y0 - oy) * k, (x1 - ox) * k, (y1 - oy) * k]
        if width:
            d.rounded_rectangle(box, radius=radius * k, outline=255, width=max(1, int(width * k)))
        else:
            d.rounded_rectangle(box, radius=radius * k, fill=255)
    shape_at(base, (x0 - pad, y0 - pad, x1 + pad, y1 + pad), hexcolor, fn, alpha)


def ring(base, cx, cy, rx, ry, width, hexcolor, alpha=1.0):
    def fn(d, k, ox, oy):
        d.ellipse([(cx - rx - ox) * k, (cy - ry - oy) * k, (cx + rx - ox) * k, (cy + ry - oy) * k], outline=255, width=max(1, int(width * k)))
    shape_at(base, (cx - rx - width - 2, cy - ry - width - 2, cx + rx + width + 2, cy + ry + width + 2), hexcolor, fn, alpha)


def arrow(base, x0, y0, x1, y1, width, hexcolor, alpha=1.0):
    """从 (x0, y0) 指向 (x1, y1) 的箭头：一根线加一个三角形的头。"""
    import math
    length = math.hypot(x1 - x0, y1 - y0)
    if length < 1:
        return
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    head = min(length * 0.45, width * 4.5)
    bx, by = x1 - ux * head, y1 - uy * head
    px, py = -uy, ux
    tri = [(x1, y1), (bx + px * head * 0.55, by + py * head * 0.55), (bx - px * head * 0.55, by - py * head * 0.55)]
    pad = head + width + 2

    def fn(d, k, ox, oy):
        d.line([((x0 - ox) * k, (y0 - oy) * k), ((bx + ux * width * 0.5 - ox) * k, (by + uy * width * 0.5 - oy) * k)], fill=255, width=max(1, int(width * k)))
        r = width * k / 2
        d.ellipse([(x0 - ox) * k - r, (y0 - oy) * k - r, (x0 - ox) * k + r, (y0 - oy) * k + r], fill=255)
        d.polygon([((x - ox) * k, (y - oy) * k) for x, y in tri], fill=255)
    shape_at(base, (min(x0, x1) - pad, min(y0, y1) - pad, max(x0, x1) + pad, max(y0, y1) + pad), hexcolor, fn, alpha)


def canvas(w, h, hexcolor=None, alpha=0):
    return Image.new('RGBA', (w, h), rgb(hexcolor or '#000000', alpha))


def fill_center(im, w, h, filter_):
    """从等比放大后的居中窗口反算源区域，沿用整图的取整和滤镜。"""
    k = max(w / im.width, h / im.height)
    width, height = max(w, round(im.width * k)), max(h, round(im.height * k))
    x, y = (width - w) // 2, (height - h) // 2
    if (width, height) == im.size:
        return im.crop((x, y, x + w, y + h))
    if width * height <= 2 * w * h:
        return im.resize((width, height), filter_).crop((x, y, x + w, y + h))
    # 直接用 resize(box=...) 时，Pillow 把大坐标存成单精度，透明边缘会差几个色阶。
    # 短边照旧缩放，长边按原图上的采样中心只计算最后保留的行或列。
    vertical = height > h
    src, dst, start, length = (im.height, height, y, h) if vertical else (im.width, width, x, w)
    scale = src / dst
    radius = max(1., scale) * 3
    lo = max(0, int(start * scale - radius))
    hi = min(src, int((start + length) * scale + radius) + 1)
    area = (0, lo, im.width, hi) if vertical else (lo, 0, hi, im.height)
    band = im.crop(area)
    if im.mode == 'RGBA':
        band = band.convert('RGBa')
    if vertical:
        band = band.resize((w, band.height), filter_)
    band = _center_axis(band, vertical, lo, scale, start, length, filter_)
    if not vertical:
        band = band.resize((w, h), filter_)
    return band if im.mode == band.mode else band.convert(im.mode)


def _center_axis(band, vertical, offset, scale, start, length, filter_):
    import math
    try:
        import numpy as np
    except ImportError:
        # 只有 Pillow 时也先裁掉无用部分，把坐标限制在可见区域附近。
        a, b = start * scale - offset, (start + length) * scale - offset
        if vertical:
            return band.resize((band.width, length), filter_, box=(0, a, band.width, b))
        return band.resize((length, band.height), filter_, box=(a, 0, b, band.height))

    def weight(t):
        t = abs(t)
        if filter_ == Image.BICUBIC:
            if t < 1:
                return ((1.5 * t - 2.5) * t) * t + 1
            return ((-.5 * t + 2.5) * t - 4) * t + 2 if t < 2 else 0
        if not t or t >= 3:
            return 1. if not t else 0.
        angle = math.pi * t
        return math.sin(angle) / angle * (math.sin(angle / 3) / (angle / 3))

    pixels = np.asarray(band)
    if not vertical:
        pixels = pixels.swapaxes(0, 1)
    result = np.empty((length, *pixels.shape[1:]), dtype=np.uint8)
    # Pillow 的八位通道按 22 位小数取整。保留预乘颜色，最后一步才还原透明度。
    unit = 1 << 22
    span = max(scale, 1.)
    for j in range(length):
        center = (start + j + .5) * scale
        a = max(offset, int(center - 3 * span + .5))
        b = min(offset + len(pixels), int(center + 3 * span + .5))
        weights = [weight((i + .5 - center) / span) for i in range(a, b)]
        total = sum(weights)
        coeff = np.array([round(v * unit / total) for v in weights], dtype=np.int32)
        sums = np.einsum('i,ijk->jk', coeff, pixels[a-offset:b-offset], dtype=np.int32)
        result[j] = np.clip((sums + unit // 2) >> 22, 0, 255)
    if not vertical:
        result = result.swapaxes(0, 1)
    return Image.frombytes(band.mode, (result.shape[1], result.shape[0]), result.tobytes())


def background(work, w, h, bg, style):
    """卡片的底：'透明'、#颜色、或项目里的一张图（撑满画布、居中裁掉多的）。回 (RGBA 图, 说明)。"""
    from .common import inside, color
    if bg in ('透明', 'none', 'transparent'):
        return canvas(w, h), '透明底'
    if not bg:
        return canvas(w, h, style['background'], 255), f'纯色底 {style["background"]}'
    if bg.startswith('#') or (len(bg) == 6 and all(c in '0123456789abcdefABCDEF' for c in bg)):   # 不写 # 也认（PowerShell 里 # 起头是注释）
        return canvas(w, h, color(bg, '--bg'), 255), f'纯色底 {color(bg)}'
    norm, path = inside(work, bg, what='底图')
    try:
        im = Image.open(path)
        im.load()
    except OSError:
        raise Bad(f'{norm} 打不开，不像一张图片。底图要是 png、jpg 这类图片；视频上的半透明卡用 --bg 透明，再把卡叠在视频上面。')
    im = im.convert('RGBA')
    return fill_center(im, w, h, Image.LANCZOS), f'底图 {norm}'


def wrap(f, text, max_w):
    """按宽度断行：中日韩文字一个字一断，英文按词断；原文里的换行照留（和剪辑页文字的断法一样）。"""
    import re
    out = []
    for para in str(text).split('\n'):
        tokens = re.findall(r"[A-Za-z0-9'’\-.,!?;:]+\s*|\s+|.", para) or ['']
        line = ''
        for tok in tokens:
            nxt = line + tok
            if line and f.getlength(nxt.rstrip()) > max_w:
                out.append(line.rstrip())
                line = tok.lstrip()
            else:
                line = nxt
        out.append(line.rstrip())
    return '\n'.join(out)


def wrap_soft(f, text, max_w):
    """按宽度断行，但先在空格、「·」「，」「、」「|」这些地方断，整块放不下才一个字一个字断（画进图里的字用；
    比如「周末市集 · 下午两点开门」按字断会把「·」后面的词拆到两行）。
    这样断出来要是一个字一个字断过、末行只剩两三个字、或者标点落到了行首，整段交给 balanced() 重新排。"""
    out = []
    for para in str(text).split('\n'):
        if f.getlength(para) <= max_w:
            out.append(para)
            continue
        pieces = [p for p in re.split(r'(?<=[\s·・|｜，,、；;：:])', para) if p]
        lines, line, by_char = [], '', False
        for piece in pieces:
            nxt = line + piece
            if line and f.getlength(nxt.rstrip()) > max_w:
                lines.append(line.rstrip())
                line = piece.lstrip()
            else:
                line = nxt
            if f.getlength(line.rstrip()) > max_w:   # 一段里没有能断的地方，退回一个字一个字断
                parts = wrap(f, line.rstrip(), max_w).split('\n')
                lines.extend(parts[:-1])
                line = parts[-1]
                by_char = True
        lines.append(line.rstrip())
        # 空格也可能在书名或外文机构名内部。
        split_group = any(' ' in part.strip() and not any(part.strip() in row for row in lines)
                          for part in words.atoms(para, f.getlength, max_w))
        if split_group or by_char or _seen(lines[-1]) <= 3 or any(x[:1] in _NO_START for x in lines[1:]):
            lines = balanced(f, para, max_w)
        out.extend(lines)
    return '\n'.join(out)


# 中文断行的讲究。
# 优先按系统分词，不支持分词时也用虚词估计词边界：「的」「地」「了」「吗」这类字后面断最顺、前面断别扭；「在」「把」「和」「会」这类介词、连词、
# 副词前面断才顺，介词后面断别扭（「从 / 零开始」）。标点不放行首，前引号、前括号不放行尾；末行不只剩两三个字。
_NO_START = set('，。、；：？！）」』》】〉’”…—·・%,.;:?!)')
_NO_END = set('（「『《【〈‘“(')
_SOFT_AFTER = set('，。、；：？！）」』》】〉’”·・|｜,;:?!)')
_AFTER = set('的地得了着过吗呢吧啊呀嘛们是')
_BEFORE = set('在把被让给从向对跟和与及或而但却就也都还又会')
_NOT_AFTER = set('把被让给从向对跟')


def _seen(text):
    """看得见的字有几个（标点、空格不算）。"""
    return sum(1 for c in text if c.isalnum())


def _break_cost(prev, nxt):
    """在 prev 和 nxt 两块之间断行有多别扭：0 最顺，上万是不该断（标点放行首、前引号放行尾）。"""
    if nxt[0] in _NO_START or prev[-1] in _NO_END:
        return 10000
    if not prev.strip() or prev[-1] in _SOFT_AFTER:
        return 0
    if nxt[0] in _AFTER - {'是'}:
        return 60
    if prev[-1] in _AFTER or nxt[0] in _BEFORE:
        return 10
    return 45 if prev[-1] in _NOT_AFTER else 30


def balanced(f, text, max_w):
    """一段字按宽度断成尽量少的行；行数一样时挑断点最顺的：中文词少从中间断开，标点不放行首，末行不只剩两三个字，
    前面的行尽量排满。英文词、数字整个不拆，一个词本身比一行还宽就让它单独一行。回断好的各行。"""
    atoms = words.atoms(text, f.getlength, max_w)
    em = f.getlength('中') or 1.0
    n = len(atoms)
    best = [(0, 0.0, 0)] + [None] * n   # best[j]：前 j 块最好的断法（行数, 别扭分, 上一个断点）
    for j in range(1, n + 1):
        for i in range(j - 1, -1, -1):
            if best[i] is None:
                continue
            seg = ''.join(atoms[i:j]).strip()
            if not seg and i:
                continue
            w = f.getlength(seg)
            if w > max_w and j - i > 1:
                break
            if j < n:   # 前面的行留白越多越别扭，只有一个字的更别扭
                fit = (max(0.0, max_w - w) / em) ** 2 / 4 + (100 if _seen(seg) <= 1 else 0)
            else:   # 末行不管满不满，只是不该只剩两三个字
                fit = 0 if not i else 200 if _seen(seg) <= 2 else 15 if _seen(seg) == 3 else 0
            cost = best[i][1] + (_break_cost(atoms[i - 1], atoms[i]) if i else 0) + fit
            cand = (best[i][0] + 1, cost, i)
            if best[j] is None or cand[:2] < best[j][:2]:
                best[j] = cand
    lines, j = [], n
    while j > 0:
        i = best[j][2]
        lines.append(''.join(atoms[i:j]).strip())
        j = i
    return lines[::-1] or ['']


def family(work, style):
    """样式里的字体在时间线文字片段里该写的字体名（字体自己带的名字）；默认黑体回空（剪辑页和导出默认也是它）。"""
    if not style.get('font'):
        return ''
    try:
        return font(work, style, 40).getname()[0] or ''
    except (Bad, OSError, AttributeError):
        return ''


def save_png(im, path, lettering=()):
    # 只记画出来的文字及其像素框，不带图源、路径或尚未揭示的内容。
    meta = None
    if lettering:
        meta = PngImagePlugin.PngInfo()
        meta.add_itxt('creator.lettering', json.dumps(lettering, ensure_ascii=False))
    tmp = path.with_name(path.stem + '.part.png')
    im.save(tmp, 'PNG', optimize=False, compress_level=6, pnginfo=meta)
    import os
    os.replace(tmp, path)
