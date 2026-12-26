"""追踪拼贴做完以后再看一遍成片：四条边有没有露出没画面的黑边，头是不是一直在该在的位置。只提醒，不拦着用。

不用画的那份代码，也不信跟头时自己说的：成片、原片各解码一遍（顶替后期检查本来就要逐帧比的那一遍，不多解码），照这件活记下的镜头
（结果.json 里的 trail：每一帧对着哪一点、放大几倍、转几度），算出成片这一处本来该是原片的哪里，再拿成片里真有的画面来对。
- 边：最外面一圈一个点一个点看。成片是黑的、原片那一处不黑，才是露边；原片那里本来就黑（黑底的舞台、自带的黑边、黑衣服）不算。
- 头：在成片里头该在的地方认脸。认得到就是跟住了；那里没有，就到整张原片里找，分清是人走出去了、转过身认不出，还是人好好的镜头没对着、对着的是另一个人。
没有镜头的记录（以前的版本做的）、记录和成片对不上的，照实说没查，不当成过了。"""
import bisect
import contextlib
import json
import math
from types import SimpleNamespace

from . import faces, layout, tile_cover

NOTE = '追踪拼贴'
LONG = 960          # 对画面、认脸用的小图长边
BARE = ((26, 48), (9, 27), (4, 14))   # 成片暗到前一个数以下、原片那一处亮过后一个数，才算露了边：两头都给压缩留着余地。后两档管夜景：露出来的是纯黑，原片再暗也还有一点亮
BLACK, LIT = BARE[0]
LEAST = 12          # 一条边上露出来的加起来不到这么多像素的不算（压缩的毛刺）
FACE, VIEW = 40, 160   # 认脸时把头那一带摆正、缩放成脸 40 像素宽、整张 160 像素
WHOLE = 640         # 到整张画面里找脸时缩到这么宽
NEAR = 0.6          # 认到的脸离该在的地方不超过几个脸宽，算对得上；整张画面里找到的放宽到一个
SEEN, FAINT = 0.6, 0.4   # 认脸的分数：在该在的地方有 FAINT 就够；说「人在别处」要高过 SEEN
BRIEF = 4           # 没对准、跟丢不到这么多帧的不说（认脸自己偶尔抖一下）
EDGES = ('上边', '下边', '左边', '右边')


# ---- 成片上的一点是原片的哪里（和画的那份各写各的，那边错了这边看得出来） ----
def fold(np, v, size):
    """镜子墙上的一点折回原画面里的哪一点；第二样是在不在翻过来的那一格里（1 正、-1 反）。"""
    v = np.mod(v, 2 * size)
    back = v >= size
    return np.where(back, 2 * size - v, v), np.where(back, -1.0, 1.0)


def into_triangle(np, x, y, side):
    """万花筒：点一次次对着三面镜子翻，翻到正中间那一格里。"""
    r = side / (2 * math.sqrt(3))
    for _ in range(24):
        off = 0.0
        for a in (math.pi / 2, -math.pi / 6, -5 * math.pi / 6):
            over = np.maximum(math.cos(a) * x + math.sin(a) * y - r, 0)
            x, y, off = x - 2 * over * math.cos(a), y - 2 * over * math.sin(a), max(off, float(over.max(initial=0)))
        if off <= 0:
            break
    return x, y


def back_to_source(np, cam, box, size, X, Y):
    """成片上的点 (X, Y) 照镜头 cam 说的，是原片上的哪一点，在不在左右、上下翻过来的那一格。cam 是 (fx, fy, ax, ay, 放大, 转, 镜子转, 镜子收)，box 是原片真有画面的那一块。"""
    fx, fy, ax, ay, zoom, turn, mirror, tight = cam
    x, y = np.asarray(X, float) - ax, np.asarray(Y, float) - ay
    if tight * math.hypot(max(ax, size[0] - ax), max(ay, size[1] - ay)) > 1:
        c, s = math.cos(math.radians(mirror)), math.sin(math.radians(mirror))
        u, v = into_triangle(np, c * x + s * y, -s * x + c * y, 2 * math.sqrt(3) / tight)
        x, y = c * u - s * v, s * u + c * v
    c, s = math.cos(math.radians(turn)) / zoom, math.sin(math.radians(turn)) / zoom
    u, px = fold(np, fx + c * x + s * y, box[2] - box[0])
    v, py = fold(np, fy - s * x + c * y, box[3] - box[1])
    return u + box[0], v + box[1], px, py


# ---- 一帧一帧看 ----
class Face:
    """认到的一张脸，原片像素：中心、大小，和它的样子（一小张灰图、头发和脸和衣服的颜色）。"""

    def __init__(self, x, y, size, shape, tint):
        self.x, self.y, self.size, self.shape, self.tint = x, y, size, shape, tint

    def far(self, other):
        """离另一张脸几个脸宽。"""
        return math.hypot(self.x - other.x, self.y - other.y) / max(self.size, other.size, 1.0)


