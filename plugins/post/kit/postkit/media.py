"""ffmpeg 和 ffprobe：找程序、不弹窗口地跑、读原片的事实、找这台电脑能用的显卡编码器。只用标准库。"""
import json
import os
import shutil
import subprocess
import threading
import time
from fractions import Fraction

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)   # Windows 上子进程不许自己开窗口
# 先试显卡编码器，都不行才用 CPU。每一项：名字、参数。质量按「中间版本、看不出损失」定，母版另说。
ENCODERS = [
    ('h264_nvenc', ['-preset', 'p5', '-tune', 'hq', '-rc', 'vbr', '-cq', '17', '-b:v', '0']),
    ('h264_qsv', ['-preset', 'slow', '-global_quality', '18']),
    ('h264_amf', ['-quality', 'quality', '-rc', 'cqp', '-qp_i', '18', '-qp_p', '18', '-qp_b', '18']),
    ('h264_videotoolbox', ['-q:v', '65']),
    ('libx264', ['-preset', 'medium', '-crf', '17']),
]
MATRIX = {'bt709': 'bt709', 'smpte170m': 'bt601', 'bt470bg': 'bt601', 'fcc': 'fcc', 'smpte240m': 'smpte240m',
          'bt2020nc': 'bt2020', 'bt2020c': 'bt2020'}
_found = {}


class PostError(Exception):
    """给干活的 AI 看的错：原因和下一步都在字里。"""


def tool(name):
    path = os.environ.get('POSTKIT_' + name.upper()) or shutil.which(name)
    if not path:
        raise PostError(f'找不到 {name}。这套工具靠 ffmpeg 读写视频：装好 ffmpeg 并放进 PATH，或者用环境变量 POSTKIT_{name.upper()} 指到它。')
    return path


def run(args, data=None, timeout=600):
    """跑一次 ffmpeg/ffprobe（args[0] 写 'ffmpeg' 或 'ffprobe'），返回 (退出码, 标准输出字节, 错误文字)。"""
    try:
        done = subprocess.run([tool(args[0]), *map(str, args[1:])], input=data, capture_output=True, timeout=timeout,
                              stdin=None if data is not None else subprocess.DEVNULL, creationflags=HIDE)
    except subprocess.TimeoutExpired:
        raise PostError(f'{args[0]} 跑了 {timeout} 秒还没完，停掉了。把这一段切短再做。')
    return done.returncode, done.stdout, done.stderr.decode('utf-8', 'replace')


def start(args, stdin=False, stdout=False):
    """起一个一边读一边写的 ffmpeg（逐帧送进去或拿出来），不弹窗口。"""
    return subprocess.Popen([tool(args[0]), *map(str, args[1:])], stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                            stdout=subprocess.PIPE if stdout else subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=HIDE)


class Watch:
    """一个边读边写的 ffmpeg：错误输出在旁边一直收着（不收的话管道满了 ffmpeg 会卡住）；
    卡在读或写上超过 limit 秒没动静就结束它（stalled 记下来）。只算真的在等 ffmpeg 的时间，你的代码算得慢不算。"""

    def __init__(self, proc, limit=600):
        self.proc, self.limit, self.stalled = proc, limit, False
        self._err, self._since, self._stop = bytearray(), None, threading.Event()
        self._reader = threading.Thread(target=self._drain, daemon=True)
        self._reader.start()
        threading.Thread(target=self._guard, daemon=True).start()

    def _drain(self):
        for chunk in iter(lambda: self.proc.stderr.read(4096), b''):
            self._err += chunk
            del self._err[:-20000]

    def _guard(self):
        while not self._stop.wait(1):
            since = self._since
            if self.proc.poll() is not None:
                return
            if since is not None and time.monotonic() - since > self.limit:
                self.stalled = True
                self.proc.kill()
                return

    def waiting(self):
        self._since = time.monotonic()

    def alive(self):
        self._since = None

    def done(self):
        """停下看守，返回收到的错误输出。"""
        self._stop.set()
        self._reader.join(10)
        return self._err.decode('utf-8', 'replace')


def fraction(text):
    try:
        f = Fraction(str(text))
        return f if f > 0 else None
    except (ValueError, ZeroDivisionError):
        return None


def rotation(v):
    """画面带的旋转（手机竖拍常把像素横着存、再记一个转 90 度）：0、90、180、270。ffmpeg 解码时默认照它转好。"""
    for item in v.get('side_data_list') or []:
        if isinstance(item, dict) and 'rotation' in item:
            try:
                return round(float(item['rotation'])) % 360
            except (TypeError, ValueError):
                return 0
    try:
        return round(float((v.get('tags') or {}).get('rotate', 0))) % 360
    except (TypeError, ValueError):
        return 0


