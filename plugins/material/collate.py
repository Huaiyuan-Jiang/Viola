"""把有重录的逐词转写按顺序排到逐字稿上。所有偏移量均针对去掉标点后的文本。"""
import re
from difflib import SequenceMatcher


def norm(text):
    return ''.join(c for c in text.lower() if c.isalnum())


def align(script, spoken, breaks=()):
    """半全局对齐。稿子可以只读一节。录音跳过一大段只付一次开销，平分时取后一次。
    追溯每格用一字节，低两位表示走向，高位记录该格跳过的录音是否接着上一格。
    """
    m, n = len(script), len(spoken)
    if not m or not n or max(m,n) > 60000 or m*n > 32000000:
        raise ValueError('没有正文或篇幅太长，请按对应章节分别对稿。')
    script = script.translate(str.maketrans('一二三四五六七八九零','1234567890'))
    spoken = spoken.translate(str.maketrans('一二三四五六七八九零','1234567890'))
    prev = [0] + [-13-j for j in range(1, n+1)]
    bonus = [3 if j in breaks else 0 for j in range(n+1)]
    trace = [None]
    best = -10**9
    for i, c in enumerate(script, 1):
        row = [0] * (n+1)
        path = bytearray(n+1)
        skip = -1000000000
        for j, d in enumerate(spoken, 1):
            more = skip - 1
            skip = row[j-1] - 16 + bonus[j-1]
            if more > skip:
                skip = more
                path[j] = 4
            diag = prev[j-1] + (7 if c == d else -4)
            miss = prev[j] - 7
            if diag >= skip + bonus[j] and diag >= miss:
                row[j] = diag
            elif skip + bonus[j] >= miss:
                row[j] = skip + bonus[j]
                path[j] |= 1
            else:
                row[j] = miss
                path[j] |= 2
        trace.append(path)
        prev = row
        if row[n] > best:
            best, end = row[n], i
    i, j = end, n
    mapping = [None] * n
    while i and j:
        step = trace[i][j] & 3
        if step == 1:
            while trace[i][j] & 4:
                j -= 1
            j -= 1
        elif step == 2:
            i -= 1
        else:
            j -= 1
            i -= 1
            mapping[j] = i
    if sum(k is not None and script[k] == spoken[j] for j,k in enumerate(mapping)) < .65*(end-i):
        raise ValueError('录音和文稿差别太大，请确认这是对应的逐字稿。')
    return i, end, mapping

def manuscript(text):
    parts = [norm(s) for s in re.split(r'[。！？!?\n]+', re.sub(r'【[^】]*】', '', text))]
    return [s for s in parts if s]


def differences(expected, actual):
    """返回需要核实的连续差异，不把转写异字判作录音念错。"""
    for _, _, kind, x, y in _located(expected, actual):
        yield kind, x, y


def _located(expected, actual, short=True):
    """Anchor edits to the script, so a corrected name cannot hide a new mistake elsewhere."""
    for op, i, j, k, l in SequenceMatcher(None, expected, actual, autojunk=False).get_opcodes():
        if op == 'equal':
            continue
        x, y = expected[i:j], actual[k:l]
        if len(x)-len(y) >= 4:
            yield i, j, '漏', x, y
        elif len(y)-len(x) >= 4 or (not x and len(y) >= 2 and
                                     (expected[:i].endswith(y) or expected[i:].startswith(y))):
            yield i, j, '多', x, y
        elif x and y and (short or min(len(x), len(y)) >= 3):
            yield i, j, '异读', x, y


def gaps(mapping):
    start = None
    for k, v in enumerate(mapping + [0]):
        if v is None and start is None:
            start = k
        if v is not None and start is not None:
            yield start, k
            start = None


