"""audiofix：录音预处理和人声、配乐分离。体检、修声道、降噪清理、响度、分离。只用 ffmpeg 和本机已有的库；结果放进 素材/录音处理/，不动原文件。"""
import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
from pathlib import Path

from . import ff, windows
from . import align as alignment
from . import split
from . import ai_models
from . import fxcmd, record
from .ff import Bad

USAGE = ('用法：audiofix check 文件 [--before 原文件] [--target -16]；audiofix channels 文件 [--out 存成.wav]；audiofix clean 文件 [--level off|light|mid|strong] [--highpass 赫兹] [--deess] [--compress] [--target -16] [--out 存成.wav]；'
         'audiofix loudness 文件 [--target -16] [--out 存成.wav]；audiofix split 文件；audiofix align 基准文件 要对齐的文件 [--max 秒]（按声音对齐两段录音，报谁比谁晚几秒、有多大把握）。文件写项目里的相对路径。例如先 audiofix check 素材/口播.wav 看建议，再照建议做。'
         '不写 --out 时做好的放进 素材/录音处理/（同名的另存 _2）；写了 --out 就存成那一个文件，比如 .creator/scratch/口播_清理.wav（中间文件）或 导出/口播_成品_v1.wav（交给用户的）。'
         'clean 的 --level off 不降噪，默认也不做高通，仍可指定 --highpass 或 --compress。clean 加 --target 一条命令做完清理和响度，只留一个文件。'
         + fxcmd.HOW + record.HOW)
LIMITS = dict(channels=1800, clean=900, loudness=900, split=90)   # 前台最多做这么多秒的声音，更长的交给后台（later）
PREP_BUDGET = 75   # 前台等软件准备分离模型最多这么多秒
LEVELS = dict(off=('关闭', 0, 0), light=('轻', 80, 6), mid=('中', 90, 12), strong=('强', 100, 22))   # 档名、高通频率、afftdn 降噪量（dB）
DEESS = 'deesser=i=0.4:m=0.5:f=0.5'
COMPRESS = 'acompressor=threshold=-24dB:ratio=2.5:attack=15:release=200:makeup=2'
SIDE_GAP = 24        # 两边电平差超过这么多 dB，算只有一边有声
HONEST_SPLIT = '伴奏和人声都是模型估计出来的，不是原始分轨：可能有音乐残留，也可能吃掉一点笑声、喊叫和音效。需要核对音质时，由小薇申请听写帮手，用户本人在听音卡上点「只发这一次」后，才由听写帮手听那一段，成员自己不能听。没请帮手听过就说清音质还没核实。'
CH_NAME = ('左', '右')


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
    def error(self, message):
        raise Bad(f'参数写法不对：{plain(message)}。{USAGE}')


def parser():
    p = Parser(prog='audiofix', add_help=False)
    sub = p.add_subparsers(dest='cmd', required=True, parser_class=Parser)
    for name in ('check', 'channels', 'clean', 'loudness', 'split', 'align'):
        s = sub.add_parser(name, add_help=False)
        s.add_argument('file')
        s.add_argument('--ep', default='集名')
        if name == 'align':
            s.add_argument('other')
            s.add_argument('--max', type=float, default=alignment.MAX_SHIFT)
        if name == 'check':
            s.add_argument('--target', type=float)
            s.add_argument('--before')
        if name == 'channels':
            s.add_argument('--mode', choices=('auto', 'left', 'right', 'invert-right', 'invert-left'), default='auto')
        if name == 'clean':
            s.add_argument('--level', choices=tuple(LEVELS), default='light')
            s.add_argument('--deess', action='store_true')
            s.add_argument('--compress', action='store_true')
            s.add_argument('--target', type=float, default=None)
            s.add_argument('--highpass', default='')   # 高通频率：用户说了多少赫兹就写多少（70、70Hz），不写照档位，写 0 不做高通
        if name == 'loudness':
            s.add_argument('--target', type=float, default=None)   # 不写：照预设、记忆定的（agreed_target），都没有是 -16
        if name in ('channels', 'clean', 'loudness'):
            s.add_argument('--out', default='')
    for name in ('beauty', 'voice', 'effect'):   # 人声美化、变声、声音效果
        s = sub.add_parser(name, add_help=False)
        s.add_argument('file')
        if name != 'beauty':
            s.add_argument('name', nargs='?', default='')
        s.add_argument('--ep', default='集名')
        s.add_argument('--clip', default='')
        s.add_argument('--out', default='')
        if name == 'beauty':
            s.add_argument('--level', choices=('light', 'mid', 'strong'), default='mid')
            s.add_argument('--target', type=float, default=None)
    s = sub.add_parser('record', add_help=False)   # 对着麦克风录旁白
    s.add_argument('--list', action='store_true')
    s.add_argument('--seconds', type=float, default=90)
    s.add_argument('--stop-after', dest='stop_after', type=float, default=3)
    s.add_argument('--wait', type=float, default=15)
    s.add_argument('--name', default='旁白')
    s.add_argument('--device', default='')
    s.add_argument('--ep', default='集名')
    return p


def f1(x):
    return '无' if x is None else f'{x:.1f}'


