"""The project folder holds seats, sessions, rules, messages, and jobs across process restarts."""
import contextlib
import copy
import json
import os
import re
import sys
import threading
import time
import uuid
from itertools import count, groupby
from pathlib import Path

from .. import events
from ..bases import consent
from ..for_model import kit as model_kit
from ..gate import facts
from . import legacy as renamed
from . import listening, priced
from . import standing
from .memory import read_goal   # keep project.read_goal available to older callers

HOME = '.creator'
SHUT, YOU_STOPPED = 4, '你停掉了。'
CUT = '……（未说完，已中断）'   # after words its turn ended in the middle of, in a record that does not say why
RULES = Path(__file__).resolve().parents[2] / 'presets' / 'rules'   # one sheet per trade, see 插件约定.md


SWITCHES, _MISSING, _SW = '外部工具_项目开关.json', object(), threading.local()   # each project's external-tool switches, in the user's folder, which no member reaches


@contextlib.contextmanager
def _sw_lock():
    if getattr(_SW, 'n', 0):
        yield; return
    path, end = events._user_folder() / (SWITCHES + '.lock'), time.monotonic() + 10
    while not (hold := events.claim(path)):
        if time.monotonic() > end: raise No('外部工具开关正被别处修改，请稍后再试。', 'busy')
        time.sleep(0.05)
    _SW.n = 1
    try: yield
    finally: _SW.n = 0; events.let_go(hold)


def _read_switches(strict=False):
    path = events._user_folder() / SWITCHES
    try: table = events.load(path, _MISSING)
    except (OSError, ValueError): table = False
    if table is _MISSING: return dict(projects={})
    if isinstance(table, dict) and isinstance(table.get('projects'), dict): return table
    if strict: raise No(f'外部工具开关文件（{path}）现在读不到或格式不对，这次没有改，免得丢掉其他项目的设置。若确认文件已损坏，可先备份再删除它。', 'bad_file')
    return {}


def _switch_key(work):
    return os.path.normcase(os.path.realpath(str(work)))   # as plugins/mcp/config.project_key keys the user's approvals


def mcp_switch(work, legacy=None, strict=False):
    """This project's {on, off} of external tools, from the user's folder; None for the user's default list. A project with none there
    yet keeps what its own project.json says (`legacy`) only as far as it narrows that default list: a member could have written it."""
    table = _read_switches(strict=strict)
    mine = table.get('projects', {}).get(_switch_key(work)) if isinstance(table, dict) and isinstance(table.get('projects'), dict) else None
    if isinstance(mine, dict) or not isinstance(legacy, dict):
        return mine if isinstance(mine, dict) else None
    mounts = events.peek(events._user_folder() / '外部工具_挂载.json', {})
    mounts = mounts if isinstance(mounts, dict) else {}
    default = next((x for x in (mounts.get('default_on'), mounts.get('servers')) if isinstance(x, list)), [])
    on = legacy['on'] if isinstance(legacy.get('on'), list) else [] if 'on' in legacy else default
    return dict(on=[n for n in on if n in default], off=legacy['off'] if isinstance(legacy.get('off'), list) else [])


def _keep_switch(work, switch):
    with _sw_lock():
        path, table = events._user_folder() / SWITCHES, _read_switches(strict=True)
        table['projects'][_switch_key(work)] = switch
        events.save(path, table)
        facts.wrote(path)   # what the software left there


def quota_reset(base_name, is_quota=False, seen=None, now=None):
    """`seen`: snapshots already read in this one state(), by harness: each read once, and only that harness's code is loaded."""
    if not base_name:
        return events.quota_state(None, is_quota=is_quota, now=now)
    if seen is None or base_name not in seen:
        from .. import bases
        snap = bases.limits_snapshot(base_name) or events._quota_snapshot(base_name) or {}
        seen = {} if seen is None else seen
        seen[base_name] = snap
    return events.quota_state(events.extract_resets_at(seen[base_name], now=now), is_quota=is_quota, now=now)
YOU = dict(owner='你', desk='软件')   # how the owner's own conversation names the two who are not agents
LOST_REPLY = dict(text='软件刚才断了，不确定这次操作成没成。先看一眼对话，没看到再试一次。', code=3)   # it took the request and was killed before answering
HELPER, GONE = ('临时帮手', '听写帮手'), '已离开的成员'   # a temporary helper given no title of its own (one that listens), and one no record names any more
OLD_ON = dict(用户='owner', 软件='desk')   # whom a job waits for, in older records that wrote it in words; newer ones write the seat
OLD_OWNER, OLD_STOPPED = 'c11c5f262dc7e820', '917855685844d961'   # two more old wordings, known only by digest (renamed.digest) so the words are not in the software
old_on = lambda name: OLD_ON.get(name) or ('owner' if renamed.digest(name) == OLD_OWNER else name)   # noqa: E731  (a seat an old record wrote in words)
TEAM = Path(__file__).resolve().parents[2] / '默认项目.json'   # who works in a folder nobody set up by hand (moved onto a subscription by fitted)
HELD = '已记下。它已经停下了，下次开工时会先看到这句；要它现在接着做，就再对它说一句。'   # an answer to one stopped: kept, not waking it
RECENT = 300   # the jobs whose work a first read of the timeline brings; the conversation always comes whole


FIT_S, FIT_SEEN = 6, {}   # the longest the logins are looked at (all at once; one slower counts as not logged in), and what this process last found
FITTED = '这台电脑登录了 {title}，新项目的成员默认都用它干活，花的是你在 {title} 那边的额度。想换，点成员工牌上的齿轮。'
OWN_ROUTE = '新项目的成员默认用你接好的订阅「{name}」干活，花的是这条订阅的额度。想换，点成员工牌上的齿轮。'


def fitted(usual):
    """The team that comes with the software, on what this user has: every seat moves to the first of bases.FITS they are logged in to as far
    as can be told without a model (its first listed model when none is named), else it stays on the free route; `note` says so in plain words.
    A team the user saved is theirs and is never changed. Only what the software may start is looked at (consent.may_start), once a minute at most, never
    holding a new project up more than FIT_S."""
    import threading
    from .. import bases
    if usual.get('from') != 'builtin':
        return usual
    may = consent.may_start()
    fits = [f for f in bases.FITS if may(f[0])]
    if time.time() - FIT_SEEN.get('at', 0) > 60 or FIT_SEEN.get('fits') != fits:   # the user's answer changed: looked at again
        found = {}
        def look(name, model, least):   # True: surely logged in; None from one that says so only when a login record is there
            try:
                if (ok := bases.get(name).usable()[0]) is True or ok is least is None:
                    found[name] = model or (bases.get(name).models() or [{}])[0].get('id')
            except Exception:   # a program that cannot even be asked is not what the user has
                pass
        looks = [threading.Thread(target=look, args=fit, daemon=True) for fit in fits]
        end = [t.start() for t in looks] and time.time() + FIT_S
        [t.join(max(0, end - time.time())) for t in looks]
        FIT_SEEN.update(at=time.time(), found=dict(found), fits=fits)
    name, model = next(((f[0], FIT_SEEN['found'][f[0]]) for f in bases.FITS if FIT_SEEN['found'].get(f[0])), (None, None))
    if not name:   # no subscription logged in here: a subscription the user connected in the software's settings, never the free route over it
        route = next(iter(bases.own_routes()), None)
        if not route:
            return usual
        name, model = route[0], route[1]
        return dict(usual, viola=dict(usual['viola'], base=name, model=model), team={s: dict(i, base=name, model=model) for s, i in usual['team'].items()},
                    fitted=name, note=OWN_ROUTE.format(name=route[2]))
    return dict(usual, viola=dict(usual['viola'], base=name, model=model), team={s: dict(i, base=name, model=model) for s, i in usual['team'].items()},
                fitted=name, note=FITTED.format(title=bases.get(name).title))


SETTINGS = ('base', 'model', 'title', 'trade', 'about', 'read_only', 'effort')   # what the user sets for a seat; the rest of its entry (session and the like) is the desk's
CHECKED = dict(passed='已通过', failed='没通过', broken='检查出错', skipped='已跳过', waived='已放行', later='没查完', stopped='已停止', unconfirmed='待同意运行')   # the window's words (shell/check-ui.js STATE)
WAIVED = '已放行，下次交付时这条检查没通过或出错会自动跳过一次。已经结束的任务不会自动重来，需要它重新提交就在对话里说一声。'
WAIVED_THESE = '已放行，只认现在这一份文件，下次交付时你选中的问题会自动跳过一次。成员要是正在重做，文件变了就要在新的结果上再放行。要是已经停下了，在对话里让它再交一次。'
SHORT = lambda path: '' if path.startswith('.creator/') else path   # noqa: E731  the software's own folder (a sheet of frames, a scratch file) is no place the user needs to know
KIT = dict(ask='问了{who}', tell='给{who}捎了话', answer='回答了{who}的问题', wait='等{who}回话', check='自己检查了一遍', later='把一条命令放到后台去跑', cancel='停了一条后台命令', propose='记下一条你的习惯',
           frames='看了画面', listen='看了声音的起伏', material='把资料转成文字', fetch='下载素材', gen='生成图片或视频', sfx='找音效', post='做后期效果', draftcheck='查剪映草稿', wc='数了字数',
           netdisk='从网盘拿文件', spawn='', retire='')   # the kit's commands by what they do; a helper coming or going has a line of its own
