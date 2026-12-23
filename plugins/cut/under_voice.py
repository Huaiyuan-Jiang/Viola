"""交片前：旁白底下还响着原片自己的声音。

原片的人声只调低、没关掉时，垫在旁白底下照样听得见，会和旁白一起被听到；cut mix 对这种情况只给提示。这里照出片快照（时间线）和素材本身的响度（cut mix 用的同一套 ops.measure、lane_energy），
算旁白说话的每 0.1 秒里原片的声音比旁白低多少：低不到 UNDER 分贝就是还听得见，连起来够 LEAST_S 秒就退回一次。
原片的声音：画面轨上带声音的视频片段，或者声音轨上从视频文件来的、轨名是原声、现场声、同期声、对白的片段；旁白、配乐、音效不算。
听不出原片这一段是人在说话还是环境声，所以用户说了保留原声、回话里说了这几段留的是环境声或原声的，不退回。"""
import math
import re
from pathlib import Path

from . import delivery_facts, ops

UNDER = 35.0    # 旁白说话时，原片的声音要比旁白低这么多 dB 以上才算关掉了（cut duck 默认 -16、音量 0.06 约 -24 都还听得见，-40 听不清）
LEAST_S = 1.0   # 合起来这么多秒以上才说
JOIN_S = 0.5    # 隔得这么近的两段并成一段说
ORIGINAL = re.compile(r'原声|现场声|同期声|原片|对白|dialog', re.I)
KEPT = re.compile(r'(?:保留|留着|留了|留下|特意留)[^。；\n]{0,12}(?:环境声|现场声|原声|同期声)|(?:环境声|现场声|原声|同期声)[^。；\n]{0,12}(?:保留|留着|留了|留下)')


def original(doc, t, c):
    """这个片段放出来的是不是原片自己的声音。"""
    if not ops.audible(doc, t, c) or ops.VOICE.search(str(t.get('name') or '')) or ops.MUSIC.search(str(t.get('name') or '')):
        return False
    from_film = ops.media_kind(str(c.get('media') or '')) == 'video' or (ops.known(doc, c.get('media')) or {}).get('kind') == 'video'
    return from_film if t.get('kind') == 'video' else from_film or bool(ORIGINAL.search(str(t.get('name') or '')))


def spans(bad, steps):
    """哪几格是坏的：[(开始秒, 结束秒)]，隔得近的并起来。"""
    out = []
    for k in range(steps):
        if bad[k]:
            a, b = k * ops.MIX_STEP, (k + 1) * ops.MIX_STEP
            if out and a - out[-1][1] <= JOIN_S:
                out[-1][1] = b
            else:
                out.append([a, b])
    return out


class Under(str):
    """退回成员的那一句，带着是哪几段（spans）：没改掉时软件照它在对话里对用户说。"""
    spans = ()


def said(work, doc, film, reply='', task_keeps=False):
    """[退回成员的一句]，没有就是 []。量不出的（素材读不出声音、找不到旁白轨）这里不说，cut mix 和别的核对会说；这一项自己出了错，
    记成没核（delivery_facts.unavailable），不当成没问题（交片程序把项目文件夹当字符串传进来，量响度那步抛 TypeError
    原来被这里吞掉回 []，真窗口里这项一次都不会退回）。"""
    work = Path(work)
    if task_keeps or KEPT.search(reply or ''):
        return []
    try:
        tracks = [t for t in doc['tracks'] if isinstance(t, dict) and isinstance(t.get('clips'), list)]
        voice = ops.voice_lanes(dict(doc, tracks=tracks))
        ids = {id(t) for t in voice}
        rest = [dict(t, clips=[c for c in t['clips'] if isinstance(c, dict) and original(doc, t, c)]) for t in tracks if id(t) not in ids]
        rest = [t for t in rest if t['clips'] and float(t.get('volume', 1)) > 0]
        if not rest:
            return []
        length = max(c['start'] + c['duration'] for t in voice + rest for c in t['clips'] if isinstance(c, dict) and ops.audible(doc, t, c))
        if not 0 < length <= ops.LONGEST:
            return []
        used = list(dict.fromkeys(c['media'] for t in voice + rest for c in t['clips'] if isinstance(c, dict) and c.get('media')))
        levels, _ = ops.measure(work, used)
        steps = int(math.ceil(length / ops.MIX_STEP))
        lane = lambda t: [e * float(t.get('volume', 1)) ** 2 for e in ops.lane_energy(doc, t, levels, steps)]   # noqa: E731  the track's own volume too
        talk = ops.only_talk(work, doc, voice, [sum(x) for x in zip(*[lane(t) for t in voice])])
        each = {t.get('id') or t.get('name') or '?': lane(t) for t in rest}
    except ops.Bad:   # 没有旁白轨、素材不是项目里的普通文件：量不了，不是出错
        return []
    except Exception:   # noqa: BLE001  这一项自己算不完：照实记成没核
        delivery_facts.unavailable('voice_under_failed', f'{film} 旁白底下的原片声音没核，原因是核对程序无法完成这一项检查。')   # shown to the user word for word
        return []
    under = [sum(x) for x in zip(*each.values())]
    loud = lambda k: talk[k] > 0 and 10 * math.log10(talk[k]) > ops.TALK_FLOOR   # noqa: E731
    gap = [10 * math.log10(talk[k] / under[k]) if loud(k) and under[k] > 0 else None for k in range(steps)]
    bad = [g is not None and g < UNDER for g in gap]
    found = spans(bad, steps)
    if sum(b - a for a, b in found) < LEAST_S:
        return []
    names = [ops.label(t) for t in rest if any(bad[k] and e > 0 for k, e in enumerate(each[t.get('id') or t.get('name') or '?']))]
    lanes = ','.join(t['id'] for t in rest if t.get('id') and ops.label(t) in names)
    where = '、'.join(f'{ops.sec(round(a, 1))} 到 {ops.sec(round(b, 1))}' for a, b in found[:4]) + ('…' if len(found) > 4 else '')
    worst = min(g for g in gap if g is not None)
    out = Under(f'{film} 第 {where} 秒旁白底下还响着原片自己的声音（{"、".join(names)}，最响时只比旁白低 {max(0, worst):.0f} dB），'
            f'原片里有人说话就会和旁白一起响，用户听着是两个人同时在说。配旁白时原片里的人声要关掉，不是调小：把这几段原片片段的音量设成 0'
            f'（cut set 集名 片段 volume=0），或者 cut duck 集名 {lanes or "原片所在的轨"} --db -40 --replace（旁白说话时压到听不清，停了抬回来），再出一版。'
            '这几段原片确实没人说话、要留着环境声的，回话里跟用户说一句是第几秒、留的是什么声音。')
    out.spans = found
    return [out]
