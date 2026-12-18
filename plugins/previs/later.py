"""由软件的 later 启动。只允许搭场出片和重新出片。"""
import importlib.util
import os
import sys
from pathlib import Path


def main(argv):
    if len(argv) < 2 or argv[1] not in ('quick', 'film'):
        print("后台写法是 later '@previs' quick 场景名 --cast 甲,乙 或 later '@previs' film 场景名。")
        return 1
    folder = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location('_creator_previs', folder / 'main.py',
                                                  submodule_search_locations=[str(folder)])
    plugin = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = plugin
    spec.loader.exec_module(plugin)
    ctx = dict(work=argv[0], seat=os.environ.get('CREATOR_SEAT') or 'viola', background=True)
    text, code = plugin.run(argv[1:], ctx)
    print(text)
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
