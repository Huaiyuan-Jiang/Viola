"""改完时间线以后，回话末尾多一句软件自己量的核对量。

剪映改位置、蒙版、字、转场都要人眼看预览；AI 看不到预览，原来的回话只回显参数（x=0.2），改没改对要再抽帧看。
这里按和剪辑页、导出同一套摆法（shell/cut/model.js 的 layout、maskAlpha，text.js 的 measure）算出画面、蒙版、字块落在画布的哪几个像素、
有没有出画、画布有没有露底；能读素材时再量一帧：字底下那块画面有多亮、转场切点前后两帧亮度差多少、声音最响多少分贝。
只在 step 改成以后、放开锁以后调，量不出就不说，不拦命令；过了 LIMIT 秒就不再开始读素材，每次读的超时取 WALL 剩下的时间。"""
import math
import re
import shutil
import subprocess
import time
from collections import Counter
from copy import deepcopy
from pathlib import Path

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
LIMIT = 0.8          # 读素材的量法开工前已经用掉这么多秒就不读了
WALL = 1.0           # 一条命令的核对量最多花这么多秒：每次读素材的超时取剩下的时间，慢盘上也不会拖到好几秒
_deadline = [None]
CONTRAST = 0.22      # 字和底的亮度差（0 到 1）小于它算看不清，同 main.CONTRAST
NX, NY = 64, 36      # 算「盖住画布几成」时在画布上取的点（报到整数百分比，够了）
GEO = ('x', 'y', 'scale', 'rotation', 'opacity', 'crop', 'mask', 'flip_h', 'flip_v', 'media', 'solid', 'start', 'duration')
TEXTY = ('text', 'size', 'font', 'bold', 'italic', 'x', 'y', 'scale', 'rotation', 'line_width', 'color', 'stroke_color', 'stroke_width',
         'bg_color', 'bg_alpha', 'shadow', 'start', 'duration')
KEYED = ('x', 'y', 'scale', 'rotation', 'opacity')
DEF = dict(x=0.0, y=0.0, scale=1.0, rotation=0.0, opacity=1.0, volume=1.0)
SNAP = set(GEO + TEXTY + ('volume', 'transition', 'keys', 'fade_in', 'fade_out', 'in', 'speed', 'reverse', 'hidden', 'blend', 'alpha_in', 'alpha_out'))   # 改之前要记下来比的键
VIS_OPS = {'set', 'add', 'key', 'copy', 'move', 'motion', 'preset', 'paste', 'curve', 'keymove', 'canvas', 'text', 'subs', 'find', 'freeze'}


def num(v, default=0.0):
    try:
        v = float(v)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def px(v):
    return str(int(round(v)))


def two(v):
    return f'{v:.2f}'


# ---------- 改了哪些片段 ----------

def snapshot(doc):
    """改之前每个片段的样子（只记这里要比的几样），step 在 apply 之前调。"""
    out = {}
    for t in (doc or {}).get('tracks') or []:
        if not isinstance(t, dict):
            continue
        for c in t.get('clips') or []:
            if isinstance(c, dict) and c.get('id'):
                out[c['id']] = (t.get('id'), {k: deepcopy(c.get(k)) for k in SNAP})   # 深拷：apply 原地改关键帧时也比得出来
    hid = {t.get('id'): bool(t.get('hidden')) for t in (doc or {}).get('tracks') or [] if isinstance(t, dict)}
    return dict(clips=out, canvas=dict((doc or {}).get('canvas') or {}), markers=deepcopy((doc or {}).get('markers') or []), hidden=hid)


def changed(before, doc):
    """[(轨, 片段, 新加的?, 改了的键)]：apply 以后和之前不一样的片段。"""
    old = (before or {}).get('clips') or {}
    out = []
    for t in (doc or {}).get('tracks') or []:
        if not isinstance(t, dict):
            continue
        for c in t.get('clips') or []:
            if not isinstance(c, dict) or not c.get('id'):
                continue
            was = old.get(c['id'])
            if was is None:
                out.append((t, c, True, set(c)))
                continue
            keys = {k for k, v in was[1].items() if c.get(k) != v}
            if was[0] != t.get('id'):
                keys.add('track')
            if bool(t.get('hidden')) != ((before or {}).get('hidden') or {}).get(t.get('id'), bool(t.get('hidden'))):
                keys.add('hidden')   # 整轨藏起来或显示出来：这条轨上每段都算改了显隐
            if keys:
                out.append((t, c, False, keys))
    return out


# ---------- 画面摆在哪（照 model.js 的 layout） ----------

def canvas_of(doc):
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    return num(cv.get('width'), 1920) or 1920, num(cv.get('height'), 1080) or 1080, str(cv.get('background') or '#000000')


def value_at(c, prop, t):
    k = (c.get('keys') or {}).get(prop) if isinstance(c.get('keys'), dict) else None
    if isinstance(k, list) and k:
        from .ops import interp
        try:
            return num(interp(k, t - num(c.get('start')), prop), DEF[prop])
        except (TypeError, ValueError, IndexError, KeyError):
            pass
    return num(c.get(prop), DEF[prop]) if c.get(prop) is not None else DEF[prop]


def media_size(doc, c):
    W, H, _ = canvas_of(doc)
    if c.get('solid'):
        return W, H
    info = (doc.get('media') or {}).get(c.get('media')) if isinstance(doc.get('media'), dict) else None
    if not isinstance(info, dict):
        return None
    w, h = num(info.get('width')), num(info.get('height'))
    return (w, h) if w > 0 and h > 0 else None


def layout(doc, c, t):
    """{w, h, cx, cy, rot, fh, fv, crop:(l,t,r,b), mw, mh}；素材大小不知道回 None。"""
    size = media_size(doc, c)
    if not size:
        return None
    W, H, _ = canvas_of(doc)
    k = c.get('crop') if isinstance(c.get('crop'), dict) else {}
    cl, ct, cr, cb = (num(k.get(s)) for s in ('l', 't', 'r', 'b'))
    sw, sh = size[0] * (1 - cl - cr), size[1] * (1 - ct - cb)
    if sw <= 0 or sh <= 0:
        return None
    s = min(W / sw, H / sh) * value_at(c, 'scale', t)
    return dict(w=sw * s, h=sh * s, cx=W / 2 + value_at(c, 'x', t) * W / 2, cy=H / 2 - value_at(c, 'y', t) * H / 2,
                rot=value_at(c, 'rotation', t), fh=bool(c.get('flip_h')), fv=bool(c.get('flip_v')), crop=(cl, ct, cr, cb), mw=size[0], mh=size[1])


def mask_of(c):
    """和 model.js 的 maskOf 一样规整（形状、中心、大小、羽化、反转、转角）；没有蒙版回 None。"""
    m = c.get('mask')
    if not isinstance(m, dict) or m.get('shape') not in ('ellipse', 'rect', 'linear', 'mirror'):
        return None
    cl = lambda v, d, lo, hi: min(hi, max(lo, num(v, d) if v is not None else d))   # noqa: E731
    return dict(shape=m['shape'], x=cl(m.get('x'), .5, 0, 1), y=cl(m.get('y'), .5, 0, 1), w=cl(m.get('w'), 1, .01, 1), h=cl(m.get('h'), 1, .01, 1),
                feather=cl(m.get('feather'), 0, 0, 1), invert=m.get('invert') is True, angle=num(m.get('angle')))


def mask_alpha(m, u, v, ar=1.0):
    """蒙版在画面 (u, v) 处留下几成：直接用 picture_facts.mask_alpha（照 model.js，ar 是这一层的宽高比）。"""
    from .picture_facts import mask_alpha as alpha
    return alpha(m, u, v, ar if ar > 0 else 1.0)


def to_local(L, X, Y):
    """画布上一点 → 片段自己的 (u, v)（0 到 1 落在画面里），先去掉旋转再去掉镜像，同 player.js 的 drawLayer 反过来。"""
    dx, dy = X - L['cx'], Y - L['cy']
    a = math.radians(L['rot'])
    lx, ly = dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a)
    if L['fh']:
        lx = -lx
    if L['fv']:
        ly = -ly
    return lx / L['w'] + .5, ly / L['h'] + .5


