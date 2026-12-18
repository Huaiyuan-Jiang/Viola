"""常驻的读状态进程：桥接每秒要读一次项目的状态（state）和对话（timeline），原来每次都新起一个
`python -B -m tools.runtime_boot state/timeline`，冷起解释器、import 核心（发布包不带 .pyc 时还要从源码重新编译）。
这个进程起一次、import 一次，之后一行一个请求，跑的还是同一个入口（tools.runtime_boot 装好以后的 core.__main__.main），
答案和单独起进程时逐字一样：标准输出、标准错误、退出码原样交回。

请求：一行 JSON {"args": ["state", 文件夹]}。回答：一行 JSON {"code": 退出码, "out": 标准输出, "err": 标准错误}。
标准输入关了（桥接关掉它、桥接自己退出）就退出。桥接不 import 这里，也不 import 核心：它只起这个进程、往里写字、读回答。
"""
import io
import json
import queue
import sys
import threading
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = {}   # 脚本原文 → 编好的代码
IDLE_EXIT = 120   # 这么久没有请求就自己退出。桥接闲 30 秒就会关它；这一条只防桥接对象被丢下没关（比如测试里没停的桥接），它跟着一直留着


def answer(main, args):
    """跑一次核心的命令行入口，和 `python -m tools.runtime_boot *args` 一样：退出码、标准输出、标准错误。"""
    out, err = io.BytesIO(), io.StringIO()
    text = io.TextIOWrapper(out, encoding='utf-8', errors='backslashreplace', newline='\n', write_through=True)
    saved = sys.argv, sys.stdout, sys.stderr
    sys.argv, sys.stdout, sys.stderr = ['python -m core', *args], text, err
    code = 0
    try:
        main()
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else 0 if stop.code is None else 1
        if stop.code is not None and not isinstance(stop.code, int): print(stop.code, file=sys.stderr)
    except BaseException:   # 和单独的进程一样：没接住的错打到标准错误，退出码 1
        traceback.print_exc(); code = 1
    finally:
        try: text.flush()
        except ValueError: pass   # 核心自己关了标准输出
        sys.argv, sys.stdout, sys.stderr = saved
    return dict(code=code, out=out.getvalue().decode('utf-8', 'replace'), err=err.getvalue())


def requests(stream, idle=IDLE_EXIT):
    """一行一行给出请求；stream 读完（标准输入关了）或 idle 秒没有新的一行，就结束。"""
    inbox = queue.Queue()
    def read():
        for line in stream: inbox.put(line)
        inbox.put(None)
    threading.Thread(target=read, daemon=True).start()
    while True:
        try: line = inbox.get(timeout=idle)
        except queue.Empty: return
        if line is None: return
        yield line


def script_main(script):
    """像 `python - *参数`（脚本从标准输入给）那样跑一段脚本：桥接的 CORE_PY 里只读的那几样。编好的留着，同一段不再编。"""
    code = SCRIPTS.get(script) or SCRIPTS.setdefault(script, compile(script, '<stdin>', 'exec'))
    def main():
        sys.argv[0] = '-'
        exec(code, {'__name__': '__main__'})
    return main


def serve(lines, write, main):
    for line in lines:
        try:
            ask = json.loads(line)
            args, script = ask['args'], ask.get('script')
            if not isinstance(args, list) or not all(isinstance(a, str) for a in args) or not isinstance(script, (str, type(None))): raise ValueError('args')
        except (ValueError, KeyError, TypeError):
            reply = dict(code=1, out='', err='读状态进程收到一行看不懂的请求。')
        else:
            reply = answer(main if script is None else script_main(script), args)
        write(json.dumps(reply, ensure_ascii=False) + '\n')


def main(core_main=None):
    """core_main：核心的入口，不给就是 tools.runtime_boot 装好以后的那一个；无头的假模式给的是 runpy 跑 core（和它单独起进程时一样）。"""
    sys.stdin.reconfigure(encoding='utf-8')
    out = sys.stdout.buffer
    sys.path[0] = str(ROOT)   # 和 `python -m tools.runtime_boot`（在 ROOT 里起）一样：先找的是仓库根，不是 shell/
    if core_main is None:
        from tools import runtime_boot
        runtime_boot.install()
        core_main = runtime_boot.run_installed
    def write(text):
        out.write(text.encode('utf-8')); out.flush()
    write(json.dumps(dict(ready=True)) + '\n')
    serve(requests(sys.stdin), write, core_main)


if __name__ == '__main__':
    main()
