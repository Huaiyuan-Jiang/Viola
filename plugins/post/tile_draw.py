"""追踪拼贴怎么画：把一帧当成一块镜子拼出来的无限大的墙（往哪边走都是它的镜像，接缝处像素对得上），镜头在这面墙上对着人的头走。

所以画面怎么挪、怎么转、缩多小都不会有黑边。四个模板是四种走法，都在 STYLES 里：每一种给出「这一刻镜头在哪、放多大、转多少」。
想调就改 做.py 里传进来的几个数，或者直接改这份（它是这件活自己的一份）。只用 numpy 和 OpenCV。
"""
import math

try:
    import cv2
    import numpy as np
except ImportError:   # 发布包自带的 Python 里都有；没有时建活前 tile.py 就会照实说做不了
    cv2 = np = None

SHUTTER = 0.55      # 甩镜、旋转时的拖影长短：一帧里快门开多久（0 到 1）
MOST_BLUR = 48      # 一帧最多叠多少次来做拖影
TAU = 2 * math.pi


# ---- 小工具 ----
def ease(x):
    """慢进慢出，0 到 1。"""
    x = min(1.0, max(0.0, x))
    return x * x * x * (x * (6 * x - 15) + 10)


def smooth(line, sigma):
    """一条线前后抹平（sigma 是帧数），两头按最后那个值接着算。"""
    line = np.asarray(line, float)
    if sigma <= 0 or len(line) < 3:
        return line.copy()
    r = int(math.ceil(sigma * 3))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    return np.convolve(np.pad(line, r, mode='edge'), k / k.sum(), mode='valid')


def smooth_in(line, shots, sigma):
    """分镜头抹平：不跨切镜头的地方。"""
    out = np.asarray(line, float).copy()
    for s, e in shots:
        out[s:e] = smooth(out[s:e], sigma)
    return out


def drift(t, seed, speed):
    """慢慢晃的一条线，-1 到 1，每次一样，不重复得让人看出来。"""
    a, b, c = seed * 1.7, seed * 3.1 + 1.0, seed * 0.6 + 2.0
    return (math.sin(TAU * speed * t + a) + 0.6 * math.sin(TAU * speed * 1.618 * t + b) + 0.35 * math.sin(TAU * speed * 2.73 * t + c)) / 1.95