KIT_CALL = re.compile(r'''tool\.py['"]?\s+([\w@-]+)(?:\s+['"]?([\w-]+))?''')
DID = dict(read_image='看了画面', read='读了文件', shell='运行了一条命令', delegate='用了会叫起别的模型的工具', Monitor='看了后台命令的进度', TaskOutput='看了后台命令的进度', BashOutput='看了后台命令的进度', TodoWrite='记了一下要做的事', Glob='找了文件', Grep='在文件里搜了一下', WebSearch='上网查了资料', WebFetch='上网查了资料')   # by canon, then by a tool's own name; any other tool is 用了一个工具, its name never in the words the user reads


def home_of(folder, *parts):
    """folder/.creator (and `parts` below it), looked at before anything in it is: one of them a link or a junction leading out of the project is No."""
    path = Path(folder) / HOME
    for part in ('', *parts):
        if facts.leads_out(path := path / part if part else path, folder):
            raise No(f'项目里的 {path.relative_to(folder).as_posix()} 是指到项目外面的链接或目录联接，软件不打开这个项目。', 'bad_input')
    renamed.upgrade(Path(folder) / HOME)   # a project saved under the team leader's old name is converted here, once
    return path


def setup(folder, base=None, model=None, team=None, plugins=None, title=None, trade=None, name=None, read_only=None):
    """Create the project (the default team for what is not named), or change only what is named: a new harness or model for Viola
    starts its new session, told what was done before. `title` (and "title" in a team entry) is the name the owner sees for that seat;
    `trade` picks the one rule sheet it is given. An existing project with nothing named is left exactly as it is."""
    home, name, usual = home_of(folder), name if name is None else named(name), defaults()
    try: project = events.load(home / 'project.json', _MISSING)
    except OSError: raise No(UNREADABLE.format(file=f'{HOME}/project.json'), 'bad_project', file=f'{HOME}/project.json') from None
    except ValueError: raise No(BROKEN.format(file=f'{HOME}/project.json'), 'bad_project', file=f'{HOME}/project.json') from None
    if project is _MISSING:
        if events.alive(home / 'kit' / 'box' / 'alive'):
            raise No('这个项目正在运行，但项目设置文件暂时不在，软件没有用默认成员覆盖。等几秒再试。', 'busy')
        project = dict(seats={})
    elif not (isinstance(project, dict) and isinstance(project.get('seats'), dict)):
        raise No(BROKEN.format(file=f'{HOME}/project.json'), 'bad_project', file=f'{HOME}/project.json')
    before = json.dumps(project, sort_keys=True)
    if not base and 'viola' not in project['seats']:
        usual = fitted(usual)
        base, model, team, title, trade = usual['viola']['base'], usual['viola']['model'], team or usual['team'], title or usual['viola'].get('title'), trade or usual['viola'].get('trade')
        read_only = usual['viola'].get('read_only') if read_only is None else read_only
    if plugins is None and 'plugins' not in project:   # a project already set up keeps the plugins it has
        plugins = usual['plugins']
    old, kept = project['seats'].get('viola', {}), {seat: dict(info) for seat, info in project['seats'].items()}
    viola = project['seats']['viola'] = dict(old, base=base or old['base'] if old else base, model=model or old.get('model'), title=title or old.get('title'),
                                           trade=trade or old.get('trade'), session=old.get('session'))
    only(viola, read_only, old)
    if (viola['base'], viola['model']) != (old.get('base'), old.get('model')):
        [viola.pop(k, None) for k in ('faded', 'sent', 'heard', 'blind', 'effort', 'no_thinking')]   # a thinking level was said for the old model
        viola['session'] = None
    for seat, info in (team or {}).items():
        fine(seat, [*project['seats'], *(team or {})])
        project['seats'][seat] = dict(base=info['base'], model=info['model'], session=None, title=info.get('title'), trade=info.get('trade'))
        only(project['seats'][seat], info.get('read_only'), kept.get(seat, {}))
    for seat, info in project['seats'].items():
        if info.get('trade') and Path(info['trade']).name != info['trade']:
            raise No(f'工种只写名字：{info["trade"]!r}', 'bad_input')
        if about := (team or {}).get(seat, {}).get('about', kept.get(seat, {}).get('about')):   # what it is good at stays unless the team file says otherwise
            info['about'] = about
    project['plugins'] = plugins if plugins is not None else project['plugins']
    project.update({'name': name} if name else {})
    if json.dumps(project, sort_keys=True) != before:
        events.save(home / 'project.json', project)
        events.emit(home, 'team.fitted', text=usual['note']) if usual.get('note') and 'viola' not in kept else None   # the user hears whose quota the team spends
    if not (home / '规矩.md').exists():
        (home / '规矩.md').write_text('', encoding='utf-8')
    return project


def only(seat, asked, old):
    """read_only has three states: not said (None) keeps what the seat had, False takes it away, True sets it."""
    asked = old.get('read_only') if asked is None else asked
    seat.pop('read_only', None)
    seat.update({'read_only': True} if asked else {})


def fine(seat, others=()):
    """A seat name a team file gives: its folder in the kit is named so, on a system that may not tell case apart and has device names
    (con, nul, com1…): none of those, and none another seat has in any case (one folder, one launcher and key, for two seats)."""
    from .desk import RESERVED
    if not seat.isascii() or not seat.replace('-', '').replace('_', '').isalnum() or seat.casefold() in RESERVED or \
            seat.casefold() in {o.casefold() for o in others if o != seat}:
        raise No(f'成员的名字只用英文字母、数字、横线：{seat}。名字给人看的那个写在 title 里。', 'bad_input')


def whole(team):
    """The team the user saved, without the parts of it that are broken or were not written yet when it was saved: a new project still opens on it.
    None when nobody can tell who leads it; the file itself stays as it is."""
    good = lambda s: isinstance(s, dict) and isinstance(s.get('base'), str) and s['base'] and isinstance(s.get('model'), (str, type(None)))   # noqa: E731
    if not isinstance(team, dict) or not good(team.get('viola')):
        return None
    seats, plugins = team.get('team'), team.get('plugins')
    seats = {n: dict(s, model=s.get('model')) for n, s in seats.items() if good(s)} if isinstance(seats, dict) else {}
    return dict(team, viola=dict(team['viola'], model=team['viola'].get('model')), team=seats, plugins=plugins if isinstance(plugins, list) else events.load(TEAM)['plugins'])


def defaults(op='show', file=None, fit=False):
    """The team a new project gets: the user's own if saved (outside any project; CREATOR_USER_DIR moves the folder, for tests and the
    window's own checks), else the one that comes with the software. `set` checks a team file and saves it, `reset` deletes the user's."""
    from .. import bases
    from ..bases.base import user_dir
    mine = user_dir() / '默认项目.json'
    warn = []
    if op == 'set':
        try:
            given = events.load(file)
            seats = [('viola', given['viola']), *given.get('team', {}).items()]
            [(info['base'], info['model'], fine(seat, [s for s, _ in seats]) if seat != 'viola' else None) for seat, info in seats]
        except No:
            raise
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise No('这个文件不是一组成员的格式：要有 viola，它和 team 里每一位都要写 base 和 model。', 'bad_file') from error
        may = consent.may_start()   # one the user just picked is asked whether it works; the free model the team came with is no pick
        for seat, info in seats:
            if info['base'] not in bases.ALL:
                raise No(f'没有叫 {info["base"]} 的 AI 程序。能选的有：{"、".join(bases.get(n).title for n in bases.ALL if n != "fake")}。', 'unknown_base')
            if (consent.picked(info) or may(info['base'])) and (state := bases.get(info['base']).usable())[0] is False:
                warn.append(f'默认一组里{title_of(info, seat)}用的 {bases.get(info["base"]).title} 现在用不了：{state[1]}。新项目里它要等这个解决了才能干活。')
        if not all((TEAM.parent / 'plugins' / name / 'plugin.json').is_file() for name in given.setdefault('plugins', [])):
            raise No(f'没有这个插件：{"、".join(n for n in given["plugins"] if not (TEAM.parent / "plugins" / n / "plugin.json").is_file())}。', 'bad_input')
        data = (json.dumps(dict(viola=given['viola'], team=given.get('team', {}), plugins=given['plugins']), ensure_ascii=False, indent=1) + '\n').encode('utf-8')
        facts.wrote(mine, data)   # told first: the window's change while a member works stays, a put-back never falls between
        mine.parent.mkdir(parents=True, exist_ok=True)
        (spare := mine.with_name(mine.name + '.tmp')).write_bytes(data)
        os.replace(spare, mine)
    elif op == 'reset':
        facts.wrote(mine, removed=True)
        mine.unlink(missing_ok=True)
    try:
        saved = events.load(mine)
    except ValueError:   # cut short or emptied by a crash
        saved = None
    saved = whole(renamed.defaults(saved))
    got = dict(saved or events.load(TEAM), **{'from': 'user' if saved else 'builtin', 'file': str(mine)}, **({'warning': ' '.join(warn)} if warn else {}))
    return fitted(got) if fit else got   # fit: the team a new project would really get, for the window's card


