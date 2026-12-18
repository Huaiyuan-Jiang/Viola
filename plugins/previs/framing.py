"""机位和运动：按景别、过肩、两人、主观算出镜头放哪、看哪、多长焦距；把运动预设变成绝对关键帧；看每一镜里谁在哪、被谁挡、有没有越轴。
这些都由工具算，成员不用心算距离、角度、谁挡谁。"""
import math

from . import geom as g
from . import scene as sc

SIZES = {'大特写': 0.13, '特写': 0.25, '近景': 0.42, '中景': 0.62, '中全景': 0.85, '全景': 1.3, '远景': 3.0}


def fovs(lens, sensor, aspect):
    hf = 2 * math.atan(sensor / 2 / lens)
    vf = 2 * math.atan(sensor / aspect / 2 / lens)
    return hf, vf


def people_at(doc, t, xfs=None):
    """整场第 t 秒每个看得见的人：{名字: 身上几处点}。"""
    if xfs is None:
        xfs = sc.world_xf(doc, t)
    out = {}
    for o in doc['objects']:
        if o.get('kind') != 'person' or o['id'] not in xfs:
            continue
        xf, st = xfs[o['id']]
        out[o['name']] = g.body_points(dict(o, joints=st['joints']), xf)
    return out


def flat(v):
    return g.norm((v[0], v[1], 0))


def rotz(v, deg):
    a = math.radians(deg)
    return (v[0] * math.cos(a) - v[1] * math.sin(a), v[0] * math.sin(a) + v[1] * math.cos(a), v[2])


def side_vec(a, b, side=None):
    """AB 连线的一侧（180 度规则：同一场对话的镜头都放在这一侧）。默认放在离观众近的那侧（y 小的一侧）。"""
    ax = flat(g.sub(b['face'], a['face']))
    if ax == (0.0, 0.0, 0.0):
        ax = (1.0, 0.0, 0.0)
    s = (-ax[1], ax[0], 0.0)
    if s[1] > 1e-6 or (abs(s[1]) <= 1e-6 and s[0] > 0):
        s = g.scale(s, -1)
    both = g.add(a.get('forward', (0, 0, 0)), b.get('forward', (0, 0, 0)))
    if abs(g.dot(both, s)) > 0.8:   # 两个人并排朝同一边（车里、长椅、沙发）：镜头放在他们脸朝的那一侧
        s = s if g.dot(both, s) > 0 else g.scale(s, -1)
    if side in ('另一侧', '反', 'flip', '右'):
        s = g.scale(s, -1)
    return s


def is_group(rig, others, opts):
    """要不要把陪体也一起框进来：两人、群像机位，或者全景、远景这类大景别写了 --with。"""
    k = SIZES.get(opts.get('size') or rig.get('size') or '中景', 0.62)
    return bool(rig.get('two') or (others and not rig.get('over') and not rig.get('pov') and k >= SIZES['中全景']))


def _hull(pts):
    pts = sorted(set(pts))
    if len(pts) < 3:
        return pts
    cross = lambda o_, a, b: (a[0] - o_[0]) * (b[1] - o_[1]) - (a[1] - o_[1]) * (b[0] - o_[0])
    lo, hi = [], []
    for q in pts:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], q) <= 0:
            lo.pop()
        lo.append(q)
    for q in reversed(pts):
        while len(hi) >= 2 and cross(hi[-2], hi[-1], q) <= 0:
            hi.pop()
        hi.append(q)
    return lo[:-1] + hi[:-1]


def _clip(poly, W, H):
    """凸多边形切到画框里（一条边一条边切）。"""
    for inside, cut in ((lambda q: q[0] >= 0, lambda a, b: 0.0 if a[0] == b[0] else (0 - a[0]) / (b[0] - a[0])),
                        (lambda q: q[0] <= W, lambda a, b: 0.0 if a[0] == b[0] else (W - a[0]) / (b[0] - a[0])),
                        (lambda q: q[1] >= 0, lambda a, b: 0.0 if a[1] == b[1] else (0 - a[1]) / (b[1] - a[1])),
                        (lambda q: q[1] <= H, lambda a, b: 0.0 if a[1] == b[1] else (H - a[1]) / (b[1] - a[1]))):
        res = []
        for i, cur in enumerate(poly):
            prev = poly[i - 1]
            if inside(cur):
                if not inside(prev):
                    t = cut(prev, cur)
                    res.append((prev[0] + (cur[0] - prev[0]) * t, prev[1] + (cur[1] - prev[1]) * t))
                res.append(cur)
            elif inside(prev):
                t = cut(prev, cur)
                res.append((prev[0] + (cur[0] - prev[0]) * t, prev[1] + (cur[1] - prev[1]) * t))
        poly = res
        if not poly:
            return []
    return poly


