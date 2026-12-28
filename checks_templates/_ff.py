"""检查脚本共用的小工具（加固版）。和检查放在同一个文件夹里，核心会把整个文件夹一起复制出去，脚本旁边的这个文件 import 得到。

约定：检查跑不起来（找不到 ffmpeg、超时、结果量不出来）就 sys.exit(一句话)，不写 result.json，软件会说「这条检查自己坏了，不是你的问题」；
成员交的东西有问题（空文件、没写完、损坏、没有画面轨）要写进 problems，软件会把它打回给成员。
"""
import json
import math
import os
import re
import subprocess
import sys

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)   # 子进程不许自己开窗口
MISSING = '这台电脑缺查视频用的组件，这条检查跑不了；用不上可以在交付检查里把它关掉。'
BAD_FILE = ('Invalid data found', 'moov atom not found', 'could not find codec parameters', 'Error opening input', 'End of file',
            'Header missing', 'Invalid argument', 'Packet corrupt')   # ffmpeg 说「这个文件读不了」的几种说法


def start():
    """(核心给的输入, 结果文件夹)。输入文件可能带 BOM。"""
    with open(os.environ['CHECK_INPUT'], encoding='utf-8-sig') as f:
        return json.load(f), os.environ['CHECK_OUTPUT']


def tool(argv, timeout=600):
    """不弹窗地跑 ffmpeg 或 ffprobe。找不到程序、超时都算检查自己坏了。"""
    try:
        return subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, creationflags=HIDE, timeout=timeout)
    except FileNotFoundError:
        sys.exit(MISSING)
    except subprocess.TimeoutExpired:
        sys.exit(f'量一个文件用了 {timeout} 秒还没量完，这条检查停掉了。')


def words(raw):
    return raw.decode('utf-8', 'replace')


def unreadable(said):
    """ffmpeg 的话是不是在说这个文件本身读不了（没写完、损坏、不是媒体文件）。"""
    return any(mark in said for mark in BAD_FILE)


def bad_file(path):
    """文件本身的问题：不见了、空的。没有问题返回 None。检查拿到的是绝对路径。"""
    name = os.path.basename(path)
    try:
        size = os.path.getsize(path)
    except OSError:
        return f'{name} 打不开或已经不在了'
    return f'{name} 是空文件（0 字节），里面什么都没有' if size == 0 else None


