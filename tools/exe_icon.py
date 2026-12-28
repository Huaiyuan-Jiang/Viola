"""给 exe 换图标和版本信息里的名字、读回核对，只用 Windows 自带的接口（kernel32 的资源更新），出包的电脑上不装任何东西。

    python -B tools/exe_icon.py check 图标.ico [--name 小薇] 甲.exe 乙.exe ...
        每个 exe 资源管理器显示的那个图标都和 图标.ico 逐帧一样（给了 --name 时版本信息里的文件说明、产品名也都是它）才退出 0

资源管理器给 exe 显示的是它资源里排在第一个的图标组（RT_GROUP_ICON）。Electron 自带的 electron.exe 只有一个图标组（编号 1，
英语 1033），里面是 Electron 的原子图标。set_icon 把 exe 里原有的图标组和图标帧都删掉，在原来第一个组的编号和语言上换成
.ico 里的所有帧；做完立刻读回核对，对不上就报错，不留一个看着像换了的 exe。
启动器（shell/make_launcher.py）编的时候就用 /win32icon 带上了图标，不用这里换，只用这里核对。
"""
import ctypes
import struct
import sys
from ctypes import wintypes
from pathlib import Path

RT_ICON, RT_GROUP_ICON = 3, 14
LOAD_AS_DATA = 0x2 | 0x20   # LOAD_LIBRARY_AS_DATAFILE | LOAD_LIBRARY_AS_IMAGE_RESOURCE：只读资源，不执行
EN_US = 1033


class IconError(Exception):
    pass


def ico_frames(data):
    """.ico 文件内容 → [(目录项前 12 个字节, 帧的字节), ...]。目录项前 12 字节是宽、高、颜色数、保留、平面数、位深、字节数。"""
    if len(data) < 6:
        raise IconError('不是 .ico 文件：太短。')
    reserved, kind, count = struct.unpack_from('<HHH', data)
    if reserved != 0 or kind != 1 or count == 0 or len(data) < 6 + 16 * count:
        raise IconError('不是 .ico 文件：文件头不对。')
    frames = []
    for i in range(count):
        head = data[6 + 16 * i: 6 + 16 * i + 12]
        size, offset = struct.unpack_from('<II', data, 6 + 16 * i + 8)
        if offset + size > len(data):
            raise IconError('.ico 文件不完整：有一帧超出文件末尾。')
        frames.append((head, data[offset:offset + size]))
    return frames


