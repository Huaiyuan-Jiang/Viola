"""用 ffmpeg 按时间点或帧号取视频帧做封面底图（只解一帧原始像素，不用视频编码器）。"""
import json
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
        '-show_entries', 'stream=width,height,r_frame_rate,avg_frame_rate,nb_frames,start_time,duration:format=duration',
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
    return {
        'width': int(v['width']),
        'height': int(v['height']),
        'fps': fps,
        'duration': dur,
        'frames': nb,
    }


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
    """从视频按帧号或秒数取出一帧，返回 (RGBA 图, 说明文字)。"""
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
                'ffmpeg', '-v', 'error', '-nostdin', '-i', str(path),
                '-map', '0:v:0', '-an', '-sn',
                '-vf', f"select='eq(n\\,{frame_idx})',format=rgb24",
                '-fps_mode', 'passthrough', '-frames:v', '1',
                '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-',
            ]
        else:
            t0 = _first_time(path)
            lo = t0 + (frame_idx - 0.5) / float(fps)
            hi = t0 + (frame_idx + 0.5) / float(fps)
            seek = max(0.0, float(frame_idx / fps) - 3.0)
            cmd = [
                'ffmpeg', '-v', 'error', '-nostdin', '-ss', f'{seek:.6f}', '-copyts', '-i', str(path),
                '-map', '0:v:0', '-an', '-sn',
                '-vf', f"select='between(t\\,{lo:.6f}\\,{hi:.6f})',format=rgb24",
                '-fps_mode', 'passthrough', '-frames:v', '1',
                '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-',
            ]
        done = call(cmd)
        if done.returncode or len(done.stdout) != expected:
            hint = f'，总计约 {total} 帧' if total else ''
            detail = tail(done.stderr) if done.returncode else '这一帧位置没有解出画面'
            raise Bad(f'按帧号取第 {frame_idx} 帧失败（{detail}{hint}）。')
        img = Image.frombytes('RGB', (w, h), done.stdout).convert('RGBA')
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
        'ffmpeg', '-v', 'error', '-nostdin', '-ss', f'{t_clamped:.4f}', '-i', str(path),
        '-map', '0:v:0', '-an', '-sn', '-frames:v', '1',
        '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-',
    ]
    done = call(cmd)
    if done.returncode or len(done.stdout) != expected:
        raise Bad(f'在 {at_sec:.2f} 秒取帧失败：{tail(done.stderr)}')
    img = Image.frombytes('RGB', (w, h), done.stdout).convert('RGBA')
    return img, f'取视频 {at_sec:.2f} 秒画面（{w}×{h}）'
