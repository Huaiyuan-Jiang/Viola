"""Versioned review ledger. Only successful plugin calls produce cut.review events."""
import hashlib
import json
import re
from pathlib import Path

from .card_window import check_path
from .main import Bad
from .delivery_facts import NeedsEvidence

USAGE = '审片用 cut review --file 文件 --verdict fix --must "L12 错字" 或 --must "3.5 遮挡" --evidence 截图，补录加 --from-message 消息号，补位置加 --locate 编号，复核用 --verdict pass --resolve 编号，查未清用 cut review --pending。'
ACTIONS = ('withdraw', 'dispute', 'cancel', 'uphold', 'withdraw_message')
GUIDE = ('原审片员撤误报用 cut review --withdraw 编号。Viola用 cut review --dispute 编号 --reason "依据原文第几行或实测值"。'
         '审片员裁定用 cut review --cancel 编号 --reason "撤销依据" 或 cut review --uphold 编号 --reason "维持依据"。')

TEXT = {'.txt', '.md', '.csv', '.tsv', '.srt', '.vtt', '.json'}
IMAGE = {'.jpg', '.jpeg', '.png', '.webp'}
MEDIA = {'.mov', '.mp4', '.mkv', '.webm', '.wav', '.mp3', '.m4a', '.avi', '.m4v'}
KINDS = ('must', 'suggest', 'confirm')


def file(root, name):
    if not isinstance(name, str) or name.startswith('.') and not name.startswith('.creator/scratch/'):
        raise ValueError('只用项目内的成品或草稿。')
    path = check_path(root, name)
    if path.suffix.lower() not in TEXT | IMAGE | MEDIA or not path.stat().st_size:
        raise ValueError('需要非空的文稿、图片或音视频。')
    return path


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def records(root, scratch, started, kinds=('cut.review',)):
    box = '.creator/headless' if 'headless' in Path(scratch).parts else '.creator'
    folder = root / box / 'jobs'
    if not folder.exists():
        return []
    from .ops import project_entry
    folder = project_entry(root, box + '/jobs')
    events = []
    for d in folder.iterdir():
        if not d.name.isdecimal():
            continue
        try:
            name = f'{box}/jobs/{d.name}/events.jsonl'
            path = project_entry(root, name)
            if not path.exists():
                continue
            with check_path(root, name).open(encoding='utf-8-sig') as stream:
                for line in stream:
                    if not any(k in line for k in kinds):
                        continue
                    row = json.loads(line)
                    if row.get('kind') in kinds and row['t'] >= started:
                        events.append(row)
        except (Bad, OSError, KeyError, ValueError, TypeError) as exc:
            raise ValueError(f'第 {d.name} 号审片记录不完整，请重新核对。') from exc
    return sorted(events, key=lambda e: e['t'])


def family(name):
    return re.sub(r'(?i)[_-]v\d+(?=\.[^.]+$)', '', name).casefold()


def can_recheck(root, scratch, seat, original):
    if not seat or seat in ('owner', 'viola'):
        return False
    config = ('.creator/headless' if 'headless' in Path(scratch).parts else '.creator') + '/project.json'
    from .ops import project_entry
    if not project_entry(root, config).is_file():
        return original == seat
    seats = json.loads(check_path(root, config).read_text('utf-8-sig'))['seats']
    role = seats.get(seat, {})
    return role.get('trade') == '审片' or role.get('title') == '审片员'


