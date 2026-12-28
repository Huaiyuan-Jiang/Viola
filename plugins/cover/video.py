"""用 ffmpeg 按时间点或帧号取视频帧做封面底图（只解一帧原始像素，不用视频编码器）。"""
import json
import re
from fractions import Fraction
from pathlib import Path

from .common import Bad, call, tail
from .render import need_pil

try:
    from PIL import Image
except ImportError:
    Image = None


def _rate(v):
    if isinstance(v, Fraction):
        return v
    if isinstance(v, str) and '/' in v:
        a, b = v.split('/', 1)
        return Fraction(int(a), int(b)) if int(b) else Fraction(0)
    x = float(v)
    return Fraction(x).limit_denominator(1001) if x > 0 else Fraction(0)


def probe_video(path):
    """用 ffprobe 读取视频宽高、帧率、总帧数和时长。"""
    done = call([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'stream=width,height,r_frame_rate,avg_frame_rate,nb_frames,start_time,duration:stream_tags=rotate:stream_side_data=rotation:format=duration,start_time',
        '-of', 'json', str(path),
    ], timeout=30)
    if done.returncode:
        raise Bad(f'ffprobe 读不出「{Path(path).name}」：{tail(done.stderr)}')
    try:
        info = json.loads(done.stdout.decode('utf-8', 'replace'))
    except ValueError:
        info = {}
    streams = info.get('streams') or []
    if not streams or not streams[0].get('width'):
        raise Bad(f'「{Path(path).name}」里没有可读的视频画面流。')
    v = streams[0]
    fps = _rate(v.get('r_frame_rate') or '0/1') or _rate(v.get('avg_frame_rate') or '0/1')
    dur = float(v.get('duration') or (info.get('format') or {}).get('duration') or 0)
    nb = int(v['nb_frames']) if str(v.get('nb_frames') or '').isdigit() else (round(dur * float(fps)) if fps and dur else 0)
    # ffmpeg 在输出 rawvideo 前按显示矩阵转正。两个取帧入口都按转正后的行宽读。
    rotation = next((s['rotation'] for s in v.get('side_data_list', []) if 'rotation' in s),
                    (v.get('tags') or {}).get('rotate', 0))
    w, h = int(v['width']), int(v['height'])
    if abs(float(rotation or 0)) % 180 == 90:
        w, h = h, w
    return {
        'width': w,
        'height': h,
        'fps': fps,
        'origin': float((info.get('format') or {}).get('start_time') or 0),
        'start': float(v.get('start_time') or 0),
        'duration': dur,
        'frames': nb,
    }


