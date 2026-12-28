"""第一次打开时的引导：认出这台电脑上装了哪些 AI 程序、能不能用、登录没有。

只读、快、不弹窗口、不起会话：每个程序只找文件、跑它自己不连模型的查询（--version、auth status 这类），几个程序一起查，
整份一般两三秒。不读任何程序的登录令牌：登录没有只看程序自己说的，或者看凭据文件在不在，不打开它。
软件自己代装的程序放在 programs_dir() 下面（见 shell/onboard_install.py），主进程把那几个文件夹追加在自己的 PATH 最后面，
所以这里和核心的底座（core/bases，shutil.which）找到的是同一个：用户自己装的排在前面，以 PATH 上第一个为准。
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
# agy 每次被调用，离它上次检查更新过了 15 分钟，就自己起一个后台更新进程；那个进程开新控制台、被系统的默认终端接过去，桌面上闪一下终端窗口
# （查实过：它的日志 auto_updater.go「Spawned background update process」和自查里闪窗的时刻对得上）。认程序只是读一下，不该顺带让它更新自己：
# 只给这一次调用设它自己认的开关，不改它的配置。值要写 true，写 1 它照样更新。核心列模型（core/bases/antigravity.py）同样设。
QUIET = {'agy': {'AGY_CLI_DISABLE_AUTO_UPDATE': 'true'}}
APP = '小薇'   # 和 core/bases/base.py 的 USER_DIR_NAME 同一个名字
WAIT = 20   # 一个查询最多等这么久；等不到当成不知道（None），不当成没装

# 程序编号：标题、命令名、找不到时再看的官方位置（环境变量开头的那一截按 os.environ 展开）、核心底座认的「用户自己指定路径」变量
PROGRAMS = {
    'claude': dict(title='Claude Code', names=('claude',), own='CREATOR_CLAUDE', places=('{USERPROFILE}/.local/bin/claude.exe',)),
    # 商店版 ChatGPT 应用（包名 OpenAI.Codex）自带的 codex.exe、旧版拷到 %LOCALAPPDATA%\OpenAI\Codex\bin\<编号>\ 的那份：路径带版本号，归 core/bases/base.py 的 CARRIED
    'codex': dict(title='Codex', names=('codex',), own='CREATOR_CODEX', places=('{LOCALAPPDATA}/Programs/OpenAI/Codex/bin/codex.exe',)),
    'agy': dict(title='Antigravity', names=('agy',), own='CREATOR_ANTIGRAVITY', places=('{LOCALAPPDATA}/agy/bin/agy.exe',)),
    'mcode': dict(title='MiniMax Code', names=('mcode',), places=('{MCODE_INSTALL_DIR}/mcode.cmd', '{USERPROFILE}/.minimax-code/mcode.cmd')),
    # DeepSeek Harness 桌面版（官方 NSIS 安装包，只装给当前用户，安装目录可改）自带同一个 dsh：<安装目录>\resources\runtime\cli\bin\dsh.cmd，
    # 用它自己的「DeepSeek Harness.exe」当 Node 跑，不开窗口；只有用户在它菜单里点「管理 dsh 命令… → 安装」才进 PATH。
    # carrier：(桌面程序的文件名, 命令在它旁边的哪个文件夹)，卸载项的安装位置和图标、开始菜单的快捷方式指到这个桌面程序时，去那个文件夹里找
    'dsh': dict(title='DeepSeek Harness', names=('dsh',), places=('{LOCALAPPDATA}/Programs/DeepSeek Harness/resources/runtime/cli/bin/dsh.cmd',),
                carrier=('DeepSeek Harness.exe', 'resources/runtime/cli/bin')),
    'opencode': dict(title='OpenCode', names=('opencode',), own='CREATOR_OPENCODE'),
    'codebuddy': dict(title='CodeBuddy Code', names=('codebuddy', 'cbc'), places=('{LOCALAPPDATA}/codebuddy/bin/codebuddy.exe',)),
    # Gemini CLI（谷歌，npm 装在 %APPDATA%/npm/gemini.cmd）：核心有底座（core/bases/gemini.py），引导也认得
    'gemini': dict(title='Gemini 命令行版', names=('gemini',), own='CREATOR_GEMINI'),
}
# 装了也接不了的桌面软件：只认装没装，不当底座，不打开它们的任何文件和登录。页面照 why 当场说为什么，instead 是引导里能走通的那一家。
# 认法只看卸载项里的显示名（marks）和几个文件夹在不在（dirs，环境变量开头的按 os.environ 展开），文件夹里面不看。
# Zcode（智谱的桌面编程软件 ZCode，zcode.z.ai）：官方没有命令行、ACP、SDK 或本机接口，模型用的是用户在它设置里填的智谱 API Key 或
#   GLM Coding Plan，凭据加密存放；第三方桥 zcode-acp 用的是没公开的无头模式，不接。所以走引导里的智谱 GLM，填同一把 Key。
DESKTOP = {
    'zcode': dict(title='Zcode', marks=('zcode', 'z code'), dirs=('{LOCALAPPDATA}/Programs/ZCode', '{APPDATA}/ZCode'), why='no-interface', instead='zhipu'),
    # ChatGPT 桌面版（微软商店装的，包名 OpenAI.Codex，WindowsApps 里的 chatgpt-desktop.exe 是它的别名）：聊天窗口本身接不了，
    # 软件用的是它带的 Codex 命令行（PROGRAMS 的 codex），要用 ChatGPT 账号登录。商店应用不进卸载项，只认它的包文件夹
    'chatgpt': dict(title='ChatGPT 桌面版', marks=(), dirs=('{LOCALAPPDATA}/Packages/OpenAI.Codex_2p2nqsd0c76g0', '{LOCALAPPDATA}/Packages/OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0'),
                    why='no-interface', instead='codex'),
    # 别的常见桌面版和编辑器也认出来：只认装没装，页面照实说「认出了，但接不了」和该改用哪一家（instead 是那一家的卡
    # 没有能走通的就是 None）。商店应用认包文件夹；名字容易撞上命令行版的（Claude、Antigravity）不认卸载项的名字。
    # unmarks：卸载项名字里带这些的不算。dirs 里带 * 的按通配找（VS Code 的 Copilot 扩展文件夹带版本号）
    'claude-desktop': dict(title='Claude 桌面版', marks=(), dirs=('{LOCALAPPDATA}/Packages/Claude_pzs8sxrjxfjjc', '{LOCALAPPDATA}/AnthropicClaude'), why='no-interface', instead='claude'),
    'minimax-desktop': dict(title='MiniMax Code 桌面版', marks=(), dirs=('{LOCALAPPDATA}/Programs/MiniMax Code',), why='no-interface', instead='minimax'),
    'antigravity-ide': dict(title='Antigravity 桌面软件或编辑器', marks=(), dirs=('{LOCALAPPDATA}/Programs/antigravity', '{LOCALAPPDATA}/Programs/Antigravity IDE'), why='no-interface', instead='agy'),
    'cursor-ide': dict(title='Cursor 编辑器', marks=(), dirs=('{LOCALAPPDATA}/Programs/cursor',), why='no-interface', instead='acp-cursor'),
    'vscode-copilot': dict(title='VS Code 里的 GitHub Copilot', marks=(), dirs=('{USERPROFILE}/.vscode/extensions/github.copilot*',), why='no-interface', instead='acp-github-copilot'),
    'kiro-ide': dict(title='Kiro 编辑器', marks=(), dirs=('{LOCALAPPDATA}/Programs/Kiro',), why='no-interface', instead='acp-kiro'),
    'qoder-ide': dict(title='Qoder 编辑器', marks=(), dirs=('{LOCALAPPDATA}/Programs/Qoder',), why='no-interface', instead='acp-qoder'),
    'tongyi': dict(title='通义千问', marks=('通义', 'tongyi'), dirs=(), why='no-interface', instead='acp-qwen-code'),
    'windsurf': dict(title='Windsurf', marks=('windsurf',), dirs=('{LOCALAPPDATA}/Programs/Windsurf',), why='no-interface', instead=None),
    'trae': dict(title='Trae', marks=('trae',), dirs=('{LOCALAPPDATA}/Programs/Trae', '{LOCALAPPDATA}/Programs/Trae CN', '{LOCALAPPDATA}/Programs/TRAE SOLO',
                                                       '{LOCALAPPDATA}/Programs/TRAE SOLO CN'), why='no-interface', instead=None),
    'yuanbao': dict(title='腾讯元宝', marks=('元宝', 'yuanbao'), dirs=(), why='no-interface', instead=None),
    'ms-copilot': dict(title='Microsoft Copilot', marks=(), dirs=('{LOCALAPPDATA}/Packages/Microsoft.Copilot_8wekyb3d8bbwe', '{ProgramFiles(x86)}/Microsoft/Copilot/Application'),
                       why='no-interface', instead=None),
}

# 软件自己代装时放的位置（programs_dir() 下面）：和 onboard_install.py 的摆法一致
OWN = {'opencode': ('opencode', 'opencode.exe'), 'codebuddy': ('codebuddy', 'codebuddy.exe'),
       'dsh': ('dsh', 'dsh.cmd'), 'mcode': ('mcode', 'mcode.cmd')}
POSIX = os.name != 'nt'   # 苹果版：npm 装的命令在 <程序>/bin 里，没有后缀
if POSIX:
    OWN = {'opencode': ('opencode', 'opencode'), 'codebuddy': ('codebuddy', 'codebuddy'), 'dsh': ('dsh', 'bin/dsh'), 'mcode': ('mcode', 'bin/mcode')}
PATH_DIRS = ('opencode', 'codebuddy', 'dsh/bin', 'mcode/bin', 'ffmpeg') if POSIX else ('opencode', 'codebuddy', 'dsh', 'mcode', 'ffmpeg')
# 苹果上接不了的桌面软件只看「应用程序」里有没有这个名字的 App（系统的和用户自己的两处），不打开它
MAC_APPS = {'zcode': ('ZCode',), 'chatgpt': ('ChatGPT', 'Codex'), 'claude-desktop': ('Claude',), 'minimax-desktop': ('MiniMax Code', 'MiniMax'),
            'antigravity-ide': ('Antigravity', 'Antigravity IDE'), 'cursor-ide': ('Cursor',), 'kiro-ide': ('Kiro',), 'qoder-ide': ('Qoder',),
            'windsurf': ('Windsurf',), 'trae': ('Trae', 'Trae CN', 'TRAE SOLO', 'TRAE SOLO CN'), 'ms-copilot': ('Microsoft Copilot', 'Copilot')}


def programs_dir(env=None):
    """软件自己代装的程序放在哪（本机用户的 LocalAppData 下，不要管理员）。CREATOR_PROGRAMS_DIR 可以改，测试和自查用。
    shell/onboard-ipc.cjs 的 programsDir 用同一个算法，shell/tests 对过两边。"""
    from shell import program_finder
    return program_finder.programs_dir(env)


# 本机转写要的文件（和 plugins/material/local_asr.py 的 FILES 同一份，tests 对过）：软件代装在 programs/asr，CREATOR_LOCAL_ASR_DIR 可以换地方
ASR_FILES = ('sherpa-onnx-c-api.dll', 'onnxruntime.dll', 'c-api.h', 'sense-voice/model.int8.onnx', 'sense-voice/tokens.txt', 'silero_vad.onnx')
if sys.platform == 'darwin':
    ASR_FILES = ('libsherpa-onnx-c-api.dylib', 'libonnxruntime.dylib', *ASR_FILES[2:])


def asr_dir(env=None):
    env = os.environ if env is None else env
    return Path(env['CREATOR_LOCAL_ASR_DIR']) if env.get('CREATOR_LOCAL_ASR_DIR') else programs_dir(env) / 'asr'


def asr_ready(env=None):
    """本机转写装好了吗：要的文件都在。"""
    folder = asr_dir(env)
    return all((folder / f).is_file() for f in ASR_FILES)


def path_dirs(env=None):
    """主进程要追加到 PATH 后面的文件夹（顺序固定）：软件代装的那几个，再是上一遍认程序时在别处找到的 AI 程序所在的文件夹
    （核心用户目录里 找程序记录.json 的 dirs），排在代装的后面。和 shell/onboard-ipc.cjs 的 extendPath 同一个算法，shell/tests 对过两边。"""
    import json
    from shell import program_finder
    root = programs_dir(env)
    try:
        found = json.loads((program_finder.user_dir(env) / program_finder.RECORD).read_text(encoding='utf-8')).get('dirs') or []
    except (OSError, ValueError, AttributeError):
        found = []
    return [str(root / folder) for folder in PATH_DIRS] + [d for d in found if isinstance(d, str) and os.path.isabs(d) and os.path.isdir(d)
                                                                                                         and not program_finder.has_windowed(d)]


def _expand(place):
    def sub(m):
        value = os.environ.get(m[1])
        if not value:
            raise KeyError(m[1])
        return value
    try:
        return Path(re.sub(r'\{([\w()]+)\}', sub, place))   # ProgramFiles(x86) 带括号
    except KeyError:
        return None


def locate(pid):
    """这个程序在哪：Path 或 None。找法在 shell/program_finder.py：用户指定的路径、用户指过的位置、PATH、登录后的 PATH、
    官方安装位置、包管理器和版本管理器的位置、系统登记的已装软件、开始菜单的快捷方式、软件自己代装的位置，按这个顺序，只看文件在不在。
    名字和参数不变：shell/routes_store.py 的 installed() 也在用。"""
    from shell import program_finder
    return program_finder.locate(pid)


def argv_of(path):
    """真正要起的命令：npm 包装脚本（.cmd）不经 cmd.exe，直接起它背后的程序（和核心底座同一个解法，core/bases/base.py 的 command）。
    起的是带窗口的桌面软件时（command 拦下）回 None，当成起不来。"""
    try:
        from core.bases.base import command, Stop
    except ImportError:   # 核心不在时（单独测这个文件）：exe 直接起，包装脚本当成起不来
        return [str(path)] if Path(path).suffix.lower() == '.exe' else None
    try:
        return command(str(path), node=True)   # ask() starts it through the core's spawn, which sets ELECTRON_RUN_AS_NODE for a desktop app's own command line
    except Stop:
        return None


def quiet_env(argv):
    """这条命令起的程序要单次带的开关（QUIET）：按程序名认；agy 另外也认 CREATOR_ANTIGRAVITY 指的那个程序，不管它叫什么名字。"""
    if not argv:
        return None
    first, own = str(argv[0]), os.environ.get('CREATOR_ANTIGRAVITY')
    if own and os.path.normcase(os.path.abspath(own)) == os.path.normcase(os.path.abspath(first)):
        return QUIET['agy']
    return QUIET.get(Path(first).stem.lower())


def beside(env, program):
    """苹果：npm 装的命令是一个「#!/usr/bin/env node」的脚本，要在 PATH 上找得到 node；nvm、代装的那种，node 就在它旁边。它所在的文件夹补在这一次的 PATH 最后。"""
    folder = os.path.dirname(str(program))
    have = str(env.get('PATH') or '').split(os.pathsep)
    if os.path.isabs(folder) and folder not in have:
        env['PATH'] = os.pathsep.join([*(d for d in have if d), folder])
    return env


