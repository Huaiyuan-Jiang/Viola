"""A delivery paragraph built from the desk's file references and actual review events."""
import json
from pathlib import Path

from . import review_log as log
from .ops import project_entry

USAGE = '交付时用 cut review --reply [项目内文件 …] 按交付记录列出打开入口、已核范围和未改项。'
MISSING = '这份文件没有交付记录。'
ERRORS = (log.Bad, OSError, TypeError, ValueError, KeyError, AttributeError, RecursionError, OverflowError)


def clean(name):
    return name.replace('\\', '/')


def deliveries(root, scratch, started):
    box = '.creator/headless' if 'headless' in Path(scratch).parts else '.creator'
    rel = box + '/events.jsonl'
    out = {}
    if not project_entry(root, rel).is_file():
        return out
    with log.check_path(root, rel).open(encoding='utf-8-sig') as stream:
        for line in stream:
            if not line.strip():
                continue
            e = json.loads(line)
            if e.get('kind') != 'msg' or e.get('to') != 'owner' or e.get('withdrawn') or e.get('t', 0) < started:
                continue
            refs = {clean(k).casefold(): v for k, v in (e.get('refs') or {}).items()}
            for name in e.get('delivered') or []:
                name = clean(name)
                out[name.casefold()] = (name, refs.get(name.casefold()))
    return out


def coverage(events, name, stamp):
    matches = [v for e in events if e['kind'] in ('look.review', 'review.receipt') for v in e['versions']
               if clean(v['film']).casefold() == name.casefold() and v['stamp'] == stamp]
    if not matches:
        return ['未核。没有本版的审看和审听记录，请用 look review 核对。']
    v = matches[-1]
    lines = [f"最近一次抽看 {len(set(v['frames'] + v['approx']))} 个时刻，审听 {v['audio']['seconds']:g} 秒。"]
    for key, label in [('video', '画面'), ('audio', '声音')]:
        gaps = v[key]['missing']
        if gaps is None:
            lines.append('未核。' + label + '时长未知。')
        elif gaps:
            lines.append('未核。' + label + '第 ' + '、'.join(f'{a:g} 至 {b:g}' for a, b in gaps) + ' 秒。')
    return lines


def reply(work, scratch, names=(), started=0, current=None):
    """current is a desk-provided snapshot of this handoff, never a model assertion."""
    root = Path(work)
    try:
        known = deliveries(root, scratch, started)
        for name, stamp in (current or {}).items():
            known[clean(name).casefold()] = (clean(name), stamp)
        want = dict.fromkeys(clean(n).casefold() for n in names) or known
        if not want:
            return '未核。' + MISSING + USAGE, 1
        events = log.records(root, scratch, started, ('cut.review', 'look.review', 'review.receipt'))
        rows = [e for e in events if e['kind'] == 'cut.review']
        from .saved_review import stamp as version
        checked = {}

        def digest(path):
            path = path.absolute()
            if path not in checked:
                before = version(path)
                value = log.sha(path)
                checked[path] = before, value
            return checked[path][1]

        issues, _ = log.pending(root, scratch, started, rows, digest=digest)
        shown = set()
        lines = log.unfiled(root, scratch, started, rows)
        for key in want:
            name, stamp = known.get(key, (key, None))
            try:
                if name.startswith('.') or not log.check_path(root, name).stat().st_size:
                    raise ValueError()
                path = root / name
                st = path.stat()
            except ERRORS:
                lines.append('未核。文件缺失、为空或路径无效，请核对项目内的交付路径。' + (MISSING if key not in known else ''))
                continue
            shown.add(log.family(name))
            lines.append(f'打开 @「{name}」。')
            if key not in known:
                lines.append('未核。' + MISSING)
            elif stamp != [st.st_ino, st.st_size, st.st_mtime_ns]:
                lines.append('未核。交付时的文件版本缺失或已变，请重新登记。')
            latest = next((row for row in reversed(log.current(rows)) if clean(row['path']).casefold() == key), None)
            if latest and latest['sha256'] == digest(path) and any(
                    i.get('archived') and log.family(i['path']) == log.family(name) for i in issues):
                lines.append('本版有审片分歧。')
            elif latest and latest['sha256'] == digest(path) and not any(
                    i['kind'] == 'must' and log.family(i['path']) == log.family(name) for i in issues):
                lines.append({'pass': '审片员已核本版并登记通过。', 'fix': '本版退回意见已撤销或复核，未另行登记通过。', 'unsure': '未核。审片员拿不准。'}[latest['verdict']])
            else:
                lines.append('未核。没有本版审片结论。')
            if path.suffix.lower() in log.MEDIA:
                lines.extend(coverage(events, name, [st.st_size, st.st_mtime_ns]))
            for item in issues:
                if log.family(item['path']) == log.family(name):
                    if item.get('archived'):
                        lines.append(log.advice(item))
                        continue
                    label = {'must': '必须改尚未清', 'suggest': '建议未销项', 'confirm': '未核，拿不准'}[item['kind']]
                    lines.append(label + '。' + log.describe(dict(item, path='')).strip())
        for item in issues:
            if item['kind'] == 'must' and log.family(item['path']) not in shown:
                lines.append(log.advice(item) if item.get('archived') else '必须改尚未清。' + log.describe(item))
        if any(version(p) != before for p, (before, _) in checked.items()):
            return '未核。核对期间文件有变化，请重新核对。', 1
        incomplete = any(s.startswith(('未核', '必须改', '本版审片退回')) for s in lines)
        return '\n'.join(lines), int(incomplete)
    except ERRORS:
        return '未核。请核对交付记录和审片记录是否完整。' + USAGE, 1
