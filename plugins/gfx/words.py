"""字卡专用的中文词界。只用操作系统自带的 ICU，不传出正文。"""

import ctypes
from functools import lru_cache
import re
import sys


@lru_cache(maxsize=1)
def library():
    # 仅从系统目录载入，不能从项目目录搜索动态库。苹果的在系统共享缓存里，盘上看不到这个文件，照这个路径能打开。
    try:
        if sys.platform == 'darwin':
            dll = ctypes.CDLL('/usr/lib/libicucore.dylib')
        else:
            dll = ctypes.CDLL('icu.dll', winmode=0x800) if hasattr(ctypes, 'WinDLL') else None
        if dll is None:
            return None
        ptr = ctypes.c_void_p
        unit = ctypes.c_int32
        dll.ubrk_open.argtypes = [unit, ctypes.c_char_p, ptr, unit, ctypes.POINTER(unit)]
        dll.ubrk_open.restype = ptr
        dll.ubrk_next.argtypes = [ptr]
        dll.ubrk_next.restype = unit
        dll.ubrk_close.argtypes = [ptr]
        dll.ubrk_close.restype = None
        return dll
    except (AttributeError, OSError):
        return None


@lru_cache(maxsize=256)
def chinese(run):
    lib = library()
    if lib is None or not all('\u3400' <= c <= '\u9fff' for c in run):
        return tuple(run)
    # 这里只传基本平面汉字，UTF-16 单元的下标与 Python 字符下标一致。
    text = ctypes.create_string_buffer(run.encode('utf-16-le'))
    error = ctypes.c_int32()
    it = lib.ubrk_open(1, b'zh', text, len(run), ctypes.byref(error))
    if not it:
        return tuple(run)
    try:
        if error.value > 0:
            return tuple(run)
        result = []
        i = 0
        while i < len(run):
            j = lib.ubrk_next(it)
            if j <= i or j > len(run):
                return tuple(run)
            result.append(run[i:j])
            i = j
        return tuple(result)
    finally:
        lib.ubrk_close(it)


GROUP = re.compile(
    r"《[^《》\n]+》|「[^「」\n]+」|“[^“”\n]+”|[A-Za-z0-9'’\-.,!?;:%]+(?:[ \t]+[A-Za-z0-9'’\-.,!?;:%]+)*[ \t]*|[\u3400-\u9fff]+|\s+|."
)


def atoms(text, width, limit):
    groups = []
    for block in GROUP.findall(text):
        if '\u3400' <= block[0] <= '\u9fff':
            pieces = chinese(block)
            if (
                groups
                and re.search(r'[a-zA-Z0-9]\s+$', groups[-1])
                and len(pieces[0]) == 1
                and width(groups[-1] + pieces[0]) <= limit
            ):
                groups[-1] += pieces[0]
                pieces = pieces[1:]
            for word in pieces:
                # 系统分词可能把末尾的单字谓语并进副词。它可以和下一行的宾语一起排。
                if len(word) >= 3 and word[-1] in '有是会能在让要' and width(word) <= limit:
                    groups.extend((word[:-1], word[-1]))
                elif width(word) > limit:
                    groups.extend(word)
                else:
                    groups.append(word)
        elif width(block.rstrip()) <= limit:
            groups.append(block)
        elif block.startswith(('《', '「', '“')):
            groups.extend([block[0], *atoms(block[1:-1], width, limit), block[-1]])
        else:
            groups.extend(re.findall(r'\S+\s*|\s+', block))
    return groups or ['']
