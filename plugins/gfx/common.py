"""gfx 各条命令共用的：报错、起 ffmpeg、量素材、按帧号取帧、选显卡编码器、样式、字体、项目里的路径、时间线画布。"""
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, TimeoutError as PipeTimeout
from fractions import Fraction
from pathlib import Path

from . import masked, traced

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
OUT = '时间线/处理过的素材'   # 做好的图和短片放这里再放进时间线（剪辑页和导出都不读点开头的文件夹）
DIR = '时间线'
STYLE_FILE = '时间线/图形样式.json'
WAIT = int(os.environ.get('GFX_WAIT') or 110)   # 一条 ffmpeg 最多等多久（秒）；插件一次调用要在两分钟内回话
FRAME_LIMIT = 2400            # 一次逐帧演示、并排最多取这么多帧（约 100 秒），再多拆开做
ENCODERS = (('h264_videotoolbox', 'h264_nvenc', 'h264_qsv', 'h264_amf') if sys.platform == 'darwin'
            else ('h264_nvenc', 'h264_qsv', 'h264_amf', 'h264_videotoolbox'))   # 先挨个试这台电脑上的显卡编码
CPU = 'libx264'   # 显卡编码都起不来时退回处理器（没有独立显卡的电脑也要出得了片），画质档、分辨率、帧率和显卡出的一样


class Bad(Exception):
    """照实告诉 AI 哪里不对、下一步怎么办。"""


# ---------- 起外部程序 ----------

def call(cmd, timeout=None, data=None, text=False):
    """跑一条命令，回 CompletedProcess。不弹窗口；没装这个程序、超时都翻成人话。"""
    timeout = timeout or WAIT
    try:
        return subprocess.run(cmd, input=data, capture_output=True, timeout=timeout, creationflags=HIDE,
                              stdin=None if data is not None else subprocess.DEVNULL, text=text)
    except FileNotFoundError:
        raise Bad(f'这台电脑找不到 {cmd[0]}。图形命令要用 ffmpeg 和 ffprobe，装好并放进 PATH 再试。')
    except subprocess.TimeoutExpired:
        raise Bad(f'{cmd[0]} 超过 {timeout} 秒没做完，停下了。把这一段拆短一点再做。')


def tail(raw):
    text = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else str(raw or '')
    lines = [x.strip() for x in text.strip().splitlines() if x.strip()]
    return lines[-1][:300] if lines else '（没有输出）'


# ---------- 项目里的路径 ----------

def _internal(parts):
    """落在 .creator 里（.creator/scratch 除外）：软件自己的内部文件，成员给的路径不读不写。"""
    return bool(parts) and parts[0].lower() == '.creator' and not (len(parts) > 1 and parts[1].lower() == 'scratch')


def inside(work, rel, must=True, what='文件'):
    """项目里的一个文件：(规整后的相对路径, 绝对路径)。绝对路径、..、项目外面一律不收。"""
    raw = str(rel).replace('\\', '/').strip()
    parts = [x for x in raw.split('/') if x not in ('', '.')]
    if not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts:
        raise Bad(f'{what}要写项目文件夹里的相对路径，用 / 分隔，比如 素材/片段.mp4。你写的是 {json.dumps(str(rel), ensure_ascii=False)}。'
                  '项目外面的文件先复制进项目。')
    norm = '/'.join(parts)
    path = (Path(work) / norm).resolve()
    root = Path(work).resolve()
    if path != root and root not in path.parents:
        raise Bad(f'{norm} 指到了项目文件夹外面，不读也不写。')
    if path != root and _internal(path.relative_to(root).parts):
        raise Bad(f'{norm} 在 .creator 里，是软件自己的内部文件，不读也不写（.creator/scratch 除外）。')
    if must and not path.is_file():
        raise Bad(f'项目里没有 {norm}。确认路径是相对项目文件夹写的；项目外面的文件先复制进项目。')
    if must:   # 遮挡以前取的、认不出来历的图，记一句放进回话，照样用
        traced.mind(work, path)
    return norm, path


def own_folder(work, rel):
    """固定的输出文件夹：路上任何一层是符号链接或目录联接、真实位置跑出项目，都不写；没有就建。回绝对路径。"""
    root = Path(work).resolve()
    here = root
    for part in [x for x in rel.split('/') if x]:
        here = here / part
        if os.path.lexists(here):
            info = os.lstat(here)
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003:   # 联接看「挂载点」标记
                raise Bad(f'项目里的 {rel} 是链接或目录联接，指到了别处，不往里面写。请用户把它换成普通文件夹。')
    folder = root / rel
    folder.mkdir(parents=True, exist_ok=True)
    if folder.resolve() != root / rel and root not in folder.resolve().parents:
        raise Bad(f'项目里的 {rel} 真实位置在项目外面，不往里面写。请用户把它换成普通文件夹。')
    return folder


