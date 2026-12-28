"""检查一批漫画页：尺寸异常、几乎全白或全黑、重复，以及角落里重复出现的水印。"""
from collections import defaultdict

from .common import Bad, cv2, np, read_image


def dhash(gray):
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA).astype(np.int16)
    return (small[:, 1:] > small[:, :-1]).ravel()


def blank_kind(gray, share=0.995):
    """几乎全白、几乎全黑返回 'white'、'black'，否则 None。"""
    if (gray >= 240).mean() >= share:
        return 'white'
    if (gray <= 15).mean() >= share:
        return 'black'
    return None


def size_outliers(sizes, tol=0.05):
    """sizes 是 {名: (宽, 高)}。以多数页的宽为准，宽差超过 tol 的、或高差一半以上的算异常。返回 {名: 原因}。"""
    if len(sizes) < 3:
        return {}
    widths = sorted(w for w, h in sizes.values())
    heights = sorted(h for w, h in sizes.values())
    mw, mh = widths[len(widths) // 2], heights[len(heights) // 2]
    out = {}
    for name, (w, h) in sizes.items():
        if abs(w - mw) > tol * mw:
            hint = '（宽约为多数页的两倍，疑似没拼回去的跨页，可用 panels stitch 对半拼）' if abs(w - 2 * mw) <= tol * 2 * mw else ''
            out[name] = f'宽 {w} 和多数页的宽 {mw} 差得多{hint}'
        elif abs(h - mh) > 0.5 * mh:
            out[name] = f'高 {h} 和多数页的高 {mh} 差了一半以上'
    return out


def duplicates(hashes, grays, max_bits=4, max_diff=4.0):
    """hashes {名: 64 位}，grays {名: 64x64 灰度}。返回 [(名, 名)]：指纹接近且像素也接近。"""
    names = sorted(hashes)
    out = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if int((hashes[a] != hashes[b]).sum()) <= max_bits and float(np.abs(grays[a].astype(np.int16) - grays[b].astype(np.int16)).mean()) <= max_diff:
                out.append((a, b))
    return out


CORNERS = {'左上': (0, 0), '右上': (1, 0), '左下': (0, 1), '右下': (1, 1)}


def corner_box(w, h, corner):
    cw, ch = max(16, int(0.3 * w)), max(16, int(0.12 * h))
    cx, cy = CORNERS[corner]
    return (w - cw if cx else 0), (h - ch if cy else 0), cw, ch


def _fixed_strokes(maps, share):
    """每页的边缘图 maps：在至少 share 的页上都（允许差一个像素）有笔画的位置，去掉长直线（页面边框、分格线）。"""
    kernel = np.ones((3, 3), np.uint8)
    count = np.zeros_like(maps[0], dtype=np.uint32)
    near = np.zeros_like(count)
    for m in maps:
        count += m
        near += cv2.dilate(m, kernel)
    pattern = ((near / len(maps) >= share) & (count / len(maps) >= share * 0.5)).astype(np.uint8)
    h, w = pattern.shape
    for shape in ((1, max(25, int(0.4 * w))), (max(25, int(0.4 * h)), 1)):
        pattern &= 1 - cv2.dilate(cv2.morphologyEx(pattern, cv2.MORPH_OPEN, np.ones(shape, np.uint8)), kernel)
    return pattern


def corner_edges(img):
    h, w = img.shape[:2]
    edges = {}
    for corner in CORNERS:
        x, y, cw, ch = corner_box(w, h, corner)
        g = cv2.cvtColor(img[y:y + ch, x:x + cw], cv2.COLOR_BGR2GRAY)
        edges[corner] = (cv2.Canny(cv2.GaussianBlur(g, (3, 3), 0), 40, 120) > 0).astype(np.uint8)
    return w, h, edges


def watermarks(images, sizes, min_pages=3, share=0.6):
    """images {名: 缩略图宽高和四角边缘图}，sizes {名: 原图 (宽, 高)}。原图同尺寸的页（至少 min_pages 张）里，某个角的同一位置反复出现同样的笔画（至少 share 的页都有），
    就报疑似水印。返回 [dict(corner, size, box, names, pages)]。"""
    groups = defaultdict(list)
    for name in images:
        groups[sizes[name]].append(name)
    found = []
    for names in groups.values():
        w, h, _ = images[names[0]]
        ow, oh = sizes[names[0]]
        if len(names) < min_pages:
            continue
        for corner in CORNERS:
            x, y, cw, ch = corner_box(w, h, corner)
            maps = [images[name][2][corner] for name in names]
            pattern = _fixed_strokes(maps, share)
            shifted = [np.roll(m, (7 + 13 * i, 11 + 29 * i), (0, 1)) for i, m in enumerate(maps)]
            if pattern.sum() < 4 * max(1, _fixed_strokes(shifted, share).sum()):
                continue   # 错开位置也一样多：是密集的网点画面，不是固定在同一处的图案
            kernel = np.ones((3, 3), np.uint8)
            if pattern.sum() < 0.004 * cw * ch:
                continue
            dilated = cv2.dilate(pattern, kernel)
            minimum = 0.5 * pattern.sum()
            have = [n for n, m in zip(names, maps) if (m & dilated).sum() >= minimum]
            if len(have) < share * len(names):
                continue
            ys, xs = np.where(pattern)
            if (xs.max() - xs.min() + 1) * (ys.max() - ys.min() + 1) > 0.7 * cw * ch:
                continue   # 占了大半个角，是画面或页面边框，不是水印
            found.append(dict(corner=corner, size=(ow, oh), box=tuple(int(round(v * ow / w)) for v in (x + xs.min(), y + ys.min(), xs.max() - xs.min() + 1, ys.max() - ys.min() + 1)),
                              names=have, pages=len(names)))
    return found


def check_pages(paths, tol=0.05):
    """paths 是 [(名, 绝对路径)]。返回 dict：sizes、outliers、blank、duplicates、watermarks、unreadable。"""
    if not paths:
        raise Bad('没有可检查的图片。')
    sizes, blanks, hashes, smalls, images, bad = {}, {}, {}, {}, {}, {}
    for name, path in paths:
        try:
            img = read_image(path)
        except Bad as error:
            bad[name] = str(error)
            continue
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        sizes[name] = (img.shape[1], img.shape[0])
        kind = blank_kind(gray)
        if kind:
            blanks[name] = kind
        else:
            hashes[name] = dhash(gray)
            smalls[name] = cv2.resize(gray, (64, 64), interpolation=cv2.INTER_AREA)
        scale = min(1.0, 1200 / max(img.shape[:2]))
        images[name] = corner_edges(img if scale >= 1 else cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA))
    return dict(sizes=sizes, outliers=size_outliers(sizes, tol), blank=blanks, duplicates=duplicates(hashes, smalls),
                watermarks=watermarks(images, sizes), unreadable=bad)


