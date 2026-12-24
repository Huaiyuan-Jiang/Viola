"""cut said：时间线上某几秒说了什么（成片的那几秒，按句）。只读，不改时间线。

只算成片里真听得到的：关了声音的、剪掉了的不算。转写过的用逐词时间换到时间线秒数（和 cut words 同一套逐词表），有声音却没转写过的那一段才用字幕轨。
给 anim 的要点卡片用（anim 的 plugin.json hands：anim_said），成员自己也能直接问：

    cut said 集名 --from 3 --to 8          回话里按句列出来
    cut said 集名 动画/请求.json             请求文件（只认 动画/ 下的）里写 {"from": 3, "to": 8}，结果写回同一个文件

写回的样子：{"from": 3.0, "to": 8.0, "source": "口播"|"字幕"|"口播和字幕", "sentences": [{"start": 秒, "end": 秒, "text": "…", "share": 1, "head": true}]}，见 sentences。
一个词的中点落在这几秒里才算（擦边的半个词不算），句子照转写里的句号分。字和秒数都是整句的，前后各多带一句：改没改口、是不是半句话，看原话的人自己定。"""
import json
import math
import os
import re
from bisect import bisect_left
from pathlib import Path

from .main import Bad

LATIN = re.compile(r'[A-Za-z0-9]')
END = '。.！!？?…'
MOST = 120.0   # 一次最多问这么长（秒）
GAP = 0.15     # 两条字幕之间空得比这多，没句末标点也算两句
SHORT = 20.0   # 一句字幕最长这么多秒，再长多半是整集没标点连成的一句
AROUND = 4.0   # 摆字幕原样时，前后多带这么多秒
BESIDE = '那几秒字幕轨上原样写着'
UNDER = '画面里的人也在说'
SOON = 2.0     # 同一段录音切开的两截，隔得不到这么多秒才算接着说
USAGE = 'cut said 集名 --from 秒 --to 秒 | cut said 集名 请求.json'
EXAMPLE = 'cut said 第1集 --from 3 --to 8.5'
HOW = ('时间线上某几秒说了什么（said）：照口播的逐词时间（没转写过照字幕轨）把成片那几秒里说的话按句列出来，只读不改。'
       '做要点卡片、金句卡时照着它填字，不用自己听、不用自己抄；anim 的 --says 集名@起-止 就是用它。')


def letters(x):
    return re.sub(r'[\W_]', '', x).lower()   # 只比字：标点、空格不算


def figures(x):
    """话里的数字，带着小数点、冒号、负号、百分号：3.5 和 35 只比字是一样的，意思差十倍。"""
    return set(re.findall(r'-?\d+(?:[.:：]\d+)*[%％℃]?', x))


def joined(words):
    """一串词拼成一句：中文直接接，两个都是英文、数字的词中间留空格。"""
    out = ''
    for w in words:
        w = str(w).strip()
        if not w:
            continue
        out += (' ' if out and LATIN.match(out[-1]) and LATIN.match(w[0]) else '') + w
    return out


def number(text, what):
    try:
        v = float(str(text).strip().rstrip('sS秒'))
    except (TypeError, ValueError):
        raise Bad(f'{what} 写秒数，比如 3 或 8.5。') from None
    if not math.isfinite(v) or v < 0:
        raise Bad(f'{what} 写 0 或更大的秒数。')
    return v


def sentences(units, start, end):
    """start 到 end 秒里的话，按句，前后各多带一句：[{start, end, text, share, head}]，字和秒数都是整句的。units 是 [(起, 止, 字, 句的记号)]，记号相同的算一句。
    share 是这一句有几成落在这几秒里：1 是整句都在，0 是前一句、后一句。head 是句子开头在不在这几秒里。只照字幕、没有录音可对的另带 by。"""
    every = {}
    for a, b, w, k in units:
        every.setdefault(k, []).append((a, b, w))
    out = []
    for k, ws in sorted(every.items(), key=lambda x: min(x[1])):
        ws.sort()
        here = [start <= (a + b) / 2 <= end for a, b, _ in ws]   # 擦边的不算：问 11 到 13 秒，10.5 到 11.1 秒那个词是上一句的
        text, part = joined(w for _, _, w in ws), joined(w for ok, (_, _, w) in zip(here, ws) if ok)
        if text:
            out.append(dict(start=round(ws[0][0], 3), end=round(max(b for _, b, _ in ws), 3), text=text, share=round(len(part) / len(text), 4), head=here[0],
                            **({'by': '字幕'} if isinstance(k, tuple) and k[0] == '字幕' else {})))
    on = [i for i, x in enumerate(out) if x['share']]
    return out[max(0, on[0] - 1):on[-1] + 2] if on else []


