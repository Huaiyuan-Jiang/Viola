"""交片前：字幕上写着、录音里却被剪掉的字；说错了当场改口，留下的是说错那遍。

照出片快照（时间线）和口播的逐词表算，只认两种说得准的：
- 一句话在刀口处断了，断掉的那几个字原录音里紧接着就是，字幕上又写着：观众看得到、听不到。字幕改过错字、写得比说的短，都不管；
  断掉的不到 SHORT 秒（转写的时间本来就会差一点）、只断了语气词、那里另有没转写过的声音接着（可能是补录），都不说。
- 录音里说完一句，紧接着说「不对」「不是」，再把同一句换掉几个字重说；时间线上放出来的是换掉以前的那几个字，后面那几句一个字没放。
  前一句是在问、在转述别人的话、举例子的，两句只差语气的，说「再来一遍」留备用的，都不算。
退回成员重看一次（core/desk/job.py 一件活只退一次），没改也交，软件照实告诉用户。认不准的不说。"""
import json
import re
from bisect import bisect_left
from difflib import SequenceMatcher

from . import delivery_facts, ops, slip_rows, under_voice, word_files
from .bilingual_subs import SECOND

HEARD, HEARD_S = 0.35, 0.15   # 一个词放出来这么多成、或者这么多秒，就算听得到（句尾的字，转写常把后面的停顿也算进它里面）
SHORT = 0.22      # 刀口外断掉的字不到这么多秒：转写的时间差一点就是这么多，听得见听不见说不准
NEXT_S = 1.5      # 同一句里两个词隔得比这久，后面的不算紧接着
MOST = 60         # 刀口外最多往后看几个词
NEAR = (1.0, 2.5)   # 看刀口外 1 秒、里 2.5 秒的字幕
JOIN = 0.5        # 补录的一小段和刀口叠着这么多秒以内，算从这里接上的
LONG_CUE = 20.0   # 一条字幕最长当它这么多秒
NEARLY = 0.6      # 挨着放的那一段里有这几个字的这么多成，就算听得到
SAME = (0.75, 0.5)   # 改口以后那句有这么多成的字和前一句依次对得上，才算同一句换了说法；后一个给说了「不对」「说错了」的、只重说「是加字幕」几个字的。光说「不是」又整句重说，多半是在加重语气
FRAGMENT = 0.8    # 改口那句最多有前一句这么长，才算只重说了那几个字
SHOWN = 5         # 一条成片写全怎么改的最多几处，再多的只写第几秒、哪几个字
TAIL = re.compile(r'[啊呀哦呢吧嘛啦哈嗯呃哎诶唉噢的了]+')   # 只少了这些，听不出差别
QUESTION = re.compile(r'[?？]\s*$|[吗么呢吧][。.，,！!…\s]*$|(\w)[不没]\1|有没有|还是|难道|你觉得|你以为|谁|什么|哪|怎么|多少|几[个点天次]')
OTHERS = re.compile(r'很多|不少|有些|有的|有人|别人|人家|新手|网上|他们|她们|你们|大家(?:都|总|常|以为|觉得|说)|都说|老说|总说|以为|一般人|所谓|听说|跟我说|告诉|写着'
                    r'|^(?!今|这|那|下|先|接|我(?:说|们|觉|认|也|是|要|想|今)|比如|例如|就是)\w{1,6}(?:说|觉得|认为)|以前|错误|反例|反面|比如你|写法|第.种')   # 在转述别人的话、举例子
WRONG = re.compile('不对|错|反|口误|更正')   # 真说了「说错了」的；只有「再来一遍」「重说」的是留备用
WHY = re.compile('因为|原因|问题|难')   # 「原因是甲。不是，原因是乙」：自问自答，不是说错
LEAD = re.compile(r'^(?:应该|应当|而|就)?是')
ABLE = re.compile('可以|[不没能]')
LOOSE = re.compile('真的|特别|非常|超级|整整|足足|完全|根本|简直|确实|其实|相当|一定|已经|可以|能够|[这那很太真挺好更最超极了啊呀的就是都也要会得才还又我你他她它们人个地说]')   # 只差在这些字上，是在加重语气、换个说法
DIGIT = re.compile(r'[0-9一二三四五六七八九十百千万两零]+')
NOT = re.compile(r'[不没]')
COUNT = '一二三四五六七八九十 0123456789'
MUSIC = re.compile('音乐|配乐|伴奏|背景乐|音效|转场|环境|氛围|bgm|music|sfx|sound', re.I)   # 轨名
TUNE = re.compile('音乐|配乐|伴奏|背景乐|bgm|music|sfx', re.I)   # 文件名：带「环境」「声音」的可能是补录