def unfiled(root, scratch, started, rows):
    """An answer without a form must not silently turn into a clean bill of health."""
    box = '.creator/headless' if 'headless' in Path(scratch).parts else '.creator'
    from .ops import project_entry
    config, log = [box + '/' + f for f in ('project.json', 'events.jsonl')]
    if not all(project_entry(root, name).is_file() for name in (config, log)):
        return []
    seats = json.loads(check_path(root, config).read_text('utf-8-sig'))['seats']
    reviewers = {k for k, v in seats.items() if v.get('trade') == '审片' or v.get('title') == '审片员'}
    asks, missing = {}, []
    with check_path(root, log).open(encoding='utf-8-sig') as stream:
        for n, line in enumerate(stream, 1):
            if not line.strip():
                continue
            e = json.loads(line)
            if e.get('kind') != 'msg' or e.get('t', 0) < started:
                continue
            if e.get('ask') and e.get('to') in reviewers:
                asks[e['id']] = e
            ask = asks.get(e.get('re'))
            if not ask or ask['to'] != e.get('sender'):
                continue
            if any(v.get('action') == 'withdraw_message' and v['by'] == ask['to']
                   and v['message'] == e['id'] and v['t'] > e['t'] for v in rows):
                continue
            if any(v.get('by') == ask['to'] and ask['t'] <= v['t'] <= e['t'] and
                   (any(i.get('kind') == 'must' for i in v['items']) or
                    (v.get('action') in ('uphold', 'retry', 'archive') and v['issue'] in e['text']))
                   for v in rows):
                continue
            reason = next((s for s in e['text'].splitlines() if re.search(
                r'不能交|(?:^|\s|[，。])(?:有\s*[1-9]\d*\s*处)?必须改(?:\s|[，。*：:]|$)', s.strip('* '))), '')
            if reason and not re.search(r'必须改[：:\s]*[0零]\s*条', reason):
                if any(v.get('by') == ask['to'] and v.get('message') == e.get('id') and
                       v['t'] > e['t'] and any(i.get('kind') == 'must' for i in v['items']) for v in rows):
                    continue
                missing.append(f'未核。审片回复第 {n} 行未按表登记，位置不明。「{reason[:160]}」请由原审片员加 --from-message {e.get("id")} 逐条补录。若整条回复误报，原审片员用 cut review --withdraw-message {e.get("id")}。' + USAGE)
    return missing


def pending(root, scratch, started=0, rows=None, *, digest=None):
    issues, closed, latest = {}, {}, {}
    for event in records(root, scratch, started) if rows is None else rows:
        if event.get('action') == 'withdraw_message':
            continue
        path = event['path']
        if event.get('action'):
            ident = event['issue']
            item = issues.get(ident)
            if not item or item['sha256'] != event['sha256'] or item['path'] != path:
                continue
            action = event['action']
            if action in ('withdraw', 'cancel'):
                issues.pop(ident)
                closed.pop(ident, None)
            elif action == 'dispute':
                item['dispute'] = event['reason']
            elif action in ('uphold', 'retry', 'archive'):
                item['ruling'] = event['reason']
                item['rounds'] = event['rounds']
                item['last_ask'] = event.get('ask')
                item.pop('dispute', None)
                if action == 'archive':
                    item['archived'] = True
            continue
        latest[family(path)] = event
        for item in event['items']:
            if item.get('resolves'):
                continue
            previous = {key: value for key, value in issues.get(item['id'], {}).items()
                        if key in ('rounds', 'last_ask', 'archived', 'ruling', 'dispute')}
            issues[item['id']] = dict(previous, **item, path=path, sha256=event['sha256'],
                                      reviewer=event.get('by'), filed=event['t'])
            closed.pop(item['id'], None)
        for ident in event.get('resolves', []):
            if ident in issues and event['verdict'] == 'pass' and event['sha256'] != issues[ident]['sha256']:
                closed[ident] = event
    stale, digests = [], {}
    for event in latest.values():
        path = event['path']
        try:
            digests[path] = (digest or sha)(file(root, path))
        except (Bad, OSError, ValueError):
            pass
        if digests.get(path) != event['sha256']:
            if not dismissed_only(event, issues.values()):
                stale.append(path)
    for ident, event in closed.items():
        path = event['path']
        if latest[family(path)]['path'] == path and digests.get(path) == event['sha256']:
            issues.pop(ident, None)
    return list(issues.values()), stale


def why_stale(root, path):
    """审过的那份为什么不算了。不在了和变了，对用户说的是两句话；有这个文件却读不出的，两样都不能说。"""
    if not (root / path).exists():
        return '已不在原处'
    try:
        with (root / path).open('rb') as stream:
            stream.read(1)
    except OSError:
        return '一时读不出'
    return '内容变了'


