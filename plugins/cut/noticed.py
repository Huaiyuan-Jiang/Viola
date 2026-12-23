"""交片那一刻软件手里还有、用户该知道的：出片时量到的、后台查到的、对着原片核过还剩的。handover.py 把它们拼成一段，由软件自己在对话里说，
不指望成员转述。只看最后交的这一版，成员改掉了的自然不在里面。

软件认不出是不是有意的，所以只请用户看一眼，不说片子有问题；看得出是有意的（黑底字卡、开头结尾淡入淡出、闪黑转场）不说。
字卡一直不动、字卡和字幕同一句、框的时候不对，这些是给成员看的排版建议，也不说。
"""
import hashlib
import json
import math
from pathlib import Path

from . import audible, delivery_facts
from .proof import IMAGE, short, span, visible

EDGE = 1.0         # 开头、结尾这么长（秒）以内的黑，当成淡入淡出；再长的不管贴不贴着头尾都说。和 checks_templates/_剪法.py 的 EDGE_FADE 同一个意思
WHOLE = 0.9        # 黑的占到全片这么多，就是整条全黑：压着字卡也说
UNSPOKEN_LEAST = 2.0   # 有字幕、没有说话声的一截至少这么长才说：句间停顿、字幕多留一小会儿不算
QUIET_LEAST = 1.5  # 空着没有声音的一截至少这么长才说，和出片后量静音用的一样
MOST = 6           # 一条成片最多列几处
WHAT = dict(black='整幅画面是黑的', mostly_black='画面大部分是黑的', one_colour='整幅画面是一个颜色', silence='没有声音（这里没放声音片段，不是说话停顿）',
            retake='听着像同一句话说了两遍', level='声音突然变大或变小', under='原片的声音和解说一起响', unspoken='有字幕，没有说话声', tail='只有画面，没有声音和字幕',
            review='审片时提过「{say}」')
LONG = '全片长{length}，你要的是「{asked}」'   # 不挂在哪一秒上的
NOTED = '软件查到下面情况，请看一眼，也可能本来就该这样：{rows}。'
COUNTED = dict(wrong='处要改', unsure='处说不准', left='段画面没看')
COMPARED = '对着原片和录音核对过，还剩{left}'
COMPARE = '成片画面和字幕还有剪接处跟原片录音对不对得上'
MEASURE = '有没有黑屏和长时间没声音'   # 出片后没量成时，和后台没查成的几样排在一起说


def when(a, b=None):
    return f'第{short(a)}秒' if b is None or short(a) == short(b) else f'第{short(a)}到{short(b)}秒'


def row(kind, a, b=None, **words):
    """清单里的一处：(排在第几秒, 那句话)。"""
    return a, f'{when(a, b)}，{WHAT[kind].format(**words)}'


def bare(doc, a, b, talk=False):
    """a 到 b 秒，口播轨以外什么声音都没有（画面自带的原声、另放的原声、对白、配乐、音效），也没有任何字。口播轨上有没有声由 audible.py 看过了，所以照它认的轨名跳过。
    talk：只问有没有人说话，配乐和字不管。认不准的当作有，不说。"""
    from . import ops
    try:
        for t in doc['tracks']:
            name = str(t.get('name') or '')
            if audible.VOICE.search(name) and t.get('kind') != 'text' or talk and (t.get('kind') == 'text' or ops.MUSIC.search(name)):
                continue
            for c in t.get('clips') or []:
                here = min(b, c['start'] + c['duration']) - max(a, c['start']) > 0.1
                if here and (visible(c) and t.get('hidden') is not True and str(c.get('text') or '').strip() if t.get('kind') == 'text' else ops.audible(doc, t, c)):
                    return False
        return True
    except (KeyError, TypeError, AttributeError, ValueError):
        return False


def tail(note, a, b):
    """片尾只剩画面的那一截：量静音时多半也列了同一截，并成这一处。"""
    return [r for r in note if not (r[1].endswith(WHAT['silence']) and r[0] >= a - 0.5)] + [row('tail', a, b)]


def spans(got):
    """量到的几段里起止说得通的；没量到、坏了的当没有。"""
    good = lambda v: type(v) in (int, float) and math.isfinite(v)   # noqa: E731
    return [x for x in got if isinstance(x, dict) and good(x.get('from')) and good(x.get('to')) and 0 <= x['from'] < x['to']] if isinstance(got, list) else []


def meant(doc, a, b, total, pictures=False):
    """a 到 b 秒的黑看得出是有意的：开头结尾一小截淡入淡出，在闪黑转场上，或者一半以上的时间压着字卡、纯色块。字幕不算字卡。
    整条全黑的一律不算有意。pictures：量的是大部分黑，图片也算字卡，整条压着字卡的也算有意。"""
    if total and b - a >= WHOLE * total and not pictures:
        return False
    if b <= EDGE or total and a >= total - EDGE:
        return True
    many = lambda x, key: x[key] if isinstance(x, dict) and isinstance(x.get(key), list) else []   # noqa: E731   坏了的当没有
    for t in many(doc, 'tracks'):
        if not isinstance(t, dict) or t.get('hidden') is True or t.get('kind') not in ('video', 'text') or '字幕' in str(t.get('name') or ''):
            continue
        for c in many(t, 'clips'):
            if not visible(c) or not span(c):
                continue
            start, stop = span(c)
            trans = c.get('transition') if isinstance(c.get('transition'), dict) else {}
            wide = trans.get('duration') if type(trans.get('duration')) in (int, float) else 0
            if trans.get('kind') == 'black' and stop - wide <= b and stop + wide >= a and b - a <= 2 * wide + EDGE:
                return True
            card = c.get('solid') or str(c.get('text') or '').strip() or pictures and Path(str(c.get('media') or '')).suffix.lower() in IMAGE
            if card and min(stop, b) - max(start, a) >= 0.5 * (b - a):
                return True
    return False


