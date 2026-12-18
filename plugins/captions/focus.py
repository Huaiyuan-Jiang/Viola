"""captions focus：点睛文字。一个词或一句话的出场动作：弹出、淡入上移、打字机、划线强调、放大。
时长和缓动都能调，出透明短片。"""
import math
from pathlib import Path

from . import clip, parse, render
from .common import Bad, parse_time, secs
from .tone import Sampler

USAGE = ('captions focus "字" --kind pop|rise|type|underline|zoom [--dur 秒] [--in 动作用多久] [--out 淡出多久] [--ease linear|in|out|in_out|back] '
         '[--pos 下|中|上 | --xy 中心x,中心y] [--color #色] [--hi #色] [--font-size 像素] [--preset 名] [--style 样式.json] [--name 名] '
         '[--ep 集名] [--size 宽x高] [--fps 帧率] [--at 时间线上的秒] [--track 轨] [--tone light|dark | --tone-from 底下的视频 [--tone-offset 秒]]')
KINDS = {'pop': '弹出：从小到大弹出来（过冲一点再落回），同时淡入', 'rise': '淡入上移：从下面一点淡入、升到位置',
         'type': '打字机：一个字一个字打出来', 'underline': '划线强调：字在，一条线从左划到右', 'zoom': '放大：字慢慢放大一圈'}
EASES = ('linear', 'in', 'out', 'in_out', 'back')


def ease(name, u):
    u = min(1.0, max(0.0, u))
    if name == 'in':
        return u * u * u
    if name == 'out':
        return 1 - (1 - u) ** 3
    if name == 'in_out':
        return 3 * u * u - 2 * u * u * u
    if name == 'back':
        c1, c3 = 1.70158, 2.70158
        return 1 + c3 * (u - 1) ** 3 + c1 * (u - 1) ** 2
    return u


def parser():
    p = clip.Parser(USAGE)
    p.add_argument('text')
    p.add_argument('--kind', default='pop', choices=list(KINDS))
    p.add_argument('--dur', default='2')
    p.add_argument('--in', dest='tin', default='')
    p.add_argument('--out', dest='tout', default='0.25')
    p.add_argument('--ease', default='', choices=[''] + list(EASES))
    p.add_argument('--pos', default='中', choices=['下', '中', '上'])
    p.add_argument('--xy', default='')
    p.add_argument('--color', default='')
    p.add_argument('--hi', default='')
    p.add_argument('--font-size', dest='font_size', default='')
    clip.common_args(p)
    return p


def num(text, what, lo, hi):
    try:
        v = float(text)
    except ValueError:
        raise Bad(f'{what} 要写一个数，你写的是 {text!r}。')
    if not lo <= v <= hi:
        raise Bad(f'{what} 要在 {lo:g} 到 {hi:g} 之间，你写的是 {text}。')
    return v


