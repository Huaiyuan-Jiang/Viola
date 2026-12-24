"""交片那一刻软件手里还有、用户该知道的：出片时量到的、后台查到的、对着原片核过还剩的。handover.py 把它们拼成一段，由软件自己在对话里说，
不指望成员转述。只看最后交的这一版，成员改掉了的自然不在里面。

软件认不出是不是有意的，所以只请用户看一眼，不说片子有问题；看得出是有意的（黑底字卡、开头结尾淡入淡出、闪黑转场，角上那样东西是
时间线上另外放的图、字、色块）不说。查到的都说，同一种情况并成一条，几处的秒数写在一起。

against：被成员的回话说反了的那几条（说没有、去掉了、都对上了，软件查到的正相反），交给 core/desk/job.py 退回去请它重看一遍。
"""
import hashlib
import json
import math
import re
from pathlib import Path

from . import audible, delivery_facts, told
from .proof import IMAGE, joined, short, span, visible

EDGE = 1.0         # 开头、结尾这么长（秒）以内的黑，当成淡入淡出；再长的不管贴不贴着头尾都说。和 checks_templates/_剪法.py 的 EDGE_FADE 同一个意思
WHOLE = 0.9        # 黑的占到全片这么多，就是整条全黑：压着字卡也说
UNSPOKEN_LEAST = 2.0   # 有字幕、没有说话声的一截至少这么长才说：句间停顿、字幕多留一小会儿不算
QUIET_LEAST = 1.5  # 空着没有声音的一截至少这么长才说，和出片后量静音用的一样
MOST = 12          # 一条成片最多列几种
TIMES = 6          # 同一种情况最多写出几处的秒数，再多写「等共几处」
WHAT = dict(black='整幅画面是黑的', mostly_black='画面大部分是黑的', one_colour='整幅画面是一个颜色', silence='没有声音（这里没放声音片段，不是说话停顿）',
            retake='听着像同一句话说了两遍', level='声音突然变大或变小', under='原片的声音和解说一起响', unspoken='有字幕，没有说话声', tail='只有画面，没有声音和字幕',
            echo='字卡上的字和字幕几乎一样', boxed='图上框出来的字和这时说的话对不上',
            mark='画面{corners}一直有不动的东西，可能是台标或水印', cutoff='字幕上有「{words}」，声音里没有', slip='原片这里改过口，留下的可能是说错的那遍')
# 清单里的这一种，退回给成员的是哪一句。成员给那一句写了原因，清单就不再念那一处。这里没有的，写没写原因都念：黑的、长度和用户要的不一样的
# 一定要告诉用户（for_user.py 的 KINDS），角上的标、忽大忽小、框的字没有一处一句退回过。
BACK = dict(under='底下还响着原片自己的声音', silence='口播轨空了|只有画面没有口播|没有可出声的口播片段', retake='说了两遍「|两遍起头', unspoken='没有可出声的口播片段', tail='只有画面没有口播',
            echo='同一句要读两遍', cutoff='录音里这几个字被剪掉了', slip='」，录音里紧接着说了')
LONG = '全片长{length}，你要的是「{asked}」'   # 不挂在哪一秒上的
NOTED = '软件查到下面情况，请看一眼，也可能本来就该这样：{rows}。'
COUNTED = dict(wrong='处要改', unsure='处说不准', left='段画面没看')
COMPARED = '对着原片和录音核对过，还剩{left}'
COMPARE = '成片画面和字幕还有剪接处跟原片录音对不对得上'
MEASURE = '有没有黑屏和长时间没声音'   # 出片后没量成时，和后台没查成的几样排在一起说


def when(a, b=None):
    return f'第{short(a)}秒' if b is None or short(a) == short(b) else f'第{short(a)}到{short(b)}秒'


class Row(tuple):
    """清单里的一处：(排在第几秒, 那句话)。kind 是 WHAT 里的哪一种，what 是不带秒数的后半句，to 是到第几秒。"""
    kind, what, to = '', '', None


