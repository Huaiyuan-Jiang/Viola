"""gfx pair：左右（或上下）并排对比。两段素材放进同一个画面，各带一个小标题，按帧对齐（左边第 i 帧和右边第 i 帧同时出现）。
做成一段不透明的短片（显卡编码）。时间线自己的片段也能拼出并排，回话里一并给出写法，但对齐靠入点。"""
import argparse
import re
from fractions import Fraction
from pathlib import Path

from . import draw, masked
from .common import CPU, Bad, arg_error, FRAME_LIMIT, cpu_said, Spool, encode, inside, load_style, masked_along, out_path, pick_canvas, probe, scale_filter, secs, show_rate
from .frames import slow_of, whole

USAGE = ('gfx pair 左素材 右素材 [--left-from 帧] [--right-from 帧] [--frames 帧数] [--titles "左标题|右标题"] [--layout lr|tb] '
         '[--slow 1] [--ep 集名] [--fit fit|fill] [--name 文件名] [--style 样式.json]')
RENDER_LIMIT = 600


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(arg_error(message, USAGE))


def parser():
    p = Parser(prog='gfx pair', add_help=False, allow_abbrev=False)
    p.add_argument('left')
    p.add_argument('right')
    p.add_argument('--left-from', default='0')
    p.add_argument('--right-from', default='0')
    p.add_argument('--frames', default='')
    p.add_argument('--titles', default='')
    p.add_argument('--layout', default='lr', choices=['lr', 'tb'])
    p.add_argument('--slow', default='1')
    p.add_argument('--ep', default='')
    p.add_argument('--fit', default='fit', choices=['fit', 'fill'])
    p.add_argument('--name', default='')
    p.add_argument('--style', default='')
    return p


def shares(work, way, other):
    """这一边要换成遮好的那份，而另一边放的就是带着同一件遮挡的成片。"""
    try:
        chain = masked._roots(work, other, 0.0, 1.0)[0]['chain']
        return bool(way[5]) and bool({x.split('（')[0] for x in way[5]} & masked._covered(work, chain))
    except masked.BROKEN:
        return False


