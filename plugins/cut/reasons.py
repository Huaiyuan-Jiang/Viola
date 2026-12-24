"""退回给成员的几处，一处一个号。成员单起一行写「照样出 1：原因」，那一处就放行，跟着项目记。desk_side.py 的 numbered、stood、closing、once 就是这里的。

软件只认号。原因写了什么、说了第几秒，都不看，冒号后面有字就算写了，原话照记。拿掉的只有那一行，回话里别的字一个不动。
号只管这一件活里的这一次对应。以后还退不退、说不说，看那一处本身：哪一集、哪一样毛病、那几秒放着什么。前面剪短了，那一处整个往前挪，不算变过；
那几秒的画面、声音、字幕有一样改了，就是新的一处。用户在这件活里自己提到那几秒，也重新算。记不成、读不出，都当没记，不挡交片。
"""
import functools
import hashlib
import json
import os
import re
import threading
import time
import unicodedata
from pathlib import Path

from . import for_user, told

KEPT, MOST = '照样出.json', 1000
WAITING = '还没说的.json'   # 成员之间的活查到的、必须告诉用户的几处：等问它的那一位收尾时一起说
EDGE = 0.15        # 句子里的秒数只写到小数点后一位：挨着边的一段不算在那几秒里
MUSIC = re.compile(r'配乐|音乐|bgm|music', re.I)
VERSION = re.compile(r'(?:[_\-\s]*(?:v\d+|(?<!\d)(?:360|480|540|720|1080|1440|2160)p))+$', re.I)   # 片_v2、片_v1_480p：都是「片」；漫画_120p 说的是页数，不去
CLOCK = re.compile(r'(?<![\d:])(\d{1,2}):(\d\d(?:\.\d+)?)(?![\d:])')
MINUTES = re.compile(r'(\d+)\s*分(?:钟)?\s*(\d+(?:\.\d+)?)(?=\s*秒)')
POINT = re.compile(r'(\d+(?:\.\d+)?)\s*秒(?=处|的时候|那|这|左右|前后|起|开始|，|,|：|:|的|〔)')
LOG = re.compile(r'交付记录|\.(?:py|cmd|exe)$')   # 不是交的文稿
LOCK = threading.Lock()
UNLISTED = '上一件活交片以后，软件在对话里请用户看 {n} 处，有的合在一起说了，没有一处一处都列出来。用户想看全部（比如说一句「都列出来」），就把下面几行照原样、一行不少地列给他，不用重新核对，不用再出片。用户没提就不用管。\n{lines}'

LEAD = ' \t\r　>*#·•-_`~「“"'   # 成员写回话时，行首加的格式
MARK = re.compile(r'(全部|全都|都)?\s*照样出\s*([^:：∶]{0,99})[:：∶](.*)', re.S)
TURN = re.compile(r'(?<=[\s；;。，,、])(?=(?:全部|全都|都)?照样出(?:[^:：∶]{0,99}[:：∶]|\s*(?:第\s*)?\d))|(?:(?<=[；;。，,])|(?<=[；;。，,]\s))(?=第\s*\d[^，。；;：:∶]{0,30}照样出)')   # 一行里接着又写了一处
LIST = r'\d{1,3}(?:\s*(?:[、和及与跟/]|到|至|[-~—–]|[，,](?=\s*\d{1,3}\s*[，,、。；;]))\s*第?\s*\d{1,3})*'   # 1、3；1 到 3；1，3，
WHY = r'(?!第?\s*\d|[号个条处项张段秒分帧字行句集版遍次层天年月点倍种类份首%％])(\S.*)'   # 接着是数，或者是「个、秒」这些的，前面那个数不是号
PLAIN = re.compile(rf'照样出\s*(第)?\s*({LIST})\s*([号个条处项])?(?:\s*[，,。；;—–-]+\s*|\s+){WHY}', re.S)   # 号后面没写冒号的
AHEAD = re.compile(rf'(第)\s*({LIST})\s*([号个条处项])?\s*[:：∶]?\s*照样出(?:\s*[:：∶，,。；;—–-]+\s*|\s+){WHY}', re.S)   # 号写在前面的：第 1 处照样出：原因
NUMBERS = re.compile(r'(\d{1,4})(?:\s*(?:到|至|[-~—–])\s*第?\s*(\d{1,4}))?')   # 1、3 或者 1 到 3
AROUND = re.compile(r'编号|全部|全都|所有|[第处条号项个和及与跟都\s、,;.。/#*_`()\[\]【】]')   # 号的前后可以有这些；还有别的字的，不是在写号