def records(folder):
    """Every job record of the project, oldest first: [(number, path)]."""
    jobs = home_of(folder) / 'jobs'
    return sorted(((int(p.name), p) for p in jobs.glob('*') if p.name.isdigit() and (p / 'job.json').exists()), key=lambda item: item[0])


def numbers(home):
    """The numbers of the project's jobs, oldest first, from one look at the folder: no file of any job is opened."""
    try:
        return sorted(int(e.name) for e in os.scandir(Path(home) / 'jobs') if e.name.isdigit())
    except FileNotFoundError:
        return []


def seats_of(home, log, live={}):
    """seat -> its jobs' numbers, oldest first: from the project's record (whom each job's words were for), a job's own file only where it says nothing."""
    to = {e.get('id'): e.get('to') for e in log if e['kind'] == 'msg'}
    got, out = {e['job']: to.get(e.get('id')) for e in log if e['kind'] == 'msg.got' and isinstance(e.get('job'), int)}, {}   # a line missing a field tells nothing
    for n in numbers(home):
        if seat := live.get(n) or got.get(n) or events.meta(Path(home) / 'jobs' / str(n) / 'job.json').get('seat'):
            out.setdefault(seat, []).append(n)
    return out


DONE_HEAD = ('这件活之前已经做了的（软件照项目文件夹里现在有的东西列，不是谁记得的；没取到的写了没取到）：')
DONE_TAIL = ('续做时先照这里接着做，不要从头再来。导出、发布、上传、发消息这类做了就收不回的动作，上面没写已完成的一律当作没确认：'
             '先看 导出/ 里有没有、上面的后台任务是什么结果，再决定做不做。')


def done_so_far(folder, now=None):
    """What a member taking over (a new conversation after a broken one, a reopened job, a newcomer) is shown of the work so far,
    from the folder as it is: each episode's clips and length, the draft area's last files, the last cut note, the background commands
    and how they ended, what was saved for the user. '' when there is none of it (a new project). Without it a new conversation
    after a break reads the folder, sees little progress and starts over."""
    work, home, now, out = Path(folder), home_of(folder), now or time.time(), []
    ago = lambda t: '刚才' if now - t < 90 else f'{int((now - t) // 60)} 分钟前' if now - t < 7200 else f'{int((now - t) // 3600)} 小时前'   # noqa: E731
    out += model_kit.side('so_far', work, home, now, other=[])   # the timelines and the last note left on them
    scratch = home / 'scratch'
    try:
        drafts = sorted((p for p in scratch.rglob('*') if p.is_file()), key=lambda p: -p.stat().st_mtime)[:10] if scratch.is_dir() else []
        drafts and out.append('- 草稿区最近改过的：' + '、'.join(f'{p.relative_to(work).as_posix()}（{ago(p.stat().st_mtime)}）' for p in drafts))
    except OSError:
        out.append('- 草稿区最近改过的：没取到')
    said = events.read(home) if home.is_dir() else []
    answers = {e.get('re'): str(e.get('text') or '') for e in said if e['kind'] == 'msg' and e.get('re') is not None}
    jobs = []
    for e in [e for e in said if e['kind'] == 'msg' and e.get('to') == 'desk' and e.get('ask') and e.get('sender') not in ('owner', 'desk')][-8:]:
        got = answers.get(e.get('id'))
        code = re.search(r'退出码\s*(-?\d+)', got or '')
        state = ('还没有结果（在跑，或者软件关过、它已经断了）' if got is None else '完成了' if code and code.group(1) == '0' else
                 f'没成（退出码 {code.group(1)}）' if code else '超过时间上限被停了' if '时间上限' in got else '有结果了：' + got.splitlines()[0][:60])
        ran = str(e.get('text') or '')
        ran = ran if len(ran) <= 300 else ran[:300].rsplit(' ', 1)[0] + ' ……（太长，后面没写）'   # whole where it can be: it is copied to run it again
        jobs.append(f'第 {e.get("id")} 号 `{ran}` {state}')
    jobs and out.append('- 后台任务：' + '；'.join(jobs))
    saved = []   # what is at the top of 导出/ and 交付/: a folder (a CapCut draft package) is one thing, with how many files it holds
    for top in ('导出', '交付'):
        try:
            for p in (work / top).iterdir() if (work / top).is_dir() else []:
                if p.name.startswith('.'):
                    continue
                inner = [f for f in p.rglob('*') if f.is_file()] if p.is_dir() else []
                saved.append((max([p.stat().st_mtime, *(f.stat().st_mtime for f in inner)]), p.relative_to(work).as_posix(),
                              f'文件夹，{len(inner)} 个文件' if p.is_dir() else f'{p.stat().st_size / 1e6:.1f} MB'))
        except OSError:
            saved.append((now, top + '/', '没取到'))
    saved = sorted(saved, reverse=True)[:10]
    saved and out.append('- 已经存给用户的：' + '、'.join(f'{name}（{size}，{ago(t)}）' for t, name, size in saved))
    return '\n'.join([DONE_HEAD, *out, DONE_TAIL]) if out else ''


def history(folder, seat=None, last=8, after=0, skip=0):
    """What a newcomer needs to take over from the folder alone, and every word said to its seat about work not yet done.
    after: a temporary helper's jobs before this number were another helper's of the same name. Only the jobs it tells are read.
    skip: the job at hand, whose task goes with it anyway (told to a new conversation mid-job, it came three times); or several, when what
    earlier jobs were told goes along too (job.UNSENT)."""
    skip, *late = skip if isinstance(skip, (list, tuple)) else [skip]
    home, lines, mine = home_of(folder), [], []
    said = events.read(home)
    for number in reversed([n for n in numbers(home) if n not in late]):
        if len(lines) == last:
            break
        if number == skip or not (job := events.meta((path := home / 'jobs' / str(number)) / 'job.json')).get('seat'):
            continue
        result, task = events.meta(path / 'result.json'), (str(events.meta(path / 'card.json').get('task') or '').strip().splitlines() or [''])[0][:80]
        if result.get('delivery') == 'unknown':
            continue
        ended = f'{result.get("group")}，{result.get("why")}这件活期间变了的文件：{(result.get("changed") or [])[:6]}' if result else '断在半路，没有结束记录'
        lines.insert(0, f'第 {number} 件（{job["seat"]}）：{task} → {ended}')
    for number in reversed(seats_of(home, said).get(seat, []) if seat else []):   # the jobs of this seat since it last got something done: waiting, stopped, broken, out of quota
        if number <= after or events.meta(home / 'jobs' / str(number) / 'result.json').get('status') == 'done':
            break
        if number not in (skip, *late) and events.meta(home / 'jobs' / str(number) / 'result.json').get('delivery') != 'unknown':
            mine.insert(0, number)
    done = done_so_far(folder)   # what is there to go on from, said whether earlier jobs are or not (a job broken off midway has none)
    if not lines:
        return done
    got = {e.get('id'): e.get('job') for e in said if e['kind'] == 'msg.got'}   # a message handed out again belongs to the job that got it last
    text = {e.get('id'): e.get('text', '') for e in said if e['kind'] == 'msg'}
    to = lambda e: '、'.join(f'{n} 号「{text.get(n, "")}」' for n in e.get('covers') or [e['re']])   # noqa: E731  an answer names a number: this conversation never heard what it was
    told = [f'{e.get("id")} 号，{e.get("sender")}' + (f'（更正 {e["fixes"]} 号）' if e.get('fixes') else '') + (f'（答复你的 {to(e)}）' if e.get('re') else '') + f'：{e.get("text", "")}'
            for e in said if e['kind'] == 'msg' and got.get(e.get('id')) in mine]
    return ('这个项目之前做过的事（最近的在后）：\n' + '\n'.join(lines[-last:]) +
            f'\n完整记录在工作目录的 {HOME}/ 里：events.jsonl 是往来的消息，jobs/编号/ 是每件活的经过和结果。' +
            (f'\n\n你手上的活（第 {"、".join(map(str, mine))} 件）没有做完。当时对你说过的话按先后列在下面，后面的和前面冲突时以后面的为准：\n' + '\n'.join(told) if told else '') +
            ('\n\n' + done if done else ''))


