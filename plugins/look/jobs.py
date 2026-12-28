"""草稿内的后台任务。跨命令限两个，不排队，媒体操作共用总期限。"""
import ctypes
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
ACTIVE = {}
MAX_JOBS = 2
MAX_SECONDS = 300
FINISH = 45   # 后台取证到期前留这么多秒收尾（拼图、写结果）：look pick 到点后才拼图，结果比期限晚了半分钟多写出，被当成失败
GRACE = 60    # 过了期限、进程还活着时再多等这么多秒，结果写出来照样领


def identity(pid):
    """只查询进程，不发信号。Windows 同时核对创建时间，防止编号复用。"""
    if sys.platform == 'win32':
        from ctypes import wintypes
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)]*4
        k.WaitForSingleObject.argtypes = [wintypes.HANDLE,wintypes.DWORD]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x100000 | 0x1000, False, pid)
        if not h:
            return None
        try:
            stamps = [wintypes.FILETIME() for _ in range(4)]
            if k.WaitForSingleObject(h,0) != 258 or not k.GetProcessTimes(h,*(ctypes.byref(x) for x in stamps)):
                return None
            return (stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime
        finally:
            k.CloseHandle(h)
    if sys.platform == 'darwin':   # 已经退出、没收尸的不算在跑
        from .macproc import born
        return born(pid)
    try:
        os.kill(pid,0)
        return pid
    except ProcessLookupError:
        return None


def put(temp, target, tries=20):
    """Put a fully written file in place. On Windows the swap is refused while another process has the target open to read it
    (the worker reading its request as the submitter writes the pid in, a fetch reading it): wait a moment and try again."""
    tries = max(1, tries) if os.name == 'nt' else 1   # elsewhere a file open to read never stops the swap: a refusal there is real
    for n in range(tries):
        try:
            return temp.replace(target)
        except PermissionError:
            if n == tries - 1:
                raise
            time.sleep(.05)


@contextmanager
def admission(folder):
    """操作系统释放文件锁；提交命令崩溃也不会留下永久占用的锁。"""
    folder.mkdir(parents=True,exist_ok=True)
    with (folder/'admission.lock').open('a+b') as lock:
        if not lock.seek(0,2):
            lock.write(b'0'); lock.flush()
        lock.seek(0)
        try:
            if sys.platform == 'win32':
                import msvcrt
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError('另一个命令正在提交任务，请稍后重试。')
        try:
            yield
        finally:
            if sys.platform == 'win32':
                msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(lock,fcntl.LOCK_UN)


def log_tail(root, work=None, lines=4):
    """任务目录里 worker.log 最后几行，出错时直接放进回话，不叫成员自己去翻（后台出错，成员没去读 worker.log）。
    不带本机信息：traceback 里 File "带盘符的路径" 只留文件名，项目路径、用户名照 main.scrub 抹掉；worker.log 是链接或真实位置不在项目里就不读。"""
    log = Path(root)/'worker.log'
    try:
        if log.is_symlink() or (work and not log.resolve().is_relative_to(Path(work).resolve())):
            return ''
        raw = log.read_bytes()[-4000:].decode('utf-8','replace')
    except OSError:
        return ''
    rows = [r.strip() for r in raw.splitlines() if r.strip()][-lines:]
    text = ' / '.join(rows)
    text = re.sub(r'File "[^"]*[\\/]([^"\\/]+)"', r'File "\1"', text)   # 软件、Python 装在哪不往外说，只留文件名和行号
    text = re.sub(r'[A-Za-z]:[\\/][^\s"\'<>|]*[\\/]([^\\/\s"\'<>|]+)', r'\1', text)
    if sys.platform == 'darwin':   # Mac 的完整路径（用户目录、程序、临时文件夹下的）也只留文件名
        text = re.sub(r'(?<![\w.:/])/(?:Users|Applications|Library|private|var|tmp|opt|Volumes)/(?:[^\s"\'<>|/]+/)*([^\s"\'<>|/]+)', r'\1', text)
    try:
        from . import main
        text = main.scrub(text, work)
    except ImportError:
        pass
    return text[-600:]


def alive(request):
    return bool(request.get('pid') and request.get('identity') is not None and
                identity(request['pid']) == request['identity'])


def resolve_hints(result, ctx):
    # 子进程不持有主进程的函数。取回结果只准登记建片库或继续看片。
    text = result['text']
    for mark, (kind, path) in result.get('hints', {}).items():
        if kind == 'index' and ctx.get('handoff'):
            word = ctx['handoff']('reel', 'index', '--', path, files=[path])
        elif kind == 'view' and ctx.get('resume') and path[0] in ('frames', 'sheet', 'gallery', 'shots'):
            action, args, files = path
            word = ctx['resume']('look', action, *args, files=files)
        elif kind == 'path' and ctx.get('quote_path'):
            word = ctx['quote_path'](path)
        else:
            raise ValueError('无法取回看片命令，请重新查看素材。')
        text = text.replace(mark, json.dumps(word, ensure_ascii=False)[1:-1] if text.startswith('{') else word)
    return text


def fetch(job, work, scratch, wait=0, emit=None, ctx=None):
    if not re.fullmatch(r'[a-f0-9]{24}',job):
        raise ValueError('任务编号不对，请复制启动时给的编号。')
    root = (scratch/'look_jobs'/job).resolve()
    if not root.is_relative_to(work) or not (root/'request.json').is_file():
        raise ValueError('找不到这个任务，请检查工作目录和草稿目录是否与启动时相同。')
    end = time.monotonic()+max(0,min(wait,100))
    while True:
        result = root/'response.json'
        if result.is_file():
            d = json.loads(result.read_text(encoding='utf-8'))
            process = ACTIVE.pop(job,None)
            if process is not None:
                process.wait(timeout=5)
            if callable(emit) and not d['code'] and isinstance(d.get('evidence'), dict):
                fields = d['evidence']
                if fields.get('command') in ('frames', 'sheet', 'overview', 'listen', 'resize', 'shots'):
                    emit('evidence', **{k: fields[k] for k in ('command', 'source', 'files', 'film', 'stamp', 'duration',
                                                              'samples', 'original', 'resized', 'video_track', 'audio_track') if k in fields})
            return resolve_hints(d, ctx or {}),d['code']
        request = json.loads((root/'request.json').read_text(encoding='utf-8'))
        if not alive(request) or time.time() > request['expires'] + GRACE:
            if result.is_file():   # 刚好在这一刻写完
                continue
            tail = log_tail(root, work)
            return json.dumps(dict(ok=False,status='failed',job=job,error=
                '后台进程已退出或任务已超时，未取得结果。这不表示检查通过；缩短区间后重新提交。'+(f'它最后写的几行：{tail}' if tail else '')),ensure_ascii=False),1
        if time.monotonic() >= end:
            return json.dumps(dict(ok=True,status='running',job=job,fetch='look job '+job,
                                   message='仍在处理，请稍后用 job 取结果；这不表示检查通过。'),ensure_ascii=False),0
        time.sleep(.1)


def start(args, ctx, work, scratch, wait):
    folder = (scratch/'look_jobs').resolve()
    if not folder.is_relative_to(work):
        raise ValueError('任务目录越过工作目录，请检查草稿目录中的链接。')
    with admission(folder):
        running, busy = 0, []
        for path in folder.glob('*/request.json'):
            if (path.parent / 'response.json').is_file():
                continue
            if not path.resolve().is_relative_to(work):
                raise ValueError('任务目录越界，请检查草稿目录中的链接。')
            try:   # a record cut short (a stop mid-write) or broken: left on disk to look at, never counted, never in the way
                request = json.loads(path.read_text(encoding='utf-8-sig'))
                if not isinstance(request,dict) or (path.parent/'response.json').is_file():
                    continue   # finished: its answer is there
                if isinstance(request.get('expires'),(int,float)) and time.time() > request['expires']:
                    continue   # past its time: fetching it already says so; a process still hanging on does not hold a place
                if alive(request):
                    running += 1
                    what = ' '.join(str(x) for x in (request.get('args') or [])[:2]) or '一条取证'
                    busy.append(f'编号 {path.parent.name}（look {what}，已跑 {int(time.time() - path.stat().st_mtime)} 秒）')
            except (OSError,ValueError,TypeError,KeyError,UnicodeDecodeError,RecursionError):
                continue
        if running >= MAX_JOBS:   # 说出是哪两个，照抄就能领（原来这句反复报，模型多半不知道该领哪个）
            raise ValueError('这个草稿目录已有两个后台任务在跑：' + '；'.join(busy) + '。先用 look job 编号 --wait 90 领一个，再提交这一条。')
        job = uuid.uuid4().hex[:24]
        root = folder/job
        root.mkdir()
        context = {k:ctx[k] for k in ('work','scratch','max_width')}
        request = dict(args=args,ctx=context,expires=time.time()+MAX_SECONDS,
                       hints=bool(ctx.get('resume') and ctx.get('handoff')))
        first = root/'request.part'   # written whole, then put in place: a stop half way leaves no cut record
        first.write_text(json.dumps(request),encoding='utf-8')
        put(first, root/'request.json')
        with (root/'worker.log').open('wb') as log:
            process = subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),str(root)],
                                       cwd=work,stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                                       creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        request.update(pid=process.pid,identity=identity(process.pid))
        # worker 只要参数；补写进程身份以后才把任务编号交出去，别的提交由文件锁一个个来。
        temp = root/'request.part'
        temp.write_text(json.dumps(request),encoding='utf-8')
        put(temp, root/'request.json')
        ACTIVE[job] = process
    if callable(ctx.get('emit')):
        ctx['emit']('started',job=job,pid=process.pid)
    return fetch(job,work,scratch,wait,ctx.get('emit'),ctx)


