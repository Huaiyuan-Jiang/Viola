"""画字：把一段字排成几行（英文按词、中文按字换行，字不会越过左右安全边距），再画成带透明底的一层。
每样东西先画成一层（透明底、不预乘），再一层层叠，所以边上没有黑边。"""
import math
import re
import sys

from .common import Bad, font_file
from .style import scaled, variant

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except ImportError:   # 没装 Pillow：画字的命令照实说
    Image = ImageDraw = ImageFilter = ImageFont = None


def need():
    if Image is None:
        raise Bad('这台电脑的 Python 没装 Pillow（画字用的库），字幕画不了。装上再试：python -m pip install pillow'
                  '（软件自带的 Python 也能这样装）。')


def rgb(hexcolor, alpha=255):
    n = int(hexcolor[1:], 16)
    return (n >> 16 & 255, n >> 8 & 255, n & 255, alpha)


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


def box_layer(w, h, hexcolor, alpha, radius):
    out = Image.new('RGBA', (max(1, w), max(1, h)), rgb(hexcolor, 0))
    ImageDraw.Draw(out).rounded_rectangle([0, 0, w - 1, h - 1], radius=min(radius, w / 2, h / 2), fill=rgb(hexcolor, int(255 * alpha + 0.5)))
    return out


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


class Painter:
    """字体和已经画好的字块都缓存在这里。"""

    def __init__(self, work, width, height):
        need()
        self.work, self.W, self.H = work, width, height
        self._fonts, self._layers = {}, {}
        self._bytes = 0

    def font(self, st, px):
        bold = bool(st.get('bold'))
        given = st.get('font_bold') if bold and st.get('font_bold') else st.get('font')
        key = (given, bold and not st.get('font_bold'), max(4, int(round(px))))
        if key not in self._fonts:
            path = font_file(self.work, given, bold=key[1])
            try:
                self._fonts[key] = ImageFont.truetype(str(path), key[2], index=face(path, bold))
            except OSError:
                raise Bad(f'字体文件 {path.name} 打不开（不是字体，或者坏了）。换一个字体文件。')
        return self._fonts[key]

    def layer(self, text, st, px, color=None, stroke_color=None, stroke_px=None, shadow=None):
        """一小块字画成透明图：(图, 四周多留的边)。字的左上角（行盒的左上角）在图里的 (pad, pad)。"""
        color = color or st['color']
        stroke_color = stroke_color or st['stroke_color']
        stroke_px = st['stroke_width'] if stroke_px is None else stroke_px
        shadow = st['shadow'] if shadow is None else shadow
        sw = int(round(stroke_px))
        key = (text, st.get('font'), st.get('font_bold'), bool(st.get('bold')), int(round(px)), color, stroke_color, sw, round(shadow, 3))
        if key in self._layers:
            image, pad, _ = self._layers[key]
            return image, pad
        f = self.font(st, px)
        asc, desc = f.getmetrics()
        blur = px * 0.05 if shadow > 0 else 0
        off = px * 0.045 if shadow > 0 else 0
        pad = int(math.ceil(sw + blur * 2.5 + off)) + 3
        size = (int(math.ceil(f.getlength(text))) + 2 * pad, asc + desc + 2 * pad)
        out = Image.new('RGBA', size, (0, 0, 0, 0))
        if shadow > 0:
            m = Image.new('L', size, 0)
            ImageDraw.Draw(m).text((pad + off, pad + off), text, font=f, fill=255, stroke_width=sw, stroke_fill=255)
            paint(out, m.filter(ImageFilter.GaussianBlur(blur)), '#000000', shadow)
        if sw > 0:
            m = Image.new('L', size, 0)
            ImageDraw.Draw(m).text((pad, pad), text, font=f, fill=255, stroke_width=sw, stroke_fill=255)
            paint(out, m, stroke_color)
        m = Image.new('L', size, 0)
        ImageDraw.Draw(m).text((pad, pad), text, font=f, fill=255)
        paint(out, m, color)
        weight = size[0] * size[1] * 4
        limit = 64 << 20
        if weight <= limit:
            while self._layers and (len(self._layers) >= 900 or self._bytes + weight > limit):
                _, _, old = self._layers.pop(next(iter(self._layers)))
                self._bytes -= old
            self._layers[key] = out, pad, weight
            self._bytes += weight
        return out, pad


