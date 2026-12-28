"""片段要求和实交清单。仅识别有明确数量、单位和归属的约束，不用计划表补用户原话。"""

import hashlib
import json
import math
import re
import shutil
import stat
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = Path(__file__).resolve().parent.name

from . import script

MEDIA = frozenset(
    '.mp4 .mov .mkv .webm .m4v .avi .flv .ts .m2ts .mts .wmv .mpg .mpeg .vob .wav .mp3 .m4a'.split()
)
_DIGITS = '零一二三四五六七八九'
_INT = r'(?:[0-9]{1,4}|[零一二两三四五六七八九十百千]{1,7})'
_NUM = rf'(?:[0-9]{{1,5}}(?:\.[0-9]+)?|{_INT})'
_UNIT = r'(?:个(?:小)?片段|条(?:视频|短片|片段)?|段(?:视频|短片)?|个视频|个短片)'
_COUNT = re.compile(rf'(?<![0-9.零一二两三四五六七八九十百千])({_INT}){_UNIT}')
_EACH = re.compile(rf'(?:每一?|单){_UNIT}')
_RANGE = re.compile(rf'({_NUM})(?:秒|s)?(?:至|到|[-~～—–])({_NUM})(?:秒|s)', re.I)
_BOUND = re.compile(rf'(不少于|不低于|至少|最短|不超过|不多于|至多|最长)({_NUM})(?:秒|s)', re.I)
_SOURCE = rf'(?:第?{_INT}集|《[^《》]{{1,64}}》|[甲乙丙丁戊己庚辛壬癸A-Za-z]片|片源[A-Za-z甲乙丙丁])'
_BEFORE = re.compile(
    rf'({_SOURCE})(?:中|里)?(?:各|分别)?(?:取|选|出|要|占|用|分配|提供|剪出|选取|截取)?[:：]?$'
)
_AFTER = re.compile(rf'(?:来自|用|取自|选自|从)({_SOURCE})')
_DIRECTORY = re.compile(
    r'(?<![a-zA-Z0-9:/])((?:交付|导出)/[^\s`，。；、,;！!？?）)」”"<>|:*]+)(?=$|[\s`，。；、,;！!？?）)」”"])'
)


def number(token):
    if token.isascii():
        return float(token) if '.' in token else int(token)
    value, digit, last = 0, None, 10000
    for ch in token.replace('两', '二'):
        if ch in _DIGITS:
            if digit not in (None, 0):
                return None
            digit = _DIGITS.index(ch)
        else:
            scale = {'十': 10, '百': 100, '千': 1000}[ch]
            if scale >= last or (not digit and not (scale == 10 and not value)):
                return None
            value += (digit or 1) * scale
            last, digit = scale, None
    return value + (digit or 0)


def unique(values):
    return next(iter(values)) if len(values) == 1 else None