def block_area(cam, blocks, W, H):
    """糙画法里这个人（方块头加躯干）在画面里占几成：每块投影成凸多边形，切到画框里量面积。"""
    total = 0.0
    for corners in blocks:
        pts = [cam.project(q, W, H) for q in corners]
        if any(q is None for q in pts):
            pts = [q for q in pts if q is not None]
            if len(pts) < 3:
                continue
        poly = _clip(_hull([(q[0], q[1]) for q in pts]), W, H)
        total += abs(sum(poly[i - 1][0] * poly[i][1] - poly[i][0] * poly[i - 1][1] for i in range(len(poly)))) / 2 if len(poly) >= 3 else 0.0
    return total / (W * H)


def ots_candidates(subj, o, s, aspect, k, angle=0.0, elev=0.0, lens_fixed=None, roll=0.0):
    """过肩机位的一串候选，好的排前面。好的样子：被拍的人的脸落在离前景远的那条三分线上、画面上部三分之一附近；
    前景（陪体的后脑勺和肩）只占画面一侧的一角，实打实的面积大约 6%，最多一成；前景不挡被拍的人的脸；焦距在 35 到 85 毫米之间，偏 55。
    一站一坐、一高一矮都按真的身体位置量，不用固定的退几米、让几米。"""
    from .render import Cam
    W = 320
    H = max(1, int(round(W / aspect)))
    back = flat(g.sub(o['face'], subj['face']))
    sh = g.scale(g.add(o['shoulder_l'], o['shoulder_r']), 0.5)
    fh = k * subj['height']
    head_r = 0.075 * o['height']
    head_c = g.sub(o['face'], g.scale(o['forward'], 0.02 * o['height']))
    ring = [g.add(head_c, (head_r * math.cos(a), head_r * math.sin(a), head_r * z)) for a in [i * math.pi / 4 for i in range(8)] for z in (-1, 0, 1)]
    hw = 0.1 * o['height']   # 半个肩宽
    torso = [g.add(o['shoulder_l'], (0, 0, 0.03 * o['height'])), g.add(o['shoulder_r'], (0, 0, 0.03 * o['height'])), o['chest'], o['hips'],
             g.add(o['hips'], g.scale(g.norm(g.sub(o['shoulder_l'], o['shoulder_r'])), hw)), g.add(o['hips'], g.scale(g.norm(g.sub(o['shoulder_r'], o['shoulder_l'])), hw))]
    out = []
    for b in (0.45, 0.7, 1.0, 1.4, 1.9):
        for side_out in (0.3, 0.45, 0.6, 0.8, 1.0, 1.2, 1.5, 1.9):
            for dz in (-0.05, 0.08, 0.2, 0.35, 0.5):
                z = (sh[2] + subj['face'][2]) / 2 + dz
                pos = g.add((sh[0], sh[1], z), g.add(g.scale(back, b), g.scale(s, side_out)))
                if angle:   # 过肩也认 angle：机器绕着主体水平转这么多度（正数往主体的左手边）
                    pos = g.add(subj['face'], rotz(g.sub(pos, subj['face']), angle))
                if elev:    # 和 elev：机器抬高到从这个角度往下看主体的脸
                    v = g.sub(pos, subj['face'])
                    hd = math.hypot(v[0], v[1])
                    pos = (pos[0], pos[1], subj['face'][2] + hd * math.tan(math.radians(max(-60.0, min(75.0, elev)))))
                d = g.length(g.sub(subj['face'], pos))
                lens = lens_fixed or max(35.0, min(70.0, 36.0 / aspect * d / max(fh, 0.1)))
                cam0 = Cam(pos, subj['face'], None, lens, 36.0, roll)
                po = cam0.project(head_c, W, H)
                if po is None:
                    continue
                tx = 2 / 3 if po[0] < W / 2 else 1 / 3       # 被拍的人放在离前景远的那条三分线上
                fpx = cam0.fpx(W)
                look = g.add(subj['face'], g.add(g.scale(cam0.r, -(tx - 0.5) * W * d / fpx), g.scale(cam0.u, -(0.5 - 0.4) * H * d / fpx)))   # 看的点放在脸下面一点，脸才落在画面上部四成高的地方
                cam = Cam(pos, look, None, lens, 36.0, roll)
                f = cam.project(subj['face'], W, H)
                if f is None:
                    continue
                pts = [cam.project(q, W, H) for q in ring + torso]
                pts = [q for q in pts if q is not None]
                if not pts:
                    continue
                x0, x1 = max(0.0, min(q[0] for q in pts)), min(float(W), max(q[0] for q in pts))
                y0, y1 = max(0.0, min(q[1] for q in pts)), min(float(H), max(q[1] for q in pts))
                area = block_area(cam, o['blocks'], W, H) if o.get('blocks') else max(0.0, x1 - x0) * max(0.0, y1 - y0) / (W * H)   # 前景（方块头加肩背）实打实占画面多大
                hp = cam.project(head_c, W, H)
                r_px = fpx * head_r / max(hp[2], 0.05) if hp else 0
                on_face = hp is not None and math.hypot(f[0] - hp[0], f[1] - hp[1]) < r_px * 1.6
                tp = [q for q in (cam.project(t_, W, H) for t_ in torso) if q is not None]
                on_body = bool(tp) and min(q[0] for q in tp) - 4 <= f[0] <= max(q[0] for q in tp) + 4 and f[1] >= min(q[1] for q in tp) - 4
                head_in = hp is not None and -r_px < hp[0] < W + r_px and -r_px < hp[1] < H + r_px
                if hp is not None and r_px > 0:   # 前景的头只露一小角（切在画面边上看不出是什么）最糟：要么大半在画里，要么整个出去
                    vis = (max(0.0, min(W, hp[0] + r_px) - max(0.0, hp[0] - r_px)) * max(0.0, min(H, hp[1] + r_px) - max(0.0, hp[1] - r_px))) / (4 * r_px * r_px)
                else:
                    vis = 0.0
                sliver = 0.05 < vis < 0.45
                score = (abs(area - 0.06) * 8 + (max(0.0, area - 0.09) * 40) + (0 if head_in else 3.0) + (4.0 if sliver else 0.0)
                         + (8 if on_face or on_body else 0) + (0 if 0 < f[0] < W and 0 < f[1] < H else 20)
                         + abs(lens - 50) / 60 + abs(dz - 0.08) / 2
                         + (0 if hp is None else abs(hp[0] / W - (0.9 if tx < 0.5 else 0.1)) * 6)   # 前景的头贴到另一侧的画边上（大约一半在画里），不跑到画面中间
                         + max(0.0, r_px / max(fpx * 0.075 * subj['height'] / max(f[2], 0.05), 1e-6) - 1.3) * 4)   # 前景的头不比被拍的人的头大太多（顶多大三成）
                out.append((score, {'pos': pos, 'look_at': look, 'lens': round(lens, 1), 'roll': roll}))
    out.sort(key=lambda x: x[0])
    if not out:   # 极端情况（两人贴在一起）：退回老办法，从陪体身后一米三往外让六成
        pos = g.add((sh[0], sh[1], (sh[2] + subj['face'][2]) / 2 + 0.06), g.add(g.scale(back, 1.3), g.scale(s, 0.6)))
        return [{'pos': pos, 'look_at': subj['face'], 'lens': lens_fixed or 50.0, 'roll': roll}]
    return [c for _, c in out]


