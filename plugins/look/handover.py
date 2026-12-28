"""从成员实际收到的材料重建审片记录。由交片核对独立运行，只读事件，不读模型的自述。"""
from contextvars import ContextVar
import hashlib
import json
import math
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

FILMS = {'.mp4', '.m4v', '.mov', '.mkv', '.webm', '.avi', '.ts', '.mxf'}
AUDIO = {'.wav', '.m4a', '.mp3', '.flac', '.ogg', '.aac'}


READS = ContextVar('look_handover_reads', default=None)


def track(root, path):
    files = READS.get()
    if files is not None:
        st = path.stat()
        files[path.relative_to(root).as_posix()] = [st.st_ino, st.st_size, st.st_mtime_ns]
    return path


def safe(root, path):
    """先逐级拒绝链接、目录联接及备用数据流，再读写。"""
    try:
        parts = path.relative_to(root).parts
        p = root
        for item in parts:
            if item in ('.', '..') or ':' in item or item.endswith((' ', '.')):
                return False
            p = p / item
            if p.is_symlink() or getattr(p.lstat(), 'st_reparse_tag', 0):
                return False
        return p.resolve(strict=True).is_relative_to(root)
    except (OSError, ValueError, RuntimeError):
        return False


def events(root, path, evidence_only=False):
    if not safe(root, path) or not path.is_file():
        return
    with track(root, path).open(encoding='utf-8-sig', errors='replace') as f:
        for n, line in enumerate(f, 1):
            if evidence_only and '.evidence' not in line:
                continue
            try:
                e = json.loads(line)
            except (ValueError, RecursionError):   # 嵌套极深的一行也只当读不懂，跳过
                continue
            if isinstance(e, dict) and isinstance(e.get('t'), (int, float)):
                yield n, e


def key(path):
    return str(path).replace(chr(92), '/').casefold()


def probe(path):
    """只读容器元数据，禁用网络和播放列表。"""
    try:
        tool = os.environ.get('LOOK_FFPROBE') or shutil.which('ffprobe')
        if tool:
            cmd = [tool, '-v', 'error', '-protocol_whitelist', 'file', '-format_whitelist',
                   'mov,matroska,avi,mpegts,mxf,wav,mp3,flac,ogg,aac', '-show_entries',
                   'format=duration:stream=codec_type', '-of', 'json', str(path)]
            data = json.loads(subprocess.check_output(cmd, timeout=6, stderr=subprocess.DEVNULL,
                                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)))
            kinds = {s['codec_type'] for s in data['streams']}
            seconds = float(data['format']['duration'])
            if math.isfinite(seconds) and seconds > 0:
                return seconds, 'video' in kinds, 'audio' in kinds
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError):
        pass
    return None, None, None


def union(parts, duration):
    merged = []
    for a, b in sorted(parts):
        a, b = max(0, a), min(duration, b)
        if b <= a:
            continue
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def summary(rows, duration, video, audio):
    out = dict(duration=duration, frames=sorted({t for r in rows for t in r.get('frames', [])}),
               approx=sorted({t for r in rows for t in r.get('approx', [])}))
    for name, present in [('video', video), ('audio', audio)]:
        parts = union([r[name] for r in rows if name in r], duration) if duration and present else []
        gaps = None
        if duration and present is not None:
            gaps = [[a, b] for a, b in zip([0] + [y for _, y in parts], [x for x, _ in parts] + [duration])
                    if a < b] if present else []
        out[name] = dict(ranges=parts, seconds=round(sum(b-a for a, b in parts), 6), missing=gaps, present=present)
    return out


def reviews(root, box, data):
    """同一轮的请托、签收和答复逐一相连，成员换人、追问、迟到的工具回执不能串进来。"""
    config = box / 'project.json'
    seats = json.loads(track(root, config).read_text('utf-8-sig'))['seats'] if safe(root, config) else {}
    reviewers = {s for s, v in seats.items() if v.get('trade') == '审片' or v.get('title') == '审片员'}
    asks = {}
    for _, e in events(root, box / 'events.jsonl'):
        if e['t'] < data['started'] and 'review_job' not in data:
            continue
        if e.get('kind') == 'msg.got' and e.get('id') in asks and e.get('job') is not None:
            asks[e['id']]['job'] = str(e.get('job'))
        if e.get('kind') != 'msg':
            continue
        if e.get('ask') and e.get('to') in reviewers:
            asks[e['id']] = dict(ask=e['id'], seat=e['to'], sender=e['sender'], start=e['t'])
        for i in (e.get('covers') or [e.get('re')]):
            a = asks.get(i)
            if a and e.get('sender') == a['seat'] and e.get('to') == a['sender'] and 'end' not in a:
                a['end'] = e['t']
    if 'review_job' in data:
        a = next((entry for entry in reversed(list(asks.values()))
                  if entry.get('job') == str(data['review_job']) and entry['ask'] == data.get('ask_id', entry['ask'])), None)
        if a and a['seat'] == data.get('seat', a['seat']):
            yield dict(a, end=a.get('end', float('inf')))
    else:
        yield from (a for a in asks.values() if 'end' in a)


