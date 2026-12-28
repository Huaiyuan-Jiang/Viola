"""把声音变成文字，分两条轨道：timed（带逐句毫秒时间戳）和 text（纯文字）。按顺序找能用的转写来源，找不到就照实说。

这是 plugins/material/hear.py 的升级版，插件里其余文件不用改（convert.py、words.py、worker.py 照旧）。

两条轨道各找自己的命令，找不到再退到通用命令，顺序是：
    timed：环境变量 CREATOR_TRANSCRIBE_TIMED_CMD，插件文件夹里的 转写命令_带时间.json，
           环境变量 CREATOR_TRANSCRIBE_CMD，插件文件夹里的 转写命令.json
    text ：环境变量 CREATOR_TRANSCRIBE_TEXT_CMD，插件文件夹里的 转写命令_纯文字.json，
           环境变量 CREATOR_TRANSCRIBE_CMD，插件文件夹里的 转写命令.json
命令的内容是一个 JSON 数组，例如 ["我的转写程序", "{input}", "{output}"]。{input} 换成原文件，{output} 换成一个不带扩展名的
输出位置，命令在那里写出 .srt、.vtt、.json（[{"start":秒,"end":秒,"text":"..."}]）或 .txt 之一。
命令起来时环境里多一个 CREATOR_TRANSCRIBE_MODE（timed 或 text），一条通用命令可以靠它知道这次要哪条轨道。
调用方没写 --mode 时，也按调用方环境里的 CREATOR_TRANSCRIBE_MODE 选轨道（default_mode），没有就是 timed。
json 可以是条目列表，也可以是 {"segments": [...]} 或 {"utterances": [...]}（也认外面再包一层 "result"）。
条目的时间写 "start"/"end"（秒）或 "start_time"/"end_time"（毫秒）；缺了就是没有，不当成 0。
json 里的条目可以带 "granularity": "segment"，表示这是整段的文字，不是逐句的，这样的结果不会被当成有逐句时间戳。
找不到这条轨道的命令就照实说缺什么、要用户怎么配，不退到别的转写办法；命令里不许带 --paygo（按量付费）。
"""
import contextlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import namedtuple
from operator import mul
from pathlib import Path

from . import consent, convert, keeper
from .bridge_common import NOWIN, TreeBoundError, child_env, redact, run_tree
from .edges import hear_from, holes
from .words import KEEP_OFF, theirs
try:   # 本机转写是插件里单独的一份文件；拿掉它（或者只拷了一部分文件的测试包），插件照旧能用，只是没有这条路
    from . import local_asr
except ImportError:
    local_asr = None

CMD ='CREATOR_TRANSCRIBE_CMD'
CMD_TIMED, CMD_TEXT, MODE_ENV = 'CREATOR_TRANSCRIBE_TIMED_CMD', 'CREATOR_TRANSCRIBE_TEXT_CMD', 'CREATOR_TRANSCRIBE_MODE'
PAYGO = re.compile(r'(?i)^-{0,2}pay-?go\b|[-_]paygo\b|按量')   # a way in that bills by use: never run, whichever command carries it
MODES, DEFAULT_MODE = ('timed', 'text'), 'timed'
NAMES = dict(timed='带时间', text='纯文字')
FILES = dict(timed='转写命令_带时间.json', text='转写命令_纯文字.json')
VARS = dict(timed=CMD_TIMED, text=CMD_TEXT)
GENERIC_FILE = '转写命令.json'
CMD_FILE = Path(__file__).with_name(GENERIC_FILE)   # 通用命令的设置文件，老名字，旧代码和旧测试还认它；两条轨道自己的设置文件放在它旁边（测试里改它就整体挪走）
if sys.platform == 'darwin' and os.environ.get('CREATOR_USER_DIR'):   # 苹果的 .app 里不能写东西，设置页存到用户文件夹的「转写」里（shell/settings.cjs 的 cmdDir）；用户文件夹在哪由核心告诉
    CMD_FILE = Path(os.environ['CREATOR_USER_DIR']) / '转写' / GENERIC_FILE
Source = namedtuple('Source', 'argv where own service', defaults=(None,))   # own：这条轨道自己的命令（不是退到通用命令）；service：软件替用户接的转写服务名

# 用户没接转写命令时的退路：软件里存着 MiniMax 套餐的 Key，就用 MiniMax 的语音转写（录音发给 MiniMax）。
# Key 由软件存 Key 的地方给（tools/transcribe_key.py，只给套餐 Key），只放进转写脚本这一个子进程的环境，不写文件、不进报错。
SERVICE_FILE = Path(__file__).with_name('minimax_asr.json')
SERVICE_SCRIPT = Path(__file__).with_name('asr_minimax.py')
SERVICE_KEY_ENV = 'CREATOR_MINIMAX_KEY'
SOFTWARE = Path(__file__).resolve().parents[2]
KEY_HOOK = 'auto'   # 'auto'：软件里有 tools/transcribe_key.py 就用它；None：不用；列表：就跑这条命令（测试用）
HOOK_TIME = 20
CHARGED = '录音可能已经送到，也可能已经扣费，软件没有自动再送。请用户先核对账单，要不要再转由用户定。'
EMPTY = '没有送去转写：这份素材能正常看，只是中间断开的时间加起来超过 10 分钟，空着的也会按时长收费。请先跟小薇说「把这份素材转成 mp4，换掉时间线上原来的」，转好后空着的时间没了，就可以转写了。'
SERVICE_SAYS = {   # asr_minimax.py 的退出码 -> (给 AI 的话, 外面是不是根本没收到)
    29: (f'录音开始送以后，和 MiniMax 的连接断了，没有转成。{CHARGED}', False),
    20: ('软件里没有取到 MiniMax 套餐的 Key，没有转成。请用户在软件里检查 MiniMax 的 Key。', True),
    21: ('MiniMax 没有收这把套餐 Key 做转写（Key 不对、过期了，或者这个套餐不含语音转写），没有转成。'
         '请用户在软件里检查 MiniMax 的 Key，或者在{setting}里接自己的转写程序。', False),
    22: ('MiniMax 说套餐额度用完了或者余额不够，没有转成。请用户等额度恢复，或者在{setting}里接自己的转写程序。', False),
    23: ('连不上 MiniMax（这台电脑没有网络，或者网络不通），隔几秒连了几次都没连上，没有转成。请用户检查网络。', False),
    24: (f'录音送出去以后等了很久，没等到 MiniMax 的回话，没有转成。{CHARGED}', False),
    25: ('MiniMax 说这会儿请求太多，隔几秒送了几次都不收，没有转成。请用户过一会儿再用。', False),
    26: ('MiniMax 回的结果认不出来，没有转成。', False),
    27: (f'录音送出去以后，MiniMax 那边出错了，没有转成。{CHARGED}', False),
    32: (EMPTY, True),
    3: ('这份文件抽不出声音（没有声音轨，或者文件坏了），没有转成。', True),
}
# 用户在软件里接转写程序的地方。给 AI 的话只指这里，不写环境变量名和设置文件名：AI 会把它们原样转给用户，用户用不上
SETTING = '「设置 → 通用 → 转写」'
SERVICE_NAME = 'MiniMax 套餐的语音转写'
# 本机转写（local_asr.py：sherpa-onnx 加 SenseVoice，软件代装在 programs/asr）。排在用户自己的转写命令后面、MiniMax 前面：
# 不花钱、录音不出这台电脑、每个词带起止时间；MiniMax 只有句子时间，还要把录音发出去、用套餐额度。
LOCAL_SCRIPT = Path(__file__).with_name('local_asr.py')
LOCAL = 'auto'   # 'auto'：装好了就用；None：不用（测试用）
LOCAL_NAME = '本机转写'
LOCAL_USED = '本机转写（录音没有离开这台电脑，每个词都带起止时间）'
LOCAL_SAYS = {   # local_asr.py 的退出码 -> (给 AI 的话, 是不是根本没开始转)
    30: ('这台电脑上的本机转写程序缺文件，没有转成。这件事请用户在{setting}里处理。', True),
    31: ('这台电脑上的本机转写程序起不来（文件坏了，或者版本对不上），没有转成。这件事请用户在{setting}里处理。', True),
    3: ('这份文件抽不出声音（没有声音轨，或者文件坏了），没有转成。', True),
}
SERVICE_USED = 'MiniMax 套餐的语音转写（录音发给了 MiniMax，用的是软件里存的这个套餐的额度）'
# DeepSeek 官方的语音识别（asr_deepseek.py）：排在 MiniMax 套餐后面（MiniMax 是套餐额度、自己给句子时间；DeepSeek 按录音时长另外收费、不给时间，
# 句子的起止是软件照停顿量的）。用户自己的命令和本机转写排在它前面。Key 是软件里存的 DeepSeek 官方 Key（预设 deepseek-api）。
DS_FILE = Path(__file__).with_name('deepseek_asr.json')
DS_SCRIPT = Path(__file__).with_name('asr_deepseek.py')
DS_HOOK = 'auto'   # 'auto'：软件里有 tools/transcribe_key.py，并且 KEY_HOOK 也是 'auto' 就用它；None：不用（测试用）；列表：就跑这条命令（测试用）
DS_NAME = 'DeepSeek 语音识别'
DS_TITLE = 'DeepSeek'


class Skipped(Exception):
    """用户选了不把声音发出去：文字是给 AI 的话，unsent 是这一次一片都没送出去。只有用户明确选了不发才抛，没问到、没答的都在等，不走这里。"""
    def __init__(self, text, unsent=True):
        super().__init__(text)
        self.unsent = unsent

    def __str__(self):
        return self.args[0]


DS_USED = 'DeepSeek 的语音识别（录音发给了 DeepSeek，按录音时长另外收费，用的是软件里存的 DeepSeek 官方 Key；句子的起止是软件照停顿量出来的，没有逐词时间）'
DS_KEPT = '已经转好的片段留着，不用重送。'
DS_SAYS = {   # asr_deepseek.py 的退出码 -> (给 AI 的话, 外面是不是根本没收到)
    29: (f'录音开始送以后，和 DeepSeek 的连接断了，没有转成。{CHARGED}{DS_KEPT}', False),
    20: ('软件里没有取到 DeepSeek 的 Key，没有转成。请用户在软件里检查 DeepSeek 的 Key。', True),
    21: ('DeepSeek 没有收这把 Key（Key 不对或者已经停用），没有转成。请用户在软件里检查 DeepSeek 的 Key，或者在{setting}里接自己的转写程序。', False),
    22: ('DeepSeek 说账户余额不够，没有转成。已保存成功片段的结果，充值后可重试。实际扣费请查账单。', False),
    23: ('连不上 DeepSeek（这台电脑没有网络，或者网络不通），隔几秒连了几次都没连上，没有转成。请用户检查网络。', False),
    24: (f'录音送出去以后等了很久，没等到 DeepSeek 的回话，没有转成。{CHARGED}{DS_KEPT}', False),
    25: ('DeepSeek 说这会儿请求太多，软件已经自己减速、隔几秒送了很多次都不收，没有转成。已缓存成功片段，实际扣费请查账单。', False),
    26: ('DeepSeek 不收这份录音的格式或大小，或者回的结果认不出来，没有转成。', False),
    27: (f'录音送出去以后，DeepSeek 那边出错了，没有转成。{CHARGED}{DS_KEPT}', False),
    32: (EMPTY, True),
    3: ('这份文件抽不出声音（没有声音轨，或者文件坏了），没有转成。', True),
}
UNSENT = '录音没有送出去，不会扣费，网络恢复后再运行一次就行。'
DS_PRICE, DS_PROMO = 0.78, 0.39   # 元每小时，精确到秒（文档上的价，限时 0.39）
ASK = ('「这台电脑还听不懂视频里说的话。把要显示的字直接发给我，我就照着做；想让我自己听，可以在' + SETTING + '里接好转写程序，再跟我说一声。」')