class Cut(str):
    """说得准的一处，带着是哪一种（kind）、成片第几秒到第几秒（at）、哪几个字（words）：没改时软件照它对用户说。src：哪段录音、从第几秒到第几秒没放。"""
    kind, at, words, src, brief = 'cutoff', (0.0, 0.0), '', ('', 0.0, 0.0), ''   # brief：只写第几秒、哪几个字的那半句


def letters(text):
    return slip_rows.plain(text)


def run(a, b):
    """a 的字有几个依次出现在 b 里。"""
    row = [0] * (len(b) + 1)
    for c in a:
        was = row[:]
        for k, d in enumerate(b):
            row[k + 1] = was[k] + 1 if c == d else max(was[k + 1], row[k])
    return row[-1]


def clear(c):
    """全透明的字幕，画面上看不见。透明度打了关键帧的，有一刻看得见就算看得见。"""
    keys = [k[1] for k in (c.get('keys') or {}).get('opacity') or [] if isinstance(k, (list, tuple)) and len(k) > 1 and type(k[1]) in (int, float)] if isinstance(c.get('keys'), dict) else []
    now = c.get('opacity')
    return max(keys) <= 0.02 if keys else type(now) in (int, float) and now <= 0.02


def cues(doc):
    """看得见的字幕：[(起, 止, 字)]，照时间排。双语的第二行不算。"""
    out = [(float(c['start']), float(c['start']) + float(c['duration']), letters(c['text'])) for t in doc['tracks']
           if isinstance(t, dict) and t.get('kind') == 'text' and not t.get('hidden') and not t.get('muted') and t.get('name') != SECOND and ops.SUB_TRACK.search(str(t.get('name') or ''))
           for c in t.get('clips') or [] if isinstance(c, dict) and str(c.get('text') or '').strip() and not c.get('hidden') and not clear(c)]
    return sorted(x for x in out if x[2])


def playing(doc):
    """时间线上听得到的片段：[(轨, 片段)]。"""
    return [(t, c) for t in doc['tracks'] if isinstance(t, dict) for c in t.get('clips') or [] if isinstance(c, dict) and c.get('media') and ops.audible(doc, t, c)]


def windows(doc, table, via):
    """时间线上听得到、转写过的每一段：[(素材, 从录音第几秒, 到第几秒, 放在成片第几秒, 速度, 片段编号, 在哪条轨)]。"""
    out = []
    for t, c in playing(doc):
        media = c['media'].replace('\\', '/')
        if media in table and not c.get('reverse'):
            a, speed = float(c.get('in', 0) or 0), float(c.get('speed', 1) or 1)
            out.append((via.get(media, media), a, a + float(c['duration']) * speed, float(c['start']), speed, c.get('id') or '', id(t)))
    return sorted(out, key=lambda x: (x[3], x[1]))


def unknown(doc, table):
    """听得到、没转写过、可能有人说话的片段：[(成片第几秒, 到第几秒, 是不是说话的轨)]。轨名、文件名像配乐音效的不算。"""
    out = []
    for t, c in playing(doc):
        name = str(t.get('name') or '')
        if c['media'].replace('\\', '/') not in table and not MUSIC.search(name) and not TUNE.search(re.split(r'[\\/]', c['media'])[-1]):
            out.append((float(c['start']), float(c['start']) + float(c['duration']), bool(under_voice.original(doc, t, c) or ops.VOICE.search(name))))
    return out