def ask(argv, wait=None):
    """跑一条不连模型的查询，回 (退出码, 输出) 或 None（起不来、等太久）。不弹窗口，不读标准输入，在系统临时文件夹里跑。
    它和它起的子进程绑在一起（核心的 spawn，Windows 的作业对象）：等太久时一起结束，不会因为孙进程还占着输出就一直等。"""
    try:
        from core.bases.base import spawn, kill_tree, release
    except ImportError:   # 核心不在时（单独测这个文件）：普通起法
        spawn, kill_tree, release = None, (lambda p: p.kill()), (lambda p: None)
    extra = quiet_env(argv)
    try:
        kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=HIDE, cwd=os.environ.get('TEMP') or None,
                  env={**os.environ, **extra} if extra else None)
        if POSIX:
            kw.update(cwd=tempfile.gettempdir(), env=beside({**os.environ, **(extra or {})}, argv[0]))
        proc = spawn(argv, **kw) if spawn else subprocess.Popen(argv, **kw)
    except (OSError, ValueError):
        return None
    try:
        out, err = proc.communicate(timeout=WAIT if wait is None else wait)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        try:
            proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        return None
    finally:
        release(proc)
    return proc.returncode, (out + b'\n' + err).decode('utf-8', 'replace')


VERSION = re.compile(r'(?<![\w.])v?(\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.]+)?)')


