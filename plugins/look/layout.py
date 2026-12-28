"""按时间线镜头中点量字层和贴图。口径与 shell/cut/model.js、text.js 一致。"""

import hashlib
import json
import math
import re
from functools import lru_cache
from itertools import combinations
from pathlib import Path
from time import monotonic

from . import clean, media, traced

try:
    from PIL import Image, ImageFont
except ImportError:
    Image = ImageFont = None


def number(x):
    n = float(x)
    if not math.isfinite(n):
        raise ValueError('坐标或时间不是有限数')
    return n


def curve(kind, p):
    if kind in ('linear', None):
        return p
    if kind == 'in':
        return p**3
    if kind == 'out':
        return 1 - (1 - p) ** 3
    if kind == 'in_out':
        return 4 * p**3 if p < 0.5 else 1 - 4 * (1 - p) ** 3
    if kind == 'power_up':
        return math.sin(math.pi * p / 2)
    if kind == 'power_down':
        return 1 - math.cos(math.pi * p / 2)
    raise ValueError(f'不能换算关键帧曲线 {kind}')


def value(c, key, t):
    points = (c.get('keys') or {}).get(key)
    if not points:
        return number(c.get(key, 1 if key in ('scale', 'opacity') else 0))
    dt = t - number(c['start'])
    if dt <= points[0][0]:
        return number(points[0][1])
    for a, b in zip(points, points[1:]):
        if dt > b[0]:
            continue
        p = (dt - a[0]) / (b[0] - a[0])
        if len(a) > 2:
            lo, hi = a[3:5] if len(a) >= 5 else (0, 1)
            q, r = curve(a[2], lo), curve(a[2], hi)
            if q != r:
                p = (curve(a[2], lo + (hi - lo) * p) - q) / (r - q)
        return number(a[1] + (b[1] - a[1]) * p)
    return number(points[-1][1])


@lru_cache(maxsize=64)
def face(bold, size):
    for family in (('msyhbd.ttc' if bold else 'msyh.ttc'), 'NotoSansCJK-Regular.ttc',
                   '/System/Library/Fonts/STHeiti Medium.ttc' if bold else '/System/Library/Fonts/Hiragino Sans GB.ttc', 'DejaVuSans.ttf'):   # 苹果自带的两种，苹方不给别的程序直接读
        try:
            return ImageFont.truetype(family, size)
        except OSError:
            pass
    raise ValueError('缺测字用的字体')


def measure(c, w, h):
    px = number(c.get('size', 8)) * 7.5 * min(w, h) / 1080
    if not 0.5 <= px <= 12000:
        raise ValueError('字号超出可量范围')
    f = face(bool(c.get('bold')), max(4, round(px)))
    limit = number(c.get('line_width', 0.82)) * w
    lines = []
    for para in c['text'].split('\n'):
        line = ''
        for word in re.findall(r"[A-Za-z0-9'’\-.,!?;:]+\s*|\s+|.", para):
            if line and f.getlength((line + word).rstrip()) > limit:
                lines.append(line.rstrip())
                line = word.lstrip()
            else:
                line += word
        lines.append(line.rstrip())
    padding = px * 0.25 if c.get('bg_alpha', 0) > 0 else 0
    shadow = c.get('shadow', 0) > 0
    reach = max(number(c.get('stroke_width', 0)) * px * 0.3, 0.2 * px if shadow else 0) + 2
    a = max(f.getlength(z) for z in lines) / 2 + padding + reach
    b = len(lines) * px * 0.625 + padding * 0.6 + reach + (0.06 * px if shadow else 0)
    return '\n'.join(lines), px, (-a, -b, a, b)


def map_box(box, cx, cy, scale, rot):
    l, t, r, b = box
    co, si = math.cos(math.radians(rot)) * scale, math.sin(math.radians(rot)) * scale
    xs, ys = zip(*[(cx + x * co - y * si, cy + x * si + y * co) for x in (l, r) for y in (t, b)])
    return [round(min(xs)), round(min(ys)), round(max(xs)), round(max(ys))]


