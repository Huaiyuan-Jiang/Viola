"""后期的文件放哪：用户看得到的只有每件活的成品，软件和 AI 自己的工作文件放进项目里隐藏的草稿区。

- 项目里的 后期/<编号>/：活.json、成片.mp4、检查/对比.jpg、你的决定.json。后期页、时间线、交付检查都只认这里，位置不变。
- 草稿区 .creator/scratch/后期/：工具包/、<编号>/做.py、<编号>/检查.json、查的时候的锁。用户的项目文件夹最外层看不到它们。
- 旧项目里已经有的 后期/工具包、后期/<编号>/做.py、后期/<编号>/检查.json 是用户文件夹里的东西，不挪不删，有就接着用。
"""
from pathlib import Path

HOME, KIT_DIR = '后期', '工具包'
WORK = '.creator/scratch/后期'
SCRIPT, REPORT, LOCK = '做.py', '检查.json', '.检查中'


def inside(project, rel):
    """项目里的一个位置（按真实路径）。.creator 或其中某层是指到项目外的链接、目录联接时回 None，调用的人当它不能用。"""
    top = Path(project).resolve()
    path = (top / rel).resolve()
    return path if path == top or top in path.parents else None


def rel(project, path):
    return Path(path).resolve().relative_to(Path(project).resolve()).as_posix()


def kit_rel(project):
    """工具包放哪（相对项目）：旧项目里已经有 后期/工具包 就接着用它，其余放草稿区。"""
    return f'{HOME}/{KIT_DIR}' if (Path(project) / HOME / KIT_DIR).exists() else f'{WORK}/{KIT_DIR}'


def work_rel(job):
    return f'{WORK}/{job}'


def script_rel(project, job):
    """做.py 放哪：旧的活在 后期/<编号>/ 里已经有，接着用；新的放草稿区。"""
    old = f'{HOME}/{job}/{SCRIPT}'
    return old if (Path(project) / old).exists() else f'{work_rel(job)}/{SCRIPT}'


def report_rel(project, job):
    old = f'{HOME}/{job}/{REPORT}'
    return old if (Path(project) / old).exists() else f'{work_rel(job)}/{REPORT}'
