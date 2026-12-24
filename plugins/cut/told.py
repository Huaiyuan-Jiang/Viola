"""交片时还欠着的几处和没核成的几处，收尾对用户怎么说。reasons.py 的 closing 收完账，拿这里的 closing 写成话。

没写原因的都说。写了原因的，只说 for_user.py 的 KINDS 里那几类，带上成员的原话，一字不动；别的只留在记录里。对不对由用户定。
每处一行，先说第几秒，再说什么事；同一种毛病合成一行，写共几处；「露出」的每处都念（together）。那几类排在前面，一种都不漏；别的最多念三种，剩下的报个数。只有一条成片的不念文件名。

没核成的说清是哪一类、请用户看或者听第几秒，同一类并在一起。同一处软件只说一遍：对话里说过的，不再请用户看；已经请用户看的，不再说没核成。
退回给成员看的句子只拿来认是哪一处，一个字都不念给用户听：念的是 for_user.py 里另配的一句，没配到的只说第几秒、哪一样东西。
"""
import re

from . import for_user, raw_kept

ASKED = '这次交片有 {n} 处，请你看一眼：\n{lines}\n哪里要改，直接跟成员说。'
ALIKE = '，这样的一共 {n} 处'
WHY = '成员说：{all}。'
MORE = '另外还有 {n} 处细节没列出来。想看全部，跟成员说一句「都列出来」就行。'
LITTLE = 3     # 不在 KINDS 里的，最多念这么多种
BARED, ALOUD = '打码或去掉的地方可能又露出来了', 6   # 「露出」的，for_user.py 没配到句子时这样说；一处一行最多写几处，再多写成一句，秒数照样全列出来
QUIET = ('', '看着办', for_user.NEVER)   # 写了原因就只留在记录里的
RAW = re.compile(rf'^(.*(?:{raw_kept.RAW}|{raw_kept.OLDER}))。成员写的原因：「(.*)」。$', re.M)   # 出片前那一道让它照出的，软件在对话里已经带着原因说过（raw_kept.py）
NOT_SURE = '有 {n} 处软件没法核对，不是查出问题。请你{looks}。'   # 几条片子的，一条一句，前面加「在 某某.mp4 里，」
BACK = '交片核对有 {n} 处还要处理（{place}），已请成员改好、补齐或照实说。'   # 退回给成员时，进度里的一句
HALF = 0.5     # 句子里的秒数四舍五入差出来的（秒）
NEAR = 1.5     # 软件两次量的秒数差这么多（秒）以内，算说的是同一处

STOP = r'/\\，。；、：:（）()「」《》`*\n'   # 这些字不会在片名里；反引号和星号是成员写回话时加的格式
ROUND = r'[（(][^（）()\n]*[）)]'            # 片（竖版）.mp4：成对的括号可以在片名里
FILM = re.compile(rf'(?:(?<![^{STOP}])(?=\S)(?:(?!第\s*[\d.]+\s*(?:到|至|秒))[^{STOP}]|{ROUND}){{1,255}}?|(?:[^\s{STOP}]|{ROUND}){{1,255}})\.(?:mp4|mov|mkv|webm|m4v)(?![a-z0-9])', re.I)   # 一句开头的片名，中间可以有空格；文件名最长 255 个字
FILE = re.compile(rf'[^\s{STOP}]{{1,255}}\.[a-z][a-z0-9]{{1,4}}(?![a-z0-9])', re.I)
TOPICS = {  # 一处在说哪一类事
    '声音': r'口播|旁白|解说|配音|原声|人声|声音|没声|说话|开口|音轨|响度|音量|停顿|空档|重说|重录|口误|说错|两遍|录音',
    '字幕': r'字幕|错字|别字|错别字|srt',
    '画面': r'画面|镜头|黑屏|黑场|特写|转场|定格|空镜|封面|跳接|推拉',
    '字卡': r'字卡|标题|重点字|标注|框',
    '标识': r'台标|水印|角标|logo|台徽|[左右][上下]角',
    '片长': r'片长|时长|总长',
    '配乐': r'配乐|音乐|音效|bgm',
    '文稿': r'原稿|文稿|台词|稿子',
}
TOPICS = {k: re.compile(v, re.I) for k, v in TOPICS.items()}
# 是什么毛病。同一秒的旁白和画面可以各有各的事，要请用户确认的，秒数和哪一类都一样还不算同一处。认不出是什么毛病的，照样请用户确认。
MATTERS = [re.compile(x) for x in (
    r'空了|空着|空档|没有说话声|没有?声音|没有?人声', r'黑', r'一起响|底下还响|同时在说', r'错字|错别字|有错|写错|不一致|不一样|不符', r'停着没动|静止|一直没动',
    r'跳了|跳切|跳接', r'两遍|重说|重复|几乎一样', r'响度|音量|忽大忽小', r'台标|水印|角标')]

