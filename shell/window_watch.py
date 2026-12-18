"""验收时盯着桌面：记录跑测试期间新出现的可见顶层窗口（比如弹出来的终端），以及我们自己起的进程有没有可见窗口。

用法：python -B window_watch.py 结果.json 停止标记文件 [根进程号 [kill]]
先记下开始时已有的窗口，之后每 50 毫秒看一次，停止标记文件出现就写结果退出。只读窗口列表和进程列表，不碰鼠标键盘。
给了根进程号时，这个进程和它的子孙进程（测试起的 Electron、桥接、辅助进程……）的窗口只要系统报可见就算「ours」：
收到任务栏（最小化）、挪到屏幕外也算，因为系统接口报的就是可见，用户的工具也这样读。记下可见了多久、多久落在屏幕上，
有任何一个就以退出码 1 结束，调用的人据此判失败。
第四个参数写 kill 时，一看到我们的进程有可见窗口就当场结束那个进程（只结束根进程子孙里拥有这个窗口的那一个，按进程号），
框不会一直挂在用户桌面上（只记账不关掉的话，报错框会一直挂着）。
"""
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import sys
import time

user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes, kernel32.OpenProcess.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE
kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
CONSOLE = {'ConsoleWindowClass', 'CASCADIA_HOSTING_WINDOW_CLASS', 'PseudoConsoleWindow'}
SYSTEM_OVERLAY = {'UAC_InputIndicatorOverlayWnd', 'UAC Input Indicator'}


class ENTRY(ctypes.Structure):
    _fields_ = [('dwSize', wintypes.DWORD), ('cntUsage', wintypes.DWORD), ('th32ProcessID', wintypes.DWORD),
                ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', wintypes.DWORD), ('cntThreads', wintypes.DWORD),
                ('th32ParentProcessID', wintypes.DWORD), ('pcPriClassBase', ctypes.c_long), ('dwFlags', wintypes.DWORD),
                ('szExeFile', ctypes.c_wchar * 260)]


def parents():
    """Every running process and its parent, read once from a Toolhelp snapshot."""
    snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    out, e = {}, ENTRY()
    e.dwSize = ctypes.sizeof(ENTRY)
    try:
        ok = kernel32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out[e.th32ProcessID] = e.th32ParentProcessID
            ok = kernel32.Process32NextW(snap, ctypes.byref(e))
    finally:
        kernel32.CloseHandle(snap)
    return out


def born(pid):
    """A process's creation time (100 ns ticks), or None when it cannot be read."""
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]
        return (t[0].dwHighDateTime << 32) | t[0].dwLowDateTime if kernel32.GetProcessTimes(handle, *[ctypes.byref(x) for x in t]) else None
    finally:
        kernel32.CloseHandle(handle)


def descends(pid, root, table):
    """pid 顺着父进程一路往上能不能走到 root。每一步父进程都要比子进程早起：父进程号是退出后被重用来的，链就断在这里（不然会把别人的窗口当成我们的、kill 时结束掉）。"""
    seen, when = set(), born(pid)
    while pid and pid not in seen:
        if pid == root: return True
        seen.add(pid); parent = table.get(pid)
        up = born(parent) if parent else None
        if when is None or up is None or up > when: return False
        pid, when = parent, up
    return False


def exe(pid):
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ''
    try:
        size, buf = wintypes.DWORD(1024), ctypes.create_unicode_buffer(1024)
        return Path(buf.value).name if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ''
    finally:
        kernel32.CloseHandle(handle)


def visible():
    found = {}

    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            if cls.value not in SYSTEM_OVERLAY:
                found[hwnd] = None
        return True
    user32.EnumWindows(PROC(each), 0)
    return found


def pid_of(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def describe(hwnd):
    title = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
    user32.GetWindowTextW(hwnd, title, len(title))
    cls = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, cls, 256)
    pid = pid_of(hwnd)
    return dict(cls=cls.value, title=title.value, pid=pid, exe=exe(pid), console=cls.value in CONSOLE)


def end(pid):
    """Terminate one process by id (only ever called for a descendant of our root)."""
    handle = kernel32.OpenProcess(0x0001, False, pid)
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def on_screen(hwnd):
    """Not minimized and its rectangle overlaps the virtual desktop by more than a sliver."""
    if user32.IsIconic(hwnd): return False
    r = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)): return False
    x, y = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    w, h = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    return min(r.right, x + w) - max(r.left, x) > 8 and min(r.bottom, y + h) - max(r.top, y) > 8


def main():
    out, stop = Path(sys.argv[1]), Path(sys.argv[2])
    root = int(sys.argv[3]) if len(sys.argv) > 3 else None
    kill = len(sys.argv) > 4 and sys.argv[4] == 'kill'
    start, seen, polls, began = set(visible()), {}, 0, time.monotonic()
    ours, owner = {}, {}
    last = time.monotonic()
    while not stop.exists() and time.monotonic() - began < 1800:
        now, t = visible(), time.monotonic()
        tick, last = t - last, t
        if root:
            table = None
            for hwnd in now:
                pid = pid_of(hwnd)
                if pid not in owner:
                    table = table or parents()
                    owner[pid] = descends(pid, root, table)
                if owner[pid]:
                    rec = ours.get(hwnd)
                    if rec is None:
                        rec = ours[hwnd] = dict(describe(hwnd), firstSeen=round(time.monotonic() - began, 2), visibleMs=0, onScreenMs=0)
                        if kill and pid != root: rec['killed'] = end(pid)
                    rec['visibleMs'] += int(tick * 1000)
                    if on_screen(hwnd): rec['onScreenMs'] += int(tick * 1000)
        for hwnd in now:
            if hwnd not in start and hwnd not in seen:
                seen[hwnd] = describe(hwnd)
        polls += 1
        time.sleep(.05)
    new = list(seen.values())
    result = dict(polls=polls, seconds=round(time.monotonic() - began, 1), baseline=len(start),
                  newVisible=new, newConsoles=[w for w in new if w['console']])
    if root: result.update(root=root, oursVisible=list(ours.values()))
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    sys.exit(1 if root and ours else 0)


if __name__ == '__main__':
    main()