def run(args, ctx):
    a = parser().parse_args(args)
    work = ctx['work']
    text = a.text.strip()
    if not text:
        raise Bad('字是空的。写一个词或一句话。')
    if len(text) > 80:
        raise Bad('点睛文字是一个词或一句话，这段超过 80 个字。长的字幕用 captions srt。')
    dur = num(a.dur, '--dur', 0.2, 120)
    default_in = {'pop': 0.35, 'rise': 0.45, 'type': min(2.0, 0.09 * len(text) + 0.2), 'underline': 0.5, 'zoom': min(dur, 1.2)}[a.kind]
    tin = num(a.tin, '--in', 0.05, 30) if a.tin else min(default_in, dur)
    tout = num(a.tout, '--out', 0, 30)
    if tin + tout > dur + 1e-9:
        raise Bad(f'动作 {secs(tin)} 秒加淡出 {secs(tout)} 秒比整段（{secs(dur)} 秒）还长。缩短 --in、--out，或者加长 --dur。')
    name_ease = a.ease or {'pop': 'back', 'rise': 'out', 'type': 'linear', 'underline': 'in_out', 'zoom': 'out'}[a.kind]
    W, H, fps, why, ep, style, note, painter = clip.setup(a, ctx)
    if a.color:
        style['color'] = clip_color(a.color, '--color')
    if a.hi:
        style['hi_color'] = clip_color(a.hi, '--hi')
    if a.font_size:
        style['size'] = num(a.font_size, '--font-size', 10, 600)
    style['max_lines'] = 3
    style['box'] = style['box'] if style['box'] != 'bar' else 'block'
    if a.xy:
        try:
            cx, cy = [float(v) for v in a.xy.split(',')]
            if cx != cx or cy != cy:   # nan 往哪比都是假，下面「出了画面」那一关拦不住
                raise ValueError
        except ValueError:
            raise Bad(f'--xy 写成 中心x,中心y（画布上的像素），你写的是 {a.xy!r}。')
        style['position'] = 'middle'
    else:
        cx, cy = None, None
        style['position'] = {'下': 'bottom', '中': 'middle', '上': 'top'}[a.pos]
    units = [parse.pieces(line) if n == 0 else [('\n', False)] + parse.pieces(line) for n, line in enumerate(text.split('\n'))]
    flat = [u for part in units for u in part]
    block = render.build(painter, [flat], [style], H)
    if cx is not None:   # 指定了中心：整块挪到那里（先排在正中，再平移）
        l, t, r, b = block.text_rect()
        dx, dy = cx - (l + r) / 2, cy - (t + b) / 2
        for ln in block.lines:
            ln['x'] += dx
            ln['y'] += dy
        if block.text_rect()[0] < 0 or block.text_rect()[2] > W or block.text_rect()[1] < 0 or block.text_rect()[3] > H:
            raise Bad('--xy 把字放到画面外面去了。换一个中心点，或者让字小一点（--font-size）。')
    lh = block.lines[0]['h']
    grow = 0.45 if a.kind in ('pop', 'zoom') else 0.0
    ext = block.extent(grow)
    if a.kind == 'rise':
        ext = (ext[0], ext[1], ext[2], ext[3] + lh * 0.9)
    top, bh = clip.band_of([ext], W, H)
    inv = False
    tone_note = '字用默认的浅色字加粗黑描边（不看底下的画面）'
    if a.tone:
        inv, tone_note = a.tone == 'dark', f'字用{"浅" if a.tone == "light" else "深"}色（--tone 指定）'
    elif a.tone_from:
        s = Sampler(work, a.tone_from, W, H)
        try:
            at0 = parse_time(a.at, '--at') if a.at else 0.0
            v = s.luma(at0 + parse_time(a.tone_offset, '--tone-offset'), at0 + dur + parse_time(a.tone_offset, '--tone-offset'), block.text_rect())
        finally:
            s.close()
        inv = v >= style['tone_threshold']
        tone_note = f'按 {s.path.name} 底下的画面量亮度 {v:.2f}，用了{"深色字加白描边" if inv else "浅色字"}'
    st = block.segs[0].st_light if inv else block.segs[0].st
    cache = {}

    def alpha_of(t):
        out = 1.0
        if tout > 0 and t > dur - tout:
            out = max(0.0, (dur - t) / tout)
        return out

    def frame_at(f):
        t = min(dur, (f + 0.5) / float(fps))
        u = t / tin if tin > 0 else 1.0
        e = ease(name_ease, u)
        alpha, kscale, rise, chars, bar = alpha_of(t), 1.0, 0.0, None, None
        if a.kind == 'pop':
            kscale = 0.4 + 0.6 * e
            alpha *= min(1.0, u * 3)
        elif a.kind == 'rise':
            rise = (1 - e) * lh * 0.9
            alpha *= e
        elif a.kind == 'type':
            chars = min(len(text), max(1, math.ceil(len(text) * e - 1e-9))) if u < 1 else len(text)
        elif a.kind == 'underline':
            bar = e
        elif a.kind == 'zoom':
            kscale = 1.0 + 0.3 * e
            alpha *= min(1.0, t / 0.12)
        key = (round(alpha, 3), round(kscale, 3), round(rise, 1), chars, None if bar is None else round(bar, 3))
        if key not in cache:
            cache.clear()   # 状态按时间往前走，不会回头：只留最近一个，长片不占内存
            cache[key] = clip.render_frame(W, bh, lambda img: draw(img, block, top, st, inv, alpha, kscale, rise, chars, bar))
        return cache[key]

    rel, n = clip.write_mov(work, a.name or f'点睛_{a.kind}', W, bh, fps, dur, frame_at)
    at = parse_time(a.at, '--at') if a.at else 0.0
    extra = [f'- 做法：{a.kind}（{KINDS[a.kind]}），动作 {secs(tin)} 秒、缓动 {name_ease}，{"最后 " + secs(tout) + " 秒淡出" if tout else "不淡出"}；{note}；{tone_note}。']
    lines = clip.advice(a, ep, rel, at, n / float(fps), W, H, top, bh, fps, n, why, extra=extra)
    ctx['emit']('made', what='点睛文字片', file=rel)
    return '\n'.join(lines), 0