def frame(rig, subj, others, aspect, opts):
    """算一个机位：回 {'pos','look_at','lens','roll'}。subj 是主体（身上的点），others 是陪体列表。"""
    lens = float(opts.get('lens') or rig.get('lens') or 35)
    if opts.get('lens_scale') and not opts.get('lens'):
        lens = max(12.0, lens * float(opts['lens_scale']))   # 屋里放不下就换广一点的镜头、机器拉近
    two = is_group(rig, others, opts)
    sensor = 36.0
    roll = float(opts.get('roll', rig.get('roll', 0)) or 0)
    elev = float(opts.get('elev', rig.get('elev', 0)) or 0)
    angle = float(opts.get('angle', rig.get('angle', 0)) or 0)
    size = opts.get('size') or rig.get('size') or '中景'
    k = SIZES.get(size, 0.62)
    hf, vf = fovs(lens, sensor, aspect)
    side = opts.get('side')

    if rig.get('pov'):
        tgt = others[0]['face'] if others else g.add(subj['face'], g.scale(subj['forward'], 3))
        f = flat(subj['forward'])
        pos = g.add(subj['face'], g.add(g.scale(f, 0.12), (0, 0, 0.02)))
        return {'pos': pos, 'look_at': tgt, 'lens': lens, 'roll': roll}

    if rig.get('over') and others:
        cands = ots_candidates(subj, others[0], side_vec(subj, others[0], side), aspect, k, angle, elev,
                               float(opts['lens']) if opts.get('lens') else None, roll)
        return cands[min(int(opts.get('rank') or 0), len(cands) - 1)]

    group = [subj] + list(others) if two else [subj]
    hmax = max(p['height'] for p in group)
    top = max(p['top'][2] for p in group)
    feet = min(p['feet'][2] for p in group)
    fh = k * hmax
    if k <= SIZES['特写'] and not two:
        cz = subj['face'][2] - 0.02 * hmax
    else:
        cz = max(top + 0.12 * fh - fh / 2, feet + 0.45 * hmax if k >= 1.3 else -1e9)   # 头顶上留一成多的空
    cx = sum(p['face'][0] for p in group) / len(group)
    cy = sum(p['face'][1] for p in group) / len(group)
    target = (cx, cy, cz)
    if two and len(group) == 2:
        base = side_vec(group[0], group[1], side)
    elif two:
        base = (0.0, -1.0, 0.0) if side not in ('另一侧', '反', 'flip') else (0.0, 1.0, 0.0)
    else:
        base = flat(subj['forward'])
        if not others and side in ('另一侧', '反', 'flip', '右'):
            angle = -angle
        if others and angle:
            s = side_vec(subj, others[0], side)
            if abs(g.dot(base, s)) > 0.9:   # 并排朝同一边（车里）：机器往对方那边偏，拍到转向对方的脸，不拍后脑勺
                s = flat(g.sub(others[0]['face'], subj['face']))
                if side in ('另一侧', '反', 'flip', '右'):
                    s = g.scale(s, -1)
            if g.dot(rotz(base, angle), s) < g.dot(rotz(base, -angle), s):
                angle = -angle
    hdir = rotz(base, angle)
    e = math.radians(max(-80.0, min(89.0, elev)))
    dir3 = g.norm((hdir[0] * math.cos(e), hdir[1] * math.cos(e), math.sin(e)))
    d = fh / 2 / math.tan(vf / 2)
    if two:
        right = g.norm(g.cross(g.scale(dir3, -1), (0, 0, 1)))
        xs = [g.dot(g.sub(p['face'], target), right) for p in group]
        zs = [g.dot(g.sub(p['face'], target), g.scale(dir3, -1)) for p in group]
        span = (max(xs) - min(xs)) + 0.8
        d = max(d, span * 1.12 / 2 / math.tan(hf / 2)) + (max(zs) - min(zs)) / 2
    if two and size == '全景':
        # 按两人当前姿势的实际外框取景。坐姿比站姿矮，脚尖又比头更靠近镜头。
        points = [v for p in group for block in p['blocks'] for v in block]
        up = g.cross(dir3, right)
        ys = [g.dot(g.sub(v, target), up) for v in points]
        target = g.add(target, g.scale(up, (max(ys) + min(ys)) / 2))
        d = 0
        for pt in points:
            v = g.sub(pt, target)
            width = abs(g.dot(v, right)) / math.tan(hf / 2)
            height = abs(g.dot(v, up)) / math.tan(vf / 2)
            d = max(d, g.dot(v, dir3) + max(width, height) * 1.23)
    if elev > 60:
        d = max(d, (hmax * k) / 2 / math.tan(min(hf, vf) / 2))
    pos = g.add(target, g.scale(dir3, d))
    return {'pos': pos, 'look_at': target, 'lens': round(lens, 1), 'roll': roll}


