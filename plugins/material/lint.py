"""口播表一次核全：material set、build 把整张表的毛病一次列出来，每条写第几句、表里第几行、哪条规矩、现在写的、合法范围和建议值；
对过稿的表报「漏」「多」时说清漏在哪一句、那一句现在是删还是留、和哪一句是同一段话说了两遍、像不像转写认错，给出能照抄的 material set、material fix。

「跑出了这一句附近」「拆的秒数要落在这中间」「止要比起大」这几种一次只报一条的话，模型会改一处、撞下一处；只说「漏」不说在哪一句，模型也很难想到用 material fix 改转写认错的英文词。"""
from bisect import bisect_left
from difflib import SequenceMatcher

from . import collate, sheet

SHOW = 40   # 回话里最多列几条（再多就说还有几条，改完这些再跑）


def labels_of(text):
    """口播表全文 → {表里第几行: 句号写法}；同一句拆成几行的写 7.2（material set 认的写法）。"""
    rows, count = [], {}
    head = False
    for no, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        if not head:
            head = True
            continue
        n = line.split('\t')[0].strip()
        rows.append((no, n))
        count[n] = count.get(n, 0) + 1
    out, seen = {}, {}
    for no, n in rows:
        seen[n] = seen.get(n, 0) + 1
        out[no] = n if count[n] == 1 else f'{n}.{seen[n]}'
    return out


def line_of(p, labels=None):
    lab = (labels or {}).get(p['line'], str(p['n']))
    head = f'表里第 {p["line"]} 行' if p['n'] == '?' else f'第 {lab} 句（表里第 {p["line"]} 行）'
    out = f'{head}「{p["col"]}」：{p["rule"]}，现在是「{p["now"]}」，合法范围 {p["allowed"]}'
    return out + (f'，建议 {p["fix"]}。' if p.get('fix') is not None else '。')


def set_line(rel, fixes, labels):
    """照毛病的建议值拼一条 material set。"""
    by = {}
    for p in fixes:
        by.setdefault(p['col'], []).append(f'{labels.get(p["line"], p["n"])}={p["fix"]}')
    return f'material set "{rel}" ' + ' '.join(f'{col} {" ".join(v)}' for col, v in by.items())


def report(problems, rel, text=''):
    labels = labels_of(text) if text else {}
    lines = [f'{rel} 有 {len(problems)} 处不合规矩，下面一次列全，全改好以后再运行：']
    lines += ['  ' + line_of(p, labels) for p in problems[:SHOW]]
    if len(problems) > SHOW:
        lines.append(f'  另外还有 {len(problems) - SHOW} 处同类的，先改上面这些。')
    fixes = [p for p in problems if p.get('fix') is not None and p['n'] != '?']
    if fixes:
        lines.append(f'其中 {len(fixes)} 处有建议值：原命令加 --fix 就照建议改好再核一遍；或者照抄 {set_line(rel, fixes, labels)}')
    return '\n'.join(lines)


def audit(rows, entries):
    """build 的规矩在整张表上核一遍（转写 rows、sheet.read 读出的 entries），一次交回全部毛病，不在第一条停。"""
    out = []
    groups = {}
    for e in entries:
        groups.setdefault(e['n'] - 1, []).append(e)
    start = [float(r.get('start', 0)) for r in rows]
    end = [float(r.get('end', 0)) for r in rows]
    for i, parts in sorted(groups.items()):
        if not 0 <= i < len(rows):
            out += [sheet.problem(e['line'], e['n'], '句', '句号超出了转写的句数，照原样留着那一格', e['n'], f'1 到 {len(rows)}') for e in parts]
            continue
        if len(parts) > 1:
            out += _split(rows, i, sorted(parts, key=lambda e: e['start']))
            continue
        e = parts[0]
        if abs(e['start'] - start[i]) <= 1e-3 and abs(e['end'] - end[i]) <= 1e-3:
            continue
        lo, hi = max(0, i - 2), min(len(rows) - 1, i + 2)
        near = (start[lo] - 0.5, end[hi] + 0.5)
        allowed = f'{near[0]:.1f} 到 {near[1]:.1f} 秒（这句和前后各两句）'
        rule = '起止跑出了这一句附近（要把更远的话接进来，就把那几句的「留」写成「是」）'
        s, t = max(e['start'], near[0]), min(e['end'], near[1])
        ok = t > s
        if e['start'] < near[0]:
            out.append(sheet.problem(e['line'], e['n'], '起', rule, f'{e["start"]:g}', allowed, f'{s:.3f}' if ok else f'{start[i]:.3f}'))
        if e['end'] > near[1]:
            out.append(sheet.problem(e['line'], e['n'], '止', rule, f'{e["end"]:g}', allowed, f'{t:.3f}' if ok else f'{end[i]:.3f}'))
        if e['start'] >= near[0] and e['end'] <= near[1]:
            spans = [w for k in range(lo, hi + 1) for w in sheet.word_spans(rows[k])]
            if sheet.snap(e['end'], spans, 1) <= sheet.snap(e['start'], spans, 0):
                out.append(sheet.problem(e['line'], e['n'], '止', '起止吸到词缝以后一个字都不剩', f'起 {e["start"]:g}、止 {e["end"]:g}',
                                         f'起止之间至少包住一个字（这句原来是 {start[i]:.3f} 到 {end[i]:.3f}）', f'{end[i]:.3f}' if end[i] > e['start'] else None))
    return out


