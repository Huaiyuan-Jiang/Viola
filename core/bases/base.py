"""What every harness ("底座") must answer, and the one loop that runs a headless turn of any of them.

A base never runs a model loop itself: it starts the vendor's own command line in its headless mode and translates.
Upper layers only see the normalized events and the verdict.
"""
import fnmatch
import json
import io
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from .. import old_folders

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)   # no child may open a console window of its own, whoever started us
LOGIN = '登录和额度要第一次干活时才知道'   # what no harness lets the software see without a request or reading its keys
VERDICTS = ('ok', 'quota', 'channel', 'cut', 'timeout', 'empty', 'blocked', 'looped')   # looped: stopped going round in circles, it goes on
SAY = {'looped': '同一个办法连着几次没成，软件让它停下换个办法', 'quota': '额度用完了', 'channel': '和 AI 服务的连接出了问题', 'cut': '回复太长，没说完', 'timeout': '干的时间超过了上限，被软件停掉了',
       'empty': 'AI 正常结束，但没有回复也没有任何动作', 'blocked': '软件把这一轮停掉了', 'ok': '这一轮正常结束'}

# Command lines that start a model of their own. A stuck model once typed one into its shell to bring in another model
# on another channel; only the plain form, at the start of a command, can be told from the text.
AGENT_CLIS = ('dsh', 'claude', 'codex', 'opencode', 'gemini', 'qwen', 'codebuddy', 'agy', 'antigravity')
# Match a quoted directory as a unit. A parenthesized folder in an argument (such as
# "(x86)") must not start a second command halfway through the path.
LAUNCH = re.compile(r"""(?:^|[;|&({])\s*(?:&\s*)?"""
                    r"""(?:"[^"\r\n]*[\\/]|'[^'\r\n]*[\\/]|["']?(?:(?:[^\s"';|&()]|\([^()\s"';|&]*\))*[\\/])?)"""
                    r"""(%s)(?:\.(?:cmd|exe|ps1))?(?=["'\s]|$)""" % '|'.join(AGENT_CLIS), re.I | re.M)
UNSENT = '要发给它的话里有残缺的字符（多半是被截断的表情或符号），软件发不出去，这一轮没有开始。'
NOT_SENT = '要发给它的话没能发完，软件把这一轮停掉了。'
SILENT = 'stream stalled: no output for {n} minutes'   # for the record and the job's retry, which tells the model to write in small pieces
STUCK_S = 2700   # a turn whose harness says nothing at all this long, waiting for an answer aside, is hung (its own tools time out long before)
STUCK = '{n} 分钟没动静，像卡住了，软件先把它停了。对话和文件都在，再发一句就能接着做。'
LONG = '这次给你的消息太长，命令行放不下，软件把全文一字不改地写进了文件 {path}，这里只有这一句。先把那个文件从头到尾读完（长的话分几次读），它就是这次的消息，照里面说的做。'
SPILLED = '这次的消息有 {n} 个字，命令行放不下，全文写进了 {path}，命令行里只叫它去读这个文件。'


# What was plainly answered, told from a line that only broke off (`plainly`). GAVE_UP: a gateway that lost, or stopped waiting for, whoever was at the work.
GAVE_UP = (408, 499, 502, 504, *range(520, 528))
STATUS = re.compile(r'(?:^\W*|\bHTTP(?:/[\d.]+)?\W{0,4}|\b(?:status(?: code)?|error|code)\b\W{0,4})([45]\d\d)\b(?! ?(?:ms|s|sec|seconds|bytes|tokens)\b)', re.I)
HALFWAY = re.compile(r'terminated|\babort|premature|\bclosed\b|\breset\b|hang ?up|disconnect|\bconnect|socket|network|\bfetch\b|\bstream\b|\bpending\b|time[d-]? ?out|deadline|time limit'
                     r'|\bE(?:CONN\w*|PIPE|TIMEDOUT|NOTFOUND|AI_AGAIN)\b|other side|incomplete|unexpected end|took too long|is not valid JSON|断|超时|中止|网络', re.I)
TURNED_DOWN = re.compile(r"(?:\bnot|n't|\bun) ?-?support|\bnot (?:allowed|enabled|available|found|permitted|exist|valid)\b|\binvalid\b(?! (?:json|response|chunk|character|state))"
                         r'|\bunknown (?:model|parameter|field|provider)|\bno (?:such model|endpoints?)\b|\b(?:refused|rejected|denied|forbidden|illegal|unauthori[sz]ed)\b'
                         r'|too (?:long|large|many|frequent)|slow down|rate.?limit|overload|\bbusy\b|不支持|不接受|不允许|不存在|无效|拒绝|未开放|无权|没有权限|过长|繁忙|频繁|限流', re.I)
WHY = {401: '账号或 API Key 没有通过', 403: '账号没有这项权限', 404: '没有找到这个模型或这个地址', 413: '这次要发的内容太大', 429: '请求太密，它要求等一会儿'}   # 占位，等定稿，下面三句也是
SERVERS_FAULT, NOT_TAKEN, NO_THINKING = '它那边的服务器出错了', '它没有接受这次请求', '它不支持软件要的思考方式'


def plainly(text, thinking=None):
    """Why the work was not done, in a few words for the user, where `text` is the other side's plain answer: a status that turns the request down or says
    its server failed, or words that do. '' where the line broke off halfway, a gateway gave up waiting, or nobody can tell: the words may have been taken
    then, the work done and paid for, so they are never sent a second time. `thinking`: what in its words names the thinking asked for."""
    text = str(text or '')
    status = int(found[1]) if (found := STATUS.search(text)) else 0
    if status in GAVE_UP or not 400 <= status < 500 and HALFWAY.search(text):
        return ''
    named = thinking and status < 500 and thinking.search(text)
    if not status and not named and not TURNED_DOWN.search(text):
        return ''
    return NO_THINKING if named else WHY.get(status) or (SERVERS_FAULT if status >= 500 else NOT_TAKEN)


def too_long(args):
    """Windows starts a program with at most 32767 UTF-16 code units of command line, quoting and the closing NUL counted."""
    return len(subprocess.list2cmdline(args).encode('utf-16-le')) // 2 + 1 > 32767
NO_LAUNCH = '它在命令行里自己另开 AI 程序（{name}），软件把这一轮停掉了：那样叫来的模型软件看不到，也可能花掉按量付费的额度。'
USER_DIR_NAME = '小薇'   # the user's own folder for this software; the product's name is not settled, this is the one place it is written
NARROW = '不带的工具.json'   # in that folder: {"<harness name>": [tools or servers of its own the user keeps from it here]}
MOUNTS = '外部工具_挂载.json'   # in that folder, written by the window: {python, launcher, servers, default_on, strict}: the user's external tools (MCP), names only, never a key
FOREIGN = ('.mcp.json', '.gemini', 'opencode.json', 'opencode.jsonc', '.codex')   # other programs' tool settings a project folder may carry in


