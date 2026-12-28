"""look 的插件入口。所有产物在 ctx.work 内，默认在草稿目录。"""
import argparse
import hashlib
import concurrent.futures
import contextvars
import json
import re
import sys
import math
import os
import stat
import struct
import time
import uuid
from pathlib import Path
from . import audio, clock, media, traced, video, jobs

BLIND = [
    '只取指定时间，未抽到的画面没有查过。没有文字识别，小角标请用 --box br,0.2 取角落放大。',
    '附带的黑、平色、突变、静止提示只看缩到 256x144 的亮度，只能当线索。',
    '只在一小块里慢慢动的画面可能被当成定格；没报问题不能说明没有问题。',
    '本插件不做整片扫描，不能给出完整切点或定格清单。',
]
REMINDER = '用你的读图工具打开上面的图才算看过。'
SHEET_HEIGHT = 1400   # 拼图整张默认最高多少像素：竖屏片子只限宽时拼出比宽高出一大截的图，MiniMax 读这一张单步慢好几倍
MAX_COLS = 8   # 拼图最多几列：不写 --cols 时默认 4 列，竖屏片子 4 列放不下就自己换列数
SHEET_WIDTH = 1200   # 拼图整张默认最宽多少像素：MiniMax 看图要 1200 以内，Claude 收图也会缩到 1568 上下
COMPACT = ('frames', 'sheet', 'overview')   # 默认只回几行人话的命令，逐格数字写进文件；加 --json 打印全部 JSON
def foreground(ctx):
    """这一次前台最多做几秒：FOREGROUND，核心按底座给了 ctx['foreground_s'] 就取 min(FOREGROUND, foreground_s - 5)，最少 10 秒
    （MiniMax Code 一条命令 60 秒就转后台，look 前台做 100 秒会被截走、引出轮询）。"""
    given = (ctx or {}).get('foreground_s')
    if isinstance(given, (int, float)) and not isinstance(given, bool) and math.isfinite(given):
        return max(10, min(FOREGROUND, given - 5))
    return FOREGROUND


FOREGROUND = 100   # 前台一次最多做几秒（插件约定两分钟内回话）；集成测试在很忙的机器上放宽它
FOREGROUND_S = 60   # 估计耗时超过它就转后台：前台总时限 100 秒，留出拼图和余量
HEAVY_S = 4   # 最慢的片子（4K、HEVC）取一格按几秒算
SLOW_WAIT = 90   # 按估计耗时转后台时，这条命令先等它几秒：快的当场就回图（OpenCode 的命令 118 秒被杀，前台时限 100 秒）
LATE = 0.25   # 画面比片子起点晚开始超过这么多秒才挪到第一帧、才说一句；AAC 前导、B 帧延迟那零点零几秒照旧
AUDIO = {'.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma'}

def plain(message):
    """argparse 的英文报错换成一句人话（比如 look gallery --format jpg 回 unrecognized arguments，cut export 回 the following arguments are required）。"""
    m = re.search(r'the following arguments are required: (.*)', message)
    if m:
        return '少写了 ' + '、'.join(x.strip() for x in m[1].split(','))
    m = re.search(r'unrecognized arguments: (.*)', message)
    if m:
        return f'不认识 {m[1].strip()}'
    m = re.search(r'argument (\S+): invalid choice: (\S+)', message)
    if m:
        return f'{m[1].split("/")[0]} 写的 {m[2]} 不是能用的那几种'
    m = re.search(r'argument (\S+): expected one argument', message)
    if m:
        return f'{m[1].split("/")[0]} 后面要跟一个值（以 - 开头的值写成 {m[1].split("/")[0]}=-…）'
    m = re.search(r'argument (\S+): invalid (\w+) value: (\S+)', message)
    if m:
        return f'{m[1].split("/")[0]} 写的 {m[3]} 不是{"整数" if m[2] == "int" else "数"}'
    return '写法不对'


class Parser(argparse.ArgumentParser):
    def _parse_optional(self, arg_string):
        if len(arg_string) > 1 and arg_string[0] == '-' and arg_string[1].isdigit():
            return None
        return super()._parse_optional(arg_string)

    def error(self, message):
        raise media.LookError('参数不对：' + plain(message) + '。用 look help 看写法。')


def parser():
    p = Parser(prog='look', add_help=False)
    sub = p.add_subparsers(dest='cmd', required=True, parser_class=Parser)
    sub.add_parser('probe').add_argument('src')   # 文件夹、通配、几个文件走 probe_many
    o = sub.add_parser('overview', add_help=False)
    o.add_argument('src')
    o.add_argument('--out')
    o.add_argument('--every', type=int)
    o.add_argument('--format', choices=['jpg', 'png'])   # 总览图固定存 jpg；照 sheet 的写法带上也认
    o.add_argument('--json', action='store_true')
    for name in ('frames', 'sheet', 'edges', 'listen'):
        a = sub.add_parser(name, add_help=False)
        a.add_argument('src')
        a.add_argument('--out')
        if name == 'listen':
            a.add_argument('--range')
            a.add_argument('--stream', type=int, default=0)
            a.add_argument('--tp-limit', type=float)
            a.add_argument('--silence-min', type=float, default=0.3)   # 静音最短多少秒才列出来；口播的句间缝 0.1 到 0.2 秒，要看得见就调小
            a.add_argument('--silence-db', type=float, default=-50.0)
            a.add_argument('--no-export', action='store_true')
            a.add_argument('--no-plots', action='store_true')
            a.add_argument('--no-character', action='store_true')
            a.add_argument('--ref')
            a.add_argument('--ref-range')
            continue
        a.add_argument('--width', '--tile-width', type=int, default=960)
        a.add_argument('--box')
        if name in ('frames','sheet'):
            a.add_argument('--ruler', action='store_true')
        a.add_argument('--format', choices=['png','jpg'])   # 不写：单张图 png，拼图 jpg
        a.add_argument('--cols', type=int)   # 不写：默认 4 列，竖屏的放不下就换成格子最大的列数
        a.add_argument('--sheet-width', type=int, default=SHEET_WIDTH)
        if name == 'edges':
            a.add_argument('--n', type=int, default=8)
            a.add_argument('--head', action='store_true')
        else:
            a.add_argument('--at', nargs='+')
            a.add_argument('--sheet', action='store_true')
            a.add_argument('--range')
            a.add_argument('--n', type=int)   # --range 不写就是 12 格；--at 写成区间时按 16 格
            a.add_argument('--json', action='store_true')
    return p


def inside(work, value):
    """--out 写到哪：和读文件同一把尺，落到工作目录外、路上有链接或目录联接、在 .creator 里（scratch 除外）都不写。"""
    return source_of(work, value, '输出位置', '写')


def own_folder(work, value):
    """核心给的草稿文件夹（ctx['scratch']，无头那边是 .creator/headless/scratch）：软件自己定的，不按成员给的路径那把尺拦 .creator，
    只要求真实位置在工作目录里面。"""
    path = (work / value).resolve()
    if not path.is_relative_to(work):
        raise media.LookError('输出位置必须在工作目录里面，请改成草稿内的相对路径。')
    return path