def written(why):
    """写了原因没有：有字就算，不看写的是什么。"""
    return bool(re.search(r'[^\W_]', why or ''))


def one(piece, count):
    """一处「照样出」写的是 (几号, 原因)；不是在写号的回 None。「2 条」「2 个」说的是有几条，不是 2 号，写成「第 2 条」才是。拿不准的不认，那几处会告诉用户。"""
    m = MARK.fullmatch(piece)
    head = unicodedata.normalize('NFKC', m[2]) if m else ''
    found, every = NUMBERS.findall(head), bool(m and (m[1] or re.search('全|都|所有', head)))
    if m and count and not AROUND.sub('', NUMBERS.sub('', head)) and (found or every or count == 1) and not (count > 1 and re.fullmatch(r'\s*\d+\s*[个条处项]\s*', head)):
        numbers = [n for a, b in found for n in range(int(a), min(int(b or a), count) + 1) if 1 <= n <= count] or [1] * (not found and not every)
        return (numbers, m[3]) if numbers or every and not found else None
    m = PLAIN.fullmatch(piece) or AHEAD.fullmatch(piece)
    found = [(int(a), int(b or a)) for a, b in NUMBERS.findall(m[2])] if m else []
    if not m or not all(1 <= a <= b <= count for a, b in found) or count > 1 and m[2].isdecimal() and not m[1] and (m[3] or '号') != '号':
        return None
    return [n for a, b in found for n in range(a, b + 1)], m[4]


def marked(row, count):
    """这一行写的是哪几处照样出：[(几号, 原因)]，几号是空的说的是全部。count：退回过几处。不是这样写的，或者没有这个号的，回空的，那一行留给用户看。
    只退了一处的，不写号也知道说的是它。"""
    bare = re.sub(r'^\d{1,3}\s*[.、)）]\s*', '', row.lstrip(LEAD)).lstrip(LEAD)
    bare = re.sub(rf'^(全部|全都|都|第\s*{LIST}\s*[号个条处项]?)\s+(?=照样出)', r'\1', bare)
    if '照样出' not in bare[:12] and not AHEAD.match(bare):
        return []
    out, quoted = [], row[:len(row) - len(bare)]
    for piece in TURN.split(bare):
        if got := one(piece, count):
            out.append(got)
        elif not out:
            return []
        else:   # 原因里提到的「照样出」，还是前一处的原因
            out[-1] = out[-1][0], out[-1][1] + piece
    around = ''.join(set(quoted) & set('*_`'))   # 整行包着的，去掉尾巴上那几个；原因自己带的不动
    tidy = lambda why: re.sub('[」”"]$' if re.search('[「“"]', quoted) else '(?!)', '', why.strip().strip(around).strip() if around else why.strip())   # noqa: E731
    return [(numbers, tidy(why)) for numbers, why in out]


def heard(replies):
    """{几号: [原因]}。replies：[(写这一次回话的时候退回过几处, 回话)]，退回以后每一次都算，后来又写过的按后来的。"""
    out = {}
    for count, reply in replies:
        every, each = [], {}
        for numbers, why in (x for row in (reply or '').split('\n') for x in marked(row, count) if written(x[1])):
            for n in numbers:
                each.setdefault(n, []).append(why)
            every += [why] * (not numbers)
        out.update({n: every for n in range(1, count + 1)} if every else {})
        out.update(each)
    return out


