"""调色命令的接入：cut filter（滤镜库、强度，在 filters.py）、cut color auto（一键调色）、cut color match（色彩匹配）、
cut color face（人脸补光）。写的都是时间线上已有的调色字段和蒙版，剪辑页和导出照同一套算，cut set 还能逐项改。"""
import re
import secrets

from . import color_solve as solve, colorkit, filters, grade
from .main import Bad

USAGE = ('cut color 集名 auto 片段或画面轨 …（一键调色：软件量画面，自己把曝光、白平衡、反差、饱和度调到合适）；'
         'cut color 集名 match 片段 … --to 参照片段（色彩匹配：这几段的亮度、反差、饱和度、偏色调成和参照那段一样）；'
         'cut color 集名 face 片段 [--amount 0 到 1]（人脸补光：认出人脸，在上面叠一层只照亮脸的补光，脸动了光跟着走）；'
         '都可加 [--why 为什么]')
EXAMPLE = 'cut color 第1集 auto v1 --why "把颜色调好看点"'
HOW = ('一键调色 cut color 集名 auto 片段（也可以写画面轨 v1，整条一起调，每段各量各的）：取这一段头、中、尾三帧，按剪辑页和导出同一套算式一样样试，'
       '把 light、temperature、tint、contrast、saturation、highlights、shadows 调到目标（亮度往中间拉、白平衡去掉偏色但留三成原来的冷暖、灰蒙蒙的加反差、'
       '溢出和死黑救回来、颜色淡的提一点、有人脸时脸不暗也不艳），写进片段，回话给目标和调前调后的数。重跑不会叠加；套了滤镜的照滤镜之后的样子量。'
       '色彩匹配 cut color 集名 match 片段 --to 参照片段：参照那段按它现在调好的样子量，这一段的亮度、反差、饱和度、冷暖、绿品调到和它一样，回话给两段差多少、调完还差多少。'
       '人脸补光 cut color 集名 face 片段 [--amount 0.5]：认出这一段里的人脸（每半秒看一次），在它上面一条画面轨叠一份同样的画面，'
       '只留脸那一圈（椭圆蒙版、羽化）并提亮、微暖，脸动了蒙版打关键帧跟着走，两段编成一组一起拖；--amount 越大越亮。认不出脸会说，'
       '可以加 --x 0.5 --y 0.4 手写脸的中心（占画面的几成）。回话给脸和背景调前调后的亮度。之后不想要就 cut rm 那段补光。')
FACE_STEP = 0.5    # 每隔几秒认一次脸
FACE_MAX = 24      # 一段最多认几次
AUTO_FRAMES = 3
SAY_MAX = 4


def register(COMMANDS, USAGE_, EXAMPLE_, HOW_, HOW_OF, ALIAS, OP_WORDS):
    COMMANDS['filter'] = filters.command
    COMMANDS['color'] = command
    USAGE_['filter'], EXAMPLE_['filter'], HOW_['filter'] = filters.USAGE, filters.EXAMPLE, filters.HOW
    USAGE_['color'], EXAMPLE_['color'], HOW_['color'] = USAGE, EXAMPLE, HOW
    HOW_OF['filter'] = ('filter', 'grade')
    HOW_OF['color'] = ('color', 'grade')
    for word in ('lut', 'filters', 'look', 'preset_filter', '滤镜'):
        ALIAS.setdefault(word, 'filter')
    for word in ('grade', 'colour', 'autocolor', 'auto_color', 'colormatch', 'color_match', 'match', 'relight', 'facelight', 'face_light', '调色'):
        ALIAS.setdefault(word, 'color')
    OP_WORDS.update(filter='set', color='set')


