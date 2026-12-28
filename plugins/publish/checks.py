"""publish 的本机检查：发之前先在本机把能查的都查完。只读文件，不联网。"""
import json
import re
import shutil
import struct
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

BJ = timezone(timedelta(hours=8))   # 平台按北京时间算定时
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
VIDEO_TYPES = {'.mp4', '.mov', '.mkv', '.webm', '.m4v', '.avi', '.flv', '.ts'}
IMAGE_TYPES = {'.png', '.jpg', '.jpeg'}


class Bad(Exception):
    """要原样说给成员听的话。"""


class Wait(Bad):
    """停下来等用户点头（退出码 EXIT_WAIT）。"""


def now():
    return datetime.now(BJ)


def probe(path):
    """用 ffprobe 量一个视频，回 dict(seconds, width, height, size)。量不出就说原因。"""
    exe = shutil.which('ffprobe')
    if not exe:
        raise Bad('这台电脑上找不到 ffprobe，量不了成片的时长和尺寸。请用户装好 ffmpeg 并放进 PATH，再重发。')
    try:
        done = subprocess.run([exe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height:format=duration',
                               '-of', 'json', str(path)], capture_output=True, timeout=60, creationflags=HIDE)
        info = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')
        stream = info['streams'][0]
        return dict(seconds=float(info['format']['duration']), width=int(stream['width']), height=int(stream['height']), size=Path(path).stat().st_size)
    except (OSError, ValueError, KeyError, IndexError, subprocess.TimeoutExpired):
        raise Bad(f'{Path(path).name} 打不开，或里面没有视频画面，不能当成片发。')


def image_size(path):
    """只认 PNG 和 JPEG，宽或高不是正数的（畸形图）也当读不出。"""
    got = _image_size(path)
    return got if got and got[0] > 0 and got[1] > 0 else None