def row(kind, a, b=None, **words):
    what = WHAT[kind].format(**words)
    out = Row((a, f'{when(a, b)}，{what}'))
    out.kind, out.what, out.to = kind, what, a if b is None else b
    return out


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


def looked(proof, doc, keep=False):
    """出片时照时间线查到的（字卡和字幕同一句、框的字对不上）和后台看到的角上不动的东西。keep：用户说了台标、水印要留着。"""
    found, out = proof.get('findings') if isinstance(proof, dict) else None, []
    pair = lambda p: isinstance(p, (list, tuple)) and len(p) == 2 and all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in p)   # noqa: E731
    for f in found if isinstance(found, list) else []:
        if not isinstance(f, dict) or f.get('kind') not in ('echo', 'boxed', 'mark') or f['kind'] == 'mark' and keep:
            continue
        where = [w for w in (f['where'] if isinstance(f.get('where'), list) else []) if isinstance(w, dict) and isinstance(w.get('spans'), list)]
        for w in where or [dict(spans=[[f.get('at'), f.get('to')]])]:   # 以前的记录没有 where，只有头一处
            corners = [c for c in (w['corners'] if isinstance(w.get('corners'), list) else []) if isinstance(c, str)]
            for a, b in filter(pair, w['spans']):
                left = [c for c in corners if not placed(doc, c, a, b, w.get('media'))]
                if left or not corners:
                    out.append(row(f['kind'], a, b, **(dict(corners='、'.join(left) or '角上') if f['kind'] == 'mark' else {})))
    return out


def placed(doc, corner, a, b, footage):
    """a 到 b 秒，这个角上是不是压着时间线上另外放的图、字、色块（用户自己的角标、水印、边框）：盖到那个角、盖住一半以上的时间就算。
    字幕不算；画面要叠在那份素材上面（轨道排在它后面）才算，垫在下面的看不见。"""
    from . import ops
    try:
        W, H = ((doc.get('canvas') or {}).get(k) or v for k, v in (('width', 1920), ('height', 1080)))
        x0, y0, above = W * 3 / 4 if '右' in corner else 0, H * 4 / 5 if '下' in corner else 0, False
        for t in doc['tracks']:
            if t.get('hidden') is True or t.get('kind') not in ('video', 'text') or t['kind'] == 'text' and '字幕' in str(t.get('name') or ''):
                continue
            for c in t.get('clips') or []:
                media = str(c.get('media') or '')
                if Path(media).name == footage:
                    above = t
                if not visible(c) or not span(c) or min(b, span(c)[1]) - max(a, span(c)[0]) < 0.5 * (b - a):
                    continue
                if t['kind'] == 'text':
                    box = ops.text_rect(doc, c) if str(c.get('text') or '').strip() else None
                elif not above or above is t:
                    continue
                else:
                    size = ops.known(doc, media) or {}
                    box = ops.pic_rect(W, H, c, size.get('width') or W, size.get('height') or H)
                if box and box[0] < x0 + W / 4 and box[2] > x0 and box[1] < y0 + H / 5 and box[3] > y0:
                    return True
    except (KeyError, TypeError, AttributeError, ValueError, ArithmeticError):
        pass
    return False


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


def film(work, scratch, box, proof, total, mute=False, keep=False):
    """一条成片（box 是出它的那个草稿格子）还在的几处，和没查成的几样。回 (清单, [没查成的名目])。keep：用户说了台标、水印要留着。"""
    docs = []
    for part in ('result', 'timeline', 'request'):
        try:
            docs.append(delivery_facts.box_data(box, part + '.json'))
        except (OSError, ValueError, RecursionError):
            docs.append({})
    result, doc, request = docs
    rows, lame = measured(result, doc, total, mute)
    left, stale = compared(work, scratch, Path(str(request.get('file') or '')).stem, doc)
    return rows + heard(proof) + looked(proof, doc, keep) + left, [MEASURE] * lame + [stale] * bool(stale)


