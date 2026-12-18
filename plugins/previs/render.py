"""出图：纯处理器的小光栅器，不要显卡驱动、不联网。装了 numpy 用深度缓冲（遮挡准、快），没有就退回画家算法（只用标准库，远的先画）。
给的是世界坐标的多边形和镜头，回一帧 RGB 字节。"""
import math
import struct
import zlib

from . import geom as g

try:   # 可选：软件自带的 Python 里有；没有就走下面的标准库做法
    import numpy as np
except ImportError:   # pragma: no cover - 机器检查会把它藏起来跑一遍
    np = None

NEAR = 0.05
OUTLINE = (40, 40, 44)


class Cam:
    """镜头：位置、三个方向、焦距、底片宽。"""

    def __init__(self, pos, look_at=None, rot=None, lens=35.0, sensor=36.0, roll=0.0):
        self.pos = tuple(float(x) for x in pos)
        self.lens, self.sensor = float(lens or 35), float(sensor or 36)
        if look_at is not None:
            f = g.norm(g.sub(look_at, self.pos))
            if f == (0.0, 0.0, 0.0):
                f = (0.0, 1.0, 0.0)
            r = g.cross(f, (0, 0, 1))
            r = g.norm(r) if g.length(r) > 1e-6 else (1.0, 0.0, 0.0)
            u = g.cross(r, f)
            a = math.radians(float(roll or 0))
            r, u = g.add(g.scale(r, math.cos(a)), g.scale(u, math.sin(a))), g.sub(g.scale(u, math.cos(a)), g.scale(r, math.sin(a)))
        else:
            m = g.euler(rot)
            f, u, r = g.app(m, (0, 0, -1)), g.app(m, (0, 1, 0)), g.app(m, (1, 0, 0))
        self.f, self.u, self.r = f, u, r

    def fpx(self, w):
        return w * self.lens / self.sensor

    def to_cam(self, p):
        d = g.sub(p, self.pos)
        return (g.dot(d, self.r), g.dot(d, self.u), g.dot(d, self.f))

    def project(self, p, w, h):
        """世界坐标的点落在画面哪儿：(x, y, 深度)，深度不大于 0 就是在镜头后面。"""
        x, y, z = self.to_cam(p)
        if z <= 1e-6:
            return None
        k = self.fpx(w)
        return (w / 2 + k * x / z, h / 2 - k * y / z, z)


def shade(color, n, center, lights, ambient, flat=False):
    """平涂着色：环境光 + 天光 + 每盏灯的漫反射。flat（糙画法）时明暗只差一点，同一个色块从哪边看都是一个颜色。"""
    k = ambient * 0.75 + 0.12 * (n[2] + 1) / 2
    tint = [k, k, k]
    for lt in lights:
        kind, power, lc = lt['type'], lt['power'], lt['rgb']
        if kind == 'sun':
            L, att = lt['dir'], 1.0
        else:
            d = g.sub(lt['pos'], center)
            dist = g.length(d) or 1e-6
            L, att = g.scale(d, 1 / dist), min(1.6, 9.0 / (dist * dist + 1.0))
            if kind == 'spot':
                c = g.dot(g.scale(L, -1), lt['dir'])
                half = math.cos(math.radians(lt['cone'] / 2))
                att *= max(0.0, min(1.0, (c - half) / 0.08 + 0.5)) if c < half + 0.04 else 1.0
        lam = max(0.0, g.dot(n, L)) * power * att * 0.7
        for i in range(3):
            tint[i] += lam * lc[i] / 255
    if flat:
        tint = [0.8 + 0.2 * min(1.4, t) / 1.4 * 1.25 for t in tint]   # 亮的一面不过 1.05、暗的一面不低于 0.8
    r, gg, b = g.rgb(color)
    return (min(255, int(r * tint[0])), min(255, int(gg * tint[1])), min(255, int(b * tint[2])))


def _clip_near(cv):
    """在镜头坐标里把多边形剪到镜头前面（深度不小于 NEAR）。"""
    out = []
    n = len(cv)
    for i in range(n):
        a, b = cv[i], cv[(i + 1) % n]
        ain, bin_ = a[2] >= NEAR, b[2] >= NEAR
        if ain:
            out.append(a)
        if ain != bin_:
            t = (NEAR - a[2]) / (b[2] - a[2])
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, NEAR))
    return out


