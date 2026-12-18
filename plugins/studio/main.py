"""项目工具。项目内的提议不带执行权限，窗口确认的队列和规则另存。"""
import json
import os
import re
import uuid
from pathlib import Path

from . import commands

HELP = """studio usage 按项目和模型查已上报的用量，缺报不当作零，费用不等于账单。
studio board 查看桌面最近同步的匿名项目进度及本项目的排队和监测数量。
studio queue "任务" 或 studio watch "目录" "任务" 提交确认，定时用 timer，插话用 tell，提问用 ask owner。
studio key 请用户在卡片填密钥，勿传凭据。cut history help 查分版恢复。
用户要改外观才用 studio style clean，可换 roomy 或 standard，可选 width=760 gap=12 radius=8。只提议，用户预览后采用。\n""" + commands.HELP
SECRET = re.compile(r'(?i)(?:\b(?:sk-|AIza|AKIA|gh[pousr]_|xox[baprs]-)[\w.-]{4,}|(?:api[_ -]?key|password|bearer|token|密钥|口令)\s*[:=： ]\s*\S+|[a-z0-9_+/=-]{28,})')
FIELDS = ('input', 'output', 'cache_read', 'cache_write', 'total', 'cost')


def inside(root, *parts):
    path = root.joinpath(*parts)
    if path.resolve() != path:
        raise ValueError
    return path


def read(path):
    if path.stat().st_size > 512000 or path.stat().st_nlink != 1:
        raise ValueError
    obj = json.loads(path.read_bytes())
    if not isinstance(obj, dict):
        raise ValueError
    return obj


def label(value):
    return value if isinstance(value, str) and len(value) <= 120 and not SECRET.search(value) else ''


def episode_of(entry):
    """一份任务只记到一集。多个集名、变更清单被截断或还在工作都只进项目总数。"""
    try:
        result = read(inside(entry, 'result.json'))
        files = result.get('changed')
        if not isinstance(files, list) or result.get('changed_total', len(files)) != len(files):
            return ''
        names = {match[1] for p in files if isinstance(p, str)
                 and (match := re.fullmatch(r'时间线/([^/]+)\.json', p.replace('\\', '/'), re.I))}
        return label(names.pop()) if len(names) == 1 else ''
    except (OSError, ValueError, RecursionError):
        return ''


class Ledger:
    def __init__(self):
        self.rows, self.jobs, self.missing = {}, 0, 0

    def add(self, key, values, first):
        row = self.rows.setdefault(key, dict(base=key[0], model=key[1], jobs=0, records=0))
        row['jobs'] += int(first)
        row['records'] += 1
        for k, v in values.items():
            row[k] = row.get(k, 0) + v

    def report(self):
        return dict(jobs=self.jobs, missing=self.missing, models=[self.rows[k] for k in sorted(self.rows)])


def usage(work):
    """逐行读，不计上下文水位。只合并底座实际给出的列，整轮输出与分次输入可分别上报。"""
    jobs = inside(work, '.creator', 'jobs')
    project, episodes = Ledger(), {}
    for entry in jobs.iterdir() if jobs.is_dir() else ():
        if not entry.name.isdecimal():
            continue
        ledgers = [project]
        if name := episode_of(entry):
            ledgers.append(episodes.setdefault(name, Ledger()))
        seen, partial = set(), False
        try:
            meta = read(inside(entry, 'job.json'))
            base = label(meta.get('base'))
            path = inside(entry, 'events.jsonl')
            if path.stat().st_nlink != 1:
                raise ValueError
            with path.open('rb') as stream:
                for line in stream:
                    if b'"usage"' not in line:
                        continue
                    try:
                        e = json.loads(line)
                    except (ValueError, RecursionError):
                        partial = True
                        continue
                    if not isinstance(e, dict) or e.get('kind') != 'usage' or e.get('scope') == 'context':
                        continue
                    values = {k: e[k] for k in FIELDS if type(e.get(k)) in (float, int)
                              and 0 <= e[k] < 10**16 and (k == 'cost' or isinstance(e[k], int))}
                    if e.get('known') is False or not values:
                        partial = True
                        continue
                    model = label(e.get('model')) or label(meta.get('model'))
                    key = (base, model)
                    for ledger in ledgers:
                        ledger.add(key, values, key not in seen)
                    seen.add(key)
        except (OSError, ValueError, RecursionError):
            partial = True
        for ledger in ledgers:
            ledger.jobs += 1
            ledger.missing += int(partial or not seen)
    return dict(**project.report(), episodes=[dict(episode=k, **episodes[k].report()) for k in sorted(episodes)])


