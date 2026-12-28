"""captions srt、captions bilingual：整段字幕做成透明字幕片（等于烧录用的那一层），样式从样式文件来。
双语字幕：两份对齐的字幕上下两行，各有各的样式；同时出一份合并的 srt。"""
from pathlib import Path

from . import clip, parse, render
from .common import Bad, quoted, MAX_SECONDS, out_path, parse_time, place_cmd, band_y, readable, secs
from .tone import Sampler

USAGE_SRT = ('captions srt 字幕.srt [--chars 每行字数] [--words 逐词时间.tsv] [--from 秒] [--to 秒] [--preset 名] [--style 样式.json] [--name 名] [--format mov|png] '
             '[--ep 集名] [--size 宽x高] [--fps 帧率] [--at 时间线上的秒] [--track 轨] [--tone light|dark | --tone-from 底下的视频 [--tone-offset 秒]]')
USAGE_BI = ('captions bilingual 上面那行.srt 下面那行.srt [--from 秒] [--to 秒] [--preset 名] [--style 样式.json] [--name 名] [--format mov|png] '
            '[--ep 集名] [--size 宽x高] [--fps 帧率] [--at 时间线上的秒] [--track 轨] [--tone light|dark | --tone-from 底下的视频 [--tone-offset 秒]]')
PNG_MAX = 150


def parser(usage, two):
    p = clip.Parser(usage)
    p.add_argument('top')
    if two:
        p.add_argument('bottom')
    else:
        p.add_argument('--words')
        p.add_argument('--chars')
    p.add_argument('--from', dest='t0', default='')
    p.add_argument('--to', dest='t1', default='')
    p.add_argument('--format', default='mov', choices=['mov', 'png'])
    clip.common_args(p)
    return p


def window(cues, t0, t1):
    """和 [t0, t1] 有交集的字幕，时间改成从 t0 起算并裁在窗口里。"""
    hi = t1 if t1 is not None else 1e12
    out = []
    for s, e, text in cues:
        if e > t0 and s < hi:
            out.append((max(s, t0) - t0, min(e, hi) - t0, text))
    return out


def units_of(text):
    """srt 里一段字（可以有几行）→ 换行用的小块；原来的换行当强制换行。"""
    out = []
    for n, line in enumerate(text.split('\n')):
        if n:
            out.append(('\n', False))
        out += parse.pieces(line)
    return out


def pair_up(top, bottom):
    """上下两份字幕配对：条数一样就按序号配；不一样按时间重叠配。回 ([(上, 下)], [没配上的说明])。"""
    warns = []
    if len(top) == len(bottom):
        pairs = list(zip(top, bottom))
        far = [i + 1 for i, (a, b) in enumerate(pairs) if abs(a[0] - b[0]) > 0.6]
        if far:
            warns.append(f'条数一样，按序号配的；但第 {"、".join(map(str, far[:8]))} 条上下两份开始的时间差了 0.6 秒以上，核对一下是不是对齐的')
        return pairs, warns
    pairs, used = [], set()
    for a in top:
        best, best_ov = None, 0.0
        for j, b in enumerate(bottom):
            ov = min(a[1], b[1]) - max(a[0], b[0])
            if ov > best_ov and j not in used:
                best, best_ov = j, ov
        if best is not None and best_ov >= 0.3 * min(a[1] - a[0], bottom[best][1] - bottom[best][0]):
            used.add(best)
            pairs.append((a, bottom[best]))
        else:
            pairs.append((a, None))
            warns.append(f'上面那份「{a[2][:16]}」（{secs(a[0])} 秒）没有对得上的下一行，只出了上面一行')
    for j, b in enumerate(bottom):
        if j not in used:
            warns.append(f'下面那份「{b[2][:16]}」（{secs(b[0])} 秒）没有对得上的上一行，没有用')
    return pairs, warns


def srt_time(t):
    ms = int(round(t * 1000))
    return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'


def merged_srt(pairs):
    out = []
    for n, (a, b) in enumerate(pairs, 1):
        out.append(f'{n}\n{srt_time(a[0])} --> {srt_time(a[1])}\n{a[2]}' + (f'\n{b[2]}' if b else '') + '\n')
    return '\n'.join(out)


def run_srt(args, ctx):
    return run(args, ctx, False)