def patched(cutting, back, dark):
    """这一刀外面接着放的，是不是另一段没转写过的声音（补录的那几个字、另一台机器）。说话的轨上碰着就算；别的轨上的，刚好从这里开始（或在这里结束）才算，一路铺着的多半是配乐。"""
    lo, hi = (cutting - NEAR[0], cutting) if back else (cutting, cutting + NEAR[0])
    return any(a < hi and b > lo and (talk or (b <= cutting + JOIN if back else a >= cutting - JOIN)) for a, b, talk in dark)


class Tape:
    """一段录音：逐词表（照时间排），和时间线上放了它哪几截（并好的）。"""

    def __init__(self, rows, spans):
        self.rows = sorted(rows, key=lambda x: (x[1], x[2]))
        self.starts = [x[1] for x in self.rows]
        self.wins = []
        for a, b in sorted(spans):
            if self.wins and a <= self.wins[-1][1] + 1e-6:
                self.wins[-1][1] = max(self.wins[-1][1], b)
            else:
                self.wins.append([a, b])
        self.froms = [x[0] for x in self.wins]

    def played(self, a, b):
        """录音第 a 到 b 秒这个词放出来了没有。"""
        on = 0.0
        for x, y in self.wins[max(bisect_left(self.froms, a) - 1, 0):]:
            if x >= b:
                break
            on += max(min(b, y) - max(a, x), 0.0)
        return enough(on, a, b)


def enough(on, a, b):
    """第 a 到 b 秒这个词放出来 on 秒，够不够听出来。"""
    return on >= min(HEARD * max(b - a, 1e-6), HEARD_S)


def tidy(words):
    """几个词连成给人看的一截：英文词之间空格，两头的标点去掉。"""
    return re.sub(r'^\W+|\W+$', '', ops.join_words(words))


def carried(text, by, back):
    """挨着放的那一段（by）是不是正好在说这几个字：另一遍里接过来的，转写可能差一两个字，数字写法不同也算。两三个字的要字字都在、连着说，碰巧有一个字一样不算。"""
    a, b = DIGIT.sub('#', text), DIGIT.sub('#', by[-len(text) - 8:] if back else by[:len(text) + 8])
    if ops.CJK.search(a):   # 中文里夹的英文名，另一遍可能听写成中文：整个英文词只算一个字
        a, b = re.sub('[a-z]+', '@', a), re.sub('[a-z]+', '@', b)
    b = b[-len(a) - 4:] if back else b[:len(a) + 4]
    return a in b or len(a) > 2 and run(a, b) >= NEARLY * len(a)


def missing(tape, a, b, back, close, streams):
    """录音放了第 a 到 b 秒，刀口外（back：前面那一刀）紧接着、哪儿都没放、字幕却写着的那几个字：(字, 从录音第几秒, 到第几秒, 断在哪几个字旁边)，没有回 None。
    close 是刀口两边的几条字幕，streams 是每段录音在刀口外挨着放的话、和这几条字幕在的那几秒里放的话。"""
    rows, step, near = tape.rows, -1 if back else 1, ''.join(close)
    i = bisect_left(tape.starts, a) if back else bisect_left(tape.starts, b) - 1
    if back and i and enough(min(rows[i - 1][2], b) - a, *rows[i - 1][1:3]):   # 刀口切在一个词中间，剩下的够听
        i -= 1
    if not back and i >= 0 and not enough(b - max(rows[i][1], a), *rows[i][1:3]):
        i -= 1
    if not 0 <= i < len(rows) or rows[i][2] <= a or rows[i][1] >= b:
        return None
    gone, k = [], i + step
    while 0 <= k < len(rows) and len(gone) < MOST and rows[k][0] == rows[i][0] and not tape.played(rows[k][1], rows[k][2]):
        if (rows[k - step][1] - rows[k][2] if back else rows[k][1] - rows[k - step][2]) > NEXT_S:
            break
        gone.append(rows[k])
        k += step
    beside, k = [rows[i]], i - step   # 挨着刀口、放出来了的几个词
    while 0 <= k < len(rows) and len(beside) < 8 and rows[k][0] == rows[i][0] and a < rows[k][2] and rows[k][1] < b:
        beside.append(rows[k])
        k -= step
    left = [x[3] for x in sorted(beside, key=lambda x: x[1])]
    said = ''.join(map(letters, left))
    keep = said[:2] if back else said[-2:]   # 挨着刀口、说出来了的两个字：字幕上要连着
    for n in range(len(gone), 0, -1):
        some = sorted(gone[:n], key=lambda x: x[1])
        if (a - some[0][1] if back else some[-1][2] - b) < SHORT:
            return None
        text = ''.join(letters(w[3]) for w in some)
        whole = text + keep if back else keep + text
        if not text or len(text) < 2 and (len(keep) < 2 or not any(whole in w for w in close)) or whole not in near:   # 只有一个字的，要和旁边的字写在同一条字幕里
            continue
        if TAIL.fullmatch(text) or any(whole in around or carried(text, by, back) for by, around in streams):
            return None   # 挨着放的那一段正好就在说这几个字，或者这几条字幕写的是另一处说出来的话：听得到
        return tidy([w[3] for w in some]), some[0][1], some[-1][2], tidy(left)
    return None


