"""shotpack：成片出好以后，照时间线把主轨每一镜从成片里切成干净片段，按文案一句一个文件夹放好，并写出带来源时间码的清单。

有的活要无声参考成片加按句分好的素材包，模型自己写脚本切素材包，
给老照片手写推拉表达式容易连报失败、拖到超时，为了分句包把整轨重排好几次也常见。
从成片按时间线切，推拉、裁切、去角标、帧率和无声都和成片一样，不用再给每张图重做一遍。"""
import argparse
import json
import hashlib
import tempfile
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import uuid
from pathlib import Path

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
USAGE = ('用法：shotpack 集名 --film 导出/成片.mp4 [--text 文案.txt | --at 0,8.6,21.7 | --counts 3,4,5] '
         '[--rows 画面单子.tsv] [--track v1] [--out 交付/分句素材包] [--names 名1,名2]。'
         '排完还没导出时先核对每句长度：shotpack 集名 --check --text 文案.txt --rows 画面单子.tsv [--rate 3.6] [--range 75,85]。'
         '例：shotpack 第1集 --film 导出/第1集_成片.mp4 --text 素材/文案.txt --rows .creator/scratch/画面单子.tsv')
ENCODERS = (('h264_nvenc', ['-preset', 'p5', '-rc', 'vbr', '-cq', '18', '-b:v', '0', '-forced-idr', '1']),
            ('h264_qsv', ['-global_quality', '20', '-forced_idr', '1', '-bf', '0']), ('h264_amf', ['-quality', 'quality']),
            ('h264_videotoolbox', ['-q:v', '65']),
            ('libx264', ['-preset', 'medium', '-crf', '18', '-forced-idr', '1']))   # 先挨个试显卡编码，都起不来退回处理器（没有独立显卡的电脑也要出得了片）；
# 接缝上要真的关键帧（IDR），不然分段会落在默认的关键帧间隔上。核显关掉 B 帧，缘由见 clips/main.py
CPU = 'libx264'


def cpu_said(frames, width, height):
    """没有可用的显卡编码、改用处理器出了片：明说一句，给个大概要多久（照 1080p 每秒约 25 帧估，像素多的按比例慢）。"""
    secs = frames * (width * height) / (1920 * 1080) / 25
    took = '不到半分钟' if secs < 30 else f'约 {max(1, round(secs / 60))} 分钟'
    return f'这台电脑没有可用的显卡编码，改用处理器出片，会慢一些（这样长的一段大约要{took}）。'
EARLY = 0.0015   # 切的时刻都比那一帧早这么多秒。时刻有零头：时间线存六位小数，按毫秒计时的片子（mkv）帧和片头各差半毫秒；不提早，往上进了的那些会从下一帧才切。
# 每秒 200 帧以内都成立：提早的加上差的最多 2.5 毫秒，不到半帧，不会倒过来多切一帧（时间线最高每秒 120 帧）。
CHUNK = 30   # 1080p 每秒 30 帧，按每秒能切 25 帧估算，一批约 36 秒，超时前能存下进度
BUDGET = 95   # 插件约定：一次调用两分钟内返回；切到这么多秒还没切完就先停，再跑一次接着切（切好的镜头跳过）
STILL = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
SENTENCE = re.compile(r'^\s*第\s*([0-9０-９一二三四五六七八九十百]+)\s*(?:句|段|条)\s*[：:、.．]?\s*(.+?)\s*$')


class Bad(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'参数写法不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='shotpack', add_help=False)
    p.add_argument('episode')
    p.add_argument('--film', default='')
    p.add_argument('--check', action='store_true')
    p.add_argument('--rate', default='3.6')
    p.add_argument('--range', dest='span', default='')
    p.add_argument('--text', default='')
    p.add_argument('--at', default='')
    p.add_argument('--counts', default='')
    p.add_argument('--names', default='')
    p.add_argument('--rows', default='')
    p.add_argument('--track', default='')
    p.add_argument('--out', default='交付/分句素材包')
    return p


def is_link(path):
    """符号链接、目录联接这类重解析点（不跟进去）。"""
    try:
        info = Path(path).lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400))


def inside(work, given, what):
    """工作目录里的一个位置；出了工作目录、进了 .creator（scratch 除外）、路上有链接或目录联接、带 NTFS 流名的都不收。"""
    if not given:
        raise Bad(f'少了{what}。{USAGE}')
    text = str(given).strip().strip('"')
    if ':' in text or '\x00' in text:
        raise Bad(f'{given} 里有冒号，{what}要写工作目录里的相对路径（不带盘符、不带流名）。')
    target = Path(os.path.abspath(work / text))
    if target != work and work not in target.parents:
        raise Bad(f'{given} 在工作目录外面。{what}要写工作目录里的相对路径。')
    parts = target.relative_to(work).parts
    if parts and parts[0].lower() == '.creator' and not (len(parts) > 1 and parts[1].lower() == 'scratch'):
        raise Bad(f'{given} 在 .creator 里，是软件自己的内部文件夹（.creator/scratch 除外）。')
    step = work
    for part in parts:
        step = step / part
        if is_link(step):
            raise Bad(f'{given} 的路上有链接或目录联接（{step.relative_to(work).as_posix()}），不跟进去。{what}要放真文件、真文件夹。')
    if target.exists() and work.resolve() not in (target.resolve(), *target.resolve().parents):
        raise Bad(f'{given} 实际指到工作目录外面，不收。')
    return target


