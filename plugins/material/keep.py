"""material keep：用原录音的秒段直接定口播表的留删，边界吸到最近的词缝，一句只留一半时自动拆成两行。

没有它时，成员常先自己记要删的秒段，再写一堆脚本换算成口播表，
或者拿 material set 反复试参数。模型心里想的是「哪几秒留、哪几秒删」，
表要的是一句一行的留删，中间这一步换算交给软件。"""
import re

from . import sheet

HOW = ('写法：material keep 口播表.tsv --keep "4.8-60.4,66.3-72.4"（只留这几段，别的都删）或 --drop "63.9-66.4,73.4-84"（删这几段，别的都留），'
       '秒数是原录音里的；可加 --text 句=字幕 改字幕，--force 秒,秒 让这几处不吸词缝、照写的秒数硬切。'
       '边界自动吸到最近的词缝（前后 0.15 秒内），一句只留一半时拆成两行（7.1、7.2）。口播表那一格也可以写录音文件。')
TOL = 0.15   # 边界前后多远以内找词缝


class Bad(Exception):
    pass


def ranges(spec):
    """「4.8-60.4,66.3-72.4」或一行一段「63.9 66.4」 → ([(起, 止)…], [写反、长度为零的说明])。"""
    got, odd = [], []
    for part in re.split(r'[,，;；\n]+', spec or ''):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(?:-|~|～|到|\s)\s*(\d+(?:\.\d+)?)', part)
        if not m:
            raise Bad(f'看不懂「{part}」：一段写 起-止（原录音里的秒数），几段用逗号隔开，比如 "4.8-60.4,66.3-72.4"。')
        a, b = float(m.group(1)), float(m.group(2))
        if b < a:
            odd.append(f'「{part}」写反了，照 {b:g} 到 {a:g} 算')
            a, b = b, a
        if b - a < 0.01:
            odd.append(f'「{part}」长度为零，没算')
            continue
        got.append((a, b))
    if not got:
        raise Bad(f'没写秒段。{HOW}')
    got.sort()
    out = []
    for a, b in got:
        if out and a <= out[-1][1] + 1e-3:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out, odd


def words_of(rows):
    """转写里每个字词：[(起, 止, 字, 第几句从 0 数)]，按开始排。"""
    out = []
    for i, r in enumerate(rows):
        for w in r.get('words') or []:
            try:
                s, e = float(w['s']), float(w['e'])
            except (KeyError, TypeError, ValueError):
                continue
            if e >= s:
                out.append((s, e, str(w.get('w', '')).strip(sheet.TAIL_PUNCT) or str(w.get('w', '')), i))
    out.sort()
    return out


def snap(t, words, force=()):
    """边界 t 吸到最近的词缝：(吸到的秒, 说明, 错)。落在字中间、前后 0.15 秒内没有词缝时回错，写清两侧是什么字、最近的缝在哪。"""
    if any(abs(t - f) < 1e-6 for f in force):
        return t, f'{t:g} 秒照写的硬切（--force）', None
    hit = next(((k, w) for k, w in enumerate(words) if w[0] + 1e-3 < t < w[1] - 1e-3), None)
    if hit is None:
        before = next((w for w in reversed(words) if w[1] <= t + 1e-3), None)
        after = next((w for w in words if w[0] >= t - 1e-3), None)
        between = f'「{before[2] if before else "开头"}」和「{after[2] if after else "结尾"}」之间'
        return t, f'{t:g} 秒本来就在词缝里（{between}）', None
    k, (s, e, w, _i) = hit
    edge = s if t - s <= e - t else e
    if abs(edge - t) > TOL:
        return None, None, f'第 {t:g} 秒在「{w}」（{s:.2f} 到 {e:.2f} 秒）中间，前后 {TOL:g} 秒内没有词缝，最近的词缝在第 {edge:.2f} 秒；照它写，或者要硬切加 --force {t:g}'
    left = words[k - 1][2] if edge == s and k > 0 else w if edge == e else '开头'
    right = w if edge == s else words[k + 1][2] if k + 1 < len(words) else '结尾'
    return edge, f'{t:g} 秒吸到 {edge:.3f}（挪了 {abs(edge - t) * 1000:.0f} 毫秒，在「{left}」和「{right}」之间）', None


