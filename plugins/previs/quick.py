"""previs quick：一条命令出一场白模。成员指定人物、布景、动作和镜头，
工具清出一块地方、摆好人和桌椅、走位、按对话的规矩架好镜头、自己核对一遍，再出预演小片。
不满意再用 set 单改某一镜、film 重出。"""
import copy
import math
import re

from . import cmds
from . import framing as fr
from . import geom as g
from . import presets as pr
from . import scene as sc
from .scene import Bad

USAGE = ('写法：previs quick 场景名 --where 布景 --cast 名字,名字[,名字] [--sit 坐着的人] [--enter 从门口进来的人] [--timeline 或 --no-film] [--shots 3] [--dur 3] [--force]\n'
         '例子：previs quick 办公室谈话 --where 办公室 --cast 主管,小陈 --sit 主管 --enter 小陈 --shots 4 --timeline\n'
         '前台加 --timeline 会按镜头放进剪辑，集名自动带项目名前缀。后台只生成剪辑表，需要另行导入。\n'
         '      previs quick 客厅聊天 --where 客厅 --cast 小王,小李\n'
         '      previs quick 车里谈话 --where 车里 --cast 司机,乘客（按驾驶位、副驾的顺序写人名。两人自动坐前排，司机看路，乘客转头跟他说话）\n'
         '布景有客厅、卧室、办公室、会议室、咖啡馆、小店铺、街道、教室、舞台、公园、天台、走廊、车里、空地。默认用空地。\n'
         '两人默认三镜，先拍两人中景，再拍过肩正反打。默认安排说话和听话动作，静止排位加 --still。车里默认拍双人、司机近景、乘客近景。进门默认四镜，第一镜留够走路时间。\n'
         '--dur 3 表示每镜三秒，也能按镜写 --dur 2,3,2。用 --first 乙 指定先拍谁，用 --rigs 两人中景,近景,特写 定顺序，--on 甲,乙,甲 逐镜定主角。\n'
         '用 --lines "甲:你好;乙:请坐" 按句分镜并标出台词。开头另拍一镜交代位置。用 --leave 乙 --follow 甲 安排转身走和追赶。默认五镜，最后两镜分别拍离开和追赶，增加的镜头排在离开前。争执后追赶，五镜起默认正反打各两秒，离开、追赶各四秒，单拍犹豫或写了 --dur 时除外。追赶前要单独拍一镜犹豫，加 --hesitate。离开的人在结尾回身才加 --turn-back。两人争执加 --argue。\n'
         '用 --no-film 先排镜看分镜单，确认后再用 previs film 出片。用 --size 1280x720 改画幅，--clean 去镜号和台词，--style 方块 把每个人简化成一块。'
         '如果工具提示本次调用转到后台，请等原任务结果，不要重复出片。也可以用 later \'@previs\' quick 加同样的参数在后台出片。交片前打开联系表核对画面。')


KEEP = ('墙', '地板', '门', '窗', '黑板', '大屏', '天幕', '车道', '人行道', '楼', '斑马线', '小路', '矮墙', '舞台', '天花板')


def names_of(text):
    return [x.strip() for x in re.split(r'[,，、\s]+', str(text or '')) if x.strip()]


def room_center(doc):
    """布景的地板中心；没有地板就是原点。"""
    for o in doc['objects']:
        if o.get('kind') == 'plane' and o.get('name') == '地板' and not o.get('parent'):
            p = sc.num3(o.get('pos'))
            return (p[0], p[1])
    return (0.0, 0.0)


def blocking(doc, c, hx, hy):
    out = []
    for o in doc['objects']:
        if o.get('parent') or o.get('kind') in ('person', 'light', 'plane') or any(k in str(o.get('name')) for k in KEEP):
            continue
        lo, hi = cmds.world_box(doc, o)
        if hi[2] - lo[2] > 2.4 or lo[2] > 2.0:   # 墙和吊在高处的东西（天花板、灯）不算挡站位的家具
            continue
        if lo[0] < c[0] + hx and hi[0] > c[0] - hx and lo[1] < c[1] + hy and hi[1] > c[1] - hy:
            out.append(o)
    return out


def free_spot(doc, c, hx, hy):
    """屋子中间附近一块放得下站位、上面没有家具的地方；都不空就回原来的中心。"""
    for dy in (0, -0.4, 0.4, -0.8, 0.8):
        for dx in (0, 0.5, -0.5, 1.0, -1.0):
            p = (c[0] + dx, c[1] + dy)
            if not blocking(doc, p, hx, hy):
                return p
    return c


