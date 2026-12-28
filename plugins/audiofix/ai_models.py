"""智能抠像、人声分离、消除笔要用的模型和运行库：软件自己准备（shell/model_install.py），装在代装程序文件夹的 ai 下面。
这里只读那个文件夹、起软件自己的准备程序，不写工作目录以外的任何东西。plugins/post/ai_models.py、plugins/audiofix/ai_models.py 是同一份（插件之间不互相引用，test_ai_models 核对两份一样）。"""
import json
import os
import subprocess
import sys
from pathlib import Path

SOFTWARE = Path(__file__).resolve().parents[2]
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
TITLES = dict(runtime='AI 模型运行库', matte='智能抠像模型', separate='人声分离模型', erase='消除笔模型')
SIZE = dict(matte=25888640, separate=304321552, erase=28079181)
MB = dict(matte=50, separate=330, erase=55)   # 第一次大约要下多少兆（含运行库 25 兆）
PREPARE = 'auto'   # 'auto'：用软件自带的准备程序；None：不准备（测试）；列表：就跑这条命令（测试里换成假的）
KEEP_OFF = '不要自己装库、下模型，也不要叫用户去找模型文件。'
SAYS = {   # 准备程序的失败代码 -> 给 AI 的话（准备是软件自己做的，没有叫谁动手）
    'offline': '这台电脑现在连不上网，软件准备不了{t}。已经下到的部分留着，联网以后再用这条命令，软件会接着下。',
    'download': '软件准备{t}时，几个下载地址都没拿全（网络太慢或者对方暂时不给）：{why}已经下到的部分留着，过一会儿再用这条命令会接着下。',
    'disk': '{why}请用户腾出空间后说一声，再用这条命令。',
    'blocked': '软件准备{t}时被系统或杀毒软件拦下了。请用户在杀毒软件里放行小薇，再用这条命令。',
    'busy': '{t}正在另一处准备，还没好。等一两分钟再用这条命令。',
    'cancelled': '准备{t}中途被停掉了，已经下到的部分留着，下一次用这条命令会接着下。',
}
if sys.platform == 'darwin':
    SAYS['blocked'] = '小薇准备{t}没成功，可能是文件夹写不进去、程序没跑起来，或被系统拦了。请用户打开「系统设置」，点「隐私与安全性」往下看，有「仍要打开」就点，点好后再用这条命令；没有就退出小薇重新打开再试，还不行就把这句话发给我们，或先不用这个功能。'
    SAYS['unsupported'] = '{why}照实告诉用户这一步在这台电脑上用不了。'   # 英特尔芯片、系统太旧：准备程序直接说装不了，不写这条会说成「原因不明，过一会儿再试」


def root(env=None):
    env = os.environ if env is None else env
    base = env.get('CREATOR_PROGRAMS_DIR', '').strip()
    return Path(base) / 'ai' if base else None


def ready(name, env=None):
    top = root(env)
    if top is None:
        return False
    folder = top / name
    if name == 'runtime':
        return (folder / '版本.json').is_file() and (folder / 'onnxruntime' / '__init__.py').is_file()
    model = folder / 'model.onnx'
    return (folder / '版本.json').is_file() and model.is_file() and model.stat().st_size == SIZE[name]


def model_path(name, env=None):
    return root(env) / name / 'model.onnx'


def providers(env=None):
    """装好的运行库试出来的计算设备（版本.json 里记着）；DirectML 在列表里说明有显卡能用。"""
    try:
        return json.loads((root(env) / 'runtime' / '版本.json').read_text(encoding='utf-8')).get('providers') or []
    except (OSError, ValueError, TypeError, AttributeError):
        return []


def onnxruntime(env=None):
    """载入运行库：软件准备好的那份优先，没有就用这台电脑 Python 里自带的；都没有回 None。"""
    if ready('runtime', env):
        place = str(root(env) / 'runtime')
        if place not in sys.path:
            sys.path.insert(0, place)
    try:
        import onnxruntime as ort
    except ImportError:
        return None
    try:
        ort.set_default_logger_severity(3)
    except Exception:   # noqa: BLE001
        pass
    return ort


def argv(name):
    if PREPARE == 'auto':
        script = SOFTWARE / 'shell' / 'model_install.py'
        return [sys.executable, '-B', '-m', 'shell.model_install', name, '--cli'] if script.is_file() else None
    return None if PREPARE is None else [*PREPARE, name]


def prepare(name, budget=None, env=None):
    """模型没准备好就让软件自己准备。回 (好了没有, 给 AI 的话)。budget 秒内没准备完就停下（已经下到的留着，下次接着下），回 (False, 'slow')。"""
    if ready(name, env) and ready('runtime', env):
        return True, ''
    title = TITLES[name]
    if root(env) is None:
        return False, f'软件没告诉这条命令代装程序放在哪，准备不了{title}。请用户从小薇里重新打开这个项目再试；{KEEP_OFF}'
    cmd = argv(name)
    if not cmd:
        return False, f'这一版的软件里没有准备{title}的程序，做不了这一步。如实告诉用户；{KEEP_OFF}'
    env_run = dict(os.environ if env is None else env, PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
    try:
        done = subprocess.run(cmd, cwd=str(SOFTWARE), capture_output=True, timeout=budget, stdin=subprocess.DEVNULL, creationflags=HIDE, env=env_run)
    except subprocess.TimeoutExpired:
        return False, 'slow'
    except OSError:
        return False, f'准备{title}的程序起不来。如实告诉用户；{KEEP_OFF}'
    last = {}
    for line in done.stdout.decode('utf-8', 'replace').splitlines():
        try:
            last = json.loads(line)
        except ValueError:
            continue
    if last.get('stage') == 'done' and ready(name, env):
        return True, ''
    code, why = str(last.get('code') or 'unknown'), str(last.get('why') or '')
    text = SAYS.get(code, '软件准备{t}没有成功（原因不明）。如实告诉用户，过一会儿可以再用这条命令试一次。').format(t=title, why=(why + '。') if why and not why.endswith('。') else why)
    return False, text + KEEP_OFF


def first_time(name):
    """第一次用、要先准备模型时回话里说的一句。"""
    return f'第一次用要先准备{TITLES[name]}（软件自己下载，约 {MB[name]} 兆，下好以后一直留着，以后不用再下）。'


def session(ort, path, gpu=True):
    """推理会话：有显卡能用就先用显卡（DirectML），建不起来退回处理器。回 (会话, 用的是什么)。"""
    have = ort.get_available_providers()
    if gpu and 'DmlExecutionProvider' in have:
        try:
            return ort.InferenceSession(str(path), providers=['DmlExecutionProvider', 'CPUExecutionProvider']), '显卡'
        except Exception:   # noqa: BLE001  显卡驱动太老、显存不够：退回处理器
            pass
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = max(1, min(8, (os.cpu_count() or 4) // 2))
    return ort.InferenceSession(str(path), sess_options=opts, providers=['CPUExecutionProvider']), '处理器'
