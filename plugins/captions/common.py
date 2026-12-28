"""captions 各条命令共用的：报错、时间的写法、项目里的路径、时间线画布、字体、透明短片的编码。"""
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
from fractions import Fraction
from pathlib import Path

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
OUT = '时间线/处理过的素材'   # 做好的透明短片和图放这里再放进时间线（剪辑页和导出都不读点开头的文件夹）
DIR = '时间线'
STYLE_FILE = '时间线/字幕样式.json'
WAIT = int(os.environ.get('CAPTIONS_WAIT') or 110)   # 一次出片最多等多久（秒）；插件一次调用要在两分钟内回话
MAX_SECONDS = 600            # 一次最多出这么长的透明片，再长拆开做


class Bad(Exception):
    """照实告诉 AI 哪里不对、下一步怎么办。"""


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
        raise Bad(f'{what}要写项目文件夹里的相对路径，用 / 分隔，比如 素材/逐词时间.tsv。你写的是 {json.dumps(str(rel), ensure_ascii=False)}。'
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
    return norm, path


def readable(work, given, what='文件'):
    """只读用的文件：只许项目里的（相对路径，或指到项目里面的绝对路径）。回绝对路径。"""
    raw = str(given).strip()
    if re.match(r'^[A-Za-z]:[\\/]|^/', raw):
        path = Path(raw).resolve()
        root = Path(work).resolve()
        if root not in path.parents:
            raise Bad(f'{what} {raw} 在项目文件夹外面，不读。把它复制进项目，或用 sources add 把它所在的文件夹接进项目，再用项目里的相对路径。')
        raw = path.relative_to(root).as_posix()
    return inside(work, raw, what=what)[1]


def clean(name):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', str(name)).strip(' ._')
    return name[:60] or '字幕'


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


def out_path(work, stem, ext, to=OUT):
    """时间线/处理过的素材/ 下一个还没有的文件名：同名的已经有了就加 _2、_3，从不盖掉已有的（它可能已经放在时间线上）。"""
    stem = clean(stem)
    folder = own_folder(work, to)
    n = 1
    while True:
        name = f'{stem}{"" if n == 1 else "_" + str(n)}{ext}'
        if not (folder / name).exists():
            return f'{to}/{name}', folder / name
        n += 1


# ---------- 时间 ----------

def secs(x):
    return f'{x:.3f}'.rstrip('0').rstrip('.') or '0'


def parse_time(text, what='时间'):
    """秒（12.5）、分:秒（1:02.5）、时:分:秒（00:01:02,500）都认。"""
    raw = str(text).strip().replace(',', '.')
    value = None
    try:
        if re.fullmatch(r'-?\d+(?:\.\d+)?', raw):
            value = float(raw)
        m = re.fullmatch(r'(?:(\d+):)?(\d{1,2}):(\d{1,2}(?:\.\d+)?)', raw)
        if m:
            value = int(m[1] or 0) * 3600 + int(m[2]) * 60 + float(m[3])
    except (ValueError, OverflowError):
        value = None
    if value is not None and not math.isfinite(value):
        raise Bad(f'{what} 写的数太大了，你写的是 {str(text)[:20]}…。')
    if value is not None and value < 0 and what != '--tone-offset':   # 只有底下视频的偏移可以是负的，别的时间都从 0 秒起
        raise Bad(f'{what} 不能是负数，时间从 0 秒起算，你写的是 {text!r}。')
    if value is not None:
        return value
    raise Bad(f'{what} 要写成秒（12.5）或 时:分:秒（00:00:12,500），你写的是 {text!r}。')


def rate(v):
    """帧率写成 Fraction：23.976 认成 24000/1001，29.97 认成 30000/1001。"""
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


# ---------- 时间线画布 ----------

def is_episode(path):
    """时间线文件夹里的这个 json 是一集的时间线（有 tracks）吗；样式文件、备份说明这类不算。"""
    try:
        doc = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and isinstance(doc.get('tracks'), list)


def canvas_from(work, ep, size, fps):
    """(宽, 高, 帧率, 说明, 集名)：--ep 写了照那一集；没写、项目里正好一集，照那一集；--size、--fps 写了盖过；都没有 1920×1080、30 帧。"""
    w, h, f, why = 1920, 1080, Fraction(30), '没有指定集，用 1920×1080、30 帧/秒'
    name = None
    folder = Path(work) / DIR
    if ep:
        name = ep.replace('\\', '/').strip().strip('/')
        name = name[len(DIR) + 1:] if name.startswith(DIR + '/') else name
        name = name[:-5] if name.lower().endswith('.json') else name
        if not name or '/' in name or name.startswith('.'):
            raise Bad(f'集名写错了：{ep!r}。集名就是 {DIR}/ 里的文件名，不带 .json，比如 第1集。')
        if not (folder / f'{name}.json').is_file():
            have = sorted(p.stem for p in folder.glob('*.json') if not p.name.endswith(('.live.json', '.busy.json')) and is_episode(p)) if folder.is_dir() else []
            raise Bad(f'没有 {DIR}/{name}.json。' + (f'现有的集：{"、".join(have[:12])}。' if have else '先用 cut new 建一集。'))
    elif folder.is_dir():
        eps = [p for p in sorted(folder.glob('*.json')) if not p.name.endswith(('.live.json', '.busy.json')) and is_episode(p)]
        if len(eps) == 1:
            name = eps[0].stem
    if name:
        try:
            doc = json.loads((folder / f'{name}.json').read_text(encoding='utf-8'))
            cv = doc.get('canvas') or {}
            w, h, f = int(cv.get('width') or 1920), int(cv.get('height') or 1080), rate(cv.get('fps') or 30)
            why = f'照 {name} 的画布 {w}×{h}、{show_rate(f)} 帧/秒'
        except (OSError, ValueError, TypeError, AttributeError):
            if ep:
                raise Bad(f'{DIR}/{name}.json 读不出来。用 cut show {name} 看看它坏没坏。')
            name = None
    if size:
        m = re.fullmatch(r'(\d{2,5})[x×*](\d{2,5})', size.strip().lower())
        if not m:
            raise Bad(f'--size 写成 1920x1080 这样，你写的是 {size!r}。')
        w, h = int(m[1]), int(m[2])
        why = f'画布 {w}×{h}（--size 指定）'
    if fps:
        try:
            f = rate(fps)
        except (ValueError, ZeroDivisionError, OverflowError):
            raise Bad(f'--fps 要写一个数，比如 30 或 23.976，你写的是 {fps!r}。')
        if not 1 <= f <= 240:
            raise Bad('--fps 要在 1 到 240 之间。')
        why += f'，{show_rate(f)} 帧/秒（--fps 指定）'
    if not (64 <= w <= 8192 and 64 <= h <= 8192):
        raise Bad(f'画布 {w}×{h} 太小或太大（64 到 8192）。')
    return w, h, f, why, (name or '集名')


# ---------- 字体 ----------

DEFAULT_FONTS = {'regular': ('msyh.ttc', 'PingFang.ttc', 'NotoSansCJK-Regular.ttc', 'NotoSansSC-VF.ttf', 'simhei.ttf', 'Hiragino Sans GB.ttc'),
                 'bold': ('msyhbd.ttc', 'PingFang.ttc', 'NotoSansCJK-Bold.ttc', 'NotoSansSC-VF.ttf', 'simhei.ttf', 'Hiragino Sans GB.ttc')}
if sys.platform == 'darwin':   # 冬青黑体每台都有、打得开；苹方在新系统上不一定有，排在后面
    DEFAULT_FONTS = {'regular': ('Hiragino Sans GB.ttc', 'STHeiti Light.ttc', 'PingFang.ttc', 'Songti.ttc', 'Arial Unicode.ttf'),
                     'bold': ('Hiragino Sans GB.ttc', 'STHeiti Medium.ttc', 'PingFang.ttc', 'Songti.ttc', 'Arial Unicode.ttf')}
FONT_EXAMPLE = 'Songti.ttc' if sys.platform == 'darwin' else 'msyh.ttc'


def system_fonts():
    """系统字体文件夹（只读）。"""
    out = []
    if sys.platform == 'win32':
        out.append(Path(os.environ.get('SystemRoot') or os.environ.get('WINDIR') or 'C:/Windows/') / 'Fonts')
    elif sys.platform == 'darwin':
        out += [Path('/System/Library/Fonts'), Path('/System/Library/Fonts/Supplemental'), Path('/Library/Fonts'), *([Path(os.environ['CREATOR_USER_FONTS'])] if os.environ.get('CREATOR_USER_FONTS') else [])]   # 用户自己装的字体在哪由核心告诉（core/onmac.py 的 for_plugins）
        out += sorted(Path('/System/Library/AssetsV2').glob('com_apple_MobileAsset_Font*'))   # 苹方、楷体这些系统按需下载的，新系统放在这里，不一定有
    else:
        out += [Path('/', 'usr', 'share', 'fonts'), Path('/', 'usr', 'local', 'share', 'fonts')]
    return [p for p in out if p.is_dir()]


def font_file(work, given, bold=False):
    """字体文件的绝对路径。given 空着用系统中文黑体；写了就先在项目里找，再在系统字体文件夹里按文件名找。找不到照实说。"""
    if given:
        raw = str(given).replace('\\', '/')
        if not re.match(r'^[A-Za-z]:|^/', raw):
            cand = (Path(work) / raw).resolve()
            if cand.is_file() and Path(work).resolve() in cand.parents and not _internal(cand.relative_to(Path(work).resolve()).parts):
                return cand
        elif Path(raw).is_file() and any(f in Path(raw).resolve().parents for f in map(Path.resolve, system_fonts())):
            return Path(raw)
        for folder in system_fonts():
            for p in (folder / Path(raw).name, *folder.rglob(Path(raw).name)):
                if p.is_file():
                    return p
        raise Bad(f'找不到字体文件 {given}。写项目里的相对路径（先把字体文件复制进项目），或系统字体文件夹里的文件名（比如 {FONT_EXAMPLE}）。字体文件不放进软件。')
    for name in DEFAULT_FONTS['bold' if bold else 'regular']:
        for folder in system_fonts():
            p = folder / name
            if p.is_file():
                return p
    raise Bad('这台电脑的系统字体文件夹里找不到中文黑体。用样式里的 font 指一个字体文件（项目里的相对路径）。')


# ---------- 透明短片：ProRes 4444（显卡编码器做不了透明；ProRes 是透明叠加层的格式）----------

def mov_args():
    return ['-c:v', 'prores_ks', '-profile:v', '4', '-pix_fmt', 'yuva444p10le', '-vendor', 'apl0', '-an']


class Mov:
    """把一帧帧 RGBA（straight alpha）交给 ffmpeg 编成 ProRes 4444 的 mov。写到 .part 里，成了才改名。超过 WAIT 秒就停掉。"""

    def __init__(self, path, width, height, fps, wait=None):
        self.path, self.count, self.timed_out = Path(path), 0, False
        fd, name = tempfile.mkstemp(dir=self.path.parent, suffix='.part.mov')
        os.close(fd)
        self.part = Path(name)
        cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', f'{width}x{height}',
               '-r', f'{fps.numerator}/{fps.denominator}', '-i', '-', *mov_args(), str(self.part)]
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=HIDE)
        except OSError as error:
            self.part.unlink(missing_ok=True)
            if not isinstance(error, FileNotFoundError):
                raise
            raise Bad('这台电脑找不到 ffmpeg。字幕要用 ffmpeg 编成透明短片，装好并放进 PATH 再试。')
        self.wait = wait or WAIT
        self.timer = threading.Timer(self.wait, self.kill)
        self.timer.daemon = True
        self.timer.start()

    def kill(self):
        self.timed_out = True
        try:
            self.proc.kill()
        except OSError:
            pass

    def put(self, rgba, times=1):
        for _ in range(times):
            try:
                self.proc.stdin.write(rgba)
            except (BrokenPipeError, OSError):
                self.fail()
            self.count += 1

    def fail(self):
        err = b''
        try:
            err = self.proc.stderr.read() if self.proc.stderr else b''
        except OSError:
            pass
        timed = self.timed_out
        self.abort()
        if timed:
            raise Bad(f'编码超过 {self.wait} 秒没做完，停下了（机器忙时 ffmpeg 会排队）。把这一段拆短一点（--from、--to），或者等机器空下来再做。')
        raise Bad(f'编码没成功：{tail(err)}')

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            err = self.proc.stderr.read()
            code = self.proc.wait(timeout=60)
        except (subprocess.TimeoutExpired, OSError):
            self.abort()
            raise Bad('编码收尾超时，停下了。')
        finally:
            self.timer.cancel()
        self.proc.stderr.close()
        if self.timed_out:
            self.abort()
            raise Bad(f'编码超过 {self.wait} 秒没做完，停下了。把这一段拆短一点（--from、--to）。')
        if code:
            self.part.unlink(missing_ok=True)
            raise Bad(f'编码没成功：{tail(err)}')
        target = self.path
        n = 1
        while True:
            try:
                if os.name == 'nt':
                    self.part.rename(target)
                else:
                    try:
                        os.link(self.part, target)
                    except FileExistsError:
                        raise
                    except OSError:   # 苹果上 exFAT 的移动硬盘、网络盘做不了硬链接：先占住名字，再把写好的换上去
                        if sys.platform != 'darwin':
                            raise
                        os.close(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
                        self.part.replace(target)
                    self.part.unlink(missing_ok=sys.platform == 'darwin')
                self.path = target
                break
            except FileExistsError:
                n += 1
                target = self.path.with_name(f'{self.path.stem}_{n}.mov')

    def abort(self):
        self.timer.cancel()
        try:
            self.proc.kill()
            self.proc.stdin.close()
            self.proc.wait(timeout=20)
            self.proc.stderr.close()
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            self.part.unlink(missing_ok=True)
        except OSError:
            pass


def frame_count(seconds, fps):
    """这么多秒要几帧（向上取整，至少一帧）。"""
    n = Fraction(seconds).limit_denominator(100000) * fps
    return max(1, -int(-n // 1))


def band_y(top, height, canvas_h):
    """一条全宽的带子（顶在 top 像素、高 height）放回原位的 y：时间线的 y 以画布中心为 0、向上为正，1 是半个画布高。"""
    return ((canvas_h / 2) - (top + height / 2)) / (canvas_h / 2)


def quoted(value):
    s = str(value)
    return '"' + s + '"' if re.search(r"[\s&|()<>^']", s) else s


def place_cmd(ep, rel, at, dur, y, track='字幕轨编号', keys=''):
    """放进时间线的 cut 命令。这段透明片和画布一样宽（只裁了上下），x 不用动，y 把它放回原来的高度。"""
    y_text = f'{y:.6f}'.rstrip('0').rstrip('.')
    y_text = '0' if y_text in ('', '-0') else y_text
    return f'cut add {quoted(ep)} {quoted(rel)} --track {quoted(track)} --at {secs(at)} --dur {secs(dur)}' + (f' y={y_text}' if y_text != '0' else '') + keys
