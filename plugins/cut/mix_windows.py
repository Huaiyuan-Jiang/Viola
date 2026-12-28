"""cut mix 出片前的分段检查。一次只混十秒双声道，不解画面，不写项目。"""
import math
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import ops
from .main import hear_from

try:
    import numpy as np
except ImportError:
    np = None

RATE = 48000
STEP = 10
LIMIT = 1200


def _run(cmd, until, data=None):
    left = until - time.monotonic()
    if left <= 0:
        raise ops.Bad('分段检查超时')
    try:
        done = subprocess.run(cmd, input=data, capture_output=True, timeout=left,
                              creationflags=ops.HIDE, stdin=subprocess.DEVNULL if data is None else None)
    except subprocess.TimeoutExpired:
        raise ops.Bad('分段检查超时') from None
    except OSError:
        raise ops.Bad('无法启动音频工具，请检查 ffmpeg 和 ffprobe') from None
    if done.returncode:
        # 日志里可能有本机绝对路径。只返回识别出的原因。
        err = done.stderr.lower()
        if b'invalid data' in err:
            raise ops.Bad('音频容器损坏或格式无法识别')
        if b'matches no streams' in err:
            raise ops.Bad('素材没有音轨')
        raise ops.Bad('音轨解码或测量失败，请检查编码和文件完整性')
    return done.stdout, done.stderr.decode('utf-8', 'replace')


def _source(work, media, until):
    rel, path = ops.media_path(work, media)
    if ops.project_entry(work, rel) != path or not ops.live.plain_file(path):
        raise ops.Bad('请使用项目里的普通素材')
    raw, _ = _run(['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'stream=channels',
                   '-of', 'csv=p=0', str(path)], until)
    if not raw.strip():
        raise ops.Bad('素材没有音轨')
    return path, raw.strip().split(b',')[0] == b'1'


def _decode(source, clip, local, count, until):
    path, mono = source
    speed = float(clip.get('speed', 1))
    if not .01 <= speed <= 100 or clip.get('reverse'):
        raise ops.Bad('无法按当前方向或速度预听')
    start = float(clip.get('in', 0)) + local * speed
    seek, cut = hear_from(path, start)
    chain = [cut, 'aresample=48000:async=1:first_pts=0']
    if mono:
        chain.append('pan=stereo|c0=c0|c1=c0')
    chain.extend(['aformat=sample_fmts=fltp:channel_layouts=stereo', f'atrim=end_sample={round(count * speed)}'])
    if speed != 1:
        while speed < .5:
            chain.append('atempo=0.5')
            speed *= 2
        chain.append(f'atempo={speed:.9f}')
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-vn', '-dts_delta_threshold', '1000000', *seek, '-i', str(path),
           '-map', '0:a:0', '-af', ','.join(chain), '-t', f'{count/RATE:.9f}', '-f', 'f32le', '-']
    raw, _ = _run(cmd, until)
    sound = np.frombuffer(raw, dtype='<f4').reshape(-1, 2)[:count]
    if len(sound) < count or not np.isfinite(sound).all():
        raise ops.Bad(f'需要 {count/RATE:.3f} 秒，只解出 {len(sound)/RATE:.3f} 秒有效音频或采样异常')
    return sound


def _gain(c, local, count):
    """复用时间线的曲线，和导出器一样每 64 个采样取一次音量。"""
    keys = (c.get('keys') or {}).get('volume')
    volume = float(c.get('volume', 1))
    fi, fo = c.get('fade_in', 0), c.get('fade_out', 0)
    if not keys and not fi and not fo:
        return volume

    def at(t):
        v = ops.interp(keys, t, 'volume') if keys else volume
        v *= ops.ramp(t, fi, c.get('fade_in_from', 0), c.get('fade_in_curve', 'linear'), c.get('fade_in_part', 0))
        return v * ops.ramp_out(c['duration'] - t, fo, c.get('fade_out_to', 0),
                                c.get('fade_out_curve', 'linear'), c.get('fade_out_part', 1))

    gains = [at(local + (i + 32) / RATE) for i in range(0, count, 64)]
    return np.repeat(np.asarray(gains, dtype=np.float32), 64)[:count, None]


