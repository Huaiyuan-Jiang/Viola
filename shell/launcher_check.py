"""启动可见检查：照用户的两种打开办法真把软件打开，证明主窗口会显示出来，而且整个过程谁也看不见。

为什么要有：所有窗口检查都在「不显示窗口」的模式下跑，正常打开、窗口真显示出来的那条路从来没被走过。
start.cjs 带 windowsHide:true 时，Electron 拿到「隐藏」的启动信息，主窗口开出来就是隐藏的。

怎么做到谁也看不见：新建一个 Windows 桌面（CreateDesktop，从不切换过去，屏幕上永远看不到），软件开在那个桌面上。
窗口在那个桌面上照常创建、照常「显示」，我们去那个桌面上数窗口、看它是不是显示着；用户的桌面上什么也不会出现（另起窗口监视盯着，看到就当场结束）。

两种打开办法都走一遍，和用户一样不加任何隐藏的参数：
1. 双击入口：仓库根目录的小薇.exe，启动信息照资源管理器双击那样（正常显示）。
2. npm start 那条路：node start.cjs（node 本来就在用户自己的终端里，这里不给它开终端窗口；它起 Electron 的写法原样）。
每一种：主窗口「小薇」在几秒内显示出来；软件自己写的状态里也说窗口显示着、没最小化、没超出屏幕能用的地方；
这个进程树在那个桌面上没有命令行窗口；再打开一次不会起第二份（第二份马上退出）；软件按关闭那条路自己关掉，不留进程。
用单独的用户目录、打上 CREATOR_FAKE_ONLY，不碰用户的最近项目，不起真模型；开始菜单快捷方式写进结果文件夹，不碰真的开始菜单。只按进程号管自己起的进程。

用法：python -B launcher_check.py [结果文件夹]          正常检查，全过退出 0
      python -B launcher_check.py 结果文件夹 reverse   反向：在 shell 的副本里把 start.cjs 改回 windowsHide:true，检查必须抓到「主窗口没显示」才退出 0
"""
import ctypes
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from check_pids import alive

SHELL = Path(__file__).resolve().parent
ROOT = SHELL.parent
NO_WINDOW, UNICODE_ENV = 0x08000000, 0x00000400
TITLE = '小薇'
k32 = ctypes.WinDLL('kernel32', use_last_error=True)
u32 = ctypes.WinDLL('user32', use_last_error=True)


class ENTRY(ctypes.Structure):
    _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('th32ProcessID', w.DWORD), ('th32DefaultHeapID', ctypes.c_void_p),
                ('th32ModuleID', w.DWORD), ('cntThreads', w.DWORD), ('th32ParentProcessID', w.DWORD), ('pcPriClassBase', ctypes.c_long),
                ('dwFlags', w.DWORD), ('szExeFile', ctypes.c_wchar * 260)]


class SI(ctypes.Structure):
    _fields_ = [('cb', w.DWORD), ('lpReserved', w.LPWSTR), ('lpDesktop', w.LPWSTR), ('lpTitle', w.LPWSTR), ('dwX', w.DWORD), ('dwY', w.DWORD),
                ('dwXSize', w.DWORD), ('dwYSize', w.DWORD), ('dwXCountChars', w.DWORD), ('dwYCountChars', w.DWORD), ('dwFillAttribute', w.DWORD),
                ('dwFlags', w.DWORD), ('wShowWindow', w.WORD), ('cbReserved2', w.WORD), ('lpReserved2', ctypes.c_void_p),
                ('hStdInput', w.HANDLE), ('hStdOutput', w.HANDLE), ('hStdError', w.HANDLE)]


class PI(ctypes.Structure):
    _fields_ = [('hProcess', w.HANDLE), ('hThread', w.HANDLE), ('dwProcessId', w.DWORD), ('dwThreadId', w.DWORD)]


