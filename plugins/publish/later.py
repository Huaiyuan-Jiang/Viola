"""软件的 later 在插件外面跑它：python -B later.py 工作目录 发 单号 --confirm-publish，不设两分钟的期限，一直做到发完或停下。每道闸在这里照样再过一遍。"""
import importlib.util
import sys
from pathlib import Path


def own(name, here=Path(__file__).resolve().parent):
    spec = importlib.util.spec_from_file_location(name, here / ('__init__.py' if name == '_creator_publish' else f'{name.split(".")[1]}.py'),
                                                  submodule_search_locations=[str(here)] if name == '_creator_publish' else None)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


if __name__ == '__main__':
    own('_creator_publish')
    sys.exit(own('_creator_publish.main').later_main(sys.argv[1:]))
