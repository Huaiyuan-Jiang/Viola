"""口播表：一句一行的总表（留不留、字幕写什么、这句起换哪格画面），模型只填这三格，时间全由软件算。

material sheet 录音        出 口播表.tsv（在转写结果的文件夹里）
material build 口播表.tsv   照表出 口播单子.tsv（cut add --rows --packed 放口播用）
material build 口播表.tsv --ep 集名
                           口播放上时间线以后再跑一次：读时间线，把每句换成时间线上的秒数，出 字幕.srt 和 画面单子.tsv

没有它时，模型常自己写一个大脚本，每句一行写录音起止、字幕字、配哪格，
再自己算时间线秒数，字幕和画面越往后和口播差得越多，分格文件名也容易写错。
它要的就是一张总表；表交给它填，秒数照逐词时间和时间线现算。"""
import json
import math
import os
import re
from pathlib import Path

from . import hear, sync

HEAD = ('句', '起', '止', '留', '字幕', '画面', '备注', '音效')
TAIL_PUNCT = '，。、；：,.;:!?！？ '
STOP = re.compile(r'停\s*(\d+(?:\.\d+)?)\s*秒?')
IMAGE = ('.png', '.jpg', '.jpeg', '.webp', '.bmp')
AUDIO = ('.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg')
VIDEO = ('.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v')
HOW = ('口播表一句一行：留 写「是」「删」或「停0.5」（留着，前面空 0.5 秒），字幕 写这句字幕上的字（认错的字在这里改），'
       '起、止 是这句在原录音里的秒数，句首说错重来的把「起」改到重说那一遍开口的地方（备注里给了秒数），句尾多出半截的把「止」改早，'
       '画面 写从这句起换哪张图（素材/漫画分格/00_003_02.png，或只写文件名 00_003_02），换电影片段就写 文件@从第几秒（片源.mkv@312.5），'
       '要在这句说到一半时换图就写 图|原录音第几秒（00_016_05|364.5），空着就接着用上一个。'
       '音效 写这句开口时响的音效（sfx:stinger，几个用 + 连起来 sfx:stinger+sfx:impact-cinematic，要早半秒响写 sfx:riser@-0.5），'
       'build --ep 照时间线算好放在第几秒，口播改了再 build 一次音效就跟着挪。'
       '一句中间说错重来：把这一行复制成两行（句号不变），照说话先后各写起止，说错的那截 留 写删。句、备注两格不改。')


class Bad(Exception):
    def __init__(self, text, problems=()):
        super().__init__(text)
        self.problems = list(problems)   # 一次核出的全部毛病（lint.py 的格式），--fix 照它改


def _rows(folder):
    for part in (folder, folder / '_job', folder / '_job' / 'transcript.json', folder / '_job' / 'transcript.notes.json', folder / 'manifest.json'):
        if part.is_symlink() or getattr(os.path, 'isjunction', lambda _p: False)(part):   # 转写结果里有链接或目录联接就不读，免得读到项目外
            raise Bad('转写结果的文件夹里有链接或目录联接，指到别处去了，不读，也不做口播表。')
    try:
        rows = json.loads((folder / '_job' / 'transcript.json').read_text(encoding='utf-8'))
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        raise Bad('这个文件夹里没有带逐词时间的转写结果。先运行 material 录音，转好了再做口播表。')
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows) or not isinstance(manifest, dict):
        raise Bad('转写结果读不出来，做不了口播表。')
    try:
        seconds = float(json.loads((folder / '_job' / 'transcript.notes.json').read_text(encoding='utf-8')).get('seconds'))
        seconds = seconds if math.isfinite(seconds) and seconds > 0 else None
    except (OSError, ValueError, TypeError, AttributeError):
        seconds = None
    return rows, str(manifest.get('source') or ''), seconds


def make(rows):
    """每句一行，只有同一人紧邻的原句重录预填删，其他候选保留待核。"""
    groups, inside, noise, text, start, end = hear._finds(rows)
    spots = hear.slips(rows)
    drop, told = hear.settled(rows, groups, spots, text, start, end)
    note = {k: f'和第 {g[-1] + 1} 句相似，先留。核对说话人、否定词和数值' for g in groups for k in g[:-1]}
    note.update({k: '可能是回答或语气词，先留' for k in noise})
    note.update(drop)
    for i, word in told.items():
        note[i] = (note[i] + '；' if i in note else '') + word
    for i, chars, (a, b, size) in inside:
        unit = ''.join(c for c, _ in chars[a:a + size])
        where = f'，在句首就把起改成 {chars[b][1]:.3f}' if a == 0 and chars[b][1] is not None else ''
        note[i] = (note.get(i, '') + '；' if i in note else '') + f'「{unit}」说了两遍，可能是结巴也可能是故意的，是结巴就在字幕里删掉前一遍{where}'
    out = ['# 口播表（material 照转写排的）：一句一行。' + HOW,
           '# 近似、短答、语气词先保留。请核对删句和重说.md。改好以后运行 material build 这个文件。',
           '\t'.join(HEAD)]
    for i, r in enumerate(rows):
        words = re.sub(r'\s+', ' ', str(r.get('text', ''))).strip().replace('\t', ' ')
        if not text[i]:
            continue
        out.append('\t'.join([str(i + 1), f'{start[i]:.3f}', f'{end[i]:.3f}', '删' if i in drop else '是', words.rstrip(TAIL_PUNCT), '', note.get(i, ''), '']))
    return '\n'.join(out) + '\n'


def home(work, root, table):
    """口播表开头「# 转写结果：路径」那一行指的文件夹（在项目的转写结果里面、不走链接）；没有或不对回 None。"""
    try:
        with open(table, encoding='utf-8-sig') as f:
            head = [next(f, '') for _ in range(3)]
    except (OSError, UnicodeDecodeError):
        return None
    for line in head:
        if line.startswith('# 转写结果：'):
            rel = line[len('# 转写结果：'):].strip()
            if not rel or Path(rel).is_absolute() or _linked(work, rel):
                return None
            folder = (Path(work) / rel).resolve()
            return folder if folder.is_relative_to(Path(root).resolve()) and (folder / 'manifest.json').is_file() else None
    return None


def problem(line, n, col, rule, now, allowed, fix=None):
    """一条毛病：表里第几行、第几句、哪一格、哪条规矩、现在写的、合法范围、能确定时的改法（--fix 照它改）。"""
    return dict(line=line, n=n, col=col, rule=rule, now=now, allowed=allowed, fix=fix)


def _seconds_in(text):
    """「46.7秒」「 46.7 」这种一眼能看出秒数的写法 → 秒数；看不出回 None。"""
    m = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:秒|s)?\s*', text or '')
    return float(m.group(1)) if m else None


