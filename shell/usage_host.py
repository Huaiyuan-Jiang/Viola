"""额度页查额度（主进程 creator:usage 起它）：和 `python -m plugins.usage` 一样的参数和输出，多做三件：

1. 用户在小薇里填过 DeepSeek 的 API Key 时，把那一把交给插件查余额。
2. 能看哪几家自己的 Key 和记录，由核心定（core/bases/consent.py 的 may_read），交给插件（ctx 的 may），插件自己不判断。
3. 主进程起它时只带用得着的环境变量（plugins/usage/env.json），环境变量里那把 DeepSeek Key 也先不带，只说有没有（CREATOR_ENV_KEY=1）。这里核过让读、
   软件里又没存着一把的，回一行 {"kind": "need-key"}，主进程再带上那一把起一次。

Key 只在这个进程里，不上命令行、不进输出。"""
import json
import os
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def deepseek_key():
    """用户在小薇里填的 DeepSeek Key；没填过、凭据库读不出来都是 None。"""
    try:
        from shell.routes_store import RouteStore
        from tools import onboard
        return RouteStore().vendor_key(onboard.entry('deepseek', 'metered')[1]['preset'])
    except Exception:   # noqa: BLE001  读不出来就只是少一家的余额
        return None


def main(argv=None):
    from plugins.usage.common import KEY_NAME, allowed
    from plugins.usage.main import run
    from tools import runtime_boot
    may, given = runtime_boot.looks().may_read(), deepseek_key()
    if os.environ.get('CREATOR_ENV_KEY') == '1' and not given and KEY_NAME not in os.environ and allowed(may)('dsh'):
        print(json.dumps({'kind': 'need-key'}), flush=True)
        return 0
    text, code = run(sys.argv[1:] if argv is None else argv, {'work': str(Path.cwd()), 'deepseek_key': given, 'may': may})
    print(text, flush=True)
    return code


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    code = main()
    os._exit(code) if threading.active_count() > 1 else sys.exit(code)   # 还卡在网络盘上的那几个不等
