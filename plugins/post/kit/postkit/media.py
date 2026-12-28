"""ffmpeg 和 ffprobe：找程序、不弹窗口地跑、读原片的事实、找这台电脑能用的显卡编码器。只用标准库。"""
import functools
import json
import os
import re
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
                audio=dict(rate=int(a.get('sample_rate') or 48000), channels=int(a.get('channels') or 2)) if a else None)


def frame_times(path, lo, hi):
    """lo 到 hi 秒附近每一帧的显示时间（排好序，按原片自己的时间）。只读包头，不解码。
    包照解码的先后排，不照显示的先后排：有 B 帧的片子，读到第一个晚过 hi 的包就停，排在它后面、却早就该放的几帧会漏掉（一秒没几帧的、停住很久的录屏）。
    最后读到的包解码时间到了 hi 才算读全，不到就往后多读，再把晚过 hi 的去掉。
    没写解码时间的，读到 17 帧晚过 hi 的也算读全：编码最多让 16 帧插队。照文件里写的片长，已经读过片尾了的，再从头到底读一遍就完：片长有写短了的，不能只信它。
    止点一定写上，读到底的写一个很大的数：空着的话，ffprobe 有的时候随便在哪里就停了，也不报错。每一遍读到的都留着，不让后一遍盖掉前一遍的。"""
    whole, times = False, set()
    for more in (1, 8, 60, 500, 4000):
        code, out, err = run(['ffprobe', '-v', 'error', '-of', 'json', '-select_streams', 'v:0', '-show_entries', 'packet=pts_time,dts_time:format=start_time,duration',
                              '-read_intervals', f'{max(lo, 0):.3f}%' + ('999999' if whole else f'{hi + more:.3f}'), path], timeout=120)
        if code:
            raise PostError(f'读不了 {path} 的帧时间：{err.strip()[:200]}')
        got, done = json.loads(out or b'{}'), []
        for p in got.get('packets', []):
            t, d = p.get('pts_time') or p.get('dts_time'), p.get('dts_time')
            if t not in (None, 'N/A'):
                times.add(round(float(t), 6))
            if d not in (None, 'N/A'):
                done.append(float(d))
        if whole or done and max(done) >= hi or sum(t > hi for t in times) > 16:
            break
        try:
            whole = float(got['format']['start_time']) + float(got['format']['duration']) <= hi + more
        except (KeyError, TypeError, ValueError):   # 没写片长的
            pass
    return sorted(t for t in times if t <= hi + 0.0005)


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


def asked(*args):
    """问 ffmpeg、ffprobe 一句，回它打出来的字；没起来、超过 20 秒没答完，回 None。"""
    try:
        return subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=20, creationflags=HIDE).stdout.decode('utf-8', 'replace')
    except (OSError, subprocess.SubprocessError):
        return None


@functools.lru_cache(maxsize=256)
def opening(path, stamp):
    """ts、mpg 从哪一刻开始，画面、第一条声音各比它晚多少秒：(开始, {'v': 秒, 'a': 秒})。问不出当成都从 0 开始。"""
    try:
        got = json.loads(asked('ffprobe', '-v', 'error', '-show_entries', 'format=start_time:stream=codec_type,start_time', '-of', 'json', path))
        at, late = float(got['format']['start_time']), {}
        for s in got['streams']:
            if s.get('codec_type') in ('video', 'audio') and str(s.get('start_time'))[:1].isdigit():
                late.setdefault(s['codec_type'][0], max(0.0, float(s['start_time']) - at))
        return at, late
    except (ValueError, KeyError, TypeError):
        return 0.0, {}


