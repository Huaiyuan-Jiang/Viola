"""The dsh harness in headless mode: `dsh --profile headless --json -`, resumed with --session-id.

A model is named "provider/model" as dsh lists them, optionally "provider/model@high" to set the thinking level. The
choice goes in through a patch file because the headless profile has no model flag. Most of what the software needs to
know in advance comes from `dsh --dump-config`, which composes the profile without starting a model.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .base import HIDE, LOGIN, NOT_TAKEN, Base, Stop, allowed, command, launch_env, plainly, strays, unlisted, which

# The harness's own ways to start other models, go online or load skills. Left on, a stuck model used them to call five
# other models behind the software's back; models reach each other through the kit instead.
OFF = ('tool-subagent', 'tool-subagent-fork', 'tool-subagent-control', 'tool-subagent-list-agents', 'tool-workflow', 'tool-web', 'tool-skill', 'tool-agent-team')
ONE_ONLY = ('tool-subagent-list-agents', 'tool-agent-team')   # each in only one of the reviewed versions: off where it is, not missed where it is not
# Every other entry of the headless profile that puts tools in front of the model, read through on REVIEWED.
KEPT = ('tool-working-directory', 'tool-bash', 'tool-pwsh', 'tool-jobs', 'tool-fs', 'tool-fs-search', 'tool-todo', 'tool-goal', 'plan-mode',
        'mcp-resources', 'subagent', 'tools', 'tool-result-pruner', 'repeat-tool-reminder', 'tool-executor-native')   # the last three 0.2.2's: trimming, a loop nudge, the plain caller
REVIEWED = ('0.2.1-rc.2', '0.2.2-rc.5')   # its events are the same in both (0.2.2 adds a final line after turn_end)
WINDOWS = sys.platform == 'win32'
QUOTA_WORDS = re.compile(r'quota|usage limit|usage exceeds|credits|balance|额度|用量上限|使用上限|限额|余额|资源包|"code"\s*:\s*"?1308\b', re.I)
RESET = re.compile(r'reset at (\d{4}-\d\d-\d\d[ T]\d\d:\d\d(?::\d\d)?)(?:\s*(?:UTC)?\s*([+-])(\d{1,2}):?(\d\d)?)?', re.I)
RESET_ZH = re.compile(r'将在\s*(\d{4}-\d\d-\d\d[ T]\d\d:\d\d(?::\d\d)?)\s*重置')   # a Chinese vendor's own words: its clock is Beijing time
CODES = dict(NO_ADAPTER='这条线路在 dsh 无界面配置里没有定义', UNKNOWN_MODEL='线路里没有这个模型', INVALID_CONFIG='dsh 的配置有错',
             UNSUPPORTED_REASONING_EFFORT='这个模型不支持所选的思考档', AUTH='密钥或权限不对', TRANSPORT='网络连接出错', SERVER='对方服务器出错',
             TIMEOUT='对方很久没有输出', INVALID_REQUEST='请求被对方拒绝', PI_AI_ERROR='模型接口报错')
BEFORE = dict(NO_ADAPTER=CODES['NO_ADAPTER'], UNKNOWN_MODEL=CODES['UNKNOWN_MODEL'], INVALID_CONFIG=CODES['INVALID_CONFIG'], UNSUPPORTED_REASONING_EFFORT=CODES['UNSUPPORTED_REASONING_EFFORT'],
              CONTEXT_WINDOW_EXCEEDED='这段对话太长，超过了这个模型一次能读的量')   # dsh's own no, or one it knows by name; its other codes it goes by digits and words for (0.2.1), so those are read here


def spec(model):
    """"provider/model[@effort]" -> (provider, model, effort); the model id may itself contain slashes."""
    head, _, effort = model.partition('@')
    provider, _, name = head.partition('/')
    return provider, name, effort


def disabled(value):
    """`true`, or a test on the platform (the only kind the tool entries use); any other expression counts as enabled."""
    test = re.search(r"process\.platform (===|!==) 'win32'", value)
    return WINDOWS == (test.group(1) == '===') if test else value.strip() == 'true'


def entries(dump):
    """The composed profile as {entry id: (package name, disabled)}."""
    out = {}
    for block in re.split(r'^(?=- id: )', dump, flags=re.M)[1:]:
        name, off = re.search(r"^  name: '?([^'\n]+)", block, re.M), re.search(r'^  disabled: (.*)$', block, re.M)
        out[re.match(r'- id: (\S+)', block).group(1)] = (name.group(1) if name else '', bool(off) and disabled(off.group(1)))
    return out


def persona_prefix(dump):
    """The words dsh's own system prompt opens with (its system-prompt entry's personaPrefix) as the dump prints them, plain, quoted or a | or |- block. None when
    the profile has none or writes it some other way: nothing of its prompt is touched then, and the card is at the front of the opening all the same."""
    m = re.search(r'^- id: system-prompt\n(?:  .*\n)*?    personaPrefix: ?(.*)\n((?:(?:      .*)?(?:\n|$))*)', dump, re.M)
    if not m:
        return None
    head = m[1].strip()
    if head in ('|', '|-'):   # its lines, blank ones inside included, up to the first one indented less
        return '\n'.join(line[6:] for line in m[2].splitlines()).rstrip('\n') + '\n' * (head == '|')
    if head.startswith(('|', '>')) or head[:1] in '"\'' and (len(head) < 2 or head[-1] != head[0]) or m[2].strip():   # m[2]: it goes on below
        return None
    if head.startswith('"'):
        try:
            return json.loads(head)
        except ValueError:
            return None
    return head[1:-1].replace("''", "'") if head.startswith("'") else head


def providers(dump):
    """The `llm-pi-ai` entry's providers as {name: its lines exactly as the dump prints them}."""
    out, inside, live, name = {}, False, False, None
    for line in dump.splitlines():
        if line.startswith('- id: '):
            inside, live, name = line[6:].strip() == 'llm-pi-ai', False, None
        elif inside and line.strip() == 'providers:' and line.startswith('    '):
            live = True
        elif inside and live and line.startswith('      '):
            if not line.startswith('       '):
                name = line.strip().rstrip(':')
                out[name] = []
            out[name].append(line)
        elif inside and line.strip() and not line.startswith('#'):
            live = False
    return out