DOUBT = re.compile(r'^未核(?!。审片回复).*?(?:第 ?|(?=[\d.]+ 到 [\d.]+ 秒 的「))(\d+(?:[.]\d+)?)(?: ?到 ?(\d+(?:[.]\d+)?))? ?秒')   # 没核成、又指得出第几秒的
SORTS = (('审片', '看', ''), ('字幕|[.]srt', '看', '字幕'), ('片长|时长', '看', ''), ('口播|旁白|原声|响度|音源|音轨|配音', '听', '声音'),
         ('画面|黑屏|镜头|封面|遮脸', '看', '画面'), ('稿|台词|原句', '看', '文案'))   # 没核成的是哪一类：(软件的句子里这样写, 请用户看还是听, 看什么)
MOST = 6       # 同一类最多写出几处的秒数
UNCHECKED = re.compile(r'未核|没核|[没无]法(?:核|确[定认])|读不[出到了]')   # 软件自己没核成，不是查出了问题

NUMBER = r'\d+(?:\.\d+)?'
SPAN = re.compile(rf'(第\s*)?({NUMBER})\s*(?:秒\s*)?(?:(?:到|至|-|~|～|—|–)\s*(?:第\s*)?({NUMBER})\s*)?秒')
ITEM = rf'{NUMBER}(?:\s*(?:到|至|-|~|～|—|–)\s*{NUMBER})?'
LISTED = re.compile(rf'第\s*({ITEM}(?:\s*[、和及]\s*(?:第\s*)?{ITEM})+)…?\s*秒')   # 第 10.1 到 11.6、20 到 24.5 秒：几处并着写，只有最后一处带「秒」
WHEN = re.compile(rf'第\s*{ITEM}(?:\s*、\s*(?:第\s*)?{ITEM})*\s*秒(?:、第\s*{ITEM}(?:\s*、\s*(?:第\s*)?{ITEM})*\s*秒)*')   # 一句里连着写的几处秒数
SOURCE = re.compile(r'(?:原录音|录音|原素材|素材|原视频|原片)(?:里|的|中)?\s*(?:大约|约|从)?\s*$')   # 紧跟着的秒数是素材的，不是成片的


def plain(text):
    """去掉文件名，并着写的几处一处一个「秒」。"""
    text = FILE.sub(' ', FILM.sub(' ', text))
    return LISTED.sub(lambda m: '、'.join(f'第 {x} 秒' for x in re.findall(ITEM, m[1])), text)


def exact(text):
    """说得准是成片第几秒的：[(起, 止)]。「留了 4 秒」「原录音第 4 秒」不算。"""
    return [(float(m[2]), float(m[3] or m[2])) for m in SPAN.finditer(text) if (m[1] or m[3]) and not SOURCE.search(text[:m.start()])]


def places(left):
    """一条一处。合成一组退回的，开头那句是写给成员的，不带。"""
    return [y for x in left for y in re.findall(r'^- (.+)', x, re.M) or [x]]


def first(place):
    """第一句，引号里的句号不断开。开头的「未核。」这几样不算一句。"""
    return re.match(r'(?:「[^」]*」|[^。\n])*', re.sub(r'^(?:未核|必须改尚未复核|待审片员裁定|两轮没谈拢)。\s*', '', place))[0]


def sort(place):
    """是哪一种毛病：for_user.py 认得出的认那一种，认不出的认第一句去掉片名、数字和引号里的字以后剩下的。"""
    return for_user.known(place)[0] or re.sub(r'「[^」]*」|\d+(?:\.\d+)?|\s', '', FILM.sub('', first(place)))


def topics(text):
    return {k for k, v in TOPICS.items() if v.search(text)}


def matters(text):
    return {i for i, kind in enumerate(MATTERS) if kind.search(text)}


def alike(one, other, kinds):
    """两句说的是同一处：片名一字不差，起止都差不多，是同一类事。kinds 认是哪一类事。有一样说不准就不算，宁可多说一遍。"""
    if not set(FILM.findall(one)) & set(FILM.findall(other)):
        return False
    one, other = plain(one), plain(other)
    ours, theirs = exact(one), exact(other)
    return bool(ours and kinds(one) & kinds(other)) and all(any(abs(a - c) <= NEAR and abs(b - d) <= NEAR for c, d in theirs) for a, b in ours)


