"""分格：找出漫画页上每一格的框，按阅读顺序排好。

做法：先判断页面底色（白或黑），底色以外的像素连成块，一块一格。几格被对白气泡、拟声字连在一起时，
在整块里找「几乎全是底色的横带或竖带，两侧各有一条笔直的边」把它们切开。切不开的（格子之间没有空隙）算一格。
斜切的格子靠连通块天然分开，裁出来的图在格子轮廓外面填黑。
"""
from .common import cv2, np

WORK_SIDE = 1600      # 检测时把长边缩到这么长，框再换算回原图
MAX_PANELS = 16       # 多于这个数多半是图案页、网格页，当整页大图


def pick_background(gray, sat):
    """页面底色：'white'、'black'，都不像就返回 None。"""
    white = (gray >= 232) & (sat < 40)
    black = gray <= 24
    ring = max(2, int(min(gray.shape) * 0.02))
    edge = np.zeros(gray.shape, bool)
    edge[:ring] = edge[-ring:] = True
    edge[:, :ring] = edge[:, -ring:] = True
    rw, rb = white[edge].mean(), black[edge].mean()
    if max(rw, rb) >= 0.2:
        return 'white' if rw >= rb else 'black'
    gw, gb = white.mean(), black.mean()
    if max(gw, gb) >= 0.1:
        return 'white' if gw >= gb else 'black'
    return None


def foreground(small):
    """返回 (实心掩码, 底色)。实心掩码里 1 是格子（格子里的白底也算），0 是页边和格间空隙。"""
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    sat = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)[:, :, 1]
    bg = pick_background(gray, sat)
    if bg is None:
        return None, None, gray
    like = ((gray >= 232) & (sat < 40)) if bg == 'white' else (gray <= 24)
    fg = (~like).astype(np.uint8)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    return fill_holes(fg), bg, gray


def fill_holes(fg):
    """把格子里的白底（气泡、天空）填成实心。页边连通的底色、格间窄缝（最宽处内切圆小）保留为空隙，
    格子之间被气泡连起来时，窄缝不会被当成格子里面的洞填上。"""
    bgm = (1 - fg).astype(np.uint8)
    count, labels = cv2.connectedComponents(bgm, connectivity=4)
    if count <= 1:
        return fg
    dist = cv2.distanceTransform(bgm, cv2.DIST_L2, 3)
    widest = np.zeros(count, np.float32)
    np.maximum.at(widest, labels.ravel(), dist.ravel())
    on_edge = np.zeros(count, bool)
    for line in (labels[0], labels[-1], labels[:, 0], labels[:, -1]):
        on_edge[np.unique(line)] = True
    keep = on_edge | (widest < 0.016 * max(fg.shape))
    keep[0] = True
    return (~keep[labels] | (fg > 0)).astype(np.uint8)


def _runs(flags):
    """布尔数组里连续 True 的 (起, 止) 段，止不含。"""
    edges = np.diff(np.concatenate(([0], flags.astype(np.int8), [0])))
    return list(zip(np.where(edges == 1)[0], np.where(edges == -1)[0]))


def _cuts(cov, gap_min, tol=0.35, strong=0.45):
    """沿一个方向找可以切开的空带：覆盖率 <= tol、够宽、两侧紧挨着的行（列）要有一条几乎笔直铺满的边。"""
    n = len(cov)
    out = []
    for a, b in _runs(cov <= tol):
        if a == 0 or b == n or b - a < gap_min:
            continue
        if cov[max(0, a - 3):a].max() >= strong and cov[b:b + 3].max() >= strong:
            out.append((int(a), int(b)))
    return out


def _bounds(mask):
    ys, xs = np.where(mask)
    if not len(ys):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def frame_lines(gray):
    """画出来的边框线的候选：笔直的边缘，而且紧挨着有黑色（边框线是黑的）。返回 (高, 宽, 2) 的 0/1 数组，
    第 0 层用来找横线，第 1 层用来找竖线。"""
    edge = (cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 60, 160) > 0).astype(np.uint8)
    dark = (gray < 90).astype(np.uint8)
    out = np.zeros(gray.shape + (2,), np.uint8)
    for axis in (0, 1):
        near = np.ones((9, 1) if axis == 0 else (1, 9), np.uint8)
        out[:, :, axis] = edge & cv2.dilate(dark, near)
    return out


def _line_cuts(lines, mask, axis, min_seg):
    """没有空隙的格子靠画出来的边框线分开：找横贯（竖贯）这一块的笔直黑线，返回要切的行（列）。"""
    h, w = mask.shape
    length = w if axis == 0 else h
    run = max(40, int(0.3 * length))
    if run >= length:
        return []
    kernel = np.ones((1, run) if axis == 0 else (run, 1), np.uint8)
    e = cv2.morphologyEx(cv2.morphologyEx(lines[:, :, axis] * mask, cv2.MORPH_CLOSE, np.ones((1, 5) if axis == 0 else (5, 1), np.uint8)), cv2.MORPH_OPEN, kernel)
    cover = cv2.dilate((e.sum(axis=1 - axis) / float(length)).astype(np.float32).reshape(-1, 1), np.ones((7, 1), np.uint8)).ravel()
    n = len(cover)
    cuts = []
    for a, b in _runs(cover >= 0.35):
        c = (a + b) // 2
        if c < min_seg or n - c < min_seg or (cuts and c - cuts[-1] < min_seg):
            continue
        cuts.append(int(c))
    return cuts