def timed_frame(path, at_sec, frame_idx):
    """查码时从同一帧读取画面和显示时间，不能从帧号推算变帧率视频的时间。画面停住的片子一帧能放好几秒，它从第几秒开始放，记在图的 info['since'] 里。"""
    need_pil()
    info = probe_video(path)
    fps = float(info['fps'] or 25)
    origin = info['origin']
    w, h = info['width'], info['height']
    backs = [None]   # 从目标往前几秒开始解，None 是从头
    if frame_idx is not None:
        if frame_idx < 0:
            raise Bad('帧号不能是负数。')
        select = f'eq(n\\,{frame_idx})'
        note = f'取视频第 {frame_idx} 帧'
    else:
        end = info['duration'] + info['start'] - origin
        if info['duration'] and at_sec > end + 0.05:
            raise Bad(f'--at {at_sec:.2f} 秒超出了视频时长。')
        t = min(at_sec, max(0, end - 1 / fps)) if info['duration'] else at_sec
        # 从前面的关键帧开始，保留停住的最后一帧。将目标时刻移到零，
        # 向上取整使之后才出现的画面最早落在第 1 格，不能抢占第 0 格。
        backs = [*(x for x in (3, 12, 60) if x < t), None][:3]
        select = None
        note = f'取视频 {at_sec:.2f} 秒'
    pick = (f"select='{select}'" if select else
            f"showinfo=checksum=0,settb=AVTB,setpts=PTS-({round((origin + t + 0.0005) * 1e6)}),fps={fps:.9f}:start_time=0:round=up:eof_action=pass")
    for back in backs:
        done = call(['ffmpeg', '-hide_banner', '-nostdin', '-copyts', *([] if back is None else ['-noaccurate_seek', '-ss', f'{t - back:.6f}']),
                     '-i', str(path), '-map', '0:v:0', '-an', '-sn',
                     '-vf', f"{pick},showinfo=checksum=0,format=rgb24",
                     '-fps_mode', 'passthrough', '-frames:v', '1', '-f', 'rawvideo', '-'])
        base = re.search(rb'config in time_base:\s*(\d+)/(\d+)', done.stderr)
        pts = re.search(rb'\bn:\s*0\s+pts:\s*(-?\d+)', done.stderr)
        # 头一个 showinfo 看到的是原片自己的每一帧：[(从第几秒开始放, 是不是完整帧)]
        tag = re.search(rb'Parsed_showinfo_\d+ ', done.stderr)
        own = [(int(hit[1]) * int(base[1]) / int(base[2]) - origin, b'iskey:1' in line) for line in (done.stderr.splitlines() if tag and base and int(base[2]) and select is None else ())
               if tag[0] in line and (hit := re.search(rb'\bn:\s*\d+\s+pts:\s*(-?\d+)', line))]
        # ts、mpg 跳过去落在两个完整帧中间，到后面那个完整帧才有画面。没见着不晚于这一刻的完整帧，就从更早的地方再解
        if pts and (not own or any(whole and x <= t + 0.0005 for x, whole in own)):
            break
    if done.returncode or len(done.stdout) != w * h * 3 or not pts or not base or not int(base[2]):
        raise Bad(f'{note}失败，无法核对这一帧的打码时间。')
    second = t if frame_idx is None else int(pts[1]) * int(base[1]) / int(base[2]) - origin
    picture = Image.frombytes('RGB', (w, h), done.stdout).convert('RGBA')
    # 不晚于这一刻的最后一帧，就是取出来的这一帧。一张都没有的（ts 从半截录起，开头解不出），取出来的是往后第一张
    picture.info['since'] = max((x for x, _ in own if x <= second + 0.0005), default=min((x for x, _ in own), default=second))
    return picture, f'{note}（{w}×{h}）', second, fps


def _second(raw, less=0.0):
    """取到的那一帧自己是第几秒，从 showinfo 的回话里读（less 是要减去的起点）；读不出回 None。"""
    base = re.search(rb'config in time_base:\s*(\d+)/(\d+)', raw or b'')
    pts = re.search(rb'\bn:\s*0\s+pts:\s*(-?\d+)', raw or b'')
    return int(pts[1]) * int(base[1]) / int(base[2]) - less if base and pts and int(base[2]) else None


def _wrong(raw):
    """取帧时要 ffmpeg 念出这一帧的时间，它的话就多了：报错的时候只留报错那几行。"""
    lines = [re.sub(rb'\[(error|fatal)\] ', b'', x) for x in (raw or b'').splitlines() if b'[error]' in x or b'[fatal]' in x]
    return tail(b'\n'.join(lines))


def _first_time(path):
    done = call([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0',
        '-read_intervals', '%+#1', '-show_entries', 'frame=best_effort_timestamp_time,pts_time',
        '-of', 'json', str(path),
    ], timeout=30)
    try:
        frames = json.loads(done.stdout.decode('utf-8', 'replace')).get('frames') or []
        f = frames[0]
        raw = f.get('pts_time')
        if raw in (None, 'N/A'):
            raw = f.get('best_effort_timestamp_time')
        return float(raw)
    except (ValueError, IndexError, TypeError, AttributeError):
        return 0.0