def version_of(argv):
    done = ask([*argv, '--version'])
    if not done or done[0] != 0:
        return None
    found = VERSION.search(done[1])
    return found[1] if found else None


def first_json(text):
    """输出里第一个 JSON 对象（程序在它后面还会打日志，日志里也有花括号）；没有回 None。"""
    at = text.find('{')
    if at < 0:
        return None
    try:
        return json.JSONDecoder().raw_decode(text[at:])[0]
    except ValueError:
        return None


def _minimax_login_file():
    """mcode 账号登录以后会有的凭据文件（只看在不在，不打开）。位置官方没写，是从它的包里看到的：<数据目录>/auth/prod/<cn 或 en>/mcode-public/auth.json。"""
    data = Path(os.environ.get('MINIMAX_DATA_DIR') or Path.home() / '.minimax')
    return any(p.is_file() for p in data.glob('auth/prod/*/mcode-public/auth.json'))


def signed_in(pid, argv):
    """这个程序自己登录了没有：True、False，或者 None（不用登录，或者查不出来）。"""
    if pid == 'claude':
        done = ask([*argv, 'auth', 'status'])
        if not done:
            return None
        info = first_json(done[1])
        return info.get('loggedIn') is True if isinstance(info, dict) else None
    if pid == 'codex':
        return codex_login(argv)['signedIn']
    if pid == 'agy':   # 不跑 agy models：它会另起后台进程，被系统转给终端程序弹出窗口（真弹过）；只看凭据管理器里它的登录在不在
        try:
            from core.bases.antigravity import signed_in as agy_signed_in
        except ImportError:
            return None
        return agy_signed_in()
    if pid == 'mcode':
        done = ask([*argv, 'provider', 'list', '--json'])
        if not done or done[0] != 0:
            return None
        info = first_json(done[1])
        if not isinstance(info, dict):
            return None
        rows = info.get('providers') or []
        active = next((r for r in rows if isinstance(r, dict) and r.get('active')), None)
        if not active:
            return False
        if active.get('kind') == 'minimax-oauth':
            return _minimax_login_file()
        return active.get('hasApiKey') is True
    if pid == 'gemini':   # 和核心一样只看 Google 登录记录在不在（core/bases/gemini.py 的 usable），不打开它
        return (Path(os.environ.get('USERPROFILE') or Path.home()) / '.gemini' / 'oauth_creds.json').is_file()
    return None   # dsh、opencode、codebuddy：程序本身不用登录，能不能用看这家的 API Key 存了没有


