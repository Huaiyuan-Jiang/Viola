"""CodeBuddy Code (Tencent) in print mode: `codebuddy -p --input-format stream-json --output-format stream-json -y`,
the words on stdin as Claude Code takes them, resumed with `--resume <session>` and the model named again (without it a resumed run goes
back to its default model). Its lines are Claude Code's (system init, assistant, user tool results, result) plus a few of its own.

Its exit code is 0 for a bad key, a quota hit or a missing session alike (2.190.0): the closing result line (is_error
errors_info[].category) and an error line say what happened.
"""
import json
import os
import re
import subprocess
from pathlib import Path

from .base import HIDE, LOGIN, Base, Stop, command, plainly, which

IMAGES = ('.png', '.jpg', '.jpeg', '.gif', '.webp')


class CodeBuddy(Base):
    name, title = 'codebuddy', 'CodeBuddy Code'
    fix = '装好 CodeBuddy Code，再在引导里填 CodeBuddy 的 API Key'
    own = ('~/.codebuddy',)
    canon = dict(Read='read', Write='write', Edit='write', MultiEdit='write', NotebookEdit='write', Bash='shell', PowerShell='shell')
    stdin_prompt = True
    delegates = ('Agent', 'Task')
    helped = {}   # program path: what its --help lists, asked once
    mute = set()   # the ones that said nothing in time for the list of models: not waited for again there

    def __init__(self):
        self.result, self.error, self.calls, self.said = None, None, {}, False

    def exe(self):   # CREATOR_CODEBUDDY: the user's own path to it when it is not on PATH (and a stand-in for tests)
        return os.environ.get('CREATOR_CODEBUDDY') or which('codebuddy', 'cbc')

    def home(self):
        return Path(os.environ.get('CODEBUDDY_CONFIG_DIR') or Path.home() / '.codebuddy')

    def usable(self):
        return (None, LOGIN) if self.exe() else (False, '这台电脑上没装 CodeBuddy Code')

    def models(self):   # its own names; which ones an account may use shows at work
        return [dict(id=m, title=m) for m in ('default-model', 'glm-5.3', 'deepseek-v4.1-flash')]

    def words(self, text):
        return (json.dumps(dict(type='user', message=dict(role='user', content=text)), ensure_ascii=False) + '\n').encode('utf-8')

    def canon_of(self, name, args):
        canon = self.canon.get(name)
        return 'read_image' if canon == 'read' and str((args or {}).get('file_path', '')).lower().endswith(IMAGES) else canon

    def elsewhere(self):
        """Did the user give it an address or models of their own (CODEBUDDY_BASE_URL, models.json)? What those take is not known here: it runs as they set it."""
        return bool(os.environ.get('CODEBUDDY_BASE_URL')) or self.redirects(self.home()) or bool(self.dir) and self.away(self.dir)

    def away(self, folder):
        return self.redirects(Path(folder) / '.codebuddy')

    @staticmethod
    def redirects(folder):
        for name in ('settings.json', 'settings.local.json'):
            try:
                if 'CODEBUDDY_BASE_URL' in (folder / name).read_text(encoding='utf-8-sig'):
                    return True
            except FileNotFoundError:
                pass
            except (OSError, ValueError):
                return True
        return (folder / 'models.json').is_file()

    def thinking_by(self, model):   # flags() below
        if self.elsewhere():
            return 'program'
        if (takes := self.takes_settings(8)) is None:
            raise Stop('CodeBuddy Code 没说清它认哪些参数')   # effort_of(): not known now
        return 'us' if takes else 'program'

    def takes_settings(self, wait=60):
        """Does its --help list --settings? None when it could not say, and the next turn asks again."""
        if (exe := self.exe()) not in self.helped:
            if wait < 60 and exe in self.mute:
                return None
            try:
                done = subprocess.run([*command(exe), '--help'], capture_output=True, stdin=subprocess.DEVNULL, timeout=wait, creationflags=HIDE,
                                      env={k: v for k, v in {**os.environ, 'DISABLE_AUTOUPDATER': '1', **self.env()}.items() if v is not None})
                if done.returncode or not done.stdout.strip():
                    raise Stop('CodeBuddy Code 没答上来')
                self.helped[exe] = done.stdout.decode('utf-8', 'replace')
            except (OSError, subprocess.SubprocessError, Stop):
                self.mute.add(exe)
                return None
        return bool(re.search(r'(?<![\w-])--settings(?=[\s,=<]|$)', self.helped[exe]))

    def flags(self):
        """Its thinking on for this turn, over a user's or a project's settings file that has it off (2.191.3; a model without it is sent nothing).
        Off for one conversation is kept in its running process alone, so a resumed one has none."""
        return ['--settings', '{"alwaysThinkingEnabled": true}'] if not self.elsewhere() and self.takes_settings() else []

    def argv(self, prompt, session, model):
        self.result, self.error, self.calls, self.said = None, None, {}, False
        return [*command(self.exe()), '-p', '--input-format', 'stream-json', '--output-format', 'stream-json', '-y', '--permission-mode', 'bypassPermissions', *self.flags(),
                '--disallowedTools', *self.delegates, *(['--model', model] if model else []), *(['--resume', session] if session else [])]

    def parse(self, line):
        try:
            msg = json.loads(line)
        except ValueError:
            return []
        kind, body, out = (msg.get('type'), msg.get('message'), []) if isinstance(msg, dict) else (None, None, [])
        if kind == 'system' and msg.get('subtype') == 'init':
            out.append(dict(kind='session', id=msg.get('session_id')))
        elif kind == 'assistant' and isinstance(body, dict) and not msg.get('parent_tool_use_id'):
            for block in [b for b in body.get('content') or [] if isinstance(b, dict)]:
                if block.get('type') == 'text' and block.get('text'):
                    self.said = True
                    out.append(dict(kind='say', text=block['text']))
                elif block.get('type') == 'tool_use':
                    args = block.get('input') if isinstance(block.get('input'), dict) else {}
                    self.calls[block.get('id')] = self.canon_of(block.get('name'), args)
                    out.append(dict(kind='tool', id=block.get('id'), name=block.get('name'), args=args))
        elif kind == 'user' and isinstance(body, dict) and isinstance(body.get('content'), list):
            for block in [b for b in body['content'] if isinstance(b, dict) and b.get('type') == 'tool_result']:
                parts = block.get('content') if isinstance(block.get('content'), list) else [dict(type='text', text=str(block.get('content') or ''))]
                ok = block.get('is_error') is not True and (self.calls.get(block.get('tool_use_id')) != 'read_image'
                                                            or any(isinstance(p, dict) and p.get('type') == 'image' for p in parts))
                out.append(dict(kind='tool_end', id=block.get('tool_use_id'), ok=ok, text=' '.join(str(p.get('text', '')) for p in parts if isinstance(p, dict))[:2000]))
        elif kind == 'result':
            self.result = msg
            used = msg.get('usage') if isinstance(msg.get('usage'), dict) else {}
            out.append(dict(kind='usage', input=used.get('input_tokens', 0), output=used.get('output_tokens', 0),
                            cache_read=used.get('cache_read_input_tokens', 0), scope='turn', source='result'))
        elif kind == 'error':
            self.error = str(msg.get('error'))
        return out

    def judge(self, session, started):
        r = self.result
        if r is None:
            return 'channel', f'CodeBuddy Code 报错：{self.error[:300]}' if self.error else 'CodeBuddy Code 没有给出这次的结束记录，不能确认它做完了'
        if r.get('is_error') or r.get('subtype') != 'success':
            kinds = {i.get('category') for i in r.get('errors_info') or [] if isinstance(i, dict)}
            said = '；'.join(str(e) for e in r.get('errors') or [])[:300] or str(r.get('subtype'))
            if 'quota' in kinds:
                return 'quota', f'CodeBuddy 账号的额度用完了。原话：{said}'
            if kinds & {'auth', 'custom_model_auth'}:
                return 'channel', f'CodeBuddy 说 API Key 不对或者没登录。原话：{said}'
            return 'channel', f'CodeBuddy Code 报错：{said}'
        return None if self.said or self.calls else ('empty', 'CodeBuddy Code 正常结束，但没有回复也没有任何动作。')

    def told_why(self):
        r = self.result or {}
        return plainly('；'.join(str(e) for e in r.get('errors') or []) if r.get('is_error') else self.error)

    def conditions(self, work=None):
        return ['CodeBuddy Code 在软件里运行时所有操作自动放行；它的命令行工具仍能运行别的程序，不是系统沙箱。',
                'CodeBuddy Code 自己另开小帮手的工具（Agent、Task）软件替它关掉了。',
                'CodeBuddy Code 会把全局和项目里的说明文件、技能带进对话，软件管不了。']
