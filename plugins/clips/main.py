"""clips：照一张单子从片源里切出一段段小视频（或声音），顺手抽关键帧、拼头中尾核对图、查黑场和没声音。

录音前备料（预切几段对照片段加关键帧）原来每一遍都是模型自己写切片脚本：
写、改、跑、只为换几张关键帧又把 4K 原片整批重编一遍，一遍要好几分钟；
切完还要再写脚本抽头中尾帧拼图、量规格。
这里一条命令做完，再跑同一条时起止没变的段不重切，只改了关键帧的只重抽那几张。"""
import argparse
import bisect
import csv
import functools
import hashlib
import io
import json
import math
import operator
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from . import clock, masked
from .temp_folder import TempFolder

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
USAGE = ('用法：clips 单子.tsv [--to 交付/预切片段] [--height 720] [--only 名字,…] [--mute] [--clean] [--cpu] [--partial]；'
         '交付单子按用户要的段数和时长核对，分批切用 --partial 或 --only，仍核每段时长。'
         '只切一段：clips 片源 --range 起..止 [--name 名字] [--frames 秒,秒]。'
         '整条按段切：clips 录音 --every 55（每 55 秒一段，供分段核对用）。'
         '不切、只看：clips 单子.tsv --look（每段从片源取头、中、尾拼核对图，段多时每段取中间一帧；画面单子排好放上前先核一眼用它，单子里的图片也认）。'
         '单子一行一段，表头认：名字（或编号）、片源、起、止（或 长）、关键帧（片源里的秒，逗号隔开，可空）、说明（可空）；'
         '画面单子那五列（素材、从第几秒、用几秒、放在第几秒、为什么）也认。时间写秒或 分:秒。'
         '切好的放 --to/名字.mp4，关键帧放 --to/关键帧/名字_关键帧1.jpg，每段头中尾拼成核对图放 .creator/scratch/clips/。'
         '要切的几秒打过码的，软件自动带着；码带不上的那一段不切，回话说怎么补。用户说不用遮的，加 --without 编号 --why 原因，照原片切。'
         '再跑同一条命令：起止没变的段不重切，只改了关键帧的只重抽那几张。'
         '例：clips .creator/scratch/片段单子.tsv --to 交付/预切片段')
ENCODERS = (('h264_nvenc', ['-preset', 'p5', '-rc', 'vbr', '-cq', '21', '-b:v', '0']),
            ('h264_qsv', ['-global_quality', '22', '-bf', '0']), ('h264_amf', ['-quality', 'quality']),
            ('h264_videotoolbox', ['-q:v', '60']),
            ('h264_mf', ['-hw_encoding', '1', '-b:v', '6M']))   # 先挨个试显卡编码（h264_mf 是 Windows 自带的 Media Foundation，只认硬件那一路）；都不行自动用处理器。
# 核显关掉 B 帧：照素材原来的时刻编、有一帧停了很久的（录屏），它带着 B 帧会把停住前后那两帧的时刻写错
CPU = ('libx264', ['-preset', 'veryfast', '-crf', '20'])
BUDGET = 80   # 插件约定：一次调用两分钟内返回；切到这么多秒就先停，留出抽关键帧、拼核对图的时间，再跑一次接着切（切好的跳过）
HARD = 112    # 拼核对图也算进来，过了这个秒数就不拼了
IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
AUDIO_EXT = {'.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma'}
TABLE_EXT = {'.tsv', '.csv', '.txt'}
KEY_W = 640   # 关键帧宽
COLS = {
    'name': ('名字', '编号', '名称', '片段', '片段名', '文件名', '段', 'name', 'id', 'clip'),
    'src': ('片源', '素材', '源', '来源', '原片', '视频', '文件', 'src', 'source', 'media', 'file'),
    'start': ('起', '起点', '入点', '开始', '从', '从第几秒', '起秒', 'start', 'in', 'from', 'begin'),
    'end': ('止', '终点', '出点', '结束', '到', '止秒', 'end', 'out', 'to', 'stop'),
    'dur': ('长', '时长', '用几秒', '长度', '秒数', 'dur', 'duration', 'length', 'len'),
    'frames': ('关键帧', '关键帧秒', '静帧', '缩略图', 'frames', 'keys', 'keyframes', 'thumbs'),
    'note': ('说明', '为什么', '备注', '内容', '用途', '标签', 'label', 'note', 'why', 'desc'),
}


class Bad(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'参数写法不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='clips', add_help=False)
    p.add_argument('given')
    p.add_argument('--to', default='交付/预切片段')
    p.add_argument('--height', default='720')
    p.add_argument('--only', default='')
    p.add_argument('--range', dest='span', default='')
    p.add_argument('--name', default='')
    p.add_argument('--frames', default='')
    p.add_argument('--mute', action='store_true')
    p.add_argument('--partial', action='store_true')
    p.add_argument('--clean', action='store_true')
    p.add_argument('--cpu', action='store_true')
    p.add_argument('--look', action='store_true')
    p.add_argument('--every', default='')
    p.add_argument('--without', default='')
    p.add_argument('--why', default='')
    return p


def linked(path):
    """这个路径本身（不跟过去）是符号链接或目录联接。"""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003


def inside(work, given, what, write=False):
    """工作目录里的一个位置：出了工作目录、路上有链接或目录联接、带 NTFS 流名、进了 .creator（scratch 除外）都不收。"""
    text = str(given or '')
    if not text:
        raise Bad(f'少了{what}。{USAGE}')
    p = Path(text)
    if '\x00' in text or any(':' in part for part in p.parts[1 if p.drive else 0:]) or p.drive or p.is_absolute():
        raise Bad(f'{given} 不是工作目录里的相对路径。{what}要写相对工作目录的路径；项目外的片源先用 sources add 接进项目。')
    target = Path(os.path.normpath(work / p))
    if target != work and work not in target.parents:
        raise Bad(f'{given} 在工作目录外面。{what}要写相对工作目录的路径。')
    parts = target.relative_to(work).parts
    if parts and parts[0].lower() == '.creator' and not (len(parts) > 1 and parts[1].lower() == 'scratch'):
        raise Bad(f'{given} 在 .creator 里，那是软件自己的文件夹（.creator/scratch 除外）。')
    step = work
    for part in parts:
        step = step / part
        if not os.path.lexists(step):
            break
        if linked(step):
            raise Bad(f'{given} 的路上有链接或目录联接（{step.relative_to(work).as_posix()}），clips 不跟进去{"写" if write else "读"}。'
                      + ('换一个真文件夹。' if write else '请把真文件放进项目，或者用 sources add 接进来。'))
    if os.path.lexists(target) and not target.resolve().is_relative_to(work):
        raise Bad(f'{given} 实际指到工作目录外面，不收。')
    return target


def secs(text, what):
    """33.8、737.12s、12:17.1、1:02:03 都认。"""
    t = str(text).strip().rstrip('sS秒').strip()
    try:
        if ':' in t or '：' in t:
            n = 0.0
            for part in re.split('[:：]', t):
                n = n * 60 + float(part)
        else:
            n = float(t)
    except ValueError:
        raise Bad(f'{what}写成了 {text!r}，要写秒（33.8）或 分:秒（12:17.1）。') from None
    if n != n or n < 0 or n > 360000:
        raise Bad(f'{what}写成了 {text!r}，要写 0 以上的秒数。')
    return n


def sec_list(text, what):
    return [secs(x, what) for x in re.split(r'[,，、;；\s]+', str(text or '').strip()) if x]


def fmt(n):
    return f'{n:.3f}'.rstrip('0').rstrip('.')


def safe_name(text):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', str(text)).strip().rstrip('. ')
    for ext in ('.mp4', '.mov', '.wav', '.m4a'):
        if name.lower().endswith(ext):
            name = name[:-len(ext)]
    return name[:80]


def key_of(head):
    h = re.sub(r'[（(].*?[)）]', '', str(head)).strip().lower().replace(' ', '')
    for k, names in COLS.items():
        if h in names:
            return k
    return None


def read_table(work, path):
    try:
        raw = path.read_bytes().decode('utf-8-sig')
    except UnicodeDecodeError:
        raise Bad(f'{path.relative_to(work).as_posix()} 不是 UTF-8 文字，存成 UTF-8 再跑。') from None
    except OSError as e:
        raise Bad(f'{path.relative_to(work).as_posix()} 读不了（{e.strerror or e}）。') from None
    lines = [ln for ln in raw.splitlines() if ln.strip() and not ln.lstrip().startswith('#')]
    if len(lines) < 2:
        raise Bad(f'{path.relative_to(work).as_posix()} 里没有内容：第一行写表头（名字、片源、起、止、关键帧、说明），下面一行一段。')
    delim = '\t' if '\t' in lines[0] else ','
    rows = list(csv.reader(io.StringIO('\n'.join(lines)), delimiter=delim))
    head = [key_of(h) for h in rows[0]]
    if 'src' not in head or 'start' not in head or ('end' not in head and 'dur' not in head):
        raise Bad(f'{path.relative_to(work).as_posix()} 的表头是「{"、".join(rows[0])}」，认不出片源、起、止（或长）这几列。'
                  '第一行写：名字	片源	起	止	关键帧	说明（用 Tab 或逗号隔开）。')
    out = []
    for n, r in enumerate(rows[1:], 2):
        d = {}
        for k, v in zip(head, r):
            if k and k not in d:
                d[k] = v.strip()
        d['line'] = n
        out.append(d)
    return out


def plan_rows(work, a, sources=None):
    """交回 [{name, src, start, end, frames, note, line}] 和单子文件（只切一段时是 None）。"""
    first = Path(a.given)
    if first.suffix.lower() in TABLE_EXT:
        table = inside(work, a.given, '单子')
        if not table.is_file():
            raise Bad(f'没有 {a.given} 这个文件。')
        raw = read_table(work, table)
        if a.span or a.frames:
            raise Bad('--range、--frames 是只切一段时用的；用单子时把起止和关键帧写进单子里。')
    else:
        if a.every and not a.span:   # 整条按段切：先占一行，量到片长以后在 run 里展开
            step = secs(a.every, '--every')
            if not 5 <= step <= 3600:
                raise Bad('--every 写每段几秒，5 到 3600 之间，比如 --every 55。')
            stem = safe_name(a.name or Path(str(a.given)).stem)[:40] or '段'
            return [{'name': stem, 'src': a.given, 'start': 0.0, 'end': step, 'frames': [], 'note': '', 'line': 0, 'where': '这一条', 'every': step}], [], None
        if not a.span:
            raise Bad(f'{a.given} 不是单子（.tsv、.csv），只切一段要写 --range 起..止；整条按段切写 --every 秒。{USAGE}')
        lo, sep, hi = a.span.replace('..', '\x01').replace('～', '\x01').replace('~', '\x01').partition('\x01')
        if not sep:
            raise Bad(f'--range 写成了 {a.span!r}，要写 起..止，比如 --range 33.8..51 或 --range 12:17..12:36.5。')
        raw = [{'name': a.name, 'src': a.given, 'start': lo, 'end': hi, 'frames': a.frames, 'note': '', 'line': 0}]
        table = None
    if sources is not None:
        sources.update(r['src'] for r in raw if r.get('src'))
    rows, problems = [], []
    for i, r in enumerate(raw, 1):
        where = f'第 {r["line"]} 行' if r['line'] else '这一段'
        try:
            if not r.get('src'):
                raise Bad('片源是空的')
            start = secs(r.get('start', ''), '起')
            if r.get('end'):
                end = secs(r['end'], '止')
            elif r.get('dur'):
                end = start + secs(r['dur'], '长')
            else:
                raise Bad('止和长都是空的')
            if end - start < 0.1:
                raise Bad(f'止（{fmt(end)}）要比起（{fmt(start)}）晚')
            frames = sec_list(r.get('frames', ''), '关键帧')
            note = r.get('note', '')
            name = safe_name(r.get('name') or '') or (f'{i:02d}' + (f'_{safe_name(note)[:12]}' if note else ''))
            rows.append({'name': name, 'src': r['src'], 'start': start, 'end': end, 'frames': frames, 'note': note, 'line': r['line'], 'where': where})
        except Bad as e:
            problems.append(f'{where}：{e}')
    seen = {}
    for r in rows:
        if r['name'].lower() in seen:
            problems.append(f'{r["where"]}：名字「{r["name"]}」和{seen[r["name"].lower()]}重了，每段要一个不同的名字')
        seen.setdefault(r['name'].lower(), r['where'])
    if a.only:
        want = {safe_name(x).lower() for x in re.split(r'[,，、\s]+', a.only) if x}
        missing = sorted(want - set(seen))
        if missing:
            problems.append(f'--only 里的 {"、".join(missing)} 单子上没有（有的：{"、".join(r["name"] for r in rows)}）')
        rows = [r for r in rows if r['name'].lower() in want]
    return rows, problems, table


def probe(ffprobe, path):
    """{dur, video, audio, w, h, codec, fps}；读不出回 None。"""
    try:
        r = subprocess.run([ffprobe, '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,nb_frames,duration',
                            '-of', 'json', str(path)], capture_output=True, timeout=60, creationflags=HIDE)
        d = json.loads(r.stdout.decode('utf-8', 'replace') or '{}')
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    st = d.get('streams') or []
    v = next((s for s in st if s.get('codec_type') == 'video' and s.get('width')), None)
    try:
        dur = float((d.get('format') or {}).get('duration'))
    except (TypeError, ValueError):
        if not (v and Path(path).suffix.lower() in IMAGE_EXT):   # PNG 这类图片 ffprobe 不给时长，是图片就照样认
            return None
        dur = 0.0
    fps = 0.0
    if v and '/' in str(v.get('avg_frame_rate', '')):
        x, y = v['avg_frame_rate'].split('/')
        fps = float(x) / float(y) if float(y) else 0.0
    try:   # 一秒 20 帧以上，按最密的那个帧率数一帧不缺的，中间没有停住过的画面。缺了的、文件里没写的，切的时候再看
        x, y = v['r_frame_rate'].split('/')
        full = float(v['duration']) if fps >= 20 and abs(float(v['duration']) * float(x) / float(y) - int(v['nb_frames'])) <= 1.01 else 0.0
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        full = 0.0
    return {'full': full, 'dur': dur, 'video': bool(v), 'audio': any(s.get('codec_type') == 'audio' for s in st), 'w': (v or {}).get('width') or 0,
            'h': (v or {}).get('height') or 0, 'codec': (v or {}).get('codec_name') or next((s.get('codec_name') for s in st), ''), 'fps': fps}


def stamp(path):
    s = path.stat()
    return f'{s.st_size}:{s.st_mtime_ns}'


def source_stamp(path):
    """片源的记号。ts、mpg、flv 的多带一截：以前切的，开头的画面可能是错的，再跑同一条命令要重切，不能当成切好的跳过。
    ts、mpg 再多一截：以前中间断过的，断开以后的画面和声音都往前挪了。"""
    return stamp(path) + (':从完整帧读:照文件的时刻读' if loose(path) else ':从完整帧读' if is_flv(path) else '')


def software():
    """这个软件现在是哪一版（shell/package.json，做包和每次更新都换），取不到回空的。"""
    try:
        got = json.loads((Path(__file__).resolve().parents[2] / 'shell' / 'package.json').read_text(encoding='utf-8')).get('version')
    except (OSError, ValueError, AttributeError):
        return ''
    return got if isinstance(got, str) else ''


def digest(*parts):
    return hashlib.sha1(json.dumps(parts, ensure_ascii=False).encode('utf-8')).hexdigest()[:16]


def stop(proc):
    """到时限还没完：连它起的子进程一起结束（有的机器上 ffmpeg 外面套了一层，只结束外层的话真正在写文件的那个还活着）。"""
    if os.name == 'nt':
        try:
            subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], capture_output=True, timeout=15, creationflags=HIDE)
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        proc.kill()
        proc.communicate(timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def glob_safe(name):
    """段名当 glob 用时把 [ ] * ? 这些转义掉。"""
    return re.sub(r'([\[\]*?])', r'[\1]', name)


def drop(path):
    """删自己的临时文件；还被占着（刚结束的进程没放手）就先留着，下次开切前再清。"""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def ff(cmd, timeout):
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=HIDE)
    except OSError as e:
        return None, str(e)
    try:
        _, err = proc.communicate(timeout=max(1, timeout))
    except subprocess.TimeoutExpired:
        stop(proc)
        return None, '超时'
    msg = err.decode('utf-8', 'replace').strip().splitlines()
    return proc.returncode, (msg[-1][:200] if msg else '')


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