@functools.lru_cache(maxsize=1024)
def whole_before(path, stamp, at):
    """第 at 秒的画面要从哪个完整帧解起：回那个完整帧在第几秒。先往前看 12 秒，没有就看 24 秒、48 秒；一直到开头都没有，或者没问成，回 0：从头读慢一些，画面不会错。"""
    start, back = opening(path, stamp)[0], 12.0
    while True:
        rows = asked('ffprobe', '-v', 'error', '-select_streams', 'v:0', '-read_intervals', f'{start + max(0.0, at - back):.6f}%{start + at + 1:.6f}',
                     '-show_entries', 'packet=pts_time,flags', '-of', 'csv=p=0', path)
        if rows is None:
            return 0.0
        keys = [float(r.split(',')[0]) - start for r in rows.split() if re.match(r'\d+\.\d+,K', r)]
        keys = [k for k in keys if k <= at + 0.001]
        if keys or at <= back:
            return max(keys, default=0.0)
        back *= 2


def stamp_of(path):
    try:
        s = os.stat(path)
        return s.st_size, s.st_mtime_ns
    except OSError:
        return 0, 0


def is_flv(path):
    try:
        with open(path, 'rb') as f:
            return f.read(3) == b'FLV'
    except OSError:
        return False


def early(path, at):
    """从第 at 秒做起，该跳到第几秒开始读（从文件开头数）：早 1 秒。ts、mpg 要从起点前面那个完整帧再早 1 秒，不然画面到下一个完整帧才有，帧就少了。
    带 B 帧的 flv 离开头 0.2 秒以内不跳，从头读：跳转会错过第一个完整帧。"""
    begin = max(0.0, min(at, whole_before(str(path), stamp_of(path), at) if at > 1 and loose(path) else at) - 1)
    return 0.0 if 0 < begin < 0.2 and is_flv(path) else begin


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


# 编码器自己断了时 ffmpeg 说的话：点名是编码器的那几行。6.1 说 video encoding failed，9 说 Error encoding a frame、[vost…/编码器名] Task finished with error code
_BROKE = re.compile(r'video encoding failed|Error (?:submitting (?:a )?(?:video )?frame to the encoder|encoding a frame)|OpenEncodeSession|EncodePicture', re.I)
# 有这些话的不是编码器的事：硬盘满了、写不进去、滤镜和脚本写错了、原片读不出来。换一种编码也一样
_FULL = re.compile(r'No space left|ENOSPC|Permission denied|Access is denied|Read-only file system', re.I)
_OTHER = re.compile(r'Error (?:writing|muxing|closing file|opening (?:input|output))|filter|before EOF|Error (?:while )?decoding|Invalid NAL|moov atom|not divisible', re.I)


def broke(name, code, err):
    """ffmpeg 没做成，是不是编码器自己断的。被人停掉的（没留一句话就退了）、硬盘满、滤镜写错、原片坏，都不算。"""
    text = err or ''
    if not code or _FULL.search(text):
        return False
    if _BROKE.search(text):
        return True
    if _OTHER.search(text):
        return False
    if re.search(r'\[(?:vost#\S*/)?' + re.escape(name) + r' @ [^\n]*(?:error|fail|invalid)', text, re.I):
        return True
    return ((0xC0000000 <= code < 0xD0000000 and code not in (0xC000013A, 0xC0000142)) or code in (-4, -6, -7, -8, -11)) and not text.strip()   # 驱动把整个程序带崩了：来不及说话


def skipped():
    """这一趟里已经断过的编码器，不再用。"""
    return tuple(x for x in os.environ.get('POSTKIT_SKIP', '').split(',') if x)


def skip(name):
    os.environ['POSTKIT_SKIP'] = ','.join([*skipped(), name])


def encoder(width=256, height=256, hardware_only=False):
    """这台电脑能用的 H.264 编码器：(名字, 参数)。环境变量 POSTKIT_ENCODER 可以指定一个。先试显卡的，都不行才用 CPU（hardware_only 时不试 CPU）。
    按这件活真实的尺寸试编一小段：显卡编码器常有最大尺寸，用小图试过了、真编大图时才失败，就换不了下一个。一个试的时候卡住超时，接着试下一个。"""
    broken = skipped()
    key = (width, height, hardware_only, broken)
    if key in _found:
        return _found[key]
    wanted, slow = os.environ.get('POSTKIT_ENCODER'), []
    for name, args in ENCODERS:
        if name in broken or (wanted and name != wanted) or (hardware_only and name == 'libx264'):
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