def flat(say):
    """写成几行的意见并成一行。退回时一行算一处，拆开就认不出是谁提的，写了原因也不会告诉用户。"""
    return re.sub(r'\s*[\r\n]+\s*', ' ', say.strip())


def describe(item):
    where = '位置不明'
    if 'line' in item:
        where = f"第 {item['line']} 行"
    elif 'at' in item:
        where = f"{item['at']:g} 秒"
    if item.get('lines'):
        where = '第 ' + '、'.join(map(str, item['lines'])) + ' 行'
    return f"{item['path']} {where}〔{item['id']}〕{flat(item['say'])}"


def advice(item):
    ident = item['id']
    if item.get('archived'):
        return f'两轮没谈拢。{describe(item)}。已留档，未认定通过。{item["ruling"]}'
    if item.get('dispute'):
        return (f'待审片员裁定。{describe(item)}。异议依据为{item["dispute"]}。'
                f'请交原审片员或其他审片员。python .creator/kit/tool.py ask {item["reviewer"]} '
                f'"请用 cut review --pending 核对异议 {ident}，用 --cancel 或 --uphold 加 --reason 裁定。"')
    ruling = '审片员维持意见，依据为' + item['ruling'] + '。' if item.get('ruling') else ''
    return (f'必须改尚未复核。{describe(item)}。{ruling}改后请审片员执行 cut review --file "{item["path"]}" '
            f'--verdict pass --resolve {ident}。若有异议，Viola用 cut review --dispute {ident} --reason "写出核对依据"。'
            f'原审片员认错可用 cut review --withdraw {ident}。')


def still_there(name, item, by):
    """这条成片自己带着的一条必须改，这件活的审片记录里没有的：以前的活里审片员提的，或者用户自己在「剪辑」里写的。片子还是那一版，就是没改。"""
    say, at = flat(item['say']), item.get('at')
    if by == '本人':
        return f'{name}{"" if at is None else f" 第 {at:g} 秒"}，用户自己在「剪辑」里写了意见「{say}」，这一版还没有改。改好再出一版。'
    return f'必须改尚未复核。{describe(dict(dict(say=say, id="以前提的") if at is None else dict(say=say, at=at, id="以前提的"), path=name))}。改好再出一版，请审片员对着新的一版再看一遍。'


def mine(root, scratch, mates):
    """这件活是谁的：项目里不在 mates（别的几位）里的那一位；临时加进来、项目里没记的是空的；说不准的回 None。"""
    from .ops import project_entry
    name = ('.creator/headless' if 'headless' in Path(scratch).parts else '.creator') + '/project.json'
    if not mates or not project_entry(root, name).is_file():
        return None
    left = set(json.loads(check_path(root, name).read_text('utf-8-sig'))['seats']) - {m.get('seat') for m in mates if isinstance(m, dict)}
    return None if len(left) > 1 else ''.join(left)


def askers(root, scratch, started, by):
    """这件活开始以后，请 by 看过的有哪几位。"""
    from .ops import project_entry
    name = ('.creator/headless' if 'headless' in Path(scratch).parts else '.creator') + '/events.jsonl'
    if not project_entry(root, name).is_file():
        return set()
    with check_path(root, name).open(encoding='utf-8-sig') as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    return {e.get('sender') for e in rows if e.get('kind') == 'msg' and e.get('ask') and e.get('to') == by and e.get('t', 0) >= started}


def concerns(item, me, mates, reply, asking=()):
    """这一条归不归这件活管。小薇最后交给用户，都归她。别的成员：审片员自己提的不退给他自己；同时在做别的片子的不替人写原因。
    回话说到这个文件的归他。请那位审片员看过的也归他；只有别的几位也请过（asking）、他说的又是别的文件，才算那几位的。"""
    if me is None or me == 'viola':
        return True
    asked, by = {m.get('seat'): m.get('asked') for m in mates if isinstance(m, dict)}, item.get('reviewer')
    if by == me or not me and by not in asked:
        return False
    stem, _, kind = family(Path(item['path']).name).rpartition('.')
    said = (reply or '').casefold()
    return stem in said or bool(asked.get(by)) and (f'.{kind}' not in said or not set(asked) & set(asking))


