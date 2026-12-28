"""Claude Code in print mode: `claude -p --output-format stream-json --verbose`, the words on stdin, resumed with `-r <session>`."""
import hashlib
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import lowbox
from .base import HIDE, NARROW, Base, Stop, cli, command, narrowed, pre_tool_hook, user_dir, user_file

IMAGES = ('.png', '.jpg', '.jpeg', '.gif', '.webp')
# What a Claude Code session that started the software leaves in its environment (a child would take them as its own), and what bills by use.
NESTED = ('CLAUDECODE', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_CHILD_SESSION', 'CLAUDE_CODE_SESSION_ATTENDED',
          'CLAUDE_CODE_MESSAGING_SOCKET', 'CLAUDE_CODE_MESSAGING_TOKEN', 'CLAUDE_PID', 'CLAUDE_AGENT_SDK_VERSION', 'CLAUDE_CODE_EXECPATH')
PAID = ('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL', 'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX')
LONG = 'Auth token: CLAUDE_CODE_OAUTH_TOKEN'   # what `claude auth status --text` says for a token of `claude setup-token` at work (not " · not in use")
ELSEWHERE = ('Anthropic base URL', 'API key', 'Unused API key', 'Gateway', 'Profile')   # lines of the same text: another address, a key `claude -p` takes, another sign-in
# Read with the rest of what the user gave Claude Code (CLAUDE.md, memory, skills). Whatever those say, true for anyone: the software's own
# words decide the role and how work is handed over; how to do the work well still comes from the user's.
HERE = ('你是被一个桌面软件在后台启动来干活的。你的角色、能找谁、怎么交活，以它发给你的第一条消息为准。'
        '你用户级的说明、记忆和技能里，如果有要你换一种干活方式的话（比如只派活不动手、交给子代理或别的会话、调用这里没有的工具、向别处汇报），'
        '在这里以软件的说明为准；这里没有的工具不要去找。活由你自己动手做；要别人帮忙，只走软件说明里的办法。'
        '里面关于怎么把活做好的要求（做法、审美、规矩、用哪些技能和外部工具）照样遵守。')
SPEND = ('用的是你自己 Claude 订阅的额度，和你在别处用 Claude Code、Claude 网页是同一份。软件不走按量收费：登录方式是 API key 或云平台，'
         '每一轮开工前都会查，查到就不开工；快速模式软件替它关掉了。订阅开着额外用量（Extra usage）时，额度快到头软件就不再开工，转成额外计费也会当场停，'
         '但它转过去的那一刻已经发出的那一次请求拦不住。要保证一分钱不多花，到 claude.ai 的设置里关掉额外用量。')
MENU = ('软件关掉了 Claude Code 自己另开小帮手、定时任务、给别的对话发消息和顾问模型这几样。'
        '现在另外少带的：{off}。')   # more to leave out: the user's own list in their folder (NARROW); never told as a file to edit
CARRIES = {True: '外部工具 {names} 这次没连上{login}，这一次先用不了。到「设置」里的外部工具那一页看看。',   # only when one did not: everything fine is not worth a line
           False: '你在 Claude Code 里自己加的外部工具 {names} 这次没连上{login}，这一次先用不了。它要在 Claude Code 里修，软件的设置里没有它。'}   # True: one the software mounts
