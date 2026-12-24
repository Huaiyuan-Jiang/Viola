"""What a working model gets from the software: a few lines of instruction and one command, `python <kit>/tool.py …`.

The command file in the workdir is only a messenger: it drops the request in a folder and waits for the answer.
The software does the work, so nothing in the workdir says where the software or its records live.
"""
import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)   # no child may open a console window of its own
PLUGINS = HERE.parents[1] / 'plugins'
MARK = re.compile(r'^〔(有同伴|一个人|能问用户|不能问用户|并行少|并行多|并行不少|新界面)〕')   # who a line of 说明.md is for, when not for everyone
SERVICES = {}  # optional desktop callables, scoped to one plugin by the host
COMPILED = {}   # a plugin's main.py: (its time and size, its code), run anew every call and compiled again only once changed (the software runs with -B: no .pyc)
SIDES = {}   # PLUGINS: (the desk_side.py found there, its time and size, the module it made): looked for again only once gone, run again only once changed
MAX_WIDTH = 2560   # widest image every supported model accepts with room to spare; plugins that make images are told it
# The launcher reads the answer and the heartbeat by the same rules as core/events.py peek and owner (it cannot import core).
LAUNCHER = '''import os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
sys.path[:] = [p for p in sys.path if os.path.abspath(p or '.') != here]   # never a module put beside this file: a json.py there read the key
try:   # the C parts of json and hashlib, used as they use them: importing json, hashlib and hmac themselves took a third of this tool's time
    from _json import encode_basestring as text, encode_basestring_ascii as ascii_text, make_scanner
    from _sha2 import sha256
    class Rules:   # what json.decoder hands its scanner
        strict, object_hook, object_pairs_hook, parse_float, parse_int, parse_constant, memo = True, None, None, float, int, float, {{}}
    item = lambda v, say: 'null' if v is None else '[' + ', '.join(map(say, v)) + ']' if isinstance(v, list) else say(v)
    dumps = lambda d: '{{' + ', '.join(ascii_text(k) + ': ' + item(v, ascii_text) for k, v in d.items()) + '}}'   # as json.dumps
    signed = lambda vs: '[' + ', '.join(item(v, text) for v in vs) + ']'   # as json.dumps(vs, ensure_ascii=False)
    loads = lambda s, scan=make_scanner(Rules()): scan(s, 0)[0]   # nothing in the file: StopIteration
    def mac(key, msg):   # as hmac.new(key, msg, hashlib.sha256).hexdigest()
        key = (sha256(key).digest() if len(key) > 64 else key).ljust(64, b'\\0')
        return sha256(bytes(b ^ 0x5c for b in key) + sha256(bytes(b ^ 0x36 for b in key) + msg).digest()).hexdigest()
except ImportError:
    import hashlib, hmac, json
    dumps, loads, signed = json.dumps, json.loads, lambda vs: json.dumps(vs, ensure_ascii=False)
    mac = lambda key, msg: hmac.new(key, msg, hashlib.sha256).hexdigest()
box = os.path.join(here, {box!r})
nonce = os.urandom(16).hex()
name = os.path.join(box, nonce)
key = os.environ.get('CREATOR_KIT_TOKEN') or os.environ.get('CREATOR_KIT_PASS', '')   # who sent it (a second name for it, as one harness's shell drops every name with KEY or TOKEN in it)
said = dict(seat={seat!r}, argv=sys.argv[1:], cwd=os.getcwd(), job=os.environ.get('CREATOR_JOB', ''))   # and the job it was sent from
said['mac'] = mac(key.encode('utf-8'), signed([nonce, said['seat'], said['argv'], said['cwd'], said['job'], None]).encode('utf-8'))   # the key itself is never written down
with open(name + '.tmp', 'w', encoding='utf-8') as f:
    f.write(dumps(said))
os.replace(name + '.tmp', name + '.q')
pause = 0.002
began = looked = since = time.time()   # since: the heartbeat seen old, by this tool awake, from then on
while True:   # what is not there yet, or not whole, is waited for, never an error
    try:
        with open(name + '.a', encoding='utf-8') as f:
            answer = loads(f.read())
        break
    except (ValueError, OSError, StopIteration):
        pass
    try:
        beat = os.path.join(box, 'alive')
        now, old = time.time(), time.time() - os.path.getmtime(beat) > 30
        since, looked = since if old and now - looked < 5 else now, now   # it slept itself (a closed lid): the desk gets 5 s to beat again
        gone = old and now - since > 5 or not os.path.getsize(beat)
    except OSError:
        gone = True
    if gone:   # as project.hand does: a request no desk took is withdrawn, so no later desk does it
        try:
            os.remove(name + '.q')
        except PermissionError:   # being read this instant: look again
            continue
        except FileNotFoundError:   # taken: answered before the heartbeat went, unless that desk was killed meanwhile
            try:
                with open(name + '.a', encoding='utf-8') as f:
                    answer = loads(f.read())
                break
            except (ValueError, OSError, StopIteration):
                sys.exit('软件在办这件事时停了，不知道办成没有。照常把活做完，在回报里说明这一点。')
        sys.exit('软件没有在运行，这个小工具现在用不了。照常把活做完，在回报里说明这一点。')
    time.sleep(pause)   # looks every 2 ms for the first 0.3 s (the desk usually answers within a few hundredths of a second), calmer the longer it takes
    pause = pause if time.time() - began < 0.3 else min(0.1, pause * 1.6)
os.remove(name + '.a')
sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
print(answer['text'])
sys.exit(answer['code'])
'''