def read_image(path):
    with Image.open(path) as im:
        w, h = im.size
        content = im.info.get('creator.lettering')
        rect = im.getchannel('A').getbbox() if 'A' in im.getbands() else (0, 0, w, h)
        if not rect:
            raise ValueError('贴图全透明')
        words = json.loads(content) if content else []
        if not isinstance(words, list) or len(words) > 256:
            raise ValueError('图上文字记录不完整')
        for text, px, l, t, r, b in words:
            if not isinstance(text, str) or not (0 <= l < r <= w and 0 <= t < b <= h and px > 0):
                raise ValueError('图上文字记录的内容或坐标有误')
        if not content:
            gray = im.convert('L')
            gray.thumbnail((720, 720))
            words = existing(clean.np.asarray(gray), w, h)
        return w, h, rect, words


def existing(gray, w, h):
    a, b = gray.shape
    return [['', 0, l * w / b, t * h / a, r * w / b, d * h / a] for l, t, r, d in clean.lettering(gray)[:64]]


def projected(c, t, w, h, info, source, cache, background):
    sc = value(c, 'scale', t)
    cx = (1 + value(c, 'x', t)) * w / 2
    cy = (1 - value(c, 'y', t)) * h / 2
    rot = value(c, 'rotation', t)
    if sc <= 0 or value(c, 'opacity', t) <= 0:
        return []
    if 'text' in c:
        text, px, local = measure(c, w, h)
        return [('字层', text, px * sc, map_box(local, cx, cy, sc, rot))]
    if c.get('solid'):
        return (
            [('色块', '', 0, map_box((-w / 2, -h / 2, w / 2, h / 2), cx, cy, sc, rot))]
            if not background
            else []
        )
    name = c['media']
    path = source(name)
    if not path.is_file():
        raise ValueError(f'缺素材 {name}')
    if info.get('kind') == 'image' or path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp', '.bmp'):
        if path not in cache:
            cache[path] = read_image(path)
        mw, mh, rect, words = cache[path]
    else:
        mw, mh = int(info['width']), int(info['height'])
        if min(mw, mh) <= 0:
            raise ValueError('缺原片尺寸')
        rect = (0, 0, mw, mh)
        dt = (t - c['start']) * c.get('speed', 1)
        if c.get('reverse'):
            dt = c['duration'] * c.get('speed', 1) - dt
        sec = c.get('in', 0) + (0 if c.get('freeze') else dt)
        k = min(1, 720 / max(mw, mh))
        raw = clean.sample(path, sec, max(1, round(mw * k)), max(1, round(mh * k)))
        words = existing(clean.cv2.cvtColor(raw, clean.cv2.COLOR_BGR2GRAY), mw, mh)
    crop = c.get('crop') or {}
    left, top, right, bottom = [
        number(crop.get(key, 0)) * length for key, length in zip('ltrb', (mw, mh, mw, mh))
    ]
    sw, sh = mw - left - right, mh - top - bottom
    if min(sw, sh) <= 0:
        raise ValueError('裁剪范围为空')
    k = min(w / sw, h / sh) * sc

    def convert(box):
        x, y, u, v = box
        x, y, u, v = max(x, left), max(y, top), min(u, mw - right), min(v, mh - bottom)
        if x >= u or y >= v:
            return None
        fx = -1 if c.get('flip_h') else 1
        fy = -1 if c.get('flip_v') else 1
        return map_box(
            (
                (x - left - sw / 2) * fx,
                (y - top - sh / 2) * fy,
                (u - left - sw / 2) * fx,
                (v - top - sh / 2) * fy,
            ),
            cx,
            cy,
            k,
            rot,
        )

    box = convert(rect)
    if not box:
        raise ValueError('裁剪后没有可见图像')
    is_backdrop = background and rect == (0, 0, mw, mh) and sc >= 1
    out = [] if is_backdrop else [('贴图', '', 0, box)]
    for text, px, l, v, r, d in words:
        box = convert((l, v, r, d))
        if box:
            out.append(('卡片字' if text else '疑似原字', text, px * k, box))
    return out