def declared_input(lines, model):
    """What a provider block says a model accepts: a list, or None when the model is not listed or says nothing."""
    start = next((i for i, ln in enumerate(lines) if re.fullmatch(r'\s*- id: [\'"]?%s[\'"]?' % re.escape(model), ln)), None)
    if start is None:
        return None
    indent = len(lines[start]) - len(lines[start].lstrip())
    item = lines[start:next((i for i in range(start + 1, len(lines)) if len(lines[i]) - len(lines[i].lstrip()) <= indent), len(lines))]
    text = '\n'.join(item)
    inline = re.search(r'^\s+input: \[(.*)\]', text, re.M)
    if inline:
        return [word.strip() for word in inline.group(1).split(',')]
    block = re.search(r'^\s+input:\n((?:\s+- .*\n?)+)', text + '\n', re.M)
    return re.findall(r'- (\S+)', block.group(1)) if block else []


def reset_time(message, epoch=False):
    """The moment a limit lifts, as the vendor wrote it, in Beijing time (original noted when converted); '' when not stated.
    epoch: that moment as seconds since 1970 instead, None when the words give no time zone or no time."""
    zh, found = RESET_ZH.search(message), RESET.search(message)
    if zh:
        beijing = datetime.fromisoformat(zh.group(1).replace(' ', 'T'))
        return beijing.replace(tzinfo=timezone(timedelta(hours=8))).timestamp() if epoch else f'{beijing:%Y-%m-%d %H:%M} 北京时间'
    if not found:
        return None if epoch else ''
    when, sign, hours, minutes = found.groups()
    when = datetime.fromisoformat(when.replace(' ', 'T'))
    if sign is None:
        return None if epoch else f'{when:%Y-%m-%d %H:%M}（原话没写时区）'
    offset = (int(hours) * 60 + int(minutes or 0)) * (1 if sign == '+' else -1)
    if epoch:
        return when.replace(tzinfo=timezone(timedelta(minutes=offset))).timestamp()
    beijing = when + timedelta(minutes=480 - offset)
    return f'{beijing:%Y-%m-%d %H:%M} 北京时间' + ('' if offset == 480 else f'（原话 {found.group(0)[9:]}）')