def prepare(polys, cam, w, h, lights, ambient, flat=False):
    """世界多边形 → 屏幕三角形 [(x0,y0,z0, x1,y1,z1, x2,y2,z2, (r,g,b), 物体号)]。"""
    k = cam.fpx(w)
    tris = []
    for pts, color, two_sided, oid in polys:
        if len(pts) < 3:
            continue
        n = g.norm(g.cross(g.sub(pts[1], pts[0]), g.sub(pts[2], pts[0])))
        if n == (0.0, 0.0, 0.0) and len(pts) > 3:
            n = g.norm(g.cross(g.sub(pts[2], pts[0]), g.sub(pts[3], pts[0])))
        facing = g.dot(n, g.sub(cam.pos, pts[0]))
        if facing < 0:
            if not two_sided:
                continue
            n = g.scale(n, -1)
        cv = [cam.to_cam(p) for p in pts]
        if all(c[2] < NEAR for c in cv):
            continue
        if any(c[2] < NEAR for c in cv):
            cv = _clip_near(cv)
            if len(cv) < 3:
                continue
        center = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))
        col = shade(color, n, center, lights, ambient, flat)
        sp = [(w / 2 + k * x / z, h / 2 - k * y / z, z) for x, y, z in cv]
        xs = [p[0] for p in sp]
        ys = [p[1] for p in sp]
        if max(xs) < 0 or min(xs) > w or max(ys) < 0 or min(ys) > h:
            continue
        for i in range(1, len(sp) - 1):
            a, b, c = sp[0], sp[i], sp[i + 1]
            tris.append((a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2], col, oid))
    return tris


def raster(tris, w, h, sky, outline=True, base=None, keep=None):
    """三角形画成一帧 RGB 字节。
    base：先铺上一层已经画好的（颜色、深度、物体号），只往上画这些三角（镜头不动时背景只画一次）。
    keep：给一个 dict，画完、描边之前把三层缓冲存进 keep['layers']，下一帧当 base 用。没有 numpy 时这两个不起作用。"""
    if np is not None:
        return _raster_np(tris, w, h, sky, outline, base, keep)
    return _raster_py(tris, w, h, sky)


def _raster_np(tris, w, h, sky, outline, base=None, keep=None):
    if base is not None:
        img, inv, ids = base[0].copy(), base[1].copy(), base[2].copy()
    else:
        img = np.empty((h, w, 3), dtype=np.uint8)
        img[:, :] = g.rgb(sky)
        inv = np.zeros((h, w), dtype=np.float32)   # 1/深度，越大越近；0 是天
        ids = np.full((h, w), -1, dtype=np.int32)
    xs_all = np.arange(w, dtype=np.float32) + 0.5
    ys_all = np.arange(h, dtype=np.float32) + 0.5
    small, big = [], []
    for t in tris:
        (small if max(t[0], t[3], t[6]) - min(t[0], t[3], t[6]) < SMALL and max(t[1], t[4], t[7]) - min(t[1], t[4], t[7]) < SMALL else big).append(t)
    if small:
        _small_batch(small, w, h, img, inv, ids)
    for x0, y0, z0, x1, y1, z1, x2, y2, z2, col, oid in big:
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if abs(area) < 1e-9:
            continue
        xa = max(0, int(math.floor(min(x0, x1, x2))))
        xb = min(w - 1, int(math.ceil(max(x0, x1, x2))))
        ya = max(0, int(math.floor(min(y0, y1, y2))))
        yb = min(h - 1, int(math.ceil(max(y0, y1, y2))))
        if xa > xb or ya > yb:
            continue
        px = xs_all[xa:xb + 1]
        py = ys_all[ya:yb + 1, None]
        k = 1.0 / area
        # 三条边的符号距离，按行列分开算再相加，少开临时数组
        w0 = (((y1 - y2) * k) * px + ((x2 - x1) * k) * py) + ((x1 * y2 - x2 * y1) * k)
        w1 = (((y2 - y0) * k) * px + ((x0 - x2) * k) * py) + ((x2 * y0 - x0 * y2) * k)
        w2 = 1.0 - w0 - w1
        inside = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6)
        if not inside.any():
            continue
        # 墙面和地面常铺满画幅。直接在外框里比较深度，避免为每个像素生成行列坐标。
        box = np.s_[ya:yb + 1, xa:xb + 1]
        w0 *= 1.0 / z0
        w1 *= 1.0 / z1
        w2 *= 1.0 / z2
        w0 += w1
        w0 += w2
        inside &= w0 > inv[box]
        if not inside.any():
            continue
        np.copyto(inv[box], w0, where=inside)
        np.copyto(ids[box], oid, where=inside)
        for channel, value in enumerate(col):
            np.copyto(img[box][:, :, channel], value, where=inside)
    if keep is not None:
        keep['layers'] = (img.copy(), inv.copy(), ids.copy())
    if outline and base is not None and len(base) > 3:
        # 背景已经描好边了：只在这一帧新画的三角周围那一块重新描边，别处直接用描好的背景
        if not tris:
            return base[3].tobytes()
        xs = [v for t in tris for v in (t[0], t[3], t[6])]
        ys = [v for t in tris for v in (t[1], t[4], t[7])]
        x0, x1 = max(0, int(min(xs)) - 3), min(w, int(max(xs)) + 4)
        y0, y1 = max(0, int(min(ys)) - 3), min(h, int(max(ys)) + 4)
        out = base[3].copy()
        if x1 - x0 > 2 and y1 - y0 > 2:
            sub = img[y0:y1, x0:x1].copy()
            _outline(sub, inv[y0:y1, x0:x1], ids[y0:y1, x0:x1])
            ia, ib = (1 if y0 > 0 else 0), (-1 if y1 < h else None)
            ja, jb = (1 if x0 > 0 else 0), (-1 if x1 < w else None)
            out[y0:y1, x0:x1][ia:ib, ja:jb] = sub[ia:ib, ja:jb]
        return out.tobytes()
    if outline:
        _outline(img, inv, ids)
        if keep is not None:
            keep['outlined'] = img.copy()
    return img.tobytes()