def started(pid):
    """A process's creation time (100 ns ticks), or None when it cannot be read."""
    k32.OpenProcess.restype = w.HANDLE
    handle = k32.OpenProcess(0x1000, False, pid)
    if not handle: return None
    try:
        times = [w.FILETIME() for _ in range(4)]
        if not k32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]): return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally: k32.CloseHandle(handle)


def now_ticks():
    t = w.FILETIME(); k32.GetSystemTimeAsFileTime(ctypes.byref(t)); return (t.dwHighDateTime << 32) | t.dwLowDateTime


def descendants(root, since=None):
    """Process ids under root, from one system process list. A child must be younger than its parent (process ids get reused).
    since: when the parent has already exited (the double-click entry exits right after starting Electron), a child counts if it started after this moment."""
    k32.CreateToolhelp32Snapshot.restype = w.HANDLE
    snap = k32.CreateToolhelp32Snapshot(2, 0)
    parents, e = {}, ENTRY(); e.dwSize = ctypes.sizeof(ENTRY)
    try:
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            parents[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile)
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally: k32.CloseHandle(snap)
    out, frontier = {}, [root]
    while frontier:
        pid = frontier.pop(); born = started(pid)
        if born is None and pid == root: born = since
        for child, (parent, name) in parents.items():
            if parent == pid and child not in out and child != root:
                when = started(child)
                if born is None or when is None or when < born: continue
                out[child] = name; frontier.append(child)
    return out


def start_on(desktop, command, cwd, env, show_normal):
    """CreateProcess on the given desktop. show_normal: start info as Explorer's double-click gives it (STARTF_USESHOWWINDOW + SW_SHOWNORMAL)."""
    si = SI(); si.cb = ctypes.sizeof(SI); si.lpDesktop = desktop
    if show_normal: si.dwFlags, si.wShowWindow = 1, 1
    pi = PI()
    block = ''.join(f'{k}={v}\0' for k, v in env.items()) + '\0'
    line = subprocess.list2cmdline(command)
    if not k32.CreateProcessW(None, ctypes.create_unicode_buffer(line), None, None, False, NO_WINDOW | UNICODE_ENV,
                              ctypes.create_unicode_buffer(block, len(block)), str(cwd), ctypes.byref(si), ctypes.byref(pi)):
        raise OSError(ctypes.get_last_error(), 'CreateProcess 失败：' + line)
    k32.CloseHandle(pi.hThread)
    return pi.dwProcessId, pi.hProcess


def exit_code(handle, timeout):
    if k32.WaitForSingleObject(handle, int(timeout * 1000)) != 0: return None
    code = w.DWORD(); k32.GetExitCodeProcess(handle, ctypes.byref(code)); return code.value


def windows_on(hdesk):
    """Top-level windows on that desktop: (pid, title, class, visible)."""
    found = []
    PROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)

    def each(hwnd, _):
        pid = w.DWORD(); u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        title = ctypes.create_unicode_buffer(256); u32.GetWindowTextW(hwnd, title, 256)
        cls = ctypes.create_unicode_buffer(256); u32.GetClassNameW(hwnd, cls, 256)
        found.append((pid.value, title.value, cls.value, bool(u32.IsWindowVisible(hwnd))))
        return True
    u32.EnumDesktopWindows(hdesk, PROC(each), 0)
    return found


def end(pids):
    for pid in pids:
        h = k32.OpenProcess(0x0001, False, pid)
        if h: k32.TerminateProcess(h, 1); k32.CloseHandle(h)