def read(path, problems=None, *, text=None):
    """口播表 → [dict(n, keep, stop, text, pic, line)]。写错的行一次核全：给了 problems（列表）就把毛病放进去、跳过那几行接着读；
    没给就把全部毛病合成一条 Bad 抛出（原来遇到第一条就停，成员只能一条一条撞）。"""
    try:
        raw = path.read_bytes().decode('utf-8-sig') if text is None else text
    except (OSError, UnicodeDecodeError):
        raise Bad(f'{path.name} 读不出来（要存成 UTF-8）。')
    cols, got, found = None, [], []
    for no, line in enumerate(raw.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        cells = line.split('\t')
        if cols is None:
            if cells[0].strip() != '句':
                raise Bad(f'{path.name} 第 {no} 行应该是表头（{"、".join(HEAD)}，Tab 隔开）。')
            cols = [c.strip() for c in cells]
            if any(h not in cols for h in HEAD[:6]):
                raise Bad(f'{path.name} 的表头少了几列，要有 {"、".join(HEAD[:6])}。')
            continue
        row = dict(zip(cols, [c.strip() for c in cells]))
        before = len(found)
        try:
            n = int(row.get('句', ''))
        except ValueError:
            found.append(problem(no, '?', '句', '「句」要是数字，照原样留着', row.get('句', ''), '整数句号'))
            continue
        keep = row.get('留', '') or '是'
        stop = STOP.fullmatch(keep)
        pause = float(stop.group(1)) if stop else 0.0
        if keep not in ('是', '删') and not stop:
            loose = STOP.search(keep)
            fix = KEEP_WORDS.get(keep.strip()) or (f'停{min(float(loose.group(1)), 10):g}' if loose else None)
            found.append(problem(no, n, '留', '「留」只认三种写法', keep, '是、删、停0.5（0 到 10 秒）', fix))
        elif not 0 <= pause <= 10:
            found.append(problem(no, n, '留', '停顿写 0 到 10 秒', keep, '停0 到 停10', '停10'))
        span = []
        for col in ('起', '止'):
            given = row.get(col, '')
            try:
                v = float(given)
            except ValueError:
                v = _seconds_in(given)
                found.append(problem(no, n, col, f'「{col}」要是秒数（原录音里的）', given, '0 或更大的秒数，比如 46.728', None if v is None else f'{v:g}'))
                continue
            if not math.isfinite(v) or v < 0:
                found.append(problem(no, n, col, f'「{col}」要是 0 或更大的秒数', given, '0 或更大的秒数', '0' if math.isfinite(v) else None))
                continue
            span.append(v)
        if len(span) == 2 and span[1] <= span[0]:
            found.append(dict(problem(no, n, '止', '「止」要比「起」大', f'起 {span[0]:g}、止 {span[1]:g}', f'大于 {span[0]:g}'), given=tuple(span)))
        if len(found) > before:
            continue
        got.append(dict(n=n, keep=keep != '删', stop=pause, text=row.get('字幕', ''), pic=row.get('画面', ''), note=row.get('备注', ''), sound=row.get('音效', ''), line=no, start=span[0], end=span[1]))
    if problems is not None:
        problems.extend(found)
    elif found:
        from . import lint
        raise Bad(lint.report(found, path.name, raw), found)
    if not got and not found:
        raise Bad(f'{path.name} 里一句都没有。')
    return got


def speech_bounds(rows, start, end):
    """Preserve the original words, including speech trimmed off the adjacent row."""
    left, right = list(start), list(end)
    for i, row in enumerate(rows):
        left[i] = min(left[i], float(row.get('start', left[i])))
        right[i] = max(right[i], float(row.get('end', right[i])))
        for a, b in word_spans(row):
            left[i] = min(left[i], a)
            right[i] = max(right[i], b)
    return left, right


def segments(rows, kept, stops, pause, duration, spans=None):
    """要留的句子排成一段段（和口播单子草稿一样的入点出点）：[(第一句, 最后一句, 入点, 出点)]；stops 里的句子前面单独断开。
    spans 是 {第几句（从 0 数）: (起, 止)}：口播表里改过起止的句子照表里的（剪掉句首重说的半截、句尾多出的半截）。"""
    _g, _i, _n, text, start, end = hear._finds(rows)
    start, end = list(start), list(end)
    for i, (a, b) in (spans or {}).items():
        start[i], end[i] = a, b
    left, right = speech_bounds(rows, start, end)
    cut_at = []
    for r in rows:
        c = r.get('cut') if isinstance(r.get('cut'), dict) else {}
        try:
            cut_at.append(float(c['at']) if c.get('at') is not None and math.isfinite(float(c['at'])) else None)
        except (TypeError, ValueError):
            cut_at.append(None)
    groups = []
    for i in sorted(kept):
        manual_gap = (i in (spans or {}) or i - 1 in (spans or {})) and i and start[i] > end[i - 1] + .001
        if groups and groups[-1][1] == i - 1 and i not in stops and not manual_gap and start[i] - end[i - 1] <= pause:
            groups[-1][1] = i
        else:
            groups.append([i, i])
    out = []
    for a, b in groups:
        inn = left[a] - hear.LEAD
        if a > 0:
            inn = max([inn, right[a - 1] + 0.01] + ([cut_at[a - 1]] if a - 1 in kept and cut_at[a - 1] is not None and cut_at[a - 1] <= left[a] else []))
            inn = min(inn, left[a])   # 前一句和这一句连着（转写的起止重叠）时，入点不越过这一句第一个字
        out_at = right[b] + max(pause - hear.LEAD, 0.02)
        if b + 1 < len(rows):
            out_at = min([out_at, left[b + 1] - 0.01] + ([cut_at[b]] if cut_at[b] is not None and cut_at[b] >= right[b] else []))
        # 后一句紧挨着（且删了）时不再多留 0.02 秒：多留会把下一句第一个字的头带进来，切进词里
        out_at = max(out_at, min(right[b] + 0.02, left[b + 1]) if b + 1 < len(rows) else right[b] + 0.02, right[b])
        if duration is not None:
            out_at = min(out_at, duration)
        elif b + 1 == len(rows):
            out_at = right[b]
        if a in (spans or {}):   # 改过起的：刚剪掉的半截重说就在前面，不再往前多留，免得带进半个字
            inn = start[a]
        if b in (spans or {}):   # 改过止的：后面那半截紧挨着，出点就停在最后一个字结束的地方
            out_at = end[b]
        if duration is not None:   # 上面改过止以后再按录音长度截一次，出点不越过录音
            out_at = min(out_at, duration)
        inn = max(inn, 0.0)
        if out_at - inn >= 0.02:
            out.append((a, b, inn, out_at))
    return out


def caption_parts(whole, chunks, kept=None):
    """一句拆成几截时，字幕跟着分。chunks 是每一截实际说的字；kept 是每一截留不留，不知道就不写。
    逐词只决定在哪儿切，标点、空格和数字符号取自改过的字幕。同样的话说了两遍、字幕只剩一遍时，这一遍归留下的那一截。
    说不准归哪一截回 None，由调用的人把整句字幕原样留着。"""
    positions = [m.start() for m in re.finditer(r'[^\W_]', whole)]
    plain = [re.sub(r'[\W_]+', '', chunk) for chunk in chunks]
    if not positions or not any(plain):
        return None
    spoken, edited = [c.lower() for c in ''.join(plain)], [whole[i].lower() for i in positions]
    owner = [k for k, chunk in enumerate(plain) for _ in chunk]
    if spoken != edited:
        owner = _owners(spoken, owner, edited, kept, len(plain))
        if owner is None:
            return None
    ends = [0]
    for k in range(len(plain) - 1):
        at = sum(o <= k for o in owner)
        end = positions[at] if at < len(positions) else len(whole)
        if at and end < len(whole) and whole[end].isdigit():
            gap = whole[positions[at - 1] + 1:end]
            marker = re.search(r'(?:(?:[+\-−＋－]\s*)?[$＄￥¥£€]|[+\-−＋－])\s*$', gap)
            if marker:
                end -= len(marker[0])
        ends.append(end if at else 0)
    ends.append(len(whole))
    return [whole[a:b].strip() for a, b in zip(ends, ends[1:])]


def _owners(spoken, owner, edited, kept, count):
    """改过的字幕里每个字归哪一截，说不准回 None。spoken 是说的字，owner 是它们各在哪一截。
    先让对得上的字最多，留下的那几截算双份：删掉的一遍和留下的一遍都能对上时，字归留下的。"""
    n, m = len(spoken), len(edited)
    if n * m > 1000000:
        return None
    gone = [kept is not None and not kept[k] for k in range(count)]
    weight = [1 if gone[k] else 2 for k in owner]
    head = [[0] * (m + 1) for _ in range(n + 1)]
    tail = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n):
        for j in range(m):
            head[i + 1][j + 1] = max(head[i][j + 1], head[i + 1][j], head[i][j] + weight[i] if spoken[i] == edited[j] else 0)
    for i in reversed(range(n)):
        for j in reversed(range(m)):
            tail[i][j] = max(tail[i + 1][j], tail[i][j + 1], tail[i + 1][j + 1] + weight[i] if spoken[i] == edited[j] else 0)
    best = head[n][m]
    if not best:
        return None
    where = [{owner[i] for i in range(n) if spoken[i] == edited[j] and head[i][j] + weight[i] + tail[i + 1][j + 1] == best} for j in range(m)]
    if any(len(found) > 1 for found in where):   # 归这一截、归那一截一样说得通
        return None
    pairs, i = [(-1, -1)], 0   # 走出一种对法，看没对上的字夹在哪儿
    for j in range(m):
        hit = next((k for k in range(i, n) if spoken[k] == edited[j] and head[k][j] + weight[k] + tail[k + 1][j + 1] == best), None) if where[j] else None
        if hit is not None:
            pairs.append((hit, j))
            i = hit + 1
    pairs.append((n, m))
    out = [None] * m
    for hit, j in pairs[1:-1]:
        out[j] = owner[hit]
    # 换了语序的：字配到了这一截，另一截里却有个一样的字没人配，说不准是哪一个。要随声音删掉的字，有一个这样的就不分；
    # 还不知道删哪截的，前后的字都照样连着的才放心分。
    hits, loose = {hit for hit, _ in pairs}, {}
    for i in range(n):
        if i not in hits and not gone[owner[i]]:
            loose.setdefault(spoken[i], set()).add(owner[i])
    for (a, b), (hit, j), (c, d) in zip(pairs, pairs[1:], pairs[2:]):
        k = owner[hit]
        if (kept is None or gone[k]) and loose.get(edited[j], set()) - {k}:
            joined = a >= 0 and (a, b) == (hit - 1, j - 1) and owner[a] == k and c < n and (c, d) == (hit + 1, j + 1) and owner[c] == k
            if kept is not None or not joined:
                return None
    used = set(out)
    for (i, j), (x, y) in zip(pairs, pairs[1:]):
        if y - j < 2:
            continue
        left, right = owner[i] if i >= 0 else 0, owner[x] if x < n else count - 1
        # 改过的字替的是夹在这里、没对上的原话。原话只在一截里，就归那一截。
        sides = {left} if left == right else {owner[k] for k in range(i + 1, x)}
        if len(sides) != 1 or (gone[min(sides)] and min(sides) not in used):
            return None
        out[j + 1:y] = [min(sides)] * (y - j - 1)
    if out != sorted(out):
        return None
    for k in range(count):   # 要随声音删掉的字，得和删掉的原话真对得上。只碰巧同一两个字的，可能是用户加的。还不知道删哪截的，每截都照这样看
        lost, same = out.count(k), sum(owner[hit] == k for hit, _ in pairs[1:-1])
        if (kept is None or gone[k]) and lost and same * 2 < max(lost, owner.count(k)):
            return None
    return out