def codex_login(argv):
    """Codex 登录的是什么：{signedIn, how, problem}。核心的 Codex 底座只认 ChatGPT 账号登录（core/bases/codex.py 的 usable），
    用 API Key 登录的软件不支持：这里也判成不能用（how=key），不再当成能用、到配团队时才报「程序还没装好」。
    用 API Key 登录时它会打印打了码的 Key：只看开头那几个词，不留原文。"""
    done = ask([*argv, 'login', 'status'])
    if not done:
        return dict(signedIn=None, how=None, problem='slow')
    text = done[1]
    if 'Not logged in' in text:
        return dict(signedIn=False, how=None, problem=None)
    if 'ChatGPT' in text:
        return dict(signedIn=True, how='account', problem=None)
    if 'api key' in text.lower():
        return dict(signedIn=False, how='key', problem=None)
    return dict(signedIn=None, how=None, problem='format' if done[0] == 0 else 'failed')


LOGINS = {'codex': codex_login}   # 回 {signedIn, how, problem} 的那几个；别的只回 signedIn


def look(pid):
    """一个程序：None 是没装；装了回 {id, title, signedIn, how, problem, version, path}（path 只给后端用，不交给页面）。
    how、problem 目前只有 Codex 给（见 codex_login），别的是 None。"""
    from shell import program_finder
    found = iter(program_finder.candidates(pid))
    first = next(found, None)
    if first is None:
        return None
    via, path = first
    out = dict(id=pid, title=PROGRAMS[pid]['title'], signedIn=None, how=None, problem=None, version=None, path=str(path), via=via, failed=[])

    def ask_one(argv, *, checked=False):
        with ThreadPoolExecutor(2) as pool:
            version = None if checked else pool.submit(version_of, argv)
            signed = pool.submit(LOGINS[pid], argv) if pid in LOGINS else pool.submit(signed_in, pid, argv)
            if version is not None:
                out['version'] = version.result()
            got = signed.result()
            if pid in LOGINS:
                out.update(got)
            else:
                out['signedIn'] = got

    argv = argv_of(path)
    if argv is not None:
        ask_one(argv)
    if out['version'] is None:   # 第一个起不来：记下来；别处还找到几份的，起得来的换上（用户装了两份，PATH 上那份坏了）
        out['failed'].append(dict(path=str(path), via=via, why='起不来或查不出版本'))
        for via2, other in found:
            ok, said = program_finder.runs(other)
            if ok and argv_of(other) is not None:
                out.update(path=str(other), via=via2, version=said, signedIn=None, how=None, problem=None)
                ask_one(argv_of(other), checked=True)
                break
            out['failed'].append(dict(path=str(other), via=via2, why=said))
    return out