def staging(work, target):
    import uuid
    return own_folder(work, '.creator/scratch/gfx/待登记') / (uuid.uuid4().hex + target.suffix)


def publish_new(draft, target):
    """Windows 同卷改名遇到重名会失败，移动盘也能用。"""
    if os.name == 'nt':
        draft.rename(target)
        return
    try:
        os.link(draft, target)
    except FileExistsError:
        raise
    except OSError:
        import shutil
        with draft.open('rb') as src, target.open('xb') as dest:
            shutil.copyfileobj(src, dest)
    draft.unlink()


def publish(work, draft, target, pieces, how):
    try:
        masked.note_from(work, draft.relative_to(work).as_posix(), pieces, how)
        publish_new(draft, target)
    except OSError as exc:
        raise Bad(f'{how}没有交付，来历或成品保存失败。请检查权限后重试。临时文件在 {draft.relative_to(work)}。') from exc
    if target.suffix.lower() in traced.KINDS:   # 图已经交了；这一刻遮过、可是遮在别的片子上的，说一句
        traced.fresh(work, [(p['file'], p['from']) for p in pieces])


def out_path(work, stem, ext):
    """时间线/处理过的素材/ 下一个还没有的文件名：同名的已经有了就加 _2、_3，从不盖掉已有的（它可能已经放在时间线上）。"""
    stem = re.split(r'[\\/]', str(stem))[-1]   # --name 只要名字：写了文件夹只取最后一段，写了后缀不再加一遍
    if stem.lower().endswith(ext.lower()):
        stem = stem[:-len(ext)]
    stem = clean(stem)
    folder = own_folder(work, OUT)
    n = 1
    while True:
        name = f'{stem}{"" if n == 1 else "_" + str(n)}{ext}'
        if not (folder / name).exists():
            return f'{OUT}/{name}', folder / name
        n += 1


def clean(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', str(name)).strip(' ._')
    return name[:60] or '图形'


def scratch(ctx, *parts):
    folder = Path(ctx['work']) / ctx.get('scratch', '.creator/scratch') / 'gfx'
    folder.mkdir(parents=True, exist_ok=True)
    return folder.joinpath(*parts) if parts else folder


# ---------- 时间线画布 ----------

def episode_name(given):
    name = str(given).replace('\\', '/').strip().strip('/')
    name = name[len(DIR) + 1:] if name.startswith(DIR + '/') else name
    name = name[:-5] if name.lower().endswith('.json') else name
    if not name or '/' in name or name.startswith('.') or re.search(r'[:*?"<>|\x00-\x1f]', name):
        raise Bad(f'集名写错了：{given!r}。集名就是 {DIR}/ 里的文件名，不带 .json，比如 第1集。')
    return name


def load_episode(work, given):
    """(集名, 时间线内容)。"""
    name = episode_name(given)
    path = Path(work) / DIR / f'{name}.json'
    if not path.is_file():
        have = sorted(p.stem for p in (Path(work) / DIR).glob('*.json')) if (Path(work) / DIR).is_dir() else []
        raise Bad(f'没有 {DIR}/{name}.json。' + (f'现有的集：{"、".join(have[:12])}。' if have else '先用 cut new 建一集。'))
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise Bad(f'{DIR}/{name}.json 读不出来（{error.__class__.__name__}）。用 cut show {name} 看看它坏没坏。')
    if not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list):
        raise Bad(f'{DIR}/{name}.json 不像时间线文件。')
    return name, doc


def canvas_of(doc):
    cv = doc.get('canvas') or {}
    w, h = int(cv.get('width') or 1920), int(cv.get('height') or 1080)
    return w, h, rate(cv.get('fps') or 30)


def pick_canvas(work, ep, fallback):
    """(宽, 高, 帧率, 说明)：写了 --ep 照那一集；没写、项目里正好一集，照那一集；不然用 fallback。"""
    if ep:
        name, doc = load_episode(work, ep)
        w, h, f = canvas_of(doc)
        return w, h, f, f'照 {name} 的画布 {w}×{h}、{show_rate(f)} 帧/秒'
    only = None
    for path in (Path(work) / DIR).glob('*.json'):
        if path.name.endswith(('.live.json', '.busy.json')):
            continue
        try:
            inside(work, f'{DIR}/{path.name}')
            candidate = load_episode(work, path.stem)
        except (Bad, RecursionError):
            continue
        if only is not None:
            break
        only = candidate
    else:
        if only:
            name, doc = only
            w, h, f = canvas_of(doc)
            return w, h, f, f'照项目里唯一的一集 {name} 的画布 {w}×{h}、{show_rate(f)} 帧/秒'
    w, h, f, why = fallback
    return w, h, f, why


