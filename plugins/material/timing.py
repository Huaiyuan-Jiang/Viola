"""material time：给一份口播文案（txt 或 md，可以只取某一节、某张表）每句按每秒几个字算出多长、从第几秒到第几秒，再算合计。

写文案、排画面之前，成员常自己写一堆脚本数字数算时长，
或者反复跑
python -c 从方案里切出口播那张表的数字、算累计秒数，容易改坏。字数口径和 shotpack --check 一样：只数汉字和数字。"""
import math
import re

HAN = re.compile(r'[㐀-鿿豈-﫿]')
DIGIT = re.compile(r'[0-9０-９]')
LEAD = re.compile(r'^\s*(?:[-*+]\s+|>\s*|\[\s*\d+\s*\]\s*|第\s*[0-9０-９一二三四五六七八九十百]+\s*(?:句|段|条)\s*[：:、.．]?\s*|\d+\s*[.、．)）]\s+|'
                  r'\d{1,2}:\d{2}(?:[.:]\d+)?\s*(?:[-–—~到]+\s*\d{1,2}:\d{2}(?:[.:]\d+)?)?\s*[：:|]?\s*)+')
HOW = ('写法：material time 文案.txt或.md [--section 标题里的字] [--rate 3.6] [--gap 0] [--range 75,85] [--out 每句时长.tsv]。'
       '每句一行列出字数、秒数、起止和合计；字数只数汉字和数字（和 shotpack --check 一样），--rate 是每秒几个字，--gap 是句与句之间空几秒。'
       'md 文件写 --section「口播正文」只算那一节；表格行取字最多的那一格当这句的话。')


class Bad(Exception):
    pass


def count(text):
    return len(HAN.findall(text)) + len(DIGIT.findall(text))


def headings(lines):
    return [(i, len(m.group(1)), m.group(2).strip()) for i, ln in enumerate(lines) if (m := re.match(r'^\s*(#{1,6})\s+(.*)$', ln))]


def section(lines, want):
    """标题里含 want 的那一节（到下一个同级或更高级的标题为止）。找不到抛 Bad，列出有哪些标题。"""
    hs = headings(lines)
    hit = next(((i, lv) for i, lv, t in hs if want in t), None)
    if not hit:
        names = '、'.join(t for _, _, t in hs[:30]) or '（这份文件里没有 # 开头的标题）'
        raise Bad(f'没找到标题里有「{want}」的一节。这份文件的标题：{names}。')
    i, lv = hit
    end = next((j for j, l2, _ in hs if j > i and l2 <= lv), len(lines))
    return lines[i + 1:end]


def sentences(lines):
    """[(第几行, 原话)]：跳过标题、空行、表格分隔行和表头，表格行取字最多的那一格，去掉行首的编号、时间码、列表记号。"""
    out = []
    for k, ln in enumerate(lines):
        s = ln.strip()
        if not s or s.startswith('#') or re.fullmatch(r'\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?', s):
            continue
        if s.startswith('|'):
            nxt = lines[k + 1].strip() if k + 1 < len(lines) else ''
            if re.fullmatch(r'\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?', nxt):   # 表头
                continue
            cells = [c.strip() for c in s.strip('|').split('|')]
            s = max(cells, key=count) if cells else ''
        s = LEAD.sub('', s).strip()
        if count(s):
            out.append((k + 1, s))
    return out


def mmss(v):
    m, s = divmod(max(0.0, v), 60)
    return f'{int(m)}:{s:05.2f}' if m else f'{s:.2f}'


def table(text, want='', rate=3.6, gap=0.0, span=None):
    """回 (给人看的几行, 每句一行的 TSV 全文)。"""
    if not (isinstance(rate, (int, float)) and math.isfinite(rate) and 0.5 <= rate <= 20):
        raise Bad(f'--rate 写每秒几个字，0.5 到 20 之间（一般口播 3.5 到 5，快的 6 到 7）。{HOW}')
    if not (math.isfinite(gap) and 0 <= gap <= 5):
        raise Bad(f'--gap 写句与句之间空几秒，0 到 5。{HOW}')
    lines = text.splitlines()
    if want:
        lines = section(lines, want)
    got = sentences(lines)
    if not got:
        raise Bad('这里面没有能读的句子（数不出汉字和数字）。' + ('换一个 --section。' if want else ''))
    t, rows, show = 0.0, ['句\t字数\t秒\t起\t止\t话'], []
    for n, (_, s) in enumerate(got, 1):
        c = count(s)
        d = c / rate
        rows.append(f'{n}\t{c}\t{d:.2f}\t{t:.2f}\t{t + d:.2f}\t{s}')
        show.append(f'  {n:>3}  {c:>3} 字  {d:5.2f} 秒  {mmss(t)} 到 {mmss(t + d)}  {s[:24]}{"…" if len(s) > 24 else ""}')
        t += d + gap
    total = t - gap
    chars = sum(count(s) for _, s in got)
    head = [f'{len(got)} 句，{chars} 字，按每秒 {rate:g} 字' + (f'、句间空 {gap:g} 秒' if gap else '') + f'，合计 {total:.1f} 秒（{mmss(total)}）。'
            + (f'只算了「{want}」那一节。' if want else '')]
    if span:
        lo, hi = span
        if total < lo:
            head.append(f'比要的 {lo:g} 到 {hi:g} 秒短了 {lo - total:.1f} 秒，大约要再加 {math.ceil((lo - total) * rate)} 字。')
        elif total > hi:
            head.append(f'比要的 {lo:g} 到 {hi:g} 秒长了 {total - hi:.1f} 秒，大约要删 {math.ceil((total - hi) * rate)} 字。')
        else:
            head.append(f'在要的 {lo:g} 到 {hi:g} 秒里面。')
    if len(show) > 80:
        show = show[:40] + [f'  ……中间 {len(show) - 60} 句没列，全表看 --out 存的文件'] + show[-20:]
    return head + show, '\n'.join(rows) + '\n'
