"""Talking to a service that has a command line printing JSON (the cli-json way), and seeing one job through to files in the project.

`push` is what wait.py runs: send once, wait, download, record. Sending happens at most once per job: a marker file is taken
before the paid command runs. A job is 'failed' only when the service said it was not made; `charged` says whether there is a
stated basis that nothing was charged ('no') or not ('unknown'). Anything else after sending is 'unknown': the service answered
with an error nothing proves harmless (`heard` = 'error'), or no answer came (`heard` = 'none'). Neither an unknown job nor a
failed one without that basis is ever resent by the software, and both keep holding their content.
"""
import contextlib
import http.client
import ipaddress
import json
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import store, web

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
NPM_SHIM = re.compile(r'"%dp0%\\(node_modules\\[^"]+?\.js)"')   # the form npm writes for a package's command on Windows
GENERIC = [(r'(?i)timed? ?out|timeout', '对方太久没回应。'),
           (r'(?i)\b(401|403)\b|unauthori[sz]ed|forbidden', '对方说没有权限：多半是没登录、登录过期或密钥不对。'),
           (r'(?i)\b429\b|rate.?limit', '对方说请求太频繁，过一会儿再试。')]
TYPES = {'image/png': '.png', 'image/jpeg': '.jpg', 'image/webp': '.webp', 'video/mp4': '.mp4', 'audio/mpeg': '.mp3', 'audio/wav': '.wav'}
NO_FILE = '对方报了完成，但还没给出结果地址'
RETRY = (1, 3)   # seconds before the second and the third try of a result download that failed
GIVE_UP = 24 * 3600   # a result address not downloaded within a day of sending is dropped (such addresses expire)
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024   # one result larger than this is refused (it would fill the disk)
DEFAULT_DOWNLOAD_BUDGET = 600   # seconds one download may take in all, even while a trickle keeps arriving
ANSWER_LEASE = 10.0   # seconds answers read holding the answers lock still count; well under the 30 s the host waits before it writes anyway


class Failed(Exception):
    """Something the service or the machine said no to; the text is already in plain words."""


class TreeBoundError(OSError):
    """A command was started but could not be put in its job object: it and what it started were ended at once, yet it ran for a moment."""


class _Tree:
    """Every process a command starts, held in one Windows job object (closing it ends them all), or in one process group elsewhere:
    when the command runs out of time its children go with it. Standard library only (ctypes); no other program is started."""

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
        if handle is None:   # a stand-in for a process (tests): there is no real process to hold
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
            try:   # never left to run without the bound: the command and everything it started meanwhile are ended
                proc.kill()
                self.strays(True)
                proc.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
            raise TreeBoundError('无法建立子进程作业边界')
        self.job = job
        self.strays(False)

    def strays(self, end):
        """Every process under the command (children, theirs, and on down) started before it was put in the job: put in the job, or
        ended (`end`, or when there is no job). Only one born after the command and still the program the process list names is
        touched, so an older one, or another whose number was reused, is never. A child whose parent already left cannot be traced."""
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
            if mine is None:   # nothing to tell the command's own from older processes: nothing is listed or touched
                return
            snap, rows = k.CreateToolhelp32Snapshot(2, 0), []   # TH32CS_SNAPPROCESS: read only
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
            while todo:   # the whole tree under the command, not only its own children
                parent = todo.pop()
                for pid, ppid, exe in rows:
                    if ppid == parent and pid != self.proc.pid and pid not in found:
                        found[pid] = exe
                        todo.append(pid)
            for pid, exe in found.items():
                h = k.OpenProcess(0x0001 | 0x0100 | 0x1000, False, pid)   # terminate, set quota, query
                if not h:
                    continue
                try:
                    if (born(h) or 0) >= mine and named(h, exe) and (end or not self.job or not k.AssignProcessToJobObject(self.job, h)):
                        k.TerminateProcess(h, 1)
                finally:
                    k.CloseHandle(h)
        except (OSError, ctypes.ArgumentError):
            pass   # the job itself still holds the command and everything started after it went in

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
            self.k.CloseHandle(self.job)   # anything of the command still running ends here
            self.job = None
        elif sys.platform == 'darwin' and self.proc.returncode is not None:   # the same on macOS: what the command left in its process group ends with it
            try:
                os.killpg(self.proc.pid, 9)
            except OSError:
                pass


def run_tree(line, timeout, cwd=None):
    """Run a command with its whole process tree bounded by `timeout`: (exit code, stdout bytes, stderr bytes). Its output goes to
    two unnamed temporary files, never pipes, so nothing a child that escaped still holds can keep this waiting. On time out every
    process it started is ended, the command itself is waited for at most two seconds, and subprocess.TimeoutExpired is raised.
    OSError when the command cannot be bounded (it is ended at once)."""
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(line, stdin=subprocess.DEVNULL, stdout=out, stderr=err, creationflags=HIDE, cwd=cwd,
                                **({} if os.name == 'nt' else dict(start_new_session=True)))
        tree = _Tree(proc)
        try:
            proc.wait(timeout=timeout)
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
        out.seek(0)
        err.seek(0)
        return proc.returncode, out.read(), err.read()