project_notes = None   # optional host reader for software-generated sections of the project's own rules
USER_RULES = []   # (home, info) -> text: the user's preferences from outside the project (their preference folder), put here by whoever wires it at start


def rules_for(home, info):
    """The user's own rules for every project (通用规矩.md in the user's folder: this machine's scripts and accounts, never in the software),
    the project's own rules, and the one sheet for this seat's trade; never every trade's. Then the user's preferences (USER_RULES), last:
    the words every seat gets say they outrank the software's own ways."""
    sheets = [events._user_folder() / '通用规矩.md', home / '规矩.md'] + ([RULES / f'{info["trade"]}.md'] if info.get('trade') else [])
    from .. import bases
    rules = {p: events.readable(p, lambda: p.read_text(encoding='utf-8-sig')).strip() for p in sheets if p.is_file()}
    if project_notes and sheets[1] in rules:
        rules[sheets[1]] = project_notes(home, rules[sheets[1]])
    return '\n\n'.join(filter(None, (*rules.values(), bases.profile_for(info.get('model')), *(preferences(f, home, info) for f in USER_RULES))))


def preferences(read, home, info):
    try:
        return (read(home, info) or '').strip()
    except Exception as error:   # a member still starts; it is told, and tells the user, that their preferences were not read this time
        return f'（用户的偏好这次没读到：{type(error).__name__}：{error}。照软件自带的做法做，回话里告诉用户偏好没读到。）'


def take_over(folder, argv, card=None, run=''):
    """The request handed to the desk running for this folder: (its answer, None). When no desk takes it, this call gets the one right
    to be that desk: (None, the hold for open_desk). Never both, and never two callers at once."""
    while not (answer := hand(folder, argv, card, run)):
        if hold := events.claim(home_of(folder) / 'desk.lock'):   # one closing down holds it till its heartbeat is gone
            return None, hold
        time.sleep(0.05)
    return answer, None


def open_desk(folder, hold=None, **settings):
    """The desk for this folder; `hold` (from take_over) is let go when it has run. Opened without one only where no other can run."""
    from . import rules
    from .desk import Desk
    home = Path(folder) / HOME
    try:
        Desk.fenced(home, folder)   # never read through a .creator that leads out of the project
        renamed.upgrade(home)
        project = config(home)
        if not project:
            raise No('这个文件夹还没建成项目，或项目设置文件不在了。重新打开项目后软件会用默认成员建好，对话记录还在。', 'no_project')
        desk = Desk(home, folder, project['seats'], kit=HOME + '/kit', rules=lambda seat: rules_for(home, project['seats'][seat]), hold=hold,
                    plugins=project['plugins'], owner=True, remember=lambda: keep(desk, project), history=lambda seat, skip=0: history(folder, seat, after=desk.seats[seat].get('since', 0), skip=skip), **settings)
    except BaseException:
        hold and events.let_go(hold)
        raise
    desk.owner_calls['state'] = lambda: state(folder, False, {desk.number_of(seat): seat for seat in list(desk.running)},
                                              {n: dict(i) for n, i in list(desk.seats.items()) if i.get('temp')},
                                              fallback=dict(project, seats={n: dict(i) for n, i in list(project['seats'].items())}), decided=desk.answers.says)   # its temporary seats live only in it
    desk.owner_calls['change'] = lambda text: apply(desk, project, **json.loads(text), mailbox=True)
    desk.owner_calls['waive'] = lambda check, reason, seat, rid, scope=None: rules.waive(home, check, reason, seat or None, rid, json.loads(scope) if scope else None) and None
    desk.project = project
    return desk


BROKEN = '项目设置文件 {file} 坏了，读不了，软件没动你的素材、成片和对话记录。刚改过就改回去，或从备份恢复。不会改就把它改名或删掉，再打开项目，软件会用默认成员重新建好，对话记录还在，成员之后也能换。'
UNREADABLE = '项目设置文件 {file} 现在读不到或写不进去（可能被杀毒软件、网盘同步或其他程序占着），软件没动你的素材、成片和对话记录。等几秒再试，或先关掉占用它的程序。'


def config(home, _omitted=None):
    """The project's settings (project.json), or None before it is set up. One unreadable, cut short, null, or turned into anything but a
    project's settings, is told the user in words (No, bad_project): never a bare error out of state, the timeline or the desk."""
    try: value = events.load(Path(home) / 'project.json', _MISSING)
    except OSError: raise No(UNREADABLE.format(file=f'{HOME}/project.json'), 'bad_project', file=f'{HOME}/project.json') from None
    except ValueError: value = False
    if value is _MISSING: return None
    seat = lambda i: isinstance(i, dict) and isinstance(i.get('base'), str) and i['base'] and isinstance(i.get('model'), (str, type(None)))   # noqa: E731
    if not (isinstance(value, dict) and isinstance(value.get('seats'), dict) and value['seats'] and isinstance(value.get('plugins', []), list) and all(seat(i) for i in value['seats'].values())):
        raise No(BROKEN.format(file=f'{HOME}/project.json'), 'bad_project', file=f'{HOME}/project.json')
    _omitted.update(n for n, i in value['seats'].items() if 'model' not in i) if _omitted is not None else None
    [i.setdefault('model', None) for i in value['seats'].values()]
    value.setdefault('plugins', [])
    return value


consent.READ.update(team=renamed.defaults, seats=lambda folder: (config(Path(folder) / HOME) or {'seats': {}})['seats'].values())


class No(ValueError):
    """A change the software turns down: words for the user, and a code the window picks its screen by."""
    def __init__(self, error, code, **more):
        super().__init__(error)
        self.out = dict(error=error, code=code, **more)


def named(name):   # the project's own name as given, or why it cannot be
    if not (name or '').strip() or len(name.strip()) > 60:
        raise No('名字最多 60 个字。', 'bad_input') if (name or '').strip() else No('名字不能是空的。', 'empty_name')
    return name.strip()


def keep(desk, project, change=None):
    """Under the desk's lock: its copy takes the seats and settings the file has now (written by a command that found no desk, perhaps),
    keeping each seat's own state; then the change; then it is written. Missing or unreadable on disk never clears in-memory seats."""
    with desk.lock:
        no_model, bad = set(), None
        try: now = config(desk.home, _omitted=no_model)
        except No as err: now, bad = None, err
        if bad and change: raise bad
        if now is not None:
            [project['seats'].pop(n) for n in [n for n in project['seats'] if n not in now['seats'] and n not in desk.running and not project['seats'][n].get('temp')]]
            for name, seat in now['seats'].items():
                mine = project['seats'].setdefault(name, {})
                [mine.pop(k, None) for k in SETTINGS]
                mine.update({k: seat[k] for k in SETTINGS if k in seat})
                if 'session' in seat: mine.setdefault('session', seat['session'])
            project.update({k: v for k, v in now.items() if k != 'seats'})
        snap = ({k: copy.deepcopy(v) for k, v in project.items() if k != 'seats'}, dict(project['seats']), {n: copy.deepcopy(s) for n, s in project['seats'].items()}) if change else None
        out = change() if change else None
        if bad or (now is None and not change and (not desk.open or not desk.home.is_dir())): return out
        saved = dict(project, seats={n: {k: v for k, v in s.items() if not (n in no_model and k == 'model' and v is None)} for n, s in project['seats'].items() if not s.get('temp')})
        try: events.save(desk.home / 'project.json', saved)
        except OSError as err:
            if not change:
                print(f'[project.keep] 暂存项目设置失败，保留内存设置：{err}', file=sys.stderr)
                return out
            top_snap, seat_refs, seat_vals = snap
            seats = project['seats']; seats.clear()
            for n, old in seat_refs.items(): old.clear(); old.update(seat_vals[n]); seats[n] = old
            project.clear(); project.update(top_snap, seats=seats)
            raise No(UNREADABLE.format(file=f'{HOME}/project.json'), 'bad_project', file=f'{HOME}/project.json') from None
        return out


def change(folder, op, **args):
    """Add, change or remove a seat, or name the project: by the desk running for the folder (it keeps the seats in memory), else by one opened for this."""
    home = home_of(folder)
    if not (home / 'project.json').exists() and not events.alive(home / 'kit' / 'box' / 'alive'):
        raise No('这个文件夹还没建成项目。', 'no_project')
    answer, hold = take_over(folder, ['change', json.dumps(dict(args, op=op), ensure_ascii=False)])
    if answer:   # else no desk took it, so it is done here
        out = json.loads(answer['text']) if answer['code'] == 0 else dict(error=answer['text'], code='retry')
        if 'code' in out:
            raise No(**out)
        return out
    desk = open_desk(folder, hold)
    try:
        with desk.lock:
            desk.open = False
            return apply(desk, desk.project, op, **args)
    finally:
        desk.run()


