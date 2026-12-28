"""Delivery check. The host runs it after the model reports; the model runs the same function before reporting.

run(work, record) reads the task card and the host's own observations from the record dir, repairs what is
unambiguous format, and returns what is still wrong with a way to fix each problem.
"""
import collections
import json
import math
import re
import traceback
import unicodedata
from pathlib import Path

from .. import events
from . import facts

CODE = re.compile(r'`[^`]*`|[!-~]*[/\\._=:][!-~]*')   # paths, file names, commands: latin letters in every language
JARGON = re.compile(r'LUFS|LKFS|dB(?:TP|FS)|(?<=\d)LU(?![A-Za-z])|(?<=\d )LU(?![A-Za-z])|yuv\d{3}p?|(?:bt|rec)\.?\s?(?:709|601|2020)|H\.?\s?26[45]|HEVC|(?<![A-Za-z])(?:AAC|fps|[kM]bps)(?![A-Za-z])|ffmpeg|ffprobe|loudnorm|码率|帧率|关键帧|采样率|色彩空间|刀口|母版|编码器|转码|抽帧|时间码|(?<![价额方])接口(?![密类文])|每秒\s*\d+\s*帧|\d+\s*像素|出点|入点|上轨|主轨|音轨|波形|必须改\s*[0０零]\s*条|(?<=[\u4e00-\u9fff])(?:(?-i:(?!Viola))viola|owner)(?![A-Za-z])|(?<=[\u4e00-\u9fff] )(?:(?-i:(?!Viola))viola|owner)(?![A-Za-z])', re.I)   # the trade's and the programs' words (说明.md asks for plain words); a distance in pixels too (离顶端 N 像素); editing words such as 出点 and 上轨, and the seat names the kit uses inside Chinese text (「交给 viola」, written as the kit writes them: 「我叫 Viola」 is a name said; in English they are words)
NAMES = re.compile(r'`[^`]*`|《[^》]*》|「[^」]*」|[^\s，。、；：（）《》「」]+\.[A-Za-z0-9]{2,4}(?![A-Za-z0-9])')   # a file's name or a quote is said as it is
TOOL = re.compile(r'(?<![\w./\\-])check(?![\w./\\-])|tool\.py')   # the kit's check command and the kit's path: an owner has never seen either


LANGS = r'(?:英文|英语|日文|日语|韩文|韩语|法文|法语|德文|德语|西班牙语|俄语|葡萄牙语|意大利语|English|Japanese|Korean|French|German|Spanish)'
# The user named the language he wants the words in (「只许英文」 written in Chinese, and the English answer was
# sent back as not his language): then the language is his to say, not the script he writes in.
NAMED = re.compile(rf'(?:只许|只能|只用|请用|改用|全部用|一律用|都用|用){LANGS}|{LANGS}(?:回复|回答|回话|来写|写|说|版)|(?:reply|answer|respond|write)\s+(?:only\s+)?in\s+{LANGS}', re.I)


def foreign(text, like):
    """Whether `text` is not for a reader who writes like `like`, as far as a program can tell: `like` is in a script other than latin, and `text` names the kit's check command or has almost none of that script.
    A short one (a --why, a last line) counts when it has eight letters or more and none in that script; an «OK, done.» does not (English and German once the sources were English)."""
    if NAMED.search(like or ''):
        return False
    count = lambda s: collections.Counter(unicodedata.name(c, '?').split()[0] for c in CODE.sub(' ', s) if c.isalpha())
    own, mine = count(like), count(text)
    latin = own.pop('LATIN', 0)
    return bool(own) and sum(own.values()) * 4 >= latin and (bool(TOOL.search(text)) or sum(mine.values()) >= 20 and mine[max(own, key=own.get)] * 10 < sum(mine.values())
                                                                       or sum(mine.values()) >= 8 and not mine[max(own, key=own.get)])


MUSING = re.compile(r'(?:^|\n)\s*(?:让我(?:想想|重新|再想|再确认|确认一下)|等等[，,]\s*(?:实际上|不对|我再)|我重新(?:判断|想一下|考虑)|好[，,]\s*(?:现在)?写(?:最终的?)?回话|写最终回话|let me (?:think|reconsider|re-?check)|wait[,.]\s|hmm[,.]\s)', re.I)   # its own thinking left in words for the user


