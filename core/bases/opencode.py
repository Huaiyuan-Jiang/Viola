"""OpenCode in headless mode: `opencode run --format json -- <message>`, resumed with `-s <session>`.

Every event line carries the session id at the top, so the first one names the conversation. Tools arrive
already finished (one `tool_use` event holds both the call and its outcome, `status` saying which), and each
`step_finish` reports that step's tokens and cost. What the software needs to know in advance (which models
exist, which take images) comes from `opencode models` and `opencode models --verbose`, which start no model.

On Windows, npm installs an `opencode.cmd` shim that forwards through `cmd.exe`, which silently truncates
multi-line prompt arguments at the first newline and can leave child `opencode.exe` processes holding pipes
on timeout. `exe()` resolves `.cmd`/`.bat` shims directly to the sibling `node_modules/opencode-ai/bin/opencode.exe`
binary whenever present.

A session belongs to the folder it was started in: resuming it from another folder hangs, so a conversation
must go on in the same work directory, which is where the software runs it anyway.

The model is named "provider/model", optionally "provider/model@variant" to pick a reasoning level through the
CLI's own `--variant` flag. The built-in models named `opencode/*-free` are offered as free; whether one really answers on this
computer without a login is known only once it has (on some machines they do not), so it is said only after a turn on
one ended well here (TRIED, written by every turn on one and by try_free()). Every other model needs the user's own `opencode auth login`. Permissions in run mode: read and write tools pass without any
interactive stop and without passing `--auto`.

OpenCode 2.x (opencode v2.4.6 on) is told apart by `--version`. Every command of it gets `--standalone`: without it a
command may start a lasting service of its own (a fixed port, shared by every 2.x on the computer) that then serves other turns with
its own settings and keys. It has no --dir (the turn's folder is its working folder anyway) and no --variant (the level goes after a
#), no `models --verbose` and no OPENCODE_PERMISSION: its sub-agent tool (subagent) and the one that would ask the user something
(question) are denied in OPENCODE_CONFIG_CONTENT. Its tool event gives the call id as part.id; its errors carry a type
(provider.auth, provider.quota, ...), and a limit it retries comes as retry events first.
"""
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from .. import bases
from . import consent
from .base import HIDE, Base, Stop, allowed, command, ended, kill_tree, programs_dir, release, run_turn, spawn, unlisted, user_dir, which

BUDGET, OUTPUT = 10000, 21000   # tokens: a budget where OpenCode has none to give, and the output beside it (32000 together, what it asks for with no limit known)
LEVELS = ('low', 'medium', 'high', 'xhigh', 'max')
FREE = 'opencode/deepseek-v4.1-flash-free'   # the model this software offers first: built in, offered as free
TRIED, TRIED_S = 'opencode_free.json', 7 * 86400   # in the user's folder: which free models answered here, and when; older than this is asked again
NOT_TRIED = 'OpenCode 列出的免费模型还没在这台电脑上真跑过一句，试过才知道不登录能不能用。'
TRIED_BAD = '上次在这台电脑上试 OpenCode 的免费模型没成：{why}'
PICTURES = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp')   # what opencode's one read tool hands the model as an image
QUOTA_WORDS = re.compile(r'quota|usage limit|insufficient|credits|balance|额度|余额|资源包|次数上限|usage cap', re.I)
TIMEOUT_S = 60   # `opencode models` and friends start a server process; none of them has ever needed more
SPAWNED = 'OpenCode 想另外叫一个 AI 帮忙，那一头软件看不到、也算不了用量，这件活停在这里了。再说一遍要做什么，它会换个做法。'


def obj(value):   # a part of its lines or its catalog written as anything but an object tells nothing, never a reason to stop the work
    return value if isinstance(value, dict) else {}


def split(model):
    """"provider/model[@variant]", or "provider/model[#variant]" as 2.x writes it -> (provider/model, variant or ''); the model id itself
    has neither sign in it today."""
    head, _, variant = model.rpartition('@')
    plain, _, given = (head or model).partition('#')
    return plain, (variant if head else '') or given


