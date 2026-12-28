"""苹果上看着一个程序的小进程，顶替 Windows 的作业对象（base.bind）：起它、跟着它退、把它起过的都收干净。

- 自己开一个新会话，要看的程序在它下面跑，输入输出直接接给那个程序；
- 那个程序一结束，它留在后台的也一起收（作业对象关掉时也是这样），再照它的退出码退；
- 软件叫停（SIGTERM），或者软件自己没了（父进程换了），就全部收掉。

成员的命令常常各开各的会话，起命令的壳一退，留在后台的进程就看不出是谁起的了。所以那个程序一起新的（系统会告诉）就把进程组记下来，
没动静也每秒记一遍，收的时候照组收。
单独当脚本跑（python -B -P -s keep.py 父进程号 seat|run 程序 参数…），只用标准库和同一个包里的 onmac.py。
"""
import importlib.util
import os
import select
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

LOOK_S, SOON_S, GAP_S = 1.0, 0.03, 0.15   # 最多隔多久看一遍；听到起了新的，等它把会话开好再看；连着起很多时两遍之间至少隔多久
SWEEP_S = 5.0            # 收拾最多花多久，收不掉的留给系统
SEAT, RUN = 'seat', 'run'   # 成员的程序、别的程序（headless/link.py 照 seat 认自己是不是在成员下面跑）


def command(args, seat=False):
    """经这个小进程起 args 的命令行。"""
    return [sys.executable, '-B', '-P', '-s', os.path.abspath(__file__), str(os.getpid()), SEAT if seat else RUN, *map(str, args)]


def _onmac():
    spec = importlib.util.spec_from_file_location('creator_onmac', Path(__file__).resolve().parents[1] / 'onmac.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Keeper:
    def __init__(self, mac):
        self.mac, self.me, self.groups, self.lock = mac, os.getpid(), {os.getpid()}, threading.RLock()

    def mine(self):
        """{进程号: 开始时刻}：下面跑着的，和记下的那些组里剩着的。已经空了的组忘掉，号被别人用了也不会认错。"""
        every = {p: got for p in self.mac.pids() if (got := self.mac._info(p))}
        kids = {}
        for p, (up, _, _) in every.items():
            kids.setdefault(up, []).append(p)
        out, todo = {}, [self.me]
        while todo:
            for p in kids.get(todo.pop(), ()):
                if p not in out and p != self.me:
                    out[p] = every[p][2]
                    self.groups.add(every[p][1])
                    todo.append(p)
            if not todo:   # 起它的壳已经没了的：照组认，它们下面的接着找
                todo = [p for p, (_, group, _) in every.items() if group in self.groups and p not in out and p != self.me]
                out.update((p, every[p][2]) for p in todo)
        self.groups = {self.me} | {every[p][1] for p in out}
        return out

    def sweep(self):
        with self.lock:
            end = time.monotonic() + SWEEP_S
            while (left := self.mine()) and time.monotonic() < end:   # 收的时候可能还在起新的，收到一个不剩为止
                for p, at in left.items():
                    try:
                        if self.mac.started(p) == at:
                            os.kill(p, signal.SIGKILL)
                    except OSError:
                        pass
                time.sleep(0.05)

    def leave(self, code):
        try:
            self.sweep()
        finally:
            os._exit(code)

    def watch(self, parent, child):
        wait = waiter(parent, child)
        while True:
            wait()
            if os.getppid() != parent:   # 软件没了：和作业对象的句柄关掉一样
                self.leave(143)
            try:
                with self.lock:
                    self.mine()
            except Exception:   # noqa: BLE001  记不成这一遍就等下一遍，不能让看着的人先倒
                pass


def waiter(parent, child):
    """等到那个程序又起了什么，或者软件没了；没动静最多等 LOOK_S 秒。系统给不了这种消息，就只按时看。"""
    try:
        queue = select.kqueue()
        queue.control([select.kevent(child, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_CLEAR, select.KQ_NOTE_FORK),
                       select.kevent(parent, select.KQ_FILTER_PROC, select.KQ_EV_ADD | select.KQ_EV_CLEAR, select.KQ_NOTE_EXIT)], 0, 0)
    except (AttributeError, OSError):
        return lambda: time.sleep(LOOK_S)

    def wait():
        time.sleep(GAP_S)
        try:
            time.sleep(SOON_S if queue.control(None, 4, LOOK_S) else 0)
        except OSError:
            time.sleep(LOOK_S)
    return wait


def main(argv):
    parent, args = int(argv[0]), argv[2:]
    try:
        os.setsid()
    except OSError:   # 起它的已经给它开了新会话
        pass
    keeper = Keeper(_onmac())
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda *_: keeper.leave(143))
    if os.getppid() != parent:
        return 143
    try:
        proc = subprocess.Popen(args, creationflags=0)
    except OSError as error:
        print(f'{args[0]}: {error.strerror or error}', file=sys.stderr, flush=True)
        return 127 if isinstance(error, FileNotFoundError) else 126
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):   # 管子只留给那个程序：它退了，读的那头马上知道
        os.dup2(null, fd)
    threading.Thread(target=keeper.watch, args=(parent, proc.pid), daemon=True).start()
    code = proc.wait()
    keeper.leave(code if code >= 0 else 128 - code)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
