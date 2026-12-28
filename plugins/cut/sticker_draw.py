"""贴纸库的画法。每一张都是这里用 Pillow 一笔一笔画的（不用别家的贴纸、表情字体的字形和图库），
用到时才画进项目（素材/贴纸/名字.png，512×512 透明底），仓库里不放图片文件。
统一的贴纸样子：粗深色描边的扁平图形，外面一圈白边和一点投影，叠在什么画面上都看得清。
Pillow 是可选的：缺了时 sticker 命令照实说画不了。"""
import math
import os
import sys
from pathlib import Path

Image = ImageDraw = ImageFilter = ImageFont = None
_TRIED = False


def _pil():
    """用到时才 import Pillow（cut 每条命令都会 import 这个文件，不画贴纸时不拖慢）。"""
    global Image, ImageDraw, ImageFilter, ImageFont, _TRIED
    if not _TRIED:
        _TRIED = True
        try:
            from PIL import Image, ImageDraw, ImageFilter, ImageFont
        except ImportError:
            pass
    return Image is not None

S = 1024          # 先画 1024 再缩到 512，边缘平滑
OUT = 512
INK = (52, 34, 24, 255)
YEL = (255, 206, 60, 255)
RED = (235, 52, 60, 255)
WHITE = (255, 255, 255, 255)
GOLD = (255, 196, 46, 255)


def ok():
    return _pil()


_FONT_CACHE = {}


def _mac_font(size, kind):
    """苹果自带的：粗的用冬青黑体 W6，楷体不一定装了，没有就用宋体的粗体。合集里照名字挑简体、粗的那一个。"""
    top = Path('/System/Library/Fonts')
    paths = {'kai': [*sorted(Path('/System/Library/AssetsV2').glob('com_apple_MobileAsset_Font*/*/AssetData/Kaiti.ttc')), top / 'Supplemental/Songti.ttc'],
             'impact': [top / 'Supplemental/Impact.ttf']}.get(kind, [])
    for p in (*paths, top / 'Hiragino Sans GB.ttc', top / 'STHeiti Medium.ttc'):
        best = None
        for i in range(40 if p.suffix == '.ttc' else 1):
            try:
                f = ImageFont.truetype(str(p), size, index=i)
            except OSError:
                break
            family, style = (x or '' for x in f.getname())
            score = ((' SC' in family or ' GB' in family) and family[:1] != '.', any(x in style for x in ('Bold', 'Black', 'W6', 'Medium')))
            if best is None or score > best[0]:
                best = score, f
        if best:
            return best[1]
    return None


def font(size, kind='bold'):
    """系统自带的中文粗黑体（只读系统字体文件夹）；找不到就用 Pillow 自带的点阵字。"""
    _pil()
    key = (size, kind)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    names = {'bold': ('msyhbd.ttc', 'msyh.ttc', 'simhei.ttf', 'Deng.ttf'), 'kai': ('simkai.ttf', 'STKAITI.TTF', 'msyhbd.ttc'),
             'impact': ('impact.ttf', 'arialbd.ttf', 'msyhbd.ttc')}[kind]
    win = os.environ.get('WINDIR') or os.environ.get('SystemRoot') or ''   # 系统字体在 Windows 文件夹的 Fonts 里；找不到就用 Pillow 自带的字
    folder = Path(win) / 'Fonts' if win else None
    for n in (names if folder else ()):
        p = folder / n
        if p.is_file():
            try:
                f = ImageFont.truetype(str(p), size)
                _FONT_CACHE[key] = f
                return f
            except OSError:
                continue
    f = _mac_font(size, kind) if sys.platform == 'darwin' else None
    f = f or ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


def canvas():
    im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    return im, ImageDraw.Draw(im)