def voices(t):
    """这条音频轨是不是人声：[(片段, 几成把握)]，不是就回空。轨名写着口播、旁白这些，或者 voice_guard.role 照轨名、照文件名认得出（采访、台词、录音）；「无人声」「去人声」「原声带」不算写着人声。
    轨上有一段认得出，整条都算。没转写过的那几段看把握：2 轨名认得出，或者文件名写着口播、旁白；1 只有文件名写着采访、台词、录音、原声；0 看不出；None 轨名或文件名写着是音乐、音效。"""
    from . import voice_guard
    from .ops import VOICE
    plain = lambda x: re.sub(r'[无去没]有?人声|人声(?:消除|去除)|原声[带碟](?![一-鿿])', '', str(x or ''))   # noqa: E731
    name, out, talk = plain(t.get('name')), [], False
    by_track = voice_guard.role(dict(t, name=name), {})
    for c in t.get('clips') or []:
        if not isinstance(c, dict) or not c.get('media'):
            continue
        by_file = voice_guard.role(dict(t, name=plain(Path(c['media']).stem)), {})   # 把文件名当轨名认：采访、台词、录音、原声都算
        sure = VOICE.search(name) or voice_guard.role(dict(t, name=name), dict(c, media=plain(c['media']))) == 'voice'
        talk = talk or bool(sure) or by_file == 'voice'
        out.append((c, 2 if sure else None if by_track is None or by_file is None else int(by_file == 'voice')))
    return out if talk else []


