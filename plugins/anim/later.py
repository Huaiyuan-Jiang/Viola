"""软件的 later 在插件外面跑它：python -B later.py 工作目录 wait 名字（或 render 名字），不设两分钟的期限，一直等到渲完。
anim render 自己起的后台渲染也用它：python -B later.py 工作目录 job 名字 输出相对路径 [--download]；anim prepare 起的下载：fetch [--browser]。
等的时候（wait、prepare --wait）把进度写进软件给的 CREATOR_LATER_PROGRESS 文件，成员状态那一行就显示下到哪、渲到哪。
作为脚本启动时先把自己的文件夹当成包载入，main.py 里对同一文件夹别的文件的相对引用才能照常用。"""
import importlib.util
import os
import sys
from pathlib import Path


def load():
    here = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location('_creator_anim', here / '__init__.py', submodule_search_locations=[str(here)])
    pkg = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = pkg
    spec.loader.exec_module(pkg)
    return importlib.import_module(spec.name + '.main'), importlib.import_module(spec.name + '.render')


def main(argv):
    if len(argv) < 2 or argv[1] not in ('wait', 'render', 'job', 'prepare', 'fetch') or len(argv) < 3 and argv[1] not in ('prepare', 'fetch'):
        print("后台写法是 later anim wait 名字（等 anim render 渲完）、later anim render 名字，或 later anim prepare --wait（等动画工具下完）。")
        return 1
    plugin, render = load()
    work = argv[0]
    if argv[1] == 'fetch':
        return render.fetch(work, '--browser' in argv[2:])
    if argv[1] == 'job':
        if len(argv) < 4:
            return 1
        return render.job(work, argv[2], argv[3], '--download' in argv[4:], full='--full' in argv[4:])
    seat, job = os.environ.get('CREATOR_SEAT') or None, os.environ.get('CREATOR_JOB') or ''
    ctx = dict(work=work, scratch='.creator/scratch',
               background=True, seat=seat, job=int(job) if job.isdigit() and int(job) else None)
    text, code = plugin.run(argv[1:], ctx)
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')   # 软件按 UTF-8 读这份输出；中文 Windows 默认编码写不出中文
    print(text)
    return code


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
