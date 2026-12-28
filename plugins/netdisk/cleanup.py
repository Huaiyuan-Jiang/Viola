"""清理副本时的最后一次核对。每个插件可单独安装，网盘随包带同一份，由同步测试核对。"""
import contextlib
import os


def can_remove(recorded, current, digest, outside):
    """必须是登记的那一份，内容仍相同，而且另有一份已核对的原件。"""
    return bool(recorded and current == recorded and digest and outside == digest)


@contextlib.contextmanager
def locked(path, remove=False):
    if os.name != 'nt':
        with open(path, 'rb') as f:
            yield f
        return
    import ctypes
    import msvcrt
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.CreateFileW.restype = ctypes.c_void_p
    # GENERIC_READ，删除时另要 DELETE 和 FILE_WRITE_ATTRIBUTES。只许其他人读。
    handle = api.CreateFileW(str(path), 0x80000000 | (0x10100 if remove else 0), 1,
                             None, 3, 0x00200000, None)  # OPEN_EXISTING, OPEN_REPARSE_POINT
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    with os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), 'rb') as f:
        yield f