def one_way(name, command, cwd, show_normal, desktop, hdesk, out):
    """Open the app one way on the hidden desktop and report what happened."""
    profile = tempfile.mkdtemp(dir=SHELL / '自查' / 'local', prefix='launch-')
    status = out / f'{name}_状态.json'; status.unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith('CREATOR_') and k != 'ELECTRON_RUN_AS_NODE'}
    # CREATOR_START_MENU：启动器在发布包里每次打开都写开始菜单的「小薇」快捷方式，检查时写进结果文件夹，
    # 不把这台电脑真开始菜单里的「小薇」改指到被检查的包上（验包、冒烟会改到它）
    env.update(CREATOR_FAKE_ONLY='1', CREATOR_USER_DATA=profile, CREATOR_STATUS_FILE=str(status), CREATOR_QUIT_AFTER_MS='45000',
               CREATOR_START_MENU=str(out / '开始菜单'))
    # 慢电脑上刚解开的包第一次开窗口要 12 到 20 秒（几份同时开更慢）。原来 15 秒就让软件自己关、等窗口只等 25 秒，
    # 窗口刚露出来软件就在关，下面「再打开一次」撞上正在关的第一份，第二份就留下来了。现在 45 秒后才关、等窗口等 60 秒，关之前一定查完。
    began, since = time.monotonic(), now_ticks()
    pid, handle = start_on(desktop, command, cwd, env, show_normal)
    owned, main, consoles = {}, None, set()
    while time.monotonic() - began < 60:
        owned.update(descendants(pid, since)); ours = {pid, *owned}
        wins = [x for x in windows_on(hdesk) if x[0] in ours]
        consoles |= {x[0] for x in wins if x[2] == 'ConsoleWindowClass' and x[3]}
        hit = [x for x in wins if x[1] == TITLE and x[3]]
        if hit and status.exists(): main = round(time.monotonic() - began, 1); break
        time.sleep(0.2)
    titled = [x for x in windows_on(hdesk) if x[0] in {pid, *owned} and x[1] == TITLE]
    second_code, after_second = None, None
    if main is not None:   # 再打开一次（同一个用户目录）：第二份马上退出，桌面上还是只有一个主窗口
        since2 = now_ticks(); p2, h2 = start_on(desktop, command, cwd, env, show_normal)
        second_code = exit_code(h2, 20); k32.CloseHandle(h2)
        time.sleep(3)
        second = descendants(p2, since2)
        for _ in range(50):
            if not any(alive(x) for x in second): break
            time.sleep(0.2)
        second_left = [x for x in second if alive(x)]
        if second_left: end(second_left)
        after_second = len([x for x in windows_on(hdesk) if x[1] == TITLE])
        if second_left: second_code = 'second instance kept running: ' + ','.join(map(str, second_left))
    first_code = exit_code(handle, 90); k32.CloseHandle(handle)
    owned.update(descendants(pid, since))
    remaining = []
    for _ in range(400):   # 软件 45 秒后才自己关（见上），这里最多再等 80 秒
        remaining = [p for p in [pid, *owned] if alive(p)]
        if not remaining: break
        time.sleep(0.2)
    if remaining: end(remaining)
    st = json.loads(status.read_text(encoding='utf-8')) if status.exists() else None
    win = (st or {}).get('window') or {}
    b, wa = win.get('bounds') or {}, win.get('workArea') or {}
    fits = bool(b and wa) and b['width'] <= wa['width'] and b['height'] <= wa['height']
    r = dict(command=command, mainWindowVisibleAfterSeconds=main, mainWindows=titled, appSaysVisible=win.get('visible'), appSaysMinimized=win.get('minimized'),
             bounds=b, workArea=wa, fitsWorkArea=fits, consoleWindows=sorted(consoles), secondLaunchExitCode=second_code, mainWindowsAfterSecondLaunch=after_second, exitCode=first_code,
             leftRunning=remaining)
    r['passed'] = main is not None and win.get('visible') is True and win.get('minimized') is False and fits and not consoles \
        and second_code == 0 and after_second == 1 and first_code == 0 and not remaining
    shutil.rmtree(profile, ignore_errors=True)
    return r


