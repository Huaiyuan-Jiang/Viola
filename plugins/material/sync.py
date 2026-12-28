"""按出片保留段投影原词，核对口播、字幕和稿子。只读已有时间，不碰音视频。"""
import math
import re
from bisect import bisect_left
from collections import Counter
from difflib import SequenceMatcher

from . import screen


def plain(text):
    # 只用于在转写里认同一句。文稿和字幕原字仍交给文字核对。
    return screen.clean(text).translate(str.maketrans('地得他她', '的的它它'))


def audible(item, *, track=False):
    return isinstance(item, dict) and (track or not item.get('hidden')) and not item.get('muted') and item.get('volume') != 0


def retained(note, doc):
    """优先沿用出片实测。老项目没有实测，才从同一集的快照取区间。"""
    header = re.search(r'^## 口播保留 (\d+) 段（(.+)，按原录音时间排列）$', note, re.M)
    if header:
        rows = re.findall(r'^- 保留原录音 ([\d.]+) 到 ([\d.]+) 秒，成片从 ([\d.]+) 秒开始，([\d.e+-]+) 倍速。$', note, re.M)
        if len(rows) != int(header[1]):
            return None
        media = header[2]
        spans = [tuple(map(float, row)) for row in rows]
    else:
        tracks = [t for t in doc.get('tracks', []) if t.get('kind') == 'audio'
                  and audible(t, track=True) and re.search('口播|配音|旁白|解说|人声|录音', t.get('name') or '')]
        clips = [c for t in tracks for c in t.get('clips', []) if audible(c) and c.get('media')]
        if len({c['media'] for c in clips}) != 1 or any(c.get('freeze') for c in clips):
            return None
        media, spans = clips[0]['media'], []
        for c in clips:
            a, t, rate, dur = (float(c.get(k, v)) for k, v in [('in', 0), ('start', 0), ('speed', 1), ('duration', 0)])
            spans.append((a, a+dur*rate, t, rate))
    if not spans or any(not (0 <= a < b < math.inf and 0 <= t < math.inf and 0 < r < math.inf) for a, b, t, r in spans):
        return None
    spans.sort(key=lambda x: x[2])
    # 两段声音叠在一起时无法确定字幕属于哪一遍，不能把它们当作接连重说。
    if any(t+(b-a)/rate > following[2]+.002 for (a, b, t, rate), following in zip(spans, spans[1:])):
        return None
    return media, spans


def timed_words(table):
    words = []
    for line in table.splitlines()[1:]:
        cells = line.split('\t')
        if len(cells) != 4:
            continue
        try:
            a, b = map(float, cells[1:3])
        except ValueError:
            continue
        raw = cells[3].strip()
        word = raw.replace('−', '-') if raw in ('-', '−', '+', '.') else plain(raw)
        if word and 0 <= a < b < math.inf:
            words.append((a, b, word))
    words.sort(key=lambda x: x[0]+x[1])
    # 逐词转写会把 GPT-4 拆成几个词，短横要连着前后看才知道是不是型号里的。
    out = []
    for i, (a, b, word) in enumerate(words):
        if word[0] == '-':
            before = ''.join(w for _, _, w in words[max(0, i-2):i])
            if screen.MODEL.match(before+word+''.join(w for _, _, w in words[i+1:i+8]), len(before)):
                word = word[1:]
        if word:
            out.append((a, b, word))
    return out


def project(words, spans):
    mids = [(a+b)/2 for a, b, _ in words]
    text, stamps = [], []
    for a, b, start, rate in spans:
        for left, right, word in words[bisect_left(mids, a):bisect_left(mids, b)]:
            text.append(word)
            stamps.extend([(start+(max(a, left)-a)/rate, start+(min(b, right)-a)/rate)]*len(word))
    return ''.join(text), stamps


def subtitles(srt):
    def seconds(stamp):
        h, m, s = stamp.replace(',', '.').split(':')
        return 3600*int(h)+60*int(m)+float(s)

    cues = []
    for block in re.split(r'\n\s*\n', srt.replace('\r', '').strip()):
        times = re.search(r'(\d+:\d\d:\d\d[.,]\d+)\s*-->\s*(\d+:\d\d:\d\d[.,]\d+).*?\n', block)
        if times:
            cues.append((seconds(times[1]), seconds(times[2]), block[times.end():].strip()))
    return sorted(cues)


def caption_track(doc):
    tracks = [t for t in doc.get('tracks', []) if t.get('kind') == 'text' and '字幕' in (t.get('name') or '')
              and not t.get('hidden') and t.get('visible') is not False and t.get('clips')]
    if len(tracks) != 1:
        return []
    return sorted((float(c['start']), float(c['start'])+float(c['duration']), str(c.get('text') or ''))
                  for c in tracks[0]['clips'] if not c.get('hidden') and c.get('opacity') != 0 and str(c.get('text') or '').strip())


