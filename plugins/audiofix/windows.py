"""每段单独算 EBU 积分响度。一次解码，不把前一段的能量带进下一段。"""
import math
import re

from . import ff

STEP = 10


def _silence_by_window(log, seconds):
    # 在分段前只检测一次。FFmpeg 8 不打印实例名，不能按地址或日志顺序猜窗口。
    totals = [0.0] * math.ceil(seconds / STEP)

    def add(start, end):
        start, end = max(0, start), min(seconds, end)
        if end <= start:
            return
        for i in range(math.floor(start / STEP), math.ceil(end / STEP)):
            totals[i] += min(end, (i + 1) * STEP) - max(start, i * STEP)

    start = None
    for line in log.splitlines():
        event = re.match(r'\[silencedetect(?:@whole)? @ [^\]]+\]\s+silence_(start|end):\s*([-+\d.eE]+)', line)
        if event:
            if event[1] == 'start':
                start = float(event[2])
            elif start is not None:
                add(start, float(event[2]))
                start = None
    if start is not None:
        add(start, seconds)
    return totals


def scan(path, seconds, timeout):
    count = max(1, math.ceil(min(seconds, ff.LOOK_SECONDS) / STEP))
    # 重置时间戳，视频容器的音轨不一定从 0 秒开始。
    graph = f'[0:a:0]atrim=end={ff.LOOK_SECONDS},asetpts=N/SR/TB,silencedetect@whole=n=-60dB:d=0.05'
    if count > 1:
        graph += ',asegment=timestamps=' + '|'.join(str(i * STEP) for i in range(1, count))
    graph += ''.join(f'[a{i}]' for i in range(count))
    for i in range(count):
        graph += f';[a{i}]asetpts=N/SR/TB,ebur128@w{i}=peak=sample:framelog=verbose'
    cmd = [ff.find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-nostats', '-xerror', '-vn',
           '-dts_delta_threshold', '1000000', '-i', str(path), '-filter_complex_threads', '1', '-filter_complex', graph, '-f', 'null', '-']
    done = ff.call(cmd, timeout)
    log = done.stderr.decode('utf-8', 'replace')
    if done.returncode:
        error = next((s for s in log.splitlines() if re.search('invalid|error|failed|no such filter', s, re.I)), ff.tail(log))
        raise ff.Bad(f'解码或分段测量失败（{error[:200]}）。请检查音轨和 ffmpeg。')
    silent = _silence_by_window(log, min(seconds, ff.LOOK_SECONDS))
    rows = {}
    for i, block in re.findall(r'\[ebur128@w(\d+) [^\n]*Summary:([^\[]+)', log):
        value = re.search(r'\bI:\s*(-?[\d.]+) LUFS', block)
        peak = re.search(r'Peak:\s*(-?[\d.]+|-inf) dBFS', block)
        if value and peak:
            i = int(i)
            duration = min(STEP, seconds - i * STEP)
            if duration > 0 and i < len(silent):
                rows[i] = (duration, float(value[1]), float(peak[1]), min(100, 100 * silent[i] / duration))
    return rows


def show(row):
    if not row:
        return '未核（缺音频或读数）'
    duration, value, peak, silent = row
    loud = f'{value:.1f}' if value > -70 and duration >= .4 else '未核（不足 0.4 秒或低于门限）'
    return f'{loud} / {peak:.1f} / {silent:.1f}%'


def table(current, seconds, before=None, original_seconds=0):
    extent = max(seconds, original_seconds)
    labels = '处理前 | 处理后 | 响度变化' if before is not None else '当前'
    lines = [f'每 10 秒的平均响度 LUFS / 采样峰值 dBFS / 静音占比。秒数 | {labels}']
    for i in range(math.ceil(min(extent, ff.LOOK_SECONDS) / STEP)):
        start = i * STEP
        row = current.get(i)
        label = f'{start} 到 {min(start + STEP, extent):.3f}'.rstrip('0').rstrip('.')
        if before is None:
            lines.append(f'{label} | {show(row)}')
            continue
        old = before.get(i)
        change = '未核（缺同长的有效响度）'
        if row and old and abs(row[0] - old[0]) <= .001 and min(row[0], old[0]) >= .4 and min(row[1], old[1]) > -70:
            diff = round(row[1] - old[1], 1)
            change = f'{diff:+.1f} dB' + ('，超过 1 dB' if abs(diff) > 1 else '')
        lines.append(f'{label} | {show(old)} | {show(row)} | {change}')
    if extent > ff.LOOK_SECONDS:
        lines.append(f'{ff.LOOK_SECONDS} 到 {extent:.3f} 秒未核，超出体检范围。')
    return lines
