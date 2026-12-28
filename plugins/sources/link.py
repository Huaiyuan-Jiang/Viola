"""项目外的片源文件夹接进项目。窗口、无头命令和干活的 AI 都走这一份。

同一个盘：在项目的 素材/片源/<来源文件夹名>/ 里给每个片源文件做一个硬链接，不占第二份空间，原片的内容一个字节不动。
不同的盘、或者那个盘不支持硬链接：不悄悄复制，先报要复制几个、多大、粗估多久、盘上还剩多少，用户点头（copy=True）才复制。
每个接进来的文件从哪来记在项目的 .creator/外接片源.json。

硬链接和原片是同一份数据：往项目里这个名字上原地写（ffmpeg -y、open('w')、编辑器保存），原片跟着变。所以每个硬链接都设只读属性
（同一份数据，原片那个名字也显示只读），谁往上写都会被系统拒掉；取消接入（remove）只删项目里的名字，再把只读改回接之前的样子。
删项目里的名字不会删原片：一份数据有几个名字，删掉一个，别的名字照样在。
只用标准库，不引用 core，也不引用别的插件。
"""
import contextlib
import errno
import hashlib
import json
import os
import tempfile
import shutil
import stat
import sys
import time
import unicodedata
import uuid
from pathlib import Path

from . import owned

INTO = '素材/片源'
BOOK = '.creator/外接片源.json'
VIDEO = {'.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v', '.mts', '.ts', '.flv', '.wmv'}   # 和 cut 认的一样（plugins/cut/ops.py）
AUDIO = {'.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma'}
IMAGE = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
SUBS = {'.srt', '.ass', '.ssa', '.vtt'}
TAKE = VIDEO | AUDIO | IMAGE | SUBS   # 只接这些：没下完的（.qkdownloading、.part）、文档、程序都不接
MOST = 5000                # 一个文件夹最多接多少个文件
RATE = 100 * 2 ** 20       # 粗估复制速度：每秒 100 MB
KEEP_FREE = 2 * 2 ** 30    # 复制完，项目所在的盘上至少还留 2 GB
TEMP = '.复制中'            # 复制到一半的文件：.<名字>.复制中，复制完才换成正式的名字
CHUNK = 8 * 2 ** 20
ROOT_CONFIG_FOLDERS = {'windows', 'program files', 'program files (x86)', 'programdata'}   # 直接在盘根下的这几个，和任何一层的 AppData，下面的文件夹不接


def one_name(rel):
    """比名字用：苹果上 é、が、한 这类字在磁盘上常是拆开存的，人和 AI 打出来的是合着的，先收成一种。别的系统照原样。"""
    return unicodedata.normalize('NFC', rel) if sys.platform == 'darwin' else rel


class Bad(Exception):
    """说给用户或 AI 听的原因：哪里不对、下一步怎么办。"""


class Stopped(Exception):
    """复制途中被叫停。"""


def readonly(st):
    if os.name == 'nt':
        return bool(getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_READONLY)
    return not st.st_mode & stat.S_IWUSR


def why(error):
    """系统报错说给人听的那一句：OSError 只留原因，不带它附上的本机完整路径。"""
    if isinstance(error, OSError) and error.strerror:
        return error.strerror.strip().rstrip('。.') or type(error).__name__
    return type(error).__name__ if isinstance(error, OSError) else str(error)


def set_readonly(path, on):
    """只读属性跟着数据走：硬链接的任何一个名字设了，别的名字也是只读。"""
    mode = os.stat(path).st_mode
    os.chmod(path, (mode & ~0o222) if on else (mode | stat.S_IWUSR))