def suggested(ctx, cmd, rel, *opts):
    if ctx.get('resume'):
        return ctx['resume']('audiofix', cmd, *opts, '--', rel, files=[rel])
    return ' '.join(('audiofix', cmd, '录音文件' if ctx.get('later') else rel, *opts))


def later_hint(ctx, rel, seconds, limit):
    return (f'{rel} 有 {seconds / 60:.1f} 分钟，这条命令一次调用要在两分钟内返回，前台只做 {limit / 60:g} 分钟以内的。在后台做（不设期限，做完回话里有结果）：\n'
            + ctx['to_background']())


def add_line(ep, rel, seconds, why, ctx):
    if ctx.get('resume') or ctx.get('later'):
        if ctx.get('later') or ep == '集名':
            return f'把这份录音放进时间线时，用 cut add 指定集名和文件，时长 {seconds:.2f} 秒。'
        return '放进时间线：' + ctx['resume']('cut', 'add', ep, rel, '--dur', f'{seconds:.2f}', '--why', why, files=[rel])
    quote = ctx.get('quote_path', str)
    return f'放进时间线：cut add {quote(ep)} {quote(rel)} --dur {seconds:.2f} --why "{why}"'


LEDGER = '.creator/scratch/audiofix/来源.jsonl'   # 处理出来的每份记一行：由哪份来、两份各多长；cut words 读它（plugins/cut/ops.py LEDGER）


def print_of(path):
    """文件内容的指纹：大小加头尾各 1 MB 的 sha1。复制到别处的同一份认得出来。cut words 用同一个算法（plugins/cut/ops.py print_of）。"""
    size = Path(path).stat().st_size
    h = hashlib.sha1(str(size).encode())
    with open(path, 'rb') as f:
        h.update(f.read(1 << 20))
        if size > 2 << 20:
            f.seek(-(1 << 20), 2)
            h.update(f.read())
    return h.hexdigest()


def _full_print(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024**2), b''):
            h.update(block)
    return h.hexdigest()


def remember(work, out, out_rel, src_rel, src_seconds, high=None, target=None):
    """记一笔：out_rel 是由 src_rel 处理来的。cut words 找不到一份录音的转写时，
    照这笔认出它由哪份来、一样长，就用那份的逐词时间，不用再转写一遍。
    按内容指纹记，复制进 时间线/处理过的素材/ 的也认得。记不下不影响这次处理。"""
    try:
        row = dict(out=out_rel, src=src_rel, print=print_of(out), src_s=round(float(src_seconds), 3), out_s=round(float(ff.probe(out)['seconds']), 3))
        row.update(highpass=high, target=target)
        _, source = ff.inside(work, src_rel)
        row['source_print'] = print_of(source)
        row.update(output_sha256=_full_print(out), source_sha256=_full_print(source))
        folder = ff.own_folder(work, LEDGER.rsplit('/', 1)[0])
        ledger = folder / LEDGER.rsplit('/', 1)[1]
        if ledger.is_symlink() or ledger.exists() and ledger.stat().st_nlink != 1:
            return
        with ledger.open('a', encoding='utf-8') as f:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
    except (OSError, ValueError, KeyError, TypeError, Bad):
        pass


def timeout_of(ctx):
    return None if ctx.get('later') else ff.WAIT


def encode(src, dest, chain, timeout, extra=()):
    """src 过滤镜链 chain，出 48 kHz 24 位 wav。失败不留半截文件。"""
    cmd = [ff.find_tool('ffmpeg'), '-v', 'error', '-nostdin', '-y', '-dts_delta_threshold', '1000000', '-i', str(src), '-map', '0:a:0', '-vn', *extra]
    chain = (ff.fill(src) + chain).rstrip(',')
    cmd += (['-af', chain] if chain else []) + ['-ar', '48000', '-c:a', 'pcm_s24le', str(dest)]
    done = ff.call(cmd, timeout)
    if done.returncode != 0:
        Path(dest).unlink(missing_ok=True)
        raise Bad(f'ffmpeg 处理失败：{ff.tail(done.stderr)}。确认文件没坏，或换一种格式再试。')


# ---------- check ----------

def sides(m):
    """声道问题：(只有一边有声的那边的名字或 None, 是否反相)。"""
    if m['channels'] < 2:
        return None, False
    gap = m['rms'][0] - m['rms'][1]
    if abs(gap) >= SIDE_GAP:
        return (CH_NAME[1] if gap > 0 else CH_NAME[0]), False
    return None, m['corr'] < -0.5


def processing(work, path):
    """只采信与当前文件指纹相符的处理记录。高通设置无法从音频反推。"""
    try:
        _, ledger = ff.inside(work, LEDGER)
        stamp = print_of(path)
        result = {}
        with ledger.open(encoding='utf-8') as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get('print') == stamp:
                    result = row
        return result
    except (Bad, OSError, UnicodeError):
        return {}