def word_spans(row):
    """一句里每个字（或英文词）的 (起, 止)。"""
    out = []
    for w in row.get('words') or []:
        try:
            a, b = float(w['s']), float(w['e'])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(a) and math.isfinite(b) and b >= a:
            out.append((a, b))
    return out


def split_rows(rows, entries):
    """口播表里同一句写了几行（句中间说错重来，要把一句拆成几截）：照各行的起止把这一句拆成几截，每截一句。
    回 (拆好的转写句子, 改好句号的表行, 每句在回话里怎么叫)；起止写错（重叠、一样、跑出这一句附近）抛 Bad。"""
    groups = {}
    for e in entries:
        groups.setdefault(e['n'] - 1, []).append(e)
    if all(len(g) == 1 for g in groups.values()):
        return rows, entries, [str(i + 1) for i in range(len(rows))]
    out_rows, out_entries, labels = [], [], []
    for i, row in enumerate(rows):
        parts = sorted(groups.get(i, []), key=lambda e: e['start'])
        if len(parts) <= 1:
            for e in parts:
                out_entries.append(dict(e, n=len(out_rows) + 1))
            out_rows.append(row)
            labels.append(str(i + 1))
            continue
        lines = '、'.join(str(e['line']) for e in parts)
        lo, hi = float(rows[max(0, i - 1)].get('start', 0)) - 0.5, float(rows[min(len(rows) - 1, i + 1)].get('end', 0)) + 0.5
        spans = word_spans(row)
        for a, b in zip(parts, parts[1:]):
            if b['start'] < a['end'] - 1e-3:
                raise Bad(f'口播表第 {lines} 行都是第 {i + 1} 句，要拆成几截就照说话的先后写起止，一截接一截不重叠'
                          f'（第 {a["line"]} 行到 {a["end"]:g} 秒，第 {b["line"]} 行从 {b["start"]:g} 秒起）。不拆就删掉多出来的那几行。')
        caption_row = None
        for k, e in enumerate(parts, 1):
            if not (lo <= e['start'] < e['end'] <= hi):
                raise Bad(f'口播表第 {e["line"]} 行（第 {i + 1} 句拆出来的一截）的起止 {e["start"]:g} 到 {e["end"]:g} 跑出了这一句附近，'
                          f'只能在 {lo:.1f} 到 {hi:.1f} 秒之间。')
            a, b = snap(e['start'], spans, 0), snap(e['end'], spans, 1)
            if b <= a:
                raise Bad(f'口播表第 {e["line"]} 行（第 {i + 1} 句拆出来的一截）吸到字缝以后一个字都不剩，起止改大一点。')
            words = [w for w in row.get('words') or [] if isinstance(w, dict) and _inside(w, a, b)]
            piece = dict(row, start=a, end=b, words=words, text=''.join(str(w.get('w', '')) for w in words) or e['text'])
            if k < len(parts):
                piece.pop('cut', None)   # 下刀点是整句说完的地方，只留给最后一截
            if e['keep'] and e['text'].strip(TAIL_PUNCT):
                caption_row = len(out_rows)
            elif e['keep'] and caption_row is not None and not e['text']:
                # split_cells 无法按词拆字时，整句字幕归第一截。只在同一原句内接续。
                e = dict(e, caption_row=caption_row)
            out_entries.append(dict(e, n=len(out_rows) + 1, start=a, end=b))
            out_rows.append(piece)
            labels.append(f'{i + 1}（第 {k} 截）')
    return out_rows, out_entries, labels


