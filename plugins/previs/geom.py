"""几何：旋转矩阵（照 Blender 的 XYZ 欧拉，R = Rz·Ry·Rx）、小人骨架、几何体变成多边形。只用标准库。"""
import math


def rx(a):
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    return ((1, 0, 0), (0, c, -s), (0, s, c))


def ry(a):
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    return ((c, 0, s), (0, 1, 0), (-s, 0, c))


def rz(a):
    c, s = math.cos(math.radians(a)), math.sin(math.radians(a))
    return ((c, -s, 0), (s, c, 0), (0, 0, 1))


def mul(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def app(m, v):
    return (m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
            m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
            m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2])


def angles(r):
    """[x, y, z] 度；坏数据当 0（编辑页或手改写坏了也不崩）。"""
    out = []
    for v in (list(r) if isinstance(r, (list, tuple)) else [])[:3]:
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = 0.0
        out.append(v if math.isfinite(v) and abs(v) < 1e6 else 0.0)
    return out + [0.0] * (3 - len(out))


def euler(r):
    r = angles(r)
    return mul(rz(r[2]), mul(ry(r[1]), rx(r[0])))


def height(obj):
    try:
        h = float(obj.get('height') or 1.75)
    except (TypeError, ValueError):
        return 1.75
    return min(3.0, max(0.3, h)) if math.isfinite(h) else 1.75


I3 = ((1, 0, 0), (0, 1, 0), (0, 0, 1))


