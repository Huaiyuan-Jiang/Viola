"""对稿定位：文稿每句对应原录音哪几秒、录音里哪些是稿外的话或同一句的重说、稿子哪几句没读，写成 对稿.tsv，回话开头三行摘要。

让模型自己判断「录音对应文稿哪一段」，几遍下来可能给出几个不同的答案，
它们不可能都对。所以范围由软件照逐词时间和文稿对齐算定，
定不了的地方（匹配度低、录音和稿只对上一小半）明说，不让模型凭印象各定各的。"""
import re
from difflib import SequenceMatcher

from . import collate

LOW = 0.6    # 一句里对上的字低于这个比例就标「不确定」
HALF = 0.5   # 录音或文稿对上的比例低于一半：范围不明，要判断
TAG = re.compile(r'^\s*[\[【]([^\]】]{1,8})[\]】]\s*(.*)$')


# Unknown tags may be a person's name, even when only the guest is labelled.
DIRECTION = re.compile(r'(?:画面|画面说明|镜头|镜头说明|字幕|表情|音效|转场|配乐|BGM|SFX)(?:[ 0-9]+)?', re.I)


def spoken(text):
    """只排除明确的制作说明。说话人标签可以只写在部分发言前，保留标签后的对白。"""
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    text = re.sub(r'\A﻿?\s*---\n.*?\n---[ \t]*\n', '\n', text, flags=re.S)   # YAML 头
    text = re.sub(r'<!--.*?-->', '\n', text, flags=re.S)
    text = re.sub(r'^```.*?^```[ \t]*$', '\n', text, flags=re.S | re.M)
    lines = [l for l in text.split('\n') if not re.match(r'^\s*#{1,6}\s', l)]
    marked = [(line, TAG.match(line)) for line in lines]
    # A file consisting solely of caption labels may itself be a transcript.
    has_dialogue = any(
        (tag.group(2).strip() and not DIRECTION.fullmatch(tag.group(1).strip())) if tag else line.strip()
        for line, tag in marked
    )
    out = []
    for line, tag in marked:
        if tag and has_dialogue and DIRECTION.fullmatch(tag.group(1).strip()):
            continue
        out.append(tag.group(2) if tag else line)
    return '\n'.join(out)


def sentences(text):
    """文稿 → [(原句, 去掉标点的)]，和 collate.manuscript 同一套切法（【】里的提示不算）。"""
    out = []
    for s in re.split(r'[。！？!?\n]+', re.sub(r'【[^】]*】', '', text)):
        n = collate.norm(s)
        if n:
            out.append((s.strip(), n))
    return out


def chars(rows):
    """转写的每个字（去掉标点）：[(起, 止, 字, 第几句从 0 数)]，按说话先后。没有逐词时间的句子按句子起止平分。"""
    out = []
    for i, r in enumerate(rows):
        words = [w for w in r.get('words') or [] if isinstance(w, dict)]
        if not words:
            text = collate.norm(str(r.get('text', '')))
            try:
                a, b = float(r.get('start', 0)), float(r.get('end', 0))
            except (TypeError, ValueError):
                continue
            step = (b - a) / max(1, len(text))
            out += [(a + k * step, a + (k + 1) * step, c, i) for k, c in enumerate(text)]
            continue
        for w in words:
            try:
                s, e = float(w['s']), float(w['e'])
            except (KeyError, TypeError, ValueError):
                continue
            t = collate.norm(str(w.get('w', '')))
            step = (e - s) / max(1, len(t))
            out += [(s + k * step, s + (k + 1) * step, c, i) for k, c in enumerate(t)]
    return out


def runs(flags):
    """[True/False…] → 连续为 True 的 [(起下标, 止下标)]。"""
    out, start = [], None
    for k, f in enumerate(list(flags) + [False]):
        if f and start is None:
            start = k
        elif not f and start is not None:
            out.append((start, k))
            start = None
    return out