def to_canvas(L, u, v):
    lx, ly = (u - .5) * L['w'], (v - .5) * L['h']
    if L['fh']:
        lx = -lx
    if L['fv']:
        ly = -ly
    a = math.radians(L['rot'])
    return L['cx'] + lx * math.cos(a) - ly * math.sin(a), L['cy'] + lx * math.sin(a) + ly * math.cos(a)


def bbox(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def image_box(L):
    return bbox([to_canvas(L, u, v) for u, v in ((0, 0), (1, 0), (1, 1), (0, 1))])


def shows(c, L, m, X, Y):
    u, v = to_local(L, X, Y)
    if not (0 <= u <= 1 and 0 <= v <= 1):
        return False
    return m is None or mask_alpha(m, u, v, L['w'] / L['h']) >= .5


def ground(doc):
    """画面没盖住的地方露出来的是什么：背景填充（cut canvas --fill）或者底色。"""
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    f = cv.get('fill') if isinstance(cv.get('fill'), dict) else None
    if f and f.get('kind') == 'blur':
        return '背景填充（主轨画面放大模糊）'
    if f and f.get('kind') == 'image':
        return f'背景图 {f.get("media")}'
    return f'底色 {canvas_of(doc)[2]}'


def fills(L, m, W, H):
    """不转、没蒙版、四边都盖过画布：不用取点就知道整块画布都盖住了。"""
    if m or abs(L['rot']) % 360 > 1e-6:
        return False
    x1, y1, x2, y2 = image_box(L)
    return x1 <= .5 and y1 <= .5 and x2 >= W - .5 and y2 >= H - .5


def grid(W, H):
    return [((i + .5) * W / NX, (j + .5) * H / NY) for j in range(NY) for i in range(NX)]


def live_at(doc, t):
    """第 t 秒画得出来的画面片段，从下往上：[(轨, 片段, 摆法, 蒙版)]。"""
    out = []
    for tr in doc.get('tracks') or []:
        if not isinstance(tr, dict) or tr.get('kind') != 'video' or tr.get('hidden'):
            continue
        for c in tr.get('clips') or []:
            if isinstance(c, dict) and not c.get('hidden') and num(c.get('start')) - 1e-6 <= t < num(c.get('start')) + num(c.get('duration')) - 1e-6:
                L = layout(doc, c, t)
                if L:
                    out.append((tr, c, L, mask_of(c)))
    return out


def outside(box, W, H):
    """出画：[(哪边, 像素)]。"""
    x1, y1, x2, y2 = box
    got = [('左边', -x1), ('右边', x2 - W), ('上边', -y1), ('下边', y2 - H)]
    return [(s, v) for s, v in got if v >= 1]


def cover_scale(c, L, W, H, t):
    """不转、不带蒙版时，要铺满画布 scale 至少写多少（照现在的 x、y）。"""
    if abs(L['rot']) % 360 > 1e-6 or mask_of(c):
        return None
    k = max((W / 2 + abs(L['cx'] - W / 2)) / (L['w'] / 2), (H / 2 + abs(L['cy'] - H / 2)) / (L['h'] / 2))
    return value_at(c, 'scale', t) * k if k > 1.0005 else None


def edges(c, box, W, H, t, m):
    """画面整个在画布里时：离四边多少像素，贴哪条边 x、y 写多少（照外接框平移；带蒙版、x y 打了关键帧时不给写法）。"""
    gl, gr, gt, gb = box[0], W - box[2], box[1], H - box[3]
    if max(gl, gr, gt, gb) < 1:
        return ''
    said = f'，离左 {px(gl)}、右 {px(gr)}、上 {px(gt)}、下 {px(gb)} 像素'
    keys = c.get('keys') if isinstance(c.get('keys'), dict) else {}
    if m or keys.get('x') or keys.get('y'):
        return said
    x, y = value_at(c, 'x', t), value_at(c, 'y', t)
    f = lambda v: f'{v:.3f}'.rstrip('0').rstrip('.') if abs(v) >= 5e-4 else '0'   # noqa: E731
    return said + f'（贴左边写 x={f(x - 2 * gl / W)}，贴右边 x={f(x + 2 * gr / W)}，贴上边 y={f(y + 2 * gt / H)}，贴下边 y={f(y - 2 * gb / H)}）'


def sec_(t):
    return f'{t:.2f}'.rstrip('0').rstrip('.')


def picture(doc, name, tr, c, t, *, short=False, work=None):
    """一段画面在第 t 秒的核对句；short 时只给框、盖住几成和毛病（关键帧逐刻列）。work 给了才看素材带不带透明（带的挡不住下面）。"""
    from .seam_cover import see_through
    thin = lambda x: work is not None and see_through(work, doc, x)   # noqa: E731
    clear = thin(c)
    W, H, bg = canvas_of(doc)
    L = layout(doc, c, t)
    if not L:
        return ''
    m = mask_of(c)
    box = image_box(L)
    pts = grid(W, H)
    mine = 1.0 if fills(L, m, W, H) else sum(1 for X, Y in pts if shows(c, L, m, X, Y)) / len(pts)
    frame = f'({px(box[0])},{px(box[1])}) 到 ({px(box[2])},{px(box[3])})'
    bits = [f'第 {sec_(t)} 秒 {frame}，{"铺开占画布" if clear else "盖住画布"} {round(mine * 100)}%'] if short else [
        f'画面（素材 {px(L["mw"])}×{px(L["mh"])}）在画布 {px(W)}×{px(H)} 上从 {frame}，{px(box[2] - box[0])}×{px(box[3] - box[1])} 像素']
    out = outside(box, W, H)
    if out:
        bits.append('出画：' + '、'.join(f'{s} {px(v)} 像素' for s, v in out) + ('' if short else '（这部分看不到）'))
    elif not short:
        bits.append('四边都在画布里' + edges(c, box, W, H, t, m))
    if m:   # 蒙版留下哪一块的像素框由 picture_facts 在 cut set 的回话里说，这里只补羽化宽度
        edge = m['feather'] * (L['h'] / 2 if m['shape'] == 'linear' else m['h'] * L['h'] / 2 if m['shape'] == 'mirror'
                               else min(m['w'] * L['w'], m['h'] * L['h']) / 2)
        if edge >= 1:
            bits.append(f'蒙版羽化边约 {px(edge)} 像素宽')
    if not short:
        bits.append(f'这一层铺开占画布 {round(mine * 100)}%，素材带透明，透明的地方照样看得见下面的画面' if clear else f'看得见的部分盖住画布 {round(mine * 100)}%')
    layers = live_at(doc, t)
    ids = [x[1].get('id') for x in layers]
    below = layers[:ids.index(c.get('id'))] if c.get('id') in ids else []
    op = value_at(c, 'opacity', t)
    if op < .999:
        under = '、'.join(f'{x[0].get("id")} 的 {x[1].get("id")}' for x in below[-2:])
        if short:
            bits.append(f'不透明度 {two(op)}' + ('' if under else f'（透到{ground(doc)}）'))
        else:
            bits.append(f'不透明度 {two(op)}，透下去' + (f'看到的是 {under}' if under else f'没有别的画面，是{ground(doc)}' + ('，整体会发暗' if 'fill' not in (doc.get('canvas') or {}) else '')))
    above = [x for x in layers[len(below) + 1:] if value_at(x[1], 'opacity', t) >= .999 and not thin(x[1])] if c.get('id') in ids else []
    if above and mine > 0:
        seen = [(X, Y) for X, Y in pts if shows(c, L, m, X, Y)]
        hid = Counter(next((f'{x[0].get("id")} 的 {x[1].get("id")}' for x in reversed(above) if shows(x[1], x[2], x[3], X, Y)), None) for X, Y in seen)
        part = 1 - hid.pop(None, 0) / max(1, len(seen))   # 自己看得见的那些点里，被上层不透明画面盖住的几成
        if part >= .995:
            bits.append(f'第 {sec_(t)} 秒整个被上层 {hid.most_common(1)[0][0]} 挡住，看不见')
        elif part >= .005:
            bits.append(f'其中 {round(part * 100)}% 被上层挡住（主要是 {hid.most_common(1)[0][0]}）')
    if below and mine > 0 and op >= .999 and not short and not clear:
        vis, cov = Counter(), Counter()
        for X, Y in pts:   # 没有它时每一点露出来的是下面哪一层；它盖住了其中几成
            top = next((f'{x[0].get("id")} 的 {x[1].get("id")}' for x in reversed(below) if shows(x[1], x[2], x[3], X, Y) and not thin(x[1])), None)
            if top:
                vis[top] += 1
                cov[top] += shows(c, L, m, X, Y)
        gone = [who + (' 整个' if cov[who] >= .995 * vis[who] else f' {round(cov[who] / vis[who] * 100)}%') for who in vis if cov[who] >= .005 * vis[who]][:3]
        if gone:
            bits.append(f'第 {sec_(t)} 秒它挡住了下面的 ' + '、'.join(gone))
    bare = 0.0 if any(fills(LL, mm, W, H) for _, _, LL, mm in layers) else sum(1 for X, Y in pts if not any(shows(cc, LL, mm, X, Y) for _, cc, LL, mm in layers)) / len(pts)
    if bare >= .005:
        say = (f'露底 {round(bare * 100)}%' if short else f'第 {sec_(t)} 秒画布有 {round(bare * 100)}% 没有任何画面，露出{ground(doc)}')
        if not below and not m and abs(L['rot']) % 360 < 1e-6:
            gaps = [('左', box[0]), ('右', W - box[2]), ('上', box[1]), ('下', H - box[3])]
            if short or out:   # 不出画时离四边多少像素前面已经说了
                say += '（' + '、'.join(f'{s} {px(v)}' for s, v in gaps if v >= 1) + ' 像素）'
            k = cover_scale(c, L, W, H, t)
            ks = (c.get('keys') or {}).get('scale') if isinstance(c.get('keys'), dict) else None
            if k and ks:
                one = len(ks) == 1 and isinstance(ks[0], (list, tuple)) and ks[0]   # 只有一颗时全程都是它的值，改那一颗就行，不另加一颗
                at = num(c.get('start')) + num(ks[0][0]) if one else t
                say += f'，{"" if one else "这一刻"}要铺满 scale 至少 {k:.3g}：cut key {name} {c.get("id")} --prop scale --at {sec_(at)} --value {k:.3g}'
            elif k:
                say += f'，要铺满写 cut set {name} {c.get("id")} scale={k:.3g}'
        bits.append(say)
    return '，'.join(bits)


def key_times(c):
    """打了画面关键帧的几个时刻（时间线秒），没打回空。"""
    keys = c.get('keys') if isinstance(c.get('keys'), dict) else {}
    s, d = num(c.get('start')), num(c.get('duration'))
    ts = sorted({round(s + num(k[0]), 3) for p in KEYED for k in keys.get(p) or [] if isinstance(k, (list, tuple)) and k})
    return [t for t in ts if s - 1e-6 <= t <= s + d][:8]


def video_note(doc, name, tr, c, keys, work=None):
    s, d = num(c.get('start')), num(c.get('duration'))
    head = f'核对 {c.get("id")}（按素材大小算，和剪辑页、导出同一套摆法）'
    times = key_times(c)
    if len(times) >= 2:
        L = layout(doc, c, times[0])
        if not L:
            return ''
        parts = [picture(doc, name, tr, c, min(t, s + d - 1e-3), short=True, work=work) for t in times]
        return f'{head}：素材 {px(L["mw"])}×{px(L["mh"])}，画布 {px(canvas_of(doc)[0])}×{px(canvas_of(doc)[1])}。关键帧各时刻画面在画布上的位置：' + '；'.join(parts) + '。'
    body = picture(doc, name, tr, c, s + min(d / 2, 0.5), work=work)
    return f'{head}：{body}。' if body else ''


# ---------- 字 ----------

def luma(color):
    m = re.fullmatch(r'#?([0-9a-fA-F]{6})', str(color or '').strip())
    if not m:
        return None
    r, g, b = (int(m[1][k:k + 2], 16) / 255 for k in (0, 2, 4))
    return .2126 * r + .7152 * g + .0722 * b


def text_box(doc, c, t):
    """字块在画布上的外接框和行数，照 text.js 的 measure（字宽按 wrap.glyph_width 估，差一成以内）。"""
    from . import wrap
    W, H, _ = canvas_of(doc)
    size = num(c.get('size'), 8.0) or 8.0
    p = size * 7.5 * min(W, H) / 1080
    lines = wrap.wrap_lines(c.get('text') or '', p, (num(c.get('line_width'), .82) or .82) * W)
    maxw = max([sum(wrap.glyph_width(ch) for ch in ln) * p for ln in lines] + [1])
    total = p * 1.25 * len(lines)
    pad = p * .25
    reach = max(num(c.get('stroke_width')) * p * .3, p * .2 if num(c.get('shadow')) > 0 else 0) + 2
    bg = num(c.get('bg_alpha')) > 0
    hw, hh = maxw / 2 + (pad if bg else 0) + reach, total / 2 + (pad * .6 if bg else 0) + reach
    sc = value_at(c, 'scale', t)
    y = value_at(c, 'y', t) if c.get('y') is not None or (c.get('keys') or {}).get('y') else -0.8
    cx, cy = W / 2 + value_at(c, 'x', t) * W / 2, H / 2 - y * H / 2
    a = math.radians(value_at(c, 'rotation', t))
    ex = abs(hw * sc * math.cos(a)) + abs(hh * sc * math.sin(a))
    ey = abs(hw * sc * math.sin(a)) + abs(hh * sc * math.cos(a))
    return (cx - ex, cy - ey, cx + ex, cy + ey), len(lines)


def text_geometry(doc, c, t):
    W, H, _ = canvas_of(doc)
    box, rows = text_box(doc, c, t)
    out = outside(box, W, H)
    bits = [f'字块约在 ({px(box[0])},{px(box[1])}) 到 ({px(box[2])},{px(box[3])})，{rows} 行' + ('' if out else f'，离画布下边 {px(H - box[3])} 像素')]
    if out:
        bits.append('出画：' + '、'.join(f'{s} {px(v)} 像素' for s, v in out) + '，这几个字会被裁掉')
    return '，'.join(bits), box


def backdrop(doc, c, t, box):
    """字底下最上面那层画面：('solid', 亮度) / ('media', 路径相对名, 素材秒, 素材上的那一块(x,y,w,h 几成), 片段) / ('bg', 亮度)。"""
    W, H, bg = canvas_of(doc)
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    for tr, cc, L, m in reversed(live_at(doc, t)):
        if not shows(cc, L, m, cx, cy) or value_at(cc, 'opacity', t) < .5:
            continue
        if cc.get('solid'):
            return ('solid', luma(cc['solid']), cc)
        us = [to_local(L, X, Y) for X, Y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3]))]
        u1, v1, u2, v2 = (min(1, max(0, v)) for v in (min(u for u, _ in us), min(v for _, v in us), max(u for u, _ in us), max(v for _, v in us)))
        if u2 - u1 < .01 or v2 - v1 < .01:
            continue
        cl, ct, cr, cb = L['crop']
        fx, fy = 1 - cl - cr, 1 - ct - cb
        if L['fh']:
            u1, u2 = 1 - u2, 1 - u1
        if L['fv']:
            v1, v2 = 1 - v2, 1 - v1
        return ('media', cc.get('media'), source_time(doc, cc, t), (cl + u1 * fx, ct + v1 * fy, (u2 - u1) * fx, (v2 - v1) * fy), cc)
    return ('bg', luma(bg), None)


