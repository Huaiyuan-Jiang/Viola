"""beatcut：卡点混剪确定性辅助工具（歌词截段算时间、镜头单子核对与合并、出片前时间线对拍与对齐检查）。

只用 Python 标准库与可选 ffprobe，不联网、不改写时间线 JSON，严格限制在项目工作目录内读写。"""
import argparse
import contextvars
from itertools import accumulate, combinations
import json
import math
import os
import re
import shutil
import subprocess
from bisect import bisect_left, bisect_right
from collections import deque
from pathlib import Path, PureWindowsPath

from . import beat_table
from .new_files import candidates, save_new

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
MAX_BYTES = 10 * 1024 * 1024   # 10 MiB 文本/JSON 上限
USAGE = (
    '用法：beatcut lyrics|plan|snap|check|merge|audit …\n'
    '只找拍点用 look beats 音乐文件 --near 秒数，可加 --tsv 拍点.tsv，不需要歌词。\n'
    '- beatcut lyrics 歌词文档 --in 起 --dur 长 [--beats 拍点.tsv] [--skip 词1,词2] [--out .creator/scratch/歌词.srt]\n'
    '- beatcut plan --lyrics 歌词.srt --shots 2,3 --dur 10 --bpm 120 --min 1 --max 3 [--candidates 候选.tsv --max-use 1] [--out 排拍.tsv] 按每句镜数分拍。\n'
    '- beatcut snap 单子.tsv --dur 目标秒 [--min 1 --max 3] [--beats 拍点.tsv --in 起 | --bpm 速度] [--max-window 14] [--batch-rows 12] [--batch-span 150] [--out .creator/scratch/挑段单子_踩拍.tsv]\n'
    '- beatcut check 单子.tsv --dur 目标秒 [--in 音乐入点] [--bpm 速度 | --beats 拍点.tsv] [--max-shots 48] [--max-span 1500]\n'
    '- beatcut merge 原挑段单子.tsv 画面单子1.tsv [画面单子2.tsv …] [--dur 目标秒] [--out .creator/scratch/画面单子_全.tsv]\n'
    '- beatcut audit 集名 [--beats 拍点.tsv] [--in 起] [--dur 目标秒]'
)

PICK_COLS = {
    'src': ('素材', 'media', '视频'),
    'lo': ('从第几秒', 'from', '起'),
    'hi': ('到第几秒', 'to', '止'),
    'dur': ('用几秒', 'dur', '长度'),
    'near': ('靠近第几秒', 'near', '靠近'),
    'at': ('放在第几秒', 'at'),
    'why': ('为什么', 'why', '理由'), 'origin': ('原行号',),
}

TIME_TOKEN = r'(?:\d{1,2}:)?\d+(?:\.\d+)?'
RANGE_PAT = re.compile(
    rf'^\s*(?:\d{{1,3}}[\s.\u3000|]+)?'
    rf'(?P<s>{TIME_TOKEN})\s*(?:[-–—~～至到]+)\s*(?P<e>{TIME_TOKEN})'
    rf'[\s|│\u3000]+(?P<w>.+?)\s*$'
)
TABLE_RANGE_PAT = re.compile(
    rf'^\s*[^|\n]{{1,20}}\|\s*(?P<s>{TIME_TOKEN})\s*(?:[-–—~～至到]+)\s*(?P<e>{TIME_TOKEN})\s*\|\s*(?P<w>[^|\n]+)'
)
SRT_TIME = re.compile(
    r'^\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,\.]\d{3})\s*$'
)
FILLER_PAT = re.compile(r'^[呜嗯啊哦呃啦呀哈～~….\s（()）哼唱间奏尾声]+$')