def _inside(w, a, b):
    try:
        s, e = float(w['s']), float(w['e'])
    except (KeyError, TypeError, ValueError):
        return False
    return (s + e) / 2 >= a - 1e-3 and (s + e) / 2 <= b + 1e-3


def snap(v, spans, edge):
    """改过的起（edge=0）或止（edge=1）吸到最近的词缝：落在一个字中间时挪到离它近的那一头；没有逐词时间就照原样。"""
    for a, b in spans:
        if a + 1e-3 < v < b - 1e-3:
            return a if v - a <= b - v else b
    return v


def inside(segs_out, rows):
    """口播单子里还会切进字里的刀口：[(第几段, 入点或出点, 那个字的起止)]。"""
    words = [w for r in rows for w in word_spans(r)]
    bad = []
    for k, (_a, _b, inn, out_at) in enumerate(segs_out, 1):
        for what, v in (('入点', inn), ('出点', out_at)):
            hit = next(((a, b) for a, b in words if a + 0.02 < v < b - 0.02), None)
            if hit:
                bad.append((k, what, hit))
    return bad


LEDGER = '.creator/scratch/audiofix/来源.jsonl'   # audiofix 处理出的每份记一行：由哪份来、两份各多长（plugins/audiofix/main.py 同名常量）


def _linked(work, rel):
    """rel 路上有没有符号链接或目录联接。"""
    here = Path(work)
    for part in Path(rel).parts:
        here = here / part
        if here.is_symlink() or getattr(os.path, 'isjunction', lambda _p: False)(here):
            return True
    return False


def print_of(path):
    """文件内容的指纹：大小加头尾各 1 MB 的 sha1，和 audiofix 记来源时用的同一个算法（plugins/audiofix/main.py print_of）。"""
    import hashlib
    size = Path(path).stat().st_size
    h = hashlib.sha1(str(size).encode())
    with open(path, 'rb') as f:
        h.update(f.read(1 << 20))
        if size > 2 << 20:
            f.seek(-(1 << 20), 2)
            h.update(f.read())
    return h.hexdigest()


def still(path, row, full, short):
    """path 现在的内容是不是 audiofix 记这一笔时的那份。有整份指纹就比整份；老记录只有头尾的就比头尾；都没记的核不了，照旧认。
    文件已经不在的也照旧认：没有别的录音顶着它的名字。"""
    if not os.path.lexists(path):
        return True
    if row.get(full):
        import hashlib
        with open(path, 'rb') as f:
            return hashlib.file_digest(f, 'sha256').hexdigest() == row[full]
    return not row.get(short) or print_of(path) == row[short]


def same_voice(work, media, wanted):
    """时间线上放的 media 是不是 wanted 那份录音：就是它，或者照 audiofix 记的来源一层层往回找（最多 5 层）能找到它、每层前后一样长（差不过 0.05 秒）。
    口播转写的是原录音，放上时间线的是 audiofix 清理过的同长一份，build --ep 原来只认同名，说时间线上没放这份录音。"""
    media = str(media).replace('\\', '/')
    if media == wanted:
        return True
    ledger = Path(work) / LEDGER
    try:
        if _linked(work, LEDGER) or ledger.stat().st_size > 5 << 20:
            return False
        rows = []
        for line in ledger.read_text(encoding='utf-8').splitlines():
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if isinstance(row, dict):
                rows.append(row)
        if _linked(work, media) or not (Path(work) / media).resolve().is_relative_to(Path(work).resolve()):
            return False
        here = print_of(Path(work) / media)
    except (OSError, ValueError):
        return False
    for _ in range(5):
        row = next((r for r in reversed(rows) if r.get('print') == here), None)
        try:
            if row is None or not abs(float(row['src_s']) - float(row['out_s'])) <= 0.05:
                return False
        except (KeyError, TypeError, ValueError):
            return False
        src = str(row.get('src') or '').replace('\\', '/')
        try:
            if _linked(work, src) or not (Path(work) / src).resolve().is_relative_to(Path(work).resolve()):
                return False
            # 原录音可能已经换成同名的另一份，它的转写不能算到这份修过音的头上
            if not still(Path(work) / media, row, 'output_sha256', 'print') or not still(Path(work) / src, row, 'source_sha256', 'source_print'):
                return False
            if src == wanted:
                return True
            media, here = src, print_of(Path(work) / src)
        except (OSError, ValueError):
            return False
    return False