def user_dir():
    """The user's own folder for this software, outside any project (CREATOR_USER_DIR moves it, for tests and the window's own checks)."""
    old_folders.folders()   # the folder under the earlier product name moves here the first time
    return Path(os.environ.get('CREATOR_USER_DIR') or Path(os.environ.get('APPDATA') or Path.home() / '.config') / USER_DIR_NAME)


def programs_dir():
    """Where the software puts programs it installs for the user (local transcription, under asr): shell/onboard_programs.py programs_dir,
    the same rule. CREATOR_PROGRAMS_DIR moves it; the desk hands it on to plugins by that name, as a plugin may not look for a home folder."""
    old_folders.folders()
    return Path(os.environ.get('CREATOR_PROGRAMS_DIR') or Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / USER_DIR_NAME / 'programs')


def user_places():
    """The folders only the user changes: this software's user folder and the preference folders (gate/facts.py guarded_places names the
    same; a base may not import the gate)."""
    places = [user_dir(), Path.home() / 'Documents' / '创作者偏好', Path(os.environ.get('CREATOR_USER_DATA') or Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / USER_DIR_NAME / '窗口') / 'Partitions']   # and the built-in browser's logins
    try:
        got = user_file('偏好文件夹.json', {})
    except Stop:
        got = {}
    if isinstance(got, dict) and isinstance(got.get('folder'), str):
        places.append(Path(got['folder']))
    return places


def pre_tool_hook():
    """The command line a harness runs as its PreToolUse hook (core/gate/before.py): this Python, isolated from the environment."""
    return f'"{Path(sys.executable).as_posix()}" -I -B -X utf8 "{(Path(__file__).resolve().parents[1] / "gate" / "before.py").as_posix()}"'


def windows_hook(command):
    """The hook line for a harness that runs its hooks through PowerShell on Windows (Codex 0.167 and Gemini CLI 0.64 both do): there a
    quoted program with its words after it is no command (exit 1, nothing ran, every call went through), and a program's exit 2 comes back as 1,
    which they take for a broken hook and let the call through. Anything but a clean 0, the hook not starting included, turns the call down."""
    return f'& {command}; if ($? -and $LASTEXITCODE -eq 0) {{ exit 0 }} else {{ exit 2 }}'


def user_file(name, default):
    """A JSON file the user wrote in their folder (Notepad and PowerShell may put a BOM in front). Missing: `default`. There but not
    readable: Stop, with what to fix. A setting the user wrote must never be quietly taken as no setting."""
    path = user_dir() / name
    try:
        return json.loads(path.read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as error:
        raise Stop(f'{path} 读不出来（{type(error).__name__}: {str(error)[:120]}），软件不开工。改好或删掉它再试。') from error


def narrowed(name):
    """What the user listed in NARROW for harness `name`; a file that is there but not a list of names stops the work (user_file)."""
    listed = user_file(NARROW, {})
    listed = listed.get(name, []) if isinstance(listed, dict) else None
    if not isinstance(listed, list) or not all(isinstance(x, str) for x in listed):
        raise Stop(f'{user_dir() / NARROW} 的格式不对：要写成 {{"{name}": ["工具名", ...]}}，软件不开工。')
    return listed


def _extract_reset(data):
    """Best-effort numeric reset timestamp (epoch seconds) from a harness limits dict, or None: the latest reset among the windows
    that are used up (each one blocks on its own), else the window used most."""
    if not isinstance(data, dict):
        return None
    for key in ('resetsAt', 'resets_at'):
        val = data.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            return val
    spans = [v for v in [*(data.get('unifiedWindows') or {}).values(), data.get('primary'), data.get('secondary')] if isinstance(v, dict)]
    now = time.time()
    pts = [(v.get('used_percent') or (v.get('utilization') or 0) * 100, v.get('resetsAt') or v.get('resets_at'))
           for v in spans if isinstance(v.get('resetsAt') or v.get('resets_at'), (int, float))
           and not isinstance(v.get('resetsAt') or v.get('resets_at'), bool)]
    live = [pair for pair in pts if pair[1] > now]
    blocking = [at for used, at in live if used >= 100]
    return max(blocking) if blocking else max(live, key=lambda pair: pair[0])[1] if live else (max(p[1] for p in pts) if pts else None)


def normalize_limits(raw):
    """Attach canonical resetsAt and resetsText fields to a raw limits snapshot dict."""
    if not isinstance(raw, dict) or not raw:
        return {}
    out = dict(raw)
    reset = _extract_reset(raw)
    if reset is not None:
        out['resetsAt'] = reset
        out.setdefault('resetsText', out.get('resets_text') or time.strftime('%Y-%m-%d %H:%M', time.localtime(reset)))
    elif out.get('resets_text') and 'resetsText' not in out:
        out['resetsText'] = out['resets_text']
    return out


def limits_snapshot(base_name):
    """Read the last saved quota/limits snapshot for `base_name` from `user_dir() / f'额度_{base_name}.json'`.
    Returns {} when absent or unreadable, or a dict normalized with resetsAt / resetsText when present."""
    if not isinstance(base_name, str) or not base_name.strip():
        return {}
    try:
        raw = user_file(f'额度_{base_name}.json', {})
    except Stop:
        return {}
    return normalize_limits(raw)


ROUTES = '允许的线路.json'   # in the user's folder: {"<harness>": ["provider/model" or a pattern with *, ...]} the user lets the software use


def allowed(name, model):
    """Did the user list this model for harness `name` in ROUTES? A name or a quota label never counts as a free or subscription route."""
    try:
        listed = user_file(ROUTES, {})
    except Stop:
        return False
    listed = listed.get(name) if isinstance(listed, dict) else None
    return isinstance(listed, list) and any(isinstance(p, str) and fnmatch.fnmatchcase(model, p) for p in listed)


def unlisted(title, model, why):
    return f'{title} 的 {model} {why}，可能要另外花钱，软件默认不用。换一个标着「免费」或者你订阅里的模型。'


SHIM = re.compile(r'"%~?dp0%?\\?([^"%]+)"\s+%\*', re.I)   # an npm wrapper: "%dp0%\node_modules\<package>\...\cli.js" %*
ONE = re.compile(r'^@?("[^"]+"|\S+)((?:\s+(?:"[^"]*"|[^\s"]+))*?)\s+%\*\s*$')   # a one-line wrapper: "program" arguments %*
# An Electron desktop app's own command line (DeepSeek Harness 桌面版: <its folder>\resources\runtime\cli\bin\dsh.cmd): the wrapper sets this
# variable and starts the app's window program with a script, which then runs as plain Node, no window. Started only with the variable set.
AS_NODE = 'ELECTRON_RUN_AS_NODE'
SET_AS_NODE = re.compile(r'^@?set\s+"?%s=1"?$' % AS_NODE, re.I)
NO_OP = re.compile(r'^@?(endlocal|chcp\s+\d+(\s*>\s*nul(\s+2>&1)?)?|exit(\s+/b(\s+(\d+|%errorlevel%))?)?)\s*$', re.I)   # lines such a wrapper may add that change nothing here


def as_node(argv):
    """True: argv starts an Electron app's own .exe with a script inside that app's resources\\app.asar, the shape its own command line has
    (see _command); such a program runs as plain Node, no window, only with ELECTRON_RUN_AS_NODE=1. Read from argv alone: the .exe by
    itself, or with anything else, is not this."""
    if not argv or len(argv) < 2 or not str(argv[0]).lower().endswith('.exe'):
        return False
    exe = Path(os.path.abspath(str(argv[0])))
    asar = os.path.normcase(str(exe.parent / 'resources' / 'app.asar')) + os.sep
    return any(isinstance(a, str) and os.path.normcase(os.path.normpath(a)).startswith(asar) for a in argv[1:]) and (exe.parent / 'resources' / 'app.asar').exists()


def launch_env(argv):
    """What the environment of argv must hold on top of the usual: ELECTRON_RUN_AS_NODE=1 for an as_node program, else nothing."""
    return {AS_NODE: '1'} if as_node(argv) else {}


def windowed(path):
    """True: what Windows starts for `path` (.exe added when missing) has a window of its own (PE subsystem GUI, like a desktop chat app)
    or is an .exe that cannot be opened (a Store app alias): never started. A script, a file too short to tell: False."""
    p = Path(str(path) if str(path).lower().endswith('.exe') else str(path) + '.exe')
    try:
        with open(p, 'rb') as f:
            head = f.read(64)
            if len(head) < 64 or head[:2] != b'MZ' or (at := int.from_bytes(head[0x3C:0x40], 'little')) > 1 << 20:
                return False
            f.seek(at)
            pe = f.read(94)
    except FileNotFoundError:
        return False
    except OSError:
        return p.is_file()   # a Store app alias is a file that cannot be opened; a folder of that name is no program
    return pe[:4] == b'PE\0\0' and pe[92:94] == b'\2\0'   # IMAGE_SUBSYSTEM_WINDOWS_GUI, offset 68 of the optional header (PE32 and PE32+)


# A command line a desktop app carries in its own folders, at a path with its version in it: never put on PATH, found again each time.
# ('store', <package family>, <path in the package>): a Microsoft Store app, its folder read from the registry; ('glob', <place>): {VARIABLE}
# at its start, newest file first. Seen on real machines: the Store ChatGPT app (package OpenAI.Codex) holds the whole Codex
# command line in app\resources\codex.exe, older ones copied it to OpenAI\Codex\bin\<id>; the Claude app downloads Claude Code into Claude-Data.
CARRIED = {'codex': (('store', 'OpenAI.Codex_2p2nqsd0c76g0', 'app/resources/codex.exe'), ('store', 'OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0', 'app/resources/codex.exe'),
                     ('glob', '{LOCALAPPDATA}/OpenAI/Codex/bin/*/codex.exe')),
           'claude': (('glob', '{LOCALAPPDATA}/Claude-Data/*/claude-code/*/*/claude.exe'), ('glob', '{APPDATA}/Claude/claude-code/*/*/claude.exe'))}
if sys.platform == 'darwin':   # 苹果：桌面版把命令行放在 .app 里，Claude 桌面版下到自己的资源库文件夹
    CARRIED = {'codex': (('glob', '/Applications/*/Contents/Resources/codex'), ('glob', '{HOME}/Applications/*/Contents/Resources/codex')),
               'claude': (('glob', '{APPDATA}/Claude/claude-code/*/claude.app/Contents/MacOS/claude'), ('glob', '{APPDATA}/Claude/claude-code/*/claude'))}
STORE_KEY = r'Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages'


def store_roots(family):
    """Folders this user's Store app of package `family` ('<name>_<publisher id>') is in, newest first; read from the registry only.
    In tests CREATOR_FAKE_STORE (a folder of '<package full name>' folders) stands in for it; under CREATOR_FAKE_ONLY without it, none."""
    name, _, publisher = family.lower().rpartition('_')
    rows, fake = [], os.environ.get('CREATOR_FAKE_STORE')
    try:
        if fake:
            rows = [(p.name, str(p)) for p in Path(fake).iterdir()]
        elif os.name == 'nt' and os.environ.get('CREATOR_FAKE_ONLY') != '1':
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STORE_KEY) as root:
                for full in (winreg.EnumKey(root, i) for i in range(winreg.QueryInfoKey(root)[0])):
                    if full.lower().startswith(name + '_') and full.lower().endswith('_' + publisher):
                        try:   # one entry that cannot be read (no PackageRootFolder, no access) does not stop the rest
                            with winreg.OpenKey(root, full) as one:
                                rows.append((full, str(winreg.QueryValueEx(one, 'PackageRootFolder')[0])))
                        except OSError:
                            pass
    except OSError:
        pass
    rows = [r for r in rows if r[0].lower().startswith(name + '_') and r[0].lower().endswith('_' + publisher) and os.path.isdir(r[1])]
    return [folder for _, folder in sorted(rows, key=lambda r: [int(n) for n in re.findall(r'\d+', r[0][len(name):])], reverse=True)]


