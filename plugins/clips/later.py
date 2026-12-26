"""软件的 later 在插件外面跑它：python -B later.py 工作目录 单子.tsv --to …，不设两分钟的期限，一次切完整张单子。

前台一次只切得完一两段，成员原来只能把同一条 clips 反复跑，
想自己写 later clips 交后台又被拒。作为脚本启动时先把自己的文件夹当成包载入，main.py 里的相对引用才照常用。"""
import importlib.util
import sys
from pathlib import Path


def own(name, here=Path(__file__).resolve().parent):
    spec = importlib.util.spec_from_file_location(name, here / ('__init__.py' if name == '_creator_clips' else f'{name.split(".")[1]}.py'),
                                                  submodule_search_locations=[str(here)] if name == '_creator_clips' else None)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def later_main(argv):
    if len(argv) < 2:
        print('later @clips 后面要写单子（或片源）和参数，比如 later @clips .creator/scratch/片段单子.tsv --to 交付/预切片段')
        return 1
    if '_creator_clips' not in sys.modules:   # 被别的程序引用着跑的：main.py 要从同一个文件夹里引 masked.py，先把文件夹认成包
        own('_creator_clips')
    main = own('_creator_clips.main')
    work, args = argv[0], argv[1:]
    got = main.run(args, {'work': work, 'scratch': '.creator/scratch', 'max_width': 1200, 'unbounded': True, 'emit': lambda *a, **k: None})
    text, code = got if isinstance(got, tuple) else (got, 0)
    print(text)
    return code


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')   # 软件按 UTF-8 读它的输出，不然中文电脑上回话是乱码
    sys.exit(later_main(sys.argv[1:]))