# ---------- 分格以后的自查 ----------

def _like_page(small):
    """缩小的页上哪些像素是页面底色（白页找白、黑页找黑）。"""
    g = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    s = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[:, :, 1]
    white = (g >= 225) & (s < 45)
    return white if white.mean() >= (g <= 30).mean() else (g <= 30)


def odd_cell(img, box):
    """一格看着不像一格时回原因（细长一条、几乎一片颜色），像就回空字符串。占了大半页的大格不报：多数真是一整幅大画，
    报了反而让模型整本不信自动分格。"""
    H, W = img.shape[:2]
    x, y, w, h = box
    if min(w, h) < 0.06 * min(W, H) or max(w, h) > 6 * max(1, min(w, h)):
        return '细长一条，像页边的字或切下来的碎片'
    crop = img[y:y + h, x:x + w]
    if crop.size and cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).std() < 14:
        return '几乎一片颜色，像空白或碎片'
    return ''


def missed_areas(img, boxes, side=800):
    """页上有画、却没落进任何一格的大块：[(x, y, w, h) 原图像素]。贴着页边的细长条（页边竖排的刊名、页码条）不算。"""
    H, W = img.shape[:2]
    k = side / max(H, W)
    small = cv2.resize(img, (max(1, round(W * k)), max(1, round(H * k))), interpolation=cv2.INTER_AREA)
    ink = (~_like_page(small)).astype(np.uint8)
    taken = np.zeros_like(ink)
    for x, y, w, h in boxes:
        taken[max(0, round(y * k) - 3):round((y + h) * k) + 3, max(0, round(x * k) - 3):round((x + w) * k) + 3] = 1
    ink[taken > 0] = 0
    ink = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    sh, sw = ink.shape
    out = []
    for i in range(1, n):
        x, y, w, h, area = (int(v) for v in stats[i])
        if w * h < 0.03 * ink.size or area < 0.012 * ink.size:
            continue
        edge = x <= 0.03 * sw or y <= 0.03 * sh or x + w >= 0.97 * sw or y + h >= 0.97 * sh
        if (edge and max(w, h) > 4 * min(w, h)) or max(w, h) > 6 * min(w, h):   # 页边竖排的刊名、页码条，细长的一条字
            continue
        if taken[y:y + h, x:x + w].mean() > 0.3:   # 框住的大半已经在别的格里：是格间的零碎连成一片，不是漏掉的一格
            continue
        out.append((round(x / k), round(y / k), min(W, round(w / k)), min(H, round(h / k))))
    return sorted(out, key=lambda b: -b[2] * b[3])[:2]
