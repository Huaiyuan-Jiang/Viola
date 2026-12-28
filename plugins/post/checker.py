"""后期检查：只看原片、这件活的 活.json（它声明的意图）和成片，查成片有没有做到它说的。

不用后期工具包里的任何一行代码，工具包被改成什么样都不影响这里。查的东西：
- 原片没被改（指纹对得上），成片尺寸、帧率、色彩标签和原片一样，每一帧的时间均匀、帧数照意图。
- 声音照意图：不变就是原片这一段的每一条音轨、每个声道（对齐到 2 毫秒以内），换成就是说好的那段（文件没被换过），静音就是静音。
- 画面照意图：只动框里时框外没变（含整体偏色和一小块的改动）、框里确实改了；不动时哪里都没变；整张画面「任意」时确实改了；
  只调颜色时东西的位置没变（变速的也按帧对上再比）。
- 追踪拼贴的活：每一帧的四条边有没有露出黑边、头是不是在该在的位置（tile_check.py，只提醒，不算没过）。
- 说去掉或换成东西时：每一帧都看一遍有没有漏改（头尾、连着几帧都算），抽查的帧逐像素看边上有没有留原来那块特有的颜色、改动有没有顶到框边。
查完写两份结论：项目隐藏草稿区里的 检查.json（给干活的 AI 看，不放在用户看得到的 后期/ 里；旧项目里已有的 后期/<编号>/检查.json 接着用），和用户文件夹（CREATOR_USER_DIR）里的验收记录（交付时只认这一份，项目里的东西写不到它）。
从命令行跑：python -m plugins.post.checker <项目文件夹> <活编号> [--json]
"""
import argparse
import array
import contextlib
import copy
import functools
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
import threading
import time
from fractions import Fraction
from operator import mul, sub
from pathlib import Path

from . import layout, masked, tile_check

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
HOME, OUT = '后期', '成片.mp4'
CHANGED = 24          # 一个像素算「改过」：任一颜色通道差超过这么多（中间版本的编码噪声远小于它）
TILE = 8              # 框外按 8x8 的小块比平均差
FULL = 223            # 一小块里八成多的像素都改过，算这一块整个变了（重编带来的差，最多到六成）
COVERS = ('打码', '去水印', '抠像', '智能抠像', '消除')   # 活.json 的 note 开头这样写的，是要遮住、去掉东西的活（easy.py、ai_easy.py 的 start_job）
DETAIL, GONE = 4, 0.75   # 一小格里原来的细节到这个数才算看得见（隔壁两点平均差三级上下）；看得见的细节差掉这么多成，算遮住了
LOCAL = 12            # 一个小块平均差超过它，算这里动了
LOCAL_SHARE = 0.002   # 一帧里超过这么多比例的小块动了，这一帧框外算变了
CLUSTER = 9           # 或者动了的小块里有这么多挨在一起（一小块东西被改了，4K 画面里也算）
BIAS = 1.5            # 框外整体平均偏了这么多（0 到 255），算整体偏色
GUARD = 8             # 框边往外多让这么多像素再比（编码时框边的颜色会渗出去一点）
RING, FAR = 3, 6      # 残留：改动边上几像素以内算「边上」，几像素以外算「背景」
SAMPLE = 60           # 只调颜色时抽查多少帧看东西的位置
MOST_FRAMES = 600     # 逐像素看残留最多看这么多帧（另加每帧粗看出来的可疑帧）
PIXELS = 150_000_000  # 逐像素看的总像素数上限：框很大时少看几帧，不把整台电脑拖住
MISSED = 0.2          # 一帧框里改动的像素不到这件活平常的这么多：可能漏了，再看它框里是不是还留着原来那块
MOST_LONG = 9000      # 一件活最多这么多帧（和建活时一样）
MATRICES = {'bt601', 'bt709', 'fcc', 'smpte240m', 'bt2020'}
RATE = 8000           # 比声音用的采样率


class Unable(Exception):
    """查不了（没有成片、读不出来、查的时候东西被换了）：不是没过。"""


def ff(args, data=None, timeout=900):
    exe = shutil.which(args[0])
    if not exe:
        raise Unable(f'这台电脑上找不到 {args[0]}，查不了。')
    try:
        done = subprocess.run([exe, *map(str, args[1:])], input=data, capture_output=True, timeout=timeout,
                              stdin=None if data is not None else subprocess.DEVNULL, creationflags=HIDE)
    except subprocess.TimeoutExpired:
        raise Unable(f'{args[0]} 跑了 {timeout} 秒没完，查不了。')
    return done.returncode, done.stdout, done.stderr.decode('utf-8', 'replace')


def stream(args, size, stall=600):
    """跑一个 ffmpeg，按 size 字节一份一份给出它的输出（不一次收进内存）。错误输出在旁边收着；stall 秒没有新的一份就结束它。"""
    exe = shutil.which(args[0])
    if not exe:
        raise Unable(f'这台电脑上找不到 {args[0]}，查不了。')
    proc = subprocess.Popen([exe, *map(str, args[1:])], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=HIDE)
    err, last, stop = bytearray(), [time.monotonic()], threading.Event()

    def drain():
        for chunk in iter(lambda: proc.stderr.read(4096), b''):
            err.extend(chunk)
            del err[:-8000]

    def guard():
        while not stop.wait(1):
            if proc.poll() is None and time.monotonic() - last[0] > stall:
                proc.kill()
                return

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    threading.Thread(target=guard, daemon=True).start()
    try:
        while True:
            buf = proc.stdout.read(size)
            last[0] = time.monotonic()
            if len(buf) < size:
                break
            yield buf
    finally:
        stop.set()
        if proc.poll() is None:
            proc.kill()
        proc.stdout.close()
        code = proc.wait()
        reader.join(10)
        proc.stderr.close()
    if code:
        raise Unable(f'逐帧比成片和原片时 ffmpeg 出错或卡住了：{err.decode("utf-8", "replace").strip()[-300:]}')


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def turned(v):
    """画面带的旋转：0、90、180、270（解码时 ffmpeg 照它转好）。"""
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


def facts(path, packets=False):
    """一个视频的事实：尺寸（转好以后的方向）、帧率、色彩标签、每条音轨的声道数；packets 时再给画面每一帧的时间。"""
    code, out, err = ff(['ffprobe', '-v', 'error', '-of', 'json', '-show_streams', '-show_format', path])
    if code:
        raise Unable(f'读不了 {Path(path).name}：{err.strip()[:200]}')
    info = json.loads(out or b'{}')
    streams = info.get('streams', [])
    v = next((s for s in streams if s.get('codec_type') == 'video' and not (s.get('disposition') or {}).get('attached_pic')), None)
    if not v:
        raise Unable(f'{Path(path).name} 里没有画面。')
    sounds = [min(8, int(s.get('channels') or 2)) for s in streams if s.get('codec_type') == 'audio']
    w, h = int(v['width']), int(v['height'])
    if turned(v) % 180 == 90:
        w, h = h, w
    pix = v.get('pix_fmt') or ''
    tags = {k: v[k] for k in ('color_space', 'color_primaries', 'color_transfer') if v.get(k) and v[k] != 'unknown'}
    got = dict(w=w, h=h, fps=Fraction(v.get('r_frame_rate') or '0/1') if v.get('r_frame_rate') not in (None, '0/0') else None,
               audio=bool(sounds), audio_streams=sounds, alpha=pix.startswith('yuva'), tags=tags,
               range='full' if v.get('color_range') == 'pc' or pix.startswith('yuvj') else 'limited',
               duration=float(info.get('format', {}).get('duration') or 0))
    if packets:
        code, out, err = ff(['ffprobe', '-v', 'error', '-of', 'json', '-select_streams', 'v:0', '-show_entries', 'packet=pts_time', path])
        if code:
            raise Unable(f'读不了 {Path(path).name} 的帧时间：{err.strip()[:200]}')
        got['times'] = sorted(float(p['pts_time']) for p in json.loads(out or b'{}').get('packets', []) if p.get('pts_time') not in (None, 'N/A'))
        got['frames'] = len(got['times'])
    return got


def inside(top, rel, what):
    """活.json 里写的一个路径：按真实路径（跟着链接和目录联接走到底）要在项目文件夹里，不然不读它。"""
    path = (top / str(rel)).resolve()
    if top not in path.parents:
        raise Unable(f'活.json 里{what}的位置 {rel} 在项目文件夹外面，软件不读那里。')
    inner = path.relative_to(top).parts
    if inner[0].lower() == '.creator' and not (len(inner) > 1 and inner[1].lower() == 'scratch'):
        raise Unable(f'活.json 里{what}的位置 {rel} 在 .creator 里，是软件自己的内部文件，软件不读（.creator/scratch 除外）。')
    return path


