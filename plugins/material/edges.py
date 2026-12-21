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
            'wav,mp3,flac,aac,ogg,mov,matroska,avi,mpegts,aiff,asf,webm',
            *(['-ss', f'{offset+begin:.6f}'] if offset + begin else []),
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
            ('pan=mono|c0=FC,' if center else '') + 'highpass=f=70,aresample=8000:async=1:first_pts=0',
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
        note += f'有 {len(risk)} 处没找到可靠静音，请复听' + '、'.join(risk[:6]) + '。'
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
