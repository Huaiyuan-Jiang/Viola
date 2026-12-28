"""一件后期活。读这件活的 活.json（原片、哪一段、意图），按帧读原片，把改好的帧合回去、配声音、编码成 成片.mp4。

两种做法：
- job.each(fix)：逐帧改像素。fix 拿到一帧（只动框里的活拿到的是框外多一圈边的那一块），原地改或返回新的一帧。
  只动框里时，软件只把框里那块合回原帧，框外的像素直接来自原片解码，一个都不经过你的代码。
- job.filter(vf=…) 或 job.filter(complex=…)：一条 ffmpeg 滤镜，调色、文字、转场、变速、稳定、抠像都走这条。
声音照 活.json 的意图配：不变就是原片这一段的声音，换成就是说好的那段，静音就是静音。
"""
import array
import atexit
import copy
import errno
import hashlib
import json
import math
import os
import pathlib
import uuid
import re
import subprocess
import sys
import threading
import time
from fractions import Fraction

from . import media
from .frame import Frame
from .media import PostError
from . import track as tracking


# 软件自己接在用户滤镜图前后的标签：起用户不会用的名字，用户图里叫 [a]、[vout] 的标签不会和它们撞上
AUDIO, VIDEO = 'postkit_a', 'postkit_v'


def _sha(path):
    whole = hashlib.sha256()
    with open(path, 'rb') as file:
        while part := file.read(1 << 20):
            whole.update(part)
    return whole.hexdigest()


RUNS = '开跑.json'
_LIVE = {}   # 这个进程里正在跑的：{开跑记录在哪: 这一次的标记}


def _kept(path):
    try:
        got = json.loads(path.read_text(encoding='utf-8'))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _keep(path, data, *, required=False):
    """先写旁边再换名：断电、盘满了也不会留下半份。开跑那一笔必须记成，结尾没记成就留着没有下文的记录。"""
    half = path.with_name(f'.{path.name}.{os.getpid()}.写到一半')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        half.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        for left in range(5, -1, -1):
            try:
                os.replace(half, path)
                return
            except PermissionError:   # 别的程序正好在读它
                if not left:
                    raise
                time.sleep(0.05)
    except OSError as exc:
        try:
            half.unlink(missing_ok=True)
        except OSError:
            pass
        if required:
            raise PostError(f'没能保存这次后期的记录，处理还没有开始，没有动任何画面。{exc.strerror or exc}。请检查磁盘空间和草稿文件夹的写入权限，再试一次。') from exc


def _broke(path, n, stamp=None):
    """这个程序要退了，这一次还没做成：补上「断」。后来又跑过的（换编码器从头再来的那一遍）不动它。"""
    run = _kept(path)
    if run.get('n') == n and not run.get('end') and (stamp is None or run.get('stamp') == stamp):
        _keep(path, dict(run, end='断'))


def _beat(path, n, stamp=None):
    """还在跑的时候隔一阵碰一下记录的时间：窗口靠它认出这一件正在跑，进程号会给别的程序用，光看它不准。"""
    while True:
        time.sleep(BEAT)
        try:
            run = _kept(path)
            if run.get('n') != n or run.get('end') or run.get('stamp') != stamp:
                return
            os.utime(path)
        except OSError:
            pass


BEAT = 20


def graph_ends(graph):
    """一张 ffmpeg 滤镜图里最后出来、没再接到别处的标签（按出现先后）。引号里的字和反斜杠转义的逗号、分号不算。
    和 ffmpeg 一样：引号里的反斜杠不算转义，标签两头的空格不算。"""
    parts, cur, quoted, escaped = [], [], False, False
    for ch in graph:
        if escaped:
            escaped = False
        elif ch == '\\' and not quoted:
            escaped = True
        elif ch == "'":
            quoted = not quoted
        elif ch in ',;' and not quoted:
            parts.append(''.join(cur))
            cur = []
            continue
        cur.append(ch)
    parts.append(''.join(cur))
    ins, outs = set(), []
    for part in parts:   # 每个滤镜：名字前面的标签是进，参数后面的标签是出
        head = re.match(r'\s*(?:\[[^\]]*\]\s*)*', part)
        ins.update(x.strip() for x in re.findall(r'\[([^\]]*)\]', head.group(0)))
        tail = re.search(r'(?:\[[^\]]*\]\s*)*$', part[head.end():])
        outs += [x.strip() for x in re.findall(r'\[([^\]]*)\]', tail.group(0))]
    return [x for x in dict.fromkeys(outs) if x not in ins]