def linked(path):
    """符号链接、目录联接这类转到别处的东西（硬链接不算：它就是这份数据本身的一个名字）。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def shared(path):
    """这个文件是不是和别处共用数据（有不止一个名字），或者带只读属性。往这种文件上原地写，可能改到项目外面的原片。
    要写媒体文件的代码可以在写之前问一句：是就换一个新文件名写，别往上写。"""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and (st.st_nlink > 1 or readonly(st))


def size_words(n):
    return f'{n / 2 ** 30:.1f} GB' if n >= 2 ** 30 else f'{n / 2 ** 20:.0f} MB' if n >= 2 ** 20 else f'{max(n, 0) / 1024:.0f} KB'


def time_words(seconds):
    seconds = max(1, round(seconds))
    return f'约 {seconds} 秒' if seconds < 90 else f'约 {round(seconds / 60)} 分钟'


def _real(path):
    return Path(os.path.realpath(path))


def _within(base, path):
    try:
        rel = os.path.relpath(path, base)
    except ValueError:   # 不在同一个盘
        return False
    return rel != '.' and not rel.startswith('..') and not os.path.isabs(rel)


def _home(work):
    """项目的 .creator：要在项目里面，不能是转到别处的链接。"""
    home = Path(work) / '.creator'
    if linked(home) or (home.exists() and not _within(_real(work), _real(home))):
        raise Bad('项目里的 .creator 指到了项目外面，不往那里记。请用户把它换成普通文件夹。')
    return home


def read_book(work):
    path = Path(work) / BOOK
    try:
        book = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {'version': 1, 'folders': [], 'files': []}
    except (OSError, ValueError, RecursionError) as error:   # 几千层套着的也算读不出来
        raise Bad(f'项目里的 {BOOK} 读不出来（{why(error)}）。先别接新的片源，把这个文件发给开发团队看看。') from None
    if not isinstance(book, dict) or not isinstance(book.get('folders'), list) or not isinstance(book.get('files'), list):
        raise Bad(f'项目里的 {BOOK} 格式不对。先别接新的片源，把这个文件发给开发团队看看。')
    return book


def save_book(work, book):
    home = _home(work)
    home.mkdir(exist_ok=True)
    path = Path(work) / BOOK
    tmp = path.with_name(f'{path.name}.{uuid.uuid4().hex}.tmp')   # 同一个进程里几条线程同时记账，临时名各用各的
    tmp.write_text(json.dumps(book, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


@contextlib.contextmanager
def _book_lock(work, wait=30.0):
    """记账这一小步的锁，由系统持有（进程没了锁就放开）：读最新的账、合进这一次的改动、写回，中间别人插不进来。"""
    home = _home(work)
    home.mkdir(exist_ok=True)
    with open(home / '外接片源.lock', 'a+b') as f:
        end = time.monotonic() + wait
        while True:
            try:
                if os.name == 'nt':
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise Bad('另一位正在记接入的片源，过几秒再试一次。') from None
                time.sleep(0.05)
        try:
            yield
        finally:
            if os.name == 'nt':
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


def commit_book(work, start, book):
    """把这一次相对开始时 start 的改动（加了、改了、去掉了哪些文件和文件夹）合进现在最新的账再写回。
    接一个文件夹要很久，这期间别人接的、取消的照样留着，不会被这一次开始时读到的旧账盖掉。"""
    def by(rows, key):
        return {r.get(key): r for r in rows if isinstance(r, dict)}
    with _book_lock(work):
        latest = read_book(work)
        for kind, key in (('files', 'rel'), ('folders', 'into')):
            old, new, now = by(start[kind], key), by(book[kind], key), by(latest[kind], key)
            for k in old.keys() - new.keys():
                now.pop(k, None)
            for k, row in new.items():
                if old.get(k) != row:
                    now[k] = row
            latest[kind] = list(now.values())
        save_book(work, latest)


def _project(work):
    work = Path(work)
    if not work.is_dir():
        raise Bad(f'项目文件夹 {work} 不存在。')
    return _real(work)


def config_folder(real):
    """这个真实路径是不是系统或软件的配置文件夹：AppData 在哪一层都算；路径里有点开头或 $ 开头的一层也算；Windows、Program Files、ProgramData 这类只有直接在盘根下才算
    （数据盘里 素材库/Windows/录屏 这种题材文件夹不拦）。只看路径，不读环境变量。"""
    names = [part.lower() for part in Path(real).parts[1:]]   # 去掉盘符
    if sys.platform == 'darwin' and names:   # 苹果：系统的几个文件夹、程序文件夹、用户的「资源库」。iCloud 云盘和别家网盘的文件夹就在「资源库」里，那两处照接
        mine = names[2:] if names[0] == 'users' else []
        if (names[0] in ('system', 'library', 'private', 'usr', 'bin', 'sbin', 'etc', 'dev', 'cores', 'applications')
                or mine[:1] == ['library'] and mine[1:2] not in (['mobile documents'], ['cloudstorage'])):
            return True
    return 'appdata' in names or bool(names and names[0] in ROOT_CONFIG_FOLDERS) or any(n.startswith(('.', '$')) for n in names)   # 点开头、$ 开头的（.claude、.config、回收站）也是软件自己的位置，扫描时本来就不进，直接指到它们也不接


def _source(work, given):
    src = Path(str(given or '').strip().strip('"'))
    if not str(given or '').strip():
        raise Bad('要写片源文件夹的完整路径（从 / 写起），比如 sources add "/Volumes/片源所在的盘/文件夹/某部电影"。' if sys.platform == 'darwin'
                  else '要写片源文件夹的完整路径（从盘符写起），比如 sources add "片源所在的盘/文件夹/某部电影"。')
    if not src.is_absolute():
        raise Bad(f'片源文件夹要写完整的路径（从{" / " if sys.platform == "darwin" else "盘符"}写起），你写的是 {given}。')
    if not src.is_dir():
        raise Bad(f'没有找到文件夹 {given}。确认路径写对了；要接的是一个文件夹，不是单个文件。')
    real = _real(src)
    if real.parent == real or sys.platform == 'darwin' and str(real.parent) in ('/Volumes', '/System/Volumes'):
        raise Bad('不接整个盘，请指到放片源的那个文件夹。')
    if config_folder(real) and not _within(_real(Path(tempfile.gettempdir())), real):   # 系统临时文件夹不算配置目录
        raise Bad(f'{given} 在系统或软件的配置文件夹里，不接。片源请放在专门的片源文件夹里。')
    if real == work or _within(real, work) or _within(work, real):
        raise Bad('片源文件夹和项目文件夹是同一个、或者一个在另一个里面，不能这样接。片源请放在项目外面的文件夹里。')
    return real


def scan(src):
    """片源文件夹里要接的文件：[(绝对路径, 相对来源文件夹的路径, stat)]，按路径排好；和跳过的个数。
    不跟链接和目录联接走；点开头、$ 开头的文件夹（隐藏的、回收站）不进；没下完的、不是影音图和字幕的文件不接。"""
    found, skipped = [], 0
    for top, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if not d.startswith(('.', '$')) and not linked(os.path.join(top, d)))
        for name in sorted(files):
            path = Path(top) / name
            if name.startswith('.') or path.suffix.lower() not in TAKE or linked(path):
                skipped += 1
                continue
            try:
                st = os.stat(path)
            except OSError:
                skipped += 1
                continue
            found.append((path, path.relative_to(src).as_posix(), st))
            if len(found) > MOST:
                raise Bad(f'这个文件夹里要接的文件超过 {MOST} 个，一次接不了。请指到更小的那个文件夹，比如只放这一期片源的那个。')
    return found, skipped


def _folder_name(src, name):
    name = str(name or src.name).strip().replace('/', '_').replace('\\', '_').rstrip('. ')
    if not name or name.startswith('.') or any(c in name for c in ':*?"<>|') or any(ord(c) < 32 for c in name):
        raise Bad(f'「{name}」不能当文件夹名，请用 --name 换一个（不带 : * ? " < > |，不以点开头）。')
    return name


def _into(work, book, src, name):
    """这个来源接到项目里的哪个文件夹：接过的沿用原来那个；没接过的用来源文件夹的名字，占了就加 (2)、(3)。"""
    for folder in book['folders']:
        if os.path.normcase(folder.get('from', '')) == os.path.normcase(str(src)):
            return folder['into']
    base, used = _folder_name(src, name), {f.get('into') for f in book['folders']}
    for n in range(1, 100):
        into = f'{INTO}/{base}' + (f' ({n})' if n > 1 else '')
        if into not in used and not (work / into).exists():
            return into
    raise Bad(f'{INTO}/ 里叫 {base} 的文件夹太多了，请用 --name 换一个名字。')


def _same(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _same_disk(src_st, work):
    return src_st.st_dev == os.stat(work).st_dev


def _jump(path):
    """这一层本身是符号链接或目录联接（「挂载点」标记；不看 0x400 那一位，OneDrive 占位文件也有它）。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, 'st_reparse_tag', 0) == 0xA0000003


