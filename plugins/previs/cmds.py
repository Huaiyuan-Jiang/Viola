"""改场景的命令：new、add、shot、walk、set、del、undo、do。每条都是「读最新的、改、整份写回」，回话说清改了什么、下一步能干什么。"""
import copy
import json
import math
import re
import shlex
from pathlib import Path

from . import framing as fr
from . import geom as g
from . import presets as pr
from . import scene as sc
from .scene import Bad

SHAPES = {'方块': 'box', '盒子': 'box', '长方体': 'box', 'box': 'box', '圆柱': 'cylinder', 'cylinder': 'cylinder', '球': 'sphere', 'sphere': 'sphere',
          '圆锥': 'cone', 'cone': 'cone', '平面': 'plane', '地面': 'plane', 'plane': 'plane',
          '台阶': 'stairs', '楼梯': 'stairs', 'stairs': 'stairs', '斜坡': 'ramp', 'ramp': 'ramp', '门洞': 'arch', 'arch': 'arch',
          '圆环': 'torus', 'torus': 'torus', '半圆柱': 'halfcyl', 'halfcyl': 'halfcyl'}
MODEL_WORDS = ('模型', 'model', '导入')
PERSON_WORDS = ('人', '小人', '角色', 'person')
LIGHT_WORDS = ('灯', '光', 'light')
PALETTE = ['#c8784f', '#4f7fa8', '#7aa35a', '#a35a8c', '#c9a43c', '#5aa3a0', '#8c6a4f', '#6a6ac8']
SIDES = {'左': (-1, 0), '右': (1, 0), '前': (0, -1), '后': (0, 1)}


# ---------- 参数 ----------

def parse(args, flags=()):
    """--键 值 和 键=值 都收；回 (位置参数, {键: 值})。"""
    pos, opts = [], {}
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith('--') and len(a) > 2:
            key = a[2:]
            if '=' in key:
                key, val = key.split('=', 1)
                opts[key] = val
            elif key in flags:
                opts[key] = True
            elif i + 1 < len(args):
                opts[key] = args[i + 1]
                i += 1
            else:
                raise Bad(f'--{key} 后面要跟一个值。')
        else:
            pos.append(a)
        i += 1
    return pos, opts


def nums(text, n=None, what='坐标'):
    try:
        vals = [float(x) for x in re.split(r'[,，\s]+', str(text).strip()) if x != '']
    except ValueError:
        raise Bad(f'{what}要写成用逗号隔开的数，比如 1.5,-2（米）。你写的是 {text!r}。')
    if not vals or (n and len(vals) not in (n if isinstance(n, tuple) else (n,))) or not all(math.isfinite(v) and abs(v) <= 10000 for v in vals):
        raise Bad(f'{what}写错了：{text!r}。写成 x,y 或 x,y,z，单位米。')
    return vals


def num(text, what, lo=None, hi=None):
    try:
        v = float(str(text).rstrip('秒s米m度°'))
    except ValueError:
        raise Bad(f'{what}要写一个数，你写的是 {text!r}。')
    if not math.isfinite(v) or (lo is not None and v < lo) or (hi is not None and v > hi):
        raise Bad(f'{what}要在 {lo} 到 {hi} 之间，你写的是 {text!r}。')
    return v


def color_of(text):
    s = str(text).strip()
    if re.fullmatch(r'#?[0-9a-fA-F]{6}', s):
        return '#' + s.lstrip('#').lower()
    named = {'红': '#c0504d', '蓝': '#4f7fa8', '绿': '#7aa35a', '黄': '#d6b33c', '白': '#eeeeee', '黑': '#333333', '灰': '#8c8c8c',
             '橙': '#d9853b', '紫': '#8c5aa3', '粉': '#e39ab0', '棕': '#8c6a4f'}
    if s.rstrip('色') in named:
        return named[s.rstrip('色')]
    raise Bad(f'颜色写成 #rrggbb 或者 红、蓝、绿、黄、白、黑、灰、橙、紫、粉、棕。你写的是 {text!r}。')


# ---------- 位置和朝向 ----------

def world_box(doc, o, t=0.0):
    """一样东西（连同它的子物体）在世界里的外框。人按身高和 0.5 米见方算。"""
    xfs = sc.world_xf(doc, t)
    ids = {o['id']}
    changed = True
    while changed:
        changed = False
        for x in doc['objects']:
            if x.get('parent') in ids and x['id'] not in ids:
                ids.add(x['id'])
                changed = True
    pts = []
    objects = sc.by_id(doc)
    for oid in ids:
        if oid not in xfs:
            continue
        xf, st = xfs[oid]
        x = objects[oid]
        if x.get('kind') == 'person':
            h = g.height(x)
            xf = g.body_xf(x, xf)
            pts += [xf.pt((dx, dy, dz)) for dx in (-0.25, 0.25) for dy in (-0.25, 0.25) for dz in (0, h)]
        elif x.get('kind') in ('group', 'light'):
            pts.append(xf.o)
        else:
            sx, sy, sz = sc.num3(x.get('size'), (1, 1, 1))
            pts += [xf.pt((a, b, c)) for a in (-sx / 2, sx / 2) for b in (-sy / 2, sy / 2) for c in (0, sz)]
    if not pts:
        p = sc.num3(o.get('pos'))
        return p, p
    return g.bbox_of(pts)


def front_of(doc, o):
    """一样东西的正面朝哪（水平单位向量）：人、家具组、门窗都按自己的 +Y 算。"""
    xfs = sc.world_xf(doc, 0.0)
    if o['id'] in xfs:
        f = xfs[o['id']][0].vec((0, 1, 0))
        f = g.norm((f[0], f[1], 0))
        if f != (0.0, 0.0, 0.0):
            return f
    return (0.0, 1.0, 0.0)


def ids_of(doc, oid):
    ids = {oid}
    changed = True
    while changed:
        changed = False
        for x in doc['objects']:
            if x.get('parent') in ids and x['id'] not in ids:
                ids.add(x['id'])
                changed = True
    return ids


def near_spot(doc, other, side, gap, half, skip=()):
    """挨着一样东西找一块空地。方向这样算：
    - 一般的东西：从正面看场景，左是画面左（-X），右是画面右（+X），前是离镜头近的一边（-Y），后是往里（+Y）。
    - 挨着人：前、后按他脸朝的方向（站在他前面就是站在他脸对着的地方），左、右照旧是画面左右。
    - 挨着贴墙的东西（门、窗、黑板、挂墙的屏幕）：四个方向都按它自己的正面算，前面就是屋里那侧，左、右是站在屋里看着它时的左右。
    按自己占地的一半让开，撞到墙或家具就往外、往两边挪，找第一块空的。回 (x, y, 朝向它的 rot z, 说明)。"""
    lo, hi = world_box(doc, other)
    c = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2)
    f = front_of(doc, other)
    look = (-f[0], -f[1])                  # 站在它正面的人看它的方向
    own = {'前': f, '后': (-f[0], -f[1], 0), '左': (-look[1], look[0], 0), '右': (look[1], -look[0], 0)}
    world = {'前': (0.0, -1.0, 0), '后': (0.0, 1.0, 0), '左': (-1.0, 0.0, 0), '右': (1.0, 0.0, 0)}
    if against_wall(doc, other, f, lo, hi):
        d = own[side]
    elif other.get('kind') == 'person' and side in ('前', '后'):
        d = own[side]
    else:
        d = world[side]
    corners = [(x, y) for x in (lo[0], hi[0]) for y in (lo[1], hi[1])]
    reach = max((x - c[0]) * d[0] + (y - c[1]) * d[1] for x, y in corners)
    skip_ids = set(skip) | ids_of(doc, other['id'])
    names = {o['id']: o for o in doc['objects']}
    obstacles = []
    xfs = sc.world_xf(doc, 0.0)
    for oid, (xf, st) in xfs.items():
        o = names[oid]
        if oid in skip_ids or o.get('kind') in ('plane', 'light', 'group', 'person'):
            continue
        sx, sy, sz = sc.num3(o.get('size'), (1, 1, 1))
        pts = [xf.pt((a, b, z)) for a in (-sx / 2, sx / 2) for b in (-sy / 2, sy / 2) for z in (0, sz)]
        olo, ohi = g.bbox_of(pts)
        if ohi[2] > 0.05 and olo[2] < 1.8:
            obstacles.append((olo, ohi))
    for o in doc['objects']:
        if o.get('kind') == 'person' and o['id'] not in skip_ids and o['id'] in xfs:
            pp = xfs[o['id']][0].o
            obstacles.append(((pp[0] - 0.22, pp[1] - 0.22, 0), (pp[0] + 0.22, pp[1] + 0.22, 1.8)))

    def free(x, y):
        return all(not (olo[0] < x + half and x - half < ohi[0] and olo[1] < y + half and y - half < ohi[1]) for olo, ohi in obstacles)
    lat = (-d[1], d[0])
    base = reach + gap + half
    for extra in [i * 0.1 for i in range(0, 21)]:
        for off in (0.0, 0.3, -0.3, 0.6, -0.6):
            x = c[0] + d[0] * (base + extra) + lat[0] * off
            y = c[1] + d[1] * (base + extra) + lat[1] * off
            if free(x, y):
                yaw = yaw_towards((x, y), c)
                note = '' if extra == 0 and off == 0 else f'（正对着那块地方被挡着，往外让了 {extra:.1f} 米、往旁边让了 {abs(off):.1f} 米）'
                return round(x, 3), round(y, 3), yaw, note
    x, y = c[0] + d[0] * base, c[1] + d[1] * base
    return round(x, 3), round(y, 3), yaw_towards((x, y), c), '（附近两米内都被墙或家具占着，先放在这儿，看一眼再挪）'


