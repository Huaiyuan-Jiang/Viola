"""timer：到点自己做一件事。命令：add、list、approve、pause、resume、remove、log。用户全能；Viola只能提议（用户同意才生效，除非用户在「不用问.md」里事先写明）；别的成员只能看。"""
import argparse
import hashlib
import json
import re
import shlex
import time
from pathlib import Path

from . import allow, driver, spec, book

USAGE = ('用法：timer add --say "一句话" 或 --cmd "插件名 参数…"，再配 --at 20:30（每天）、--every 2h（每隔多久）或 --once "2030-01-01 20:30"（只做一次）；'
         '可选 --tz +8（按东八区算，不写按这台电脑的钟）、--missed catch|skip（软件没开错过了，补一次或不补，默认补一次）、--grace 小时数（错过多久以内才补，默认 24）、--name 名字；'
         'timer list；timer approve 编号；timer pause 编号；timer resume 编号；timer remove 编号；timer log [条数]。'
         '例如 timer add --say "把今天的日报做出来发给我" --at 20:30 --tz +8')
READ = ('list', 'log')
MAX_TEXT = 2000
TAG = '（定时 {}）'   # Viola问用户时要带的标记，软件把用户的答复记在用户文件夹里，approve 照它认
YES = re.compile(r'(?:我)?(?:同意|可以|好|行|嗯+|确认|确定|没问题|就这样|继续|ok|okay|yes|sure)(?:的|吧|啦|了|呀|啊|呢)?[。.!！~\s]*', re.I)   # 整句就是一句同意；句子里带个「好」字（好看、行情）不算
NO = re.compile(r"不|别|没同意|否|取消|算了|等等|先停|再说|no\b|don'?t|stop|cancel", re.I)
NOT_ALLOWED_FLAGS = ('--user-said', '--confirm')   # 「--confirm-publish」「--confirm-send」「--confirm-public」「--confirm-delete」这类确认旗是对外动作的最后一道确认，定时命令不许带（见 driver.refused）


class Bad(Exception):
    """文字直接回给调用的人。"""

    def __init__(self, text, code=1):
        super().__init__(text)
        self.code = code


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'参数写法不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='timer', add_help=False)
    sub = p.add_subparsers(dest='op', required=True, parser_class=Parser)
    a = sub.add_parser('add', add_help=False)
    what = a.add_mutually_exclusive_group(required=True)
    what.add_argument('--say')
    what.add_argument('--cmd')
    a.add_argument('--at')
    a.add_argument('--every')
    a.add_argument('--once')
    a.add_argument('--tz', default='')
    a.add_argument('--missed', choices=('catch', 'skip'), default='catch')
    a.add_argument('--grace', type=float, default=driver.GRACE_HOURS)
    a.add_argument('--name', default='')
    sub.add_parser('list', add_help=False)
    for name in ('approve', 'pause', 'resume', 'remove'):
        sub.add_parser(name, add_help=False).add_argument('id')
    sub.add_parser('log', add_help=False).add_argument('n', nargs='?', type=int, default=10)
    return p


def who(ctx):
    """owner：用户自己（窗口里、无头命令行里；没带 seat 的只有无头的用户这条路和核心自己）；viola：Viola；member：别的成员和临时帮手。"""
    seat = ctx.get('seat')
    return 'owner' if seat in (None, 'owner') else 'viola' if seat == 'viola' else 'member'


def need_store(work):
    if book.folder(work) is None:
        raise Bad('现在存不了定时事项：软件没告诉插件用户文件夹在哪（CREATOR_USER_DIR），或者那个位置不能用（是个链接）。'
                  '定时事项只存在用户自己的文件夹里，项目里的成员改不到它，所以这里没有退路。请用户从软件里打开项目再试。')


def clean_text(text, what):
    text = (text or '').strip()
    if not text or len(text) > MAX_TEXT or '\x00' in text:
        raise Bad(f'{what}要写 1 到 {MAX_TEXT} 个字，不能为空。')
    return text


def what_it_does(item):
    return item['text'] if item['kind'] == 'say' else ' '.join(item['argv'])


def answers(work):
    """用户对这个项目里的问话怎么答的，软件记在用户文件夹的 答复/ 里（项目里的人写不到，成员转述的不算）：[{id, asked, said, t}]。"""
    base = book.user_dir()
    if base is None:
        return []
    path = base / '答复' / (hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24] + '.jsonl')
    rows = []
    try:
        for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        return []
    return [r for r in rows if isinstance(r, dict) and isinstance(r.get('asked'), str) and isinstance(r.get('said'), str) and isinstance(r.get('t'), (int, float))]


