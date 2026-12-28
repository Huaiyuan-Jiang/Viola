"""Any program that speaks ACP (Agent Client Protocol), from one sheet that says how to start it: no code of its own here.

A sheet is JSON, shipped with the software in presets/acp/<id>.json or written by the window into the user's folder as 接入的AI/<id>.json
(the user's wins for the same id); its member's harness is named acp-<id>. See docs/接入新的AI.md:
  {"version": 1, "id": "qwen", "title": "Qwen Code", "program": "qwen", "args": ["--acp"], "env": {"NAME": "value, no secret"},
   "secrets": {"NAME": "what the user is asked for"}, "models": [{"id": ..., "title": ...}], "images": true, "auth_method": "...",
   "homepage": "...", "install": "words for the user, never run"}
A turn runs core/bases/acp_bridge.py, which starts the program and talks ACP with it (the turn's job object holds both).

Nothing starts until the user confirmed this very command line in the window (fingerprint(): the program as found, its arguments, the
variables' names and plain values, the secrets' names), and a secret's value lives only in the credential vault and the turn's process:
both are asked of the software's own layer that holds the vault (tools/acp_seats.py makes the class with confirmed and secret_values).
"""
import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from .base import LOGIN, Base, Stop, command, plainly, pre_tool_hook, user_dir, user_file, user_places

RECIPES = Path(__file__).resolve().parents[2] / 'presets' / 'acp'
MINE = '接入的AI'   # in the user's folder, written by the window only
ID = re.compile(r'[a-z0-9][a-z0-9-]{0,30}\Z')
VAR = re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}\Z')
HIJACK = re.compile(r'(PATH|PATHEXT|COMSPEC|SYSTEMROOT|WINDIR|APPDATA|LOCALAPPDATA|USERPROFILE|HOME|HOMEDRIVE|HOMEPATH|TEMP|TMP|PYTHON\w*|NODE_OPTIONS|NODE_PATH'
                    r'|LD_\w+|DYLD_\w+|PSMODULEPATH|CREATOR_\w*|PWD)\Z', re.I)   # what would swap the program, its interpreter, its home or ours (security)
TAKEN = ('dsh', 'claude', 'codex', 'opencode', 'gemini', 'antigravity', 'mcode', 'codebuddy', 'fake')   # the built-in harnesses' names
MAX_SHEET = 64 * 1024
BRIDGE = Path(__file__).with_name('acp_bridge.py')
STOPS = dict(max_tokens=('cut', '回复太长，没说完。'), refusal=('blocked', '它拒绝做这件事。'), cancelled=('blocked', '这一轮被取消了。'))
QUOTA = re.compile(r'quota|rate.?limit|429|insufficient|credit|balance|额度|余额|限流|用完', re.I)
LOGIN_WORDS = re.compile(r'auth|login|log in|sign in|unauthori[sz]ed|401|403|api.?key|登录|密钥', re.I)