def measured(result, doc, total, mute=False):
    """出片后量到的几段（result.json 的 measured）。回 (清单, 是不是有哪一遍没量成)。mute：用户要的就是没有声音。"""
    m = result.get('measured') if isinstance(result, dict) else None
    if not isinstance(m, dict):
        return [], False
    out = [row('black', x['from'], x['to']) for x in spans(m.get('black')) if x.get('timeline') != 'content' or not meant(doc, x['from'], x['to'], total)]
    out += [row('mostly_black', x['from'], x['to']) for x in spans(m.get('mostly_black')) if not meant(doc, x['from'], x['to'], total, pictures=True)]
    out += [row('one_colour', x['from'], x['to']) for x in spans(m.get('one_colour'))]
    quiet = spans(m.get('silence'))
    loud = m.get('loudness') if isinstance(m.get('loudness'), dict) else {}
    if not mute and not (loud.get('silent') and all(x.get('timeline') == 'empty' for x in quiet)):   # 一个出声的片段都没有：做成无声的，不是漏了
        holes = [(x['from'], x['to']) for x in quiet if x.get('timeline') == 'empty']
        holes += [(x['from'], x['to']) for q in quiet if q.get('timeline') == 'mixed' for x in spans([dict(zip(('from', 'to'), p)) for p in q.get('empty') or [] if isinstance(p, (list, tuple))])]
        out += [row('silence', a, b) for a, b in holes if b - a >= QUIET_LEAST - 1e-6]   # 有声音片段、只是说话停顿的不说
    return out, bool(m.get('error')) or any(m.get(k, ()) is None for k in ('black', 'mostly_black', 'one_colour', 'silence'))


def heard(proof):
    """后台听到的：同一句说了两遍、前后声音大小差很多。"""
    found = proof.get('findings') if isinstance(proof, dict) else None
    good = lambda v: type(v) in (int, float) and math.isfinite(v) and v >= 0   # noqa: E731
    return [row(f['kind'], f['at'], f['to'] if f['kind'] == 'retake' and good(f.get('to')) else None)
            for f in (found if isinstance(found, list) else []) if isinstance(f, dict) and f.get('kind') in ('retake', 'level') and good(f.get('at'))]


def compared(work, scratch, episode, doc):
    """reel edit check 对着原片和录音核过、这一版还剩的（它记在草稿区 reel/check-*.json）。回 (清单, 没核的那一样)；没核过、不是用它排的回空。"""
    try:
        path = Path(work) / scratch / 'reel' / ('check-' + hashlib.sha256(episode.encode()).hexdigest()[:14] + '.json')
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 8 << 20:
            return [], ''
        known = json.loads(path.read_text('utf-8'))
        size = [(doc.get('canvas') or {}).get(k) for k in ('fps', 'width', 'height')]
        if known.get('stamp') != hashlib.sha256(json.dumps([doc.get('tracks'), size], ensure_ascii=False, sort_keys=True).encode()).hexdigest():
            return [], COMPARE
        left = [f'{known[k]}{words}' for k, words in COUNTED.items() if type(known.get(k)) is int and known[k] > 0]
        return [(math.inf, COMPARED.format(left='、'.join(left)))] if left else [], COMPARE if known.get('missed') else ''
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return [], ''


def film(work, scratch, box, proof, total, mute=False):
    """一条成片（box 是出它的那个草稿格子）还在的几处，和没查成的几样。回 (清单, [没查成的名目])。"""
    docs = []
    for part in ('result', 'timeline', 'request'):
        try:
            docs.append(delivery_facts.box_data(box, part + '.json'))
        except (OSError, ValueError, RecursionError):
            docs.append({})
    result, doc, request = docs
    rows, lame = measured(result, doc, total, mute)
    left, stale = compared(work, scratch, Path(str(request.get('file') or '')).stem, doc)
    return rows + heard(proof) + left, [MEASURE] * lame + [stale] * bool(stale)


def listed(films):
    """{成片名: 清单} -> 一句；都空的回空串。"""
    rows = []
    for name, found in films.items():
        found = list(dict.fromkeys(sorted(found, key=lambda x: x[0])))
        whole = [text for at, text in found if at == math.inf]   # 不挂在哪一秒上的排在后面，列不下时也留着
        timed = [text for at, text in found if at != math.inf]
        shown = timed[:max(0, MOST - len(whole))] + whole
        if shown:
            rows.append(f'{name} ' + '；'.join(shown) + (f'；另外还有{len(found) - len(shown)}处' if len(found) > len(shown) else ''))
    return NOTED.format(rows='；'.join(rows)) if rows else ''
