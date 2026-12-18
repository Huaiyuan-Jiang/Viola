"""captions words：逐字字幕。给逐词时间表，出整段的透明字幕片：说到哪个词，哪个词亮起来或者弹一下。
一行放不下自动分行，一段（页）放不下就翻到下一段；整段字的位置在这一页里不动，只有当前词的颜色或大小在变。"""
import math

from . import clip, parse, render
from .common import Bad, frame_count, parse_time, secs, MAX_SECONDS
from .tone import Sampler

USAGE = ('captions words 逐词时间.tsv [--from 秒] [--to 秒] [--look highlight|fill|pop] [--preset 名] [--style 样式.json] [--name 名] '
         '[--ep 集名] [--size 宽x高] [--fps 帧率] [--at 时间线上的秒] [--track 轨] [--tone light|dark | --tone-from 底下的视频 [--tone-offset 秒]]')
LOOKS = {'highlight': '说到哪个词，哪个词变成高亮色', 'fill': '像卡拉 OK，说过的词都染成高亮色', 'pop': '说到哪个词，哪个词变高亮色并弹一下（放大再回来）'}
LEAD, HOLD, JOIN = 0.04, 0.35, 0.5   # 页比第一个词早出现多少秒、最后一个词后多留多少秒、两页相隔不到多少秒就接着不断
PAUSE = 0.7                          # 两个词隔了这么久就另起一页
STOP = '.!?。！？…'
SOFT = ',，、;；:：'
STEPS = 8                            # 弹一下分 8 个档，同一档的帧只画一次


def parser():
    p = clip.Parser(USAGE)
    p.add_argument('table')
    p.add_argument('--from', dest='t0', default='')
    p.add_argument('--to', dest='t1', default='')
    p.add_argument('--look', default='highlight', choices=list(LOOKS))
    clip.common_args(p)
    return p


def window(words, t0, t1):
    """落在 [t0, t1] 里的词（词的中点在里面算），时间改成从 t0 起算。"""
    kept = [w for w in words if t0 <= (w['s'] + w['e']) / 2 <= (t1 if t1 is not None else 1e12)]
    return [dict(w, s=w['s'] - t0, e=w['e'] - t0) for w in kept], len(words) - len(kept)


def paginate(painter, words, units, st, max_lines):
    """词分成一页一页：句子换了、停顿长了、一句说完了就另起一页；放不下 max_lines 行也另起一页；逗号处如果这一页已经过半宽就顺势换页。"""
    def lines_of(idxs):
        seg = render.Seg([(units[i]['text'], units[i]['space'] and n > 0) for n, i in enumerate(idxs)], st)
        return wrap_count(painter, seg, st['size'])

    pages, cur = [], []
    for i, w in enumerate(words):
        if cur:
            prev = words[cur[-1]]
            brk = (w['sent'] and prev['sent'] and w['sent'] != prev['sent']) or w['s'] - prev['e'] > PAUSE or prev['w'][-1] in STOP
            if not brk and prev['w'][-1] in SOFT and lines_of(cur)[1] > 0.55:
                brk = True
            if not brk and lines_of(cur + [i])[0] > max_lines:
                brk = True
            if brk:
                pages.append(cur)
                cur = []
        cur.append(i)
    if cur:
        pages.append(cur)
    return pages


def wrap_count(painter, seg, px):
    """(行数, 最长一行占可用宽度的几成)。"""
    lines, font, maxw = render.wrap_lines(painter, seg, px)
    widest = 0.0
    for line in lines:
        text = ''
        for i in line:
            text += (' ' if seg.units[i][1] and text else '') + seg.units[i][0]
        widest = max(widest, font.getlength(text))
    return len(lines), widest / maxw


def spans(pages, words):
    """每页露出的起止秒：比第一个词早一点出现，最后一个词后多留一会儿；和下一页挨得近就接着不断。"""
    out = []
    for k, idxs in enumerate(pages):
        start = max(0.0, words[idxs[0]]['s'] - LEAD)
        end = words[idxs[-1]]['e'] + HOLD
        if k + 1 < len(pages):
            nxt = max(0.0, words[pages[k + 1][0]]['s'] - LEAD)
            end = nxt if nxt - words[idxs[-1]]['e'] < JOIN else min(end, nxt)
        out.append((start, end))
    return out


def current(ws, t):
    """这一刻说到本页第几个词（还没开始说回 -1）：词说完以后，要是下一个词马上就来，就一直亮到下一个词开始；隔得远，说完就灭。"""
    cur = -1
    for j, w in enumerate(ws):
        if w['s'] > t:
            break
        nxt = ws[j + 1]['s'] if j + 1 < len(ws) else None
        end = nxt if nxt is not None and nxt - w['e'] < 0.3 else w['e']
        if t < end:
            cur = j
    return cur