def timeline_map(work, ep, media):
    """时间线上放着这份录音的那几段：[(录音起, 录音止, 时间线起, 倍速)]。读 时间线/集名.json（creator-timeline 格式）。"""
    path = work / '时间线' / f'{ep}.json'
    if not re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]{1,80}', ep) or not path.is_file():
        raise Bad(f'找不到 时间线/{ep}.json。--ep 写集名，就是 cut new 时起的那个名字。')
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        raise Bad(f'时间线/{ep}.json 读不出来。')
    spans, known = [], {}
    for t in doc.get('tracks') or []:
        if not sync.audible(t, track=True) or t.get('kind') != 'audio':
            continue
        for c in t.get('clips') or []:
            try:
                if not sync.audible(c):
                    continue
                m = str(c.get('media') or '')
                if m not in known:
                    known[m] = same_voice(work, m, media)
                if not known[m]:
                    continue
                speed = float(c.get('speed') or 1)
                a, dur, at = float(c.get('in') or 0), float(c['duration']), float(c['start'])
            except (TypeError, ValueError, KeyError, AttributeError):
                continue
            if all(math.isfinite(v) for v in (a, dur, at, speed)) and dur > 0 and speed > 0:
                spans.append((a, a + dur * speed, at, speed))
    if not spans:
        raise Bad(f'时间线/{ep}.json 上没有放着 {media} 的段。先照口播单子 cut add 集名 --rows 口播单子.tsv --track 口播轨 --packed 放上，再运行这一条。')
    return sorted(spans, key=lambda s: s[2])


def place(spans, s, slack=0.35):
    """原录音第 s 秒在时间线上是第几秒。落在两段之间的缝里（入点卡在下刀点上，比第一个字晚了一点；出点早了一点）时，
    挪到 slack 秒以内最近的那一头；再远就是没放上去，回 None。"""
    near = None
    for a, b, at, speed in spans:
        if a - 1e-3 <= s <= b + 1e-3:
            return at + (min(max(s, a), b) - a) / speed
        gap = a - s if s < a else s - b
        if gap <= slack and (near is None or gap < near[0]):
            near = (gap, at if s < a else at + (b - a) / speed)
    return near[1] if near else None


def tidy(cues):
    """字幕一条接一条：按开始排好，每条结束不晚过下一条开始（cut subs 不收互相重叠的字幕）。"""
    cues = sorted(cues)
    out = []
    for k, (a, b, t) in enumerate(cues):
        if k + 1 < len(cues):
            b = min(b, cues[k + 1][0])
        if b - a >= 0.05:
            out.append((a, b, t))
    return out


def pieces(text, size):
    """一句字幕按字数断成几条：先在标点处断，还长就平分。"""
    parts = [p.strip(TAIL_PUNCT) for p in re.split(r'(?<=[，。、；：,;:!?！？])', text)]
    parts = [p for p in parts if p]
    out = []
    for p in parts:
        if out and len(out[-1]) + len(p) <= size:
            out[-1] += ' ' + p if p.isascii() and out[-1].isascii() else p
        else:
            out.append(p)
    final = []
    for p in out:
        k = math.ceil(len(p) / size)
        final += _even(p, k, size) if k > 1 else [p]
    return final or [text.strip(TAIL_PUNCT)]


AFTER = set('的了着过呢吧啊吗呀嘛哦么们')     # 断在这些字后面（「地」「得」不在里面：一步一步地 / 预测、跑得 / 快 都是拆开了连着的两半）
BEFORE = set('在和跟把被从到对向就都也还又才却但可而所因如说让给是然')   # 断在这些字前面
# 字卡断行：一句断成两行时，断在主语和谓语之间比断在副词后面好读。
# 副词紧挨着后面那个字时不在中间断，断到副词前面去；量词和后面的名词、「听起来」这种带趋向补语的词也不拆开。
ADVERBS = ('全部', '全都', '一直', '已经', '其实', '确实', '总是', '正在', '仍然', '依然', '还是', '就是', '只是', '都', '也', '就', '还', '才', '只', '正', '全', '总', '最', '很', '太', '更', '再')
MEASURES = ('一个', '两个', '这个', '那个', '每个', '某个', '下一个', '上一个', '一种', '这种', '那种', '一些', '这些', '那些', '一位', '一次', '一条', '一点')
BOUND = ('起来', '出来', '下去', '上来', '过来', '进去', '出去', '下来', '上去', '回来', '过去')


def _even(p, k, size):
    """没有标点的长句断成 k 条：在平分点前后五个字里挑好断的地方（虚词前后），不劈开英文词和数字，每条不超过 size 个字。
    原来照字数硬平分，把「布丁」这类两个字的词劈到两条字幕上。"""
    def bad(c):
        head, tail = p[:c], p[c:]
        if any(tail.startswith(w) and not head.endswith(w[0]) for w in ADVERBS if len(w) > 1) and not any(head.endswith(m) for m in MEASURES):
            worse = 0   # 断在「全部」「已经」这类副词前面
        else:
            worse = 0 if (p[c - 1] in AFTER or p[c] in BEFORE) else 2
        if p[c] in BEFORE and any(head.endswith(w) for w in ADVERBS):
            worse = max(worse, 1.5)   # 「全部 / 是」「都 / 在」：副词和它修饰的那个字拆开了
        if any(head.endswith(m) for m in MEASURES):
            worse = max(worse, 1.5)   # 「三只 / 小猫」「一杯 / 热咖啡」：量词和后面的名词拆开了
        if any(tail.startswith(b) for b in BOUND) or any(head.endswith(w[:k]) and tail.startswith(w[k:]) for w in ADVERBS + MEASURES + BOUND if len(w) > 1 for k in range(1, len(w))):
            worse = max(worse, 4)   # 劈开了「听 / 起来」「全 / 部」「一 / 个」这种词
        if p[c - 1] in '地得' and worse == 2:
            worse = 1   # 「一步一步地 / 预测」不算好断点，但比劈开一个词强
        for L in (1, 2):   # 叠词（一步一步、慢慢、一点一点）中间不断
            if any(p[i:i + L] == p[i + L:i + 2 * L] and i < c < i + 2 * L for i in range(max(0, c - 2 * L + 1), c)):
                worse = max(worse, 4)
        if len(head.strip()) < 3 or len(tail.strip()) < 3:
            worse += 2   # 甩出一截一两个字的（「猫 / 是很会睡觉的……」）
        if p[c] in '地得的了着过':
            worse = max(worse, 4)   # 这几个字粘着前面，不放在一行的开头（「一步一步 / 地预测」）
        if p[c - 1].isascii() and p[c - 1].isalnum() and p[c].isascii() and p[c].isalnum():
            worse += 100
        return worse
    def plan(n):
        cuts, last, cost = [], 0, 0
        for j in range(1, n):
            target = round(len(p) * j / n)
            lo, hi = max(last + 2, target - 5, len(p) - size * (n - j)), min(last + size, target + 5, len(p) - 2)
            best = min(range(lo, hi + 1), key=lambda c: (bad(c) + abs(c - target) / 2, bad(c))) if lo <= hi else target
            cost += bad(best) if lo <= hi else 100
            cuts.append(best)
            last = best
        return cost, [p[a:b] for a, b in zip([0] + cuts, cuts + [len(p)]) if p[a:b]]
    cost, got = plan(k)
    if cost >= 2 and len(p) / (k + 1) >= 5:   # 刚好塞满、没处好断时，多断一条换个好断的地方
        more, alt = plan(k + 1)
        if more < cost:
            return alt
    return got


