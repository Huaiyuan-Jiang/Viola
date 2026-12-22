"""一件后期活。读这件活的 活.json（原片、哪一段、意图），按帧读原片，把改好的帧合回去、配声音、编码成 成片.mp4。

两种做法：
- job.each(fix)：逐帧改像素。fix 拿到一帧（只动框里的活拿到的是框外多一圈边的那一块），原地改或返回新的一帧。
  只动框里时，软件只把框里那块合回原帧，框外的像素直接来自原片解码，一个都不经过你的代码。
- job.filter(vf=…) 或 job.filter(complex=…)：一条 ffmpeg 滤镜，调色、文字、转场、变速、稳定、抠像都走这条。
声音照 活.json 的意图配：不变就是原片这一段的声音，换成就是说好的那段，静音就是静音。
"""
import array
import json
import math
import os
import pathlib
import re
from fractions import Fraction

from . import media
from .frame import Frame
from .media import PostError
from . import track as tracking


# 软件自己接在用户滤镜图前后的标签：起用户不会用的名字，用户图里叫 [a]、[vout] 的标签不会和它们撞上
AUDIO, VIDEO = 'postkit_a', 'postkit_v'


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
    def __init__(self, where):
        """where：这件活的文件夹，或它里面的一个文件（脚本里写 __file__）。"""
        here = pathlib.Path(where).resolve()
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
        self.spec = json.loads((folder / '活.json').read_text(encoding='utf-8-sig'))
        self.project = folder.parent.parent
        self.scratch = self.project / '.creator' / 'scratch' / '后期' / folder.name   # 这件活的中间文件放这里：不放项目最外层，也不放用户看得到的 后期/
        src, rng = self.spec['source'], self.spec['range']
        self.source, self.output = self._inside(src['file'], '原片'), self._inside(self.spec['output'], '成片')
        if self.output.parent != self.folder.resolve():
            raise PostError(f'活.json 里成片的位置 {self.spec["output"]} 不在这件活的文件夹里；成片只能是 {self.folder.name}/成片.mp4。')
        self.fps, self.first, self.n = Fraction(src['fps']), float(rng['first']), int(rng['frames'])
        self.width, self.height = int(src['width']), int(src['height'])
        self.matrix, self.range, self.tags = src.get('matrix', 'bt601'), src.get('range', 'limited'), src.get('tags', {})
        self.has_audio, self.start = bool(src.get('audio')), float(src.get('start', 0))
        self.audio_streams = int(src.get('audio_streams', 1 if self.has_audio else 0))
        self.intent = self.spec['intent']
        self.boxes = [list(map(int, b)) for b in self.intent.get('boxes') or []]
        self.duration = self.n / self.fps
        self.times = [self.first + k / self.fps for k in range(self.n)]
        self.warnings = []

    def _inside(self, rel, what):
        """活.json 里的一个路径：按真实路径要在项目文件夹里。"""
        top = self.project.resolve()
        path = (top / rel).resolve()
        if top not in path.parents:
            raise PostError(f'活.json 里{what}的位置 {rel} 在项目文件夹外面，工具包不读也不写那里。')
        return path

    # ---- 原片怎么进来 ----
    def _src(self):
        return ['-ss', f'{max(0.0, self.first - self.start - 1):.3f}', '-copyts', '-i', str(self.source)]

    def _select(self):
        half = 1 / (4 * self.fps)
        last = self.first + (self.n - 1) / self.fps
        return f"select='between(t,{self.first - half:.6f},{last + half:.6f})',settb={self.fps.denominator}/{self.fps.numerator},setpts=N"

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
        proc = media.start(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', *self._src(), '-map', '0:v:0', '-vf', vf,
                            '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], stdout=True)
        size, k = w * h * 3, 0
        watch = media.Watch(proc)   # 解码卡住太久就结束它；错误输出边跑边收，不会因为管道满了卡住
        try:
            while True:
                watch.waiting()
                buf = proc.stdout.read(size)
                watch.alive()
                if not buf:
                    break
                if len(buf) < size or k >= self.n:
                    raise PostError(f'读原片时帧数不对（第 {k} 帧）。原片可能是可变帧率，或者在这一段损坏了。')
                yield Frame(w, h, buf, 3, x, y, k, self.times[k])
                k += 1
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.stdout.close()
            proc.wait()
            err = watch.done()
        if watch.stalled:
            raise PostError(f'读原片卡住了 {watch.limit} 秒没动，停掉了。{err.strip()[:200]}')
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
        graph = ';'.join(f'[{source_input}:a:{k}]atrim=start={self.first:.6f}:end={self.first + dur:.6f},asetpts=PTS-STARTPTS{tail}[{label}]'
                         for k, label in enumerate(labels))
        return [], graph, labels

    def _speed(self):
        t = self.intent.get('time') or {}
        x = float(t.get('x', 1)) if t.get('mode') == '变速' else 1.0
        return x if x > 0 else 1.0

    def _encode(self, inputs, graph, audio_graph, extra_audio_inputs, labels=(AUDIO,), restore_colour=False, retime=True):
        name, args = media.encoder(self.width, self.height)
        temp = self.output.with_name(self.output.stem + '.写到一半' + self.output.suffix)
        if temp.resolve() == self.source.resolve() or self.output.resolve() == self.source.resolve():
            raise PostError('成片的位置和原片是同一个文件，软件不会覆盖原片。')
        self.output.parent.mkdir(parents=True, exist_ok=True)
        # 旧抠像图交给 fps 的结束时间可能停在末帧开头（6.1），或串用另一路时间基（8.0.1）。
        filters = []
        if retime:
            step = float(1 / self.fps) / self._speed()
            gap = max(60 if (self.intent.get('time') or {}).get('mode') == '任意' else 1, float(self.duration), self.n * step)
            filters = [f"settb=AVTB,setpts='if(lte(PTS,PREV_INPTS)+gt(T-PREV_INT,{gap:.9f}),PREV_INPTS+{step:.9f}/TB,PTS)',fps={self.fps}"]
        tags = self.tags
        if restore_colour:
            # RGB filters can return full-range RGB. Restore the source matrix,
            # range and stream tags before passing the pictures to the encoder.
            filters += [self._color("out"), 'format=yuv420p']
            # scale writes its conversion matrix as a frame tag even when
            # the source left that tag blank. Reset it on the frame itself.
            matrix_tag = tags.get("color_space", "unknown")
            filters += [f"setparams=colorspace={matrix_tag}"]
            tags = {'color_space': 'unknown', **tags}
        graph += f';[v]{",".join(filters) or "null"}[{VIDEO}]' + (';' + audio_graph if audio_graph else '')
        cmd = ['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-y', *inputs, *extra_audio_inputs, '-filter_complex', graph,
               '-map', f'[{VIDEO}]', *([x for label in labels for x in ('-map', f'[{label}]')] + ['-c:a', 'aac', '-b:a', '192k', '-ar', '48000'] if audio_graph else []),
               '-c:v', name, *args, *media.color_args(tags), '-fps_mode', 'cfr', '-r', f'{self.fps.numerator}/{self.fps.denominator}',
               '-movflags', '+faststart', str(temp)]
        return name, temp, cmd

    def _finish(self, proc_or_code, temp, err, name):
        if proc_or_code:
            temp.unlink(missing_ok=True)
            raise PostError(f'编码没成（{name}）：{err.strip()[-400:]}')
        try:
            os.replace(temp, self.output)
        except OSError as error:   # 成片正被别的程序开着（播放器、检查）
            temp.unlink(missing_ok=True)
            raise PostError(f'编好了，但换不上 成片.mp4（{error}）：先关掉正在放它的程序，再运行一次。')
        return dict(output=str(self.output), frames=self.n, encoder=name, warnings=self.warnings[:5])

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
            # 底那一道两头写同一套矩阵和范围：不写的话新版 ffmpeg 自己挑矩阵。叠完把原片的标签放回去（_as_source）
            same = f'{self._color("in")}:{self._color("out").partition("=")[2]}'
            graph = (f'[0:v:0]{self._select()},{same},format=yuv420p[base];[1:v]settb={self.fps.denominator}/{self.fps.numerator},setpts=N,{self._color("out")},format=yuva420p[p];'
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
            proc.kill()
            proc.wait()
            raise PostError(f'编码程序中途退出了：{watch.done().strip()[-300:] or error}')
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
    def filter(self, vf=None, complex=None, inputs=(), af=None):
        """用一条 ffmpeg 滤镜做。vf：作用在这一段画面上的滤镜（比如 'eq=saturation=1.3'）。
        complex：自己写整张图，[seg] 是这一段的画面，[sega] 是这一段原片的声音，额外的 inputs 依次是 [1:v]、[2:v]…，最后要出 [v]（要自己出声音就再出 [a]）。
        af：作用在声音上的滤镜（意图里声音不是「不变」时才能用）。"""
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
            sega = f'[0:a:0]atrim=start={self.first:.6f}:end={self.first + float(self.duration):.6f},asetpts=PTS-STARTPTS[sega];' if '[sega]' in complex else ''
            graph = f'{seg};{sega}{complex}'
        else:
            graph = f'{seg};[seg]{vf or "null"}[v]'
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
        return self._finish(code, temp, err, name)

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
        code, raw, err = media.run(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-ss', f'{max(0.0, at):.6f}', '-i', str(file),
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
        返回每一帧一项 dict(dx, dy, score)：相对第 at 帧挪了多少像素（到小数），score 是像不像（1 最像，低于 0.6 多半被挡住或跟丢了）。"""
        x, y, w, h = map(int, box)
        region = self.area([x - search, y - search, w + 2 * search, h + 2 * search], 0)
        frames = [(f.data, f.w, f.h) for f in self._gray(region)]
        return tracking.follow(frames, region, (x, y, w, h), at, search)

    def _gray(self, region):
        x, y, w, h = region
        vf = f'{self._select()},format=gray,crop={w}:{h}:{x}:{y}'
        code, raw, err = media.run(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', *self._src(), '-map', '0:v:0', '-vf', vf,
                                    '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'])
        if code or len(raw) != w * h * self.n:
            raise PostError(f'跟踪时读原片没成：{err.strip()[:200]}')
        return [Frame(w, h, raw[k * w * h:(k + 1) * w * h], 1, x, y, k, self.times[k]) for k in range(self.n)]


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
