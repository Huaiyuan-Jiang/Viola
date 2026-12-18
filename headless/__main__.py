"""python -m headless: see headless/cli.py and docs/headless.md."""
import sys

from .cli import main

if __name__ == '__main__':
    sys.exit(main())