# ---------- 运动预设变成绝对关键帧 ----------

def apply_move(cam, move, duration, follow_path=None):
    """cam 是起始机位，move 是 presets 里的一条，回 [{t, pos, look_at, lens}]。"""
    if move.get('id') == 'follow':
        if not follow_path:
            return []
        p0 = follow_path[0][1]
        out = []
        for t, p in follow_path:
            dlt = g.sub(p, p0)
            dlt = (dlt[0], dlt[1], 0)
            out.append({'t': round(t, 3), 'pos': rnd(g.add(cam['pos'], dlt)), 'look_at': rnd(g.add(cam['look_at'], dlt)), 'lens': cam['lens']})
        return out
    keys = move.get('keys') or []
    if len(keys) < 2:
        return []
    per = move.get('per') == 'dist'
    out = []
    for k in keys:
        pos, look, lens = cam['pos'], cam['look_at'], cam['lens']
        v = g.sub(pos, look)
        r = g.length(v) or 1.0
        if k.get('orbit') or k.get('rise'):
            az = math.atan2(v[1], v[0]) + math.radians(float(k.get('orbit') or 0))
            el = math.asin(max(-1.0, min(1.0, v[2] / r))) + math.radians(float(k.get('rise') or 0))
            el = max(math.radians(-80), min(math.radians(85), el))
            v = (r * math.cos(el) * math.cos(az), r * math.cos(el) * math.sin(az), r * math.sin(el))
            pos = g.add(look, v)
        f = g.norm(g.sub(look, pos))
        right = g.cross(f, (0, 0, 1))
        right = g.norm(right) if g.length(right) > 1e-6 else (1.0, 0.0, 0.0)
        up = g.cross(right, f)
        m = r if per else 1.0
        shift = g.add(g.scale(f, float(k.get('fwd') or 0) * m), g.add(g.scale(right, float(k.get('right') or 0) * m), g.scale(up, float(k.get('up') or 0) * m)))
        pos, look = g.add(pos, shift), g.add(look, shift)
        if k.get('pan') or k.get('tilt'):
            dv = g.sub(look, pos)
            dist = g.length(dv)
            az = math.atan2(dv[1], dv[0]) - math.radians(float(k.get('pan') or 0))
            el = math.asin(max(-1.0, min(1.0, dv[2] / dist))) + math.radians(float(k.get('tilt') or 0))
            look = g.add(pos, (dist * math.cos(el) * math.cos(az), dist * math.cos(el) * math.sin(az), dist * math.sin(el)))
        if k.get('zoom'):
            lens = lens * float(k['zoom'])
        out.append({'t': round(float(k.get('t') or 0) * duration, 3), 'pos': rnd(pos), 'look_at': rnd(look), 'lens': round(lens, 1)})
    return out