def wrap_lines(painter, seg, px):
    """一块字排成几行：(每行是小块序号的列表, 字体, 一行最宽多少像素)。英文按词、中文按字换行，文字是换行符的小块当强制换行。"""
    font = painter.font(seg.st, px)
    maxw = painter.W - 2 * seg.st['safe']
    lines, cur, text = [], [], ''
    for i, (t, sp) in enumerate(seg.units):
        if t == '\n':
            if cur:
                lines.append(cur)
            cur, text = [], ''
            continue
        cand = text + (' ' if sp and text else '') + t
        if cur and font.getlength(cand) > maxw:
            lines.append(cur)
            cur, text = [i], t
        else:
            cur, text = cur + [i], cand
    if cur:
        lines.append(cur)
    return lines, font, maxw


class Seg:
    """一块要排的字（一种语言、一种样式）：units 是 [(小块, 前面有没有空格)]，st 是按画布换算好的样式。"""

    def __init__(self, units, st):
        self.units, self.st = list(units), st
        self.st_light = variant(st, 'on_light')


class Block:
    """排好的一段字幕：每个小块的位置固定（逐字高亮时整段不会跳）。坐标是整个画布上的像素。"""

    def __init__(self, painter, segs, with_box=True):
        self.p, self.segs = painter, segs
        self.f = 1.0
        self.lines = []     # 每个元素：dict(seg, units=[(序号, x, 宽)], y, w, h)
        self.fit()

    def wrap(self, seg, px):
        return wrap_lines(self.p, seg, px)

    def fit(self):
        """排版；放不下（行太多、一块比安全边距还宽、总高超出画面）就把字缩小一点再排，最多缩到原来的三分之一。"""
        f = 1.0
        while True:
            laid, ok = self.try_layout(f)
            if ok:
                break
            f *= 0.92
            if f < 0.33:
                raise Bad('这段字太长，缩到三分之一也放不进画面。把它拆成两段，或者在样式里把 safe（安全边距）调小。')
        self.f = f
        self.lines = laid

    def try_layout(self, f):
        p, H, W = self.p, self.p.H, self.p.W
        laid, total, ok = [], 0.0, True
        first = self.segs[0].st
        for n, seg in enumerate(self.segs):
            px = seg.st['size'] * f
            lines, font, maxw = self.wrap(seg, px)
            if len(lines) > seg.st['max_lines'] and f > 0.6:
                ok = False
            asc, desc = font.getmetrics()
            lh = asc + desc
            pitch = lh * (1 + seg.st['line_gap'])
            if n:
                total += first['pair_gap']
            for line in lines:
                prefix, spans = '', []
                for i in line:
                    t, sp = seg.units[i]
                    if sp and prefix:
                        prefix += ' '
                    spans.append((i, font.getlength(prefix), font.getlength(t)))
                    prefix += t
                width = font.getlength(prefix)
                if width > maxw + 0.5:
                    ok = False
                laid.append(dict(seg=n, spans=spans, w=width, h=lh, y=total, px=px))
                total += pitch
            total -= pitch - lh
        top = self.top(total)
        if top < 0 or top + total > H:
            ok = False
        for ln in laid:
            ln['y'] += top
            align = self.segs[ln['seg']].st['align']
            ln['x'] = (W - ln['w']) / 2 if align == 'center' else self.segs[ln['seg']].st['safe'] if align == 'left' else W - self.segs[ln['seg']].st['safe'] - ln['w']
        self.total = total
        return laid, ok

    def top(self, total):
        st = self.segs[0].st
        if st['position'] == 'top':
            return st['margin']
        if st['position'] == 'middle':
            return (self.p.H - total) / 2
        return self.p.H - st['margin'] - total

    # ---- 位置 ----

    def text_rect(self):
        """字占的框（不含描边、底条）：(左, 上, 右, 下)。"""
        return (min(l['x'] for l in self.lines), min(l['y'] for l in self.lines),
                max(l['x'] + l['w'] for l in self.lines), max(l['y'] + l['h'] for l in self.lines))

    def unit_rect(self, idx, seg=0):
        for ln in self.lines:
            if ln['seg'] == seg:
                for i, x, w in ln['spans']:
                    if i == idx:
                        return (ln['x'] + x, ln['y'], ln['x'] + x + w, ln['y'] + ln['h'])
        raise KeyError(idx)

    def boxes(self):
        """底条的框列表：[(左, 上, 右, 下)]，按样式算（没有底条回空）。"""
        st = self.segs[0].st
        mode, pad = st['box'], st['box_pad']
        if mode == 'none':
            return []
        if mode == 'line':
            return [(l['x'] - pad, l['y'] - pad * 0.5, l['x'] + l['w'] + pad, l['y'] + l['h'] + pad * 0.5) for l in self.lines]
        l, t, r, b = self.text_rect()
        if mode == 'bar':
            return [(0, t - pad, self.p.W, b + pad)]
        return [(l - pad, t - pad, r + pad, b + pad)]

    def extent(self, grow=0.0):
        """画出来的东西最多占多大：(左, 上, 右, 下)，把描边、阴影、底条、放大都算进去，裁到画布里。"""
        st = self.segs[0].st
        l, t, r, b = self.text_rect()
        m = st['stroke_width'] + st['size'] * (0.15 + grow) + 6
        boxes = [(l - m, t - m, r + m, b + m)] + self.boxes()
        out = (min(x[0] for x in boxes), min(x[1] for x in boxes), max(x[2] for x in boxes), max(x[3] for x in boxes))
        return (max(0, out[0]), max(0, out[1]), min(self.p.W, out[2]), min(self.p.H, out[3]))

    # ---- 画 ----

    def draw(self, base, oy=0, marks=None, light=False, alpha=1.0):
        """画到 base（和画布一样宽的一条，顶对着画布的第 oy 行）。marks：{序号: (颜色, 放大倍数)} 改某个小块（只改第一块字）。
        alpha 整体不透明度。"""
        marks = marks or {}
        layer_base = base
        if alpha < 1:
            layer_base = Image.new('RGBA', base.size, (0, 0, 0, 0))
        st0 = self.segs[0].st_light if light else self.segs[0].st
        for (l, t, r, b) in self.boxes():
            box = box_layer(int(round(r - l)), int(round(b - t)), st0['box_color'], st0['box_alpha'], st0['box_radius'])
            put(layer_base, box, l, t - oy)
        for ln in self.lines:
            seg = self.segs[ln['seg']]
            st = seg.st_light if light else seg.st
            for i, x, w in ln['spans']:
                color, k = marks.get(i, (None, 1.0)) if ln['seg'] == 0 else (None, 1.0)
                px = ln['px'] * k
                lay, pad = self.p.layer(seg.units[i][0], st, px, color=color, stroke_px=st['stroke_width'] * ln['px'] / st['size'] * k)
                if k == 1.0:
                    gx, gy = ln['x'] + x - pad, ln['y'] - pad
                else:   # 放大的词以它原来的中心为中心长出去
                    gx, gy = ln['x'] + x + w / 2 - lay.width / 2, ln['y'] + ln['h'] / 2 - lay.height / 2
                put(layer_base, lay, gx, gy - oy)
        if alpha < 1:
            a = layer_base.getchannel('A').point(lambda v: int(v * alpha + 0.5))
            layer_base.putalpha(a)
            base.alpha_composite(layer_base)


def build(painter, units_by_seg, styles, canvas_h):
    """units_by_seg：[[(小块, 空格)]…]（一种语言一个）；styles：每个对应的样式（还没按画布换算的）。回排好的 Block。"""
    segs = [Seg(u, scaled(s, canvas_h, painter.W)) for u, s in zip(units_by_seg, styles)]
    return Block(painter, segs)