def source_time(doc, c, t):
    """片段第 t 秒（时间线）用的是素材第几秒；图片回 None。"""
    info = (doc.get('media') or {}).get(c.get('media')) or {}
    if info.get('kind') == 'image' or re.search(r'\.(png|jpe?g|webp|bmp|gif)$', str(c.get('media') or ''), re.I):
        return None
    i, sp, s, d = num(c.get('in')), num(c.get('speed'), 1) or 1, num(c.get('start')), num(c.get('duration'))
    if c.get('freeze'):
        at = i
    elif c.get('reverse'):
        at = i + (d - (t - s)) * sp
    else:
        at = i + (t - s) * sp
    dur = num(info.get('duration'))
    return max(0.0, min(at, dur - .05) if dur > 0 else at)


def room(timeout):
    """这次读素材最多等几秒：after 里给了总时限就取剩下的（至少 0.2 秒）。"""
    end = _deadline[0]
    return timeout if end is None else max(0.2, min(timeout, end - time.perf_counter()))


def can_read():
    from . import ops
    try:
        return bool(ops.ffprobe_here()) and shutil.which('ffmpeg') is not None
    except Exception:   # noqa: BLE001  量不了就不量
        return False


def media_path(work, rel):
    """项目里的素材文件；走出项目（.. 或链接）、不是文件都回 None。"""
    from .main import Bad, inside
    try:
        path = inside(Path(work), str(rel))
    except (Bad, OSError, ValueError):
        return None
    return path if path.is_file() else None