def index(root, box, asks):
    """Viola取的图也能核对。按读取时刻向前查找对应的那一次生成。"""
    jobs = box / 'jobs'
    products, logs = {}, {}
    if not safe(root, jobs):
        return products, logs
    until = max(a['end'] for a in asks)
    for job in jobs.iterdir():
        if not job.name.isdecimal() or not safe(root, job):
            continue
        path = job / 'events.jsonl'
        if not safe(root, path):
            continue
        own = any(a.get('job') == job.name for a in asks)
        for n, e in events(root, path, evidence_only=not own):
            if e['t'] > until:
                continue
            if own and e.get('kind') in ('job.start', 'tool', 'tool_end'):
                logs.setdefault(job.name, []).append((n, e))
            if e.get('kind') not in ('look.evidence', 'reel.evidence', 'cut.evidence'):
                continue
            for row in e.get('samples', []):
                if isinstance(row, dict) and row.get('path') and row.get('sha'):
                    products.setdefault(key(row['path']), []).append((e['t'], job.name, n, e, row))
            if e.get('command') == 'resize' and e.get('files') and e.get('resized'):
                products.setdefault(key(e['files'][0]), []).append((e['t'], job.name, n, e, dict(sha=e['resized'])))
    return products, logs


def product(products, path, sha, when):
    for _ in range(10):
        matches = (p for p in products.get(key(path), []) if p[0] <= when and p[4]['sha'] == sha)
        best = max(matches, key=lambda p: p[0], default=None)
        if not best:
            return None
        when, job, line, e, row = best
        if e.get('command') != 'resize':
            return dict(film=e['film'], stamp=e['stamp'], duration=e.get('duration'), producer=[job, line],
                        video_track=e.get('video_track', True), audio_track=e.get('audio_track', True),
                        **{k: row[k] for k in ('frames', 'approx', 'audio') if k in row})
        path, sha = e['source'], e['original']
    return None


def opened(root, log, ask, products, metadata):
    pending = {}
    base = None
    for n, e in log:
        if e['kind'] == 'job.start' and e['seat'] == ask['seat']:
            base = e['base']
        if not base or not ask['start'] <= e['t'] <= ask['end'] or e.get('id') is None:
            continue
        if e['kind'] == 'tool' and e.get('canon') in ('read', 'read_image') and e.get('path'):
            pending[e['id']] = n, e
        if e['kind'] != 'tool_end' or e['id'] not in pending:
            continue
        line, read = pending.pop(e['id'])
        if e.get('ok') is not True or read['t'] > e['t']:
            continue
        name = read['path']
        ref = dict(file=name, lines=[line, n])
        if read.get('sha'):
            ref['sha'] = read['sha']
        if read['canon'] == 'read_image':
            p = product(products, name, read.get('sha'), read['t'])
            yield dict(ref, **(p if p and 'audio' not in p else {}))
            continue
        # 只认原生媒体读取。文本读取、截断的工具调用和取样命令都不算。
        # 普通文件读取成功也可能只返回说明文字。还须有原生媒体回执，不能靠扩展名认定。
        media = e.get('media')
        if not isinstance(media, dict):
            if base != 'gemini' or read.get('name') != 'read_file' or set(read.get('args', {})) - {'file_path', 'path'}:
                continue
            match = re.fullmatch(r'Read (?:media|audio|video) file(?: of type:?)? *[\[(]?(audio|video)/[\w.+-]+[\])]?[.]?',
                                 str(e.get('text', '')).strip(), re.I)
            if not match:
                continue
            media = dict(kind=match[1].lower())
        path = root / name
        if path.suffix.lower() not in FILMS | AUDIO or not safe(root, path) or not path.is_file():
            continue
        st = path.stat()
        stamp = media.get('stamp')
        if 'stamp' in media and stamp != [st.st_size, st.st_mtime_ns]:
            # 旧的原生读取没有保存时长。只记它来自旧版，不用现片的时长推算旧版读了多久。
            if (media.get('kind') in ('audio', 'video') and isinstance(stamp, list) and len(stamp) == 2
                    and all(type(v) is int and v >= 0 for v in stamp)):
                yield dict(ref, film=name, stamp=stamp, duration=None, video_track=None, audio_track=None)
            continue
        if st.st_mtime > read['t']:
            continue
        if path not in metadata:
            metadata[path] = probe(track(root, path))
        duration, video, audio = metadata[path]
        if not duration or media.get('kind') != ('video' if video else 'audio'):
            continue
        lo, hi = media.get('start', 0), media.get('end', duration)
        if not all(isinstance(t, (float, int)) and math.isfinite(t) for t in (lo, hi)) or not 0 <= lo < hi <= duration:
            continue
        if not video and audio and key(name) in products:
            with track(root, path).open('rb') as f:
                p = product(products, name, hashlib.file_digest(f, 'sha256').hexdigest(), read['t'])
            if p and 'audio' in p:
                start, end = p['audio']
                yield dict(ref, **dict(p, audio=[start + lo, min(end, start + hi)]))
                continue
        ref.update(film=name, stamp=[st.st_size, st.st_mtime_ns], duration=duration, video_track=video, audio_track=audio)
        if video:
            ref['video'] = [lo, hi]
        if audio and media.get('audio', True):
            ref['audio'] = [lo, hi]
        yield ref


