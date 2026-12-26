"""剪映认不了的片源（mkv、10 位 HEVC）：打包前把时间线用到的那几段转成 h264 mp4，草稿里放转好的那几段，片源不动。

片源是蓝光电影的 mkv 时，draftout --pack 打出来剪映 11.5
及以前读不出；这里先把用到的镜头转好，草稿不用再重出。"""
import copy
import functools
import hashlib
import json
import math
import os
import re
import subprocess
from pathlib import Path

from .draft import Bad, _linked, safe_rel

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
FOLDER = '时间线/处理过的素材/剪映用'   # 转好的放这里：项目里看得见，下次再打包直接用
PAD = 0.25   # 前后各多留几秒，剪映里还能微调
ENCODERS = (('h264_nvenc', ['-preset', 'p5', '-cq', '19']), ('h264_qsv', ['-global_quality', '20']), ('h264_amf', ['-quality', 'quality']),
            ('libx264', ['-preset', 'medium', '-crf', '19']))   # 先挨个试显卡编码，都起不来退回处理器（没有独立显卡的电脑也要出得了片）
CPU_SECONDS = []   # 这一次打包里改用处理器转的那几段各多长（秒）：回话里明说一句


def stream_of(path, ffprobe):
    """(编码名, 像素格式)；读不出回 ('', '')。"""
    try:
        r = subprocess.run([ffprobe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name,pix_fmt', '-of', 'json', str(path)],
                           capture_output=True, timeout=60, creationflags=HIDE)
        st = (json.loads(r.stdout.decode('utf-8', 'replace') or '{}').get('streams') or [{}])[0]
    except (OSError, ValueError, subprocess.SubprocessError, IndexError):
        return '', ''
    return str(st.get('codec_name') or ''), str(st.get('pix_fmt') or '')


def needs(path, ffprobe):
    """剪映 11.5 及以前读不出的：mkv 封装，或者 10 位以上的 HEVC。"""
    if path.suffix.lower() == '.mkv':
        return 'mkv'
    if not ffprobe:
        return ''
    codec, pix = stream_of(path, ffprobe)
    if codec in ('hevc', 'h265') and any(b in pix for b in ('10', '12')):
        return '10 位 HEVC'
    return ''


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


def convert(ffmpeg, src, dst, start, length, video):
    """转一段：画面转 h264 8 位（只用显卡编码，挨个试），声音转 aac。都不行回 False。"""
    tmp = dst.with_name(dst.stem + '.part' + dst.suffix)
    head, end = [ffmpeg, '-hide_banner', '-nostdin', '-v', 'error'], ['-t', f'{length:.3f}']
    seek, cut = hear_from(src, round(start, 3))
    hear = [*seek, '-i', str(src)]   # 声音另开一次同一个文件来读：起点和画面的不一样
    see, begin = see_from(src, round(start, 3)) if video else ([], '')
    tries = [[*head, *see, '-i', str(src), *hear, '-map', '0:v:0', '-map', '1:a:0?', '-af', cut, *end, '-vf', begin + 'format=yuv420p', '-c:v', enc, *opts, '-c:a', 'aac', '-b:a', '192k',
              '-movflags', '+faststart', '-y', str(tmp)] for enc, opts in ENCODERS] if video else \
        [[*head, *hear, *end, '-vn', '-map', '0:a:0', '-af', cut, '-c:a', 'aac', '-b:a', '192k', '-y', str(tmp)]]
    for cmd in tries:
        try:
            done = subprocess.run(cmd, capture_output=True, timeout=900, creationflags=HIDE)
        except (OSError, subprocess.SubprocessError):
            continue
        if done.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
            tmp.replace(dst)
            if video and '-c:v' in cmd and cmd[cmd.index('-c:v') + 1] == 'libx264':
                CPU_SECONDS.append(length)
            return True
    tmp.unlink(missing_ok=True)
    return False


def cpu_said(frames, width, height):
    """没有可用的显卡编码、改用处理器出了片：明说一句，给个大概要多久（照 1080p 每秒约 25 帧估，像素多的按比例慢）。"""
    secs = frames * (width * height) / (1920 * 1080) / 25
    took = '不到半分钟' if secs < 30 else f'约 {max(1, round(secs / 60))} 分钟'
    return f'这台电脑没有可用的显卡编码，改用处理器出片，会慢一些（这样长的一段大约要{took}）。'


def in_project(work, rel):
    """片源在项目里、走得到、路上没有链接或目录联接、不在 .creator 里：回绝对路径；不是就回 None，交给 draft.build() 照它的规矩拒。"""
    p = safe_rel(rel) if isinstance(rel, str) else None
    if not p or p.split('/')[0].lower() == '.creator':
        return None
    root = Path(os.path.realpath(work))
    here = root
    for part in p.split('/'):
        here = here / part
        if _linked(here):
            return None
    try:
        real = here.resolve()
    except OSError:
        return None
    return real if root in real.parents and real.is_file() else None


def out_folder(work):
    """转好的放哪：时间线/处理过的素材/剪映用/，沿途每一层都不许是链接或目录联接、建好以后还在项目里，不然不写。"""
    root = Path(os.path.realpath(work))
    here = root
    for part in FOLDER.split('/'):
        here = here / part
        if os.path.lexists(here) and (_linked(here) or not here.is_dir()):
            raise Bad(f'{here.relative_to(root).as_posix()} 是链接、目录联接或者不是文件夹，转好的片段不往那里写。请用户把它换成普通文件夹。')
        here.mkdir(exist_ok=True)
    if root not in here.resolve().parents:
        raise Bad(f'{FOLDER} 的真实位置在项目外面，转好的片段不往那里写。')
    return here


def finite(v, default=None):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def given(c, key, default):
    """片段里的 in、speed：没写或写 null 用默认值；写了但不是有限的数（NaN、inf、字）回 None，这段不转（in=NaN 曾被当成 0 去转码）。"""
    v = c.get(key)
    return default if v is None else finite(v)


def compat(doc, work, ffmpeg, ffprobe):
    """回 (给草稿用的那一份时间线, [转了的说法], [没转成的说法])。没有要转的原样交回；原来的时间线文件不动。"""
    work = Path(work)
    media = doc.get('media') if isinstance(doc.get('media'), dict) else {}
    why, todo = {}, []
    for t in doc.get('tracks') or []:
        if not isinstance(t, dict) or t.get('kind') not in ('video', 'audio'):
            continue
        for c in t.get('clips') or []:
            rel = c.get('media') if isinstance(c, dict) else None
            if not isinstance(rel, str) or c.get('solid'):
                continue
            if rel not in why:
                src = in_project(work, rel)   # 项目外、带链接、在 .creator 里的不碰，交给 build() 拒
                why[rel] = needs(src, ffprobe) if src else ''
            inn, speed, dur = given(c, 'in', 0.0), given(c, 'speed', 1.0), finite(c.get('duration'))
            if why[rel] and inn is not None and inn >= 0 and speed and speed > 0 and dur and dur > 0:   # 写成 NaN、负数、没写长度的不转，交给 build() 说
                todo.append((t, c))
    if not todo:
        return doc, [], []
    if not ffmpeg:
        return doc, [], [f'{rel}（{w}）' for rel, w in why.items() if w]
    out = copy.deepcopy(doc)
    lanes = {id(t): k for k, t in enumerate(doc['tracks'])}
    folder = out_folder(work)
    done, failed = [], []
    for t, c in todo:
        rel = c['media']
        full = finite((media.get(rel) if isinstance(media.get(rel), dict) else {}).get('duration'))
        full = full if full and full > 0 else None
        inn, speed = given(c, 'in', 0.0), given(c, 'speed', 1.0)
        used = 0.1 if c.get('freeze') else finite(c['duration']) * speed
        s = max(0.0, inn - PAD)
        e = inn + used + PAD if not full else min(full, inn + used + PAD)
        video = t.get('kind') == 'video'
        stem = re.sub(r'[^\w\u4e00-\u9fff-]+', '_', Path(rel).stem)[:60] or '片源'   # 文件名只留字母、数字、汉字
        real = in_project(work, rel)
        try:
            st = real.stat()
            mark = f'{rel}|{st.st_size}|{st.st_mtime_ns}' + ('|从完整帧读' if loose(real) or is_flv(real) else '')   # 这几样以前转的，画面可能是错的：换个名字重转
        except (OSError, AttributeError):
            mark = rel
        tag = hashlib.sha1(mark.encode('utf-8')).hexdigest()[:8]   # 不同文件夹的同名片源、换过内容的片源不撞名
        name = f'{stem}_{tag}_{round(s * 1000)}_{round(e * 1000)}{".mp4" if video else ".m4a"}'
        dst = folder / name
        if _linked(dst) or dst.parent != folder:
            raise Bad(f'{FOLDER}/{name} 是链接，转好的片段不往那里写。')
        if not dst.is_file() and not convert(ffmpeg, in_project(work, rel), dst, s, e - s, video):
            failed.append(f'{rel} 第 {s:.1f} 到 {e:.1f} 秒（{why[rel]}）')
            continue
        new_rel = f'{FOLDER}/{name}'
        lane = out['tracks'][lanes[id(t)]]
        mine = next(x for x in lane['clips'] if isinstance(x, dict) and x.get('id') == c.get('id'))
        mine['media'], mine['in'] = new_rel, round(inn - s, 6)
        old = media.get(rel) if isinstance(media.get(rel), dict) else {}
        if not isinstance(out.get('media'), dict):   # media 写成了列表之类：build() 也当没写，这里换成空的再登记转好的片段
            out['media'] = {}
        out['media'][new_rel] = dict(old, duration=round(e - s, 6))
        done.append(f'{rel} 第 {s:.1f} 到 {e:.1f} 秒（{why[rel]}）')
    return out, done, failed