def dismissed_only(row, issues):
    return (row['verdict'] == 'fix' and bool(row['items'])
            and all(i['kind'] == 'must' for i in row['items'])
            and not any(family(i['path']) == family(row['path']) and not i.get('archived') for i in issues))


def current(rows):
    """Decisions do not attest to a new version or give a fresh pass."""
    return [row for row in rows if not row.get('action')]


def warnings(work, scratch, started, *, notices=None, dismissed=None, standing=None, mates=(), reply=''):
    """审片记录里还没清的几句。必须改的、等裁定的是平常的句子；没登记、版本变了、记录不全的是 NeedsEvidence。
    notices 收两轮没谈拢的，不再退。standing 收记录里有的必须改 (文件, 第几秒, 原话)。mates、reply：这件活里别的几位和回话，认哪几条归它管（concerns）。"""
    try:
        rows = records(Path(work), scratch, started)
        items, stale = pending(Path(work), scratch, started, rows)
        out = [NeedsEvidence('review_unfiled', line) for line in unfiled(Path(work), scratch, started, rows)]
        if dismissed is not None:
            # Do not send the same timed objection back from the export's proof.
            for row in rows:
                if row.get('action') in ('cancel', 'withdraw', 'archive') and 'at' in row:
                    dismissed.add((row['path'], row['sha256'], row['at'], row['say'], row['reviewer']))
                for item in row['items']:
                    if item['kind'] == 'must' and 'at' in item:
                        dismissed.discard((row['path'], row['sha256'], item['at'], item['say'], row['by']))
        out.extend(NeedsEvidence('review_stale', f'未核。{p} {why_stale(Path(work), p)}，旧结论失效，请重新打开当前版审片。') for p in stale)
        me = mine(Path(work), scratch, mates)
        for item in items:
            if item['kind'] == 'must' and standing is not None:
                standing.add((item['path'], item.get('at'), item['say']))
            if item['kind'] == 'must' and concerns(item, me, mates, reply, askers(Path(work), scratch, started, item.get('reviewer')) if me not in (None, 'viola') else ()):
                if item.get('archived'):
                    if notices is not None:
                        notices.append(advice(item))
                else:
                    out.append(advice(item))
        return out
    except (Bad, OSError, ValueError, TypeError, KeyError, RecursionError):
        return [NeedsEvidence('review_missing', '未核。审片记录不完整，请检查项目的任务记录并重新审片。')]


def decision(ctx, item, action, reason, ask=None):
    rounds = item.get('rounds', 0)
    if action in ('uphold', 'retry'):
        if not ask or ask != item.get("last_ask"):
            rounds += 1
        if rounds >= 2:
            action = 'archive'
    ctx['emit']('review', path=item['path'], sha256=item['sha256'], items=[], action=action,
                issue=item['id'], reviewer=item['reviewer'], by=ctx['seat'], reason=reason,
                rounds=rounds, ask=ask, say=item['say'], **({'at': item['at']} if 'at' in item else {}))
    return action