def stamp(s):
    ms = max(0, round(s * 1000))
    return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'


def shot(given):
    """画面那一格拆成 (文件, 从第几秒)：「片源.mkv@312.5」是视频从第 312.5 秒起用；没写 @ 的从 0 起。"""
    given = given.strip().strip('"')
    name, at, second = given.rpartition('@')
    try:
        start = float(second) if at else 0.0
    except ValueError:
        return given, 0.0
    return (name, start) if at and math.isfinite(start) and start >= 0 else (given, 0.0)


def picture(work, given, kinds=IMAGE + VIDEO, index=None):
    """画面那一格 → 项目里的相对路径；写了路径就认路径，只写文件名就在 素材/ 和 时间线/ 下面找唯一的一个（图片或视频）。找不到回 None。"""
    given = given.strip().strip('"')
    if not given:
        return None
    path = Path(given)
    if '/' in given or '\\' in given:
        if path.is_absolute() or (path.parts and path.parts[0].lower() == '.creator') or _linked(work, path):   # 软件自己的文件和联接出去的不认
            return None
        full = (work / path)
        try:
            full = full.resolve()
        except OSError:
            return None
        if not full.is_relative_to(work.resolve()) or not full.is_file():
            return None
        rel = full.relative_to(work.resolve())
        if rel.parts and rel.parts[0].lower() == '.creator':   # 素材/../.creator/… 归一化以后再查一遍
            return None
        return rel.as_posix()
    names = {given.lower()} if path.suffix.lower() in kinds else {given.lower() + e for e in kinds}
    if index is None:
        index = {}
    if not index:
        index[''] = []
        for h in media_files(work, kinds):
            index.setdefault(h.name.lower(), []).append(h)
    hits = [h for name in names for h in index.get(name, ())]   # 00_008_02.PNG、IMG_0001.JPG 这种大写扩展名也认
    return hits[0].relative_to(work).as_posix() if len(hits) == 1 else None


def media_files(work, kinds=IMAGE + VIDEO):
    """素材/ 和 时间线/ 下面的图片和视频（不跟符号链接和目录联接、不进 对照/、最多看两万个文件），给出项目里的 Path。"""
    hits, seen, real = [], 0, Path(work).resolve()
    for top in ('素材', '时间线'):
        root = Path(work) / top
        if not root.is_dir() or root.is_symlink() or getattr(os.path, 'isjunction', lambda _p: False)(root):
            continue
        for here, dirs, files in os.walk(root, followlinks=False):   # 不跟符号链接和目录联接，不钻到项目外面去
            dirs[:] = [d for d in dirs if d != '对照' and not os.path.islink(os.path.join(here, d))
                       and not getattr(os.path, 'isjunction', lambda _p: False)(os.path.join(here, d))]
            seen += len(files)
            hits += [Path(here) / f for f in files if Path(f).suffix.lower() in kinds]
            if seen > 20000:
                break
    return [h for h in hits if h.is_file() and not h.is_symlink() and h.resolve().is_relative_to(real)]


def sounds(cell):
    """音效那一格 → [(名字, 比开口早晚几秒)]：sfx:stinger+sfx:impact-cinematic、sfx:riser@-0.5、素材/音效/门.wav；写错的回 (原样, None)。"""
    out = []
    for item in re.split(r'[+＋、，,;；]', cell or ''):
        item = item.strip().strip('"')
        if not item:
            continue
        name, at, shift = item.rpartition('@')
        try:
            value = float(shift) if at else 0.0
        except ValueError:
            out.append((item, None))
            continue
        out.append(((name if at else item).strip(), value if math.isfinite(value) and abs(value) <= 10 else None))
    return out


def seconds_of(path):
    """wav 有多长（秒）；别的格式或读不出来回 None。"""
    import wave
    try:
        with wave.open(str(path), 'rb') as w:
            rate = w.getframerate()
            return w.getnframes() / rate if rate > 0 else None
    except (OSError, EOFError, wave.Error):
        return None


def lanes(items, gap=0.02):
    """[(放在第几秒, 多长)] 依次排到不重叠的轨上：回每个用第几条（从 1 数）。"""
    ends, got = [], []
    for at, dur in items:
        k = next((j for j, e in enumerate(ends) if e <= at + 1e-6), None)
        if k is None:
            ends.append(0.0)
            k = len(ends) - 1
        ends[k] = at + dur + gap
        got.append(k + 1)
    return got


def track_names(work, ep):
    """这一集已有的声音轨的名字。"""
    try:
        doc = json.loads((Path(work) / '时间线' / f'{ep}.json').read_text(encoding='utf-8'))
        return {str(t.get('name') or '') for t in doc.get('tracks') or [] if isinstance(t, dict) and t.get('kind') == 'audio'}
    except (OSError, ValueError, RecursionError, AttributeError):
        return set()


def near(files, given, size=12):
    """写错的图名（00_008_04）在项目里同一页真有的几格：文件名去掉最后一个 _ 或 - 后面那截相同的，按名字排。"""
    stem = Path(given.strip().strip('"').replace(chr(92), '/')).name
    stem = stem.rsplit('.', 1)[0] if Path(stem).suffix.lower() in IMAGE + VIDEO else stem
    cut = max(stem.rfind('_'), stem.rfind('-'))
    if cut <= 0:
        return []
    head = stem[:cut + 1]
    where = Path(given.strip().strip('"').replace(chr(92), '/')).parent.as_posix()   # 写了路径就只列那个文件夹里的（自动分格和手切的同名）
    keep = (lambda f: f.parent.as_posix().endswith(where)) if where not in ('', '.') else (lambda f: True)
    return sorted({f.stem for f in files if f.stem.startswith(head) and f.stem != stem and keep(f)})[:size]


# material set：一条命令批量改口播表的某几格。
# 没有它时，成员会为改口播表写一堆一次性脚本（常常跑好几次才对，
# 一个就要几分钟）：
# 多是照一张写死的字典改某一列，常常列错位、读写编码出错再改几轮。
SET_COLS = {'句': None, '起': '起', '止': '止', '留': '留', '保留': '留', '字幕': '字幕', '字': '字幕', '画面': '画面', '图': '画面',
            '备注': '备注', '音效': '音效', '拆': '拆', '拆开': '拆'}