def clear_stage(doc, c, hx, hy):
    """把站位那块地方（c 两边 hx、前后 hy）上的家具挪走，墙、门、窗、地板不动。回挪走的名字。"""
    gone, removed = [], []
    for o in list(doc['objects']):
        if o.get('parent') or o.get('kind') in ('person', 'light', 'plane'):
            continue
        if any(k in str(o.get('name')) for k in KEEP):
            continue
        lo, hi = cmds.world_box(doc, o)
        if hi[2] - lo[2] > 2.4 or lo[2] > 2.0:   # 墙和吊在高处的东西（天花板、灯）不算挡站位的家具
            continue
        if lo[0] < c[0] + hx and hi[0] > c[0] - hx and lo[1] < c[1] + hy and hi[1] > c[1] - hy:
            removed.append((lo, hi))
            sc.remove_tree(doc, o['id'])
            gone.append(o['name'])
    for o in list(doc['objects']):   # 挪走的桌子配的椅子也拿走，不留一圈空椅子
        if o.get('parent') or not o.get('seats') or not removed or o.get('preset') not in ('椅子', '凳子'):
            continue
        lo, hi = cmds.world_box(doc, o)
        if any(lo[0] < rh[0] + 0.7 and hi[0] > rl[0] - 0.7 and lo[1] < rh[1] + 0.7 and hi[1] > rl[1] - 0.7 for rl, rh in removed):
            sc.remove_tree(doc, o['id'])
            gone.append(o['name'])
    for o in list(doc['objects']):   # 原来放在挪走的桌子上的东西（显示器、杯子）一起拿走，不留在半空
        if o.get('parent') or o.get('kind') in ('person', 'light', 'plane'):
            continue
        lo, hi = cmds.world_box(doc, o)
        cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
        if lo[2] > 0.3 and any(rl[0] <= cx <= rh[0] and rl[1] <= cy <= rh[1] and lo[2] >= rh[2] - 0.05 for rl, rh in removed):
            sc.remove_tree(doc, o['id'])
            gone.append(o['name'])
    return gone


def put_prop(doc, preset, name, pos, rot_z):
    tops = cmds.add_objects(doc, pr.find('props', preset)['objects'], (0, 0, 0), 0.0, name)
    grp = tops[0]
    grp.pop('silhouette', None)
    grp['pos'] = fr.rnd(pos)
    grp['rot'] = [0, 0, round(rot_z, 2)]
    return grp


def seat_person(doc, person, chair, color, pose='坐'):
    return cmds.add_person(doc, person, {'sit': chair['name'], 'pose': pose, 'color': color})[0]


def table_seats(doc, n, c):
    """布景里现成的一张桌子，周围有 n 把以上空椅子（会议室、咖啡馆、教室）：回 (桌子, 椅子名单)，没有就 None。离屋子中间近的先挑。"""
    tables = [o for o in doc['objects'] if not o.get('parent') and o.get('kind') == 'group' and '桌' in str(o.get('preset') or o.get('name'))]
    chairs = [o for o in doc['objects'] if not o.get('parent') and o.get('seats')]
    best = None
    for t in tables:
        lo, hi = cmds.world_box(doc, t)
        near = [ch for ch in chairs if (lambda b: b[0][0] < hi[0] + 0.8 and b[1][0] > lo[0] - 0.8 and b[0][1] < hi[1] + 0.8 and b[1][1] > lo[1] - 0.8)(cmds.world_box(doc, ch))]
        if len(near) >= n:
            d = math.hypot((lo[0] + hi[0]) / 2 - c[0], (lo[1] + hi[1]) / 2 - c[1])
            if best is None or d < best[0]:
                best = (d, t, near)
    return (best[1], best[2]) if best else None


def open_office_door(doc, door):
    # 给靠右墙的门留出实际通道。门板绕左侧铰链向里打开，墙在门洞两侧和上方保留。
    wall = next((o for o in doc['objects'] if o['name'] == '右墙' and o['kind'] == 'box'), None)
    if not wall or door['rot'][2] != 90:
        return False
    x, y, z = wall['pos']
    width, length, height = wall['size']
    center = door['pos'][1]
    if not (y - length / 2 < center - 0.5 < center + 0.5 < y + length / 2 and height > 2.15):
        return False
    for name, lo, hi, bottom in (('门侧墙', y - length / 2, center - 0.5, 0),
                                  ('门上墙', center - 0.5, center + 0.5, 2.1)):
        doc['objects'].append(dict(wall, id=sc.new_id(doc), name=name, pos=[x, (lo + hi) / 2, z + bottom],
                                   size=[width, hi - lo, height - bottom]))
    wall['pos'] = [x, (center + 0.5 + y + length / 2) / 2, z]
    wall['size'] = [width, y + length / 2 - center - 0.5, height]
    for part in sc.children(doc, door['id']):
        if part['name'] in ('门板', '把手'):
            a, b, h = part['pos']
            part.update(pos=[-0.46 - b, a + 0.46, h], rot=[0, 0, 90])
    return True


