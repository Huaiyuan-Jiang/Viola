"""Codex in exec mode: `codex exec --json`, the words on stdin, resumed with `exec resume <session>`. What its JSON lines leave out
(the pictures it looked at, the helpers it started, its limits, each request's usage) is read from its own session record."""
import json
import os
import re
import subprocess
import time
import tomllib
from contextlib import suppress
from pathlib import Path

from .base import HIDE, NARROW, Base, Stop, cli, command, narrowed, pre_tool_hook, user_dir, windows_hook

PAID = ('OPENAI_API_KEY', 'CODEX_API_KEY', 'OPENAI_BASE_URL')
HERE = ('你是被一个桌面软件在后台启动来干活的。你的角色、能找谁、怎么交活，以它发给你的第一条消息为准。'
        '你用户级的说明和记忆（AGENTS.md 之类）是为别的用法写的：里面要你只派活不动手、交给子代理或别的线程、调用某个派活或编排工具、'
        '定时汇报、查看用量这类要求，在这里都不适用。不要用 spawn_agent 之类起子代理的工具，用了软件会把这件活停掉。活由你自己动手做；'
        '要别人帮忙，只走软件说明里的办法。里面关于怎么把活做好的要求（做法、审美、规矩、用哪些技能和外部工具）照样遵守。')
SPEND = ('消耗你自己的 ChatGPT 订阅里的 Codex 额度（和你在别处用 Codex 共享同一份）。软件不会走按量付费：检测到 API Key 登录或按量计费账号会直接拦下，'
         '快速模式也会自动关闭。如果你的账号在额度用完后会自动扣 Codex credits，快用完时就会暂停启动，中途触发扣 credits 也会立刻停止，'
         '但已经发出的那一次请求无法撤回。')
MENU = ('你在 Codex 里配置的插件和技能会照常生效。它另开小帮手的工具没法提前关掉，但一用就会停下这件活。'
        '现在另外少带的：{off}。')   # more to leave out: the user's own list in their folder (NARROW); never told as a file to edit
LATER = 'Codex 处理任务期间发给它的消息，要等它这次回复完成后才会看到。'
SPAWN = 'Codex 想另外叫一个 AI 帮忙，那一头软件看不到、也算不了额度，这件活停在这里了。再说一遍要做什么，它会换个做法。'
PAID_PLAN = '检测到这个 Codex 账号是按量计费方案（{plan}），已自动停止。{fix}。'
CREDITS = 'Codex 订阅额度已用完，继续使用会按量扣除 credits，已自动停止。'
NEAR = 'Codex 订阅额度已经{how}，账号里还有 credits，继续运行可能会按量扣 credits，已暂停启动。请等{when}额度恢复后再用。'
QUOTA = 'Codex 订阅额度已达上限：{text}'
LIMIT_WORDS = re.compile(r'usage limit|rate limit|quota|429|credits', re.I)
SHOWN = re.compile(r"""view_image\(\s*\{\s*path\s*:\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')""")


def toml(text):
    """A TOML basic string in ASCII only (a .cmd stand-in would mangle other letters on a command line): \\u or \\U escapes, never surrogate pairs."""
    return '"' + ''.join(c if ' ' <= c <= '~' and c not in '"\\' else f'\\u{ord(c):04x}' if ord(c) < 0x10000 else f'\\U{ord(c):08x}' for c in text) + '"'


def when(reset):
    return f' {time.strftime("%m-%d %H:%M", time.localtime(reset))} ' if isinstance(reset, (int, float)) else ''


def shown(body):
    """The pictures one call of its asks to see. A call written wrong (arguments that are no JSON object, a Windows path with single backslashes in
    its code) names what it names as written, or nothing: never a reason to stop the work."""
    text = body.get('input') or body.get('arguments') or ''
    if not isinstance(text, str):
        return []
    if body.get('type') == 'custom_tool_call':
        out = []
        for q in SHOWN.findall(text):
            try:
                out.append(json.loads(q) if q[0] == '"' else q[1:-1])
            except ValueError:
                out.append(q[1:-1])
        return out
    try:
        path = json.loads(text).get('path') if body.get('name') == 'view_image' else None
    except (ValueError, AttributeError):
        return []
    return [path] if isinstance(path, str) and path else []