def finish(im, border=26, shadow=True):
    """白边加投影，缩到 512。先把画的东西缩到八成放在正中，四周留出白边和投影的地方，不被裁掉。"""
    box = im.split()[3].getbbox() or (0, 0, S, S)
    part = im.crop(box)
    k = min(S * 0.82 / part.width, S * 0.82 / part.height)
    part = part.resize((max(1, round(part.width * k)), max(1, round(part.height * k))), Image.LANCZOS)
    im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    im.alpha_composite(part, ((S - part.width) // 2, (S - part.height) // 2))
    a = im.split()[3]
    grown = a.filter(ImageFilter.GaussianBlur(border * 0.7)).point(lambda v: 255 if v > 24 else v * 10)   # 模糊再卡阈值：往外长一圈 border 宽的边
    grown = grown.filter(ImageFilter.GaussianBlur(1.5))
    out = Image.new('RGBA', im.size, (0, 0, 0, 0))
    if shadow:
        sh = grown.filter(ImageFilter.GaussianBlur(14)).point(lambda v: v * 0.35)
        layer = Image.new('RGBA', im.size, (0, 0, 0, 0))
        layer.putalpha(sh)
        out.alpha_composite(layer, (10, 16))
    white = Image.new('RGBA', im.size, WHITE)
    white.putalpha(grown)
    out.alpha_composite(white)
    out.alpha_composite(im)
    return out.resize((OUT, OUT), Image.LANCZOS)


def poly_star(cx, cy, r1, r2, n, rot=-90):
    pts = []
    for i in range(n * 2):
        r = r1 if i % 2 == 0 else r2
        a = math.radians(rot + i * 180 / n)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def heart_pts(cx, cy, size, n=120):
    pts = []
    for i in range(n):
        t = 2 * math.pi * i / n
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        pts.append((cx + x * size / 32, cy - y * size / 32))
    return pts


def text_center(d, xy, text, f, fill, stroke=0, stroke_fill=INK):
    d.text(xy, text, font=f, fill=fill, anchor='mm', stroke_width=stroke, stroke_fill=stroke_fill)


def fit_font(text, width, start=420, kind='bold'):
    size = start
    while size > 40:
        f = font(size, kind)
        box = f.getbbox(text)
        if box[2] - box[0] <= width:
            return f
        size -= 12
    return font(40, kind)


# ---------- 表情 ----------

def face(eyes='dot', mouth='smile', extra=(), color=YEL):
    im, d = canvas()
    c, r = S / 2, 400
    d.ellipse([c - r, c - r, c + r, c + r], fill=color, outline=INK, width=26)
    d.ellipse([c - r * 0.62, c - r * 0.82, c - r * 0.1, c - r * 0.45], fill=(255, 255, 255, 90))
    ex, ey = 150, c - 70
    for side in (-1, 1):
        x = c + side * ex
        if eyes == 'dot':
            d.ellipse([x - 38, ey - 55, x + 38, ey + 55], fill=INK)
        elif eyes == 'happy':
            d.arc([x - 70, ey - 40, x + 70, ey + 80], 200, 340, fill=INK, width=30)
        elif eyes == 'laugh':
            d.line([(x - 60 * side, ey - 50), (x + 50 * side, ey), (x - 60 * side, ey + 50)], fill=INK, width=32, joint='curve')
        elif eyes == 'heart':
            d.polygon(heart_pts(x, ey, 190), fill=RED, outline=INK)
        elif eyes == 'wide':
            d.ellipse([x - 80, ey - 95, x + 80, ey + 95], fill=WHITE, outline=INK, width=16)
            d.ellipse([x - 32, ey - 30, x + 32, ey + 40], fill=INK)
        elif eyes == 'wink':
            if side < 0:
                d.ellipse([x - 38, ey - 55, x + 38, ey + 55], fill=INK)
            else:
                d.arc([x - 70, ey - 40, x + 70, ey + 80], 200, 340, fill=INK, width=30)
        elif eyes == 'x':
            d.line([(x - 50, ey - 50), (x + 50, ey + 50)], fill=INK, width=30)
            d.line([(x - 50, ey + 50), (x + 50, ey - 50)], fill=INK, width=30)
        elif eyes == 'sleepy':
            d.arc([x - 70, ey - 80, x + 70, ey + 40], 20, 160, fill=INK, width=28)
        elif eyes == 'angry':
            d.ellipse([x - 36, ey - 30, x + 36, ey + 60], fill=INK)
            d.line([(x - 80 * side, ey - 110), (x + 60 * side, ey - 40)], fill=INK, width=30)
        elif eyes == 'flat':
            d.line([(x - 60, ey), (x + 60, ey)], fill=INK, width=30)
        elif eyes == 'spiral':
            for k in range(3):
                rr = 25 + k * 25
                d.arc([x - rr, ey - rr, x + rr, ey + rr], k * 90, k * 90 + 300, fill=INK, width=14)
    if eyes == 'shades':
        d.rounded_rectangle([c - 300, ey - 80, c - 40, ey + 70], 50, fill=INK)
        d.rounded_rectangle([c + 40, ey - 80, c + 300, ey + 70], 50, fill=INK)
        d.line([(c - 60, ey - 40), (c + 60, ey - 40)], fill=INK, width=26)
        d.line([(c - 250, ey - 45), (c - 160, ey - 45)], fill=(255, 255, 255, 160), width=18)
    my = c + 150
    if mouth == 'smile':
        d.arc([c - 190, my - 170, c + 190, my + 90], 20, 160, fill=INK, width=30)
    elif mouth == 'open':
        d.chord([c - 210, my - 140, c + 210, my + 170], 0, 180, fill=(140, 30, 40, 255), outline=INK, width=26)
        d.chord([c - 110, my + 40, c + 110, my + 170], 180, 360, fill=(255, 110, 120, 255))
    elif mouth == 'o':
        d.ellipse([c - 70, my - 60, c + 70, my + 110], fill=(140, 30, 40, 255), outline=INK, width=22)
    elif mouth == 'frown':
        d.arc([c - 150, my, c + 150, my + 200], 200, 340, fill=INK, width=30)
    elif mouth == 'flat':
        d.line([(c - 120, my + 40), (c + 120, my + 40)], fill=INK, width=30)
    elif mouth == 'wavy':
        pts = [(c - 150 + i * 10, my + 40 + 22 * math.sin(i / 2.2)) for i in range(31)]
        d.line(pts, fill=INK, width=24, joint='curve')
    elif mouth == 'cry':
        d.chord([c - 170, my - 10, c + 170, my + 230], 180, 360, fill=(140, 30, 40, 255), outline=INK, width=26)
    elif mouth == 'smirk':
        d.arc([c - 60, my - 100, c + 220, my + 80], 30, 140, fill=INK, width=28)
    for e in extra:
        if e == 'tears':
            for side in (-1, 1):
                x = c + side * 260
                d.polygon([(x, ey + 40), (x - 60 * side, ey + 260), (x + 30 * side, ey + 300)], fill=(90, 180, 255, 255))
                d.ellipse([x - 75, ey + 200, x + 75, ey + 340], fill=(90, 180, 255, 255), outline=INK, width=12)
        elif e == 'stream':
            for side in (-1, 1):
                x = c + side * ex
                d.rectangle([x - 34, ey + 50, x + 34, c + 380], fill=(90, 180, 255, 255))
        elif e == 'sweat':
            d.polygon([(c + 300, c - 330), (c + 250, c - 200), (c + 350, c - 200)], fill=(110, 190, 255, 255))
            d.ellipse([c + 245, c - 250, c + 355, c - 140], fill=(110, 190, 255, 255), outline=INK, width=12)
        elif e == 'blush':
            for side in (-1, 1):
                x = c + side * 250
                d.ellipse([x - 75, c + 40, x + 75, c + 110], fill=(255, 120, 140, 170))
        elif e == 'vein':
            x, y = c + 260, c - 280
            for a in (0, 90, 180, 270):
                ax, ay = math.cos(math.radians(a + 45)), math.sin(math.radians(a + 45))
                d.line([(x + ax * 20, y + ay * 20), (x + ax * 80, y + ay * 80)], fill=RED, width=30)
        elif e == 'zzz':
            f = font(150)
            d.text((c + 220, c - 420), 'Z', font=f, fill=(90, 110, 255, 255), stroke_width=8, stroke_fill=WHITE)
            d.text((c + 330, c - 520), 'z', font=font(110), fill=(90, 110, 255, 255), stroke_width=8, stroke_fill=WHITE)
        elif e == 'question':
            text_center(d, (c + 320, c - 300), '?', font(260), (90, 110, 255, 255), 10, WHITE)
    return im


# ---------- 箭头 ----------

def arrow(angle=0, color=RED, style='bold'):
    im, d = canvas()
    c = S / 2
    if style == 'curve':
        box = [c - 330, c - 260, c + 330, c + 400]
        d.arc(box, 200, 330, fill=INK, width=110)
        d.arc(box, 200, 330, fill=color, width=70)
        a = math.radians(330)
        ex, ey = c + 330 * math.cos(a), c + 70 + 330 * math.sin(a)
        tang = a + math.pi / 2
        head = [(ex + 150 * math.cos(tang), ey + 150 * math.sin(tang)), (ex + 110 * math.cos(tang + 2.3), ey + 110 * math.sin(tang + 2.3)),
                (ex + 110 * math.cos(tang - 2.3), ey + 110 * math.sin(tang - 2.3))]
        d.polygon(head, fill=color, outline=INK, width=20)
        return im
    if style == 'hand':
        pts = [(c - 380 + i * 25, c + 90 * math.sin(i / 6.0) + (8 if i % 3 else -8)) for i in range(30)]
        d.line(pts, fill=color, width=46, joint='curve')
        ex, ey = pts[-1]
        d.line([(ex - 150, ey - 120), (ex + 10, ey), (ex - 160, ey + 110)], fill=color, width=46, joint='curve')
        return im
    if style == 'dashed':
        for i in range(6):
            x = c - 400 + i * 110
            d.rounded_rectangle([x, c - 30, x + 70, c + 30], 20, fill=color, outline=INK, width=10)
        d.polygon([(c + 300, c - 150), (c + 450, c), (c + 300, c + 150)], fill=color, outline=INK, width=18)
        return im.rotate(-angle, resample=Image.BICUBIC)
    if style == 'chevrons':
        for i, a in enumerate((140, 200, 255)):
            x = c - 330 + i * 230
            col = color[:3] + (a,)
            d.line([(x - 60, c - 200), (x + 120, c), (x - 60, c + 200)], fill=INK, width=110, joint='curve')
            d.line([(x - 60, c - 200), (x + 120, c), (x - 60, c + 200)], fill=col, width=70, joint='curve')
        return im.rotate(-angle, resample=Image.BICUBIC)
    if style == 'double':
        pts = [(c - 450, c), (c - 250, c - 200), (c - 250, c - 80), (c + 250, c - 80), (c + 250, c - 200), (c + 450, c),
               (c + 250, c + 200), (c + 250, c + 80), (c - 250, c + 80), (c - 250, c + 200)]
        d.polygon(pts, fill=color, outline=INK, width=24)
        return im.rotate(-angle, resample=Image.BICUBIC)
    if style == 'cycle':
        box = [c - 330, c - 330, c + 330, c + 330]
        d.arc(box, 30, 330, fill=INK, width=120)
        d.arc(box, 30, 330, fill=color, width=80)
        ex, ey = c + 330 * math.cos(math.radians(30)), c + 330 * math.sin(math.radians(30))
        d.polygon([(ex - 140, ey - 20), (ex + 130, ey - 30), (ex + 20, ey + 200)], fill=color, outline=INK, width=20)
        return im
    pts = [(c - 420, c - 90), (c + 80, c - 90), (c + 80, c - 260), (c + 440, c), (c + 80, c + 260), (c + 80, c + 90), (c - 420, c + 90)]
    if style == '3d':
        shade = tuple(int(v * 0.6) for v in color[:3]) + (255,)
        d.polygon([(x + 40, y + 50) for x, y in pts], fill=shade, outline=INK, width=24)
    d.polygon(pts, fill=color, outline=INK, width=24)
    d.line([(c - 380, c - 50), (c + 60, c - 50)], fill=(255, 255, 255, 110), width=26)
    return im.rotate(-angle, resample=Image.BICUBIC)


# ---------- 标注 ----------

def mark(kind, color=RED, label=''):
    im, d = canvas()
    c = S / 2
    if kind == 'ring':
        for k, w in ((0, 46), (1, 30)):
            box = [c - 440 + k * 30, c - 300 - k * 20, c + 430 - k * 10, c + 300 + k * 25]
            d.arc(box, 0 + k * 40, 340 + k * 40, fill=color, width=w)
    elif kind == 'box':
        d.rounded_rectangle([c - 430, c - 300, c + 430, c + 300], 40, outline=color, width=46)
    elif kind == 'wave':
        pts = [(c - 450 + i * 15, c + 60 * math.sin(i / 3.5)) for i in range(61)]
        d.line(pts, fill=color, width=46, joint='curve')
    elif kind == 'marker':
        d.rounded_rectangle([c - 450, c - 110, c + 450, c + 110], 60, fill=(255, 236, 60, 200))
    elif kind == 'check':
        d.line([(c - 330, c), (c - 90, c + 260), (c + 360, c - 300)], fill=INK, width=170, joint='curve')
        d.line([(c - 330, c), (c - 90, c + 260), (c + 360, c - 300)], fill=(56, 200, 90, 255), width=120, joint='curve')
    elif kind == 'cross':
        for a, b in (((c - 300, c - 300), (c + 300, c + 300)), ((c - 300, c + 300), (c + 300, c - 300))):
            d.line([a, b], fill=INK, width=170)
            d.line([a, b], fill=RED, width=120)
    elif kind in ('exclaim', 'question'):
        d.ellipse([c - 400, c - 400, c + 400, c + 400], fill=color, outline=INK, width=26)
        text_center(d, (c, c + 10), '!' if kind == 'exclaim' else '?', font(620, 'impact'), WHITE, 0)
    elif kind == 'star':
        d.polygon(poly_star(c, c + 30, 440, 190, 5), fill=GOLD, outline=INK, width=26)
    elif kind == 'num':
        d.ellipse([c - 400, c - 400, c + 400, c + 400], fill=color, outline=INK, width=26)
        text_center(d, (c, c + 10), label, font(560, 'impact'), WHITE, 0)
    elif kind == 'pin':
        d.ellipse([c - 260, c - 420, c + 260, c + 100], fill=RED, outline=INK, width=26)
        d.polygon([(c - 200, c - 20), (c + 200, c - 20), (c, c + 430)], fill=RED)
        d.line([(c - 200, c - 20), (c, c + 430), (c + 200, c - 20)], fill=INK, width=26)
        d.ellipse([c - 110, c - 270, c + 110, c - 50], fill=WHITE, outline=INK, width=20)
    elif kind == 'magnifier':
        d.line([(c + 120, c + 120), (c + 400, c + 400)], fill=INK, width=120)
        d.ellipse([c - 380, c - 380, c + 200, c + 200], fill=(200, 235, 255, 200), outline=INK, width=60)
        d.arc([c - 290, c - 290, c + 110, c + 110], 190, 260, fill=WHITE, width=30)
    elif kind == 'bracket':
        for side in (-1, 1):
            x = c + side * 380
            d.line([(x - side * 90, c - 380), (x, c - 380), (x, c + 380), (x - side * 90, c + 380)], fill=color, width=46)
    return im


# ---------- 综艺字 ----------

def burst_text(text, fill=(255, 226, 60, 255), ink=RED, shape='burst', kind='bold'):
    im, d = canvas()
    c = S / 2
    if shape == 'burst':
        d.polygon(poly_star(c, c, 500, 360, 14, rot=-80), fill=fill, outline=INK, width=24)
    elif shape == 'bubble':
        d.rounded_rectangle([c - 470, c - 300, c + 470, c + 200], 140, fill=fill, outline=INK, width=24)
        d.polygon([(c - 220, c + 180), (c - 330, c + 420), (c - 60, c + 190)], fill=fill)
        d.line([(c - 220, c + 195), (c - 330, c + 420), (c - 60, c + 198)], fill=INK, width=24)
        c_off = -50
    elif shape == 'cloud':
        for dx, dy, r in ((-260, 0, 230), (0, -110, 270), (260, 0, 230), (-120, 120, 220), (140, 120, 220)):
            d.ellipse([c + dx - r, c + dy - r, c + dx + r, c + dy + r], fill=fill, outline=INK, width=24)
        for dx, dy, r in ((-260, 0, 205), (0, -110, 245), (260, 0, 205), (-120, 120, 195), (140, 120, 195)):
            d.ellipse([c + dx - r, c + dy - r, c + dx + r, c + dy + r], fill=fill)
    elif shape == 'tag':
        d.rounded_rectangle([c - 490, c - 230, c + 490, c + 230], 230, fill=fill, outline=INK, width=24)
    f = fit_font(text, 760 if shape != 'burst' else 640, 380, kind)
    y = c - 50 if shape == 'bubble' else c
    light = sum(ink[:3]) > 600
    text_center(d, (c + 10, y + 14), text, f, INK, 0)
    text_center(d, (c, y), text, f, ink, 16, INK if light else WHITE)
    return im


# ---------- 节日 ----------

def festive(kind):
    im, d = canvas()
    c = S / 2
    if kind == 'fu':
        sq = [(c, c - 470), (c + 470, c), (c, c + 470), (c - 470, c)]
        d.polygon(sq, fill=RED, outline=INK, width=24)
        d.polygon([(c, c - 400), (c + 400, c), (c, c + 400), (c - 400, c)], outline=GOLD, width=16)
        text_center(d, (c, c + 10), '福', font(520, 'kai'), GOLD, 0)
    elif kind == 'lantern':
        d.line([(c, 20), (c, 180)], fill=INK, width=20)
        d.rounded_rectangle([c - 150, 150, c + 150, 230], 20, fill=GOLD, outline=INK, width=16)
        d.ellipse([c - 380, 200, c + 380, 820], fill=RED, outline=INK, width=24)
        for k in (-2, -1, 0, 1, 2):
            w = abs(380 * (1 - (k / 2.6) ** 2)) * (0.15 + 0.85 * (1 - abs(k) / 3))
            d.arc([c - w if k else c - 6, 210, c + w if k else c + 6, 810], 90 if k > 0 else -90, 270 if k > 0 else 90, fill=(170, 20, 30, 255), width=12)
        d.rounded_rectangle([c - 150, 790, c + 150, 870], 20, fill=GOLD, outline=INK, width=16)
        for k in range(-3, 4):
            d.line([(c + k * 30, 870), (c + k * 34, 1000)], fill=GOLD, width=16)
        text_center(d, (c, 510), '春', font(260, 'kai'), GOLD, 0)
    elif kind == 'hongbao':
        d.rounded_rectangle([c - 300, c - 430, c + 300, c + 430], 50, fill=RED, outline=INK, width=24)
        d.chord([c - 420, c - 700, c + 420, c - 80], 0, 180, fill=(200, 30, 40, 255), outline=INK, width=20)
        d.ellipse([c - 130, c - 210, c + 130, c + 50], fill=GOLD, outline=INK, width=18)
        text_center(d, (c, c - 80), '¥', font(200, 'impact'), RED, 0)
        text_center(d, (c, c + 220), '红包', font(170, 'bold'), GOLD, 0)
    elif kind == 'firework':
        cols = [(255, 90, 90, 255), (255, 210, 70, 255), (90, 200, 255, 255), (190, 120, 255, 255)]
        for i in range(24):
            a = math.radians(i * 15)
            r0, r1 = 120, 430 if i % 2 else 340
            col = cols[i % 4]
            d.line([(c + r0 * math.cos(a), c + r0 * math.sin(a)), (c + r1 * math.cos(a), c + r1 * math.sin(a))], fill=col, width=26)
            d.ellipse([c + r1 * math.cos(a) - 30, c + r1 * math.sin(a) - 30, c + r1 * math.cos(a) + 30, c + r1 * math.sin(a) + 30], fill=col)
        d.ellipse([c - 70, c - 70, c + 70, c + 70], fill=GOLD)
    elif kind == 'cake':
        d.rounded_rectangle([c - 400, c + 50, c + 400, c + 400], 40, fill=(255, 190, 210, 255), outline=INK, width=22)
        d.rounded_rectangle([c - 300, c - 200, c + 300, c + 70], 40, fill=(255, 240, 220, 255), outline=INK, width=22)
        for i in range(9):
            x = c - 380 + i * 95
            d.ellipse([x - 40, c + 20, x + 40, c + 110], fill=WHITE)
        for k in (-1, 0, 1):
            x = c + k * 170
            d.rounded_rectangle([x - 26, c - 420, x + 26, c - 200], 10, fill=(120, 190, 255, 255), outline=INK, width=12)
            d.ellipse([x - 40, c - 520, x + 40, c - 410], fill=(255, 170, 40, 255), outline=INK, width=10)
        for i in range(5):
            x = c - 280 + i * 140
            d.ellipse([x - 25, c - 90, x + 25, c - 40], fill=RED)
    elif kind == 'gift':
        d.rectangle([c - 360, c - 60, c + 360, c + 420], fill=(80, 170, 255, 255), outline=INK, width=24)
        d.rectangle([c - 410, c - 220, c + 410, c - 50], fill=(110, 190, 255, 255), outline=INK, width=24)
        d.rectangle([c - 60, c - 220, c + 60, c + 420], fill=RED, outline=INK, width=18)
        for side in (-1, 1):
            d.ellipse([c + side * 230 - 160, c - 430, c + side * 230 + 160, c - 210], fill=RED, outline=INK, width=20)
            d.ellipse([c + side * 230 - 70, c - 360, c + side * 230 + 70, c - 280], fill=(170, 20, 30, 255))
    elif kind == 'tree':
        d.rectangle([c - 70, c + 300, c + 70, c + 450], fill=(130, 80, 40, 255), outline=INK, width=18)
        for k, (w, y) in enumerate(((420, 330), (330, 120), (230, -90))):
            d.polygon([(c - w, c + y), (c + w, c + y), (c, c + y - 330)], fill=(46, 160, 80, 255), outline=INK, width=22)
        d.polygon(poly_star(c, c - 440, 120, 50, 5), fill=GOLD, outline=INK, width=14)
        for x, y, col in ((-200, 280, RED), (150, 220, GOLD), (-80, 60, (90, 180, 255, 255)), (120, -10, RED), (-40, -160, GOLD), (250, 300, (90, 180, 255, 255))):
            d.ellipse([c + x - 40, c + y - 40, c + x + 40, c + y + 40], fill=col, outline=INK, width=10)
    elif kind == 'snow':
        col = (120, 200, 255, 255)
        for i in range(6):
            a = math.radians(i * 60 - 90)
            ex, ey = c + 430 * math.cos(a), c + 430 * math.sin(a)
            d.line([(c, c), (ex, ey)], fill=col, width=50)
            for t, ln in ((0.5, 150), (0.75, 110)):
                px, py = c + 430 * t * math.cos(a), c + 430 * t * math.sin(a)
                for s in (-1, 1):
                    b = a + s * math.radians(45)
                    d.line([(px, py), (px + ln * math.cos(b), py + ln * math.sin(b))], fill=col, width=36)
        d.ellipse([c - 70, c - 70, c + 70, c + 70], fill=col)
    elif kind == 'balloon':
        d.line([(c, c + 230), (c - 60, c + 380), (c + 30, c + 500)], fill=INK, width=12, joint='curve')
        d.polygon(heart_pts(c, c - 120, 720), fill=RED, outline=INK, width=22)
        d.ellipse([c - 230, c - 380, c - 120, c - 250], fill=(255, 255, 255, 140))
    elif kind == 'mooncake':
        d.ellipse([c - 420, c - 420, c + 420, c + 420], fill=(214, 150, 70, 255), outline=INK, width=24)
        for i in range(16):
            a = math.radians(i * 22.5)
            d.ellipse([c + 400 * math.cos(a) - 60, c + 400 * math.sin(a) - 60, c + 400 * math.cos(a) + 60, c + 400 * math.sin(a) + 60], fill=(214, 150, 70, 255), outline=INK, width=14)
        d.ellipse([c - 330, c - 330, c + 330, c + 330], fill=(230, 170, 90, 255))
        d.ellipse([c - 240, c - 240, c + 240, c + 240], outline=(170, 100, 40, 255), width=18)
        text_center(d, (c, c + 10), '月', font(300, 'kai'), (150, 80, 30, 255), 0)
    elif kind == 'firecracker':
        for k, (dx, rot) in enumerate(((-170, -12), (0, 0), (170, 12))):
            layer, ld = canvas()
            ld.rounded_rectangle([c - 90, c - 330, c + 90, c + 330], 40, fill=RED, outline=INK, width=22)
            ld.rectangle([c - 90, c - 250, c + 90, c - 200], fill=GOLD)
            ld.rectangle([c - 90, c + 200, c + 90, c + 250], fill=GOLD)
            ld.line([(c, c - 330), (c + 40, c - 440)], fill=INK, width=14)
            layer = layer.rotate(rot, resample=Image.BICUBIC, center=(c, c))
            im.alpha_composite(layer, (dx, 0))
    return im


# ---------- 常用 ----------

def popular(kind):
    im, d = canvas()
    c = S / 2
    if kind == 'heart':
        d.polygon(heart_pts(c, c, 860), fill=RED, outline=INK, width=26)
        d.ellipse([c - 300, c - 330, c - 170, c - 200], fill=(255, 255, 255, 150))
    elif kind == 'fire':
        def flame(sc, dy):
            r = 270 * sc
            cy = c + 200 + dy
            pts = [(c + r * math.cos(math.radians(a)), cy + r * math.sin(math.radians(a))) for a in range(-10, 191, 10)]   # 下半圆，从右到左
            tip = (c + 30 * sc, cy - 640 * sc)
            left = [(c - r, cy), (c - r * 1.02, cy - r * 0.6), (c - r * 0.6, cy - r * 1.0), (c - r * 0.75, cy - r * 1.45), (c - r * 0.3, cy - r * 1.6), tip]
            right = [tip, (c + r * 0.25, cy - r * 1.75), (c + r * 0.65, cy - r * 1.25), (c + r * 0.5, cy - r * 1.6), (c + r * 1.0, cy - r * 0.9), (c + r * 1.0, cy - r * 0.2)]
            return pts + left + right
        d.polygon(flame(1.0, 0), fill=(255, 80, 40, 255), outline=INK, width=24)
        d.polygon(flame(0.68, 60), fill=(255, 160, 40, 255))
        d.polygon(flame(0.4, 110), fill=(255, 235, 110, 255))
    elif kind == 'bolt':
        d.polygon([(c + 80, c - 470), (c - 300, c + 60), (c - 40, c + 60), (c - 160, c + 470), (c + 300, c - 100), (c + 30, c - 100), (c + 200, c - 470)],
                  fill=(255, 220, 40, 255), outline=INK, width=26)
    elif kind == 'sparkle':
        d.polygon(poly_star(c - 60, c + 60, 400, 90, 4, rot=-90), fill=GOLD, outline=INK, width=22)
        d.polygon(poly_star(c + 300, c - 280, 170, 40, 4, rot=-90), fill=(255, 240, 150, 255), outline=INK, width=16)
    elif kind == 'note':
        col = (150, 100, 255, 255)
        d.rectangle([c - 200, c - 380, c + 320, c - 270], fill=col, outline=INK, width=18)
        for x in (c - 200, c + 320):
            d.rectangle([x - 30, c - 380, x + 30, c + 230], fill=col, outline=INK, width=16)
            d.ellipse([x - 200, c + 140, x + 30, c + 330], fill=col, outline=INK, width=20)
    elif kind == 'follow':
        d.rounded_rectangle([c - 470, c - 190, c + 470, c + 190], 190, fill=(254, 44, 85, 255), outline=INK, width=22)
        text_center(d, (c, c + 5), '+ 关注', font(240), WHITE, 0)
    elif kind == 'like':
        d.ellipse([c - 420, c - 420, c + 420, c + 420], fill=(254, 44, 85, 255), outline=INK, width=24)
        d.polygon(heart_pts(c, c - 40, 460), fill=WHITE)
        text_center(d, (c, c + 270), '点赞', font(130), WHITE, 0)
    elif kind == 'fav':
        d.ellipse([c - 420, c - 420, c + 420, c + 420], fill=(255, 176, 32, 255), outline=INK, width=24)
        d.polygon(poly_star(c, c - 50, 250, 105, 5), fill=WHITE)
        text_center(d, (c, c + 270), '收藏', font(130), WHITE, 0)
    elif kind == 'share':
        d.ellipse([c - 420, c - 420, c + 420, c + 420], fill=(40, 170, 255, 255), outline=INK, width=24)
        d.polygon([(c + 230, c - 120), (c + 20, c - 300), (c + 20, c - 200), (c - 230, c - 150), (c - 230, c + 40), (c + 20, c - 40), (c + 20, c + 60)], fill=WHITE)
        text_center(d, (c, c + 270), '转发', font(130), WHITE, 0)
    elif kind == 'bell':
        col = (255, 200, 40, 255)
        d.chord([c - 330, c - 380, c + 330, c + 260], 180, 360, fill=col, outline=INK, width=24)
        d.polygon([(c - 330, c - 60), (c + 330, c - 60), (c + 410, c + 240), (c - 410, c + 240)], fill=col)
        d.line([(c - 330, c - 60), (c - 410, c + 240), (c + 410, c + 240), (c + 330, c - 60)], fill=INK, width=24)
        d.ellipse([c - 90, c + 220, c + 90, c + 400], fill=col, outline=INK, width=20)
        d.ellipse([c - 50, c - 470, c + 50, c - 370], fill=col, outline=INK, width=16)
    elif kind == 'new':
        d.polygon(poly_star(c, c, 480, 380, 18), fill=RED, outline=INK, width=22)
        text_center(d, (c, c + 10), 'NEW', font(290, 'impact'), WHITE, 0)
    elif kind == 'hot':
        d.polygon(poly_star(c, c, 480, 380, 18), fill=(255, 120, 20, 255), outline=INK, width=22)
        text_center(d, (c, c + 10), '爆款', font(250), WHITE, 10, INK)
    elif kind == 'crown':
        col = GOLD
        d.polygon([(c - 420, c + 250), (c - 450, c - 250), (c - 200, c), (c, c - 380), (c + 200, c), (c + 450, c - 250), (c + 420, c + 250)], fill=col, outline=INK, width=26)
        for x, y in ((-450, -250), (0, -380), (450, -250)):
            d.ellipse([c + x - 55, c + y - 55, c + x + 55, c + y + 55], fill=col, outline=INK, width=18)
        for x, colr in ((-220, RED), (0, (90, 180, 255, 255)), (220, RED)):
            d.ellipse([c + x - 50, c + 110, c + x + 50, c + 210], fill=colr, outline=INK, width=12)
    elif kind == 'hundred':
        text_center(d, (c, c - 60), '100', font(420, 'impact'), RED, 14, WHITE)
        d.line([(c - 380, c + 200), (c + 380, c + 170)], fill=RED, width=50)
        d.line([(c - 340, c + 300), (c + 340, c + 270)], fill=RED, width=50)
    elif kind == 'thumb':
        col = (255, 205, 120, 255)
        d.rounded_rectangle([c - 390, c - 40, c - 220, c + 420], 30, fill=(70, 120, 230, 255), outline=INK, width=22)
        d.rounded_rectangle([c - 220, c - 60, c + 330, c + 420], 120, fill=col, outline=INK, width=22)
        d.rounded_rectangle([c - 160, c - 460, c + 40, c + 20], 100, fill=col, outline=INK, width=22)
        for k in range(3):
            y = c + 60 + k * 110
            d.line([(c + 120, y), (c + 300, y)], fill=INK, width=16)
    return im


# ---------- 总表：名字 → (中文名, 分类, 搜索词, 画法) ----------

def _f(fn, *a, **k):
    return lambda: fn(*a, **k)


CATS = ('表情', '箭头', '标注', '综艺', '节日', '常用')
LIB = {}


def _add(name, label, cat, tags, draw):
    LIB[name] = dict(label=label, cat=cat, tags=tags, draw=draw)


for n, l, e, m, x, t in (
        ('smile', '微笑', 'dot', 'smile', (), '开心 高兴 友好 好的'),
        ('grin', '大笑', 'happy', 'open', (), '哈哈 开心 好笑 爽'),
        ('lol', '笑哭', 'laugh', 'open', ('tears',), '笑死 哈哈哈 笑出眼泪 太好笑 绷不住'),
        ('love', '花痴', 'heart', 'smile', ('blush',), '喜欢 爱了 心动 好看 种草'),
        ('shock', '震惊', 'wide', 'o', (), '吃惊 竟然 什么 不敢相信 惊呆'),
        ('angry', '生气', 'angry', 'frown', ('vein',), '气死 愤怒 不满 吐槽'),
        ('sob', '大哭', 'sleepy', 'cry', ('stream',), '哭了 伤心 难过 破防 泪目'),
        ('cool', '墨镜', 'shades', 'smirk', (), '酷 帅 自信 稳了 装酷'),
        ('wink', '眨眼', 'wink', 'smile', (), '俏皮 你懂的 调皮 暗示'),
        ('awkward', '尴尬', 'flat', 'wavy', ('sweat',), '汗 无语 尴尬 社死 冷场'),
        ('sleepy', '困了', 'sleepy', 'o', ('zzz',), '睡觉 困 无聊 晚安 熬夜'),
        ('dizzy', '晕', 'spiral', 'wavy', (), '头晕 懵 蒙圈 绕晕'),
        ('think', '疑问', 'dot', 'flat', ('question',), '思考 疑惑 为什么 不懂 问号'),
        ('shy', '害羞', 'happy', 'smile', ('blush',), '害羞 脸红 不好意思 可爱'),
        ('dead', '没救了', 'x', 'flat', (), '完了 寄了 挂了 累死 崩溃')):
    _add('face-' + n, l, '表情', t, _f(face, e, m, x))

for n, l, a, s, t in (('right', '向右箭头', 0, 'bold', '指向 看这里 右边'), ('left', '向左箭头', 180, 'bold', '指向 看这里 左边'),
                      ('down', '向下箭头', 90, 'bold', '下面 往下看 指向'), ('up', '向上箭头', -90, 'bold', '上面 往上看 上涨'),
                      ('3d', '立体箭头', 0, '3d', '指向 重点 醒目'), ('curve', '弯箭头', 0, 'curve', '指向 绕过 转折'),
                      ('hand', '手绘箭头', 0, 'hand', '手写 随手 指向 涂鸦'), ('dashed', '虚线箭头', 0, 'dashed', '路线 下一步 流程'),
                      ('chevron', '三连箭头', 0, 'chevrons', '快进 下一步 前进 加速'), ('double', '双向箭头', 0, 'double', '对比 来回 互换'),
                      ('cycle', '循环箭头', 0, 'cycle', '刷新 重复 循环 再来一次')):
    _add('arrow-' + n, l, '箭头', t, _f(arrow, a, RED if n not in ('dashed', 'chevron') else (255, 200, 40, 255), s))

for n, l, k, lab, t in (('ring', '红圈', 'ring', '', '圈出来 重点 注意 这里 圈'), ('box', '红框', 'box', '', '框出来 重点 截图 标出'),
                        ('wave', '波浪线', 'wave', '', '下划线 重点 强调'), ('marker', '荧光笔', 'marker', '', '划重点 高亮 重点'),
                        ('check', '对勾', 'check', '', '正确 对的 推荐 通过 好'), ('cross', '叉号', 'cross', '', '错误 不对 避雷 别买 不推荐'),
                        ('exclaim', '感叹号', 'exclaim', '', '注意 警告 重要 提醒 小心'), ('question', '问号', 'question', '', '疑问 为什么 不懂 提问'),
                        ('star', '星标', 'star', '', '重点 收藏 五星 好评'), ('pin', '定位', 'pin', '', '地点 位置 打卡 地址 店'),
                        ('magnifier', '放大镜', 'magnifier', '', '细节 放大 仔细看 找'), ('bracket', '括号框', 'bracket', '', '框住 这一段 范围'),
                        ('num1', '数字1', 'num', '1', '第一 步骤 排名 一'), ('num2', '数字2', 'num', '2', '第二 步骤 排名 二'),
                        ('num3', '数字3', 'num', '3', '第三 步骤 排名 三')):
    _add('mark-' + n, l, '标注', t, _f(mark, k, RED if k != 'num' else (40, 140, 255, 255), lab))

for n, txt, sh, fill, ink, t in (('haha', '哈哈哈', 'burst', (255, 226, 60, 255), RED, '笑死 好笑 搞笑 哈哈'), ('lmao', '笑死', 'bubble', WHITE, (255, 70, 120, 255), '哈哈 好笑 绷不住'),
                                 ('what', '？？？', 'burst', (120, 210, 255, 255), (30, 60, 200, 255), '问号 什么 疑惑 黑人问号'), ('shock', '震惊', 'burst', (255, 120, 60, 255), WHITE, '吃惊 竟然 不敢相信'),
                                 ('wow', '绝了', 'tag', (255, 90, 160, 255), WHITE, '好看 太棒 惊艳 牛'), ('broke', '破防了', 'cloud', (210, 220, 255, 255), (70, 90, 200, 255), '破防 哭了 伤心 扎心'),
                                 ('666', '666', 'burst', (255, 226, 60, 255), (30, 160, 70, 255), '厉害 牛 666 好棒'), ('uh', '啊这', 'bubble', WHITE, INK, '无语 尴尬 啊这'),
                                 ('wtf', '好家伙', 'tag', (255, 200, 40, 255), RED, '好家伙 惊了 没想到'), ('epic', '名场面', 'burst', RED, (255, 230, 80, 255), '高光 名场面 经典 精彩'),
                                 ('omg', 'OMG', 'burst', (190, 120, 255, 255), WHITE, '天哪 震惊 惊讶'), ('go', '冲鸭', 'tag', (60, 200, 120, 255), WHITE, '加油 冲 出发 鼓励'),
                                 ('help', '救命', 'cloud', (255, 210, 210, 255), RED, '救命 太难了 崩溃 吓人'), ('yum', '真香', 'bubble', (255, 236, 160, 255), (230, 90, 20, 255), '真香 好吃 打脸 好用'),
                                 ('cringe', '尬住了', 'cloud', (230, 230, 230, 255), (90, 90, 90, 255), '尴尬 冷场 社死'), ('done', '安排', 'tag', (40, 140, 255, 255), WHITE, '安排 没问题 搞定 好的')):
    _add('word-' + n, txt, '综艺', t, _f(burst_text, txt, fill, ink, sh))

for n, l, k, t in (('fu', '福字', 'fu', '春节 过年 新年 福气 拜年'), ('lantern', '灯笼', 'lantern', '春节 元宵 过年 喜庆 中国风'), ('hongbao', '红包', 'hongbao', '红包 过年 发财 抢红包 春节'),
                   ('firework', '烟花', 'firework', '烟花 庆祝 跨年 节日 开心'), ('cake', '生日蛋糕', 'cake', '生日 蛋糕 庆祝 快乐'), ('gift', '礼物', 'gift', '礼物 惊喜 生日 圣诞 抽奖'),
                   ('tree', '圣诞树', 'tree', '圣诞 冬天 节日'), ('snow', '雪花', 'snow', '冬天 下雪 冷 圣诞'), ('balloon', '爱心气球', 'balloon', '情人节 告白 爱情 七夕 生日'),
                   ('mooncake', '月饼', 'mooncake', '中秋 团圆 月饼'), ('firecracker', '鞭炮', 'firecracker', '鞭炮 过年 开业 喜庆')):
    _add('fest-' + n, l, '节日', t, _f(festive, k))

for n, l, k, t in (('heart', '爱心', 'heart', '喜欢 爱 心动 点赞 告白'), ('fire', '火焰', 'fire', '火 爆款 热门 燃 辣'), ('bolt', '闪电', 'bolt', '闪电 快 能量 震撼 电'),
                   ('sparkle', '闪光', 'sparkle', '闪亮 好看 精致 新 亮点'), ('note', '音符', 'note', '音乐 唱歌 bgm 节奏'), ('follow', '关注按钮', 'follow', '关注 订阅 加关注 片尾'),
                   ('like', '点赞', 'like', '点赞 喜欢 三连 片尾'), ('fav', '收藏', 'fav', '收藏 三连 片尾 码住'), ('share', '转发', 'share', '转发 分享 三连 片尾'),
                   ('bell', '铃铛', 'bell', '提醒 通知 订阅 打开小铃铛'), ('new', 'NEW', 'new', '新品 上新 新 首发'), ('hot', '爆款', 'hot', '爆款 热卖 推荐 促销'),
                   ('crown', '皇冠', 'crown', '第一 冠军 最好 王者 排名'), ('hundred', '100分', 'hundred', '满分 100 完美 好评'), ('thumb', '大拇指', 'thumb', '点赞 好 厉害 赞 推荐')):
    _add('pop-' + n, l, '常用', t, _f(popular, k))


def draw(name):
    """画好的 512×512 透明 PNG（Pillow 图）。"""
    _pil()
    return finish(LIB[name]['draw'](), border=22 if LIB[name]['cat'] != '标注' else 18, shadow=LIB[name]['cat'] not in ('标注',))
