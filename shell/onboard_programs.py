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
    'kimi': dict(title='Kimi Code', names=('kimi',), places=('{KIMI_INSTALL_DIR}/bin/kimi.exe', '{USERPROFILE}/.kimi-code/bin/kimi.exe')),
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
# WorkBuddy（腾讯的桌面 AI 办公软件）：没有给本机别的程序用的命令行、ACP 或 SDK，命令行和 ACP 是同一家的 CodeBuddy Code 才有
#   （workbuddy.ai/docs/cli/acp）；它唯一的对外接口是开放平台的 OAuth 应用（open.workbuddy.cn/docs/openapi），要先注册开发者和应用、
#   client_secret 放在服务端，任务跑在它的云沙箱里。所以走 CodeBuddy Code，填 CodeBuddy 的 API Key。
# Zcode（智谱的桌面编程软件 ZCode，zcode.z.ai）：官方没有命令行、ACP、SDK 或本机接口，模型用的是用户在它设置里填的智谱 API Key 或
#   GLM Coding Plan，凭据加密存放；第三方桥 zcode-acp 用的是没公开的无头模式，不接。所以走引导里的智谱 GLM，填同一把 Key。
DESKTOP = {
    'workbuddy': dict(title='WorkBuddy', marks=('workbuddy',), dirs=('{APPDATA}/CodeBuddyExtension', '{APPDATA}/WorkBuddy'), why='no-interface', instead='workbuddy'),
    'zcode': dict(title='Zcode', marks=('zcode', 'z code'), dirs=('{LOCALAPPDATA}/Programs/ZCode', '{APPDATA}/ZCode'), why='no-interface', instead='zhipu'),
    # ChatGPT 桌面版（微软商店装的，包名 OpenAI.Codex，WindowsApps 里的 chatgpt-desktop.exe 是它的别名）：聊天窗口本身接不了，
    # 软件用的是它带的 Codex 命令行（PROGRAMS 的 codex），要用 ChatGPT 账号登录。商店应用不进卸载项，只认它的包文件夹
    'chatgpt': dict(title='ChatGPT 桌面版', marks=(), dirs=('{LOCALAPPDATA}/Packages/OpenAI.Codex_2p2nqsd0c76g0', '{LOCALAPPDATA}/Packages/OpenAI.ChatGPT-Desktop_2p2nqsd0c76g0'),
                    why='no-interface', instead='codex'),
    # 别的常见桌面版和编辑器也认出来：只认装没装，页面照实说「认出了，但接不了」和该改用哪一家（instead 是那一家的卡
    # 没有能走通的就是 None）。商店应用认包文件夹；名字容易撞上命令行版的（Claude、Kimi、Antigravity）不认卸载项的名字。
    # unmarks：卸载项名字里带这些的不算（Kimi Code CLI 也叫 Kimi）。dirs 里带 * 的按通配找（VS Code 的 Copilot 扩展文件夹带版本号）
    'claude-desktop': dict(title='Claude 桌面版', marks=(), dirs=('{LOCALAPPDATA}/Packages/Claude_pzs8sxrjxfjjc', '{LOCALAPPDATA}/AnthropicClaude'), why='no-interface', instead='claude'),
    'kimi-desktop': dict(title='Kimi 桌面版', marks=('kimi',), unmarks=('code', 'cli'), dirs=(), why='no-interface', instead='kimi'),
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
    'doubao': dict(title='豆包', marks=('豆包', 'doubao'), dirs=(), why='no-interface', instead=None),
    'yuanbao': dict(title='腾讯元宝', marks=('元宝', 'yuanbao'), dirs=(), why='no-interface', instead=None),
    'ms-copilot': dict(title='Microsoft Copilot', marks=(), dirs=('{LOCALAPPDATA}/Packages/Microsoft.Copilot_8wekyb3d8bbwe', '{ProgramFiles(x86)}/Microsoft/Copilot/Application'),
                       why='no-interface', instead=None),
}
WORKBUDDY = DESKTOP['workbuddy']

