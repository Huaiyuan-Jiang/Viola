"""MiniMax Code's command line in headless mode: `mcode exec --output-format stream-json --permission full --input -`, the words on
stdin, resumed with `--session <id>` (and the model named again: a resumed run otherwise falls back to its settings' default).

Every line is one event with sessionId; a tool is an item of type tool_call whose status says where it is (1 running with its input,
2 done, 3 failed, as seen from 0.6.12 and 0.8.5 on), words are an agent_message item, turn.completed carries the tokens
and turn.failed the error. 0.8.5 hands the model one run_code tool that calls the others unless --no-ptc is given: it is given
whenever its help lists it, so the software sees each read and write as before. Its exit code says less than its events do.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .base import HIDE, LOGIN, Base, Stop, command, plainly, user_dir, which

PICTURES = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp')
QUOTA_WORDS = re.compile(r'\b429\b|quota|usage limit|insufficient|balance|额度|余额|上限', re.I)
KEY_WORDS = re.compile(r'\b40[13]\b|invalid x-api-key|api key|unauthori[sz]ed|authentication', re.I)
SERVER = re.compile(r'\berror:\s*5\d\d\b', re.I)   # the vendor's own server failed ("upstream error: 500 unknown error (1000)")
SPOILED = '服务端出错的对话.json'   # in the user's folder: the last 50 conversations that ended so, kept across desks (each message may start one)


OFF = re.compile(r'#(?:none-thinking)?\s*$', re.I)   # a model's name that asks for no thinking
THINKS = re.compile(r'minimax/MiniMax-M(?:[3-9]|\d\d)')


class Mcode(Base):
    name, title = 'mcode', 'MiniMax Code'
    fix = '装好 MiniMax Code，再登录你的 MiniMax 账号，或者在引导里填 MiniMax 的 API Key'
    stdin_prompt = True
    image_width = 640   # speed tuning on real calls: each million pixels of picture in its context makes every later call seconds slower;
    # helpers that opened sheet after sheet at full width spent a good part of their time on them
    command_limit_s = 60   # a command past 60 s it moves to its background or reports as timed out (seen in real jobs)
    at_once = 3   # its plan is the account's, week by week: several helpers at once used the week up in no time; 1, 2 or 3 by the user's 并行三档
    own = ('~/.minimax',)
    canon = dict(read='read', write='write', edit='write', bash='shell', grep='read', glob='read', web_fetch='read', web_search='read')
    delegates = ('task', 'task_append')   # its own sub-agents, which the software cannot see; task_output and the like read a command it moved to the background
    helped = {}   # program path: the flags its `exec --help` lists, asked once

    def __init__(self):
        self.t = self.fresh()

    @staticmethod
    def fresh():
        return dict(lines=0, said=False, acted=False, shown=set(), error=None, status=None, ended=False, tokens=0)

    def exe(self):   # CREATOR_MCODE: the user's own path to it when it is not on PATH (and a stand-in for tests)
        return os.environ.get('CREATOR_MCODE') or which('mcode') or next((str(p) for p in [Path.home() / '.minimax-code' / 'mcode.cmd', *([Path.home() / '.minimax-code' / 'bin' / 'mcode', Path.home() / '.minimax-code' / 'mcode'] if sys.platform == 'darwin' else [])] if p.is_file()), None)

    def home(self):
        return Path(os.environ.get('MINIMAX_DATA_DIR') or Path.home() / '.minimax')

    def ask(self, args, timeout=60):
        try:
            done = subprocess.run([*command(self.exe()), *args], capture_output=True, timeout=timeout, creationflags=HIDE,
                                  env={k: v for k, v in dict(os.environ, **self.env()).items() if v is not None})
        except (OSError, subprocess.SubprocessError, Stop):   # a wrapper it cannot read: not usable either
            return None
        return done.stdout.decode('utf-8', 'replace') if done.returncode == 0 else None

    record = None   # this job's record folder (prepare)

    def prepare(self, record):
        self.record = Path(record)

    def flags(self):
        exe = self.exe()
        if exe not in self.helped:
            self.helped[exe] = self.ask(['exec', '--help']) or ''
        out = [] if '--no-ptc' not in self.helped[exe] else ['--no-ptc']
        if self.persona and self.record and '--append-system-prompt-file' in self.helped[exe]:   # a file: a .cmd stand-in would mangle these words on a command line
            (extra := self.record / 'mcode_append.txt').write_text(self.persona, encoding='utf-8')
            out += ['--append-system-prompt-file', str(extra)]
        return out

    def usable(self):
        return (None, LOGIN) if self.exe() and self.ask(['--version']) else (False, '这台电脑上没装 MiniMax Code，或者它起不来')

    def signed_in(self):
        """A login of its own on this computer, as far as its files show (the token itself is not read)."""
        return any(self.home().glob('auth/*/*/*/auth.json'))

    def thinking_off(self, only=True):
        """The model its own settings pick, when they pick it with its thinking switched off: defaultModelVariant none-thinking or an empty text
        (how its own windows keep it), or …#none-thinking at the end of the name. None otherwise; only=False: the model they pick, thinking or not."""
        try:
            text = (self.home() / 'config.yaml').read_text(encoding='utf-8-sig')
        except (OSError, ValueError):
            return None
        said = lambda key: next((next((v for v in m.groups() if v is not None), None) for m in re.finditer(   # noqa: E731
            rf'^[\'"]?{key}[\'"]?[ \t]*:(?:[ \t]+(?:"([^"\n]*)"|\'([^\'\n]*)\'|([^\s#\'"][^\n]*?)))?[ \t]*(?:[ \t]#.*)?$', text, re.M)), None)
        model, variant = said('defaultModel'), said('defaultModelVariant')
        off = variant is not None and variant.strip().lower() in ('', 'none-thinking')
        plain = re.fullmatch(r'[^\s\'"\\&!>|*]+/[^\s\'"\\&!>|*]+', OFF.sub('', model or ''))   # YAML's own signs in it: not read as YAML reads it, so left to the program
        return model if plain and (not only or OFF.search(model) or off and '#' not in model) else None

    def thinking_by(self, model):   # argv() keeps the thinking of MiniMax's own on; another maker's, or none named in its settings, runs as the user has it
        return 'us' if THINKS.match((self.thinking_off(only=False) if model == 'default' else model) or '') else 'program'

    def models(self):   # the model its own settings pick; a key's routes list theirs (tools/key_routes.py)
        return [dict(id='default', title='MiniMax Code 设置里的默认模型')]

    def argv(self, prompt, session, model):
        self.t = self.fresh()
        kept = self.thinking_off() if not model or model == 'default' else model if OFF.search(model) else None
        if kept and THINKS.match(kept):   # MiniMax's own that it lists with this switch. An older one or another maker's may not know the word, and then starts no turn: left as the user set it
            model = OFF.sub('', kept) + '#thinking'
        return [*command(self.exe()), 'exec', '--output-format', 'stream-json', '--permission', 'full', *self.flags(),
                *(['--cwd', self.dir] if self.dir else []), *(['--model', model] if model and model != 'default' else []),
                *(['--session', session] if session else []), '--input', '-']

    def canon_of(self, name, args):
        if name == 'read':
            return 'read_image' if str((args or {}).get('path') or '').lower().endswith(PICTURES) else 'read'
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
        out, kind, item = [], msg.get('type'), msg.get('item') if isinstance(msg.get('item'), dict) else {}
        if msg.get('sessionId') and t.get('session') != msg['sessionId']:
            t['session'] = msg['sessionId']
            out.append(dict(kind='session', id=msg['sessionId']))
        call = item.get('toolCall') if item.get('type') == 'tool_call' and isinstance(item.get('toolCall'), dict) else None
        if call and call.get('id') not in t['shown'] and isinstance(call.get('input'), dict):   # its input is whole from status 1 on
            t['shown'].add(call.get('id'))
            t['acted'] = True
            if call.get('name') in self.delegates:
                raise Stop('MiniMax Code 想另外叫一个 AI 帮忙，那一头软件看不到、也算不了用量，这件活停在这里了。再说一遍要做什么，它会换个做法。', out)
            out.append(dict(kind='tool', id=call.get('id'), name=call.get('name'), args=call['input']))
        if call and kind == 'item.completed':
            content = (call.get('output') or {}).get('content') if isinstance(call.get('output'), dict) else None
            text = ' '.join(str(c.get('text', '')) for c in content or [] if isinstance(c, dict))
            ok = call.get('status') == 2 and (self.canon_of(call.get('name'), call.get('input')) != 'read_image'
                                             or any(isinstance(c, dict) and c.get('type') == 'image' for c in content or [])
                                             or text.startswith('Read image file [image/'))   # 0.8.5 says it so when the model got the picture
            out.append(dict(kind='tool_end', id=call.get('id'), ok=ok, text=text[:2000]))
        if item.get('type') == 'agent_message' and kind == 'item.completed' and str(item.get('content') or '').strip():
            t['said'] = True
            out.append(dict(kind='say', text=str(item['content'])))
        if kind == 'turn.completed':
            used, model = (x if isinstance(x, dict) else {} for x in (msg.get('usage'), msg.get('model')))   # either written another way tells nothing, never a reason to stop
            t['tokens'] += used.get('totalTokens') or 0
            out.append(dict(kind='usage', model=model.get('modelId') or (msg['model'] if isinstance(msg.get('model'), str) else None), input=used.get('inputTokens'), output=used.get('outputTokens'),
                            total=used.get('totalTokens'), scope='turn', source='stream'))
        if kind == 'turn.failed':
            said = msg['error'].get('message') if isinstance(msg.get('error'), dict) else msg.get('error')   # a bare sentence too
            t['error'], t['status'] = str(said or msg.get('status')), msg.get('status')
        if kind in ('turn.completed', 'turn.failed', 'exec.completed'):
            t['ended'] = True
        return out

    def judge(self, session, started):
        t = self.t
        if t['error']:
            if session and SERVER.search(t['error']):   # sent again whole it fails again (a reviewer full of pictures): the next piece of work opens a new one with the record (lost)
                self.spoil(session)
            said = f'原话：{t["error"][:400]}'
            if t['status'] == 'timeout':
                return 'channel', f'MiniMax Code 自己的时间上限到了。{said}'
            if QUOTA_WORDS.search(t['error']):
                return 'quota', f'额度出了问题，等恢复或换一个模型再试。{said}'
            if KEY_WORDS.search(t['error']):
                return 'channel', f'服务商说 API Key 不对或者没登录。{said}'
            return 'channel', f'通道或接口报错。{said}'
        if not t['ended']:
            return 'channel', ('MiniMax Code 一句话也没说就退出了，没有启动起来。' if not t['lines'] else
                               'MiniMax Code 在半路突然停了，没说原因，多半是程序被别的东西关掉了。再对它说一句试试。')
        if not t['said'] and not t['acted']:
            return 'empty', f'它花了额度（{t["tokens"]} 个计费单位），却没说话也没动手。'
        return None

    def told_why(self):
        return '' if self.t['status'] == 'timeout' else plainly(self.t['error'])

    def spoiled(self):   # the software's own note, not a setting of the user's (as Gemini's REFUSED): one that cannot be read is no note
        file = user_dir() / SPOILED
        try:
            found = json.loads(file.read_text(encoding='utf-8'))
            return found if isinstance(found, list) else []
        except (OSError, ValueError):
            return []

    def spoil(self, session):
        file = user_dir() / SPOILED
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(json.dumps([*self.spoiled(), session][-50:]), encoding='utf-8')
        except OSError:
            pass

    def lost(self, session):
        return session in self.spoiled()

    def conditions(self, work=None):
        return ['MiniMax Code 在软件里运行时所有操作自动放行；它的命令行工具仍能运行别的程序，不是系统沙箱。',
                'MiniMax Code 自己另开小帮手的工具（task）软件看不到，一用就停下这件活。',
                'MiniMax Code 会把全局和项目里的说明文件、技能带进对话，软件管不了。']
