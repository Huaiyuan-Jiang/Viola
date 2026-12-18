"""Only trusted desktop operations. No arbitrary module, folder discovery or command execution."""
import json
import sys
from pathlib import Path


def handle(work, op, args):
    if op == 'desk' and isinstance(args, dict):
        from shell.studio_desk import handle as desk
        return desk(work, args)
    if op == 'usage':
        from plugins.studio.main import usage
        return dict(ok=True, **usage(work))
    if op == 'history':
        from plugins.cut.history import run
        return run(work, args)
    if op == 'daily' and len(args) == 2:
        from plugins.timer.main import run
        _, code = run(['add', '--say=' + args[0], '--at=' + args[1]], {'work': work, 'seat': 'owner'})
        return dict(ok=code == 0)
    return dict(ok=False)


if __name__ == '__main__':
    try:
        data = json.load(sys.stdin)
        folder = data['folder']
        work = None if folder is None and data['op'] == 'desk' else Path(folder).resolve(strict=True)
        reply = handle(work, data['op'], data['args'])
        print(json.dumps(reply, allow_nan=False))
    except Exception:
        print('{"ok":false}')
