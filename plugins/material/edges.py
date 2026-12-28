"""Local speech boundaries. Keep word times and manual edits authoritative."""

from array import array
import math
import operator
import subprocess
import sys
import time

HZ = 200  # 5 ms windows, retain energy only
NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def energies(pcm, channels):
    block = 8000 * channels // HZ
    try:
        import numpy as np
    except ImportError:
        np = None
    if np is not None:
        values = np.frombuffer(pcm, dtype=np.int16)
        frames = values[: len(values) // block * block].reshape(-1, block)
        power = np.einsum('ij,ij->i', frames, frames, dtype=np.float64) / block
        db = 10 * np.log10(np.maximum(power, 0.001) / (32768**2))
        result = array('f')
        result.frombytes(db.astype(np.float32).tobytes())
        return result
    samples = memoryview(pcm).cast('h')
    result = array('f')
    for i in range(0, len(samples) - block + 1, block):
        row = samples[i : i + block]
        power = sum(map(operator.mul, row, row)) / block
        result.append(10 * math.log10(max(power, 0.001) / (32768**2)))
    return result


def loose(path):
    """是不是 ts、mpg 这一类：里面没有跳转用的目录，跳过去靠估。看内容认，不看名字，下载来的常有内容是 ts、名字叫 .mp4 的；读不到内容才看名字。"""
    try:
        with open(path, 'rb') as f:
            head = f.read(2048)
    except OSError:
        head = b''
    if len(head) < 1024:
        return str(path).lower().endswith(('.ts', '.mts', '.m2ts', '.m2t', '.mpg', '.mpeg', '.vob'))
    return head[:3] == b'\0\0\1' or any(all(head[k + n * i] == 0x47 for i in range(5)) for n in (188, 192, 204) for k in range(n))


HOLE = 1.0   # 声音的时刻一下跳过这么多秒，才算中间断过


def holes(path, env=None):
    """ts、mpg 里声音中间断过的地方：[(解出来的声音的第几秒, 空了几秒)]。声音解成一整串的时候，空着的那几秒不会自己出来，后面整截都早了，
    和画面、字幕对不上：用的人要照这个把空着的几秒补上。没断过的、别的格式、问不出来的回空的，读法和以前一字不差。
    时刻往回跳的不算空，ffmpeg 会接着前面往后放。"""
    if not loose(path):
        return []
    cmd = ['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'packet=pts_time,duration_time', '-of', 'csv=p=0', str(path)]
    try:
        out = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN, timeout=1800, env=env).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found, heard, last = [], 0.0, None
    for row in out.decode('ascii', 'replace').splitlines():
        try:
            at, long = (float(x) for x in row.split(',')[:2])
        except ValueError:   # 没写时刻的那一包，长度也算不准：跟着前一包走
            continue
        if last is not None and at - last > HOLE:
            found.append((heard, at - last))
        heard, last = heard + long, at + long
    return found


def hear_from(path, at, length=None):
    """从第 at 秒起读声音（给了 length 就只读这么多秒）：(写在 -i 前面的参数, 接在滤镜最前面的一截)，出来第 0 秒就是 at。
    新版 ffmpeg（9.0.2 量过）跳过去以后，解出来的第一包声音是丢掉的（AAC 最多二十几毫秒），起点正好落在那一包里，读到的就从后面开始。
    所以早跳 1 秒再按样本截准；不到 1.2 秒的从头读，不写 -ss（连 -ss 0 都会丢）。多出来的 0.2 秒是给带 B 帧的 flv 留的：跳到离开头太近的地方，ffmpeg 会错跳到一两秒以后。
    1 秒在什么采样率下都是整数个样本，截出来和直接跳落在同一个样本上。"""
    at = max(0.0, round(at, 6))
    if loose(path):   # 这一类照旧直接跳：不丢第一包；从头读的话，ffmpeg 会把第一声当成第 0 秒
        seek, skip = ['-ss', f'{at:.6f}'], 0.0
    else:
        seek, skip = (['-ss', f'{at - 1:.6f}'], 1.0) if at > 1.2 else ([], at)
    until = '' if length is None else f':end={skip + length:.6f}'
    return seek, f'atrim=start={skip:.6f}{until},asetpts=PTS-round({skip:.6f}*SR)'


def read(path, duration, *, ff='ffmpeg', center=False, timeout=25, offset=0.0):
    """Decode bounded chunks, never load a whole film. Avoid L/R phase cancellation."""
    if not math.isfinite(duration) or not 0 < duration <= 14400 or not 0 <= offset < 86400:
        raise ValueError('录音太长或时长不明')
    until = time.monotonic() + timeout
    levels = array('f')
    channels = 1 if center else 2
    for begin in range(0, math.ceil(duration), 300):
        remaining = until - time.monotonic()
        if remaining <= 0:
            raise TimeoutError()
        length = min(300, duration - begin)
        seek, cut = hear_from(path, offset + begin)
        cmd = [
            ff,
            '-v',
            'error',
            '-nostdin',
            '-threads',
            '1',
            '-protocol_whitelist',
            'file',
            '-format_whitelist',
            'wav,mp3,flac,aac,ogg,mov,matroska,avi,mpegts,mpeg,flv,aiff,asf,webm',
            '-dts_delta_threshold',
            '1000000',
            *seek,
            '-i',
            str(path),
            '-map',
            '0:a:0',
            '-vn',
            '-sn',
            '-dn',
            '-t',
            f'{length:.6f}',
            '-af',
            cut + ',' + ('pan=mono|c0=FC,' if center else '') + 'highpass=f=70,aresample=8000:async=1:first_pts=0',
            '-ac',
            str(channels),
            '-ar',
            '8000',
            '-f',
            's16le' if sys.byteorder == 'little' else 's16be',
            '-',
        ]
        p = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            timeout=remaining,
            creationflags=NOWIN,
        )
        if p.returncode or not p.stdout:
            raise ValueError('没有读到本地音轨')
        chunk = energies(p.stdout, channels)
        if len(chunk) < int(length * HZ) - 2 and begin + length < duration:
            raise ValueError('音轨与转写时长不符')
        levels.extend(chunk)
    return levels