def rate(v):
    """帧率写成 Fraction：23.976 认成 24000/1001，29.97 认成 30000/1001，59.94 认成 60000/1001。"""
    if isinstance(v, Fraction):
        return v
    if isinstance(v, str) and '/' in v:
        a, b = v.split('/', 1)
        return Fraction(int(a), int(b)) if int(b) else Fraction(30)
    x = float(v)
    for base in (24, 30, 48, 60, 120):
        if abs(x - base * 1000 / 1001) < 0.002:
            return Fraction(base * 1000, 1001)
    return Fraction(x).limit_denominator(1001)


def show_rate(f):
    return f'{float(f):.3f}'.rstrip('0').rstrip('.')


def secs(x):
    return f'{x:.3f}'.rstrip('0').rstrip('.') or '0'


# ---------- 量素材、按帧号取帧 ----------

# 带透明度的画面，转成不带透明度的之前先把透明的地方铺成黑的：直接丢掉透明度，被透明盖掉的颜色又会露出来
SEE_THROUGH = ((r'yuva', 'premultiply=inplace=1,'),
               (r'rgba|bgra|argb|abgr|gbrap|ya\d|pal8',   # 叠到一张黑的上面。用 premultiply 会让不透明的地方也差一两级
                'format=rgba,split[a][b];[b]lutrgb=r=0:g=0:b=0:a=255,format=rgb24[k];[k][a]overlay=format=rgb,'))


def probe(path):
    """{width, height, fps(Fraction), duration, frames, start, has_audio, vfr}；读不出画面回 Bad。"""
    done = call(['ffprobe', '-v', 'error', '-show_entries',
                 'stream=codec_type,width,height,pix_fmt,r_frame_rate,avg_frame_rate,nb_frames,start_time,duration:format=duration',
                 '-of', 'json', str(path)], timeout=30)
    try:
        info = json.loads(done.stdout.decode('utf-8', 'replace'))
    except ValueError:
        info = {}
    streams = info.get('streams') or []
    video = next((s for s in streams if s.get('codec_type') == 'video'), None)
    if not video or not video.get('width'):
        raise Bad(f'{Path(path).name} 里读不出画面（不是视频或图片，或者文件坏了）。')
    fps = rate(video.get('r_frame_rate') or '0/1') if video.get('r_frame_rate') not in (None, '0/0') else Fraction(0)
    avg = rate(video.get('avg_frame_rate')) if video.get('avg_frame_rate') not in (None, '0/0') else fps
    dur = float(video.get('duration') or (info.get('format') or {}).get('duration') or 0)
    frames = int(video['nb_frames']) if str(video.get('nb_frames') or '').isdigit() else (round(dur * fps) if fps else 0)
    return dict(width=int(video['width']), height=int(video['height']), fps=fps or avg, duration=dur, frames=frames,
                has_audio=any(s.get('codec_type') == 'audio' for s in streams),
                clear=next((way for name, way in SEE_THROUGH if re.match(name, str(video.get('pix_fmt') or ''))), ''),
                vfr=bool(fps and avg and abs(float(fps) - float(avg)) / float(fps) > 0.01))


def first_time(path):
    """第 0 帧的显示时间（秒），按解出来的第一帧算；片头时间不是 0 的素材靠它对准帧号。"""
    done = call(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-read_intervals', '%+#1', '-show_entries',
                 'frame=best_effort_timestamp_time,pts_time', '-of', 'json', str(path)], timeout=30)
    try:
        frames = json.loads(done.stdout.decode('utf-8', 'replace')).get('frames') or []
        f = frames[0]
        return float(f.get('pts_time') if f.get('pts_time') not in (None, 'N/A') else f.get('best_effort_timestamp_time'))
    except (ValueError, IndexError, TypeError, AttributeError):
        return 0.0


def second_of(path, first, fps):
    """这份素材的第 first 帧，从文件开头数是第几秒。"""
    done = call(['ffprobe', '-v', 'error', '-show_entries', 'format=start_time', '-of', 'csv=p=0', str(path)], timeout=30)
    try:
        begin = float(done.stdout.decode('utf-8', 'replace').strip())
    except ValueError:
        begin = 0.0
    return max(0.0, first_time(path) - begin) + first / fps