def _drop_tiny(cuts, mask, axis, min_area):
    """边框线切出的碎块太小，多半是画里的直线：去掉挨着碎块的那条线，让碎块并回邻居。"""
    cuts = list(cuts)
    size = mask.shape[axis]
    while cuts:
        bounds = [0] + cuts + [size]
        areas = [int((mask[a:b] if axis == 0 else mask[:, a:b]).sum()) for a, b in zip(bounds, bounds[1:])]
        small = min(range(len(areas)), key=areas.__getitem__)
        if areas[small] >= min_area:
            break
        cuts.pop(small if small < len(cuts) else len(cuts) - 1)
    return cuts


def split_block(mask, edges, gap_min, min_seg, min_area, depth=0):
    """把一块掩码按空带、再按边框线切成几块，返回 [(掩码, (x0, y0, x1, y1) 相对这块左上角)]。"""
    box = _bounds(mask)
    if box is None:
        return []
    x0, y0, x1, y1 = box
    mask = mask[y0:y1, x0:x1]
    edges = None if edges is None else edges[y0:y1, x0:x1]
    if depth < 10:
        for finder in ('gap', 'line') if edges is not None else ('gap',):
            for axis in (0, 1):
                if finder == 'gap':
                    cuts = _cuts(mask.mean(axis=1 - axis), gap_min)   # axis 0：每一行的覆盖率，切横带
                    spans = [v for cut in cuts for v in cut]
                else:
                    spans = _drop_tiny(_line_cuts(edges, mask, axis, min_seg), mask, axis, min_area)
                if not spans:
                    continue
                size = mask.shape[0] if axis == 0 else mask.shape[1]
                bounds = [0] + spans + [size]
                if finder == 'line':
                    bounds = [0] + [v for c in spans for v in (c, c)] + [size]
                pieces = []
                for k in range(0, len(bounds), 2):
                    a, b = bounds[k], bounds[k + 1]
                    sl = (slice(a, b), slice(None)) if axis == 0 else (slice(None), slice(a, b))
                    ox, oy = (0, a) if axis == 0 else (a, 0)
                    for sub, (sx0, sy0, sx1, sy1) in split_block(mask[sl], None if edges is None else edges[sl], gap_min, min_seg, min_area, depth + 1):
                        pieces.append((sub, (sx0 + ox + x0, sy0 + oy + y0, sx1 + ox + x0, sy1 + oy + y0)))
                return pieces
    return [(mask, (x0, y0, x1, y1))]


def order_boxes(boxes, direction='rtl'):
    """boxes 是 (x, y, w, h) 的列表，返回阅读顺序下的下标。direction：rtl 日漫，ltr 左到右，ttb 条漫只从上到下。"""
    if direction == 'ttb':
        return sorted(range(len(boxes)), key=lambda i: (boxes[i][1], boxes[i][0]))
    rtl = direction == 'rtl'
    page_w = max(b[0] + b[2] for b in boxes) if boxes else 1
    page_h = max(b[1] + b[3] for b in boxes) if boxes else 1

    def span(i, axis):
        x, y, w, h = boxes[i]
        if axis == 1:
            return y, y + h
        return (-(x + w), -x) if rtl else (x, x + w)

    def walk(idx, depth=0):
        if len(idx) <= 1:
            return list(idx)
        for axis in (1, 0):   # 先试横着一刀切开（上下两组），再试竖着切（左右两组）
            tol = 0.02 * (page_h if axis == 1 else page_w)
            groups, cur, reach = [], [], None
            for i in sorted(idx, key=lambda i: span(i, axis)):
                start, end = span(i, axis)
                if cur and start >= reach - tol:
                    groups.append(cur)
                    cur, reach = [], None
                cur.append(i)
                reach = end if reach is None else max(reach, end)
            groups.append(cur)
            if len(groups) > 1 and depth < 12:
                return [j for g in groups for j in walk(g, depth + 1)]
        # 切不开（斜切、互相穿插）：按行聚，一行里按方向排
        rows = []
        for i in sorted(idx, key=lambda i: boxes[i][1]):
            x, y, w, h = boxes[i]
            if rows and rows[-1]['top'] <= y + h / 2 < rows[-1]['bottom']:
                rows[-1]['items'].append(i)
            else:
                rows.append(dict(top=y, bottom=y + h, items=[i]))
        out = []
        for row in rows:
            out += sorted(row['items'], key=lambda i: -(boxes[i][0] + boxes[i][2] / 2) if rtl else boxes[i][0])
        return out
    return walk(list(range(len(boxes))))