def _split(rows, i, parts):
    """同一句写了几行（拆成几截）：一截接一截不重叠、都在这一句附近、吸到字缝以后还有字。"""
    out = []
    lo = float(rows[max(0, i - 1)].get('start', 0)) - 0.5
    hi = float(rows[min(len(rows) - 1, i + 1)].get('end', 0)) + 0.5
    allowed = f'{lo:.1f} 到 {hi:.1f} 秒（这句和前后各一句）'
    spans = sheet.word_spans(rows[i])
    for a, b in zip(parts, parts[1:]):
        if b['start'] < a['end'] - 1e-3:
            out.append(sheet.problem(b['line'], b['n'], '起', f'同一句拆成的几行要照说话先后一截接一截不重叠（上一截表里第 {a["line"]} 行到 {a["end"]:g} 秒）',
                                     f'{b["start"]:g}', f'{a["end"]:g} 或更大', f'{a["end"]:g}' if a['end'] < b['end'] else None))
    for e in parts:
        if e['start'] < lo:
            out.append(sheet.problem(e['line'], e['n'], '起', '拆出来的一截跑出了这一句附近', f'{e["start"]:g}', allowed, f'{lo:.3f}' if lo < e['end'] else None))
        if e['end'] > hi:
            out.append(sheet.problem(e['line'], e['n'], '止', '拆出来的一截跑出了这一句附近', f'{e["end"]:g}', allowed, f'{hi:.3f}' if hi > e['start'] else None))
        if lo <= e['start'] < e['end'] <= hi and sheet.snap(e['end'], spans, 1) <= sheet.snap(e['start'], spans, 0):
            out.append(sheet.problem(e['line'], e['n'], '止', '拆出来的一截吸到字缝以后一个字都不剩', f'起 {e["start"]:g}、止 {e["end"]:g}', '起止之间至少包住一个字'))
    return out


def check(path, rows=None, *, text=None):
    """读表加核规矩：(读通的行, 全部毛病)。rows 是转写（拿不到就只核格式）；止比起小这类没建议值的，有转写时建议改回这句原来的秒数。"""
    problems = []
    entries = sheet.read(path, problems, text=text)
    if rows:
        count = {}
        for e in entries:
            count[e['n']] = count.get(e['n'], 0) + 1
        more = []
        for p in problems:
            n = p['n']
            if p.get('fix') is None and p['col'] in ('起', '止') and isinstance(n, int) and 1 <= n <= len(rows) and count.get(n, 0) == 0:
                s0, e0 = float(rows[n - 1].get('start', 0)), float(rows[n - 1].get('end', 0))
                p['allowed'] += f'（这句转写原来是 {s0:.3f} 到 {e0:.3f}）'
                s, e = p.get('given') or (None, None)
                if s is None or e0 > s:   # 改回这句原来的止就对了
                    p['fix'] = f'{(s0 if p["col"] == "起" else e0):.3f}'
                elif s0 < e:   # 起写错了：改回原来的起
                    p.update(col='起', fix=f'{s0:.3f}')
                else:   # 两格都改回原来的
                    p['fix'] = f'{e0:.3f}'
                    more.append(dict(p, col='起', fix=f'{s0:.3f}'))
        problems += more
        problems += audit(rows, entries)
    problems.sort(key=lambda p: p['line'])
    return entries, problems