def timing(item):
    rule = item['sched']
    zone = rule.get('tz')
    first = rule.get('at', rule.get('anchor', item.get('first_due', item.get('next_due'))))
    when = spec.show(first, zone) + ('（本机时间）' if zone is None else '')
    missed = '错过不补' if item.get('missed') == 'skip' else f"错过不超过 {item['grace']:g} 小时补一次"
    return f'{spec.words(rule)}，首次 {when}，{missed}'


def asked_text(item):
    """Viola问用户的那句话，一个字都不许多：标记、几点多久一次、要做的话、「同意吗？」。只认这一整句，所以它不能把这几样埋在一个别的问题里
    （比如「开头节奏你觉得怎么样？」），再拿用户随口的一句「挺好看的」当同意。"""
    return ' '.join(f'{TAG.format(item["id"])}{timing(item)}，{what_it_does(item)}。同意吗？'.split())


def user_said_yes(work, item):
    """用户对「带着（定时 编号）标记、又把要做的话原样写在里面」的那个问题，最近一次回的是同意（后来改口说不就收回）。"""
    rows = [r for r in answers(work) if r['t'] >= item.get('created_at', 0) and ' '.join(r['asked'].split()) == asked_text(item)]
    last = rows[-1] if rows else None
    said = ' '.join(last['said'].split()) if last else ''
    return bool(last) and bool(YES.fullmatch(said)) and not NO.search(said)


def pick(work, arg, expected=None):
    row = book.read(work, arg.upper()) if arg else None
    if expected is not None and row != expected:
        raise Bad('定时事项已更改，请重新确认。', 3)
    if row is None:
        have = '、'.join(book.items(work)) or '这个项目还没有定时事项'
        raise Bad(f'没有叫 {arg} 的定时事项。现有：{have}。')
    if not book.belongs(work, row):
        raise Bad('这项定时的项目已更换或无法确认，已停用。请在原项目里重新设置。')
    return row


def describe(item):
    what = f'对Viola说「{item["text"]}」' if item['kind'] == 'say' else f'跑命令 `{" ".join(item["argv"])}`'
    return f'{item["id"]}{"（" + item["name"] + "）" if item.get("name") else ""}：{timing(item)}，{what}'


def state_words(item):
    status = item.get('status')
    if status == 'pending':
        return '等用户同意（还没有做过，也不会做）'
    if status == 'paused':
        return '已暂停'
    if status == 'done':
        event = (item.get('last') or {}).get('event')
        return {'done':'做完了', 'sent':'已交给Viola', 'waiting':'等用户处理', 'failed':'没做成',
                'skipped':'已跳过', 'started':'已开始，尚未确认结果'}.get(event, '结果未知') + '（不会再排）'
    return f'生效中，下一次 {spec.show(item.get("next_due"), item["sched"].get("tz"))}'


def lock_name(arg):
    """锁文件的名字只用合规的事项编号：用户写的编号不合规（带路径、点点）就用一个固定的名字，之后 pick 会说没有这一项。"""
    name = (arg or '').upper()
    return name if book.ID.fullmatch(name) else 'bad'


BUSY = '另一个命令（或到点的宿主）正在改这个项目的定时事项，等几秒再试一次。'


def split_command(text):
    """把 --cmd 的一整条拆成参数：引号照常配对，反斜杠不当转义（Windows 路径 素材\\片源\\a.mp4 照原样留着，不会被吃成 素材片源a.mp4）。"""
    lex = shlex.shlex(text, posix=True)
    lex.whitespace_split, lex.escape, lex.commenters = True, '', ''
    return list(lex)


def add(work, ctx, a):
    role = who(ctx)
    if role == 'member':
        raise Bad('成员不能自己给自己定时。要定时请找Viola，或者请用户来定。')
    need_store(work)
    with book.locked(work, 'add') as held:   # 数有几项、取新编号、写进去这三步之间别的命令不能插进来，不然两项会抢同一个编号、后写的盖掉先写的
        if not held:
            raise Bad(BUSY)
        return add_locked(work, ctx, a, role)


