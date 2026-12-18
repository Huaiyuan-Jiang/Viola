"""clips：照一张单子从片源里切出一段段小视频（或声音），顺手抽关键帧、拼头中尾核对图、查黑场和没声音。

录音前备料（预切几段对照片段加关键帧）原来每一遍都是模型自己写切片脚本：
写、改、跑、只为换几张关键帧又把 4K 原片整批重编一遍，一遍要好几分钟；
切完还要再写脚本抽头中尾帧拼图、量规格。
这里一条命令做完，再跑同一条时起止没变的段不重切，只改了关键帧的只重抽那几张。"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
USAGE = ('用法：clips 单子.tsv [--to 交付/预切片段] [--height 720] [--only 名字,…] [--mute] [--clean] [--cpu] [--partial]；'
         '交付单子按用户要的段数和时长核对，分批切用 --partial 或 --only，仍核每段时长。'
         '只切一段：clips 片源 --range 起..止 [--name 名字] [--frames 秒,秒]。'
         '整条按段切：clips 录音 --every 55（每 55 秒一段，给听写帮手、分段核对用）。'
         '不切、只看：clips 单子.tsv --look（每段从片源取头、中、尾拼核对图，段多时每段取中间一帧；画面单子排好放上前先核一眼用它，单子里的图片也认）。'
         '单子一行一段，表头认：名字（或编号）、片源、起、止（或 长）、关键帧（片源里的秒，逗号隔开，可空）、说明（可空）；'
         '画面单子那五列（素材、从第几秒、用几秒、放在第几秒、为什么）也认。时间写秒或 分:秒。'
         '切好的放 --to/名字.mp4，关键帧放 --to/关键帧/名字_关键帧1.jpg，每段头中尾拼成核对图放 .creator/scratch/clips/。'
         '再跑同一条命令：起止没变的段不重切，只改了关键帧的只重抽那几张。'
         '例：clips .creator/scratch/片段单子.tsv --to 交付/预切片段')
ENCODERS = (('h264_nvenc', ['-preset', 'p5', '-rc', 'vbr', '-cq', '21', '-b:v', '0']),
            ('h264_qsv', ['-global_quality', '22']), ('h264_amf', ['-quality', 'quality']),
            ('h264_videotoolbox', ['-q:v', '60']),
            ('h264_mf', ['-hw_encoding', '1', '-b:v', '6M']))   # 先挨个试显卡编码（h264_mf 是 Windows 自带的 Media Foundation，只认硬件那一路）；都不行自动用处理器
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
    text = str(given or '').strip().strip('"').strip("'")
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


def plan_rows(work, a):
    """交回 [{name, src, start, end, frames, note, line}] 和单子文件（只切一段时是 None）。"""
    first = Path(str(a.given).strip().strip('"'))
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
        r = subprocess.run([ffprobe, '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,codec_name,width,height,avg_frame_rate',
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
    return {'dur': dur, 'video': bool(v), 'audio': any(s.get('codec_type') == 'audio' for s in st), 'w': (v or {}).get('width') or 0,
            'h': (v or {}).get('height') or 0, 'codec': (v or {}).get('codec_name') or next((s.get('codec_name') for s in st), ''), 'fps': fps}


def stamp(path):
    s = path.stat()
    return f'{s.st_size}:{s.st_mtime_ns}'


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


def encode(ffmpeg, r, info, out, height, mute, order, timeout):
    """切一段。回 (用的编码器, 报错)。显卡编码挨个试，解码先让 ffmpeg 自己挑硬件，不行再不用。"""
    tmp = out.with_name(out.stem + '.切片中' + out.suffix)
    base = [ffmpeg, '-hide_banner', '-nostdin', '-v', 'error', '-ss', f'{r["start"]:.3f}']
    tail = ['-t', f'{r["end"] - r["start"]:.3f}']
    deadline, last = time.monotonic() + timeout, ''
    if not info['video']:   # 只有声音：切成 wav，听写帮手、核对都能直接用
        code, last = ff(base + ['-i', str(r['abs'])] + tail + ['-vn', '-sn', '-dn', '-c:a', 'pcm_s16le', '-ar', '48000', '-y', str(tmp)], timeout)
        if code == 0 and tmp.is_file() and tmp.stat().st_size > 0:
            tmp.replace(out)
            return 'pcm', ''
        drop(tmp)
        return '', last or '切不出来'
    vf = 'format=yuv420p' if not height or info['h'] <= height else f'scale=-2:{height}:flags=lanczos,format=yuv420p'
    audio = ['-an'] if mute or not info['audio'] else ['-map', '0:a:0', '-c:a', 'aac', '-b:a', '160k']
    for enc, opts in order:
        for hw in (['-hwaccel', 'auto'], []):
            left = deadline - time.monotonic()
            if left < 2:
                return '', '超时'
            cmd = base + hw + ['-i', str(r['abs'])] + tail + ['-map', '0:v:0', '-vf', vf, '-c:v', enc, *opts] + audio + ['-sn', '-dn', '-movflags', '+faststart', '-y', str(tmp)]
            code, msg = ff(cmd, left)
            if code == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                tmp.replace(out)
                return enc, ''
            drop(tmp)
            last = msg or last
            if msg == '超时':
                return '', '超时'
    return '', last or '没有能用的编码器'


def still(ffmpeg, src, t, dst, width, timeout):
    tmp = dst.with_name(dst.stem + '.tmp.jpg')
    seek = [] if Path(src).suffix.lower() in IMAGE_EXT else ['-ss', f'{t:.3f}']   # 图片带 -ss 时 ffmpeg 8 什么都不出还回 0
    code, msg = ff([ffmpeg, '-hide_banner', '-nostdin', '-v', 'error', *seek, '-i', str(src), '-frames:v', '1',
                    '-vf', f'scale={width}:-2', '-q:v', '3', '-update', '1', '-y', str(tmp)], timeout)
    if code == 0 and tmp.is_file() and tmp.stat().st_size > 0:
        tmp.replace(dst)
        return ''
    drop(tmp)
    return msg or '取不出这一帧'


def scan(ffmpeg, path, dur, video, audio, timeout):
    """黑场和没声音：解一遍码（切好的小片子，一两秒）。回要提醒的话。"""
    cmd = [ffmpeg, '-hide_banner', '-nostdin', '-v', 'info', '-i', str(path)]
    cmd += ['-vf', 'blackdetect=d=0.2:pix_th=0.10'] if video else ['-vn']
    cmd += ['-af', 'silencedetect=n=-50dB:d=1'] if audio else ['-an']
    try:
        proc = subprocess.Popen(cmd + ['-f', 'null', '-'], stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=HIDE)
    except OSError:
        return []
    try:
        _, err = proc.communicate(timeout=max(1, timeout))
    except subprocess.TimeoutExpired:
        stop(proc)
        return ['没来得及查黑场和声音']
    text = err.decode('utf-8', 'replace')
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
        return '没有能拼的图'
    if k == 1:
        graph = ';'.join(filters) + ';[c0]copy[o]'
    else:
        graph = ';'.join(filters) + ';' + ''.join(f'[c{i}]' for i in range(k)) + f'xstack=inputs={k}:layout={"|".join(layout)}:fill=0x101010[o]'
    tmp = dst.with_name(dst.stem + '.tmp.jpg')
    code, msg = ff([ffmpeg, '-hide_banner', '-nostdin', '-v', 'error'] + inputs + ['-filter_complex', graph, '-map', '[o]', '-frames:v', '1', '-q:v', '3', '-y', str(tmp)], timeout)
    if code == 0 and tmp.is_file():
        tmp.replace(dst)
        return ''
    drop(tmp)
    return msg or '拼不出来'


def load_book(path):
    """记录.json 在草稿区，成员也能改：只当「上次切了什么、切完的大小和修改时间」来比对，不拿里面写的路径去删任何东西。
    读不出、套得太深、不是字典的条目都当没有。"""
    try:
        if not path.is_file() or linked(path):
            return {}
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(raw, dict):
        return {}
    book = {}
    for k, v in raw.items():
        if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get('stamp'), str):
            frames = v.get('frames') if isinstance(v.get('frames'), dict) else {}
            v['frames'] = {fk: fv for fk, fv in frames.items() if isinstance(fk, str) and isinstance(fv, dict) and isinstance(fv.get('stamp'), str)}
            book[k] = v
    return book


def own_files(folder, pattern):
    """folder 里直接放着的、名字合 pattern 的真文件（不进子文件夹、不认链接）。删什么只从这里挑。"""
    if not folder.is_dir() or linked(folder):
        return []
    return [p for p in folder.glob(pattern) if p.parent == folder and p.is_file() and not linked(p)]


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
            jpg = pics / f'{digest(r["rel"], stamp(r["abs"]), round(t, 3), cw * 2)}.jpg'
            if not jpg.is_file():
                if left < 3 or still(ffmpeg, r['abs'], t, jpg, cw * 2, min(20, left)):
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
        err = sheet(ffmpeg, cells[k:k + per], dst, cols, cw, max(3, min(60, left))) if left > 5 else '时间不够'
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
    if not args or args[0] in ('-h', '--help', 'help') or any(x in ('-h', '--help') for x in args):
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
        rows, problems, table = plan_rows(work, a)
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
    extras = []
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
        if count and not partial and (named is None or named == folder):
            planned = {(r['name'] + ('.mp4' if infos[r['rel']]['video'] else '.wav')).casefold() for r in rows}
            extras = [p for p in own_files(out_dir, '*') if p.suffix.lower() in ('.mp4', '.mov', '.mkv', '.webm', '.m4v', '.wav')
                      and p.name.casefold() not in planned and not re.search(r'预览|480p', p.stem)]
    out_dir.mkdir(parents=True, exist_ok=True)
    keys_dir = out_dir / '关键帧'
    if os.path.lexists(keys_dir) and linked(keys_dir):
        return f'没切：{keys_dir.relative_to(work).as_posix()} 是链接或目录联接，不往里写。', 1
    scratch.mkdir(parents=True, exist_ok=True)
    book_path = scratch / '记录.json'
    book = load_book(book_path)
    rel_out = out_dir.relative_to(work).as_posix()
    for left in [*out_dir.glob('*.切片中.*'), *(keys_dir.glob('*.tmp.jpg') if keys_dir.is_dir() and not linked(keys_dir) else [])]:
        if left.is_file() and not linked(left):
            drop(left)   # 上次超时留下的半截文件
    # 显卡编码挨个试，都不成自动改用处理器编码（不再要用户同意、加 --cpu；没有独立显卡的电脑也切得了）。--cpu 照旧只用处理器
    order = [CPU] if a.cpu else [*ENCODERS, CPU]
    lines, notes, done_rows, left_rows, made, kept, used = [], [], [], [], 0, 0, set()
    pace = 0.5   # 起步按每秒片源 0.5 秒估；切完一段就换成这台机器的实际速度（4K 片源常常要 1.5 秒以上）
    for r in rows:
        info = infos[r['rel']]
        ext = '.mp4' if info['video'] else '.wav'
        dst = out_dir / (r['name'] + ext)
        rel = dst.relative_to(work).as_posix()
        want = digest(r['rel'], stamp(r['abs']), round(r['start'], 3), round(r['end'], 3), height, a.mute, a.cpu)
        if os.path.lexists(dst) and linked(dst):
            problems.append(f'{r["where"]}：{rel} 是链接，不往里写')
            continue
        old = book.get(rel) or {}
        fresh = old.get('want') == want and dst.is_file() and old.get('stamp') == stamp(dst)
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
            enc, err = encode(ffmpeg, r, info, dst, height, a.mute, order, budget - spent)
            if enc and work_units > 0:
                pace = (time.monotonic() - t_enc) / work_units   # 这台机器上切一秒片源（按 1080p 折算）实际要几秒
            if not enc:
                if err == '超时':
                    left_rows.append(r)
                else:
                    problems.append(f'{r["where"]}（{r["name"]}）没切成：{err}' + ('。显卡编码和处理器编码 libx264 都没切成，告诉用户这台电脑的 ffmpeg 可能不完整，换一个完整版再切。' if info['video'] else ''))
                continue
            used.add(enc)
            if enc in dict(ENCODERS) or enc == CPU[0]:
                order = [o for o in order if o[0] == enc] + [o for o in order if o[0] != enc]
            got = probe(ffprobe, dst)
            if not got or not got.get('dur') or not (got.get('video') or got.get('audio')):
                problems.append(f'{dst.name} 切完读不到有效片段，请检查片源后重切这段')
                continue
            warn = scan(ffmpeg, dst, got.get('dur', 0), got.get('video'), got.get('audio'), max(5, budget - (time.monotonic() - began)))
            book[rel] = {'want': want, 'stamp': stamp(dst), 'probe': got, 'warn': warn, 'frames': (old.get('frames') if old.get('want') == want else {}) or {}}
            made += 1
        else:
            kept += 1
        rec = book[rel]
        got, warn = rec.get('probe') or {}, list(rec.get('warn') or [])
        # 关键帧：只抽变了的；这段从前抽过、这次单子上没有的，删掉自己抽的那几张
        frames_now, fr_book = {}, rec.get('frames') or {}
        if r['frames']:
            keys_dir.mkdir(exist_ok=True)
        for k, t in enumerate(r['frames'], 1):
            jpg = keys_dir / f'{r["name"]}_关键帧{k}.jpg'
            jrel = jpg.relative_to(work).as_posix()
            fw = digest(r['rel'], stamp(r['abs']), round(t, 3), KEY_W)
            if fr_book.get(jrel, {}).get('want') == fw and jpg.is_file() and fr_book[jrel].get('stamp') == stamp(jpg):
                frames_now[jrel] = fr_book[jrel]
                continue
            if os.path.lexists(jpg) and linked(jpg):
                problems.append(f'{jrel} 是链接，没抽')
                continue
            err = still(ffmpeg, r['abs'], t, jpg, KEY_W, max(5, budget + 20 - (time.monotonic() - began)))
            if err:
                problems.append(f'{r["name"]} 关键帧 {fmt(t)} 秒没抽成：{err}')
                continue
            frames_now[jrel] = {'want': fw, 'stamp': stamp(jpg), 't': t}
        for jp in own_files(keys_dir, f'{glob_safe(r["name"])}_关键帧*.jpg'):
            jrel = jp.relative_to(work).as_posix()
            if jrel not in frames_now and jrel in fr_book and fr_book[jrel].get('stamp') == stamp(jp):
                drop(jp)   # clips 自己抽的、没被动过、这次单子上没有了
        rec['frames'] = frames_now
        outside = [t for t in r['frames'] if not (r['start'] - 0.01 <= t <= r['end'] + 0.01)]
        if outside:
            warn.append(f'关键帧 {"、".join(map(fmt, outside))} 秒不在这段（{fmt(r["start"])} 到 {fmt(r["end"])}）里')
        want_dur = r['end'] - r['start']
        if got.get('dur') and abs(got['dur'] - want_dur) > 0.15:
            problems.append(f'{dst.name} 切出来 {fmt(got["dur"])} 秒，单子上是 {fmt(want_dur)} 秒')
        spec = (f'{got.get("w")}×{got.get("h")}，' if got.get('video') else '') + ('有声音' if got.get('audio') else '没有声音')
        size = dst.stat().st_size if dst.is_file() else 0
        lines.append(f'- {dst.name}  {r["rel"]} 的 {fmt(r["start"])} 到 {fmt(r["end"])} 秒，{fmt(got.get("dur") or want_dur)} 秒，{spec}，{size_words(size)}'
                     + (f'；关键帧 {len(frames_now)} 张' if frames_now else '') + ('（没变，没重切）' if fresh else ''))
        if warn:
            notes.append(f'{r["name"]}：' + '；'.join(warn))
        done_rows.append((r, dst, got, sorted(frames_now)))
    # 单子上没有了、但是 clips 从前切到这个文件夹的
    current = {d.relative_to(work).as_posix() for _, d, _, _ in done_rows} | {r_['name'] for r_ in left_rows}
    stale = sorted(p.relative_to(work).as_posix() for p in own_files(out_dir, '*.mp4') + own_files(out_dir, '*.wav')
                   if p.relative_to(work).as_posix() not in current and p.stem not in current
                   and book.get(p.relative_to(work).as_posix(), {}).get('stamp') == stamp(p))
    if table is None or a.only or a.partial:
        stale = []
    removed = []
    if stale and a.clean and not problems and not left_rows:
        for p in own_files(out_dir, '*.mp4') + own_files(out_dir, '*.wav'):
            k = p.relative_to(work).as_posix()
            if k not in stale or book.get(k, {}).get('stamp') != stamp(p):
                continue
            frames = book[k].get('frames') or {}
            for jp in own_files(keys_dir, f'{glob_safe(p.stem)}_关键帧*.jpg'):
                j = jp.relative_to(work).as_posix()
                if j in frames and frames[j].get('stamp') == stamp(jp):
                    drop(jp)
            drop(p)
            if not p.exists():
                removed.append(k)
                book.pop(k, None)
        stale = [k for k in stale if k not in removed]
    # 核对图：每段一行，左起头、中、尾，再往后是关键帧
    sheets, used_pics = [], set()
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
                    used_pics.add(p)
                    if p.is_file():
                        row.append(p)
                        continue
                    left = hard - (time.monotonic() - began)
                    row.append(p if left > 3 and not still(ffmpeg, dst, t, p, cw * 2, min(20, left)) else None)
                row += [work / f for f in frames[:2]]
                cells.append(row)
            dstp = scratch / f'核对_{gi}.jpg'
            err = sheet(ffmpeg, cells, dstp, cols, cw, max(3, min(60, hard - (time.monotonic() - began))))
            if not err:
                sheets.append((dstp.relative_to(work).as_posix(), [r['name'] for r, *_ in group]))
            else:
                problems.append(f'核对图 {gi} 没拼成（{err}），用 look gallery {rel_out}/关键帧 看关键帧')
        for old in own_files(pics, '*.jpg'):
            if old not in used_pics:
                drop(old)
    tmp = book_path.with_suffix('.tmp')
    tmp.write_text(json.dumps(book, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(book_path)
    head = []
    if done_rows:
        enc_words = '、'.join(sorted(used)) if used else ''
        head.append(f'{len(done_rows)} 段在 {rel_out}/（这次切了 {made} 段' + (f'，编码 {enc_words}' if enc_words else '') + (f'，{kept} 段没变没重切' if kept else '') + '）：')
        if CPU[0] in used and not a.cpu:
            head.append('这台电脑没有能用的显卡编码，这次自动改用处理器编码切的，比显卡慢几倍。回话里跟用户提一句是处理器切的。')
    out = head + lines
    extras = [p for p in extras if p.exists()]
    if extras:
        problems.append(f'原文件已保留，请把单子外的 {len(extras)} 段移出交付目录（{"、".join(p.name for p in extras[:5])}）')
    if left_rows:
        again = ' '.join(x if x and not any(c.isspace() for c in x) else f'"{x}"' for x in args)
        out.insert(0, f'已完成 {len(done_rows)} 段，还剩 {len(left_rows)} 段没切（{"、".join(r["name"] for r in left_rows)}）。交给后台接着切，'
                   f"照抄 python .creator/kit/tool.py later '@clips' {again}" f'（切好的不会重切），有不依赖它的事先做，它切完软件会把结果发给你。')
    if notes:
        out.append('要看一眼：' + '；'.join(notes) + '。')
    if problems:
        out.insert(0, f'完成 {len(done_rows)} 段，还有 {len(problems)} 处没办成。' + '；'.join(problems) + '。')
    if stale:
        out.append(f'{rel_out}/ 里还有 clips 从前切的、这张单子上已经没有的：{"、".join(Path(k).name for k in stale)}。不要了就在命令后面加 --clean 删掉（只删 clips 自己切的）。')
    if removed:
        out.append(f'按 --clean 删了从前切的 {"、".join(Path(k).name for k in removed)}（连同它们的关键帧）。')
    for path, names in sheets:
        out.append(f'核对图 {path}：从上往下是 {"、".join(names)}，每行左起是这段的头、中、尾，再往后是关键帧。用读图工具打开看过，再交给用户。')
    if any(r['frames'] for r, *_ in done_rows):
        out.append(f'关键帧在 {rel_out}/关键帧/（宽 {KEY_W}，名字是 段名_关键帧1.jpg）。')
    if not done_rows and not left_rows and not problems:
        return '没切，单子上没有要切的段。请补好单子再切。', 1
    ok = not problems and not left_rows
    if ctx.get('emit'):
        try:
            ctx['emit']('cut', made=made, kept=kept, left=len(left_rows), problems=len(problems))
        except Exception:   # 记不上不影响回话
            pass
    return '\n'.join(out), 0 if ok else 1