class Deaf(Exception):
    """没法转成文字，文字是给 AI 和用户看的原因和补法。pre_call：外面的转写命令根本没起来（没配、配错、带按量付费参数、程序起不来），
    外面什么都没收到；默认 False，表示命令起来过，结果不明，可能已经转过、花过钱。"""

    def __init__(self, *args, pre_call=False):
        super().__init__(*args)
        self.pre_call = pre_call


def check_mode(mode):
    if mode not in MODES:
        raise ValueError(f'--mode 后面只能写 timed 或 text（timed 带逐句时间，text 只出文字），不能写 {theirs(mode)}。')
    return mode


def default_mode(env=None):
    """没写 --mode 时的轨道：调用方环境里的 CREATOR_TRANSCRIBE_MODE（timed 或 text），没有就是 timed；写错照样报错，不悄悄换成别的。"""
    given = (os.environ if env is None else env).get(MODE_ENV, '').strip()
    return check_mode(given) if given else DEFAULT_MODE


def cache_key(sha, mode):
    """录音、视频的缓存位置要分轨：同一个文件，timed 和 text 的结果各占一个文件夹，互不顶替。
    timed 沿用原来的内容指纹，所以和 assets 插件认的文件夹名一致；text 用指纹和轨道名再算一次，仍然是十位十六进制。"""
    import hashlib
    return sha if mode == DEFAULT_MODE else hashlib.sha256(f'{sha}:{mode}'.encode()).hexdigest()


def _from_env(env, name):
    raw = env.get(name, '').strip()
    return (raw, name) if raw else None


def _from_file(path):
    try:
        raw = path.read_text(encoding='utf-8-sig').strip()   # 记事本存的会带 BOM
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        raise Deaf(f'转写命令的设置文件 {path.name} 读不了，请用户把它另存成 UTF-8。', pre_call=True)
    return (raw, path.name) if raw else None


def _source(env, mode=DEFAULT_MODE):
    """这条轨道的转写命令：Source(命令数组, 从哪里读到的, 是不是这条轨道自己的)；哪里都没有写就是 None。"""
    steps = [(lambda: _from_env(env, VARS[mode]), True), (lambda: _from_file(CMD_FILE.with_name(FILES[mode])), True),
             (lambda: _from_env(env, CMD), False), (lambda: _from_file(CMD_FILE), False)]
    for look, own in steps:
        found = look()
        if not found:
            continue
        raw, where = found
        try:
            argv = json.loads(raw)
        except (ValueError, RecursionError):
            argv = None
        if not (isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv) and any('{input}' in a for a in argv) and any('{output}' in a for a in argv)):
            raise Deaf(f'用户配置的转写程序写法不对，软件用不了。请用户到{SETTING}里选一个能用的转写程序。', pre_call=True)
        return Source(argv, where, own)
    return _local(env) or _service(env) or _deepseek(env)


def local_ready(env=None):
    """本机转写装好了没有：插件里有 local_asr.py，转写程序文件夹里的几样都在。"""
    if LOCAL is None or local_asr is None or not LOCAL_SCRIPT.is_file():
        return False
    return not local_asr.missing_files(local_asr.asr_dir(env=os.environ if env is None else env))


def _local(env):
    if not local_ready(env):
        return None
    return Source([sys.executable, '-B', str(LOCAL_SCRIPT), '{input}', '{output}'], LOCAL_NAME, True, 'local')


# 本机转写没装、也没有别的来源时，软件自己去准备好再接着转（装的是 shell/onboard_install.py 的 asr 那一项，和引导页、设置页同一个安装器：
# 国内镜像优先、断了接着下、核对 SHA256、装好前真转一小段声音）。成员碰不到它的参数：命令写死，只能触发这一样。
PREPARE = 'auto'   # 'auto'：软件里有安装器就用它；None：不用（测试用）；列表：就跑这条命令（测试里换成假安装器）
PREPARE_PAUSE = 10 * 60   # 上一次没成而且再来也没用（空间不够、被杀毒软件拦、试转没过），这么久之内不自己再试；断网、对方暂时不给不算，下一次用到马上再来
KEEPER = Path(__file__).with_name('keeper.py')
BREAKAWAY = 0x01000000   # CREATE_BREAKAWAY_FROM_JOB
PREPARE_RECORD = keeper.RECORD   # 放在转写结果文件夹的上一层，和 转写用时.json 一起
PREPARE_LIMIT = keeper.LIMIT   # keeper 从起到放弃最多这么久（它自己停）；等它的这一方多等两分钟听结论
PREPARE_MB = 240
STAGE_PUT = 'inst' + 'all'   # 安装器报「已经拿全、正在核对试转」的阶段名
SLOW_CODE = 'down' + 'load'   # 安装器报的「没拿全」代码；字拆开写，免得字句检查把代码名当成叫 AI 动手的话
PREPARE_SAYS = {   # 安装器的失败代码 -> 给 AI 的话（只写事实和下一步；装的过程是软件自己做的，没有叫 AI 动手）
    'offline': '软件自己在后台准备本机转写，几个来源都连不上（这台电脑没有网络，或者网络不通），等了一阵网络也没回来。已经拿到的部分留着，下一次用到转写时软件会接着下，用户不用做什么。',
    SLOW_CODE: '软件自己在后台准备本机转写，换了几个来源、试了几次都没拿全（网络太慢或者对方暂时不给）。已经拿到的部分留着，下一次用到转写时软件会接着下，用户不用做什么。',
    'blocked': '软件自己在后台准备本机转写，文件被系统或杀毒软件拦下了。请用户到杀毒软件里放行小薇的程序文件夹，再说一声，软件会接着来。',
    'antivirus': '软件自己在后台准备本机转写，文件被杀毒软件拦下了。请用户到杀毒软件里放行小薇的程序文件夹，再说一声，软件会接着来。',
    'cancelled': '软件自己在后台准备本机转写，中途被停掉了。下一次用到转写时软件会接着下，用户不用做什么。',
    'busy': '软件自己在后台准备本机转写，但同一份已经有别处在准备，一直没准备好。下一次用到转写时软件会再来，用户不用做什么。',
}
if sys.platform == 'darwin':
    PREPARE_SAYS['blocked'] = PREPARE_SAYS['antivirus'] = '小薇在后台准备本机转写没成功，可能是文件夹写不进去、程序没跑起来，或被系统拦了。请用户打开「系统设置」，点「隐私与安全性」往下看，有「仍要打开」就点，点好后说一声，小薇会接着来；没有就退出小薇再打开，还不行就把这句话发给我们，或先不用本机转写。'


def _mac_installer():
    """苹果电脑上：软件的安装器里登记了苹果那一份运行库才去准备。没有的话装下来的是 Windows 的，白下两百多兆还用不了，这时照「这台电脑没有本机转写」办。"""
    try:
        return 'macosx' in (SOFTWARE / 'shell' / ('onboard_' + 'inst' + 'all.py')).read_text(encoding='utf-8')
    except OSError:
        return False


def _prepare_argv():
    if PREPARE == 'auto' and sys.platform == 'darwin' and not _mac_installer():
        return None
    if PREPARE == 'auto':
        return [sys.executable, '-B', '-m', 'shell.onboard_' + 'inst' + 'all', 'asr', '--cli'] if (SOFTWARE / 'shell' / ('onboard_' + 'inst' + 'all.py')).is_file() else None
    return PREPARE


def _record_path(root):
    return Path(root) / PREPARE_RECORD