def readable(error):
    """look 自己说给模型听的错（LookError 和它的子类、参数写错的 ValueError）：原话就能照着改，不用去翻 worker.log。"""
    return isinstance(error, ValueError) or any(c.__name__ == 'LookError' for c in type(error).__mro__)


def worker(root):
    root = Path(root)
    main = request = None
    evidence, hints = {}, {}

    def hint(kind, path):
        mark = uuid.uuid4().hex
        hints[mark] = kind, path
        return mark
    try:
        package = '_creator_look_worker'
        folder = Path(__file__).resolve().parent
        spec = importlib.util.spec_from_file_location(package,folder/'__init__.py',submodule_search_locations=[str(folder)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[package] = module
        spec.loader.exec_module(module)
        global __package__
        __package__ = package
        from . import main
        request = json.loads((root/'request.json').read_text(encoding='utf-8'))
        def collect(kind, **fields):
            if kind == 'evidence':
                evidence.update(fields)
        request['ctx']['emit'] = collect
        if request.get('hints'):
            request['ctx'].update(resume=lambda plugin, action, *args, files: hint('view', (action, args, files)),
                                  handoff=lambda plugin, action, end, path, files: hint('index', path))
        text,code = main.execute(request['args'],request['ctx'],background=True,
                                 deadline=time.monotonic()+max(0,request['expires']-time.time()-FINISH))
    except Exception as error:
        import traceback
        traceback.print_exc()
        if readable(error) and main is not None:   # look ocr 的人话报错原来被盖成「请读 worker.log」，模型要多翻几轮
            work = ((request or {}).get('ctx') or {}).get('work')
            text,code = json.dumps(dict(ok=False,error=main.scrub(error,work)+' 请用 look help 看写法。'),ensure_ascii=False),1
        else:
            last = traceback.format_exc().strip().splitlines()[-1:] or ['']
            work = ((request or {}).get('ctx') or {}).get('work')
            said = main.scrub(last[0], work) if main is not None else last[0]
            text,code = f'后台取证失败（{said[:300]}）。检查文件和媒体程序后重新提交；还是这样就换一种写法，回话里照实说。',1
    temp = root/'response.part'
    temp.write_text(json.dumps(dict(text=text,code=code,evidence=evidence,hints={m:v for m,v in hints.items() if m in text}),ensure_ascii=False),encoding='utf-8')
    put(temp, root/'response.json')


if __name__ == '__main__':
    worker(sys.argv[1])