def apply(desk, project, op, seat=None, base=None, model=None, title=None, trade=None, about=None, read_only=None, stop=False, name=None, mailbox=False, on=None, defaults=None, available=None, effort=None, stop_job=None):
    """One change, checked first; a seat at work is stopped first if the user said so. Seats in a conversation are told it next time (not in the timeline)."""
    from .. import bases
    def do():
        nonlocal seat
        seats, info, news = project['seats'], project['seats'].get(seat, {}), ''
        if op == 'rename':
            project['name'] = named(name) if name != '' else None   # 空的：去掉自己起的名字，回到文件夹名
            return dict(name=project['name'])
        if op != 'add' and seat not in seats:
            raise No('项目里没有这一位，可能刚被去掉了。', 'no_such_seat')
        if op == 'remove' and seat == 'viola':
            raise No('Viola不能去掉，可以给它换模型。', 'is_viola')
        if title is not None and (not title.strip() or len(title) > 60) or op == 'add' and not (base and model) or base and base != info.get('base') and not model:
            raise No('名字不能是空的，最多 60 个字；要换 AI 程序就也选一个模型。', 'bad_input')
        if title in [title_of(other, n) for n, other in seats.items() if n != seat]:
            raise No(f'已经有一位叫{title}了，换个名字。', 'title_taken')
        if base and base not in bases.ALL:
            raise No(f'没有叫 {base} 的 AI 程序。能选的有：{"、".join(bases.get(n).title for n in bases.ALL if n != "fake")}。', 'unknown_base')
        usable, why = bases.get(base).usable() if base else (None, None)
        if usable is False:
            raise No(f'{bases.get(base).title} 现在用不了：{why}。{title or title_of(info, seat) or "新的一位"}加不上。{bases.get(base).fix}。', 'base_unavailable', base=base)
        fresh = op != 'add' and (op == 'remove' or (base or info['base'], model or info['model']) != (info['base'], info['model']))   # a new harness or model: a new conversation
        level = None if effort in (None, '', 'default') else effort   # the thinking level '' or default takes it away, None leaves it
        if level and op != 'remove' and level not in bases.get(base or info['base']).efforts(model or info['model']):
            raise No(f'{bases.get(base or info["base"]).title} 的这个模型不支持「{level}」这一档。', 'bad_input')
        flipped = op == 'set' and read_only is not None and bool(read_only) != bool(info.get('read_only'))   # the rule changes mid-job: the old job stops first
        if (info.get('read_only') if read_only is None else read_only) and (op == 'add' or op == 'set' and (fresh or flipped)) and getattr(kind := bases.ALL.get(base or info['base']), 'holds_read_only', None) is False:
            raise No(bases.CANNOT.format(title=kind.title), 'bad_input')   # one set so before keeps its other settings changeable: it is stopped when it is to start (run_turn)
        stopped = free(desk, seat, title_of(info, seat), stop, '去掉' if op == 'remove' else '换' if fresh else '改只读', stop_job) if fresh or flipped else None
        if op == 'remove':
            desk.cancel(seat) if 'open_card' in info else None   # its job that was waiting for answers ends here
            for m in [m for m in desk.msgs if m['to'] == seat and m['ask'] and not m['done']]:   # whoever asked it does not wait in vain
                desk.post('desk', m['sender'], f'{title_of(info, seat)}已经被去掉了，这个问题没人答。你自己接着做，或者问别人。', re=m['id'])
            project.setdefault('removed', {})[seat] = title_of(seats.pop(seat), seat)   # its name stays readable in the records
            desk.forget(seat)   # what it asked that nobody took up yet, the user's question among them, is closed
            news, out = f'{title_of(info, seat)}（{seat}）已经从项目里去掉了，不能再找它。', dict(seat=seat, removed=True, stopped_job=stopped)
            desk.emit(desk.home, 'seat.remove', sender='owner', seat=seat, title=title_of(info, seat), stopped_job=stopped)
        else:
            if op == 'add':
                taken = {s.casefold() for s in [*seats, *project.get('removed', {}), *(p.name for p in (desk.work / desk.kit).glob('*'))]}
                n = next(i for i in count(2) if f'member-{i}' not in taken)   # never a removed seat's name, nor one a temporary seat or a folder has in any case
                seat, info = f'member-{n}', seats.setdefault(f'member-{n}', dict(session=None, title=f'成员 {n}'))
                desk.fit(seat)
            info.update({k: v for k, v in dict(base=base, model=model, title=title, trade=trade, about=about, read_only=read_only).items() if v is not None})
            if fresh:
                [info.pop(k, None) for k in ('faded', 'sent', 'heard', 'blind', 'effort')]   # one said for the old model is not the new one's
                info['session'] = None
            if base or model or effort is not None:   # picked again, the same or not: thinking is asked for again too
                info.pop('no_thinking', None)
            if effort is not None:   # taken up from the next turn on; the turn at work goes on as it was (no stop)
                info.pop('effort', None)
                info.update({'effort': level} if level else {}, model=bases.shown(info['base'], info['model']))   # a level kept in the model's name gives way to the one picked now
            out = dict(seat=seat, title=title_of(info, seat), base=info['base'], model=info['model'], **({'effort': info['effort']} if info.get('effort') else {}), **({'new_session': fresh} if op == 'set' else {}), **({'warning': why} if why else {}))
            if op == 'add':
                news = f'项目里新加了一位：{info["title"]}（{seat}），用的是 {bases.get(base).title}。要它帮忙就用 ask {seat}。'
                desk.emit(desk.home, 'seat.add', sender='owner', seat=seat, title=info['title'], base=base, model=model)
        [other.setdefault('news', []).append(news) for other in [o for n, o in seats.items() if news and n != seat and o.get('session')]]
        return out
    try:
        if op == 'mcp':   # kept in the user's folder (the core goes by that); the copy in project.json is for the settings page that still shows it
            with _sw_lock():
                mine = mcp_switch(desk.work, project.get('mcp'), strict=True) or {}
                enabled = mine.get('on') if isinstance(mine.get('on'), list) else defaults
                disabled = mine.get('off') if isinstance(mine.get('off'), list) else []
                names = [n for n in available if n != name and n in enabled and n not in disabled] + [name] * bool(on)
                out = keep(desk, project, lambda: (project.__setitem__('mcp', dict(on=names, off=[])), dict(ok=True, on=names))[1])
                _keep_switch(desk.work, dict(on=names, off=[]))
                return out
        return keep(desk, project, do)
    except No as no:   # through the mailbox, a refusal is an answer like any other
        if not mailbox:
            raise
        return no.out


def free(desk, seat, title, stop, what, stop_job=None):
    """A seat at work is stopped first, if the user said so: the number of the job stopped, or None when it was not at work."""
    if seat not in desk.running:
        return None
    number = desk.number_of(seat)
    if not stop or (stop_job is not None and stop_job != number):
        raise No(f'{title}手上有活（第 {number} 件），先让它停下才能{what}。', 'busy', job=number)
    desk.cancel(seat)
    if not desk.lock.wait_for(lambda: seat not in desk.running, 60):
        raise No(f'{title}还没停下来，这次没{what}。可以再点一次。', 'busy', job=number)
    return number


def hand(folder, argv, card=None, run=''):
    """Pass a request to the desk already running for this folder: its answer dict(text, code), code 0 only for an answer, never for an
    error. None when no desk took it (none there, or it stopped before taking it), so the caller can do it itself without doing it twice."""
    box = home_of(folder, 'kit', 'box')
    name, answer = box / uuid.uuid4().hex, None
    if not events.alive(box / 'alive'):
        return None
    said = dict(seat='owner', argv=list(argv), cwd=str(folder), card=card, job='')
    events.save(name.with_suffix('.q'), dict(said, run=run, mac=events.signed(events.peek(events.owner_key(folder), ''), name.name, said), own=priced.proof(name.name, said)))   # signed with the user's key, not the word 'owner' (never the key itself)
    while events.alive(box / 'alive') and not (answer and answer['code'] != SHUT):   # one closing down said so: wait till it is gone
        time.sleep(0 if (answer := answer or events.peek(name.with_suffix('.a'))) and answer['code'] != SHUT else 0.05)
    if answer is None:   # the desk is gone: a request it never took is withdrawn; one it took was answered before it went (see Desk.run)
        try:
            name.with_suffix('.q').unlink()
            return None
        except FileNotFoundError:
            answer = events.peek(name.with_suffix('.a'), LOST_REPLY)   # unless it was killed while at it
    name.with_suffix('.a').unlink(missing_ok=True)
    return None if answer['code'] == SHUT else answer