OFFS = ('none', 'off', 'disabled', 'none-thinking')
INSIDE = ('thinking', 'thinkingConfig', 'reasoning', 'reasoningConfig', 'chat_template_kwargs')   # the settings about thinking that are objects


def turned_on(options, inside=False):
    """Every setting in here that switches thinking off, turned the other way; {} when none does."""
    out = {}
    for key, v in obj(options).items():
        if isinstance(v, dict):
            new = key in INSIDE and turned_on(v, key)
        elif isinstance(v, bool):
            new = not v and (key in ('thinking', 'enable_thinking', 'enableThinking') or bool(inside) and key == 'enabled')
        elif isinstance(v, str):
            new = v.lower() in OFFS and ('enabled' if inside and key == 'type' else 'high' if key in ('reasoningEffort', 'reasoning_effort', 'effort', 'thinkingLevel') else None)
        else:   # a budget of nothing, or one below it (OpenCode's own sum for a model given no limit); -1 is Google's word for as much as it needs
            google = inside == 'thinkingConfig'
            new = isinstance(v, (int, float)) and key in ('budgetTokens', 'budget_tokens', 'thinkingBudget', 'thinking_budget') and (v == 0 or v < 0 and not google) and (-1 if google else BUDGET)
        if new:
            out[key] = new
    return out


def lay(*parts):
    """Settings laid over one another as OpenCode does it: objects key by key, the last word wins."""
    out = {}
    for part in parts:
        for k, v in obj(part).items():
            out[k] = lay(out.get(k), v) if isinstance(v, dict) else v
    return out


def stops_thinking(name, options):
    """Does this level switch thinking off, or ask for a budget of nothing: by its name, or by what the catalog or the user's own settings have it send?"""
    return str(name).lower() in OFFS or obj(options).get('disabled') is True or bool(turned_on(options))


def free(model):
    """Offered as free: one of OpenCode's own (opencode/...) named ...-free. The one rule the list and preflight share (the list
    went by the -free ending alone, whoever's model it was, and preflight by this)."""
    plain = split(model)[0]
    return plain.startswith('opencode/') and plain.endswith('-free')