class Case:
    """一件活：活.json 里的事实，加上算好的选帧和颜色换算。路径、颜色矩阵这些拼进命令的东西先核对过。"""
    full = ()     # 每一帧框里有没有整块变了的（box_counts 量）；没量过是空的
    lean = ()     # 框里每一小块从头到尾平均偏了多少（box_counts 量）
    doubt = {}    # 打码、去水印：每个框里没有一小块整块变了的是哪几帧（box_counts 量）
    asks = ()     # 画面上比不出遮住没有、要请用户看一眼的是哪几处（inspect 写）
    fill = None   # 这一段帧不匀，或者有放着不动的时候：开头放着的是原片哪一刻的一帧。平常的视频没有


    def __init__(self, project, job):
        self.project = Path(project).resolve()
        home = (self.project / HOME).resolve()
        found = sorted(p for p in home.glob('*') if p.is_dir() and (p.name == job or p.name.split('_')[0] == job)) if home.is_dir() else []
        if not found:
            raise Unable(f'后期/ 里没有编号 {job} 的活。')
        self.folder = found[0].resolve()
        if self.project not in self.folder.parents or self.folder.parent.name != HOME:
            raise Unable(f'后期/{found[0].name} 指到了项目文件夹外面（链接或目录联接），软件不在那里查也不往那里写。')
        try:
            self.spec_bytes = (self.folder / '活.json').read_bytes()
            self.spec = json.loads(self.spec_bytes.decode('utf-8-sig'))
            src, rng = self.spec['source'], self.spec['range']
            self.intent = self.spec['intent']
            self.fps, self.first, self.n = Fraction(str(src['fps'])), float(rng['first']), int(rng['frames'])
            self.fill = float(rng['fill']) if rng.get('fill') is not None else None
            self.w, self.h, self.start = int(src['width']), int(src['height']), float(src.get('start', 0))
            self.matrix, self.range = src.get('matrix', 'bt601'), 'pc' if src.get('range') == 'full' else 'tv'
            self.boxes = [list(map(int, b)) for b in self.intent.get('boxes') or []]
            output = str(self.spec['output'])
            if not isinstance(sound := self.intent.get('sound') or {}, dict):
                raise TypeError('intent.sound')
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, ZeroDivisionError) as error:   # 几千层套着、intent 不是一项设置
            raise Unable(f'{self.folder.name}/活.json 读不出来或缺东西（{error}）。')
        if self.matrix not in MATRICES or src.get('range', 'limited') not in ('full', 'limited'):
            raise Unable(f'{self.folder.name}/活.json 里的颜色矩阵或范围不认得：{self.matrix}、{src.get("range")}。')
        if not (0 < self.fps <= 1000 and 1 <= self.n <= MOST_LONG and (self.fill is None or math.isfinite(self.fill)) and 0 < self.w <= 16384 and 0 < self.h <= 16384 and math.isfinite(self.first)):
            raise Unable(f'{self.folder.name}/活.json 里的帧率、帧数或尺寸不对。')
        if any(len(b) != 4 or b[2] <= 0 or b[3] <= 0 for b in self.boxes):
            raise Unable(f'{self.folder.name}/活.json 里的框不对：{self.boxes}。')
        if output.replace('\\', '/') != f'{HOME}/{self.folder.name}/{OUT}':
            raise Unable(f'{self.folder.name}/活.json 里成片的位置是 {output}，只能是 {HOME}/{self.folder.name}/{OUT}（后期页、交付检查和时间线都只认这里）。')
        self.source = inside(self.project, src['file'], '原片')
        self.output = self.folder / OUT
        self.sound_file = inside(self.project, sound['file'], '换成的声音') if sound.get('mode') == '换成' else None
        self.dur = float(self.n / self.fps)

    @property
    def covers(self):
        """这件活是要遮住、去掉东西的：一点没动，那东西就还露着。"""
        return self.intent.get('what') in ('去掉', '换成') or (str(self.spec.get('note') or '').split() or [''])[0] in COVERS

    def time_of(self, k):
        return self.first + k / float(self.fps)

    def where(self, k):
        return f'第 {k} 帧（原片 {self.time_of(k) - self.start:.3f} 秒）'

    def box_words(self):
        return '框 ' + ' 和 '.join(','.join(str(v) for v in b) for b in self.boxes) + '（左上角 x,y 和宽高，原片像素）'

    def src_in(self):
        at = early(self.source, min(self.first, self.first if self.fill is None else self.fill) - self.start)
        return [*(['-ss', f'{at:.3f}'] if at >= 0.0005 else []), '-copyts', '-i', str(self.source)]   # 从头读就不写 -ss，和工具包 job.py 的 _src 一样

    def select(self):
        half, last = 1 / (4 * float(self.fps)), self.first + (self.n - 1) / float(self.fps)
        if self.fill is not None:   # 和工具包 job.py 的 _select 是同一句：每一格放的是那一刻正显示着的那一帧（时间戳按毫秒存的，差 1.2 毫秒以内算到了），没有新帧就接着放它
            return (f"select='gte(t,{self.fill - 0.0005:.6f})',setpts=PTS-({self.first + 0.0012:.6f})/TB,fps={self.fps.numerator}/{self.fps.denominator}:start_time=0:round=up,"
                    f"tpad=stop_mode=clone:stop=-1,trim=end_frame={self.n},settb={self.fps.denominator}/{self.fps.numerator},setpts=N")
        return f"trim=end={last + 4 * half:.6f},select='between(t,{self.first - half:.6f},{last + half:.6f})',settb={self.fps.denominator}/{self.fps.numerator},setpts=N"

    def rgb(self, fmt='rgb24'):
        return f'scale=in_color_matrix={self.matrix}:in_range={self.range},format={fmt}'

    def command(self, tail, fmt):
        graph = (f'[0:v:0]settb={self.fps.denominator}/{self.fps.numerator},setpts=N,{self.rgb(fmt)}[o];'
                 f'[1:v:0]{self.select()},{self.rgb(fmt)}[s];{tail}')
        return ['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-y', '-i', str(self.output), *self.src_in(),
                '-filter_complex', graph, '-map', '[d]', '-fps_mode', 'passthrough', '-f', 'rawvideo', '-']

    def pair(self, tail, fmt='rgb24'):
        """成片和原片这一段逐帧配好，经过 tail（[o] 和 [s] 两路进，出 [d]）以后的原始字节。只用在抽了几十帧的小输出上。"""
        code, out, err = ff(self.command(tail, fmt))
        if code:
            raise Unable(f'逐帧比成片和原片时 ffmpeg 出错：{err.strip()[-300:]}')
        return out

    def frames(self, tail, fmt, size):
        """同上，但一帧一份地给（每帧 size 字节），不一次收进内存。"""
        return stream(self.command(tail, fmt), size)


def guarded(case):
    out = []
    for x, y, w, h in case.boxes:
        x0, y0 = max(0, x - GUARD), max(0, y - GUARD)
        out.append((x0, y0, min(case.w, x + w + GUARD) - x0, min(case.h, y + h + GUARD) - y0))
    return out


def biggest_cluster(flags, tw, th):
    """flags：每个小块 0 或 1。挨在一起（上下左右斜角）的动了的小块，最大的一团有几块。"""
    hot = set()
    i = flags.find(1)
    while i >= 0:
        hot.add(i)
        i = flags.find(1, i + 1)
    best = 0
    while hot:
        todo, size = [hot.pop()], 0
        while todo:
            p = todo.pop()
            size += 1
            r, c = divmod(p, tw)
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    q = (r + dr) * tw + c + dc
                    if q in hot and 0 <= r + dr < th and 0 <= c + dc < tw:
                        hot.remove(q)
                        todo.append(q)
        best = max(best, size)
    return best


