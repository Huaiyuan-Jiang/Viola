"""追踪拼贴用的跟头：一段视频里挑出一个人，算出他的头每一帧在哪、多大、歪多少。

两样一起用：每帧认脸（faces.Detector，YuNet）说得准大概在哪，但前后帧会跳一两个像素；头上的花纹从这一帧走到下一帧挪了多少（LK 光流）
前后很稳，但走久了会漂。整个镜头合在一起解一次：位置贴着认到的脸，前后帧的差贴着光流，两头都缺的几帧按匀着走接上。
所以不抖、不漂；转过身、被挡住的那一小会儿有前后两头拉着，不会甩出去。坐标都是原片像素。
"""
import math

from . import faces

SMALL = 640         # 光流用的灰度小图长边
SEE = 1280          # 认脸前先缩到这么宽以内：再大认得一样准，只是更慢
TURN = 0.35         # 脸往一边转时脸框会往那边挪，头其实没动那么多：按鼻尖偏多少往回拉
FACE_ERR = 0.035    # 认脸一帧的误差（脸宽的几成）
FLOW_ERR = 0.30     # 光流一帧的误差（小图像素）
CALM = 0.10         # 没有别的依据时，头的速度一帧里最多变这么多（脸宽的几成）
FAR = 8.0           # 认不出脸以后，靠头上的花纹最多接着跟多少秒
GONE = 0.6          # 脸和花纹都断了这么久，就当人不在画面里
KEEP = 240          # 认不出脸时最多留多少帧的小图往回跟：内存只和这个数有关，不跟着片长涨
BACK = 3000         # 框着跟的，从 --at 那一帧最多往前跟多少帧
LEAST_POINTS = 6
SURE, SCORE = 0.6, 0.4   # 认脸的分数：高过 SURE 才拿来认人；SCORE 到 SURE 之间的（侧脸、甩头糊掉的）只在他该在的地方补空


class Nobody(Exception):
    """整段没认到人。"""


class Lost(Exception):
    """说了要跟谁，但哪个镜头里都没有那一个。带着 (同时最多几个人, 那是哪一帧)。"""


def head_of(f):
    """认到的一张脸换成头的中心和大小：(x, y, 大小)。"""
    x, y, w, h = f[:4]
    return x + w / 2 - TURN * faces._turn(f) * w, y + h * 0.45, math.sqrt(max(w * h, 1.0))


def tilt_of(points):
    """两只眼睛的连线歪多少度（顺时针为正）。"""
    (ax, ay), (bx, by) = points
    if abs(bx - ax) < 1e-6 and abs(by - ay) < 1e-6:
        return 0.0
    a = math.degrees(math.atan2(by - ay, bx - ax))
    return a if -90 < a <= 90 else a - 180 if a > 90 else a + 180