def program(names, path_has=None):
    """argv start for the first of `names` found on PATH whose real file path contains `path_has`, or None. An npm command on
    Windows is a .cmd that hands its arguments to cmd.exe, which cuts them at a line break and expands %; such a shim is skipped
    and its script run with node directly."""
    for name in names:
        found = shutil.which(name)
        if not found:
            continue
        start = [found]
        if found.lower().endswith(('.cmd', '.bat')):
            shim = NPM_SHIM.search(Path(found).read_text(encoding='utf-8', errors='replace'))
            node = Path(found).with_name('node.exe') if Path(found).with_name('node.exe').is_file() else shutil.which('node')
            if shim and node:
                start = [str(node), str(Path(found).parent / shim.group(1))]
        if not path_has or path_has.lower() in str(Path(start[-1]).resolve()).replace('\\', '/').lower():
            return start
    return None


def start_of(desc):
    return program(desc['detect']['command'], desc['detect'].get('path_has'))


def command_line(start, args):
    """What to start. A .cmd or .bat goes through cmd.exe, which ends the command at a line break, expands %, and splits on & |
    < > outside quotes: line breaks become spaces, every argument is put in double quotes, and % or " are refused rather than
    silently changed."""
    if not start[0].lower().endswith(('.cmd', '.bat')):
        return start + args
    flat = [' '.join(a.splitlines()) for a in start + args]
    if any('%' in a or '"' in a for a in flat):
        raise Failed('这家的命令要经过 Windows 的 cmd 转一道，提示词里的 % 和英文双引号会被改掉。请换成别的写法（比如「百分之」、中文引号）再报价。')
    return ' '.join(f'"{a}"' for a in flat)


def say(desc, text):
    """A service's own error words, turned into what to tell the user; the original is kept short at the end, secrets blanked."""
    for row in desc.get('errors') or []:
        found = re.search(row['match'], text)
        if found:
            return store.scrub(row['say'].format(**{k: v.strip() for k, v in found.groupdict().items() if v}))
    for pattern, words in GENERIC:
        if re.search(pattern, text):
            return words
    return store.scrub(f'{desc.get("title", "服务")} 报错，原话：' + ' '.join(text.split())[-300:])


def safe_error(desc, text):
    """The basis, when an error is one the description says the service gives before taking the job (nothing made or charged); else None."""
    return next((row['basis'] for row in desc.get('errors') or [] if row.get('safe') and re.search(row['match'], text)), None)


def failed_or_unknown(job, desc, text, why):
    """A job the service answered with an error: failed and not charged only with a stated basis, unknown otherwise."""
    basis = safe_error(desc, text)
    job.update(state='failed', charged='no', charged_why=basis, why=why) if basis else job.update(state='unknown', heard='error', why=why)


def line_of(desc, key, values):
    """What to start for one of the service's commands (cli[key]). Failed when it cannot run as written; nothing is run here."""
    start = start_of(desc)
    if not start:
        raise Failed(f'这台电脑上找不到 {desc["title"]} 的命令。{store.hint(desc)}')
    args = []
    for part in desc['cli'][key]:
        if part == '{params}':
            args += [x for k, v in values['params'].items() for x in (f'--{k}', str(v))] + ['--prompt', values['prompt']]
        elif part == '{refs}':
            args += [x for r in values['refs'] for x in (desc['cli'].get('ref_flag', '--image'), r['path'])]
        else:
            args.append(part.format(**{k: v for k, v in values.items() if isinstance(v, str)}))
    return command_line(start, args)


def call(desc, key, values, timeout=90, line=None):
    """Run one of the service's commands (cli[key]) and return its JSON. `line`: what to start, made and checked before (then the
    command is not looked up again)."""
    line = line_of(desc, key, values) if line is None else line
    try:
        code, out, err = run_tree(line, timeout, cwd=values.get('cwd'))
    except subprocess.TimeoutExpired:
        raise TimeoutError(f'{desc["title"]} 的命令 {timeout} 秒没有返回')
    out, err = (out or b'').decode('utf-8', 'replace'), (err or b'').decode('utf-8', 'replace')
    if code:
        raise Failed(json.dumps(dict(code=code, text=(err + '\n' + out).strip()), ensure_ascii=False))
    try:
        return json.loads(out)
    except ValueError:
        raise Failed(json.dumps(dict(code=0, text='返回的不是 JSON：' + out[:200]), ensure_ascii=False))


def failure_text(desc, error):
    """Plain words for any error on the way, secrets blanked."""
    try:
        return say(desc, json.loads(str(error))['text'])
    except (ValueError, KeyError, TypeError):
        return store.scrub(error)


def quote(desc, values):
    """(amount or None, how it was found) without creating anything."""
    if desc.get('quote') != 'service' or 'cost' not in desc.get('cli', {}):
        return None, '这家没有报价接口'
    try:
        got = call(desc, 'cost', dict(values, refs=[]))
    except Failed as error:
        raise Failed(failure_text(desc, error))
    amount = got.get(desc['cli'].get('cost_field', 'credits')) if isinstance(got, dict) else None
    return (float(amount), '这家的报价') if store._num(amount) else (None, '这家的报价没有给出数字')


def rows_of(got):
    """The rows of a list answer: a list, or the first list under a key."""
    if isinstance(got, list):
        return got
    return next((v for v in got.values() if isinstance(v, list)), []) if isinstance(got, dict) else []


