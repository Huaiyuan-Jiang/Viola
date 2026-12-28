"""按表替换轨道。制表结果由调用方提供，插件不运行脚本。"""
import argparse
import hashlib
import json
import re
import zlib
from copy import deepcopy

from . import ops as o, quiet_film, unmasked


def check_log(work, name):
    for suffix in ('.lock', '.busy.json', '.live.jsonl', '.live.1.jsonl'):
        rel = f'.creator/cut/{name}{suffix}'
        if not o.live.plain_file(o.project_entry(work, rel)):
            raise o.Bad(f'{rel} 有链接或不是普通文件。请换成项目内独立文件。')


def snapshot(work, given, *, mixed=False):
    rel, path = o.media_path(work, given, independent=True)
    if mixed and path.suffix.lower() != '.json':
        raise o.Bad('混合编辑请用项目里的 .json 清单。')
    if not mixed and path.suffix.lower() not in ('.tsv', '.csv'):
        raise o.Bad(f'{rel} 要用 .tsv 或 .csv 文件。')
    from . import word_files
    with word_files.opened(work, rel) as f:
        raw = f.read(o.BIGGEST + 1)
    if len(raw) > o.BIGGEST:
        raise o.Bad(f'{rel} 超过 5 MB，请拆小后再放。')
    return rel, raw


def changed_since(work, name, doc, revision, lanes):
    '''从那一版到现在，这几条轨里哪几条变了。那一版没存下来就回 None，分不清。'''
    from . import history
    try:
        old = [history._version(work, name, v['id']) for v in history._versions(work, name, '')['versions'] if v['revision'] == revision]
    except (o.Bad, OSError, ValueError, KeyError, zlib.error):
        return None
    now = {t['id']: t for t in doc['tracks']}
    return None if not old else [tid for tid in lanes if any(next((t for t in d['tracks'] if t['id'] == tid), None) != now.get(tid) for d in old)]


def same_lanes(work, a, rel, name, doc, todo):
    '''版号对不上时，只看这次要用的轨：要换掉的，和排画面时照着的声音（写了 --fit 会照现在的声音重算，不用比）。'''
    if a.expect_version is None or int(a.expect_version) == doc['revision']:
        return
    lanes = list(dict.fromkeys([r['track'] for r in todo] + ([] if a.fit else [t['id'] for t in doc['tracks'] if t['kind'] == 'audio'])))
    moved = changed_since(work, name, doc, int(a.expect_version), lanes)
    if moved == []:
        return
    now = [o.track_of(doc, tid) for tid in moved or () if any(t['id'] == tid for t in doc['tracks'])]
    raise o.Bad(f'{rel} 没有写入时间线。预期第 {a.expect_version} 版，实际第 {doc["revision"]} 版，'
                + (f'这中间 {"、".join(o.label(t) for t in now) or "、".join(moved)} 变了。' if moved else '那一版没有存档，分不清哪条轨变了。')
                + f'先用 cut show "{name}" 核对，确定还照这张单子放，就把命令里的 --expect-version {a.expect_version} 改成 --expect-version {doc["revision"]} 再发。单子没变，不用重新制表。')


