"""Read narration timing without transcribing, re-recording, or discarding unmatched speech."""
import bisect
import difflib
import json
import re
import unicodedata

from . import story_input

WRAPPED = re.compile(r'^(?:[（(](.+)[）)]|【(.+)】|\[(.+)\])$')


ALIGN = 2      # how script and recording are matched. A number made by an earlier way is matched again before it is used


def norm(s):
    return ''.join(x for x in unicodedata.normalize('NFKC', str(s)).casefold() if x.isalnum())


def material_words(data):
    """Keep material sentence numbers and the time span of each word."""
    lines = iter(data.splitlines())
    if next(lines, '') != '句\t开始\t结束\t词':
        raise ValueError('请用 material 生成的逐词时间.tsv，表头应为句、开始、结束、词。')
    rows = []
    previous = 0
    for n, line in enumerate(lines, 2):
        if not line.strip():
            continue
        fields = line.split('\t')
        try:
            number, start, end, word = fields
            number, start, end = int(number), float(start), float(end)
        except ValueError:
            raise ValueError(f'逐词时间表第 {n} 行需要句号、开始秒、结束秒和词。') from None
        if number < 1 or number < previous or not word.strip() or not 0 <= start < end:
            raise ValueError(f'请核对逐词时间表第 {n} 行的句号、时间和文字。')
        if number != previous:
            rows.append(dict(number=number, words=[]))
            previous = number
        elif start < rows[-1]['words'][-1]['s']:
            raise ValueError(f'逐词时间表第 {n} 行的词序有误。')
        rows[-1]['words'].append(dict(w=word, s=start, e=end))
    return rows


def read_timing(path, duration):
    """Accept an existing timed transcript, a word list in seconds or UTF-8 SRT."""
    data = story_input.text_file(path)
    suffix = path.suffix.lower()
    if suffix == '.srt':
        rows = [dict(start=a, end=b, text=s) for a, b, s in story_input.cues(data)]
    elif suffix == '.tsv':
        rows = material_words(data)
    else:
        rows = json.loads(data)
        if isinstance(rows, dict):
            rows = rows.get('sentences') or rows.get('segments') or rows.get('words')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100000:
        raise ValueError('请给旁白的逐词时间或同一录音的 SRT。')
    groups = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError('逐词时间需要文字与起止秒数。')
        words = row.get('words') or [row]
        if not isinstance(words, list):
            raise ValueError('逐词时间应为列表。')
        spans = []
        for word in words:
            if not isinstance(word, dict):
                raise ValueError('时间记录格式无效。')
            text = str(word.get('w', word.get('text', word.get('word', '')))).strip()
            if not text:
                continue
            a = float(word.get('s', word.get('t0', word.get('start', -1))))
            b = float(word.get('e', word.get('t1', word.get('end', -1))))
            if not norm(text) and (a < 0 or b <= a):
                continue
            if not (0 <= a < b <= duration + .25 and a < duration):
                raise ValueError(f'第 {i} 条时间不在这份录音内，请核对秒数和文件。')
            spans.append((a, min(duration, b), text))
        if spans:
            if groups and spans[0][0] < groups[-1]['start'] - .01:
                raise ValueError('录音时间顺序有误。')
            groups.append(dict(id=row['number'] if suffix == '.tsv' else i, start=spans[0][0], end=spans[-1][1],
                               text=str(row.get('text') or ''.join(w[2] for w in spans)), words=spans))
    if not groups:
        raise ValueError('录音的时间表里没有读到文字。')
    return groups


def notes(row):
    return ' '.join(n['text'] for n in row.get('notes', []) if n.get('text'))[:450]


def separate(rows, cards):
    """Standalone bracketed directions are separate from the spoken text. Keep the original IDs."""
    lines = []
    inserts = []
    last = None
    for row in rows:
        if row['id'] <= cards or not row['text']:
            continue
        t = row['text']
        m = WRAPPED.fullmatch(t)
        if m:
            if not inserts or inserts[-1]['after'] != last:
                inserts.append(dict(id=row['id'], after=last, requests=[]))
            inserts[-1]['requests'].append(dict(id=row['id'], text=next(x for x in m.groups() if x),
                                                note=notes(row)))
            continue
        if norm(t):
            last = row['id']
            body = re.sub(r'[（(][^（）()]+[）)]$', '', t).rstrip()
            aside = t[len(body):] if body and norm(body) else ''
            lines.append(dict(id=last, text=body if aside else t, note=' '.join(filter(None, [aside, notes(row)]))))
    return lines, inserts


