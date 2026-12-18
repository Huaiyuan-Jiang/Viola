"""单段同步。保持口播在时间线上的起点，后面的段落、音乐、标记不动。"""
import re

from . import ops, voice_guard
from .main import Bad
from .voice_guard import seconds, span


def end(c):
    return ops.r6(c['start'] + c['duration'])


def resize(c, kind, head, tail):
    """与普通 trim 共用截取、变速、淡化及关键帧规则。"""
    if c['duration'] - head - tail <= ops.EPS:
        raise Bad(f'{c["id"]} 只有 {seconds(c["duration"])} 秒，这样剪完就没有了。要整段不要就用 cut rm。')
    fresh = ops.stretch(c, max(0, -head), max(0, -tail))
    whole = fresh['duration']
    a, b = max(0, head), whole - max(0, tail)
    if a > ops.EPS or b < whole - ops.EPS:
        fresh = ops.piece(fresh, a, b, keep_transition=b >= whole - ops.EPS)
        if kind != 'text' and not c.get('solid'):
            fresh = ops.refade(c, fresh, a > ops.EPS, b < whole - ops.EPS)
    return fresh


def follows(t, c, voice):
    if t['kind'] not in ('text', 'video'):
        return False
    if c.get('group') or voice.get('group'):
        return bool(c.get('group') and c['group'] == voice.get('group'))
    if t['kind'] == 'video':
        return bool(t.get('main') or t['id'] == 'v1' or t.get('name') in ('画面', '主画面', '主轨'))
    return bool(re.search('字幕|caption|subtitle', str(t.get('name') or ''), re.I)
                or (not t.get('name') and t['id'] == 't1'))


def check_length(doc, c):
    if c.get('solid') or c.get('freeze') or 'text' in c:
        return
    info = ops.known(doc, c.get('media')) or {}
    if info.get('kind') == 'image' or ops.media_kind(c.get('media') or '') == 'image':
        return
    if c.get('in', 0) < -ops.EPS:
        raise Bad('素材入点不能早于 0 秒。')
    if not ops.finite(info.get('duration')):
        raise Bad('素材长度未核，请先核对素材再拉长。')
    if c.get('in', 0) + c['duration'] * c.get('speed', 1) > info['duration'] + ops.EPS:
        raise Bad(f'素材只有 {seconds(info["duration"])} 秒，请缩短片段。')


def follow(doc, own, old, fresh, head):
    """先算出所有改动，再查锁轨和重叠。遇到歧义不切开跨句片段。"""
    tids = [t['id'] for t in doc['tracks']]
    cids = [c['id'] for t in doc['tracks'] for c in t['clips']]
    if len(tids) != len(set(tids)) or len(cids) != len(set(cids)):
        raise Bad('轨道或片段编号重复，无法同步。请先用 cut show 核对编号。')
    if voice_guard.role(own, old, doc) != 'voice':
        raise Bad(f'{ops.label(own)} 未核为口播轨。请核对轨名，普通剪辑去掉 --sync。')
    left, right = old['start'], end(old)
    tail = ops.r6(old['duration'] - head - fresh['duration'])
    if abs(head) <= ops.EPS and abs(tail) <= ops.EPS:
        return {}
    changes, errors = {}, []
    for t in doc['tracks']:
        if t is own or t['kind'] == 'audio':
            continue
        edited = {}
        for c in t['clips']:
            a, b = c['start'], end(c)
            if b <= left + ops.EPS or a >= right - ops.EPS or not follows(t, c, old):
                continue
            if abs(head) <= ops.EPS and b <= min(right, right - tail) + ops.EPS and b < right - ops.EPS:
                continue
            prefix = f'{ops.label(t)} {c["id"]}（{span(a, b)}）'
            # 截去与口播同一段素材时间。贴着两端的片段也随口播延长。
            front = ops.r6(left + head - a)
            back = ops.r6(b - (right - tail))
            if a > left + ops.EPS:
                front = max(0, front)
            if b < right - ops.EPS:
                back = max(0, back)
            if max(abs(head), abs(front), abs(back)) <= ops.EPS:
                continue
            if a < left - ops.EPS or b > right + ops.EPS:
                errors.append(prefix + '跨过本句边界，请先用 cut split 分开。')
                continue
            if t.get('locked'):
                errors.append(prefix + '所在轨已锁定，请先解锁。')
                continue
            if front + back >= c['duration'] - ops.EPS or front >= c['duration'] - ops.EPS or back >= c['duration'] - ops.EPS:
                errors.append(prefix + '会整段消失，请减小裁剪量。')
                continue
            try:
                candidate = resize(c, t['kind'], front, back) if front or back else dict(c)
                candidate['start'] = ops.r6(candidate['start'] - head)
                if c.get('solid'):
                    candidate.pop('in', None)
                if front < 0 or back < 0:
                    check_length(doc, candidate)
                edited[c['id']] = candidate
            except Bad as error:
                errors.append(prefix + str(error))
        if edited:
            clips = sorted((edited.get(c['id'], c) for c in t['clips']), key=lambda c: c['start'])
            for a, b in zip(clips, clips[1:]):
                if (a['id'] in edited or b['id'] in edited) and end(a) > b['start'] + ops.EPS:
                    errors.append(f'{ops.label(t)} 的 {a["id"]} 与 {b["id"]} 重叠，请缩短到第 {seconds(b["start"])} 秒以内。')
            changes[t['id']] = edited
    if errors:
        raise Bad('同步失败，时间线没动。' + ''.join(errors))
    return changes


def apply(doc, changes):
    for t in doc['tracks']:
        edits = changes.get(t['id'])
        if edits:
            t['clips'] = [edits.get(c['id'], c) for c in t['clips']]


def describe(c):
    if not c.get('media') or c.get('freeze') or c.get('solid'):
        return f'时间线{span(c["start"], end(c))}'
    inn = c.get('in', 0)
    out = inn + c['duration'] * c.get('speed', 1)
    return f'时间线{span(c["start"], end(c))}，{c.get("media")} {span(inn, out)}' + ('（倒放）' if c.get('reverse') else '')


def summary(name, doc, t, c, fresh, changes):
    ids = [cid for group in changes.values() for cid in group]
    text = f'{c["id"]} 修改前为{describe(c)}。修改后为{describe(fresh)}。'
    if voice_guard.role(t, c, doc) != 'voice':
        return text
    follow_text = f'同步调整 {"、".join(ids)}。' if ids else '其他画面和字幕位置不变。'
    return text + follow_text + f'刀口听感未核，改后用 cut seams "{name}" --track {t["id"]} 复核。'


def window_trim(edit):
    """按播放头截取左端或右端。仅返回轨道副本，由窗口确认、撤销和保存。"""
    doc = edit['doc']
    t, c = ops.clip_of(doc, edit['id'])
    ops.open_track(t)
    at, side = edit['at'], edit['side']
    if (side not in ('left', 'right') or not ops.finite(at)
            or not c['start'] + ops.EPS < at < end(c) - ops.EPS):
        raise Bad('请把播放头放在选中片段里面。')
    head, tail = (at - c['start'], 0) if side == 'left' else (0, end(c) - at)
    fresh = resize(c, t['kind'], head, tail)
    fresh['start'] = c['start']
    changes = follow(doc, t, c, fresh, head)
    touched = sum(map(len, changes.values()))
    changes[t['id']] = {c['id']: fresh}
    draft = dict(tracks=[dict(track) for track in doc['tracks']])
    apply(draft, changes)
    return dict(tracks=draft['tracks'], detail=f'原来{describe(c)}。剪后{describe(fresh)}。同步调整 {touched} 段画面或字幕。')