def rnd(v, n=3):
    return [round(float(x), n) for x in v]


# ---------- 看一镜：谁在画面哪儿、多大、被谁挡、镜头有没有扎进东西里 ----------

def boxes(doc, t, skip=(), style=None, xfs=None):
    """整场第 t 秒每个几何体的世界外框（挡不挡用）：[(名字, 最小角, 最大角)]。平面、灯、组不算。"""
    if xfs is None:
        xfs = sc.world_xf(doc, t)
    objs = sc.by_id(doc)
    out = []
    kids = {}
    if sc.draw_of(doc, style) != 'detail':
        for obj in objs.values():
            if obj.get('parent') and objs.get(obj['parent'], {}).get('silhouette') is not True:
                kids.setdefault(obj['parent'], []).append(obj['id'])
    for oid, (xf, st) in xfs.items():
        o = objs[oid]
        if oid in skip or o.get('cutaway') or o.get('kind') in ('plane', 'light', 'person'):
            continue
        if o.get('parent') in kids and objs.get(o['parent'], {}).get('kind') == 'group':
            continue
        if o.get('kind') == 'group':
            if oid in kids and o.get('preset') not in sc.DECOR:
                for base, (sx, sy, sz), _ in sc.group_blocks(doc, oid, xfs, objs, kids):
                    corners = [base.pt((x, y, z)) for x in (-sx / 2, sx / 2) for y in (-sy / 2, sy / 2) for z in (0, sz)]
                    out.append((o['name'], *g.bbox_of(corners)))
            continue
        sx, sy, sz = sc.num3(o.get('size'), (1, 1, 1))
        corners = [xf.pt((x, y, z)) for x in (-sx / 2, sx / 2) for y in (-sy / 2, sy / 2) for z in (0, sz)]
        lo, hi = g.bbox_of(corners)
        top = top_name(doc, o, objs)
        out.append((top, lo, hi))
    return out