MUSED = re.compile(r'最终回话|写回话|写最终|(?:下面|以下)是(?:我的|给用户的)?回话|回话如下')   # anywhere: its own note on what it is about to answer (「下面是回话：」), however much weighing comes before it
# What it says itself it could not do (「片头的台标没能去掉」, and the job read as done): a word of
# failing, then within a few characters what was not done. The status stays done (the answer is honest; the window would take another as the
# software failing); result.json carries the sentences as `missed`, for whatever reads the result to count.
ADMITTED = re.compile(r'(?:没能|未能|没有能|无法|做不到|没做到|没有做到|没办法|没有办法|做不了|去不掉|没去掉|没做成|没有做成|还没做)(?:[^。！!？?\n]{0,12}?'
                      r'(?:去掉|去除|做出|做成|完成|分离|做到|交出|加上|找到|剪出|导出|生成|转成|识别|拿到|分开|消掉))?')
SENTENCE = re.compile(r'[^。！!？?\n]+[。！!？?]?')


def missed(reply):
    """The sentences in the first two paragraphs of an answer in which it says itself it did not do something asked: [] when none."""
    paras = [p for p in re.split(r'\n\s*\n', reply or '') if p.strip()][:2]
    return [s.group(0).strip() for p in paras for s in SENTENCE.finditer(p) if ADMITTED.search(s.group(0)) and not s.group(0).strip().startswith(('如果', '万一'))]


def musing(text):
    """Whether words for the user carry its own weighing (let me think, wait, I decide again): the user is to get the result only. Not only
    at the start of a line: 「让我」 twice or more, or a word on writing its answer, anywhere (tried on a set of long answers: a few caught, none wrongly)."""
    text = text or ''
    return bool(MUSING.search(text) or MUSED.search(text) or text.count('让我') >= 2)


def jargon(text, like):
    """The trade's or a program's words in `text` that the owner, who wrote `like`, never used himself (a loudness in LUFS, 接口 for a cut)."""
    word = lambda w: re.sub(r'[\d\s.]+', '', w).casefold()   # noqa: E731  a word he used with another number is one he knows
    own = {word(w) for w in JARGON.findall(like)}
    return list(dict.fromkeys(w for w in JARGON.findall(NAMES.sub(' ', text)) if word(w) not in own))

YES_NO = {'是': True, '否': False, '有': True, '无': False, 'true': True, 'false': False}
WORD = dict(object='一个对象 {…}', array='一个数组 […]', string='一段文字', number='一个数字', integer='一个整数',
            boolean='true 或 false（不带引号）')


def is_number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


KIND = dict(object=lambda v: isinstance(v, dict), array=lambda v: isinstance(v, list), string=lambda v: isinstance(v, str),
            boolean=lambda v: type(v) is bool, number=is_number, integer=lambda v: is_number(v) and v == int(v))


def conform(value, schema, where, issues, fixed):
    """The value after unambiguous repair; anything else that does not fit goes to issues."""
    if value in schema.get('allow', []):
        return value
    kind = schema.get('type')
    if kind == 'boolean' and isinstance(value, str) and value.strip().lower() in YES_NO:
        fixed.append(f'{where}：{value!r} 改成 {json.dumps(YES_NO[value.strip().lower()])}')
        value = YES_NO[value.strip().lower()]
    if kind and not KIND[kind](value):
        how = f'这里要填：{WORD[kind]}。'
        if kind == 'boolean':
            how += '说明文字挪到报告的备注里。'
        if schema.get('allow'):
            how += '定不了就填 ' + ' 或 '.join(json.dumps(a, ensure_ascii=False) for a in schema['allow']) + '。'
        issues.append(dict(code='type', where=where, problem=f'现在是 {json.dumps(value, ensure_ascii=False)[:80]}。', fix=how))
        return value
    if isinstance(value, dict):
        for key in schema.get('required', []):
            if key not in value:
                issues.append(dict(code='type', where=f'{where}/{key}', problem='缺这个字段。', fix='补上这个字段。'))
        for key, child in schema.get('properties', {}).items():
            if key in value:
                value[key] = conform(value[key], child, f'{where}/{key}', issues, fixed)
    if isinstance(value, list) and 'items' in schema:
        value[:] = [conform(v, schema['items'], f'{where}/{i}', issues, fixed) for i, v in enumerate(value)]
    return value