def _k32():
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.LoadLibraryExW.restype = wintypes.HMODULE
    k.LoadLibraryExW.argtypes = (wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD)
    k.FreeLibrary.argtypes = (wintypes.HMODULE,)
    k.FindResourceW.restype = wintypes.HANDLE
    k.FindResourceW.argtypes = (wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p)
    k.FindResourceExW.restype = wintypes.HANDLE
    k.FindResourceExW.argtypes = (wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD)
    k.LoadResource.restype = wintypes.HANDLE
    k.LoadResource.argtypes = (wintypes.HMODULE, wintypes.HANDLE)
    k.LockResource.restype = ctypes.c_void_p
    k.LockResource.argtypes = (wintypes.HANDLE,)
    k.SizeofResource.restype = wintypes.DWORD
    k.SizeofResource.argtypes = (wintypes.HMODULE, wintypes.HANDLE)
    k.EnumResourceNamesW.argtypes = (wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    k.EnumResourceLanguagesW.argtypes = (wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
    k.BeginUpdateResourceW.restype = wintypes.HANDLE
    k.BeginUpdateResourceW.argtypes = (wintypes.LPCWSTR, wintypes.BOOL)
    k.UpdateResourceW.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD, ctypes.c_void_p, wintypes.DWORD)
    k.EndUpdateResourceW.argtypes = (wintypes.HANDLE, wintypes.BOOL)
    return k


CALLBACK = getattr(ctypes, 'WINFUNCTYPE', ctypes.CFUNCTYPE)   # 别的系统上没有前一个：只为读得进这份文件，图标还是只在 Windows 上换
NAMES_CB = CALLBACK(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
LANGS_CB = CALLBACK(wintypes.BOOL, wintypes.HMODULE, ctypes.c_void_p, ctypes.c_void_p, wintypes.WORD, ctypes.c_void_p)


def _name(value):
    """资源名：小于 0x10000 的是编号，否则是指向字符串的指针（回调返回后就失效，当场读出来）。"""
    return value if value < 0x10000 else ctypes.wstring_at(value)


def _ref(name):
    return ctypes.c_void_p(name) if isinstance(name, int) else ctypes.c_wchar_p(name)


class _Module:
    """以数据文件方式打开 exe（不执行它），读资源。"""

    def __init__(self, exe):
        self.k = _k32()
        self.h = self.k.LoadLibraryExW(str(exe), None, LOAD_AS_DATA)
        if not self.h:
            raise IconError(f'打不开 {exe}（不是 Windows 程序，或者读不了）：错误 {ctypes.get_last_error()}')

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.k.FreeLibrary(self.h)

    def names(self, kind):
        found = []
        cb = NAMES_CB(lambda h, t, n, p: found.append(_name(n)) or True)
        self.k.EnumResourceNamesW(self.h, ctypes.c_void_p(kind), cb, None)   # 一个都没有时返回失败，当作空
        return found

    def langs(self, kind, name):
        found = []
        cb = LANGS_CB(lambda h, t, n, lang, p: found.append(lang) or True)
        self.k.EnumResourceLanguagesW(self.h, ctypes.c_void_p(kind), _ref(name), cb, None)
        return found

    def read(self, kind, name, lang=None):
        r = (self.k.FindResourceExW(self.h, ctypes.c_void_p(kind), _ref(name), lang) if lang is not None
             else self.k.FindResourceW(self.h, _ref(name), ctypes.c_void_p(kind)))
        if not r:
            return None
        size = self.k.SizeofResource(self.h, r)
        return ctypes.string_at(self.k.LockResource(self.k.LoadResource(self.h, r)), size)


def first_group(exe):
    """exe 里排第一的图标组（资源管理器显示的那个）的 [(目录项前 12 字节, 帧的字节), ...]；没有图标就是 []。"""
    with _Module(exe) as m:
        groups = m.names(RT_GROUP_ICON)
        if not groups:
            return []
        data = m.read(RT_GROUP_ICON, groups[0])
        count = struct.unpack_from('<HHH', data)[2]
        frames = []
        for i in range(count):
            head = data[6 + 14 * i: 6 + 14 * i + 12]
            icon_id = struct.unpack_from('<H', data, 6 + 14 * i + 12)[0]
            frames.append((head, m.read(RT_ICON, icon_id) or b''))
        return frames


def problem(exe, ico):
    """exe 显示的图标和 ico 不一样时说哪里不一样，一样就返回 None。"""
    try:
        want = ico_frames(Path(ico).read_bytes())
        have = first_group(exe)
    except (IconError, OSError) as e:
        return f'{Path(exe).name}：{e}'
    if not have:
        return f'{Path(exe).name} 里没有图标，资源管理器会显示 Windows 默认的程序图标。'
    if sorted(have) != sorted(want):
        return f'{Path(exe).name} 的图标不是 {Path(ico).name}（{len(have)} 帧，应该是 {len(want)} 帧且逐帧相同）。'
    return None


def set_icon(exe, ico):
    """把 exe 的图标换成 ico（原地改这个文件）。换完读回核对，不对就抛 IconError。"""
    frames = ico_frames(Path(ico).read_bytes())
    with _Module(exe) as m:
        groups = [(n, m.langs(RT_GROUP_ICON, n)) for n in m.names(RT_GROUP_ICON)]
        icons = [(n, m.langs(RT_ICON, n)) for n in m.names(RT_ICON)]
    group_name = groups[0][0] if groups else 1
    lang = groups[0][1][0] if groups and groups[0][1] else EN_US
    k = _k32()
    h = k.BeginUpdateResourceW(str(exe), False)
    if not h:
        raise IconError(f'改不了 {exe}：错误 {ctypes.get_last_error()}')
    keep = []   # 传给 UpdateResourceW 的缓冲在 EndUpdateResourceW 之前都要活着
    try:
        for kind, items in ((RT_GROUP_ICON, groups), (RT_ICON, icons)):
            for name, langs in items:
                for old in langs:
                    if not k.UpdateResourceW(h, ctypes.c_void_p(kind), _ref(name), old, None, 0):
                        raise IconError(f'删不掉 {Path(exe).name} 里原来的图标：错误 {ctypes.get_last_error()}')
        group = struct.pack('<HHH', 0, 1, len(frames))
        for i, (head, body) in enumerate(frames, 1):
            buf = ctypes.create_string_buffer(body, len(body))
            keep.append(buf)
            if not k.UpdateResourceW(h, ctypes.c_void_p(RT_ICON), ctypes.c_void_p(i), lang, buf, len(body)):
                raise IconError(f'写不进第 {i} 帧图标：错误 {ctypes.get_last_error()}')
            group += head + struct.pack('<H', i)
        buf = ctypes.create_string_buffer(group, len(group))
        keep.append(buf)
        if not k.UpdateResourceW(h, ctypes.c_void_p(RT_GROUP_ICON), _ref(group_name), lang, buf, len(group)):
            raise IconError(f'写不进图标组：错误 {ctypes.get_last_error()}')
    except BaseException:
        k.EndUpdateResourceW(h, True)   # 放弃，文件不动
        raise
    if not k.EndUpdateResourceW(h, False):
        raise IconError(f'{Path(exe).name} 的图标没写成：错误 {ctypes.get_last_error()}')
    with _Module(exe) as m:
        extra = len(m.names(RT_GROUP_ICON))
    if extra != 1:
        raise IconError(f'换完 {Path(exe).name} 里有 {extra} 个图标组，应该只有一个。')
    bad = problem(exe, ico)
    if bad:
        raise IconError(bad)


# ---- 版本信息里的名字 ----
# 任务管理器「进程」页、固定到开始菜单或任务栏时 Windows 起的默认名、防火墙提示，读的都是 exe 版本信息里的 FileDescription；
# 属性里的「产品名称」是 ProductName。Electron 自带的两个都是「Electron」。
RT_VERSION = 16
NAME_KEYS = ('FileDescription', 'ProductName')


def _parse(data, at=0):
    """版本信息资源（VS_VERSIONINFO）的一个块 → [键, 类型, 值的字节, [子块...]]，和它占的长度。"""
    length, value_len, kind = struct.unpack_from('<HHH', data, at)
    end = data.index(b'\0\0', at + 6)
    while (end - at - 6) % 2:   # 键是 UTF-16，结尾的两个 0 要落在双字节边界上
        end = data.index(b'\0\0', end + 1)
    key = data[at + 6:end].decode('utf-16-le')
    pos = (end + 2 + 3) & ~3
    size = value_len * 2 if kind == 1 else value_len
    value = data[pos:pos + size]
    pos = (pos + size + 3) & ~3
    children = []
    while pos < at + length:
        child, used = _parse(data, pos)
        children.append(child)
        pos = (pos + used + 3) & ~3
    return [key, kind, value, children], length


def _build(node):
    key, kind, value, children = node
    head = key.encode('utf-16-le') + b'\0\0'
    body = head + b'\0' * (-(6 + len(head)) % 4) + value
    for child in children:
        body += b'\0' * (-(6 + len(body)) % 4) + _build(child)
    value_len = len(value) // 2 if kind == 1 else len(value)
    return struct.pack('<HHH', 6 + len(body), value_len, kind) + body


def _strings(tree):
    """版本信息树里所有的字符串项（StringFileInfo 下每张表的每一条）。"""
    return [s for top in tree[3] if top[0] == 'StringFileInfo' for table in top[3] for s in table[3]]


def version_names(exe):
    """exe 版本信息里的 {键: 值}（只读 NAME_KEYS 这几项）；没有版本信息就是 {}。"""
    with _Module(exe) as m:
        names = m.names(RT_VERSION)
        data = m.read(RT_VERSION, names[0]) if names else None
    if not data:
        return {}
    tree, _ = _parse(data)
    return {s[0]: s[2].decode('utf-16-le').rstrip('\0') for s in _strings(tree) if s[0] in NAME_KEYS}


def name_problem(exe, name):
    """exe 版本信息里的 FileDescription、ProductName 不全是 name 时说出来，是就返回 None。"""
    try:
        have = version_names(exe)
    except IconError as e:
        return f'{Path(exe).name}：{e}'
    wrong = {k: have.get(k, '（没有）') for k in NAME_KEYS if have.get(k) != name}
    return f'{Path(exe).name} 版本信息里的名字不是「{name}」：{wrong}' if wrong else None


def set_version_names(exe, name):
    """把 exe 版本信息里的 FileDescription、ProductName 改成 name（原地改），别的项（版本号、公司、版权）不动。改完读回核对。"""
    with _Module(exe) as m:
        names = m.names(RT_VERSION)
        if not names:
            raise IconError(f'{Path(exe).name} 里没有版本信息。')
        langs = m.langs(RT_VERSION, names[0])
        data = m.read(RT_VERSION, names[0], langs[0])
    tree, _ = _parse(data)
    if tree[0] != 'VS_VERSION_INFO' or _build(tree) != data[:len(_build(tree))]:   # 原样拼不回来就不改，免得写坏（以后 Electron 换了资源的摆法会停在出包）
        raise IconError(f'{Path(exe).name} 的版本信息认不出来，没改。')
    found = 0
    for s in _strings(tree):
        if s[0] in NAME_KEYS:
            s[2] = name.encode('utf-16-le') + b'\0\0'
            found += 1
    if not found:
        raise IconError(f'{Path(exe).name} 的版本信息里没有 {"、".join(NAME_KEYS)}。')
    blob = _build(tree)
    k = _k32()
    h = k.BeginUpdateResourceW(str(exe), False)
    if not h:
        raise IconError(f'改不了 {exe}：错误 {ctypes.get_last_error()}')
    buf = ctypes.create_string_buffer(blob, len(blob))
    if not k.UpdateResourceW(h, ctypes.c_void_p(RT_VERSION), _ref(names[0]), langs[0], buf, len(blob)):
        k.EndUpdateResourceW(h, True)
        raise IconError(f'写不进版本信息：错误 {ctypes.get_last_error()}')
    if not k.EndUpdateResourceW(h, False):
        raise IconError(f'{Path(exe).name} 的版本信息没写成：错误 {ctypes.get_last_error()}')
    bad = name_problem(exe, name)
    if bad:
        raise IconError(bad)


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    args = sys.argv[1:]
    name = None
    if '--name' in args:
        at = args.index('--name')
        name = args[at + 1] if at + 1 < len(args) else None
        del args[at:at + 2]
    if len(args) < 3 or args[0] != 'check' or ('--name' in sys.argv and not name):
        print(__doc__)
        return 2
    ico, exes = args[1], args[2:]
    bad = 0
    for exe in exes:
        why = [w for w in (problem(exe, ico), name_problem(exe, name) if name else None) if w]
        bad += bool(why)
        print('不对  ' + '；'.join(why) if why else f'对  {exe}')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