def ids(desc, got):
    """The service's job ids from whatever shape a submit answer has: one job, a list, or a list under a key."""
    field = desc['cli']['job_field']
    if isinstance(got, dict) and got.get(field):
        return [str(got[field])]
    return [str(r[field]) for r in rows_of(got) if isinstance(r, dict) and r.get(field)]


def path_of(work, job):
    if not store.JOB_ID.fullmatch(str(job.get('id'))):
        raise store.UnsafePath(f'任务号 {str(job.get("id"))[:40]} 不是软件给的样子，没有处理。')
    return store.folder(work, '.gen', 'jobs', f'{job["id"]}.json')


def take_send(work, job):
    """True for the one caller that may send this job; everyone after finds the marker and does not send again."""
    marker = path_of(work, job).with_name(f'{job["id"]}.sent')
    try:
        os.close(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        return True
    except FileExistsError:
        return False


def charge_words(job):
    if job.get('unsent'):
        return '什么都没发出去，没花钱。'
    if job.get('charged') == 'yes':
        return f'图已经做出来了，按已经扣了{job["unit"]}算。'
    if job.get('charged') == 'no':
        return f'这种情况不扣费，依据：{job.get("charged_why") or "没写"}（以它后台为准）。'
    return f'扣没扣{job["unit"]}不知道。'


def unsure(job):
    """What happened to a job whose outcome is not known, in the words used everywhere."""
    why = job.get('why') or '原因不明'
    who = '对方回了错误' if job.get('protocol') in web.HTTP else '它的命令报了错'
    head = dict(error=f'{who}（{why}），但这种错拿不出凭据证明对方没建单', none=f'发出去以后没拿到对方的答复（{why}）').get(job.get('heard'), why)
    return f'{head}，所以算结果不明，可能已经扣了{job["unit"]}，软件不会替它重发。'


def next_step(job):
    """The one way on from an unknown job, or a failed one without proof that nothing was charged: the same words everywhere."""
    def again(before):
        return (f'用 ask owner 问用户，问题末尾带上{store.TAG.format(job["quote"])}就行，卡上的字由软件写，会说清上一单{before}；'
                f'用户在窗口里答复同意后跑 gen submit {job["quote"]} --again。')
    if job.get('charged') == 'yes':
        return f'下一步：要再出，{again("已经扣了" + job["unit"] + "、图取不回来")}'
    if job.get('protocol') in web.HTTP:   # these services hand the picture over in the answer and keep no copy to download
        return (f'下一步：接口类的服务一般把图直接放在答复里、后台不留图，这一单扣了费多半也取不回。请用户看 {job["title"]} 的用量或账单页'
                f'判断扣没扣；它的后台真能下载到这张图的话，下载后跑 gen keep {job["id"]} 文件路径。要再出：{again("扣没扣" + job["unit"] + "不知道")}')
    return (f'下一步：请用户去 {job["title"]} 的后台看有没有这一单。有：让用户把对方任务号告诉你，跑 gen keep {job["id"]} --task 对方任务号，'
            f'把结果收进来。没有、还要再出：{again("扣没扣" + job["unit"] + "不知道")}')


def unsent(work, job, why):
    """The job ends here before anything went out: failed, nothing charged, its no-ask amount given back."""
    job.update(state='failed', charged='no', unsent=True, why=why)
    store.save(path_of(work, job), job)
    store.release(work, job)
    return why


def refuse(work, job, why):
    """A job that may not go. One the trusted record says went out once already is unknown, never called free ('' then: the
    waiter tells it as unknown); any other ends unsent and gives its amount back."""
    if (store.trusted_job(work, job['id']) or {}).get('consumed'):
        job.update(state='unknown', heard='none', why=why)
        store.save(path_of(work, job), job)
        return ''
    return unsent(work, job, why)


def send(work, job, desc):
    """Send once. Returns why nothing was sent (nothing went out, nothing was spent), or '' when it was sent, now or before. The
    references sent are the copies taken when the job was registered, checked byte for byte, never the files they came from: an
    upload uses the very bytes checked, a command reads copies held open from their check until it ends, so none can change meanwhile.
    Everything that can be got ready is got ready first, the command to start included (it is not looked up again); the last look
    at the approval (a later no, the day's amounts) and taking the one right to send are a single step holding the user's lock and
    the lock the host takes to write down an answer: a no recorded before that step stops it, one after it is too late.
    store.Busy when another is handing in a job right now (nothing sent)."""
    trusted = store.trusted_job(work, job['id']) or {}
    refs = trusted.get('refs') or []
    values = dict(model=job['model'], prompt=job['prompt'], params=job['params'], cwd=str(work),
                  refs=[dict(path=r.get('snap') or '', sha256=r.get('sha256')) for r in refs])
    if not (web.key(desc) if desc['protocol'] in web.HTTP else start_of(desc)):
        return f'{store.hint(desc)} 接上以后把同一条 later 命令再跑一次。'
    if len(refs) != len(job['refs']):
        return refuse(work, job, '登记时存下的参考图和这一单对不上，软件不提交。')
    raw = line = None
    spoiled = '登记时存下的参考图被改过或不见了，软件不提交。'
    with contextlib.ExitStack() as held:
        try:
            if desc['protocol'] in web.HTTP:
                raw = [(r.get('name') or 'ref.png', store.snapshot_bytes(work, r)) for r in refs]   # read once; the upload uses these very bytes
            else:
                for r in refs:
                    held.enter_context(store.pin_snapshot(work, r))   # held until the command has ended
        except store.UnsafePicture as exc:
            return refuse(work, job, str(exc))
        except (store.Changed, store.UnsafePath, OSError):
            return refuse(work, job, spoiled)
        if raw is None:
            try:
                line = line_of(desc, 'submit', values)
            except Failed as error:   # it could never be sent as written: the job ends here and does not hold its content
                return refuse(work, job, str(error))
        return deliver(work, job, desc, values, raw, line)


def deliver(work, job, desc, values, raw, line):
    """The last look and the one right to send, then sending (see send)."""
    why = gone = ''
    go = False
    with store.locked_user(store.BUDGET_LOCK):   # the day's amounts are shared by every project
        why = store.cleared(work, job)   # the slow part (every project's records, the day's book) runs before the answers lock
        with store.locked_answers(work) if not why else contextlib.nullcontext():
            t0 = time.monotonic()   # the host waits at most 30 s for this lock: what is read holding it counts for ANSWER_LEASE only
            why = why or store.answers_ok(work, job)
            if not why and time.monotonic() - t0 >= ANSWER_LEASE:
                raise store.Busy('answers.lock')
            go = not why and take_send(work, job)
            if go:   # read once more with the mark taken: a no that came meanwhile, or a hold past the lease, gives the mark back
                late, expired = store.answers_ok(work, job), time.monotonic() - t0 >= ANSWER_LEASE
                if late or expired:
                    try:
                        path_of(work, job).with_name(f'{job["id"]}.sent').unlink()
                    except OSError:
                        job.update(state='unknown', heard='none', why='写入发送记录前核对答复变化且发送标记未撤回，请人工核对')
                        store.save(path_of(work, job), job)
                        return ''
                    if not late:
                        raise store.Busy('answers.lock')
                    why, go = late, False
            if go:
                try:
                    if not store.consume(work, job):
                        go, why = False, '没能确认这一单还没交过，可能已经扣费。先查原单，确实要再出一版就重新问用户。'
                except (OSError, store.UnsafePath):   # nothing went out yet: the right to send is given back, or the job is told as unknown
                    try:
                        path_of(work, job).with_name(f'{job["id"]}.sent').unlink()
                        go, gone = False, '写入发送记录失败，这一单没有提交、没花钱。请用户检查用户文件夹后再试。'
                    except OSError:
                        job.update(state='unknown', heard='none', why='写入发送记录失败且发送标记未撤回，无法确认是否提交，请人工核对')
                        store.save(path_of(work, job), job)
                        return ''
            elif not why and job.get('state') == 'queued':   # the marker was there: one before took the right to send and was cut short
                job.update(state='unknown', heard='none', why='上一次发送在领取发送权后中断，可能已提交')
                store.save(path_of(work, job), job)
    if gone:
        return unsent(work, job, gone)
    if why:
        return refuse(work, job, why)
    if not go:
        return ''
    job.update(state='sending', sent_at=time.time())
    store.save(path_of(work, job), job)
    if desc['protocol'] in web.HTTP:
        send_http(work, job, desc, raw)
    else:
        try:
            got = call(desc, 'submit', values, timeout=desc['cli'].get('submit_timeout', 600), line=line)   # local references are uploaded inside this one command
            job['remote'] = ids(desc, got)
            job.update(state='pending') if job['remote'] else job.update(state='unknown', heard='empty', why='对方回了话，但里面没有任务号')
        except Failed as error:
            failed_or_unknown(job, desc, str(error), failure_text(desc, error))
        except (TimeoutError, OSError) as error:
            job.update(state='unknown', heard='none', why=store.scrub(error))
        store.save(path_of(work, job), job)
    store.note(work, job['id'], 'sent', job=job['id'])
    return ''


def send_http(work, job, desc, refs=None):
    """One request that comes back with the pictures. Only an error the description marks safe means nothing was made; any
    other error, or an answer without a picture, is unknown. A picture given as an address that will not download is kept as
    an address in the job file (nowhere else) and tried again on the next run. `refs`: [(name, bytes)] already checked."""
    try:
        made = web.make(desc, job, trusted_refs=refs or [])
    except web.Answered as error:
        made = failed_or_unknown(job, desc, str(error), say(desc, str(error)))
    except ValueError as error:   # an answer came but could not be read (not JSON, a picture that does not decode)
        made = job.update(state='unknown', heard='empty', why=web.hide(desc, f'对方回了话，但读不懂（{type(error).__name__}: {error}）')[:300])
    except web.BROKEN as error:
        made = job.update(state='unknown', heard='none', why=web.hide(desc, f'{type(error).__name__}: {error}')[:300])
    if made == []:
        job.update(state='unknown', heard='empty', why='对方回了话，但里面没有图片：可能被它的审核拦了，也可能已经扣了费')
    for data, suffix in made or []:
        if isinstance(data, str):
            job.setdefault('urls', []).append(data)
        else:
            with staging(work):
                temp, sink = incoming(work, job['id'])
                with sink:
                    sink.write(data)
                store.keep(work, job, temp, suffix, dict(服务=job['title']))
    if made:
        job['state'] = 'pending' if job.get('urls') else 'done'
    store.save(path_of(work, job), job)   # addresses are fetched by the waiting loop, a few tries each


def incoming(work, tag):
    """(path, open file) of a new temporary file in 生成/.gen/incoming/, created exclusively (see store.fresh_temp)."""
    place = store.folder(work, '.gen', 'incoming')
    with store.pin_dir(place):
        return store.fresh_temp(store.folder(work, '.gen', 'incoming', str(tag)))   # checked again now that the folder exists


def staging(work):
    """生成/.gen/incoming/ held as itself (store.pin_dir) from the moment a temporary file is made there until store.keep has moved
    it into place: nobody renames or swaps the folder in between. Holding it again inside (incoming, keep) is allowed."""
    return store.pin_dir(store.folder(work, '.gen', 'incoming'))


def fetch_left(work, job, job_file):
    """Download the pictures a service gave as addresses, a few tries each; the job is done when none is left. An address (it may
    carry an access signature) stays in the job file only until it is downloaded or given up on after a day."""
    if time.time() - job.get('sent_at', time.time()) > GIVE_UP:
        job.pop('urls')
        job.update(state='failed', charged='yes', why='图做好了，但下载地址一天内一直没下成，已经放弃（这种地址多半已经过期），这张图取不回来')
        return store.save(job_file, job)
    for url in list(job['urls']):
        with staging(work):
            for pause in (0,) + RETRY:
                time.sleep(pause)
                try:
                    temp, suffix = fetch(work, url)
                    break
                except (Failed, TimeoutError) as error:
                    job['why'] = f'图做好了，但{error}，下次接着下'
            else:
                break
            store.keep(work, job, temp, suffix, dict(服务=job['title'], 网址=store.safe_url(url)))
        job['urls'].remove(url)
        store.save(job_file, job)
    if not job['urls']:
        job.pop('urls')
        job.update(state='done', why='')
    store.save(job_file, job)


def fetch(work, url, budget=None, max_bytes=None):
    """Download a result to a temporary file inside 生成/, a block at a time (videos are large): (path, suffix). Gives up with
    TimeoutError when the whole download takes longer than `budget` seconds (DEFAULT_DOWNLOAD_BUDGET when not given; the plugin
    itself must answer in two minutes), and with Failed past `max_bytes` (MAX_DOWNLOAD_BYTES), told in advance or counted as it
    comes. Nothing is left behind when it fails."""
    limit_bytes = MAX_DOWNLOAD_BYTES if max_bytes is None else max_bytes
    limit_time = DEFAULT_DOWNLOAD_BUDGET if budget is None else budget
    if urllib.parse.urlparse(url).scheme not in ('http', 'https'):
        raise Failed(f'结果地址不是网址：{store.safe_url(url)[:80]}')
    late = f'{limit_time:g} 秒没下载完'
    if limit_time <= 0:
        raise TimeoutError(late)
    deadline = time.monotonic() + limit_time   # not moved by a change of the clock; every wait on the way is cut to what is left

    def left():
        return min(120, max(0.05, deadline - time.monotonic()))
    temp, out = incoming(work, os.getpid())
    too_big = f'结果文件超过 {limit_bytes / 1024 ** 2:g}MB，太大了，没有下载。请用户自己去服务的后台下载，再用 keep 收进来'
    try:
        with out, opened(url, deadline, late) as answer:
            sock = getattr(getattr(getattr(answer, 'fp', None), 'raw', None), '_sock', None)
            watchdog = threading.Timer(max(0.01, deadline - time.monotonic()), shut, (answer, sock))   # a read blocked past the time is cut
            watchdog.daemon = True
            watchdog.start()
            try:
                kind, size, got = answer.headers.get_content_type(), answer.headers.get('Content-Length'), 0
                if size and size.isdigit() and int(size) > limit_bytes:
                    raise Failed(too_big)
                read = getattr(answer, 'read1', answer.read)   # whatever has arrived, so a slow trickle still meets the clock
                while True:
                    if hasattr(sock, 'settimeout'):
                        try:
                            sock.settimeout(left())
                        except OSError:   # 对方发完、连接已被 http.client 关掉（Windows 上是 WinError 10038）：剩下的是缓冲里的，照常读完
                            pass
                    block = read(1 << 20)
                    if time.monotonic() > deadline:
                        raise TimeoutError(late)
                    if not block:
                        break
                    if got + len(block) > limit_bytes:   # refused before it is written: the disk never holds more than the limit
                        raise Failed(too_big)
                    out.write(block)
                    got += len(block)
                if size and size.isdigit() and got != int(size):
                    raise ValueError(f'下载不完整（收到 {got} 字节，对方说有 {size}）')
            finally:
                watchdog.cancel()
        if time.monotonic() > deadline:   # written and closed, but past the time all the same
            raise TimeoutError(late)
    except BaseException as error:
        temp.unlink(missing_ok=True)
        if isinstance(error, (TimeoutError, OSError, ValueError)) and time.monotonic() >= deadline:
            raise TimeoutError(late) from None
        if isinstance(error, TimeoutError) or not isinstance(error, web.BROKEN):
            raise
        raise Failed(f'下载没成（{store.scrub(error) or type(error).__name__}）') from None   # every broken download: one kind of error
    suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    return temp, suffix if re.fullmatch(r'\.[a-z0-9]{2,5}', suffix) else TYPES.get(kind, '.bin')


LOCAL_SUFFIX = ('.localhost', '.local', '.internal', '.lan', '.home.arpa', '.intranet', '.corp', '.home', '.localdomain')
FAKE_IP = ipaddress.ip_network('198.18.0.0/15')   # a proxy on this machine answers every public name with one of these and connects for us
NAT64 = ipaddress.ip_network('64:ff9b::/96')


def resolve(host, port):
    return sorted({info[4][0].split('%')[0] for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})


def _literal(host):
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        pass
    try:
        return ipaddress.ip_address(socket.inet_aton(host))   # 2130706433, 127.1, 0x7f.1: the old ways of writing an address
    except (OSError, ValueError):
        return None


def _blocked(ip, named):
    ip = ipaddress.ip_address(ip)
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    if ip.version == 6 and ip in NAT64:
        ip = ipaddress.IPv4Address(ip.packed[-4:])
    if named and ip in FAKE_IP:
        return False
    if ip.is_loopback and store.fake_only():   # a test or self-check run has stand-in servers here and reaches nothing real (keep takes only test-double services then)
        return False
    return not ip.is_global or ip.is_multicast


def addresses(host, port):
    """The addresses a download from `host` may connect to: every one public (a name that is only local, or that resolves to this
    machine, a private network or a link-local address, is refused with Failed). The connection is made to exactly these, so the
    name is not looked up again between the check and the connection."""
    name = host.strip('[]').rstrip('.').lower()
    literal = _literal(name)
    if literal is None and ('.' not in name or name == 'localhost' or name.endswith(LOCAL_SUFFIX)):
        raise Failed('结果地址指向本机或内网，不去取。请用户自己去服务的后台下载，再用 keep 收进来')
    try:
        found = [str(literal)] if literal is not None else resolve(name, port)
    except (OSError, UnicodeError):
        raise Failed('找不到结果地址的主机，可能写错了，或者这台电脑没联网') from None
    if not found or any(_blocked(ip, literal is None) for ip in found):
        raise Failed('结果地址指向本机或内网，不去取。请用户自己去服务的后台下载，再用 keep 收进来')
    return found


def _guarded(address, timeout=None, source_address=None):
    host, port = address
    last = None
    for ip in addresses(host, port):
        try:
            return socket.create_connection((ip, port), timeout)
        except OSError as error:
            last = error
    raise last or OSError('连不上')


class _Http(http.client.HTTPConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _guarded


class _Https(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _guarded


class _HttpHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_Http, req)


class _HttpsHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_Https, req)


class _Hop(urllib.request.HTTPRedirectHandler):
    """Every redirect is looked at again before it is followed: only http(s), only a public place."""
    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
            raise Failed('结果地址跳到了不是网址的地方，不去取')
        try:
            addresses(parts.hostname, parts.port or (443 if parts.scheme.lower() == 'https' else 80))
        except ValueError:
            raise Failed('结果地址跳转后的端口不对，不去取') from None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener():
    opener = urllib.request.OpenerDirector()
    for handler in (_HttpHandler(), _HttpsHandler(), _Hop(), urllib.request.HTTPErrorProcessor(), urllib.request.HTTPDefaultErrorHandler()):
        opener.add_handler(handler)   # no proxy handler and no file or ftp handler: what is connected to is the address that was checked
    return opener


OPENER = _opener()


def opened(url, deadline, late):
    """urllib's answer for `url`, opened in a thread of its own and waited for only until `deadline` (name lookup, redirects and
    headers included): TimeoutError(late) past it, and an answer that comes later is closed unread."""
    box, given_up = queue.Queue(), threading.Event()

    def opening():
        try:
            answer, error = OPENER.open(url, timeout=min(120, max(0.05, deadline - time.monotonic()))), None
        except BaseException as caught:
            answer, error = None, caught
        box.put((answer, error))
        if given_up.is_set():
            shut(answer, None)
    threading.Thread(target=opening, daemon=True).start()
    try:
        answer, error = box.get(timeout=max(0.0, deadline - time.monotonic()))
    except queue.Empty:
        given_up.set()
        with contextlib.suppress(queue.Empty):   # it came in the very instant the wait ended
            shut(box.get_nowait()[0], None)
        raise TimeoutError(late) from None
    if error is not None:
        raise error
    if time.monotonic() >= deadline:
        shut(answer, None)
        raise TimeoutError(late)
    return answer


def shut(answer, sock):
    """Cut a download whose time is up: a read blocked on the connection returns at once."""
    with contextlib.suppress(Exception):
        sock is not None and sock.shutdown(socket.SHUT_RDWR)
    with contextlib.suppress(Exception):
        answer is not None and answer.close()


def collect(work, job, job_file, sources, budget=None):
    """Bring results (addresses or local files) into the project one by one, saving the job after each, so a failure halfway
    leaves the ones already in. '' when all came in, else why the next one did not. A download over `budget` raises TimeoutError."""
    end = time.time() + budget if budget else None
    for source in sources:
        with contextlib.ExitStack() as held:
            try:
                held.enter_context(staging(work))   # a folder that cannot be held is told like any other failure here
                if urllib.parse.urlparse(source).scheme in ('http', 'https'):
                    if end and time.time() >= end:
                        raise TimeoutError('时限用完了')
                    temp, suffix = fetch(work, source, budget=end - time.time() if end else None)
                    origin = dict(网址=store.safe_url(source))
                else:
                    path = Path(work) / source if not Path(source).is_absolute() else Path(source)
                    if not path.is_file():
                        return f'没有这个文件：{source}'
                    root, real = Path(os.path.abspath(work)).resolve(), path.resolve()
                    if root not in real.parents or any(part.startswith('.') for part in real.relative_to(root).parts):
                        return f'{source} 在项目文件夹外面，或在 .creator 这类内部文件夹里，不收。请用户把结果文件放进项目的普通文件夹再 keep'
                    suffix, origin = path.suffix, dict(文件=path.name)
                    temp, sink = incoming(work, os.getpid())
                    try:
                        with open(path, 'rb') as source_file, sink:
                            shutil.copyfileobj(source_file, sink, 1 << 20)
                    except BaseException:
                        temp.unlink(missing_ok=True)
                        raise
                store.keep(work, job, temp, suffix, origin)
            except TimeoutError:
                raise
            except (Failed, OSError, store.UnsafePath) as error:   # the ones already in are told, so only the rest is tried again
                return store.scrub(error) or type(error).__name__
        store.save(job_file, job)
    return ''


def similar(theirs, ours):
    """Whether the prompt a service's record shows can be ours: one starts the other (a service may shorten or add to it)."""
    theirs, ours = ' '.join(theirs.split())[:40], ' '.join(ours.split())[:40]
    return theirs.startswith(ours) or ours.startswith(theirs)


def look(work, job, desc):
    """One status check for every remote id; downloads finished results. True when the job is over (done or failed)."""
    cli, over = desc['cli'], True
    for remote in list(job['remote']):
        if remote in job.get('fetched', []):
            continue
        got = call(desc, 'status', dict(job=remote))
        status = str(got.get(cli['status_field'], '')).lower() if isinstance(got, dict) else ''
        said = (got.get('params') or {}).get('prompt') if isinstance(got, dict) and isinstance(got.get('params'), dict) else None
        if remote == job.get('claimed') and isinstance(said, str) and not similar(said, job['prompt']):
            job['remote'].remove(remote)
            job.update(state='unknown', heard='claim', claimed='', why=f'用户给的对方任务号 {remote} 那一单的提示词和这一单不一样，没有收它的结果，请用户再核对任务号')
            return True
        if status in cli['done']:
            fields = [f for f in cli['result_fields'] if isinstance(got.get(f), str) and got[f]]
            if not fields:
                job['why'], over = NO_FILE, False
                continue
            for field in [f for f in fields if f'{remote} {f}' not in job.get('got', [])]:   # one already in is not taken twice
                with staging(work):
                    temp, suffix = fetch(work, got[field])
                    store.keep(work, job, temp, suffix, dict(网址=store.safe_url(got[field])))
                job.setdefault('got', []).append(f'{remote} {field}')
            job.setdefault('fetched', []).append(remote)
        elif status in cli['failed']:
            free = status in cli.get('not_charged', [])
            job.update(state='failed', charged='no' if free else 'unknown', charged_why=f'{desc["title"]} 的计费说明写明以 {status} 结束不扣费' if free else None,
                       why=say(desc, json.dumps(got, ensure_ascii=False)))
            return True
        else:
            over = False
    if over:
        job.update(state='done', why='')
    return over


def push(work, job_file, every=5, patience=1200):
    """Send (once), wait, download, record. Returns the plain-words outcome and an exit code. The service description is looked
    up again by name from the trusted places, never taken from the job file."""
    work, job_file = Path(work), own_job(work, job_file)
    try:   # the job is read once, holding its lock, and the service is chosen from that same reading
        with store.locked(work, f'{job_file.stem}.lock', wait=0):
            job = store.load(job_file)
            if not job or job.get('id') != job_file.stem:
                return '找不到这个任务文件。', 1
            desc = store.services(work)[0].get(job.get('service'))
            if not desc or desc['protocol'] == 'mcp':
                return f'找不到服务 {job.get("service")} 能由软件提交的描述（只认软件自带的和用户环境变量 {store.OWN} 指的文件夹里的），没有提交。', 1
            return watch(work, job_file, job, desc, every, patience)
    except store.Busy:
        return f'另一个等待脚本正在处理任务 {job_file.stem}，这一条不用再跑，等那一个跑完。', 1


def watch(work, job_file, job, desc, every, patience):
    before = job['state']
    if job['state'] == 'sending' or (job['state'] == 'queued' and store.folder(work, '.gen', 'jobs', f'{job["id"]}.sent').exists()):
        job.update(state='unknown', heard='none', why='上一次发送中途被打断')   # a waiter was stopped in the middle of sending
        store.save(job_file, job)
    if job['state'] == 'queued':
        try:   # the approval looked up again in the host's records and the user's folder, never trusted from the job file
            why = send(work, job, desc)
        except store.Busy:
            return f'另一位同伴正在交单，任务 {job["id"]} 还没提交、没花钱。过一会儿用 later 再跑同一条命令。', 1
        if why:
            return f'任务 {job["id"]} 没有提交：什么都没发出去，一分钱没花。{why}', 1
        job = store.load(job_file)
    end = time.time() + patience
    while job['state'] == 'pending' and time.time() < end:
        try:
            if 'urls' in job:
                fetch_left(work, job, job_file)
                break
            if look(work, job, desc):
                break
        except (Failed, OSError, TimeoutError) as error:   # a download over its time limit is tried again on the next run
            job['why'] = failure_text(desc, error)
        store.save(job_file, job)
        time.sleep(every)
    store.save(job_file, job)
    if job['state'] != before:
        if job['state'] == 'failed' and job.get('charged') == 'no':
            store.release(work, job)
        store.note(work, job['id'], job['state'], job=job['id'], files=job.get('files') or [], why=job.get('why') or '')
    return outcome(job)


def outcome(job):
    """What the waiter tells the AI at the end: (words, exit code)."""
    if job['state'] == 'done':
        return done_words(job), 0
    if job['state'] == 'failed':
        return f'任务 {job["id"]} {"没取回来" if job.get("charged") == "yes" else "没做成"}：{job.get("why")} {charge_words(job)}' + ('' if job.get('charged') == 'no' else next_step(job)), 1
    if job['state'] == 'pending':
        return f'任务 {job["id"]} 还没好（{job.get("why") or "对方还在做"}）。再用 later 跑一次同一条命令接着等，不会重复提交。', 1
    if job['state'] == 'unknown':
        return f'任务 {job["id"]}：{unsure(job)}{next_step(job)}', 1
    return f'任务 {job["id"]} 不归等待脚本管（现在的状态：{job["state"]}），用 gen status 看。', 1


def done_words(job):
    amount = (job.get('price') or {}).get('amount')
    cost = f'报价约 {amount:g} {job["unit"]}，实际扣了多少以 {job["title"]} 后台为准' if amount is not None else f'价钱没有报价，实际扣了多少看 {job["title"]} 后台'
    return f'任务 {job["id"]} 做好了，结果在：' + '、'.join(job.get('files') or []) + f'。{cost}。每个文件旁边的同名 .json 记着它的来历。'


def bring(work, job_file, urls):
    """`gen keep` for a result too big to download inside the plugin: download each URL into place, each within the default limits."""
    job_file = own_job(work, job_file)
    job = store.load(job_file)
    if not job or job.get('id') != job_file.stem:
        return '找不到这个任务文件。', 1
    if job.get('state') != 'handed':
        return f'任务 {job["id"]} 不是在等收结果的任务（现在的状态：{job.get("state")}），没有下载。', 1
    try:
        why = collect(work, job, job_file, urls)
    except TimeoutError as error:
        why = store.scrub(error)
    if why:
        return f'下载没成（{why}）。已经收进来的留着，任务还在等收结果，过一会儿用 later 再跑同一条命令。', 1
    job['state'] = 'done'
    store.save(Path(job_file), job)
    store.note(work, job['id'], 'kept', job=job['id'], files=job['files'])
    return f'收好了：{"、".join(job["files"])}。旁边的同名 .json 记着来历。', 0


def own_job(work, job_file):
    """The job file, once it is known to be one of this project's: a job name in <work>/生成/.gen/jobs/, reached without a link or
    junction on the way, whose real folder is the project's real jobs folder. UnsafePath otherwise (nothing is read or written)."""
    work, job_file = Path(work), Path(job_file)
    root = work.resolve()
    jobs_dir = store.fenced(root, '.gen', 'jobs').resolve()
    start = work if job_file.is_relative_to(work) else root if job_file.is_relative_to(root) else None
    if start is None or '..' in job_file.parts or job_file.suffix != '.json' or not store.JOB_ID.fullmatch(job_file.stem):
        raise store.UnsafePath('任务文件不在项目的 生成/.gen/jobs/ 里，或者名字不是软件给的样子，没有处理。')
    here = start
    for part in job_file.relative_to(start).parts:
        here = here / part
        if store.linked(here):
            raise store.UnsafePath(store.OUTSIDE)
    if job_file.resolve().parent != jobs_dir:
        raise store.UnsafePath('任务文件不在项目的 生成/.gen/jobs/ 里，没有处理。')
    return job_file


def main(argv):
    store.hold(os.environ.pop(store.HELD_ENV, None))   # out of the environment before anything is started from here
    try:
        work = Path(argv[0])
        job_file = work / argv[1]   # handed over relative to the project (an absolute path stays what it is)
        text, code = bring(work, job_file, argv[2:]) if len(argv) > 2 else push(work, job_file)
    except store.UnsafePath as error:
        text, code = str(error), 1
    except Exception as error:   # whatever went wrong, the software reads one readable line, not a traceback
        text, code = f'等待脚本出错了：{type(error).__name__}：{store.scrub(error)[:300]}。用 gen status 看这一单现在的状态。', 1
    sys.stdout.buffer.write(text.encode('utf-8') + b'\n')   # the software reads this as UTF-8, whatever the console's code page
    sys.stdout.flush()
    return code