def selection(script, spoken, breaks):
    start, end, mapping = align(script, spoken, breaks)
    # 稿子从中段开读时，别让重复起头误配到上一句的末尾。
    first = re.match(r'(.{2,30}?)\1', spoken)
    if first:
        n = len(first[1])
        if mapping[n] is not None and script[mapping[n]:].startswith(first[1]) and script[start:mapping[n]] != first[1]:
            start = mapping[n]
            mapping[:n] = [None]*n
    if end-start < min(12, len(script)) or end-start < .4 * len(spoken):
        raise ValueError('只对上了少量原话，请核实文稿和录音。')
    keep = [True]*len(spoken)
    for lo, hi in list(gaps(mapping)):
        # 两处都能接上时尽量留下后一次完整的词，如「风筝…风筝线」。
        while lo and mapping[lo-1] is not None and spoken[lo-1] == spoken[hi-1]:
            mapping[hi-1], mapping[lo-1] = mapping[lo-1], None
            lo -= 1
            hi -= 1
        # 不从下一遍末尾单摘一个字接回上一遍。两处同字时用前面连着的那个。
        if hi+1 in breaks and hi < len(spoken) and mapping[hi] is not None:
            old = spoken.find(spoken[hi], lo, min(hi, lo+2))
            if old != -1 and old+1 in breaks:
                mapping[old], mapping[hi] = mapping[hi], None
                lo, hi = old, hi+1
                keep[lo] = True
                lo += 1
        # 稿子少一个字时仍按完整词留最后一次，例如「涂抹涂抹完」。
        if hi-lo == 3 and lo and spoken[lo-1:hi-2] == spoken[hi-2:hi]:
            lo -= 1
            hi -= 2
            mapping[hi], mapping[lo] = mapping[lo], None
        extra = spoken[lo:hi]
        if len(extra) == 1 and not spoken[hi:].startswith(extra):
            continue
        if len(extra) <= 3 and lo and hi < len(spoken) and not (
                spoken[hi:].startswith(extra[:2]) or spoken[:lo].endswith(extra[-2:])
                or extra[:1] == spoken[hi] or extra[-1:] == spoken[lo-1]
                or extra in spoken[max(0,lo-8):lo] or extra in spoken[hi:hi+8]):
            continue
        if hi in breaks and hi-lo >= 5 and spoken[hi-1] in '啊呀哈呢吧嘛' and spoken[lo] == spoken[hi-2]:
            hi -= 2
            while lo and mapping[lo-1] is not None and spoken[lo-1] == spoken[hi-1]:
                mapping[hi-1], mapping[lo-1] = mapping[lo-1], None
                lo -= 1
                hi -= 1
        if extra[0] in '啊呀哈呢吧嘛' and lo and lo+1 in breaks:
            lo += 1
        keep[lo:hi] = [False]*(hi-lo)
    # 语气词跟着所在的那一遍，不能把删掉的试读尾音单独拼进别句。
    for k in breaks:
        if k >= 2 and keep[k-1] and not keep[k-2] and spoken[k-1] in '啊呀哈呢吧嘛':
            keep[k-1] = False
    return start, end, mapping, keep


TOUCH = 0.005   # 两个字的字界差不到这么多秒算零停顿（转写的起止只记到毫秒，留一点舍入）


def half_takes(groups, spoken):
    """同一句话录音里说了两遍，对稿为了和文稿一字不差，把前一遍的前半接上后一遍的后半（比如前一遍留「上面再盖」删「一层泥炭土」，
    后一遍删「上头再盖」留「一层湿泥炭土」，成片听着磕绊）。
    认法：前一句留头删尾，删掉的尾巴在下一段留着的话开头又说了一遍，而下一段留着的话来自另一句、那句删掉的头把前一句留着的那截重说了一遍。
    句尾的稿外话、抢说的下一句开头、句中马上改口的，都不是这种，照旧在句中拆。
    转写的一行常常跨句：前一遍那行开头带着上一句、后一遍那行末尾带着下一句。所以只拿重说的那一截比：
    回 [(前一句行号, 后一句行号, 前一遍从哪个字起, 后一遍到哪个字止)]，后两个是 spoken 里的位置。"""
    order = sorted(groups)
    pairs = []
    for k, i in enumerate(order):
        g = groups[i]
        if len(g) < 2 or g[-1][0] or not g[-2][0]:
            continue
        j = next((n for n in order[k + 1:] if any(x[0] for x in groups[n])), None)
        if j is None or groups[j][0][0] or len(groups[j]) < 2:
            continue
        gm, gt, ga, gk = g[-2], g[-1], groups[j][0], groups[j][1]
        mine, tail, again, kept = (spoken[x[1]:x[4]] for x in (gm, gt, ga, gk))
        if len(tail) < 2 or SequenceMatcher(None, tail, kept[:len(tail) + 2], autojunk=False).ratio() < .6:
            continue
        lead = next((m.a for m in SequenceMatcher(None, mine, again, autojunk=False).get_matching_blocks() if m.size), None)
        last = [m for m in SequenceMatcher(None, tail, kept, autojunk=False).get_matching_blocks() if m.size]
        if lead is None or not last:
            continue
        mine = mine[lead:]                                  # 前一遍留着的那截里，和后一遍删掉的头对得上的那部分起（前面的是上一句）
        upto = last[-1].b + last[-1].size                   # 后一遍留着的那截里，和前一遍删掉的尾巴对得上的那部分止（后面的是下一句）
        if len(again) * 5 >= len(mine) * 3 and SequenceMatcher(None, mine, again, autojunk=False).ratio() >= .4:
            pairs.append((i, j, gm[1] + lead, gk[1] + upto))
    return pairs