def films(root, data):
    made = []
    for folder in (root / '导出', root / '交付'):
        if safe(root, folder) and folder.is_dir():
            for p in folder.rglob('*'):
                # cut 归档的旧版（导出/旧版/）和隐藏的临时导出（.creator-export-* 之类）不是这一轮交的片。
                if any(part.startswith('.') or part == '旧版' for part in p.relative_to(folder).parts):
                    continue
                try:
                    fresh = p.stat().st_mtime >= data['started'] - 1
                except OSError:   # 别的进程刚删改了这个文件
                    continue
                if p.suffix.lower() in FILMS and safe(root, p) and p.is_file() and fresh:
                    made.append(p)
    return [p for p in made if p.name in (data.get('reply') or '')] or made


def store(root, box, report):
    folder = box / 'scratch' / 'review'
    for p in (folder.parent, folder):
        p.mkdir(exist_ok=True)
        if not safe(root, p):
            raise ValueError('草稿路径不在项目内。')
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=folder, delete=False) as f:
        json.dump(report, f, ensure_ascii=False, indent=2, allow_nan=False)
    ident = hashlib.sha256(json.dumps([report['job'], report['ask']]).encode()).hexdigest()[:12]
    Path(f.name).replace(folder / f'{ident}.json')


def current_versions(root, report, metadata):
    # 只检查这次打开过的片名，不把项目里的其他导出算进这次请托。
    groups = {}
    for entry in report['versions']:
        groups.setdefault(key(entry['film']), []).append(entry)
    for entries in groups.values():
        name = entries[-1]['film']
        path = root / name
        stamp = None
        if safe(root, path) and path.is_file():
            st = track(root, path).stat()
            stamp = (st.st_size, st.st_mtime_ns)
        for entry in entries:
            entry['current'] = stamp is not None and entry['stamp'] == stamp
        if any(v['current'] for v in entries):
            continue
        info = (None, None, None)
        if stamp:
            info = metadata.get(path) or probe(path)
            after = path.stat()
            if stamp != (after.st_size, after.st_mtime_ns):
                raise ValueError('核对时换了片')
        report['versions'].append(dict(film=name, stamp=stamp, current=True, **summary([], *info)))


def audit(data, reports=None):
    root = Path(data['work']).resolve(strict=True)
    box = root / '.creator'
    if not safe(root, box):
        return []
    if safe(root, box / 'headless' / 'project.json') and 'headless' in Path(data['scratch']).parts:
        box = box / 'headless'
    asks = list(reviews(root, box, data))
    if not asks:
        return []
    products, logs = index(root, box, asks)
    metadata = {}
    targets = [] if 'review_job' in data else films(root, data)
    for p in targets:
        metadata[p] = probe(track(root, p))
    warnings = []
    for a in asks:
        job = a.get('job', '?')
        rows = list(opened(root, logs.get(job, []), a, products, metadata))
        report = dict(job=job, ask=a['ask'], seat=a['seat'], opened=rows, films={})
        # 即使没有新导出也汇总实际打开的每个版本。各份凭据不能相互补齐。
        report['versions'] = []
        versions = {(r['film'], tuple(r['stamp'])) for r in rows if r.get('film')}
        for film, stamp in sorted(versions):
            same = [r for r in rows if r.get('film') == film and tuple(r['stamp']) == stamp]
            first = next((r for r in same if r['duration']), same[0])
            coverage = summary(same, first['duration'], first['video_track'], first['audio_track'])
            report['versions'].append(dict(film=film, stamp=stamp, **coverage))
        if 'review_job' in data:
            current_versions(root, report, metadata)
        for p in targets:
            name = p.relative_to(root).as_posix()
            st = p.stat()
            match = [r for r in rows if key(r.get('film')) == key(name) and r.get('stamp') == [st.st_size, st.st_mtime_ns]]
            s = report['films'][name] = summary(match, *metadata[p])
            if s['video']['missing'] == [] and s['audio']['missing'] == []:
                continue
            total = f"{s['duration']:.3f} 秒" if s['duration'] else '时长未知'
            count = len(set(s['frames'] + s['approx']))
            sound = f"可证实审听 {s['audio']['seconds']:g} 秒" if s['audio']['present'] is not False else '没有音轨'
            gap = next((s[k]['missing'][0] for k in ('video', 'audio') if s[k]['missing']), None)
            sample = f'首段缺口在第 {gap[0]:g} 至 {gap[1]:g} 秒。' if gap else ''
            warnings.append(f"未核。审片员第 {job} 号任务的记录不足以证明《{p.name}》已看完、听完。全片 {total}，这版有 {count} 个抽样时刻，"
                            f"连续画面共 {s['video']['seconds']:g} 秒，{sound}。{sample}抽帧和试看版不能证明看完这版。"
                            "请补核缺少的部分，做不到就写清范围，不要说全片已核完。")
        try:
            store(root, box, report)
            if reports is not None:
                reports.append(report)
        except (OSError, ValueError):
            warnings.append('未核。审片记录未能写入草稿目录，请核对目录权限和链接。')
    return warnings


