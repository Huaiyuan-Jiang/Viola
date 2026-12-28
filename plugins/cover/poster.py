"""图文海报。文字和素材由项目提供，按 A4 印刷尺寸排版。"""
import json
import sys

from . import traced
from .common import Bad, IMAGE_EXTS, find_font, inside

try:
    from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps
except ImportError:
    Image = ImageChops = ImageDraw = ImageFont = ImageOps = None

SIZE = (2480, 3508)
COLORS = ('#b94329', '#207d70', '#97542e', '#3f6898', '#b0375b', '#656941')
USAGE = 'cover poster 内容.json --out 交付/海报名'
FIELDS = ('只必填标题。标题和说明可写一段文字或按行写成数组，每行最多 256 个字符，最多 40 行。可选标签、副标题、日期、口号、标志和底图。'
          '示例写图片路径数组，最多 24 张，可配示例标题。示例配色默认原色，给深色线稿依次上色才写「轮换」。'
          '标志和底图写图片路径。可选标志范围和底图范围，填左、上、右、下在原图中的比例数组。')


def content(work, source):
    _, path = inside(work, source)
    if path.suffix.lower() != '.json' or path.stat().st_size > 65536:
        raise Bad('海报内容请用不超过 64 KB 的 JSON 文件。')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (ValueError, RecursionError):
        raise Bad('海报内容读不出来。' + FIELDS)
    if not isinstance(data, dict) or '标题' not in data:
        raise Bad(FIELDS)
    for key, value in data.items():
        parent = {'标志范围': '标志', '底图范围': '底图', '示例标题': '示例', '示例配色': '示例'}.get(key)
        if parent:
            if not data.get(parent):
                raise Bad(f'「{key}」需要同时提供「{parent}」。')
            if key.endswith('范围'):
                continue
        if key in ('标题', '说明'):
            values = value if isinstance(value, list) else [value]
            data[key] = values
        elif key == '示例':
            if not isinstance(value, list) or len(value) > 24:
                raise Bad('示例请用不超过 24 张图片的路径数组。')
            if not value:
                continue
            values = value
        elif key in ('标志', '底图', '标签', '副标题', '日期', '口号', '示例标题', '示例配色'):
            values = [value]
        else:
            raise Bad(f'不认识「{key}」。' + FIELDS)
        if not values or len(values) > 40 or not all(
                isinstance(v, str) and v.strip() and len(v) <= 256 and v.isprintable() for v in values):
            raise Bad(f'请检查「{key}」，每项限 256 个字符，最多 40 行。')
    if data.get('示例配色', '原色') not in ('原色', '轮换'):
        raise Bad('示例配色请写「原色」或「轮换」。')
    return data


def photo(work, name, box=None, guess=True):
    _, path = inside(work, name, guess=guess)
    if path.suffix.lower() not in IMAGE_EXTS:
        raise Bad('请用普通图片。')
    try:
        with Image.open(path, formats=('PNG', 'JPEG', 'WEBP', 'BMP', 'TIFF')) as src:
            if src.width * src.height > 24000000:
                raise Bad('图片超过 2400 万像素，请先缩小。')
            im = ImageOps.exif_transpose(src).convert('RGBA')
    except (Image.DecompressionBombError, ValueError, OSError, SyntaxError):
        raise Bad(f'读不出图片「{name}」，请检查格式和尺寸。')
    if box is None:
        return im
    if not (isinstance(box, list) and len(box) == 4 and
            all(type(x) in (float, int) and 0 <= x <= 1 for x in box)):
        raise Bad('裁切范围请写四个 0 到 1 的比例。')
    coords = [round(x * side) for x, side in zip(box, im.size * 2)]
    if coords[0] >= coords[2] or coords[1] >= coords[3]:
        raise Bad('裁切范围没有宽度或高度，请按左、上、右、下填写。')
    return im.crop(coords)


def logo_image(work, data):
    if '标志' not in data:
        return None
    logo = photo(work, data['标志'], data.get('标志范围'), guess=False)
    if '标志范围' in data:
        # 从参考稿截来的标志只清理与四角连通的浅色纸底，保留标志内部的白字。
        paper = logo.convert('RGB')
        edges = ((0, 0), (0, logo.height - 1), (logo.width - 1, 0),
                 (logo.width - 1, logo.height - 1))
        for x, y in edges:
            if min(paper.getpixel((x, y))) > 195:
                ImageDraw.floodfill(paper, (x, y), (0, 255, 1), thresh=45)
        diff = ImageChops.difference(paper, logo.convert('RGB'))
        mask = diff.convert('L').point(lambda v: 0 if v else 255)
        logo.putalpha(ImageChops.multiply(logo.getchannel('A'), mask))
    logo.thumbnail(SIZE, Image.Resampling.LANCZOS)
    return logo