def merged(found):
    """同一种情况的几处并成一条：「第a秒、第b到c秒，……」。照头一处的先后排，不挂秒数的排在最后。"""
    kinds = {}
    for x in dict.fromkeys(sorted(found, key=lambda x: x[0])):
        kinds.setdefault(getattr(x, 'what', '') or x[1], []).append(x)
    out = []
    for what, rows in kinds.items():
        if getattr(rows[0], 'what', ''):
            spans = joined((x[0], x.to) for x in rows)
            text = '、'.join(when(a, b) for a, b in spans[:TIMES]) + (f'等共{len(spans)}处' if len(spans) > TIMES else '') + f'，{what}'
        else:
            text = what
        out.append((rows[0][0], text, getattr(rows[0], 'kind', '')))
    return out


def answered(name, x, reasoned):
    """清单里的这一处，成员写过原因没有。reasoned：退回给他、他写了原因的几句（reasons.py 的 excused）。说了两遍的，那边写的是两遍各从第几秒起，只对头一遍。"""
    kind = getattr(x, 'kind', '')
    here = f'{name} {when(x[0]) if kind == "retake" else x[1]}'
    return kind in BACK and any(re.search(BACK[kind], told.first(y)) and told.alike(here, told.first(y), lambda _: {kind}) for y in reasoned)


def listed(films):
    """{成片名: 清单} -> 一句；都空的回空串。"""
    rows = []
    for name, found in films.items():
        found = merged(found)
        keep = sorted(found, key=lambda x: x[0] != math.inf)[:MOST]   # 列不下时留不挂秒数的
        shown = [x[1] for x in found if x in keep]
        if shown:
            rows.append(f'{name} ' + '；'.join(shown) + (f'；另外还有{len(found) - len(shown)}处' if len(found) > len(shown) else ''))
    return NOTED.format(rows='；'.join(rows)) if rows else ''


# 回话说「没有、去掉了、都对上了」，软件查到的正相反，才算说反了，请成员重看。只是提到、已经承认、说的是别处或别的版本、留了余地的都不算。
# 宁可漏：漏掉的那几处，软件自己照样对用户说；误退一次，成员就白多跑一轮。
ABOUT = {k: re.compile(v, re.I) for k, v in dict(
    black=r'黑屏|黑场|黑画面|黑帧|是黑的|全黑', silence=r'没声|没有声音|无声|静音|断声|空白', retake=r'重说|重录|重复|说错|口误|两[遍次]', level=r'音量|响度|声音|人声|忽大忽小',
    under=r'原声|现场声|同期声|人声|原片|一起响|重叠', unspoken=r'字幕', tail=r'片尾|结尾|收尾|空镜', echo=r'字卡', boxed=r'框|标注',
    mark=r'台标|水印|角标|logo|台徽|标识|标志|[左右][上下]角').items()}   # 回话在说哪一种情况