def parse(messages):
    """只读用户消息。总量、按片分配、顺序和单段上下限分别收集，彼此不作默认值。"""
    if isinstance(messages, str):
        messages = [messages]
    raw = '\n'.join(messages).replace('\\', '/')
    folders = {
        m[1].rstrip('/')
        for m in _DIRECTORY.finditer(raw)
        if '..' not in m[1].split('/') and not Path(m[1].rstrip('/')).suffix and chr(0) not in m[1]
    }
    totals, each, lower, upper = set(), set(), set(), set()
    sources, positions = {}, []
    uncertain = video = False
    text = unicodedata.normalize('NFKC', raw)
    for message in text.splitlines():
        line = re.sub(r'\s+', '', message)
        video |= bool(re.search(r'(?:每一?|单)(?:个(?:片段)?|段|条)(?:都?必须(?:是|为)|都要是|均须为|均为)(?:视频|短片)', line))
        for m in _COUNT.finditer(line):
            n = number(m[1])
            left, right = line[max(0, m.start() - 256) : m.start()], line[m.end() : m.end() + 32]
            if not n or re.search(
                r'(?:第|每|缺少?|少了?|多了?|漏掉?|已有|已有的|去掉|删掉|跳过|大约|约|至少|最多|至多|不超过|不少于|不要|不是|超过|少于|[0-9一二两三四五六七八九十](?:段|条|个片段)?[至到或~-])$',
                left,
            ):
                continue
            if re.match(r'(?:以上|以下|左右|以内|或|至|到|[~-])', right):
                continue
            # 单位后可接修饰过的媒体名词，不能把其他条目也当片段。
            if right and not re.match(
                r'(?:[^\w]|每|单|各|分别|用|来自|取自|选自|从|视频|放|长|时长|[^,。;、!?()]{0,16}(?:片段|短片|镜头|素材|画面))',
                right,
            ):
                continue
            video |= m[0].endswith(('视频', '短片'))
            before, after = _BEFORE.search(left), _AFTER.match(right)
            if left.endswith(('前', '后')):
                if after:
                    positions.append((left[-1], n, after[1]))
                else:
                    uncertain = True
            elif re.search(r'(?:每(?:一)?(?:集|部(?:片子|片)?|片源)|各)(?:取|选|出|要|剪出)?$', left):
                each.add(n)
                if '各' in left:
                    for label in re.findall(_SOURCE, re.split(r'[,。;]', left)[-1]):
                        sources.setdefault(label, set()).add(n)
            elif before or after:
                label = (before or after)[1]
                sources.setdefault(label, set()).add(n)
            elif left.endswith(('其中', '另加', '再加', '剩下', '余下', '另外')):
                uncertain = True
            elif not re.search(_SOURCE, re.split(r'[,。;、]', left)[-1]):
                totals.add(n)
            else:
                uncertain = True
        for clause in re.split(rf'[。;!?]|(?=(?:每一?|单){_UNIT})', line):
            mark = _EACH.search(clause)
            if not mark:
                continue
            video |= mark[0].endswith(('视频', '短片'))
            part = clause[mark.end() :]
            # 排除后面说的整片时长、总时长和另一项要求。
            part = re.split(r'总时长|总长|整片|全片|合起来|合计|片头|片尾', part)[0]
            if re.search(r'(?:大约|大概|约|左右|上下)', part) and '秒' in part:
                uncertain = True
                continue
            matched = False
            for m in _RANGE.finditer(part):
                matched = True
                lower.add(number(m[1]))
                upper.add(number(m[2]))
            for m in _BOUND.finditer(part):
                matched = True
                (lower if m[1] in ('不少于', '不低于', '至少', '最短') else upper).add(number(m[2]))
            fixed = re.match(rf'(?:时长|长度|长)?(?:固定)?(?:均为|为|各|:)?({_NUM})(?:秒|s)(?:[,，]|$)', part)
            if fixed:
                lower.add(number(fixed[1]))
                upper.add(number(fixed[1]))
            elif not matched and re.search(r'秒|分钟|\ds', part):
                uncertain = True
    allocations = {k: unique(v) for k, v in sources.items()}
    total = unique(totals)
    if (
        not totals
        and len(allocations) > 1
        and all(allocations.values())
        and not positions
        and not re.search('其中|包括|例如|比如|另加|另外|剩下|余下', text)
    ):
        total = sum(allocations.values())
    if unique(lower) is not None and unique(upper) is not None and unique(lower) > unique(upper):
        lower.clear()
        upper.clear()
        uncertain = True
    return dict(
        total=total,
        video=video,
        sources=allocations,
        positions=positions,
        each=unique(each),
        minimum=unique(lower),
        maximum=unique(upper),
        directory=unique(folders),
        ambiguous=uncertain
        or any(None in v or len(v) > 1 for v in (totals, each, lower, upper, folders, *sources.values())),
    )


def unchecked(rules):
    if rules['total'] is None:
        return '段数没核，用户的话里没读出段数。'
    if rules['ambiguous']:
        return '部分要求不明确或互相冲突，这些项没核。'
    return ''


def linked(path):
    entry = path.lstat()
    return stat.S_ISLNK(entry.st_mode) or bool(getattr(entry, 'st_file_attributes', 0) & 0x400)


def measured(path, video=False):
    exe = shutil.which('ffprobe')
    if not exe:
        return None
    try:
        p = subprocess.run(
            [exe, '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,width,height:stream_disposition=attached_pic' if video else 'format=duration', '-of', 'json', str(path)],
            capture_output=True,
            timeout=15,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if not p.returncode:
            data = json.loads(p.stdout)
            if video and not any(s.get('codec_type') == 'video' and not (s.get('disposition') or {}).get('attached_pic')
                                 and s.get('width', 0) > 0 and s.get('height', 0) > 0 for s in data.get('streams', [])):
                return None
            return float(data['format']['duration'])
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError, AttributeError):
        pass
    return None


