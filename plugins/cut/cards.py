"""只在纯口播和整轨竖屏字卡都铺齐时加默认效果，保留手调的段和轨。"""
import copy
import hashlib
import json
import re
import wave
from pathlib import Path

from . import ops as o
from .handover import sound_wish

USAGE = 'cut cards 集名 [--off] [--no-motion] [--no-music] [--no-sfx]'
MARK = 'card_defaults'


def preferences(ctx, flags):
    heard = ctx.get('heard')
    words = '\n'.join(text for text, _ in heard()) if callable(heard) else ''
    wish = sound_wish(words)
    silent = wish['整片无声'] or re.search(r'只(?:保)?留(?:下)?(?:人声|原声|口播|旁白|配音)|纯人声', words)
    static = re.search(r'(?:不要|不用|不加|别|关闭|去掉|无|禁止)(?:加|做|带|任何|使用)*\s*(?:动效|动画|运动|推拉|转场)|(?:保持|只要|用)静(?:止|态)|(?:动画|动效)不要', words)
    return ('--no-motion' not in flags and not static,
            '--no-music' not in flags and not silent and wish['配乐'] != '去掉',
            '--no-sfx' not in flags and not silent and wish['音效'] != '去掉')


def audio(work, cue, kind):
    rel = cue.get(kind, '')
    match = re.fullmatch(r'时间线/处理过的素材/字卡_' + kind + r'_([0-9a-f]{16})\.wav', rel)
    if not match:
        return None
    path = o.project_entry(work, rel)
    if not o.live.plain_file(path) or not path.is_file():
        raise o.Bad('请使用项目内独立的字卡声音文件。')
    duration = 24 if kind == '垫乐' else .12
    with wave.open(str(path), 'rb') as f:
        if f.getparams()[:4] != (1, 2, 24000, round(duration * 24000)):
            return None
        if hashlib.sha256(f.readframes(f.getnframes())).hexdigest()[:16] != match[1]:
            return None
    return rel


def ready(work, doc):
    cv = doc['canvas']
    track = o.first(doc, 'video', main=True)
    if not track or track.get('hidden') or cv['height'] < 1.5 * cv['width']:
        return
    cards = sorted(track['clips'], key=lambda c: c['start'])
    if not cards or any(t is not track and t['kind'] == 'video' and t['clips'] for t in doc['tracks']):
        return
    stop = 0
    for c in cards:
        if abs(c['start'] - stop) > .05 or not c.get('freeze') or c.get('hidden') or c['duration'] < .12:
            return
        stop = c['start'] + c['duration']
    voice = [t for t in doc['tracks'] if t['kind'] == 'audio' and t['clips'] and o.VOICE.search(t.get('name') or '')]
    if not voice or not 1 <= stop <= 600 or abs(max(map(o.tail, voice)) - stop) > .15:
        return
    if not all(any(o.audible(doc, t, c) for c in t['clips']) for t in voice):
        return
    try:
        _, raw = o.small_text(work, o.PROCESSED + '/图形来源.jsonl', {'.jsonl'}, '图形来源')
    except o.Bad:
        return
    book = {}
    for line in raw.splitlines():
        try:
            row = json.loads(line)
            if isinstance(row, dict) and isinstance(row.get('口播卡'), dict):
                book[row['文件']] = row['口播卡']
        except (KeyError, TypeError, ValueError, RecursionError):
            continue
    if all(c.get('media') in book for c in cards):
        return track, cards, voice, book, round(stop, 6)


def zoom(c, cue):
    d = c['duration']
    enter, leave = cue.get('入场'), cue.get('出场')
    if not enter and not leave:
        return []
    # 单子出现下一项时两边都是原尺寸，整张卡不闪黑。
    keys = [[0, 1.032 if enter else 1, 'in_out']]
    if enter:
        keys.append([round(min(.24, d / 4), 6), 1, 'in_out'])
    if leave:
        keys.append([round(d - min(.18, d / 4), 6), 1.014 if enter else 1, 'in_out'])
    return keys + [[d, 1.032 if leave else 1]]


def unchanged_audio(clip, saved):
    # 剪辑页会为没有变速、淡入或淡出的声音补上默认值。
    defaults = dict(speed=1, fade_in=0, fade_out=0)
    return isinstance(saved, dict) and {**defaults, **clip} == {**defaults, **saved}


