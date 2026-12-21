"""跟着画面里的人或东西走的几条命令。量法在 follow_core.py，摆法用 reply_measure.layout（和剪辑页、导出同一套）。

- cut face：认脸并逐帧跟踪，只量不改（给人打码用 post 打码 --face）。
- cut follow：贴纸、文字跟着人脸或框住的东西走，写进它们的 x、y（和 scale）关键帧。
- cut camera：智能运镜，画面自己放大、平移，让人一直在画面中间，四边不露底。
- cut reframe：智能横竖屏，另存一集换成竖屏（或别的画幅），主轨每段自己量主体、写好平移。
全部只写现有字段（关键帧），剪辑页里能逐项改；每个时刻的框存在 .creator/scratch/跟踪/ 给人核对。"""
import copy
import math
import re

from . import follow_core as core
from . import reply_measure as rm
from .main import Bad

USAGE = {
    'face': 'cut face 集名 片段编号 [--face 1|left|right|center|all] [--box x,y,w,h --at 秒]',
    'follow': 'cut follow 集名 贴纸或文字片段… --to 被跟的画面片段 [--face 1|left|right] [--box x,y,w,h --at 秒] [--offset 右,上] [--size] [--fit] [--replace]',
    'camera': 'cut camera 集名 片段编号… [--zoom 1.3] [--size] [--face 1|left|right] [--box x,y,w,h --at 秒] [--replace]',
    'reframe': 'cut reframe 集名 [--frame 1080x1920] [--name 新集名] [--face 1|left|right]',
}
EXAMPLE = {
    'face': 'cut face 第1集 c_ab12',
    'follow': 'cut follow 第1集 c_st01 --to c_ab12',
    'camera': 'cut camera 第1集 c_ab12',
    'reframe': 'cut reframe 第1集 --frame 1080x1920',
}
HOW = {
    'face': ('cut face 认脸并逐帧跟踪：回话给认到几个人、每个人哪几秒在、每 0.5 秒的框（占画面的几成），全部时刻的框存在 .creator/scratch/跟踪/。'
             '不是脸用 --box x,y,w,h 框住它：先 cut still 集名 --at 秒 看那一刻的画面，框的中心和宽高按那张图（画布）的几成写，--at 写同一个时间线秒。'
             '给人打码用 post 打码 素材 --face（逐帧认脸、像素马赛克、做完自己查露脸），做好的新素材再换进时间线。'),
    'follow': ('cut follow 让贴纸（画面轨上的图片）或文字跟着人脸走：先把贴纸、文字放到想要的位置（相对脸），软件照这个相对位置每一刻跟着脸挪，写成 x、y 关键帧。'
               '没摆过（还在画布正中）时贴纸放头顶、文字放下巴下面。--offset 右,上 直接写离脸中心多少像素（向右、向上为正）；'
               '--size 让大小跟着脸变（人走近变大）；--fit 把贴纸缩放到盖住整张脸（挡脸用）。不是脸用 --box 框住要跟的东西。'),
    'camera': ('cut camera 智能运镜：量这段里的人（或 --box 框住的东西），放大 --zoom 倍（默认 1.3）再逐刻平移，让人一直在画面中间、头顶留一点空，四边不露底；'
               '--size 让镜头跟着人推拉（人走远就推近，保持人在画面里一样大）。已经有位置、大小关键帧的要加 --replace。'
               '回话给改前改后人离画面中心多少像素、有几刻顶到边走不过去。'),
    'reframe': ('cut reframe 智能横竖屏：另存一集（默认叫 集名_竖屏，原来那集不动），画布换成 --frame（默认 1080x1920），主轨每段画面放大铺满，'
                '再按每段自己量出的人脸（没脸就跟画面里东西最多的那块）逐刻平移，人始终在画面里。'
                '回话给每段用的是什么、人在画面里的时刻占几成（和直接居中裁比）。字幕位置照旧，换行会变多，出片前看一眼。'),
}


def register(COMMANDS, USAGE_, EXAMPLE_, HOW_, HOW_OF, ALIAS, OP_WORDS):
    for op, fn in (('face', cmd_face), ('follow', cmd_follow), ('camera', cmd_camera), ('reframe', cmd_reframe)):
        COMMANDS[op] = fn
        USAGE_[op], EXAMPLE_[op], HOW_[op] = USAGE[op], EXAMPLE[op], HOW[op]
        HOW_OF[op] = op
    for word, op in (('faces', 'face'), ('track_face', 'face'), ('facetrack', 'face'), ('人脸', 'face'),
                     ('tracking', 'follow'), ('stick', 'follow'), ('attach', 'follow'), ('跟踪', 'follow'), ('贴纸跟踪', 'follow'), ('文字跟踪', 'follow'),
                     ('autocam', 'camera'), ('auto_follow', 'camera'), ('smart_camera', 'camera'), ('运镜', 'camera'), ('智能运镜', 'camera'),
                     ('reformat', 'reframe'), ('vertical', 'reframe'), ('portrait', 'reframe'), ('横转竖', 'reframe'), ('竖屏', 'reframe'), ('智能画幅', 'reframe')):
        ALIAS.setdefault(word, op)
    OP_WORDS.update(face='set', follow='set', camera='set', reframe='new')


# ---------- 参数 ----------