def acceptance(loud, target, high, reason=''):
    value, peak = loud.get('lufs'), loud.get('true_peak')
    if value is None or not math.isfinite(value) or value <= -70:
        value = None
        reason = reason or '静音、太轻或不足 0.4 秒，量不出响度'
    if peak is None or not math.isfinite(peak):
        peak = None
        reason = reason or '没有真峰值读数'
    verdict = ('未核（' + reason + '）' if reason else
               '达标' if abs(value - target) <= 0.500001 and peak <= -1 else '不达标')
    hp = '未核（缺处理记录）'
    if type(high) in (int, float) and (high == 0 or 20 <= high <= 300):
        hp = f'{high:g} Hz' if high else '0 Hz（关闭）'
    return (f'响度 {f1(value) + " LUFS" if value is not None else "未核"}，目标 {target:g} LUFS，{verdict}。'
            f'真峰值 {f1(peak) + " dBTP" if peak is not None else "未核"}，高通 {hp}。'), verdict


def receipt(loud, target, high, reason=''):
    return acceptance(loud, target, high, reason)[0]


def segment_report(work, a, record, path, seconds, extent, timeout, ctx):
    original = a.before if a.before is not None else record.get('src')
    prior, prior_seconds, notes = None, 0, []
    if original is not None:
        prior = {}
        try:
            rel, source = ff.inside(work, original)
            if a.before is None and record.get('source_print') != print_of(source):
                raise Bad('缺少原文件指纹或原文件已经更换。')
            info = ff.probe(source)
            prior_seconds = info['seconds']
            actual = ff.measure(source, info['rate'], info['channels'])['seconds']
            prior = windows.scan(source, actual, timeout)
            notes.append(f'处理前用 {rel}，两份从各自开头对齐。')
            if abs(actual - seconds) > .001:
                notes.append(f'两份实测时长不同（{actual:.3f} 和 {seconds:.3f} 秒），尾段不足时差值未核。')
            prior_seconds = max(actual, prior_seconds)
        except (Bad, OSError) as e:
            notes.append(f'处理前未核。{scrub(e, work)} 请指定原文件重试，用 audiofix check 的 --before 指定原录音。')
    try:
        current = windows.scan(path, seconds, timeout)
    except Bad as e:
        current = {}
        notes.append(f'处理后分段未核。{scrub(e, work)}')
    return notes + windows.table(current, max(seconds, extent), prior, prior_seconds)


PRESET_CHOSEN = ('.creator', '预设.json')   # preset start 算好的这次参数（plugins/preset），已经算上用户记下的偏好和这件活里说的
MEMORY_ENV = 'CREATOR_PRESET_MEMORY'         # 用户记下的偏好，记忆功能给的 JSON：{"全部": {"整片响度": -14}}


def agreed_target(work, ctx=None):
    """没写 --target 时目标响度照谁：这个项目的预设算好的，再是用户记下的偏好。回 (数, 照谁)，都没有回 (None, '')。
    体检、清理、调响度不写 --target 时都先照它，免得回话里的「目标」「建议」把成员带到预设、记忆以外的数上。"""
    if ctx and ctx.get('sound_target'):
        return ctx['sound_target'](work, ctx.get('job'))
    def ok(value):
        return type(value) in (int, float) and -30 <= value <= -5
    try:
        chosen = json.loads(Path(work).joinpath(*PRESET_CHOSEN).read_text(encoding='utf-8'))
        value = chosen.get('values', {}).get('loudness_lufs')
        if chosen.get('project_wide') and ok(value):
            return float(value), '这个项目的预设'
    except (OSError, ValueError, AttributeError):
        pass
    where = os.environ.get(MEMORY_ENV)
    if where:
        try:
            whole = json.loads(Path(where).read_text(encoding='utf-8')).get('全部') or {}
            value = whole.get('整片响度', whole.get('loudness_lufs'))
            if ok(value):
                return float(value), '用户记下的偏好'
        except (OSError, ValueError, AttributeError):
            pass
    return None, ''


