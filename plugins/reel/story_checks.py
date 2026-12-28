"""Check selected intervals against grounded source evidence, independently of the montage order."""

import csv
import io
import math
import json
from pathlib import Path

from .story_input import text_file
from . import story_clues as clues


def events(db, version):
    for (body,) in db.execute(
        "SELECT body FROM reports WHERE version=? AND stage LIKE 'events:%' ORDER BY rowid", (version,)
    ):
        for e in json.loads(body).get('events', []):
            yield e


def check_span(db, version, start, end, name, scene=None, cue=None):
    """An event protects objects/actions too. An off-camera voice or a face alone cannot prove ownership."""
    if not 0 <= start < end <= 86400:
        raise ValueError('片段的起止秒数不对。')
    if scene and (start < scene['start'] - 0.04 or end > scene['end'] + 0.04):
        return '范围冲突', f"超出指定事件 {scene['start']:g} 到 {scene['end']:g} 秒，请查原片。"
    if cue:
        a, b = cue
        if end < a - 1.5 or start > b + 1.5:
            return '偏离台词', f'依据句在 {a:g} 到 {b:g} 秒。请确认动作、插叙或反应镜头的依据。'
        if start < a - 1.5 or end > b + 1.5:
            return (
                '台词外延',
                f'依据句在 {a:g} 到 {b:g} 秒，选段从 {start:g} 到 {end:g} 秒。请查两端的动作和反应。',
            )
    if not name:
        if scene or cue:
            return ('事件内' if scene else '台词附近'), '仅核对了范围。'
        return '未核实', '请填人物、依据句或事件首句。'
    known = clues.roles(db, version, name)
    if len(known) > 1:
        return '称呼有歧义', '、'.join(known[:4]) + '。请用更具体的称呼。'
    if not known:
        return '未核实', '没有对应的单人参考。请先核对代称。'
    rows = db.execute(
        'SELECT label,max(similarity) FROM seen WHERE version=? AND t>=? AND t<? '
        'AND label IS NOT NULL GROUP BY label ORDER BY 2 DESC',
        (version, start, end),
    ).fetchall()
    likely = [(n, q) for n, q in rows if n in known]
    if len(likely) == 1:
        other = db.execute(
            "SELECT min(t),max(t) FROM seen other WHERE version=? AND t>=? AND t<? AND label IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM seen s WHERE s.version=other.version AND s.t=other.t AND s.label=?)",
            (version, start, end, known[0]),
        ).fetchone()
        if other[0] is not None:
            return (
                '人物变化',
                f'{other[0]:g} 到 {other[1]:g} 秒间有取样只匹配到其他人。核对是否需要反打或反应。',
            )
        return '画面候选', f'{likely[0][0]} 相似度 {likely[0][1]:.2f}。'
    if rows:
        return '需核人物', '仅匹配到其他参考：' + '、'.join(n for n, _ in rows[:4]) + '。背影或画外音需另核。'
    if not clues.availability(db, version, start, end):
        return '未取样', '此处没有人脸取样，请按需 scan。'
    return '未核实', '没取到可辨认的参考，不能判为无人。'


def source_window(track, media, start, end):
    """Only attribute a single continuously visible shot to a timeline span."""
    if track.get('kind') != 'video' or track.get('hidden') or not 0 <= start < end:
        return None
    rows = []
    for clip in track.get('clips', []):
        if not isinstance(clip, dict) or clip.get('hidden'):
            continue
        t, d = clip.get('start'), clip.get('duration')
        if not all(type(n) in (int, float) and math.isfinite(n) for n in (t, d)) or d <= 0:
            return None
        if min(end, t + d) - max(start, t) > 0.001:
            rows.append(clip)
    if len(rows) != 1:
        return None
    item = rows[0]
    if Path(str(item.get('media', '')).replace(chr(92), '/')) != Path(media):
        return None
    t = item['start']
    try:
        points = (item.get('keys') or {}).get('opacity')
        if not points:
            if not 0 < float(item.get('opacity', 1)) <= 1:
                return None
        else:
            # 区间内的节点和两侧插值端点都要能确认可见。
            left = max([i for i, p in enumerate(points) if p[0] <= start - t] or [0])
            right = min([i for i, p in enumerate(points) if p[0] >= end - t] or [len(points) - 1])
            if left > right or any(not 0 < p[1] <= 1 for p in points[left:right + 1]):
                return None
    except (AttributeError, TypeError, IndexError, ValueError, KeyError):
        return None
    cin = item.get('in', 0.0)
    speed = item.get('speed', 1.0)
    if not all(type(n) in (int, float) and math.isfinite(n) for n in (cin, speed)):
        return None
    if (
        speed <= 0
        or start < t - 0.001
        or end > t + item['duration'] + 0.001
        or item.get('reverse')
        or item.get('freeze')
        or item.get('transition')
        or item.get('group')
    ):
        return None
    return cin + max(0.0, start - t) * speed, cin + min(item['duration'], end - t) * speed


def review(db, version, table, limit, track=None, media=''):
    """Optional source cue number is the event's first cue, never a cast or a guessed scene number."""
    lookup = {}
    for e in events(db, version):
        key = e['first']
        lookup[key] = None if key in lookup else e
    report, counts = [], {}
    data = csv.DictReader(io.StringIO(text_file(table)), delimiter='\t')
    time_col = '放在第几秒' if track is not None else '从第几秒'
    required = {time_col, '用几秒'}
    if not required.issubset(data.fieldnames or []) or not {'人物', '事件首句', '依据句'}.intersection(
        data.fieldnames or []
    ):
        raise ValueError(
            f'核对单请用 TSV，写{time_col}、用几秒，另填人物、事件首句或依据句。后两列填原片的字幕编号。'
        )
    for n, row in enumerate(data, 2):
        if n > 5001:
            raise ValueError('核对单最多五千条，请分段。')
        try:
            start = float(row[time_col])
            end = start + float(row['用几秒'])
            key = (row.get('事件首句') or '').strip()
            scene = lookup[int(key)] if key else None
            ref = (row.get('依据句') or '').strip()
            cue = (
                db.execute('SELECT t,end FROM lines WHERE version=? AND id=?', (version, int(ref))).fetchone()
                if ref
                else None
            )
            if not (0 <= start < end and math.isfinite(end)) or (ref and not cue) or (key and not scene):
                raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise ValueError(f'核对单第 {n} 行的秒数、字幕编号或事件不明确。') from None
        span = source_window(track, media, start, end) if track is not None else (start, end)
        if span is None:
            status, why = '未核实', '没有唯一对应的可查镜头。请检查轨道、片源、跨镜、转场或倒放。'
        else:
            status, why = check_span(db, version, *span, (row.get('人物') or '').strip(), scene, cue)
            if track is not None:
                why = f'对应原片 {span[0]:g} 秒。' + why
        counts[status] = counts.get(status, 0) + 1
        if status not in ('画面候选', '事件内', '台词附近') and len(report) < limit:
            use = (row.get('用途') or '').strip()[:55]
            report.append(f'第 {n} 行 {start:g} 秒 {status}，{why}' + (' 选段用途 ' + use if use else ''))
    if not counts:
        raise ValueError('核对单里没有片段。')
    scope = (
        '按所选时间线轨道回查原片，不含其他轨、遮挡和导出的变化。'
        if track is not None
        else '按原片时间核对。'
    )
    return '\n'.join(
        [
            scope
            + '，'.join(f'{k} {n} 条' for k, n in counts.items())
            + '。范围相符不证明动作、人物或物品归属。',
            *report,
        ]
    )