def valley(levels, lo, hi, target, *, radius=0.14):
    """Closest quiet interior, or the original point with a warning. No speech inference."""
    left = max(2, math.ceil(max(lo, target - radius) * HZ))
    right = min(len(levels) - 3, math.floor(min(hi, target + radius) * HZ))
    if left > right:
        return target, None
    around = sorted(levels[max(0, left - 80) : right + 81])
    ceiling = min(-35.0, max(-59.0, around[int(0.90 * len(around))] - 17.0))
    best = None
    for i in range(left, right + 1):
        peak = max(levels[i - 2 : i + 2])
        if peak <= ceiling:
            # Once quiet enough, prefer a natural pause length over deeper silence.
            score = abs(i / HZ - target) + 0.002 * max(0, peak - ceiling + 6)
            if best is None or score < best[0]:
                best = score, i / HZ, round(float(peak), 1)
    return (best[1], best[2]) if best else (target, None)


def refine(levels, rows, segs, start, end, manual, duration):
    """Only take silence from a real inter-word gap, with each side owning its half on short gaps."""
    data = []
    from .sheet import speech_bounds

    start, end = speech_bounds(rows, start, end)
    risk, changed, checked = [], 0, 0
    last = min(len(levels) / HZ, duration) if duration else len(levels) / HZ
    for n, (a, b, inn, out) in enumerate(segs):
        points = [inn, out]
        for side, i in enumerate((a, b)):
            target = points[side]
            if i in manual or target <= 0 or target >= last:
                continue
            if not side:
                lo = end[i - 1] + 0.01 if i else 0.0
                hi = start[i]
                if n and segs[n - 1][1] + 1 == i:
                    lo = max(lo, (inn + segs[n - 1][3]) / 2, data[-1][3])
            else:
                lo = end[i]
                hi = start[i + 1] - 0.01 if i + 1 < len(rows) else last
                if n + 1 < len(segs) and segs[n + 1][0] == i + 1:
                    hi = min(hi, (out + segs[n + 1][2]) / 2)
            checked += 1
            if lo <= hi:
                points[side] = min(hi, max(lo, target))
            pos, db = valley(levels, lo, hi, points[side])
            # A move cannot take back time already kept in an adjacent piece.
            if not side and n and pos < data[-1][3]:
                db = None
            if side and n + 1 < len(segs) and pos > segs[n + 1][2]:
                db = None
            if db is None:
                risk.append(f'第{n+1}段{"尾" if side else "头"} {target:.3f}秒')
            else:
                points[side] = pos
                changed += int(abs(target - pos) >= 0.001)
        data.append((a, b, *points))
    note = f'波形核过 {checked} 个自动刀口，{changed} 处移到词间低谷。'
    if risk:
        note += f'有 {len(risk)} 处没找到可靠静音，请对照波形核对' + '、'.join(risk[:6]) + '。'
    if any(x[3] > y[2] + 0.001 for x, y in zip(data, data[1:])):
        note += '原表有交叠，需核对相邻两段是否会重复出声。'
    return data, note + '\n'