def verify(a, ctx, rel, raw, timeline, original):
    errors, again = [], ''
    data = json.loads(original.decode('utf-8-sig'))
    current = data.get('revision')
    if type(current) is not int or current < 0:
        errors.append(f'{timeline} 的 revision 缺失或无效，版本未核。')
    elif a.expect_version is not None:
        if not re.fullmatch('[0-9]+', a.expect_version):
            errors.append(f'--expect-version {a.expect_version!r} 要填非负整数。')
        elif int(a.expect_version) != current and (int(a.expect_version) > current or not a.replace):
            errors.append(f'{timeline} 预期第 {a.expect_version} 版，实际第 {current} 版。')
            again = f'清单没变、核对过还要放，就把 --expect-version {a.expect_version} 改成 --expect-version {current} 再发。'
    if a.producer_exit is not None:
        if not re.fullmatch(r'-?[0-9]{1,10}', a.producer_exit):
            errors.append(f'--producer-exit {a.producer_exit!r} 应填制表脚本的整数退出码，只有 0 表示成功。')
        elif int(a.producer_exit):
            errors.append(f'制表脚本失败，退出码 {a.producer_exit}。没有使用原来的清单。')
    digest = hashlib.sha256(raw).hexdigest()
    if a.expect_sha256 is not None:
        if not re.fullmatch('[0-9a-fA-F]{64}', a.expect_sha256):
            errors.append('--expect-sha256 要填本次制表成功时输出的 64 位十六进制摘要。')
        elif a.expect_sha256.lower() != digest:
            errors.append('清单和预期摘要不符，可能是旧表。')
    if 'rows_producer' in ctx:
        result = ctx['rows_producer']
        if not isinstance(result, dict) or type(result.get('exit_code')) is not int:
            errors.append('未核，缺少本次制表脚本的退出码。')
        elif result['exit_code'] != 0:
            errors.append(f'制表脚本失败，退出码 {result["exit_code"]}。')
        elif result.get('path') != rel or result.get('sha256') != digest:
            errors.append('未核，本次制表的文件路径或摘要缺失或不符。')
    if errors:
        raise o.Bad(f'{rel} 没有写入时间线。' + ''.join(errors) +
                    f'先用 cut show "{a.episode}" 核对版本。' + (again if again and len(errors) == 1 else '重新制表成功后用本次输出重试。'))


def identity(work, rel):
    path = o.project_entry(work, rel)
    if not o.live.plain_file(path) or not path.is_file():
        raise o.Bad(f'{rel} 请换成项目内独立的普通文件。')
    from .saved_review import stamp
    if not path.stat().st_size:
        raise o.Bad(f'{rel} 是空文件，请换成完整素材。')
    try:
        return stamp(path)
    except (ValueError, OSError) as error:
        raise o.Bad(f'{rel} 的文件状态未核。请确认素材已复制完毕，使用项目内的独立文件。') from error


def cards_for_draft(work, name, draft, ctx, lanes):
    from . import cards
    try:
        path = o.project_entry(work, o.PROCESSED + '/图形来源.jsonl')
        if not o.live.plain_file(path) or not path.is_file():
            return draft, ''
        effect = cards.prepare(work, name, draft, ctx, [], automatic=True)
        if not callable(effect):
            return draft, effect
        change = effect(draft)
        for tid in change['tracks']:
            if tid not in lanes:
                if any(t['id'] == tid for t in draft['tracks']):
                    o.open_track(o.track_of(draft, tid))
                lanes.append(tid)
        return change['apply'](draft), change['say'](draft)
    except (o.Bad, OSError, ValueError, KeyError) as error:
        return draft, f'字卡效果未核（{type(error).__name__}）。用 cut cards "{name}" 核对。'


def prepare(work, me, a, sets, name, doc, rel, todo, refs, lanes, cancelled=None):
    draft = deepcopy(doc)
    gone = []
    if a.replace:
        for tid in lanes:
            track = o.track_of(draft, tid)
            if track['clips']:
                gone.append(f'{o.label(track)}上的 {len(track["clips"])} 段')
                track['clips'] = []

    got, ids, sides, spans, errors, copies = dict(sided=set()), [], [], {}, [], {}
    soft = False
    for r in todo:
        if cancelled and cancelled():
            raise o.Bad('已停止核对。')
        media = r['media']
        try:
            if media.lower().startswith(o.SCRATCH):
                if cancelled is not None:  # 窗口预览不能在项目里复制临时文件
                    raise o.Bad('请先把临时素材放进项目素材文件夹。')
                if media not in copies:
                    if identity(work, media) != refs[media][1]:
                        raise o.Bad('草稿区素材已变，请核对后重试。')
                    src = o.project_entry(work, media)
                    copies[media] = o.bring_in(work, media, src)[0]
                media = copies[media]
                if media not in refs:
                    refs[media] = (r['line'], identity(work, media))
            # 文件名、理由即使像选项也只是数据。复用单段的帧、淡入淡出、变速和关键帧校验。
            args = argparse.Namespace(episode=name, media=media, track=r['track'], inn=r['inn_arg'],
                                      dur=r['dur_arg'], at=repr(r['at']), why=r['why'], force=a.force)
            cid = o.add_one(work, me, args, sets, None, got, False, draft)
            _, clip = o.clip_of(draft, cid)
            start, end = clip['start'], clip['start'] + clip['duration']
            info = spans.setdefault(r['track'], [0, start, end])
            info[:] = [info[0] + 1, min(info[1], start), max(info[2], end)]
            ids.append(cid)
            soft |= got['soft']
            if got['side'] and got['side'] not in sides:
                sides.append(got['side'])
        except (o.Bad, OSError) as error:
            why = o.plain_os(error) if isinstance(error, OSError) else str(error)
            errors.append(f'{rel} 第 {r["line"]} 行（{media}，入点 {r["inn_arg"]}，时长 {r["dur_arg"]}）{why}')
    if errors:
        raise o.Bad('\n'.join(errors) + '\n一段都没放。改好以上各行再用原命令重试。')

    return draft, gone, ids, sides, spans, soft