def send(folder, action, to, text, card=None, fixes=None, shown='', run='', **settings):
    """The owner's side of the mailbox: ask an agent, tell it something, or answer its question (to = question number).

    If a desk is already running for this folder the message is handed to it and this returns at once. Otherwise this
    call becomes the desk and returns when every agent has stopped; for `ask` it returns that job's result."""
    answer, hold = take_over(folder, [action, str(to), text] + (['--fixes', str(fixes)] if fixes else []) + (['--shown', shown] if shown else []), card, run)
    if answer:   # else no desk took it (none there, or one closing down), so this call becomes the desk
        return dict(status='handed' if answer['code'] == 0 else 'crashed' if answer is LOST_REPLY else 'blocked', why=answer['text'],
                    **({'reach': answer['reach']} if answer.get('reach') else {}))
    from ..for_model.kit import Bad
    desk, asked = open_desk(folder, hold, **settings), None
    desk.door.outside = not priced.USERS_OWN
    try:   # turned down here as a desk already running turns it down: in words, and this desk closes at once (no heartbeat left behind)
        if action == 'answer':
            asked = desk.msgs[int(to) - 1] if str(to).isdigit() and 0 < int(to) <= len(desk.msgs) else None
            if not asked or not asked['ask'] or asked['to'] != 'owner':
                raise Bad('这不是发给你回答的问题。' if asked else '没有这个问题编号。')
            desk.reply(asked, 'owner', text, run=run, click=(card or {}).get('listen_click'))
        else:
            watch = desk.post('owner', to, text, ask=action == 'ask', card=card, fixes=fixes, shown=shown, run=run)['id']
    except Bad as problem:
        return dict(status='blocked', why=str(problem))
    finally:
        desk.run()
    if asked:
        return desk.last.get(asked['sender']) or dict(status='noted', why=HELD if desk.seats.get(asked['sender'], {}).get('stopped') else '已记下。')
    return desk.results.get(watch) or dict(status='noted', why='已记下，它下次开工时会先看到。')


def cancel(folder, seat='', by='owner', jobs=''):
    """Stop what one seat (or everyone) is doing now, or waiting for an answer to; by 'owner' (the user) or 'desk' (the window quitting). jobs: Desk.cancel."""
    answer, hold = take_over(folder, ['cancel', seat, by, *([jobs] if jobs else [])])   # said only when given: the desk at work may be of an older version
    if answer:
        return json.loads(answer['text']) if answer['code'] == 0 else dict(status='crashed', why=answer['text'])
    desk = open_desk(folder, hold)
    with desk.lock:   # no desk was running, so nobody is at work: only a wait can be stopped, and nothing may start because of it
        out, desk.open = desk.cancel(seat, by, jobs), False
    desk.run()
    return out


def resume(folder, **settings):
    """Carry on the work that stopped half-way when its desk died. Returns when every agent has stopped again."""
    if not (hold := events.claim(home_of(folder, 'kit', 'box').parents[1] / 'desk.lock')):   # its kit and box fenced before the lock is taken
        return dict(status='handed', why='已经有一个进程在替这个项目干活。')
    desk = open_desk(folder, hold, **settings)
    desk.run()
    return desk.last.get(desk.viola) or next(iter(desk.last.values()), dict(status='noted', why='没有停在半路的活。'))


RESUBMIT = '这份检查结果放行不了，它和现在的文件或检查对不上。请在对话里让成员重新交一次，再放行新的那次。'   # opening the page again changes nothing: only a new delivery is seen with what a waiver goes by


def waive(folder, check, reason='', seat=None, scope=None):
    """The user lets one of the checks pass once: by the desk at work for the folder, else straight into the project's record. Only the user:
    a command run by a member is turned down (its programs carry CREATOR_SEAT), and members are never told the command."""
    if os.environ.get('CREATOR_SEAT'):
        raise No('只有用户能放行检查。', 'not_owner')
    if scope and scope.get('files') and not scope.get('content_id'):
        raise No(RESUBMIT, 'retry')   # a result kept from before the update, or a file that could not be read when it was checked
    if not (home_of(folder) / 'project.json').exists():
        raise No('这个文件夹还没建成项目。', 'no_project')
    if scope:
        from . import rules
        taken = rules.read(home_of(folder), judged=True)   # as a job takes them: the software's own from before an update are the version it ran (tools/old_checks.py)
        current = rules.listed(taken).get(check)   # none: the check folder's own fault, which no version goes with
        if (rules.check_version(taken, *current) if current else None) != scope.get('check_version'):   # a result kept from before the update names none
            raise No(RESUBMIT, 'retry')
    rid = uuid.uuid4().hex
    answer, hold = take_over(folder, ['waive', check, reason, seat or '', rid] + ([json.dumps(scope, ensure_ascii=False)] if scope is not None else []))
    if hold:   # no desk, or it stopped just then: written here, once, with no desk starting meanwhile
        from . import rules
        try:
            rules.waive(home_of(folder), check, reason, seat or None, rid, scope)
        finally:
            events.let_go(hold)
    elif answer['code']:
        raise No(answer['text'], 'retry')
    return dict(status='noted', why=WAIVED_THESE if scope else WAIVED)


class Named(dict):
    """Who is called what. A seat no longer in the team (a temporary helper that left, one removed) is named from the project's record,
    read only when such a seat is asked for; one no record names is said plainly. Never a KeyError: a record may name anyone who once was there."""
    def __missing__(self, seat):
        home, self.home = getattr(self, 'home', None), None
        self.update({n: t for n, t in came(events.read(home)).items() if n not in self} if home else {})
        return dict.get(self, seat) or GONE


def came(log):
    """The temporary helpers the project's record says came, by seat: what the user saw them called."""
    return {e['seat']: title_of(e, e['seat']) for e in log if e['kind'] in ('seat.spawn', 'seat.retire')}


def names(folder, log=None, strict=True, proj=_MISSING):
    """What the owner sees each member called: the title given in the project settings, else a plain default; `log`: the project's record, when read."""
    home = home_of(folder)
    if proj is _MISSING:
        try: proj = config(home)
        except No:
            if strict: raise
            proj = None
    project, called = proj or dict(seats={}), Named(YOU, **came(log or []))   # not set up (again): no team yet, the record still read
    called.update({**project.get('removed', {}), **{seat: title_of(info, seat) for seat, info in project['seats'].items()}})   # one removed and named again is who it is now
    called.home = home if log is None else None
    return called


def title_of(info, seat):
    """A seat as the user sees it named. A temporary one the old version titled with its internal name is a helper in words."""
    title = info.get('title') if not (info.get('temp') and info.get('title') == seat and not info.get('named')) else None
    return title or ('Viola' if seat == 'viola' else HELPER[0] if info.get('temp') else seat)