def apply(text, problems):
    """照毛病里的建议值改表（--fix）：只改那几格，别的行和换行写法原样留着。交回 (新全文, 改了哪几条)。"""
    lines = text.splitlines(keepends=True)
    cols = None
    for line in lines:
        body = line.rstrip('\r\n')
        if body.strip() and not body.lstrip().startswith('#'):
            cols = [c.strip().lstrip('﻿') for c in body.split('\t')]
            break
    done = []
    for p in problems:
        if p.get('fix') is None or cols is None or p['col'] not in cols or not 1 <= p['line'] <= len(lines):
            continue
        body = lines[p['line'] - 1].rstrip('\r\n')
        end = lines[p['line'] - 1][len(body):]
        cells = body.split('\t')
        cells += [''] * (len(cols) - len(cells))
        cells[cols.index(p['col'])] = p['fix']
        lines[p['line'] - 1] = '\t'.join(cells) + end
        done.append(p)
    return ''.join(lines), done


# ---- 对过稿的表报「漏」「多」时说清在哪 ----

def _chars(raw):
    """转写里每个字（去掉标点）：[(中点, 起, 止, 字)]，按中点排。和 collate.heard 用同一把尺（词的中点落在保留段里才算留下）。"""
    out = []
    for r in raw:
        for w in r.get('words') or [dict(w=r.get('text', ''), s=r.get('start', 0), e=r.get('end', 0))]:
            try:
                s, e = float(w['s']), float(w['e'])
            except (KeyError, TypeError, ValueError):
                continue
            for c in collate.norm(str(w.get('w', ''))):
                out.append(((s + e) / 2, s, e, c))
    out.sort(key=lambda c: c[0])
    return out


def _common(a, b, back=False):
    n = 0
    while n < min(len(a), len(b)) and (a[-1 - n] == b[-1 - n] if back else a[n] == b[n]):
        n += 1
    return n


def _ascii_word(seq, i, j):
    """seq[i:j] 里（或紧挨着）的那个英文词，只取英文字母和数字那一截。"""
    k = next((k for k in range(i, max(i + 1, j)) if k < len(seq) and seq[k].isascii() and seq[k].isalnum()), None)
    if k is None:
        return ''
    a, b = k, k + 1
    while a > 0 and seq[a - 1].isascii() and seq[a - 1].isalnum():
        a -= 1
    while b < len(seq) and seq[b].isascii() and seq[b].isalnum():
        b += 1
    return seq[a:b]