def common(op):
    from .ops import parser
    p = parser(op)
    p.add_argument('ids', nargs='*')
    p.add_argument('--face', default='')
    p.add_argument('--box', default='')
    p.add_argument('--at', default='')
    return p


def box_of(text):
    if not text:
        return None
    parts = [x for x in re.split(r'[,，\s]+', text.strip()) if x]
    try:
        vals = [float(x) for x in parts]
    except ValueError:
        vals = []
    if len(vals) != 4 or not all(0 <= v <= 1 for v in vals) or vals[2] < 0.01 or vals[3] < 0.01:
        raise Bad(f'--box 写 x,y,w,h 四个 0 到 1 的数：框的中心横、竖占画面的几成，宽、高占画面的几成（比如 --box 0.5,0.4,0.2,0.3）。你写的是 {text!r}。')
    return tuple(vals)


def face_of(text):
    t = (text or '').strip().lower()
    if t and not (t.isdigit() or t in ('left', 'right', 'center', 'all', 'main', 'biggest')):
        raise Bad(f'--face 写 1、2…（第几个人）、left、right、center 或 all，你写的是 {text!r}。')
    return t


def seconds(text, what):
    if text in ('', None):
        return None
    try:
        v = float(text)
    except ValueError:
        raise Bad(f'{what} 写时间线上的秒数（和 cut still --at 一样），你写的是 {text!r}。') from None
    if not 0 <= v < 1e5:
        raise Bad(f'{what} 写 0 以上的秒数。')
    return v


def peek(work, name):
    from .ops import episode, load_doc
    name, rel, path = episode(work, name)
    return name, load_doc(path, rel)


def picture_clip(doc, cid, what='被跟的'):
    from .ops import clip_of
    t, c = clip_of(doc, cid)
    if t.get('kind') != 'video' or not c.get('media') or c.get('solid') or c.get('adjust'):
        raise Bad(f'{cid} 不是有素材的画面片段。{what}要是画面轨上的视频或图片（cut show 集名 看编号）。')
    return t, c


def with_media(work, doc, rel):
    """reply_measure.layout 要知道素材多大：文件里没记就现量一下记进这一份（只在内存里）。"""
    from . import ops
    if not ops.known(doc, rel):
        info = ops.probe(ops.project_entry(work, rel))
        if not info or not info.get('width'):
            raise Bad(f'{rel} 读不出画面大小。')
        ops.remember(doc, rel, info)
    return ops.known(doc, rel)


def geometry(c):
    keep = ('x', 'y', 'scale', 'rotation', 'flip_h', 'flip_v', 'crop', 'media', 'in', 'speed', 'duration', 'start', 'reverse', 'freeze')
    return {k: c.get(k) for k in keep} | {'keys': {k: v for k, v in (c.get('keys') or {}).items() if k in ('x', 'y', 'scale', 'rotation')}}


def unchanged(doc, cid, snap):
    from .ops import clip_of
    try:
        _, c = clip_of(doc, cid)
    except Bad:
        raise Bad(f'量的时候 {cid} 被删了，这一步没改。用 cut show 看一眼再做。') from None
    if geometry(c) != snap:
        raise Bad(f'量的时候有人改了 {cid}（位置、大小、入点或长度），这一步没改，免得按旧的样子写。再发一次同样的命令就行。')
    return c


def measure_clip(work, doc, clip, a, *, span=None, fallback=False, window_s=0.5):
    box, st, d = box_of(a.box), float(clip['start']), float(clip['duration'])
    at = seconds(a.at, '--at')
    if box is not None:
        at = st if at is None else at
        if not st - 1e-6 <= at <= st + d + 1e-6:
            raise Bad(f'--at {s2(at)} 不在 {clip["id"]} 上（它在时间线 {s2(st)}–{s2(st + d)} 秒）。--at 写时间线秒，和 cut still --at 同一个数。')
        box = canvas_box(work, doc, clip, box, at)
    return core.measure(work, doc, clip, box=box, box_at=(st if at is None else at) - st, face=face_of(a.face), span=span, fallback=fallback, window_s=window_s)


def canvas_box(work, doc, clip, box, at):
    """--box 是在 cut still 那张图（画布）上框的：换成这段素材自己画面里的几成（片段放大过、挪过、裁过、翻过都照剪辑页的摆法换）。"""
    with_media(work, doc, clip['media'])
    L = rm.layout(doc, clip, at)
    if L is None or L['w'] <= 0 or L['h'] <= 0:
        return box
    W, H, _ = rm.canvas_of(doc)
    u, v = rm.to_local(L, box[0] * W, box[1] * H)
    w, h = box[2] * W / L['w'], box[3] * H / L['h']
    if not (0 <= u <= 1 and 0 <= v <= 1):
        raise Bad(f'--box 的中心在 {clip["id"]} 的画面外面（那一刻这段画面没盖到那儿）。先 cut still 集名 --at {s2(at)} 看一眼再框。')
    return u, v, min(1.0, max(0.01, w)), min(1.0, max(0.01, h))


def pct(n, d):
    return f'{round(100 * n / d)}%' if d else '0%'


def s2(v):
    return f'{v:.2f}'.rstrip('0').rstrip('.')