def add_locked(work, ctx, a, role):
    if len(book.items(work)) >= book.MAX_ITEMS:
        raise Bad(f'这个项目的定时事项已经有 {book.MAX_ITEMS} 项了，先 timer remove 掉不用的。')
    now = time.time()
    rule, first = spec.make(a.at, a.every, a.once, a.tz, now)
    if not 0 <= a.grace <= 24 * 366:
        raise Bad('--grace 写错过多少小时以内还补做，0 到 8784 之间。')
    project_id = book.identity(work)
    if not project_id:
        raise Bad('无法核对这个项目，暂时不能添加定时事项。')
    item = dict(id=book.next_id(work), instance=book.secrets.token_hex(16), project_id=project_id, work=str(Path(work).resolve()), name=' '.join(a.name.split())[:40], sched=rule, first_due=first, next_due=first, missed=a.missed, grace=a.grace,
                created_by=role, created_at=round(now), status='active')
    if a.say is not None:
        item.update(kind='say', text=clean_text(a.say, '要对Viola说的话'))
    else:
        try:
            argv = split_command(clean_text(a.cmd, '要跑的命令'))
        except ValueError:
            raise Bad('命令里的引号没有配对（有一个开了没关）。检查一下 --cmd 后面写的那一整条。') from None
        if not argv or argv[0] == 'timer':
            raise Bad('命令要写成「插件名 参数…」，不能是 timer 自己。')
        why = driver.refused(argv)
        if why:
            raise Bad(why)
        if argv[0] not in driver.enabled(work):
            raise Bad(f'这个项目没开 {argv[0]} 这个插件，定时跑不了它。开着的有：{"、".join(sorted(driver.enabled(work))) or "没有"}。')
        item.update(kind='cmd', argv=argv)
    held = ''
    if role == 'viola':
        ok, why = allow.viola_may(work)
        if not ok:
            item['status'] = 'pending'
            held = (f'\n这一项还没有生效：Viola只能提议，要用户同意才做。{why}'
                    f'请用 ask owner 问用户，问话只写下面这一句，一个字都不要多、不要夹在别的话里（软件只认这一整句，写别的用户答了同意也不算，还得再问一遍）：「{asked_text(item)}」'
                    f'用户回了同意（好、可以、同意）以后，你运行 timer approve {item["id"]}；用户也可以自己在软件里的「定时」页点同意。')
        else:
            item['approved_by'] = f'偏好：{why}'
    else:
        item['approved_by'] = 'owner'
    if not item['id'] or not book.write(work, item, create=True):
        raise Bad('写不进用户文件夹，没有定下来。请用户查一下那个文件夹能不能写。')
    started = f'第一次：{spec.show(first, rule.get("tz"))}。' if item['status'] == 'active' else ''
    return (f'已记下 {describe(item)}。{started}\n软件开着的时候（窗口或无头服务）到点就做，做的结果记在项目的 .creator/timers/runs.jsonl，'
            f'timer log 能看。软件没开时错过的：{"不补" if a.missed == "skip" else f"补做一次（最近一次错过的钟点不超过 {a.grace:g} 小时才补）"}。' + held,
            2 if held else 0)


def listing(work, ctx, a):
    rows = book.items(work)
    if not rows:
        return '这个项目还没有定时事项。'
    out = []
    for item in rows.values():
        if not book.belongs(work, item):
            out.append(f'- {item["id"]} 的项目已更换或无法确认，已停用。请在原项目里重新设置。')
            continue
        try:
            last = item.get('last') or {}
            tail = f'；上一次 {spec.show(last["t"], item["sched"].get("tz"))}：{last.get("event")}' if last.get('t') else ''   # 按事项自己的时区显示，和「下一次」是同一把尺
            out.append(f'- {describe(item)}。{state_words(item)}{tail}')
        except (KeyError, TypeError, ValueError, OverflowError, OSError):   # 盘上有一项写坏了，不连累别的项
            out.append(f'- {item.get("id", "?")}：这一项的内容读不出来（文件可能被改坏了），用 timer remove 删掉重建。')
    return '\n'.join(out)


STUCK = '{} 没改成：用户文件夹里它的那个文件写不进去（只读，或者被别的程序占着）。关掉占着它的程序，或把只读去掉，再试一次。'


def approve(work, ctx, a):
    role = who(ctx)
    if role == 'member':
        raise Bad('成员不能同意定时事项，也不能替用户点头。', 2)
    with book.locked(work, lock_name(a.id)) as held:
        if not held:
            raise Bad(BUSY)
        return approve_locked(work, role, a)


def approve_locked(work, role, a):
    item = pick(work, a.id, a.expected_item)
    if item['status'] != 'pending':
        return f'{item["id"]} 本来就不在等同意（现在：{state_words(item)}）。'
    if role == 'viola' and not user_said_yes(work, item):
        raise Bad(f'还没有看到用户的同意。请用 ask owner 问用户一句，问话只写下面这一句，一个字都不要多、不要夹在别的问题里：「{asked_text(item)}」'
                  '用户用一句话回同意（好、可以、同意）以后，再运行一次这条命令。成员转述的不算，软件只认它自己记下的用户答复。', 2)
    now = time.time()
    nxt = item['next_due'] if item['next_due'] and item['next_due'] > now else spec.after(item['sched'], now)
    if nxt is None:
        if not book.delete(work, item['id']):
            raise Bad(STUCK.format(item['id']))
        raise Bad(f'{item["id"]} 写的是只做一次的时刻，等同意的时候已经过去了，已经删掉。请重新定一个。', 4 if a.expected_item is not None else 1)
    if not book.write(work, dict(item, status='active', next_due=nxt, approved_by='owner' if role == 'owner' else '用户的答复', approved_at=round(now))):
        raise Bad(STUCK.format(item['id']))
    return f'已同意 {describe(item)}。下一次 {spec.show(nxt, item["sched"].get("tz"))}。'


