"""look ocr：认出画面上的硬字幕，按时间合并成一张表。只用 ffmpeg 和 Windows 自带的文字识别（Windows.Media.Ocr，经系统的 PowerShell 调），不装别的。

画面底部有硬字幕时，模型常常切一堆图拆给帮手抄字，
很费时间，还容易到时限一个字没交。look ocr 一条命令：按间隔抽帧、裁出字幕那一条、认字、相邻几格一样的并成一行，存成「起、止、字」的 .tsv。
"""
import argparse
import difflib
import json
import math
import os
import re
import shutil
import sys
import time
import tempfile
import uuid
from collections import Counter
from pathlib import Path

from . import jobs, media, traced, video

USAGE = 'look ocr 视频 [--range 起..止] [--every 0.5] [--box bottom,0.3] [--lang zh-Hans-CN] [--any] [--tsv 存成.tsv]'
EVERY = 0.5          # 默认每隔几秒认一格：字幕一句常见一到三秒，半秒一格不漏句
EVERY_LONG = 1.0     # 片段超过 LONG 秒、没写 --every 时一秒一格（30 分钟的片子半秒一格就是三千多格，后台时限里认不完）
LONG = 600
BATCH = 200          # 一次交给 ocr.ps1 认几格：到时限被打断时，前面几批已经认出的照样交回
TINY = (160, 24)     # 比相邻格子有没有换字用的小灰度图（再小，白字笔画会被平均成灰，换了字也看不出来）
MOVED = 24           # 小图上一个点的亮度变了这么多算变了
SAME_SHARE = 0.004   # 变了的点不到这么多成，算这一格和上一个认过的格子是同一格字，照抄不再认；画面在动就多认几格，宁可多认不漏句
BOX = 'bottom,0.3'   # 默认认画面下面 30% 那一条：硬字幕多在这里；字在上面写 --box top,0.3，整个画面写 --box all
MAX_FRAMES = 6000    # 一次最多认几格（半秒一格是 50 分钟），多了分段
WIDE = 1280          # 裁出来的那一条放大或缩小到这么宽再认：小片源的字太小认不出
SLOW = 240           # 估计要这么多秒以上（取帧加认字）就转后台
SAME = 0.6           # 相邻两格的字像到这个程度算同一句（认错一两个字的也并起来）
MIDDLE = (0.3, 0.7)  # 字幕横着居中：一行字的中点不在这一段、又不到半个画面宽的，多半是片头字幕表、招牌这类，不收（--any 全收）
SCRIPT = Path(__file__).resolve().with_name('ocr.ps1')
LINUX_SCRIPT = Path(__file__).resolve().with_name('ocr_linux.py')
MACOS_SCRIPT = Path(__file__).resolve().with_name('ocr_macos.py')
CJK = re.compile(r'(?<=[^\x00-\x7f])\s+(?=[^\x00-\x7f])')   # Windows 认中文时字和字之间带空格：去掉中文之间的，英文词之间的留着
NOISE = re.compile(r'[\s\W_]+', re.U)


class Parser(argparse.ArgumentParser):
    def __init__(self, *a, **k):
        super().__init__(*a, add_help=False, allow_abbrev=False, **k)

    def error(self, message):
        raise media.LookError(f'参数写法不对：{paths().plain(message)}。写法：{USAGE}')


def ocr_args(args):
    p = Parser(prog='look ocr')
    p.add_argument('src')
    p.add_argument('--range', dest='span')
    p.add_argument('--every', type=float)   # 不写：片段 10 分钟以内半秒一格，更长一秒一格
    p.add_argument('--box', default=BOX)
    p.add_argument('--lang', default='')
    p.add_argument('--tsv')
    p.add_argument('--any', action='store_true')   # 不只收居中的行：字幕靠左、靠右的片子用
    a = p.parse_args(args)
    if a.every is not None and (not math.isfinite(a.every) or not 0.1 <= a.every <= 30):
        raise media.LookError('--every 写 0.1 到 30 之间的秒数，比如 --every 0.5。')
    if a.lang and not re.fullmatch(r'[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8}){0,2}', a.lang):
        raise media.LookError('--lang 写语言代号，比如 zh-Hans-CN、zh-Hant-HK、ja、en-US。')
    return a


def paths():
    from . import main   # main 也 import 这里，放到用时再取，免得互相引用
    return main


def span_of(a, info):
    whole = float(info.get('duration') or 0)
    lo, hi = media.parse_range(a.span, whole) if a.span else (0.0, whole)
    lo, hi = max(0.0, lo), min(whole, hi)
    if not hi > lo:
        raise media.LookError(f'--range 要落在片长 {paths().secs(whole)} 秒以内，起点早于终点。')
    return lo, hi