def check(a, work, ctx):
    issues = []
    if a.target is not None and not -30 <= a.target <= -5:
        issues.append(f'--target 写了 {a.target}，范围是 -30 到 -5 LUFS。')
    try:
        rel, path = ff.inside(work, a.file)
    except Bad as error:
        issues.append(str(error))
    if issues:
        if a.before is not None:
            try:
                ff.inside(work, a.before)
            except Bad as error:
                issues.append(str(error))
        raise Bad(''.join(issues) + ' 请用 audiofix check 素材/清理.wav --before 素材/口播.wav --target -16。')
    info = ff.probe(path)
    record = processing(work, path)
    target = record.get('target')
    if type(target) not in (int, float) or not -30 <= target <= -5:
        target = -16
    agreed, where = agreed_target(work, ctx) if a.target is None else (None, '')
    if agreed is not None:   # 预设、记忆定了响度：体检照它判、照它建议，不照处理记录或默认的 -16
        target = agreed
    if a.target is not None:
        target = a.target
    m = ff.measure(path, info['rate'], info['channels'])
    loud = ff.loudness(path, ff.LOOK_SECONDS, timeout_of(ctx))
    partial = info['seconds'] > ff.LOOK_SECONDS or m['seconds'] + .05 < info['seconds'] or not info['seconds']
    summary, verdict = acceptance(loud, target, record.get('highpass'), '只量到部分音频或总时长未知' if partial else '')
    lines = [f'体检 {rel}：时长 {info["seconds"]:.1f} 秒，采样率 {info["rate"]} Hz，{info["channels"]} 个声道' + ('，带画面。' if info['video'] else '。')]
    if where:
        lines.append(f'目标响度 {target:g} LUFS 照{where}。')
    if partial:
        lines.append(f'只量到前 {m["seconds"]:.3f} 秒。')
    todo, notes = [], []
    quiet, flipped = sides(m)
    if info['channels'] > 2:
        lines.append(f'声道：{info["channels"]} 个，只量了混成立体声以后的样子。')
    elif m['channels'] == 1:
        lines.append(f'声道：单声道，平均电平 {f1(m["rms"][0])} dBFS。')
    else:
        lines.append(f'声道：左 {f1(m["rms"][0])} dBFS，右 {f1(m["rms"][1])} dBFS（平均电平），两边相关系数 {m["corr"]:.2f}。')
        if quiet:
            lines.append(f'只有一边有声：{quiet}声道几乎没有声音（比另一边低 {abs(m["rms"][0] - m["rms"][1]):.0f} dB）。')
            todo.append(f'{suggested(ctx, "channels", rel)}（把有声的一边摊成两边一样）')
        elif flipped:
            lines.append('两边反相：左右相关系数是负的，混成单声道会互相抵消、声音变空。')
            todo.append(f'{suggested(ctx, "channels", rel)}（把一边反过来）')
        elif m['corr'] > 0.95:
            lines.append('两边几乎一样（相当于单声道复制），没问题。')
        else:
            lines.append('两边都有声，也不反相，没问题。')
    if m['floor'] is None:
        lines.append('底噪：没有足够的段落可估，这段可能太短或几乎全是静音。')
    else:
        lines.append(f'底噪：约 {f1(m["floor"])} dBFS（最安静的一成），说话时约 {f1(m["speech"])} dBFS，差 {m["speech"] - m["floor"]:.0f} dB。'
                     '这是按最安静的段落估的，全程没有停顿的录音会估高。')
        if m['floor'] > -45:
            todo.append(f'{suggested(ctx, "clean", rel, "--level", "mid")}（底噪偏大）')
        elif m['floor'] > -55:
            todo.append(f'{suggested(ctx, "clean", rel)}（底噪有一点，轻档就够）')
    if m['silent_share'] > 0.05:
        lines.append(f'有 {m["silent_share"] * 100:.0f}% 的时间是数字静音（完全没有信号），像是被硬切掉或降噪闸门关掉的。')
    lines.append(f'响度范围 {f1(loud["lra"])} LU。')
    if verdict == '不达标' and record.get('target') == target and (loud['lufs'] or 0) < target and (loud['true_peak'] or 0) <= -1:
        notes.append(f'这份已经调过响度，离 {target:g} LUFS 差的是响的地方顶住了，再调一遍也到不了，不用再调。把差多少照实告诉用户。')
    elif verdict == '不达标':
        todo.append(f'{suggested(ctx, "loudness", rel, "--target", f"{target:g}")}（目标上下 0.5 LU，真峰值不超过 -1 dBTP）')
    if m['clips']:
        lines.append(f'削波：有 {m["clips"]} 处连续满幅的采样，已经削掉的波形修不回来。请用户重录，或找没削波的原录音；降噪和响度都救不了它。')
    else:
        lines.append('削波：没有。')
    dc = max(abs(v) for v in m['dc'])
    if dc > 0.002:
        lines.append(f'直流偏移：有，约占满幅的 {dc * 100:.2f}%。clean 里的高通会把它去掉。')
        if m['floor'] is None or m['floor'] <= -55:
            todo.append(f'{suggested(ctx, "clean", rel)}（去直流偏移）')
    else:
        lines.append('直流偏移：没有。')
    if info['rate'] != 48000:
        notes.append(f'采样率是 {info["rate"]} Hz，下面几条命令出的文件都是 48 kHz。')
    if verdict.startswith('未核'):
        notes.append('请确认音轨有声且完整，长文件可分段检查。')
    if todo:
        lines.append('建议：' + '；'.join(todo) + '。几条都要做时按 channels、clean、loudness 的顺序，后一条用前一条出的文件。')
    elif verdict == '达标':
        lines.append('建议：整体响度无需调整。')
    lines.extend(segment_report(work, a, record, path, m['seconds'], info['seconds'], timeout_of(ctx), ctx))
    return '\n'.join([summary] + lines + notes), 0


# ---------- channels ----------

