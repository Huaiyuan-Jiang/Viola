"""插件入口，仅依赖标准库及本目录。"""
import argparse
import json
from pathlib import Path
from .common import redact, secret_values, secrets, small
from .service import advice, session, snapshot
MAX_SNAPSHOT = 16_000_000   # a quota snapshot is a few KB: one far past this is not one, and is never read whole

class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError('参数有误：'+message)

def run(args, ctx):
    try:
        parser = Parser(description='读取套餐额度、统计会话、派活前检查。', add_help=False)
        parser.add_argument('command', choices=['status','session','advise'])
        parser.add_argument('--provider')
        parser.add_argument('--model')
        parser.add_argument('--input')
        parser.add_argument('--snapshot')
        parser.add_argument('--env-file')
        parser.add_argument('--dsh-home')
        parser.add_argument('--codex-home')
        parser.add_argument('--offline', action='store_true')
        parser.add_argument('--live', action='store_true')
        parser.add_argument('--min-remaining', type=float, default=1)
        options = vars(parser.parse_args(args))
        # 文件参数以 ctx.work 为基准，CLI 的 work 是调用目录。
        for key in ('input','snapshot','env_file','dsh_home','codex_home'):
            if options.get(key):
                p = Path(options[key]).expanduser()
                options[key] = str(p if p.is_absolute() else Path(ctx['work'])/p)
        command = options.pop('command')
        if ctx.get('deepseek_key'):   # 只有软件的窗口给（shell/usage_host.py），不从命令行来
            options['_key'] = ctx['deepseek_key']
        options['_may'] = ctx.get('may')   # 能看哪几家，同样不从命令行来（common.py 的 allowed）
        if command == 'session':
            if not options['provider'] or not options['input']:
                raise ValueError('session 需要 --provider 和 --input。')
            result = session(options['provider'], options['input'], options['env_file'], options['_may'])
        elif command == 'status':
            result = snapshot(options)
        else:
            if not options['provider'] or not options['model']:
                raise ValueError('advise 需要 --provider 和 --model。')
            data = json.loads(small(options['snapshot'], MAX_SNAPSHOT).read_text(encoding='utf-8-sig')) if options['snapshot'] else snapshot(options)
            if not 0 <= options['min_remaining'] <= 100:
                raise ValueError('保留线应在 0 到 100 之间。')
            result = advice(data, options['provider'], options['model'], min_remaining=options['min_remaining'])
        return json.dumps(result, ensure_ascii=True, indent=2), 0
    except Exception as exc:
        # 不输出 traceback，也不把文件内容、URL 或请求头放进错误。
        message = str(exc) if isinstance(exc, ValueError) else '读取失败（'+type(exc).__name__+'）。请检查输入文件、格式和读取权限。'
        return json.dumps({'schema_version':1, 'error':redact(message, secret_values(secrets(given=ctx.get('deepseek_key'), may=ctx.get('may'))))}, ensure_ascii=False), 2