def box_of(spec, info):
    if str(spec).strip().lower() in ('all', '整个', '全部', 'full'):
        return None
    return video.parse_box(spec, info)


def too_slow(args, ctx):
    """估计要四分钟以上的转后台：交回一句原因，快的交回 None。抽帧按约 20 倍速、认字每格约 0.05 秒估。"""
    try:
        a = ocr_args(args)
        work = Path(ctx['work']).resolve()
        src = paths().source_of(work, a.src)
        if a.tsv:
            named_table(paths(), work, a.tsv)
        info = media.probe(str(src))
        lo, hi = span_of(a, info)
    except media.LookError:
        return None   # 写错的参数交给命令本身去说
    frames = (hi - lo) / (a.every or (EVERY if hi - lo <= LONG else EVERY_LONG))
    guess = (hi - lo) / 20 + frames * 0.05   # 实测每格约 0.1 秒，字没变的格子照抄不认，按一半算
    return f'要认 {paths().secs(round(hi - lo))} 秒、{int(frames)} 格' if guess > SLOW and frames <= MAX_FRAMES else None


def powershell():
    """系统自带的 Windows PowerShell：先认系统目录里那一个，不照 PATH 找（免得项目里放个同名程序就被拿去跑）。"""
    root = os.environ.get('SystemRoot') or os.environ.get('windir') or 'C:/Windows/'
    fixed = Path(root) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    if fixed.is_file():
        return str(fixed)
    return shutil.which('powershell.exe') if os.name == 'nt' else None


def tidy(line):
    return CJK.sub('', str(line)).strip()


def centered(line, width):
    """这一行是不是居中的字幕：中点在画面中间那一段，或者本身就有半个画面宽。读不到位置的照收。"""
    try:
        left, right, width = float(line['left']), float(line['right']), float(width)
    except (KeyError, TypeError, ValueError):
        return True
    if not width > 0:
        return True
    mid = (left + right) / 2 / width
    return MIDDLE[0] <= mid <= MIDDLE[1] or (right - left) >= width / 2


def lines_of(row, any_place):
    """一格认出的几行：(收下的字, 没收的行数)。"""
    kept, dropped = [], 0
    for line in row.get('lines') or []:
        text = tidy(line.get('text') if isinstance(line, dict) else line)
        if not text:
            continue
        if any_place or not isinstance(line, dict) or centered(line, row.get('width')):
            kept.append(text)
        else:
            dropped += 1
    return ' / '.join(kept), dropped


def key(text):
    return NOISE.sub('', text).casefold()


def best(texts):
    """同一句认了几格，挑一个说法：字数一样的逐字投票（「什么」「仕么」「什云」投出「什么」），不一样就取出现最多的、再取最长的。"""
    texts = [t for t in texts if t]
    if not texts:
        return ''
    sizes = Counter(len(t) for t in texts)
    size, votes = sizes.most_common(1)[0]
    same = [t for t in texts if len(t) == size]
    if votes >= 2:
        return ''.join(Counter(t[k] for t in same).most_common(1)[0][0] for k in range(size))
    counted = Counter(texts)
    return max(texts, key=lambda t: (counted[t], len(t)))


def merge(read, every, end, independent=None, keep_short=False):
    """read：[(秒, 字)]，按时间排好，字为空的是那一格没认出字。相邻几格像同一句的并成一行：(起, 止, 字)。"""
    rows, group = [], []

    def close(upto):
        if group:
            votes = [t for sec, t in group if independent is None or sec in independent]
            word = best(votes)
            if independent is not None and len(set(votes)) > 1:
                # 系统不提供单字置信度。不同长度的识别无法按位置投票，标整句。
                if any(len(t) != len(word) for t in votes):
                    word += '？'
                else:
                    word = ''.join(ch + ('？' if sum(t[i] == ch for t in votes)*3 < 2*len(votes) else '')
                                   for i, ch in enumerate(word))
            rows.append((group[0][0], min(upto, end), word))

    for t, text in read:
        if not text:
            close(t)
            group = []
            continue
        if group and difflib.SequenceMatcher(None, key(group[-1][1]), key(text)).ratio() >= SAME:
            group.append((t, text))
            continue
        close(t)
        group = [(t, text)]
    close(read[-1][0] + every if read else end)
    minimum = 1 if keep_short else 2
    return [(s, e, w) for s, e, w in rows if len(key(w)) >= minimum]