def args_of(argv):
    opts = dict(to='', why='', force=False, amount=0.5, x=None, y=None)
    rest, i = [], 0
    while i < len(argv):
        a = argv[i]
        key, eq, val = a.partition('=')
        if a == '--force':
            opts['force'] = True
        elif key in ('--to', '--why', '--amount', '--x', '--y'):
            if not eq:
                if i + 1 >= len(argv):
                    raise Bad(f'{a} 后面要写值。写法：{USAGE}')
                val = argv[i + 1]
                i += 1
            opts[key[2:]] = val
        elif a.startswith('--'):
            raise Bad(f'cut color 没有 {a} 这个选项。写法：{USAGE}')
        else:
            rest.append(a)
        i += 1
    for k, lo, hi in (('amount', 0.05, 1), ('x', 0, 1), ('y', 0, 1)):
        if opts[k] is None:
            continue
        try:
            opts[k] = float(opts[k])
        except (TypeError, ValueError):
            raise Bad(f'--{k} 写 {lo} 到 {hi} 的数，你写的是 {opts[k]!r}。') from None
        if not lo <= opts[k] <= hi:
            raise Bad(f'--{k} 写 {lo} 到 {hi} 的数，你写的是 {opts[k]}。' + ('（--x、--y 是脸的中心占画面宽、高的几成，左上角是 0,0）' if k != 'amount' else ''))
    if (opts['x'] is None) != (opts['y'] is None):
        raise Bad('--x 和 --y 要一起写（脸的中心占画面宽、高的几成，比如 --x 0.5 --y 0.4）。')
    return rest, opts


def pixels(work, doc, clip, n=AUTO_FRAMES, width=128):
    got = colorkit.frames(work, doc, clip, colorkit.spread_times(clip, n), width=width)
    if not got:
        raise Bad(f'{clip["id"]} 读不出画面（素材打不开，或者不是视频、图片），量不了。')
    return got


def base_params(work, clip, t):
    p = grade.params_at(clip, t)
    return p, (grade.read_cube(work, p['lut']) if p.get('lut') else None)


def keyed(clip, fields):
    return [k for k in (clip.get('keys') or {}) if k in fields]


# ---------- auto ----------

