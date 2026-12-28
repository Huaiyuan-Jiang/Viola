"""两份转写桥接脚本共用的小工具：找脚本、不弹窗地跑它、把报错里的密钥抹掉。只用标准库，不读任何配置，不写死任何人的路径。"""
import contextlib
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)   # 子进程不许自己开一个看得见的窗口
SECRET_NAME = re.compile(r'KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|_PASS$', re.I)   # _PASS: CREATOR_KIT_PASS, the seat's second key
SECRET_SHAPES = (re.compile(r'\bark-[A-Za-z0-9_-]{6,}'), re.compile(r'\bsk-[A-Za-z0-9_-]{6,}'),
                 re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{6,}'), re.compile(r'(?i)\b([A-Za-z_-]*(?:key|token|secret))(["\']?\s*[:=]\s*["\']?)[A-Za-z0-9._~+/=-]{6,}'))
MOST_ERR = 4000   # 报错原文最多留多少字（取最后面的）


def say(text):
    """写到标准错误，UTF-8，写不出的字换掉，不让编码问题盖住真正的报错。"""
    try:
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except (AttributeError, ValueError):
        pass
    print(text, file=sys.stderr)


USER_PATHS = re.compile(r'(?i)[A-Za-z]:(?:\\\\|[\\/])+Users(?:\\\\|[\\/])+[^\\/\s\'":<>|]+|/(?:Users|home)/[^/\s\'":]+')   # 谁的用户目录
DROP_ENV = re.compile(r'(?i)^(?:CREATOR_TRANSCRIBE_(?:TIMED_|TEXT_)?CMD|CREATOR_MAILBOX_\w*|CREATOR_OWNER_\w*|T3_\w*|ANTHROPIC_\w*|CLAUDE_\w*|CODEX_\w*|GEMINI_\w*'
                      r'|GH_TOKEN|GITHUB_TOKEN|AWS_SECRET_\w*|AWS_SESSION_\w*)$')   # 软件内部、别的轨道和别家的配置与密钥：转写程序用不着
SYSTEM_ENV = {'PATH', 'PATHEXT', 'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'COMSPEC', 'TEMP', 'TMP', 'TMPDIR', 'LANG', 'LC_ALL'}


def _spellings(path):
    """一个路径在报错里可能的几种写法：原样、/、\\、traceback 里转义成的 \\\\。"""
    path = str(path).rstrip('\\/')
    return {path, path.replace('\\', '/'), path.replace('/', '\\'), path.replace('/', '\\').replace('\\', '\\\\')} if path else set()


def redact(text, env=None, extra_paths=()):
    """抹掉文字里的密钥和路径：当前环境里名字带 KEY、TOKEN、SECRET、PASSWORD 的变量的值，长得像密钥的串；
    extra_paths（转写程序和它的文件夹）换成 <转写程序>、<程序目录>，用户目录和任何人的用户目录换成 <用户目录>。"""
    env = os.environ if env is None else env
    for name, value in env.items():
        if SECRET_NAME.search(name) and len(value.strip()) >= 8:
            text = text.replace(value.strip(), '***')
    for shape in SECRET_SHAPES:
        text = shape.sub(lambda m: (m.group(1) + m.group(2) + '***') if m.lastindex and m.lastindex >= 2 else '***', text)
    paths = [(form, '<程序目录>' if os.path.isdir(p) else '<转写程序>') for p in extra_paths if p for form in _spellings(p)]
    for form, mark in sorted(paths, key=lambda x: -len(x[0])):   # 长的先换：脚本整条先换掉，再换它的文件夹
        text = re.sub(re.escape(form), lambda _: mark, text, flags=re.I if os.name == 'nt' else 0)
    return USER_PATHS.sub('<用户目录>', text)   # 当前用户的目录也在这一条里（插件不去查用户目录在哪，见插件约定第 3 条）


def child_env(base_env=None, extra=None):
    """给转写程序的环境：从 base_env（默认当前环境）出发，去掉软件内部、别的轨道和别家的配置与密钥，留下转写要用的和系统的，再加上 extra。"""
    base = dict(os.environ if base_env is None else base_env)
    base.update({k: v for k, v in os.environ.items() if k.upper() in SYSTEM_ENV and not any(k.upper() == b.upper() for b in base)})   # 没有系统变量程序起不来
    out = {k: v for k, v in base.items() if not DROP_ENV.match(k)}
    out.update(extra or {})
    return out


def find_script(env_name, filename):
    """转写脚本的位置：先看环境变量，再看桥接脚本自己所在的文件夹。都没有就是 None。不猜别的地方。"""
    given = os.environ.get(env_name, '').strip()
    if given:
        path = Path(given)
        return path if path.is_file() else None
    near = Path(__file__).resolve().parent / filename
    return near if near.is_file() else None


def take_script(argv):
    """从参数里取出可选的 --script <转写脚本>（也认 --script=路径）：(给的路径或 None, 其余参数)。写了 --script 却没跟路径，或写了两次，给的是 False。"""
    given, rest, items = None, [], list(argv)
    while items:
        item = items.pop(0)
        if item == '--script' or item.startswith('--script='):
            value = item.split('=', 1)[1] if '=' in item else (items.pop(0) if items else '')
            if given is not None or not value.strip():
                return False, rest + items
            given = value
        else:
            rest.append(item)
    return given, rest


def given_script(given):
    """--script 给的转写脚本：是个文件才用，不猜别的地方。"""
    path = Path(given)
    return path if path.is_file() else None


def missing_given(given):
    return f'--script 指定的转写脚本 {Path(given).name} 找不到了。请用户在设置页「转写」里另选一个程序。'


def missing_script(env_name, filename):
    return (f'找不到转写脚本 {filename}。请用户把它的完整路径写进环境变量 {env_name}，或者把它放在桥接脚本旁边。'
            '桥接脚本不自带转写脚本，也不会去别的地方找。')


class TreeBoundError(OSError):
    """命令已经起来了，却放不进作业对象：它和它起的进程已经当场停掉，但它跑过一瞬间，外面可能已经收到请求。"""


class _Tree:
    """一条命令起的所有进程：Windows 上放进同一个作业对象（关掉它就全部结束），别的系统上是同一个进程组。
    超时的时候连它起的子进程、孙进程一起停掉。只用标准库（ctypes），不另起任何程序。"""

    def __init__(self, proc):
        self.proc, self.job = proc, None
        if os.name != 'nt':
            return
        import ctypes
        from ctypes import wintypes

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ('ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                                                          'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]

        class Basic(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', ctypes.c_int64), ('PerJobUserTimeLimit', ctypes.c_int64), ('LimitFlags', wintypes.DWORD),
                        ('MinimumWorkingSetSize', ctypes.c_size_t), ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD),
                        ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]

        class Extended(ctypes.Structure):
            _fields_ = [('BasicLimitInformation', Basic), ('IoInfo', IO), ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t),
                        ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
        handle = getattr(proc, '_handle', None)
        if handle is None:   # 测试里顶替进程的替身：没有真进程可管
            return
        k = self.k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.CreateJobObjectW.restype, k.CreateJobObjectW.argtypes = wintypes.HANDLE, [wintypes.LPVOID, wintypes.LPCWSTR]
        k.SetInformationJobObject.restype = wintypes.BOOL
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        k.AssignProcessToJobObject.restype, k.AssignProcessToJobObject.argtypes = wintypes.BOOL, [wintypes.HANDLE, wintypes.HANDLE]
        k.TerminateJobObject.restype, k.TerminateJobObject.argtypes = wintypes.BOOL, [wintypes.HANDLE, wintypes.UINT]
        k.CloseHandle.restype, k.CloseHandle.argtypes = wintypes.BOOL, [wintypes.HANDLE]
        job = k.CreateJobObjectW(None, None)
        info = Extended()
        info.BasicLimitInformation.LimitFlags = 0x2000   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not job or not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) or \
                (not k.AssignProcessToJobObject(job, int(handle)) and proc.poll() is None):
            if job:
                k.CloseHandle(job)
            try:   # 管不住的进程不让它接着跑：命令和它这一瞬间起的进程一起停掉
                proc.kill()
                self.strays(True)
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
            raise TreeBoundError('无法建立子进程作业边界')
        self.job = job
        self.strays(False)

    def strays(self, end):
        """命令进作业对象之前那一瞬间已经起的整棵后代（子进程、孙进程，一路往下）：放进作业对象，或者结束掉（end，或者没有作业对象时）。
        只认比命令晚起、而且还是进程表里写的那个程序的进程，更早的、进程号被复用的都不碰；父进程已经退出的孙进程追不到。
        只读枚举进程快照，不另起任何程序。"""
        import ctypes
        from ctypes import wintypes

        class Entry(ctypes.Structure):
            _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD), ('th32DefaultHeapID', ctypes.c_size_t),
                        ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD), ('th32ParentProcessID', wintypes.DWORD),
                        ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD), ('szExeFile', ctypes.c_wchar * 260)]
        k = self.k
        k.CreateToolhelp32Snapshot.restype, k.CreateToolhelp32Snapshot.argtypes = wintypes.HANDLE, [wintypes.DWORD, wintypes.DWORD]
        k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
        k.OpenProcess.restype, k.OpenProcess.argtypes = wintypes.HANDLE, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        k.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]

        def born(handle):
            t = [wintypes.FILETIME() for _ in range(4)]
            return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime if k.GetProcessTimes(handle, *map(ctypes.byref, t)) else None

        def named(handle, exe):
            buf, size = ctypes.create_unicode_buffer(32768), wintypes.DWORD(32768)
            return bool(k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))) and os.path.basename(buf.value).lower() == exe.lower()
        try:
            mine = born(int(self.proc._handle))
            if mine is None:   # 分不清哪些是命令自己起的：什么都不列、不碰
                return
            snap, rows = k.CreateToolhelp32Snapshot(2, 0), []   # TH32CS_SNAPPROCESS：只读
            if not snap or snap == wintypes.HANDLE(-1).value:
                return
            try:
                e = Entry(dwSize=ctypes.sizeof(Entry))
                more = k.Process32FirstW(snap, ctypes.byref(e))
                while more:
                    rows.append((e.th32ProcessID, e.th32ParentProcessID, e.szExeFile))
                    more = k.Process32NextW(snap, ctypes.byref(e))
            finally:
                k.CloseHandle(snap)
            found, todo = {}, [self.proc.pid]
            while todo:   # 命令下面的整棵树，不只是它的直属子进程
                parent = todo.pop()
                for pid, ppid, exe in rows:
                    if ppid == parent and pid != self.proc.pid and pid not in found:
                        found[pid] = exe
                        todo.append(pid)
            for pid, exe in found.items():
                h = k.OpenProcess(0x0001 | 0x0100 | 0x1000, False, pid)   # 结束、设配额、查询
                if not h:
                    continue
                try:
                    if (born(h) or 0) >= mine and named(h, exe) and (end or not self.job or not k.AssignProcessToJobObject(self.job, h)):
                        k.TerminateProcess(h, 1)
                finally:
                    k.CloseHandle(h)
        except (OSError, ctypes.ArgumentError):
            pass   # 作业对象本身照样管着命令和它进去以后起的所有进程

    def kill(self):
        if self.job:
            self.strays(True)
            self.k.TerminateJobObject(self.job, 1)
        elif os.name != 'nt':
            try:
                os.killpg(self.proc.pid, 9)
            except OSError:
                pass
        try:
            self.proc.kill()
        except OSError:
            pass

    def close(self):
        if self.job:
            self.k.CloseHandle(self.job)   # 命令留下还在跑的进程，到这里一起结束
            self.job = None
        elif sys.platform == 'darwin' and self.proc.returncode is not None:   # 苹果上也一样：命令退出了，它留在同一个进程组里的一起结束
            try:
                os.killpg(self.proc.pid, 9)
            except OSError:
                pass


