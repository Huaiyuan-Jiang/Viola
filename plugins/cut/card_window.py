"""剪辑页只提交已保存的一集和勾选项。这里不执行命令，也不写项目。"""
import hashlib
import os
from pathlib import Path
import re
import stat
import threading
import time
import wave

from . import cards
from . import ops as o

INVALID = '请重新打开当前项目里已保存的一集。'
CHANGED = '时间线已变，请重新打开这一集。'
FAILED = '请检查时间线和素材是否在项目内，且没有使用链接。'
OPTIONS = ('motion', 'music', 'sfx')


def check_path(work, rel, *, missing_ok=False):
    if not isinstance(rel, str) or '\\' in rel or any(
            x in ('', '.', '..') or x.endswith((' ', '.')) or re.search(r'[:*?"<>|\x00-\x1f]', x)
            or re.fullmatch(r'(?i)con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]', x.split('.')[0].rstrip())
            for x in rel.split('/')):
        raise o.Bad(FAILED)
    path = o.project_entry(work, rel)
    if not o.live.plain_file(path) or (not missing_ok and not path.is_file()):
        raise o.Bad(FAILED)
    return path


def snapshot(work, file, expected):
    path = check_path(work, file)
    name, rel, source = o.episode(work, file)
    if rel != file or source != path or path.stat().st_size > 64 * 1024 * 1024:
        raise o.Bad(INVALID)
    if not path.stat().st_mode & stat.S_IWUSR or not os.access(path, os.W_OK):
        raise o.Bad('这一集是只读的，无法修改字卡效果。')
    if hashlib.sha1(o.read_bytes(path)).hexdigest() != expected:
        raise o.Bad(CHANGED)
    return name, path


def preview(work, edit, cancelled):
    file, expected = edit['file'], edit['hash']
    name, path = snapshot(work, file, expected)
    doc = o.load_doc(path, file)
    off = edit['off']
    if not off and doc.get(cards.MARK):
        return dict(message='这一集已有自动效果。要换效果，请先撤掉自动效果。')
    flags = ['--off'] if off else ['--no-' + k for k in OPTIONS if not edit[k]]
    for rel in {c['media'] for t in doc['tracks'] for c in t['clips'] if c.get('media')}:
        check_path(work, rel, missing_ok=off)
    if not off:
        book = o.PROCESSED + '/图形来源.jsonl'
        if not check_path(work, book, missing_ok=True).is_file():
            return dict(message='没有找到字卡来源记录。请使用项目里生成的口播字卡。')
        if os.environ.get('CREATOR_CUT_NO_FFMPEG') == '1' and (edit['music'] or edit['sfx']):
            return dict(message='本次自查关闭了声音分析，请只选缩放。')
    if cancelled():
        return dict(message=CHANGED)
    plan = cards.prepare(work, name, doc, {}, flags, cancelled=cancelled)
    if not callable(plan):
        return dict(message=plan or '请选用竖屏口播字卡铺满主轨、口播与画面等长的一集。')
    change = plan(doc)
    if any(t.get('locked') and t['id'] in change['tracks'] for t in doc['tracks']):
        return dict(message='要改的轨道已锁定，请先解锁。')
    after = change['apply'](doc)
    if cancelled():
        return dict(message=CHANGED)
    snapshot(work, file, expected)
    return dict(before=doc, after=after)


def request_cards(bridge, folder, edit):
    # 桥接在 held() 内分发。耗时的响度分析在后台运行，换项目或停止轮询后结束。
    work = bridge.folder
    if (edit.get('style') != 'cardEffects' or not isinstance(folder, str) or not work or Path(folder) != work
            or not bridge.same_folder(folder) or any(o.junction_or_link(p) for p in reversed((work, *work.parents)))):
        return dict(message=INVALID)
    job = getattr(bridge, 'card_job', None)
    if 'ticket' in edit:
        if (set(edit) not in ({'style', 'ticket'}, {'style', 'ticket', 'cancel'})
                or type(edit['ticket']) is not int or not job or job['work'] is not work
                or edit['ticket'] != job['ticket'] or type(edit.get('cancel', False)) is not bool):
            return dict(message=INVALID)
        if edit.get('cancel'):
            job['stop'].set()
            return dict(cancelled=True)
        job['seen'] = time.monotonic()
        if not job['done'].is_set():
            return dict(ticket=job['ticket'])
        bridge.card_job = None
        if job['stop'].is_set():
            return dict(message=CHANGED)
        if 'after' in job['result']:
            try:
                snapshot(work, job['file'], job['hash'])
            except (OSError, o.Bad, ValueError):
                return dict(message=CHANGED)
        return job['result']

    if (set(edit) != {'style', 'file', 'hash', 'off', *OPTIONS}
            or any(type(edit[k]) is not bool for k in ('off', *OPTIONS))
            or edit['off'] == any(edit[k] for k in OPTIONS)
            or not isinstance(edit['file'], str) or not re.fullmatch(r'时间线/[^/\\:]{1,80}\.json', edit['file'])
            or not isinstance(edit['hash'], str) or not re.fullmatch('[0-9a-f]{40}', edit['hash'])):
        return dict(message=INVALID)
    if job and not job['done'].is_set():
        return dict(message='上次字卡分析还没结束，请稍后再试。')
    bridge.card_serial = getattr(bridge, 'card_serial', 0) + 1
    bridge.card_job = job = dict(ticket=bridge.card_serial, work=work, stop=threading.Event(),
                                 file=edit['file'], hash=edit['hash'],
                                 seen=time.monotonic(), done=threading.Event(), result=dict(message=FAILED))

    def cancelled():
        return job['stop'].is_set() or bridge.folder is not work or time.monotonic() - job['seen'] > 30

    def run():
        try:
            job['result'] = preview(work, edit, cancelled)
        except o.Bad as exc:
            safe = {INVALID, CHANGED, '这一集是只读的，无法修改字卡效果。', '没有需要加的字卡效果。'}
            job['result'] = dict(message=str(exc) if str(exc) in safe else FAILED)
        except (OSError, TypeError, ValueError, KeyError, AttributeError, OverflowError, RecursionError, EOFError, wave.Error):
            pass
        finally:
            job['done'].set()

    threading.Thread(target=run, daemon=True).start()
    return dict(ticket=job['ticket'])