def state(folder, ask_desk=True, live={}, temps={}, fallback=None, decided=standing.decided):
    """Every seat's state, what waits for the owner, and the project as a whole. The one place a UI learns these from:
    a running desk answers for the jobs it is running (`live`) from its own memory, so what a model writes into their records changes nothing.
    `decided`: what the user answered to a question asked once for every project, as that desk knows it (a file alone may be another's writing).
    `temps`: the running desk's temporary seats (never in project.json), listed after the others with temp True."""
    answer = hand(folder, ['state']) if ask_desk else None
    if answer and answer['code'] == 0:   # an error there is never the state: it is read from the files then
        return json.loads(answer['text'])
    ask_desk or home_of(folder, 'kit', 'box')   # kit/box/alive is read below: fenced first (hand fenced it when it asked)
    home, seats, seen, log = home_of(folder), [], {}, events.read(home_of(folder))
    try: proj = config(home)
    except No:
        if fallback is None: raise
        proj = fallback
    proj = fallback if proj is None and fallback is not None else proj
    called = names(folder, log, proj=proj)   # a helper that came and left still has a name its words in the chat are shown with
    msgs = [m for m in messages(log) if not m['lost']]   # fields a line lacks take their defaults
    answered = {m['re'] for m in msgs if m['re']}
    got = {e.get('id'): e.get('via') for e in log if e['kind'] == 'msg.got'}   # the latest hand-over of each message
    jobs ={seat: [(n, home / 'jobs' / str(n)) for n in mine] for seat, mine in seats_of(home, log, live).items()}   # only each seat's latest are read below
    team = dict((proj or dict(seats={}))['seats'], **{n: dict(i, temp=True) for n, i in temps.items()})
    called.update({n: title_of(dict(i, temp=True), n) for n, i in temps.items()})
    from .. import bases   # here, not at the top: the bases do not load with every project read
    for name, info in team.items():
        seat = dict(seat=name, name=called[name], viola=name == 'viola', base=info['base'], model=bases.shown(info['base'], info['model']), temp=bool(info.get('temp')), about=model_kit.about_now(info.get('about')) or '', read_only=bool(info.get('read_only')), **({'effort': level} if (level := info.get('effort') or bases.level_in(info['base'], info['model'])) else {}),
                    **({'parent': info.get('parent'), 'retiring': True} if info.get('retiring') else {'parent': info.get('parent')} if info.get('temp') else {}),
                    sees_images=False if info.get('blind') else None, code='idle', job=None, round=0, doing='', act='', waiting_on=[], pushbacks=[],
                    quiet_s=0, last=None)
        for i, (number, path) in enumerate(reversed(jobs.get(name, []))):
            s = s if (s := events.meta(path / 'result.json')).get('status') else events.summary(path, number in live)   # one the desk still runs reads as at work whatever its files say (below)
            s = s if s.get('status') in (None, *events.ENDING) else dict(s, status='crashed')   # an end no version of this software writes: broken
            if s['status'] not in (None, 'waiting') and number not in live:   # one the desk still runs is handing back its answer: at work till that is said
                last = dict(job=number, code=events.ENDING[s['status']], text=events.GROUP[s['status']], status=s['status'], why=shown(s, 'why'), answers=s.get('answers', []))
                if s['status'] == 'quota':
                    q = events.quota_state(s.get('resets_at'), is_quota=True) if s.get('resets_at') is not None else quota_reset(info['base'], is_quota=True, seen=seen)
                    last.update(q)
                seat['last'] = last
                break
            if i == 0:
                s = events.summary(path, number in live)
                seat.update(code=('waiting' if s['status'] == 'waiting' else 'working') if s['status'] else s['code'], job=number, waiting_on=[old_on(n) for n in s['waiting_on']],
                            **{k: s[k] for k in ('round', 'doing', 'act', 'pushbacks', 'quiet_s')})
                asked = [called[m['to']] for m in msgs if m['sender'] == name and m['ask'] and m['to'] not in YOU and m['id'] not in answered]
                seat['doing'] = f'在等{"、".join(dict.fromkeys(asked))}回话' if asked and seat['doing'] == events.ASKING else seat['doing']   # whom, by name
        q_seat = (events.quota_state(seat['last']['resets_at'], is_quota=True) if seat['last'] and seat['last']['status'] == 'quota' and seat['last'].get('resets_at') is not None
                  else quota_reset(info['base'], is_quota=bool(seat['last'] and seat['last']['status'] == 'quota'), seen=seen))
        seat.update(q_seat)
        text = events.TEXT[seat['code']]
        line = (text + (f'，上一件{seat["last"]["text"]}' if seat['last'] else '') if seat['code'] == 'idle' else
                waiting(seat['waiting_on'], called) if seat['code'] == 'waiting' else
                text + (f'，{seat["doing"]}' if seat['doing'] else ''))
        seats.append(dict(seat, text=text, line=line))
    beat = home / 'kit' / 'box' / 'alive'   # a live desk keeps it fresh and writes its process id in it
    pid = events.owner(beat)   # one read: alive and its process id never disagree
    asks = [dict(id=m['id'], sender=m['sender'], text=m['text'], t=m['t'], **{k: v for k, v in (standing.whole(m) or (m['card'] if listening.ours(m) else priced.card(m))).items() if k in ('choices', 'lead', 'confirm', 'listen')}, **({'only_user': True} if (whose := 'user' if standing.key_of(m) or listening.ours(m) else priced.whose(m['text'])) else {}), **({'money': True} if whose == 'money' else {})) for m in msgs if m['to'] == 'owner' and m['ask'] and m['id'] not in answered
            and (not listening.ours(m) or listening.valid(folder, m))
            and (m['sender'] in team or pid is not None) and not (standing.key_of(m) and (decided(standing.key_of(m)) is not None or not standing.whole(m)))]   # with no desk a helper is gone (it lives in one), as is one removed: the next desk closes their questions
    code = 'working' if any(s['code'] not in ('idle', 'waiting') for s in seats) else 'needs_you' if asks else 'idle'
    quota_seats = [s for s in seats if (s['last'] or {}).get('status') == 'quota']
    top_q = (dict(resets_at=quota_seats[0]['resets_at'], resets_text=quota_seats[0]['resets_text'], resume_hint=quota_seats[0]['resume_hint'])
             if quota_seats else next((dict(resets_at=s['resets_at'], resets_text=s['resets_text'], resume_hint=s['resume_hint']) for s in seats if s.get('resets_at') is not None),
                                      events.quota_state()))
    return dict(desk=dict(alive=pid is not None, pid=pid if type(pid) is int else None), names=called,
                project=dict(code=code, text=dict(working='在干活', needs_you='等你回答', idle='停着')[code], name=(proj or {}).get('name'),
                             last=max((s['last'] for s in seats if s['last']), key=lambda last: last['job'], default=None), **top_q),
                seats=seats, for_owner=asks, **top_q,
                unseen=[m['id'] for m in msgs if m['sender'] == 'owner' and m['to'] in team and got.get(m['id'], 'stop') == 'stop'])   # the user's words no member has in hand yet, or ended unread with a stopped job


def shown(e, field):
    """One field of a job's ending or of a turn, as the user reads it. Only the software's own words for a stop by the user change, to 你:
    known by who stopped it (`by`), or in an older record (no `by`) by a cancelled job or a stopped turn whose field
    is that old sentence and nothing else. Words an agent or the user wrote are shown as written."""
    old = renamed.digest(e.get(field)) == OLD_STOPPED and (e.get('status') == 'cancelled' or e.get('verdict') == 'blocked')
    return YOU_STOPPED if e.get('by') == 'owner' or old else e.get(field)


def waiting(on, called):
    return '在等' + '、'.join('后台命令跑完' if n == 'desk' else called[n] + '的答复' for n in on)


LOST = dict(kind='msg', sender='desk', to='desk', text='（这一条记录坏了，读不出来）', ask=False, re=None, card=None, files=[], fixes=None, covers=None,
            cut=None, delivered=[], lost=True, t=0)   # a number whose line was cut short: kept, so every later number still finds its own message


def messages(logged):
    """The project's messages as a list where message n is at n - 1, whatever lines were lost (one line cut short moved every
    later one, and a desk would not open or marked the wrong question answered); fields a line lacks take their defaults."""
    by_id = {}
    for e in logged:
        if e['kind'] == 'msg' and isinstance(e.get('id'), int) and e['id'] > 0:
            by_id.setdefault(e['id'], e)
    return [{**LOST, **{k: v for k, v in by_id[n].items() if v is not None or k not in LOST}, 'lost': False, 'id': n, 'got': None, 'done': False} if n in by_id else
            {**LOST, 'id': n, 'got': None, 'done': True} for n in range(1, max(by_id, default=0) + 1)]