def excused(work, scratch, job, reply, found, names):
    """成员写过原因的几处，一处一句：这次回话里写了它的号的，和以前的活里写过、那几秒没变的。软件自己在对话里列的那份清单，不再拿它们问用户（noticed.py 的 answered）。
    found：这会儿要退回的几条；names：这次的几条成片。KINDS 里的几类（看片的成员提的、露出来的这些）写了原因也不算：一定要告诉用户。"""
    home = Path(work) / ('.creator/headless' if 'headless' in Path(scratch).parts else '.creator')
    try:
        sent = json.loads((home / 'jobs' / str(job) / '交片核对.json').read_text(encoding='utf-8'))
        places = {p['n']: p['said'] for one in sent for p in one['places']}
    except (OSError, ValueError, TypeError, KeyError, RecursionError):   # 这件活还没退回过
        places = {}
    now, old, films = [places.get(n, '') for n in heard([(len(places), reply)])], [r for r in kept(home) if r['why']], Films(work, scratch)
    again = lambda rows: [text.replace(named(text), name, 1) for name in names for episode, text in rows if episode == films(name)['episode']]   # noqa: E731   说的是上一版的，换成这一版的片名去对
    before = [x for item in found for x in lines_of(item)] + again([(r['film'], r['text']) for r in old]) if old else []   # 别的插件查出来的，found 里没有，拿记着的那句去对
    given = [*now, *again([(films(x)['episode'], x) for x in now]), *(x for x in before if all(any(same(r, spot) for r in old) for spot in spots(films, x)))]
    return [x for x in dict.fromkeys(given) if for_user.known(x)[1] not in for_user.KINDS]


def cleaned(reply, count):
    """给用户看的回话：写了号的那几行拿掉，记录里有。别的一个字不动。整段只有这几行的照原样留着，不给用户一片空白。没写冒号又提到哪个文件的，可能也是说给用户听的，留着。"""
    rows, out, gap = (reply or '').split('\n'), [], False
    for row in rows:
        got = marked(row, count)
        if got and (not told.FILE.search(row) or row[:row.find(got[0][1])].rstrip(LEAD).endswith(('：', ':', '∶'))):
            gap = not out or not out[-1].strip()   # 上下都是空行的，少留一行
            continue
        out += [row] if row.strip() or not gap else []
        gap = False
    return reply if len(out) == len(rows) or not ''.join(out).strip() else '\n'.join(out).rstrip('\n')


def kept(home, file=KEPT):
    """这个项目记过的几处；没有、读不出、写坏了的都是空的。"""
    try:
        rows = json.loads((Path(home) / file).read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return []
    return [r for r in rows if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ('film', 'text', 'why'))] if isinstance(rows, list) else []


