"""给窗口和无头命令用的入口：python -B -m plugins.sources.cli 操作 --work 项目文件夹 [--from 片源文件夹] [--name 名字] [--copy] [--rel 路径]
操作：plan（只看，不动）、add、list、remove。每行输出一个 JSON：复制途中是 {"progress": {...}}，最后一行是 {"ok": true, "result": {...}}
或 {"ok": false, "error": "原因"}。标准输入收到一行 stop 就停下（复制到一半的那个删掉，已经接好的留着）。
回话里的数（个数、字节、秒）由窗口和无头那边自己说成给用户看的话；error 是给 AI 和命令行看的原因。"""
import argparse
import json
import sys
import threading

from . import link


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -B -m plugins.sources.cli')
    parser.add_argument('op', choices=('plan', 'add', 'list', 'remove'))
    parser.add_argument('--work', required=True)
    parser.add_argument('--from', dest='source')
    parser.add_argument('--name')
    parser.add_argument('--copy', action='store_true')
    parser.add_argument('--rel')
    parser.add_argument('--watch-stdin', action='store_true', help='读标准输入，收到 stop 就停下')
    a = parser.parse_args(argv)
    out = sys.stdout

    def say(row):
        out.write(json.dumps(row, ensure_ascii=False) + '\n')
        out.flush()

    stopped = threading.Event()
    if a.watch_stdin:
        def watch():
            for line in sys.stdin:
                if line.strip() == 'stop':
                    stopped.set()
                    return
        threading.Thread(target=watch, daemon=True).start()
    try:
        if a.op == 'plan':
            result = link.plan(a.work, a.source, a.name)
        elif a.op == 'add':
            result = link.add(a.work, a.source, a.name, copy=a.copy, progress=lambda p: say({'progress': p}), stop=stopped.is_set)
        elif a.op == 'list':
            result = link.listing(a.work)
        else:
            result = link.remove(a.work, a.rel)
    except link.Bad as error:
        say({'ok': False, 'error': str(error)})
        return 1
    except OSError as error:
        say({'ok': False, 'error': f'没做成：{error}'})
        return 1
    say({'ok': True, 'result': result})
    return 0


if __name__ == '__main__':
    sys.exit(main())