class Job:
    fill = None   # 这一段帧不匀，或者有放着不动的时候：开头放着的是原片哪一刻的一帧。平常的视频没有

    def __init__(self, where):
        """where：这件活的文件夹，或它里面的一个文件（脚本里写 __file__）。"""
        here = pathlib.Path(where).resolve()
        self._wrote = _sha(here) if here.is_file() and here.name == '做.py' else ''   # 软件只认 做.py，另写的脚本不记； 这一趟用的脚本是哪一份：做出成片以后和成片一起记下（_mark）
        self._script = here if self._wrote else None
        folder = here if here.is_dir() else here.parent
        while not (folder / '活.json').is_file():
            # 新的活：做.py 在草稿区 <项目>/.creator/scratch/后期/<编号>/，活.json 和成片在用户看得到的 <项目>/后期/<编号>/
            drafts = folder.parents
            if len(drafts) > 3 and (folder.parent.name, drafts[1].name, drafts[2].name) == ('后期', 'scratch', '.creator') and                     (drafts[3] / '后期' / folder.name / '活.json').is_file():
                folder = drafts[3] / '后期' / folder.name
                break
            if folder.parent == folder or folder.name == '后期':
                raise PostError(f'{where} 不在一件后期活的文件夹里（找不到 活.json）。先用 post new 建一件活。')
            folder = folder.parent
        self.folder = folder
        self._asked, self.spec = _sha(folder / '活.json'), json.loads((folder / '活.json').read_text(encoding='utf-8-sig'))
        self.project = folder.parent.parent
        self.scratch = self.project / '.creator' / 'scratch' / '后期' / folder.name   # 这件活的中间文件放这里：不放项目最外层，也不放用户看得到的 后期/
        src, rng = self.spec['source'], self.spec['range']
        self.source, self.output = self._inside(src['file'], '原片'), self._inside(self.spec['output'], '成片')
        if self.output.parent != self.folder.resolve():
            raise PostError(f'活.json 里成片的位置 {self.spec["output"]} 不在这件活的文件夹里；成片只能是 {self.folder.name}/成片.mp4。')
        self.fps, self.first, self.n = Fraction(src['fps']), float(rng['first']), int(rng['frames'])
        self.fill = float(rng['fill']) if rng.get('fill') is not None else None
        self.width, self.height = int(src['width']), int(src['height'])
        self.matrix, self.range, self.tags = src.get('matrix', 'bt601'), src.get('range', 'limited'), src.get('tags', {})
        self.has_audio, self.start = bool(src.get('audio')), float(src.get('start', 0))
        self.audio_streams = int(src.get('audio_streams', 1 if self.has_audio else 0))
        bg = self.spec.get('background')
        if bg and _sha(self._inside(bg['file'], '背景')) != bg['sha256']:
            raise PostError('背景视频已经变化，请重新抠像。')
        self.intent = self.spec['intent']
        self.boxes = [list(map(int, b)) for b in self.intent.get('boxes') or []]
        self.duration = self.n / self.fps
        self.times = [self.first + k / self.fps for k in range(self.n)]
        self.warnings = []
        self._run = self._begin() if self._wrote else 0

    def _inside(self, rel, what):
        """活.json 里的一个路径：按真实路径要在项目文件夹里。"""
        top = self.project.resolve()
        path = (top / rel).resolve()
        if top not in path.parents:
            raise PostError(f'活.json 里{what}的位置 {rel} 在项目文件夹外面，工具包不读也不写那里。')
        return path

    @property
    def raw(self):
        """没遮过的那一份，同样这几帧。前面打过码、去过水印的，软件把素材换成了带着码的那份（活.json 的 carried），这件活做的是它；
        认脸、跟踪、量东西要在没遮的画面上才准，用 job.raw.read(…)、job.raw.track(…)。只拿来量，不要把它的画面写进成片。没换过素材的就是 job 自己。"""
        was = self.spec.get('carried')
        if not was:
            return self
        got, src, rng = copy.copy(self), was['source'], was['range']
        got.spec = {k: v for k, v in self.spec.items() if k != 'carried'}
        got.source, got.start, got.first = self._inside(src['file'], '原片'), float(src.get('start', 0)), float(rng['first'])
        got.fill = float(rng['fill']) if rng.get('fill') is not None else None
        got.matrix, got.range, got.tags = src.get('matrix', 'bt601'), src.get('range', 'limited'), src.get('tags', {})
        got.times = [got.first + k / self.fps for k in range(self.n)]
        return got

    def _raw_in(self, graph, at):
        """滤镜图里写了 [raw] 的（没遮过的那一份的同一段，照它抠形状用）：(额外的输入, 图前面加的那一段)。at 是它排在第几个输入。"""
        if '[raw]' not in graph:
            return [], ''
        raw = self.raw
        return raw._src(), f'[{at}:v:0]{raw._select()},settb=AVTB[raw];'

    # ---- 原片怎么进来 ----
    def _src(self):
        at = media.early(self.source, (self.first if self.fill is None else min(self.first, self.fill)) - self.start)
        if at < 0.0005:   # 从头读就不跳：跳到 0 秒会落在第一个画面上，画面比声音晚开始的，前面那一小段声音就丢了；新版 ffmpeg 连 -ss 0 都会丢掉第一包声音（AAC 二十几毫秒），成片的声音就早了
            return ['-copyts', '-i', str(self.source)]
        return ['-ss', f'{at:.3f}', '-copyts', '-i', str(self.source)]

    def _held(self):
        """帧不匀、有放着不动的时候：照固定帧率排好，每一格放的是那一刻正显示着的那一帧（时间戳按毫秒存的，差 1.2 毫秒以内算到了），
        没有新帧就接着放它，补满 n 帧。软件检查时取原片的帧，用的是同一句。"""
        return (f"setpts=PTS-({self.first + 0.0012:.6f})/TB,fps={self.fps.numerator}/{self.fps.denominator}:start_time=0:round=up,"
                f"tpad=stop_mode=clone:stop=-1,trim=end_frame={self.n},settb={self.fps.denominator}/{self.fps.numerator},setpts=N")

    def _shown(self):
        return f"select='gte(t,{self.fill - 0.0005:.6f})'"

    def _select(self):
        half = 1 / (4 * self.fps)
        last = self.first + (self.n - 1) / self.fps
        if self.fill is not None:
            return f'{self._shown()},{self._held()}'
        return f"trim=end={last + 4 * half:.6f},select='between(t,{self.first - half:.6f},{last + half:.6f})',settb={self.fps.denominator}/{self.fps.numerator},setpts=N"

    def _color(self, way):
        return f'scale={way}_color_matrix={self.matrix}:{way}_range={"pc" if self.range == "full" else "tv"}'

    def _as_source(self):
        """把原片的色彩标签放回画面：scale、overlay 会按自己的转换给画面写标签（新版 ffmpeg 连原片没写的也写上，或者改掉原片写的），编码器照着写进成片，
        播放器就按另一套颜色放。原片写了什么就是什么，没写的写 unknown（成片里就没有这一项）。只改标签，不动像素。"""
        t = {k: self.tags.get(k, 'unknown') for k in ('color_range', 'color_primaries', 'color_transfer', 'color_space')}
        t['color_range'] = 'pc' if self.range == 'full' else t['color_range']   # yuvj420p 的原片只靠像素格式说自己是全范围
        return f'setparams=range={t["color_range"]}:color_primaries={t["color_primaries"]}:color_trc={t["color_transfer"]}:colorspace={t["color_space"]}'

    def area(self, area='box', margin=16):
        """要读的那一块 [x, y, w, h]：'box' 是意图里的框（几个框取并起来）外加 margin 像素的边，'full' 是整张画面，也可以直接给 [x, y, w, h]。
        都按 2 像素对齐（4:2:0 的颜色两个像素一组），不超出画面。"""
        if area == 'full':
            return [0, 0, self.width, self.height]
        if area == 'box':
            if not self.boxes:
                raise PostError('这件活的意图里没有框（where 不是 box）。整张画面用 area="full"，或者重新 post new 时写 --where 框。')
            x0, y0 = min(b[0] for b in self.boxes) - margin, min(b[1] for b in self.boxes) - margin
            x1, y1 = max(b[0] + b[2] for b in self.boxes) + margin, max(b[1] + b[3] for b in self.boxes) + margin
        else:
            x0, y0, x1, y1 = area[0], area[1], area[0] + area[2], area[1] + area[3]
        x0, y0 = max(0, int(x0) // 2 * 2), max(0, int(y0) // 2 * 2)
        x1, y1 = min(self.width, -(-int(x1) // 2) * 2), min(self.height, -(-int(y1) // 2) * 2)
        if x1 <= x0 or y1 <= y0:
            raise PostError(f'这一块 {area} 不在画面里（画面是 {self.width}x{self.height}）。')
        return [x0, y0, x1 - x0, y1 - y0]

    def read(self, area='box', margin=16):
        """按顺序一帧帧给出这一段的画面（Frame，RGB），只解码要的那一块。少一帧多一帧都报错。"""
        x, y, w, h = self.area(area, margin)
        vf = f'{self._select()},{self._color("in")},format=rgb24,crop={w}:{h}:{x}:{y}'
        yield from self._read_frames((x, y, w, h), vf, 'rgb24', 3)

    def _read_frames(self, region, vf, fmt, channels):
        x, y, w, h = region
        proc = media.start(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', *self._src(), '-map', '0:v:0', '-vf', vf,
                            '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', fmt, '-'], stdout=True)
        size, k = w * h * channels, 0
        watch = media.Watch(proc)   # 解码卡住太久就结束它；错误输出边跑边收，不会因为管道满了卡住
        try:
            while True:
                watch.waiting()
                buf = proc.stdout.read(size)
                if not buf:
                    proc.wait()
                    break
                watch.alive()
                if len(buf) < size or k >= self.n:
                    raise PostError(f'读原片时帧数不对（第 {k} 帧）。原片可能是可变帧率，或者在这一段损坏了。')
                yield Frame(w, h, buf, channels, x, y, k, self.times[k])
                k += 1
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.stdout.close()
            proc.wait()
            err = watch.done()
        if watch.stalled:
            raise PostError(f'读原片卡住了 {watch.limit} 秒没动，停掉了。{err.strip()[:200]}')
        if proc.returncode:
            raise PostError(f'读原片没成：{err.strip()[:200]}')
        if k != self.n:
            raise PostError(f'从原片读出 {k} 帧，这一段应该是 {self.n} 帧。{err.strip()[:200]}')

    def _audio(self, first_extra, af=None, source_input=0):
        """(额外的输入, 声音那一段滤镜, 出来的标签)。照意图：不变是原片这一段（原片有几条音轨就留几条），换成是说好的文件，静音是静音。"""
        sound, dur = self.intent.get('sound', {'mode': '不变'}), float(self.duration)
        mode = sound.get('mode', '不变')
        if af and mode == '不变':
            raise PostError('意图里写的是声音不变，却给了 af（会改声音）。要改声音就重新 post new，--sound 写 任意 或 换成。')
        tail = f',{af}' if af else ''
        speed = self._speed()
        if speed != 1 and af and re.fullmatch(r'atempo=\d*\.?\d+(?:,atempo=\d*\.?\d+)*', af):
            if not math.isclose(math.prod(float(f[7:]) for f in af.split(',')), speed, rel_tol=1e-6):
                raise PostError('atempo 的总倍数与声明的变速倍数不一致。')
            tail += f',apad=whole_dur={dur / speed:.9f},atrim=duration={dur / speed:.9f}'
        if mode == '换成':
            at = float(sound.get('at', 0))
            graph = (f'[{first_extra}:a:0]atrim=start={at:.6f}:duration={dur:.6f},asetpts=PTS-STARTPTS,apad=whole_dur={dur:.6f},'
                     f'afade=t=in:d=0.01,afade=t=out:st={max(0.0, dur - 0.01):.6f}:d=0.01{tail}[{AUDIO}]')
            return ['-i', str(self._inside(sound['file'], '换成的声音'))], graph, [AUDIO]
        if mode == '静音':
            return [], f'anullsrc=r=48000:cl=stereo,atrim=duration={dur / speed:.6f}[{AUDIO}]', [AUDIO]
        if not self.has_audio:
            return [], None, []
        labels = [AUDIO] + [f'{AUDIO}{k}' for k in range(1, self.audio_streams)]
        graph = ';'.join(f'[{source_input}:a:{k}]{self._sound()}{tail}[{label}]'
                         for k, label in enumerate(labels))
        return [], graph, labels

    def _sound(self):
        """原片这一段的声音，从这一段开头起算。帧不匀、画面晚开始的：照这一段的开头对时间，不照读到的第一个样本，开头缺的补静音。"""
        end = self.first + float(self.duration)
        zero = 'asetpts=PTS-STARTPTS' if self.fill is None else f'asetpts=PTS-({self.first:.6f})/TB,aresample=async=1:first_pts=0'
        return f'atrim=start={self.first:.6f}:end={end:.6f},{zero}'

    def _speed(self):
        t = self.intent.get('time') or {}
        x = float(t.get('x', 1)) if t.get('mode') == '变速' else 1.0
        return x if x > 0 else 1.0

    def _steady(self):
        """按原片帧率重排一次，收尾的时间戳先改正：旧抠像图交给 fps 的结束时间可能停在末帧开头（6.1），或串用另一路时间基（8.0.1）、一直往后补帧。"""
        step = float(1 / self.fps) / self._speed()
        gap = max(60 if (self.intent.get('time') or {}).get('mode') == '任意' else 1, float(self.duration), self.n * step)
        return f"settb=AVTB,setpts='if(lte(PTS,PREV_INPTS)+gt(T-PREV_INT,{gap:.9f}),PREV_INPTS+{step:.9f}/TB,PTS)',fps={self.fps}"

    def _encode(self, inputs, graph, audio_graph, extra_audio_inputs, labels=(AUDIO,), restore_colour=False, retime=True, src='v'):
        name, args = media.encoder(self.width, self.height)
        temp = self.output.with_name(self.output.stem + '.' + uuid.uuid4().hex + '.写到一半' + self.output.suffix)
        if temp.resolve() == self.source.resolve() or self.output.resolve() == self.source.resolve():
            raise PostError('成片的位置和原片是同一个文件，软件不会覆盖原片。')
        self.output.parent.mkdir(parents=True, exist_ok=True)
        filters = [self._steady()] if retime else []
        tags = self.tags
        if restore_colour:
            # RGB filters can return full-range RGB. Restore the source matrix,
            # range and stream tags before passing the pictures to the encoder.
            filters += [self._color("out"), 'format=yuv420p']
            # scale writes its conversion matrix as a frame tag even when
            # the source left that tag blank. Reset it on the frame itself.
            # Newer ffmpeg also takes primaries and transfer from the frame, and
            # pictures piped in as raw RGB (each, whole frame) carry neither.
            names = dict(colorspace="color_space", color_primaries="color_primaries", color_trc="color_transfer")
            filters += ["setparams=" + ":".join(f'{k}={tags.get(v, "unknown")}' for k, v in names.items())]
            tags = {'color_space': 'unknown', **tags}
        if name == 'h264_qsv' and self.range == 'full':
            # 英特尔核显的编码器只收 nv12。给它 yuv420p，ffmpeg 会自己插一道转换，6.1（软件自带的那份）在那里把全范围压成窄范围：黑 0 变 16、白 255 变 235，
            # 成片却照旧标全范围，整片发灰、检查打回；8.0 以后不压。所以这里自己转好再交：两头写同一套矩阵和范围，再把原片的标签放回去
            filters += [f'{self._color("in")}:{self._color("out").partition("=")[2]}', 'format=nv12', self._as_source()]
        graph += f';[{src}]{",".join(filters) or "null"}[{VIDEO}]' + (';' + audio_graph if audio_graph else '')
        cmd = ['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-y', *inputs, *extra_audio_inputs, '-filter_complex', graph,
               '-map', f'[{VIDEO}]', *([x for label in labels for x in ('-map', f'[{label}]')] + ['-c:a', 'aac', '-b:a', '192k', '-ar', '48000'] if audio_graph else []),
               '-c:v', name, *args, *media.color_args(tags), '-fps_mode', 'cfr', '-r', f'{self.fps.numerator}/{self.fps.denominator}',
               '-movflags', '+faststart', str(temp)]
        return name, temp, cmd

    def _finish(self, proc_or_code, temp, err, name):
        if proc_or_code:
            temp.unlink(missing_ok=True)
            raise PostError(f'编码没成（{name}）：{err.strip()[-400:]}{self._tried(name)}')
        before = self.output.is_file()   # 换掉以前就有成片：这一次是重跑
        try:
            os.replace(temp, self.output)
        except OSError as error:   # 成片正被别的程序开着（播放器、检查）
            temp.unlink(missing_ok=True)
            raise PostError(f'编好了，但换不上 成片.mp4（{error}）：先关掉正在放它的程序，再运行一次。')
        self._mark(before)
        old = media.skipped()
        return dict(output=str(self.output), frames=self.n, encoder=name, warnings=self.warnings[:5], **(dict(switched=list(old)) if old else {}))

    @staticmethod
    def _tried(name):
        old = [x for x in media.skipped() if x != name]
        return f'。前面用 {"、".join(old)} 也是编到一半出错' if old else ''

    def _next(self, name, code, err):
        """编码器自己断了、还有别的能用：记下它不再用，回真。指定了用哪个编码器的（POSTKIT_ENCODER）不换。"""
        if os.environ.get('POSTKIT_ENCODER') or not media.broke(name, code, err):
            return False
        before = os.environ.get('POSTKIT_SKIP')
        media.skip(name)
        try:
            media.encoder(self.width, self.height)
            return True
        except PostError:   # 没有别的了：照原来的说没做成
            os.environ.pop('POSTKIT_SKIP') if before is None else os.environ.update(POSTKIT_SKIP=before)
            return False

    def _afresh(self):
        """逐帧改的换了编码要从头做：前面几帧留在 fix 里的东西（跟踪、平滑）不能带进第二遍，所以整个 做.py 另起一遍，它做完就用它的结果。"""
        main = getattr(sys.modules.get('__main__'), '__file__', None)
        if not self._script or not main or pathlib.Path(main).resolve() != self._script:
            return
        args = getattr(sys, 'orig_argv', None) or [sys.executable, '-X', 'utf8', str(self._script), *sys.argv[1:]]
        done = subprocess.run([sys.executable, *args[1:]], capture_output=True, stdin=subprocess.DEVNULL, creationflags=media.HIDE)
        for stream, data in ((sys.stdout, done.stdout), (sys.stderr, done.stderr)):
            stream.write(data.decode('utf-8', 'replace').replace('\r\n', '\n'))
            stream.flush()
        raise SystemExit(done.returncode)

    # ---- 开跑记录 ----
    # 每跑一次 做.py，一开头就在草稿区记一笔：这是第几次、做的是哪一种、照的是哪份脚本哪一版 活.json。做成了补上「成」，出错停了补上「断」；软件被关、断电来不及补的，留着一笔没有下文的。
    # 做.py 一个字没改、原样再跑又断了的，只有这里看得出又要过一次（plugins/cut/masked.py 的 _run、shell/cut/post-undone.cjs 的 runOf 读它）。成片是照哪一份做的，照旧记在 脚本.json。
    def _begin(self):
        """先记下这一次。即使计数丢了又从头数，也能靠 stamp 分清两次。"""
        note, pool = self.scratch / RUNS, sys.modules.get('multiprocessing.process')
        if pool and (pool.parent_process() or getattr(pool.current_process(), '_inheriting', False)):   # 做.py 自己开了几个进程一起算，每个一开头都会把 做.py 读一遍：不是又跑了一次
            return 0
        last = _kept(note)
        if str(note) in _LIVE and last.get('stamp') == _LIVE[str(note)] and last.get('n') and not last.get('end'):
            self._stamp = last['stamp']   # 同一趟里又建了一个 Job
            return last['n']
        n = max([int(self.output.is_file())] + [d[k] for d, k in ((last, 'n'), (_kept(self.scratch / '脚本.json'), 'runs')) if isinstance(d.get(k), int)]) + 1
        self._stamp = os.urandom(8).hex()
        _keep(note, dict(n=n, stamp=self._stamp, note=str(self.spec.get('note') or ''), what=str(self.intent.get('what') or ''),
                         script=self._wrote, spec=self._asked, at=time.time(), pid=os.getpid(), end=''), required=True)
        _LIVE[str(note)] = self._stamp
        atexit.register(_broke, note, n, self._stamp)
        threading.Thread(target=_beat, args=(note, n, self._stamp), daemon=True).start()
        return n

    def _mark(self, before):
        """记下这份成片是哪一份脚本、照哪一版 活.json 做的、做过几次：软件靠它认脚本后来改过没重跑，不比文件时间（网盘同步、解压会弄乱）。
        before：以前就有成片。以前的版本没有这个记录，那一份也算一次，不然头一回重跑会当成没重跑过。记不下来不要紧。"""
        if not self._wrote:
            return
        note, runs = self.scratch / '脚本.json', int(before)
        try:
            runs = max(runs, int(json.loads(note.read_text(encoding='utf-8')).get('runs', 0)))
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        try:
            note.parent.mkdir(parents=True, exist_ok=True)
            note.write_text(json.dumps(dict(script=self._wrote, spec=self._asked, film=_sha(self.output), runs=runs + 1)), encoding='utf-8')
        except OSError:
            pass
        run = _kept(self.scratch / RUNS)
        if self._run and run.get('n') == self._run and run.get('stamp') == self._stamp:   # 做的工夫又开跑了一次的，那一次还没有下文，不动它
            _keep(self.scratch / RUNS, dict(run, end='成'))
        if self._run and _LIVE.get(str(self.scratch / RUNS)) == self._stamp:
            _LIVE.pop(str(self.scratch / RUNS), None)

    # ---- 逐帧改 ----
    def each(self, fix, area='box', margin=16, af=None):
        """逐帧改：fix(frame) 原地改这一帧，或返回改好的一帧（同样大小）。返回一份小结（成片在哪、几帧、用的哪个编码器、提醒）。
        area='box' 时 frame 是框外多 margin 像素的那一块，只有框里的改动会合回去（几个框之间的空白也不合回去）；area='full' 时是整张画面。"""
        full = area == 'full'
        cx, cy, cw, ch = self.area(area, margin)
        bx, by, bw, bh = (cx, cy, cw, ch) if full else self.area('box', 0)
        extra, audio_graph, labels = self._audio(2, af, source_input=1 if full else 0)   # 原片和逐帧送进去的画面占了 0 和 1
        if full:
            inputs = ['-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{cw}x{ch}', '-framerate', str(self.fps), '-i', '-', *self._src()]
            graph = '[0:v]null[v]'   # 转回原片的颜色、像素格式和标签在 _encode 里统一做（restore_colour），和 job.filter 一样
        else:
            inputs = [*self._src(), '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{bw}x{bh}', '-framerate', str(self.fps), '-i', '-']
            # 底先按原片自己的范围转成 yuv420p 再叠：全范围的原片（yuvj420p，手机拍的多半是）让 overlay 自己转时，ffmpeg 6.1（软件自带的那份）会把它压成窄范围，
            # 成片却照旧标全范围，框外整片偏五六级、检查打回；8.0 以后不压，所以有的电脑上看不出来。改好的那块同理直接转成 overlay 收的 yuva420p，
            # 不让 6.1 再插一道转换把框里压成窄范围（黑位抬到 16、白位压到 235，去完水印留一个方块边）
            # 底先过一遍 fps，每一帧只放一格：停住过的片子里有的帧记着很长的时长，新版 ffmpeg 编码时照它重放那一帧，后面的就被挤掉了。要在叠以前，叠完再过会少最后一帧
            # 底那一道两头写同一套矩阵和范围：不写的话新版 ffmpeg 自己挑矩阵。叠完把原片的标签放回去（_as_source）
            same = f'{self._color("in")}:{self._color("out").partition("=")[2]}'
            graph = (f'[0:v:0]{self._select()},fps={self.fps},{same},format=yuv420p[base];[1:v]settb={self.fps.denominator}/{self.fps.numerator},setpts=N,{self._color("out")},format=yuva420p[p];'
                     f'[base][p]overlay={bx}:{by}:format=yuv420:eof_action=endall,{self._as_source()}[v]')
        name, temp, cmd = self._encode(inputs, graph, audio_graph, extra, labels, restore_colour=full, retime=False)
        keep = [] if full else self._spans((cx, cy, cw, ch))
        proc = media.start(cmd, stdin=True)
        watch, done, code, err = media.Watch(proc), False, None, ''
        try:
            for frame in self.read([cx, cy, cw, ch], 0):
                before = None if full else bytes(frame.data)
                got = fix(frame)
                got = frame if got is None else got
                if (got.w, got.h) != (cw, ch):
                    raise PostError(f'fix 返回的那一帧大小是 {got.w}x{got.h}，应该和给它的一样（{cw}x{ch}）。')
                data = bytes(got.data) if got.ch == 3 else bytes(b for k, b in enumerate(got.data) if k % 4 != 3)
                if not full:
                    data = self._merge(frame.i, before, data, keep, (cx, cy, cw, ch), (bx, by, bw, bh))
                watch.waiting()
                proc.stdin.write(data)
                watch.alive()
            proc.stdin.close()
            code, err, done = proc.wait(), watch.done(), True
        except (BrokenPipeError, OSError) as error:
            try:   # 它自己退的，等它说完、拿到它自己的退出码
                proc.wait(10 if isinstance(error, BrokenPipeError) or error.errno == errno.EINVAL else 0)
            except subprocess.TimeoutExpired:
                proc.kill()
            code, err = proc.wait(), watch.done()
            temp.unlink(missing_ok=True)
            if self._next(name, code, err):
                self._afresh()
            raise PostError(f'编码程序中途退出了（{name}）：{err.strip()[-300:] or error}{self._tried(name)}')
        finally:
            if not done:   # fix 自己报错、读原片出错、编码卡住：编码程序结束掉，写到一半的文件删掉，再把原来的错往外抛
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                watch.done()
                temp.unlink(missing_ok=True)
        if watch.stalled:
            temp.unlink(missing_ok=True)
            raise PostError(f'编码程序卡住了 {watch.limit} 秒没动，停掉了。')
        if code and self._next(name, code, err):
            temp.unlink(missing_ok=True)
            self._afresh()
        return self._finish(code, temp, err, name)

    def _spans(self, crop):
        """读进来的那一块里，每一行落在框里的那几段（按字节，相对这一行开头）。"""
        cx, cy, cw, ch = crop
        out = []
        for r in range(ch):
            y = cy + r
            cols = sorted((max(b[0], cx) - cx, min(b[0] + b[2], cx + cw) - cx) for b in self.boxes if b[1] <= y < b[1] + b[3])
            merged = []
            for a, b in cols:
                if b <= a:
                    continue
                if merged and a <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(merged[-1][1], b))
                else:
                    merged.append((a, b))
            out.append([(a * 3, b * 3) for a, b in merged])
        return out

    def _merge(self, i, before, after, keep, crop, box):
        """送去合回的那一块（几个框并起来的外接矩形）：框里用改好的像素，矩形里框外的地方用原来的像素。框外被改了的记一条提醒（只记前几帧）。"""
        (cx, cy, cw, ch), (bx, by, bw, bh) = crop, box
        line, changed, rows, left = cw * 3, 0, [], (bx - cx) * 3
        for r in range(ch):
            a, spans = r * line, keep[r]
            if before[a:a + line] != after[a:a + line]:
                edges = [0] + [x for span in spans for x in span] + [line]
                for s_, e_ in zip(edges[::2], edges[1::2]):   # 这一行框外的那几段
                    if before[a + s_:a + e_] != after[a + s_:a + e_]:
                        changed += sum(1 for k in range(a + s_, a + e_, 3) if before[k:k + 3] != after[k:k + 3])
            if by - cy <= r < by - cy + bh:
                row = bytearray(before[a + left:a + left + bw * 3])
                for s_, e_ in spans:
                    row[s_ - left:e_ - left] = after[a + s_:a + e_]
                rows.append(bytes(row))
        if changed and len(self.warnings) < 5:
            self.warnings.append(f'第 {i} 帧框外有 {changed} 个像素被改了，这些改动没有用上（意图里只动框 {self.boxes}）。')
        return b''.join(rows)

    # ---- ffmpeg 滤镜 ----
    def filter(self, vf=None, complex=None, inputs=(), af=None, still=False):
        """用一条 ffmpeg 滤镜做。vf：作用在这一段画面上的滤镜（比如 'eq=saturation=1.3'）。
        complex：自己写整张图，[seg] 是这一段的画面，[sega] 是这一段原片的声音，[raw] 是没遮过的同一段（只拿来算形状、算位置），额外的 inputs 依次是 [1:v]、[2:v]…，最后要出 [v]（要自己出声音就再出 [a]）。
        af：作用在声音上的滤镜（意图里声音不是「不变」时才能用）。
        still：前后几帧一起算的滤镜（降噪这类）写 True：先照原片真有的帧做，再补画面停住的那几秒，停住的就一直是做好的那一帧，不会越放越回到原样。"""
        files = []
        for item in inputs:
            path = pathlib.Path(item)
            files += ['-i', str(path if path.is_absolute() else (self.folder / path if (self.folder / path).exists() else self.project / path))]
        # Keep fractional frame timestamps through user filters such as setpts.
        seg = f'[0:v:0]{self._select()},settb=AVTB[seg]'
        own_audio = False
        if complex:
            ends = graph_ends(complex)
            if 'v' not in ends:
                said = '、'.join(f'[{x}]' for x in ends) or '没有'
                raise PostError(f'complex 这张图最后要出 [v]（成片的画面），现在最后没接到别处的标签是 {said}。'
                                '把画面最后那一步标成 [v]；中间的标签起别的名字，每个都要接到下一步。')
            loose = [x for x in ends if x not in ('v', 'a')]
            if loose:
                raise PostError(f'complex 这张图里 {"、".join(f"[{x}]" for x in loose)} 出来以后没接到别处。'
                                '中间的标签每个都要接到下一步；最后只留 [v]（画面），自己出声音再留 [a]。')
            # 只有 [a] 是最后出来、没再接到别处的标签，才算自己出声音；中间一路画面叫 [a]（split[a][b];[a]…）不算
            own_audio = 'a' in ends
        extra, audio_graph, labels = ([], None, []) if own_audio else self._audio(1 + len(inputs), af)
        if complex:
            sega = f'[0:a:0]{self._sound()}[sega];' if '[sega]' in complex else ''
            bare, more = self._raw_in(complex, 1 + len(inputs) + (1 if extra else 0))
            extra = [*extra, *bare]
            graph = f'{seg};{more}{sega}{complex}'
        else:
            graph = f'[0:v:0]{self._shown()},{vf},{self._held()},settb=AVTB[v]' if still and vf and self.fill is not None else f'{seg};[seg]{vf or "null"}[v]'
        while True:
            name, temp, cmd = self._encode([*self._src(), *files], graph, audio_graph if not own_audio else None,
                                           extra, labels, restore_colour=True)
            if own_audio:
                at = cmd.index(f'[{VIDEO}]') + 1
                cmd[at:at] = ['-map', '[a]', '-c:a', 'aac', '-b:a', '192k', '-ar', '48000']
            try:
                code, _, err = media.run(cmd)
            except PostError:   # 超时：写到一半的文件不留
                temp.unlink(missing_ok=True)
                raise
            if not code or not self._next(name, code, err):
                break
        return self._finish(code, temp, err, name)

    # ---- 带透明的一层 ----
    def layer(self, complex, inputs=(), name='人物层.mov', under='808080'):
        """出带透明的一层（抠出来的人这类，要叠到别的画面上用）：complex 照 filter 的写法，[seg] 是这一段的画面、额外的 inputs 依次是 [1:v]…，
        最后出 [v]，要带透明（chromakey 之后就带着）。出两份：
        - 这件活文件夹里的 name：ProRes 4444（yuva444p10le），带透明；显卡编码器编不了透明，这一份用处理器编。声音照意图配（和成片一样）。
        - 成片.mp4：这一层叠在 under 这个颜色的底上，给软件检查、后期页看抠得干不干净；拿去叠的是 name 那份。"""
        if not re.fullmatch(r'[^\\/:*?"<>|]+\.mov', name or ''):
            raise PostError(f'带透明的一层要存成这件活文件夹里的 .mov（比如 人物层.mov），不能是 {name!r}。')
        if not re.fullmatch(r'[0-9a-fA-F]{6}', under or ''):
            raise PostError(f'under 写 6 位十六进制颜色（比如 808080），不是 {under!r}。')
        if (self.intent.get('time') or {}).get('mode', '不变') != '不变':
            raise PostError('带透明的一层只照原速出（post new 的 --time 写 不变）：灰底检查片和声音都照原速对。要快放慢放，先出这一层放进时间线，再 cut set 集名 片段 speed=倍数。')
        ends = graph_ends(complex or '')
        if ends != ['v']:
            said = '、'.join(f'[{x}]' for x in ends) or '没有'
            raise PostError(f'complex 这张图最后只出 [v]（带透明的那一层画面），现在最后没接到别处的标签是 {said}。声音照意图配，不在这张图里出。')
        files = []
        for item in inputs:
            path = pathlib.Path(item)
            files += ['-i', str(path if path.is_absolute() else (self.folder / path if (self.folder / path).exists() else self.project / path))]
        out = self.folder / name
        if out.resolve() == self.source.resolve():
            raise PostError('这一层的位置和原片是同一个文件，软件不会覆盖原片。')
        temp = out.with_name(out.stem + '.' + uuid.uuid4().hex + '.写到一半' + out.suffix)
        rate = f'{self.fps.numerator}/{self.fps.denominator}'
        seg = f'[0:v:0]{self._select()},settb=AVTB[seg]'
        sega = f'[0:a:0]{self._sound()}[sega];' if '[sega]' in complex else ''
        L = 'postkit_l'
        # 先按原片帧率重排，再分成两路：一路转成带透明的 4:4:4 编 ProRes，一路叠在底色上出成片（两路同一个时间基，底色也只做这么长）
        retime = self._steady()
        extra, audio_graph, labels = self._audio(1 + len(inputs))
        bare, more = self._raw_in(complex, 1 + len(inputs) + (1 if extra else 0))
        extra = [*extra, *bare]
        graph = (f'{seg};{more}{sega}{complex};[v]{retime},split[{L}0][{L}1];[{L}0]scale=out_color_matrix={self.matrix}:out_range=tv,format=yuva444p10le[{L}];'
                 f'color=c=0x{under}:s={self.width}x{self.height}:r={rate}:d={float(self.duration) + 1:.6f},format=yuv420p,settb=AVTB[{L}bg];[{L}1]settb=AVTB[{L}2];[{L}bg][{L}2]overlay=shortest=1:format=auto[{L}pv]')
        if audio_graph:   # 声音两份都要：每一路分成两路
            audio_graph += ';' + ';'.join(f'[{x}]asplit=2[{x}p][{x}l]' for x in labels)
        while True:
            name_enc, temp_film, cmd = self._encode([*self._src(), *files], graph, audio_graph, extra, [f'{x}p' for x in labels],
                                                    restore_colour=True, src=f'{L}pv')
            cmd += ['-map', f'[{L}]', *([x for label in labels for x in ('-map', f'[{label}l]')] + ['-c:a', 'aac', '-b:a', '192k', '-ar', '48000'] if audio_graph else []),
                '-c:v', 'prores_ks', '-profile:v', '4', '-pix_fmt', 'yuva444p10le', '-vendor', 'apl0',   # 和 captions 出透明字幕同一套
                *media.color_args(self._layer_tags()), '-fps_mode', 'cfr', '-r', rate,
                '-frames:v', str(self.n + 1), str(temp)]   # 封顶，滤镜收尾出岔子也不会一直写下去；多留一帧，真多出来了数得出
            try:
                code, _, err = media.run(cmd, timeout=max(600, int(self.n / 5)))   # 处理器编 ProRes 4444 比显卡慢：按每秒至少 5 帧给时间
            except PostError:
                temp.unlink(missing_ok=True)
                temp_film.unlink(missing_ok=True)
                raise
            if not code or not self._next(name_enc, code, err):
                break
        if code:
            temp.unlink(missing_ok=True)
            temp_film.unlink(missing_ok=True)
            raise PostError(f'编码没成（带透明的一层用 prores_ks，成片用 {name_enc}）：{err.strip()[-400:]}')
        self.scratch.mkdir(parents=True, exist_ok=True)
        lock = self.scratch / '人物层提交中'
        receipt = self.scratch / '人物层配对.json'
        half = receipt.with_name(uuid.uuid4().hex + '.json')
        backups, changed = {}, []
        try:
            lock.mkdir()
        except OSError as error:
            temp.unlink(missing_ok=True)
            temp_film.unlink(missing_ok=True)
            raise PostError('人物层正在保存，请稍后再试。') from error
        try:
            before = self.output.is_file()
            half.write_text(json.dumps(dict(name=name, film=_sha(temp_film), layer=_sha(temp))), encoding='utf8')
            for dst, src in ((out, temp), (self.output, temp_film)):
                if dst.is_file():
                    backup = dst.with_name(uuid.uuid4().hex + '.bak')
                    os.link(dst, backup)
                    backups[dst] = backup
                changed.append((dst, src.stat().st_ino))
                os.replace(src, dst)
            os.replace(half, receipt)
        except OSError as exc:
            for dst, inode in reversed(changed):
                if dst.exists() and dst.stat().st_ino == inode:
                    old = backups.pop(dst, None)
                    if old:
                        os.replace(old, dst)
                    else:
                        dst.unlink()
            raise PostError(f'人物层或预览保存失败，请关闭占用它们的程序再试。{exc}') from exc
        finally:
            lock.rmdir()
            for p in (temp, temp_film, half, *backups.values()):
                p.unlink(missing_ok=True)
        self._mark(before)
        return dict(output=str(self.output), frames=self.n, encoder=name_enc, warnings=self.warnings[:5], layer=str(out))

    def _layer_tags(self):
        """这一层的色彩标签：原片有的矩阵照写；原片没写时按这一层真用的那套写明（按 self.matrix 转的），
        不然导出按画面大小猜（高清猜 bt709），按 bt601 转出来的这一层会偏色。
        范围一律窄范围（tv）：.mov 里的 ProRes 带不住「全范围」，读的一方都当窄范围解，原片是全范围（手机、yuvj）也照样转成窄范围写，
        不然人物层会被再拉一次对比（米白变亮、黑裤子变死黑）。"""
        tags = dict(self.tags)
        tags.setdefault('color_space', {'bt601': 'smpte170m', 'bt709': 'bt709', 'fcc': 'fcc', 'smpte240m': 'smpte240m', 'bt2020': 'bt2020nc'}.get(self.matrix, 'smpte170m'))
        tags['color_range'] = 'tv'
        return tags

    # ---- 帮手 ----
    def loudness(self, file=None, at=0.0, lead=0.0, window=None):
        """每一帧对应的响度（分贝，最小 -90），和这一段的帧一一对应。默认用这件活最后要配的声音（换成的那段，或原片这一段）。
        lead：往后多看多少秒（嘴型常常要比声音早一点，就给正数）。window：每帧量多长（秒），默认一帧那么长。"""
        sound = self.intent.get('sound', {})
        if file is None and sound.get('mode') == '换成':
            file, at = self.project / sound['file'], float(sound.get('at', 0)) + at
        elif file is None:
            file, at = self.source, self.first - self.start + at
        frame, rate = 1 / float(self.fps), 16000
        window = window or frame
        seek, cut = media.hear_from(file, at)
        code, raw, err = media.run(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', *seek, '-i', str(file), '-af', cut,
                                    '-t', f'{float(self.duration) + 1:.6f}', '-ac', '1', '-ar', str(rate), '-f', 's16le', '-'])
        if code:
            raise PostError(f'读不出声音：{err.strip()[:200]}')
        pcm = array.array('h', raw[:len(raw) // 2 * 2])
        out = []
        for k in range(self.n):
            mid = (k * frame + frame / 2 + lead) * rate
            a, b = max(0, int(mid - window * rate / 2)), max(0, int(mid + window * rate / 2))
            part = pcm[a:b]
            power = sum(s * s for s in part) / len(part) if len(part) else 0
            out.append(max(-90.0, 10 * math.log10(power / 32768 ** 2)) if power else -90.0)
        return out

    def track(self, box, at=0, search=32):
        """跟着画面上一块东西走：box 是第 at 帧上的参考区域 [x, y, w, h]（只框跟着走、自己不变的部分，不框背景）。
        跟的是没遮过的画面（job.raw），打了码也跟得住。返回每一帧一项 dict(dx, dy, score)：相对第 at 帧挪了多少像素（到小数），score 是像不像（1 最像，低于 0.6 多半被挡住或跟丢了）。"""
        x, y, w, h = map(int, box)
        region = self.area([x - search, y - search, w + 2 * search, h + 2 * search], 0)
        frames = ((f.data, f.w, f.h) for f in self.raw._gray(region))
        return tracking.follow(frames, region, (x, y, w, h), at, search)

    def track_many(self, boxes, search):
        """多个首帧模板共读一遍，仍逐框裁出原来的搜索范围，保持粗找网格的起点。"""
        regions = [self.area([x - search, y - search, w + 2 * search, h + 2 * search], 0)
                   for x, y, w, h in boxes]
        left, top = min(r[0] for r in regions), min(r[1] for r in regions)
        width = max(x + w for x, y, w, h in regions) - left
        height = max(y + h for x, y, w, h in regions) - top
        moves, trackers = [[] for _ in boxes], []
        for frame in self.raw._gray((left, top, width, height)):
            for i, (x, y, w, h) in enumerate(regions):
                data = tracking._patch(frame.data, width, x - left, y - top, w, h)
                if len(trackers) == i:
                    trackers.append(tracking.tracker(data, regions[i], boxes[i], search))
                moves[i].append(trackers[i](data))
        return moves

    def _gray(self, region):
        x, y, w, h = region
        vf = f'{self._select()},format=gray,crop={w}:{h}:{x}:{y}'
        yield from self._read_frames(region, vf, 'gray', 1)


def image(path):
    """读一张图（png、jpg……）成 Frame（RGBA，有透明就带着），用来贴到画面上。"""
    info = json.loads(media.run(['ffprobe', '-v', 'error', '-of', 'json', '-show_streams', str(path)])[1] or b'{}')
    stream = next((s for s in info.get('streams', []) if s.get('width')), None)
    if not stream:
        raise PostError(f'读不了这张图：{path}')
    w, h = int(stream['width']), int(stream['height'])
    code, raw, err = media.run(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-i', str(path), '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-'])
    if code or len(raw) != w * h * 4:
        raise PostError(f'读不了这张图：{path}：{err.strip()[:200]}')
    return Frame(w, h, raw, 4)