def stage(doc, cast, sit, enter, c, existing=None, office=False):
    """摆人。回 (主角 A, 对手 B, 走位说明)。"""
    pal = cmds.PALETTE
    color = {n: pal[i % len(pal)] for i, n in enumerate(cast)}
    standers = [n for n in cast if n not in sit]
    notes = []
    if sit and existing:
        anchor, chairs = existing   # 会议室、咖啡馆、车里这类现成的座位：人直接坐上去，不挪家具
        if anchor is not None:   # 椅子按绕桌子一圈的顺序排，相邻的人挨着坐、正反打的两个人隔着桌子
            tlo, thi = cmds.world_box(doc, anchor)
            tc = ((tlo[0] + thi[0]) / 2, (tlo[1] + thi[1]) / 2)
            chairs = sorted(chairs, key=lambda ch: math.atan2(sc.num3(ch['pos'])[1] - tc[1], sc.num3(ch['pos'])[0] - tc[0]))
            step = max(1, len(chairs) // len(sit))
            picks = [chairs[(i * step) % len(chairs)] for i in range(len(sit))]
        else:
            picks = chairs
        for i, name in enumerate(sit):
            pose = '开车' if picks[i].get('name') == '司机座' else ('坐着说话' if i == 0 else '坐')   # 坐在司机座上的人握着方向盘、看前面
            seat_person(doc, name, picks[i], color[name], pose)
        if len(sit) >= 2 and any(ch.get('name') == '司机座' for ch in picks):   # 车里：不开车的那位转头看着司机说话，司机看前面
            driver = sit[[ch.get('name') for ch in picks].index('司机座')]
            for name in sit:
                if name != driver:
                    o = sc.find(doc, name, ('person',))
                    o.setdefault('joints', {})['head'] = cmds.head_towards(doc, o, driver)
        a = sit[0]
        for i, name in enumerate(standers):
            target = sc.find(doc, a, ('person',))
            x, y, yaw, _ = cmds.near_spot(doc, target, '前', 0.35, 0.25)
            o = cmds.add_person(doc, name, {'at': f'{x},{y}', 'color': color[name]})[0]
            o['rot'] = [0, 0, cmds.yaw_towards(sc.num3(o['pos']), sc.num3(target['pos'])) or yaw]
        b = enter or (standers[0] if standers else sit[1])
    elif sit:
        if len(sit) == 1:
            desk = put_prop(doc, '书桌', '桌子', (c[0], c[1] + 0.2, 0), 180)          # 桌子正面朝镜头
            chair = put_prop(doc, '椅子', '椅子', (c[0], c[1] + 0.82, 0), 180)        # 椅子在桌后，坐的人面朝镜头
            seat_person(doc, sit[0], chair, color[sit[0]])
            anchor = desk
        elif len(sit) == 2:
            anchor = put_prop(doc, '方桌', '桌子', (c[0], c[1], 0), 0)
            for name, x, r in ((sit[0], -0.85, -90), (sit[1], 0.85, 90)):
                ch = put_prop(doc, '椅子', f'{name}的椅子', (c[0] + x, c[1], 0), r)
                seat_person(doc, name, ch, color[name], '坐着说话' if name == sit[0] else '坐')
        else:
            anchor = put_prop(doc, '长桌', '桌子', (c[0], c[1], 0), 0)
            spots = [(-0.8, -0.95, 0), (0.8, -0.95, 0), (-0.8, 0.95, 180), (0.8, 0.95, 180), (0, -0.95, 0), (0, 0.95, 180)]
            for name, (x, y, r) in zip(sit, spots):
                ch = put_prop(doc, '椅子', f'{name}的椅子', (c[0] + x, c[1] + y, 0), r)
                seat_person(doc, name, ch, color[name])
        a = sit[0]
        # 站着的人：站在第一个坐着的人脸对着的那边（隔着桌子），多个人往两边排开
        for i, name in enumerate(standers):
            target = sc.find(doc, a, ('person',))
            x, y, yaw, _ = cmds.near_spot(doc, target, '前', 0.35, 0.25)
            off = (0, 0.7, -0.7, 1.4, -1.4)[i % 5]
            o = cmds.add_person(doc, name, {'at': f'{x + off},{y}', 'color': color[name]})[0]
            o['rot'] = [0, 0, cmds.yaw_towards(sc.num3(o['pos']), sc.num3(target['pos'])) or yaw]
        b = enter or (standers[0] if standers else (sit[1] if len(sit) > 1 else None))
    else:
        n = len(standers)
        rings = {1: [(0, 0)], 2: [(-0.65, 0), (0.65, 0)], 3: [(-0.8, -0.3), (0.8, -0.3), (0, 0.8)], 4: [(-0.8, -0.5), (0.8, -0.5), (-0.8, 0.6), (0.8, 0.6)]}
        spots = rings.get(n) or [(1.1 * math.cos(2 * math.pi * i / n), 1.1 * math.sin(2 * math.pi * i / n)) for i in range(n)]
        for name, (x, y) in zip(standers, spots):
            cmds.add_person(doc, name, {'at': f'{c[0] + x},{c[1] + y},{c[2] if len(c) > 2 else 0}', 'color': color[name]})
        mid = (c[0] + sum(x for x, _ in spots) / n, c[1] + sum(y for _, y in spots) / n)
        for name, (x, y) in zip(standers, spots):
            o = sc.find(doc, name, ('person',))
            if n == 2:
                other = standers[1] if name == standers[0] else standers[0]
                o['rot'] = [0, 0, cmds.face_yaw(doc, sc.num3(o['pos']), other, o)]
            elif n > 1:
                o['rot'] = [0, 0, cmds.yaw_towards((c[0] + x, c[1] + y), mid) or 0]
            else:
                o['rot'] = [0, 0, 180]
        a = next((n_ for n_ in standers if n_ != enter), standers[0])
        b = enter if enter and enter != a else next((n_ for n_ in standers if n_ != a), None)
        anchor = None
    if enter:
        who = sc.find(doc, enter, ('person',))
        end = sc.num3(who['pos'])
        doors = [o for o in doc['objects'] if not o.get('parent') and '门' in str(o.get('name')) and o.get('kind') == 'group']
        opened = office and doors and open_office_door(doc, doors[0])
        if opened:
            dx, dy, _ = doors[0]['pos']
            start, where = (dx + 0.48, dy), '从门外穿过已打开的门'
        elif doors:
            sx, sy, _, _ = cmds.near_spot(doc, doors[0], '前', 0.2, 0.25, {who['id']})
            start, where = (sx, sy), f'从「{doors[0]["name"]}」内侧'
        else:
            start, where = (c[0] + 3.5, end[1] - 0.5), '从画面右边'
        who['pos'] = [start[0], start[1], 0.0]
        who['keys'] = []
        at = 0.3
        if opened:
            cmds.walk(doc, [enter], {'to': f'{dx - 0.64},{dy}', 'at': at, 'dur': 0.9})
            at += 0.9
        cmds.walk(doc, [enter], {'to': f'{end[0]},{end[1]}', 'at': at})
        partner = a if a != enter else b
        if partner:
            p = sc.find(doc, partner, ('person',))
            yaw = cmds.yaw_towards(end, sc.num3(p['pos']))
            last = who['keys'][-1]
            old = last['rot'][2]
            while yaw - old > 180:
                yaw -= 360
            while yaw - old < -180:
                yaw += 360
            who['keys'].append(dict(copy.deepcopy(last), t=round(last['t'] + 0.2, 3), rot=[0, 0, round(yaw, 2)]))   # 走到了转身对着说话的人
        notes.append(f'{enter}{where}走到谈话位置')
    return a, b, anchor, notes


def plan(cast, a, b, enter, shots, side_by_side=False):
    """镜头单：先交代全景，再正反打、近景。两个人并排朝同一边坐（车里、长椅）时没有地方从肩后拍，改成各自一个近景。"""
    others = [n for n in cast if n != a]
    if side_by_side and len(cast) == 2 and not enter:
        seq = [('两人中景', a, b, '两人中景'), ('斜侧近景', a, b, f'{a} 近景'), ('斜侧近景', b, a, f'{b} 近景'),
               ('特写', a, b, f'{a} 特写'), ('特写', b, a, f'{b} 特写')]
        return seq[:shots]
    if len(cast) >= 3:
        first = ('群像', a, ','.join(others), '进门全景' if enter else '群像')   # 三个人以上略俯着拍，谁也挡不住谁
    elif enter:
        first = ('全景', a, ','.join(others), '进门全景')
    else:
        first = ('两人中景', a, b, '两人中景')
    if len(cast) == 1:
        seq = [('全景', a, None, '全景'), ('中景', a, None, '中景'), ('近景', a, None, '近景'), ('特写', a, None, '特写')]
    elif len(cast) == 2 or enter:
        seq = [first, ('过肩', a, b, f'过{b}肩拍{a}'), ('过肩', b, a, f'过{a}肩拍{b}'), ('斜侧近景', a, b, f'{a} 近景'),
               ('斜侧近景', b, a, f'{b} 近景'), ('特写', a, b, f'{a} 特写')]
    else:
        seq = [first] + [('斜侧近景', n, None, f'{n} 近景') for n in cast] + [('全景', a, ','.join(others), '收尾全景')]
    return seq[:shots]


def dialogue(text, cast):
    lines = []
    for item in re.split(r'[;；\n]', str(text or '')):
        if not item.strip():
            continue
        parts = re.split('[:：]', item, maxsplit=1)
        if len(parts) != 2 or parts[0].strip() not in cast or not parts[1].strip():
            raise Bad('--lines 每句写成“人名:台词”，人名要在 --cast 里，句子用分号隔开。')
        who, words = (x.strip() for x in parts)
        if len(who) + len(words) > 60 or len(lines) >= 7:
            raise Bad('--lines 最多七句，每句连人名最多六十个字。')
        lines.append((who, words))
    return lines


def departure(doc, cast, leave, follow, lengths, exit_shots, turn_back):
    """离开到追赶连续拍。先转身，再让第二个人起步，机位始终在同一侧。"""
    actor = sc.find(doc, leave, ('person',))
    x, y, _ = actor['pos']
    direction = 1 if cast.index(leave) else -1
    t, d = sum(lengths[:-exit_shots]), sum(lengths[-exit_shots:])
    distance = min(5.0, d * 0.95, 2.4 * lengths[-1] if follow else 5.0)
    turn = min(0.6, lengths[-1] * 0.3) if turn_back else 0
    end = x + direction * distance
    cmds.walk(doc, [leave], {'at': t + 0.25, 'dur': d - 0.4 - turn, 'to': f'{end},{y}'})
    # 转身占四分之一秒，前一镜一直面对对方。
    actor['keys'][0]['t'] = round(t, 3)
    if follow:
        delay = d - lengths[-1]
        cmds.walk(doc, [follow], {'at': t + delay, 'dur': d - delay - 0.15,
                                  'to': f'{end - direction * 0.9},{y}', 'run': True})
        if turn_back:
            cmds.act(doc, [leave], {'at': t + d - turn - 0.15, 'dur': turn, 'turn': follow})


def argue(doc, sequence, lengths):
    # 在离开之前轮流说话，保留后续转身和跑步的关键帧。
    for i, (_, on, other, _) in enumerate(sequence):
        if not other:
            continue
        if i == 0 and sc.find(doc, other, ('person',)).get('pose') == '指':
            on, other = other, on
        for who, pose in ((on, '指' if i % 3 == 0 else '站着说话'), (other, '叉腰' if i % 2 == 0 else '站')):
            at = sum(lengths[:i])
            d = lengths[i]
            cmds.act(doc, [who], {'at': at, 'dur': min(0.24, d / 4), 'pose': pose})
            if who == on:
                cmds.act(doc, [who], {'at': at + d * 0.7, 'dur': min(0.22, d / 5), 'pose': '站'})


def conversation(doc, cast, sit, enter, notes):
    starts, _ = sc.shot_starts(doc)
    driver = next((n for n in cast if sc.find(doc, n, ('person',)).get('pose') == '开车'), None)
    if driver:
        rider = next(n for n in cast if n != driver)
        person = sc.find(doc, rider, ('person',))
        person['joints']['head'] = [0, 0, 0]
        cmds.act(doc, [rider], {'at': 0.0, 'dur': min(0.5, sc.dur(doc['shots'][0]) / 4), 'look': driver})
        notes.append(f'{driver}看路，{rider}转头说话')
    else:
        notes.append(f'{enter}站定后抬手说话' if enter else '两人轮流抬手说话')
    for i, (shot, start) in enumerate(zip(doc['shots'], starts)):
        if not i and enter:
            continue
        speaker = (shot['framing']['on'] or cast)[0]
        if driver:
            if i and speaker == driver:
                continue
            speaker = rider
        elif not i:
            speaker = cast[1] if len(starts) > 1 and doc['shots'][1]['framing']['on'][0] == cast[0] else cast[0]
        listener = next(n for n in cast if n != speaker)
        d = sc.dur(shot)
        rest = '坐' if speaker in sit else '站'
        if enter and speaker != enter:
            cmds.act(doc, [speaker], {'at': start, 'dur': min(0.3, d / 5), 'look': enter})
        cmds.act(doc, [speaker], {'at': start + d * 0.25, 'dur': min(0.25, d / 6), 'pose': rest + '着说话'})
        cmds.act(doc, [speaker], {'at': start + d * 0.75, 'dur': min(0.25, d / 6), 'pose': rest})
        if not driver:
            who = sc.find(doc, listener, ('person',))
            for offset, pitch in ((0.5, -14), (2 / 3, 0)):
                t = round(start + d * offset, 3)
                cmds.act(doc, [listener], {'at': t, 'dur': 0, 'look': speaker})
                key = next(k for k in who['keys'] if k['t'] == t)
                key['joints']['head'][0] += pitch


def quick(ctx, name, opts, save, film, check, contact=None):
    allowed = {'where', 'cast', 'sit', 'enter', 'shots', 'dur', 'first', 'rigs', 'on', 'lines', 'leave', 'follow',
               'argue', 'still', 'turn-back', 'hesitate', 'size', 'style', 'clean', 'no-film', 'twos', 'timeline', 'force'}
    for key in opts:
        if key not in allowed:
            raise Bad(f'quick 不认识 --{key}。用 previs quick help 看可用选项。')
    if opts.get('no-film') and opts.get('timeline'):
        raise Bad('--no-film 只搭场景。要放进剪辑请去掉 --no-film。')
    cast = names_of(opts.get('cast'))
    if not cast:
        raise Bad('--cast 写这场戏里的人，用逗号隔开，比如 --cast 主管,小陈。\n' + USAGE)
    if len(set(cast)) != len(cast) or len(cast) > 6:
        raise Bad('--cast 的名字不能重复，一场最多 6 个人。')
    sit = names_of(opts.get('sit'))
    for n in sit:
        if n not in cast:
            raise Bad(f'--sit 写的「{n}」不在 --cast 里。')
    enter = (names_of(opts.get('enter')) or [None])[0]
    if enter and enter not in cast:
        raise Bad(f'--enter 写的「{enter}」不在 --cast 里。')
    if enter and enter in sit:
        raise Bad(f'「{enter}」又坐着又从门口进来，二选一。要他进来再坐下，先这样出片，再用 walk 和 set pose=坐 改。')
    if enter and len(cast) < 2:
        raise Bad('--enter 要有另一个人在屋里等着，--cast 至少两个人。')
    lines = dialogue(opts.get('lines'), cast)
    rigs = names_of(opts.get('rigs'))
    subjects = names_of(opts.get('on'))
    if any(who not in cast for who in subjects):
        raise Bad('--on 每镜写一个出场人名。')
    if subjects and (lines or opts.get('leave')):
        raise Bad('台词和离场已经指定了拍谁，不能同时用 --on。')
    first = opts.get('first')
    leave, follow = opts.get('leave'), opts.get('follow')
    if lines and first and lines[0][0] != first:
        raise Bad('--first 和第一句台词的人名不一致。')
    if first and first not in cast:
        raise Bad('--first 要写 --cast 里的人名。')
    if follow and (not leave or follow == leave or follow not in cast):
        raise Bad('--follow 要和 --leave 一起用，写两个不同的出场人名。')
    if opts.get('argue') and (len(cast) != 2 or sit or enter or lines):
        raise Bad('--argue 用于两人站着争执。')
    if leave and (leave not in cast or len(cast) != 2 or enter or sit or lines or rigs):
        raise Bad('--leave 适合两个站着的人。要配进门、台词或自选机位，请用 walk 和 shot。')
    if opts.get('still') and (leave or enter or lines or opts.get('argue')):
        raise Bad('--still 用于静止对白，不能同时安排进门、台词、争执或离开。')
    durations = [cmds.num(x, '--dur', 0.5, 30) for x in names_of(opts.get('dur', '3'))]
    default = len(rigs) or len(subjects) or (len(lines) + 1 if lines else 0) or (len(durations) if len(durations) > 1 else 0)
    count = cmds.num(opts.get('shots', default or (5 if leave else 4 if enter else 3)), '--shots', 1, 8)
    shots = int(count)
    if count != shots or (subjects and len(subjects) != shots) or len(durations) not in (1, shots) or (rigs and len(rigs) != shots) or (lines and len(lines) + 1 != shots):
        raise Bad('镜数要是整数。--dur 写一个数或每镜一个数，--rigs 和 --on 各写每镜的机位和人名，--lines 每句一镜再加一镜开场。')
    hesitate, turn_back = opts.get('hesitate'), opts.get('turn-back')
    if (hesitate or turn_back) and not follow:
        raise Bad('犹豫和回身要搭配 --leave 和 --follow 使用。')
    if hesitate and shots < 4:
        raise Bad('单拍犹豫要给开场、离开、犹豫和追赶至少各留一镜。')
    if leave and (shots < 3 or min(durations) < 1):
        raise Bad('走开和追赶至少要三镜，每镜至少一秒。')
    lengths = durations * shots if len(durations) == 1 else durations
    p = sc.scene_path(ctx['work'], name)
    existing = p.is_file()
    if existing and not opts.get('force'):
        raise Bad(f'白模/{name}.json 已经有了。要整场重搭加 --force（旧的留在草稿区，undo 能找回）；只改一镜用 previs set {name} 镜2 rig=特写 再 previs film {name}。')
    doc = sc.blank(name)
    if existing:
        doc['_rev_read'] = doc['rev'] = sc.rev_of(sc.read_scene(p))
    where = opts.get('where') or '空地'
    sc_ = pr.find('scenes', where)
    doc['world'] = dict(sc.WORLD, **(sc_['scene'].get('world') or {}))
    objects = sc_['scene']['objects']
    office = sc_['id'] == 'office' and len(sit) == 1
    if office:
        # 单桌会客布局不生成工位组及其子物件。
        skip = {o['id'] for o in objects if o.get('preset') in ('书桌', '椅子', '显示器')}
        objects = [o for o in objects if o['id'] not in skip and o.get('parent') not in skip]
    cmds.add_objects(doc, objects)
    if opts.get('argue') and sc_.get('stage') == 'seats':
        raise Bad('固定座位布景不适用两人站着争执。')
    if leave and sc_['name'] not in ('街道', '空地', '公园'):
        raise Bad('走开需要留出一段直路。请用街道、空地或公园，室内用 walk 指定终点。')
    if not sit and sc_.get('stage') == 'seats':   # 车里这类布景没写 --sit 也让人坐现成的座位，不然会把方向盘、车顶挪走让人站着
        sit = [n for n in cast if n != enter]
    c = room_center(doc)
    c = (c[0], c[1] + (0.3 if where not in ('空地', '街道', '公园') else 0))
    platform = next((o for o in doc['objects'] if not o.get('parent') and o.get('name') == '舞台'), None)
    if platform is not None and not sit:   # 有舞台就让站着的人站到台上
        lo, hi = cmds.world_box(doc, platform)
        c = ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, hi[2])
    if sc_['id'] == 'street' and not sit:
        lo, hi = cmds.world_box(doc, sc.find(doc, '人行道'))
        c = (-9.0, (lo[1] + hi[1]) / 2, hi[2])
        if leave:
            c = (-19.0, c[1], c[2])
    standing = len(cast) - len(sit)
    hx, hy = ((1.1, 1.3) if len(sit) == 1 else (1.5, 0.8) if len(sit) == 2 else (2.1, 1.4)) if sit else (0.5 + 0.35 * standing, 0.4 + 0.25 * standing)
    existing = table_seats(doc, len(sit), c) if len(sit) >= 2 else None
    if not existing and sit and sc_.get('stage') == 'seats':   # 车里这类布景：直接坐现成的座位（前面的先坐），不另摆桌椅
        chairs = [o for o in doc['objects'] if not o.get('parent') and o.get('seats')]
        free = [(ch, i) for ch in chairs for i in range(len(ch['seats']))]
        if len(free) >= len(sit):
            existing = (None, [ch for ch, _ in free][:len(sit)])
    if existing or len(c) > 2:
        gone = []
    else:
        c = free_spot(doc, c, hx, hy)        # 先在屋子中间附近找一块本来就空着的地方
        gone = clear_stage(doc, c, hx, hy)   # 实在没有，才把站位那一块上的家具挪走
    a, b, _, notes = stage(doc, cast, sit, enter, c, existing, office)
    walk_end = 0.0
    if enter:
        walk_end = max(k['t'] for k in sc.find(doc, enter, ('person',))['keys'])
    made = []
    elapsed, frames, fps = 0.0, 0, doc.get('fps') or 24
    side_by_side = False
    if a and b:
        ppl = fr.people_at(doc, 0.0)
        if a in ppl and b in ppl:
            side_by_side = g.dot(ppl[a]['forward'], ppl[b]['forward']) > 0.7
    first = first or enter
    if first and first != a:
        a, b = first, a
    sequence = plan(cast, a, b, enter, shots, side_by_side)
    if sc_['id'] == 'street' and len(cast) == 2 and not sit and not enter and not rigs:
        sequence[0] = ('全景', a, b, '街道全景')
        if leave:
            car = sc.find(doc, '汽车')
            car['pos'] = [c[0] - 4.6, car['pos'][1], car['pos'][2]]
    while len(sequence) < shots:
        who = cast[(len(sequence) - 1) % len(cast)]
        sequence.append(('近景', who, None, f'{who} 近景'))
    if lines:
        for i, (who, words) in enumerate(lines, 1):
            partner = next((n for n in cast if n != who), None)
            rig = '过肩' if partner and not side_by_side else '斜侧近景'
            sequence[i] = (rig, who, partner, f'{who}说话')
            if 'dur' not in opts:
                lengths[i] = round(max(1.5, len(words) / 4 + 0.6), 2)
    exit_shots = 3 if hesitate else 2
    if leave:
        if follow and opts.get('argue') and shots >= 5 and not hesitate and 'dur' not in opts:
            # 从正反打各借一秒，留给转身和追赶，整场长度不变。
            lengths[1:3] = [2, 2]
            lengths[-2:] = [4, 4]
        departure(doc, cast, leave, follow, lengths, exit_shots, turn_back)
        ending = f'{follow}追上去' if follow else f'{leave}走远'
        if turn_back:
            ending += f'，{leave}回身'
        sequence[-exit_shots] = ('两人中景', cast[0], cast[1], f'{leave}转身走开')
        if hesitate:
            sequence[-2] = ('斜侧近景', follow, None, f'{follow}犹豫')
        sequence[-1] = ('两人中景', cast[0], cast[1], ending)
    if opts.get('argue'):
        for who in cast:
            pose = '指' if who == (follow or cast[0]) else '叉腰'
            # 只换开场姿势。set 会清掉刚排好的离场动作。
            sc.find(doc, who, ('person',)).update(pose=pose, joints=copy.deepcopy(pr.pose(pose)['joints']))
        argue(doc, sequence[:-exit_shots] if leave else sequence, lengths)
        if leave:
            waiting = next(n for n in cast if n != leave)
            cmds.act(doc, [waiting], {'at': sum(lengths[:-exit_shots]), 'dur': 0, 'pose': '站'})
    if hesitate:
        # 停一拍，低头再看向走远的人。起跑时间仍是最后一镜的开头。
        actor = sc.find(doc, follow, ('person',))
        for part, pitch in ((0.25, -16), (0.75, 0)):
            at = round(sum(lengths[:-2]) + lengths[-2] * part, 3)
            cmds.act(doc, [follow], {'at': at, 'dur': 0, 'look': leave})
            key = next(k for k in actor['keys'] if k['t'] == at)
            key['joints']['head'][0] += pitch
    for i, (rig, on, with_, title) in enumerate(sequence):
        if rigs:
            rig = rigs[i]
        if subjects:
            on = subjects[i]
            with_ = next((who for who in cast if who != on), None)
            if rig in ('全景', '群像'):
                with_ = ','.join(who for who in cast if who != on)
        if subjects or rigs:
            title = f'{on} {rig}'
        d = round(max(lengths[i], walk_end + 0.6), 2) if (i == 0 and enter) else lengths[i]
        o = {'dur': d, 'name': title}
        if office and enter and i == 0 and not rigs:
            o.update(angle=-20, lens=26, elev=6)
        if title == '街道全景':
            o.update(angle=42, elev=12, size='远景', lens=27)
        if not rigs and rig == '过肩':
            o['size'] = '中景'
        if side_by_side and rig == '两人中景':
            o['elev'] = 12
        elif not rigs and rig == '斜侧近景':
            # 并排座位之间用短焦靠近主角，避免把另一人的半张脸留在画边。
            o.update(size='近景', angle=35 if side_by_side else 48, elev=8)
            if side_by_side:
                o['lens'] = 28
            if hesitate and i == shots - 2 and cast.index(leave):
                o['side'] = '另一侧'
        s = cmds.make_shot(doc, rig, on, with_, o)
        if lines and i:
            s['caption'] = '：'.join(lines[i - 1])
        if leave and i in (shots - exit_shots, shots - 1):
            cmds.track_pair(doc, s, cast, sum(lengths[:i]), 1.25 if i == shots - exit_shots else 2.3)
        count = sc.frame_count(s, elapsed, fps)
        elapsed += sc.dur(s)
        frames += count
        made.append(f'{s["name"]} {count / fps:g} 秒' + (f'（{s.pop("_note")}）' if s.get('_note') else ''))
    if lines:
        starts, _ = sc.shot_starts(doc)
        for i, (who, _) in enumerate(lines, 1):
            actor = sc.find(doc, who, ('person',))
            if actor.get('pose') == '开车':
                continue
            rest = '坐' if who in sit else '站'
            cmds.act(doc, [who], {'at': starts[i], 'dur': 0.15, 'pose': rest + '着说话'})
            cmds.act(doc, [who], {'at': starts[i] + sc.dur(doc['shots'][i]) - 0.1, 'dur': 0.1, 'pose': rest})
    if len(cast) == 2 and not (lines or leave or opts.get('argue') or opts.get('still') or rigs):
        conversation(doc, cast, sit, enter, notes)
    if opts.get('still'):
        notes.append('人物保持原姿势，没有安排说话动作')
    save(doc)
    if callable(ctx.get('emit')):
        ctx['emit']('progress', stage='scene', shots=len(made))
    from .out import color_word
    total = frames / fps
    roles = '、'.join(f'{who}（{color_word(sc.find(doc, who, ("person",))["color"])}色）' for who in cast)
    head = (f'白模「{name}」搭好了：{sc_["name"]}，{roles}' + (f'，{"、".join(sit)}坐着' if sit and set(sit) != set(cast) else '都坐着' if sit else '')
            + (f'，{"，".join(notes)}' if notes else '') + (f'（站位那块地方原来的{"、".join(gone[:3])}{f"等 {len(gone)} 样" if len(gone) > 3 else ""}挪走了）' if gone else '') + '。'
            + f'\n{len(made)} 镜共 {total:g} 秒：' + '；'.join(f'{i + 1} {m}' for i, m in enumerate(made)) + '。')
    if office:
        head += '\n办公室用一张主桌和一把椅子，门口到桌前留空。'
    if gone:
        kept = [o['name'] for o in doc['objects'] if not o.get('parent') and o.get('kind') == 'group']
        if kept:
            head += '\n保留的主要道具有' + '、'.join(kept) + '。'
    if sc_['name'] == '车里':
        head += '\n车外背景固定。' + ('' if lines else '要标出台词可加 --lines。')
    if not opts.get('still'):
        speaking = []
        starts, _ = sc.shot_starts(doc)
        for n, (shot, start) in enumerate(zip(doc['shots'], starts), 1):
            performers = [o['name'] for o in doc['objects'] if o['kind'] == 'person' and
                          '说话' in str(sc.state_at(o, start + sc.dur(shot) / 2)['pose'])]
            if performers:
                speaking.append(f'镜{n}的{"、".join(performers)}')
        if speaking:
            head += '\n' + '、'.join(speaking) + '有说话手势。'
        elif not (leave or opts.get('argue')):
            head += '\n没有安排说话手势。'
    issues = check(doc)
    if callable(ctx.get('emit')):
        ctx['emit']('progress', stage='review', issues=len(issues))
    review = ('每镜抽查五个时刻，未发现明显遮挡、切头或越轴。请看联系表核对景别和动作。' if not issues
              else '程序抽查发现：' + ' '.join(issues) + f' 要改就 previs set {name} 镜N rig=… / angle=… / on=…，再 previs film {name}。')
    if opts.get('no-film'):
        return f'{head}\n{review}\n没出片（写了 --no-film）。出片：previs film {name}。'
    try:
        filmed = film(doc)
    except Bad as e:
        again = f'previs film {name}' + (' --timeline' if opts.get('timeline') else '')
        raise type(e)(f'{head}\n{review}\n{e}\n场景已经保存。先核对原任务和失败原因。确认要继续时用 {again}，不用重新搭景。') from e
    sheet = ''
    if contact:
        try:
            sheet = contact(doc)   # 顺手留一张联系表和每镜静帧，验收的人不用自己抽帧
        except Bad as e:
            return f'{head}\n{review}\n{filmed}\n联系表没画成。{e}'
    return f'{head}\n{review}' + (f'\n交片前请打开联系表核对每镜的首帧、中间帧和末帧：{sheet}。' if sheet else '') + f'\n{filmed}'