def at(doc, pointer):
    for key in [k for k in pointer.split('/') if k]:
        doc = doc[int(key)] if isinstance(doc, list) else doc[key]
    return doc


def table(doc, spec, issues, fixed):
    """Rows keyed by input ids: each id exactly once, references point at real ids."""
    where = spec['file'] + spec['pointer']
    try:
        rows = at(doc, spec['pointer'])
    except (KeyError, IndexError, TypeError, ValueError):
        rows = None
    if not isinstance(rows, list):
        issues.append(dict(code='type', where=where, problem='这里找不到数组。', fix='按要求的结构把每一行放进这个数组。'))
        return
    ids, rows = list(spec['ids']), [r for r in rows if isinstance(r, dict)]
    for i, row in enumerate(rows):
        for field in [spec['id']] + spec.get('references', []):
            value = row.get(field)
            suffix = Path(value).suffix if isinstance(value, str) else ''
            if suffix and value not in ids and value[:-len(suffix)] in ids:
                fixed.append(f'{where}/{i}/{field}：{value!r} 改成 {value[:-len(suffix)]!r}')
                row[field] = value[:-len(suffix)]
    count = collections.Counter(str(r.get(spec['id'])) for r in rows)
    missing, extra = [i for i in ids if i not in count], [g for g in count if g not in ids]
    twice = [g for g, n in count.items() if n > 1 and g in ids]
    if missing or extra or twice:
        parts = [f'{name} {values}' for name, values in (('缺', missing), ('不认识', extra), ('重复', twice)) if values]
        issues.append(dict(code='ids', where=where, problem='；'.join(parts) + '。',
                           fix=f'每个编号正好一行，{spec["id"]} 照抄输入编号（文件名去掉扩展名）。全部编号：{ids}。'))
    unknown = spec.get('unknown', [None])
    for i, row in enumerate(rows):
        for field in spec.get('references', []):
            if row.get(field) not in ids and row.get(field) not in unknown:
                issues.append(dict(code='ids', where=f'{where}/{i}/{field}', problem=f'{row.get(field)!r} 不是输入编号。',
                                   fix='填一个输入编号，没有就填 ' + ' 或 '.join(json.dumps(u, ensure_ascii=False) for u in unknown) + '。'))


def report(doc, spec, work, seen, issues, fixed):
    """Lists the host can observe are filled by the host; claimed viewing must match what was opened."""
    for field, source in spec.get('host', {}).items():
        actual = [item for item in seen[source] if item != spec['file']]
        if isinstance(doc, dict) and doc.get(field) != actual:
            fixed.append(f'{spec["file"]}/{field}：这一栏归软件填，你写的已换成软件记到的实际情况（{len(actual)} 项），以后不用填它')
            doc[field] = actual
    claims = doc.get(spec.get('viewed'), []) if isinstance(doc, dict) else []
    twins = {digest: path for path, digest in (seen['reads'] or {}).items() if digest}
    for claim in claims if isinstance(claims, list) else []:
        rel = claim.get('path') if isinstance(claim, dict) else claim
        if not isinstance(rel, str):
            continue
        where = f'{spec["file"]}/{spec["viewed"]}'
        if not (Path(work) / rel).is_file():
            issues.append(dict(code='viewed', where=where, problem=f'写了看过 {rel}，但没有这个文件。', fix='把路径写对，或者从列表里拿掉。'))
        elif seen['reads'] is not None and (old := seen['reads'].get(facts.relkey(work, rel))) and old != facts.sha(Path(work) / rel):
            issues.append(dict(code='viewed', where=where, problem=f'{rel} 已变更或无法核对，读图记录对应的是旧版。', fix='请重新打开这张图再确认。'))
        elif seen['reads'] is not None and facts.relkey(work, rel) not in seen['reads']:
            twin = twins.get(facts.sha(Path(work) / rel))   # the same picture opened under another path: the record names that file, not this one
            issues.append(dict(code='viewed', where=where, problem=f'写了看过 {rel}，但运行记录里你没有用读图工具打开过它' + (f'（你打开的是内容相同的 {twin}）。' if twin else '。'),
                               fix='抽帧不等于看过：现在去打开它看一眼，或者从列表里拿掉。' if not twin else '写成你实际打开的那个路径，或者现在把这个文件打开一次。'
                               if (Path(work) / twin).is_file() else '看过以后改了名或挪了地方就要重新打开：现在把这个文件打开一次。'))


