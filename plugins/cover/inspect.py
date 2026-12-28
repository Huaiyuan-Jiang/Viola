"""检查封面图：尺寸、比例、文件大小、文字是否出画面或贴边太近、字和底的对比度。"""
import json
import math
import re
import time
from pathlib import Path

from .common import Bad, is_link, ratio_label, record_lock, scratch_dir
from .render import need_pil, open_image, visible_rgb

try:
    from PIL import Image, ImageDraw, ImageFilter
except ImportError:
    Image = ImageDraw = ImageFilter = None

try:
    import numpy as np
except ImportError:
    np = None


def _manifest_path(ctx):
    return scratch_dir(ctx) / 'manifest.json'


def record_layout(ctx, out_rel, out_abs, text_info):
    """把本插件生成封面的文字位置与配色记进临时目录，供 cover check 精确核对。"""
    if not text_info:
        return
    from .temp_folder import TempFolder

    mpath = _manifest_path(ctx)
    lock = mpath.with_suffix('.lock')
    if is_link(mpath):
        raise Bad('封面记录经过链接，请检查草稿目录。')
    st = Path(out_abs).stat()
    entry = dict(bytes=st.st_size, mtime_ns=st.st_mtime_ns, sha1=_digest(out_abs),
                 recorded_at=int(time.time()), text_info=text_info)
    # 并发保存不能各自拿旧记录覆盖对方。文件关闭时系统释放锁。
    with record_lock(lock):
        try:
            data = json.loads(mpath.read_bytes()) if mpath.is_file() else {}
        except (ValueError, RecursionError):
            data = {}
        data = {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}
        data[out_rel] = entry
        if len(data) > 200:
            keys = sorted(data, key=lambda k: data[k].get('recorded_at', 0))[-200:]
            data = {k: data[k] for k in keys}
        with TempFolder(dir=mpath.parent) as folder:
            draft = Path(folder) / mpath.name
            draft.write_bytes(json.dumps(data, ensure_ascii=False, indent=2).encode('utf8'))
            draft.replace(mpath)


