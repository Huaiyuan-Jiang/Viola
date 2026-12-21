"""软件的 later 在插件外面跑它：python -B later.py 工作目录 export 集名 … 或 wait 编号，不设两分钟的期限，一直等到出完。

作为脚本启动时先把自己的文件夹当成包载入，main.py 里对同一文件夹别的文件的相对引用才能照常用。"""
import importlib.util
import os
import sys
from pathlib import Path


def own(name, here=Path(__file__).resolve().parent):
    spec = importlib.util.spec_from_file_location(name, here / ('__init__.py' if name == '_creator_cut' else f'{name.split(".")[1]}.py'),
                                                  submodule_search_locations=[str(here)] if name == '_creator_cut' else None)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def main(argv):
    own('_creator_cut')
    cut = own('_creator_cut.main')
    if len(argv) < 2:
        print(cut.USAGE)
        return 1
    cut.WAIT = 6 * 3600   # 在后台：等到出完为止（最长 6 小时）
    seat, job = os.environ.get('CREATOR_SEAT') or None, os.environ.get('CREATOR_JOB') or ''   # 软件起它时带上的：谁发的、哪一轮活
    if seat and seat != 'owner' and argv[1] not in ('wait', 'export'):
        print('后台只接导出和等待。请直接运行 cut 命令改时间线。')
        return 1
    text, code = cut.run(argv[1:], dict(work=argv[0], scratch='.creator/scratch', cut_later=True, seat=seat, job=int(job) if job.isdigit() and int(job) else None,
                                        title=os.environ.get('CREATOR_SEAT_TITLE') or None))
    print(text)
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