def against_wall(doc, o, f, lo, hi):
    """它的背后 0.35 米以内是不是一堵墙（高过 1.8 米的方块），也就是门、窗、黑板这类贴墙的东西。"""
    if o.get('kind') == 'person':
        return False
    c = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2)
    back = max((x - c[0]) * -f[0] + (y - c[1]) * -f[1] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]))
    probe = (c[0] - f[0] * (back + 0.2), c[1] - f[1] * (back + 0.2), 1.0)
    mine = ids_of(doc, o['id'])
    xfs = sc.world_xf(doc, 0.0)
    for x in doc['objects']:
        if x['id'] in mine or x.get('kind') != 'box' or x['id'] not in xfs:
            continue
        sx, sy, sz = sc.num3(x.get('size'), (1, 1, 1))
        if sz < 1.8:
            continue
        xf = xfs[x['id']][0]
        blo, bhi = g.bbox_of([xf.pt((a, b, z)) for a in (-sx / 2, sx / 2) for b in (-sy / 2, sy / 2) for z in (0, sz)])
        if all(blo[i] - 0.2 <= probe[i] <= bhi[i] + 0.2 for i in range(3)):
            return True
    return False


def place_at(doc, opts, half=0.25, me=None, skip=()):
    """--at x,y[,z] / --at 东西 / --near 东西 --side 前|后|左|右 --gap 米。回 (x, y, z)；--near 时另把朝向和说明记在 opts 里。"""
    if opts.get('near'):
        other = sc.find(doc, opts['near'])
        if other is me:
            raise Bad('--near 写的是它自己。')
        side = str(opts.get('side') or '前').strip('边面方')
        if side not in SIDES:
            raise Bad('--side 写 前、后、左、右 之一：一般从正面看，左右是画面左右，前是离镜头近的一边；挨着人时前后按他脸朝的方向；挨着门、窗、黑板这类贴墙的东西，前面就是屋里那侧。')
        person = me is None or (isinstance(me, dict) and me.get('kind') == 'person')
        gap = num(opts['gap'], '--gap', -1, 50) if opts.get('gap') not in (None, '') else (0.35 if person else 0.05)   # 人和东西隔开说话的距离，家具挨着放
        x, y, yaw, note = near_spot(doc, other, side, gap, half, skip)
        opts['_near_yaw'], opts['_near_note'] = yaw, note
        return (x, y, 0.0)
    at = opts.get('at')
    if at is None:
        return None
    if re.fullmatch(r'[-+0-9.,，\s]+', str(at)):
        v = nums(at, (2, 3))
        return (v[0], v[1], v[2] if len(v) > 2 else 0.0)
    other = sc.find(doc, at)
    if other is me:
        raise Bad('--at 写的是它自己。')
    lo, hi = world_box(doc, other)
    return (round((lo[0] + hi[0]) / 2, 3), round((lo[1] + hi[1]) / 2, 3), 0.0)


def yaw_towards(src, dst):
    dx, dy = dst[0] - src[0], dst[1] - src[1]
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return None
    return round(math.degrees(math.atan2(-dx, dy)), 2)


FACE_WORDS = {'镜头': (0, -1), '观众': (0, -1), '前': (0, -1), '正面': (0, -1), '后': (0, 1), '里': (0, 1), '左': (-1, 0), '右': (1, 0)}


def face_yaw(doc, pos, spec, me=None):
    """--face 乙 / 镜头 / 左 / x,y：回 rot 的 Z（0 面朝 +Y，逆时针为正）。"""
    s = str(spec).strip()
    if s in FACE_WORDS:
        d = FACE_WORDS[s]
        return round(math.degrees(math.atan2(-d[0], d[1])), 2)
    if re.fullmatch(r'[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)', s):
        return num(s, '--face', -360, 360)
    if re.fullmatch(r'[-+0-9.,，\s]+', s):
        v = nums(s, (2, 3), '--face 的点')
        y = yaw_towards(pos, v)
        if y is None:
            raise Bad('--face 的点就在它自己脚下，换一个点。')
        return y
    other = sc.find(doc, s)
    if other is me:
        raise Bad('不能面朝自己。')
    lo, hi = world_box(doc, other)
    y = yaw_towards(pos, ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2))
    if y is None:
        raise Bad(f'它和「{other["name"]}」在同一个位置，先挪开再定朝向。')
    return y


def head_towards(doc, o, target, at=0):
    """人转头看某人或某处：算出头相对身子左右转多少度（最多 80 度）、上下点多少（最多 30 度），不歪头。"""
    xfs = sc.world_xf(doc, at)
    me = g.body_points(o, xfs[o['id']][0]) if o['id'] in xfs else None
    if me is None:
        raise Bad('这个人现在是藏着的，没法转头。')
    t = str(target).strip()
    if t in ('前', '前面', '正前'):
        return [0.0, 0.0, 0.0]
    if t in ('镜头', '观众'):
        pt = g.add(me['face'], (0, -5, 0))
    elif re.fullmatch(r'[-+0-9.,，\s]+', t):
        v = nums(t, (2, 3), 'look')
        pt = (v[0], v[1], v[2] if len(v) > 2 else me['face'][2])
    else:
        other = sc.find(doc, t)
        if other.get('kind') == 'person' and other['id'] in xfs:
            pt = g.body_points(other, xfs[other['id']][0])['face']
        else:
            lo, hi = world_box(doc, other)
            pt = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (lo[2] + hi[2]) / 2)
    d = g.sub(pt, me['face'])
    f = me['forward']
    left = (-f[1], f[0], 0.0)
    yaw = math.degrees(math.atan2(g.dot(d, left), g.dot(d, f)))
    pitch = math.degrees(math.atan2(d[2], math.hypot(d[0], d[1])))
    return [round(max(-30.0, min(30.0, pitch)), 1), 0.0, round(max(-80.0, min(80.0, yaw)), 1)]


def seat_of(doc, name, me=None, ignore=None):
    """--sit 椅子：找这件家具上空着的座位。回 (座位世界坐标, 朝向)。"""
    cands = [o for o in doc['objects'] if o.get('kind') == 'group' and o.get('seats')]
    number = None
    match = re.fullmatch(r'(.+)#([0-9]{1,4})', name)
    if match and not any(o['name'] == name for o in cands):
        name, number = match[1], int(match[2])
    exact = [o for o in cands if o['name'] == name or o['id'] == name]
    pool = exact or [o for o in cands if str(o.get('preset')) == name or o['name'].startswith(name)]
    if not pool:
        seats = '、'.join(o['name'] for o in cands[:20])
        raise Bad(f'没有能坐的「{name}」。' + (f'能坐的有：{seats}。' if seats else '场景里还没有椅子、沙发、长椅、床，先 add 一个。'))
    xfs = sc.world_xf(doc, 0)
    if number is not None and not any(1 <= number <= len(o['seats']) for o in pool):
        raise Bad(f'「{name}」没有第 {number} 个座位。座位从 1 开始数。')
    taken = [xfs[o['id']][0].o for o in doc['objects'] if o.get('kind') == 'person'
             and o is not me and o is not ignore and o['id'] in xfs]
    for grp in pool:
        if grp['id'] not in xfs:
            continue
        xf = xfs[grp['id']][0]
        for index, s in enumerate(grp['seats'], 1):
            if number is not None and index != number:
                continue
            p = xf.pt(sc.num3(s))
            if all(math.hypot(p[0] - q[0], p[1] - q[1]) > 0.3 for q in taken):
                fwd = xf.vec((0, 1, 0))
                return p, round(math.degrees(math.atan2(-fwd[0], fwd[1])), 2), grp['name']
    if number is not None:
        raise Bad(f'「{name}」的第 {number} 个座位已被占用或不可见。请换一个座位。')
    raise Bad(f'「{name}」上的座位都坐满了。再 add 一把椅子，或者 --sit 别的。')