class Watcher:
    """逐帧认脸，顺手记下眼睛的位置（算歪头）和整幅缩小图（分镜头）。"""

    def __init__(self, work, detector=None):
        self.det = detector or faces.Detector(work)
        self.cv2, self.np = faces.libs()
        self.found, self.faint, self.tilts, self.wholes, self.looks, self.patch = [], [], {}, [], {}, {}
        self.edge = None
        self.lift = self.cv2.createCLAHE(4.0, (8, 8))

    def add(self, rgb):
        cv2, np = self.cv2, self.np
        h, w = rgb.shape[:2]
        k = min(1.0, SEE / w)
        small = cv2.resize(rgb, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA) if k < 1 else rgb
        every = self._see(small, k)
        got = [f for f in every if f[4] >= SURE]
        if not got:   # 灯灭了、逆光：把暗处提亮再认一次
            lab = cv2.cvtColor(np.ascontiguousarray(small), cv2.COLOR_RGB2LAB)
            lab[..., 0] = self.lift.apply(lab[..., 0])
            again = self._see(cv2.cvtColor(lab, cv2.COLOR_LAB2RGB), k)
            every += [f for f in again if f not in every]   # 提亮以后容易认错东西：只拿来补空，不拿来认人
        self.found.append(got)
        self.faint.append([f for f in every if f not in got])
        whole, each = faces.look(rgb, got)
        self.wholes.append(whole)
        self.looks.update(each)
        for f in got:
            self.patch[id(f)] = self._patch(rgb, f)
        self._dark(rgb)

    def _see(self, small, k):
        cv2, np = self.cv2, self.np
        det = getattr(self.det, 'det', None)
        if det is None:   # 没有 YuNet 时用正脸模型：没有眼睛的位置，歪头当 0
            return [[v / k for v in f[:4]] + list(f[4:]) for f in self.det.faces(small)]
        kk = min(1.0, faces.SIDE / small.shape[1])
        img = cv2.resize(small, (round(small.shape[1] * kk), round(small.shape[0] * kk)), interpolation=cv2.INTER_AREA) if kk < 1 else small
        det.setInputSize((img.shape[1], img.shape[0]))
        det.setScoreThreshold(SCORE)
        _, rows = det.detect(cv2.cvtColor(np.ascontiguousarray(img), cv2.COLOR_RGB2BGR))
        out = []
        for f in ([] if rows is None else rows):
            face = [float(v) / (k * kk) for v in f[:4]] + [float(f[-1]), faces.turn(f)]
            out.append(face)
            self.tilts[id(face)] = tilt_of(((float(f[4]), float(f[5])), (float(f[6]), float(f[7]))))
        return out

    def _patch(self, rgb, f):
        """脸那一块缩成一小张灰图，去掉明暗：拿来看这张脸前后有没有变过样子。"""
        cv2, np = self.cv2, self.np
        x, y, w, h = f[:4]
        a = rgb[max(0, round(y)):max(1, round(y + h)), max(0, round(x)):max(1, round(x + w))]
        if min(a.shape[:2]) < 4:
            return None
        g = cv2.cvtColor(cv2.resize(np.ascontiguousarray(a), (16, 16), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY).astype(np.float32)
        g = cv2.GaussianBlur(g, (0, 0), 0.8)
        g -= g.mean()
        return g / (float(np.sqrt((g * g).sum())) + 1e-6)

    def alive(self, one, fps):
        """这张脸像真人的程度，0.05 到 1：隔半秒再看，样子、朝向一直没变的多半是墙上的画、海报、屏幕里的照片，戏份要打折。"""
        gap, same = max(1, round(0.5 * fps)), []
        for i, f in one.items():
            a, b = self.patch.get(id(f)), self.patch.get(id(one.get(i + gap)))
            if a is not None and b is not None:
                same.append(float((a * b).sum()))
        return 1.0 if len(same) < 4 else min(1.0, max(0.05, (0.985 - float(self.np.median(same))) / 0.06))

    def _dark(self, rgb):
        """四边从最外面往里一直是黑的有几行几列（上下黑边、左右黑边）：整段取最少的，一帧亮过就不算黑边。"""
        np = self.np
        h, w = rgb.shape[:2]
        rows, cols = rgb[:, ::max(1, w // 160)].max(axis=(1, 2)), rgb[::max(1, h // 160)].max(axis=(0, 2))

        def run(line):
            lit = np.flatnonzero(line > 26)
            return int(lit[0]) if len(lit) else len(line)
        now = [run(rows), run(rows[::-1]), run(cols), run(cols[::-1])]
        self.edge = now if self.edge is None else [min(a, b) for a, b in zip(self.edge, now)]

    def picture(self, w, h):
        """真有画面的那一块 (左, 上, 右, 下)：去掉整段都黑的边，再往里收两个像素（压缩过的视频最外一圈常常发暗、发虚，镜像接上去就是一道缝）。"""
        top, bottom, left, right = self.edge or [0, 0, 0, 0]
        most = 0.8   # 竖屏放进横屏、横屏放进竖屏，黑边占六成八。再多就是整段都暗，分不出是不是黑边
        if top + bottom > h * most or left + right > w * most:
            top = bottom = left = right = 0
        bar = lambda n, size: n if 4 <= n else 0   # noqa: E731  只黑两三行的，下面往里收的那两个像素就盖过去了
        pad = lambda n: n + 2 if n else 2   # noqa: E731
        return (pad(bar(left, w)), pad(bar(top, h)), w - pad(bar(right, w)), h - pad(bar(bottom, h)))


def shots_of(np, wholes, fps):
    """按镜头分段。faces.shots_of 看的是整幅亮度差了多少，舞台灯一灭一亮也算进去了；这里再比一次样子：明暗变了、东西还在原处的不算换镜头。"""
    def alike(a, b):
        a, b = (cv - cv.mean() for cv in (a, b))
        return float((a * b).sum() / (math.sqrt(float((a * a).sum() * (b * b).sum())) + 1e-6))
    out = []
    for s, e in faces.shots_of(wholes, fps):
        near = range(max(0, s - 3), s)
        if out and max(alike(wholes[i], wholes[s]) for i in near) > 0.55:
            out[-1] = (out[-1][0], e)
        else:
            out.append((s, e))
    return out


def weight(one, width):
    """一个人的戏份：脸大、出现得久、靠中间的多。"""
    return sum(f[2] * f[3] * (1.25 - 0.5 * abs(faces._center(f)[0] / width - 0.5)) * min(1.0, f[4]) for f in one.values())


def joins(a, f, b, g, fps):
    """前一段最后一次认到的脸 f（第 a 帧）和后一段头一次认到的 g（第 b 帧）能不能是同一个人：隔得越久许他走得越远，大小别差太多。"""
    gap = (b - a) / fps
    return faces.apart(f, g) <= 1.0 + min(5.0, 6.0 * gap) and 0.45 <= f[2] / max(g[2], 1.0) <= 2.2


def chains(segs, fps, width):
    """断开的几段认脸接成一个个人：戏份多的先挑，两头各找时间上不重叠、接得上的那一段。回 [{帧: 脸}]，戏份从多到少。"""
    left, out = sorted((dict(s) for s in segs if s), key=lambda s: -weight(s, width)), []
    while left:
        one = left.pop(0)
        while True:
            lo, hi, best = min(one), max(one), None
            for t in left:
                a, b = min(t), max(t)
                both = [i for i in t if i in one]
                if both and len(both) <= max(2, 0.3 * min(len(t), len(one))) and all(faces.apart(one[i], t[i]) <= 1.2 for i in both):
                    best = ((-1, 0), t)   # 叠着的几帧上两个框几乎重合：同一张脸认出了两回
                    break
                if a > hi and joins(hi, one[hi], a, t[a], fps):
                    near = (a - hi, faces.apart(one[hi], t[a]))
                elif b < lo and joins(b, t[b], lo, one[lo], fps):
                    near = (lo - b, faces.apart(one[lo], t[b]))
                else:
                    continue
                if best is None or near < best[0]:
                    best = (near, t)
            if best is None:
                break
            one.update({i: f for i, f in best[1].items() if i not in one})
            left = [t for t in left if t is not best[1]]
        out.append(one)
    return sorted(out, key=lambda s: -weight(s, width))


def fill_faint(one, faint, s, e, fps):
    """空着的帧里补上分数低一点的脸：要落在前后两次认到的脸连线附近，大小也差不多。"""
    ks, out = sorted(one), dict(one)
    for i in range(s, e):
        if i in one or not faint[i]:
            continue
        a, b = max((k for k in ks if k < i), default=None), min((k for k in ks if k > i), default=None)
        near = min((k for k in (a, b) if k is not None), key=lambda k: abs(k - i))
        if abs(near - i) > (0.5 if a is None or b is None else 1.5) * fps:   # 开头、结尾只有一头拉着，近的才补
            continue
        q = 0.0 if a is None else 1.0 if b is None else (i - a) / (b - a)
        f, g = one[a if a is not None else b], one[b if b is not None else a]
        there = [u + (v - u) * q for u, v in zip(f[:4], g[:4])]
        reach = 0.6 + (1.2 if a is None or b is None else 3.0) * min(abs(near - i) / fps, 1.0)
        fit = [c for c in faint[i] if faces.apart(there, c) <= reach and 0.65 <= c[2] / max(there[2], 1.0) <= 1.55]
        if fit:
            out[i] = max(fit, key=lambda c: c[4] - 0.1 * faces.apart(there, c))
    return dict(sorted(out.items()))


def choose(watch, fps, width, height, who=None):
    """每个镜头里跟谁：[(镜头起, 镜头止, {帧: 脸} 或 {})]，和一段说明 {'people': 同时最多几个人, 'at': 哪一帧, 'side': 跟的是哪一个}。
    没说跟谁就跟戏份最多的那个：脸大、出现得久、靠中间的。"""
    scene = faces.Scene(watch.wholes, watch.looks, fps)
    scene.shots = shots_of(faces.libs()[1], watch.wholes, fps)
    segs = faces.tracks_by_shot(watch.found, scene)
    said = dict(people=0, at=0, side='')
    out, plain, lack = [], who in (None, 'all', 'biggest'), []
    for s, e in scene.shots:
        least = max(2, min(fps / 4, (e - s) / 4))
        here = [p for p in chains([t for t in segs if s <= min(t) < e], fps, width) if len(p) >= least]
        if not here:
            out.append((s, e, {}))
            continue
        life = {id(p): watch.alive(p, fps) for p in here}
        if max(life.values()) >= 0.3:   # 有真人在，墙上的画、海报就不算一个人
            here = [p for p in here if life[id(p)] > 0.1]
        part = {id(p): weight(p, width) * life[id(p)] for p in here}
        here.sort(key=lambda p: -part[id(p)])
        here = [p for p in here if part[id(p)] >= 0.04 * part[id(here[0])]]   # 远处一闪而过的路人、认错的一小块，不算一个人
        crowd = max(range(s, e), key=lambda i: (sum(i in p for p in here), -i))
        lr = sorted((p for p in here if crowd in p), key=lambda p: faces._center(p[crowd])[0])
        one = here[0]
        if not plain and (len(lr) > 1 or isinstance(who, int)):   # 只有一个人时，左、右、中间说的都是他；说第几个的，没有那一个就是没有
            face = faces.by_side([p[crowd] for p in lr], who, width)
            one = next((p for p in lr if p[crowd] is face), None)
        if len(lr) > said['people']:
            where = next((k for k, p in enumerate(lr) if p is one), None)
            said.update(people=len(lr), at=crowd, side='' if where is None or len(lr) < 2 else f'从左数第 {where + 1} 个')
        if one is None:   # 这个镜头里没有要跟的那一个：这个镜头用整幅画面，别的镜头照跟
            lack.append([s, e])
            out.append((s, e, {}))
            continue
        out.append((s, e, fill_faint(one, watch.faint, s, e, fps)))
    if not said['people']:
        raise Nobody()
    if not any(one for _, _, one in out):
        raise Lost(said['people'], said['at'])
    return out, dict(said, lack=lack) if lack else said


def step(cv2, np, prev, cur, box, guess=(0.0, 0.0)):
    """头上那一块花纹从 prev 到 cur 挪了多少：(dx, dy, 大小变成几倍的对数, 转了几度, 有多可靠 0 到 1)；看不准回 None。box 是小图上的 (中心x, 中心y, 脸大小)。"""
    h, w = prev.shape
    cx, cy, size = box
    rx, ry = size * 0.72, size * 0.9
    x0, x1, y0, y1 = int(max(0, cx - rx)), int(min(w, cx + rx + 1)), int(max(0, cy - ry)), int(min(h, cy + ry + 1))
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    mask = np.zeros((y1 - y0, x1 - x0), np.uint8)
    cv2.ellipse(mask, (int(round(cx - x0)), int(round(cy - y0))), (max(4, int(rx)), max(4, int(ry))), 0, 0, 360, 255, -1)
    pts = cv2.goodFeaturesToTrack(prev[y0:y1, x0:x1], 80, 0.01, max(2.0, size / 14), mask=mask, blockSize=5)
    if pts is None or len(pts) < LEAST_POINTS:
        return None
    pts = pts.reshape(-1, 1, 2).astype(np.float32) + np.float32([[x0, y0]])
    win = int(min(31, max(11, size * 0.45))) | 1
    how = dict(winSize=(win, win), maxLevel=3, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01))
    there, ok, _ = cv2.calcOpticalFlowPyrLK(prev, cur, pts, pts + np.float32([[guess]]), flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **how)
    back, ok2, _ = cv2.calcOpticalFlowPyrLK(cur, prev, there, pts.copy(), flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **how)
    off = np.linalg.norm((back - pts).reshape(-1, 2), axis=1)
    good = (ok.reshape(-1) == 1) & (ok2.reshape(-1) == 1) & (off < 0.8)
    if good.sum() < LEAST_POINTS:
        return None
    a, b = pts.reshape(-1, 2)[good], there.reshape(-1, 2)[good]
    m, inside = cv2.estimateAffinePartial2D(a, b, method=cv2.RANSAC, ransacReprojThreshold=1.2, maxIters=500, confidence=0.995)
    if m is None or inside is None or inside.sum() < LEAST_POINTS:
        return None
    share = float(inside.sum()) / len(pts)
    grow, turn = math.log(max(1e-3, math.hypot(m[0, 0], m[1, 0]))), math.degrees(math.atan2(m[1, 0], m[0, 0]))
    if abs(grow) > 0.12 or abs(turn) > 12:   # 一帧里大小变一成多、转十几度：多半是认错了花纹
        return None
    nx, ny = m[0, 0] * cx + m[0, 1] * cy + m[0, 2], m[1, 0] * cx + m[1, 1] * cy + m[1, 2]
    return nx - cx, ny - cy, grow, turn, min(1.0, share * min(1.0, inside.sum() / 16))


def match(cv2, np, prev, cur, box, guess=(0.0, 0.0)):
    """花纹一个点一个点跟不住的时候（灯全灭只剩剪影、糊成一片），拿整个头的轮廓在下一帧附近找最像的地方：(dx, dy, 0, 0, 可靠)，不像就回 None。
    先去掉各处的明暗再比，灯一灭一亮不影响。"""
    h, w = prev.shape
    cx, cy, size = box
    x0, x1, y0, y1 = (int(round(v)) for v in (cx - 0.85 * size, cx + 0.85 * size, cy - 1.15 * size, cy + 0.65 * size))
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 - x0 < 0.8 * size or y1 - y0 < 0.8 * size or min(x1 - x0, y1 - y0) < 12:
        return None
    pad = int(math.ceil(0.40 * size))
    gx, gy = (int(round(max(-pad, min(pad, v)))) for v in guess)
    u0, v0, u1, v1 = max(0, x0 + gx - pad), max(0, y0 + gy - pad), min(w, x1 + gx + pad), min(h, y1 + gy + pad)
    if u1 - u0 < x1 - x0 + 2 or v1 - v0 < y1 - y0 + 2:
        return None

    def shape(part):
        a = np.log1p(cv2.GaussianBlur(part, (0, 0), 1.0).astype(np.float32))
        a -= cv2.GaussianBlur(a, (0, 0), max(2.0, 0.22 * size))
        return a / (cv2.GaussianBlur(a * a, (0, 0), max(2.0, 0.3 * size)) + 0.01) ** 0.5
    score = cv2.matchTemplate(shape(cur[v0:v1, u0:u1]), shape(prev[y0:y1, x0:x1]), cv2.TM_CCOEFF_NORMED)
    _, best, _, (mx, my) = cv2.minMaxLoc(score)
    if best < 0.55:
        return None

    def fine(a, b, c):   # 最高那一格两边各高多少，算出落在格子中间的哪里
        d = a - 2 * b + c
        return 0.0 if abs(d) < 1e-6 else max(-0.5, min(0.5, 0.5 * (a - c) / d))
    fx = fine(score[my, mx - 1], best, score[my, mx + 1]) if 0 < mx < score.shape[1] - 1 else 0.0
    fy = fine(score[my - 1, mx], best, score[my + 1, mx]) if 0 < my < score.shape[0] - 1 else 0.0
    return u0 + mx + fx - x0, v0 + my + fy - y0, 0.0, 0.0, 0.25 + 0.25 * min(1.0, (best - 0.55) / 0.35)


def solve(np, n, near, near_w, link, link_w, calm_w, rounds=6, tough=2.0):
    """一条线：near 是每帧认到的位置（权 near_w，没认到权 0），link 是前后帧的差（权 link_w），calm_w 是「速度别突然变」的权。
    偏得离谱的几帧认脸自动不算数（反复解几次，偏得越多权越小）。五条对角线的方程，逐帧消元，几千帧也是一眨眼。"""
    x = None
    w = near_w.copy()
    for _ in range(rounds):
        main, one, two, rhs = w + 1e-9, np.zeros(n), np.zeros(n), w * near
        if n > 1:
            main[:-1] += link_w
            main[1:] += link_w
            one[:-1] -= link_w
            rhs[1:] += link_w * link
            rhs[:-1] -= link_w * link
        if n > 2:
            c = calm_w
            main[:-2] += c
            main[1:-1] += 4 * c
            main[2:] += c
            one[:-2] -= 2 * c
            one[1:-1] -= 2 * c
            two[:-2] += c
        x = penta(np, main, one, two, rhs)
        gap = np.abs(x - near) * np.sqrt(np.maximum(near_w, 0))
        w = near_w / (1 + (gap / tough) ** 2)
    return x


def penta(np, d, e, f, b):
    """解对称五对角方程（L D Lᵀ）。d 主对角，e 隔一，f 隔二。"""
    n = len(d)
    D, L1, L2, z = [0.0] * n, [0.0] * n, [0.0] * n, [0.0] * n
    d, e, f, b = d.tolist(), e.tolist(), f.tolist(), b.tolist()
    for i in range(n):
        a = d[i]
        if i > 0:
            a -= L1[i - 1] ** 2 * D[i - 1]
        if i > 1:
            a -= L2[i - 2] ** 2 * D[i - 2]
        D[i] = a if abs(a) > 1e-12 else 1e-12
        if i + 1 < n:
            L1[i] = (e[i] - (L1[i - 1] * L2[i - 1] * D[i - 1] if i > 0 else 0.0)) / D[i]
        if i + 2 < n:
            L2[i] = f[i] / D[i]
        z[i] = b[i] - (L1[i - 1] * z[i - 1] if i > 0 else 0.0) - (L2[i - 2] * z[i - 2] if i > 1 else 0.0)
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = z[i] / D[i] - (L1[i] * x[i + 1] if i + 1 < n else 0.0) - (L2[i] * x[i + 2] if i + 2 < n else 0.0)
    return np.array(x)


def flows(cv2, np, shots, frames, fps, k):
    """前后帧的差：{帧 i: (dx, dy, 大小, 转, 可靠)} 是从 i-1 到 i，原片像素。frames 按顺序给（小图的颜色, 灰度小图）。
    认得到脸的帧就在脸那块看；认不出的从最近认到的那头接着走，前后两头都走。小图只留最近的 KEEP 帧，片子多长都一样。"""
    at = {i: head_of(f) for _, _, one in shots for i, f in one.items()}
    small = lambda i: tuple(v * k for v in at[i])   # noqa: E731
    out, far = {}, min(KEEP, round(FAR * fps))
    places = iter(shots)
    s = e = 0
    stash, last, ahead, prev = {}, None, False, None   # last：最近一次认到脸的帧；ahead：从它往后跟，还没跟
    for i, (colour, g) in enumerate(frames):
        while i >= e:
            s, e, _ = next(places)
            stash, last, ahead, prev = {}, None, False, None
        stash[i] = (colour, g)
        if i in at:
            if last == i - 1:
                a, b = small(last), small(i)
                got = step(cv2, np, prev, g, a, (b[0] - a[0], b[1] - a[1]))
                if got:
                    out[i] = got
            elif i > s:
                if ahead:
                    walk(cv2, np, stash, small(last), last, i + 1, 1, out, far)
                walk(cv2, np, stash, small(i), i, s - 1 if last is None else last - 1, -1, out, far)
            stash, last, ahead = {i: (colour, g)}, i, True
        else:
            if ahead and (i - last >= far or i == e - 1):
                walk(cv2, np, stash, small(last), last, i + 1, 1, out, far)
                ahead = False
            if not ahead:
                for old in [j for j in stash if j < i - far]:
                    del stash[old]
        prev = g
    return {i: (v[0] / k, v[1] / k, v[2], v[3], v[4]) for i, v in out.items()}


def colours(np, picture):
    """小图上每一点的颜色压成一个数（红绿蓝各 16 级）：占的内存少，拿来认是头还是背景够用了。"""
    q = (picture >> 4).astype(np.uint16)
    return (q[..., 0] << 8) + (q[..., 1] << 4) + q[..., 2]


class Tint:
    """头那一块的颜色和四周的颜色各是什么样：拿来认花纹跟着跟着是不是跟到背景上去了。"""

    def __init__(self, cv2, np, code, box):
        h, w = code.shape
        x, y, size = box
        yy, xx = np.mgrid[0:h, 0:w]
        d = ((xx - x) / (0.75 * size)) ** 2 + ((yy - y + 0.1 * size) / (0.95 * size)) ** 2
        head, round_ = np.bincount(code[d < 1], minlength=4096).astype(np.float32), np.bincount(code[(d > 2.2) & (d < 14)], minlength=4096).astype(np.float32)
        soft = lambda a: cv2.GaussianBlur((a / max(a.sum(), 1)).reshape(16, 256), (0, 0), 0.8).reshape(-1) + 2e-5   # noqa: E731
        a, b = soft(head), soft(round_)
        self.p = a / (a + b)
        self.base = float(self.p[code[d < 1]].mean()) if (d < 1).any() else 0.0

    def still(self, code, box):
        """这一块还像头的程度，1 是和认到脸那一刻一样。"""
        x, y, size = box
        x0, x1, y0, y1 = int(max(0, x - 0.6 * size)), int(x + 0.6 * size) + 1, int(max(0, y - 0.8 * size)), int(y + 0.7 * size) + 1
        part = code[y0:y1, x0:x1]
        return 0.0 if part.size < 16 else float(self.p[part].mean()) / max(self.base, 0.2)


def walk(cv2, np, stash, box, start, stop, way, out, far):
    """从 start 起一帧一帧往 stop 走（way 1 往后，-1 往前），花纹看不清、走出画面就停。同一对帧两头都看过的，留更可靠的那次。"""
    i, (x, y, size), speed = start, box, (0.0, 0.0)
    if start not in stash:
        return
    gray = lambda n: stash[n][1]   # noqa: E731
    tint = Tint(cv2, np, stash[start][0], box)
    while i + way != stop and abs(i + way - start) <= far and i in stash and i + way in stash:
        g = gray(i)
        got = step(cv2, np, g, gray(i + way), (x, y, size), speed)
        if not got or got[4] < 0.25:
            got = match(cv2, np, g, gray(i + way), (x, y, size), speed)
        if not got:
            break
        dx, dy, grow, turn, sure = got
        x, y, size, speed = x + dx, y + dy, size * math.exp(grow), (dx, dy)
        if not (0 <= x < g.shape[1] and 0 <= y < g.shape[0]) or tint.still(stash[i + way][0], (x, y, size)) < 0.62:
            break
        i += way
        j, v = (i, got) if way > 0 else (i + 1, (-dx, -dy, -grow, -turn, sure))
        if j not in out or out[j][4] < sure:
            out[j] = v


def lines(np, shots, tilts, links, n, fps, width, height):
    """解出每一帧头的位置、大小、歪多少、在不在。回 {'x','y','size','tilt','here'} 五条线（长 n 的数组），和每帧怎么来的（'脸'、'接'、'无'）。"""
    x, y, size, tilt, here = (np.zeros(n) for _ in range(5))
    how = ['无'] * n
    for s, e, one in shots:
        m = e - s
        if not one:
            x[s:e], y[s:e], size[s:e] = width / 2, height * 0.45, height * 0.2
            continue
        px, py, ps, pt, w = (np.zeros(m) for _ in range(5))
        for i, f in one.items():
            hx, hy, hs = head_of(f)
            px[i - s], py[i - s], ps[i - s], pt[i - s] = hx, hy, math.log(hs), tilts.get(id(f), 0.0)
            w[i - s] = min(1.0, max(0.15, (f[4] - 0.4) / 0.4)) * (0.4 if abs(faces._turn(f)) > 0.3 else 1.0)   # 分数低、侧得厉害的脸不那么准
        face = float(np.exp(np.median(ps[w > 0])))
        dx, dy, dg, dt, lw = (np.zeros(max(0, m - 1)) for _ in range(5))
        for j in range(1, m):
            got = links.get(s + j)
            if got:
                dx[j - 1], dy[j - 1], dg[j - 1], dt[j - 1] = got[:4]
                lw[j - 1] = got[4]
        flow_px = FLOW_ERR * max(width, height) / SMALL   # 小图的误差换成原片像素
        near, calm = w / (FACE_ERR * face) ** 2, np.full(max(0, m - 2), 1 / (CALM * face) ** 2)
        stay = lambda err: np.where(lw > 0, 0.0, 1 / err ** 2)   # noqa: E731  没有花纹可跟的两帧之间，弱弱地当它没动：不照着原来的速度一路飞出去
        move = lw / (flow_px ** 2 + (0.06 * np.hypot(dx, dy)) ** 2) + stay(0.25 * face)   # 动得越快越糊，花纹越不准
        x[s:e] = solve(np, m, px, near, dx, move, calm)
        y[s:e] = solve(np, m, py, near, dy, move, calm)
        size[s:e] = np.exp(solve(np, m, ps, w / 0.06 ** 2, dg, lw / 0.012 ** 2 + stay(0.05), np.full(max(0, m - 2), 1 / 0.02 ** 2)))
        tilt[s:e] = solve(np, m, pt, w / 5.0 ** 2, dt, lw / 1.0 ** 2 + stay(3.0), np.full(max(0, m - 2), 1 / 2.0 ** 2))
        seen = np.array([i in one for i in range(s, e)])
        tied = np.zeros(m, bool)   # 靠花纹一帧一帧连着某一次认到的脸
        run = False
        for j in range(m):
            run = bool(seen[j] or run and j and lw[j - 1] > 0)
            tied[j] = run
        run = False
        for j in range(m - 1, -1, -1):
            run = bool(seen[j] or run and j < m - 1 and lw[j] > 0)
            tied[j] |= run
        inside = (x[s:e] > -0.3 * face) & (x[s:e] < width + 0.3 * face) & (y[s:e] > -0.6 * face) & (y[s:e] < height + 0.3 * face)
        solid = np.flatnonzero(tied & inside)
        deep = lambda i: 0.5 * face < x[s + i] < width - 0.5 * face and 0 < y[s + i] < height - 0.4 * face   # noqa: E731  头整个在画面里，不是正往外走
        for j in range(m):
            d = int(np.abs(solid - j).min()) if len(solid) else m
            before, after = solid[solid <= j], solid[solid >= j]
            # 前后都有、只断了一小会儿：接上。断得久一点但两头都好好站在画面里（灯灭了、转了一整圈）也接上
            bridged = len(before) and len(after) and (after[0] - before[-1] <= 1.0 * fps or after[0] - before[-1] <= 3.0 * fps and deep(before[-1]) and deep(after[0]))
            here[s + j] = 1.0 if d == 0 or bridged or d <= GONE * fps * 0.5 else 0.0
            how[s + j] = '脸' if seen[j] else '接' if here[s + j] else '无'
    return dict(x=x, y=y, size=size, tilt=tilt, here=here), how


def follow(work, read, n, fps, width, height, who=None, detector=None):
    """整段跟下来。read() 每次从头给出每一帧的 RGB 数组（要读两遍）。回一份字典，都是普通的数，能写进 JSON。"""
    cv2, np = faces.libs()
    watch = Watcher(work, detector)
    for a in read():
        watch.add(a)
    shots, said = choose(watch, fps, width, height, who)
    k = min(1.0, SMALL / max(width, height))

    def grays():
        for a in read():
            colour = cv2.resize(a, (round(width * k), round(height * k)), interpolation=cv2.INTER_AREA)
            yield colours(np, colour), cv2.cvtColor(colour, cv2.COLOR_RGB2GRAY)
    links = flows(cv2, np, shots, grays(), fps, k)
    got, how = lines(np, shots, watch.tilts, links, n, fps, width, height)
    return route_of(got, how, shots, watch, watch.wholes, width, height, said, getattr(watch.det, 'note', ''))


def route_of(got, how, shots, watch, wholes, width, height, said, note):
    """跟完了收成一份能写进 JSON 的：头每一帧在哪、多大、歪几度、在不在，分几个镜头，画面和头那里多亮（0 到 255）。"""
    light, head = [], []
    for i, a in enumerate(wholes):
        h, w = a.shape
        x, y = min(w - 1, max(0, int(got['x'][i] / width * w))), min(h - 1, max(0, int(got['y'][i] / height * h)))
        light.append(round(float(a.mean())))
        head.append(round(float(a[max(0, y - 1):y + 2, max(0, x - 1):x + 2].mean())))
    return dict({key: [round(float(v), 3) for v in val] for key, val in got.items()}, how=''.join({'脸': 'f', '接': 'c', '无': 'n'}[v] for v in how),
                shots=[[s[0], s[1]] for s in shots], picture=list(watch.picture(width, height)), said=said, note=note, light=light, head=head)


def follow_box(read, n, fps, width, height, box, at):
    """跟的不是人脸：从第 at 帧框住的那一块起，往前、往后靠花纹跟；每一帧再拿最初框里的样子对一下，对得上就贴回去，不漂。"""
    cv2, np = faces.libs()
    k = min(1.0, SMALL / max(width, height))
    watch = Watcher.__new__(Watcher)
    watch.np, watch.edge = np, None
    x, y, w, h = (v * k for v in box)
    size = math.sqrt(box[2] * box[3])
    wholes, before = [], {}   # before：框的那一帧之前的小图，压着存，往前跟时再解开
    near, links, tpl = {at: (x + w / 2, y + h / 2)}, {}, None

    def again(g, cx, cy):
        """最初的样子在 (cx, cy) 附近还找不找得到。"""
        if min(tpl.shape) < 8 or float(tpl.std()) < 4:
            return None
        pad = max(6, round(max(w, h) * 0.35))
        x0, y0 = max(0, round(cx - w / 2) - pad), max(0, round(cy - h / 2) - pad)
        part = g[y0:round(cy + h / 2) + pad, x0:round(cx + w / 2) + pad]
        if part.shape[0] < tpl.shape[0] or part.shape[1] < tpl.shape[1]:
            return None
        _, score, _, (mx, my) = cv2.minMaxLoc(cv2.matchTemplate(part, tpl, cv2.TM_CCOEFF_NORMED))
        return (x0 + mx + tpl.shape[1] / 2, y0 + my + tpl.shape[0] / 2) if score > 0.8 else None

    def on(i, way, a, b, state):
        """从第 i 帧（小图 a）走到下一帧（小图 b）。跟住了回新的样子，跟丢了、出了画面回 None。"""
        cx, cy, z, speed = state
        got = step(cv2, np, a, b, (cx, cy, z), speed)
        seen = again(b, cx + speed[0], cy + speed[1])
        if (not got or got[4] < 0.2) and not seen:
            return None
        if got and got[4] >= 0.2:
            dx, dy, grow, turn, sure = got
            links[i + 1 if way > 0 else i] = (dx, dy, grow, turn, sure) if way > 0 else (-dx, -dy, -grow, -turn, sure)
            cx, cy, z, speed = cx + dx, cy + dy, z * math.exp(grow), (dx, dy)
        if seen:
            near[i + way] = seen
            cx, cy = cx + (seen[0] - cx) * 0.5, cy + (seen[1] - cy) * 0.5
        return (cx, cy, z, speed) if 0 <= cx < width * k and 0 <= cy < height * k else None
    start = (*near[at], size * k, (0.0, 0.0))
    state, prev = start, None
    for i, a in enumerate(read()):
        wholes.append(faces.look(a, [])[0])
        watch._dark(a)
        if i > at and state is None:
            continue
        g = cv2.cvtColor(cv2.resize(a, (round(width * k), round(height * k)), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
        if at - BACK <= i <= at:
            before[i] = cv2.imencode('.jpg', g, [cv2.IMWRITE_JPEG_QUALITY, 97])[1]
        if i == at:
            tpl = g[max(0, round(y)):round(y + h), max(0, round(x)):round(x + w)]
        elif i > at:
            state = on(i - 1, 1, prev, g, state)
        prev = g
    n = len(wholes)
    shots = shots_of(np, wholes, fps)
    s, e = next(x for x in shots if x[0] <= at < x[1])
    open_up = lambda i: cv2.imdecode(before[i], cv2.IMREAD_GRAYSCALE)   # noqa: E731
    i, state, g = at, start, open_up(at)
    while state and i - 1 >= s and i - 1 in before:
        b = open_up(i - 1)
        state, g, i = on(i, -1, g, b, state), b, i - 1
    near, links = {i: v for i, v in near.items() if s <= i < e}, {i: v for i, v in links.items() if s < i < e}   # 只在框的那个镜头里算数
    half = size / 2
    face = lambda c: [c[0] / k - half, c[1] / k - half * 0.9, size, size, 1.0, 0.0]   # noqa: E731  借认脸那条路：头的中心正好落在框的中心
    one = {i: face(c) for i, c in near.items()}
    links = {i: (v[0] / k, v[1] / k, *v[2:]) for i, v in links.items()}
    got, how = lines(np, [(a, b, one if a == s else {}) for a, b in shots], {}, links, n, fps, width, height)
    return route_of(got, how, shots, watch, wholes, width, height, dict(people=1, at=at, side=''), '')