def where(track, clip):
    """几处没认到（时间线秒）。"""
    spans = track.lost_spans()
    if not spans:
        return '每个时刻都认到了'
    st = float(clip['start'])
    words = '、'.join(f'{s2(st + a)}–{s2(st + b)} 秒' for a, b in spans[:5])
    return f'{len(spans)} 段没认到（{words}{"等" if len(spans) > 5 else ""}），这几段按前后直线补上'


def table(track, clip, every=0.5, most=16):
    """每 every 秒一行的框，给回话里核对。"""
    rows, last = [], -1e9
    st = float(clip['start'])
    for t, r, b in zip(track.times, track.raw, track.boxes):
        if t - last >= every - 1e-6:
            rows.append(f'{s2(st + t)}s:({b[0]:.3f},{b[1]:.3f},{b[2]:.3f}x{b[3]:.3f}){"" if r is not None else "补"}')
            last = t
    more = len(rows) > most
    return ' '.join(rows[:most]) + (f' …共 {len(rows)} 行' if more else '')


# ---------- cut face ----------

def cmd_face(work, me, argv):
    p = common('face')
    p.add_argument('--cover', action='store_true')
    p.add_argument('--blur', default='')
    a = p.parse_args(argv)
    if len(a.ids) != 1:
        raise Bad(f'写一个画面片段编号。写法：{USAGE["face"]}。例：{EXAMPLE["face"]}')
    if a.cover or a.blur:
        raise Bad('cut face 只认脸、量位置，不打码：时间线上叠一层模糊，原画面带晃动特效、转场、渐显时码会对不上，近景的脸也糊不够。'
                  '给人打码用 post 打码 素材 --face（逐帧认脸、像素马赛克，做完自己逐帧查露脸），做好的新素材再换进时间线。')
    name, doc = peek(work, a.episode)
    track_obj, clip = picture_clip(doc, a.ids[0])
    tr = measure_clip(work, doc, clip, a)
    saved = core.save(work, name, clip, tr)
    who = '框住的东西' if tr.how == 'box' else '脸'
    n_people = len(tr.others) if face_of(a.face) == 'all' else None
    lines = [(tr.note + '\n' if tr.note else '')
             + f'{clip["id"]} 量了 {len(tr.times)} 个时刻（每秒约 {s2(len(tr.times) / max(1e-6, float(clip["duration"])))} 次），'
             + (f'认到 {n_people} 个人，' if n_people is not None else '')
             + f'{who}认到 {tr.found} 个时刻（{pct(tr.found, len(tr.times))}），{where(tr, clip)}；平滑后的中心离每一刻实测最多 {tr.drift():.0f} 像素（素材原大的像素）。',
             f'每 0.5 秒的{who}框（中心横,竖,宽x高，占画面的几成，时间是时间线秒）：{table(tr, clip)}',
             f'全部时刻的框：{saved}。']
    lines.append('只量没改时间线。要给人打码用 post 打码 素材 --face；要让贴纸、文字跟着走用 cut follow；要让画面跟着人走用 cut camera。')
    return '\n'.join(lines)


# ---------- 画布上的位置 ----------

def canvas_points(doc, base, tr, T):
    """被跟的东西在时间线第 T 秒落在画布哪儿：(X, Y, 宽像素, 高像素)，Y 向下。"""
    L = rm.layout(doc, base, T)
    if L is None:
        return None
    u, v, w, h = tr.at(T - float(base['start']))
    X, Y = rm.to_canvas(L, u, v)
    return X, Y, w * L['w'], h * L['h']


def text_height(doc, c):
    W, H, _ = rm.canvas_of(doc)
    size = rm.num(c.get('size'), 7.2) or 7.2
    lines = max(1, str(c.get('text') or '').count('\n') + 1)
    return size / 7.2 * 54 * min(W, H) / 1080 * 1.25 * lines * rm.num(c.get('scale'), 1)


def own_height(doc, t, c, T):
    if t.get('kind') == 'text':
        return text_height(doc, c)
    L = rm.layout(doc, c, T)
    return L['h'] if L else 0