@functools.lru_cache(maxsize=1)
def lost():
    """PATH 上这份 ffmpeg 是不是 6.x、7.x：只读 ts、mpg 里的一路时，照旧写 -ss 会跳错（出片那边的 lost 是同一件事）。"""
    found = re.search(r'version n?(\d+)\.', asked('ffmpeg', '-version') or '')
    return bool(found) and found[1] in ('6', '7')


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


def into(path, stamp, kind, at, begin):
    """从 ts、mpg 里只读一路（kind：v 画面，a 第一条声音），从第 begin 秒读起：(写在 -i 前面的参数, 第 at 秒落在读出来的第几秒)。
    要的那一路还没开始，或者离开头太近，就从头读、不写 -ss：这时哪一版 ffmpeg 都拿这一路自己的第一刻当第 0 秒。
    读声音还要等画面也开始了才跳：跳到画面开始以前，会落到画面的第一个完整帧，前面那截声音就没了。"""
    start, late = opening(path, stamp)
    if begin <= max(late.get('v', 0.0) if kind == 'a' else 0.0, late.get(kind, 0.0)) + 0.2:
        return [], at - late.get(kind, 0.0)
    return (['-seek_timestamp', '1', '-ss', f'{start + begin:.6f}'] if lost() else ['-ss', f'{begin:.6f}']), at - begin   # 绝对时刻只给会跳错的那几版：别的版本写了反而晚一截


def stamp_of(path):
    try:
        s = os.stat(path)
        return s.st_size, s.st_mtime_ns
    except OSError:
        return 0, 0


def see_from(path, at, length=None, digits=3):
    """从第 at 秒起读画面（给了 length 就只读这么多秒）：(写在 -i 前面的参数, 接在滤镜最前面的一截)，出来第 0 秒就是 at。
    这个输入只取画面，声音用 hear_from 另开一个。第二样是空的就是照旧直接跳，命令和以前一字不差（digits 是 -ss 写几位小数）；不空的自己带逗号，拼在别的滤镜前面，长度也由它管。
    ts、mpg 直接跳会落在两个完整帧中间，画面要到下一个完整帧才有，前面停住不动或者空着：先问好起点前面那个完整帧在哪，从它前面 1 秒读起，多读的截掉。
    带 B 帧的 flv 从最前面 0.2 秒里起，跳转会错过第一个完整帧：从头读，不写 -ss。"""
    at = max(0.0, round(at, 6))
    if loose(path):
        path, stamp = str(path), stamp_of(path)
        seek, skip = into(path, stamp, 'v', at, whole_before(path, stamp, at) - 1)
        seek = seek and ['-noaccurate_seek', *seek]
    elif at < 0.2 and is_flv(path):
        seek, skip = [], at
    else:
        return ['-ss', f'{at:.{digits}f}'], ''
    if skip < 0:   # 画面比起点晚开始：前面拿它的第一帧垫上。空着的话，9.0.2 切出来开头没有画面，补帧会把后面的画面整个提前
        return seek, f'tpad=start_mode=clone:start_duration={-skip:.6f},' + ('' if length is None else f'trim=end={length:.6f},')
    until = '' if length is None else f':end={skip + length:.6f}'
    return seek, f'trim=start={max(0.0, skip - 0.001):.6f}{until},setpts=PTS-({skip:.6f})/TB,'


def is_flv(path):
    try:
        with open(path, 'rb') as f:
            return f.read(3) == b'FLV'
    except OSError:
        return False


def hear_from(path, at, length=None):
    """从第 at 秒起读声音（给了 length 就只读这么多秒）：(写在 -i 前面的参数, 接在滤镜最前面的一截)，出来第 0 秒就是 at。
    新版 ffmpeg（9.0.2 量过）跳过去以后，解出来的第一包声音是丢掉的（AAC 最多二十几毫秒），起点正好落在那一包里，读到的就从后面开始。
    所以早跳 1 秒再按样本截准；不到 1.2 秒的从头读，不写 -ss（连 -ss 0 都会丢）。多出来的 0.2 秒是给带 B 帧的 flv 留的：跳到离开头太近的地方，ffmpeg 会错跳到一两秒以后。
    1 秒在什么采样率下都是整数个样本，截出来和直接跳落在同一个样本上。ts、mpg 也早跳 1 秒，跳法见 into。"""
    at = max(0.0, round(at, 6))
    if loose(path):
        seek, skip = into(str(path), stamp_of(path), 'a', at, at - 1)
    else:
        seek, skip = (['-ss', f'{at - 1:.6f}'], 1.0) if at > 1.2 else ([], at)
    until = '' if length is None else f':end={skip + length:.6f}'
    return seek, f'atrim=start={max(0.0, skip):.6f}{until},asetpts=PTS-round({skip:.6f}*SR)'


HOLE = 1.0   # 声音的时刻一下跳过这么多秒，才算中间断过


def holes(path, env=None):
    """ts、mpg 里声音中间断过的地方：[(解出来的声音的第几秒, 空了几秒)]。声音解成一整串的时候，空着的那几秒不会自己出来，后面整截都早了，
    和画面、字幕对不上：用的人要照这个把空着的几秒补上。没断过的、别的格式、问不出来的回空的，读法和以前一字不差。
    时刻往回跳的不算空，ffmpeg 会接着前面往后放。"""
    if not loose(path):
        return []
    cmd = ['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'packet=pts_time,duration_time', '-of', 'csv=p=0', str(path)]
    try:
        out = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=HIDE, timeout=1800, env=env).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    found, heard, last = [], 0.0, None
    for row in out.decode('ascii', 'replace').splitlines():
        try:
            at, long = (float(x) for x in row.split(',')[:2])
        except ValueError:   # 没写时刻的那一包，长度也算不准：跟着前一包走
            continue
        if last is not None and at - last > HOLE:
            found.append((heard, at - last))
        heard, last = heard + long, at + long
    return found


EVEN = '滤镜 -vf fps=30,tpad=stop=-1:stop_mode=clone，另加 -shortest；片源没有声音的，只写 fps=30，不然停不下来'
BLANK = ('切出来没有画面，所以没交。片源在这几秒里可能本来就没有画面：打开片源看一眼，把起止点挪到有画面的地方再切。看着有画面的，先把片源转成固定每秒 30 帧的，再从那一份里切'
         f'（{EVEN}）')
FAR = ('没问出起点前面的完整画面在哪（文件可能坏了一截），只能从头读过去，起点太靠后，一次调用的时间里读不完。'
       '先用 ffmpeg 把片源原样换成 mp4（-c copy，不重新编码），再从新的那份切')


SOFT = '去水印', '消除'   # 带不上也照切、说一句的；别的（打码、自己写脚本声明了去掉的）带不上就不交


def left_out(work, text, why):
    """--without 写的是哪几件遮挡、为什么（和 post 的 --without 同一个写法）：回 [那几件的名字]，没写是空的。"""
    if not text.strip():
        if why.strip():
            raise Bad('--why 是配 --without 用的：不带哪几件遮挡，为什么。')
        return []
    if len(re.sub(r'[\W_]', '', why)) < 3:
        raise Bad('--without 是照原片切、不带打过的码，那里会露出来：要用 --why 写一句原因（比如用户说这一段不用遮）。')
    every = [*(m['name'] for m in masked._masks(work) if not m['auto']), *masked._unread(work)]
    if text.strip() == '全部':
        return every
    names = []
    for no in [x for x in re.split(r'[,，、\s]+', text.strip()) if x]:
        hit = [n for n in every if re.match(rf'{re.escape(no)}(_|$)', n)]
        if len(hit) != 1:
            raise Bad(f'--without {no}：没有这一件遮挡。写那件活的编号，比如 --without 001，几件一起写 --without 001,002，都不带写 全部。')
        names.append(hit[0])
    return names


def holding(work, long, roots, masks, skip, gone=()):
    """除了 skip 那几件都遮着、盖得满这几秒的，是哪一份成片：回 (文件, 从它的第几秒起, 里面带着哪几件)，没有回 None。
    挑法和 masked.dressed 一样，多一个 skip。gone 是用户说不用遮的，里面没有它们的排前面。"""
    at = roots[0]
    if any(masked._remade(work, r, m) for r in roots for m in masked._lost(work, r, masks, skip)):   # 对不上现在这份了的，别的成片里都没有它
        return None
    if not at['exact'] or not all(masked._hides(s) or s.get('auto') for s in (masked._spec(work, x) for x in (*at['chain'], *at['stale']))):
        return None
    keep = {x for r in roots for x in masked._covered(work, r['chain']) if masked._hides(masked._spec(work, x)) and masked._said(work, x) != '退回'}
    for m in sorted(masks, key=lambda m: (any(x in m['has'] for x in gone), masked._left(work, m) != m['name'], m['auto'], m['name'])):
        its, near = m['root'], float(m['spec']['range']['frame_dur']) * 1.5
        if not masked._plain(work, m) or not masked._same(work, at, its, sure=True) or its['lo'] > at['lo'] + 0.002 or its['hi'] < at['hi'] - near:
            continue
        film, on = f'{masked.HOME}/{m["name"]}/成片.mp4', max(0.0, at['lo'] - its['lo'])
        got = masked._roots(work, film, on, on + long)
        have = {x for r in got for x in masked._covered(work, r['chain'])}
        if not any(masked._lost(work, r, masks, skip) for r in got) and keep <= have:
            return film, on, have
    return None


def in_turn(rel, names):
    """把 names 这几件从头到尾重新遮进同一份画面，命令怎么写。照做一次就成：前一张脸遮掉以后，软件再认就少一张，左右、第几个都对不上了。"""
    if len(names) < 2:
        return f'先拿 {rel} 照原来的位置从头到尾重新遮一遍，不写 --from、--to，加上 --redo {names[0].split("_")[0]}，再切。'
    return (f'先拿 {rel} 从头到尾把这几处遮进同一份画面，一件接一件做，后一件拿前一件的 成片.mp4 当素材，都不写 --from、--to，各自加上 --redo 和旧的编号，再切。'
            '其中用 --face 遮脸的：画面里的人都要遮，就只写一条 --face 全部，--redo 写上遮脸的那几件（几件用逗号隔开）；'
            '还有人不用遮，每一件都写 --face --box 框住那个人、--at 写他脸看得清的那一秒，不写左、右、第几个，前一张脸遮掉以后就数不对了。')


def way_out(work, r, roots, masks, names, said):
    """names 这几件带不上：怎么做就带得上。照做一定走得通。"""
    more = said.partition('要遮着：')[2].removesuffix('用户说不用遮，才照这样用。')
    if not more.startswith('先照着要切的起止'):   # 素材是另外做出来的、码接着的是以前那一份：先重做哪一件，masked.py 说得准
        return more
    mine, at, long = [m for m in masks if m['name'] in names], roots[0], r['end'] - r['start']
    for m in mine:   # 有一件的成片里都遮着，只是它上面还做过防抖这类，或者换过声音：直接从它那里切
        its, on = m['root'], at['lo'] - m['root']['lo']
        if set(names) <= m['has'] and at['exact'] and its['exact'] and masked._same(work, at, its, sure=True) and on > -0.002 and its['hi'] > at['hi'] - 0.002:
            under = [x for x in its['chain'] if x not in m['has'] or not masked._hides(masked._spec(work, x))]
            return (f'片源改写 {masked.HOME}/{m["name"]}/成片.mp4，从 {fmt(max(0.0, on))} 秒切到 {fmt(max(0.0, on) + long)} 秒，就是同样这几秒'
                    + (f'（画面也带着 {"、".join(under)}）' if under else '') + '。')
    odd = [m['name'] for m in mine if not masked._plain(work, m)]
    return (in_turn(r['rel'], names)
            + (f'{"、".join(odd)} 是在做过别的后期的画面上打的，--redo 用不上、软件说没算重做它的，就请用户在后期页把它点退回，再切。' if odd else ''))