MISSING = '未核，审片范围没记到。请打开指定版本后运行 look review。'


def seconds(values):
    return '、'.join(f'{n:g}' for n in values)


def coverage_line(version):
    gaps = []
    for key, label in [('video', '画面'), ('audio', '声音')]:
        missing = version[key]['missing']
        if missing is None:
            gaps.append(label + '时长未知')
        elif missing:
            gaps.append(label + ' ' + '、'.join(f'{a:g} 至 {b:g} 秒' for a, b in missing))
    first = '未核完，' + '，'.join(gaps) if gaps else '各轨均有全长读取记录'
    name = ' '.join(str(version['film']).splitlines())
    if version.get('current') is False:
        from datetime import datetime
        try:
            when = datetime.fromtimestamp(version['stamp'][1] / 1e9).strftime('%Y-%m-%d %H:%M:%S')
        except (IndexError, TypeError, OverflowError, ValueError, OSError):
            when = '未知'
        return f'旧版《{name}》（修改时间 {when}）的读取不计入当前版本。'
    if version.get('current') and not version['stamp']:
        return f'未核完，找不到当前版本《{name}》。'
    times = sorted(set(version['frames']))
    approx = sorted(set(version['approx']) - set(times))
    frames = f'抽样 {len(times) + len(approx)} 个时刻'
    if times:
        frames += f'（{seconds(times)} 秒）'
    if approx:
        frames += f'（约 {seconds(approx)} 秒）'
    duration = f"{version['duration']:g} 秒" if version['duration'] else '未知'
    return (f"{first}。《{name}》总长 {duration}，{frames}，连续画面 {version['video']['seconds']:g} 秒，"
            f"审听 {version['audio']['seconds']:g} 秒。")


def receipt(data, emit=None):
    """直接答复和工具命令都只采信本次请托的读取事件。"""
    reports = []
    try:
        if data.get('review_job') and data.get('seat'):
            audit(dict(data, started=0), reports)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        return MISSING, 1
    if not reports:
        return MISSING, 1
    report = reports[0]
    if callable(emit):
        emit('review', ask=report['ask'], opened=report['opened'], versions=report['versions'])
    lines = [coverage_line(s) for s in report['versions']]
    return ' '.join(sorted(lines, key=lambda line: not line.startswith('未核'))) or MISSING, 0


def record(ctx):
    return receipt(dict(work=ctx['work'], scratch=ctx['scratch'], review_job=ctx.get('job'),
                        seat=ctx.get('seat')), ctx.get('emit'))


def handover(request):
    files, reports = {}, []
    token = READS.set(files)
    try:
        try:
            answer = audit(request, reports)
        except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError, AttributeError):
            answer = ['未核。无法完整读取本版审片记录，请检查项目记录和文件。']
    finally:
        READS.reset(token)
    applicable = any(r['films'] for r in reports)
    missing = [s for s in answer if s.startswith('未核')]
    state = '未核' if missing else '没过' if answer else '通过' if applicable else '不适用'
    detail = dict(handover=True, files=list(files), versions=files, trigger='本轮审片请托和实交影片',
                  state=state, missing=missing)
    if request.get('strict') is not True:
        answer = [dict(said=line, fixable=False) for line in answer]
    return answer, detail


if __name__ == '__main__':
    request = json.load(sys.stdin.buffer)
    if request.get('receipt'):
        answer = receipt(request)[0]
    else:
        answer, detail = handover(request)
        sys.stderr.buffer.write((json.dumps(detail, ensure_ascii=False) + '\n').encode('utf-8'))
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode('utf-8'))