def cmd_follow(work, me, argv):
    from . import ops
    p = common('follow')
    p.add_argument('--to', default='')
    p.add_argument('--offset', default='')
    p.add_argument('--size', action='store_true')
    p.add_argument('--fit', action='store_true')
    p.add_argument('--replace', action='store_true')
    a = p.parse_args(argv)
    if not a.ids:
        raise Bad(f'写要跟着走的贴纸或文字片段编号。写法：{USAGE["follow"]}。例：{EXAMPLE["follow"]}')
    if not a.to:
        raise Bad(f'用 --to 写被跟的那段画面（人所在的视频片段编号）。例：{EXAMPLE["follow"]}')
    if face_of(a.face) == 'all':
        raise Bad('跟着走只能跟一个人：--face 写 1、2、left、right 或 center。')
    off = None
    if a.offset:
        try:
            off = tuple(float(x) for x in re.split(r'[,，]', a.offset))
        except ValueError:
            off = ()
        if len(off) != 2:
            raise Bad('--offset 写 右,上 两个数：离被跟的东西中心向右、向上各多少像素（画布像素，向左、向下写负数），比如 --offset 0,180。')
    if a.fit and (a.offset or a.size):
        raise Bad('--fit 是盖住整张脸（放在脸中间、大小跟着脸），不用再写 --offset、--size。')
    name, doc = peek(work, a.episode)
    bt, base = picture_clip(doc, a.to)
    with_media(work, doc, base['media'])
    movers = []
    for cid in dict.fromkeys(a.ids):
        if cid == base['id']:
            raise Bad(f'{cid} 就是被跟的那段。要让画面自己跟着人走用 cut camera。')
        t, c = ops.clip_of(doc, cid)
        if t.get('kind') not in ('video', 'text'):
            raise Bad(f'{cid} 是声音片段，没有位置可跟。')
        if t.get('kind') == 'video' and c.get('media'):
            with_media(work, doc, c['media'])
        a0, a1 = max(float(c['start']), float(base['start'])), min(float(c['start']) + float(c['duration']), float(base['start']) + float(base['duration']))
        if a1 - a0 < 0.05:
            raise Bad(f'{cid}（{s2(c["start"])}–{s2(float(c["start"]) + float(c["duration"]))} 秒）和被跟的 {base["id"]}（{s2(base["start"])}–'
                      f'{s2(float(base["start"]) + float(base["duration"]))} 秒）在时间线上没有重叠，跟不了。先把它挪到那段画面上面。')
        if set(c.get('keys') or {}) & {'x', 'y'} and not a.replace:
            raise Bad(f'{cid} 已经有位置关键帧了，要盖掉加 --replace。')
        movers.append((t, c, a0, a1))
    lo, hi = min(m[2] for m in movers), max(m[3] for m in movers)
    tr = measure_clip(work, doc, base, a, span=(lo - float(base['start']), hi - float(base['start'])))
    saved = core.save(work, name, base, tr)
    W, H, _ = rm.canvas_of(doc)
    who = '框住的东西' if tr.how == 'box' else '脸'
    plans, report = [], []
    for t, c, a0, a1 in movers:
        Ts = [float(base['start']) + x for x in tr.times if a0 - 1e-6 <= float(base['start']) + x <= a1 + 1e-6] or [a0]
        pts = [canvas_points(doc, base, tr, T) for T in Ts]
        if any(q is None for q in pts):
            raise Bad(f'{base["id"]} 的摆放算不出来（素材大小不知道），跟不了。')
        X0, Y0, fw0, fh0 = pts[0]
        kind = t.get('kind')
        side = None   # 没摆过时：每一刻按那一刻的脸高放到头顶（贴纸）或下巴下面（字），脸变大字不压脸
        if a.fit:
            dx, dy = 0.0, 0.0
        elif off is not None:
            dx, dy = off[0], -off[1]
        elif placed(c, a0, X0, Y0, fh0, W, H):
            cx = W / 2 + rm.value_at(c, 'x', a0) * W / 2
            cy = H / 2 - rm.value_at(c, 'y', a0) * H / 2
            dx, dy = cx - X0, cy - Y0   # 照它现在离脸多远跟着走
        else:
            oh = own_height(doc, t, c, a0)
            side = 1 if kind == 'text' else -1
            dx, dy = 0.0, (fh0 / 2 + oh / 2 + 0.05 * fh0) * side
        xs, ys, ss = [], [], []
        base_scale = rm.value_at(c, 'scale', a0) or 1   # 有大小关键帧时按那一刻的大小，不按静态的 scale
        if a.fit:
            if kind == 'text':
                raise Bad('--fit 是让贴纸盖住脸，文字用 --size。')
            L = rm.layout(doc, c, a0)
            if not L or L['w'] <= 0:
                raise Bad(f'{c["id"]} 的大小算不出来。')
            fit_w, fit_h = L['w'] / base_scale, L['h'] / base_scale   # scale 为 1 时贴纸多大
        out_of = 0
        for T, (X, Y, fw, fh) in zip(Ts, pts):
            if side is not None:
                grow = fw / max(1e-6, fw0) if a.size else 1.0   # --size 时字、贴纸跟着变大，离脸的距离也按变大后的高算
                dy = (fh / 2 + oh * grow / 2 + 0.05 * fh) * side
            xs.append((X + dx - W / 2) / (W / 2))
            ys.append((H / 2 - (Y + dy)) / (H / 2))
            if a.fit:   # 宽、高都要盖住：侧脸变窄时照高算，不缩小露出上下
                ss.append(1.3 * max(fw / fit_w, fh / fit_h))
            elif a.size:
                ss.append(base_scale * fw / max(1e-6, fw0))
            if not (0 <= X + dx <= W and 0 <= Y + dy <= H):
                out_of += 1
        dy = (fh0 / 2 + oh / 2 + 0.05 * fh0) * side if side is not None else dy
        rel = [T - float(c['start']) for T in Ts]
        kx, ex = core.keys_for(rel, xs, 1.5 / (W / 2))
        ky, ey = core.keys_for(rel, ys, 1.5 / (H / 2))
        keys = {'x': kx, 'y': ky}
        if ss:
            keys['scale'], _ = core.keys_for(rel, ss, 0.004)
        plans.append((c['id'], keys, geometry(c)))
        steps = [math.hypot((xs[k] - xs[k - 1]) * W / 2, (ys[k] - ys[k - 1]) * H / 2) for k in range(1, len(xs))]
        report.append(f'{c["id"]}（{"文字" if kind == "text" else "贴纸"}）：离{who}中心 右 {round(dx)}、{"下" if dy >= 0 else "上"} {round(abs(dy))} 像素，'
                      f'{s2(a0)}–{s2(a1)} 秒走了 {round(sum(steps))} 像素（横向 {round(min(xs) * W / 2)} 到 {round(max(xs) * W / 2)}），'
                      f'写了 {len(kx)} 个 x、{len(ky)} 个 y 关键帧' + (f'、{len(keys["scale"])} 个大小关键帧' if ss else '')
                      + f'，抽稀后和逐刻算的位置最多差 {s2(max(ex * W / 2, ey * H / 2))} 像素'
                      + (f'；有 {out_of} 个时刻中心跑出了画布' if out_of else '') + '。')

    def plan(d):
        unchanged(d, base['id'], geometry(base))
        touched = []
        for cid, keys, snap in plans:
            unchanged(d, cid, snap)
            t2, _ = ops.clip_of(d, cid)
            if t2.get('locked'):
                raise Bad(f'{ops.label(t2)} {ops.lock_words(t2)}，改不了。')
            touched.append(t2['id'])

        def apply(d2):
            for cid, keys, _ in plans:
                _, c2 = ops.clip_of(d2, cid)
                c2['keys'] = {k: v for k, v in (c2.get('keys') or {}).items() if k not in keys} | keys
            return d2
        return dict(what=f'让 {"、".join(x[0] for x in plans)} 跟着 {base["id"]} 里的{who}走', track=touched[0], clip=plans[0][0], tracks=list(dict.fromkeys(touched)),
                    apply=apply, say=lambda d3: '跟上了。' + ops.rev(d3) + f'核对：cut still {name} --at {s2(lo)},{s2((lo + hi) / 2)},{s2(hi - 0.05)}。')
    said = ops.step(work, me, name, 'follow', plan, a.why, a.force, near=dict(clip=plans[0][0]))
    head = (tr.note + '\n' if tr.note else '') + f'{base["id"]} 里的{who}量了 {len(tr.times)} 个时刻，认到 {tr.found} 个（{pct(tr.found, len(tr.times))}），{where(tr, base)}；平滑后离实测最多 {tr.drift():.0f} 像素（素材像素）。逐刻的框：{saved}。'
    return head + '\n' + '\n'.join(report) + '\n' + said


