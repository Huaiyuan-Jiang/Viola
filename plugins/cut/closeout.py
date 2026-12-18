"""Check only the current job. A draft list or an unversioned result cannot justify stopping."""
import hashlib
import json
from pathlib import Path
import sys

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = Path(__file__).resolve().parent.name

from . import main, review_log as log, saved_review as saved
from .delivery import ERRORS

USAGE = '交付前用 cut review --close 查本次任务的交付物、待修项和后台导出。'


def segments(root, scratch, name):
    for box in saved.command_boxes(root, scratch, Path(name).stem):
        data = saved.obj(saved.read(box / 'proof.json'))
        if data.get('film') != name or not data.get('exportIdentity') or saved.capture(root, box, name) != data['exportIdentity']:
            continue
        doc = saved.obj(saved.read(box / 'timeline.json', 64 * saved.LIMIT))
        tracks = doc.pop('tracks')
        pieces = []
        for n, track in enumerate(tracks):
            for c in track.pop('clips'):
                pieces.append((float(c.get('start', 0)), n, saved.digest(c)))
        if len(pieces) <= 2000:
            return dict(parts=[h for _, _, h in sorted(pieces)], global_sha=saved.digest(doc, tracks), unit='片段')
    return {}


def snapshot(root, name, scratch):
    if name.startswith('.'):
        raise ValueError()
    path = log.check_path(root, name)
    st = path.stat()
    if not st.st_size:
        raise ValueError()
    digest = log.sha(path)
    out = dict(sha256=digest, stamp=[st.st_ino, st.st_size, st.st_mtime_ns])
    if path.suffix.lower() in log.MEDIA:
        out.update(segments(root, scratch, name))
    if path.suffix.lower() in log.TEXT and st.st_size <= 1024 * 1024:
        lines = path.read_text('utf-8-sig').splitlines()
        if len(lines) <= 2000:
            out['parts'] = [hashlib.sha256(line.encode()).hexdigest() for line in lines]
    if path.stat().st_mtime_ns != st.st_mtime_ns:
        raise ValueError()
    return out


def affected(before, after):
    """Stable indices allow retaining unrelated line/shot checks. A shifted range is never presumed safe."""
    if before == after:
        return []
    if not before or not after:
        return None
    changed = {i for i in range(max(len(before), len(after)))
               if i >= min(len(before), len(after)) or before[i] != after[i]}
    return sorted({j+1 for i in changed for j in (i-1, i, i+1) if 0 <= j < len(after)})


def waiting(root, scratch, job):
    notes = []
    for box in main.export_boxes(root, scratch):
        request = saved.obj(saved.read(box / 'request.json'))
        if str(request.get('piece')) != str(job) or request.get('folder') != str(root):
            continue
        state = main.final(box).get('state')
        if state not in main.END:
            notes.append(f'后台导出 {box.name} 尚无最终结果。先用 cut wait {box.name} 查结果，不要重复导出。')
    return notes


