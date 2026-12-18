"""Headless mode: the creator software without its window, as a command line and a loopback HTTP + SSE server (docs/headless.md).

Imports are lazy, so `import headless` costs nothing until an engine or server is asked for."""
from .common import VERSION, ExitCode

__all__ = ['HeadlessEngine', 'HeadlessServer', 'ExitCode', 'VERSION']


def __getattr__(name):
    if name == 'HeadlessEngine':
        from .engine import HeadlessEngine
        return HeadlessEngine
    if name == 'HeadlessServer':
        from .server import HeadlessServer
        return HeadlessServer
    raise AttributeError(name)