def clip_color(v, what):
    import re
    if not re.fullmatch(r'#[0-9a-fA-F]{6}', v.strip()):
        raise Bad(f'{what} 写成 #ffd23f 这样的颜色，你写的是 {v!r}。')
    return v.strip().lower()


def draw(img, block, oy, st, inv, alpha, kscale, rise, chars, bar):
    """点睛文字的一帧。整块字当一个整体：放大以字块的中心为中心，上移是整块一起移；打字机是只画前 chars 个字。"""
    l, t, r, b = block.text_rect()
    cx, cy = (l + r) / 2, (t + b) / 2
    layer = render.Image.new('RGBA', img.size, (0, 0, 0, 0))
    if chars is None:
        block.draw(layer, oy, None, inv)
    else:
        sub = [u for u in block.segs[0].units]
        keep, n = [], 0
        for u in sub:
            if u[0] == '\n':
                keep.append(u)
                continue
            take = max(0, min(len(u[0]), chars - n))
            n += len(u[0])
            keep.append((u[0][:take], u[1]))
        saved = block.segs[0].units    # 位置按完整的字排好，没打出来的小块只画已经打出来的那几个字
        try:
            block.segs[0].units = keep
            block.draw(layer, oy, None, inv)
        finally:
            block.segs[0].units = saved
    if bar is not None and bar > 0:
        draw_bar(layer, block, oy, st, bar)
    if kscale != 1.0 or rise or alpha < 1.0:
        w, h = layer.size
        cyl = cy - oy
        if kscale != 1.0:
            nw, nh = max(1, int(round(w * kscale))), max(1, int(round(h * kscale)))
            big = layer.resize((nw, nh), render.Image.LANCZOS)
            out = render.Image.new('RGBA', layer.size, (0, 0, 0, 0))
            render.put(out, big, cx - cx * kscale, cyl - cyl * kscale - rise)
            layer = out
        elif rise:
            out = render.Image.new('RGBA', layer.size, (0, 0, 0, 0))
            render.put(out, layer, 0, rise)
            layer = out
        if alpha < 1.0:
            layer.putalpha(layer.getchannel('A').point(lambda v: int(v * alpha + 0.5)))
    img.alpha_composite(layer)


def draw_bar(layer, block, oy, st, progress):
    """划线：每一行的下面一条线，按字宽累计，从第一行左边划到最后一行右边。"""
    lines = block.lines
    total = sum(l['w'] for l in lines)
    done = total * progress
    thick = max(2, int(round(st['size'] * 0.09 * lines[0]['px'] / st['size'])))
    color = st['hi_color']
    for ln in lines:
        take = min(ln['w'], max(0.0, done))
        done -= ln['w']
        if take <= 0:
            continue
        y = ln['y'] + ln['h'] * 0.98 - oy
        bar = render.Image.new('RGBA', (max(1, int(round(take))), thick), render.rgb(color))
        render.put(layer, bar, ln['x'], y)
