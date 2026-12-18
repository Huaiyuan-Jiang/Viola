"""出片前只读检查 creator-timeline 的剪辑点。轨号和片段编号沿用 cut show。"""
import json
import re
from collections import Counter

from .rules import LONG_SEGMENT_US

EPS = 1e-6
LIMIT = 1_000_000
LONG_NOTICE = '轨只有一整段（超过 60 秒），没有剪辑点。'


def locate_long(issues, doc):
    """共用规则按 tracks 顺序发出长段提醒，剪映的轨号和片段号与源时间线不同。"""
    positions = iter(i for i, issue in enumerate(issues) if LONG_NOTICE in issue)
    for n, t in enumerate(doc.get('tracks') or [], 1):
        if not isinstance(t, dict) or t.get('type') not in ('audio', 'video'):
            continue
        segs = t.get('segments')
        if not isinstance(segs, list) or len(segs) != 1 or not isinstance(segs[0], dict):
            continue
        span = segs[0].get('target_timerange')
        if not isinstance(span, dict) or (span.get('duration') or 0) <= LONG_SEGMENT_US:
            continue
        i = next(positions, None)
        if i is None:
            break
        where = (f'第 {n} 轨「{t.get("name") or t.get("id") or t["type"]}」第 1 条'
                 f'（{segs[0].get("id") or "缺编号"}，{span["duration"] / 1e6:.13g} 秒）')
        track = '声音轨' if t['type'] == 'audio' else '画面轨'
        issues[i] = issues[i].replace('有一条' + track, track + '，' + where + '。该轨', 1)


def valid_seconds(value):
    return type(value) in (int, float) and 0 <= value <= LIMIT


def ident(obj):
    value = obj.get('id') if isinstance(obj, dict) else None
    return value if isinstance(value, str) and value.strip() else ''


def quoted(value):
    # 只给普通集名和编号拼可复制的命令，避免把时间线里的 shell 符号当指令。
    return f'"{value}"' if re.fullmatch(r'[\w][\w .·-]*', value) else None


def parse_requirements(keep, split, track_ids, errors):
    requirements = {}
    for flag, values in (('--keep', keep), ('--split', split)):
        for raw in values:
            tid, eq, point = raw.partition('=')
            if not tid or track_ids[tid] != 1:
                errors.append(f'未核。{flag} {raw} 找不到唯一的轨号。请用 cut show 核对轨号。')
            elif tid in requirements:
                errors.append(f'未核。{tid} 的要求重复或矛盾。每条轨只写一次 --keep 或 --split。')
                requirements[tid] = None
            elif eq and (flag == '--keep' or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)?', point)):
                errors.append(f'未核。{flag} {raw} 写法不对。请写 --keep {tid} 或 --split {tid}=时间线秒数。')
                requirements[tid] = None
            else:
                requirements[tid] = (flag, float(point) if eq else None)
    return requirements


def preflight(stem, doc, source, keep, split):
    head = f'时间线/{stem}.json（出片前只查剪辑点）'
    if (not isinstance(doc, dict) or doc.get('format') != 'creator-timeline'
            or type(doc.get('version')) is not int or doc['version'] != 1
            or not isinstance(doc.get('tracks'), list)):
        return f'未核。{head} 需要 creator-timeline 第 1 版和 tracks 数组。用 cut show 核对集名或恢复备份。', 1

    tracks = doc['tracks']
    track_ids = Counter(ident(t) for t in tracks)
    clip_ids = Counter(ident(c) for t in tracks if isinstance(t, dict) and isinstance(t.get('clips'), list)
                       for c in t['clips'])
    lines = {}
    for n, line in enumerate(source.split('\n'), 1):
        for match in re.finditer(r'"id"\s*:\s*("(?:[^"\\]|\\.)*")', line):
            lines[json.loads(match[1])] = n

    def location(obj):
        return f'第 {lines[ident(obj)]} 行，' if ident(obj) in lines else ''

    errors, notes = [], []
    requirements = parse_requirements(keep, split, track_ids, errors)
    video = False
    for i, t in enumerate(tracks, 1):
        tid = ident(t)
        label = f'{location(t)}第 {i} 轨'
        if not isinstance(t, dict):
            errors.append(f'未核。{label} 写成了 {t!r}。请恢复含 kind 和 clips 的轨道对象。')
            continue
        label += f' {tid}「{t.get("name") or t.get("kind")}」'
        kind, clips = t.get('kind'), t.get('clips')
        if not tid or track_ids[tid] > 1:
            errors.append(f'未核。{label} 的 id 缺失或重复。请给每条轨唯一的编号。')
        if kind not in ('video', 'audio', 'text') or not isinstance(clips, list):
            errors.append(f'未核。{label} 的 kind={kind!r}，应为 video、audio 或 text，clips 应为数组。')
            continue
        if kind == 'text':
            if tid in requirements:
                errors.append(f'未核。{label} 是文字轨。请改填画面或声音轨号。')
            continue
        rows = []
        for j, c in enumerate(clips, 1):
            here = f'{location(c)}第 {i} 轨 {tid}「{t.get("name") or kind}」第 {j} 条 {ident(c)}'
            if not isinstance(c, dict):
                errors.append(f'未核。{here} 写成了 {c!r}。请恢复片段对象。')
                continue
            start, dur, media = c.get('start'), c.get('duration'), c.get('media')
            here += f'「{media or c.get("solid") or "缺素材"}」'
            bad = []
            if not ident(c) or clip_ids[ident(c)] > 1:
                bad.append('id 应为唯一的片段编号')
            if not valid_seconds(start):
                bad.append(f'start={start!r} 应在 0 到 {LIMIT} 秒内')
            if not valid_seconds(dur) or dur <= EPS:
                bad.append(f'duration={dur!r} 应大于 0.000001 秒且不超过 {LIMIT} 秒')
            if not (isinstance(media, str) and media.strip()) and not (
                    kind == 'video' and re.fullmatch('#[0-9a-fA-F]{6}', str(c.get('solid')))):
                bad.append('请用 media 填素材相对路径，纯色画面可填 solid 色值')
            if bad:
                errors.append(f'未核。{here}。' + '。'.join(bad) + '。')
                continue
            rows.append((start, start + dur, here, ident(c)))
        if kind == 'video' and rows:
            video = True
        if len(rows) != len(clips):
            continue
        rows.sort()
        # draftout 会把相叠的片段移到新轨，原轨段数不能代表草稿段数。
        end = 0
        overlap = False
        for start, stop, here, _ in rows:
            if start < end - EPS:
                errors.append(f'未核。{here} 从 {start:.13g} 秒起与前段重叠，导出会分轨。请先分轨或把起点移到 {end:.13g} 秒以后。')
                overlap = True
            end = max(end, stop)
        if overlap or not tid or track_ids[tid] != 1:
            continue
        if tid in requirements and requirements[tid] is None:
            continue
        check_track(stem, kind, tid, label, rows, requirements.get(tid), errors, notes)

    if not video:
        errors.append('未核。没有可核对的画面片段。用 cut show 查主轨，补上画面后再查。')
    status = f'发现 {len(errors)} 处待处理。' if errors else '剪辑点检查通过。'
    if any(e.startswith('未核') for e in errors):
        head = '未核。' + head
    return '\n'.join([f'{head}，{status}', *errors, *notes,
                      '导出后请用 draftcheck 查草稿文件夹或包，核对素材路径和登记。']), len(errors)