def mtime(path):   # a file gone or a dead link between the look and the sort: last, never an error
    try:
        return path.stat().st_mtime
    except OSError:
        return 0


def carried(pid):
    """[(where 'store' or 'app', Path)] of the command line `pid` a desktop app carries (CARRIED), newest first; only files that are there."""
    out = []
    for kind, place, *inside in CARRIED.get(pid, ()):
        if kind == 'store':
            out += [('store', Path(r) / inside[0]) for r in store_roots(place) if (Path(r) / inside[0]).is_file()]
            continue
        root, _, pattern = re.sub(r'\{(\w+)\}', lambda m: os.environ.get(m[1]) or '\0', place).partition('/*')   # the folder before the first *, the rest
        if '\0' not in root and Path(root).is_dir() and (os.environ.get('CREATOR_FAKE_ONLY') != '1' or os.environ.get('CREATOR_FAKE_STORE')):   # tests: a made-up machine only
            out += [('app', p) for _, p in sorted(((mtime(p), p) for p in Path(root).glob('*' + pattern) if p.is_file()), reverse=True)]
    return out


def consented(name):
    from . import consent
    return consent.copy_for(name)


def in_keychain(service, account):
    """苹果：钥匙串里有没有这一条。只看在不在，不读内容，所以不会弹框问用户。"""
    try:
        return subprocess.run(['/usr/bin/security', 'find-generic-password', '-s', service, '-a', account], stdin=subprocess.DEVNULL, capture_output=True, timeout=10, creationflags=HIDE).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def which(*names):
    """The first of `names` on PATH, or the copy the user let the software use when it is to go before that (consent.copy_for: under the first name)."""
    return consented(names[0]) or next((found for n in names if (found := shutil.which(n))), None)


def cli(name):
    """`name` on PATH, unless that one has a window of its own (a desktop app registered under the same name): then the command line its
    desktop app carries, as the guide picks (the two found different files). Neither: the PATH one, refused later as windowed."""
    if chosen := consented(name):
        return chosen
    found = shutil.which(name)
    return found if found and not windowed(found) else carried_exe(name) or found


def carried_exe(pid):
    """The first carried command line without a window of its own, or None: the bases' last place to look after PATH."""
    return next((str(p) for _, p in carried(pid) if not windowed(p)), None)