def placed(c, a0, X0, Y0, fh0, W, H):
    """贴纸、文字是不是已经照着脸摆过：有位置关键帧，或者摆在脸附近（离脸中心不超过三张脸高、也不超过画布高的 35%）。
    字幕轨默认放在画面下部、剪辑页存过的默认位置都不算摆过，照没摆过放到头顶或下巴下面。"""
    if (c.get('keys') or {}).get('x') or (c.get('keys') or {}).get('y'):
        return True
    if abs(rm.num(c.get('x'))) < 1e-6 and abs(rm.num(c.get('y'))) < 1e-6:
        return False
    cx = W / 2 + rm.value_at(c, 'x', a0) * W / 2
    cy = H / 2 - rm.value_at(c, 'y', a0) * H / 2
    return math.hypot(cx - X0, cy - Y0) <= min(3 * fh0, 0.35 * H)


# ---------- 运镜和横竖屏共用 ----------

def follow_cam(doc, c, tr, zoom, keep_size, W, H, target_y):
    """给画面片段 c 算一串 (片段秒, scale, x, y)：放大 zoom（在铺满画布的基础上）、让主体落在画布 (W/2, target_y·H)，每刻钳住不露底。
    回 (样本, 顶到边的时刻数, 改前偏离, 改后偏离)，偏离是主体中心离目标点多少像素的列表。"""
    size = rm.media_size(doc, c)
    k = c.get('crop') if isinstance(c.get('crop'), dict) else {}
    sw, sh = size[0] * (1 - rm.num(k.get('l')) - rm.num(k.get('r'))), size[1] * (1 - rm.num(k.get('t')) - rm.num(k.get('b')))
    fit = min(W / sw, H / sh)
    cover = max(W / (sw * fit), H / (sh * fit))
    rows, clamped, before, after = [], 0, [], []
    w0 = None
    st = float(c['start'])
    for tc, b in zip(tr.times, tr.boxes):
        u, v = b[0], b[1]
        if c.get('flip_h'):
            u = 1 - u
        if c.get('flip_v'):
            v = 1 - v
        S = cover * zoom
        if keep_size and tr.how != 'busy' and b[2] > 0:
            w0 = w0 or b[2]
            S = min(cover * 3, max(cover * 1.02, cover * zoom * w0 / b[2]))
        dw, dh = sw * fit * S, sh * fit * S
        x = -(u - 0.5) * dw * 2 / W
        y = (v - 0.5) * dh * 2 / H + ((1 - 2 * target_y) if tr.how == 'face' else 0.0)
        mx, my = max(0.0, (dw - W) / W), max(0.0, (dh - H) / H)
        cx, cy = min(mx, max(-mx, x)), min(my, max(-my, y))
        if abs(cx - x) * W / 2 > 2:   # 只数横向：竖向多半只是头顶留空够不着（人本来就在画面上部），不算跟不上
            clamped += 1
        rows.append((tc, S, cx, cy))
        L0 = rm.layout(doc, c, st + tc)
        ty = target_y * H if tr.how == 'face' else H / 2
        if L0:
            X0, Y0 = rm.to_canvas(L0, b[0], b[1])
            before.append(math.hypot(X0 - W / 2, Y0 - ty))
        X1, Y1 = W / 2 + cx * W / 2 + (u - 0.5) * dw, H / 2 - cy * H / 2 + (v - 0.5) * dh
        after.append(math.hypot(X1 - W / 2, Y1 - ty))
    return rows, clamped, before, after


