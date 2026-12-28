"""内置动画的底座：把一个 HyperFrames 动画工程渲成视频、跑 Sculta 出模型，以及第一次用时下载要的东西。

用软件自带的 Python 跑：python -B shell/anim_engine.py <子命令> …（约定和退出码见下面 USAGE）
- check：不联网，几秒内回一行 JSON，说能不能渲、缺什么、要下多大。
- prepare：下载 HyperFrames（npm 包逐个）、Sculta（npm 上的 WASM 版）、需要时的备用浏览器。只认 shell/anim_deps.json 里的 sha256：
  先下到临时文件，核对通过才改名放好；对不上就删掉、不运行、照实说。放在 programs_dir()/anim/ 下，不放程序文件夹。
- render：用软件自带 Electron 里的 Node 跑 HyperFrames，浏览器先用系统自带的 Edge，只用显卡编码（N 卡、核显、A 卡），
  都不行就失败，不退回处理器编码；渲完核成片，发现是处理器编的就删掉报失败。渲染不联网（shell/anim_offline.cjs）。
- sculta：用同一个 Node 跑钉死版本的 sculta-3d。
每次运行前都对已经下好的东西再核一次：可执行文件（.exe .dll .node）每次重算 sha256，其余文件大小或修改时间变了就重算，对不上不运行。
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from shell.program_finder import programs_dir  # noqa: E402

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
MAC = sys.platform == 'darwin'
MANIFEST = ROOT / 'shell' / 'anim_deps.json'
OFFLINE = ROOT / 'shell' / 'anim_offline.cjs'   # 渲染时先加载它：不联网
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'
RECORD = '.verified.json'
BINARY = ('.exe', '.dll', '.node', '.wasm')   # 每次运行前都重算 sha256 的文件
CODE = BINARY + ('.js', '.mjs', '.cjs', '.json')   # 装好以后多出来就不认的文件（Node 会先找到多出来的 .js）
if MAC:   # 苹果的程序没有后缀；访达会往文件夹里放 .DS_Store 这类，没后缀的多出来不算
    CODE, BINARY = CODE + ('.dylib',), BINARY + ('.dylib', '')
OK, BAD_ARGS, NOT_READY, NO_ENCODER, NO_BROWSER, RENDER_FAILED, CANCELLED, MISMATCH, WEB_REFS, NO_SCULTA, SCULTA_SCRIPT = 0, 2, 10, 11, 12, 13, 14, 15, 16, 20, 21
ENCODERS = ('nvenc', 'qsv', 'amf')   # 和 HyperFrames 自己探的先后一样（它还会探 videotoolbox、vaapi，Windows 上没有）
if MAC:
    ENCODERS = ('videotoolbox',)   # 苹果只有系统自带的这一种，HyperFrames 自己也会探它
ENCODER_TITLE = dict(videotoolbox='苹果的视频编码', nvenc='英伟达显卡编码', qsv='英特尔核显编码', amf='AMD 显卡编码')
QUALITY = ('draft', 'standard', 'high')
STALL = 900   # 渲染这么多秒没有任何进展就当卡死，停掉（电脑上别的渲染排队时 ffmpeg 可能被冻住好几分钟，5 分钟太短）
CPU_RETRIES = 2   # HyperFrames 自己探显卡编码偶尔超时、要退回处理器编码时，停掉重来几次
FLAKY, FLAKY_RETRIES = 'render_cancelled_parent_exited', 1   # HyperFrames 偶发自己停下的那句话；碰到重来几次
LOST_MODEL = '模型出不来：'   # 三维场的播放器（plugins/anim/three/player.js）说有模型、贴图没画出来：听到就停，不把缺了东西的片子当成渲好了
PAGE_ERROR, PAGE_ERROR_GRACE = '[Browser:PAGEERROR]', 60   # HyperFrames 打出页面脚本报错的那行；报错以后这么多秒还一帧没截、它也这么久一行没说，就停下照实说
# （只看报错后多久会误停：只能用处理器画 3D 的电脑光准备就四五十秒，页面上一个不碍事的报错不该让它渲不成；准备时它一直有输出，卡死时一声不出）
BUSY, BUSY_RETRIES = re.compile(r'EBUSY|resource busy or locked|browser is already running for|EPERM, Permission denied'), 1   # 临时文件、浏览器配置被占；碰到收干净重来几次
ONE_BROWSER, TWO_BROWSERS = 30, 300   # 这么多帧以内只开一个、两个浏览器抓帧；再长的按核数多开
FIRST_FRAME = 180   # 开渲这么多秒还一帧没截（没报错也算）：停下，把浏览器说过的话回给成员，不干等到 STALL
GPU_CHECK, GPU_WAIT, GPU_RETRIES = 'Checking browser GPU', 45, 1   # HyperFrames 开渲前先起一个浏览器查显卡，这时动画页面还没打开；一台电脑上第一次渲时它有时一直不回话，这么久没下文就停掉重来
SCULTA_TIMEOUT = 110   # 建模最长等这么久（插件一次调用要在两分钟内回）
PROBE_WAIT = 10   # 探一种显卡编码最多等几秒（满载时 N 卡要 5 秒左右；三种都探最多 30 秒，界面查状态等 60 秒）


def store(env=None):
    return programs_dir(env) / 'anim'


def manifest():
    m = json.loads(MANIFEST.read_text(encoding='utf-8'))
    return for_mac(m, platform.machine()) if MAC else m


def for_mac(m, machine):
    """苹果版：带程序的那两样换成苹果的（清单里 mac 那一栏）：esbuild 换成这种芯片的那个包，备用浏览器换成苹果的那一份。别的包各系统通用。"""
    own = m['mac']['arm64' if machine == 'arm64' else 'x64']
    tools = m['hyperframes']
    packages = [own['esbuild'] if p['name'] == '@esbuild/win32-x64' else p for p in tools['packages']]
    return dict(m, hyperframes=dict(tools, packages=packages), browser=own['browser'])


def mac_words(text):
    """苹果版：话里的 Edge、显卡驱动换成苹果上说得通的。"""
    if not MAC or not isinstance(text, str):
        return text
    return (text.replace('电脑上没找到 Edge 浏览器', '电脑上没找到 Chrome 浏览器').replace('Edge 浏览器', 'Chrome 浏览器').replace('约 123 兆', '约 105 兆' if platform.machine() == 'arm64' else '约 112 兆')
            .replace('这台电脑的显卡无法开启视频编码', '这台电脑没能开启系统自带的视频编码').replace('建议更新显卡驱动后再试', '建议重启电脑后再试'))


def say_json(**fields):
    sys.stdout.write(mac_words(json.dumps(fields, ensure_ascii=False)) + '\n')
    sys.stdout.flush()


def write_json(path, data, wait=3.0):
    """原子替换写：读的人不会读到写了一半的。Windows 上别人正开着这个文件时换名会被挡（PermissionError），
    就稍等再试，最多等 wait 秒；还不行就抛出去。进度这种丢一次无所谓的用 note()。"""
    path = Path(path)
    tmp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    deadline = time.monotonic() + wait
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
        while True:
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
    finally:
        tmp.unlink(missing_ok=True)


def note(path, data):
    """写进度：被挡住就算了，下一次进度会再写。"""
    try:
        write_json(path, data, wait=0.2)
    except OSError:
        pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def fps_arg(text):
    """帧率：整数照旧；29.97、23.976、59.94 这类按 NTSC 写成 30000/1001 这样的精确分数；也收 30000/1001 这种写法。范围 1～240。"""
    try:
        value = Fraction(str(text).strip())
    except (ValueError, ZeroDivisionError):
        raise argparse.ArgumentTypeError(f'帧率不对：{text}')
    if not 1 <= value <= 240:
        raise argparse.ArgumentTypeError(f'帧率要在 1 到 240 之间：{text}')
    for base in (24, 30, 48, 60, 120):
        if abs(value - Fraction(base * 1000, 1001)) < Fraction(1, 100) and value != base:
            value = Fraction(base * 1000, 1001)
            break
    else:
        value = value.limit_denominator(1001)
    return str(value.numerator) if value.denominator == 1 else f'{value.numerator}/{value.denominator}'


def frames_arg(text):
    """帧号列表「99,339」：正整数、从小到大、不重复。"""
    try:
        got = [int(x) for x in str(text).split(',') if x.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError(f'帧号不对：{text}')
    if not got or any(k <= 0 for k in got) or got != sorted(set(got)):
        raise argparse.ArgumentTypeError(f'帧号要是从小到大的正整数：{text}')
    return got


def plan_hash(part):
    """这一样东西在清单里的「身份」：清单改了（换版本、换哈希），已经装好的就不算数，要重新 prepare。"""
    return hashlib.sha256(json.dumps(part, sort_keys=True).encode()).hexdigest()


# ---------- 找程序 ----------

def electron():
    """软件自带的 Electron（当 Node 用）。不用 PATH 上的 node：用户的电脑上不一定有，有也版本不定。"""
    try:
        app = json.loads(os.environ.get('CREATOR_CUT_APP') or 'null')
        if isinstance(app, list) and app and Path(app[0]).is_file():
            return Path(app[0])
    except ValueError:
        pass
    if MAC:   # 装好的 .app：程序文件夹在 Contents/Resources/app，主程序在 Contents/MacOS；从检出里跑的用 npm 装的那份 Electron
        for folder in (ROOT.parents[1] / 'MacOS', ROOT / 'shell' / 'node_modules' / 'electron' / 'dist' / 'Electron.app' / 'Contents' / 'MacOS'):
            exe = next((p for p in sorted(folder.glob('*')) if p.is_file() and os.access(p, os.X_OK)), None) if folder.is_dir() else None
            if exe:
                return exe
        return None
    exe = ROOT / 'shell' / 'node_modules' / 'electron' / 'dist' / 'electron.exe'
    return exe if exe.is_file() else None


def edge():
    if MAC:   # 苹果不带 Edge：有 Chrome、Edge 这类就用（同一个内核），都没有就下备用浏览器
        for name in ('Google Chrome', 'Microsoft Edge', 'Chromium'):
            for folder in (Path('/Applications'), Path.home() / 'Applications'):
                exe = folder / f'{name}.app' / 'Contents' / 'MacOS' / name
                if exe.is_file():
                    return exe
        return None
    for base in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles'), os.environ.get('LOCALAPPDATA')):
        if base:
            exe = Path(base) / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'
            if exe.is_file():
                return exe
    return None


def ffmpeg_pair():
    """软件自己代装的 ffmpeg（onboard 按写死的 SHA256 装的）优先，没有再用 PATH 上的。"""
    own = programs_dir() / 'ffmpeg'
    ext = '' if MAC else '.exe'
    if (own / ('ffmpeg' + ext)).is_file() and (own / ('ffprobe' + ext)).is_file():
        return own / ('ffmpeg' + ext), own / ('ffprobe' + ext)
    ff, fp = shutil.which('ffmpeg'), shutil.which('ffprobe')
    return (Path(ff), Path(fp)) if ff and fp else (None, None)


def run_quiet(argv, timeout, env=None, cwd=None, *, binary=False):
    try:
        p = subprocess.run(argv, capture_output=True, timeout=timeout, env=env, cwd=cwd, creationflags=HIDE)
        return p.returncode, p.stdout if binary else (p.stdout or b'').decode('utf-8', 'replace'), (p.stderr or b'').decode('utf-8', 'replace')
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, '', str(error)


class Job:
    """Windows 作业对象：放进来的进程，连同它以后起的子孙（Node、浏览器、ffmpeg），在本进程退出时由系统一起停掉，
    包括本进程被插件 p.kill() 强杀、来不及收拾的时候（Windows 杀父进程不会连带杀子进程）。建不成就什么也不做，退回只靠 kill_tree。"""
    def __init__(self):
        self.handle, self.watchers = None, []
        if os.name != 'nt':
            return
        try:
            import ctypes
            from ctypes import wintypes

            class Basic(ctypes.Structure):
                _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64), ('LimitFlags', wintypes.DWORD),
                            ('MinimumWorkingSetSize', ctypes.c_size_t), ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                            ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]

            class Extended(ctypes.Structure):
                _fields_ = [('BasicLimitInformation', Basic), ('IoInfo', ctypes.c_uint64 * 6), ('ProcessMemoryLimit', ctypes.c_size_t),
                            ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
            k = ctypes.WinDLL('kernel32', use_last_error=True)
            k.CreateJobObjectW.restype = wintypes.HANDLE
            k.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
            k.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
            k.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
            handle = k.CreateJobObjectW(None, None)   # 句柄不可继承：子进程拿不到它，本进程一退出作业就关
            if not handle:
                return
            info = Extended()
            info.BasicLimitInformation.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):   # JobObjectExtendedLimitInformation
                k.CloseHandle(handle)
                return
            self.k, self.handle = k, handle
        except (OSError, AttributeError, ValueError):
            self.handle = None

    def add(self, proc):
        """刚起的进程放进来（它还没来得及起浏览器之类的子进程）。放不进去不报错，照样有 kill_tree 兜底。"""
        if MAC:   # 没有作业对象：旁边守一个小进程，本进程没了它就把这一个连同它起的都停掉（shell/process_support.py 的 watch_job）
            from shell.process_support import watch_job
            self.watchers.append(watch_job(proc.pid))
        if self.handle:
            try:
                self.k.AssignProcessToJobObject(self.handle, int(proc._handle))
            except (OSError, AttributeError, ValueError, TypeError):
                pass
        return proc


JOB = None


def job():
    global JOB
    if JOB is None:
        JOB = Job()
    return JOB


TIMED_OUT = 'timeout'
SCULTA_SLOW = '建模超过 {n} 秒还没完成，已停止。模型太复杂时，建议拆开来做。'


def run_tree(argv, timeout, env=None, cwd=None):
    """像 run_quiet，但超时时连子孙进程一起停（Sculta 的 Node 会起 WASM 计算，只停 Node 那一层不够）。"""
    try:
        p = job().add(subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=cwd, creationflags=HIDE))
    except OSError as error:
        return None, '', str(error)
    try:
        so, se = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(p.pid)
        p.kill()
        try:
            so, se = p.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            so, se = b'', b''
        return None, (so or b'').decode('utf-8', 'replace'), TIMED_OUT
    return p.returncode, (so or b'').decode('utf-8', 'replace'), (se or b'').decode('utf-8', 'replace')


def probe_encoder(ffmpeg, width=1280, height=720):
    """按 HyperFrames 自己的探法（同样的参数）依次试 N 卡、核显、A 卡，回第一个打得开的；都不行回 None。"""
    width, height = width + width % 2, height + height % 2
    for enc in ENCODERS:
        argv = [str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', f'color=size={width}x{height}:rate=1:duration=1',
                '-frames:v', '1', '-an', '-pix_fmt', 'yuv420p', '-c:v', f'h264_{enc}']
        if enc == 'amf':
            argv += ['-rc', 'cqp', '-qp_i', '28', '-qp_p', '28']
        argv += ['-b:v', '4M', '-f', 'null', '-'] if enc == 'videotoolbox' else ['-bf', '0', '-f', 'null', '-']
        code, _, _ = run_quiet(argv, PROBE_WAIT)
        if code == 0:
            return enc
    return None


# ---------- 核对已经下好的 ----------

def installed(part, env=None):
    return store(env) / part['dir']


def verify(part, env=None):
    """已经下好的这一样还对不对。回 (状态, 一句话)：'ok'、'missing'（没下或清单换了，要 prepare）、'mismatch'（文件被改过，不运行）。"""
    folder = installed(part, env)
    rec_path = folder / RECORD
    if not rec_path.is_file():
        return 'missing', '还没下载'
    try:
        rec = json.loads(rec_path.read_text(encoding='utf-8'))
        files = rec['files']
        plan = rec.get('plan')
        if not isinstance(files, dict) or not all(isinstance(v, list) and len(v) == 3 for v in files.values()):
            raise ValueError
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return 'mismatch', '核对记录损坏，读不出来'
    if plan != plan_hash(part):
        return 'missing', '软件更新了，需要重新下载新版'
    seen = set()
    for rel, (size, mtime, digest) in files.items():
        path = folder / rel
        seen.add(rel)
        try:
            st = path.stat()
        except OSError:
            return 'mismatch', f'缺少文件 {rel}'
        if path.suffix.lower() in BINARY or st.st_size != size or st.st_mtime_ns != mtime:
            if sha256_file(path) != digest:
                return 'mismatch', f'文件 {rel} 和下载时不一样'
    for path in folder.rglob('*'):   # 多出来的程序和脚本也不认（node_modules 里多一个 chalk.js，Node 会先找到它）
        if path.is_file() and path.suffix.lower() in CODE and path.name != RECORD and path.relative_to(folder).as_posix() not in seen:
            return 'mismatch', f'多出不明程序 {path.relative_to(folder).as_posix()}'
    return 'ok', ''


def record(folder, part, hashes):
    """记下每个文件的大小、修改时间和 sha256。hashes 是解包时边写边算的（{相对路径: sha256}），不再把几千个文件重读一遍
    （杀毒软件会扫刚写的文件，重读一遍要三四分钟）。解出来的文件必须一个不多、一个不少。"""
    files = {}
    for path in sorted(folder.rglob('*')):
        if path.is_file() and path.name != RECORD:
            rel = path.relative_to(folder).as_posix()
            if rel not in hashes:
                raise Failed('mismatch', f'安装包解压后多出不明文件 {rel}，已自动删除。请稍后重新下载。')
            st = path.stat()
            files[rel] = [st.st_size, st.st_mtime_ns, hashes[rel]]
    if len(files) != len(hashes):
        raise Failed('mismatch', '安装包解压后缺少文件，已自动删除。请稍后重新下载。')
    write_json(folder / RECORD, dict(plan=plan_hash(part), files=files))


# ---------- check ----------

EDGE_LAUNCH = re.compile(r'Failed to launch the browser process|spawn \S*msedge\.exe\S* (?:ENOENT|EACCES|EPERM|UNKNOWN)', re.I)
EDGE_FAILED = '.edge-failed'   # 渲染时 Edge 起不来，记一笔：之后 check 说要下备用浏览器，prepare 不带 --only 也会下


def edge_usable(env=None):
    return edge() if edge() and not (store(env) / EDGE_FAILED).exists() else None


def browser_choice(m, env=None):
    """先用下好的备用浏览器（核对过的），没有就用系统自带的 Edge（之前起不来过的不算）。回 (名字, 路径) 或 (None, None)。"""
    if verify(m['browser'], env)[0] == 'ok':
        return 'chrome', installed(m['browser'], env) / m['browser']['exe']
    e = edge_usable(env)
    return ('edge', e) if e else (None, None)


def part_mb(part):
    if 'packages' in part:
        return sum(p['size'] for p in part['packages']) / 2 ** 20
    return part['size'] / 2 ** 20


def cmd_check(args):
    m = manifest()
    missing, says = [], []
    states = {k: verify(m[k]) for k in ('hyperframes', 'sculta')}
    for k, (state, why) in states.items():
        if state != 'ok':
            missing.append(dict(what=k, mb=round(part_mb(m[k]), 1), why=why, broken=state == 'mismatch'))
    name, path = browser_choice(m)
    if not name:
        missing.append(dict(what='browser', mb=round(part_mb(m['browser']), 1), why='电脑上没找到 Edge 浏览器' if not edge() else 'Edge 浏览器无法启动',
                            broken=False))
    ffmpeg, _ = ffmpeg_pair()
    encoder = probe_encoder(ffmpeg) if ffmpeg else None
    mb = round(sum(x['mb'] for x in missing), 1)
    code = OK
    if not electron():
        code, says = RENDER_FAILED, ['软件缺少必要组件，请重新安装小薇。']
    elif not ffmpeg:
        code, says = NO_ENCODER, ['还没安装视频处理工具 ffmpeg，请先在设置里安装后再做动画。']
    elif not encoder:
        code, says = NO_ENCODER, ['这台电脑的显卡无法开启视频编码，暂时做不了动画。为防止电脑卡死，软件不会改用处理器编码，建议更新显卡驱动后再试。']
    elif [x for x in missing if x['what'] != 'sculta']:
        code = NOT_READY
        says = [f'第一次做动画要先下载动画工具（约 {max(1, round(mb))} 兆），大约需要 {max(1, round(mb / 60))} 分钟。']
    elif missing:
        # 只缺 Sculta（只有 3D 建模用）：照样能渲，missing 里列着；插件的 anim prepare 照 missing 去补，建模时缺了会说
        says = ['可以做动画了。3D 建模组件还没下载，要建 3D 模型时再下载（约 1 兆）。']
    if any(x['broken'] for x in missing):
        says.append('之前下载的动画工具文件有变动，需要重新下载。')
    say_json(ready=code == OK, missing=missing, download_mb=mb, minutes=max(1, round(mb / 60)) if mb else 0, browser=name,
             encoder=encoder, sculta=states['sculta'][0], say=''.join(says) or '可以做动画了。')
    return code


# ---------- prepare ----------

class Failed(Exception):
    def __init__(self, code, why):
        super().__init__(why)
        self.code, self.why = code, why


class Downloader:
    def __init__(self, env=None):
        self.root = store(env)
        self.stop = threading.Event()
        self.permission = None
        self.received = 0
        self.total = 0
        self.what = ''
        self.last = 0.0
        self.lock = threading.Lock()

    def progress(self, force=False):
        now = time.monotonic()
        if force or now - self.last >= 0.25:
            self.last = now
            say_json(stage='download', what=self.what, received=self.received, total=self.total)

    def count(self, n):
        with self.lock:
            self.received += n
            self.progress()

    def fetch(self, urls, size, digest, dest):
        """下到 dest 旁边的 .part，边下边算 sha256；大小和 sha256 都对才改名成 dest。
        断流、超时、长度不够是网络问题：同一个地址再试，试三次不行换下一个地址。给的东西超过清单大小，或长度够了 sha256 不对，是地址给错了东西：
        这个地址不再试，直接换下一个。不管哪种，没下好的 .part 都删掉。多个包同时下，进度按各自下到的字节加减。"""
        part = dest.with_name(f'{dest.name}.{os.getpid()}-{threading.get_ident()}.part')
        wrong = False   # 有地址给过不对的东西
        for url in urls:
            for attempt in range(3):
                if attempt:
                    self.stop.wait(attempt)   # 断了先等一两秒再试
                if self.stop.is_set():
                    raise Failed('cancelled', '已取消下载。')
                got, ok = 0, False
                try:
                    h = hashlib.sha256()
                    req = urllib.request.Request(url, headers={'User-Agent': UA})
                    with urllib.request.urlopen(req, timeout=30) as r, open(part, 'wb') as f:
                        length = r.headers.get('Content-Length')
                        wrong_size = bool(length and length.strip().isdigit() and int(length) != size)   # 对方说的大小就和清单不一样
                        while not wrong_size:
                            if self.stop.is_set():
                                raise Failed('cancelled', '已取消下载。')
                            chunk = r.read(1 << 16)
                            if not chunk:
                                break
                            if got + len(chunk) > size:
                                wrong_size = True   # 比清单说的大：不是要的那个文件，不再往下读
                                break
                            got += len(chunk)
                            f.write(chunk)
                            h.update(chunk)
                            self.count(len(chunk))
                    if wrong_size or (got == size and h.hexdigest() != digest):
                        wrong = True
                        break   # 这个地址给的东西不对，不再试它
                    if got < size:
                        continue   # 没下完就断了：网络问题，再试
                    os.replace(part, dest)
                    ok = True
                    return
                except Failed:
                    raise
                except urllib.error.HTTPError as error:
                    if 400 <= error.code < 500:
                        break   # 地址上没有这个文件：换下一个
                except OSError as error:
                    if getattr(error, 'errno', None) == 28 or getattr(error, 'winerror', None) in (112, 39):
                        raise Failed('disk', '硬盘空间不够，动画工具没下载完。请清理出一些空间后再试。')
                except (http.client.HTTPException, ValueError):
                    pass   # 断流（IncompleteRead）、对方回的不是正经 HTTP：网络问题，再试
                finally:
                    if not ok:
                        part.unlink(missing_ok=True)
                        self.count(-got)   # 收回这次算进进度的字节
        if wrong:
            raise Failed('mismatch', '下载的文件安全核对不通过，已自动删除。可能是网络异常或下载地址出错，请稍后再试。')
        raise Failed('download', '动画工具下载失败，可能是连不上网络。请检查网络连接后再试。')

    def check_cancel(self):
        if self.stop.is_set():
            raise Failed('cancelled', '已取消下载。')

    def place(self, key, staging, final):
        self.check_cancel()
        # 主进程同意后才动正式目录。即使两端消息交错，已经答应的取消也不会被越过。
        if self.permission is not None:
            self.permission.clear()
            say_json(stage='placing', what=key)
            if not self.permission.wait(30):
                raise Failed('cancelled', '已取消下载。')
            self.check_cancel()
        shutil.rmtree(final, ignore_errors=True)
        os.replace(staging, final)

    def npm_part(self, key, part):
        """一个 npm 包组成的东西：每个包下好核过，再一起解进临时文件夹，记下每个文件的 sha256，最后改名成正式文件夹。"""
        self.what = key
        cache = self.root / '.downloads'
        cache.mkdir(parents=True, exist_ok=True)
        def one(pkg):
            dest = cache / f'{pkg["sha256"]}.tgz'
            if dest.is_file() and dest.stat().st_size == pkg['size'] and sha256_file(dest) == pkg['sha256']:
                self.count(pkg['size'])
                return
            dest.unlink(missing_ok=True)
            self.fetch(pkg['urls'], pkg['size'], pkg['sha256'], dest)
        with ThreadPoolExecutor(6) as pool:   # 七十多个小包一个个下太慢；一个出错就停下别的
            futures = [pool.submit(one, pkg) for pkg in part['packages']]
            try:
                for f in futures:
                    f.result()
            except BaseException:
                self.stop.set()
                raise
        say_json(stage='verify', what=key)
        self.check_cancel()
        final = self.root / part['dir']
        staging = self.root / f'.staging-{part["dir"]}-{os.getpid()}'
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        try:
            hashes = {}
            for pkg in part['packages']:
                self.check_cancel()
                tgz = cache / f'{pkg["sha256"]}.tgz'
                if sha256_file(tgz) != pkg['sha256']:   # 下好到解开之间被换掉
                    tgz.unlink(missing_ok=True)
                    raise Failed('mismatch', '下载的文件安全核对不通过，已自动删除。请重新下载。')
                for rel, digest in extract_npm(tgz, staging / pkg['path'], self.check_cancel).items():
                    hashes[f'{pkg["path"]}/{rel}'] = digest
            record(staging, part, hashes)
            self.place(key, staging, final)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise

    def zip_part(self, key, part):
        self.what = key
        cache = self.root / '.downloads'
        cache.mkdir(parents=True, exist_ok=True)
        dest = cache / f'{part["sha256"]}.zip'
        if not (dest.is_file() and dest.stat().st_size == part['size'] and sha256_file(dest) == part['sha256']):
            dest.unlink(missing_ok=True)
            self.fetch(part['urls'], part['size'], part['sha256'], dest)
        else:
            self.received += part['size']
        say_json(stage='verify', what=key)
        self.check_cancel()
        final = self.root / part['dir']
        staging = self.root / f'.staging-{part["dir"]}-{os.getpid()}'
        shutil.rmtree(staging, ignore_errors=True)
        try:
            hashes = {}
            base = str(staging.resolve()) + os.sep
            with zipfile.ZipFile(dest) as zf:
                for info in zf.infolist():
                    self.check_cancel()
                    target = (staging / info.filename).resolve()
                    if not str(target).startswith(base):
                        raise Failed('mismatch', '下载的压缩包存在安全风险，已自动删除。请稍后重新下载。')
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    h = hashlib.sha256()
                    with zf.open(info) as src, open(target, 'wb') as out:
                        for chunk in iter(lambda: src.read(1 << 20), b''):
                            self.check_cancel()
                            h.update(chunk)
                            out.write(chunk)
                    if MAC and (info.external_attr >> 16) & 0o111:
                        target.chmod(0o755)
                    hashes[target.relative_to(staging.resolve()).as_posix()] = h.hexdigest()
            record(staging, part, hashes)
            self.place(key, staging, final)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        dest.unlink(missing_ok=True)   # 浏览器的压缩包 120 多兆，解开核过就不留


def extract_npm(tgz, dest, check_cancel=None):
    """npm 的 tgz 里每个文件都在 package/ 下面：去掉这一层解到 dest。只收普通文件和文件夹，不收链接，不许跑出 dest。
    回 {相对 dest 的路径: sha256}（边写边算）。"""
    dest.mkdir(parents=True, exist_ok=True)
    base = dest.resolve()
    hashes = {}
    with tarfile.open(tgz, 'r:gz') as tf:
        for member in tf.getmembers():
            if check_cancel:
                check_cancel()
            name = member.name.split('/', 1)[1] if '/' in member.name else ''
            if not name or not (member.isfile() or member.isdir()):
                continue
            target = (dest / name).resolve()
            if not str(target).startswith(str(base) + os.sep):
                raise Failed('mismatch', '下载的安装包存在安全风险，已自动删除。请稍后重新下载。')
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            data = tf.extractfile(member).read()
            target.write_bytes(data)
            if MAC and (member.mode & 0o111 or target.parent.name == 'bin'):   # 能执行的留着能执行
                target.chmod(0o755)
            hashes[target.relative_to(base).as_posix()] = hashlib.sha256(data).hexdigest()
    return hashes


def hold_store(root, stop):
    """同一时间只让一个 prepare 动下载目录（两个工程第一次渲染、界面和 AI 撞上时）。后来的等着，回锁住的文件；进程没了锁自动放开。"""
    root.mkdir(parents=True, exist_ok=True)
    f = open(root / '.prepare.lock', 'a+b')
    told = False
    while True:
        try:
            f.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if not told:
                say_json(stage='wait')   # 另一个下载在进行，等它完
                told = True
            if stop.wait(0.5):
                f.close()
                raise Failed('cancelled', '已取消下载。')


def cmd_prepare(args):
    m = manifest()
    want = [w.strip() for w in (args.only or 'hyperframes,sculta,browser').split(',') if w.strip()]
    if args.only is None and edge_usable():
        want.remove('browser')   # 有能用的 Edge 就不下浏览器（零下载）
    d = Downloader()

    def listen():
        for line in sys.stdin:
            if line.strip() == 'cancel':
                break
            if line.strip() == 'go' and d.permission is not None:
                d.permission.set()
        d.stop.set()   # 取消或主进程退出
        if d.permission is not None:
            d.permission.set()
    if not args.no_stdin:
        if args.confirm_place:
            d.permission = threading.Event()
        threading.Thread(target=listen, daemon=True).start()
    lock = None
    try:
        lock = hold_store(d.root, d.stop)
        todo = [k for k in want if k in ('hyperframes', 'sculta', 'browser') and verify(m[k])[0] != 'ok']   # 拿到锁再看：等的时候别人可能已经装好
        d.total = int(sum(part_mb(m[k]) * 2 ** 20 for k in todo))
        free = shutil.disk_usage(d.root).free
        if todo and free < d.total * 4 + 200 * 2 ** 20:
            say_json(stage='failed', code='disk', why=f'硬盘空间不够，动画工具需要约 {d.total * 4 / 2 ** 20:.0f} 兆空间。请清理后再试。')
            return 1
        d.progress(force=True)
        skipped = []
        for k in sorted(todo, key=lambda k: k == 'sculta'):   # Sculta 放最后：它只有 3D 建模用，下不来不拖累能渲画面的那几样
            try:
                (d.zip_part if k == 'browser' else d.npm_part)(k, m[k])
            except Failed as error:
                if k != 'sculta' or todo == ['sculta'] or error.code == 'cancelled':
                    raise
                skipped.append(dict(what=k, code=error.code, why=error.why))
        d.progress(force=True)
        if skipped:
            say_json(stage='done', skipped=skipped, why='动画工具装好了，可以做动画；3D 建模组件这次没下载成，要建 3D 模型时再试。')
            return 0
    except Failed as error:
        say_json(stage='failed', code=error.code, why=error.why)
        return 1
    except Exception as error:   # 不认识的错也要回一行 failed，插件和界面才知道怎么了
        say_json(stage='failed', code='unknown', why=f'动画工具安装失败，请重试：{error}')
        return 1
    finally:
        if lock:
            lock.close()
    say_json(stage='done')
    return 0


# ---------- render ----------

def node_env(extra=None):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('NODE_', 'NPM_'))}
    env['ELECTRON_RUN_AS_NODE'] = '1'
    env.update(extra or {})
    if MAC and extra and extra.get('TMP'):   # 苹果的程序只认 TMPDIR
        env['TMPDIR'] = short_tmp()
    return env


def short_tmp():
    """苹果：浏览器在临时文件夹里建一个套接字，整条路径不能超过 104 个字节，工程里的 .hf/tmp（常带中文、很深）放不下。用 /tmp 下很短的一个，退出时删。"""
    folder = Path('/tmp') / f'xw{os.getpid()}'
    if not folder.is_dir():
        import atexit
        folder.mkdir(mode=0o700)   # 只给浏览器放套接字，里面的东西不挪出去
        atexit.register(shutil.rmtree, folder, True)
    return str(folder)


def ready_or_say(m, key):
    state, why = verify(m[key])
    if state == 'mismatch':
        return MISMATCH, f'动画工具文件有变动（{why}），为安全起见已停止运行，请重新下载。'
    if state != 'ok':
        return (NO_SCULTA if key == 'sculta' else NOT_READY), ('建模工具还没准备好' if key == 'sculta' else '动画工具还没准备好') + '，请先下载。'
    return OK, ''


def kill_tree(pid):
    if pid and MAC:
        from core import onmac
        onmac.kill_tree(int(pid), wait=1.0)
        return
    if pid:
        run_quiet(['taskkill', '/PID', str(int(pid)), '/T', '/F'], 20)


def output_check(ffprobe, path):
    """成片是不是 h264 视频、是不是显卡编的（libx264 会在码流里留下 x264 的签名）。回一句问题或 None。"""
    code, out, _ = run_quiet([str(ffprobe), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name,pix_fmt,color_primaries',
                              '-of', 'json', str(path)], 60)
    try:
        s = json.loads(out)['streams'][0]
    except (ValueError, KeyError, IndexError):
        return '生成的视频文件无法读取，请重新渲染。', None
    with open(path, 'rb') as f:
        head = f.read(4 << 20)
    if b'x264 - core' in head:
        return '渲染时误用了处理器编码，为防电脑卡死已自动删除成片，请重试。', None
    if s.get('codec_name') != 'h264':
        return f'生成的视频格式不对（{s.get("codec_name")}），请重新渲染。', None
    return None, s


def alpha_check(ffprobe, path):
    """透明叠加层：是不是 ProRes、像素格式带不带透明那一层，再抽中间一帧看透明那一层是不是整屏不透明（那样放上去会把底下的实拍整个盖掉）。
    回 (一句问题或 None, 流信息)。抽帧读不出来不挡（像素格式已经核过）。"""
    code, out, _ = run_quiet([str(ffprobe), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name,pix_fmt,width,height:format=duration', '-of', 'json', str(path)], 60)
    try:
        got = json.loads(out)
        s = got['streams'][0]
    except (ValueError, KeyError, IndexError, TypeError):
        return '生成的视频文件无法读取，请重新渲染。', None
    if s.get('codec_name') != 'prores' or not re.match(r'(yuva|rgba|bgra|argb|abgr|gbrap)', str(s.get('pix_fmt') or '')):
        return f'透明叠加层没出成带透明的视频（{s.get("codec_name")}，{s.get("pix_fmt")}），请重新渲染。', None
    try:
        mid = max(0.0, float((got.get('format') or {}).get('duration') or 0) / 2)
    except (TypeError, ValueError):
        mid = 0.0
    ffmpeg = Path(ffprobe).with_name(Path(ffprobe).name.replace('ffprobe', 'ffmpeg'))
    # signalstats 会把灰度转成视频亮度范围。直接核对原位深的透明通道，连差一档也保留。
    fmt = s['pix_fmt']
    depth = re.search(r'p(\d+)(?:le|be)$', fmt)
    bits = int(depth[1]) if depth else 16 if '64' in fmt else 8
    if bits not in (8, 9, 10, 12, 14, 16):
        return None, s
    full = ((1 << bits) - 1).to_bytes((bits + 7) // 8, 'big' if fmt.endswith('be') else 'little')
    code, plane, _ = run_quiet([str(ffmpeg), '-hide_banner', '-nostdin', '-ss', f'{mid:.3f}', '-i', str(path),
                                '-frames:v', '1', '-vf', 'alphaextract', '-f', 'rawvideo', 'pipe:1'], 60, binary=True)
    pixels = s.get('width', 0) * s.get('height', 0)
    if code == 0 and pixels and len(plane) == pixels * len(full) and plane == full * pixels:
        return '透明叠加层整屏都是不透明的（多半是哪一场铺了满屏的底色），放上去会把底下的实拍整个盖住。去掉那一场的底色再渲。', None
    return None, s


def tag_bt709(ffmpeg, path):
    """没标色彩空间的补上 bt709（只改码流里的标记，不重新编码）。"""
    tmp = path.with_name(path.stem + '.bt709' + path.suffix)
    code, _, _ = run_quiet([str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y', '-i', str(path), '-c', 'copy',
                            '-bsf:v', 'h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1',
                            '-movflags', '+faststart', str(tmp)], 120)
    if code == 0 and tmp.is_file():
        os.replace(tmp, path)
    else:
        tmp.unlink(missing_ok=True)


PROBE = ROOT / 'shell' / 'anim_probe.cjs'
PROBE_TIMEOUT = 60


def cmd_probe(args):
    """把装配好的动画页面在渲染用的浏览器里真加载一遍（anim check 用）：stdout 一行 JSON {loaded, registered, errors, fatal}。
    动画工具还没下、浏览器起不来时回 {skipped: 原因}，退出码照 check 那套；能查就回 0（有没有错看 JSON）。"""
    project = Path(args.project).resolve()
    index = project / 'index.html'
    if not index.is_file():
        say_json(skipped='动画工程缺少主文件')
        return BAD_ARGS
    m = manifest()
    code, why = ready_or_say(m, 'hyperframes')
    if code:
        say_json(skipped=why)
        return code
    node = electron()
    _, browser = browser_choice(m)
    pptr = installed(m['hyperframes']) / 'node_modules' / 'puppeteer-core'
    if not node or not browser or not pptr.is_dir():
        say_json(skipped='这台电脑上起不来查页面用的浏览器')
        return NO_BROWSER
    (project / '.hf').mkdir(exist_ok=True)
    out = project / '.hf' / f'probe-{os.getpid()}.json'
    scratch = project / '.hf' / 'tmp' / str(os.getpid())   # 查页面的临时浏览器配置也放这次自己的临时目录：超时被停时它来不及删，这里 finally 删
    scratch.mkdir(parents=True, exist_ok=True)
    child = None
    try:
        child = job().add(subprocess.Popen([str(node), '--require', str(OFFLINE), str(PROBE), str(index), str(browser), str(pptr), str(out)],
                                           cwd=str(project), env=node_env({'TEMP': str(scratch), 'TMP': str(scratch)}), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, creationflags=HIDE))
        try:
            child.wait(PROBE_TIMEOUT)
        except subprocess.TimeoutExpired:
            kill_tree(child.pid)
            say_json(loaded=False, walked=False, registered=[], errors=[], fatal=f'页面 {PROBE_TIMEOUT} 秒还没加载完')
            return OK
        try:
            got = json.loads(out.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            got = dict(loaded=False, registered=[], errors=[], fatal='查页面的程序没交回结果')
        say_json(**{k: got.get(k) for k in ('loaded', 'walked', 'settled', 'registered', 'errors', 'fatal')})
        return OK
    except OSError as error:
        say_json(skipped=f'查页面的程序起不来（{error.__class__.__name__}）')
        return RENDER_FAILED
    finally:
        if child and child.poll() is None:
            kill_tree(child.pid)
        out.unlink(missing_ok=True)
        wipe(scratch)


def cmd_concat(args):
    """按顺序接起几段同样规格的片段（插件分场渲的那几段）：concat 只复制码流，不重新编码，几秒就好。成了回 0；不成打一句原因、回 RENDER_FAILED。"""
    out, parts = Path(args.output).resolve(), [Path(p).resolve() for p in args.parts]
    missing = [p.name for p in parts if not p.is_file()]
    if missing:
        print('要接的片段不在：' + '、'.join(missing[:3]))
        return BAD_ARGS
    ffmpeg, ffprobe = ffmpeg_pair()
    if not ffmpeg:
        print('还没安装视频处理工具 ffmpeg，请先在设置里安装后再做动画。')
        return NO_ENCODER
    looks = [stream_look(ffprobe, p) for p in parts]
    if None in looks or len(set(looks)) > 1:   # 只复制码流接，几段的编码参数（含 SPS/PPS）得一模一样，不然后面几段解出来花屏
        print('要接的几段编码参数对不上（多半是换了电脑、换了显卡编码或升级过渲染工具），没接')
        return MISMATCH
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.stem + '.part' + out.suffix)
    listing = out.with_name(out.stem + '.接.txt')
    listing.write_text(''.join("file '" + str(p).replace("'", "'\\''") + "'\n" for p in parts), encoding='utf-8')
    try:
        code, _, err = run_quiet([str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(listing),
                                  '-c', 'copy', '-an', '-movflags', '+faststart', str(tmp)], 300)
        if code != 0 or not tmp.is_file():
            tmp.unlink(missing_ok=True)
            print('接片段没成：' + (err or '').strip()[-300:])
            return RENDER_FAILED
        problem, _ = (alpha_check if out.suffix.lower() == '.mov' else output_check)(ffprobe, tmp)   # .mov 是透明叠加层（ProRes）
        if problem:
            tmp.unlink(missing_ok=True)
            print(problem)
            return RENDER_FAILED
        os.replace(tmp, out)
        return OK
    finally:
        listing.unlink(missing_ok=True)


def stream_look(ffprobe, path):
    """一段视频的编码参数：编码、档次、级别、像素格式、画幅、帧率、时间基，加码流头（SPS/PPS）的哈希。读不了回 None。"""
    code, out, _ = run_quiet([str(ffprobe), '-v', 'error', '-select_streams', 'v:0', '-show_data_hash', 'sha256', '-show_entries',
                              'stream=codec_name,profile,level,pix_fmt,width,height,r_frame_rate,time_base,extradata_hash', '-of', 'json', str(path)], 60)
    try:
        s = json.loads(out)['streams'][0]
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    return json.dumps(s, sort_keys=True) if code == 0 else None


def video_frames(ffprobe, path):
    """[(第几帧是不是关键帧)]：按包读（只复制码流出来的片段，包就是帧）。读不了回 None。"""
    code, out, _ = run_quiet([str(ffprobe), '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'packet=flags', '-of', 'csv=p=0', str(path)], 120)
    if code != 0:
        return None
    return [line.strip().startswith('K') for line in out.splitlines() if line.strip()]


def cmd_split(args):
    """把整段在给的那几帧切开（插件第一次整页渲，渲完按段存进缓存）。只复制码流，不重新编码；
    切点那几帧得是关键帧（render --keyframes-at 让编码器放的），每段帧数、开头是不是关键帧都核过才出，对不上一段都不出、回 RENDER_FAILED。"""
    src, outs, cuts = Path(args.source).resolve(), [Path(p).resolve() for p in args.outputs], args.at
    if len(outs) != len(cuts) + 1:
        print(f'切 {len(cuts)} 刀要给 {len(cuts) + 1} 个输出文件')
        return BAD_ARGS
    if not src.is_file():
        print('要切的视频不在')
        return BAD_ARGS
    ffmpeg, ffprobe = ffmpeg_pair()
    if not ffmpeg:
        print('还没安装视频处理工具 ffmpeg，请先在设置里安装后再做动画。')
        return NO_ENCODER
    flags = video_frames(ffprobe, src)
    if not flags or cuts[-1] >= len(flags):
        print('整段的帧数比要切的位置还少，没切')
        return RENDER_FAILED
    bad = [k for k in [0] + cuts if not flags[k]]
    if bad:
        print(f'第 {"、".join(map(str, bad))} 帧不是关键帧，只复制码流切不开，没切')
        return RENDER_FAILED
    want = [b - a for a, b in zip([0] + cuts, cuts + [len(flags)])]
    fmt = 'mov' if src.suffix.lower() == '.mov' else 'mp4'   # 透明叠加层是 .mov（ProRes），切出来的段也放 .mov
    work = src.with_name(src.stem + '.切')
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    try:
        code, _, err = run_quiet([str(ffmpeg), '-hide_banner', '-loglevel', 'error', '-y', '-i', str(src), '-map', '0:v:0', '-an', '-c', 'copy',
                                  '-f', 'segment', '-segment_frames', ','.join(map(str, cuts)), '-reset_timestamps', '1',
                                  '-avoid_negative_ts', 'disabled',   # 不写的话，有 B 帧时头一段整个往后推几帧才开始放
                                  '-segment_format', fmt, '-segment_format_options', 'movflags=+faststart', '%03d' + src.suffix.lower()], 300, cwd=str(work))   # 输出名只写相对的：路径里有 % 时 ffmpeg 会当成编号模板
        got = sorted(work.glob('*' + src.suffix.lower()))
        if code != 0 or len(got) != len(outs):
            print('切片段没成：' + ((err or '').strip()[-300:] or f'切出 {len(got)} 段，要 {len(outs)} 段'))
            return RENDER_FAILED
        for i, (p, n) in enumerate(zip(got, want)):
            f = video_frames(ffprobe, p)
            if not f or len(f) != n or not f[0]:
                print(f'切出来的第 {i + 1} 段不对（{len(f or [])} 帧，要 {n} 帧），没存')
                return RENDER_FAILED
        for p, out in zip(got, outs):
            out.parent.mkdir(parents=True, exist_ok=True)
            os.replace(p, out)
        return OK
    finally:
        shutil.rmtree(work, ignore_errors=True)


WEB_REF = re.compile(r'''(?:\b(?:src|href|poster|data|srcset)\s*=\s*["']?\s*|@import\s+(?:url\()?\s*["']?|url\(\s*["']?)(?:https?:)?//''', re.I)


def web_refs(project):
    """工程里的网页和样式表有没有引用网上的东西（脚本、字体、图片、样式）：有就回那几个文件名。
    渲染要离线：HyperFrames 自己那个「限制网络」开关只挡内网地址、不挡外网，浏览器也不认 HTTP_PROXY，所以在渲之前查掉，不起浏览器。
    只查 .html、.htm、.css（.js 里的网址多是注释和说明，不当成引用）。"""
    found = []
    for path in sorted(project.rglob('*')):
        if path.suffix.lower() in ('.html', '.htm', '.css') and '.hf' not in path.relative_to(project).parts and path.is_file():
            try:
                text = path.read_text(encoding='utf-8', errors='replace')
            except OSError:
                continue
            if WEB_REF.search(text):
                found.append(path.relative_to(project).as_posix())
    return found


def sidecars(out):
    out = Path(out)
    return {k: out.with_name(out.name + suffix) for k, suffix in
            (('progress', '.progress.json'), ('result', '.result.json'), ('pid', '.pid'), ('cancel', '.cancel'), ('log', '.log'))}


def follow(child, side, log):
    """跟着一次渲染：读进度写 progress.json；被叫停、卡住、要退回处理器编码时按进程号停掉它（连浏览器）。回 (状态, 最后几行输出)。"""
    state = dict(last=time.monotonic(), cancelled=False, stalled=False, cpu=False, flaky=False, page_error='', page_error_at=0.0, captured=False, script=False,
                 begun=time.monotonic(), nofirst=False, browser=[], busy=False, step='', gpu=False, lost='')

    def watch():
        while child.poll() is None:
            if side['cancel'].exists():
                state['cancelled'] = True
                kill_tree(child.pid)
                return
            if time.monotonic() - state['last'] > STALL:
                state['stalled'] = True
                kill_tree(child.pid)
                return
            quiet = time.monotonic() - state['last']
            if state['page_error'] and not state['captured'] and time.monotonic() - state['page_error_at'] > PAGE_ERROR_GRACE and quiet > PAGE_ERROR_GRACE:
                state['script'] = True   # 页面脚本出错以后一帧都没截：多半是这一场的脚本坏了，不等十五分钟卡死再报
                kill_tree(child.pid)
                return
            if GPU_CHECK in state['step'] and quiet > GPU_WAIT:
                state['gpu'] = True
                kill_tree(child.pid)
                return
            if not state['captured'] and time.monotonic() - state['begun'] > FIRST_FRAME:
                state['nofirst'] = True
                kill_tree(child.pid)
                return
            time.sleep(0.5)
    threading.Thread(target=watch, daemon=True).start()
    tail = []
    for raw in child.stdout:
        line = raw.decode('utf-8', 'replace').rstrip()
        log.write(line + '\n' if line.startswith('@hf-') else f'[{time.monotonic() - state["begun"]:6.1f}s] {line}\n')   # 带上开渲后的秒数，看准备时间花在哪
        state['last'] = time.monotonic()
        tail = (tail + [line])[-40:]
        if not line.startswith('@hf-'):
            state['step'] = line
        if line.startswith('@hf-progress '):
            try:
                p = json.loads(line[len('@hf-progress '):])
                stage = {'capture': 'capture', 'encode': 'encode', 'assemble': 'encode'}.get(p.get('code'), 'setup')
                if stage != 'setup' and (p.get('done') or p.get('pct')):
                    state['captured'] = True
                note(side['progress'], dict(stage=stage, pct=min(99, int(p.get('pct') or 0)), done=p.get('done') or 0,
                                                  total=p.get('total') or 0, say={'capture': '正在生成画面', 'encode': '正在合成视频'}.get(stage, '正在准备渲染')))
            except (ValueError, TypeError, AttributeError):
                pass
        if LOST_MODEL in line and not state['lost']:
            state['lost'] = line.split(LOST_MODEL, 1)[1].strip()[:300]
            kill_tree(child.pid)
        if BUSY.search(line):
            state['busy'] = True
        if line.startswith('[Browser:'):
            state['browser'] = (state['browser'] + [line[:300]])[-3:]
        if PAGE_ERROR in line and not state['page_error']:
            state['page_error'], state['page_error_at'] = line.split(PAGE_ERROR, 1)[1].strip()[:300], time.monotonic()
        if FLAKY in line:   # 逐行记下：它停下后别的进程还会打很多行，只看最后几行会漏
            state['flaky'] = True
        if re.search(r'encoding with libx26[45]', line) and not state['cpu']:
            state['cpu'] = True
            kill_tree(child.pid)
    child.wait()
    if side['cancel'].exists():   # 它自己退出的同时用户点了停：照用户叫停算，不重来
        state['cancelled'] = True
    return state, tail


SIZE_SAY = '当前画面尺寸无法开启显卡编码，未生成视频。为防止电脑卡死，软件不会改用处理器编码，请换一个常见尺寸（如 1920×1080）再试。'


def workers_for(project, args):
    """这一次开几个浏览器抓帧：不让 HyperFrames 自己测速定（测速要多起几个浏览器，会互相占文件、卡在准备 25%；也多花一次起浏览器的时间）。
    并发对比（每段单独一页、逐帧截图）：50 到 240 帧的段开两个最快，三段合计草稿 53 秒、全规格 66 秒（一个 65、102 秒，四个 65、80 秒），
    一个浏览器时帧和帧之间还偶尔卡几秒；四个浏览器多起的那两个抵不过省下的抓帧。一秒左右的极短一段只开一个；很长的整段按核数多开，最多 6 个。"""
    try:
        total = float(re.search(rb'data-duration="([\d.]+)"', (project / (args.composition or 'index.html')).read_bytes())[1])
    except (OSError, TypeError, ValueError):
        total = 10.0
    start = args.start if args.start is not None else 0.0
    end = args.end if args.end is not None else total
    frames = max(0.0, end - start) * float(Fraction(str(args.fps or 30)))
    most = max(1, min(6, (os.cpu_count() or 4) // 4))
    return 1 if frames <= ONE_BROWSER else min(2, most) if frames <= TWO_BROWSERS else most


def plain_page(project, args):
    """这一页只有字和图形：没提画布、没提 WebGL（三维和线条动画要显卡），也没有模糊这类用显卡才快的滤镜。
    手写场在脚本里现建画布的、外面引样式的也不算。读不出当不是。"""
    try:
        page = (project / (args.composition or 'index.html')).read_bytes()
    except OSError:
        return False
    return not re.search(rb'canvas|blur|webgl|ViolaLottie|rel=["\']?stylesheet', page, re.I)


def wipe(folder, tries=3):
    """删一个文件夹，被占着就等一下再删，几次不成就留着（下次开渲前 sweep_stale 再收）。"""
    for i in range(tries):
        shutil.rmtree(folder, ignore_errors=True)
        if not Path(folder).exists():
            return True
        time.sleep(0.5 * (i + 1))
    return False


def pid_alive(pid):
    """这个进程号的进程还在不在。"""
    if os.name == 'nt':
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.GetLastError() == 5   # 没权限查也当它还在
        try:
            code = ctypes.c_ulong()
            return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def sweep_stale(hf):
    """.hf/tmp/ 下面还留着上一次渲染的临时目录（那次没退干净）：先按命令行停掉还用着这些目录的浏览器、Node，再删。没有残留就什么也不做（不多花时间）。
    目录名是开它的底座进程号；那个进程还在（同一个工程另一次渲染正在跑）就不动它。"""
    base = hf / 'tmp'
    owner = lambda p: p.name.split('-')[0]   # 目录名是「进程号」或「进程号-第几次重来」
    stale = [p for p in base.iterdir() if p.is_dir() and owner(p) != str(os.getpid()) and not (owner(p).isdigit() and pid_alive(int(owner(p))))] if base.is_dir() else []
    if not stale:
        return
    if os.name == 'nt':
        # 只认这几个残留目录，不碰还在渲的那次。目录从环境变量交过去、不写进命令行：写进去的话 PowerShell 自己的命令行也含这些路径，会先把自己停掉，后面的就漏了
        env = dict(os.environ, VIOLA_STALE_DIRS='|'.join(str(p) + os.sep for p in stale))
        run_quiet(['powershell', '-NoProfile', '-NonInteractive', '-Command',
                   "$d = $env:VIOLA_STALE_DIRS -split '\\|'; Get-CimInstance Win32_Process | Where-Object { $c = $_.CommandLine; $_.ProcessId -ne $PID -and $c -and "
                   "($d | Where-Object { $_ -and $c.IndexOf($_, [StringComparison]::OrdinalIgnoreCase) -ge 0 }) } | "
                   "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"], 30, env=env)
    elif MAC:
        for line in run_quiet(['/bin/ps', '-axww', '-o', 'pid=,command='], 20)[1].splitlines():
            pid, _, said = line.strip().partition(' ')
            if pid.isdigit() and int(pid) != os.getpid() and any(str(p) + os.sep in said for p in stale):
                kill_tree(int(pid))
    for p in stale:
        wipe(p)


def clean_leftovers(out, since):
    """渲失败、被停下以后清掉 HyperFrames 留下的东西：成片旁边的半截文件和事务文件夹（临时浏览器配置在这次渲染自己的临时目录里，渲完 wipe 整个删）。
    卡死以后 HyperFrames 自己清临时浏览器配置时文件被占（EBUSY），整次判失败、留一堆东西；这里在进程都停了以后再清一遍，清不掉不报错。"""
    out = Path(out)
    part = out.with_name(out.stem + '.part' + out.suffix)
    for p in [part] + list(out.parent.glob(f'.{part.stem}.hf-transaction-*')) + list(out.parent.glob(f'{part.name}.hf-transaction-*')):
        try:
            shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
        except OSError:
            pass
    # 它的临时浏览器配置建在这次渲染自己的临时目录（.hf/tmp/<进程号>）里，渲完整个删掉；系统临时目录里的不碰（那是别的程序的）


def cmd_render(args):
    project, out = Path(args.project).resolve(), Path(args.output).resolve()
    side = sidecars(out)
    if args.detach:
        return detach(args, side)
    started, began = time.monotonic(), time.time()

    def finish(code, why='', encoder=None, frames=None):   # keyframes：这次按要求在切点放了 IDR（插件据此决定能不能 split）；frames：成片几帧
        why = mac_words(why)
        write_json(side['result'], dict(ok=code == OK, code=code, out=str(out) if code == OK else None,
                                        seconds=round(time.monotonic() - started, 1), encoder=encoder, why=why, frames=frames,
                                        keyframes=bool(code == OK and args.keyframes_at and (encoder == 'nvenc' or args.alpha))))   # ProRes 每帧都是关键帧
        if code != OK:
            note(side['progress'], dict(stage='failed', pct=0, done=0, total=0, say=why))
            print(why)
            clean_leftovers(out, began)
        side['pid'].unlink(missing_ok=True)
        side['cancel'].unlink(missing_ok=True)
        return code

    for p in (side['result'], side['cancel']):
        p.unlink(missing_ok=True)
    if not (project / 'index.html').is_file():
        return finish(BAD_ARGS, f'动画工程「{project.name}」缺少主文件，无法渲染，请重新生成后再试。')
    if args.quality not in QUALITY:
        return finish(BAD_ARGS, f'--quality 只能是 {"、".join(QUALITY)}')
    page = args.composition or 'index.html'
    if args.composition and (not re.fullmatch(r'[^/\\:]+\.html', args.composition) or not (project / args.composition).is_file()):
        return finish(BAD_ARGS, '--composition 要写工程文件夹里一页 .html 的文件名')
    if args.start is not None and (args.start < 0 or args.end is not None and args.end <= args.start):
        return finish(BAD_ARGS, '--start、--end 要写成片里的秒数，--end 比 --start 大')
    marks, tick = [], time.monotonic()

    def mark(what):   # 开渲前每一步花了几秒，写进日志第一行
        nonlocal tick
        now = time.monotonic()
        marks.append(f'{what} {now - tick:.1f} 秒')
        tick = now
    online = web_refs(project)
    mark('查外链')
    if online:
        return finish(WEB_REFS, '动画里用到了网上的文件（' + '、'.join(online[:5]) + '），渲染时不联网，无法渲染。请把这些文件放进动画工程里再试。')
    out.parent.mkdir(parents=True, exist_ok=True)
    write_json(side['pid'], dict(engine=os.getpid(), child=None))
    note(side['progress'], dict(stage='setup', pct=0, done=0, total=0, say='正在准备渲染'))
    m = manifest()
    code, why = ready_or_say(m, 'hyperframes')
    mark('核对组件')
    if code:
        return finish(code, why)
    node = electron()
    if not node:
        return finish(RENDER_FAILED, '软件缺少必要组件，请重新安装小薇。')
    ffmpeg, ffprobe = ffmpeg_pair()
    if not ffmpeg:
        return finish(NO_ENCODER, '还没安装视频处理工具 ffmpeg，请先在设置里安装后再做动画。')
    size = re.search(rb'data-width="(\d+)"[^>]*data-height="(\d+)"', (project / page).read_bytes())
    size = (int(size[1]), int(size[2])) if size else (1920, 1080)
    if args.alpha:   # 透明叠加层用处理器编 ProRes 4444，不靠显卡编码：不探显卡编码，显卡打不开这个尺寸、或没有显卡编码也照渲
        encoder = 'prores'
    else:
        encoder = probe_encoder(ffmpeg, *size)
        mark('探显卡编码')
    if not encoder and size != (1920, 1080) and probe_encoder(ffmpeg, 1920, 1080):   # 常见尺寸打得开：是画面尺寸的问题，不是显卡驱动
        return finish(NO_ENCODER, SIZE_SAY)
    if not encoder:
        return finish(NO_ENCODER, '这台电脑的显卡无法开启视频编码，暂时做不了动画。为防止电脑卡死，软件不会改用处理器编码，建议更新显卡驱动后再试。')
    bname, browser = browser_choice(m)
    if not browser:
        return finish(NO_BROWSER, '这台电脑上没有 Edge 浏览器，请先下载渲染用浏览器（约 123 兆）。')
    hf = project / '.hf'
    for sub in ('cache', 'config', 'fonts', 'extract', 'lock'):
        (hf / sub).mkdir(parents=True, exist_ok=True)
    sweep_stale(hf)   # 上一次没退干净的浏览器、临时浏览器配置：先收掉，不然这次起浏览器会被它占着（EBUSY）
    scratch = hf / 'tmp' / str(os.getpid())   # 这次渲染自己的临时目录：HyperFrames 的浏览器配置文件夹都建在这，和别的渲染、别的任务分开
    scratch.mkdir(parents=True, exist_ok=True)
    tmp_out = out.with_name(out.stem + '.part' + out.suffix)
    tmp_out.unlink(missing_ok=True)
    entry = installed(m['hyperframes']) / m['hyperframes']['entry']
    # 先加载 anim_offline.cjs：Node 只许连本机、浏览器挂一个连不上的代理。不然 HyperFrames 会去 Google Fonts 取电脑上没有的字体
    argv = [str(node), '--require', str(OFFLINE), str(entry), 'render', str(project), '--output', str(tmp_out), '--gpu', '--quality', args.quality]
    if plain_page(project, args):   # 字卡、图表这类页面：处理器画得更快、画面一样，也省掉另起浏览器查显卡那一步
        argv += ['--no-browser-gpu']
    if args.alpha:   # 透明叠加层：HyperFrames 出 ProRes 4444（带透明的 .mov），页面底色由它抹成透明。显卡编不出透明，这一处用处理器编（只给透明叠加层）
        argv += ['--format', 'mov']
    if args.composition:   # 只渲这一页（插件分场渲时给每一段单独装的一页，从 0 秒起；不用 --start/--end，那样 HyperFrames 不边抓边编）
        argv += ['--composition', args.composition]
    if args.fps:
        argv += ['--fps', str(args.fps)]
    argv += ['--workers', str(args.workers or workers_for(project, args))]   # 不让 HyperFrames 自己测速定并发：测速要多起几个浏览器，会互相占文件卡在准备 25%
    if args.start is not None:   # 只渲成片里的一段（插件按场分段渲、改了哪场只重渲哪场）；出来的片段从 0 秒起
        argv += ['--start', f'{args.start:.6f}']
    if args.end is not None:
        argv += ['--end', f'{args.end:.6f}']
    env = node_env({'HYPERFRAMES_BROWSER_PATH': str(browser), 'HYPERFRAMES_FFMPEG_PATH': str(ffmpeg), 'HYPERFRAMES_FFPROBE_PATH': str(ffprobe),
                    'HYPERFRAMES_NO_TELEMETRY': '1', 'HYPERFRAMES_NO_UPDATE_CHECK': '1', 'HYPERFRAMES_SKIP_SKILLS': '1',
                    'HYPERFRAMES_CACHE_DIR': str(hf / 'cache'), 'HYPERFRAMES_CONFIG_DIR': str(hf / 'config'),
                    'HYPERFRAMES_FONT_CACHE_DIR': str(hf / 'fonts'), 'HYPERFRAMES_EXTRACT_CACHE_DIR': str(hf / 'extract'),
                    'HYPERFRAMES_RENDER_LOCK_DIR': str(hf / 'lock'), 'PRODUCER_RESTRICT_PAGE_NETWORK': '1', 'DO_NOT_TRACK': '1',
                    # 不用快速抓帧（drawElement），一律逐帧截图：同一页它比截图慢三到四成，开头还会卡几秒到几十秒
                    'PRODUCER_EXPERIMENTAL_FAST_CAPTURE': 'false',
                    'TEMP': str(scratch), 'TMP': str(scratch),
                    # 插件第一次整页渲、渲完要按段切开存时，在每段开头那一帧强制关键帧（anim_offline.cjs 给 HyperFrames 的显卡编码加参数）。
                    # 给的是半帧之前的时刻：ffmpeg 取第一个不早于它的帧，正好是那一帧，不会因为小数误差落到下一帧
                    # 只在 N 卡上放：-forced-idr 能保证切点是 IDR；英特尔、AMD 的强制关键帧可能是后面的帧还往前引用的 I 帧，只复制码流切开会花屏
                    'VIOLA_ANIM_KEYFRAMES': ','.join(f'{(k - 0.5) / float(Fraction(str(args.fps or 30))):.6f}' for k in (args.keyframes_at or []) if encoder == 'nvenc')})
    mark('挑浏览器和收拾临时目录')
    log = open(side['log'], 'w', encoding='utf-8', errors='replace', buffering=1)   # 一行一写：插件从这份日志读进度
    log.write('[anim_engine] 开渲前：' + '，'.join(marks) + '\n')
    # HyperFrames 开渲前自己再探一次显卡编码，只等 2 秒；显卡同时在起 WebGL 时偶尔超时，它就要退回处理器编码。
    # 这时停掉它重来（新进程重新探），最多再试 CPU_RETRIES 次；一直不行才报失败，从不让它用处理器编
    # 渲染进程放进作业对象：本进程被强杀时 Node、浏览器、ffmpeg 由系统一起停；本进程自己出了意外，finally 里按进程号停。
    child = None
    try:
        cpu_tries = flaky_tries = busy_tries = gpu_tries = 0
        while True:
            try:
                child = job().add(subprocess.Popen(argv, cwd=str(project), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                   stderr=subprocess.STDOUT, creationflags=HIDE))
            except OSError as error:
                return finish(RENDER_FAILED, f'渲染程序无法启动，请重试：{error}')
            write_json(side['pid'], dict(engine=os.getpid(), child=child.pid))
            state, tail = follow(child, side, log)
            busy_left = state['busy'] and busy_tries < BUSY_RETRIES
            if state['cancelled'] or state['stalled'] or state['script'] or state['lost'] or (state['nofirst'] and not busy_left):   # 一帧没截却是浏览器配置被占：走下面被占重来
                break
            if state['gpu']:
                if gpu_tries >= GPU_RETRIES:
                    break
                gpu_tries += 1
                tmp_out.unlink(missing_ok=True)
                wipe(scratch)
                scratch = hf / 'tmp' / f'{os.getpid()}-g{gpu_tries}'   # 停掉的那个浏览器可能还占着旧的临时目录
                scratch.mkdir(parents=True, exist_ok=True)
                env['TEMP'] = env['TMP'] = str(scratch)
                argv = argv + ['--no-browser-gpu']   # 重来这次不再查，页面用处理器画：慢一点，但不会又停在同一步
                log.write(f'[anim_engine] 查浏览器显卡 {GPU_WAIT} 秒没有回音，停掉，不用显卡重来\n')
                continue
            if state['cpu']:
                if cpu_tries >= CPU_RETRIES:
                    break
                cpu_tries += 1
                tmp_out.unlink(missing_ok=True)
                log.write(f'[anim_engine] 第 {cpu_tries} 次：HyperFrames 没探到显卡编码，停掉重来\n')
                continue
            # HyperFrames 偶尔自己报 render_cancelled_parent_exited 停下（用户没叫停，重渲就好）：自动重来一次
            if flaky_tries < FLAKY_RETRIES and state['flaky']:
                flaky_tries += 1
                tmp_out.unlink(missing_ok=True)   # 合成到一半停下会留半截文件，删掉重来
                log.write(f'[anim_engine] HyperFrames 报 {FLAKY}，不是用户叫停的，重来\n')
                continue
            # 文件被占（EBUSY、浏览器配置「已经在用」）：收干净这次起的浏览器和临时文件，只开一个浏览器再来一次
            if busy_tries < BUSY_RETRIES and state['busy'] and (child.returncode != 0 or not tmp_out.is_file()):
                busy_tries += 1
                kill_tree(child.pid)
                tmp_out.unlink(missing_ok=True)
                wipe(scratch)
                scratch = hf / 'tmp' / f'{os.getpid()}-{busy_tries}'   # 换一个新的临时目录：旧的可能还被杀毒之类占着删不掉
                scratch.mkdir(parents=True, exist_ok=True)
                env['TEMP'] = env['TMP'] = str(scratch)
                state['nofirst'] = False
                argv[argv.index('--workers') + 1] = '1'
                log.write('[anim_engine] 临时文件被占，收干净以后只开一个浏览器重来\n')
                time.sleep(2)
                continue
            break
    except Exception as error:   # 跟进度时出了意外：停掉渲染，照实说
        if child:
            kill_tree(child.pid)
        tmp_out.unlink(missing_ok=True)
        log.write(f'[anim_engine] 意外：{error!r}\n')
        return finish(RENDER_FAILED, f'渲染失败，请重试：{error}')
    finally:
        log.close()
        if child and child.poll() is None:
            kill_tree(child.pid)
        wipe(scratch)   # 这次的临时浏览器配置：进程都停了再清，清不掉的下次开渲前 sweep_stale 收
        if scratch.name != str(os.getpid()):
            wipe(hf / 'tmp' / str(os.getpid()))
    if state['cancelled']:
        tmp_out.unlink(missing_ok=True)
        return finish(CANCELLED, '已停止渲染。')
    if state['cpu']:
        tmp_out.unlink(missing_ok=True)
        return finish(NO_ENCODER, SIZE_SAY)
    if state['gpu']:
        tmp_out.unlink(missing_ok=True)
        return finish(RENDER_FAILED, '渲染用的浏览器两次都没有回应，动画页面还没开始渲，和场景怎么写没有关系。过一两分钟再渲一次；还是这样就重启电脑再试。')
    if state['lost']:
        tmp_out.unlink(missing_ok=True)
        return finish(RENDER_FAILED, f'三维场里有东西没画出来，没有出片：{state["lost"]}。换一份完好的 glb，或者用建模软件把贴图打包进去重新导出，再加一次。')
    if state['script']:
        tmp_out.unlink(missing_ok=True)
        return finish(RENDER_FAILED, f'动画页面的脚本出错，渲染停在准备阶段、一帧都没画出来。浏览器报的是：{state["page_error"]}。'
                                     f'多半是哪一场的脚本写错了（比如用了 anime.js v3 的写法），照这句改那一场，改完先 anim check 再渲。')
    if state['nofirst']:
        tmp_out.unlink(missing_ok=True)
        heard = '；'.join(state['browser'])
        return finish(RENDER_FAILED, f'开渲 {FIRST_FRAME // 60} 分钟还一帧都没画出来，已经停下。' + (f'浏览器说过：{heard}。' if heard else '浏览器没报错，')
                      + '多半是哪一场的脚本卡住了（死循环、等不到的东西）。先 anim check 看看，再改最近动过的那一场。')
    if state['stalled']:
        tmp_out.unlink(missing_ok=True)
        return finish(RENDER_FAILED, f'渲染超过 {STALL // 60} 分钟没有进展，已自动停止。动画里可能包含无法加载的在线图片或字体，请检查后再试。')
    if child.returncode != 0 or not tmp_out.is_file():
        tmp_out.unlink(missing_ok=True)
        hint = next((x for x in reversed(tail) if x.strip() and not x.startswith('@hf-')), '')
        if bname == 'edge' and EDGE_LAUNCH.search('\n'.join(tail)):   # 只认浏览器起不来的原话：记下以后就不再用 Edge、要下 123 兆
            try:
                (store() / EDGE_FAILED).write_text(time.strftime('%Y-%m-%d %H:%M:%S'), encoding='utf-8')
            except OSError:
                pass
            return finish(NO_BROWSER, '渲染用的 Edge 浏览器无法启动。请下载渲染用浏览器（约 123 兆）后再试。')
        if state['busy']:
            return finish(RENDER_FAILED, '渲染要用的临时文件一直被别的程序占着（多半是上一次没退干净的浏览器，或杀毒软件正在扫），收拾过、重试过还是不行。'
                                         '等一两分钟再 anim render；还不行就重启电脑再试。')
        if state['flaky']:   # 重来过还是这样：别把渲染程序的英文原话给用户
            return finish(RENDER_FAILED, '渲染程序连着两次中途自己停了，没出片。请稍后再渲一次；还是这样就重启软件再试。')
        if not state['captured']:   # 一帧都没截就退出了（页面一加载就死循环，HyperFrames 打开页面超时退出，回话只剩一句「Try --docker」）
            said = next((x.strip() for x in reversed(tail) if re.search(r'error|timeout|timed out|failed', x, re.I) and not x.startswith('@hf-')), hint.strip())
            heard = '；'.join(state['browser'])
            return finish(RENDER_FAILED, f'动画页面在浏览器里没加载起来，一帧都没画出来（渲染程序说：{said[-200:]}）。' + (f'浏览器说过：{heard}。' if heard else '')
                          + '多半是哪一场的脚本卡住了（死循环）或出错。先 anim check，再改最近动过的那一场。')
        return finish(RENDER_FAILED, f'渲染失败，请重试：{hint[-300:]}')
    problem, _ = (alpha_check if args.alpha else output_check)(ffprobe, tmp_out)
    if problem:
        tmp_out.unlink(missing_ok=True)
        return finish(NO_ENCODER if '处理器' in problem else RENDER_FAILED, problem)
    if not args.alpha:
        tag_bt709(ffmpeg, tmp_out)
    os.replace(tmp_out, out)
    note(side['progress'], dict(stage='done', pct=100, done=1, total=1, say='渲染完成'))
    counted = video_frames(ffprobe, out)
    return finish(OK, encoder=encoder, frames=len(counted) if counted else None)   # 插件拿它核单渲的一段帧数对不对


def detach(args, side):
    argv = [sys.executable, '-B', str(Path(__file__).resolve()), 'render', args.project, args.output, '--quality', args.quality]
    if args.fps:
        argv += ['--fps', str(args.fps)]
    if args.workers:
        argv += ['--workers', str(args.workers)]
    if args.composition:
        argv += ['--composition', args.composition]
    if args.keyframes_at:
        argv += ['--keyframes-at', ','.join(map(str, args.keyframes_at))]
    if args.alpha:
        argv += ['--alpha']
    for k in ('start', 'end'):
        if getattr(args, k) is not None:
            argv += [f'--{k}', f'{getattr(args, k):.6f}']
    for p in (side['result'], side['cancel']):
        p.unlink(missing_ok=True)
    flags = HIDE | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0) | getattr(subprocess, 'DETACHED_PROCESS', 0)
    Path(args.output).resolve().parent.mkdir(parents=True, exist_ok=True)
    write_json(side['progress'], dict(stage='setup', pct=0, done=0, total=0, say='正在准备渲染'))   # 先写：后台很快失败写的 failed 不会被这句盖掉
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True, start_new_session=MAC)
    say_json(pid=p.pid, progress=str(side['progress']), result=str(side['result']))
    return OK


def cmd_cancel(args):
    side = sidecars(Path(args.output).resolve())
    side['cancel'].write_text('cancel', encoding='utf-8')
    try:
        pids = json.loads(side['pid'].read_text(encoding='utf-8'))
    except (OSError, ValueError):
        print('当前没有在渲染。')
        return OK
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and not side['result'].exists():   # 渲染进程自己会停浏览器、写结果
        time.sleep(0.3)
    if not side['result'].exists():   # 渲染进程已经没了：按记下的进程号停
        kill_tree(pids.get('child'))
        kill_tree(pids.get('engine'))
        write_json(side['result'], dict(ok=False, code=CANCELLED, out=None, seconds=0, encoder=None, why='已停止渲染。'))
    print('已停止渲染。')
    return OK


# ---------- sculta ----------

def cmd_sculta(args):
    m = manifest()
    code, why = ready_or_say(m, 'sculta')
    if code:
        print(why)
        return code
    node = electron()
    if not node:
        print('软件缺少必要组件，请重新安装小薇。')
        return RENDER_FAILED
    script, out = Path(args.script).resolve(), Path(args.output).resolve()
    if not script.is_file():
        print(f'找不到建模文件：{script.name}，请检查文件后再试。')
        return BAD_ARGS
    out.parent.mkdir(parents=True, exist_ok=True)
    entry = installed(m['sculta']) / m['sculta']['entry']
    argv = [str(node), str(entry), 'eval', '--out', str(out)] + (['--scene'] if args.scene else []) + [str(script)]
    rc, so, se = run_tree(argv, SCULTA_TIMEOUT, env=node_env(), cwd=str(script.parent))
    if rc == 0 and out.is_file():
        print(so.strip())
        return OK
    if rc is None and se == TIMED_OUT:
        print(SCULTA_SLOW.format(n=SCULTA_TIMEOUT))
        return SCULTA_SCRIPT
    print('建模文件有误，Sculta 返回信息：' + ((so + se).strip()[-2000:] or f'错误代码 {rc}'))
    return SCULTA_SCRIPT


USAGE = """内置动画底座。子命令：
  check                                    能不能渲、缺什么（不联网）
  prepare [--only hyperframes,sculta,browser] [--no-stdin]   下载并核对动画工具
  render <工程目录> <输出.mp4> [--fps N] [--quality draft|standard|high] [--workers N] [--start 秒] [--end 秒] [--composition 页.html] [--keyframes-at 帧,帧] [--detach]
  probe <工程目录>                            在渲染用的浏览器里加载一遍页面，回一行 JSON：脚本报错、哪几场登记上了
  concat <输出.mp4> <片段.mp4>...               按顺序接起几段同样规格的片段（只复制码流，不重新编码）
  split <整段.mp4> --at 帧,帧 <片段.mp4>...      在这几帧切开（那几帧得是关键帧，render --keyframes-at 给的），只复制码流；每段帧数对不上就不出
  cancel <输出.mp4>                          停掉正在渲的
  sculta <脚本.sculta> <输出.glb> [--scene]  建模出 glb"""


def main(argv=None):
    ap = argparse.ArgumentParser(prog='anim_engine', description=USAGE, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd')
    sub.add_parser('check')
    p = sub.add_parser('prepare')
    p.add_argument('--only')
    p.add_argument('--no-stdin', action='store_true')
    p.add_argument('--confirm-place', action='store_true', help=argparse.SUPPRESS)
    p = sub.add_parser('render')
    p.add_argument('project')
    p.add_argument('output')
    p.add_argument('--fps', type=fps_arg)
    p.add_argument('--quality', default='standard')
    p.add_argument('--workers', type=int)
    p.add_argument('--detach', action='store_true')
    p.add_argument('--start', type=float)
    p.add_argument('--end', type=float)
    p.add_argument('--composition')
    p.add_argument('--keyframes-at', type=frames_arg)
    p.add_argument('--alpha', action='store_true')   # 出带透明的 .mov（ProRes 4444）当叠加层
    p = sub.add_parser('probe')
    p.add_argument('project')
    p = sub.add_parser('concat')
    p.add_argument('output')
    p.add_argument('parts', nargs='+')
    p = sub.add_parser('split')
    p.add_argument('source')
    p.add_argument('--at', type=frames_arg, required=True)
    p.add_argument('outputs', nargs='+')
    p = sub.add_parser('cancel')
    p.add_argument('output')
    p = sub.add_parser('sculta')
    p.add_argument('script')
    p.add_argument('output')
    p.add_argument('--scene', action='store_true')
    try:
        a = ap.parse_args(argv)
    except SystemExit as error:
        return BAD_ARGS if error.code else OK
    if not a.cmd:
        print(USAGE)
        return BAD_ARGS
    return dict(check=cmd_check, prepare=cmd_prepare, render=cmd_render, probe=cmd_probe, concat=cmd_concat, split=cmd_split, cancel=cmd_cancel, sculta=cmd_sculta)[a.cmd](a)


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