def check(sheet):
    """What is wrong with a sheet, in one sentence for the user, or ''."""
    if not isinstance(sheet, dict) or sheet.get('version') != 1:
        return '要写成 {"version": 1, ...}'
    if not isinstance(sheet.get('id'), str) or not ID.match(sheet['id']) or sheet['id'] in TAKEN:
        return '编号只能用小写字母、数字和横线（最多 31 个），也不能和软件自带的底座同名'
    if not isinstance(sheet.get('title'), str) or not 0 < len(sheet['title'].strip()) <= 40:
        return '名字要写，最多 40 个字'
    if not isinstance(sheet.get('program'), str) or not sheet['program'].strip() or any(c in sheet['program'] for c in '\r\n\0"'):
        return '要写启动它的程序（program）'
    if not isinstance(sheet.get('args', []), list) or not all(isinstance(a, str) and '\0' not in a for a in sheet.get('args', [])) or len(sheet.get('args', [])) > 40:
        return 'args 要是一串文字'
    for key in ('env', 'secrets'):
        got = sheet.get(key, {})
        if not isinstance(got, dict) or not all(isinstance(k, str) and VAR.match(k) and isinstance(v, str) and '\0' not in v for k, v in got.items()):
            return f'{key} 要写成 {{"变量名": "文字"}}'
    if bad := [k for k in (*sheet.get('env', {}), *sheet.get('secrets', {})) if HIJACK.match(k)]:
        return f'{bad[0]} 这个变量会换掉程序、它的解释器或家目录，接入单里不能写'
    if set(sheet.get('env', {})) & set(sheet.get('secrets', {})):
        return '同一个变量不能既在 env 又在 secrets 里'
    models = sheet.get('models', [])
    if not isinstance(models, list) or not all(isinstance(m, dict) and isinstance(m.get('id'), str) and m['id'] for m in models):
        return 'models 要写成 [{"id": "模型名"}]'
    if sheet.get('images') not in (None, True, False) or not isinstance(sheet.get('auth_method', ''), str):
        return 'images 只能是 true、false，auth_method 要是文字'
    if sheet.get('homepage') and not (isinstance(sheet['homepage'], str) and re.match(r'https://[^\s"<>]+\Z', sheet['homepage'])):
        return 'homepage 只能是 https:// 开头的网址'
    return ''


def in_a_project(path):
    """Is this program inside a project folder (one holding .creator), where a member could have put it? Never started from there."""
    return any((folder / '.creator').is_dir() for folder in Path(path).parents)


def sheets():
    """{id: (sheet, problem, mine)}: the shipped ones, then the user's (theirs wins). A sheet that cannot be read is listed with why."""
    found = {}
    for path in sorted(RECIPES.glob('*.json')) if RECIPES.is_dir() else []:
        try:
            sheet = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError, RecursionError) as error:
            sheet = dict(id=path.stem, title=path.stem, error=str(error))
        found[path.stem] = (sheet, check(sheet) or ('' if sheet.get('id') == path.stem else '编号和文件名要一样'), False)
    folder = user_dir() / MINE
    for name in sorted(os.listdir(folder)) if folder.is_dir() else []:
        if not name.endswith('.json') or not ID.match(name[:-5]):
            continue
        try:
            if (folder / name).stat().st_size > MAX_SHEET:
                raise Stop('接入单太大（超过 64 KB）')
            sheet = user_file(f'{MINE}/{name}', {})
            problem = check(sheet) or ('' if sheet.get('id') == name[:-5] else '编号和文件名要一样')
        except (Stop, OSError, RecursionError) as why:
            sheet, problem = dict(id=name[:-5], title=name[:-5]), str(why) or '接入单读不出来'
        found[name[:-5]] = (sheet, problem, True)
    return found


def find(program):
    """Where the program is on this computer, or None: a full path as written, else the first on PATH."""
    found = program if Path(program).is_absolute() and Path(program).is_file() else None if Path(program).is_absolute() else shutil.which(program)
    return os.path.realpath(found) if found else None   # through any link, so the place checked and confirmed is the real one


def fingerprint(sheet):
    """What the user confirms: the command line as it will run (the real program behind a .cmd wrapper), every variable but a secret's value."""
    found = find(sheet['program'])
    if found and in_a_project(found):
        raise Stop(f'{found} 在一个项目文件夹里，成员能改那里的文件，软件不从那里起程序')
    try:
        launch = [*command(found), *sheet.get('args', [])] if found else None
    except Stop as stop:   # a wrapper that starts its program in a way of its own (Cursor's picks its newest version through PowerShell): through
        if Path(found).suffix.lower() not in ('.cmd', '.bat') or stop.verdict == 'windowed':   # cmd.exe it is fine here, the words go on stdin, never cut, and the job holds all it starts
            raise
        if any(c in part for part in (found, *sheet.get('args', [])) for c in '&|<>^%!"\n\r'):   # cmd.exe would read them as more commands or variables
            raise Stop('经 cmd.exe 起的程序，路径和参数里不能有 & | < > ^ % ! 和引号') from None
        launch = [os.environ.get('ComSpec') or 'cmd.exe', '/d', '/c', found, *sheet.get('args', [])]
    for part in launch or []:   # what a wrapper turned out to start, and any file an argument names: none from a project either
        if (Path(part).is_absolute() or os.sep in part or '/' in part) and os.path.exists(part) and in_a_project(os.path.realpath(part)):
            raise Stop(f'{part} 在一个项目文件夹里，成员能改那里的文件，软件不从那里起程序')
    whole = [launch, sorted(sheet.get('env', {}).items()), sorted(sheet.get('secrets', {}))]
    return hashlib.sha256(json.dumps(whole, ensure_ascii=False).encode('utf-8')).hexdigest(), launch