def voice(work, doc):
    """成片里真听得到的话：(逐词 [(起, 止, 词, 句的记号)], 听得到、没转写过的 [(起, 止, 素材, 是人声的把握)], 人声轨放着的时候画面里也有的声音 [(起, 止, 素材，转写过的写空)], 画面里和人声轨撞上、没当成一句的那几句 [[(起, 止, 词), …]])。
    按出片的声音算：静音轨、隐藏的片段、音量 0、关键帧压到 0 的那几秒都听不到，不算。
    几条人声轨同时有话，都照实列。人声轨之外，画面自己的原声也听得到：转写过、没有一个词和人声轨撞上的整句照样算；没转写过、人声轨又没在放的，只用来认那几秒的字幕；人声轨放着的时候也可能是画面里的人在说（抢着答、插在旁白停顿里），那里的字幕只摆出来，不当成一句。
    同一段录音切成几截接着放，还是同一句；倒回去再放一次、换了一段录音，就是另一句（两段录音的第 1 句不会拼成一句）。"""
    from . import voice_guard
    from .ops import WORD_EDGE, word_table
    own, film = [], []
    for t in doc['tracks']:
        if not isinstance(t, dict) or t.get('kind') not in ('audio', 'video'):
            continue
        clips = voices(t) if t['kind'] == 'audio' else [(c, 0) for c in t.get('clips') or [] if isinstance(c, dict) and c.get('media')]
        for c, level in sorted((x for x in clips if not x[0].get('reverse')), key=lambda x: float(x[0]['start'])):
            try:
                heard_in = list(voice_guard.intervals(doc, t, c))
            except (TypeError, ValueError, KeyError, IndexError):
                heard_in = []
            if heard_in:
                (own if t['kind'] == 'audio' else film).append((t, c, heard_in, level))
    clips = [x[1] for x in own + film]
    try:
        table = word_table(work, clips)[0] if clips else {}
    except (Bad, OSError, ValueError):
        table = {}
    bare, over, seen, chain, last, spoken = [], [], [], 0, {}, {}   # over：人声轨上有声音的时间；seen：转写过的画面有声音的时间
    for t, c, heard_in, level in own + film:   # 没转写过的：2 压掉画面里同时说的话；1 只认那几秒的字幕，不压；0 人声轨没在放时才认；None 不认
        rows = table.get(c['media'].replace('\\', '/'))
        over += heard_in if level == 2 or rows is not None and t['kind'] == 'audio' else []
        if rows is None:
            bare += [(a, b, c['media'], level) for a, b in heard_in if level is not None]
            continue
        seen += heard_in if t['kind'] == 'video' else []
        a0, a1 = float(c['start']), float(c['start']) + float(c['duration'])
        s0, speed = float(c.get('in') or 0), float(c.get('speed') or 1)
        s1 = s0 + (a1 - a0) * speed
        was = last.get(id(t))
        if not (was and was[0] == c['media'] and s0 >= was[1] - 0.05 and a0 - was[2] <= SOON):
            chain += 1
        last[id(t)] = (c['media'], s1, a1)
        for n, (k, x, y, w) in enumerate(rows):
            if y <= s0 + WORD_EDGE or x >= s1 - WORD_EDGE:
                continue
            a, b = a0 + (max(x, s0) - s0) / speed, a0 + (min(y, s1) - s0) / speed
            if not any(p <= (a + b) / 2 <= q for p, q in heard_in):
                continue
            line = spoken.setdefault((t['kind'] == 'audio', chain, k), {})
            line[n] = (min(a, line[n][0]), max(b, line[n][1]), w) if n in line else (a, b, w)   # 刀切在一个词中间：接着放出来还是一个词
    loud = [x[:2] for (own_, _, _), line in spoken.items() if own_ for x in line.values()] + [(a, b) for a, b, _, level in bare if level == 2]   # 没转写过的不知道哪里有词，整段算
    words, hidden, under = [], [], []
    for (own_, n, k), line in spoken.items():
        a, b = min(x[0] for x in line.values()), max(x[1] for x in line.values())
        near = [] if own_ else [(x, y) for x, y in loud if min(b, y) - max(a, x) > 0.05]
        if any(min(q, y) - max(p, x) > 0.05 for p, q, _ in line.values() for x, y in near):
            under.append([line[i] for i in sorted(line)])   # 画面里这句话有词和人声轨撞上了：听不清是哪句，不当成一句，只摆出来。插在它停顿里的不算撞
            hidden += [(x, y, '') for x, y, _ in line.values()]   # 这一整句底下和它对不上的字幕也摆：转写会听错，字幕可能是人改对的
            continue
        words += [(x, y, w, (n, k)) for x, y, w in line.values()]
    busy = []   # 并成不重叠的几段
    for a, b in sorted(over):
        if busy and a <= busy[-1][1]:
            busy[-1] = (busy[-1][0], max(b, busy[-1][1]))
        else:
            busy.append((a, b))
    clear = []
    for p, q, m, level in bare:
        part = [(p, q)] if level else list(voice_guard.minus([(p, q)], busy))
        clear += [(a, b, m, level) for a, b in part]
        hidden += [(a, b, m) for a, b in voice_guard.minus([(p, q)], part)]
    wide = [(a - 0.5, b + 0.5) for a, b in busy]   # 和人声轨叠着的地方转写容易听漏、听错：转写过的画面，前后半秒以内也算有人在说，对不上的字幕才摆得出来
    for p, q in seen:
        hidden += [(a, b, '') for a, b in voice_guard.minus([(p, q)], list(voice_guard.minus([(p, q)], wide)))]
    return words, clear, hidden, under