def _uninstall_names():
    """HKCU、HKLM 卸载项里的显示名（只读）。苹果没有卸载项：看「应用程序」里有哪些 App，回它们的名字。"""
    if POSIX:
        from shell import program_finder
        names = []
        for folder in () if program_finder.fake_only() else (Path('/Applications'), Path.home() / 'Applications'):
            try:
                names += [p.stem for p in folder.iterdir() if p.suffix == '.app']
            except OSError:
                continue
        return names
    import winreg
    names = []
    for hive, flags in ((winreg.HKEY_CURRENT_USER, 0), (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY), (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY)):
        try:
            root = winreg.OpenKey(hive, r'Software\Microsoft\Windows\CurrentVersion\Uninstall', 0, winreg.KEY_READ | flags)
        except OSError:
            continue
        with root:
            for i in range(4096):
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                try:
                    with winreg.OpenKey(root, sub) as key:
                        names.append(str(winreg.QueryValueEx(key, 'DisplayName')[0]))
                except OSError:
                    continue
    return names


def desktop(pid, names=None):
    """装了也接不了的桌面软件（DESKTOP）装没装：卸载项里有它，或者它的文件夹在。不看它的登录，不打开里面的任何文件。
    装了回 {id, title, signedIn: None, how: None, problem: None, version: None, path: None, usable: False, why, instead}。"""
    from shell import program_finder
    info = DESKTOP[pid]
    names = _uninstall_names() if names is None else names
    marked = any(m in n.lower() and not any(u in n.lower() for u in info.get('unmarks', ())) for n in names for m in info['marks'])
    marked = marked or POSIX and any(n in MAC_APPS.get(pid, ()) for n in names)
    folder = False
    for place in info['dirs'] if not POSIX else ('{HOME}/.vscode/extensions/github.copilot*',) if pid == 'vscode-copilot' else ():
        if program_finder.fake_only() and not re.match(r'\{(USERPROFILE|LOCALAPPDATA|APPDATA)\}' if not POSIX else r'\{HOME\}', place):
            continue   # 测试里不看系统级的文件夹（Program Files 这类），免得认到这台电脑真装的
        path = _expand(place)
        if path is None:
            continue
        if '*' in path.name:
            found = path.parent.is_dir() and any(p.is_dir() for p in path.parent.glob(path.name))
        else:
            found = path.is_dir()
        if found:
            folder = True
            break
    if not (marked or folder):
        return None
    return dict(id=pid, title=info['title'], signedIn=None, how=None, problem=None, version=None, path=None,
                usable=False, why=info['why'], instead=info['instead'])