def solve_auto(work, doc, clip):
    got = pixels(work, doc, clip)
    t = got[len(got) // 2][0]
    p, cube = base_params(work, clip, t)
    rgb = np.concatenate([img.reshape(-1, 3) for _, img in got])
    mask = None
    big = colorkit.frames(work, doc, clip, [t], width=384)
    boxes = colorkit.faces(big[0][1]) if big else None
    if boxes:
        x0, y0, x1, y1 = boxes[0]
        masks = []
        for _, img in got:
            h, w = img.shape[:2]
            m = np.zeros((h, w), bool)
            m[int(y0 * h):max(int(y0 * h) + 1, int(y1 * h)), int(x0 * w):max(int(x0 * w) + 1, int(x1 * w))] = True
            masks.append(m.ravel())
        mask = np.concatenate(masks)
    pr = solve.Probe(p, rgb, cube, solve.AUTO_FIELDS, mask)
    return solve.auto(pr) + (len(got), pr.calls)


# ---------- match ----------

def ref_metrics(work, doc, clip):
    got = pixels(work, doc, clip)
    rgb = []
    for t, img in got:
        h, w = img.shape[:2]
        rgb.append(colorkit.graded(work, clip, img.reshape(-1, 3), t, w=w, h=h))
    return solve.metrics(np.concatenate(rgb))   # 偏色按参照自己调好的样子挑颜色不浓的像素


def solve_match(work, doc, clip, ref):
    got = pixels(work, doc, clip)
    t = got[len(got) // 2][0]
    p, cube = base_params(work, clip, t)
    rgb = np.concatenate([img.reshape(-1, 3) for _, img in got])
    now = solve.metrics(grade.apply(p, rgb, cube))
    pr = solve.Probe(p, rgb, cube, solve.MATCH_FIELDS)
    x, m0, m3 = solve.match(pr, ref, curves=not clip.get('curves'))
    return x, now, m3


# ---------- face ----------

def track_faces(work, doc, clip):
    """每半秒认一次脸：回 [(片段里第几秒, 中心 x, 中心 y, 宽, 高)]（占画面的几成），跟着最大的那张脸走。"""
    n = max(1, min(FACE_MAX, int(clip['duration'] / FACE_STEP) + 1))
    times = [clip['start'] + min(clip['duration'] - 1e-3, i * clip['duration'] / max(1, n - 1)) for i in range(n)] if n > 1 else [clip['start'] + clip['duration'] / 2]
    got = colorkit.frames(work, doc, clip, times, width=384)
    if not got:
        raise Bad(f'{clip["id"]} 读不出画面，认不了脸。')
    seen, last = [], None
    for t, img in got:
        boxes = colorkit.faces(img)
        if boxes is None:
            raise Bad('这台电脑的 Python 没装 OpenCV，认不了脸。可以加 --x 0.5 --y 0.4 手写脸的中心（占画面宽、高的几成）。')
        if not boxes:
            continue
        if last is None:
            b = boxes[0]
        else:
            b = min(boxes, key=lambda q: abs((q[0] + q[2]) / 2 - last[0]) + abs((q[1] + q[3]) / 2 - last[1]))
        cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
        if last is not None and abs(cx - last[0]) + abs(cy - last[1]) > 0.35:   # 跳到别处去了，多半认错了
            continue
        last = (cx, cy)
        seen.append((round(t - clip['start'], 3), cx, cy, b[2] - b[0], b[3] - b[1]))
    return seen, len(got)


def ellipse_alpha(h, w, m):
    """和剪辑页、导出一样的椭圆蒙版（model.js maskAlpha，不转角）：H×W 的留下几成。"""
    ys, xs = np.mgrid[0:h, 0:w]
    u = np.abs(((xs + 0.5) / w - m['x']) * 2 / m['w'])
    v = np.abs(((ys + 0.5) / h - m['y']) * 2 / m['h'])
    r = np.hypot(u, v)
    return np.clip((1 - r) / m['feather'], 0, 1) if m['feather'] > 0 else (r <= 1).astype(float)


BOOST = dict(light=0.5, shadows=0.4, temperature=0.1, highlights=-0.1)


def lit(clip, amount):
    """补光那一层在原来的调色上再加多少。"""
    out = {}
    for k, per in BOOST.items():
        v = (clip.get(k) or 0) + per * amount
        out[k] = round(max(-1, min(1, v)), 4)
    return out


# ---------- 命令 ----------

def command(work, me, argv):
    from . import ops
    colorkit.need_numpy()
    rest, opts = args_of(argv)
    if len(rest) < 3:
        raise Bad(f'写法：{USAGE}。例：{EXAMPLE}')
    episode, action, ids = rest[0], rest[1], rest[2:]
    action = {'自动': 'auto', '一键': 'auto', '匹配': 'match', '对齐': 'match', '补光': 'face', 'light': 'face', 'relight': 'face'}.get(action, action)
    if action not in ('auto', 'match', 'face'):
        if action.startswith('c_') or re.fullmatch(r'[vt]\d+', action):
            raise Bad(f'顺序是 cut color 集名 auto|match|face 片段。例：{EXAMPLE}')
        raise Bad(f'cut color 后面写 auto（一键调色）、match（和另一段对齐颜色，要加 --to 参照片段）或 face（人脸补光）。例：{EXAMPLE}')
    if action == 'match' and not opts['to']:
        raise Bad(f'色彩匹配要写跟哪一段对齐：cut color {episode} match {" ".join(ids)} --to 参照片段的编号（cut show {episode} 查）。')
    if action != 'match' and opts['to']:
        raise Bad('--to 只给 match 用。')
    if action != 'face' and (opts['x'] is not None or argv.count('--amount') or any(a.startswith('--amount=') for a in argv)):
        raise Bad('--amount、--x、--y 只给 face（人脸补光）用。')
    name, _, _ = ops.episode(work, episode)
    if action == 'face':
        return face_cmd(work, me, name, ids, opts)

    def plan(doc):
        picked = filters.targets(doc, ids)
        picked = [(t, c) for t, c in picked if c.get('media')]
        if not picked:
            raise Bad('写的是调节片段或者没有画面，没东西可量。写有素材的画面片段。')
        ref = None
        if action == 'match':
            rt, rc = ops.clip_of(doc, opts['to'])
            if rt.get('kind') != 'video' or not rc.get('media'):
                raise Bad(f'参照 {opts["to"]} 要是有画面的片段。')
            picked = [(t, c) for t, c in picked if c['id'] != rc['id']]
            if not picked:
                raise Bad('要调的和参照是同一段。')
            ref = ref_metrics(work, doc, rc)
        changes, said = [], []
        fields = solve.AUTO_FIELDS if action == 'auto' else solve.MATCH_FIELDS
        for i, (t, c) in enumerate(picked):
            if action == 'auto':
                x, m0, m3, aim, frames_n, calls = solve_auto(work, doc, c)
                head = f'{c["id"]}：量了 {frames_n} 帧、试了 {calls} 组参数。{aim}。'
                nums = f'调前→调后：{solve.line(solve.shown(m0), solve.shown(m3), True)}。'
            else:
                x, now, m3 = solve_match(work, doc, c, ref)
                d0, g0 = solve.gap(ref, now)
                d1, g1 = solve.gap(ref, m3)
                head = f'{c["id"]} 对齐 {opts["to"]}：'
                nums = (f'参照亮度 {ref["L"] * 100:.1f}、反差 {ref["spread"] * 100:.1f}、饱和度 {ref["sat"] * 100:.1f}、'
                        f'偏色 {solve.cast(ref["warm"] * 100, ref["green"] * 100)}；这一段调前 {solve.line(solve.shown(now), solve.shown(m3))}。'
                        f'和参照的差（亮度、反差、饱和度、冷暖、绿品）调前 {fmt(d0)}，合计 {g0}；调后 {fmt(d1)}，合计 {g1}。')
                if g1 > 6:
                    nums += '还差得比较多：两段内容差别大（一段天空一段室内这种），数对上了看着也未必一样，请抽帧看一眼。'
            fresh = {k: v for k, v in c.items() if k not in fields}
            fresh.update(x)
            old = {k: c[k] for k in fields if c.get(k)}
            if old:
                nums += '片段上原来的 ' + '、'.join(f'{k}={v}' for k, v in old.items()) + ' 换成了这次算的。'
            ks = keyed(c, fields)
            if ks:
                nums += f'注意 {"、".join(ks)} 打过关键帧，照关键帧走，这次算的那几样里它们不生效。'
            changes.append((t, c, fresh))
            set_words = '，'.join(f'{k}={grade_text(v)}' if isinstance(v, dict) else f'{k}={v:g}' for k, v in x.items()) or '不用改（已经在目标上）'
            if 'curves' in x:
                nums += '偏色差得太多，色温、色调拉满还不够，另外用了分通道曲线（curves）补；剪辑页「曲线」里能看到、能改。'
            said.append(head + f'写了 {set_words}。' + nums if i < SAY_MAX else f'{c["id"]}：写了 {set_words}。')
        tracks = list(dict.fromkeys(t['id'] for t, *_ in changes))

        def apply(d):
            for _, old, fresh in changes:
                tt, cc = ops.clip_of(d, old['id'])
                tt['clips'][tt['clips'].index(cc)] = fresh
        first = changes[0][1]
        tail = (f'\n不满意可以 cut set {name} 片段 键=值 逐项改（比如 saturation=0.1），或再加滤镜 cut filter {name} pick 片段。'
                if action == 'auto' else f'\n要再对一次（参照改过以后）照样跑这条；逐项改用 cut set {name} 片段 键=值。')
        return dict(what=('一键调色' if action == 'auto' else '色彩匹配') + f'（{len(changes)} 段）', track=tracks[0], clip=first['id'], at=first['start'],
                    dur=first['duration'], tracks=tracks, apply=apply, say=lambda d: '\n'.join(said) + tail + '\n' + ops.rev(d))
    return ops.step(work, me, name, 'color', plan, opts['why'], opts['force'], near=dict(clip=ids[0]))


def grade_text(v):
    """curves 这种结构的值写成 cut set 认的一行字。"""
    return ';'.join(f'{ch}:' + '/'.join(f'{a:g},{b:g}' for a, b in pts) for ch, pts in v.items())


def fmt(d):
    return '、'.join(f'{v:+.1f}' for v in d.values())


def face_cmd(work, me, name, ids, opts):
    from . import ops
    if len(ids) != 1:
        raise Bad(f'人脸补光一次给一段：cut color {name} face 片段。几段都要就一段一条。')

    def plan(doc):
        t, c = ops.clip_of(doc, ids[0])
        if t.get('kind') != 'video' or not c.get('media') or c.get('adjust'):
            raise Bad(f'{ids[0]} 不是有画面的片段，补不了光。')
        if t.get('hidden') or c.get('hidden'):
            raise Bad('画面已隐藏，请先显示再补光。')
        if opts['x'] is not None:
            seen, looked = [(0.0, opts['x'], opts['y'], 0.22, 0.3)], 0
            how = f'按你写的位置（横 {opts["x"]:g}、纵 {opts["y"]:g}）放的光，没有认脸'
        else:
            seen, looked = track_faces(work, doc, c)
            if not seen:
                raise Bad(f'{ids[0]} 看了 {looked} 帧都没认出正脸（侧脸、太小、太暗、戴口罩时认不出）。'
                          f'知道脸在哪就手写中心：cut color {name} face {ids[0]} --x 0.5 --y 0.4（占画面宽、高的几成，左上角是 0,0）。')
            how = f'看了 {looked} 帧，{len(seen)} 帧认出了脸'
        a = opts['amount']
        ws = [s[3] for s in seen]
        hs = [s[4] for s in seen]
        fw, fh = float(np.median(ws)), float(np.median(hs))
        mask = dict(shape='ellipse', x=round(seen[0][1], 4), y=round(seen[0][2], 4), w=round(min(1, fw * 1.9), 4), h=round(min(1, fh * 1.8), 4), feather=0.75)
        keys = {k: v for k, v in (c.get('keys') or {}).items() if k != 'volume'}
        xs, ys = [s[1] for s in seen], [s[2] for s in seen]
        moved = len(seen) > 1 and (max(xs) - min(xs) > 0.02 or max(ys) - min(ys) > 0.02)
        if moved:
            keys['mask.x'] = [[s[0], round(s[1], 4)] for s in seen]
            keys['mask.y'] = [[s[0], round(s[2], 4)] for s in seen]
        group = c.get('group') or 'g_' + secrets.token_hex(3)
        cid = ops.new_id(doc)
        layer = {k: v for k, v in c.items() if k not in ('id', 'keys', 'transition', 'volume', 'fade_in', 'fade_out', 'fade_in_from', 'fade_out_to', 'fade_in_curve', 'fade_out_curve', 'mask', 'blend', 'group', 'shot')}
        layer.update(id=cid, volume=0, mask=mask, group=group, **lit(c, a))
        if keys:
            layer['keys'] = keys
        # 放在原来那条轨正上面一条画面轨：那里这段时间空着就用，不然就在它上面新加一条「补光」轨
        idx = doc['tracks'].index(t)
        above = doc['tracks'][idx + 1] if idx + 1 < len(doc['tracks']) else None
        new_track = None
        if above is not None and above.get('kind') == 'video' and not above.get('hidden') and not above.get('locked'):
            try:
                ops.free(above, c['start'], c['duration'])
                target = above
            except Bad:
                target = None
        else:
            target = None
        if target is None:
            new_track = ops.track_edit(doc, 'add', 'video', '补光')
            new_track['keep_empty'] = False
            target = new_track
        # 量：中间那一刻，原来的样子 → 叠上补光
        said = ''
        got = colorkit.frames(work, doc, c, [c['start'] + c['duration'] / 2], width=256)
        if got:
            tm, img = got[0]
            h, w = img.shape[:2]
            px = img.reshape(-1, 3)
            o = colorkit.graded(work, c, px, tm, w=w, h=h)
            d = colorkit.graded(work, layer, px, tm, w=w, h=h)
            mk = dict(mask)
            if moved:
                rel = tm - c['start']
                mk['x'] = float(np.interp(rel, [s[0] for s in seen], xs))
                mk['y'] = float(np.interp(rel, [s[0] for s in seen], ys))
            al = ellipse_alpha(h, w, mk).reshape(-1, 1)
            comp = o * (1 - al) + d * al
            inner = al[:, 0] > 0.6
            outer = al[:, 0] < 0.01
            L0, L1 = solve.luma(o), solve.luma(comp)
            if inner.any() and outer.any():
                said = (f'量了第 {tm:.1f} 秒：脸那一圈亮度 {L0[inner].mean() * 100:.1f}→{L1[inner].mean() * 100:.1f}，'
                        f'背景 {L0[outer].mean() * 100:.1f}→{L1[outer].mean() * 100:.1f}（没动），脸比背景亮 {(L0[inner].mean() - L0[outer].mean()) * 100:+.1f}→{(L1[inner].mean() - L1[outer].mean()) * 100:+.1f}'
                        f'，脸那一圈高光溢出 {float((o[inner].max(1) >= 254 / 255).mean()) * 100:.1f}%→{float((comp[inner].max(1) >= 254 / 255).mean()) * 100:.1f}%。')
                if float((comp[inner].max(1) >= 254 / 255).mean()) > 0.05:
                    said += '脸上有一块亮到纯白了，--amount 调小一点再来（先 cut rm 这段补光）。'
        tid = target['id']

        def apply(dd):
            if new_track is not None:
                i = next(k for k, tr in enumerate(dd['tracks']) if tr['id'] == t['id'])
                dd['tracks'].insert(i + 1, new_track)
            tt, cc = ops.clip_of(dd, c['id'])
            if not cc.get('group'):
                tt['clips'][tt['clips'].index(cc)] = dict(cc, group=group)
            ops.place(ops.track_of(dd, tid), dict(layer))
        tracks = list(dict.fromkeys([t['id'], tid]))
        return dict(what=f'给 {c["id"]} 的人脸补光', track=tid, clip=c['id'], at=c['start'], dur=c['duration'], tracks=[x for x in tracks if x != (new_track or {}).get('id')], new=cid, apply=apply,
                    say=lambda dd: (f'补好了：{how}。补光是 {cid}，在 {tid}' + ('（新加的「补光」轨，就在原来那条上面）' if new_track else '') +
                                    f'，和 {c["id"]} 编成一组一起拖；只留脸那一圈（椭圆，宽 {mask["w"]:g}、高 {mask["h"]:g} 个画面，羽化 0.75），'
                                    f'在原来的调色上再提亮 light {BOOST["light"] * a:+.2f}、shadows {BOOST["shadows"] * a:+.2f}、微暖 temperature {BOOST["temperature"] * a:+.2f}'
                                    + ('，脸动了，蒙版位置打了 ' + str(len(seen)) + ' 个关键帧跟着走' if moved else '') + '。' + said +
                                    f'\n更亮或更淡：cut set {name} {cid} light=数；不要了：cut rm {name} {cid}。' + ops.rev(dd)))
    return ops.step(work, me, name, 'color', plan, opts['why'], opts['force'], near=dict(clip=ids[0]))


np = grade.np