def attach_balloons(panels, gray, bg):
    """条漫里飘在留白上的对白气泡、拟声字，白底占一半以上，不算一格：并进离它最近的画面。"""
    def whiteish(p):
        x, y, w, h = p['box']
        part = gray[y:y + h, x:x + w]
        return ((part >= 232) if bg == 'white' else (part <= 24)).mean() >= 0.5
    art = [p for p in panels if not whiteish(p)]
    if not art:
        return panels
    for p in panels:
        if p in art:
            continue
        x, y, w, h = p['box']
        near = min(art, key=lambda q: max(0, q['box'][1] - (y + h), y - (q['box'][1] + q['box'][3])))
        qx, qy, qw, qh = near['box']
        x0, y0, x1, y1 = min(x, qx), min(y, qy), max(x + w, qx + qw), max(y + h, qy + qh)
        near['box'], near['mask'] = (x0, y0, x1 - x0, y1 - y0), None
    return art


def find_panels(bgr, direction='rtl'):
    """返回 (格子列表, 说明)。格子是 dict(box=(x, y, w, h) 原图坐标, mask=格子轮廓掩码或 None)，已按阅读顺序排好。
    说明是 dict(whole_page=是否整页当一格, reason=原因)。"""
    height, width = bgr.shape[:2]
    scale = min(1.0, WORK_SIDE / max(height, width))
    small = cv2.resize(bgr, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA) if scale < 1 else bgr
    sh, sw = small.shape[:2]
    whole = dict(box=(0, 0, width, height), mask=None)
    solid, bg, gray = foreground(small)
    edges = None if direction == 'ttb' else frame_lines(gray)   # 条漫的格子靠留白分开，不用边框线
    if solid is None:
        return [whole], dict(whole_page=True, reason='页边没有干净的底色，像出血的整页大图')
    count, labels, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    area = sh * sw
    gap_min = max(3, int(0.004 * max(sh, sw)))
    min_seg = max(12, int(0.08 * min(sh, sw)))
    min_area = int(0.04 * area)
    panels = []
    for k in range(1, count):
        x, y, w, h, a = stats[k]
        if a < 0.01 * area:
            continue
        comp = labels[y:y + h, x:x + w] == k
        for mask, (x0, y0, x1, y1) in split_block(comp, None if edges is None else edges[y:y + h, x:x + w], gap_min, min_seg, min_area):
            pw, ph = x1 - x0, y1 - y0
            if pw * ph < 0.025 * area or min(pw, ph) < min_seg:
                continue
            panels.append(dict(box=(int(x) + x0, int(y) + y0, pw, ph), mask=mask))
    if direction == 'ttb' and len(panels) > 1:
        panels = attach_balloons(panels, gray, bg)
    if not panels:
        return [whole], dict(whole_page=True, reason='没有找到像格子的东西，整页当一格')
    if len(panels) > MAX_PANELS:
        return [whole], dict(whole_page=True, reason=f'找到 {len(panels)} 块，多半是图案或网格页，整页当一格')
    for p in panels:   # 换算回原图坐标
        x, y, w, h = p['box']
        x0, y0 = int(round(x / scale)), int(round(y / scale))
        x1, y1 = min(width, int(round((x + w) / scale))), min(height, int(round((y + h) / scale)))
        p['box'] = (x0, y0, x1 - x0, y1 - y0)
        p['mask'] = p['mask'] if p['mask'] is not None and p['mask'].mean() < 0.9 else None   # 基本是方的就不抠轮廓
    ordered = [panels[i] for i in order_boxes([p['box'] for p in panels], direction)]
    if len(ordered) == 1 and ordered[0]['box'][2] * ordered[0]['box'][3] >= 0.7 * width * height:
        return ordered, dict(whole_page=True, reason='只有一个几乎占满整页的格子，当整页大图')
    return ordered, dict(whole_page=False, reason='')


def render_panel(bgr, panel, canvas_w, canvas_h, max_scale=2.0):
    """把一格等比缩放放到黑底画布正中。返回 (画布, 实际缩放倍数)。不裁内容；放大不超过 max_scale。"""
    x, y, w, h = panel['box']
    crop = bgr[y:y + h, x:x + w].copy()
    mask = panel.get('mask')
    if mask is not None:
        m = cv2.resize(mask.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST)
        m = cv2.dilate(m, np.ones((5, 5), np.uint8))
        crop[m == 0] = 0
    ratio = min(canvas_w / w, canvas_h / h, max_scale)
    nw, nh = max(1, round(w * ratio)), max(1, round(h * ratio))
    if (nw, nh) != (w, h):
        crop = cv2.resize(crop, (nw, nh), interpolation=cv2.INTER_AREA if ratio < 1 else cv2.INTER_LANCZOS4)
    canvas = np.zeros((canvas_h, canvas_w, 3), np.uint8)
    ox, oy = (canvas_w - nw) // 2, (canvas_h - nh) // 2
    canvas[oy:oy + nh, ox:ox + nw] = crop
    return canvas, ratio