def channels(a, work, ctx):
    rel, path = ff.inside(work, a.file)
    info = ff.probe(path)
    if info['seconds'] > LIMITS['channels'] and not ctx.get('later'):
        return later_hint(ctx, rel, info['seconds'], LIMITS['channels']), 0
    if info['channels'] < 2:
        return f'{rel} 只有一个声道，不存在一边有声一边没声的问题，不用修。要做成两边一样的立体声，用 clean 或 loudness 出的文件放进时间线时软件会自己处理。', 0
    before = ff.measure(path, info['rate'], info['channels'])
    mode = a.mode
    quiet, flipped = sides(before)
    if mode == 'auto':
        if quiet:
            mode, why = ('left' if quiet == CH_NAME[1] else 'right'), f'{quiet}声道几乎没声，把有声的一边摊成两边'
        elif flipped:
            mode, why = 'invert-right', '两边反相，把右边反过来'
        else:
            return f'{rel} 两边都有声，也不反相（相关系数 {before["corr"]:.2f}），声道没有毛病，没有出新文件。真觉得不对可以用 --mode left、right、invert-right、invert-left 手动指定。', 0
    else:
        why = {'left': '把左声道摊成两边', 'right': '把右声道摊成两边', 'invert-right': '把右边反过来', 'invert-left': '把左边反过来'}[mode]
    chain = {'left': 'pan=stereo|c0=c0|c1=c0', 'right': 'pan=stereo|c0=c1|c1=c1',
             'invert-right': 'pan=stereo|c0=c0|c1=-1*c1', 'invert-left': 'pan=stereo|c0=-1*c0|c1=c1'}[mode]
    out_rel, out = ff.out_given(work, a.out, path) if a.out else ff.out_path(work, path.stem, '声道')
    encode(path, out, chain, timeout_of(ctx))
    remember(work, out, out_rel, rel, info['seconds'])
    after = ff.measure(out, 48000, 2)
    lines = [f'已修声道（{why}）：{out_rel}，48 kHz 24 位 wav，原文件没动。',
             f'修之前：左 {f1(before["rms"][0])} dBFS，右 {f1(before["rms"][1])} dBFS，相关系数 {before["corr"]:.2f}；'
             f'修之后：左 {f1(after["rms"][0])} dBFS，右 {f1(after["rms"][1])} dBFS，相关系数 {after["corr"]:.2f}。',
             add_line(a.ep, out_rel, after['seconds'], '修声道', ctx)]
    return '\n'.join(lines), 0


# ---------- clean ----------

def floor_line(before, after, compressed):
    """降噪前后的底噪对照。压缩会把安静的地方一起抬高（COMPRESS 的 makeup），单看前后差会把降噪效果说小甚至说反：
    压缩开着时分开说，别写成「降了 -3 dB」这种负数。压缩抬底噪的量不止 makeup 的 2 dB，所以不拿 makeup 去估，只照实说。"""
    drop = before['floor'] - after['floor']
    speech = f'说话电平 {f1(before["speech"])} 到 {f1(after["speech"])} dBFS。'
    where = f'底噪从 {f1(before["floor"])} dBFS {"降到" if drop > 0.05 else "变成"} {f1(after["floor"])} dBFS'
    if compressed:
        note = ('轻压缩会把安静的地方一起抬高，这里的前后差是降噪和压缩加在一起的结果，不是单纯降噪的效果；'
                '要看降噪本身降了多少，不加 --compress 再跑一次对照。')
        if drop > 0.05:
            return f'{where}，合计降了 {drop:.1f} dB；{note}{speech}'
        return f'{where}，几乎没变（差 {drop:+.1f} dB）；{note}{speech}'
    if drop > 0.05:
        return f'{where}，降了 {drop:.1f} dB；{speech}'
    if drop < -0.05:
        return f'{where}，反而高了 {-drop:.1f} dB，这一档没降下来（原来的底噪可能不是稳定的嘶声）；{speech}'
    return f'{where}，没有变化；{speech}'


