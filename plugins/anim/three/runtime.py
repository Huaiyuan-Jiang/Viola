"""找软件的动画引擎入口（shell/anim_engine.py），用软件自带的 Python 跑。Sculta 也由它调（WASM 版，跑在软件自带的 Node 里）。"""
import os
import sys
from pathlib import Path


def engine():
    """引擎脚本：先看 CREATOR_ANIM_ENGINE（测试和自查用），没有就用程序文件夹里的 shell/anim_engine.py。找不到回 None。"""
    env = os.environ.get('CREATOR_ANIM_ENGINE', '').strip()
    p = Path(env) if env else Path(__file__).resolve().parents[3] / 'shell' / 'anim_engine.py'
    return p if p.is_file() else None


def sculta_argv():
    from ..engine import for_here
    e = engine()
    if e is None or not os.environ.get('CREATOR_ANIM_ENGINE', '').strip() and not for_here(e):
        return None
    return [sys.executable, '-B', str(e), 'sculta']