def check_sources(work, rel, raw, refs, *, mixed=False):
    if snapshot(work, rel, mixed=mixed)[1] != raw:
        raise o.Bad(f'{rel} 在校验后变了。请核对新表后重试，一段都没放。')
    for media, (line, before) in refs.items():
        try:
            if identity(work, media) != before:
                raise o.Bad('素材已变。')
        except (o.Bad, OSError) as error:
            raise o.Bad(f'{rel} 第 {line} 行的 {media} 未核，请核对素材后重试。') from error


def commit(work, me, a, ctx, sets, name, doc, original, rel, raw, todo, gaps, refs, sheet=None):
    lanes = list(dict.fromkeys(r['track'] for r in todo))
    if (a.replace and not a.expect_sha256 and 'rows_producer' not in ctx
            and any(o.track_of(doc, tid)['clips'] for tid in lanes)):
        from . import word_files
        _, table_stat = word_files.checked(work, rel)
        _, timeline_stat = word_files.checked(work, f'{o.DIR}/{name}.json')
        if table_stat.st_mtime_ns < timeline_stat.st_mtime_ns:
            raise o.Bad(f'{rel} 比当前时间线旧，未核对它是不是这次生成的清单。原有片段没动。'
                        f'请重新制表后再替换。确实要用这张表，先核对内容，再在原命令后加 '
                        f'--expect-version {doc["revision"]} --expect-sha256 {hashlib.sha256(raw).hexdigest()}。')
    o.guard(work, name, me, lanes, a.force)
    draft, gone, ids, sides, spans, soft = prepare(work, me, a, sets, name, doc, rel, todo, refs, lanes)
    draft, effects = cards_for_draft(work, name, draft, ctx, lanes)
    cleared = '替换了 ' + '、'.join(gone) + '，' if gone else ''
    summary = o.rows_summary(work, name, draft, todo, gaps, ids, spans, sides, soft, cleared, doc['revision'] + 1, sheet)
    if effects:
        summary += '\n' + effects
    if a.replace:
        summary += quiet_film.reset(name, doc, draft, lanes)
    summary += quiet_film.told(name, quiet_film.together(draft, set(ids)))
    if 'rows_producer' not in ctx and a.producer_exit is None:
        summary += '\n制表脚本退出码未核。串接命令时只在制表成功后运行 cut add。'

    def apply(_):
        check_sources(work, rel, raw, refs)
        o.episode(work, name)
        return draft

    def plan(current):
        check_log(work, name)
        if current != doc:
            raise o.Bad(f'{rel} 校验期间时间线变了。先用 cut show "{name}" 核对版本。')
        return dict(what=o.fill('op.add'), tracks=lanes, track=lanes[0], new=ids[0],
                    expected=hashlib.sha256(original).hexdigest(), rows=len(todo), apply=apply, say=lambda _: summary)

    reasons = list(dict.fromkeys(r['why'] for r in todo if r['why']))
    why = '。'.join(reasons)
    return unmasked.batch(work, doc, draft, o.step(work, me, name, 'add', plan, why if len(why) <= 500 else why[:499] + '…', a.force))


