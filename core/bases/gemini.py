"""Translate the CLI's JSON lines. The shared loop owns stdin and process termination."""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

from .base import Base, Stop, command, plainly, pre_tool_hook, user_dir, windows_hook, which

PAID = ('GEMINI_API_KEY', 'GOOGLE_API_KEY', 'GOOGLE_GENAI_USE_VERTEXAI', 'GOOGLE_GENAI_USE_GCA',
        'GOOGLE_APPLICATION_CREDENTIALS', 'GOOGLE_CLOUD_PROJECT', 'GOOGLE_CLOUD_LOCATION',
        'GOOGLE_GEMINI_BASE_URL', 'GOOGLE_VERTEX_BASE_URL', 'CODE_ASSIST_ENDPOINT', 'CLOUD_SHELL')
IMAGE = ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp', '.heic', '.heif')
SESSION = re.compile(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\Z', re.I)
QUOTA = re.compile(r'\b(?:429|resource.exhausted|quota|rate.limit|terminalquotaerror)\b', re.I)
CUT = re.compile(r'\b(?:max.tokens(?:.exceeded)?|(?:maximum|the) output token limit)\b', re.I)
SERVER = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_-]{0,63}\Z')
TIER = re.compile(r'IneligibleTierError|UNSUPPORTED_CLIENT|no longer supported for Gemini Code Assist', re.I)   # Google refusing the account's tier: it says so on stderr, stdout stays empty
REFUSED, REFUSED_FOR = '不能用的程序.json', 86400   # in the user's folder: what was refused for the account that was logged in, and how long it is believed
SWITCH = '改用 Antigravity（装好 Antigravity CLI 并登录就行）或别的 AI'
GONE = f'Gemini CLI 在这台电脑上用不了：Google 不再让个人账号用它。{SWITCH}。'
SAY = f'这位成员用的 Gemini CLI 现在用不了：Google 不再让个人账号用它。点它工牌上的齿轮，{SWITCH}，再说一遍。'