def _own_into(work):
    """接进来的位置 素材/片源：路上任何一层是指到别处的链接或目录联接、真实位置跑出项目，就不往里接。"""
    here = Path(work)
    for part in INTO.split('/'):
        here = here / part
        if os.path.lexists(here) and _jump(here):
            raise Bad(f'项目里的 {INTO} 或它上面的文件夹是链接或目录联接，指到了别处，不往里接。请用户把它换成普通文件夹。')
    if os.path.lexists(Path(work) / INTO) and not _within(_real(work), _real(Path(work) / INTO)):
        raise Bad(f'项目里的 {INTO} 真实位置在项目外面，不往里接。请用户把它换成普通文件夹。')


def _matches(e, st, path=None):
    if not st.st_ino or st.st_ino != e.get('ino') or st.st_dev != e.get('dev') and sys.platform != 'darwin':   # 苹果的卷号见 owned.alike
        return False
    return e.get('how') == 'link' or (e.get('how') == 'copy' and
        st.st_size == e.get('size') and st.st_mtime_ns == e.get('mtime')
        and path is not None and e.get('sha') == owned.fingerprint(path))


def plan(work, given, name=None):
    """先看不动：每个文件是做硬链接（link）、要复制（copy）、已经接过（have），还是项目里同名的位置被别的文件占着（clash）。"""
    work = _project(work)
    _own_into(work)
    src = _source(work, given)
    book = read_book(work)
    into = _into(work, book, src, name)
    found, skipped = scan(src)
    if not found:
        raise Bad(f'{src.name} 里没有找到视频、音频、图片或字幕文件（没下完的文件不算），没有可接的。')
    files = []
    for path, rel, st in found:
        target = work / into / rel
        if target.exists():
            how = 'have' if _same(target, path) or any(f.get('rel') == f'{into}/{rel}' and f.get('how') == 'copy' and f.get('size') == st.st_size
                                                         and st.st_ino and owned.alike(f.get('origin'), [st.st_dev, st.st_ino])
                                                         and f.get('mtime') == st.st_mtime_ns and _matches(f, target.lstat(), target)
                                                         and f['sha'] == owned.fingerprint(path) for f in book['files']) else 'clash'
        else:
            how = 'link' if _same_disk(st, work) else 'copy'
        files.append(dict(rel=f'{into}/{rel}', src=str(path), size=st.st_size, how=how))
    copy_bytes = sum(f['size'] for f in files if f['how'] == 'copy')
    free = shutil.disk_usage(work).free
    return dict(source=str(src), into=into, files=files, skipped=skipped,
                link=sum(f['how'] == 'link' for f in files), copy=sum(f['how'] == 'copy' for f in files),
                have=sum(f['how'] == 'have' for f in files), clash=[f['rel'] for f in files if f['how'] == 'clash'],
                copy_bytes=copy_bytes, copy_seconds=round(copy_bytes / RATE), free=free, enough=copy_bytes + KEEP_FREE <= free)