def sit_pos(person, seat):
    """坐到座位上：屁股落在座面上，原点在屁股正下方；脚离地不到 10 厘米就踩地。"""
    h = g.height(person)
    up, _ = g.lift(person.get('joints'), h)
    z = seat[2] + 0.065 * h - (0.53 * h + up)
    if abs(z) < 0.1:
        z = 0.0
    return (round(seat[0], 3), round(seat[1], 3), round(z, 3))


# ---------- 预设套进场景 ----------

def add_objects(doc, objs, pos=(0, 0, 0), rot_z=0.0, name=None, parent=None):
    """把一组预设物体（id 用 p1、p2……）重新编号放进场景，回最上层的那些。"""
    room_for(doc, len(objs))
    remap = {}
    for o in objs:
        remap[o['id']] = sc.new_id(doc)
        doc['objects'].append({'id': remap[o['id']], 'name': '_'})   # 占号
    doc['objects'] = [o for o in doc['objects'] if o.get('name') != '_' or o['id'] not in remap.values()]
    tops = []
    for o in objs:
        n = copy.deepcopy(o)
        n['id'] = remap[o['id']]
        if o.get('parent'):
            n['parent'] = remap.get(o['parent'])
            n['name'] = n.get('name') or n['id']
        else:
            n.pop('parent', None)
            if parent:
                n['parent'] = parent
            n['name'] = sc.unique_name(doc, name or n.get('name') or n['id'])
            p = sc.num3(n.get('pos'))
            r = sc.num3(n.get('rot'))
            if pos != (0, 0, 0) or rot_z:
                rp = g.app(g.rz(rot_z), p)
                n['pos'] = fr.rnd(g.add(rp, pos))
                n['rot'] = [r[0], r[1], round(r[2] + rot_z, 2)]
            tops.append(n)
        doc['objects'].append(n)
    return tops


def new_scene(doc, preset, cast_names=None):
    """布景或成套。回给成员看的话。cast_names 给成套里的人按顺序改名。"""
    found = pr.find_any(preset, ('setups', 'scenes'))
    if found[0] == 'scenes':
        sc_ = found[1]
        doc['world'] = dict(sc.WORLD, **(sc_['scene'].get('world') or {}))
        add_objects(doc, sc_['scene']['objects'])
        return f'布景「{sc_["name"]}」：{sc_["about"]}。', None
    st = copy.deepcopy(found[1])
    if cast_names:
        if len(cast_names) != len(st['cast']) or len(set(cast_names)) != len(cast_names):
            raise Bad(f'成套「{st["name"]}」有 {len(st["cast"])} 个人，--cast 要写 {len(st["cast"])} 个不重复的名字，用逗号隔开。')
        rename = {c['name']: n for c, n in zip(st['cast'], cast_names)}
        for c in st['cast']:
            c['name'] = rename[c['name']]
            if isinstance(c.get('face'), str) and c['face'] in rename:
                c['face'] = rename[c['face']]
    base = pr.find('scenes', st['scene'])
    doc['world'] = dict(sc.WORLD, **(base['scene'].get('world') or {}))
    add_objects(doc, base['scene']['objects'])
    for n, c in enumerate(st['cast']):
        opts = {'color': c.get('color') or PALETTE[n % len(PALETTE)], 'pose': c.get('pose', '站')}
        if c.get('height'):
            opts['height'] = c['height']
        if c.get('sit'):
            opts['sit'] = c['sit']
        else:
            opts['at'] = ','.join(str(x) for x in c['at'])
        add_person(doc, c['name'], opts)
    for c in st['cast']:
        if c.get('face') is not None and not c.get('sit'):
            me = sc.find(doc, c['name'], ('person',))
            f = c['face']
            me['rot'] = [0, 0, face_yaw(doc, sc.num3(me['pos']), ','.join(str(x) for x in f) if isinstance(f, list) else f, me)]
        if c.get('walk_to'):
            walk(doc, [c['name']], {'to': ','.join(str(x) for x in c['walk_to'])})
    names = [c['name'] for c in st['cast']]
    made = coverage(doc, st['coverage'], names, {})
    return (f'成套「{st["name"]}」：{st["about"]}。人：{"、".join(names)}。镜头：{"、".join(made)}。'), names


# ---------- add ----------

def add_person(doc, name, opts, preset=None):
    name = sc.unique_name(doc, name)
    preset = preset or {}
    if preset and not opts.get('sit') and not opts.get('pose'):
        pose = {'name': preset['pose'], 'joints': preset['joints']}
    else:
        pose = pr.pose(opts.get('pose') or ('坐' if opts.get('sit') else '站'))
    h = num(opts.get('height', preset.get('height', 1.75)), '--height', 0.3, 3.0)
    n = sum(1 for o in doc['objects'] if o.get('kind') == 'person')
    o = {'id': sc.new_id(doc), 'name': name, 'kind': 'person', 'pos': [0, 0, 0], 'rot': [0, 0, 0], 'height': h,
         'color': color_of(opts['color']) if opts.get('color') else preset.get('color', PALETTE[n % len(PALETTE)]), 'pose': pose['name'], 'joints': copy.deepcopy(pose['joints'])}
    if 'buildScale' in preset:
        o['buildScale'] = preset['buildScale']
    where = ''
    if opts.get('sit'):
        seat, yaw, grp = seat_of(doc, opts['sit'], o)
        o['pos'] = list(sit_pos(o, seat))
        o['rot'] = [0, 0, yaw]
        where = f'坐在「{grp}」上'
    else:
        p = place_at(doc, opts, 0.25, o)
        o['pos'] = list(p) if p else [0.0, 0.0, 0.0]
        if opts.get('near'):
            where = f'在「{opts["near"]}」{str(opts.get("side") or "前").strip("边面方")}边 {fmt(o["pos"])}{opts.pop("_near_note", "")}'
            if opts.get('_near_yaw') is not None and not opts.get('face'):
                o['rot'] = [0, 0, opts['_near_yaw']]
    doc['objects'].append(o)
    if opts.get('face'):
        o['rot'] = [0, 0, face_yaw(doc, sc.num3(o['pos']), opts['face'], o)]
    return o, where


def room_for(doc, n=1, pool='objects'):
    lim = sc.LIMITS[pool]
    if len(doc[pool]) + n > lim:
        what = {'objects': '东西（家具一件算好几样）', 'cameras': '台镜头', 'shots': '镜'}[pool]
        raise Bad(f'一个场景最多 {lim} {what}，再加就超了，编辑页也打不开。把这场拆成两个场景（previs new 另一个名字）。')


def add_people(doc, rest, opts, preset=None):
    if not rest:
        raise Bad('写上人的名字：previs add 场景 人 甲 --at 0,0 --face 乙')
    out = []
    for nm in re.split(r'[,，、]', rest[0]):
        if nm.strip():
            room_for(doc, 1)
            o, where = add_person(doc, nm.strip(), opts, preset)
            out.append(f'人「{o["name"]}」{where or "在 " + fmt(o["pos"])}，{o["pose"]}，身高 {o["height"]} 米')
    return '；'.join(out)


