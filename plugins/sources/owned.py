"""只通过核过的文件句柄删除。Windows 上禁止同时写入、替换名字。"""
import contextlib
import hashlib
import os
import stat
import sys
from pathlib import Path

from .cleanup import can_remove, locked

NO_EX = {1, 50, 87}   # 系统回「没有这个功能、不支持、参数不对」：这个盘不认这种删除办法


def digest(stream):
    return hashlib.file_digest(stream, 'sha256').hexdigest()


def fingerprint(path):
    with open(path, 'rb') as f:
        return digest(f)


def identity(st):
    return [st.st_dev, st.st_ino] if st.st_ino and stat.S_ISREG(st.st_mode) else None


def alike(a, b):
    """两个 [卷号, 文件号] 说的是不是同一个文件。苹果的卷号每次开机、每次插上硬盘都可能换一个，记在账里的只认文件号；内容另外核对。"""
    return a[1] == b[1] if sys.platform == 'darwin' and a and b else a == b


def _drop_name(path, held):
    """苹果上只去掉这一个名字：去掉以后这份数据要是一个名字都不剩（原名恰好在这一瞬间被别的程序删了），照手里开着的写回来，算没删成。"""
    mode = os.fstat(held.fileno()).st_mode
    path.unlink()
    if os.fstat(held.fileno()).st_nlink:
        return True
    held.seek(0)
    with open(path, 'xb') as f:
        while chunk := held.read(8 * 2 ** 20):
            f.write(chunk)
    os.chmod(path, stat.S_IMODE(mode))
    return False


def set_info(f, kind, info):
    import ctypes
    import msvcrt
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    handle = ctypes.c_void_p(msvcrt.get_osfhandle(f.fileno()))
    if not api.SetFileInformationByHandle(handle, kind, ctypes.byref(info), ctypes.sizeof(info)):
        raise ctypes.WinError(ctypes.get_last_error())


def set_attributes(f, attrs):
    import ctypes
    set_info(f, 0, (ctypes.c_longlong * 5)(0, 0, 0, 0, attrs or 128))


def drop_name(f, attrs):
    """去掉这个句柄打开的那一个名字，保留其余硬链接和它们的只读（FileDispositionInfoEx）。回真是用了老办法。
    U 盘常用的格式和有些网络盘不认这种，改用老办法 FileDispositionInfo：一样只认这个句柄，删不到别的文件。
    只读的它不肯删，先去掉只读，没删成就放回去。删成以后这个句柄只能关掉，别的名字的只读由外面放回。"""
    import ctypes
    try:
        set_info(f, 21, ctypes.c_ulong(1 | 2 | 16))
        return False
    except OSError as error:
        if error.winerror not in NO_EX:
            raise
    if attrs & 1:
        set_attributes(f, attrs & ~1)
    try:
        set_info(f, 4, ctypes.c_int(1))
    except OSError:
        if attrs & 1:
            set_attributes(f, attrs)
        raise
    return True


def discard(path, expected, sha, source, source_id, *, link=False, restore=False, on_restore=None):
    """不能确认就留着。外面的文件必须是原件，不能是指回自己的快捷方式。
    硬链接（link）：两个名字都锁着，卷号、文件号又一样，就是同一份数据，去掉一个名字，数据还在另一个名字下。不用读内容，几十 GB 的也马上好。
    复制来的是另一份数据，两边都要整份核过。"""
    path, source = Path(path), Path(source)
    if not expected or not (sha or link) or not source_id or not source.is_absolute() or path == source:
        return False
    mac = sys.platform == 'darwin'
    if link and os.name != 'nt' and not mac:
        return False  # 普通打开不能阻止其他进程删掉原名。
    with contextlib.ExitStack() as stack:
        # Windows 对两个名字分别检查删除共享。先锁原名，最后才释放，覆盖项目句柄关闭时的删除。
        try:
            if not stat.S_ISREG(source.lstat().st_mode) or source.resolve() == path.resolve():
                return False
            other = stack.enter_context(locked(source))
        except FileNotFoundError:
            return False
        now = identity(os.fstat(other.fileno()))
        if not now or not alike(now, source_id) or not mac and (now == expected) != link:
            return False
        with locked(path, True) as target:
            st = os.fstat(target.fileno())
            here = identity(st)
            if not alike(here, expected) or (link and st.st_nlink < 2):
                return False
            if mac:
                if (now == here) != link:   # 两个都是现在量的，卷号也要对上：文件号碰巧一样的另一个盘上的文件不算
                    return False
                expected = here
            if link:
                if identity(path.lstat()) != expected:
                    return False
            elif digest(target) != sha or not can_remove(expected, identity(path.lstat()), sha, digest(other)):
                return False
            attrs, again = getattr(st, 'st_file_attributes', 0), False
            if os.name == 'nt':
                old = drop_name(target, attrs)
                again = link and old and attrs & 1
                if link and restore and st.st_nlink == 2:
                    if not old:
                        set_attributes(target, attrs & ~1)
                    again = False
                    if on_restore:
                        on_restore(path)
            else:
                if mac and link:
                    if not _drop_name(path, target):
                        return False
                else:
                    path.unlink()
                if link and restore and os.fstat(target.fileno()).st_nlink == 1:
                    os.fchmod(target.fileno(), st.st_mode | stat.S_IWUSR)
        if again:   # 老办法删之前去掉了只读，原片还锁着，从原名上放回去
            with contextlib.suppress(OSError):
                os.chmod(source, stat.S_IREAD)
        return True