def rows(said):
    """对话里软件已经说过的，一处一条。一条片子的几处连着说的，后面几条补上片名。"""
    out = []
    for text in said:
        film = ''
        for row in re.split('[：；。\n]', RAW.sub(r'\1', text)):   # 成员写的原因不是软件说的，里面提到的几处不算说过
            film = next(iter(FILM.findall(row)), film)
            out.append(row if FILM.search(row) else f'{film} {row}')
    return out


def when(spots, most=MOST):
    out = '、'.join(f'第 {a:g} 秒' if a == b else f'第 {a:g} 到 {b:g} 秒' for a, b in spots[:most])
    return out + (f'等 {len(spots)} 处' if len(spots) > most else '')


def together(facts, most=ALOUD):
    """「露出」的几处，每处都念：[(要念的一句, 说的是哪几处, 算几处)]。facts：[(那一处, 对用户说的事实)]。
    同一条片子的同一句话，挨着的几秒并成一段，一段一行；超过 most 段的写成一句，秒数全列出来。没写第几秒的照念。"""
    kinds, out = {}, []
    for place, fact in facts:
        film = FILM.search(fact)
        at = WHEN.search(fact, film.end() if film else 0)
        at = None if at and fact[at.end():].lstrip().startswith('等') else at   # 「等 8 处」：没写全的不拆
        kinds.setdefault((fact[:at.start()], fact[at.end():]) if at else (fact, ''), []).append((place, exact(plain(at[0])) if at else []))
    for (head, tail), some in kinds.items():
        parts = []
        for a, b, place in sorted((a, b, place) for place, spots in some for a, b in spots):
            if parts and a - parts[-1][1] <= NEAR:
                parts[-1] = [parts[-1][0], max(b, parts[-1][1]), [*parts[-1][2], place]]
            else:
                parts.append([a, b, [place]])
        if 0 < len(parts) <= most:
            out += [(head + when([(a, b)]) + tail, had, 1) for a, b, had in parts]
        else:
            out.append((head + when([(a, b) for a, b, _ in parts], len(parts)) + tail, [place for place, _ in some], len(parts) or 1))
    return out


def kind_of(text):
    """是哪一类：(看还是听, 看什么)。片名里的字不算。"""
    bare = FILM.sub('', text)
    return next(((verb, what) for words, verb, what in SORTS if re.search(words, bare)), ('看', ''))


def unsure(found, shown=()):
    """软件自己说没核成、又指得出第几秒的，说成一句；没有的回空。查出了错的不在这里说。shown：已经对用户说过的几处，同一处不再说。"""
    films = {}   # 片名 -> {(看还是听, 看什么): [第几秒]}
    for text in found:
        at = DOUBT.search(text)
        if not at or any(alike(text, x, topics) for x in shown):
            continue
        film = next(iter(FILM.findall(text)), '')
        spots = films.setdefault(film, {}).setdefault(kind_of(text), [])
        spot = tuple(round(float(x), 1) for x in (at[1], at[2] or at[1]))
        if spot not in spots:
            spots.append(spot)
    out = ''
    for film, kinds in films.items():
        looks = '，'.join(f'{verb}一下{when(spots)}' + (f'的{what}' if what else '') for (verb, what), spots in kinds.items())
        out += f'在 {film} 里，' if film and len(films) > 1 else ''   # 只有一条片子的不提片名
        out += NOT_SURE.format(n=sum(map(len, kinds.values())), looks=looks)
    return out


def for_the_user(place, settled=(), kind=''):
    """欠着的一处，对用户说的事实。settled：本来就是写给用户看的几句，照念。没配到的只说是哪条片子、第几秒、哪一样东西；kind 是「露出」的，说可能又露出来了。"""
    if place in settled:
        return first(place)   # 后面接着的是叮嘱成员怎么改
    if known := for_user.phrase(place):
        return known
    here = first(place)
    film, spots = next(iter(FILM.findall(here)), ''), exact(plain(here))
    what = kind_of(here)[1]
    if kind == '露出':
        return ' '.join(filter(None, (film, when([tuple(round(x, 1) for x in s) for s in spots], len(spots))))) + f'，{BARED}' if spots else f'{film + " " if film else "成片"}里{BARED}'
    if spots:
        return ' '.join(filter(None, (film, when([tuple(round(x, 1) for x in s) for s in spots])))) + (f'的{what}' if what else '') + '，软件拿不准对不对'
    return (f'{film} 的{what}' if what else f'{film} ') + '有一处软件说不准在第几秒' if film else '有一处软件说不清在哪里'


