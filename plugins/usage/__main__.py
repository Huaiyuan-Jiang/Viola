import os
import sys
from pathlib import Path
from .main import run

if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    may = None if os.environ.get('CREATOR_SEAT') else '*'   # 用户自己手打的这一次都能看；成员在命令行里敲的不算
    text, code = run(sys.argv[1:], {'work': str(Path.cwd()), 'may': may})
    print(text)
    raise SystemExit(code)