# 软件自己代装时放的位置（programs_dir() 下面）：和 onboard_install.py 的摆法一致
OWN = {'kimi': ('kimi', 'kimi.exe'), 'opencode': ('opencode', 'opencode.exe'), 'codebuddy': ('codebuddy', 'codebuddy.exe'),
       'dsh': ('dsh', 'dsh.cmd'), 'mcode': ('mcode', 'mcode.cmd')}


def programs_dir(env=None):
    """软件自己代装的程序放在哪（本机用户的 LocalAppData 下，不要管理员）。CREATOR_PROGRAMS_DIR 可以改，测试和自查用。
    shell/onboard-ipc.cjs 的 programsDir 用同一个算法，shell/tests 对过两边。"""
    from shell import program_finder
    return program_finder.programs_dir(env)


# 本机转写要的文件（和 plugins/material/local_asr.py 的 FILES 同一份，tests 对过）：软件代装在 programs/asr，CREATOR_LOCAL_ASR_DIR 可以换地方
ASR_FILES = ('sherpa-onnx-c-api.dll', 'onnxruntime.dll', 'c-api.h', 'sense-voice/model.int8.onnx', 'sense-voice/tokens.txt', 'silero_vad.onnx')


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
    return [str(root / folder) for folder in ('kimi', 'opencode', 'codebuddy', 'dsh', 'mcode', 'ffmpeg')] + [d for d in found if isinstance(d, str) and os.path.isabs(d) and os.path.isdir(d)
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


def ask(argv, wait=None, keep=()):
    """跑一条不连模型的查询，回 (退出码, 输出) 或 None（起不来、等太久）。不弹窗口，不读标准输入，在系统临时文件夹里跑。
    默认剥离各厂商凭据环境变量，仅在显式传 keep 时放行本家所需变量。
    它和它起的子进程绑在一起（核心的 spawn，Windows 的作业对象）：等太久时一起结束，不会因为孙进程还占着输出就一直等。"""
    try:
        from core.bases.base import spawn, kill_tree, release, clean_vendor_env
    except ImportError:   # 核心不在时（单独测这个文件）：普通起法且仍剥离常见厂商凭据
        spawn, kill_tree, release, clean_vendor_env = None, (lambda p: p.kill()), (lambda p: None), None
    extra = quiet_env(argv)
    keep_set = keep if keep is not None else ()
    if clean_vendor_env is not None:
        base_env = clean_vendor_env(os.environ, keep=keep_set)
    else:
        allowed = {k.upper() for k in keep_set if isinstance(k, str) and k}
        drop_prefixes = ('ANTHROPIC_', 'CLAUDE_CODE_', 'OPENAI_', 'CODEX_', 'GEMINI_', 'GOOGLE_', 'AWS_', 'AGY_', 'DEEPSEEK_', 'KIMI_', 'MOONSHOT_', 'MINIMAX_')
        base_env = {k: v for k, v in os.environ.items() if k.upper() in allowed or not any(k.upper().startswith(p) for p in drop_prefixes)}
    run_env = {**base_env, **extra} if extra else base_env
    try:
        kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=HIDE, cwd=os.environ.get('TEMP') or None,
                  env=run_env)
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
        try:
            from core.bases.claude import Claude
            keep = Claude().kept_env()
        except ImportError:
            keep = None
        done = ask([*argv, 'auth', 'status'], keep=keep)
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
    if pid == 'kimi':
        return kimi_login(argv)['signedIn']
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
    if pid == 'gemini':   # 共用 core/bases/gemini.py 的 resolve_auth，只看配置类型名、环境变量存在性和登录文件，不读密钥值
        home = Path(os.environ.get('GEMINI_CLI_HOME') or os.environ.get('USERPROFILE') or Path.home())
        try:
            from core.bases.gemini import resolve_auth as gemini_resolve_auth
            return gemini_resolve_auth(home)[1]
        except ImportError:
            return (home / '.gemini' / 'oauth_creds.json').is_file() or bool((os.environ.get('GEMINI_API_KEY') or '').strip())
    return None   # dsh、opencode、codebuddy：程序本身不用登录，能不能用看这家的 API Key 存了没有