def along(work, r, without=(), still=False):
    """要切的这几秒打过码、去过水印的，遮好的画面跟着切进去。回 None（没遮过），或者
    dict(names 带着哪几件, stop 码带不上、不能切时要说的话, said 照切、可是去水印这类没带上时要说的话, bared 写过原因不带的是哪几件,
    film 整段换成哪份遮好的成片, at 从它的第几秒起, layers 只遮了其中几秒的、一层层铺上去, pieces 记来历用的几截)。without 是用户说不用遮的那几件。
    still：只抽这一帧。"""
    long = r['end'] - r['start']
    issue = masked.selected_problem(work, r['rel'], r['start'], long)
    if issue:
        return dict(names=[], stop=issue, film='', layers=[])
    film, at, names, said = masked.dressed(work, r['rel'], r['start'], long, '切')
    masks = masked._masks(work)
    roots = masked._roots(work, r['rel'], r['start'], r['start'] + long) if masks else []
    half = masked._thin(work, roots, masks, without)
    if not names and not half:
        return None
    way = dict(names=names, stop='', said='', bared=[], film='', at=0.0, layers=[], pieces=[dict(file=r['rel'], at=0, long=long, speed=1, **{'from': r['start']})])

    def whole(film, at, said='', **more):
        said = way['said'] + said
        have = {x for y in masked._roots(work, film, at, at + long) for x in masked._covered(work, y['chain'])}
        still = [x for x in without if x in have]
        top = film.split('/')[-2]
        if still:   # 说了不带，可是上面那件是接着它做的
            said += f'写了不带的 {"、".join(still)} 还遮着：{top} 里面就有它。不要它，就直接拿 {r["rel"]} 把 {top} 重做一次，加上 --redo {top.split("_")[0]}，再切。'
        return dict(way, film=film, at=at, said=said, pieces=[dict(file=film, at=0, long=long, speed=1, **{'from': at})], **more)
    if half:
        words = '、'.join(f'{x}（{k}）' for x, k in half.items())
        nos = [x.split('_')[0] for x in half]
        fix = f'{words} 当时没做满，这几秒里有一截没做出来，遮住的会露着。先照原来的要求把{"它们各自" if len(nos) > 1 else "它"}从头到尾重做一次，加上 {"、".join("--redo " + x for x in nos)}，再切。'
        if any(k not in SOFT for k in half.values()):
            return dict(way, stop=fix + f'所以没交。用户说这一段不用遮，才加上 --without {",".join(nos)} --why 原因，照原片切。')
        way = dict(way, said=fix)   # 只是去水印这类的：照切，说一句
        if not names:
            return way
    gone = list(dict.fromkeys(m['name'] for x in roots for m in masked._lost(work, x, masks) if m['name'] in without))
    lost = {m['name']: m['kind'] for x in roots for m in masked._lost(work, x, masks, without)}   # 先去掉不带的再算：不带的那件是接着别的码做的，底下那件还是要带
    if film != r['rel'] and not gone:
        return whole(film, at)
    layers, whose = ([], []) if gone else masked.laid(work, r['rel'], r['start'], long)
    if still and layers:   # 不到一帧半的，laid 随便挑一件（给两段码的接缝用的）；只抽一帧时，挑中的那件里要一件不少
        on = max(0.0, -layers[0]['起'])
        have = {x for y in masked._roots(work, layers[0]['file'], on, on + long) for x in masked._covered(work, y['chain'])}
        layers = layers[:1] if set(lost) <= have else []
    if layers:
        pieces, t = [], 0.0
        for x in layers:
            a, b = min(long, max(t, x['a'])), min(long, x['b'])
            if a > t:
                pieces.append(dict(file=r['rel'], at=t, long=a - t, speed=1, **{'from': r['start'] + t}))
            if b > a:
                pieces.append(dict(file=x['file'], at=a, long=b - a, speed=1, **{'from': max(0.0, a - x['起'])}))
            t = max(t, b)
        if t < long:
            pieces.append(dict(file=r['rel'], at=t, long=long - t, speed=1, **{'from': r['start'] + t}))
        return dict(way, names=whose or names, layers=layers, pieces=pieces)
    words = lambda xs: '、'.join(f'{x}（{lost[x]}）' for x in xs)   # noqa: E731
    soft = [x for x in lost if lost[x] in SOFT]
    hard = [x for x in lost if x not in soft]

    def tell(xs):
        xs = [x for x in xs if x not in half]   # 没做满的，上面说过了
        return f'这几秒做过 {words(xs)}，没能带上，去掉的东西还在画面里。要去掉：{way_out(work, r, roots, masks, xs, said)}' if xs else ''
    for skip in ((gone, [*gone, *soft]) if soft else (gone,)):   # 都带上；不行就只带码，水印说一句
        need = [x for x in lost if x not in skip]
        got = holding(work, long, roots, masks, skip, gone) if need else None
        if got:
            told = {m['name']: masked._left(work, m) for m in masks if m['name'] in need}   # 检查没过的、里面留着退回了的那处的，照实说
            return whole(*got[:2], names=[told.get(x, x) for x in need], bared=[x for x in gone if x not in got[2]], said=tell([x for x in soft if x not in got[2]]))
        if not need:
            return dict(way, names=[], bared=gone, said=way['said'] + tell(soft))
    no = ','.join(x.split('_')[0] for x in hard)
    return dict(way, stop=f'这几秒做过 {words(hard)}，{"没有一份画面里都遮着" if len(hard) > 1 else "带不过来"}，切出来遮住的会露着，所以没交。要遮着：{way_out(work, r, roots, masks, hard, said)}'
                          f'用户说这一段不用遮，才加上 --without {no} --why 原因，照原片切。')


def seeable(ffprobe, path):
    """切出来的这份里真有画面，放得出来的。只有声音的、读不出来的，都不算切好。"""
    try:
        got = subprocess.run([ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'packet=pts_time,flags', '-read_intervals', '%+#30', '-of', 'csv=p=0', str(path)], capture_output=True, timeout=60, creationflags=HIDE)
        return got.returncode == 0 and any(x[:1].isdigit() and 'D' not in x for x in got.stdout.decode('utf-8', 'replace').split())
    except (OSError, subprocess.SubprocessError):
        return False


def moments(ffprobe, path, *spans):
    """片源在这几段（从文件开头数的秒）附近每一帧的时刻，排好序，也从文件开头数，和 -ss 一样。只读包头。读不出回空的。
    每一段的开头那一刻放着的那一帧也在里面，它停住再久也往前找到：不然起点落在停住的画面里的，会当成那里还没有画面，拿停完以后的那一帧顶上。"""
    ask = lambda *x: json.loads(subprocess.run([ffprobe, '-v', 'error', '-of', 'json', *x, str(path)], capture_output=True, timeout=60, creationflags=HIDE).stdout.decode('utf-8', 'replace') or '{}')   # noqa: E731
    ends = [b for a, b in spans if a <= 0.5]   # 从头读的并成一截：分两截读，中间会漏掉一帧
    spans = ([(0, max(ends))] if ends else []) + [(a, b) for a, b in spans if a > 0.5]

    def read(a, b, far, whole=False):   # 包照解码的次序排，不照时刻排：读到第一个晚过止点的就停，画面停住过、一秒没几帧的，排在它后面的几帧就漏了
        got = ask('-select_streams', 'v:0', '-show_entries', 'packet=pts_time,dts_time', '-read_intervals', (f'{a - 0.5 + begin:.3f}' if a > 0 else '') + '%' + ('999999' if whole else f'{max(0.0, b) + far + begin:.3f}')).get('packets') or []
        done = [float(p['dts_time']) - begin for p in got if p.get('dts_time') not in (None, 'N/A')]
        return got if whole or far > 1000 or got and not done or done and max(done) >= b else read(a, b, 8 * far, ending <= b + far)   # 照写着的片长已经读过片尾的，一直读到底就完。止点一定写上：空着的话，ffprobe 有的时候随便在哪里就停了，也不报错
    try:
        film = ask('-show_entries', 'format=start_time,duration')['format']
        begin, ending = float(film.get('start_time') or 0), float(film.get('duration') or 0) or math.inf
        shown = lambda rows: {round(float(p['pts_time']) - begin, 6) for p in rows if p.get('pts_time') not in (None, 'N/A')}   # noqa: E731
        got = set()
        for a, b in spans:
            mine = shown(read(a, b, 0.5))
            for back in (10, 100, 1000, math.inf):   # 停完以后的头一帧常常是完整帧，它的解码时间写在停住以前，跳过来就从它读起，前面的一帧都没有
                if a <= 0.5 or not mine or min(mine) <= a:
                    break
                mine |= shown(read(max(0, a - back), a, 0.5))
                if back >= a:
                    break
            got |= mine
        return sorted(t for t in got if t > -0.0005 and (any(a <= t <= b for a, b in spans) or not any(t > b for _, b in spans)))   # ts 跳到中间，头一两帧也会读漏：两头都多读半秒，末尾的再截掉
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return []


def near(work, rel, a, b, step):
    """这几秒，连同头尾各三帧，有哪几件码要管、它自己又没带着的。没有的一律照原来的切，一帧不差。"""
    masks = masked._masks(work)
    return list(dict.fromkeys(m['name'] for x in (masked._roots(work, rel, max(0.0, a - 3 * step), b + 3 * step) if masks else []) for m in masked._lost(work, x, masks)))


def ms(t):
    """往前取到毫秒：从这里起正好是这一帧，到这里止正好不带这一帧。"""
    return math.floor(t * 1000 + 1e-6) / 1000


def seen(ffprobe, work, r, t, step):
    """在片源第 t 秒抽一张，抽到的是哪一帧：(这一帧的时刻, 下一帧的时刻)。没有码挨着的、读不出的，照 t 起一帧长算。"""
    try:
        for far in (1, 30, 900) if near(work, r['rel'], t, t + 900, step) else ():   # 点在停住不动的画面里，抽到的是后面那一帧，可能隔着很久
            times = moments(ffprobe, r['abs'], (t - 3, t + far + 2 * step))
            k = bisect.bisect_left(times, round(t, 3) - 1e-5)
            if 0 <= k < len(times):
                return ms(times[k]), ms(times[k + 1]) - 0.002 if k + 1 < len(times) and times[k + 1] - times[k] <= 1.5 * step else times[k] + step
    except masked.BROKEN:   # 读不出来的，下面 along 会说
        pass
    return t, t + step


QUICK = 1 / 24   # 一秒没几帧的录屏，平均一帧就很长，停没停住照平常片子的一帧算


def beyond(ffprobe, work, r, step):
    """起点落在停住的画面里、停住的那一帧到后面那一帧之间有没有码要管：照秒切的话，开头放出来的是后面那一帧，可能隔着很久，只看头尾三帧看不到。"""
    if not near(work, r['rel'], r['start'] - 900, r['end'] + 900, step):
        return False
    times = moments(ffprobe, r['abs'], (r['start'] - 3, r['start'] + 30))
    k = bisect.bisect_left(times, round(r['start'], 3) - 1e-5)
    if not k or k < len(times) and times[k] - r['start'] <= 1.05 * min(step, QUICK):
        return False
    return bool(near(work, r['rel'], times[k - 1], times[k] if k < len(times) else r['start'] + 900, step))


def paused(ffprobe, r, info, step):
    """没有码挨着的一段，头或尾落在停住的画面里（一秒一帧的录屏、停过一会儿的录屏、画面先完声音还在的）：屏上放的是停住的那一帧，从它读起，也一直放到止点。
    照秒切的话，两帧之间没有画面：9 版的 ffmpeg 切出来只有声音，或者开头空着；旧版拿后面那一帧顶上，提前放出来；末尾的画面比声音短一截。平常帧率的片子原样不动。"""
    a, b, full = r['start'], r['end'], info.get('full', 0.0)
    if b <= full:
        return r
    times = moments(ffprobe, r['abs'], (a - 3, a + 1.5 * QUICK), (max(a, b - 3), b + 1.5 * QUICK))
    k = bisect.bisect_left(times, round(a, 3) - 1e-5)
    if k and (k == len(times) or times[k] - a > 1.5 * QUICK):
        return dict(r, start=ms(times[k - 1]), open=a, fps=1 / step, uneven=True)
    if not k and not (times and times[0] - a <= 1.5 * QUICK):   # 起点那里片源还没有画面
        return r
    last = max((t for t in times if max(a, b - 3) <= t < b - 0.001), default=a)
    if last <= full or b - last <= 0.25 or not (step > 1 / 20 or any(t >= b - 0.001 for t in moments(ffprobe, r['abs'], (max(a, b - 3), b + 30)))):   # 平常帧率、画面本来就先完了的，照旧。文件里写的画面长度也有写短了的：过了那里还有帧的，不照它算
        return r
    return dict(r, fps=1 / step, uneven=True)


def lead(cut):
    """这一段开头要跳过几秒：起点落在停住的画面里的，从停住的那一帧读起，读到起点才算新片子的第 0 秒。平常是 0。"""
    return cut.get('open', cut['start']) - cut['start']


def later(pieces, gone):
    """来历里的几截，去掉开头跳过的那 gone 秒。"""
    return [dict(p, at=max(0.0, p['at'] - gone), long=p['long'] - max(0.0, gone - p['at']), **{'from': p['from'] + max(0.0, gone - p['at']) * p['speed']}) for p in pieces if p['at'] + p['long'] > gone + 1e-6]


def seams(way):
    """前后接着打的两件，接头那一帧只遮了一件的：[(片段第几秒, 没遮的是哪几件)]。"""
    return [(t, names) for x in (way or {}).get('layers') or [] for t, names in x.get('缺') or []]


def fitted(ffprobe, work, r, info, without):
    """这一段真的切进来的是哪几帧，每一帧该遮的遮不遮得上。回 (照着切的那一行, along 的那份, 收了头尾时要说的话)。
    起止写的是秒，常常落在一帧的中间，切镜头的秒数又是四舍五入过的：只按秒算，头尾会多带进一两帧别的镜头，那里的码沾不到半帧就当没有，脸露着也不说。
    所以有码挨着的，先读出头尾那几帧真正的时刻，起止挪到整帧上再认码。头尾一两帧里多出来一件、和别的码凑不到一份画面里的，把那一两帧收掉；收不了的才不切，说清起止写到多少就切得出来。"""
    step = 1 / (info.get('fps') or 25)
    issue = masked.selected_problem(work, r['rel'], r['start'], r['end'] - r['start'])
    if issue:
        return r, dict(names=[], stop=issue, film='', layers=[]), ''
    reach, brief = 4 * step + 1, min(step, QUICK)
    if not near(work, r['rel'], r['start'], r['end'], step) and not beyond(ffprobe, work, r, step):
        way = along(work, r, without)
        return (r if way else paused(ffprobe, r, info, step)), way, ''
    times = moments(ffprobe, r['abs'], (r['start'] - 3, r['start'] + reach), (max(r['start'], r['end'] - reach - 3), r['end'] + reach))
    first, last = bisect.bisect_left(times, round(r['start'], 3) - 1e-5), bisect.bisect_left(times, r['end'] - 0.001) - 1
    if first < len(times) and times[first] > r['start'] + reach:   # 开头停住了很久：把停到哪一刻读全
        times = sorted({*times, *moments(ffprobe, r['abs'], (r['start'], times[first]))})
        first, last = bisect.bisect_left(times, round(r['start'], 3) - 1e-5), bisect.bisect_left(times, r['end'] - 0.001) - 1
    if held := bool(first and (first == len(times) or times[first] - r['start'] > 1.05 * brief)):   # 起点落在停住的画面里：屏上放的是停住的那一帧，从它算起，它要不要遮也照它认
        first -= 1
    if not times or first > last:
        way = along(work, r, without)
        return r, way, '' if way and way['stop'] else f'{r["name"]} 开头和末尾的帧读不出来，那里的码遮没遮住没核，发之前看一眼。'
    follow = lambda k: times[k + 1] if k + 1 < len(times) else times[k] + step   # noqa: E731
    gaps = [q - p for lo, hi in ((r['start'] - 3, r['start'] + reach), (max(r['start'], r['end'] - reach - 3), r['end'] + reach)) for w in [[x for x in times if lo <= x <= hi]] for p, q in zip(w, w[1:])]
    uneven = any(abs(x - step) > 0.1 * step + 0.0011 for x in gaps)   # 头尾这一带帧隔得不匀：画面停住的、掉帧的

    def part(h, t):   # 开头收 h 帧、末尾收 t 帧。画面停住不动的（隔很久才有下一帧）、一直切到片尾的，起止照原来写的；可是止点不越过下一帧，没数进来的就真的切不进来
        a, b = first + h, last - t
        begin = ms(times[a]) if h or held or times[a] - r['start'] <= 1.05 * brief else r['start']
        till = ms(times[b + 1]) if b + 1 < len(times) and (t or times[b + 1] - times[b] <= 1.5 * brief or r['end'] > ms(times[b + 1]) - 0.002) else 0
        # till：说给人听的止点。open：新片子的第 0 秒是片源第几秒，只有起点落在停住的画面里才比 start 晚，start 是停住的那一帧自己的时刻
        return dict(r, start=begin, end=till - 0.002 if till else r['end'], till=till or r['end'], open=r['start'] if held and not h else begin, fps=1 / step, uneven=uneven)

    grain = max((float(m['spec']['range']['frame_dur']) for m in masked._masks(work) if m['name'] in near(work, r['rel'], r['start'], r['end'], step)), default=0.0)

    def look(one):   # 认码的时候，末尾那一帧当成放满一帧：止点只碰到一丁点的也看得见，要遮
        b = bisect.bisect_left(times, one['end'] - 0.0005) - 1
        till = min(max(one['end'], times[b] + max(brief, 0.6 * grain)), times[b + 1] - 0.002 if b + 1 < len(times) else 1e9)
        way, long = along(work, dict(one, end=max(one['end'], till)), without), one['end'] - one['start']
        if (gone := lead(one)) > 0 and way:   # 停住的那一帧，码在起点以前就完了的：这一段放着它的时候不用遮，别把遮好的那一帧一直垫过来
            used = along(work, dict(one, start=one['open'], end=max(one['end'], till)), without)
            if not used:
                return None
            if not used['stop'] and way['layers']:
                way = dict(way, names=used['names'], layers=[x for x in way['layers'] if x['b'] > gone + step / 2])
        return way and dict(way, pieces=[dict(p, long=min(p['long'], long - p['at'])) for p in way['pieces'] if p['at'] < long])

    def edge(one, way):   # 接头那一帧在头两帧、末两帧里
        return any(t < 1.75 * step or t > one['end'] - one['start'] - 2.25 * step for t, _ in seams(way))

    def need(k, lo=0.0, hi=1e9):   # 第 k 帧要遮哪几件。给了 lo、hi 的，只看它在这几秒里放着的那一截
        masks = masked._masks(work)
        return {m['name'] for x in masked._roots(work, r['rel'], max(times[k], lo), min(follow(k) - 0.001, hi)) for m in masked._lost(work, x, masks, without)}

    def sure(one):   # 切好以后拿来核的：开头四帧、末尾十几帧各是片源哪一刻的，这一段放着它的那几秒里要不要遮（停住很久的一帧，码可能在它停着的时候才开始，这一段还没放到那里）；挨着的是哪几件
        a, b = bisect.bisect_left(times, one['start'] - 0.0005), bisect.bisect_left(times, one['end'] - 0.0005) - 1
        till = max(one['end'], times[b] + max(brief, 0.6 * grain)) if b >= 0 else one['end']   # 末尾那一帧和 look 一样当成放满一帧
        until = {}
        for m in masked._masks(work):
            rng = m['spec']['range']   # 用户说遮到哪一秒：成片的格子会多盖出去不到一帧，那一帧遮没遮都对
            until[m['name']] = m['root']['lo'] + float(rng['asked'][1]) - float(rng['first']) if isinstance(rng.get('asked'), list) and len(rng['asked']) == 2 else 1e9
        hard = {m['name'] for m in masked._masks(work) if m['kind'] not in SOFT}
        return dict(one, real=[(times[k], any(times[k] < until[x] - 0.0005 for x in need(k, one['open'], till) & hard)) for k in sorted({*range(a, min(a + 4, b + 1)), *range(max(a, b - 11), b + 1)})], close=near(work, r['rel'], r['start'], r['end'], step))
    whole = part(0, 0)
    way = look(whole)
    if not (way and way['stop']) and not edge(whole, way):
        return sure(whole), way, ''
    for h, t in sorted(((h, t) for h in range(3) for t in range(3) if h + t and first + h <= last - t), key=lambda x: (sum(x), x)):
        head, tail = need(first + h - 1) - need(first + h) if h else set(), need(last - t + 1) - need(last - t) if t else set()
        if h and not head or t and not tail:   # 收掉的那几帧要正好是另外一截：里面多要遮一件，留下的头一帧不用
            continue
        if h and times[first + h] - r['start'] > 0.21 or t and r['end'] - times[last - t + 1] > 0.21:   # 那一两帧停了很久，收掉就短一大截：不替用户收，下面说清写到多少
            continue
        one = part(h, t)
        got = look(one)
        if not (got and got['stop']) and not edge(one, got):
            where = '、'.join(x for x in (f'开头收掉了 {h} 帧' if h else '', f'末尾收掉了 {t} 帧' if t else '') if x)
            return sure(one), got, (f'{r["name"]} {where}：那里已经是 {"、".join(sorted(head | tail))} 要遮的画面，和这一段的码凑不到同一份画面里，会露出来，所以没切进来，声音也跟着短了。'
                              f'现在是片源的 {one["open"]:.3f} 到 {one["till"]:.3f} 秒。')
    return whole, dict(way, stop=way['stop'] + shorter(work, whole, without, step)) if way['stop'] else way, ''


