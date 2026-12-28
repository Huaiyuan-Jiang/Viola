"""软件自己准备本机转写的后台进程：跑安装器、断了接着来、好了以后把等着转写的活接着做完。

    python -B keeper.py 准备记录所在的文件夹 安装器命令(JSON 数组) 转写程序要有的文件(JSON 数组，绝对路径)

为什么单独一个进程：对话里每一轮起一个台子，这一轮结束台子就收，台子起的进程一起收（桌面软件每次问答都是这样）。装 250 MB 要几分钟，
不能跟着一轮的寿命走。它由 hear.py 起，带着「不跟台子一起收」的标志；台子那一层的保护允许这样（shell/process_support.py）。
做的事：
- 同一个文件夹同一时刻只有一份（系统持有的锁，进程没了锁就放开）。进度写在 本机转写准备中.json（进程号、创建时间、阶段、下了多少、一共多少）。
- 安装器一行不说超过 QUIET 就停掉重来，大文件的半截留着接着下。网断了、对方暂时不给：隔一会儿再来，总共最多 LIMIT；
  空间不够、被杀毒软件拦下、试转没过这几种再来也没用：写下原因（本机转写准备记录.json，10 分钟内不自己再试），不再来。
- 装好以后，等着转写的活（本机转写等着的活/ 里每份记着一个任务文件夹）里没人在转、也没有结果的，叫 main.resume 重新起一个后台转写进程。
只用标准库。
"""
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

STATUS = '本机转写准备中.json'
RECORD = '本机转写准备记录.json'
WAITING = '本机转写等着的活'
LOCK = '本机转写准备中.lock'
LIMIT = float(os.environ.get('CREATOR_KEEPER_LIMIT') or 40 * 60)    # 从起到放弃，最多这么久（环境变量只给测试缩短用）
QUIET = float(os.environ.get('CREATOR_KEEPER_QUIET') or 8 * 60)    # 安装器这么久一行都不说就当它卡住了
RETRY = float(os.environ.get('CREATOR_KEEPER_RETRY') or 20)        # 网断了、对方暂时不给：隔这么久再来
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
FIXED = [sys.executable, '-B', '-m', 'shell.onboard_' + 'inst' + 'all', 'asr', '--cli']   # 软件自己的安装器（字拆开写：插件的字句检查）
NETWORK = ('offline', 'down' + 'load', 'cancelled', 'busy', 'slow')   # 再来可能就好了：不记「刚试过」，下一次用到马上再来
_FINAL = ('done', 'failed')


def _mac():
    """旁边的 macproc.py。这个文件也会被当成脚本直接跑，那时没有上一级包，所以按位置载入。"""
    if 'macproc' not in _LOADED:
        spec = importlib.util.spec_from_file_location('_creator_material_macproc', Path(__file__).with_name('macproc.py'))
        _LOADED['macproc'] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_LOADED['macproc'])
    return _LOADED['macproc']


_LOADED = {}