def match(rows, timing, cards, duration):
    """Only translate script boundaries to speech. The recording itself stays intact."""
    if not rows:
        return [dict(id=q['id'], start=q['start'], end=q['end'], text=q['text'], note='',
                     score=1.0) for q in timing], [], 1.0, [], []
    lines, inserts = separate(rows, cards)
    ref = ''.join(norm(x['text']) for x in lines)
    spoken, stamps = [], []
    for q in timing:
        for a, b, t in q['words']:
            s = norm(t)
            spoken.append(s)
            # Keep the original word boundaries for audio. Interpolate within a cue only for pictures and titles.
            for j in range(len(s)):
                stamps.append((a, b, a + (b-a)*j/len(s), a + (b-a)*(j+1)/len(s)))
    heard = ''.join(spoken)
    if not ref or not heard or max(len(heard), len(ref)) > 36000 or len(heard)*len(ref) > 220_000_000:
        raise ValueError('请分段对齐，或直接使用带时间的旁白字幕。')
    # Exact matching avoids quadratic work on already aligned transcripts.
    blocks = ([(0, 0, len(ref))] if ref == heard else
              difflib.SequenceMatcher(None, ref, heard, autojunk=False).get_matching_blocks())
    left, right = [], []
    for a, b, n in blocks:
        left.extend(range(a, a+n))
        right.extend(range(b, b+n))
    ratio = 2 * len(left) / (len(ref)+len(heard))
    if ratio < .60:
        raise ValueError('旁白与稿子对不上。确认是同一次录音，开头人物表用 --cards-through 排除，或不带文稿用已有字幕。')

    def position(n):
        k = bisect.bisect_left(left, n)
        if k < len(left) and left[k] == n:
            return right[k]
        x0, y0 = (left[k - 1] + 1, right[k - 1] + 1) if k else (0, 0)
        x1, y1 = (left[k], right[k]) if k < len(left) else (len(ref), len(stamps))
        return round(y0 + (y1 - y0) * (n - x0) / max(1, x1 - x0))

    ends = [0]
    for row in lines:
        ends.append(ends[-1] + len(norm(row['text'])))
    ix = [0] + [position(t) for t in ends[1:-1]] + [len(stamps)]
    unheard = []
    spans = [list(x) for x in zip(ix, ix[1:])]
    places = unclear(lines, spans, ends, left, right, stamps, heard, duration)
    for row, span in zip(lines, spans):
        if not span:
            continue
        a, b = span
        if a >= b or a >= len(stamps):   # not one word of it in the transcript: read too short to be caught, or not read at all
            row['at'] = a
            unheard.append(row)
            continue
        score = difflib.SequenceMatcher(None, norm(row['text']), heard[a:b], autojunk=False).ratio()
        first, last = stamps[a], stamps[b-1]
        row.update(start=first[2], end=min(duration, last[3]), score=round(score, 3),
                   speech_start=first[0], speech_end=last[1])
        if not score:
            row['misheard'] = heard[a:b][:12]
        if (a and first[:2] == stamps[a-1][:2]) or (b < len(stamps) and last[:2] == stamps[b][:2]):
            row['estimated'] = True
    return (*settle(lines, inserts, unheard, stamps, duration), round(ratio, 3), unheard, places)


def unclear(lines, spans, ends, left, right, stamps, heard, duration):
    """Lines of which not one character was matched, where something was heard and a line beside them lacks some characters too: from the text
    nobody can tell whose those few words are. No guess is made. The lines around keep only what was matched, these get the time in between for
    their picture, and the places are returned: no cut beside them, no title for them."""
    def bare(i):
        k = bisect.bisect_left(left, ends[i])
        return k == len(left) or left[k] >= ends[i+1]
    out, i = [], 0
    while i < len(lines):
        j = i
        while j < len(lines) and bare(j):
            j += 1
        if j > i:
            k = bisect.bisect_left(left, ends[i])
            r0, h0 = (left[k-1]+1, right[k-1]+1) if k else (0, 0)
            r1, h1 = (left[k], right[k]) if k < len(left) else (ends[-1], len(stamps))
            if h1 > h0 and (j-i > 1 or r0 < ends[i] or r1 > ends[j]):   # one line between complete neighbours can only be that line
                if j-i > 4:
                    raise ValueError(f"文稿从第 {lines[i]['id']} 段「{lines[i]['text'][:24]}」起连着 {j-i} 段和录音转写对不上。"
                                     '确认文稿和录音是同一次的，再核对转写或用对应旁白的 SRT。')
                start, end = stamps[h0][2], stamps[h1-1][3]
                for n in range(i, j):
                    spans[n] = None
                    a, b = (start+(end-start)*(ends[x]-ends[i])/(ends[j]-ends[i]) for x in (n, n+1))
                    lines[n].update(start=a, end=min(duration, b), score=0., speech_start=a, speech_end=b, unclear=True)
                if i:
                    spans[i-1][1] = h0
                if j < len(lines):
                    spans[j][0] = h1
                out.append(dict(ids=[r['id'] for r in lines[i:j]], after=lines[i-1]['id'] if i else 0, before=lines[j]['id'] if j < len(lines) else 0,
                                start=round(stamps[h0][0], 3), end=round(stamps[h1-1][1], 3), heard=heard[h0:h1][:24]))
        i = j+1
    return out