def shorter(work, r, without, step):
    """切不了的这一段，起止改到哪里就切得出来：码从中间才开始的，止点写到它开始的地方；码到中间就完了的，起点写到它完的地方。"""
    masks = masked._masks(work)
    top = masked._roots(work, r['rel'], r['start'], r['end'])[0]
    marks = [m['root'] for m in masked._lost(work, top, masks, without)] if top['exact'] else []
    ends = sorted({ms(r['start'] + x['lo'] - top['lo']) for x in marks if x['lo'] > top['lo'] + step / 2}, reverse=True)
    begins = sorted({ms(r['start'] + x['hi'] - top['lo']) for x in marks if x['hi'] < top['hi'] - step / 2})

    def fits(a, b):
        got = along(work, dict(r, start=a, end=b - 0.002), without) if b - a >= 0.1 else dict(stop='太短')
        return not (got and got['stop'])
    end, begin = next((x for x in ends[:4] if fits(r['start'], x)), None), next((x for x in begins[:4] if fits(x, r['end'])), None)
    said = [f'只要前面那一截的，止点写到 {end:.3f} 秒' if end else '', f'只要后面那一截的，起点从 {begin:.3f} 秒写起' if begin else '']
    return f'{"；".join(x for x in said if x)}，就切得出来。' if end or begin else ''


def pictures(work, r, way, vf):
    """这一段的画面从哪来：(ffmpeg 的输入参数, 画面怎么接的参数)。声音一直用片源自己的，由 encode 另开一个输入来读。"""
    seek, begin = see_from(r['abs'], round(r['start'], 3))
    under, skip = ['-dts_delta_threshold', '1000000', *seek, '-i', str(r['abs'])], lead(r)   # 底下那一路怎么读只写在这里，过了 begin 它的第 0 秒就是 start；铺上去的都照这个算
    if skip > 0 or r.get('uneven'):   # 帧隔得不匀的，自己排每一格放哪一帧，都不早于它自己的时刻：交给 ffmpeg 照平均帧率四舍五入，止点外面那一帧会挤进来。停住的那一帧一直放到后面那一帧来，早于起点的几帧里只留最后一帧，垫到第 0 秒
        ahead = min(0.001, max(0.0, way['at'])) if way and way['film'] else 0   # 换成遮好的那份时早读的那一毫秒也扣掉：不扣的话，每一格都晚一帧，最后一帧挤到止点外面
        vf = f'setpts=PTS-{skip + 0.0011 + ahead:.6f}/TB,tpad=stop=-1:stop_mode=clone,fps=fps={max(30, r["fps"]):.6f}:start_time=0:round=up,{vf}'
    if way and way['film']:   # 整段换成遮好的那份：往前让一毫秒，正落在起点上的那一帧不会因为四舍五入被跳过去
        return ['-ss', f'{max(0.0, way["at"] - 0.001):.6f}', '-i', str(work / way['film'])], ['-map', '0:v:0', '-vf', vf]
    if not way or not way['layers']:
        return under, ['-map', '0:v:0', '-vf', begin + vf]
    inputs = list(under)
    graph, last = ([f'[0:v:0]{begin}null[base]'], 'base') if begin else ([], '0:v:0')   # 底下那一路先截准，再往上铺
    for k, x in enumerate(way['layers'], 1):
        begin = max(0.0, -x['at'] - 1)
        inputs += ['-ss', f'{begin:.6f}', '-i', str(work / x['file'])]
        # 从哪一帧到哪一帧露出来，在铺上去的这一份自己身上判（不到的几帧全透明）：写在 overlay 的 enable 上，两路的帧谁后到就按谁的时间算，会差一帧
        graph += [f"[{k}:v:0]tpad=stop=1:stop_mode=clone,setpts=PTS+({x['at'] + begin:.6f})/TB,format=yuva420p|yuva422p|yuva444p|yuva420p10|yuva422p10|yuva444p10,"
                  f"lutyuv=a=0:enable='lt(t,{x['从'] - 0.001:.6f})+gte(t,{x['到'] - 0.001:.6f})'[m{k}]", f'[{last}][m{k}]overlay=format=auto[v{k}]']
        last = f'v{k}'
    return inputs, ['-filter_complex', ';'.join([*graph, f'[{last}]{vf}[out]']), '-map', '[out]']


SEEN = 640, 360   # 核对画面时，两边都缩到这么大来比


def astray(ffmpeg, ffprobe, work, r, way, dst, timeout):
    """只换了其中几秒的这一段，切好以后抽几帧核一遍：码盖着的，和遮好的那份成片是不是同一个画面；没盖着的，和片源那一刻是不是同一个画面。
    都对得上回空的，对不上、读不出回为什么。自己不带码、紧挨着码的段也这样核：跳早了，切进来的就是码底下的画面。底下那一路跳错了地方，盖着的可能没盖上，没盖着的可能放出了码底下的画面，不能说已经带上了。
    片源那一刻的画面照文件里自己的时刻认（-copyts），提早 12 秒读起，和切的时候怎么跳没有关系；完整帧隔得更远的 ts 会读不到，对不上时提早 60 秒再看一次。"""
    if gone := lead(r):
        r, way = dict(r, start=r['open']), dict(way, layers=[dict(x, **{k: x[k] - gone for k in ('a', 'b', '从', '起')}) for x in way['layers']])
    end, long = time.monotonic() + timeout, r['end'] - r['start']

    def look(path, chain, want, *seek):
        cmd = [ffmpeg, '-hide_banner', '-nostdin', '-v', 'error', *seek, '-i', str(path), '-map', '0:v:0', '-vf',
               f"{chain}select='{'+'.join(f'eq(n,{k})' for k in want)}',scale={SEEN[0]}:{SEEN[1]}:flags=area,format=gray", '-fps_mode', 'passthrough', '-frames:v', str(len(want)), '-f', 'rawvideo', '-']
        raw, size = subprocess.run(cmd, capture_output=True, timeout=max(5, end - time.monotonic()), creationflags=HIDE).stdout, SEEN[0] * SEEN[1]
        return {k: raw[i * size:(i + 1) * size] for i, k in enumerate(want) if len(raw) >= (i + 1) * size}

    def rows(a, b, fps):
        """这几秒里抽哪几帧：(帧号, 是不是只有两三帧)。头尾各让一帧；只有两三帧的，挨着的几帧里有一帧对得上就行。"""
        first, last = math.ceil(a * fps) + 1, math.floor(b * fps) - 2
        if last - first >= 2:
            return sorted({round(first + (last - first) * k / 4) for k in range(5)}), False
        first = max(0, round((a + b) / 2 * fps - 0.5) - 1)
        return [first, first + 1, first + 2], True

    def ends(begin):
        """头两帧、末两帧，是不是这一段该有的那几帧里的：该遮的照遮好的那份认，不用遮的照片源那一刻认。多出来一帧、换成了别的帧、出片时挤进来的、该遮没遮的，都对不上。"""
        clock = moments(ffprobe, dst, (0, long + 1))
        want = sorted({k for k in (0, 1, len(clock) - 2, len(clock) - 1) if 0 <= k < len(clock)})
        mine, pics = look(dst, '', want), {}
        film = [(way['film'], way['at'] + gone, 0, long)] if way.get('film') else [(x['file'], -x['起'], x['a'], x['b']) for x in way['layers']]
        for name, at, a, b in film:
            rate = probe(ffprobe, work / name)['fps']
            keys = {t: [k for k in (round((t - r['start'] + at) * rate) + d for d in (0, -1, 1)) if k >= 0] for t, _ in r['real'] if a - 0.5 / rate <= t - r['start'] < b + 0.5 / rate or way.get('film')}
            every, got = sorted({k for ks in keys.values() for k in ks}), {}
            for some in ([k for k in every if k < every[0] + 90], [k for k in every if k >= every[0] + 90]) if every else ():   # 头一堆、尾一堆，各从自己那里读起
                if some:
                    got.update({k + some[0]: pic for k, pic in look(work / name, '', [k - some[0] for k in some], '-ss', f'{max(0.0, (some[0] - 0.4) / rate):.6f}').items()})
            for t, ks in keys.items():
                pics.setdefault(t, []).extend(got[k] for k in ks if k in got)
        bare = [t for t, dress in r['real'] if not dress and not way.get('film')]
        for some in ([t for t in bare if t < r['start'] + 1], [t for t in bare if t >= r['start'] + 1]):
            for early in (12, 60):
                got = look(r['abs'], f"select='{'+'.join(f'between(t,{begin + t - 0.0007:.6f},{begin + t + 0.0007:.6f})' for t in some)}',", range(len(some)), '-copyts', *(['-ss', f'{some[0] - early:.3f}'] if some[0] > early else [])) if some else {}
                if len(got) == len(some):
                    break
            for k, pic in got.items() if len(got) == len(some) else ():
                pics.setdefault(some[k], []).append(pic)
        if not clock or len(mine) < len(want) or not pics:
            return '切好的画面读不出来，核不了'
        for k in want:
            if all(other(mine[k], pic) for t in sorted(pics, key=lambda t: abs(t - r['start'] - clock[k])) for pic in pics[t]):
                return f'切出来{"开头" if k < 2 else "末尾"}那一两帧和这一段该有的画面对不上'
        return ''
    try:
        fps = probe(ffprobe, work / way['layers'][0]['file'] if way['layers'] else r['abs'])['fps']
        if r.get('uneven') and not way['layers']:
            fps = max(30, r['fps'])
        begin = float(subprocess.run([ffprobe, '-v', 'error', '-show_entries', 'format=start_time', '-of', 'csv=p=0', str(r['abs'])], capture_output=True, timeout=30, creationflags=HIDE).stdout.decode().strip())
        if r.get('real') and (why := ends(begin)):
            return why
        if way.get('film'):   # 整段都是遮好的那份，中间没有接头
            return ''
        parts, t = [], 0.0
        for x in sorted(way['layers'], key=lambda x: x['a']):
            a, b = max(0.0, x['a']), min(long, x['b'])
            parts += [(t, a, None)] if a - t > 1.5 / fps else []
            early = x['a'] - x['从']   # 铺的时候整份往前挪了多少：平常半帧，开头垫过一帧的差不多一整帧
            tail = b - (round(r['start'], 3) - r['start']) - (early if early > 0.75 / fps else 0)
            if b - a > (1.5 / fps if r.get('real') else 0) and (a > 0 or tail > 1 / fps - 0.0001):   # 开头只沾着码最后一帧的一截：那一帧在刀口前面就开始了，切出来的里面没有它，不拿来核
                parts.append((a, b, x))
            t = max(t, b)
        parts += [(t, long, None)] if long - t > 1.5 / fps else []
        if not parts:
            return ''
        jobs = [(*rows(a, b, fps), x, a, b) for a, b, x in parts]
        mine = look(dst, f'fps={fps:.6f}:start_time=0,', sorted({j for js, *_ in jobs for j in js}))
        plain = sorted({max(0, j + d) for js, _, x, *_ in jobs if not x for j in js for d in (-1, 0, 1)})

        def there(early):
            return look(r['abs'], f"setpts=PTS-({begin + r['start'] + (0.0011 if r.get('uneven') else 0):.6f})/TB,fps={fps:.6f}:start_time=0{':round=up' if r.get('uneven') else ''},", plain, '-copyts', *(['-ss', f'{r["start"] - early:.3f}'] if r['start'] > early else []))
        base = there(12) if plain else {}
        for js, tight, x, a, b in jobs:
            near = {j: [k for k in ((round(j - x['起'] * fps) if x else j) + d for d in (0, -1, 1)) if k >= 0] for j in js}
            his = look(work / x['file'], '', sorted({k for ks in near.values() for k in ks})) if x else base
            seen = [j for j in js if j in mine and any(k in his for k in near[j])]
            bad = [j for j in seen if all(other(mine[j], his[k]) for k in near[j] if k in his)]
            if bad and not x and r['start'] > 12:
                his = base = there(60)
                bad = [j for j in seen if all(other(mine[j], his[k]) for k in near[j] if k in his)]
            if not seen:
                clock = moments(ffprobe, r['abs'], (r['start'] + a - 3, r['start'] + b))
                if clock and not any(r['start'] + a - 0.002 <= k < r['start'] + b for k in clock):   # 片源自己在这几秒里停着，没有新的一帧，没有东西可核
                    continue
                return '切好的画面读不出来，核不了'
            if len(bad) == len(seen) if tight else bad:
                return f'切出来第 {bad[0] / fps:.1f} 秒的画面和{"遮好的那份" if x else "片源那一刻"}对不上'
    except (OSError, ValueError, TypeError, LookupError, subprocess.SubprocessError):
        return '切好的画面读不出来，核不了'
    return ''


