"""Kimi Code in print mode: `kimi -p … --output-format stream-json`, resumed with `-S <session>`."""
import json
import os
import shutil
import time
import tomllib
from pathlib import Path

from .base import LOGIN, Base, Stop, allowed, command, programs_dir, strays, unlisted


def own_keyed(provider):   # a provider that runs on a key of its own (written in, or named by api_key_env), not on the account's login
    return isinstance(provider, dict) and not provider.get('oauth') and bool(provider.get('api_key') or provider.get('api_key_env'))


def table(value, key):   # a table of its settings or records, or {} when written as anything else (never a reason to stop the work)
    found = value.get(key) if isinstance(value, dict) else None
    return found if isinstance(found, dict) else {}


# What the user reads about Kimi Code (the settings' list of AI programs).
WORDS = {
    'ready': '已登录 Kimi 账号，或已同意用里面配好的 API Key。',
    'own_key': '里面只有你自己配的 API Key，可能按用量收费，你还没同意使用。在设置的「通用」里打开「新手入门」，进入引导就能同意。',
    'no_exe_but_config': '电脑上有 Kimi Code 的设置文件，但在常见位置没找到程序本身。它可能装在别的地方，或者程序删了只留下设置。',
}


class Kimi(Base):
    name, title, fix = 'kimi', 'Kimi', '装好 Kimi Code 并登录一次'
    own = ('~/.kimi-code', '~/.agents')
    canon = dict(Read='read', ReadMediaFile='read_image', Write='write', Edit='write', Bash='shell')
    delegates = ('Agent', 'AgentSwarm')
    blind_sign = 'The current model does not support image input'

    def __init__(self):
        self.started = 0
        self.pending = {}
        self.calls = {}
        self.flushed = False
        self.emitted = set()

    tools = ('Read', 'Write', 'Edit', 'Grep', 'Glob', 'Bash', 'ReadMediaFile', 'TodoList', 'TaskList', 'TaskOutput', 'TaskStop', 'WaitFor',
             'ExitPlanMode')
    agent_file = None

    def prepare(self, record):
        """An agent file that keeps Kimi's own prompt and narrows the tool menu to what a working job needs.
        Without it every session also gets the user's global MCP servers, sub-agents and web tools."""
        self.agent_file = Path(record) / 'kimi_agent.md'
        lines = ['---', 'name: creator-worker', 'description: working job', 'tools:', *(f'  - {name}' for name in self.tools),
                 '---', '', '${base_prompt}', '', *([self.persona, ''] if self.persona else [])]   # after its own prompt: who it is here
        self.agent_file.write_text('\n'.join(lines), encoding='utf-8')

    def home(self):
        return Path(os.environ.get('KIMI_CODE_HOME') or Path.home() / '.kimi-code')

    def exe(self):
        """The one program its probes and turns run: on PATH, else in its own bin folder (kimi.exe there on Windows), else where its
        installer was told to put it (KIMI_INSTALL_DIR), else the copy the first-run guide downloaded. The same places the guide looks
        (shell/onboard_programs.py PROGRAMS and OWN): the guide said Kimi Code was here while the settings said it was not."""
        folders = [self.home() / 'bin']
        if os.environ.get('KIMI_INSTALL_DIR'):
            folders.append(Path(os.environ['KIMI_INSTALL_DIR']) / 'bin')
        folders.append(programs_dir() / 'kimi')
        return shutil.which('kimi') or next((str(p) for f in folders for p in (f / n for n in ('kimi.exe', 'kimi')) if p.is_file()), None)

    def account(self):
        """Logged in to a Kimi account in Kimi Code, as far as its files show: a provider that logs in (oauth in its settings) and the login
        file it keeps. The login itself is never opened."""
        providers = table(self.config(), 'providers')
        return any(isinstance(v, dict) and v.get('oauth') for v in providers.values()) and (self.home() / 'credentials' / 'kimi-code.json').is_file()

    def own_keys(self):
        """The model aliases the user set up in Kimi Code on a provider with a key of its own: they run on that key, which may bill by use,
        so only once the user agreed (allowed). Only whether a key is set is looked at, never the key."""
        config = self.config()
        providers = table(config, 'providers')
        return [a for a, v in table(config, 'models').items() if isinstance(v, dict) and own_keyed(providers.get(v.get('provider')))]

    def own_choice(self):
        """The one own-key alias the guide asks the user about (one yes opens one line, never all of them): its default model when
        that runs on a key of its own, else the first such alias in its settings. None when there is none."""
        mine = self.own_keys()
        default = self.config().get('default_model')
        return default if default in mine else (mine[0] if mine else None)

    def runnable(self):
        """The aliases a turn may run on now without being stopped in preflight, in the order of its settings: when logged in, those not
        on a key of their own; and the own-key ones the user agreed to."""
        config = self.config()
        providers, account = table(config, 'providers'), self.account()
        return [a for a, v in table(config, 'models').items() if isinstance(v, dict)
                and ((account and not own_keyed(providers.get(v.get('provider')))) or allowed(self.name, a))]

    def preflight(self, model):
        """A model alias the user set up in Kimi's own settings, on a provider without a key of its own (the Kimi login's subscription);
        an alias with an API key bills by use, so it runs only when the user listed it."""
        config = self.config()
        entry = table(config, 'models').get(model)
        keyed = isinstance(entry, dict) and bool(table(table(config, 'providers'), entry.get('provider')).get('api_key'))
        if (entry is None or keyed) and not allowed(self.name, model):
            raise Stop(unlisted(self.title, model, '用的是自带密钥的线路' if keyed else '不是 Kimi 设置里你自己配好的模型'))

    def argv(self, prompt, session, model):
        fresh = ['-m', model] + (['--agent-file', str(self.agent_file)] if self.agent_file else [])
        args = [*command(self.exe()), *(['-S', session] if session else fresh), '-p', prompt, '--output-format', 'stream-json']   # one too long for it: see run_turn
        self.started, self.pending, self.calls, self.flushed = time.time(), {}, {}, False
        self.emitted = set()
        return args

    def rows(self, session, started):
        if not session or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in session):
            return []
        rows = []
        for wire in self.home().glob(f'sessions/*/{session}/agents/main/wire.jsonl'):
            try:
                with wire.open(encoding='utf-8', errors='replace') as stream:
                    for line in stream:
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        if isinstance(row, dict) and isinstance(row.get('time', 0), (int, float)) and row.get('time', 0) >= started * 1000:
                            rows.append(row)
            except OSError:
                continue
        return sorted(rows, key=lambda r: r.get('time', 0))

    @staticmethod
    def image_output(content):
        try:
            parts = json.loads(content) if isinstance(content, str) else content
        except ValueError:
            return False
        return isinstance(parts, list) and any(isinstance(p, dict) and p.get('type') == 'image_url'
            and isinstance(p.get('imageUrl'), dict) and p['imageUrl'].get('url', '').startswith(('data:image/', 'blobref:image/'))
            for p in parts)

    def finish(self, session, started):
        """Tool outcomes and token use, from the session record Kimi completes while it shuts down."""
        if self.flushed:
            return []
        rows, out = self.rows(session, self.started), []
        results = {e.get('toolCallId'): e['result'] for e in (table(r, 'event') for r in rows if r.get('type') == 'context.append_loop_event')
                   if e.get('type') == 'tool.result' and isinstance(e.get('result'), dict)}
        for ident in dict.fromkeys([*self.calls, *self.pending]):
            if ident in self.emitted:
                continue
            content = self.pending.get(ident, '')
            result = results.get(ident)
            image = self.calls.get(ident) == 'ReadMediaFile'
            ok = result.get('isError') is not True if result is not None else None
            if image:
                ok = ok is not False and self.image_output(result.get('output') if result is not None else content)
            out.append(dict(kind='tool_end', id=ident, ok=ok, text=str(content)[:2000]))
            self.emitted.add(ident)
        for r in rows:
            if r.get('type') == 'usage.record' and (u := table(r, 'usage')):
                out.append(dict(kind='usage', model=r.get('model'), input=u.get('inputOther', 0), output=u.get('output', 0),
                                cache_read=u.get('inputCacheRead', 0), cache_write=u.get('inputCacheCreation', 0),
                                scope='request', source='session_record'))
        self.flushed = True
        others = strays(self.home(), session, self.started)
        return out + ([dict(kind='sessions', others=others)] if others else [])

    def parse(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return []
        if not isinstance(msg, dict):
            return []
        out = []
        if msg.get('role') == 'meta' and msg.get('session_id'):
            out.append(dict(kind='session', id=msg['session_id']))
        if msg.get('role') == 'assistant':
            said = msg.get('content')   # words, or parts of them
            said = said if isinstance(said, str) else ''.join(str(p.get('text') or '') for p in said if isinstance(p, dict)) if isinstance(said, list) else ''
            if said:
                out.append(dict(kind='say', text=said))
            for call in [c for c in msg['tool_calls'] if isinstance(c, dict)] if isinstance(msg.get('tool_calls'), list) else []:
                fn = table(call, 'function')
                try:
                    args = fn['arguments'] if isinstance(fn.get('arguments'), dict) else json.loads(fn.get('arguments') or '{}')
                except (ValueError, TypeError):
                    args = None
                args = args if isinstance(args, dict) else {'raw': fn.get('arguments')}
                out.append(dict(kind='tool', id=call.get('id'), name=fn.get('name'), args=args))
                self.calls[call.get('id')] = fn.get('name')
        if msg.get('role') == 'tool':
            ident, content = msg.get('tool_call_id'), msg.get('content')
            self.pending[ident] = content
            if self.blind_sign in str(content) or (self.calls.get(ident) == 'ReadMediaFile' and not self.image_output(content)):
                out.append(dict(kind='tool_end', id=ident, ok=False, text=str(content)[:2000]))
                self.emitted.add(ident)
        return out

    def judge(self, session, started):
        """A failed turn (quota included) ends normally on stdout; the truth is the last turn.ended in the session's wire.jsonl."""
        if 'provider.auth_error' in self.stderr:   # refused before a word: its own message (after this one) says whether membership or key
            return 'channel', 'Kimi 说这个账号或 API Key 现在用不了 Kimi Code，可能会员没开通或过期了，也可能 Key 不对。'
        if not session:
            return 'channel', 'Kimi 没有报回对话编号，可能没有启动成功'
        ends = [r for r in self.rows(session, started) if r.get('type') == 'turn.ended']
        ended = ends[-1] if ends else None
        if not ended:
            return 'channel', 'Kimi 的记录里找不到这次的结束记录，不能确认它做完了'
        if ended and ended.get('reason') == 'failed':
            text = json.dumps(ended.get('error'), ensure_ascii=False)
            quota = '429' in text or 'usage limit' in text.lower()
            return ('quota', text[:500] + '；Kimi 不报额度什么时候恢复，要看就用额度插件查') if quota else ('channel', text[:500])
        if ended.get('reason') != 'completed':
            return 'channel', 'Kimi 这次没有正常结束：' + str(ended.get('reason'))
        return None

    def config(self):
        try:
            return tomllib.loads((self.home() / 'config.toml').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}

    def usable(self):
        """True when it can run here now: the program is there and logged in to a Kimi account, or the user agreed to an alias on a key of
        its own. Only own-key aliases not agreed to yet: None, saying so; otherwise None as before, the rest shows at work."""
        if not self.exe():
            return False, WORDS['no_exe_but_config'] if (self.home() / 'config.toml').is_file() else '这台电脑上没装 Kimi'
        if self.runnable():
            return True, WORDS['ready']
        if self.own_keys():
            return None, WORDS['own_key']
        return None, LOGIN

    def models(self):   # its own aliases, read from its settings file; no program is started and its login file is not read
        aliases = table(self.config(), 'models')
        return [dict(id=name, title=table(aliases, name).get('display_name') or name) for name in aliases] if aliases else None

    def sees_images(self, model):
        aliases = table(self.config(), 'models')
        entry = table(aliases, model) if model in aliases else None
        if entry is None:
            matches = [v for v in aliases.values() if isinstance(v, dict) and v.get('model') == model]
            entry = matches[0] if len(matches) == 1 else None
        caps = table(entry, 'overrides').get('capabilities', entry.get('capabilities', [])) if entry else []
        if 'image_in' in (caps if isinstance(caps, list) else []):
            return True
        # Kimi ORs declarations with detected provider capabilities. Absence is not proof of blindness.
        return None

    def conditions(self, work=None):
        out, home = [], self.home()
        config = self.config()
        if config.get('default_plan_mode'):
            out.append('Kimi 的全局设置开着「默认进计划模式」：每次新开对话后第一次写文件会被挡一次，模型要先退出计划模式，多走几步。')
        effort = table(config, 'thinking').get('effort')
        if effort:
            out.append(f'思考档用的是 Kimi 全局设置里的 {effort}，软件不能按活单独设。')
        if (home / 'AGENTS.md').is_file():
            out.append(f'你 Kimi 全局目录里的 AGENTS.md（{(home / "AGENTS.md").stat().st_size} 字节）每次都会带上，软件管不了。')
        for path in (Path.home() / '.agents/AGENTS.md', Path.home() / '.agents/agents.md'):
            if path.is_file():
                out.append(f'全局说明 {path}（{path.stat().st_size} 字节）也会加载。')
                break
        for root in (home.joinpath('skills'), Path.home() / '.agents/skills'):
            if root.is_dir():
                out.append(f'全局技能目录 {root}，发现 {sum(1 for _ in root.glob("*/SKILL.md"))} 份技能文件；用哪些由 Kimi 自己决定。')
        out.append('还会加载 ~/.agents/AGENTS.md（或 agents.md），以及 git 根到工作目录各层的 .kimi-code/AGENTS.md、AGENTS.md（或 agents.md）。子目录说明会在进入时提醒读取。')
        out.append('默认发现全局和项目的 .kimi-code/skills、.agents/skills，以及配置的 extra_skill_dirs；技能目录的说明会带给模型，软件给的工具名单挡不住这些说明。')
        if config.get('extra_skill_dirs'):
            out.append('额外技能目录：' + '、'.join(map(str, config['extra_skill_dirs'] if isinstance(config['extra_skill_dirs'], list) else [config['extra_skill_dirs']])))
        out.append('Kimi 在软件里运行时，所有操作自动放行。软件新开的对话，工具名单去掉了联网、另开小帮手和全局外部工具；接着用的旧对话（不是软件开的）沿用原来的名单，不保证去掉了。命令行工具仍能运行别的程序，工具名单不是系统沙箱。')
        out.append('你在 Kimi 里配的全局 hooks、插件和服务仍可能运行，软件没有隔离它们。Kimi 运行时不报思考、用量和结束原因；工具成败和用量由软件在它结束后读它自己的记录核对。')
        return out