def run_tree(argv, timeout, cwd=None, env=None, stdout=subprocess.PIPE, stderr=subprocess.PIPE, log_stdout=False, waits=None):
    """不弹窗地跑一条命令，它起的整棵进程树都受 timeout 管。返回 subprocess.CompletedProcess。
    waits()：它这会儿是不是在等用户（等的工夫不算在 timeout 里）。
    要收的输出（stdout、stderr 给的是 PIPE）写进两个匿名临时文件，不用管道：逃出去的孙进程占着它们也卡不住这里。
    超时：整棵树停掉，命令本身最多再等 2 秒，然后抛 subprocess.TimeoutExpired。
    命令根本起不来时抛 OSError，那时什么都没跑；起来了却管不住（进不了作业对象）时当场结束它和它起的进程，抛 TreeBoundError
    （也是 OSError，但命令已经跑过一瞬间）。"""
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        sinks = [out_file if stdout == subprocess.PIPE else stdout, err_file if stderr == subprocess.PIPE else stderr]
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=sinks[0], stderr=sinks[1], cwd=cwd, env=env, creationflags=NOWIN,
                                **({} if os.name == 'nt' else dict(start_new_session=True)))
        tree = _Tree(proc)
        try:
            while waits and timeout > 0:
                begun = time.monotonic()
                try:
                    proc.wait(timeout=min(1, timeout))
                    break
                except subprocess.TimeoutExpired:
                    timeout -= 0 if waits() else time.monotonic() - begun
            proc.wait(timeout=max(0, timeout))
        except subprocess.TimeoutExpired:
            tree.kill()
            tree.close()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            raise
        finally:
            tree.close()
        got = []
        for sink, mine in zip(sinks, (out_file, err_file)):
            if sink is not mine:
                got.append(None)
                continue
            # 状态命令的标准输出是结果。日志只读尾段，开头残行可能是密钥的一部分。
            start = max(0, mine.seek(0, 2) - 65536) if mine is err_file or log_stdout else 0
            mine.seek(start)
            tail = mine.read()
            got.append(tail.partition(b'\n')[2] if start else tail)
        return subprocess.CompletedProcess(argv, proc.returncode, got[0], got[1])


