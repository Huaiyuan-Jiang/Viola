"""在 Windows 上看 Mac 程序文件（Mach-O）：是哪种芯片的、签名和内容对不对得上、要的动态库在不在包里或系统里、最低要哪个 macOS。

    python -B tools/macho_check.py 某个Mac版压缩包.zip [--arch arm64|x86_64]
    python -B tools/macho_check.py 摆好的/小薇.app [--arch arm64|x86_64]      （也能是一个程序文件）

这是没有 Mac 时能做到的最细的检查，不等于在 Mac 上能跑：
- 苹果芯片的 Mac 不跑没有签名的程序（苹果开发者论坛上苹果技术支持的说法）。这里把每个程序文件的签名找出来，按签名里记的每一页的哈希重算一遍，
  对得上才算签名完整，这是 macOS 打开程序时内核要核的那一部分。签名是不是苹果认的身份（正式签名、公证）不在这里管。
- 动态库只认系统自带的位置（/usr/lib、/System）和相对程序自己的位置（@rpath、@loader_path、@executable_path）；写死在开发机上的路径
  （比如 /opt/homebrew/...）在用户的 Mac 上找不到，程序一开就会退出，这里报出来。
- 最低系统版本取每个程序文件里记的那一个，报全包里最高的那个：用户的 macOS 比它旧就打不开。
只读，不改任何文件，不联网。
"""
import argparse
import hashlib
import os
import stat
import struct
import sys
import zipfile
from pathlib import Path

CPU = {0x01000007: 'x86_64', 0x0100000c: 'arm64'}
LC_CODE_SIGNATURE, LC_BUILD_VERSION, LC_VERSION_MIN_MACOSX = 0x1d, 0x32, 0x24
DYLIB_CMDS = {0xc, 0x80000018, 0x8000001f, 0x20, 0x80000023}   # 要加载的动态库：普通、可缺、转出、延迟、向上
LC_ID_DYLIB, LC_RPATH = 0xd, 0x8000001c
SYSTEM_PREFIXES = ('/usr/lib/', '/System/')
RELATIVE_PREFIXES = ('@rpath/', '@loader_path/', '@executable_path/')
CD_MAGIC, SUPERBLOB_MAGIC = 0xfade0c02, 0xfade0cc0
HASHES = {1: 'sha1', 2: 'sha256', 3: 'sha256', 4: 'sha384'}
FLAG_ADHOC, FLAG_LINKER = 0x2, 0x20000


