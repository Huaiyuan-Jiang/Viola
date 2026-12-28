"""metrics：发布满 72 小时后取每条视频的数据，记进项目的账，做 A/B 对比，出一页报告。命令：add、fetch、import、list、compare、report。
取数这一步是可换的通道（fetch.py），现在只有本机的小服务；用户从平台导出的表格用 import 记进来。"""
import argparse
import csv
import io
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import fetch, ledger, stats
from .ledger import Bad

USAGE = ('用法：metrics add --id 作品编号 --title 标题 --published "2025-01-15 20:00" [--platform douyin] [--group A] [--experiment 实验名]；'
         'metrics fetch [编号…|all] [--via local --site http://127.0.0.1:端口] [--early] [--again]；metrics import 表格.csv [--platform douyin] [--settled]；'
         'metrics list；metrics compare --experiment 实验名 [--metric plays] [--base A] [--min-n 10] [--min-diff 0.2] [--alpha 0.1]；'
         'metrics report [--out 数据回收/报告.md] [--html]。例如先 metrics add 登记，满 72 小时后 metrics fetch all，再 metrics report')
SETTLE_HOURS = 72
BJ = 480   # 发布时间不写时区就按北京时间（平台都按北京时间算）
ALIASES = dict(
    id=('作品id', '作品编号', '视频id', '视频编号', 'id', 'video_id'), title=('标题', '作品标题', '作品名称', 'title'), published=('发布时间', '发布日期', 'published'),
    plays=('播放', '播放量', '播放次数', 'plays'), likes=('点赞', '点赞量', '点赞数', 'likes'), comments=('评论', '评论量', '评论数', 'comments'),
    shares=('分享', '分享量', '转发', '分享数', 'shares'), favorites=('收藏', '收藏量', '收藏数', 'favorites'), completion_rate=('完播率', 'completion_rate'),
    avg_watch_seconds=('平均播放时长', '平均观看秒数', '平均播放时长(秒)', 'avg_watch_seconds'), followers_gained=('涨粉', '涨粉量', '新增粉丝', '粉丝增量', 'followers_gained'),
    group=('组', '分组', 'group'), fetched=('统计时间', '数据时间', '截至时间', 'fetched'))


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'参数写法不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='metrics', add_help=False)
    sub = p.add_subparsers(dest='op', required=True, parser_class=Parser)
    a = sub.add_parser('add', add_help=False)
    a.add_argument('--id', required=True)
    a.add_argument('--title', default='')
    a.add_argument('--published', required=True)
    a.add_argument('--platform', default='douyin')
    a.add_argument('--group', default='')
    a.add_argument('--experiment', default='')
    a.add_argument('--tz', default='+8')
    f = sub.add_parser('fetch', add_help=False)
    f.add_argument('ids', nargs='*')
    f.add_argument('--via', default='')
    f.add_argument('--site', default='')
    f.add_argument('--early', action='store_true')
    f.add_argument('--again', action='store_true')
    i = sub.add_parser('import', add_help=False)
    i.add_argument('file')
    i.add_argument('--platform', default='douyin')
    i.add_argument('--settled', action='store_true')
    i.add_argument('--tz', default='+8')
    sub.add_parser('list', add_help=False)
    c = sub.add_parser('compare', add_help=False)
    c.add_argument('--experiment', required=True)
    c.add_argument('--metric', default='plays', choices=stats.METRICS)
    c.add_argument('--base', default='A')
    c.add_argument('--min-n', type=int, default=10)
    c.add_argument('--min-diff', type=float, default=0.2)
    c.add_argument('--alpha', type=float, default=0.1)
    r = sub.add_parser('report', add_help=False)
    r.add_argument('--out', default=f'{ledger.FOLDER}/报告.md')
    r.add_argument('--html', action='store_true')
    r.add_argument('--metric', default='plays', choices=stats.METRICS)
    r.add_argument('--base', default='A')
    r.add_argument('--min-n', type=int, default=10)
    r.add_argument('--min-diff', type=float, default=0.2)
    r.add_argument('--alpha', type=float, default=0.1)
    return p


