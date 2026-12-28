"""无头服务里的「到点自己做」：每隔一阵，把用户文件夹里所有项目的定时事项过一遍（plugins/timer/driver.py 做事）。
一句话的交给Viola，和用户说话一样走Viola自己的流程和闸门；一条命令的用用户的环境在子进程里跑那个插件。这里不起任何模型，不改系统设置。"""
import importlib.util
import sys
import threading
from pathlib import Path

from .common import ROOT, folder_key, normalize_folder
from .engine import FAKE_PLUGINS

EVERY = 30   # 秒：每隔这么久过一遍
TIMER = ROOT / 'plugins' / 'timer'
_loaded = {}
_opened = {}   # engine id -> folders a timer opened (it took owner.lock for them): let go once their work is over, or the window cannot open them


def driver():
    """载入插件文件夹里的 driver（只用标准库，不引用核心）；插件不在就是 None。"""
    if 'driver' not in _loaded:
        try:
            if not (TIMER / 'driver.py').is_file():
                raise OSError
            name = '_creator_timer'
            spec = importlib.util.spec_from_file_location(name, TIMER / '__init__.py', submodule_search_locations=[str(TIMER)])
            package = importlib.util.module_from_spec(spec)
            sys.modules[name] = package
            spec.loader.exec_module(package)
            inner = importlib.util.spec_from_file_location(name + '.driver', TIMER / 'driver.py')
            module = importlib.util.module_from_spec(inner)
            sys.modules[name + '.driver'] = module
            inner.loader.exec_module(module)
            _loaded['driver'] = module
        except (OSError, ImportError, SyntaxError):
            _loaded['driver'] = None
    return _loaded['driver']


def once(engine, now=None):
    """过一遍，回做了什么（每件一条）。假底座模式下一句话交给假Viola，命令只许不联网不花钱的那几个插件。"""
    mod = driver()
    if mod is None or engine.closed:
        return []
    opened = _opened.setdefault(id(engine), set())
    let_go(engine, opened)

    def ask(folder, text):
        was_open = engine.is_open(folder)
        try:
            result = engine.ask(folder, text, from_task=False)
            if result.get('submitted') is False or result.get('status') not in ('started', 'handed'):
                return False, result.get('why') or '未确认送达，请先核对项目对话。'
            return True, ''
        except Exception as error:   # 项目忙、被拦、打不开：记下原因，下一个钟点再说
            return False, f'没交成功（{type(error).__name__}）：{str(error)[:200]}'
        finally:
            if not was_open and engine.is_open(folder):
                opened.add(str(folder))
    return mod.tick_all(ask, now=now, base=engine.user_dir, allowed=None if engine.real else set(FAKE_PLUGINS), env_for=engine._plugin_env)


def let_go(engine, opened):
    """Close the projects a timer opened whose work is over (nothing running, nobody listening, nobody opened them on purpose): the
    service would otherwise hold their owner.lock until it stops, and the window could not open them. Still at work: next pass."""
    for folder in sorted(opened):
        try:
            if not engine.is_open(folder):
                opened.discard(folder)
                continue
            if engine.busy(folder).get('busy') or engine.listening(folder_key(normalize_folder(folder))):
                continue
            got = engine.close_project(folder, only_if_auto=True)
            if got.get('closed') or not engine.is_open(folder):
                opened.discard(folder)
        except Exception:   # still in use, or the engine is closing: try again next pass
            pass


def loop(engine, stopping, every=EVERY):
    """一直过，到 stopping 响了为止。一遍出错不会停掉后面的。"""
    while not stopping.wait(every):
        try:
            once(engine)
        except Exception:
            pass


def start(engine, stopping, every=EVERY):
    thread = threading.Thread(target=loop, args=(engine, stopping, every), name='headless-timers', daemon=True)
    thread.start()
    return thread
