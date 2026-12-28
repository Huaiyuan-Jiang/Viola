"""reel：片库。每部片子只解一次码，把小图和原片秒数存在草稿里；之后翻片、按台词找镜头都从这份小图拼，不再一点一起 ffmpeg。

在两小时的长片里按文案找镜头，光找镜头就会占去大半时间，大多花在 look sheet、look frames、
look shots --around 一条接一条地等，每条都要等上一阵；同一部片子被反复从头 seek。卡点混剪那一类（二三十个短片源）光是逐个总览就要等很久。
reel index 一部长片只解关键帧（x265 蓝光的关键帧大多落在换镜头处），短片每秒取一格，都用显卡解码；建好以后 reel sheet、reel find 一两秒出图。"""
import argparse
from . import masked
from bisect import bisect_right
from collections import Counter
import hashlib
import io
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:   # 可选：拼图时写秒数、标黑屏；没装就退回 ffmpeg 拼图，秒数写在回话里
    from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat
except ImportError:   # pragma: no cover - 机器藏库时走这里
    Image = None

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
ROOT = '.creator/scratch/reel'
VIDEO = {'.mp4', '.mkv', '.mov', '.avi', '.webm', '.flv', '.ts', '.m2ts', '.mts', '.wmv', '.m4v', '.mpg', '.mpeg', '.vob'}
LONG = 900          # 片长超过这么多秒只解关键帧（两小时的片子整片解码要好几分钟）
STEP = 1.0          # 相邻两格至少隔这么多秒
THUMB_W = 320
FOREGROUND = 45     # 前台建这么多秒，剩下的交给 later
PARALLEL = 3
STALE = 20          # 正在建的标记这么多秒没更新就当那条命令已经没了
TILE_W, COLS, PER_SHEET = 256, 6, 36
USAGE = ('配音配画、保留现场声、重排录音用 reel edit help。用法：reel story plan 片源（先本机测速，查人物、台词和事件用 reel story help）；reel index [素材/片源]（建片库，长片只取关键帧，短片每秒一格；建不完会给一条 later 命令接着建）；'
         'reel sheet 片子 [--range 3700..3800 | --around 1200,4500 --span 30]（从片库拼图，格子上是原片秒数）；'
         'reel sheet 素材/片源（每个片子一行，翻一遍全部片源）；'
         'reel find 关键词|关键词 [片子]（按台词找：要先用 material 转过台词，或者片子旁边有同名 .srt）；'
         'reel board 集名或挑段单子.tsv [--text 素材/文案.txt]（挑段看首中尾和原句，不用出试看）；'
         'reel board 集名 --film 导出/成片.mp4 [--text 素材/文案.txt] [--rows 画面单子.tsv]（核对页：每镜成片画面旁边写这几秒口播说的话，照着核画面对不对得上）。')


class Bad(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'参数写法不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='reel', add_help=False)
    sub = p.add_subparsers(dest='cmd', required=True, parser_class=Parser)
    i = sub.add_parser('index', add_help=False)
    i.add_argument('paths', nargs='*')
    s = sub.add_parser('sheet', add_help=False)
    s.add_argument('src')
    s.add_argument('--range', dest='span_range', default='')
    s.add_argument('--around', default='')
    s.add_argument('--span', default='30')
    s.add_argument('--n', default=str(PER_SHEET))
    s.add_argument('--cols', default=str(COLS))
    s.add_argument('--format', default='jpg')
    b = sub.add_parser('board', add_help=False)
    b.add_argument('src')
    b.add_argument('--track', default='')
    b.add_argument('--film', default='')
    b.add_argument('--text', default='')
    b.add_argument('--rows', default='')
    f = sub.add_parser('find', add_help=False)
    f.add_argument('words')
    f.add_argument('src', nargs='?', default='')
    f.add_argument('--span', default='12')
    return p


# ---------- 路径边界（和 shotpack 同一把尺） ----------

def is_link(path):
    try:
        info = Path(path).lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400))


def inside(work, given, what):
    """工作目录里的一个位置；出了工作目录、进了 .creator（scratch 除外）、路上有链接或目录联接、带 NTFS 流名的都不收。"""
    text = str(given or '')
    if not text:
        raise Bad(f'少了{what}。{USAGE}')
    if ':' in text or '\x00' in text:
        raise Bad(f'{given} 里有冒号，{what}要写工作目录里的相对路径（不带盘符、不带流名）。')
    target = Path(os.path.abspath(work / text))
    if target != work and work not in target.parents:
        raise Bad(f'{given} 在工作目录外面。{what}要写工作目录里的相对路径；项目外的片源先用 sources add 接进项目。')
    parts = target.relative_to(work).parts
    if parts and parts[0].lower() == '.creator' and not (len(parts) > 1 and parts[1].lower() == 'scratch'):
        raise Bad(f'{given} 在 .creator 里，是软件自己的内部文件夹（.creator/scratch 除外）。')
    step = work
    for part in parts:
        step = step / part
        if is_link(step):
            raise Bad(f'{given} 的路上有链接或目录联接（{step.relative_to(work).as_posix()}），不跟进去。')
    if target.exists() and work.resolve() not in (target.resolve(), *target.resolve().parents):
        raise Bad(f'{given} 实际指到工作目录外面，不收。')
    return target


def store(work):
    """片库放在 .creator/scratch/reel；这一路上任何一层是链接都不写。"""
    here = work
    for part in Path(ROOT).parts:
        here = here / part
        if is_link(here):
            raise Bad(f'{here.relative_to(work).as_posix()} 是链接或目录联接，片库不往里写。删掉这个链接再跑。')
        here.mkdir(exist_ok=True)
    return here


def rel(work, p):
    return Path(p).relative_to(work).as_posix()


def films_under(work, given):
    """给的是文件就是它；是文件夹就找里面所有视频（不进链接、不进点开头的文件夹）。"""
    target = inside(work, given, '片子或文件夹')
    if target.is_file():
        if target.suffix.lower() not in VIDEO:
            raise Bad(f'{given} 不是视频文件（认 {"、".join(sorted(VIDEO))}）。')
        return [target]
    if not target.is_dir():
        raise Bad(f'找不到 {given}。用 sources list 看接进来的片源在哪。')
    found = []
    for dirpath, dirs, files in os.walk(target):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and not is_link(Path(dirpath) / d))
        found += [Path(dirpath) / f for f in sorted(files) if Path(f).suffix.lower() in VIDEO and not is_link(Path(dirpath) / f)]
    if not found:
        raise Bad(f'{given} 里没有视频文件。')
    return found


# ---------- 外部程序 ----------

def tools():
    ff = os.environ.get('LOOK_FFMPEG') or shutil.which('ffmpeg')
    fp = os.environ.get('LOOK_FFPROBE') or shutil.which('ffprobe')
    if not ff or not fp:
        raise Bad('ffmpeg 还没装好，片库暂时建不了。小薇打开后会在后台自动安装，过几分钟再试；还不行就请用户关掉小薇重新打开。')
    return ff, fp


def probe(fp, path):
    try:
        r = subprocess.run([fp, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'format=duration,start_time:stream=width,height,codec_name',
                            '-of', 'json', str(path)], capture_output=True, timeout=60, creationflags=HIDE)
        d = json.loads(r.stdout.decode('utf-8', 'replace') or '{}')
        fmt, v = d.get('format') or {}, (d.get('streams') or [{}])[0]
        dur = float(fmt.get('duration'))
        start = float(fmt.get('start_time') or 0)
    except (OSError, ValueError, TypeError, IndexError, subprocess.SubprocessError):
        return None
    if not (math.isfinite(dur) and dur > 0 and v.get('width')):
        return None
    return dict(dur=dur, start=start if math.isfinite(start) else 0.0, w=int(v['width']), h=int(v['height']), codec=str(v.get('codec_name') or ''))


# ---------- 一部片子的片库 ----------

def key_of(work, film):
    return hashlib.sha1(f'{rel(work, film)}|{masked._sha(film)}'.encode('utf-8')).hexdigest()[:12]


def old_key(work, film):
    """以前给片库文件夹起名的办法：路径、大小、修改时间。换了内容、这三样都没变的，它分不出来。"""
    st = film.stat()
    return hashlib.sha1(f'{rel(work, film)}|{st.st_size}|{int(st.st_mtime)}'.encode('utf-8')).hexdigest()[:12]


SHOW = re.compile(r'\bn:\s*(\d+)\b.*?\bpts_time:\s*(-?[\d.]+)')


def read_seg(seg, log, done):
    """一段的 (秒, 小图)：日志里每一格一行；没写完的那一段最后一格可能还在写，不要。"""
    try:
        text = log.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return []
    rows = [(int(m[1]), float(m[2])) for m in SHOW.finditer(text)]
    if rows and not done:
        rows = rows[:-1]
    out = []
    for n, t in rows:
        img = seg / f'{n + 1:06d}.jpg'
        if math.isfinite(t) and img.is_file() and not is_link(img):
            out.append((t, img))
    return out


