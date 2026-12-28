"""给已校正的 SRT 标出逐词表允许的换行处，不把转写文字盖到字幕上。"""
from bisect import bisect_left

from .common import Bad
from . import word_break


def plain(text):
    return ''.join(c.lower() for c in text if c.isalnum())


class _Words:
    def __init__(self, words):
        self.words = words
        self.times = [(w['s']+w['e'])/2 for w in words]
        self.ordered = all(a <= b for a,b in zip(self.times, self.times[1:]))

    def between(self, start, end):
        if not self.ordered:
            return [w for t,w in zip(self.times, self.words) if start <= t < end]
        return self.words[bisect_left(self.times, start):bisect_left(self.times, end)]


def reunite(cues, words):
    """旧 SRT 已经在一个词中间换条时，把相关的条一起排。"""
    if not isinstance(words, _Words):
        words = _Words(words)
    out = []
    for start,end,text in cues:
        if out:
            a,b,left = out[-1]
            # 时间稍微压到邻句不能证明拆词。还要确认原文的分界在同一个词的字内。
            items = words.between(a, end)
            boundary = len(plain(left))
            offset = 0
            split = False
            for w in items:
                after = offset + len(plain(w['w']))
                if offset < boundary < after and w['s'] < start < w['e'] and w['s'] < b <= w['e']:
                    split = True
                    break
                offset = after
            if split and plain(left+text) == plain(''.join(w['w'] for w in items)):
                out[-1] = a,end,left+text
                continue
        out.append((start,end,text))
    return out


def wrap(cues, words, limit):
    output, warnings, errors = [], [], []
    words = _Words(words)
    joined = reunite(cues, words)
    if len(joined) < len(cues):
        warnings.append(f'有 {len(cues)-len(joined)} 处字幕分界在词中间，已合并后按词折行。')
    for n,(start,end,original) in enumerate(joined,1):
        text = ' '.join(original.splitlines()).strip() if original.isascii() else ''.join(original.splitlines()).strip()
        items = [w for w in words.between(start, end) if plain(w['w'])]
        pos = [i for i,c in enumerate(text) if c.isalnum()] + [len(text)]
        heard = ''.join(w['w'] for w in items)
        if not items or plain(heard) != plain(text):
            why = f'逐词表是「{heard}」' if items else '缺逐词时间'
            warnings.append(f'未核，第 {n} 条「{original}」{why}，这段按字数折行。')
            output.append((start,end,'\n'.join(text[i:i+limit] for i in range(0,len(text),limit))))
            continue
        groups = list(word_break.groups([w['w'] for w in items]))
        if any(not ok for _,_,ok in groups):
            warnings.append(f'未核，第 {n} 条按字给时间，系统词界不可用，折行可能拆词。')
        items = [dict(s=items[i]['s'],e=items[j-1]['e'],w=''.join(w['w'] for w in items[i:j]))
                 for i,j,_ in groups]
        edges, count = [0], 0
        for w in items:
            count += sum(c.isalnum() for c in w['w'])
            edges.append(pos[count])
        parts, begin = [], 0
        for i,w in enumerate(items):
            part = text[edges[i]:edges[i+1]].strip()
            if len(part)>limit:
                errors.append(f'第 {n} 条「{original}」中「{part}」有 {len(part)} 字，请增大 --chars（1 到 60）。')
            if i > begin and len(text[edges[begin]:edges[i+1]].strip())>limit:
                parts.append(text[edges[begin]:edges[i]].strip())
                begin = i
        parts.append(text[edges[begin]:].strip())
        output.append((items[0]['s'],items[-1]['e'],'\n'.join(parts)))
    shifted = []
    for i,(a,b,text) in enumerate(output):
        if i and output[i-1][1] > a:
            # 微小的相邻词时间交叠也要消掉，避免同时画两条。绝不跨过本条末尾。
            adjusted = output[i-1][1]
            if adjusted < b:
                shifted.append((i+1,adjusted-a))
                output[i] = adjusted,b,text
                continue
            a = adjusted
        if b <= a:
            errors.append(f'第 {i+1} 条「{text}」开始须早于 {b:g} 秒，避开前条后已到 {a:g} 秒。'
                          f'请去掉 --words，按原字幕时间运行 captions srt 字幕.srt --chars {limit}。')
    if shifted:
        large = [str(n) for n,gap in shifted if gap > .050001]
        warnings.append(f'相邻词时间重叠，已将 {len(shifted)} 条字幕的开始推到前条结束。'
                        + (f'未核，第 {"、".join(large)} 条推迟超过 0.05 秒，请复核。' if large else ''))
    if errors:
        raise Bad('\n'.join(errors))
    return output, warnings
