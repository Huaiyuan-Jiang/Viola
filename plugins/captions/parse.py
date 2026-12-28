"""读字幕和逐词时间表，把一段字拆成能换行的小块。"""
import re
from pathlib import Path

from .common import Bad, parse_time

SRT_TIME = re.compile(r'(\d+:\d{1,2}:\d{1,2}[,.]\d{1,3})\s*-->\s*(\d+:\d{1,2}:\d{1,2}[,.]\d{1,3})')
SRT_PLACE = re.compile(r'(?:\s+[A-Za-z]\w*:\S+)+')   # 有的软件在时间后面写字幕摆在哪：X1:100、align:start。摆位不沿用，字和时间照读


def read_text(path):
    raw = Path(path).read_bytes()
    for enc in ('utf-8-sig', 'gb18030'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise Bad(f'{Path(path).name} 不是 UTF-8 也不是 GBK 的文字，读不出来。')


def srt_cues(text):
    out = []
    for number, block in enumerate(re.split(r'\r?\n\s*\r?\n', text.strip().lstrip('\ufeff')), 1):
        if not block.strip():
            continue
        lines = block.splitlines()
        i = int(lines[0].strip().isdigit())
        line = lines[i].strip() if i < len(lines) else ''
        m = SRT_TIME.match(line)
        if m and line[m.end():] and not SRT_PLACE.fullmatch(line, m.end()):
            m = None
        body = '\n'.join(x.strip() for x in lines[i+1:] if x.strip())
        if not m or not body or re.search(r'(?m)^\s*\d+:\d+:\d+[.,]\S+\s*-->', body):
            raise Bad(f'第 {number} 块字幕缺少文字或时间格式不对，请检查。')
        out.append((parse_time(m[1]), parse_time(m[2]), body))
    return out


def table_rows(text):
    """逐行的表：用制表符或逗号分。回 [列表]，空行和 # 开头的行不要。"""
    rows = []
    for line in text.splitlines():
        line = line.rstrip('\r')
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        rows.append(line.split('\t') if '\t' in line else [x.strip() for x in line.split(',')])
    return rows


def is_number(x):
    try:
        parse_time(x)
        return True
    except Bad:
        return False


def read_cues(path, what='字幕'):
    """srt，或者「开始 结束 文字」三列的表（制表符或逗号分，时间写秒或 时:分:秒）。回 [(开始, 结束, 文字)]，按开始排好。"""
    path = Path(path)
    text = read_text(path)
    if path.suffix.lower() == '.srt' or SRT_TIME.search(text):
        cues = srt_cues(text)
    else:
        cues, sep = [], ('\t' if '\t' in text else ',')
        for r in table_rows(text):
            if len(r) >= 3 and is_number(r[0]) and is_number(r[1]):
                cues.append((parse_time(r[0]), parse_time(r[1]), sep.join(r[2:]).strip()))
            elif cues or not (r and r[0] in ('开始', 'start', '句')):
                raise Bad(f'{path.name} 里这一行读不懂：{r[:3]}。{what}要是 srt，或者「开始 结束 文字」三列的表。')
    cues = [c for c in cues if c[2].strip()]
    if not cues:
        raise Bad(f'{path.name} 里没读到一条{what}。要是 srt，或者「开始 结束 文字」三列的表（制表符分）。')
    for s, e, t in cues:
        if e <= s:
            raise Bad(f'{path.name} 里「{t[:20]}」的结束时间 {e:g} 不晚于开始时间 {s:g}。')
    return sorted(cues, key=lambda c: (c[0], c[1]))


def read_words(path):
    """逐词时间表：material 的 hear 出的 逐词时间.tsv（句、开始、结束、词四列，第一行是表头），或者「开始 结束 词」三列。
    回 [dict(s, e, w, sent)]，按开始排好。"""
    path = Path(path)
    if path.suffix.lower() == '.srt':
        raise Bad(f'{path.name} 是整句字幕，没有每个词的时间，做不了逐字。要的是逐词时间表：用 material hear 听写录音，'
                  '它会在材料文件夹里留一份 逐词时间.tsv（句、开始、结束、词四列）。')
    rows = table_rows(read_text(path))
    out = []
    for r in rows:
        if len(r) >= 4 and is_number(r[1]) and is_number(r[2]):
            sent, s, e, w = r[0].strip(), parse_time(r[1]), parse_time(r[2]), '\t'.join(r[3:]).strip()
        elif len(r) == 3 and is_number(r[0]) and is_number(r[1]):
            sent, s, e, w = '', parse_time(r[0]), parse_time(r[1]), r[2].strip()
        elif not out and r and r[0] in ('句', '开始', 'start', 'sent'):
            continue   # 表头
        else:
            raise Bad(f'{path.name} 里这一行读不懂：{r[:4]}。逐词时间表要是「句 开始 结束 词」四列（制表符分，第一行是表头），或者「开始 结束 词」三列。')
        if not w:
            continue
        if e < s:
            raise Bad(f'{path.name} 里词「{w}」的结束 {e:g} 早于开始 {s:g}。')
        out.append(dict(s=s, e=max(e, s + 0.02), w=w, sent=sent))
    if not out:
        raise Bad(f'{path.name} 里没读到一个词。')
    out.sort(key=lambda x: (x['s'], x['e']))
    return out


# ---------- 拆成能换行的小块 ----------

CLOSE = set('，。、！？；：）」』”’》〉】…,.!?;:)]}%')
OPEN = set('（「『“‘《〈【([{')
LATIN = re.compile(r"[A-Za-z0-9À-ɏ]+(?:['’.\-][A-Za-z0-9À-ɏ]+)*")


def is_latin(ch):
    return bool(ch) and (ch.isascii() and ch.isalnum() or 'À' <= ch <= 'ɏ')


def pieces(text):
    """一段字拆成 [(小块, 前面有没有空格)]：英文按词，中文按字；右标点贴着前一块，左标点贴着后一块，不会被换行拆开。"""
    raw, space = [], False
    pos = 0
    while pos < len(text):
        ch = text[pos]
        if ch.isspace():
            space = True
            pos += 1
            continue
        m = LATIN.match(text, pos)
        tok = m[0] if m else ch
        pos += len(tok)
        raw.append([tok, space])
        space = False
    units, pending, pending_space = [], '', False
    for tok, sp in raw:
        if tok[0] in CLOSE and units:
            units[-1][0] += tok
        elif len(tok) == 1 and tok in OPEN:
            if not pending:
                pending_space = sp
            pending += tok
        else:
            units.append([pending + tok, pending_space if pending else sp])
            pending = ''
    if pending:
        units.append([pending, pending_space])
    return [(t, s) for t, s in units]


def word_units(words):
    """逐词时间表里的词（每个带时间）→ 换行用的块：词和词之间英文夹空格、中文不夹；开头的右标点贴上前一个词。
    回 [dict(text, space, idx)]，idx 是它在 words 里的序号。"""
    units = []
    prev = ''
    for i, w in enumerate(words):
        text = w['w']
        space = bool(prev) and is_latin(prev[-1]) and is_latin(text[0])
        units.append(dict(text=text, space=space, idx=i))
        prev = text
    return units
