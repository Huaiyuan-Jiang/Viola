"""跨页拼接和长图切页。"""
from .common import Bad, cv2, np

GAP_MAX = 4096   # stitch 两页中间最多空几个像素


def page_color(bgr):
    """页边的底色（四周一圈的中位数），拼接时补空白用。"""
    ring = np.concatenate([bgr[0].reshape(-1, 3), bgr[-1].reshape(-1, 3), bgr[:, 0].reshape(-1, 3), bgr[:, -1].reshape(-1, 3)])
    return tuple(int(v) for v in np.median(ring, axis=0))


def parse_fill(text, a, b):
    if text in (None, '', 'auto'):
        return tuple(int(round((x + y) / 2)) for x, y in zip(page_color(a), page_color(b)))
    named = {'white': (255, 255, 255), 'black': (0, 0, 0)}
    if text in named:
        return named[text]
    raw = text.lstrip('#')
    if len(raw) == 6 and all(c in '0123456789abcdefABCDEF' for c in raw):
        return int(raw[4:6], 16), int(raw[2:4], 16), int(raw[0:2], 16)
    raise Bad(f'--fill 写 auto、white、black 或 #rrggbb，你写的是 {text!r}。')


def stitch(first, second, order='rtl', align='scale', gap=0, fill='auto'):
    """把先读的页 first 和后读的页 second 拼成一张。order=rtl 日漫（first 在右），ltr（first 在左）。
    align：scale 缩放到同一高度（以较高的为准）；top、center、bottom 不缩放，矮的一页补底色对齐。返回 BGR 图。"""
    if order not in ('rtl', 'ltr'):
        raise Bad('--order 写 rtl（日漫，先读的页在右）或 ltr（先读的页在左）。')
    if align not in ('scale', 'top', 'center', 'bottom'):
        raise Bad('--align 写 scale、top、center 或 bottom。')
    if gap < 0:
        raise Bad('--gap 不能是负数。')
    if gap > GAP_MAX:   # 太宽的话拼图一下要几个 GB 的内存
        raise Bad(f'--gap 最多 {GAP_MAX}（像素），两页中间空这么多就够了。你写的是 {gap}。')
    left, right = (second, first) if order == 'rtl' else (first, second)
    color = parse_fill(fill, left, right)
    height = max(left.shape[0], right.shape[0])
    if align == 'scale':
        def fit(img):
            if img.shape[0] == height:
                return img
            w = max(1, round(img.shape[1] * height / img.shape[0]))
            return cv2.resize(img, (w, height), interpolation=cv2.INTER_LANCZOS4)
        left, right = fit(left), fit(right)
    canvas = np.empty((height, left.shape[1] + gap + right.shape[1], 3), np.uint8)
    canvas[:] = color
    for img, x in ((left, 0), (right, left.shape[1] + gap)):
        spare = height - img.shape[0]
        y = {'top': 0, 'scale': 0, 'center': spare // 2, 'bottom': spare}[align]
        canvas[y:y + img.shape[0], x:x + img.shape[1]] = img
    return canvas


def blank_runs(bgr, tol=14, min_gap=None):
    """整行几乎是同一种颜色的行连成的空白带，且颜色是这张图最常见的空白色。返回 [(起行, 止行)]，止不含。"""
    h, w = bgr.shape[:2]
    spread = (bgr.max(axis=1).astype(np.int16) - bgr.min(axis=1).astype(np.int16)).max(axis=1)
    flat = spread <= tol
    if not flat.any():
        return []
    colors = np.median(bgr[flat], axis=1)
    keys = (colors // 24).astype(int)
    uniq, counts = np.unique(keys, axis=0, return_counts=True)
    main = np.median(colors[(keys == uniq[counts.argmax()]).all(axis=1)], axis=0)
    ok = np.zeros(h, bool)
    ok[np.where(flat)[0]] = np.abs(colors - main).max(axis=1) <= 24
    min_gap = min_gap or max(12, w // 40)
    edges = np.diff(np.concatenate(([0], ok.astype(np.int8), [0])))
    runs = list(zip(np.where(edges == 1)[0], np.where(edges == -1)[0]))
    return [(int(a), int(b)) for a, b in runs if b - a >= min_gap]


def slice_strip(bgr, height=None, min_gap=None):
    """把条漫长图在空白带里切成几段。返回 (段列表 [(y0, y1)], 说明列表)。"""
    h, w = bgr.shape[:2]
    target = int(2 * w if height is None else height)
    if target < 200:
        raise Bad('--height 太小，至少写 200（像素）。')
    target = min(target, max(h, 200))   # 比整张图还高就是不切；几十位的数乘 1.25 会溢出
    runs = blank_runs(bgr, min_gap=min_gap)
    centers = [(a + b) // 2 for a, b in runs]
    notes, cuts, start = [], [], 0
    while h - start > 1.25 * target:
        window = [c for c in centers if start + 0.5 * target <= c <= start + 1.25 * target]
        if window:
            cut = min(window, key=lambda c: abs(c - (start + target)))
        else:
            later = [c for c in centers if c > start + 1.25 * target]
            if not later:
                notes.append(f'从第 {start} 行起到图尾没有找到够宽的空白带，最后一段比目标高（{h - start} 行）。')
                break
            cut = later[0]
            notes.append(f'第 {start} 行起 {cut - start} 行内没有空白带可切，这一段比目标高。')
        if h - cut < 0.2 * target:   # 剩下的太短，不如并进这一段
            break
        cuts.append((start, cut))
        start = cut
    cuts.append((start, h))
    return cuts, notes


SHEET_COLS, SHEET_ROWS = 5, 6        # 一张总览 5 列 6 行，30 格
TILE_W, TILE_H, LABEL_H = 236, 196, 26   # 连标签整张 1200×1356，MiniMax 能直接看


def contact_sheets(items, folder, width=1200):
    """每格的原图裁块拼成总览：items 是 [(标签, 裁块 BGR, 要不要标红)]，标签写在每格左上角（只用英文数字）。
    整张宽 width（底座给的看图宽度，不超过 1200）：1000 以上一行 5 格，窄的一行 3 格，一张 6 行。
    写 folder/格子总览_1.jpg、_2.jpg……，回文件名列表，省得模型临场写拼图脚本认格子。"""
    from .common import write_image
    width = max(480, min(SHEET_COLS * (TILE_W + 4), int(width or 1200)))
    cols = SHEET_COLS if width >= 1000 else 3
    tile_w = width // cols - 4
    tile_h = tile_w * TILE_H // TILE_W
    names = []
    per = cols * SHEET_ROWS
    for start in range(0, len(items), per):
        chunk = items[start:start + per]
        rows = (len(chunk) + cols - 1) // cols
        sheet = np.full((rows * (tile_h + LABEL_H), cols * (tile_w + 4), 3), 40, np.uint8)
        for n, (label, crop, flag) in enumerate(chunk):
            r, c = divmod(n, cols)
            x0, y0 = c * (tile_w + 4), r * (tile_h + LABEL_H)
            if crop is not None and crop.size:
                k = min(tile_w / crop.shape[1], tile_h / crop.shape[0])
                tw, th = max(1, int(crop.shape[1] * k)), max(1, int(crop.shape[0] * k))
                thumb = cv2.resize(crop, (tw, th), interpolation=cv2.INTER_AREA)
                ox, oy = x0 + (tile_w - tw) // 2, y0 + LABEL_H + (tile_h - th) // 2
                sheet[oy:oy + th, ox:ox + tw] = thumb
            color = (60, 60, 255) if flag else (0, 215, 255)
            cv2.putText(sheet, label, (x0 + 4, y0 + 19), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2, cv2.LINE_AA)
            if flag:
                cv2.rectangle(sheet, (x0, y0 + LABEL_H), (x0 + tile_w - 1, y0 + LABEL_H + tile_h - 1), (60, 60, 255), 3)
        name = f'格子总览_{start // per + 1}.jpg'
        write_image(folder / name, sheet, 85)
        names.append(name)
    return names