def captions(doc):
    """字幕轨上的字：[(起, 止, 字, 第几句)]。只看一条字幕轨：没隐藏、没静音、不是 cut bilingual 的第二行；有几条时取最上面那条。
    一条字幕里的换行去掉；相邻几条中间没有句末标点的并成一句。"""
    from .bilingual_subs import SECOND
    from .ops import SUB_TRACK
    track = next((t for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') == 'text' and not t.get('hidden') and not t.get('muted')
                  and t.get('name') != SECOND and SUB_TRACK.search(str(t.get('name') or ''))
                  and any(isinstance(c, dict) and str(c.get('text') or '').strip() and not c.get('hidden') for c in t.get('clips') or [])), None)
    if track is None:
        return []
    cues = sorted((float(c['start']), float(c['start']) + float(c['duration']), joined(str(c['text']).split('\n')))
                  for c in track['clips'] if isinstance(c, dict) and str(c.get('text') or '').strip() and not c.get('hidden'))
    out, k = [], 1
    for a, b, w in cues:
        out.append((a, b, w, k))
        if out[:-1] and out[-2][3] == k and a - out[-2][1] > GAP:   # 没句末标点、但和上一条隔开了：另起一句（短视频字幕常不带句号）
            k += 1
            out[-1] = (a, b, w, k)
        k += bool(re.search(f'[{END}]$', w.strip()))
    return out


def spelled(cues, words):
    """哪几条字幕就是转写过的那几句自己的：从一句开头起，连着几条和连着几句一字不差（标点、空格不算），开头也对得上（差不到 0.35 秒，短句不到它的一半）。
    回 (那几条的序号, 字一样、开头差得多一点的那几条)：后一种可能是字幕没对准，也可能是另一个人前后脚说了同样的短话，照说不清的办。
    一句只认一次：照着问话重复一遍的回答，不会也当成问话的字幕。改过字的认不出，照说不清的办。"""
    by = {}
    for x, y, w, k in words:
        was = by.get(k, (x, y, ''))
        by[k] = (was[0], max(was[1], y), was[2] + letters(w))
    lines, texts = sorted(x for x in by.values() if x[2]), [letters(x[2]) for x in cues]
    starts, mine, alike, used, i = [x[0] for x in lines], set(), set(), set(), 0
    while i < len(cues):
        far = lambda n: abs(starts[n] - cues[i][0])   # noqa: E731
        for n in sorted(range(bisect_left(starts, cues[i][0] - 0.5), bisect_left(starts, cues[i][0] + 0.5)), key=far):
            j, m, ours, theirs = i, n, '', ''
            while (not ours or ours != theirs) and (ours.startswith(theirs) or theirs.startswith(ours)):
                if len(ours) <= len(theirs) and j < len(cues):
                    ours, j = ours + texts[j], j + 1
                elif len(ours) > len(theirs) and m < len(lines) and m not in used:
                    theirs, m = theirs + lines[m][2], m + 1
                else:
                    break
            if ours and ours == theirs:
                sure = far(n) <= min(0.35, (lines[n][1] - starts[n]) / 2)
                (mine if sure else alike).update(range(i, j))
                used.update(range(n, m) if sure else ())
                i = j - 1
                break
        i += 1
    return mine, alike