def tiny_frames(raw, n):
    """同一条 ffmpeg 另出的 160×24 小灰度图，一格一段 bytes；长短对不上交回 None（就每格都认）。"""
    size = TINY[0] * TINY[1]
    if n <= 0 or len(raw) < size * n:
        return None
    return [raw[k * size:(k + 1) * size] for k in range(n)]


def to_read(frames):
    """哪几格要认，哪几格照抄前面认过的那一格：交回 [每一格用第几格的字]。和上一个认过的格子比，变了的点不到 SAME_SHARE 才照抄。"""
    use, last = [], None
    for k, f in enumerate(frames):
        if last is not None:
            ref = frames[last]
            moved = sum(1 for x, y in zip(ref, f) if abs(x - y) > MOVED)
            if moved <= SAME_SHARE * len(f):
                use.append(last)
                continue
        use.append(k)
        last = k
    return use


def strip_pages(work, folder, frames, keep, lo, every, film=None, first=0):
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:   # 插件约定：第三方库可选，没装时照实说
        return [], ['没装 Pillow，按秒拼图未核。']
    pages, errors = [], []
    try:
        font = ImageFont.load_default(size=20)
    except TypeError:
        font = ImageFont.load_default()
    canvas, cells = None, []

    def done():
        canvas.crop((0, 0, canvas.width, y)).save(work / pages[-1], quality=90)
        if film:
            traced.keep(work, pages[-1], [(film, first + c * every) for c in cells], '认字')
        cells.clear()
    for k in keep:
        try:
            with Image.open(frames[k]) as im:
                im.thumbnail((960, 640))
                tile = im.convert('L')
        except OSError:
            errors.append(f'第 {k+1} 格拼图未核，解码失败。')
            continue
        if canvas is None or y + tile.height > 2400:
            if canvas is not None:
                done()
            pages.append((folder / f'字幕条_{len(pages)+1:03d}.jpg').relative_to(work).as_posix())
            canvas = Image.new('L', (tile.width + 126, 2400), 24)
            y = 0
        cells.append(k)
        canvas.paste(tile, (126, y))
        ImageDraw.Draw(canvas).text((4, y), f'{lo+k*every:.2f}s', font=font, fill=255)
        y += max(26, tile.height) + 3
    if canvas is not None:
        done()
    return pages, errors


def ocr(args, ctx, background=False, deadline=None):
    """look ocr 视频 [--range 起..止] [--every 0.5] [--box bottom,0.3] [--lang zh-Hans-CN] [--tsv 存成.tsv]"""
    a = ocr_args(args)
    main = paths()
    work = Path(ctx['work']).resolve()
    src = main.source_of(work, a.src)
    if not src.is_file():
        raise media.LookError(f'项目里没有 {a.src}。')
    given = named_table(main, work, a.tsv) if a.tsv else None   # 存到哪先查（项目里、不进 .creator 内部），别认完了才说不能写
    shell = powershell() if os.name == 'nt' else None
    missing = ''
    if os.name == 'nt':
        if not shell or not SCRIPT.is_file():
            missing = '找不到 Windows PowerShell 或认字脚本'
    elif sys.platform == 'darwin':
        if not MACOS_SCRIPT.is_file() and not LINUX_SCRIPT.is_file():
            missing = '找不到 macOS 离线认字脚本（ocr_macos.py）'
    elif not LINUX_SCRIPT.is_file():
        missing = '找不到 Linux 离线认字脚本（ocr_linux.py）'
    folder = main.own_folder(work, str(main.own_folder(work, ctx['scratch']) / ('look_' + uuid.uuid4().hex[:12])))
    folder.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix='认字用的图_', ignore_cleanup_errors=True) as shots:   # 不挪出去：取的图只给认字用，用完就收
        return read_frames(a, ctx, work, src, given, shell, missing, folder, Path(shots), background, deadline)


