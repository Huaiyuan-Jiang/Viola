"""各条命令共用的：参数解析的共同部分、算「带子」（只出有字的那几行，宽度和画布一样）、一帧帧写成透明短片、回话。"""
import argparse
import math
import re

from . import render
from .common import Bad, quoted, Mov, band_y, canvas_from, frame_count, out_path, place_cmd, secs, show_rate
from .style import load_style

TONES = ('auto', 'light', 'dark')


class Parser(argparse.ArgumentParser):
    def __init__(self, usage, **kw):
        super().__init__(add_help=False, allow_abbrev=False, **kw)
        self.usage = usage

    def error(self, message):
        m = re.search(r'unrecognized arguments: (.*)', message)
        raise Bad((f'不认识 {m[1]}。' if m else '参数写法不对。') + '写法：' + self.usage)


def common_args(p, tone=True):
    p.add_argument('--preset', default='')
    p.add_argument('--style', default='')
    p.add_argument('--name', default='')
    p.add_argument('--ep', default='')
    p.add_argument('--size', default='')
    p.add_argument('--fps', default='')
    p.add_argument('--track', default='字幕轨编号')
    p.add_argument('--at', default='')
    if tone:
        p.add_argument('--tone-from', dest='tone_from', default='')
        p.add_argument('--tone-offset', dest='tone_offset', default='0')
        p.add_argument('--tone', default='', choices=['', 'light', 'dark'])


def setup(a, ctx):
    """(画布宽, 高, 帧率, 画布说明, 集名, 样式, 样式说明, 画字的)。"""
    work = ctx['work']
    W, H, fps, why, ep = canvas_from(work, a.ep, a.size, a.fps)
    style, note = load_style(work, a.preset, a.style)
    return W, H, fps, why, ep, style, note, render.Painter(work, W, H)


def band_of(extents, W, H):
    """把所有要画的范围合成一条和画布一样宽的带子：(顶, 高)。高取偶数，上下各多留一点，不出画布。"""
    top = max(0, int(math.floor(min(e[1] for e in extents))) - 2)
    bottom = min(H, int(math.ceil(max(e[3] for e in extents))) + 2)
    height = bottom - top
    if height % 2:
        if bottom < H:
            bottom += 1
        else:
            top -= 1
        height += 1
    return top, max(2, height)


def blank_frame(W, bh):
    return bytes(W * bh * 4)


def render_frame(W, bh, draw):
    img = render.Image.new('RGBA', (W, bh), (0, 0, 0, 0))
    draw(img)
    return img.tobytes()


def write_mov(work, stem, W, bh, fps, seconds, frame_at):
    """frame_at(第几帧) 回这一帧的 RGBA 字节（相同的内容请回同一个对象或同样的字节，这里会省着写）。回 (相对路径, 帧数)。"""
    rel, path = out_path(work, stem, '.mov')
    n = frame_count(seconds, fps)
    mov = Mov(path, W, bh, fps)
    try:
        for f in range(n):
            mov.put(frame_at(f))
        mov.close()
    except BaseException:
        mov.abort()
        raise
    return rel.rsplit('/', 1)[0] + '/' + mov.path.name, n


def advice(a, ep, rel, at, dur, W, H, top, bh, fps, n, why, extra=()):
    y = band_y(top, bh, H)
    cmd = place_cmd(ep, rel, at, dur, y, a.track)
    lines = [f'{rel}：透明字幕片（ProRes 4444，带透明底），{W}×{bh}，{secs(dur)} 秒，{n} 帧，{show_rate(fps)} 帧/秒；'
             f'它是整个 {W}×{H} 画布里从第 {top} 行起的一条（只裁了上下，宽度和画布一样），{why}。',
             f'- 先 cut track {quoted(ep)} add video --name 字幕 加一条叠在最上面的画面轨（已经有就不用加），cut show {quoted(ep)} 看编号，下面 --track 写它：',
             f'  {cmd}',
             '- y 把这一条放回它在画面上的原位，不要改；--at 是这段字幕在时间线上开始的秒（照录音原样放在时间线上才对得上；口播剪过的，把时间表里的秒数先换成时间线上的秒数）。',
             '- 剪辑页的播放窗口认不认 ProRes 看那台电脑的浏览器，不认就先别急：以 cut export 导出的片子为准，导出器能正确叠加这种透明片。']
    lines += list(extra)
    return lines