def window(folder, edit, cancelled=lambda: False):
    """先列出受影响的轨道。确认时重新算一遍，两次都不在桥接进程保存时间线。"""
    from . import plans, saved_review as safe, word_files
    try:
        fields = {'style', 'file', 'hash', 'track', 'rel', 'packed', 'digest'}
        if (not isinstance(edit, dict) or set(edit) != fields or edit['style'] != 'replaceRows'
                or type(edit['packed']) is not bool
                or not all(isinstance(edit[k], str) and len(edit[k]) <= 512 for k in fields - {'packed'})
                or not re.fullmatch('[a-f0-9]{40}', edit['hash'])
                or not re.fullmatch('(?:[a-f0-9]{64})?', edit['digest'])
                or any(not part or part.startswith('.') for part in re.split(r'[/\\]', edit['rel']))):
            raise o.Bad('请重新选择已保存的一集和项目内的清单。')
        work = word_files.root(folder)
        file = safe.relative(edit['file'], o.DIR, '.json')
        name, target, path = o.episode(work, file)
        original = safe.read(path, 64 * safe.LIMIT)
        if target != file or hashlib.sha1(original).hexdigest() != edit['hash'] or cancelled():
            raise o.Bad('这一集已变，请重新核对。')
        doc = o.load_doc(path, file, raw=original)
        track = edit['track']
        if track and o.track_of(doc, track)['kind'] not in ('video', 'audio'):
            raise o.Bad('请选择画面轨或声音轨。')
        rel, raw = snapshot(work, edit['rel'])
        _, rows = o.read_rows(work, rel, source=(rel, raw))
        if any(any(p.startswith('.') for p in re.split(r'[/\\]', r.get('media', ''))) for r in rows):
            raise o.Bad('请把清单里的临时素材复制到项目素材文件夹，并改好表里的路径。')
        refs = {}
        todo = o.check_rows(work, doc, name, rel, rows, track, '', True, edit['packed'], refs, cancelled=cancelled)
        todo = [r for r in todo if not r.get('gap')]
        if not todo:
            raise o.Bad('清单里没有要放的片段。请补上素材再核对。')
        lanes = list(dict.fromkeys(r['track'] for r in todo))
        check_log(work, name)
        if o.project_entry(work, f'.creator/cut/{name}.busy.json').is_file():
            o.guard(work, name, plans.OWNER, lanes, False)
        args = argparse.Namespace(replace=True, force=False)
        draft, _, _, sides, spans, _ = prepare(work, plans.OWNER, args, [], name, doc, rel,
                                              todo, refs, lanes, cancelled)
        check_sources(work, rel, raw, refs)
        safe.timeline(work, file, edit['hash'])
        if cancelled():
            raise o.Bad('已停止核对。')
        older = word_files.checked(work, rel)[1].st_mtime_ns < word_files.checked(work, file)[1].st_mtime_ns
        marks = [file, edit['hash'], track, edit['packed'], rel, hashlib.sha256(raw).hexdigest(),
                 older, refs, spans]
        digest = hashlib.sha256(json.dumps(marks, sort_keys=True).encode()).hexdigest()
        if not edit['digest']:
            notes = ['这份清单比时间线旧，请确认没有选错。'] if older else []
            for tid, (count, start, end) in spans.items():
                old = o.track_of(doc, tid)
                notes.append(f'{o.label(old)}会移除原有的 {len(old["clips"])} 段，放入 {count} 段，'
                             f'从第 {o.sec(start)} 秒到第 {o.sec(end)} 秒。')
            return dict(digest=digest, summary='\n'.join(notes + sides))
        if digest != edit['digest']:
            raise o.Bad('清单、素材或选项已变。没有替换，请重新核对。')
        return dict(digest=digest, before=doc, after=draft)
    except o.Bad as error:
        return dict(message=str(error))
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError, OverflowError):
        return dict(message='清单或素材未核。请重新打开这一集，并选用项目里的普通文件。')
