"""媒体程序和时间解析，仅使用标准库。"""
import bisect
import contextvars
import json
import os
import re
import shutil
import subprocess
import time
from fractions import Fraction
DEADLINE = contextvars.ContextVar('look_deadline', default=None)
_TIME = re.compile(r"^(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)$")
_KV = re.compile(r"^lavfi\.([\w.]+)=(.+)$")

def run(cmd, cwd=None, timeout=100, priority='low', binary=False):
    deadline = DEADLINE.get()
    left = min(timeout, deadline-time.monotonic()) if deadline else timeout
    if left <= 0:
        raise TimeUp('本次取证已到总时限，请减少时间点或缩短区间后再取。')
    try:
        done = subprocess.run(cmd, cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL,
                              timeout=left, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except subprocess.TimeoutExpired:
        raise TimeUp('媒体程序超时，已结束本次子进程。请减少时间点或缩短区间；后台任务请用 job 领取失败结果，再分段提交。')
    except OSError:
        raise LookError('媒体程序起不来，请检查 ffmpeg、ffprobe 的路径和执行权限。')
    decode = (lambda b:b) if binary else (lambda b:b.decode('utf-8', errors='replace'))
    return done.returncode, decode(done.stdout), decode(done.stderr)


class LookError(Exception):
    """给 AI 看的错误：原因和下一步都写在 message 里。"""


class TimeUp(LookError):
    """总时限到了或媒体程序超时：取图时已经取到的格子照样交回去。"""


class Broken(LookError):
    """ffprobe 打不开要看的文件，报错认得出是坏了或不完整。why 是说给人听的原因，path 是这个文件。"""
    def __init__(self, why, path):
        super().__init__(why)
        self.why, self.path = why, path


def unreadable(err):
    """认得出的损坏报错换成一句人话；认不出的（例如别的程序占着文件）交回 None，照带 ffprobe 的原话。"""
    e = str(err).lower()
    if 'moov atom not found' in e:
        return '找不到文件的目录信息'
    if 'end of file' in e or 'truncat' in e or 'partial file' in e:
        return '文件只有前面一部分'
    if 'invalid data found' in e or 'ebml header' in e:
        return '里面的数据认不出是哪种格式'
    return None


def find_tool(name):
    env = os.environ.get("LOOK_" + name.upper())
    path = env or shutil.which(name)
    if not path:
        raise LookError(f"找不到 {name}。请安装 ffmpeg，或用环境变量 LOOK_{name.upper()} 指定它的完整路径。")
    return path


def ffmpeg(args, cwd=None, timeout=100, priority=None, loglevel="error"):
    priority = priority or os.environ.get("LOOK_PRIORITY", "low")
    # 两帧隔 10 秒以上的 ts，ffmpeg 自己会把后面的往前接，取出来的就不是那一刻的画面：关掉（见 shell/cut/export.cjs 的 GAP）
    cmd = [find_tool("ffmpeg"), "-hide_banner", "-nostdin", "-v", loglevel, "-dts_delta_threshold", "1000000"] + [str(a) for a in args]
    return run(cmd, cwd=cwd, timeout=timeout, priority=priority)


def ffprobe_json(args, timeout=60, whole=None):
    """whole：要整份打开的文件。给了它，报错认得出是文件坏了时报 Broken（不用修、不用再查）；认不出的照旧带原话。"""
    cmd = [find_tool("ffprobe"), "-v", "error", "-of", "json"] + [str(a) for a in args]
    code, out, err = run(cmd, timeout=timeout, priority="low")
    if code != 0 and whole and unreadable(err):
        raise Broken(unreadable(err), whole)
    if code != 0:
        raise LookError(f"ffprobe 读不了这个文件：{err.strip()[:300]}。请确认路径正确、文件没写完或没损坏。")
    return json.loads(out or "{}")


def _frac(s):
    try:
        f = Fraction(s)
        return float(f) if f > 0 else None
    except (ValueError, ZeroDivisionError, TypeError):
        return None


def probe(src):
    """文件的基本事实（确定的）。"""
    if not os.path.isfile(src):
        raise LookError(f"文件不存在：{src}")
    d = ffprobe_json(["-show_format", "-show_streams", src], whole=src)
    fmt = d.get("format", {})
    v = next((s for s in d.get("streams", []) if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    audios = [s for s in d.get("streams", []) if s.get("codec_type") == "audio"]
    info = {"path": os.path.abspath(src).replace("\\", "/"), "format": fmt.get("format_name"), "duration": _num(fmt.get("duration")),
            "size_bytes": int(fmt.get("size", 0) or 0), "start_time": _num(fmt.get("start_time")) or 0.0}
    if v:
        fps = _frac(v.get("avg_frame_rate")) or _frac(v.get("r_frame_rate"))
        r = _frac(v.get("r_frame_rate"))
        # index：选中的这条真正的画面流（不是封面图）在文件里的编号，读帧时间、取帧都绑这一条
        info["video"] = {"index": v.get("index") if type(v.get("index")) is int else None, "codec": v.get("codec_name"), "width": v.get("width"), "height": v.get("height"), "fps": round(fps, 4) if fps else None,
                         "pix_fmt": v.get("pix_fmt"), "start_time": _num(v.get("start_time")) or 0.0,
                         "nb_frames": int(v["nb_frames"]) if str(v.get("nb_frames", "")).isdigit() else None,
                         "variable_frame_rate_suspected": bool(fps and r and abs(fps - r) / r > 0.01),
                         "rotation": _rotation(v)}
        rot = info["video"]["rotation"]
        if abs(rot) % 180 == 90 and info["video"]["width"] and info["video"]["height"]:
            # 手机竖拍的片子编码尺寸是横的，带旋转标记。ffmpeg 解码时会先转正再进滤镜，所以宽高、区域坐标都按转正后的算
            info["video"]["coded_width"], info["video"]["coded_height"] = info["video"]["width"], info["video"]["height"]
            info["video"]["width"], info["video"]["height"] = info["video"]["height"], info["video"]["width"]
        if info["duration"] is None:
            info["duration"] = _num(v.get("duration"))
    info["audio"] = [{"index": a.get("index"), "codec": a.get("codec_name"), "channels": a.get("channels"), "layout": a.get("channel_layout"),
                      "sample_rate": int(a["sample_rate"]) if a.get("sample_rate") else None, "start_time": _num(a.get("start_time")) or 0.0,
                      "duration": _num(a.get("duration"))} for a in audios]
    return info


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _rotation(v):
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            return int(sd["rotation"])
    return int(v.get("tags", {}).get("rotate", 0) or 0)


def video_frame_times(src, lo=None, hi=None, stream=None):
    """视频帧的显示时间（排好序）。只读包头，不解码，十分钟片子不到一秒。stream：probe 选中的画面流编号，不给就是第一条画面流。
    起点不过 0 秒时从文件头读起、不跳（有的文件跳到 0 秒读不到包，0 秒的帧就取不到）。"""
    args = ["-select_streams", "v:0" if stream is None else str(stream), "-show_entries", "packet=pts_time,dts_time"]
    if lo is not None:
        args += ["-read_intervals", (f"{lo:.3f}" if lo > 0 else "") + f"%{hi:.3f}"]
    d = ffprobe_json(args + [src], timeout=120)
    ts = []
    for p in d.get("packets", []):
        t = _num(p.get("pts_time"))
        if t is None:
            t = _num(p.get("dts_time"))
        if t is not None:
            ts.append(t)
    return sorted(set(ts))


LOOSE = {"mpegts", "mpeg"}   # ts、m2ts、mpg、vob：里面没有跳转用的目录


def key_before(src, at, stream=None):
    """第 at 秒的画面要从哪个完整帧解起，回那个完整帧的时刻（两个都是文件自己的时刻）。往前一分钟都没有就回 None。"""
    for back in (6, 20, 60):
        lo = at - back
        d = ffprobe_json(["-select_streams", "v:0" if stream is None else str(stream), "-show_entries", "packet=pts_time,flags",
                          "-read_intervals", (f"{lo:.3f}" if lo > 0 else "") + f"%{at + 1:.3f}", src], timeout=120)
        keys = [t for p in d.get("packets", []) if "K" in str(p.get("flags")) and (t := _num(p.get("pts_time"))) is not None and t <= at + 0.0005]
        if keys:
            return max(keys)
        if lo <= 0:
            break
    return None


def frame_index_at(times, t):
    """显示时间 t 时屏幕上的那一帧：最后一个时间 <= t 的帧（允许 1 毫秒误差）。"""
    i = bisect.bisect_right(times, t + 0.001) - 1
    return max(i, 0)


def parse_time(s, duration=None):
    """支持 12.5、1:02.5、0:01:02.5；负数表示离结尾多少秒（-1 = 结尾前 1 秒）。"""
    s = str(s).strip()
    neg = s.startswith("-")
    m = _TIME.match(s.lstrip("-"))
    if not m:
        raise LookError(f"看不懂的时间「{s}」。可以写 12.5、1:02.5 或 0:01:02.5；负数表示离结尾多少秒。")
    parts = [x for x in m.groups() if x is not None]
    sec = 0.0
    for p in parts:
        sec = sec * 60 + float(p)
    if neg:
        if duration is None:
            raise LookError("负数时间需要知道片长，但读不到时长。")
        return max(duration - sec, 0.0)
    return sec


def parse_times(spec, duration=None):
    return [parse_time(x, duration) for x in str(spec).split(",") if x.strip()]


def parse_range(spec, duration=None):
    if ".." not in spec:
        raise LookError(f"区间要写成 起点..终点，例如 10..20；收到「{spec}」。")
    a, b = spec.split("..", 1)
    lo = parse_time(a, duration) if a.strip() else 0.0
    hi = parse_time(b, duration) if b.strip() else duration
    if hi is None or hi <= lo:
        raise LookError(f"区间「{spec}」的终点要大于起点。")
    return lo, hi


def landed(err, t):
    """-ss t 以后交出来的第一帧自己是第几秒：-loglevel level+info 加 showinfo=checksum=0 时，从它的回话里读。读不出就回要的那一秒。"""
    base = re.search(r"config in time_base:\s*(\d+)/(\d+)", err)
    pts = re.search(r"\bn:\s*0\s+pts:\s*(-?\d+)", err)
    return t + int(pts[1]) * int(base[1]) / int(base[2]) if base and pts and int(base[2]) else t


def fmt_t(t):
    return round(float(t), 3)


def tc(t):
    """人看的时间码 m:ss.mmm"""
    t = max(float(t), 0.0)
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:06.3f}"


def parse_metadata_print(text):
    """metadata=print:file= 的输出 -> [{'pts_time':..,'key':value,...}]，按出现顺序。"""
    frames, cur = [], None
    for line in text.splitlines():
        if line.startswith("frame:"):
            cur = {}
            m = re.search(r"pts_time:([-\d.eE+]+)", line)
            cur["t"] = float(m.group(1)) if m else None
            m = re.search(r"\bpts:\s*(-?\d+)", line)   # pts_time 旧版只写六位有效数字，片子长了不够用；要准的自己拿 pts 乘时间单位
            cur["pts"] = int(m.group(1)) if m else None
            frames.append(cur)
        elif cur is not None:
            m = _KV.match(line.strip())
            if m:
                key = m.group(1).split(".", 1)[-1] if m.group(1).startswith("signalstats.") else m.group(1)
                try:
                    cur[key] = float(m.group(2))
                except ValueError:
                    cur[key] = m.group(2)
    return frames


def read_text(path, encoding="utf-8"):
    with open(path, encoding=encoding, errors="replace") as f:
        return f.read()


def esc_filter_text(s):
    """drawtext 里的文字：只放数字、字母、点、井号、空格，其余一律去掉，避免转义问题。"""
    return re.sub(r"[^0-9A-Za-z.#_ \-]", "", str(s))


def font_option():
    """drawtext 要字体。找系统里常见的一个；找不到就让 ffmpeg 自己用默认字体。"""
    env = os.environ.get("LOOK_FONT")
    cands = [env] if env else []
    cands += ["C:/Windows/Fonts/consola.ttf", "C:/Windows/Fonts/arial.ttf", "/System/Library/Fonts/Menlo.ttc",
              "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/usr/share/fonts/dejavu/DejaVuSansMono.ttf"]
    for c in cands:
        if c and os.path.isfile(c):
            return "fontfile='" + c.replace("\\", "/").replace(":", "\\:") + "':"
    return ""


SIGNATURES = (('PNG', b'\x89PNG\r\n\x1a\n'), ('JPEG', b'\xff\xd8\xff'), ('GIF', b'GIF8'), ('BMP', b'BM'), ('TIFF', b'II*\x00'), ('TIFF', b'MM\x00*'))
EXTENSIONS = {'PNG': ('.png',), 'JPEG': ('.jpg', '.jpeg', '.jfif'), 'GIF': ('.gif',), 'WEBP': ('.webp',), 'BMP': ('.bmp',), 'TIFF': ('.tif', '.tiff')}


def picture_format(path):
    """按文件头认图片的真实格式：PNG、JPEG、GIF、WEBP、BMP、TIFF，认不出回 None。"""
    try:
        with open(path, 'rb') as f:
            head = f.read(16)
    except OSError:
        return None
    if head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'WEBP'
    return next((name for name, sig in SIGNATURES if head.startswith(sig)), None)


def wrong_extension(path):
    """图片的扩展名和内容对不上（「参考.png」其实是 JPEG）：回 (扩展名, 实际格式)；对得上、不是图片扩展名、认不出都回 None。
    参考图扩展名写错时，有的读图工具会直接拒收，模型就看不到参考图。"""
    ext = os.path.splitext(str(path))[1].lower()
    if ext not in {e for v in EXTENSIONS.values() for e in v}:
        return None
    real = picture_format(path)
    return (ext, real) if real and ext not in EXTENSIONS[real] else None

