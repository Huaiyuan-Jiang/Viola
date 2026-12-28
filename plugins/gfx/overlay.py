"""gfx overlay：把一张带透明底的图（比如主持人形象）叠在画面上：定位置和大小，进出场带缓动。
图本身放进时间线的图片片段，位置、大小、进出场都写成片段的 x、y、scale 和关键帧，用户之后在剪辑页里还能改。"""
import argparse
import json
import re
import struct

from . import draw, traced
from .common import Bad, arg_error, canvas_of, inside, load_episode, out_path, secs, OUT
from .place import arg

POS = {'右下': (1, 1), '左下': (-1, 1), '右上': (1, -1), '左上': (-1, -1), '居中': (0, 0), '下中': (0, 1), '上中': (0, -1),
       'right-bottom': (1, 1), 'left-bottom': (-1, 1), 'right-top': (1, -1), 'left-top': (-1, -1), 'center': (0, 0)}
ENTER = ('fade', 'slide', 'pop', 'none')
CURVES = ('linear', 'in', 'out', 'in_out')
USAGE = ('gfx overlay 图 集名 --at 秒 --dur 秒 [--pos 右下|左下|右上|左上|居中|下中|x,y] [--height 像素] [--margin 像素] '
         '[--enter fade|slide|pop|none] [--exit fade|slide|none] [--in 0.4] [--out 0.4] [--curve in_out] [--track 轨] [--trim]')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(arg_error(message, USAGE))


def parser():
    p = Parser(prog='gfx overlay', add_help=False, allow_abbrev=False)
    p.add_argument('image')
    p.add_argument('episode')
    p.add_argument('--at', required=True)
    p.add_argument('--dur', required=True)
    p.add_argument('--pos', default='右下')
    p.add_argument('--height', default='')
    p.add_argument('--margin', default='24')
    p.add_argument('--enter', default='fade', choices=ENTER)
    p.add_argument('--exit', default='fade', choices=['fade', 'slide', 'none'])
    p.add_argument('--in', dest='tin', default='0.4')
    p.add_argument('--out', dest='tout', default='0.4')
    p.add_argument('--curve', default='in_out', choices=CURVES)
    p.add_argument('--track', default='图形轨编号')
    p.add_argument('--trim', action='store_true')
    return p


def num(text, what, lo, hi):
    try:
        v = float(text)
    except ValueError:
        raise Bad(f'{what} 要写一个数，你写的是 {text!r}。')
    if not lo <= v <= hi:
        raise Bad(f'{what} 要在 {lo:g} 到 {hi:g} 之间，你写的是 {text}。')
    return v


def png_size(path):
    raw = path.read_bytes()[:32]
    if raw[:8] == b'\x89PNG\r\n\x1a\n' and raw[12:16] == b'IHDR':
        return struct.unpack('>II', raw[16:24])
    return None


def image_size(path):
    if draw.Image is not None:
        try:
            with draw.Image.open(path) as im:
                return im.size
        except OSError:
            raise Bad(f'{path.name} 打不开，不像一张图片。')
    size = png_size(path)
    if not size:
        draw.need()
    return size


def trimmed(work, rel, path):
    """四周全透明的边裁掉，另存一份（图片框比人大，不裁位置会偏）。回 (新相对路径, 新绝对路径, 宽, 高)。"""
    draw.need()
    with draw.Image.open(path) as im:
        im = im.convert('RGBA')
        box = im.getchannel('A').point(lambda v: 255 if v > 8 else 0).getbbox()
        if not box:
            raise Bad(f'{rel} 整张都是透明的，没有可叠的东西。')
        if box == (0, 0, im.width, im.height):
            return rel, path, im.width, im.height
        out_rel, out_abs = out_path(work, f'{path.stem}_裁边', '.png')
        draw.save_png(im.crop(box), out_abs)
        traced.made(work, out_abs, '裁边')
        return out_rel, out_abs, box[2] - box[0], box[3] - box[1]