def clean(a, work, ctx):
    rel, path = ff.inside(work, a.file)
    info = ff.probe(path)
    if info['seconds'] > LIMITS['clean'] and not ctx.get('later'):
        return later_hint(ctx, rel, info['seconds'], LIMITS['clean']), 0
    word, high, nr = LEVELS[a.level]
    errors = []
    if str(getattr(a, 'highpass', '') or '').strip():   # 用户说了高通多少赫兹
        m = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:hz|赫兹)?\s*', str(a.highpass), re.I)
        if not m or not (float(m[1]) == 0 or 20 <= float(m[1]) <= 300):
            errors.append(f'--highpass 写 20 到 300 之间的赫兹数（比如 70），不做高通写 0；你写的是 {a.highpass}。')
        else:
            high = float(m[1])
    if a.target is not None and not -30 <= a.target <= -5:
        errors.append(f'--target 写了 {a.target}，目标响度写 -30 到 -5 之间的数（LUFS）。')
    if errors:
        raise Bad(''.join(errors) + f'请用 {suggested(ctx, "clean", rel, "--highpass", "70", "--target", "-16")}。')
    if a.out:
        ff.out_given(work, a.out, path)   # 先查一遍，写不了就别白清理
    before = ff.measure(path, info['rate'], info['channels'])
    floor = -50.0 if before['floor'] is None else min(-20.0, max(-80.0, before['floor'] + 3))   # afftdn 要知道噪声有多大：用量出来的底噪，略往上取
    denoise = [f'afftdn=nr={nr}:nf={floor:.0f}'] if nr else []
    chain = ','.join(([f'highpass=f={high:g}'] if high else []) + denoise
                     + ([DEESS] if a.deess else []) + ([COMPRESS] if a.compress else [])) or 'anull'
    operation = f'已降噪清理（{word}档' if nr else '已处理音频（未降噪'
    if a.target is not None:   # 一条命令做完清理和响度：清理的那份是中间文件，放草稿区，调完响度就删
        scratch = ff.own_folder(work, '.creator/scratch/audiofix')
        out = scratch / f'{path.stem[:40]}_清理中_{os.getpid()}.wav'
        out_rel = '.creator/scratch/audiofix/' + out.name
    else:
        out_rel, out = ff.out_given(work, a.out, path) if a.out else ff.out_path(work, path.stem, '降噪' + word if nr else '修音')
    encode(path, out, chain, timeout_of(ctx))
    if a.target is None:   # 带 --target 时这份是中间文件，调完响度的那份由 loudness 记，来源写原录音
        remember(work, out, out_rel, rel, info['seconds'], high=high)
    after = ff.measure(out, 48000, info['channels'])
    lines = [f'{operation}{"，去齿音" if a.deess else ""}{"，轻压缩" if a.compress else ""}）：{out_rel}，48 kHz 24 位 wav，原文件没动。']
    if not nr:
        lines.append('按 --level off 关闭降噪。')
    elif before['floor'] is not None and after['floor'] is not None:
        lines.append(floor_line(before, after, a.compress))
    else:
        lines.append('这段太短或几乎全是静音，底噪估不出来，没法说降了多少。')
    if a.level == 'strong':
        lines.append('强档会伤音色：声音可能发闷、带水声或金属味，由小薇申请、用户本人在听音卡上点「只发这一次」后，才由听写帮手复听这段，成员自己不能听；能用中档或轻档就不要用强档。')
    elif a.level == 'mid':
        lines.append('中档对音色有一点影响，由小薇申请、用户本人在听音卡上点「只发这一次」后，才由听写帮手复听这段，成员自己不能听；觉得发闷就退回轻档。')
    lines.append('处理内容：' + chain.replace(',', '，') + (f'。高通 {high:g} Hz 去低频轰鸣，同时去掉了直流偏移。' if high else '。没做高通（--highpass 0）。')
                 + '指定高通用 --highpass 赫兹，调响度用 --target 目标值。')
    if a.target is not None:
        try:
            more, _ = loudness(argparse.Namespace(file=out_rel, target=a.target, ep=a.ep, out=a.out, after_clean=path.stem, source=rel, high=high), work, dict(ctx, later=True))
        finally:
            out.unlink(missing_ok=True)
        lines[0] = f'{operation}{"，去齿音" if a.deess else ""}{"，轻压缩" if a.compress else ""}）并调了响度，只留下一个文件，原文件没动。'
        first, rest = more.split('\n', 1)
        return '\n'.join([first] + lines + [rest]), 0
    agreed, where = agreed_target(work, ctx)
    goal = -16 if agreed is None else agreed
    try:
        summary = receipt(ff.loudness(out, timeout=timeout_of(ctx)), goal, high)
    except Bad as error:
        summary = receipt({}, goal, high, scrub(error, work))
    lines.insert(0, summary + (f' 只对照{where}定的目标，未调响度。' if where else ' 只对照默认目标，未调响度。'))
    lines.append(add_line(a.ep, out_rel, after['seconds'], f'降噪{word}档' if nr else '修音，不降噪', ctx))
    return '\n'.join(lines), 0


# ---------- loudness ----------

def one_gain(src, out, target, before, timeout):
    """整条只加一个固定的分贝数，各处的音量比例不变；顶过上限的短尖峰才过限幅；0.06 秒以上的最多压 2 dB，0.12 秒以上的是内容，不许压，整条少加一点。
    和出片 shell/cut/export.cjs 的 setLoudness 同一个办法。不用 loudnorm：起伏大、峰值高时它会自己改成一边放一边调。回 (加了多少 dB, 有没有限幅, 编完量到的)。"""
    ceil, want, peak, flat = -1.2, target - before['lufs'], before['true_peak'], -math.inf
    if peak + want > ceil - 1:
        flat = ff.solid_peak(src, timeout)
    for _ in range(5):
        gain = min(want, ceil - flat)
        limited = peak + gain > ceil
        encode(src, out, f'volume={gain:.4f}dB:precision=double' + (f',aresample=96000,apad=pad_len=95,alimiter=limit={10 ** (ceil / 20):.6f}'
               ':attack=1:release=50:level=0,atrim=start_sample=95,asetpts=PTS-STARTPTS' if limited else ''), timeout)
        after = ff.loudness(out, None, timeout)
        if after['true_peak'] <= -1.1:   # 只报一位小数，-1.0 可能是 -0.96
            break
        ceil -= after['true_peak'] + 1.15
    return gain, limited, after