def coverage(cues, stamps, end, fps=25, text=''):
    """只用实留词证明有讲话。口播轨比字幕长只算待复核，不能把停顿当成漏字。"""
    aligned = list(cues)
    previous = 0
    frame = .5 / fps if fps > 0 else .02
    starts = [a for a, b in stamps]
    for n, (a, b, line) in enumerate(cues, 1):
        here = f'第 {n} 条 {a:.3f} 到 {b:.3f} 秒「{line}」'
        units = sum(.5 if c.isascii() else 1 for c in line if c.isalnum())
        need = max(.7, units/10)
        if b-a < need-frame:
            yield False, f'{here} 只显示 {b-a:.3f} 秒，可能来不及读完。看得清就不用动。'
        if previous-a > frame:
            yield False, f'{here} 和前面的字幕重叠到 {min(b, previous):.3f} 秒，请分开显示。'
        previous = max(previous, b)
        if starts and b > a:
            i = bisect_left(starts, b+.12)
            if not i or stamps[i-1][1] < a-.12:
                matched = locate((a, b, line), text, stamps, starts) if text else None
                if matched:
                    # 同一句已由 timing 点名错位，不再拆成缺字幕和缺声音两条。
                    aligned.append((*matched, line))
                    continue
                yield True, f'{here} 没有对应的人声时间，请复核转写是否完整。'
    if not stamps:
        if end-previous > 1.5:
            yield True, f'{previous:.3f} 到 {end:.3f} 秒口播轨仍有片段，字幕已结束。缺可靠逐词时间，请复核是否漏字幕。'
        return
    # 跨句允许短暂停顿和字幕略微提前消失。
    cues = sorted(aligned)
    index, first, last = 0, None, None
    for a, b in sorted(set(stamps)):
        while index < len(cues) and cues[index][1] < a-.15:
            index += 1
        covered = index < len(cues) and cues[index][0] <= b+.15
        if first is not None and (covered or a-last > .6):
            if last-first >= .45:
                yield False, f'{first:.3f} 到 {last:.3f} 秒保留的口播有词却没字幕，请按人声时间补齐。'
            first = None
        if not covered:
            first, last = (a if first is None else first), b
    if first is not None and last-first >= .45:
        yield False, f'{first:.3f} 到 {last:.3f} 秒保留的口播有词却没字幕，请按人声时间补齐。'


def gaps(spans, cues, task):
    """只报轨道内部没有口播片段的区间。转场、特意留白和原音内静音不能凭时间线推断。"""
    end = None
    continuous = bool(re.search('去掉.{0,20}长停顿|去.{0,6}长停顿|压紧气口|口播精剪|删.{0,10}停顿', task))
    for a, b, start, rate in spans:
        if end is not None and start-end >= 1.5:
            overlap = any(min(t, start)-max(s, end) > .5 for s, t, _ in cues)
            if overlap or continuous and not re.search('保留.{0,8}停顿|刻意留白', task):
                yield f'第 {end:.3f} 至 {start:.3f} 秒口播轨空了 {start-end:.3f} 秒。请核实两段之间的空档和字幕。'
        end = max(end or 0, start+(b-a)/rate)


def same_words(a, b):
    """两遍有时把并列词换个顺序。还要有相同的起头、收尾，不能只按词袋判重。"""
    if not a or not b:
        return False
    return (a == b or (b[:4] in a[:6] and b[-4:] in a[-6:] and
            sum((Counter(a) & Counter(b)).values()) >= .90*max(len(a), len(b))))