def cam_keys(rows, W, H, base_keys, tight=False):
    ts = [r[0] for r in rows]
    keys = {k: v for k, v in (base_keys or {}).items() if k not in ('x', 'y', 'scale')}
    ks, _ = core.keys_for(ts, [r[1] for r in rows], 0 if tight else 0.002)
    kx, ex = core.keys_for(ts, [r[2] for r in rows], 0 if tight else 1.0 / (W / 2))
    ky, ey = core.keys_for(ts, [r[3] for r in rows], 0 if tight else 1.0 / (H / 2))
    if len({round(k[1], 4) for k in ks}) == 1:
        ks = [ks[0]]
    keys.update(scale=ks, x=kx, y=ky)
    return keys, max(ex * W / 2, ey * H / 2)


def filled_check(doc, c, keys, times):
    """写好以后逐刻用 reply_measure 的摆法核一遍画布是不是都铺满：回没铺满的时刻数。"""
    probe = dict(c, keys=keys)
    W, H, _ = rm.canvas_of(doc)
    bad = 0
    for tc in times:
        L = rm.layout(doc, probe, float(c['start']) + tc)
        if not L or not rm.fills(L, None, W, H):
            bad += 1
    return bad


def stats(xs):
    return (f'平均 {round(sum(xs) / len(xs))}、最多 {round(max(xs))} 像素') if xs else '没量到'


def check_cam(c, replace, ops):
    if rm.num(c.get('rotation')) % 360 or (c.get('keys') or {}).get('rotation'):
        raise Bad(f'{c["id"]} 转过角度，跟随运镜不做转过的画面。先 cut set 集名 {c["id"]} rotation=0。')
    if set(c.get('keys') or {}) & {'x', 'y', 'scale'} and not replace:
        raise Bad(f'{c["id"]} 已经有位置、大小关键帧了（比如慢推）。要换成跟随运镜加 --replace。')
    if (abs(rm.num(c.get('x'))) > 1e-6 or abs(rm.num(c.get('y'))) > 1e-6 or abs(rm.num(c.get('scale'), 1) - 1) > 1e-6) and not replace:
        raise Bad(f'{c["id"]} 自己摆过位置或大小（x={s2(rm.num(c.get("x")))} y={s2(rm.num(c.get("y")))} scale={s2(rm.num(c.get("scale"), 1))}，'
                  '比如画中画）。跟随运镜会把它放大铺满整个画布；真要这样加 --replace。')
    if c.get('mask'):
        raise Bad(f'{c["id"]} 带蒙版，跟随运镜会把蒙版一起挪走。先去掉蒙版（cut set 集名 {c["id"]} mask=none）再做。')