def when(text, tz='+8'):
    """发布时间文字变成秒；没写时区按东八区。"""
    import re
    m = re.fullmatch(r'(\d{4})-(\d{1,2})-(\d{1,2})[ T]+(\d{1,2}):(\d{2})(?::\d{2})?', (text or '').strip())
    z = re.fullmatch(r'(?:utc|gmt)?\s*([+-])(\d{1,2})(?::?(\d{2}))?', tz.strip(), re.I)
    if not m or not z:
        raise Bad(f'时间「{text}」或时区「{tz}」写法不对。写 "2025-01-15 20:00"，时区写 +8 这样的。')
    if int(z.group(2)) > 14 or int(z.group(3) or 0) > 59:
        raise Bad(f'时区「{tz}」写法不对。写 +8、-5 或 +05:30 这样的。')
    minutes = (int(z.group(2)) * 60 + int(z.group(3) or 0)) * (-1 if z.group(1) == '-' else 1)
    try:
        got = datetime(*map(int, m.groups()), tzinfo=timezone(timedelta(minutes=minutes)))
        if 2000 <= got.year <= 2100:
            return got.timestamp()
    except (OverflowError, OSError):
        raise Bad(f'时间「{text}」超出这台电脑能算的范围，换一个近一点的。') from None
    except ValueError:
        raise Bad(f'时间「{text}」不是一个真有的日子。') from None
    raise Bad(f'时间「{text}」超出范围，只收 2000 年到 2100 年之间的。')


def show(ts):
    try:
        return datetime.fromtimestamp(ts, timezone(timedelta(minutes=BJ))).strftime('%m-%d %H:%M')
    except (OverflowError, OSError, ValueError):
        return '（时间超出范围）'


def inside(work, raw, what, must_exist=False):
    path = Path(raw)
    path = (path if path.is_absolute() else Path(work) / path).resolve()
    root = Path(work).resolve()
    if root != path and root not in path.parents:
        raise Bad(f'{what}要在项目文件夹里面：{raw}。')
    parts = path.relative_to(root).parts
    if any(p.startswith('.') for p in parts):
        raise Bad(f'{what}不能放在 .creator 这类点开头的内部文件夹里：{raw}。')
    if any(ledger.linked(root.joinpath(*parts[:i + 1])) for i in range(len(parts))):
        raise Bad(f'{what}的路上有链接，不用：{raw}。')
    if must_exist and not path.is_file():
        raise Bad(f'{what}不存在或不是文件：{raw}。')
    return path


def add(work, a):
    if not a.id.strip() or len(a.id) > 80:
        raise Bad('作品编号要写 1 到 80 个字。')
    rows = ledger.tracks(work, writing=True)
    old = rows.get(a.id)
    rows[a.id] = dict(id=a.id, title=' '.join(a.title.split())[:100] or (old or {}).get('title', ''), platform=a.platform, published=when(a.published, a.tz),
                      group=' '.join(a.group.split())[:20], experiment=' '.join(a.experiment.split())[:40])
    ledger.save_tracks(work, rows)
    ready = rows[a.id]['published'] + SETTLE_HOURS * 3600
    return f'已登记 {a.id}（{rows[a.id]["title"] or "没写标题"}，{a.platform}，{a.group or "没分组"}）。满 72 小时是 {show(ready)}（北京时间），之后 metrics fetch 才取数。'


def snapshot(track, data, fetched, source):
    age = (fetched - track['published']) / 3600 if track.get('published') else None
    return dict(id=track['id'], platform=track['platform'], fetched=round(fetched), age_h=round(age, 1) if age is not None else None,
                settled=bool(age is not None and age >= SETTLE_HOURS), source=source, **data)