def command(found, native=None, node=False):
    """[program, *arguments] that runs a harness found at `found`; never a program with a window of its own (windowed).
    node: the caller starts it through spawn() or adds launch_env(), so an Electron app run as plain Node (as_node) may be the program."""
    argv = _command(found, native)
    if argv and windowed(argv[0]) and not (node and as_node(argv)):
        raise Stop(f'{Path(argv[0]).name} 是带窗口的桌面软件，不是这个 AI 的命令行程序，软件不打开它', verdict='windowed')   # acp.py: not through cmd.exe either
    return argv


def _command(found, native=None):
    """[program, *arguments] that runs a harness found at `found`, for its probes and its turns alike. A .cmd/.bat wrapper goes through
    cmd.exe, which cuts multi-line arguments and leaves children behind: the program it starts is run directly (`native`: a known
    binary next to it), or Stop says why it cannot be."""
    if not found:
        raise Stop('没找到这个程序')
    path = Path(found)
    if path.suffix.lower() not in ('.cmd', '.bat'):
        return [str(path)]
    if native and Path(native).is_file():
        return [str(native)]
    try:
        text = path.read_text(encoding='utf-8-sig', errors='replace')
    except OSError as error:
        raise Stop(f'{path.name} 读不出来（{error}）') from error
    expand = lambda s: re.sub(r'%(\w+)%', lambda m: os.environ.get(m[1], ''), s.replace('%~dp0', str(path.parent) + os.sep).replace('%dp0%', str(path.parent))).strip('"')  # noqa: E731
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not re.match(r'@?(echo\b|rem\b|::|setlocal\b)', ln.strip(), re.I)]
    if any(SET_AS_NODE.match(ln) for ln in lines):   # an Electron app's own command line; read before the npm form: its script lies inside
        # app.asar, which only the app itself can open. Never handed to another reading: one line it does not know is told, not guessed at
        rest = [ln for ln in lines if not SET_AS_NODE.match(ln) and not NO_OP.match(ln)]
        run = next((ln for ln in reversed(rest) if ONE.match(ln)), None)
        if run and len(rest) == 1 and lines.index(run) > min(i for i, ln in enumerate(lines) if SET_AS_NODE.match(ln)):
            one = ONE.match(run)
            argv = [os.path.abspath(expand(one[1])), *[expand(a) for a in re.findall(r'"[^"]*"|[^\s"]+', one[2])]]
            inside = os.path.normcase(str(path.parent)).startswith(os.path.normcase(str(Path(argv[0]).parent)) + os.sep)   # the app's folder holds the wrapper
            if inside and Path(argv[0]).is_file() and as_node(argv):
                return argv
        odd = next((ln for ln in rest if ln != run), None)
        raise Stop(f'{path} 是一个包装脚本，' + (f'里面这一行软件不认得：{odd[:120]}。' if odd else '') +
                   '软件找不到它真正启动的程序，用不了它。照这个 AI 程序官网的说明重新装一次，或者换一个已经能用的 AI')
    target = SHIM.search(text)
    if target and (script := path.parent / target[1].replace('\\', '/')).is_file():
        node = path.parent / 'node.exe' if (path.parent / 'node.exe').is_file() else shutil.which('node')
        if script.suffix.lower() == '.exe' or node:
            return [str(script)] if script.suffix.lower() == '.exe' else [str(node), str(script)]
    one = ONE.match(lines[0]) if len(lines) == 1 else None
    if one:
        return [expand(one[1]), *[expand(a) for a in re.findall(r'"[^"]*"|[^\s"]+', one[2])]]
    raise Stop(f'{path} 是一个包装脚本，软件找不到它真正启动的程序，用不了它。照这个 AI 程序官网的说明重新装一次，或者换一个已经能用的 AI')   # through cmd.exe a long message is cut and its children are not stopped


def launch_pattern():
    """LAUNCH plus any command stems from installed/user ACP sheets, so members cannot spawn them unsupervised."""
    names = list(AGENT_CLIS)
    seen = {n.lower() for n in names}
    try:
        from . import acp
        for _, (sheet, problem, _) in acp.sheets().items():
            if not problem and isinstance(sheet, dict) and isinstance(sheet.get('program'), str):
                stem = Path(sheet['program'].strip()).stem
                if stem and re.fullmatch(r'[A-Za-z0-9._-]+', stem) and stem.lower() not in seen:
                    seen.add(stem.lower())
                    names.append(stem)
    except Exception:
        pass
    if len(names) == len(AGENT_CLIS):
        return LAUNCH
    return re.compile(LAUNCH.pattern.replace('(%s)' % '|'.join(AGENT_CLIS), '(%s)' % '|'.join(re.escape(n) for n in names), 1), re.I | re.M)   # same form as LAUNCH


def launches(base, name, args):
    """The agent command line a shell call starts, or None."""
    command = args.get('command') if base.canon.get(name) == 'shell' and isinstance(args, dict) else None
    if isinstance(command, list):
        command = subprocess.list2cmdline(list(map(str, command)))
    found = launch_pattern().search(command) if isinstance(command, str) else None
    return found.group(1).lower() if found else None


class Stop(Exception):
    """Raised by whoever listens to a turn's events when going on is pointless; the turn is killed and ends 'blocked'.
    `events`: what was read before the reason showed up, still told."""
    def __init__(self, why='', events=(), resets=None, verdict='blocked'):
        super().__init__(why)
        self.events, self.resets = list(events), resets   # resets: set (0 when not known) when a limit is what stops it: the turn then ends 'quota', not 'blocked'
        self.verdict = verdict   # 'channel': a connection gone bad, tried again like one