class Watch:
    """一帧一帧看过去。edges 是成片最外面那一圈的亮度（上、下、左、右各一条），film、source 是成片、原片的小图（RGB）。"""

    def __init__(self, trail, route, size, fps, eyes):
        self.cv2, self.np = faces.libs()
        self.size, self.fps, self.eyes, self.trail, self.route = size, fps, eyes, trail, route
        self.box, self.n = route['picture'], len(route['x'])
        self.open, self.fits, self.kinds, self.mine, self.met = [], [], [], {}, {}   # 露出来的边、镜头对得上几成、每帧头怎么样、每帧他的脸、哪几帧看过整张画面
        self.frames = self.changed = self.many = 0
        self.last = None
        near = round(0.6 * fps)
        self.aside = [any(h == 'n' for h in route['how'][max(0, i - near):i + near + 1]) for i in range(self.n)]   # 人不在的前后半秒，镜头正慢慢退回去、接回来

    def cams(self, i):
        """这一帧快门开着的那一小会儿镜头经过的几处；不甩的时候只有一处。"""
        mid, ends = self.trail['mid'][i], self.trail['ends'].get(str(i))
        if not ends:
            return [mid]
        return [[u + (v - u) * k for u, v in zip(lo, hi)] for lo, hi, ks in ((ends[0], mid, (0.1, 0.4, 0.7)), (mid, ends[1], (0.0, 0.3, 0.6, 0.9))) for k in ks]

    def want(self, i, small, X, Y):
        """成片这几个点上本来该有多亮（镜头甩着的时候是一路上的平均）。small 是原片小图的亮度。"""
        cv2, np = self.cv2, self.np
        (h, w), total, cams = small.shape, 0, self.cams(i)
        for cam in cams:
            u, v, _, _ = back_to_source(np, cam, self.box, self.size, X, Y)
            mx, my = (u * w / self.size[0] - 0.5).astype(np.float32), (v * h / self.size[1] - 0.5).astype(np.float32)
            total = total + cv2.remap(small, mx.reshape(1, -1), my.reshape(1, -1), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)[0].astype(np.float32)
        return total / len(cams)

    def add(self, edges, film, source):
        cv2, np = self.cv2, self.np
        i, (W, H) = self.frames, self.size
        self.frames += 1
        off = cv2.resize(cv2.absdiff(film, source), (max(1, film.shape[1] // 8), max(1, film.shape[0] // 8)), interpolation=cv2.INTER_AREA)
        self.changed += int(off.max()) > 12
        if i >= self.n:
            return
        old = None
        for side, line in enumerate(edges):
            dark = line < BLACK
            if not dark.any():
                continue
            if old is None:   # 取附近最暗的：镜头差一两个像素、压缩糊一点，都不会把本来黑的当成亮的
                old = cv2.erode(cv2.cvtColor(source, cv2.COLOR_RGB2GRAY), np.ones((5, 5), np.uint8))
            each = (W if side < 2 else H) / len(line)
            at, still = (np.arange(len(line)) + 0.5) * each, np.full(len(line), (0.5, H - 0.5, 0.5, W - 0.5)[side])
            real = self.want(i, old, *((at, still) if side < 2 else (still, at)))
            much = float(np.any([(line < b) & (real > lit) for b, lit in BARE], axis=0).sum()) * each
            if much >= LEAST:
                self.open.append((i, side, much))
        if i % 5 == 0 or i == self.n - 1:
            self.fits.append(self.fit(i, film, source))
        if self.eyes:
            self.head(i, film, source)

    def fit(self, i, film, source):
        """记下的镜头和成片对不对得上：抽 24×24 个点，亮度对得上的占几成。成片黑、原片亮的点不算（那是露边，另说）。"""
        cv2, np = self.cv2, self.np
        (W, H), size = self.size, (max(24, film.shape[1] // 4), max(24, film.shape[0] // 4))
        a, b = (cv2.cvtColor(cv2.resize(p, size, interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY) for p in (film, source))
        gx, gy = np.meshgrid((np.arange(24) + 0.5) / 24, (np.arange(24) + 0.5) / 24)
        got = cv2.remap(a, (gx * size[0] - 0.5).astype(np.float32), (gy * size[1] - 0.5).astype(np.float32), cv2.INTER_LINEAR).ravel().astype(float)
        want = self.want(i, b, gx.ravel() * W, gy.ravel() * H)
        lit = (got >= BLACK) | (want <= LIT)
        return float((np.abs(got - want)[lit] < 24).mean()) if lit.sum() > 60 else 1.0

    # ---- 头 ----
    def crop(self, i, a, cam=None):
        """头那一带摆正（按原片的方向）、脸缩放成一样大的一小张。a 是小图；给了 cam 是从成片里取，不给是从原片里取。"""
        cv2, np = self.cv2, self.np
        x, y, size = (self.route[k][i] for k in ('x', 'y', 'size'))
        k, m, at = a.shape[1] / self.size[0], np.eye(2), np.array([x, y])
        if cam is not None:
            sx, sy, px, py = (float(v) for v in back_to_source(np, cam, self.box, self.size, cam[2], cam[3]))
            c, s = math.cos(math.radians(cam[5])) * cam[4], math.sin(math.radians(cam[5])) * cam[4]
            m = np.array([[c * px, -s * py], [s * px, c * py]])
            at = m @ (x - sx, y - sy) + (cam[2], cam[3])
        m, half = m * k * max(size, 1.0) / FACE, VIEW / 2 - 0.5
        t = at * k - 0.5 - m @ (half, half)
        return cv2.warpAffine(a, np.column_stack([m, t]), (VIEW, VIEW), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)

    def aimed(self, i, cam):
        """照记下的镜头，这一帧对着的地方离跟到的头几个脸宽。"""
        sx, sy, _, _ = back_to_source(self.np, cam, self.box, self.size, cam[2], cam[3])
        return math.hypot(float(sx) - self.route['x'][i], float(sy) - self.route['y'][i]) / max(self.route['size'][i], 1.0)

    def there(self, crop):
        """头该在的地方有没有脸：那一小张里离正中不超过 NEAR 个脸宽、大小也差不多的那一张，没有回 None。"""
        got = [(math.hypot(f[0] + f[2] / 2 - VIEW / 2, f[1] + 0.45 * f[3] - VIEW / 2), n, f) for n, f in enumerate(self.eyes(crop, FAINT)) if 0.5 <= f[2] / FACE <= 2.0]
        return min(got)[2] if got and min(got)[0] <= NEAR * FACE else None

    def flat(self, a):
        """一小张去掉明暗、压小，拿来比成片和原片那一处是不是同一块画面。"""
        cv2, np = self.cv2, self.np
        g = cv2.resize(cv2.cvtColor(a[30:130, 30:130], cv2.COLOR_RGB2GRAY), (25, 25), interpolation=cv2.INTER_AREA).astype(np.float32)
        return (g - g.mean()) / (float(g.std()) + 1e-3)

    def portrait(self, a, f, x, y, size):
        """记下一张脸：f 是它在小张 a 里的框，x、y、size 是原片里的位置和大小。"""
        cv2, np = self.cv2, self.np
        s, cx, cy = math.sqrt(max(f[2] * f[3], 1.0)), f[0] + f[2] / 2, f[1] + f[3] / 2
        k = 1.3 * s / 32
        g = cv2.warpAffine(cv2.cvtColor(a, cv2.COLOR_RGB2GRAY), np.array([[k, 0, cx - 0.65 * s], [0, k, cy - 0.65 * s]]), (32, 32), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        g = cv2.GaussianBlur(g.astype(np.float32), (0, 0), 1)
        tint = []
        for u0, u1, v0, v1 in ((-0.5, 0.5, -0.95, -0.6), (-0.35, 0.35, -0.2, 0.35), (-0.7, 0.7, 0.85, 1.6)):   # 头发、脸、衣服
            b = a[max(0, int(cy + v0 * s)):max(1, int(cy + v1 * s)), max(0, int(cx + u0 * s)):max(1, int(cx + u1 * s))]
            tint.append(b.reshape(-1, 3).mean(axis=0) if b.size else np.full(3, np.nan))
        lab = cv2.cvtColor(np.nan_to_num(np.array([tint], np.float32) / 255), cv2.COLOR_RGB2LAB)[0]
        lab[np.isnan(np.array(tint)).any(axis=1)] = np.nan
        return Face(x, y, size, (g - g.mean()) / (float(g.std()) + 1e-3), lab)

    def around(self, i, source):
        """整张原片里看得清的脸，记进 met。"""
        k = min(1.0, WHOLE / source.shape[1])
        a = self.cv2.resize(source, (round(source.shape[1] * k), round(source.shape[0] * k)), interpolation=self.cv2.INTER_AREA) if k < 1 else source
        g, out = self.size[0] / a.shape[1], []
        for f in self.eyes(a, SEEN):
            out.append(self.portrait(a, f, (f[0] + f[2] / 2) * g, (f[1] + 0.45 * f[3]) * g, math.sqrt(max(f[2] * f[3], 1.0)) * g))
        self.met[i] = out
        if len(out) > 1:
            self.many = i + round(2 * self.fps)   # 不止一个人：往后两秒看得勤一点

    def head(self, i, film, source):
        """这一帧头怎么样：原样（这一段本来就不跟）、对着、在挪（照拍子甩过去、人不在时退回去）、
        偏了（没道理地没对着跟到的那个头）、认不出（该在的地方没有脸）、不跟（跟头时就放弃了，用的整幅画面）。"""
        cam, last = self.trail['mid'][i], self.last
        if any(a <= i < b for a, b in self.trail['plain']):
            self.kinds.append('原样')
            return
        off, meant = self.aimed(i, cam), self.route['here'][i] < 1 or self.aside[i] or any(a <= i < b for a, b in self.trail['swing'])
        kind = '不跟' if self.route['how'][i] == 'n' else '在挪' if off > 1.0 and meant else '偏了' if off > 1.5 else '认不出'
        x, y, size = (self.route[k][i] for k in ('x', 'y', 'size'))
        if kind == '认不出':
            real, shown, g = self.crop(i, source), self.crop(i, film, cam), size / FACE
            same = lambda: float((self.flat(shown) * self.flat(real)).mean()) > 0.5   # noqa: E731   成片里头那一处，和原片那一处是不是同一块画面
            near = self.there(shown) or same() and self.there(real)   # 成片里太小太糊认不出的，原片那一处有脸、两边是同一块画面，也算
            if near:
                f = near
                kind = '对着'
                self.mine[i] = self.portrait(real, f, x + (f[0] + f[2] / 2 - VIEW / 2) * g, y + (f[1] + 0.45 * f[3] - VIEW / 2) * g, math.sqrt(f[2] * f[3]) * g)
        if kind in ('认不出', '不跟', '偏了') and (last is None or i - last <= 8 or i % 3 == 0):
            self.around(i, source)
            him = min(self.met[i], key=lambda f: math.hypot(f.x - x, f.y - y), default=None)
            if kind == '认不出' and him and math.hypot(him.x - x, him.y - y) <= max(size, him.size) and same():   # 凑近看认不出、整张看认得出
                kind, self.mine[i] = '对着', him
        self.kinds.append(kind)
        if kind == '对着':
            leap = last is not None and (i - last > 2 or self.mine[i].far(self.mine[last]) > 0.5)
            self.last = i
            if i not in self.met and (leap or i % (3 if i < self.many else max(1, round(0.4 * self.fps))) == 0):
                self.around(i, source)


# ---- 看完了收成结论 ----
def runs(frames, gap=1):
    """一串帧号收成一段段 [(起, 止的下一帧)]，隔不到 gap 帧的并成一段。"""
    out = []
    for k in sorted(frames):
        if out and k - out[-1][1] < gap:
            out[-1][1] = k + 1
        else:
            out.append([k, k + 1])
    return [tuple(r) for r in out]


def alike(np, some, more):
    """两组脸像不像一个人：后一组里每一张跟前一组最像的那张比，再减去头发、脸、衣服颜色差的那一份。大约 -1 到 1。"""
    if not some or not more:
        return -1.0
    some, more = some[:: max(1, len(some) // 12)], more[:: max(1, len(more) // 8)]
    face = float(np.mean([max(float((a.shape * b.shape).mean()) for a in some) for b in more]))
    with np.errstate(all='ignore'):
        off = np.median([a.tint for a in some], axis=0) - np.median([b.tint for b in more], axis=0)
    off = np.sqrt((off * (0.3, 1, 1)) ** 2 @ (1, 1, 1))
    return face - min(0.5, float(np.nan_to_num(np.nanmean(off) if np.isfinite(off).any() else 0.0)) / 60)   # 封个顶：红灯换蓝灯，人没换，颜色全变


class Story:
    """把一帧帧看到的连起来：wrong 对着的是另一个人的几段，lost 人还在、镜头没对着的几段，gone 人出了画面、away 认不出脸就退回整幅画面、
    turned 认不出脸但照头发接着跟的几段、empty 跟头时说看到了脸、成片里那一处却好一阵没有脸的几段、lack 整个镜头里没有点名的那个人、bare 整个镜头里没认到人。
    veiled 脸上盖着码没法核对的几段、passer 中间没跟、画面里却看得到清楚的脸的几段。
    都是 [(起帧, 止帧的下一帧)]。picked 是点了名要跟的那个人：在哪一帧点的，没点名是 None。veils 用到时才问：底下的遮挡各盖着哪几帧、哪几块（veils）。"""

    def __init__(self, w, picked=None, veils=tuple):
        self.w, self.np, self.fps, self.picked = w, w.np, w.fps, picked
        self.shots, self.cuts = w.route['shots'], [s for s, _ in w.route['shots'][1:]]
        self.ok, self.others = sorted(w.mine), self.link()
        self.known = [t for t in self.others if any(k in w.mine for k in t)]   # 和他同时露过脸的，一定不是他
        self.keys, self.around, self.beside = [sorted(t) for t in self.known], {}, {}   # 每一帧旁边有哪些脸：全部的、一定不是他的
        for t in self.others:
            for k, f in t.items():
                self.around.setdefault(k, []).append(f)
        for t in self.known:
            for k, f in t.items():
                self.beside.setdefault(k, []).append(f)
        self.wrong = self.switches()
        self.lost = self.astray()
        off = {k for s, e in self.lost + self.empty for k in range(s, e)}
        left = [k for k, kind in enumerate(w.kinds) if kind == '不跟' and k not in off]
        self.turned = [r for r in runs((k for k, kind in enumerate(w.kinds) if kind == '认不出' and k not in off), 4) if r[1] - r[0] >= 0.3 * self.fps]
        empty = [r for r in self.turned if r[1] - r[0] >= 0.5 * self.fps and w.route['how'][r[0]:r[1]].count('f') > 0.5 * (r[1] - r[0])]
        self.turned = [r for r in self.turned if r not in empty]
        self.veiled, covers = [], veils() if empty else ()   # 头是在没遮的画面上认的，成片里那一处是马赛克：认不出脸是应该的，不是跟错了
        for r in empty:
            under = {k for k in range(*r) if self.under(k, covers)}
            self.veiled += runs(under, 4)
            self.empty += [p for p in runs(set(range(*r)) - under) if p[1] - p[0] >= 0.5 * self.fps]
        self.gone, self.away, self.lack, self.bare, self.passer = [], [], [], [], []
        nobody = w.route['said'].get('lack') or []
        for r in (p for one in runs(left) for p in self.by_shot(*one)):
            s, e = self.shot(r[0])
            whole = r[0] - s <= 1 and e - r[1] <= 1   # 整个镜头从头到尾没跟：跟头时在这个镜头里没找到要跟的人
            looks = [w.met[k] for k in range(*r) if k in w.met]
            if whole and any(a <= r[0] < b for a, b in nobody):
                self.lack.append(r)
            elif whole and len(looks) >= 3 and sum(map(bool, looks)) >= 0.5 * len(looks):
                self.lost.append(r)
            elif whole and len(self.shots) > 1:
                self.bare.append(r)
            elif not whole and self.shown(*r) >= 0.5:   # 可能是他又走回来了、镜头没接上，也可能是别人：分不清，算提醒
                self.passer.append(r)
            else:
                (self.gone if self.at_edge(*r) else self.away).append(r)
        self.lost.sort()

    def under(self, k, covers):
        """第 k 帧跟到的那个头，是不是盖在哪一件遮挡底下。"""
        x, y, near = self.w.route['x'][k], self.w.route['y'][k], self.w.route['size'][k] / 2
        return any(a <= k < b and (boxes is None or any(u - near <= x <= u + w + near and v - near <= y <= v + h + near for u, v, w, h in boxes)) for a, b, boxes in covers)

    def shown(self, a, b):
        """这几帧里有几成的时间，整张画面里看得到清楚的脸。隔几帧才看一眼，中间的照前一眼算；没看够三眼的不下结论，算 0。"""
        looks = [k for k in range(a, b) if k in self.w.met]
        return sum(e - s for s, e in zip(looks, [*looks[1:], b]) if self.w.met[s]) / (b - looks[0]) if len(looks) >= 3 else 0.0

    def shot(self, k):
        """第 k 帧在哪个镜头里。"""
        return self.shots[bisect.bisect_right(self.cuts, k)]

    def by_shot(self, a, b):
        """一段帧在镜头的接缝处断开。"""
        at = [a, *(c for c in self.cuts if a < c < b), b]
        return list(zip(at, at[1:]))

    def cut(self, a, b):
        return bisect.bisect_right(self.cuts, a) < bisect.bisect_right(self.cuts, b)

    def link(self):
        """他以外的脸，前后连成一个个人：[{帧: 脸}]。镜头没对着他的那几帧里，他自己也可能在里面。"""
        w, out, live = self.w, [], []   # live 是还接得上的几个：[最后露脸的那一帧, {帧: 脸}]
        for k in sorted(w.met):
            left = list(w.met[k])
            if k in w.mine and left:
                him = min(left, key=lambda f: f.far(w.mine[k]))
                left = [f for f in left if f is not him or f.far(w.mine[k]) > 0.7]
            live = [v for v in live if k - v[0] <= self.fps and not self.cut(v[0], k)]
            for far, _, _, v, f in sorted(((f.far(v[1][v[0]]), n, m, v, f) for n, v in enumerate(live) for m, f in enumerate(left)), key=lambda v: v[:3]):
                if v[0] < k and far <= min(2.0, 0.6 + 3 * (k - v[0]) / self.fps) and any(f is x for x in left):
                    v[0], v[1][k] = k, f
                    left = [x for x in left if x is not f]
            new = [[k, {k: f}] for f in left]
            live += new
            out += [v[1] for v in new]
        return out

    def near(self, k, back):
        """第 k 帧往前（back）或往后最近一次对着他的那一帧；没有回 None。"""
        n = bisect.bisect_left(self.ok, k) - 1 if back else bisect.bisect_right(self.ok, k)
        return self.ok[n] if 0 <= n < len(self.ok) else None

    def switches(self):
        """跟着跟着换了人：那几段帧。一个镜头一个镜头地看：每个镜头跟谁是各挑各的，换了镜头跟的是别人不算跟错。"""
        groups = [[]]
        for a, b in zip([None, *self.ok], self.ok):
            if a is not None and self.cut(a, b) and not self.leapt(a, b):   # 闪光灯会被当成换了镜头：两个人都还在原地的，接着比
                groups.append([])
            groups[-1].append(b)
        return [r for ok in groups if ok for r in self.within(ok)]

    def leapt(self, i, j):
        """第 i 帧到第 j 帧一下子跳开了：原来那个人还站在原地，跳过去的那个人本来就在那儿，就是换了人。"""
        a, b = self.w.mine[i], self.w.mine[j]
        far = a.far(b)
        if (j - i) / self.fps > 0.7 or far <= 1.0:
            return False
        least = lambda one, lo, hi: min((f.far(one) for k in range(math.ceil(lo), math.floor(hi) + 1) for f in self.around.get(k, ())), default=9.0)   # noqa: E731
        return max(least(a, j, j + 0.35 * self.fps), least(b, i - 0.6 * self.fps, i)) < 0.35 * far + 0.15

    def within(self, ok):
        """一个镜头里（ok 是认到他的那些帧）换了人的几段。断开、一下子跳开、和别人擦身而过的地方才比，一直连着的不比。"""
        w, np = self.w, self.np
        parts = [[ok[0]]]
        for a, b in zip(ok, ok[1:]):
            close = any(f.far(w.mine[b]) < 1.2 for f in self.beside.get(b, ()))
            if b - a > max(3, 0.25 * self.fps) or w.mine[a].far(w.mine[b]) > 0.5 + 0.1 * (b - a) or self.cut(a, b) or close:
                parts.append([])
            parts[-1].append(b)
        who, looks = [0], [[w.mine[k] for k in parts[0]]]   # 每一段跟的是第几个人；每个人的样子
        for one, two in zip(parts, parts[1:]):
            now = who[-1]
            if not self.changed(one, two, looks[now]):
                who.append(now)
                looks[now] += [w.mine[k] for k in two]
                continue
            new = [w.mine[k] for k in two]
            back = max((n for n in range(len(looks)) if n != now), key=lambda n: alike(np, looks[n], new), default=None)
            if back is not None and alike(np, looks[back], new) > alike(np, looks[now], new) + 0.05 and alike(np, looks[back], new) > 0.2:
                who.append(back)   # 又换回来了
                looks[back] += new
            else:
                who.append(len(looks))
                looks.append(new)
        long = [sum(len(p) for p, n in zip(parts, who) if n == m) for m in range(len(looks))]
        main = long.index(max(long))   # 没点名的，跟得最久的那个就是当初挑中的
        if self.picked is not None and ok[0] <= self.picked <= ok[-1]:   # 点了名的，点名那一帧跟着的才是
            main = next(n for p, n in zip(reversed(parts), reversed(who)) if p[0] <= self.picked)
        out = []
        for p, n in zip(parts, who):
            if n != main:
                if out and out[-1][1] >= p[0] - 0.5 * self.fps:
                    out[-1] = (out[-1][0], p[-1] + 1)
                else:
                    out.append((p[0], p[-1] + 1))
        return [r for r in out if r[1] - r[0] >= BRIEF]

    def changed(self, one, two, looks):
        """前一段 one 和后一段 two（都是对着头的帧）之间换了人没有。"""
        w, np, (i, j) = self.w, self.np, (one[-1], two[0])
        far, gap = w.mine[i].far(w.mine[j]), (j - i) / self.fps
        if self.leapt(i, j):
            return True
        span = 1.5 * self.fps
        old = [w.mine[k] for k in one if k > i - span] if len(one) > 5 else looks[-20:]
        new = [w.mine[k] for k in two if k < j + span]
        same = alike(np, old, new)
        rest = lambda lo, hi: [[t[k] for k in ks[n:m]] for t, ks in zip(self.known, self.keys) if ks[0] <= hi and ks[-1] >= lo for n, m in ((bisect.bisect_left(ks, lo), bisect.bisect_right(ks, hi)),) if m - n >= 2]   # noqa: E731
        cross = max([alike(np, old, g) for g in rest(j, j + span)] + [alike(np, g, new) for g in rest(i - span, i)], default=-1.0)
        if min(len(old), len(new)) < 3:   # 只看清一两眼，不下结论
            return False
        if cross > max(0.35, same + 0.25):   # 后来这个更像旁边那个人，或者旁边有一个更像原来跟的
            return True
        return (gap > 1.0 or far > 1.0) and same < -0.1   # 旁边没有别人可比的：样子、头发、衣服全对不上才算

    def astray(self):
        """人还在画面里、看得清脸，镜头没对着的那几段。"""
        w, np, hit = self.w, self.np, set()
        looks, known = [w.mine[k] for k in self.ok if not any(s <= k < e for s, e in self.wrong)], {id(t) for t in self.known}
        for t in self.others:
            if id(t) in known:
                continue
            a, b = min(t), max(t)
            i, j = self.near(a, True), self.near(b, False)
            follows = i is not None and a - i <= 0.5 * self.fps and not self.cut(i, a) and t[a].far(w.mine[i]) <= 0.6 + 4 * (a - i) / self.fps
            leads = j is not None and j - b <= 0.5 * self.fps and not self.cut(b, j) and t[b].far(w.mine[j]) <= 0.6 + 4 * (j - b) / self.fps
            if follows or leads or len(t) >= 2 and alike(np, looks, list(t.values())) > 0.45:
                ks = sorted(t)
                hit |= set(ks) | {k for p, q in zip(ks, ks[1:]) if q - p <= 4 for k in range(p, q)}
        sure = {k for k in hit if w.kinds[k] not in ('对着', '原样', '在挪')}   # 在整张画面里真看到了他
        hit = sure | {k for k, kind in enumerate(w.kinds) if kind == '偏了'}
        out = []
        for r in runs(hit, 4):   # 同一次没跟上，中间有几眼没看清的，算一回
            if out and r[0] - out[-1][1] <= self.fps and all(w.kinds[k] in ('认不出', '不跟', '偏了') for k in range(out[-1][1], r[0])):
                out[-1] = (out[-1][0], r[1])
            else:
                out.append(r)
        short = lambda k, way: next((n for n in range(4) if not (0 <= k + n * way < len(w.kinds) and w.kinds[k + n * way] == '不跟')), 0)   # noqa: E731   两头隔几帧才看一眼，漏下的一两帧也算在里面
        got = [(a - short(a - 1, -1), b + short(b, 1)) for a, b in out if b - a >= BRIEF]
        at = lambda k: any(math.hypot(f.x - w.route['x'][k], f.y - w.route['y'][k]) <= max(f.size, w.route['size'][k]) for f in w.met.get(k, ()))   # noqa: E731
        seen = lambda a, b: any(k in sure or at(k) for k in range(a, b)) or w.route['how'][a:b].count('f') >= 0.5 * (b - a)   # noqa: E731
        self.empty = [r for r in got if not seen(*r)]   # 镜头偏开了，可是哪儿都没看到他的脸：不能说人还在画面里
        return [r for r in got if seen(*r)]

    def at_edge(self, a, b):
        """这几帧前后，人是不是正从画面边上走出去、走进来：脸已经被边切掉一截，或者离边不远、还在往外走（往里来）。
        头顶贴着上沿的近景很常见，上边只看往不往外走。"""
        w, (x0, y0, x1, y1) = self.w, self.w.box
        def gap(k):
            x, y, size = (w.route[c][k] for c in ('x', 'y', 'size'))
            return [d / max(size, 1.0) for d in (y - y0, x - x0, x1 - x, y1 - y)]
        for k, way in ((a - 1, -1), (b, 1)):
            s, e = self.shot(a)
            if not (s <= k < e) or w.route['how'][k] == 'n':
                continue
            far = k
            while s <= far + way < e and abs(far + way - k) <= 0.3 * self.fps and w.route['how'][far + way] != 'n':
                far += way
            now, then = gap(k), gap(far)
            if min(now[1:]) < 0.5 or any(d < 1.2 and before - d > 0.15 for d, before in zip(now, then)):
                return True
        return False


# ---- 读这件活 ----
def small(size):
    k = min(1.0, LONG / max(size))
    return tuple(max(2, round(v * k / 2) * 2) for v in size)


def pictures(case):
    """成片和原片一帧一帧地给：成片最外面那一圈、成片小图、原片小图。"""
    _, np = faces.libs()
    w, h = small((case.w, case.h))
    line = lambda crop, turn='': f'crop={crop},{turn}scale={2 * w}:2:flags=area'   # noqa: E731
    tail = (f'[o]split=5[o1][o2][o3][o4][o5];[o1]{line(f"{case.w}:2:0:0")}[e1];[o2]{line(f"{case.w}:2:0:{case.h - 2}")}[e2];'
            f'[o3]{line(f"2:{case.h}:0:0", "transpose=0,")}[e3];[o4]{line(f"2:{case.h}:{case.w - 2}:0", "transpose=0,")}[e4];'
            f'[o5]scale={w}:{h}:flags=area[a];[s]scale={w}:{h}:flags=area[b];[a][b]hstack[ab];[e1][e2][e3][e4][ab]vstack=5[d]')
    for raw in case.frames(tail, 'rgb24', 2 * w * 3 * (h + 8)):
        a = np.frombuffer(raw, np.uint8).reshape(h + 8, 2 * w, 3)
        light = a[:8].astype(np.float32) @ np.float32([0.299, 0.587, 0.114])
        yield [light[0], light[3], light[4], light[7]], a[8:, :w], a[8:, w:]


class Eyes:
    """在一张小图里认脸：回 [[x, y, 宽, 高, 分数, 侧多少], …]。两种大小各用一个，不用来回换。"""

    def __init__(self, new):
        self.cv2, _ = faces.libs()
        self.new, self.dets = new, {}

    def __call__(self, a, least):
        size = (a.shape[1], a.shape[0])
        if size not in self.dets:
            self.dets[size] = self.new()
            self.dets[size].setInputSize(size)
        self.dets[size].setScoreThreshold(least)
        _, rows = self.dets[size].detect(self.cv2.cvtColor(a, self.cv2.COLOR_RGB2BGR))
        return [] if rows is None else [[float(v) for v in f[:4]] + [float(f[-1]), faces.turn(f)] for f in rows]


def eyes_of(case):
    """认脸的眼睛。模型跟头的时候已经下到这台电脑上了，这里不联网；没有就回 None。"""
    def nothing(url):
        raise OSError()
    new = lambda: faces.Detector(str(case.project), lambda work: faces.fetch_model(work, opener=nothing)).det   # noqa: E731
    return Eyes(new) if new() is not None else None


def record(case):
    """这件活的草稿里记着的镜头和跟头的路线；没有、读不出来、和这件活对不上回 None。只当数据读，不运行草稿里的任何东西。"""
    top = layout.inside(case.project, layout.work_rel(case.folder.name))
    try:
        extra = json.loads((top / '结果.json').read_text(encoding='utf-8'))['extra']
        trail, route = extra['trail'], json.loads((top / '路线.json').read_text(encoding='utf-8'))
        n, whole, (x0, y0, x1, y1) = case.n, [*trail['mid'], *(c for two in trail['ends'].values() for c in two)], route['picture']
        number = lambda *vs: all(type(v) in (int, float) and abs(v) < 1e7 for v in vs)   # noqa: E731   不是数、是 nan、大得离谱的都不要
        pairs = lambda rs: all(type(a) is type(b) is int and a <= b for a, b in rs)   # noqa: E731
        said, shots = dict(route['said']), route['shots']
        good = len(trail['mid']) == len(route['how']) == n and set(route['how']) <= set('fcn') \
            and all(len(route[k]) == n and number(*route[k]) for k in ('x', 'y', 'size', 'here')) \
            and all(len(c) == 8 and number(*c) and c[4] > 1e-3 for c in whole) and all(len(two) == 2 for two in trail['ends'].values()) \
            and pairs([*trail['swing'], *trail['plain'], *shots, *(said.get('lack') or [])]) and shots and shots[0][0] == 0 and shots[-1][1] == n \
            and all(a[1] == b[0] and a[0] < a[1] for a, b in zip(shots, [*shots[1:], [n, n]])) \
            and number(x0, y0, x1, y1) and 0 <= x0 < x1 <= case.w and 0 <= y0 < y1 <= case.h and type(said.get('at', 0)) is int
        if good:
            return trail, dict(route, said=said), str(extra.get('who') or '')
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError, RecursionError):
        pass
    return None


def veils(case):
    """底下带着的遮挡（打码、去水印、消除）各盖着这条成片的哪几帧、画面哪几块：[(起帧, 止帧的下一帧, 几个框，None 是整幅)]。读不出来的不算。"""
    home, out = (case.project / layout.HOME).resolve(), []

    def job_of(_, name):   # 名字是从 活.json 里读来的，只认这个项目 后期/ 里的
        path = (home / str(name) / '活.json').resolve()
        if home not in path.parents:
            raise ValueError(name)
        return json.loads(path.read_text(encoding='utf-8-sig'))
    host = SimpleNamespace(HOME=layout.HOME, job_of=job_of)
    try:
        here = tile_cover.reach(host, case.project, case.spec)
        names = list(dict.fromkeys([*here['below'], *((case.spec.get('carried') or {}).get('took') or {})]))
    except tile_cover.BROKEN:
        return []
    for name in names:
        try:
            low = job_of('', name)
            names += [x for x in low.get('redo') or [] if x not in names]   # 软件把几件合成一份的，看它合的是哪几件
            if low.get('auto') or not tile_cover.hides(low):
                continue
            got = tile_cover.reach(host, case.project, low)
            if got['sha'] == here['sha']:
                a, b = ((got[k] - here['lo']) * float(case.fps) for k in ('lo', 'hi'))
                boxes = [[float(v) for v in (x, y, w, h)] for x, y, w, h in low['intent']['boxes']] if low['intent'].get('where') == 'box' else None
                out.append((round(a), round(b), boxes) if here['exact'] and got['exact'] else (0, case.n, boxes))
        except (*tile_cover.BROKEN, ArithmeticError):
            continue
    return out


# ---- 结论怎么说：后期页一项一行，小薇的回话照念同一份 ----
MOST_NOTES = 6      # 一项底下最多列几处
# 查出来以后怎么办：写给用户看的，不带命令
AFTER_EDGE = '这是软件的毛病，让小薇重做一次；还有的话，再让小薇把那几秒改回原片画面。'
AFTER_WRONG = '跟错人的，告诉小薇要跟画面里左边、右边还是从左数第几个。'
AFTER_LOST = '没跟上的，让小薇把那几秒单独分出来，框住他的头再做。'
AFTER_EMPTY = '看不到脸的，先看一眼那几秒，真跟错了就让小薇框住他的头再做。'
AFTER_AWAY = '认不出脸的，想让镜头接着跟，就让小薇框住他的头再做那几秒。'


def mine(case):
    """是不是 post 追踪拼贴 做的：它建的活都是整张画面、任意。"""
    intent = case.spec.get('intent') or {}
    return str(case.spec.get('note') or '').split(' ')[0] == NOTE and (intent.get('where'), intent.get('what')) == ('full', '任意')


def begins(case):
    """成片的第 0 帧是原片的第几秒。自动带着码做的活，素材换成了遮好的那一份：秒还是照用户给的那份原片算，和回话第一句（easy.finish）一样。"""
    try:
        had = case.spec['carried']
        at = float(had['range']['first']) - float(had['source'].get('start') or 0)
        if math.isfinite(at):
            return at
    except tile_cover.BROKEN:   # 没有这一样，或者读不出来
        pass
    return case.time_of(0) - case.start


def moment(case, a, b):
    """这几帧是第几秒，按用户给的那份原片算。"""
    at = lambda k: begins(case) + k / float(case.fps)   # noqa: E731
    return f'第 {at(a):.2f} 秒' if b - a < 2 else f'第 {at(a):.2f} 到 {at(b):.2f} 秒'


def spot(x, y, box):
    """画面哪一块。"""
    across = ('左', '', '右')[min(2, max(0, int(3 * (x - box[0]) / (box[2] - box[0]))))]
    down = ('上', '', '下')[min(2, max(0, int(3 * (y - box[1]) / (box[3] - box[1]))))]
    return f'画面{across}{down}' + ('角' if across and down else '边' if across or down else '正中')


def line(name, state, detail, notes=()):
    """一项结论。state：ok 没问题，warn 提醒，none 没查。notes 是 [(第几帧, 话)]，要紧的写在前面：列不下的时候留的是前面的，摆出来按时间排。"""
    notes = list(notes)
    more = [dict(frame=notes[MOST_NOTES][0], text=f'还有 {len(notes) - MOST_NOTES} 处没列出来。')] if len(notes) > MOST_NOTES else []
    return dict(name=name, passed=state == 'ok', detail=detail, problems=[], state=state, notes=[dict(frame=k, text=t) for k, t in sorted(notes[:MOST_NOTES])] + more)


def edge_line(case, w):
    found = []
    for a, b in runs({k for k, _, _ in w.open}, 3):
        sides = '、'.join(name for n, name in enumerate(EDGES) if any(a <= k < b and s == n for k, s, _ in w.open))
        found.append((a, f'{moment(case, a, b)}，{sides}露出了黑边。'))
    if not found:
        return line('画面四边', 'ok', '每一帧的上下左右都查过，除了原片本来就黑的地方，没有露出黑边。')
    return line('画面四边', 'warn', f'有 {len(found)} 处露出了黑边。{AFTER_EDGE}', found)


def head_line(case, w, story):
    """头那一项：跟错了人、没跟上的提醒；人走出去了、转过身认不出的另外说。"""
    off = {k for r in story.lost for k in range(*r)}   # 人在别处看得清清楚楚的那几秒，不算认不出
    seen, moving, blind = w.kinds.count('对着'), w.kinds.count('在挪'), sum(kind == '认不出' and k not in off for k, kind in enumerate(w.kinds))
    if not seen + blind + len(off):
        return line('头的位置', 'none', '没查：这条全程都没让镜头跟着头走。')
    if seen < 0.2 * (seen + blind) and not off:
        return line('头的位置', 'none', '没查成：成片里几乎认不出脸（有遮挡、背对镜头或太小太暗），要自己看一眼。')
    bad, say = [], lambda r: moment(case, *r)   # noqa: E731
    after = ''.join(text for some, text in ((story.wrong, AFTER_WRONG), (story.lost + story.passer, AFTER_LOST), (story.empty, AFTER_EMPTY), (story.away, AFTER_AWAY)) if some)   # 每一种怎么办，各说一次
    stay = lambda k: '镜头停在整幅画面上' if w.route['how'][k] == 'n' else f'镜头停在{spot(*(float(v) for v in back_to_source(w.np, w.trail["mid"][k], w.box, w.size, *w.trail["mid"][k][2:4])[:2]), w.box)}'   # noqa: E731
    for r in story.wrong:
        f = w.mine[min(k for k in w.mine if k >= r[0])]
        bad.append((r[0], f'{say(r)}，跟的是另一个人，镜头在{spot(f.x, f.y, w.box)}。'))
    bad += [(r[0], f'{say(r)}，没跟上：人还在画面里，{stay((r[0] + r[1]) // 2)}。') for r in story.lost]
    bad += [(r[0], f'{say(r)}，画面里有人，镜头没跟，分不清是谁，自己看一眼。') for r in story.passer]
    bad += [(r[0], f'{say(r)}，可能跟到别的东西：{stay((r[0] + r[1]) // 2)}，看不到脸。') for r in story.empty]
    bad += [(r[0], f'{say(r)}，认不出脸（转身、被挡或太暗），镜头退回整幅画面。') for r in story.away]
    fine = [(r[0], f'{say(r)}，人自己走出了画面，镜头退回整幅画面。') for r in story.gone]
    fine += [(r[0], f'{say(r)}，这个镜头里没有要跟的那个人，用的是整幅画面。') for r in story.lack]
    fine += [(r[0], f'{say(r)}，这个镜头里没认到人，用的是整幅画面。') for r in story.bare]
    fine += [(r[0], f'{say(r)}，脸上打着码，只是没法用脸核对。') for r in story.veiled]
    fine += [(r[0], f'{say(r)}，转身或脸被挡，镜头照着头发跟，没法用脸核对。') for r in story.turned]
    told = f'认出脸的 {seen} 帧里，头都在该在的位置'
    if bad:
        return line('头的位置', 'warn', f'有 {len(bad)} 段头不在该在的位置。{after}', bad + fine)
    return line('头的位置', 'ok', told + ('，镜头甩过去的那几下没法查。' if moving else '。'), fine)


def unseen(case, why, route=None):
    """两项都没查：照实说为什么。route 给了的，把跟头时没认到人的几段带上。"""
    notes = [(r[0], f'当初追踪时，{moment(case, *r)}没认到人，用的是整幅画面。') for r in runs(k for k, h in enumerate(route['how']) if h == 'n')] if route else []
    return [line('画面四边', 'none', f'没查：{why}'), line('头的位置', 'none', f'没查：{why}', notes)]


def look(case):
    """看一遍成片，回 (看了几帧、几帧看得出改了，或 None, 两项结论)。None 是没看成，后期检查照老办法逐帧比。"""
    kept = record(case)
    if not kept:
        return None, unseen(case, '这条是旧版本做的，当时没记下镜头怎么走，重做一次就能查。')
    trail, route, who = kept
    try:
        w = Watch(trail, route, (case.w, case.h), float(case.fps), None if who == 'box' else eyes_of(case))
        with contextlib.closing(pictures(case)) as film:
            for one in film:
                w.add(*one)
        if not w.fits:
            return None, unseen(case, '成片一帧也没读出来。', route)
        if sorted(w.fits)[len(w.fits) // 4] < 0.6:   # 四分之一的帧都对不上：成片不是照这份记录出的
            return (w.frames, w.changed), unseen(case, '成片和当时记下的镜头对不上，做完后可能又改过。', route)
        if w.eyes:
            head = head_line(case, w, Story(w, route['said'].get('at') if who == 'face' else None, lambda: veils(case)))
        else:
            head = unseen(case, '这次跟的是框住的东西，不是人脸，要自己看一眼。' if who == 'box' else '这台电脑上没有认脸要用的文件。', route)[1]
        return (w.frames, w.changed), [edge_line(case, w), head]
    except Exception as error:   # noqa: BLE001  这一遍只提醒：它自己出什么错都不能连累整件活查不完，照实说没查
        return None, unseen(case, f'软件检查时出错了（{type(error).__name__}）。', route)