class Acp(Base):
    """One subclass per sheet (made()): sheet, problem and mine set on it."""
    sheet, problem, mine = {}, '', False
    stdin_prompt = streams = mcp = True
    reads_visible = False   # it may read with tools of its own the software never sees
    canon = dict(read='read', search='read', edit='write', delete='write', move='write', execute='shell')
    secret = None

    def __init__(self):
        self.end = self.error = None
        self.said = self.acted = False

    @property
    def fix(self):
        return self.sheet.get('install') or f'照 {self.title} 官网的说明装好它，再到设置里确认它的启动命令'

    def confirmed(self, print_):
        """Did the user confirm this fingerprint (tools/acp_seats.py looks in the vault)? Without that layer: never."""
        return False

    def secret_values(self):
        """{variable: value} of the sheet's secrets, from the vault; a missing one is left out."""
        return {}

    def usable(self):
        if self.problem:
            return False, f'{self.title} 的接入单有问题：{self.problem}'
        try:
            print_, launch = fingerprint(self.sheet)
        except Stop as why:
            return False, str(why)
        if not launch:
            return False, f'这台电脑上没找到 {self.sheet["program"]}'
        if not self.confirmed(print_):
            return False, '它的启动命令还没在软件里确认过（设置里看一眼完整命令，点「确认运行」）'
        if missing := [k for k in self.sheet.get('secrets', {}) if k not in self.secret_values()]:
            return False, f'还没填 {"、".join(self.sheet["secrets"][k] or k for k in missing)}'
        return None, LOGIN

    def before(self, work):
        state, why = self.usable()
        if state is False:
            raise Stop(f'{self.title} 现在用不了：{why}。')
        self.secret = self.secret_values()

    def env(self):
        return {**self.sheet.get('env', {}), **(self.secret or {})}

    def hide(self, text):
        for value in (self.secret or {}).values():
            text = text.replace(value, '***') if value else text
        return text

    restart = None

    def words(self, text):
        return json.dumps([text, self.restart], ensure_ascii=False).encode('utf-8')

    def argv(self, prompt, session, model):
        self.end = self.error = None
        self.said = self.acted = False
        _, launch = fingerprint(self.sheet)
        python, launcher, names, _ = self.mounts()
        servers = [dict(name=n, command=python, args=[*launcher, n], env=[]) for n in names]
        config = dict(argv=launch, session=session, model=model or None, hook=pre_tool_hook(), places=[str(p) for p in user_places()],
                      mcp=servers, hide=sorted(self.sheet.get('secrets', {})), auth_method=self.sheet.get('auth_method') or None)
        return [sys.executable, '-I', '-B', '-X', 'utf8', str(BRIDGE), json.dumps(config, ensure_ascii=False)]

    def canon_of(self, name, args):
        canon = self.canon.get(name)
        path = str((args or {}).get('path') or (args or {}).get('file_path') or '').lower()
        return 'read_image' if canon == 'read' and path.endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp')) else canon

    def parse(self, line):
        try:
            msg = json.loads(self.hide(line))
        except ValueError:
            return []
        if not isinstance(msg, dict):
            return []
        if 'session' in msg:
            return [dict(kind='session', id=msg['session'])]
        if 'saying' in msg:
            return [dict(kind='saying', text=str(msg['saying']))]
        if 'say' in msg:
            self.said = True
            return [dict(kind='say', text=str(msg['say']))]
        if 'tool' in msg:
            self.acted = True
            return [dict(kind='tool', id=str(msg.get('id')), name=str(msg['tool']), args=msg.get('args') if isinstance(msg.get('args'), dict) else {})]
        if 'tool_end' in msg:
            return [dict(kind='tool_end', id=str(msg['tool_end']), ok=msg.get('ok') is True, text=str(msg.get('text') or ''))]
        if 'usage' in msg and isinstance(msg['usage'], dict):
            return [dict(kind='usage', **{k: v for k, v in msg['usage'].items() if k in ('input', 'output', 'cache_read', 'size', 'scope')})]
        if 'condition' in msg:
            return [dict(kind='condition', text=str(msg['condition']))]
        if msg.get('compacted'):
            return [dict(kind='compacted')]
        if 'end' in msg:
            self.end = str(msg['end'])
        elif 'error' in msg:
            self.error = msg['error'] if isinstance(msg['error'], dict) else dict(message=str(msg['error']))
        return []

    def judge(self, session, started):
        if self.error is not None:
            said = str(self.error.get('message') or '')[:300]
            if QUOTA.search(said):
                return 'quota', f'{self.title} 说额度或次数用完了。原话：{said}'
            if LOGIN_WORDS.search(said):
                return 'channel', f'{self.title} 说要先登录或者凭据不对。原话：{said}'
            return 'channel', f'{self.title} 报错：{said}'
        if self.end is None:
            return 'channel', f'{self.title} 没有给出这一轮的结束记录，不能确认它做完了。'
        if self.end in STOPS:
            return STOPS[self.end]
        return None if self.said or self.acted else ('empty', f'{self.title} 正常结束，但没有回复也没有任何动作。')

    def told_why(self):
        return plainly((self.error or {}).get('message'))

    def models(self):
        listed = self.sheet.get('models') or []
        return [dict(id=m['id'], title=m.get('title') or m['id']) for m in listed] or None

    def sees_images(self, model):
        return self.sheet.get('images')

    def conditions(self, work=None):
        return [f'{self.title} 是按 ACP 接进来的（{"你自己加的接入单" if self.mine else "软件自带的接入单"}）。它读写文件要经过软件时，只能读写项目文件夹里的；它请示用工具时，软件和别家用同一套把关。'
                '它自己不请示就用的工具（比如它自己的命令行），软件只能事后查，不是系统沙箱。',
                '它的登录和 API Key 只在每一轮交给它的进程，不写进任何文件。', self.mcp_told(self.title),
                *([self.sheet['note']] if isinstance(self.sheet.get('note'), str) and self.sheet['note'] else [])]


_made = {}


def made():
    """{acp-<id>: class} for every sheet now, each class kept while its sheet and LAYER stay the same. Looked at once every few seconds at most."""
    now = time.monotonic()
    if _made.get('at') and now - _made['at'] < 5 and _made.get('layer') is LAYER:
        return _made['classes']
    kept, by = _made.get('by', {}), {}
    for key, (sheet, problem, mine) in sheets().items():
        if not mine and not problem and not find(sheet['program']):
            continue   # a shipped sheet for a program this computer does not have: not listed
        name, text = f'acp-{key}', json.dumps([sheet, problem, mine], sort_keys=True, ensure_ascii=False)
        by[name] = kept[name] if name in kept and kept[name][:2] == (text, LAYER) else (text, LAYER, LAYER(name, sheet, problem, mine))
    _made.update(at=now, layer=LAYER, by=by, classes={k: v[2] for k, v in by.items()})
    return _made['classes']


def plain(name, sheet, problem, mine):
    return type(f'Acp_{name[4:].replace("-", "_")}', (Acp,), dict(name=name, title=str(sheet.get('title') or name), sheet=sheet, problem=problem, mine=mine))


LAYER = plain   # tools/acp_seats.py puts its own here: the class that can read the vault