def cmd_camera(work, me, argv):
    from . import ops
    p = common('camera')
    p.add_argument('--zoom', default='1.3')
    p.add_argument('--size', action='store_true')
    p.add_argument('--replace', action='store_true')
    a = p.parse_args(argv)
    try:
        zoom = float(a.zoom)
    except ValueError:
        zoom = 0
    if not 1.0 <= zoom <= 3:
        raise Bad('--zoom 写 1 到 3：在铺满画布的基础上再放大几倍，默认 1.3。放得越大能跟着走的范围越大，画面也越糊。')
    if not a.ids:
        raise Bad(f'写要做运镜的画面片段编号（或画面轨编号整条做）。写法：{USAGE["camera"]}。例：{EXAMPLE["camera"]}')
    if face_of(a.face) == 'all':
        raise Bad('运镜只能跟一个人：--face 写 1、2、left、right 或 center。')
    name, doc = peek(work, a.episode)
    ids = picture_ids(doc, a.ids, ops)
    W, H, _ = rm.canvas_of(doc)
    plans, report = [], []
    for cid in ids:
        _, c = picture_clip(doc, cid, '做运镜的')
        check_cam(c, a.replace, ops)
        with_media(work, doc, c['media'])
        tr = measure_clip(work, doc, c, a, window_s=0.9)
        saved = core.save(work, name, c, tr)
        rows, clamped, before, after = follow_cam(doc, c, tr, zoom, a.size, W, H, 0.42)
        keys, err = cam_keys(rows, W, H, c.get('keys'))
        dense = [k / 30 for k in range(int(float(c['duration']) * 30) + 1)]   # 按每秒 30 格核，关键帧之间插出来的也算
        bad = filled_check(doc, c, keys, dense)
        if bad:   # 三样关键帧各自抽稀、时刻对不齐时，中间插出来的会露底：不抽稀、放大多留一点再写
            rows = [(t, S * 1.015, x, y) for t, S, x, y in rows]
            keys, err = cam_keys(rows, W, H, c.get('keys'), tight=True)
            bad = filled_check(doc, c, keys, dense)
        plans.append((cid, keys, geometry(c)))
        who = '框住的东西' if tr.how == 'box' else '人脸'
        report.append(f'{cid}：{who}认到 {pct(tr.found, len(tr.times))} 的时刻（{len(tr.times)} 刻），{where(tr, c)}，平滑后离实测最多 {tr.drift():.0f} 像素；'
                      f'放大 {s2(min(r[1] for r in rows))}' + (f'–{s2(max(r[1] for r in rows))}' if a.size else '') + ' 倍，'
                      f'{who}离画面{"中线偏上" if tr.how == "face" else "中心"}：改前{stats(before)}，改后{stats(after)}；'
                      + (f'{clamped} 刻人太靠边，画面横向已经挪到头、人没在正中（再大一点 --zoom 能跟得更远）；' if clamped else '')
                      + f'按每秒 30 格核，画布{"都铺满了" if not bad else f"有 {bad} 格没铺满（再大一点 --zoom）"}；写了 {len(keys["x"])} 个横向、{len(keys["y"])} 个竖向、{len(keys["scale"])} 个大小关键帧，'
                      f'和逐刻算的最多差 {s2(err)} 像素。逐刻的框：{saved}。' + (tr.note or ''))

    def plan(d):
        touched = []
        for cid, keys, snap in plans:
            unchanged(d, cid, snap)
            t2, _ = ops.clip_of(d, cid)
            if t2.get('locked'):
                raise Bad(f'{ops.label(t2)} {ops.lock_words(t2)}，改不了。')
            touched.append(t2['id'])

        def apply(d2):
            for cid, keys, _ in plans:
                _, c2 = ops.clip_of(d2, cid)
                c2['keys'] = keys
            return d2
        first_c = ops.clip_of(d, plans[0][0])[1]
        return dict(what=f'给 {"、".join(x[0] for x in plans)} 做跟随运镜', track=touched[0], clip=plans[0][0], tracks=list(dict.fromkeys(touched)), apply=apply,
                    say=lambda d3: '运镜写好了。' + ops.rev(d3)
                    + f'核对：cut still {name} --at {s2(float(first_c["start"]) + 0.1)},{s2(float(first_c["start"]) + float(first_c["duration"]) / 2)}。不要了：cut undo {name}。')
    said = ops.step(work, me, name, 'camera', plan, a.why, a.force, near=dict(clip=plans[0][0]))
    return '\n'.join(report) + '\n' + said


def picture_ids(doc, given, ops):
    """片段编号或画面轨编号（整条轨的画面片段）→ 片段编号。写错时说的是这条命令的话，不把人指到样式预设。"""
    out = []
    for x in given:
        t = next((t for t in doc['tracks'] if t.get('id') == x or t.get('name') == x), None)
        if t is not None:
            if t.get('kind') != 'video':
                raise Bad(f'{x} 是{"声音" if t.get("kind") == "audio" else "文字"}轨，没有画面可跟。写画面片段编号或画面轨编号（cut show 集名 看）。')
            out += [c['id'] for c in t['clips'] if c.get('media') and not c.get('solid') and not c.get('adjust')]
            continue
        try:
            ops.clip_of(doc, x)
        except Bad:
            raise Bad(f'这一集里没有 {x} 这个片段或轨。写画面片段编号（c_ 开头）或画面轨编号（v1、v2），cut show 集名 看。') from None
        out.append(x)
    if not out:
        raise Bad('写的轨上没有画面片段。')
    return list(dict.fromkeys(out))


def inside_ratio(doc, c, tr, rows, W, H):
    """主体框整个在画布里的时刻占几成：(跟随后, 直接居中裁)。"""
    size = rm.media_size(doc, c)
    k = c.get('crop') if isinstance(c.get('crop'), dict) else {}
    sw, sh = size[0] * (1 - rm.num(k.get('l')) - rm.num(k.get('r'))), size[1] * (1 - rm.num(k.get('t')) - rm.num(k.get('b')))
    fit = min(W / sw, H / sh)
    good_f = good_c = n = 0
    for (tc, S, x, y), raw in zip(rows, tr.raw):
        if raw is None:
            continue
        n += 1
        u, v, w, h = raw
        if c.get('flip_h'):
            u = 1 - u
        if c.get('flip_v'):
            v = 1 - v
        dw, dh = sw * fit * S, sh * fit * S
        for cx, cy, which in ((x, y, 'f'), (0.0, 0.0, 'c')):
            X = W / 2 + cx * W / 2 + (u - 0.5) * dw
            Y = H / 2 - cy * H / 2 + (v - 0.5) * dh
            ok = X - w * dw / 2 >= 0 and X + w * dw / 2 <= W and Y - h * dh / 2 >= 0 and Y + h * dh / 2 <= H
            if ok and which == 'f':
                good_f += 1
            elif ok:
                good_c += 1
    return good_f, good_c, n


