"""assets proxy（代理剪辑）：给大视频出一份 540p 的小副本，看画面、抽帧、预览时不卡。

规则和剪辑页设置里「预览用小份副本」是同一套（shell/cut/media.cjs 的 wantProxy、proxyArgs）：
  - 只转 HEVC、AV1 这类不是 H.264 的，和大于 1080p 的；H.264 且不大于 1080p 的原片本来就不卡，不转；
  - 起点不是 0 的片源不转（换成副本以后时间会差开头那一截）；
  - 540p、H.264、1500k、每 15 帧一个关键帧、不用 B 帧、声音 AAC 128k；
  - 只用显卡编码（NVENC、QSV、AMF 依次试），一个都不行就不出，不用处理器编码。
副本放进 .creator/scratch/代理片/，不进素材/（素材索引、时间线、剪映草稿都不会把它当素材）。时间线、导出、草稿一律用原片；
副本只给看画面用，时间和原片一一对应。
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

FOLDER = '.creator/scratch/代理片'
ENCODERS = ('h264_videotoolbox',) if sys.platform == 'darwin' else ('h264_nvenc', 'h264_qsv', 'h264_amf')   # 和 media.cjs 的 PROXY_ENCODERS 同一个顺序；苹果电脑上只有系统自己的 videotoolbox
VIDEO = {'.mp4', '.mov', '.mkv', '.webm', '.m4v', '.avi', '.wmv', '.flv', '.ts', '.mts', '.m2ts', '.3gp', '.mpg', '.mpeg'}
SKIP = {'.creator', '.git', 'node_modules', '__pycache__', '时间线', '导出'}
BIG = 1920 * 1088     # 比这个像素数大的算「大于 1080p」
BUDGET = 90           # 前台一次命令从头到尾最多花这么多秒（探测、试编码、转码都算在里面，插件约定一百秒内回话）；没做完的下次接着做
TRY = 15              # 试一个显卡编码器最多等多少秒
SPARE = 8             # 转一份片子前至少还剩这么多秒才开始，不够就留到下次
MOST_FILES = 200
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
LOST = re.compile(rb'(?i)hardware accelerator failed to decode|vt decoder cb')   # 苹果的显卡解码丢了帧，退出码照样是 0，只在报错里说一句（同 media.cjs 的 LOST）
USAGE = """  assets proxy 视频… | --all    给大视频出 540p 的小副本（HEVC、AV1、大于 1080p 的才出，规则和剪辑页预览副本一样）；--all 是项目里所有视频
                                 副本放 .creator/scratch/代理片/，回话给每份多大、省了多少；只给看画面用，时间线和导出照用原片"""


class Bad(Exception):
    pass


def size_text(n):
    return f'{n / 2 ** 30:.2f} GB' if n >= 2 ** 30 else f'{n / 2 ** 20:.1f} MB' if n >= 2 ** 20 else f'{max(n, 0) / 1024:.0f} KB'


def clean(work, given):
    raw = str(given).replace('\\', '/').strip()
    parts = [x for x in raw.split('/') if x not in ('', '.')]
    if not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts:
        raise Bad(f'{json.dumps(str(given), ensure_ascii=False)} 不是项目里的位置：写相对项目文件夹的路径，用 / 分隔，比如 素材/开头.mp4。项目外面的片子先 sources import 进来。')
    path = (work / '/'.join(parts)).resolve()
    if work not in path.parents:
        raise Bad(f'{raw} 指到了项目文件夹外面，不处理。')
    if not path.is_file():
        raise Bad(f'项目里没有 {"/".join(parts)}。确认路径；想看有哪些视频用 assets list --type 视频。')
    return '/'.join(parts), path


def tool(name):
    path = shutil.which(name)
    if not path:
        raise Bad(f'这台电脑找不到 {name}，出不了小副本。这要用户自己处理：ffmpeg（要带 ffprobe）没配好，小副本就出不了，原片照用。')
    return path


def probe(path, timeout=30):
    """{codec, w, h, start, seconds, turned}；读不了回 None。"""
    try:
        done = subprocess.run([tool('ffprobe'), '-v', 'error', '-of', 'json', '-show_streams', '-show_format', str(path)], capture_output=True, timeout=timeout,
                              creationflags=HIDE, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None   # 探测超时当读不了
    if done.returncode != 0:
        return None
    try:
        d = json.loads(done.stdout or '{}')
    except ValueError:
        return None
    v = next((s for s in d.get('streams', []) if s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic')), None)
    if not v:
        return None
    rot = [x.get('rotation') for x in v.get('side_data_list', []) if 'rotation' in x] or [v.get('tags', {}).get('rotate')]
    try:
        turned = abs(float(rot[0])) % 360 > 0.5
    except (TypeError, ValueError):
        turned = False
    num = lambda x: float(x) if x not in (None, '', 'N/A') else 0.0
    return dict(codec=str(v.get('codec_name', '')).lower(), w=int(v.get('width') or 0), h=int(v.get('height') or 0), start=num(d.get('format', {}).get('start_time')),
                seconds=num(d.get('format', {}).get('duration')), turned=turned)


def verdict(info):
    """('转' | '不转', 原因)。和 media.cjs 的 wantProxy 一个规则。"""
    if info['start'] and abs(info['start']) > 0.001:
        return '不转', f'片源起点不是 0（是 {info["start"]:.3f} 秒），换成副本以后时间会差开头那一截'
    if info['codec'] != 'h264':
        return '转', f'{info["codec"].upper()} 编码，播放时解码吃力'
    if info['w'] * info['h'] > BIG:
        return '转', f'{info["w"]}×{info["h"]}，大于 1080p'
    return '不转', f'{info["codec"].upper()}、{info["w"]}×{info["h"]}，不大于 1080p，原片本来就不卡'


def args_for(enc, how, src, out):
    """和 media.cjs 的 proxyArgs 一样的参数。how：cuda（N 卡全程在显卡上）、plain，或 cpu（AV1 只用处理器解，编码照旧用显卡）。"""
    cap = ['-qmin', '-1', '-qmax', '-1'] if enc == 'h264_videotoolbox' else ['-maxrate', '3000k', '-bufsize', '3000k']   # 苹果只给平均码率，缘由见 media.cjs 的 VT_FREE
    tail = ['-map', '0:v:0', '-map', '0:a:0?', '-g', '15', '-bf', '0', '-b:v', '1500k', *cap,
            '-c:a', 'aac', '-b:a', '128k', '-ac', '2', '-movflags', '+faststart', '-f', 'mp4', '-y', str(out)]
    head = ['-hide_banner', '-nostdin', '-loglevel', 'error']
    if how == 'cuda':
        return [*head, '-threads', '1', '-hwaccel', 'cuda', '-hwaccel_output_format', 'cuda', '-extra_hw_frames', '2', '-dts_delta_threshold', '1000000', '-i', str(src), '-filter_threads', '1',
                '-vf', 'scale_cuda=-2:540:format=nv12', '-c:v', enc, '-preset', 'p1', '-rc-lookahead', '0', '-surfaces', '4', '-delay', '0', *tail]
    return [*head, *([] if how == 'cpu' else ['-hwaccel', 'videotoolbox' if sys.platform == 'darwin' else 'd3d11va']), '-dts_delta_threshold', '1000000', '-i', str(src), '-vf', 'scale=-2:540,format=nv12', '-c:v', enc, *tail]


def try_encoder(ffmpeg, enc, timeout=TRY):
    """试编一小段黑画面：True 能用、False 不能用（笔记本关掉独显时 NVENC 就不在）、None 没等到结果（机器很忙，不能说它不能用）。"""
    try:
        done = subprocess.run([ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=c=black:s=640x360:d=0.3:r=10',
                               '-pix_fmt', 'nv12', '-c:v', enc, '-f', 'null', '-'], capture_output=True, timeout=max(1.0, timeout), creationflags=HIDE, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None
    except OSError:
        return False
    return done.returncode == 0


def videos_in(work):
    found = []
    for folder, dirs, files in os.walk(work):
        dirs[:] = [d for d in dirs if d not in SKIP and not d.startswith('.')]
        if sys.platform == 'darwin' and Path(folder) == Path(work):
            dirs[:] = [d for d in dirs if d != '原片备份']   # 软件替用户留的旧样子（core/gate/originals.py），不当素材
        for name in files:
            if Path(name).suffix.lower() in VIDEO:
                found.append((Path(folder) / name).relative_to(work).as_posix())
    return sorted(found)


def ways(enc, info):
    """先后试哪几种解码。AV1 只用处理器解：没有再编码、只剪短过的，自带的 ffmpeg 6.1.1 用显卡会解出一片绿或剪掉的画面（见 shell/cut/export.cjs 的 HW_CODECS）。"""
    if sys.platform == 'darwin' and info['codec'] == 'prores':   # 没有专门硬件的苹果电脑，系统解 ProRes 会一直等，不报错也不退（见 shell/cut/media.cjs 的 SOFT）
        return ['cpu']
    if sys.platform == 'darwin' and info['codec'] != 'av1':   # 系统的硬件解码认不了的，再用处理器解一遍（编码照旧用硬件）
        return ['plain', 'cpu']
    return ['cpu'] if info['codec'] == 'av1' else ['cuda', 'plain'] if enc == 'h264_nvenc' and not info['turned'] else ['plain']


def target_of(work, rel, src, codec=''):
    """副本名里带路径、大小、修改时间（到纳秒）的指纹：不同文件夹里的同名文件、同一秒落盘的文件不会认成同一份。
    AV1 多记一笔转法：以前用显卡解坏的那几份不再认。
    ts、mpg 也多记一笔：以前中间断过十几秒的，后面的画面被 ffmpeg 往前接了，照着它报的时刻和原片对不上（见 shell/cut/media.cjs 的 byClock）。"""
    st = src.stat()
    made = ('|av1-cpu' if codec == 'av1' else '') + ('|gap' if src.suffix.lower() in ('.ts', '.mts', '.m2ts', '.mpg', '.mpeg') else '')
    stamp = hashlib.sha1(f'{rel}|{st.st_size}|{st.st_mtime_ns}{made}'.encode('utf-8')).hexdigest()[:14]
    return work / FOLDER / f'{Path(rel).stem[:50]}_{stamp}_540p.mp4'


def run(rest, work, ctx=None):
    work = Path(work).resolve()
    later = bool(ctx and ctx.get('later'))   # 软件的 later 在后台跑它，不设期限
    allv = '--all' in rest
    wanted = [x for x in rest if x != '--all']
    bad = [x for x in wanted if x.startswith('--')]
    if bad:
        raise Bad(f'assets proxy 不认 {bad[0]}。写法：\n{USAGE}')
    if allv and wanted:
        raise Bad('--all 和具体文件二选一：要全部就只写 assets proxy --all，要某几份就把路径写出来。')
    if not allv and not wanted:
        raise Bad(f'要写哪份视频，或者 --all。\n{USAGE}')
    rels = videos_in(work) if allv else [clean(work, x)[0] for x in wanted]
    if allv and not rels:
        return '项目里没有视频，不用出小副本。', 0
    start = time.time()
    deadline = None if later else start + BUDGET
    left_time = lambda: None if deadline is None else deadline - time.time()
    todo, skipped, many = [], [], len(rels) > MOST_FILES
    fine = odd_start = unreadable = 0
    unchecked = []
    for rel in rels[:MOST_FILES]:
        remain = left_time()
        if remain is not None and remain < 3:
            unchecked.append(rel)
            continue
        info = probe(work / rel, 30 if remain is None else min(30, remain))
        if info is None:
            unreadable += 1
            skipped.append(f'- {rel}：读不了（不是视频、文件坏了，或探测没等到结果），跳过。')
            continue
        what, why = verdict(info)
        if what == '不转':
            if info['start'] and abs(info['start']) > 0.001:
                odd_start += 1
            else:
                fine += 1
            skipped.append(f'- {rel}：不转，{why}。')
        else:
            from . import masked
            try:
                picked, _, _ = masked.safe(work, rel, 0, info['seconds'] or None, '制作代理')
            except ValueError as exc:
                return str(exc), 1
            todo.append((rel, work / picked, info, why))
    lines = []
    made, saved_from, saved_to, left, failed_files = [], 0, 0, [], []
    busy = False
    if todo:
        ffmpeg = tool('ffmpeg')
        tested = {}   # 编码器 → True/False，这条命令里每个只试一次
        order = list(ENCODERS)   # 转成功过的排到最前面（和剪辑页一样：用过哪个就一直用哪个）
        for rel, path, info, why in todo:
            out = target_of(work, rel, path, info['codec'])
            if out.is_file() and out.stat().st_size > 0:
                made.append((rel, out, info, path.stat().st_size, out.stat().st_size, 0.0, '已有'))
                continue
            remain = left_time()
            if remain is not None and remain < SPARE:
                left.append(rel)
                continue
            tmp = out.with_name(out.name + '.part')
            enc_used, took, timed_out = None, 0.0, False
            for enc in list(order):
                if enc not in tested:
                    remain = left_time()
                    tested[enc] = try_encoder(ffmpeg, enc, TRY if remain is None else min(TRY, remain))
                if tested[enc] is None:
                    busy = True
                if not tested[enc]:
                    continue
                for how in ways(enc, info):
                    remain = left_time()
                    if remain is not None and remain < 2:
                        timed_out = True
                        break
                    (work / FOLDER).mkdir(parents=True, exist_ok=True)
                    s0 = time.time()
                    try:
                        done = subprocess.run([ffmpeg, *args_for(enc, how, path, tmp)], capture_output=True, timeout=remain,   # 剩多少秒就最多等多少秒，不超过整条命令的期限
                                              creationflags=HIDE, stdin=subprocess.DEVNULL)
                    except subprocess.TimeoutExpired:
                        tmp.unlink(missing_ok=True)
                        timed_out = True
                        break
                    if done.returncode == 0 and not (sys.platform == 'darwin' and how == 'plain' and LOST.search(done.stderr or b'')) and tmp.is_file() and tmp.stat().st_size > 0:
                        os.replace(tmp, out)
                        enc_used, took = enc, time.time() - s0
                        break
                    tmp.unlink(missing_ok=True)
                if enc_used or timed_out:
                    break
            if enc_used:
                made.append((rel, out, info, path.stat().st_size, out.stat().st_size, took, enc_used))
                order.remove(enc_used)
                order.insert(0, enc_used)
            elif timed_out:
                left.append(rel + '（这一份前台做不完，用 python .creator/kit/tool.py later \'@assets\' proxy 同样的参数放后台做）')
            else:
                failed_files.append(rel)
        if not made and not left and not any(v for v in tested.values()) and tested:
            if busy:
                return ('这次没出小副本：试显卡编码时等了一阵没有结果（机器很忙，转码在排队时会这样），不能说它用不了。过一会儿再敲同一条命令。'), 1
            if sys.platform == 'darwin':
                return ('没有出小副本：这台苹果电脑上系统的硬件编码（VideoToolbox）起不来。小副本只许用硬件编码，不用处理器编码，所以这次不出，'
                        '这条路现在走不通，先照用原片，看画面会慢一些；过一会儿同一条命令也许就能出。'), 1
            return ('没有出小副本：这台电脑上显卡编码（NVENC、QSV、AMF）一个都用不了（笔记本关了独显、或显卡驱动不在时会这样）。'
                    '小副本只许用显卡编码，不用处理器编码，所以这次不出；这条路本机现在走不通，先照用原片，看画面会慢一些；用户那边显卡编码可用时，同一条命令就能出。'), 1
    for rel in failed_files:
        skipped.append(f'- {rel}：硬件编码没转成（片子可能有特殊格式），没出小副本，原片照用。' if sys.platform == 'darwin' else
                       f'- {rel}：显卡编码都没转成（片子可能有特殊格式），没出副本，原片照用。')
    for rel, out, info, a, b, took, enc in made:
        saved_from += a
        saved_to += b
        rel_out = out.relative_to(work).as_posix()
        how = '之前出过，没重做' if enc == '已有' else f'{enc}，用了 {took:.1f} 秒'
        lines.append(f'- {rel}（{info["codec"].upper()} {info["w"]}×{info["h"]}，{info["seconds"]:.0f} 秒，{size_text(a)}）→ {rel_out}（540p，{size_text(b)}，'
                     f'省 {100 * (1 - b / a):.0f}%；{how}）' if a else f'- {rel} → {rel_out}')
    head = []
    if made:
        head.append(f'出了 {len(made)} 份 540p 小副本：原片共 {size_text(saved_from)} → 副本共 {size_text(saved_to)}，省了 {size_text(saved_from - saved_to)}（{100 * (1 - saved_to / max(1, saved_from)):.0f}%）。')
    elif not todo and not unchecked:
        parts = [f'{n} 份{w}' for n, w in ((fine, '本来就不卡（H.264 且不大于 1080p）'), (odd_start, '起点不是 0（换成副本时间会差开头）'), (unreadable, '读不了')) if n]
        head.append('这次一份小副本也没出：' + '、'.join(parts) + '。')
    elif failed_files and not left:
        head.append('这次一份小副本也没出：硬件编码试过了能用，但每一份都没转成。' if sys.platform == 'darwin' else '这次一份小副本也没出：显卡编码试过了能用，但每一份都没转成。')
    text = '\n'.join(head + lines + skipped)
    if left or unchecked:
        text += ('\n这次没来得及做（前台一条命令最多花 90 秒），再敲同一条命令接着做，做好的会跳过：\n'
                 + '\n'.join('- ' + x + ('（还没来得及查）' if x in unchecked else '') for x in left + unchecked))
    if many:
        text += f'\n项目里视频超过 {MOST_FILES} 份，这次只看了前 {MOST_FILES} 份；分几次写出路径做。'
    if made:
        text += ('\n小副本只给看画面用（look、抽帧、预览）：时间和原片一一对应，但时间线、cut add、导出、剪映草稿一律写原片的路径，不要把副本放进时间线。'
                 '\n剪辑页里要不要用小副本播放，由用户在设置里开关，和这条命令互不影响。')
    code = 1 if not made and not left and not unchecked and (failed_files or (unreadable and not fine and not odd_start)) else 0
    return text, code
