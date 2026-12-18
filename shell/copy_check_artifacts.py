"""Copy only this check's isolated artifacts; no deletions or external paths."""
from pathlib import Path
import shutil
import sys

root=Path(__file__).resolve().parent/'自查'
source,target=(Path(p).resolve() for p in sys.argv[1:3])
source.relative_to(root.resolve());target.relative_to(root.resolve())
if source==target or source in target.parents:
    raise ValueError('验收产物不能复制到自己里面。')
shutil.copytree(source,target,dirs_exist_ok=True)