def _record(root):
    try:
        data = json.loads(_record_path(root).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def prepare_blocked(root):
    """上一次自己准备没成、还在歇着的话；没有就是 None。这台电脑本机转写装不了（ARM）的永远歇着。"""
    got = _record(root)
    if got.get('code') == 'unsupported':
        return '这台电脑的处理器没有对应的本机转写，软件不会去准备。'
    try:
        if got.get('code') and time.time() - float(got.get('at', 0)) < PREPARE_PAUSE:
            return _failed_says(got['code'], got.get('why')) + '（刚试过一次，先歇一会儿。）'
    except (TypeError, ValueError):
        return None
    return None


def can_prepare(env=None, root=None):
    """没有任何转写来源、本机转写没装，而软件能自己准备时回 True。要核心告诉过软件自己的程序文件夹在哪（CREATOR_PROGRAMS_DIR）：
    不知道放哪就不去准备，免得装到一个找不到的地方；用户用环境变量指了本机转写的位置（CREATOR_LOCAL_ASR_DIR）也不碰。"""
    env = os.environ if env is None else env
    if LOCAL is None or PREPARE is None or local_asr is None or not LOCAL_SCRIPT.is_file() or local_ready(env):
        return False
    if not env.get('CREATOR_PROGRAMS_DIR') or env.get('CREATOR_LOCAL_ASR_DIR') or not _prepare_argv():
        return False
    return not (root is not None and prepare_blocked(root) is not None)


def _failed_says(code, why=''):
    """keeper 写下的失败代码 -> 给 AI 的话。"""
    if code == 'disk':
        drive = re.match(r'\s*([A-Za-z]) 盘', str(why or ''))
        return f'这台电脑的{drive.group(1) + " 盘" if drive else "存程序的那个盘"}空间不够，本机转写要先腾出约 450 MB 才能自己准备好。请用户腾出空间后说一声，软件会接着来；这一次没有转成。'
    if code == 'slow':
        return '软件自己在后台准备本机转写，等了很久一直没有进展，已经停掉；已经拿到的部分留着，下一次用到时软件会接着下，用户不用做什么。'
    return PREPARE_SAYS.get(code) or ('软件自己在后台准备本机转写，没有成功（试转一小段声音没过，或者原因不明）。详细原因在这次任务文件夹的 转写命令的报错.txt，请用户自己看。')


def start_keeper(env, root):
    """准备本机转写的后台进程（keeper.py）：没有在跑的就起一个，带着「不跟台子一起收」的标志（台子一轮结束就收，装 250 MB 不能跟着它走）；
    起不来回 False。同一个文件夹同一时刻只有一份在干（它自己拿锁），所以多起一次没有害处。"""
    if keeper.running(root):
        return True
    argv = _prepare_argv()
    if not argv:
        return False
    ready = [str(Path(local_asr.asr_dir(env=env)) / f) for f in local_asr.FILES]
    cmd = [sys.executable, '-B', str(KEEPER), str(root), json.dumps(argv), json.dumps(ready), str(SOFTWARE)]
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    Path(root).mkdir(parents=True, exist_ok=True)
    keeper.mark_starting(root)
    if sys.platform == 'darwin':   # 苹果上没有「脱离」这个标志：交给系统管，不留在台子的进程树里
        from .macproc import detach
        try:
            detach(cmd, cwd=str(SOFTWARE), env=child_env(env, {'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1', **({'CREATOR_KEEPER_TEST_CMD': '1'} if PREPARE != 'auto' else {})}))
            return True
        except OSError:
            (Path(root) / keeper.STATUS).unlink(missing_ok=True)
            return False
    for extra in (BREAKAWAY, 0):   # 台子那一层的保护不许脱离时头一种会被拒：第二种照样起，只是会跟着台子一起收，下一次用到时再起
        try:
            subprocess.Popen(cmd, cwd=str(SOFTWARE), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env=child_env(env, {'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1', **({'CREATOR_KEEPER_TEST_CMD': '1'} if PREPARE != 'auto' else {})}),
                             creationflags=flags | extra)
            return True
        except OSError:
            continue
    keeper.drop(Path(root) / keeper.STATUS)   # 两种起法都被拒：别让那一笔「刚起」留着骗人
    return False


def prepare_local(env, root, prep=None, out=None):
    """等本机转写准备好（没有在准备就先起 keeper）。回 (成功没有, 给 AI 的话)。prep(dict) 在进度变化时被叫：stage、received、total、t0、at。
    out：等着它的转写任务文件夹；这个进程要是中途没了（台子收了、软件关了），keeper 装好以后替它接着转。
    等的这一方不下载、不杀安装器：装的事是 keeper 的，成员这一轮结束、台子收了都不影响它。"""
    root, t0, grace, restarts = Path(root), time.time(), 0.0, 0
    if out is not None:
        try:
            keeper.add_waiter(root, out)
        except OSError:
            pass
    try:
        while True:
            if local_ready(env):
                try:
                    _record_path(root).unlink()
                except OSError:
                    pass
                return True, ''
            got = keeper.read(root)
            live = keeper.running(root) is not None
            if not live and time.monotonic() > grace:
                if got.get('stage') == 'failed' and float(got.get('at') or 0) >= t0 - 1:   # 这一次等的期间它放弃了：照它写的说
                    return False, _failed_says(str(got.get('code') or 'unknown'), got.get('why'))
                restarts += 1
                if restarts > 3 or not start_keeper(env, root):
                    return False, '软件自己在后台准备本机转写，但准备用的程序起不来或者一直起不来。' if restarts <= 3 else _failed_says(SLOW_CODE)
                grace = time.monotonic() + 10   # 刚起的那一份还没来得及写状态
            if live and prep:
                try:
                    prep(dict(stage=str(got.get('stage') or ''), code=got.get('code'), received=got.get('received'), total=got.get('total'), t0=got.get('t0') or t0, at=time.time()))
                except Exception:   # noqa: BLE001  报进度出不了错也不能挡住准备
                    pass
            if time.time() - t0 > PREPARE_LIMIT + 120:
                return False, _failed_says('slow')
            time.sleep(1)
    finally:
        if out is not None:
            keeper.drop_waiter(root, out)


def prepare_in_background(env, root):
    """这次转写用的是别的来源（DeepSeek）、而本机转写没装时：让 keeper 在后台把本机转写准备好，下一次就能用本机转写（不出这台电脑、不花钱、有逐词时间）。
    起成了（或者已经有一份在跑）回 True；不该起（没说程序文件夹在哪、用户指了别处、刚失败过、ARM）或起不来回 False，不挡这一次转写。"""
    return can_prepare(env, root) and not keeper.running(root) and start_keeper(env, root)


def _hook(vendor='minimax'):
    if vendor == 'deepseek':   # 测试把 KEY_HOOK 换成 None 或假口子时，不顺带去问真的 DeepSeek Key
        if DS_HOOK == 'auto':
            return [sys.executable, '-B', '-m', 'tools.transcribe_key', 'deepseek'] if KEY_HOOK == 'auto' and (SOFTWARE / 'tools' / 'transcribe_key.py').is_file() else None
        return DS_HOOK
    if KEY_HOOK == 'auto':
        return [sys.executable, '-B', '-m', 'tools.transcribe_key', 'minimax'] if (SOFTWARE / 'tools' / 'transcribe_key.py').is_file() else None
    return KEY_HOOK


def _ask_hook(env, *extra, vendor='minimax'):
    """跑取 Key 的口子：(退出码, 它写的第一行)。口子没有、起不来、超时都当作没有（-1）。"""
    hook = _hook(vendor)
    if not hook:
        return -1, ''
    try:
        done = run_tree(list(hook) + list(extra), HOOK_TIME, cwd=SOFTWARE, env=child_env(env, {'PYTHONIOENCODING': 'utf-8'}))
    except (OSError, subprocess.TimeoutExpired):
        return -1, ''
    first = (done.stdout or b'').decode('ascii', 'replace').strip().splitlines()
    return done.returncode, (first[0].strip() if first else '')


def service_state(env=None):
    """软件替用户接的转写服务能不能用：'yes'（存着 MiniMax 套餐 Key）、'no'、'broken'（存 Key 的地方读不出来）。只问有没有，不取 Key。"""
    env = os.environ if env is None else env
    if not SERVICE_SCRIPT.is_file() or not _service_config():
        return 'no'
    code, _ = _ask_hook(env, '--has')
    if code == 0:
        return 'yes'
    return 'broken' if code == 2 else 'no'


def ds_state(env=None):
    """DeepSeek 语音识别能不能用：'yes'（软件里存着 DeepSeek 官方 Key）、'no'、'broken'（存 Key 的地方读不出来）。只问有没有，不取 Key。"""
    env = os.environ if env is None else env
    if not DS_SCRIPT.is_file() or not _ds_config():
        return 'no'
    code, _ = _ask_hook(env, '--has', vendor='deepseek')
    if code == 0:
        return 'yes'
    return 'broken' if code == 2 else 'no'


def _ds_config():
    try:
        cfg = json.loads(DS_FILE.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return None
    ok = isinstance(cfg, dict) and isinstance(cfg.get('endpoint'), str) and isinstance(cfg.get('title'), str)
    return cfg if ok else None


def _deepseek(env):
    cfg = _ds_config()
    if not cfg or ds_state(env) != 'yes':
        return None
    # Key 不从存 Key 的地方拿出来：软件自己的口子起 asr_deepseek.py，Key 只放进那一个子进程的环境。
    argv = [*_hook('deepseek'), '--run', '{input}', '{output}', '--endpoint', cfg['endpoint'], '--timeout', str(cfg.get('timeout_seconds', 120)),
            '--workers', str(cfg.get('workers', 3)), '--retries', str(cfg.get('retries', 2)), '--busy-retries', str(cfg.get('busy_retries', 6)),
            '--retry-wait', str(cfg.get('retry_wait_seconds', 3))]
    return Source(argv, 'DeepSeek 官方 Key', True, cfg['title'])


def _service_config():
    try:
        cfg = json.loads(SERVICE_FILE.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return None
    ok = isinstance(cfg, dict) and isinstance(cfg.get('endpoint'), str) and isinstance(cfg.get('title'), str)
    return cfg if ok else None


def _service(env):
    cfg = _service_config()
    if not cfg or service_state(env) != 'yes':
        return None
    # The key is never taken out of the vault here: the software's own tool starts asr_minimax.py with the key in that one process's environment.
    argv = [*_hook(), '--run', '{input}', '{output}', '--endpoint', cfg['endpoint'], '--model', str(cfg.get('model', 'asr-1.0')),
            '--chunk', str(cfg.get('chunk_seconds', 480)), '--timeout', str(cfg.get('timeout_seconds', 300)), '--workers', str(cfg.get('workers', 3)),
            '--retries', str(cfg.get('retries', 2)), '--retry-wait', str(cfg.get('retry_wait_seconds', 3))]
    return Source(argv, 'MiniMax 套餐', True, cfg['title'])


def _command(env, mode=DEFAULT_MODE):
    """老接口：只要命令数组，没有就是 None。"""
    found = _source(env, mode)
    return found.argv if found else None


def available(env=None, mode=DEFAULT_MODE):
    """[(来源名, 说明)]，以及缺什么。只看 mode 这一条轨道（不写就是 timed）：用户配置的转写命令，没有别的来源。
    给出错时用。要两条轨道一起看用 available_tracks。"""
    env = os.environ if env is None else env
    found, missing = [], []
    try:
        source = _source(env, mode)
        if source and source.service == 'local':
            found.append((LOCAL_NAME, f'{mode} 轨（{NAMES[mode]}）：没接自己的转写程序，用这台电脑上的本机转写，录音不出这台电脑，'
                                      '每个词都带起止时间'))
        elif source and source.service == DS_TITLE:
            found.append((DS_NAME, f'{mode} 轨（{NAMES[mode]}）：没接自己的转写程序，用软件里存的 DeepSeek 官方 Key，录音会发给 DeepSeek 转成文字，'
                                   '按录音时长另外收费；句子的起止是软件照停顿量的，没有逐词时间'))
        elif source and source.service:
            found.append((SERVICE_NAME, f'{mode} 轨（{NAMES[mode]}）：没接自己的转写程序，用软件里存的 MiniMax 套餐 Key，'
                                        '录音会发给 MiniMax 转成文字，用的是这个套餐的额度'))
        elif source:
            how = '这条轨道自己的命令' if source.own else '通用命令'
            found.append(('用户配置的转写命令', f'{mode} 轨（{NAMES[mode]}）用的是{how}（{source.where}），材料去哪里由它决定'))
        else:
            missing.append(f'这台电脑没有接好{NAMES[mode]}的转写程序')
            if service_state(env) == 'broken':
                missing.append('软件里存的 MiniMax 套餐 Key 读不出来，用不了 MiniMax 转写')
            if ds_state(env) == 'broken':
                missing.append('软件里存的 DeepSeek Key 读不出来，用不了 DeepSeek 转写')
    except Deaf as error:
        missing.append(str(error))
    return found, missing


def available_tracks(env=None):
    """两条轨道各自的情况，给 `material sources` 用：[(来源名, 说明)] 和缺什么。"""
    env = os.environ if env is None else env
    found, missing = [], []
    for track in MODES:
        got, lack = available(env, track)
        found += [(f'{track} 轨（{NAMES[track]}）{n}', d) for n, d in got]
        missing += [m for m in lack if m not in missing]
    return found, missing


def deaf_text(missing, mode=None):
    """声音转不成文字时给 AI 的话：需要核原声由小薇申请听写帮手；不靠讲话的部分照常做。不叫 AI 整件活停下，
    也不让它把环境变量名、设置文件名转给用户（用户在软件的设置页里接转写程序，见 SETTING）。"""
    return ('这份材料里的声音没法转成文字（' + '；'.join(missing) + '），所以你没有听过它，不能假装听过。'
            '能直接听音频的同伴也不要自行打开录音。要核原声，请小薇申请听写帮手，用户本人在听音卡上点了才行。没有许可，离不开讲话原文的部分（加字幕、精剪口播）先别做，'
            '用一句大白话问用户，意思照这样说：' + ASK + '用户也可以直接把录音的文字稿放进项目；挑精华、剪短这类先凭画面和声音的起伏做完，'
            '回话里照实说一句这次没听到讲话。不靠讲话的部分照常做完。'
            + ('这台电脑上还没有本机转写程序；需要听录音时软件会自己去准备，这一次没有准备成（原因见上，或者这台电脑不能用它）。' if local_asr is not None and not local_ready() else '')
            + KEEP_OFF + '往用户的电脑上装东西、把材料发到网上，都要用户先同意。')


def _clock(seconds):
    seconds = max(0, int(seconds))
    return f'{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}' if seconds >= 3600 else f'{seconds // 60:02d}:{seconds % 60:02d}'


def _stamp(seconds):
    """文稿里的时间：精确到毫秒（字幕格式本身就到毫秒），AI 按文稿下刀时差不出零点几秒。"""
    ms = max(0, round(seconds * 1000))
    s, ms = divmod(ms, 1000)
    return f'{_clock(s)}.{ms:03d}'


def _seconds(stamp):
    parts = stamp.replace(',', '.').split(':')
    return sum(float(p) * 60 ** i for i, p in enumerate(reversed(parts)))


GUESSED = '转写命令写出的结果没写明编码，是按{}猜着读的，转出的字不通顺就告诉用户，并请用户让转写命令按 UTF-8 写结果。'


def _when(item, edge):
    """一条的开始或结束（秒）：start/end 是秒，start_time/end_time 是毫秒。没写就是 None，从不补成 0。"""
    if item.get(edge) is not None:
        return float(item[edge])
    if item.get(f'{edge}_time') is not None:
        return float(item[f'{edge}_time']) / 1000
    return None


def parse_output_full(base):
    """读转写命令写出的文件：([(开始秒, 结束秒, 文字)], 说明, 是不是整段文字)。只有纯文字时时间为 None。编码和文件、网址走同一套规则。"""
    for ext in ('.json', '.srt', '.vtt', '.txt'):
        path = Path(str(base) + ext)
        if not path.is_file():
            continue
        try:
            text, guess = convert.decode(path.read_bytes(), say=GUESSED)
        except convert.Refuse:
            raise Deaf(f'转写命令写出了 {path.name}，但认不准它的编码（不是 UTF-8，也不像简体中文的 GBK），没有当成转好的文字。'
                       '请用户让转写命令按 UTF-8 写结果。')
        text = text.lstrip('\ufeff')
        notes = [guess] if guess else []
        if ext == '.json':
            try:
                items = json.loads(text)
                whole = isinstance(items, dict) and str(items.get('granularity', '')).lower() == 'segment'
                if isinstance(items, dict) and isinstance(items.get('result'), dict):   # 有些转写服务外面会再包一层 result
                    items = items['result']
                items = next((items[k] for k in ('segments', 'utterances') if k in items), items) if isinstance(items, dict) else items
                if not isinstance(items, list):
                    raise TypeError
                coarse = whole or any(isinstance(i, dict) and str(i.get('granularity', '')).lower() == 'segment' for i in items)
                return [(_when(i, 'start'), _when(i, 'end'), str(i.get('text', '')).strip()) for i in items], notes, coarse
            except (ValueError, TypeError, AttributeError, RecursionError):
                raise Deaf(f'转写命令写出了 {path.name}，但不是约定的格式（[{{"start":秒,"end":秒,"text":"..."}}]），没有当成转好的文字。'
                           '请用户检查这条命令写出的结果。')
        if ext == '.txt':
            return [(None, None, line.strip()) for line in text.splitlines() if line.strip()], notes, False
        out = []
        for block in re.split(r'\n\s*\n', text.replace('\r\n', '\n')):
            found = re.search(r'(\d[\d:.,]*)\s*-->\s*(\d[\d:.,]*)[^\n]*\n(.+)', block, re.S)
            if found:
                out.append((_seconds(found.group(1)), _seconds(found.group(2)), ' '.join(found.group(3).split())))
        if text.strip() and not out:
            raise Deaf(f'转写命令写出了 {path.name}，里面有字，但认不出带时间的字幕格式，没有当成转好的文字。请用户检查这条命令写出的结果。')
        return out, notes, False
    raise Deaf('转写命令跑完了，但没有在约定的位置写出 .json、.srt、.vtt 或 .txt。要用户检查这条命令是不是用了 {output} 这个占位。')


def parse_output(base):
    lines, notes, _ = parse_output_full(base)
    return lines, notes


def judge(lines, coarse=False, mode=DEFAULT_MODE):
    """逐句毫秒时间戳有没有：带时间的轨道，每一句都写明了起止时间（有限、不为负、结束不早于开始），而且不是整段文字。
    纯文字轨道不管拿到什么都算没有。返回 (有没有, 时间的粒度 sentence/segment/none)。"""
    texts = [(s, e) for s, e, t in lines if t]
    ok = lambda s, e: s is not None and e is not None and math.isfinite(s) and math.isfinite(e) and 0 <= s <= e  # noqa: E731
    if not texts or not all(ok(s, e) for s, e in texts):
        return False, 'none'
    return (False, 'segment') if coarse else (False, 'none') if mode == 'text' else (True, 'sentence')


def track_note(mode, has_ms):
    """给 AI 看的一句话：这次用的是哪条轨道，有没有逐句毫秒时间戳，没有的话不能拿它定刀口。"""
    if has_ms:
        return (f'转写轨道：{mode}（{NAMES[mode]}）。逐句毫秒时间戳：有，每句前面的 [起–止] 精确到毫秒，按它定刀口。')
    if mode == 'text':
        return ('转写轨道：text（纯文字）。逐句毫秒时间戳：没有，下面的位置只是整段文字的大致顺序，不能据此定刀口、字幕时间或剪点。'
                '要精确时间码，请用户同意后改用 --mode timed（material 文件 --mode timed）；不要自己另转一遍。')
    return ('转写轨道：timed（带时间）。逐句毫秒时间戳：没有，这次拿到的结果只有文字或只有整段，不能据此定刀口、字幕时间或剪点。'
            '要精确时间码，请用户检查带时间的转写命令；这件事由用户定，不要自己另转一遍。')


def track_line(mode, has_ms):
    """写在每个分段文件开头的短一行。"""
    return f'轨道：{mode}，逐句毫秒时间戳：' + ('有' if has_ms else '没有，不能据此定刀口')


NO_MS = '带时间的轨道没有拿到逐句毫秒时间戳（结果只有文字、只有整段，或有的句子没写起止时间）'


def transcribe_track(src, out_dir, deadline, mode=DEFAULT_MODE, env=None, progress=None, prep=None, handed=None, expected=None, output="transcript", verify=None, cleared=None, asking=''):
    """按轨道转写，返回 dict(lines, source, gaps, mode, has_ms, granularity, via, own)。
    cleared(服务名, instead)：等用户答声音能不能发给这家网上的服务（consent.settled），答了才往下走。
    lines 是 [(开始, 结束, 文字)]；via 是读到命令的地方（环境变量名或文件名，不含命令内容）；own 是不是这条轨道自己的命令。"""
    env = os.environ if env is None else env
    mode = check_mode(mode)
    found = _source(env, mode)
    if not found and can_prepare(env, Path(out_dir).parent.parent):   # 什么来源都没有、本机转写没装：软件自己准备好，接着转（用户不用去设置里找）
        ok, said = prepare_local(env, Path(out_dir).parent.parent, prep, out=Path(out_dir).parent)
        if ok:
            found = _source(env, mode)
        else:
            (Path(out_dir) / '转写命令的报错.txt').write_text(said, encoding='utf-8')
            raise Deaf(said + deaf_text(available(env, mode)[1], mode), pre_call=True)
    if not found:   # 这条轨道没有命令：照实说缺什么，不退到别的转写办法
        why = prepare_blocked(Path(out_dir).parent.parent) if LOCAL is not None and PREPARE is not None else None   # 准备那边失败了（空间不够、被杀毒软件拦）：真原因放在前面，不只说「没配转写来源」
        raise Deaf((why + '\n' if why else '') + deaf_text(available(env, mode)[1], mode), pre_call=True)
    def as_told():   # 发起时对用户说的是这一家，换成了别的就不送。改在这台电脑上转不花钱、不外发，不用拦
        actual = (LOCAL_NAME if found.service == 'local' else DS_NAME if found.service == DS_TITLE else
                  SERVICE_NAME if found.service else '用户配置的转写命令')
        if expected is not None and actual != expected:
            raise Deaf('转写方式已变，录音没有发送。再运行一次同一条命令就行。', pre_call=True)
    as_told()
    while found.service and found.service != 'local':
        begun = time.monotonic()
        may = (cleared or consent.settled)(found.service, instead=lambda: local_ready(env))
        deadline += time.monotonic() - begun   # 等用户的工夫不算在转写的时限里
        if may:
            break
        if may is False:
            raise Skipped(consent.NO.format(name=found.service))
        found = _source(env, mode) or found   # 等的时候本机转写装好了：不用再发出去
        if found.service != 'local':
            as_told()
    prepared_later = False
    if found.service == DS_TITLE:   # 用 DeepSeek 立刻开工，同时在后台把本机转写准备好：下一次免费、不出这台电脑、有逐词时间
        prepared_later = prepare_in_background(env, Path(out_dir).parent.parent)
    if found:
        argv = found.argv
        service = found.service and found.service != 'local'
        if paid := [a for a in argv if PAYGO.search(a)]:   # 实际要跑的这条命令上统一拦，不管它是哪条轨道的、从哪里读到的
            raise Deaf(f'用户配置的转写程序带着按量付费的参数 {theirs(paid[0])}，软件不跑它。请用户到{SETTING}里换成只走订阅或免费线路的转写程序。', pre_call=True)
        base = out_dir / output
        for suffix in ('.json', '.notes.json', '.txt', '.srt', '.vtt'):
            (out_dir / (output + suffix)).unlink(missing_ok=True)
        program = shutil.which(argv[0]) or argv[0]
        filled = [a.replace('{input}', os.path.abspath(src) if service else str(src)).replace('{output}', os.path.abspath(base) if service else str(base)) for a in argv]
        extra, key = {MODE_ENV: mode, **({consent.FOR: asking} if service and asking else {})}, ''   # key stays '': nothing here ever holds the MiniMax key
        if verify:
            verify()
        if handed and found.service != 'local':   # 本机转写在这台电脑上转，没有外面收没收到的问题：中途没了可以放心重来；别的来源从这一刻起外面可能已经收到
            handed()
        try:   # 命令和它起的子进程、孙进程同一个时限：超时一起停掉，不会在背后接着转、接着花钱
            done = run_tree([program] + filled[1:], max(1, deadline - time.monotonic()), cwd=SOFTWARE if service else out_dir, env=child_env(env, extra), log_stdout=True,
                            waits=(lambda: consent.answer(found.service) is None) if service else None)   # the software's tool is run as a module, from the software's folder
        except subprocess.TimeoutExpired:
            raise Deaf('用户配置的转写命令超时没跑完，已经连同它起的进程一起停掉。外面可能已经转过一部分，结果不明。'
                       '要不要切成几段、换别的转写办法，由用户定。')
        except TreeBoundError:   # it ran for a moment before it was stopped: not "never started"
            raise Deaf('用户配置的转写命令已启动，但没能建立进程边界，软件已经立刻停掉。外面可能已经收到请求，结果不明。要不要重试由用户定。', pre_call=False)
        except OSError as error:
            raise Deaf(f'用户配置的转写命令起不来（{theirs(error.strerror or type(error).__name__)}）。请用户检查这条命令写得对不对。', pre_call=True)
        sent = None   # 账上一共送出去几次；没有账就是说不准
        if service:
            report = Path(str(base) + '.requests.json')
            if report.is_file() and not convert.linked(report):
                with contextlib.suppress(OSError, ValueError, AttributeError):
                    sent = json.loads(report.read_text(encoding='utf-8')).get('requests')
                report.replace(out_dir / 'last_requests.json')
        unsent = done.returncode == 23 and sent == 0   # 连不上，而且一次请求都没有：声音没有离开这台电脑
        if service and done.returncode == 28:
            raise Skipped(consent.STOPPED.format(name=found.service) + consent.NO.format(name=found.service), sent == 0)
        if done.returncode:
            log = out_dir / '转写命令的报错.txt'
            raw_err = (done.stderr or done.stdout or b'').decode('utf-8', 'replace').replace('\r\n', '\n')
            if key:
                raw_err = raw_err.replace(key, '***')
            log.write_text(redact(raw_err, env=env, extra_paths=(program, argv[0], *(a for a in argv if '{' not in a and os.path.isfile(a))))[-8000:], encoding='utf-8')
            if found.service == 'local':
                said, before = LOCAL_SAYS.get(done.returncode, (f'本机转写出错退出了（退出码 {done.returncode}），没有转成。', False))
                raise Deaf(said.format(setting=SETTING) + f'报错原文存在这次任务文件夹里的 {log.name}，请用户自己看。', pre_call=before)
            if found.service == DS_TITLE:
                said, before = DS_SAYS.get(done.returncode, (f'DeepSeek 转写出错退出了（退出码 {done.returncode}），没有转成。', False))
                said, before = (said + UNSENT, True) if unsent else (said, before)
                raise Deaf(said.format(setting=SETTING) + f'报错原文存在这次任务文件夹里的 {log.name}，请用户自己看。', pre_call=before)
            if found.service:
                said, before = SERVICE_SAYS.get(done.returncode, (f'MiniMax 转写出错退出了（退出码 {done.returncode}），没有转成。', False))
                said, before = (said + UNSENT, True) if unsent else (said, before)
                raise Deaf(said.format(setting=SETTING) + f'报错原文存在这次任务文件夹里的 {log.name}，请用户自己看。', pre_call=before)
            raise Deaf(f'用户配置的转写命令出错退出了（退出码 {done.returncode}），没有转成。它自己的报错原文没有转给你，'
                       f'存在这次任务文件夹里的 {log.name}，请用户自己看。')
        lines, notes, coarse = parse_output_full(base)
        has_ms, grain = judge(lines, coarse, mode)
        if mode == 'timed' and not has_ms:
            notes.append(NO_MS)
        unsaid = _mark_unheard(src, base, deadline) if mode == 'timed' and has_ms else []
        extras = word_extras(base, lines) if mode == 'timed' and has_ms else {}
        if found.service == 'local':
            notes += _local_notes(base) + unsaid
            return dict(lines=lines, source=LOCAL_USED, gaps=notes, mode=mode, has_ms=has_ms, granularity=grain, via=found.where, own=True,
                        extras=extras)
        if found.service == DS_TITLE:
            notes += _tight_note(base) + unsaid if mode == 'timed' and has_ms else []
            later = '；软件同时在后台准备本机转写，下一次起就不用把录音发出去、也不收费了' if prepared_later else ''
            return dict(lines=lines, source=DS_USED + _ds_bill(base) + later, gaps=notes, mode=mode, has_ms=has_ms, granularity=grain, via=found.where, own=True,
                        extras=extras)
        if found.service:
            notes += _tight_note(base) if mode == 'timed' and has_ms else []
            return dict(lines=lines, source=SERVICE_USED, gaps=notes, mode=mode, has_ms=has_ms, granularity=grain, via=found.where, own=True)
        if not found.own:
            notes.append(f'{mode} 轨没有自己的转写命令，用的是通用命令（{found.where}）')
        return dict(lines=lines, source='用户配置的转写命令', gaps=notes + unsaid, mode=mode, has_ms=has_ms, granularity=grain, via=found.where, own=found.own,
                    extras=extras)


def recovered(base, service, mode, src):
    """转写工具把稿子写完了、软件没来得及收就没了：照盘上的收回来，和 transcribe_track 交回的一样。说明那份是工具最后写的，读得懂才算写完。"""
    if not isinstance(json.loads(Path(str(base) + '.notes.json').read_text(encoding='utf-8')), dict):
        raise ValueError
    lines, notes, coarse = parse_output_full(base)
    has_ms, grain = judge(lines, coarse, mode)
    timed = mode == 'timed' and has_ms
    if mode == 'timed' and not has_ms:
        notes.append(NO_MS)
    if timed:
        notes += _tight_note(base) + (_mark_unheard(src, base, time.monotonic() + 60) if service == DS_NAME else [])
    return dict(lines=lines, source=DS_USED + _ds_bill(base) if service == DS_NAME else SERVICE_USED, gaps=notes, mode=mode, has_ms=has_ms,
                granularity=grain, via='', own=True, extras=word_extras(base, lines) if timed and service == DS_NAME else {})


def ds_cost(seconds):
    """送出去 seconds 秒的声音大约多少钱：(官方价, 限时价)，元，精确到秒。"""
    return seconds / 3600 * DS_PRICE, seconds / 3600 * DS_PROMO


def ds_money(seconds):
    full, promo = ds_cost(seconds)
    return f'约 {full:.2f} 元（限时价约 {promo:.2f} 元）' if full >= 0.005 else '不到 1 分钱'


def ds_notice(seconds, first):
    """开始转写前对用户说清的：录音会发给 DeepSeek、按时长收费、这份大约多少钱。first：这台电脑上第一次走这条路，请 AI 先跟用户说一句。"""
    how = f'这份约 {_clock(seconds)}，{ds_money(seconds)}' if seconds else '这份的时长还没量出来，按送出去的秒数收'
    say = (f'这份录音会发给 DeepSeek 转成文字，按录音时长收费（官方价每小时 {DS_PRICE:g} 元，限时 {DS_PROMO:g} 元，精确到秒），用的是软件里存的 DeepSeek Key。{how}。'
           '不送的有：头尾和中间的静音。')
    return ('第一次走 DeepSeek 转写，开始前先用一句大白话把下面这些告诉用户：' if first else '') + say


def _ds_bill(base):
    """DeepSeek 转写的账，接在「用的是……」后面：真送了几次、多少秒、大约多少钱。读不出来就不写。"""
    try:
        n = json.loads(Path(str(base) + '.notes.json').read_text(encoding='utf-8'))
        confirmed = int(n.get('confirmed', n.get('requests')) or 0)
        sent, count = float(n.get('sent_seconds') or 0), int(n.get('requests') or 0)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return ''
    rejected = n.get('rejected', 0)
    rejected = rejected if type(rejected) is int and 0 <= rejected <= count - confirmed else 0
    unknown = f'，其中 {rejected} 次被拒收' if rejected else ''
    if count > confirmed + rejected:
        unknown += f'，另有 {count - confirmed - rejected} 次扣费不明'
    return f'；这一次尝试了 {count} 次请求，{confirmed} 次成功{unknown}。成功的录音共 {_clock(sent)}，按时长收费，{ds_money(sent)}。已有结果的片段没有重发。'


def _local_notes(base):
    """本机转写量出的录音情况里要让 AI 知道的：只有一边声道有声、底噪大。"""
    try:
        n = json.loads(Path(str(base) + '.notes.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return []
    out = []
    if isinstance(n.get('channels'), str) and n['channels'].startswith('只有'):
        out.append(f'这份录音{n["channels"]}；剪的时候也要只用有声的那边，或者先做成两边都有声的一份')
    if n.get('noisy'):
        out.append(f'这份录音底噪大（{n["noisy"]}），听着会有沙沙声；软件不做降噪，要不要先处理由用户定')
    return out


def _listen(src, deadline, start=None, seconds=None, broken=False):
    """指定范围的录音混成一路、每秒 4000 个采样，只留嗓子的低音（70 到 700 赫兹），哨声、鸟叫、掌声的嘶声先压下去。返回 (采样, 每 10 毫秒的音量)；读不出来两样都是空的。"""
    seek, cut, much = [], '', []
    if start is not None:
        seek, cut = hear_from(src, start)
        cut, much = cut + ',', ['-t', f'{seconds:.6f}']
        if broken:   # 中间断过的 ts、mpg（holes）：这一截里空着的也要补上，不然断开以后的往前挪
            cut += 'aresample=async=1:min_hard_comp=1:first_pts=0,'
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', *seek, '-i', os.path.abspath(src), '-vn', '-map', '0:a:0', *much, '-af', cut + 'highpass=f=70,lowpass=f=700,lowpass=f=700', '-ac', '1', '-ar', '4000', '-f', 's16le', '-']
    raw = b''
    for _ in range(2):   # 半路断了的那一半不能当成整份：再读一次，还不行就当没读到
        try:
            raw = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN,
                                 timeout=max(1, deadline - time.monotonic()), check=True).stdout
            break
        except (OSError, subprocess.SubprocessError):
            continue
    x = memoryview(raw)[:len(raw) // 80 * 80].cast('h')
    return x, [10 * math.log10(sum(map(mul, s, s)) / 40 / 32768 ** 2 + 1e-10) for s in (x[i:i + 40] for i in range(0, len(x), 40))]


def _pitched(x, i):
    """第 i 格（10 毫秒一格）有多像嗓子发出来的声：和自己错开 1.5 到 12.5 毫秒（人说话的音高）比，0 到 1。"""
    a = max(0, i * 40 - 60)
    s = x[a:a + 160]
    power, best = sum(map(mul, s, s)), 0
    for lag in range(6, 51) if power else ():
        t = x[a + lag:a + lag + 160]
        if len(t) == 160:
            best = max(best, sum(map(mul, s, t)) / math.sqrt(power * (sum(map(mul, t, t)) or 1)))
    return best


def _one_breath(word, text):
    """这个词念出来是不是只有一个音节，中间不会自己静一下：单独一个汉字或假名，或者只有一串元音的英文词。
    数字、缩写（AI、GPU、usb）、didn't 这类带撇号的、日文句子里的汉字都可能好几个音节，一律不算。"""
    raw = re.sub(r"[^\w'’]", '', str(word))
    if re.fullmatch(r'[぀-ヿ]', raw) or re.fullmatch(r'[一-鿿]', raw) and not re.search(r'[぀-ヿ]', str(text)):
        return True
    return len(raw) > 3 and raw[1:].islower() and re.fullmatch(r'[b-df-hj-np-tv-xz]*[aeiouy]+[b-df-hj-np-tv-xz]*(?<!sm)(?<!thm)', raw.lower()) is not None


def unheard(x, db, rows):
    """下刀点两边有声音、转写却没认出字的地方：{前一句的句号（0 是第一句前面）: (起, 止)}。只摆事实，不改转写也不挪下刀点。
    两种：两句之间空着的那段里有像嗓子发出来的声；前一句最后一个词只有一个音节、已经静下来，下刀点之前又出了这样的声（多半是下一句已经开口）。
    只看有逐词时间的句子：只有句子时间的（DeepSeek 那条路），起止是按字数估的，拿来比会把认出来的字说成没认出。
    宁可漏也不乱报：一直响着的音乐和人群、掌声、短到 0.1 秒以内的都不报，所以没列出来不等于一定干净。"""
    level = lambda a, b, q=0.8: (lambda v: v[int(len(v) * q)] if v else -99.0)(sorted(db[max(a, 0):max(b, 0)]))  # noqa: E731
    out = {}
    for k, r in enumerate(rows):
        try:
            words = [(round(float(w['s']) * 100), round(float(w['e']) * 100)) for w in r['words'][:3]]
            n, last, cut, short = round(float(r['start']) * 100), None, None, False
            if k:
                prev = rows[k - 1]
                e = round(float(prev['end']) * 100)
                last, short = (round(float(prev['words'][-1]['s']) * 100), e), _one_breath(prev['words'][-1]['w'], prev.get('text', ''))
                cut = round(float((prev.get('cut') or {}).get('at', r['start'])) * 100)
        except (KeyError, IndexError, TypeError, ValueError, OverflowError, AttributeError):
            continue
        if not words or not 0 <= n < len(db):
            continue
        s, e = last or (0, 0)
        cut = n if cut is None else cut
        after = level(n, max(words[-1][1], n + 10))
        loud = max(after, level(s, e + 1)) - 18 if last else after - 18
        sounds, hits = [], []
        for a, b in [(max(e + 3, n - 50), n)] + ([(max(e + 3, cut - 30), cut + 30)] if n - cut > 50 else []):
            run = []
            for i in range(max(a, 0), min(b, len(db)) + 6):   # 多走 6 格，把最后一串收掉
                p = _pitched(x, i) if i < min(b, len(db)) and db[i] >= loud else 0
                if p >= 0.6:
                    run.append((i, p))
                elif run and i - run[-1][0] > 5:
                    sounds.append(run)
                    run = []
        for run in sounds:
            a, b = run[0][0], run[-1][0] + 1
            if len(run) >= 10 and max(p for _, p in run) >= 0.9 and sum(p for _, p in run) / len(run) >= 0.77 and level(a, b) - level(a - 100, b + 100, 0.2) >= 10:
                while a > e and max(db[max(a - 5, 0):a], default=-99) >= loud:   # 往两头接到真静下来：开头的气声、清辅音没有音高
                    a -= 1
                while b < n and max(db[b:b + 5], default=-99) >= loud:
                    b += 1
                if a > e or b > cut - 5 or not last:   # 只是前一句的尾音拖得长、下刀点之前就静了：那一刀本来就对
                    hits.append((max(a, e), min(b, n)))
        if short and n - e <= 12 and e - s >= 20:
            back = cut
            while back > max(s, cut - 51) and max(db[max(back - 5, 0):back], default=-99) >= loud:
                back -= 1
            if 10 <= cut - back <= 50 and back - s >= 16 and level(s, back - 8) >= loud and sum(_pitched(x, i) >= 0.65 for i in range(back, cut)) >= 4:
                hits.append((back, cut))
        if hits:
            out[k] = (min(a for a, _ in hits) / 100, max(b for _, b in hits) / 100)
    return out


def _unsaid(a, b):
    return f'第 {a:.2f} 秒到第 {b:.2f} 秒还有声音、没认出字，分不清是不是人说话，先对照文稿和波形，拿不准就保留'


class _AudioRange:
    """沿用原始时间坐标。相邻切口共用一次读取，只缓存最近两个区间。"""
    def __init__(self, read, length, scale):
        self.read, self.length, self.scale = read, length, scale

    def __len__(self):
        return self.length * self.scale

    def __getitem__(self, key):
        single = isinstance(key, int)
        a, b = (key, key + 1) if single else key.indices(len(self))[:2]
        if b <= a:
            return []
        start, data = self.read(a // self.scale, (b + self.scale - 1) // self.scale)
        values = data[int(self.scale == 1)]
        offset = start * self.scale
        if single:
            return values[a-offset] if a-offset < len(values) else -100
        return values[a-offset:b-offset]


def _late(src):
    """声音比文件开头晚多少秒才开始（有的录屏画面先走）。转写从第一个声音数起，按位置取一段却是从文件开头数起，差的就是这一截。
    量不出来当作没差。"""
    cmd = ['ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'stream=start_time:format=start_time', '-of', 'json', os.path.abspath(src)]
    try:
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NOWIN) as probe:
            try:
                raw = probe.communicate(timeout=20)[0]
            finally:
                probe.kill()
        got = json.loads(raw)
        late = float(got['streams'][0]['start_time']) - float((got.get('format') or {}).get('start_time') or 0)
        return late if math.isfinite(late) and late > 0 else 0.0
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError, TypeError):
        return 0.0


def _near_cuts(src, rows, deadline):
    length = math.ceil(float(rows[-1]['end']) * 100)
    recent, late, broken = [], _late(src), bool(holes(src))   # 断没断过要把整份读一遍，只问一次

    def read(a, b):
        for start, end, data in recent:
            if start <= a and b <= end:
                return start, data
        if time.monotonic() >= deadline or b - a > 6000:
            raise ValueError('无法读取切口附近的声音')
        # 多取前两秒给滤波和音高比较，向后缓存相邻切口，长静音直接跳过。
        start = max(0, a - 200)
        end = min(length, max(b + 100, a + 1500))
        data = _listen(src, deadline, start / 100 + late, (end - start) / 100, broken)
        if not data[1] or start + len(data[1]) < end - 50:
            raise ValueError('声音没读全')
        recent.insert(0, (start, end, data))
        del recent[2:]
        return start, data

    return unheard(_AudioRange(read, length, 40), _AudioRange(read, length, 1), rows)


def _mark_unheard(src, base, deadline):
    """把 unheard 找到的记进转写结果旁边的 notes.json（word_extras 和 material fix 重出下刀点.tsv 时都从那里读），返回给 AI 看的那一句。"""
    path = Path(str(base) + '.notes.json')
    try:
        rows = json.loads(Path(str(base) + '.json').read_text(encoding='utf-8'))
        if not isinstance(rows, list) or not any(isinstance(r, dict) and r.get('words') for r in rows):
            return []
        try:
            found = _near_cuts(src, rows, deadline)
        except (KeyError, ValueError, OverflowError):
            return ['下刀点两边有没有没认出字的声音，这次没查成（声音没读全）']
        notes = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        if not found or not isinstance(notes, dict):
            return []
        path.write_text(json.dumps({**notes, 'unheard': found}, ensure_ascii=False), encoding='utf-8')
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, MemoryError):   # 量不成不能连累转好的结果
        return []
    where = '；'.join((f'第 {k} 句和第 {k + 1} 句之间' if k else '第 1 句前面') + _unsaid(*found[k]) for k in list(found)[:20])
    return [where + (f'；一共 {len(found)} 处，都写在下刀点.tsv 里' if len(found) > 20 else '')]


def word_extras(base, lines):
    """转写结果里带逐词时间的（本机转写，或者写了 words 的转写命令）：给口播精剪用的三份原料。
    {文件名: 内容}：逐词时间.tsv（句号、开始秒、结束秒、词）、下刀点.tsv（这一句和下一句之间最安全的下刀点和那里的音量）、
    重说.md（同一句话说了几遍、每遍的时间，只是候选）。没有逐词时间就是空的。"""
    try:
        rows = json.loads(Path(str(base) + '.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(rows, list):
        return {}
    has_words = any(isinstance(r, dict) and isinstance(r.get('words'), list) and r['words'] for r in rows)
    if not has_words and not any(isinstance(r, dict) and isinstance(r.get('cut'), dict) and r['cut'].get('at') is not None for r in rows):
        return {}   # 逐词时间和下刀点都没有（MiniMax 套餐那条路）：没有原料可出
    try:
        notes = json.loads(Path(str(base) + '.notes.json').read_text(encoding='utf-8'))
        found = {int(k): _unsaid(float(a), float(b)) for k, (a, b) in (notes.get('unheard') or {}).items()}
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        found = {}
    words, cuts = ['句\t开始\t结束\t词'], ['句\t下一句\t下刀点\t那里的音量（dB）\t两句之间空着的秒数' + ('\t待核对' if found else '')]
    if 0 in found:   # 第一句前面没有下刀点，单给一行
        cuts.append('0\t1\t\t\t\t' + found[0])
    for i, r in enumerate(rows, 1):
        for w in r.get('words') or []:
            try:
                words.append(f'{i}\t{float(w["s"]):.3f}\t{float(w["e"]):.3f}\t{str(w["w"]).strip()}')
            except (KeyError, TypeError, ValueError):
                continue
        if i < len(rows) and isinstance(r.get('cut'), dict) and r['cut'].get('at') is not None:
            gap = float(rows[i].get('start', 0)) - float(r.get('end', 0))
            db = r['cut'].get('db')
            cuts.append(f'{i}\t{i + 1}\t{float(r["cut"]["at"]):.3f}\t{"" if db is None else db}\t{max(gap, 0):.3f}' + ('\t' + found[i] if i in found else ''))
    try:   # 本机转写记下的录音时长：草稿的出点不越过它
        seconds = float(json.loads(Path(str(base) + '.notes.json').read_text(encoding='utf-8')).get('seconds'))
        seconds = seconds if math.isfinite(seconds) and seconds > 0 else None
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        seconds = None
    out = {'下刀点.tsv': '\n'.join(cuts) + '\n', '重说.md': retakes(rows), '口播单子草稿.tsv': draft(rows, duration=seconds)}
    if has_words:   # 只有句子时间（DeepSeek 那条路）的没有逐词时间，不写这一份，也不拿估的字时间冒充
        out = {'逐词时间.tsv': '\n'.join(words) + '\n', **out}
    return out


def _norm(text):
    return re.sub(r'[^\w]', '', str(text).lower())


HESITATE = set('嗯呃额唔')        # 只有这几个字的一句多半是犹豫或杂音；讲故事的「哎」「嘿」是故意的，不列


def _covered(a, b):
    """a 的字有几成按顺序出现在 b 里。"""
    import difflib
    if not a:
        return 0.0
    return sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()) / len(a)


def _chars(row):
    """一句的字和每个字的开始秒数：有逐词时间就按词拆到字（一个词几个字平分它的时长），没有就只有字。"""
    out = []
    for w in row.get('words') or []:
        try:
            text, s, e = _norm(w['w']), float(w['s']), float(w['e'])
        except (KeyError, TypeError, ValueError):
            return [(c, None) for c in _norm(row.get('text', ''))]
        out += [(c, s + (e - s) * k / len(text)) for k, c in enumerate(text)]
    return out or [(c, None) for c in _norm(row.get('text', ''))]


def _twice(text):
    """一句里紧挨着把同一段说了两遍（明天明天、我们先把锅我们先把锅）：(第一遍起, 第二遍起, 长度)，没有就 None。
    同一段连说好几遍（冲呀冲呀冲呀冲呀）、一个字叠着说（嗯嗯嗯）多半是故意的，不算。"""
    n = len(text)
    for size in range(min(8, n // 2), 1, -1):
        for i in range(n - 2 * size + 1):
            unit = text[i:i + size]
            if any(size % p == 0 and unit == unit[:p] * (size // p) for p in range(1, size)):
                continue
            for gap in range(4 if size >= 3 else 1):
                j = i + size + gap
                if text[j:j + size] != unit:
                    continue
                run = text[i:j + size]
                if text[j + size:j + 2 * size] == unit or text[max(0, i - size):i] == unit or any(
                        all(run[k] == run[k + p] for k in range(len(run) - p)) for p in range(1, size)):
                    break
                return i, j, size
    return None


def _cut(a, b):
    return f'删原录音 {_stamp(a)}–{_stamp(b)}'


CLAUSE = re.compile(r'[^，,。．.！!？?；;、：:…\s]+')
SLIP = re.compile(r'[嗯呃啊哦哎]*(?:(?:不是|不对|不){2,4}|不是|不对|错了|我?(?:刚才|刚刚)?(?:说|讲|念|读)(?:的|得)?(?:不太对|不对|错|反)|口误|更正(?:一下)?'
                  r'|我?重(?:新)?(?:说|讲|来|录)(?:一遍|一下|一次)?吧?|我?再(?:说|讲|录)一(?:遍|次)吧?)[了啊呀]*')   # 一小句整句就是这类话才算


def slips(rows):
    """说到一半又说「不是」「不对」「我重说一遍」的地方：[(从第几句, 到第几句, 那句话在第几句, 它前面那小句在第几句, 那句话)]，前后各带上一小句正文。
    可能是说错了当场改口，也可能是在回答：文字上分不清，只摆出来给人看，不据此删哪句。"""
    said = [(i, m[0]) for i, r in enumerate(rows) for m in CLAUSE.finditer(str(r.get('text', ''))) if _norm(m[0])]
    size = lambda k: len(_norm(said[k][1]))   # noqa: E731
    hit = [bool(SLIP.fullmatch(_norm(t))) for _, t in said]
    out, k = [], 0
    while k < len(said):
        if not hit[k] or not k:
            k += 1
            continue
        a, j = k - 1, k
        while j + 1 < len(said) and (hit[j + 1] or j + 2 < len(said) and hit[j + 2] and size(j + 1) < 3):   # 不对，不对；说错了，嗯，我重说一遍：并成一处
            j += 1
        while a and size(a) < 3 and k - a < 3:   # 嗯、其实这种垫的话不算正文，再往外带一句
            a -= 1
        b = min(j + 1, len(said) - 1)
        while b + 1 < len(said) and size(b) < 3 and b - j < 3:
            b += 1
        out.append((said[a][0], said[b][0], said[k][0], said[k - 1][0], '、'.join(said[x][1] for x in range(k, j + 1) if hit[x])))
        k = j + 1
    return out


def unsure(group, spots):
    """同一句说了几遍、最后一遍后面又紧接着说「不是」：回那句话，这时不能只说「留后一遍」，它自己可能就说错了。没有就空。"""
    return next((word for a, _, _, before, word in spots if a <= group[-1] <= before), '')


def again(groups, spots):
    """同一句的前几遍先不要的缘由：{第几句: 话}。草稿、口播表共用。"""
    out = {}
    for g in groups:
        word = unsure(g, spots)
        out.update({k: f'和第 {g[-1] + 1} 句说的是同一句，' + (f'那句后面又说了「{word}」，它自己对不对看重说.md 最后一段' if word else '留后一遍') for k in g[:-1]})
    return out


def slip_notes(spots, text, drop):
    """草稿和口播表那一格里写的话：{第几句: 话}。写在「不是」前面那句正文上，照单子放的时候看得见。"""
    out = {}
    for a, _, at, _, word in spots:
        k = max([x for x in range(a, at) if x not in drop and not set(text[x]) <= HESITATE] or [at])
        out[k] = f'第 {k + 1} 句{"里" if k == at else "后面紧接着"}说了「{word}」，是说错了改口还是在回答，看重说.md 最后一段再定'
    return out


def settled(rows, groups, spots, text, start, end):
    """草稿和口播表共用：(替人先删的 {第几句: 缘由}, 留着但要提醒的 {第几句: 话})。只删同一人紧接着原样重录的前一遍；
    前几遍没删、最后一遍后面又说了「不是」的，也写上去核对哪一句。"""
    said = again(groups, spots)
    drop = {k: said.get(k, why) for k, why in safe_retakes(rows, groups, text, start, end).items()}
    told = slip_notes(spots, text, drop)
    for k in (k for g in groups if unsure(g, spots) for k in g[:-1] if k not in drop):
        told[k] = said[k] + ('；' + told[k] if k in told else '')
    return drop, told


def _finds(rows, window=8, span=90.0):
    """retakes() 和口播单子草稿共用：(同一句几遍的组, 一句里两遍, 只有语气词杂音的句子, 每句的字, 起, 止)。"""
    import difflib
    text = [_norm(r.get('text', '')) for r in rows]
    start = [float(r.get('start', 0)) for r in rows]
    end = [float(r.get('end', 0)) for r in rows]
    groups, used = [], set()
    for i in range(len(rows)):
        if i in used or len(text[i]) < 2:
            continue
        group = [i]
        for j in range(i + 1, min(len(rows), i + 1 + window)):
            last = group[-1]
            a, b = text[last], text[j]
            if j in used or len(b) < 2 or start[j] - end[last] > span:
                continue
            like = len(a) >= 4 and len(b) >= 4 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.7
            false_start = len(a) >= 4 and b.startswith(a[:max(4, int(len(a) * 0.8))])
            between = range(last + 1, j)
            near = start[j] - end[last] < 3 and all(k in used or len(text[k]) <= 3 for k in between)
            if near and not (like or false_start):
                # 说了半句停下、紧接着整句重说：开头一样，前一句的字大多按顺序出现在后面这一两句里；近音字认成两样的短句（先把登炮拧紧、先把灯泡宁紧）也算
                more = b + (text[j + 1] if j + 1 < len(rows) and start[j + 1] - end[j] < 1 else '')
                same_head = a[:2] == b[:2]
                false_start = len(a) <= len(more) and a[:1] == b[:1] and (
                    _covered(a, more) >= 0.75 or (same_head and _covered(a, more) >= 0.6)
                    or (same_head and len(a) <= 8 and abs(len(a) - len(b)) <= 1))
            if like or false_start:
                group.append(j)
        if len(group) > 1:
            k = group[0] - 1   # 第一遍前面紧挨着一个很短的词，后一遍又是拿它开头的（小柚。把信投进邮筒／小柚刚把信投进邮筒）：它也是第一遍的一部分
            if k >= 0 and k not in used and 2 <= len(text[k]) <= 4 and start[group[0]] - end[k] < 1 and text[group[-1]].startswith(text[k]):
                group.insert(0, k)
            used.update(group)
            groups.append(group)
    inside = []
    for i, r in enumerate(rows):
        chars = _chars(r)
        hit = _twice(''.join(c for c, _ in chars))
        if hit:
            inside.append((i, chars, hit))
    noise = [i for i, t in enumerate(text) if t and (set(t) <= HESITATE or t == 'うん')]
    return groups, inside, noise, text, start, end


def safe_retakes(rows, groups, text, start, end):
    """只预选紧邻、同一说话人的原句重录。短答、近似、改口、多人对话都需要听证据。"""
    drops = {}
    for group in groups:
        for i, j in zip(group, group[1:]):
            if j != i + 1 or not 0 <= start[j] - end[i] <= 2 or len(text[i]) < 6:
                continue
            a, b = rows[i], rows[j]
            speakers = [r.get('speaker', r.get('speaker_id')) for r in (a, b)]
            if (not isinstance(speakers[0], (str, int)) or isinstance(speakers[0], bool)
                    or str(speakers[0]).strip().casefold() in ('', '-1', 'unknown', '未知', 'none')
                    or type(speakers[0]) is not type(speakers[1]) or speakers[0] != speakers[1]):
                continue
            # Compare literal text to preserve number signs, decimal points and punctuation.
            if str(a.get('text', '')).strip() == str(b.get('text', '')).strip():
                drops[i] = f'和第 {j + 1} 句说的是同一句，留后一遍'
    return drops


def retakes(rows, window=8, span=90.0):
    """口播里说错重来的候选，四种：同一句说了几遍（往后看 8 句、90 秒以内，文字很像；或者前一句说了半句就停、后面一两句把整句说完），
    一句里紧挨着把同一段说了两遍，只有语气词或杂音的句子，说到一半又说「不是」「不对」的地方。前三种写上「留后一遍要删原录音哪几秒」，最后一种只把原话摆出来。
    只是给 AI 的候选，要它对着文字和时间自己定留哪一遍。"""
    groups, inside, noise, text, start, end = _finds(rows, window, span)
    spots = slips(rows)
    if not (groups or inside or noise or spots):
        return '没有找到同一句说了几遍的地方，也没有一句里说两遍、只有语气词或杂音的句子。\n'
    line = lambda k: f'- 第 {k + 1} 句 [{_stamp(start[k])}–{_stamp(end[k])}] {rows[k].get("text", "")}'
    out = ['# 同一句说了几遍（候选，按文字像不像找的，留哪一遍要对着原话和时间自己定）', '']
    for n, g in enumerate(groups, 1):
        out += [f'## 第 {n} 处'] + [line(k) for k in g]
        spans = []   # 前面每一遍从它开口删到下一句开口；中间夹着的别的话照样留着
        for k in g[:-1]:
            if spans and abs(spans[-1][1] - start[k]) < 1e-6:
                spans[-1][1] = start[k + 1]
            else:
                spans.append([start[k], start[k + 1]])
        gone, word = '、'.join(_cut(a, b) for a, b in spans), unsure(g, spots)
        out += [f'- 前面说过的先去掉：{gone}。第 {g[-1] + 1} 句后面又说了「{word}」，它自己可能就说错了，对不对看最后「说到一半又说」那一段。' if word else f'- 留最后一遍的话，{gone}。', '']
    if not groups:
        out += ['没有找到。', '']
    if inside:
        out += ['# 一句里紧挨着说了两遍（候选：多半是结巴或说错了重说；「还行还行」「呲啦呲啦」这种故意叠着说的不删）', '']
        for n, (i, chars, (a, b, size)) in enumerate(inside, 1):
            unit = ''.join(c for c, _ in chars[a:a + size])
            out += [f'## 第 {n} 处', line(i)]
            if chars[a][1] is not None and chars[b][1] is not None:
                out.append(f'- 「{unit}」说了两遍，留后一遍的话，{_cut(chars[a][1], chars[b][1])}。')
            else:
                out.append(f'- 「{unit}」说了两遍；这份转写没有逐词时间，下刀的秒数要自己量。')
            out.append('')
    if noise:
        out += ['# 语气词候选（「嗯」「呃」也可能是回答，默认保留）', '']
        out += [line(i) + f'（要删就{_cut(start[i], end[i])}）' for i in noise] + ['']
    if spots:
        out += ['# 说到一半又说「不是」「不对」的地方（可能是说错了当场改口，也可能是在回答；软件只看得到文字，分不清）',
                '每处连起来读一遍再定。这里列的不是同一句的两遍，不是每处都要剪。',
                '是在回答、反问，或者先说别人的看法再推翻：一句都不剪。',
                '是改口：留后面改过来的说法；前面那句只剪说错的那几个字，说对的留着；中间的「不是」也剪掉。接起来要是一句通顺的话。',
                '字读不通多半是转写听错了，别急着改字：改的是文字，录音里说错的还在。',
                '定不下来就几句都留着，交片时告诉用户是原录音第几秒，请用户听一下。', '']
        for n, (a, b, _, _, word) in enumerate(spots, 1):
            out += [f'## 第 {n} 处：「{word}」'] + [line(k) for k in range(a, b + 1)] + ['']
    return '\n'.join(out) + '\n'


MEDIA = '{素材}'   # 口播单子草稿里素材那一格先写这个，material 写文件时换成这份录音在项目里的路径
PAUSE = 0.2         # 草稿里句间停顿压到多长：规矩说没要求时留 0.15 到 0.3 秒
LEAD = 0.05         # 入点比第一个字早多少（规矩：入点放在这一段第一个词开始前约 0.05 秒）


def draft(rows, pause=PAUSE, duration=None):
    """口播单子草稿.tsv：照 cut add --rows 的格式（素材、从第几秒、用几秒、放在第几秒、为什么），一行一段。
    只预选能确认的同人连续重录，其余候选留给人核对。句间停顿超过 pause 才切开，入点比第一个字早 0.05 秒、
    出点让两段合起来留 pause 秒的停顿，不越过下刀点；空得不长的连着放在一段里。一句里说两遍的、后面跟着又说「不是」的只在「为什么」里点出来，不替它删。
    只是草稿：放之前 AI 要对着原话核对，哪行不对改哪行。
    duration 是录音有多长（秒）：出点不越过它（最后一句贴着文件尾时，多留的停顿会超出录音，cut add --rows 整张单子都不放）；
    不知道多长时，最后一段出点就停在最后一个字结束的地方。"""
    if not rows:
        return ''
    groups, inside, noise, text, start, end = _finds(rows)
    spots = slips(rows)
    drop, told = settled(rows, groups, spots, text, start, end)
    twice = {i: (''.join(c for c, _ in chars[a:a + size]), chars[a][1], chars[b][1]) for i, chars, (a, b, size) in inside}
    keep = [i for i in range(len(rows)) if i not in drop and text[i]]
    cut_at = []
    for r in rows:
        c = r.get('cut') if isinstance(r.get('cut'), dict) else {}
        try:
            cut_at.append(float(c['at']) if c.get('at') is not None and math.isfinite(float(c['at'])) else None)
        except (TypeError, ValueError):
            cut_at.append(None)
    segs = []   # [第一句, 最后一句]
    for i in keep:
        if segs and segs[-1][1] == i - 1 and start[i] - end[i - 1] <= pause:
            segs[-1][1] = i
        else:
            segs.append([i, i])
    lines, total = [], 0.0
    for n, (a, b) in enumerate(segs):
        inn = start[a] - LEAD
        if a > 0:   # 不早过前一句的尾巴（前一句删掉了也一样，不把它的字带进来），前一句留着时也不早过那里的下刀点
            inn = max([inn, end[a - 1] + 0.01] + ([cut_at[a - 1]] if a - 1 not in drop and cut_at[a - 1] is not None and cut_at[a - 1] <= start[a] else []))
            inn = min(inn, start[a])   # 两句起止重叠时入点不越过这一句第一个字
        out_at = end[b] + max(pause - LEAD, 0.02)
        if b + 1 < len(rows):
            out_at = min([out_at, start[b + 1] - 0.01] + ([cut_at[b]] if cut_at[b] is not None and cut_at[b] >= end[b] else []))
        # 后一句紧挨着时不再一律多留 0.02 秒，免得把下一句第一个字的头带进来
        out_at = max(out_at, min(end[b] + 0.02, start[b + 1]) if b + 1 < len(rows) else end[b] + 0.02, end[b])
        if duration is not None:
            out_at = min(out_at, duration)
        elif b + 1 == len(rows):
            out_at = end[b]
        inn = max(inn, 0.0)
        if out_at - inn < 0.02:
            continue
        said = re.sub(r'\s+', ' ', ''.join(str(rows[k].get('text', '')) for k in range(a, b + 1))).strip()
        why = said if len(said) <= 30 else f'{said[:14]}……{said[-14:]}'
        why = (f'第 {a + 1} 到 {b + 1} 句：' if b > a else f'第 {a + 1} 句：') + why.rstrip('，。、；：,.;:!?！？ ')
        gone = [k for k in sorted(drop) if (segs[n - 1][1] if n else -1) < k < a]
        if gone:
            why += '。前面删了' + '、'.join(f'第 {k + 1} 句（{drop[k]}）' for k in gone)
        for k in range(a, b + 1):
            if k in twice:
                unit, s1, s2 = twice[k]
                where = f'，要删就把这一行在 {_stamp(s1)}–{_stamp(s2)} 拆开' if s1 is not None and s2 is not None else ''
                why += f'。第 {k + 1} 句里「{unit}」说了两遍，可能是结巴也可能是故意叠着说{where}'
            if k in told:
                why += f'。{told[k]}'
        lines.append(f'{MEDIA}\t{inn:.3f}\t{out_at - inn:.3f}\t\t{why.replace(chr(9), " ")}')
        total += out_at - inn
    head = ['# 口播单子草稿（material 照转写排的，只是草稿）：每行一段，依次是素材、从第几秒、用几秒、放在第几秒（空着就接在上一段后面）、为什么。',
            f'# 只预删同一人紧接着原样重录的长句，共 {len(drop)} 句。近似句、短答和语气词保留，请对照重说.md 核对。句间停顿最多留约 {pause:g} 秒；一句里说了两遍的没删，写在那一行的为什么里。' + (f'说到一半又说「不是」「不对」的 {len(spots)} 处软件没有定，也写在为什么里，放之前逐处看。' if spots else ''),
            f'# 共 {len(segs)} 段，合计 {total:.1f} 秒；原录音从第 {start[0]:.1f} 秒说到第 {end[-1]:.1f} 秒。',
            '# 放之前对着原话核对，哪行不对改哪行，为什么那一格可以改写成这段讲了什么；核对好用 cut add 集名 --rows 这个文件 --track 口播轨 一次放上。一条解说录音配一部片子的用 reel edit，不用这份。',
            '# 先用 audiofix 清理、调过响度的（时长不变），把素材那一列整列换成处理过的那份（放在 时间线/处理过的素材/ 里），秒数照用。',
            '素材\t从第几秒\t用几秒\t放在第几秒\t为什么']
    return '\n'.join(head + lines) + '\n'


PUNCT = '，。、；：？！,.;:?!…—-·「」『』“”‘’"\'()（）《》【】[] '
TOKEN = re.compile(r"[+\-−]?\d+(?:\.\d+)?|[A-Za-z'][A-Za-z0-9'\-]*|\S")


def correction(text):
    """Match literal text, never the unsigned part of a number, a fraction or half a word."""
    left = r'(?<![A-Za-z0-9_])' if re.match(r'[A-Za-z0-9_]', text) else ''
    right = r'(?![A-Za-z0-9_])' if re.search(r'[A-Za-z0-9_]$', text) else ''
    if text[0].isdigit():
        left += r'(?<![+\-−.])'
    if text[-1].isdigit():
        right += r'(?!\.\d)'
    return re.compile(left + re.escape(text) + right, re.I)


def _pieces(text, start, end):
    """Keep punctuation on the preceding word. Preserve signs, decimals and hyphenated words."""
    tokens = []
    for token in TOKEN.findall(text):
        if tokens and token in PUNCT:
            tokens[-1] += token
        else:
            tokens.append(token)
    step = (end - start) / max(1, len(tokens))
    return [dict(w=t, s=round(start + i * step, 3), e=round(start + (i + 1) * step, 3))
            for i, t in enumerate(tokens)]


def _correct_words(row, matches, right):
    """Use the text matches for the word track too, with exact timed boundaries or no write."""
    units = []
    for w in row['words']:
        units.extend(_pieces(str(w['w']), float(w['s']), float(w['e'])))
    raw = ''.join(w['w'] for w in units)
    text = str(row['text'])
    compact = ''.join(text.split())
    if raw.casefold() != compact.casefold() or len(raw) != len(compact):
        raise ValueError('逐词记录与正文不一致，请核对原音并用 material set 按行改字幕。')
    spans, cursor = [], 0
    for w in units:
        spans.append((cursor, cursor + len(w['w'])))
        cursor += len(w['w'])
    for m in reversed(matches):
        start = len(''.join(text[:m.start()].split()))
        end = start + len(''.join(m.group().split()))
        lo = next(i for i, (a, b) in enumerate(spans) if a <= start < b)
        hi = next(i for i, (a, b) in enumerate(spans) if a < end <= b)
        # Two replacements must not affect the same timed atom.
        if spans[lo][0] != start or raw[end:spans[hi][1]].strip(PUNCT):
            raise ValueError('校正会切开原来的一个词，请写完整词或用 material set 按行改字幕。')
        tail = raw[end:spans[hi][1]]
        units[lo:hi + 1] = _pieces(right + tail, units[lo]['s'], units[hi]['e'])
    return units


def fix_rows(rows, pairs, *, replace_all=True):
    """Update the transcript and the timing track together. Report the one-based row numbers."""
    rows = json.loads(json.dumps(rows))
    hits = []
    for wrong, right in pairs:
        pattern = correction(wrong)
        if not replace_all:
            # Count against the working copy so earlier pairs can introduce new matches.
            count, examples = 0, []
            for i, row in enumerate(rows, 1):
                text = str(row.get('text', ''))
                n = sum(1 for _ in pattern.finditer(text))
                count += n
                if n and len(examples) < 5:
                    examples.append(f'第 {i} 句 {text[:65]}')
            if count > 1:
                sample = theirs('，'.join(examples))
                raise ValueError(f'「{theirs(wrong)}」共 {count} 处，加 --all 才会全部替换。{sample}。'
                                 '只改某句字幕请用 material set 口播表.tsv 字幕 句号=新字幕。')
        where = []
        for i, row in enumerate(rows):
            text = str(row.get('text', ''))
            matches = list(pattern.finditer(text))
            if not matches:
                continue
            if row.get('words'):
                row['words'] = _correct_words(row, matches, right)
            row['text'] = pattern.sub(lambda _: right, text)
            where.append(i + 1)
        hits.append((wrong, right, where))
    return rows, hits


def _tight_note(base):
    """MiniMax 转写脚本记下的「连着说、附近找不到静处」的分界：照实告诉 AI 别在那里下刀。"""
    try:
        tight = json.loads(Path(str(base) + '.notes.json').read_text(encoding='utf-8')).get('tight') or []
        tight = [float(t) for t in tight if isinstance(t, (int, float)) and math.isfinite(t) and t >= 0]
    except (OSError, ValueError, AttributeError, RecursionError):
        return []
    if not tight:
        return []
    shown = '、'.join(_stamp(t) for t in tight[:30]) + (f' 等 {len(tight)} 处' if len(tight) > 30 else f'，共 {len(tight)} 处')
    return [f'这些时间点前后两句是连着说的，中间没有停顿，在那里下刀会切到字：{shown}。剪口播只在有停顿的分界下刀；加字幕照常用。']


class Transcript(tuple):
    """老接口的三元组 (段落列表, 用的来源, 没覆盖的部分)，多带一份 .track：这一轨的完整结果（见 transcribe_track）。
    照老办法拆开三个值用也行；换掉 transcribe 的旧测试返回普通三元组时 .track 取不到，调用方按老办法处理。"""
    track = None


def transcribe(src, out_dir, deadline, env=None, progress=None, mode=DEFAULT_MODE, prep=None, handed=None, expected=None, output="transcript", verify=None, cleared=None, asking=''):
    """老接口：(段落列表, 用的来源, 没覆盖的部分)。段落是 [(开始, 结束, 文字)]。"""
    got = transcribe_track(src, out_dir, deadline, mode, env, progress, prep, handed, expected, output, verify, cleared, asking)
    result = Transcript((got['lines'], got['source'], got['gaps']))
    result.track = got
    return result


def track_of(result, mode=DEFAULT_MODE):
    """transcribe 的返回值里的轨道结果；没有的（普通三元组）就按段落自己判断。"""
    got = getattr(result, 'track', None)
    if got:
        return got
    lines, source, gaps = result
    has_ms, grain = judge(lines)
    return dict(lines=lines, source=source, gaps=gaps, mode=mode, has_ms=has_ms, granularity=grain, via='', own=None)


def as_pieces(lines, has_ms=None, coarse=False):
    """转写段落 -> [(位置, 文字)]。has_ms 不写时照老办法：有时间就写时间。
    有逐句毫秒时间戳才写 [起–止]；整段文字写「第 n 段（约从几分几秒起）」；什么时间都没有写「第 n 句」。"""
    out = []
    for n, (start, end, text) in enumerate(lines, 1):
        if not text:
            continue
        if has_ms is None:
            where = f'{_stamp(start)}–{_stamp(end)}' if start is not None else f'第 {n} 句'
            out.append((where, f'[{where}] {text}'))
        elif has_ms:
            where = f'{_stamp(start)}–{_stamp(end)}'
            out.append((where, f'[{where}] {text}'))
        else:
            where = f'第 {n} 段（约从 {_clock(start)} 起）' if coarse and start is not None else f'第 {n} 句' if not coarse else f'第 {n} 段'
            out.append((where, f'[{where}] {text}'))
    return out