def cmd_reframe(work, me, argv):
    from . import ops
    from .main import frame as frame_of
    p = common('reframe')
    p.add_argument('--frame', default='1080x1920')
    p.add_argument('--name', default='')
    a = p.parse_args(argv)
    if a.ids:
        raise Bad(f'cut reframe 整集一起换，不用写片段编号。写法：{USAGE["reframe"]}。')
    if a.box:
        raise Bad('cut reframe 每段自己找人脸，不收 --box；某一段要跟别的东西，换完以后对那一段用 cut camera 新集名 片段 --box … --zoom 1 --replace。')
    if face_of(a.face) == 'all':
        raise Bad('--face 写 1、2、left、right 或 center：横竖屏每段只能跟一个人。')
    W, H = frame_of(a.frame, '--frame')
    name, doc = peek(work, a.episode)
    cv = doc.get('canvas') or {}
    if int(cv.get('width') or 0) == W and int(cv.get('height') or 0) == H:
        raise Bad(f'{name} 本来就是 {W}x{H}。')
    shape = '竖屏' if H > W else '横屏' if W > H else '方屏'
    if not a.name and len(f'{name}_{shape}') > 80:
        raise Bad(f'新集名「{name}_{shape}」超过 80 个字，存不下。用 --name 另起一个短一点的名字。')
    new_name = ops.episode(work, a.name or f'{name}_{shape}', must=False)[0]
    if ops.episode(work, new_name, must=False)[2].exists():
        raise Bad(f'已经有一集叫 {new_name} 了。用 --name 另起名字，或者先 cut delete {new_name}。')
    out = copy.deepcopy(doc)
    out['canvas'] = dict(cv, width=W, height=H)
    out['canvas'].pop('fill', None)
    out.update(name=new_name, source=None, changes=[], revision=0, markers=list(doc.get('markers') or []))
    main = ops.first(out, 'video', main=True)
    if main is None or not main['clips']:
        raise Bad(f'{name} 的主轨上没有画面。')
    report, totals = [], [0, 0, 0]
    import time
    t0 = time.monotonic()
    for c in main['clips']:
        if not c.get('media') or c.get('solid') or c.get('adjust'):
            continue
        if time.monotonic() - t0 > 80:   # 一条命令有时限：量不完就整集不存，说清楚怎么办
            raise Bad(f'{name} 主轨片段多、量到 {c["id"]} 已经用了 80 秒，这次没另存。片子太长时先拆成几集分别换，'
                      '或者 cut new 一集新的横竖屏画布后对要用的几段分别 cut camera。')
        with_media(work, out, c['media'])
        if rm.num(c.get('rotation')) % 360 or (c.get('keys') or {}).get('rotation'):
            report.append(f'{c["id"]} 转过角度，没动，换完以后自己看一眼。')
            continue
        tr = measure_clip(work, doc, c, a, fallback=True, window_s=1.0)
        rows, clamped, _, after = follow_cam(out, c, tr, 1.0, False, W, H, 0.42)
        keys, err = cam_keys(rows, W, H, {k: v for k, v in (c.get('keys') or {}).items() if k not in ('x', 'y', 'scale')})
        c['keys'] = keys
        c['x'] = c['y'] = 0
        c['scale'] = 1
        bad = filled_check(out, c, keys, tr.times)
        gf, gc, n = inside_ratio(out, c, tr, rows, W, H)
        totals[0] += gf
        totals[1] += gc
        totals[2] += n
        how = '人脸' if tr.how == 'face' else '画面里东西最多的那块（没认到脸）'
        report.append(f'{c["id"]}（{s2(c["start"])}–{s2(float(c["start"]) + float(c["duration"]))} 秒）：跟{how}，'
                      + (f'脸认到 {pct(tr.found, len(tr.times))} 的时刻，脸整个在画面里的时刻 跟随 {pct(gf, n)}、直接居中裁 {pct(gc, n)}；' if tr.how == 'face' else '')
                      + (f'{clamped} 刻人靠近原画面边上，画面已经挪到头（人在画里，不在正中）；' if clamped else '') + f'画布{"每刻都铺满" if not bad else f"有 {bad} 刻没铺满"}，关键帧和逐刻算的最多差 {s2(err)} 像素。')
    if not totals[2] and not any('跟' in r for r in report):
        raise Bad(f'{name} 主轨上没有能换的画面。')
    others = [t for t in out['tracks'] if t.get('kind') == 'video' and t is not main and t.get('clips')]
    texts = [t for t in out['tracks'] if t.get('kind') == 'text' and t.get('clips')]

    def plan(_):
        return dict(what=f'从 {name} 换成 {W}x{H}（跟着人走）', tracks=[], apply=lambda _d: copy.deepcopy(out), say=lambda d2: '')
    ops.step(work, me, new_name, 'new', plan, a.why, create=True)
    total = (f'整集合计：脸整个在画面里的时刻 跟随 {pct(totals[0], totals[2])}，直接居中裁 {pct(totals[1], totals[2])}（{totals[2]} 个认到脸的时刻）。' if totals[2] else '')
    tail = []
    if others:
        tail.append(f'另外 {len(others)} 条画面轨（贴纸、画中画）位置没动，在竖的画布上可能出画，用 cut still 看一眼。')
    if texts:
        tail.append('字幕和文字照原来的相对位置放，画布变窄后每行能放的字少了，会多折行。')
    head = f'另存了一集 {new_name}（{W}x{H}），{name} 原样没动。'
    end = f'核对：cut still {new_name} --at 0.5；在「剪辑」里打开「{new_name}」能接着改。出片：cut export {new_name}。'
    return '\n'.join(x for x in (head, *report, total, *tail, end) if x)