def changed(before, after, wrong, brief=False):
    """改口后面那句把前一句的哪几个字换掉了：[前一句里被换掉的字]，不是换字重说的回 []。
    两句只差语气、只差虚字的不算；wrong（真说了「不对」「说错了」）时，只差能不能、有没有的也算，那时回整句。brief：改口只重说了「是加字幕」那几个字。"""
    if len(after) < 2 or after in before or len(after) > 2 and (after in COUNT or after[::-1] in COUNT):   # 三二一：在给自己倒数，不是改口
        return []
    if '你' in before and '我' in after and '你' not in after or '我' in before and '你' in after and '我' not in after:   # 两个人在对话
        return []
    a, b = LOOSE.sub('', before), LOOSE.sub('', after)
    if wrong and bool(NOT.search(before)) != bool(NOT.search(after)) and ABLE.sub('', a) == ABLE.sub('', b):
        return [before]
    if not b or b in a or a in b:
        return []
    if not wrong and (WHY.search(before) or NOT.search(before) and not NOT.search(after)):   # 自问自答；不是甲，是乙
        return []
    x, y = DIGIT.sub('#', before), DIGIT.sub('#', after)   # 三天改成五天：数字算对得上
    if run(y, x) < max(2, SAME[wrong or brief] * len(y)) and not (wrong and y == '#' and y in x and len(x) > 2):   # 一件要三百，不对，五百：光一个数也算；录口播前数三二一的不算
        return []
    if y in x:   # 只换了数字
        new = DIGIT.findall(after)
        return [d for d, n in zip(DIGIT.findall(before)[-len(new):], new) if d != n]
    steps = SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
    if steps[0][0] == 'replace':   # 改口多半不从头说起：前一句多出来的开头不算换掉，只看挨着的那几个字
        _, i, j, m, n = steps[0]
        steps[0] = ('replace', max(i, j - (n - m)), j, m, n)
    return [before[i:j] for tag, i, j, m, n in steps if tag == 'replace' and LOOSE.sub('', before[i:j]) and LOOSE.sub('', after[m:n])]


def first_heard(work):
    """用 material fix 改过字的录音，第一次改以前的转写：{素材: [(从第几秒, 词)]}。成员把说错的「字母」改成「字幕」，字对上了，放的声音还是说错那遍，要照它才看得出来。"""
    out = {}
    for manifest in word_files.manifests(work):
        try:
            source = json.loads(word_files.text(work, manifest))['source'].replace('\\', '/')
            out.pop(source, None)   # 照时间从旧到新：同名素材换过录音重转的，不照旧录音那份
            rows = json.loads(word_files.text(work, manifest.parent / '_job' / 'transcript.orig.json'))
            out[source] = sorted((float(w['s']), str(w['w'])) for r in rows for w in r.get('words') or [])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, ops.Bad):   # 没改过字的没有这一份
            continue
    return out


