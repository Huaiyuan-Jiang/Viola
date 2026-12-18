"""后台转写入口：python -B worker.py 结果目录。按插件自己的位置装载，不靠进程当前目录，不引用核心和别的插件。"""
import importlib.util
import sys
from pathlib import Path


def main(out):
    folder = Path(__file__).resolve().parent
    name = '_creator_material_worker'
    spec = importlib.util.spec_from_file_location(name, folder / '__init__.py', submodule_search_locations=[str(folder)])
    package = importlib.util.module_from_spec(spec)
    sys.modules[name] = package
    spec.loader.exec_module(package)
    importlib.import_module(name + '.main').finish(Path(out))


if __name__ == '__main__':
    main(sys.argv[1])