def _outline(img, inv, ids):
    """在物体交界和同一物体里深度突变的地方描一道深色边（就地改 img）。"""
    h, w = ids.shape
    edge = np.zeros((h, w), dtype=bool)
    edge[:, 1:] |= ids[:, 1:] != ids[:, :-1]
    edge[1:, :] |= ids[1:, :] != ids[:-1, :]
    # 同一物体里深度跳得很厉害的地方（折角、前后两层）也描一下
    with np.errstate(divide='ignore'):
        depth = np.where(inv > 0, 1.0 / np.maximum(inv, 1e-12), 0)
    jump = np.zeros((h, w), dtype=bool)
    jump[:, 1:] |= np.abs(depth[:, 1:] - depth[:, :-1]) > 0.06 * np.maximum(depth[:, 1:], 0.5)
    jump[1:, :] |= np.abs(depth[1:, :] - depth[:-1, :]) > 0.06 * np.maximum(depth[1:, :], 0.5)
    line = (edge | jump) & (ids >= 0)
    img[line] = (img[line] * 0.35 + np.array(OUTLINE) * 0.65).astype(np.uint8)


SMALL = 15   # 外框不到 15 像素见方的小三角一起算


def _small_batch(tris, w, h, img, inv, ids):
    """一堆小三角一次算完：每个三角取外框里 16×16 个像素，逐像素取最近的那个再和深度缓冲比。"""
    a = np.array([t[:9] for t in tris], dtype=np.float64)
    cols = np.array([t[9] for t in tris], dtype=np.uint8)
    oids = np.array([t[10] for t in tris], dtype=np.int32)
    x0, y0, z0, x1, y1, z1, x2, y2, z2 = a.T
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    ok = np.abs(area) > 1e-9
    x0, y0, z0, x1, y1, z1, x2, y2, z2, area, cols, oids = (v[ok] for v in (x0, y0, z0, x1, y1, z1, x2, y2, z2, area, cols, oids))
    if area.size == 0:
        return
    xa = np.floor(np.minimum(np.minimum(x0, x1), x2)).astype(np.int64)
    ya = np.floor(np.minimum(np.minimum(y0, y1), y2)).astype(np.int64)
    off = np.arange(16)
    px = (xa[:, None, None] + off[None, None, :]).astype(np.float64)
    py = (ya[:, None, None] + off[None, :, None]).astype(np.float64)
    px, py = np.broadcast_arrays(px, py)
    cx, cy = px + 0.5, py + 0.5
    e = lambda v: v[:, None, None]
    w0 = ((e(x1) - cx) * (e(y2) - cy) - (e(x2) - cx) * (e(y1) - cy)) / e(area)
    w1 = ((e(x2) - cx) * (e(y0) - cy) - (e(x0) - cx) * (e(y2) - cy)) / e(area)
    w2 = 1.0 - w0 - w1
    m = (w0 >= -1e-6) & (w1 >= -1e-6) & (w2 >= -1e-6) & (px >= 0) & (px < w) & (py >= 0) & (py < h)
    ti, ry, rx_ = np.nonzero(m)
    if ti.size == 0:
        return
    iz = (w0[ti, ry, rx_] / z0[ti] + w1[ti, ry, rx_] / z1[ti] + w2[ti, ry, rx_] / z2[ti]).astype(np.float32)
    pix = py[ti, ry, rx_].astype(np.int64) * w + px[ti, ry, rx_].astype(np.int64)
    order = np.lexsort((-iz, pix))          # 同一像素里最近的排前面
    pix, iz, ti = pix[order], iz[order], ti[order]
    first = np.ones(pix.size, dtype=bool)
    first[1:] = pix[1:] != pix[:-1]
    pix, iz, ti = pix[first], iz[first], ti[first]
    flat_inv = inv.reshape(-1)
    win = iz > flat_inv[pix]
    pix, iz, ti = pix[win], iz[win], ti[win]
    flat_inv[pix] = iz
    img.reshape(-1, 3)[pix] = cols[ti]
    ids.reshape(-1)[pix] = oids[ti]


