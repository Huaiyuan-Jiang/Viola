"""对照 PDF：横版 A4，左边一张图，右边对应的文字（原文译文对照、口播文案）。页码和图的编号一一对上。"""
import json
import sys

from .common import IMAGE_EXTS, Bad, find_font, inside, missing_lib, out_path

try:
    from reportlab.lib.colors import Color
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas
except ImportError:
    canvas = None

PAGE_W, PAGE_H = landscape(A4) if canvas else (841.89, 595.28)
MARGIN = 30.0
HEAD_H = 34.0
IMG_W = 300.0
GAP = 28.0
BLUE = (0.13, 0.27, 0.5)
GREY = (0.45, 0.45, 0.45)
LINE = (0.8, 0.8, 0.8)
EXAMPLE = ('{"title": "第1话", "items": [{"image": "整理图/001.jpg", "pairs": [["原文一句", "译文一句"]], '
           '"lines": ["口播一句"]}]}')


def load_manifest(work, rel):
    """读清单 JSON，返回 (标题, 条目列表)。每个条目：图、编号、对照句、口播句。"""
    norm, path = inside(work, rel, what='清单', example='清单/对照.json')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as e:
        raise Bad(f'清单 {norm} 读不出来或不是 JSON：{e}。格式例如 {EXAMPLE}')
    if isinstance(data, list):
        data = {'items': data}
    items = data.get('items') if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        raise Bad(f'清单 {norm} 里要有 items 列表，每项是一页：图加文字。格式例如 {EXAMPLE}')
    out, seen = [], {}
    for i, it in enumerate(items, 1):
        if not isinstance(it, dict) or not isinstance(it.get('image'), str):
            raise Bad(f'清单第 {i} 项要是对象，并且写 image（图的相对路径）。格式例如 {EXAMPLE}')
        img_rel, img = inside(work, it['image'], what=f'清单第 {i} 项的图', example='整理图/001.jpg')
        if img.suffix.lower() not in IMAGE_EXTS:
            raise Bad(f'清单第 {i} 项 {img_rel} 不是图片（支持 {"、".join(sorted(IMAGE_EXTS))}）。')
        no = it.get('no', i)
        if isinstance(no, bool) or not isinstance(no, int) or no < 1:
            raise Bad(f'清单第 {i} 项的 no 要写 1 以上的整数，现在是 {no!r}。不写就按顺序编号。')
        if no in seen:
            raise Bad(f'清单第 {i} 项的页码 {no} 和第 {seen[no]} 项重复了，页码和图要一一对上。改一下 no。')
        seen[no] = i
        pairs = it.get('pairs') or []
        lines = it.get('lines') or []
        ok = (isinstance(pairs, list) and all(isinstance(p, (list, tuple)) and len(p) == 2 and all(isinstance(x, str) for x in p) for p in pairs)
              and isinstance(lines, list) and all(isinstance(x, str) for x in lines))
        if not ok:
            raise Bad(f'清单第 {i} 项的 pairs 要是 [["原文","译文"], ...]，lines 要是 ["一句", ...]。')
        if not pairs and not lines:
            raise Bad(f'清单第 {i} 项（{img_rel}）没有文字：pairs 和 lines 至少写一个。图配空白页没有意义。')
        out.append({'no': no, 'img_rel': img_rel, 'img': img, 'pairs': [list(p) for p in pairs], 'lines': lines,
                    'pairs_title': str(it.get('pairs_title') or data.get('pairs_title') or '原文与译文对照'),
                    'pair_heads': list(it.get('pair_heads') or data.get('pair_heads') or ['原文', '译文'])[:2],
                    'lines_title': str(it.get('lines_title') or data.get('lines_title') or '口播文案')})
    return str(data.get('title') or path.stem), out