def check_track(stem, kind, tid, label, rows, requirement, errors, notes):
    if not rows:
        if requirement:
            errors.append(f'未核。{label} 没有片段。请用 cut show 核对要检查的轨号。')
        return
    flag, point = requirement or (None, None)
    if len(rows) > 1:
        if flag == '--keep':
            errors.append(f'冲突。{label} 要求保留整段，实际有 {len(rows)} 段。'
                          f'首个断点在 {rows[0][1]:.13g} 秒，下一条是 {rows[1][2]}。修复预览：核对原素材后恢复整段。')
            return
        if not flag:
            return
        if point is None or any(abs(a[1] - point) <= EPS and abs(b[0] - point) <= EPS
                                for a, b in zip(rows, rows[1:])):
            notes.append(f'{label} 已分成 {len(rows)} 段，与切段要求不冲突。')
            return
        row = next((r for r in rows if r[0] < point < r[1]), None)
        if not row:
            errors.append(f'未核。{label} 的 {point:.13g} 秒不在片段内，也不是相邻两段的接点。请用 cut show 核对切点。')
            return
    else:
        row = rows[0]
    start, stop, here, cid = row
    dur_us = round(stop * 1e6) - round(start * 1e6)
    detail = f'{here}，{start:.13g} 到 {stop:.13g} 秒，长 {dur_us / 1e6:.13g} 秒'
    if flag == '--keep':
        notes.append(f'{detail}。与保留整段的要求不冲突。修复预览：保留原段，无需切开。')
    elif flag == '--split':
        if point is None:
            errors.append(f'冲突。{detail}，要求切段，实际只有一段。修复预览：按原始剪辑点拆分，保留总时长。'
                          f'切点未核。请按原稿在 {start:.13g} 和 {stop:.13g} 秒之间选点，用 --split {tid}=秒数 预览。')
        elif not start + 0.001 < point < stop - 0.001:
            errors.append(f'未核。{detail}。切点 {point:.13g} 秒应离两端都超过 0.001 秒。请改 --split {tid} 的秒数。')
        else:
            command = (f'cut split {quoted(stem)} {quoted(cid)} --at {point:.9f}'.rstrip('0').rstrip('.')
                       if quoted(stem) and quoted(cid) else '请在剪辑页按此切点分割。')
            errors.append(f'冲突。{detail}，要求在 {point:.13g} 秒切开。修复预览：分成 {start:.13g} 到 {point:.13g} 秒和'
                          f' {point:.13g} 到 {stop:.13g} 秒两段，总时长不变。确认后执行 {command}')
    elif dur_us > LONG_SEGMENT_US:
        reason = ('仅凭轨名无法判定音乐、铺底或口播是否该切。' if kind == 'audio' else '无法判定是否要保留整段。')
        show = f'cut show {quoted(stem)} {quoted(cid)}' if quoted(stem) and quoted(cid) else 'cut show'
        errors.append(f'未核。{detail}，整轨只有这一段，超过 60 秒。缺用户对该轨的切段要求，'
                      f'{reason}修复预览：先保留原段。用 {show} 核对。'
                      f'用户明确要整段时加 --keep {tid}，明确要切时加 --split {tid}。')
