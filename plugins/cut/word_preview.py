"""剪辑页的口播字幕。只接收选择项，不解析命令，也不执行转写或改时间线。"""
import hashlib
import re
import secrets
from pathlib import Path

from . import ops, word_files
from .main import Bad

CHANGED = '时间线变了，请重新预览。'


def _track(doc, key, kind):
    t = ops.track_of(doc, key)
    if t['kind'] != kind:
        raise Bad('请重新选择口播轨和字幕轨。')
    if t.get('locked'):
        raise Bad('所选轨道已锁定，请先解锁。')
    return t


def _listing(rows):
    # 防止在表格软件里打开时把素材名或口播内容当公式执行。
    def cell(value):
        text = re.sub(r'[\x00-\x1f]', ' ', str(value))
        return "'" + text if text.lstrip().startswith(('=', '+', '-', '@')) else text
    return ('\n'.join('\t'.join(map(cell, row)) for row in rows) + '\n').encode('utf-8-sig')


def _preview(work, edit):
    snap = edit.get('snap', 'off')
    if snap not in ('off', 'both', 'only') or (snap == 'only' and (edit.get('listing') or edit.get('to') or edit.get('replace'))):
        raise Bad('请重新选择字幕选项。')
    if set(edit) - {'snap'} != {'style', 'file', 'hash', 'revision', 'track', 'to', 'lines', 'replace', 'listing'}:
        raise Bad('请重新选择字幕选项。')
    most, replace = edit['lines'], edit['replace']
    if (type(most) is not int or most not in (1, 2) or type(replace) is not bool
            or type(edit['listing']) is not bool or type(edit['revision']) is not int
            or not all(isinstance(edit[k], str) for k in ('track', 'to')) or (replace and not edit['to'])):
        raise Bad('请重新选择字幕选项。')
    doc = ops.saved_timeline(work, edit['file'], edit['hash'])
    if doc['revision'] != edit['revision']:
        raise Bad(CHANGED)
    audio = _track(doc, edit['track'], 'audio')
    target = _track(doc, edit['to'], 'text') if edit['to'] else None
    clips = sorted((c for c in audio['clips'] if c.get('media') and not c.get('hidden')), key=lambda c: c['start'])
    if not clips:
        raise Bad('这条轨上没有口播片段。')
    table, via, missing = ops.word_table(work, clips)
    if missing:
        raise Bad('没有找到这些录音的本地逐词时间。请核对口播轨或导入现有字幕。' + '、'.join(missing[:6]))
    adjust = None
    if snap != 'off':
        places, moved, stuck, total = ops.snap_cuts(doc, audio, clips, table)
        ops.apply_word_cuts(audio, places)
        adjust = dict(places=places, moved=moved, stuck=stuck, delta=ops.r6(total))
        if snap == 'only':
            if hashlib.sha1(word_files.read(work, edit['file'], 64 << 20)).hexdigest() != edit['hash']:
                raise Bad(CHANGED)
            return dict(adjust=adjust, clips=[], notes=[], old=0), None
    cues, edges, used, repeats, pauses = ops.word_cues(doc, audio, clips, table, most)
    # 和 --put 一样，先舍入到 SRT 毫秒，再按 cut subs 的画布和样式拆长句。
    lines = ops.cues(ops.word_srt(cues))
    if len(lines) != len(cues):
        raise Bad('逐词时间有误，请检查转写文件。')
    end = 0
    for start, stop, _ in lines:
        if not end <= start < stop <= ops.LONGEST:
            raise Bad('字幕时间重叠或时长有误，请核对口播。')
        end = stop
        if target and not replace:
            try:
                ops.free(target, start, stop - start, hint='subs')
            except Bad:
                raise Bad(f'第 {start:g} 秒附近已有文字。请选择新轨，或确认替换整轨。') from None
    pieces, _, _ = ops.split_subtitles(doc, lines, [])
    fresh = ops.subtitle_clips(doc, lines, pieces, [])
    if not fresh or any(c['duration'] <= ops.EPS for c in fresh):
        raise Bad('字幕时长有误，请核对口播。')
    notes = [dict(at=at, text=f'第 {n} 段可能切到了「{word}」。') for n, word, at in edges]
    notes.extend(dict(at=start, text=f'口播停顿了 {stop-start:.2f} 秒。') for start, stop in pauses)
    notes.extend(dict(text=line) for line in repeats)
    notes.extend(dict(text=f'{media} 沿用 {source} 的逐词时间。') for media, source in via.items())
    result = dict(clips=fresh, notes=notes, old=len(target['clips']) if target else 0)
    if adjust is not None:
        result['adjust'] = adjust
    pending = None
    if edit['listing']:
        token = secrets.token_hex(16)
        result['ticket'] = token
        pending = dict(ticket=token, work=work, file=edit['file'], revision=doc['revision'],
                       track=audio['id'], to=edit['to'], clips=fresh,
                       data=_listing(ops.word_rows(work, clips, table, used)))
    # 扫描转写期间可能有其他成员改动了这一集。
    if hashlib.sha1(word_files.read(work, edit['file'], 64 << 20)).hexdigest() != edit['hash']:
        raise Bad(CHANGED)
    return result, pending


def _save(work, edit, pending):
    if (not pending or type(edit.get('revision')) is not int or set(edit) != {'style', 'hash', 'revision', 'ticket'}
            or pending['work'] != work or pending['ticket'] != edit['ticket']):
        raise Bad(CHANGED)
    doc = ops.saved_timeline(work, pending['file'], edit['hash'])
    if doc['revision'] != edit['revision'] or doc['revision'] <= pending['revision']:
        raise Bad(CHANGED)
    _track(doc, pending['track'], 'audio')
    # 新轨编号由窗口分配。必须能在刚保存的同一条文字轨上核到本次生成的每条字幕。
    def key(c):
        return c['id'], c['start'], c['duration'], c.get('text')
    expected = set(map(key, pending['clips']))
    if not any(t['kind'] == 'text' and not t.get('locked') and (not pending['to'] or t['id'] == pending['to'])
               and expected.issubset(map(key, t['clips'])) for t in doc['tracks']):
        raise Bad(CHANGED)
    name = '口播清单_' + secrets.token_hex(8) + '.tsv'
    return dict(file=word_files.save_new(work, name, pending['data']))


def reply(folder, edit, pending=None):
    try:
        work = Path(folder)
        if edit.get('style') == 'wordPreview':
            return _preview(work, edit)
        if edit.get('style') == 'wordList':
            return _save(work, edit, pending), None
        raise Bad('无法识别字幕选项。')
    except Bad as error:
        return dict(message=str(error)), None
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        return dict(message='请检查项目里的时间线和逐词文件。'), None