class Where:
    """一张对过稿的表：转写的字、表里每行（句号写法、留没留、起止）、保留下来的录音段。"""

    def __init__(self, raw, entries, spans, labels, rel, shown):
        self.chars = _chars(raw)
        self.times = [c[0] for c in self.chars]
        self.full = ''.join(c[3] for c in self.chars)
        self.entries, self.spans, self.labels, self.rel, self.shown = entries, spans, labels, rel, shown
        self.kept = [c for a, b in spans for c in self.chars[bisect_left(self.times, a):bisect_left(self.times, b)]]
        self.actual = ''.join(c[3] for c in self.kept)

    def lab(self, e):
        return self.labels.get(e['line'], str(e['n']))

    def said(self, e):
        return ''.join(c[3] for c in self.chars[bisect_left(self.times, e['start']):bisect_left(self.times, e['end'])])

    def covering(self, s, t):
        mid = [c[0] for c in self.chars[bisect_left(self.times, s):bisect_left(self.times, t) + 1] if s - 1e-3 <= c[0] <= t + 1e-3]
        return [e for e in self.entries if any(e['start'] <= m < e['end'] for m in mid)]

    def alike(self, a, b):
        x, y = self.said(a), self.said(b)
        return bool(x and y) and SequenceMatcher(None, x, y).ratio() >= 0.6

    def runs(self, r, twin):
        """r（要补回的那遍）和 twin（留着的另一遍）后面挨着的几行也是两遍一一对应时（同一句后半截跟着又说了一遍），跟着一起换，免得留下的话前后颠倒。"""
        out, order = [], self.entries
        a, b = order.index(r) + 1, order.index(twin) + 1
        while a < len(order) and b < len(order) and order[a] is not twin and order[b] is not r:
            x, y = order[a], order[b]
            if x['keep'] or not y['keep'] or not self.alike(x, y):
                break
            out += [('留', f'{self.lab(x)}=是'), ('留', f'{self.lab(y)}=删')]
            a, b = a + 1, b + 1
        return out

    def trial(self, target, chosen):
        """把 self.cmds 里的改法（留、起、止）套到表行上，再比一次对稿：还剩几处差异；套不上回 None。"""
        rows = [dict(e) for e in self.entries]
        for col, v in self.cmds:
            name, _eq, value = v.partition('=')
            hit = [e for e, o in zip(rows, self.entries) if self.lab(o) == name]
            if not hit:
                return None
            for e in hit:
                if col == '留':
                    e['keep'] = value != '删'
                else:
                    e['start' if col == '起' else 'end'] = float(value)
        kept = sorted((e for e in rows if e['keep']), key=lambda e: (e['n'], e['start']))
        actual = ''.join(c[3] for e in kept for c in self.chars[bisect_left(self.times, e['start']):bisect_left(self.times, e['end'])])
        self.tried = actual
        return collate.added(target, chosen, actual)

    def inside(self, c):
        return any(a <= c[0] < b for a, b in self.spans)

    def near_gap(self, k):
        """保留下来的录音里第 k 个字前后挨着的表行（留着的）。"""
        got = []
        for c in self.kept[max(0, k - 1):k + 1]:
            got += [e for e in self.entries if e['keep'] and e['start'] <= c[0] < e['end'] and e not in got]
        return got

    def gap(self, k):
        """保留录音里第 k 个字前后：(前面留着的到原录音第几秒, 后面留着的从第几秒起)。"""
        if not self.kept:
            return 0.0, 0.0
        a = self.kept[k - 1][2] if k > 0 else self.kept[0][1]
        b = self.kept[k][1] if k < len(self.kept) else a
        return a, max(a, b)

    def misheard(self, seq, i, j, t):
        """文稿这里是英文词、转写里离得近的英文词拼法不一样：多半是转写认错，回 (转写的, 文稿的)。"""
        word = _ascii_word(seq, i, j)
        if not word or not any(c.isalpha() for c in word):
            return None
        best = None
        k = 0
        while k < len(self.full):
            if self.full[k].isascii() and self.full[k].isalnum():
                m = k
                while m < len(self.full) and self.full[m].isascii() and self.full[m].isalnum():
                    m += 1
                tok = self.full[k:m]
                if (t is None or abs(self.chars[k][0] - t) <= 20) and tok != word:
                    r = SequenceMatcher(None, tok, word).ratio()
                    if r >= 0.5 and (best is None or r > best[0]):
                        best = (r, tok)
                k = m
            else:
                k += 1
        return (best[1], word) if best else None

    def missing(self, x, seq, i, j, k, word=None):
        """漏了 x（文稿 seq[i:j]，保留录音里第 k 个字的位置）：录音里哪儿还有它、在哪一行、现在留没留，怎么补。
        挑录音里哪一处：前后文和文稿对得上的字多、离缺口近的；一样时取后一遍（重说多半后一遍是对的）。"""
        left, right = seq[max(0, i - 6):i], seq[j:j + 6]
        g0, g1 = self.gap(k)
        t = (g0 + g1) / 2
        src = '文稿' if word is None else '原先按稿选好的录音'
        at = f'该接在原录音 {g0:.1f} 秒处' if g1 - g0 < 0.05 else f'前面留着的说到原录音 {g0:.1f} 秒，后面留着的从 {g1:.1f} 秒起'
        say = f'漏「{x}」（{src}「{left}【{x}】{right}」；{at}）'
        best, at = None, self.full.find(x)
        while at != -1 and x:
            occ = self.chars[at:at + len(x)]
            if sum(self.inside(c) for c in occ) * 2 <= len(occ):
                ctx = _common(self.full[:at], left, back=True) + _common(self.full[at + len(x):], right)
                away = max(0.0, g0 - occ[-1][0], occ[0][0] - g1)
                score = ctx - away / 10
                if (len(x) > 1 or ctx > 0) and (best is None or score >= best[0]):
                    best = (score, occ)
            at = self.full.find(x, at + 1)
        cmds, notes = [], []
        if best:
            occ = best[1]
            s, e = occ[0][1], occ[-1][2]
            rows = self.covering(occ[0][0], occ[-1][0])
            if not rows:
                notes.append(f'原录音 {s:.2f} 到 {e:.2f} 秒说了「{x}」，表里没有哪一行包住它，把那一行加回来（照原样复制相邻那句改起止）')
            for r in rows:
                if not r['keep']:
                    notes.append(f'原录音 {s:.2f} 秒在第 {self.lab(r)} 句（表里第 {r["line"]} 行，现在是删）「{self.said(r)[:24]}」里')
                    cmds.append(('留', f'{self.lab(r)}=是'))
                    for twin in self.near_gap(k):
                        if twin is not r and self.alike(r, twin):
                            notes.append(f'它和留着的第 {self.lab(twin)} 句「{self.said(twin)[:24]}」是同一段话说了两遍，留一遍就够')
                            cmds.append(('留', f'{self.lab(twin)}=删'))
                            cmds += self.runs(r, twin)
                elif s < r['start']:
                    notes.append(f'第 {self.lab(r)} 句（表里第 {r["line"]} 行）的起 {r["start"]:g} 晚过了原录音 {s:.2f} 秒说的「{x}」')
                    cmds.append(('起', f'{self.lab(r)}={s:.3f}'))
                elif e > r['end']:
                    notes.append(f'第 {self.lab(r)} 句（表里第 {r["line"]} 行）的止 {r["end"]:g} 早过了原录音 {e:.2f} 秒说的「{x}」')
                    cmds.append(('止', f'{self.lab(r)}={e:.3f}'))
        wrong = self.misheard(*(word or (seq, i, j)), t)
        out = say + '：' + ('；'.join(notes) if notes else '录音里别处也没有原样的这几个字')
        if cmds:
            out += '。要补回就照抄：' + self.set_cmd(cmds)
        if wrong:
            out += (f'。文稿这里是「{wrong[1]}」，转写写成「{wrong[0]}」，多半是转写认错：先 material fix {self.shown} {wrong[0]}={wrong[1]}'
                    f'（大小写照文稿写），再用原来的 material sheet 命令加 --replace 重出表')
        elif not best:
            out += '。要是真没念，就写进交付说明的「需补录」，不要往字幕里补'
        return out + '。'

    def extra(self, y, k, l):
        """多了 y（保留录音里第 k 到 l 个字）：在留着的哪一行里，怎么去掉。"""
        occ = self.kept[k:l]
        if not occ:
            return f'多「{y}」。'
        rows = [r for r in self.covering(occ[0][0], occ[-1][0]) if r['keep']]
        cmds, notes = [], []
        for r in rows:
            said = self.said(r)
            notes.append(f'在第 {self.lab(r)} 句（表里第 {r["line"]} 行，留着）「{said[:24]}」里')
            if len(said) <= len(y) + 1:
                cmds.append(('留', f'{self.lab(r)}=删'))
            elif occ[0][0] - r['start'] < r['end'] - occ[-1][0] and l < len(self.kept):
                cmds.append(('起', f'{self.lab(r)}={self.kept[l][1]:.3f}'))
            elif k > 0:
                cmds.append(('止', f'{self.lab(r)}={self.kept[k - 1][2]:.3f}'))
        out = f'多「{y}」（保留录音第 {occ[0][1]:.1f} 秒）：' + ('；'.join(notes) or '表里没找到包住它的行')
        return out + ('。要去掉就照抄：' + self.set_cmd(cmds) if cmds else '') + '。'

    def set_cmd(self, cmds, keep=True):
        if keep:   # 记下每条的改法，explain 最后合成一条试算
            self.cmds = getattr(self, 'cmds', []) + [c for c in cmds if c not in getattr(self, 'cmds', [])]
        by = {}
        for col, v in cmds:
            if v not in by.setdefault(col, []):
                by[col].append(v)
        return f'material set "{self.rel}" ' + ' '.join(f'{col} {" ".join(v)}' for col, v in by.items())