def grab(work, items, timeout=2):
    """一次 ffmpeg 读好几块画面：items 是 [(素材相对名, 素材秒或 None, (x, y, w, h) 几成)]，每块缩成 32×18 灰度。
    回 [排好序的亮度列表（0 到 1）]，读不出回 None。"""
    exe = shutil.which('ffmpeg')
    if not exe or not items:
        return None
    cmd = [exe, '-v', 'error', '-nostdin']
    parts = []
    for n, (rel, at, (x, y, w, h)) in enumerate(items):
        path = media_path(work, rel)
        if path is None:
            return None
        cmd += (['-ss', f'{at:.3f}'] if at is not None else []) + ['-i', str(path)]
        w, h = max(.002, w), max(.002, h)
        parts.append(f'[{n}:v]crop=max(1\\,iw*{w:.4f}):max(1\\,ih*{h:.4f}):iw*{x:.4f}:ih*{y:.4f},scale=32:18,format=gray[v{n}]')
    graph = ';'.join(parts) + (';' + ''.join(f'[v{n}]' for n in range(len(items))) + f'hstack=inputs={len(items)}[o]' if len(items) > 1 else '')
    cmd += ['-filter_complex', graph, '-map', '[o]' if len(items) > 1 else '[v0]', '-frames:v', '1', '-f', 'rawvideo', '-']
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=room(timeout), creationflags=HIDE, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    data = done.stdout
    if done.returncode != 0 or len(data) < 32 * 18 * len(items):
        return None
    row = 32 * len(items)
    return [sorted(data[r * row + n * 32 + k] / 255 for r in range(18) for k in range(32)) for n in range(len(items))]


def outline(c):
    """字外面一圈有多粗（和 stroke_width 同一个单位）：描边，加上 fx 的第二圈描边、发光按六成、立体厚度按三成。"""
    fx = c.get('fx') if isinstance(c.get('fx'), dict) else {}
    return (num(c.get('stroke_width')) + num(fx.get('stroke2_width', 0)) + (.6 * num(fx.get('glow_size', .3)) if fx.get('glow') else 0)
            + .3 * num(fx.get('depth', 0)))


def text_note(doc, work, name, tr, c, budget):
    t = num(c.get('start')) + num(c.get('duration')) / 2
    geo, box = text_geometry(doc, c, t)
    said = f'核对 {c.get("id")}：{geo}'
    lt = luma(c.get('color') or '#ffffff')
    W, H, _ = canvas_of(doc)
    mid = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    if lt is None or not budget() or not (0 <= mid[0] <= W and 0 <= mid[1] <= H):
        return said + '。'
    under = backdrop(doc, c, t, box)
    where = '底色'
    if under[0] == 'media':
        got = grab(work, [(under[1], under[2], under[3])]) if can_read() else None
        if not got:
            return said + '。'
        vals = got[0]
        lb = vals[int(len(vals) * (.8 if lt >= .5 else .2))]   # 浅色字怕底下最亮的两成，深色字怕最暗的两成
        when = f'第 {two(under[2]).rstrip("0").rstrip(".")} 秒' if under[2] is not None else ''
        where = f'底下 {under[4].get("id")}（{under[1]} {when}那一块）实测'
    else:
        lb = under[1]
        if lb is None:
            return said + '。'
        where = f'底下是{"纯色片段 " + str(under[2].get("id")) if under[0] == "solid" else "画布底色"}，'
    gap = abs(lt - lb)
    tail = f'；字的亮度 {two(lt)}，{where}亮度 {two(lb)}，差 {two(gap)}'
    ba, ls = num(c.get('bg_alpha')), luma(c.get('stroke_color') or '#000000')
    if ba >= .3:
        lbg = luma(c.get('bg_color') or '#000000')
        if lbg is not None:
            mix = ba * lbg + (1 - ba) * lb
            gap = abs(lt - mix)
            tail += f'，垫了底条后字周围约 {two(mix)}，差 {two(gap)}'
    elif outline(c) >= .15 and ls is not None:   # 花字的第二圈描边、发光、立体厚度（fx）也算描边，量最外面那一圈
        fx = c.get('fx') if isinstance(c.get('fx'), dict) else {}
        ls = luma(fx.get('stroke2') or fx.get('glow') or c.get('stroke_color') or '#000000') or ls
        gap = max(gap, abs(ls - lb))
        tail += f'，描边和底差 {two(abs(ls - lb))}'
    if gap < CONTRAST:
        tail += (f'，小于 {CONTRAST}，手机上看不清：cut set {name} {c.get("id")} stroke_width=0.3 stroke_color={"#000000" if lt >= .5 else "#ffffff"}，'
                 f'或 bg_alpha=0.5，或换{"深" if lt >= .5 else "浅"}色字')
    else:
        tail += '，看得清'
    return said + tail + '。'


# ---------- 声音 ----------

