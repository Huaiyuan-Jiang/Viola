"""刻度和构图数字共用从缩图到原图像素的映射，刻度只画在副本上。"""

from functools import lru_cache
from pathlib import Path

from . import media
from .clean import cv2, np

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except ImportError:
    Image = None


@lru_cache(maxsize=1)
def detector():
    # OpenCV 在中文路径上可能打不开级联文件。
    source = Path(cv2.data.haarcascades) / 'haarcascade_frontalface_default.xml'
    fs = cv2.FileStorage(source.read_text('utf8'), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
    model = cv2.CascadeClassifier()
    if model.read(fs.getFirstTopLevelNode()) and not model.empty():
        return model
    raise ValueError('人脸模型不可用')


def edge(gray):
    result = {}
    for label, side in zip(('上', '右', '下', '左'), (gray, gray.T[::-1], gray[::-1], gray.T)):
        for name, mask in [('白', side > 232), ('黑', side < 23)]:
            hits = np.flatnonzero(mask.mean(axis=1) < 0.91)
            n = int(hits[0]) if len(hits) else len(side)
            if n >= 0.035 * len(side):
                result[label] = f'{name}边占 {n/len(side):.1%}'
    return result


def pupils(gray):
    # 漫画近景的瞳孔和亮眼白。只给构图候选框，不确认人物身份。
    h, w = gray.shape
    dots = []
    for x, y, u, v, n in cv2.connectedComponentsWithStats((gray < 65).astype('uint8'))[2][1:].tolist():
        if (
            not max(4, 0.012 * min(w, h)) <= v < 0.09 * min(w, h)
            or not 0.50 * v < u < 1.5 * v
            or n < 0.56 * u * v
        ):
            continue
        if (gray[y : y + v, max(0, x - u) : x + 2 * u] > 140).mean() > 0.22:
            dots.append((x + u / 2, y + v / 2, v))
    for i, (x, y, b) in enumerate(dots[:48]):
        for u, v, d in dots[i + 1 : 48]:
            span = abs(x - u)
            if (
                4 * max(b, d) < span < 9 * min(b, d)
                and span > 0.10 * min(w, h)
                and abs(y - v) < 0.24 * span
                and min(b, d) > 0.65 * max(b, d)
            ):
                cx, cy = (x + u) / 2, (y + v) / 2
                l, t = max(0, int(cx - 1.2 * span)), max(0, int(cy - span))
                yield l, t, min(w, round(cx + 1.2 * span)) - l, min(h, round(cy + 1.8 * span)) - t


def composition(im, region):
    if cv2 is None:
        return {'state': '未核。缺 OpenCV 或 NumPy。'}
    small = im.convert('RGB')
    small.thumbnail((480, 480))
    w, h = small.size
    if min(w, h) < 24:
        return {'state': '未核。画面太小，请放大后再看。'}
    g = np.asarray(small)
    gray = cv2.cvtColor(g, cv2.COLOR_RGB2GRAY)
    x, y, a, b = region

    def rect(box):
        i, j, u, v = map(int, box)
        return [
            x + round(i * a / w),
            y + round(j * b / h),
            x + round((i + u) * a / w),
            y + round((j + v) * b / h),
        ]

    try:
        faces = [rect(q) for q in detector().detectMultiScale(gray, 1.1, 5, minSize=(24, 24))]
        for p in pupils(gray):
            l, t, r, d = rect(p)
            # 小框只盖住下巴时用覆盖眼睛到下巴的较大框。
            faces = [q for q in faces if not (l <= q[0] < q[2] <= r and t <= q[1] and q[3] <= d + 0.05 * b)]
            faces.append([l, t, r, d])
        note = f'有 {len(faces)} 个人脸候选框，待复核' if faces else '没找到人脸，脸部未核'
    except (AttributeError, OSError, ValueError, cv2.error, SystemError):
        faces, note = [], '人脸检测器不可用，脸部未核'
    kind = '人脸'
    if not faces:
        kind = '最大主体'
        rim = np.concatenate((g[0], g[-1], g[:, 0], g[:, -1]))
        bg = np.median(rim, axis=0)
        mask = (np.abs(g - bg).max(axis=2) > 42).astype('uint8')
        stats = cv2.connectedComponentsWithStats(mask)[2][1:].tolist()
        if stats:
            l, t, u, v, n = max(stats, key=lambda r: r[-1])
            if 0.03 * w * h < n < 0.86 * w * h and u * v < 0.96 * w * h:
                faces = [rect((l, t, u, v))]
    touched = []
    for l, t, r, d in faces:
        touched.extend(
            side
            for side, margin, span in zip(
                ('左', '上', '右', '下'), (l - x, t - y, x + a - r, y + b - d), (a, b, a, b)
            )
            if margin < span * 0.02
        )
    return dict(
        state=note + ('' if faces else '。主体未核，请用刻度量框。'),
        subject=kind if faces else None,
        boxes=faces,
        edges=edge(gray),
        touches=sorted(set(touched)),
    )


def ticks(start, length, display):
    step = 1
    while step * display / length < 50:
        step *= 2 if str(step)[0] in '15' else 2.5
    step = int(step)
    return [
        [round((p - start) * display / length), p]
        for p in range(((start + step - 1) // step) * step, start + length, step)
    ]


def draw(im, region, number=None, ruler=True):
    view = im.convert('RGB')
    w, h = view.size
    x, y, a, b = region
    facts = {'region_xywh': list(region), 'display': [w, h], **composition(view, region)}
    pen = ImageDraw.Draw(view, 'RGBA')
    try:
        font = ImageFont.truetype('consolab.ttf', max(11, min(18, w // 24)))
    except OSError:
        font = ImageFont.load_default()

    def label(at, text):
        pen.text(at, str(text), font=font, fill='white', stroke_width=2, stroke_fill='black')

    if ruler:
        facts['x_ticks'] = ticks(x, a, w)
        facts['y_ticks'] = ticks(y, b, h)
        for u, p in facts['x_ticks']:
            pen.line((u, 0, u, h), fill=(0, 210, 235, 135))
            label((max(0, min(w - 40, u + 1)), 0), p)
        for v, p in facts['y_ticks']:
            pen.line((0, v, w, v), fill=(0, 210, 235, 135))
            if v > 16:
                label((0, min(h - 16, v + 1)), p)
    if number is not None:
        label((4, max(0, h - 24)), number)
    return view, facts


def inspect(path, region, save=None, number=None, ruler=True):
    if Image is None:
        raise media.LookError('标注图未核。缺 Pillow，请补齐后重试。')
    with Image.open(path) as src:
        marked, facts = draw(src, region, number, ruler)
    if save:
        marked.save(save, quality=93)
    return facts


def stamp(path, second):
    if Image is None:
        raise media.LookError('缺 Pillow，无法画时间。')
    target = Path(path).with_suffix('.review.jpg')
    with Image.open(path) as src:
        review = src.convert('RGB')
    draw = ImageDraw.Draw(review)
    try:
        font = ImageFont.truetype('consolab.ttf', max(11, min(32, review.width // 26)))
    except OSError:
        font = ImageFont.load_default()
    draw.text((5, 4), f't {second:.3f}s', font=font, fill='white', stroke_width=2, stroke_fill='black')
    review.save(target, quality=93)
    return target.name


def tile(path, target, w, h, number):
    if Image is None:
        raise media.LookError('刻度图未核。缺 Pillow，请补齐后重试。')
    with Image.open(path) as src:
        im = ImageOps.exif_transpose(src)
        original = im.size
        im = ImageOps.contain(im, (w, h))
        view, facts = draw(im, (0, 0, *original), number)
    sheet = Image.new('RGB', (w, h), '#202020')
    dx, dy = (w - view.width) // 2, (h - view.height) // 2
    sheet.paste(view, (dx, dy))
    sheet.save(target, quality=94)
    return dict(number=number, tile_offset=[dx, dy], **facts)