def explain(error):
    """A failed turn's error -> (verdict, sentence), by the code dsh gives and the vendor's words, never by digits like 429 (request ids have them too)."""
    code, message = error.get('code'), str(error.get('message') or '')
    said = f'原话：{message[:400]}'
    if code == 'QUOTA':
        return 'quota', f'账户余额用完了，要充值才能继续，没有自动恢复的时间。{said}'
    if code in (None, 'RATE_LIMIT') and QUOTA_WORDS.search(message):   # the when goes along as a number too, for the job's own record
        when = reset_time(message)
        return 'quota', (f'额度用完了，重置时间 {when}。' if when else '额度用完了，原话里没有给重置时间。') + said, reset_time(message, epoch=True)
    if code == 'RATE_LIMIT':
        return 'channel', f'只是请求太密被限了频，不是额度用完，等一会儿再试。{said}'
    return 'channel', f'{CODES.get(code, "AI 服务报错")}（{code}）。{said}'


# As on a key's line (tools/key_routes.py once_more, the same words and rule; one day one). SAID: what makes a user's own deepseek line theirs.
ONCE_WITHOUT = '刚才那句话 AI 服务没有正常回复，软件已改成不请它先思考，自动重发了一遍。话没有丢，不用你操作。'
AFRESH = 'AI 服务可能不收这个对话里以前的思考内容。软件试过不请它先思考再发一次，还是不行，要换一个新对话才能接着做。（stream broken）'   # 英文两个词要留着，放在最后
CAUSE = re.compile(r'\b(?:401|402|429)\b|RATE_LIMIT|unauthori|未登录|api.?key|密钥|令牌|rate.?limit|too many requests|限流|频繁|quota|usage.?(?:limit|cap|exceed)|资源包|限额|balance|credits'
                   r'|余额|额度|欠费|充值|\bnetwork\b|网络|unable to connect|connection|socket|fetch failed|ECONN|ENOTFOUND|timed? ?out', re.I)
NAMED = re.compile(r'(?<!-)(?:thinking|reasoning)|budget.?tokens|思考|推理(?:强度|档|参数|模式|内容)', re.I)
ABOUT = re.compile(NAMED.pattern + '|without finish_reason', re.I)
AS_WORDS = '        compat:\n          requiresThinkingAsText: true\n          requiresReasoningContentOnAssistantMessages: false'   # on a line of theirs with no compat (SAID)
RELAY = re.compile(r"""baseURL:(?! *['"]?https://api\.deepseek\.com(?:/v1)?/?['"]? *$)""", re.I | re.M)
SAID = re.compile(r"""reasoning|thinking|compat|\bapi:(?! *['"]?openai-completions\b)""", re.I)