def decide(root, scratch, job, required, gate, started, previous=None, added=False):
    previous = previous or {}
    files, problems, notes, dirty = {}, [], [], {}
    if not required or added:
        problems.append('未核。用户追加了要求或缺少交付清单，请先核对当前任务卡。')
    if gate.get('passed') is not True or gate.get('fault') or gate.get('issues') or gate.get('unseen'):
        problems.append('未核。硬要求没有全部通过，请核对本次交付检查。')
    if not gate.get('checks') or any(c.get('state') != 'passed' for c in gate['checks']):
        problems.append('未核。缺硬要求的完整通过记录，请用 check 核对。')
    problems.extend(gate.get('remaining') or [])
    for name in dict.fromkeys(required):
        try:
            snap = files[name] = snapshot(root, name, scratch)
        except ERRORS:
            problems.append(f'未核。{name} 缺失、为空或不能读取，请补齐文件。')
            continue
        old = previous.get(name, {})
        checked = gate.get('versions', {}).get(name)
        if name not in (gate.get('looked') or []) or checked not in (snap['sha256'], snap['stamp']):
            problems.append(f'未核。{name} 缺本版检查，请复核当前文件。')
            if old.get('sha256') != snap['sha256']:
                dirty[name] = affected(old.get('parts'), snap.get('parts')) if 'parts' in snap and old.get('global_sha') == snap.get('global_sha') else None
    rows = log.records(root, scratch, started)
    issues, stale = log.pending(root, scratch, started, rows)
    problems.extend(log.unfiled(root, scratch, started, rows))
    for name in required:
        latest = next((row for row in reversed(log.current(rows)) if log.family(row['path']) == log.family(name)), None)
        if latest and not log.dismissed_only(latest, issues) and (latest['path'] in stale or latest['sha256'] != files.get(name, {}).get('sha256')
                       or latest['verdict'] == 'unsure'):
            problems.append(f'未核。{name} 的本版审片意见尚未确认。')
    for item in issues:
        if item.get('archived'):
            notes.append(log.advice(item))
        elif item['kind'] == 'suggest':
            notes.append('建议只回报。' + log.describe(item))
        else:
            problems.append(('必须改。' if item['kind'] == 'must' else '未核。') + log.describe(item))
    problems.extend(waiting(root, scratch, job))
    for name, rows in dirty.items():
        if rows:
            unit = files[name].get('unit', '行')
            notes.append(f'{name} 复核改动和相邻切点。第 ' + '、'.join(map(str, rows)) + f' {unit}。')
    status = '未完成。' if problems else '交付物齐全，本版硬要求已核，必改项已清。请停止修改。'
    if not problems and any(i.get('archived') for i in issues):
        status = '交付物齐全，仍有审片分歧，请告知用户并停止重试。'
    return dict(done=not problems, files=files, checked=gate.get('versions', {}), dirty=dirty,
                problems=problems, notes=notes, text='\n'.join([status, *problems, *notes]))


def run(data, emit=None):
    try:
        root = Path(data['work']).resolve(strict=True)
        scratch = data.get('scratch') or '.creator/scratch'
        job = str(data['job'])
        if not job.isdecimal():
            raise ValueError()
        base = '.creator/headless' if 'headless' in Path(scratch).parts else '.creator'
        folder = f'{base}/jobs/{job}/'
        card = saved.obj(saved.read(log.check_path(root, folder + 'card.json')))
        prev, gate, started, registered = {}, {}, None, None
        with log.check_path(root, folder+'events.jsonl').open(encoding='utf-8-sig') as stream:
            for line in stream:
                if not line.strip():
                    continue
                row = json.loads(line)
                if row['kind'] == 'job.start' and started is None:
                    started = row['t']
                if row['kind'] == 'cut.closeout':
                    prev = row['files']
                    registered = row['t']
                if row['kind'] == 'gate':
                    gate = row
                    if registered and registered <= row['t'] and not gate.get('versions'):
                        gate['versions'] = {name: f['sha256'] for name, f in prev.items()
                                            if f['stamp'][2] <= registered * 1e9}
        if started is None:
            raise ValueError()
        required = list(dict.fromkeys([*(card.get('deliver') or {}), *(data.get('required') or [])]))
        added = bool(data.get('added'))
        current = data.get('gate') or gate
        from .ops import project_entry
        if project_entry(root, base + '/events.jsonl').is_file():
            with log.check_path(root, base + '/events.jsonl').open(encoding='utf-8-sig') as messages:
                for line in messages:
                    if not line.strip():
                        continue
                    msg = json.loads(line)
                    if msg.get('kind') == 'msg' and msg.get('sender') == 'owner' and msg['t'] > current.get('t', started):
                        added = True
        result = decide(root, scratch, job, required, current, started, prev, added)
        if callable(emit):
            emit('closeout', **result)
        return result
    except ERRORS:
        return dict(done=False, text='未完成。未核。请核对本次任务卡、项目文件和核对记录。' + USAGE)


if __name__ == '__main__':
    sys.stdout.buffer.write(json.dumps(run(json.load(sys.stdin.buffer)), ensure_ascii=False).encode('utf8'))