# `kimi provider list` 一行一个线路：「<编号>  type=<种类>  models=<几个>  source=<来源>」。来源只有三种（Kimi Code 2.6.3 的 providerSourceLabel）：
# oauth（登录的 Kimi 账号）、inline（Key 写在它自己的设置里）、apiJson(<网址>)（从线路清单导进来的，也是自带 Key）。一个都没有时打「No providers configured.」。
# 带 --json 的那种会把设置原样打出来（连 Key 一起），所以不用。
KIMI_ROW = re.compile(r'^\S+\s+type=\S*\s+models=\d+\s+source=(oauth|inline|apiJson\(.*\))\s*$', re.M)


def kimi_login(argv):
    """Kimi Code 登录的是什么：{signedIn, how, problem}。how：account（Kimi 账号）、key（它自己设置里配的 API Key，可能按量花钱，要用户点头）、
    None；problem：slow（等不到回话）、failed（退出码不是 0）、format（输出认不出来），认出来了是 None。原来只认 source=oauth
    用自己 API Key 的一律判成没登录，等不到、认不出也不说为什么。"""
    done = ask([*argv, 'provider', 'list'])
    if not done:
        return dict(signedIn=None, how=None, problem='slow')
    if done[0] != 0:
        return dict(signedIn=None, how=None, problem='failed')
    sources = KIMI_ROW.findall(done[1])
    if 'oauth' in sources:
        return dict(signedIn=True, how='account', problem=None)
    if sources:
        return dict(signedIn=True, how='key', problem=None)
    if 'No providers configured' in done[1]:
        return dict(signedIn=False, how=None, problem=None)
    return dict(signedIn=None, how=None, problem='format')


def _codex_env_or_custom():
    """与 core/bases/codex.py 共用配置判定：自定义接口（requires_openai_auth=false 或带 env_key）及 CODEX_API_KEY（不读任何 Key 值）。"""
    try:
        home = Path(os.environ.get('CODEX_HOME') or Path(os.environ.get('USERPROFILE') or Path.home()) / '.codex')
    except RuntimeError:
        home = None
    try:
        from core.bases.codex import codex_config_mode
        custom_mp, no_openai_auth, env_key = codex_config_mode(home=home)
    except ImportError:
        import tomllib
        try:
            cfg = tomllib.loads((home / 'config.toml').read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, UnicodeError):
            cfg = {}
        mp = cfg.get('model_provider')
        providers = cfg.get('model_providers') if isinstance(cfg.get('model_providers'), dict) else {}
        custom_mp = mp if isinstance(mp, str) and mp and mp != 'openai' else None
        pinfo = providers.get(custom_mp) if custom_mp and isinstance(providers.get(custom_mp), dict) else {}
        no_openai_auth = bool(custom_mp and pinfo.get('requires_openai_auth') is False)
        env_key = pinfo.get('env_key') if custom_mp and isinstance(pinfo.get('env_key'), str) and pinfo.get('env_key') else None
    if custom_mp and no_openai_auth:
        return 'custom'
    if custom_mp and env_key and (os.environ.get(env_key) or '').strip():
        return 'key'
    if not custom_mp and (os.environ.get('CODEX_API_KEY') or '').strip():
        return 'key'
    return None


def codex_login(argv):
    """Codex 登录的是什么：{signedIn, how, problem}，和 kimi_login 一样的形状。ChatGPT 账号、API Key 及自定义接口登录均支持（对齐 core/bases/codex.py）。
    按 `codex exec` 实际生效顺序，先认自定义接口与 CODEX_API_KEY；用 API Key 登录时只看开头那几个词，不留原文。"""
    try:
        from core.bases.codex import Codex
        keep = Codex().kept_env()
    except ImportError:
        keep = None
    done = ask([*argv, 'login', 'status'], keep=keep)
    if not done:
        return dict(signedIn=None, how=None, problem='slow')
    override = _codex_env_or_custom()
    if override:
        return dict(signedIn=True, how=override, problem=None)
    text = done[1]
    if 'Not logged in' in text:
        return dict(signedIn=False, how=None, problem=None)
    if 'ChatGPT' in text:
        return dict(signedIn=True, how='account', problem=None)
    if 'api key' in text.lower():
        return dict(signedIn=True, how='key', problem=None)
    if 'logged in' in text.lower():
        return dict(signedIn=True, how='account', problem=None)
    return dict(signedIn=None, how=None, problem='format' if done[0] == 0 else 'failed')