def linked(path):
    """这个路径本身（不跟过去）是符号链接或 Windows 目录联接（「挂载点」重解析标记，Python 3.11 没有 isjunction 也认得）。
    不看 0x400 那一位：OneDrive 按需下载的占位文件也有它，会误拦。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, 'st_reparse_tag', 0) == 0xA0000003   # IO_REPARSE_TAG_MOUNT_POINT


def source_of(work, value, what='要看的文件', verb='读'):
    """读的文件只认工作目录里的真实文件：落到工作目录外（绝对路径、..）、路上任何一层是链接或目录联接、
    真实位置跑出项目、带 NTFS 流名、落进 .creator（.creator/scratch 除外）都不读。交回解析后的路径。"""
    given = Path(str(value))
    if '\x00' in str(value) or any(':' in part for part in given.parts[1 if given.drive else 0:]):
        raise media.LookError(f'{what}必须在工作目录里面，请写相对工作目录的路径。')
    joined = Path(os.path.normpath(work / given))
    if not joined.is_relative_to(work):
        raise media.LookError(f'{what}必须在工作目录里面，请写相对工作目录的路径；项目外的片源请先用 sources add 接进项目。')
    here = work
    for part in joined.relative_to(work).parts:
        here = here / part
        if not os.path.lexists(here):
            break
        if linked(here):
            raise media.LookError(f'{what}的路径上有链接或目录联接，look 不跟过去{verb}。请用户把真文件放进项目，或者用 sources add 接进来。')
    real = joined.resolve()
    if not real.is_relative_to(work):
        raise media.LookError(f'{what}必须在工作目录里面，请写相对工作目录的路径。')
    rel = real.relative_to(work).parts
    if rel and rel[0].lower() == '.creator' and not real.is_relative_to((work / '.creator' / 'scratch').resolve()):
        raise media.LookError(f'{what}是软件自己的内部文件（.creator 里面），look 不{verb}。')
    return real


def file_entry(path, kind, **extra):
    p = Path(path)
    item = dict(path=p.as_posix(), kind=kind, bytes=p.stat().st_size, **extra)
    if p.suffix in ('.png', '.jpg'):
        if p.suffix == '.png':
            w,h = struct.unpack('>II',p.read_bytes()[16:24])
        else:
            d = media.ffprobe_json(['-show_streams',str(p)])['streams'][0]
            w,h = d['width'],d['height']
        item.update(width=w,height=h)
    return item


def tell(a, text):
    """记一句要在回话里说的话（默认回话里逐句列出，--json 时放进 notes）。"""
    said = vars(a).setdefault('notes', [])
    if text not in said:
        said.append(text)


def times(a, info):
    span, n, ts = a.range, a.n, None
    if a.at and any('..' in part for part in a.at):   # --at 0..320：照 --range 0..320 --n 16 取，回话里说一句
        if a.range or len(a.at) != 1 or ',' in a.at[0]:
            raise media.LookError('--at 只写秒数，例如 --at 10,30,50。要在一段里均匀取格，写 --range 0..320 --n 16。')
        span, n = a.at[0], 16 if a.n is None else a.n
        tell(a, f'--at 只写秒数，这次已按 --range {span} --n {n} 取。在一段里均匀取格请直接这样写。')
    elif a.at:
        ts = [t for part in a.at for t in media.parse_times(part,info['duration'])]
    if ts is None:
        if not span:
            raise media.LookError('请给 --at 秒数，或 --range 起点..终点 --n 格数。')
        n = 12 if n is None else n
        lo, hi = media.parse_range(span,info['duration'])
        first = (info['video'].get('start_time') or 0) - (info.get('start_time') or 0)   # 画面比声音晚开始时，区间从第一帧起
        if lo < first < hi and first - lo > LATE:
            lo = first
            tell(a, f'这段片子的画面从第 {secs(first)} 秒才开始，区间已改从 {secs(first)} 秒取。')
        if not 1 <= n <= 24:
            raise media.LookError('--n 要在 1 到 24 之间，请分批取图。')
        hi = min(hi,info['duration']) - 1/(info['video']['fps'] or 25)
        if hi < lo:   # 说出片长
            raise media.LookError(f'这个文件只有 {secs(info["duration"])} 秒，--range {span} 落在结尾以后（或者不到一帧），没有可取的帧。改成结尾以内的一段。')
        ts = [lo+(hi-lo)*k/max(1,n-1) for k in range(n)]
    if not ts:
        raise media.LookError('时间点不能为空，请写秒数，例如 --at 10,30,50。')
    dur, step = info['duration'], 1 / ((info.get('video') or {}).get('fps') or 25)
    at_end = [t for t in ts if math.isfinite(t) and dur <= t <= dur + step + 1e-6]
    if at_end:   # 正好写到片尾：取最后一帧
        last = max(0.0, dur - step)
        ts = [last if t in at_end else t for t in ts]
        tell(a, f'{"、".join(secs(t) for t in dict.fromkeys(at_end))} 秒就是片尾（片长 {secs(dur)} 秒），已改取最后一帧（{secs(round(last, 3))} 秒）。')
    bad = [t for t in ts if not math.isfinite(t) or not 0 <= t < dur]
    if bad:
        raise media.LookError(f'这几个时间点不在片长以内：{"、".join(secs(t) if math.isfinite(t) else str(t) for t in bad)}（这个文件从 0 秒到 {secs(dur)} 秒；负数是从片尾往前数）。'
                              '改掉这几个再取；片尾那几帧用 look edges 文件 看。')
    if len(ts) > 240:
        raise media.LookError('每次最多 240 个时间点，请分批取图。')
    return ts


def sheet_cols(n, asked, want, wide, tall, ratio):
    """拼图几列：写了 --cols 照写的；没写默认 4 列，4 列拼出来高过 tall（竖屏片子常见）就换成格子最大的那种列数，最多 MAX_COLS 列。
    竖屏 --n 24 照 4 列要拼 6 行，超高报错；6 列 4 行每格还有 190 多像素宽。"""
    top = max(1, min(n, MAX_COLS, (wide + 4) // 6))
    if asked:
        return max(1, min(asked, top))

    def tile(c):   # c 列时每格能有多宽（宽、高两头都要放得下）
        rows = math.ceil(n / c)
        return min(video.tile_width_for(c, wide, want), (tall - 4 * (rows - 1)) / rows / ratio)
    first = min(4, top)
    rows = math.ceil(n / first)
    if rows * video.tile_width_for(first, wide, want) * ratio + 4 * (rows - 1) <= tall:
        return first
    return max(range(1, top + 1), key=lambda c: (tile(c), -c))


def mislabeled(work, scratch, path, cap):
    """扩展名和内容对不上的图片：出一张格式对的缩小图放草稿区，回一句话（文件、扩展名、实际格式、看哪张）；对得上回空串。
    扩展名写错的参考图（写着 .png 其实是 JPEG），有的读图工具会直接拒收，模型就看不到参考图。"""
    wrong = media.wrong_extension(path)
    if not wrong:
        return ''
    from . import masked
    masked.safe(work, path, 0, .001, '纠正图片格式', media.LookError)
    ext, real = wrong
    rel = Path(path).resolve().relative_to(work).as_posix()
    fmt = 'jpg' if real == 'JPEG' else 'png'
    out = own_folder(work, str(scratch / ('look_' + uuid.uuid4().hex[:12])))
    out.mkdir(parents=True)
    dest = out / f'{Path(path).stem[:40]}_看图.{fmt}'
    code, _, _ = media.ffmpeg(['-i', str(path), '-vf', f"scale='min(iw,{max(2, min(1200, cap))})':-2:flags=lanczos" + (',format=yuvj420p' if fmt == 'jpg' else ''),
                               '-frames:v', '1', *(['-q:v', '3'] if fmt == 'jpg' else []), '-y', str(dest)])
    if code != 0 or not dest.is_file():
        return f'{rel} 的扩展名是 {ext}，实际是 {real} 图片，有的读图工具会拒；用 look frames {rel} 出一张格式对的看。'
    traced.keep(work, dest, [(path, 0)], '缩图')
    return f'{rel} 的扩展名是 {ext}，实际是 {real} 图片，有的读图工具会拒，给你出了一张格式对的：{dest.resolve().relative_to(work).as_posix()}，看这张就行。'


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def samples(work, files, facts):
    """只记取到的帧和可供试听的片段。是否打开由审片员的工具回执另证。"""
    for f in files:
        kind = f['kind']
        if kind not in ('image', 'sheet', 'overview', 'audio'):
            continue
        row = dict(path=f['path'], sha=digest(work / f['path']))
        if kind == 'audio':
            seg = facts['segment']
            row['audio'] = [seg['start'], seg['end']]
        elif kind == 'overview':
            row['approx'] = f['sample_times']
        else:
            row['frames'] = [f['time']] if kind == 'image' else [x['time'] for x in f['tiles']]
        yield row
    if files and facts.get('frames'):
        folder = Path(files[0]['path']).parent
        known = {f['path'] for f in files}
        for frame in facts['frames']:
            for key in ('raw', 'review'):
                name = frame.get(key)
                if name and Path(name).name == name:
                    rel = (folder / name).as_posix()
                    if rel not in known and (work / rel).is_file():
                        known.add(rel)
                        yield dict(path=rel, sha=digest(work / rel), frames=[frame['actual_time']])


def picture_copy(a, info, work, scratch, cap, emit=None):
    """look frames 图片 [--width 800] [--box …]：一张不超过 --width 和 max_width 宽的小图（--box 先裁一块），放草稿区，回原图尺寸和小图路径。"""
    v = info.get('video') or {}
    w, h = v.get('width'), v.get('height')
    if not w or not h:
        raise media.LookError('读不出这张图的大小，用读图工具直接打开看。')
    box = video.parse_box(a.box, info)
    fmt = a.format or 'jpg'
    wide = max(2, min(a.width, cap))
    out = own_folder(work, str(scratch / ('look_' + uuid.uuid4().hex[:12])))
    out.mkdir(parents=True)
    dest = out / f'{Path(a.src).stem[:40]}_小.{fmt}'
    crop = f'crop={box[2]}:{box[3]}:{box[0]}:{box[1]},' if box else ''
    code, _, err = media.ffmpeg(['-i', a.src, '-vf', f"{crop}format=gbrap,premultiply=inplace=1,format=gbrp,scale='min(iw,{wide})':-2:flags=lanczos,format=yuvj420p" if fmt == 'jpg' else f"{crop}scale='min(iw,{wide})':-2:flags=lanczos",
                                 '-frames:v', '1', *(['-q:v', '3'] if fmt == 'jpg' else []), '-y', str(dest)])
    if code != 0 or not dest.is_file():
        raise media.LookError(f'这张图缩不了（{err.strip()[:120]}），用读图工具直接打开看。')
    got = media.probe(str(dest)).get('video') or {}
    traced.keep(work, dest, [(a.src, 0)], '缩图')
    rel = lambda p: Path(p).resolve().relative_to(work).as_posix()   # noqa: E731
    if getattr(a, 'ruler', False):
        from . import guides
        with_grid = out / 'ruler.jpg'
        facts = guides.inspect(dest, box or (0, 0, w, h), with_grid)
        traced.keep(work, with_grid, [(a.src, 0)], '缩图')
        facts.update(source=rel(a.src), original=rel(dest), ruler=rel(with_grid))
        (out/'facts.json').write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding='utf8')
        if callable(emit):
            emit('evidence', command='ruler', source=rel(a.src), files=[rel(dest), rel(with_grid)])
        if a.json:
            return json.dumps(facts, ensure_ascii=False)
        return (f'原图 {w}×{h}。未加标注的缩图 {rel(dest)}，原图像素刻度 {rel(with_grid)}。'
                f'构图数字 {rel(out/"facts.json")}。{facts["state"]}。框按原图左上右下写。'
                + (str(facts.get('boxes')) if facts.get('boxes') else ''))
    if callable(emit) and not box:
        emit('evidence', command='resize', source=rel(a.src), original=digest(a.src),
             files=[rel(dest)], resized=digest(dest))
    wrong = media.wrong_extension(a.src)
    return (f'{rel(a.src)} 是图片，原图 {w}×{h}' + (f'，裁了 {a.box} 那一块' if box else '') + f'；缩小的一张：{rel(dest)}（{got.get("width")}×{got.get("height")}）。'
            + (f'原文件扩展名是 {wrong[0]}，实际是 {wrong[1]} 图片，有的读图工具会拒，看这张缩小的就行。' if wrong else '')
            + '用读图工具打开这张就行；要看细处加 --box 裁一块（比如 --box br,0.3），一堆图片用 look gallery 文件夹 拼成总览看。')


def remember(work, out, src, facts, files):
    """取出来的每张图是 src 的第几秒：单帧、秒数标注图、刻度图各记自己那一秒，拼图和总览记里面每一格的秒数。
    记的是这一帧自己的时间，不是回话里念的三位小数；只给登记用的那几个数在这里取走，不进回话。"""
    frames = facts.get('frames') or []
    seen = []
    for f in frames:
        exact, inside = f.pop('exact_time', f['actual_time']), f.pop('masked_time', None)
        seen.append((src, exact, f.get('requested_time')) if inside is None else (work / f['masked'], *inside))   # 这一格换成了遮好的画面：来历记那一份成片，不记原片
    left, done = iter(seen), set()
    for f in files:
        kind = f.get('kind')
        rows = ([next(left, (src, f['time']))] if kind == 'image' else [next(left, (src, x['time'])) for x in f['tiles']] if kind == 'sheet' else
                [t if isinstance(t, tuple) else (src, t) for t in f.pop('real', None) or f['sample_times']] if kind == 'overview' else [])
        if rows:
            traced.keep(work, f['path'], rows, '取图')
            done.add(Path(f['path']).name)
    for f, row in zip(frames, seen):
        for name in {f.get('raw'), f.get('review')} - {None} - done:
            if (out / name).is_file():
                traced.keep(work, out / name, [row], '取图')


def picture(a, info, out, cap):
    if not info.get('video'):
        raise media.LookError('这个文件没有视频流，请用 listen 取声音。')
    wide = getattr(a, 'sheet_width', SHEET_WIDTH)
    if a.width < 2 or not (a.cols is None or 1 <= a.cols <= MAX_COLS) or wide < 2:
        raise media.LookError(f'图片宽、拼图宽至少为 2，列数在 1 到 {MAX_COLS} 之间。')
    sheet_cap = min(cap, wide)
    sheet_tall = max(2, SHEET_HEIGHT * sheet_cap // SHEET_WIDTH)
    groups = []
    if a.cmd == 'edges':
        if not 1 <= a.n <= 24:
            raise media.LookError('片尾每次取 1 到 24 帧，请减小 --n。')
        origin = info['start_time']
        end = info['duration']
        tail = [t-origin for t in media.video_frame_times(a.src,max(0,end+origin-4),end+origin+1,info['video'].get('index'))]
        if not tail:
            raise media.LookError('读不到片尾帧，请检查文件是否完整。')
        groups.append(('tail',tail[-a.n:]))
        if a.head:
            head = [t-origin for t in media.video_frame_times(a.src,origin,origin+4,info['video'].get('index'))][:a.n]
            if not head:
                raise media.LookError('读不到片头帧，请检查文件。')
            groups.insert(0,('head',head))
    else:
        ts = times(a,info)
        groups = [('frames',ts)] if a.cmd=='frames' and not a.sheet else [(f'sheet_{i//24+1}',ts[i:i+24]) for i in range(0,len(ts),24)]
    box = video.parse_box(a.box,info)
    if box and a.cmd == 'frames' and not a.sheet:   # 说清这一块放大了几倍
        wide = min(a.width, cap)
        tell(a, f'只看了 {a.box} 那一块（原画面里 {box[2]}×{box[3]} 像素），放大到 {wide} 宽，约 {wide / box[2]:.1f} 倍。')
    files, facts = [], []
    missed = None if a.cmd == 'edges' else []   # 到时限没取到的时间；片头片尾照旧整组取
    for name, ts in groups:
        if missed:   # 前面一张已经到时限，后面整张都不取
            missed.extend(ts)
            continue
        if name == 'frames':
            for path, f in video.frames_cmd(a.src,info,ts,str(out),min(a.width,cap),box,a.format or 'png',1,missed=missed,project=getattr(a, 'project', None)):
                from . import guides
                f['raw'] = Path(path).name
                if getattr(a, 'ruler', False):
                    target = Path(path).with_suffix('.ruler.jpg')
                    f['composition'] = guides.inspect(path, box or (0, 0, info['video']['width'], info['video']['height']), target)
                    f['ruler'] = f['review'] = target.name
                    tell(a, f'原图像素刻度 {target.name}。{f["composition"]["state"]}。')
                else:
                    try:
                        f['review'] = guides.stamp(path, f['actual_time'])
                    except (OSError, ValueError, media.LookError):
                        f['unchecked'] = f"第 {f['actual_time']} 秒的标注图未核，无法绘制秒数。请直接打开无标注原帧。"
                files.append(file_entry(path,'image',time=f['actual_time']))
                facts.append(f)
        else:
            ratio = (box[3] / box[2]) if box else info['video']['height'] / info['video']['width']
            cols = sheet_cols(len(ts), a.cols, a.width, sheet_cap, sheet_tall, ratio)
            got = video.contact_sheet(a.src,info,[(t,str(k+1)) for k,t in enumerate(ts)],str(out),name,cols,a.width,sheet_cap,a.format or 'jpg',1,box,missed=missed,max_height=sheet_tall,ruler=getattr(a, 'ruler', False),project=getattr(a, 'project', None))
            if got is None:
                continue
            path, fs, rows, width = got
            files.append(file_entry(path,'sheet',cols=cols,rows=rows,tiles=[dict(tile=k+1,time=f['actual_time']) for k,f in enumerate(fs)]))
            facts.extend(fs)
    if not files:
        raise media.TimeUp('时限到了，一格也没取到。请少取几格，' + ('分几次取。' if getattr(a, 'background', False) else '或者加 --wait 0 放到后台取。'))
    late = next((f for f in facts if f.get('is_first_frame') and f['actual_time'] > f['requested_time'] + LATE), None)
    if late:
        tell(a, f'这段片子的画面从第 {secs(late["actual_time"])} 秒才开始，已改从 {secs(late["actual_time"])} 秒取。')
    for f in facts:
        if 'raw' in f or 'unchecked' in f:
            f['source'] = place(a.src, Path(a.work)) if getattr(a, 'work', None) else Path(a.src).name
            f['delta_seconds'] = round(f['actual_time'] - f['requested_time'], 6)
            fps = info['video'].get('fps')
            step = f.get('frame_duration') or (1 / fps if fps else None)
            if step and abs(f['delta_seconds']) > step + 0.001:
                tell(a, f"要第 {f['requested_time']} 秒，实取 {f['actual_time']} 秒，偏移超过一帧，请核片头和时间。")
            if not step:
                tell(a, '时间偏移未核。没有帧时长或帧率。')

    result = dict(frames=facts,video=info['video'])
    if missed:
        result['missed'] = [media.fmt_t(t) for t in missed]
        opts = ['--at', ','.join(map(secs, missed))]
        if a.cmd == 'frames' and a.sheet:
            opts.append('--sheet')
        if getattr(a, 'resume', None):
            for key in ('width', 'sheet_width', 'cols', 'box', 'format', 'out'):
                if (value := getattr(a, key, None)) is not None:
                    opts.extend(['--' + key.replace('_', '-'), str(value)])
            opts.extend('--' + key for key in ('json', 'ruler') if getattr(a, key, False))
        again = retry(vars(a), a.cmd, [place(a.src, Path(a.work))], *opts)
        tell(a, f'时限到了，{where(missed)}没取到。要补就再运行 {again}。')
    return result,files


def overview(a, info, out, cap):
    """overview：整段片子每隔几秒一格的总览图，找镜头用。默认每 15 秒一格，片长超过 15 分钟自动放大到大约 48 格，最多 240 格。"""
    if not info.get('video'):
        raise media.LookError('这个文件没有视频流，没法出总览图；声音请用 listen。')
    dur = info.get('duration') or 0
    every = a.every
    if every is None:
        every = 15 if dur <= 900 else math.ceil(dur / 48)
        if every != 15:
            tell(a, f'片长 {secs(dur)} 秒，超过 15 分钟，已改成每 {every} 秒一格，大约 48 格。')
    elif not 1 <= every <= 3600:
        raise media.LookError('--every 要在 1 到 3600 秒之间，例如 --every 15。')
    elif math.ceil(dur / every) > 240:
        wanted, every = every, math.ceil(dur / 239)
        tell(a, f'每 {wanted} 秒一格要出 {math.ceil(dur / wanted)} 格，太多了，已改成每 {every} 秒一格。')
    name = arg(place(a.src, Path(a.work)), vars(a))
    try:
        made = video.overview(a.src, info, str(out), every, min(cap, SHEET_WIDTH), max(2, SHEET_HEIGHT * min(cap, SHEET_WIDTH) // SHEET_WIDTH), getattr(a, 'project', None))   # 和 sheet、gallery 一样不超过 1200 宽（原来总览图更宽，帮手又写脚本缩）
    except media.TimeUp:   # fps 取格不管隔多久都要把整片解一遍码，调大间隔省不了时间，只能分段看
        raise media.TimeUp(f'时限到了，总览图一张也没出成：这部片子从头解一遍码超过了时限。请改用 look sheet {name} --range 起..止 --n 16 分段看。')
    per, ts = made['per_sheet'], made['times']
    files = []
    for k, path in enumerate(made['files']):
        part = ts[k*per:(k+1)*per] or [k*per*every]   # 数不出格子时按每格 every 秒推
        try:
            files.append(file_entry(path, 'overview', tiles=len(part), first=part[0], last=part[-1], sample_times=ts[k*per:(k+1)*per], real=(made.get('real') or [])[k*per:(k+1)*per]))
        except media.LookError:   # 到时限时最后一张可能没写完
            continue
    if not files:
        raise media.LookError(f'总览图没出成，请用 look sheet {name} --range 起..止 --n 16 分段看。')
    late = (info['video'].get('start_time') or 0) - (info.get('start_time') or 0)
    if late > LATE:
        tell(a, f'这段片子的画面从第 {secs(late)} 秒才开始，第 1 格是那一帧。')
    if made['cut_short']:
        again = retry(vars(a), 'sheet', [place(a.src, Path(a.work))], '--range', secs(ts[-1]) + '..', '--n', '16')
        tell(a, f'时限到了，只出到第 {secs(ts[-1])} 秒；后面的用 {again} 接着看。')
    if made.get('keyframes'):   # 长片子只解关键帧（video.KEYFRAMES_FROM）
        tell(a, '片子长，总览只解了关键帧：每格是那一秒之前最近的关键帧，可能早几秒；要准的秒数用 look shots 片子 --around 秒数 或 look frames 片子 --at 秒数。')
    return dict(every=every, tiles=len(ts), labelled=made['labelled'], decoder=made['decoder'], cut_short=made['cut_short']), files


def secs(t):
    """秒数写成人看的样子：10、2.9、640.125。"""
    return f'{round(float(t), 3) + 0.0:.3f}'.rstrip('0').rstrip('.')


def spread(ts):
    """一串格子的秒数：五个以内全写，多了写前三个和最后一个。"""
    return '、'.join(map(secs, ts)) if len(ts) <= 5 else '、'.join(map(secs, ts[:3])) + '…' + secs(ts[-1])


def where(ts):
    """黑屏、定格这些在哪几秒：没有就写「无」，多了只写前十处。"""
    if not ts:
        return '无'
    return '、'.join(map(secs, ts[:10])) + ' 秒' + (f'，共 {len(ts)} 处' if len(ts) > 10 else '')


def place(p, work):
    """项目里的位置（正斜杠）；不在项目里就只给文件名，不带本机路径。"""
    p, work = Path(p).resolve(), Path(work).resolve()
    return p.relative_to(work).as_posix() if p.is_relative_to(work) else p.name


def retry(ctx, action, files, *opts):
    if ctx.get('resume'):
        names = ['./' + s if s.startswith('-') else s for s in files]
        return ctx['resume']('look', action, *names, *opts, files=files)
    return ' '.join(['look', action, *(arg(s, ctx) for s in files), *opts])


def arg(name, ctx):
    # 还需要填写起止秒数的说明只写占位词。独立调用者可以自己指定格式。
    if ctx.get('resume'):
        return '原片'
    word = str(name)
    if ctx.get('quote_path'):
        return ctx['quote_path'](word)
    return word if re.fullmatch(r'[\w./-]+', word) else f'"{word}"'   # cmd 不认单引号


def opened(files):
    """「打开才算看过」那句（不带句号）：图只有一两张时写出文件名，命令后面接 tail 只看末尾几行也知道开哪几张。"""
    names = [Path(f['path']).name for f in files]
    if len(names) == 1:
        return f'用读图工具打开 {names[0]} 才算看过'
    if len(names) == 2:
        return f'用读图工具把 {"、".join(names)} 都打开才算看过'
    return f'用读图工具把这 {len(names)} 张都打开才算看过'


def alike(before, f):
    """相邻两格几乎一样：缩小后的亮度、饱和度、亮度分布、平均颜色都差不到一点（同一帧反复出现就是这样）。缺数字的不算。"""
    try:
        x, y = before['rgb_mean_hex'].lstrip('#'), f['rgb_mean_hex'].lstrip('#')
        return (abs(before['luma_mean'] - f['luma_mean']) <= 0.3 and abs(before['saturation_mean'] - f['saturation_mean']) <= 0.3
                and abs(before['luma_spread_p10_p90'] - f['luma_spread_p10_p90']) <= 0.5
                and all(abs(int(x[i:i+2], 16) - int(y[i:i+2], 16)) <= 1 for i in (0, 2, 4)))
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def brief(a, facts, files, folder):
    """frames、sheet 默认的回话：第一行就是图的路径，再说黑屏、纯色、和前一格几乎一样的在哪几秒，逐格数字写在哪。"""
    lines = []
    for f in files:
        if f.get('kind') == 'sheet':
            ts = [x['time'] for x in f.get('tiles') or []]
            lines.append(f'拼图：{f["path"]}（{len(ts)} 格：{spread(ts)} 秒）。')
    images = [f for f in files if f.get('kind') == 'image']
    if len(images) > 12:
        lines.append(f'图：{images[0]["path"]} 等 {len(images)} 张，都在 {folder}/ 里，按时间排（{spread([f["time"] for f in images])} 秒）。')
    else:
        lines += [f'图：{f["path"]}（{secs(f["time"])} 秒）。' for f in images]
    lines.extend(f['unchecked'] for f in facts.get('frames', []) if f.get('unchecked'))
    pairs = [f for f in facts.get('frames', []) if f.get('raw') and f.get('review')]
    if pairs:
        lines.append('原帧按取图尺寸和裁框保存，不加字。标注图上的秒数、格号或网格由工具添加。')
        for f in pairs[:4]:
            lines.append(f"{f['source']} 第 {f['actual_time']} 秒{'，用的是遮好的画面' if f.get('masked') else ''}。原帧 {folder}/{f['raw']}，标注图 {folder}/{f['review']}。")
        if len(pairs) > 4:
            lines.append(f'其余 {len(pairs)-4} 格的两份文件名在同目录 facts.json 的 raw 和 review。')
    lines += getattr(a, 'notes', None) or []
    lines.append(opened(files) + '。')
    frames = facts.get('frames') or []
    black = [f['actual_time'] for f in frames if f.get('is_black')]
    flat = [f['actual_time'] for f in frames if f.get('is_flat') and not f.get('is_black')]
    # 比的是拼图里相邻的两格。still_vs_neighbors 比的是这一帧和片子里紧挨着的前后帧，镜头那一刻没在动就有，不拿来报
    same = [f['actual_time'] for before, f in zip(frames, frames[1:]) if not (f.get('is_black') or f.get('is_flat')) and alike(before, f)]
    lines.append(f'黑屏：{where(black)}。纯色：{where(flat)}。和前一格几乎一样：{where(same)}。')
    lines.append(f'逐格的亮度、颜色这些数字写在 {folder}/facts.json，一般用不上。')
    return '\n'.join(lines)


def overview_brief(a, facts, files):
    """overview 的回话：第一行就是总览图的路径，再说每格是第几秒、怎么细看。不带逐格数字。"""
    lines = [f'总览图：{f["path"]}（{f["tiles"]} 格，{secs(f["first"])} 到 {secs(f["last"])} 秒）。' for f in files]
    lines += getattr(a, 'notes', None) or []
    every = facts['every']
    if facts['labelled']:
        lines.append(f'每格左上角印着它在片子里的秒数，相邻两格隔 {every} 秒。')
    else:
        lines.append(f'图上没印秒数：第 1 格 0 秒，每格加 {every} 秒，从左到右、从上到下数' + ('，第 2 张接着第 1 张往下数。' if len(files) > 1 else '。'))
    lines.append(opened(files) + f'；挑中的地方再用 look sheet {arg(place(a.src, Path(a.work)), vars(a))} --range 起..止 --n 16 细看。')
    return '\n'.join(lines)


def made_here(path, ctx):
    """这个文件是自己这边出的（导出/ 里的成片、.creator/scratch 和核心给的草稿区里的东西），不是用户给的素材。"""
    try:
        work = Path(ctx['work']).resolve()
        p = Path(path).resolve()
        if not p.is_relative_to(work):
            return False
        top = p.relative_to(work).parts[:1]
        if top and (top[0] == '导出' or top[0].lower() == '.creator'):
            return True
        scratch = ctx.get('scratch')
        return bool(scratch) and p.is_relative_to((work / str(scratch)).resolve())
    except (KeyError, TypeError, ValueError, OSError):
        return False


def broken(exc, ctx):
    """ffprobe 打不开的文件：说清坏了，叫它别修别查，先用别的素材做完，回话里请用户重发。
    自己这边出的片子（导出/、草稿区）不叫用户重发：多半是还没写完或者出片被打断了。"""
    work = ctx.get('work')
    name = place(exc.path, work) if work else Path(exc.path).name
    if made_here(exc.path, ctx):
        return scrub(f'{name} 打不开，这个文件不完整，像是还没写完（{exc.why}）。是你自己出的片子就等它出完再看，或者重新出一份，不用叫用户重发。', work)
    kind = '音频' if Path(name).suffix.lower() in AUDIO else '视频'
    return scrub(f'{name} 打不开，不是完整的{kind}文件（{exc.why}）。不用自己修，也不用再查。'
                 '先用别的素材把活做完，回话里告诉用户这个文件坏了，请他重发一份。', work)


def per_tile(info):
    """取一格大约要几秒：4K 或 HEVC 按 4 秒算，别的按 1 秒。"""
    v = info.get('video') or {}
    heavy = str(v.get('codec') or '').lower() in ('hevc', 'h265') or max(v.get('width') or 0, v.get('height') or 0) >= 3000
    return HEAVY_S if heavy else 1


def asked(a):
    """frames、sheet 这次要取几格，不打开文件就数得出：--at 数逗号隔开的秒数，--at 写成区间和 --range 看 --n。数不出交回 None。"""
    if a.at and any('..' in part for part in a.at):
        return 16 if a.n is None else a.n
    if a.at:
        return sum(1 for part in a.at for x in str(part).split(',') if x.strip())
    if a.range:
        return 12 if a.n is None else a.n
    return None


def too_slow(a, work):
    """frames、sheet 按估计耗时（格数乘每格秒数）、overview 按片长（超过 3 分钟）定要不要转后台。交回原因，前台能做完就交回 None。
    格数少到每格按最慢的算也超不过前台的时候不打开文件（省掉一次 ffprobe），留给前台照常做。"""
    if a.cmd != 'overview' and (asked(a) or 0) * HEAVY_S <= FOREGROUND_S:
        return None
    try:
        info = media.probe(str(source_of(work, a.src)))
        if not info.get('video') or not info.get('duration'):
            return None
        if a.cmd == 'overview':
            return f'片长 {secs(info["duration"])} 秒，超过 3 分钟' if info['duration'] > 180 else None
        n = len(times(a, info))
    except (media.LookError, ValueError, KeyError, TypeError):
        return None   # 文件坏了、参数写错：交给前台照常说清楚
    cost = n * per_tile(info)
    return f'这次要取 {n} 格，估计要 {cost} 秒' if cost > FOREGROUND_S else None


def tool(ctx, work):
    """叫模型再跑 look 时写在 look 前面的那一截（带结尾空格）。这位成员自己的工具在 .creator/kit/成员名/ 下就用它的，
    否则用Viola的；项目里两样都没有（例如用 core run 起的活）就什么都不写，不写一个不存在的路径。"""
    seat = str(ctx.get('seat') or '')
    if re.fullmatch(r'[A-Za-z0-9_-]+', seat) and (Path(work) / '.creator' / 'kit' / seat / 'tool.py').is_file():
        return f'python .creator/kit/{seat}/tool.py '
    if (Path(work) / '.creator' / 'kit' / 'tool.py').is_file():
        return 'python .creator/kit/tool.py '
    return ''


def waiting(reply, work, scratch, ctx, args=None, why=None):
    """后台任务还没好时的回话：写清用哪条命令等，别自己 sleep。frames、sheet、overview 默认回人话，别的照旧是 JSON。"""
    text, code = reply
    try:
        d = json.loads(text)
    except ValueError:
        return reply
    if not isinstance(d, dict) or d.get('status') != 'running' or not re.fullmatch(r'[a-f0-9]{24}', str(d.get('job'))):
        return reply
    job = d['job']
    if args is None:   # look job 编号：看它当初是哪条命令
        try:
            args = json.loads((scratch / 'look_jobs' / job / 'request.json').read_text(encoding='utf-8')).get('args')
        except (OSError, ValueError, AttributeError):
            args = None
    args = [str(x) for x in args] if isinstance(args, list) else []
    cmd = args[0] if args else ''
    how = f'{tool(ctx, work)}look job {job} --wait 90'
    first = f'{why}，已转到后台。' if why else ''
    if cmd == 'shots':
        return f'{first}在扫镜头，编号 {job}，运行 {how} 领，不要自己 sleep。', code
    if cmd in MONTAGE:
        return f'{first}还在算，编号 {job}，运行 {how} 领，不要自己 sleep。', code
    if cmd in COMPACT and '--json' not in args:
        if cmd == 'overview':
            return f'{first}在出总览图，编号 {job}，运行 {how} 领，不要自己 sleep。', code
        return f'{first}还在抽，运行 {how} 等它，不要自己 sleep。', code
    d['message'] = first + (f'还在抽，运行 {how} 等它，不要自己 sleep。' if cmd in COMPACT else f'还在处理，运行 {how} 等它，不要自己 sleep。这不表示检查通过。')
    return json.dumps(d, ensure_ascii=False), code


def reference(a, lo, hi):
    """--ref 参考声音（同样在工作目录里），--ref-range 取它的一段；比前 10 秒像不像。"""
    work = Path(a.work)
    ref = source_of(work, a.ref, '参考声音')
    if not ref.is_file():
        raise media.LookError(f'找不到参考声音 {a.ref}。')
    rinfo = media.probe(str(ref))
    audio.audio_stream(rinfo)
    rdur = rinfo['duration'] or 0
    rlo, rhi = media.parse_range(a.ref_range, rdur) if a.ref_range else (0, rdur)
    if not rdur or rhi <= rlo:
        raise media.LookError('读不到参考声音的时长，请检查文件。')
    return dict(audio.similarity(a.src, lo, hi-lo, str(ref), rlo, min(rhi, rdur)-rlo, a.stream), ref=a.ref)


def listen(a, info, out, cap):
    st = audio.audio_stream(info,a.stream)
    dur = info['duration'] or st.get('duration')
    if not dur:
        raise media.LookError('读不到声音时长，请检查文件。')
    lo, hi = media.parse_range(a.range,dur) if a.range else (0,dur)
    hi = min(hi,dur)
    if lo >= dur:   # 区间整个在结尾之后：照实说片长
        raise media.LookError(f'这个文件的声音只有 {secs(dur)} 秒，--range 从第 {secs(lo)} 秒起已经过了结尾。核对一下是不是看错了文件（试看片比成片短），或者改成结尾以内的一段。')
    if hi <= lo or hi-lo > 600:
        raise media.LookError('每次最多分析 600 秒，试听和波形最多 120 秒，请用 --range 起点..终点 分段取。整片响度请另用已校准工具。')
    rows,ch = audio.windows(a.src,info,lo,hi-lo,0.01,str(out),a.stream)
    if not (math.isfinite(a.silence_min) and 0.02 <= a.silence_min <= 60) or not (math.isfinite(a.silence_db) and -120 <= a.silence_db <= 0):
        raise media.LookError('--silence-min 要在 0.02 到 60 秒之间，--silence-db 要在 -120 到 0 之间。')
    f = audio.analyse(rows,ch,0.01,silence_db=a.silence_db,silence_min=a.silence_min)
    f['segment'] = dict(start=lo,end=hi)
    f['time_basis'] = '原文件起点为 0 秒；静音和削波区间均为原文件时间。'
    f['loudness'] = audio.loudness(a.src,info,lo,hi-lo,str(out),a.stream) if hi-lo >= .4 else {}
    if a.tp_limit is not None:
        if not math.isfinite(a.tp_limit):
            raise media.LookError('真峰上限必须是有限数字，例如 -1。')
        peak = f['loudness'].get('true_peak_dbtp')
        f.update(true_peak_limit_dbtp=a.tp_limit,true_peak_over_limit=None if peak is None else peak>a.tp_limit)
    if not a.no_character:
        f['character'] = audio.character(a.src,info,lo,hi-lo,str(out),rows,0.01,a.stream)
    if a.ref:
        f['similar_to_ref'] = reference(a,lo,hi)
    files = []
    if hi-lo > 120:
        f['notice'] = '整段只量数字；试听和波形请用 --range 分成 120 秒以内。'
    if not a.no_export and hi-lo <= 120:
        files.append(file_entry(audio.export_wav(a.src,info,lo,hi-lo,str(out),'segment',a.stream),'audio',needs_hearing=True))
    if not a.no_plots and hi-lo <= 120:
        files.append(file_entry(audio.waveform_png(a.src,info,lo,hi-lo,str(out),'wave',min(cap,1400),360,a.stream,max_width=cap),'plot'))
    return f,files


@traced.told
def execute(args, ctx, background=False, deadline=None):
    if not args or any(x in ('help','--help','-h') for x in args):
        return ('look probe 文件（给文件夹、通配 素材/*.mp4 或几个文件时一文件一行：时长、宽×高、帧率、有没有声音，图片写尺寸、有没有透明）；'
                'frames 文件 --at 1 2 [--sheet] [--ruler] [--box x,y,w,h]（--box 只看这一块、放大到 --width 宽，看小字、招牌、框标得准不准先用它；像素或四个都不超过 1 的比例都行，也可以写 br,0.2 这种角落）；'
                'sheet 文件 --at 1,2，或者 sheet 文件 --range 0..320 --n 16（在 0 到 320 秒里均匀取 16 格）；'
                'overview 文件 [--every 15]（整段片子每 15 秒一格拼成总览图，找镜头先用它；片长超过 3 分钟转后台）；'
                'beats 音乐 [--from 秒 --to 秒] [--tsv 拍点.tsv]（拍点表、速度、哪几段最响，卡点剪辑先用它；说量不出或没把握时不硬切，请用户自己定拍子：--marks 集名 用他在剪辑页跟着歌按 M 打的标记，或 --first 第一拍在第几秒 --bpm 速度）；'
                'pick 视频 --dur 秒 [--near 秒]，或 pick --list 单子.tsv（挑运动足、没黑场没静帧、不跨镜头的一段，排卡点画面用）；'
                'shots 片子或文件夹 [--min 0.5] [--tsv 镜头.tsv]（一次扫出每部片子的镜头切点，镜头表存成 .tsv，挑镜头、卡点先用它；片子加起来超过 4 分钟转后台）；'
                'shots 片子 --around 540,600 [--span 30]（只扫这几个时间前后，说每个时间落在哪一镜，长片子挑好候选秒数以后用）；'
                'focus 视频 [--range 起..止] [--to 9:16]（横画面出竖屏前看主体在哪、裁了会不会切到字，给能照抄的 cut set scale= x=）；'
                'compose 图片 视频@秒 [--crop 1:左,上,宽,高] [--cols 4] [--label] [--out 对照.jpg]（混拼原图和局部特写，按格号对照）；'
                'scope 文件 [--at 秒,秒]（示波器：一帧的亮度分位、溢出、死黑、偏色，带波形图矢量图直方图）；'
                'timeline 集名 [--from 秒 --to 秒] [--every 秒]（一集的缩略图带、各轨片段、声音波形一张图，报黑场、没声、削波、切点突变）；'
                'layout 集名 [--at 1,2]（核字层和贴图的外框、遮挡、重复和出界，默认取每个片段中点）；'
                'gallery 文件夹或几张图片 [--from 第几张] [--ruler]（递归找图，按章节和页码拼图列路径，每张 24 格、一次最多 2 张）；'
                'ocr 视频 [--range 起..止] [--every 0.5] [--box bottom,0.3] [--tsv 存成.tsv]（认出画面上的硬字幕，相邻几格一样的并成一句，存成「起、止、字」的表；'
                '带字幕的外语片、动画要写文案、对台词先用它，不用一张张截图自己抄）；'
                'review（审片员回话前按本轮打开记录汇总看片和审听范围，不填秒数）；edges 文件 [--n 8 --head]；listen 文件 --range 0..10 [--tp-limit -1] [--silence-min 0.1 --silence-db -50] [--ref 参考声音 --ref-range 0..2]（另给低频占比、频谱重心、起音，--no-character 不量）。'
                'frames、sheet、overview 默认只回图的路径和几行提示，逐格数字写在同一目录的 facts.json，加 --json 打印全部 JSON。'
                '图片可用 --width、--out；拼图整张默认不超过 1200 像素宽，要更宽写 --sheet-width 像素。区间均匀抽样最多 24 帧；每次最多 240 个时间点；声音最多分析 600 秒，试听和波形最多 120 秒；'
                '估计要一分钟以上的取图和整段声音转后台，回话里给编号，用 look job 编号 --wait 90 领，不要自己 sleep。用 --wait 0 直接提交到后台。'+REMINDER),0
    if args[0] == 'shots':   # 后台任务里接着扫
        return shots(args[1:], ctx, background, deadline)
    if args[0] in MONTAGE:
        return getattr(montage_module(), args[0])(args[1:], ctx, background, deadline)
    if args[0] == 'ocr':
        return ocr_module().ocr(args[1:], ctx, background, deadline)
    token = media.DEADLINE.set(deadline if deadline is not None else time.monotonic()+(jobs.MAX_SECONDS if background else foreground(ctx)))
    try:
        work = Path(ctx['work']).resolve()
        cap = int(ctx['max_width'])
        if cap < 2:
            raise media.LookError('ctx.max_width 至少为 2，请由核心提供有效图宽。')
        a = parser().parse_args(args)
        source = source_of(work, a.src)
        a.src = str(source)
        a.work = str(work)
        a.background = background
        a.resume, a.quote_path = ctx.get('resume'), ctx.get('quote_path')
        before = source.stat() if callable(ctx.get('emit')) and source.is_file() else None
        info = media.probe(a.src)
        if a.cmd in ('frames', 'sheet', 'edges', 'overview') and info.get('video'):
            if source.suffix.lower() in PICTURES:
                traced.mind(work, source)
            else:
                from . import masked
                try:
                    film, _, _ = masked.safe(work, source, 0, info.get('duration'), '取图', media.LookError)
                    a.src = str(work / film)
                except media.LookError:
                    both = masked.compared(work, source.relative_to(work).as_posix(), 0., info.get('duration') or 1e12)
                    if both:   # 自己做的、看处理前后的并排：有一边本来就是特意没遮的，照样给看，第一句说清
                        a.lead = f'先看这个：这是看处理前后的并排，有一边特意没遮，{"、".join(both[1])} 遮住的东西在下面的图里看得见。只用来自己核对，别拿去做封面、发给别人。'
                    else:
                        a.project = str(work)   # 没有一份遮好的能盖住整片：每一格照自己那一刻核，没碰到遮挡的照旧取
        if a.cmd in ('frames', 'sheet', 'overview'):
            hint = reel_hint(work, a.src, info, ctx['scratch'], ctx)
            if hint:
                tell(a, hint)
        if a.cmd in ('frames', 'sheet', 'edges', 'overview') and Path(a.src).suffix.lower() in PICTURES:   # 一张图没有时长，取帧会拿空值比大小
            if a.cmd == 'frames':   # 图片给 frames：出一张缩小的
                return picture_copy(a, info, work, own_folder(work, ctx['scratch']), cap, ctx.get('emit')), 0
            raise media.LookError('这是图片，不是视频，用读图工具直接打开看就行' + ('（它的扩展名和内容对不上，读图工具可能会拒，先 look frames 这张图 出一张格式对的）' if media.wrong_extension(a.src) else '')
                                  + '；要缩小了看写 look frames 图片 --width 800；一堆图片用 look gallery 文件夹 拼成总览看。')
        facts,files = info,[]
        if a.cmd == 'probe' and Path(a.src).suffix.lower() in PICTURES:   # 扩展名写错的图片：出一张格式对的给模型看
            said = mislabeled(work, own_folder(work, ctx['scratch']), a.src, cap)
            if said:
                tell(a, said)
        if a.cmd != 'probe':
            scratch = own_folder(work,ctx['scratch'])
            root = inside(work,a.out) if a.out else scratch
            # 先检查解析后的路径，再创建，禁止 ../ 和目录链接越界。
            out = (inside if a.out else own_folder)(work,str(root / ('look_'+uuid.uuid4().hex[:12])))
            out.mkdir(parents=True)
            facts,files = (listen if a.cmd=='listen' else overview if a.cmd=='overview' else picture)(a,info,out,cap)
            if a.cmd != 'listen':
                remember(work, out, a.src, facts, files)
        # what the model reads names files by their place in the project, never a path of this machine
        shown = lambda p: Path(p).resolve().relative_to(work).as_posix() if Path(p).resolve().is_relative_to(work) else Path(p).name  # noqa: E731
        facts = dict(facts, path=shown(facts['path'])) if isinstance(facts, dict) and facts.get('path') else facts
        files = [dict(f, path=shown(f['path'])) if isinstance(f, dict) and f.get('path') else f for f in files]
        result = dict(ok=True,command=a.cmd,facts=facts,files=files,not_covered=BLIND,
                      needs_eyes_or_ears=['单靠数字不能判断是否吃字、内容和音质。静音和削波只是数字提示。'] if a.cmd=='listen' else [REMINDER])
        lead = getattr(a, 'lead', '')
        if lead or getattr(a,'notes',None):
            result['notes'] = [*([lead] if lead else []), *(getattr(a, 'notes', None) or [])]
        lead += '\n' if lead else ''
        if a.cmd != 'probe':
            result['result_json'] = shown(out/'result.json')
            (out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
            if a.cmd in ('frames','sheet'):   # 逐格的数字：默认回话里不带，要用的读这份
                (out/'facts.json').write_text(json.dumps(facts,ensure_ascii=False,indent=2),encoding='utf-8')
        if callable(ctx.get('emit')):
            extra = {}
            if before and files and a.cmd in ('frames', 'sheet', 'overview', 'listen'):
                after = source.stat()
                stamp = lambda st: [st.st_size, st.st_mtime_ns]
                if stamp(before) == stamp(after):
                    extra = dict(film=shown(source), stamp=stamp(before), duration=info.get('duration'),
                                 video_track=bool(info.get('video')), audio_track=bool(info.get('audio')),
                                 samples=list(samples(work, files, facts)))
            ctx['emit']('evidence',command=a.cmd,source=source.as_posix(),files=[f['path'] for f in files], **extra)
        if a.cmd in COMPACT and not a.json:
            return lead+(overview_brief(a,facts,files) if a.cmd=='overview' else brief(a,facts,files,shown(out))),0
        text = json.dumps(result,ensure_ascii=False,indent=2)
        if getattr(a,'json',False):   # 只有 JSON，json.load 读得了
            return text,0
        return lead+text+'\n'+(REMINDER if a.cmd!='listen' else '成员自己不能打开录音，需要核对原声时请小薇申请听写帮手，等用户本人在听音卡上点「只发这一次」后，才由听写帮手听那一段。只看数字不算听过。'),0
    except media.Broken as exc:
        return json.dumps(dict(ok=False,error=broken(exc,ctx)),ensure_ascii=False),1
    except media.TimeUp as exc:   # 原话已经说了怎么少取，不再接「检查参数、文件和 ctx」
        return json.dumps(dict(ok=False,error=scrub(exc,ctx.get('work'))),ensure_ascii=False),1
    except (media.LookError,OSError,ValueError,KeyError,TypeError) as exc:
        return json.dumps(dict(ok=False,error=scrub(exc,ctx.get('work'))+' 请检查参数、文件和核心提供的 ctx，再重试。',not_covered=BLIND),ensure_ascii=False),1
    finally:
        media.DEADLINE.reset(token)


PICTURES = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
GALLERY_TILES = 24   # 一张总览最多几格
GALLERY_SHEETS = 2   # 一次最多拼几张


SHEETS = '图册总览'   # 总览要存回原图那个文件夹时，放进里面这个子文件夹


def gallery_files(work, root, output):
    """目录名和文件名都按数字排序。目录联接不能交给递归遍历。以前存回来的总览不算原图，照来历认，用户放在同一处的图照收。"""
    def order(path):
        return tuple(tuple(int(s) if s.isdecimal() else s.casefold() for s in re.split(r'(\d+)',part))
                     for part in path.relative_to(root).parts)
    pending, files = [root], []
    while pending:
        folder = pending.pop()
        try:
            for item in folder.iterdir():
                if item.name.startswith('.') or linked(item) or item == output:
                    continue
                if item.is_dir():
                    pending.append(source_of(work,item,'图册目录'))
                elif item.suffix.lower() in PICTURES and item.is_file():
                    if folder != root and re.fullmatch(SHEETS + r'(_\d+)?', folder.name) and traced.kind(work, item) == '图册':
                        continue
                    files.append(source_of(work,item,'要拼的图'))
        except OSError as exc:
            raise media.LookError(f'{folder.relative_to(work)} 未核，目录读不了。请检查权限或指定可读的章节。') from exc
    return sorted(files,key=lambda x: (order(x),x.name))


@traced.told
def gallery(args, ctx):
    """look gallery 文件夹或图片 [更多图片…] [--from 第几张] [--width 宽]：一堆图片（漫画页、候选封面、截图）缩成带号码的小格，
    每张总览最多 24 格、一次最多 2 张，回话只写总览图的路径和号码对应哪个文件。
    look overview 只收视频；没有这条命令时，一大堆图只能自己拼总览或逐张打开，读图会把上下文撑大、单步拖得很久。"""
    p = Parser(prog='look gallery', add_help=False)
    p.add_argument('src', nargs='+')
    p.add_argument('--from', dest='start', type=int, default=1)
    p.add_argument('--ruler', action='store_true')
    p.add_argument('--width', type=int, default=1200)
    p.add_argument('--format', choices=('jpg', 'png'), default='jpg')   # 和 sheet 一样的写法也认
    p.add_argument('--out')   # 总览另存一份到项目里这个文件夹
    a = p.parse_args(args)
    work = Path(ctx['work']).resolve()
    keep_in = inside(work, a.out) if a.out else None   # 先查存到哪，别拼完了才说不能写
    if keep_in is not None and keep_in.exists() and not keep_in.is_dir():
        raise media.LookError(f'--out 写一个文件夹，{a.out} 是个文件。')
    width = max(400, min(a.width, int(ctx.get('max_width') or 1200), 1600))
    pics = []
    same_folder = False
    for given in a.src:
        real = source_of(work, given, '要拼的图')
        if real.is_dir():
            same_folder |= real == keep_in
            pics.extend(gallery_files(work, real, keep_in))
        elif real.suffix.lower() in PICTURES and real.is_file():
            pics.append(real)
        elif not real.exists():
            raise media.LookError(f'项目里没有 {given}。')
    seen, ordered = set(), []
    for x in pics:
        if x not in seen:
            seen.add(x)
            ordered.append(x)
    if not ordered:
        raise media.LookError(f'{a.src} 未核，递归后没找到图片。请确认文件夹不为空且有 png、jpg、webp、bmp、gif 或 tif，例如 look gallery 素材/漫画。')
    if a.start < 1 or a.start > len(ordered):
        raise media.LookError(f'--from 写 1 到 {len(ordered)} 之间的第几张。')
    picked = ordered[a.start - 1:a.start - 1 + GALLERY_TILES * GALLERY_SHEETS]
    cols = min(len(picked), 4) if len(picked) <= 4 else 6   # 两三张封面比一比：6 列时每格才 196 宽、空着四格
    tile_w = video.tile_width_for(cols, width, 400)
    tile_h = tile_w * 4 // 3 // 2 * 2
    out = own_folder(work, str(own_folder(work, ctx['scratch']) / ('look_' + uuid.uuid4().hex[:12])))
    out.mkdir(parents=True)
    token = media.DEADLINE.set(time.monotonic() + foreground(ctx))
    measures, failures = [], []
    try:
        sheets = []
        for s in range(0, len(picked), GALLERY_TILES):
            tiles = []
            for k, pic in enumerate(picked[s:s + GALLERY_TILES]):
                traced.mind(work, pic)
                number = a.start + s + k
                tile = out / f'tile_{number:04d}.jpg'
                if a.ruler:
                    from . import guides
                    try:
                        measures.append(dict(source=pic.relative_to(work).as_posix(),
                                             **guides.tile(pic, tile, tile_w, tile_h, number)))
                    except (OSError, ValueError):
                        failures.append(f'{pic.relative_to(work).as_posix()} 未核，第 {number} 格解码失败。')
                        continue
                    tiles.append(str(tile))
                    continue
                fit = (f'format=gbrap,premultiply=inplace=1,format=gbrp,scale={tile_w}:{tile_h}:force_original_aspect_ratio=decrease,'
                       f'pad={tile_w}:{tile_h}:(ow-iw)/2:(oh-ih)/2:color=0x202020,format=yuvj420p')   # 每格统一成一种像素格式：PNG（带透明的也是）和 JPG 混着拼时，格式一变 tile 就把前面凑好的格子全丢了
                code, _, err = media.ffmpeg(['-i', str(pic), '-vf', fit + ',' + video._label_filter(str(number), tile_w), '-frames:v', '1', '-q:v', '3', '-y', str(tile)])
                if code != 0 or not tile.is_file():   # 字体出问题时不印号码，照样拼；号码按格子顺序数
                    code, _, err = media.ffmpeg(['-i', str(pic), '-vf', fit, '-frames:v', '1', '-q:v', '3', '-y', str(tile)])
                if code != 0 or not tile.is_file():
                    failures.append(f'{pic.relative_to(work).as_posix()} 未核，第 {number} 格解码失败（{err.strip()[:120]}）。')
                    continue
                tiles.append(str(tile))
            if failures:
                for tile_path in tiles:
                    os.remove(tile_path)
                continue
            sheet, _ = video.sheet_from_tiles(tiles, str(out), f'gallery_{len(sheets) + 1}', cols, a.format, width, tile_w)
            for t in tiles:
                os.remove(t)
            traced.keep(work, sheet, [(pic, 0) for pic in picked[s:s + GALLERY_TILES]], '图册')
            sheets.append((Path(sheet), a.start + s, a.start + s + len(tiles) - 1))
    finally:
        media.DEADLINE.reset(token)
    if failures:
        raise media.LookError('\n'.join(failures + ['请替换坏图，或只列可读图片，例如 look gallery 素材/01.png 素材/02.png。']))
    beside = ''
    if keep_in is not None:
        if same_folder:
            # gallery_files 不收这里面的总览，下一批的 --from 仍按原图编号。
            keep_in = inside(work, next(p for p in (keep_in / (SHEETS + (f'_{n}' if n > 1 else '')) for n in range(1, 999)) if p.is_dir() or not os.path.lexists(p)))
        keep_in.mkdir(parents=True, exist_ok=True)
        moved, beside = [], f'总览单独放在 {keep_in.relative_to(work).as_posix()} 里，和原来的图分开。' if same_folder else ''
        for sh, lo, hi in sheets:
            from .outputs import kept, publish
            import shutil
            dest = publish(keep_in / sh.name, lambda p: shutil.copyfile(sh, p))
            sh.unlink()
            moved.append((dest, lo, hi))
            beside += kept(*(p.relative_to(work).as_posix() for p in (keep_in / sh.name, dest)))
        sheets = moved
    rel = lambda x: x.relative_to(work).as_posix()   # noqa: E731
    folders = {x.parent for x in picked}
    names = [x.name if len(folders) == 1 else rel(x) for x in picked]
    lines = ['总览：' + '、'.join(f'{rel(sh)}（第 {lo} 到 {hi} 张）' for sh, lo, hi in sheets) + '。' + beside,
             opened([dict(path=rel(sh)) for sh, _, _ in sheets]) + ('。每格的号码对应下面的文件。' if a.ruler else '。每格左上角的号码对应下面的文件。'),
             ('都在 ' + rel(next(iter(folders))) + '/ 里：' if len(folders) == 1 else '') + '；'.join(f'{a.start + k}={n}' for k, n in enumerate(names)) + '。']
    for k, pic in enumerate(picked, a.start):
        nums = re.findall(r'\d+',pic.stem)
        page = str(int(nums[-1])) if nums else '未核（文件名无数字）'
        lines.append(f'格 {k}，章节目录 {pic.parent.name if pic.parent != work else "项目根目录"}，文件名页码 {page}，{rel(pic)}')
    if measures:
        record = out / 'facts.json'
        record.write_text(json.dumps(measures, ensure_ascii=False, indent=2), encoding='utf8')
        lines.append(f'刻度按原图像素，号码在左下。每格的主体框、黑白边和贴边情况在 {rel(record)}。')
        lines.append('、'.join(f'{item["number"]} 号 {item["state"]}' for item in measures))
    left = len(ordered) - (a.start - 1 + len(picked))
    if left > 0:
        files = [rel(p) for p in ordered] if ctx.get('resume') else a.src
        again = retry(ctx, 'gallery', files, '--from', str(a.start + len(picked)))
        lines.append(f'还有 {left} 张没拼进来，接着看写 {again}。')
    lines.append('挑中的再单独打开那一张看细节，不用一张张全开。')
    if callable(ctx.get('emit')):
        ctx['emit']('evidence', command='gallery', source=rel(picked[0].parent), files=[rel(sh) for sh, _, _ in sheets])
    return '\n'.join(lines), 0


VIDEOS = {'.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v', '.mts', '.ts', '.flv', '.wmv'}
MONTAGE = ('beats', 'pick')   # 卡点混剪的两条，写在 montage.py（鼓点、挑干净的一段，模型原来每遍自己写脚本）


def ocr_module():
    """ocr.py：认画面上的字。和 montage_module 一样不叫 ocr，免得 from . import ocr 在包上先拿到同名函数。"""
    try:
        from . import ocr as m
    except ImportError:   # 原话里带着本机的安装路径，不往外说
        raise media.LookError('look 的认字命令还没装好。先用 look sheet 视频 --range 起..止 --n 16 --box bottom,0.3 拼图自己看。') from None
    return m


PROBE_MAX = 300   # look probe 一次最多量几个文件


def probe_many(given, ctx):
    """look probe 文件夹、通配（素材/*.mp4）或几个文件：一文件一行（时长、宽×高、帧率、有没有声音；图片写尺寸、有没有透明），末尾一句合计。
    成员量一批素材就自己写脚本挨个 ffprobe，一场一场量，很费时间。"""
    import glob as globbing
    work = Path(ctx['work']).resolve()
    files, missing = [], []
    for g in [x for x in given if not x.startswith('--')]:
        if any(ch in g for ch in '*?'):
            # 先按字面查围栏再上磁盘 glob；越界的通配一律当没找到，命中了却被围栏滤掉的也当没找到
            # 回话措辞就不随项目外有没有这个文件而变（不能拿来探项目外的路径）。
            given_path = Path(g)
            if ('\x00' in g or given_path.is_absolute() or given_path.drive or given_path.root
                    or any(':' in part for part in given_path.parts)
                    or not Path(os.path.normpath(work / given_path)).is_relative_to(work)):
                missing.append(g)
                continue
            kept = 0
            for h in sorted(globbing.glob(str(work / g), recursive=False)):
                try:
                    real = source_of(work, Path(h).relative_to(work).as_posix())
                except (media.LookError, ValueError):
                    continue
                if real.is_file() and not real.name.startswith('.'):
                    files.append(real)
                    kept += 1
            if not kept:
                missing.append(g)
            continue
        real = source_of(work, g)
        if real.is_dir():
            files.extend(sorted(x for x in real.iterdir() if x.is_file() and not linked(x) and not x.name.startswith('.')))
        elif real.is_file():
            files.append(real)
        else:
            missing.append(g)
    seen, ordered = set(), []
    for f in files:
        if f not in seen:
            seen.add(f)
            ordered.append(f)
    more = max(0, len(ordered) - PROBE_MAX)
    ordered = ordered[:PROBE_MAX]
    rel = lambda x: x.relative_to(work).as_posix()   # noqa: E731
    rows, kinds, total, bad, odd = [], {'视频': 0, '图片': 0, '声音': 0}, 0.0, [], []
    token = media.DEADLINE.set(time.monotonic() + foreground(ctx))
    try:
        for index, f in enumerate(ordered):
            try:
                info = media.probe(str(f))
            except media.TimeUp:
                bad.extend(rel(x) + '（时限到了没量）' for x in ordered[index:])
                break
            except media.LookError:
                bad.append(rel(f))
                continue
            v, au, dur = info.get('video') or {}, info.get('audio') or [], info.get('duration')
            if v and (f.suffix.lower() in PICTURES or not dur):
                alpha = any(x in str(v.get('pix_fmt') or '') for x in ('rgba', 'argb', 'bgra', 'abgr', 'yuva', 'ya8', 'ya16', 'gbrap', 'pal8'))
                wrong = media.wrong_extension(f)
                rows.append(f'{rel(f)}\t图片\t{v.get("width")}×{v.get("height")}' + ('\t带透明' if alpha else '') + (f'\t实际是 {wrong[1]}' if wrong else ''))
                if wrong and len(odd) < 5:
                    odd.append(mislabeled(work, own_folder(work, ctx['scratch']), f, int(ctx.get('max_width') or 1200)))
                kinds['图片'] += 1
            elif v:
                fps = v.get('fps')
                rows.append(f'{rel(f)}\t视频\t{clock_of(dur)}\t{v.get("width")}×{v.get("height")}' + (f'\t{secs(round(fps, 3))} 帧' if fps else '')
                            + ('\t有声' if au else '\t没有声音') + (f'\t转了 {v.get("rotation")} 度' if v.get('rotation') else ''))
                kinds['视频'] += 1
                total += dur or 0
            elif au:
                a0 = au[0]
                rows.append(f'{rel(f)}\t声音\t{clock_of(dur)}\t{a0.get("sample_rate") or "?"} Hz\t{a0.get("channels") or "?"} 声道')
                kinds['声音'] += 1
                total += dur or 0
            else:
                bad.append(rel(f))
    finally:
        media.DEADLINE.reset(token)
    if not rows and not bad:
        raise media.LookError('没找到能量的文件' + (f'（{"、".join(missing)} 不在项目里）' if missing else '') + '。写项目里的文件夹、通配（素材/*.mp4）或几个文件。')
    head = '、'.join(f'{k} {n} 个' for k, n in kinds.items() if n)
    lines = rows + ['', f'共 {len(rows)} 个：{head}' + (f'，视频和声音合计 {clock_of(total)}' if total else '') + '。每行：文件、种类、时长、宽×高、帧率、有没有声音（图片写尺寸、有没有透明）。']
    if bad or missing or more:
        issues = []
        if bad:
            issues.append(f'{len(bad)} 个没读到（{"、".join(bad[:5])}）')
        if missing:
            issues.append('没找到 ' + '、'.join(missing[:5]))
        if more:
            issues.append(f'还有 {more} 个超过单次上限 {PROBE_MAX}，没量')
        hint = '把剩下的分批用 look probe 量。' if more else '核对路径和文件后，用 look probe 单独量没读到的素材。'
        lines = [f'量到 {len(rows)} 个，{"，".join(issues)}。{hint}', *rows]
        if len(bad) > 5 or len(missing) > 5:
            lines.append('其余没量到的文件：' + '、'.join(bad[5:] + missing[5:]))
    lines += [x for x in odd if x]
    return '\n'.join(lines), 1 if bad or missing or more else 0


def clock_of(seconds):
    if not seconds:
        return '?'
    s = float(seconds)
    return f'{int(s // 60)}:{s % 60:04.1f}' if s >= 60 else f'{secs(round(s, 1))} 秒'


REEL_LONG = 900   # 片子超过这么多秒，提示改用片库（reel 也按这个门槛只取关键帧）
REEL_AGAIN = 3    # 同一部片子在这个项目里被 look 看到第几次时提示


def reel_hint(work, src, info, scratch, ctx):
    """项目开了片库 reel 时，长片、或者同一部片子反复看，回话里提一句改用 reel（把对着片源反复 look 换成 reel 重放，
    原来很慢的找镜头快了很多）。不是视频、项目没开 reel 回空串。"""
    try:
        project = json.loads((work / '.creator' / 'project.json').read_text(encoding='utf-8-sig'))
        if 'reel' not in (project.get('plugins') or []):
            return ''
        rel = Path(src).resolve().relative_to(work).as_posix()
        seen_file = own_folder(work, scratch) / 'look_看过.json'
        try:
            seen = json.loads(seen_file.read_text(encoding='utf-8'))
            seen = seen if isinstance(seen, dict) else {}
        except (OSError, ValueError):
            seen = {}
        seen[rel] = int(seen.get(rel, 0)) + 1
        seen_file.parent.mkdir(parents=True, exist_ok=True)
        seen_file.write_text(json.dumps(seen, ensure_ascii=False), encoding='utf-8')
    except (OSError, ValueError, TypeError, AttributeError):
        return ''
    dur = float(info.get('duration') or 0) if info.get('video') else 0
    if not dur:
        return ''
    why = f'这部片子有 {secs(round(dur))} 秒' if dur > REEL_LONG else (f'这部片子在这个项目里已经看了 {seen[rel]} 次' if seen[rel] >= REEL_AGAIN else '')
    if not why:
        return ''
    if not ctx.get('handoff'):
        return ''
    command = ctx['handoff']('reel', 'index', '--', rel, files=[rel])
    return (f'{why}，每次都要从头找帧。片库更快：reel sheet {arg(rel, ctx)} --range 起..止，一两秒一张图，格子上是原片秒数；'
            f'还没建片库就先 {command}（只建一次）。')


def montage_module():
    """montage.py：没装好时说一句，不让 look 整个用不了。函数名不能叫 montage：软件把 main.py 当成包本身载入（core/for_model/kit.py），
    from . import montage 会先在包上找这个名字，拿到的就是函数自己。"""
    try:
        from . import montage as m
    except ImportError:   # 原话里带着本机的安装路径，不往外说
        raise media.LookError('look 的卡点命令还没装好。先用 look shots 出镜头表。') from None
    return m
SHOTS_BACKGROUND = 240   # 要扫的片子加起来超过这么多秒就转后台


def shot_films(work, given):
    """look shots 要扫的片子：文件、或文件夹里的视频（不往下钻、不跟链接），按名字排好，去重。"""
    films = []
    for g in given:
        real = source_of(work, g, '要扫的片子')
        if real.is_dir():
            films.extend(sorted((x for x in real.iterdir() if x.suffix.lower() in VIDEOS and x.is_file() and not linked(x) and not x.name.startswith('.')), key=lambda x: x.name))   # 跳过 ._ 资源文件
        elif real.is_file():
            films.append(real)
        else:
            raise media.LookError(f'项目里没有 {g}。')
    seen, out = set(), []
    for x in films:
        if x not in seen:
            seen.add(x)
            out.append(x)
    if not out:
        raise media.LookError('没找到视频（认 mp4、mov、mkv、webm、avi 等）。给一部片子，或者放片子的文件夹。图片用 look gallery。')
    return out


def cut_times(src, info, threshold, start=None, length=None):
    """一部片子里画面突变（换镜头）的秒数：缩到 160 宽，ffmpeg 的 scene 打分超过 threshold 的帧。能用显卡解码就用，不行退回普通解码。
    给了 start、length 就只扫这一段（秒数照整部片子算）。"""
    v = info['video']
    idx = v.get('index')
    pick = f'0:{idx}' if type(idx) is int else '0:v:0'
    chain = f"scale=160:-2,select='gt(scene,{threshold:g})',showinfo"
    last = ''
    for head in ([[]] if v.get('codec') == 'av1' else (['-hwaccel', 'cuda'], [])):   # AV1 只用处理器解：不重新编码剪短过的，自带的 ffmpeg 6.1.1 用显卡会解出一片绿或剪掉的画面（见 shell/cut/export.cjs 的 HW_CODECS）
        part = ['-ss', f'{start:.3f}', '-t', f'{length:.3f}', '-copyts'] if start is not None else ['-copyts']   # -copyts：时间照整部片子算
        code, _, err = media.ffmpeg(['-nostats', *head, *part, '-i', src, '-map', pick, '-an', '-vf', chain, '-f', 'null', '-'], timeout=3600, loglevel='info')
        if code == 0:
            origin = float(info.get('start_time') or 0)
            return sorted(float(x) - origin for x in re.findall(r'Parsed_showinfo[^\]]*\]\s*n[:]\s*\d+\s+pts:\s*\S+\s+pts_time:([-\d.eE+]+)', err))
        last = err
    raise media.LookError(f'扫镜头失败：{last.strip()[-200:]}')


def film_length(film):
    """估要不要转后台时量的片长：读不出的算 0，留给真扫时照实说哪部坏了。"""
    try:
        return float(media.probe(str(film)).get('duration') or 0)
    except (media.LookError, ValueError, KeyError, TypeError, OSError):
        return 0.0


def shot_list(cuts, length, shortest):
    """切点连成镜头 [(起, 止)]：比 shortest 还短的镜头并进下一个（最后一个并进前一个），闪白、字幕跳动这类不算一镜。"""
    shots, begin = [], 0.0
    for c in cuts:
        if c <= begin or c >= length:
            continue
        if c - begin >= shortest:
            shots.append((begin, c))
            begin = c
    if shots and length - begin < shortest:
        shots[-1] = (shots[-1][0], length)
    elif length > begin:
        shots.append((begin, length))
    return shots


def shot_args(args):
    p = Parser(prog='look shots', add_help=False)
    p.add_argument('src', nargs='+')
    p.add_argument('--min', dest='shortest', type=float, default=0.5)
    p.add_argument('--threshold', type=float, default=0.3)
    p.add_argument('--tsv', default='')
    p.add_argument('--around', default='')
    p.add_argument('--span', type=float, default=30.0)
    return p.parse_args(args)


def at_seconds(text):
    """--around 写的几个时间：秒数，或者 1:30、1:02:03 这样的分秒，逗号隔开。"""
    out = []
    for part in [x for x in re.split(r'[,，、\s]+', str(text).strip()) if x]:
        try:
            pieces = [float(x) for x in part.split(':')]
        except ValueError:
            raise media.LookError(f'--around 写几个秒数，逗号隔开，比如 --around 540,600,2280（也可以写 9:00）；{part} 读不出来。') from None
        v = 0.0
        for x in pieces:
            v = v * 60 + x
        if not math.isfinite(v) or v < 0:
            raise media.LookError(f'--around 里的 {part} 不对，要写不小于 0 的秒数。')
        out.append(v)
    if not out or len(out) > 240:
        raise media.LookError('--around 写 1 到 240 个时间，逗号隔开。')
    return out


def around_windows(times, span, full=math.inf):
    """--around 每个时间前后 span 秒的扫描段，叠着或挨着（空不到 1 秒）的并成一段：(从, 到, [这一段里的时间…])。
    原来 --around 写了几个挨得很近的时间，同一段原片每个时间解一遍，一条命令撞了时限。"""
    spans = sorted((max(0.0, t - span), min(full, t + span), t) for t in times)
    out = []
    for lo, hi, t in spans:
        if out and lo <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], hi)
            out[-1][2].append(t)
        else:
            out.append([lo, hi, [t]])
    return [(lo, hi, ts) for lo, hi, ts in out]


def shot_name(table, partial):
    return table.with_name(table.stem + '_部分.tsv') if partial else table


def shot_table(table, rows, partial):
    from .new_files import save_new
    if len(rows) < 2:
        return None
    table = shot_name(table, partial)
    return table.with_name(save_new(table, '\n'.join(rows) + '\n'))


def shots_around(a, ctx, work, film, rel, table):
    """look shots 片子 --around 540,600 [--span 30]：只扫每个时间前后 span 秒，说这一秒落在哪一镜（两小时的电影已经挑好候选秒数，只想知道那一镜从第几秒到第几秒，模型自己写 cuts.py 在每个候选秒前后扫，用了很久）。"""
    if not (math.isfinite(a.span) and 2 <= a.span <= 300):
        raise media.LookError('--span 写 2 到 300 秒：每个时间前后各扫多少秒，默认 30。')
    info = media.probe(str(film))
    if not info.get('video') or not info.get('duration'):
        raise media.LookError(f'{rel(film)} 没有画面或读不出片长。')
    full = float(info['duration'])
    wanted = at_seconds(a.around)
    late = [t for t in wanted if t > full]
    if late:
        raise media.LookError(f'{rel(film)} 只有 {secs(round(full, 2))} 秒，--around 里的 {"、".join(secs(t) for t in late)} 超出了。')

    def one(window):   # 一段只解一遍码，段里每个时间各自找前后的切点
        lo, hi, ts = window
        cuts = cut_times(str(film), info, a.threshold, lo, hi - lo)
        out = {}
        for t in ts:
            before = [c for c in cuts if lo + 0.05 < c <= t]
            after = [c for c in cuts if t < c < hi - 0.05]
            out[t] = ((before[-1] if before else lo), (after[0] if after else hi), not before and lo > 0, not after and hi < full)
        return out
    done, missed, failed = {}, [], []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        running = {pool.submit(contextvars.copy_context().run, one, w): w for w in around_windows(wanted, a.span, full)}
        for fut in concurrent.futures.as_completed(running):
            try:
                done.update(fut.result())
            except media.TimeUp:
                missed.extend(running[fut][2])
            except (media.LookError, OSError):
                failed.extend(running[fut][2])
    rows, lines = ['片子\t时间\t从第几秒\t到第几秒\t长度'], []
    for t in wanted:
        if t not in done:
            continue
        s, e, open_s, open_e = done[t]
        rows.append(f'{rel(film)}\t{secs(t)}\t{secs(round(s, 3))}\t{secs(round(e, 3))}\t{secs(round(e - s, 3))}')
        edge = '；'.join(x for x in (f'往前 {secs(a.span)} 秒里没换过镜头，开头可能更早' if open_s else '', f'往后 {secs(a.span)} 秒里没换过镜头，结尾可能更晚' if open_e else '') if x)
        lines.append(f'第 {secs(t)} 秒在第 {secs(round(s, 2))} 到 {secs(round(e, 2))} 秒这一镜（{secs(round(e - s, 2))} 秒）' + (f'，{edge}' if edge else '') + '。')
    from .outputs import kept
    asked = shot_name(table, missed or failed)
    table = shot_table(table, rows, missed or failed)
    if table:
        lines.append(f'这几镜写在 {rel(table)}（每行：片子、时间、从第几秒、到第几秒、长度）。' + kept(rel(asked), rel(table), True))
    if failed:
        lines.append('这些时间的画面读不出来，请检查片源。秒数为 ' + '、'.join(secs(t) for t in sorted(failed)) + '。')
    if missed:
        again = retry(ctx, 'shots', [rel(film)], '--around', ','.join(secs(t) for t in missed))
        lines.append('时限到了，这几个时间没扫完：' + '、'.join(secs(t) for t in missed) + f'。接着扫写 {again}。')
    if not table:
        return '\n'.join(lines + ['没有扫到镜头，未写镜头表。']), 1
    if callable(ctx.get('emit')):
        ctx['emit']('evidence', command='shots', source=rel(film), files=[rel(table)])
    return '\n'.join(lines), 0


def shots(args, ctx, background=False, deadline=None):
    """look shots 片子或文件夹 [更多…] [--min 0.5] [--threshold 0.3] [--tsv 镜头.tsv]：一次扫出每部片子的镜头切点，镜头表存成 .tsv，
    回话每部一行几个镜头、最长最短平均几秒。原来为挑卡点镜头，模型自己写 scan_shots.py
    用 ffmpeg 场景检测逐部扫一个多小时的片源，后台跑了很久没完，又改写成四路并行。多部片子两路并行。"""
    a = shot_args(args)
    if not (math.isfinite(a.shortest) and 0 <= a.shortest <= 60) or not (math.isfinite(a.threshold) and 0.05 <= a.threshold <= 0.9):
        raise media.LookError('--min 写 0 到 60 秒（比它短的镜头并进下一个），--threshold 写 0.05 到 0.9（越小切得越碎，默认 0.3）。')
    work = Path(ctx['work']).resolve()
    films = shot_films(work, a.src)
    rel = lambda x: x.relative_to(work).as_posix()   # noqa: E731
    if a.around and len(films) != 1:
        raise media.LookError('--around 一次只看一部片子：look shots 片子 --around 540,600。')
    if a.tsv:
        if not a.tsv.lower().endswith('.tsv'):
            raise media.LookError('--tsv 写一个 .tsv 文件名，比如 .creator/scratch/镜头.tsv。')
        table = inside(work, a.tsv)
        table.parent.mkdir(parents=True, exist_ok=True)
    else:
        out = own_folder(work, str(own_folder(work, ctx['scratch']) / ('look_' + uuid.uuid4().hex[:12])))
        out.mkdir(parents=True)
        table = out / '镜头.tsv'
    token = media.DEADLINE.set(deadline if deadline is not None else time.monotonic() + (foreground(ctx) if not background else jobs.MAX_SECONDS))
    if a.around:
        try:
            return shots_around(a, ctx, work, films[0], rel, table)
        finally:
            media.DEADLINE.reset(token)
    try:
        def one(film):   # 一部坏片只说它自己，不拖崩整批
            try:
                info = media.probe(str(film))
                if not info.get('video') or not info.get('duration'):
                    return film, None, '没有画面或读不出片长'
                return film, shot_list(cut_times(str(film), info, a.threshold), float(info['duration']), a.shortest), ''
            except media.TimeUp:
                raise
            except (media.LookError, ValueError, KeyError, TypeError, OSError):
                return film, None, '读不出来，可能是坏的或者没下载完'
        done, missed = {}, []
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(2, len(films))) as pool:
            running = {pool.submit(contextvars.copy_context().run, one, f): f for f in films}
            for fut in concurrent.futures.as_completed(running):
                try:
                    film, got, why = fut.result()
                    done[film] = (got, why)
                except media.TimeUp:
                    missed.append(running[fut])
    finally:
        media.DEADLINE.reset(token)
    rows, lines = ['片子\t第几镜\t从第几秒\t到第几秒\t长度'], []
    for film in films:
        if film not in done:
            continue
        got, why = done[film]
        if not got:
            lines.append(f"{rel(film)}：{why or '读不出片长'}，没扫。")
            continue
        lens = [e - s for s, e in got]
        rows += [f'{rel(film)}\t{k}\t{secs(s)}\t{secs(e)}\t{secs(e - s)}' for k, (s, e) in enumerate(got, 1)]
        lines.append(f'{rel(film)}：{len(got)} 个镜头，最长 {secs(round(max(lens), 2))} 秒、最短 {secs(round(min(lens), 2))} 秒、平均 {secs(round(sum(lens) / len(lens), 2))} 秒。')
    from .outputs import kept
    partial = missed or any(not got for got, _ in done.values())
    asked = shot_name(table, partial)
    table = shot_table(table, rows, partial)
    if not table:
        if missed:
            lines.append('超时没扫完：' + '、'.join(rel(f) for f in missed))
        return '\n'.join(lines + ['没有扫到镜头，未写镜头表。']), 1
    lines.append(f'镜头表：{rel(table)}（每行：片子、第几镜、从第几秒、到第几秒、长度）。{kept(rel(asked), rel(table), True)}挑中的几段再用 look sheet 片子 --range 起..止 --n 16 看画面，不用整部出总览。')
    if missed:
        again = retry(ctx, 'shots', [rel(x) for x in missed])
        lines.append('时限到了，这几部没扫完：' + '、'.join(rel(x) for x in missed) + f'。接着扫写 {again}。')
    if callable(ctx.get('emit')):
        ctx['emit']('evidence', command='shots', source=rel(films[0]), files=[rel(table)])
    return '\n'.join(lines), 0


FOCUS_W = 160   # 看主体在哪时把画面缩到这么宽，按列数细节


def detail_columns(src, t, w, h):
    """这一秒的画面缩小成灰度以后，每一列有多少细节（左右、上下相邻两点差多少的总和）：字、人脸、物体的边多，平的天空和底色少。读不出回 None。"""
    code, out, _ = media.run([media.find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', '-ss', f'{t:.3f}', '-i', src, '-frames:v', '1',
                              '-vf', f'scale={w}:{h},format=gray', '-f', 'rawvideo', '-'], timeout=60, binary=True)
    if code != 0 or len(out) < w * h:
        return None
    cols = [0] * w
    for y in range(1, h):
        row, up = y * w, (y - 1) * w
        for x in range(1, w):
            p = out[row + x]
            cols[x] += abs(p - out[row + x - 1]) + abs(p - out[up + x])
    return cols


def best_window(cols, win):
    """宽 win 的框放在哪装下的细节最多：(起点, 装下的比例)。"""
    total = sum(cols) or 1
    run_sum = sum(cols[:win])
    best, at = run_sum, 0
    for s in range(1, len(cols) - win + 1):
        run_sum += cols[s + win - 1] - cols[s - 1]
        if run_sum > best:
            best, at = run_sum, s
    return at, best / total


def focus(args, ctx):
    """look focus 视频 [--range 起..止] [--n 12] [--to 9:16]：横画面要出竖屏时，看主体在哪、裁成竖屏能装下多少，给能照抄的 cut set scale= x=，
    说哪几格两边都有东西、裁了会切到（比如横屏片子要竖屏，把原画面整条放在中间、上下垫模糊，真正的内容只占中间一半高
    字到手机上很小；该裁的时候不知道往哪裁）。"""
    if '--at' in args:
        from . import witness
        return witness.prepare(args, ctx)
    p = Parser(prog='look focus', add_help=False)
    p.add_argument('src')
    p.add_argument('--range')
    p.add_argument('--n', type=int, default=12)
    p.add_argument('--to', default='9:16')
    a = p.parse_args(args)
    work = Path(ctx['work']).resolve()
    src = source_of(work, a.src)
    m = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*[:x×]\s*(\d+(?:\.\d+)?)\s*', a.to)
    if not m or not float(m[1]) or not float(m[2]):
        raise media.LookError('--to 写要出的画幅，比如 9:16 或 1080x1920。')
    target = float(m[1]) / float(m[2])
    if not 1 <= a.n <= 24:
        raise media.LookError('--n 写 1 到 24：抽几格来看。')
    token = media.DEADLINE.set(time.monotonic() + foreground(ctx))
    try:
        info = media.probe(str(src))
        v = info.get('video') or {}
        if not v.get('width') or not v.get('height') or not info.get('duration'):
            raise media.LookError('读不到画面尺寸或片长，没法看主体在哪。')
        aspect = v['width'] / v['height']
        frac = target / aspect   # 竖屏框占原画面宽的几成
        if frac >= 1:
            raise media.LookError(f'原画面（{v["width"]}×{v["height"]}）已经比 {a.to} 窄了，不用左右裁。')
        lo, hi = (0.0, float(info['duration']))
        if a.range:
            r = re.fullmatch(r'\s*([\d.]+)?\s*\.\.\s*([\d.]+)?\s*', a.range)
            if not r:
                raise media.LookError('--range 写 起..止 秒，比如 --range 12..40。')
            lo, hi = float(r[1] or 0), min(hi, float(r[2] or hi))
            if not lo < hi:
                raise media.LookError('--range 的止要比起大，也不能超出片长。')
        times = [lo + (hi - lo) * (k + 0.5) / a.n for k in range(a.n)]
        w = FOCUS_W
        h = max(8, round(w / aspect))
        win = max(1, round(w * frac))
        got = []
        for t in times:
            cols = detail_columns(str(src), t, w, h)
            if cols is not None and sum(cols):
                at, share = best_window(cols, win)
                got.append((t, cols, (at + win / 2) / w, share))
    finally:
        media.DEADLINE.reset(token)
    if not got:
        raise media.LookError('抽的几格都读不出来，或者全是平的（纯色、黑屏），看不出主体在哪。')
    scale = aspect / target
    centers = sorted(c for _, _, c, _ in got)
    center = min(max(centers[len(centers) // 2], frac / 2), 1 - frac / 2)
    fixed = []
    for t, cols, c, share in got:
        start = round((center - frac / 2) * w)
        fixed.append(sum(cols[start:start + win]) / (sum(cols) or 1))
    x_of = lambda c: round((0.5 - c) * 2 * scale, 2)   # noqa: E731   x 是画面中心往右挪多少，1 等于半个画布宽
    where_word = '中间' if abs(center - 0.5) < 0.1 else ('偏左' if center < 0.5 else '偏右')
    keep = sum(fixed) / len(fixed)
    wide = [t for (t, _, _, share), f in zip(got, fixed) if share < 0.6]
    lines = [f'（这是给要出 {a.to} 画幅的活用的：成片照原画幅出、用户没要 {a.to} 时，不用照下面裁。）',
             f'{rel_of(work, src)} 抽了 {len(got)} 格看 {a.to} 怎么裁：主体大多在画面{where_word}，框放在那里平均装得下 {round(keep * 100)}% 的细节。']
    if keep >= 0.7:
        lines.append(f'裁满竖屏：在 {a.to} 的一集里给这段片子写 cut set 集名 片段 scale={scale:.2f} x={x_of(center):g}（铺满高度，框对准主体），别整条放中间再垫模糊，那样内容只占一小半，字在手机上看不清。')
    elif sum(1 for _, _, _, share in got if share >= 0.7) >= len(got) * 0.6:
        lines.append(f'主体在左右走：按段写不同的 x（表里每格都有），或者给 x 打关键帧跟着走；scale={scale:.2f} 铺满高度。')
    else:
        lines.append('内容铺得很开，裁成竖屏会切掉不少：这几段用模糊垫底，原画面放大到 scale=1.3 到 1.6 让主体大一点；字多的画面（课件、截图）拆成上下两块重排更清楚。')
    if wide:
        lines.append('这几格两边都有东西，裁了会切到（多半是字）：第 ' + '、'.join(secs(round(t, 1)) for t in wide[:8]) + ' 秒，这几段单独看一眼再定。')
    rows = ['秒数\t主体中心（0 是最左，1 是最右）\t框放在那里装得下\tx']
    rows += [f'{secs(round(t, 2))}\t{c:.2f}\t{round(share * 100)}%\t{x_of(min(max(c, frac / 2), 1 - frac / 2)):g}' for t, _, c, share in got]
    out = own_folder(work, str(own_folder(work, ctx['scratch']) / ('look_' + uuid.uuid4().hex[:12])))
    out.mkdir(parents=True)
    (out / '主体位置.tsv').write_text('\n'.join(rows) + '\n', encoding='utf-8')
    lines.append(f'每格的数写在 {rel_of(work, out / "主体位置.tsv")}。')
    return '\n'.join(lines), 0


def rel_of(work, path):
    return Path(path).resolve().relative_to(work).as_posix()


def run(args, ctx):
    """看完了，看的是时刻往回跳过的 ts、mpg 的，回话后面加一句：看到的可能不是预览里的那一处。查太久、查不成的不说。"""
    said, code = _run(args, ctx)
    work = Path(ctx['work'])
    for x in args if code == 0 else ():
        try:
            path = (work / x).resolve()
            if path.is_file() and path.is_relative_to(work.resolve()) and jumped(path, work):
                return f'{said}\n{clock.LOOK}', code
        except (OSError, ValueError, TypeError):
            continue
    return said, code


def jumped(path, work):
    """时刻往回跳过没有。看图最多等 15 秒，很大的一份查不完：记一笔，同一份不再为看图从头查，不然每看一次都白等。打码、出片那边照旧要查完，查完记下来的这里也认。"""
    st = path.stat()
    tried = work / clock.BOOK / ('看图没查完_' + hashlib.sha1(f'{path}|{st.st_size}|{st.st_mtime_ns}'.encode()).hexdigest()[:20])
    try:
        return clock.jump(path, work, .05 if tried.is_file() else 15) is not None
    except clock.Unread:
        tried.parent.mkdir(parents=True, exist_ok=True)
        tried.touch()
        return False


def _run(args, ctx):
    """前台至多等 100 秒，长活交给草稿目录中的后台任务。"""
    began = time.monotonic()
    try:
        args = list(args)
        wait = 0.0
        async_requested = '--wait' in args
        if '--wait' in args:
            i = args.index('--wait')
            wait = float(args[i+1])
            del args[i:i+2]
            if not math.isfinite(wait) or wait < 0:
                raise ValueError('--wait 要在 0 到 100 秒之间。')
            wait = min(wait, 100.0)   # 写多了就按 100 秒等（原来 --wait 写多了就被拒，模型反复撞；前台一次最多等 100 秒）
        if not args or any(x in ('help','--help','-h') for x in args):
            if args[:1] in (['scope'], ['timeline']):   # 新命令的写法各自带着
                from . import scope, strip
                return (scope if args[0] == 'scope' else strip).USAGE, 0
            if args[:1] == ['focus']:
                from . import witness
                return witness.USAGE + '\nlook focus 视频 [--range 起..止] [--n 12] [--to 9:16] 查看横转竖裁切。', 0
            return execute(args,ctx)
        if args[0] == 'review':
            if len(args) != 1 or async_requested:
                return 'look review 不接收文件、秒数或其他参数，只按本轮实际读取记录核对。', 1
            from . import handover
            return handover.record(ctx)
        if args[0] == 'compose':
            from . import compose
            return compose.run(Parser(prog='look compose', add_help=False), args[1:], ctx, source_of)
        if args[0] == 'layout':
            from . import layout
            return layout.run(Parser(prog='look layout', add_help=False), args[1:], ctx, source_of)
        if args[0] == 'gallery':
            return gallery(args[1:], ctx)
        if args[0] == 'scope':   # 示波器
            from . import scope
            return scope.run(args[1:], ctx, source_of, own_folder)
        if args[0] == 'timeline':   # 一集的缩略图带和波形
            from . import strip
            return strip.run(args[1:], ctx, source_of, own_folder)
        if args[0] == 'probe' and len(args) >= 2 and not args[1].startswith('-') and (len(args) > 2 and not args[2].startswith('-') or any(ch in args[1] for ch in '*?')
                                                                                 or (Path(ctx['work']) / args[1]).is_dir()):
            return probe_many(args[1:], ctx)
        if args[0] == 'focus':
            return focus(args[1:], ctx)
        if args[0] == 'ocr':   # 估计要四分钟以上的转后台；先等着，快的当场回
            m = ocr_module()
            slow = None if async_requested else m.too_slow(args[1:], ctx)
            if async_requested or slow:
                work = Path(ctx['work']).resolve()
                scratch = own_folder(work, ctx['scratch'])
                return waiting(jobs.start(args, ctx, work, scratch, wait if async_requested else max(0.0, min(SLOW_WAIT, foreground(ctx) - 5) - (time.monotonic() - began))), work, scratch, ctx, args, slow)
            return m.ocr(args[1:], ctx)
        if args[0] in MONTAGE:   # 估计慢的转后台；先等着，快的当场回
            m = montage_module()
            slow = m.too_slow(args[0], args[1:], ctx) if not async_requested and hasattr(m, 'too_slow') else None
            if async_requested or slow:
                work = Path(ctx['work']).resolve()
                scratch = own_folder(work, ctx['scratch'])
                return waiting(jobs.start(args, ctx, work, scratch, wait if async_requested else max(0.0, min(SLOW_WAIT, foreground(ctx) - 5) - (time.monotonic() - began))), work, scratch, ctx, args, slow)
            return getattr(m, args[0])(args[1:], ctx)
        if args[0] == 'shots':   # 片子加起来长的转后台；先等着，快的当场回
            asked_shots = shot_args(args[1:])
            ok_span = math.isfinite(asked_shots.span) and 2 <= asked_shots.span <= 300   # 写错的 --span 留给前台说清楚，不先起后台
            total, why = 0, None
            if not async_requested:
                if asked_shots.around:
                    if ok_span:
                        total = sum(hi - lo for lo, hi, _ in around_windows(at_seconds(asked_shots.around), asked_shots.span)) / 2
                else:
                    end = began + min(8, foreground(ctx) / 2)
                    token = media.DEADLINE.set(end)
                    try:
                        for film in shot_films(Path(ctx['work']).resolve(), asked_shots.src):
                            total += film_length(film)
                            if total > SHOTS_BACKGROUND:
                                break
                            if time.monotonic() >= end:
                                why = '片长还没量完'
                                break
                    finally:
                        media.DEADLINE.reset(token)
            if async_requested or why or total > SHOTS_BACKGROUND:
                work = Path(ctx['work']).resolve()
                scratch = own_folder(work, ctx['scratch'])
                if total > SHOTS_BACKGROUND:
                    why = f'要扫的片段超过 {SHOTS_BACKGROUND} 秒'
                return waiting(jobs.start(args, ctx, work, scratch, wait if async_requested else max(0.0, min(SLOW_WAIT, foreground(ctx) - 5) - (time.monotonic() - began))), work, scratch, ctx, args, why)
            return shots(args[1:], ctx)
        work = Path(ctx['work']).resolve()
        scratch = own_folder(work,ctx['scratch'])
        if args[0] == 'job':
            if len(args) != 2:
                raise ValueError('取结果请写 look job 编号。')
            return waiting(jobs.fetch(args[1],work,scratch,wait,ctx.get('emit'),ctx),work,scratch,ctx)
        # 取帧通常很快，默认同步；明确 --wait 或整段声音改走编号。
        if '--wait' in list(map(str, args)):
            raise ValueError('--wait 不要重复填写。')
        many_frames = False
        if args[0] in ('frames','sheet'):
            at = parser().parse_args(args).at
            many_frames = bool(at and sum(len(part.split(',')) for part in at)>24)
        slow = too_slow(parser().parse_args(args),work) if args[0] in COMPACT and not (async_requested or many_frames) else None
        if async_requested or many_frames or slow or '--range' not in args and args[0]=='listen':
            picked = parser().parse_args(args)   # 后台任务起之前先看要读的文件在不在项目里
            source_of(work, picked.src)
            if getattr(picked, 'ref', None):
                source_of(work, picked.ref, '参考声音')
            if getattr(picked, 'out', None):
                inside(work, picked.out)
            if slow:   # 只是估计慢：先等着，跑得快的这条命令就回图，跑不完才回「还在抽」
                wait = max(0.0, min(SLOW_WAIT, foreground(ctx) - 5) - (time.monotonic() - began))
            return waiting(jobs.start(args,ctx,work,scratch,wait),work,scratch,ctx,args,slow)
        return execute(args,ctx)
    except (media.LookError,ValueError,KeyError,IndexError,TypeError,OSError) as exc:
        return json.dumps(dict(ok=False,error=scrub(exc,ctx.get('work'))+' 请用 look help 看写法。'),ensure_ascii=False),1


def scrub(text, work):
    """回给 AI 和用户的话里不带本机的完整路径：项目文件夹的前缀去掉、只留项目里的位置，用户目录名也抹掉。"""
    out = str(text)
    if work:
        root = Path(work)
        for base in {str(root), str(root.resolve()), os.path.abspath(root)}:
            for form in {base, base.replace('\\', '/'), base.replace('/', '\\'), base.replace('\\', '\\\\')}:   # 最后一种是报错文字里把路径写成 repr 的样子
                if form:
                    out = re.sub(re.escape(form) + r'[\\/]?', '', out, flags=re.I)
    out = re.sub(r'[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s:*?"<>|]+', '~', out)
    return re.sub(r'(?<![\w.])/(?:Users|home)/[^/\s:*?"<>|]+', '~', out) if sys.platform == 'darwin' else out   # Mac 的用户目录
