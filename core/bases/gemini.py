"""Translate the CLI's JSON lines. The shared loop owns stdin and process termination."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import time

from .base import Base, Stop, command, pre_tool_hook, user_dir, windows_hook

HOME_ENV_ALLOW = frozenset((
    'GEMINI_API_KEY', 'GOOGLE_API_KEY', 'GOOGLE_GENAI_USE_VERTEXAI', 'GOOGLE_GENAI_USE_GCA',
    'GOOGLE_CLOUD_PROJECT', 'GOOGLE_CLOUD_LOCATION', 'GOOGLE_GEMINI_BASE_URL',
    'GOOGLE_VERTEX_BASE_URL', 'GOOGLE_APPLICATION_CREDENTIALS', 'GEMINI_CLI_USE_COMPUTE_ADC',
    'CLOUD_SHELL', 'GEMINI_CLI_AUTH_OVERRIDE',
))
ENV_LINE = re.compile(r'^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$')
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


def _env_keys(path):
    """Variable flags from a single user home .env file (never stores or returns secret values).
    Returns ({key: 'true'|'set'|''|override_name}, [bad_keys])."""
    flags, bad = {}, []
    for raw in path.read_text(encoding='utf-8-sig').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        m = ENV_LINE.match(line)
        if not m:
            bad.append('语法无法识别')
            continue
        key, val = m.group(1), m.group(2).strip().strip('"\'')
        if key not in HOME_ENV_ALLOW:
            bad.append(key)
        elif key == 'GEMINI_CLI_AUTH_OVERRIDE':
            flags[key] = val
        else:
            flags[key] = 'true' if val == 'true' else ('set' if val else '')
    return flags, bad


def _effective_flag(key, env_file_flags):
    """Process os.environ always wins over .env file (matches dotenv / Gemini CLI 0.64 settings.ts)."""
    if key in os.environ:
        raw = os.environ[key]
        if key == 'GEMINI_CLI_AUTH_OVERRIDE':
            return raw.strip()
        return 'true' if raw == 'true' else ('set' if raw.strip() else '')
    return (env_file_flags or {}).get(key, '')


def auth_type_from_env(extra=None):
    """Matches Gemini CLI 0.64's getAuthTypeFromEnv() + validateAuthMethod() precedence without storing secrets."""
    has = lambda k: bool(_effective_flag(k, extra))   # noqa: E731
    is_true = lambda k: _effective_flag(k, extra) == 'true'   # noqa: E731
    if is_true('GOOGLE_GENAI_USE_GCA'):
        return 'oauth-personal'
    if is_true('GOOGLE_GENAI_USE_VERTEXAI'):
        if (has('GOOGLE_CLOUD_PROJECT') and has('GOOGLE_CLOUD_LOCATION')) or has('GOOGLE_API_KEY'):
            return 'vertex-ai'
        return None
    if has('GOOGLE_GEMINI_BASE_URL'):
        return 'gateway'
    if has('GEMINI_API_KEY'):
        return 'gemini-api-key'
    if is_true('CLOUD_SHELL') or is_true('GEMINI_CLI_USE_COMPUTE_ADC'):
        return 'compute-default-credentials'
    return None


def configured_auth_type(home):
    """Reads only security.auth.selectedType from ~/.gemini/settings.json (never keys or credentials)."""
    try:
        data = json.loads((Path(home) / '.gemini' / 'settings.json').read_text(encoding='utf-8-sig'))
        selected = ((data.get('security') or {}).get('auth') or {}).get('selectedType') if isinstance(data, dict) else None
        return selected.strip() if isinstance(selected, str) and selected.strip() else None
    except (OSError, ValueError, AttributeError, UnicodeError):
        return None


def _pick_home_env(home):
    """Gemini CLI 0.64 findEnvFile() loads at most ONE home .env: ~/.gemini/.env first, else ~/.env."""
    home = Path(home)
    for label, candidate in (('~/.gemini/.env', home / '.gemini' / '.env'), ('~/.env', home / '.env')):
        if candidate.is_file():
            return label, candidate
    return None, None