def _pos(seq, actual, x, y):
    for op, i, j, k, l in SequenceMatcher(None, seq, actual, autojunk=False).get_opcodes():
        if op != 'equal' and seq[i:j] == x and actual[k:l] == y:
            return i, j, k, l
    return None


def _in_target(target, chosen, i, j):
    """chosen 里的 [i, j) 对到文稿上是哪几个字：(target, a, b)，找英文词认错时用文稿的拼法。"""
    a = b = None
    for op, t0, t1, c0, c1 in SequenceMatcher(None, target, chosen, autojunk=False).get_opcodes():
        if a is None and c1 > i:
            a = t0 + (i - c0 if op == 'equal' else 0)
        if c1 >= j:
            b = t0 + (j - c0 if op == 'equal' else t1 - t0)
            break
    a = 0 if a is None else a
    return target, a, max(a, b if b is not None else a)


def explain(target, chosen, raw, entries, spans, labels, rel, shown, label='保留录音'):
    """保留下来的录音比对稿时多出来的差异，一条一句说清在哪、怎么改；没有新增差异回 ''，长度异常回 None（照 collate.check 的原话报）。"""
    where = Where(raw, entries, spans, labels, rel, shown)
    added = collate.added(target, chosen, where.actual)
    if added is None:
        return None
    if not added:
        return ''
    lines = [f'{label}与文稿相比新增 {sum(added.values())} 处差异，下面一次列全：']
    for (kind, x, y), _n in list(added.items())[:12]:
        hit = _pos(target, where.actual, x, y)
        seq = target
        if hit is None:
            hit, seq = _pos(chosen, where.actual, x, y), chosen
        i, j, k, l = hit or (0, 0, max(0, where.actual.find(y)) if y else 0, 0)
        if kind == '漏':
            lines.append('  ' + where.missing(x, seq, i, j, k, None if seq is target else _in_target(target, chosen, i, j)))
        elif kind == '多':
            lines.append('  ' + where.extra(y, k, l if hit else k + len(y)))
        else:
            wrong = (y, x) if y and where.full.count(y) else None
            lines.append(f'  异读，文稿「{x}」，留下的录音转写是「{y}」' + (f'：转写认错就 material fix {shown} {wrong[0]}={wrong[1]}，真念错了就留另一遍' if wrong else '') + '。')
    cmds = getattr(where, 'cmds', [])
    if cmds:   # 几条的改法合成一条，软件先按留着的句子试算一遍，照实说能不能过
        left = where.trial(target, chosen)
        rest = '、'.join(f'{k}「{x or y}」' for k, x, y in list(left or {})[:3])
        for _k, x, y in list(left or {})[:3]:   # 试算后剩下的：英文词拼法和文稿不一样的，点出 material fix
            hit = _pos(target, where.tried, x, y) or _pos(chosen, where.tried, x, y)
            wrong = hit and where.misheard(*_in_target(target, chosen, hit[0], hit[1]) if not _pos(target, where.tried, x, y) else (target, hit[0], hit[1]), None)
            if wrong and not any(f'{wrong[0]}={wrong[1]}' in t for t in lines):
                lines.append(f'  剩下的「{x or y}」：文稿是「{wrong[1]}」，转写写成「{wrong[0]}」，多半是转写认错：material fix {shown} {wrong[0]}={wrong[1]}（大小写照文稿写），再用原来的 material sheet 命令加 --replace 重出表。')
        lines.append(('几条合在一起照抄：' if len(cmds) > 1 else '照抄：') + where.set_cmd(cmds, keep=False) + (
            '（这条没能试算，改完再运行一次看）。' if left is None else
            '（软件按这条试算过，改完保留录音能过核对）。' if not left else
            f'（软件按这条试算过，改完还剩 {sum(left.values())} 处：{rest}'
            + ('，照上面说的先 material fix 改转写再出表' if any('material fix' in t for t in lines) else '，改完再运行一次看那几处在哪') + '）。'))
    return '\n'.join(lines)