class Film:
    def __init__(self, work, lib, film, info):
        self.work, self.film, self.info = work, film, info
        self.name = rel(work, film)
        self.dir = lib / key_of(work, film)
        self.long = info['dur'] > LONG
        self.old = False   # 有以前建的片库，但认不准是不是现在这份画面

    def meta(self):
        try:
            m = json.loads((self.dir / 'meta.json').read_text(encoding='utf-8'))
        except (OSError, ValueError, RecursionError):
            return {}
        return m if isinstance(m, dict) else {}   # 草稿区里被写成别的 JSON 也不报错，当没建过

    def save(self, **kw):
        m = dict(self.meta(), source=self.name, **self.info, long=self.long, **kw)
        tmp = self.dir / 'meta.json.tmp'
        tmp.write_text(json.dumps(m, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, self.dir / 'meta.json')

    def done(self):
        m = self.meta()
        return bool(m.get('done')) and (self.info.get('codec') != 'av1' or m.get('way') == 'cpu')   # 以前用显卡建的 AV1 小图不算，重建

    def segs(self):
        return sorted(p for p in self.dir.glob('seg_*') if p.is_dir() and not is_link(p))

    def tiles(self):
        """[(原片秒数, 小图)]，秒数已经减掉片子的起点（和 cut、look 的秒数一致）。"""
        m, out = self.meta(), []
        finished = set(m.get('segs_done') or [])
        for seg in self.segs():
            out += read_seg(seg, self.dir / f'{seg.name}.log', seg.name in finished)
        start = self.info['start']
        out = sorted((round(t - start, 3), p) for t, p in out)
        clean = []
        for t, p in out:
            if not clean or t - clean[-1][0] > 0.05:
                clean.append((t, p))
        return clean

    def covered(self):
        ts = self.tiles()
        return ts[-1][0] if ts else 0.0

    def busy(self):
        b = self.dir / 'busy'
        try:
            return time.time() - b.stat().st_mtime < STALE
        except OSError:
            return False


def command(ff, f, seg, frm, way):
    pre = ['-hide_banner', '-nostdin', '-v', 'info', '-y']
    if f.long:
        pre += ['-skip_frame', 'nokey']
    pick = f"select='isnan(prev_selected_t)+gte(t-prev_selected_t,{STEP})'"
    if way == 'gpu':
        hw = ['-hwaccel', 'cuda', '-hwaccel_output_format', 'cuda']
        vf = f'{pick},scale_cuda={THUMB_W}:-2:format=nv12,hwdownload,format=nv12,showinfo'
    elif way == 'gpu-copy':
        hw, vf = ['-hwaccel', 'videotoolbox' if sys.platform == 'darwin' else 'cuda'], f'{pick},scale={THUMB_W}:-2,showinfo'
    else:
        hw, vf = [], f'{pick},scale={THUMB_W}:-2,showinfo'
    seek = ['-ss', f'{frm + f.info["start"]:.3f}'] if frm > 0 else []
    return [ff, *pre, *hw, *seek, '-copyts', '-i', str(f.film), '-map', '0:v:0', '-an', '-sn', '-dn', '-vf', vf,
            '-fps_mode', 'passthrough', '-q:v', '4', str(seg / '%06d.jpg')]


WAYS = ('gpu', 'gpu-copy', 'cpu')   # 先全在显卡上解码缩小；不行再显卡解码、处理器缩小；都不行才处理器
if sys.platform == 'darwin':   # 苹果没有第一种
    WAYS = WAYS[1:]


class Job:
    """一部片子正在建的那一段。"""

    def __init__(self, ff, f):
        self.ff, self.f = ff, f
        self.way = 'cpu' if f.info.get('codec') == 'av1' or sys.platform == 'darwin' and f.info.get('codec') == 'prores' else f.meta().get('way') or WAYS[0]   # AV1 只用处理器解：剪短过的，自带的 ffmpeg 6.1.1 用显卡会解出一片绿（见 shell/cut/export.cjs 的 HW_CODECS）
        if sys.platform == 'darwin' and self.way not in WAYS:   # 项目是从 Windows 搬来的，记着那边的解码办法
            self.way = WAYS[0]
        self.start_seg()

    def start_seg(self):
        f = self.f
        frm = f.covered() + 0.01 if f.long and f.segs() else 0.0
        if not f.long:   # 短片不续：整段重来，免得两段在接缝上对不齐
            for seg in f.segs():
                shutil.rmtree(seg, ignore_errors=True)
                (f.dir / f'{seg.name}.log').unlink(missing_ok=True)
            f.save(segs_done=[])
        k = len(f.segs())
        self.seg = f.dir / f'seg_{k:03d}'
        self.seg.mkdir()
        self.log = f.dir / f'seg_{k:03d}.log'
        self.frm = frm
        self.fh = open(self.log, 'wb')
        self.p = subprocess.Popen(command(self.ff, f, self.seg, frm, self.way), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=self.fh, creationflags=HIDE)
        self.began = time.monotonic()

    def poll(self):
        """回 None 表示还在跑；回 True 建完了；回 False 这一种解码办法不行、换下一种重来。"""
        code = self.p.poll()
        if code is None:
            return None
        self.fh.close()
        f = self.f
        got = read_seg(self.seg, self.log, True)
        if code == 0 and got:
            f.save(done=True, way=self.way, segs_done=sorted(set(f.meta().get('segs_done') or []) | {self.seg.name}))
            return True
        if code == 0 and not got and self.frm > 0:   # 续建时已经到了片尾
            shutil.rmtree(self.seg, ignore_errors=True)
            self.log.unlink(missing_ok=True)
            f.save(done=True)
            return True
        shutil.rmtree(self.seg, ignore_errors=True)
        nxt = WAYS.index(self.way) + 1 if self.way in WAYS else len(WAYS)
        if got or nxt >= len(WAYS):
            f.save(failed=self.log.read_text(encoding='utf-8', errors='replace')[-400:] if self.log.exists() else '解码失败')
            return 'failed'
        self.log.unlink(missing_ok=True)
        self.way = WAYS[nxt]
        self.start_seg()
        return None

    def stop(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait(timeout=10)
        if not self.fh.closed:
            self.fh.close()


def same_picture(ff, f, t, tile):
    """片库里这一格和片子现在这一秒解出来的是不是同一幅。两张都照建片库的办法缩小、存成 jpg 再比，缩成 64×36 块逐块看。"""
    r = subprocess.run([ff, '-hide_banner', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', *(['-skip_frame', 'nokey'] if f.long else []), '-ss', f'{max(0.0, t - 0.0025):.4f}', '-i', str(f.film),
                        '-map', '0:v:0', '-frames:v', '1', '-vf', f'scale={THUMB_W}:-2', '-q:v', '4', '-f', 'image2pipe', '-c:v', 'mjpeg', '-'],
                       capture_output=True, timeout=30, creationflags=HIDE)
    if r.returncode != 0 or not r.stdout:
        return False
    with Image.open(io.BytesIO(r.stdout)) as now, Image.open(tile) as was:
        now, was = (im.convert('RGB').resize((64, 36), Image.Resampling.BOX) for im in (now, was))
    return max(hi for _, hi in ImageChops.difference(now, was).getextrema()) <= 24


def adopt(ff, work, lib, f):
    """以前的版本建的片库，核过是现在这份片子的，换成现在的名字接着用，不用重建。
    核两样：片子放进来早于建片库；抽 12 格（不到 12 格的全核）和现在解出来的是同一幅。有一样不对就不用旧的，f.old 记下来。"""
    old, new = lib / old_key(work, f.film), f.dir
    if is_link(old) or not (old / 'meta.json').is_file():
        return
    f.dir = old
    try:
        tiles = f.tiles()
        f.old = bool(tiles)
        st = f.film.stat()
        if not tiles or Image is None or f.busy() or getattr(st, 'st_birthtime', st.st_ctime) > (old / 'seg_000.log').stat().st_mtime:
            return
        with ThreadPoolExecutor(4) as pool:
            same = all(pool.map(lambda x: same_picture(ff, f, *x), thin(tiles, 12)))
        if same:
            if new.is_dir():
                new.rmdir()   # 只删得掉空的
            os.replace(old, new)
            f.old = False
    except (OSError, ValueError, subprocess.SubprocessError):
        pass   # 核不了的当认不准
    finally:
        f.dir = new


def known_info(work, lib, film):
    """建过片库的片子不再 ffprobe：片长、起点、宽高在 meta.json 里（文件夹名按路径、大小、修改时间算，片子换了就对不上）。
    素材里几十个短视频时，每条 sheet、find 都逐个 ffprobe 要多等好几秒。"""
    try:
        m = json.loads((lib / key_of(work, film) / 'meta.json').read_text(encoding='utf-8'))
        if not isinstance(m, dict):
            return None
        info = dict(dur=float(m['dur']), start=float(m['start']), w=int(m['w']), h=int(m['h']))
        codec = str(m['codec'])   # 以前建的没记编码：films_for 问一次、补上
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return dict(info, codec=codec) if all(math.isfinite(v) for v in info.values()) and info['dur'] > 0 else None


def left_out(work, film, dur, why):
    """遮过一截的片子放不进片库，不碍着别的片子：这一条为什么看不了、改用什么看。码不是直接打在它自己身上的、后期记录有毛病的，照原来那句话说。"""
    name = rel(work, film)
    try:
        roots, rows = masked._roots(work, name, 0., dur), []
        if len(roots) == 1 and roots[0]['file'].casefold() == name.casefold() and not masked.selected_problem(work, name, 0., dur):
            rows = [m for m in masked._masks(work) if not m['auto'] and masked._same(work, roots[0], m['root'])]
    except masked.BROKEN:
        rows = []
    if not rows:
        return f'{name}：{why}'
    spans = '、'.join(dict.fromkeys(f'第 {max(0., m["root"]["lo"]):.1f} 到 {min(dur, m["root"]["hi"]):.1f} 秒（{m["name"]}）' for m in rows))
    said = f'"{name}"' if ' ' in name else name
    return (f'{name}：{spans}遮过。片库要放整条片子的小图，遮住的东西会露出来，所以这一条不进片库，别的片子照常。'
            f'看它整条用 look overview {said}，看哪一刻用 look frames {said} --at 秒数，遮过的地方给的是遮好的画面。')


def few(lines):
    return lines[:6] + ([f'还有 {len(lines) - 6} 条片子也遮过，同样的看法。'] if len(lines) > 6 else [])


def films_for(work, lib, fp, given):
    """回 (能看的片子, 读不出的名字, 遮过一截进不了片库的各一句话)。一条都不能看、又有遮过的，抛 Bad。"""
    out, bad, held, began = [], [], [], time.monotonic()
    for film in given:
        known = known_info(work, lib, film)
        info = known or probe(fp, film)
        if not info:
            bad.append(rel(work, film))
            continue
        try:
            picked, at, _ = masked.safe(work, film, 0, info['dur'], '看片库', Bad)
            if at:
                raise Bad('片库起点和遮挡不一致，请重新遮好整段。')
        except Bad as exc:
            held.append(left_out(work, film, info['dur'], exc))
            continue
        f = Film(work, lib, Path(work) / picked, info)
        m = f.meta()
        if not m and time.monotonic() - began < FOREGROUND / 2:
            adopt(tools()[0], work, lib, f)
            m = f.meta()
        f.dir.mkdir(exist_ok=True)
        if is_link(f.dir):
            raise Bad(f'{rel(work, f.dir)} 是链接，片库不往里写。')
        if m and not known and not f.busy():   # 以前建的没记编码：问到了补进去，下次不再问。几条命令可能同时头一次看：只读一次、只补编码，临时文件各用各的
            tmp = f.dir / f'meta.json.{os.getpid()}.tmp'
            try:
                tmp.write_text(json.dumps(dict(m, **f.info), ensure_ascii=False), encoding='utf-8')
                os.replace(tmp, f.dir / 'meta.json')
            except OSError:   # 别人正开着这份记录，换不上：不留半截的，下次再补
                tmp.unlink(missing_ok=True)
        out.append(f)
    if held and not out:
        raise Bad('\n'.join(few(held)))
    return out, bad, held


def mins(s):
    return f'{s / 60:.0f} 分钟' if s >= 90 else f'{s:.0f} 秒'


def index(work, a, ctx):
    ff, fp = tools()
    lib = store(work)
    given = [x for p in (a.paths or ['素材']) for x in films_under(work, p)]
    films, bad, held = films_for(work, lib, fp, dict.fromkeys(given))
    later = bool(ctx.get('later'))
    stopping = ctx.get('stopping') or (lambda: False)
    budget = math.inf if later else FOREGROUND
    began = time.monotonic()
    todo = sorted((f for f in films if not f.done() and not f.busy()), key=lambda f: f.info['dur'])   # 短的先建，先能看
    others = [f for f in films if not f.done() and f.busy()]
    running, finished, failed = [], [], []
    try:
        while todo or running:
            while todo and len(running) < PARALLEL and time.monotonic() - began < budget:
                film = todo.pop(0)
                if film.meta().get('failed'):
                    film.save(failed='')
                job = Job(ff, film)
                running.append(job)
            for job in list(running):
                (job.f.dir / 'busy').touch()
                r = job.poll()
                if r is True:
                    finished.append(job.f)
                    running.remove(job)
                elif r == 'failed':
                    failed.append(job.f)
                    running.remove(job)
            if time.monotonic() - began >= budget or stopping():
                break
            if running:
                time.sleep(0.5)
    finally:
        for job in running:
            job.stop()
            (job.f.dir / 'busy').unlink(missing_ok=True)
        for f in finished + failed:
            (f.dir / 'busy').unlink(missing_ok=True)
    lines = []
    for f in films:
        n = len(f.tiles())
        how = '只取关键帧' if f.long else '每秒一格'
        if f.done():
            lines.append(f'{f.name}（{mins(f.info["dur"])}，{how}）：建好了，{n} 格。')
        elif f.meta().get('failed'):
            lines.append(f'{f.name}：解码失败，用 look 看这部。ffmpeg 最后说：{f.meta()["failed"][-160:].strip()}')
        elif f in others:
            lines.append(f'{f.name}：另一条 reel index 正在建（已到 {mins(f.covered())}），不用重复建。')
        else:
            lines.append(f'{f.name}（{mins(f.info["dur"])}，{how}）：建到 {mins(f.covered())}，还没完。')
    for b in bad:
        lines.append(f'{b}：读不出片长或没有画面，跳过。')
    lines += held
    left = [f for f in films if not f.done() and not f.meta().get('failed') and f not in others]
    head = f'片库 {len(films)} 个片子，用了 {time.monotonic() - began:.0f} 秒。'
    if left and not stopping():
        if 'handoff' not in ctx:
            return head + '还有片子没建完，请从软件里重新发起。', 1
        files = [f.name for f in left]
        command = ctx['handoff']('reel', 'index', '--', *files, files=files)
        lines.append(f'还有 {len(left)} 个没建完，放后台接着建（不占你的时间，建好的部分现在就能看）：'
                     f'python .creator/kit/tool.py {command}')
    lines.append('看片：reel sheet 片子 --range 起..止（格子上是原片秒数，排进时间线就写这个秒数）；'
                 '翻全部片源：reel sheet 文件夹；按台词找：reel find 关键词（要先 material 转台词）。')
    return head + '\n' + '\n'.join(lines), 0 if films and not failed else 1


# ---------- 拼图 ----------

def secs(text, what):
    try:
        v = float(str(text).strip())
    except (TypeError, ValueError, OverflowError):
        raise Bad(f'{what}「{text}」不是秒数。') from None
    if not math.isfinite(v):
        raise Bad(f'{what}「{text}」不是秒数。')
    return v


def clock(t):
    t = max(0.0, t)
    return f'{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:04.1f}' if t >= 3600 else f'{int(t // 60)}:{t % 60:04.1f}'


def thin(items, n):
    """多了就均匀挑 n 个，头尾都留。"""
    if len(items) <= n:
        return list(items)
    if n == 1:
        return [items[0]]
    return [items[round(i * (len(items) - 1) / (n - 1))] for i in range(n)]


def font(size):
    if sys.platform == 'darwin':
        for path in ('/System/Library/Fonts/Hiragino Sans GB.ttc', '/System/Library/Fonts/STHeiti Light.ttc', '/System/Library/Fonts/Supplemental/Arial Unicode.ttf'):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    for name in ('msyh.ttc', 'msyhbd.ttc', 'simhei.ttf', 'arial.ttf', 'DejaVuSans.ttf', 'NotoSansCJK-Regular.ttc', 'PingFang.ttc'):
        for d in (os.path.join(os.environ.get('WINDIR') or 'C:/Windows/', 'Fonts'), '/usr/share/fonts/truetype/dejavu', '/System/Library/Fonts'):
            try:
                return ImageFont.truetype(os.path.join(d, name), size)
            except OSError:
                continue
    return ImageFont.load_default()


def visible_rgb(im):
    """转 RGB 之前先把透明的地方铺上底：直接丢掉透明度，被透明盖掉的颜色又会露出来。"""
    rgba = im.convert('RGBA')
    base = Image.new('RGB', rgba.size, (32, 32, 32))
    base.paste(rgba, mask=rgba.getchannel('A'))
    return base


def draw_sheet(rows, out, cols, tile_w, max_width):
    """rows: [(行标题或 None, [(秒, 小图)])]；每格左上角写秒数，太暗的格子标「黑」。回 [(秒, 是否黑)]。"""
    cols = max(1, min(cols, (max_width - 4) // (tile_w + 4)))
    tile_h = round(tile_w * 9 / 16)   # 格子一律 16:9，竖屏的片子缩进格子里居中（不然一张拼图高到 2900 像素，读一张要多等十几秒）
    head_h = 22
    lines = []
    for title, items in rows:
        if title:
            lines.append(('title', title))
        for i in range(0, len(items), cols):
            lines.append(('tiles', items[i:i + cols]))
    H = sum(head_h if k == 'title' else tile_h + 4 for k, _ in lines) + 4
    W = cols * (tile_w + 4) + 4
    sheet = Image.new('RGB', (W, H), (32, 32, 32))
    d = ImageDraw.Draw(sheet)
    small, big = font(max(12, tile_w // 14)), font(15)
    y, facts = 4, []
    for kind, val in lines:
        if kind == 'title':
            d.text((6, y + 2), val, fill=(255, 220, 120), font=big)
            y += head_h
            continue
        x = 4
        for item in val:
            if item is None:   # 空格子（find 里一句不满三格时占位）
                x += tile_w + 4
                continue
            t, p = item[0], item[1]
            with Image.open(p) as im:
                im = visible_rgb(im)
                dark = ImageStat.Stat(im.convert('L')).mean[0] < 18
                im.thumbnail((tile_w, tile_h))
            sheet.paste(im, (x + (tile_w - im.width) // 2, y + (tile_h - im.height) // 2))
            label = (item[2] if len(item) > 2 else f'{t:.1f}') + ('  黑' if dark else '')   # 第三项是自己写的格子标签（board 用）
            box = d.textbbox((x + 3, y + 2), label, font=small)
            d.rectangle((box[0] - 2, box[1] - 1, box[2] + 2, box[3] + 1), fill=(0, 0, 0))
            d.text((x + 3, y + 2), label, fill=(255, 255, 255), font=small)
            facts.append((t, dark))
            x += tile_w + 4
        y += tile_h + 4
    sheet.save(out, quality=82)
    return facts


def ffmpeg_sheet(ff, rows, out, cols, tile_w, work):
    """没装 Pillow：用 ffmpeg 的 tile 拼（不写秒数，秒数写在回话里）。"""
    items = [x[1] for _, its in rows for x in its if x]
    seq = out.parent / (out.stem + '_seq')
    shutil.rmtree(seq, ignore_errors=True)
    seq.mkdir()
    try:
        for k, p in enumerate(items):
            shutil.copyfile(p, seq / f't{k:04d}.jpg')
        r_ = (len(items) + cols - 1) // cols
        r = subprocess.run([ff, '-hide_banner', '-nostdin', '-v', 'error', '-framerate', '1', '-i', str(seq / 't%04d.jpg'),
                            '-vf', f'scale={tile_w}:-2,tile={cols}x{r_}:padding=4:color=0x202020', '-frames:v', '1', '-q:v', '3', '-y', str(out)],
                           capture_output=True, timeout=90, creationflags=HIDE)
        if r.returncode != 0 or not out.is_file():
            raise Bad('拼图失败：' + r.stderr.decode('utf-8', 'replace')[-200:])
    finally:
        shutil.rmtree(seq, ignore_errors=True)
    return [(x[0], False) for _, its in rows for x in its if x]


MIN_TILE = 150   # 格子再窄就看不清人了


def layout(ctx, cols):
    """照核心给的 max_width 定一张拼图几列、格子多宽、最多几格、整张图的高度上限。
    MiniMax 的 max_width 是 640：上下文里的图越大，之后每次调用都要多等好几秒
    所以宽度窄的模型一张图格子少、整张不过 0.5 兆像素左右；宽的模型照旧 6 列 36 格。"""
    max_width = int(ctx.get('max_width') or 1600)
    cols = max(1, min(cols, (max_width - 4) // (MIN_TILE + 4)))
    tile_w = min(TILE_W, (max_width - 4) // cols - 4)
    tile_h = round(tile_w * 9 / 16)
    tall = max(720, int(max_width * 0.7))   # 一张拼图最多这么高
    return cols, tile_w, cols * max(3, tall // (tile_h + 4)), tall, tile_h


def make_sheet(work, ctx, rows, tag, cols):
    lib = store(work)
    sheets = lib / 'sheets'
    if is_link(sheets):
        raise Bad('片库的 sheets 文件夹是链接，不往里写。')
    sheets.mkdir(exist_ok=True)
    out = sheets / f'{tag}_{int(time.time() * 1000) % 10**8}.jpg'
    max_width = int(ctx.get('max_width') or 1600)
    cols, tile_w = layout(ctx, cols)[:2]
    if Image is not None:
        facts = draw_sheet(rows, out, cols, tile_w, max_width)
    else:
        facts = ffmpeg_sheet(tools()[0], rows, out, cols, tile_w, work)
    return out, facts


def library_of(work, src):
    """这个片子、这个文件夹里的片子：回 (能看片库的, 遮过一截看不了的各一句话)。"""
    _, fp = tools()
    lib = store(work)
    films, _, held = films_for(work, lib, fp, films_under(work, src))
    return films, held


def need_index(films):
    said = ''
    for old, head in ((False, '这些片子还没建片库：'), (True, '这些片子以前建过片库，但认不准那些小图是不是现在这份画面，先不用：')):
        names = [f.name for f in films if f.old == old]
        said += head + '、'.join(names[:6]) + ('等' if len(names) > 6 else '') + '。' if names else ''
    return said + '先跑 reel index（长片在后台建，建好的部分随时能看）。'


def sheet_args(a):
    """先把数字都核对好，再去碰文件。回 (n, cols, 要看的段)。段是 [(标题, 起, 止, 格数)]，没给范围时是 None。"""
    n, cols = secs(a.n, '--n'), secs(a.cols, '--cols')
    if not (1 <= n <= 60 and 1 <= cols <= 10 and n == int(n) and cols == int(cols)):
        raise Bad('--n 写 1 到 60 的整数，--cols 写 1 到 10 的整数。')
    n, cols = int(n), int(cols)
    if a.around and a.span_range:
        raise Bad('--around 和 --range 只写一个。')
    if a.around:
        span = secs(a.span, '--span')
        if not 1 <= span <= 600:
            raise Bad('--span 写 1 到 600 秒。')
        ts = [secs(x, '--around 里的') for x in re.split(r'[,，\s]+', a.around.strip()) if x]
        if not ts or len(ts) > 24:
            raise Bad('--around 写 1 到 24 个秒数，用逗号隔开。')
        return n, cols, [(f'{t:g} 秒前后 {span / 2:g} 秒', t - span / 2, t + span / 2, max(1, n // len(ts))) for t in ts]
    if a.span_range:
        m = re.fullmatch(r'\s*([-\d.]+)\s*(?:\.\.|-|~|到)\s*([-\d.]+)\s*', a.span_range)
        if not m:
            raise Bad(f'--range 写成 起..止（秒），比如 3700..3800；你写的是「{a.span_range}」。')
        lo, hi = secs(m[1], '--range 起点'), secs(m[2], '--range 终点')
        if hi <= lo:
            raise Bad('--range 的终点要比起点大。')
        return n, cols, [(None, lo, hi, n)]
    return n, cols, None


def sheet(work, a, ctx):
    n, cols, spans = sheet_args(a)
    cols, _, most, tall, tile_h = layout(ctx, cols)
    if n > most:   # 窄的模型一张图少放几格
        n = most
        spans = [(t, lo, hi, min(k, most)) for t, lo, hi, k in spans] if spans else None
    films, held = library_of(work, a.src)
    empty = [f for f in films if not f.tiles()]
    if len(films) > 1:   # 文件夹：每个片子一行
        have = [f for f in films if f.tiles()]
        if not have:
            raise Bad('\n'.join([need_index(empty), *few(held)]))
        per = cols
        outs, said = [], []
        rows_per_sheet = max(1, min(PER_SHEET // per, tall // (tile_h + 26)))
        for i in range(0, len(have), rows_per_sheet):
            chunk = have[i:i + rows_per_sheet]
            rows = [(f'{f.name}（{mins(f.info["dur"])}{"" if f.done() else "，还在建"}）', thin(f.tiles(), per)) for f in chunk]
            out, _ = make_sheet(work, ctx, rows, 'folder', cols)
            outs.append(out)
            if len(outs) >= 8:
                said.append(f'片子太多，只拼了前 {i + len(chunk)} 个；后面的按子文件夹分开看。')
                break
        text = [f'拼了 {len(outs)} 张，每个片子一行、从头到尾均匀取 {per} 格，格子左上角是原片秒数：']
        text += [rel(work, o) for o in outs]
        text.append('用读图工具打开才算看过。看中哪一段，再 reel sheet 那个片子 --range 起..止 细看。')
        if empty:
            text.append(need_index(empty))
        return '\n'.join(text + said + few(held)), 0
    f = films[0] if films else None
    if not f:
        raise Bad(f'{a.src} 读不出片长或没有画面。')
    tiles = f.tiles()
    if not tiles:
        raise Bad('\n'.join([need_index([f]), *few(held)]))
    dur = f.info['dur']
    notes = few(held)
    rows = []
    for title, lo, hi, k in spans or [(None, 0.0, dur, n)]:
        got = [x for x in tiles if lo <= x[0] <= hi]
        if f.long:   # 只有关键帧：起点那一刻画面上的，是起点前最近的那一格（两个关键帧之间可能隔十几秒）
            got = [x for x in tiles if x[0] < lo][-1:] + got
        if got:
            rows.append((title, thin(got, k)))
        elif title:
            notes.append(f'{title}：片库里没有格子' + ('（还没建到这里）' if not f.done() and lo > f.covered() else '') + '。')
    if not f.done() and (spans is None or max(hi for _, _, hi, _ in spans) > f.covered() + 1):
        notes.append(f'（片库只建到 {f.covered():.0f} 秒，后面的等 reel index 建完再看）')
    if not rows:
        raise Bad(f'这一段片库里一格都没有（片库建到 {f.covered():.0f} 秒，片长 {dur:.0f} 秒）。' +
                  ('还没建完，等 reel index 建完再看。' if not f.done() else '换一段，或者把 --span 写大一点。'))
    out, facts = make_sheet(work, ctx, rows, 'sheet', cols)
    shown = [t for t, _ in facts]
    dark = [t for t, d in facts if d]
    text = [f'拼图：{rel(work, out)}（{len(shown)} 格，{shown[0]:.1f} 到 {shown[-1]:.1f} 秒，格子左上角是原片秒数）。用读图工具打开才算看过。']
    if f.long:
        text.append('长片的片库只有关键帧，这部大约每 '
                    f'{max(1.0, dur / max(1, len(tiles))):.0f} 秒一格，多半落在换镜头处；某一格就是那一秒的真画面，'
                    '排进时间线直接写它的秒数当入点。要看两格之间的动作，再用 look frames 片子 --at 秒数 取一两格，不要整段扫。')
    if dark:
        text.append('这几格几乎全黑（片头片尾、转场或片商卡），别选：' + '、'.join(f'{t:.1f}' for t in dark[:12]) + '。')
    text += notes
    if Image is None:
        text.append('（这台电脑没装 Pillow，格子上没写秒数；从左到右、从上到下依次是：' + '、'.join(f'{t:.1f}' for t in shown) + '）')
    lines = speech(work, f)
    if lines:
        lo, hi = shown[0] - 2, shown[-1] + 2
        said = [x for x in lines if lo <= x[0] <= hi]
        if said:
            text.append(f'这一段的台词（material 转的，{len(said)} 句）：')
            text += [f'  {s:.1f}–{e:.1f} {w}' for s, e, w in thin(said, 40)]
    ctx.get('emit', lambda *x, **k: None)('evidence', command='sheet', source=f.name, files=[rel(work, out)])
    return '\n'.join(text), 0


# ---------- 台词 ----------

STAMP = re.compile(r'^\[(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)\s*[–\-~]\s*(?:(\d+):)?(\d+):(\d+(?:\.\d+)?)\]\s*(.+)$')
SRT_TIME = re.compile(r'(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)')


def stamped(man, m):
    """一份转写里带秒数的句子，按先后排。"""
    out = []
    for seg in m.get('segments') or []:
        p = man.parent / str((seg or {}).get('file', '')) if isinstance(seg, dict) else None
        if not p or p.parent != man.parent or not p.is_file() or is_link(p):
            continue
        for line in p.read_text(encoding='utf-8', errors='replace').splitlines():
            x = STAMP.match(line.strip())
            if x:
                a = int(x[1] or 0) * 3600 + int(x[2]) * 60 + float(x[3])
                b = int(x[4] or 0) * 3600 + int(x[5]) * 60 + float(x[6])
                out.append((a, b, x[7].strip()))
    return sorted(out)


def ends_print(path):
    """老版 material 给 64 MB 以上的片子记的指纹：大小和头尾各 4 MB。没那么大的当时就是整份，回空。"""
    size, part = path.stat().st_size, 4 << 20
    if size <= 64 << 20:
        return ''
    h = hashlib.sha256(str(size).encode())
    with path.open('rb') as f:
        for at in (0, size - part):
            f.seek(at)
            h.update(f.read(part))
    return h.hexdigest()


def speech(work, f):
    """这部片子的台词 [(起, 止, 字)]：先找 material 转好的（.creator/scratch/material/*/manifest.json 的 source 对得上），再找同名 .srt。"""
    out, old, ends = [], [], None
    mat = work / '.creator' / 'scratch' / 'material'
    if mat.is_dir() and not is_link(mat):
        for man in sorted(mat.glob('*/manifest.json')):
            if is_link(man.parent) or is_link(man):
                continue
            try:
                m = json.loads(man.read_text(encoding='utf-8'))
            except (OSError, ValueError, RecursionError):
                continue
            if not isinstance(m, dict) or str(m.get('source', '')).replace('\\', '/') != f.name:
                continue
            if m.get('mode', 'timed') != 'timed':
                continue
            if ends is None:
                ends = ends_print(f.film)
            if ends and m.get('fingerprint') == ends and not m.get('confirmed_sha256'):   # 老版转的大片子，清单里只有头尾：没有整份核得上的才用它
                old.append((man, m))
                continue
            if masked._sha(f.film) not in (m.get('fingerprint'), m.get('confirmed_sha256')):   # 后一个是用户说过没换过的老录音
                continue
            if out := stamped(man, m):
                return out
        for man, m in old:
            if out := stamped(man, m):
                return out
    srt = f.film.with_suffix('.srt')
    if srt.is_file() and not is_link(srt):
        blocks = re.split(r'\n\s*\n', srt.read_text(encoding='utf-8', errors='replace'))
        for b in blocks:
            m = SRT_TIME.search(b)
            if m:
                g = [int(x) for x in m.groups()]
                a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                e = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                words = ' '.join(b[m.end():].split())
                if words:
                    out.append((a, e, words))
    return sorted(out)


def find(work, a, ctx):
    words = [w for w in re.split(r'[|｜]', a.words) if w.strip()]
    if not words:
        raise Bad('要找的词写成 词1|词2。')
    span = secs(a.span, '--span')
    if not 2 <= span <= 120:
        raise Bad('--span 写 2 到 120 秒。')
    films, held = library_of(work, a.src or '素材')
    hits, no_text = [], []
    for f in films:
        lines = speech(work, f)
        if not lines:
            no_text.append(f.name)
            continue
        for s, e, w in lines:
            if any(k.strip() in w for k in words):
                hits.append((f, s, e, w))
    if not hits:
        msg = f'台词里没有「{"、".join(words)}」。'
        if no_text:
            msg += '这些片子还没有台词：' + '、'.join(no_text[:6]) + '。先跑 material 片子 转台词（本机转，两小时的片子两三分钟），转完再 reel find。'
        else:
            msg += '换个说法（人名、地名、动作），或者直接 reel sheet 片子 --range 翻画面。'
        return '\n'.join([msg, *(['下面这些没有搜：', *few(held)] if held else [])]), 1
    text = [f'找到 {len(hits)} 句：']
    text += [f'  {i + 1}. {f.name} {s:.1f}–{e:.1f} {w}' for i, (f, s, e, w) in enumerate(hits[:40])]
    cells, missing, indexes = [], [], {}
    for i, (f, s, e, w) in enumerate(hits[:12]):
        if f.name not in indexes:
            indexes[f.name] = f.tiles()
        tiles = indexes[f.name]
        lo = bisect_right(tiles, s, key=lambda x: x[0])
        hi = bisect_right(tiles, s + span, key=lambda x: x[0])
        got = tiles[max(0, lo-1):hi]
        if got:
            cells.append((f'{i + 1}. {Path(f.name).stem[:16]} {s:.1f}「{w[:14]}」', (thin(got, 3) + [None, None])[:3]))
        else:
            missing.append(i + 1)
    cols, _, _, tall, tile_h = layout(ctx, COLS)
    per_row = max(1, cols // 3)   # 宽的一行放两句，窄的（MiniMax 640）一行一句，每句三格
    cells = cells[:per_row * max(1, tall // (tile_h + 26))]
    rows = []
    for k in range(0, len(cells), per_row):
        pair = cells[k:k + per_row]
        rows.append(('      '.join(c[0] for c in pair), sum((c[1] for c in pair), [])))
    if rows:
        out, _ = make_sheet(work, ctx, rows, 'find', COLS)
        text.append(f'前 {len(cells)} 句说话时和之后的画面拼在 {rel(work, out)}（每句三格，第一格是开口时画面上的镜头，格子上是原片秒数）。用读图工具打开才算看过。')
        ctx.get('emit', lambda *x, **k: None)('evidence', command='find', source=hits[0][0].name, files=[rel(work, out)])
    if missing:
        text.append('第 ' + '、'.join(map(str, missing)) + ' 句那里片库还没有画面（reel index 还没建到），建完再 reel sheet 片子 --around 秒数。')
    return '\n'.join([*text, *(['下面这些没有搜：', *few(held)] if held else [])]), 0


# ---------- 照单子或时间线拼核对图 ----------

STILL = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}


def finite(x):
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) else None


def timeline_track(work, given, track):
    """Return a named or primary track, using the same project fence for boards and spot checks."""
    name = str(given).replace('\\', '/').strip().strip('/')
    name = name[len('时间线/'):] if name.startswith('时间线/') else name
    name = name[:-5] if name.lower().endswith('.json') else name
    if not name or '/' in name or re.search(r'[:*?"<>|\x00-\x1f]', name):
        raise Bad(f'集名写错了：{given!r}。集名就是 时间线/ 里的文件名，不带 .json；要照画面单子拼就写 .tsv 的路径。')
    path = inside(work, f'时间线/{name}.json', '时间线')
    if not path.is_file():
        raise Bad(f'没有 时间线/{name}.json。先 cut add 排好主轨，或者写画面单子 .tsv 的路径。')
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        raise Bad(f'时间线/{name}.json 读不了。用 cut show {name} 看看它是不是好的。') from None
    tracks = [t for t in (doc.get('tracks') if isinstance(doc, dict) else None) or [] if isinstance(t, dict)]
    t = next((t for t in tracks if t.get('id') == track), None) if track else next((t for t in tracks if t.get('kind') == 'video' and t.get('clips')), None)
    if not t:
        raise Bad(f'这一集没有{"编号 " + track + " 的轨" if track else "放了画面的轨"}。')
    return t


def shots_of_timeline(work, given, track):
    """时间线主轨（或 --track 那条）上的每一镜：(时间线起点, 素材, 入点, 用几秒)。"""
    t = timeline_track(work, given, track)
    out = []
    for c in t.get('clips') or []:
        if not isinstance(c, dict) or not c.get('media'):
            continue
        start, dur, cin = finite(c.get('start')), finite(c.get('duration')), finite(c.get('in', 0)) or 0.0
        if start is None or dur is None or dur <= 0:
            continue
        out.append((start, str(c['media']), cin, dur))
    return sorted(out)


def _table_start(lines):
    return next((i for i, line in enumerate(lines) if line.strip() and not line.lstrip().startswith('#')), len(lines))


def shots_of_rows(path):
    """画面单子（素材 从第几秒 用几秒 [放在第几秒] …）或挑段单子（素材 从第几秒 到第几秒 用几秒 靠近第几秒 …）。"""
    try:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    except (OSError, UnicodeDecodeError):
        raise Bad(f'{path.name} 读不了，要 UTF-8 的 .tsv。') from None
    start = _table_start(lines)
    if start == len(lines):
        raise Bad(f'{path.name} 是空的。')
    head = [h.strip() for h in lines[start].split('\t')]
    col = {h: i for i, h in enumerate(head)}
    if '素材' not in col or '从第几秒' not in col or '用几秒' not in col:
        raise Bad(f'{path.name} 的表头要有「素材」「从第几秒」「用几秒」，现在是：{"、".join(head)}。')
    at = col.get('靠近第几秒')
    out, clock, errors = [], 0.0, []
    for number, line in enumerate(lines[start+1:], start+2):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        cells = line.split('\t') + [''] * len(head)
        dur = finite(cells[col['用几秒']])
        lo = finite(cells[col['从第几秒']])
        cin = finite(cells[at]) if at is not None and cells[at].strip() else lo
        hi = finite(cells[col['到第几秒']]) if '到第几秒' in col and cells[col['到第几秒']].strip() else float('inf')
        put = finite(cells[col['放在第几秒']]) if '放在第几秒' in col and cells[col['放在第几秒']].strip() else clock
        if (not cells[col['素材']].strip() or not dur or dur < 0 or lo is None or lo < 0 or cin is None
                or hi is None or put is None or put < 0 or hi-lo < dur-1e-6 or not lo <= cin <= hi):
            errors.append(f'第 {number} 行「{line}」未核。填素材名和非负秒数，用几秒须大于零且放得进区间，靠近点须在区间内。')
            continue
        cin = max(lo, min(cin, hi-dur))
        out.append((clock if put is None else put, cells[col['素材']].strip(), cin, dur))
        clock = (clock if put is None else put) + dur
    if errors:
        raise Bad('\n'.join(errors + ['示例：素材/片.mp4\t0\t5\t2\t1\t第1句']))
    return out


def grab_one(work, media, t, folder):
    """片库里没有挨得够近的格子时，用处理器单取一帧（不带显卡参数，零点几秒）。"""
    ff = tools()[0]
    folder.mkdir(exist_ok=True)
    picked, t, _ = masked.still(work, media, t, '取核对图', Bad, ff)
    media = Path(work) / picked
    version = masked._sha(media)
    out = folder / f'{hashlib.sha1(f"{media}|{version}|{t:.3f}".encode("utf-8")).hexdigest()[:12]}.jpg'
    if out.is_file():
        return out
    r = subprocess.run([ff, '-hide_banner', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', '-ss', f'{max(0.0, t):.3f}', '-i', str(media), '-frames:v', '1',
                        '-vf', f'scale={THUMB_W}:-2', '-q:v', '4', '-y', str(out)], capture_output=True, timeout=60, creationflags=HIDE)
    return out if r.returncode == 0 and out.is_file() and version == masked._sha(media) else None


def board(work, a, ctx):
    """照时间线主轨或画面单子，每一镜取入点那一格拼成一张（静图就是图本身）。换完镜头一两秒看一遍，不用先出试看。"""
    if a.src.lower().endswith('.tsv'):
        shots = shots_of_rows(inside(work, a.src, '画面单子'))
    else:
        shots = shots_of_timeline(work, a.src, a.track)
    if not shots:
        raise Bad(f'{a.src} 里没有能拼的镜头。')
    if a.film or a.text or a.rows or a.src.lower().endswith('.tsv') or any(text_tracks(work, a.src)):
        return review(work, a, ctx, shots)
    _, fp = tools()
    lib = store(work)
    grabbed = lib / 'board'
    if is_link(grabbed):
        raise Bad('片库的 board 文件夹是链接，不往里写。')
    cols, _, most, _, _ = layout(ctx, COLS)
    films, items, notes, unsure, slow = {}, [], [], [], 0   # unsure：认不准遮没遮好的那几镜，不放进图里，别的镜照出
    began = time.monotonic()
    for k, (start, media, cin, dur) in enumerate(shots, 1):
        label = f'{k} @{start:.1f}'
        try:
            path = inside(work, media, '素材')
        except Bad as e:
            notes.append(f'第 {k} 镜：{e}')
            continue
        if not path.is_file():
            notes.append(f'第 {k} 镜：找不到 {media}。')
            continue
        if path.suffix.lower() in STILL:
            try:
                masked.safe(work, path, 0, .001, '片库核对', Bad)
            except Bad as e:
                unsure.append(f'第 {k} 镜：未核，{e}')
                continue
            items.append((start, path, label))
            continue
        if (Path(work) / masked.HOME).exists():
            films[path] = None, []  # 邻近格子可能在遮挡区间外，只认实际入点。
        if path not in films:
            f = (films_for(work, lib, fp, [path])[0] or [None])[0]
            films[path] = f, f.tiles() if f else []
        f, tiles = films[path]
        i = bisect_right(tiles, cin + .5, key=lambda x: x[0])
        pick = tiles[i-1] if i else None
        tolerance = 1.0 if not (f and f.long) else 20.0
        if f and f.long and pick:   # 长片只有关键帧：这一镜中间要是又有关键帧，多半是换了镜头
            j = bisect_right(tiles, cin + .3, key=lambda x: x[0])
            inner = tiles[j:j+1] if j < len(tiles) and tiles[j][0] < cin + dur - .2 else []
            if inner:
                notes.append(f'第 {k} 镜（{Path(media).name} {cin:.1f} 起 {dur:.1f} 秒）中间 {inner[0][0]:.1f} 秒处片子换了画面，看看要不要缩短或挪入点。')
        if not pick or cin - pick[0] > tolerance:
            if time.monotonic() - began > 60:
                notes.append(f'第 {k} 镜：片库里没有这一秒附近的格子，时间不够没再单取。')
                continue
            try:
                one = grab_one(work, path, cin, grabbed)
            except Bad as e:
                unsure.append(f'第 {k} 镜：未核，{e}')
                continue
            slow += 1
            if not one:
                notes.append(f'第 {k} 镜：{Path(media).name} 第 {cin:.1f} 秒取不出画面（超出片长？）。')
                continue
            pick = (cin, one)
        items.append((start, pick[1], label))
    if not items:
        raise Bad('一镜都拼不出来：' + '；'.join([*unsure, *notes][:4]))
    outs = []
    for i in range(0, len(items), most):
        out, facts = make_sheet(work, ctx, [(None, items[i:i + most])], 'board', COLS)
        outs.append(out)
        notes += [f'第 {items[i + j][2].split()[0]} 镜几乎全黑。' for j, (t, dark) in enumerate(facts) if dark]
    text = [f'核对图 {len(outs)} 张，{len(items)} 镜，每镜一格（入点那一帧，静图就是图本身），格子左上角是「第几镜 @时间线秒」：']
    text += [rel(work, o) for o in outs]
    text += unsure
    text.append('用读图工具打开才算看过。这是挑画面用的：字幕、推拉、裁切不在图上；看字和位置才出试看。换了镜头再敲一遍这条，一两秒出图。')
    if slow:
        text.append(f'有 {slow} 镜片库里没有挨得够近的格子，单取了一帧；先 reel index 素材 建好片库会更快。')
    text += notes[:20]
    ctx.get('emit', lambda *x, **k: None)('evidence', command='board', source=str(a.src), files=[rel(work, o) for o in outs])
    return '\n'.join(text), 0


# ---------- 核对页：每镜的画面和这时口播说的话摆在一行，照着一格一格核「是不是这句话说的东西」 ----------
#
# 把成片整条看一遍：画面找到了，和那句口播说的却不是一回事。
# 比如口播讲渡口，逐镜表写「等船的人」，画面却是栏杆上的一只鸟；字幕念的两个名字和画面上的人对调；
# 大字还停在上一段的标题，口播已经讲到下一段；站在画框边上的人被切掉半张脸。
# 这些在逐镜表和时间线里都看不出来，要把真画面和那句话并排放着才看得出。

try:   # 可选：标出贴着画框边、可能被切的脸；没装就不标
    import cv2
except ImportError:   # pragma: no cover
    cv2 = None

NUMBERED = re.compile(r'^\s*第\s*[0-9０-９一二三四五六七八九十百]+\s*(?:句|段|条)\s*[：:、.．]?\s*')


def spoken_chars(text):
    return len(re.findall(r'[一-鿿0-9A-Za-z]', text))


def sentences_of(path):
    """文案：一行一句（「第1句：」这类开头去掉），空行不算。"""
    try:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    except (OSError, UnicodeDecodeError):
        raise Bad(f'{path.name} 读不了，要 UTF-8 的文字文件。') from None
    if any(NUMBERED.match(l) for l in lines):   # 有标「第几句」的，只要这些行
        lines = [l for l in lines if NUMBERED.match(l)]
    out = [NUMBERED.sub('', l).strip() for l in lines]
    out = [l for l in out if spoken_chars(l)]
    if not out:
        raise Bad(f'{path.name} 里没有句子。')
    return out


def text_tracks(work, given):
    """时间线里的文字轨：片段最多的那条当口播字幕，其余当画面上的大字。回 (字幕 [(起, 止, 字)], 大字 [(起, 止, 字)])。"""
    name = str(given).replace('\\', '/').strip().strip('/')
    name = name[len('时间线/'):] if name.startswith('时间线/') else name
    name = name[:-5] if name.lower().endswith('.json') else name
    try:
        doc = json.loads(inside(work, f'时间线/{name}.json', '时间线').read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError, Bad):
        return [], []
    tracks = []
    for t in (doc.get('tracks') if isinstance(doc, dict) else None) or []:
        if not isinstance(t, dict) or t.get('kind') != 'text':
            continue
        rows = []
        for c in t.get('clips') or []:
            s, d = (finite(c.get('start')), finite(c.get('duration'))) if isinstance(c, dict) else (None, None)
            if s is not None and d and d > 0 and str(c.get('text') or '').strip():
                rows.append((s, s + d, ' '.join(str(c['text']).split())))
        if rows:
            tracks.append(sorted(rows))
    tracks.sort(key=len, reverse=True)
    return (tracks[0] if tracks else []), [x for t in tracks[1:] for x in t]


def overlapping(rows, lo, hi):
    """和这一镜重叠半秒以上（或这一镜太短就重叠就算）的那几条字。"""
    need = min(0.5, (hi - lo) / 2)
    return [w for s, e, w in rows if min(e, hi) - max(s, lo) >= need]


def claims_of(path, shots):
    """画面单子里「为什么」那一栏，按放的先后对到时间线上的每一镜（同样多就一一对，不一样多就按起点最近的对）。"""
    try:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    except (OSError, UnicodeDecodeError):
        raise Bad(f'{path.name} 读不了，要 UTF-8 的 .tsv。') from None
    lines = lines[_table_start(lines):]
    head = [h.strip() for h in (lines[0].split('\t') if lines else [])]
    if '为什么' not in head:
        return {}
    why = head.index('为什么')
    rows = shots_of_rows(path)
    texts = [c.split('\t')[why].strip() if len(c.split('\t')) > why else '' for c in lines[1:] if c.strip() and not c.lstrip().startswith('#')]
    texts = texts[:len(rows)]
    if len(rows) == len(shots):
        return {k: texts[k] for k in range(len(shots)) if k < len(texts)}
    out = {}
    for k, (start, *_rest) in enumerate(shots):
        best = min(range(len(rows)), key=lambda i: abs(rows[i][0] - start), default=None)
        if best is not None and abs(rows[best][0] - start) <= 0.6 and best < len(texts):
            out[k] = texts[best]
    return out


def film_frame(film, t, folder, work=None):
    """从成片取 t 秒那一帧（处理器，不带显卡参数）。"""
    ff = tools()[0]
    folder.mkdir(exist_ok=True)
    if work is not None:
        picked, t, _ = masked.still(work, film, t, '核对成片', Bad, ff)
        film = Path(work) / picked
    version = masked._sha(film)
    out = folder / f'{hashlib.sha1(f"{film}|{version}|{t:.3f}".encode("utf-8")).hexdigest()[:14]}.jpg'
    if out.is_file():
        return out
    r = subprocess.run([ff, '-hide_banner', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', '-ss', f'{max(0.0, t):.3f}', '-i', str(film), '-frames:v', '1',
                        '-vf', 'scale=480:-2', '-q:v', '4', '-y', str(out)], capture_output=True, timeout=60, creationflags=HIDE)
    return out if r.returncode == 0 and out.is_file() and version == masked._sha(film) else None


FACE_MODELS = {}   # 模型文件路径对载好的模型（载不进来是 None）


def load_cascade(cv2, xml):
    """载 OpenCV 的级联模型文件，载不进来回 None。软件装在带中文的目录里时 OpenCV 按路径打不开模型文件
    （载出来是空的，一用就抛 cv2.error），所以先按字节读出来从内存里载，老版本不认内存再按路径载。"""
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


def face_model(cv2):
    """OpenCV 自带的正脸模型，一次命令只载一次；载不进来回 None，这时当作认不出脸。"""
    try:
        xml = os.path.join(cv2.data.haarcascades, 'haarcascade_frontalface_default.xml')
    except AttributeError:   # 有的 OpenCV 不带模型文件
        return None
    if xml not in FACE_MODELS:
        FACE_MODELS[xml] = load_cascade(cv2, xml)
    return FACE_MODELS[xml]


def cut_faces(path):
    """画面里贴着上、左、右边的脸（多半被画框切了）有几张；没装 OpenCV 或人脸模型载不进来回 None（当作认不出脸）。"""
    if cv2 is None:
        return None
    try:   # cv2.imread 在 Windows 上读不了中文路径，先读成字节再解码
        import numpy
        img = cv2.imdecode(numpy.fromfile(str(path), dtype=numpy.uint8), cv2.IMREAD_COLOR)
    except (ImportError, OSError, ValueError):
        return None
    if img is None:
        return None
    h, w = img.shape[:2]
    det = face_model(cv2)
    if det is None:
        return None
    try:
        faces = det.detectMultiScale(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), scaleFactor=1.1, minNeighbors=5, minSize=(max(12, w // 40),) * 2)
    except cv2.error:
        return None
    edge = max(2, w // 120)
    return sum(1 for x, y, fw, fh in faces if y <= edge or x <= edge or x + fw >= w - edge)


def wrap(draw, text, fnt, width):
    lines, cur = [], ''
    for ch in text:
        if draw.textlength(cur + ch, font=fnt) > width:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    return lines + ([cur] if cur else [])


def is_tall(p):
    with Image.open(p) as im:
        return im.height > im.width


def draw_review(rows, out, ctx):
    """rows: [(标题, [图…], [文字行…])]；一镜一行，左边图、右边字。"""
    max_width = min(int(ctx.get('max_width') or 1600), 1400)
    # 整页可能没有静图或取帧已超时。保留文字行，有图的页仍按本页首图排版。
    if next((is_tall(p) for _, ps, _ in rows for p in ps), False):
        th = 210 if max_width < 900 else 320
        tile = round(th * 9 / 16)
    else:
        tile = 150 if max_width < 900 else 240
        th = round(tile * 9 / 16)
    pics = max((len(p) for _, p, _ in rows), default=0)
    tile = min(tile, max(32, int(max_width * .62 / max(pics, 1))-4))
    text_w = max_width - pics * (tile + 4) - 12
    small = font(13 if max_width < 900 else 16)
    probe = ImageDraw.Draw(Image.new('RGB', (10, 10)))
    blocks = []
    for title, ps, words in rows:
        lines = wrap(probe, title, small, text_w) + [x for w in words for x in wrap(probe, w, small, text_w)]
        h = max(th + 6, len(lines) * (small.size + 4) + 8)
        blocks.append((lines, ps, h))
    sheet = Image.new('RGB', (max_width, sum(h for *_, h in blocks) + 4), (32, 32, 32))
    d = ImageDraw.Draw(sheet)
    y = 4
    for lines, ps, h in blocks:
        x = 4
        for p in ps:
            with Image.open(p) as im:
                im = visible_rgb(im)
                im.thumbnail((tile, th))
            sheet.paste(im, (x + (tile - im.width) // 2, y + (th - im.height) // 2))
            x += tile + 4
        ty = y + 2
        for i, line in enumerate(lines):
            color = (255, 220, 120) if i == 0 else (235, 235, 235)
            d.text((x + 6, ty), line, fill=(255, 94, 94) if line.startswith(('重复', '未核')) else color, font=small)
            ty += small.size + 4
        d.line((0, y + h - 2, max_width, y + h - 2), fill=(70, 70, 70))
        y += h
    sheet.save(out, quality=82)


def review(work, a, ctx, shots):
    """核对页：一镜一行，成片里这一镜开头、结尾各一帧，旁边写这几秒口播（字幕）说的话、画面上的大字、单子里写的用途。"""
    if Image is None:
        raise Bad('核对页要 Pillow 写字，这台电脑没装。先用 reel board 集名 看画面，口播对照写在回话里。')
    film = inside(work, a.film, '成片（--film）') if a.film else None
    if film is not None and not film.is_file():
        raise Bad(f'找不到成片 {a.film}。先 cut export 出一版（试看也行），再拿它来核。')
    said, big = ([], []) if a.src.lower().endswith('.tsv') else text_tracks(work, a.src)
    lines = sentences_of(inside(work, a.text, '文案（--text）')) if a.text else []
    subtitles = said if lines else []
    if lines:   # 给了文案就拿文案当口播，时间线里的字都算画面上的字
        said = []
    claims = claims_of(inside(work, a.rows, '画面单子（--rows）'), shots) if a.rows else {}
    if a.src.lower().endswith('.tsv') and not claims:
        claims = claims_of(inside(work, a.src, '画面单子'), shots)
    total = max(s + d for s, _, _, d in shots)
    spans = []
    if lines and not said:   # 没有字幕：文案按字数摊到整条片子上
        weight = [spoken_chars(l) for l in lines]
        at = 0.0
        for l, wgt in zip(lines, weight):
            spans.append((at, at + total * wgt / sum(weight), l))
            at = spans[-1][1]
    lib = store(work)
    folder = lib / 'review'
    if is_link(folder):
        raise Bad('片库的 review 文件夹是链接，不往里写。')
    folder.mkdir(exist_ok=True)
    began = time.monotonic()
    rows, flags, short = [], [], 0
    uses = Counter(os.path.normcase(os.path.normpath(m)) for _, m, _, _ in shots)
    for k, (start, media, cin, dur) in enumerate(shots, 1):
        end = start + dur
        pics, words = [], []
        if uses[os.path.normcase(os.path.normpath(media))] > 1:
            words.append('重复素材：' + media)
        if film is not None:
            edge = min(0.3, dur / 3)
            for t in ((start + edge, end - edge) if dur >= 1.2 else (start + dur / 2,)):
                if time.monotonic() - began > 90:
                    short += 1
                    break
                p = film_frame(film, t, folder, work)
                if p:
                    pics.append(p)
        else:
            try:
                path = inside(work, media, '素材')
                if not path.is_file():
                    raise Bad(f'找不到 {media}，请补齐素材。')
                still = path.suffix.lower() in STILL
                if still:
                    masked.safe(work, path, 0, .001, '片库核对', Bad)
                else:
                    words.append(f'素材入点 {cin:g} 秒，出点 {cin+dur:g} 秒')
                edge = min(.08, dur / 6)
                for label, offset in ([('静图', 0)] if still else [('首', 0), ('中', dur/2), ('尾', dur-edge)]):
                    if time.monotonic()-began > 90:
                        short += 1
                        words.append('未核，取图超时。请分段重试。')
                        break
                    try:
                        p = path if still else film_frame(path, cin+offset, folder, work)
                        if not p:
                            raise Bad('取不到帧，请核对片长和入点。')
                        with Image.open(p) as im:
                            im.verify()
                        pics.append(p)
                    except (OSError, Bad, subprocess.TimeoutExpired) as exc:
                        words.append(f'未核，{label} {cin+offset:g} 秒：{exc if isinstance(exc,Bad) else "解码失败或超时，请检查原片。"}')
            except Bad as exc:
                words.append(f'未核，{exc}')
            flags.extend(f'第 {k} 镜：{w}' for w in words if w.startswith(('重复', '未核')))
        spoken = overlapping(said, start, end) if said else [l for s, e, l in spans if min(e, end) - max(s, start) >= min(0.5, dur / 2)]
        named = re.match(r'\s*第\s*(\d+)\s*句', claims.get(k - 1, ''))
        if lines and named and 1 <= int(named[1]) <= len(lines):   # 单子里写了第几句的，就是那一句（按字数摊会差一句）
            spoken = [lines[int(named[1]) - 1]]
        if spoken:
            words.append('这时口播：' + ' / '.join(dict.fromkeys(spoken))[:120])
        captions = overlapping(subtitles, start, end)
        if captions:
            words.append('字幕候选：' + ' / '.join(captions))
        shown = overlapping(big, start, end)
        if shown:
            words.append('画面大字：' + ' / '.join(dict.fromkeys(shown))[:80])
        if k - 1 in claims and claims[k - 1]:
            words.append('单子写：' + claims[k - 1][:80])
        if not spoken:
            words.append('未核口播，请补 --text 素材/文案.txt。')
        if Path(media).suffix.lower() in STILL and pics and film is not None:
            n = max((cut_faces(p) or 0) for p in pics) if cv2 is not None else 0
            if n:
                words.append(f'注意：有 {n} 张脸贴着画框边，可能切了头顶或半张脸')
                flags.append(f'第 {k} 镜（{start:.1f} 到 {end:.1f} 秒，{Path(media).name}）有脸贴着画框边，看看是不是切了头。')
        if not pics:
            words.insert(0, '本镜未取到画面。')
        rows.append((f'第 {k} 镜  {start:.1f}–{end:.1f} 秒  {Path(media).stem[:28]}', pics, words))
    if not any(p for _, p, _ in rows):
        raise Bad('一格画面都取不出来。请检查素材和取帧秒数。\n' + '\n'.join(flags))
    narrow = int(ctx.get('max_width') or 1600) < 900
    upright = next((is_tall(p) for _, ps, _ in rows for p in ps), False)
    per = (3 if narrow else 4) if upright else (5 if narrow else 8)
    outs = []
    for i in range(0, len(rows), per):
        out = folder / f'核对_{i // per + 1}_{int(time.time() * 1000) % 10**8}.jpg'
        draw_review(rows[i:i + per], out, ctx)
        outs.append(out)
    text = [f'核对页 {len(outs)} 张，{len(rows)} 镜，一镜一行：左边是' + ('成片里这一镜开头和结尾各一帧' if film else '原素材首中尾（静图一张，挑段按靠近点或区间开头估取）') +
            '，右边是这几秒口播说的话、画面上的大字、单子里写的用途：']
    text += [rel(work, o) for o in outs]
    text.append('逐行核：画面是不是这句话说的东西（人、物、事、作品名对不对得上），大字和口播是不是同一件事，'
                '老照片人头有没有被切。对不上的写下第几镜、几秒、为什么，用 cut swap 换掉，换完再出一版核一次。')
    if not said and not spans:
        text.append('时间线里没有口播字幕，也没给 --text 文案，右边只有单子写的用途。没字幕的活请加 --text 素材/文案.txt。')
    elif spans:
        text.append('文案对位为估计，未核实录音时间。单子里写了「第几句」的镜头用那一句，没写的按文案字数摊到整条片子上估，句子交界那一两镜可能差一句。')
    if short:
        text.append(f'取帧到了 90 秒还没取完，后面 {short} 镜少了画面；再敲一遍会接着取（取过的不重取）。')
    text += flags
    ctx.get('emit', lambda *x, **k: None)('evidence', command='board', source=str(a.src), files=[rel(work, o) for o in outs])
    return '\n'.join(text), 0


def run(args, ctx):
    work = Path(ctx['work']).resolve()
    if args and args[0] == 'edit':
        import sys
        from . import edit
        return edit.run(sys.modules[__name__], args[1:], ctx)
    if args and args[0] == 'story':
        import sys
        from . import story
        return story.run(sys.modules[__name__], args[1:], ctx)
    if not args or args[0] in ('-h', '--help', 'help'):
        return USAGE, 0 if args else 1
    options = args[:args.index('--')] if '--' in args else args
    if any(x in ('-h', '--help') for x in options[1:]) or args[1:] == ['help']:   # find help 素材/a.mp4 是找「help」这个词
        return USAGE, 0
    try:
        a = parser().parse_args(list(args))
        if a.cmd == 'index':
            return index(work, a, ctx)
        if a.cmd == 'sheet':
            return sheet(work, a, ctx)
        if a.cmd == 'board':
            return board(work, a, ctx)
        return find(work, a, ctx)
    except Bad as e:
        return str(e), 1
    except OSError as e:
        return f'读写片库出错：{e.strerror or e}。确认文件没被别的程序占着再试。', 1