def add(doc, rest, opts):
    room_for(doc, 1)
    if not rest:
        raise Bad('add 后面写要加什么：人、一个道具预设名（previs presets 道具 看有哪些）、方块/圆柱/球/圆锥/平面、灯。')
    what, rest = rest[0], rest[1:]
    if what in PERSON_WORDS:
        return add_people(doc, rest, opts)
    if what in LIGHT_WORDS:
        nm = sc.unique_name(doc, rest[0] if rest else '灯')
        p = place_at(doc, opts) or (2.0, -2.0, 2.8)
        typ = {'太阳': 'sun', '平行光': 'sun', '日光': 'sun', '点光': 'point', '聚光': 'spot', '追光': 'spot'}.get(str(opts.get('type', '点光')), opts.get('type', 'point'))
        if typ not in ('sun', 'point', 'spot'):
            raise Bad('--type 写 太阳、点光、聚光 之一。')
        o = {'id': sc.new_id(doc), 'name': nm, 'kind': 'light', 'pos': list(p), 'rot': [0, 0, 0],
             'light': {'type': typ, 'power': num(opts.get('power', 1), '--power', 0, 3), 'color': color_of(opts['color']) if opts.get('color') else '#fff4e6'}}
        if opts.get('look'):
            lo, hi = world_box(doc, sc.find(doc, opts['look']))
            o['look_at'] = fr.rnd(g.scale(g.add(lo, hi), 0.5))
        elif typ != 'point':
            o['look_at'] = [0, 0, 0]
        doc['objects'].append(o)
        return f'灯「{nm}」（{typ}）在 {fmt(o["pos"])}'
    if what in SHAPES and (SHAPES[what] != 'stairs' or any(k in opts for k in ('size', 'steps', 'rot', 'color'))):
        kind = SHAPES[what]
        nm = sc.unique_name(doc, rest[0] if rest else what)
        size = nums(opts.get('size', '1,1,1'), (2, 3), '--size') + [0.0]
        p = place_at(doc, opts, max(size[0], size[1]) / 2) or (0.0, 0.0, 0.0)
        o = {'id': sc.new_id(doc), 'name': nm, 'kind': kind, 'pos': list(p), 'rot': [0, 0, 0], 'size': size[:3] if kind != 'plane' else [size[0], size[1], 0],
             'color': color_of(opts['color']) if opts.get('color') else '#b9b4aa'}
        if opts.get('rot'):
            o['rot'] = nums(opts['rot'], 3, '--rot')
        if kind == 'stairs':
            o['steps'] = int(num(opts.get('steps', 5), '--steps', 2, 100))
        if kind == 'arch':
            o['opening'] = nums(opts.get('opening', '0.9,2.1'), 2, '--opening')
        doc['objects'].append(o)
        if opts.get('face'):
            o['rot'][2] = face_yaw(doc, p, opts['face'], o)
        return f'{what}「{nm}」{fmt(o["size"])} 米，底面中心在 {fmt(o["pos"])}'
    if what in MODEL_WORDS:
        from . import models
        f = str(opts.get('file') or '').replace('\\', '/')
        if not f:
            raise Bad('--file 写模型文件，放在项目的 白模/模型/ 里，.obj 或 .glb，比如 --file 白模/模型/沙发.glb。')
        if models.model_path(doc.get('_work') or '.', f) is None:
            raise Bad(f'{f} 不能用：模型文件要放在项目的 白模/模型/ 里，是 .obj 或 .glb，写项目里的相对路径（不许绝对路径和 ..）。')
        up = 'z' if str(opts.get('up', '')).lower() in ('z', 'z朝上') else 'y'
        got = models.load(doc['_work'], f, up)
        nm = sc.unique_name(doc, rest[0] if rest else Path(f).stem)
        if opts.get('size'):
            size = (nums(opts['size'], 3, '--size'))
        elif got:
            lo, hi = got[1]
            size = [round(max(hi[i] - lo[i], 0.01), 3) for i in range(3)]
        else:
            size = [1.0, 1.0, 1.0]
        p = place_at(doc, opts, max(size[0], size[1]) / 2) or (0.0, 0.0, 0.0)
        o = {'id': sc.new_id(doc), 'name': nm, 'kind': 'model', 'file': f, 'pos': list(p), 'rot': [0, 0, 0], 'size': size}
        if up == 'z':
            o['up'] = 'z'
        if opts.get('color'):
            o['color'] = color_of(opts['color'])
        doc['objects'].append(o)
        if opts.get('face'):
            o['rot'][2] = face_yaw(doc, p, opts['face'], o)
        how = f'{len(got[0])} 个三角面' if got else '读不了（文件坏了、太大、压缩过或者外挂了别的文件），先画成一块灰方块'
        return f'模型「{nm}」（{how}）{fmt(o["size"])} 米，底面中心在 {fmt(o["pos"])}'
    if what == '预设' and rest:
        what, rest = rest[0], rest[1:]
    p = pr.find('props', what)
    nm = rest[0] if rest else None
    if pr.is_actor(p):
        person = p['objects'][0]
        return add_people(doc, [nm or person['name']], opts, person)
    tops = add_objects(doc, p['objects'], (0, 0, 0), 0.0, nm)
    grp = tops[0]
    lo0, hi0 = world_box(doc, grp)
    half = max(hi0[0] - lo0[0], hi0[1] - lo0[1]) / 2   # 自己占地的一半，挨着别的东西放时让开这么多
    pos = place_at(doc, opts, half, grp, ids_of(doc, grp['id'])) or (0.0, 0.0, 0.0)
    grp['pos'] = fr.rnd(pos)
    if opts.get('near') and opts.get('_near_yaw') is not None and not opts.get('face') and grp.get('seats'):
        grp['rot'] = [0, 0, opts['_near_yaw']]   # 椅子、沙发挨着桌子放，坐的人面朝桌子
    if opts.get('on'):
        lo, hi = world_box(doc, sc.find(doc, opts['on']))
        grp['pos'] = fr.rnd(((lo[0] + hi[0]) / 2 if opts.get('at') is None else pos[0], (lo[1] + hi[1]) / 2 if opts.get('at') is None else pos[1], hi[2]))
    if opts.get('face'):
        grp['rot'] = [0, 0, face_yaw(doc, sc.num3(grp['pos']), opts['face'], grp)]
    lo, hi = world_box(doc, grp)
    return f'{p["name"]}「{grp["name"]}」放在 {fmt(grp["pos"])}{opts.pop("_near_note", "")}，占地 {lo[0]:.2f}～{hi[0]:.2f}（x）、{lo[1]:.2f}～{hi[1]:.2f}（y），高 {hi[2]:.2f} 米'


def fmt(v):
    return '(' + ', '.join(f'{float(x):g}' for x in v) + ')'


# ---------- 镜头 ----------

def make_shot(doc, rig_name, on, with_, opts, index=None):
    """架一个镜头、加一镜。回这一镜。"""
    rig = pr.find('rigs', rig_name)
    room_for(doc, 1, 'cameras')
    room_for(doc, 1, 'shots')
    starts, total = sc.shot_starts(doc)
    at = len(doc['shots']) if index is None else index
    t0 = starts[at] if at < len(starts) else total
    ppl = fr.people_at(doc, t0)
    if not ppl and not (opts.get('from') and opts.get('look')):
        raise Bad('场景里还没有人，镜头不知道对着谁。先 previs add 场景 人 甲 --at 0,0；或者用 --from x,y,z --look x,y,z 自己写机位。')
    names = list(ppl)
    if on in (None, '', '*', '所有人', '大家'):
        on_names = names
    else:
        on_names = [x.strip() for x in re.split(r'[,，、]', str(on)) if x.strip()]
        for x in on_names:
            if x not in ppl:
                sc.find(doc, x, ('person',))
                raise Bad(f'「{x}」在这一镜开始时（整场第 {t0:g} 秒）是藏起来的，拍不到。')
    subject = on_names[0] if on_names else None
    other_names = list(on_names[1:])
    if with_:
        for x in re.split(r'[,，、]', str(with_)):
            x = x.strip()
            if x and x in ppl and x not in on_names:
                other_names.append(x)
            elif x and x not in ppl:
                sc.find(doc, x, ('person',))
    others = [ppl[x] for x in other_names]
    o2 = {k: opts[k] for k in ('lens', 'angle', 'elev', 'roll', 'size', 'side') if opts.get(k) not in (None, '')}
    for k in ('lens', 'angle', 'elev', 'roll'):
        if k in o2:
            o2[k] = num(o2[k], '--' + k, -360, 1200)
    asp = sc.aspect(doc)
    if opts.get('from'):
        p = nums(opts['from'], 3, '--from')
        if opts.get('look'):
            look = opts['look']
            look = nums(look, 3, '--look') if re.fullmatch(r'[-+0-9.,，\s]+', str(look)) else ppl[look]['face'] if look in ppl else g.scale(g.add(*world_box(doc, sc.find(doc, look), t0)), 0.5)
        else:
            look = ppl[subject]['face']
        cam = {'pos': p, 'look_at': look, 'lens': float(o2.get('lens', rig.get('lens', 35))), 'roll': float(o2.get('roll', 0))}
        moved = None
    else:
        cam, was, still = fr.frame_clear(doc, t0, rig, on_names[0], other_names, asp, o2)
        moved = (was, still)
    d = num(opts.get('dur', 3), '--dur', 0.04, 600)
    cid = sc.new_id(doc, 'c')
    letter = sc.unique_name(doc, f'{"ABCDEFGHJKLMNPQRSTUVWXYZ"[len(doc["cameras"]) % 24]}机', ('cameras',))
    camera = {'id': cid, 'name': letter, 'pos': fr.rnd(cam['pos']), 'look_at': fr.rnd(cam['look_at']), 'lens': round(float(cam['lens']), 1),
              'sensor': 36, 'preset': rig['name']}
    if cam.get('roll'):
        camera['roll'] = cam['roll']
    doc['cameras'].append(camera)
    title = opts.get('name') or (f'{rig["name"]} {subject}' if subject else rig['name']) + (f'（{"、".join(x for x in on_names[1:])}）' if len(on_names) > 1 else '')
    shot = {'id': sc.new_id(doc, 's'), 'name': sc.unique_name(doc, title, ('shots',)), 'camera': cid, 'duration': d, 'ease': 'smooth',
            'handheld': handheld_of(opts.get('handheld') or '呼吸')}   # 默认只有一点呼吸感，要手持的镜头才写 --handheld 轻|中|重
    if not opts.get('from'):
        shot['framing'] = {'rig': rig['name'], 'on': on_names, 'with': other_names, **{k: o2[k] for k in ('angle', 'elev', 'lens', 'side') if k in o2}}
    doc['shots'].insert(at, shot)
    if moved and moved[0]:
        shot['_note'] = (f'照预设的机位脸会被{"、".join(moved[0])}挡住，' + ('已绕开换了角度' if not moved[1] else '换了几个角度都绕不开，先这样，挪一下人或东西'))
    if opts.get('move'):
        set_move(doc, shot, opts['move'], subject, t0)
    return shot