def examples(work, data):
    for i, name in enumerate(data.get('示例', [])):
        src = photo(work, name)
        if data.get('示例配色') != '轮换':
            if not src.getchannel('A').getbbox():
                raise Bad(f'第 {i + 1} 个示例完全透明。')
            yield src
            continue
        white = Image.new('RGB', src.size, 'white')
        white.paste(src, mask=src.getchannel('A'))
        mask = ImageOps.invert(white.convert('L')).point(lambda v: 0 if v < 16 else v)
        if not mask.getbbox():
            raise Bad(f'第 {i + 1} 个示例没有可见图案。')
        mask = mask.crop(mask.getbbox())
        ink = Image.new('RGBA', mask.size, COLORS[i % len(COLORS)])
        ink.putalpha(mask)
        yield ink


def grid(images, width, height, gap):
    """按图片实际宽高比挑占用面积最大的排法，末行居中。"""
    best, choice = 0, None
    for cols in range(1, len(images) + 1):
        rows = (len(images) + cols - 1) // cols
        w = (width - (cols - 1) * gap) // cols
        h = (height - (rows - 1) * gap) // rows
        if min(w, h) < 1:
            continue
        area = sum(min(w / im.width, h / im.height) ** 2 * im.width * im.height for im in images)
        if area > best:
            best, choice = area, (cols, w, h)
    if choice is None:
        raise Bad('图片排不下，请减少示例。')
    return choice