def cut_group(g, at):
    """在 spoken 的第 at 个字处把一组拆成两组（落在词缝上：at 落进一个词里就拆在这个词后面）。拆不开回 [g]。"""
    pos, k = g[1], len(g[6])
    for n, t in enumerate(g[6]):
        if pos >= at:
            k = n
            break
        pos += t[3]
    if k == 0 or k == len(g[6]):
        return [g]
    left, right = g[6][:k], g[6][k:]
    mid = g[1] + sum(t[3] for t in left)
    return [[g[0], g[1], g[2], [t[0] for t in left], mid, left[-1][2], left],
            [g[0], mid, right[0][1], [t[0] for t in right], g[4], g[5], right]]


def merge_groups(groups):
    out = []
    for g in groups:
        if out and out[-1][0] == g[0]:
            out[-1] = [g[0], out[-1][1], out[-1][2], out[-1][3] + g[3], g[4], g[5], out[-1][6] + g[6]]
        else:
            out.append(list(g))
    return out


def prepare(text, rows, table):
    """按词而非字幕行取舍。缺词级时间时不猜刀口。"""
    parts = manuscript(text)
    script = ''.join(parts)
    sentence = [i for i, s in enumerate(parts, 1) for _ in s]
    chunks = [norm(str(r.get('text', ''))) for r in rows]
    spoken = ''.join(chunks)
    breaks = set()
    pos = 0
    for chunk in chunks:
        pos += len(chunk)
        breaks.add(pos)
    start, end, mapping, keep = selection(script, spoken, breaks)
    target = script[start:end]
    out = ['# 已按逐字稿选好保留段，重录已拆到词缝。直接用 material build 这张表，勿整行重选、另写脚本或批量重置留删。只改确实认错的字幕。差异见同目录 对稿.txt。']
    selected, review = [], []
    pos = 0
    by_row = {}
    for i, chunk in enumerate(chunks, 1):
        by_row[i] = pos
        pos += len(chunk)
    groups_of = {}
    for line in table.splitlines():   # 先把每句按留删分好组，再看哪几句是两遍各取一半拼的
        cells = line.split('\t')
        if not cells[0].isdigit():
            continue
        i = int(cells[0])
        row, pos, chunk = rows[i-1], by_row[i], chunks[i-1]
        words = row.get('words') or []
        if not chunk:
            continue
        if norm(''.join(w['w'] for w in words)) != chunk:
            if len(set(keep[pos:pos+len(chunk)])) > 1:
                raise ValueError(f'第 {i} 句没有对应的逐词时间，不能安全拆开。')
            words = [dict(w=cells[4], s=cells[1], e=cells[2])]
        groups = []
        for word in words:
            size = len(norm(word['w']))
            if not size:
                continue
            take = any(keep[pos:pos+size])
            if not groups or groups[-1][0] != take:
                groups.append([take, pos, float(word['s']), [], pos, float(word['e']), []])
            pos += size
            groups[-1][3].append(word['w'])
            groups[-1][4:6] = [pos, float(word['e'])]
            groups[-1][6].append((word['w'], float(word['s']), float(word['e']), size))
        groups_of[i] = groups
    whole = {}   # 行号 → 说明
    for i, j, cut_a, cut_b in half_takes(groups_of, spoken):
        # 留其中一遍：只拿重说的那一截比和文稿用词近不近（一样近就留后一遍）；删的时候也只删那一截，同一行里属于上一句、下一句的字留着
        gm, gt, ga, gk = groups_of[i][-2], groups_of[i][-1], groups_of[j][0], groups_of[j][1]
        take = {i: spoken[cut_a:gt[4]], j: spoken[ga[1]:cut_b]}
        lo = next((v for v in mapping[cut_a:gm[4]] if v is not None), None)
        hi = max((v for v in mapping[gk[1]:cut_b] if v is not None), default=None)
        if lo is None or hi is None or hi < lo:
            continue
        ref = script[lo:hi+1]
        near = {n: SequenceMatcher(None, ref, take[n], autojunk=False).ratio() for n in (i, j)}
        pick = i if near[i] > near[j] else j
        other = j if pick == i else i
        diff = '、'.join(f'稿「{ref[a:b]}」录音「{take[pick][c:d]}」' if b > a and d > c else (f'少「{ref[a:b]}」' if b > a else f'多「{take[pick][c:d]}」')
                        for op, a, b, c, d in SequenceMatcher(None, ref, take[pick], autojunk=False).get_opcodes() if op != 'equal') or '没有差别'
        say = (f'同一句录音里说了两遍，软件不把前一遍的前半接后一遍的后半，这一句留第 {pick} 行这一遍（和文稿差：{diff}）；'
               f'要换另一遍就把两行里这一句的留对调')
        whole[pick], whole[other] = say, say
        if pick == i:   # 前一遍补回删掉的尾巴；后一遍只删到重说的那截为止，后面属于下一句的照留
            gt[0] = True
            head, *rest = cut_group(gk, cut_b)
            head[0] = False
            groups_of[j] = [ga, head, *rest, *groups_of[j][2:]]
        else:           # 后一遍补回删掉的头；前一遍只删从重说的那截起，前面属于上一句的照留
            ga[0] = True
            *before, last = cut_group(gm, cut_a)
            last[0] = False
            groups_of[i] = [*groups_of[i][:-2], *before, last, gt]
        for n in (i, j):
            groups_of[n] = merge_groups(groups_of[n])
        review.append(f'第{pick}行 {groups_of[pick][0][2]:g}秒 和第{other}行 是同一句的两遍，这一句留第{pick}行（和文稿差：{diff}），要换就把两行里这一句的留对调。')
    for line in table.splitlines():
        cells = line.split('\t')
        if not cells[0].isdigit():
            if not line.startswith('# 留 '):
                out.append(line)
            continue
        i = int(cells[0])
        if i not in groups_of:
            out.append(line)
            continue
        groups = groups_of[i]
        for k, (take, a, left, tokens, b, right, _t) in enumerate(groups):
            piece = spoken[a:b]
            hits = [v for v in mapping[a:b] if v is not None]
            ref = script[hits[0]:hits[-1]+1] if hits else ''
            if hits:
                at = hits[0]
            else:
                at = next((v for v in mapping[b:] if v is not None), end-1)
            num = sentence[at]
            note = f'稿第{num}句「{parts[num-1][:36]}」'
            if i in whole:
                note += '，' + whole[i]
            if take and ((k and left - groups[k-1][5] < TOUCH) or (k + 1 < len(groups) and groups[k+1][2] - right < TOUCH)):
                note += '，这一刀两边没有停顿，先核对波形'
            if not take:
                note += '，重说或稿外，删「' + piece + '」'
            else:
                selected.append(piece)
                if piece != ref:
                    review.append(f'第{i}行 {left:g}秒 转写「{piece}」，稿「{ref}」。')
            sub = re.sub(r'\s+', ' ', ''.join(tokens)).strip(' ，。！？、；：,.!?')
            out.append('\t'.join([str(i), f'{left:.3f}', f'{right:.3f}', '是' if take else '删',
                                  sub, '', note, '']))
    chosen = ''.join(selected)
    issues = list(differences(target, chosen))
    report = [f'对应稿第{sentence[start]}至{sentence[end-1]}句，共{len(target)}字。', target,
              '下列是对不上或需要核实的地方。转写可能认错，不要拿改字幕代替补录。']
    report.extend(describe(issues))
    for op, i, j, k, l in SequenceMatcher(None, target, chosen, autojunk=False).get_opcodes():
        if op == 'delete' and j-i < 4:
            if target[i:j] in chosen[max(0,k-12):k+12] and j-i >= 2:
                report.append(f'「{target[i:j]}」在附近出现过，核实是否换了语序。')
                continue
            report.append(f'原稿短缺口「{target[max(0,i-6):i]}【{target[i:j]}】{target[j:j+6]}」，核实有无读到。')
    report.extend(review)
    return '\n'.join(out)+'\n', target, chosen, '\n'.join(report)+'\n'