def levels(work, rel, at, dur, timeout=2):
    """素材 at 秒起 dur 秒的平均和最响（分贝）；读不出回 None。"""
    exe = shutil.which('ffmpeg')
    path = media_path(work, rel)
    if not exe or path is None or dur <= 0:
        return None
    from .main import hear_from
    seek, cut = hear_from(path, round(at, 3), round(dur, 3))
    try:
        done = subprocess.run([exe, '-v', 'info', '-nostdin', *seek, '-i', str(path), '-vn', '-af', cut + ',volumedetect', '-f', 'null', '-'],
                              capture_output=True, timeout=room(timeout), creationflags=HIDE, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    text = done.stderr.decode('utf-8', 'replace')
    mean, peak = re.search(r'mean_volume:\s*(-?[\d.]+|-inf) dB', text), re.search(r'max_volume:\s*(-?[\d.]+|-inf) dB', text)
    if done.returncode != 0 or not mean or not peak:
        return None
    f = lambda s: -120.0 if 'inf' in s else float(s)   # noqa: E731
    return f(mean[1]), f(peak[1])


def has_sound(doc, c):
    info = (doc.get('media') or {}).get(c.get('media')) or {}
    return bool(c.get('media')) and info.get('has_audio') is not False and info.get('kind') != 'image'


def sound_note(work, doc, c, detached=False):
    if not has_sound(doc, c) or not can_read():
        return ''
    i, sp, d = num(c.get('in')), num(c.get('speed'), 1) or 1, num(c.get('duration'))
    got = levels(work, c['media'], i, min(d * sp, 20))
    if not got:
        return ''
    mean, peak = got
    if peak <= -90:
        return f'核对 {c.get("id")}：这段素材实测几乎没有声音（最响 {peak:.0f} dB）。'
    vol = value_at(c, 'volume', num(c.get('start')))
    keys = (c.get('keys') or {}).get('volume') if isinstance(c.get('keys'), dict) else None
    if isinstance(keys, list) and keys:
        vol = max(num(k[1], 1) for k in keys if isinstance(k, (list, tuple)) and len(k) > 1)
    gain = 20 * math.log10(max(vol, 1e-3))
    span = f'素材 {two(i).rstrip("0").rstrip(".")} 秒起 {two(min(d * sp, 20)).rstrip("0").rstrip(".")} 秒'
    if detached:
        return f'核对 {c.get("id")}：分出来的这段声音（{span}）实测平均 {mean:.1f} dB、最响 {peak:.1f} dB。'
    after = peak + gain
    said = f'核对 {c.get("id")}：原声（{span}）实测平均 {mean:.1f} dB、最响 {peak:.1f} dB，音量 ×{vol:g} 后最响约 {after:.1f} dB'
    if after > -0.1:
        safe = 10 ** ((-1 - peak) / 20)
        said += f'，超过 0 dB 会破音：volume 最多写 {safe:.2f}'
    return said + '。'


QUIET = -40.0   # 最响低于这个分贝算停顿，刀口落在这里听不出断


def peaks(work, rel, at, half=0.5, step=0.02, timeout=2):
    """素材 at 秒前后 half 秒里每 step 秒一格的最响分贝：[(这一格中间是素材第几秒, 分贝)]；读不出回 None。"""
    exe = shutil.which('ffmpeg')
    path = media_path(work, rel)
    if not exe or path is None:
        return None
    t0 = max(0.0, at - half)
    n = int(round(8000 * step))
    from .main import hear_from
    seek, cut = hear_from(path, round(t0, 3), round(at + half - t0, 3))
    try:
        done = subprocess.run([exe, '-v', 'error', '-nostdin', *seek, '-i', str(path), '-vn', '-af',
                               f'{cut},aresample=8000,asetnsamples=n={n}:p=0,astats=metadata=1:reset=1,ametadata=print:key=lavfi.astats.Overall.Peak_level:file=-',
                               '-f', 'null', '-'], capture_output=True, timeout=room(timeout), creationflags=HIDE, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    out, when = [], None
    for line in done.stdout.decode('utf-8', 'replace').splitlines():
        m = re.search(r'pts_time:\s*([\d.]+)', line)
        if m:
            when = float(m[1])
            continue
        m = re.search(r'Peak_level=(-?[\d.]+|-inf)', line)
        if m and when is not None:
            out.append((t0 + when + step / 2, -120.0 if 'inf' in m[1] else float(m[1])))
    return out if done.returncode == 0 and out else None


def cut_sound(work, doc, c, at, what):
    """刀口落在素材第 at 秒：那一刻有没有声音，没落在停顿上时附近最近的停顿在哪。"""
    if not has_sound(doc, c) or not can_read():
        return ''
    got = peaks(work, c['media'], at)
    if not got:
        return ''
    here = max((db for t, db in got if abs(t - at) <= 0.03), default=None)
    if here is None:
        return ''
    said = f'核对 {c.get("id")}：{what}（素材第 {sec_(at)} 秒）前后 30 毫秒原声实测最响 {here:.1f} dB'
    if here < QUIET:
        return said + '，落在停顿上，刀口干净。'
    quiet = sorted((abs(t - at), t, db) for t, db in got if db < QUIET)
    if not quiet:
        return said + f'，切在声音中间；前后 0.5 秒里没有低于 {QUIET:g} dB 的停顿。'
    _, t, db = quiet[0]
    return said + f'，切在声音中间；最近的停顿在{"往后" if t > at else "往前"} {sec_(abs(t - at))} 秒（素材第 {sec_(t)} 秒，{db:.1f} dB）。'


def edge_sound(work, doc, op, tr, c, new, keys):
    """cut split 的新切点、cut trim 剪过的那一头：刀口那一刻的原声。"""
    if tr.get('kind') not in ('video', 'audio') or c.get('reverse') or c.get('freeze'):
        return ''
    i, sp, d = num(c.get('in')), num(c.get('speed'), 1) or 1, num(c.get('duration'))
    if op == 'split' and new:
        return cut_sound(work, doc, c, i, '切点')
    if op == 'trim' and not new and 'in' in keys:
        return cut_sound(work, doc, c, i, '新的开头')
    if op == 'trim' and not new and 'duration' in keys:
        return cut_sound(work, doc, c, i + d * sp, '新的结尾')
    return ''


def curve_note(before, hits):
    """cut curve、cut preset 改了关键帧曲线以后：改过的那一段走到四分之一、一半、四分之三时的实际值，和直线比。"""
    from .ops import interp, kt
    old = (before or {}).get('clips') or {}
    for tr, c, new, keys in hits:
        if 'keys' not in keys or not isinstance(c.get('keys'), dict):
            continue
        was = (old.get(c.get('id')) or (None, {}))[1].get('keys') or {}
        for prop, rows in c['keys'].items():
            if not isinstance(rows, list) or rows == was.get(prop):
                continue
            ks = [kt(r) for r in rows if isinstance(r, (list, tuple)) and len(r) >= 2]
            seg = next(((a, b) for a, b in zip(ks, ks[1:]) if a[2] != 'linear' and b[0] - a[0] > 1e-6), None)
            if not seg:
                continue
            a, b = seg
            s0 = num(c.get('start'))
            got = [(q, interp(rows, a[0] + q * (b[0] - a[0]), prop), a[1] + q * (b[1] - a[1])) for q in (.25, .5, .75)]
            return (f'核对 {c.get("id")}：{prop} 从第 {sec_(s0 + a[0])} 秒的 {a[1]:g} 到第 {sec_(s0 + b[0])} 秒的 {b[1]:g}（曲线 {a[2]}），'
                    + '、'.join(f'走到{("四分之一", "一半", "四分之三")[n]}时是 {v:.3g}（直线是 {lin:.3g}）' for n, (q, v, lin) in enumerate(got)) + '。')
    return ''


def freeze_note(work, doc, hits, budget):
    """cut freeze 以后：量定格那一帧的平均亮度，停在黑场、闪白上直接说。"""
    if not can_read() or not budget():
        return ''
    for tr, c, new, _ in hits:
        if not new or tr.get('kind') != 'video' or not c.get('freeze') or not c.get('media'):
            continue
        at = source_time(doc, c, num(c.get('start')))
        got = grab(work, [(c['media'], at, (0, 0, 1, 1))])
        if not got:
            return ''
        mean = sum(got[0]) / len(got[0])
        when = f'素材第 {sec_(at)} 秒' if at is not None else '这张图'
        said = f'核对 {c.get("id")}：定格的这一帧（{when}）实测平均亮度 {two(mean)}（0 到 1）'
        if mean < .06:
            said += '，几乎全黑，可能停在了黑场或转场上，换个秒数再定格'
        elif mean > .94:
            said += '，几乎全白，可能停在了闪白上，换个秒数再定格'
        return said + '。'
    return ''


def fade_note(work, doc, c, keys):
    """cut set 改了淡入、淡出以后：量那一头 30 毫秒的原声，说这一头本来在声音里还是静的。"""
    if not has_sound(doc, c) or not can_read() or c.get('reverse') or c.get('freeze'):
        return ''
    i, sp, d = num(c.get('in')), num(c.get('speed'), 1) or 1, num(c.get('duration'))
    bits = []
    for side, at, word in (('fade_in', i, '开头'), ('fade_out', max(i, i + d * sp - 0.03), '结尾')):
        if side not in keys:
            continue
        got = levels(work, c['media'], at, 0.03)
        if not got:
            continue
        peak, length = got[1], num(c.get(side))
        name = '淡入' if side == 'fade_in' else '淡出'
        if length > 0:
            bits.append(f'{word}那 30 毫秒原声实测最响 {peak:.1f} dB，' + ('在声音里，' + name + ' ' + sec_(length) + ' 秒能免掉一下咔哒' if peak > QUIET
                                                                  else '本来就是静的，这一头不会咔哒'))
        elif peak > QUIET:
            bits.append(f'去掉{name}后{word}直接从 {peak:.1f} dB 起，可能有一下咔哒，留 0.03 秒的{name}就够')
        else:
            bits.append(f'{word}本来就是静的（{peak:.1f} dB），不要{name}也不会咔哒')
    return f'核对 {c.get("id")}：' + '；'.join(bits) + '。' if bits else ''


ONSET = 6.0   # 相邻 10 毫秒最响抬高这么多分贝以上才算一下起音（鼓点、开口）


def mark_note(work, doc, before, budget):
    """cut mark add 以后：标记那一刻底下有声音的片段（先挑名字不像口播的，踩点多半踩音乐），前后 0.3 秒里最明显的起音在第几秒。"""
    old = {round(num(m.get('t')), 6) for m in (before or {}).get('markers') or [] if isinstance(m, dict)}
    new = [num(m.get('t')) for m in doc.get('markers') or [] if isinstance(m, dict) and round(num(m.get('t')), 6) not in old]
    if len(new) != 1 or not can_read() or not budget():
        return ''
    t = new[0]
    found = []
    for tr in doc.get('tracks') or []:
        if not isinstance(tr, dict) or tr.get('kind') == 'text' or tr.get('muted') is True:
            continue
        for c in tr.get('clips') or []:
            if isinstance(c, dict) and has_sound(doc, c) and not c.get('muted') and not c.get('reverse') and not c.get('freeze') \
                    and num(c.get('start')) <= t < num(c.get('start')) + num(c.get('duration')):
                found.append((1 if VOICE_NAME.search(str(tr.get('name') or '')) else 0, tr, c))
    best, done = None, 0
    pick = sorted(found, key=lambda x: x[0])[:3]
    for _, tr, c in pick:   # 最多量 3 段，报起音最明显的那段
        if best and not budget():
            break
        i, sp, s = num(c.get('in')), num(c.get('speed'), 1) or 1, num(c.get('start'))
        got = peaks(work, c['media'], i + (t - s) * sp, half=0.3, step=0.01)
        if not got or len(got) < 3:
            continue
        done += 1
        rise, when, quiet = max((b[1] - a[1], b[0] - 0.005, a[1] <= -90) for a, b in zip(got, got[1:]))
        if best is None or rise > best[0]:
            best = (rise, when, quiet, tr, c, i, sp, s)
    if best is None:
        return ''
    rise, when, quiet, tr, c, i, sp, s = best
    head = f'核对：标记在第 {sec_(t)} 秒，底下是 {tr.get("id")} 的 {c.get("id")}（{c.get("media")}）'
    if rise < ONSET:
        left = len(pick) - done
        return head + f'，前后 0.3 秒里没有明显的起音（相邻 10 毫秒音量变化最多 {rise:.1f} dB）' + (f'；底下另有 {left} 段声音这次没来得及量' if left else '') + '。'
    on = s + (when - i) / sp
    gap = on - t
    tail = '，标记正好在起音上' if abs(gap) < 0.015 else f'，要卡在起音上就把标记{"往后" if gap > 0 else "往前"}挪 {sec_(abs(gap))} 秒（第 {sec_(on)} 秒）'
    return head + f'：最明显的起音在第 {sec_(on)} 秒（' + ('从静音里起声' if quiet else f'音量一下抬高 {rise:.1f} dB') + '）' + tail + '。'


VOICE_NAME = re.compile(r'口播|人声|旁白|配音|对白|voice|vo\b|narr', re.I)


def ducked_runs(music):
    """音乐片段压到底的那几段（时间线秒）：相邻两个音量关键帧都落在最低值、又比没压时低的地方。直接按关键帧算，长配乐、几百个关键帧也快。没压的回 []。"""
    from .ops import kt
    keys = (music.get('keys') or {}).get('volume') if isinstance(music.get('keys'), dict) else None
    if not isinstance(keys, list) or len(keys) < 2:
        return []
    try:
        ks = [kt(k) for k in keys]
        vals = [num(k[1], 1) for k in ks]
    except (TypeError, IndexError):
        return []
    low, top = min(vals), max(vals)
    if top - low < 1e-6:
        return []
    m0, m1 = num(music.get('start')), num(music.get('start')) + num(music.get('duration'))
    flat = lambda v: v <= low * 1.01 + 1e-9   # noqa: E731
    out = []
    if flat(vals[0]):
        out.append([m0, m0 + num(ks[0][0])])
    for k0, k1, v0, v1 in zip(ks, ks[1:], vals, vals[1:]):
        if flat(v0) and flat(v1):
            a, b = m0 + num(k0[0]), m0 + num(k1[0])
            if out and abs(out[-1][1] - a) < 1e-6:
                out[-1][1] = b
            else:
                out.append([a, b])
    if flat(vals[-1]):
        a = m0 + num(ks[-1][0])
        if out and abs(out[-1][1] - a) < 1e-6:
            out[-1][1] = m1
        else:
            out.append([a, m1])
    return [(max(m0, x), min(m1, y)) for x, y in out if min(m1, y) - max(m0, x) > 1e-6]


def spoken_low(work, voice, music):
    """口播这一段转写过的：[(从, 到)…]，音乐压到底、又照逐词表真在说话的时候。没有逐词表回 None。"""
    from . import ops
    media = str(voice.get('media')).replace('\\', '/')
    rows = ops.talk_words(work, [media]).get(media)
    if not rows or voice.get('reverse'):
        return None
    talk = []
    for a, b in sorted(ops.talk_times(voice, rows)):
        if talk and a - talk[-1][1] < 0.3:   # 词和词之间
            talk[-1][1] = max(talk[-1][1], b)
        else:
            talk.append([a, b])
    return [(max(a, x), min(b, y)) for a, b in talk for x, y in ducked_runs(music) if min(b, y) > max(a, x)]


def duck_note(work, doc, hits, budget, name=''):
    """cut duck 以后：挑一段口播正在说、音乐压到底的时候（最多量 2 秒），量口播和压低后的音乐各多响，差多少分贝。
    口播只认这一刻真出声的片段：音量 0（静音的原声）、静音轨上的不算；量的那几秒落在音乐压低的那段里，不去量没压的地方。
    口播转写过的，再挑照逐词表真在说话的那一段。"""
    from . import ops
    if not can_read() or not budget():
        return ''
    moved = {c.get('id') for _, c, _, keys in hits if 'keys' in keys}
    for tr, music, _, keys in hits:
        if 'keys' not in keys or not has_sound(doc, music):
            continue
        runs = ducked_runs(music) or [(num(music.get('start')), num(music.get('start')) + num(music.get('duration')))]
        voices = []
        for vt in doc.get('tracks') or []:
            if not isinstance(vt, dict) or vt.get('kind') == 'text' or vt is tr or vt.get('muted') is True:
                continue
            for v in vt.get('clips') or []:
                if not isinstance(v, dict) or v.get('id') in moved or not ops.audible(doc, vt, v) or not has_sound(doc, v) or source_time(doc, v, num(v.get('start'))) is None:
                    continue   # 和 cut duck 认口播同一个口径：静音、音量 0、定格、图片都不算出声
                for r0, r1 in runs:
                    a, b = max(r0, num(v.get('start'))), min(r1, num(v.get('start')) + num(v.get('duration')))
                    if b - a >= 0.3 and value_at(v, 'volume', (a + b) / 2) > 1e-3:
                        voices.append((0 if ops.VOICE.search(str(vt.get('name') or '')) else 1, -(b - a), vt, v, a, b))
        if not voices:
            continue
        for _, _, vt, voice, a, b in sorted(voices, key=lambda x: (x[0], x[1])):
            span = min(2.0, b - a - 0.6) if b - a > 1.2 else b - a
            low = spoken_low(work, voice, music)
            if low is not None:
                a, b = max(low, key=lambda x: x[1] - x[0], default=(0, 0))
                span = min(2.0, b - a)
            if span >= 0.1:
                break
        else:
            continue
        mid = (a + b) / 2
        t0 = mid - span / 2
        got_m = levels(work, music['media'], source_time(doc, music, t0), span * (num(music.get('speed'), 1) or 1))
        got_v = levels(work, voice['media'], source_time(doc, voice, t0), span * (num(voice.get('speed'), 1) or 1)) if budget() else None
        if not got_m or not got_v:
            return ''
        gm = 20 * math.log10(max(value_at(music, 'volume', mid), 1e-3))
        gv = 20 * math.log10(max(value_at(voice, 'volume', mid), 1e-3))
        lm, lv = got_m[0] + gm, got_v[0] + gv
        head = (f'核对 {music.get("id")}：第 {sec_(t0)} 到 {sec_(t0 + span)} 秒音乐压低了，{vt.get("id")} 的 {voice.get("id")} 在出声，实测平均：'
                f'{voice.get("id")} 约 {lv:.1f} dB，压低后的 {music.get("id")} 约 {lm:.1f} dB，')
        if got_v[1] <= QUIET:
            return head + f'这几秒 {voice.get("id")} 的素材本身几乎没声音（最响 {got_v[1]:.0f} dB），比不出口播和音乐谁响；要核就用 cut mix {name or "集名"} --voice {vt.get("id")} 量说话的地方。'
        gap = lv - lm
        if gap >= 6:
            return head + f'音乐比它低 {gap:.1f} dB。'
        if gap >= 0:
            return head + f'音乐只比它低 {gap:.1f} dB，两边差不多响，口播会被盖住：--db 写得更低（比如 -20）加 --replace 再压一次。'
        return head + f'音乐反而比它响 {-gap:.1f} dB，口播会被盖住：--db 写得更低（比如 -20）加 --replace 再压一次。'
    return ''


# ---------- 转场 ----------

def seam_note(work, doc, pairs, budget):
    """[(前一段, 后一段)]：切点前后各一帧的平均亮度。"""
    if not pairs or not can_read() or not budget():
        return ''
    pairs = pairs[:6]
    items = []
    for a, b in pairs:
        ta = num(a.get('start')) + num(a.get('duration')) - 1 / 30
        for cc, t in ((a, ta), (b, num(b.get('start')))):
            if cc.get('solid') or not cc.get('media'):
                return ''
            items.append((cc['media'], source_time(doc, cc, t), (0, 0, 1, 1)))
    got = grab(work, items)
    if not got:
        return ''
    mean = [sum(v) / len(v) for v in got]
    rows = []
    for n, (a, b) in enumerate(pairs):
        x, y = mean[2 * n], mean[2 * n + 1]
        rows.append((abs(x - y), num(b.get('start')), x, y))
    worst = max(rows)
    said = (f'核对：量了 {len(rows)} 处切点前后各一帧的平均亮度（0 到 1）：'
            + '；'.join(f'第 {two(at).rstrip("0").rstrip(".")} 秒从 {two(x)} 到 {two(y)}' for _, at, x, y in rows)
            + f'。跳得最大的是第 {two(worst[1]).rstrip("0").rstrip(".")} 秒，差 {two(worst[0])}')
    return said + ('（差 0.3 以上，叠化中间会有一下明显变亮或变暗）。' if worst[0] >= .3 else '。')


def seam_pairs(doc, hits):
    out = []
    for tr, c in hits:
        clips = sorted((x for x in tr.get('clips') or [] if isinstance(x, dict)), key=lambda x: num(x.get('start')))
        for a, b in zip(clips, clips[1:]):
            if a is c and abs(num(a.get('start')) + num(a.get('duration')) - num(b.get('start'))) < 1e-3:
                out.append((a, b))
    return out


def join_note(work, doc, before, hits, budget):
    """cut rm --magnet / --ripple 以后：每条轨上合拢后新接上的那一处（后一段挪过来了、前一段没动），量接缝两边的画面亮度和原声。"""
    if not can_read() or not budget():
        return ''
    moved = {id(c) for tr, c, new, keys in hits if not new and 'start' in keys}
    out = []
    here = {c.get('id') for t in doc.get('tracks') or [] if isinstance(t, dict) for c in t.get('clips') or [] if isinstance(c, dict)}
    gone = {tid for cid, (tid, _) in ((before or {}).get('clips') or {}).items() if cid not in here}
    tracks = [t for t in doc.get('tracks') or [] if isinstance(t, dict) and t.get('kind') in ('video', 'audio')]
    for tr in sorted(tracks, key=lambda t: t.get('id') not in gone):   # 先量删掉片段的那条轨
        clips = sorted((x for x in tr.get('clips') or [] if isinstance(x, dict)), key=lambda x: num(x.get('start')))
        pair = next(((a, b) for a, b in zip(clips, clips[1:]) if id(b) in moved and id(a) not in moved
                     and abs(num(a.get('start')) + num(a.get('duration')) - num(b.get('start'))) < 1e-3), None)
        if not pair or len(out) >= 2 or not budget():
            continue
        a, b = pair
        at = num(b.get('start'))
        said = f'核对：删完合拢后 {tr.get("id")} 第 {sec_(at)} 秒新接上 {a.get("id")} 和 {b.get("id")}'
        bits = []
        if tr.get('kind') == 'video' and a.get('media') and b.get('media') and not a.get('solid') and not b.get('solid'):
            got = grab(work, [(a['media'], source_time(doc, a, at - 1 / 30), (0, 0, 1, 1)), (b['media'], source_time(doc, b, at), (0, 0, 1, 1))])
            if got:
                x, y = (sum(v) / len(v) for v in got)
                bits.append(f'前后一帧平均亮度从 {two(x)} 到 {two(y)}' + ('，跳得明显' if abs(x - y) >= .3 else ''))
        loud = []
        for cc, edge, word in ((a, 'tail', '结尾'), (b, 'head', '开头')):
            if not has_sound(doc, cc) or cc.get('reverse') or cc.get('freeze') or not budget():
                continue
            i, sp, d = num(cc.get('in')), num(cc.get('speed'), 1) or 1, num(cc.get('duration'))
            got = levels(work, cc['media'], i if edge == 'head' else max(i, i + d * sp - 0.03), 0.03)
            if got:
                loud.append(got[1])
                bits.append(f'{cc.get("id")} {word}那 30 毫秒原声最响 {got[1]:.1f} dB')
        if len(loud) == 2 and min(loud) > QUIET:
            bits.append('两边都在声音里，接上的地方可能听得出一下断')
        if bits:
            out.append(said + '：' + '，'.join(bits) + '。')
    return '\n'.join(out)


# ---------- 画布 ----------

def canvas_note(doc, name):
    W, H, bg = canvas_of(doc)
    short = []
    seen = 0
    for tr in doc.get('tracks') or []:
        if not isinstance(tr, dict) or tr.get('kind') != 'video' or tr.get('hidden'):
            continue
        for c in tr.get('clips') or []:
            if not isinstance(c, dict) or c.get('hidden') or seen >= 200:
                continue
            seen += 1
            t = num(c.get('start')) + min(num(c.get('duration')) / 2, .5)
            L = layout(doc, c, t)
            if not L:
                continue
            box = image_box(L)
            gaps = [round(v) for v in (box[0], W - box[2], box[1], H - box[3])]
            if max(gaps) >= 1 or outside(box, W, H):
                short.append((tr, c, L, box, t))
    if not seen:
        return ''
    main = [x for x in short if x[0].get('main') or x[0] is next((t for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') == 'video'), None)]
    if not main:
        return f'核对：量了 {seen} 段画面，主轨的画面都正好铺满新画布 {px(W)}×{px(H)}。'
    tr, c, L, box, t = main[0]
    pts = grid(W, H)
    mine = sum(1 for X, Y in pts if shows(c, L, mask_of(c), X, Y)) / len(pts)
    k = cover_scale(c, L, W, H, t)
    gaps = [('左', box[0]), ('右', W - box[2]), ('上', box[1]), ('下', H - box[3])]
    said = (f'核对：新画布 {px(W)}×{px(H)} 上主轨有 {len(main)} 段没铺满或出画，比如 {c.get("id")}（素材 {px(L["mw"])}×{px(L["mh"])}）'
            f'只盖住画布 {round(mine * 100)}%' + ('，' + '、'.join(f'{s}边露 {px(v)} 像素' for s, v in gaps if v >= 1) if any(v >= 1 for _, v in gaps) else '')
            + (f'，露出来的是{ground(doc)}' if mine < .995 else ''))
    if k:
        said += f'；要铺满写 cut set {name} {c.get("id")} scale={k:.3g}（会裁掉一部分）' + ('' if (doc.get('canvas') or {}).get('fill') else f'，或 cut canvas {name} --fill blur 在空出来的地方垫模糊画面')
    return said + '。'


# ---------- 变速 ----------

def speed_note(doc, name, tr, c):
    """cut set speed= 以后：这段现在占时间线哪几秒、读素材哪几秒，和同一条轨后面那段之间空出或叠了多少；空出来的那几秒画布上有没有别的画面。"""
    s, d, sp, i = num(c.get('start')), num(c.get('duration')), num(c.get('speed'), 1) or 1, num(c.get('in'))
    end = s + d
    said = f'核对 {c.get("id")}：现在占第 {sec_(s)} 到 {sec_(end)} 秒，读素材第 {sec_(i)} 到 {sec_(i + d * sp)} 秒'
    later = sorted((x for x in tr.get('clips') or [] if isinstance(x, dict) and x is not c and num(x.get('start')) >= s + 1e-6), key=lambda x: num(x.get('start')))
    if not later:
        return said + f'，{tr.get("id")} 上它后面没有别的片段。'
    nxt = later[0]
    gap = num(nxt.get('start')) - end
    if abs(gap) < 0.02:
        return said + f'，和后面的 {nxt.get("id")} 正好接上。'
    if gap < 0:
        return said + f'，和后面的 {nxt.get("id")} 叠了 {sec_(-gap)} 秒。'
    said += f'，和后面的 {nxt.get("id")} 之间空出 {sec_(gap)} 秒（第 {sec_(end)} 到 {sec_(end + gap)} 秒）'
    if tr.get('kind') != 'video':
        return said + '，这几秒这条轨没声音。'
    empty = sum(1 for k in range(5) if not live_at(doc, end + gap * (k + .5) / 5))
    if empty == 5:
        hint = f'：cut move {name} {nxt.get("id")} --at {sec_(end)} --magnet' if tr.get('main') else ''
        return said + f'，这几秒画布上什么画面都没有，露出{ground(doc)}；要接上{hint or "就把后面那段挪过来"}。'
    if empty:
        return said + '，这几秒里有一部分时间画布上什么画面都没有。'
    return said + '，这几秒有别的轨的画面垫着。'


# ---------- 接到回话上 ----------

def after(work, op, before, doc, text, name=''):
    """step 改成以后调：在回话后面接核对句。任何地方量不出都照原样回。"""
    if not isinstance(text, str) or not isinstance(doc, dict) or before is None:
        return text
    t0 = time.perf_counter()
    _deadline[0] = t0 + WALL
    try:
        note = notes(work, op, before, doc, name or str(doc.get('name') or ''), lambda: time.perf_counter() - t0 < LIMIT, text)
    except Exception:   # noqa: BLE001  核对量是附加的，算错了也不能让改好的一步报失败
        note = ''
    try:   # 这一步动过的片段牵涉到被上层整个盖住的转场：提醒，给换进这一层的命令
        from . import seam_cover
        note = '\n'.join(x for x in (note, seam_cover.reply(work, doc, changed(before, doc), name or str(doc.get('name') or ''))) if x)
    except Exception:   # noqa: BLE001
        pass
    finally:
        _deadline[0] = None
    return text + ('\n' + note if note else '')


def saying(work, op, before, say, name=''):
    """把 step 的 say(doc) 换成「原来那句 + 核对量」。"""
    return lambda doc: after(work, op, before, doc, say(doc), name)


def notes(work, op, before, doc, name, budget, text=''):
    out = []
    if op == 'canvas':
        old, new = before.get('canvas') or {}, doc.get('canvas') or {}
        if old != new and old.get('fill') == new.get('fill'):   # 改了背景填充的那一下由 picture_facts.fill_note 说
            out.append(canvas_note(doc, name))
        return ''.join(out)
    if op == 'mark':
        return mark_note(work, doc, before, budget)
    hits = changed(before, doc)
    if not hits:
        return ''
    if op == 'transition':
        return seam_note(work, doc, seam_pairs(doc, [(tr, c) for tr, c, _, keys in hits if 'transition' in keys and c.get('transition')]), budget)
    if op == 'detach':
        return ''.join(sound_note(work, doc, c, detached=True) for tr, c in [(tr, c) for tr, c, new, _ in hits if new and tr.get('kind') == 'audio'][:2] if budget())
    if op == 'curve':
        return curve_note(before, hits)
    if op == 'freeze':
        return freeze_note(work, doc, hits, budget)
    if op == 'rm':
        return join_note(work, doc, before, hits, budget)
    if op == 'duck':
        return duck_note(work, doc, hits, budget, name)
    if op in ('split', 'trim'):
        cuts = [h for h in hits if h[0].get('kind') in ('video', 'audio') and (h[2] if op == 'split' else not h[2] and h[3] & {'in', 'duration'})]   # 先挑刀口，被连带挪的不占名额
        cuts.sort(key=lambda h: (text or '').find(str(h[1].get('id'))) % 10 ** 9)   # 回话先点名的（命令改的那段）先量，连带剪短的排后
        return '\n'.join(x for x in (edge_sound(work, doc, op, tr, c, new, keys) for tr, c, new, keys in cuts[:4] if budget()) if x)
    if op not in VIS_OPS:
        return ''
    named = set(re.findall(r'\b[a-z]_[0-9a-f]{4,}\b', text or ''))

    def mine(c, keys, watch):   # 只挪了前后（插入、定格、磁吸把后面顺延）的片段，回话里点了名才报
        return bool(keys & (watch - {'start'})) or ('start' in keys and c.get('id') in named)
    vids = [(tr, c, keys, new) for tr, c, new, keys in hits if tr.get('kind') == 'video' and (new or mine(c, keys, set(GEO + ('keys', 'track')) - {'duration'}))]   # 只改了长短（变速）不报摆法
    texts = [(tr, c) for tr, c, new, keys in hits if tr.get('kind') == 'text' and (new or mine(c, keys, set(TEXTY + ('keys', 'track'))))]
    sounds = [(tr, c) for tr, c, new, keys in hits if op == 'set' and tr.get('kind') in ('video', 'audio') and keys & {'volume', 'keys'}
              and ('volume' in keys or (c.get('keys') or {}).get('volume'))]
    for tr, c, keys, new in vids[:3]:
        out.append(video_note(doc, name, tr, c, keys, work))
    if len(vids) > 3:
        out.append(f'另有 {len(vids) - 3} 段画面也改了，用 cut show {name} 片段编号 看。')
    for tr, c in texts[:3]:
        out.append(text_note(doc, work, name, tr, c, budget))
    if len(texts) > 3:
        out.append(f'另有 {len(texts) - 3} 段字也改了，这里只核了前 3 段。')
    for tr, c, new, keys in [h for h in hits if op == 'set' and not h[2] and 'speed' in h[3] and h[0].get('kind') in ('video', 'audio')][:2]:
        out.append(speed_note(doc, name, tr, c))
    for tr, c in sounds[:2]:
        if budget():
            out.append(sound_note(work, doc, c))
    fades = [(c, keys & {'fade_in', 'fade_out'}) for tr, c, new, keys in hits if op == 'set' and not new and tr.get('kind') in ('video', 'audio') and keys & {'fade_in', 'fade_out'}]
    for c, keys in fades[:2]:
        if budget():
            out.append(fade_note(work, doc, c, keys))
    return '\n'.join(x for x in out if x)