def run_script(script, audio, extra, timeout):
    """不弹窗地跑转写脚本：[python, -B, 脚本, 录音, --out, 原样结果, *extra]。返回 (退出码, 报错原文已抹密钥, 原样结果的文字或 None)。
    超时返回退出码 124，转写脚本和它起的子进程一起停掉。原样结果放在临时文件夹里，跑完就删。"""
    with tempfile.TemporaryDirectory(prefix='creator_asr_') as folder:
        raw = Path(folder) / 'raw.json'
        argv = [sys.executable, '-B', str(script), str(audio), '--out', str(raw), *extra]
        mine = (str(script), str(Path(script).parent))   # 报错里转写程序的位置也抹掉
        try:
            done = run_tree(argv, timeout, stdout=subprocess.DEVNULL, env=child_env(None, {'PYTHONIOENCODING': 'utf-8'}))
        except subprocess.TimeoutExpired:
            return 124, f'转写脚本超过 {timeout} 秒没有跑完，已停掉。', None
        except OSError as error:
            return 1, f'转写脚本起不来：{redact(str(error), extra_paths=mine)}', None
        err = redact((done.stderr or b'').decode('utf-8', 'replace'), extra_paths=mine)[-MOST_ERR:]
        data = raw.read_text(encoding='utf-8') if raw.is_file() else None
        return done.returncode, err, data


