"""一张图和它的说明一起公开：先放说明，最后才让图可见。取名、改名都用 new_files 那一套，整个 look 只有这一种存法：同名的已经有了就叫 _2、_3。"""
import os
from pathlib import Path

from . import new_files
from .temp_folder import TempFolder


def kept(asked, got, chained=False):
    """要的名字已经有了：说清原来那份没动、这次的叫什么。没撞名就一个字不加。chained：后面的命令会照名字去读它，一起提醒换名字。"""
    if str(asked) == str(got):
        return ''
    return f'{asked} 已经有了，原来那份没动，这次的存成 {got}。' + (f'后面的命令里写着 {asked} 的，都换成 {got}。' if chained else '')


def publish(target, write, companion=None):
    target.parent.mkdir(parents=True, exist_ok=True)
    with TempFolder(dir=target.parent) as folder:
        image = Path(folder) / target.name
        write(image)
        if not companion:
            return new_files.publish(image, target)
        path_for, text = companion
        note, body = path_for(image), text.encode('utf-8')
        note.write_bytes(body)
        for dest in new_files.candidates(target):
            extra = path_for(dest)
            if os.path.lexists(extra):
                continue
            placed = note.stat()
            try:
                new_files.publish(note, extra, number=False)
            except FileExistsError:
                continue
            try:
                return new_files.publish(image, dest, number=False)
            except OSError as exc:
                # 只收回自己刚放的说明。并发修改过的文件留在原处。
                if extra.exists() and os.path.samestat(placed, extra.stat()) and extra.read_bytes() == body:
                    new_files.publish(extra, note, number=False)
                if not isinstance(exc, FileExistsError):
                    raise
                if not note.exists():
                    note.write_bytes(body)
