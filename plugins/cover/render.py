"""封面底图适配、透明模板合成、多色描边文字渲染与体积控制保存。"""
import io
import os
import re
from pathlib import Path

from .common import Bad, find_font, rgb
from .styles import parse_len

try:
    from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps
except ImportError:
    Image = ImageChops = ImageDraw = ImageEnhance = ImageFilter = ImageFont = ImageOps = None

try:
    import numpy as np
except ImportError:
    np = None


try:
    import cv2
except ImportError:
    cv2 = None

FACE_MODELS = {}   # 模型文件路径对载好的模型（载不进来是 None）


def load_cascade(cv2, xml):
    """载 OpenCV 的级联模型文件，载不进来回 None。软件装在带中文的目录里时 OpenCV 按路径打不开模型文件
    （载出来是空的，一用就抛 cv2.error），所以先按字节读出来从内存里载，老版本不认内存再按路径载。"""
    try:
        with open(xml, 'rb') as f:
            store = cv2.FileStorage(f.read().decode('utf-8'), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
        model = cv2.CascadeClassifier()
        if model.read(store.getFirstTopLevelNode()) and not model.empty():
            return model
    except (cv2.error, AttributeError, OSError, UnicodeDecodeError, SystemError):   # 坏模型文件抛的是 SystemError
        pass
    try:
        model = cv2.CascadeClassifier(xml)
    except (cv2.error, SystemError):
        return None
    return None if model.empty() else model


def face_model(cv2):
    """OpenCV 自带的正脸模型，一次命令只载一次；载不进来回 None，这时当作认不出脸。"""
    try:
        xml = os.path.join(cv2.data.haarcascades, 'haarcascade_frontalface_default.xml')
    except AttributeError:   # 有的 OpenCV 不带模型文件
        return None
    if xml not in FACE_MODELS:
        FACE_MODELS[xml] = load_cascade(cv2, xml)
    return FACE_MODELS[xml]


def need_pil():
    if Image is None:
        raise Bad('这台电脑的 Python 没装 Pillow，生成和检查封面图都用不到它不行。先装好再试：python -m pip install pillow。')


def _lanczos():
    res = getattr(Image, 'Resampling', Image)
    return res.LANCZOS


def visible_rgb(image):
    rgba = image.convert('RGBA')
    base = Image.new('RGB', rgba.size, '#202020')
    base.paste(rgba, mask=rgba.getchannel('A'))
    return base


def open_image(path, label='图片'):
    need_pil()
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            return im.convert('RGBA')
    except OSError as error:
        raise Bad(f'{label}「{Path(path).name}」打不开或已损坏（{error}）。确认它是完整的 PNG 或 JPG 图片。')


def _map_boxes(subjects, k, ox, oy, W, H):
    """主体框跟着底图缩放和裁切换算到画布上；换算完不在画布里的部分去掉。"""
    out = []
    for s in subjects or ():
        x0, y0 = max(0.0, s[0] * k - ox), max(0.0, s[1] * k - oy)
        x1, y1 = min(float(W), (s[0] + s[2]) * k - ox), min(float(H), (s[1] + s[3]) * k - oy)
        if x1 - x0 >= 2 and y1 - y0 >= 2:
            out.append([x0, y0, x1, y1])
    return out


def _center_of(subjects, sw, sh):
    """裁切时以第一个主体框（主主体）的中心为准；没给框就是画面正中。"""
    if not subjects:
        return sw / 2.0, sh / 2.0
    x, y, w, h = subjects[0]
    return x + w / 2.0, y + h / 2.0


def _window(src, w, h, x, y, W, H):
    # 同尺寸 resize 原样复制。直接裁切也保留完全透明处的 RGB 和半透明边缘。
    if (w, h) == src.size:
        return src.crop((x, y, x + W, y + H))
    if w * h <= 2 * W * H:
        return src.resize((w, h), _lanczos()).crop((x, y, x + W, y + H))
    # 用取整后的整图宽高反算，四周的 Lanczos 采样仍取原图像素。
    box = (x * src.width / w, y * src.height / h, (x + W) * src.width / w, (y + H) * src.height / h)
    if h > src.height and H < src.height:
        # 长截图放大时仍先横后纵；直接按小窗口缩放会让 Pillow 先纵后横，锐边颜色会变。
        mode = src.mode
        y0, y1 = max(0, int(box[1]) - 4), min(src.height, int(box[3]) + 5)
        band = src.crop((0, y0, src.width, y1))
        if mode == 'RGBA':
            band = band.convert('RGBa')
        band = band.resize((W, band.height), _lanczos(), box=(box[0], 0, box[2], band.height))
        return band.resize((W, H), _lanczos(), box=(0, box[1] - y0, W, box[3] - y0)).convert(mode)
    return src.resize((W, H), _lanczos(), box=box)


def fit_background(src_rgba, W, H, fit='crop', subjects=()):
    """把底图按指定方式放进 W×H 画布，绝不拉伸变形。返回 (RGBA 图, 说明, 主体框在画布上的位置列表)。
    subjects 是底图上的主体框 [(x, y, 宽, 高), ...]：裁切时以它们的中心为准，换算到画布上后交给文字排版去避开。"""
    sw, sh = src_rgba.size
    if sw == W and sh == H:
        return src_rgba.copy(), '尺寸正好一致，原样放入', _map_boxes(subjects, 1.0, 0, 0, W, H)
    lanczos = _lanczos()

    if fit == 'blur':
        # 背景层：等比放大铺满并强模糊压暗
        k_bg = max(W / sw, H / sh)
        bw, bh = max(W, round(sw * k_bg)), max(H, round(sh * k_bg))
        if subjects:
            cx, cy = _center_of(subjects, sw, sh)
            bx0 = int(round(max(0, min(bw - W, cx * k_bg - W / 2))))
            by0 = int(round(max(0, min(bh - H, cy * k_bg - H / 2))))
        else:
            bx0 = (bw - W) // 2
            by0 = (bh - H) // 2
        bg = _window(visible_rgb(src_rgba), bw, bh, bx0, by0, W, H)
        blur_r = max(12, int(min(W, H) * 0.028))
        bg = bg.filter(ImageFilter.GaussianBlur(blur_r))
        bg = ImageEnhance.Brightness(bg).enhance(0.70).convert('RGBA')

        # 前景层：完整保留原图比例放进画布
        k_fg = min(W / sw, H / sh)
        fw, fh = max(1, round(sw * k_fg)), max(1, round(sh * k_fg))
        fg = src_rgba.resize((fw, fh), lanczos)
        fx, fy = (W - fw) // 2, (H - fh) // 2

        # 若前景四周有留白，加一层柔和底影让边缘干净分离
        if fw < W - 4 or fh < H - 4:
            pad = max(16, int(min(W, H) * 0.03))
            sh_mask = Image.new('L', (fw + pad * 2, fh + pad * 2), 0)
            sh_mask.paste(fg.getchannel('A'), (pad, pad))
            sh_mask = sh_mask.filter(ImageFilter.GaussianBlur(pad // 2))
            sh_mask = sh_mask.point(lambda v: int(v * 0.55))
            sh_layer = Image.new('RGBA', sh_mask.size, (0, 0, 0, 0))
            sh_layer.putalpha(sh_mask)
            _composite_clipped(bg, sh_layer, fx - pad, fy - pad + max(4, pad // 4))
        _composite_clipped(bg, fg, fx, fy)
        return bg, f'模糊放大衬底加完整原图（原图 {sw}×{sh}）', _map_boxes(subjects, k_fg, -fx, -fy, W, H)

    # 默认 crop：等比放大铺满画布后按主体居中裁切
    k = max(W / sw, H / sh)
    nw, nh = max(W, round(sw * k)), max(H, round(sh * k))
    if subjects:
        cx, cy = _center_of(subjects, sw, sh)
        x0 = int(round(max(0, min(nw - W, cx * k - W / 2))))
        y0 = int(round(max(0, min(nh - H, cy * k - H / 2))))
        note = f'按主体框居中裁切（原图 {sw}×{sh}）'
    else:
        x0 = (nw - W) // 2
        y0 = (nh - H) // 2
        note = f'居中裁切（原图 {sw}×{sh}）'
    return _window(src_rgba, nw, nh, x0, y0, W, H), note, _map_boxes(subjects, k, x0, y0, W, H)


def check_template(tpl_img, name, sizes):
    """模板要有透明区域，输出尺寸要和模板同比例；不合就直接说，不硬做。"""
    if tpl_img.getchannel('A').getextrema()[0] >= 255:
        raise Bad(f'模板图「{name}」没有任何透明区域（不透明度全是 255），盖上去会把底图完全遮住。请导出带透明窗口的 PNG 模板。')
    tw, th = tpl_img.size
    for w, h, _ in sizes:
        if abs((w / h) - (tw / th)) / (tw / th) > 0.03:
            raise Bad(f'模板图「{name}」尺寸是 {tw}×{th}，和目标尺寸 {w}×{h} 比例不一致，直接缩放会让边框变形。请改用同比例尺寸，或换对应比例的模板 PNG。')


def compose_template(canvas, tpl_img):
    """底图在下、模板盖在上面。模板和画布一样大时原样盖，否则等比缩放到画布大小。"""
    if tpl_img.size != canvas.size:
        tpl_img = tpl_img.resize(canvas.size, _lanczos())
    return Image.alpha_composite(canvas, tpl_img)


def _composite_clipped(base, layer, x, y):
    x, y = int(round(x)), int(round(y))
    l, t = max(0, -x), max(0, -y)
    r, b = min(layer.width, base.width - x), min(layer.height, base.height - y)
    if r <= l or b <= t:
        return
    piece = layer if (l, t, r, b) == (0, 0, layer.width, layer.height) else layer.crop((l, t, r, b))
    base.alpha_composite(piece, (x + l, y + t))


def parse_highlight_items(specs, default_accent):
    """解析 --highlight 参数列表为 [(子串, 十六进制颜色), ...]。"""
    from .common import color_hex
    items = []
    for raw in specs or ():
        for part in str(raw).split(','):
            tok = part.strip()
            if not tok:
                continue
            if ':' in tok and re_match_hex(tok.rsplit(':', 1)[1]):
                word, col = tok.rsplit(':', 1)
                if not word:
                    raise Bad(f'--highlight 「{tok}」冒号前面要写要强调的字。')
                items.append((word, color_hex(col, what='--highlight 颜色')))
            else:
                items.append((tok, default_accent))
    return items


def re_match_hex(s):
    s = s.strip()
    return len(s) in (4, 7) and s.startswith('#') and all(c in '0123456789abcdefABCDEF' for c in s[1:])


def assign_char_colors(title_text, base_color, highlight_items):
    """把标题按换行拆段，并给每个字配上颜色：[[(char, color), ...], ...]。"""
    normalized = str(title_text).replace('\\n', '\n')
    paragraphs = normalized.split('\n')
    out = []
    for para in paragraphs:
        colors = [base_color] * len(para)
        for word, col in highlight_items:
            if not word:
                continue
            start = 0
            while True:
                idx = para.find(word, start)
                if idx < 0:
                    break
                for j in range(idx, idx + len(word)):
                    colors[j] = col
                start = idx + len(word)
        out.append(list(zip(para, colors)))
    return out


def _tokenize_para(para_chars):
    """把一段拆成不轻易打断英文单词/数字的原子片段。"""
    tokens = []
    buf = []
    for ch, col in para_chars:
        is_ascii_word = ch.isascii() and (ch.isalnum() or ch in '._-+')
        if is_ascii_word:
            buf.append((ch, col))
        else:
            if buf:
                tokens.append(buf)
                buf = []
            tokens.append([(ch, col)])
    if buf:
        tokens.append(buf)
    return tokens


def _soft_break(cur, tok):
    """必须断行时，尽量断在空格或换色的地方，别把一个强调词、一个短语从中间劈开。"""
    if not cur or not tok or cur[-1][1] != tok[0][1] or cur[-1][0] == ' ':
        return cur, []
    for i in range(len(cur) - 1, int(len(cur) * 0.4), -1):
        if cur[i - 1][0] == ' ' or cur[i - 1][1] != cur[i][1]:
            head = cur[:i]
            while head and head[-1][0] == ' ':
                head = head[:-1]
            return head, cur[i:]
    return cur, []


def wrap_paragraphs(font, paragraphs, max_w, auto_wrap=True):
    """按 max_w 换行，保持每字颜色。返回 [[(char, color), ...], ...]。"""
    if not auto_wrap:
        return [p for p in paragraphs]
    lines = []
    for para in paragraphs:
        if not para:
            lines.append([])
            continue
        start = len(lines)
        tokens = _tokenize_para(para)
        cur = []
        for tok in tokens:
            cand = cur + tok
            cand_str = ''.join(c for c, _ in cand)
            if not cur or font.getlength(cand_str) <= max_w:
                cur = cand
            elif len(tok) > 1 and font.getlength(''.join(c for c, _ in tok)) > max_w:
                # 单个长英文词/数字比整行还宽，逐字切开
                for item in tok:
                    c2 = cur + [item]
                    if not cur or font.getlength(''.join(c for c, _ in c2)) <= max_w:
                        cur = c2
                    else:
                        lines.append(cur)
                        cur = [item]
            else:
                head, tail = _soft_break(cur, tok)
                lines.append(head)
                tok = tail + tok
                cur = tok if not (len(tok) == 1 and tok[0][0] == ' ') else []
        if cur or not lines:
            lines.append(cur)
        _no_lone_tail(lines, start)
    return lines


def _no_lone_tail(lines, start):
    """这一段自动折行以后最后一行只剩一个字，
    从上一行末尾挪字下来，直到最后一行有两个字；英文词、数字整个挪，不拆开。上一行挪完至少还剩两个字才挪。"""
    if len(lines) - start < 2:
        return
    seen = lambda line: sum(1 for c, _ in line if not c.isspace())   # noqa: E731
    prev, last = lines[-2], lines[-1]
    if seen(last) != 1:
        return
    toks = _tokenize_para(prev)
    while toks and seen(last) < 2:
        tok = toks.pop()
        last = tok + last if tok[-1][0] != ' ' else last
    prev = [x for tok in toks for x in tok]
    while prev and prev[-1][0] == ' ':
        prev = prev[:-1]
    if seen(prev) >= 2:
        lines[-2], lines[-1] = prev, last


_FONT_INDEX = {}


def _font_index(font_path):
    """字体合集（.ttc）里有好几个字体：优先简体中文字形，其次粗体；查过的记下来，免得每次排版都重找。"""
    key = str(font_path)
    if key not in _FONT_INDEX:
        faces = []
        if key.lower().endswith('.ttc'):
            for index in range(10):
                try:
                    faces.append((index, *ImageFont.truetype(key, 20, index=index).getname()))
                except OSError:
                    break
        best, best_score = 0, -1
        for index, family, style in faces or [(0, '', '')]:
            score = (2 if re.search(r'(?:^|\s)(?:SC|CN|GB)(?:\s|$)|Simplified', family) else 0)
            score += 1 if re.search(r'bold|heavy|black|\bW[6-9]\b', style, re.I) else 0
            if score > best_score:
                best, best_score = index, score
        _FONT_INDEX[key] = best
    return _FONT_INDEX[key]


def _load_font_obj(font_path, px):
    try:
        return ImageFont.truetype(str(font_path), max(8, int(round(px))), index=_font_index(font_path))
    except OSError as error:
        raise Bad(f'字体文件「{Path(font_path).name}」打不开（{error}）。请换一个可用的 TTF/OTF/TTC 字体。')


def _measure_lines(font, lines, stroke_px, line_spacing):
    asc, desc = font.getmetrics()
    lh = asc + desc
    gap = lh * line_spacing
    widths = [font.getlength(''.join(c for c, _ in ln)) for ln in lines]
    text_w = max(widths or [0.0])
    n = max(1, len(lines))
    # 用首末行真实 bbox 防止顶部或底部切笔画
    text_h = lh * n + gap * (n - 1)
    return text_w, text_h, widths, lh, gap


def _overlap(a, b):
    return min(a[2], b[2]) - max(a[0], b[0]) > 0 and min(a[3], b[3]) - max(a[1], b[1]) > 0


def _hits(rect, boxes):
    return any(_overlap(rect, b) for b in boxes or ())


def _drawn_faces(gray):
    """漫画近景。有暗色瞳孔、亮眼白、两眼大小接近时，按眼距给额头和下巴留空间。"""
    h, w = gray.shape
    _, _, stats, _ = cv2.connectedComponentsWithStats((gray > 215).astype('uint8'))
    eyes = []
    for x, y, a, b, area in sorted(stats[1:], key=lambda r: -int(r[4]))[:32]:
        x, y, a, b = map(int, (x, y, a, b))
        if not (.055*w < a < .31*w and .9*b < a < 3.6*b and .35*a*b < area < .9*a*b):
            continue
        patch = gray[max(0, y-b//3):y+b, x:x+a]
        if .04 < (patch < 55).mean() < .55:
            eyes.append((x+a/2, y+b/2, a, b))
    for i, (x, y, a, b) in enumerate(eyes):
        for u, v, c, d in eyes[i+1:]:
            gap = abs(u-x)
            if (1.9*max(a,c) < gap < 4.3*min(a,c) and abs(v-y) < gap*.24
                    and min(b,d) > max(b,d)*.6 and gap >= min(h,w)*.22):
                cx, cy = (x+u)/2, (y+v)/2
                yield cx-gap*1.08, cy-gap, cx+gap*1.08, cy+gap*1.55


def protected_areas(canvas, subjects, evidence=None):
    """在裁好尺寸的底图上量，所有框都是左、上、右、下。只给 OpenCV 处理器数组。"""
    W, H = canvas.size
    boxes, note = list(subjects), ''
    if cv2 is None or np is None:
        return boxes, '未安装 OpenCV 或 NumPy，未自动检查人脸和主体'
    small = visible_rgb(canvas)
    small.thumbnail((640, 640))
    w, h = small.size
    if min(w, h) < 32:
        return boxes, '画面太小，未自动检查人脸和主体'
    pixels = np.asarray(small)
    gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
    try:
        model = face_model(cv2)
        if model is None:
            raise OSError('正脸检测器载不进来')
        edge = max(24, min(w, h)//12)
        faces = [(x-.09*a, y-.16*b, x+1.09*a, y+1.27*b)
                 for x, y, a, b in model.detectMultiScale(gray, 1.1, 5, minSize=(edge,edge))]
    except (cv2.error, AttributeError, OSError):
        faces, note = [], '正脸检测器不可用'
    faces.extend(_drawn_faces(gray))
    if evidence is not None:
        evidence["face_count"] = len(faces)
    regions = list(faces)
    if not subjects:
        # 纯色背景下的独立物体。画面四边颜色不一致时不根据颜色猜主体。
        rim = np.concatenate((pixels[0], pixels[-1], pixels[:,0], pixels[:,-1]))
        bg = np.median(rim, axis=0)
        if (np.abs(rim-bg).max(axis=1) < 22).mean() > .9:
            mask = (np.abs(pixels-bg).max(axis=2) > 42).astype('uint8')
            _, _, stats, _ = cv2.connectedComponentsWithStats(mask)
            for x, y, a, b, area in stats[1:]:
                if .05*w*h < area < .8*w*h and min(a,b) > .12*min(w,h):
                    regions.append((x,y,x+a,y+b))
    for l, t, r, b in regions:
        boxes.append([max(0, int(l*W/w)), max(0, int(t*H/h)), min(W, int(r*W/w+.99)), min(H, int(b*H/h+.99))])
    if faces:
        note = '、'.join(filter(None, (note, '已给检测到的脸部留出空间')))
    elif regions:
        note = '、'.join(filter(None, (note, '已避开与背景分离的主体')))
    elif not boxes:
        note = '、'.join(filter(None, (note, '未识别出人脸或独立主体，可用 --subject 补框')))
    return boxes, note


def reserve_title(canvas, boxes, top):
    """人脸占满底图时缩小整张图，另一端留给标题，空边用模糊暗底。"""
    W, H = canvas.size
    w, h = round(W*.72), round(H*.72)
    x, y = (W-w)//2, H-h if top else 0
    bg = canvas.resize((max(1,W//8), max(1,H//8))).filter(ImageFilter.GaussianBlur(max(2,min(W,H)/160)))
    bg = ImageEnhance.Brightness(bg).enhance(.43).resize((W,H))
    bg.alpha_composite(canvas.resize((w,h), _lanczos()), (x,y))
    return bg, [[x+int(l*w/W), y+int(t*h/H), x+round(r*w/W), y+round(b*h/H)] for l, t, r, b in boxes]


def draw_title(canvas, work, style, title_text, highlight_items, avoid=(), stay=False):
    """把多行、支持局部强调色的标题画到 canvas（RGBA）上，返回 (canvas, layout_info)。
    avoid 是主体框在画布上的位置 [[x0, y0, x1, y1], ...]；给了的话，文字压住它时会自动换位置，放不下就缩字号。
    stay 为真表示位置是用户点名指定的：先守着这个位置缩字号，缩到最小还压住才换位置。"""
    need_pil()
    W, H = canvas.size
    clean_title = str(title_text or '').strip()
    if not clean_title:
        return canvas, None

    font_path = find_font(work, style.get('font', ''))
    pos = style['position']
    box_cfg = style['box']
    sh_cfg = style['shadow']

    margin_x = parse_len(pos['margin_x'], W, what='margin_x')
    margin_y = parse_len(pos['margin_y'], H, what='margin_y')
    box_pad_x = parse_len(box_cfg['padding_x'], W, what='box.padding_x') if box_cfg['enabled'] else 0.0
    box_pad_y = parse_len(box_cfg['padding_y'], H, what='box.padding_y') if box_cfg['enabled'] else 0.0

    start_px = max(12.0, parse_len(style['font_size'], W, what='font_size', allow_zero=False))
    min_px = max(10.0, min(start_px, parse_len(style['min_font_size'], W, what='min_font_size', allow_zero=False)))

    paragraphs = assign_char_colors(clean_title, style['color'], highlight_items)
    max_lines = int(style.get('max_lines') or 0)

    h_align = pos['horizontal']
    v_align = pos['vertical']
    vs = [v_align] + [v for v in ('top', 'bottom', 'center') if v != v_align]
    hs = [h_align] + [h for h in ('left', 'center', 'right') if h != h_align]

    def place(block_w, block_h, v, h):
        if h == 'left':
            x = margin_x + box_pad_x
        elif h == 'right':
            x = W - margin_x - box_pad_x - block_w
        else:
            x = (W - block_w) / 2.0
        if v == 'top':
            y = margin_y + box_pad_y
        elif v == 'center':
            y = (H - block_h) / 2.0
        else:
            y = H - margin_y - box_pad_y - block_h
        return x, y

    def blocked(x, y, w, h):
        pad = max(2, round(min(W, H)*.02))
        full = box_cfg['enabled'] and box_cfg['full_width']
        return _hits((0 if full else x-box_pad_x-pad, y-box_pad_y-pad,
                      W if full else x+w+box_pad_x+pad, y+h+box_pad_y+pad), avoid)

    def pick_place(block_w, block_h, only_here):
        """按样式放在指定位置；压住主体框就先在本来的那一行里换左右，再换上下。返回 (x, y, 换到了哪里, 是否还压着)。"""
        x, y = place(block_w, block_h, v_align, h_align)
        if not blocked(x, y, block_w, block_h):
            return x, y, '', False
        if not only_here:
            for v in vs:
                for h in hs:
                    x, y = place(block_w, block_h, v, h)
                    if not blocked(x, y, block_w, block_h):
                        return x, y, f'{v_align}/{h_align}→{v}/{h}', False
        return *place(block_w, block_h, v_align, h_align), '', True

    def search(only_here):
        """从大到小找一个放得下的大小。only_here 为真时只在样式指定的位置放。"""
        px = start_px
        while True:
            font = _load_font_obj(font_path, px)
            stroke_px = max(0, int(round(parse_len(style['stroke_width'], px, what='stroke_width'))))
            avail_w = max(24.0, W - 2.0 * margin_x - 2.0 * box_pad_x - 2.0 * stroke_px)
            avail_h = max(24.0, H - 2.0 * margin_y - 2.0 * box_pad_y - 2.0 * stroke_px)
            lines = wrap_paragraphs(font, paragraphs, avail_w, auto_wrap=style['auto_wrap'])
            text_w, text_h, widths, lh, gap = _measure_lines(font, lines, stroke_px, style['line_spacing'])
            # 文本块整体包络（含描边）
            block_w = text_w + 2.0 * stroke_px
            block_h = text_h + 2.0 * stroke_px
            block_x, block_y, moved, covers = pick_place(block_w, block_h, only_here)
            fits = (text_w <= avail_w + 1.0 and text_h <= avail_h + 1.0
                    and (max_lines == 0 or len(lines) <= max_lines) and not covers)
            chosen = (px, font, stroke_px, lines, text_w, widths, lh, gap, block_w, block_h, block_x, block_y, moved, covers)
            if not style['auto_shrink'] or fits or px <= min_px:
                return chosen
            next_px = max(min_px, px - max(2.0, px * 0.06))
            if next_px >= px:
                return chosen
            px = next_px

    chosen = search(stay)
    if stay and chosen[-1]:
        # 指定的位置缩到最小也压住主体，这才换位置
        chosen = search(False)
    px, font, stroke_px, lines, text_w, widths, lh, gap, block_w, block_h, block_x, block_y, moved, covers = chosen

    # 可选半透明底条
    if box_cfg['enabled']:
        bx0 = 0.0 if box_cfg['full_width'] else max(0.0, block_x - box_pad_x)
        bx1 = float(W) if box_cfg['full_width'] else min(float(W), block_x + block_w + box_pad_x)
        by0 = max(0.0, block_y - box_pad_y)
        by1 = min(float(H), block_y + block_h + box_pad_y)
        rad = 0.0 if box_cfg['full_width'] else float(box_cfg['radius'])
        box_layer = Image.new('RGBA', (W, H), (0, 0, 0, 0))
        bd = ImageDraw.Draw(box_layer)
        box_rgba = rgb(box_cfg['color'], int(round(box_cfg['alpha'] * 255)))
        if rad > 0:
            bd.rounded_rectangle([bx0, by0, bx1, by1], radius=rad, fill=box_rgba)
        else:
            bd.rectangle([bx0, by0, bx1, by1], fill=box_rgba)
        canvas = Image.alpha_composite(canvas, box_layer)

    # 先统一画描边遮罩，再画阴影，最后按颜色分批画填色，避免相邻字描边压住前一字的字心
    strokes, fills = [], []
    probe_draw = ImageDraw.Draw(Image.new('L', (1, 1), 0))
    ink_boxes = []

    for idx, line_chars in enumerate(lines):
        line_str = ''.join(c for c, _ in line_chars)
        lw = widths[idx]
        if h_align == 'left':
            lx = block_x + stroke_px
        elif h_align == 'right':
            lx = block_x + block_w - stroke_px - lw
        else:
            lx = block_x + stroke_px + (text_w - lw) / 2.0
        ly = block_y + stroke_px + idx * (lh + gap)

        if line_str:
            ink_boxes.append(probe_draw.textbbox((lx, ly), line_str, font=font, stroke_width=stroke_px))
        if stroke_px > 0 and line_str:
            strokes.append((lx, ly, line_str))

        # 把同色连续字合成一段，保持字距一致
        runs = []
        pos_i = 0
        while pos_i < len(line_chars):
            col = line_chars[pos_i][1]
            j = pos_i + 1
            while j < len(line_chars) and line_chars[j][1] == col:
                j += 1
            runs.append((pos_i, j, col))
            pos_i = j
        for i0, i1, col in runs:
            seg = line_str[i0:i1]
            if not seg:
                continue
            rx = lx + font.getlength(line_str[:i0])
            fills.append((rx, ly, seg, col))

    # 先量每段实际墨迹，给偏移和三次盒式模糊留边。贴回时还原整图坐标。
    ox = int(round(parse_len(sh_cfg['offset_x'], px, what='shadow.offset_x', allow_neg=True))) if sh_cfg['alpha'] > 0 else 0
    oy = int(round(parse_len(sh_cfg['offset_y'], px, what='shadow.offset_y', allow_neg=True))) if sh_cfg['alpha'] > 0 else 0
    blur_r = parse_len(sh_cfg['blur'], px, what='shadow.blur') if sh_cfg['alpha'] > 0 else 0
    bounds = ink_boxes + [probe_draw.textbbox((x, y), text, font=font) for x, y, text, _ in fills]
    pad = 5 + int(4 * blur_r) + max(abs(ox), abs(oy))
    left, top, right, bottom = 0, 0, W, H
    if bounds:
        left = max(0, int(min(b[0] for b in bounds)) - pad)
        top = max(0, int(min(b[1] for b in bounds)) - pad)
        right = min(W, int(max(b[2] for b in bounds)) + pad)
        bottom = min(H, int(max(b[3] for b in bounds)) + pad)
    if right <= left or bottom <= top:
        left, top, right, bottom = 0, 0, W, H
    base = canvas
    canvas = base.crop((left, top, right, bottom))
    size = canvas.size
    stroke_mask = Image.new('L', size, 0)
    sd = ImageDraw.Draw(stroke_mask)
    for x, y, text in strokes:
        sd.text((x - left, y - top), text, font=font, fill=255, stroke_width=stroke_px, stroke_fill=255)
    fill_masks = {}
    for x, y, text, col in fills:
        if col not in fill_masks:
            fill_masks[col] = Image.new('L', size, 0)
        ImageDraw.Draw(fill_masks[col]).text((x - left, y - top), text, font=font, fill=255)

    # 合并阴影基底：若有描边用描边遮罩，否则用全部填色遮罩
    union_mask = stroke_mask if stroke_px > 0 else Image.new('L', size, 0)
    if stroke_px == 0:
        for fm in fill_masks.values():
            union_mask = _max_mask(union_mask, fm)

    if sh_cfg['alpha'] > 0:
        sh_alpha = Image.new('L', size, 0)
        sh_alpha.paste(union_mask, (ox, oy))
        if blur_r > 0:
            sh_alpha = sh_alpha.filter(ImageFilter.GaussianBlur(blur_r))
        a_scale = float(sh_cfg['alpha'])
        sh_alpha = sh_alpha.point(lambda v: int(v * a_scale + 0.5))
        sh_layer = Image.new('RGBA', size, rgb(sh_cfg['color'], 0))
        sh_layer.putalpha(sh_alpha)
        canvas = Image.alpha_composite(canvas, sh_layer)

    if stroke_px > 0:
        st_layer = Image.new('RGBA', size, rgb(style['stroke_color'], 0))
        st_layer.putalpha(stroke_mask)
        canvas = Image.alpha_composite(canvas, st_layer)

    for col, fm in fill_masks.items():
        fl_layer = Image.new('RGBA', size, rgb(col, 0))
        fl_layer.putalpha(fm)
        canvas = Image.alpha_composite(canvas, fl_layer)

    # 计算实际渲染出来的文字精确像素框（含描边；ink_boxes 记录未裁切前的真实墨迹范围）
    if ink_boxes:
        unclipped_box = [
            min(b[0] for b in ink_boxes),
            min(b[1] for b in ink_boxes),
            max(b[2] for b in ink_boxes),
            max(b[3] for b in ink_boxes),
        ]
    else:
        unclipped_box = [int(round(block_x)), int(round(block_y)), int(round(block_x + block_w)), int(round(block_y + block_h))]
    bbox_mask = union_mask
    for fm in fill_masks.values():
        bbox_mask = _max_mask(bbox_mask, fm)
    actual_bbox = bbox_mask.getbbox()
    if actual_bbox is None:
        actual_bbox = tuple(unclipped_box)
    else:
        actual_bbox = tuple(v + delta for v, delta in zip(actual_bbox, (left, top, left, top)))
    result = base.copy()
    result.paste(canvas, (left, top))
    canvas = result

    info = {
        'font_file': font_path.name,
        'font_px': round(px, 1),
        'start_px': round(start_px, 1),
        'paint_box': [int(bx0), int(by0), int(bx1)+1, int(by1)+1] if box_cfg['enabled'] else None,
        'stroke_px': stroke_px,
        'lines': [''.join(c for c, _ in ln) for ln in lines],
        'text_box': list(actual_bbox),
        'intended_box': unclipped_box,
        'text_color': style['color'],
        'stroke_color': style['stroke_color'],
        'has_box': bool(box_cfg['enabled']),
        'box_color': box_cfg['color'] if box_cfg['enabled'] else None,
        'box_alpha': box_cfg['alpha'] if box_cfg['enabled'] else 0.0,
        'subject_boxes': [[round(v) for v in b] for b in avoid or ()],
        'covers_subject': covers,
        'moved': moved,
    }
    return canvas, info


def _max_mask(a, b):
    if np is not None:
        arr = np.maximum(np.asarray(a, dtype=np.uint8), np.asarray(b, dtype=np.uint8))
        return Image.fromarray(arr, 'L')
    return ImageChops.lighter(a, b)


def save_cover(rgba_img, out_path, fmt, max_kb=None):
    """保存成 JPG 或 PNG；若指定了 --max-kb 且超标，自动降质量/量化压缩。"""
    need_pil()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = fmt.lower()
    max_bytes = int(max_kb * 1024) if max_kb is not None else None

    if fmt in ('jpg', 'jpeg'):
        rgb_img = visible_rgb(rgba_img)
        best_data = None
        used_q = 95
        sub = 0
        buf = io.BytesIO()
        rgb_img.save(buf, format='JPEG', quality=95, optimize=True, subsampling=0)
        best_data = buf.getvalue()
        if max_bytes is not None and len(best_data) > max_bytes:
            # 二分查找在体积上限内能保留的最高质量
            lo, hi = 15, 94
            chosen = None
            chosen_q = lo
            while lo <= hi:
                mid = (lo + hi) // 2
                s_val = 2 if mid < 85 else 0
                b = io.BytesIO()
                rgb_img.save(b, format='JPEG', quality=mid, optimize=True, subsampling=s_val)
                raw = b.getvalue()
                if len(raw) <= max_bytes:
                    chosen = raw
                    chosen_q = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            if chosen is not None:
                best_data = chosen
                used_q = chosen_q
            else:
                b = io.BytesIO()
                rgb_img.save(b, format='JPEG', quality=12, optimize=True, subsampling=2)
                best_data = b.getvalue()
                used_q = 12
        out_path.write_bytes(best_data)
        over = max_bytes is not None and len(best_data) > max_bytes
        return {'bytes': len(best_data), 'quality': used_q, 'over_limit': over, 'note': f'JPG 质量 {used_q}'}

    # PNG
    buf = io.BytesIO()
    rgba_img.save(buf, format='PNG', optimize=True, compress_level=9)
    best_data = buf.getvalue()
    note = 'PNG 无损'
    if max_bytes is not None and len(best_data) > max_bytes:
        # 逐级减色量化以压缩 PNG 体积
        for colors in (256, 192, 128, 64, 32, 16, 8):
            method = Image.Quantize.FASTOCTREE if rgba_img.mode == 'RGBA' else Image.Quantize.MEDIANCUT
            q_img = rgba_img.quantize(colors=colors, method=method, dither=Image.Dither.FLOYDSTEINBERG)
            b = io.BytesIO()
            q_img.save(b, format='PNG', optimize=True, compress_level=9)
            cand = b.getvalue()
            if len(cand) < len(best_data):
                best_data = cand
                note = f'PNG 索引色减至 {colors} 色'
            if len(cand) <= max_bytes:
                break
    out_path.write_bytes(best_data)
    over = max_bytes is not None and len(best_data) > max_bytes
    return {'bytes': len(best_data), 'quality': None, 'over_limit': over, 'note': note}
