"""Bind the routed driver to the user store, without making core import shell or tools."""
import hashlib
import json
import secrets
import os
from pathlib import Path
import shlex
import sys
import time

from core.bases.base import Stop
from core.bases.claude import Claude
from core.bases.claude_route import RouteBase
from shell.routes_store import RouteStore
from tools.key_helper import KeyPipe, handed_by, key_digest, process_table
from tools.routes_loader import model_info

HELPER = Path(__file__).resolve().with_name('key_helper.py')
HELPER_TTL = str(24 * 3600 * 1000)   # ms Claude Code keeps what its apiKeyHelper gave: longer than any turn
REMOVE = ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'NO_PROXY', 'NODE_EXTRA_CA_CERTS', 'NODE_OPTIONS',
          'SSL_CERT_FILE', 'SSL_CERT_DIR', 'AWS_CA_BUNDLE', 'NODE_TLS_REJECT_UNAUTHORIZED')
PREFIXES = ('ANTHROPIC_', 'CLAUDE_CODE_', 'CLAUDECODE')
KEEP = ('CLAUDE_CODE_DISABLE_ADVISOR_TOOL', 'CLAUDE_CODE_DISABLE_FAST_MODE')
# Claude Code hands its --effort on to whatever address it is given (output_config.effort, tried against a stand-in vendor), and with none
# it sends high. Only a vendor known to take a level gets it: DeepSeek's Anthropic address takes low, high and max (the list in its own
# harness, dsh-llm-deepseek, for that address); another vendor's is not known, so its seats are given none.
VENDOR_EFFORTS = {'deepseek-api': ('low', 'high', 'max')}


def helper_command(vault, slot, nonce, digest, pipe=None):
    args = [sys.executable, '-I', '-B', str(HELPER), *(['--pipe', pipe] if pipe else ['--read', vault.scope, slot, '--nonce', nonce, '--digest', digest])]
    if os.name != 'nt':
        return shlex.join(args)
    if any(any(ch in arg for ch in '%!\r\n"') for arg in args):
        raise Stop('安装位置含有凭据助手无法安全读取的字符。')
    # The CLI wraps the command for cmd /s /c. Quote each path once here.
    return f'''"{args[0]}" -I -B "{args[3]}" {' '.join(args[4:])}'''