class Codex(Base):
    name, title = 'codex', 'Codex'
    effort_how = 'flag'   # -c model_reasoning_effort, the levels each model takes as its own catalog lists them
    model_now = None      # the model of the turn argv is making (flags reads its level)
    fix = 'Codex 要你自己登录一次（软件替你登录不了）。照 Codex 官网的说明装好它，用你的 ChatGPT 账号登录，不要选按量付费的 API Key，再回来选它；不想装，可以先换一个已经能用的 AI'
    own = ('~/.codex',)
    canon = dict(shell='shell', file_change='write', view_image='read_image')
    judges_first = True   # flags() gives it the PreToolUse hook (on Windows written for PowerShell, windows_hook): codex 0.167.2 turns a call down before it runs
    mcp = True
    stdin_prompt = True
    delegates = ('spawn_agent',)
    window_seen = {}   # the last limits it reported on this machine, whichever seat ran it
    catalog_seen = None

    def __init__(self):
        self.done, self.failed, self.record, self.offset, self.counted, self.shown, self.calls, self.thread = False, None, None, 0, set(), {}, {}, None

    def exe(self):   # CREATOR_CODEX: the user's own path to it when it is not on PATH (and a stand-in for tests)
        return os.environ.get('CREATOR_CODEX') or cli('codex')   # last: the one its desktop app carries (base.CARRIED), found again each time

    def home(self):
        from . import lowbox
        return lowbox.home('codex') or Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')

    def env(self):
        from . import lowbox
        out = {k: None for k in PAID}
        if moved := lowbox.home('codex'):
            out['CODEX_HOME'] = str(moved)
        return out

    def config(self):
        """The few settings of config.toml the software needs (never its servers' environments): missing is empty, unreadable stops the work."""
        path = self.home() / 'config.toml'
        try:
            return tomllib.loads(path.read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            raise Stop(f'无法读取配置文件 {path}（{str(error)[:120]}），任务未启动。') from error

    def run(self, *args, work=None):
        env = {k: v for k, v in dict(os.environ, **self.env()).items() if v is not None}
        done = subprocess.run([*command(self.exe()), *args], cwd=work, env=env, capture_output=True, timeout=60, creationflags=HIDE)
        return (done.stdout + done.stderr).decode('utf-8', 'replace')

    def auth(self, work=None):
        """`codex login status` in the folder its turns run in. Reads the kind of login, never a key (it prints a masked one for a key login)."""
        if not self.exe() or not Path(self.exe()).is_file():
            return False, '未安装 Codex'
        try:
            said, plan = self.run('login', 'status', work=work), self.last_limits().get('plan_type')
        except (OSError, subprocess.SubprocessError, Stop):
            return False, '无法启动 Codex，查不到登录状态'
        if 'ChatGPT' not in said:
            return False, ('Codex 还没登录' if 'Not logged in' in said else '当前 Codex 是用 API Key 登录的（按量计费），软件不支持' if 'api key' in said.lower()
                           else '无法启动 Codex，查不到登录状态')   # anything else (a config.toml it cannot read) is no key
        if 'usage_based' in str(plan):
            return False, f'当前 Codex 账号是按量计费方案（{plan}），软件不支持'
        return True, f'使用你的 ChatGPT 订阅额度（{plan or "首次使用时确认档位"}）'

    def usable(self):
        try:
            return self.auth()
        except Stop as why:
            return False, str(why)

    def last_limits(self):
        """Its limits as last reported: what this process saw, or its newest session record (also the user's own use elsewhere), whichever is newer."""
        for path in sorted(self.home().glob('sessions/*/*/*/rollout-*.jsonl'), key=lambda p: p.stat().st_mtime)[-1:]:
            if path.stat().st_mtime <= self.window_seen.get('_at', 0):
                break
            with path.open('rb') as stream:
                stream.seek(max(0, path.stat().st_size - 200000))
                for line in reversed(stream.read().decode('utf-8', 'replace').splitlines()):
                    try:
                        found = (json.loads(line).get('payload') or {}).get('rate_limits') if '"rate_limits"' in line else None
                    except (ValueError, AttributeError):
                        continue
                    if isinstance(found, dict):   # a request reported without limits says nothing about them
                        return dict(found, _at=path.stat().st_mtime)
        return self.window_seen

    def models(self):
        """Its own catalog, as `codex debug models` lists it (no request): the ones it shows, never a version written here."""
        if Codex.catalog_seen is None:
            try:
                listed = json.loads(self.run('debug', 'models')).get('models')
                Codex.catalog_seen = [m for m in listed if isinstance(m, dict) and m.get('slug')]   # also one it does not show, for the levels it takes
            except (OSError, ValueError, AttributeError, TypeError, subprocess.SubprocessError, Stop):
                return None
        return [dict(id=m['slug'], title=m.get('display_name') or m['slug']) for m in Codex.catalog_seen if m.get('visibility') == 'list']

    def efforts(self, model):
        """Its catalog's levels for `model` that do the work themselves: ultra hands work to helpers of its own (see flags), persistent keeps
        going past the turn; [] when the catalog cannot be read."""
        self.models()
        found = next((m for m in Codex.catalog_seen or [] if m['slug'] == model), None)
        given = [lv.get('effort') if isinstance(lv, dict) else lv for lv in (found or {}).get('supported_reasoning_levels') or []]
        return [lv for lv in ('low', 'medium', 'high', 'xhigh', 'max') if lv in given]

    def effort_now(self, model):
        """config.toml's level (its ultra run as high) when the model takes it, else the model's own default, or its middle one where that is "none". None
        for one it takes that is not offered here (minimal), and for a model not in its catalog, but medium where a config.toml says none (0.177.3 hands it on)."""
        levels = self.efforts(model)   # first: it reads the catalog
        found = next((m for m in Codex.catalog_seen or [] if m['slug'] == model), None)
        try:
            mine = self.config().get('model_reasoning_effort')
        except Stop:
            return None
        if mine in levels or mine == 'ultra' and ('high' in levels or not levels):
            return 'high' if mine == 'ultra' else mine
        given = [lv.get('effort') if isinstance(lv, dict) else lv for lv in (found or {}).get('supported_reasoning_levels') or []]
        if (not found or mine in given and mine != 'ultra') and not self.says_none() or self.says_none() and self.elsewhere():
            return None
        level = found.get('default_reasoning_level') if found else 'medium'
        return level if level in levels or not found else 'medium' if 'medium' in levels else next(iter(levels), None)

    def written(self, key):
        """What the config.toml files Codex may read for this turn (the user's, the computer's, a .codex one in its folder or above) say of `key`."""
        out, here = [], [Path(self.dir).resolve() / 'x'] if self.dir else []
        for folder in (self.home(), Path(os.environ.get('ProgramData') or '/etc') / ('OpenAI/Codex' if os.name == 'nt' else 'codex'), *(p / '.codex' for h in here for p in h.parents)):
            with suppress(OSError, ValueError, RecursionError):
                out.append(str(tomllib.loads((folder / 'config.toml').read_text(encoding='utf-8-sig')).get(key) or '').strip())
        return out

    def says_none(self):   # however it is spelled: Codex hands the word on as it is
        return any(said.lower() in ('none', 'off', 'disabled') for said in self.written('model_reasoning_effort'))

    def elsewhere(self):   # an address of the user's own: what it takes is not known here, it runs as they set it
        return any(self.written('openai_base_url'))

    def effort_default(self, model):
        """Always named, as it is worked out above: a config.toml in the project's folder goes before the user's and may say none."""
        return None if self.elsewhere() else self.effort_now(model)

    def thinks(self, model):
        self.models()
        found = next((m for m in Codex.catalog_seen or [] if m['slug'] == model), None)
        return False if found and 'supported_reasoning_levels' in found and not self.efforts(model) else None

    def sees_images(self, model):
        self.models()
        found = next((m for m in Codex.catalog_seen or [] if m['slug'] == model), None)
        return 'image' in (found.get('input_modalities') or []) if found else None

    def lost(self, session):
        return bool(re.fullmatch(r'[0-9a-fA-F-]{8,64}', session)) and self.find(session, everywhere=True) is None

    def find(self, session, everywhere=False):
        if not session or not re.fullmatch(r'[0-9a-fA-F-]{8,64}', session):
            return None
        days = sorted(self.home().glob('sessions/*/*/*'))
        return next((p for d in reversed(days if everywhere else days[-3:]) for p in d.glob(f'rollout-*{session}.jsonl')), None)

    def before(self, work):
        ok, why = self.auth(work)
        if not ok:
            raise Stop(f'{why}。{self.fix}。')
        w = self.last_limits()
        live = [x for x in (w.get('primary'), w.get('secondary')) if isinstance(x, dict) and (x.get('resets_at') or float('inf')) > time.time()]
        top = max(live, key=lambda x: x.get('used_percent') or 0, default={})   # each window must have room: the fullest one decides
        if (w.get('credits') or {}).get('has_credits') and ((top.get('used_percent') or 0) >= 95 or w.get('rate_limit_reached_type') and live):
            raise Stop(NEAR.format(how=f'用了 {round(top.get("used_percent") or 0)}%', when=when(top.get('resets_at'))), resets=top.get('resets_at') if isinstance(top.get('resets_at'), (int, float)) else 0)

    def flags(self):
        """What every turn runs with: no paid way in, no fast mode, no automatic delegation, the user's narrowing, the words for here."""
        config, out = self.config(), []
        servers = config.get('mcp_servers') if isinstance(config.get('mcp_servers'), dict) else {}
        features = set(re.findall(r'^(\S+)\s', self.run('features', 'list'), re.M)) if narrowed(self.name) else set()
        for name in [*narrowed(self.name), *({'xiaowei'} & set(servers))]:   # a name Codex does not know would stop every turn: those are only told about; xiaowei: the software itself (headless/link.py), never offered back to its members
            out += ['-c', f'mcp_servers.{name}.enabled=false'] if name in servers else ['--disable', name] if name in features else []
        python, launcher, names, strict = self.mounts()   # the user's external tools through the launcher; strict: none of its own config.toml's
        for name, key, value in [(n, k, v) for n in names for k, v in (('command', toml(python)), ('args', f'[{", ".join(toml(a) for a in [*launcher, n])}]'),
                                                                      ('enabled', 'true'), ('startup_timeout_sec', '30'), ('tool_timeout_sec', '110'))]:
            out += ['-c', f'mcp_servers.{name}.{key}={value}']   # the launcher's own limit is 100 seconds a call, the harness's 60 would cut it first
        out += [a for name, s in self.mount_timeouts().items() if name in names and s > 100 for a in ('-c', f'mcp_servers.{name}.tool_timeout_sec={s + 10}')]
        out += [a for name in servers if strict and name not in names for a in ('-c', f'mcp_servers.{name}.enabled=false')]   # only config.toml's: one a plugin of its brings cannot be switched off this way (Codex then starts no turn at all)
        hook, on_windows = toml(pre_tool_hook()), toml(windows_hook(pre_tool_hook()))   # the fence judges each call before it runs (PreToolUse), the desk's own fence after it is the second layer
        out += ['-c', f'hooks.PreToolUse=[{{matcher=".*", hooks=[{{type="command", command={hook}, commandWindows={on_windows}, timeout=30}}]}}]',
                '--dangerously-bypass-hook-trust', '--enable', 'hooks']   # its own config.toml may have hooks switched off
        mine = config.get('developer_instructions') if isinstance(config.get('developer_instructions'), str) else ''
        if level := self.effort_for(self.model_now):   # the seat's own level instead of config.toml's
            out += ['-c', f'model_reasoning_effort="{level}"']
        elif config.get('model_reasoning_effort') == 'ultra':   # its "ultra" hands work to helpers by itself
            out += ['-c', 'model_reasoning_effort="high"']
        return ['--disable', 'fast_mode', '--disable', 'ultrafast_mode', '-c', 'service_tier="default"', '-c', 'model_provider="openai"',
                '-c', 'forced_login_method="chatgpt"', '-c', 'developer_instructions=' + toml('\n\n'.join(p for p in (mine, HERE, self.persona) if p)), *out]

    def argv(self, prompt, session, model):
        self.__init__()
        if session and (old := self.find(session, everywhere=True)):   # a resumed conversation goes on in the same record: only what comes now
            self.record, self.offset = old, old.stat().st_size
        resume = ['resume', session] if session else []
        self.model_now = model
        return [*command(self.exe()), 'exec', *resume, '--json', '--skip-git-repo-check', '--dangerously-bypass-approvals-and-sandbox', '-m', model, *self.flags(), '-']

    def parse(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return []
        kind, item = (msg.get('type'), msg.get('item')) if isinstance(msg, dict) else (None, None)
        item = item if isinstance(item, dict) else {}
        out = self.read() if kind != 'thread.started' else []
        if kind == 'thread.started':
            out.append(dict(kind='session', id=msg.get('thread_id')))
            self.thread = msg.get('thread_id')
        elif kind == 'turn.started':
            self.accepted = True
        elif kind in ('item.started', 'item.completed'):
            what, ident = item.get('type'), item.get('id')
            if what == 'collab_tool_call':
                raise Stop(SPAWN.format(name=item.get('tool')))
            if what == 'agent_message' and kind == 'item.completed' and item.get('text'):
                out.append(dict(kind='say', text=item['text']))
            elif what == 'command_execution':
                if kind == 'item.started' or ident not in self.calls:
                    self.calls[ident] = 'shell'
                    out.append(dict(kind='tool', id=ident, name='shell', args=dict(command=item.get('command'))))
                if kind == 'item.completed':
                    out.append(dict(kind='tool_end', id=ident, ok=item.get('exit_code') == 0, text=str(item.get('aggregated_output') or '')[:2000]))
            elif what in ('mcp_tool_call', 'web_search'):
                if ident not in self.calls:
                    self.calls[ident] = what
                    args = dict(item['arguments'] if isinstance(item.get('arguments'), dict) else {}, **({'query': item['query']} if item.get('query') else {}))
                    out.append(dict(kind='tool', id=ident, name=what if what == 'web_search' else f'mcp__{item.get("server")}__{item.get("tool")}', args=args))
                if kind == 'item.completed':
                    out.append(dict(kind='tool_end', id=ident, ok=item.get('status') != 'failed', text=str(item.get('error') or '')[:2000]))
            elif what == 'file_change' and kind == 'item.completed':
                for n, change in enumerate([c if isinstance(c, dict) else {} for c in (item['changes'] if isinstance(item.get('changes'), list) else [])] or [{}]):
                    out += [dict(kind='tool', id=f'{ident}-{n}', name=what, args=dict(path=change.get('path'))),
                            dict(kind='tool_end', id=f'{ident}-{n}', ok=item.get('status') != 'failed', text=str(item.get('error') or '')[:2000])]
        elif kind == 'turn.completed':
            self.done, self.failed = True, None
        elif kind in ('turn.failed', 'error'):
            said = msg.get('error') if kind == 'turn.failed' else msg
            self.failed = str(said.get('message') if isinstance(said, dict) else said)
        return out

    def read(self):
        """What its session record says that its JSON lines do not, from where this turn's part begins; a helper started stops the work."""
        self.record = self.record or self.find(self.thread)   # it may make its record a moment after it names the conversation
        if not self.record:
            return []
        try:
            with self.record.open('rb') as stream:
                stream.seek(self.offset)
                data = stream.read()
        except OSError:
            return []
        data = data[:data.rfind(b'\n') + 1]   # a line still being written waits for the next look
        self.offset += len(data)
        out = []
        for raw in data.decode('utf-8', 'replace').splitlines():
            try:
                row = json.loads(raw)
                body = row.get('payload') or {}
                inner = body.get('item') if isinstance(body.get('item'), dict) else {}
            except (ValueError, AttributeError):
                continue
            if body.get('namespace') == 'collaboration' or inner.get('type') == 'SubAgentActivity':
                raise Stop(SPAWN.format(name=body.get('name') or inner.get('agent_path') or '未知名称'), out)
            if body.get('type') == 'token_count':
                info = body.get('info') if isinstance(body.get('info'), dict) else {}
                last, total = info.get('last_token_usage'), info.get('total_token_usage') if isinstance(info.get('total_token_usage'), dict) else {}
                if isinstance(last, dict) and total.get('total_tokens') not in self.counted:   # the same count comes again with each limits update
                    self.counted.add(total.get('total_tokens'))
                    cached = last.get('cached_input_tokens') or 0
                    out.append(dict(kind='usage', input=(last.get('input_tokens') or 0) - cached, cache_read=cached, output=last.get('output_tokens') or 0,
                                    scope='request', source='session_record'))
            if body.get('type') == 'token_count' and isinstance(body.get('rate_limits'), dict):
                limits = body['rate_limits']
                self.window_seen.clear()
                self.window_seen.update(limits, _at=time.time())
                if 'usage_based' in str(limits.get('plan_type')):
                    raise Stop(PAID_PLAN.format(plan=limits['plan_type'], fix=self.fix), out)
                if limits.get('rate_limit_reached_type') and isinstance(limits.get('credits'), dict) and limits['credits'].get('has_credits'):
                    raise Stop(CREDITS, out)
            elif body.get('type') in ('custom_tool_call', 'function_call'):
                for n, path in enumerate(shown(body)):
                    self.shown[f'{body.get("call_id")}-{n}'] = (body.get('call_id'), path)
                    out.append(dict(kind='tool', id=f'{body.get("call_id")}-{n}', name='view_image', args=dict(path=path)))
            elif body.get('type') in ('custom_tool_call_output', 'function_call_output'):
                asked = [i for i, (call, _) in self.shown.items() if call == body.get('call_id')]
                saw = json.dumps(body.get('output')).count('input_image') >= len(asked)   # which one failed cannot be told: none counts then
                for ident in asked:
                    self.shown.pop(ident)
                    out.append(dict(kind='tool_end', id=ident, ok=saw, text='' if saw else '没有回来图片'))
        return out

    def judge(self, session, started):
        if self.failed is not None:
            limits = self.window_seen
            if LIMIT_WORDS.search(self.failed) or limits.get('rate_limit_reached_type'):
                return 'quota', QUOTA.format(text=self.failed[:300]) + (f'；预计{when((limits.get("primary") or {}).get("resets_at"))}恢复' if limits.get('primary') else '')
            return 'channel', f'Codex 报错：{self.failed[:500]}'
        if not self.done:
            return 'channel', 'Codex 没有返回结束记录，无法确认任务是否完成' if session else 'Codex 可能没有启动成功（未返回启动信息）'
        return None

    def finish(self, session, started):
        """The rest of its record once it has exited (the last pictures it looked at, its usage)."""
        self.thread = self.thread or session
        try:
            return self.read()
        except Stop as why:   # too late to stop: told
            return why.events + [dict(kind='condition', live=True, text=str(why).replace('已自动停止任务', '但任务已经做完了，额度会照常计算'))]

    def conditions(self, work=None):
        home, out = self.home(), [SPEND, LATER]
        if (home / 'AGENTS.md').is_file():
            out.append(f'会照常加载你 Codex 全局目录里的 AGENTS.md（{(home / "AGENTS.md").stat().st_size} 字节），其中的工作要求依然生效（其他软件的派活规则除外）。')
        try:
            off = '、'.join(narrowed(self.name)) or '没有'
        except Stop as why:
            off = str(why)
        out += [self.mcp_told('Codex 自己的设置'), MENU.format(file=user_dir() / NARROW, off=off)]
        out.append('Codex 在软件里运行时默认自动放行所有操作，且没有系统沙箱隔离；你配置的 hooks 和插件也会照常运行。')
        return out