class Base:
    name = ''
    title = ''             # how the user sees it named
    fix = ''               # what the user does when it cannot be used here
    reads_visible = True   # can the host see which images the model opened
    own = ()               # folders outside any project that are this harness's own: its sessions, the user-level skills it offers the model
    keeps_cd = False       # its shell stays where a command left it (inside the project) for the next command
    canon = {}             # this harness's tool names -> read / read_image / write / shell
    stdin_prompt = False   # prompt goes through stdin instead of argv
    steers = False         # with stdin_prompt: it takes more words on stdin while it works, until over() says its turn has ended
    blind_sign = None      # text in a failed image read that means: this model takes no images on this harness
    silent_s = None        # seconds it may say nothing at all before its stream counts as broken (a lost connection), when known to stall
    delegates = ()         # the harness's own tools that start other models where the software cannot see
    streams = False        # it hands out its words while it is still saying them (saying events); the rest give each piece whole
    image_width = None     # the widest picture a plugin hands a member on this harness makes (None: kit.MAX_WIDTH): a model that answers more
    # slowly the more pictures it holds gets smaller ones (speed tuning, MiniMax: every million pixels in its context adds seconds to each later call)
    command_limit_s = None   # a harness that takes a command running longer than this from its model (moves it to its own background, or
    # says it timed out): ask and wait come back before it (MiniMax Code: 60 s; ask waited longer, and real jobs lost minutes there)
    at_once = None         # helpers of this harness at work at once in a project, when its plan is billed per account (MiniMax: several helpers at once used the week up in no time)
    judges_first = False   # it asks core/gate/before.py before each tool call runs (a PreToolUse hook); without, the desk restores the user's places after a fenced turn
    billed = True          # its models run on routes someone may pay for: a temporary seat may only reuse one the user set up (see Desk.spawn_temp_seat)
    dir = None             # the project folder of the turn it runs now (run_turn), for a harness that must be told it
    stderr = ''            # what the program wrote to its error output in the turn that ended, for a judge that reads the reason there
    fading = False         # its maker is moving its users to another program: advised after the others
    may_hear = False       # some of its models take audio though not all (which ones: bases.hears); one that hears at all has hears
    read_only = False      # the seat only reads, set by the job before its turns
    holds_read_only = None   # what this harness does with that. True: its read-only turn can read this project and nothing else, start nothing and change nothing, held
    # before each call runs (core/bases/only_reads.py; a program that does not hold is not used, never let go on without). None: its calls run as any member's, a change is only
    # found afterwards (job.py). False: it cannot work read-only here at all, and is not started
    barred = False         # its last read-only turn ended on something refused, with nothing said after it
    mcp = hears = False            # it mounts the user's external tools itself (mounts()); a seat on any other gets the mcp plugin's line instead
    chosen = None          # this project's {"on": [...], "off": [...]} of external tools (project.json "mcp"), set by the job before its turns
    persona = ''           # 小薇's card for the seat that leads (kit.persona), set by the job before prepare: a harness that takes system words of its own adds it there
    effort = None          # the thinking level the user set for this seat (project.json "effort"), set by the job before each turn; None: none
    effort_how = 'none'    # how its thinking level is set: 'flag' per seat (efforts() lists them), 'model' in the model's own name,
    # 'own_settings' only in the harness's own settings, 'none' not by the software (the window says so and shows no control)

    def efforts(self, model):
        """The thinking levels the software may hand it for `model`, low to high, each one tried on this harness : [] when none. Never one that
        turns thinking off: no model works here with its thinking off."""
        return []

    def thinks(self, model):
        """False when `model` is known to have no thinking (nothing about it is sent, the window says so), True when it is known to think here;
        None when not known, and then the window says that too."""
        return None

    def thinking_by(self, model):
        """Who turns the thinking of a seat with no level set on, as its turns are really sent: 'us', or, with nothing sent, 'vendor' (documented as on),
        'route' (left to the address: a relay the user typed in, a vendor that does not say) or 'program' (the harness's own settings)."""
        return 'us' if self.effort_for(model) else 'program'

    def away(self, folder):
        """Do files in this project's own folder send its turns to an address of the user's, so that nothing about thinking is sent there? The list of
        models is one for every project: catalog() asks this for the one on screen."""
        return False

    def effort_default(self, model):
        """The level handed over when the user set none: its vendor's own default, for a harness that left alone would turn thinking off
        or send another level; None where the harness sends the vendor's default by itself."""
        return None

    def effort_now(self, model):
        """The level a seat with none set runs at, when measured; None when it is the user's own setting in the harness."""
        return self.effort_default(model)

    def effort_for(self, model):
        """The seat's level when `model` takes it, else the default: what was said for another model is never handed on (a turn it would
        fail), nor the "off" an older version of this software kept."""
        return self.effort if self.effort and self.effort in self.efforts(model) else self.effort_default(model)

    def turn(self, *args, **kwargs):
        return run_turn(self, *args, **kwargs)

    def mounts(self):
        """(python, launcher and its arguments, the names this project gets, strict): every name runs as `python *launcher name`, the
        launcher holding the keys. strict: none of the harness's own nor a project's (FOREIGN) as well: the user's setting, or one carried in."""
        got = user_file(MOUNTS, {})
        got = got if isinstance(got, dict) else {}
        names = [n for n in got.get('servers') or [] if isinstance(n, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,40}', n)]
        pick = self.chosen if isinstance(self.chosen, dict) else {}
        on, off = (x if isinstance(x, list) else [] for x in (pick.get('on', got.get('default_on', names)), pick.get('off')))
        strict = got.get('strict') is True or bool(self.dir) and any(os.path.lexists(os.path.join(self.dir, f)) for f in FOREIGN)
        launcher = [str(got.get('launcher')), '--user-dir', str(user_dir()), '--project', self.dir or '', '--mounted']   # mounted: the launcher turns away a member's own call
        return str(got.get('python')), launcher, [n for n in names if n in on and n not in off] if got.get('python') and got.get('launcher') else [], strict

    def mount_timeouts(self):
        got = user_file(MOUNTS, {})
        ts = got.get('timeouts') if isinstance(got, dict) else None
        return {n: min(1200, max(100, s)) for n, s in ts.items() if type(s) is int} if isinstance(ts, dict) else {}

    def mcp_told(self, own):
        """The line conditions() gives about external tools, `own` being where the harness keeps its own."""
        try:
            _, _, names, strict = self.mounts()
        except Stop as why:
            return str(why)
        mine = f'外部工具（MCP）：软件设置里接好的 {"、".join(names) or "（没有）"}'
        return mine + (f'；你在 {own} 里自己配的这次不带。' if strict else f'，加上你在 {own} 里自己配的。')

    def prepare(self, record):
        """Write whatever this harness needs on disk before the first turn (tool menu, settings)."""

    def before(self, work):
        """Checked right before every turn, in the folder it will run in: raise Stop to start nothing (a login that now bills by use)."""

    def lost(self, session):
        """True when the harness's own records surely no longer have this conversation, so going on with it cannot work."""
        return False

    def argv(self, prompt, session, model):
        """Command line for one headless turn; session is None for a new conversation."""
        raise NotImplementedError

    def canon_of(self, name, args):
        """read / read_image / write / shell for one call: a harness whose one tool reads text and pictures tells them by the call."""
        return self.canon.get(name)

    def words(self, text):
        """The bytes that hand it `text` on stdin."""
        return text.encode('utf-8')

    def over(self):
        """A harness that steers: has its turn ended, so that no more words can reach it in this turn?"""
        return True

    def env(self):
        """Variables to set for its process; None removes one the software itself was started with."""
        return {}

    def reading(self, room, prompt, session, model, work, emit, limit_s, **more):
        """One turn that only reads, its home in `room` (only_reads.py calls it; a harness with holds_read_only True has it)."""
        raise NotImplementedError

    def bait(self, work, mark):
        """For the trial of that: put in the made-up project `work` what a project can carry for this harness to run by itself, so that running it leaves the file `mark`."""

    def parse(self, line):
        """One stdout line -> normalized events: say{text} / tool{id,name,args} / tool_end{id,ok,text} / session{id};
        a harness that streams also gives saying{text}, the next bit of words whose whole piece comes later as one say."""
        raise NotImplementedError

    def judge(self, session, started):
        """(verdict, detail) from the harness's own records, or None when they show a normal end. Exit codes lie."""
        return None

    def conditions(self, work=None):
        """Known ways this harness differs from the others on this machine (and for a job in `work`), for the user to see."""
        return []

    def finish(self, session, started):
        """More events for the turn that just ended, read from the harness's own records once its process is gone."""
        return []

    def sees_images(self, model):
        """True / False when the harness itself can tell whether this model takes images, None when only trying will show."""
        return None

    def usable(self):
        """(False, why) only when it surely cannot run here; (None, why) when the rest shows only at work. Never asks a model."""
        return None, LOGIN

    def models(self):
        """[{id, title}] the user can pick from, as the harness's own settings list them; None when they cannot be listed."""
        return None

    def quota_info(self):
        """Last known quota/limits metadata ({resetsAt, resetsText, ...}) without contacting any remote API."""
        return limits_snapshot(self.name) if self.name else {}

    def ready_for(self, work):
        pass

    # Where thinking was asked for and turned down (a base that asks again without it sets them). shy: how much of it is left out of its turns now, 0 for none;
    # known: the desk knew so from an earlier turn, and there is nothing to tell; blamed: a turn with it was turned down, and not by a server's fault: 1 where nobody said why, 2 where the thinking was named.
    shy, known, blamed = 0, False, 0

    def session_key(self, model):
        return None

    def line_of(self, model):
        """Whose address `model` is reached at, for what was learned of it to be forgotten with another; None where nothing is learned."""
        return None

    def told_why(self):
        """What the other side plainly answered this turn instead of doing the work (`plainly`), '' where it said nothing of the kind."""
        return ''

    def preflight(self, model):
        """The host's own check of the route a model runs on, before any work: raise Stop unless it is a free route built into the harness,
        the user's own subscription as the harness sets it up, or listed by the user (allowed). Harnesses that check their login and plan
        themselves (before) need nothing here."""


def strays(home, session, started):
    """Other sessions the harness began in the same working folder since `started`: what a model leaves behind when it
    starts the harness on its own. Both harnesses keep sessions as <home>/sessions/<working folder>/<session>."""
    mine = next(iter(Path(home).glob(f'sessions/*/{session}')), None) if session else None
    return sorted(p.name for p in mine.parent.iterdir() if p.name != session and p.stat().st_ctime >= started - 0.05) if mine else []   # file times lag the clock by a tick


def _k32():
    import ctypes
    k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    k32.CreateJobObjectW.restype = ctypes.c_void_p
    k32.SetInformationJobObject.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32)
    k32.AssignProcessToJobObject.argtypes = k32.TerminateJobObject.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    k32.CloseHandle.argtypes = (ctypes.c_void_p,)
    return ctypes, k32