END = r'(?:了|啦|的)?(?=$|[，,、）)：:]|\s(?!\s*\d))'   # 话到这里就说完了；「去掉了噪音」「裁掉了一点」后面还有别的，不算
GAP = r'[^，,没不未无别]{0,8}'
NONE = r'(?<!有)(?:没有?|无)(?:任何|发现|看到|看见|出现|残留|留下|一处|再|其[他它]|别的|别家|原片|电视台|多余|明显|的|了){0,3}'
AFTER = r'(?!的|版|检查|处理|要求|转场|过渡)'   # 「没有水印的那一版」「没有黑屏检查」说的不是成片里没有
GONE = r'(?:去掉|去除|去干净|删掉|删除|删干净|剪掉|剪干净|裁掉|切掉|消掉|清掉|抹掉|删|剪|裁|去)' + END
SOURCE = r'(?:原声|现场声|同期声|背景人声|(?:原片|原视频|素材|现场)[^，,没不未]{0,6}声音?)'
LOGO = r'(?:台标|水印|角标|logo|台徽|(?:电视台|[左右][上下]角)的?(?:标识|标志))'
VOICE = r'(?:声音|旁白|口播|说话|解说|人声)'
DENIED = {k: re.compile('|'.join(v), re.I) for k, v in dict(
    black=(NONE + r'(?:黑屏|黑场|黑画面|黑帧|黑的地方|空画面)' + AFTER, r'(?:黑屏|黑场|黑画面|黑帧)' + GAP + GONE),
    silence=(r'(?:全程|全片|从头到尾)都?有声', r'声音(?:没有?断|不断|连贯)' + END, NONE + r'(?:静音|无声|断声|没声)' + AFTER),
    retake=(r'(?:说错|重说|重录|口误|卡壳|重复的?(?:句子?|话(?!题))|说了?两遍的)' + GAP + GONE, NONE + r'(?:重复的?(?:句子?|话)|重说|口误|说错|说两[遍次])' + AFTER,
            r'每句话?都?只(?:留|说|有)了?一遍', r'没有[一哪]句是?说了?两[遍次]'),
    level=(r'(?:音量|响度|声音|人声)[^，,没不未和跟与]{0,8}(?:一致|统一|平稳|均匀|拉平|稳定)' + END, r'(?:没有?|不会?再?)忽大忽小'),
    under=(SOURCE + GAP + r'(?:关掉|关闭|关|静音|去掉|去除|删掉|消掉|剪掉)' + END, r'(?:原片|原视频)' + GAP + r'静音' + END, SOURCE + r'(?:完全|都|全)*(?:不响|听不[到见]|没有留下)' + END,
           NONE + r'(?:原声|现场声|同期声)' + AFTER, SOURCE + r'不会再?[和跟](?:旁白|解说|口播)(?:一起响|打架|重叠)' + END),
    unspoken=(r'字幕[^，,没不未]{0,4}[和跟与]' + VOICE + r'[^，,没不未的]{0,4}(?:对上|对得上|对齐|同步|一致)' + END, r'每[句条]字幕都有(?:对应的?)?(?:旁白|声音|人声|口播|配音)' + END),
    tail=(r'(?:片尾|结尾|收尾)[^，,没不未]{0,10}(?:一起|同时)(?:停|结束|收)' + END, VOICE + r'(?:说完|结束|停)' + GAP + r'画面[就也](?:停|结束|收)' + END,
          r'(?:片尾|结尾)[^，,没不未]{0,6}(?:多出|多余|空着|空镜)' + GAP + GONE),
    echo=(r'字卡[^，,]{0,6}(?:没有?|不)(?:再|和字幕)*重复(?:字幕)?' + END, r'字卡[和跟]字幕' + GAP + r'错开' + END),
    boxed=(r'(?:框|标注)' + GAP + '[和跟与]' + VOICE + GAP + r'(?:对得上|对上|对应|一致)' + END,),
    mark=(LOGO + GAP + r'(?:推出(?:画面)?|遮住|遮掉|盖住|盖掉|' + GONE + ')' + END, LOGO + r'都?(?:没有了|没了|不见了|看不[到见])' + END, NONE + r'(?:台标|水印|角标|台徽)' + AFTER, r'没有?(?:别家|别人|电视台)的?标' + END, r'(?:角落|四个?角)都?很?干净' + END)).items()}
