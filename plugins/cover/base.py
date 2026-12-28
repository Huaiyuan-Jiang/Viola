"""封面底图。只从边缘裁去疑似漫画文字，不涂改主体上的像素。"""

import json
import re
from math import ceil, floor
from pathlib import Path

from .common import Bad, clean_stem, inside, kept, new_file, out_dir_inside, parse_sizes, parse_subject
from .render import ImageEnhance, ImageFilter, ImageOps, cv2, np, open_image, protected_areas, visible_rgb

CLEAN = ('气泡', '拟声字', '白边')


def intersects(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])


def contains(a, b):
    return a[0] <= b[0] and a[1] <= b[1] and a[2] >= b[2] and a[3] >= b[3]


def scan(gray):
    """在缩图上量白边。沿白边追踪伸进画面的白描边，另找封闭的白气泡和成行笔画。"""
    h, w = gray.shape
    unit = min(w, h)
    white = gray > 214
    _, labels, stats, _ = cv2.connectedComponentsWithStats(white.astype('uint8'))
    found = []

    def add(kind, box):
        b = [int(max(0, box[0])), int(max(0, box[1])), int(min(w, box[2])), int(min(h, box[3]))]
        if area(b):
            found.append((kind, b))

    for x, y, a, b, n in stats[1:].tolist():
        if x * y == 0 or x + a == w or y + b == h or n < 0.009 * w * h or n < 0.62 * a * b:
            continue
        ink = gray[y + b // 5 : y + 4 * b // 5, x + a // 5 : x + 4 * a // 5] < 100
        if ink.size and 0.001 < ink.mean() < 0.38 and 0.43 < a / b < 3.6:
            pad = max(3, round(0.065 * max(a, b)))
            add('气泡', (x - pad, y - pad, x + a + pad, y + b + pad))

    for turn in range(4):
        view = np.rot90(gray, turn)
        rows, cols = view.shape
        hits = np.flatnonzero((view > 224).mean(axis=1) < 0.60)
        if not len(hits) or not 0.004 * rows <= hits[0] <= 0.43 * rows:
            continue
        edge = int(hits[0])

        def orient(x, y, a, b):
            return [(x, y, a, b), (w - b, x, w - y, a), (w - a, h - b, w - x, h - y), (y, h - a, b, h - x)][
                turn
            ]

        add('白边', orient(0, 0, cols, edge))
        band = view[:edge]
        glyphs = [
            (x, y, x + a, y + b)
            for x, y, a, b, n in cv2.connectedComponentsWithStats((band < 155).astype('uint8'))[2][
                1:
            ].tolist()
            if b >= max(4, edge * 0.20) and 0.07 * a * b < n < 0.96 * a * b and a < 0.65 * cols
        ]
        if not glyphs:
            continue
        x0, y0, x1, y1 = zip(*glyphs)
        left, right = min(x0), max(x1)
        end = max(y1)
        if end >= edge - 2:
            codes = np.rot90(labels, turn)
            border = np.unique(codes[:edge])
            strip = codes[edge : edge + max(3, edge // 2), left:right]
            tail = np.flatnonzero(np.isin(strip, border[border > 0]).any(axis=1))
            if len(tail):
                end = edge + int(tail[-1]) + 1
        add('拟声字', orient(left - edge // 10, min(y0), right + edge // 10, end + max(2, edge // 24)))

    # 画内的文字只能报疑点。找极暗或极亮、大小接近、基线接近的独立字形。
    for mask in (gray < 48, gray > 238):
        glyphs = [
            (x, y, a, b)
            for x, y, a, b, n in cv2.connectedComponentsWithStats(mask.astype('uint8'))[2][1:].tolist()
            if 0.035 * unit <= b < 0.30 * unit and 0.18 * b < a < 1.55 * b and 0.08 < n / (a * b) < 0.82
        ]
        line = []
        for x, y, a, b in sorted(glyphs):
            if line:
                u, v, c, d = line[-1]
                if not (-0.25 * b <= x - u - c < 0.65 * b and 0.68 < b / d < 1.45 and abs(y - v) < 0.34 * d):
                    line = []
            line.append((x, y, a, b))
            if len(line) >= 3:
                box = (line[0][0], min(k[1] for k in line), x + a, max(k[1] + k[3] for k in line))
                if len(line) > 3 and found and found[-1][0] == '拟声字' and found[-1][1][0] == box[0]:
                    found.pop()
                if not any(intersects(box, r) for _, r in found):
                    add('拟声字', box)
    return found


def cartoon_eyes(im):
    # 白眼球连到亮色皮肤时，按成对的深色瞳孔给上下留空间。只有单个黑点不作判断。
    small = im.convert('L')
    small.thumbnail((1200, 1200))
    w, h = small.size
    g = np.asarray(small)
    dots = []
    for x, y, a, b, n in cv2.connectedComponentsWithStats((g < 56).astype('uint8'))[2][1:].tolist():
        if not (0.012 * min(w, h) <= b <= 0.08 * min(w, h) and 0.58 * b < a < 1.5 * b and n > 0.60 * a * b):
            continue
        strip = g[y : y + b, max(0, x - a) : x + 2 * a]
        if (strip > 142).mean() > 0.25:
            dots.append((x + a / 2, y + b / 2, b))
    for i, (x, y, b) in enumerate(dots[:48]):
        for u, v, d in dots[i + 1 : 48]:
            gap = abs(u - x)
            if (
                4 * max(d, b) < gap < 8 * min(d, b)
                and gap > 0.1 * min(w, h)
                and abs(v - y) < 0.24 * gap
                and min(d, b) > 0.7 * max(d, b)
            ):
                cx, cy = (x + u) / 2, (y + v) / 2
                yield [
                    max(0, floor((cx - 1.2 * gap) * im.width / w)),
                    max(0, floor((cy - gap) * im.height / h)),
                    min(im.width, ceil((cx + 1.2 * gap) * im.width / w)),
                    min(im.height, ceil((cy + 1.8 * gap) * im.height / h)),
                ]


def subject_boxes(im, mode):
    w, h = im.size
    if mode not in ('人脸', '最大物体'):
        if len(mode.split(',')) != 4:
            raise Bad(f'主体「{mode}」应写人脸、最大物体或原图上的框，例如 --subject 120,80,240,280。')
        x, y, a, b = parse_subject(mode, w, h)
        box = [floor(x), floor(y), ceil(x + a), ceil(y + b)]
        if not contains((0, 0, w, h), box):
            raise Bad(f'手填框 {box} 超过原图 {w}×{h}。请在图内写 --subject x,y,宽,高。')
        return [box], '手填'
    evidence = {}
    boxes, _ = protected_areas(im, [], evidence)
    if mode == '人脸':
        faces = boxes[: evidence.get('face_count', 0)]
        for estimate in cartoon_eyes(im):
            if not any(contains(face, estimate) for face in faces):
                faces.append(estimate)
        if faces:
            return faces, '人脸'
    else:
        if boxes[evidence.get('face_count', 0) :]:
            return [max(boxes[evidence.get('face_count', 0) :], key=area)], '最大物体'
        small = im.convert('RGB')
        small.thumbnail((640, 640))
        pixels = np.asarray(small)
        bg = np.median(np.concatenate([pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]]), axis=0)
        mask = (np.abs(pixels - bg).max(axis=2) > 48).astype('uint8')
        a, b = small.size
        stats = cv2.connectedComponentsWithStats(mask)[2][1:].tolist()
        if stats:
            x, y, r, s, n = max(stats, key=lambda row: row[4])
            if 0.03 * a * b < n < 0.83 * a * b and r * s < 0.94 * a * b:
                return [[x * w // a, y * h // b, ceil((x + r) * w / a), ceil((y + s) * h / b)]], '最大物体'
    return [[w // 4, h // 4, w - w // 4, h - h // 4]], '整图中心'


def analyze(im, mode, clean):
    if cv2 is None or np is None:
        raise Bad(
            '底图未核。缺少 OpenCV 或 NumPy。请补齐依赖后重试，或先用 cover make 底图.png "标题" --subject 100,80,200,220。'
        )
    w, h = im.size
    if min(w, h) < 32:
        raise Bad(f'底图未核。原图 {w}×{h} 太小，请换宽高都至少 32 像素的图。')
    small = im.convert('L')
    small.thumbnail((1200, 1200))
    a, b = small.size
    regions = [
        (name, [l * w // a, t * h // b, ceil(r * w / a), ceil(d * h / b)])
        for name, (l, t, r, d) in scan(np.asarray(small))
        if name in clean
    ]
    boxes, source = subject_boxes(im, mode)
    crop = [0, 0, w, h]
    for kind, (l, t, r, d) in sorted(regions, key=lambda k: k[0] != '白边'):
        # 自动检测框含额头和下巴外的余量。手填框一像素都不动。
        keep = []
        for x, y, u, v in boxes:
            pad = min(u - x, v - y) // 40 if source == '人脸' and kind == '拟声字' else 0
            keep.append((x + pad, y + pad, u - pad, v - pad))
        x, y, u, v = crop
        options = ([x, y, min(l, u), v], [x, y, u, min(t, v)], [max(r, x), y, u, v], [x, max(d, y), u, v])
        crop = max(
            (q for q in options if area(q) >= 0.22 * w * h and all(contains(q, s) for s in keep)),
            key=area,
            default=crop,
        )
    return crop, boxes, source, regions


def title_space(w, h, boxes):
    m = max(2, round(0.04 * min(w, h)))
    zones = [
        [m, m, w - m, min(b[1] for b in boxes) - m],
        [m, max(b[3] for b in boxes) + m, w - m, h - m],
        [m, m, min(b[0] for b in boxes) - m, h - m],
        [max(b[2] for b in boxes) + m, m, w - m, h - m],
    ]
    return max(
        (q for q in zones if q[2] - q[0] >= 0.26 * w and q[3] - q[1] >= 0.14 * h), key=area, default=None
    )


def prepare(im, size, analysis):
    (l, t, r, d), boxes, source, regions = analysis
    w, h = size
    boxes = [[max(l, x), max(t, y), min(r, u), min(d, v)] for x, y, u, v in boxes]
    a, b = min(r - l, max(1, round((d - t) * w / h))), min(d - t, max(1, round((r - l) * h / w)))
    x = min(r - a, max(l, (min(q[0] for q in boxes) + max(q[2] for q in boxes) - a) // 2))
    y = min(d - b, max(t, (min(q[1] for q in boxes) + max(q[3] for q in boxes) - b) // 2))
    crop = [x, y, x + a, y + b]

    def mapped(crop, fw, fh, ox, oy):
        x, y, u, v = crop
        return [
            [
                ox + (i - x) * fw // (u - x),
                oy + (j - y) * fh // (v - y),
                ox + ceil((k - x) * fw / (u - x)),
                oy + ceil((z - y) * fh / (v - y)),
            ]
            for i, j, k, z in boxes
        ]

    targets = mapped(crop, w, h, 0, 0)
    safe = title_space(w, h, targets)
    fill = not safe or not all(contains(crop, q) for q in boxes)
    if fill:
        crop = [l, t, r, d]
        panel = im.crop(crop)
        bg = ImageOps.fit(visible_rgb(panel), (max(1, w // 6), max(1, h // 6)))
        bg = bg.filter(ImageFilter.GaussianBlur(max(2, min(w, h) / 150)))
        canvas = ImageEnhance.Brightness(bg).enhance(0.55).resize(size).convert('RGBA')
        for reserve in (0, round(h * 0.27)):
            scale = min(w / (r - l), (h - reserve) / (d - t))
            fw, fh = max(1, round((r - l) * scale)), max(1, round((d - t) * scale))
            ox, oy = (w - fw) // 2, (h - fh + reserve) // 2
            targets = mapped(crop, fw, fh, ox, oy)
            safe = title_space(w, h, targets)
            if safe:
                break
        canvas.alpha_composite(panel.resize((fw, fh)), (ox, oy))
    else:
        canvas = im.crop(crop).resize(size)
    removed, remaining = [], []
    for kind, rect in regions:
        (remaining if intersects(rect, crop) else removed).append({'kind': kind, 'box': rect})
    warnings = []
    if source == '整图中心':
        warnings.append('主体未核。没找到指定主体，用整图中心。请核图后用 --subject x,y,宽,高 补框。')
    for item in remaining:
        warnings.append(
            f"待复核。疑似{item['kind']}在原图 {item['box']}，继续裁可能裁掉主体，请核准主体框或换图。"
        )
    return canvas, dict(
        size=size,
        coordinates='左、上、右、下，单位为像素。crop、source_boxes、removed 和 remaining 对应原图，其余框对应底图。',
        crop=crop,
        fill=fill,
        subject=source,
        source_boxes=analysis[1],
        subject_boxes=targets,
        safe_text_box=safe,
        removed=removed,
        remaining=remaining,
        warnings=warnings,
    )


def run(parser, args, ctx):
    parser.add_argument('image')
    parser.add_argument('--size', '--sizes', required=True)
    parser.add_argument('--subject', default='人脸')
    parser.add_argument('--clean', default=','.join(CLEAN))
    parser.add_argument('--out', default='.creator/scratch/cover/底图')
    a = parser.parse_args(args)
    norm, path = inside(ctx['work'], a.image, what='底图')
    clean = set(re.split('[,，]', a.clean))
    if clean - set(CLEAN):
        raise Bad(
            '不认识清理项「' + '、'.join(sorted(clean - set(CLEAN))) + '」。请写 --clean 气泡,拟声字,白边。'
        )
    sizes = parse_sizes(a.size)
    im = open_image(path)
    try:
        analysis = analyze(im, a.subject, clean)
    except Exception as error:
        if isinstance(error, Bad):
            raise
        raise Bad(
            f'cover base 未核。识别底图时出错（{str(error).splitlines()[0][:160] if str(error) else type(error).__name__}）。请换图或用 cover make 底图.png "标题" --subject 100,80,200,220。'
        ) from error
    lines = ['疑似文字按形状估计，请看底图复核。框按左、上、右、下列出。']
    for w, h, _ in sizes:
        prefix = f'{a.out}/{clean_stem(path.stem)}_{w}x{h}'
        _, png = out_dir_inside(ctx['work'], prefix + '.png')
        _, record = out_dir_inside(ctx['work'], prefix + '.json')
        if path in (png, record) or any(p.exists() and p.stat().st_nlink > 1 for p in (png, record)):
            raise Bad('输出会覆盖原图或硬链接。请换目录，例如 --out 底图_新版。')
        canvas, data = prepare(im, (w, h), analysis)
        data.update(
            source=norm,
            checked=sorted(clean),
            status='未核' if data['subject'] == '整图中心' else '待复核',
        )
        root = Path(ctx['work']).resolve()

        def metadata(dest):
            data['file'] = dest.relative_to(root).as_posix()
            return json.dumps(data, ensure_ascii=False, indent=2)

        asked = png.relative_to(root).as_posix()
        png, _ = new_file(png, canvas.save, metadata)
        rel, meta = data['file'], png.with_suffix('.json').relative_to(root).as_posix()
        removed = '、'.join(sorted(set(r['kind'] for r in data['removed']))) or '无'
        lines.append(
            f"{rel} 和 {meta}。{data['subject']} {data['subject_boxes']}，文字安全框 {data['safe_text_box']}，裁去的疑似区域为 {removed}。{kept(asked, rel)}"
        )
        lines.extend(data['warnings'])
        if data['subject'] != '整图中心':
            flags = ' '.join(f'--subject {x},{y},{u-x},{v-y}' for x, y, u, v in data['subject_boxes'])
            lines.append(f'确认框准后可用 cover make "{rel}" "标题" --sizes {w}x{h} {flags}')
    return '\n'.join(lines), 0