class Gemini(Base):
    name, title = 'gemini', 'Gemini 命令行版'
    fix = '安装 Gemini CLI，再用 Google 账号登录。'
    own = ('~/.gemini',)
    hears = mcp = streams = stdin_prompt = True
    fading, holds_read_only = True, False   # Google is moving its users to Antigravity: advised last, and what holds a turn to reading here could not be tried
    canon = dict(read_file='read', write_file='write', replace='write', run_shell_command='shell')
    delegates = ('delegate_to_agent',)

    def __init__(self):
        self.settings = self.mcp_servers = self.strict_names = None
        self.pending = []
        self.model, self.result, self.error = None, None, ''

    def exe(self):
        return os.environ.get('CREATOR_GEMINI') or which('gemini')

    def home(self):
        return Path(os.environ.get('GEMINI_CLI_HOME') or Path.home()).resolve()

    def usable(self):
        if os.environ.get('CREATOR_FAKE_ONLY') == '1':
            return False, '当前只运行离线测试。'
        if not (exe := self.exe()) or os.path.isabs(exe) and not os.path.exists(exe):   # a path given for it that leads nowhere is no program
            return False, '这台电脑上没装 Gemini CLI。'
        if not (self.home() / '.gemini' / 'oauth_creds.json').is_file():
            return False, 'Gemini CLI 还没有用 Google 账号登录。'
        if self.refused():
            self.fix = f'{SWITCH}。'
            return False, GONE
        return None, '已找到 Google 登录记录，登录状态在开工时确认。'

    def who(self):   # which account is logged in, as a hash: the same account tried again a day later, another one at once
        try:
            return hashlib.sha1(str(json.loads((self.home() / '.gemini' / 'google_accounts.json').read_text(encoding='utf-8-sig')).get('active')).encode()).hexdigest()[:12]
        except (OSError, ValueError, AttributeError):
            return ''

    def refused(self):   # the software's own note, not a setting of the user's: one that cannot be read is no note
        try:
            file = user_dir() / REFUSED
            mark = json.loads(file.read_text(encoding='utf-8'))['gemini']
            return 0 <= time.time() - mark['at'] < REFUSED_FOR and mark['who'] == self.who()
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def refuse(self):
        try:
            file = user_dir() / REFUSED
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps(dict(gemini=dict(at=time.time(), who=self.who()))), encoding='utf-8')
        except OSError:
            pass

    def models(self):
        return [dict(id='auto', title='由 Gemini CLI 选择')]

    def sees_images(self, model):
        return True

    def before(self, work):
        if not self.settings:
            raise Stop('请从软件的 Gemini CLI 入口开工。')
        ok, why = self.usable()
        if ok is False:
            raise Stop(why)
        self.ready_for(work)
        py, launcher, names, strict = self.mounts()
        servers = self.mcp_servers if self.mcp_servers is not None else {n: dict(command=py, args=[*launcher, n]) for n in names}
        if not isinstance(servers, dict) or not all(isinstance(n, str) and SERVER.fullmatch(n) and isinstance(s, dict)
                and s.keys() == {'command', 'args'} for n, s in servers.items()):
            raise Stop('外部工具的启动配置无效。')
        self.strict_names = list(servers) if strict or self.mcp_servers is not None else None
        self.settings.write_text(json.dumps(self.config(servers, self.strict_names is not None)), encoding='utf-8')

    def ready_for(self, work):
        folder, home = Path(work).resolve(), self.home()
        if (folder != home and (folder / '.gemini').exists()) or any(
                (p / '.env').exists() or (p / '.gemini' / '.env').exists() for p in {folder, *folder.parents, home}):
            raise Stop('发现 Gemini CLI 会自动读取的本地配置，请移到项目外再试。')

    def canon_of(self, name, args):
        if name == 'read_file' and str(args.get('file_path', '')).lower().endswith(IMAGE):
            return 'read_image'
        return self.canon.get(name)

    def env(self):
        env = dict.fromkeys((*PAID, 'GEMINI_SANDBOX', 'GEMINI_MODEL', 'GEMINI_CLI_SYSTEM_DEFAULTS_PATH', 'NODE_OPTIONS'))
        env['GEMINI_CLI_SYSTEM_SETTINGS_PATH'] = str(self.settings) if self.settings else None
        return env

    def conditions(self, work=None):
        if work is not None:
            self.dir = str(work)
        return [self.mcp_told("~/.gemini")]

    def config(self, servers=None, strict=True):
        return dict(
            admin={'extensions': {'enabled': False}, 'mcp': {'enabled': bool(servers) or not strict}},
            mcp={'serverCommand': ''}, privacy={'usageStatisticsEnabled': False},
            experimental={'enableAgents': False},
            security={'auth': {'selectedType': 'oauth-personal', 'enforcedType': 'oauth-personal'}},
            advanced={'ignoreLocalEnv': True}, telemetry={'enabled': False}, hooksConfig={'enabled': True},
            hooks={'BeforeTool': [{'matcher': '.*', 'hooks': [{'type': 'command', 'command': windows_hook(pre_tool_hook()) if os.name == 'nt' else pre_tool_hook()}]}]},   # the fence before a call runs (core/gate/before.py; exit 2 is its deny); through PowerShell on Windows. Not tried on a real Gemini CLI: judges_first stays false
            ide={'enabled': False}, tools={'exclude': list(self.delegates)},
            mcpServers=servers or {})

    def turn(self, *args, **kwargs):
        runtime = user_dir() / '运行'
        runtime.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='creator-stream-', dir=runtime) as folder:
            self.settings = Path(folder) / 'settings.json'
            try:
                result = super().turn(*args, **kwargs)
                if result['verdict'] in ('channel', 'empty'):
                    result['detail'] = 'Gemini CLI 未能完成这一轮。' if result['verdict'] == 'channel' else ''
                return result
            finally:
                self.settings, self.strict_names = None, None

    def argv(self, prompt, session, model):
        self.pending.clear()
        self.model, self.result, self.error = model, None, ''
        args = [*command(self.exe()), '-p', '', '--output-format', 'stream-json', '--approval-mode', 'yolo', '--skip-trust']
        if self.strict_names:
            args += ['--allowed-mcp-server-names', ','.join(self.strict_names)]
        if model:
            args += ['-m', model]
        if session:
            if not SESSION.fullmatch(session):
                raise Stop('Gemini CLI 的对话编号无效。')
            args += ['-r', session]
        return args

    def _flush(self):
        if not self.pending:
            return []
        text = ''.join(self.pending)
        self.pending.clear()
        return [dict(kind='say', text=text)]

    def parse(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return []
        if not isinstance(msg, dict):
            return []
        typ = msg.get('type')
        if typ == 'init':
            self.model = msg.get('model') or self.model
            sid = msg.get('session_id')
            return [dict(kind='session', id=sid)] if isinstance(sid, str) and SESSION.fullmatch(sid) else []
        if typ == 'message' and msg.get('role') == 'assistant' and isinstance(msg.get('content'), str) and msg['content']:
            text = msg['content']
            out = self._flush() if msg.get('delta') is not True else []
            start = not self.pending
            self.pending.append(text)
            return out + [dict(kind='saying', text=text, start=start)]
        if typ == 'tool_use' and all(isinstance(msg.get(key), str) for key in ('tool_id', 'tool_name')):
            args = msg.get('parameters')
            return self._flush() + [dict(kind='tool', id=msg['tool_id'], name=msg['tool_name'], args=args if isinstance(args, dict) else {})]
        if typ == 'tool_result' and isinstance(msg.get('tool_id'), str):
            error = msg.get('error')
            text = msg.get('output') or (error.get('message') if isinstance(error, dict) else '')
            return [dict(kind='tool_end', id=msg['tool_id'], ok=msg.get('status') == 'success', text=str(text or '')[:2000])]
        if typ == 'error':
            self.error = str(msg.get('message', ''))
        if typ == 'result':
            self.result = msg
            stats = msg.get('stats')
            out = self._flush()
            if isinstance(stats, dict):
                models = stats.get('models')
                usage = {k: v for k, v in models.items() if isinstance(v, dict)} if isinstance(models, dict) else {}
                for name, counts in (usage or {self.model: stats}).items():
                    out.append(dict(kind='usage', model=name, input=counts.get('input_tokens') or 0,
                                    output=counts.get('output_tokens') or 0, cache_read=counts.get('cached') or 0,
                                    cache_write=0, scope='turn', source='stream'))
            return out
        return []

    def judge(self, session, started):
        result = self.result or {}
        if result.get('status') == 'success' and not getattr(self, 'returncode', 0):
            return None
        error = f"{result.get('error', '')} {self.error}"
        if TIER.search(f'{error} {self.stderr}'):   # no sign of this in what it printed on stdout: it never got to a model
            self.refuse()
            return 'blocked', SAY
        if QUOTA.search(error):
            return 'quota', 'Gemini CLI 的额度用完了，或请求太频繁。'
        if CUT.search(error):
            return 'cut', 'Gemini CLI 的回复达到输出上限。'
        return 'channel', 'Gemini CLI 没有正常结束。'

    def told_why(self):
        return plainly((self.result or {}).get('error') or self.error)

    def finish(self, session, started):
        return self._flush()
