"""苹果上认进程：什么时候起的、是哪个程序、底下还有谁。Windows 那边用 OpenProcess 和 taskkill /T，苹果上问系统自带的 libproc。
不另起 ps：它要特殊权限，在底座的沙箱里起不来。读不到一律回 None 或空的，由调用的地方照「认不出」处理。"""
import ctypes
import errno
import os
import signal
import struct
from functools import lru_cache

ZOMBIE = 5   # 已经退了、还没人收


@lru_cache(maxsize=1)
def _lib():
    return ctypes.CDLL('/usr/lib/libproc.dylib', use_errno=True)


def info(pid):
    """(上一级的进程号, 什么时候起的，毫秒)；不在了、已经退了、读不到回 None。"""
    try:
        buf = ctypes.create_string_buffer(136)   # struct proc_bsdinfo
        if _lib().proc_pidinfo(int(pid), 3, ctypes.c_uint64(0), buf, 136) != 136:
            return None
    except (OSError, AttributeError, ValueError, OverflowError, ctypes.ArgumentError):
        return None
    status, parent = struct.unpack_from('=I', buf.raw, 4)[0], struct.unpack_from('=I', buf.raw, 16)[0]
    sec, usec = struct.unpack_from('=QQ', buf.raw, 120)
    return None if status == ZOMBIE else (parent, sec * 1000 + usec / 1000)


def alive(pid):
    """还在不在跑。沙箱里不让读它的来历时，只看进程号还在不在。"""
    ctypes.set_errno(0)
    if info(pid):
        return True
    if ctypes.get_errno() != errno.EPERM:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, OverflowError):
        return False


def name(pid):
    """程序文件名（小写，只要文件名）；读不到回空串。"""
    try:
        buf = ctypes.create_string_buffer(4096)
        n = _lib().proc_pidpath(int(pid), buf, 4096)
    except (OSError, AttributeError, ValueError, OverflowError, ctypes.ArgumentError):
        return ''
    return os.path.basename(buf.raw[:n].decode('utf-8', 'replace')).lower() if n > 0 else ''


def family(pid):
    """这个进程和它底下的，[(进程号, 什么时候起的)]，它自己在最前。"""
    try:
        lib = _lib()
        room = lib.proc_listallpids(None, 0) + 64
        every = (ctypes.c_int * max(room, 64))()
        got = lib.proc_listallpids(every, ctypes.sizeof(every))
    except (OSError, AttributeError):
        got, every = 0, ()
    seen = {p: known for p in every[:max(0, got)] if p > 0 and (known := info(p))}
    pid = int(pid)
    if pid not in seen and (known := info(pid)):
        seen[pid] = known
    out, todo = [], [pid]
    while todo:
        p = todo.pop(0)
        if p in seen and p not in [x for x, _ in out]:
            out.append((p, seen[p][1]))
            todo += [k for k, (parent, _) in seen.items() if parent == p]
    return out


def stop(pid):
    """强行结束这个进程和它底下的。先记下有谁再动手，动手前逐个核起的时间，进程号给了别人的不碰。"""
    for p, began in family(pid):
        now = info(p)
        if now and now[1] == began and p not in (0, 1, os.getpid(), os.getppid()):
            try:
                os.kill(p, signal.SIGKILL)
            except OSError:
                pass