def duration(path):
    """媒体的总长（秒）。读不出来返回 None。"""
    done = tool(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', path], 120)
    try:
        value = float(words(done.stdout).strip())
        return value if not done.returncode and math.isfinite(value) and value > 0 else None
    except ValueError:
        return None


def _number(text):
    """「25/1」「2.000000」这种写法的正数；N/A、0、读不出来都是 None。"""
    try:
        top, _, bottom = str(text).partition('/')
        value = float(top) / float(bottom or 1)
    except (ValueError, ZeroDivisionError):
        return None
    return value if 0 < value < float('inf') else None


def _time(text):
    """「3.000000」「-0.080000」这种时间点：0、正数、负数（容器整体起点在 0 之前）都算；N/A、无穷、读不出来都是 None。
    只有时长和帧率要正数（见 _number）。"""
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def video_stream(path):
    """真正的画面流：跳过封面图（attached_pic），全是封面时用第一条。返回 dict：
    index 流在文件里的编号（读不出来是 None），pick 给 ffprobe -select_streams 用，map 给 ffmpeg -map 用（取帧、截图都绑这同一条），
    start 这条流在 ffmpeg 时间轴上从第几秒开始，total 它自己的时长（不含开头空出来的那段），fps 帧率，frames 帧数。
    没写时长时按包算（最后一个包结束减第一个包开始），再不行按帧数除以帧率；不用整个文件的时长（音轨可能比画面长，片尾会被当成静止）。"""
    # 封面标记是 ffprobe 单独的一段（stream_disposition），写在 stream= 里拿不到
    entries = 'stream=index,codec_type,duration,nb_frames,avg_frame_rate,r_frame_rate,start_time:stream_disposition=attached_pic:format=start_time'
    done = tool(['ffprobe', '-v', 'error', '-select_streams', 'v', '-show_entries', entries, '-of', 'json', path], 120)
    try:
        said = json.loads(words(done.stdout) or '{}') if not done.returncode else {}
        streams = [s for s in said.get('streams') or [] if isinstance(s, dict)]
        file_start = _time((said.get('format') or {}).get('start_time'))
    except (ValueError, AttributeError, TypeError):
        streams, file_start = [], None
    real = [s for s in streams if not (isinstance(s.get('disposition'), dict) and s['disposition'].get('attached_pic'))]
    stream = (real or streams or [{}])[0]
    index = stream.get('index') if type(stream.get('index')) is int else None
    pick = 'v:0' if index is None else str(index)
    fps = _number(stream.get('avg_frame_rate')) or _number(stream.get('r_frame_rate'))
    total, frames = _number(stream.get('duration')), _number(stream.get('nb_frames'))
    first = _time(stream.get('start_time'))
    if total is None or frames is None:
        span, count, first_packet = packets(path, pick)
        total, frames = total or span, frames or count
        first = first if first is not None else first_packet
    total = total or (fps and frames and _number(f'{frames}/{fps}'))
    start = max(0.0, first - file_start) if first is not None and file_start is not None else 0.0
    return dict(index=index, pick=pick, map=f'0:{pick}', start=start, total=total, fps=fps, frames=int(frames) if frames else None)


def video_info(path):
    """(画面流的时长秒数, 帧率)，读不出来的那一项是 None。见 video_stream。"""
    info = video_stream(path)
    return info['total'], info['fps']


def packets(path, pick='v:0'):
    """(这条流的包从第一个开始到最后一个结束一共几秒, 包的个数, 第一个包开始的时间)，读不出来的是 None。时间 0 也算数。"""
    done = tool(['ffprobe', '-v', 'error', '-select_streams', pick, '-show_entries', 'packet=pts_time,dts_time,duration_time', '-of', 'csv=p=0', path], 300)
    starts, ends = [], []
    for line in words(done.stdout).splitlines() if not done.returncode else []:
        parts = (line.split(',') + ['', '', ''])[:3]
        at = _time(parts[0]) if _time(parts[0]) is not None else _time(parts[1])
        if at is None:
            continue
        starts.append(at)
        ends.append(at + (_number(parts[2]) or 0.0))
    if not starts:
        return None, None, None
    return _number(max(ends) - min(starts)), len(starts), min(starts)


def packets_end(path):
    """画面流从第一个包开始到最后一个包结束的秒数。读不出来返回 None。"""
    return packets(path)[0]


def has_stream(path, kind):
    """文件里有没有这种流（video 或 audio）：有、没有，读不了就是 None。"""
    done = tool(['ffprobe', '-v', 'error', '-select_streams', kind[0], '-show_entries', 'stream=codec_type', '-of', 'csv=p=0', path], 120)
    said = words(done.stderr)
    if done.returncode and unreadable(said):
        return None
    return kind in words(done.stdout).split()


def loudness(path, peak=False):
    """(综合响度 LUFS 或 None, ffmpeg 的话, 退出码)。peak=True 时顺带量真峰，用 true_peak(ffmpeg 的话) 取。"""
    done = tool(['ffmpeg', '-hide_banner', '-nostats', '-i', path, '-vn', '-af', 'ebur128=peak=true' if peak else 'ebur128', '-f', 'null', '-'])
    said = words(done.stderr)
    summary = said.rpartition('Summary:')[2] if 'Summary:' in said else ''
    found = re.findall(r'I:\s+(-?\d+(?:\.\d+)?) LUFS', summary)
    return (float(found[-1]) if found else None), said, done.returncode


def sound_state(level, said, code):
    if 'does not contain any stream' in said or 'matches no streams' in said:
        return 'silent'
    if code or level is None or 'Summary:' not in said:
        return 'unchecked'
    return 'silent' if level <= SILENT_LUFS else 'heard'


def true_peak(said):
    """ebur128=peak=true 的总结里的真峰（dBFS）；没有或是 -inf 时 None。"""
    tail = said[said.rfind('Summary:'):] if 'Summary:' in said else ''
    found = re.search(r'Peak:\s+(-?\d+(?:\.\d+)?|-inf)\s+dBFS', tail)
    return float(found.group(1)) if found and found.group(1) != '-inf' else None


def band_levels(path, below=None):
    """(样本峰值 dBFS, RMS dBFS, ffmpeg 的话, 退出码)，整段第一条音轨的总体数字；below=150 时只量 150 Hz 以下（两级低通）。
    量不出的那一项是 None，完全静音是 -inf。"""
    chain = (f'lowpass=f={below},lowpass=f={below},' if below else '') + 'astats=measure_perchannel=none'
    done = tool(['ffmpeg', '-hide_banner', '-nostats', '-i', path, '-vn', '-map', '0:a:0', '-af', chain, '-f', 'null', '-'])
    said = words(done.stderr)
    tail = said[said.rfind('Overall'):] if 'Overall' in said else ''

    def grab(label):
        found = re.search(rf'{label} dB:\s*(-?[\d.]+|-inf)', tail)
        return None if not found else float('-inf') if found.group(1) == '-inf' else float(found.group(1))
    return grab('Peak level'), grab('RMS level'), said, done.returncode


DRAFT_MARKS = ('draft_content.json', 'draft_info.json', 'draft_meta_info.json')


AUDIO_ONLY = ('.wav', '.mp3', '.m4a', '.aac', '.flac', '.aif', '.aiff')


def in_draft(path, work):
    """文件是不是剪映草稿里保留的素材：在草稿文件夹的子文件夹里（往上到项目文件夹为止的某一层有剪映的草稿文件），
    或者就在草稿文件夹里但是纯声音文件。草稿里保留的原始录音、干声是素材，不是交付的成品，不按成片的标准量；
    和草稿放在同一个文件夹里的成片（mp4、mov）照样是成品。"""
    here, top = os.path.dirname(os.path.abspath(path)), os.path.normcase(os.path.abspath(work))
    first = True
    while True:
        if any(os.path.isfile(os.path.join(here, n)) for n in DRAFT_MARKS):
            return not first or path.lower().endswith(AUDIO_ONLY)
        first = False
        up = os.path.dirname(here)
        if os.path.normcase(here) == top or up == here:
            return False
        here = up


def pieces(given):
    """交来的文件里要查的：剪映草稿里保留的素材不算（见 in_draft）。"""
    return [p for p in given['files'] if not in_draft(p, given['work'])]


def skip(out, what='成片', kept='素材'):
    """交来的都是剪映草稿里的素材（这件活只做了草稿）时：这条检查记成「已跳过」，用户在检查页和干活经过里读到为什么没查。不再往下查。"""
    final, temp = os.path.join(out, 'result.json'), os.path.join(out, 'result.json.part')
    with open(temp, 'w', encoding='utf-8') as f:
        json.dump(dict(passed=True, counts=dict(checked=0, failed=0, unchecked=0), skipped=f'这次没有交新的{what}，剪映草稿里的{kept}不算，所以没查'), f, ensure_ascii=False)
    os.replace(temp, final)
    sys.exit(0)


def load_cascade(cv2, xml):
    """载 OpenCV 的级联模型文件，载不进来回 None。软件装在带中文的目录里、或用户名带中文（临时文件夹也在中文路径下）时，
    OpenCV 按路径打不开模型文件，所以先按字节读出来从内存里载，老版本不认内存再按路径载。"""
    try:
        with open(xml, 'rb') as f:
            store = cv2.FileStorage(f.read().decode('utf-8'), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
        model = cv2.CascadeClassifier()
        if model.read(store.getFirstTopLevelNode()) and not model.empty():
            return model
    except (cv2.error, AttributeError, OSError, UnicodeDecodeError, SystemError):   # 坏模型文件抛的是 SystemError
        pass
    try:
        model = cv2.CascadeClassifier(xml)
    except (cv2.error, SystemError):
        return None
    return None if model.empty() else model


def faces(path):
    """一张图里正脸的位置 [(左, 上, 宽, 高)]，都是占整张图宽高的比例；图读不出来是 None。
    用 OpenCV 自带的正脸模型，侧脸、背影、很小的脸认不出来。没装 OpenCV 时这条检查量不了（sys.exit）。"""
    try:
        import cv2
    except ImportError:
        sys.exit('这台电脑缺认人脸用的组件，这条检查跑不了；用不上可以在交付检查里把它关掉。')
    try:
        import numpy
        image = cv2.imdecode(numpy.fromfile(path, dtype=numpy.uint8), cv2.IMREAD_GRAYSCALE)   # cv2.imread 在 Windows 上读不了带中文的路径
    except OSError:
        return None
    if image is None:
        return None
    try:
        xml = os.path.join(cv2.data.haarcascades, 'haarcascade_frontalface_default.xml')
    except AttributeError:   # 有的 OpenCV 不带模型文件
        xml = ''
    model = load_cascade(cv2, xml) if xml else None
    if model is None:
        sys.exit('认人脸用的模型文件载不进来，这条检查跑不了；用不上可以在交付检查里把它关掉。')
    height, width = image.shape[:2]
    return [(x / width, y / height, w / width, h / height) for (x, y, w, h) in model.detectMultiScale(image, scaleFactor=1.1, minNeighbors=5, minSize=(24, 24))]


SILENT_LUFS = -69.5   # ebur128 给整段没声音的 -70.0


class Readings:
    """checked 是实际量过的处数，failed 是其中发现的问题，unchecked 单独记。"""

    def __init__(self):
        self.checked = self.unchecked = 0
        self.reasons = []
        self.failed = None

    def attempt(self, reason, measure, *args, **kwargs):
        """单处没能运行检查时，保留其他处已经拿到的结果。"""
        try:
            return measure(*args, **kwargs)
        except (OSError, SystemExit, subprocess.SubprocessError, ValueError):
            self.miss(reason)
            return None

    def miss(self, reason, n=1):
        self.unchecked += n
        if reason not in self.reasons:
            self.reasons.append(reason)

    def result(self, problems, evidence, limit=None, skip=''):
        counts = dict(checked=self.checked, failed=len(problems) if self.failed is None else self.failed, unchecked=self.unchecked)
        why = skip
        if self.unchecked:
            why = f'有 {self.unchecked} 处没查成。' + '；'.join(self.reasons[:3])
        elif not self.checked and not why and not problems:
            why = '没有可检查的内容，这次没查。'
        result = dict(passed=not problems, counts=counts, problems=problems[:limit], evidence=evidence[:limit])
        if why:
            if problems:
                result['evidence'] = [dict(label='没查成的', text=why)] + result['evidence'][:limit - 1 if limit else None]
            else:
                # 检查协议用 passed 与 skipped 一起表示跳过，不触发返工。
                result['skipped'] = why
        return result


def finish_silent(out, problems, evidence, silent, readings=None):
    """量声音的检查收尾：整片没有声音的成片（做成无声的，比如白模预演小片）不算没过，也不量；交来的都是这样就记成已跳过、说清为什么。"""
    if silent and not problems and not evidence and not (readings and readings.unchecked):
        final, temp = os.path.join(out, 'result.json'), os.path.join(out, 'result.json.part')
        with open(temp, 'w', encoding='utf-8') as f:
            json.dump(dict(passed=True, counts=dict(checked=0, failed=0, unchecked=0), skipped=f'{"、".join(silent)} 整片没有声音（做成无声的），不量声音'), f, ensure_ascii=False)
        os.replace(temp, final)
        return
    finish(out, problems, evidence + [dict(label=f'{name} 的声音', value='整片没有声音，做成无声的，不量') for name in silent], readings)


def finish(out, problems, evidence, readings=None):
    """先写临时文件再换名，软件不会读到半截。"""
    final, temp = os.path.join(out, 'result.json'), os.path.join(out, 'result.json.part')
    with open(temp, 'w', encoding='utf-8') as f:
        result = readings.result(problems, evidence) if readings else dict(passed=not problems, problems=problems, evidence=evidence)
        json.dump(result, f, ensure_ascii=False)
    os.replace(temp, final)