def _raster_py(tris, w, h, sky):
    """没有 numpy：远的先画，一行一行填色。遮挡偶尔不准，白模看站位够用。"""
    row = bytes(g.rgb(sky)) * w
    img = bytearray(row * h)
    order = sorted(tris, key=lambda t: -(t[2] + t[5] + t[8]) / 3)
    for x0, y0, _, x1, y1, _, x2, y2, _, col, _ in order:
        pts = sorted(((x0, y0), (x1, y1), (x2, y2)), key=lambda p: p[1])
        (ax, ay), (bx, by), (cx, cy) = pts
        if cy - ay < 1e-9:
            continue
        pix = bytes(col)
        for y in range(max(0, int(math.ceil(ay - 0.5))), min(h - 1, int(math.floor(cy - 0.5))) + 1):
            yc = y + 0.5
            xl = ax + (cx - ax) * (yc - ay) / (cy - ay)
            if yc < by:
                xr = ax + (bx - ax) * (yc - ay) / (by - ay) if by - ay > 1e-9 else bx
            else:
                xr = bx + (cx - bx) * (yc - by) / (cy - by) if cy - by > 1e-9 else bx
            if xl > xr:
                xl, xr = xr, xl
            a, b = max(0, int(math.ceil(xl - 0.5))), min(w - 1, int(math.floor(xr - 0.5)))
            if a <= b:
                img[(y * w + a) * 3:(y * w + b + 1) * 3] = pix * (b - a + 1)
    return bytes(img)


# ---------- 存图 ----------

def png_bytes(rgb, w, h):
    raw = b''.join(b'\x00' + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))

    def chunk(kind, data):
        c = struct.pack('>I', len(data)) + kind + data
        return c + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


def downscale(rgb, w, h, k):
    """缩小 k 倍（整数），拼联系表用。"""
    if k <= 1:
        return rgb, w, h
    nw, nh = w // k, h // k
    if np is not None:
        a = np.frombuffer(rgb, dtype=np.uint8).reshape(h, w, 3)[:nh * k, :nw * k]
        a = a.reshape(nh, k, nw, k, 3).mean(axis=(1, 3)).astype(np.uint8)
        return a.tobytes(), nw, nh
    out = bytearray()
    for y in range(nh):
        for x in range(nw):
            i = ((y * k) * w + x * k) * 3
            out += rgb[i:i + 3]
    return bytes(out), nw, nh


def paste(canvas, cw, img, w, h, x0, y0):
    for y in range(h):
        canvas[((y0 + y) * cw + x0) * 3:((y0 + y) * cw + x0 + w) * 3] = img[y * w * 3:(y + 1) * w * 3]


def fill_rect(canvas, cw, ch, x0, y0, w, h, col):
    pix = bytes(col)
    for y in range(max(0, y0), min(ch, y0 + h)):
        a, b = max(0, x0), min(cw, x0 + w)
        if a < b:
            canvas[(y * cw + a) * 3:(y * cw + b) * 3] = pix * (b - a)


# 3×5 的数字点阵：没有字体也能在图上写镜号
DIGITS = {'0': '111101101101111', '1': '010110010010111', '2': '111001111100111', '3': '111001111001111',
          '4': '101101111001001', '5': '111100111001111', '6': '111100111101111', '7': '111001001001001',
          '8': '111101111101111', '9': '111101111001111', '#': '000101111101000'}


def draw_digits(canvas, cw, ch, text, x, y, k, col=(255, 255, 255), bg=(0, 0, 0)):
    chars = [c for c in str(text) if c in DIGITS]
    fill_rect(canvas, cw, ch, x - k, y - k, (len(chars) * 4 + 1) * k, 7 * k, bg)
    for n, c in enumerate(chars):
        bits = DIGITS[c]
        for i, b in enumerate(bits):
            if b == '1':
                fill_rect(canvas, cw, ch, x + (n * 4 + i % 3) * k, y + (i // 3) * k, k, k, col)