def copy_with_hide(base):
    """反向用：shell 的副本（node_modules、core、plugins 用目录联接），start.cjs 改回 windowsHide:true。正式 shell 不动。"""
    app = base / 'app_copy'; links = (app / 'shell' / 'node_modules', app / 'core', app / 'plugins')
    if app.exists():
        for link in links:
            if link.exists() or os.path.islink(link): os.rmdir(link)
        shutil.rmtree(app)
    shutil.copytree(SHELL, app / 'shell', ignore=lambda d, names: [n for n in names if (Path(d) == SHELL and n in ('node_modules', '自查')) or n == '__pycache__'])
    (app / 'shell' / '自查' / 'local').mkdir(parents=True)
    for link, target in zip(links, (SHELL / 'node_modules', ROOT / 'core', ROOT / 'plugins')):
        subprocess.run(['cmd', '/c', 'mklink', '/J', str(link), str(target)], check=True, capture_output=True, creationflags=NO_WINDOW)
    p = app / 'shell' / 'start.cjs'; s = p.read_text(encoding='utf-8')
    assert s.count("windowsHide:false") == 1; p.write_text(s.replace("windowsHide:false", "windowsHide:true"), encoding='utf-8', newline='')
    return app, links


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else SHELL / '自查' / '启动可见'
    reverse = 'reverse' in sys.argv[2:]
    out.mkdir(parents=True, exist_ok=True); (SHELL / '自查' / 'local').mkdir(parents=True, exist_ok=True)
    watch_file, stop = out / ('窗口监视_反向.json' if reverse else '窗口监视.json'), out / '窗口监视.stop'
    stop.unlink(missing_ok=True)
    watcher = subprocess.Popen([sys.executable, '-B', str(SHELL / 'window_watch.py'), str(watch_file), str(stop), str(os.getpid()), 'kill'], creationflags=NO_WINDOW)
    time.sleep(1.5)
    name = f'creator-launch-check-{os.getpid()}'
    u32.CreateDesktopW.restype = w.HANDLE
    hdesk = u32.CreateDesktopW(name, None, None, 0, 0x01FF | 0x000F0000, None)   # 桌面的全部权限；不切换过去
    if not hdesk: raise OSError(ctypes.get_last_error(), '建不了看不见的桌面')
    desktop = 'WinSta0\\' + name
    results, links = {}, ()
    try:
        if reverse:
            app, links = copy_with_hide(out / '反向副本')
            node = shutil.which('node')
            results['npm_start_windowsHide'] = one_way('npm_start_windowsHide', [node, 'start.cjs'], app / 'shell', False, desktop, hdesk, out)
        else:
            # 发布包里只有「打开小薇.exe」，在「程序文件」的上一层；仓库里两个名字都编在根目录
            top = ROOT.parent if ROOT.name.startswith('程序文件') else ROOT   # 发布包里带版本和提交号（程序文件-0.1.0-…）
            exe = top / '打开小薇.exe'
            exe = exe if exe.is_file() else ROOT / '小薇.exe'
            results['double_click'] = one_way('double_click', [str(exe)], exe.parent, True, desktop, hdesk, out)
            results['npm_start'] = one_way('npm_start', [shutil.which('node'), 'start.cjs'], SHELL, False, desktop, hdesk, out)
    finally:
        for link in links: os.rmdir(link)
        u32.CloseDesktop(hdesk)
        stop.write_text('停', encoding='utf-8'); watcher.wait(timeout=15); stop.unlink(missing_ok=True)
    seen = json.loads(watch_file.read_text(encoding='utf-8'))
    results['visibleOnUserDesktop'] = seen.get('oursVisible')
    quiet = not seen.get('oursVisible') and not seen.get('newConsoles')
    if reverse:
        r = results['npm_start_windowsHide']
        results['passed'] = quiet and r['mainWindowVisibleAfterSeconds'] is None   # 必须抓到：主窗口一直没显示
    else:
        results['passed'] = quiet and all(results[k]['passed'] for k in ('double_click', 'npm_start'))
    (out / ('启动可见_反向.json' if reverse else '启动可见.json')).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(results, ensure_ascii=False, indent=2))
    print('启动可见检查' + ('（反向）' if reverse else ''), '通过' if results['passed'] else '没通过')
    sys.exit(0 if results['passed'] else 1)


if __name__ == '__main__':
    main()