# ---- 画面：框外（或整张）没变 ----
def outside(case, inside_counts=None):
    """逐帧看框外（没有框就是整张）：每帧 (第几帧, 动了的小块数, 最大一团几块, 整体偏了几级, 动了的小块的范围)。一帧一帧流着算。"""
    tw, th = max(1, case.w // TILE), max(1, case.h // TILE)
    paint_d = ''.join(f',drawbox=x={x}:y={y}:w={w}:h={h}:color=black:t=fill' for x, y, w, h in guarded(case))
    paint_g = ''.join(f',drawbox=x={x}:y={y}:w={w}:h={h}:color=0x808080:t=fill' for x, y, w, h in guarded(case))
    tail = (f'[o]split[o1][o2];[s]split[s1][s2];[o1][s1]blend=all_mode=difference{paint_d},scale={tw}:{th}:flags=area,format=gbrp[dd];'
            f'[o2][s2]blend=all_mode=grainextract{paint_g},scale={tw}:{th}:flags=area,format=gbrp[gg];[dd][gg]vstack[d]')   # 缩成 1x1 时 swscale 会偏两三级，按小块再自己平均
    plane, hot = tw * th, bytes(1 if v > LOCAL else 0 for v in range(256))
    kept = case.w * case.h - sum(w * h for _, _, w, h in guarded(case))
    scale = case.w * case.h / kept if kept > 0 else 0
    frames = (case.frames(tail, 'gbrp', plane * 6) if inside_counts is None else
              _with_boxes(case, inside_counts, tail, tw, th))
    for k, buf in enumerate(frames):
        d = [buf[p * 2 * plane:p * 2 * plane + plane] for p in range(3)]
        g = [buf[p * 2 * plane + plane:(p + 1) * 2 * plane] for p in range(3)]
        flags = [x.translate(hot) for x in d]
        counts = [f.count(1) for f in flags]
        worst = flags[counts.index(max(counts))]
        shift = max(abs(sum(x) / plane - 128) for x in g) * scale
        lump = biggest_cluster(worst, tw, th) if max(counts) >= CLUSTER else max(counts)
        area = None
        if max(counts):
            spots = [i for i in range(plane) if worst[i]]
            xs, ys = [s % tw * TILE for s in spots], [s // tw * TILE for s in spots]
            area = (min(xs), min(ys), max(xs) + TILE, max(ys) + TILE)
        yield k, max(counts), lump, shift, area


def unchanged_outside(case, problems, counts=None):
    tiles = max(1, case.w // TILE) * max(1, case.h // TILE)
    bad, frames = [], 0
    for k, count, lump, shift, area in outside(case, counts):
        frames += 1
        if count > LOCAL_SHARE * tiles or lump >= CLUSTER or shift > BIAS:
            bad.append((k, count, lump, shift, area))
    if frames != case.n:
        problems.append(f'逐帧比的时候成片有 {frames} 帧，原片这一段是 {case.n} 帧。')
    for k, count, lump, shift, area in bad[:3]:
        what = f'画面 ({area[0]}, {area[1]}) 到 ({area[2]}, {area[3]}) 一带有 {count} 个 {TILE}×{TILE} 像素的小块变了' if area and (count > LOCAL_SHARE * tiles or lump >= CLUSTER) else ''
        tone = f'整体颜色平均偏了 {shift:.1f} 级（满级 255）' if shift > BIAS else ''
        problems.append(f'{case.where(k)}{"框外" if case.boxes else ""}{"，".join(x for x in (what, tone) if x)}（意图里{"只动" + case.box_words() if case.boxes else "画面不动"}）。')
    if len(bad) > 3:
        problems.append(f'像这样的还有 {len(bad) - 3} 帧。')
    return not bad and frames == case.n, f'比了 {frames} 帧，框外变了的 {len(bad)} 帧'


def changed_anywhere(case, problems, seen=None):
    """整张画面「任意」：至少要有一帧看得出改了。seen 是别处已经一帧一帧比过的 (几帧, 改了几帧)，给了就不再解码一遍。"""
    frames, changed = seen or (0, 0)
    for _, count, _, shift, _ in () if seen else outside(case):
        frames += 1
        changed += bool(count or shift > BIAS)
    if frames != case.n:
        problems.append(f'逐帧比的时候成片有 {frames} 帧，原片这一段是 {case.n} 帧。')
    if not changed:
        problems.append(f'意图里说整张画面要改，逐帧比过 {frames} 帧，成片和原片一样，没看出改了什么。')
    return bool(changed) and frames == case.n, f'比了 {frames} 帧，看得出改了的 {changed} 帧'


# ---- 画面：框里，每一帧粗看一遍 ----
def union(case, margin=0):
    x0 = max(0, min(b[0] for b in case.boxes) - margin) // 2 * 2
    y0 = max(0, min(b[1] for b in case.boxes) - margin) // 2 * 2
    x1, y1 = min(case.w, max(b[0] + b[2] for b in case.boxes) + margin), min(case.h, max(b[1] + b[3] for b in case.boxes) + margin)
    return x0, y0, x1 - x0, y1 - y0


def box_counts(case):
    """每一帧框里大约有多少像素改过（任一通道差超过 CHANGED）。每帧都看，只出很小的一点数据：框缩成几千个小块，每块记改过的比例。
    同一遍里还量两样，记在 case 上：full，每一帧有没有整块变了的；lean，每一小块从头到尾平均偏了多少（已经有整块变了的就不用量，是空的）。"""
    counts = []
    for _ in _with_boxes(case, counts):
        pass
    return counts


def _with_boxes(case, counts, outer=None, ow=0, oh=0):
    # 两路各自按原来的尺寸缩小。拼接只在右侧补齐，拆开时不把补的像素算进去。
    x0, y0, w, h = union(case)
    tile = max(4, math.ceil(math.sqrt(w * h / 4096)))
    tw, th = max(1, w // tile), max(1, h // tile)
    cut = "'255*gt(val,%d)'" % CHANGED
    small, crop = f'scale={tw}:{th}:flags=area,format=gbrp', f'crop={w}:{h}:{x0}:{y0}'
    tail = (f'[bo]split[b1][b2];[bs]split[b3][b4];[b1][b3]blend=all_mode=difference,{crop},lut=c0={cut}:c1={cut}:c2={cut},{small}[bd];'
            f'[b2][b4]blend=all_mode=grainextract,{crop},{small}[bg];[bd][bg]vstack')
    stride = max(tw, ow)
    if outer:
        tail = ('[o]split[vo][bo];[s]split[vs][bs];' +
                outer.replace('[o]', '[vo]').replace('[s]', '[vs]').removesuffix('[d]') +
                f',pad={stride}:ih:0:0[top];{tail},pad={stride}:ih:0:0[bottom];[top][bottom]vstack[d]')
    else:
        tail = tail.replace('[bo]', '[o]').replace('[bs]', '[s]') + '[d]'

    def extract(data, y, width, height):
        return b''.join(data[i:i + width] for p in range(3)
                        for i in range((p * (oh + th) + y) * 2 * stride,
                                       (p * (oh + th) + y + height) * 2 * stride, stride))

    per, plane = (w * h) / (tw * th) / 255, tw * th
    case.full, case.lean, total = [], [], [0] * (3 * plane)
    fixed = str(getattr(case, 'spec', {}).get('note', '')).startswith(('打码 ', '去水印 ')) and not case.spec.get('needs_coverage')
    cells = []
    if fixed:
        for x, y, bw, bh in case.boxes:
            # 只算完全在框内的格，跨框的格不能替两处作证。
            cells.append([j * tw + i for j in range(math.ceil((y-y0)*th/h), (y+bh-y0)*th//h)
                          for i in range(math.ceil((x-x0)*tw/w), (x+bw-x0)*tw//w)])
    case.doubt = {}
    for buf in case.frames(tail, 'gbrp', stride * (th + oh) * 6):
        if outer:
            yield extract(buf, 0, ow, oh)
            buf = extract(buf, oh, tw, th)
        parts = [buf[p * 2 * plane:p * 2 * plane + plane] for p in range(3)]
        for number, ids in enumerate(cells, 1):
            if not any(part[i] >= FULL for part in parts for i in ids):
                case.doubt.setdefault(number, []).append(len(counts))
        counts.append(round(max(map(sum, parts)) * per))
        case.full.append(max(map(max, parts)) >= FULL)
        if total and not case.full[-1]:
            total = [a + b for a, b in zip(total, b''.join(buf[(p * 2 + 1) * plane:(p + 1) * 2 * plane] for p in range(3)))]
        else:
            total = []
    if total and counts:
        far = [abs(v / len(counts) - 128) for v in total]
        case.lean = [max(far[k::plane]) for k in range(plane)]


def block(box):
    """马赛克没写 --size 时这个框里一块的边长（像素）。上下最多四块：框贴着字时，五六块高的数字还读得出（最小的点阵数字是五行）。"""
    return max(6, min(200, math.ceil(min(box[2], box[3]) / 4)))


def cell(case, number):
    """第 number 个框打马赛克时真用的一块有多大：那一次跑完记在 结果.json 里（几个框各用多大，以前的版本是几个框共用的一个数）。
    拿大了去量，遮好的会说成没遮好；拿小了，没遮好的会说成看不准。没记的（自己写脚本的、草稿区清掉了的）照以前的默认算，偏小。"""
    try:
        used = json.loads((work_dir(case.project, case.folder.name) / '结果.json').read_text(encoding='utf-8'))['extra']['size']
        used = used if isinstance(used, list) else [used]
        if used and all(type(k) is int and k > 0 for k in used):
            return used[number - 1] if len(used) == len(case.boxes) else min(used)   # 数目对不上，不知道哪个是哪个的，取小的
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError):
        pass
    return max(6, min(40, round(min(min(b[2], b[3]) for b in case.boxes) / 6)))


def details(case, box, grid=0):
    """一个框里每一帧原来有多少细节、成片里差掉多少：{第几帧: [近看, 远看]}。近看是隔壁两个点差多少，远看是先缩到很小、只剩大块的明暗再比。
    各分成小格，每一份是 (原来的, 差掉的, 横着几格, 竖着几格)。差一两级的当没有：那是重编带来的。
    打马赛克的给 grid（一块的边长），多一份：原片每一块马赛克里头本来有多少明暗，小格和近看的一样。"""
    x, y, w, h = box
    right, below = "convolution=0m='0 0 0 0 -1 1 0 0 0':0rdiv=1:0bias=128", "convolution=0m='0 0 0 0 -1 0 0 1 0':0rdiv=1:0bias=128"
    graph, names, shapes = [f'[o]crop={w}:{h}:{x}:{y},format=gray,split[o0][o1];[s]crop={w}:{h}:{x}:{y},format=gray,split[s0][s1]'], [], []
    for n, side in enumerate((240, 24)):
        k = max(1.0, max(w, h) / side)
        tw, th = max(4, round(w / k)), max(4, round(h / k))
        shapes.append((max(1, tw // 8), max(1, th // 8)))
        cells = f'scale={shapes[n][0]}:{shapes[n][1]}:flags=area,pad={shapes[0][0]}:ih:0:0'
        graph.append(f'[o{n}]scale={tw}:{th}:flags=area,split[o{n}0][o{n}1];[s{n}]scale={tw}:{th}:flags=area,split[s{n}0][s{n}1]')
        for d, way in enumerate((right, below)):
            i = f'{n}{d}'
            graph.append(f"[o{i}]{way}[a{i}];[s{i}]{way},split[b{i}][c{i}];[b{i}]lut=c0='min(255,(val-128)*(val-128)/4)',{cells}[w{i}];"
                         f"[c{i}][a{i}]blend=all_mode=difference,lut=c0='min(255,val*val/4)',{cells}[f{i}]")
            names += [f'[w{i}]', f'[f{i}]']
    wide, size, out = shapes[0][0], shapes[0][0] * 4 * sum(ch for _, ch in shapes), {}
    if grid:
        gw, gh = -(-w // grid), -(-h // grid)
        full = f'pad={gw * grid}:{gh * grid}:0:0,fillborders=right={gw * grid - w}:bottom={gh * grid - h}:mode=smear,' if w % grid or h % grid else ''   # 凑不满一块的，照边上那一条补齐
        graph[0] = graph[0].replace('split[o0][o1]', 'split=3[o0][o1][g]')
        graph.append(f"[g]{full}split[g0][g1];[g0]scale={gw}:{gh}:flags=area,scale={gw * grid}:{gh * grid}:flags=neighbor[g2];"
                     f"[g1][g2]blend=all_mode=difference,lut=c0='min(255,val*val/4)',crop={w}:{h}:0:0,scale={shapes[0][0]}:{shapes[0][1]}:flags=area[inner]")
        names.append('[inner]')
        size += wide * shapes[0][1]
    for k, buf in enumerate(case.frames(';'.join(graph) + ';' + ''.join(names) + f'vstack=inputs={len(names)}[d]', 'gbrp', size)):
        if len(buf) != size:   # 没读全的不算看过
            continue
        at, out[k] = 0, []
        for cw, ch in shapes:
            planes = []
            for _ in range(4):   # 往右的：原来的、差掉的；往下的：原来的、差掉的
                planes.append([v for r in range(ch) for v in buf[at + r * wide:at + r * wide + cw]])
                at += ch * wide
            out[k].append(([p + q for p, q in zip(planes[0], planes[2])], [p + q for p, q in zip(planes[1], planes[3])], cw, ch))
        if grid:
            inner = list(buf[at:])
            out[k].append((inner, inner, *shapes[0]))
    return out


def settled(views, mosaic):
    """遮住了没有：细节没了回 True，还在回 False，原来就没什么细节、说不准回 None。"""
    def lost(was, off, *_):
        ids = [i for i, v in enumerate(was) if v >= DETAIL]
        return sum(off[i] for i in ids) / sum(was[i] for i in ids) if ids else None

    if len(views) > 2:
        state, (was, *rest), inner = settled(views[:2], mosaic), views[0], views[2][0]
        if state is not False:
            return state
        # 看着像没遮上。马赛克每一块里头本来就是平的（一片纯色，或者两块颜色正好在块边上相接），打没打都一个样：不算细节，剩下的再判一遍
        kept = [v if i >= DETAIL else 0 for v, i in zip(was, inner)]
        if max(inner) < DETAIL or max(was) >= DETAIL > max(kept):
            return None
        return settled([(kept, *rest), views[1]], mosaic)
    near, far = (lost(*view) for view in views)
    if near is None:   # 近看是平的（虚的、暗的、一片纯色）：远看大块的明暗也换了才算遮住；马赛克会把大块切成方格，一点没变就是没打上
        return None if far is None else True if far >= GONE else False if mosaic and far < 0.1 else None
    if near < GONE:   # 没遮的重编一遍，大块的明暗一点不差；换了三成以上，是遮了、可是遮得淡
        return None if far is not None and far >= 0.3 else False
    return None if far is not None and far < 0.1 else True   # 只少了细颗粒，大样子原封不动：可能是重编抹掉的


def outside_of(view, box, old):
    """框里碰到 old 这几个框的小格都不看（当成没有细节）。"""
    was, off, cw, ch = view
    x, y, w, h = box
    keep = [not any(bx < x + (i % cw + 1) * w / cw and x + i % cw * w / cw < bx + bw and by < y + (i // cw + 1) * h / ch and y + i // cw * h / ch < by + bh
                    for bx, by, bw, bh in old) for i in range(cw * ch)]
    return [v if k else 0 for v, k in zip(was, keep)], off, cw, ch


def masked_before(case):
    """素材本来就带着遮挡的（在打过码的成片上接着做）：前面那几件遮的是哪个框、落在这件活的第几帧到第几帧，[(框, 从, 到)]。
    只认位置固定、软件检查没说不行、中间没挪过画面的；说不清的不算，照没遮过来查。"""
    try:
        here = masked._roots(case.project, case.spec['source']['file'], max(0.0, case.first - case.start), max(0.0, case.first - case.start) + case.dur)[0]
        if not here['chain'] or not here['exact'] or not all(masked._hides(x) or x.get('auto') for x in (masked._spec(case.project, name) for name in here['chain'])):
            return []
        out = []
        for name in sorted(masked._covered(case.project, here['chain'])):
            spec = masked._spec(case.project, name)
            if not masked._hides(spec) or spec.get('needs_coverage') or spec['intent'].get('where') != 'box' or masked._failed(case.project, name):
                continue
            there = masked._roots(case.project, f'{HOME}/{name}/{OUT}', 0.0, math.inf)[0]
            if there['exact'] and there['file'] == here['file']:
                a, b = (min(case.n, round((there[k] - here['lo']) * float(case.fps))) for k in ('lo', 'hi'))
                out += [(box, a, b) for box in spec['intent']['boxes']]
        return out
    except masked.BROKEN:
        return []


def look_again(case):
    """粗看没有一小块整块变了的那几帧（case.doubt），再比一遍细节：原来看得见的没了，是遮住了；还在，是没遮上；
    本来就没什么细节的、前面已经遮过的，从画面上比不出来，留给人看。回 ({第几个框: 没遮上的第一帧}, [(第几个框, 比不出来的那几帧, 是不是前面遮过)])。"""
    bad, unsure, before, mosaic = {}, [], None, str(case.spec.get('note') or '').startswith('打码 马赛克')
    for number, frames in case.doubt.items():
        box, plain, again = case.boxes[number - 1], [], []
        seen = details(case, box, cell(case, number) if mosaic else 0)
        for k in frames:
            views = seen.get(k)
            state = settled(views, mosaic) if views else False
            if state is not True and views:
                before = masked_before(case) if before is None else before
                old = [b for b, start, stop in before if start <= k < stop]
                if old and state is False:
                    state = settled([outside_of(view, box, old) for view in views], mosaic)
                if old and state is None:
                    again.append(k)
                    continue
            if state is False:
                bad.setdefault(number, k)
            elif state is None:
                plain.append(k)
        unsure += [(number, ks, past) for ks, past in ((plain, False), (again, True)) if ks]
    return bad, unsure


def ask(case, unsure):
    """比不出来的那几处怎么说。秒数照用户给的那份原片数。"""
    given = case.spec.get('carried') or case.spec
    begin, out = float(given['range']['first']) - float(given['source'].get('start') or 0), []
    for number, frames, past in unsure:
        runs = []
        for k in frames:
            if runs and k == runs[-1][1] + 1:
                runs[-1][1] = k
            else:
                runs.append([k, k])
        when = '、'.join(f'{begin + a / float(case.fps):.2f} 到 {begin + (b + 1) / float(case.fps):.2f} 秒' for a, b in runs[:3]) + (f'等 {len(runs)} 处' if len(runs) > 3 else '')
        why = '前面已经遮过，软件认不准这一次改没改动' if past else '画面细节太少，软件认不准遮住没有'
        out.append(f'第 {number} 个框在原片第 {when}，{why}。')
    return out


def redone(case, counts, most=24, side=240):
    """框里原来看得见的细节（隔壁两个点差多少），被改掉了几成，原来有多少：(几成, 多少)。抽着看，大框先缩小，只看大样子。
    去掉一行淡字，那点细节全没了；重编一遍，只差一点。原来就没什么细节的（很暗、一片平）说不准，看第二个数。"""
    x0, y0, w, h = union(case)
    k = max(1.0, max(w, h) / side)
    tw, th = max(4, round(w / k / 2) * 2), max(4, round(h / k / 2) * 2)
    picks = {round(i * (case.n - 1) / (most - 1)) for i in range(most)} | set(sorted(range(len(counts)), key=lambda i: -counts[i])[:6])
    shape, keep, out = f'crop={w}:{h}:{x0}:{y0},scale={tw}:{th}:flags=area,format=gray', '+'.join(f'eq(n,{p})' for p in sorted(picks)), []
    for buf in case.frames(f"[o]{shape}[oc];[s]{shape}[sc];[sc][oc]vstack,select='{keep}'[d]", 'gray', tw * th * 2):
        src, new, was, off = buf[:tw * th], buf[tw * th:], 0, 0
        for step, stop in ((1, tw - 1), (tw, tw)):   # 右边一个点，下边一个点
            for r in range(0, tw * (th - 1), tw):
                for a, b, c, d in zip(src[r:r + stop], src[r + step:r + step + stop], new[r:r + stop], new[r + step:r + step + stop]):
                    was += (b - a) ** 2
                    off += (b - a - d + c) ** 2
        out.append((off / max(was, 1), was / (2 * (tw - 1) * (th - 1))))
    return sorted(out)[len(out) // 2] if out else (0.0, 0.0)


def untouched(case, counts):
    """框里其实没动过。片子重编一遍，边上总有些像素差得多，不能就当成改过了：真改过的，总有一小块几乎整块都变了。
    一块都没有的，再看从头到尾偏得明显的小块：重编的差一帧一个样，平均下来抵掉了。有几块、占到百分之一就算改过。
    细线、淡字占不到那么多，可是比旁边的块高出一截，又有像素差得多，一块就算。只有几帧的抵不干净，不这么看。
    还不够的，要遮住、去掉东西的活再看原来的细节是不是几乎全没了；别的活（调色、磨皮）本来就改得淡，宁可当它动过。"""
    if not case.full:
        return not any(counts)
    if any(case.full) or any(counts) and not case.covers:
        return False
    far = sum(x > (10 if case.covers else 3) for x in case.lean)
    if far >= max(min(3, math.ceil(len(case.lean) / 20)), len(case.lean) / 100):
        return False
    if not any(counts):   # 一个像素都没差过 CHANGED：细节变了也可能是重编抹掉了颗粒，不拿它当做上了
        return True
    usual = sorted(case.lean)[len(case.lean) // 2] if case.lean else 0   # 大红大黄的底，重编会整个偏一点，要比它高出一截才算
    if len(counts) >= 8 and any(x > max(10, 2.5 * usual) for x in case.lean):
        return False
    share, was = redone(case, counts)
    return not (share >= 0.8 and was >= 2)   # 真去掉的，细节几乎全没了；重编抹掉颗粒的，变一半上下


def in_boxes(case, x, y):
    return any(bx <= x < bx + bw and by <= y < by + bh for bx, by, bw, bh in case.boxes)


def footprint(src, out, w, h):
    """改过的像素（任一通道差超过 CHANGED）的下标集合。先按行比字节，没变的行不逐个看。"""
    marks, line = set(), w * 3
    for r in range(h):
        a, b = src[r * line:(r + 1) * line], out[r * line:(r + 1) * line]
        if a != b:
            for c in range(w):
                if max(abs(a[c * 3] - b[c * 3]), abs(a[c * 3 + 1] - b[c * 3 + 1]), abs(a[c * 3 + 2] - b[c * 3 + 2])) > CHANGED:
                    marks.add(r * w + c)
    return marks


def near(marks, w, h, reach):
    """离改动 1 到 reach 像素以内（不含改动本身）的下标。"""
    edge, frontier = set(), set(marks)
    for _ in range(reach):
        grown = set()
        for p in frontier:
            r, c = divmod(p, w)
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    q = (r + dr) * w + c + dc
                    if 0 <= r + dr < h and 0 <= c + dc < w and q not in marks and q not in edge:
                        grown.add(q)
        edge |= grown
        frontier = grown
    return edge


def palette(data, ids, most=160):
    ids = sorted(ids)
    step = max(1, len(ids) // most)
    return [tuple(data[p * 3:p * 3 + 3]) for p in ids[::step]]


def background_palette(data, count, excluded, most=160):
    """沿用 palette 的采样次序。跳过已知的前景像素，不必列出所有背景像素。"""
    omit = sorted(excluded)
    size = count - len(omit)
    colors, i = [], 0
    for rank in range(0, size, max(1, size // most)):
        while i < len(omit) and omit[i] <= rank + i:
            i += 1
        p = 3 * (rank + i)
        colors.append(tuple(data[p:p + 3]))
    return colors


def closest(color, colors):
    return min(colors, key=lambda c: sum((a - b) ** 2 for a, b in zip(color, c)), default=None)


def tinted(color, base, removed):
    """这个颜色是不是从 base（背景）往「原来那块」特有的颜色偏过去了：离 base 30 以上，偏的方向对着原来那块里最像它的颜色。
    1 像素宽的残点编码以后颜色会糊开（4:2:0），既不像原来的颜色也不像背景，所以看方向不看距离。"""
    u = [a - b for a, b in zip(color, base)]
    far = sum(x * x for x in u) ** 0.5
    if far < 30:
        return False
    mark = closest(color, removed)
    v = [a - b for a, b in zip(mark, base)] if mark else [0, 0, 0]
    size = sum(x * x for x in v) ** 0.5
    if size < 30:
        return False
    dot = sum(a * b for a, b in zip(u, v))
    return dot / (far * size) >= 0.6 and dot / size >= 0.3 * size


def median_around(data, w, h, p, reach=3):
    r, c = divmod(p, w)
    cells = [((rr * w + cc) * 3) for rr in range(max(0, r - reach), min(h, r + reach + 1)) for cc in range(max(0, c - reach), min(w, c + reach + 1))]
    return tuple(sorted(data[q + ch] for q in cells)[len(cells) // 2] for ch in range(3))


def bins(colors, spread=1):
    """颜色归到 16 级一格的格子里，带上前后左右 spread 格：拿来很快地判断「像不像这几个颜色」。"""
    out = set()
    for r, g, b in colors:
        for dr in range(-spread, spread + 1):
            for dg in range(-spread, spread + 1):
                for db in range(-spread, spread + 1):
                    out.add(((r >> 4) + dr, (g >> 4) + dg, (b >> 4) + db))
    return out


def lingering(out, inner, pixels, removed_bins):
    """框里（inner 是框里像素的下标）还有多少像素是原来那块特有的颜色：像要去掉的东西，又不像这一帧框外的背景。"""
    look = removed_bins - bins(background_palette(out, pixels, inner, 400))
    if not look:
        return 0
    return sum(1 for p in inner if (out[p * 3] >> 4, out[p * 3 + 1] >> 4, out[p * 3 + 2] >> 4) in look)


def residue(case, region, src, out):
    """一帧里改动边上还像原来那块的像素：返回 (改动的像素数, 可疑的位置, 原来那块特有的颜色)。"""
    x0, y0, w, h = region
    marks = {p for p in footprint(src, out, w, h) if in_boxes(case, x0 + p % w, y0 + p // w)}
    if not marks:
        return 0, [], []
    ring, far = near(marks, w, h, RING), near(marks, w, h, FAR)
    background = background_palette(out, w * h, marks | far)
    # 原来那块「特有」的颜色：和背景里所有颜色都差得远的那些（轮廓线这类到处都有的颜色不算，否则把旁边真的线当成残留）
    removed = [c for c in palette(src, marks) if (b := closest(c, background)) is None or sum((x - y) ** 2 for x, y in zip(c, b)) >= 1600]
    look = (marks | ring) if case.intent.get('what') == '去掉' else ring   # 换成的东西可能本来就和原来的颜色像，只看它的边
    flagged = []
    for p in look if removed else ():
        r, c = divmod(p, w)
        color = out[p * 3:p * 3 + 3]
        # 先粗筛：和上下左右两格外的四个像素都差得开，才是一小点（成片的大块颜色四周就是它自己）
        others = [out[q * 3:q * 3 + 3] for q in (p - 2, p + 2, p - 2 * w, p + 2 * w) if 0 <= q < w * h and abs(q % w - c) <= 2]
        if not others or min(max(abs(a - b) for a, b in zip(color, o)) for o in others) < 16:
            continue
        if tinted(tuple(color), median_around(out, w, h, p), removed):   # 再细看：和四周的中间色比，偏的方向对着原来那块特有的颜色
            flagged.append((x0 + p % w, y0 + p // w))
    return len(marks), (flagged if len(flagged) >= 2 else []), removed


def pick_frames(case, region, counts):
    """逐像素看哪几帧：均匀抽（框大时按像素总数少抽），加上每帧粗看时改动突然变少的帧。"""
    w, h = region[2], region[3]
    most = max(30, min(MOST_FRAMES, PIXELS // max(1, w * h)))
    even = list(range(case.n)) if case.n <= most else sorted({round(i * (case.n - 1) / (most - 1)) for i in range(most)})
    dips = [k for k in range(case.n) if counts[k] and counts[k] < 0.7 * min(counts[max(0, k - 1)] or counts[k], counts[min(case.n - 1, k + 1)] or counts[k])]
    return sorted(set(even) | set(dips[:300])), len(even) < case.n


def crops(case, region, picks):
    """成片和原片在 region 那一块的逐帧 RGB，只给 picks 里的帧，一帧一份：(第几帧, 原片, 成片)。"""
    x0, y0, w, h = region
    keep = '+'.join(f'eq(n,{k})' for k in picks) if len(picks) < case.n else None
    tail = f'[o]crop={w}:{h}:{x0}:{y0}[oc];[s]crop={w}:{h}:{x0}:{y0}[sc];[sc][oc]vstack' + (f",select='{keep}'" if keep else '') + '[d]'
    size = w * h * 3
    for k, buf in zip(picks, case.frames(tail, 'rgb24', 2 * size)):
        yield k, buf[:size], buf[size:]


def inspect(case, problems, counts=None):
    """框里：每一帧粗看（漏改的帧，头尾和连着几帧都算），抽的帧逐像素看残留和硬边。返回 (过没过, 小结, 留给对比图的帧, 每帧可疑位置, 每帧改动)。"""
    if counts is None:
        counts = box_counts(case)
    if len(counts) != case.n:
        problems.append(f'逐帧看框里时成片有 {len(counts)} 帧，原片这一段是 {case.n} 帧。')
        return False, f'成片 {len(counts)} 帧', {}, {}, counts
    region = union(case, 16)
    removing = case.intent.get('what') in ('去掉', '换成')
    doubt = getattr(case, 'doubt', {})
    bad, unsure = look_again(case) if doubt else ({}, [])
    case.asks = ask(case, unsure) if unsure else []
    for number, frame in bad.items():
        problems.append(f'第 {number} 个框在第 {frame} 帧看不出明显改动，请逐帧确认是否遮住。')
    if (bad or not doubt) and untouched(case, counts):   # 每一帧的细节都比过、没有哪一帧还露着的，不用再看整件动没动过
        same = not any(counts) and max(case.lean or [0]) <= 3
        problems.append(f'意图里说要在{case.box_words()}里{case.intent.get("what")}，' + ('成片框里和原片一样，什么都没改。' if same else
                        '框里几乎看不出改动，多半没做上。打开对比图看一眼：真去掉了、盖住了就照用，不要为了这句把码打大、打重；没有的，把这一件重做。'))
        kept = {k: (src, out) for k, src, out in crops(case, region, sorted({0, case.n // 2, case.n - 1}))}
        return False, f'每帧都看了，{case.n} 帧框里都{"没改" if same else "几乎看不出改动"}', kept, {}, counts
    w, h = region[2], region[3]
    room = max(3, min(8, 150_000_000 // (6 * w * h)))   # 留给对比图的帧：框大时少留几帧，不占太多内存
    biggest = max(range(case.n), key=counts.__getitem__)
    if not removing:
        kept = {k: (src, out) for k, src, out in crops(case, region, sorted({0, case.n // 2, case.n - 1, biggest}))}
        return not bad, f'每帧都看了，框里改了的 {sum(1 for c in counts if c)} 帧', kept, {}, counts
    picks, sampled = pick_frames(case, region, counts)
    typical = sorted(c for c in counts if c)[len([c for c in counts if c]) // 2] if any(counts) else 0   # 改得很淡的，一个像素都够不上 CHANGED
    marks, edges, kept, removed = {}, [], {}, []
    show = set(picks[::max(1, len(picks) // 3)][:3]) | {biggest}
    for k, src, out in crops(case, region, picks):
        size, spots, colors = residue(case, region, src, out)
        if spots:
            marks[k] = spots
        if len(removed) < 400:
            removed += colors[:20]
        edges += hard_edges(case, k, src, out, region)
        if (k in show or (spots and len(marks) <= 3)) and len(kept) < room:
            kept[k] = (src, out)
    # 漏改：这一帧框里改得比平常少很多，而且框里还留着原来那块特有的颜色（头尾帧、连着几帧也查得到；那几帧本来就没有那东西的不算）
    missed = []
    low = [k for k, c in enumerate(counts) if c < MISSED * typical]
    if removed and low and typical >= 8:
        look = bins(removed)
        x0, y0 = region[0], region[1]
        # 只列框内像素，重叠部分只算一次。框外沿用原来的等距取样。
        inner = {(y - y0) * w + x - x0 for bx, by, bw, bh in case.boxes
                 for y in range(max(by, y0), min(by + bh, y0 + h))
                 for x in range(max(bx, x0), min(bx + bw, x0 + w))}
        chosen = low if len(low) <= 300 else [low[round(i * (len(low) - 1) / 299)] for i in range(300)]
        for k, src, out in crops(case, region, chosen):
            left = lingering(out, inner, w * h, look)
            if left >= max(4, 0.1 * typical):
                missed.append((k, left))
                if len(missed) <= 2:
                    kept[k] = (src, out)
    for k, spots in list(marks.items())[:3]:
        xs, ys = [s[0] for s in spots], [s[1] for s in spots]
        problems.append(f'{case.where(k)}改动边上 ({min(xs)}, {min(ys)}) 到 ({max(xs)}, {max(ys)}) 一带有 {len(spots)} 个像素还是原来那块的颜色（残留，原尺寸不容易看到，放大看对比图里的红框）。')
    if len(marks) > 3:
        problems.append(f'边上有残留的还有 {len(marks) - 3} 帧。')
    for k, left in missed[:3]:
        problems.append(f'{case.where(k)}框里只改了 {counts[k]} 个像素（这件活平常每帧改 {typical} 个左右），框里还有 {left} 个像素是原来那块的颜色：这一帧多半漏改了。')
    if len(missed) > 3:
        problems.append(f'像这样漏改的还有 {len(missed) - 3} 帧。')
    problems += edges[:3]
    focus = [k for k in marks if k in kept][:3] + [k for k, _ in missed[:2]]   # 对比图先放有问题的帧
    kept = {k: kept[k] for k in focus + [k for k in kept if k not in focus]}
    ok = not marks and not missed and not edges and not bad
    note = f'每帧都粗看了；逐像素看了 {len(picks)} 帧' + ('（均匀抽的，加上改动突然变少的帧）' if sampled else '')
    return ok, note, kept, marks, counts


def hard_edges(case, k, src, out, region):
    """改动顶到框边：框边上改过的像素和框外紧挨着的那个像素差得比原来大很多，连着 6 个以上就是一道硬边。"""
    x0, y0, w, h = region
    found = []

    def px(data, x, y):
        q = ((y - y0) * w + (x - x0)) * 3
        return data[q:q + 3]

    for bx, by, bw, bh in case.boxes:
        sides = [('上', [(x, by, x, by - 1) for x in range(bx, bx + bw)]), ('下', [(x, by + bh - 1, x, by + bh) for x in range(bx, bx + bw)]),
                 ('左', [(bx, y, bx - 1, y) for y in range(by, by + bh)]), ('右', [(bx + bw - 1, y, bx + bw, y) for y in range(by, by + bh)])]
        for name, pairs_ in sides:
            run = best = 0
            for ix, iy, ox, oy in pairs_:
                if not (x0 <= ox < x0 + w and y0 <= oy < y0 + h):
                    run = 0
                    continue
                a, b, s, t = px(out, ix, iy), px(out, ox, oy), px(src, ix, iy), px(src, ox, oy)
                jump = max(abs(p - q) for p, q in zip(a, b)) - max(abs(p - q) for p, q in zip(s, t))
                run = run + 1 if jump > 40 and max(abs(p - q) for p, q in zip(a, s)) > CHANGED else 0
                best = max(best, run)
            if best >= 6:
                found.append(f'{case.where(k)}框的{name}边有一道 {best} 像素长的硬边：改动顶到了框边，框外那边没跟着变。把框放大重新建活，或者让改动在框边前收住。')
    return found


# ---- 画面：只调颜色时东西的位置不变 ----
def structure(s, o, tw, size):
    """两张小灰度图的轮廓有多像（-1 到 1）。都是平的算一样；一张有轮廓、一张平了（比如成片变成一片纯色）算完全不像。"""
    def grad(g):
        return [abs(g[i + 1] - g[i]) + abs(g[i + tw] - g[i]) for i in range(size - tw - 1)]

    a, b = grad(s), grad(o)
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    va, vb = sum((x - ma) ** 2 for x in a), sum((y - mb) ** 2 for y in b)
    flat_a, flat_b = va < len(a) * 0.25, vb < len(b) * 0.25
    if flat_a or flat_b:
        return 1.0 if flat_a and flat_b else 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5


def layout_pairs(case, out_frames):
    """只调颜色时拿来比的帧：(成片第几帧, 原片第几帧)。时长不变就是同一帧；变速 x 倍时成片第 j 帧对着原片第 round(j*x) 帧。"""
    t = case.intent.get('time') or {}
    x = float(t.get('x', 1)) if t.get('mode') == '变速' else 1.0
    want = min(SAMPLE, out_frames)
    js = sorted({round(i * (out_frames - 1) / max(1, want - 1)) for i in range(want)})
    pairs, last = [], -1
    for j in js:
        k = min(case.n - 1, round(j * x))
        if k > last:
            pairs.append((j, k))
            last = k
    return pairs


def beside(case, pairs, tw, th, sample):
    """素材是软件换上的带码那份（carry.py）：那份已经重新压过一遍，噪点、颜色先变了一截，和它比会把做好的说成没做。
    改和用户给的那份原片比，遮住的几块不算，差得一样多才算改了；标准不变。不是带着码做的、遮住的位置说不清的，回 False，照原来的结果。"""
    had = case.spec.get('carried')
    if not had:
        return False
    try:
        jobs = [json.loads((case.project / HOME / name / '活.json').read_text(encoding='utf-8-sig'))['intent'] for name in had['names']]
        if not jobs or any(x.get('where') != 'box' for x in jobs):
            return False
        boxes, src, rng, bare = [b for x in jobs for b in x['boxes']], had['source'], had['range'], copy.copy(case)
        bare.source, bare.first, bare.start = inside(case.project, src['file'], '原片'), float(rng['first']), float(src.get('start') or 0)
        bare.fill = float(rng['fill']) if rng.get('fill') is not None else None
        bare.matrix, bare.range = src.get('matrix', 'bt601'), 'pc' if src.get('range') == 'full' else 'tv'
        if bare.matrix not in MATRICES:
            return False
        kx, ky, size = tw / case.w, th / case.h, tw * th
        seen = [i for i in range(size) if not any(x * kx - 2 < i % tw < (x + w) * kx + 1 and y * ky - 2 < i // tw < (y + h) * ky + 1 for x, y, w, h in boxes)]
        raw = bare.pair(f"[o]select='{'+'.join(f'eq(n,{j})' for j, _ in pairs)}',{sample}[og];[s]select='{'+'.join(f'eq(n,{q})' for _, q in pairs)}',{sample}[sg];[sg][og]vstack[d]", 'gbrp')
    except (OSError, ValueError, KeyError, TypeError, Unable):
        return False
    for i in range(len(raw) // (6 * size) if seen else 0):
        frame = raw[i * 6 * size:(i + 1) * 6 * size]
        if sum(abs(frame[2 * c * size + q] - frame[(2 * c + 1) * size + q]) for c in range(3) for q in seen) >= 3 * len(seen):
            return True
    return False


def same_layout(case, problems, out_frames):
    tw, th = max(8, case.w // 8), max(8, case.h // 8)
    pairs = layout_pairs(case, out_frames)
    keep_o, keep_s = '+'.join(f'eq(n,{j})' for j, _ in pairs), '+'.join(f'eq(n,{k})' for _, k in pairs)
    # Reindex both sampled streams. vstack synchronizes timestamps, so keeping
    # the original PTS would repeat source frames when the output is sped up.
    sample = f'scale={tw}:{th}:flags=area,format=gbrp,setpts=N'
    raw = case.pair(f"[o]select='{keep_o}',{sample}[og];[s]select='{keep_s}',{sample}[sg];"
                    '[sg][og]vstack[d]', 'gbrp')
    size, low, moved, seen = tw * th, [], [], 0
    def luminance(g, b, r):
        return bytes((150 * gg + 29 * bb + 77 * rr) >> 8 for gg, bb, rr in zip(g, b, r))

    for i, (j, _) in enumerate(pairs):
        frame = raw[i * 6 * size:(i + 1) * 6 * size]
        if len(frame) < 6 * size:
            break
        sg, og, sb, ob, sr, or_ = (frame[c * size:(c + 1) * size] for c in range(6))
        r = structure(luminance(sg, sb, sr), luminance(og, ob, or_), tw, size)
        seen += 1
        if r < 0.85:
            moved.append((j, r))
        delta = sum(sum(map(abs, map(sub, a, b))) for a, b in ((sg, og), (sb, ob), (sr, or_)))
        low.append(delta / (3 * size) < 1.0)
    for j, r in moved[:3]:
        problems.append(f'成片第 {j} 帧画面里东西的位置或形状变了（轮廓相关只有 {r:.2f}），意图里说只调颜色。')
    if seen < len(pairs):
        problems.append(f'只调颜色的抽查要看 {len(pairs)} 帧，成片只读出 {seen} 帧。')
    none = bool(low) and all(low) and not beside(case, pairs, tw, th, sample)
    if none:
        problems.append('意图里说要调颜色，成片和原片几乎一样，没看出调了什么。')
    return not moved and seen == len(pairs) and not none, f'抽查了 {seen} 帧的轮廓'


# ---- 时间和颜色标签 ----
def asked_of(spec):
    """活.json 里要处理的那几秒，按帧自己的时间；没记的给 None。以前的版本碰到不从 0 起的文件（摄像机的 ts 常从 1.4 秒起），把从头数的秒直接当成帧的时间，
    多半整段做早了，后面少了一截；也可能当时自己把那一截加上了，本来就对，分不清。没有 from_head 的，照做早了的换回来（重做以后，旧的多遮的那一截还留着，见 shell/cut/post.cjs 的 scan）。
    没写起止、照文件头尾填的一定对，不动。和 shell/cut/post.cjs 的 askedOf 同一套"""
    rng, src = spec['range'], spec['source']
    asked, start, long = rng.get('asked'), float(src.get('start') or 0), float(src.get('duration') or 0)
    if not (isinstance(asked, list) and len(asked) == 2 and all(isinstance(x, (int, float)) for x in asked)):
        return None
    a, b = asked
    if start > 0.1 and not rng.get('from_head'):
        a, b = a if abs(a - start) <= 0.002 else a + start, b if long and b >= start + long - 0.02 else b + start
    return [a, b]


def uncovered(case):
    """要处理的那几秒里，成片没做到的：[(从, 到)]，按帧自己的时间。以前的版本碰到画面停住不动的录屏、丢了几帧的监控，只做了有帧的那一小截。
    挨着片子头尾差 0.1 秒以内的，是声音早一点、长一点，时间线会用处理好的那一帧顶上，不算（和 shell/cut/post-guard.cjs 的 target 同一套）。"""
    rng, src, step = case.spec['range'], case.spec['source'], 1 / float(case.fps)
    asked = asked_of(case.spec)
    if not asked:
        return []
    until = float(src.get('start') or 0) + float(src.get('duration') or 0) if src.get('duration') else None
    a, b, first, last = asked[0], asked[1] if until is None else min(asked[1], until), case.first, case.first + case.n * step
    begin = a if first - a > 0.1 + 1e-6 or a - first > step * 1.02 + 0.002 else first
    out = [(begin, min(first, b))] if first - begin > 1e-6 else []
    if b - last > (0.1 + 1e-6 if until is not None and until - b <= 0.02 else step / 2 + 0.005):
        out.append((max(last, begin), b))
    return out


def even_times(case, times, problems):
    """成片每一帧的时间要均匀（一帧一个帧长）：帧数对、时间戳却被拉长或中间停住的成片，按顺序配帧时看不出来，这里看得出。"""
    step = 1 / float(case.fps)
    for k, t in enumerate(times):
        if abs(t - times[0] - k * step) > max(0.02 * step, 0.0011):
            problems.append(f'成片第 {k} 帧的时间是 {t - times[0]:.3f} 秒，按 {case.fps} 帧每秒应该是 {k * step:.3f} 秒：每帧的时间不均匀，放出来的时长和原片对不上。')
            return False
    return True


def same_tags(case, out, problems):
    src = case.spec['source']
    want = {k: v for k, v in (src.get('tags') or {}).items() if k in ('color_space', 'color_primaries', 'color_transfer') and v and v != 'unknown'}
    bad = [k for k in ('color_space', 'color_primaries', 'color_transfer') if want.get(k) != out['tags'].get(k)]
    if out['range'] != src.get('range', 'limited'):
        problems.append(f'成片的色彩范围是 {"全范围" if out["range"] == "full" else "有限范围"}，原片是 {"全范围" if src.get("range") == "full" else "有限范围"}：播放器会把黑白层次放得不一样。')
    for k in bad:
        problems.append(f'成片的色彩标签 {k} 是 {out["tags"].get(k) or "没写"}，原片是 {want.get(k) or "没写"}：播放器会按不同的颜色放。照原片写回标签。')
    return not bad and out['range'] == src.get('range', 'limited')


# ---- 声音 ----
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


def after(path, track, at):
    """这条声音是不是过了第 at 刻才开始（差 0.05 秒以内不算）。工具包平常从读到的第一个样本算起，这样的一段声音会整个挪早；检查也那样读的话，两边一起早，就看不出来。"""
    got = re.search(r'\d+\.\d+', asked('ffprobe', '-v', 'error', '-select_streams', f'a:{track}', '-show_entries', 'stream=start_time', '-of', 'csv=p=0', str(path)) or '')
    return bool(got) and float(got[0]) > at + 0.05


def pcm(file, track=0, channels=1, start=None, length=None, whole=None):
    """一条音轨按 8 kHz、channels 个声道交错的 16 位样本。whole：帧不匀、画面比声音晚开始这类，工具包 job.py 是照帧自己的时间截声音的（_src、_sound），
    这里给 (从哪一刻起, 先跳到哪)，用同一种读法，开头缺的补静音。跳着读和从头读，mkv 按毫秒记的时间会差出不到一毫秒，比起来就像变了声音。
    ts、mpg 平常也这样读，再给一个 False：照工具包平常的写法，从读到的第一个样本算起，不补静音。它们记时间的刻度和声音的样本对不齐，两种读法会差出一个样本，高音多的声音比起来也像变了。"""
    args, shape = ['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error'], []
    if whole:
        first, skip, held = (*whole, True)[:3]
        args += [*(['-ss', f'{skip:.3f}'] if skip > 0 else []), '-copyts', '-i', str(file)]
        shape = ['-af', f'atrim=start={first:.6f}:end={first + length:.6f},' + (f'asetpts=PTS-({first:.6f})/TB,aresample=async=1:first_pts=0' if held else 'asetpts=PTS-STARTPTS')]
    else:
        seek, cut = hear_from(file, start) if start is not None else ([], '')
        args += ['-dts_delta_threshold', '1000000', *seek, '-i', str(file), *(['-t', f'{length:.6f}'] if length is not None else [])]
        shape = ['-af', cut] if start is not None else []
    code, raw, err = ff([*args, '-map', f'0:a:{track}', *shape, '-ac', str(channels), '-ar', str(RATE), '-f', 's16le', '-'])
    if code:
        raise Unable(f'读不出声音：{err.strip()[:200]}')
    return array.array('h', raw[:len(raw) // 2 * 2])


def envelope(samples, step=8):
    return [sum(map(abs, samples[i:i + step])) / step for i in range(0, len(samples) - step + 1, step)]


def level(samples):
    return 10 * math.log10(sum(map(mul, samples, samples)) / max(1, len(samples)) / 32768 ** 2 + 1e-12)


def align(expect, got):
    """成片的声音比该有的晚了几毫秒（-40 到 40，负数是早了）：在该有的声音最响的那一段（最长 20 秒）里找；
    差不多一样好的几个里挑离 0 最近的；太短找不了就当 0。"""
    ea, eb = envelope(expect), envelope(got)
    span = min(len(ea), len(eb))
    if span < 120:
        return 0
    win = min(span - 80, 20000)
    sums = [0.0]
    for v in ea:
        sums.append(sums[-1] + v)
    lo = max(range(40, span - 40 - win + 1), key=lambda s: sums[s + win] - sums[s])
    return min(range(-40, 41), key=lambda d: (round(sum(abs(ea[i] - eb[i + d]) for i in range(lo, lo + win)), 6), abs(d)))


def compare(expect, got, trim, lag=None):
    """两段单声道样本比一比：(晚了几毫秒, 差别比原声小几分贝, 原声的能量)。原声几乎没有时能量给 0。lag 给了就按它对齐，不再自己找。"""
    n = min(len(got), len(expect))
    trim = min(trim, n // 4)
    power = sum(map(mul, expect[trim:n - trim], expect[trim:n - trim])) / max(1, n - 2 * trim)
    if power < 32768 ** 2 * 1e-6:
        return 0, 0.0, 0.0
    lag = align(expect[:n], got[:n]) if lag is None else lag
    shift = lag * 8   # 包络一格 1 毫秒，换成采样点
    a = expect[trim + max(0, -shift):n - trim - max(0, shift)]
    b = got[trim + max(0, shift):trim + max(0, shift) + len(a)]
    diff = list(map(sub, a, b))
    return lag, 10 * math.log10(sum(map(mul, diff, diff)) / max(1, len(diff)) / power + 1e-12), power


def judge_sound(expect, got, channels, trim, frame, what, problems, label=''):
    """一条音轨：长度、对齐、内容。expect 和 got 都是 channels 个声道交错的样本。"""
    if abs(len(got) - len(expect)) / channels > RATE * max(0.05, frame):
        problems.append(f'成片{label}的声音长 {len(got) / channels / RATE:.2f} 秒，应该是 {len(expect) / channels / RATE:.2f} 秒。')
        return False
    mix = (lambda x: x) if channels == 1 else (lambda x: array.array('h', (sum(x[i:i + channels]) // channels for i in range(0, len(x) - channels + 1, channels))))
    lag, _, power = compare(mix(expect), mix(got), trim)   # 先按混成一个声道对齐：左右声道对调时对齐不受影响，下面逐个声道比就看得出
    if power and abs(lag) > 2:
        problems.append(f'成片{label}的声音和{what}错开了约 {lag} 毫秒（{"晚" if lag > 0 else "早"}了）。')
        return False
    for c in range(channels):
        e, g = expect[c::channels], got[c::channels]
        _, rest, power = compare(e, g, trim, lag)
        side = f'{label}{"第 " + str(c + 1) + " 声道" if channels > 1 else ""}'
        if not power:
            if level(g[:len(e)]) > -50:
                problems.append(f'原来{side}这一段几乎没有声音，成片里多出了声音。')
                return False
            continue
        if rest > -20:
            problems.append(f'成片{side}的声音和{what}不一样（差别只比原声小 {-rest:.0f} 分贝）。')
            return False
    return True


def sound(case, out, problems):
    mode = (case.intent.get('sound') or {}).get('mode', '不变')
    outs, frame = out['audio_streams'], 1 / float(case.fps)
    if mode == '任意':
        return True, '意图里声音随意，没查'
    if mode == '静音':
        loud = [k for k, ch in enumerate(outs) if level(pcm(case.output, k, ch)) > -60]
        for k in loud[:2]:
            problems.append(f'意图里说静音，成片第 {k + 1} 条音轨有声音。')
        return not loud, '成片没有声音' if not outs else f'成片 {len(outs)} 条音轨都是静音' if not loud else '有声音'
    if mode == '换成':
        spec = case.intent['sound']
        if not case.sound_file.is_file():
            problems.append(f'换成的声音文件 {spec["file"]} 不在了。')
            return False, '声音文件不在了'
        if spec.get('sha256') and digest(case.sound_file) != spec['sha256']:
            problems.append(f'换成的声音文件 {spec["file"]} 在建这件活以后被换过（指纹对不上）：要换声音就新建一件活。')
            return False, '声音文件被换过'
        if not outs:
            problems.append('成片没有声音，意图里说要换成另一段声音。')
            return False, '成片没有声音'
        if len(outs) > 1:
            problems.append(f'成片有 {len(outs)} 条音轨，换成声音时只该有一条。')
        ch = min(outs[0], facts_audio(case.sound_file))
        if ch != outs[0]:
            problems.append(f'成片的声音是 {outs[0]} 个声道，换成的那段是 {ch} 个声道。')
            return False, '声道数不一样'
        expect = pcm(case.sound_file, 0, ch, float(spec.get('at', 0)), case.dur)
        full = round(case.dur * RATE) * ch
        expect.extend([0] * max(0, full - len(expect)))   # 那段比这件活短：工具包在后面补静音，这里也照补
        ok = judge_sound(expect, pcm(case.output, 0, ch), ch, 120, frame, '说好的那段', problems)   # 两头各 10 毫秒淡入淡出，前后各 15 毫秒不比
        return ok and len(outs) == 1, '照说好的那段' if ok else '声音不对'
    srcs = facts(case.source)['audio_streams']
    if not srcs:
        if not outs:
            return True, '原片这一段没有声音，成片也没有'
        loud = [k for k, ch in enumerate(outs) if level(pcm(case.output, k, ch)) > -60]
        if loud:
            problems.append('原片这一段没有声音，成片多出了声音（意图里说声音不变）。')
        return not loud, '原片没有声音'
    if not outs:
        problems.append('成片没有声音，意图里说声音不变，原片这一段是有声音的。')
        return False, '成片没有声音'
    if len(outs) != len(srcs):
        problems.append(f'原片有 {len(srcs)} 条音轨，成片有 {len(outs)} 条：声音不变时每一条都要留着。')
        return False, '音轨数不一样'
    for k, (want, have) in enumerate(zip(srcs, outs)):
        label = f'第 {k + 1} 条音轨' if len(srcs) > 1 else ''
        if want != have:
            problems.append(f'成片{label}的声音是 {have} 个声道，原片是 {want} 个。')
            return False, '声道数不一样'
        held = case.fill is not None
        whole = (case.first, early(case.source, (min(case.first, case.fill) if held else case.first) - case.start), held) if held or loose(case.source) and not after(case.source, k, case.first) else None
        expect = pcm(case.source, k, want, case.first - case.start, case.dur, whole=whole)
        if not judge_sound(expect, pcm(case.output, k, want), want, 0, frame, '原片这一段', problems, label):
            return False, '声音和原片不一样'
    return True, f'{len(srcs)} 条音轨、每个声道都和原片这一段一样' if len(srcs) > 1 or srcs[0] > 1 else '和原片这一段一样'


def facts_audio(path):
    """一个声音文件第一条音轨的声道数（最多 8）。"""
    code, out, err = ff(['ffprobe', '-v', 'error', '-of', 'json', '-show_streams', '-select_streams', 'a:0', path])
    streams = json.loads(out or b'{}').get('streams', []) if not code else []
    if not streams:
        raise Unable(f'读不出 {Path(path).name} 的声音：{err.strip()[:200]}')
    return min(8, int(streams[0].get('channels') or 2))


# ---- 对比图 ----
def clusters(spots, reach=6):
    """把相距不到 reach 像素的点并成一块，返回每块的 (左, 上, 右, 下)。"""
    boxes = []
    for x, y in sorted(spots):
        for i, (a, b, c, d) in enumerate(boxes):
            if a - reach <= x <= c + reach and b - reach <= y <= d + reach:
                boxes[i] = (min(a, x), min(b, y), max(c, x), max(d, y))
                break
        else:
            boxes.append((x, y, x, y))
    return boxes


def private_pair(case):
    """只在两边都能直接给人看的时候写对比图。内部仍按原像素验收。"""
    if masked._hides(case.spec) or case.spec.get('auto'):
        return True
    try:
        for path, at in ((case.source, case.first - case.start), (case.output, 0)):
            film, _, _ = masked.safe(case.project, path, at, float(case.n / case.fps), '写对比图')
            if (case.project / film).resolve() != path.resolve():
                return True
        return False
    except masked.BROKEN:
        return True


def sheet(case, region, kept, marks, path):
    """放大对比图：每行左边原片、右边成片，红框是可疑的残留。kept 是查的时候留下的几帧（有问题的排在前面，再是改动最大的、均匀的几帧），最多 6 行。"""
    if private_pair(case):
        return []
    x0, y0, w, h = region
    order = sorted(list(kept)[:6])
    if not order:
        return []
    gap = 4
    zoom = max(1, min(4, 720 // max(w, 1), 2400 // max(1, len(order) * (h + gap))))
    W, H = 2 * w + gap, len(order) * (h + gap)
    canvas = bytearray(b'\x28' * (W * H * 3))
    for row, k in enumerate(order):
        s, o = kept[k]
        o = bytearray(o)
        for a, b, c, d in clusters(marks.get(k, [])):   # 挨着的残点并成一个框，框画在外面一圈，不盖住残点本身
            a, b, c, d = a - 3, b - 3, c + 3, d + 3
            for xx, yy in [(x, y) for x in range(a, c + 1) for y in (b, d)] + [(x, y) for y in range(b, d + 1) for x in (a, c)]:
                if x0 <= xx < x0 + w and y0 <= yy < y0 + h:
                    q = ((yy - y0) * w + xx - x0) * 3
                    o[q:q + 3] = b'\xff\x20\x20'
        for r in range(h):
            top = ((row * (h + gap) + r) * W) * 3
            canvas[top:top + w * 3] = s[r * w * 3:(r + 1) * w * 3]
            canvas[top + (w + gap) * 3:top + (2 * w + gap) * 3] = o[r * w * 3:(r + 1) * w * 3]
    code, _, err = ff(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-n', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-i', '-',
                       '-vf', f'scale={W * zoom}:{H * zoom}:flags=neighbor', '-frames:v', '1', '-q:v', '3', str(path)], data=bytes(canvas))
    return order if not code else []


def strip(case, path, count=4):
    """整张画面的活：抽几帧，原片和成片上下并排缩小。"""
    if private_pair(case):
        return []
    pick = sorted({round(i * (case.n - 1) / max(1, count - 1)) for i in range(min(count, case.n))})
    keep = '+'.join(f'eq(n,{k})' for k in pick)
    tw = 360 if case.w >= case.h else 240
    th = max(2, round(case.h * tw / case.w / 2) * 2)
    raw = case.pair(f"[o]scale={tw}:{th}[os];[s]scale={tw}:{th}[ss];[ss][os]vstack,select='{keep}'[d]")
    size = tw * th * 6
    tiles = [raw[i * size:(i + 1) * size] for i in range(len(raw) // size)]
    if not tiles:
        return []
    W, H = len(tiles) * tw, th * 2
    canvas = bytearray(W * H * 3)
    for i, t in enumerate(tiles):
        for r in range(H):
            canvas[(r * W + i * tw) * 3:(r * W + (i + 1) * tw) * 3] = t[r * tw * 3:(r + 1) * tw * 3]
    code, _, _ = ff(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-n', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{W}x{H}', '-i', '-',
                     '-frames:v', '1', '-q:v', '3', str(path)], data=bytes(canvas))
    return pick if not code else []


# ---- 同一件活一次只查一处、结论记在项目外 ----
@contextlib.contextmanager
def held(folder, wait=1200):
    """同一件活同一时间只让一处检查跑（AI 的 post check 和后期页自己起的检查可能撞上）：后来的等前面的查完。锁跟着进程走，进程没了锁就放开。锁文件在草稿区，不放在用户看得到的 后期/ 里。"""
    lock = open(work_dir(folder.parent.parent, folder.name) / layout.LOCK, 'a+b')
    try:
        until = time.monotonic() + wait
        while True:
            try:
                lock.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() > until:
                    raise Unable(f'这件活正被另一处检查，等了 {wait // 60} 分钟还没查完。过一会儿再查。')
                time.sleep(0.5)
        yield
    finally:
        lock.close()   # 关掉文件锁就放开了


def work_dir(project, job):
    """这件活在草稿区里的文件夹（做.py、检查.json、锁）：建出来，按真实路径还在项目里才用。"""
    place = layout.inside(project, layout.work_rel(job))
    if not place:
        raise Unable(f'项目里的 {layout.WORK} 指到了项目文件夹外面（链接或目录联接），软件不往那里写。')
    place.mkdir(parents=True, exist_ok=True)
    return place


def report_file(case):
    """检查.json 写在哪：旧项目里这件活的文件夹里已经有就接着写那一份，其余写草稿区。"""
    old = case.folder / '检查.json'
    return old if old.is_file() else work_dir(case.project, case.folder.name) / '检查.json'


def record_path(project, job):
    """软件验收记录放在哪：用户文件夹（核心总会在 CREATOR_USER_DIR 里写好）下的 后期验收/<项目>/<活>.json，不在任何项目里。没有用户文件夹给 None。"""
    top = os.environ.get('CREATOR_USER_DIR', '').strip()
    if not top:
        return None
    key = hashlib.sha256(os.path.normcase(str(Path(project).resolve())).encode('utf-8')).hexdigest()[:16]
    return Path(top) / '后期验收' / key / f'{job}.json'


def stamp(result, case, sound_sha, image_sha):
    """验收记录：这一次查的是哪一版成片、哪一版 活.json、哪一版原片和声音文件，过没过。"""
    return dict(kind='creator.post.verdict', version=1, project=str(case.project), job=case.folder.name, at=result['at'], passed=result['passed'],
                problems=result['problems'][:20], output_sha256=result['output_sha256'], spec_sha256=result['spec_sha256'],
                source_sha256=result['source_sha256_now'], sound_sha256=sound_sha, image_sha256=image_sha, layer_pair=result.get('layer_pair'))


def sealed(data):
    raw = json.dumps(data, ensure_ascii=False, indent=1).encode()
    return json.dumps(dict(data, written_sha256=hashlib.sha256(raw).hexdigest()), ensure_ascii=False, indent=1).encode()


def previous(path):
    if not os.path.lexists(path):
        return None
    try:
        if path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1:
            raw = path.read_bytes()
            obj = json.loads(raw)
            if 'written_sha256' not in obj:
                # 旧版只写类型和版本。只能用作待复查的旧记录，不沿用通过结论。
                expected = ('creator.post.check', 2) if path.name == '检查.json' else ('creator.post.verdict', 1)
                if type(obj.get('version')) is int and (obj.get('kind'), obj['version']) == expected:
                    return obj
            obj.pop('written_sha256')
            if sealed(obj) == raw:
                return obj
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    raise Unable(f'{path.name} 有改动或缺少生成记录，已保留。请先另存再复查。')


def old_image_matches(place, old, sha):
    """旧项目改名后，验收记录可能留在按原路径命名的用户目录。只找同一次检查的同一张图。"""
    if not place or not sha or not place.parent.parent.is_dir():
        return False
    for group in place.parent.parent.iterdir():
        if not re.fullmatch('[0-9a-f]{16}', group.name) or group.is_symlink() or getattr(group, 'is_junction', lambda: False)():
            continue
        try:
            entry = previous(group / place.name)
        except Unable:
            continue
        if (entry and entry.get('kind') == 'creator.post.verdict' and entry.get('image_sha256') == sha
                and entry.get('source_sha256') == old.get('source_sha256_now')
                and all(old.get(k) and entry.get(k) == old[k] for k in ('job', 'at', 'output_sha256', 'spec_sha256'))):
            return True
    return False


def write_json(path, data, *, new=False):
    if new:  # 每件跟踪活只写一次，不覆盖已有内容。写到一半也会在复查时提示。
        with path.open('x', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        return
    before = previous(path)
    # 检查结论和各项指纹以这次复查为准，另外写下的备注随记录保留。
    raw = sealed({**(before or {}), **data})
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(raw)
    src = Path(temp.name)
    if src.read_bytes() != raw or previous(path) != before:
        raise Unable(f'{path.name} 写入期间有变动，未覆盖。')
    if before is None:
        src.rename(path)
    else:
        src.replace(path)


# ---- 合起来 ----
def check(project, job, coverage=None):
    """查一件活，写 检查.json、检查/对比.jpg 和用户文件夹里的验收记录，返回同样的内容。查不了时抛 Unable。"""
    case = Case(project, job)
    if not case.output.is_file():
        raise Unable(f'还没有成片：{HOME}/{case.folder.name}/{OUT} 不存在。先运行这件活的脚本把成片做出来。')
    if case.output.resolve() == case.source:
        raise Unable('成片和原片是同一个文件。')
    marker = case.folder / '检查'
    marker.mkdir(exist_ok=True)
    if marker.resolve().parent != case.folder:
        raise Unable(f'后期/{case.folder.name}/检查 指到了别处（链接或目录联接），软件不往那里写。')
    with held(case.folder):
        return checked(case, coverage)


class LayerPreview(Case):
    """旧版人物层在灰底上的画面，沿用检查成片的逐帧比较。"""
    def __init__(self, case, layer):
        self.__dict__.update(vars(case))
        self.source, self.first, self.start, self.fill, self.boxes = layer, 0, 0, None, []

    def select(self):
        return (f'settb=AVTB,setpts=PTS-STARTPTS[fg];color=c=0x808080:s={self.w}x{self.h}:r={self.fps},'
                'format=yuv420p,settb=AVTB[bg];[bg][fg]overlay=shortest=1:format=auto,format=yuv420p')


def legacy_layer(case, output_sha, compared):
    # 旧版只记录了预览指纹。先核实旧版确实查过同一件、同一份预览，再把透明层叠回灰底逐帧核对。
    report = report_file(case)
    old = previous(report) or {}
    layer = inside(case.folder, '人物层.mov', '人物层')
    if (not layer.is_file() or old.get('source_sha256_now') != case.spec['source'].get('sha256', '')
            or old.get('job') != case.folder.name or old.get('output_sha256') != output_sha
            or old.get('spec_sha256') != hashlib.sha256(case.spec_bytes).hexdigest() or private_pair(case)):
        raise Unable('无法核对旧人物层和预览，请重新抠像。')
    pair = dict(name=layer.name, film=output_sha, layer=digest(layer), legacy=True)
    if 'layer_pair' in old:
        if old['layer_pair'] == pair and sealed(old) == report.read_bytes():
            return pair
    elif compared is not None:
        if compared == pair:
            return pair
    elif old.get('passed') is True:
        info = facts(layer, packets=True)
        if (info['alpha'] and (info['w'], info['h'], info['fps'], info['frames']) == (case.w, case.h, case.fps, case.n)
                and unchanged_outside(LayerPreview(case, layer), [])[0]):
            return pair
    raise Unable('人物层与预览不配套，请重新抠像。')


def verify_layer(case, output_sha, compared=None):
    folder = work_dir(case.project, case.folder.name)
    mark = folder / '人物层配对.json'
    if os.path.lexists(folder / '人物层提交中'):
        raise Unable('人物层还没保存完，请稍后复查。')
    if not os.path.lexists(mark):
        if str(case.spec.get('note', '')).endswith('透明人物层'):
            return legacy_layer(case, output_sha, compared)
        return None
    try:
        pair = json.loads(mark.read_bytes())
        layer = inside(case.folder, pair['name'], '人物层')
        if pair['film'] == output_sha and pair['layer'] == digest(layer):
            return pair
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise Unable('人物层与预览不配套，请重新抠像。')


def check_background(case):
    for bg in masked.backgrounds(case.spec):
        at0 = bg.get('start', 0)
        film, at, _ = masked.safe(case.project, bg['file'], at0, bg['seconds'], '核对背景', Unable)
        if at != at0 or film != bg['file'] or (bg.get('sha256') and digest(case.project / film) != bg['sha256']):
            raise Unable(f'背景 {bg.get("source") or bg["file"]} 或遮挡已经变化，请重新抠像。')


def checked(case, coverage=None):
    check_background(case)
    started, problems, items, evidence = time.time(), [], [], []
    output_sha, src_stat = digest(case.output), case.source.stat() if case.source.is_file() else None

    pair = verify_layer(case, output_sha)

    def item(name, ok, detail, before):
        items.append(dict(name=name, passed=bool(ok), detail=detail, problems=problems[before:]))

    # 逐帧跟踪和认脸只在制作时做。重新检查同一版时不能用普通画面差异覆盖它。
    path = work_dir(case.project, case.folder.name) / '遮挡检查.json'
    version = [output_sha, hashlib.sha256(case.spec_bytes).hexdigest()]
    if coverage is not None:
        write_json(path, dict(version=version, problem=coverage), new=True)
    else:
        if case.spec.get('needs_coverage'):
            coverage = '本版没有可核对的跟踪或认脸结果，请逐帧查看遮挡。'
        if path.is_file():
            try:
                saved = json.loads(path.read_text(encoding='utf-8'))
                if saved.get('version') == version and isinstance(saved.get('problem'), str):
                    coverage = saved['problem']
            except (OSError, ValueError, AttributeError, RecursionError):
                coverage = '遮挡检查记录读不出，请复核成片。'
    if coverage:
        problems.append(coverage)
        item('遮挡检查', False, coverage, 0)

    before = len(problems)
    if not src_stat:
        problems.append(f'原片 {case.spec["source"]["file"]} 不在了。')
        now = None
    else:
        now = digest(case.source)
        if now != case.spec['source'].get('sha256'):
            problems.append(f'原片 {case.spec["source"]["file"]} 在建这件活以后被改过（指纹对不上）：后期不许写原片。')
    item('原片没被改', len(problems) == before, '指纹和建活时一样' if len(problems) == before else '指纹变了', before)
    out = facts(case.output, packets=True)
    before = len(problems)
    if (out['w'], out['h']) != (case.w, case.h):
        problems.append(f'成片是 {out["w"]}x{out["h"]}，原片是 {case.w}x{case.h}：尺寸要一样，才换得回原片里。')
    if out['fps'] != case.fps:
        problems.append(f'成片的帧率是 {out["fps"]}，原片是 {case.fps}。')
    mode = (case.intent.get('time') or {}).get('mode', '不变')
    want = case.n if mode == '不变' else round(case.n / float(case.intent['time'].get('x', 1))) if mode == '变速' else None
    if want is not None and abs(out['frames'] - want) > (0 if mode == '不变' else 1):
        problems.append(f'成片有 {out["frames"]} 帧，照意图（时长{mode}）应该是 {want} 帧。')
    even = even_times(case, out['times'], problems)
    left = uncovered(case)
    if left:
        said = '、'.join(f'第 {a:.2f} 秒到 {b:.2f} 秒' for a, b in ((x - case.start, y - case.start) for x, y in left))
        problems.append(f'没做满：原片{said}没有处理到，放出来还是原来的画面。这件活是以前的版本建的，照原来的要求重新做一次就能做满。')
    item('尺寸、帧率和时长', len(problems) == before, f'{out["w"]}x{out["h"]}，{out["frames"]} 帧' + ('' if even else '，帧时间不均匀'), before)
    before = len(problems)
    item('色彩标签', same_tags(case, out, problems), '和原片一样' if len(problems) == before else '和原片不一样', before)
    before = len(problems)
    voice = case.sound_file
    sound_sha = digest(voice) if voice and voice.is_file() else None
    ok, note = sound(case, out, problems)
    item('声音', ok, note, before)
    where, what = case.intent.get('where', 'none'), case.intent.get('what', '任意')
    image = case.folder / '检查' / f'对比.{uuid.uuid4().hex}.jpg'
    frames_ok = mode != '不变' or out['frames'] == case.n
    if mode != '不变' and not (where == 'full' and what == '颜色' and mode == '变速'):
        items.append(dict(name='画面', passed=True, detail='时长变了，画面没法一帧对一帧比，只查了原片、时长和声音', problems=[]))
    elif frames_ok:
        before = len(problems)
        if where in ('box', 'none'):
            counts = [] if where == 'box' else None
            ok, note = unchanged_outside(case, problems, counts)
            item('框外没变' if where == 'box' else '画面没变', ok, note, before)
        if where == 'box':
            before = len(problems)
            ok, note, kept, marks, _ = inspect(case, problems, counts)
            item('框里改干净了' if what in ('去掉', '换成') else '框里改了', ok, note, before)
            if case.asks:   # 不算没过，也不能不说：后期页把这一项单独写出来（shell/post-ui.js）
                items.append(dict(name='请你看一眼', passed=True, detail=''.join(case.asks), problems=[]))
            shown = sheet(case, union(case, 16), kept, marks, image) if kept else []
            if shown:
                evidence.append(dict(label=f'放大对比：从上到下是第 {"、".join(map(str, shown))} 帧，每行左边原片、右边成片' + ('，红框是可疑的残留' if marks else ''), image='检查/对比.jpg'))
        elif where == 'full':
            if what == '颜色':
                ok, note = same_layout(case, problems, out['frames'])
                item('只变了颜色', ok, note, before)
            else:
                seen = None
                if tile_check.mine(case):   # 追踪拼贴：四条边、头的位置也看一遍。只提醒，不算没过
                    seen, told = tile_check.look(case)
                    items += told
                ok, note = changed_anywhere(case, problems, seen)
                item('画面改了', ok, note, before)
            shown = strip(case, image) if mode == '不变' else []
            if shown:
                evidence.append(dict(label=f'对比：第 {"、".join(map(str, shown))} 帧，上面原片、下面成片', image='检查/对比.jpg'))
    if not evidence and where in ('box', 'full') and private_pair(case):
        items.append(dict(name='对比图', passed=True, detail='对比图可能露出遮挡前的画面，未保存。', problems=[]))
    if tile_check.mine(case):   # 用户在后期页直接看得到的三项：四条边、头、声音
        heard = next(i for i in items if i['name'] == '声音')
        heard['state'] = 'ok' if heard['passed'] else 'bad'
        if not any(i.get('state') in ('ok', 'warn', 'none') for i in items if i is not heard):
            items += tile_check.unseen(case, '成片和原片的帧数不一样，没法一帧对一帧看。')
        items.sort(key=lambda i: i is heard)
    # 查的工夫成片、活.json 或原片被换了：这次的结论对不上任何一版，不写
    check_background(case)
    if voice and sound_sha != (digest(voice) if voice.is_file() else None):
        raise Unable('检查期间声音文件换过，请重新检查。')
    if pair != verify_layer(case, output_sha, pair):
        raise Unable('检查期间人物层换过，请重新检查。')
    again = case.source.stat() if case.source.is_file() else None
    if digest(case.output) != output_sha or (case.folder / '活.json').read_bytes() != case.spec_bytes or \
            (src_stat and (not again or (again.st_size, again.st_mtime_ns) != (src_stat.st_size, src_stat.st_mtime_ns))):
        raise Unable('检查的时候成片、活.json 或原片被换了，这次的结论不算。等它做完再查一次。')
    report = report_file(case)
    old = previous(report) or {}
    place = record_path(case.project, case.folder.name)
    verdict = (previous(place) or {}) if place else {}
    # 0.1.34 只在用户目录的验收记录里存了对比图指纹。
    image_before = old.get('image_sha256')
    if 'image_sha256' not in old and old and all(old.get(k) == verdict.get(k) for k in ('job', 'output_sha256', 'spec_sha256')):
        image_before = verdict.get('image_sha256')
    final = case.folder / '检查' / '对比.jpg'
    image_sha = digest(image) if evidence else None
    present = digest(final) if final.is_file() and not final.is_symlink() and final.stat().st_nlink == 1 else None
    ours = bool(present and present == image_before)
    # 换盘后旧验收记录可能没跟来。先试逐字节重现，重画的图不同再找原位置的验收指纹。
    if (present and 'image_sha256' not in old and not verdict and isinstance(old.get('evidence'), list)
            and any(isinstance(e, dict) and e.get('image') == '检查/对比.jpg' for e in old['evidence'])):
        ours = present == image_sha or old_image_matches(place, old, present)
    if evidence:
        if ours and digest(final) == present:
            image.replace(final)
        elif os.path.lexists(final):
            raise Unable('对比图有变动，已保留，请先另存再复查。')
        else:
            image.rename(final)
        if digest(final) != image_sha:
            raise Unable('检查期间对比图有变动，请复查。')
    elif ours and digest(final) == present:
        final.unlink()
    result = dict(kind='creator.post.check', version=2, at=time.strftime('%Y-%m-%dT%H:%M:%S%z'), job=case.folder.name,
                  passed=not problems, problems=problems, asks=list(case.asks), items=items, evidence=evidence, seconds=round(time.time() - started, 1),
                  output_sha256=output_sha, source_sha256_now=now, spec_sha256=hashlib.sha256(case.spec_bytes).hexdigest())
    result['layer_pair'] = pair
    result['image_sha256'] = image_sha
    write_json(report, result)
    if place:
        place.parent.mkdir(parents=True, exist_ok=True)
        label = place.parent / '项目.txt'
        if not os.path.lexists(label):
            with label.open('x', encoding='utf-8') as f:
                f.write(str(case.project))
        write_json(place, stamp(result, case, sound_sha,
                                image_sha))
    return result


def main(argv=None):
    p = argparse.ArgumentParser(prog='python -m plugins.post.checker', description='查一件后期活的成片有没有做到它声明的意图。')
    p.add_argument('project')
    p.add_argument('job')
    p.add_argument('--json', action='store_true')
    a = p.parse_args(argv)
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        result = check(a.project, a.job)
    except Unable as error:
        print(json.dumps(dict(error=str(error)), ensure_ascii=False) if a.json else str(error))
        return 2
    print(json.dumps(result, ensure_ascii=False) if a.json else '\n'.join([('过了' if result['passed'] else '没过')] + result['problems'] + result.get('asks', [])))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