def loudness(a, work, ctx):
    rel, path = ff.inside(work, a.file)
    if a.target is None:
        a.target = agreed_target(work, ctx)[0] or -16.0
    if not -30 <= a.target <= -5:
        raise Bad('目标响度写 -30 到 -5 之间的数（LUFS），常用 -16，短视频平台常用 -14 到 -15。')
    info = ff.probe(path)
    if info['seconds'] > LIMITS['loudness'] and not ctx.get('later'):
        return later_hint(ctx, rel, info['seconds'], LIMITS['loudness']), 0
    t = timeout_of(ctx)
    before = ff.loudness(path, None, t)
    if before['lufs'] <= -70:   # 全是静音（或者只有直流）
        raise Bad(f'{rel} 几乎全是静音，或者不到 0.4 秒，量不出响度，没法调到 {a.target:g} LUFS，没有出新文件。'
                  '确认选对了文件、录音里真有声音；真是静音就不用调响度。')
    if getattr(a, 'out', ''):
        out_rel, out = ff.out_given(work, a.out, path)
    else:
        out_rel, out = ff.out_path(work, getattr(a, 'after_clean', None) or path.stem, ('降噪' if getattr(a, 'after_clean', None) else '') + f'响度{a.target:g}')
    gain, limited, after = one_gain(path, out, a.target, before, t)
    remember(work, out, out_rel, getattr(a, 'source', None) or rel, info['seconds'], high=getattr(a, 'high', None), target=a.target)
    lines = [f'已调响度：{out_rel}，48 kHz 24 位 wav，原文件没动。'
             f'整条一起{"调大" if gain >= 0 else "调小"} {abs(gain):.1f} dB，各处的音量比例没变。' + ('超过上限的短尖峰单独压到了上限以内，别处没动。' if limited else ''),
             f'改之前：{f1(before["lufs"])} LUFS，响度范围 {f1(before["lra"])} LU，真峰值 {f1(before["true_peak"])} dBTP；'
             f'改之后：{f1(after["lufs"])} LUFS，响度范围 {f1(after["lra"])} LU，真峰值 {f1(after["true_peak"])} dBTP（目标 {a.target:g} LUFS，真峰值不过 -1 dB）。']
    lines.insert(0, receipt(after, a.target, getattr(a, 'high', None)))
    if abs(after['lufs'] - a.target) > 0.5:
        lines.append(f'注意：实际离目标差了 {after["lufs"] - a.target:+.1f} LU。再推就会压扁响的地方，所以没有硬推。把这个差值照实告诉用户，不要对出来的文件再调一遍。')
    lines.append(add_line(a.ep, out_rel, ff.probe(out)['seconds'], f'响度 {a.target:g} LUFS', ctx))
    return '\n'.join(lines), 0


# ---------- split ----------

def split_cmd(a, work, ctx):
    rel, path = ff.inside(work, a.file)
    found = split.find_model()
    if found:   # 用户自己放过模型的照旧用用户的；这台 Python 没带运行库时，软件已经准备好的那份运行库也能跑它
        if split.onnxruntime is None and ai_models.ready('runtime'):
            split.onnxruntime = ai_models.onnxruntime()
        if split.onnxruntime is not None:
            return split_own(a, work, ctx, rel, path, found)
    info = ff.probe(path)
    if info['seconds'] > split.DEMUCS_MAX_SECONDS:
        raise Bad(f'{rel} 有 {info["seconds"] / 60:.0f} 分钟，一次最多分离 {split.DEMUCS_MAX_SECONDS // 60} 分钟（内存）。先用 cut 或 ffmpeg 切成几段再分。')
    if info['seconds'] > LIMITS['split'] and not ctx.get('later'):
        return later_hint(ctx, rel, info['seconds'], LIMITS['split']) + '\n分离在处理器上约 2 倍实时速度，所以前台只做 90 秒以内的。', 0
    if not (ai_models.ready('separate') and ai_models.ready('runtime')):
        ok, text = ai_models.prepare('separate', budget=None if ctx.get('later') else PREP_BUDGET)
        if text == 'slow':
            return (ai_models.first_time('separate') + f'{PREP_BUDGET} 秒内没下完（已经下到的留着），在后台接着下完再分离（不设期限，做完回话里有结果）：\n'
                    + ctx['to_background']()), 0
        if not ok:
            return text, 1
    ort = ai_models.onnxruntime()
    if ort is None:
        return '载入不了 AI 模型运行库（软件准备的那份不在了或者被拦下了）。如实告诉用户，再用同一条命令时软件会重新准备；不要自己装库、下模型。', 1
    run_model, state = split.demucs_runner(ort, ai_models.model_path('separate'), ai_models.session)
    voice_rel, voice = ff.out_path(work, path.stem, '人声')
    music_rel, music = ff.out_path(work, path.stem, '伴奏')
    started = time.monotonic()
    try:
        seconds, vcut, mcut, nums = split.separate_demucs(path, voice, music, run_model)
    except Exception:
        voice.unlink(missing_ok=True)
        music.unlink(missing_ok=True)
        raise
    took = time.monotonic() - started
    lv, lm = ff.loudness(voice, None, timeout_of(ctx)), ff.loudness(music, None, timeout_of(ctx))
    lines = [f'已分离 {rel}（{seconds:.1f} 秒，用{state.get("device", "处理器")}算了 {took:.0f} 秒；模型 HTDemucs）：', f'人声：{voice_rel}，{f1(lv["lufs"])} LUFS',
             f'伴奏：{music_rel}，{f1(lm["lufs"])} LUFS']
    if nums:
        lines.append(f'量出来的残留：不说话的地方，人声轨比原声低 {nums["voice_gap_db"]} dB（人声轨里剩的配乐，这个数越大越干净，没分开是 0）；'
                     f'说话的地方，伴奏轨里人声频段的占比比原声低 {nums["music_voice_db"]} dB（伴奏轨里剩的人声，越大越干净）；'
                     f'两轨加回去和原声差 {nums["rebuild_db"]} dB。')
    lines += ['都是 48 kHz 24 位双声道 wav，原文件没动。' + (f'人声峰值到了满幅，整体压低了 {abs(vcut):.1f} dB。' if vcut else '') + (f'伴奏峰值到了满幅，整体压低了 {abs(mcut):.1f} dB。' if mcut else ''),
              add_line(a.ep, voice_rel, seconds, '人声（去配乐）', ctx), add_line(a.ep, music_rel, seconds, '伴奏（模型估计）', ctx), HONEST_SPLIT]
    if info['video']:
        lines.append('做无配乐版：画面用原片的，音频轨只放人声那条，原片自带的声音静音或不放。')
    return '\n'.join(lines), 0