PAID_KEY = 'Claude Code 这次要用按量收费的 API Key，不是你的 Claude 订阅，软件一看到就停下了。{fix}。'   # where the key came from stays out: a variable name helps nobody here
FAST = 'Claude Code 开着快速模式，那是额外计费的，软件一看到就停下了。到 Claude Code 里关掉快速模式再用。'
OVERAGE = 'Claude 订阅的额度用完，开始按额外用量计费了，软件一看到就停下了。'
QUOTA = 'Claude 订阅的额度用到上限了：{text}'
LIMITS = '额度_claude.json'   # in the user's folder: the limits it last reported, for the next start and the quota page (plugins/usage)
DOWN = '外部工具_没连上.json'   # in the user's folder: the software's external tools already told as not connected, till each connects again
NEAR = 'Claude 订阅开着额外用量，额度已经{how}，再干下去会转成额外计费，软件不开工。到 claude.ai 的设置里关掉额外用量，或者等{when}额度恢复。'
OTHERS = 'Claude Code 这次还另外用了 {n} 个别的 Claude 模型（它自己的后台小活，或会另开模型的功能），同样花你 Claude 订阅的额度。'
SUBS = 'Claude Code 这次自己另开了 {n} 个小帮手，同样花你 Claude 订阅的额度；它们做了什么，软件只看得到用了哪些工具。'
FORKED = '下面有些工具是 Claude Code 自己另开的小帮手在用，同样花你 Claude 订阅的额度。'


def folder_of(record):
    """The working folder a Claude Code session record says it ran in (its first lines that name one), or None."""
    try:
        with record.open(encoding='utf-8', errors='replace') as stream:
            return next((json.loads(line).get('cwd') for line, _ in zip(stream, range(20)) if '"cwd"' in line), None)
    except (OSError, ValueError, AttributeError):
        return None


EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')   # what its --effort takes (claude --help, 2.1.325)
# What switches its thinking off: these two variables (in the environment or in the user's settings file) and the setting alwaysThinkingEnabled.
# The turn's own --settings come after the user's file: empty values and true there put it back on (tried on 2.1.325 against a stand-in vendor).
STOPS_THINKING = ('MAX_THINKING_TOKENS', 'CLAUDE_CODE_DISABLE_THINKING')


