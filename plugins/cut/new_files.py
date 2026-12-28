"""成片、字幕和备份的最终文件名。临时文件放在同一卷，写完才公开。"""
import os
from pathlib import Path

from .temp_folder import TempFolder


def candidates(path):
    # 目录枚举还要加上 Windows 的短名。最后由排他创建或不覆盖的改名裁决。
    def key(name):
        base, ext = os.path.splitext(name.rstrip(' .　'))
        return (base.rstrip(' .　') + ext).casefold()

    taken = {key(p.name) for p in path.parent.iterdir()}
    for n in range(1, 10001):
        p = path if n == 1 else path.with_name(f'{path.stem}_{n}{path.suffix}')
        if key(p.name) not in taken and not os.path.lexists(p):
            yield p
    raise FileExistsError(path.name)


def publish(src, path):
    for dst in candidates(path):
        try:
            if os.name == 'nt':
                os.rename(src, dst)  # Windows：目标已存在时失败。
            else:
                os.link(src, dst)
                src.unlink()
            return dst
        except FileExistsError:
            continue
        except PermissionError:
            if not os.path.lexists(dst):
                raise


def save_text(path, text, **options):
    with TempFolder(dir=path.parent) as stage:
        tmp = Path(stage) / path.name
        tmp.write_text(text, **options)
        return publish(tmp, path)