def split_own(a, work, ctx, rel, path, found):
    """用户自己指定的 UVR-MDX-NET 一类模型（AUDIOFIX_MODEL、插件设置、models 文件夹）：照旧的做法。"""
    model, how = found
    info = ff.probe(path)
    if info['seconds'] > split.MAX_SECONDS:
        raise Bad(f'{rel} 有 {info["seconds"] / 60:.0f} 分钟，一次最多分离 {split.MAX_SECONDS // 60} 分钟（内存）。先用 cut 或 ffmpeg 切成几段再分。')
    if info['seconds'] > LIMITS['split'] and not ctx.get('later'):
        return later_hint(ctx, rel, info['seconds'], LIMITS['split']) + '\n分离在这台电脑上约 0.5 倍实时速度（显卡没有可用的运行库时用处理器），所以前台只做 90 秒以内的。', 0
    voice_rel, voice = ff.out_path(work, path.stem, '人声')
    music_rel, music = ff.out_path(work, path.stem, '伴奏')
    started = time.monotonic()
    try:
        seconds, vcut, mcut = split.separate(path, voice, music, model)
    except Exception:
        voice.unlink(missing_ok=True)
        music.unlink(missing_ok=True)
        raise
    took = time.monotonic() - started
    lv, lm = ff.loudness(voice, None, timeout_of(ctx)), ff.loudness(music, None, timeout_of(ctx))
    lines = [f'已分离 {rel}（{seconds:.1f} 秒，用了 {took:.0f} 秒；模型 {model.name}，来自{how}）：', f'人声：{voice_rel}，{f1(lv["lufs"])} LUFS', f'伴奏：{music_rel}，{f1(lm["lufs"])} LUFS',
             '都是 48 kHz 24 位双声道 wav，原文件没动。' + (f'人声峰值到了满幅，整体压低了 {abs(vcut):.1f} dB。' if vcut else '') + (f'伴奏峰值到了满幅，整体压低了 {abs(mcut):.1f} dB。' if mcut else ''),
             add_line(a.ep, voice_rel, seconds, '人声（去配乐）', ctx), add_line(a.ep, music_rel, seconds, '伴奏（模型估计）', ctx), HONEST_SPLIT]
    if info['video']:
        lines.append('做无配乐版：画面用原片的，音频轨只放人声那条，原片自带的声音静音或不放。')
    return '\n'.join(lines), 0


def run(args, ctx):
    if args and args[0] in ('help', '--help', '-h'):
        return USAGE, 0
    if args[:1] in (['voice'], ['effect']) and (len(args) == 1 or args[1] in ('list', '列表')):   # 只看有哪些
        return (fxcmd.voice if args[0] == 'voice' else fxcmd.effect)(argparse.Namespace(name='list'), None, ctx)
    if not args or args[0] not in ('check', 'channels', 'clean', 'loudness', 'split', 'align', 'beauty', 'voice', 'effect', 'record'):
        return USAGE, 1
    if len(args) > 1 and args[1] in ('--help', '-h', 'help'):   # 子命令后面问写法：照实打出写法、退出码 0
        return USAGE, 0
    try:
        a = parser().parse_args(args)
        handoff = ctx.get('handoff')

        def to_background():
            if not handoff:
                raise Bad('没有接到后台，请从软件里重新发起。')
            if a.cmd == 'record':
                return handoff('audiofix', *args)
            return handoff('audiofix', *args, files=[a.file])

        ctx = dict(ctx, to_background=to_background)
        work = ctx['work']
        return dict(check=check, channels=channels, clean=clean, loudness=loudness, split=split_cmd, align=alignment.align,
                    beauty=fxcmd.beauty, voice=fxcmd.voice, effect=fxcmd.effect, record=record.run)[a.cmd](a, work, ctx)
    except (Bad, OSError) as error:
        prefix = '响度未核。' if args[0] in ('check', 'clean', 'loudness') else ''
        return prefix + scrub(error, ctx.get('work')), 1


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