def prepare(work, name, doc, ctx, flags, *, automatic=False, cancelled=None):
    """命令和窗口共用。返回提示文字或交给 step 的计划，准备时不写时间线。"""
    off = '--off' in flags
    if off and not doc.get(MARK):
        return '没有自动加的字卡效果。'
    if not off and (doc.get(MARK) or (automatic and MARK in doc) or not (ready_set := ready(work, doc))):
        return ''
    revision = doc['revision']
    if not off:
        video, cards, voice, book, end = ready_set
        motion, music, taps = preferences(ctx, flags)
        if not (motion or music or taps):
            return '按要求保留静卡和原声，未加效果。'
        if any(t['kind'] == 'audio' and t not in voice and t['clips'] for t in doc['tracks']):
            music = taps = False
        cue = next((v for v in (book[c['media']] for c in cards) if v.get('垫乐')), {})
        bed = audio(work, cue, '垫乐') if music else None
        tap = audio(work, cue, '换卡') if taps else None
        # 只量片子实际使用的口播，不把音乐或文本当人声。
        target = -18
        sources = {c['media'] for t in voice for c in t['clips']}
        if (bed or tap) and len(sources) <= 2 and all((o.known(doc, s) or {}).get('kind') == 'audio' and
                                                       0 < (o.known(doc, s) or {}).get('duration', 0) <= 600 for s in sources):
            levels, _ = o.measure(work, sources, cancelled)
            rows = o.voice_rows(doc, voice, levels)
            if rows:
                target = min(-15, o.middle([v for _, _, v in rows]))

    def plan(d):
        if d['revision'] != revision or d != doc:
            raise o.Bad('时间线刚改过，未改字卡效果。')
        d = copy.deepcopy(d)
        touched, note = set(), []
        if off:
            prior = d.pop(MARK)
            for t in d['tracks']:
                for c in t['clips'][:]:
                    if c.get('id') not in prior:
                        continue
                    if (t['kind'] == 'audio' and unchanged_audio(c, prior[c['id']]) and
                            re.fullmatch(r'时间线/处理过的素材/字卡_(垫乐|换卡)_[0-9a-f]{16}\.wav', c.get('media', ''))):
                        t['clips'].remove(c)
                    elif t['kind'] == 'video' and prior[c['id']] and (c.get('keys') or {}).get('scale') == prior[c['id']]:
                        del c['keys']['scale']
                        if not c['keys']:
                            del c['keys']
                    else:
                        continue
                    touched.add(t['id'])
            note.append('已撤掉自动加的字卡效果，手改过的声音段和缩放保留。')
            d[MARK] = {}
        else:
            prior = {}
            t = o.track_of(d, video['id'])
            if motion:
                for c in t['clips']:
                    if c.get('keys') or c.get('scale', 1) != 1 or c.get('x') or c.get('y'):
                        continue
                    seq = zoom(c, book[c['media']])
                    if seq:
                        c.update(o.apply_sets('video', c, [('keys', json.dumps({'scale': seq}))]))
                        prior[c['id']] = seq
                        touched.add(t['id'])
                note.append(f'{len(prior)} 段加了缩放关键帧。')

            def lay(title, media, duration, spans, gain):
                if not media or not spans:
                    return
                tid = next(f'a{i}' for i in range(1, len(d['tracks']) + 2) if all(t['id'] != f'a{i}' for t in d['tracks']))
                lane = dict(id=tid, kind='audio', name=title, clips=[], muted=False, hidden=False, locked=False)
                d['tracks'].append(lane)
                o.remember(d, media, dict(kind='audio', width=0, height=0, duration=duration, has_audio=True))
                for start, length in spans:
                    c = dict(id=o.new_id(d), media=media, start=start, duration=length, volume=gain)
                    c['in'] = 0.
                    if duration == 24:
                        if start == 0:
                            c['fade_in'] = min(.6, length / 3)
                        if start + length >= end - .001:
                            c['fade_out'] = min(1., length / 3)
                    o.place(lane, c)
                    prior[c['id']] = dict(c)
                touched.add(tid)
                note.append(f'{tid} 放了{title} {len(spans)} 段，音量 {gain:g}。')
            starts = []
            for c in cards[1:]:
                at = c['start']
                if book[c['media']].get('入场') and (not starts or at - starts[-1][0] >= 1.2):
                    starts.append((at, .12))
            lay('字卡配乐', bed, 24, [(i, min(24, round(end - i, 6))) for i in range(0, int(end) + 1, 24) if end - i > .01],
                round(10 ** ((target - 18 + 21.5) / 20), 5))
            lay('换卡音效', tap, .12, starts, round(10 ** ((target - 15 + 21) / 20), 5))
            if not touched:
                raise o.Bad('没有需要加的字卡效果。')
            d[MARK] = prior
            note.append(f'内置合成声音无需署名。用 cut mix {name} 核口播。撤掉自动效果用 cut cards {name} --off。')
        return dict(what=o.fill('op.set'), tracks=list(touched),   # 剪辑页上看得见的那句照文字表出，不在这里另写
                    apply=lambda _: d, say=lambda _: ''.join(note))
    return plan


def apply(work, name, ctx, flags, *, automatic=False):
    _, rel, path = o.episode(work, name)
    plan = prepare(work, name, o.load_doc(path, rel), ctx, flags, automatic=automatic)
    if not callable(plan):
        return plan
    return o.step(work, o.live.who(ctx, work), name, 'motion', plan)


def command(args, ctx):
    if len(args) < 2 or args[1] in ('help', '--help', '-h') or any(x not in ('--off', '--no-motion', '--no-music', '--no-sfx') for x in args[2:]):
        return USAGE, 0 if len(args) > 1 and args[1] in ('help', '-h', '--help') else 1
    try:
        result = apply(Path(ctx['work']).resolve(), args[1], ctx, args[2:])
        return (result, 0) if result else ('没有可处理的整轨竖屏口播卡或已经处理过。', 0)
    except (o.Bad, o.Noted, OSError, ValueError, KeyError, TypeError, wave.Error, EOFError) as error:
        return f'字卡效果没改成（{type(error).__name__}）。', 1


def after_add(name, out, ctx):
    text, code = out if isinstance(out, tuple) else (out, 0)
    if not code:
        try:
            if not o.inside(Path(ctx['work']).resolve(), o.PROCESSED + '/图形来源.jsonl').is_file():
                return text, code
            result = apply(Path(ctx['work']).resolve(), name, ctx, [], automatic=True)
            if result:
                text += '\n' + result
        except Exception as error:
            text += f'\n素材已放好，字卡效果没加（{type(error).__name__}）。用 cut cards {name} 核对。'
    return text, code