ABOUT.update(mostly_black=ABOUT['black'], one_colour=re.compile(r'绿屏|纯色|花屏|空画面'))
DENIED.update(mostly_black=DENIED['black'], one_colour=re.compile(NONE + r'(?:绿屏|纯色|花屏|空画面)' + AFTER))   # 说没有黑屏，不等于说没有整幅一个颜色
OWNED = re.compile(r'还[在有会是能留剩响露得和跟]|仍|没(?:有)?(?:能|去|关|推|裁|切|挪|处理|来得及|动|剪|加|改|做|把|配音|旁白)|未能|[去关裁剪]不(?:掉|了|干净)|无法|做不到|(?<!没有)(?<!没)(?<!无)残留|'
                   r'(?<!没有)(?<!没)留(?:着|了|下)|保留|有意|故意|特意|叠着|听得[到见]|看得[到见]|但|不过|可是|只有(?!旁白|解说|人声)|只剩|剩下|除了|拿不准|像是|大部分|基本|尽量')   # 承认了，或者留了余地
OPEN = re.compile(r'上一?[版次]|旧版|参考|原素材|如果|要是|要不要|能不能|是不是|是否|想|可以|需要|建议|下次|打算|准备|可能|应该|(?:另外?|单独)(?:出|存|做)')   # 说的是别的版本、以后的打算、还没定的
PART = re.compile(r'[那这几两三四五]\s*[段处张条个]|开头|片头|片尾|结尾|中间|前半|后半|前面|后面|以[前后]|第[一二三四五六七八九十\d]+[段处张条个句]|别的地方|其余')   # 没写秒数、只说了某一处：对不出是不是同一处
MUSIC = re.compile(r'配乐|音乐|音效|bgm', re.I)
SENTENCE = re.compile(r'[^。；;！!？?\n]+')
CLAUSE = re.compile(r'[^，,]+')
TIMES_IN = re.compile(r'第?\s*\d[\d.:]*\s*(?:秒|分钟?)?\s*(?:(?:到|至|-|~|～)\s*第?\s*\d[\d.:]*\s*(?:分钟?\s*[\d.]+\s*)?)?秒钟?')
FILE = re.compile(r'[^\s，。；、（）()「」]*\.(?:mp4|mov|mkv|webm|m4v|wav|mp3|m4a|srt|png|jpe?g|json|md)\b', re.I)
OTHER = re.compile(r'\.(?:mp4|mov|mkv|webm|m4v)$', re.I)


def here(x, s, seconds):
    return any(x[0] - 1 <= t <= x.to + 1 for t in seconds(s))


def denies(x, lines, seconds):
    """回话是不是把查到的这一处说反了：有一句说没有、去掉了、都对上了，说的正是这里（写了秒数的要落在这一处，写了哪个角的要是这个角，都没写的要说的是整片）。"""
    for s in lines:
        corners = re.findall('[左右][上下]角', s)
        if OPEN.search(s) or x.kind == 'level' and MUSIC.search(s) or x.kind == 'silence' and re.search(SOURCE + '|原片|素材', s) or corners and x.kind == 'mark' and not any(c in x.what for c in corners):
            continue
        for c in CLAUSE.findall(s):
            if DENIED[x.kind].search(TIMES_IN.sub('〇', c)) and (here(x, c, seconds) if seconds(c) else not here(x, s, seconds) and (x.kind == 'tail' or not PART.search(c))):
                return True
    return False


def against(name, found, reply, seconds):
    """这条成片查到的里面，被回话说反了的：[(那一条的话)]，交给 core/desk/job.py 请成员重看一次。seconds：handover.py 认一句话里秒数的那个函数。"""
    lines = []
    for s in SENTENCE.findall(reply or ''):
        films = [f for f in FILE.findall(s) if OTHER.search(f)]
        if not films or name in s:   # 点名说另一条片子的不算
            lines.append(FILE.sub('', s))
    found = [x for x in found if getattr(x, 'kind', '') in DENIED]
    owned = {x.kind for x in found for s in lines if OWNED.search(s) and (ABOUT[x.kind].search(s) or here(x, s, seconds))}   # 这种情况承认过一处的，整种都不退
    return [f'{name} {text}' for _, text, _ in merged([x for x in found if x.kind not in owned and denies(x, lines, seconds)])]