def add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def scale(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def length(a):
    return math.sqrt(dot(a, a))


def norm(a):
    n = length(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-12 else (0.0, 0.0, 0.0)


class Xf:
    """一个坐标系：旋转 m、原点 o。"""
    __slots__ = ('m', 'o')

    def __init__(self, m=I3, o=(0, 0, 0)):
        self.m, self.o = m, tuple(o)

    def then(self, m, o):
        """在自己里面再套一层（子物体的 rot、pos 写在父的坐标里）。"""
        return Xf(mul(self.m, m), add(self.o, app(self.m, o)))

    def pt(self, v):
        return add(self.o, app(self.m, v))

    def vec(self, v):
        return app(self.m, v)


# ---------- 小人骨架（长度都是身高的倍数，见场景格式第 5 节） ----------

JOINTS = ('hips', 'spine', 'head', 'arm_l', 'forearm_l', 'arm_r', 'forearm_r', 'thigh_l', 'shin_l', 'thigh_r', 'shin_r')
PARENT = {'hips': None, 'spine': 'hips', 'head': 'spine', 'arm_l': 'spine', 'forearm_l': 'arm_l', 'arm_r': 'spine',
          'forearm_r': 'arm_r', 'thigh_l': 'hips', 'shin_l': 'thigh_l', 'thigh_r': 'hips', 'shin_r': 'thigh_r'}
PIVOT = {'hips': (0, 0, 0.53), 'spine': (0, 0, 0), 'head': (0, 0, 0.29), 'arm_l': (-0.115, 0, 0.27), 'forearm_l': (0, 0, -0.18),
         'arm_r': (0.115, 0, 0.27), 'forearm_r': (0, 0, -0.18), 'thigh_l': (-0.055, 0, -0.03), 'shin_l': (0, 0, -0.235),
         'thigh_r': (0.055, 0, -0.03), 'shin_r': (0, 0, -0.235)}
SKIN = '#e9c9a8'


def skeleton(joints, h):
    """每个关节的坐标系（小人本地，没落地）。"""
    out = {}
    joints = joints if isinstance(joints, dict) else {}
    for j in JOINTS:
        p = PARENT[j]
        base = Xf() if p is None else out[p]
        piv = scale(PIVOT[j], h)
        out[j] = base.then(euler((joints or {}).get(j)), piv)
    return out


def ground_points(sk, h):
    """落地用的点和半径（场景格式第 5 节「落地」）。"""
    pts = []
    for side in 'lr':
        ankle = sk['shin_' + side].pt((0, 0, -0.225 * h))
        toe = sk['shin_' + side].pt((0, 0.105 * h, -0.225 * h))
        pts += [(ankle, 0.04 * h), (toe, 0.04 * h), (sk['shin_' + side].o, 0.035 * h),
                (sk['forearm_' + side].pt((0, 0, -0.23 * h)), 0.028 * h), (sk['arm_' + side].o, 0.04 * h)]
    pts.append((sk['hips'].o, 0.07 * h))
    pts.append((sk['head'].pt((0, 0, 0.105 * h)), 0.075 * h))
    return pts


def lift(joints, h):
    """小人本地坐标要往上挪多少，最低点才正好落在 0。"""
    sk = skeleton(joints, h)
    return -min(p[2] - r for p, r in ground_points(sk, h)), sk


def person_parts(obj, joints=None):
    """一个小人拆成几何体：[(形状, 本地坐标系, 尺寸, 颜色)]，坐标系已经套上了落地。"""
    h = height(obj)
    joints = obj.get('joints') if joints is None else joints
    up, sk = lift(joints, h)
    shift = Xf((I3), (0, 0, up))
    cloth = obj.get('color') or '#7f8fa6'
    pants = darker(cloth, 0.72)
    parts = []

    def put(shape, j, m, o, size, color):
        base = shift.then(sk[j].m, sk[j].o)
        parts.append((shape, base.then(m, o), size, color))

    put('box', 'hips', I3, (0, 0, -0.07 * h), (0.18 * h, 0.11 * h, 0.10 * h), pants)
    put('box', 'spine', I3, (0, 0, 0), (0.20 * h, 0.12 * h, 0.29 * h), cloth)
    put('cylinder', 'head', I3, (0, 0, -0.005 * h), (0.06 * h, 0.06 * h, 0.05 * h), SKIN)
    put('sphere', 'head', I3, (0, 0, 0.03 * h), (0.15 * h, 0.15 * h, 0.15 * h), SKIN)
    put('box', 'head', I3, (0, 0.075 * h, 0.09 * h), (0.03 * h, 0.05 * h, 0.03 * h), SKIN)
    for ex in (-0.026, 0.026):   # 两只眼睛：正对镜头时只看鼻子分不出脸和后脑勺，眼睛一看就知道是正脸
        put('box', 'head', I3, (ex * h, 0.062 * h, 0.112 * h), (0.016 * h, 0.012 * h, 0.016 * h), '#2a2a2a')
    flip = rx(180)   # 圆柱默认往 +Z 长，胳膊腿往 -Z 长
    for side in 'lr':
        put('cylinder', 'arm_' + side, flip, (0, 0, 0), (0.044 * h, 0.044 * h, 0.18 * h), cloth)
        put('cylinder', 'forearm_' + side, flip, (0, 0, 0), (0.038 * h, 0.038 * h, 0.2 * h), SKIN)
        put('sphere', 'forearm_' + side, I3, (0, 0, -0.258 * h), (0.056 * h, 0.056 * h, 0.056 * h), SKIN)
        put('cylinder', 'thigh_' + side, flip, (0, 0, 0), (0.07 * h, 0.07 * h, 0.235 * h), pants)
        put('cylinder', 'shin_' + side, flip, (0, 0, 0), (0.056 * h, 0.056 * h, 0.225 * h), pants)
        put('box', 'shin_' + side, I3, (0, 0.035 * h, -0.265 * h), (0.06 * h, 0.14 * h, 0.04 * h), '#3a3a3a')
    return parts


def tint(hexcolor, k):
    """往白里调 k（0 到 1）。"""
    r, g_, b = rgb(hexcolor)
    return '#%02x%02x%02x' % (int(r + (255 - r) * k), int(g_ + (255 - g_) * k), int(b + (255 - b) * k))


def rough_parts(obj, joints=None):
    """默认的糙画法：一个人就是几块同色的方块。躯干一块、两条腿各两块（走路时看得出腿在迈、坐下看得出腿弯着），
    方块头颜色浅一点，脸正中往前戳出一小块深色方块（像鼻子），正面看是个黑点，侧面看得出朝哪边。手臂各两块，不画手指和五官。"""
    h = height(obj)
    joints = obj.get('joints') if joints is None else joints
    joints = dict(joints or {})
    if 'head' in joints:   # 方块头一歪就很扎眼：糙画法里头只点头、左右转，不往两边歪
        hx, _, hz = angles(joints['head'])
        joints['head'] = [hx, 0.0, hz]
    up, sk = lift(joints, h)
    shift = Xf(I3, (0, 0, up))
    color = obj.get('color') or '#7f8fa6'
    parts = []

    def put(j, m, o, size, col):
        base = shift.then(sk[j].m, sk[j].o)
        parts.append(('box', base.then(m, o), size, col))
    flip = rx(180)
    put('spine', I3, (0, 0, -0.08 * h), (0.24 * h, 0.15 * h, 0.37 * h), color)
    # 短连接两端都伸进方块里，点头或转头时仍与肩膀相接。
    put('head', I3, (0, 0, -0.02 * h), (0.08 * h, 0.08 * h, 0.065 * h), color)
    put('head', I3, (0, 0, 0.03 * h), (0.15 * h, 0.15 * h, 0.15 * h), tint(color, 0.45))
    put('head', I3, (0, 0.075 * h, 0.085 * h), (0.05 * h, 0.06 * h, 0.04 * h), '#222222')   # 脸正中往前戳出的一小块：正面看是个黑点，侧面看得出朝哪边
    for side in 'lr':
        put('arm_' + side, flip, (0, 0, 0), (0.07 * h, 0.07 * h, 0.18 * h), color)
        put('forearm_' + side, flip, (0, 0, 0), (0.06 * h, 0.06 * h, 0.23 * h), color)
        put('thigh_' + side, flip, (0, 0, 0), (0.09 * h, 0.09 * h, 0.235 * h), color)
        put('shin_' + side, flip, (0, 0, 0), (0.08 * h, 0.08 * h, 0.265 * h), color)
    return parts


def block_parts(obj, joints=None):
    """方块小人：摆好姿势后整个人的外框画成一个色块，正面 80% 高处一个黑色小方块标朝向（给视频模型当运镜参考时用，越糙越好）。"""
    h = height(obj)
    joints = obj.get('joints') if joints is None else joints
    up, sk = lift(joints, h)
    pts = [(p[0], p[1], p[2] + up) for p, r in ground_points(sk, h)]
    pts.append(sk['head'].pt((0, 0, 0.18 * h)))
    pts[-1] = (pts[-1][0], pts[-1][1], pts[-1][2] + up)
    lo, hi = bbox_of(pts)
    sx, sy, sz = max(hi[0] - lo[0], 0.24 * h), max(hi[1] - lo[1], 0.17 * h), max(hi[2] - max(lo[2], 0), 0.3 * h)
    cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    z0 = max(lo[2], 0.0)
    color = obj.get('color') or '#7f8fa6'
    return [('box', Xf(I3, (cx, cy, z0)), (sx, sy, sz), color),
            ('box', Xf(I3, (cx, cy + sy / 2, z0 + sz * 0.8 - 0.03 * h)), (0.07 * h, 0.04 * h, 0.06 * h), '#202020')]


def body_xf(obj, xf):
    # 只缩放人物自己的横轴。落地和父子物体的坐标都不变。
    width = obj.get('buildScale', 1)
    if width == 1:
        return xf
    return xf.then(((width, 0, 0), (0, 1, 0), (0, 0, 1)), (0, 0, 0))


def body_points(obj, xf):
    """小人身上几处要紧的点（世界坐标）：脸、胸、脚，给机位和遮挡检查用。"""
    h = height(obj)
    up, sk = lift(obj.get('joints'), h)
    w = body_xf(obj, xf).then(I3, (0, 0, up))
    head = w.then(sk['head'].m, sk['head'].o)
    spine = w.then(sk['spine'].m, sk['spine'].o)
    corners = lambda xf_, hx, hy, z0, z1: [xf_.pt((x, y, z)) for x in (-hx, hx) for y in (-hy, hy) for z in (z0, z1)]
    blocks = [corners(head, 0.075 * h, 0.075 * h, 0.03 * h, 0.18 * h), corners(spine, 0.12 * h, 0.075 * h, -0.08 * h, 0.29 * h)]   # 糙画法的方块头、躯干、腿的八个角，量前景占多大用
    for side in 'lr':
        blocks.append(corners(w.then(sk['thigh_' + side].m, sk['thigh_' + side].o), 0.045 * h, 0.045 * h, -0.235 * h, 0.0))
        blocks.append(corners(w.then(sk['shin_' + side].m, sk['shin_' + side].o), 0.04 * h, 0.04 * h, -0.265 * h, 0.0))
    return {'gaze': norm(head.vec((0, 1, 0))), 'face': head.pt((0, 0.02 * h, 0.105 * h)), 'top': head.pt((0, 0, 0.18 * h)), 'chest': spine.pt((0, 0, 0.2 * h)), 'blocks': blocks,
            'shoulder_l': w.then(sk['arm_l'].m, sk['arm_l'].o).o, 'shoulder_r': w.then(sk['arm_r'].m, sk['arm_r'].o).o,
            'hips': w.then(sk['hips'].m, sk['hips'].o).o, 'feet': xf.o, 'height': h,
            'forward': norm((xf.vec((0, 1, 0))[0], xf.vec((0, 1, 0))[1], 0))}


def darker(hexcolor, k):
    r, g, b = rgb(hexcolor)
    return '#%02x%02x%02x' % (int(r * k), int(g * k), int(b * k))


def rgb(hexcolor):
    s = str(hexcolor or '#888888').lstrip('#')
    if len(s) == 3:
        s = ''.join(c * 2 for c in s)
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return 136, 136, 136


# ---------- 几何体变成多边形（外法线朝外、逆时针） ----------

def _ring(n, rx_, ry_, z):
    return [(rx_ * math.cos(2 * math.pi * i / n), ry_ * math.sin(2 * math.pi * i / n), z) for i in range(n)]


def shape_polys(shape, size, detail=1):
    """本地坐标里的多边形，pos 在底面中心（plane 在中心）。返回 [(顶点列表, 双面)]。"""
    sx, sy, sz = (list(size or (1, 1, 1)) + [1, 1, 1])[:3]
    if shape == 'plane':
        x, y = sx / 2, sy / 2
        return [([(-x, -y, 0), (x, -y, 0), (x, y, 0), (-x, y, 0)], True)]
    if shape == 'box':
        x, y = sx / 2, sy / 2
        v = [(-x, -y, 0), (x, -y, 0), (x, y, 0), (-x, y, 0), (-x, -y, sz), (x, -y, sz), (x, y, sz), (-x, y, sz)]
        faces = ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))
        return [([v[i] for i in f], False) for f in faces]
    if shape in ('cylinder', 'cone'):
        n = 10 if detail <= 1 else 16
        bot = _ring(n, sx / 2, sy / 2, 0)
        if shape == 'cone':
            tip = (0, 0, sz)
            out = [([bot[i], bot[(i + 1) % n], tip], False) for i in range(n)]
        else:
            top = _ring(n, sx / 2, sy / 2, sz)
            out = [([bot[i], bot[(i + 1) % n], top[(i + 1) % n], top[i]], False) for i in range(n)]
            out.append((top, False))
        out.append((bot[::-1], False))
        return out
    if shape == 'sphere':
        nu, nv = (10, 6) if detail <= 1 else (16, 10)
        out = []
        for j in range(nv):
            a0, a1 = math.pi * j / nv - math.pi / 2, math.pi * (j + 1) / nv - math.pi / 2
            for i in range(nu):
                b0, b1 = 2 * math.pi * i / nu, 2 * math.pi * (i + 1) / nu

                def p(a, b):
                    return (sx / 2 * math.cos(a) * math.cos(b), sy / 2 * math.cos(a) * math.sin(b), sz / 2 + sz / 2 * math.sin(a))
                q = [p(a0, b0), p(a0, b1), p(a1, b1), p(a1, b0)]
                if j == 0:
                    q = [q[0], q[2], q[3]]
                elif j == nv - 1:
                    q = [q[0], q[1], q[2]]
                out.append((q, False))
        return out
    # 认不出的：灰方块
    return shape_polys('box', size, detail)