class Dsh(Base):
    name, title, fix = 'dsh', 'dsh', '装好 dsh 并登录一次'
    stdin_prompt = mcp = True
    own = ('~/.dsh', '~/.agents')
    canon = dict(read='read', read_image='read_image', write='write', edit='write', pwsh='shell', bash='shell')
    blind_sign = 'does not declare image input'
    delegates = ('subagent', 'subagent_fork', 'workflow', 'send_message')
    effort_how = 'flag'   # reasoningEffort in the model's patch
    # In dsh 0.2.1 DeepSeek's line takes these, not low. Another vendor's are not known: none is given or named, since dsh starts no turn on one its line does not take.
    EFFORTS = {'deepseek': ('high', 'max')}
    bare, shy, did, plain = False, 0, False, False   # bare: asked as 0.1.19 asked it; shy: over after work or for a reason nobody can tell, so the desk's own going on asks for no thinking; did, plain: as in key_routes

    def __init__(self):
        self.record, self.cache, self.t = None, {}, self.fresh()

    def efforts(self, model):
        return list(self.EFFORTS.get(spec(model)[0], ()))

    def effort_for(self, model):
        """A level written in the model's name (provider/model@high), else the seat's; an "off" an older version kept too, on the DeepSeek line that took it, never on a key."""
        if given := spec(model)[2]:
            return given
        if self.effort == 'off' and self.name == 'dsh' and spec(model)[0] in self.EFFORTS:
            return 'off'
        return super().effort_for(model)

    def effort_default(self, model):
        """High on DeepSeek's line, whatever its address, where the user said nothing of thinking (SAID): told no level, dsh writes it off (0.2.1). For the two models it lists alone."""
        text = '' if self.bare or spec(model)[:2] not in (('deepseek', 'deepseek-v4-pro'), ('deepseek', 'deepseek-flash')) or os.environ.get('CREATOR_DSH_ROUTES') else self.dump()[0]
        line, kept = providers(text).get('deepseek'), re.search(r'^- id: agent-default-model\n(?:  .*\n)*?    reasoningEffort:', text, re.M)
        return 'high' if line and not kept and not SAID.search('\n'.join(line)) else None

    def thinking_by(self, model):   # what a relay makes of the level it is asked for is not known here
        line = providers(self.dump()[0]).get(spec(model)[0]) or ()
        return 'asked' if RELAY.search('\n'.join(line)) and self.effort_for(model) else super().thinking_by(model)

    def turn(self, prompt, session, model, work, emit, limit_s, *rest, **kw):
        """One turn. Where the high above was named and it was over before any work: at once the same words without, then with the old thinking as plain words.
        Never where the line only broke off (lost): they may have been taken, and nothing is said, or paid for, twice. `unthinking` tells the desk what got it through, `named` whether the thinking was said to be why."""
        run = super().turn
        if self.name != 'dsh':   # a key's line has its own (tools/key_routes.py)
            return run(prompt, session, model, work, emit, limit_s, *rest, **kw)

        def ask(bare, limit, plain, quiet=False):
            self.bare, self.plain = bare, plain
            bare and not quiet and (not plain or shy > 1 or self.known) and emit('condition', text=ONCE_WITHOUT, live=True)
            try:
                result = run(prompt, session, model, work, emit, limit, *rest, **kw)
            finally:
                self.bare = self.plain = False
            error = (self.t['ended'] or {}).get('error') or self.t['error'] or ''
            wrong = f"{error.get('code')} {error.get('message')}" if isinstance(error, dict) else str(error)
            failed = result['verdict'] in ('channel', 'cut', 'empty', *['quota'] * bool(ABOUT.search(wrong))) and not CAUSE.search(wrong)
            lost = result.get('delivery') == 'unknown'   # as good as worked: it may have been
            worked = bool(lost or self.t['said'] or self.t['acted'] or self.t['steps'] > 1 or self.t['steps'] and self.t['ended'] is None)
            self.did |= worked
            if failed and (result.get('cause') if result['verdict'] == 'channel' else not worked) and not re.search(r'\b5\d\d\b', wrong) and (not bare or ABOUT.search(wrong)):
                self.blamed = max(self.blamed, 1 + bool(result['verdict'] in ('channel', 'quota') and NAMED.search(wrong)))
            if bare and self.blamed and result['verdict'] == 'ok':
                result.update(unthinking=1 + plain, named=self.blamed > 1)
                self.known = True
            return result, failed, worked, wrong
        shy = self.shy
        (first, failed, worked, wrong), stop = ask(bool(shy), limit_s, shy > 1, self.known), kw.get('stop')
        if not failed or spec(model)[2] or self.effort in ('off', *self.efforts(model)) or not self.effort_default(model) or stop and stop():   # or no high was named here
            return first
        known = not wrong or ABOUT.search(wrong) or re.search('（AUTH）|forbidden', first['detail'], re.I)   # the last two: where the desk would not go on by itself
        if worked or not known and shy < 2 and first['verdict'] == 'channel':   # nothing more is sent here: the desk's own going on asks without
            self.shy = shy + 1
            return first
        out, spent, self.shy = first, first.get('worked') or 0, max(shy, 1)
        for plain in (*[False] * (not shy), *[True] * bool(session and shy < 2)):
            if failed and not worked and (not plain or ABOUT.search(wrong)):
                again, failed, worked, wrong = ask(True, limit_s - spent, plain)
                spent, self.shy = spent + (again.get('worked') or 0), 1 + plain
                out = dict(first if failed and not worked else again, session=again.get('session'), worked=spent)
        if failed and not self.did and session and not re.search(r'\b5\d\d\b', wrong):   # an old conversation may hold thinking its vendor does not take
            out = dict(out, session=None, detail=f"{out.get('detail') or ''} {AFRESH}")
        return out

    def line_of(self, model):   # its address alone, as a digest: a line of the user's own may hold a key
        return hashlib.sha256('\n'.join(ln.strip() for ln in providers(self.dump()[0]).get(spec(model)[0]) or () if ln.strip().startswith('baseURL:')).encode()).hexdigest()[:16]

    def told_why(self):
        """An error dsh itself gives for the turn, or for not starting it. Not one that says the line broke off, nor a turn somebody interrupted."""
        ended = self.t['ended']
        if ended is None:   # it said no before any step: a conversation it does not have, settings it cannot read
            return NOT_TAKEN if self.t['error'] and not self.t['steps'] else ''
        error = ended.get('error') if ended.get('kind') == 'error' else None
        said = str((error.get('message') if isinstance(error, dict) else error) or '')
        # an answer that came, and closed with nothing in it and no reason given: how a relay that cannot take the thinking ends it
        return BEFORE.get(error.get('code') if isinstance(error, dict) else None) or (NOT_TAKEN if 'without finish_reason' in said else plainly(said, ABOUT))

    @staticmethod
    def fresh():
        return dict(lines=0, steps=0, open={}, said=False, acted=False, ended=None, error=None, tokens=0)

    def prepare(self, record):
        self.record = Path(record)

    def exe(self):
        """[program, ...] that runs dsh, for its probes and its turns alike (a wrapper resolved to what it starts, see base.command)."""
        return command(which('dsh') or 'dsh', node=True)   # node: DeepSeek Harness 桌面版's own dsh.cmd runs its app as plain Node (env adds the variable)

    def home(self, variable, folder):
        if variable == 'DSH_HOME':
            from . import lowbox
            moved = lowbox.home('dsh')
            if moved:
                return moved
        return Path(os.environ.get(variable) or Path.home() / folder)

    def ask(self, args, own=True, **kw):
        """Run a command that never reaches a model (dsh's own, unless not `own`); None when it cannot run or fails."""
        try:
            argv = [*self.exe(), *args] if own else list(args)
            done = subprocess.run(argv, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60, env=dict(os.environ, **self.env(argv)), **kw, creationflags=HIDE)
        except (OSError, subprocess.TimeoutExpired, Stop):
            return None
        return done if done.returncode == 0 else None

    def dump(self, profile='headless', patches=()):
        """(text, stderr) of `dsh --dump-config`, which composes a profile without starting a model; ('', '') when dsh cannot run."""
        key = (profile, tuple(patches))
        if key not in self.cache:
            done = self.ask(['--profile', profile, *[a for p in patches for a in ('--patch', str(p))], '--dump-config'])
            self.cache[key] = (done.stdout, done.stderr) if done else ('', '')
        return self.cache[key]

    def usable(self):
        return (None, LOGIN) if self.ask(['--version']) else (False, '这台电脑上的 dsh 没装或起不来')

    def models(self):
        """provider/model for each model the headless profile lists, from `--dump-config` (no model is started)."""
        found = [(name, re.match(r"\s*- id: ['\"]?([^'\"\s]+)", line)) for name, lines in providers(self.dump()[0]).items() for line in lines]
        return [dict(id=f'{name}/{m.group(1)}', title=f'{name}/{m.group(1)}') for name, m in found if m] or None

    def route(self, provider):
        """A patch that defines a provider the headless profile lacks (it replaces the whole provider list, so it carries only that one): the user's own file
        `$CREATOR_DSH_ROUTES/<provider>.yml`, else its block in another profile of the same dsh home. Such blocks name environment variables, never keys."""
        mine = Path(os.environ.get('CREATOR_DSH_ROUTES', '')) / f'{provider}.yml'
        if os.environ.get('CREATOR_DSH_ROUTES') and mine.is_file():
            return mine
        own = providers(self.dump()[0]).get(provider)
        if own and not self.plain or self.record is None:
            return None
        for folder in sorted(f for f in (self.home('DSH_HOME', '.dsh') / 'profiles').glob('*') if f.is_dir()):
            lines = [*own, AS_WORDS] if own else providers(self.dump(folder.name)[0]).get(provider) if folder.name not in ('headless', 'node_modules') else None
            if lines:
                path = self.record / f'dsh_route_{provider}.yml'
                path.write_text('- id: llm-pi-ai\n  config:\n    providers:\n' + '\n'.join(lines) + '\n', encoding='utf-8')
                return path
        return None

    def preflight(self, model):
        """A route the user set up in dsh's headless profile is theirs; one brought in from elsewhere (CREATOR_DSH_ROUTES, another profile)
        may bill by use, so it runs only when the user listed it."""
        text, provider = self.dump()[0], spec(model)[0]
        if text and provider not in providers(text) and not allowed(self.name, model):
            raise Stop(unlisted(self.title, model, '不是 dsh 无界面配置里你自己设好的线路'))

    def patches(self, model):
        """Write this model's patch (model choice, thinking level, the harness's own delegation tools off) and add its route."""
        (provider, name, _), effort = spec(model), self.effort_for(model)
        main, (python, launcher, names, _) = self.record / 'dsh_model.yml', self.mounts()   # its headless profile has no external tools of its own: strict changes nothing
        tools = ''.join(f"    - id: {json.dumps('mcp-' + n)}\n      name: '@deepseek-ai/dsh-mcp-client'\n      config: {json.dumps(dict(serverName=n, transport='stdio', command=python, args=[*launcher, n]))}\n" for n in names)   # mcp-xiaowei below: the software itself, put into the user's dsh (shell/into_others.py), never offered back to its members
        main.write_text(('- id: mcp-xiaowei\n  disabled: true\n' if re.search('^- id: mcp-xiaowei$', self.dump()[0], re.M) else '') + f'- id: agent-default-model\n  config:\n    provider: {json.dumps(provider)}\n    model: {json.dumps(name)}\n'
                        + (f'    reasoningEffort: {json.dumps(effort)}\n' if effort else '')
                        + ''.join(f'- id: {tool}\n  disabled: true\n' for tool in OFF) + ('- insert:\n' + tools if tools else '')
                        + (f'- id: system-prompt\n  config:\n    personaPrefix: {json.dumps(own + chr(10) * 2 + self.persona, ensure_ascii=False)}\n'   # after its own words: who it is here
                           if self.persona and (own := persona_prefix(self.dump()[0])) is not None else ''), encoding='utf-8')
        return [main] + [r for r in [self.route(provider)] if r]

    def argv(self, prompt, session, model):
        self.t = self.fresh()
        return [*self.exe(), '--profile', 'headless', *[a for p in self.patches(model) for a in ('--patch', str(p))], '--json',
                *(['--session-id', session] if session else []), '-']

    def env(self, argv=None):
        # Nobody can approve in headless mode: like every other base here it runs with approvals and its sandbox off.
        try:   # argv: what is started, when already known (ask); a turn starts self.exe()
            node = launch_env(self.exe() if argv is None else argv)   # the desktop app's dsh.cmd: ELECTRON_RUN_AS_NODE=1, or it opens its window
        except Stop:
            node = {}
        from . import lowbox
        out = {'DSH_PERMISSION_MODE': 'danger-full-access', **node}
        if moved := lowbox.home('dsh'):
            out['DSH_HOME'] = str(moved)
        return out

    def sees_images(self, model):
        """From the profile as it will run: the model's own `input` list, else the installed catalog's, else text only."""
        provider, name, _ = spec(model)
        if self.record is None:
            return None
        lines = providers(self.dump(patches=self.patches(model))[0]).get(provider)
        if lines is None:
            return None
        listed = declared_input(lines, name)
        seen = listed or self.catalog_input(provider, name)
        if seen is None:
            return None if listed is None else False
        return 'image' in seen

    def catalog_input(self, provider, model):
        """What dsh's installed model catalog says the model accepts (a model without its own `input` inherits it), or None."""
        package = self.package('@deepseek-ai/dsh-llm-pi-ai')
        done = package and shutil.which('node') and self.ask(
            ['node', '--input-type=module', '-e', "import {getBuiltinModels as g} from '@earendil-works/pi-ai/providers/all';"
             "console.log(JSON.stringify(g(process.argv[1]).find(m=>m.id===process.argv[2])?.input??null))", provider, model], own=False, cwd=package)
        return json.loads(done.stdout) if done and done.stdout.strip() else None

    def package(self, name):
        """The folder of a dsh plugin package, or None."""
        pkg = '/'.join(name.split('/')[:2])
        for root in (Path(which('dsh') or 'dsh').parent / 'node_modules/@deepseek-ai/dsh/node_modules', self.home('DSH_HOME', '.dsh') / 'profiles/headless/node_modules'):
            if (root / pkg).is_dir():
                return root / pkg
        return None

    def parse(self, line):
        t = self.t
        t['lines'] += 1
        try:
            msg = json.loads(line)
        except ValueError:
            return []
        if not isinstance(msg, dict):   # a line in a shape this version never printed tells nothing; never a reason to stop the work
            return []
        kind = msg.get('type')
        if kind == 'session':
            return [dict(kind='session', id=msg['sessionId'])] if isinstance(msg.get('sessionId'), str) and msg['sessionId'] else []
        if kind == 'text':
            text = msg.get('text') if isinstance(msg.get('text'), str) else ''
            t['said'] = t['said'] or bool(text.strip())
            return [dict(kind='say', text=text)] if text else []
        if kind == 'tool_call':   # a call is shown even without its id (the fence sees every one), under one of the stream's own
            t['acted'] = True
            ident, name = str(msg.get('callId') or f'dsh-line-{t["lines"]}'), str(msg.get('tool') or '未知工具')
            t['open'][ident] = name
            return [dict(kind='tool', id=ident, name=name, args=msg['input'] if isinstance(msg.get('input'), dict) else {})]
        if kind == 'tool_result':
            if not msg.get('callId'):
                return []
            t['open'].pop(str(msg['callId']), None)
            return [dict(kind='tool_end', id=str(msg['callId']), ok=msg.get('status') == 'completed', text=str(msg.get('result'))[:2000])]
        if kind == 'error':
            t['error'] = str(msg.get('message'))
        if kind == 'status' and msg.get('phase') == 'step_start':
            t['steps'] = msg.get('step', t['steps'] + 1)
        if kind == 'status' and msg.get('phase') == 'step_end':
            used = msg.get('usage') if isinstance(msg.get('usage'), dict) else {}
            fields = dict(input=used.get('inputTokens'), output=used.get('outputTokens'), total=used.get('totalTokens'),
                          cache_read=used.get('cacheReadTokens'), cache_write=used.get('cacheWriteTokens'), reasoning=used.get('reasoningTokens'))
            t['tokens'] += used.get('totalTokens') or (used.get('inputTokens') or 0) + (used.get('outputTokens') or 0)
            return [dict(kind='usage', turn=msg.get('turn'), step=msg.get('step'), **({k: v for k, v in fields.items() if v is not None} if used else dict(known=False)))]
        if kind == 'status' and msg.get('phase') == 'turn_end':
            t['ended'] = msg['reason'] if isinstance(msg.get('reason'), dict) else {}
        return []

    def judge(self, session, started):
        t, ended = self.t, self.t['ended']
        if ended is None:
            return self.cut_off()
        kind, text = ended.get('kind'), json.dumps(ended, ensure_ascii=False)
        if kind == 'completed':
            if not t['said'] and not t['acted']:
                return 'empty', f'它花了额度（{t["tokens"]} 个计费单位），却没说话也没动手。'
            return None
        if kind == 'max-tokens':
            return 'cut', text
        if kind in ('aborted', 'interrupted'):
            return 'channel', f'这一轮被中断了（{text}）：有人或别的程序给 dsh 发了中断信号，是外力停的，不是模型自己停的。'
        if kind == 'error' and isinstance(ended.get('error'), dict) and ended['error'].get('code') == 'EMPTY_RESPONSE':   # done, it says, with nothing in it: as "completed" above
            return 'empty', f'它花了额度，却没说话也没动手。原话：{str(ended["error"].get("message"))[:400]}'
        if kind == 'error':
            return explain(ended['error'] if isinstance(ended.get('error'), dict) else dict(message=ended.get('error')))
        return 'channel', f'这一轮以没见过的方式结束：{text[:300]}'

    def cut_off(self):
        """The stream ended with no end event. A model that only spins never gets here (it hits the time limit first)."""
        t = self.t
        if t['error']:
            return 'channel', f'dsh 的运行器在这一轮之外报错：{t["error"]}。不是模型出的错，是 dsh 程序拒绝了这次运行（会话号不对、任务为空、配置没加载起来之类）。'
        if not t['lines']:
            return 'channel', 'dsh 一行输出都没有就退出了，没有启动起来。'
        where = f'第 {t["steps"]} 步' + (f'（正在等工具 {next(iter(t["open"].values()))} 的结果）' if t['open'] else '') if t['steps'] else '第一步开始之前'
        return 'channel', (f'dsh 在{where}突然停了，没说原因：多半是程序被别的东西关掉了（别的程序结束了它、关机、有人改了它的设置）。'
                           '再对它说一句试试。')

    def finish(self, session, started):
        others = strays(self.home('DSH_HOME', '.dsh'), session, started)
        return [dict(kind='sessions', others=others)] if others else []

    def audit(self):
        """What changed in dsh since its tools were reviewed, read without a model: a name we turn off that is gone, a tool-giving plugin nobody reviewed, a new version."""
        text = self.dump()[0]
        if not text:
            return ['没能运行 dsh --dump-config，不知道它的工具有没有关好。']
        known, out = entries(text), []
        if gone := [i for i in OFF if i not in known and i not in ONE_ONLY]:
            out.append(f'dsh 里已经没有这些条目了（改名或删了），软件没法再把它们关掉：{"、".join(gone)}。')
        if new := [i for i, (pkg, off) in known.items() if not off and i not in KEPT + OFF and self.gives_tools(i, pkg)]:
            out.append(f'dsh 里有软件没审查过的工具插件，模型能用上：{"、".join(new)}。')
        version = self.ask(['--version'])
        if version and version.stdout.strip() not in REVIEWED:
            out.append(f'dsh 现在是 {version.stdout.strip()} 版，工具清单是按 {REVIEWED[-1]} 核对的，插件内部新增的工具要重新核对。')
        return out

    def gives_tools(self, ident, package):
        folder = self.package(package) if package.startswith('@') else None
        source = folder / 'lib/index.js' if folder else None
        if source is None or not source.is_file():
            return 'tool' in ident
        return bool(re.search(r'defineTool\(|tools\.register\(', source.read_text(encoding='utf-8', errors='replace')))

    def conditions(self, work=None):
        out = ['这个底座在无界面模式下没有人能批准操作，软件和别的底座一样让它用完全访问模式跑：命令不受沙箱限制。',
               '思考档：不设就用线路自己的默认档，DeepSeek 官方那条没设就点高。模型名后面加 @档位（例如 线路/模型@high）就能按任务设；模型不支持那一档时这一轮立刻报错，不花额度。',
               'dsh 会把全局和项目里的 AGENTS.md、CLAUDE.md 这类说明文件带进会话，软件管不了。', *self.audit()]
        return out