LOGINS = {'kimi': kimi_login, 'codex': codex_login}   # 回 {signedIn, how, problem} 的那几个；别的只回 signedIn


def look(pid):
    """一个程序：None 是没装；装了回 {id, title, signedIn, how, problem, version, path}（path 只给后端用，不交给页面）。
    how、problem 目前只有 Kimi Code 和 Codex 给（见 kimi_login、codex_login），别的是 None。"""
    from shell import program_finder
    found = list(program_finder.candidates(pid))
    if not found:
        return None
    via, path = found[0]
    out = dict(id=pid, title=PROGRAMS[pid]['title'], signedIn=None, how=None, problem=None, version=None, path=str(path), via=via, failed=[])

    def ask_one(argv):
        with ThreadPoolExecutor(2) as pool:
            version = pool.submit(version_of, argv)
            signed = pool.submit(LOGINS[pid], argv) if pid in LOGINS else pool.submit(signed_in, pid, argv)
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
        for via2, other in found[1:]:
            ok, said = program_finder.runs(other)
            if ok and argv_of(other) is not None:
                out.update(path=str(other), via=via2, version=said, signedIn=None, how=None, problem=None)
                ask_one(argv_of(other))
                break
            out['failed'].append(dict(path=str(other), via=via2, why=said))
    return out


def _uninstall_names():
    """HKCU、HKLM 卸载项里的显示名（只读）。"""
    if os.name != 'nt':
        return []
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
    folder = False
    for place in info['dirs']:
        if program_finder.fake_only() and not re.match(r'\{(USERPROFILE|LOCALAPPDATA|APPDATA)\}', place):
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


def workbuddy():
    """WorkBuddy 桌面软件装没装（见 desktop）。"""
    return desktop('workbuddy')


LOOKED = '看已装的AI.json'   # core/bases/__init__.py 的 LOOKED，同一个名字：放在核心的用户目录里，成员改不了


def on_path():
    """把找程序记录里的文件夹（path_dirs）补进这个进程自己的 PATH：刚认完程序，同一个进程里接着用 shutil.which 找（ACP 接入单的 acp.find）就找得到。"""
    have = {os.path.normcase(os.path.abspath(d)) for d in os.environ.get('PATH', '').split(os.pathsep) if d}
    add = [d for d in path_dirs() if os.path.normcase(os.path.abspath(d)) not in have]
    if add:
        os.environ['PATH'] = os.pathsep.join([os.environ.get('PATH', ''), *add])
    return add


def remember_look(look):
    """记下用户答的「看不看电脑上已装的 AI」，核心查成员清单时照它：不看就只查软件自己代装的程序，不起用户自己装的。记不下来只是首页照旧查。"""
    from shell import program_finder
    try:
        folder = program_finder.user_dir()
        folder.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(dict(look=bool(look))).encode('utf-8')
        program_finder.vouch(folder / LOOKED, raw)
        (folder / (LOOKED + '.tmp')).write_bytes(raw)
        (folder / (LOOKED + '.tmp')).replace(folder / LOOKED)
    except OSError:
        pass


def own_only():
    """用户不让看时（引导里选了「不用看」）：只列软件自己代装在 programs 下面的程序，只看文件在不在，不起它们，不看注册表、开始菜单和别的文件夹。"""
    out = {}
    for pid, (folder, name) in OWN.items():
        p = programs_dir() / folder / name
        if p.is_file():
            out[pid] = dict(id=pid, title=PROGRAMS[pid]['title'], signedIn=None, how=None, problem=None, version=None, path=str(p), via='bundled', failed=[])
    return out


def scan():
    """整份：{程序编号: {id, title, signedIn, how, problem, version, path, ...}}，没装的不列。几个程序一起查。
    装了也接不了的桌面软件（WorkBuddy、Zcode）带 usable=False、why、instead。"""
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