def plain_dir(path, rel):
    """要往里写、要从里删的文件夹：不能是链接或目录联接。"""
    if is_link(path):
        raise Bad(f'{rel} 是链接或目录联接，不往里写也不删里面的东西。换一个真文件夹，或者删掉这个链接再跑。')
    return path


def timeline(work, given):
    name = str(given).replace('\\', '/').strip().strip('/')
    name = name[len('时间线/'):] if name.startswith('时间线/') else name
    name = name[:-5] if name.lower().endswith('.json') else name
    if not name or '/' in name or re.search(r'[:*?"<>|\x00-\x1f]', name):
        raise Bad(f'集名写错了：{given!r}。集名就是 时间线/ 里的文件名，不带 .json。')
    path = inside(work, f'时间线/{name}.json', '时间线')
    if not path.is_file():
        have = sorted(p.stem for p in (work / '时间线').glob('*.json')) if (work / '时间线').is_dir() else []
        raise Bad(f'没有 时间线/{name}.json。' + (f'现有的集：{"、".join(have[:12])}。' if have else '先用 cut new 建这一集。'))
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError) as e:
        raise Bad(f'时间线/{name}.json 读不了（{type(e).__name__}）。用 cut show {name} 看看它是不是好的。') from None
    if not isinstance(doc, dict):
        raise Bad(f'时间线/{name}.json 不是时间线的格式。用 cut show {name} 看看它是不是好的。')
    return name, path, doc


def finite(x):
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) else None


def main_track(doc, tid):
    tracks = [t for t in doc.get('tracks') or [] if isinstance(t, dict)]
    if tid:
        t = next((t for t in tracks if t.get('id') == tid), None)
        if not t:
            raise Bad(f'没有编号 {tid} 的轨，现有：{"、".join(str(t.get("id")) for t in tracks)}。')
    else:
        t = next((t for t in tracks if t.get('kind') == 'video' and t.get('clips')), None)
        if not t:
            raise Bad('这一集没有放了画面的轨。先用 cut add 排好画面、cut export 出好成片再切。')
    clips = []
    for c in t.get('clips') or []:
        if not isinstance(c, dict) or not c.get('media'):
            continue
        start, dur = finite(c.get('start')), finite(c.get('duration'))
        if start is None or dur is None or start < 0 or dur <= 0:
            continue
        clips.append(dict(c, start=start, duration=dur))
    clips.sort(key=lambda c: c['start'])
    if not clips:
        raise Bad(f'{t.get("id")} 轨上没有画面片段。')
    return t, clips