def repeated_cues(cues, text, stamps, manuscript):
    starts = [(a+b)/2 for a, b in stamps]
    words = [plain(c[2]) for c in cues]
    end = 0
    for i in range(len(cues)):
        if i < end:
            continue
        for size in range(1, min(6, (len(cues)-i)//2)+1):
            j, k = i+size, i+size*2
            phrase = ''.join(words[i:j])
            if len(phrase) < 9 or phrase != ''.join(words[j:k]) or manuscript.count(phrase) > 1:
                continue
            a, b, c = cues[i][0], cues[j][0], cues[k-1][1]
            if not .65 <= b-a <= 16 or b-cues[j-1][1] > 1:
                continue
            first, second, stop = (bisect_left(starts, t) for t in (a-.08, b-.04, c+.15))
            if same_words(text[first:second], phrase) and same_words(text[second:stop], phrase):
                yield a, b, phrase
                end = k
                break


def repeats(text, stamps, manuscript, cues):
    """跨字幕断行找相邻两遍。只认实留原词，重复字幕本身不是重录。"""
    confirmed = list(repeated_cues(cues, text, stamps, manuscript))
    for a, b, phrase in confirmed:
        yield f'第 {a:.3f} 秒和第 {b:.3f} 秒连续两遍起头，字幕都写「{phrase}」，两段口播都留着。请按稿选一遍。'
    last, used = {}, 0
    shown = ''.join(plain(s) for _, _, s in cues)
    for j in range(len(text)-7):
        seed = text[j:j+8]
        i = last.get(seed)
        last[seed] = j
        if i is None or i < used or not 8 <= j-i <= 90 or not .6 <= stamps[j][0]-stamps[i][0] <= 16:
            continue
        k = 8
        while k < j-i and j+k < len(text) and text[i+k] == text[j+k]:
            k += 1
        phrase = text[j:j+k]
        if j-i-k > 5 or manuscript.count(phrase) > 1:
            continue
        if phrase not in manuscript and phrase*2 not in shown:
            continue
        if stamps[j][0]-stamps[i+k-1][1] > 1.5:
            continue
        if any(abs(a-stamps[i][0]) < .6 for a, _, _ in confirmed):
            continue
        used = j+k
        yield f'第 {stamps[i][0]:.3f} 秒和第 {stamps[j][0]:.3f} 秒接连说了两遍「{phrase}」。请查口播保留段，不能只删字幕。'


def locate(cue, text, stamps, starts):
    """在附近找整句，时间相近的同一句优先。短句、改写或只对上几个字时不猜。"""
    start, end, line = cue
    key = plain(line)
    if not stamps or not 4 <= len(key) <= 120:
        return None
    lo, hi = bisect_left(starts, start-9), bisect_left(starts, end+9)
    # 只有整段起止时，不能拿另一遍的逐词时间给这段字幕定错位。
    if any(y-x > 1.6 and x < end and y > start for x, y in stamps[lo:hi]):
        return None
    pos = text.find(key, lo, hi)
    choices = []
    while pos >= 0:
        choices.append((stamps[pos][0], stamps[pos+len(key)-1][1]))
        pos = text.find(key, pos+1, hi)
    if choices:
        if len(choices) > 1 and not any(x < end and y > start for x, y in choices):
            return None
        return min(choices, key=lambda pair: abs(pair[0]-start)+abs(pair[1]-end))
    if len(key) < 7 or hi-lo > 800:
        return None
    match = SequenceMatcher(None, key, text[lo:hi], autojunk=False).find_longest_match()
    if match.size >= .8*len(key) and text.find(key[match.a:match.a+match.size], lo+match.b+1, hi) < 0:
        i = lo+match.b
        return stamps[i][0], stamps[i+match.size-1][1]
    return None


RETIME_PAD, RETIME_JOIN = .15, .35


def retimed(cues, text, stamps):
    """每条字幕照逐词时间重排起止，字不动（cut words --retime 是同一套，两边一起改）：[(新起, 新止, 字)]。
    在附近找不到整句的不动；找到的位置比上一条还早的也不动。"""
    ordered = sorted(cues, key=lambda c: c[0])
    cjk = lambda t: bool(re.search('[㐀-鿿]', t))   # noqa: E731
    if any(min(b1, b2)-a2 > .2 and cjk(t1) != cjk(t2) and re.search('[A-Za-z]', t1+t2)
           for k, (a1, b1, t1) in enumerate(ordered) for a2, b2, t2 in ordered[k+1:k+4] if a2 < b1):
        return list(cues)   # 双语同轨（一条中文一条外文同时显示）：不排。同一种文字的重叠照常排，重叠由下面去掉
    starts = [a for a, b in stamps]
    out = []
    for a, b, line in cues:
        got = locate((a, b, line), text, stamps, starts)
        if got and (not out or got[0] >= out[-1][0]):
            out.append([got[0], got[1]+RETIME_PAD, line])
        else:
            out.append([a, b, line])
    for k in range(len(out)-1):
        nxt = out[k+1][0]
        if out[k][1] > nxt or 0 < nxt-out[k][1] < RETIME_JOIN:
            out[k][1] = nxt
    return [tuple(x) for x in out]


def timing(cues, text, stamps):
    starts = [x[0] for x in stamps]
    for i, cue in enumerate(cues, 1):
        a, b, line = cue
        span = locate(cue, text, stamps, starts)
        status = '未核'
        detail = ''
        if span:
            x, y = span
            overlap = min(b, y)-max(a, x)
            status = '时间相符' if overlap >= .4*min(b-a, y-x) else '未核'
            if overlap < .12 and abs((x+y-a-b)/2) > .65:
                status = '字幕错位'
            detail = f'第 {i} 条「{line[:70]}」在 {a:.3f} 至 {b:.3f} 秒显示，口播在 {x:.3f} 至 {y:.3f} 秒。'
        yield status, detail, cue


def missing(lines, words, kept, cues):
    """稿中有这一句、原音读过、前后文都留着，整句却既不在口播也不在字幕。"""
    raw = ''.join(w for _, _, w in words)
    shown = ''.join(plain(s) for _, _, s in cues)
    if not raw or not shown:
        return
    for i, (label, original) in enumerate(lines):
        line = plain(original)
        if not 8 <= len(line) <= 65 or not i or i+1 == len(lines):
            continue
        if line not in raw or line in kept or line in shown:
            continue
        left, right = plain(lines[i-1][1])[-7:], plain(lines[i+1][1])[:7]
        if min(len(left), len(right)) < 5:
            continue
        # 两个紧邻锚点证实中间没有插入别的改写；其他段落也出现的短语不等于这句还在。
        if left+right in shown and left+right in kept:
            yield f'{label}「{original}」在原录音中读过，前后句仍在，整句口播和字幕都缺了。请核实是否误删。'