def keep(home, rows, file=KEPT):
    """记成了没有。"""
    path = Path(home) / file
    spare = path.with_name(f'{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    try:
        if path.is_symlink():
            return False
        spare.write_text(json.dumps(rows[-MOST:], ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(spare, path)
        return True
    except OSError:
        spare.unlink(missing_ok=True)
        return False


class Films:
    """说到的片子，按那句话找：是哪一集，那次出片的时间线，片子文件。一次只读一遍。"""

    def __init__(self, work, scratch):
        self.work, self.scratch, self.seen = Path(work), scratch, {}

    def __call__(self, text):
        name, here = named(text), told.first(text)
        path = here[:here.find(name) + len(name)] if '/' in here[:here.find(name)] else ''   # 句子开头写着在哪个文件夹的：后期/编号/成片.mp4
        if (name, path) not in self.seen:
            self.seen[name, path] = self.look(name, path)
        return self.seen[name, path]

    def look(self, name, path):
        from . import delivery_facts, handover
        episode, doc = VERSION.sub('', Path(name).stem) or name, None
        found = [p for top in ('导出', '交付') for p in (self.work / top).rglob('*') if p.name == name and p.is_file()] if name else []
        film = max(found, key=lambda p: p.stat().st_mtime, default=None)
        try:
            if path and not path.startswith(('导出/', '交付/')) and (self.work / path).is_file():
                film, episode = self.work / path, VERSION.sub('', path.rsplit('.', 1)[0])
        except (OSError, ValueError):
            pass
        box = handover.proof_of(self.work, self.scratch, film, 0)[0] if film else None
        for file in ('request.json', 'timeline.json') if box else ():
            try:
                got = delivery_facts.box_data(box, file)
            except (OSError, ValueError, RecursionError):
                continue
            if file == 'request.json' and isinstance(got.get('file'), str) and got['file'].endswith('.json'):
                episode = Path(got['file']).stem
            elif file == 'timeline.json' and isinstance(got.get('tracks'), list):
                doc = got
        info = film.stat() if film else None
        return dict(name=name, episode=episode, doc=doc, stamp=f'{info.st_size}|{info.st_mtime_ns}' if info else '', at=info.st_mtime if info else 0)

    def there(self, film, span, music):
        """那几秒放着什么：[[哪种轨, 这一段的指纹, 那一处在这一段的第几秒, 放的是哪份素材、哪几个字]]。没有时间线的，认片子文件本身；连文件都没有的是空的。"""
        a, b = span
        if film['doc'] is None:
            return [['film', film['stamp'], a, '']] if film['stamp'] else []
        out, low, high = [], a + EDGE, max(a + EDGE, b - EDGE)
        sha = lambda one: hashlib.sha1(json.dumps(one, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:16]   # noqa: E731
        for t in film['doc']['tracks']:
            if t.get('hidden') or not music and t.get('kind') == 'audio' and MUSIC.search(str(t.get('name') or '')):   # 配乐一条铺到底，和那一处无关的不算
                continue
            lane = {k: v for k, v in t.items() if k not in ('clips', 'id')}
            for c in t['clips']:
                if c['start'] <= high and c['start'] + c['duration'] > low:
                    stamp = self.stamp(c.get('media'))
                    out.append([str(t.get('kind')), sha([lane, {k: v for k, v in c.items() if k not in ('id', 'start')}, stamp]), round(a - c['start'], 2), sha([c.get('media'), c.get('text'), stamp])])
        return out

    def stamp(self, media):
        """素材换过没有：同一个名字、内容换了，也算变过。"""
        try:
            info = (self.work / media).stat()
            return [info.st_size, info.st_mtime_ns // 10 ** 9]
        except (OSError, TypeError, ValueError):
            return None


def named(text):
    return next(iter(told.FILM.findall(re.sub('「[^」]*」', '', text)) or told.FILM.findall(text)), '')   # 引号里的是素材和片子里的字


def seconds(text):
    """说到的第几秒：[(起, 止)]。1:05、1 分 5 秒也认。「留 4 秒」这类长短不算。"""
    text = CLOCK.sub(lambda m: f'第 {int(m[1]) * 60 + float(m[2]):g} 秒', told.plain(text))
    text = MINUTES.sub(lambda m: f'第 {int(m[1]) * 60 + float(m[2]):g}', text)
    return told.exact(text) or [(float(m[1]),) * 2 for m in POINT.finditer(text)]


@functools.lru_cache(4096)
def fault(text):
    """哪一样毛病，连同引号里的字：同一秒的两个错字是两处。"""
    return told.sort(text), for_user.known(text)[2] or ''.join(re.findall('「[^」]*」', told.first(text)))


def close(one, other):
    """说整条片子的、说文稿的，没有第几秒：软件量到的数差不多，就还是那一处。"""
    ours, theirs = ([float(x) for x in re.findall(r'\d+(?:\.\d+)?', told.FILM.sub('', told.first(t)))] for t in (one, other))
    return len(ours) == len(theirs) and all(abs(x - y) <= max(0.5, 0.02 * max(x, y)) for x, y in zip(ours, theirs))


def spots(films, text):
    """这一处记成什么样，说了几段就记几行：哪一集（没有片子的记哪份文稿）、那句话、第几秒、那几秒放着什么。
    here：说的不是哪条片子、哪份文稿（没请人看过、少交了一样），或者认不出放着什么。那是这一件活的事，不带到下一件活。"""
    film, papers = films(text), [x for x in told.FILE.findall(told.first(text)) if not LOG.search(x) and not told.FILM.search(x)]
    row, out = dict(film=film['episode'] or ''.join(papers[:1]), text=text[:600]), []
    for span in seconds(told.first(text)) or [None]:
        there = films.there(film, span, '配乐' in told.topics(told.first(text))) if span else None
        out.append(dict(row, **(dict(sec=list(span), there=there) if span else {}), **({} if film['stamp'] or papers and not span else {'here': True})))
    return out


def same(row, now):
    """记过的一处和现在这一处：同一集、同一样毛病，那几秒放着的东西没变。"""
    try:
        if row['film'] != now['film']:
            return False
        if 'own' in row or 'own' in now:   # 别的检查自己记的（once）：三样都一样才是同一处
            return all(row.get(k) == now.get(k) for k in ('text', 'own'))
        if bool(row.get('sec')) != bool(now.get('sec')) or fault(row['text']) != fault(now['text']):
            return False
        if not now.get('sec'):
            return close(row['text'], now['text'])
        (a, b), (c, d) = row['sec'], now['sec']
        one, other = row['there'], now['there']
        moved = [y[2] - x[2] for x, y in zip(one, other)]
        return (abs((b - a) - (d - c)) <= told.NEAR and [x[:2] for x in one] == [y[:2] for y in other]
                and (not moved or max(map(abs, moved)) <= told.NEAR and max(moved) - min(moved) <= EDGE)
                and (any(x[0] in ('video', 'film') for x in one) or abs(a - c) <= told.NEAR and abs(b - d) <= told.NEAR))   # 那几秒空着没有画面：认不出放着什么，只认原来那几秒
    except (KeyError, TypeError, ValueError, IndexError):
        return False


def still(row, now):
    """同一件活里，退回过的那一处是不是还在。没变过的是；只动了音量、字体这些，放的还是那份素材、还在那几秒的，也是。变长了、换了素材的不是，要请用户确认。
    没有时间线的认不出放着什么，看第几秒。"""
    if same(row, now):
        return True
    if row['film'] not in ('', now['film']) or bool(row.get('sec')) != bool(now.get('sec')) or fault(row['text']) != fault(now['text']):   # 退回的时候还没出成片的，那一句里没有片名
        return False
    if not now.get('sec'):
        return close(row['text'], now['text'])
    (a, b), (c, d), wide = row['sec'], now['sec'], told.NEAR
    blind = any(not r['there'] or r['there'][0][0] == 'film' for r in (row, now))
    return a - wide <= c and d <= b + wide and (blind or {x[3] for x in now['there']} <= {x[3] for x in row['there']})


def said_of(item):
    return str(item.get('said') or item.get('text') or '') if isinstance(item, dict) else str(item)


def lines_of(item):
    """要退回的一条里的几处，一处一句；成员改不了、不退回的没有。"""
    reread = item.get('reread') if isinstance(item, dict) else None
    return [] if isinstance(item, dict) and item.get('fixable') is False else list(map(str, reread)) if isinstance(reread, list) and reread else told.places([said_of(item)])


def sorts(found):
    """每一处是哪一类：条目上标了的用标的（一条一个 kind，或者 kinds 里一处一个），没标的看 for_user.py 的表。成员改不了的只看标的：没标就是拿不准，只留在记录里。"""
    out = {}
    for item in found:
        marks = item if isinstance(item, dict) else {}
        kinds = {str(k).rstrip('。'): v for k, v in marks['kinds'].items()} if isinstance(marks.get('kinds'), dict) else {}
        for line in told.places([said_of(item)]):
            out[line] = str(kinds.get(line.split('。（其中')[0].rstrip('。')) or marks.get('kind') or ('' if marks.get('fixable') is False else for_user.known(line)[1]))
    return out


def numbered(work, scratch, found, had=()):
    """要退回的几条，一处一个号。had：这件活里已经有号的几处。回 texts，和 found 一条对一条，每处前面写着号；places，到现在有号的几处 [{n, said, spots}]。
    同一处再退一次，还是原来的号。那几秒放着什么在退回的时候就记：成员改完再出，同名的文件会被盖掉。"""
    films, places, texts, before = Films(work, scratch), list(had), [], list(had)
    for item in found:
        text = said_of(item)
        for line in dict.fromkeys(told.places([text])):
            now = spots(films, line)
            old = next((p for p in places if p['said'] == line), None) or next((p for p in before if len(p['spots']) == len(now) and all(map(still, p['spots'], now))), None)
            before = [p for p in before if p is not old]
            if not old:
                places.append(old := dict(n=len(places) + 1, said=line, spots=now))
            text = f'{old["n"]}. {text}' if text == line else re.sub(rf'^- {re.escape(line)}$', lambda m: f'{old["n"]}. {line}', text, flags=re.M)   # noqa: B023
        texts.append(text)
    return dict(texts=texts, places=places)


def stood(home, work, scratch, task, found, had=()):
    """要退回给成员的几条里，以前的活里写过原因、又没有变过的拿掉。回 (剩下要退的, 拿掉的几句)。照用户这件活的话对出来的，每件活都重新算；用户自己提到那几秒的也是。
    had：同一件活停下来等人以前已经退回过的几处，不再退第二次。"""
    old = [r for r in kept(home) if r['why']]
    if not old and not had:
        return found, []
    films, asked, out, still_there, void = Films(work, scratch), seconds(task), [], [], []
    for item in found:
        text, more, kinds, left = said_of(item), item if isinstance(item, dict) else None, sorts([item]), []
        lines = lines_of(item)
        if not lines:
            out.append(item)
            continue
        for line in lines:
            known, all_of = [], spots(films, line)
            again = any(len(p['spots']) == len(all_of) and all(map(still, p['spots'], all_of)) for p in had)
            for now in all_of if kinds.get(line) != for_user.NOW else ():
                was = [r for r in old if same(r, now)]
                if was and now.get('sec') and any(now['sec'][0] - told.NEAR <= d and c <= now['sec'][1] + told.NEAR for c, d in asked):
                    void += was
                elif was:
                    known.append(now.get('sec'))
            if len(known) < len(all_of) and not again:
                left.append(line)
                text = text.replace(line, f'{line.rstrip("。")}。（其中{told.when(known)}已经写过原因，没有变过，不用再管。）', 1) if known else text
            else:
                still_there.append(line)
                text = '' if text == line else re.sub(rf'^- {re.escape(line)}\n?', '', text, count=1, flags=re.M).rstrip('\n')
        if left:
            out.append(dict(more, said=text, **({'reread': left} if more.get('reread') else {})) if more else text)
    if void:
        with LOCK:
            keep(home, [r for r in kept(home) if r not in void])
    return out, still_there


def dark(name, black):
    """量到的一段整幅黑，一句。和回话说没有黑屏时退回去的那一种（handover.py 的 black_denied）写法一样，认得出是同一样毛病。"""
    return f'{name} {black.get("from")} 到 {black.get("to")} 秒大部分是黑的，请核对并说明时段。'


def once(home, where, what, content, why='', job=None):
    """给别的检查用（命令、检查页、卡片）：同一处只退一次。where 是哪一集、哪个文件，what 是哪一样毛病（固定的几个字），content 是那一处现在的内容，
    变了就重新算，why 是成员这次带来的原因，job 是第几件活。回 (放行没有, 它写的原因)：
    写了原因的放行，记下来，内容没变就一直放行；没写原因的头一回不放行，退给成员；同一件活里再来照样放行，原因是空的，记成没写原因。"""
    now = dict(film=str(where), text=str(what), own=hashlib.sha1(str(content).encode('utf-8')).hexdigest())
    with LOCK:
        rows = kept(home)
        was = next((r for r in reversed(rows) if same(r, now)), None)
        fresh = written(why)
        if not fresh and was and (was['why'] or was.get('job') == job):
            return True, was['why']
        saved = keep(home, [r for r in rows if not same(r, now)] + [dict(now, why=why.strip() if fresh else '', job=job, at=time.strftime('%Y-%m-%d %H:%M:%S'))])
        return fresh or not saved, why.strip() if fresh else ''   # 记不成就分不出退过没有：放行，不能一直挡着


def carried(home, films, end, reply):
    """同伴的活留下来、还没对用户说的几处：({那一处: 记的那一行}, 不归这件活说的几行)。片子改过、不见了，这件活自己查过那条片子，或者交的是同一集的另一条，都不用再说。"""
    since, seats, mine, others = end.get('since') or 0, set(end.get('seats') or ()), {}, []
    rows = [r for r in kept(home, WAITING) if isinstance(r.get('up'), list) and all(isinstance(x, str) for x in [r.get('kind'), *r['up']])]
    here = {n for n in told.FILM.findall(reply or '') if films(n)['stamp']} if rows else set()
    for r in rows:
        film = films(r['text'])
        if r.get('stamp') and film['stamp'] != r['stamp'] or (film['at'] >= since - 1 if film['name'] in here else any(films(n)['episode'] == r['film'] for n in here)):
            continue
        if end.get('seat') in r['up'] or seats and not seats & set(r['up']):   # 问它的那一位已经走了的，谁收尾谁说
            mine[r['text']] = r
        else:
            others.append(r)
    return mine, others


def closing(home, work, scratch, end):
    """一件活收尾。end：places，有号的几处（numbered）；left，最后一版还在的几处；replies，每一次回话 [(那时候退回过几处, 回话)]，最后一次是给用户看的；
    kinds，每一处是哪一类（sorts）；unchecked，没退回的几句，标了是哪一类的和还在的几处一起告诉用户；said、settled 见 told.py 的 closing。
    回 reasons，还在的几处里写过原因的 [{place, why}]；no_reason，没写的；reply，给用户看的回话；left、unsure，软件自己对用户说的两句；rest，unchecked 里只留在记录里的；
    note，left 没有列全的时候，下一次开工带给成员的一份全的。
    对用户说过一次、没变过的不再说。照用户这次的话没做到的、这次的回话又说错的，每次都说；「露出」的每出一条新成片说一次，发出去就收不回来了。
    seat 是谁的活。up 有人的，是同伴叫它做的，不是用户：这会儿一句不说，必须告诉用户的几处记着，等那几位收尾时一起说（carried）。"""
    films, old, whys, up = Films(work, scratch), kept(home), heard(end['replies']), list(end.get('up') or ())
    count, reply = end['replies'][-1] if end['replies'] else (0, '')
    left, kinds, given, silent, over, now, why, stamp = list(dict.fromkeys(told.places(end['left']))), dict(end.get('kinds') or {}), {}, [], [], {}, {}, {}
    brought, others = carried(home, films, end, reply)
    aside = [p for p in dict.fromkeys(told.places(end.get('unchecked') or ())) if kinds.get(p) in for_user.KINDS and p not in left]
    for place in dict.fromkeys([*left, *aside, *brought]):
        kinds.setdefault(place, brought[place]['kind'] if place in brought else for_user.known(place)[1])
        now[place], stamp[place] = spots(films, place), films(place)['stamp'] if kinds[place] == '露出' else True
        why[place] = [next((whys[p['n']] for p in end['places'] if p['n'] in whys and any(still(s, spot) for s in p['spots'])), None)
                      or [r['why'] for r in old if r['why'] and same(r, spot)][-1:] for spot in now[place]]
        if all(why[place]):
            given[place] = list(dict.fromkeys(w for some in why[place] for w in some))
        elif place in left:
            silent.append(place)
        if kinds[place] not in (for_user.NOW, '回话不对') and all(any(same(r, spot) and r.get('told') == stamp[place] for r in old) for spot in now[place]):
            over.append(place)
    names = {named(told.first(p)) for p in [*left, *aside]} - {''}
    handed = names | {n for n in told.FILM.findall(reply or '') if films(n)['stamp']}   # 说到的几条里真有的
    only = handed if len(names) < 2 and len({films(n)['episode'] for n in handed}) < 2 else ()
    settled = [*(end.get('settled') or ()), *(p for p, r in brought.items() if r.get('settled'))]
    rest = [x for x in end.get('unchecked') or () if x not in aside]
    out = told.closing(*(([p for p in now if p not in over], rest) if not up else ([], [])), end.get('said') or (), settled, given, kinds, only)
    if up:   # 照同伴的话对出来的不带：那不是用户的话，他交给用户时照用户的话再查。说不出是哪条片子、哪份文稿的，是这句回话的事
        others += [dict(film=now[p][0]['film'], text=p, why='', kind=kinds[p], settled=p in settled, stamp=films(p)['stamp'], up=up) for p in now
                   if p not in over and p not in brought and kinds[p] not in (*told.QUIET, for_user.NOW) and not all('here' in x for x in now[p])] + [dict(r, up=up) for p, r in brought.items() if p not in over]
    if others != kept(home, WAITING):
        with LOCK:
            keep(home, others, WAITING)
    at, fresh = time.strftime('%Y-%m-%d %H:%M:%S'), []
    for place in now:
        said = {'told': stamp[place]} if place in out['spoke'] or place in over else {}
        fresh += [dict(spot, why='；'.join(some), at=at, **said) for spot, some in zip(now[place], why[place]) if said or some]
    ours = [dict(spot, why='；'.join(whys[p['n']]), at=at) for p in end['places'] if p['n'] in whys for spot in p['spots']]   # 写了原因、最后没再查出来的，也记
    fresh += [r for r in ours if not any(same(r, f) or same(f, r) for f in fresh)]
    if fresh := [r for r in fresh if 'here' not in r]:
        with LOCK:
            keep(home, [r for r in kept(home) if not any(same(r, f) for f in fresh)] + fresh)
    return dict(reasons=[dict(place=p, why=w) for p, some in given.items() if p in left for w in some], no_reason=silent, reply=cleaned(reply, count), left=out['left'], unsure=out['unsure'], rest=rest,
                note=UNLISTED.format(n=len(out['every']), lines='\n'.join(out['every'])) if out['every'] else '')