def subtitles(doc, words, bare, hidden, under, start, end):
    """没转写过的声音底下的字幕：(当成一句列的 [(起, 止, 字, 句的记号)], 说不清是谁说的、没列的, 问的那几秒里全部的)，后两样是照字幕轨原样摆出来的字。
    和转写一字不差的是转写过的那个人自己的，不管（见 spelled）；和 under 那几句一字不差的，另有 covered 摆转写，不摆两遍。剩下的软件认不出是谁说的，只看那条字幕的时间里有没有转写过的词在说。
    前一条没有句末标点、隔得不到 2 秒的，算接着说：每条都不到四分之一时间有词、底下都有没转写过的声音，才列；有一条说不清，几条都不列，免得只剩半句、意思反过来。
    问的那几秒没有转写过的词时放宽：就一条的都列，几条的每条不到六成。摆出来也是摆整句，不只摆碰到那几秒的那条。"""
    words, talks, units, unsure, every = sorted(words), [], [], [], []
    starts, quiet = [x[0] for x in words], not any(start <= (x + y) / 2 <= end for x, y, *_ in words)
    length = lambda spans, a, b: sum(max(0.0, min(b, y) - max(a, x)) for x, y, *_ in spans)   # noqa: E731
    cues = captions(doc) if bare or hidden else []
    (mine, alike), passed = spelled(cues, words), 0
    theirs = spelled(cues, [(x, y, w, n) for n, line in enumerate(under) for x, y, w in line])[0]
    heard_figures = set().union(*(figures(joined(x[2] for x in line)) for line in under))
    theirs = {i for i in theirs if figures(cues[i][2]) <= heard_figures}   # 只差小数点、百分号、负号的，不算一字不差：摆人改对的那条字幕
    for i, (a, b, w, k) in enumerate(cues):
        if i in mine:
            passed += 1
            continue
        sound, said = length(bare, a, b), length(words[bisect_left(starts, a - 20):bisect_left(starts, b)], a, b) / max(b - a, 1e-6)
        said = math.inf if i in alike else said
        touched = sound + length(hidden, a, b) >= min(0.15, (b - a) * 0.25)   # 底下多少有点没转写过的声音
        if not talks or re.search(f'[{END}]$', talks[-1][-1][2].strip()) or a - talks[-1][-1][1] > SOON:
            talks.append([])
        talks[-1].append((a, b, w, (k, passed), said, sound >= (b - a) * 0.5, touched, i))
    for n, talk in enumerate(talks):
        most = 0.25 if not quiet or talk[-1][1] - talk[0][0] > SHORT else 0.6 if len(talk) > 1 else math.inf
        good = all(x[5] and x[4] < most for x in talk)
        units += [(a, b, w, ('字幕', n, k)) for a, b, w, k, *_ in talk] if good else []
        if any(x[6] and x[0] < end and x[1] > start for x in talk) and any(x[7] not in theirs for x in talk):   # 整段都和 covered 摆的转写一字不差才不摆：后一半可能是听错、听漏的
            whole = cues[talk[0][7]:talk[-1][7] + 1]   # 夹在中间的一起摆，不抽掉
            shown = [x for x in whole if x[0] < end + AROUND and x[1] > start - AROUND]   # 整集没标点的只摆前后几秒，还有就写省略号
            text = '…' * (shown[0] is not whole[0]) + ''.join(f'「{x[2]}」' for x in shown) + '…' * (shown[-1] is not whole[-1])
            every.append(text)
            unsure += [] if good else [text]
    return units, ''.join(unsure), ''.join(every)


def covered(under, listed, start, end):
    """问的那几秒里，画面里和人声轨撞上、没列的那几句转写，原样摆出来的字。listed 是列得出来的词。
    只有一种不摆：话筒和相机录了同一句，已经列过了。要四个字以上、整句一字不差、头和尾都差不到 0.15 秒才算；照着问话的字抢着答的、一句里多出几个字的，都摆。"""
    by, shown = {}, {}
    for x, y, w, k in listed if under else ():
        was = by.get(k, (x, y, '', False))
        by[k] = (min(was[0], x), max(was[1], y), was[2] + letters(w), was[3] or start <= (x + y) / 2 <= end)
    said = sorted(x for x in by.values() if x[3])   # 问的那几秒里真列出来的
    for line in under:
        a, b, text = min(x[0] for x in line), max(x[1] for x in line), joined(x[2] for x in line)
        bare = letters(text)
        if not bare or min(b, end) - max(a, start) <= 0.05:   # 只剩一点尾音在问的那几秒里也摆：抢着答的短话，问话停了就说得差不多了
            continue
        near = [x for x in said if x[0] > a - 0.15 and x[1] < b + 0.15]
        if len(bare) > 3 and near and near[0][0] < a + 0.15 and max(x[1] for x in near) > b - 0.15 and ''.join(x[2] for x in near) == bare:
            continue
        if not any(old == bare and abs(x - a) < 0.15 and abs(y - b) < 0.15 for x, y, old in shown):   # 两台相机录了同一句的，摆一遍就够
            shown[a, b, bare] = f'「{text}」'
    return ''.join(shown.values())


