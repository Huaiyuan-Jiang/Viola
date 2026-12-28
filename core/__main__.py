"""Command line: everything the UI will call, usable without the UI.

  python -m core project FOLDER [--name NAME] [--base NAME --model MODEL] [--team team.json] [--plugins a,b]
                                                    make FOLDER a project, or change who leads it and who can be asked
  python -m core seat add FOLDER --base NAME --model MODEL [--title 名字] [--trade 工种] [--about 擅长什么] [--read-only|--writable] [--effort 思考档|default]  |  seat set FOLDER SEAT
                 [--base NAME --model MODEL] [--title 名字] [--trade 工种] [--stop]  |  seat remove FOLDER SEAT [--stop]  |  rename FOLDER NAME
  python -m core ask FOLDER "要它做的事" [--to SEAT] [--card card.json]     give an agent something to do (Viola by default)
  python -m core tell FOLDER SEAT "补一句话"          a note; it reaches the agent with the next thing it sees
  python -m core answer FOLDER N "回答"               answer question N that an agent asked the owner
  python -m core state FOLDER                        every seat's state, what waits for the owner, the project as a whole
  python -m core timeline FOLDER [--json] [--after CURSOR]     the project as a conversation, plus what each agent did meanwhile
  python -m core cancel FOLDER [SEAT]                stop what a seat (or everyone) is doing; the job ends as cancelled
  python -m core resume FOLDER                       carry on work that stopped half-way when its desk died
  python -m core waive FOLDER 检查名 ["理由"] [--seat SEAT]   let one of the user's checks pass once, the next time it fails at a delivery
  python -m core checks approve FOLDER                the user stands behind the project's own checks as they are now (only these run)
  python -m core run --card card.json --work DIR --base NAME --model MODEL --record DIR     one job outside any project
  python -m core status RECORD                       one job: doing what, stuck where, pushed back why
  python -m core defaults [set --file 一组.json | reset]   the team new projects get: the user's own, else the one that comes with the software
  python -m core bases [--json]                      the harnesses, the models each offers, how each differs on this machine
Every command takes --json. The commands made for the window print JSON; when they fail, {"error": words for the user, "code": ...} and exit 1.
"""
import argparse
import json
import os
import sys
import time
import traceback
from pathlib import Path

from . import events
from .desk import project

FIELDS = ('seat', 'base', 'model', 'title', 'trade', 'about', 'read_only', 'stop', 'stop_job', 'name', 'effort')
INTERNAL = '软件自己出了错，这次没有改动。错误已经记下。'
PARTIAL = '软件自己出了错，可能只改了一部分，请打开设置看一眼。'


def show(value):
    print(json.dumps(value, ensure_ascii=False, indent=1))


def touched(folder):   # size and time of the files a change writes: did a failed one change anything
    home = Path(folder or '.') / project.HOME
    if folder and project.facts.leads_out(home, folder):   # nothing looked at through a .creator that leads out of the project
        return []
    return [(p.stat().st_mtime_ns, p.stat().st_size) if p.exists() else None for p in (home / 'project.json', home / 'events.jsonl')] if folder else []