def read_text(path):
    raw = path.read_bytes()
    for enc in ('utf-8-sig', 'gb18030'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', 'replace')


def sentences(path):
    """文案的每一句。写了「第1句：…」的只认这些行；没写的认每个不空的行。"""
    lines = [l.strip() for l in read_text(path).splitlines() if l.strip()]
    marked = [m[2] for m in (SENTENCE.match(l) for l in lines) if m]
    return marked or lines


def numbers(given, what):
    try:
        out = [float(x) for x in re.split(r'[,，\s]+', given.strip()) if x]
    except ValueError:
        raise Bad(f'{what}要写一串数，用逗号隔开，比如 0,8.6,21.7。') from None
    if not out:
        raise Bad(f'{what}是空的。')
    if not all(math.isfinite(v) for v in out):
        raise Bad(f'{what}里有不是数的写法（inf、nan 这类），写真的秒数或镜数。')
    return out


def groups_by_counts(clips, counts):
    if any(c < 1 or c != int(c) for c in counts):
        raise Bad('--counts 每一句至少 1 镜，写整数，比如 3,4,5。')
    if sum(counts) != len(clips):
        raise Bad(f'--counts 加起来是 {int(sum(counts))} 镜，主轨上是 {len(clips)} 镜，对不上。用 cut show 数一下每句几镜。')
    out, k = [], 0
    for c in counts:
        out.append(list(range(k, k + int(c))))
        k += int(c)
    return out


def groups_by_starts(clips, starts):
    """每句在成片里从第几秒开始；每一镜按它中点落在哪一句分。"""
    if starts != sorted(starts):
        raise Bad('--at 的秒数要从小到大写，每句在成片里从第几秒开始。')
    out = [[] for _ in starts]
    for i, c in enumerate(clips):
        mid = float(c['start']) + float(c['duration']) / 2
        k = max([j for j, s in enumerate(starts) if s <= mid] or [0])
        out[k].append(i)
    return out


def groups_by_text(clips, texts):
    """没给分法时：按每句字数占的比例在主轨上划分界，每条分界挪到离它最近的镜头接缝上。"""
    weights = [max(len(re.sub(r'[\s，。、！？；：,.!?;:“”"\'（）()《》]', '', t)), 1) for t in texts]
    end = float(clips[-1]['start']) + float(clips[-1]['duration'])
    t0 = float(clips[0]['start'])
    seams = [float(c['start']) for c in clips[1:]]
    cuts, acc, last = [], 0, 0
    for w in weights[:-1]:
        acc += w
        want = t0 + (end - t0) * acc / sum(weights)
        room = list(range(last + 1, len(clips) - (len(weights) - 1 - len(cuts)) + 1))   # 每句至少留一镜
        if not room:
            raise Bad(f'文案有 {len(texts)} 句，主轨上只有 {len(clips)} 镜，分不开。用 --counts 写每句几镜，或者 --text 换成对的文案。')
        k = min(room, key=lambda j: abs(seams[j - 1] - want))
        cuts.append(k)
        last = k
    bounds = [0, *cuts, len(clips)]
    return [list(range(bounds[i], bounds[i + 1])) for i in range(len(weights))]


def folder_name(n, text):
    short = re.sub(r'[\\/:*?"<>|\s，。、！？；：,.!?;“”\'（）()《》\[\]【】]', '', text)[:10]
    return f'{n:02d}_{short}' if short else f'{n:02d}_第{n}句'


def safe_stem(media):
    stem = Path(media).stem
    stem = re.sub(r'[\\/:*?"<>|\s]+', '_', stem).strip('._')
    return stem[:28] or 'clip'


def tc(sec):
    sec = max(sec, 0.0)
    h, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return f'{int(h):02d}:{int(m):02d}:{s:05.2f}'


def how(clip):
    """这一镜在时间线上做了哪些画面处理，说人话。"""
    said = []
    keys = clip.get('keys') if isinstance(clip.get('keys'), dict) else {}
    sc = keys.get('scale')
    if isinstance(sc, list) and len(sc) >= 2:
        try:
            a, b = float(sc[0][1]), float(sc[-1][1])
            if abs(a - b) > 1e-3:
                said.append(f'缓慢{"推近" if b > a else "拉远"} {round(abs(b - a) / min(a, b) * 100)}%')
        except (TypeError, ValueError, IndexError):
            pass
    if any(isinstance(keys.get(k), list) and len(keys[k]) >= 2 for k in ('x', 'y')):
        said.append('跟着平移')
    if isinstance(clip.get('scale'), (int, float)) and abs(clip['scale'] - 1) > 1e-3:
        said.append(f'放大到 {clip["scale"]:g} 倍')
    crop = clip.get('crop')
    if isinstance(crop, dict) and any(float(crop.get(k) or 0) > 0 for k in ('l', 't', 'r', 'b')):
        said.append('裁掉边缘（' + '、'.join(f'{dict(l="左", t="上", r="右", b="下")[k]} {round(float(crop[k]) * 100)}%'
                                    for k in ('l', 't', 'r', 'b') if float(crop.get(k) or 0) > 0) + '）')
    if any(isinstance(clip.get(k), (int, float)) and abs(clip[k]) > 1e-3 for k in ('x', 'y')):
        said.append('挪了位置')
    if isinstance(clip.get('speed'), (int, float)) and abs(clip['speed'] - 1) > 1e-3:
        said.append(f'{clip["speed"]:g} 倍速')
    for k, word in (('brightness', '调了亮度'), ('contrast', '调了对比'), ('saturation', '调了饱和度')):
        if isinstance(clip.get(k), (int, float)) and abs(clip[k]) > 1e-3:
            said.append(word)
    if clip.get('flip_h'):
        said.append('左右翻转')
    return '、'.join(said) or '原样'


def source_of(clip):
    media = str(clip['media']).replace('\\', '/')
    if clip.get('freeze') or Path(media).suffix.lower() in STILL:
        return '静图' if Path(media).suffix.lower() in STILL else f'定格在 {tc(float(clip.get("in") or 0))}'
    a = float(clip.get('in') or 0)
    return f'{tc(a)} 到 {tc(a + float(clip["duration"]) * float(clip.get("speed") or 1))}'


def read_rows(path):
    """画面单子里每一行的 (素材, 从第几秒, 为什么)；认 cut add --rows 那种表头。"""
    import csv
    text = read_text(path)
    rows = list(csv.reader(text.splitlines(), delimiter='\t' if path.suffix.lower() != '.csv' else ','))
    if not rows:
        return []
    head = [h.strip().lower() for h in rows[0]]
    col = lambda *names: next((head.index(n) for n in names if n in head), None)
    m, i, w = col('素材', 'media'), col('从第几秒', 'in'), col('为什么', 'why', '理由')
    body = rows[1:] if m is not None else rows
    m, i, w = (0, 1, 4) if m is None else (m, i, w)
    out = []
    for r in body:
        if not r or not r[0].strip() or r[0].startswith('#') or r[0].strip().lower() in ('素材', 'media'):
            continue
        try:
            inn = float(r[i]) if i is not None and i < len(r) and r[i].strip() else 0.0
        except ValueError:
            inn = 0.0
        out.append((r[m].strip().replace('\\', '/'), inn, r[w].strip() if w is not None and w < len(r) else ''))
    return out


def reasons(clips, rows):
    """每一镜在画面单子里写的为什么：素材相同、起点差不到 0.05 秒的那一行，用过的不再用。"""
    used, out = set(), []
    for c in clips:
        media, inn = str(c['media']).replace('\\', '/'), float(c.get('in') or 0)
        hit = next((k for k, (m, i, _) in enumerate(rows) if k not in used and m == media and abs(i - inn) < 0.05), None)
        if hit is None:
            hit = next((k for k, (m, _, _) in enumerate(rows) if k not in used and m == media), None)
        if hit is not None:
            used.add(hit)
        out.append(rows[hit][2] if hit is not None else '')
    return out


TAG = re.compile(r'^\s*第\s*(\d+)\s*句')


def check_lengths(name, clips, texts, a, rows):
    """还没导出时核对：每句的镜头加起来多长、按字数该多长、整片在不在用户给的范围里。回 (话, 退出码)。
    模型常把每句目标秒数算对了，单子里镜头时长却自己加错，排出的片子比要的长出一截。"""
    rate = finite(a.rate)
    if not rate or rate <= 0:
        raise Bad('--rate 写每秒几个字，比如 3.6。')
    span = numbers(a.span, '--range') if a.span else []
    if span and (len(span) != 2 or span[0] > span[1] or span[0] < 0):
        raise Bad('--range 写最短和最长的秒数，比如 75,85。')
    if not texts:
        raise Bad('核对每句长度要给 --text 文案文件。')
    how_grouped = ''
    if a.counts:
        groups = groups_by_counts(clips, numbers(a.counts, '--counts'))
        how_grouped = '按 --counts 分的句'
    else:
        tags = [(int(m[1]) if m else None) for m in (TAG.match(w) for w in reasons(clips, rows))] if rows else []
        if tags and sum(t is not None for t in tags) * 2 >= len(tags):
            guessed = [i + 1 for i, t in enumerate(tags) if t is None]
            for i in range(len(tags)):   # 没写第几句的镜：跟着前一镜（开头的跟着后一镜）
                if tags[i] is None:
                    tags[i] = tags[i - 1] if i and tags[i - 1] is not None else next((t for t in tags[i:] if t is not None), 1)
            groups = [[i for i, t in enumerate(tags) if t == k] for k in range(1, max(max(tags), len(texts)) + 1)]
            how_grouped = '按画面单子「为什么」一栏开头写的第几句分的' + (
                f'（第 {"、".join(map(str, guessed[:10]))} 镜没写第几句或在单子里对不上，算进了前一镜那句）' if guessed else '')
        elif a.at:
            groups = groups_by_starts(clips, numbers(a.at, '--at'))
            how_grouped = '按 --at 分的句'
        else:
            raise Bad('核对每句长度要知道每镜属于第几句：给 --rows 画面单子（「为什么」一栏开头写「第1句：」这样），或者 --counts 每句几镜。')
    lines, bad = [f'{name}：{how_grouped}，按每秒 {rate:g} 字（只数汉字和数字）算每句该多长。'], 0
    want_total = 0.0
    for k in range(1, max(len(groups), len(texts)) + 1):
        idx = groups[k - 1] if k <= len(groups) else []
        text = texts[k - 1] if k - 1 < len(texts) else ''
        chars = len(re.findall(r'[一-鿿0-9０-９]', text))
        want = chars / rate
        want_total += want
        have = sum(clips[i]['duration'] for i in idx)
        if not idx:
            lines.append(f'第{k}句 {chars} 字，该 {want:.2f} 秒；现在一镜都没有。')
            bad += 1
            continue
        a0, b0 = clips[idx[0]]['start'], clips[idx[-1]]['start'] + clips[idx[-1]]['duration']
        diff = have - want
        tip = ''
        if abs(diff) > 1:
            bad += 1
            tip = (f'，长了 {diff:.2f} 秒：删一镜，或者把这句的几镜各剪短一点' if diff > 0 else f'，短了 {-diff:.2f} 秒：加一镜，或者把这句的几镜各放长一点')
        lines.append(f'第{k}句 {chars} 字，该 {want:.2f} 秒；现在 {len(idx)} 镜 {have:.2f} 秒（第 {idx[0] + 1} 到 {idx[-1] + 1} 镜，成片 {a0:.2f} 到 {b0:.2f} 秒），差 {diff:+.2f}{tip}。')
    extra = len(groups) - len(texts)
    if extra > 0:
        lines.append(f'单子里写到第 {len(groups)} 句，文案只有 {len(texts)} 句，多出来的句号对一下。')
        bad += 1
    total = max(c['start'] + c['duration'] for c in clips) - clips[0]['start']
    line = f'整片现在 {total:.2f} 秒，按字数该 {want_total:.2f} 秒'
    if span:
        inside_span = span[0] - 0.01 <= total <= span[1] + 0.01
        line += f'，用户要 {span[0]:g} 到 {span[1]:g} 秒，' + ('在范围里' if inside_span else '不在范围里，先改到范围里再导出')
        bad += not inside_span
    lines.append(line + '。')
    lines.append(('还没加推拉、裁切时：改单子里那几镜的「用几秒」，再 cut add 集名 --rows 单子 --track v1 --packed --replace 重放；'
                  '已经加过了：用 cut trim 集名 片段 --dur 秒 --ripple 或 cut rm 集名 片段 --ripple 只改那几镜（后面的跟着挪），别整轨重放。改完再核对一次。')
                 if bad else '每句都在目标上下一秒以内，可以导出了。')
    return '\n'.join(lines), (1 if bad else 0)


def probe(ffprobe, path):
    """(时长, 有没有声音流, 宽, 高, 帧率)；读不出回 None。"""
    try:
        r = subprocess.run([ffprobe, '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,width,height,avg_frame_rate', '-of', 'json', str(path)],
                           capture_output=True, timeout=60, creationflags=HIDE)
        d = json.loads(r.stdout.decode('utf-8', 'replace') or '{}')
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    st = d.get('streams') or []
    v = next((s for s in st if s.get('codec_type') == 'video'), None)
    try:
        dur = float((d.get('format') or {}).get('duration'))
    except (TypeError, ValueError):
        return None
    fps = 0.0
    if v and v.get('avg_frame_rate') and '/' in v['avg_frame_rate']:
        a, b = v['avg_frame_rate'].split('/')
        fps = float(a) / float(b) if float(b) else 0.0
    return dur, any(s.get('codec_type') == 'audio' for s in st), (v or {}).get('width'), (v or {}).get('height'), fps


def cut_group(ffmpeg, film, part, out, order, timeout):
    """一批连着的几句一次：从成片里这一批的起点切到终点，在每个镜头接缝上强制关键帧、按接缝分段，一个进程切完，再放进各句的文件夹。
    显卡编码挨个试。回 (用的编码器, 报错, 是不是超时了)。"""
    a0 = part[0]['a']
    start, rel = max(0.0, a0 - EARLY), [p['a'] - a0 - EARLY for p in part[1:]]
    plain_dir(out, out.name).mkdir(parents=True, exist_ok=True)
    tmp = None
    last, deadline = '', time.monotonic() + timeout
    try:
        for enc, opts in order:
            left = deadline - time.monotonic()
            if left < 3:
                return '', '', True
            cmd = [ffmpeg, '-hide_banner', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', '-ss', f'{start:.6f}', '-i', str(film), '-t', f'{part[-1]["b"] - EARLY - start:.6f}',
                   '-map', '0:v:0', '-an', '-sn', '-dn', '-c:v', enc, *opts, '-pix_fmt', 'yuv420p']
            if rel:
                times = ','.join(f'{t:.6f}' for t in rel)
                cmd += ['-force_key_frames', times, '-f', 'segment', '-segment_times', times, '-reset_timestamps', '1',
                        '-avoid_negative_ts', 'disabled',   # 不写的话，有 B 帧时头一段整个往后推几帧才开始放
                        '-segment_format', 'mp4', '-segment_format_options', 'movflags=+faststart']
            else:
                cmd += ['-movflags', '+faststart']
            tmp = out / f'.切片中{uuid.uuid4().hex[:8]}'
            tmp.mkdir()   # 不用 mkdtemp：它建的夹别人打不开，挪出去的文件也跟着打不开
            cmd += ['-n', str(tmp / ('%03d.mp4' if rel else '000.mp4'))]
            try:
                done = subprocess.run(cmd, capture_output=True, timeout=left, creationflags=HIDE)
            except subprocess.TimeoutExpired:
                return '', '', True
            except OSError as e:
                last = str(e)
                continue
            got = [tmp / f'{i:03d}.mp4' for i in range(len(part))]
            if done.returncode == 0 and all(plain_file(f) and f.stat().st_size for f in got):
                for f, p in zip(got, part):
                    folder = plain_dir(out / p['folder'], p['folder'])
                    folder.mkdir(parents=True, exist_ok=True)
                    place(f, folder / p['file'], None)
                return enc, '', False
            msg = done.stderr.decode('utf-8', 'replace').strip().splitlines()
            last = msg[-1][:200] if msg else f'切出 {len(got)} 段，应是 {len(part)} 段'
            clear(tmp)
        return '', last or '没有能用的显卡编码器', False
    finally:
        if tmp:
            clear(tmp)


def clear(folder):
    """空了的收掉。删不掉就先留着：刚结束的 ffmpeg、杀毒软件还没放手时，不能让整条命令跟着垮。"""
    try:
        if not is_link(folder) and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    except OSError:
        pass


def plain_file(path):
    return not is_link(path) and path.is_file() and path.stat().st_nlink == 1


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


def place(src, dst, previous):
    if is_link(dst.parent) or is_link(dst):
        raise OSError(f'{dst.name} 是链接，保留原件')
    if previous is not None:
        if not plain_file(dst) or digest(dst) != previous:
            raise OSError(f'{dst.name} 已被改动，保留原件')
        src.replace(dst)
    elif os.name == 'nt':
        src.rename(dst)  # 目标已存在时必须失败
    else:
        link_new(src, dst)
        src.unlink(missing_ok=sys.platform == 'darwin')


def staged_cut(ffmpeg, ffprobe, film, part, out, order, room):
    # 在交付目录外验完整批。不能从交付目录倒推刚才生成的内容。
    stage = out.parent / f'.验片-{uuid.uuid4().hex[:8]}'
    stage.mkdir()
    folders = {stage / p['folder'] for p in part}
    try:
        for folder in folders:
            folder.mkdir()
        enc, err, late = cut_group(ffmpeg, film, part, stage, order, room)
        if not enc:
            return enc, err, late
        for p in part:
            f = stage / p['folder'] / p['file']
            if not plain_file(f):
                return '', f'{f.name} 没有生成普通文件', False
            p['hash'] = digest(f)
            got = probe(ffprobe, f)
            if not got or abs(got[0] - p['dur']) > 0.1 or got[1]:
                return '', f'{f.name} 无法读取、时长不符或带有声音，原片段未替换', False
        for p in part:
            f = stage / p['folder'] / p['file']
            if is_link(f.parent) or not plain_file(f) or digest(f) != p['hash']:
                raise OSError(f'{f.name} 验片期间被改动，保留在 {stage.name}')
            place(f, out / p['folder'] / p['file'], p['previous'])
        return enc, '', False
    finally:
        for p in part:
            f = stage / p['folder'] / p['file']
            try:
                if p.get('hash') and not is_link(f.parent) and plain_file(f) and digest(f) == p['hash']:
                    f.unlink()
            except OSError:   # 还占着的先留着
                pass
        for folder in [*folders, stage]:
            clear(folder)


def table(rows):
    out = ['| 镜号 | 文件 | 成片里 | 来源 | 原片时间码 | 画面处理 | 用途 |', '|---|---|---|---|---|---|---|']
    cell = lambda x: str(x or '').replace('|', '｜').replace('\n', ' ')   # noqa: E731
    for r in rows:
        out.append(f'| {r["n"]:02d} | {cell(r["file"])} | {r["a"]:.2f} 到 {r["b"]:.2f} 秒 | {cell(r["src"])} | {r["tc"]} | {cell(r["how"])} | {cell(r["why"])} |')
    return out


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def inventory(root, known):
    # 只读到第二层，目录联接、子目录、陌生文件和被改动的文件一律不认领。
    found = {}
    for item in root.iterdir():
        if is_link(item):
            return None
        if item.is_dir() and re.fullmatch(r'\d{2,}_.+', item.name):
            files = item.iterdir()
        elif item.name == '素材清单.md':
            files = (item,)
        else:
            return None
        for f in files:
            k = f.relative_to(root).as_posix()
            row = known.get(k)
            if not isinstance(row, dict) or not plain_file(f) or row.get('hash') != digest(f):
                return None
            found[k] = row
    return found


def write_sheet(out, k, lines, old, current):
    data = '\n'.join(lines).encode('utf-8')
    with tempfile.NamedTemporaryFile(dir=out.parent, delete=False) as tmp:
        tmp.write(data)
    src = Path(tmp.name)
    try:
        if src.read_bytes() != data:
            raise OSError('临时清单有改动')
        place(src, out / k, old.get(k, {}).get('hash'))
        current[k] = {'hash': hashlib.sha256(data).hexdigest()}
    finally:
        if plain_file(src) and src.read_bytes() == data:
            src.unlink()


def record_hash(key, files):
    return hashlib.sha256(json.dumps([key, files], sort_keys=True).encode()).hexdigest()


def destination(work, out):
    # 旧包没有记录，或有人往包里加了文件、改了内容，整包另存，避免把旧片一起交出去。
    for n in range(1, 1001):
        root = out if n == 1 else out.with_name(f'{out.name}_{n}')
        plain_dir(root, root.name)
        key = hashlib.sha256(f'{out.relative_to(work).as_posix()}:{n}'.encode()).hexdigest()
        record = inside(work, f'.creator/scratch/shotpack/{key}.json', '切片记录')
        previous, known = None, {}
        if record.exists():
            try:
                if not plain_file(record):
                    continue
                data = record.read_bytes()
                saved = json.loads(data)
                known = saved['files']
                if not isinstance(known, dict) or saved['hash'] != record_hash(key, known):
                    continue
                previous = hashlib.sha256(data).hexdigest()
            except (OSError, ValueError, RecursionError, TypeError, KeyError):
                continue
        if root.exists():
            if not root.is_dir():
                continue
            known = inventory(root, known)
            if known is None:
                continue
        else:
            known = {}
        return root, record, known, previous
    raise Bad('找不到可用的空文件夹，请换一个素材包目录。')


def run(args, ctx):
    work = Path(ctx['work']).resolve()
    if not args or args[0] in ('-h', '--help', 'help'):
        return USAGE, 0 if args else 1
    stopping = ctx.get('stopping') or (lambda: False)
    try:
        a = parser().parse_args(args)
        name, tl_path, doc = timeline(work, a.episode)
        if a.check:
            _, clips = main_track(doc, a.track)
            texts = sentences(inside(work, a.text, '文案（--text）')) if a.text else []
            rows = read_rows(inside(work, a.rows, '画面单子（--rows）')) if a.rows else []
            return check_lengths(name, clips, texts, a, rows)
        film = inside(work, a.film, '成片（--film）')
        if not film.is_file():
            raise Bad(f'找不到成片 {a.film}。先 cut export {name} 出好成片（后台出的等它出完），再切素材包。')
        out = inside(work, a.out, '放素材包的文件夹（--out）')
        if out == work or out == film.parent:
            raise Bad('--out 要写一个单独放素材包的文件夹，比如 交付/分句素材包。')
        track, clips = main_track(doc, a.track)
        texts = sentences(inside(work, a.text, '文案（--text）')) if a.text else []
        if a.counts:
            groups = groups_by_counts(clips, numbers(a.counts, '--counts'))
        elif a.at:
            groups = groups_by_starts(clips, numbers(a.at, '--at'))
        elif texts:
            groups = groups_by_text(clips, texts)
        else:
            raise Bad('不知道怎么分句：给 --text 文案文件（按字数比例分到镜头接缝上），或者 --at 每句开始的秒数、--counts 每句几镜。' + USAGE)
        if texts:
            missing = [i + 1 for i in range(len(texts)) if i >= len(groups) or not groups[i]]
            if missing:
                raise Bad('、'.join(f'第{i}句' for i in missing) + '一镜都没有，请核对文案和分句。')
            if len(groups) > len(texts):
                raise Bad(f'画面分了 {len(groups)} 句，文案只有 {len(texts)} 句，请核对文案和分句。')
        names = [x.strip() for x in re.split(r'[,，]', a.names) if x.strip()] if a.names else []
        rows = read_rows(inside(work, a.rows, '画面单子（--rows）')) if a.rows else []
    except Bad as e:
        return str(e), 1
    except OSError as e:
        return f'读文件出错：{e.strerror or e}。确认文件没被别的程序占着再试。', 1

    ffmpeg, ffprobe = os.environ.get('LOOK_FFMPEG') or shutil.which('ffmpeg'), os.environ.get('LOOK_FFPROBE') or shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        return 'ffmpeg 还没装好，暂时切不了。小薇打开后会在后台自动安装，过几分钟再试；还不行就请用户关掉小薇重新打开。', 1
    info = probe(ffprobe, film)
    if not info:
        return f'{a.film} 读不出来，可能还没出完或者坏了。等导出结束再切。', 1
    film_len = info[0]
    # 按像素量和帧率缩短大画幅批次。
    pixels = (info[2] or 1920) * (info[3] or 1080) * (info[4] or 30)
    chunk = CHUNK / max(1, pixels / (1920 * 1080 * 30))
    from . import masked
    try:
        picked, _, _ = masked.safe(work, film, 0, film_len, '切素材包')
    except ValueError as exc:
        return str(exc), 1
    film = Path(work) / picked
    end = max(float(c['start']) + float(c['duration']) for c in clips)
    warn = []
    if film_len + 0.1 < end:
        return (f'成片 {a.film} 只有 {film_len:.2f} 秒，时间线 {track.get("id")} 轨排到 {end:.2f} 秒。'
                f'成片不是这一版时间线出的，或者没出完。重新 cut export {name} 以后再切。'), 1
    if abs(film_len - end) > 0.5:
        warn.append(f'成片 {film_len:.2f} 秒，主轨排到 {end:.2f} 秒，差 {abs(film_len - end):.2f} 秒，确认成片是这一集出的')
    if tl_path.stat().st_mtime > film.stat().st_mtime + 1:
        warn.append(f'时间线在成片出好以后又改过（第 {doc.get("revision")} 版），切出来的是成片里的样子；改动要进素材包就先重新导出成片再切')

    whys = reasons(clips, rows) if rows else [''] * len(clips)
    plan = []
    for g, idx in enumerate(groups, 1):
        text = texts[g - 1] if g - 1 < len(texts) else ''
        folder = folder_name(g, names[g - 1]) if g - 1 < len(names) else folder_name(g, text)
        for i in idx:
            c = clips[i]
            a0, dur = float(c['start']), float(c['duration'])
            plan.append(dict(g=g, folder=folder, text=text, n=i + 1, a=a0, b=a0 + dur, dur=dur, clip=c,
                             file=f'{i + 1:02d}_{safe_stem(c["media"])}.mp4', src=Path(str(c['media'])).name,
                             tc=source_of(c), how=how(c), why=whys[i]))

    order, t0, done, skipped, failed, used, left, by_cpu = list(ENCODERS), time.monotonic(), 0, 0, [], {}, 0, 0.0
    stale = 0
    try:
        stamp = film.stat()
        source = digest(film)
        out, record, old, previous = destination(work, out)
        if out != inside(work, a.out, '素材包'):
            warn.append(f'原目录有其他文件或改动，已另存到 {out.relative_to(work).as_posix()}，请只交新包')
        keep = {'素材清单.md'}
        for p in plan:
            k = p['folder'] + '/' + p['file']
            p['cut'] = [source, p['a'], p['b']]
            p['reuse'] = old.get(k, {}).get('cut') == p['cut']
            p['previous'] = old.get(k, {}).get('hash')
            keep.update([k, p['folder'] + '/素材清单.md'])
            plain_dir(out / p['folder'], f'{a.out}/{p["folder"]}')
            (out / p['folder']).mkdir(parents=True, exist_ok=True)
    except Bad as e:
        return str(e), 1
    except OSError as e:
        return f'整理 {a.out} 时出错：{e.strerror or e}。确认里面的文件没被别的程序占着再试。', 1
    current = old.copy()
    # 第一镜独立保存，重跑时即便还没切完一句，也能从下一镜开始。
    pending = []
    for p in plan:
        path = out / p['folder'] / p['file']
        got = probe(ffprobe, path) if p["reuse"] and path.is_file() else None
        if got and abs(got[0] - p['dur']) < 0.1 and not got[1]:
            skipped += 1
        else:
            pending.append(p)
    i, rate, reason = 0, 0, ''
    while i < len(pending):
        begin = time.monotonic()
        room = BUDGET - (begin - t0)
        if stopping():
            reason = '已按要求停止'
            break
        if room < 5:
            reason = '剩余时间不足 5 秒'
            break
        # 按上一批的实测速率估算，给探测和速度波动留余量。绝不跨过已完成的镜头。
        limit = min(chunk, room * rate * 0.85)
        j = i + 1
        while j < len(pending) and pending[j]['b'] - pending[i]['a'] <= limit and abs(pending[j]['a'] - pending[j - 1]['b']) <= 0.0001:
            j += 1
        part = pending[i:j]
        try:
            enc, err, late = staged_cut(ffmpeg, ffprobe, film, part, out, order, room)
        except OSError as e:
            return f'放入片段时出错：{e}。', 1
        if late:
            reason = f'第 {part[0]["n"]} 镜起的 {len(part)} 镜未在剩余 {room:.1f} 秒内切完'
            if not done and len(part) == 1:
                reason += '。单镜已超时，请缩短这一镜或检查编码速度'
            break
        i = j
        rate = (part[-1]['b'] - part[0]['a']) / max(0.001, time.monotonic() - begin)
        if not enc:
            failed.append(f'{part[0]["folder"]} 起 {len(part)} 镜（{err}）')
            continue
        if order[0][0] != enc:   # 记住能用的那个，后面几批先试它
            order.sort(key=lambda e: e[0] != enc)
        used[enc] = used.get(enc, 0) + len(part)
        by_cpu += (part[-1]['b'] - part[0]['a']) if enc == CPU else 0
        for p in part:
            done += 1
            k = p['folder'] + '/' + p['file']
            current[k] = {'hash': p['hash'], 'cut': p['cut']}

    left = len(pending) - i
    try:
        after = film.stat()
        if (stamp.st_size, stamp.st_mtime_ns, stamp.st_ino) != (after.st_size, after.st_mtime_ns, after.st_ino):
            return '切片期间成片有变动，请勿交付。等导出结束后重新切包。', 1
    except OSError as e:
        return f'成片已读不到，请勿交付：{e}。', 1
    try:
        if not failed and not left and (is_link(out) or inventory(out, current) != current):
            return '切片期间包里有新增、缺失或改动的文件。已保留现场，请勿交付，重新切到空目录。', 1
    except OSError as e:
        return f'无法核对素材包，请勿交付：{e}。', 1
    # 未完成时保留旧清单，不能把它当成新包交付。
    # 清单：根目录一份全的，每个句子文件夹里一份它自己的
    if not failed and not left:
        head = [f'# {name} 分句素材包', '',
                f'每句一个文件夹，片段按成片顺序编号。全部从成片 `{film.relative_to(work).as_posix()}`（{info[2]}×{info[3]}，每秒 {round(info[4], 2):g} 帧，{film_len:.2f} 秒）'
                '按时间线上每一镜的起止切出，画面处理和成片一致，没有声音。', '']
        whole = list(head)
        for g in range(1, len(groups) + 1):
            part = [p for p in plan if p['g'] == g]
            if not part:
                continue
            sec = [f'## {part[0]["folder"]}', '']
            if part[0]['text']:
                sec += [f'文案：{part[0]["text"]}', '']
            sec += [f'成片里第 {part[0]["a"]:.2f} 秒到第 {part[-1]["b"]:.2f} 秒，{len(part)} 镜。', '', *table(part), '']
            whole += sec
            try:
                write_sheet(out, part[0]['folder'] + '/素材清单.md', [f'# {part[0]["folder"]}', '', *sec[2:]], old, current)
            except OSError as e:
                failed.append(f'{part[0]["folder"]}/素材清单.md（{e.strerror or e}）')
        try:
            write_sheet(out, '素材清单.md', whole, old, current)
        except OSError as e:
            return f'写不了素材清单，请勿交付：{e}。', 1

    try:
        if not failed and not left:
            for k in old.keys() - keep:
                f = out / k
                if is_link(f.parent) or not plain_file(f) or digest(f) != old[k]['hash']:
                    raise OSError(f'{k} 已被改动，请保留原件并重新切包')
                f.unlink()
                stale += f.suffix == '.mp4'
                del current[k]
                if f.parent != out and not any(f.parent.iterdir()):
                    f.parent.rmdir()
        record.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile('w', dir=record.parent, delete=False) as tmp:
            json.dump(dict(files=current, hash=record_hash(record.stem, current)), tmp)
        place(Path(tmp.name), record, previous)
        if not failed and not left and (is_link(out) or set(current) != keep or inventory(out, current) != current):
            return '交付前核对发现包内文件与清单不符，请勿交付。请另选空目录重切。', 1
    except OSError as e:
        return f'整理素材包失败，请勿交付：{e}。', 1

    emit = ctx.get('emit')
    if emit:
        emit('packed', episode=name, shots=len(plan), groups=len(groups), cut=done, failed=len(failed))
    rel_out = out.relative_to(work).as_posix()
    lines = [f'{rel_out}：主轨 {len(plan)} 镜分成 {len(groups)} 句，' + '；'.join(
        f'{g:02d} 句 {len(idx)} 镜（{float(clips[idx[0]]["start"]):.2f} 到 {float(clips[idx[-1]]["start"]) + float(clips[idx[-1]]["duration"]):.2f} 秒）'
        for g, idx in enumerate(groups, 1) if idx) + '。']
    lines.append(cpu_said(round(by_cpu * 30), 1920, 1080)) if by_cpu else None
    lines.append(f'这次切了 {done} 段' + (f'（{"、".join(f"{k} {v} 段" for k, v in used.items())}）' if used else '')
                 + (f'，{skipped} 段上次已经切好没重切' if skipped else '') + '，每段都从成片切出、没有声音。'
                 + (f'上次分法留下的 {stale} 段不在这次的句子里，删掉了。' if stale else ''))
    if left > 0:
        lines.append(f'还剩 {left} 段没切。{reason}。' + ('再跑同一条命令会跳过已切好的镜头。' if done else ''))
    if failed:
        lines.append('没切成或不对的：' + '；'.join(failed[:8]) + '。显卡编码都不行时看看显卡驱动；别的问题照原因改好再跑一次。')
    if failed or left:
        lines.append('素材包还没切好，请勿交付。')
    else:
        lines.append(f'清单：{rel_out}/素材清单.md（全的）和每个句子文件夹里的 素材清单.md，写了每镜在成片里的起止、来源文件、原片时间码和画面处理'
                 + ('、单子里写的用途' if rows else '；加 --rows 画面单子.tsv 能把单子里每行的为什么写进用途一栏') + '。逐镜表可以直接照它写。')
    if not a.counts and not a.at and texts:
        lines.append('分句是按每句字数比例划到最近的镜头接缝上的；哪句分得不对，用 --counts 写每句几镜（比如 --counts 3,4,4,5,6,5）再跑一次。')
    if warn:
        lines.append('留意：' + '；'.join(warn) + '。')
    return '\n'.join(lines), (1 if failed or left > 0 else 0)
