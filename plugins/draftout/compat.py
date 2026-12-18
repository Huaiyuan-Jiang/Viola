"""剪映认不了的片源（mkv、10 位 HEVC）：打包前把时间线用到的那几段转成 h264 mp4，草稿里放转好的那几段，片源不动。

片源是蓝光电影的 mkv 时，draftout --pack 打出来剪映 11.5
及以前读不出；这里先把用到的镜头转好，草稿不用再重出。"""
import copy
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


def convert(ffmpeg, src, dst, start, length, video):
    """转一段：画面转 h264 8 位（只用显卡编码，挨个试），声音转 aac。都不行回 False。"""
    tmp = dst.with_name(dst.stem + '.part' + dst.suffix)
    head = [ffmpeg, '-hide_banner', '-nostdin', '-v', 'error', '-ss', f'{start:.3f}', '-i', str(src), '-t', f'{length:.3f}']
    tries = [[*head, '-map', '0:v:0', '-map', '0:a:0?', '-vf', 'format=yuv420p', '-c:v', enc, *opts, '-c:a', 'aac', '-b:a', '192k',
              '-movflags', '+faststart', '-y', str(tmp)] for enc, opts in ENCODERS] if video else \
        [[*head, '-vn', '-map', '0:a:0', '-c:a', 'aac', '-b:a', '192k', '-y', str(tmp)]]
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
            mark = f'{rel}|{st.st_size}|{st.st_mtime_ns}'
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