def decide(root, scratch, args, ctx):
    try:
        keys = [k for k in ACTIONS if getattr(args, k) is not None]
        if (len(keys) != 1 or args.file or args.target or args.resolve or args.locate or args.evidence
                or args.verdict or args.pending or args.from_message is not None or any(getattr(args, k) for k in KINDS)):
            return '撤回、异议或裁定请单独提交。' + GUIDE, 1
        action = keys[0]
        ident = getattr(args, action)
        if action == 'withdraw_message':
            box = '.creator/headless' if 'headless' in Path(scratch).parts else '.creator'
            seat = ctx.get('seat')
            if callable(ctx.get('emit')) and can_recheck(root, scratch, seat, None):
                with check_path(root, box + '/events.jsonl').open(encoding='utf-8-sig') as stream:
                    for line in stream:
                        msg = json.loads(line) if line.strip() else {}
                        if (msg.get('kind') == 'msg' and msg.get('re') and msg.get('id') == int(ident)
                                and msg.get('sender') == seat):
                            ctx['emit']('review', items=[], action=action, message=int(ident), by=seat)
                            return '已撤回这条未登记的回复。已入库意见仍按各自编号复核。', 0
            return '请由原审片员用 cut review --withdraw-message 消息号 撤回本人的回复。', 1
        item = next((i for i in pending(root, scratch)[0] if i['id'] == ident), None)
        if not item or (action != 'withdraw' and item['kind'] != 'must'):
            return '找不到可处理的意见。请用 cut review --pending 核对编号。', 1
        seat = ctx.get('seat')
        reason = (args.reason or '').strip()
        if not callable(ctx.get('emit')):
            return '未核。缺任务记录，请在项目任务中执行 cut review --pending。', 1
        if action == 'dispute':
            if seat != 'viola':
                return '只能由Viola带依据提出异议。' + GUIDE, 1
            if item.get('dispute') or item.get('archived'):
                return advice(item), 1
        elif not can_recheck(root, scratch, seat, item['reviewer']):
            return '请由项目审片员裁定，Viola不能自行销项。' + GUIDE, 1
        elif action == 'withdraw':
            if item['reviewer'] != seat:
                return '只有提出这条意见的审片员能直接撤回。' + GUIDE, 1
        elif not item.get('dispute'):
            return '没有等候裁定的异议。' + GUIDE, 1
        if action != 'withdraw' and (not reason or reason in {
                '写出核对依据', '写明原文或实测依据', '依据原文第几行或实测值', '撤销依据', '维持依据', '核对依据'}):
            return '缺少依据。' + GUIDE, 1
        ask = active_request(root, scratch, ctx, item) if action == 'uphold' else None
        result = decision(ctx, item, action, reason or '原审片员撤回', ask)
        if result == 'archive':
            return advice(dict(item, archived=True, ruling=reason)), 0
        if result == 'dispute':
            return '异议已登记。请再用 ask 送审。' + advice(dict(item, dispute=reason)), 0
        if result == 'uphold':
            return '审片员维持意见，仍须凭改后版本复核。' + describe(item), 0
        return '已撤销这条意见，未登记为改后通过。' + describe(item), 0
    except (Bad, OSError, ValueError, KeyError, TypeError):
        return '未核。请检查任务和审片记录，再用 cut review --pending。', 1


def active_request(root, scratch, ctx, item):
    box = '.creator/headless' if 'headless' in Path(scratch).parts else '.creator'
    name = box + '/events.jsonl'
    if not (root / name).exists():
        return
    ask = None
    with check_path(root, name).open(encoding='utf-8-sig') as stream:
        for line in stream:
            if not line.strip():
                continue
            msg = json.loads(line)
            if msg.get('kind') != 'msg' or msg.get('t', 0) < item['filed']:
                continue
            if msg.get('sender') == 'viola' and msg.get('ask') and msg.get('to') == ctx['seat']:
                ask = msg['id'] if item['id'] in msg['text'] else None
            if ask and msg.get('re') == ask and msg.get('sender') == ctx['seat']:
                ask = None
    return ask


def failed_round(root, scratch, ctx, item, reason):
    """A failed recheck counts once per explicit request from Viola, not per command."""
    if item.get('archived') or item.get('dispute') or not callable(ctx.get('emit')):
        return
    ask = active_request(root, scratch, ctx, item)
    if ask and ask != item.get('last_ask'):
        return decision(ctx, item, 'retry', reason, ask)


