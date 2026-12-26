"""智能抠像（MODNet）和消除笔（MI-GAN）的逐帧做法，再加量边缘、闪动、残留的那几个数。
post 智能抠像、post 消除 建活时把这个文件和 ai_models.py 复制进这件活的草稿文件夹，做.py 从那里引用（项目里的脚本不指向软件的安装位置）。
只用 numpy；有 OpenCV（发布包自带）就用它缩放、模糊、找连通块，没有就退回 Pillow 或纯 numpy。"""
try:
    import numpy as np
except ImportError:   # 发布包自带 numpy；没有时建活前 ai_easy 就会照实说做不了
    np = None

try:
    import cv2
except ImportError:
    cv2 = None
try:
    from PIL import Image, ImageFilter
except ImportError:
    Image = ImageFilter = None


# ---------- 小工具 ----------
def resize(a, w, h):
    """a：(高, 宽) 或 (高, 宽, 通道) 的 float32 或 uint8，双线性缩放。"""
    if cv2 is not None:
        return cv2.resize(a, (w, h), interpolation=cv2.INTER_LINEAR if (w * h) >= a.shape[0] * a.shape[1] else cv2.INTER_AREA)
    if Image is not None:
        if a.dtype == np.uint8:
            return np.asarray(Image.fromarray(a).resize((w, h), Image.BILINEAR))
        return np.asarray(Image.fromarray(a.astype(np.float32), mode='F').resize((w, h), Image.BILINEAR)) if a.ndim == 2 else \
            np.stack([resize(a[..., k], w, h) for k in range(a.shape[2])], -1)
    ys = (np.arange(h) * a.shape[0] / h).astype(int)
    xs = (np.arange(w) * a.shape[1] / w).astype(int)
    return a[ys][:, xs]


def blur(a, sigma):
    if sigma <= 0:
        return a
    if cv2 is not None:
        return cv2.GaussianBlur(a, (0, 0), sigma)
    if Image is not None and a.ndim == 2:
        return np.asarray(Image.fromarray(a.astype(np.float32), mode='F').filter(ImageFilter.GaussianBlur(sigma)))
    if Image is not None:
        return np.asarray(Image.fromarray(a.astype(np.uint8)).filter(ImageFilter.GaussianBlur(sigma))).astype(a.dtype)
    return a


def gray(rgb):
    return rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114


def largest_share(mask):
    """前景（True）里最大一块连着的占全部前景的比例；没有 OpenCV 时回 None（量不了零碎）。"""
    if cv2 is None or not mask.any():
        return None
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    if n <= 1:
        return None
    areas = stats[1:, cv2.CC_STAT_AREA]
    # 两个人分开站也是主体：面积不小于最大那块 15% 的都算主体，其余是零碎
    keep = areas[areas >= areas.max() * 0.15].sum()
    return float(keep / areas.sum())