def run(args, ctx):
    a = parser().parse_args(args)
    work = ctx['work']
    from .common import readable
    path = readable(work, a.table, what='逐词时间表')
    words = parse.read_words(path)
    t0 = parse_time(a.t0, '--from') if a.t0 else 0.0
    t1 = parse_time(a.t1, '--to') if a.t1 else None
    if t1 is not None and t1 <= t0:
        raise Bad('--to 要比 --from 晚。')
    words, dropped = window(words, t0, t1)
    if not words:
        raise Bad(f'{path.name} 里 {secs(t0)} 到 {secs(t1) if t1 is not None else "结尾"} 秒之间没有词。看一眼表里的时间范围。')
    W, H, fps, why, ep, style, note, painter = clip.setup(a, ctx)
    from .style import scaled
    st = scaled(style, H, W)
    units = parse.word_units(words)
    pages = paginate(painter, words, units, st, style['max_lines'])
    shown = spans(pages, words)
    total = (t1 - t0) if t1 is not None else shown[-1][1]
    if total > MAX_SECONDS:
        raise Bad(f'这段有 {secs(total)} 秒，一次最多做 {MAX_SECONDS} 秒。用 --from、--to 分几段做。')
    blocks = []
    for idxs in pages:
        seg_units = [(units[i]['text'], units[i]['space'] and n > 0) for n, i in enumerate(idxs)]
        blocks.append(render.Block(painter, [render.Seg(seg_units, st)]))
    grow = style['pop_amp'] if a.look == 'pop' else 0.0
    top, bh = clip.band_of([b.extent(grow) for b in blocks], W, H)
    tones, tone_note = pick_tones(a, ctx, work, W, H, blocks, shown, style, t0)
    blank = clip.blank_frame(W, bh)
    cache = {}
    amp, pdur = style['pop_amp'], style['pop_dur']

    def frame_at(f):
        t = (f + 0.5) / float(fps)
        page = next((k for k, (s, e) in enumerate(shown) if s <= t < e), -1)
        if page < 0:
            return blank
        ws = [words[i] for i in pages[page]]
        inv = tones[page] == 'dark'
        hi = (blocks[page].segs[0].st_light if inv else blocks[page].segs[0].st)['hi_color']
        cur = current(ws, t)
        if a.look == 'fill':
            marks = {j: (hi, 1.0) for j, w in enumerate(ws) if w['s'] <= t}
            key = (page, tuple(sorted(marks)), inv)
        elif a.look == 'pop' and cur >= 0:
            u = (t - ws[cur]['s']) / pdur
            q = min(STEPS, max(0, int(u * STEPS))) if u < 1 else STEPS
            marks = {cur: (hi, 1 + amp * math.sin(math.pi * q / STEPS))}
            key = (page, cur, q, inv)
        else:
            marks = {cur: (hi, 1.0)} if cur >= 0 else {}
            key = (page, cur, inv)
        if key not in cache:
            cache.clear()   # 状态按时间往前走，不会回头：只留最近一个，长片不占内存
            cache[key] = clip.render_frame(W, bh, lambda img: blocks[page].draw(img, top, marks, inv))
        return cache[key]

    name = a.name or f'逐字_{path.stem}'
    rel, n = clip.write_mov(work, name, W, bh, fps, total, frame_at)
    at = parse_time(a.at, '--at') if a.at else t0
    lines = clip.advice(a, ep, rel, at, n / float(fps), W, H, top, bh, fps, n, why,
                        extra=[f'- 做法：{a.look}（{LOOKS[a.look]}）；{note}；{tone_note}。'
                               + (f'逐词表里 {secs(t0)} 到 {secs(t1) if t1 is not None else "结尾"} 秒以外的 {dropped} 个词没用。' if dropped else '')])
    lines.append(f'- 一共 {len(words)} 个词，分成 {len(pages)} 页（每页最多 {style["max_lines"]} 行）；片子从逐词表的第 {secs(t0)} 秒开始。逐页的出现时间和字：')
    for k, idxs in enumerate(pages[:12]):
        text = ''.join((' ' if units[i]['space'] and n else '') + units[i]['text'] for n, i in enumerate(idxs))
        lines.append(f'  {secs(shown[k][0])}–{secs(shown[k][1])} 秒（{"深色字" if tones[k] == "dark" else "浅色字"}）：{text}')
    if len(pages) > 12:
        lines.append(f'  …另有 {len(pages) - 12} 页。')
    ctx['emit']('made', what='逐字字幕片', file=rel)
    return '\n'.join(lines), 0


def pick_tones(a, ctx, work, W, H, blocks, shown, style, offset_t0):
    """每一页用浅色字还是深色字：--tone 指定就全用它；--tone-from 给了底下的视频就每页量一次；都没有全用浅色字（默认样式）。"""
    if a.tone:
        return [a.tone] * len(blocks), f'字用{"浅" if a.tone == "light" else "深"}色（--tone 指定）'
    if not a.tone_from:
        return ['light'] * len(blocks), '字用默认的浅色字加粗黑描边（不看底下的画面）'
    off = parse_time(a.tone_offset, '--tone-offset')
    s = Sampler(work, a.tone_from, W, H)
    out = []
    try:
        for b, (t_a, t_b) in zip(blocks, shown):
            l, t, r, bt = b.text_rect()
            v = s.luma(t_a + offset_t0 + off, t_b + offset_t0 + off, (l, t, r, bt))
            out.append('dark' if v >= style['tone_threshold'] else 'light')
    finally:
        s.close()
    dark = sum(1 for x in out if x == 'dark')
    return out, f'按 {s.path.name} 底下的画面每页各量一次亮度：{dark} 页偏亮用了深色字加白描边，{len(out) - dark} 页用浅色字'