def register_fonts(work, font_name):
    if canvas is None:
        raise missing_lib('reportlab', '做 PDF')
    reg = find_font(work, font_name)
    if reg is None:
        where = f'「{font_name}」' if font_name else '中文字体（微软雅黑、宋体、黑体、思源黑体都行）'
        raise Bad(f'这台电脑和项目里都找不到{where}，PDF 里的中文会变成方块，所以没有出。把一个中文字体文件放进项目的 字体/ 文件夹，或用 --font 指它的文件名。')
    bold = find_font(work, bold=True) if not font_name else reg
    if sys.platform == 'darwin' and not font_name:
        return _mac_fonts(work, reg, bold or reg)
    try:
        pdfmetrics.registerFont(TTFont('DZ', str(reg), subfontIndex=0) if reg.suffix.lower() == '.ttc' else TTFont('DZ', str(reg)))
        b = bold or reg
        pdfmetrics.registerFont(TTFont('DZB', str(b), subfontIndex=0) if b.suffix.lower() == '.ttc' else TTFont('DZB', str(b)))
    except Exception as e:
        raise Bad(f'字体 {reg.name} 加载失败：{e}。换一个字体文件（用 --font）再试。')
    return reg.name


def _mac_fonts(work, reg, bold):
    """苹果自带的中文字体有的这个库读不了（字形是另一种格式），挨个试；合集里挑简体的那一个。"""
    spare = [p for p in (find_font(work, 'Arial Unicode.ttf'), find_font(work, 'Songti.ttc')) if p]
    for name, first in (('DZ', reg), ('DZB', bold)):
        why, made = '', None
        for path in (first, *spare):
            for i in range(8 if path.suffix.lower() == '.ttc' else 1):
                try:
                    one = TTFont(name, str(path), subfontIndex=i)
                except Exception as e:   # noqa: BLE001  换一个再试，都不行才报
                    why = why or str(e)
                    break
                if made is None or ' SC' in str(one.face.familyName):
                    made, used = one, path
                if ' SC' in str(one.face.familyName):
                    break
            if made:
                break
        if made is None:
            raise Bad(f'字体 {first.name} 加载失败：{why}。换一个字体文件（用 --font）再试。')
        pdfmetrics.registerFont(made)
        shown = used.name if name == 'DZ' else shown
    return shown


def missing_chars(texts):
    """字体里没有的字（会画成方块）。"""
    cmap = pdfmetrics.getFont('DZ').face.charToGlyph
    return sorted({ch for t in texts for ch in t if not ch.isspace() and ord(ch) not in cmap})


def wrap(text, font, size, width):
    out = []
    for para in str(text).replace('\r', '').split('\n'):
        cur = ''
        for ch in para:
            if pdfmetrics.stringWidth(cur + ch, font, size) > width and cur:
                out.append(cur)
                cur = ch
            else:
                cur += ch
        out.append(cur)
    return out


def _fill(c, rgb):
    c.setFillColor(Color(*rgb))


def _page_frame(c, label, name, img, pdf_no):
    _fill(c, BLUE)
    c.setFont('DZB', 15)
    c.drawString(MARGIN, PAGE_H - MARGIN - 12, label)
    _fill(c, GREY)
    c.setFont('DZ', 8)
    c.drawRightString(PAGE_W - MARGIN, PAGE_H - MARGIN - 10, name)
    c.drawCentredString(PAGE_W / 2, 14, f'{pdf_no}')
    c.setStrokeColor(Color(*LINE))
    top = PAGE_H - MARGIN - HEAD_H
    c.line(MARGIN, top + 6, PAGE_W - MARGIN, top + 6)
    box = (MARGIN, MARGIN, IMG_W, top - MARGIN)
    try:
        reader = ImageReader(str(img))
        iw, ih = reader.getSize()
    except Exception as e:
        raise Bad(f'图 {name} 打不开：{e}。换一张能正常打开的图，或在清单里去掉它。')
    k = min(box[2] / iw, box[3] / ih)
    w, h = iw * k, ih * k
    c.drawImage(reader, box[0] + (box[2] - w) / 2, box[1] + box[3] - h, w, h)
    return top