def propose(work, args):
    op = args[0]
    if (op, len(args)) not in {('key', 1), ('queue', 2), ('watch', 3)}:
        raise ValueError
    if any(not a.strip() or len(a) > 4000 or '\0' in a or SECRET.search(a) for a in args[1:]):
        raise ValueError
    item = dict(kind=op)
    if op != 'key':
        item['text'] = args[-1].strip()
    if op == 'watch':
        parts = args[1].replace('\\', '/').split('/')
        if any(not p or p.startswith('.') or ':' in p for p in parts) or not inside(work, *parts).is_dir():
            raise ValueError
        item['dir'] = '/'.join(parts)
    home = inside(work, '.creator', 'studio')
    home.mkdir(exist_ok=True)
    if sum(1 for _ in home.glob('*.json')) >= 101:
        raise ValueError
    temp = inside(home, uuid.uuid4().hex + '.tmp')
    with temp.open('xb') as out:
        out.write(json.dumps(item, ensure_ascii=False).encode())
    os.replace(temp, temp.with_suffix('.json'))


def propose_style(work, args):
    """只往项目里放一条待选外观，不把原话、样式或路径交给窗口。"""
    if not 1 <= len(args) <= 4 or args[0] not in ('clean', 'roomy', 'standard'):
        raise ValueError
    limits = {'width': (680, 1040), 'gap': (6, 24), 'radius': (4, 20)}
    values = {}
    for arg in args[1:]:
        name, _, number = arg.partition('=')
        if name not in limits or name in values or not re.fullmatch(r'[1-9][0-9]{0,3}', number):
            raise ValueError
        low, high = limits[name]
        if not low <= int(number) <= high:
            raise ValueError
        values[name] = int(number)
    home = inside(work, '.creator', 'studio')
    home.mkdir(exist_ok=True)
    dest = inside(home, 'appearance.json')
    temp = inside(home, uuid.uuid4().hex + '.tmp')
    item = dict(id=uuid.uuid4().hex, name=args[0], **values)
    with temp.open('xb') as out:
        out.write(json.dumps(item).encode())
    try:
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def run(args, ctx):
    if not args or any(a in ('help', '-h', '--help') for a in args):
        return HELP, 0 if args else 1
    try:
        work = Path(ctx['work']).resolve(strict=True)
        if args[0] == 'style':
            propose_style(work, args[1:])
            return '已提交外观提议。请用户在「调整界面外观」对比改动前后，再决定是否采用。当前外观未改。', 0
        if args == ['usage']:
            return json.dumps(usage(work), ensure_ascii=False), 0
        if args == ['board']:
            home = inside(work, '.creator', 'studio')
            home.mkdir(exist_ok=True)
            path = inside(home, 'board.json')
            if not path.exists():
                return '已请求桌面同步看板。请保持项目打开，稍后再运行 studio board。', 1
            data = read(path)
            result = {k: n for k, n in data.items()
                               if k in ('working', 'waiting', 'idle', 'blocked', 'queued', 'watching', 'at')
                               and type(n) is int and 0 <= n < 10**13}
            result['projects'] = [{k: v for k, v in item.items()
                                   if k in ('number', 'active', 'questions', 'failed', 'members')
                                   and type(v) is int and 0 <= v < 100000}
                                  for item in data.get('projects', [])[:200] if isinstance(item, dict)]
            return json.dumps(result), 0
        if args[0] not in ('queue','watch','key'):
            return commands.run(work, args)
        propose(work, args)
        return '已提议。请用户在本项目的项目操作里确认。密钥只能由用户在卡片里填，不要索取或转述。', 0
    except (OSError, ValueError, RecursionError, TypeError, KeyError):
        return '没有完成。请核对项目、参数和目录，确认桌面已打开项目。不要在参数里放凭据。\n' + HELP, 1
