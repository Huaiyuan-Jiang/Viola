"""软件的 later 在插件外面跑它：python -B later.py 工作目录 命令 参数…，不设两分钟的期限，转写一直等到出结果，把回话打印出来。

later @material 录音.wav 发起转写并等到出结果；later @material job 编号 等一份已经在转的。都不重转：转过的直接给上次的结果。
作为脚本启动时先把自己的文件夹当成包载入，main.py 才能照常用相对引用。"""
import importlib.util
import sys
from pathlib import Path


def own(name, here=Path(__file__).resolve().parent):
    spec = importlib.util.spec_from_file_location(name, here / ('__init__.py' if name == '_creator_material' else f'{name.split(".")[1]}.py'),
                                                  submodule_search_locations=[str(here)] if name == '_creator_material' else None)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def later_main(argv):
    if len(argv) < 2:
        print('用法：later.py 工作目录 录音文件，或者 later.py 工作目录 job 编号')
        return 1
    text, code = own('_creator_material.main').run(argv[1:], dict(work=argv[0], scratch='.creator/scratch', later=True))
    sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')
    print(text)
    return code


if __name__ == '__main__':
    own('_creator_material')
    sys.exit(later_main(sys.argv[1:]))