def run_bilingual(args, ctx):
    return run(args, ctx, True)


def run(args, ctx, two):
    a = parser(USAGE_BI if two else USAGE_SRT, two).parse_args(args)
    work = ctx['work']
    t0 = parse_time(a.t0, '--from') if a.t0 else 0.0
    t1 = parse_time(a.t1, '--to') if a.t1 else None
    if t1 is not None and t1 <= t0:
        raise Bad('--to 要比 --from 晚。')
    top = parse.read_cues(readable(work, a.top, what='字幕'), '字幕')
    warns, pairs = [], None
    if not two and (a.words or a.chars is not None):
        from . import word_wrap
        limit = a.chars if a.chars is not None else '16'
        if not limit.isascii() or not limit.isdigit() or len(limit)>2 or not 1 <= int(limit) <= 60:
            raise Bad('每行最多 1 到 60 字，例如 captions srt 字幕.srt --chars 12。')
        words = parse.read_words(readable(work, a.words, what='逐词时间表')) if a.words else []
        top, warns = word_wrap.wrap(top, words, int(limit))
    top = window(top, t0, t1)
    if two:
        bottom = window(parse.read_cues(readable(work, a.bottom, what='下面那行的字幕'), '字幕'), t0, t1)
        pairs, warns = pair_up(top, bottom)
        cues = [(p[0][0], p[0][1], p[0][2], p[1][2] if p[1] else '') for p in pairs]
    else:
        cues = [(s, e, t, '') for s, e, t in top]
    if not cues:
        raise Bad(f'{secs(t0)} 到 {secs(t1) if t1 is not None else "结尾"} 秒之间没有字幕。看一眼字幕的时间范围。')
    if a.format == 'png' and len(cues) > PNG_MAX:
        raise Bad(f'这段有 {len(cues)} 条字幕，一条一张图放太多了（最多 {PNG_MAX} 条）。用 --from、--to 分段，或者去掉 --format png 出透明短片。')
    W, H, fps, why, ep, style, note, painter = clip.setup(a, ctx)
    from .style import variant
    styles = [style, variant(style, 'second')] if two else [style]
    blocks = []
    for s, e, t1_, t2 in cues:
        if not two and (a.words or a.chars):
            units = [[(part,False) for line in t1_.splitlines() for part in (line,'\n')][:-1]]
        else:
            units = [units_of(t1_)] + ([units_of(t2)] if t2 else [])
        blocks.append(render.build(painter, units, styles[:len(units)], H))
    total = (t1 - t0) if t1 is not None else max(c[1] for c in cues)
    if total > MAX_SECONDS:
        raise Bad(f'这段有 {secs(total)} 秒，一次最多做 {MAX_SECONDS} 秒。用 --from、--to 分几段做。')
    top_y, bh = clip.band_of([b.extent() for b in blocks], W, H)
    tones, tone_note = pick_tones(a, work, W, H, blocks, cues, style, t0)
    at = parse_time(a.at, '--at') if a.at else t0
    name = a.name or ('双语' if two else '字幕') + '_' + Path(a.top).stem
    extra = [f'- {note}；{tone_note}。']
    if not two:
        extra.extend(warns)
    if two:
        merged_rel, merged_abs = out_path(work, name, '.srt')
        with merged_abs.open('xb') as sink:
            sink.write(merged_srt(pairs).encode('utf-8'))
        extra.append(f'- 合并好的双语 srt：{merged_rel}（上面一行、下面一行，时间用上面那份的；要用时间线自带的文字轨就 cut subs {quoted(ep)} {quoted(merged_rel)} --offset {secs(at)}）。')
        extra += [f'- 注意：{w}。' for w in warns[:10]]
    if a.format == 'png':
        return png_out(ctx, a, ep, name, at, cues, blocks, tones, W, H, top_y, bh, why, extra, painter)
    cache = {}
    blank = clip.blank_frame(W, bh)
    # 字幕按开始时间排列。后一句先结束时，仍要能回到被它盖住的长句。
    active = []
    cursor, last = 0, -1

    def frame_at(f):
        nonlocal cursor, last
        if f < last:
            active.clear()
            cursor = 0
        last = f
        t = (f + 0.5) / float(fps)
        while active and cues[active[-1]][1] <= t:
            active.pop()
        while cursor < len(cues) and cues[cursor][0] <= t:
            if t < cues[cursor][1]:
                active.append(cursor)
            cursor += 1
        if not active:
            return blank
        k = active[-1]
        key = (k, tones[k])
        if key not in cache:
            cache.clear()   # 状态按时间往前走，不会回头：只留最近一个，长片不占内存
            cache[key] = clip.render_frame(W, bh, lambda img: blocks[k].draw(img, top_y, None, tones[k] == 'dark'))
        return cache[key]

    rel, n = clip.write_mov(work, name, W, bh, fps, total, frame_at)
    lines = clip.advice(a, ep, rel, at, n / float(fps), W, H, top_y, bh, fps, n, why, extra=extra)
    lines.append(f'- 一共 {len(cues)} 条字幕{"（每条上下两行）" if two else ""}；字幕的时间从字幕文件的第 {secs(t0)} 秒起算。前几条：')
    for k, c in enumerate(cues[:6]):
        lines.append(f'  {secs(c[0])}–{secs(c[1])} 秒：{c[2][:30].replace(chr(10), " ")}' + (f' / {c[3][:30]}' if c[3] else ''))
    ctx['emit']('made', what='字幕片', file=rel)
    return '\n'.join(lines), 0


