"""软件的 later 在插件外面跑它：python -B later.py 工作目录 get fs:编号…，不设两分钟的期限，一直下完。

作为脚本启动时先把自己的文件夹当成包载入，freesound.py 才能照常用。"""
import importlib.util
import sys
from pathlib import Path


def own(name, here=Path(__file__).resolve().parent):
    spec = importlib.util.spec_from_file_location(name, here / ('__init__.py' if name == '_creator_sfx' else f'{name.split(".")[1]}.py'),
                                                  submodule_search_locations=[str(here)] if name == '_creator_sfx' else None)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')   # 软件按 UTF-8 读它的输出，不然中文电脑上回话是乱码
    own('_creator_sfx')
    sys.exit(own('_creator_sfx.freesound').later_main(sys.argv[1:]))