def locate(text, rows):
    """交回 dict：lines（对稿.tsv 的行）、summary（三行摘要，范围定不了时第一行明说）、ok（范围定没定下来）。"""
    parts = sentences(text)
    script = ''.join(n for _s, n in parts)
    owner = [k for k, (_s, n) in enumerate(parts) for _c in n]
    spoken_chars = chars(rows)
    spoken = ''.join(c[2] for c in spoken_chars)
    total = sum(max(0.0, float(r.get('end', 0)) - float(r.get('start', 0))) for r in rows)
    if not script or not spoken:
        return dict(ok=False, why='none', lines=[], summary=['录音和文稿对应的范围不明，需要判断：' + ('文稿里没有要念的正文。' if not script else '转写里没有字。')])
    breaks = {j for j in range(1, len(spoken_chars)) if spoken_chars[j][3] != spoken_chars[j - 1][3]} | {len(spoken_chars)}
    try:
        start, end, mapping = collate.align(script, spoken, breaks)
    except ValueError as error:
        return dict(ok=False, why='none', lines=[], summary=[f'录音和文稿对应的范围不明，需要判断：{error}'])
    idx_of, hits = {k: [] for k in range(len(parts))}, {k: 0 for k in range(len(parts))}
    for j, v in enumerate(mapping):   # 每句稿：对上的字在录音里是哪几个
        if v is not None:
            idx_of[owner[v]].append(j)
            hits[owner[v]] += script[v] == spoken[j]
    said = {k: (idx_of[k], hits[k] / len(parts[k][1])) for k in range(len(parts))}
    retake, outside = [], []
    gaps = []
    for a, b in runs(v is None for v in mapping):   # 没对上的录音按转写的句子切开，一句一句看
        cut = [a] + [j for j in range(a + 1, b) if spoken_chars[j][3] != spoken_chars[j - 1][3]] + [b]
        gaps += list(zip(cut, cut[1:]))
    for a, b in gaps:   # 像哪句稿（这截里的字大半按顺序出现在那句稿里）就是重说，不像就是稿外
        piece = spoken[a:b]
        if len(piece) < 2:
            continue
        best, score = max(((k, _inside(piece, parts[k][1])) for k in range(len(parts))), key=lambda x: x[1])
        s, e = spoken_chars[a][0], spoken_chars[b - 1][1]
        (retake if score >= 0.5 or piece in script else outside).append((s, e, piece, best, score))
    rows_out = []
    for k, (raw, norm) in enumerate(parts):
        idx, score = said[k]
        if not idx:
            rows_out.append((None, '没读', k + 1, raw, '', '', '0%', '录音里没找到这句' + _near(retake, k)))
            continue
        s, e = spoken_chars[idx[0]][0], spoken_chars[idx[-1]][1]
        note = ''
        if score < LOW:
            other = [r for r in retake if r[3] == k]
            alt = max(other, key=lambda r: r[4]) if other else None
            note = '不确定：只对上一部分' + (f'；另一个候选在 {alt[0]:.2f} 到 {alt[1]:.2f} 秒「{alt[2][:16]}」' if alt else '')
        rows_out.append((s, '稿', k + 1, raw, f'{s:.3f}', f'{e:.3f}', f'{score:.0%}', note))
    for s, e, piece, best, score in retake:
        rows_out.append((s, '重说', best + 1, piece, f'{s:.3f}', f'{e:.3f}', f'{score:.0%}', f'像稿第 {best + 1} 句，多半是读了几遍的前几遍'))
    for s, e, piece, best, score in outside:
        rows_out.append((s, '稿外', '', piece, f'{s:.3f}', f'{e:.3f}', '', '文稿里没有这些话'))
    rows_out = sorted(rows_out, key=lambda r: (r[0] if r[0] is not None else _anchor(rows_out, r[2]), r[1] != '稿'))
    lines = ['类别\t稿第几句\t话\t录音起\t录音止\t匹配度\t说明'] + ['\t'.join(str(x) for x in r[1:]) for r in rows_out]
    read = [k for k in said if said[k][0]]
    unread = [k + 1 for k in range(len(parts)) if not said[k][0]]
    unsure = [k + 1 for k in read if said[k][1] < LOW]
    matched = [j for j, v in enumerate(mapping) if v is not None]
    if not matched:
        return dict(ok=False, why='none', lines=lines, summary=['录音和文稿对应的范围不明，需要判断：录音里一句都没和文稿对上。'])
    a, b = spoken_chars[matched[0]][0], spoken_chars[matched[-1]][1]
    sec = lambda xs: sum(e - s for s, e, *_x in xs)   # noqa: E731
    used = sum(spoken_chars[j][1] - spoken_chars[j][0] for j in matched)
    voiced = sum(c[1] - c[0] for c in spoken_chars) or 1.0
    cover_script = len(read) / len(parts)
    cover_voice = used / voiced
    on_voice = (used + sec(retake)) / voiced   # 同一句读了几遍的前几遍也是稿里的话：说得不干净不等于对不上
    part = cover_script < HALF   # 录音只念了文稿的一段（配音精剪那种），不是整篇念了只是不干净
    why = 'part' if part else 'off' if on_voice < HALF else None
    ok = why is None
    first = (f'文稿 {len(parts)} 句，录音读到第 {read[0] + 1} 到第 {read[-1] + 1} 句（{len(read)} 句）' if read else f'文稿 {len(parts)} 句，录音一句都没对上') + \
            (f'，没读的 {len(unread)} 句：第 {"、".join(map(str, unread[:12]))}{"……" if len(unread) > 12 else ""} 句。' if unread else '，每句都读到了。')
    second = (f'对得上文稿的话在原录音 {a:.1f} 到 {b:.1f} 秒（说话约 {used:.0f} 秒，占录音里说话的 {cover_voice:.0%}）；'
              f'同一句读了几遍的前几遍 {len(retake)} 段约 {sec(retake):.0f} 秒；稿外的话 {len(outside)} 段约 {sec(outside):.0f} 秒'
              + (f'（{"、".join(f"{s:.1f}-{e:.1f}" for s, e, *_x in outside[:6])}{"……" if len(outside) > 6 else ""}）' if outside else '') + '。')
    third = (f'匹配度低、要判断的：第 {"、".join(map(str, unsure[:12]))} 句（对稿.tsv 里写了候选）。' if unsure else
             f'范围定了：留文稿对上的那一遍，原录音 {a:.1f} 到 {b:.1f} 秒之外和稿外的那几段不是稿里的话。')
    summary = [first, second, third]
    if part:
        summary.insert(0, f'录音和文稿对应的范围不明，需要判断：这段录音只对上文稿第 {read[0] + 1} 到第 {read[-1] + 1} 句（文稿共 {len(parts)} 句），'
                          '文稿别的部分录音里没有。')
    elif why == 'off':
        summary.insert(0, f'录音和文稿对应的范围不明，需要判断：录音里说的话只有 {on_voice:.0%} 在文稿里（算上读了几遍的），'
                          f'稿外的话 {len(outside)} 段约 {sec(outside):.0f} 秒。')
    return dict(ok=ok, why=why, lines=lines, summary=summary, total=total, section=(read[0] + 1, read[-1] + 1) if read else None)


def _inside(piece, sentence):
    """piece 里有多大比例的字按顺序出现在 sentence 里。"""
    m = SequenceMatcher(None, piece, sentence, autojunk=False)
    return sum(blk.size for blk in m.get_matching_blocks()) / len(piece)


def _near(retake, k):
    other = [r for r in retake if r[3] == k]
    if not other:
        return ''
    r = max(other, key=lambda r: r[4])
    return f'；最像的是 {r[0]:.2f} 到 {r[1]:.2f} 秒「{r[2][:16]}」（{r[4]:.0%}），可能是转写认错或改了说法'


def _anchor(rows_out, k):
    """没读的句子排在前一句稿后面。"""
    prev = [r[0] for r in rows_out if r[1] == '稿' and isinstance(r[2], int) and r[2] < k and r[0] is not None]
    return (max(prev) + 1e-4) if prev else 0.0