def describe(issues):
    return [f'{kind}，文稿「{x[:60]}」，成稿「{y[:60]}」。' for kind, x, y in issues]


def heard(rows, spans):
    """用原词的中心点还原实际保留的读法，换了字幕也不能把错遍盖过去。"""
    words = []
    for r in rows:
        for w in r.get('words') or [dict(w=r['text'], s=r['start'], e=r['end'])]:
            words.append(((float(w['s'])+float(w['e']))/2, norm(w['w'])))
    words.sort()
    from bisect import bisect_left
    times = [t for t, _ in words]
    return ''.join(w for a,b in spans for _,w in words[bisect_left(times,a):bisect_left(times,b)])


def check(target, chosen, actual, label, *, captions=False):
    """只拦新增的漏段、多段和异读。原录音本来就没读对的单列在对稿报告里。"""
    found = added(target, chosen, actual, captions=captions)
    if found is None:
        return label + '为空或长度异常，核实是否用错了文件。'
    if not found:
        return ''
    return f'{label}与文稿相比新增 {sum(found.values())} 处差异。' + ''.join(describe(found)[:8])


def added(target, chosen, actual, *, captions=False):
    """新增的差异：Counter{(漏/多/异读, 文稿, 成稿): 几处}；没有新增回空 Counter，长度异常回 None。lint.explain 照它说清在哪一句。"""
    from collections import Counter
    if actual == chosen or actual == target:
        return Counter()
    if not actual or len(actual) > 3*len(target) or len(actual)*len(target) > 64000000:
        return None
    # A one-character subtitle substitution matters. A homophone in ASR cannot decide which take to cut.
    changes = Counter(_located(target, actual, captions)) - Counter(_located(target, chosen, captions))
    added = Counter((kind, x, y) for _, _, kind, x, y in changes.elements())
    first = [(x, y) for _kind, x, y in added]
    # 头一遍找到了也接着比一遍，几处一起报全；和头一遍同一处的（字互相包含）不重复报。头一遍没找到时和原来一样。
    seen = lambda t: any(t and ((x and (t in x or x in t)) or (y and (t in y or y in t))) for x, y in first)  # noqa: E731
    if True:
        # 原有读法里有的短片名不能在后续步骤丢掉。
        for op, i, j, k, l in SequenceMatcher(None, chosen, actual, autojunk=False).get_opcodes():
            lost, extra = chosen[i:j], actual[k:l]
            # 多留的词在稿中也可能出现过。核对接缝两边的词组，区分补回原词和重复起头。
            if op not in ('delete', 'insert'):
                continue
            before, after = chosen[max(i-2, 0):j+2], actual[max(k-2, 0):l+2]
            if after and after in target and before not in target:
                continue
            if op == 'delete':
                core = lost.strip('啊呀呢嘛吧哈嗯呃')
                if core and (before in target or target.count(core) > actual.count(core)
                             or (len(core) >= 2 and any(core[h:h+2] in target for h in range(len(core)-1)))):
                    if not seen(lost):
                        added['漏', lost, ''] += 1
            if op == 'insert':
                repeated = chosen[:i].endswith(extra) or chosen[i:].startswith(extra)
                if (before in target and after not in target and extra.strip('啊呀呢嘛吧哈嗯呃')
                        or actual.count(extra) > target.count(extra) and (repeated or len(extra) >= 2)):
                    if not seen(extra):
                        added['多', '', extra] += 1
    return added


def subtitles(text):
    # 只按空行和时间行拆，单独占一行的数字也可能是正文。
    lines = []
    for block in re.split(r'\n[ \t]*\n', text.replace('\r', '')):
        _, sep, tail = block.partition('-->')
        if sep:
            lines.append(tail.partition('\n')[2])
    return norm(''.join(lines))

def join_short(cues, limit):
    """单字不闪一下就消失。优先和上一条合并，保留原有最大字数和首尾时间。"""
    out = []
    for a,b,t in cues:
        if out and a-out[-1][1] <= .3 and len(t)+len(out[-1][2]) <= limit:
            x,y,u = out[-1]
            if len(t) == 1 or len(u) == 1:
                out[-1] = x,b,u+t
                continue
        out.append((a,b,t))
    return out