def slips(rows, tape, first=()):
    """说错了当场改口、放出来的是说错的那几个字、改过来的那几句一个字没放。first 是改字以前的转写（first_heard）：前一句当时听成别的字，后面「是加字幕」只重说了这几个字的，照改以前的算；
    改过来的那句整句重说的不照它，那多半只是转写听错过。
    [(放出来的那几个字, 中间那句, 后面改过来的, 前一句从录音第几秒, 到第几秒, 后面几句从第几秒, 到第几秒)]。"""
    clauses, out = slip_rows.clauses(rows), []
    for a, k, j, b in slip_rows.spots(clauses):
        between = ''.join(c[1] for c in clauses[k:j + 1])
        if b == j or not (WRONG.search(between) or '不是' in between):   # 「再来一遍」：留的备用，两遍都对
            continue
        before, after = clauses[k - 1], clauses[j + 1:b + 1]
        on = [x for x in before[2] if tape.played(*x[:2])]
        if not on or any(tape.played(x, y) for c in clauses[k:b + 1] for x, y, _ in c[2]):
            continue
        spoken = ''.join(str(w) for _, x, _, w in rows if before[2][0][0] <= x < clauses[k][2][0][0])   # 带着标点：问号留在里面
        if QUESTION.search(spoken) or OTHERS.search(spoken):
            continue
        was, heard, core = letters(before[1]), tidy([w for *_, w in on]), LEAD.sub('', letters(''.join(c[1] for c in after)))
        old = [(x, w) for x, w in first if before[2][0][0] - 0.01 <= x < before[2][-1][1]]
        then = letters(''.join(w for x, w in first if after[0][2][0][0] - 0.01 <= x < after[-1][2][-1][1]))
        erst = letters(''.join(w for _, w in old))
        # 前一句当时听成别的字、改口那句当时就听成现在这几个字的，才是说错；两句当时听错的是同一个词，只是转写听错，都不倒回去
        if core in was and len(core) <= FRAGMENT * len(was) and erst not in ('', was) and (set(core) - set(erst)) & set(then):
            was, heard = erst, tidy([w for x, w in old if any(a - 0.01 <= x < b for a, b, _ in on)])
        swapped = changed(was, core, bool(WRONG.search(between)), bool(LEAD.match(after[0][1])))
        if any(x in letters(heard) for x in swapped):   # 说错的那几个字真放出来了
            out.append((heard, between, '，'.join(tidy([w for *_, w in c[2]]) for c in after), on[0][0], on[-1][1], clauses[k][2][0][0], after[-1][2][-1][1]))
    return out


def short(text, most=24):
    return text if len(text) <= most else f'{text[:most // 2]}……{text[-most // 3:]}'