def _box_at(cx, cy, z0, sx, sy, sz):
    return [([(x + cx, y + cy, z + z0) for x, y, z in pts], two) for pts, two in shape_polys('box', (sx, sy, sz))]


def extra_polys(kind, size, obj=None, detail=1):
    """带参数的形状（场景格式第 4 节）：台阶 stairs、斜坡 ramp、门洞 arch、圆环 torus、半圆柱 halfcyl。
    pos 都在外框底面中心；面一律当双面画，不靠绕向。认不出就回 None。"""
    obj = obj or {}
    sx, sy, sz = (list(size or (1, 1, 1)) + [1, 1, 1])[:3]
    if kind == 'stairs':
        n = steps_of(obj)
        d, hh = sy / n, sz / n
        out = []
        for i in range(n):   # 低的一头在 -Y，每级一直实心到地面
            out += _box_at(0, -sy / 2 + d * (i + 0.5), 0, sx, d, hh * (i + 1))
        return out
    if kind == 'ramp':
        x, y = sx / 2, sy / 2
        a, b_, c, d = (-x, -y, 0), (x, -y, 0), (x, y, 0), (-x, y, 0)
        e, f = (x, y, sz), (-x, y, sz)
        return [([a, b_, c, d], True), ([a, b_, e, f], True), ([d, c, e, f], True), ([a, d, f], True), ([b_, c, e], True)]
    if kind == 'arch':
        w, hgt = opening_of(obj, sx, sz)
        side = (sx - w) / 2
        out = _box_at(-sx / 2 + side / 2, 0, 0, side, sy, sz) + _box_at(sx / 2 - side / 2, 0, 0, side, sy, sz)
        if sz - hgt > 1e-6:
            out += _box_at(0, 0, hgt, w, sy, sz - hgt)
        return out
    if kind == 'torus':
        t = min(sz, sx / 2, sy / 2)
        ra, rb, r = max(sx / 2 - t / 2, 1e-3), max(sy / 2 - t / 2, 1e-3), t / 2
        n, m = (16, 8) if detail <= 1 else (28, 12)
        def pt(i, j):
            u, v = 2 * math.pi * i / n, 2 * math.pi * j / m
            k = math.cos(v)
            return ((ra + r * k) * math.cos(u), (rb + r * k) * math.sin(u), sz / 2 + r * math.sin(v))
        return [([pt(i, j), pt(i + 1, j), pt(i + 1, j + 1), pt(i, j + 1)], True) for i in range(n) for j in range(m)]
    if kind == 'halfcyl':
        n = 10 if detail <= 1 else 18
        x = sx / 2
        arc = [(sy / 2 * math.cos(math.pi * k / n), sz * math.sin(math.pi * k / n)) for k in range(n + 1)]
        out = [([(-x, arc[k][0], arc[k][1]), (x, arc[k][0], arc[k][1]), (x, arc[k + 1][0], arc[k + 1][1]), (-x, arc[k + 1][0], arc[k + 1][1])], True)
               for k in range(n)]
        out.append(([(-x, y, z) for y, z in arc], True))
        out.append(([(x, y, z) for y, z in arc], True))
        out.append(([(-x, -sy / 2, 0), (x, -sy / 2, 0), (x, sy / 2, 0), (-x, sy / 2, 0)], True))
        return out
    return None


def steps_of(obj):
    try:
        n = int(obj.get('steps', 5))
    except (TypeError, ValueError):
        n = 5
    return max(2, min(100, n))


def opening_of(obj, sx, sz):
    op = obj.get('opening') if isinstance(obj.get('opening'), (list, tuple)) else [0.9, 2.1]
    try:
        w, hgt = float(op[0]), float(op[1])
    except (TypeError, ValueError, IndexError):
        w, hgt = 0.9, 2.1
    w = max(0.01, min(sx - 0.02, w)) if sx > 0.04 else sx / 2
    hgt = max(0.01, min(sz, hgt))
    return w, hgt


def bbox_of(points):
    xs, ys, zs = zip(*points)
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))