class SavedCopy(OSError):
    def __init__(self, tmp, error):
        self.tmp = tmp
        self.collision = isinstance(error, FileExistsError)
        super().__init__(str(error))

    def message(self, work):
        if not self.tmp:   # 原件还在，自己写的那份已经收掉
            return '改名没成功，可能正被别的程序占着，没有留下多余的文件。过一会儿同一条命令再跑一次'
        return f'改名没成功，请查看保留的文件 {self.tmp.relative_to(work).as_posix()}'


def _put_new(tmp, dst):
    """苹果上把写完整的临时文件放到 dst，已经有了就报 FileExistsError，不覆盖。盘不支持硬链接（移动硬盘常用的 exFAT）时先占住名字再换上去。"""
    try:
        os.link(tmp, dst)
        tmp.unlink()
        return
    except FileExistsError:
        raise
    except OSError as error:
        if isinstance(error, PermissionError) and error.errno != errno.EPERM:
            raise
    os.close(os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
    try:
        os.replace(tmp, dst)
    except BaseException:
        os.unlink(dst)
        raise


def _copy(src, dst, step):
    tmp = dst.parent / f'.{uuid.uuid4().hex}{TEMP}'
    if os.name == 'nt':
        import ctypes
        import msvcrt
        api = ctypes.WinDLL('kernel32', use_last_error=True)
        api.CreateFileW.restype = ctypes.c_void_p
        # CREATE_NEW，独占写入。进程中途退出时，Windows 关闭句柄就删除这份半成品。
        handle = api.CreateFileW(str(tmp), 0x40010000, 0, None, 1, 0, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
    else:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    complete = False
    try:
        with os.fdopen(fd, 'wb') as b, contextlib.ExitStack() as stack:
            if os.name == 'nt':
                owned.set_info(b, 4, ctypes.c_int(1))  # FileDispositionInfo
            a = stack.enter_context(open(src, 'rb'))
            sha = hashlib.sha256()
            while chunk := a.read(CHUNK):
                sha.update(chunk)
                b.write(chunk)
                step(len(chunk))
            st = os.fstat(a.fileno())
            if os.name == 'nt':
                b.flush()
                owned.set_info(b, 4, ctypes.c_int(0))
        complete = True
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        copied = tmp.stat()
        if os.name == 'nt':
            os.rename(tmp, dst)
            with contextlib.suppress(OSError):   # U 盘常用的格式改成更长的名字会换文件号，记改好以后的。内容另有校验值，中间被换掉也认得出
                copied = os.lstat(dst)
        elif sys.platform == 'darwin':
            _put_new(tmp, dst)
            copied = dst.stat()   # exFAT 上换了名字，文件号也会跟着换
        else:
            os.link(tmp, dst)
            tmp.unlink()
        return copied, owned.identity(st), sha.hexdigest()
    except BaseException as error:
        if complete:
            if isinstance(error, OSError):
                gone = False
                with contextlib.suppress(OSError):   # 原件还在、内容一样，就收掉自己刚写的这份，照平常的没复制成说
                    gone = owned.discard(tmp, owned.identity(tmp.stat()), sha.hexdigest(), src, owned.identity(st))
                if not gone:
                    raise SavedCopy(tmp, error) from error
                if not isinstance(error, FileExistsError):
                    raise SavedCopy(None, error) from error
        elif os.name != 'nt':  # Windows 写入时已由句柄负责收掉半份。
            with contextlib.suppress(OSError):
                tmp.unlink()
        raise


def _other_names(src):
    # Windows 可以枚举同一文件的其他硬链接，不用在原片上另写标记。
    import ctypes
    api = ctypes.WinDLL('kernel32')
    api.FindFirstFileNameW.restype = ctypes.c_void_p
    buf = ctypes.create_unicode_buffer(32768)
    length = ctypes.c_ulong(len(buf))
    handle = api.FindFirstFileNameW(str(src), 0, ctypes.byref(length), buf)
    if handle == ctypes.c_void_p(-1).value:
        return
    handle = ctypes.c_void_p(handle)
    try:
        while True:
            yield Path(src.drive + buf.value)
            length.value = len(buf)
            if not api.FindNextFileNameW(handle, ctypes.byref(length), buf):
                break
    finally:
        api.FindClose(handle)


def _mark(path, on=None):
    """苹果上查不到一份数据还有哪些别的名字，看不了别的项目的账：本来可写的原片，接的时候在它上面记一笔（扩展属性，不动内容和修改时间），
    别的项目再接时照着认。on 是真假就记上、去掉，不给就看有没有。记不上的照旧当它本来就是只读的。"""
    import ctypes
    text, size, flag = ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int
    try:
        lib, name, key = ctypes.CDLL(None), os.fsencode(path), b'viola.sources.writable'
        if on is None:
            lib.getxattr.argtypes, lib.getxattr.restype = (text, text, ctypes.c_void_p, size, ctypes.c_uint32, flag), ctypes.c_ssize_t
            return lib.getxattr(name, key, None, 0, 0, 0) >= 0
        if on:
            lib.setxattr.argtypes = (text, text, ctypes.c_void_p, size, ctypes.c_uint32, flag)
            return lib.setxattr(name, key, b'1', 1, 0, 0) == 0
        lib.removexattr.argtypes = (text, text, flag)
        return lib.removexattr(name, key, 0) == 0
    except (OSError, AttributeError, TypeError, ValueError, ctypes.ArgumentError):   # 这一笔只是帮忙，不能耽误接片源
        return False


def _original_readonly(src, st, projects):
    if not readonly(st) or st.st_nlink == 1:
        return readonly(st)
    if sys.platform == 'darwin':
        return not _mark(src)
    # 只继承其他项目核对过的原始属性，旧账或无法核实时保留只读。
    if os.name == 'nt':
        for name in list(_other_names(src)):
            if name == src:
                continue
            for root in name.parents:
                if not name.is_relative_to(root / INTO):
                    continue
                try:
                    if linked(_home(root) / Path(BOOK).name):
                        continue
                    if root not in projects:
                        projects[root] = {root / r['rel']: r for r in read_book(root)['files']
                                          if r.get('how') == 'link' and r.get('original_known')}
                    row = projects[root].get(name)
                    if row and _matches(row, st):
                        return row.get('was_readonly') is not False
                except (Bad, OSError, KeyError, AttributeError, TypeError):
                    continue
    return True


def add(work, given, name=None, copy=False, progress=None, stop=None):
    """接进来：能做硬链接的都做上并设只读；要复制的，copy=True 才复制，不然原样报回去等用户点头。
    progress({'index','count','name','done','total'}) 复制途中最多每 0.2 秒报一次；stop() 回真就停下，复制到一半的那个删掉。"""
    projects = {}
    p = plan(work, given, name)
    work = _project(work)
    book, now = read_book(work), time.strftime('%Y-%m-%dT%H:%M:%S')
    start = json.loads(json.dumps(book))
    if not any(f.get('into') == p['into'] for f in book['folders']):
        book['folders'].append({'into': p['into'], 'from': p['source'], 'at': now})
    done = dict(linked=[], copied=[], have=[f['rel'] for f in p['files'] if f['how'] == 'have'], clash=p['clash'], failed=[], need_copy=[])
    try:
        for f in p['files']:
            if f['how'] != 'link':
                continue
            target, src = work / f['rel'], Path(f['src'])
            target.parent.mkdir(parents=True, exist_ok=True)
            before = os.stat(src)
            was_readonly = _original_readonly(src, before, projects)
            try:
                os.link(src, target)
            except OSError as error:   # 这个盘不支持硬链接（FAT、exFAT、网络盘），或者没有权限：改成要复制
                f['how'], f['why'] = 'copy', why(error)
                continue
            if sys.platform == 'darwin' and not readonly(before):   # 设成只读以后就记不上了
                _mark(target, True)
            try:
                set_readonly(target, True)
            except OSError as error:   # 设不上只读就不留这个链接：没有保护的链接，写一下就改到原片
                ident = owned.identity(before)
                try:
                    undone = owned.discard(target, ident, None, src, ident, link=True)
                except OSError:
                    undone = False
                note = '没有接' if undone else '项目里的文件已保留，请核对后再用'
                done['failed'].append(dict(rel=f['rel'], why=f'设不上只读（{why(error)}），{note}', saved=not undone))
                continue
            book['files'] = [e for e in book['files'] if e.get('rel') != f['rel']] + [dict(
                rel=f['rel'], src=f['src'], how='link', size=f['size'], dev=before.st_dev, ino=before.st_ino, at=now,
                was_readonly=was_readonly, original_known=True)]   # 不记内容校验值：几十 GB 要读好几分钟，取消时卷号、文件号就认得出
            done['linked'].append(f['rel'])
        need = [f for f in p['files'] if f['how'] == 'copy']
        total = sum(f['size'] for f in need)
        if need and not copy:
            done['need_copy'] = [f['rel'] for f in need]
        elif need:
            free = shutil.disk_usage(work).free
            if total + KEEP_FREE > free:
                raise Bad(f'要复制 {size_words(total)}，项目所在的盘只剩 {size_words(free)}，复制完要至少留 {size_words(KEEP_FREE)}，没有复制。'
                          '先腾出地方，或者把片源放到项目所在的那个盘上再接（同一个盘不用复制）。')
            got, shown = [0], [0.0]
            for index, f in enumerate(need, 1):
                def step(n, index=index, f=f):
                    if stop and stop():
                        raise Stopped()
                    got[0] += n
                    if progress and (time.monotonic() - shown[0] >= 0.2 or got[0] >= total):
                        shown[0] = time.monotonic()
                        progress(dict(index=index, count=len(need), name=Path(f['rel']).name, done=got[0], total=total))
                target = work / f['rel']
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    st, origin, sha = _copy(f['src'], target, step)
                except SavedCopy as error:
                    if error.collision:
                        done['clash'].append(f['rel'])
                    done['failed'].append(dict(rel=f['rel'], why=error.message(work), saved=bool(error.tmp)))
                    continue
                except FileExistsError:
                    done['clash'].append(f['rel'])
                    continue
                book['files'] = [e for e in book['files'] if e.get('rel') != f['rel']] + [dict(
                    rel=f['rel'], src=f['src'], how='copy', origin=origin, sha=sha, dev=st.st_dev, ino=st.st_ino, size=st.st_size, mtime=st.st_mtime_ns, at=now)]
                done['copied'].append(f['rel'])
    except Stopped:
        done['stopped'] = True
    finally:
        commit_book(work, start, book)
    done.update(into=p['into'], source=p['source'], skipped=p['skipped'],
                copy_bytes=sum(f['size'] for f in p['files'] if f['rel'] in done['need_copy']),
                free=shutil.disk_usage(work).free)
    done['copy_seconds'] = round(done['copy_bytes'] / RATE)
    return done


def _legacy_copy(row):
    return row.get('how') == 'copy' and not any(k in row for k in ('sha', 'origin', 'dev', 'ino'))


def listing(work):
    """接进来的每个文件现在怎样：ok、gone（项目里这个名字被删了）、changed（这个名字现在是另一个文件了）。"""
    work = _project(work)
    book, out = read_book(work), []
    for e in book['files']:
        path = work / e['rel']
        try:
            st = os.lstat(path)
        except OSError:
            state = 'gone'
        else:
            state = 'legacy_copy' if _legacy_copy(e) else 'ok' if _matches(e, st, path) else 'changed'
        out.append(dict(e, state=state, origin_there=Path(e['src']).is_file()))
    return dict(folders=book['folders'], files=out)


def is_linked(work, rel):
    """项目里这个相对路径是不是接进来的片源（硬链接）。"""
    rel = str(rel).replace('\\', '/').strip('/')
    return any(one_name(e.get('rel') or '') == one_name(rel) and e.get('how') == 'link' for e in read_book(_project(work))['files'])


def remove(work, rel):
    """取消接入：只删项目里的名字（一个文件，或者 素材/片源/<名字> 整个文件夹接进来的那些），原片不动；
    硬链接的只读改回接之前的样子（还有别的项目接着它时留着只读）。只认 .creator/外接片源.json 里记着的，别的文件一概不删。"""
    work = _project(work)
    rel = str(rel or '').replace('\\', '/').strip().strip('/')
    book = read_book(work)
    start = json.loads(json.dumps(book))
    want = one_name(rel)
    hits = [e for e in book['files'] if one_name(e['rel']) == want or one_name(e['rel']).startswith(want + '/')] if rel else []
    if not hits:
        raise Bad(f'{rel or "（没写）"} 不是接进来的片源，没有删。只能取消 {INTO}/ 下面接进来的文件或文件夹，sources list 看有哪些。')
    removed, kept, busy, stuck, legacy_restored = [], [], [], [], []
    legacy_copies = []
    for e in hits:
        path = work / e['rel']
        if not _within(work / INTO, Path(os.path.normpath(path))):   # 记录里的位置不在 素材/片源 里（记录被手改过）：不碰它
            kept.append(e['rel'])
            continue
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            st = None
        except OSError:
            busy.append(e['rel'])
            continue
        if st is not None:
            if _legacy_copy(e):
                kept.append(e['rel'])
                legacy_copies.append(e['rel'])
                continue
            hard = e.get('how') == 'link'
            ident = [e.get('dev'), e.get('ino')]
            # 0.1.34、0.1.35 只给硬链接记卷号、文件号、大小和原来的只读属性。
            legacy = hard and 'sha' not in e and 'original_known' not in e and type(e.get('was_readonly')) is bool
            # 旧版遇到已有硬链接的只读原片也记 False。只在锁内确实恢复可写后提醒。
            restore = (legacy or e.get('original_known') is True) and e.get('was_readonly') is False
            try:
                if (not _within(work / INTO, _real(path)) or not owned.alike(owned.identity(st), ident)
                        or not hard and (e.get('how') != 'copy' or st.st_size != e.get('size') or st.st_mtime_ns != e.get('mtime'))
                        or (hard and st.st_nlink < 2) or _within(work, _real(e['src']))
                        or not owned.discard(path, ident, e.get('sha'), e['src'], ident if hard else e.get('origin'),
                                             link=hard, restore=restore,
                                             on_restore=legacy_restored.append if legacy else None)):
                    kept.append(e['rel'])
                    if hard:
                        continue
                else:
                    removed.append(e['rel'])
                    if sys.platform == 'darwin' and hard and restore:   # 最后一个项目也放手了，记的那一笔跟着去掉
                        with contextlib.suppress(OSError):
                            if os.stat(e['src']).st_nlink == 1:
                                _mark(e['src'], False)
            except OSError as error:   # 两种删除办法这个盘都不认的，再试也一样，另说
                (stuck if getattr(error, 'winerror', None) in owned.NO_EX else busy).append(e['rel'])
                continue
        book['files'].remove(e)
    folders = {rel.rsplit('/', 1)[0] for rel in removed}
    for folder in sorted(folders, key=len, reverse=True):   # 空了的文件夹一路删到 素材/片源 为止
        d = work / folder
        while d != work / INTO and _within(work / INTO, d):
            try:
                d.rmdir()
            except OSError:
                break
            d = d.parent
    book['folders'] = [f for f in book['folders'] if any(e['rel'].startswith(f['into'] + '/') for e in book['files'])]
    commit_book(work, start, book)
    return dict(removed=removed, kept=kept, busy=busy, stuck=stuck, legacy_restored=len(legacy_restored), legacy_copies=legacy_copies)