def top_name(doc, o, objs=None):
    if objs is None:
        objs = sc.by_id(doc)
    seen = 0
    while o.get('parent') and o['parent'] in objs and seen < 32:
        o = objs[o['parent']]
        seen += 1
    return o.get('name') or o.get('id')


def ray_box(p, q, lo, hi):
    """线段 p→q 穿不穿过外框（不算两头 3% 以内）。"""
    t0, t1 = 0.03, 0.97
    for i in range(3):
        d = q[i] - p[i]
        if abs(d) < 1e-12:
            if p[i] < lo[i] or p[i] > hi[i]:
                return False
            continue
        a, b = (lo[i] - p[i]) / d, (hi[i] - p[i]) / d
        if a > b:
            a, b = b, a
        t0, t1 = max(t0, a), min(t1, b)
        if t0 > t1:
            return False
    return True


def ray_person(p, q, other):
    """线段 p→q 碰不碰到另一个人（当成一根竖着的圆柱）。"""
    r = 0.11 * other['height']
    c = other['hips']
    zlo, zhi = other['feet'][2], other['top'][2]
    for i in range(1, 20):
        t = i / 20
        x = (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t, p[2] + (q[2] - p[2]) * t)
        if zlo <= x[2] <= zhi and math.hypot(x[0] - c[0], x[1] - c[1]) < r:
            return True
    return False


def size_name(frac):
    """人在画面里占多高（身高 ÷ 画面高）换成景别说法。"""
    for name, k in sorted(SIZES.items(), key=lambda x: x[1]):
        if 1 / frac <= k * 1.25:
            return name
    return '远景'


