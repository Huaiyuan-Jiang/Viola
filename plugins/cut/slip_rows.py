"""照单子放完以后照实报一句：放上去的那句后面，录音里紧接着说了「不是」「不对」，而那几句一个字都没放。
只写放了哪句、紧接着哪几句没放、原录音第几秒。是说错了当场改口还是在回答，文字上分不清，所以不说该留哪句。"""
import re

from . import ops

# 和 material 的 hear.SLIP、hear.CLAUSE、hear.slips 是同一套（插件之间不互相引用，test_slip_rows 把两边摆在一起比）
SLIP = re.compile(r'[嗯呃啊哦哎]*(?:(?:不是|不对|不){2,4}|不是|不对|错了|我?(?:刚才|刚刚)?(?:说|讲|念|读)(?:的|得)?(?:不太对|不对|错|反)|口误|更正(?:一下)?'
                  r'|我?重(?:新)?(?:说|讲|来|录)(?:一遍|一下|一次)?吧?|我?再(?:说|讲|录)一(?:遍|次)吧?)[了啊呀]*')
PIECE = re.compile(r'([，,。．.！!？?；;、：:…\s]+)|([^，,。．.！!？?；;、：:…\s]+)')
MOST = 6   # 一次最多报几处


def plain(text):
    return re.sub(r'[^\w]', '', str(text).lower())


def clauses(words):
    """逐词时间断成小句：[(第几句, 字, [(起, 止, 词), …])]。换一句、碰到标点就断。"""
    out, open_ = [], False
    for sent, a, b, word in words:
        for stop, piece in PIECE.findall(word):
            if stop:
                open_ = False
                continue
            if not open_ or out[-1][0] != sent:
                out.append((sent, []))
                open_ = True
            out[-1][1].append((a, b, piece))
    return [(sent, ''.join(w for _, _, w in at), at) for sent, at in out if plain(''.join(w for _, _, w in at))]


def spots(said):
    """说「不是」「不对」「我重说一遍」的地方：[(前面那小句从第几个起, 这类话从第几个, 到第几个, 后面那小句到第几个)]。"""
    def size(k):
        return len(plain(said[k][1]))
    hit = [bool(SLIP.fullmatch(plain(x[1]))) for x in said]
    out, k = [], 0
    while k < len(said):
        if not hit[k] or not k:
            k += 1
            continue
        a, j = k - 1, k
        while j + 1 < len(said) and (hit[j + 1] or j + 2 < len(said) and hit[j + 2] and size(j + 1) < 3):
            j += 1
        while a and size(a) < 3 and k - a < 3:
            a -= 1
        b = min(j + 1, len(said) - 1)
        while b + 1 < len(said) and size(b) < 3 and b - j < 3:
            b += 1
        out.append((a, k, j, b))
        k = j + 1
    return out


def told(pieces):
    """[(第几句, 字)] 说成「第 9 句「……」、第 10 句「……」」，同一句的并在一起。"""
    by = {}
    for sent, text in pieces:
        by.setdefault(sent, []).append(text)
    return '、'.join(f'第 {sent} 句「{"，".join(texts)}」' for sent, texts in by.items())


def left_out(words, windows, own):
    """一段录音里要报的几处。windows 是整条时间线用到它的 [(起, 止)]，own 是这张单子放的那几个。
    前面那句放了一大半、后面几句一个字没放才算；后面的放了哪怕几个字（只接了改过来的那几个字）也不说。"""
    def on(at, where):
        return [w for a, b, w in at if any(x <= (a + b) / 2 <= y for x, y in where)]
    said, out = clauses(words), []
    for a, k, j, b in spots(said):
        before, after = said[a:k], said[k:b + 1]
        kept = [(sent, ''.join(on(at, own))) for sent, _, at in before if on(at, own)]
        if b == j or 2 * sum(len(t) for _, t in kept) < sum(len(t) for _, t, _ in before) or not on(said[k - 1][2], own):
            continue
        if any(on(at, windows) for _, _, at in said[j + 1:b + 1]) or any(len(on(at, windows)) * 2 > len(at) for _, _, at in said[k:j + 1]):
            continue
        out.append((f'{told(kept)}放了，紧接着的{told([(s, t) for s, t, _ in after])}没放', before[0][2][0][0], after[-1][2][-1][1]))
    return out


def note(work, doc, ids):
    """照单子放完的回话末尾加的话，没有要报的就是空串。ids：这次放上去的片段。"""
    used = [(c, c['id'] in ids) for t in doc['tracks'] if isinstance(t, dict) for c in t.get('clips') or []
            if isinstance(c, dict) and c.get('media') and not c.get('reverse') and ops.audible(doc, t, c)]
    if not any(mine for _, mine in used):
        return ''
    try:
        table, via, _ = ops.word_table(work, [c for c, _ in used])
    except (ops.Bad, OSError, ValueError):
        return ''
    by = {}
    for c, mine in used:
        media = c['media'].replace('\\', '/')
        if media in table:
            start = float(c.get('in', 0) or 0)
            by.setdefault(via.get(media, media), []).append((start, start + float(c['duration']) * float(c.get('speed', 1) or 1), mine))
    found = [f'{media} {what}（原录音第 {a:.1f} 到 {b:.1f} 秒）。' for media, spans in by.items()
             for what, a, b in left_out(table[media], [s[:2] for s in spans], [s[:2] for s in spans if s[2]])]
    return ''.join('\n' + x for x in found[:MOST]) + (f'\n这样的一共 {len(found)} 处，这里先列 {MOST} 处。' if len(found) > MOST else '')