def pick_tones(a, work, W, H, blocks, cues, style, t0):
    if a.tone:
        return [a.tone] * len(blocks), f'字用{"浅" if a.tone == "light" else "深"}色（--tone 指定）'
    if not a.tone_from:
        return ['light'] * len(blocks), '字用默认的浅色字加粗黑描边（不看底下的画面）'
    off = parse_time(a.tone_offset, '--tone-offset')
    s = Sampler(work, a.tone_from, W, H)
    out = []
    try:
        for b, c in zip(blocks, cues):
            out.append('dark' if s.luma(c[0] + t0 + off, c[1] + t0 + off, b.text_rect()) >= style['tone_threshold'] else 'light')
    finally:
        s.close()
    dark = out.count('dark')
    return out, f'按 {s.path.name} 底下的画面每条各量一次亮度：{dark} 条偏亮用了深色字加白描边，{len(out) - dark} 条用浅色字'


def png_out(ctx, a, ep, name, at, cues, blocks, tones, W, H, top, bh, why, extra, painter):
    """一条字幕一张透明图（宽度和画布一样，只裁了上下）；每条一行 cut 命令写进一个文本文件。"""
    work = ctx['work']
    y = band_y(top, bh, H)
    cmds, first = [], None
    for k, (c, b) in enumerate(zip(cues, blocks), 1):
        img = render.Image.new('RGBA', (W, bh), (0, 0, 0, 0))
        b.draw(img, top, None, tones[k - 1] == 'dark')
        rel, path = out_path(work, f'{name}_{k:03d}', '.png')
        with path.open('xb') as sink:
            img.save(sink, 'PNG')
        first = first or rel
        cmds.append(place_cmd(ep, rel, at + c[0], c[1] - c[0], y, a.track))
    list_rel, list_abs = out_path(work, f'{name}_放置命令', '.txt', ctx.get('scratch', '.creator/scratch'))   # 给成员照抄的，不放在用户看得到的素材里
    copyable = ctx.get('copyable', lambda text, *argv: text)   # 写进文件的命令不经过软件回话那一处，用软件给的这个换好，名字里带什么符号都能照抄
    with list_abs.open('xb') as sink:
        sink.write((copyable('\n'.join(cmds), ep) + '\n').encode('utf-8'))
    lines = [f'{len(cues)} 张透明字幕图（PNG，带透明底）：{first} 起，每张 {W}×{bh}，是 {W}×{H} 画布里从第 {top} 行起的一条（只裁了上下）。{why}。',
             f'- 先 cut track {quoted(ep)} add video --name 字幕 加一条叠在最上面的画面轨（已经有就不用加），cut show {quoted(ep)} 看编号，--track 写它。',
             f'- 每条字幕一行 cut 命令，都写在 {list_rel}，一行一条照着敲（前面加 python {{kit}}/tool.py）。第一条：',
             f'  {cmds[0]}',
             '- y 把图放回它在画面上的原位，不要改；--at 是这条字幕在时间线上开始的秒。']
    lines += extra
    ctx['emit']('made', what='字幕图', file=first)
    return '\n'.join(lines), 0