def do_fetch(work, a, now=None):
    rows = ledger.tracks(work)
    if not rows:
        raise Bad('还没有登记要跟踪的作品。先 metrics add。')
    wanted = list(rows) if not a.ids or a.ids == ['all'] else a.ids
    missing = [i for i in wanted if i not in rows]
    if missing:
        raise Bad(f'没有登记这些作品：{"、".join(missing)}。现有：{"、".join(rows)}。')
    have = {s['id'] for s in ledger.iter_snapshots(work) if s.get('settled')}
    now = time.time() if now is None else now
    out, failed, need = [], 0, 0
    for ident in wanted:
        track = rows[ident]
        if track.get('published') is None:
            out.append(f'- {ident}：没写发布时间（多半是从表格导进来的），没法算满没满 72 小时，先不取。用 metrics add --id {ident} --published "2025-01-15 20:00" 补上发布时间。')
            continue
        age = (now - track['published']) / 3600
        if age < SETTLE_HOURS and not a.early:
            out.append(f'- {ident}：才发出 {age:.0f} 小时，不到 72 小时，先不取（要提前看加 --early，那样记的数不算数）。')
            continue
        if ident in have and not a.again and age >= SETTLE_HOURS:
            out.append(f'- {ident}：满 72 小时的数已经记过了，不重取（要重取加 --again）。')
            continue
        via = a.via or track['platform']
        try:
            if via not in fetch.FETCHERS:
                raise fetch.NotReady(f'没有叫 {via} 的取数通道。有：{"、".join(fetch.FETCHERS)}。')
            data = fetch.FETCHERS[via](track, a.site)
        except fetch.NotReady as error:
            need += 1
            out.append(f'- {ident}：{error}')
            continue
        except fetch.Failed as error:
            failed += 1
            out.append(f'- {ident}：没取成。{error}')
            continue
        row = snapshot(track, data, now, via)
        ledger.append(work, row)
        out.append(f'- {ident}：已记账，{"满 72 小时" if row["settled"] else "才 %.0f 小时，不算数" % age}，播放 {data["plays"]:,}'
                   + (f'，涨粉 {data["followers_gained"]:,}' if 'followers_gained' in data else '') + '。')
    return '\n'.join(out), (1 if failed else 2 if need else 0)


def number(text):
    text = (text or '').strip().replace(',', '').replace('，', '')
    if not text or text in ('-', '--'):
        return None
    pct = text.endswith('%')
    try:
        v = float(text.rstrip('%'))
    except ValueError:
        return 'bad'
    if not math.isfinite(v) or v < 0 or v > 1e12:   # inf、nan、负数、大得不像话的，都当不是数
        return 'bad'
    return v / 100 if pct else v


MAX_TABLE = 20 * 2 ** 20