def extract_frame(path, at_sec=None, frame_idx=None):
    """从视频按帧号或秒数取出一帧，返回 (RGBA 图, 说明文字)。图的 info 里 second 是这一帧自己的时间（从文件开头数），读不出是 None。"""
    need_pil()
    info = probe_video(path)
    w, h, fps, total, dur = info['width'], info['height'], info['fps'], info['frames'], info['duration']
    expected = w * h * 3

    if frame_idx is not None:
        if frame_idx < 0:
            raise Bad(f'帧号不能是负数，你写的是 {frame_idx}。')
        if total > 0 and frame_idx >= total:
            raise Bad(f'第 {frame_idx} 帧超出了视频总帧数（这段视频共 {total} 帧，从 0 数到 {total - 1}）。')
        if not fps:
            raise Bad('读不出这段视频的帧率，没法按帧号取帧，请改用 --at 秒数。')
        if float(frame_idx / fps) <= 3.0:
            # 离片头在 3 秒内，直接从头数帧号，连可变帧率也完全精确
            cmd = [
                'ffmpeg', '-v', 'level+info', '-nostats', '-nostdin', '-dts_delta_threshold', '1000000', '-i', str(path),
                '-map', '0:v:0', '-an', '-sn',
                '-vf', f"select='eq(n\\,{frame_idx})',showinfo=checksum=0,format=rgb24",
                '-fps_mode', 'passthrough', '-frames:v', '1',
                '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-',
            ]
        else:
            t0 = _first_time(path)
            lo = t0 + (frame_idx - 0.5) / float(fps)
            hi = t0 + (frame_idx + 0.5) / float(fps)
            seek = max(0.0, float(frame_idx / fps) - 3.0)
            cmd = [
                'ffmpeg', '-v', 'level+info', '-nostats', '-nostdin', '-ss', f'{seek:.6f}', '-copyts', '-i', str(path),
                '-map', '0:v:0', '-an', '-sn',
                '-vf', f"select='between(t\\,{lo:.6f}\\,{hi:.6f})',showinfo=checksum=0,format=rgb24",
                '-fps_mode', 'passthrough', '-frames:v', '1',
                '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-',
            ]
        done = call(cmd)
        if done.returncode or len(done.stdout) != expected:
            hint = f'，总计约 {total} 帧' if total else ''
            detail = _wrong(done.stderr) if done.returncode else '这一帧位置没有解出画面'
            raise Bad(f'按帧号取第 {frame_idx} 帧失败（{detail}{hint}）。')
        img = Image.frombytes('RGB', (w, h), done.stdout).convert('RGBA')
        img.info['second'] = _second(done.stderr, info['origin'] if '-copyts' in cmd else 0.0)   # 没写 -copyts 的，ffmpeg 自己从文件开头数
        return img, f'取视频第 {frame_idx} 帧（{w}×{h}）'

    # 按时间点（秒）映射到最近帧号，再用同一条按帧号取帧的路径保证不漂移
    if at_sec is None:
        raise Bad('输入是视频，请加上 --at 秒数（如 --at 12.5）或 --frame 帧号（如 --frame 300）。')
    if dur > 0 and at_sec > dur + 0.05:
        raise Bad(f'--at {at_sec:.2f} 秒超出了视频时长（这段视频只有 {dur:.2f} 秒）。')
    t_clamped = min(at_sec, max(0.0, dur - 0.001)) if dur > 0 else at_sec
    if fps:
        target_frame = max(0, int(round(t_clamped * float(fps))))
        if total > 0:
            target_frame = min(target_frame, total - 1)
        img, _ = extract_frame(path, frame_idx=target_frame)
        return img, f'取视频 {at_sec:.2f} 秒（第 {target_frame} 帧，{w}×{h}）'

    cmd = [
        'ffmpeg', '-v', 'level+info', '-nostats', '-nostdin', '-dts_delta_threshold', '1000000', '-ss', f'{t_clamped:.4f}', '-i', str(path),
        '-map', '0:v:0', '-an', '-sn', '-frames:v', '1', '-vf', 'showinfo=checksum=0',
        '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-',
    ]
    done = call(cmd)
    if done.returncode or len(done.stdout) != expected:
        raise Bad(f'在 {at_sec:.2f} 秒取帧失败：{_wrong(done.stderr)}')
    img = Image.frombytes('RGB', (w, h), done.stdout).convert('RGBA')
    img.info['second'] = _second(done.stderr, -t_clamped)
    return img, f'取视频 {at_sec:.2f} 秒画面（{w}×{h}）'