def other(a, b):
    """两张缩小的灰度图是不是两个画面。门槛跟着片子走：暗的、灰蒙蒙的，看得清的东西本来就只差几级，放低；颗粒重的，同一个画面也处处差一点（看四分之三的点差多少），抬高。真片子各种压法、颗粒、暗的量过，不误报。"""
    wide = max(x[len(x) * 99 // 100] - x[len(x) // 100] for x in (sorted(a), sorted(b)))
    apart = sorted(map(abs, map(operator.sub, a, b)))
    far = max(7, min(40, wide // 5), min(60, 4 * apart[len(apart) * 3 // 4] + 1))
    return len(apart) - bisect.bisect_right(apart, far) > len(apart) // (1000 if far >= 30 else 500)


def encode(ffmpeg, r, info, out, height, mute, order, timeout, work=None, way=None, ffprobe=''):
    """切一段。回 (用的编码器, 报错)。显卡编码挨个试，解码先让 ffmpeg 自己挑硬件，不行再不用。"""
    tmp = out.with_name(out.stem + '.切片中' + out.suffix)
    base = [ffmpeg, '-hide_banner', '-nostdin', '-v', 'error']
    first = round(r['start'] + lead(r), 3)   # 新片子的第 0 秒：起点落在停住的画面里的，画面从停住的那一帧读起，声音从这里读起
    long, rate = r['end'] - r['start'] - lead(r), max(30, r.get('fps') or 0)
    full = math.ceil(long * rate - 0.07) / rate if info['video'] and (lead(r) > 0 or r.get('uneven')) else 0   # 自己排格子的（见 pictures）：-t 不到半格的舍掉，片源最后一帧正好只在那一格里，就没了。这一格也留着，声音照旧到止点为止
    seek, cut = hear_from(r['abs'], first, long if full > long else None)
    if r.get('broken'):   # 中间断过的 ts、mpg：空着的那几秒补成静音，切出来的声音才对得上画面
        cut += ',aresample=async=1:min_hard_comp=1:first_pts=0'
    hear = ['-dts_delta_threshold', '1000000', *seek, '-i', str(r['abs'])]
    tail = ['-t', f'{full:.6f}' if full > long else f'{long:.3f}']
    deadline, last, empty = time.monotonic() + timeout, '', False
    if not info['video']:   # 只有声音：切成 wav，听写帮手、核对都能直接用
        code, last = ff(base + hear + tail + ['-vn', '-sn', '-dn', '-af', cut, '-c:a', 'pcm_s16le', '-ar', '48000', '-y', str(tmp)], timeout)
        if code == 0 and tmp.is_file() and tmp.stat().st_size > 0:
            tmp.replace(out)
            return 'pcm', ''
        drop(tmp)
        return '', last or '切不出来'
    vf = 'format=yuv420p' if not height or info['h'] <= height else f'scale=-2:{height}:flags=lanczos,format=yuv420p'
    silent = mute or not info['audio']
    inputs, picture = pictures(work, r, way, vf)
    start, begin = see_from(r['abs'], round(r['start'], 3))
    late = FAR if begin and not start and not (way and way['film']) and r['start'] > 30 and timeout > 60 else '超时'   # 片源从头读过去的，时间给足了还没读完：再跑一次也一样，要说清楚
    audio = ['-an'] if silent else ['-map', f"{inputs.count('-i')}:a:0", '-af', cut, '-c:a', 'aac', '-b:a', '160k']   # 声音另开一次片源来读，排在画面那几个输入后面：起点和画面的不一样
    for enc, opts in order:
        for hw in (['-hwaccel', 'auto'], []):
            left = deadline - time.monotonic()
            if left < 2:
                return '', late
            cmd = base + hw + inputs + ([] if silent else hear) + tail + picture + ['-c:v', enc, *opts] + audio + ['-sn', '-dn', '-movflags', '+faststart', '-y', str(tmp)]
            code, msg = ff(cmd, left)
            if code == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                if not ffprobe or seeable(ffprobe, tmp):
                    tmp.replace(out)
                    return enc, ''
                empty = True
            drop(tmp)
            last = msg or last
            if msg == '超时':
                return '', late
    return '', BLANK if empty else last or '没有能用的编码器'


def candidates(path):
    # 目录枚举还要加上 Windows 的短名。最后由排他创建或不覆盖的改名裁决。
    def key(name):
        base, ext = os.path.splitext(name.rstrip(' .　'))
        return (base.rstrip(' .　') + ext).casefold()

    taken = {key(p.name) for p in path.parent.iterdir()}
    for n in range(1, 10001):
        p = path if n == 1 else path.with_name(f'{path.stem}_{n}{path.suffix}')
        if key(p.name) not in taken and not os.path.lexists(p):
            yield p
    raise FileExistsError(path.name)


def link_new(src, dst):
    """用一个还没有的名字放好 src，名字已经有了就不写。苹果上 exFAT 的移动硬盘、网络盘做不了硬链接：先占住名字，再把 src 换上去（src 就不在了）。
    不在正式名字上慢慢抄，抄到一半断了会留半截。"""
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:
        if sys.platform != 'darwin':
            raise
        os.close(os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
        try:
            os.replace(src, dst)
        except BaseException:
            os.unlink(dst)
            raise


def publish(src, path):
    for dst in candidates(path):
        try:
            if os.name == 'nt':
                os.rename(src, dst)  # Windows：目标已存在时失败。
            else:
                link_new(src, dst)
                src.unlink(missing_ok=sys.platform == 'darwin')
            return dst
        except FileExistsError:
            continue
        except PermissionError:
            if not os.path.lexists(dst):
                raise


def replace(src, dst, mark):
    """换掉 clips 自己以前做的那一份。动手前再核一次还是那一份；被人动过、被占着换不掉的回 False，由外面另存。"""
    try:
        if linked(dst) or stamp(dst) != mark:
            return False
        os.replace(src, dst)
        return True
    except OSError:
        return False


def still(ffmpeg, src, t, dst, width, timeout, mark=''):
    tmp = dst.with_name(uuid.uuid4().hex + '.tmp.jpg')
    seek, begin = ([], '') if Path(src).suffix.lower() in IMAGE_EXT else see_from(src, t)   # 图片带 -ss 时 ffmpeg 8 什么都不出还回 0
    code, msg = ff([ffmpeg, '-hide_banner', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', *seek, '-i', str(src), '-frames:v', '1',
                    '-vf', f'{begin}scale={width}:-2', '-q:v', '3', '-update', '1', '-y', str(tmp)], timeout)
    if code == 0 and tmp.is_file() and tmp.stat().st_size > 0:
        try:
            return dst if mark and replace(tmp, dst, mark) else publish(tmp, dst), ''
        except OSError:
            drop(tmp)
            return dst, '保存图片失败，请检查磁盘空间和文件夹权限'
    drop(tmp)
    return dst, msg or '取不出这一帧'


def scan(ffmpeg, path, dur, video, audio, timeout):
    """黑场和没声音：解一遍码（切好的小片子，一两秒）。回要提醒的话。"""
    cmd = [ffmpeg, '-hide_banner', '-nostdin', '-v', 'info', '-i', str(path)]
    cmd += ['-vf', 'blackdetect=d=0.2:pix_th=0.10'] if video else ['-vn']
    cmd += ['-af', 'silencedetect=n=-50dB:d=1'] if audio else ['-an']
    try:
        proc = subprocess.Popen(cmd + ['-f', 'null', '-'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=HIDE)
    except OSError:
        return None
    try:
        _, err = proc.communicate(timeout=max(1, timeout))
    except subprocess.TimeoutExpired:
        stop(proc)
        return None
    text = err.decode('utf-8', 'replace')
    times = re.findall(r'\btime=\s*(\d+):(\d+):(\d+\.\d+)', text)
    if proc.returncode or not times or not any(float(part) for part in times[-1]):
        return None
    if video and not re.search(r'\bframe=\s*[1-9]\d*', text):
        return None
    notes = []
    for a, b in re.findall(r'black_start:([\d.]+) black_end:([\d.]+)', text):
        a, b = float(a), float(b)
        if a < 0.05:
            notes.append(f'开头黑 {fmt(b)} 秒')
        elif b > dur - 0.1:
            notes.append(f'结尾黑 {fmt(dur - a)} 秒')
        else:
            notes.append(f'{fmt(a)} 到 {fmt(b)} 秒黑场（可能切进了换场）')
    starts = [float(x) for x in re.findall(r'silence_start: (-?[\d.]+)', text)]
    ends = [float(x) for x in re.findall(r'silence_end: ([\d.]+)', text)]
    if audio and starts and starts[0] < 0.05 and (not ends or ends[0] > dur - 0.1):
        notes.append('整段没声音')
    return notes


def scan_cached(rec, ffmpeg, path, timeout):
    """旧记录不能区分没查成和没问题。只补查，不重切。"""
    if rec.get('scanned') is not True or not isinstance(rec.get('warn'), list):
        got = rec.get('probe') or {}
        result = scan(ffmpeg, path, got.get('dur', 0), got.get('video'), got.get('audio'), timeout) if got.get('video') or got.get('audio') else None
        rec['scanned'] = result is not None
        if result is not None:
            rec['warn'] = result
    return list(rec['warn']) if rec['scanned'] else None


def sheet(ffmpeg, cells, dst, cols, cw, timeout):
    """cells: 每行一组图（没有的格写 None），拼成一张；不写字，顺序在回话里说。"""
    ch = cw * 9 // 16
    inputs, filters, layout, k = [], [], [], 0
    for y, row in enumerate(cells):
        for x in range(cols):
            p = row[x] if x < len(row) else None
            if not p:
                continue
            inputs += ['-i', str(p)]
            filters.append(f'[{k}:v]scale={cw}:{ch}:force_original_aspect_ratio=decrease,pad={cw + 2}:{ch + 2}:(ow-iw)/2:(oh-ih)/2:color=0x202020,'
                           f'crop={cw}:{ch},setsar=1,format=yuv420p[c{k}]')   # 缩放取偶数可能多出 1 像素，先垫大再裁齐
            layout.append(f'{x * (cw + 4)}_{y * (ch + 4)}')
            k += 1
    if not k:
        return dst, '没有能拼的图'
    if k == 1:
        graph = ';'.join(filters) + ';[c0]copy[o]'
    else:
        graph = ';'.join(filters) + ';' + ''.join(f'[c{i}]' for i in range(k)) + f'xstack=inputs={k}:layout={"|".join(layout)}:fill=0x101010[o]'
    tmp = dst.with_name(uuid.uuid4().hex + '.tmp.jpg')
    code, msg = ff([ffmpeg, '-hide_banner', '-nostdin', '-v', 'error'] + inputs + ['-filter_complex', graph, '-map', '[o]', '-frames:v', '1', '-q:v', '3', '-y', str(tmp)], timeout)
    if code == 0 and tmp.is_file():
        try:
            return publish(tmp, dst), ''
        except OSError:
            drop(tmp)
            return dst, '保存图片失败，请检查磁盘空间和文件夹权限'
    drop(tmp)
    return dst, msg or '拼不出来'


def entry(v):
    """记录里的一条。不成样子的当没有。"""
    if not isinstance(v, dict) or not isinstance(v.get('stamp'), str):
        return None
    kept = {}
    for part in ('frames', 'was'):   # was：换过关键帧以后还留着的旧图
        frames = v.get(part) if isinstance(v.get(part), dict) else {}
        kept[part] = {fk: fv for fk, fv in frames.items() if isinstance(fk, str) and isinstance(fv, dict) and isinstance(fv.get('stamp'), str)}
    return dict(v, **kept)


def load_book(path):
    """记录.json 在草稿区，成员也能改：只当「上次切了什么、切完的大小和修改时间」来比对，不拿里面写的路径去删任何东西。
    读不出、套得太深、不是字典的条目都当没有。"""
    try:
        if not path.is_file() or linked(path):
            return {}
        raw = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return {}
    return {k: e for k, v in raw.items() if (e := entry(v))} if isinstance(raw, dict) else {}


def save_book(path, before, book):
    """补查期间别人加的条目照留。同一条被换过时，不拿旧检查结果盖它。
    回 (写上了没有, 坏的那份改名留在哪)：整份读不出来的留着原样，另写一份新的，不然每次都要重切。"""
    lock = path.with_suffix('.lock')
    if linked(lock) or linked(path):
        return False, None
    with lock.open('a+b') as guard:
        if os.name == 'nt':
            import msvcrt
            guard.seek(0)
            msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
        for _ in range(3):
            raw = path.read_bytes() if path.is_file() else None
            broken = None
            try:
                live = json.loads(raw.decode('utf-8-sig')) if raw is not None else {}
                if not isinstance(live, dict):
                    raise ValueError
            except (ValueError, RecursionError):
                live, n = dict(book), 1
                while os.path.lexists(broken := path.with_name(f'{path.stem}_读不全_{n}{path.suffix}')):
                    n += 1
            for k in () if broken else before.keys() | book.keys():
                old, new, latest = before.get(k), book.get(k), entry(live.get(k))
                if old == new:
                    continue
                if latest == old:
                    if new is None:
                        live.pop(k, None)
                    else:
                        live[k] = new
                elif old and new and latest and all(latest.get(x) == old.get(x) == new.get(x) for x in ('stamp', 'want', 'probe')):
                    for key, value in new.items():
                        if value != old.get(key) and latest.get(key) == old.get(key):
                            latest[key] = value
                    live[k] = latest
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                temp = Path(f.name)
            try:
                temp.write_text(json.dumps(live, ensure_ascii=False, indent=1), encoding='utf-8')
                if not linked(path) and (path.read_bytes() if path.is_file() else None) == raw:
                    if broken:
                        path.rename(broken)
                    temp.replace(path)
                    return True, broken
            finally:
                temp.unlink(missing_ok=True)
    return False, None


def own_files(folder, pattern):
    """folder 里直接放着的、名字合 pattern 的真文件（不进子文件夹、不认链接）。删什么只从这里挑。"""
    if not folder.is_dir() or linked(folder):
        return []
    return [p for p in folder.glob(pattern) if p.parent == folder and p.is_file() and not linked(p)]


def on_timeline(work, rels):
    """rels 里哪几份正放在时间线上：{文件: [集名]}。读过的素材表、改动记录里写着的不算。读不出来的那一集当它用着：宁可不删。"""
    out = {}
    for path in sorted((work / '时间线').glob('*.json')):
        name, here = path.stem, set()
        try:
            doc = json.loads(path.read_text(encoding='utf-8-sig'))
            left = [{k: v for k, v in doc.items() if k not in ('media', 'changes', 'about', 'saved_presets')} if isinstance(doc, dict) else doc]
            while left:
                x = left.pop()
                if isinstance(x, (dict, list)):
                    left += x.values() if isinstance(x, dict) else x
                elif isinstance(x, str):
                    here.add(x.replace('\\', '/').casefold())
        except (OSError, ValueError, RecursionError):
            name, here = f'{name}（读不出来，先当它用着）', None
        for rel in rels:
            if here is None or rel.casefold() in here:
                out.setdefault(rel, []).append(name)
    return out


def size_words(n):
    return f'{n / 1048576:.1f} MB' if n >= 1048576 else f'{max(1, n // 1024)} KB'


def look_only(work, rows, infos, problems, scratch, ffmpeg, ctx, began, budget):
    """--look：不切，照单子每段直接从片源取帧拼核对图。段少（8 段以内）每段一行头、中、尾；段多每段取中间一帧，一张 24 格。
    成员原来为这件事自己写过好几个拼图脚本。"""
    if os.path.lexists(scratch) and (linked(scratch) or not scratch.is_dir()):
        return '没看：草稿文件夹 .creator/scratch/clips 不是真文件夹。', 1
    pics = scratch / '看'
    if linked(pics):
        return '没看：.creator/scratch/clips/看 是链接或目录联接，不往里写。', 1
    pics.mkdir(parents=True, exist_ok=True)
    seen = [r for r in rows if r.get('image') or (infos.get(r['rel']) or {}).get('video')]
    deaf = [r['name'] for r in rows if r not in seen]
    three = len(seen) <= 8
    cols = 3 if three else min(4, max(1, len(seen)))
    cw = min(240 if three else 280, max(120, (int(ctx.get('max_width') or 1200) - 4 * cols) // cols))
    hard = budget + (HARD - BUDGET)
    cells, order, late = [], [], []
    for r in seen:
        d = r['end'] - r['start']
        times = [0.0] if r.get('image') else ([r['start'] + min(0.1, d / 4), r['start'] + d / 2, max(r['start'], r['end'] - 0.15)] if three else [r['start'] + d / 2])
        got = []
        for t in times:
            left = hard - 20 - (time.monotonic() - began)
            jpg = pics / f'{digest(r["rel"], source_stamp(r["abs"]), round(t, 3), cw * 2)}.jpg'
            if not jpg.is_file():
                jpg, err = still(ffmpeg, r['abs'], t, jpg, cw * 2, min(20, left)) if left >= 3 else (jpg, '超时')
                if err:
                    jpg = None
                    late.append(r['name'])
            got.append(jpg)
        if three:
            cells.append(got if not r.get('image') else got + [None, None])
        else:
            cells.append(got[0])
        order.append(r['name'])
    if not three:   # 一格一段，排成 cols 列
        cells = [cells[i:i + cols] for i in range(0, len(cells), cols)]
    out = []
    per = 8 if three else 6   # 一张图最多几行
    for gi, k in enumerate(range(0, len(cells), per), 1):
        dst = scratch / f'看_{gi}.jpg'
        left = hard - (time.monotonic() - began)
        dst, err = sheet(ffmpeg, cells[k:k + per], dst, cols, cw, max(3, min(60, left))) if left > 5 else (dst, '时间不够')
        names = order[k:k + per] if three else order[k * cols:(k + per) * cols]
        if err:
            problems.append(f'核对图 {gi} 没拼成（{err}）')
        else:
            out.append(f'核对图 {dst.relative_to(work).as_posix()}：' + (f'从上往下是 {"、".join(names)}，每行左起是这段的头、中、尾（图片只有一格）。'
                       if three else f'从左往右、从上往下是 {"、".join(names)}，每格是这段中间那一帧。'))
    head = [f'没切，只看：{len(seen)} 段' + ('（每段头、中、尾）' if three else '（每段中间一帧）') + '。用读图工具打开下面的图核对内容和入点。']
    if deaf:
        head.append(f'{"、".join(deaf)} 只有声音，没画面可看。')
    if late:
        head.append(f'{"、".join(dict.fromkeys(late))} 有的帧这次没来得及取，再跑同一条命令补上（取过的不重取）。')
    if problems:
        head.append('没办成的：' + '；'.join(problems) + '。')
    return '\n'.join(head + out), 0 if out and not problems else 1


# 插件可独立安装，段数、时长和目录的写法与 cut/handover.py 一致。
CN = {'一': 1, '二': 2, '两': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7, '八': 8, '九': 9, '十': 10, '十二': 12}
CLIP_N = re.compile(r'(?:预切|切|剪|分|拆|截|交付|需要|要)(?:出|成)?\s*(\d{1,5}|十二|[一二两三四五六七八九十])\s*(?:段|个片段|条片段|个小片段)')
CLIP_RANGE = re.compile(r'每(?:段|条|个片段)\s*(?:约|大约|大概)?\s*(\d+(?:\.\d+)?)\s*(?:秒)?\s*(?:到|至|-|~|～)\s*(\d+(?:\.\d+)?)\s*秒')
# 目录名碰到中英文句末标点、引号、括号就停（「放在 交付/预切片段；顺便写个清单」只取到 交付/预切片段）。
CLIP_DIR = re.compile(r'放(?:在|到|进)\s*`?((?:导出|交付)/[^`，。、；;,:：！!？?"“”\'‘’「」『』【】\[\]（）()<>《》\s]*)`?')


def clip_dir(task):
    # 用户话里点名的片段目录（相对项目），没点名交回 None；去掉两头的斜杠和末尾的英文句点。
    named = CLIP_DIR.search(task)
    return Path(named[1].strip('/').rstrip('.').rstrip('/')) if named else None

EP_COUNT = re.compile(r'第?\s*(\d{1,4})\s*集\s*(?:各|要|切出|切)?\s*(\d+|十二|[一二两三四五六七八九十])\s*段')


def number(s):
    return int(s) if s.isdigit() else CN.get(s)


def plan_check(task, folder, rows, partial):
    named = clip_dir(task)
    if named is not None and named != folder:
        return ''
    count, span = CLIP_N.search(task), CLIP_RANGE.search(task)
    episodes = {}
    for k, n in EP_COUNT.findall(task):
        episodes.setdefault(int(k), number(n))
    errors = []
    if not partial and count and len(rows) != number(count[1]):
        errors.append(f'要 {number(count[1])} 段，单子有 {len(rows)} 段')
    if not partial and episodes:
        found = []
        for row in rows:
            for value in (Path(row['src']).stem, row['name']):
                ep = re.search(r'(?i)(?:第|^|[_ .-])(?:ep?)?0*(\d{1,4})(?:\s*集|(?=[_ .-]|$))', value)
                if ep and int(ep[1]) in episodes:
                    found.append(int(ep[1]))
                    break
                ep = re.search(r'(?<!\d)(\d{1,4})集', value)
                if ep and int(ep[1]) in episodes:
                    found.append(int(ep[1]))
                    break
        for ep, need in episodes.items():
            got = found.count(ep)
            if got > need or (len(found) == len(rows) and got != need):
                errors.append(f'{ep} 集要 {need} 段，单子有 {got} 段')
    if span:
        lo, hi = float(span[1]), float(span[2])
        bad = [f'{r["name"]} {fmt(d)} 秒' for r in rows
               if not lo - 1e-8 <= (d := r['end'] - r['start']) <= hi + 1e-8]
        if bad:
            errors.append(f'每段要 {lo:g} 到 {hi:g} 秒，越界的是' + '、'.join(bad[:8]))
    return '，'.join(errors)


def task_words(work, ctx):
    heard = ctx.get('heard')
    if callable(heard):
        return '\n'.join(said for said, _ in reversed(heard()))
    # later @clips 是独立进程。只读核心给的本轮数字编号下的任务卡，绝不扫描其他任务。
    job = os.environ.get('CREATOR_JOB', '')
    if not ctx.get('unbounded') or not re.fullmatch('[0-9]{1,12}', job):
        return ''
    card = work
    try:
        for part in ('.creator', 'jobs', job, 'card.json'):
            card = card / part
            if linked(card):
                raise Bad('任务卡路径有链接或目录联接，请在前台用 clips 核对单子。')
        if not card.resolve().is_relative_to(work) or not card.is_file() or card.stat().st_size > 2_000_000:
            raise Bad('读不到本轮任务卡，请在前台用 clips 核对单子。')
        data = json.loads(card.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        raise Bad('读不到本轮任务卡，请在前台用 clips 核对单子。') from None
    if not isinstance(data, dict) or not isinstance(data.get('task'), str):
        raise Bad('任务卡没有用户要求，请在前台用 clips 核对单子。')
    return data['task']


def run(args, ctx):
    work = Path(ctx['work']).resolve()
    options = args[:args.index('--')] if '--' in args else args
    if not args or args[0] == 'help' or any(x in ('-h', '--help') for x in options):
        return USAGE, 0 if args else 1
    stopping = ctx.get('stopping') or (lambda: False)
    fg = ctx.get('foreground_s')
    budget = BUDGET if not isinstance(fg, (int, float)) or fg <= 0 else max(10, min(BUDGET, fg - 5))
    if ctx.get('unbounded'):   # later @clips 在后台跑：不设两分钟期限，一次切完
        budget = 3600
    began = time.monotonic()
    try:
        a = parser().parse_args(args)
        h = str(a.height).strip()
        height = 0 if h in ('0', '原样', '原始', 'src', 'source') else int(secs(h.lower().rstrip('p'), '--height'))
        sources = {a.given}
        rows, problems, table = plan_rows(work, a, sources)
        listed, clear = {r['name'].casefold() for r in rows}, not problems   # 单子上有哪几个名字；clear：每一行都读懂了
        without = left_out(work, a.without, a.why)
        out_dir = inside(work, a.to, '--to（放切好的片段的文件夹）', write=True)
        scratch = inside(work, (ctx.get('scratch') or '.creator/scratch') + '/clips', '草稿文件夹', write=True)
    except Bad as e:
        return f'没切：{e}', 1
    ffmpeg, ffprobe = shutil.which('ffmpeg'), shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        return '这台电脑上找不到 ffmpeg 和 ffprobe，clips 切不了。告诉用户装上 ffmpeg（要带 ffprobe）再试。', 1
    for r in list(rows):
        try:
            p = inside(work, r['src'], '片源')
            if not p.is_file():
                raise Bad(f'没有 {r["src"]} 这个文件（先用 sources list 看片源在哪）')
            r['abs'], r['rel'] = p, p.relative_to(work).as_posix()
        except Bad as e:
            problems.append(f'{r["where"]}：{e}')
            rows.remove(r)
    infos = {}
    for r in list(rows):
        if r['rel'] not in infos:
            infos[r['rel']] = probe(ffprobe, r['abs'])
        info = infos[r['rel']]
        if not info:
            problems.append(f'{r["where"]}：{r["rel"]} 读不出来，不是能用的视频或声音')
            rows.remove(r)
        elif r['abs'].suffix.lower() in IMAGE_EXT:
            r['image'] = True
            if not a.look:
                problems.append(f'{r["where"]}（{r["name"]}）：{r["rel"]} 是图片，不用切；只看画面写 --look')
                rows.remove(r)
        elif r.get('every'):   # --every：照片长展开成一段一段，最后一段到片尾为止（不足 1 秒的并进前一段）
            rows.remove(r)
            step, t, k = r['every'], 0.0, 1
            while t < info['dur'] - 0.05:
                end = min(info['dur'], t + step)
                if info['dur'] - end < 1:
                    end = info['dur']
                rows.append(dict(r, name=f'{r["name"]}_{k:02d}', start=t, end=end, where=f'第 {k} 段'))
                t, k = end, k + 1
        elif r['start'] >= info['dur'] - 0.05 or r['end'] > info['dur'] + 0.05:
            problems.append(f'{r["where"]}（{r["name"]}）：{fmt(r["start"])} 到 {fmt(r["end"])} 秒超出片长 {fmt(info["dur"])} 秒')
            rows.remove(r)
        else:
            r['end'] = min(r['end'], info['dur'])
            bad = [t for t in r['frames'] if t > info['dur']]
            if bad:
                problems.append(f'{r["where"]}（{r["name"]}）：关键帧 {"、".join(map(fmt, bad))} 秒超出片长 {fmt(info["dur"])} 秒，没抽')
                r['frames'] = [t for t in r['frames'] if t <= info['dur']]
    if a.look:
        return look_only(work, rows, infos, problems, scratch, ffmpeg, ctx, began, budget)
    for d in (out_dir, scratch):
        if os.path.lexists(d) and (linked(d) or not d.is_dir()):
            return f'没切：{d.relative_to(work).as_posix()} 不是真文件夹（是文件、链接或目录联接），换一个 --to。', 1
    # --only 只限制输出，其他行的原片也不能覆盖。硬链接、短文件名按文件身份比。
    inputs = set()
    try:
        for src in sources:
            try:
                p = inside(work, src, '片源')
            except Bad:
                continue
            if p.is_file():
                st = p.stat()
                inputs.add((st.st_dev, st.st_ino))

        def is_source(path):
            try:
                st = path.stat()
            except FileNotFoundError:
                return False
            return (st.st_dev, st.st_ino) in inputs

    except OSError:
        return '没切：核对不了片源和输出文件是否相同，检查文件是否被占用。', 1
    counted = False   # 用户说了要几段，这次又是切整张单子：文件夹里多出来的不收拾掉，段数就不对
    folder = out_dir.relative_to(work)
    if folder.parts and folder.parts[0] in ('交付', '导出'):
        try:
            task = task_words(work, ctx)
        except Bad as e:
            return f'没切，原文件没动。{e}', 1
        partial = bool(a.only or a.partial or not table)
        issue = plan_check(task, folder, rows, partial)
        if issue:
            detail = '，' + problems[0] if problems else ''
            step = f'按用户要求改好「{a.given}」再用 clips 切。' if table else '按用户要求改好起止时间再用 clips 切。'
            return f'没切，原文件没动，{issue}{detail}。{step}', 1
        count, named = CLIP_N.search(task), clip_dir(task)
        counted = bool(count and not partial and (named is None or named == folder))
    out_dir.mkdir(parents=True, exist_ok=True)
    keys_dir = out_dir / '关键帧'
    if os.path.lexists(keys_dir) and linked(keys_dir):
        return f'没切：{keys_dir.relative_to(work).as_posix()} 是链接或目录联接，不往里写。', 1
    scratch.mkdir(parents=True, exist_ok=True)
    book_path = scratch / '记录.json'
    records = [p for p in own_files(scratch, '记录*.json') if re.fullmatch(r'记录(?:_\d+)?\.json', p.name)]
    # 上次正被占着的，另存在编号的那份里。按条目并起来，同一条听后写的那份；哪一份里没有，不等于删掉了
    before, book = load_book(book_path), {}
    for p in sorted(records, key=lambda p: p.stat().st_mtime_ns):
        book.update(load_book(p))
    rel_out = out_dir.relative_to(work).as_posix()
    # 显卡编码挨个试，都不成自动改用处理器编码（不再要用户同意、加 --cpu；没有独立显卡的电脑也切得了）。--cpu 照旧只用处理器
    order = [CPU] if a.cpu else [*ENCODERS, CPU]
    unchecked, failed = [], 0
    lines, notes, done_rows, left_rows, made, kept, used = [], [], [], [], 0, 0, set()
    beside_old, untold = [], []   # 原名被占着、另存了的 [(原名, 另存成的)]；来历没记下来的关键帧
    broken = {}   # 片源: 声音中间断过没有
    sheds, stay, bare, dressed, bared, refused = [], [], [], {}, {}, {}   # 没切成、同名的旧片段还在的； 水印这类没带上的；带着遮挡切的 {哪几件: [段名]}；写过原因不带的 {哪几件: [段名]}；码带不上、没切的 {为什么: [段名]}

    def namesakes(first, mine):
        """这一行的旧片段：占着原名的、切片记录认得的，和 名字_2 这样另存过、记录坏了或者文件搬过就认不出来的。别的行的不算。"""
        its, more = first.relative_to(work).as_posix(), []
        for p in own_files(out_dir, f'{glob_safe(first.stem)}_*{first.suffix}'):
            if re.fullmatch(r'_\d+', p.stem[len(first.stem):]) and p.stem.casefold() not in listed and (book.get(p.relative_to(work).as_posix()) or dict(original=its)).get('original') == its:
                more.append(p)
        return [p for p in dict.fromkeys([first, *mine, *more]) if p.is_file()]

    def older(first, mine):
        """这一段没切成，同名的旧片段还在：不删（可能已经放在时间线上，也可能用户另外留着有用），说清别拿去发。另存过的那几份一起说。"""
        here = namesakes(first, mine)
        for p in here:
            rel = p.relative_to(work).as_posix()
            old = book.get(rel) or {}
            stay.append(f'{rel} 还在，' + ('它是以前写了原因、没带码切的' if old.get('bared') else '它是打这几处码以前切的') + '，里面没遮好，连同它的关键帧都别拿去发。'
                        if old.get('stamp') == stamp(p) else f'{rel} 还在，它不是这次切的，里面多半没遮，没看过别拿去发。')
        if not here and (keys := [x.relative_to(work).as_posix() for x in own_files(keys_dir, f'{glob_safe(first.stem)}_关键帧*.jpg')]):   # 片段删了，关键帧还留着
            stay.append(f'{"、".join(keys)} 还在，是以前抽的，里面多半没遮，没看过别拿去发。')
    edition = software()
    pace = 0.5   # 起步按每秒片源 0.5 秒估；切完一段就换成这台机器的实际速度（4K 片源常常要 1.5 秒以上）
    for r in rows:
        info = infos[r['rel']]
        ext = '.mp4' if info['video'] else '.wav'
        first = out_dir / (r['name'] + ext)
        wanted = first.relative_to(work).as_posix()
        dumb = masked._unread(work) if info['video'] else []
        lost = [x for x in dumb if x not in without]
        cut, way, shed, beside = r, None, '', []   # cut：照着切的那一行，起止挪到了整帧上；way：带着哪几件码，正好有人在重做、读到一半的也从空的算起，不沿用上一行的；shed：收了头尾的话；beside：自己不带码，头尾紧挨着的是哪几件
        try:
            cut, way, shed = fitted(ffprobe, work, r, info, without) if info['video'] and not lost else (r, None, '')   # 打过码、去过水印的几秒，遮好的画面跟着切进去
            if info['video'] and not lost and not way:
                beside = [x for x in near(work, r['rel'], cut['start'], cut['end'], 1 / (info.get('fps') or 25)) if x not in without]
        except masked.BROKEN:   # 正好有人在重做、删那几件
            lost = ['打过码的那几件']
        aged = bool(way or beside)   # 带着码的、紧挨着码的
        if lost:
            no = ','.join(x.split('_')[0] for x in lost)
            way = dict(film='', layers=[], stop=f'后期里 {"、".join(lost)} 的记录（活.json）读不出来，看不出是不是给这几秒打过码，所以没交。正在做的，等它做完再跑同一条命令。'
                            f'一直读不出来，就把那一件照原来的要求重做一遍，再跑同一条命令，加上 --without {no if no[:1].isdigit() else "编号"} --why 原因（写已经重做成哪一件）；新做的那件照样带着。')
        elif dumb and not (way and way['stop']):   # 记录读不出来、用户写了原因不带的：照切，和别的不带的一样说出来、记下来
            way = way or dict(names=[], stop='', said='', bared=[], film='', at=0.0, layers=[], pieces=[dict(file=r['rel'], at=0, long=cut['end'] - cut['start'], speed=1, **{'from': cut['start']})])
            way = dict(way, bared=[*(f'{x}（记录读不出来）' for x in dumb), *way['bared']])
        films = [way['film'], *(x['file'] for x in way['layers'])] if way else []
        want = digest(r['rel'], source_stamp(r['abs']), round(r['start'], 3), round(r['end'], 3), height, a.mute, a.cpu,
                      *([way['names'], round(way['at'], 3), way['layers'], [stamp(work / x) for x in films if x]] if way and any(films) else []), *([] if cut is r else [cut['start'], cut['end'], lead(cut)]),
                      *([dict(software=edition)] if aged else []))   # 码是后来做的、重做过的，要重切；带着码的、紧挨着码的，别的版本切的也重切：头尾怎么收改过，旧的那份可能多露一格。记录读不出来、写了原因不带的不在里面：这几秒没沾着别的码
        # 这一行以前切的、没被人动过、也不是片源的那几份，新的在后。只接受同目录、同名自动编号的记录，不能按可编辑的记录任意读路径。
        mine = [work / name for name, entry in book.items() if name == wanted or entry.get('original') == wanted and re.fullmatch(re.escape(wanted[:-4]) + r'_\d+' + re.escape(ext), name)]
        mine = sorted((p for p in mine if not linked(p) and p.is_file() and book[p.relative_to(work).as_posix()].get('stamp') == stamp(p) and not is_source(p)), key=lambda p: p.stat().st_mtime_ns)
        dst = next((p for p in reversed(mine) if book[p.relative_to(work).as_posix()].get('want') == want), mine[-1] if mine else first)
        rel = dst.relative_to(work).as_posix()
        old = book.get(rel) or {}
        drawn = {k: v for p in mine for part in ('was', 'frames') for k, v in (book[p.relative_to(work).as_posix()].get(part) or {}).items()}   # 这一行以前自己抽的关键帧
        try:
            unsure = clock.jump(r['abs'], work)
        except clock.Unread:   # 查不成的照切
            unsure = None
        if unsure is not None and r['end'] > unsure + 1e-3:   # 时刻往回跳过的 ts、mpg，这一段说不准是哪一处：不切
            refused.setdefault(clock.said(clock.EXPORT, r['rel']), []).append(r['name'])
            older(first, mine)
            continue
        if way and way['stop']:   # 码带不上：不切，关键帧也不出
            refused.setdefault(way['stop'], []).append(r['name'])
            older(first, mine)
            continue
        fresh = old.get('want') == want and not linked(dst) and not is_source(dst) and dst.is_file() and old.get('stamp') == stamp(dst) and bool((old.get('probe') or {}).get('video')) >= info['video']
        stale = bool(beside and old) and old.get('software') != edition   # 紧挨着码、别的版本切的那一份：连同它的关键帧换在原来的名字上
        over = [] if fresh or linked(dst) or not info['video'] or not dst.is_file() else [
            m['name'] for m in masked._masks(work) if m['kind'] and not m['auto'] and masked._same(work, dict(file=rel, sha='', size=0, quick=''), m['root'], sure=True)]
        on = [x for x in over if x not in without]
        if on:   # 要盖掉的这一份上面打过码：盖了，那处码就对不上了
            refused.setdefault(f'{rel} 上面打过 {"、".join(on)}，重切会把它盖掉，那处码就对不上、会露出来，所以没切，原来的没动。换一个名字切（比如 {r["name"]}_2），'
                               f'再拿新切的那份照原来的要求把 {"、".join(on)} 遮的地方重新遮一遍（不写 --redo），用最后那件的 成片.mp4。那处不用遮了，就请用户在后期页把它点退回，'
                               f'或者加上 --without {",".join(x.split("_")[0] for x in on)} --why 原因，再切。', []).append(r['name'])
            continue
        if not fresh:
            if stopping():
                left_rows.append(r)
                continue
            spent = time.monotonic() - began
            work_units = (r['end'] - r['start']) * max(1, info['h'] / 1080)
            guess = max(8.0, work_units * pace * 1.2)
            if spent + guess > budget:
                left_rows.append(r)
                continue
            t_enc = time.monotonic()
            with TempFolder(dir=out_dir) as staging:
                out = Path(staging) / dst.name
                if r['abs'] not in broken:   # 一份片源只问一次，切多少段都一样
                    broken[r['abs']] = bool(not a.mute and info.get('audio') and holes(r['abs']))
                enc, err = encode(ffmpeg, dict(cut, broken=broken[r['abs']]), info, out, height, a.mute, order, budget - spent, work, way, ffprobe)
                if enc and work_units > 0:
                    pace = (time.monotonic() - t_enc) / work_units   # 这台机器上切一秒片源（按 1080p 折算）实际要几秒
                if not enc:
                    if err == '超时':
                        left_rows.append(r)
                    elif err in (FAR, BLANK):
                        problems.append(f'{r["where"]}（{r["name"]}）没切成：{err}。')
                    else:
                        problems.append(f'{r["where"]}（{r["name"]}）没切成：{err}' + ('。显卡编码和处理器编码 libx264 都没切成，告诉用户这台电脑的 ffmpeg 可能不完整，换一个完整版再切。' if info['video'] else ''))
                    continue
                if (way and way['layers'] or beside or cut.get('real')) and (why := astray(ffmpeg, ffprobe, work, cut, way or dict(layers=[]), out, max(10, budget - (time.monotonic() - began)))):
                    drop(out)
                    on = way['names'] if way and way['names'] else []
                    names = on or beside or cut.get('close') or ['后期里的码']
                    again = f'{"这几秒做过" if on else "这几秒紧挨着"} {"、".join(names)}，{why}，码会遮不到人，所以没交。' + (
                        f'这里画面停住或者帧率不匀，码从哪一帧起、到哪一帧完认不准：把起止点写得离码的头尾远一点，或者先把片子转成固定每秒 30 帧的（{EVEN}），重新遮一遍再切。' if cut.get('uneven') else '') + f'要遮着：{in_turn(r["rel"], names)}'
                    refused.setdefault(again + '这样码会从头盖到尾。用户说这一段不用遮，才加上 --without 编号 --why 原因，照原片切。', []).append(r['name'])
                    older(first, mine)
                    continue
                got = probe(ffprobe, out)
                if not got or not got.get('dur') or not (got.get('video') or got.get('audio')):
                    problems.append(f'{dst.name} 切完读不到有效片段，请检查片源后重切这段')
                    continue
                try:   # 牵涉到码的（这次带着、上次带着、上面打过，紧挨着而且是别的版本切的），换掉自己以前切的那份，没遮的不留在原来的名字上；别的都另存，原来的不动
                    if not ((way or over or old.get('veil') or stale) and dst in mine and replace(out, dst, old['stamp'])):
                        dst = publish(out, first)
                except OSError:
                    problems.append(f'{r["where"]} 保存 {first.name} 失败，检查磁盘空间和文件夹权限。原文件没动。')
                    continue
                rel = dst.relative_to(work).as_posix()
            used.add(enc)
            if enc in dict(ENCODERS) or enc == CPU[0]:
                order = [o for o in order if o[0] == enc] + [o for o in order if o[0] != enc]
            book[rel] = {'want': want, 'original': wanted, 'software': edition, 'stamp': stamp(dst), 'probe': got, 'frames': (old.get('frames') if old.get('want') == want else {}) or {}, **({'veil': True} if way else {}), **({'bared': way['bared']} if way and way['bared'] else {})}
            made += 1
        else:
            kept += 1
        if way:   # 占着原名的那一份，切片记录对不上（换过盘、上次切到一半停了、用户自己放的）也要点名：它就在交付文件夹里，看着像切好的
            bare += [f'{p.relative_to(work).as_posix()} 还在，{"是以前切的" if p in mine else "它不是这次切的"}，里面多半没遮，没看过别拿去发，要用的是 {rel}。' for p in namesakes(first, mine) if p != dst]
        if rel != wanted:
            beside_old.append((wanted, rel))
        again = [x.split('_')[0] for x in way['names']] if way and films else []   # 原因里写了已经重做成哪一件、那一件也带着的，时间线上不再提
        dumb = [] if any(re.search(rf'(?<!\d){x}(?!\d)', a.why) for x in again) else dumb
        if info['video'] and (not fresh or dumb or book[rel].get('note_failed')):
            pieces = way['pieces'] if way else [dict(file=r['rel'], at=0, long=cut['end'] - cut['start'], speed=1, **{'from': cut['start']})]
            try:
                masked.note_from(work, rel, later(pieces, lead(cut)), '切片段', dumb)
                book[rel].pop('note_failed', None)
            except OSError:
                book[rel]['note_failed'] = True   # 重跑只补来历，不重新切片。
                bare.append(f'{rel} 已切好。这一段有没有打码这次没记下来，软件现在查不出来，请核对画面后再用；想让软件能查，把同一条命令再跑一遍。')
        if way and way['said']:
            bare.append(f'{r["name"]}：{way["said"]}')
        bare += [f'{r["name"]}：两件码接头的那一帧（片段第 {max(0.0, t - lead(cut)):.2f} 秒）只遮了一件，{"、".join(names)} 那里没遮，发之前看一眼。' for t, names in seams(way)]
        if shed:
            sheds.append(shed)
        if gone := list(dict.fromkeys([*(way['bared'] if way else []), *over])):   # over：打在盖掉的那一份上的，写了原因不要了
            bared.setdefault('、'.join(gone), []).append(r['name'])
        if way and way['names'] and (way['film'] or way['layers']):
            dressed.setdefault('、'.join(way['names']), []).append(r['name'])
        rec = book[rel]
        got = rec.get('probe') or {}
        warn = scan_cached(rec, ffmpeg, dst, max(5, budget - (time.monotonic() - began)))
        if warn is None:
            unchecked.append(r['name'])
            warn = []
        elif warn:
            failed += 1
        # 只抽变了的。旧图可能已经被另一行引用，留着；这几秒打过码的，自己以前抽的那几张换掉或者删掉，没遮的不留。
        frames_now, fr_book, was = {}, rec.get('frames') or {}, {}
        ours = lambda p: not linked(p) and p.is_file() and not is_source(p) and drawn.get(p.relative_to(work).as_posix(), {}).get('stamp') == stamp(p)   # noqa: E731
        veiled = bool(way)
        if r['frames']:
            keys_dir.mkdir(exist_ok=True)
        for k, t in enumerate(r['frames'], 1):
            jpg = keys_dir / f'{r["name"]}_关键帧{k}.jpg'
            jrel = jpg.relative_to(work).as_posix()
            pic, when, extra, step = r['abs'], t, [], 1 / (info['fps'] or 25)
            shot = seen(ffprobe, work, r, t, step) if info['video'] else (t, t + step)   # 真正抽到的是哪一帧，从几秒到几秒
            if way and (way['film'] or way['layers']) and cut['start'] + lead(cut) <= shot[0] < cut['end'] and not any(abs(cut['start'] + x - shot[0]) < step / 2 for x, _ in seams(way)):   # 这一段带着遮挡：从切好的那段里抽，和它一样遮着
                pic, when, extra = dst, max(0.0, min(shot[0] - cut['start'] - lead(cut) - (0.002 if shot[0] != t else 0), (got.get('dur') or 0) - 0.05)), [want]
            elif info['video']:
                try:
                    one = along(work, dict(r, start=shot[0], end=shot[1]), without, True)
                except masked.BROKEN:
                    one = dict(stop='后期里打过码的那几件这会儿读不出来，等它们做完再跑同一条命令')
                veiled = veiled or bool(one)
                if one and one['stop']:
                    problems.append(f'{r["name"]} 的关键帧 {fmt(t)} 秒没抽：{one["stop"].replace("切出来遮住的会露着，所以没交", "抽出来遮住的会露着")}')
                    continue
                if one and (one['film'] or one['layers']):
                    film, at = (one['film'], one['at']) if one['film'] else (one['layers'][0]['file'], max(0.0, -one['layers'][0]['起']))
                    at = max(0.0, at - 0.001)   # 正落在这一帧上的，不因为四舍五入跳到下一帧
                    pic, when, extra = work / film, at, [film, stamp(work / film), round(at, 3)]
                elif one and one['said'] and not (way and way['said']):
                    bare.append(f'{r["name"]} 的关键帧 {fmt(t)} 秒：{one["said"]}')
            fw = digest(r['rel'], source_stamp(r['abs']), round(t, 3), KEY_W, *extra)
            prior = next((p for p in fr_book if fr_book[p].get('want') == fw and
                          re.fullmatch(re.escape(jrel[:-4]) + r'(?:_\d+)?\.jpg', p) and
                          not linked(work / p) and (work / p).is_file() and fr_book[p].get('stamp') == stamp(work / p)), None)
            if prior:
                jrel, shown = prior, dict(fr_book[prior])
            else:
                jpg, err = still(ffmpeg, pic, when, jpg, KEY_W, max(5, budget + 20 - (time.monotonic() - began)), stamp(jpg) if (veiled or stale) and ours(jpg) else '')
                if err:
                    problems.append(f'{r["name"]} 关键帧 {fmt(t)} 秒没抽成：{err}')
                    continue
                jrel, shown = jpg.relative_to(work).as_posix(), {'want': fw, 'stamp': stamp(jpg), 't': t}
            frames_now[jrel] = shown
            if info['video'] and (not prior or shown.pop('note_failed', None)):   # 这张图是哪份画面的哪一刻：以后发出去时，认得出这一刻要遮的有没有遮
                # 写的秒数落在两帧中间的，抽到的是后面那一帧：记满一帧长（多一毫秒多，刚好跨过一帧的也够得着），那一帧才在里面
                wide = math.floor((step + 0.0015) * 1000) / 1000
                try:
                    masked.note_from(work, jrel, [dict(file=rel if pic == dst else r['rel'] if pic == r['abs'] else Path(pic).relative_to(work).as_posix(), at=0, long=1000, speed=wide / 1000,
                                                       **{'from': float(shot[0] if pic == r['abs'] else when)})], '关键帧')
                except OSError:
                    shown['note_failed'] = True   # 重跑只补来历，不重新抽
                    untold.append(jrel)
        for jp in own_files(keys_dir, f'{glob_safe(r["name"])}_关键帧*.jpg'):
            jrel = jp.relative_to(work).as_posix()
            if jrel in frames_now:
                continue
            if ours(jp):
                if not veiled:
                    was[jrel] = drawn[jrel]
                    continue
                drop(jp)
            if veiled and jp.exists():
                bare.append(f'{jrel} 还在，不是这次抽的，里面多半没遮，没看过别拿去发。')
        rec['frames'], rec['was'] = frames_now, was
        r = dict(r, start=cut['start'] + lead(cut), end=cut.get('till', cut['end'])) if shed else r   # 收过头尾的，下面照收完的说
        outside = [t for t in r['frames'] if not (r['start'] - 0.01 <= t <= r['end'] + 0.01)]
        if outside:
            warn.append(f'关键帧 {"、".join(map(fmt, outside))} 秒不在这段（{fmt(r["start"])} 到 {fmt(r["end"])}）里')
        want_dur = r['end'] - r['start']
        if got.get('dur') and abs(got['dur'] - want_dur) > 0.15:
            problems.append(f'{dst.name} 切出来 {fmt(got["dur"])} 秒，单子上是 {fmt(want_dur)} 秒')
        spec = (f'{got.get("w")}×{got.get("h")}，' if got.get('video') else '') + ('有声音' if got.get('audio') else '没有声音')
        size = dst.stat().st_size if dst.is_file() else 0
        lines.append(f'- {dst.name}  {r["rel"]} 的 {fmt(r["start"])} 到 {fmt(r["end"])} 秒，{fmt(got.get("dur") or want_dur)} 秒，{spec}，{size_words(size)}'
                     + (f'；关键帧 {len(frames_now)} 张，' + '、'.join(frames_now) if frames_now else '') + ('（没变，没重切）' if fresh else ''))
        if warn:
            notes.append(f'{r["name"]}：' + '；'.join(warn))
        done_rows.append((r, dst, got, sorted(frames_now)))
    # 文件夹里这次没交的。重切的另存成 名字_2，那一份才是单子上这一段，占着原名的旧那份才是多出来的：照这次真正交的文件算，不照单子上的名字算
    rest, removed, uses = {}, [], {}   # rest：{文件: (这次交的是哪一份、单子上没有这一段的是空的, 是不是 clips 自己切的)}
    if table is not None and not (a.only or a.partial):
        newer = {r['name'].casefold(): d.relative_to(work).as_posix() for r, d, *_ in done_rows}
        given = {k.casefold() for k in newer.values()}
        for p in sorted(own_files(out_dir, '*')):
            k, ext = p.relative_to(work).as_posix(), p.suffix.lower()
            if k.casefold() in given or ext not in ('.mp4', '.mov', '.mkv', '.webm', '.m4v', '.wav'):
                continue
            rec = book.get(k) or {}
            own = ext in ('.mp4', '.wav') and rec.get('stamp') == stamp(p) and not is_source(p)
            if not own and (not counted or re.search(r'预览|480p', p.stem)):   # 用户自己放的，说了要几段的才提
                continue
            its = Path(rec.get('original') or k).stem if own else p.stem if p.stem.casefold() in listed else re.sub(r'_\d+$', '', p.stem)   # 它是哪一段的
            new = newer.get(its.casefold()) or newer.get(p.stem.casefold(), '')
            if new or clear and not listed & {its.casefold(), p.stem.casefold()}:   # 单子上有、这次没切成的那一段，旧的先留着，不提
                rest[k] = new, own
        uses = on_timeline(work, [*rest, *(j for k in rest for j in (book.get(k) or {}).get('frames') or {})]) if rest else {}

    def said(k):
        new, own = rest[k]
        return Path(k).name + ('（这张单子上没有这一段）' if not new else f'（已由 {Path(new).name} 替代）' if own else f'（这次交的是 {Path(new).name}）')
    if a.clean and not problems and not left_rows and not refused:
        shown = {j for *_, frames in done_rows for j in frames}
        for k in [k for k in rest if rest[k][1] and k not in uses]:   # 正放在时间线上的不删
            p, frames = work / k, book[k].get('frames') or {}
            for jp in own_files(keys_dir, f'{glob_safe(Path(book[k].get("original") or k).stem)}_关键帧*.jpg'):
                j = jp.relative_to(work).as_posix()
                if not is_source(jp) and j in frames and j not in shown and j not in uses and frames[j].get('stamp') == stamp(jp):
                    drop(jp)
            drop(p)
            if not p.exists():
                removed.append(said(k))
                book.pop(k, None)
                rest.pop(k)
    surplus = []
    if mine := [k for k in rest if rest[k][1] and k not in uses]:
        surplus.append(f'{rel_out}/ 里还有 clips 以前切的 {len(mine)} 段，不是这次交的：{"、".join(map(said, mine))}。'
                       + ('这次没删：还没处理好的要先处理完，打开着它的软件要先关掉，再跑同一条命令' if a.clean else '不要了就在命令后面加 --clean 删掉（只删 clips 自己切的）'))
    surplus += [f'时间线 {"、".join(uses[k])} 还在用 {said(k)}。先别删，也别移走：用 cut swap 把用到的地方换成 {Path(rest[k][0]).name + "，起点改过的重新对一遍入点（画面从哪开始）" if rest[k][0] else "别的片段"}，再跑同一条命令，加上 --clean' for k in rest if k in uses]
    if others := [k for k in rest if not rest[k][1] and k not in uses]:
        surplus.append(f'原文件已保留，请把不是这次交的 {len(others)} 段移出交付文件夹：{"、".join(map(said, others[:5]))}' + (' 等' if len(others) > 5 else ''))
    notes += [f'{was} 已有同名文件，原文件已保留，这次交的另存为 {now}' + ('。旧的那份不要了，就去掉 --only、加上 --clean 再跑一遍这张单子' if table is not None and a.only else '')
              for was, now in beside_old if was not in rest and (work / was).exists()]
    if untold:
        bare.append(f'{"、".join(untold[:3])}{f" 等 {len(untold)} 张" if len(untold) > 3 else ""} 已提取。这几张图有没有打码这次没记下来，软件现在查不出来，请核对画面后再用；想让软件能查，把同一条命令再跑一遍。')
    # 核对图：每段一行，左起头、中、尾，再往后是关键帧
    sheets = []
    pics = scratch / '帧'
    seen_rows = [x for x in done_rows if (x[2] or {}).get('video')]   # 只有声音的段没有画面，不进核对图
    hard = budget + (HARD - BUDGET)
    late = time.monotonic() - began > hard - 15
    if seen_rows and late:
        problems.append('这次时间不够，核对图没拼：再跑同一条命令（不会重切）就拼，或者用 look gallery 看关键帧')
    if seen_rows and not late and not linked(pics):
        pics.mkdir(exist_ok=True)
        groups = [seen_rows[i:i + 8] for i in range(0, len(seen_rows), 8)]
        cols = 3 + min(2, max(len(f) for _, _, _, f in seen_rows))
        cw = min(240, max(120, (int(ctx.get('max_width') or 1200) - 4 * cols) // cols))
        for gi, group in enumerate(groups, 1):
            cells = []
            for r, dst, got, frames in group:
                row = []
                d = got.get('dur') or (r['end'] - r['start'])
                for j, t in enumerate((min(0.1, d / 4), d / 2, max(0, d - 0.15))):
                    p = pics / f'{digest(dst.name, stamp(dst), round(t, 3), cw * 2)}.jpg'
                    if p.is_file():
                        row.append(p)
                        continue
                    left = hard - (time.monotonic() - began)
                    p, err = still(ffmpeg, dst, t, p, cw * 2, min(20, left)) if left > 3 else (p, '超时')
                    row.append(None if err else p)
                row += [work / f for f in frames[:2]]
                cells.append(row)
            dstp = scratch / f'核对_{gi}.jpg'
            dstp, err = sheet(ffmpeg, cells, dstp, cols, cw, max(3, min(60, hard - (time.monotonic() - began))))
            if not err:
                sheets.append((dstp.relative_to(work).as_posix(), [r['name'] for r, *_ in group]))
            else:
                problems.append(f'核对图 {gi} 没拼成（{err}），用 look gallery {rel_out}/关键帧 看关键帧')
    if book != before:
        try:
            saved, broken = save_book(book_path, before, book)
            if not saved:
                notes.append('切片记录没能写上，正被别的程序用着或者是链接，下次可能会重切')
            elif broken:
                notes.append(f'以前的切片记录读不全，原来那份改名留在 {broken.relative_to(work).as_posix()}，这次重新记了')
        except (OSError, ValueError, RecursionError):   # 正被占着：另存一份，读的时候认最新的
            try:
                with TempFolder(dir=scratch) as stage:
                    tmp = Path(stage) / '记录.json'
                    tmp.write_text(json.dumps(book, ensure_ascii=False, indent=1), encoding='utf-8')
                    kept_at = publish(tmp, book_path)
                notes.append(f'切片记录正被别的程序用着，这次的先另存在 {kept_at.relative_to(work).as_posix()}，下次一起认')
            except (OSError, ValueError, RecursionError):
                notes.append('切片记录没能写上，正被别的程序用着或者是链接，下次可能会重切')
    head = []
    if done_rows:
        enc_words = '、'.join(sorted(used)) if used else ''
        head.append(f'{len(done_rows)} 段在 {rel_out}/（这次切了 {made} 段' + (f'，编码 {enc_words}' if enc_words else '') + (f'，{kept} 段没变没重切' if kept else '') + '）：')
        if CPU[0] in used and not a.cpu:
            head.append('这台电脑没有能用的显卡编码，这次自动改用处理器编码切的，比显卡慢几倍。回话里跟用户提一句是处理器切的。')
    out = head + lines + [f'{"、".join(names)} 这几秒做过 {jobs}，切的时候已经一起带上了，遮住的地方还遮着。' for jobs, names in dressed.items()]
    out += sheds
    out += [f'{"、".join(names)} 照写的原因（{a.why.strip()}）没带 {jobs}，' + ('它遮的地方要是没有别的码盖着，就是原片的画面。' if '（记录读不出来）' in jobs else '那里是原片的画面。') for jobs, names in bared.items()]
    if counted and surplus:   # 用户说了要几段：多出来的没收拾完，这件活就没办成。后台切完只看得到回话的末尾，怎么收拾写在那里
        problems.append(f'文件夹里多出 {len(rest)} 段不是这次交的，怎么处理写在后面')
    if left_rows:
        if 'handoff' not in ctx:
            return '还有片段没切完，请从软件里重新发起。', 1
        files = ([a.given] if table else []) + list(dict.fromkeys(r['rel'] for r in rows))
        again = ctx['handoff']('clips', *args, files=files)
        out.insert(0, f'已完成 {len(done_rows)} 段，还剩 {len(left_rows)} 段没切（{"、".join(r["name"] for r in left_rows)}）。交给后台接着切，'
                   f"照抄 python .creator/kit/tool.py {again}" f'（切好的不会重切），有不依赖它的事先做，它切完软件会把结果发给你。')
    if unchecked:
        notes.append(f'有 {len(unchecked)} 段黑场和声音没查成（{"、".join(unchecked[:3])}），下次会补查')
    if notes:
        out.append('要看一眼：' + '；'.join(notes) + '。')
    if problems:
        out.insert(0, f'完成 {len(done_rows)} 段，还有 {len(problems)} 处没办成。' + '；'.join(problems) + '。')
    if refused:
        lost = [x for xs in refused.values() for x in xs]
        out.insert(0, f'没切：{"、".join(lost)}，一共 {len(lost)} 段' + (f'，别的 {len(done_rows)} 段切好了' if done_rows else '') + '。' + ''.join(stay) + ' '.join((f'{"、".join(xs)}：' if len(refused) > 1 else '') + why for why, xs in refused.items()))
    if bare:
        out.insert(1 if refused else 0, '先看这个：' + ' '.join(bare))
    out += [x + '。' for x in surplus]
    if removed:
        out.append(f'已按 --clean 删掉 clips 以前切的 {len(removed)} 段，连同它们的关键帧：{"、".join(removed)}。')
    for path, names in sheets:
        out.append(f'核对图 {path}：从上往下是 {"、".join(names)}，每行左起是这段的头、中、尾，再往后是关键帧。用读图工具打开看过，再交给用户。')
    if any(r['frames'] for r, *_ in done_rows):
        out.append(f'关键帧在 {rel_out}/关键帧/（宽 {KEY_W}，名字是 段名_关键帧1.jpg）。')
    if not done_rows and not left_rows and not problems and not refused:
        return '没切，单子上没有要切的段。请补好单子再切。', 1
    ok = not problems and not left_rows and not refused
    if ctx.get('emit'):
        try:
            counts = dict(checked=len(done_rows) - len(unchecked), failed=failed, unchecked=len(unchecked))
            ctx['emit']('cut', made=made, kept=kept, counts=counts, left=len(left_rows), problems=len(problems) + sum(map(len, refused.values())))
        except Exception:   # 记不上不影响回话
            pass
    return '\n'.join(out), 0 if ok else 1