def track_pair(doc, shot, cast, start, height, lens=35):
    """随两人中点平移，按两人的间距退后，保持左右关系。"""
    actors = [sc.find(doc, n, ('person',)) for n in cast]
    cam = next(c for c in doc['cameras'] if c['id'] == shot['camera'])
    if len(set(cast)) != 2:
        raise Bad('双人跟拍要指定两个不同的人，写 on=甲,乙。')
    keys = []
    aspect = sc.aspect(doc)
    direction = sum(sc.state_at(o, start + sc.dur(shot))['pos'][0] - sc.state_at(o, start)['pos'][0] for o in actors)
    lead = math.copysign(0.2, direction) if abs(direction) > 0.05 else 0
    for i in range(13):
        t = sc.dur(shot) * i / 12
        a, b = [sc.state_at(o, start + t)['pos'] for o in actors]
        x, y = (a[0] + b[0]) / 2 + lead, (a[1] + b[1]) / 2
        dist = max(2.3 * aspect, abs(a[0] - b[0]) + 2) * lens / 36 + abs(a[1] - b[1]) / 2
        keys.append(dict(t=round(t, 4), pos=[x, y - dist, a[2] + height],
                         look_at=[x, y, a[2] + 0.95], lens=lens))
    cam.update({k: keys[0][k] for k in ('pos', 'look_at', 'lens')})
    shot.update(keys=keys, ease='linear', move='双人跟拍')


def set_move(doc, shot, move_name, subject=None, t0=None):
    cam = next(c for c in doc['cameras'] if c['id'] == shot['camera'])
    base = {'pos': sc.num3(cam['pos']), 'look_at': sc.num3(cam.get('look_at') or g.add(sc.num3(cam['pos']), (0, 3, 0))), 'lens': float(cam.get('lens') or 35)}
    d = sc.dur(shot)
    if t0 is None:
        starts, _ = sc.shot_starts(doc)
        t0 = starts[doc['shots'].index(shot)]
    if move_name == '双人跟拍':
        framing = shot.get('framing') or {}
        names = list(dict.fromkeys(framing.get('on', []) + framing.get('with', [])))
        if len(names) != 2:
            raise Bad('双人跟拍请写 on=甲,乙。')
        return track_pair(doc, shot, names, t0, 1.45, base['lens'])
    mv = pr.find('moves', move_name)
    path = None
    if mv['id'] == 'follow':
        subject = subject or ((shot.get('framing') or {}).get('on') or [None])[0]
        if not subject:
            raise Bad('跟拍要知道跟谁：--on 人名。')
        o = sc.find(doc, subject, ('person',))
        path = [(d * i / 12, sc.state_at(o, t0 + d * i / 12)['pos']) for i in range(13)]
        if g.length(g.sub(path[-1][1], path[0][1])) < 0.05:
            raise Bad(f'「{subject}」在这一镜里没有走动，跟拍跟不起来。先 previs walk 场景 {subject} --to 哪儿 --at 下一镜，再架跟拍，或者换成 缓推、环绕。')
    keys = fr.apply_move(base, mv, d, path)
    if keys:
        shot['keys'] = keys
    else:
        shot.pop('keys', None)
    shot['move'] = mv['name']
    shot['ease'] = 'linear' if mv['id'] in ('whip_pan', 'follow', 'orbit_full') else 'smooth'


def coverage(doc, name, cast, opts):
    """一组镜头（正反打、群像加近景……），A、B 换成真名字。"""
    plan = pr.coverage(name)
    if not cast:
        raise Bad('套镜头要知道拍谁：--on 甲 --with 乙。')
    roles = {'A': cast[0], 'B': cast[1] if len(cast) > 1 else None}
    made = []
    for step in plan:
        targets = cast if step['on'] == '每人' else [None]
        for who in targets:
            on = who or ('*' if step['on'] == '*' else roles.get(step['on']))
            if on is None:
                raise Bad(f'「{name}」要两个人，--with 再写一个人。')
            w = roles.get(step.get('with')) if step.get('with') else None
            o = dict(opts)
            o.setdefault('dur', step['dur'])
            if step.get('move'):
                o['move'] = step['move']
            if step.get('angle') is not None:
                o.setdefault('angle', step['angle'])
            o['name'] = step['name'].replace('{人}', who or '').replace('{A}', roles['A']).replace('{B}', roles['B'] or '')
            if step.get('from_behind_audience'):
                o.setdefault('side', None)
            s = make_shot(doc, step['rig'], on, w, o)
            made.append(s['name'])
    return made


# ---------- 走位 ----------