def for_window(args):
    """A command made for the window: its result as JSON, or {"error", "code"} and exit 1; the raw error goes to stderr only."""
    folder = getattr(args, 'folder', None)
    before = touched(folder)
    try:
        if args.action == 'bases':
            from . import bases
            given = os.environ.get('CREATOR_BASES_FILE')
            try:
                return show(bases.catalog(fresh=args.fresh, folder=args.opened))
            except (OSError, ValueError) as error:
                raise project.No(f'底座清单文件读不出来：{given}', 'bad_file') if given else error from error
        if args.action == 'defaults':
            return show(project.defaults(args.op, args.file, fit=args.op == 'show'))
        if args.action == 'waive':
            return show(project.waive(args.folder, args.check, args.reason, args.seat))
        if args.action == 'checks':   # the user stands behind the project's checks as they are now; a member's command is turned down
            from .desk import rules
            try:
                return show(rules.approve_checks(args.folder))
            except (PermissionError, ValueError) as error:
                raise project.No(str(error), 'not_owner' if isinstance(error, PermissionError) else 'bad_input') from None
        if args.action in ('rename', 'seat'):
            return show(project.change(args.folder, getattr(args, 'op', 'rename'), **{k: v for k, v in vars(args).items() if k in FIELDS and (v not in (None, False) or k == 'read_only' and v is not None)}))
        if args.name and (project.home_of(args.folder) / 'project.json').exists():
            raise project.No('项目已经建好了，改名用 rename。', 'bad_input')
        show(project.setup(args.folder, args.base, args.model, events.load(args.team) if args.team else None,
                           args.plugins.split(',') if args.plugins else None, args.title, args.trade, args.name))
    except project.No as no:
        show(no.out)
        sys.exit(1)
    except Exception:
        traceback.print_exc()
        part = touched(folder) != before
        show(dict(error=PARTIAL if part else INTERNAL, code='partial' if part else 'internal'))
        sys.exit(1)


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    base_choices = None
    if len(sys.argv) <= 1 or sys.argv[1] not in ('state', 'timeline', 'status', 'cancel', 'resume', 'ask', 'tell', 'answer'):
        from . import bases
        base_choices = sorted(bases.ALL)
    parser = argparse.ArgumentParser(prog='python -m core', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='action', required=True)
    for name in ('project', 'ask', 'tell', 'answer', 'timeline', 'state', 'cancel', 'resume'):
        p = sub.add_parser(name)
        p.add_argument('folder')
        if name == 'project':
            p.add_argument('--base', choices=base_choices, help='不写就用默认的一组：见 README「默认的项目」')
            p.add_argument('--model')
            p.add_argument('--team', help='别的成员：{"名字": {"base": "...", "model": "..."}} 的 JSON 文件')
            p.add_argument('--plugins', help='启用的插件名，逗号分隔')
            p.add_argument('--title', help='Viola给人看的名字')
            p.add_argument('--trade', help='Viola的工种，只带 rules/工种.md 这一份规矩')
            p.add_argument('--name', help='项目自己的名字，只在新建时用')
        if name == 'timeline':
            p.add_argument('--json', action='store_true')
            p.add_argument('--after', help='上一次返回的 cursor，只要新增的')
        if name == 'cancel':
            p.add_argument('seat', nargs='?', default='')
            p.add_argument('--by', choices=('owner', 'desk'), default='owner', help='desk：软件自己停的（窗口退出、关机），不算用户停的')
            p.add_argument('--jobs', type=lambda s: ','.join(str(int(n)) for n in s.split(',')), help='只停这几件（活的编号，逗号分隔）；已经是别的活了就不停')
        if name == 'tell':
            p.add_argument('--fixes', type=int, help='这句话更正的是你之前对它说的哪一号')
        if name in ('ask', 'tell'):
            p.add_argument('--shown', default='', help='对话里给用户看的一句短话（窗口按钮发的长请求用）；成员照样收到整段')
        if name == 'answer':
            p.add_argument('--listen-click', help=argparse.SUPPRESS)
        if name in ('tell', 'answer'):
            p.add_argument('to', help='tell 写成员的名字，answer 写问题编号')
        if name in ('ask', 'tell', 'answer'):
            p.add_argument('text')
            p.add_argument('--run', default='', help=argparse.SUPPRESS)   # which hand-over this is: goes into the record with the words, so whoever sent them can find them there
        if name == 'ask':
            p.add_argument('--to', default='viola')
            p.add_argument('--workflow', default='', help='首页选的模式和可选的做法编号')
            p.add_argument('--card', help='这件活的交付要求：deliver、tables、report')
            p.add_argument('--limit', type=int, default=None)   # None: the desk's own (desk.job_limit)
    run = sub.add_parser('run')
    run.add_argument('--card', required=True, help='任务卡 JSON：task、deliver、tables、report、rules')
    run.add_argument('--work', required=True)
    run.add_argument('--base', required=True, choices=base_choices)
    run.add_argument('--model', required=True)
    run.add_argument('--record', required=True)
    run.add_argument('--targets', help='可以找的同伴，格式同 --team')
    run.add_argument('--kit', default='creator_kit')
    run.add_argument('--limit', type=int, default=None, help='整件活的时间上限，秒（不写：4 小时，或环境变量 CREATOR_JOB_LIMIT_S）')
    sub.add_parser('status').add_argument('record')
    [listing.add_argument(arg, **more) for listing in [sub.add_parser('bases')] for arg, more in (
        ('--fresh', dict(action='store_true', help='不拿十分钟内查过的那份，现在重查每个 AI 程序')), ('--folder', dict(dest='opened', help='现在打开的项目：它文件夹里自己的设置也算进去')))]
    how = sub.add_parser('seat').add_subparsers(dest='op', required=True)
    for op, more in (('add', ['--base', '--model', '--title', '--trade', '--about']), ('set', ['seat', '--stop', '--base', '--model', '--title', '--trade', '--about']), ('remove', ['seat', '--stop'])):
        p = how.add_parser(op)
        for arg in ['folder', '--json', *more]:   # --stop: if it is at work, stop it first
            p.add_argument(arg, **dict(action='store_true') if arg in ('--json', '--stop') else {})
        if op != 'add':
            p.add_argument('--stop-job', type=int)
        if op != 'remove':   # a seat that only reads and advises; --writable takes it back
            p.add_argument('--read-only', dest='read_only', action='store_const', const=True, default=None)
            p.add_argument('--writable', dest='read_only', action='store_const', const=False, default=None)
            p.add_argument('--effort', help='这位成员的思考档（这家程序认的那几档之一）；default 回到程序自己的设置')
    mine = sub.add_parser('defaults')
    mine.add_argument('op', nargs='?', choices=('show', 'set', 'reset'), default='show')
    mine.add_argument('--file', help='set 时：和软件自带的 默认项目.json 同样格式的一组')
    waive = sub.add_parser('waive')
    [waive.add_argument(arg, **more) for arg, more in (('folder', {}), ('check', {}), ('reason', dict(nargs='?', default='')), ('--seat', {}))]
    rename = sub.add_parser('rename')
    [rename.add_argument(arg) for arg in ('folder', 'name')]
    [p.add_argument(arg, **more) for p in [sub.add_parser('checks')] for arg, more in (('op', dict(choices=('approve',))), ('folder', {}))]
    [p.add_argument('--json', action='store_true') for p in sub.choices.values() if '--json' not in p._option_string_actions]   # every command takes it
    args = parser.parse_args()
    if args.action in ('seat', 'rename', 'project', 'defaults', 'waive', 'checks') or args.action == 'bases' and args.json:
        return for_window(args)
    if args.action in ('run', 'ask', 'tell', 'answer', 'cancel', 'resume'):
        if args.action == 'run':
            from .desk.desk import run_job
            result = run_job(events.load(args.card), args.work, args.base, args.model, args.record, kit=args.kit,
                             targets=events.load(args.targets) if args.targets else None, limit_s=args.limit)
        elif args.action in ('cancel', 'resume'):
            result = project.cancel(args.folder, args.seat, args.by, args.jobs or '') if args.action == 'cancel' else project.resume(args.folder)
        else:
            extra = dict(card=events.load(args.card) if args.card else None, limit_s=args.limit) if args.action == 'ask' else dict(fixes=getattr(args, 'fixes', None))
            if getattr(args, 'listen_click', None):
                extra['card'] = dict(listen_click=args.listen_click)
            if getattr(args, 'workflow', ''):
                extra['card'] = dict(extra.get('card') or {}, workflow=args.workflow)
            extra.update(shown=getattr(args, 'shown', ''), run=args.run)
            result = project.send(args.folder, args.action, args.to, args.text, **extra)
        show({k: result[k] for k in ('status', 'group', 'why', 'rounds', 'seconds', 'reply', 'record', 'reach') if k in result})
        sys.exit(0 if result['status'] in ('done', 'handed', 'noted') else 2)
    elif args.action == 'timeline':
        line = project.timeline(args.folder, args.after)
        if args.json:
            show(line)
        else:
            called = project.names(args.folder, strict=False)
            for e in line['events']:
                how = {'ask': f'问{called[e["to"]]}（{e["msg"]} 号）', 'answer': f'回答{called[e["to"]]}的 {e["re"]} 号', 'tell': f'告诉{called[e["to"]]}'} if 'to' in e else {}
                print(f'{time.strftime("%H:%M:%S", time.localtime(e["t"]))}  {"" if e["layer"] == "chat" else "  · "}{called[e["seat"]]} {how.get(e["kind"], "")}：'
                      f'{e["text"][:120]}'.replace(' ：', '：'))
    elif args.action == 'state':
        show(project.state(args.folder))
    elif args.action == 'status':
        show(events.summary(args.record))
    else:
        from . import bases
        for name in sorted(bases.ALL):
            print(name)
            for text in bases.get(name).conditions():
                print('  ' + text)


if __name__ == '__main__':
    try:
        main()
    except project.No as no:   # words for the user (a project's settings broken, say), never a traceback
        show(no.out)
        sys.exit(1)
