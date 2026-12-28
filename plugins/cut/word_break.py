"""逐字转写的中文词界。与 gfx 的 words.py 同用系统词典，各插件须能独立加载。只用操作系统自带的 ICU，不传出正文。"""

import ctypes
from functools import lru_cache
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
        return None
    # 这里只传基本平面汉字，UTF-16 单元的下标与 Python 字符下标一致。
    text = ctypes.create_string_buffer(run.encode('utf-16-le'))
    error = ctypes.c_int32()
    it = lib.ubrk_open(1, b'zh', text, len(run), ctypes.byref(error))
    if not it:
        return None
    try:
        if error.value > 0:
            return None
        result = []
        i = 0
        while i < len(run):
            j = lib.ubrk_next(it)
            if j <= i or j > len(run):
                return None
            result.append(run[i:j])
            i = j
        return tuple(result)
    finally:
        lib.ubrk_close(it)


def groups(tokens):
    """仅合并连续的单字汉字时间项。不拆转写已经给出的多字词。"""
    i = 0
    while i < len(tokens):
        j = i
        while j < len(tokens) and len(tokens[j]) == 1 and '\u3400' <= tokens[j] <= '\u9fff':
            j += 1
        if j-i < 2:
            yield i, i+1, True
            i += 1
            continue
        run = ''.join(tokens[i:j])
        words = chinese(run)
        for word in words or run:
            yield i, i+len(word), words is not None
            i += len(word)