def resolve_auth(home):
    """Effective Gemini CLI auth type, readiness, and billing: (kind, ready, billing_or_err).
    Matches Gemini CLI 0.64: GEMINI_CLI_AUTH_OVERRIDE || settings.selectedType || getAuthTypeFromEnv()."""
    home = Path(home)
    home_flags = {}
    label, chosen = _pick_home_env(home)
    if chosen is not None:
        try:
            home_flags, _ = _env_keys(chosen)
        except UnicodeError:
            return 'bad-env', False, f'无法按 UTF-8 读取 {label}，请改为 UTF-8 编码后再试。'
        except OSError:
            pass
    override = _effective_flag('GEMINI_CLI_AUTH_OVERRIDE', home_flags)
    kind = override or configured_auth_type(home) or auth_type_from_env(home_flags)
    has_oauth = (home / '.gemini' / 'oauth_creds.json').is_file()
    if kind is None:
        return ('oauth-implicit', True, 'unknown') if has_oauth else (None, False, None)
    if kind == 'oauth-personal':
        ok = has_oauth or _effective_flag('GOOGLE_GENAI_USE_GCA', home_flags) == 'true'
        return 'oauth-personal', ok, ('subscription' if ok else None)
    return kind, True, 'metered'


class Gemini(Base):
    name, title = 'gemini', 'Gemini 命令行版'
    fix = '安装 Gemini CLI，用 Google 账号登录或配置你自己的 API Key。'
    own = ('~/.gemini',)
    hears = mcp = streams = stdin_prompt = True
    fading = True   # Google is moving its users to Antigravity: advised last
    canon = dict(read_file='read', write_file='write', replace='write', run_shell_command='shell')
    delegates = ('delegate_to_agent',)

    def __init__(self):
        self.settings = self.mcp_servers = self.strict_names = self.billing = None
        self.pending = []
        self.model, self.result, self.error = None, None, ''

    def exe(self):
        return os.environ.get('CREATOR_GEMINI') or shutil.which('gemini')

    def home(self):
        return Path(os.environ.get('GEMINI_CLI_HOME') or Path.home()).resolve()

    def usable(self):
        if os.environ.get('CREATOR_FAKE_ONLY') == '1':
            self.billing = None
            return False, '当前只运行离线测试。'
        if not (exe := self.exe()) or os.path.isabs(exe) and not os.path.exists(exe):   # a path given for it that leads nowhere is no program
            self.billing = None
            return False, '这台电脑上没装 Gemini CLI。'
        kind, ready, bill = resolve_auth(self.home())
        if kind == 'bad-env':
            self.billing = None
            return False, bill
        if not ready:
            self.billing = None
            return False, 'Gemini CLI 还没有登录或配置 API Key。'
        if kind in ('oauth-personal', 'oauth-implicit'):
            self.billing = bill
            if self.refused():
                self.fix = f'{SWITCH}。'
                return False, GONE
            return None, '已找到 Google 登录记录，登录状态在开工时确认。'
        self.billing = 'metered'
        return None, '已检测到你配置的 Gemini API Key 或云平台账号，状态在开工时确认。'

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
                (p / '.env').exists() or (p / '.gemini' / '.env').exists() for p in ({folder, *folder.parents} - {home})):
            raise Stop('发现 Gemini CLI 会自动读取的本地配置，请移到项目外再试。')
        for label, env_file in (('~/.env', home / '.env'), ('~/.gemini/.env', home / '.gemini' / '.env')):
            if not env_file.exists():
                continue
            try:
                _, bad = _env_keys(env_file)
            except UnicodeError as error:
                raise Stop(f'无法按 UTF-8 读取 {label}，请改为 UTF-8 编码后再试。') from error
            except OSError as error:
                raise Stop(f'无法读取 {label}（{str(error)[:80]}），请检查后再试。') from error
            if bad:
                raise Stop(f'发现 {label} 里包含登录以外的配置项（{", ".join(bad[:3])}），请先移走或注释后再试。')

    def kept_env(self):
        return tuple(HOME_ENV_ALLOW)

    def canon_of(self, name, args):
        if name == 'read_file' and str(args.get('file_path', '')).lower().endswith(IMAGE):
            return 'read_image'
        return self.canon.get(name)

    def env(self):
        env = dict.fromkeys(('GEMINI_SANDBOX', 'GEMINI_MODEL', 'GEMINI_CLI_SYSTEM_DEFAULTS_PATH', 'NODE_OPTIONS'))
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
        args = [*command(self.exe()), '-p', '', '--output-format', 'stream-json', '--approval-mode', 'yolo',
                '--skip-trust']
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
            return self._flush() + [dict(kind='tool', id=msg['tool_id'], name=msg['tool_name'],
                                         args=args if isinstance(args, dict) else {})]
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

    def finish(self, session, started):
        return self._flush()