# ---------- 智能抠像 ----------
class Matte:
    """一帧一帧抠人：MODNet 在短边约 512 的小图上出透明度，放大回原尺寸，静止的地方和上一帧的透明度平均（压闪动），再换背景。
    bg：('color', (r, g, b))、('image', 数组)、('blur', 半径)、('video', 取下一帧的函数)。soft：边缘柔化 0 到 10。"""

    def __init__(self, session, bg, soft=2, ref=512, steady=0.5):
        self.s, self.bg, self.soft, self.ref, self.steady = session, bg, soft, ref, steady
        self.name = session.get_inputs()[0].name
        self.prev_a = self.prev_g = None
        self.rows = []   # 每帧量的数

    def alpha(self, rgb):
        h, w = rgb.shape[:2]
        k = min(1.0, self.ref / max(h, w))
        rh, rw = max(32, int(round(h * k / 32)) * 32), max(32, int(round(w * k / 32)) * 32)
        x = resize(rgb, rw, rh).astype(np.float32)
        x = ((x / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)[None]
        a = np.asarray(self.s.run(None, {self.name: x})[0], dtype=np.float32)[0, 0]
        a = np.clip(resize(a, w, h), 0, 1)
        if self.soft:
            a = blur(a, self.soft * 0.6)
        return a

    def frame(self, rgb, seen=None):
        """rgb：(高, 宽, 3) uint8，原地换成换了背景的画面；回这一帧的透明度。seen：同一帧没遮过的画面，打了码的脸认不出是人，形状照它抠。"""
        seen = rgb if seen is None else seen
        a = self.alpha(seen)
        g = gray(seen.astype(np.float32))
        flick = None
        if self.prev_a is not None:
            quiet = np.clip(1 - np.abs(g - self.prev_g) / 12.0, 0, 1)   # 画面没动的程度
            still = quiet * self.steady   # 画面没动的地方多信上一帧一点
            a = a * (1 - still) + self.prev_a * still
            calm = quiet > 0.4   # 量闪动只看画面没动的地方，和 --steady 写多少无关；量的是压过以后真放出去的透明度
            flick = float(np.abs(a - self.prev_a)[calm].mean()) if calm.any() else 0.0
        self.prev_a, self.prev_g = a, g
        self.rows.append(measure_alpha(a, flick))
        back = self.background(rgb)
        out = rgb.astype(np.float32) * a[..., None] + back * (1 - a[..., None])
        rgb[...] = np.clip(out + 0.5, 0, 255).astype(np.uint8)
        return a

    def background(self, rgb):
        kind, val = self.bg
        h, w = rgb.shape[:2]
        if kind == 'color':
            return np.zeros((h, w, 3), np.float32) + np.array(val, np.float32)
        if kind == 'blur':
            return blur(rgb, val).astype(np.float32)
        if kind == 'image':
            return val.astype(np.float32)
        return val().astype(np.float32)


def measure_alpha(a, flick=None):
    fg = a >= 0.5
    semi = (a > 0.1) & (a < 0.9)
    # 边缘周长：前景和背景交界的像素数（横竖相邻的一对算一个）
    edge = int((fg[1:, :] != fg[:-1, :]).sum() + (fg[:, 1:] != fg[:, :-1]).sum())
    return dict(cover=float(fg.mean()), width=float(semi.sum() / edge) if edge else 0.0, main=largest_share(fg), flick=flick)


def matte_report(rows, height=720):
    """回 (给人看的几句, 数)。数：人物占画面、边缘过渡宽（原尺寸和按 720p 折算）、主体以外的零碎、帧间闪动、没抠到人的帧。"""
    if not rows:
        return '一帧都没有处理。', {}
    cover = [r['cover'] for r in rows]
    empty = [i for i, c in enumerate(cover) if c < 0.005]
    width = float(np.mean([r['width'] for r in rows if r['cover'] >= 0.005] or [0]))
    mains = [r['main'] for r in rows if r['main'] is not None]
    crumbs = (1 - float(np.mean(mains))) * 100 if mains else None
    flicks = [r['flick'] for r in rows if r['flick'] is not None]
    flick = float(np.mean(flicks)) * 100 if flicks else 0.0
    nums = dict(frames=len(rows), cover=round(float(np.mean(cover)) * 100, 1), edge_px=round(width, 2), edge_720=round(width * 720 / max(1, height), 2),
                crumbs=None if crumbs is None else round(crumbs, 2), flicker=round(flick, 3), empty=len(empty))
    lines = [f'人物平均占画面 {nums["cover"]}%；边缘半透明的过渡平均 {nums["edge_px"]} 像素宽（按 720p 折算 {nums["edge_720"]} 像素'
             + ('，头发丝能留住又不发虚）' if nums['edge_720'] <= 10 else '，边缘偏虚：--soft 调成 0）')]
    if crumbs is not None:
        lines.append(f'主体以外零碎抠出来的点占前景 {nums["crumbs"]}%' + ('（几乎没有）' if crumbs < 0.5 else '（有零碎：加大 --soft 或把这一段剪短）'))
    lines.append(f'画面没动的地方，透明度帧间平均变化 {nums["flicker"]}%' + ('（基本不闪）' if flick < 1 else '（边缘有闪动，可以加大 --steady）'))
    if empty:
        lines.append(f'有 {len(empty)} 帧几乎没抠到人（比如第 {empty[0] + 1} 帧）：那几帧里可能没有人，或者人太小、背对镜头。')
    return '；'.join(lines) + '。', nums


# ---------- 消除笔 ----------
class Eraser:
    """MI-GAN（pipeline 版）补掉框里的东西：给它框四周带一圈原画面的那一块和蒙版（框里 0、别处 255），出补好的一块。
    画面没动的地方和上一帧补出来的平均一下，压住逐帧补出来不一样造成的闪。"""

    def __init__(self, session, boxes, steady=0.5):
        self.s, self.boxes, self.steady = session, boxes, steady
        self.prev = self.prev_src = None
        self.rows = []
        self.first_src = self.first_out = None

    def frame(self, crop, origin):
        """crop：(高, 宽, 3) uint8，框外带一圈；origin：这一块左上角在整张画面的坐标。原地改。"""
        h, w = crop.shape[:2]
        mask = np.full((h, w), 255, np.uint8)
        ox, oy = origin
        for x, y, bw, bh in self.boxes:
            mask[max(0, y - oy):max(0, y - oy + bh), max(0, x - ox):max(0, x - ox + bw)] = 0
        src = crop.copy()
        out = np.asarray(self.s.run(None, {'image': crop.transpose(2, 0, 1)[None], 'mask': mask[None, None]})[0])[0].transpose(1, 2, 0)
        hole = mask == 0
        res = crop.astype(np.float32)
        res[hole] = out[hole]
        flick = None
        g = gray(src.astype(np.float32))
        if self.prev is not None and self.prev.shape == res.shape:
            ring = ~hole
            still = float(np.clip(1 - np.abs(g - self.prev_src)[ring].mean() / 6.0, 0, 1)) * self.steady   # 四周没怎么动：多信上一帧
            res[hole] = res[hole] * (1 - still) + self.prev[hole] * still
            inside = float(np.abs(res[hole] - self.prev[hole]).mean())   # 量压过以后真放出去的那份
            around = float(np.abs(g - self.prev_src)[ring].mean())
            flick = (inside, around)
        self.prev, self.prev_src = res.copy(), g
        crop[...] = np.clip(res + 0.5, 0, 255).astype(np.uint8)
        self.rows.append(measure_fill(src, crop, hole, flick))
        if self.first_src is None:
            self.first_src, self.first_out = src, crop.copy()


def _detail(g):
    return np.abs(np.diff(g, axis=0))[:, :-1] + np.abs(np.diff(g, axis=1))[:-1, :]


def measure_fill(src, out, hole, flick):
    gs, go = gray(src.astype(np.float32)), gray(out.astype(np.float32))
    ds, do = _detail(gs), _detail(go)
    h = hole[:-1, :-1].copy()
    ring = ~h
    # 只量框里面（往里缩 3 像素）：框边上补出来的颜色和四周接不上时的那一圈边，不算原来图案的残留
    for _ in range(3):
        h[1:, :] &= h[:-1, :].copy()
        h[:-1, :] &= h[1:, :].copy()
        h[:, 1:] &= h[:, :-1].copy()
        h[:, :-1] &= h[:, 1:].copy()
    if not h.any():
        h = hole[:-1, :-1]
    # 原来框里的图案（字、角标的边）还剩多少：框里原来和现在的细节的相关
    a, b = ds[h] - ds[h].mean(), do[h] - do[h].mean()
    left = float((a * b).sum() / (np.sqrt((a * a).sum() * (b * b).sum()) + 1e-6)) if h.any() else 0.0
    ratio = float(do[h].mean() / (ds[ring].mean() + 1e-6)) if h.any() and ring.any() else 1.0
    return dict(left=max(0.0, left), detail=ratio, flick=flick)


def erase_report(rows):
    if not rows:
        return '一帧都没有处理。', {}
    left = float(np.mean([r['left'] for r in rows])) * 100
    detail = float(np.median([r['detail'] for r in rows]))
    pairs = [r['flick'] for r in rows if r['flick'] is not None]
    inside = float(np.mean([p[0] for p in pairs])) if pairs else 0.0
    around = float(np.mean([p[1] for p in pairs])) if pairs else 0.0
    nums = dict(frames=len(rows), pattern_left=round(left, 1), detail_ratio=round(detail, 2), inside_change=round(inside, 2), around_change=round(around, 2))
    lines = [f'原来框里的图案（字、角标的笔画）和补完的相关度 {nums["pattern_left"]}%' + ('（基本看不出原来的东西）' if left < 15 else '（还留着一点轮廓：把框放大几像素再做）'),
             f'补出来的纹理是四周的 {nums["detail_ratio"]} 倍' + ('（和四周差不多）' if 0.5 <= detail <= 1.6 else '（太平，像糊了一块）' if detail < 0.5 else '（比四周花）')]
    if pairs:
        lines.append(f'框里逐帧变化 {nums["inside_change"]}，四周画面自己的变化 {nums["around_change"]}' +
                     ('（框里不比四周闪）' if inside <= around * 1.5 + 1 else '（框里比四周闪：背景不动的镜头可以加大 --steady）'))
    return '；'.join(lines) + '。', nums


def find_static_box(frames, where='任意', margin=6):
    """在几帧（(高, 宽, 3) uint8 的列表）里找一直不动的角标、水印：每一帧都有、位置不变的边。回 [x, y, w, h] 或 None。
    where：任意、左上、右上、左下、右下（只在那个角的四分之一画面里找）。"""
    if len(frames) < 3:
        return None
    h, w = frames[0].shape[:2]
    edges = np.stack([_detail(gray(f.astype(np.float32))) for f in frames])   # 每帧的细节
    steady = edges.min(0)                                                     # 每一帧都有的边
    spread = edges.std(0) / (edges.mean(0) + 1e-6)                            # 每帧都差不多强（角标）还是忽强忽弱（画面本身）
    score = steady * (steady > 20) * (spread < 0.3)
    zone = np.zeros_like(score, bool)
    hh, ww = score.shape
    sl = {'左上': (slice(0, hh // 2), slice(0, ww // 2)), '右上': (slice(0, hh // 2), slice(ww // 2, ww)), '左下': (slice(hh // 2, hh), slice(0, ww // 2)),
          '右下': (slice(hh // 2, hh), slice(ww // 2, ww))}.get(where)
    if sl:
        zone[sl] = True
    else:
        zone[:] = True
    hit = (score > 0) & zone
    if cv2 is not None:   # 角标的边是连成线的，画面里偶然稳定的点是零散的：只留周围也多是命中点的地方
        hit &= cv2.blur(hit.astype(np.float32), (5, 5)) > 0.15
    if hit.sum() < 20:
        return None
    if cv2 is not None:
        n, labels, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(hit.astype(np.uint8), np.ones((7, 7), np.uint8)), 8)
        if n <= 1:
            return None
        k = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        x, y, bw, bh = (int(v) for v in stats[k, :4])
    else:
        ys, xs = np.nonzero(hit)
        x, y, bw, bh = int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)
    x0, y0 = max(0, x - margin), max(0, y - margin)
    x1, y1 = min(w, x + bw + margin), min(h, y + bh + margin)
    if (x1 - x0) * (y1 - y0) > w * h * 0.25:   # 太大不像角标，是画面本身不动（固定机位的静物）
        return None
    return [x0, y0, x1 - x0, y1 - y0]