def describe(path, start, end, center=False):
    """Inspect the two small neighborhoods only. Suggest padding, never cut into a line."""
    if not 0 <= start < end <= 86400:
        raise ValueError('起止秒数不对。')
    if center:
        probe = subprocess.run(
            [
                'ffprobe',
                '-v',
                'error',
                '-protocol_whitelist',
                'file',
                '-select_streams',
                'a:0',
                '-show_entries',
                'stream=channel_layout',
                '-of',
                'default=nw=1:nk=1',
                str(path),
            ],
            capture_output=True,
            timeout=10,
            creationflags=NOWIN,
        )
        layout = probe.stdout.decode('ascii', 'replace').strip()
        if layout not in {
            '3.0',
            '3.1',
            '4.0',
            '5.0',
            '5.0(side)',
            '5.1',
            '5.1(side)',
            '6.1',
            '7.1',
            '7.1(wide)',
            '7.1(wide-side)',
        }:
            raise ValueError('第一条音轨没有可确认的中置声道。去掉 --center 看混合声。')
    out = ['第一条音轨，' + ('中置' if center else '双声道混合能量') + '，每 5 毫秒量一次。']
    for side, point in enumerate((start, end)):
        offset = max(0.0, point - 0.75)
        levels = read(path, point + 0.75 - offset, center=center, timeout=10, offset=offset)
        target = point - offset
        if target > len(levels) / HZ + 0.01:
            raise ValueError('这处超过了第一条音轨的末尾。')
        lo, hi = (target, target + 0.15) if side else (target - 0.15, target)
        position, db = valley(levels, lo, hi, target, radius=0.15)
        idx = round(target * HZ)
        peak = max(levels[max(0, idx - 2) : idx + 2], default=None)
        name = '切出' if side else '切入'
        level = f'，附近最高 {peak:.1f} dBFS' if peak is not None else ''
        if db is None:
            hint = '向外 0.15 秒内没找到可靠的低谷，请查相邻词、呼吸和现场声。'
        else:
            hint = f'低谷候选 {offset+position:.3f} 秒，20 毫秒内最高 {db:.1f} dBFS。'
        out.append(f'{name} {point:.3f} 秒{level}。{hint}')
    out.append('低谷不能证明一句话说完了。请对词和前后句，再做短淡化。')
    return '\n'.join(out)


def batch(source, path, stop):
    """Measure only requested boundaries. A time limit never implies a good cut."""
    import json
    if path.stat().st_size > 256000:
        raise ValueError('请将切口分批检查。')
    request = json.loads(path.read_text('utf-8-sig'))
    rows = request.get('points') if isinstance(request, dict) else None
    if not isinstance(rows, list) or not 1 <= len(rows) <= 1500:
        raise ValueError('每批核对 1 至 1500 个切口。')
    duration = float(request['duration'])
    if not 0 < duration <= 86400:
        raise ValueError('请核对录音时长。')
    entries = []
    for i, row in enumerate(rows):
        lo, hi, target = map(float, row)
        if not 0 <= lo <= target <= hi <= duration or hi - lo > 2:
            raise ValueError('每处用最早、最晚、目标三个秒数，范围不超过两秒。')
        entries.append((lo, hi, target, i))
    limits = []
    for a, b, t, i in sorted(entries):
        if limits and a < limits[-1][1] + 8 and b - limits[-1][0] < 110:
            limits[-1][1] = max(limits[-1][1], min(duration, b + .55))
            limits[-1][2].append((a, b, t, i))
        else:
            limits.append([max(0, a - .55), min(duration, b + .55), [(a, b, t, i)]])
    until = time.monotonic() + 30
    out = [[t, None] for _, _, t, _ in entries]
    for start, end, points in limits:
        if stop() or time.monotonic() >= until:
            break
        try:
            levels = read(source, end - start, center=request.get('center') is True,
                          offset=start, timeout=max(.1, until - time.monotonic()))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
        for lo, hi, target, i in points:
            if hi - lo < 1 / HZ:
                # A locked boundary still has a measurable level. Quantize the observation only.
                sample = round((target - start) * HZ)
                if 2 <= sample <= len(levels) - 2:
                    peak = max(levels[sample - 2:sample + 2])
                    if peak <= -45:
                        out[i] = [target, round(peak, 1)]
                continue
            t, db = valley(levels, lo - start, hi - start, target - start, radius=.40)
            if db is not None and lo - 1e-6 <= start + t <= hi + 1e-6:
                out[i] = [max(lo, min(hi, round(t + start, 6))), db]
    return json.dumps(out, separators=(',', ':'))
