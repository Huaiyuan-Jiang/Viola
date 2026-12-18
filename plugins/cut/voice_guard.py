"""在 step 拿锁后比较编辑前后的可听区间。只用时间线，不读取录音。"""
import re
from pathlib import Path

from . import ops
from .main import Bad


def role(track, clip, doc=None):
    """普通画面常用口播素材当插图，不能凭文件名推断画面轨在说话。"""
    name = str(track.get('name') or '')
    if track['kind'] == 'text':
        return None
    if ops.MUSIC.search(name) or re.search(r'音效|伴奏|sfx|无声|无人声', name, re.I):
        return None
    if ops.VOICE.search(name) or re.search('口述|采访|台词', name):
        return 'voice'
    if track['kind'] == 'audio':
        stem = Path(clip.get('media') or '').stem
        if re.search('原声|原音|录音|降噪', name) or (not ops.MUSIC.search(stem) and ops.VOICE.search(stem)):
            return 'voice'
        return 'unknown'
    if re.search('原声|原音|降噪', name):
        if doc and any(other['kind'] == 'audio' and '降噪' in str(other.get('name') or '')
                       and role(other, {}) == 'voice' for other in doc['tracks']):
            return 'voice'
        return 'unknown'
    return None


def intervals(doc, track, clip):
    if not clip or not ops.audible(doc, track, clip):
        return []
    if (ops.known(doc, clip.get('media')) or {}).get('has_audio') is False:
        return []
    start, duration = clip['start'], clip['duration']
    keys = (clip.get('keys') or {}).get('volume')
    if not keys:
        return [(start, start + duration)]
    # 关键帧覆盖常量。两端都为零的区间才静音，孤立的零点不算缺口。
    points = [(p[0], p[1]) for p in keys]
    points = [(0, points[0][1]), *points, (duration, points[-1][1])]
    result = []
    for (a, x), (b, y) in zip(points, points[1:]):
        left, right = start + max(0, a), start + min(duration, b)
        if max(x, y) <= 0 or right <= left:
            continue
        if result and left <= result[-1][1]:
            result[-1] = (result[-1][0], right)
        else:
            result.append((left, right))
    return result


def minus(before, after):
    i = 0
    for left, right in before:
        while i < len(after) and after[i][1] <= left:
            i += 1
        while i < len(after) and after[i][0] < right:
            a, b = after[i]
            if a > left + ops.EPS:
                yield left, a
            left = max(left, b)
            if b >= right:
                break
            i += 1
        if right > left + ops.EPS:
            yield left, right


def seconds(value):
    return f'{value:.6f}'.rstrip('0').rstrip('.')


def span(a, b):
    return f'第 {seconds(a)} 到 {seconds(b)} 秒'


def describe(before, after, affected, cuts=()):
    """波纹剪切按旧时间线报剪掉的位置，不把合拢后挪过来的下一句算成丢失。"""
    new = {c['id']: (t, c) for t in after['tracks'] for c in t['clips']}
    risks, notes = [], []
    for t in before['tracks']:
        if t['id'] not in affected or t['kind'] == 'text':
            continue
        for c in t['clips']:
            nt, nc = new.get(c['id'], (t, None))
            kind = role(t, c, before)
            if not kind or nc == c:
                continue
            which = f'{ops.label(t)} {c["id"]}'
            try:
                old = intervals(before, t, c)
                now = intervals(after, nt, nc)
            except (IndexError, KeyError, ValueError, TypeError):
                notes.append(f'{which} 的音量关键帧异常，可听时间未核。')
                continue
            if not old:
                continue
            if cuts:
                lost = [(max(a, x), min(b, y)) for a, b in old for x, y in cuts
                        if min(b, y) > max(a, x) + ops.EPS]
            else:
                lost = list(minus(old, now))
            if lost:
                where = '、'.join(span(a, b) for a, b in lost)
                if kind == 'voice':
                    risks.append(f'{which} 原来{where}的口播会被剪掉。' if cuts else
                                 f'{which} 在{where}将没有人声。')
                else:
                    notes.append(f'{which} 在{where}不再出声，轨道用途未核。')
            if nc and any(c.get(k, v) != nc.get(k, v) for k, v in
                          (('media', ''), ('in', 0), ('reverse', False), ('speed', 1))):
                notes.append(f'{which} 改用 {nc.get("media")} 入点 {seconds(nc.get("in", 0))} 秒，实际人声未核。')
    return risks, notes


def guarded(plan, args, name):
    def check(doc):
        change = plan(doc)
        affected = set(change['tracks'])
        # 这四个命令只替换片段或更新顶层字段，批量换镜头也不能写到原片段。
        trial = dict(doc, media=dict(doc.get('media') or {}), tracks=[
            dict(t, clips=[dict(c) for c in t['clips']]) if t['id'] in affected else t
            for t in doc['tracks']])
        change.get('simulate', change['apply'])(trial)
        risks, notes = describe(doc, trial, affected, change.get('voice_cuts', ()))
        if getattr(args, 'preview', False):
            say = change['say']
            confirm = '确认改口播请去掉 --preview 并加 --confirm-voice。' if risks else ''
            change.update(unchanged=True, say=lambda d: '预览，时间线没动。' + say(d) + ''.join(risks + notes) + confirm)
            return change
        if risks and not args.confirm_voice:
            tip = ''
            if any(t['kind'] == 'video' and any(c['id'] == getattr(args, 'clip', None) for c in t['clips'])
                   for t in doc['tracks']):
                tip = f'只换画面可用 cut swap "{name}" {args.clip} "新素材路径"。'
            raise Bad('时间线没动。' + ''.join(risks + notes) + tip + '确认要改口播时，在原命令末尾加 --confirm-voice。')
        if risks or notes:
            say = change['say']
            change['say'] = lambda d: ''.join(risks + notes) + say(d)
        return change
    return check


def swap_source(work, rel, path):
    # 仅在实际写入时复制草稿。逐层检查目录，不覆盖同名文件或跟随链接。
    from . import word_files
    import shutil

    word_files.checked(work, rel)
    if not rel.lower().startswith(ops.SCRATCH):
        return rel, path, ''
    directory = work
    for part in Path(ops.PROCESSED).parts:
        directory /= part
        directory.mkdir(exist_ok=True)
        word_files.checked(work, directory.relative_to(work), directory=True)
    for n in range(1, 10001):
        dest = directory / (path.name if n == 1 else f'{path.stem}_{n}{path.suffix}')
        target = dest.relative_to(work).as_posix()
        try:
            with word_files.opened(work, rel) as src, dest.open('xb') as out:
                shutil.copyfileobj(src, out)
        except FileExistsError:
            word_files.checked(work, target)
            if not ops.filecmp.cmp(path, dest, shallow=False):
                continue
        word_files.checked(work, target)
        return target, dest, f'已从草稿区取用 {target}。'
    raise Bad('处理过的素材里同名文件太多，请改名再换。')