def run(args, ctx):
    a = parser().parse_args(args)
    work = ctx['work']
    rel, path = inside(work, a.image, what='图')
    if path.suffix.lower() not in ('.png', '.webp', '.gif', '.tif', '.tiff'):
        raise Bad(f'{rel} 不是能带透明底的图片（要 png、webp 这类）。透明视频不支持，换成 png。')
    name, doc = load_episode(work, a.episode)
    W, H, _ = canvas_of(doc)
    at, dur = num(a.at, '--at', 0, 1e5), num(a.dur, '--dur', 0.1, 1e5)
    tin, tout = num(a.tin, '--in', 0, 30), num(a.tout, '--out', 0, 30)
    margin = num(a.margin, '--margin', 0, min(W, H) / 2)
    if a.enter == 'none':
        tin = 0
    if a.exit == 'none':
        tout = 0
    if tin + tout > dur + 1e-9:
        raise Bad(f'进场 {secs(tin)} 秒加出场 {secs(tout)} 秒比这一段（{secs(dur)} 秒）还长。缩短 --in、--out，或者加长 --dur。')
    note = ''
    if a.trim:
        rel, path, iw, ih = trimmed(work, rel, path)
        note = f'已把四周的透明边裁掉，另存成 {rel}（原图没动）。'
    else:
        size = image_size(path)
        if not size:
            raise Bad(f'{rel} 读不出大小。')
        iw, ih = size
        if draw.Image is not None:
            with draw.Image.open(path) as im:
                box = im.convert('RGBA').getchannel('A').point(lambda v: 255 if v > 8 else 0).getbbox()
            if box and (box[2] - box[0] < iw * 0.85 or box[3] - box[1] < ih * 0.85):
                note = '图的四周有不少透明的空边，位置会按整张图的框算，人会比想的偏一点；加 --trim 先裁掉空边。'
    k0 = min(W / iw, H / ih)
    height = num(a.height, '--height', 8, 8 * H) if a.height else 0.4 * H
    scale = round(height / (ih * k0), 4)
    if not 0.01 <= scale <= 20:
        raise Bad(f'这个高度要的缩放是 {scale}，超出了 0.01 到 20。换一个 --height。')
    dw, dh = iw * k0 * scale, ih * k0 * scale
    if re.fullmatch(r'-?[\d.]+,-?[\d.]+', a.pos.strip()):
        x, y = [float(v) for v in a.pos.split(',')]
        where = f'位置 x={x:g} y={y:g}'
    elif a.pos in POS:
        hx, hy = POS[a.pos]
        cx = W / 2 if hx == 0 else margin + dw / 2 if hx < 0 else W - margin - dw / 2
        floor = max(margin, H * 0.22) if H >= 1.5 * W else margin   # 竖屏最下面约两成被平台的标题和按钮盖住
        cy = H / 2 if hy == 0 else margin + dh / 2 if hy < 0 else H - floor - dh / 2
        x, y = round((cx - W / 2) / (W / 2), 4), round((H / 2 - cy) / (H / 2), 4)
        where = f'在{a.pos}，离边 {margin:g} 像素'
    else:
        raise Bad(f'--pos 写 右下、左下、右上、左上、居中、下中、上中 之一，或者 x,y（时间线的写法，右、上为正，1 是半个画布）。你写的是 {a.pos!r}。')
    keys, parts = {}, []
    c = '' if a.curve == 'linear' else f',"{a.curve}"'

    def kf(t, v, curve=True):
        return f'[{t:g},{v:g}{c if curve else ""}]'
    on = a.enter != 'none' and tin > 0
    off = a.exit != 'none' and tout > 0
    if on or off:
        pts_o, pts_y, pts_s = [], [], []
        if on:
            if a.enter == 'fade':
                pts_o += [kf(0, 0), kf(tin, 1, False)]
            elif a.enter == 'slide':
                far = round(-1.0 - dh / (H / 2) / 2 - 0.02 if hy_of(a.pos) >= 0 else 1.0 + dh / (H / 2) / 2 + 0.02, 4)
                pts_y += [kf(0, far), kf(tin, y, False)]
            elif a.enter == 'pop':
                pts_s += [kf(0, round(scale * 0.85, 4)), kf(tin, scale, False)]
                pts_o += [kf(0, 0), kf(tin, 1, False)]
        if off:
            t0 = dur - tout
            if a.exit == 'fade':
                if not pts_o:
                    pts_o += [kf(0, 1, False)]
                pts_o += [kf(max(t0, tin if on and pts_o else 0), 1) , kf(dur, 0, False)]
            elif a.exit == 'slide':
                far = round(-1.0 - dh / (H / 2) / 2 - 0.02 if hy_of(a.pos) >= 0 else 1.0 + dh / (H / 2) / 2 + 0.02, 4)
                if not pts_y:
                    pts_y += [kf(0, y, False)]
                pts_y += [kf(max(t0, tin if on and a.enter == 'slide' else 0), y), kf(dur, far, False)]
        for prop, pts in (('opacity', pts_o), ('y', pts_y), ('scale', pts_s)):
            if pts:
                keys[prop] = '[' + ','.join(pts) + ']'
        # 关键帧时间要从小到大；出场开始晚于进场结束才成立，上面 --in/--out 的检查保证了
    keytext = '{' + ','.join(f'"{k}":{v}' for k, v in keys.items()) + '}' if keys else ''
    cmd = (f'cut add {a.episode} {rel} --track {a.track} --at {secs(at)} --dur {secs(dur)} scale={scale:g} x={x:g} y={y:g}'
           + (f" keys='{keytext}'" if keytext else ''))
    ctx['emit']('made', what='叠加图', file=rel)
    lines = [f'{rel}：{iw}×{ih}，叠在 {W}×{H} 的画面上，高约 {height:.0f} 像素（缩放 {scale:g}），{where}。{note}'.rstrip(),
             f'- 先 cut track {a.episode} add video --name 图形 加一条叠在主轨上面的画面轨（已经有就不用加），cut show {a.episode} 看编号，下面 --track 写它：',
             f'  {cmd}',
             f'- 进场{"无" if not on else f"{a.enter} {secs(tin)} 秒"}，出场{"无" if not off else f"{a.exit} {secs(tout)} 秒"}，曲线{a.curve}'
             + ('（缓入缓出，关键帧写法照时间线格式里的缓动一节）' if a.curve == 'in_out' else '')
             + '。图本身是时间线上的图片片段，位置、大小、关键帧在剪辑页里都能改。',
             '- 不要压字幕、片名标注和画面主体；挡住了就换 --pos，或者在那几秒别叠。']
    return '\n'.join(lines), 0


def hy_of(pos):
    return POS.get(pos, (0, 1))[1]