class Claude(Base):
    name, title = 'claude', 'Claude Code'
    fix = 'Claude Code 要你自己登录一次（软件替你登录不了）。照 Claude Code 官网的说明装好它，用你的 Claude 订阅账号登录，不要选按量付费的 API Key，再回来选它；不想装，可以先换一个已经能用的 AI'
    own, keeps_cd = ('~/.claude',), True
    canon = dict(Read='read', Write='write', Edit='write', MultiEdit='write', NotebookEdit='write', Bash='shell', PowerShell='shell')
    judges_first = True   # pre_tool(): core/gate/before.py as its PreToolUse hook
    stdin_prompt = steers = streams = mcp = True   # words that come while it works reach it at its next step (stream-json input), not when its turn is over
    delegates = ('Task', 'Agent', 'Workflow')
    effort_how = 'flag'   # its --effort, sent on as the request's output_config.effort for every model (tried on 2.1.325 against a stand-in vendor)
    off = (*delegates, 'SendMessage', 'RemoteTrigger', 'CronCreate', 'CronDelete', 'CronList', 'ScheduleWakeup', 'ListAgents',
           'EnterWorktree', 'ExitWorktree', 'PushNotification', 'SendToProject', 'SendToProjectContext', 'Monitor')   # Monitor: it waited on it for minutes; the kit's later does that

    window_seen = {}   # the last limits it reported on this machine, whichever seat ran it: the next turn is judged by them before it starts
    down_lock = threading.Lock()   # seats of one desk starting together tell a tool that is down once

    def __init__(self):
        self.result, self.limit, self.window, self.extra, self.model, self.account, self.plan = None, None, {}, None, None, None, None
        self.calls, self.billed, self.told, self.forked = {}, set(), False, False

    def first_down(self, down, up):
        """Of the software's external tools not connected now, the ones not told since they last connected (DOWN keeps them across desks)."""
        with self.down_lock:
            try:
                before = set(user_file(DOWN, []))
            except (Stop, TypeError):   # the software's own note, not a setting of the user's: unreadable, it is told again
                before = set()
            try:   # one file replaced whole; not written: told again next time rather than never
                if (now := sorted(before - set(up) | set(down))) != sorted(before):
                    user_dir().mkdir(parents=True, exist_ok=True)
                    (user_dir() / f'{DOWN}.{os.getpid()}.tmp').write_text(json.dumps(now, ensure_ascii=False), encoding='utf-8')
                    os.replace(user_dir() / f'{DOWN}.{os.getpid()}.tmp', user_dir() / DOWN)
            except OSError:
                pass
            return set(down) - before

    def exe(self):   # CREATOR_CLAUDE: the user's own path to it when it is not on PATH (and a stand-in for tests)
        return os.environ.get('CREATOR_CLAUDE') or cli('claude')   # last: the one its desktop app carries (base.CARRIED), found again each time

    def home(self):   # with members at low integrity, the folder the software gave it (lowbox), never by changing this process's environment
        return lowbox.home('claude') or Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude')

    def env(self):
        return dict({k: None for k in NESTED + PAID + (() if self.elsewhere() else STOPS_THINKING)}, CLAUDE_CODE_DISABLE_ADVISOR_TOOL='1', CLAUDE_CODE_DISABLE_FAST_MODE='1', **self.own_python())

    def own_python(self):
        """苹果：它跑命令前照用户的登录 shell 重排 PATH，系统那个 python3（没装开发工具时只会弹窗叫人安装）就排到软件自带的前面了。
        CLAUDE_ENV_FILE 是它自己的开关：每条命令之前先读这个文件，把自带的放回最前。文件由 prepare() 写。"""
        return {'CLAUDE_ENV_FILE': str(self.extra.with_name('claude_path.sh'))} if sys.platform == 'darwin' and self.extra else {}

    def auth(self, work=None):
        """`claude auth status` with the environment and in the folder its turns get, so a key from its settings there counts too.
        Reads the kind of login, never a key."""
        exe = self.exe()
        if not exe or not Path(exe).is_file():
            return False, '这台电脑上没装 Claude Code'
        moved = lowbox.home('claude')
        env = {k: v for k, v in dict(os.environ, **self.env(), **({'CLAUDE_CONFIG_DIR': str(moved)} if moved else {})).items() if v is not None}
        try:   # only the user's settings, as its turns read (argv): a project setting a member wrote never decides the login
            info = json.loads(subprocess.run([*command(exe), '--setting-sources', 'user', 'auth', 'status'], cwd=work, env=env, capture_output=True, timeout=30, creationflags=HIDE).stdout)
            logged, method, provider = info.get('loggedIn'), info.get('authMethod'), info.get('apiProvider')
            # A token of `claude setup-token` (CLAUDE_CODE_OAUTH_TOKEN) is the subscription too, its docs say. A gateway's ANTHROPIC_AUTH_TOKEN and a
            # Console profile are oauth_token in the JSON as well: only the text names which one is at work, and anything else stays out.
            said = subprocess.run([*command(exe), '--setting-sources', 'user', 'auth', 'status', '--text'], cwd=work, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30,
                                  creationflags=HIDE).stdout if method == 'oauth_token' else b''
            said = [line.strip() for line in said.decode('utf-8', 'replace').splitlines()]
            token = LONG in said and not info.get('apiKeySource') and not any(line.startswith(ELSEWHERE) for line in said)
        except (OSError, ValueError, AttributeError, subprocess.SubprocessError, Stop):
            return False, 'Claude Code 起不来，查不到它的登录状态'
        if not logged:
            return False, 'Claude Code 还没有登录' + (f'。安全隔离开着，隔离里要另外登录，软件里没有登录入口：到{lowbox.WHERE}把安全隔离关掉，就能用你原来的登录' if moved else '')
        if (method != 'claude.ai' and not token) or provider != 'firstParty':
            return False, 'Claude Code 现在登录的是按用量收费的 API Key 或云平台账号，不是 Claude 订阅，软件不用它'   # the method's own name helps nobody here
        who = next((str(info[k]) for k in ('accountUuid', 'orgId', 'email') if info.get(k)), '') or token and 'token:' + (env.get('CLAUDE_CODE_OAUTH_TOKEN') or str(self.home()))   # which login this is, kept only as a digest
        self.account = 'acct-' + hashlib.sha256(who.encode('utf-8')).hexdigest()[:12] if who else None
        self.plan = info.get('subscriptionType')
        return True, f'用你的 Claude 订阅（{info.get("subscriptionType") or "档位看不出"}）的额度'

    def usable(self):
        return self.auth()

    def words(self, text):
        return (json.dumps(dict(type='user', message=dict(role='user', content=text)), ensure_ascii=False) + '\n').encode('utf-8')

    def over(self):
        return self.result is not None

    def models(self):   # it lists none without asking a model; these names always mean its newest of each
        return [dict(id='sonnet', title='Sonnet（最新）'), dict(id='opus', title='Opus（最新）'), dict(id='haiku', title='Haiku（最新）')]   # the first is what a new user's team gets (tools/onboard.py seats): Sonnet; Opus stays on the list to pick

    def sees_images(self, model):
        return True

    def efforts(self, model):
        return list(EFFORTS)

    def canon_of(self, name, args):
        canon = self.canon.get(name)
        return 'read_image' if canon == 'read' and str(args.get('file_path', '')).lower().endswith(IMAGES) else canon

    def prepare(self, record):
        self.extra = Path(record) / 'claude_append.txt'   # a file: a .cmd stand-in for the program would mangle these words on a command line
        self.extra.write_text('\n\n'.join(p for p in (HERE, self.persona) if p), encoding='utf-8')
        if sys.platform == 'darwin':   # see own_python: a file of the user's own is read first
            theirs = shlex.quote(os.environ.get('CLAUDE_ENV_FILE') or '')
            self.extra.with_name('claude_path.sh').write_text(f'[ -f {theirs} ] && . {theirs}\nexport PATH={shlex.quote(str(Path(sys.executable).parent))}:"$PATH"\n', encoding='utf-8')

    def before(self, work):
        """Every turn, in its folder: a key added since, or a project setting there, must not start billing; nor an extra-usage switch near the end."""
        ok, why = self.auth(work)
        if not ok:
            raise Stop(f'{why}。{self.fix}。')
        mine = lambda x: bool(self.account) and x.get('account') == self.account   # noqa: E731  only what this very login reported
        w = next((x for x in (self.window_seen, user_file(LIMITS, {})) if isinstance(x, dict) and mine(x)), {})   # after a restart: what it said last time
        fresh = lambda x: not isinstance(x.get('resetsAt'), (int, float)) or x['resetsAt'] > time.time()   # noqa: E731  a window past its reset says nothing
        spans = [v for v in [*(w.get('unifiedWindows') or {}).values(), w] if isinstance(v, dict) and 'utilization' in v and fresh(v)]
        used = max([v.get('utilization') or 0 for v in spans] or [0])
        if w.get('overageStatus') in ('allowed', 'allowed_warning') and (w.get('status') not in (None, 'allowed') and fresh(w) or used >= 0.95):
            reset = w.get('resetsAt')
            raise Stop(NEAR.format(how=f'用了 {round(used * 100)}%' if used else '到上限', when=f' {time.strftime("%m-%d %H:%M", time.localtime(reset))} ' if isinstance(reset, (int, float)) else ''), resets=reset if isinstance(reset, (int, float)) else 0)

    def lost(self, session):
        return session.replace('-', '').isalnum() and not any(self.home().glob(f'projects/*/{session}.jsonl'))

    def elsewhere(self):
        """Did the user point it at an address of their own in its settings file? What that one takes is not known here: it runs as they set it."""
        try:
            return bool((json.loads((self.home() / 'settings.json').read_text(encoding='utf-8-sig')).get('env') or {}).get('ANTHROPIC_BASE_URL'))
        except FileNotFoundError:
            return False
        except (OSError, ValueError, AttributeError, RecursionError):   # not known: left alone
            return True

    def thinking_by(self, model):   # mind() below
        return 'program' if self.elsewhere() else 'us'

    def mind(self, level=None):
        """Settings for the turn that keep its thinking on, whatever the user's own Claude Code is set to, at the level picked here, else at
        its model's own: a CLAUDE_CODE_EFFORT_LEVEL of theirs goes before --effort, so it is always said. Empty is as if it were not there (seen in
        the requests of 2.1.325); auto is not: an organization's limit on the level is skipped with it."""
        return {} if self.elsewhere() else dict(alwaysThinkingEnabled=True, env=dict(dict.fromkeys(STOPS_THINKING, ''), CLAUDE_CODE_EFFORT_LEVEL=level or ''))

    def pre_tool(self):
        """Settings for the turn: core/gate/before.py as its PreToolUse hook, so the fence turns a call down before it runs (a quick write or
        command used to be done before the desk, seeing the call, could stop the turn)."""
        return json.dumps(dict(hooks=dict(PreToolUse=[dict(matcher='*', hooks=[dict(type='command', command=pre_tool_hook())])]),
                               disableAllHooks=False), ensure_ascii=False)   # these settings come before the login folder's: its disableAllHooks no longer
        # turns the hook off (tried on claude 2.1.325 with a stand-in model)

    def argv(self, prompt, session, model):
        self.result, self.limit = None, None
        args = [*command(self.exe()), '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose', '--include-partial-messages', '--model', model, '--permission-mode', 'bypassPermissions',
                '--settings', json.dumps(dict(json.loads(self.pre_tool()), **self.mind(self.effort_for(model))), ensure_ascii=False), '--setting-sources', 'user', '--disallowed-tools', *self.off, *narrowed(self.name), 'mcp__xiaowei']   # no project or local settings:
        # a .claude/settings.local.json a member writes in the project with disableAllHooks dropped the hook (tried on claude 2.1.325); mcp__xiaowei: the software itself, put into the user's Claude Code (headless/link.py), never offered back to its members
        args += ['Write', 'Edit', 'MultiEdit', 'NotebookEdit'] if getattr(self, 'read_only', False) else []   # a read-only seat: the file tools off too
        python, launcher, names, strict = self.mounts()   # the user's external tools through the launcher, in a file of this job's record
        self.mounted = names
        if (mine := self.extra and self.extra.with_name('claude_mcp.json')) and names:
            mine.write_text(json.dumps(dict(mcpServers={n: dict(command=python, args=[*launcher, n]) for n in names}), ensure_ascii=False), encoding='utf-8')
        args += (['--mcp-config', str(mine)] if mine and names else []) + ['--strict-mcp-config'] * strict   # strict: its own and a project's .mcp.json left out
        args += ['--effort', level] if (level := self.effort_for(model)) else []   # none set and no default to name: nothing, it sends its own
        return args + (['--append-system-prompt-file', str(self.extra)] if self.extra else []) + (['-r', session] if session else [])

    def parse(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return []
        kind, body = (msg.get('type'), msg.get('message')) if isinstance(msg, dict) else (None, None)
        out = []
        if kind == 'system' and msg.get('subtype') == 'compact_boundary':   # it says so itself: the opening words go out again
            out.append(dict(kind='compacted'))
        if kind == 'system' and msg.get('subtype') == 'init':
            if msg.get('apiKeySource') not in (None, 'none'):
                raise Stop(PAID_KEY.format(source=msg['apiKeySource'], fix=self.fix))
            if msg.get('fast_mode_state') == 'on':
                raise Stop(FAST)
            self.model = msg.get('model')
            out.append(dict(kind='session', id=msg.get('session_id')))
            if not self.told:
                self.told = True
                listed = [(str(m.get('name')), m.get('status')) for m in msg.get('mcp_servers') or [] if isinstance(m, dict)]
                down, mounted = [(n, s) for n, s in listed if s not in (None, 'connected', 'pending', 'disabled')], getattr(self, 'mounted', ())
                new = self.first_down([n for n, _ in down if n in mounted], [n for n, s in listed if s == 'connected']) if mounted else set()
                for ours in (True, False):   # the software's own told once while down; the user's own in Claude Code (claude.ai connectors too) the software cannot fix: the record only
                    these = [(n, s) for n, s in down if (n in mounted) == ours]
                    out += [dict(kind='condition', live=any(n in new for n, _ in these), text=CARRIES[ours].format(names='、'.join(n for n, _ in these), login='，可能要重新登录' * any(s == 'needs-auth' for _, s in these)))] * bool(these)
        elif kind == 'assistant' and isinstance(body, dict):
            if msg.get('error') == 'rate_limit':
                self.limit = body
            nested = bool(msg.get('parent_tool_use_id'))
            if nested and not self.forked:
                self.forked = True
                out.append(dict(kind='condition', live=True, text=FORKED))
            for block in [b for b in body.get('content') or [] if isinstance(b, dict)]:
                if block.get('type') == 'text' and block.get('text') and not nested:
                    out.append(dict(kind='say', text=block['text']))
                elif block.get('type') == 'tool_use':
                    args = block.get('input') if isinstance(block.get('input'), dict) else {}
                    self.calls[block.get('id')] = self.canon_of(block.get('name'), args)
                    out.append(dict(kind='tool', id=block.get('id'), name=block.get('name'), args=args))
            usage = body.get('usage')
            if isinstance(usage, dict) and body.get('id') not in self.billed:   # one message can come in several pieces, each with its usage
                self.billed.add(body.get('id'))
                out.append(dict(kind='usage', model=body.get('model'), input=usage.get('input_tokens', 0),   # its output so far is a first count only
                                cache_read=usage.get('cache_read_input_tokens', 0), cache_write=usage.get('cache_creation_input_tokens', 0),
                                scope='request', source='stream'))
        elif kind == 'user' and isinstance(body, dict) and isinstance(body.get('content'), list):
            for block in [b for b in body['content'] if isinstance(b, dict) and b.get('type') == 'tool_result']:
                content, ok = block.get('content'), block.get('is_error') is not True
                parts = content if isinstance(content, list) else [dict(type='text', text=str(content or ''))]
                if self.calls.get(block.get('tool_use_id')) == 'read_image':   # an image read that came back as words did not show the picture
                    ok = ok and any(isinstance(p, dict) and p.get('type') == 'image' for p in parts)
                text = ' '.join(str(p.get('text', '')) for p in parts if isinstance(p, dict))
                out.append(dict(kind='tool_end', id=block.get('tool_use_id'), ok=ok, text=text[:2000]))
        elif kind == 'stream_event' and not msg.get('parent_tool_use_id'):   # its words as they come; thinking and a sub-agent's are not said to anyone
            event = msg['event'] if isinstance(msg.get('event'), dict) else {}
            delta, block = event.get('delta') or {}, event.get('content_block') or {}
            if event.get('type') == 'content_block_start' and isinstance(block, dict) and block.get('type') == 'text':   # a new piece, after a retry too
                out.append(dict(kind='saying', text='', start=True))
            elif isinstance(delta, dict) and delta.get('type') == 'text_delta' and delta.get('text'):
                out.append(dict(kind='saying', text=delta['text']))
        elif kind == 'rate_limit_event' and isinstance(msg.get('rate_limit_info'), dict):
            self.window = msg['rate_limit_info']
            self.window_seen.clear()
            self.window_seen.update(self.window, account=self.account, subscription=self.plan)   # whose it is, as the login checked before this turn says
            try:   # one file replaced whole: a reader never sees half of it
                user_dir().mkdir(parents=True, exist_ok=True)
                (user_dir() / f'{LIMITS}.{os.getpid()}.tmp').write_text(json.dumps(dict(self.window_seen, observed_at=time.time())), encoding='utf-8')
                os.replace(user_dir() / f'{LIMITS}.{os.getpid()}.tmp', user_dir() / LIMITS)   # one name per process: two desks never share it
            except OSError:   # a reader holding it: the next report tries again
                pass
            if self.window.get('isUsingOverage'):
                raise Stop(OVERAGE)
        elif kind == 'result':
            self.result = msg
            if msg.get('fast_mode_state') == 'on':
                raise Stop(FAST)
            if isinstance(msg.get('usage'), dict):   # the whole turn's output, which the steps above never had in full
                out.append(dict(kind='usage', model=self.model, output=msg['usage'].get('output_tokens', 0), scope='turn', source='result'))
        return out

    def judge(self, session, started):
        """From the turn's closing record. A quota hit comes as a reply too ("You've hit your limit"), so the record decides, not the words."""
        r = self.result
        if self.limit is not None or self.window.get('status') == 'rejected' or (r or {}).get('api_error_status') == 429:
            words = (r or {}).get('result') or ''.join(b.get('text', '') for b in (self.limit or {}).get('content') or [] if isinstance(b, dict))
            reset = self.window.get('resetsAt')
            when = f'；约 {time.strftime("%m-%d %H:%M", time.localtime(reset))} 恢复' if isinstance(reset, (int, float)) else ''
            return 'quota', QUOTA.format(text=(words or '它没说什么时候恢复')[:300]) + when
        if r is None:
            return 'channel', 'Claude Code 没有给出这次的结束记录，不能确认它做完了' if session else 'Claude Code 没有报回对话编号，可能没有启动成功'
        if r.get('is_error') or r.get('subtype') != 'success':
            return 'channel', f'Claude Code 报错：{str(r.get("result") or r.get("subtype"))[:500]}'
        return ('cut', '') if r.get('stop_reason') == 'max_tokens' else None

    def finish(self, session, started):
        """Who else spent the subscription this time, by its own closing record; and sessions begun in the same folder meanwhile."""
        r, out = self.result or {}, []
        others = [m for m in r.get('modelUsage') or {} if m != self.model]
        if others:
            out.append(dict(kind='condition', live=True, text=OTHERS.format(n=len(others))))   # how many, never their English names
        if (r.get('subagent_stats') or {}).get('spawned'):
            out.append(dict(kind='condition', live=True, text=SUBS.format(n=r['subagent_stats']['spawned'])))
        mine = next(iter(self.home().glob(f'projects/*/{session}.jsonl')), None) if session and session.replace('-', '').isalnum() else None
        strays = sorted(p.stem for p in mine.parent.glob('*.jsonl') if p.stem != session and p.stat().st_ctime >= started - 0.05
                        and folder_of(p) == folder_of(mine)) if mine else []   # folders that differ only in non-ASCII letters share one place
        return out + ([dict(kind='sessions', others=strays)] if strays else [])

    def conditions(self, work=None):
        home, out = self.home(), [SPEND]
        if (home / 'CLAUDE.md').is_file():
            out.append(f'你 Claude 全局目录里的 CLAUDE.md（{(home / "CLAUDE.md").stat().st_size} 字节）和自动记忆每次都会带上。'
                       '里面要是有和软件说明冲突的干活方式（比如只派活不动手），软件另外跟它说了以软件的说明为准；做法上的规矩照样管用。')
        sdir = home.joinpath('skills')
        if skills := sum(1 for _ in sdir.glob('*/SKILL.md')):
            out.append(f'全局技能目录 {sdir} 里有 {skills} 份技能，插件里的另算；用哪些由 Claude Code 自己决定。')
        try:
            off = '、'.join(narrowed(self.name)) or '没有'
        except Stop as why:
            off = str(why)
        out += [self.mcp_told('Claude Code'), MENU.format(file=user_dir() / NARROW, off=off)]
        out.append('Claude Code 在软件里运行时所有操作自动放行；命令行工具仍能运行别的程序，不是系统沙箱。你在 Claude Code 里配的 hooks 和插件照常运行。')
        return out
