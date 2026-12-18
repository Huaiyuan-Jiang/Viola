"""gfx chapters：章节进度条。整片底部（或顶部）一条，各章按时长比例分段，走到哪一章亮到哪一章。
每一章做一张透明 PNG（画布大小，只画那一条），回给 AI 每章一条 cut add，每张图放在那一章的时间段里。"""
import argparse
import json
import math
import re

from . import draw
from .common import Bad, arg_error, canvas_of, color, load_episode, load_style, out_path, secs
from .place import arg

LONGEST = 1e6   # 秒：章节时间、全片长度都不会超过它

USAGE = ('gfx chapters 集名 --chapters "开场@0,第一章@60,…" [--data 章节.json] [--total 秒] [--pos bottom|top] [--height 像素] '
         '[--names on|off] [--margin 像素] [--style 样式.json]')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(arg_error(message, USAGE))


def parser():
    p = Parser(prog='gfx chapters', add_help=False, allow_abbrev=False)
    p.add_argument('episode')
    p.add_argument('--chapters', default='')
    p.add_argument('--data', default='')
    p.add_argument('--total', default='')
    p.add_argument('--pos', default='', choices=['', 'bottom', 'top'])
    p.add_argument('--height', default='')
    p.add_argument('--names', default='off', choices=['on', 'off'])
    p.add_argument('--margin', default='')
    p.add_argument('--style', default='')
    return p


def parse_chapters(a, work):
    rows = []
    if a.data:
        from .common import inside
        rel, path = inside(work, a.data, what='章节文件')
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, RecursionError):   # 几千层套着的 JSON
            raise Bad(f'{rel} 不是能读的 JSON。写成 [{{"name": "开场", "start": 0}}, …]。')
        if not isinstance(data, list):
            raise Bad(f'{rel} 要是一个列表：[{{"name": "开场", "start": 0}}, …]。')
        for n, row in enumerate(data, 1):
            if not isinstance(row, dict) or not isinstance(row.get('start'), (int, float)) or isinstance(row.get('start'), bool) or not str(row.get('name', '')).strip():
                raise Bad(f'{rel} 第 {n} 项要有 name（章名）和 start（从第几秒开始，数）。')
            rows.append((str(row['name']).strip(), float(row['start'])))
    if a.chapters:
        for n, item in enumerate(re.split(r'[,，]\s*(?=[^,，]*@)', a.chapters), 1):
            name, sep, at = item.rpartition('@')
            if not sep or not name.strip():
                raise Bad(f'--chapters 第 {n} 项写成 章名@开始的秒数，你写的是 {item!r}。')
            try:
                rows.append((name.strip(), float(at)))
            except ValueError:
                raise Bad(f'--chapters 第 {n} 项的开始时间要是数（秒），你写的是 {item!r}。')
    if not rows:
        raise Bad('要写章节：--chapters "开场@0,第二章@60" 或 --data 章节.json。')
    bad = [n for n, t in rows if not (math.isfinite(t) and abs(t) <= LONGEST)]
    if bad:
        raise Bad(f'章节 {"、".join(bad[:5])} 的开始时间要是正常的秒数（不能是 nan、inf 或特别大的数）。')
    return rows