class Bad(Exception):
    """Something the model can fix; the text is for the model."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'命令写得不对：{message}')


def plugins(enabled, has=(), brief=False):
    """{name: spec} for the enabled plugin folders that exist, those whose plugin.json says "always" whatever a project's own list says (lists written out
    before such a plugin came carry no name of it), and but for the `brief` those saying "on_call" (run when called, not listed); none whose for_bases_without names what `has`."""
    found = {}
    for name in [*enabled, *(p.name for p in (sorted(PLUGINS.iterdir()) if PLUGINS.is_dir() else []) if p.name not in enabled)]:
        if name in ('ask', 'tell', 'answer', 'wait', 'check', 'frame', 'later', 'cancel', 'spawn', 'retire', 'propose'):
            continue
        try:
            spec = json.loads((PLUGINS / name / 'plugin.json').read_text(encoding='utf-8'))
            if isinstance(spec, dict) and all(isinstance(spec.get(k), str) and spec[k] for k in ('name', 'line', 'usage')) and (name in enabled or spec.get('always') is True or spec.get('on_call') is True and not brief):
                found[name] = spec
        except (OSError, ValueError):
            continue
    return {name: spec for name, spec in found.items() if spec.get('name') == name and spec.get('for_bases_without') not in has}


def shelved(argv=None, text=None, work='.'):
    """What 先收起.json lists is not offered to members yet; the user's own commands and clicks keep it, an emptied list brings all back. With `argv`:
    whether the command (after `later`, with or without @; and each row of a cut --rows .json list, read from the project as cut reads it) asks for one.
    With `text`: the text with the software's own sentences offering one taken out."""
    try:
        shelf = [e for e in json.loads((HERE / '先收起.json').read_text(encoding='utf-8-sig').strip() or '[]') if isinstance(e, dict)]
    except (OSError, ValueError):   # no list, or one that cannot be read: nothing is put away
        shelf = []
    if text is not None:
        for rule, to in (pair for e in shelf for pair in e.get('scrub', [])):
            text = re.sub(rule, to, text, flags=re.M)
        return text
    words = [str(a) for a in argv or []][[str(a) for a in argv or []][:1] == ['later']:]
    commands = [[words[0].lstrip('@').lower(), *words[1:]]] if shelf and words else []
    commands += side('rows', commands[0], words, work, other=[]) if commands else []
    return any(asks(rule, c) for c in commands for e in shelf for rule in e.get('deny', []) if isinstance(rule, dict))