def read_frames(a, ctx, work, src, given, shell, missing, folder, shots, background, deadline):
    main = paths()
    token = media.DEADLINE.set(deadline if deadline is not None else time.monotonic() + (jobs.MAX_SECONDS if background else main.foreground(ctx)))
    notes, data, code, err, upto = [], {'rows': []}, 0, '', None
    try:
        info = media.probe(str(src))
        if not info.get('video'):
            raise media.LookError(f'{a.src} 里没有画面。')
        lo, hi = span_of(a, info)
        from . import masked
        film, first, _ = masked.safe(work, src, lo, hi - lo, '认字', media.LookError)
        src = work / film
        every = a.every or (EVERY if hi - lo <= LONG else EVERY_LONG)
        if not a.every and every != EVERY:
            notes.append(f'片段有 {main.secs(round(hi - lo))} 秒，超过 {LONG // 60} 分钟，这次每 {main.secs(every)} 秒认一格（要更密写 --every 0.5）。')
        count = math.ceil((hi - lo) / every)
        if count > MAX_FRAMES:
            raise media.LookError(f'每 {main.secs(every)} 秒一格要认 {count} 格，一次最多 {MAX_FRAMES} 格。分段认（--range），或者把 --every 调大。')
        box = box_of(a.box, info)
        crop = f'crop={box[2]}:{box[3]}:{box[0]}:{box[1]},' if box else ''
        step = f'fps=1/{every}:start_time=0:round=up'   # 第 k 格就是起点后第 k×every 秒那一帧
        graph = (f'[0:v:0]{step},{crop}split=2[big][small];[big]scale={WIDE}:-2:flags=lanczos,format=gray[read];'
                 f'[small]scale={TINY[0]}:{TINY[1]},format=gray[tiny]')
        tiny = shots / '小图.raw'
        code, _, err = media.ffmpeg(['-ss', f'{first:.3f}', '-t', f'{hi - lo:.3f}', '-i', str(src), '-filter_complex', graph,
                                     '-map', '[read]', '-y', str(shots / '%06d.png'), '-map', '[tiny]', '-f', 'rawvideo', '-y', str(tiny)], timeout=3600)
        if code or not any(shots.glob('*.png')):
            raise media.LookError(f'从 {a.src} 取图没成，字幕未核：{err.strip()[-200:]}。试试 look sheet "{a.src}" --n 16。')
        frames = sorted(shots.glob('*.png'))
        try:
            small = tiny_frames(tiny.read_bytes(), len(frames))
        except OSError:
            small = None
        use = to_read(small) if small else list(range(len(frames)))
        wanted = sorted(set(use))
        batches = [wanted[i:i + BATCH] for i in range(0, len(wanted), BATCH)]
        for n, part in enumerate(batches):
            if missing:
                break
            sub = shots / f'批{n:03d}'
            sub.mkdir()
            for k in part:
                frames[k] = frames[k].replace(sub / frames[k].name)
            result = folder / f'认字结果_{n:03d}.json'
            try:
                if os.name == 'nt':
                    cmd = [shell, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(SCRIPT),
                           '-Dir', str(sub), '-Out', str(result)] + (['-Lang', a.lang] if a.lang else [])
                elif sys.platform == 'darwin' and MACOS_SCRIPT.is_file():
                    vision_cache = main.own_folder(work, ctx['scratch']) / '.vision_ocr_cache'
                    cmd = [sys.executable, '-B', str(MACOS_SCRIPT), '--dir', str(sub), '--out', str(result), '--cache-dir', str(vision_cache)] + (['--lang', a.lang] if a.lang else [])
                else:
                    cmd = [sys.executable, '-B', str(LINUX_SCRIPT), '--dir', str(sub), '--out', str(result)] + (['--lang', a.lang] if a.lang else [])
                code, _, err = media.run(cmd, timeout=3600)
            except media.TimeUp:
                upto = part[0]
                if not data['rows']:
                    missing = '认字超时'
                break
            except (media.LookError, OSError) as exc:
                missing = str(exc)
                break
            try:
                got = json.loads(result.read_text(encoding='utf-8-sig'))
            except (OSError, ValueError):
                got = {}
            if not isinstance(got, dict):
                got = {}
            if got.get('error') or code != 0 or not isinstance(got.get('rows'), list):
                data = got if got else {'rows': None}
                break
            data['rows'] += got['rows']
            data['lang'] = got.get('lang')
    finally:
        media.DEADLINE.reset(token)
    if data.get('error') == 'nolang':
        have = '、'.join(data.get('have') or []) or '一种也没有'
        missing = f'缺少 {a.lang or "中文"} 光学字符识别，已安装 {have}'
    elif data.get('error') == 'models_missing':
        missing = str(data.get('detail') or '缺少离线 OCR 模型（PP-OCRv5 ONNX）').strip()[:200]
    elif code or data.get('error') or data.get('rows') is None:
        missing = str(data.get('detail') or err or '识别脚本没返回有效结果').strip()[:160]
    if missing:
        data = {'rows': []}
    said, aside = {}, 0
    for row in data['rows']:
        m = re.fullmatch(r'(\d+)\.png', str(row.get('name') or '')) if isinstance(row, dict) else None
        if m:
            text, dropped = lines_of(row, a.any)
            aside += dropped
            said[int(m.group(1)) - 1] = text
    # 认字失败时保留所有不同的格子。认出相同字幕的连续格子只印一次。
    keep = [k for i, k in enumerate(wanted) if not i or not said.get(k) or said[k] != said.get(wanted[i-1])]
    pages, errors = strip_pages(work, folder, frames, keep, lo, every, src, first)
    notes += [f'去重后 {len(keep)} 格，按秒核字看拼图：', *pages, *errors]
    if missing or not any(said.values()):
        reason = missing or '没有认出可用文字，试加 --any 或 --box all'
        if not pages:
            raise media.LookError(f'文字识别未核，{reason}。拼图也失败了。试试 look sheet "{a.src}" --n 16 --box {a.box}。')
        if callable(ctx.get('emit')):
            ctx['emit']('evidence', command='ocr', source=src.relative_to(work).as_posix(), files=pages)
        return '\n'.join([f'字幕未核，{reason}。只出拼图，未写字幕表。请按图上秒数读字。', *notes]), 0
    last = len(use) if upto is None else upto
    read = [(lo + k * every, said.get(use[k], '')) for k in range(last) if use[k] in said or upto is None]
    read.sort()
    end_at = hi if upto is None else lo + last * every
    rows = merge(read, every, end_at, {lo + k * every for k in wanted}, keep_short=a.any)
    if not rows:
        return '\n'.join(['字幕未核，没有可用的句子，未写字幕表。单字台词可加 --any。', *notes]), 1
    if any('？' in w for _, _, w in rows):
        notes.append('识别有分歧的字后会加问号，长短不一时加在句末。请看拼图核对原标点。')
    if len(said) < len(wanted):
        notes.append(f'有 {len(wanted)-len(said)} 格未核，请看拼图。')
    table = given or folder / '认出的字幕.tsv'
    table.parent.mkdir(parents=True, exist_ok=True)
    from .new_files import save_new
    from .outputs import kept
    asked = table.relative_to(work).as_posix()
    table = table.with_name(save_new(table, '起\t止\t字\n' + ''.join(
        f'{main.secs(round(s, 2))}\t{main.secs(round(e, 2))}\t{w}\n' for s, e, w in rows)))
    shown = table.relative_to(work).as_posix()
    where = '整个画面' if box is None else f'画面上 {a.box} 那一块'
    lines = [f'认了 {a.src} 第 {main.secs(round(lo, 1))} 到 {main.secs(round(end_at, 1))} 秒{where}，每 {main.secs(every)} 秒一格共 {last} 格'
             f'（字没变的格子照抄前一格，真认了 {len([k for k in wanted if k < last])} 格），认出 {len(rows)} 句（{data.get("lang") or "系统默认语言"}），'
             f'存在 {shown}（每行：起、止、字，秒数是片子里的秒数）。' + kept(asked, shown, True)] + notes
    if upto is not None:
        lines.append(f'时限到了，只认到第 {main.secs(round(end_at, 1))} 秒；接着认写 look ocr {a.src} --range {main.secs(round(end_at, 1))}..{main.secs(round(hi, 1))}'
                     + (f' --every {main.secs(every)}' if a.every else '') + '（长的加 --wait 0 放到后台）。')
    if aside:
        lines.append(f'另有 {aside} 行字不在画面中间（片头字幕表、招牌这类），没收；这部片子的字幕本来就靠边的，加 --any 全收。')
    lines.append('前几句：' + '；'.join(f'{main.secs(round(s, 1))}-{main.secs(round(e, 1))} {w}' for s, e, w in rows[:12]) + ('……' if len(rows) > 12 else '。'))
    lines.append('机器认字会把形近的字认错（「呢」认成「昵」这类），每句是几格投票出来的；人名、专有名词和拿不准的句子，用 look frames 视频 --at 秒数 --box '
                     f'{a.box} 打开那一格核对。起止按每 {main.secs(every)} 秒一格估，差半格以内。')
    if callable(ctx.get('emit')):
        ctx['emit']('evidence', command='ocr', source=src.relative_to(work).as_posix(), files=[shown, *pages])
    return '\n'.join(lines), 0


def named_table(main, work, given):
    """--tsv 给的位置：项目里、.tsv 结尾、路上没有链接、不进 .creator 内部（草稿区除外），和 look 别的输出同一把尺。"""
    if not given.lower().endswith('.tsv'):
        raise media.LookError('--tsv 写一个 .tsv 文件名，比如 文案/字幕原文.tsv。')
    return main.inside(work, given)
