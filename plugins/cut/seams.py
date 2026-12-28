"""按实际用到的原声查剪口。只在两边都安全时沿同一条轨挪动分界。"""
from array import array
from bisect import bisect_left
from copy import deepcopy
import io
import math
from operator import mul
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import wave

from . import ops, word_files
from .main import Bad, HIDE


RATE = 16000
BLOCK = RATE // 200  # 5 ms
SEARCH = 150
CAP = RATE * 3600
EXAMPLE = 'cut seams 第1集 --track a3 --target 0.15 --long 0.5 --quiet -45'


def settings(target=None, long=0.5, quiet=-45):
    errors, values = [], []
    for name, raw, lo, hi in [('target', target, 0, 10), ('long', long, .05, 60), ('quiet', quiet, -90, -15)]:
        if name == 'target' and raw is None:
            values.append(None)
            continue
        try:
            n = float(raw)
        except (ValueError, TypeError, OverflowError):
            n = math.nan
        if isinstance(raw, bool) or not lo <= n <= hi:
            errors.append(f'--{name} 收到 {str(raw)[:60]!r}，请填 {lo} 到 {hi}。')
        values.append(n)
    if errors:
        raise Bad(''.join(errors) + '例如 ' + EXAMPLE)
    return values


def read_audio(work, rel):
    """每份只解一次。只准普通本地音视频容器，不跟随播放列表。"""
    path, info = word_files.checked(work, rel)
    samples = None
    if path.suffix.lower() == '.wav':
        with word_files.opened(work, rel) as f:
            try:
                with wave.open(f, 'rb') as w:
                    if (w.getsampwidth(), w.getnchannels(), w.getframerate()) == (2, 1, RATE):
                        samples = w.readframes(CAP + 1)
                        if len(samples) < 2 * w.getnframes():
                            raise Bad('录音不完整或超过一小时。')
            except (EOFError, wave.Error):
                pass
    if samples is None:
        ff = shutil.which('ffmpeg')
        if not ff or os.environ.get('CREATOR_CUT_NO_FFMPEG') == '1':
            raise Bad('当前不能解码。请用本地可读的录音。')
        args = [ff, '-nostdin', '-v', 'error', '-xerror', '-protocol_whitelist', 'file,pipe',
                '-format_whitelist', 'wav,mov,mp4,m4a,3gp,3g2,mj2,mp3,flac,ogg,aac,matroska,webm,avi,asf,aiff',
                '-vn', '-sn', '-dn', '-dts_delta_threshold', '1000000', '-i', str(path), '-map', '0:a:0', '-vn', '-ar', str(RATE),
                '-ac', '1', '-t', '3600.1', '-f', 's16le', 'pipe:1']
        p = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=180, creationflags=HIDE)
        if p.returncode:
            raise Bad('没有读到完整的声音，请检查这份原录音。')
        samples = p.stdout
    after = word_files.checked(work, rel)[1]
    if not os.path.samestat(info, after) or (info.st_size, info.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise Bad('检查中素材变了，请再查一次。')
    if not samples or len(samples) > CAP * 2 or len(samples) % 2:
        raise Bad('需要有声轨且不超过一小时的录音。')
    data = array('h', samples)
    if sys.byteorder != 'little':
        data.byteswap()
    return data


def level(buf):
    if not buf:
        return None
    power = sum(map(mul, buf, buf)) / len(buf)
    return round(10 * math.log10(max(power / (32768 ** 2), 1e-12)), 1)


def db(v):
    return '未核' if v is None else f'{v:g}' if v > -120 else '静音'


class Signal:
    def __init__(self, data, words, weak, threshold):
        self.data, self.words, self.weak = data, words, weak
        self.starts = [r[1] for r in words]
        self.quiet = bytearray(level(data[i:i+BLOCK]) <= threshold for i in range(0, len(data), BLOCK))
        self.threshold = threshold

    def silent(self, a, b):
        return (0 <= a < b <= len(self.data)
                and 0 not in self.quiet[a // BLOCK:(b + BLOCK - 1) // BLOCK])

    def edge(self, pos, head):
        t = pos / RATE
        i = bisect_left(self.starts, t)
        around = self.words[max(i-2, 0):i+2]
        inside = next((w for _, a, b, w in around if a < t < b), '')
        near = [w for _, a, b, w in around if (b > t and a < t+1.5 if head else a < t and b > t-1.5)]
        word = (near[0 if head else -1] if near else '')[:32]
        unsure = not word or any(a <= t + .15 and t - .15 <= b for a, b in self.weak)
        before, after = self.data[max(0, pos-8*BLOCK):pos], self.data[pos:pos+8*BLOCK]
        in_sound = not self.silent(max(0, pos-BLOCK), min(len(self.data), pos+BLOCK))
        risk = []
        if inside and not unsure:
            risk.append(f'切进「{inside[:32]}」')
        if in_sound:
            window = self.data[max(0, pos-2*BLOCK):pos+2*BLOCK]
            hiss = sum((a < 0) != (b < 0) for a, b in zip(window, window[1:])) > len(window)*.22
            risk.append('可能切掉擦音' if hiss and head else '可能切掉起音' if head else '出点仍有声')
        # 词头的擦音有时比转写早几十毫秒，淡入也可能削弱这段起音。
        elif head and word and not self.silent(pos, min(len(self.data), pos+6*BLOCK)):
            risk.append('起音距入点不足 30 毫秒，请核对淡入范围')
        if unsure:
            risk.append('词界未核，转写缺失或置信度低')
        valley = next((ms for ms in offsets(1000)
                       if self.silent(pos+16*ms-2*BLOCK, pos+16*ms+2*BLOCK)), None)
        where = f'谷{valley:+d}毫秒' if valley is not None else '前后1秒无谷'
        detail = f'{t:.3f}秒 {db(level(before))}/{db(level(after))} {where}'
        return dict(word=word or '未核', risk=risk, unsure=unsure, detail=detail, valley=valley)

    def movable(self, pos, delta, head):
        target = pos + delta
        if not self.silent(target-2*BLOCK, target+2*BLOCK):
            return False
        a, b = sorted((pos, target))
        # 只可补回原声。缩短的那一侧不得丢声音，也不得越过任何词界。
        if (delta > 0) == head and not self.silent(a, b):
            return False
        if any(s < b/RATE and e > a/RATE for _, s, e, _ in self.words):
            return False
        return not any(s < b/RATE and e > a/RATE for s, e in self.weak)


def offsets(limit):
    yield 0
    for n in range(5, limit+1, 5):
        yield -n
        yield n


def sample(c, end=False):
    return round(RATE * (c.get('in', 0) + (c['duration'] * c.get('speed', 1) if end else 0)))


def gaps(signal, c):
    """按片段的实际播放速度把静音区间映射回时间线。"""
    import re
    a, b = sample(c), sample(c, True)
    first = a // BLOCK
    for m in re.finditer(b'\x01+', signal.quiet[first:(b+BLOCK-1)//BLOCK]):
        begin, end = max(a, (first+m.start())*BLOCK), min(b, (first+m.end())*BLOCK)
        if end > begin:
            yield tuple(c['start']+(n-a)/RATE/c.get('speed', 1) for n in (begin, end))


def moved(left, right, a, b, tail, head):
    if (tail['unsure'] or head['unsure'] or not (tail['risk'] or head['risk'])
            or any(c.get('keys') or c.get('group') or c.get('speed', 1) != 1 for c in (left, right))):
        return None
    x, y = sample(left, True), sample(right)
    for ms in offsets(SEARCH):
        if not ms:
            continue
        delta, sec = ms*16, ms/1000
        if not (a.movable(x, delta, False) and b.movable(y, delta, True)):
            continue
        if any(c['duration']+shift < max(.04, c.get('fade_in', 0)+c.get('fade_out', 0))
               for c, shift in [(left, sec), (right, -sec)]):
            continue
        if a.edge(x+delta, False)['risk'] or b.edge(y+delta, True)['risk']:
            continue
        left['duration'] = ops.r6(left['duration'] + sec)
        right.update(start=ops.r6(right['start']+sec), duration=ops.r6(right['duration']-sec),
                     **{'in': ops.r6(right.get('in', 0)+sec)})
        return ms
    return None


def listen_part(reel, a, b, left, right):
    """先听出点原声、入点原声，再听拼接。淡入淡出和增益按轨上设置近似。"""
    if len(reel) + RATE * 4 > RATE * 600:
        return '试听未核，合卷已满十分钟'
    times = []
    for signal, pos in [(a, sample(left, True)), (b, sample(right))]:
        times.append(f'{len(reel)/RATE:.2f}')
        reel.extend(signal.data[max(0, pos-RATE//3):pos+RATE//3])
        reel.extend(array('h', [0]) * (RATE//6))
    times.append(f'{len(reel)/RATE:.2f}')
    pause = max(0, right['start']-left['start']-left['duration'])
    for c, signal, end in [(left, a, True), (right, b, False)]:
        if not end:
            reel.extend(array('h', [0]) * round(min(.8, pause)*RATE))
        dur = c['duration']
        start = max(0, dur-.45) if end else 0
        keys = (c.get('keys') or {}).get('volume')
        for i in range(round(min(.45, dur)*RATE)):
            t = start + i / RATE
            gain = ops.key_value(keys, t) if keys else c.get('volume', 1)
            for length, seconds in [(c.get('fade_in'), t), (c.get('fade_out'), dur-t)]:
                if length:
                    gain *= min(1, seconds/length)
            value = signal.data[min(sample(c, True)-1, sample(c)+int(t*c.get('speed', 1)*RATE))]
            reel.append(max(-32768, min(32767, round(value * gain))))
    reel.extend(array('h', [0]) * (RATE//4))
    return '试听 ' + '/'.join(times) + '秒' + ('（只听空档前0.8秒）' if pause > .8 else '')


def save_listen(work, reel):
    out = io.BytesIO()
    if sys.byteorder != 'little':
        reel.byteswap()
    with wave.open(out, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(reel.tobytes())
    return word_files.save_new(work, f'剪口试听_{secrets.token_hex(8)}.wav', out.getvalue())


def media_stamp(work, rel):
    info = word_files.checked(work, rel)[1]
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def analyze(work, doc, track, options, reel=None, stamps=None):
    target, long, quiet = options
    tracks = [t for t in doc['tracks'] if t['kind'] == 'audio' and any(
        c.get('media') and ops.audible(doc, t, c) for c in t['clips'])]
    found = [t for t in tracks if t['id'] == track] if track else []
    if not found:
        found = [t for t in tracks if (t.get('name') == track if track else ops.VOICE.search(t.get('name') or ''))]
    if len(found) != 1:
        have = '、'.join(ops.label(t) for t in tracks) or '无'
        raise Bad(f'未核。请指定一条有声的口播轨。可选 {have}。例如 {EXAMPLE}')
    lane = found[0]
    clips = sorted([c for c in lane['clips'] if c.get('media') and ops.audible(doc, lane, c)], key=lambda c: c['start'])
    weak = {}
    table, via, _ = ops.word_table(work, clips, weak)
    signals, errors, spans = {}, [], []
    available = CAP
    for media in dict.fromkeys(c['media'] for c in clips):
        try:
            key = media.replace('\\', '/')
            if stamps is not None:
                stamps[media] = media_stamp(work, media)
            data = read_audio(work, media)
            if len(data) > available:
                raise Bad('本次录音合计超过一小时，请分轨检查。')
            available -= len(data)
            signals[media] = Signal(data, table.get(key, []), weak.get(via.get(key, key), []), quiet)
        except (Bad, OSError, subprocess.SubprocessError, ValueError) as e:
            reason = str(e) if isinstance(e, Bad) else '请检查文件位置、链接和音轨。'
            errors.append(f'{media} 未核。{reason}')
    for i, c in enumerate(clips):
        signal = signals.get(c['media'])
        if not signal:
            continue
        if (c.get('reverse') or c.get('speed', 1) <= 0 or sample(c) < 0
                or sample(c, True) > len(signal.data) or sample(c, True) <= sample(c)):
            errors.append(f'第{i+1}段 {c["id"]} 未核。请检查倒放、时长和原声范围。')
            continue
        if i:
            end = clips[i-1]['start']+clips[i-1]['duration']
            if end > c['start']+ops.EPS:
                errors.append(f'第{i}、{i+1}段重叠，无法判断接缝。')
            if end < c['start']:
                spans.append((end, c['start']))
        spans.extend(gaps(signal, c))
    if errors:
        raise Bad('剪口未核，没有改动。\n' + '\n'.join(errors) + '\n修好后再查。例如 ' + EXAMPLE)
    pauses = []
    for begin, end in spans:
        if pauses and begin <= pauses[-1][1] + .0001:
            pauses[-1][1] = end
        else:
            pauses.append([begin, end])
    rows, notes = [], []
    edits = deepcopy(clips)
    changes = issues = unknown = 0
    can_edit = not lane.get('locked') and len({c['id'] for c in lane['clips']}) == len(lane['clips'])
    for i, (left, right) in enumerate(zip(clips, clips[1:])):
        a, b = signals[left['media']], signals[right['media']]
        at = left['start'] + left['duration']
        tail, head = a.edge(sample(left, True), False), b.edge(sample(right), True)
        pause = next((end-begin for begin, end in pauses if begin-.0001 <= at <= end+.0001), 0)
        warnings = tail['risk'] + head['risk']
        if target is not None and abs(pause - target) > .05 + ops.EPS:
            warnings.append(f'比目标{(pause-target)*1000:+.0f}毫秒')
        if pause > long + ops.EPS:
            warnings.append('停顿过长')
        move = moved(edits[i], edits[i+1], a, b, tail, head) if can_edit else None
        changes += int(bool(move))
        issues += int(bool(warnings))
        unknown += int(head['unsure'] or tail['unsure'])
        if move:
            warnings.append(f'可挪{move:+d}毫秒')
        elif tail['risk'] or head['risk']:
            warnings.append('未找到可安全移动的落点，请先保留原样，连读可试10毫秒交叉淡化')
        detail = f'第{i+1}处 {at:.3f}秒 {left["id"]}「{tail["word"][-4:]}」接{right["id"]}「{head["word"][:4]}」。'
        detail += f'出点{tail["detail"]}，入点{head["detail"]}，停顿{pause*1000:.0f}毫秒。'
        detail += '，'.join(dict.fromkeys(warnings)) or '未见异常'
        if reel is not None:
            detail += '。' + listen_part(reel, a, b, left, right)
        rows.append(dict(at=ops.r6(at), text=detail))
    # 两端裁掉原声时也检查。没有前后两个片段，不计为接缝，也不自动伸缩片头片尾。
    for c, head, label in [(clips[0], True, '片头'), (clips[-1], False, '片尾')]:
        s = signals[c['media']]
        pos = sample(c, not head)
        if 0 < pos < len(s.data):
            r = s.edge(pos, head)
            edge_time = c['start']+(0 if head else c['duration'])
            msg = f'{label}「{r["word"]}」{r["detail"]}。' + ('，'.join(r['risk']) or '未见异常')
            notes.append(dict(at=ops.r6(edge_time), text=msg))
    blanks = [dict(at=ops.r6(a), text=f'空白 {a:.3f} 到 {b:.3f} 秒，共 {b-a:.3f} 秒。')
              for a, b in pauses if b-a > long + ops.EPS]
    places = {c['id']: [c['start'], c.get('in', 0), c['duration']] for c, old in zip(edits, clips) if c != old}
    if places:
        ops.apply_word_cuts(deepcopy(lane), places)
    summary = f'共 {len(rows)} 个刀口，{issues} 个有问题或待核对，其中 {unknown} 个词界未核。超过 {long:g} 秒的空白有 {len(blanks)} 处。'
    if not rows:
        summary += '轨上只有一段，没有相邻剪口可比。'
    if any('未核' in n['text'] for n in notes) or unknown:
        summary += '缺逐词时间请先用 material 转写，低置信度处请对照文稿和波形。'
    return dict(summary=summary, track=lane['id'], rows=rows+notes+blanks, places=places, changes=changes,
                legend='出入点按原声计秒。斜线两边是前后各40毫秒的电平（dBFS）。转写可能偏0.05到0.1秒，擦音和起音靠数字无法确认。')


def preview(folder, edit, cancelled=None):
    work = Path(folder)
    try:
        file, digest = edit.get('file'), edit.get('hash')
        doc = ops.saved_timeline(work, file, digest)
        if doc['revision'] != edit.get('revision') or not isinstance(edit.get('track'), str):
            raise Bad('请先保存，再检查口播轨。')
        opts = settings(edit.get('target'), edit.get('long'), edit.get('quiet'))
        reel = array('h') if edit.get('listen') is True else None
        result = analyze(work, doc, edit['track'], opts, reel)
        ops.saved_timeline(work, file, digest)
        if cancelled and cancelled():
            return dict(message='剪口检查已停止。')
        if reel:
            result['listen'] = save_listen(work, reel)
        return result
    except Bad as error:
        return dict(message=str(error))
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        return dict(message='剪口未核，请检查时间线和原录音是否完整。')


def command(work, me, argv):
    p = ops.parser('seams')
    p.add_argument('--track', default='')
    p.add_argument('--target')
    p.add_argument('--long', default='.5')
    p.add_argument('--quiet', default='-45')
    p.add_argument('--snap', action='store_true')
    p.add_argument('--listen', action='store_true')
    a = p.parse_args(argv)
    opts = settings(a.target, a.long, a.quiet)
    name, rel, path = ops.episode(work, a.episode)
    doc = ops.load_doc(path, rel, raw=word_files.read(work, rel, 64 << 20))
    reel = array('h') if a.listen else None
    stamps = {}
    result = analyze(work, doc, a.track, opts, reel, stamps)
    tid, places = result['track'], result['places']
    header = [result['summary'], result['legend']]
    if reel:
        file = save_listen(work, reel)
        header.append(f'{file} 依次听出点原声、入点原声、剪后拼接。拼接近似单轨音量与淡化，不含其它轨。')
    if a.snap and places:
        def plan(d):
            if d != doc or any(media_stamp(work, media) != key for media, key in stamps.items()):
                raise Bad('时间线或录音已经变了。没有移动，请重新运行剪口体检。')
            first = min(v[0] for v in places.values())
            last = max(v[0]+v[2] for v in places.values())
            return dict(what=ops.fill('op.trim'), track=tid, tracks=[tid], at=first, dur=ops.r6(last-first),
                        apply=lambda dst: ops.apply_word_cuts(ops.track_of(dst, tid), places),
                        say=lambda dst: dst['revision'])
        rev = ops.step(work, me, name, 'trim', plan, a.why or '移到两侧都安静的剪口', a.force, near=dict(track=tid))
        header.insert(0, f'已挪 {result["changes"]} 处，第 {rev} 版。下表和试听为改前记录，请再查一次。')
    elif places:
        header.append(f'有 {result["changes"]} 处可以移到静音谷。核对后加 --snap 可一次应用。')
    elif a.snap:
        header.append('没有能安全移动的剪口，时间线没变。')
    return '\n'.join(header + [r['text'] for r in result['rows']])