def heard(work, doc, start, end):
    """那几秒成片里真听得到的话，前后各多带一句 (句子, 照口播还是字幕)。字幕只在一种地方用：那里有声音、可那段录音没转写过。
    没有声音的空当、转写过却一个字没说的地方，留着的旧字幕不算：那句话成片里已经听不到了。"""
    words, bare, hidden, under = voice(work, doc)
    lines, unsure, every = subtitles(doc, words, bare, hidden, under, start, end)
    found = sentences(words + lines, start, end)
    beside, also = unsure if found else every, covered(under, words + lines, start, end)
    names = '、'.join(dict.fromkeys(m for a, b, m, *_ in bare + hidden if m and min(b, end) > max(a, start)))
    lo = found[0]['start'] if found and not found[0]['share'] else 0.0   # 前一句、后一句和这几秒之间要是夹着没转写过的口播，也说出来
    hi = found[-1]['end'] if found and not found[-1]['share'] else math.inf
    unread = '、'.join(dict.fromkeys(m for a, b, m, firm in bare if firm and min(b, hi if found else end) - max(a, lo if found else start) > 0.3))
    if unread and not found and not beside and not also:
        raise Bad(f'这几秒的口播是 {unread}，还没转写过，字幕里也没有它说的话。先 material 转写这段录音（或先放字幕），再问。')
    by = {bool(x.get('by')) for x in found if x['share']}
    return found, (('口播和字幕' if len(by) > 1 else '字幕' if True in by else '口播') + (f'，{unread} 没转写过' if unread else '')
                   + (f'，{BESIDE}{beside}，分不清是谁说的，没填，是漏掉的话就自己写上' + (f'，或者先转写 {names} 再问' if names else '') if beside else '')
                   + (f'，{UNDER}{also}，和口播叠着，没填，是漏掉的话就自己写上' + (f'，或者先转写 {names} 再问' if names else '') if also else ''))


def rows(found):
    """原话一句一行：- 第几到第几秒：原话（说明）。"""
    on = [i for i, x in enumerate(found) if x['share']]
    out = []
    for i, x in enumerate(found):
        tags = ['前一句' if i < on[0] else '后一句' if i > on[-1] else '' if x['share'] == 1 else '只有一部分在这几秒里', '只有字幕，没核实真说了' if x.get('by') else '']
        tag = '，'.join(t for t in tags if t)
        out.append(f'- 第 {round(x["start"], 2):g} 到 {round(x["end"], 2):g} 秒：{x["text"]}' + (f'（{tag}）' if tag else ''))
    return '\n'.join(out)


