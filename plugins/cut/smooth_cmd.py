"""cut smooth 智能补帧和变速后补帧。

慢放（speed 小于 1）或者素材帧率比画布低时，同一张画面会在成片里连着出现好几帧，看着一顿一顿的。
这里用 ffmpeg 的运动补偿插帧（minterpolate，光流类做法）把这一段烘成一份新素材：按片段的变速先放慢，再补到画布帧率，
用显卡编码存进 素材/补帧/，片段换成它（入点 0、速度 1、长度不变）。剪辑页预览和导出用的是同一份文件，天然一致。
回话给补帧前后成片里这一段的画面帧数、其中和上一帧一样的重复帧数（解码后实测）、新合成了多少帧。"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

from .new_files import publish
from .main import Bad, hear_from, is_flv, loose, see_from

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
MOST = 1800          # 一次最多烘这么多帧（60 帧每秒就是 30 秒）
RATE_1080 = 3.5      # minterpolate 在 1080p 上一条进程每秒约烘 3.5 帧（实测，处理器单线程，和编码器无关）
BUDGET = 75          # 一条命令最多烘这么多秒：底座一条命令常见上限 120 秒，cut 自己最多等 90 秒
WAIT = 85            # 等烘的程序最多等这么久，比底座的上限短，超了自己停、收拾干净
HANDLE = 0.5         # 两头各多烘这么多秒（素材够的话）：叠化这类转场要往两头多放半个转场
ENCODERS = (('h264_nvenc', ['-preset', 'p5', '-rc', 'vbr', '-cq', '18', '-b:v', '0']),
            ('h264_qsv', ['-global_quality', '18', '-preset', 'slow']),
            ('h264_amf', ['-quality', 'quality', '-rc', 'cqp', '-qp_i', '18', '-qp_p', '18']))
if sys.platform == 'darwin':
    ENCODERS = (('h264_videotoolbox', ['-q:v', '70']),)
CPU = ('libx264', ['-preset', 'medium', '-crf', '18'])
USAGE = 'cut smooth 集名 片段编号或画面轨… [--fps 60] [--cpu]'
EXAMPLE = 'cut smooth 第1集 c_ab12'
HOW = ('cut smooth 补帧：慢放的段（speed 小于 1，比如 cut set 集名 片段 speed=0.25 或 cut ramp 以后）和帧率比画布低的素材，'
       '用运动补偿插帧烘成一份顺滑的新素材（素材/补帧/），片段换成它，长度、位置、关键帧都不变。写轨编号（v1）就把这条轨上需要补的段一起补。'
       '--fps 写补到每秒几帧，不写就照画布帧率。回话给补前补后的重复帧数（实测）。用显卡编码；没有能用的显卡编码时不做，确实要用处理器慢慢烘加 --cpu。'
       '两头素材够时各多烘半秒给转场用。倒放、定格、图片不补。不要了用 cut undo 集名 换回原来的。')


def register(COMMANDS, USAGE_, EXAMPLE_, HOW_, HOW_OF, ALIAS, OP_WORDS):
    COMMANDS['smooth'] = cmd_smooth
    USAGE_['smooth'], EXAMPLE_['smooth'], HOW_['smooth'] = USAGE, EXAMPLE, HOW
    HOW_OF['smooth'] = 'smooth'
    for word in ('interpolate', 'interp', 'optical_flow', 'opticalflow', 'frame_interpolation', 'minterpolate', 'slowmo', 'slow_motion', '补帧', '智能补帧', '光流'):
        ALIAS.setdefault(word, 'smooth')
    OP_WORDS['smooth'] = 'set'


def atempo(speed):
    """把声音按 speed 倍放（不变调）：atempo 每级只收 0.5 到 100，慢于 0.5 倍要串几级。"""
    parts, s = [], speed
    while s < 0.5:
        parts.append('atempo=0.5')
        s /= 0.5
    parts.append(f'atempo={s:.6f}')
    return ','.join(parts)


def speed_audio(c, speed):
    if c.get('keep_pitch') is not False:
        return atempo(speed)
    # 和导出一样先转成 48 kHz，再改采样率。单独的 pitch 仍由出片时处理。
    rate = int(48000 * speed + .5)
    chain = f'aresample=48000,asetrate={rate},aresample=48000'
    tempo = speed * 48000 / rate
    return chain if abs(tempo - 1) <= 1e-9 else chain + ',' + atempo(tempo)


def plan_clip(doc, c, fps_want, info):
    """(要补到每秒几帧, 现在每秒有几张不同的画面, 成片里这一段几帧)；不用补时 Bad。"""
    speed = float(c.get('speed', 1) or 1)
    src_fps = float(info.get('fps') or 30)
    target = fps_want or float((doc.get('canvas') or {}).get('fps') or 30)
    distinct = src_fps * speed
    if distinct >= target * 0.98:
        raise Bad(f'{c["id"]} 不用补：素材每秒 {src_fps:g} 帧、速度 {speed:g} 倍，成片里每秒已经有 {distinct:g} 张不同的画面，'
                  f'不少于要补到的 {target:g} 帧。要更顺就把画布帧率调高（cut canvas 集名 --fps 60）再补，或者写 --fps 60。')
    frames = int(round(float(c['duration']) * target))
    return target, distinct, frames


def gray_frames(cmd, run):
    """跑一条只解码的 ffmpeg，读成小灰度图：[字节串]。"""
    done = run(cmd, capture_output=True, timeout=1800, stdin=subprocess.DEVNULL, creationflags=HIDE)
    raw = done.stdout or b''
    n = len(raw) // (96 * 54)
    return [raw[k * 96 * 54:(k + 1) * 96 * 54] for k in range(n)]


def repeats(frames):
    """和上一帧几乎一样的帧有几张。门槛跟着这一段自己动得多快走：帧间差的 90 分位的两成（慢放本来每帧动得少，用死门槛会把补出来的帧也算成重复）。"""
    diffs = [sum(abs(x - y) for x, y in zip(a[::7], b[::7])) / max(1, len(a[::7])) for a, b in zip(frames, frames[1:])]
    if not diffs:
        return 0
    high = sorted(diffs)[int(0.9 * (len(diffs) - 1))]
    return sum(1 for d in diffs if d < max(0.02, 0.2 * high))


def lanes():
    """同时烘几段：处理器核数的一半，最多 6 段（显卡同时编码的路数也有限）。"""
    return max(1, min(6, (os.cpu_count() or 2) // 2))


def estimate(frames, info):
    """大约要烘几秒（分段并行以后）。"""
    area = max(1, int(info.get('width') or 1920) * int(info.get('height') or 1080))
    per = RATE_1080 * 1920 * 1080 / area
    n = max(1, min(lanes(), frames // 45))
    return frames / per / n


def piece_start(want, margin, src_fps):
    """一段从素材哪一秒开始读：往前多读 margin 给插帧当参考，并且落在素材一帧的边界上（略早一些）。
    落在两帧之间时第一帧会晚一些，后面取帧的时刻表跟着它偏，接缝上会多出或少一帧。"""
    k = math.floor(max(0.0, want - margin) * src_fps + 1e-6)
    return max(0.0, k / src_fps - 1e-4)


def piece_filter(speed, target, lead, interp=True):
    """一段的滤镜：按变速放慢、补帧、去掉开头多读的那点。不减 STARTPTS：-ss 精确定位后第一帧落在定位点稍后，
    减掉它这一段就整体晚出几帧，几段拼起来接缝上跳帧、倒退。interp=False 只给测试核时刻用（不补帧，照样取帧）。"""
    mid = (f'minterpolate=fps={target:g}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1' if interp else f'fps={target:g}')
    return f'setpts=PTS/{speed:.6f},{mid},trim=start={lead:.6f},setpts=PTS-STARTPTS,format=yuv420p'


def kept(only, s0, info):
    """只用素材 only 这一段里的帧，前后缺的拿最靠边的那一帧顶上。放在补帧之前：插出来的画面就掺不进外面那几帧。s0 是这一段从素材第几秒读起。没有要避开的回空的，和以前一样。"""
    if not only:
        return ''
    return f"select='between(t,{only[0] - s0 - 0.0005:.6f},{only[1] - s0 - 0.0005:.6f})',fps={float(info.get('fps') or 30):g}:start_time=0,tpad=stop=-1:stop_mode=clone,"


def measured(src, a, b):
    """素材这几秒里每一帧的时刻，从文件开头数，和 -ss 一样。画面停住的，停着的那一帧也在里面。读不出回空的。"""
    ask = lambda *x: json.loads(subprocess.run(['ffprobe', '-v', 'error', '-of', 'json', *x, str(src)], capture_output=True, timeout=60, stdin=subprocess.DEVNULL, creationflags=HIDE).stdout.decode('utf-8', 'replace') or '{}')   # noqa: E731
    got = set()   # 每一遍读到的都留着。止点一定写上：空着的话，ffprobe 有的时候随便在哪里就停了，也不报错
    try:
        film = ask('-show_entries', 'format=start_time,duration')['format']
        zero, end = float(film.get('start_time') or 0), float(film.get('duration') or 0) or math.inf
        for back in (0, 10, 100, 1000, math.inf):   # 开头那一刻放着的，可能是早就停在那里的一帧。停完以后的头一帧常常是完整帧，它的解码时间写在停住以前，跳过来就从它读起，前面的一帧都没有：再往前找
            low, high, whole = max(0.0, a - back), b if not back else a, False
            for far in (0.5, 8, 60, 500, 4000):
                rows = ask('-select_streams', 'v:0', '-show_entries', 'packet=pts_time,dts_time', '-read_intervals', (f'{low + zero:.3f}' if low > 0 else '') + '%' + ('999999' if whole else f'{high + far + zero:.3f}')).get('packets') or []
                got |= {round(float(p['pts_time']) - zero, 6) for p in rows if p.get('pts_time') not in (None, 'N/A')}
                done = [float(p['dts_time']) - zero for p in rows if p.get('dts_time') not in (None, 'N/A')]
                if whole or done and max(done) >= high or rows and not done:
                    break
                whole = end <= high + far
            if low <= 0 or not got or min(got) <= a:
                break
        got = sorted(t for t in got if t <= b)   # 晚过止点的那一点没读全，不要
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        pass
    return sorted(got)


def frames_in(src, a, b, fps):
    """同上，读不出就当帧是匀的。"""
    return measured(src, a, b) or [k / fps for k in range(math.floor(max(0.0, a) * fps), math.ceil(b * fps) + 1)]


def usable(work, c, src, info):
    """两头各多烘几秒给转场用，补帧自己还要往外多看一两帧。那里有别的码、手上这份没带着的，那几帧一帧都不用。
    回 (前面多烘几秒, 后面多烘几秒, 素材里只用哪一段的帧（没有要避开的是 None）, [(哪一头, 哪几件码)])，前两个是成片里的秒。素材不够长的少烘。"""
    from . import unmasked
    speed, inn, dur, long = float(c.get('speed', 1) or 1), float(c.get('in', 0) or 0), float(c['duration']), float(info.get('duration') or 0)
    before, after = (min(HANDLE, inn / speed), min(HANDLE, max(0.0, (long - inn - dur * speed) / speed))) if long else (0.0, 0.0)
    step, end = 1 / float(info.get('fps') or 30), inn + dur * speed
    bare = lambda a, b: list(unmasked.dressed(work, c['media'], max(0.0, a), b - max(0.0, a))[2])   # noqa: E731
    lo, hi, tight = 0.0, 1e6, []
    for where, a, b in (('前面', inn - before * speed - 3 * step, inn + 0.6 * step), ('后面', end - 0.6 * step, end + after * speed + 3 * step + 0.1)):
        if not bare(a, b + step):
            continue
        times = frames_in(src, a - 1, b + 2, 1 / step)
        rows = [(t, min([x for x in times if x > t] or [t + step])) for t in times]
        rows = [(t, n) for t, n in rows if t < b and (n > a if where == '前面' else t >= a)]
        for t, n in (reversed(rows) if where == '前面' else rows):   # 从片段往外一帧一帧看，碰到带不上的就到这里为止
            if names := bare(t, min(n, t + step) - 0.001):
                far = n <= inn - before * speed + 1e-6 if where == '前面' else t >= end + after * speed - 1e-6   # 在多烘的那半秒外面：不读它就行，半秒照烘
                if where == '前面':
                    lo, before = n, before if far else 0.0
                else:
                    hi, after = t, after if far else 0.0
                tight += [] if far else [(where, names)]
                break
    return before, after, (lo, hi) if lo or hi < 1e6 else None, tight


def start(cmd):
    return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, creationflags=HIDE)


def died_midway(name, code, said):
    """显卡编码是开始编了以后自己断的：和后期工具包 postkit/media.py 的 broke 同一套，再去掉一开始就没开成的（这台电脑没有这种显卡编码）。"""
    if not code or re.search(r'No space left|ENOSPC|Permission denied|Access is denied|Read-only file system|Error while opening encoder|No capable devices|MFX session|Cannot load|not found|Unknown encoder', said, re.I):
        return False
    if re.search(r'video encoding failed|Error (?:submitting (?:a )?(?:video )?frame to the encoder|encoding a frame)|EncodePicture', said, re.I):
        return True
    if re.search(r'Error (?:writing|muxing|closing file|opening (?:input|output))|filter|before EOF|Error (?:while )?decoding|Invalid NAL|moov atom|not divisible', said, re.I):
        return False
    return bool(re.search(r'\[(?:vost#\S*/)?' + re.escape(name) + r' @ [^\n]*(?:error|fail|invalid)', said, re.I)) or (not said.strip() and ((0xC0000000 <= code < 0xD0000000 and code not in (0xC000013A, 0xC0000142)) or code in (-4, -6, -7, -8, -11)))


def encoders(allow_cpu):
    return list(ENCODERS) + ([CPU] if allow_cpu else [])


def bake(work, c, src, out, target, info, allow_cpu, run):
    """c 是要烘的那一截（已按两头的余量放宽了入点和长度）。c['only'] 是素材里只许用哪一段的帧（usable 给的），没有就都用。"""
    """烘一份补好帧的新素材：按帧数切成几段并行烘（minterpolate 只用一个核，慢），每段多读前后两帧给插帧当参考，
    最后不重编码拼起来，声音按片段的变调设置单独做好一起封进去。回 (用的编码器, 秒, 实际存放位置)。"""
    speed = float(c.get('speed', 1) or 1)
    inn = float(c.get('in', 0) or 0)
    dur = float(c['duration'])
    total = max(1, int(round(dur * target)))
    n = max(1, min(lanes(), total // 45))
    cut_at = [round(total * i / n) for i in range(n + 1)]
    margin = 2.0 / float(info.get('fps') or 30)
    parts = Path(work) / '.creator' / 'scratch' / '补帧' / uuid.uuid4().hex   # 每件活自己一个文件夹：两位成员同时补同一段不互删
    parts.mkdir(parents=True)
    tmp = parts / 'out.mp4'
    began = time.monotonic()
    why, said, dead = [], '', []
    try:
        sound = []
        if info.get('has_audio'):
            seek, cut = hear_from(src, inn, dur * speed + 0.2)
            done = run(['ffmpeg', '-v', 'error', '-y', '-nostdin', '-dts_delta_threshold', '1000000', *seek, '-i', str(src), '-map', '0:a:0',
                        '-af', f'{cut},asetpts=PTS-STARTPTS,{speed_audio(c, speed)},atrim=duration={dur:.6f}', '-c:a', 'aac', '-b:a', '192k', str(parts / 'a.m4a')],
                       capture_output=True, timeout=WAIT, stdin=subprocess.DEVNULL, creationflags=HIDE)
            if done.returncode or not (parts / 'a.m4a').is_file():   # 素材有声音而声音没做成：不换成一段没声音的
                tail = (done.stderr or b'').decode('utf-8', 'replace').strip().splitlines()[-1:] or ['']
                raise Bad(f'{c["id"]} 的声音没做成，补帧没换（换了这一段就没声音了）。' + (f'ffmpeg 最后一句：{tail[0][:160]}。' if tail[0] else ''))
            sound = ['-i', str(parts / 'a.m4a')]
        left = encoders(allow_cpu)
        while left:
            name, opts = left.pop(0)
            procs = []
            for i in range(n):
                f0, f1 = cut_at[i], cut_at[i + 1]
                want = inn + f0 / target * speed
                s0 = piece_start(want, margin, float(info.get('fps') or 30))
                lead = (want - s0) / speed
                vf = kept(c.get('only'), s0, info) + piece_filter(speed, target, lead)
                piece = parts / f'{i:02d}.mp4'
                long = (f1 - f0) / target * speed + 2 * margin + 0.1
                seek, begin = see_from(src, s0, long, 6)
                procs.append((piece, start(['ffmpeg', '-v', 'error', '-y', '-nostdin', '-dts_delta_threshold', '1000000', *seek, *([] if begin else ['-t', f'{long:.6f}']),
                                            '-i', str(src), '-map', '0:v:0', '-vf', begin + vf, '-frames:v', str(f1 - f0), '-r', f'{target:g}',
                                            '-c:v', name, *opts, str(piece)])))
            bad, died = None, False
            for piece, proc in procs:
                try:
                    _, err = proc.communicate(timeout=max(5.0, WAIT - (time.monotonic() - began)))
                except subprocess.TimeoutExpired:
                    for _, q in procs:
                        q.kill()
                        q.communicate()
                    raise Bad(f'补帧烘了 {time.monotonic() - began:.0f} 秒还没完，停下了，片段没换。先 cut split 切短一点再分段补。')
                if proc.returncode or not piece.is_file():
                    said = (err or b'').decode('utf-8', 'replace')
                    bad, died = said.strip().splitlines()[-1:] or [''], died or died_midway(name, proc.returncode, said)
            if bad is None:
                (parts / 'list.txt').write_text(''.join(f"file '{p.name}'\n" for p, _ in procs), encoding='utf-8')
                done = run(['ffmpeg', '-v', 'error', '-y', '-nostdin', '-f', 'concat', '-safe', '0', '-i', str(parts / 'list.txt'), *sound,
                            '-map', '0:v:0', *(['-map', '1:a:0'] if sound else []), '-c', 'copy', '-movflags', '+faststart', str(tmp)],
                           capture_output=True, timeout=max(5.0, WAIT - (time.monotonic() - began)), stdin=subprocess.DEVNULL, creationflags=HIDE)
                if done.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                    from . import ops
                    got = float((ops.probe(tmp) or {}).get('duration') or 0)
                    if got < dur - 1.5 / target:   # 素材余量不够、烘短了：换上去片段尾巴会定格
                        raise Bad(f'{c["id"]} 烘出来只有 {got:.2f} 秒，比要的 {dur:.2f} 秒短，片段没换。素材在这段之后不够长，把片段缩短一点再补。')
                    out.parent.mkdir(parents=True, exist_ok=True)
                    actual = publish(tmp, out)
                    broken = '、'.join(dead)
                    return (f'{name}，分 {n} 段同时烘' + (f'。编到一半 {broken} 自己出错断了，软件自动换成{"处理器编码" if name == CPU[0] else f" {name} "}从头做的' if broken else '')), time.monotonic() - began, actual
                bad = (done.stderr or b'').decode('utf-8', 'replace').strip().splitlines()[-1:] or ['']
            why.append(name)
            said = bad[0][:160]
            if died:
                dead.append(name)
            if dead and not allow_cpu and not left:   # 显卡编码是编到一半自己断的，不是这台电脑没有：最后用处理器从头做完，不用再来问
                allow_cpu, left = True, [CPU]
            for p in parts.glob('[0-9]*.mp4'):
                p.unlink(missing_ok=True)
    finally:
        shutil.rmtree(parts, ignore_errors=True)
    if not allow_cpu:
        raise Bad(f'这台电脑的显卡编码（{"、".join(why)}）都没烘成，补帧没做（不用处理器编码，太慢）。'
                  + (f'ffmpeg 最后一句：{said}。' if said else '') + '独显被关了就开回来再试；确实要用处理器慢慢烘，加 --cpu。')
    raise Bad('补帧的编码没成（显卡和处理器都试过了）。' + (f'ffmpeg 最后一句：{said}。' if said else '') + '素材可能坏了，换一段试试。')


def way(src):
    """换过读法的素材，副本的名字里多记一笔，以前补好的那份不再认。ts、mpg 的 |gap：以前中间断过十几秒的，后面的画面被 ffmpeg 往前接了（见 shell/cut/export.cjs 的 GAP）。"""
    return ('|从完整帧读' if loose(src) or is_flv(src) else '') + ('|gap' if loose(src) else '')


def cmd_smooth(work, me, argv, run=None):
    from . import ops, unmasked, masked
    from .follow_cmds import picture_ids
    run = run or subprocess.run
    p = ops.parser('smooth')
    p.add_argument('ids', nargs='*')
    p.add_argument('--fps', default='')
    p.add_argument('--cpu', action='store_true')
    a = p.parse_args(argv)
    if not a.ids:
        raise Bad(f'写要补帧的片段编号（或画面轨编号）。写法：{USAGE}。例：{EXAMPLE}')
    fps_want = None
    if a.fps:
        try:
            fps_want = float(a.fps)
        except ValueError:
            fps_want = 0
        if not 10 <= fps_want <= 120:
            raise Bad('--fps 写 10 到 120：补到每秒几帧。不写就照画布帧率。')
    if not shutil.which('ffmpeg'):
        raise Bad('没找到 ffmpeg，补不了帧。')
    name, rel, path = ops.episode(work, a.episode)
    doc = ops.load_doc(path, rel)
    track_given = any(not x.startswith('c_') for x in a.ids)
    ids = picture_ids(doc, a.ids, ops)
    todo, skipped = [], []
    for cid in ids:
        t, c = ops.clip_of(doc, cid)
        why = None
        if t.get('kind') != 'video' or not c.get('media') or c.get('solid') or c.get('adjust'):
            why = '不是有素材的画面片段'
        elif ((ops.known(doc, c['media']) or {}).get('kind') or ops.media_kind(c['media'])) == 'image':
            why = '是图片，没有帧可补'
        elif c.get('freeze'):
            why = '是定格，没有帧可补'
        elif c.get('reverse'):
            why = '是倒放的（先补帧再倒放：cut set 集名 片段 reverse=false，补完再设回 true）'
        elif t.get('locked'):
            why = f'所在的 {ops.label(t)} {ops.lock_words(t)}'
        if why:
            if not track_given:
                raise Bad(f'{cid} {why}。')
            skipped.append(f'{cid} {why}')
            continue
        bare, long = [], float(c['duration']) * float(c.get('speed', 1) or 1)
        long -= min(ops.FRAME_PAD + 0.0005, long / 2)   # 入点存的时候往后垫过一点，长度也取过整：正好收在码开始那一帧上的片段，不能因为多出这一点就停。那一帧本身由 usable 挡着，烘的时候不用它
        media, inn, masks = masked.safe(work, c['media'], float(c.get('in', 0) or 0), long, '补帧', Bad, bare)   # 前面打过码的，拿带着码的那份去烘
        c = dict(c, media=media, was=(c['media'], float(c.get('in', 0) or 0)), bare=bare, masks=masks, **{'in': inn})
        src = ops.project_entry(work, c['media'])
        info = ops.probe(src) or {}
        if not info.get('fps'):
            raise Bad(f'{cid} 的素材 {c["media"]} 读不出帧率。')
        c['use'] = usable(work, c, src, info)
        try:
            target, distinct, frames = plan_clip(doc, c, fps_want, info)
        except Bad as e:
            if not track_given:
                raise
            skipped.append(str(e).split('：')[0])
            continue
        if frames > MOST:
            raise Bad(f'{cid} 补完有 {frames} 帧，一次最多 {MOST} 帧（每秒 {target:g} 帧就是 {MOST / target:g} 秒）。先 cut split 切成几段再分别补。')
        guess = estimate(frames, info)
        if guess > BUDGET:
            pieces = math.ceil(guess / BUDGET)
            raise Bad(f'{cid} 补完有 {frames} 帧，这台电脑预计要烘 {guess:.0f} 秒，超过一条命令能等的 {BUDGET} 秒。'
                      f'先 cut split 切成 {pieces} 段（每段不超过 {float(c["duration"]) / pieces:.1f} 秒），再一段一段 cut smooth。')
        todo.append((c, src, info, target, distinct, frames))
    total_guess = sum(estimate(x[5], x[2]) for x in todo)
    if len(todo) > 1 and total_guess > BUDGET:   # 整条轨一起补：几段加起来也不能超过一条命令能等的
        raise Bad(f'这 {len(todo)} 段一起补预计要烘 {total_guess:.0f} 秒，超过一条命令能等的 {BUDGET} 秒。一段一段补：'
                  + '；'.join(f'cut smooth {name} {x[0]["id"]}' for x in todo[:6]) + '。')
    if not todo:
        raise Bad('没有需要补帧的段：' + '；'.join(skipped[:6]) + '。')
    lines, changes = [], []
    folder = ops.project_entry(work, '素材/补帧')
    folder.mkdir(parents=True, exist_ok=True)
    for c, src, info, target, distinct, frames in todo:
        speed = float(c.get('speed', 1) or 1)
        inn = float(c.get('in', 0) or 0)
        dur = float(c['duration'])
        before, after_room, only, tight = c['use']   # 两头各多烘一点给转场
        span = dict(c, duration=dur + before + after_room, only=only, **{'in': inn - before * speed})
        st = src.stat()
        finger = hashlib.sha256(f'{c["media"]}|{st.st_size}|{st.st_mtime_ns}|{inn:.6f}|{dur:.6f}|{speed:.6f}|{target:g}|{c.get("keep_pitch") is not False}|{before:.4f}|{after_room:.4f}{way(src)}{only or ""}'.encode('utf-8')).hexdigest()[:10]
        stem = f'{Path(c["media"]).stem[:40]}_x{speed:g}_{target:g}帧_{finger}'   # 名字带素材路径、大小、改动时间和这一截的指纹：同名素材、换过的素材不串
        out = folder / f'{stem}.mp4'
        out_rel = f'素材/补帧/{stem}.mp4'
        reused = out.is_file() and (ops.probe(out) or {}).get('duration', 0) >= dur + before + after_room - 1.5 / target
        if reused:
            enc, took = '已有，没重烘', 0.0
        else:
            enc, took, out = bake(work, span, src, out, target, info, a.cpu, run)
            out_rel = f'素材/补帧/{out.name}'
        small = 'scale=96:54,format=gray'
        long = float(c['duration']) * speed + 0.2
        seek, begin = see_from(src, inn, long, 6)
        naive = gray_frames(['ffmpeg', '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', *seek, *([] if begin else ['-t', f'{long:.6f}']), '-i', str(src),
                             '-vf', f'{begin}setpts=(PTS-STARTPTS)/{speed:.6f},fps={target:g},trim=duration={float(c["duration"]):.6f},{small}',
                             '-f', 'rawvideo', '-'], run)
        after = gray_frames(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(out), '-vf', f'trim=start={before:.6f}:duration={dur:.6f},{small}', '-f', 'rawvideo', '-'], run)
        before_rep, after_rep = repeats(naive), repeats(after)
        try:
            unmasked.note_from(work, out_rel, [dict(file=c['media'], at=0, long=dur + before + after_room, speed=speed, **{'from': inn - before * speed})], '补帧')
        except OSError:
            lines.insert(0, f'{out_rel} 已补好帧。这份带没带码的记录没写下来，之后软件认不出它。请核对画面后再用。')
        if c['bare']:
            lines.insert(0, f'先看这个：{c["id"]} {" ".join(c["bare"])}')
        elif c['masks']:
            lines.append(f'{c["id"]} 这几秒做过 {"、".join(c["masks"])}，补帧用的是带着它的那份，遮住的地方还遮着。')
        for where, names in tight:
            lines.append(f'{c["id"]} {where}紧挨着的画面做过 {"、".join(names)}，这一份里没有，会露出来，所以那边的画面一帧都没用，{where}也没有多烘给转场用的那一点。边上缺的一两帧是重复旁边那一张。')
        new_info = ops.probe(out) or dict(kind='video', width=info.get('width'), height=info.get('height'), duration=float(c['duration']), has_audio=info.get('has_audio'))
        made = max(0, len(after) - int(round(float(c['duration']) * distinct)))
        changes.append((c['id'], dict(media=out_rel, inn=before, speed=1.0), dict(media=c['was'][0], inn=c['was'][1], speed=speed, dur=dur, keep_pitch=c.get('keep_pitch') is not False, reverse=bool(c.get('reverse')), freeze=bool(c.get('freeze'))), new_info))
        lines.append(f'{c["id"]}：原来 {c["media"]} 第 {inn:g} 秒起、{speed:g} 倍速，成片里每秒只有 {distinct:g} 张不同的画面；'
                     f'补到每秒 {target:g} 帧后这一段 {len(after)} 帧（实测），其中新合成约 {made} 帧。'
                     f'和上一帧一样的重复帧：补前 {before_rep}/{len(naive)}，补后 {after_rep}/{len(after)}。'
                     f'新素材 {out_rel}（{enc}' + (f'，烘了 {took:.0f} 秒' if took else '') + '）'
                     + (f'，前面多烘 {before:.2f} 秒、后面多烘 {after_room:.2f} 秒给转场用' if before or after_room else '，两头没有余量，这段要加转场时转场里会停在首尾帧') + '。')

    def plan(d):
        touched = []
        for cid, new, old, _ in changes:
            t2, c2 = ops.clip_of(d, cid)
            if (c2.get('media') != old['media'] or abs(float(c2.get('in', 0) or 0) - old['inn']) > 1e-6 or abs(float(c2.get('speed', 1) or 1) - old['speed']) > 1e-9
                    or abs(float(c2['duration']) - old['dur']) > 1e-6 or bool(c2.get('reverse')) != old['reverse'] or bool(c2.get('freeze')) != old['freeze']
                    or (c2.get('keep_pitch') is not False) != old['keep_pitch']):
                raise Bad(f'补帧的时候有人改了 {cid}（素材、入点、速度、音调、长度、倒放或定格），这一步没换。补好的素材留在 {new["media"]}，再发一次同样的命令会直接用它。')
            if t2.get('locked'):
                raise Bad(f'补帧的时候 {ops.label(t2)} 被锁了，这一步没换。')
            touched.append(t2['id'])

        def apply(d2):
            for cid, new, _, info in changes:
                _, c2 = ops.clip_of(d2, cid)
                c2['media'], c2['in'], c2['speed'] = new['media'], round(new['inn'], 6), 1
                c2.pop('speed_curve', None)
                c2.pop('shot_source', None)   # 换了素材，原来从哪个镜头来的记录不再对
                ops.remember(d2, new['media'], info)
            return d2
        return dict(what=f'给 {"、".join(x[0] for x in changes)} 补帧', track=touched[0], clip=changes[0][0], tracks=list(dict.fromkeys(touched)), apply=apply,
                    say=lambda d3: '片段已换成补好帧的素材，长度、位置、关键帧不变。' + ops.rev(d3)
                    + f'不要了：cut undo {name}。试看：cut export {name} --draft --from {float(todo[0][0]["start"]):g} --to {float(todo[0][0]["start"]) + float(todo[0][0]["duration"]):g}。')
    said = ops.step(work, me, name, 'smooth', plan, a.why, a.force, near=dict(clip=changes[0][0]))
    return '\n'.join(lines + ([f'没补：{"；".join(skipped[:6])}。'] if skipped else []) + [said])