def read_table(path):
    if path.stat().st_size > MAX_TABLE:
        raise Bad('表格超过 20 MB，太大了，读不了。请只留要回收的那几个月。')
    raw = path.read_bytes()
    for coding in ('utf-8-sig', 'gb18030'):
        try:
            text = raw.decode(coding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise Bad('表格不是 UTF-8 也不是 GBK 的文字，读不了。用 Excel 另存为「CSV UTF-8」再试。')
    try:
        rows = list(csv.reader(io.StringIO(text)))
    except csv.Error:
        raise Bad('表格里有一格大得不正常，或者格式坏了，读不了。用 Excel 重新另存为「CSV UTF-8」再试。') from None
    if len(rows) < 2:
        raise Bad('表格里没有数据行。第一行要是列名。')
    return [c.strip() for c in rows[0]], rows[1:]


def do_import(work, a, now=None):
    path = inside(work, a.file, '表格', True)
    head, body = read_table(path)
    col = {}
    for key, names in ALIASES.items():
        for i, h in enumerate(head):
            if h.lower() in names:
                col[key] = i
                break
    if 'plays' not in col or not ('id' in col or 'title' in col):
        raise Bad(f'表格里要有「播放」（或播放量）这一列，以及「作品ID」或「标题」其中一列。我看到的列名是：{"、".join(head)}。')
    now = time.time() if now is None else now
    tracks, rows_out, bad = ledger.tracks(work, writing=True), [], []
    for n, line in enumerate(body, 2):
        cell = lambda k: line[col[k]].strip() if k in col and col[k] < len(line) else ''
        ident = cell('id') or cell('title')
        if not ident:
            continue
        data = {}
        for key in fetch.FIELDS:
            v = number(cell(key)) if key in col else None
            if v == 'bad':
                bad.append(f'第 {n} 行的「{head[col[key]]}」不是数')
                data = None
                break
            if v is not None:
                data[key] = v if key in ('completion_rate', 'avg_watch_seconds') else int(v)
        if data is None or 'plays' not in data:
            bad.append(f'第 {n} 行没有播放量，跳过') if data is not None else None
            continue
        if data.get('completion_rate', 0) > 1:
            if not cell('completion_rate').endswith('%'):
                data['completion_rate'] /= 100   # 写成 35 的当 35%；写成 35% 的 number() 已经除过一次，不能再除
            if data['completion_rate'] > 1:
                bad.append(f'第 {n} 行的完播率超过 100%，跳过')
                continue
        try:
            published = when(cell('published'), a.tz) if cell('published') else (tracks.get(ident) or {}).get('published')
            fetched = when(cell('fetched'), a.tz) if cell('fetched') else now
        except Bad as error:
            bad.append(f'第 {n} 行：{error}跳过')
            continue
        track = tracks.get(ident) or dict(id=ident, title=' '.join((cell('title') or ident).split())[:100], platform=a.platform, published=published,
                                          group=' '.join(cell('group').split())[:20], experiment='')
        if published and not track.get('published'):
            track['published'] = published
        if cell('group') and not track.get('group'):
            track['group'] = ' '.join(cell('group').split())[:20]
        tracks[ident] = track
        row = snapshot(track, data, fetched, 'import')
        if a.settled and row['age_h'] is None:
            row['settled'] = True
        rows_out.append(row)
    done = len(rows_out)
    if rows_out:
        ledger.save_tracks(work, tracks)
        ledger.append_many(work, rows_out)
    text = f'已从 {path.name} 记了 {done} 条。'
    if bad:
        text += ' 有问题的行：' + '；'.join(bad[:8]) + '。'
    if not a.settled:
        text += ' 没写发布时间的行不算满 72 小时（确认表里都是满 72 小时的数，就加 --settled 再导一次）。'
    return text, 0 if done else 1


def listing(work):
    rows, snaps = ledger.tracks(work), ledger.latest(ledger.iter_snapshots(work), settled=False)
    if not rows:
        return '还没有登记要跟踪的作品。'
    out = []
    for ident, t in rows.items():
        s = snaps.get(ident)
        out.append(f'- {ident}（{t.get("title") or "没写标题"}，{t.get("group") or "没分组"}，{t.get("experiment") or "没有实验"}）：'
                   + (f'最近 {show(s["fetched"])} 取到播放 {s.get("plays", 0):,}，{"满 72 小时" if s.get("settled") else "不满 72 小时，不算数"}。' if s else '还没取到数。'))
    return '\n'.join(out)


def groups_of(rows, settled):
    groups = {}
    for ident, t in rows.items():
        if t.get('experiment') and t.get('group') and ident in settled:
            groups.setdefault(t['experiment'], {}).setdefault(t['group'], []).append(settled[ident])
    return groups


def check_rule(a):
    """口径里的数要正常：nan、负数、0 会让「判胜」的条件永远成立或永远不成立。"""
    if a.min_n < 1:
        raise Bad('--min-n 每组至少几条，要写 1 或更大的整数。')
    if not (math.isfinite(a.min_diff) and 0 <= a.min_diff <= 100):
        raise Bad('--min-diff 至少差多少，写 0 到 100 之间的数（0.2 就是 20%）。')
    if not (math.isfinite(a.alpha) and 0 < a.alpha <= 1):
        raise Bad('--alpha 写大于 0、不超过 1 的数（常用 0.1 或 0.05）。')


def do_compare(work, a):
    check_rule(a)
    groups = groups_of(ledger.tracks(work), ledger.latest(ledger.iter_snapshots(work))).get(a.experiment, {})
    if len(groups) < 2:
        raise Bad(f'实验「{a.experiment}」满 72 小时的作品里不到两个组（现在有：{"、".join(groups) or "没有"}）。登记作品时要写 --experiment 和 --group。')
    if a.base not in groups:
        raise Bad(f'对照组 {a.base} 没有满 72 小时的作品。现有的组：{"、".join(groups)}。用 --base 换一个当 A。')
    result = stats.compare(groups, a.metric, a.base, a.min_n, a.min_diff, a.alpha)
    return rule_text(a) + '\n' + '\n'.join(f'- {r["group"]} 组：{r["n"]} 条，均值 {stats.num(r["mean"], 1)}，中位数 {stats.num(r["median"], 1)}。' + r.get('verdict', '这是对照组。') for r in result)


def rule_text(a):
    return f'口径：比「{stats.NAMES[a.metric]}」，每组至少 {a.min_n} 条满 72 小时的，至少差 {a.min_diff:.0%}，秩和检验 p 小于 {a.alpha}，才判胜，否则留 {a.base}。'


def do_report(work, a, now=None):
    check_rule(a)
    tracks = ledger.tracks(work)
    if not tracks:
        raise Bad('还没有登记要跟踪的作品，没有可报告的。')
    newest, settled = {}, {}
    for row in ledger.iter_snapshots(work):
        ledger.update_latest(newest, row)
        if row['settled']:
            ledger.update_latest(settled, row)
    comparisons = {}
    for experiment, groups in sorted(groups_of(tracks, settled).items()):
        if len(groups) >= 2:
            comparisons[experiment] = stats.compare(groups, a.metric, a.base if a.base in groups else sorted(groups)[0], a.min_n, a.min_diff, a.alpha)
    stamp = datetime.fromtimestamp(time.time() if now is None else now, timezone(timedelta(minutes=BJ))).strftime('%Y-%m-%d %H:%M 北京时间')
    text = stats.report(tracks, newest, settled, comparisons, stamp, rule_text(a))
    out = inside(work, a.out, '报告')
    if out.suffix.lower() != '.md':
        raise Bad('报告文件要以 .md 结尾。')
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        out.write_bytes(text.encode('utf-8'))
    except PermissionError:
        raise Bad(f'写不进 {out.name}：它是只读的，或者正被别的程序（比如正开着它的编辑器）占着。关掉那个程序，或者用 --out 换一个文件名。') from None
    made = [out.name]
    if a.html:
        page = out.with_suffix('.html')
        if ledger.linked(page):
            raise Bad(f'{page.name} 是一个链接，不往里写。')
        try:
            page.write_bytes(stats.to_html(text).encode('utf-8'))
        except PermissionError:
            raise Bad(f'{out.name} 写好了，但写不进 {page.name}：它是只读的，或者正被别的程序占着。') from None
        made.append(page.name)
    return f'报告写好了：{"、".join(made)}（在 {out.parent.relative_to(Path(work).resolve()).as_posix() or "项目根目录"} 里）。\n' + text.split('\n## 每条作品')[0].strip()


def run(args, ctx):
    if args and (args[0] == 'help' or any(x in ('-h', '--help') for x in args)):   # 要写法不算写错：回写法、退 0（cut、skills 已这样）
        return USAGE, 0
    try:
        a = parser().parse_args(list(args))
        work = Path(ctx['work'])
        if a.op == 'add':
            with ledger.editing(work):
                return add(work, a)
        if a.op == 'fetch':
            return do_fetch(work, a)
        if a.op == 'import':
            with ledger.editing(work):
                return do_import(work, a)
        if a.op == 'list':
            return listing(work)
        if a.op == 'compare':
            return do_compare(work, a)
        return do_report(work, a)
    except Bad as error:
        return str(error), 1
    except PermissionError:
        return '项目里的「数据回收」文件夹或表格读写不了：它们是只读的，或者正被别的程序占着。关掉占着它的程序，或去掉只读再试。', 1
    except (ValueError, OverflowError, OSError, KeyError, TypeError, AttributeError, RecursionError, csv.Error) as error:   # 没想到的坏数据：说人话，不抛调用栈
        return f'没做成：{type(error).__name__}。检查一下参数和表格里的数。{USAGE}', 1
