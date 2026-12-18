"""Prepare a small, ordered visual evidence packet without crediting unopened images."""
from pathlib import Path
import tempfile
import time

from . import main, media, video

USAGE = '核对人物和动作时用 look focus 视频 --at 秒 [--box x,y,w,h]，取原格和局部相邻三格。'


def extract(src, info, t, box, folder):
    if not info.get('video') or not info.get('duration') or not 0 <= t < info['duration']:
        raise ValueError('未核。时间须在有效视频范围内。')
    times, base = video.frame_times_near(str(src), info, t)
    i = media.frame_index_at(times, t)
    if not 0 < i < len(times)-1 or times[i-1] < 0:
        raise ValueError('未核。目标帧前后不全，请在片内另选一格。')
    selected = times[i-1:i+2]
    original, fact = video.grab(str(src), info, times, t, str(folder), 'original', 640, base=base, fmt='jpg')
    page, facts, _, _ = video.contact_sheet(str(src), info, [(v, str(j+1)) for j, v in enumerate(selected)],
                                           str(folder), 'local', 1, 480, 640, 'jpg', 1, box=box, max_height=1100)
    actual = [f['actual_time'] for f in facts]
    if len(set(actual)) != 3 or fact['actual_time'] != actual[1] or any(abs(x-y) > .002 for x, y in zip(selected, actual)):
        raise ValueError('未核。没有取得连续三格，请改选片内时刻。')
    return [(original, [actual[1]]), (page, actual)]


def prepare(args, ctx):
    p = main.Parser(prog='look focus', add_help=False)
    p.add_argument('src')
    p.add_argument('--at', required=True)
    p.add_argument('--box')
    a = p.parse_args(args)
    root = Path(ctx['work']).resolve()
    src = main.source_of(root, a.src)
    token = media.DEADLINE.set(time.monotonic() + main.foreground(ctx))
    try:
        st = src.stat()
        info = media.probe(str(src))
        t = media.parse_time(a.at, info['duration'])
        box = video.parse_box(a.box, info) if a.box else None
        scratch = main.own_folder(root, ctx['scratch'])
        scratch.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix='witness-', dir=scratch))
        pictures = extract(src, info, t, box, folder)
        samples = [dict(path=Path(p).relative_to(root).as_posix(), frames=ts, sha=main.digest(p)) for p, ts in pictures]
        now = src.stat()
        if (st.st_ino, st.st_size, st.st_mtime_ns) != (now.st_ino, now.st_size, now.st_mtime_ns):
            raise ValueError('未核。取图时片源有变化，请重新取图。')
        if callable(ctx.get('emit')):
            ctx['emit']('evidence', command='witness', film=src.relative_to(root).as_posix(),
                        stamp=[st.st_size, st.st_mtime_ns], duration=info['duration'], box=box,
                        video_track=True, audio_track=bool(info.get('audio')), samples=samples)
        return ('人物与动作未核。原格和局部前中后三格已备好。' +
                '\n'.join(f"{s['path']}，第 " + '、'.join(map(str, s['frames'])) + ' 秒。' for s in samples)), 0
    finally:
        media.DEADLINE.reset(token)