def masked_along(work, rel, path, info, first, n, what):
    """这份素材的第 first 帧起 n 帧要做进新片子里：打过码、去过水印的，改从遮好的成片里取同样几帧。
    回 (相对路径, 路径, 信息, 从第几帧起, 第几秒起（从文件开头数）, 带着哪几件, 遮挡没做满、软件检查没过时要放在回话第一句的话)。没遮过的原样交回。"""
    fps, bare, told = float(info['fps'] or 0), (rel, path, info, first, first / float(info['fps'] or 1), [], ''), []
    if not (Path(work) / masked.HOME).is_dir() or Path(rel).suffix.lower() in traced.KINDS:   # 图片由 inside 提醒，不在这里换
        return bare
    if not fps or info.get('vfr'):
        film, _, _ = masked.safe(work, rel, 0, info.get('duration') or None, what, Bad, told)
        if film != rel:
            raise Bad('帧率不固定，无法核对遮挡。请直接使用遮好的成片。')
        return (*bare[:6], ' '.join(told))
    at = second_of(path, first, fps)
    film, inn, names = masked.safe(work, rel, at, n / fps, what, Bad, told)
    if film == rel:
        return rel, path, info, first, at, [], ' '.join(told)
    made = probe(Path(work) / film)
    k = max(0, math.ceil((inn - 0.0013) * fps - 1e-3))   # 遮好的那份里放着同一帧的那一格
    if k + n > made['frames'] or abs(float(made['fps']) - fps) > 0.01:
        raise Bad(f'{"、".join(names)} 的帧数或帧率对不上，不能安全{what}。请重做遮挡。')
    return film, Path(work) / film, made, k, inn, names, ' '.join(told)


def select_cmd(path, info, a, b, chain, fmt, png=None):
    """按显示时间选出第 a 到第 b 帧的 ffmpeg 命令（输出 rawvideo 到标准输出）。"""
    fps = info['fps']
    if not fps:
        raise Bad('读不出这段素材的帧率，没法按帧号取帧。')
    t0 = info.get('t0')
    if t0 is None:
        t0 = info['t0'] = first_time(path)
    lo, hi = t0 + (a - 0.5) / fps, t0 + (b + 0.5) / fps
    chain = info.get('clear', '') + chain
    seek = max(0.0, float(a / fps) - 3.0)   # 先退 3 秒再按时间精确选，开放 GOP 的起点不会解出花帧
    cmd = ['ffmpeg', '-v', 'error', '-nostdin']
    if seek > 0:
        cmd += ['-ss', f'{seek:.6f}']
    cmd += ['-copyts', '-i', str(path), '-map', '0:v:0', '-an', '-sn',
            '-vf', "select='between(t\\,%.6f\\,%.6f)',%s,format=%s" % (float(lo), float(hi), chain, fmt),
            '-fps_mode', 'passthrough', '-frames:v', str(b - a + 1)]
    cmd += ['-update', '1', '-y', str(png)] if png else ['-f', 'rawvideo', '-pix_fmt', fmt, '-']   # 取够就停，不往下解到片尾（4K 长片取 1 帧等两分钟）
    return cmd


EVEN = '滤镜 -vf fps=30,tpad=stop=-1:stop_mode=clone，另加 -shortest；没有声音的，只写 fps=30，不然停不下来。30 换成原来的帧率'


def short_of(info, a, b, got):
    return (f'按帧号取第 {a} 到第 {b} 帧，应该是 {b - a + 1} 帧，实际取到 {got} 帧。素材可能比这短，或者不是固定帧率；'
            f'这段素材一共约 {info["frames"]} 帧（从 0 数到 {max(0, info["frames"] - 1)}）。')


def grab(path, info, a, b, chain, frame_bytes, gray=False, timeout=None):
    """素材第 a 到第 b 帧（从 0 数，含两头），过 chain 这串滤镜（缩放、裁剪），一次全取回来：bytes 的列表，每帧一份。
    按帧的显示时间选帧，不插帧、不补帧；取到的帧数不对就报错。"""
    done = call(select_cmd(path, info, a, b, chain, 'gray' if gray else 'rgb24'), timeout=timeout)
    if done.returncode:
        raise Bad(f'取帧没成功：{tail(done.stderr)}')
    raw = done.stdout
    got = len(raw) // frame_bytes
    if got != b - a + 1 or len(raw) % frame_bytes:
        raise Bad(short_of(info, a, b, got))
    return [raw[i * frame_bytes:(i + 1) * frame_bytes] for i in range(got)]


def stream(path, info, a, b, chain, frame_bytes, timeout=None, fmt='rgb24'):
    """同 grab，但一帧一帧交出来（大画面不全放进内存）。帧数不对在最后报错。"""
    timeout = timeout or WAIT
    # 编码器消费较慢时，解码器的错误输出不能堵住画面管道。
    with tempfile.TemporaryFile() as errors:
        yield from _stream(select_cmd(path, info, a, b, chain, fmt), errors, info, a, b, frame_bytes, timeout)


