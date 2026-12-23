"""从出片快照算可出声区间。音轨有信号通路不等于录音里一定有人说话。"""
import math
import re

from .delivery_facts import NeedsEvidence

OVERHANG = 1.5   # 片尾画面比声音长出这么多秒以上，算画面排长了，成员能改；出片时的片尾确认（tail_check）用同一个数，确认过的交片不再退回


class Gap(str):
    """有字幕却没有说话声的那几秒，at 是成片里一截截的 (从第几秒, 到第几秒)：没改掉时软件照它在对话里对用户说。"""
    at = ()

    def on(self, *at):
        self.at = at
        return self


class Overhang(Gap):
    """片尾无声是因为画面比口播排得长，不是原声不够：口播在前面已经说完，片尾空段里没有字幕、没有别的声音。成员能把画面收到口播结尾。"""


VOICE = re.compile(r'口播|旁白|配音|人声|解说|讲解|录音|主讲|voice|\bvo\b|narrat', re.I)
SUB = re.compile(r'字幕|subtitles?|captions?', re.I)


def union(spans):
    out = []
    for a, b in sorted(spans):
        if b <= a:
            continue
        if out and a <= out[-1][1] + .002:
            out[-1] = out[-1][0], max(b, out[-1][1])
        else:
            out.append((a, b))
    return out


def gaps(spans, end):
    left = 0
    for a, b in union(spans):
        if left < min(a, end):
            yield left, min(a, end)
        left = max(left, b)
    if left < end:
        yield left, end


def shown(lost, a, b):
    """a 到 b 秒的空档里真有字幕的那几截；中间断开不到一秒的是在换句，并成一截。"""
    out = []
    for x, y in union((max(a, x), min(b, y)) for x, y, _ in lost):
        if out and x - out[-1][1] < 1:
            out[-1] = out[-1][0], y
        else:
            out.append((x, y))
    return out


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError
    return value


def bounds(c):
    a = number(c.get('start', 0))
    b = a + number(c.get('duration'))
    if b <= a:
        raise ValueError
    return a, b


def interval(a, b):
    return f'{a:.3f} 到 {b:.3f} 秒'


def unclear(a, b, name):
    """这一段口播算不出能不能出声（带音量关键帧、效果，或者没有音源）。交活时和后台自查说的是同一句。"""
    return f'{interval(a, b)} 的「{name}」算不出能不能出声，请检查音量关键帧、效果和音源。'


def scan(doc):
    spans, unknown, captions = [], [], []
    found = False
    for t in doc['tracks']:
        name = str(t.get('name') or '')
        sub = t.get('kind') == 'text' and not t.get('hidden') and t.get('visible') is not False and SUB.search(name)
        voice = t.get('kind') in ('audio', 'video') and VOICE.search(name)
        if not sub and not voice:
            continue
        for c in t.get('clips') or []:
            if c.get('hidden') or (sub and (not c.get('text') or not c.get('opacity', 1))):
                continue
            found |= bool(voice)
            a, b = bounds(c)
            if sub:
                captions.append((a, b, str(c['text'])))
                continue
            try:
                if t.get('muted') or c.get('muted') or c.get('freeze'):
                    continue
                if any((x.get('keys') or {}).get('volume') or x.get('effects') or x.get('audio_fx') for x in (t, c)):
                    raise ValueError
                if not number(t.get('volume', 1)) or not number(c.get('volume', 1)):
                    continue
                if not c.get('media'):
                    raise ValueError
                info = doc.get('media', {}).get(c['media'], {})
                if info.get('has_audio') is False or info.get('kind') == 'image':
                    continue
                rate, offset = number(c.get('speed', 1)), number(c.get('in', 0))
                if not rate or c.get('reverse'):
                    raise ValueError
                if info.get('duration') is not None:
                    b = min(b, a + max(0, number(info['duration']) - offset) / rate)
                spans.append((a, b))
            except (ValueError, TypeError, AttributeError):
                unknown.append((a, b, name + ' ' + str(c.get('id') or '')))
    return found, union(spans), unknown, sorted(captions)


def other_sound(doc, a, b):
    """a 到 b 秒里口播以外的声音轨（配乐、音效）有没有开着音量的片段盖住一半以上。认不出的当作有，不改档。"""
    covered = []
    for t in doc.get('tracks') or []:
        if t.get('kind') != 'audio' or VOICE.search(str(t.get('name') or '')) or t.get('muted'):
            continue
        for c in t.get('clips') or []:
            try:
                if c.get('hidden') or c.get('muted') or not number(t.get('volume', 1)) or not number(c.get('volume', 1)):
                    continue
                x, y = bounds(c)
            except (ValueError, TypeError, AttributeError):
                return True
            covered.append((max(a, x), min(b, y)))
    return sum(y - x for x, y in union(covered)) * 2 >= b - a


def evaluate(doc, total, required=False):
    """未核的段也可能有声，不能把它算成已知静音。
    片尾那一段口播早说完了、空段里没有字幕也没有别的声音，回 Overhang（成员能改：画面收到口播结尾）。"""
    try:
        found, spans, unknown, captions = scan(doc)
        if not found and not required:
            return [], []
        end = number(total)
        if not end:
            raise ValueError
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return [], [NeedsEvidence('timeline_missing', '未核。缺本版完整时间线或有效片段区间，请核对导出记录。')]
    if not found:
        return [], [NeedsEvidence('voice_track_missing', '未核。未认出口播轨，请标明口播轨名再核。')]
    problems = []
    for a, b, name in unknown:
        problems.append(NeedsEvidence('voice_effect_unknown', '未核。' + unclear(a, b, name)))
    for a, b in gaps(spans + [(a, b) for a, b, _ in unknown], end):
        # 排除帧舍入、句间换气和字幕稍早出现。整句落空时不设最低句长。
        lost = [(x, y, s) for x, y, s in captions if min(b, y)-max(a, x) >= min(.35, (y-x)*.95)]
        edge = '片头' if a == 0 else '片尾' if b == end else ''
        if lost or (edge and b-a >= .25):
            if edge == '片尾' and spans and a > 0 and not lost and b - a >= OVERHANG and not other_sound(doc, a, b):
                problems.append(Overhang(f'片尾{interval(a, b)}（{b - a:.3f} 秒）只有画面没有口播：口播在第 {a:.3f} 秒就说完了，画面比口播长 {b - a:.3f} 秒。').on((a, b)))
                continue
            detail = '，有字幕「' + '」「'.join(s for _, _, s in lost) + '」' if lost else ''
            said = Gap(f'{edge}{interval(a, b)} 没有可出声的口播片段{detail}。请恢复对应原声、打开音量或剪去空段，再导出。')
            problems.append(said.on(*shown(lost, a, b)))
    return spans, problems