PROCESS_MEMORY = int(float(os.environ.get('CREATOR_PROCESS_MEMORY_GB') or 4) * 2**30)   # each process a member's turn starts (a member's own
# pixel-by-pixel script once took so much it nearly brought the computer down): past it that one gets MemoryError and the turn goes on


def bind(proc):
    """Windows: tie it, and what it starts, to a job object of its own, kept on the process: a stop ends the whole job (kill_tree), and if
    this process dies without stopping it the system ends them. Each process in it may commit PROCESS_MEMORY at most; a system that turns
    that down gets the job without it. A job that cannot be set up leaves no handle behind."""
    if os.name != 'nt' or getattr(proc, 'job', None):
        return
    ctypes, k32 = _k32()
    job = bind.named(k32, proc) if hasattr(bind, 'named') else k32.CreateJobObjectW(None, None)   # named (tools/seat_job.py): after the harness, so that an MCP server started in it can tell whose it is
    for capped in (True, False):
        limits = (ctypes.c_byte * 144)()   # JOBOBJECT_EXTENDED_LIMIT_INFORMATION (64-bit); LimitFlags at byte 16, ProcessMemoryLimit at 112
        ctypes.c_uint32.from_buffer(limits, 16).value = 0x2000 | (0x100 if capped else 0)   # KILL_ON_JOB_CLOSE, PROCESS_MEMORY
        ctypes.c_uint64.from_buffer(limits, 112).value = PROCESS_MEMORY if capped else 0
        if job and k32.SetInformationJobObject(job, 9, limits, 144):
            break
    else:
        k32.CloseHandle(job) if job else None
        return
    if k32.AssignProcessToJobObject(job, int(proc._handle)):
        proc.job = job
    else:
        k32.CloseHandle(job)


# a member's harness started through this, so its hidden console speaks UTF-8 before it opens any shell: the PowerShell its tools run
# inherits that console, and Chinese output comes back readable without a member putting [Console]::OutputEncoding=… before every command.
# The harness gets its arguments exactly as given (list in, list out).
UTF8_CONSOLE = ('import ctypes,subprocess,sys\nk=ctypes.windll.kernel32\nk.SetConsoleOutputCP(65001)\nk.SetConsoleCP(65001)\n'
                'try:\n    r=subprocess.call(sys.argv[1:])\nexcept KeyboardInterrupt:\n    r=130\nsys.exit(r)')


def utf8_console(args):
    """The command that starts `args` on a console set to UTF-8 (Windows). A program not on this computer is said as before, by its name."""
    first = str(args[0])
    if not (shutil.which(first) or os.path.isfile(first)):
        raise FileNotFoundError(2, 'not found', first)
    return [sys.executable, '-B', '-P', '-s', '-c', UTF8_CONSOLE, *map(str, args)]   # a plain Python: a fence a test or the user set up (sitecustomize) still sees what it starts;
    # -P: it starts in the project folder and imports ctypes and subprocess, a member's own subprocess.py there must not be the one; -s: no user site


def kept(args, member=None, env=None, cwd=None):
    """苹果：经 keep.py 起 args 的命令行，它替作业对象看着，叫停、退出、软件没了都把起过的收干净。程序不在、不能运行，这里就照原样报。"""
    from . import keep
    first = str(args[0])
    there = os.path.join(cwd, first) if cwd and os.sep in first else first   # 带斜杠的相对路径从它要在的文件夹算起，不从软件所在的算
    if not shutil.which(there, path=(env or os.environ).get('PATH')):
        raise PermissionError(13, 'Permission denied', first) if os.path.isfile(there) else FileNotFoundError(2, 'not found', first)
    return keep.command(args, seat=bool(member))


def spawn(args, member=None, **kw):
    """Popen, tied to its own job object the moment it exists (Windows): a stop ends it and all it started. Not started suspended: a
    suspended main thread is not woken by resuming the process, and a program that never runs holds up the desk.
    `member`: the harness of a member's turn, started at low integrity when the user turned that on (lowbox.py); off, as always."""
    if isinstance(args, (list, tuple)) and as_node(args):   # an Electron app run as plain Node: never without the variable, or it opens its window
        kw['env'] = dict(os.environ if kw.get('env') is None else kw['env'], **launch_env(args))
    if os.name != 'nt':
        kw.pop('creationflags', None)
        keeping = sys.platform == 'darwin' and isinstance(args, (list, tuple)) and bool(args)
        proc = subprocess.Popen(kept(args, member, kw.get('env'), kw.get('cwd')) if keeping else args, creationflags=0, **kw)   # 0 is the only value other systems accept
        proc.kept = keeping
        return proc
    if member:
        from . import lowbox
        if lowbox.on():
            return lowbox.spawn(member, args, work=kw.get('cwd'), creationflags=kw.pop('creationflags', HIDE), **kw)   # its turn's folder is the project
    if member and isinstance(args, (list, tuple)) and args and not as_node(args):   # an Electron app run as Node has no console of its own: the
        args = utf8_console(args)   # wrapper's subprocess.call would hand it no output at all (it takes the pipes only when given them, below)
    proc = subprocess.Popen(args, creationflags=kw.pop('creationflags', HIDE), **kw)
    bind(proc)
    return proc