LOOKED = '看已装的AI.json'   # core/bases/consent.py 的 ANSWER，同一个名字：放在核心的用户目录里，成员改不了


def on_path():
    """把找程序记录里的文件夹（path_dirs）补进这个进程自己的 PATH：刚认完程序，同一个进程里接着用 shutil.which 找（ACP 接入单的 acp.find）就找得到。"""
    have = {os.path.normcase(os.path.abspath(d)) for d in os.environ.get('PATH', '').split(os.pathsep) if d}
    add = [d for d in path_dirs() if os.path.normcase(os.path.abspath(d)) not in have]
    if add:
        os.environ['PATH'] = os.pathsep.join([os.environ.get('PATH', ''), *add])
    return add


def remember_look(look):
    """记下用户答的「看不看电脑上已装的 AI」：两套界面、设置、核心都照这一份，怎么算只在 core/bases/consent.py 一处。asked 说明是他自己答的：0.1.17 和以前没问就写过 {"look": true}，那种不算。记不下来报 OSError，不当成答过。"""
    from shell import program_finder
    folder = program_finder.user_dir()
    folder.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(dict(look=bool(look), asked=1)).encode('utf-8')
    program_finder.vouch(folder / LOOKED, raw)
    (folder / (LOOKED + '.tmp')).write_bytes(raw)
    (folder / (LOOKED + '.tmp')).replace(folder / LOOKED)