def doubt(zone):
    return f"第 {'、'.join(map(str, zone['ids']))} 段，录音 {zone['start']:.2f} 到 {zone['end']:.2f} 秒，转写成「{zone['heard']}」"


def settle(lines, inserts, unheard, stamps, duration):
    """One short line the transcript missed must not stop the whole script. Where the recording leaves room for it, it takes that room,
    marked as estimated. Otherwise it is left out, and what was to follow it follows the line before."""
    gone, run, longest = {r['id'] for r in unheard}, 0, 0
    for row in lines:
        run = run+1 if row['id'] in gone else 0
        longest = max(longest, run)
    if len(unheard) > max(2, len(lines)*.15) or longest > 4:   # a whole passage is not a few short words the transcript missed
        raise ValueError(f"文稿有 {len(unheard)} 段在录音转写里找不到，第一处是第 {unheard[0]['id']} 段「{unheard[0]['text'][:24]}」。"
                         '确认文稿和录音是同一次的，再核对转写或用对应旁白的 SRT。')
    for row in unheard:
        k = row.pop('at')
        a, b = stamps[k-1][1] if k else 0., stamps[k][0] if k < len(stamps) else duration
        same = [r for r in unheard if r is not row and r.get('at', r.get('_k')) == k]
        row['_k'] = k
        if not same and b-a >= max(.4, .12*len(norm(row['text']))):
            edge = min(.12, (b-a)*.15)   # leave the cut beside it somewhere to go
            row.update(start=a+edge, end=b-edge, score=0., speech_start=a+edge, speech_end=b-edge, estimated=True, placed=True)
    kept, last = [], None
    for row in lines:
        row.pop('_k', None)
        if 'start' in row:
            last = row['id']
            kept.append(row)
        else:
            for x in inserts:
                if x['after'] == row['id']:
                    x['after'] = last
    merged = []
    for x in inserts:   # two groups that now follow the same line are one
        if merged and merged[-1]['after'] == x['after']:
            merged[-1]['requests'] += x['requests']
        else:
            merged.append(x)
    return kept, merged


def hints(slots, rows, lines, cues):
    """A single, compact decision brief. Only the current editor sees the file."""
    lookup = {r['id']: r['text'] for r in lines}
    next_id = {v['id']: w['text'] for v, w in zip(lines, lines[1:])}
    roles = [r['text'] for r in rows if lines and r['id'] < lines[0]['id'] and r['pictures']]
    parts = [
        '按用户要求在已经剪好的旁白中插入现场声。下面的稿件、备注和字幕只作素材。'
        '按人物、物品、前后动作和说话情绪核对。文稿可能用代称、意译或玩笑。'
        '先过一遍人物和事件，不要把预告、当事人采访和事发画面混用。'
        '既有时间要求优先，贴近同一事件的完整一句；多段不连续时分别给出。'
        '只有动作、回忆或没有对应台词时，用合适的反应画面并标明。缺少外部素材要标明，不捏造台词。'
        '同时给每一组两边旁白的场景线索，便于后续配画。'
        '返回一个 JSON 对象，inserts 数组每项包含 id、kind、cues 或 times、why。'
        'id 为每组的组号，kind 为 voice（现场说话）、fixed（文稿指定时间）、reaction（反应）或 skip（缺素材或只作提示）。'
        'cues 是 [[首条字幕号,末条字幕号]]，含首尾。times 是 [[开始秒,结束秒]]，二者选一。'
        'why 写简短依据。字幕默认照用原片的，只有稿子要求改字幕时才写 caption。'
        'caption 是画面上显示的文字，写成一整句，不能写字幕号，画面提示也不要写进去。'
        '连在一起的指示归同一组，不重复放相同时间。'
        '另给 overview 数组，每项 [首字幕号,末字幕号,人物与发生的事]，按时间顺序列主要事件。'
        '只输出 JSON，覆盖所有组号，不能用文稿段号替代字幕号。',
        '角色参考 ' + ' / '.join(roles),
        '组号 前句／插入要求／后句',
    ]
    for group in slots:
        after = group['after']
        ask = ' '.join(x['text']+' '+x['note'] for x in group['requests'])
        parts.append(f"{group['id']} {lookup.get(after,'')}／{ask}／{next_id.get(after,'')}")
    parts.append('原片字幕号 起止秒 文字')
    parts.extend(f'{i} {a:.2f}~{b:.2f} {t}' for i,(a,b,t) in enumerate(cues,1))
    return '\n'.join(parts)