KEEP_WORDS = {'是': '是', '留': '是', '保留': '是', '要': '是', '删': '删', '否': '删', '不要': '删', '去掉': '删', '删掉': '删'}
SET_HOW = ('写法：material set 口播表.tsv 列 句=值 [句=值 …] [别的列 句=值 …] [--from 两列表.tsv]。列：留、字幕、画面、音效、备注、起、止。'
           '一句中间说错重来要拆成几截：拆 22=58.4（在原录音 58.4 秒处拆成 22.1、22.2 两行，几刀写 22=58.4/61.2），拆完同一条命令里接着写 留 22.1=删。'
           '句写句号（7）、范围（3-7）、几个（3,5,9）或 全部；同一句拆成了几行，写 7.2 指第 7 句的第 2 行。'
           '值有空格就整段加引号；写 句= 是把这一格清空。--from 读一张「句、值」两列的表，改前面写的那一列。'
           '例：material set 口播表.tsv 留 14,16,21-23=删 画面 1-3=00_001_01 4=00_002_01 字幕 7="新的字幕"')


def _targets(spec, rows_of):
    """'7'、'3-7'、'3,5,9'、'7.2'、'全部' → [(句, 第几行或 None)]。rows_of: 句 → 这一句有几行。"""
    spec = spec.strip()
    if spec in ('全部', '所有', 'all', '*'):
        return [(n, None) for n in rows_of]
    got = []
    for part in re.split(r'[,，、]', spec):
        part = part.strip()
        m = re.fullmatch(r'(\d+)\s*[-~～到]\s*(\d+)', part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if b < a or b - a > 5000:
                raise Bad(f'句的范围 {part} 写反了或太大，写成 3-7 这样。')
            got += [(n, None) for n in range(a, b + 1)]
            continue
        m = re.fullmatch(r'(\d+)(?:\.(\d+))?', part)
        if not m:
            raise Bad(f'看不懂句号「{part}」：写 7、3-7、3,5,9、7.2（第 7 句的第 2 行）或 全部。')
        got.append((int(m.group(1)), int(m.group(2)) if m.group(2) else None))
    return got


def _value(col, value):
    if '\t' in value or '\n' in value or '\r' in value:
        raise Bad(f'{col} 的值里不能有 Tab 或换行。')
    if col == '留':
        v = value.strip()
        if v in KEEP_WORDS:
            return KEEP_WORDS[v]
        m = STOP.fullmatch(v)
        if m and 0 <= float(m.group(1)) <= 10:
            return f'停{m.group(1)}'
        raise Bad(f'留 只认「是」「删」「停0.5」，你写的是「{value}」。')
    if col in ('起', '止'):
        try:
            v = float(value)
        except ValueError:
            raise Bad(f'{col} 要写原录音里的秒数（比如 46.728），你写的是「{value}」。') from None
        if not math.isfinite(v) or v < 0:
            raise Bad(f'{col} 要写 0 或更大的秒数。')
        return f'{v:g}'
    return value.strip()


def split_cells(text, spec, value, words_of=None):
    """拆 22=58.4/61.2：把第 22 句（写 22.2 就是它拆出来的第 2 截）在这几秒处拆成几行，句号不变、起止接上；
    能拿到逐词时间就把字幕按字分到各截，拿不到就整句字幕留在第一截、后面几截空着。回 (新全文, 说明)。"""
    lines = text.splitlines(keepends=True)
    cols, where = None, {}
    for i, line in enumerate(lines):
        body = line.rstrip('\r\n')
        if not body.strip() or body.lstrip().startswith('#'):
            continue
        cells = body.split('\t')
        if cols is None:
            cols = [c.strip().lstrip('\ufeff') for c in cells]
            continue
        try:
            where.setdefault(int(cells[0].strip()), []).append(i)
        except ValueError:
            raise Bad(f'第 {i + 1} 行「句」那一格不是数字，先照原样改回来。') from None
    if cols is None or any(c not in cols for c in ('句', '起', '止', '留', '字幕')):
        raise Bad('这不是口播表：表头要有 句、起、止、留、字幕。')
    targets = _targets(spec, {n: len(v) for n, v in where.items()})
    if len(targets) != 1:
        raise Bad(f'拆 一次写一句：拆 22=58.4，你写的是「{spec}」。')
    n, k = targets[0]
    if n not in where:
        have = sorted(where)
        raise Bad(f'口播表里没有第 {n} 句（有第 {have[0]} 到 {have[-1]} 句）。一处都没改。')
    idx = where[n]
    if k is None and len(idx) > 1:
        raise Bad(f'第 {n} 句已经拆成了 {len(idx)} 行，写 {n}.1、{n}.2 指明拆哪一行。')
    if k is not None and not 1 <= k <= len(idx):
        raise Bad(f'第 {n} 句只有 {len(idx)} 行，没有第 {k} 行。')
    i = idx[(k or 1) - 1]
    body = lines[i].rstrip('\r\n')
    end = lines[i][len(body):] or '\n'
    cells = body.split('\t') + [''] * (len(cols) - len(body.split('\t')))
    try:
        a, b = float(cells[cols.index('起')]), float(cells[cols.index('止')])
        cuts = sorted(float(x) for x in re.split(r'[/,，、]', value) if x.strip())
    except ValueError:
        raise Bad(f'拆 后面写原录音里的秒数，比如 拆 {n}=58.4，几刀写 {n}=58.4/61.2；你写的是「{value}」。') from None
    if not cuts or any(not (a + 0.05 < t < b - 0.05) for t in cuts):
        raise Bad(f'第 {n} 句这一行是 {a:g} 到 {b:g} 秒，拆的秒数要落在这中间（离两头至少 0.05 秒）；你写的是 {value}。')
    edges = [a, *cuts, b]
    words = words_of(n) if words_of else None
    text_col = cols.index('字幕')
    whole = cells[text_col]
    chunks = [''.join(w for s, e, w in words if lo <= (s + e) / 2 < hi)
              for lo, hi in zip(edges, edges[1:])] if words else []
    pieces = caption_parts(whole, chunks)
    if pieces:
        how = '字幕照逐词时间分到了各截'
    else:
        pieces = [whole] + [''] * (len(edges) - 2)
        how = '字幕没法照逐词时间分（改过字或没有逐词时间），整句先留在第一截，后面几截空着，照实际说的补上。要删第一截，字幕会挪到留下的那截'
    new = []
    for lo, hi, piece in zip(edges, edges[1:], pieces):
        row = list(cells)
        row[cols.index('起')], row[cols.index('止')], row[text_col] = f'{lo:g}', f'{hi:g}', piece
        new.append('\t'.join(row) + end)
    lines[i:i + 1] = new
    first = (k or 1)
    names = '、'.join(f'{n}.{first + j}' for j in range(len(new)))
    return ''.join(lines), f'第 {n} 句拆成了 {len(new)} 截（{names}），{how}'


def set_cells(text, changes, words_of=None):
    """text：口播表全文；changes：[(列, 句号写法, 值)]。交回 (新全文, 改动说明行)。哪一处不对就抛 Bad，一处都不改。
    只换那几格，别的行（注释、表头、空行）和换行写法原样留着。「拆」先做，别的格在拆完的表上改（所以同一条命令里能接着写 留 22.1=删）。"""
    split_said = []
    for col, spec, value in changes:
        if SET_COLS.get(col.strip()) == '拆':
            text, said_one = split_cells(text, spec, value, words_of)
            split_said.append(said_one)
    changes = [c for c in changes if SET_COLS.get(c[0].strip()) != '拆']
    if not changes:
        return text, split_said, len(split_said)
    lines = text.splitlines(keepends=True)
    cols, where = None, {}   # where: 句 → [行号…]
    for i, line in enumerate(lines):
        body = line.rstrip('\r\n')
        if not body.strip() or body.lstrip().startswith('#'):
            continue
        cells = body.split('\t')
        if cols is None:
            if cells[0].strip().lstrip('﻿') != '句':
                raise Bad('这不是口播表：第一行表头要从「句」开始（material sheet 出的那种）。')
            cols = [c.strip().lstrip('﻿') for c in cells]
            continue
        try:
            where.setdefault(int(cells[0].strip()), []).append(i)
        except ValueError:
            raise Bad(f'第 {i + 1} 行「句」那一格不是数字，先照原样改回来。') from None
    if cols is None or not where:
        raise Bad('口播表里一句都没有。')
    rows_of = {n: len(v) for n, v in where.items()}
    edits, said, missing = {}, [], []
    for col, spec, value in changes:
        name = SET_COLS.get(col.strip())
        if not name:
            raise Bad(f'口播表没有「{col}」这一列（句 那一列不能改）。{SET_HOW}')
        if name not in cols:
            raise Bad(f'这张口播表的表头没有「{name}」这一列，先在表头加上。')
        v = _value(name, value)
        hit = []
        for n, k in _targets(spec, rows_of):
            if n not in where:
                missing.append(str(n))
                continue
            idx = where[n]
            if k is not None:
                if not 1 <= k <= len(idx):
                    raise Bad(f'第 {n} 句只有 {len(idx)} 行，没有第 {k} 行。')
                idx = [idx[k - 1]]
            elif name in ('起', '止') and len(idx) > 1:
                raise Bad(f'第 {n} 句拆成了 {len(idx)} 行，改{name}要写 {n}.1、{n}.2 指明哪一行。')
            for i in idx:
                edits[(i, cols.index(name))] = v
            hit.append(spec if k is None else f'{n}.{k}')
        if hit:
            shown = v if len(v) <= 24 else v[:24] + '…'
            said.append(f'{name} {",".join(dict.fromkeys(hit))} 改成「{shown}」' if v else f'{name} {",".join(dict.fromkeys(hit))} 清空')
    if missing:
        have = sorted(where)
        raise Bad(f'口播表里没有第 {"、".join(dict.fromkeys(missing))} 句（有第 {have[0]} 到 {have[-1]} 句）。一处都没改。')
    changed = 0
    for (i, c), v in edits.items():
        body = lines[i].rstrip('\r\n')
        end = lines[i][len(body):]
        cells = body.split('\t')
        cells += [''] * (len(cols) - len(cells))
        if cells[c] != v:
            cells[c] = v
            changed += 1
        lines[i] = '\t'.join(cells) + end
    for n in sorted({n for n, rows in where.items() for i, c in edits if len(rows) > 1 and i in rows and cols[c] == '留'}):
        said += _caption_stays(lines, cols, n, where[n])
    return ''.join(lines), split_said + said, changed + len(split_said)


def _caption_stays(lines, cols, n, rows):
    """一句拆成几截，整句字幕写在删掉的那截、留下的几截都空着：字幕挪到留下的第一截，不跟着声音一起丢。"""
    keep, text = cols.index('留'), cols.index('字幕')
    table = [lines[i].rstrip('\r\n').split('\t') for i in rows]
    table = [cells + [''] * (len(cols) - len(cells)) for cells in table]
    left = [k for k, cells in enumerate(table) if cells[keep].strip() != '删']
    full = [k for k, cells in enumerate(table) if cells[text].strip()]
    if not left or len(full) != 1 or full[0] in left:
        return []
    a, b = full[0], left[0]
    table[b][text], table[a][text] = table[a][text], ''
    for k in (a, b):
        body = lines[rows[k]].rstrip('\r\n')
        lines[rows[k]] = '\t'.join(table[k]) + lines[rows[k]][len(body):]
    return [f'第 {n} 句的字幕原来写在删掉的 {n}.{a + 1}，已原样挪到留下的 {n}.{b + 1}，请照留下的话核对']


def fixed_captions(table, before, after):
    """Change only unedited captions. Preserve cuts, switches, omissions, comments and line endings."""
    def caption(row):
        return re.sub(r'\s+', ' ', str(row.get('text', ''))).strip().rstrip(TAIL_PUNCT)

    changes = {i: (caption(a), caption(b)) for i, (a, b) in enumerate(zip(before, after), 1)
               if caption(a) != caption(b)}
    if not changes:
        return None
    entries = read(table)
    lines = table.read_bytes().decode('utf-8').splitlines(keepends=True)
    header = next(line.lstrip('\ufeff') for line in lines if line.lstrip('\ufeff').strip()
                  and not line.lstrip('\ufeff').lstrip().startswith('#'))
    column = [h.strip() for h in header.split('\t')].index('字幕')
    by_number = {}
    for entry in entries:
        by_number.setdefault(entry['n'], []).append(entry['line'] - 1)
    for n, (old, new) in changes.items():
        locations = by_number.get(n, [])
        if len(locations) != 1:
            raise Bad(f'口播表第 {n} 句已拆分或找不到。请用 material set 按行改字幕，保留选遍和刀口。')
        j = locations[0]
        line = lines[j].rstrip('\n\r')
        cells = line.split('\t')
        if column >= len(cells) or cells[column].strip() not in (old, new):
            raise Bad(f'口播表第 {n} 句的字幕另有改动。请用 material set 按行核对后再改。')
        cells[column] = new
        lines[j] = '\t'.join(cells) + lines[j][len(line):]
    return ''.join(lines)