def plan(text, rows, keep, force=(), drop=False):
    """口播表全文、转写、秒段 → (新全文, 边界说明, 每句怎么改的说明)。keep 里的秒段：drop=False 时只留它们、别的删；drop=True 时只把它们删掉、别的照原样。
    边界吸不到词缝的一次全报出来（抛 Bad），一格都不改。"""
    words = words_of(rows)
    edges, said, errors = [], [], []
    for a, b in keep:
        pair = []
        for t in (a, b):
            v, note, err = snap(t, words, force)
            if err:
                errors.append(err)
            else:
                pair.append(v)
                said.append(note)
        if len(pair) == 2 and pair[1] > pair[0]:
            edges.append(tuple(pair))
    if errors:
        raise Bad(f'有 {len(errors)} 处边界吸不到词缝，一格都没改：\n' + '\n'.join('  ' + e for e in errors))
    hit = lambda t: any(a - 1e-6 <= t < b - 1e-6 for a, b in edges)   # noqa: E731
    state = (lambda t: '删' if hit(t) else None) if drop else (lambda t: '是' if hit(t) else '删')   # None：照原样
    cuts = sorted({t for ab in edges for t in ab})
    lines = text.splitlines(keepends=True)
    cols, out, changed = None, [], {'是': [], '删': [], '拆': [], '字幕': []}
    rowed = {}   # 每一句前面已经有几行（以前拆过的算几行）
    for line in lines:
        body = line.rstrip('\r\n')
        end = line[len(body):] or '\n'
        if not body.strip() or body.lstrip().startswith('#'):
            out.append(line)
            continue
        cells = body.split('\t')
        if cols is None:
            cols = [c.strip().lstrip('﻿') for c in cells]
            if any(c not in cols for c in ('句', '起', '止', '留', '字幕')):
                raise Bad('这不是口播表：表头要有 句、起、止、留、字幕。')
            out.append(line)
            continue
        cells += [''] * (len(cols) - len(cells))
        get = lambda c: cells[cols.index(c)]   # noqa: E731
        try:
            n, s, e = int(get('句')), float(get('起')), float(get('止'))
        except ValueError:
            raise Bad(f'口播表第 {len(out) + 1} 行的句、起、止不是数，先用 material set 或 material build --fix 改好。') from None
        mine = [w for w in (rows[n - 1].get('words') or []) if isinstance(w, dict)] if 1 <= n <= len(rows) else []
        spans = [(float(w['s']), float(w['e']), str(w.get('w', ''))) for w in mine if 's' in w and 'e' in w]
        spans = [w for w in spans if s - 1e-3 <= (w[0] + w[1]) / 2 <= e + 1e-3]
        marks = [s] + [t for t in cuts if s + 0.05 < t < e - 0.05] + [e]
        raw = [(lo, hi, state((lo + hi) / 2), [w for w in spans if lo - 1e-3 <= (w[0] + w[1]) / 2 < hi + 1e-3]) for lo, hi in zip(marks, marks[1:])]
        if spans:   # 一个字都没有的一截并到旁边（前面没有就并到后面），免得拆出空的一行
            while len(raw) > 1 and any(not p[3] for p in raw):
                k = next(k for k, p in enumerate(raw) if not p[3])
                j = k - 1 if k > 0 else k + 1
                a, b = sorted((k, j))
                raw[a:b + 1] = [(raw[a][0], raw[b][1], raw[j][2], raw[a][3] + raw[b][3])]
        pieces = []
        for lo, hi, keep_it, has in raw:
            if pieces and pieces[-1][2] == keep_it:
                pieces[-1] = (pieces[-1][0], hi, keep_it, pieces[-1][3] + has)
            else:
                pieces.append((lo, hi, keep_it, has))
        old_keep = get('留') or '是'
        if len(pieces) == 1:
            want = old_keep if pieces[0][2] is None or (pieces[0][2] == '是' and old_keep != '删') else pieces[0][2]
            if want != old_keep:
                changed[want if want == '删' else '是'].append(str(n))
            cells[cols.index('留')] = want
            rowed[n] = rowed.get(n, 0) + 1
            out.append('\t'.join(cells) + end)
            continue
        whole = get('字幕')
        first_kept = next((k for k, p in enumerate(pieces) if (p[2] or old_keep) != '删'), None)
        parts = sheet.caption_parts(whole, [''.join(w[2] for w in p[3]) for p in pieces], [(p[2] or old_keep) != '删' for p in pieces])
        if whole and not parts:   # 分不清哪几个字归删掉的那截：字幕一个字不动，整句放在留下的第一截，说清楚让人核
            parts = [whole if k == (first_kept or 0) else '' for k in range(len(pieces))]
            changed['字幕'].append(f'{n}.{rowed.get(n, 0) + (first_kept or 0) + 1}')
        for k, (lo, hi, how, has) in enumerate(pieces):
            row = list(cells)
            row[cols.index('起')], row[cols.index('止')] = f'{lo:.3f}', f'{hi:.3f}'
            want = old_keep if how is None or (how == '是' and old_keep != '删') else how
            row[cols.index('留')] = want if want == '删' or k == first_kept else '是'
            row[cols.index('字幕')] = parts[k] if parts else ''
            if k:
                for c in ('画面', '音效'):
                    if c in cols:
                        row[cols.index(c)] = ''
            out.append('\t'.join(row) + end)
        changed['拆'].append(str(n))
        rowed[n] = rowed.get(n, 0) + len(pieces)
    if cols is None:
        raise Bad('口播表里一句都没有。')
    return ''.join(out), said, changed
