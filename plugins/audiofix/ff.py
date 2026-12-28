"""audiofix 共用的：起 ffmpeg、读文件基本信息、边解边量（声道、底噪、削波、直流）、响度、项目里的路径和不覆盖的输出名。"""
import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
OUT = '素材/录音处理'      # 做好的文件放这里（不动原文件）
WAIT = 100                 # 一条 ffmpeg 最多等多久（秒），一次调用要在两分钟内回话
LOOK_SECONDS = 1200        # 体检最多看前这么多秒


class Bad(Exception):
    """照实告诉 AI 哪里不对、下一步怎么办。"""


def find_tool(name):
    path = shutil.which(name)
    if not path:
        raise Bad(f'这台电脑找不到 {name}。录音处理要用 ffmpeg 和 ffprobe，装好并放进 PATH 再试。')
    return path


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


HOLE = 1.0   # 声音的时刻一下跳过这么多秒，才算中间断过
MOST_QUIET = 600   # 要补的加起来超过这么多秒就不补：ffmpeg 把补的静音整段放在内存里，断 9 分钟的几秒做完、断 3 小时的吃掉 2.5 GB 还做不完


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


def fill(path):
    """中间断过的 ts、mpg，读声音的滤镜最前面要接的一截：空着的那几秒补成静音，处理好的声音放回时间线才对得上画面。没断过的回空的，命令和以前一字不差。
    断得太久的也回空的，和以前一样断开以后早了：这种先转成 mp4 再做。"""
    return 'aresample=async=1:min_hard_comp=1,' if 0 < sum(long for _, long in holes(path)) <= MOST_QUIET else ''