# ---- 镜子墙 ----
class Wall:
    """一帧铺成的镜子墙。坐标以这一帧真有画面的那块的左上角为 0。"""

    def __init__(self, box):
        self.x0, self.y0, self.x1, self.y1 = box
        self.w, self.h = self.x1 - self.x0, self.y1 - self.y0
        self.levels = []

    def load(self, frame):
        self.levels = [np.ascontiguousarray(frame[self.y0:self.y1, self.x0:self.x1])]

    def level(self, zoom):
        """缩小着看时先取一张匀好的小图，细线不闪；回 (图, 它是原来的几分之一)。"""
        want = max(0.0, math.log2(1 / max(zoom, 1e-3)))
        n = int(want + 0.35)
        while len(self.levels) <= n and min(self.levels[-1].shape[:2]) > 16:
            a = self.levels[-1]
            self.levels.append(cv2.resize(a, ((a.shape[1] + 1) // 2, (a.shape[0] + 1) // 2), interpolation=cv2.INTER_AREA))
        n = min(n, len(self.levels) - 1)
        a = self.levels[n]
        return a, a.shape[1] / self.w, a.shape[0] / self.h

    def view(self, size, cam, soft=False):
        """从 cam 看过去的一张：cam 是 (对着墙上哪一点 fx, fy, 那一点落在画面哪儿 ax, ay, 放大几倍, 转几度)。"""
        fx, fy, ax, ay, zoom, turn = cam
        a, kx, ky = self.level(zoom)
        c, s = math.cos(math.radians(turn)) / zoom, math.sin(math.radians(turn)) / zoom
        # 画面上的点 → 墙上的点；墙上一格像素的中心在 .5，所以两头各差半格
        m = np.array([[c * kx, s * kx, 0.0], [-s * ky, c * ky, 0.0]])
        ox, oy = 0.5 - ax, 0.5 - ay
        m[0, 2] = (fx + c * ox + s * oy) * kx - 0.5
        m[1, 2] = (fy - s * ox + c * oy) * ky - 0.5
        way = cv2.INTER_LINEAR if soft or zoom * 1.0 < 0.95 * kx else cv2.INTER_CUBIC
        return cv2.warpAffine(a, m, size, flags=way | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT)

    def fold(self, size, cam, mirror, side):
        """万花筒：三面镜子围成的正三角（边长 side，按画面像素），中间那一格照原样，往外一格一格镜像翻过去。mirror 是镜子转了几度。"""
        fx, fy, ax, ay, zoom, turn = cam
        a, kx, ky = self.level(zoom)
        w, h = size
        step = 2   # 折线算在一半大小的格子上再放大：折出来的坐标处处连着，放大不会错位
        gx = (np.arange(0, w // step + 2) * step + 0.5 - ax).astype(np.float32)
        gy = (np.arange(0, h // step + 2) * step + 0.5 - ay).astype(np.float32)
        x, y = np.meshgrid(gx, gy)
        c, s = math.cos(math.radians(mirror)), math.sin(math.radians(mirror))
        u, v = triangle(c * x + s * y, -s * x + c * y, side)
        x, y = c * u - s * v, s * u + c * v
        c, s = math.cos(math.radians(turn)) / zoom, math.sin(math.radians(turn)) / zoom
        mx, my = (fx + c * x + s * y) * kx - 0.5, (fy - s * x + c * y) * ky - 0.5
        grid = np.float32([[1 / step, 0, 0], [0, 1 / step, 0]])   # 第 n 个像素在格子上的 n / step
        mx, my = (cv2.warpAffine(q.astype(np.float32), grid, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP) for q in (mx, my))
        return cv2.remap(a, mx, my, cv2.INTER_LINEAR if zoom < 0.95 * kx else cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)


def triangle(x, y, side):
    """平面上任意一点折进以原点为中心、尖朝上的正三角（边长 side）里：对着三条边一次次翻，翻到里面为止。中间那一格的点不动。"""
    r = side / (2 * math.sqrt(3))   # 中心到边
    n = [(0.0, 1.0), (math.sqrt(3) / 2, -0.5), (-math.sqrt(3) / 2, -0.5)]
    x, y = x.copy(), y.copy()
    for _ in range(24):
        moved = False
        for nx, ny in n:
            over = nx * x + ny * y - r
            out = over > 0
            if out.any():
                moved = True
                over = np.where(out, 2 * over, 0).astype(np.float32)
                x -= nx * over
                y -= ny * over
        if not moved:
            break
    return x, y


# ---- 镜头怎么走 ----
HALF = 0.25   # 两段换模板时，前后各多少秒接过去


class Plan:
    """把跟到的路线排成镜头。route 是 路线.json；size 是出片的宽高。
    parts 是一段段用哪个模板：[{'at': 从第几秒起, 'style': 模板, 'power': 力度, 'pace': 快慢}]，力度、快慢 1 是平常，2 是加倍；只写一个模板名就是整条用它。"""

    def __init__(self, route, size, fps, parts, zoom=1.0, upright=0.5):
        self.W, self.H = size
        self.fps, self.n = fps, len(route['x'])
        self.whole = self.n / fps
        x0, y0, x1, y1 = route['picture']
        self.x0, self.y0 = x0, y0
        self.wall = Wall((x0, y0, x1, y1))
        self.shots, self.user_zoom = route['shots'], zoom
        self.face = smooth_in(route['size'], self.shots, 0.4 * fps)
        self.tilt = np.clip(smooth_in(route['tilt'], self.shots, 0.16 * fps), -28, 28) * upright
        self.here = self.present(np.array(route['here']))
        self.beats = [(float(t), float(w)) for t, w in route.get('beats') or [] if self.here[min(self.n - 1, max(0, int(t * fps)))] > 0.5]   # 人不在的那几秒不甩、不顿
        self.lines, self.parts = {}, []
        parts = [dict(style=parts)] if isinstance(parts, str) else parts
        for k, one in enumerate(parts):
            how = STYLES[one['style']]
            if how['lock'] not in self.lines:
                self.lines[how['lock']] = [smooth_in(np.array(route[c]) - o, self.shots, how['lock']) for c, o in (('x', x0), ('y', y0))]
            self.parts.append(dict(style=one['style'], how=how, power=float(one.get('power', 1)), pace=max(0.1, float(one.get('pace', 1))),
                                   start=float(one.get('at', 0)) if k else 0.0, end=float(parts[k + 1]['at']) if k + 1 < len(parts) else self.whole,
                                   first=k == 0, last=k + 1 == len(parts)))
        for part in self.parts:
            part['knocks'] = [t for t, _ in self.pick(0.45 / part['pace'], part['start'] - 0.05, part['end'])]
            part['hops'] = self.plan_hops(part) if part['how']['move'] is whip else []

    def pick(self, apart, lo, hi):
        """lo 到 hi 秒之间的重音，从最重的挑起，相邻至少隔 apart 秒。"""
        got = []
        for t, w in sorted(self.beats, key=lambda b: -b[1]):
            if lo <= t < hi and all(abs(t - g[0]) >= apart for g in got):
                got.append((t, w))
        return sorted(got)

    def present(self, here):
        """在不在画面里：不在的那几段慢慢让开、慢慢接回来（各约半秒），不一下子跳过去。"""
        out = here.astype(float)
        for s, e in self.shots:
            part = here[s:e]
            if part.all() or not part.any():
                continue
            r = max(1, round(0.5 * self.fps))
            gone = np.flatnonzero(part < 0.5)
            # 对每一帧只比较前后最近的两个离画位置。
            frames = np.arange(e - s)
            at = np.searchsorted(gone, frames)
            left = gone[np.maximum(0, at - 1)]
            right = gone[np.minimum(len(gone) - 1, at)]
            far = np.minimum(np.abs(frames - left), np.abs(frames - right))
            out[s:e] = [ease(min(1.0, d / r)) for d in far]
        return out

    def base(self, i, how):
        """这一帧人该多大：脸占画面高的一成多一点最好看；原片里人太小就放大些，贴得太近就退一点。"""
        now = self.face[i] / self.H
        k = how['zoom']
        k = min(max(k, how.get('least', 0.085) / max(now, 1e-3)), max(k, how.get('most', 1.25)))
        k = max(min(k, 0.27 / max(now, 1e-3)), 0.55)
        return k * self.user_zoom

    def camera(self, i, t):
        """第 i 帧、时刻 t（秒，可以落在两帧之间）的镜头。两段交界的地方，前一段的镜头滑到后一段的镜头上。"""
        now = self.parts[0]
        for part in self.parts[1:]:
            middle = part['start'] + part['how'].get('lead', 0.0)
            if t >= middle + HALF:
                now = part
            elif t > middle - HALF:
                return slide(self.pose(now, i, t), self.pose(part, i, t), ease((t - middle) / (2 * HALF) + 0.5))
            else:
                break
        return self.pose(now, i, t)

    def pose(self, part, i, t):
        """这一段的模板在这一刻的镜头。fold 是万花筒的镜子收得多紧（0 是没有镜子），rest 是人不在时退回去的那一整幅在墙上哪儿。"""
        how = part['how']
        x, y = self.lines[how['lock']]
        p = dict(fx=x[i], fy=y[i], ax=self.W * 0.5, ay=self.H * how['ay'], zoom=self.base(i, how), turn=self.tilt[i], mirror=0.0, fold=0.0,
                 rest=(self.wall.w / 2, self.wall.h / 2, 0.0))
        how['move'](self, p, i, t, part)
        q = self.here[i]
        if q < 1 and how['move'] is not plain:   # 人不在：退回原来的整幅画面
            x, y, turn = p['rest']
            p.update(fx=mix(x, p['fx'], q), fy=mix(y, p['fy'], q), ax=mix(self.W / 2, p['ax'], q), ay=mix(self.H / 2, p['ay'], q),
                     zoom=mix(max(self.W / self.wall.w, self.H / self.wall.h), p['zoom'], q), turn=mix(turn, p['turn'], q), fold=p['fold'] * q)
        return p

    def looks(self, i):
        """画第 i 帧要看几眼（一眼是一张没有拖影的画面）。"""
        t, half = i / self.fps, SHUTTER / 2 / self.fps
        far = self.travel(self.camera(i, t - half), self.camera(i, t + half))
        return 1 if far < 3 else int(min(MOST_BLUR, max(3, math.ceil(far / 5))))

    def draw(self, i, frame):
        """画第 i 帧。镜头走得快的时候一帧里多看几眼叠起来，就有拖影；人不动、镜头不动时只看一眼，一点不糊。"""
        self.wall.load(frame)
        t, half, size, n = i / self.fps, SHUTTER / 2 / self.fps, (self.W, self.H), self.looks(i)
        if n == 1:
            return self.look(size, self.camera(i, t), False)
        total = np.zeros((self.H, self.W, 3), np.float32)
        for k in range(n):
            cv2.accumulate(self.look(size, self.camera(i, t - half + 2 * half * (k + 0.5) / n), True), total)
        return cv2.convertScaleAbs(total, alpha=1 / n)

    def trail(self):
        """出片真用的镜头，一帧一份记下来，做完以后拿成片来对（tile_check.py）。mid 是每帧正中那一刻的；镜头走得快的帧另记快门一开、一关那两刻的。plain 是「原样」、本来就不跟头的那几段帧；
        swing 是照拍子甩过去（连落下来弹的那几下）、换模板滑过去的那几下，镜头本来就不对着头。"""
        keys, half = ('fx', 'fy', 'ax', 'ay', 'zoom', 'turn', 'mirror', 'fold'), SHUTTER / 2 / self.fps
        span = lambda a, b: [math.floor(a * self.fps), math.ceil(b * self.fps) + 1]   # noqa: E731
        swing = [span(b - long / 2, b + long / 2 + 0.35) for p in self.parts for long in (HOP / math.sqrt(p['pace']),) for b, _, _ in p['hops']]
        swing += [span(m - HALF, m + HALF) for p in self.parts[1:] for m in (p['start'] + p['how'].get('lead', 0.0),)]
        row = lambda p: [round(float(p[k]), 6 if k == 'fold' else 5 if k == 'zoom' else 3) for k in keys]   # noqa: E731
        return dict(keys=keys, mid=[row(self.camera(i, i / self.fps)) for i in range(self.n)],
                    ends={i: [row(self.camera(i, i / self.fps + d)) for d in (-half, half)] for i in range(self.n) if self.looks(i) > 1},
                    swing=swing, plain=[[round(p['start'] * self.fps), round(p['end'] * self.fps)] for p in self.parts if p['how']['move'] is plain])

    def look(self, size, p, soft):
        cam = (p['fx'], p['fy'], p['ax'], p['ay'], p['zoom'], p['turn'])
        corner = math.hypot(max(p['ax'], self.W - p['ax']), max(p['ay'], self.H - p['ay']))
        if p['fold'] * corner > 1:   # 镜子已经收进画面里了
            return self.wall.fold(size, cam, p['mirror'], 2 * math.sqrt(3) / p['fold'])
        return self.wall.view(size, cam, soft)

    def travel(self, a, b):
        """两个镜头之间，画面四角和中间最多挪了多少像素。"""
        def spot(p, q, x, y):   # 在 p 里落在 (x, y) 的那一点，到了 q 里落在哪
            c, s = math.cos(math.radians(p['turn'])) / p['zoom'], math.sin(math.radians(p['turn'])) / p['zoom']
            dx, dy = x - p['ax'], y - p['ay']
            u, v = p['fx'] + c * dx + s * dy - q['fx'], p['fy'] - s * dx + c * dy - q['fy']
            c, s = math.cos(math.radians(q['turn'])) * q['zoom'], math.sin(math.radians(q['turn'])) * q['zoom']
            return c * u - s * v + q['ax'], s * u + c * v + q['ay']
        far = 0.0
        for x, y in ((0, 0), (self.W, 0), (0, self.H), (self.W, self.H), (self.W / 2, self.H / 2)):
            u, v = spot(a, b, x, y)
            far = max(far, math.hypot(u - x, v - y))
        return far

    # ---- 卡点翻镜：每一拍跳到镜子里的另一个自己身上 ----
    def plan_hops(self, part):
        """这一段里哪几下甩、往哪边甩：[(时刻, 从哪一格, 到哪一格)]。格子 (横, 竖)：单数格是镜像。"""
        out, at, k = [], (0, 0), 0
        ways = [(1, 0), (0, 1), (-1, 0), (0, -1)]
        lo = 0.35 if part['first'] else part['start'] - 0.05
        hi = part['end'] - (0.35 if part['last'] else HALF + 0.3)   # 最后一下要落稳，再换到下一段
        for b, _ in self.pick(1 / part['pace'], lo, hi):
            to = (at[0] + ways[k % 4][0], at[1] + ways[k % 4][1])
            out.append((b, at, to))
            at, k = to, k + 1
        return out

    def cell(self, at, x, y):
        """墙上原画面里的一点，到了那一格镜像里在哪儿。"""
        w, h = self.wall.w, self.wall.h
        return at[0] * w + (x if at[0] % 2 == 0 else w - x), at[1] * h + (y if at[1] % 2 == 0 else h - y)


def mix(a, b, k):
    return a + (b - a) * k


def slide(a, b, k):
    """从镜头 a 滑到镜头 b，走了 k（0 到 1）。"""
    out = {key: mix(a[key], b[key], k) for key in ('fx', 'fy', 'ax', 'ay', 'turn', 'fold')}
    out['zoom'] = math.exp(mix(math.log(a['zoom']), math.log(b['zoom']), k))
    out['mirror'] = b['mirror'] if not a['fold'] else a['mirror'] if not b['fold'] else mix(a['mirror'], b['mirror'], k)   # 只有一头有镜子：照那一头的角度收进来、放出去
    return out


# ---- 四个模板 ----
def knock(part, t):
    """力度加过头以后，每个重拍上画面往前顶一下：回放大多少。力度平常时没有这一下。"""
    if part['power'] <= 1:
        return 0.0
    late = min((t - b for b in part['knocks'] if b <= t), default=9.0)
    return 0.12 * (part['power'] - 1) * math.exp(-late * 6) * min(1.0, late * 25)


def hold(plan, p, i, t, part):
    """锁头跟拍：头钉在画面上，带一点手持的推拉、晃动。"""
    k, u = part['power'], t * part['pace']
    p['zoom'] *= 1 + k * 0.030 * drift(u, 1, 0.23) + knock(part, t)
    p['turn'] += k * 1.3 * drift(u, 2, 0.19)
    p['ax'] += k * 0.006 * plan.W * drift(u, 3, 0.31)
    p['ay'] += k * 0.005 * plan.H * drift(u, 4, 0.27)


HOP = 0.40   # 甩一下多少秒


def way(at):
    """那一格里歪头往哪边算正：镜像那一格里人是左右反过来的，歪头的方向也反过来。"""
    return -1.0 if (at[0] + at[1]) % 2 else 1.0


def whip(plan, p, i, t, part):
    """卡点翻镜：平时锁住头，到了拍子上甩到旁边镜子里的自己身上，正好在拍子那一刻翻过去，落下来轻轻弹一下、推近一点。"""
    k, long = part['power'], HOP / math.sqrt(part['pace'])
    at, prior = (0, 0), None
    for b, a, z in part['hops']:
        if t < b - long / 2:
            break
        at, prior = z, (b - long / 2, a, z)
    x, y = plan.cell(at, p['fx'], p['fy'])
    rx, ry = plan.cell(at, *p['rest'][:2])
    turn, lean = 180.0 * (at[1] % 2), way(at)
    if prior:
        start, a, z = prior
        q = (t - start) / long
        xa, ya = plan.cell(a, p['fx'], p['fy'])
        if q < 1:
            go = ease(q)
            ra, rb = plan.cell(a, *p['rest'][:2])
            x, y, rx, ry, turn, lean = mix(xa, x, go), mix(ya, y, go), mix(ra, rx, go), mix(rb, ry, go), mix(180.0 * (a[1] % 2), turn, go), mix(way(a), lean, go)
            p['zoom'] *= 1 - 0.16 * min(1.5, k) * math.sin(math.pi * q) ** 2
        else:   # 落下以后弹一下
            late = t - start - long
            ring = math.exp(-late * 7.5) * math.sin(TAU * 3.0 * late) * k
            x += (x - xa) * 0.030 * ring
            y += (y - ya) * 0.030 * ring
            p['zoom'] *= 1 + 0.10 * math.exp(-late * 3.2) * min(1.0, late * 18) * k
    p['fx'], p['fy'], p['turn'], p['rest'] = x, y, turn + lean * p['turn'], (rx, ry, turn)
    p['ax'] += 0.004 * plan.W * drift(t * part['pace'], 3, 0.4) * k


def kaleido(plan, p, i, t, part):
    """万花筒：人在正中间那一格，四周是三面镜子一层层翻出来的，镜子慢慢转、慢慢呼吸。力度大，格子就碎一点。"""
    k, u = part['power'], t * part['pace']
    r = min(plan.W, plan.H) * 0.26 * (1 - 0.18 * (k - 1)) * (1 + 0.05 * k * math.sin(TAU * u / 5.2))
    p['fold'] = 1 / r
    p['mirror'] = 180 + 14 * u
    p['fy'] += 0.45 * plan.face[i]
    p['zoom'] *= 1 + 0.03 * k * drift(u, 1, 0.2) + knock(part, t)


def dive(plan, p, i, t, part):
    """分身旋进：先退到整面都是自己的墙，转着冲到人跟前，稳稳停住；整条片子结束时再转着退回去。这一段长就隔几秒来一次。"""
    k, v, whole = part['power'], part['pace'], part['end'] - part['start']
    rounds = max(1, round(whole * v / 6.5))
    one, q = whole / rounds, t - part['start']
    turn_no = min(rounds - 1, max(0, math.floor(q / one)))
    q -= turn_no * one
    into, out = min(2.1 / v, one * 0.36), min(1.5 / v, one * 0.24)
    end = turn_no == rounds - 1
    if q < into:
        far, spin = 1 - ease(max(0.0, q / into - 0.10) / 0.90), -1.0
    elif q > one - out and not (end and not part['last']):
        far, spin = ease((q - (one - out)) / out), 1.0 if end else -1.0   # 后面还要再冲一次的，照来的方向退回去，接得上
    else:
        far, spin = 0.0, 1.0
    near = 1.10 * (1 + 0.06 * min(1.0, max(0.0, (q - into) / max(0.5, one - into - out))))
    p['zoom'] *= math.exp(mix(math.log(near), math.log(0.30 / (1 + 0.35 * max(0.0, k - 1))), far)) * (1 + knock(part, t) * (1 - far))
    p['turn'] += spin * 180 * k * far + k * drift(t * v, 2, 0.2)
    p['ay'] = mix(p['ay'], plan.H * 0.5, far)


def plain(plan, p, i, t, part):
    """原样：这一段不加效果，就是原来的画面。"""
    p.update(fx=plan.W / 2 - plan.x0, fy=plan.H / 2 - plan.y0, ax=plan.W / 2, ay=plan.H / 2, zoom=1.0, turn=0.0)


STYLES = {
    '锁头跟拍': dict(move=hold, lock=0.8, zoom=0.84, ay=0.40),
    '卡点翻镜': dict(move=whip, lock=0.8, zoom=0.92, ay=0.42, lead=-0.2),
    '万花筒': dict(move=kaleido, lock=1.2, zoom=0.74, ay=0.50),
    '分身旋进': dict(move=dive, lock=1.2, zoom=0.95, ay=0.42, least=0.14, most=1.8),
    '原样': dict(move=plain, lock=0.8, zoom=1.0, ay=0.50),
}


# ---- 拍子 ----
STEP, SIZE = 100, 1024   # 声音一秒看多少次；一次看多少个采样


def rises(sound, rate):
    """声音每一小格比前一格多冒出来多少（低音多算一些）：一下鼓、一个字头就是一个尖。声音太短、太静回空的。sound 是单声道 float。"""
    hop = max(1, round(rate / STEP))
    if len(sound) < SIZE * 4 or float(np.abs(sound).max()) < 1e-3:
        return np.zeros(0, np.float32)
    count, last = (len(sound) - SIZE) // hop, None
    win, out = np.hanning(SIZE).astype(np.float32), np.zeros((len(sound) - SIZE) // hop, np.float32)
    for k in range(count):
        spec = np.log1p(60 * np.abs(np.fft.rfft(sound[k * hop:k * hop + SIZE] * win))[: SIZE // 3])
        if last is not None:
            rise = np.maximum(spec - last, 0)
            out[k] = 1.6 * rise[:12].mean() + rise.mean()
        last = spec
    return out


def beats_of(flux, rate, seconds, apart=0.4):
    """一下一下的重音：回 [(时刻, 多重)]，最重的是 1，相邻至少隔 apart 秒。听不出明显的起伏回空的。flux 是 rises 算好的。"""
    if not len(flux) or float(flux.max()) < 1e-6:
        return []
    calm = smooth(flux, 25)
    peak = np.maximum(flux - 1.25 * calm, 0)
    if float(peak.max()) < 0.6 * float(calm.mean() + 1e-9):
        return []
    order, got = np.argsort(-peak), []
    for k in order:   # 从最重的挑起，挨得太近的不要
        if peak[k] < 0.18 * peak[order[0]]:
            break
        t = (k * max(1, round(rate / STEP)) + SIZE / 2) / rate + 0.006   # 鼓点刚进到这一小格的边上，尖就冒出来了：敲下去的那一刻比它晚 6 毫秒
        if t < seconds and all(abs(t - g[0]) >= apart for g in got):
            got.append((round(float(t), 3), round(float(peak[k] / peak[order[0]]), 3)))
    return sorted(got)


LEAST = 4 * STEP   # 听出有没有节奏，至少要这么多小格（约 4 秒）


def pulse(flux):
    """拍子有多齐，和一拍多少秒：(0 到 1, 秒)。音乐的鼓点隔一样久来一下，说话不会；一直不变的音没有起伏，也不算。"""
    if len(flux) < LEAST or float(np.percentile(flux, 99.5)) < 0.6:
        return 0.0, 0.0
    a = np.minimum(flux, np.percentile(flux, 99.5))
    a = smooth(a, 1.5) - smooth(a, 40)
    f = np.fft.rfft(a, 2 * len(a))
    same = np.fft.irfft(f * np.conj(f))[:len(a)]
    same /= np.maximum(len(a) - np.arange(len(a)), 1)   # 隔得远的那几格能比的少，摊平
    lo, hi = round(0.3 * STEP), min(round(1.05 * STEP), len(a) // 2 - 1)
    if same[0] <= 0 or hi <= lo:
        return 0.0, 0.0
    k = lo + int(np.argmax(same[lo:hi]))
    return float(max(0.0, min(same[k], same[min(2 * k, len(a) - 1)]) / same[0])), k / STEP   # 隔一拍、隔两拍都对得上才算齐


def beats_by_move(route, fps, apart=1.25):
    """没有声音、听不出拍子时，挑人动得最猛的那几下：[(时刻, 多重)]。"""
    speed = speed_of(route, fps)
    n, got = len(speed), []
    for k in np.argsort(-speed):
        if all(abs(k / fps - g[0]) >= apart for g in got) and 0.5 <= k / fps <= n / fps - 0.5:
            got.append((round(float(k / fps), 3), round(float(speed[k] / max(speed.max(), 1e-6)), 3)))
        if len(got) >= n / fps / apart:
            break
    return sorted(got)


def speed_of(route, fps):
    """头每秒挪几个自己那么大。"""
    x, y, s = (np.array(route[k]) for k in ('x', 'y', 'size'))
    if len(x) < 2:
        return np.zeros(len(x))
    fast = np.hypot(np.gradient(x), np.gradient(y)) / np.maximum(s, 1) * fps
    for a, _ in route['shots'][1:]:   # 换镜头那一下是画面跳了，不是人在动
        fast[max(0, a - 1):a + 1] = 0
    return smooth(fast, 0.08 * fps)