def is_macho(head):
    return head[:4] in (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf')


def slices(data):
    """[(芯片名, 起点, 长度)]。胖程序（一个文件里装几种芯片）拆开给。"""
    if data[:4] == b'\xcf\xfa\xed\xfe':
        cpu = struct.unpack_from('<I', data, 4)[0]
        return [(CPU.get(cpu, hex(cpu)), 0, len(data))]
    if data[:4] in (b'\xca\xfe\xba\xbe', b'\xca\xfe\xba\xbf'):
        wide = data[:4] == b'\xca\xfe\xba\xbf'
        count = struct.unpack_from('>I', data, 4)[0]
        if count > 32:   # Java 的 class 文件也以 cafebabe 开头，那时这里是版本号，不是程序
            return []
        out, at = [], 8
        for _ in range(count):
            if wide:
                cpu, _sub, off, size, _align, _r = struct.unpack_from('>IIQQII', data, at); at += 32
            else:
                cpu, _sub, off, size, _align = struct.unpack_from('>IIIII', data, at); at += 20
            out.append((CPU.get(cpu, hex(cpu)), off, size))
        return out
    return []


def version(v):
    return f'{v >> 16}.{(v >> 8) & 0xff}.{v & 0xff}'


def load_commands(body):
    ncmds, size = struct.unpack_from('<II', body, 16)
    at, end = 32, 32 + size
    for _ in range(ncmds):
        if at + 8 > end:
            break
        cmd, cmdsize = struct.unpack_from('<II', body, at)
        if cmdsize < 8:
            break
        yield cmd, at, cmdsize
        at += cmdsize


def c_string(body, at, limit):
    raw = body[at:limit]
    return raw.split(b'\0', 1)[0].decode('utf-8', 'replace')


def check_signature(body, dataoff, datasize):
    """回 (问题或 None, 签名的种类)。按 CodeDirectory 里记的每一页哈希重算。"""
    blob = body[dataoff:dataoff + datasize]
    if len(blob) < 12 or struct.unpack_from('>I', blob, 0)[0] != SUPERBLOB_MAGIC:
        return '签名块认不出来', None
    count = struct.unpack_from('>I', blob, 8)[0]
    directories = []
    for i in range(count):
        kind, off = struct.unpack_from('>II', blob, 12 + 8 * i)
        if kind == 0 or 0x1000 <= kind < 0x1005:   # 主 CodeDirectory 和备用的几份
            directories.append(off)
    if not directories:
        return '签名里没有 CodeDirectory', None
    flavor = None
    for off in directories:
        magic, _length, ver, flags, hash_off, _ident, _nspecial, ncode, limit = struct.unpack_from('>IIIIIIIII', blob, off)
        if magic != CD_MAGIC:
            return 'CodeDirectory 认不出来', None
        hash_size, hash_type, _platform, page_shift = struct.unpack_from('>BBBB', blob, off + 36)
        if ver >= 0x20300:
            limit64 = struct.unpack_from('>Q', blob, off + 56)[0]
            limit = limit64 or limit
        algo = HASHES.get(hash_type)
        if not algo:
            return f'不认得的哈希种类 {hash_type}', None
        page = 1 << page_shift if page_shift else limit
        for n in range(ncode):
            start = n * page
            want = blob[off + hash_off + n * hash_size: off + hash_off + (n + 1) * hash_size]
            got = hashlib.new(algo, body[start:min(start + page, limit)]).digest()[:hash_size]
            if got != want:
                return f'第 {n} 页的哈希和签名里记的对不上（内容在签名以后被改过）', None
        if flavor is None:
            flavor = '临时签名（链接器加的）' if flags & FLAG_LINKER else '临时签名' if flags & FLAG_ADHOC else '带身份的签名'
    return None, flavor


def inspect(data):
    """一个程序文件的检查结果：[{arch, signed, problem, dylibs, minos}]。"""
    out = []
    for arch, off, size in slices(data):
        body = data[off:off + size]
        item = {'arch': arch, 'signature': None, 'problem': None, 'dylibs': [], 'minos': None, 'kind': struct.unpack_from('<I', body, 12)[0]}
        for cmd, at, cmdsize in load_commands(body):
            if cmd == LC_CODE_SIGNATURE:
                dataoff, datasize = struct.unpack_from('<II', body, at + 8)
                item['problem'], item['signature'] = check_signature(body, dataoff, datasize)
            elif cmd in DYLIB_CMDS:
                item['dylibs'].append(c_string(body, at + struct.unpack_from('<I', body, at + 8)[0], at + cmdsize))
            elif cmd == LC_BUILD_VERSION:
                item['minos'] = struct.unpack_from('<I', body, at + 12)[0]
            elif cmd == LC_VERSION_MIN_MACOSX and item['minos'] is None:
                item['minos'] = struct.unpack_from('<I', body, at + 8)[0]
        if item['signature'] is None and item['problem'] is None and arch == 'arm64':
            item['problem'] = '没有签名（苹果芯片上跑不了）'   # Intel 的程序不签也能跑（苹果技术支持的表），只记数
        out.append(item)
    return out


def resolve(path, links, depth=0):
    """压缩包里的一个路径，把经过的符号链接都展开，回展开后的路径；绕圈或跳出包外回 None。"""
    if depth > 16:
        return None
    parts = []
    pieces = path.split('/')
    for i, piece in enumerate(pieces):
        if piece == '..':
            if not parts:
                return None
            parts.pop()
            continue
        if piece in ('', '.'):
            continue
        parts.append(piece)
        here = '/'.join(parts)
        if here in links:
            rest = '/'.join(pieces[i + 1:])
            target = links[here]
            if target.startswith('/'):
                return None
            base = '/'.join(parts[:-1])
            return resolve('/'.join(x for x in (base, target, rest) if x), links, depth + 1)
    return '/'.join(parts)


def check_zip(path, arch=None):
    """检查一个 Mac 版压缩包。回 (问题列表, 统计)。"""
    with zipfile.ZipFile(path) as z:
        infos = {info.filename: info for info in z.infolist() if not info.is_dir()}

        def read(name, limit=None):
            with z.open(infos[name]) as f:
                return f.read(limit) if limit else f.read()
        return check_entries({name: info.external_attr >> 16 for name, info in infos.items()}, read, arch)


def check_folder(path, arch=None):
    """检查一个摆好的 .app（或任何文件夹、单个程序文件），和 check_zip 同一套。名字从它的上一级文件夹算起。"""
    top = Path(path).resolve()
    if top.is_file():
        found = [top]
    else:
        found = []
        for folder, dirs, names in os.walk(top):
            found += [Path(folder) / n for n in names] + [Path(folder) / d for d in dirs if (Path(folder) / d).is_symlink()]
    where = {f.relative_to(top.parent).as_posix(): f for f in found}

    def read(name, limit=None):
        f = where[name]
        if f.is_symlink():
            return os.readlink(f).encode('utf-8')
        with open(f, 'rb') as h:
            return h.read(limit) if limit else h.read()
    modes = {name: f.lstat().st_mode for name, f in where.items()}
    if os.name == 'nt':   # Windows 上没有可执行权限这回事，不拿它当问题
        modes = {name: m | 0o111 for name, m in modes.items()}
    return check_entries(modes, read, arch)


def check_entries(modes, read, arch=None):
    """modes 是 {名字: Unix 权限}，read(名字, 只读前几个字节) 给内容（符号链接给它指向哪）。回 (问题列表, 统计)。"""
    problems, programs, newest, unsigned = [], 0, 0, 0
    newest_file = ''
    links = {name: read(name).decode('utf-8') for name, mode in modes.items() if stat.S_ISLNK(mode)}
    files = {name for name in modes if name not in links}
    folders = {'/'.join(parts[:n]) for parts in (f.split('/') for f in files) for n in range(1, len(parts))}
    for name, target in links.items():   # 符号链接要指到包里真有的东西（一路上经过的别的符号链接照样展开）
        resolved = resolve(name.rsplit('/', 1)[0] + '/' + target, links)
        if target.startswith('/') or resolved is None or not (resolved in files or resolved in folders):
            problems.append(f'符号链接 {name} 指向 {target}，包里没有')
    for name in (n for n in modes if n in files):
        if name.lower().endswith(('.exe', '.dll', '.pyd')):
            problems.append(f'混进了 Windows 的文件：{name}')
        if not is_macho(read(name, 8)):
            continue
        parts = inspect(read(name))
        if not parts:
            continue
        programs += 1
        if arch and arch not in [p['arch'] for p in parts]:
            problems.append(f'{name} 里没有 {arch}（只有 {"、".join(p["arch"] for p in parts)}）')
        executable = modes[name] & 0o111
        for p in parts:
            if arch and p['arch'] != arch:
                continue
            if p['signature'] is None and not p['problem']:
                unsigned += 1
            if p['problem']:
                problems.append(f'{name}（{p["arch"]}）：{p["problem"]}')
            if p['kind'] == 2 and not executable:   # 主程序要有可执行权限，不然 macOS 起不来
                problems.append(f'{name} 是程序，但没给它可执行权限')
            for lib in p['dylibs']:
                if not lib.startswith(SYSTEM_PREFIXES + RELATIVE_PREFIXES):
                    problems.append(f'{name} 要加载 {lib}，用户的 Mac 上没有这个位置')
            if p['minos'] and p['minos'] > newest:
                newest, newest_file = p['minos'], name
    stats = {'programs': programs, 'links': len(links), 'files': len(files), 'min_macos': version(newest) if newest else None, 'min_macos_from': newest_file, 'unsigned_intel': unsigned}
    return problems, stats


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('path', help='压缩包、.app 或一个程序文件')
    parser.add_argument('--arch', choices=('arm64', 'x86_64'))
    args = parser.parse_args()
    check = check_zip if zipfile.is_zipfile(args.path) and not is_macho(open(args.path, 'rb').read(8)) else check_folder
    problems, stats = check(args.path, args.arch)
    print(f'程序文件 {stats["programs"]} 个，符号链接 {stats["links"]} 个，文件 {stats["files"]} 个；最低要 macOS {stats["min_macos"]}（{stats["min_macos_from"]}）；Intel 程序没签名的 {stats["unsigned_intel"]} 个（Intel 上不签也能跑）。')
    for line in problems:
        print('问题：' + line)
    print('没发现问题。' if not problems else f'共 {len(problems)} 个问题。')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