def split_name(text):
    return bool(
        re.search(
            r'《[^》]*\n[^》]*》|[A-Za-z0-9]\n[A-Za-z0-9]|[A-Za-z]\s*\n[社厂站网]|[\n][，。！、）》】]', text
        )
    )


def duplicate(a, b):
    def norm(s):
        return ''.join(c.lower() for c in s if c.isalnum())

    a, b = norm(a), norm(b)
    if not a or not b:
        return False
    if a == b:
        return True
    pairs = lambda s: set(zip(s, s[1:]))
    return min(len(a), len(b)) >= 5 and len(pairs(a) & pairs(b)) >= 0.55 * min(len(pairs(a)), len(pairs(b)))


def compare(layers, w, h):
    issues = []
    for (one, kind, a, r), (two, other, b, s) in combinations(layers, 2):
        if one == two and ('贴图' in (kind, other) or kind == other == '疑似原字'):
            continue
        dx = max(r[0], s[0]) - min(r[2], s[2])
        dy = max(r[1], s[1]) - min(r[3], s[3])
        if dx < 0 and dy < 0:
            issues.append(f'{one} {kind} 和 {two} {other} 的外框压住 {-dx}×{-dy} 像素')
        if dx < 0 and dy < h * 0.10 and duplicate(a, b):
            issues.append(
                f'{one}「{a.replace(chr(10),"/")}」和 {two}「{b.replace(chr(10),"/")}」靠近且疑似重复，请缩短卡片字'
            )
    return issues


def analyze(doc, times, source):
    w, h = (int(doc['canvas'][k]) for k in ('width', 'height'))
    if not 1 <= min(w, h) <= max(w, h) <= 32768:
        raise ValueError('画布尺寸无效')
    lines = [
        f'画布 {w}×{h}。外框按左上右下列像素和百分比。安全区四边各留 5%。时间线文字按默认字体估算，底图只找疑似字形。'
    ]
    clips = []
    missing = []
    base = None
    for track in doc['tracks']:
        if track.get('hidden') or track.get('kind') == 'audio':
            continue
        if track['kind'] == 'video' and base is None and track['clips']:
            base = track
        for c in track['clips']:
            if c.get('hidden'):
                continue
            label = f"{track.get('name') or track['id']}/{c.get('id','?')}"
            try:
                start = number(c['start'])
                end = start + number(c['duration'])
                if end <= start:
                    raise ValueError('时长应大于零')
                clips.append((start, end, label, c, track is base))
            except (KeyError, TypeError, ValueError) as err:
                missing.append(f'{label} 时间未核，{err}')
    if not clips:
        missing.append('没有可见图层，未核')
    points = times or sorted({(a + b) / 2 for a, b, *_ in clips})
    if times:
        left = [
            f'{a:g} 到 {b:g} 秒 {label}' for a, b, label, _, _ in clips if not any(a <= t < b for t in times)
        ]
        missing.append(
            f'仅核指定时刻，其余片段未核。未采到 {len(left)} 段。'
            + '、'.join(left[:5])
            + ('等。去掉 --at 可量全部片段中点。' if len(left) > 5 else '')
        )
    until = monotonic() + 75
    cache = {}
    issues = []
    count = 0
    visited = 0
    for index, t in enumerate(points):
        if monotonic() > until:
            missing.append(
                f'从 {t:.3f} 秒起还有 {len(points)-index} 个时刻未核，取图时间不足。请分段加 --at 指定秒数。'
            )
            break
        visited += 1
        layers = []
        prefix = f'{t:.3f} 秒'
        present = False
        for start, end, label, c, background in clips:
            if not start <= t < end:
                continue
            present = True
            try:
                if c.get('text') is None and not (c.get('solid') or c.get('media')):
                    raise ValueError('缺文字或图片来源')
                if c.get('mask'):
                    missing.append(f'{prefix} {label} 蒙版后的可见范围未核')
                if c.get('font') or c.get('italic'):
                    missing.append(f'{prefix} {label} 自定义字形未核，按默认字体估算')
                items = projected(
                    c, t, w, h, doc.get('media', {}).get(c.get('media'), {}), source, cache, background
                )
                for kind, words, px, rect in items:
                    layers.append((label, kind, words, rect))
                    l, u, r, d = rect
                    margin = min(l - 0.05 * w, w * 0.95 - r, u - 0.05 * h, h * 0.95 - d)
                    pct = ', '.join(f'{v/total:.1%}' for v, total in zip(rect, (w, h, w, h)))
                    size = f'，字号约 {px:.1f}px' if px else ''
                    text = words.replace('\n', ' / ')
                    lines.append(
                        f'{prefix} {label} {kind} {text} {rect}（{pct}），距安全线 {margin:+.0f}px{size}。'
                    )
                    count += 1
                    if kind == '疑似原字':
                        missing.append(f'{prefix} {label} 只量到疑似原字，字义和断词未核')
                    if min(l, u, w - r, h - d) < 0:
                        issues.append(f'{prefix} {label} 出界')
                    elif margin < 0:
                        issues.append(f'{prefix} {label} 侵入四边安全区 {abs(margin):.0f}px')
                    if 0 < px < min(w, h) * 0.03:
                        issues.append(f'{prefix} {label} 字号偏小，建议至少 {min(w,h)*.03:.0f}px')
                    if split_name(words):
                        issues.append(f'{prefix} {label} 可能拆开专名或标点「{text}」')
            except Exception as err:
                missing.append(
                    f'{prefix} {label} 未核，{str(err).splitlines()[0][:160] if str(err) else type(err).__name__}'
                )
        if not present:
            missing.append(f'{prefix} 没有可见片段，未核')
        issues.extend(prefix + ' ' + s for s in compare(layers, w, h))
    summary = [f'共量 {count} 层，{visited} 个时刻。']
    if not count:
        missing.append('这些时刻没有量到可核对的文字和贴图，未核。')
    if issues:
        summary += issues + ['请按片段号改位置或字号，例如 cut set 集名 片段号 y=-0.42，再量一次。']
    if missing:
        summary += list(dict.fromkeys(missing))
    if len(missing) > int(bool(times)):
        summary.append('请补素材或指定秒数取原帧核对，例如 look frames 视频 --at 1。')
    if not issues and len(missing) == int(bool(times)):
        summary.append('这些时刻没有压住和出界。')
    return summary + lines, not missing, bool(issues or len(missing) > int(bool(times)))


