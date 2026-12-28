"""苹果电脑上认进程：几时开始的、还在不在、连它起的一起停。看进程用系统自带的 libproc，不起别的程序。
插件不引用 core，用得到的几个插件各放一份，内容一样（core 那份是 core/onmac.py）。别的系统上不用它。"""
import ctypes
import os
import signal
import struct
import subprocess
import sys
import time

IS_MAC = sys.platform == 'darwin'
_lib = None


def _info(pid):
    """(父进程, 进程组, 开始时刻)；没有这个进程、已经退出只差收尸的，回 None。"""
    global _lib
    if _lib is None:
        _lib = ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True)
    buf = ctypes.create_string_buffer(136)   # struct proc_bsdinfo
    if _lib.proc_pidinfo(int(pid), 3, ctypes.c_uint64(0), buf, 136) != 136 or struct.unpack_from('=I', buf.raw, 4)[0] == 5:
        return None
    sec, usec = struct.unpack_from('=QQ', buf.raw, 120)
    return struct.unpack_from('=I', buf.raw, 16)[0], struct.unpack_from('=I', buf.raw, 100)[0], sec * 1000000 + usec


def born(pid):
    """进程的开始时刻（1970 年起的微秒数）。进程号会被复用，号和时刻都对得上才是同一个。"""
    try:
        got = _info(pid)
    except (OSError, ValueError, TypeError, ctypes.ArgumentError):
        return None
    return got[2] if got else None


def alive(pid):
    """还在跑。只差收尸的不算：os.kill(pid, 0) 会把它们也当成在跑，等的人就一直等下去。"""
    return born(pid) is not None


def _all():
    n = _lib.proc_listallpids(None, 0)
    arr = (ctypes.c_int * (max(n, 0) + 64))()
    n = _lib.proc_listallpids(arr, ctypes.sizeof(arr))
    return [arr[i] for i in range(max(0, n)) if arr[i] > 0]


def kill_tree(pid, wait=3.0):
    """连它起的子孙和同一个进程组的一起停：先请它退，到时候还在的强行停。号和开始时刻都对得上才停，不碰自己和自己的上级。"""
    top, spare = _info(pid), {0, 1, os.getpid(), os.getppid()}
    if not top or int(pid) in spare:
        return
    rows = {p: got for p in _all() if (got := _info(p))}
    found, todo, own = {int(pid): top[2]}, [int(pid)], os.getpgid(0) == int(pid)
    while todo:
        up = todo.pop()
        for p, (parent, group, at) in rows.items():
            if p not in found and p not in spare and (parent == up or group == int(pid) and not own):
                found[p] = at
                todo.append(p)
    for sig, limit in ((signal.SIGTERM, wait), (getattr(signal, 'SIGKILL', 9), 2.0)):
        for p, at in found.items():
            if born(p) == at:
                try:
                    os.kill(p, sig)
                except OSError:
                    pass
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if not any(born(p) == at for p, at in found.items()):
                return
            time.sleep(0.05)


def detach(cmd, cwd=None, env=None, out=os.devnull):
    """起一个不跟着这一轮收的后台进程：先起一个马上退出的 sh，由它把真正的命令放到后台，命令就归系统管，不在软件的进程树里。
    标准输出接着写进 out。回真正那个进程的进程号；起不来抛 OSError。"""
    try:
        done = subprocess.run(['/bin/sh', '-c', '"$@" </dev/null >>"$0" 2>/dev/null & echo $!', str(out), *cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=20, cwd=cwd, env=env, start_new_session=True, creationflags=0)
    except subprocess.SubprocessError as error:
        raise OSError('后台进程起不来') from error
    number = done.stdout.strip()
    if done.returncode or not number.isdigit():
        raise OSError('后台进程起不来')
    return int(number)