def inside(work, rel):
    """Is `rel` a relative path that stays inside the work folder, links followed? An absolute path, a drive, a .. that climbs out or a
    link that points out is not: the gate never reads, backs up or rewrites a file outside the project."""
    if not isinstance(rel, str) or not rel.strip() or '\0' in rel or Path(rel).is_absolute() or Path(rel).drive or Path(rel).anchor:
        return False
    try:
        root = Path(work).resolve()
        return (root / rel).resolve().is_relative_to(root)
    except (OSError, ValueError):
        return False


def inspect(work, record, stop=None):
    card, seen = events.load(Path(record) / 'card.json'), facts.observe(work, record, stop)
    issues, fixed, docs = [], [], {}
    for rel, schema in card.get('deliver', {}).items():
        path = Path(work) / rel
        if not inside(work, rel):
            issues.append(dict(code='outside', where=str(rel), problem='这个交付路径不在项目文件夹里（绝对路径、往上跳出或指向外面的链接），软件不读也不改它。',
                               fix='把文件放进项目文件夹，交付写它的相对路径。'))
        elif not path.is_file() or path.stat().st_size == 0:
            issues.append(dict(code='missing', where=rel, problem='这个必交文件还没有写出来，或者是空的。',
                               fix='用写文件工具把它写出来，写完确认工具没有报错。'))
        elif schema is not None:
            try:
                docs[rel] = json.loads(path.read_text(encoding='utf-8-sig'))
            except ValueError as exc:
                issues.append(dict(code='type', where=rel, problem=f'不是合法的 JSON：{exc}。', fix='改成合法的 JSON 再存一次。'))
    before = {rel: json.dumps(doc, sort_keys=True) for rel, doc in docs.items()}
    for rel, doc in docs.items():
        docs[rel] = conform(doc, card['deliver'][rel], rel, issues, fixed)
    for spec in card.get('tables', []):
        if spec['file'] in docs:
            table(docs[spec['file']], spec, issues, fixed)
    spec = card.get('report')
    if spec and spec['file'] in docs:
        report(docs[spec['file']], spec, work, seen, issues, fixed)
    for rel, doc in docs.items():
        if json.dumps(doc, sort_keys=True) != before[rel] and inside(work, rel):   # looked at again right before the write
            keep = Path(record) / 'as_written' / str(len(events.read(record))) / rel
            keep.parent.mkdir(parents=True, exist_ok=True)
            keep.write_bytes((Path(work) / rel).read_bytes())
            (Path(work) / rel).write_text(json.dumps(doc, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return issues, fixed, seen


def run(work, record, stop=None):
    """Also what it saw: `changed` (the files this job changed, as far as it could see) and `unseen` (why that may not be all)."""
    try:
        issues, fixed, seen = inspect(work, record, stop)
    except Exception:
        return dict(passed=False, fault=traceback.format_exc(), issues=[], fixed=[], feedback='', changed=[], unseen='')
    return dict(passed=not issues, fault=None, issues=issues, fixed=fixed, feedback=words(issues, fixed), changed=seen['changed'], unseen=seen['unseen'])


def words(issues, fixed, notes=(), held=False):
    """What the member is told: the problems one by one, without a number (「照样出 1」 is for what may stand, numbered elsewhere), then `notes`; passed only when there is nothing to fix and nothing `held` it."""
    each = [(i['where'], part, i['fix'] * (k == len(parts) - 1)) for i in issues for parts in [i.get('parts') or [i['problem']]] for k, part in enumerate(parts)]   # a check telling of three problems is three places
    lines = [f'没过，有 {len(each)} 处要改：' if issues else '' if held else '过了。这一步不用写进回报。']
    lines += [f'- {where}：{problem}{fix}' for where, problem, fix in each] + list(notes)
    if fixed:
        lines.append(f'软件已经替你改好 {len(fixed)} 处格式（不用再动），例如 {fixed[0]}。')
    return '\n'.join(line for line in lines if line)
