"""Collect a version-bound review packet. Creating pictures never counts as opening them."""
import argparse
import difflib
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import uuid

from . import main, ops, proof, review_log, saved_review as saved
from .delivery import ERRORS

USAGE = '审片取证用 cut evidence 集名 [--film 成片] [--script 文稿] [--max-chars 每行上限]，按镜头和字卡取帧并列出未核项。'
NAMES = ('镜头和字卡', '黑场', '静帧', '静音', '峰值', '分段响度', '字幕', '字层压住', '逐字差异')
NUMBER = r'-?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?'


def newer_unread(root, scratch, rel, sha, used):
    """同一条时间线上比 used 还新、却读不全的那次整片导出，没有就回 None。正在出的、没出成的不算。"""
    since = saved.check(saved.receipt(used)).st_mtime_ns
    for box in sorted((root / scratch / 'cut').iterdir()):
        if box == used or not re.fullmatch('[0-9a-f]{8}', box.name) or saved.newest(box) <= since:
            continue
        try:
            req = saved.obj(saved.read(box / 'request.json'))
            if (isinstance(req.get('file'), str) and req['file'] != rel or req.get('draft') or req.get('sound')
                    or req.get('start') is not None or req.get('end') is not None):
                continue
            if hashlib.sha256(saved.read(box / 'timeline.json', 64 * saved.LIMIT)).hexdigest() != sha:
                continue
        except FileNotFoundError:
            continue
        except ERRORS:
            return box
        try:
            result = saved.obj(saved.read(saved.receipt(box), 8 * saved.LIMIT))
            if result.get('state') == 'done' and (box / 'proof.json').exists() and saved.torn(box):
                return box
        except ERRORS:
            if not exporting(box):
                return box
    return None


def exporting(box):
    from . import export_status
    try:
        pid = export_status.process(box)
        return main.alive(pid) and export_status.matches(box, pid, main.started)
    except ERRORS:
        return False


def source(root, scratch, episode, film):
    ep, rel, path = ops.episode(root, episode)
    raw = saved.read(path, 64 * saved.LIMIT)
    doc = main.read(path, rel, raw=raw)
    sha = hashlib.sha256(raw).hexdigest()
    matches = []
    for box in saved.command_boxes(root, scratch, ep):
        try:
            if saved.obj(saved.read(box / 'request.json')).get('file') != rel:
                continue
            data = saved.obj(saved.read(box / 'proof.json'))
            name = data['film']
            if film and film != name:
                continue
            target = review_log.file(root, name)
            if not data.get('exportIdentity') or saved.capture(root, box, name) != data['exportIdentity']:
                continue
            if hashlib.sha256(saved.read(box / 'timeline.json', 64 * saved.LIMIT)).hexdigest() != sha:
                continue
            matches.append((target.stat().st_mtime_ns, name, box, data))
        except ERRORS:
            continue
    if not matches:
        raise ValueError('找不到与这版时间线一致的整片自查记录，请用 cut proof 核对集名和版本。')
    _, name, box, data = max(matches, key=lambda m: m[0])
    if not film and (other := newer_unread(root, scratch, rel, sha, box)):
        raise ValueError(f'导出记录 {other.name} 更新，但是读不全，不能确定该量哪一版，没有拿早的顶。要量读得全的 {name}，请加 --film {main.command_target(name)}；要量新的那版，请先重新导出整片。')
    return rel, sha, doc, name, box, data


def shots(doc, duration):
    out = []
    for track in doc['tracks']:
        if track.get('hidden') or track.get('kind') not in ('video', 'text'):
            continue
        if track['kind'] == 'text' and '字幕' in str(track.get('name')):
            continue
        for i, c in enumerate(track['clips'], 1):
            if not proof.visible(c):
                continue
            span = proof.span(c)
            if not span or not 0 <= span[0] < span[1] <= duration + .1:
                raise ValueError('片段起止超出成片，请用 cut show 核对。')
            a, b = span
            out.append(dict(track=track.get('id'), clip=c.get('id', i), start=a, end=b, at=(a + b) / 2))
    return sorted(out, key=lambda r: r['at'])


