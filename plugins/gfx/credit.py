"""gfx credit：出处角标。每个电影片段在画面上多久，左下角的「*选自电影《片名》」就标多久。
做成时间线上的文字片段（用 cut subs 放一份 .srt），用户之后在剪辑页里还能改字、位置、大小。"""
import argparse
from pathlib import Path

from . import draw
from .common import Bad, arg_error, OUT, color, load_episode, canvas_of, load_style, out_path, secs
from .place import arg, tl_xy, size_units

USAGE = ('gfx credit 集名 --film 片名[=文件名里的字] [--film …] [--text "*选自电影《{film}》"] [--track 轨] [--size 字号] '
         '[--margin 像素] [--pos 左下|右下|左上|右上] [--color 颜色如ffffff] [--style 样式.json]')
GLUE = 0.0015   # 两段相隔不到这么多秒算接在一起


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(arg_error(message, USAGE))


def parser():
    p = Parser(prog='gfx credit', add_help=False, allow_abbrev=False)
    p.add_argument('episode')
    p.add_argument('--film', action='append', default=[])
    p.add_argument('--text', default='*选自电影《{film}》')
    p.add_argument('--track', default='出处轨编号')
    p.add_argument('--size', default='4.5')
    p.add_argument('--margin', default='40')
    p.add_argument('--pos', default='左下', choices=['左下', '右下', '左上', '右上'])
    p.add_argument('--color', default='')
    p.add_argument('--style', default='')
    return p


def srt_time(t):
    ms = int(round(t * 1000))
    return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'


def spans_for(doc, match, taken):
    """画面轨上素材路径含 match 的片段，在时间线上占的 (开始, 结束)，接上的并成一段。match 为空：所有不在 处理过的素材 下的画面片段。"""
    spans = []
    for t in doc['tracks']:
        if t.get('kind') != 'video' or t.get('hidden'):
            continue
        for c in t.get('clips') or []:
            m = str(c.get('media') or '')
            if not m or c.get('hidden') or c.get('solid'):
                continue
            if match:
                if match not in m:
                    continue
            elif m.startswith(OUT + '/') or c['id'] in taken:
                continue
            spans.append((float(c['start']), float(c['start']) + float(c['duration']), c['id']))
    spans.sort()
    merged = []
    for s, e, cid in spans:
        if merged and s <= merged[-1][1] + GLUE:
            merged[-1][1] = max(merged[-1][1], e)
            merged[-1][2].append(cid)
        else:
            merged.append([s, e, [cid]])
    return merged


def label_width(work, style, text, px):
    """这行字在预览里大约多宽（像素）：有 Pillow 就量，没有就按全角字估。"""
    if draw.Image is not None:
        try:
            return draw.font(work, style, px).getlength(text)
        except Bad:
            pass
    return sum(px if ord(ch) > 0x2e80 else px * 0.55 for ch in text)


def run(args, ctx):
    a = parser().parse_args(args)
    if not a.film:
        raise Bad('要写片名：--film 示例电影（整集的画面片段都标这一部），或 --film 片名=文件名里的字（几部片就写几次）。')
    work = ctx['work']
    name, doc = load_episode(work, a.episode)
    W, H, _ = canvas_of(doc)
    style, style_note = load_style(work, a.style)
    try:
        size = float(a.size)
        margin = float(a.margin)
    except ValueError:
        raise Bad('--size 写字号（剪映的数，4.5 左右），--margin 写离边多少像素。')
    if not (0 <= margin <= 2000):   # nan、inf、负数照样出 x=nan 的图
        raise Bad('--margin 写离边多少像素，0 到 2000 之间的数。')
    if not 1 <= size <= 30:
        raise Bad('--size 在 1 到 30 之间。')
    col = color(a.color, '--color') if a.color else style['text']
    px = size * 7.5 * min(W, H) / 1080
    films = []
    for item in a.film:
        film, _, match = item.partition('=')
        film = film.strip()
        if not film:
            raise Bad(f'--film {item!r} 没写片名。')
        films.append((film, match.strip()))
    if sum(1 for _, m in films if not m) > 1:
        raise Bad('只有一部片可以不写「=文件名里的字」（它标其余所有画面片段）；几部片都要写 片名=文件名里的字。')
    taken, jobs = {}, []
    for film, match in sorted(films, key=lambda f: not f[1]):
        spans = spans_for(doc, match, taken)
        for _, _, ids in spans:
            for cid in ids:
                if cid in taken:
                    raise Bad(f'片段 {cid} 同时匹配《{taken[cid]}》和《{film}》。请把 --film 的关键词写得更具体。')
                taken[cid] = film
        if not spans:
            where = f'素材路径里带「{match}」的' if match else '不在 时间线/处理过的素材/ 下面的'
            raise Bad(f'{name} 的画面轨上没有{where}片段，没有可标的。cut show {name} 看素材路径，--film 的文件名里的字照它写。')
        jobs.append((film, match, spans))
    lines = [f'{name} 的出处角标（{style_note}），每部片一份字幕文件、一条 cut subs 命令：']
    first = True
    for film, match, spans in jobs:
        text = a.text.replace('{film}', film)
        w = label_width(work, style, text, px)
        top = a.pos.endswith('上')
        cx = margin + w / 2 + px * 0.25 if '左' in a.pos else W - margin - w / 2 - px * 0.25
        cy = margin + px * 0.7 if top else H - margin - px * 0.7
        x, y = tl_xy(cx, cy, W, H)
        srt = ''.join(f'{n}\n{srt_time(s)} --> {srt_time(e)}\n{text}\n\n' for n, (s, e, _) in enumerate(spans, 1))
        rel, path = out_path(work, f'出处_{film[:16]}', '.srt')
        path.write_bytes(srt.encode('utf-8'))
        ctx['emit']('made', what='出处角标', file=rel)
        total = sum(e - s for s, e, _ in spans)
        lines.append(f'- 《{film}》：{len(spans)} 段，共 {secs(total)} 秒，字幕文件 {rel}。')
        if first:
            lines.append(f'  先 cut track {a.episode} add text --name 出处（轨名里不要带「字幕」两个字，带了导出会当成字幕另写进 .srt 字幕文件），用 cut show {a.episode} 看它的编号，下面 --track 写它：')
            first = False
        lines.append(f'  cut subs {a.episode} {rel} --track {a.track} align=left size={size:g} x={x} y={y} color={col} '
                     f'stroke_color={style["stroke"]} stroke_width=0.15 shadow=0.6 --why {arg("出处角标")}')
    lines += ['- 放好以后每段字都是时间线上的文字片段，剪辑页里能改字、位置、大小；字的位置按预览里默认字体量出来的宽度放在角落，换了字体要看一眼。',
              f'- 这些时间是照现在的时间线算的：之后剪开、挪动、增删了电影片段，要先把出处轨上的字全删掉（cut rm），再重新敲一遍 gfx credit。',
              '- 同一部片相接的几个片段并成了一条字，不会在剪开处闪一下。']
    return '\n'.join(lines), 0