def probe(path):
    """原片的事实：尺寸（按转好以后的方向，和播放器、ffmpeg 解码出来的一样）、帧率、像素格式、颜色矩阵和范围、时长、有没有声音、几条音轨。"""
    code, out, err = run(['ffprobe', '-v', 'error', '-of', 'json', '-show_format', '-show_streams', path], timeout=120)
    if code:
        raise PostError(f'读不了 {path}：{err.strip()[:200]}。确认文件写完了、没坏。')
    info = json.loads(out or b'{}')
    streams = info.get('streams', [])
    v = next((s for s in streams if s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')), None)
    if not v:
        raise PostError(f'{path} 里没有画面。')
    sounds = [s for s in streams if s.get('codec_type') == 'audio']
    a = sounds[0] if sounds else None
    turn = rotation(v)
    w, h = (int(v['height']), int(v['width'])) if turn % 180 == 90 else (int(v['width']), int(v['height']))
    fps = fraction(v.get('r_frame_rate')) or fraction(v.get('avg_frame_rate'))
    pix = v.get('pix_fmt') or 'yuv420p'
    full = v.get('color_range') == 'pc' or pix.startswith('yuvj')
    return dict(width=w, height=h, rotation=turn, audio_streams=len(sounds), fps=f'{fps.numerator}/{fps.denominator}' if fps else None,
                pix_fmt=pix, matrix=MATRIX.get(v.get('color_space'), 'bt601'), range='full' if full else 'limited',
                tags={k: v[k] for k in ('color_space', 'color_primaries', 'color_transfer', 'color_range') if v.get(k) and v[k] != 'unknown'},
                duration=float(info.get('format', {}).get('duration') or v.get('duration') or 0),
                start=float(info.get('format', {}).get('start_time') or 0),
                video_start=float(v.get('start_time') or info.get('format', {}).get('start_time') or 0),   # 画面自己的起点（可能比容器晚）
                audio=dict(rate=int(a.get('sample_rate') or 48000), channels=int(a.get('channels') or 2)) if a else None)


def frame_times(path, lo, hi):
    """lo 到 hi 秒附近每一帧的显示时间（排好序，按原片自己的时间）。只读包头，不解码。"""
    code, out, err = run(['ffprobe', '-v', 'error', '-of', 'json', '-select_streams', 'v:0', '-show_entries', 'packet=pts_time,dts_time',
                          '-read_intervals', f'{max(lo, 0):.3f}%{hi:.3f}', path], timeout=120)
    if code:
        raise PostError(f'读不了 {path} 的帧时间：{err.strip()[:200]}')
    times = set()
    for p in json.loads(out or b'{}').get('packets', []):
        t = p.get('pts_time') or p.get('dts_time')
        if t not in (None, 'N/A'):
            times.add(round(float(t), 6))
    return sorted(times)


def encoder(width=256, height=256, hardware_only=False):
    """这台电脑能用的 H.264 编码器：(名字, 参数)。环境变量 POSTKIT_ENCODER 可以指定一个。先试显卡的，都不行才用 CPU（hardware_only 时不试 CPU）。
    按这件活真实的尺寸试编一小段：显卡编码器常有最大尺寸，用小图试过了、真编大图时才失败，就换不了下一个。一个试的时候卡住超时，接着试下一个。"""
    key = (width, height, hardware_only)
    if key in _found:
        return _found[key]
    wanted, slow = os.environ.get('POSTKIT_ENCODER'), []
    for name, args in ENCODERS:
        if (wanted and name != wanted) or (hardware_only and name == 'libx264'):
            continue
        try:
            # 只编 1 帧（-frames:v 1，按真实尺寸）：和导出器 shell/cut/export.cjs 试编码一样。原来编 0.2 秒（5 帧），
            # 机器忙或有程序把它当重活挂起时，60 秒等不到就报编码不成；1 帧的试编码会直接放行
            code, _, _ = run(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', f'color=c=black:s={width}x{height}:r=25',
                              '-frames:v', '1', '-pix_fmt', 'yuv420p', '-c:v', name, *args, '-f', 'null', '-'], timeout=60)
        except PostError:   # 60 秒没试完：多半是电脑忙、别的出片在排队，不是没有这个编码器
            slow.append(name)
            continue
        if code == 0:
            _found[key] = (name, args)
            return _found[key]
    if slow:   # 机器忙时会把慢当成没有，还说显卡和 CPU 都试过了
        raise PostError(f'试编码时 {"、".join(slow)} 在 60 秒里没编完，多半是这台电脑正忙、或者别的出片在排队，不是没有编码器。'
                        '等别的重活做完再运行一次。')
    raise PostError(f'这台电脑上没有能编 {width}x{height} 的 H.264 编码器（' + ('显卡的都试过了' if hardware_only else '显卡的和 CPU 的都试过了') + '）。'
                    + (f'指定的 {wanted} 用不了。' if wanted else ''))


def color_args(tags):
    """照原片写回色彩标签，播放器才按同一套颜色放。"""
    names = dict(color_space='-colorspace', color_primaries='-color_primaries', color_transfer='-color_trc', color_range='-color_range')
    return [x for k, flag in names.items() if k in tags for x in (flag, tags[k])]