def ffmpeg(film, args, timeout):
    exe = shutil.which('ffmpeg')
    if not exe:
        raise ValueError('找不到 ffmpeg，请检查软件安装。')
    cmd = [exe, '-nostdin', '-nostats', '-hide_banner', '-xerror', '-hwaccel', 'none',
           '-protocol_whitelist', 'file,pipe', '-i', str(film), *args]
    done = subprocess.run(cmd, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, creationflags=main.HIDE)
    if done.returncode:
        raise ValueError('成片解码失败，请用 cut proof 核对文件。')
    return done.stdout, done.stderr.decode('utf-8', 'replace')


def analyze(film, audio, duration, timeout):
    args = ['-map', '0:v:0', '-vf', 'blackdetect=d=0.2,freezedetect=n=-50dB:d=1']
    if audio:
        args += ['-map', '0:a:0', '-af', 'silencedetect=n=-50dB:d=0.3,ebur128=peak=true:framelog=info']
    _, logs = ffmpeg(film, args + ['-progress', 'pipe:2', '-f', 'null', '-'], timeout)
    return readings(logs, audio, duration)


def readings(logs, audio, duration):
    ends = re.findall(r'out_time_us=(\d+)', logs)
    if 'progress=end' not in logs or not ends or int(ends[-1]) / 1e6 < duration - .15:
        raise ValueError('未读到片尾，请核对成片长度。')
    result = {}
    for label, key in [('黑场', 'black'), ('静帧', 'freeze'), ('静音', 'silence')]:
        if key == 'silence' and not audio:
            continue
        starts, stops = [list(map(float, re.findall(key + '_' + part + r':\s*(' + NUMBER + ')', logs)))
                         for part in ('start', 'end')]
        if len(starts) == len(stops) + 1:
            stops.append(duration)
        if len(starts) == len(stops) and all(a <= b for a, b in zip(starts, stops)):
            result[label] = list(zip(starts, stops))
    peaks = re.findall(r'\bPeak:\s*(' + NUMBER + r'|-inf)\s*dBFS', logs)
    if audio and peaks:
        result['峰值'] = peaks[-1] + ' dBTP'
    bins = {}
    for sec, loud in re.findall(r'\bt:\s*(' + NUMBER + r')\s+TARGET:.*?\bM:\s*(' + NUMBER + ')', logs):
        bins.setdefault(int(max(0, float(sec) - 1e-6) // 10), []).append(float(loud))
    if audio and bins and all(n in bins for n in range(math.ceil((duration - .1) / 10))):
        result['分段响度'] = [dict(start=i * 10, end=min(duration, (i+1)*10),
                               momentary_mean_lufs=round(10 * math.log10(sum(10**(v/10) for v in vs) / len(vs)), 2))
                           for i, vs in sorted(bins.items()) if i * 10 < duration]
    return result


def black_said(root, box, name, whole):
    """Black under captions, a logo or a small figure was looked for when this very film (`name`, the main version or another) was made; it is read
    from that record, never measured here, so nothing wrong with it touches the readings above. '' when it was looked for and there is none: 黑场
    then stands as measured."""
    try:
        result = saved.obj(saved.read(saved.receipt(box), 8 * saved.LIMIT))
        item = next(v for v in [result, *(result.get('more') or [])] if isinstance(v, dict) and v.get('file') == name)
        mostly = main.measured_of(root, item, box.name)['mostly_black'] if 'mostly_black' in item['measured'] else None
    except (*ERRORS, StopIteration, KeyError):
        mostly = None
    if mostly == [] and whole is not None:
        return ''
    return main.black_said(None if whole is None else [{'from': a, 'to': b} for a, b in whole], mostly)


def frame(film, at, timeout):
    # Input seeks are approximate. The receipt records requested times separately from exact reads.
    exe = shutil.which('ffmpeg')
    if not exe:
        raise ValueError('未安装 ffmpeg。')
    cmd = [exe, '-nostdin', '-v', 'error', '-hwaccel', 'none', '-protocol_whitelist', 'file,pipe',
           '-ss', f'{at:.6f}', '-i', str(film), '-frames:v', '1', '-vf',
           'scale=320:180:force_original_aspect_ratio=decrease,pad=320:180:(ow-iw)/2:(oh-ih)/2',
           '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-']
    done = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=main.HIDE, stdin=subprocess.DEVNULL)
    if done.returncode or len(done.stdout) != 320 * 180 * 3:
        raise ValueError(f'第 {at:g} 秒取帧失败，请核对成片。')
    return done.stdout


def sheets(root, folder, film, rows, deadline):
    import struct
    import time
    import zlib

    def chunk(tag, body):
        return struct.pack('>I', len(body)) + tag + body + struct.pack('>I', zlib.crc32(tag + body))

    samples = []
    times = sorted({row['at'] for row in rows})
    for i in range(0, len(times), 12):
        page = times[i:i+12]
        images = []
        for at in page:
            if time.monotonic() >= deadline:
                raise ValueError(f'取帧时间已用完，从第 {at:g} 秒起未核，请分段用 look frames。')
            images.append(frame(film, at, min(20, max(1, deadline - time.monotonic()))))
        if len(images) % 2:
            images.append(bytes(320 * 180 * 3))
        raw = b''.join(b'\0' + left[j:j+960] + right[j:j+960]
                       for left, right in zip(images[::2], images[1::2]) for j in range(0, len(left), 960))
        path = folder / f'{i//12+1}.png'
        header = struct.pack('>2I5B', 640, 180 * (len(images)//2), 8, 2, 0, 0, 0)
        path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))
        samples.append(dict(path=path.relative_to(root).as_posix(), sha=review_log.sha(path), approx=page))
    return samples


def differences(script, cues):
    left = ''.join(script.split())
    right = ''.join(''.join(c[2].split()) for c in cues)
    if not left or not right or max(len(left), len(right)) > 50000:
        raise ValueError('文稿或字幕为空，或超过五万字，请分段核对。')
    if left == right:
        return []
    return [dict(script_at=i+1, subtitle_at=j+1, script=left[i:end], subtitle=right[j:stop])
            for op, i, end, j, stop in difflib.SequenceMatcher(None, left, right, autojunk=max(len(left), len(right)) > 5000).get_opcodes()
            if op != 'equal']


def collect(root, scratch, a, ctx):
    import time
    deadline = time.monotonic() + main.wait_limit(ctx)
    rel, sha, doc, name, box, data = source(root, scratch, a.episode, a.film)
    film = root / name
    duration, audio = proof.num(data['length']), None
    if not duration or duration <= 0:
        raise ValueError('没有片长，请先用 cut proof 核对。')
    from . import masked
    picked, _, _ = masked.safe(root, film, 0, duration, '核对成片')
    if (root / picked).resolve() != film.resolve():
        raise ValueError(f'这份成片没有带全遮挡，请先核对 {picked}。')
    folder = box / f'evidence-{uuid.uuid4().hex[:8]}'
    folder.mkdir()   # 不用 mkdtemp：它建的夹，共用这个项目的人打不开
    from .handover import length
    measured, audio = length(film)
    found, missing = {}, {}
    if measured and abs(duration - measured) < .2 and audio is not None:
        try:
            found.update(analyze(film, audio, duration, max(1, deadline - time.monotonic())))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            for key in NAMES[1:6]:
                missing[key] = str(exc) if isinstance(exc, ValueError) else '读取超时或解码器不可用，请分段核查。'
    else:
        for key in NAMES[1:6]:
            missing[key] = '片长或轨道与自查记录无法对齐，请用 cut proof 核对。'
    if audio is False:
        for key in NAMES[3:6]:
            missing[key] = '成片没有音轨。'
    try:
        rows = shots(doc, duration)
        if not rows:
            raise ValueError('没有可见镜头或字卡，请检查时间线。')
        samples = sheets(root, folder, film, rows, deadline)
        found[NAMES[0]] = dict(shots=rows, pages=samples)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        missing[NAMES[0]] = str(exc) if isinstance(exc, ValueError) else '取帧失败，请用 look frames 分段核对。'
    black = black_said(root, box, name, found.get('黑场'))
    cues = main.subtitle_cues(doc)
    found['字幕'] = dict(count=len(cues), max_chars=a.max_chars,
                       outside=[dict(line=n, text=text, start=start, end=start+dur)
                                for n, (start, dur, text, clip) in enumerate(cues, 1)
                                if (proof.num(clip.get('start')) or 0) < 0 or start+dur > duration+.001 or
                                (a.max_chars and any(len(line) > a.max_chars for line in text.splitlines()))])
    script_sha = None
    if a.script:
        try:
            script = review_log.file(root, a.script)
            if script.suffix.lower() not in review_log.TEXT:
                raise ValueError('请用 --script 指定纯文字稿。')
            text = saved.read(script, 1024 * 1024)
            script_sha = hashlib.sha256(text).hexdigest()
            found['逐字差异'] = differences(text.decode('utf-8-sig'), cues)
        except ERRORS:
            missing['逐字差异'] = '请用 --script 指定项目内非空的定稿，检查字幕和文稿长度。'
    try:
        layouts = review_log.records(root, scratch, 0, ('look.layout',))
        last = next((e for e in reversed(layouts) if e.get('file') == rel and e.get('sha256') == sha), None)
        if last and last.get('complete') and last.get('lines'):
            found['字层压住'] = last['lines']
    except ERRORS:
        pass
    missing.setdefault('字层压住', f'缺本版字层范围，请用 look layout "{a.episode}"。')
    missing.setdefault('逐字差异', '缺定稿，请加 --script 文稿。')
    missing = {k: missing.get(k, '没量成，请检查成片音画。') for k in NAMES if k not in found}
    if saved.capture(root, box, name) != data['exportIdentity'] or review_log.sha(root / rel) != sha:
        raise ValueError('取证时文件已变，请重新选择版本。')
    report = dict(film=name, export=data['exportIdentity'], timeline=sha, script=a.script, script_sha256=script_sha, measured=found,
                  black=black, missing=missing, findings=data.get('findings', []), notes=data.get('notes', []))
    path = folder / 'report.json'
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), 'utf8')
    lines = [f'共 {len(NAMES)} 项，已量 {len(found)} 项。取证表在 {path.relative_to(root).as_posix()}。']
    if not a.film:
        lines.append(f'没写片名，量的是 {name}（导出记录 {box.name}）。要量别的版本请加 --film。')
    lines.extend(f'未核。{label}。{why}' for label, why in missing.items())
    if black:
        lines.append(f'黑场。{black}。')
    for k in NAMES[1:]:
        if k in found and not (k == '黑场' and black):
            lines.append(f'{k}。' + json.dumps(found[k], ensure_ascii=False)[:360])
    if NAMES[0] in found:
        lines.extend(p['path'] + '，按行从左到右约在第 ' + '、'.join(f'{t:g}' for t in p['approx']) + ' 秒。' for p in samples)
        if callable(ctx.get('emit')):
            st = film.stat()
            ctx['emit']('evidence', command='evidence', film=name, stamp=[st.st_size, st.st_mtime_ns],
                        duration=duration, video_track=True, audio_track=audio, samples=samples)
    return '\n'.join(lines), int(bool(missing))


def command(args, ctx):
    if '-h' in args or '--help' in args or args == ['help']:
        return USAGE, 0
    p = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    p.add_argument('episode')
    p.add_argument('--film')
    p.add_argument('--script')
    p.add_argument('--max-chars', type=int)
    try:
        a = p.parse_args(args)
        if a.max_chars is not None and a.max_chars < 1:
            raise ValueError('每行上限须为正整数。')
        return collect(Path(ctx['work']).resolve(), ctx.get('scratch') or '.creator/scratch', a, ctx)
    except ERRORS + (SystemExit,) as exc:
        reason = str(exc) if isinstance(exc, ValueError) and not isinstance(exc, UnicodeError) else '请检查项目内的普通文件和参数。'
        return f'共 {len(NAMES)} 项，已量 0 项。全部未核。{reason}\n{USAGE}', 1