def _stream(cmd, errors, info, a, b, frame_bytes, timeout):
    import time
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errors,
                            stdin=subprocess.DEVNULL, creationflags=HIDE)
    reader = ThreadPoolExecutor(1)
    got, t_end = 0, time.monotonic() + timeout
    try:
        while True:
            chunk = reader.submit(proc.stdout.read, frame_bytes).result(timeout=max(0, t_end - time.monotonic()))
            if not chunk:
                break
            if len(chunk) != frame_bytes:
                raise Bad(short_of(info, a, b, got))
            got += 1
            if got > b - a + 1:
                raise Bad(short_of(info, a, b, got))
            if time.monotonic() > t_end:
                raise Bad(f'取帧超过 {timeout} 秒没做完，停下了（机器忙的时候 ffmpeg 会被排队）。等一会儿再试，或者把这一段拆短一点。')
            ready = time.monotonic()
            yield chunk
            t_end += time.monotonic() - ready
        if proc.wait(timeout=max(0, t_end - time.monotonic())):
            errors.seek(max(0, errors.tell() - 4096))
            err = errors.read()
            raise Bad(f'取帧没成功：{tail(err)}')
        if got != b - a + 1:
            raise Bad(short_of(info, a, b, got))
    except (PipeTimeout, subprocess.TimeoutExpired):
        raise Bad(f'取帧超过 {timeout} 秒没做完，停下了。把这一段拆短一点。') from None
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        reader.shutdown()
        proc.stdout.close()