def unproved(place):
    """没核成的，和看片的成员提的：都不是软件查出来的问题。"""
    return place.startswith('未核') or bool(UNCHECKED.search(first(place))) or for_user.known(place)[1] == '审片员提的'


def nameless(fact, films):
    """只有一条成片：不念文件名，叫「成片」；后面跟着第几秒的，「成片」也不用说。它的字幕文件也一样。films：那条成片的文件名，改过几版的可以有几个。"""
    folder, alone = r'(?:^(?:导出|交付|后期)/(?:[^，。；：「」]*/)?|[^\s，。；：「」]*/)?', r'(?<![^\s/，。；：「」《》（）])'
    for name in films if not fact.startswith('成员在回话里') else ():   # 那几句说的就是文件名
        stem = re.escape(name.rsplit('.', 1)[0])
        fact = re.sub(rf' ?{folder}{alone}(?:{re.escape(name)}|{stem}\.(?:srt|ass|vtt)) ?(?=第 ?\d)', '', fact)
        fact = re.sub(rf' ?{folder}{alone}{re.escape(name)} ?', '' if '这个成片' in fact else '成片', fact)
    return fact


def sent_back(found):
    """退回给成员时对用户说的。查出对不上的一句，没核成的另一句，各数各的，各写头一处：没核成的不能算进对不上的数里。"""
    apart = {False: [], True: []}
    for place in places(found):
        apart[unproved(place)].append(place)
    return ''.join(BACK.format(n=len(some), place=for_the_user(some[0])) for some in apart.values() if some)


def plainly(left, settled=()):
    """欠着的每一处各一句，只说事实。"""
    return [for_the_user(place, settled) for place in places(left)]


def closing(left, unchecked=(), said=(), settled=(), whys=None, kinds=None, films=()):
    """收尾对用户说的。left：请他看的那几处，一处一行；spoke：里面念了的是哪几处；unsure：没核成的那一句。没有的是空的。
    every：合起来说了、没列出来的时候，一处一行的全份，用户说「都列出来」时成员照着列。
    unchecked：没核成、成员也改不了的几句。said：这次在对话里已经对用户说的几句。settled：left 里本来就写给用户看的几句。
    whys：成员写了原因的几处 {那一处: [原因]}。kinds：{那一处: 类}。films：这次只有一条成片的，它的文件名；有几条的是空的。"""
    told, whys, kinds, groups = rows(said), whys or {}, kinds or {}, {}
    loud = lambda x: kinds.get(x, '') not in QUIET   # noqa: E731
    rank = lambda x: (for_user.KINDS.index(kinds[x]) if kinds.get(x) in for_user.KINDS else len(for_user.KINDS)) if loud(x) else len(for_user.KINDS) + 1   # noqa: E731
    owed = [x for x in places(left) if kinds.get(x) != for_user.NEVER and (x not in whys or loud(x)) and not any(alike(first(x), y, matters) for y in told)]
    bared = [(x, for_the_user(x, settled, '露出')) for x in owed if kinds.get(x) == '露出']
    for x in sorted((x for x in owed if kinds.get(x) != '露出'), key=rank):
        groups.setdefault((rank(x), x if x in settled and not FILM.search(first(x)) else sort(x), for_user.known(x)[2] if kinds.get(x) == '审片员提的' or '{items}' in sort(x) else ''), []).append(x)   # 看片的人提的，一句一件事；说好要交的，一样一行
    rest = [k for k in groups if k[0] > len(for_user.KINDS)][LITTLE:]
    def line(fact, some, more=''):
        given = ''.join(f'「{w}」' for w in dict.fromkeys(w for x in some for w in whys.get(x, [])))
        return f'- {nameless(fact, films)}{more}。{WHY.format(all=given) * bool(given)}'
    aloud = together(bared)
    lines, spoke, n = [line(fact, some) for fact, some, _ in aloud], [x for x, _ in bared], sum(k for *_, k in aloud) + len(owed) - len(bared)
    for key, some in groups.items():
        if key not in rest:
            lines.append(line(for_the_user(some[0], settled), some, ALIKE.format(n=len(some)) * (len(some) > 1)))
            spoke += some
    every = [line(fact, some) for fact, some, _ in together(bared, n)] + [line(for_the_user(x, settled), [x]) for some in groups.values() for x in some] if n > len(lines) else []
    if rest:
        lines.append(MORE.format(n=sum(len(groups[k]) for k in rest)))
    return dict(left=ASKED.format(n=n, lines='\n'.join(lines)) if owed else '', spoke=spoke, every=every, unsure=unsure(unchecked, [*told, *map(first, spoke)]))