class ClaudeRoute(RouteBase, Claude):
    name, title = 'claude_route', '订阅接入'
    fix = '安装 Claude Code，再到「订阅接入」保存你的 API Key'
    key_sources = ('apiKeyHelper',)
    mcp = True

    def __init__(self, store=None):
        super().__init__()
        self.store = store
        self.route = self.expected_binding = None
        self.secret, self.partial = None, ''
        self.pipe, self.child = None, None   # this turn's key pipe and the Claude Code process it hands the key to

    def _store(self):
        if self.store is None:
            self.store = RouteStore()
        return self.store

    def resolve_route(self, selector):
        try:
            return self._store().resolve(self.name, selector)
        except (OSError, ValueError) as error:
            message = str(error) if isinstance(error, ValueError) else '订阅配置或凭据读不出来。'
            raise Stop(message) from None

    @staticmethod
    def binding(route):
        parts = [route[k] for k in ('id', 'preset_id', 'endpoint')]
        return hashlib.sha256(json.dumps(parts).encode('utf-8')).hexdigest()

    def session_key(self, model):
        try:
            self.expected_binding = self.binding(self.resolve_route(model))
        except Stop:
            self.expected_binding = 'unavailable'
        return self.expected_binding

    def routed(self, model):
        """The route `model` names: the one this turn runs on when it is that one's model (argv hands Claude.argv the vendor's model), else looked up."""
        if self.route and model == self.route.get('model'):
            return self.route
        try:
            return self.resolve_route(model)
        except Stop:
            return None

    def efforts(self, model):
        return list(VENDOR_EFFORTS.get((self.routed(model) or {}).get('preset_id'), ()))

    def effort_now(self, model):
        return 'high' if self.efforts(model) else None

    def preflight(self, model):
        super().preflight(model)
        if self.expected_binding is not None and self.binding(self.route) != self.expected_binding:
            raise Stop('订阅线路刚刚发生变化，请重新发消息。')
        try:
            self.secret = self._store().vault.read(self.route['slot'])
        except (OSError, ValueError):
            raise Stop('订阅凭据读不出来。') from None
        if not self.secret:
            raise Stop('请先在「订阅接入」保存 API Key。')

    def parse(self, line):
        key = self.secret
        if key is None:
            return super().parse(line)

        def redact(value):
            if isinstance(value, str):
                return value.replace(key, '***')
            if isinstance(value, list):
                return [redact(item) for item in value]
            if isinstance(value, dict):
                return {redact(k): redact(v) for k, v in value.items()}
            return value

        try:
            msg = json.loads(line)
        except ValueError:
            return []
        events = super().parse(json.dumps(redact(msg)))
        for event in events:
            if event['kind'] == 'saying':
                if event.get('start'):
                    self.partial = ''
                chunk = redact(self.partial + event['text'])
                hold = min(len(key) - 1, len(chunk))
                while hold and not key.startswith(chunk[-hold:]):
                    hold -= 1
                self.partial = chunk[-hold:] if hold else ''
                event['text'] = chunk[:len(chunk) - hold]
            elif event['kind'] == 'say':
                self.partial = ''
        return [dict(redact(event), kind=event['kind']) for event in events]

    def route_env(self):
        unset = {key: None for key in os.environ if key.upper() in REMOVE or
                 (key.upper().startswith(PREFIXES) and key.upper() not in KEEP)}
        home = str(self._store().folder / '运行' / '订阅程序')
        return {**unset, **dict.fromkeys(REMOVE), 'CLAUDE_CONFIG_DIR': home, 'DISABLE_TELEMETRY': '1',
                'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1', 'CLAUDE_CODE_DISABLE_FAST_MODE': '1'}

    def route_flags(self, route, args):
        model = route['model']
        env = {f'ANTHROPIC_DEFAULT_{name}_MODEL': model for name in ('FABLE', 'OPUS', 'SONNET', 'HAIKU')}
        env.update(ANTHROPIC_BASE_URL=route['endpoint'], ANTHROPIC_MODEL=model,
                   CLAUDE_CODE_SUBAGENT_MODEL=model, ANTHROPIC_SMALL_FAST_MODEL=model,
                   CLAUDE_CODE_API_KEY_HELPER_TTL_MS=HELPER_TTL)   # asked once a turn: the pipe that answers is gone after the first answer
        nonce = secrets.token_hex(16)
        if os.name == 'nt':   # the key over this turn's pipe, to the helper Claude Code itself runs; nothing replayable on its command line
            self.close_pipe()
            self.pipe = KeyPipe(self.secret, self.handed)
        helper = helper_command(self._store().vault, route['slot'], nonce, key_digest(nonce, self.secret), self.pipe and self.pipe.name)
        settings = dict(env=env, apiKeyHelper=helper, **json.loads(self.pre_tool()))   # only the software's own hook: --setting-sources '' keeps the user's out
        strict = [] if '--strict-mcp-config' in args else ['--strict-mcp-config']
        return ['--setting-sources', '', '--settings', json.dumps(settings), *strict]

    def spawned(self, proc):
        self.child = proc.pid

    def handed(self, client):
        end = time.monotonic() + 2
        while self.child is None and time.monotonic() < end:   # the helper may ask a moment before spawn() returned here
            time.sleep(0.02)
        return self.child is not None and handed_by(client, self.child, process_table())

    def close_pipe(self):
        pipe, self.pipe, self.child = self.pipe, None, None
        pipe and pipe.close()

    def is_quota(self, msg):
        if msg.get('error') == 'rate_limit' or msg.get('api_error_status') == 429:
            return True
        channel = (self.route or {}).get('channel') or {}
        codes = self._store().presets.get((self.route or {}).get('preset_id'), {}).get('errors', {}) if channel else {}
        error = msg.get('error') if isinstance(msg.get('error'), dict) else {}
        return codes.get(str(error.get('code'))) == 'quota'

    def home(self):
        return self._store().folder / '运行' / '订阅程序'

    def usable(self):
        if os.environ.get('CREATOR_FAKE_ONLY') == '1':
            return False, '当前只运行离线测试。'
        if not self.exe():
            return False, '这台电脑上没装 Claude Code。'
        return (True, '用你接好的订阅，第一次干活时才知道额度够不够。') if self.models() else (None, '请在「订阅接入」选择已启用的订阅。')   #

    def models(self):
        return [dict(id=row['selector'], title=f"{row['name']} · {row['model']}")
                for row in self._store().list() if row['enabled'] and row['has_key']]

    def model_capabilities(self, model):
        try:
            route = self.resolve_route(model)
        except Stop:
            return None
        return model_info(route['model'], preset=self._store().presets.get(route['preset_id']))['caps']

    def sees_images(self, model):
        return (self.model_capabilities(model) or {}).get('image')

    def finish(self, session, started):
        return []

    def conditions(self, work=None):
        return ['每轮开工前会检查订阅是否启用、是否已保存 API Key。', self.mcp_told('订阅接入')]

    def turn(self, prompt, session, *args, **kwargs):
        if os.environ.get('CREATOR_FAKE_ONLY') == '1':
            return dict(session=session, verdict='blocked', detail='当前只运行离线测试。', reply='')
        try:
            result = super().turn(prompt, session, *args, **kwargs)
        finally:
            self.secret, self.partial = None, ''
            self.close_pipe()
        if result['verdict'] in ('channel', 'empty'):
            result['detail'] = '订阅未能完成这一轮。' if result['verdict'] == 'channel' else ''
        return result