@traced.told
def run(parser, args, ctx, source_of):
    parser.add_argument('episode')
    parser.add_argument('--at')
    a = parser.parse_args(args)
    work = Path(ctx['work']).resolve()

    def source(name):
        path = source_of(work, name)
        if path.suffix.lower() in traced.KINDS:
            traced.mind(work, path)
        elif path.suffix.lower() != '.json':
            from . import masked
            masked.safe(work, path, 0, .001, '核对贴图文字', ValueError)
        return path

    rel = a.episode if a.episode.lower().endswith('.json') else f'时间线/{a.episode}.json'
    path = source(rel)
    if not path.is_file():
        return f'版面未核。找不到 {rel}，请写 look layout 集名 或 look layout 时间线/集名.json。', 1
    raw = path.read_bytes()
    times = media.parse_times(a.at) if a.at is not None else []
    if a.at is not None and not times:
        return '版面未核。请指定秒数，例如 look layout 集名 --at 1,3。', 1
    try:
        if Image is None or clean.cv2 is None:
            raise ValueError('缺 Pillow、OpenCV 或 NumPy')
        lines, complete, issues = analyze(json.loads(raw.decode('utf-8-sig')), times, source)
    except Exception as err:
        lines = [f'版面未核。{str(err)[:150]}。请用 cut show 集名 核对时间线和依赖后重试。']
        complete, issues = False, True
    lines = [line.replace(str(work), '项目').replace(work.as_posix(), '项目') for line in lines]
    if ctx.get('emit'):
        ctx['emit'](
            'layout',
            file=path.relative_to(work).as_posix(),
            sha256=hashlib.sha256(raw).hexdigest(),
            lines=lines,
            complete=complete,
        )
    return '\n'.join(lines), int(issues or not complete and not times)