def parts(source, size):
    """大文件的指纹：大小，加上均匀取的五段各 1 MB（第一段是开头，最后一段是结尾）。plugins/footage/script.py 的 parts 是同一种算法。"""
    import hashlib
    h, one = hashlib.sha256(str(size).encode()), 1 << 20
    for k in range(5):
        source.seek(max(0, size - one) * k // 4)
        h.update(source.read(one))
    return h.digest()


class Spool:
    """小片保留在内存，大片逐帧读取。重播或编码重试时只读原先选定的同一份带码片。"""

    LIMIT = 32 * 1024 * 1024
    BIG = 200 << 20   # 比这大的片子不为了认是不是同一份整份读一遍，取几段算（parts）

    def __init__(self, ctx, path, info, a, b, chain, frame_bytes, timeout=None):
        self.args = path, info, a, b, chain, frame_bytes, timeout
        self.path = Path(path)
        self.stamp = self._stamp()
        self.content = self._content(self.stamp)
        self.saved = None
        if frame_bytes * (b - a + 1) <= self.LIMIT:
            self.saved = list(self.frames())

    def _stamp(self):
        st = self.path.stat()
        # 覆盖同尺寸视频时可以保留修改时间。Windows 的 st_ctime 是创建时间。
        changed = st.st_ctime_ns
        if os.name == 'nt':
            import ctypes
            import msvcrt
            with self.path.open('rb') as source:
                info = (ctypes.c_longlong * 5)()
                handle = ctypes.c_void_p(msvcrt.get_osfhandle(source.fileno()))
                if ctypes.windll.kernel32.GetFileInformationByHandleEx(handle, 0, ctypes.byref(info), ctypes.sizeof(info)) and info[3]:
                    changed = info[3]
                else:
                    import hashlib
                    changed = hashlib.file_digest(source, 'sha256').digest()
        return st.st_ino, st.st_size, st.st_mtime_ns, changed

    def _content(self, stamp):
        if isinstance(stamp[-1], bytes):
            return stamp[-1]
        import hashlib
        with self.path.open('rb') as source:
            digest = parts(source, stamp[1]) if stamp[1] > self.BIG else hashlib.file_digest(source, 'sha256').digest()
        if stamp != self._stamp():
            raise Bad('读取期间素材有变，请重新做。')
        return digest

    def _check(self, when):
        now = self._stamp()
        if self.stamp == now:
            return
        if now[1] != self.stamp[1] or self._content(now) != self.content:
            raise Bad(f'取帧{when}素材已换，请重新做。')
        self.stamp = now

    def frames(self):
        self._check('前')
        if self.saved is not None:
            yield from self.saved
        else:
            yield from stream(*self.args)
        self._check('期间')

    def drop(self):
        self.saved = None


def scale_filter(sw, sh, w, h, fit='fit', pad='#000000'):
    mat = 'in_color_matrix=bt709:in_range=tv' if sh >= 600 else 'in_color_matrix=bt601:in_range=tv'
    if fit == 'fill':
        return f'scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic:{mat},crop={w}:{h}'
    return (f'scale={w}:{h}:force_original_aspect_ratio=decrease:flags=bicubic:{mat},'
            f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x{pad.lstrip("#")}')


def placed_rect(sw, sh, w, h, fit='fit'):
    """素材画面（sw×sh）整个放进 w×h（fit）或撑满（fill）以后落在哪：(左, 上, 倍数)，单位是 w×h 这块画布的像素。"""
    k = min(w / sw, h / sh) if fit == 'fit' else max(w / sw, h / sh)
    return (w - sw * k) / 2, (h - sh * k) / 2, k


# ---------- 编码（只用显卡） ----------

_ENCODER = {}


def encoder():
    """先用哪个显卡编码器：上次在这个进程里成功的那个，或者 GFX_ENCODER 指定的，不然 h264_nvenc。
    不预先试编，直接按顺序用；编不成由 encode() 换下一个。"""
    if 'name' in _ENCODER:
        return _ENCODER['name']
    wanted = os.environ.get('GFX_ENCODER', '').strip()
    return wanted if wanted in ENCODERS else ENCODERS[0]


def encode(path, width, height, fps, feed):
    """用显卡把 feed(writer) 写进去的帧编成 path。一个编码器编不成就换下一个（feed 要能再跑一遍），都不成退回处理器编码 libx264，处理器也编不成才照实说。"""
    first = encoder()
    order = [first] + [e for e in ENCODERS if e != first]
    errors = []
    for name in order:
        writer = Writer(path, width, height, fps, name)
        try:
            feed(writer)
            writer.close()
            _ENCODER['name'] = name
            return name
        except Bad as error:
            writer.abort()
            if writer.count == 0 and '取帧' in str(error):
                raise
            errors.append(f'{name}：{error}')
            if not re.search(r'(?i)encoder|nvenc|qsv|amf|videotoolbox|device|driver|cuda|session|编码没成功', str(error)):
                raise
        except BaseException:
            writer.abort()
            raise
    writer = Writer(path, width, height, fps, CPU)   # 显卡编码都起不来：退回处理器，不让用户自己选
    try:
        feed(writer)
        writer.close()
        _ENCODER['name'] = CPU
        return CPU
    except Bad as error:
        writer.abort()
        raise Bad('这台电脑上的显卡编码器都编不成（' + '；'.join(errors)[:300] + f'），改用处理器也没编成（{error}）。') from None
    except BaseException:
        writer.abort()
        raise


def cpu_said(frames, width, height):
    """没有可用的显卡编码、改用处理器出了片：明说一句，给个大概要多久（照 1080p 每秒约 25 帧估，像素多的按比例慢）。"""
    secs = frames * (width * height) / (1920 * 1080) / 25
    took = '不到半分钟' if secs < 30 else f'约 {max(1, round(secs / 60))} 分钟'
    return f'这台电脑没有可用的显卡编码，改用处理器出片，会慢一些（这样长的一段大约要{took}）。'


def encode_args(name, fps):
    q = {'h264_nvenc': ['-preset', 'p5', '-rc', 'vbr', '-cq', '16', '-b:v', '0', '-maxrate', '60M', '-bufsize', '120M'],
         'h264_qsv': ['-preset', 'slow', '-global_quality', '18'],
         'h264_amf': ['-quality', 'quality', '-rc', 'cqp', '-qp_i', '16', '-qp_p', '18'],
         'h264_videotoolbox': ['-q:v', '70'], CPU: ['-preset', 'medium', '-crf', '16']}[name]
    pix = 'nv12' if name == 'h264_qsv' else 'yuv420p'
    return (['-c:v', name, *q, '-pix_fmt', pix, '-g', str(max(1, round(float(fps)))),
             '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv',
             '-movflags', '+faststart', '-an'])


class Writer:
    """把一帧帧 RGB 交给显卡编码成 mp4（固定帧率、没有声音）。"""

    def __init__(self, path, width, height, fps, name=None):
        self.path, self.count = Path(path), 0
        self.part = self.path.with_name(self.path.stem + '.part.mp4')
        name = name or encoder()
        cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}',
               '-r', f'{fps.numerator}/{fps.denominator}', '-i', '-',
               '-vf', 'scale=out_color_matrix=bt709:out_range=tv', *encode_args(name, fps), str(self.part)]
        self.errors = tempfile.TemporaryFile()
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self.errors, creationflags=HIDE)
        except OSError as error:
            self.errors.close()
            if isinstance(error, FileNotFoundError):
                raise Bad('这台电脑找不到 ffmpeg。') from None
            raise
        self.sender = ThreadPoolExecutor(1)

    def put(self, rgb, times=1):
        for _ in range(times):
            try:
                self.sender.submit(self.proc.stdin.write, rgb).result(timeout=WAIT)
            except PipeTimeout:
                self.abort()
                raise Bad('编码超时，停下了。') from None
            except OSError:
                self.fail()
            self.count += 1

    def fail(self):
        self.errors.seek(max(0, self.errors.tell() - 4096))
        err = self.errors.read()
        self.abort()
        raise Bad(f'编码没成功：{tail(err)}')

    def _finish(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        return self.proc.wait()

    def close(self, timeout=None):
        try:
            code = self.sender.submit(self._finish).result(timeout=timeout or WAIT)
        except PipeTimeout:
            self.abort()
            raise Bad('编码超时，停下了。') from None
        if code:
            self.fail()
        self.sender.shutdown()
        self.errors.close()
        os.replace(self.part, self.path)

    def abort(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.sender.shutdown()
        self._finish()
        self.errors.close()
        try:
            self.part.unlink(missing_ok=True)
        except OSError:
            pass


# ---------- 样式 ----------

DEFAULT_STYLE = {
    'font': '',               # 字体文件的路径（项目里的相对路径，或系统字体文件夹里的文件名）；空着用系统的黑体
    'font_bold': '',          # 粗体用的字体文件；空着用 font 再加粗
    'text': '#ffffff',        # 字的颜色
    'muted': '#a7adb5',       # 次要的字（出处、注释、坐标轴）
    'accent': '#ffb020',      # 强调色：「新」、高亮的柱子、当前章节
    'same': '#6b7280',        # 「同」的颜色
    'panel': '#16181d',       # 卡片和底板的颜色
    'panel_alpha': 0.72,      # 叠在视频上时底板的不透明度
    'background': '#101114',  # 纯色卡的底色
    'line': '#ffffff',        # 圈、框、箭头的颜色
    'stroke': '#000000',      # 字的描边颜色
    'scale': 1.0,             # 所有字号、线宽一起放大缩小
}
STYLE_HELP = {
    'font': '字体文件：项目里的相对路径（比如 素材/字体/某字体.ttf），或系统字体文件夹里的文件名；空着用系统黑体（Windows 是微软雅黑，和剪辑页文字默认的一样）',
    'font_bold': '标题用的粗体字体文件，空着用 font',
    'text': '字的颜色', 'muted': '次要文字的颜色', 'accent': '强调色（新、高亮、当前章节）', 'same': '「同」的颜色',
    'panel': '卡片底板颜色', 'panel_alpha': '叠在画面上时底板的不透明度 0 到 1', 'background': '纯色卡的底色',
    'line': '圈、框、箭头的颜色', 'stroke': '字的描边颜色', 'scale': '字号和线宽整体倍数',
}


def load_style(work, given=''):
    """默认样式，盖上项目里的 时间线/图形样式.json（有的话），再盖上 --style 指的文件。回 (样式, 说明)。"""
    style, used = dict(DEFAULT_STYLE), []
    for rel in ([STYLE_FILE] if (Path(work) / STYLE_FILE).is_file() else []) + ([given] if given else []):
        norm, path = inside(work, rel, what='样式文件')
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, RecursionError):   # 几千层套着的也算不能读
            raise Bad(f'{norm} 不是能读的 JSON。用 gfx style 看样式文件怎么写。')
        if not isinstance(data, dict):
            raise Bad(f'{norm} 要是一个对象，比如 {{"accent": "#ff5533"}}。')
        for k, v in data.items():
            if k.startswith('_') or k == 'about':
                continue
            if k not in DEFAULT_STYLE:
                raise Bad(f'{norm} 里的 {k} 不认识。能写的：{"、".join(DEFAULT_STYLE)}（gfx style 看说明）。')
            style[k] = check_style(k, v, norm)
        used.append(norm)
    return style, ('样式照 ' + '、'.join(used)) if used else '样式用默认的'


def check_style(k, v, where):
    if k in ('font', 'font_bold'):
        if not isinstance(v, str):
            raise Bad(f'{where} 的 {k} 要写字体文件名。')
        return v
    if k == 'panel_alpha':
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
            raise Bad(f'{where} 的 panel_alpha 要写 0 到 1 的数。')
        return float(v)
    if k == 'scale':
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0.3 <= v <= 4:
            raise Bad(f'{where} 的 scale 要写 0.3 到 4 的数。')
        return float(v)
    return color(v, f'{where} 的 {k}')


def color(v, what='颜色'):
    """#e11d48 和 e11d48 都认：PowerShell 里不加引号的 #e11d48 会被当成注释吃掉，不写 # 最稳。"""
    if not isinstance(v, str) or not re.fullmatch(r'#?[0-9a-fA-F]{6}', v.strip()):
        raise Bad(f'{what} 写成 #ffffff 这样的颜色（在 PowerShell 里要加引号写 "#ffffff"，或者不写 #，写 ffffff），你写的是 {v!r}。')
    return '#' + v.strip().lstrip('#').lower()


def arg_error(message, usage):
    """argparse 的报错换成一句能照着改的话。PowerShell 里 --color #000000 没加引号
    # 后面整段被当成注释吃掉，--color 没了值，只回「参数写法不对」，模型换了四种写法才猜到是引号。"""
    m = re.search(r'unrecognized arguments: (.*)', message)
    if m:
        return f'不认识 {m[1]}。写法：{usage}'
    m = re.search(r'the following arguments are required: (.*)', message)
    if m:
        return f'少写了 {m[1]}。写法：{usage}'
    m = re.search(r'argument (\S+): expected one argument', message)
    if m:
        name = m[1].split('/')[0]
        hint = ('颜色在 PowerShell 里要加引号写 "#e11d48"，或者不写 #（写 e11d48），不然 # 和它后面的整段都被当成注释吃掉了；'
                if any(w in name for w in ('color', 'bg', 'fill')) else f'以 - 开头的值写成 {name}=-…；')
        return f'{name} 后面要跟一个值（{hint}也看看它后面的参数是不是被吃掉了）。写法：{usage}'
    m = re.search(r'argument (\S+): invalid choice: (\S+)', message)
    if m:
        return f'{m[1].split("/")[0]} 不能写 {m[2]}。写法：{usage}'
    return f'参数写法不对。写法：{usage}'


def rgb(hexcolor, alpha=255):
    n = int(hexcolor[1:], 16)
    return (n >> 16 & 255, n >> 8 & 255, n & 255, alpha)


# ---------- 字体 ----------

def system_fonts():
    """系统字体文件夹（只读）。"""
    out = []
    if sys.platform == 'win32':
        out.append(Path(os.environ.get('SystemRoot') or os.environ.get('WINDIR') or 'C:/Windows/') / 'Fonts')
    elif sys.platform == 'darwin':
        out += [Path('/System/Library/Fonts'), Path('/System/Library/Fonts/Supplemental'), Path('/Library/Fonts'), Path.home() / 'Library' / 'Fonts']
    else:
        out += [Path('/', 'usr', 'share', 'fonts'), Path('/', 'usr', 'local', 'share', 'fonts'),
                Path.home() / '.local' / 'share' / 'fonts', Path.home() / '.fonts']
    return [p for p in out if p.is_dir()]


def _fc_match_font(bold=False):
    if sys.platform in ('win32', 'darwin'):
        return None
    pattern = 'sans-serif:lang=zh:weight=bold' if bold else 'sans-serif:lang=zh'
    try:
        r = subprocess.run(['fc-match', '-f', '%{file}', pattern], capture_output=True, text=True, timeout=5)
        cand = Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
        return cand if cand and cand.is_file() else None
    except (OSError, subprocess.SubprocessError):
        return None


DEFAULT_FONTS = {'regular': ('msyh.ttc', 'PingFang.ttc', 'Hiragino Sans GB.ttc', 'STHeiti Medium.ttc', 'Songti.ttc', 'Arial Unicode.ttf', 'NotoSansCJK-Regular.ttc', 'NotoSansSC-VF.ttf', 'simhei.ttf'),
                 'bold': ('msyhbd.ttc', 'PingFang.ttc', 'Hiragino Sans GB.ttc', 'STHeiti Medium.ttc', 'Songti.ttc', 'Arial Unicode.ttf', 'NotoSansCJK-Bold.ttc', 'NotoSansSC-VF.ttf', 'simhei.ttf')}


def font_file(work, given, bold=False):
    """字体文件的绝对路径。given 空着用系统黑体；写了就先在项目里找，再在系统字体文件夹里按文件名找。"""
    if given:
        raw = str(given).replace('\\', '/')
        if not re.match(r'^[A-Za-z]:|^/', raw):
            cand = (Path(work) / raw).resolve()
            home = Path(work).resolve()
            if cand.is_file() and home in cand.parents and not _internal(cand.relative_to(home).parts):
                return cand
        elif Path(raw).is_file():   # 用户在样式文件里写了完整路径（比如装在用户字体文件夹里的字体），只读
            return Path(raw)
        for folder in system_fonts():
            for p in (folder / Path(raw).name, *folder.rglob(Path(raw).name)):
                if p.is_file():
                    return p
        raise Bad(f'找不到字体文件 {given}。写项目里的相对路径（先把字体文件复制进项目），或系统字体文件夹里的文件名（比如 msyh.ttc）。')
    folders = system_fonts()
    names = DEFAULT_FONTS['bold' if bold else 'regular']
    for name in names:
        for folder in folders:
            p = folder / name
            if p.is_file():
                return p
    if sys.platform not in ('win32', 'darwin'):
        for name in names:
            for folder in folders:
                hit = next((p for p in folder.rglob(name) if p.is_file()), None)
                if hit:
                    return hit
        if hit := _fc_match_font(bold=bold):
            return hit
    raise Bad('这台电脑的系统字体文件夹里找不到中文黑体。用 --style 指一个字体文件（项目里的相对路径）。')
