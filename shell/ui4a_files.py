"""Write UI4A artifacts while keeping their parent directories bound to the operation."""
from contextlib import ExitStack
import ctypes
import json
import os
from pathlib import Path
import re
import stat
import sys
import uuid

MAX_BYTES = 2 * 1024 * 1024
REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT
AUDIT = '.ui4a-audit.jsonl'
PREVIOUS = '.ui4a-audit.previous.jsonl'


def windows_handle(path, access, how):
    from ctypes import wintypes as w
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.CreateFileW.restype = w.HANDLE
    api.CreateFileW.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE)
    api.GetFileInformationByHandleEx.argtypes = (w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD)
    api.CloseHandle.argtypes = (w.HANDLE,)
    # Share reads only. Reject reparse points and keep the opened directory from being moved or retargeted.
    handle = api.CreateFileW(str(path), access, 1, None, how, 0x02200000, None)
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    attrs = (w.DWORD * 2)()
    if not api.GetFileInformationByHandleEx(handle, 9, attrs, ctypes.sizeof(attrs)) or attrs[0] & REPARSE:
        api.CloseHandle(handle)
        raise OSError('文件路径里带了快捷方式或链接，不能写。')
    return handle, api.CloseHandle, attrs[0]


class Directory:
    def __init__(self, folder, first_new, stack, above=None):
        """above: the real folder the project sits in (the folders above a project may be junctions or OneDrive's); from the
        project folder down every part is looked at. None: from the drive's root."""
        self.fd = None
        self.path = folder
        self.flags = {}
        chain = [p for p in [*reversed(folder.parents), folder] if above is None or p != above and p.is_relative_to(above)]
        if os.name == 'nt':
            for part in chain:
                if part.is_relative_to(first_new):
                    part.mkdir(exist_ok=True)
                handle, close, attrs = windows_handle(part, 0x80, 3)  # FILE_READ_ATTRIBUTES / OPEN_EXISTING
                stack.callback(close, handle)
                if not attrs & stat.FILE_ATTRIBUTE_DIRECTORY:
                    raise OSError('保存位置不是文件夹。')
        else:
            if above is not None:
                self.fd = os.open(str(above), os.O_RDONLY | os.O_DIRECTORY)
                stack.callback(os.close, self.fd)
            for part in chain:
                name = part.name if self.fd is not None else str(part)
                if part.is_relative_to(first_new):
                    try:
                        os.mkdir(name, dir_fd=self.fd)
                    except FileExistsError:
                        pass
                self.fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=self.fd)
                stack.callback(os.close, self.fd)
            self.flags = {'dir_fd': self.fd}

    def leaf(self, name):
        return self.path / name if self.fd is None else name

    def regular(self, name):
        try:
            st = os.lstat(self.leaf(name), **self.flags)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or getattr(st, 'st_file_attributes', 0) & REPARSE:
            raise OSError('只能写项目里的普通文件。')
        return st

    def open(self, name, *, create, append=False):
        if os.name == 'nt':
            import msvcrt
            handle, close, attrs = windows_handle(self.leaf(name), 0x40000000, 1 if create else 3)
            try:
                if attrs & stat.FILE_ATTRIBUTE_DIRECTORY:
                    raise OSError('只能写项目里的普通文件。')
                return msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY | (os.O_APPEND if append else 0))
            except BaseException:
                close(handle)
                raise
        flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        flags |= (os.O_CREAT | os.O_EXCL) if create else 0
        return os.open(name, flags | (os.O_APPEND if append else 0), 0o600, dir_fd=self.fd)

    def verify(self, name, fd):
        opened, current = os.fstat(fd), self.regular(name)
        if (current is None or not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1
                or not os.path.samestat(opened, current)):
            raise OSError('文件刚变过，再试一次。')
        return opened

    def replace(self, source, target):
        self.regular(target)
        os.replace(self.leaf(source), self.leaf(target), src_dir_fd=self.fd, dst_dir_fd=self.fd)

    def write(self, name, data):
        self.regular(name)
        temp = '.ui4a-tmp-' + uuid.uuid4().hex
        fd = self.open(temp, create=True)
        identity = None
        try:
            with os.fdopen(fd, 'wb') as stream:
                identity = self.verify(temp, stream.fileno())
                stream.write(data)
            current = self.regular(temp)
            if current is None or not os.path.samestat(identity, current):
                raise OSError('暂存文件刚变过，再试一次。')
            self.replace(temp, name)
        finally:
            try:
                current = self.regular(temp)
                if identity is not None and current is not None and os.path.samestat(identity, current):
                    os.unlink(self.leaf(temp), **self.flags)
            except OSError:
                pass

    def audit(self, data):
        previous = self.regular(AUDIT)
        if previous is not None and previous.st_size + len(data) > MAX_BYTES:
            self.replace(AUDIT, PREVIOUS)
            previous = None
        fd = self.open(AUDIT, create=previous is None, append=True)
        with os.fdopen(fd, 'ab') as stream:
            current = self.verify(AUDIT, stream.fileno())
            if previous is not None and not os.path.samestat(previous, current):
                raise OSError('操作记录刚变过，再试一次。')
            stream.write(data)


BAD_CHARS = re.compile(r'[\\\x00-\x1f?#:<>|"*]')
BAD_NAME = re.compile(r'^[.]$|^[.]{2}$|[. ]$|^(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\.|$)', re.I)


def parts(rel):
    """和 ui4a-host.cjs 的 parts() 同一条规则：用 / 分开的几截，不许空的、. 和 ..、结尾是点或空格、系统保留名，不许反斜杠、冒号这类字符。
    Path 不会把 .. 化掉，原来只用 is_relative_to 比字面，../../x 照样写到项目外面。"""
    if not isinstance(rel, str) or not rel or BAD_CHARS.search(rel):
        raise OSError('文件路径无效。')
    names = rel.split('/')
    if any(not n or BAD_NAME.search(n) for n in names):
        raise OSError('文件路径无效。')
    return names


def main():
    op, folder, rel = sys.argv[1:]
    given = Path(os.path.abspath(folder))
    above = Path(os.path.realpath(given.parent))   # the folders above the project as they really are
    root = above / given.name / '.artifacts'
    names = parts(rel)
    parent, name = root.joinpath(*names[:-1]), names[-1]
    if not parent.is_relative_to(root):
        raise OSError('文件路径无效。')
    data = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise OSError('文本超过 2 MB。')
    with ExitStack() as stack:
        target = Directory(parent, root, stack, above)
        if op == 'audit':
            target.audit(data)
        else:
            target.write(name, data)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as error:
        print(json.dumps(str(error)), file=sys.stderr)
        sys.exit(1)