def inventory(folder, duration=None, *, video=False):
    """调用方先校验项目边界。只量同一目录实际交付的媒体，不按表格估算。"""
    folder = Path(folder)
    if not folder.exists() or linked(folder) or not folder.is_dir():
        raise ValueError('没核，实交目录不是普通文件夹。')
    start = time.monotonic()
    files = {}
    for path in sorted(folder.iterdir()):
        if path.suffix.lower() not in MEDIA:
            continue
        if linked(path) or not path.is_file():
            raise ValueError(f'没核，{path.name} 不是普通文件。')
        if len(files) >= 100:
            raise ValueError('实交目录超过 100 段，没核完。')
        if time.monotonic() - start > 180:
            raise ValueError('实交片段测量超时，没核完。')
        script.reading(path, '实交片段数量和时长')
        seconds = measured(path, video=True) if video else (duration or measured)(path)
        files[path] = (
            seconds if isinstance(seconds, (float, int)) and math.isfinite(seconds) and seconds > 0 else None
        )
    return files


def issues(rules, files):
    errors = []
    want, lo, hi = rules['total'], rules['minimum'], rules['maximum']
    if not files:
        errors.append('没核，实交目录里没有片段。')
    if want is not None and len(files) != want:
        errors.append(f'要求 {want} 段，实交 {len(files)} 段。')
    for path, seconds in files.items():
        if seconds is None:
            errors.append(f'{path.name} 没核，读不到有效画面或时长。' if rules.get('video') else f'{path.name} 没核，读不到时长。')
        elif lo is not None and seconds < lo:
            errors.append(f'{path.name} 实测 {seconds} 秒，短于 {lo} 秒。')
        elif hi is not None and seconds > hi:
            errors.append(f'{path.name} 实测 {seconds} 秒，长于 {hi} 秒。')
    return errors


def receipt(work, rules, files):
    """分配只在有片段单和原片的核对页上验证。换目录、文件或分配后旧页失效。"""
    entries = []
    for path in sorted(files):
        st = path.stat()
        entries.append((path.relative_to(work).as_posix(), st.st_size, st.st_mtime_ns))
    data = json.dumps([entries, rules['sources'], rules['each'], rules['positions']], sort_keys=True)
    return 'clips_' + hashlib.sha256(data.encode()).hexdigest() + '.ok'


def has_receipt(work, started, name):
    store = work
    for part in ('.creator', 'scratch', 'reel'):
        store = store / part
        if not store.exists() or linked(store) or not store.is_dir():
            return False
    for page in store.glob('proof_*'):
        if not linked(page) and page.is_dir():
            mark = page / name
            if mark.exists() and not linked(mark) and mark.is_file() and mark.stat().st_mtime >= started - 1:
                script.reading(mark)
                return True
    return False


def candidates(root, started):
    """不跨链接。用户没有指定位置时只考虑本轮交付过媒体的目录。"""
    pending = [root / '交付', root / '导出']
    while pending:
        folder = pending.pop()
        if not folder.exists() or linked(folder) or not folder.is_dir():
            continue
        fresh = False
        for path in folder.iterdir():
            if linked(path):
                continue
            if path.is_dir():
                pending.append(path)
            elif path.suffix.lower() in MEDIA and path.is_file() and path.stat().st_mtime >= started - 1:
                fresh = True
        if fresh:
            yield folder


def clip_counts(work, started, task, counts=None):
    """交片时重读文件。没有片段交付要求时不拿其他成品凑数。"""
    rules = parse(task)
    place = rules['directory']
    assigned = rules['sources'] or rules['positions'] or rules['each']
    bounded = rules['minimum'] is not None or rules['maximum'] is not None
    # 普通文稿也会分段，单有数量不足以把图片、文稿或成片目录当作片段目录。
    clips = re.search(r'片段|切片|短片|视频段|clips?', task, re.I)
    collection = (rules['total'] or 0) > 1
    if not (assigned or bounded or collection or (clips and (place or rules['total'] is not None))):
        return []
    root = Path(work).resolve()
    reason = unchecked(rules)
    try:
        if place:
            folder = root
            for part in Path(place).parts:
                folder = folder / part
                if not folder.exists():
                    return [reason + f'没核，找不到用户指定的实交目录 {place}。']
                if linked(folder) or not folder.is_dir() or not folder.resolve().is_relative_to(root):
                    return [f'没核，{place} 不是项目内的普通目录。']
        else:
            folders = list(candidates(root, started))
            if root / '导出' in folders:   # 同一轮又出了一版，软件会把上一版从 导出 挪进 导出/旧版，那不是另外交的；用户自己要的「旧版」夹，导出 里不会同时放着这一轮的片子
                folders = [d for d in folders if d != root / '导出' / '旧版']
            named = [d for d in folders if re.search(r'片段|切片|clips?', d.name, re.I)]
            if not folders and not (assigned or bounded or clips):
                return []
            options = named or folders
            if len(options) != 1:
                return [reason + '没核，无法确定这一轮实交片段的目录。']
            folder = options[0]
        files = inventory(folder, video=rules.get('video'))
        errors = issues(rules, files)
        if counts is not None:
            missed = sum(seconds is None for seconds in files.values())
            counts['checked'] += len(files) - missed
            counts['unchecked'] += missed or int(not files)
            counts['failed'] += sum('实测' in e or e.startswith('要求 ') for e in errors)
        if reason:
            errors.append(reason)
        if assigned and files and not has_receipt(root, started, receipt(root, rules, files)):
            errors.append('片源分配没核。请用 footage 对照当前片段单和实交文件核对，不能凭文件名猜片源。')
        if not errors:
            return []
        return [folder.relative_to(root).as_posix() + ' 内的片段需复核。' + ''.join(errors)]
    except ValueError as exc:
        return [str(exc)]
    except OSError:
        return ['没核完，请检查实交目录、文件和读取权限。']