def said(work, doc, film):
    """说得准的每一处（Cut），没有就是 []。没转写过、素材读不出的这里不说；这一项自己出了错，记成没核。"""
    try:
        clips = [c for _, c in playing(doc)]
        if not clips:
            return []
        table, via, _ = ops.word_table(work, clips)
        orig = first_heard(work)
        placed, subs, dark, out, seen = windows(doc, table, via), cues(doc), unknown(doc, table), [], {}
        tapes = {m: Tape(table[m], [(a, b) for k, a, b, *_ in placed if k == m]) for m in dict.fromkeys(x[0] for x in placed)}
        talk = {}   # 每条轨上每段录音放出来的字，各在成片第几秒：同一段录音叠着放两份的，不能混成一串
        for media, a, b, at, speed, _, lane in placed:
            tape = tapes[media]
            talk.setdefault((lane, media), []).extend((at + (max(x, a) - a) / speed, letters(w)) for _, x, y, w in tape.rows[max(bisect_left(tape.starts, a) - 1, 0):bisect_left(tape.starts, b)] if enough(min(y, b) - max(x, a), x, y))
        lanes, talk = [k[0] for k in talk], [sorted(x) for x in talk.values()]
        times, begins = [[t for t, _ in x] for x in talk], [x for x, _, _ in subs]
        for media, a, b, at, speed, clip, lane in placed:
            end = at + (b - a) / speed
            for back, cutting in ((True, at), (False, end)):
                lo, hi = cutting - NEAR[not back], cutting + NEAR[back]
                close = [x for x in subs[bisect_left(begins, lo - LONG_CUE):bisect_left(begins, hi)] if x[1] > lo + (NEAR[0] + 0.1) * back]   # 头一刀：说话以前就收走了的字幕条，是单独放的字，不算
                if not close or patched(cutting, back, dark):
                    continue
                first, last, streams = close[0][0] - 0.5, max(x[1] for x in close) + 0.5, []
                for whose, words, when in zip(lanes, talk, times):
                    k = bisect_left(when, cutting - 0.02 if whose == lane else cutting + JOIN * (1 if back else -1))   # 别的轨接过来的，常和这一刀叠着零点一两秒（交叉淡化）
                    streams.append(tuple(''.join(w for _, w in x) for x in (words[max(k - 80, 0):k] if back else words[k:k + 80], words[bisect_left(when, first):bisect_left(when, last)])))
                got = missing(tapes[media], a, b, back, [w for *_, w in close], streams)
                if not got or abs(seen.get((media, round(got[1], 1)), -9) - cutting) < 1:   # 中间挖掉几个字，前一刀说过后一刀就不说；同一处坏了两次的两次都说
                    continue
                seen[media, round(got[1], 1)] = cutting
                text, x, y, left = got
                spot = tuple(round(v, 2) for v in ((at, min(end, at + 1.5)) if back else (max(at, end - 1.5), end)))
                brief = f'第 {ops.sec(round(spot[0], 1))} 到 {ops.sec(round(spot[1], 1))} 秒，字幕上写着「{text}」，录音里这几个字被剪掉了'
                one = Cut(f'{brief}（原录音第 {ops.sec(round(x, 2))} 到 {ops.sec(round(y, 2))} 秒），'
                          + (f'听到的从「{left}」开始' if back else f'听到「{left}」就断了')
                          + f'。把片段 {clip} 的{"开头往前" if back else "结尾往后"}放到原录音第 {ops.sec(round(x - 0.05 if back else y + 0.05, 2))} 秒，让话说完')
                one.kind, one.at, one.words, one.src, one.brief = 'cutoff', spot, short(text), (media, x, y), brief
                out.append(one)
        for media, tape in tapes.items():
            for wrong, no, right, x, y, start, to in slips(table[media], tape, orig.get(media) or ()):
                at, end = next(((t + (max(x, a) - a) / v, t + (min(y, b) - a) / v) for m, a, b, t, v, *_ in placed if m == media and min(y, b) - max(x, a) > 0.05), (0.0, 0.0))
                brief = f'第 {ops.sec(round(at, 1))} 到 {ops.sec(round(end, 1))} 秒放的是「{wrong}」，录音里紧接着说了「{no}」「{right}」'
                one = Cut(f'{brief}（到原录音第 {ops.sec(round(to, 2))} 秒），这几句没放。'
                          '是说错了当场改口的，就换成后面改过来的那遍，字幕照放出来的那遍写；是在说别的事，就不用动')
                one.kind, one.at, one.words, one.src, one.brief = 'slip', (at, end), short(wrong), (media, start, to), brief
                out.append(one)
        return sorted(out, key=lambda s: s.at)
    except ops.Bad:   # 素材不是项目里的普通文件：看不了，不是出错
        return []
    except Exception:   # noqa: BLE001  这一项自己算不完：照实记成没核
        delivery_facts.unavailable('cut_words_failed', f'{film} 字幕上的字有没有被剪掉没核，原因是核对程序无法完成这一项检查。')   # shown to the user word for word
        return []


def back_to_member(found, film):
    """退回成员的话：一条成片并成一条说，免得挤掉别的事；一处一行，各有各的号。没有就是 []。"""
    if not found:
        return []
    return [f'声音和字幕有 {len(found)} 处要看。' + ('放长以后字幕跟着重排，再出一版；本来就不要的字，就把字幕上的也去掉。' if any(s.kind == 'cutoff' for s in found) else '改了就再出一版。')
            + ('写得短的几处，改法和前面的一样。' if len(found) > SHOWN else '') + '\n' + '\n'.join(f'- {film} {s if n < SHOWN else s.brief}。' for n, s in enumerate(found))]
