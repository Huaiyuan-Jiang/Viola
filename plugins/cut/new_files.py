"""成片、字幕和备份的最终文件名。临时文件放在同一卷，写完才公开。"""
import os
import sys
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


def link_new(src, dst):
    """用一个还没有的名字放好 src，名字已经有了就不写。苹果上 exFAT 的移动硬盘、网络盘做不了硬链接：先占住名字，再把 src 换上去（src 就不在了）。
    不在正式名字上慢慢抄，抄到一半断了会留半截。"""
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:
        if sys.platform != 'darwin':
            raise
        os.close(os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
        try:
            os.replace(src, dst)
        except BaseException:
            os.unlink(dst)
            raise


def publish(src, path):
    for dst in candidates(path):
        try:
            if os.name == 'nt':
                os.rename(src, dst)  # Windows：目标已存在时失败。
            else:
                link_new(src, dst)
                src.unlink(missing_ok=sys.platform == 'darwin')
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
