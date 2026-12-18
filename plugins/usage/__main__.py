import sys
from pathlib import Path
from .main import run

if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    text, code = run(sys.argv[1:], {'work': str(Path.cwd())})
    print(text)
    raise SystemExit(code)