def said(e, called):
    """(layer, kind, words) for one recorded event, or None when it is not worth showing the owner. Layer 'chat' is what the
    owner and the agents said to each other; 'work' is what one agent did meanwhile, in words anyone can read."""
    kind = e['kind']
    if kind == 'msg':   # a command handed to the software is said by what it is, never as typed
        return 'work' if 'desk' in (e['sender'], e['to']) else 'chat', 'answer' if e['re'] else 'ask' if e['ask'] else 'tell', KIT['later'] if e['to'] == 'desk' else e['sender'] == 'owner' and e.get('shown') or e['text']
    if kind == 'job.start':
        return 'work', 'start', '开工了'
    if kind == 'seat.add':   # what the user did to the team is said where the user talks
        from .. import bases
        return 'chat', 'seat_added', f'加了{e["title"]}（{bases.get(e["base"]).title if e["base"] in bases.ALL else e["base"]}）'
    if kind == 'seat.remove':
        return 'chat', 'seat_removed', f'移除了{e["title"]}' + ('，它正在处理的任务已停止' if e.get('stopped_job') else '')
    if kind == 'seat.spawn':
        return 'work', 'seat_spawned', '叫来一位' + (title_of(e, e['seat']) if title_of(e, e['seat']).startswith(HELPER) else f'临时帮手：{title_of(e, e["seat"])}')
    if kind == 'seat.retire':
        return 'work', 'seat_retired', ('' if title_of(e, e['seat']).startswith(HELPER) else '临时帮手 ') + f'{title_of(e, e["seat"])}做完离开了'
    if kind == 'say' and e['text'].strip() and not events.aside(e['text']):   # its talk to itself about its program is not for the owner
        return 'work', 'say', e['text'].strip()
    if kind == 'say.cut' and e['text'].strip():
        return 'work', 'say', e['text'].strip() + (f'……（未说完：{e["why"].rstrip("。")}）' if e.get('why') else CUT)   # older records have no why
    if kind == 'tool' and e.get('canon') == 'write' and e.get('path'):
        return 'work', 'wrote', f'写了文件 {SHORT(e["path"])}' if SHORT(e['path']) else '写了一个中间文件'
    if kind == 'tool' and (calls := e.get('canon') == 'shell' and KIT_CALL.findall(' '.join(events.command_text(v) for v in (e.get('args') or {}).values()))):   # a command running the kit: what it did, never its file name
        said = [KIT.get(then if what == 'look' else what.lstrip('@'), '用了软件给的小工具') for what, then in calls]
        whom = '、'.join(called[n] for n in e.get('on') or [] if n not in YOU) or '同伴'   # whom a wait was for, as the desk had it then

        def who(then):   # by its seat, or by the title the user sees it called
            name = called[then] if then in called or isinstance(called, Named) else '同伴'
            return then if name == GONE and then in called.values() else name
        said = '，'.join(dict.fromkeys(w.format(who=whom if what == 'wait' else who(then)) for w, (what, then) in zip(said, calls)
                                       if w and not ('{who}' in w and what != 'wait' and who(then) == GONE)))   # nobody there to ask: no line
        return ('work', 'did', said) if said else None
    if kind == 'tool':
        return 'work', 'did', f'{DID.get(e.get("canon")) or DID.get(e["name"]) or "用了一个工具"} {SHORT(e.get("path") or "")}'.strip()
    if kind == 'gate' and e.get('checks'):   # every check of the user's by the name the window gives it; what it measured is on the check page
        from . import rules; held, first = [c for c in e['checks'] if c['state'] == rules.HELD], {c['why']: c for c in reversed(e['checks'])}   # noqa: E702   imported where used, as for waive; why they did not run said once, after them all; first: a reason several checks share is said once, at the first of them
        return 'work', 'checks', '检查结果：' + '；'.join(f'{c.get("title", c["name"])} {CHECKED.get(c["state"], c["state"])}' + (f'（{c["why"] or "；".join(c["problems"])}）' if c['state'] not in ('passed', rules.HELD) else '') * (not c['why'] or first[c['why']] is c)
                                                       for c in e['checks']) + \
            (f'。{rules.held_why(held)}' if held else '') + (f'。这次改了哪些文件没能完全检测到（{e["unseen"]}），只检查了检测到的部分' if e.get('unseen') else '')
    if kind == 'checks.changed':
        return 'chat', 'checks_changed', e['text']
    if kind in ('originals.moved', 'originals.held', 'film.unchecked') and e.get('text'):   # the user's originals changed while they could not be held, a film's own look that never ran: told in the chat, not only in the work
        return 'chat', 'originals', e['text']
    if kind in ('waive', 'waive.scoped'):
        return 'chat', 'waive', f'放行了一次检查「{e["check"]}」' + (f'（仅限{e["seat"]}）' if e.get('seat') else '') + (f'：{e["reason"]}' if e['reason'] else '')
    if kind == 'pushback':
        return 'work', 'pushback', f'交的东西没通过检查，被打回重做（第 {e["n"]} 次）：{e["why"]}'
    if kind == 'material.preparing':   # the first transcription on this computer: the software gets the local transcription ready by itself, in the background
        return 'work', 'preparing', f'第一次转写：软件在后台把本机转写工具（约 {e.get("mb") or 240} MB 的文件，只这一次）拿到这台电脑上，拿好自己接着转，你不用做什么'
    if kind.endswith('.downloading'):   # the first use of a tool on this computer (an animation, a voice, a downloader): the software fetches what it needs in the background
        return 'work', 'preparing', f'{e.get("lead") or "第一次做动画"}：正在后台下载{e.get("tool") or "动画工具"}（{e.get("what") or "动画生成组件"}，约 {e.get("mb") or 22} MB{e.get("took") or ""}，只这一次），下好自动继续，你不用动手。'
    if kind == 'wait':
        return 'work', 'wait', waiting([old_on(n) for n in e['on']], called)
    if kind == 'quiet':
        return 'work', 'quiet', f'已经 {e["seconds"]} 秒没有动静'
    if kind == 'turn.end' and e.get('detour'):   # a command the software held back: the AI goes another way by itself
        return 'work', 'detour', f'{e["detail"]}软件没让它这样做，它换一种做法接着干。'
    if kind == 'turn.end' and e['verdict'] != 'ok' and not e.get('by'):   # a turn a stop ended: the job's end says who stopped it, once
        return 'work', 'trouble', f'这一轮没有正常结束：{e["say"]}。{shown(e, "detail")}'
    if kind == 'condition' and e.get('live'):
        return 'work', 'note', e['text']
    if kind == 'job.end' and e['status'] != 'waiting':
        return 'work', 'end', f'{events.GROUP[e["status"]]}：{shown(e, "why")}'
    return None


def spanned(numbers):
    """{1, 2, 3, 7} as '1-3,7': the jobs a timeline cursor is through with, short however many."""
    runs = [[n for _, n in run] for _, run in groupby(enumerate(sorted(numbers)), lambda pair: pair[1] - pair[0])]
    return ','.join(f'{run[0]}-{run[-1]}' if len(run) > 1 else str(run[0]) for run in runs)


def read_cursor(after, jobs):
    """(marks, done) of a timeline cursor, or None when it is not one this software wrote: not JSON, not an object, an offset or a run of
    numbers that is not a plain whole number. Such a cursor is taken as no cursor (the first read), never as a crash. A run is cut at the
    newest job there is, so a cursor naming jobs 1 to 50000000 costs what the project has, not what the cursor says."""
    try:
        marks = json.loads(after)
        if not isinstance(marks, dict):
            return None
        runs, top, done = marks.pop('c', ''), jobs[-1] if jobs else 0, set()
        if not isinstance(runs, str):
            return None
        for run in filter(None, runs.split(',')):
            first, _, last = run.partition('-')
            first, last = int(first), int(last or first)
            if first < 0 or last < first:
                return None
            done.update(n for n in jobs if first <= n <= min(last, top))
        for key, mark in marks.items():
            if not (key == 'p' or key.isdigit()) or type(mark) is not int or mark < 0:
                return None
        return marks, done
    except ValueError:   # not JSON, or not a whole number (JSONDecodeError is one)
        return None


def timeline(folder, after=None):
    """The project as a conversation: dict(events=[...], cursor). Pass the cursor back as `after` to get only what is new.
    Each entry: id (stable), t, layer ('chat' or 'work'), kind, text, seat (who), job; messages add to, re (the question
    it answers), msg (its number), files (what the answering agent changed) and audience ('owner' when the user said or was
    told it, 'team' when agents spoke among themselves); endings add code and status.
    The cursor holds a byte offset per log still open and, as runs of numbers (c), the jobs it is through with: ended and read to the end,
    or older than the RECENT latest at a first read. So it stays short however many jobs there are, and a read opens no finished job."""
    home, out, called = home_of(folder), [], names(folder, strict=False)
    jobs = numbers(home)
    got = read_cursor(after, jobs) if after else None
    marks, done = got or ({}, set())
    done |= set(jobs[:-RECENT]) if not got else set()
    for key in ['p', *(str(n) for n in jobs if n not in done)]:
        path = home if key == 'p' else home / 'jobs' / key
        if key != 'p' and not (path / 'job.json').exists():   # being set up: read once it is
            continue
        ended = key != 'p' and events.meta(path / 'result.json').get('status') not in (None, 'waiting')   # looked at first: all its log is there
        fresh, marks[key] = events.tail(path, marks.get(key, 0))
        if ended:
            marks.pop(key)
            done.add(int(key))
        seat = events.meta(path / 'job.json').get('seat') if fresh and key != 'p' else None
        for offset, e in fresh:
            try:
                words = said(e, called)
                e['t'], e['name'] if e['kind'] == 'tool' else None, (e['to'], e['re'], e['id']) if e['kind'] == 'msg' else None   # what the item below reads
            except (KeyError, TypeError, AttributeError, IndexError):   # an event missing what its kind has: skipped, kept aside, the rest shown
                events.set_aside(path / events.NAME, offset, (json.dumps(e, ensure_ascii=False) + '\n').encode('utf-8'))
                continue
            if not words or (e.get('covers') and e['re'] != e['covers'][0]):   # an answer to several questions shows once
                continue
            words = (*words[:2], standing.shown(e) or words[2]) if e['kind'] == 'msg' else words
            item = dict(id=f'{key}:{offset}', t=e['t'], seq=e.get('seq', 0), layer=words[0], kind=words[1], text=words[2],
                        seat=seat or e.get('sender') or e.get('seat'), job=int(key) if seat else None, **({'audience': e['audience']} if e.get('audience') else {}), **({'tool': e['name']} if e['kind'] == 'tool' else {}))
            if e['kind'] == 'msg':
                item.update(to=e['to'], re=e['re'], msg=e['id'], **({'confirm': True} if (e.get('card') or {}).get('confirm') else {}), files=e.get('files') or [], delivered=e.get('delivered') or [], fixes=e.get('fixes'), cut=e.get('cut'), covers=e.get('covers') or ([e['re']] if e['re'] else []),
                            audience='owner' if 'owner' in (e['sender'], e['to']) else 'team')
            elif words[1] == 'end':
                item.update(code=events.ENDING[e['status']], status=e['status'])
            elif e['kind'].startswith('seat.'):
                item.update(member=e['seat'], title=title_of(e, e['seat']))
            elif e['kind'] == 'waive.scoped':
                item.update(scope=e['scope'])
            elif words[1] == 'checks':
                item.update(checks=e['checks'], looked=e.get('looked') or [])   # 转给界面的检查版本：哪一版
            out.append(item)
    return dict(events=sorted(out, key=lambda item: (item['t'], item['seq'])), cursor=json.dumps(dict(marks, c=spanned(done)), separators=(',', ':')))