def asks(rule, words):
    """Whether a command does what a deny rule names; each key the rule has must hold: "cmd" the plugin, "sub" its subcommand, "opt" an option written,
    "arg"/"is" the n-th plain word once options and their values are left out ("flags": options taking no value), "field" a property set to anything but off."""
    sub, rest = (words := [*filter('--'.__ne__, words), ''])[1].lower(), words[2:-1]   # a bare -- only ends the options
    plain = [w for i, w in enumerate(rest) if not w.startswith('--') and not (i and rest[i - 1].startswith('--') and '=' not in rest[i - 1] and rest[i - 1].lower() not in rule.get('flags', ()))]
    return (words[0] == rule.get('cmd') and sub in rule.get('sub', [sub]) and ('opt' not in rule or any(w.lower().partition('=')[0] in rule['opt'] for w in rest))
            and ('arg' not in rule or len(plain) > rule['arg'] and plain[rule['arg']].lower() in rule['is'])
            and ('field' not in rule or any(name in rule['field'] and value not in (False, None, 0) and not (isinstance(value, str) and value.strip().lower() in ('', '0', 'false', 'none', 'off', 'null'))
                                            for name, value in side('settings', rest, other=[]))))


def loaded(name, file='main.py', kept='plugin'):
    """A plugin's file as a module of its own, run anew: its code is compiled again only once the file changed."""
    spec = importlib.util.spec_from_file_location(f'creator_{kept}_{name}', PLUGINS / name / file, submodule_search_locations=[str(PLUGINS / name)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    info = Path(spec.origin).stat()
    if COMPILED.get(spec.origin, (None,))[0] != (info.st_mtime_ns, info.st_size):
        COMPILED[spec.origin] = (info.st_mtime_ns, info.st_size), spec.loader.get_code(spec.name)
    exec(COMPILED[spec.origin][1], module.__dict__)   # as spec.loader.exec_module does
    return module


def run_plugin(name, args, ctx):
    return loaded(name).run(args, dict(ctx, **SERVICES[name]) if name in SERVICES else ctx)


def side(ask, *given, other=None, failed=None, **more):
    """What only film work needs of a job's own flow: the function `ask` of the desk_side.py a plugin keeps, found by its file name (core names no
    plugin). `other` when no plugin here keeps one; `failed`, or `other`, when it goes wrong or a plugin that says it keeps one (plugin.json:
    desk_side) has lost it: a plugin's fault never stops a job. The file keeps nothing from one call to the next, so it is not run anew for each."""
    bad = other if failed is None else failed
    try:
        kept = SIDES.get(PLUGINS)
        file = kept[0] if kept and kept[0].is_file() else min(PLUGINS.glob('*/desk_side.py'), default=None)   # the first by its folder's name
        if not file:
            return bad if failed is not None and any(spec.get('desk_side') for spec in plugins(()).values()) else other
        stamp = (info := file.stat()).st_mtime_ns, info.st_size
        if not kept or kept[:2] != (file, stamp):
            SIDES[PLUGINS] = kept = file, stamp, loaded(file.parent.name, file.name, 'side')
        return getattr(kept[2], ask)(*given, **more)
    except (Exception, SystemExit):   # one that asks the program to end, too: it would end only this thread, and the job would wait for ever
        return bad


TEMP = '。它是临时帮手，不是项目里的成员：叫它来的那位用完就 retire 它'   # sent again after condensing: without it a helper could be taken for one of the team and kept


PARALLEL = dict(low=(1, 1), normal=(3, 2), high=(6, 3))   # 并行三档 (the user's setting): temporary helpers at once in a project, and helpers of a harness billed by its account's plan


def parallel_now(parallel):
    """Said to Viola whose session began under another 并行档, the user having changed it since: its line of 说明.md and the numbers."""
    mark = {'low': '〔并行少〕', 'high': '〔并行多〕'}.get(parallel)
    line = next((x[len(mark):].lstrip('- ') for x in (HERE / '说明.md').read_text(encoding='utf-8').splitlines() if mark and x.startswith(mark)), '照平常的做法派活。')
    most, plan = PARALLEL.get(parallel, PARALLEL['normal'])
    return f'用户刚改了帮手的档位，从这件活起照新的来：{line}临时帮手最多同时 {most} 位，按账号套餐算额度的帮手同时最多 {plan} 位。'


def ui_now(ui):
    """Said to Viola whose session began under the other of the window's two faces, the user having switched since (the new face's
    ways to do a new job are for it alone; the classic face's Viola works as it always has)."""
    lines = [x[len('〔新界面〕'):].lstrip('- ') for x in (HERE / '说明.md').read_text(encoding='utf-8').splitlines() if x.startswith('〔新界面〕')]
    if ui == 'lite':
        return '用户刚换到了新界面，从这件活起照这几条来：' + ''.join(lines)
    return '用户刚换回了完整界面，从这件活起，前面说的「用户当面交代新活先摆几种做法让他点」不再算：照平常的做法，只有几种明显不同的做法要用户挑时才问。'


def persona(part='人设卡'):
    """小薇's own words from 小薇.md: the whole card (人设卡) for the seat that leads, its one line for the sticky card (一句话版), and what a
    member is told of the team it works in (成员版). Written apart from 说明.md, which keeps the ways of working."""
    text = (HERE / '小薇.md').read_text(encoding='utf-8')
    return dict(re.findall(r'^## (\S+)\n(.*?)(?=^## |\Z)', text, re.M | re.S)).get(part, '').strip()


def persona_mark(part='人设卡'):
    """Which card a session was told: one told an older card, or none (a session begun before there was one), gets this one with its next job."""
    return hashlib.sha256(persona(part).encode('utf-8')).hexdigest()[:16]


OLD_ABOUT = '，保证画面一直有变化'   # what the role 分镜与美术 said of itself until 2026-12-24: members moved pictures about for it. A project keeps the words it was given


def about_now(text):
    """A seat's own part as it reads now: the words that role came with, letter for letter, without that; any the user wrote or changed as they are."""
    return text.replace(OLD_ABOUT, '') if text == f'把口播稿拆成分镜表，找或做每个镜头要用的画面，统一画风和色调{OLD_ABOUT}。生成图片前先问用户。' else text


def brief(kit, mates, owner, enabled, viola=True, title=None, about=None, has=(), project=None, parallel='normal', ui='classic'):
    """What a model is told when its session starts, from the sections of 说明.md: what this software is, its own part in the project,
    who else is here, its tools, what to do when stuck. Only what this seat can use. `mates` is {seat: its settings}. `project`: what the user calls it."""
    about, mates = about_now(about), {seat: dict(info, about=about_now(info.get('about'))) for seat, info in mates.items()}
    text = (HERE / '说明.md').read_text(encoding='utf-8')
    part = {name: body.strip() for name, body in re.findall(r'^## (\S+)\n(.*?)(?=^## |\Z)', text, re.M | re.S)}

    holds = {'有同伴': bool(mates), '一个人': not mates, '能问用户': bool(owner), '不能问用户': not owner, '并行少': parallel == 'low', '并行多': parallel == 'high', '并行不少': parallel != 'low', '新界面': bool(owner) and ui == 'lite'}
    most, plan = PARALLEL.get(parallel, PARALLEL['normal'])

    def for_this_seat(name):   # a line marked for some seats only (see the top of 说明.md) goes to those, without its mark
        marked = [(MARK.match(line), line) for line in part[name].splitlines()]
        return shelved(text='\n'.join(line[m.end():] if m else line for m, line in marked if not m or holds[m[1]]))   # before any user's words go in

    def listed(name, info):   # one teammate: the name to type, what it is called, what it is good at, whether it can read images
        called = info.get('title') or ('小薇' if name == 'viola' else '')
        return f'- `{name}`' + (f'，叫「{called}」' if called else '') + (f'。{info["about"]}' if info.get('about') else '') + ('。它读不了图' if info.get('blind') else '') + ('。能听音看片' if info.get('hears') else '。不能直接听音看片' if 'hears' in info else '') + (TEMP if info.get('temp') else '')

    role = for_this_seat('Viola' if viola else '成员')
    role = role if viola else '\n'.join(p for p in (persona('成员版'), role) if p)   # a member knows whose team it is in, and that it is not 小薇 itself
    role = role.replace('{title}', f'，在这里叫「{title}」' if title else '').replace('{about}', f'项目里这样介绍你：{about}。' if about else '')
    tools = [for_this_seat('工具')] + [line for spec in plugins(enabled, has, brief=True).values() if (line := plugin_line(spec))]
    parts = [for_this_seat('软件')] + ([persona()] if viola else []) + [role]   # who it is, right after what the software is: the pointer to 说明.md stays near the top (test_keep); system words carry it too (base.persona)
    if mates:
        parts.append(for_this_seat('同伴').replace('{mates}', '\n'.join(listed(name, info) for name, info in mates.items())))
    if owner:
        parts.append(for_this_seat('问用户'))
    return '\n\n'.join(parts + ['\n'.join(tools), for_this_seat('卡住'), for_this_seat('回话')]).replace('{kit}', kit).replace('{project}', project or '项目名').replace(
        '{temp_most}', str(most)).replace('{plan_most}', str(plan)).replace('{plan_over}', str(plan + 1))


def plugin_line(spec):
    hint = spec.get('workflow_hint')
    tail = ' ' + ' '.join(hint.split()) if isinstance(hint, str) and hint.strip() else ''
    return shelved(text=f'- {spec["line"].rstrip("。")}：`{spec["usage"]}`{tail}')


WORDS = {'ask': {'--deliver': '*', '--shown': 1, '--bg': 0, '--choice': 1, '--confirm': 0}, 'tell': {'--fixes': 1, '--shown': 1}, 'answer': {}}   # commands that carry words, their options


def words_first(argv):
    """ask, tell and answer carry words: what is not one of their options is words, a 「-3秒处剪掉」 or 「--别加字幕了」 too (argparse took
    them for options and turned the user's message down in English). The options are kept as given, the rest put after `--`."""
    spec = WORDS.get(argv[0]) if argv else None
    if spec is None:
        return argv
    opts, rest, i = [], [], 1
    while i < len(argv):
        token, i = argv[i], i + 1
        if token.split('=', 1)[0] not in spec:
            rest.append(token)
            continue
        opts.append(token)
        if '=' in token:
            continue
        if spec[token] == 1 and i < len(argv):
            opts, i = opts + [argv[i]], i + 1
        while spec[token] == '*' and i < len(argv) and argv[i].split('=', 1)[0] not in spec and len(rest) >= 2:   # files after the words only
            opts, i = opts + [argv[i]], i + 1
    return [argv[0], *opts, '--', *rest]


def parse(argv, enabled=()):
    """(action, arguments) for one kit command line."""
    argv = words_first(list(argv))
    p = Parser(prog='tool.py', add_help=False)
    sub = p.add_subparsers(dest='action', parser_class=lambda **kw: Parser(add_help=False, **kw))
    for name in ('check', 'wait'):
        sub.add_parser(name)
    for name, option in (('ask', dict(nargs='*', default=[], action='extend')), ('tell', dict(type=int))):
        a = sub.add_parser(name)
        a.add_argument('name')
        a.add_argument('text')
        a.add_argument('--deliver' if name == 'ask' else '--fixes', **option)   # files asked back from a teammate; which earlier words this corrects
        a.add_argument('--shown', default='')   # the user's only (the window's buttons): what the conversation shows instead of the whole text
        if name == 'ask':
            a.add_argument('--bg', action='store_true')   # back at once with its number, not waiting for the answer
            a.add_argument('--confirm', action='store_true')   # with --choice: a confirmation to pick among these buttons (delete or keep), not a way to cut: no 「我推荐」, the first one is the safe default
            a.add_argument('--choice', action='append', default=[])   # to the user only: one way to do it per --choice,「叫法：一句说明」, shown as buttons
    sub.add_parser('later').add_argument('command', nargs=argparse.REMAINDER)
    sub.add_parser('cancel').add_argument('name')
    r = sub.add_parser('answer')
    r.add_argument('id', type=int)
    r.add_argument('text')
    sp = sub.add_parser('spawn')
    sp.add_argument('name')
    sp.add_argument('about', nargs='?', default='')
    sp.add_argument('--title', default='')
    sp.add_argument('--trade', default=None)
    sp.add_argument('--base', default=None)
    sp.add_argument('--model', default=None)
    sp.add_argument('--hears', action='store_true')
    sub.add_parser('retire').add_argument('name')
    sub.add_parser('propose').add_argument('text')
    if argv[:2] == ['check', '--reply'] and isinstance(enabled, dict) and (handler := next((n for n, spec in enabled.items() if spec.get('reply_check')), None)):
        return handler, argv[1:]
    if argv and argv[0] in enabled:
        return argv[0], argv[1:]
    if not argv or argv[0] not in sub.choices:
        off = argv and re.fullmatch(r'[a-z][a-z0-9_-]*', argv[0]) and (PLUGINS / argv[0] / 'plugin.json').is_file()   # the software has it, this project has it off
        raise Bad((f'这个项目没开 {argv[0]}，这条命令在这里用不了。换别的办法做这一步；做不成就在回报里说明缺的是 {argv[0]}。' if off else '')
                  + '可以用的命令：' + '、'.join(list(sub.choices) + list(enabled)) + '。例如 python tool.py check')
    args = p.parse_args(argv)
    return args.action, args


def later_names(enabled):
    """What `later` can take besides a command line: the enabled plugins that have a waiter of their own, as @name, or a sentence saying none."""
    names = [f'@{n}' for n, spec in plugins(enabled).items() if spec.get('later')]
    return ('能交给 later 的插件：' + '、'.join(names) + '（后面接它自己的子命令，比如 later @cut export 集名）') if names else '这个项目里没有能交给 later 的插件'


def handle(argv, enabled, work):
    """`later @<plugin> …`: the plugin's own waiter (its plugin.json "later"), so no path of this machine goes into what a model is told.
    Any other command is left as it is."""
    bare = argv and not argv[0].startswith('@') and (plugins(enabled).get(argv[0]) or {}).get('later')   # PowerShell takes @cut for a
    if not argv or not argv[0].startswith('@') and not bare:   # variable and hands on `cut` alone: an enabled plugin's name is that plugin
        return argv
    name = argv[0][1:] if argv[0].startswith('@') else argv[0]
    spec = plugins(enabled).get(name) or {}
    waiter = PLUGINS / name / str(spec.get('later') or '')
    if not spec.get('later') or Path(spec['later']).name != spec['later'] or not waiter.is_file():
        raise Bad(f'没有叫 {argv[0]} 的后台命令。{later_names(enabled)}；也可以直接写一条要等的命令行。')   # 试过 @material 的成员不知道哪些能交，这里列出来
    return [sys.executable, '-B', str(waiter), str(work), *argv[1:]]


def background(argv, cwd, env=None):
    """Start a command its agent wants to wait for without spending a turn: (process, where its output goes)."""
    try:
        return subprocess.Popen([shutil.which(argv[0]) or argv[0], *argv[1:]], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=(log := tempfile.TemporaryFile()), stderr=subprocess.STDOUT, creationflags=HIDE), log
    except OSError as error:
        raise Bad(f'这条命令起不来：{error}。程序名和每个参数分开写，不要给整条命令加引号。')