def own_only():
    """用户没点头让看时（没答，或者答了不看）：只列用户自己指过位置的和软件代装在 programs 下面的程序，只看文件在不在，不起它们，不看注册表、开始菜单和别的文件夹。"""
    from shell import program_finder
    out = {}
    for pid, path in program_finder.remembered().items():
        if pid in PROGRAMS and Path(path).is_file() and not program_finder.member_reachable(path):
            out[pid] = dict(id=pid, title=PROGRAMS[pid]['title'], signedIn=None, how=None, problem=None, version=None, path=path, via='remembered', failed=[], unseen=True)
    for pid, (folder, name) in OWN.items():
        p = programs_dir() / folder / name
        if pid not in out and p.is_file():
            out[pid] = dict(id=pid, title=PROGRAMS[pid]['title'], signedIn=None, how=None, problem=None, version=None, path=str(p), via='bundled', failed=[], unseen=True)
    return out


def seen_only(pid):
    """这个程序在（正拿它跑用户填的 Key），但用户没点头让看它自己登录了没有：只看文件，不起它，不问登录。没找到是 None。"""
    from shell import program_finder
    got = program_finder.find(pid)
    return dict(id=pid, title=PROGRAMS[pid]['title'], signedIn=None, how=None, problem=None, version=None, path=got['path'], via=got['via'], failed=[], unseen=True) if got['path'] else None


def keep_bundled(pid):
    """没点头让看电脑上的 AI、他也没指过这一家在哪：软件代装的那一份记成要用的（刚替他装好，或者他正要用它接一家），PATH 上他自己装的那份不顶替它。"""
    from core.bases import consent
    from shell import program_finder
    ours = own_only().get(pid)
    if not consent.answer() and ours and ours['via'] == 'bundled':
        program_finder.remember(pid, ours['path'])


def scan():
    """整份：{程序编号: {id, title, signedIn, how, problem, version, path, ...}}，没装的不列。几个程序一起查。
    装了也接不了的桌面软件（如 Zcode）带 usable=False、why、instead。"""
    from shell import program_finder
    tools, acps = tuple(program_finder.TOOLS), program_finder.acp_ids()
    with ThreadPoolExecutor(len(PROGRAMS) + len(tools) + len(acps) + 1) as pool:
        jobs = {pid: pool.submit(look, pid) for pid in PROGRAMS}
        names = pool.submit(_uninstall_names)
        helpers = {pid: pool.submit(program_finder.find, pid, True) for pid in tools}
        # ACP 接入单的程序：只看文件在不在，不起它们（用之前用户要在窗口里看过启动命令）；找到的文件夹记下来，核心和引导都从 PATH 上找得到
        others = {pid: pool.submit(program_finder.find, pid, False) for pid in acps}
        found = {pid: job.result() for pid, job in jobs.items()}
        listed = names.result()
        seen = {pid: job.result() for pid, job in helpers.items()}
        seen.update({pid: dict(job.result(), title=acps[pid][1]) for pid, job in others.items()})
    # 找到什么、没找到什么、在哪找过：记下来给设置页、反馈和主进程的 PATH 用（program_finder.record）
    keep = ('path', 'via', 'version', 'failed')
    program_finder.record({**{pid: dict({k: (v or {}).get(k) for k in keep}, title=PROGRAMS[pid]['title'],
                                        looked=list(program_finder.SOURCES) if not v else list(program_finder.SOURCES[:program_finder.SOURCES.index(v['via']) + 1]))
                              for pid, v in found.items()},
                           **{pid: dict(v, title=v.get('title') or program_finder.TOOLS[pid]['title']) for pid, v in seen.items()}})
    for pid in DESKTOP:
        found[pid] = desktop(pid, listed)
    return {pid: v for pid, v in found.items() if v}


if __name__ == '__main__':
    print(json.dumps({k: {f: v[f] for f in ('title', 'signedIn', 'version')} for k, v in scan().items()}, ensure_ascii=False, indent=1))
