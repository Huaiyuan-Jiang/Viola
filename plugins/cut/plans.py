"""剪辑页按表另建一集。预览只读，确认时重新核对表、素材和项目，整集一次保存。"""
import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from . import history, live, ops

EXTENSIONS = {'.csv', '.tsv', '.json'}
OWNER = dict(seat='owner', job=None, title='用户')


def candidates(work):
    pending = [('', 0)]
    found = []
    for _ in range(450):
        if not pending or len(found) >= 200:
            break
        rel, depth = pending.pop(0)
        try:
            directory = ops.project_entry(work, rel) if rel else work
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name.startswith('.') or ops.junction_or_link(entry.path) or sys.platform == 'darwin' and not rel and entry.name == '原片备份':
                        continue
                    child = f'{rel}/{entry.name}' if rel else entry.name
                    if entry.is_dir(follow_symlinks=False):
                        if depth < 7 and entry.name not in (ops.DIR, 'node_modules') and len(pending) < 450:
                            pending.append((child, depth + 1))
                    elif (Path(entry.name).suffix.lower() in ('.csv', '.tsv') and entry.is_file(follow_symlinks=False)
                          and live.plain_file(entry.path) and entry.stat(follow_symlinks=False).st_size <= ops.BIGGEST):
                        found.append(child)
                        if len(found) >= 200:
                            break
        except (OSError, ops.Bad):
            continue
    return sorted(found, key=str.casefold)


def identity(work, rel):
    path = ops.project_entry(work, rel)
    if not live.plain_file(path) or not path.is_file():
        raise ops.Bad('请选项目里的普通文件。')
    st = path.stat()
    return (rel, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def build(work, name, rel):
    before = identity(work, rel)
    rel, text = ops.small_text(work, rel, EXTENSIONS, '剪辑表')
    rows, measured = ops.checked_rows(work, rel, text, standalone=True)
    refs = [before] + [identity(work, m) for m in sorted({row[0] for row in rows})]
    args = argparse.Namespace(episode=name, name='', source='', fps='', size='', plan=rel)
    _, _, plan = ops.prepare_new(work, args, (rows, measured))
    change = plan(None)
    doc = change['doc']
    at = 0.0
    for i, (media, inn, dur, shot) in enumerate(rows, 1):
        try:
            ops.plan_row(work, OWNER, name, media, inn, dur, shot, at, draft=doc)
        except ops.Bad as error:
            raise ops.Bad(f'第 {i} 段没有放好。{error}') from error
        at = ops.r6(at + dur)
    # 不把随机分配的片段编号放进指纹。改同名表、换同名素材、换目标集均须重新核对。
    signature = json.dumps([name, rel, text, refs, doc['canvas'], doc['media']], ensure_ascii=False, sort_keys=True).encode('utf8')
    digest = hashlib.sha256(signature).hexdigest()
    return change, refs, dict(digest=digest, count=len(rows), duration=at,
                              names=[shot or media for media, _, _, shot in rows[:5]], canvas=doc['canvas'])


def from_table(folder, edit, current):
    if not isinstance(folder, (str, Path)):
        return dict(error='tableMissing')
    work = Path(folder)
    if not current() or not work.is_absolute() or any(ops.junction_or_link(p) for p in [*reversed(work.parents), work]):
        return dict(error='tableChanged')
    if edit.get('action') == 'list':
        return dict(tables=candidates(work))
    action, name, rel = (edit.get(k) for k in ('action', 'name', 'rel'))
    if action not in ('check', 'create') or not all(isinstance(s, str) and s.strip() for s in (name, rel)):
        return dict(error='tableMissing')
    try:
        _, file, path = ops.episode(work, name, must=False)
        if file != f'{ops.DIR}/{name}.json':
            return dict(error='tableName')
        if path.exists():
            return dict(error='tableDuplicate')
        if (len(rel) > 512 or Path(rel).suffix.lower() not in EXTENSIONS or
                any(n.startswith('.') or ':' in n or not n for n in rel.replace('\\', '/').split('/'))):
            return dict(error='tableMissing')
        change, refs, info = build(work, name, rel)
        if not current() or any(identity(work, row[0]) != row for row in refs):
            return dict(error='tableChanged')
        if action == 'check':
            return info
        if edit.get('digest') != info['digest']:
            return dict(error='tableChanged')
        # 只允许创建新集，不接受页面传来的轨道内容或任意输出位置。
        path.parent.mkdir(exist_ok=True)
        if ops.project_entry(work, file) != path:
            return dict(error='tableChanged')
        with history._lock(work, name):
            _, file, path = ops.episode(work, name, must=False)
            if path.exists():
                return dict(error='tableDuplicate')
            ops.guard(work, name, OWNER, ['v1'], False)
            if not current() or any(identity(work, row[0]) != row for row in refs):
                return dict(error='tableChanged')
            doc = change['doc']
            ops.stamp(doc, OWNER, change['what'])
            data = json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False).encode('utf-8')
            history.save(path, data, creating=True)
        return dict(file=file, count=info['count'])
    except ops.Bad as err:
        return dict(message=str(err).splitlines()[0][:320])
    except (OSError, ValueError, RecursionError, OverflowError, live.Busy):
        return dict(error='tableChanged')
