"""字幕折成几行：出片以后在回话里报折成三行以上的字幕（折多了会挡画面，光看时间线不容易发现）。
折行的算法和 checks_templates/_剪法.py 里「字幕位置」检查用的是同一个（照 shell/cut/text.js 的 wrap 估：中文一个字一断，英文按词断），
这里抄一份是因为插件不能引用别处的文件；两份的结果一样，由 test_wrap.py 里的测试逐条对照。"""
import math
import re

MOST = 2   # 一条字幕最多折几行还好看
SHOW = 8   # 回话里最多列几条


def num(value, default=0.0):
    try:
        value = float(value)
        return value if math.isfinite(value) else default
    except (TypeError, ValueError):
        return default


def glyph_width(ch):
    """一个字在导出器里大约占字号的几倍（按常见中文字体的平均宽度估，差一成以内）。"""
    code = ord(ch)
    if code >= 0x2E80 or 0xFF00 <= code <= 0xFFEF or 0x3000 <= code <= 0x303F:
        return 1.0
    if ch == ' ':
        return 0.28
    if ch.isdigit():
        return 0.57
    if ch.isupper():
        return 0.62
    if ch.isalpha():
        return 0.5
    return 0.3 if ch in ".,;:'!|’" else 0.5


def text_width(t, px, spacing=0.0):
    """一行字大约多宽（像素）。spacing 是字间距（字号的几倍），和 text.js 的 letterSpacing 一样每个字后面都加。"""
    return (sum(glyph_width(c) for c in t) + num(spacing) * len(t)) * px


def wrap_lines(text, px, room, spacing=0.0):
    """照 shell/cut/text.js 的 wrap 断行：原文里的换行照留。room 是一行最宽多少像素。"""
    width = lambda t: text_width(t, px, spacing)
    out = []
    for para in str(text).replace('\r', '').split('\n'):
        line = ''
        for tok in re.findall(r"[A-Za-z0-9'’\-.,!?;:]+\s*|\s+|.", para) or ['']:
            if line and width((line + tok).rstrip()) > room:
                out.append(line.rstrip())
                line = tok.lstrip()
            else:
                line += tok
        out.append(line.rstrip())
    return out


def line_count(doc, clip):
    canvas = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    width, height = num(canvas.get('width'), 1920) or 1920, num(canvas.get('height'), 1080) or 1080
    px = num(clip.get('size'), 8.0) * 7.5 * min(width, height) / 1080
    return len(wrap_lines(clip.get('text') or '', px, (num(clip.get('line_width'), 0.82) or 0.82) * width, clip.get('letter_spacing')))


def subtitle_clips(doc):
    """和 .srt 里编号同一个顺序的字幕：就用写 .srt 的那一份（main.subtitle_cues），同一秒开始的几条也排得一样。[(开始, 片段)]。"""
    from .main import subtitle_cues
    return [(start, clip) for start, _, _, clip in subtitle_cues(doc)]


def too_long(doc, most=MOST):
    """折成超过 most 行的字幕：[(第几条, 开始秒, 行数, 片段)]，编号和 .srt 里的一致。"""
    if not isinstance(doc, dict):
        return []
    return [(n, start, line_count(doc, clip), clip) for n, (start, clip) in enumerate(subtitle_clips(doc), 1) if line_count(doc, clip) > most]


def report(doc, most=MOST):
    """给回话的几行；没有折行太多的字幕就没有。"""
    over = too_long(doc, most)
    if not over:
        return []
    shown = '、'.join(f'第 {n} 条（{start:.1f} 秒，折成 {count} 行，「{clip["text"].strip().replace(chr(10), " ")[:10]}」，编号 {clip.get("id")}）' for n, start, count, clip in over[:SHOW])
    more = f'，另外还有 {len(over) - SHOW} 条' if len(over) > SHOW else ''
    return [f'字幕折行：有 {len(over)} 条字幕折成了 {most + 1} 行以上，容易挡住画面或被切掉：{shown}{more}。'
            f'改法：cut set 集名 片段编号 line_width=0.9 size=更小（放宽一行、缩小字号），或者把这条字拆成两条，再出一次片；'
            '回话里不要说字幕都好。']