class Writer:
    """右栏的文字，一行一行排；排不下就换到下一张 PDF 页，页头写（续）。"""

    def __init__(self, c, item, no_pages):
        self.c, self.item, self.pages = c, item, no_pages
        self.x = MARGIN + IMG_W + GAP
        self.w = PAGE_W - MARGIN - self.x
        self.cont = 0
        self.new_page(first=True)

    def new_page(self, first=False):
        if not first:
            self.c.showPage()
        self.pages[0] += 1
        it = self.item
        label = f'第 {it["no"]} 页' + ('（续）' if self.cont else '')
        top = _page_frame(self.c, label, it['img'].name, it['img'], self.pages[0])
        self.y = top - 6
        self.bottom = MARGIN
        self.cont += 1

    def need(self, h):
        if self.y - h < self.bottom:
            self.new_page()

    def title(self, text):
        self.need(40)
        self.y -= 14
        _fill(self.c, BLUE)
        self.c.setFont('DZB', 10)
        self.c.drawString(self.x, self.y, text)
        self.c.setStrokeColor(Color(*BLUE))
        self.c.line(self.x, self.y - 4, self.x + self.w, self.y - 4)
        self.y -= 10

    def lines(self, text, size=10.5, indent=0.0, col_w=None, rgb=(0.1, 0.1, 0.1), font='DZ'):
        width = (col_w or self.w) - indent
        for ln in wrap(text, font, size, width):
            self.need(size * 1.7)
            self.y -= size * 1.55
            _fill(self.c, rgb)
            self.c.setFont(font, size)
            self.c.drawString(self.x + indent, self.y, ln)
        self.y -= 2

    def pair_rows(self, heads, pairs):
        half = self.w / 2 - 4
        self.pair_header(heads, half)
        for a, b in pairs:
            la, lb = wrap(a, 'DZ', 10, half), wrap(b, 'DZ', 10.5, half)
            n = max(len(la), len(lb))
            top = self.y
            for j in range(n):
                if self.y - 20 < self.bottom:
                    if j:
                        self.pair_end(half, top)
                    self.new_page()
                    self.pair_header(heads, half)
                    top = self.y
                self.y -= 15
                _fill(self.c, (0.1, 0.1, 0.1))
                if j < len(la):
                    self.c.setFont('DZ', 10)
                    self.c.drawString(self.x, self.y, la[j])
                if j < len(lb):
                    self.c.setFont('DZ', 10.5)
                    self.c.drawString(self.x + half + 8, self.y, lb[j])
            self.pair_end(half, top)
        self.y -= 4

    def pair_header(self, heads, half):
        self.need(36)
        self.y -= 10
        _fill(self.c, GREY)
        self.c.setFont('DZ', 7.5)
        self.c.drawString(self.x, self.y, heads[0] if heads else '')
        self.c.drawString(self.x + half + 8, self.y, heads[1] if len(heads) > 1 else '')
        self.y -= 3
        self.c.setStrokeColor(Color(*LINE))
        self.c.line(self.x, self.y, self.x + self.w, self.y)

    def pair_end(self, half, top):
        self.y -= 5
        self.c.line(self.x, self.y, self.x + self.w, self.y)
        self.c.line(self.x + half + 4, top, self.x + half + 4, self.y)


def build(work, manifest, out, font_name):
    title, items = load_manifest(work, manifest)
    font = register_fonts(work, font_name)
    texts = [t for it in items for p in it['pairs'] for t in p] + [t for it in items for t in it['lines']]
    lacks = missing_chars(texts)
    rel, path = out_path(work, out, f'交付/对照/{title}_对照.pdf')
    path.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(path), pagesize=(PAGE_W, PAGE_H), pageCompression=0)
    c.setTitle(title)
    pages = [0]
    spans = []
    for it in items:
        start = pages[0] + 1
        w = Writer(c, it, pages)
        if it['pairs']:
            w.title(it['pairs_title'])
            w.pair_rows(it['pair_heads'], it['pairs'])
        if it['lines']:
            w.title(it['lines_title'])
            for ln in it['lines']:
                w.lines(ln)
        spans.append((it['no'], start, pages[0]))
        if it is not items[-1]:
            c.showPage()
    c.save()
    extra = [f'第 {n} 页占 PDF 第 {a} 到 {b} 页（文字太多，续到了下一页）' for n, a, b in spans if b > a]
    text = (f'已出 {rel}：{len(items)} 张图，PDF 共 {pages[0]} 页，页头写「第 N 页」，对应清单里的编号，右上角是图的文件名。字体 {font}。')
    if extra:
        text += '\n' + '；'.join(extra) + '。'
    if lacks:
        text += f'\n注意：字体 {font} 里没有这些字，PDF 里会画成方块：{"".join(lacks[:40])}。换个字体（--font）再出一遍。'
    return text, lacks