class Bad(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def __init__(self, *a, usage_text=USAGE, **k):
        super().__init__(*a, add_help=False, **k)
        self.usage_text = usage_text

    def error(self, message):
        raise Bad(f'参数写法不对（{message}）。\n{self.usage_text}')


def quoted(value):
    s = str(value)
    return '"' + s + '"' if re.search(r"[\s&|()<>^']", s) else s


def secs(v):
    return f'{round(float(v), 3) + 0.0:.3f}'.rstrip('0').rstrip('.')


def parse_num(text, what, low, high):
    try:
        v = float(text)
    except (TypeError, ValueError):
        raise Bad(f'{what} 要写数字，你写的是 {text!r}。') from None
    if not (math.isfinite(v) and low <= v <= high):
        raise Bad(f'{what} 要在 {secs(low)} 到 {secs(high)} 之间，你写的是 {text!r}。')
    return v


def parse_clock(text):
    s = str(text).strip().replace(',', '.')
    parts = s.split(':')
    try:
        if len(parts) == 1:
            v = float(parts[0])
        elif len(parts) == 2:
            v = int(parts[0]) * 60 + float(parts[1])
        elif len(parts) == 3:
            v = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        else:
            raise ValueError
    except ValueError:
        raise Bad(f'时间格式读不懂：{text!r}。') from None
    if not math.isfinite(v) or v < 0:
        raise Bad(f'时间不能是负数或无效值：{text!r}。')
    return v


def srt_clock(t):
    ms = max(0, int(round(float(t) * 1000)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def is_link(path):
    if os.path.islink(path):
        return True
    isj = getattr(os.path, 'isjunction', None)
    if isj:
        try:
            if isj(path):
                return True
        except OSError:
            pass
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003
    except OSError:
        return False


def inside(work, given, what, *, for_write=False, allow_timeline=False):
    raw = str(given or '').strip().strip('"').strip("'")
    if not raw:
        raise Bad(f'少了{what}。')
    win = PureWindowsPath(raw)
    if win.anchor or raw.startswith('\\\\') or ':' in raw or '..' in win.parts or '\x00' in raw:
        raise Bad(f'{what}必须写项目工作目录内的相对路径，不收绝对路径、盘符、流名或 ..：{given!r}。')
    cur = work
    for part in win.parts:
        cur = cur / part
        if is_link(cur):
            raise Bad(f'{what}路径上不能经过符号链接或目录联接：{given!r}。')
    try:
        resolved = cur.resolve()
    except (OSError, RuntimeError, ValueError):
        raise Bad(f'{what}路径解析失败：{given!r}。') from None
    if resolved == work or not resolved.is_relative_to(work):
        raise Bad(f'{what}落到项目工作目录外面了：{given!r}。')
    rel = resolved.relative_to(work)
    parts = [p.lower() for p in rel.parts]
    if parts and parts[0] == '.creator':
        if not (len(parts) > 1 and parts[1] == 'scratch'):
            raise Bad(f'{what}不能读写 .creator 内部目录（.creator/scratch 除外）：{given!r}。')
    if for_write and parts and parts[0] == '时间线' and not allow_timeline:
        raise Bad('beatcut 不直接改写 时间线/ 目录，请把输出放到 .creator/scratch/ 再用 cut 命令操作时间线。')
    return resolved, rel.as_posix()


def read_small(path, what):
    if not path.is_file():
        raise Bad(f'找不到{what}：{path.name}。')
    try:
        if path.stat().st_size > MAX_BYTES:
            raise Bad(f'{what}超过 10 MB 上限，拒绝读取。')
        return path.read_text(encoding='utf-8-sig')
    except UnicodeError:
        raise Bad(f'{what}不是 UTF-8 文本文件，读不出来。') from None
    except OSError as e:
        raise Bad(f'读不了{what}：{e.strerror or type(e).__name__}。') from None


def write_small(path, rel, content, what):
    if is_link(path):
        raise Bad(f'{what}路径是符号链接或目录联接，拒绝写入：{rel}。')
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        return Path(rel).with_name(save_new(path, content)).as_posix()
    except OSError as e:
        raise Bad(f'写不了{what}（{rel}）：{e.strerror or type(e).__name__}。') from None


HINTS = contextvars.ContextVar('beatcut_hints', default=None)   # 这条命令要附在回话末尾的话


def hint(text):
    box = HINTS.get()
    if box is not None and text not in box:
        box.append(text)


def reruns(path):
    """同一条命令重跑，名字已经有了就另存成 名字_2、名字_3。回从这一份起越来越新的几份，它自己在最前。"""
    own, born, found = path.stem.casefold(), path.stat().st_mtime_ns, []
    for p in path.parent.iterdir():
        stem = p.stem.casefold()
        if (stem.startswith(own) and re.fullmatch(r'(_[1-9]\d*)+', stem[len(own):]) and p.suffix.casefold() == path.suffix.casefold()
                and p.is_file() and not is_link(p) and p.stat().st_mtime_ns >= born):
            found.append((p.stat().st_mtime_ns, [int(n) for n in stem[len(own) + 1:].split('_')], p))
    return [path] + [p for *_, p in sorted(found)]


def find_ffprobe():
    env_p = os.environ.get('LOOK_FFPROBE', '').strip()
    if env_p and Path(env_p).is_file():
        return env_p
    return shutil.which('ffprobe') or ''


def probe_duration(path, cache):
    key = str(path)
    if key in cache:
        return cache[key]
    ffp = find_ffprobe()
    if not ffp:
        cache[key] = None
        return None
    try:
        done = subprocess.run(
            [ffp, '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', key],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            timeout=15, creationflags=HIDE,
        )
        if done.returncode == 0 and done.stdout.strip():
            v = float(done.stdout.strip().splitlines()[0])
            if math.isfinite(v) and v > 0:
                cache[key] = v
                return v
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    cache[key] = None
    return None


def read_beats_tsv(work, rel_path):
    path, _ = inside(work, rel_path, '拍点表')
    text = read_small(path, '拍点表')
    beats = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith('#'):
            continue
        cols = [c.strip() for c in s.split('\t')]
        if len(cols) >= 2:
            try:
                t = float(cols[1])
                if math.isfinite(t) and t >= 0:
                    beats.append(t)
            except ValueError:
                continue
    if len(beats) < 2:
        raise Bad(f'拍点表 {rel_path} 里没读到足够的拍点秒数（至少 2 行）。')
    later = reruns(path)[-1]
    if later != path and not beat_table.facts(path)[0]:   # 记着歌名的，该不该换由 newest 看
        hint(f'{path.name} 后来又找过一次拍点，更新的是 {later.name}，这次读的还是 {path.name}。要用新的，把 --beats 换成 {later.relative_to(work).as_posix()} 再跑一次。')
    diffs = sorted(b - a for a, b in zip(beats, beats[1:]) if b - a > 0.05)
    beat_len = diffs[len(diffs) // 2] if diffs else 0.5
    return beats, beat_len


ASK = ('先告诉用户这首歌的拍子听不准，请他自己定：把歌放进时间线，在剪辑页放到想卡的地方，跟着拍子连按 8 下以上 M 打标记，再跑 look beats 音乐 --marks 集名；'
       '或者请他说第一拍在第几秒、每分钟多少拍，再跑 look beats 音乐 --bpm 速度 --first 秒。后面都用它回话里写的那张新拍点表。')


def newest(work, rel_path):
    """这首歌后来又量过、新的另存了一张的，不照旧的那张走。"""
    path, rel = inside(work, rel_path, '拍点表')
    told = beat_table.wrong(path, rel)
    if told:
        raise Bad(told)


def shaky(work, rel_path):
    """拍点表「把握」那一列（look beats 写的）是「没把握」的，回 True。用户自己定的、量得准的、没有这一列的旧表都回 False。"""
    return beat_table.facts(inside(work, rel_path, '拍点表')[0])[4]


# ---------------- 1. lyrics ----------------

def parse_lyrics_doc(text):
    """解析带时间范围的歌词文档（支持 .srt、Markdown 列表/表格、TSV 与「01 20.55–24.11 歌词」行）。"""
    lines = text.splitlines()
    # 先试标准 SRT
    srt_rows = []
    i = 0
    while i < len(lines):
        m = SRT_TIME.match(lines[i])
        if m:
            s, e = parse_clock(m.group(1)), parse_clock(m.group(2))
            i += 1
            buf = []
            while i < len(lines) and lines[i].strip():
                buf.append(lines[i].strip())
                i += 1
            w = ' '.join(buf).strip()
            if w and e > s:
                srt_rows.append((s, e, w))
        else:
            i += 1
    if srt_rows:
        return srt_rows

    rows = []
    for raw in lines:
        s_line = raw.strip()
        if not s_line or s_line.startswith('#'):
            continue
        # 跳过纯表格分隔线或统计表头
        if re.fullmatch(r'[\|\-\s:]+', s_line):
            continue
        # TSV 格式：起\t止\t词
        if '\t' in s_line:
            cols = [c.strip() for c in s_line.split('\t')]
            if len(cols) >= 3:
                try:
                    st, ed = parse_clock(cols[0]), parse_clock(cols[1])
                    if ed > st and cols[2]:
                        rows.append((st, ed, cols[2], True))
                        continue
                except Bad:
                    pass
        # 行首（可选序号）接时间范围接唱词，或两列/三列 Markdown 表格
        clean = s_line.strip('|').strip()
        m = RANGE_PAT.match(clean) or (TABLE_RANGE_PAT.match(clean) if '|' in s_line else None)
        if not m:
            continue
        try:
            st, ed = parse_clock(m.group('s')), parse_clock(m.group('e'))
        except Bad:
            continue
        if ed <= st or ed - st > 60:
            continue
        words = (m.group('w') or '').strip().strip('|').strip()
        if '|' in words:
            cells = [c.strip() for c in words.split('|') if c.strip()]
            words = cells[0] if cells else ''
        if not words or words in ('时间（秒）', '内容', '调色'):
            continue
        rows.append((st, ed, re.sub(r'[\u3000\s]+', ' ', words), '|' in s_line))
    # 剔除包住两条及以上独立歌词的「段落总览」容器行（例如一整段主歌只写了起止的那一行）
    kept_non_container = []
    for idx, (st, ed, w, is_tbl) in enumerate(rows):
        inside_cnt = sum(
            1 for j, (st2, ed2, _, _) in enumerate(rows)
            if j != idx and st2 >= st - 0.1 and ed2 <= ed + 0.1 and (ed2 - st2) < (ed - st) - 1.0
        )
        if inside_cnt >= 2:
            continue
        kept_non_container.append((st, ed, w, is_tbl))
    # 同起点去重：优先非表格或更短的精确唱词行
    dedup, seen = [], {}
    for st, ed, w, is_tbl in sorted(kept_non_container, key=lambda x: (x[0], x[3], x[1] - x[0])):
        key = round(st, 1)
        if key in seen:
            continue
        seen[key] = True
        dedup.append((st, ed, w))
    if dedup:
        return dedup
    # 兜底支持标准 LRC：[mm:ss.xx] 唱词
    lrc = []
    for raw in lines:
        m = re.match(r'^\s*\[(\d{1,2}:\d{2}(?:[.,]\d{1,3})?)\]\s*(.+?)\s*$', raw)
        if not m:
            continue
        try:
            st = parse_clock(m.group(1))
        except Bad:
            continue
        w = m.group(2).strip()
        if w:
            lrc.append((st, w))
    lrc.sort(key=lambda x: x[0])
    out = []
    for idx, (st, w) in enumerate(lrc):
        nxt = lrc[idx + 1][0] - 0.05 if idx + 1 < len(lrc) else st + 4.0
        ed = max(st + 0.5, min(nxt, st + 6.0))
        out.append((st, ed, w))
    return out


def cmd_lyrics(work, args):
    p = Parser(prog='beatcut lyrics')
    p.add_argument('doc')
    p.add_argument('--in', dest='inn', required=True)
    p.add_argument('--dur', required=True)
    p.add_argument('--beats', default='')
    p.add_argument('--skip', default='')
    p.add_argument('--out', default='.creator/scratch/歌词.srt')
    a = p.parse_args(args)

    src_path, src_rel = inside(work, a.doc, '歌词文档')
    out_path, out_rel = inside(work, a.out, '输出字幕路径', for_write=True)
    if not out_rel.lower().endswith('.srt'):
        raise Bad('--out 必须以 .srt 结尾，例如 .creator/scratch/歌词.srt。')
    in_s = parse_num(a.inn, '--in', 0, 360000)
    dur = parse_num(a.dur, '--dur', 4, 3600)
    end_s = in_s + dur
    skips = [w.strip() for w in a.skip.split(',') if w.strip()]

    text = read_small(src_path, '歌词文档')
    all_rows = parse_lyrics_doc(text)
    if not all_rows:
        raise Bad(f'从 {src_rel} 里没解析出带时间范围的歌词行（支持「01 20.55–24.11 歌词」、TSV 或 .srt）。')

    beat_list = None
    kept, warnings = [], []
    if a.beats:
        beat_list, _ = read_beats_tsv(work, a.beats)
        newest(work, a.beats)
        if shaky(work, a.beats):
            beat_list = None
            warnings.append(f'拍点表 {a.beats} 没把握，歌词没有往拍点上靠，用的是歌词自己的时间。')

    for st, ed, w in all_rows:
        if ed <= in_s + 0.1 or st >= end_s - 0.25:
            continue
        if st < in_s - 0.5:
            warnings.append(f'起点 {secs(in_s)} 秒切进了「{w}」（原 {secs(st)} 到 {secs(ed)} 秒）中间，建议把音乐 --in 往前挪到这句开头前的小节头。')
        if any(k in w for k in skips):
            continue
        tl_s = max(0.0, st - in_s)
        tl_e = min(dur - 0.15, ed - in_s)
        if beat_list:
            # 若离某个拍点在 0.12 秒以内，吸附到该拍点
            nearest = min(beat_list, key=lambda bt: abs(bt - st))
            if abs(nearest - st) <= 0.12 and nearest >= in_s:
                tl_s = max(0.0, nearest - in_s)
        if tl_e - tl_s < 0.35:
            continue
        if kept and tl_s < kept[-1][1]:
            prev_s, prev_e, prev_w = kept[-1]
            new_e = max(prev_s + 0.2, tl_s - 0.02)
            kept[-1] = (prev_s, new_e, prev_w)
            tl_s = max(tl_s, new_e + 0.02)
            if tl_e - tl_s < 0.25:
                continue
        kept.append((round(tl_s, 3), round(tl_e, 3), w))

    if not kept:
        raise Bad(f'{src_rel} 里有 {len(all_rows)} 句歌词，但没有一句落在第 {secs(in_s)} 到 {secs(end_s)} 秒之间。检查 --in 和 --dur 是否和原曲歌词时间对齐。')

    # 检查哼唱/空尾风险
    fillers = [w for _, _, w in kept if FILLER_PAT.match(w)]
    if fillers:
        warnings.append(f'区间里包含疑似尾声哼唱/空词（{"、".join(fillers[:3])}），如不需要可加 --skip 呜,哼唱 或把音乐 --dur 缩在点题句后 1.5 到 2.5 秒收尾。')
    tail_gap = dur - kept[-1][1]
    if tail_gap > 6.5:
        warnings.append(f'最后一句歌词在时间线第 {secs(kept[-1][1])} 秒就唱完了，后面还剩 {secs(tail_gap)} 秒无词段；确认是不是拖进了尾声，避免用重复字硬填。')

    blocks = []
    for idx, (s, e, w) in enumerate(kept, 1):
        blocks.append(f'{idx}\n{srt_clock(s)} --> {srt_clock(e)}\n{w}\n')
    out_rel = write_small(out_path, out_rel, '\n'.join(blocks), '输出字幕')

    reply = [
        f'已从 {src_rel} 截取第 {secs(in_s)} 到 {secs(end_s)} 秒（共 {secs(dur)} 秒）的 {len(kept)} 句歌词，写入 {out_rel}（已全部减起点 {secs(in_s)} 秒、无重叠）：'
    ]
    for idx, (s, e, w) in enumerate(kept, 1):
        reply.append(f'{idx:02d}. {secs(s)}–{secs(e)}s  {w}')
    for warn in warnings:
        reply.append('提醒：' + warn)
    reply.append(
        f'放上时间线（若片源含底部新闻条或自带字幕，直接放顶部避压字）：'
        f'cut subs 集名 {quoted(out_rel)} --track t1 --replace y=0.83 size=7.5 bold=true color=#FFD84D stroke_color=#000000 stroke_width=0.35 bg_color=#000000 bg_alpha=0.65 --why "卡拍歌词放顶部避压字"'
    )
    return '\n'.join(reply), 0


# ---------------- 按句排拍 ----------------

TIMING_HEADER = '句号\t歌词\t起秒\t止秒\t拍数\t用几秒'
PICK_HEADER = '素材\t从第几秒\t到第几秒\t用几秒\t靠近第几秒\t为什么'


def short_average(n, duration, minimum):
    if n * minimum <= duration + 1e-9:
        return ''
    limit = math.floor((duration + 1e-9) / minimum)
    return (f'提醒：{n} 镜平均 {duration / n:.2f} 秒，低于每镜 {secs(minimum)} 秒。'
            f'按时长最多放 {limit} 镜，请减少镜数或把片长加到至少 {secs(n * minimum)} 秒。\n')


def timing_table(data):
    return TIMING_HEADER + '\n' + ''.join(
        f'{group}\t{word}\t{secs(start)}\t{secs(stop)}\t{beats}\t{secs(stop-start)}\n'
        for group, word, start, stop, beats in data)


def beat_grid(duration_ms, bpm):
    total = int(duration_ms * bpm / 60000 + 0.5)
    return [round(i * (60 / bpm), 3) for i in range(total)] + [duration_ms / 1000]


def allocate(grid, counts, lyrics, minimum, maximum):
    """从片尾倒推可达拍点，再按每句的目标时间选最近的可行切点。"""
    ms = [round(t * 1000) for t in grid]
    last = len(ms) - 1
    n = sum(counts)
    if last < n:
        return None

    # starts[k] 的第 i 位表示从第 i 拍起用 k 拍，实际毫秒数在范围内。
    # 只查可能的步长，保留毫秒舍入差和片尾余量。
    starts = {}
    for i in range(last):
        for j in range(i + 1, last + 1):
            length = ms[j] - ms[i]
            if length > maximum:
                break
            if length >= minimum:
                starts[j - i] = starts.get(j - i, 0) | (1 << i)
    # 每组必须和本句有交集。句间空白各分一半，前奏、尾奏归首尾句。
    allowed = {}
    ends = []
    boundary = 0
    for count, left, right in zip(counts, lyrics, lyrics[1:]):
        boundary += count
        lo = bisect_right(grid, left[0])
        hi = bisect_left(grid, right[1])
        allowed[n - boundary] = (1 << hi) - (1 << lo)
        ends.append(round((left[1] + right[0]) * 500))
    ends.append(ms[-1])

    # reachable[r] 的第 i 位表示从这里再排 r 镜能刚好到片尾。
    reachable = [1 << last]
    for r in range(1, n + 1):
        bits = 0
        for step, mask in starts.items():
            bits |= (reachable[-1] >> step) & mask
        if r in allowed:
            bits &= allowed[r]
        if not bits:
            return None
        reachable.append(bits)
    if not reachable[n] & 1:
        return None

    cuts = [0]
    for count, end in zip(counts, ends):
        begin = ms[cuts[-1]]
        for k in range(1, count + 1):
            ideal = begin + (end - begin) * k / count
            i = cuts[-1]
            remaining = reachable[n - len(cuts)]
            options = (i + step for step, mask in starts.items()
                       if mask & (1 << i) and remaining & (1 << (i + step)))
            cuts.append(min(options, key=lambda j: (abs(ms[j] - ideal), j)))
    return cuts


def match_candidates(slots, candidates, max_use):
    """每个候选窗口用一次，同一素材合计最多 max_use 次。增广路允许调换前面的选择。"""
    # 不预建每镜到所有窗口的边。只记已经占用的窗口和素材。
    owner = {}
    used = {}
    chosen = [None] * len(slots)
    missing = []
    for i in range(len(slots)):
        queue = deque([i])
        prev = {i: None}
        found = None
        while queue and found is None:
            slot = queue.popleft()
            line, duration = slots[slot]
            for j, (group, span, source) in enumerate(candidates):
                if group not in (None, line) or span < duration:
                    continue
                taken = used.setdefault(source, set())
                if j not in owner and len(taken) < max_use:
                    found = (slot, j)
                    break
                # 窗口被占用时只能挪走这一镜，素材达到上限时可挪走同一素材的任一镜。
                for other in ([owner[j]] if j in owner else sorted(taken)):
                    if other not in prev:
                        prev[other] = (slot, j)
                        queue.append(other)
        if found is None:
            missing.append(i)
            continue
        while found is not None:
            slot, j = found
            old = chosen[slot]
            if old is not None:
                del owner[old]
                used[candidates[old][2]].remove(slot)
            chosen[slot] = j
            owner[j] = slot
            used[candidates[j][2]].add(slot)
            found = prev[slot]
    return chosen, missing


def plan_lines(text, duration, errors):
    """只收时间线上的歌词，逐行核对，避免漏句后镜数错位。"""
    lines = []
    if '-->' in text:
        raw = []
        for number, line in enumerate(text.splitlines() + [''], 1):
            if line.strip():
                raw.append(line.strip())
                continue
            if not raw:
                continue
            offset = int(raw[0].isdigit())
            ln = number - len(raw) + offset
            m = SRT_TIME.match(raw[offset]) if offset < len(raw) else None
            if not m or len(raw) <= offset + 1 or any('-->' in x for x in raw[offset+1:]):
                errors.append(f'第 {ln} 行「{" ".join(raw)}」未核。请按标准 SRT 写起止和歌词，句间留空行。')
            else:
                lines.append((ln, *m.groups(), ' '.join(raw[offset+1:])))
            raw.clear()
    else:
        for ln, raw in enumerate(text.splitlines(), 1):
            if not raw.strip() or raw.lstrip().startswith('#'):
                continue
            cols = raw.split('\t', 2)
            if not lines and cols[0] in ('起', '起秒', '开始', 'start'):
                continue
            if len(cols) < 2:
                errors.append(f'第 {ln} 行「{raw}」未核。请用制表符分开起秒、止秒和歌词。')
                continue
            lines.append((ln, *cols, '') if len(cols) == 2 else (ln, *cols))
    result = []
    for ln, begin, end, word in lines:
        try:
            s, e = parse_clock(begin), parse_clock(end)
            if not 0 <= s < e <= duration or (result and s < result[-1][1]):
                raise Bad('每句起点须早于终点，按时间顺序写，不能重叠。')
            result.append((s, e, ' '.join(word.split())))
        except Bad as exc:
            errors.append(f'第 {ln} 行「{begin} {end} {word}」{exc}请填 0 到 {secs(duration)} 秒内的起止。')
    if not lines:
        errors.append('未核歌词，缺少每句起止。请用 beatcut lyrics 生成的字幕。')
    return result, len(lines)


def plan_candidates(work, path, data, max_use):
    try:
        _, kind, _, _, rows = parse_tsv_sheet(work, path, '候选表')
    except Bad as exc:
        raise Bad(f'未核候选素材。{exc}请指定项目内的挑段单子，例如 --candidates 候选.tsv。') from None
    if kind != 'pick' or not rows:
        raise Bad('未核素材。请在候选表里填挑段窗口，表头用「' + PICK_HEADER + '」。')
    errors, options, cache, unknown = [], [], {}, set()
    groups = data[-1][0]
    for r in rows:
        try:
            group = r['group']
            if group and (not group.isdecimal() or len(group) > 8 or not 1 <= int(group) <= groups):
                raise Bad(f'句号要填 1 到 {groups} 的整数，通用窗口留空。')
            lo = parse_num(r['lo'], '从第几秒', 0, 360000)
            hi = parse_num(r['hi'], '到第几秒', lo, 360000)
            if hi <= lo:
                raise Bad('窗口终点要晚于起点。')
            if r['near']:
                parse_num(r['near'], '靠近第几秒', lo, hi)
            mp, rel = inside(work, r['src'], '候选素材')
            if not mp.is_file():
                raise Bad('未核素材。请填项目内已有的文件。')
            length = probe_duration(mp, cache)
            if length is None:
                unknown.add(rel)
            elif hi > length + 0.0005:
                raise Bad(f'窗口越界。请把终点改到 {secs(length)} 秒以内。')
            r['src'] = rel
            options.append((int(group) if group else None, hi - lo + 1e-9, mp))
        except Bad as exc:
            errors.append(f'第 {r["line"]} 行「{r["src"]} {r["lo"]} {r["hi"]} {r["near"]} {r["group"]}」{exc}')
    if errors:
        raise Bad('\n'.join(errors))
    slots = [(g, round(e - s, 3)) for g, _, s, e, _ in data]
    chosen, missing = match_candidates(slots, options, max_use)
    if missing:
        gaps = '、'.join(f'第 {slots[i][0]} 句第 {i+1} 镜需 {secs(slots[i][1])} 秒' for i in missing)
        raise Bad(f'按本次排拍和每份素材最多 {max_use} 次，候选窗口不足。{gaps}。请补足对应窗口或放宽 --max-use。')
    out = [PICK_HEADER]
    for i, j in enumerate(chosen):
        r = rows[j]
        g, word, s, e, beats = data[i]
        why = f'第 {g} 句 {word}，{secs(s)} 到 {secs(e)} 秒，{beats} 拍。{r["why"]}'
        out.append('\t'.join([r['src'], r['lo'], r['hi'], secs(e-s), r['near'], why]))
    note = '未核素材片长，ffprobe 读不到这些文件。' + '、'.join(sorted(unknown)) if unknown else ''
    return '\n'.join(out) + '\n', note


def cmd_plan(work, args):
    p = Parser(prog='beatcut plan', allow_abbrev=False)
    for key in ('lyrics', 'shots', 'dur', 'bpm'):
        p.add_argument('--' + key, required=True)
    p.add_argument('--min', '--min-dur', default='1')
    p.add_argument('--max', '--max-dur', default='3')
    p.add_argument('--candidates')
    p.add_argument('--max-use')
    p.add_argument('--out', default='.creator/scratch/排拍.tsv')
    a = p.parse_args(args)
    errors = []
    values = {}
    for key, low, high in [('dur', 1, 3600), ('bpm', 40, 240), ('min', 0.2, 30), ('max', 0.2, 60)]:
        try:
            value = parse_num(getattr(a, key), '--' + key, low, high)
            if key != 'bpm' and round(value, 3) != value:
                raise Bad(f'--{key} {value} 请最多写三位小数。')
            values[key] = value
        except Bad as exc:
            errors.append(str(exc))
    if values.get('max', 60) < values.get('min', 0):
        errors.append(f'--max {a.max} 不能小于 --min {a.min}。')
    if a.max_use is not None and (not a.candidates or not re.fullmatch(r'[1-9]\d{0,7}', a.max_use)):
        errors.append(f'--max-use {a.max_use} 需要正整数和候选表，例如 --candidates 候选.tsv --max-use 1。')
    try:
        src, _ = inside(work, a.lyrics, '歌词')
        lyrics, size = plan_lines(read_small(src, '歌词'), values.get('dur', 3600), errors)
    except Bad as exc:
        errors.append(f'未核歌词。{exc}')
        size = None
    counts = []
    tokens = re.split('[,，]', a.shots)
    for i, token in enumerate(tokens, 1):
        if not re.fullmatch(r'[1-9]\d{0,4}', token.strip()):
            errors.append(f'第 {i} 句镜数「{token}」请填 1 到 99999 的整数。')
        else:
            counts.append(int(token))
    if size and size != len(tokens):
        errors.append(f'歌词有 {size} 句，--shots {a.shots} 给了 {len(tokens)} 个数。请按句各填一个镜数。')
    if errors:
        raise Bad('\n'.join(errors) + '\n两句示例：beatcut plan --lyrics 歌词.srt --shots 2,3 --dur 10 --bpm 120 --min 1 --max 3')
    duration, bpm, lower, upper = (values[k] for k in ('dur', 'bpm', 'min', 'max'))
    n = sum(counts)
    warning = short_average(n, duration, lower)
    if warning:
        raise Bad(warning.rstrip() + f' 如可延长，请试 --dur {secs(n * lower)}。')
    if n * upper < duration - 1e-9:
        needed = math.ceil(duration / upper - 1e-9)
        raise Bad(f'{n} 镜每镜最多 {secs(upper)} 秒，放不满 {secs(duration)} 秒。请把 --shots 合计加到至少 {needed} 镜。')

    ms = round(duration * 1000)
    grid = beat_grid(ms, bpm)
    cuts = allocate(grid, counts, lyrics, round(lower * 1000), round(upper * 1000))
    if not cuts:
        raise Bad(f'{n} 镜分 {len(grid)-1} 拍，每镜 {a.min} 到 {a.max} 秒，还要让每组与本句有交集，无法同时满足。请调整 --shots {a.shots} 或放宽范围，例如 --min 0.5 --max 6。')
    data, summary = [], []
    index = 0
    for g, (count, (_, _, word)) in enumerate(zip(counts, lyrics), 1):
        start, stop = cuts[index], cuts[index + count]
        summary.append(f'第 {g} 句 {count} 镜 {stop-start} 拍，{secs(grid[start])} 到 {secs(grid[stop])} 秒。')
        for i in range(index, index + count):
            left, right = cuts[i:i+2]
            data.append((g, word, grid[left], grid[right], right-left))
        index += count
    out, rel = inside(work, a.out, '排拍表', for_write=True)
    if not rel.lower().endswith('.tsv') or out == src or (a.candidates and out == inside(work, a.candidates, '候选表')[0]):
        raise Bad('--out 请另写一个表名，例如 --out .creator/scratch/排拍结果.tsv。')
    if a.candidates:
        content, note = plan_candidates(work, a.candidates, data, int(a.max_use or n))
    else:
        content, note = timing_table(data), '未核素材。只排了时间，配素材请加 --candidates 候选.tsv。'
    rel = write_small(out, rel, content, '排拍表')
    reply = [f'已排 {n} 镜，共 {len(grid)-1} 拍，合计 {secs(duration)} 秒，写入 {rel}。', *summary]
    if note:
        reply.append(note)
    reply.append(f'beatcut snap "{rel}" --dur {a.dur} --bpm {a.bpm} --min {a.min} --max {a.max}')
    return '\n'.join(reply), 0


# ---------------- 2. snap / 3. check / 4. merge ----------------

def cmd_snap(work, args):
    p = Parser(prog='beatcut snap')
    p.add_argument('table')
    p.add_argument('--dur', required=True)
    p.add_argument('--beats', default='')
    p.add_argument('--in', dest='inn', default='0')
    p.add_argument('--bpm', default='')
    p.add_argument('--min-dur', '--min')
    p.add_argument('--max-dur', '--max')
    p.add_argument('--min-window', default='12')
    p.add_argument('--max-window', default='0')
    p.add_argument('--batch-rows', default='0')
    p.add_argument('--batch-span', default='0')
    p.add_argument('--out', default='.creator/scratch/单子_踩拍.tsv')
    a = p.parse_args(args)

    target_dur = parse_num(a.dur, '--dur', 1, 3600)
    in_s = parse_num(a.inn, '--in', 0, 360000)
    min_dur = parse_num(a.min_dur if a.min_dur is not None else '0.5', '--min-dur', 0.2, 30)
    max_dur = parse_num(a.max_dur if a.max_dur is not None else '6.0', '--max-dur', min_dur, 60)
    min_win = parse_num(a.min_window, '--min-window', 0, 120)
    max_win = parse_num(a.max_window, '--max-window', 0, 300)
    if max_win > 0 and min_win > max_win:
        min_win = max_win
    batch_rows = int(parse_num(a.batch_rows, '--batch-rows', 0, 200))
    batch_span = parse_num(a.batch_span, '--batch-span', 0, 5000)

    out_path, out_rel = inside(work, a.out, '输出单子路径', for_write=True)
    if not out_rel.lower().endswith('.tsv'):
        raise Bad('--out 必须以 .tsv 结尾。')

    if a.beats:
        beat_list, beat_len = read_beats_tsv(work, a.beats)
        newest(work, a.beats)
        if shaky(work, a.beats):
            raise Bad(f'没有对齐：拍点表 {a.beats} 写着没把握，照它切很可能刀刀落在两下鼓点中间。{ASK}')
        raw_grid = [round(bt - in_s, 3) for bt in beat_list if 0.05 < bt - in_s < target_dur - 0.05]
    elif a.bpm:
        bpm = parse_num(a.bpm, '--bpm', 40, 240)
        beat_len = 60.0 / bpm
        raw_grid = [round(k * beat_len, 3) for k in range(1, int(target_dur / beat_len) + 2) if 0.05 < k * beat_len < target_dur - 0.05]
    else:
        raise Bad('beatcut snap 需要 --beats 拍点.tsv（配 --in 起点）或 --bpm 速度。')

    points = [0.0]
    for pt in sorted(raw_grid):
        if pt - points[-1] >= 0.1 and target_dur - pt >= 0.1:
            points.append(pt)
    points.append(round(target_dur, 3))

    rel, kind, _, _, rows = parse_tsv_sheet(work, a.table, '单子')
    if not rows:
        raise Bad(f'{rel} 只有表头，没有镜头行。')
    n = len(rows)
    if kind == 'timing' and not a.beats:
        points = beat_grid(round(target_dur * 1000), bpm)
    threshold = min_dur if a.min_dur is not None else 1.0
    warning = short_average(n, target_dur, threshold)
    raw_durs, errors = [], []
    if len(points) - 1 < n:
        errors.append(f'单子有 {n} 镜，但 {secs(target_dur)} 秒里只有 {len(points) - 1} 个拍点间隔，放不下这么多镜；请把镜数减到 {len(points) - 1} 镜以内。')

    for r in rows:
        if kind != 'timing' and not r['src']:
            errors.append(f'第 {r["line"]} 行缺素材。请填项目内的素材路径。')
        try:
            raw_durs.append(parse_num(r['dur'], f'第 {r["line"]} 行用几秒', 0.2, 60))
        except Bad as e:
            errors.append(str(e))
        for field, label in [('lo', '从第几秒'), ('hi', '到第几秒'), ('near', '靠近第几秒')]:
            if r[field]:
                try:
                    parse_num(r[field], f'第 {r["line"]} 行{label}', 0, 360000)
                except Bad as exc:
                    errors.append(str(exc))
    if errors:
        raise Bad(warning + '\n'.join(errors) + '\n用几秒填 0.2 到 60 的数字，例如 2。起止和靠近秒数填 0 到 360000 的数字。')
    scale = target_dur / sum(raw_durs)
    ideals = []
    acc = 0.0
    for d in raw_durs[:-1]:
        acc += d * scale
        ideals.append(acc)

    indices = [0]
    bounds = [0.0]
    prev_idx = 0
    max_drift = 0.0
    last_grid = len(points) - 1
    for i, target_t in enumerate(ideals, 1):
        lo_idx = prev_idx + 1
        hi_idx = last_grid - (n - i)
        valid = range(lo_idx, hi_idx + 1)
        in_range = [idx for idx in valid if min_dur - 0.02 <= points[idx] - points[prev_idx] <= max_dur + 0.02]
        pool = in_range if in_range else valid
        chosen = min(pool, key=lambda idx: (abs(points[idx] - target_t), abs((points[idx] - points[prev_idx]) - raw_durs[i - 1] * scale)))
        max_drift = max(max_drift, abs(points[chosen] - target_t))
        indices.append(chosen)
        bounds.append(points[chosen])
        prev_idx = chosen
    indices.append(last_grid)
    bounds.append(round(target_dur, 3))

    new_durs = [round(bounds[i + 1] - bounds[i], 3) for i in range(n)]
    if n >= 1:
        new_durs[-1] = round(target_dur - sum(new_durs[:-1]), 3)

    blind = beat_table.blind([b + in_s for b in bounds[1:-1]], beat_table.facts(inside(work, a.beats, '拍点表')[0])[1]) if a.beats else 0
    unsaid = f'其中 {blind} 刀对着的拍子没贴上鼓点（用户定的拍子和声音里的鼓点对不上）：照他说的切了，踩没踩准要放一遍听，不能跟他说都踩准了。' if blind else ''

    if a.min_dur is not None or a.max_dur is not None:
        outside = [f'第 {r["line"]} 行 {secs(d)} 秒' for r, d in zip(rows, new_durs)
                   if not min_dur <= d <= max_dur]
        if outside and not warning:
            warning = (f'提醒：对齐后有镜头超出 {secs(min_dur)} 到 {secs(max_dur)} 秒。'
                       + '、'.join(outside) + '。请用 beatcut plan 重新分拍。\n')
    if kind == 'timing':
        data = [(r['group'], r['why'], start, stop, j - i)
                for r, start, stop, i, j in zip(rows, bounds, bounds[1:], indices, indices[1:])]
        out_rel = write_small(out_path, out_rel, timing_table(data), '排拍表')
        return warning + f'已对齐 {n} 镜，共 {secs(target_dur)} 秒，写入 {out_rel}。未核素材，排拍表没有素材列。' + unsaid, 0

    unprobed = set()
    probe_cache = {}
    errors, out_rows = [], []
    spans = []
    for r, nd in zip(rows, new_durs):
        ln = r['line']
        if nd < 0.2:
            errors.append(f'第 {ln} 行吸附后时长只剩 {secs(nd)} 秒，请适当减少镜数。')
            continue
        try:
            mp, mrel = inside(work, r['src'], f'第 {ln} 行素材')
        except Bad as e:
            errors.append(str(e))
            continue
        if not mp.is_file():
            errors.append(f'第 {ln} 行找不到素材：{r["src"]}。')
            continue
        fdur = probe_duration(mp, probe_cache)
        if fdur is None:
            unprobed.add(mrel)
        if fdur is not None and fdur < nd - 0.05:
            errors.append(f'第 {ln} 行素材总长只有 {secs(fdur)} 秒，不够吸附后的 {secs(nd)} 秒。')
            continue
        lo = parse_num(r['lo'], f'第 {ln} 行从第几秒', 0, 360000) if r['lo'] else 0.0
        if kind == 'pick':
            hi = parse_num(r['hi'], f'第 {ln} 行到第几秒', 0, 360000) if r['hi'] else (min(fdur, lo + max(nd + 10.0, 14.0)) if fdur else lo + max(nd + 10.0, 14.0))
            if fdur is not None:
                hi = min(hi, round(fdur, 3))
            near_v = parse_num(r['near'], f'第 {ln} 行靠近第几秒', 0, 360000) if r['near'] else (lo + hi) / 2.0
            if fdur is not None:
                near_v = min(max(0.0, near_v), fdur)
            if max_win > 0 and hi - lo > max(max_win, nd + 4.0):
                w = max(max_win, nd + 6.0)
                lo = max(0.0, near_v - w / 2.0)
                hi = lo + w
                if fdur is not None and hi > fdur:
                    hi = round(fdur, 3)
                    lo = max(0.0, hi - w)
            need_w = max(min_win, nd + 6.0) if min_win > 0 else nd + 0.2
            if hi - lo < need_w and (fdur is None or hi - lo < fdur - 0.1):
                w = max(min_win, nd + 6.0, 10.0)
                if max_win > 0:
                    w = min(w, max(max_win, nd + 6.0))
                if fdur is not None:
                    w = min(w, fdur)
                lo = max(0.0, near_v - w / 2.0)
                hi = lo + w
                if fdur is not None and hi > fdur:
                    hi = round(fdur, 3)
                    lo = max(0.0, hi - w)
            if hi - lo < nd:
                errors.append(f'第 {ln} 行窗口({secs(lo)} 到 {secs(hi)} 秒)不够用 {secs(nd)} 秒。')
                continue
            spans.append(hi - lo)
            out_rows.append((mrel, secs(lo), secs(hi), secs(nd), secs(near_v), r['why'], r['origin'] or str(len(out_rows) + 2)))
        else:
            if fdur is not None and lo + nd > fdur:
                lo = max(0.0, round(fdur - nd, 3))
            spans.append(nd)
            out_rows.append((mrel, secs(lo), secs(nd), '', r['why']))

    if errors:
        return warning + '对齐未完成，有必改问题：\n' + '\n'.join(f'- {e}' for e in errors), 1

    header = PICK_HEADER + '\t原行号' if kind == 'pick' else '素材\t从第几秒\t用几秒\t放在第几秒\t为什么'
    out_rel = write_small(out_path, out_rel, '\n'.join([header] + ['\t'.join(row) for row in out_rows]) + '\n', '对齐单子')

    reply = [
        f'已将 {n} 镜全部按拍点对齐并写入 {out_rel}（总长精确 {secs(sum(new_durs))} 秒，单镜 {secs(min(new_durs))} 到 {secs(max(new_durs))} 秒，累计最大偏移 {secs(max_drift)} 秒'
        + (f'，总扫描跨度 {secs(sum(spans))} 秒' if kind == 'pick' else '') + '）。'
    ]
    if warning:
        reply.insert(0, warning.rstrip())
    if unsaid:
        reply.append(unsaid)
    if unprobed:
        reply.append('未核素材片长，ffprobe 没读到时长。请检查这些文件后重试。' + '、'.join(sorted(unprobed)))
    if kind == 'pick' and (batch_rows > 0 or batch_span > 0):
        batches = []
        cur_rows, cur_span = [], 0.0
        for row, sp in zip(out_rows, spans):
            over_r = batch_rows > 0 and len(cur_rows) >= batch_rows
            over_s = batch_span > 0 and cur_rows and cur_span + sp > batch_span
            if over_r or over_s:
                batches.append((cur_rows, cur_span))
                cur_rows, cur_span = [], 0.0
            cur_rows.append(row)
            cur_span += sp
        if cur_rows:
            batches.append((cur_rows, cur_span))
        stem = Path(out_rel).stem
        parent_rel = Path(out_rel).parent.as_posix()
        pick_cmds, merge_inputs = [], []
        for bi, (brows, bspan) in enumerate(batches, 1):
            b_rel_raw = f'{parent_rel}/{stem}_批{bi}.tsv' if parent_rel != '.' else f'{stem}_批{bi}.tsv'
            bp, brel = inside(work, b_rel_raw, f'第 {bi} 批单子', for_write=True)
            brel = write_small(bp, brel, '\n'.join([header] + ['\t'.join(row) for row in brows]) + '\n', f'第 {bi} 批单子')
            shot_rel = f'{parent_rel}/画面单子_批{bi}.tsv' if parent_rel != '.' else f'画面单子_批{bi}.tsv'
            shot_rel = next(candidates(work / shot_rel)).relative_to(work).as_posix()
            pick_cmds.append(f'look pick --list {quoted(brel)} --tsv {quoted(shot_rel)} （{len(brows)} 镜，扫描 {secs(bspan)} 秒）')
            merge_inputs.append(quoted(shot_rel))
        reply.append(f'已按单批上限自动拆成 {len(batches)} 批，分批跑 look pick（每批约 1 到 2 分钟，最多同时挂 2 批）：')
        reply += [f'- {c}' for c in pick_cmds]
        reply.append(f'全部挑完后按原顺序合并：beatcut merge {quoted(out_rel)} {" ".join(merge_inputs)} --dur {secs(target_dur)} --out .creator/scratch/画面单子_全.tsv')
    elif kind == 'pick':
        tempo = f'--beats "{a.beats}" --in {secs(in_s)}' if a.beats else f'--bpm {a.bpm}'
        reply.append(f'下一步核对并挑段：beatcut check "{out_rel}" --dur {secs(target_dur)} {tempo}')
    else:
        reply.append(f'下一步一次上轨：cut add 集名 --rows {quoted(out_rel)} --track v1 --packed --replace volume=0 --why "照拍点排镜头"')
    return '\n'.join(reply), 0


# ---------------- 3. check & 4. merge ----------------

def parse_tsv_sheet(work, rel_path, what):
    path, rel = inside(work, rel_path, what)
    text = read_small(path, what)
    sep = ',' if rel.lower().endswith('.csv') else '\t'
    numbered = [
        (ln, [c.strip() for c in line.split(sep)])
        for ln, line in enumerate(text.splitlines(), 1)
        if line.strip() and not line.lstrip().startswith('#')
    ]
    if not numbered:
        raise Bad(f'{rel} 是空的。')
    head = numbered[0][1]
    named = {}
    for i, cell in enumerate(head):
        for key, names in PICK_COLS.items():
            if cell.lower() in [x.lower() for x in names]:
                named[key] = i
    timing = head == TIMING_HEADER.split('\t')
    if timing:
        named['why'] = 1
    has_head = 'src' in named or timing
    data_rows = numbered[1:] if has_head else numbered
    if not has_head:
        if len(head) >= 6:
            named = {'src': 0, 'lo': 1, 'hi': 2, 'dur': 3, 'near': 4, 'why': 5}
        else:
            named = {'src': 0, 'lo': 1, 'dur': 2, 'at': 3, 'why': 4}
    kind = 'timing' if timing else ('pick' if 'hi' in named else 'shot')
    parsed = []
    if has_head:
        for field in ('句号', '句序', '句序号'):
            if field in head:
                named['group'] = head.index(field)
                break
    for ln, r in data_rows:
        get = lambda k: r[named[k]] if k in named and named[k] < len(r) else ''   # noqa: E731
        parsed.append({
            'line': ln, 'origin': get('origin'), 'group': get('group'), 'src': get('src'), 'lo': get('lo'), 'hi': get('hi'),
            'dur': get('dur'), 'near': get('near'), 'at': get('at'), 'why': get('why'),
        })
    return rel, kind, has_head, head, parsed


def cmd_check(work, args):
    p = Parser(prog='beatcut check')
    p.add_argument('--in', dest='inn', default='0')
    p.add_argument('table')
    p.add_argument('--dur', required=True)
    p.add_argument('--bpm', default='')
    p.add_argument('--beats', default='')
    p.add_argument('--max-shots', default='48')
    p.add_argument('--max-span', default='1500')
    a = p.parse_args(args)

    target_dur = parse_num(a.dur, '--dur', 1, 3600)
    max_shots = int(parse_num(a.max_shots, '--max-shots', 1, 200))
    max_span = parse_num(a.max_span, '--max-span', 10, 10000)
    beat_len, grid = None, []
    in_s = parse_num(a.inn, '--in', 0, 360000)
    if a.beats:
        beats, beat_len = read_beats_tsv(work, a.beats)
        newest(work, a.beats)
        grid = sorted(t - in_s for t in beats)
    elif a.bpm:
        bpm = parse_num(a.bpm, '--bpm', 40, 240)
        beat_len = 60.0 / bpm
    unsure = bool(a.beats and shaky(work, a.beats))

    rel, kind, _, _, rows = parse_tsv_sheet(work, a.table, '单子')
    if not rows:
        raise Bad(f'{rel} 只有表头，没有镜头行。')

    errors, warnings = [], [f'拍点表 {a.beats} 没把握，镜长对上它不等于踩在鼓点上。{ASK}'] if unsure else []
    if a.beats and beat_table.facts(inside(work, a.beats, '拍点表')[0])[1]:
        warnings.append(f'拍点表 {a.beats} 里有几拍没贴上鼓点（用户定的拍子和声音里的鼓点对不上），镜长对上它不等于都踩在鼓点上，放一遍确认。')
    probe_cache = {}
    total_dur = 0.0
    total_span = 0.0
    off_beat = []
    unprobed = False

    if kind == 'timing':
        raise Bad('未核素材。排拍表只有时间，请给 beatcut plan 加 --candidates 候选.tsv 再 check。')
    if len(rows) > max_shots:
        warnings.append(f'一共 {len(rows)} 镜，超过 {max_shots} 镜上限（look pick 挑段总览图最多拼 48 格，超出会漏看末尾镜头；60 到 75 秒建议 30 到 42 镜）。')

    for r in rows:
        ln = r['line']
        if not r['src'] or not r['dur']:
            errors.append(f'第 {ln} 行缺素材或用几秒。')
            continue
        try:
            d = parse_num(r['dur'], f'第 {ln} 行用几秒', 0.2, 60)
        except Bad as e:
            errors.append(str(e))
            continue
        total_dur += d
        if grid and r is not rows[-1]:
            i = bisect_left(grid, total_dur)
            if min(abs(total_dur-t) for t in grid[max(0, i-1):i+1]) > .080001:
                off_beat.append(f'第 {ln} 行末尾 {secs(total_dur)} 秒')
        elif not grid and beat_len:
            ratio = d / beat_len
            if abs(ratio - round(ratio)) > 0.08:
                off_beat.append(f'第 {ln} 行({secs(d)}s)')
        try:
            mp, _ = inside(work, r['src'], f'第 {ln} 行素材')
        except Bad as e:
            errors.append(str(e))
            continue
        if not mp.is_file():
            errors.append(f'第 {ln} 行找不到素材：{r["src"]}。')
            continue
        fdur = probe_duration(mp, probe_cache)
        if fdur is None:
            unprobed = True
        try:
            lo = parse_num(r['lo'], f'第 {ln} 行从第几秒', 0, 360000) if r['lo'] else 0.0
        except Bad as e:
            errors.append(str(e))
            continue
        if kind == 'pick':
            if not r['hi']:
                errors.append(f'第 {ln} 行「到第几秒」空着，look pick 会按整部扫描容易超时，请写候选秒数后 10 到 20 秒。')
                continue
            try:
                hi = parse_num(r['hi'], f'第 {ln} 行到第几秒', 0, 360000)
            except Bad as e:
                errors.append(str(e))
                continue
            if hi <= lo:
                errors.append(f'第 {ln} 行到第几秒({secs(hi)})不大于从第几秒({secs(lo)})。')
                continue
            if fdur is not None and hi > fdur + 0.15:
                errors.append(f'第 {ln} 行到第几秒({secs(hi)})超过素材总长 {secs(fdur)} 秒。')
            span = hi - lo
            total_span += span
            if span < d:
                errors.append(f'第 {ln} 行范围只有 {secs(span)} 秒，不够用几秒({secs(d)})。')
            elif span < d + 4.0:
                warnings.append(f'第 {ln} 行范围({secs(span)}s)仅比用几秒({secs(d)}s)宽一点，look pick 容易因切口或静帧失败，建议放宽到 12 到 25 秒。')
            elif span > 60.0:
                warnings.append(f'第 {ln} 行范围有 {secs(span)} 秒偏宽，建议缩到候选秒数前后 12 到 25 秒。')
        else:
            if fdur is not None and lo + d > fdur + 0.15:
                errors.append(f'第 {ln} 行入点 {secs(lo)} + 用 {secs(d)} 秒超过素材总长 {secs(fdur)} 秒。')

    if kind == 'pick' and total_span > max_span:
        errors.append(f'整张挑段单子总扫描跨度 {secs(total_span)} 秒，超过建议上限 {secs(max_span)} 秒（易超时）；把每行缩到 12 到 25 秒。')

    diff = round(total_dur - target_dur, 3)
    if abs(diff) > 0.05:
        direction = f'多出 {secs(diff)} 秒' if diff > 0 else f'少了 {secs(-diff)} 秒（片尾会留出黑屏）'
        errors.append(f'全部 {len(rows)} 镜「用几秒」合计 {secs(total_dur)} 秒，和目标时长 {secs(target_dur)} 秒相比{direction}。')

    if off_beat and grid:
        warnings.append('切点偏离实际拍点超过 0.08 秒：' + '、'.join(off_beat[:8]))
    elif off_beat:
        warnings.append(f'有 {len(off_beat)} 镜时长不是拍长({secs(beat_len)}s)的整数倍：{"、".join(off_beat[:8])}{"…" if len(off_beat) > 8 else ""}。')
    if unprobed:
        warnings.append('当前环境未找到 ffprobe，跳过了素材片长越界核对。')

    kind_cn = '挑段单子（6 列）' if kind == 'pick' else '画面单子（5 列）'
    if errors:
        out = [f'核对未通过：{rel}（{kind_cn}，共 {len(rows)} 镜，合计 {secs(total_dur)} 秒 / 目标 {secs(target_dur)} 秒），有 {len(errors)} 处必改：']
        out += [f'- {e}' for e in errors[:15]]
        if len(errors) > 15:
            out.append(f'- 另有 {len(errors) - 15} 处错误。')
        out += [f'提醒：{w}' for w in warnings[:6]]
        return '\n'.join(out), 1

    out = [f'核对通过：{rel}（{kind_cn}，共 {len(rows)} 镜，合计 {secs(total_dur)} 秒，精确对上目标 {secs(target_dur)} 秒' + (f'，总扫描跨度 {secs(total_span)} 秒' if kind == 'pick' else '') + '）。']
    out += [f'提醒：{w}' for w in warnings[:6]]
    if kind == 'pick':
        out.append(f'下一步跑挑段：look pick --list {quoted(rel)} --tsv .creator/scratch/画面单子.tsv')
    else:
        out.append(f'下一步上轨：cut add 集名 --rows {quoted(rel)} --track v1 --packed --replace volume=0 --why "照拍点排镜头"')
    return '\n'.join(out), 0


def picked_sheets(work, picks, plan_rows, norm):
    """每份画面单子的行：[(单子, 行)]。照同一个名字重挑过的（另存成 名字_2），重挑的那几行用新的，别的行还用原来那份的。"""
    ours = {(r['origin'] or str(r['line']), norm(r['src'])) for r in plan_rows}
    sheets = {}
    for pk in picks:
        sheets.setdefault(inside(work, pk, '画面单子')[0], (pk, parse_tsv_sheet(work, pk, '画面单子')[4]))
    for path in list(sheets):
        older = [path]
        for p in reruns(path)[1:]:
            listed = p in sheets
            if not listed:
                rel = p.relative_to(work).as_posix()
                try:
                    rows = parse_tsv_sheet(work, rel, '画面单子')[4]
                except Bad:
                    continue
                if not any((r['origin'], norm(r['src'])) in ours for r in rows):
                    continue   # 别的活碰巧同名，不是这一批重挑的
                sheets[p] = rel, rows
            lines = [r['origin'] for r in sheets[p][1] if r['origin']]
            for old in older:
                sheets[old] = sheets[old][0], [r for r in sheets[old][1] if r['origin'] not in lines]
            older.append(p)
            if not listed:
                hint(f'{path.name} 后来重挑过：原第 {"、".join(lines)} 行用的是 {p.name} 里新挑的，原来那份没动。要用原来挑的，把 {path.name} 另存成别的名字，再用那个名字合并。')
    return list(sheets.values())


def cmd_merge(work, args):
    p = Parser(prog='beatcut merge')
    p.add_argument('plan')
    p.add_argument('picks', nargs='+')
    p.add_argument('--dur', default='')
    p.add_argument('--out', default='.creator/scratch/画面单子_全.tsv')
    a = p.parse_args(args)

    plan_rel, _, _, _, plan_rows = parse_tsv_sheet(work, a.plan, '原挑段单子')
    out_path, out_rel = inside(work, a.out, '合并输出路径', for_write=True)
    if not out_rel.lower().endswith('.tsv'):
        raise Bad('--out 必须以 .tsv 结尾。')
    target_dur = parse_num(a.dur, '--dur', 1, 3600) if a.dur else None

    norm = lambda s: PureWindowsPath(s).as_posix()   # noqa: E731
    pool = {}
    for pk, prows in picked_sheets(work, a.picks, plan_rows, norm):
        for r in prows:
            if not r['src'] or not r['dur']:
                continue
            d_key = secs(parse_num(r['dur'], f'{pk} 第 {r["line"]} 行用几秒', 0.2, 60))
            r['start'] = parse_num(r['lo'] or '0', f'{pk} 第 {r["line"]} 行从第几秒', 0, 360000)
            pool.setdefault((norm(r['src']), d_key), []).append(r)

    merged, missing = [], []
    total_dur = 0.0
    for pr in plan_rows:
        d_val = parse_num(pr['dur'], f'原单第 {pr["line"]} 行用几秒', 0.2, 60)
        d_key = secs(d_val)
        ns = norm(pr['src'])
        candidates = pool.get((ns, d_key), ())
        origin = pr['origin'] or str(pr['line'])
        matches = [c for c in candidates if c['origin'] == origin]
        if not matches:
            # 旧画面单没有原行号。挑段起点四舍五入到百分之一秒。
            lo = parse_num(pr['lo'] or '0', '从第几秒', 0, 360000)
            hi = parse_num(pr['hi'] or '360000', '到第几秒', lo, 360000)
            possible = [c for c in candidates if not c['origin'] and lo - .0051 <= c['start'] <= hi - d_val + .0051]
            matches = [c for c in possible if c['why'] == pr['why']] or possible
        if len(matches) > 1 or matches and matches[0].get('_used'):
            raise Bad(f'原第 {pr["line"]} 行的镜头对不上唯一一段，请在画面单的「原行号」列写明对应的行号再合并。')
        hit = matches[0] if matches else None
        if hit is None:
            missing.append(f'原第 {pr["line"]} 行（{pr["src"]}，用 {d_key} 秒，{pr["why"] or "无说明"}）')
        else:
            hit['_used'] = True
            total_dur += d_val
            merged.append((ns, hit['lo'] or '0', d_key, '', pr['why'] or hit['why']))

    if missing:
        return (
            f'合并未完成：照 {plan_rel}（共 {len(plan_rows)} 镜）匹配到 {len(merged)} 镜，还缺 {len(missing)} 镜：\n'
            + '\n'.join(f'- {m}' for m in missing[:12])
            + '\n保留「原行号」列（没有就填上原单行号），放宽这几行的范围补挑一次，再和原来的画面单子一起传给 beatcut merge。'
        ), 1

    lines = ['素材\t从第几秒\t用几秒\t放在第几秒\t为什么']
    for row in merged:
        lines.append('\t'.join(row))
    out_rel = write_small(out_path, out_rel, '\n'.join(lines) + '\n', '合并单子')

    if target_dur is not None and abs(total_dur - target_dur) > 0.05:
        return (
            f'已合并 {len(merged)} 镜写入 {out_rel}，但总时长 {secs(total_dur)} 秒与目标 {secs(target_dur)} 秒相差 {secs(abs(total_dur - target_dur))} 秒，请先对齐时长再上轨。'
        ), 1

    return (
        f'合并完成：{len(merged)}/{len(plan_rows)} 镜全部按原顺序对齐，合计 {secs(total_dur)} 秒，写入 {out_rel}。\n'
        f'一次上轨并静音原声：cut add 集名 --rows {quoted(out_rel)} --track v1 --packed --replace volume=0 --why "照拍点排镜头"; cut track 集名 mute v1'
    ), 0


# ---------------- 4. audit ----------------

def load_timeline(work, given):
    name = str(given).replace('\\', '/').strip().strip('/')
    if name.startswith('时间线/'):
        name = name[len('时间线/'):]
    if name.lower().endswith('.json'):
        name = name[:-5]
    if not name or '/' in name or re.search(r'[:*?"<>|\x00-\x1f]', name):
        raise Bad(f'集名格式不对：{given!r}。')
    path, rel = inside(work, f'时间线/{name}.json', '时间线文件')
    raw = read_small(path, f'时间线/{name}.json')
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError) as e:
        raise Bad(f'{rel} 不是合法 JSON（{e}）。') from None
    if not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list):
        raise Bad(f'{rel} 缺少 tracks 字段。')
    return name, rel, doc


def num_or(v, default=0.0):
    try:
        x = float(default if v is None else v)
        return x if math.isfinite(x) else default
    except (TypeError, ValueError):
        return default


def bad_coord(v):
    if v is None:
        return False
    try:
        x = float(v)
    except (TypeError, ValueError):
        return True
    return (not math.isfinite(x)) or abs(x) > 1.0


def cmd_audit(work, args):
    p = Parser(prog='beatcut audit')
    p.add_argument('episode')
    p.add_argument('--beats', default='')
    p.add_argument('--in', dest='inn', default='0')
    p.add_argument('--dur', default='')
    a = p.parse_args(args)

    name, rel, doc = load_timeline(work, a.episode)
    in_s = parse_num(a.inn, '--in', 0, 360000)
    dur_lo = dur_hi = None
    if a.dur:
        if '..' in a.dur:
            lo_s, hi_s = a.dur.split('..', 1)
            dur_lo = parse_num(lo_s, '--dur 下限', 1, 3600)
            dur_hi = parse_num(hi_s, '--dur 上限', dur_lo, 3600)
        else:
            t_d = parse_num(a.dur, '--dur', 1, 3600)
            dur_lo, dur_hi = t_d - 0.5, t_d + 0.5
    beat_list = None
    if a.beats:
        beat_list, _ = read_beats_tsv(work, a.beats)

    tracks = [t for t in doc['tracks'] if isinstance(t, dict)]
    v_tracks = [t for t in tracks if t.get('kind') == 'video' and t.get('clips')]
    a_tracks = [t for t in tracks if t.get('kind') == 'audio' and t.get('clips')]
    t_tracks = [t for t in tracks if t.get('kind') == 'text' and t.get('clips')]

    errors, warnings = [], []
    if not v_tracks:
        errors.append('时间线上还没有画面片段。')
    if not a_tracks:
        errors.append('时间线上还没有音频片段（音乐轨为空）。')

    v1 = v_tracks[0] if v_tracks else None
    a1 = next((t for t in a_tracks if '音乐' in str(t.get('name') or '') or t.get('id') == 'a1'), a_tracks[0] if a_tracks else None)

    v_end = 0.0
    a_end = 0.0
    def audible(item, track=False):
        # 导出时整轨隐藏只关画面，单段隐藏才会同时关掉声音。
        return (isinstance(item, dict) and (track or not item.get('hidden')) and not item.get('muted')
                and num_or(item.get('volume'), 1) > 0)

    for track in v_tracks:
        if not audible(track, track=True):
            continue
        for c in track.get('clips', []):
            if not audible(c) or num_or(c.get('duration')) <= 0 or c.get('freeze'):
                continue
            begin = num_or(c.get('start'))
            errors.append(f'画面轨 {track.get("id")} 从 {secs(begin)} 到 {secs(begin + num_or(c.get("duration")))} 秒未静音，'
                          f'原片是否有声未核。请检查 volume=0 或运行 cut track {quoted(name)} mute {track.get("id")}。')
    if a1:
        a_clips = [c for c in a1.get('clips') or [] if audible(a1, track=True) and audible(c)]
        cursor = 0.
        if not a_clips:
            errors.append('音乐轨没有可听片段。')
        for c in sorted(a_clips, key=lambda c: num_or(c.get('start'))):
            begin = num_or(c.get('start'))
            if begin > cursor + .05:
                errors.append(f'音乐 {secs(cursor)} 到 {secs(begin)} 秒没有声音。')
            cursor = max(cursor, begin + num_or(c.get('duration')))
        a_end = max((num_or(c.get('start')) + max(0.0, num_or(c.get('duration')))) for c in a_clips) if a_clips else 0.0
        if len(a_clips) > 3:
            warnings.append(f'{a1.get("id")} 音乐轨被拼成了 {len(a_clips)} 段，请确认没有把多余音乐接在后面拉长成片。')

    on_beat_str = ''
    if v1:
        v_clips = sorted(
            [c for c in v1.get('clips') or [] if isinstance(c, dict) and not c.get('hidden')],
            key=lambda c: num_or(c.get('start')),
        )
        v_end = max((num_or(c.get('start')) + max(0.0, num_or(c.get('duration')))) for c in v_clips) if v_clips else 0.0
        if v_clips and num_or(v_clips[0].get('start')) > 0.05:
            errors.append(f'主轨 {v1.get("id")} 从第 {secs(num_or(v_clips[0].get("start")))} 秒才开始，开头会黑屏。')
        for prev, cur in zip(v_clips, v_clips[1:]):
            pe = num_or(prev.get('start')) + max(0.0, num_or(prev.get('duration')))
            cs = num_or(cur.get('start'))
            if cs - pe > 0.05:
                errors.append(f'主轨 {v1.get("id")} 在 {secs(pe)} 到 {secs(cs)} 秒之间有 {secs(cs - pe)} 秒空档（{prev.get("id")} 与 {cur.get("id")} 之间会黑屏）。')
            elif pe - cs > 0.05:
                errors.append(f'主轨 {v1.get("id")} 在 {secs(cs)} 秒处片段重叠（{prev.get("id")} 与 {cur.get("id")}）。')
        # 拍点贴合度
        path, table = inside(work, a.beats, '拍点表') if a.beats else (None, '')
        whose, loose = beat_table.facts(path)[:2] if a.beats else ('', [])
        laid = [str(c.get('media') or '') for c in (a1 or {}).get('clips') or [] if isinstance(c, dict) and not c.get('hidden')]
        song = next((m for m in laid if beat_table.same(m, whose)), laid[0] if laid else '')
        told = beat_table.wrong(path, table, song) if a.beats else ''
        if told:
            on_beat_str = '，踩没踩在拍子上没有核'
            warnings.append(told)
        elif beat_list and v_clips:
            tl_beats = sorted(bt - in_s for bt in beat_list if bt >= in_s - 0.1)
            if tl_beats:
                on = []
                for c in v_clips:
                    t = num_or(c.get('start'))
                    i = bisect_left(tl_beats, t)
                    near = min(tl_beats[max(0, i-1):i+1], key=lambda b: abs(t - b))
                    if abs(t - near) <= .08:
                        on.append(near)
                hits, blind = len(on), beat_table.blind([tb + in_s for tb in on], loose)
                on_beat_str = f'，踩拍 {hits - blind}/{len(v_clips)} 镜' + (f'，另有 {blind} 镜对着的拍子没贴上鼓点' if blind else '')
                if blind:
                    warnings.append(f'拍点表 {a.beats} 里，这 {blind} 镜对着的拍子是照用户说的排的，和声音里的鼓点对不上：放一遍确认，不能跟用户说都踩准了。要对准就请他重新定拍子，速度、第一拍报准一点，歌中间换了速度的前后分开定。')
                if shaky(work, a.beats):
                    on_beat_str = '，踩没踩在鼓点上不知道'
                    warnings.append(f'拍点表 {a.beats} 没把握：{hits}/{len(v_clips)} 镜对得上它，但它自己可能差半拍，不能跟用户说踩准了。{ASK}')
                if hits < len(v_clips) * 0.7:
                    warnings.append(f'只有 {hits}/{len(v_clips)} 镜起切点落在拍点 0.08 秒内，确认 --in 是否与音乐轨一致。')

    if v1 and a1:
        diff = round(v_end - a_end, 3)
        if diff < -0.1:
            errors.append(f'主轨 {v1.get("id")} 只排到 {secs(v_end)} 秒，音乐 {a1.get("id")} 到 {secs(a_end)} 秒才完，片尾会留出 {secs(-diff)} 秒黑屏！补齐画面或裁短音乐。')
        elif diff > 0.1:
            errors.append(f'主轨 {v1.get("id")} 排到了 {secs(v_end)} 秒，比音乐 {a1.get("id")}({secs(a_end)} 秒) 多出 {secs(diff)} 秒（片尾会无声）！')

    if dur_lo is not None and a1 and not (dur_lo - 0.05 <= a_end <= dur_hi + 0.05):
        errors.append(f'音乐轨总长 {secs(a_end)} 秒，超出要求范围 {secs(dur_lo)} 到 {secs(dur_hi)} 秒。')

    # 检查字幕与文字轨
    for tr in t_tracks:
        tclips = sorted(
            [c for c in tr.get('clips') or [] if isinstance(c, dict) and not c.get('hidden')],
            key=lambda c: num_or(c.get('start')),
        )
        if not tclips:
            continue
        t_end = max(num_or(c.get('start')) + max(0.0, num_or(c.get('duration'))) for c in tclips)
        if a_end > 0 and t_end > a_end + 0.3:
            errors.append(f'文字轨 {tr.get("id")} 排到了 {secs(t_end)} 秒，超过音乐结束({secs(a_end)} 秒)。')
        # 连续重复空词检查（防止一连好几条「呜呜呜」）
        run_cnt, prev_txt = 1, ''
        for c in tclips:
            txt = str(c.get('text') or '').strip()
            if txt and txt == prev_txt:
                run_cnt += 1
                if run_cnt == 3:
                    errors.append(f'文字轨 {tr.get("id")} 连续重复同一句「{txt[:16]}」达到 3 次以上，疑为错算歌词时间后硬填空词。')
            else:
                run_cnt = 1
                prev_txt = txt
        # 出画坐标检查
        oob = [c.get('id') for c in tclips if bad_coord(c.get('y')) or bad_coord(c.get('x'))]
        if oob:
            errors.append(f'文字轨 {tr.get("id")} 有 {len(oob)} 条坐标超出 -1 到 1 可见画布（例如 {oob[0]}）。')

    def intervals(track):
        for c in track.get('clips') or []:
            if isinstance(c, dict) and not c.get('hidden'):
                start = num_or(c.get('start'))
                yield start, start + num_or(c.get('duration')), num_or(c.get('y'), -.8)

    layers = [(t.get('id'), sorted(intervals(t))) for t in t_tracks]
    for (left, first), (right, second) in combinations(layers, 2):
        starts = [s for s, _, _ in second]
        ends = list(accumulate((e for _, e, _ in second), max))
        clash_cnt = 0
        for s0, e0, y0 in first:
            for i in range(bisect_right(ends, s0), bisect_left(starts, e0)):
                s1, e1, y1 = second[i]
                if min(e0, e1) - max(s0, s1) > 0.1 and abs(y0 - y1) < 0.22:
                    clash_cnt += 1
                    break
        if clash_cnt:
            warnings.append(f'两条文字轨（{left} 与 {right}）有 {clash_cnt} 处同时出现且垂直位置接近，容易上下压字。')

    summary = f'{rel}（音乐 {secs(a_end)} 秒，画面 {secs(v_end)} 秒，{len(v1.get("clips") or []) if v1 else 0} 镜{on_beat_str}，文字轨 {len(t_tracks)} 条）'
    if errors:
        out = [f'体检未通过：{summary}，查出 {len(errors)} 处必改：']
        out += [f'- {e}' for e in errors]
        out += [f'提醒：{w}' for w in warnings]
        return '\n'.join(out), 1

    out = [f'体检通过：{summary}，无空档、无尾差、原声已静音。']
    out += [f'提醒：{w}' for w in warnings]
    out.append(f'可以出一版低清试看核对画面：cut export {quoted(name)} --draft --height 480')
    return '\n'.join(out), 0


def run(args, ctx):
    box = HINTS.set([])
    try:
        text, code = command(args, ctx)
        return '\n'.join([text, *HINTS.get()]), code
    finally:
        HINTS.reset(box)


def command(args, ctx):
    if not args or args[0] in ('-h', '--help', 'help'):
        return USAGE, 0
    sub, rest = args[0], args[1:]
    if sub not in ('lyrics', 'plan', 'snap', 'check', 'merge', 'audit'):
        return f'不认识子命令 {sub!r}。\n{USAGE}', 1
    if rest and rest[0] in ('-h', '--help', 'help'):
        return USAGE, 0
    work_raw = (ctx or {}).get('work')
    if not work_raw:
        return '缺少项目工作目录 ctx.work。', 1
    work = Path(work_raw).resolve()
    try:
        if sub == 'lyrics':
            return cmd_lyrics(work, rest)
        if sub == 'plan':
            return cmd_plan(work, rest)
        if sub == 'snap':
            return cmd_snap(work, rest)
        if sub == 'check':
            return cmd_check(work, rest)
        if sub == 'merge':
            return cmd_merge(work, rest)
        return cmd_audit(work, rest)
    except Bad as e:
        return str(e), 1
    except (OSError, ValueError, TypeError, RecursionError) as e:
        return f'执行出错：{e}', 1