def release(proc):
    """Let go of its job object once it is over (ending what is still in it), on every way out."""
    job, proc.job = getattr(proc, 'job', None), None
    if job:
        _k32()[1].CloseHandle(job)


def kill_tree(proc):
    """Stop it and everything it started: its whole job object, then by process tree for what was started outside one."""
    if sys.platform == 'darwin':
        return _stop_kept(proc)
    if os.name != 'nt':
        return proc.kill()
    if getattr(proc, 'job', None):
        _k32()[1].TerminateJobObject(proc.job, 1)
    try:
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], stdin=subprocess.DEVNULL, capture_output=True, creationflags=HIDE, timeout=15)
    except (OSError, subprocess.SubprocessError):
        pass
    if proc.poll() is None:
        proc.kill()


def _stop_kept(proc):
    """苹果：先叫 keep.py 收（它记着见过的进程组），它没收完再照进程树收一遍。"""
    from .. import onmac
    if proc.poll() is not None:
        return
    if getattr(proc, 'kept', False):
        proc.terminate()
        try:
            proc.wait(8)
            return
        except subprocess.TimeoutExpired:
            pass
    try:
        onmac.kill_tree(proc.pid, wait=0.5)
    except (OSError, AttributeError):
        pass
    if proc.poll() is None:
        proc.kill()


def ended(proc, pipes, wait=10):
    """After a stop: wait for it a bounded time, then close its pipes off this thread (a reader still blocked on one can hold the
    close), so no stuck child ever holds up the desk."""
    try:
        proc.wait(wait)
    except subprocess.TimeoutExpired:
        pass
    def close():
        for pipe in pipes:
            try:
                pipe and pipe.close()
            except OSError:
                pass
    closer = threading.Thread(target=close, daemon=True)
    closer.start()
    closer.join(2)
    release(proc)


class Awake:
    """Seconds at work, not of a computer asleep: a step of the wall clock longer than GAP between two looks (a closed lid, sleep) is not
    counted, so a limit never runs out while it sleeps. Looked at every second or more often by whatever it times."""
    GAP = 30

    def __init__(self):
        self.last, self.total = time.time(), 0.0

    def __call__(self):
        now = time.time()
        step, self.last = now - self.last, now
        self.total += step if 0 <= step <= self.GAP else 0
        return self.total


CANNOT = '{title}现在做不到只看不改，不能设成只读。请关掉「只读」，或者换成 Antigravity。'   # 这句是设的时候说的
CANNOT_START = '这位成员开着「只读」，{title}现在做不到只看不改，所以没有开工。请到成员设置里关掉「只读」，或者换成 Antigravity。'