def text_block(font, lines, size, width, key):
    """按实测字形排版。标题和正文可折行，短标签等保持一行。"""
    # 单段标题先尝试整行放下，过小才折行。用户给了多行就保留分行。
    wrap = key == '说明'
    index = 0
    if sys.platform == 'darwin':   # 苹果的字体合集头一个不一定是简体、粗的
        from .render import _font_index
        index = _font_index(font)
    minimum = max(38, size // 2) if key == '标题' and len(lines) == 1 else 38
    while True:
        face = ImageFont.truetype(font, size, index=index)
        if key == '标题' and len(lines) == 1 and size == minimum:
            wrap = True
        fitted = []
        for line in lines:
            while line:
                left, top, right, bottom = face.getbbox(line)
                if right - left <= width:
                    fitted.append((line, left, top, right, bottom))
                    break
                if not wrap:
                    break
                if len(fitted) * size > SIZE[1]:
                    # 这一档字号已经放不下，调用方会用更小字号重新试排。
                    return None
                lo, hi = 0, len(line)
                while hi - lo > 1:
                    mid = (hi + lo) // 2
                    l, _, r, _ = face.getbbox(line[:mid])
                    if r - l <= width:
                        lo = mid
                    else:
                        hi = mid
                if not lo:
                    return None
                # 末行太短时平分最后两行，优先在标点或词间折行。
                if len(line) - lo < lo // 2:
                    lo = (len(line) + 1) // 2
                for end in range(lo, lo * 3 // 4, -1):
                    if line[end - 1] in '，。；！？、':
                        lo = end
                        break
                if line[lo - 1].isascii() and line[lo].isascii():
                    space = line.rfind(' ', 1, lo + 1)
                    if space > 0:
                        lo = space
                while lo > 1 and (line[lo] in '。、，；：！？）》”' or line[lo - 1] in '《（“'):
                    lo -= 1
                part = line[:lo].rstrip()
                if part:
                    fitted.append((part, *face.getbbox(part)))
                line = line[lo:].lstrip()
        if wrap or len(fitted) == len(lines):
            step = max(size, max(b - t for _, _, t, _, b in fitted)) + size // 4
            return face, fitted, step
        if size == minimum:
            return None
        size = max(minimum, size - max(1, size // 12))


def layout(work, data):
    page = Image.new('RGB', SIZE, '#fff8ea')
    draw = ImageDraw.Draw(page)
    font = str(find_font(work))
    width, height = SIZE
    margin = width // 16
    inner = width - 2 * margin
    logo = logo_image(work, data)
    scene = photo(work, data['底图'], data.get('底图范围')) if '底图' in data else None
    if scene:
        scene.thumbnail(SIZE, Image.Resampling.LANCZOS)
    images = []
    for image in examples(work, data):
        # 不把整组原尺寸照片常驻内存。
        side = inner if len(data['示例']) < 4 else 1200
        image.thumbnail((side, side), Image.Resampling.LANCZOS)
        images.append(image)
    navy, green, rust = '#173545', '#116455', '#ad381e'
    styles = {'标题': (206, navy), '标签': (88, rust), '副标题': (100, green),
              '说明': (76, navy), '日期': (84, green), '示例标题': (80, rust), '口号': (90, green)}
    order = ['标志', '标签', '标题', '副标题', '说明', '日期', '示例标题', '示例', '口号']
    keys = [k for k in order if data.get(k)]
    # 先按原比例给底图和图组预留空间，再让全部文字等比缩放。
    footer = min(max(2, round(width * scene.height / scene.width)), height * 2 // 5) if scene else 0
    gallery = min(height // 2, round(inner * (len(images) ** .5) / 4))
    for scale in range(135, 39, -5):
        gap = scale * 3 // 5
        blocks = {}
        sizes = {}
        for key in keys:
            if key == '标志':
                sizes[key] = scale * 3
            elif key == '示例':
                sizes[key] = min(gallery, gallery * scale // 90)
            else:
                size, _ = styles[key]
                lines = data[key] if isinstance(data[key], list) else [data[key]]
                block = text_block(font, lines, max(38, size * scale // 100), inner - gap * 2, key)
                if not block:
                    if scale == 40:
                        raise Bad(f'「{key}」排不下，请缩短或换行。')
                    break
                blocks[key] = block
                _, fitted, step = block
                sizes[key] = step * len(fitted) + (gap if key == '日期' else 0)
        if len(sizes) < len(keys):
            continue
        foot = min(footer, footer * scale // 80)
        spare = height - foot - sum(sizes.values()) - gap * (len(keys) - 1) - 2 * margin
        if spare >= 0:
            break
    else:
        raise Bad('内容超过一张 A4 纸的可用空间，请精简文字或减少图片。')

    def place(im, x, y, w, h):
        ratio = min(w / im.width, h / im.height)
        dims = (max(1, round(im.width * ratio)), max(1, round(im.height * ratio)))
        fit = im.resize(dims, Image.Resampling.LANCZOS)
        page.paste(fit, (x + (w - fit.width) // 2, y + (h - fit.height) // 2), fit)

    if images:
        bonus = spare * 2 // 3
        sizes['示例'] += bonus
        spare -= bonus
    extra = min(spare // (len(keys) + 1), gap * 2)
    y = margin + (spare - extra * (len(keys) - 1)) // 2
    for key in keys:
        h = sizes[key]
        if key == '标志':
            place(logo, margin, y, inner, h)
        elif key == '示例':
            cols, cw, ch = grid(images, inner, h, gap)
            for i, image in enumerate(images):
                row, col = divmod(i, cols)
                count = min(cols, len(images) - row * cols)
                x = (width - count * cw - (count - 1) * gap) // 2
                place(image, x + col * (cw + gap), y + row * (ch + gap), cw, ch)
        else:
            face, fitted, step = blocks[key]
            color = styles[key][1]
            if key == '日期':
                draw.rounded_rectangle((margin, y, width - margin, y + h - 1), gap, color)
                color = 'white'
            top = y + (h - len(fitted) * step) // 2
            for line, l, t, r, b in fitted:
                draw.text(((width - l - r) // 2, top + (step - t - b) // 2), line, fill=color, font=face)
                top += step
        y += h + gap + extra
    if scene:
        place(scene, 0, height - foot, width, foot)
    return page


def run(args, ctx):
    if len(args) != 3 or args[1] != '--out' or not args[2].strip():
        raise Bad(USAGE + '。' + FIELDS)
    work = ctx['work']
    targets = [inside(work, args[2] + suffix, must=False)
               for suffix in ('_A4_300dpi.png', '_A4打印版.pdf')]
    targets.append(inside(work, '.creator/scratch/' + targets[0][1].stem + '_核对.jpg', must=False))
    for rel, path in targets:
        if path.exists():
            raise Bad(f'{rel} 已存在，请换一个输出名。')
    if Image is None:
        raise Bad('排海报需要 Pillow，请先运行 python -m pip install pillow 安装后再试。')
    page = layout(work, content(work, args[0]))
    for (rel, path), fmt in zip(targets, ('PNG', 'PDF', 'JPEG')):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('xb') as dest:
            if fmt == 'JPEG':
                page.thumbnail((1000, 1415))
            page.save(dest, fmt, dpi=(300, 300), quality=95)
        if fmt != 'PDF':
            traced.made(work, path, '海报')
    return '已排好 A4 海报，2480×3508 像素，300 DPI。' + '、'.join(r for r, _ in targets) + '。请看核对小图，确认文字和图片齐全、清晰。', 0