def _digest(path):
    import hashlib
    try:
        return hashlib.sha1(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ''


def lookup_layout(ctx, rel_path, abs_path):
    """本插件做这张封面时记下的文字位置。用大小筛选，再核对内容指纹。改过名、挪过文件夹或复制过的也能认出来，
    不会因为找不到记录退到按像素估而误判。"""
    mpath = _manifest_path(ctx)
    if is_link(mpath) or not mpath.is_file():
        return None
    try:
        data = json.loads(mpath.read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        st = Path(abs_path).stat()
    except OSError:
        return None
    same = [r for r in data.values() if isinstance(r, dict) and r.get('bytes') == st.st_size]
    same.sort(key=lambda r: r is not data.get(rel_path))
    if same:
        digest = _digest(abs_path)
        for r in same:
            if digest and r.get('sha1') == digest:
                return r.get('text_info')
    return None


def _srgb_to_lin(c):
    c = c / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def rel_lum_rgb(rgb_tuple):
    r, g, b = rgb_tuple[:3]
    return 0.2126 * _srgb_to_lin(r) + 0.7152 * _srgb_to_lin(g) + 0.0722 * _srgb_to_lin(b)


def contrast_ratio_lum(l1, l2):
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def contrast_ratio_rgb(c1, c2):
    return contrast_ratio_lum(rel_lum_rgb(c1), rel_lum_rgb(c2))


def _hex_to_rgb(h):
    n = int(h.lstrip('#'), 16)
    return (n >> 16 & 255, n >> 8 & 255, n & 255)


def _sample_ring_luminance(rgb_img, box):
    """采样文字框外围一圈的背景相对亮度（中位数和最接近中间的样本）。"""
    W, H = rgb_img.size
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    pad = max(8, min(20, int(min(W, H) * 0.015)))
    ox0, oy0 = max(0, x0 - pad), max(0, y0 - pad)
    ox1, oy1 = min(W, x1 + pad), min(H, y1 + pad)
    lums = []
    if np is not None:
        arr = np.asarray(rgb_img.crop((ox0, oy0, ox1, oy1)), dtype=np.float32) / 255.0
        lin = np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)
        lum = 0.2126 * lin[..., 0] + 0.7152 * lin[..., 1] + 0.0722 * lin[..., 2]
        mask = np.ones(lum.shape, dtype=bool)
        ix0, iy0 = max(0, x0 - ox0), max(0, y0 - oy0)
        ix1, iy1 = max(ix0, min(lum.shape[1], x1 - ox0)), max(iy0, min(lum.shape[0], y1 - oy0))
        mask[iy0:iy1, ix0:ix1] = False
        vals = lum[mask]
        if vals.size:
            return float(np.median(vals))
    # 纯 Pillow 兜底采样
    px = rgb_img.load()
    step = max(1, (ox1 - ox0) // 40)
    for y in range(oy0, oy1, step):
        for x in range(ox0, ox1, step):
            if not (x0 <= x < x1 and y0 <= y < y1):
                lums.append(rel_lum_rgb(px[x, y]))
    if not lums:
        return 0.5
    lums.sort()
    return lums[len(lums) // 2]


def _overlap(a, b):
    return min(a[2], b[2]) - max(a[0], b[0]) > 0 and min(a[3], b[3]) - max(a[1], b[1]) > 0


def _analyze_pixels(rgb_img):
    """无预设坐标时，用局部极差与梯度分析画面里的清晰文字/图形边缘和对比度。"""
    W, H = rgb_img.size
    gray = rgb_img.convert('L')
    loc_range = ImageFilter.MaxFilter(3)
    loc_min = ImageFilter.MinFilter(3)
    wide_max = ImageFilter.MaxFilter(9)
    wide_min = ImageFilter.MinFilter(9)

    g_hi3 = gray.filter(loc_range)
    g_lo3 = gray.filter(loc_min)
    g_hi9 = gray.filter(wide_max)
    g_lo9 = gray.filter(wide_min)

    if np is not None:
        a_hi3 = np.asarray(g_hi3, dtype=np.int16)
        a_lo3 = np.asarray(g_lo3, dtype=np.int16)
        grad3 = a_hi3 - a_lo3

        edge_mask = grad3 >= 6
        edge_count = int(edge_mask.sum())
        busy_frac = float((grad3 >= 18).mean())

        a_hi9 = np.asarray(g_hi9, dtype=np.float32) / 255.0
        a_lo9 = np.asarray(g_lo9, dtype=np.float32) / 255.0
        lin_hi = np.where(a_hi9 <= 0.04045, a_hi9 / 12.92, ((a_hi9 + 0.055) / 1.055) ** 2.4)
        lin_lo = np.where(a_lo9 <= 0.04045, a_lo9 / 12.92, ((a_lo9 + 0.055) / 1.055) ** 2.4)
        c_map = (lin_hi + 0.05) / (lin_lo + 0.05)

        if edge_count < 10:
            return {
                'has_edges': False,
                'busy_frac': busy_frac,
                'peak_contrast': 1.0,
                'median_edge_contrast': 1.0,
                'bbox': None,
            }
        edge_contrasts = c_map[edge_mask]
        peak_contrast = float(np.percentile(edge_contrasts, 95))
        median_contrast = float(np.median(edge_contrasts))

        # 估计边界框：只在底图干净（高梯度像素少）时才敢把明显的边缘当成文字；底图细节密时分不出字和图，不猜
        bbox = None
        if busy_frac < 0.18:
            ys, xs = np.where(grad3 >= 12)
            if xs.size >= 10:
                bbox = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
        return {
            'has_edges': True,
            'busy_frac': busy_frac,
            'peak_contrast': peak_contrast,
            'median_edge_contrast': median_contrast,
            'bbox': bbox,
        }

    # 无 numpy 时的 Pillow 兜底实现
    p_hi3, p_lo3, p_hi9, p_lo9 = g_hi3.tobytes(), g_lo3.tobytes(), g_hi9.tobytes(), g_lo9.tobytes()
    contrasts = []
    xs, ys = [], []
    strong_18 = 0
    for idx, (h3, l3, h9, l9) in enumerate(zip(p_hi3, p_lo3, p_hi9, p_lo9)):
        g = h3 - l3
        if g >= 18:
            strong_18 += 1
        if g >= 6:
            c = contrast_ratio_lum(_srgb_to_lin(h9), _srgb_to_lin(l9))
            contrasts.append(c)
            if g >= 12:
                xs.append(idx % W)
                ys.append(idx // W)
    if len(contrasts) < 10:
        return {'has_edges': False, 'busy_frac': 0.0, 'peak_contrast': 1.0, 'median_edge_contrast': 1.0, 'bbox': None}
    contrasts.sort()
    busy_frac = strong_18 / max(1, W * H)
    bbox = (min(xs), min(ys), max(xs) + 1, max(ys) + 1) if (busy_frac < 0.18 and len(xs) >= 10) else None
    return {
        'has_edges': True,
        'busy_frac': busy_frac,
        'peak_contrast': contrasts[int(len(contrasts) * 0.95)],
        'median_edge_contrast': contrasts[len(contrasts) // 2],
        'bbox': bbox,
    }


def _check_box_contrast_raw(rgb_img, box):
    """对用户通过 --text-box 指定的文字框估算内部字和底的对比度。"""
    W, H = rgb_img.size
    x0, y0, x1, y1 = [max(0, min(lim, int(round(v)))) for v, lim in zip(box, (W, H, W, H))]
    if x1 <= x0 + 2 or y1 <= y0 + 2:
        return 1.0
    count = (x1 - x0) * (y1 - y0)
    a, b = int(count * .05), int(count * .95)
    # 和 rel_lum_rgb 一样先乘各通道的系数，再按红绿蓝的顺序相加。
    channels = [[weight * _srgb_to_lin(i) for i in range(256)] for weight in (.2126, .7152, .0722)]
    red, green, blue = channels
    if np is not None:
        values = np.empty((y1 - y0, x1 - x0), dtype=np.float64)
        red, green, blue = map(np.asarray, channels)
        for y in range(y0, y1, 32):
            band = np.asarray(rgb_img.crop((x0, y, x1, min(y1, y + 32))))
            values[y-y0:y-y0+32] = red[band[..., 0]] + green[band[..., 1]] + blue[band[..., 2]]
        values = values.ravel()
        values.partition((a, b))
        lo, hi = float(values[a]), float(values[b])
    else:
        # 没有 NumPy 时每次只排序一条窄带，分别从两头合并到所需名次。
        from array import array
        from heapq import merge
        from itertools import islice
        bands = []
        for y in range(y0, y1, 16):
            pixels = rgb_img.crop((x0, y, x1, min(y1, y + 16))).getdata()
            bands.append(array('d', sorted(red[r] + green[g] + blue[b_] for r, g, b_ in pixels)))
        lo = next(islice(merge(*bands), a, None))
        hi = next(islice(merge(*(reversed(part) for part in bands), reverse=True), count - b - 1, None))
    return contrast_ratio_lum(hi, lo)


def face_requested(ctx):
    heard = ctx.get('heard')
    if not callable(heard):
        return False
    face = r'脸|眼睛|眼神|面部|五官|眉眼|面孔'
    avoid = r'避|遮|盖|压|挡|露出|让开|留出|重叠|别碰'
    gap = r'[^。！？\n]{0,24}'
    return any(re.search(f'(?:{face}){gap}(?:{avoid})|(?:{avoid}){gap}(?:{face})', words)
               for words, _ in heard())


def valid_box(box, w, h):
    return (isinstance(box, (list, tuple)) and len(box) == 4
            and all(type(n) in (int, float) and 0 <= n <= max(w, h) for n in box)
            and box[0] < box[2] <= w and box[1] < box[3] <= h)


def inspect_cover(ctx, rel_path, abs_path, expect_size=None, expect_ratio=None, max_kb=None,
                  text_box=None, require_face=False):
    """检查一张封面图并生成报告，返回 (报告文本, 问题列表)。"""
    need_pil()
    img = open_image(abs_path, label='封面图')
    W, H = img.size
    rgb_img = img.convert('RGB')
    file_bytes = Path(abs_path).stat().st_size
    kb = file_bytes / 1024.0
    ratio_str = ratio_label(W, H)

    problems = []
    notes = [
        f'文件：{rel_path}',
        f'尺寸：{W}×{H}（{ratio_str}）',
        f'文件大小：{kb:.1f} KB（{file_bytes:,} 字节）',
    ]

    if expect_size:
        ew, eh = expect_size
        if (W, H) != (ew, eh):
            problems.append(f'尺寸不符：要求 {ew}×{eh}，实际是 {W}×{H}。')

    if expect_ratio:
        rw, rh = expect_ratio
        diff = abs((W / H) - (rw / rh)) / (rw / rh)
        if diff > 0.015:
            problems.append(f'比例不符：要求 {rw}:{rh}，实际是 {W}×{H}（偏差 {diff * 100:.1f}%）。')

    if max_kb is not None and file_bytes > max_kb * 1024:
        problems.append(f'文件体积超标：上限 {max_kb} KB，实际 {kb:.1f} KB。可用 --max-kb {max_kb} 重做，或改导出 JPG。')

    safe_margin = max(12, round(min(W, H) * 0.025))
    layout = lookup_layout(ctx, rel_path, abs_path) or {}
    if not isinstance(layout, dict) or not all(key in layout for key in ('text_box','intended_box','text_color','stroke_color')):
        layout = {}
    recorded = None if text_box else layout
    regions = layout.get('subject_boxes')
    boxes = [b for b in regions if valid_box(b, W, H)] if isinstance(regions, list) else []
    required = require_face or face_requested(ctx)
    marked = any(type(layout.get(k)) is int and layout[k] > 0 for k in ('manual_count', 'face_count'))
    if required and (not marked or not boxes or len(boxes) != len(regions)
                     or not valid_box(layout.get('text_box'), W, H)):
        reason = '没有这版封面的排字记录' if not layout else '缺有效的人脸框或文字框'
        problems.append(f'避脸未核。{reason}。请换图，或在原图量脸框后重做，例如 cover make 底图.png "标题" --subject 120,80,240,280。')
    elif required:
        notes.append(f'避脸按这版封面的 {len(boxes)} 个检测或手填保护框核对。')
    elif not boxes:
        notes.append('避脸不适用。没有指定避脸要求，也没有保护框。')
    if any(_overlap(area, b) for b in boxes
           for area in (layout.get('text_box'), layout.get('paint_box'), text_box) if valid_box(area, W, H)):
        problems.append('文字压住了主体框（文字和主体框有重叠）。建议用 --pos 换位置，或把 --subject 的框改准。')

    if recorded:
        bx0, by0, bx1, by1 = recorded['intended_box']
        ml, mt, mr, mb = bx0, by0, W - bx1, H - by1
        notes.append(f'文字区域（记录坐标）：左 {ml:.0f}px、上 {mt:.0f}px、右 {mr:.0f}px、下 {mb:.0f}px（安全边距建议 ≥ {safe_margin}px）')
        if min(ml, mt, mr, mb) < 0:
            problems.append(f'文字超出了画面边界（边距 左 {ml:.0f}、上 {mt:.0f}、右 {mr:.0f}、下 {mb:.0f} 像素）。建议调小字号、打开自动缩小或增大边距。')
        elif min(ml, mt, mr, mb) < safe_margin:
            problems.append(f'文字离画边太近（最小边距 {min(ml, mt, mr, mb):.0f}px，建议至少 {safe_margin}px）。建议适当增大 margin 或缩小字号。')

        fill_rgb = _hex_to_rgb(recorded['text_color'])
        stroke_rgb = _hex_to_rgb(recorded['stroke_color'])
        if recorded.get('has_box') and recorded.get('box_alpha', 0) >= 0.5 and recorded.get('box_color'):
            bg_lum = rel_lum_rgb(_hex_to_rgb(recorded['box_color']))
            bg_desc = '底条'
        else:
            bg_lum = _sample_ring_luminance(rgb_img, recorded['text_box'])
            bg_desc = '周边底图'

        fill_lum = rel_lum_rgb(fill_rgb)
        stroke_lum = rel_lum_rgb(stroke_rgb)
        c_fill_bg = contrast_ratio_lum(fill_lum, bg_lum)
        if recorded.get('stroke_px', 0) >= 2:
            c_fill_stroke = contrast_ratio_lum(fill_lum, stroke_lum)
            c_stroke_bg = contrast_ratio_lum(stroke_lum, bg_lum)
            effective = min(c_fill_stroke, max(c_fill_bg, c_stroke_bg))
            notes.append(f'文字对比度：字心对描边 {c_fill_stroke:.2f}:1，字心对{bg_desc} {c_fill_bg:.2f}:1，描边对{bg_desc} {c_stroke_bg:.2f}:1')
            if effective < 3.0:
                problems.append(f'文字与背景或描边对比度偏低（有效对比 {effective:.2f}:1，大字建议至少 3.0:1，最好 4.5:1 以上）。')
        else:
            notes.append(f'文字对比度：字对{bg_desc} {c_fill_bg:.2f}:1（无描边）')
            if c_fill_bg < 3.0:
                problems.append(f'文字与底图对比度太低（{c_fill_bg:.2f}:1，大字至少要 3.0:1）。建议加粗描边、垫半透明底条或换高对比颜色。')
    elif text_box:
        bx0, by0, bx1, by1 = text_box
        ml, mt, mr, mb = bx0, by0, W - bx1, H - by1
        notes.append(f'文字区域（指定框）：左 {ml:.0f}px、上 {mt:.0f}px、右 {mr:.0f}px、下 {mb:.0f}px（安全边距建议 ≥ {safe_margin}px）')
        if min(ml, mt, mr, mb) < 0:
            problems.append(f'文字超出了画面边界（边距 左 {ml:.0f}、上 {mt:.0f}、右 {mr:.0f}、下 {mb:.0f} 像素）。')
        elif min(ml, mt, mr, mb) < safe_margin:
            problems.append(f'文字离画边太近（最小边距 {min(ml, mt, mr, mb):.0f}px，建议至少 {safe_margin}px）。')
        c_box = _check_box_contrast_raw(rgb_img, text_box)
        notes.append(f'文字框内对比度（像素估算）：{c_box:.2f}:1')
        if c_box < 3.0:
            problems.append(f'文字框内字与底对比度偏低（约 {c_box:.2f}:1，大字至少建议 3.0:1）。')
    else:
        px_info = _analyze_pixels(rgb_img)
        if not px_info['has_edges']:
            problems.append('画面几乎没有可辨识的高对比轮廓（可能没有文字，或字和底几乎同色）。')
            notes.append('像素对比度：约 1.0:1（无明显高对比边缘）')
        else:
            peak_c = px_info['peak_contrast']
            notes.append(f'画面里最清晰的边缘对比度约 {peak_c:.2f}:1（95 分位；这是整张图的数，不单是字）')
            if peak_c < 3.0:
                problems.append(f'字和底的对比度太低（最高边缘仅 {peak_c:.2f}:1，大字至少建议 3.0:1，最好 4.5:1 以上）。')
            if px_info['bbox'] is not None:
                bx0, by0, bx1, by1 = px_info['bbox']
                ml, mt, mr, mb = bx0, by0, W - bx1, H - by1
                notes.append(f'明显文字/图形外框（像素估算）：左 {ml}px、上 {mt}px、右 {mr}px、下 {mb}px（安全边距建议 ≥ {safe_margin}px）')
                if max(ml, mt, mr, mb) <= 1:   # 四边都顶边：是铺满全画面的照片，量不出字离边多远，不算毛病
                    notes.append('画面四边都铺满了（全出血的照片或视频帧），字离边多远按像素量不出来；这张是 cover make 做的会自动认出记下的文字位置，'
                                 '不是的话加 --text-box x,y,w,h 写字的范围再查。')
                elif min(ml, mt, mr, mb) <= 1:
                    problems.append(f'检测到高对比内容直接顶到或超出画边（最小边距 {min(ml, mt, mr, mb)}px）。若底图不是带边全出血照片，说明文字可能被画边裁掉。')
                elif min(ml, mt, mr, mb) < safe_margin:
                    is_even_border = max(ml, mt, mr, mb) - min(ml, mt, mr, mb) <= 4 and min(ml, mt, mr, mb) >= 4
                    if not is_even_border:
                        problems.append(f'文字或高对比元素离画边太近（最小边距 {min(ml, mt, mr, mb)}px，建议至少 {safe_margin}px）。')
                    else:
                        notes.append(f'检测到四周等宽边框（约 {min(ml, mt, mr, mb)}px）。')
            else:
                notes.append('文字位置边界：底图细节较密且未提供文字框，无法单独拆出文字边缘；需要精确边距检查时可加 --text-box x,y,w,h。')

    verdict = f'不通过（发现 {len(problems)} 处问题）' if problems else '通过'
    if problems and all('未核' in p for p in problems):
        verdict = '未核'
    lines = [f'封面检查结果：{verdict}'] + [f'- {n}' for n in notes]
    if problems:
        lines.append('要改的地方：')
        lines.extend(f'- {p}' for p in problems)
    return '\n'.join(lines), problems


IDENTITY = '人物和动作未核。请审片员对照原格、前后格与原稿，确认前不要向用户断言具体人物。'


def context_args(parser):
    parser.add_argument('--original', default='')
    parser.add_argument('--region', default='')
    parser.add_argument('--before', default='')
    parser.add_argument('--after', default='')
    parser.add_argument('--script', default='')
    parser.add_argument('--lines', default='')


def _source_stamp(path):
    # 视频不整部读进内存。对照图来自已取出的帧，片源仅核大小和修改时间。
    from .common import VIDEO_EXTS

    if path.suffix.lower() in VIDEO_EXTS:
        st = path.stat()
        return f'video:{st.st_size}:{st.st_mtime_ns}'
    return _digest(path)


def context_source(ctx, a, src='', image=None):
    """显式选区是原图坐标。用 cover base 时可以读同名裁切记录。"""
    from .common import inside, parse_subject

    work = ctx['work']
    original = a.original or src
    region = a.region
    evidence = {}
    notes = []
    if not a.original and not region and src:
        meta = Path(src).with_suffix('.json').as_posix()
        _, record = inside(work, meta, must=False)
        if record.is_file() and record.stat().st_size < 1024 * 1024:
            try:
                data = json.loads(record.read_text(encoding='utf-8-sig'))
                if isinstance(data, dict) and data.get('file') == src and isinstance(data.get('source'), str):
                    x, y, r, b = data['crop']
                    original = data['source']
                    region = f'{x},{y},{r-x},{b-y}'
                    notes.append('选区来自底图裁切记录，请核原图是否同版。')
                    evidence[meta] = _digest(record)
            except (ValueError, KeyError, TypeError, RecursionError):
                notes.append('底图裁切记录未核。')
    if not original:
        if any((region, a.before, a.after, a.script, a.lines)):
            raise Bad('原格未核，缺原图。请补 --original 素材/原图.png --region 20,40,300,400。')
        return None
    original, path = inside(work, original, what='原图')
    if image is None or original != src or a.original:
        image = open_image(path, '原图')
    evidence[original] = _source_stamp(path)
    w, h = image.size

    def rectangle(value):
        if value.count(',') != 3:
            raise Bad(f'原格选区「{value}」请写 x,y,宽,高，例如 --region 20,40,300,400。')
        x, y, u, v = parse_subject(value, w, h)
        box = tuple(round(n) for n in (x, y, x + u, y + v))
        if not valid_box(list(box), w, h):
            raise Bad(f'选区「{value}」未核，须完整落在 {w}×{h} 原图内。请按 x,y,宽,高 重新量取。')
        return box

    if not region and not a.original and getattr(a, 'subject', None) and a.subject[0].count(',') == 3:
        try:
            rectangle(a.subject[0])
            region = a.subject[0]
            notes.append('框为主体保护框，实际裁切未核。')
        except Bad:
            notes.append('保护框跨出原图，未用作选区。')
    if not region:
        notes.append('未给原格选区，显示整张底图。可补 --region 20,40,300,400。')
    box = rectangle(region) if region else (0, 0, w, h)
    x, y, r, b = box
    tiles = []

    def tile(label, picture, limit):
        thumb = picture.copy()
        thumb.thumbnail(limit)
        tiles.append((label, thumb))

    # 在缩图上画框，使长条漫画缩小后仍能看见选区。

    overview = image.copy()
    overview.thumbnail((312, 540))
    ImageDraw.Draw(overview).rectangle(
        (
            min(overview.width - 1, x * overview.width / w),
            min(overview.height - 1, y * overview.height / h),
            min(overview.width - 1, r * overview.width / w),
            min(overview.height - 1, b * overview.height / h),
        ),
        outline='#ff354e',
        width=3,
    )
    tiles.append(('原图红框' if region else '原图', overview))
    tile('选区', image.crop(box), (330, 540))
    for name, value, near in [
        ('前格', a.before, (0, max(0, y - (b - y)), w, y)),
        ('后格', a.after, (0, b, w, min(h, b + (b - y)))),
    ]:
        if value:
            if re.fullmatch(r'[\d.,\s+-]+', value) and ',' in value:
                neighbor = image.crop(rectangle(value))
            else:
                norm, other = inside(work, value, what=name)
                evidence[norm] = _digest(other)
                neighbor = open_image(other, name)
            tile(name + '（指定）', neighbor, (300, 240))
        else:
            notes.append(name + '未提供。')
            tiles.append((('上方' if name == '前格' else '下方') + '上下文（未分格）', None))
            if near[3] > near[1]:
                tiles.pop()
                tile(('上方' if name == '前格' else '下方') + '上下文（未分格）', image.crop(near), (300, 240))
    excerpt = []
    if a.script:
        script, script_path = inside(work, a.script, what='原稿')
        if script_path.stat().st_size > 4000000:
            raise Bad('原稿超过 4 MB，请把对应段落另存 UTF-8 文本。')
        try:
            lines = script_path.read_text(encoding='utf-8-sig').splitlines()
        except UnicodeError:
            raise Bad('原稿未核，请另存 UTF-8 文本。') from None
        evidence[script] = _digest(script_path)
        m = re.fullmatch(r'(\d{1,8})(?:\.\.(\d{1,8}))?', a.lines or '1')
        lo, hi = (int(m[1]), int(m[2] or m[1])) if m else (0, 0)
        if not a.lines and len(lines) > 1:
            raise Bad(f'原稿共 {len(lines)} 行，未核是哪段。请补 --lines 1..2。')
        if not 1 <= lo <= hi <= len(lines):
            raise Bad(f'原稿行「{a.lines}」未核，请在 1 到 {len(lines)} 行内选择，如 --lines 1。')
        excerpt = [f'{i}  {lines[i-1]}' for i in range(lo, hi + 1) if lines[i - 1].strip()]
        if not excerpt or sum(map(len, excerpt)) > 480:
            raise Bad('选中段落为空或超过 480 字，原稿未核。请选短一些的完整段落，例如 --lines 1。')
        notes.append(f'原稿 {script} 第 {lo} 到 {hi} 行。')
    elif a.lines:
        raise Bad('缺原稿文件。请补 --script 素材/稿.txt。')
    else:
        notes.append('缺原稿，请补 --script 素材/稿.txt --lines 1。')
    return tiles, excerpt, evidence, f'{original} 选区左上右下 {box}。' + ''.join(notes)


def context_sheet(ctx, source, final, info):
    from .render import _load_font_obj
    from .common import find_font, out_dir_inside
    import uuid

    tiles, excerpt, files, note = source
    try:
        font = _load_font_obj(find_font(ctx['work']), 20)
    except Bad:
        return '原格对照缺可用字体，请在项目字体目录放中文字体后重试。' + IDENTITY
    sheet = Image.new('RGB', (1360, 630), '#161b22')
    d = ImageDraw.Draw(sheet)

    def panel(label, im, x, y, w, h):
        d.text((x + 10, y), label, font=font, fill='#ffe095')
        if im is not None:
            im = visible_rgb(im)
            im.thumbnail((w - 16, h - 40))
            sheet.paste(im, (x + (w - im.width) // 2, y + 32 + (h - 40 - im.height) // 2))
        else:
            d.text((x + 10, y + 60), '缺图，未核', font=font, fill='white')

    panel(*tiles[0], 0, 10, 320, 590)
    panel(*tiles[1], 320, 10, 340, 590)
    panel(*tiles[2], 660, 10, 320, 290)
    panel(*tiles[3], 660, 305, 320, 290)
    panel('终图', open_image(final), 980, 10, 380, 590)
    rows = []
    for line in excerpt or ['缺对应原稿，未核']:
        current = ''
        for ch in line:
            if d.textlength(current + ch, font=font) > 1300:
                rows.append(current)
                current = ''
            current += ch
        rows.append(current)
    result = Image.new('RGB', (1360, 668 + 30 * len(rows)), '#161b22')
    result.paste(sheet)
    d = ImageDraw.Draw(result)
    d.text((20, 607), '原稿（指定行）', font=font, fill='#ffe095')
    for i, row in enumerate(rows):
        d.text((20, 642 + i * 30), row, font=font, fill='white')
    rel, path = out_dir_inside(ctx['work'], f'.creator/scratch/cover/原格_{uuid.uuid4().hex}.jpg')
    path.parent.mkdir(parents=True, exist_ok=True)
    result.save(path, quality=93)
    from . import traced
    traced.made(ctx['work'], path, '原格对照')
    info['context'] = dict(sheet=rel, inputs={**files, rel: _digest(path)}, note=note)
    return f'原格对照 {rel}。{note}{IDENTITY}'


def saved_context(ctx, norm, path):
    from .common import inside

    layout = lookup_layout(ctx, norm, path)
    data = layout.get('context') if isinstance(layout, dict) else None
    if (
        not isinstance(data, dict)
        or not isinstance(data.get('inputs'), dict)
        or not isinstance(data.get('sheet'), str)
        or data.get('sheet') not in data['inputs']
    ):
        return '缺这版原格。可补 --original 素材/原图.png --region 20,40,300,400。' + IDENTITY
    try:
        for rel, digest in data['inputs'].items():
            if not digest or _source_stamp(inside(ctx['work'], rel, guess=None)[1]) != digest:
                raise Bad('文件已变')
    except Bad:
        return '原图、稿子或对照图有变化，请重新指定 --original 和 --region。' + IDENTITY
    return f"原格对照 {data['sheet']}。{data.get('note','')}{IDENTITY}"