def _silent_samples(sound):
    # 两路混音都已在内存里。FFmpeg 8 的静音日志没有实例名，无法区分调音前后。
    # 沿用 -60 dB、连续 50 毫秒的门限，左右声道都低于门限才算静音。
    quiet = np.all(np.abs(sound) < .001, axis=1)
    edges = np.flatnonzero(np.diff(quiet, prepend=False, append=False))
    lengths = edges[1::2] - edges[::2]
    return lengths[lengths >= RATE // 20].sum()


def _readings(pair, until):
    # 前后两份按时间相接送入，同一个进程里分开量，不把两份的门限混用。
    count = pair.shape[1]
    graph = f'[0:a]asegment=samples={count}[a0][a1]'
    for i in range(2):
        graph += f';[a{i}]asetpts=N/SR/TB,ebur128@w{i}=peak=sample:framelog=verbose'
    _, log = _run(['ffmpeg', '-hide_banner', '-nostats', '-nostdin', '-f', 'f32le', '-ar', str(RATE),
                   '-ac', '2', '-i', '-', '-filter_complex', graph, '-f', 'null', '-'], until, pair.tobytes())
    values, cells = [], []
    for i in range(2):
        block = re.search(rf'\[ebur128@w{i} [^\n]*Summary:([^\[]+)', log)
        loud = block and re.search(r'\bI:\s*(-?[\d.]+) LUFS', block[1])
        peak = block and re.search(r'Peak:\s*(-?[\d.]+|-inf) dBFS', block[1])
        if not loud or not peak:
            raise ops.Bad('缺响度或峰值读数')
        silence = _silent_samples(pair[i])
        value = float(loud[1])
        values.append(value)
        shown = f'{value:.1f}' if value > -70 and count >= RATE * .4 else '未核（低于门限或不足 0.4 秒）'
        cells.append(f'{shown} / {peak[1]} / {silence * 100 / count:.1f}%')
    diff = round(values[1] - values[0], 1)
    change = '未核' if min(values) <= -70 or count < RATE * .4 else f'{diff:+.1f} dB' + ('，超过 1 dB' if abs(diff) > 1 else '')
    return ' | '.join([*cells, change])


def timeline_levels(work, doc):
    """返回可直接加到 cmd_mix 回话的各行。任一片段缺失时不把残缺的混音当完整读数。"""
    if np is None or not all(shutil.which(tool) for tool in ('ffmpeg', 'ffprobe')):
        return ['分段响度未核。请检查 numpy、ffmpeg 和 ffprobe 是否装好。']
    tracks = doc.get('tracks', [])
    clips = [c for t in tracks for c in t.get('clips', []) if ops.audible(doc, t, c)]
    end = max((c['start'] + c['duration'] for t in tracks for c in t.get('clips', []) if not c.get('hidden')), default=0)
    if not clips or not math.isfinite(end) or end <= 0:
        return ['分段响度未核。请检查时间线长度和有声轨的静音设置。']
    lines = ['出片前每 10 秒估算平均响度 LUFS / 采样峰值 dBFS / 静音占比（低于 -60 dBFS 至少 50 毫秒）。',
             '秒数 | 有声片段原音量 | 当前音量含关键帧和淡入淡出（未做导出归一化） | 响度变化']
    sources = {}
    until = time.monotonic() + 75
    for start in range(0, math.ceil(min(end, LIMIT)), STEP):
        stop = min(start + STEP, end)
        if time.monotonic() >= until:
            lines.append(f'{start} 到 {end:g} 秒未核，超时。请分集检查。')
            break
        label = f'{start} 到 {stop:g} | '
        pair = np.zeros((2, round((stop - start) * RATE), 2), dtype='<f4')
        errors = []
        for c in clips:
            a, b = max(c['start'], start), min(c['start'] + c['duration'], stop)
            if b <= a:
                continue
            left, right = round((a - start) * RATE), round((b - start) * RATE)
            media = c.get('media')
            try:
                if media not in sources:
                    sources[media] = _source(Path(work).resolve(), media, until)
                sound = _decode(sources[media], c, a - c['start'], right - left, until)
                pair[0, left:right] += sound
                pair[1, left:right] += sound * _gain(c, a - c['start'], right - left)
            except (ops.Bad, OSError, ValueError, TypeError, IndexError) as e:
                why = str(e) if isinstance(e, ops.Bad) else '请检查素材、速度和关键帧'
                errors.append(f'{c.get("id", "片段")}（{media}）{why}')
        if errors:
            lines.append(label + '未核。' + '。'.join(errors))
            continue
        try:
            lines.append(label + _readings(pair, until))
        except ops.Bad as e:
            lines.append(label + f'未核。{e}。')
    if end > LIMIT and time.monotonic() < until:
        lines.append(f'{LIMIT} 到 {end:g} 秒未核，超出 20 分钟。请分集检查。')
    return lines