def inspect(doc, shot, start, t_local, aspect, w=1280, style=None):
    """一镜第 t_local 秒的情况：一段话和给越轴检查用的左右次序。"""
    from .render import Cam
    h = int(round(w / aspect))
    c = sc.camera_at(doc, shot, t_local)
    cam = Cam(c['pos'], c['look_at'], c.get('rot'), c['lens'], c.get('sensor', 36), c.get('roll', 0))
    t = start + t_local
    xfs = sc.world_xf(doc, t)
    ppl = people_at(doc, t, xfs)
    bxs = boxes(doc, t, style=style, xfs=xfs)
    notes, order, issues = [], {}, []
    fr_ = shot.get('framing') if isinstance(shot.get('framing'), dict) else {}
    over = fr_.get('rig') == '过肩' or any(isinstance(c_, dict) and c_.get('id') == shot.get('camera') and c_.get('preset') == '过肩' for c_ in doc.get('cameras') or [])
    fg = {str(n) for n in (fr_.get('with') or [])} if over else set()   # 过肩镜头的前景：本来就只露半个头和肩，切头不报
    for name, lo, hi in bxs:
        if all(lo[i] - 0.02 <= cam.pos[i] <= hi[i] + 0.02 for i in range(3)):
            notes.append(f'镜头扎在「{name}」里面了')
            issues.append(f'镜头扎在「{name}」里面了')
    for name, p in ppl.items():
        if math.dist(cam.pos[:2], p['feet'][:2]) < 0.23 and p['feet'][2] <= cam.pos[2] <= p['top'][2]:
            issues.append(f'机位和{name}的身体重叠')
        if fr_.get('rig') in ('近景', '斜侧近景', '特写') and len(fr_.get('on') or []) == 1 and name not in fr_['on']:
            if block_area(cam, p['blocks'][:2], w, h) > 0.04:
                issues.append(f'单人镜里还拍到{name}的头或上身，请核对画边')
        if name in fg and p.get('blocks') and block_area(cam, p['blocks'], w, h) < 0.02:
            issues.append(f'过肩前景的{name}不到画面的百分之二')
        face = cam.project(p['face'], w, h)
        top = cam.project(p['top'], w, h)
        if face is None or not (-0.02 * w <= face[0] <= 1.02 * w and -0.05 * h <= face[1] <= 1.05 * h):
            chest = cam.project(p['chest'], w, h)
            if chest and 0 <= chest[0] <= w and 0 <= chest[1] <= h:
                away = g.dot(flat(g.sub(cam.pos, p['face'])), flat(p['gaze'])) < -0.4
                if away:   # 背对镜头的陪体（过肩镜头的前景）本来就看不到脸
                    notes.append(f'{name}背对镜头在前景')
                else:
                    notes.append(f'{name}的脸出画了，只拍到身子')
                    issues.append(f'{name}的脸出画了')
                order[name] = chest[0] / w
            continue
        order[name] = face[0] / w
        third = '左' if face[0] < w / 3 else ('右' if face[0] > 2 * w / 3 else '中')
        # 景别由人物所在深度能容纳的画幅决定，不因坐下或弯腰而变远。
        frac = cam.fpx(w) * p['height'] / (h * max(face[2], 0.05))
        cut = []
        bits = [f'{name}在画面{third}']
        if frac:
            bits.append(f'约{size_name(frac)}')
            if frac < 0.08:
                bits.append('人太小看不清（不到画面高度的一成）')
                issues.append(f'{name}太小看不清')
        to_cam = flat(g.sub(cam.pos, p['face']))
        ang = math.degrees(math.acos(max(-1.0, min(1.0, g.dot(to_cam, flat(p['gaze']))))))
        bits.append('正脸' if ang < 30 else ('斜侧' if ang < 70 else ('侧脸' if ang < 115 else '背对镜头')))
        if top and top[1] < -0.02 * h and ang < 115 and face[1] > 0 and name not in fg:
            cut.append('头顶切了')
            issues.append(f'{name}头顶切了')
        elif top and top[1] < 0.012 * h and ang < 115 and face[1] > 0 and name not in fg:
            cut.append('头顶贴着画框上沿')
            issues.append(f'{name}头顶贴着画框上沿')
        r_px = cam.fpx(w) * 0.075 * p['height'] / max(face[2], 0.05)   # 头在画面里的半径
        if over and name in (fr_.get('on') or []) and 2 * r_px > 0.45 * h:
            issues.append(f'{name}的头占了将近半幅画高，过肩镜太紧')
        hc = cam.project(g.sub(p['face'], g.scale(p['gaze'], 0.02 * p['height'])), w, h) or face
        out_l, out_r = r_px - hc[0], hc[0] + r_px - w
        if ang < 115 and name not in fg and max(out_l, out_r) > 0.12 * 2 * r_px and r_px > 0.02 * w:   # 朝镜头的人头出边一成多就报；背对镜头的前景（过肩）本来就贴着画边，不报
            edge = '左' if out_l > out_r else '右'
            cut.append(f'头被画框{edge}边切掉一块')
            issues.append(f'{name}的头被画框{edge}边切掉一块')
        blocked = [nm for nm, lo, hi in bxs if ray_box(cam.pos, p['face'], lo, hi)]
        blocked += [nm for nm, q in ppl.items() if nm != name and ray_person(cam.pos, p['face'], q)
                    and g.length(g.sub(q['hips'], cam.pos)) < g.length(g.sub(p['hips'], cam.pos))]
        if blocked:
            bits.append(f'脸被{"、".join(dict.fromkeys(blocked))}挡住')
            if ang < 115:   # 背对镜头的陪体（过肩）被挡不算事
                issues.append(f'{name}的脸被{"、".join(dict.fromkeys(blocked))}挡住')
        notes.append('，'.join(bits + cut))
    for subject in fr_.get('on') or []:
        if subject not in order:
            issues.append(f'主角{subject}不在画面里')
    if ppl and not order:
        notes.append('画面里一个人都没有')
        issues.append('画面里一个人都没有')
    return '；'.join(notes) or '画面里没有人', order, issues


def axis_jumps(orders):
    """相邻两镜都拍到的两个人，左右次序反了就是越轴。"""
    out = []
    for i in range(1, len(orders)):
        a, b = orders[i - 1], orders[i]
        both = [n for n in a if n in b]
        for x in range(len(both)):
            for y in range(x + 1, len(both)):
                p, q = both[x], both[y]
                if (a[p] - a[q]) * (b[p] - b[q]) < 0 and abs(a[p] - a[q]) > 0.08 and abs(b[p] - b[q]) > 0.08:
                    out.append((i, p, q))
    return out


