"""量一段素材的长短和画面大小、核秒数、把数写给命令行。"""
import json
import math
import re
import subprocess

from .work import Bad

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def probe(path):
    """{width, height, fps, duration}（手机竖拍带旋转的，宽高按看到的样子对调）；没有 ffprobe 或读不出回 None（和 cut 一样从 PATH 找 ffprobe）。"""
    try:
        done = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                               'stream=width,height,avg_frame_rate:stream_tags=rotate:stream_side_data=rotation:format=duration',
                               '-of', 'json', str(path)], capture_output=True, timeout=20, creationflags=HIDE, stdin=subprocess.DEVNULL)
        data = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')
        s = (data.get('streams') or [{}])[0]
        fps = None
        if re.fullmatch(r'\d+/\d+', str(s.get('avg_frame_rate') or '')):
            a, b = map(int, s['avg_frame_rate'].split('/'))
            fps = round(a / b, 3) if a and b else None
        w, h = int(s.get('width') or 0), int(s.get('height') or 0)
        turn = [(s.get('tags') or {}).get('rotate')] + [x.get('rotation') for x in s.get('side_data_list') or [] if isinstance(x, dict)]
        if any(t not in (None, '') and abs(int(float(t))) % 180 == 90 for t in turn):
            w, h = h, w
        return dict(width=w, height=h, fps=fps, duration=float((data.get('format') or {}).get('duration') or 0) or None)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return None


def seconds(raw, what):
    try:
        v = float(str(raw).rstrip('s秒'))
    except ValueError:
        raise Bad(f'{what} 写秒数，比如 {what} 6。你写的是 {raw!r}。') from None
    if not math.isfinite(v) or v < 0:
        raise Bad(f'{what} 写一个不小于 0 的秒数。你写的是 {raw!r}。')
    return round(v, 6)


def num(v):
    return f'{round(float(v), 6):.6f}'.rstrip('0').rstrip('.')