def command(work, me, argv):
    from .ops import episode, load_doc
    args = list(argv)
    if not args or args[0].startswith('-'):
        raise Bad(f'写法：{USAGE}。例：{EXAMPLE}')
    name, args = args[0], args[1:]
    file, start, end = None, None, None
    while args:
        x = args.pop(0)
        if x in ('--from', '--to') and args:
            v = number(args.pop(0), x)
            start, end = (v, end) if x == '--from' else (start, v)
        elif not x.startswith('-') and file is None:
            file = x
        else:
            raise Bad(f'看不懂 {x}。写法：{USAGE}')
    request = None
    if file is not None:
        from .ops import project_entry
        path = (Path(work) / file).resolve()
        home = (Path(work) / '动画').resolve()
        if Path(file).is_absolute() or not path.is_relative_to(home) or path.suffix.lower() != '.json' or not path.is_file():
            raise Bad(f'请求文件要写 动画/ 下的 .json（anim --says 自己放的那种），相对项目写：{file}。自己问就写 {EXAMPLE}。')
        path = project_entry(work, file)   # 逐层看过不是链接、不是目录联接：「动画」指到项目外面的，不往里写
        try:
            request = json.loads(path.read_text(encoding='utf-8-sig'))
            start, end = number(request.get('from'), 'from'), number(request.get('to'), 'to')
        except (ValueError, AttributeError, OSError):
            raise Bad(f'{file} 里要写 {{"from": 秒, "to": 秒}}。') from None
    if start is None or end is None:
        raise Bad(f'要写从第几秒到第几秒：{EXAMPLE}')
    if end <= start:
        raise Bad(f'--to（{end:g}）要比 --from（{start:g}）大。')
    if end - start > MOST:
        raise Bad(f'一次最多问 {MOST:g} 秒，分几段问。')
    title, rel, doc_path = episode(work, name)
    found, source = heard(work, load_doc(doc_path, rel), start, end)
    if file is not None:
        out = dict(request, **{'from': start, 'to': end, 'source': source, 'sentences': found})
        if request.get('words') is True:   # anim 的数字卡要知道哪一刻说到那个数
            out['words'] = [[x, y, w] for x, y, w, *_ in voice(work, load_doc(doc_path, rel))[0] if y > start and x < end]
        if request.get('faces') is True:   # 竖屏的字卡要知道那几秒脸在哪，好让开
            from .ops import faces_between
            try:
                out['faces'] = faces_between(work, load_doc(doc_path, rel), start, end)
            except (Bad, OSError, ValueError, KeyError, TypeError):
                out['faces'] = None
        tmp = path.with_name(f'{path.name}.{os.getpid()}.写')
        try:
            tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
            tmp.replace(path)
        except OSError as error:
            tmp.unlink(missing_ok=True)
            raise Bad(f'结果写不回 {file}（{type(error).__name__}），再问一次。') from None
    if not found and (BESIDE in source or UNDER in source):
        return f'{title} 的 {start:g} 到 {end:g} 秒没有能直接填的原话（照{source}）。', 1
    if not found:
        return f'{title} 的 {start:g} 到 {end:g} 秒没有人说话（照{source}；口播没转写过、也没有字幕的话，先 material 转写口播录音；说话的声音放在别的音频轨上，就把那条轨改名叫口播）。', 1
    return f'{title} 的 {start:g} 到 {end:g} 秒说了 {sum(x["share"] > 0 for x in found)} 句（照{source}），前后各多列一句：\n{rows(found)}', 0


def card_note(work, doc, name, track, clip):
    """cut text 放了一张字卡（不是字幕）：那几秒有人说话，就把原话列给成员，自己和卡上的字对。没人说话、算不出来都回空。"""
    from .ops import SUB_TRACK, quoted
    if SUB_TRACK.search(str(track.get('name') or '')) or not str(clip.get('text') or '').strip():
        return ''
    a, b = float(clip['start']), float(clip['start']) + float(clip['duration'])
    try:
        found, source = heard(work, doc, a, b)
    except (Bad, OSError, ValueError, KeyError, TypeError):
        return ''
    if not found:
        return f'\n这几秒没有能直接列的原话（照{source}）。' if BESIDE in source or UNDER in source else ''
    kind = '金句' if sum(x['share'] > 0 for x in found) < 2 else '要点 --title 要点'   # 那几秒只说了一句：要点卡凑不出 2 条，给金句卡。标题写「要点」，不让动画名上画面
    # --overlay 叠在实拍上；动画名带片段编号，不同的卡、不同的集不会撞进同一个动画
    return (f'\n这几秒{"字幕上写的" if source.startswith("字幕") else "讲的原话"}（照{source}），前后各多列一句：\n{rows(found)}\n{clip["id"]} 要是要点卡，可以换成照讲话出字、带弹出动画的：'
            f'anim make {quoted(card_name(name, clip["id"]))} {kind} --says {quoted(name + "@" + format(a, "g") + "-" + format(b, "g"))} --overlay --place 下（叠在实拍下半部分），'
            f'放好以后 cut rm {quoted(name)} {clip["id"]} 删掉这张。')


def card_name(episode, cid):
    """照讲话出卡时给的动画名：集名加片段编号，动画名只认 40 个字以内、不带空格和路径符号的。"""
    raw = re.sub(r'[\/:*?"<>|\s.]+', '_', f'要点卡_{episode}_{cid}').strip('_')
    return raw if len(raw) <= 40 else raw[:39 - min(len(str(cid)), 30)].rstrip('_') + '_' + str(cid)[-30:]   # 集名太长时截集名，片段编号留全：不然几张卡会撞进同一个动画