def classify(path, args, length, root):
    from . import review_facts
    from .proof import review_items
    suffix = path.suffix.lower()
    rows = []
    if suffix in TEXT:
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError('文本超过 8 MiB，请拆成小文件后再审。')
        rows = path.read_text('utf-8-sig').splitlines()
    items, errors = [], []
    for kind in KINDS:
        for i, raw in enumerate(getattr(args, kind), 1):
            try:
                item = dict(say=raw.strip(), kind=kind)
                if not item['say']:
                    raise ValueError('缺少意见。')
                match = re.fullmatch(r'(?:L|第\s*)(\d+(?:\s*[,，、]\s*\d+)*)\s*行?(?:\s*[:：]\s*|\s+)(.+)', raw.strip())
                if match:
                    numbers = list(dict.fromkeys(map(int, re.split('[,，、]', match[1]))))
                    if any(not 1 <= n <= len(rows) for n in numbers):
                        raise ValueError(f'行号须在 1 到 {len(rows)} 之间。')
                    n = numbers[0]
                    hashes = [hashlib.sha256(rows[j-1].encode()).hexdigest() for j in numbers]
                    item.update(line=n, say=match[2], original=rows[n-1][:300], line_sha=hashes[0])
                    if len(numbers) > 1:
                        item.update(lines=numbers, line_hashes=hashes)
                elif suffix in IMAGE and raw.startswith('图 '):
                    item['at'] = 0
                elif suffix in MEDIA:
                    if not length:
                        raise ValueError('片长未核，请检查文件能否打开。')
                    from .proof import ITEM, clock_s
                    match = ITEM.match(raw)
                    if match and any(clock_s(t) > length for t in match.groups()[:2] if t):
                        raise ValueError(f'时间须在 0 至 {length:g} 秒之间。')
                    parsed = review_items([raw], length)[0]
                    if parsed.get('at', 0) > length:
                        raise ValueError(f'时间须在 0 至 {length:g} 秒之间。')
                    item.update(parsed)
                if 'line' not in item and 'at' not in item:
                    item['location'] = '位置不明'
                if kind == 'must':
                    for problem in review_facts.errors(root, item, rows, length):
                        errors.append(f'驳回 --must 第 {i} 条「{raw}」。{problem}请更正事实或用 --confirm 标明疑问。')
                items.append(item)
            except (ValueError, IndexError) as error:
                errors.append(f'--{kind} 第 {i} 条「{raw}」{error}')
    return items, errors