def write_json(path, text):
    """先写临时文件再换名，读的一方不会读到半截。临时文件用随机名字当场新建（O_EXCL），事先放在那里的同名文件或链接不会被写穿；
    文件夹是链接就不写。新建到换名这段时间文件夹被 pin_dir 攥着，换不成别的文件夹。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if _linked(path.parent):
        raise OSError(f'{path.parent.name} 是链接，不往那里写')
    temp = path.with_name(f'{path.name}.{secrets.token_hex(6)}.part')
    with pin_dir(path.parent):
        try:
            with os.fdopen(os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0), 0o600), 'wb') as f:
                f.write(text.encode('utf-8'))
            if _linked(path.parent):
                raise OSError(f'{path.parent.name} 是链接，不往那里写')
            temp.replace(path)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise


@contextlib.contextmanager
def pin_dir(parent):
    """把已有的文件夹 parent 当它自己攥在手里，直到这一段结束：Windows 上这期间谁都不能把它或它上面的文件夹改名、删掉、换成链接，
    里面照样能新建、换名、删文件；别的系统上攥着它的描述符。它不在、是链接、或者真实位置不是它解析出来的位置，就抛 OSError，什么都不写。"""
    parent = Path(parent)
    if _linked(parent):
        raise OSError(f'{parent.name} 是链接，不往那里写')
    if os.name != 'nt':
        fd = os.open(parent, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0))
        try:
            yield parent
        finally:
            os.close(fd)
        return
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
    k.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    # 只列目录；别人能在里面读写，不能删它、改它的名字；不跟着链接打开
    h = k.CreateFileW(str(parent), 0x1, 0x1 | 0x2, None, 3, 0x02000000 | 0x00200000, None)
    if not h or h == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info, real = (wintypes.DWORD * 13)(), ctypes.create_unicode_buffer(32768)   # BY_HANDLE_FILE_INFORMATION 第一项是属性
        if not k.GetFileInformationByHandle(h, info) or not k.GetFinalPathNameByHandleW(h, real, 32768, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        where = re.sub(r'^\\\\\?\\(UNC\\)?', lambda m: '\\\\' if m.group(1) else '', real.value)
        if info[0] & 0x400 or not info[0] & 0x10 or os.path.normcase(where) != os.path.normcase(str(parent.resolve())):
            raise OSError(f'{parent.name} 是链接或指到了别处，不往那里写')
        yield parent
    finally:
        k.CloseHandle(h)


def _linked(path):
    """这个路径本身（不跟过去）是不是符号链接，或者 Windows 的重解析点（目录联接也是）。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)