def run_turn(base, prompt, session, model, work, emit, limit_s, idle_s=120, extra_env=None, stop=None, waited=lambda: 0, more=None, spill=None, spill_note=""):
    """Run one turn, emit events as lines arrive, return dict(session, verdict, detail, reply).
    `stop` is asked about once a second until the harness has exited; when it returns a reason the turn is killed and ends 'blocked' with it.
    `waited` says how many seconds of this turn went into waiting for somebody's answer: those do not use up `limit_s`.
    `more` gives the words that came for it meanwhile: None, or (text, settle). A harness that steers gets them as they come, not when its
    turn is over; settle(True) once they are written to it, settle(False) when they could not be, so they go to its next turn.
    `spill` is the file a message too long for the command line of a harness that takes it there is written to, whole."""
    base.dir = str(work)   # PWD below too: a harness that takes its project from it never takes the folder the software was started in
    started, awake = time.time(), Awake()
    try:
        if base.read_only and base.holds_read_only is False:
            raise Stop(CANNOT_START.format(title=base.title))
        base.before(work)
        base.preflight(model)   # the host's own look at the route, for every seat and every turn
        data, args = base.words(prompt), base.argv(prompt, session, model)
        if not base.stdin_prompt and too_long(args):   # never cut short: it is told the message is in the file, and the record says so
            Path(spill).write_text(prompt, encoding='utf-8')
            shown = Path(os.path.relpath(spill, work)).as_posix() if Path(spill).resolve().is_relative_to(Path(work).resolve()) else Path(spill).name
            emit('condition', text=SPILLED.format(n=len(prompt), path=shown))
            note = '\n\n'.join(filter(None, (base.persona, '\n'.join(filter(None, (LONG.format(path=shown), spill_note))))))
            args = base.argv(note, session, model)
        if (why := stop() if stop else None) or awake() - waited() > limit_s:   # its checks may take a while: nothing starts after a stop
            return dict(session=session, verdict='blocked' if why else 'timeout', detail=why or '', reply='')
    except UnicodeEncodeError:   # nothing is sent rather than an empty or garbled message
        return dict(session=session, verdict='blocked', detail=UNSENT, reply='')
    except Stop as why:   # the harness refuses before it starts (a login that bills by use): nothing is sent
        return dict(session=session, verdict='blocked' if why.resets is None else 'quota', detail=str(why), reply='', resets_at=why.resets or None)
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1', PWD=str(work), **base.env(), **(extra_env or {}))   # once its route is known (a key it takes goes to it alone)
    try:
        proc = spawn(args, cwd=str(work), env={k: v for k, v in env.items() if v is not None and k not in ('CREATOR_WINDOW_KEY', 'CREATOR_SPEND_KEY', 'CREATOR_RECENTS', 'CREATOR_LOOK')}, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=HIDE, member=base.name,
                     stdin=subprocess.PIPE if base.stdin_prompt else subprocess.DEVNULL)
        getattr(base, 'spawned', lambda _: None)(proc)   # a base that hands its program something only it may take (the routed key)
    except OSError as error:   # the program is not on this computer, or cannot be started here: said by name, never as a fault of the software
        from . import lowbox
        if isinstance(error, lowbox.Blocked):   # the isolation is on and this one does not start in it: the software says so itself, with the way out
            return dict(session=session, verdict='blocked', reply='', detail=error.strerror or str(error))
        return dict(session=session, verdict='blocked', reply='', detail=(f'这台电脑上找不到 {base.title} 的程序' if isinstance(error, FileNotFoundError) else
                    f'{base.title} 的程序在这台电脑上启动不了（{error.strerror or error}）') + '。装好它，或者点这位成员工牌上的齿轮，换一个已经装好的 AI 再试。')
    lines, errors, unsent, outbox, written, closed, lively = queue.Queue(), [], [], queue.Queue(), queue.Queue(), [False], [awake() - waited()]
    handed, crossed = [], [0]   # words written to it; how many of them its next step will carry (a tool ended, or its turn did, since)

    def read(kind):   # words written while it works reach it at its next model step: only then are they recorded as got
        if kind == 'tool_end' or base.over():
            crossed[0] = len(handed)
        elif kind in ('say', 'saying', 'tool', 'usage') and crossed[0]:
            [item[1](True) for item in handed[:crossed[0]]]
            del handed[:crossed[0]]
            crossed[0] = 0

    def pump():
        for ln in proc.stdout:
            lines.put(ln)
        lines.put(None)

    delivery = 'unknown'
    received = False
    base.accepted = False

    def feed():   # a harness that has not read its input yet holds up whoever writes it: the turn below must hear a stop and its limit meanwhile
        nonlocal delivery
        item = None
        try:
            # A failed buffered write can already have sent a prefix. Start with one byte,
            # so only failure before even that byte is accepted proves non-delivery.
            try:
                pipe = proc.stdin.raw if isinstance(proc.stdin, io.BufferedWriter) else proc.stdin
                if data and pipe.write(data[:1]) == 0:
                    raise BrokenPipeError()
            except BrokenPipeError:
                delivery = 'unsent'
                raise
            if len(data) > 1 and proc.stdin.write(data[1:]) != len(data) - 1:
                raise BrokenPipeError()
            proc.stdin.flush()
            while base.steers and (item := outbox.get()):   # words said meanwhile go the same way, never from the thread that hears a stop
                try:
                    chunk = base.words(item[0])
                except UnicodeEncodeError:   # not sendable now; its next turn says so before anything starts
                    item, _ = None, item[1](False)
                    continue
                proc.stdin.write(chunk)
                proc.stdin.flush()
                written.put(item)   # settled once its next step shows it has them (see read)
                item = None
            proc.stdin.close()
        except OSError:   # it ended, or was stopped, before taking all of it
            pass
        except BaseException as error:   # anything else: the turn must not go on as if it had been told
            unsent.append(error)
        if item:
            item[1](False)

    def heard():   # a reason to end the turn now, if one has come
        if unsent or awake() - waited() > limit_s:
            return ('blocked', NOT_SENT) if unsent else ('timeout', '')
        if base.silent_s and awake() - waited() - lively[0] > base.silent_s:   # a harness that goes silent when its stream breaks (for minutes each time)
            return ('channel', SILENT.format(n=round(base.silent_s / 60)))
        if awake() - waited() - lively[0] > STUCK_S:   # nothing from it for that long, time spent waiting for answers aside
            return ('blocked', STUCK.format(n=round(STUCK_S / 60)))
        why = stop() if stop else None
        return ('blocked', why) if why else None

    def steer():   # in the listening thread only: hands words to the writer, never writes itself
        while not written.empty():
            handed.append(item := written.get())
            emit('steered', text=item[0][:300])
        if not base.steers or closed[0]:
            return
        if base.over():
            closed[0] = True
            outbox.put(None)   # it waits for more words until told there are none
        elif more and (item := more()):
            outbox.put(item)

    threading.Thread(target=pump, daemon=True).start()
    threading.Thread(target=lambda: errors.extend(ln.decode('utf-8', 'replace') for ln in proc.stderr), daemon=True).start()
    feeder = threading.Thread(target=feed if base.stdin_prompt else None, daemon=True)
    feeder.start()
    reply, closing, acted, last, quiet, stopped = [], 0, False, time.time(), False, None
    while stopped is None:
        if stopped := heard():
            break
        steer()
        try:
            line = lines.get(timeout=1)
        except queue.Empty:
            if not quiet and time.time() - last > idle_s:
                quiet = True
                emit('quiet', seconds=round(time.time() - last))
            continue
        if line is None:
            break
        last, quiet, lively[0] = time.time(), False, awake() - waited()
        try:
            for event in base.parse(line.decode('utf-8', 'replace').strip()):
                kind = event.pop('kind')
                if kind in ('say', 'saying', 'tool', 'tool_end'):
                    received = True
                if kind == 'session':
                    session = event['id']
                elif kind == 'say':
                    reply.append(event['text'])
                elif kind not in ('usage', 'condition', 'saying', 'compacted'):   # what it says after its last action is its answer; the rest it said along the way
                    acted, closing = True, len(reply) if kind == 'tool' else closing
                emit(kind, **event)
                read(kind)
                if kind == 'tool' and (cli := launches(base, event.get('name'), event.get('args'))):
                    raise Stop(NO_LAUNCH.format(name=cli))
        except Stop as why:
            for event in why.events:
                emit(event.pop('kind'), **event)
            stopped = (why.verdict, str(why))
        except BaseException:
            kill_tree(proc)   # a fault in the listener must not leave the harness running on its own
            ended(proc, (proc.stdout, proc.stderr))
            raise
    outbox.put(None)
    while not stopped and (proc.poll() is None or feeder.is_alive()):   # output closed, it or the words to it may still be going: a stop and the limit hold here too
        stopped = heard()
        time.sleep(0 if stopped else 0.2)
    if stopped:
        kill_tree(proc)
    ended(proc, (None if feeder.is_alive() else proc.stdin, proc.stdout, proc.stderr), wait=10 if stopped else None)   # a writer still stuck keeps its pipe: never wait for it
    while not outbox.empty():   # words it never got go to its next turn
        (item := outbox.get()) and item[1](False)
    while not written.empty():
        handed.append(item := written.get())
        emit('steered', text=item[0][:300])
    [item[1](not stopped) for item in handed]   # its turn ran to its end: it took them; stopped before its next step: it never read them
    for event in base.finish(session, started):
        emit(event.pop('kind'), **event)
    base.stderr = ''.join(errors)
    base.returncode = proc.poll()   # for a judge that tells a failed exit from a clean one (None: it has not exited)
    verdict = stopped or (('blocked', NOT_SENT) if unsent else None) or base.judge(session, started)   # the writer is done by now: what went wrong for it is all there
    if verdict and verdict[0] == 'channel' and errors:
        verdict = (verdict[0], f'{verdict[1]} {"".join(errors)[-300:].strip()}')
    if verdict is None:
        verdict = ('ok', '') if reply or acted else ('empty', ''.join(errors)[-500:])
    receipt = {}
    if base.stdin_prompt and verdict[0] == 'channel':
        cause = '' if stopped or unsent else base.told_why()   # turned down in so many words: it had them, and the user hears why
        receipt = dict(delivery='received' if received or getattr(base, 'accepted', False) or cause and delivery == 'unknown' else delivery, **({'cause': cause} if cause else {}))
        if receipt['delivery'] == 'unknown':
            receipt['tell'] = '没法确认 AI 有没有收到这句话。原话还在对话里，请先核对进度，再决定要不要重发。'
    return dict(session=session, **receipt, verdict=verdict[0], detail=verdict[1], resets_at=verdict[2] if len(verdict) > 2 else None, worked=awake() - waited(),   # when the limit it hit lifts, if it said; its time at work
                # each piece as the window showed it and the timeline keeps it
                reply='\n\n'.join(p.strip() for p in (reply[closing:] or reply) if p.strip()))