def explain_subtitles(target, chosen, entries, labels, rel):
    """字幕比对稿多出来的差异：落在哪一句的字幕里，给出改回去的 material set 字幕。没有回 ''，长度异常回 None。"""
    kept = [e for e in sorted(entries, key=lambda e: (e['n'], e['start'])) if e['keep']]
    pos, actual = [], ''
    for e in kept:
        t = collate.norm(e['text'])
        pos.append((len(actual), len(actual) + len(t), e))
        actual += t
    added = collate.added(target, chosen, actual)
    if added is None:
        return '字幕为空或长度异常，核实是否用错了文件。'
    if not added:
        return ''
    lines = [f'字幕与文稿相比新增 {sum(added.values())} 处差异，下面一次列全：']
    for (kind, x, y), _n in list(added.items())[:12]:
        hit = _pos(target, actual, x, y) or _pos(chosen, actual, x, y)
        k = hit[2] if hit else 0
        e = next((e for a, b, e in pos if a <= k < b), None) or next((e for a, b, e in reversed(pos) if a < k), None)
        if e is None:
            lines.append(f'  {kind}，文稿「{x}」，字幕「{y}」。')
            continue
        lab = labels.get(e['line'], str(e['n']))
        lines.append(f'  {kind}，文稿「{x}」，字幕「{y}」：在第 {lab} 句（表里第 {e["line"]} 行）的字幕「{e["text"][:24]}」附近，'
                     f'字幕照这一句实际说的写，转写认错的字才改：material set "{rel}" 字幕 {lab}="……"。')
    return '\n'.join(lines)