def submit(root, scratch, args, ctx, path, length=None):
    try:
        target = file(root, path)
        digest = sha(target)
        if length is None and target.suffix.lower() in MEDIA:
            from .handover import length as duration
            length = duration(target)[0]
        items, errors = classify(target, args, length, root)
        if args.verdict not in ('pass', 'fix', 'unsure') or bool(args.must) != (args.verdict == 'fix'):
            errors.append('有必须改用 fix 并写 --must，没有用 pass 或 unsure。')
        evidence = []
        for n, name in enumerate(args.evidence, 1):
            try:
                img = file(root, name)
                if img.suffix.lower() not in IMAGE:
                    raise ValueError()
                evidence.append(dict(path=name, sha256=sha(img)))
            except (Bad, OSError, ValueError):
                errors.append(f'--evidence 第 {n} 张「{name}」需要项目内的截图。')
        if args.from_message and not args.must:
            errors.append('补录原回复须用 --must 逐条列明。')
        if args.locate:
            old = {i['id']: i for i in pending(root, scratch)[0]}.get(args.locate)
            if (not old or old.get('archived') or not old.get('location') or old['kind'] != 'must' or old['path'] != path
                    or old['sha256'] != digest or not ctx.get('seat') or ctx['seat'] != old['reviewer']):
                errors.append('补位置只用于位置不明的原版意见。若是误报，原审片员用 cut review --withdraw ' + args.locate + '。')
            elif (len(items) != 1 or items[0]['kind'] != 'must' or items[0].get('location')
                  or items[0]['say'].removeprefix('图 ') != old['say'] or args.resolve):
                errors.append(f'误报用 cut review --withdraw {args.locate}。补位置须保留原话。cut review --file "{path}" --verdict fix --locate ' + args.locate + ' --must "L2 ' + old['say'] + '"。')
            else:
                evidence = old.get('evidence', []) + evidence
        if args.resolve:
            if not ctx.get('seat') or ctx.get('seat') in ('owner', 'viola'):
                return ('请由审片员核对改后版本，不能自己销项。若不同意请执行 cut review --dispute '
                        + args.resolve[0] + ' --reason "写明原文或实测依据"。'), 1
            old = {i['id']: i for i in pending(root, scratch)[0]}
            for ident in dict.fromkeys(args.resolve):
                item = old.get(ident)
                if not item or family(item['path']) != family(path):
                    errors.append(f'找不到本文件的待核编号 {ident}，先用 cut review --pending。')
                elif not can_recheck(root, scratch, ctx.get('seat'), item.get('reviewer')):
                    errors.append(f'{ident} 请由项目审片员复核。')
                elif item.get('archived'):
                    errors.append(advice(item))
                elif item.get('dispute'):
                    errors.append(advice(item) + GUIDE)
                elif args.verdict != 'pass':
                    errors.append(f'复核写 cut review --file "{path}" --verdict pass --resolve {ident}。')
                elif item['kind'] != 'must' and item['sha256'] == digest:
                    errors.append(f'{ident} 是建议或疑问。误报由原审片员用 cut review --withdraw {ident} 收回。')
                elif item['sha256'] == digest or item.get('location'):
                    reason = '原版未标明位置' if item.get('location') else '文件内容与登记时相同'
                    hint = (f'误报由原审片员执行 cut review --withdraw {ident}。' if ctx['seat'] == item['reviewer']
                            else '有异议请Viola用 cut review --dispute ' + ident + ' --reason "核对依据"。')
                    if item.get('location'):
                        hint += f'若确需改，请在原版补位置。cut review --file "{item["path"]}" --locate {ident} --verdict fix --must "L2 {item["say"]}"'
                    if item['kind'] == 'must' and failed_round(root, scratch, ctx, item, reason) == 'archive':
                        hint = '两轮没谈拢，已留档，交片时软件会告诉用户，停止重试。'
                    errors.append(f'{ident} 未清。{reason}。' + hint)
                elif target.suffix.lower() in TEXT:
                    rows = target.read_text('utf-8-sig').splitlines()
                    existing = {hashlib.sha256(row.encode()).hexdigest() for row in rows}
                    if (not item.get('line') or max(item.get('lines', [item['line']])) > len(rows)
                            or existing.intersection(item.get('line_hashes', [item['line_sha']]))):
                        reason = '原行未改、只挪了位置或行号缺失'
                        if item['kind'] == 'must' and failed_round(root, scratch, ctx, item, reason) == 'archive':
                            errors.append(f'{ident} 两轮没谈拢，已留档，交片时软件会告诉用户，停止重试。')
                        else:
                            errors.append(f'{ident} {reason}。误报由原审片员执行 cut review --withdraw {ident}。')
                else:
                    previous = {e['sha256'] for e in item.get('evidence', [])}
                    if evidence and all(e['sha256'] not in previous for e in evidence):
                        continue
                    reason = '缺少改后新截图'
                    if item['kind'] == 'must' and failed_round(root, scratch, ctx, item, reason) == 'archive':
                        errors.append(f'{ident} 两轮没谈拢，已留档，交片时软件会告诉用户，停止重试。')
                    else:
                        errors.append(f'{ident} 未核。请用 cut review --file "{path}" --verdict pass --resolve {ident} --evidence 改后截图.png')
        if errors:
            return '\n'.join(errors + ['本次未登记审片结论。' + USAGE]), 1
        if not callable(ctx.get('emit')) or sha(target) != digest:
            return '未核。缺任务记录或文件已变，请在当前任务重新打开文件再审。', 1
        for item in items:
            item['evidence'] = evidence
            item['id'] = args.locate or hashlib.sha256(json.dumps([path, digest, ctx.get('seat'), item], sort_keys=True).encode()).hexdigest()[:12]
        if args.resolve:
            for ident in args.resolve:
                issue = old[ident]
                proof = evidence or [dict(path=path, line=issue['line'], sha256=digest)]
                items.append(dict(kind='confirm', resolves=[ident], evidence=proof,
                                  id=ident, say='已复核', **{k: issue[k] for k in ('at', 'line') if k in issue}))
        ctx['emit']('review', path=path, sha256=digest, items=items, verdict=args.verdict,
                    by=ctx.get('seat'), message=args.from_message, resolves=args.resolve, evidence=evidence)
        return '\n'.join([f'审片已登记。{path} 版本 {digest[:12]}。'] +
                         [describe(dict(item, path=path)) for item in items]), 0
    except (Bad, ValueError, OSError, TypeError, KeyError, OverflowError):
        return '未核。请检查项目内文件、位置和审片记录。\n' + USAGE, 1