def blockers(doc, t, cam_pos, subject, ppl=None, bxs=None, skip=(), chest=False):
    """从机位看主体的脸（chest=True 时连胸口一起看），中间隔着什么（东西的名字、别的人），镜头扎在什么里面。"""
    ppl = people_at(doc, t) if ppl is None else ppl
    bxs = boxes(doc, t) if bxs is None else bxs
    hit = []
    me = ppl[subject]
    chin = (me['face'][0], me['face'][1], me['face'][2] - 0.06 * me['height'])
    for pt in ((me['face'], chin, me['chest']) if chest else (me['face'], chin)):   # 脸看整张，连下巴，半张脸露在显示器上面不算看得清
        hit += [nm for nm, lo, hi in bxs if ray_box(cam_pos, pt, lo, hi)]
        hit += [nm for nm, q in ppl.items() if nm != subject and nm not in skip and ray_person(cam_pos, pt, q)]
    inside = [nm for nm, lo, hi in bxs if all(lo[i] - 0.05 <= cam_pos[i] <= hi[i] + 0.05 for i in range(3))]
    inside += [nm for nm, q in ppl.items() if nm != subject and math.hypot(cam_pos[0] - q['hips'][0], cam_pos[1] - q['hips'][1]) < 0.55
               and q['feet'][2] - 0.1 <= cam_pos[2] <= q['top'][2] + 0.25]   # 镜头贴在别人身上、脑袋后面
    return list(dict.fromkeys(hit + inside))


def frame_clear(doc, t, rig, subj_name, others_names, aspect, opts):
    """先照预设算机位；脸被挡住或镜头扎进东西里，就绕着主体换几个角度、抬高一点再试，挑第一个看得清的。
    回 (机位, 原来挡着的, 还挡着的)。"""
    xfs = sc.world_xf(doc, t)
    ppl = people_at(doc, t, xfs)
    bxs = boxes(doc, t, xfs=xfs)
    subj = ppl[subj_name]
    others = [ppl[n] for n in others_names]
    skip = set(others_names[:1]) if rig.get('over') else set()
    subjects = [subj_name]
    if is_group(rig, others, opts):
        subjects.extend(dict.fromkeys(others_names))

    def blocked(c, chest=False):
        hits = []
        for name in subjects:
            hits.extend(blockers(doc, t, c['pos'], name, ppl, bxs, skip, chest))
        return list(dict.fromkeys(hits))

    cam = frame(rig, subj, others, aspect, opts)
    first = blocked(cam)
    if rig.get('pov') or not blocked(cam, chest=True):
        return cam, first, first
    base_angle = float(opts.get('angle', rig.get('angle', 0)) or 0)
    base_elev = float(opts.get('elev', rig.get('elev', 0)) or 0)
    if rig.get('over'):   # 过肩：机器离陪体近一点、往外让一点、抬高一点，不换边（换边就越轴了）
        tries = [dict(rank=i) for i in range(1, 30)]   # 按构图好坏排好的候选，一个个试，挑第一个不被别的东西挡住的
    else:
        combos = [(da, de, ls) for ls in (1, 0.75, 0.55) for de in (0, 12, 25) for da in (0, 20, -20, 40, -40, 60, -60, 90, -90)]
        combos.sort(key=lambda x: abs(x[0]) / 20 + x[1] / 12 + (1 - x[2]) * 3)   # 改得越少越先试：略抬高看过前面的人头，比绕到侧面拍成侧脸好
        tries = [dict(angle=base_angle + da, elev=base_elev + de, lens_scale=ls) for da, de, ls in combos][1:]
    face_ok = None
    for t_ in tries:   # 先找脸和胸口都看得清的（不被桌上的显示器、椅背挡掉半个人）
        o = dict(opts, **t_)
        c = frame(rig, subj, others, aspect, o)
        if not blocked(c, chest=True):
            return c, first, []
        if face_ok is None and not blocked(c):
            face_ok = c
    if not first:
        return cam, first, first        # 原来的脸就看得清，只是胸口被挡一点，不换
    if face_ok is not None:
        return face_ok, first, []
    return cam, first, first