def run(args, ctx):
    a = parser().parse_args(args)
    work = ctx['work']
    name, doc = load_episode(work, a.episode)
    W, H, _ = canvas_of(doc)
    rows = parse_chapters(a, work)
    if any(rows[i][1] >= rows[i + 1][1] for i in range(len(rows) - 1)):
        raise Bad('章节的开始时间要一章比一章晚（不能相同或倒着）：' + '、'.join(f'{n}@{secs(t)}' for n, t in rows))
    if rows[0][1] < 0:
        raise Bad('第一章的开始时间不能是负数。')
    ends = [c['start'] + c['duration'] for t in doc['tracks'] for c in t.get('clips') or []]
    try:
        total = float(a.total) if a.total else (max(ends) if ends else 0)
    except ValueError:
        raise Bad('--total 写全片多少秒。')
    if not (math.isfinite(total) and total <= LONGEST):
        raise Bad(f'--total 写全片多少秒（不能是 nan、inf 或特别大的数），你写的是 {str(a.total)[:20]}。')
    if total <= 0:
        raise Bad(f'{name} 里还没有片段，读不出全片多长。用 --total 写全片多少秒。')
    if rows[-1][1] >= total:
        raise Bad(f'最后一章 {rows[-1][0]} 从 {secs(rows[-1][1])} 秒开始，不早于全片结尾 {secs(total)} 秒。检查章节时间或 --total。')
    draw.need()
    style, style_note = load_style(work, a.style)
    u = H / 1080 * style['scale']
    try:
        bar = float(a.height) if a.height else 8 * u
        tall = H >= 1.5 * W   # 竖屏底边被平台的标题和按钮盖住，没写位置时条放在上面、标题下方
        if not a.pos:
            a.pos = 'top' if tall else 'bottom'
        margin = float(a.margin) if a.margin else (round(H * 0.14) if tall and a.pos == 'top' else 0)
    except ValueError:
        raise Bad('--height、--margin 写像素数。')
    if not 1 <= bar <= H / 4:
        raise Bad('--height 在 1 到画面高度的四分之一之间。')
    if not 0 <= margin <= H / 2 - bar:   # nan 在这里也不过
        raise Bad(f'--margin 写离画面边多少像素，0 到 {H / 2 - bar:.0f} 之间，你写的是 {str(a.margin)[:20]}。')
    spans = [(rows[i][0], rows[i][1], rows[i + 1][1] if i + 1 < len(rows) else total) for i in range(len(rows))]
    covers = rows[0][1]   # 第一章之前的那一段没有章：条是空的，不放图
    span_all = total - covers
    gap = 4 * u
    y0 = margin if a.pos == 'top' else H - margin - bar
    f = draw.font(work, style, 26 * u)
    files, lines = [], []
    for k, (cname, s, e) in enumerate(spans):
        layer = draw.canvas(W, H)
        x = 0.0
        for j, (_, s2, e2) in enumerate(spans):
            w = (e2 - s2) / span_all * W
            x0, x1 = x + (gap / 2 if j else 0), x + w - (gap / 2 if j < len(spans) - 1 else 0)
            if j < k:
                draw.rounded(layer, x0, y0, x1, y0 + bar, bar / 2, style['muted'], 0.9)
            elif j == k:
                draw.rounded(layer, x0, y0, x1, y0 + bar, bar / 2, style['accent'], 1.0)
            else:
                draw.rounded(layer, x0, y0, x1, y0 + bar, bar / 2, style['panel'], 0.7)
            x += w
        if a.names == 'on':
            t = draw.text_layer(f, cname, style['text'], stroke=2, stroke_fill=style['stroke'])
            ty = y0 - t.height - 8 * u if a.pos == 'bottom' else y0 + bar + 8 * u
            xs = sum((e2 - s2) / span_all * W for _, s2, e2 in spans[:k])
            draw.put(layer, t, min(max(8 * u, xs + 6 * u), W - t.width - 8 * u), ty)
        rel, path = out_path(work, f'章节条_{k + 1}_{cname[:10]}', '.png')
        draw.save_png(layer, path)
        files.append(rel)
        lines.append(f'  cut add {a.episode} {rel} --track 那条轨 --at {secs(s)} --dur {secs(e - s)}')
    for rel in files:   # 每一章的条都记进 图形来源.jsonl，不只第一张
        ctx['emit']('made', what='章节进度条', file=rel)
    head = [f'做好了章节进度条：{len(files)} 张透明 PNG（{W}×{H}，只画贴{"底" if a.pos == "bottom" else "顶"}边的一条，高 {bar:g} 像素），每张对应一章，当前章亮（{style["accent"]}），走过的章变浅，没走到的暗。{style_note}。',
            f'- 全片按 {secs(total)} 秒算，章：' + '；'.join(f'{n}（{secs(s)}–{secs(e)} 秒）' for n, s, e in spans) + '。',
            f'- 放进时间线：先 cut track {a.episode} add video --name 章节条 加一条放在最上面的画面轨，cut show {a.episode} 看编号，下面 --track 写它，然后一章一条：']
    tail = ['- 图是做好的，剪辑页里改不了章名和长短；改了章节时间、剪长了或剪短了全片以后，先把这条轨上的片段删掉（cut rm），改参数重跑再放。',
            '- 条在字幕下面还是上面看画面：字幕默认在画面下方，条贴着底边，字幕框底离画面底要留出这条的高度；挡到了字幕就加大 --margin。']
    return '\n'.join(head + lines + tail), 0