def run(args, ctx):
    a = parser().parse_args(args)
    work = ctx['work']
    lrel, lpath = inside(work, a.left, what='左边的素材')
    rrel, rpath = inside(work, a.right, what='右边的素材')
    li, ri = probe(lpath), probe(rpath)
    for rel, info in ((lrel, li), (rrel, ri)):
        if info['vfr']:
            raise Bad(f'{rel} 不是固定帧率，按帧对齐会错。先转成固定帧率再做。')
    if abs(float(li['fps']) - float(ri['fps'])) > 0.01:
        raise Bad(f'左右两段帧率不一样（{show_rate(li["fps"])} 和 {show_rate(ri["fps"])} 帧/秒），一帧对一帧没有意义。先把其中一段转成同一个帧率再做。')
    lf, rf = whole(a.left_from, '--left-from'), whole(a.right_from, '--right-from')
    avail = min(li['frames'] - lf, ri['frames'] - rf)
    if lf >= li['frames'] or rf >= ri['frames']:
        raise Bad(f'起点超出了素材：左边 {lrel} 有 {li["frames"]} 帧，右边 {rrel} 有 {ri["frames"]} 帧（帧号从 0 数）。')
    n = whole(a.frames, '--frames') if a.frames else avail
    cut_short = not a.frames and n > min(FRAME_LIMIT, RENDER_LIMIT)
    if cut_short:   # 没写 --frames：做前面能做的那一截并说一句，不回「拆成几段」让模型去试 --frames 1
        n = min(FRAME_LIMIT, RENDER_LIMIT)
    if not 1 <= n <= avail:
        raise Bad(f'--frames 要在 1 到 {avail} 之间（两段从各自起点往后都有这么多帧可用），你写的是 {a.frames}。')
    if n > min(FRAME_LIMIT, RENDER_LIMIT):
        raise Bad(f'一次最多做 {RENDER_LIMIT} 帧，这一段 {n} 帧。拆成几段做。')
    slow = slow_of(a.slow)
    titles = [t.strip() for t in a.titles.split('|')] if a.titles else ['', '']
    if len(titles) != 2:
        raise Bad('--titles 写成 左标题|右标题（中间一条竖线）。')
    draw.need()
    style, style_note = load_style(work, a.style)
    W, H, F, canvas_note = pick_canvas(work, a.ep, (1920, 1080, li['fps'], f'画面 1920×1080、{show_rate(li["fps"])} 帧/秒（没写 --ep 集名）'))
    u = H / 1080 * style['scale']
    gap = round(12 * u)
    title_h = round(64 * u) if any(titles) else 0
    if a.layout == 'lr':
        cw, ch = (W - gap) // 2 // 2 * 2, (H - title_h) // 2 * 2
        cells = [(0, title_h), (W - cw, title_h)]
    else:
        cw, ch = W // 2 * 2, (H - gap - 2 * title_h) // 2 // 2 * 2
        cells = [(0, title_h), (0, title_h * 2 + ch + gap)]
    hold = max(1, round(float(F / li['fps']) * slow))
    total = n * hold
    stem = a.name or f'并排_{re.sub(r"_?帧[0-9]+-[0-9]+$", "", Path(lrel).stem)[:12]}_对_{re.sub(r"_?帧[0-9]+-[0-9]+$", "", Path(rrel).stem)[:12]}'
    out_rel, out_abs = out_path(work, stem, '.mp4')
    base = draw.canvas(W, H, style['panel'], 255)
    f = draw.font(work, style, 36 * u, bold=True)
    for (cx, cy), words in zip(cells, titles):
        if words:
            t = draw.text_layer(f, words, style['text'])
            tx = cx + (cw - t.width) / 2
            ty = cy - title_h + (title_h - t.height) / 2 if a.layout == 'lr' else cy - title_h + (title_h - t.height) / 2
            draw.put(base, t, tx, ty)
    chain = scale_filter(li['width'], li['height'], cw, ch, a.fit, style['panel'])
    chain_r = scale_filter(ri['width'], ri['height'], cw, ch, a.fit, style['panel'])
    # 打过码、去过水印的那一边，画面用遮好的那份。一边原片、一边它的成片，是拿处理前后作比较：不换，只说一声
    way_l = masked_along(work, lrel, lpath, li, lf, n, '做并排')
    way_r = masked_along(work, rrel, rpath, ri, rf, n, '做并排')
    bare = [f'{side}边的 {rel} {way[6]}' for side, rel, way in (('左' if a.layout == 'lr' else '上', lrel, way_l), ('右' if a.layout == 'lr' else '下', rrel, way_r)) if way[6]]
    if lrel != rrel and (way_l[0] == rrel or way_r[0] == lrel or shares(work, way_l, rrel) or shares(work, way_r, lrel)):
        bare = [f'并排里有一边是没遮过的画面，另一边是遮好的（{"、".join(dict.fromkeys([*way_l[5], *way_r[5]]))}），当成处理前后作比较来做的，没有换。遮住的东西在没遮的那一边看得见：用户不是要这样比，就两边都用遮好的那份重做。']
        way_l, way_r = (lrel, lpath, li, lf, way_l[4], [], ''), (rrel, rpath, ri, rf, way_r[4], [], '')
    sp_l = Spool(ctx, way_l[1], way_l[2], way_l[3], way_l[3] + n - 1, chain, cw * ch * 3)
    try:
        sp_r = Spool(ctx, way_r[1], way_r[2], way_r[3], way_r[3] + n - 1, chain_r, cw * ch * 3)
        try:
            def feed(writer):
                for lf_bytes, rf_bytes in zip(sp_l.frames(), sp_r.frames()):
                    im = base.copy()
                    for (cx, cy), data in zip(cells, (lf_bytes, rf_bytes)):
                        im.paste(draw.Image.frombytes('RGB', (cw, ch), data), (cx, cy))
                    writer.put(im.convert('RGB').tobytes(), hold)
            used = encode(out_abs, W, H, F, feed)
        finally:
            sp_r.drop()
    finally:
        sp_l.drop()
    ctx['emit']('made', what='并排对比', file=out_rel, seconds=round(total / float(F), 3))
    lay, long = '左右' if a.layout == 'lr' else '上下', total / float(F)
    masked.note_from(work, out_rel, [dict(file=way[0], at=0, long=long, speed=n / float(info['fps']) / long, **{'from': way[4]}) for way, info in ((way_l, li), (way_r, ri))], '并排')
    masks = list(dict.fromkeys([*way_l[5], *way_r[5]]))
    lines = [*([f'先看这个：{" ".join(bare)}'] if bare else []), f'做好了{lay}并排：{out_rel}',
             (f'- 这几秒做过 {"、".join(masks)}，画面用的是遮好的那份，遮住的地方还遮着。' if masks else ''),
             f'- {W}×{H}，{show_rate(F)} 帧/秒，共 {secs(total / float(F))} 秒（{total} 格），没有声音。{canvas_note}。{style_note}。',
             (f'- 只做了前 {n} 帧（一次最多 {n} 帧）；后面的接着做写 --left-from {lf + n} --right-from {rf + n}。' if cut_short else ''),
             ('- ' + cpu_said(total, W, H) if used == CPU else ''),
             f'- 左边：{lrel} 第 {lf} 到第 {lf + n - 1} 帧；右边：{rrel} 第 {rf} 到第 {rf + n - 1} 帧。第 i 帧和第 i 帧同时出现，每一帧停 {hold} 格，不插帧。'
             + (f'标题：{titles[0]}｜{titles[1]}。' if any(titles) else ''),
             f'- 放进时间线：cut add 集名 {out_rel} --at 秒（和画布一样大，不用再缩放）。声音要的话把原片段另外 cut add 到音频轨。',
             '- 这一段是做好再放进来的：剪辑页里改不了里面的画面和标题。要改就改参数再跑一次 gfx pair，会另存新文件，不盖旧的。',
             '- 另一种做法是直接用时间线自己的片段拼（剪辑页里能改，但两边靠入点对齐，要自己保证帧对得上）：'
             + ('两条 cut add，各带 scale=0.5，一条 x=-0.5、一条 x=0.5，入点用 --in 帧号f；' if a.layout == 'lr' else '两条 cut add，各带 scale=0.5，一条 y=0.5、一条 y=-0.5，入点用 --in 帧号f；')
             + '再用两条 cut text 放标题。']
    return '\n'.join(x for x in lines if x), 0