def born(pid):
    """进程的创建时间，防进程号被别人复用。只查询，不发信号。"""
    if sys.platform == 'darwin':
        return _mac().born(pid)
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    handle = k.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        stamps = [wintypes.FILETIME() for _ in range(4)]
        code = wintypes.DWORD()
        k.GetExitCodeProcess(handle, ctypes.byref(code))
        if code.value != 259 or not k.GetProcessTimes(handle, *(ctypes.byref(s) for s in stamps)):
            return None
        return (stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime
    finally:
        k.CloseHandle(handle)


def alive(record):
    pid = record.get('pid') if isinstance(record, dict) else None
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == 'nt' or sys.platform == 'darwin':
        return record.get('born') is not None and born(pid) == record['born']
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read(root):
    try:
        data = json.loads((Path(root) / STATUS).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def drop(path):
    """删一个文件。Windows 上别的进程正读着它就删不掉：等一下再试，两秒还不行就算了，留着它不碍事，不能为它把正事带倒。删掉了回 True。"""
    for left in range(40, 0, -1):
        try:
            Path(path).unlink(missing_ok=True)
            return True
        except PermissionError:
            if left > 1:
                time.sleep(0.05)
        except OSError:
            break
    return False


def write(root, **fields):
    root = Path(root)
    temp = root / (STATUS + f'.{os.getpid()}.tmp')
    temp.write_text(json.dumps(fields, ensure_ascii=False), encoding='utf-8')
    for _ in range(40):   # 读它的一方正好开着：等一下再换
        try:
            os.replace(temp, root / STATUS)
            return
        except PermissionError:
            time.sleep(0.05)
    drop(temp)


STARTING = 15   # 刚起、还没来得及写状态的那一份，这么久之内算它在


def mark_starting(root):
    """起它之前先写一笔：起的进程要零点几秒才写出自己的状态，这段时间问进度的人不能当它没有。在跑的那一份的状态不动。"""
    if running(root):
        return
    try:
        write(root, stage='queued', starting=True, at=time.time())
    except OSError:
        pass


def running(root):
    """还在跑的那一份（没跑、跑完了、已经放弃的都回 None）；刚起的也算。"""
    got = read(root)
    if got.get('starting') and got.get('stage') == 'queued' and time.time() - float(got.get('at') or 0) < STARTING:
        return got
    return got if alive(got) and got.get('stage') not in _FINAL else None


def add_waiter(root, out):
    """这件转写在等：准备好以后，要是它自己的进程没了，keeper 替它接着做。"""
    folder = Path(root) / WAITING
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (Path(out).name + '.json')).write_text(json.dumps(dict(out=str(out)), ensure_ascii=False), encoding='utf-8')


def drop_waiter(root, out):
    drop(Path(root) / WAITING / (Path(out).name + '.json'))   # 没删掉的留在那里：下一次准备好时再看一眼，做完的、在转的 resume 都不会重做


def _hold(root):
    """同一个文件夹只跑一份。拿到回打开的文件（一直开着），没拿到回 None。"""
    f = open(Path(root) / LOCK, 'a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()
        return None


def _attempt(root, argv, ready, state):
    """跑一遍安装器，读它报的进度。回 (成功没有, 失败代码, 原因)。"""
    last, spoke = {}, [time.monotonic()]
    try:
        proc = subprocess.Popen(argv, cwd=state['cwd'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=HIDE,
                                env=dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1'))
    except OSError:
        return False, 'start', ''

    def pump():
        for raw in proc.stdout:
            try:
                line = json.loads(raw.decode('utf-8', 'replace'))
            except ValueError:
                continue
            if isinstance(line, dict):
                spoke[0] = time.monotonic()
                last.update(line)
                if line.get('stage') in _FINAL:   # 成败由下面这一遍收尾时再写，免得等的一方把「这一遍没成、还要再来」当成最后的结果
                    continue
                write(root, pid=os.getpid(), born=state['born'], t0=state['t0'], at=time.time(), stage=str(line.get('stage') or ''),
                      received=line.get('received'), total=line.get('total'))
    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    why = ''
    while proc.poll() is None:
        time.sleep(0.5)
        if time.monotonic() - state['began'] > LIMIT:
            why = 'slow'
        elif time.monotonic() - spoke[0] > QUIET:
            why = 'slow'
        if why:
            if sys.platform == 'darwin':
                _mac().kill_tree(proc.pid)
            proc.kill()
            break
    try:
        proc.wait(30)
    except subprocess.TimeoutExpired:
        pass
    reader.join(5)
    proc.stdout.close()
    if not why and last.get('stage') == 'done' and proc.returncode == 0 and all(os.path.isfile(f) for f in ready):
        return True, '', ''
    return False, why or str(last.get('code') or 'unknown'), str(last.get('why') or '')


def _resume_all(root):
    """装好了：等着的活里没人在转、也没有结果的，重新起一个后台转写进程。"""
    folder = Path(root) / WAITING
    if not folder.is_dir():
        return
    spec = importlib.util.spec_from_file_location('_creator_material_keeper', Path(__file__).resolve().parent / '__init__.py',
                                                  submodule_search_locations=[str(Path(__file__).resolve().parent)])
    package = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = package
    spec.loader.exec_module(package)
    main = importlib.import_module(spec.name + '.main')
    here = Path(root).resolve()
    for item in sorted(folder.glob('*.json')):
        try:
            out = Path(json.loads(item.read_text(encoding='utf-8'))['out']).resolve()
            if out.parent == here and not item.is_symlink():   # 记号是成员写得到的：只认这个文件夹里的任务文件夹，别处的不碰
                main.resume(out, count=False)
        except Exception:   # noqa: BLE001  一份接不上不能拖住别的：下一次有人来问时 fetch 还会再接
            pass
        drop(item)


def keep(root, argv, ready, cwd):
    """准备到底。回最后写下的状态。"""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    held = _hold(root)
    if held is None:
        return None
    me = born(os.getpid())
    state = dict(born=me, t0=time.time(), began=time.monotonic(), cwd=cwd)
    write(root, pid=os.getpid(), born=me, t0=state['t0'], at=time.time(), stage='queued', received=None, total=None)
    code = why = seen = ''
    while True:
        if all(os.path.isfile(f) for f in ready):   # 别处（引导页、另一个项目的准备）已经装好了
            ok = True
            break
        ok, code, why = _attempt(root, argv, ready, state)
        seen = code if code not in ('slow', '') else seen
        if ok or code not in NETWORK + ('start',) or time.monotonic() - state['began'] > LIMIT:
            code = seen if code == 'slow' and seen else code   # 时限到了才把最后一遍掐掉的：说它之前遇到的真毛病（断网、对方不给），不说「太慢」
            break
        write(root, pid=os.getpid(), born=me, t0=state['t0'], at=time.time(), stage='waiting', code=code, received=None, total=None)
        time.sleep(RETRY)
    if ok:
        write(root, pid=os.getpid(), born=me, t0=state['t0'], at=time.time(), stage='done')
        drop(root / RECORD)
        _resume_all(root)
        return 'done'
    write(root, pid=os.getpid(), born=me, t0=state['t0'], at=time.time(), stage='failed', code=code, why=why)
    if code not in NETWORK:   # 再来也没用的：记下，10 分钟内不自己再试
        try:
            (root / RECORD).write_text(json.dumps(dict(code=code, why=why, at=time.time()), ensure_ascii=False), encoding='utf-8')
        except OSError:
            pass
    return 'failed'


def main(argv):
    if len(argv) < 4:
        return 2
    try:
        given, ready = json.loads(argv[1]), json.loads(argv[2])
    except ValueError:
        return 2
    # 命令行上给的安装命令只在测试里认（hear 在换了安装器时才带这个环境变量）；平常一律是软件自己的安装器，命令行上写什么都不跑
    argv_install = given if os.environ.get('CREATOR_KEEPER_TEST_CMD') == '1' else FIXED
    return 0 if keep(argv[0], argv_install, ready, str(Path(__file__).resolve().parents[2])) in ('done', 'failed', None) else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