def _image_size(path):
    """只认 PNG 和 JPEG，从文件头读宽高，不依赖别的库。读不出回 None。"""
    try:
        head = Path(path).read_bytes()[:400000]
    except OSError:
        return None
    if head[:8] == b'\x89PNG\r\n\x1a\n' and len(head) >= 24:
        return struct.unpack('>II', head[16:24])
    if head[:2] == b'\xff\xd8':
        i = 2
        while i + 9 < len(head):
            if head[i] != 0xFF:
                i += 1
                continue
            marker = head[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            size = struct.unpack('>H', head[i + 2:i + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                h, w = struct.unpack('>HH', head[i + 5:i + 9])
                return w, h
            i += 2 + size
    return None


def ratio_ok(w, h, want_w, want_h, tol=0.02):
    if not w or not h:
        return False
    return abs(w / h - want_w / want_h) <= tol * want_w / want_h


def parse_when(text):
    """'' 当北京时间；格式不对回 None。"""
    try:
        return datetime.strptime(text.strip(), '%Y-%m-%d %H:%M').replace(tzinfo=BJ)
    except (ValueError, AttributeError):
        return None


def check_schedule(text, limits, at=None):
    """回问题列表。没写时间就是立即发，不查。"""
    if not text:
        return []
    when = parse_when(text)
    if when is None:
        return [f'定时的时间「{text}」写法不对，要写成 2030-01-01 20:00（北京时间，到分钟）。']
    at = at or now()
    lo, hi = at + timedelta(minutes=limits['schedule_min_minutes']), at + timedelta(days=limits['schedule_max_days'])
    if when < lo:
        return [f'定时的时间 {text} 太近：平台要求至少比现在晚 {limits["schedule_min_minutes"] // 60} 小时（现在是 {at:%Y-%m-%d %H:%M}，最早 {lo:%Y-%m-%d %H:%M}）。'
                '要更早就改成立即发，或者改个晚一点的时间。']
    if when > hi:
        return [f'定时的时间 {text} 太远：平台最多能定到 {limits["schedule_max_days"]} 天以内（最晚 {hi:%Y-%m-%d %H:%M}）。']
    return []


def check_video(path, limits):
    """回 (facts, 问题, 提示)。"""
    path = Path(path)
    if path.suffix.lower() not in VIDEO_TYPES:
        return {}, [f'{path.name} 不像视频文件（扩展名要是 {"、".join(sorted(VIDEO_TYPES))} 之一）。'], []
    facts = probe(path)
    errors, notes = [], []
    if facts['seconds'] < limits['video_min_seconds']:
        errors.append(f'成片只有 {facts["seconds"]:.1f} 秒，平台不收短于 {limits["video_min_seconds"]} 秒的。')
    if facts['seconds'] > limits['video_max_minutes'] * 60:
        errors.append(f'成片有 {facts["seconds"] / 60:.1f} 分钟，超过平台这条路的上限 {limits["video_max_minutes"]} 分钟。')
    if facts['size'] > limits['video_max_gb'] * 2 ** 30:
        errors.append(f'成片有 {facts["size"] / 2 ** 30:.1f} GB，超过上限 {limits["video_max_gb"]} GB。')
    w, h = facts['width'], facts['height']
    if not (ratio_ok(w, h, 16, 9) or ratio_ok(w, h, 9, 16)):
        notes.append(f'画面是 {w}x{h}，不是 16:9 也不是 9:16，平台可能留黑边或裁切。')
    if min(w, h) < 720:
        notes.append(f'画面只有 {w}x{h}，短边不到 720，清晰度会被平台压得更低。')
    return facts, errors, notes


def check_cover(path, kind, limits):
    """kind 是 横 或 竖。回 (宽高或 None, 问题)。"""
    path = Path(path)
    if path.suffix.lower() not in IMAGE_TYPES:
        return None, [f'{kind}封面 {path.name} 要是 png 或 jpg。']
    size = image_size(path)
    if not size:
        return None, [f'{kind}封面 {path.name} 读不出宽高，文件可能坏了。']
    w, h = size
    want = (4, 3) if kind == '横' else (3, 4)
    errors = []
    if not ratio_ok(w, h, *want):
        errors.append(f'{kind}封面是 {w}x{h}，比例要 {want[0]}:{want[1]}。用 cover make --sizes {"1440x1080" if kind == "横" else "1080x1440"} 出一张。')
    if min(w, h) < limits['cover_min_side']:
        errors.append(f'{kind}封面是 {w}x{h}，短边不到 {limits["cover_min_side"]}，太小。')
    return size, errors


def check_text(title, desc, topics, limits):
    errors = []
    if not title.strip():
        errors.append('标题是空的。')
    if re.search(r'[\x00-\x1f\x7f]', title):
        errors.append('标题里不能有换行、制表符这类控制字符：输入框里放不进去，页面读回来和发布单对不上，传完视频才会停下。写成一行。')
    if len(title) > limits['title_max']:
        errors.append(f'标题 {len(title)} 个字，平台最多 {limits["title_max"]} 个字。现在的标题：{title}')
    if len(desc) > limits['desc_max']:
        errors.append(f'简介 {len(desc)} 个字，超过上限 {limits["desc_max"]}。')
    for t in topics:
        if not t or '#' in t or ' ' in t or len(t) > limits['topic_max']:
            errors.append(f'话题「{t}」不合适：不能为空、不带 # 和空格、不超过 {limits["topic_max"]} 个字（# 号程序会自己加）。')
    if len(set(topics)) != len(topics):
        errors.append('话题里有重复的。')
    if len(topics) > limits.get('topics_max', 10 ** 6):
        errors.append(f'话题 {len(topics)} 个，平台最多 {limits["topics_max"]} 个。')
    if len(topics) < limits.get('topics_min', 0):
        errors.append(f'话题至少要 {limits["topics_min"]} 个，平台不让没有标签的稿件发出去（--topics 写一个，比如 --topics 知识）。')
    return errors