def pause_resume(work, ctx, a):
    if who(ctx) != 'owner':
        raise Bad('只有用户自己能暂停、恢复或删除定时事项。', 2)
    with book.locked(work, lock_name(a.id)) as held:   # 到点的宿主正在做这一项时，等它记完账再改，不然它的旧内容会把这一次暂停盖回去
        if not held:
            raise Bad(BUSY)
        return pause_resume_locked(work, a)


def pause_resume_locked(work, a):
    item = pick(work, a.id, a.expected_item)
    if a.op == 'pause':
        if item['status'] not in ('active', 'pending'):
            return f'{item["id"]} 现在是「{state_words(item)}」，不用暂停。'
        if not book.write(work, dict(item, status='paused')):
            raise Bad(STUCK.format(item['id']))
        return f'已暂停 {item["id"]}。恢复用 timer resume {item["id"]}；暂停期间到的钟点不补。'
    if item['status'] == 'active':
        return f'{item["id"]} 本来就在生效。'
    nxt = spec.after(item['sched'], time.time()) if item['sched']['type'] != 'once' or (item['next_due'] or 0) <= time.time() else item['next_due']
    if nxt is None:
        raise Bad(f'{item["id"]} 是只做一次的，时刻已经过去，恢复不了。请重新定一个。')
    if not book.write(work, dict(item, status='active', next_due=nxt, approved_by=item.get('approved_by') or 'owner')):
        raise Bad(STUCK.format(item['id']))
    return f'已恢复 {item["id"]}，下一次 {spec.show(nxt, item["sched"].get("tz"))}。'


def remove(work, ctx, a):
    if who(ctx) != 'owner':
        raise Bad('只有用户自己能暂停、恢复或删除定时事项。', 2)
    with book.locked(work, lock_name(a.id)) as held:
        if not held:
            raise Bad(BUSY)
        item = book.read(work, a.id.upper())
        if item is None:
            item = pick(work, a.id, a.expected_item)   # 没有了，由它说清
        elif a.expected_item is not None and item != a.expected_item:
            raise Bad('定时事项已更改，请重新确认。', 3)
        if not book.delete(work, item['id']):
            raise Bad(STUCK.format(item['id']))
    if not book.belongs(work, item):
        return f'已删掉 {item["id"]}。'
    return f'已删掉 {describe(item)}。'


def log(work, ctx, a):
    rows = driver.recent(work, max(1, min(a.n, 50)))
    if not rows:
        return '还没有记录：定时事项到过点才会有。'
    names = dict(sent='已交给Viola', done='做完', waiting='停下等用户', failed='没做成', skipped='跳过')
    zones = {i: (item.get('sched') or {}).get('tz') for i, item in book.items(work).items() if isinstance(item.get('sched'), dict)}   # 每一项自己的时区：事项写 --tz +8，记录也按东八区显示

    def one(r):
        name = names.get(r.get('event'), r.get('event'))
        why = str(r.get('why', ''))
        why = why[len(name):].lstrip('。，, ') if why.startswith(name) else why   # 「已交给Viola。已交给Viola。」：说明和事件名一样的话不说两遍
        zone = zones.get(r.get('id'))
        moment = spec.show(r['t'], zone) if zone is not None else time.strftime('%Y-%m-%d %H:%M', time.localtime(r['t']))
        return (f'- {moment} {r.get("id")}：{name}{"（补做）" if r.get("catch_up") else ""}{"，错过 %s 次" % r["missed"] if r.get("missed") else ""}。{why}').rstrip()
    return '\n'.join(one(r) for r in rows)


def run(args, ctx):
    if args and (args[0] == 'help' or any(x in ('-h', '--help') for x in args)):   # 要写法不算写错：回写法、退 0（cut、skills 已这样）
        return USAGE, 0
    try:
        a = parser().parse_args(list(args))
        a.expected_item = ctx.get('expected_item')  # compare under the item's lock, after the panel checked the displayed version
        work = Path(ctx['work'])
        if a.op == 'add':
            return add(work, ctx, a)
        if a.op in ('pause', 'resume'):
            return pause_resume(work, ctx, a)
        return dict(list=listing, approve=approve, remove=remove, log=log)[a.op](work, ctx, a)
    except (Bad, spec.Bad) as error:
        return str(error), getattr(error, 'code', 1)
    except (ValueError, OverflowError, OSError, KeyError, TypeError) as error:   # 没想到的坏参数：说人话，不抛调用栈
        return f'没做成：{type(error).__name__}。检查一下参数写法。{USAGE}', 1