def call(cmd, timeout=WAIT, data=None):
    try:
        return subprocess.run(cmd, input=data, capture_output=True, timeout=timeout, creationflags=HIDE, stdin=None if data is not None else subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise Bad(f'{Path(cmd[0]).stem} 超过 {timeout} 秒没做完，停下了。这一段比较长，用 later audiofix 加原来的参数在后台做。') from None


def tail(raw):
    lines = [x.strip() for x in (raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else str(raw)).strip().splitlines() if x.strip()]
    return lines[-1][:300] if lines else '（没有输出）'


def inside(work, rel):
    """项目里的一个文件：(规整后的相对路径, 绝对路径)。绝对路径、..、项目外面一律不收。"""
    raw = str(rel).replace('\\', '/')
    parts = [x for x in raw.split('/') if x not in ('', '.')]
    if not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts:
        raise Bad(f'要写项目文件夹里的相对路径，用 / 分隔，比如 素材/口播.wav。你写的是 {json.dumps(str(rel), ensure_ascii=False)}。项目外面的文件先复制进项目。')
    norm = '/'.join(parts)
    path = (Path(work) / norm).resolve()
    if Path(work).resolve() not in path.parents:
        raise Bad(f'{norm} 指到了项目文件夹外面，不读也不写。')
    inner = path.relative_to(Path(work).resolve()).parts
    if inner[0].lower() == '.creator' and not (len(inner) > 1 and inner[1].lower() == 'scratch'):
        raise Bad(f'{norm} 在 .creator 里，是软件自己的内部文件，不读也不写（.creator/scratch 除外）。')
    if not path.is_file():
        raise Bad(f'项目里没有 {norm}。确认路径是相对项目文件夹写的；项目外面的文件先复制进项目。')
    return norm, path


def own_folder(work, rel):
    """固定的输出文件夹：路上任何一层是符号链接或目录联接、真实位置跑出项目，都不写；没有就建。回绝对路径。"""
    root = Path(work).resolve()
    here = root
    for part in [x for x in rel.split('/') if x]:
        here = here / part
        if os.path.lexists(here):
            info = os.lstat(here)
            if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003:   # 联接看「挂载点」标记
                raise Bad(f'项目里的 {rel} 是链接或目录联接，指到了别处，不往里面写。请用户把它换成普通文件夹。')
    folder = root / rel
    folder.mkdir(parents=True, exist_ok=True)
    if folder.resolve() != root / rel and root not in folder.resolve().parents:
        raise Bad(f'项目里的 {rel} 真实位置在项目外面，不往里面写。请用户把它换成普通文件夹。')
    return folder


def out_path(work, stem, tag, ext='.wav'):
    """素材/录音处理/ 下一个还没有的文件名，已有同名的加 _2、_3，从不盖掉。"""
    folder = own_folder(work, OUT)
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', stem).strip(' ._')[:60] or '录音'
    n = 1
    while True:
        name = f'{stem}_{tag}{"" if n == 1 else "_" + str(n)}{ext}'
        if not (folder / name).exists():
            return f'{OUT}/{name}', folder / name
        n += 1


def out_given(work, given, source):
    """--out 写的那个文件：(规整后的相对路径, 绝对路径)。只收项目里、.wav、还没有的文件，不写到原文件上，不写进 .creator（.creator/scratch 除外）；
    上一层文件夹没有就建（路上不许有链接或目录联接）。已经有同名的照实说，不盖。"""
    raw = str(given).replace('\\', '/')
    parts = [x for x in raw.split('/') if x not in ('', '.')]
    if not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts:
        raise Bad(f'--out 写项目文件夹里的相对路径，用 / 分隔，比如 .creator/scratch/口播_清理.wav 或 导出/口播_成品_v1.wav。你写的是 {json.dumps(str(given), ensure_ascii=False)}。')
    norm = '/'.join(parts)
    if not norm.lower().endswith('.wav'):
        raise Bad(f'--out 要写一个 .wav 文件名（{norm} 不是）。')
    inner = [x.lower() for x in parts]
    if inner[0] == '.creator' and not (len(inner) > 2 and inner[1] == 'scratch'):
        raise Bad(f'{norm} 在 .creator 里，是软件自己的内部文件，不写（.creator/scratch 下面可以）。')
    folder = own_folder(work, '/'.join(parts[:-1])) if len(parts) > 1 else Path(work).resolve()
    path = folder / parts[-1]
    if path.resolve() == Path(source).resolve():
        raise Bad(f'--out 写的就是原文件 {norm}，原文件不动。换一个名字。')
    if path.exists():
        raise Bad(f'{norm} 已经有了，不盖掉它。换一个名字（比如名字后面加 _v2），或者先确认旧的不要了、由你删掉再写。')
    return norm, path


def probe(path):
    """{seconds, rate, channels, video}；没有音轨就报。"""
    done = call([find_tool('ffprobe'), '-v', 'error', '-of', 'json', '-show_streams', '-show_format', str(path)], timeout=30)
    if done.returncode != 0:
        raise Bad(f'读不了这个文件（{tail(done.stderr)}）。确认它是音频或视频、文件没写完或没坏。')
    d = json.loads(done.stdout or '{}')
    audio = next((s for s in d.get('streams', []) if s.get('codec_type') == 'audio'), None)
    if not audio:
        raise Bad('这个文件里没有音轨，没东西可处理。')
    seconds = float(d.get('format', {}).get('duration') or audio.get('duration') or 0)
    return dict(seconds=seconds, rate=int(audio.get('sample_rate') or 0), channels=int(audio.get('channels') or 0),
                video=any(s.get('codec_type') == 'video' and not s.get('disposition', {}).get('attached_pic') for s in d.get('streams', [])))


def db(x):
    return 10 * float(np.log10(max(float(x), 1e-12)))


def measure(path, rate, channels, seconds=LOOK_SECONDS):
    """边解码边量，不整段读进内存。回字典：每个声道的 rms/峰值（dBFS）和直流（比例），两边相关系数，底噪、说话电平、削波数。"""
    if np is None:
        raise Bad('这台电脑的 Python 没装 numpy，量不了声道和底噪。请用户装好（pip install numpy）后再试；channels、clean、loudness 不受影响。')
    ch = min(channels, 2)
    win = max(1, rate // 20)                     # 50 毫秒一窗
    block = win * 200
    cmd = [find_tool('ffmpeg'), '-v', 'error', '-nostdin', '-xerror', '-dts_delta_threshold', '1000000', '-i', str(path), '-map', '0:a:0', '-vn', '-t', str(seconds), '-ac', str(ch), '-f', 'f32le', '-']
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=HIDE, stdin=subprocess.DEVNULL)
    n, s1, s2, peak, clips, cross, mid, side = 0, np.zeros(ch), np.zeros(ch), np.zeros(ch), 0, 0.0, 0.0, 0.0
    wins = []
    try:
        while True:
            raw = proc.stdout.read(block * ch * 4)
            if not raw:
                break
            x = np.frombuffer(raw[:len(raw) // (4 * ch) * 4 * ch], dtype='<f4').reshape(-1, ch).astype(np.float64)
            n += len(x)
            s1 += x.sum(0)
            s2 += (x * x).sum(0)
            peak = np.maximum(peak, np.abs(x).max(0))
            hot = (np.abs(x) >= 0.999).any(1)
            clips += int((hot[:-2] & hot[1:-1] & hot[2:]).sum())
            if ch == 2:
                cross += float((x[:, 0] * x[:, 1]).sum())
                mid += float(((x[:, 0] + x[:, 1]) ** 2).sum()) / 4
                side += float(((x[:, 0] - x[:, 1]) ** 2).sum()) / 4
            whole = len(x) // win * win
            if whole:
                wins.append((x[:whole].reshape(-1, win, ch) ** 2).mean(1))
        err = proc.stderr.read()
        proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.stdout.close()
        proc.stderr.close()
    if proc.returncode or n == 0:
        raise Bad(f'ffmpeg 解不出声音（{tail(err)}）。确认文件没坏。')
    out = dict(samples=n, seconds=n / rate, channels=ch, rms=[db(v / n) for v in s2], peak=[db(v * v) for v in peak], dc=[float(v / n) for v in s1], clips=clips)
    if ch == 2:
        out['corr'] = cross / max(float(np.sqrt(s2[0] * s2[1])), 1e-12)
        out['mid_side_db'] = db(side / max(mid, 1e-15)) if mid > 0 or side > 0 else 0.0
    power = np.concatenate(wins) if wins else np.zeros((0, ch))
    main = power[:, int(np.argmax(s2))] if len(power) else np.zeros(0)       # 声音最大的那个声道
    live = main[main > 1e-12]
    out['silent_share'] = 1 - len(live) / max(1, len(main))
    if len(live) >= 10:
        levels = 10 * np.log10(live)
        out['floor'], out['speech'] = float(np.percentile(levels, 10)), float(np.percentile(levels, 95))
    else:
        out['floor'] = out['speech'] = None
    return out


def loudness(path, seconds=None, timeout=WAIT):
    """ffmpeg ebur128 量：{lufs, lra, true_peak}。没读到数字（比如整段静音）时报。"""
    cmd = [find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-nostats', '-xerror', '-v', 'info', '-dts_delta_threshold', '1000000', '-i', str(path), '-map', '0:a:0', '-vn']
    cmd += (['-t', str(seconds)] if seconds else []) + ['-af', 'ebur128=peak=true:framelog=quiet', '-f', 'null', '-']
    done = call(cmd, timeout)
    text = done.stderr.decode('utf-8', 'replace')
    if done.returncode:
        raise Bad(f'解码失败（{tail(text)}）。请换完整的音轨后重试。')
    got = {}
    for key, pat in (('lufs', r'\n\s*I\s*:\s*(-?[\d.]+) LUFS'), ('lra', r'\n\s*LRA:\s*([\d.]+) LU'), ('true_peak', r'\n\s*Peak:\s*(-?[\d.]+|-inf) dBFS')):
        found = re.findall(pat, text)
        got[key] = float(found[-1]) if found else None
    if got['lufs'] is None:
        raise Bad(f'没量出响度（{tail(text)}）。确认文件有声音、没坏。')
    return got


def solid_peak(path, timeout=WAIT):
    """内容顶到多高（dBFS）：每 0.02 秒看一次峰值，连着 0.12 秒以上都不低于它的最大值；0.06 到 0.12 秒的（一个响的字、一声笑）放宽 2 dB，更短的是尖峰，不算。已经限过幅的（最高处齐平）不再放宽，免得调一次压一次。限幅 50 毫秒才放完，每一格把前两格也算上。"""
    done = call([find_tool('ffmpeg'), '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', '-i', str(path), '-map', '0:a:0', '-vn', '-af',
                 'aresample=96000,asetnsamples=1920:p=0,astats=metadata=1:reset=1:measure_perchannel=none:measure_overall=Peak_level,'
                 'ametadata=mode=print:key=lavfi.astats.Overall.Peak_level:file=-', '-f', 'null', '-'], timeout)
    p = [float(x) for x in re.findall(r'Peak_level=(\S+)', done.stdout.decode('utf-8', 'replace'))]
    near = [max(p[max(0, k - 2):k + 1]) for k in range(len(p))]
    top = lambda n: max((min(near[k:k + n]) for k in range(len(near) - n + 1)), default=max(p, default=0.0))   # noqa: E731
    level = sum(x > max(p) - 0.1 for x in p) >= 6 if p else False
    return max(top(8), top(5) - (0 if level else 2))