def tried():
    """{model: {ok, at, why}}: how the free models did here. The software's own record, not a setting: unreadable is none."""
    kept = user_dir() / TRIED   # the software's own record (as bases_seen.json), never a setting the user wrote
    try:
        got = json.loads(kept.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return {m: v for m, v in got.items() if isinstance(v, dict) and free(m)} if isinstance(got, dict) else {}


def answered():
    """The free models that answered here lately."""
    return [m for m, v in tried().items() if v.get('ok') is True and 0 <= time.time() - (v.get('at') or 0) < TRIED_S]


def note(model, ok, why=''):
    seen = tried()
    seen[split(model)[0]] = dict(ok=bool(ok), at=int(time.time()), why=str(why or '')[:300])
    try:
        user_dir().mkdir(parents=True, exist_ok=True)
        (tmp := user_dir() / f'{TRIED}.{os.getpid()}.tmp').write_text(json.dumps(seen, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, user_dir() / TRIED)
    except OSError:
        pass   # only that it is asked again


def explain(message):
    """A failed turn's error text -> (verdict, sentence), judged by the vendor's words and never by digits like 429
    that also turn up inside request ids."""
    text = str(message)
    said = f'原话：{text[:400]}'
    if QUOTA_WORDS.search(text):
        return 'quota', f'额度出了问题，等恢复或换一个模型再试。{said}'
    return 'channel', f'通道或接口报错。{said}'


class OpenCode(Base):
    name, title = 'opencode', 'OpenCode'
    fix = '装好 OpenCode，再试一次它列出的免费模型，跑通了就能用'
    own = ('~/.local/share/opencode', '~/.config/opencode')
    canon = dict(read='read', write='write', edit='write', patch='write', bash='shell', shell='shell', execute='shell', grep='read', glob='read',
                 list='read', webfetch='read', websearch='read')
    delegates = ('task', 'subagent')   # the built-in tool that starts sub-agents the software cannot see (1.x, 2.x)
    seen_version = {}   # program path: its major version, asked once
    told = False        # the user asked for this very run (try_free)
    mcp = True
    effort_how = 'flag'   # its --variant (2.x: after a #); with none it sends nothing about thinking, which leaves its vendor's own default on

    def __init__(self):
        self.t = self.fresh()
        self.catalog_seen = None   # what `opencode models --verbose` said, kept so each look starts no new process
        self.own_seen = None       # the user's own settings, read when first needed (own_config)
        self.theirs = None         # the external tools (MCP) they name, read when strict first needs them
        self.forced = {}           # {model: what this turn's settings add to it so that it thinks} (argv, env)

    @staticmethod
    def fresh():
        return dict(lines=0, steps=0, said=False, acted=False, reason=None, error=None, status=None, cost=0.0, tokens=0, session=None)

    def env(self):
        """Its built-in task tool denied before it starts (OPENCODE_PERMISSION, merged by opencode over its own config; read from the
        1.18.32 binary), on top of what the user set there, as the last key: no rule before it in the object can win over it. Only strict
        JSON is kept (NaN, Infinity, a number too big for a float, or nesting too deep drops what the user set). parse() still stops the turn
        if one shows up anyway. A project's own opencode.json is never read (a client's folder may carry one), and the user's external tools come in
        OPENCODE_CONFIG_CONTENT, which opencode merges over the user's own config: strict turns every server of that config off."""
        python, launcher, names, strict = self.mounts()
        if self.theirs is None and strict:   # what the user's own config names, read once, in the temporary folder
            self.theirs = list(obj(self.own_config().get('mcp')))
        ts = self.mount_timeouts()
        tools = dict({n: dict(enabled=False) for n in self.theirs or [] if strict and n not in names},
                     **{n: dict(type='local', command=[python, *launcher, n], enabled=True, timeout=(ts[n] + 10) * 1000 if ts.get(n, 0) > 100 else 30000) for n in names})
        # on a key, its own small request that names a conversation nobody sees goes out at a low level: left out (1.x; tried on 1.19.3)
        given = dict(**({'mcp': tools} if tools else {}), **({'permission': dict(subagent='deny', question='deny')} if self.alone() else dict(agent=dict(title=dict(disable=True))) if self.untitled() else {}),
                     **({'provider': {p: dict(models={m: more}) for (p, _, m), more in ((k.partition('/'), v) for k, v in self.forced.items())}} if self.forced else {}))
        more = dict(OPENCODE_DISABLE_PROJECT_CONFIG='1', **({'OPENCODE_CONFIG_CONTENT': json.dumps(given, ensure_ascii=False)} if given else {}))
        try:
            given = json.loads(os.environ.get('OPENCODE_PERMISSION') or '{}')
            given = dict(given) if isinstance(given, dict) else {}
            given.pop('task', None)
            return dict(more, OPENCODE_PERMISSION=json.dumps(dict(given, task='deny'), allow_nan=False))   # NaN, Infinity, 1e309 (read as inf): ValueError here
        except (ValueError, RecursionError):
            return dict(more, OPENCODE_PERMISSION=json.dumps(dict(task='deny'), allow_nan=False))

    def exe(self):
        # CREATOR_OPENCODE: the user's own path to it when it is not on PATH (and a stand-in for tests)
        given = os.environ.get('CREATOR_OPENCODE')
        if given:
            return given
        found = which('opencode')
        if not found:
            return 'opencode'
        return str(self.native(found) or found)

    @staticmethod
    def native(found):
        """The opencode.exe an npm .cmd/.bat wrapper stands for, or None."""
        path = Path(found)
        native = path.parent / 'node_modules' / 'opencode-ai' / 'bin' / 'opencode.exe'
        return native if path.suffix.lower() in ('.cmd', '.bat') and native.is_file() else None

    def _isolated_xdg(self):
        from . import lowbox
        moved = lowbox.home('opencode')
        if not moved:
            return {}
        base = moved.parents[1]
        cfg, data, cache, state = base / 'config', base / 'data', base / 'cache', base / 'state'
        for d in (cfg / 'opencode', data, cache, state):
            d.mkdir(parents=True, exist_ok=True)
        return {
            'XDG_CONFIG_HOME': str(cfg),
            'XDG_DATA_HOME': str(data),
            'XDG_CACHE_HOME': str(cache),
            'XDG_STATE_HOME': str(state),
        }

    def ask(self, args, timeout=TIMEOUT_S):
        """Run a command that never reaches a model; (stdout, returncode), or None when it cannot run or times out. It runs in the
        system's temporary folder: opencode writes a cache into the .git of the folder it starts in."""
        xdg = self._isolated_xdg()
        env = dict(os.environ, **xdg) if xdg else None
        try:
            proc = spawn([*command(self.exe(), self.native(self.exe())), *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, creationflags=HIDE, cwd=tempfile.gettempdir(), env=env)
        except (OSError, Stop):
            return None
        try:
            out, _ = proc.communicate(timeout=timeout)
            release(proc)
            return out.decode('utf-8', 'replace'), proc.returncode
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            ended(proc, (proc.stdout, proc.stderr), wait=5)
            return None

    def alone(self):
        """['--standalone'] for an OpenCode 2.x: its own process, never a lasting service. [] for 1.x and for one that cannot say."""
        exe = self.exe()
        if exe not in self.seen_version:
            done = self.ask(['--version'])
            self.seen_version[exe] = 2 if done and done[1] == 0 and re.match(r'\s*(?:opencode\s+)?v?2\.', done[0]) else 1
        return ['--standalone'] if self.seen_version[exe] == 2 else []

    def usable(self):
        """True only once a free model has really answered here; before that, or when the last try failed, not known."""
        if not (os.environ.get('CREATOR_OPENCODE') or which('opencode')):
            return False, '这台电脑上没装 opencode'
        done = self.ask(['--version'])
        if not (done and done[1] == 0):
            return False, '这台电脑上的 opencode 起不来'
        if answered():
            return True, '它列出的免费模型在这台电脑上跑通过。'
        last = tried().get(FREE)
        return (None, TRIED_BAD.format(why=last.get('why') or '没说原因')) if last and last.get('ok') is False else (None, NOT_TRIED)

    def turn(self, *args, **kwargs):
        """A turn on a free model says whether free models answer here: kept for usable() and the list."""
        result = run_turn(self, *args, **kwargs)
        model = args[2] if len(args) > 2 else kwargs.get('model')
        if model and free(model) and result.get('verdict') in ('ok', 'channel', 'quota', 'timeout', 'empty'):
            note(model, result['verdict'] == 'ok', result.get('detail') or '')
        return result

    def try_free(self, model=FREE, timeout=120):
        """Ask one free model one short sentence, in an empty folder of its own, and keep how it went: {ok, why}. Costs nothing: only free
        models are tried (当场试一下、得到明确结果)."""
        if not free(model):
            raise Stop(unlisted(self.title, split(model)[0], '不是 OpenCode 内置的免费模型'))
        self.told = True   # the user pressed the button that asks this one
        with tempfile.TemporaryDirectory(prefix='opencode_try_') as folder:
            result = self.turn('只回一个字：好。不要用任何工具。', None, model, folder, lambda kind, **f: None, timeout)
        return dict(ok=result.get('verdict') == 'ok', why='' if result.get('verdict') == 'ok' else str(result.get('detail') or '')[:300])

    def models(self):
        """Every model opencode offers here, as `opencode models` lists it: the free deepseek first, the other free ones next, then the
        user's own configured models. None when the list cannot be read. A free one is titled [免费] only once it answered here itself.
        Each says, for the window to group and explain them: source (OpenCode's own free ones, or a line the user set up in OpenCode), program,
        installed_by (software: the software put OpenCode in; user), tried (True, False, None), needs_login (False once it answered or for the
        user's own line, None while not known) and usable (as tried: True, False, None)."""
        done = self.ask(['models', *self.alone()])
        if not done or done[1] != 0:
            return None
        found = list(dict.fromkeys(ln.strip() for ln in done[0].splitlines()
                                   if re.fullmatch(r'[^\s/]+/[^\s/]+', ln.strip())))
        if not found:
            return None
        head = [m for m in found if m == FREE]
        gratis = [m for m in found if free(m) and m != FREE]
        rest = [m for m in found if m not in head + gratis]
        seen, fresh = tried(), set(answered())
        state = lambda m: (seen[m].get('ok') if m in fresh or seen[m].get('ok') is False else None) if m in seen else None   # noqa: E731
        given = dict(program=self.title, installed_by=self.installed_by())
        return ([dict(id=m, title=f'{m} [免费]' if state(m) is True else m, source='opencode-free', tried=state(m),
                      needs_login=False if state(m) is True else None, usable=state(m), **given) for m in head + gratis]
                + [dict(id=m, title=m, source='opencode-own', needs_login=False, usable=None, **given) for m in rest])

    def installed_by(self):
        """'software' when the OpenCode that runs is the one the software put in (programs_dir), else 'user'."""
        try:
            Path(self.exe()).resolve().relative_to(programs_dir().resolve())
            return 'software'
        except (ValueError, OSError):
            return 'user'

    def catalog(self):
        """`opencode models --verbose` as {full id: model block}, kept for this base's life: one process answers every look."""
        if self.catalog_seen is None:
            done = None if self.alone() else self.ask(['models', '--verbose'])   # 2.x lists none of this
            blocks, name, body = {}, None, []
            for line in (done[0] if done and done[1] == 0 else '').splitlines():
                if re.fullmatch(r'[^\s/]+/[^\s/]+', line.strip()):
                    name, body = line.strip(), []
                elif name is not None:
                    body.append(line)
                    joined = ''.join(body)
                    if joined.count('{') and joined.count('{') <= joined.count('}'):
                        try:
                            blocks[name] = json.loads('\n'.join(body))
                            name, body = None, []
                        except ValueError:
                            pass
            self.catalog_seen = blocks
        return self.catalog_seen

    def sees_images(self, model):
        """From the verbose list: the model's own capabilities.input.image. True or False; None when it is not
        listed or says nothing."""
        if self.unasked(model):
            return None
        takes = obj(obj(self.catalog().get(split(model)[0])).get('capabilities')).get('input')
        if not isinstance(takes, dict):
            return None
        image = takes.get('image')
        return bool(image) if isinstance(image, bool) else None

    def listed(self, model):
        """What its catalog says of a model; {} while it may not be run on it (preflight: no yes from the user, a line they did not let the software
        use): the program is never started just to look."""
        if self.catalog_seen is None:
            try:
                self.preflight(model)
            except Stop:
                return {}
        return obj(self.catalog().get(split(model)[0]))

    def variants(self, model):
        """The settings behind a model's levels: {level: what it sends}, from its catalog; 2.x lists none, so from the user's own settings there."""
        plain = split(model)[0]
        found = obj(self.listed(model).get('variants'))
        if found or self.catalog_seen is None or not self.alone():
            return found
        return obj(self.own_model(plain).get('variants'))

    def own_config(self):
        """The user's own settings of it (`debug config`, which starts no model), read once; {} when they cannot be read."""
        if self.own_seen is None:
            done = self.ask(['debug', 'config', *self.alone()]) or ('', 1)
            try:
                self.own_seen = obj(json.loads(done[0])) if done[1] == 0 else {}
            except (ValueError, RecursionError):
                self.own_seen = {}
        return self.own_seen

    def own_model(self, plain):
        provider, _, name = plain.partition('/')
        return obj(obj(obj(obj(self.own_config().get('provider')).get(provider)).get('models')).get(name))

    def has_config(self):
        """Did the user write settings for it at all: where they did not, it is not started to read them."""
        xdg = self._isolated_xdg()
        if xdg:
            homes = (Path(xdg['XDG_CONFIG_HOME']) / 'opencode',)
        else:
            homes = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'opencode', Path.home() / '.opencode'
        return any(os.environ.get(k) for k in ('OPENCODE_CONFIG', 'OPENCODE_CONFIG_DIR', 'OPENCODE_CONFIG_CONTENT')) \
            or any(next(h.glob(g), None) for h in homes for g in ('opencode.json*', 'config.json*', 'agent*', 'mode*'))

    def turn_on(self, plain, picked):
        """The level this turn names, and in `forced` what makes it think: all that is still off, or a budget of nothing, once the user's settings
        lie over one another as OpenCode lays them (the model's, the agent's, the level's). Nothing picked: the level the user gave the
        agent for this model stays theirs, and no other level's settings come along (a level of a name nobody uses carries the switch)."""
        self.forced, given, levels = {}, self.variants(plain), self.efforts(plain)
        if self.thinks(plain) is False:
            return ''
        config = self.own_config() if self.has_config() else {}
        mine = self.own_model(plain) if config else {}
        agent, known = obj(obj(config.get('agent')).get(config.get('default_agent') or 'build')), given or obj(mine.get('variants'))
        theirs = agent.get('variant') if agent.get('model') == plain and agent.get('variant') in list(known) else ''
        variant = picked or theirs or self.effort_default(plain) or ''
        sent = lay(mine.get('options'), agent, agent.get('options'), known.get(variant))
        off, limit = turned_on(sent), lay(self.listed(plain).get('limit'), mine.get('limit'))
        empty = not levels and 'thinking' not in sent and any(obj(obj(v).get('thinking')).get('type') == 'enabled' for v in given.values())
        if not (off or empty) or not variant and self.alone():   # a level of the software's own was only tried on 1.x
            return variant
        if not variant:
            level = obj(given.get('high' if 'high' in levels else levels[-1] if levels else ''))
            off.update({k: level[k] for k in off if isinstance(level.get(k), str)})   # a word this model takes
            variant = next(n for n in ('xw-think', *(f'xw-think{i}' for i in range(2, 99))) if n not in {**known, **obj(mine.get('variants'))})
        if empty or isinstance(off.get('thinking'), dict):
            off['thinking'] = lay(off.get('thinking'), self.thinking_word(plain))
        bare = 'budgetTokens' in obj(off.get('thinking')) and not limit.get('output')
        self.forced[plain] = dict(variants={variant: off}, **(dict(limit=dict(context=limit.get('context') or 0, output=OUTPUT)) if bare else {}))
        return variant

    def untitled(self):   # the user's own line keeps its small request for a title
        return self.name != 'opencode'

    def thinking_word(self, plain):
        """How this model's line is asked to think: Anthropic's way needs a budget."""
        room = obj(self.listed(plain).get('limit')).get('output') or 2 * BUDGET + 2
        return dict(type='enabled', **(dict(budgetTokens=min(BUDGET, room // 2 - 1)) if 'anthropic' in str(obj(self.listed(plain).get('api')).get('npm')) else {}))

    def thinks(self, model):   # 2.x lists no model's abilities: there only the user's own settings say it has none
        if obj(self.listed(model).get('capabilities')).get('reasoning') is False:
            return False
        return False if self.catalog_seen is not None and self.alone() and self.own_model(split(model)[0]).get('reasoning') is False else None

    def efforts(self, model):
        given = self.variants(model)
        return [lv for lv in LEVELS if lv in given and not stops_thinking(lv, given[lv])]

    def argv(self, prompt, session, model):
        self.t, self.returncode = self.fresh(), None
        plain, variant = split(model)
        picked = self.effort if not variant and self.effort and self.effort in self.efforts(plain) and self.thinks(plain) is not False else ''
        if self.name == 'opencode':   # a line of the user's own runs as they set it, a level in the model's name handed on as it is written, whatever it is: what
            head, _, given = model.rpartition('@')   # the line takes is not known here, and a turn it refuses is worse than one that does not think
            plain, variant = (head, given) if head else (model, picked)
        else:
            if variant and (stops_thinking(variant, self.variants(plain).get(variant)) or self.thinks(plain) is False):
                variant = ''   # thinking is never switched off here, nor asked of a model without it
            variant = self.turn_on(plain, variant or picked)
        if alone := self.alone():   # 2.x: the level after a #, the folder only as its working folder
            return [*command(self.exe(), self.native(self.exe())), 'run', *alone, '--format', 'json', '-m', plain + (f'#{variant}' if variant else ''),
                    *(['-s', session] if session else []), '--', prompt]
        return [*command(self.exe(), self.native(self.exe())), 'run', '--format', 'json', '-m', plain, *(['--dir', self.dir] if self.dir else []),   # its project root, never the one it would guess
                *(['--variant', variant] if variant else []), *(['-s', session] if session else []), '--', prompt]

    def preflight(self, model):
        """Its free built-in models need no login and cost nothing; any other model goes through the user's own provider, which may
        bill by use, so it runs only when the user listed it."""
        plain = split(model)[0]
        if not free(plain) and not any(allowed(self.name, m) for m in (plain, model.rpartition('@')[0] or model)):   # the second: a model whose own id has a # in it
            raise Stop(unlisted(self.title, plain, '不是 OpenCode 内置的免费模型'))
        if self.unasked(plain):
            raise Stop(bases.NOT_YET)

    def unasked(self, model):
        """On the free model the software's own team comes with, while the user connected nothing and never let the software look at the programs
        here: their OpenCode is not started for it."""
        return free(split(model)[0]) and not self.told and not consent.may_start()(self.name) and not consent.settled()

    def canon_of(self, name, args):
        """opencode's one read tool hands the model text and pictures alike: the call's own file name tells them apart."""
        if name == 'read':
            path = str((args or {}).get('filePath') or (args or {}).get('path') or '')
            return 'read_image' if path.lower().endswith(PICTURES) else 'read'
        return self.canon.get(name)

    def parse(self, line):
        t = self.t
        t['lines'] += 1
        try:
            msg = json.loads(line)
        except ValueError:
            return []
        if not isinstance(msg, dict):
            return []
        out = []
        session = msg.get('sessionID')   # every event carries it; the first one names the conversation
        if session and t['session'] is None:
            t['session'] = session
            out.append(dict(kind='session', id=session))
        kind = msg.get('type')
        if kind == 'text':
            text = str(obj(msg.get('part')).get('text') or '')
            t['said'] = t['said'] or bool(text.strip())
            if text:
                out.append(dict(kind='say', text=text))
        elif kind == 'tool_use':
            part = obj(msg.get('part'))
            if part.get('tool') in self.delegates:
                raise Stop(SPAWNED.format(name=part.get('tool')), out)
            state = obj(part.get('state'))
            raw_args = state.get('input')
            args = dict(raw_args) if isinstance(raw_args, dict) else {}
            if 'filePath' in args and 'path' not in args and 'file_path' not in args:
                args['path'] = args['filePath']
            t['acted'] = True
            call = part.get('callID') or part.get('id')   # 2.x: the call's own id is part.id
            out.append(dict(kind='tool', id=call, name=part.get('tool'), args=args))
            if state:
                out.append(dict(kind='tool_end', id=call, ok=state.get('status') == 'completed',
                                text=str(state.get('output') or state.get('error') or '')[:2000]))
        elif kind == 'step_start':
            t['steps'] += 1
        elif kind == 'step_finish':
            part = obj(msg.get('part'))
            used, cost = obj(part.get('tokens')), part.get('cost') if isinstance(part.get('cost'), (int, float)) else None
            cache = obj(used.get('cache'))
            t['reason'] = part.get('reason') or t['reason']
            t['cost'] += cost or 0
            t['tokens'] += used.get('total') or (used.get('input') or 0) + (used.get('output') or 0)
            fields = dict(input=used.get('input'), output=used.get('output'), total=used.get('total'),
                          reasoning=used.get('reasoning'), cache_read=cache.get('read'), cache_write=cache.get('write'),
                          cost=cost)
            out.append(dict(kind='usage', step=t['steps'], **{k: v for k, v in fields.items() if v is not None}))
        elif kind == 'error':
            error = msg.get('error') or {}
            data = error.get('data') if isinstance(error, dict) else None
            msg_text = ((data.get('message') if isinstance(data, dict) else None)
                        or (error.get('message') if isinstance(error, dict) else None)
                        or (error.get('name') if isinstance(error, dict) else None)
                        or error)
            t['status'] = obj(data).get('statusCode') or obj(error).get('status')
            t['error'] = (f"{error['type']}: " if isinstance(error, dict) and error.get('type') else '') + str(msg_text)   # 2.x: provider.quota and the like
        elif kind == 'retry':   # 2.x retries a 429 for minutes, a used-up plan among them: its words tell
            error = msg.get('error')
            said = str(error.get('message') if isinstance(error, dict) else error or '')
            if QUOTA_WORDS.search(said):
                raise Stop(explain(said)[1], out, resets=0)
        return out

    def judge(self, session, started):
        t = self.t
        if t['error']:
            return explain(t['error'])
        if t['reason'] is None:
            if not t['lines']:
                return 'channel', 'OpenCode 一句话也没说就退出了，没有启动起来（模型名不对、对话找不到，或者程序起不来）。再说一句试试，还不行就换一个模型。'
            where = f'第 {t["steps"]} 步' if t['steps'] else '第一步开始之前'
            return 'channel', (f'OpenCode 在{where}突然停了，没说原因：可能是它自己的权限设置拦下了某一步，或者程序被别的东西关掉了。'
                               '再对它说一句试试。')
        if t['reason'] == 'stop':
            if getattr(self, 'returncode', 0) not in (0, None):   # it said it was done, then its process failed: not a clean end
                return 'channel', f'OpenCode 异常退出（退出码 {self.returncode}）。'
            if not t['said'] and not t['acted']:
                return 'empty', f'它花了额度（{t["tokens"]} 个计费单位），却没说话也没动手。'
            return None
        if t['reason'] == 'tool-calls':
            return 'channel', 'OpenCode 用完一个工具就停了，没说原因：可能是它自己的权限设置拦下了下一步，或者程序被别的东西关掉了。再对它说一句试试。'
        return 'channel', f'以没见过的方式结束：{t["reason"]}'

    def conditions(self, work=None):
        return ['OpenCode 无界面运行（opencode run --format json）不带 --auto，实测读文件和写文件工具直接放行。'
                '如果你在 opencode 自己的配置里把某个工具改成每次询问，无界面运行过不了那一步时会报错停止。',
                'OpenCode 内置的 task 工具会另开软件看不到的小帮手：软件开工前把它设成禁用（放在你自己写的权限规则之后，'
                '不会被它们盖掉；你写的那份不是严格的 JSON 时只保留这一条），万一输出里仍出现它的调用，软件会立刻停止任务。',
                '模型名后面加 @档位（例如 opencode/beam-free@high）就能按任务设思考档（走它自己的 --variant 旗标，实测可用）。',
                'OpenCode 自带、名字以 -free 结尾的模型标作免费，在这台电脑上真跑通过一句才标 [免费]；其余模型走你自己在 OpenCode 里配好的线路，按那条线路自己的规则计费。',
                'opencode 会把全局和项目里的 AGENTS.md 这类说明文件带进对话，软件管不了。']