def auto_ready(root, manuscript):
    """Whether `footage --auto --text 稿` copied once would fill in what is owed: Pillow there, and every time and page the draft cites
    found once (the step --auto takes before it draws anything; ffprobe reads the lengths). Anything else, or any doubt, is no."""
    try:
        from . import auto, main, references
        reel = main.load_reel()
        if reel is None or reel.Image is None:
            return False
        path = (root / manuscript).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            return False
        docs = [p for p in path.parent.iterdir() if p.with_suffix('') == path.with_suffix('') and p.suffix.lower() in script.TEXT and script.regular(p)]
        groups = references.group({p: list(references.entries(script.lines_of(p, True))) for p in sorted(docs)})
        images = []
        videos, _ = script.documents(root, 0, images=images)
        if not groups:
            return False
        auto.resolve(reel, groups, videos, images)
        return True
    except Exception:
        return False


def handover(given):
    root = Path(given['work']).resolve()
    files, reasons = {}, set()
    counts = dict(checked=0, failed=0, unchecked=0)
    token = script.READS.set((root, files, reasons))
    try:
        answer = clip_counts(root, float(given['started']), given.get('task') or '', counts)
        if answer:
            reasons.add('实交片段数量和时长')
        try:
            commands = {}
            manuscripts = script.review(given, commands, counts)
        except script.BAD:
            commands.clear()
            reasons.add('实交文稿逐句对片')
            manuscripts = ['未核逐句对片，无法读取本轮文稿或凭据。请确认目录可读，重新运行 footage。']
    finally:
        script.READS.reset(token)
    missing = [x for x in answer + manuscripts if '未核' in x or '没核' in x]
    if answer and counts['unchecked'] and not counts['failed']:
        answer = [dict(said=x, fixable=False) if '读不到有效画面或时长' in x else x for x in answer]
    # 片段实测原本就退回。文稿核对受开关控制，只有照抄一次就能消掉的未核宽档也算能改
    # 和别的能补的未核在那一次退回里并成一组。--draft 只出带问号的草表，要看片填秒数，照抄消不掉，不算。
    pages = '实交文稿的页码' in reasons and '实交文稿逐句对片' not in reasons   # 只有页码要核的，照抄哪条命令都消不掉
    for i, x in enumerate(manuscripts):
        if i not in commands:
            answer.append(x if given.get('strict') is True and not pages else dict(said=x, fixable=False))
            continue
        head, run, path, draft = commands[i]
        if pages:
            answer.append(dict(said=head, fixable=False))
            continue
        ready = not draft and auto_ready(root, path)
        if not ready and given.get('strict') is not True:
            answer.append(dict(said=head, fixable=False))
            continue
        said = head + '\n' + ('照抄这条命令补上：' if ready else '') + run
        item = dict(said=said, fixable=True, run=run) if ready else dict(said=said)
        if given.get('path_args'):
            item['resume_args'] = ['--draft' if draft else '--auto', '--text', './' + path if path.startswith('-') else path]
        answer.append(item if ready or given.get('path_args') else said)
    state = '未核' if missing else '没过' if answer else '通过' if reasons else '不适用'
    if missing and not counts['unchecked']:
        counts['unchecked'] = len(missing)
    detail = dict(handover=True, files=list(files), versions=files, counts=counts,
                  trigger='、'.join(sorted(reasons)) or '未触发片段或文稿核对', state=state, missing=missing)
    return answer, detail


if __name__ == '__main__':
    given = json.loads(sys.stdin.buffer.read().decode('utf-8'))
    answer, detail = handover(given)
    sys.stderr.buffer.write((json.dumps(detail, ensure_ascii=False) + '\n').encode('utf-8'))
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode('utf-8'))