def walk(doc, rest, opts):
    if not rest:
        raise Bad('写谁走：previs walk 场景 甲 --to 1,2 [--at 第几秒] [--dur 秒]')
    me = sc.find(doc, rest[0], ('person',))
    if not opts.get('to'):
        raise Bad('--to 写走到哪：x,y（米）或者一样东西的名字（走到它跟前）。')
    t_from = start_time(doc, opts.get('at', 0))
    st = sc.state_at(me, t_from)
    src = st['pos']
    to = opts['to']
    if re.fullmatch(r'[-+0-9.,，\s]+', str(to)):
        v = nums(to, (2, 3), '--to')
        dst = (v[0], v[1], v[2] if len(v) > 2 else src[2])
    else:
        other = sc.find(doc, to)
        lo, hi = world_box(doc, other)
        c = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2)
        d = g.norm((src[0] - c[0], src[1] - c[1], 0))
        if d == (0.0, 0.0, 0.0):
            d = (0, -1, 0)
        reach = max(hi[0] - lo[0], hi[1] - lo[1]) / 2 + 0.45
        dst = (c[0] + d[0] * reach, c[1] + d[1] * reach, src[2])
    dist = math.hypot(dst[0] - src[0], dst[1] - src[1])
    if dist < 0.05:
        raise Bad(f'「{me["name"]}」已经在那儿了（离目标 {dist:.2f} 米）。')
    pose_a = pr.pose(opts.get('pose') or ('跑' if opts.get('run') else '走'))
    running = pose_a['id'] == 'run'
    pose_b = pr.pose('走b') if pose_a['id'] == 'walk' else pose_a
    if running:
        # 左右步使用相反的支撑腿和摆臂，躯干保持前倾。
        mirror = {k[:-1] + ('r' if k.endswith('_l') else 'l') if k.endswith(('_l', '_r')) else k: v
                  for k, v in pose_a['joints'].items()}
        pose_b = dict(pose_a, joints=mirror)
    speed = num(opts.get('speed', 3.5 if pose_a['id'] == 'run' else 1.2), '--speed', 0.1, 12)
    d = num(opts['dur'], '--dur', 0.1, 600) if opts.get('dur') else dist / speed
    end_pose = pr.pose(opts.get('end') or '站')
    if end_pose['id'] in ('walk', 'walk_b', 'run'):
        end_pose = pr.pose('站')
    yaw = yaw_towards(src, dst)
    keys = [k for k in (me.get('keys') or []) if isinstance(k, dict) and (k.get('t', 0) < t_from - 1e-6 or k.get('t', 0) > t_from + d + 1e-6)]
    old_yaw = st['rot'][2]
    while yaw - old_yaw > 180:
        yaw -= 360
    while yaw - old_yaw < -180:
        yaw += 360
    if t_from > 0.05 and not any(t_from - 0.04 <= k.get('t', 0) < t_from for k in keys):
        keys.append({'t': round(t_from - 0.04, 3), 'pos': fr.rnd(src), 'rot': [0, 0, round(old_yaw, 2)], 'pose': st.get('pose') or '站', 'joints': st.get('joints') or {}})
    keys.append({'t': round(t_from, 3), 'pos': fr.rnd(src), 'rot': [0, 0, round(yaw, 2)], 'pose': pose_a['name'], 'joints': pose_a['joints']})
    # 步数随路程变化，跑步的每一步再插入单腿落地的姿态。
    step = 1.05 if running else 0.62
    slots = sc.LIMITS['keys'] - len(keys)
    if slots < 1:
        raise Bad('走位关键帧太多，请分段安排。')
    n = min(slots, max(2 if running else 1, round(dist / step)) * (2 if running else 1))
    n = min(n, max(1, round(d * 12)))
    for i in range(1, n):
        k = i / n
        ps = pose_b if (i // 2 if running else i) % 2 else pose_a
        if running and i % 2:
            support, swing = ('l', 'r') if ps is pose_a else ('r', 'l')
            joints = {k: [angle * 0.45, y, z] for k, (angle, y, z) in ps['joints'].items()}
            joints.update({f'thigh_{support}': [7, 0, 0], f'shin_{support}': [-15, 0, 0],
                           f'thigh_{swing}': [12, 0, 0], f'shin_{swing}': [-95, 0, 0]})
            ps = dict(ps, joints=joints)
        keys.append({'t': round(t_from + d * k, 3), 'pos': fr.rnd(g.add(src, g.scale(g.sub(dst, src), k))), 'rot': [0, 0, round(yaw, 2)], 'pose': ps['name'], 'joints': ps['joints']})
    keys.append({'t': round(t_from + d, 3), 'pos': fr.rnd(dst), 'rot': [0, 0, round(yaw, 2)], 'pose': end_pose['name'], 'joints': end_pose['joints']})
    if end_pose['name'] == '回头':
        keys[-1]['rot'][2] += 115
    keys.sort(key=lambda k: k['t'])
    me['keys'] = keys[:sc.LIMITS['keys']]
    first = me['keys'][0]
    me['pos'], me['rot'] = first['pos'], first.get('rot', me.get('rot'))
    me['pose'], me['joints'] = first.get('pose', me.get('pose')), first.get('joints', me.get('joints'))
    _, total = sc.shot_starts(doc)
    tail = '' if t_from + d <= total + 1e-6 or not doc['shots'] else f'（注意：走完是整场第 {t_from + d:.1f} 秒，现在各镜加起来才 {total:.1f} 秒，后半段拍不到；加长镜头或加一镜）'
    return f'「{me["name"]}」从 {fmt(fr.rnd(src, 2))} 走到 {fmt(fr.rnd(dst, 2))}，{dist:.2f} 米，整场第 {t_from:g} 秒起走 {d:.1f} 秒，到了换成「{end_pose["name"]}」{tail}'


def act(doc, rest, opts):
    if not rest or not any(opts.get(k) for k in ('pose', 'turn', 'face', 'look')):
        raise Bad('写法是 previs act 场景 人名 --at 镜2 --pose 站着说话 --turn 对方 --dur 0.3。')
    o = sc.find(doc, rest[0], ('person',))
    t = start_time(doc, opts.get('at', 0))
    end = round(t + num(opts.get('dur', 0.3), '--dur', 0, 30), 3)
    st, dst = sc.state_at(o, t), sc.state_at(o, end)
    keys = {k['t']: dict(k) for k in o.get('keys', [])}
    def freeze(at, state):
        k = keys.setdefault(at, {'t': at})
        k.update(pos=list(state['pos']), rot=list(state['rot']), pose=state['pose'], joints=state['joints'] or {})
        return k
    if t > 0:
        freeze(0, sc.state_at(o, 0))
    freeze(t, st)
    last = freeze(end, dst)
    if opts.get('pose'):
        ps = pr.pose(opts['pose'])
        joints = copy.deepcopy(ps['joints'])
        if 'head' in (st['joints'] or {}) and not opts.get('look'):
            joints['head'] = st['joints']['head']
        last.update(pose=ps['name'], joints=joints)
    direction = opts.get('turn') or opts.get('face')
    if direction:
        if direction not in FACE_WORDS and not re.fullmatch(r'[-+0-9.,，\s]+', str(direction)):
            target = sc.find(doc, direction)
            if target.get('kind') == 'person':
                x, y, _ = sc.state_at(target, end)['pos']
                direction = f'{x},{y}'
        yaw = face_yaw(doc, dst['pos'], direction, o)
        old = st['rot'][2]
        delta = (yaw - old + 180) % 360 - 180
        for at, key in keys.items():
            if t < at <= end:
                key['rot'] = [0, 0, old + delta * (at - t) / (end - t)]
        last['rot'] = [0, 0, old + delta]
    if len(keys) > sc.LIMITS['keys']:
        raise Bad('动作关键帧太多，请拆成两场。')
    o['keys'] = [keys[k] for k in sorted(keys)]
    if opts.get('look'):
        last['joints'] = dict(last['joints'], head=head_towards(doc, dict(o, **last), opts['look'], end))
    return f'{o["name"]}在第 {t:g} 秒开始动作，第 {end:g} 秒到位，姿势是「{last["pose"]}」'


def start_time(doc, spec):
    """--at 2.5 或 --at 镜2：整场第几秒。"""
    s = str(spec).strip()
    if s in ('下一镜', '下镜', 'next'):
        return sc.shot_starts(doc)[1]
    if re.fullmatch(r'[0-9.]+', s):
        return num(s, '--at', 0, 36000)
    offset = re.fullmatch(r'(镜[0-9]+)([+-])([0-9]+(?:\.[0-9]+)?)', s)
    shot = find_shot(doc, offset[1] if offset else s)
    starts, _ = sc.shot_starts(doc)
    start = starts[doc['shots'].index(shot)]
    if not offset:
        return start
    dt = num(offset[3], '镜内时间', 0, sc.dur(shot))
    return round(start + (dt if offset[2] == '+' else sc.dur(shot) - dt), 5)


def find_shot(doc, s, *, exact=False):
    s = str(s).strip()
    m = re.fullmatch(r'(?:镜|第)?\s*(\d+)\s*(?:镜)?', s)
    if m and 1 <= int(m.group(1)) <= len(doc['shots']) and not any(x['id'] == s or x['name'] == s for x in doc['shots']):
        return doc['shots'][int(m.group(1)) - 1]
    return sc.find(doc, s, pool='shots', exact=exact)


# ---------- set ----------

def sit_down(doc, person, furniture, ignore=None):
    if person.get('kind') != 'person' or person.get('parent'):
        raise Bad('要选场景里独立的人物才能安排座位。')
    seat, yaw, grp = seat_of(doc, furniture, person, ignore)
    if person.get('pose') not in ('坐', '坐着说话', '靠着坐', '坐着打字', '开车'):
        ps = pr.pose('坐')
        person['pose'], person['joints'] = ps['name'], copy.deepcopy(ps['joints'])
    person['pos'], person['rot'] = list(sit_pos(person, seat)), [0, 0, yaw]
    return grp


def pair(doc, names, opts):
    """两人同时换座，再根据最终位置对视。只有指定分镜时才重架机位。"""
    if len(names) != 2 or opts.keys() - {'sit', 'shot'}:
        raise Bad('请写 previs pair 场景 甲 乙 [--sit 沙发#2,单人沙发] [--shot 镜1]。')
    a, b = (sc.find(doc, x, ('person',)) for x in names)
    if a is b:
        raise Bad('请选择两个不同的人。')
    xfs = sc.world_xf(doc, 0)
    for o in (a, b):
        if o.get('parent') or o['id'] not in xfs or o.get('keys'):
            raise Bad(f'「{o["name"]}」在组里、不可见或已有动作。请选择可见的独立静态人物。已有关键帧不会改动。')
    notes = []
    if 'sit' in opts:
        seats = [x.strip() for x in re.split('[,，、]', opts['sit'])]
        if len(seats) != 2 or not all(seats):
            raise Bad('请按人名顺序写两处座位。例如 --sit 沙发#1,沙发#3。')
        for person, place, ignore in ((a, seats[0], b), (b, seats[1], None)):
            grp = sit_down(doc, person, place, ignore)
            notes.append(f'「{person["name"]}」坐到「{grp}」上')
    if math.dist(a['pos'][:2], b['pos'][:2]) < 0.3:
        raise Bad('两人挤在同一处。请用 --sit 分别指定两个空座。')
    for o, other in ((a, b), (b, a)):
        yaw = yaw_towards(o['pos'], other['pos'])
        # 坐着时尽量保留座椅朝向，头转不过来时再由身体分担。
        if 'sit' in opts:
            delta = (yaw - o['rot'][2] + 180) % 360 - 180
            yaw -= max(-60, min(60, delta))
        o['rot'] = [0, 0, yaw]
        o.setdefault('joints', {})['head'] = [0, 0, 0]
    for o, other in ((a, b), (b, a)):
        o['joints']['head'] = head_towards(doc, o, other['id'])
    notes.append(f'「{a["name"]}」和「{b["name"]}」转向彼此')
    if 'shot' in opts:
        shot = find_shot(doc, opts['shot'])
        if shot.get('keys') or shot.get('move') not in (None, '', '固定'):
            raise Bad('这镜有运镜。请先选一个固定镜头。原来的运镜和人物都没有改动。')
        notes.append(set_shot(doc, shot, {'rig': '全景', 'on': a['name'] + ',' + b['name'], 'with': ''}))
    return '。'.join(notes)


def set_(doc, rest, opts):
    if not rest:
        raise Bad('写改哪一样：previs set 场景 甲 pose=坐 face=乙；previs set 场景 镜2 dur=2 move=环绕')
    target = rest[0]
    pairs = dict(opts)
    for x in rest[1:]:
        if '=' not in x:
            raise Bad(f'{x!r} 要写成 键=值，比如 pose=坐、at=1,2、dur=3。')
        k, v = x.split('=', 1)
        pairs[k.strip()] = v.strip()
    if not pairs:
        raise Bad('要改什么没写：在名字后面写 键=值。')
    shot = None
    try:
        shot = find_shot(doc, target)
    except Bad:
        pass
    if shot is not None and not any(o['name'] == target for o in doc['objects']):
        return set_shot(doc, shot, pairs)
    o = sc.find(doc, target)
    if 'sit' in pairs:
        # 先按最终身高和姿势落座，最后定朝向。
        for key in ('sit', 'face', 'turn', 'look'):
            if key in pairs:
                pairs[key] = pairs.pop(key)
    done = []
    for k, v in pairs.items():
        if k in ('at', 'near', 'side', 'gap'):
            if k in ('side', 'gap'):
                continue
            po = {kk: pairs[kk] for kk in ('at', 'near', 'side', 'gap') if kk in pairs}
            if o.get('kind') == 'person':
                half = 0.25
            else:
                lo0, hi0 = world_box(doc, o)
                half = max(hi0[0] - lo0[0], hi0[1] - lo0[1]) / 2
            p = place_at(doc, po, half, o, ids_of(doc, o['id']))
            o['pos'] = fr.rnd(p)
            if po.get('_near_yaw') is not None and 'face' not in pairs and (o.get('kind') == 'person' or o.get('seats')):
                o['rot'] = [0, 0, po['_near_yaw']]
            done.append(f'位置 {fmt(o["pos"])}{po.get("_near_note", "")}')
        elif k == 'pos':
            o['pos'] = nums(v, 3, 'pos')
            done.append(f'位置 {fmt(o["pos"])}')
        elif k == 'z':
            o['pos'] = [*sc.num3(o.get('pos'))[:2], num(v, 'z', -100, 1000)]
            done.append(f'高度 {v}')
        elif k == 'face':
            o['rot'] = [*sc.num3(o.get('rot'))[:2], face_yaw(doc, sc.num3(o.get('pos')), v, o)]
            done.append(f'面朝{v}')
        elif k == 'turn':   # 直接定朝向，敲几遍都一样：turn=乙 / 镜头 / 左 / x,y 同 face；turn=30 是先面朝镜头再往左转 30 度
            r = sc.num3(o.get('rot'))
            if re.fullmatch(r'\s*[-+]?[0-9.]+\s*', str(v)):
                yaw = round((180.0 + num(v, 'turn', -360, 360) + 180.0) % 360.0 - 180.0, 2)
                o['rot'] = [r[0], r[1], yaw]
                done.append(f'朝向定成面朝镜头再往他左手边转 {v} 度（直接定朝向，敲两遍也一样；要在现在的朝向上再转写 turn+={v}）')
            else:
                o['rot'] = [r[0], r[1], face_yaw(doc, sc.num3(o.get('pos')), v, o)]
                done.append(f'面朝{v}')
        elif k in ('turn+', 'turn-'):   # 累加的写法：在现在的朝向上再转
            r = sc.num3(o.get('rot'))
            d = num(v, k, -360, 360) * (1 if k == 'turn+' else -1)
            o['rot'] = [r[0], r[1], round((r[2] + d + 180.0) % 360.0 - 180.0, 2)]
            done.append(f'在原来的朝向上又转了 {d:g} 度（正数往左）')
        elif k == 'rot':
            o['rot'] = nums(v, 3, 'rot')
            done.append(f'旋转 {fmt(o["rot"])}')
        elif k == 'look' and o.get('kind') == 'person':
            o.setdefault('joints', {})['head'] = head_towards(doc, o, v)
            o['pose'] = '自定义'
            done.append(f'转头看{v}（身子不动）')
        elif k == 'pose':
            if o.get('kind') != 'person':
                raise Bad('只有人有姿势。')
            ps = pr.pose(v)
            o['pose'], o['joints'] = ps['name'], copy.deepcopy(ps['joints'])
            done.append(f'姿势「{ps["name"]}」')
        elif k == 'sit':
            grp = sit_down(doc, o, v)
            done.append(f'坐到「{grp}」上')
        elif k in g.JOINTS:
            if o.get('kind') != 'person':
                raise Bad('只有人有关节。')
            o.setdefault('joints', {})[k] = nums(v, 3, k)
            o['pose'] = '自定义'
            done.append(f'关节 {k} = {v}')
        elif k == 'height':
            o['height'] = num(v, 'height', 0.3, 3)
            done.append(f'身高 {v} 米')
        elif k == 'size':
            vals = nums(v, (2, 3), 'size')
            o['size'] = vals + [0.0] * (3 - len(vals))
            done.append(f'尺寸 {fmt(o["size"])}')
        elif k == 'color':
            o['color'] = color_of(v)
            done.append(f'颜色 {o["color"]}')
        elif k in ('hidden', 'hide'):
            o['hidden'] = str(v).lower() in ('1', 'true', '是', 'yes', '藏')
            done.append('藏起来' if o['hidden'] else '显示')
        elif k == 'name':
            o['name'] = sc.unique_name(doc, v)
            done.append(f'改名「{o["name"]}」')
        elif k == 'power' and o.get('kind') == 'light':
            o.setdefault('light', {})['power'] = num(v, 'power', 0, 3)
            done.append(f'亮度 {v}')
        elif k == 'look' and o.get('kind') == 'light':
            lo, hi = world_box(doc, sc.find(doc, v))
            o['look_at'] = fr.rnd(g.scale(g.add(lo, hi), 0.5))
            done.append(f'照向「{v}」')
        else:
            raise Bad(f'不认识 {k}。东西能改的：at、near、pos、z、face、turn（直接定朝向）、turn+=、turn-=（在现在的朝向上再转）、rot、pose、sit、height、size、color、hidden、name、关节名（{"、".join(g.JOINTS)}）；灯另有 power、look。')
    if o.get('keys') and any(k in pairs for k in ('at', 'near', 'pos', 'face', 'turn', 'turn+', 'turn-', 'rot', 'pose', 'sit')):
        o.pop('keys', None)
        done.append('原来的走位关键帧清掉了，要走位再 walk 一次')
    if o.get('kind') == 'person' and doc['shots'] and pairs.keys() & {'at', 'near', 'pos', 'sit', 'z'}:
        done.append(f'原有 {len(doc["shots"])} 个机位没动。用 previs show 场景 镜头 查构图，再用 previs set 场景 镜N on={o["name"]} 重架需要跟着挪的镜头')
    return f'「{o["name"]}」：' + '，'.join(done)


REFRAME = ('rig', 'on', 'with', 'angle', 'elev', 'side', 'size')


def reframe(doc, shot, cam, pairs):
    """换景别、换拍谁、换角度：照新的说法重新架这一镜的机位（运动跟着重算）。"""
    old = shot.get('framing') if isinstance(shot.get('framing'), dict) else {}
    ppl = fr.people_at(doc, 0)
    on = pairs.get('on') or ','.join(old.get('on') or []) or next(iter(ppl), '')
    if not on:
        raise Bad('场景里没有人，重新架机位不知道对着谁。')
    on_names = [x.strip() for x in re.split(r'[,，、]', on) if x.strip()]
    with_names = [x.strip() for x in re.split(r'[,，、]', pairs['with']) if x.strip()] if 'with' in pairs else list(old.get('with') or [])
    rig = pr.find('rigs', pairs.get('rig') or old.get('rig') or '中景')
    o2 = {k: old[k] for k in ('angle', 'elev', 'lens', 'side') if k in old and 'rig' not in pairs}
    for k in ('angle', 'elev', 'side', 'size'):
        if pairs.get(k) not in (None, ''):
            o2[k] = num(pairs[k], k, -360, 360) if k in ('angle', 'elev') else pairs[k]
    with_names = [x for x in with_names if x not in on_names]
    starts, _ = sc.shot_starts(doc)
    t0 = starts[doc['shots'].index(shot)]
    ppl = fr.people_at(doc, t0)
    for x in on_names + with_names:
        if x not in ppl:
            sc.find(doc, x, ('person',))
            raise Bad(f'「{x}」在这一镜开始时是藏起来的，拍不到。')
    c, was, still = fr.frame_clear(doc, t0, rig, on_names[0], [x for x in on_names[1:] + with_names if x != on_names[0]], sc.aspect(doc), o2)
    from .render import Cam
    before = Cam(cam['pos'], cam.get('look_at'), cam.get('rot'), cam.get('lens'), cam.get('sensor'), cam.get('roll'))
    cam['pos'], cam['look_at'], cam['lens'] = fr.rnd(c['pos']), fr.rnd(c['look_at']), round(float(c['lens']), 1)
    moved = g.length(g.sub(sc.num3(cam['pos']), before.pos))
    direction = g.norm(g.sub(sc.num3(cam['look_at']), sc.num3(cam['pos'])))
    turned = math.degrees(math.acos(max(-1.0, min(1.0, g.dot(before.f, direction)))))
    cam.pop('rot', None)
    if 'rig' in pairs:
        cam['sensor'], cam['roll'] = 36, c.get('roll', 0)
        # 只更新工具自动起的镜名，保留用户自己写的名字。
        old_title = f'{cam.get("preset")} {on_names[0]}' + (f'（{"、".join(on_names[1:])}）' if len(on_names) > 1 else '')
        if cam.get('preset') and shot.get('name') == old_title and cam['preset'] != rig['name']:
            shot['name'] = sc.unique_name(doc, rig['name'] + old_title[len(cam['preset']):], ('shots',))
    cam['preset'] = rig['name']
    shot['framing'] = {'rig': rig['name'], 'on': on_names, 'with': with_names, **{k: o2[k] for k in ('angle', 'elev', 'lens', 'side') if k in o2}}
    if not pairs.get('move') and shot.get('move') and shot['move'] not in ('自定义', '固定'):
        set_move(doc, shot, shot['move'], on_names[0], t0)
    note = ''
    if was:
        note = f'（照说法架会被{"、".join(was)}挡住，' + ('已绕开）' if not still else '绕不开）')
    if moved < 0.02 and turned < 0.5 and abs(cam['lens'] - before.lens) < 0.1 and cam.get('sensor', 36) == before.sensor:   # 改了没生效不能说改了
        return (f'镜头没动：照「{rig["name"]}」拍{"、".join(on_names)}重新算出来的机位和原来一样{note}。'
                'angle、elev 都是从预设机位算起的，不在现在的基础上累加，要再转就写更大的数（正数往主体左手边绕、俯拍为正）；要换景别写 rig=，要换拍谁写 on=')
    return f'重新架成「{rig["name"]}」拍{"、".join(on_names)}：机器挪了 {moved:.2f} 米、朝向转了 {turned:.0f} 度，{cam["lens"]:g}mm{note}'


def set_shot(doc, shot, pairs):
    done = []
    cam = next((c for c in doc['cameras'] if c['id'] == shot.get('camera')), None)
    if cam is not None and any(k in pairs for k in (*REFRAME, 'lens', 'from', 'look', 'roll')):
        if sum(1 for s in doc['shots'] if s.get('camera') == cam['id']) > 1:   # 别的镜也用这台机器：给这一镜另起一台
            if len(doc['cameras']) >= sc.LIMITS['cameras']:
                raise Bad('相机数量已达上限，不能给这一镜单独调机位。')
            cam = dict(cam, id=sc.new_id(doc, 'c'), name=sc.unique_name(doc, cam.get('name', '机'), ('cameras',)))
            doc['cameras'].append(cam)
            shot['camera'] = cam['id']
        if any(k in pairs for k in REFRAME):
            done.append(reframe(doc, shot, cam, pairs))
    for k, v in pairs.items():
        if k in REFRAME:
            continue
        if k in ('dur', 'duration'):
            before = sc.dur(shot)
            start = sc.shot_starts(doc)[0][doc['shots'].index(shot)]
            after = num(v, 'dur', 0.04, 600)
            for obj in doc['objects']:
                for key in obj.get('keys', []):
                    offset = key['t'] - start
                    if offset > 0:
                        key['t'] = round(start + (offset * after / before if offset < before else offset + after - before), 6)
            for key in shot.get('keys', []):
                key['t'] = round(key['t'] * after / before, 6)
            shot['duration'] = after
            done.append(f'时长 {shot["duration"]:g} 秒')
        elif k == 'move':
            subject = (pairs.get('on') or '').split(',')[0] or ((shot.get('framing') or {}).get('on') or [None])[0]
            if not subject:
                ppl = fr.people_at(doc, 0)
                subject = next(iter(ppl), None)
            set_move(doc, shot, v, subject)
            done.append(f'运动「{shot["move"]}」')
        elif k == 'name':
            shot['name'] = sc.unique_name(doc, v, ('shots',))
            done.append(f'改名「{shot["name"]}」')
        elif k == 'note':
            shot['note'] = v
            done.append('写了说明')
        elif k == 'handheld':
            shot['handheld'] = handheld_of(v)
            done.append(f'手持 {v}')
        elif k in ('lens', 'from', 'look', 'roll') and cam is not None:
            if k == 'lens':
                cam['lens'] = num(v, 'lens', 4, 1200)
            elif k == 'from':
                cam['pos'] = nums(v, 3, 'from')
            elif k == 'roll':
                cam['roll'] = num(v, 'roll', -180, 180)
            else:
                ppl = fr.people_at(doc, sc.shot_starts(doc)[0][doc['shots'].index(shot)])
                cam['look_at'] = fr.rnd(ppl[v]['face']) if v in ppl else (nums(v, 3, 'look') if re.fullmatch(r'[-+0-9.,，\s]+', v) else fr.rnd(g.scale(g.add(*world_box(doc, sc.find(doc, v))), 0.5)))
                cam.pop('rot', None)
            if shot.get('move') and shot['move'] not in ('自定义', '固定'):
                set_move(doc, shot, shot['move'])
            done.append(f'镜头 {k}={v}')
        elif k == 'order':
            i = int(num(v, 'order', 1, len(doc['shots']))) - 1
            doc['shots'].remove(shot)
            doc['shots'].insert(i, shot)
            done.append(f'挪到第 {i + 1} 镜')
        else:
            raise Bad(f'分镜能改的：rig、on、with、angle、elev、side（重新架机位），dur、move、name、note、lens、from、look、roll、order、handheld。不认识 {k}。')
    return f'分镜「{shot["name"]}」：' + '，'.join(done)


# ---------- del ----------

def delete(doc, rest):
    if not rest:
        raise Bad('写删哪一样：previs del 场景 名字（东西、人、灯或分镜）。')
    # 同一条命令中的编号都指删除前的镜头。
    targets, out = [], []
    for nm in rest:
        hits = [x for x in doc['objects'] + doc['shots'] if nm in (x['id'], x['name'])]
        hits = [x for x in hits if x['id'] == nm] or [x for x in hits if not x.get('parent')] or hits   # 自带道具的零件会和它自己同名：先认最上层的
        if len(hits) > 1:
            raise Bad(f'「{nm}」有重名，请用编号删除。编号有 {"、".join(x["id"] for x in hits)}。')
        if hits:
            obj = hits[0]
        else:
            try:
                obj = find_shot(doc, nm, exact=True)
            except Bad:
                choices = '、'.join(f'镜{i}「{x["name"]}」' for i, x in enumerate(doc['shots'], 1))
                raise Bad(f'没有叫「{nm}」的东西或分镜。现有分镜有{choices or "零个"}。')
        if obj not in targets:
            targets.append(obj)
    for o in targets:
        if o in doc['shots']:
            shot = o
            doc['shots'].remove(shot)
            if not any(s.get('camera') == shot.get('camera') for s in doc['shots']):
                doc['cameras'] = [c for c in doc['cameras'] if c['id'] != shot.get('camera')]
            out.append(f'分镜「{shot["name"]}」')
            continue
        gone = sc.remove_tree(doc, o['id'])
        out.append(f'「{o["name"]}」' + (f'（连同里面 {len(gone) - 1} 件）' if len(gone) > 1 else ''))
    return '删了 ' + '、'.join(out)


# ---------- 批量 ----------

def lines_of(text):
    out = []
    for raw in re.split(r'[\n;；]', text):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('previs '):
            line = line[7:].strip()
        out.append(line)
    return out


def split_line(line):
    try:
        return shlex.split(line, posix=True)
    except ValueError as e:
        raise Bad(f'这一行引号没配对：{line}（{e}）')


def summary(doc):
    ppl = [o for o in doc['objects'] if o.get('kind') == 'person']
    things = [o for o in doc['objects'] if not o.get('parent') and o.get('kind') not in ('person', 'light')]
    starts, total = sc.shot_starts(doc)
    return f'现在：{len(ppl)} 个人（{"、".join(o["name"] for o in ppl) or "无"}），{len(things)} 样东西，{len(doc["shots"])} 镜共 {total:g} 秒。'


def dump_json(doc):
    return json.dumps(doc, ensure_ascii=False)


HANDHELD_WORDS = {'无': 'none', '不要': 'none', '稳': 'none', 'none': 'none', '呼吸': 'breath', 'breath': 'breath', '轻': 'light', 'light': 'light',
                  '中': 'medium', 'medium': 'medium', '重': 'strong', 'strong': 'strong'}


def handheld_of(v):
    """手持档：无、呼吸（默认，只有一点呼吸感）、轻、中、重。"""
    key = HANDHELD_WORDS.get(str(v).strip().rstrip('档'))
    if key is None:
        raise Bad('手持写 无、呼吸、轻、中、重 之一。大部分镜头用默认的 呼吸 就行，只有要手持感的镜头才写 轻 或 中。')
    return key
