"""原素材看守：成员干活时，项目里用户放进来的原片（素材/、加进来的素材/、拖进来的文件/ 下已有的文件）不被删、不被挪、不被改写。

成员能直接在命令行里动文件（有的底座在 Windows 上只能用完全访问模式跑），命令再怎么拦也拦不住绕开命令的那一下，所以在文件这一层守。
成员和用户在系统看来是同一个账号，文件这一层分不出谁是谁，所以在成员这一轮干活期间（它交给软件的后台命令跑着也算）挡（hold）：
软件这个进程给每个原片开一个只许别人读的句柄，别的程序照样能读（出片、预览不受影响），删、挪、改名、覆盖都被系统拒掉，带 -Force 也一样。
在底座起来之前就开好：有的底座命令跑完才说、有的不说，跟着命令开会被抢在前面。这一轮结束（做完、被停、出错）就放开；
进程崩了、关了，句柄由系统收回，什么都不留下，下次打开不用清。这期间用户在资源管理器里也动不了原片（发布说明写了）。
软件这个进程里跑的命令（成员发的 kit 命令也在这里跑）要删、挪、写原片时，审计钩子在动手前把关：成员发的、又不是 MAY 里的命令，直接拒；
用户的、或 MAY 里的（assets delete 自己会要用户确认），先放开那个句柄再让它做，命令跑完按新样子接着守（settle）。
一轮开始时记下每个原片的大小和修改时间，结束时对一遍：被软件之外删掉、改掉的告诉用户（不一定是成员干的，所以不打回成员）。
苹果的系统没有「不许别人动」的句柄，换一种守法（MAC 那几处）：开工时给每个原片留一份底（APFS 的 clone，不占地方也不花时间），这一轮
结束时不见了的放回原处；变了的分不出是成员还是用户自己改的，现在这份不动，把底收进项目里看得见的「原片备份」，再告诉用户。
点开头的文件夹、链接、目录联接不看守；云盘只在云上的占位文件不开句柄（开了会把整个文件下载下来）。只用标准库。
"""
import contextlib
import ctypes
import os
import stat
import sys
import threading
import time
import unicodedata
from pathlib import Path

ROOTS = ('素材', '加进来的素材', '拖进来的文件')   # 用户放原片的地方：素材/，窗口「添加素材」和拖进对话的（老项目叫 拖进来的文件）
MOST = 20000   # 一个项目最多看守这么多个文件，素材/ 先列
OWN = ('素材/音效',)   # 软件替成员放的（sfx 下的音效和署名表），不是用户的原片
SKIP = ('.lock', '.tmp', '.part', '.crdownload', '.qkdownloading', '.复制中')   # 别的程序写到一半的
CLOUD = 0x1000 | 0x40000 | 0x400000   # FILE_ATTRIBUTE_OFFLINE、RECALL_ON_OPEN、RECALL_ON_DATA_ACCESS：只在云上的占位文件
MAY = {('assets', 'delete'), ('assets', 'rename'), ('assets', 'group'), ('sources', 'remove')}   # 成员发的命令里，能动原片的只有这几条（删要用户确认，改名、分组不丢东西，取消接入只去掉项目里的链接或副本，项目外的原片不动）
NEWS = ('gone', 'changed', 'unreachable')
HELD_NOTE = '成员干活期间原片被保护着，看和播不受影响，干完就放开。这会儿在文件夹里暂时删不了、改不了名，Windows 要是提示文件在 Python 里打开着，是正常保护，不是出错。'   # 第一回锁上时对用户说一次（界面字定稿过）：资源管理器只会说文件在 Python 里打开着
UNHELD = '有原片未能锁住：{names}。'
MAC, KEPT = sys.platform == 'darwin', ('.creator', '原片留底')   # 苹果留底的地方：<项目>/.creator/原片留底/<进程号-开始的时刻-第几份>/<原来的位置>
BACKUP = '原片备份'   # 变了的原片，开工时的那份收在这儿给用户自己拿：<项目>/原片备份/<日期时刻>/<原来的位置>。扫素材的几处都跳过它
FRESH, READ = 30, 8   # 留底前这么多秒内还写过的，可能正在拷进来；收拾一回最多花这么多秒比内容，比不完的当不一样，多收一份不会丢东西
if MAC:
    NEWS += ('back', 'aside')
    HELD_NOTE = f'成员干活期间，小薇给素材里的原片都留了底。被删掉的，干完这一轮会自动放回原处；变了的，现在这份不动，原来那份会收进项目里的「{BACKUP}」文件夹，并在这里告诉你。'
    UNHELD = '有原片没能留底：{names}。项目放在 U 盘常用的 exFAT 这类格式的盘上时，系统做不到。它们要是被删掉或改动了，小薇放不回来，重要的请先自己备份一份。'
LIVE, GUARDS = set(), []   # 苹果：这个进程正在用的留底文件夹的名字；数到第几份了
LOCK, ACTOR = threading.RLock(), threading.local()   # ACTOR：这个线程正在替谁跑哪条命令
ACTIVE, HOOKED = {}, []   # 规整过的项目文件夹 -> 看守；审计钩子装过没有
REFUSED = ('{rel} 是用户的原片，不能直接删、挪或覆盖。只想从这一集里去掉，用 cut rm；要出新文件，换个名字存；'
           '用户确实要删原片，用 assets delete。')
if os.name == 'nt':
    _k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    _k32.CreateFileW.restype = ctypes.c_void_p
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]


def _plain(path):
    try:
        return os.path.normcase(os.path.abspath(os.fspath(path)))
    except (TypeError, ValueError):
        return None


def _hold(path):
    """只许别人读的句柄（GENERIC_READ，共享方式只有 FILE_SHARE_READ，不从云上取回）；开不了回 None。"""
    if os.name != 'nt':
        return None
    full = os.path.abspath(path)
    if len(full) >= 250 and not full.startswith('\\\\?\\'):
        full = '\\\\?\\UNC\\' + full[2:] if full.startswith('\\\\') else '\\\\?\\' + full
    handle = _k32.CreateFileW(full, 0x80000000, 0x1, None, 3, 0x80 | 0x00100000, None)   # OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_NO_RECALL
    return None if handle in (None, ctypes.c_void_p(-1).value) else handle


def _one(path):
    """认是不是同一个文件用的写法：苹果的盘不分大小写，é、が 这类字拆开存、合着写也算一个名字。别的系统照原样（_plain 已经换过）。"""
    return unicodedata.normalize('NFC', path).casefold() if MAC else path


class _Files(dict):
    """苹果用的原片登记簿：键是盘上真实的路径（要拿它放回去），另记一份 _one 过的，好从别的写法找回来。"""

    def __init__(self):
        super().__init__()
        self.real = {}

    def __setitem__(self, path, entry):
        super().__setitem__(path, entry)
        self.real[_one(path)] = path

    def pop(self, path, *other):
        self.real.pop(_one(path), None)
        return super().pop(path, *other)

    def spelled(self, path):
        """别处传来的路径换成登记簿里的写法：文件，或者里面有原片的文件夹；都不是就照原样。"""
        if path in self or (one := _one(path)) in self.real:
            return path if path in self else self.real[one]
        inside = next((real for key, real in self.real.items() if key.startswith(one + os.sep)), None)
        return os.sep.join(inside.split(os.sep)[:path.count(os.sep) + 1]) if inside else path


def _clone(path, kept):
    """不占地方的一份（APFS）。别的格式做不到就算没守住：换成硬链接的话，就地改写会连底一起改掉，还以为有底。"""
    if ctypes.CDLL(None).clonefile(os.fsencode(path), os.fsencode(kept), 1) != 0:   # 1: CLONE_NOFOLLOW
        raise OSError('这个盘的格式留不了底')


def _locked(kept, on):
    """苹果：给底加上、去掉系统的「已锁定」。底和原片在同一个项目里，成员一条 git clean、find -delete 连隐藏文件夹一起清的时候，锁着的删不掉。"""
    if change := getattr(os, 'chflags', None):
        flags = os.lstat(kept).st_flags
        change(kept, flags | stat.UF_IMMUTABLE if on else flags & ~stat.UF_IMMUTABLE)


def _drop(kept):
    """这份底不要了。"""
    _locked(kept, False)
    os.unlink(kept)


def _keep(guard, path, rel):
    """守住一个原片：Windows 是句柄，苹果是留的底放在哪；守不了回 None。"""
    if not MAC:
        return _hold(path)
    kept = guard['kept'] / rel
    try:
        st = os.lstat(path)
        kept.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(kept):   # 上一轮没放回去的底：和现在不一样就先收好，不能拿现在这份盖掉
            _stow(guard, guard['work'], kept, path, rel, _weigh(guard['work'], kept, path, rel, time.monotonic() + READ / 4))
        _clone(path, kept)
        try:
            if getattr(st, 'st_flags', 0) & stat.UF_IMMUTABLE:   # 访达里锁定的：底会跟着锁，先解开才改得了时间
                _locked(kept, False)
            os.utime(kept, ns=(st.st_atime_ns, st.st_mtime_ns))
            _locked(kept, True)
        except OSError:
            _drop(kept)
            raise
        return str(kept)
    except (OSError, AttributeError):
        return None


def _put(src, dst):
    """挪到一个还没有的名字：正好有别的文件来占了就不动它（底都在 APFS 上，硬链接总能做）。"""
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    _locked(src, False)
    try:
        os.link(src, dst)
    except OSError:
        _locked(src, True)
        raise
    os.unlink(src)


def _within(kept, other, until):
    """底里的内容在另一份里是不是原样都有：一样大的要一模一样；另一份更大，只认留底时正在拷进来的那种（开头全对得上）。读不了、到点还没比完算没有。"""
    try:
        a, b = os.lstat(kept), os.lstat(other)
        if (not stat.S_ISREG(a.st_mode) or not stat.S_ISREG(b.st_mode) or _cloud(b) or a.st_size > b.st_size
                or a.st_size < b.st_size and a.st_ctime - a.st_mtime > FRESH):   # 底的 ctime 就是留底的时刻
            return False
        left = a.st_size
        with open(kept, 'rb') as x, open(other, 'rb') as y:
            while left > 0:
                part = x.read(min(left, 1 << 20))
                if not part or part != y.read(len(part)) or time.monotonic() > until:
                    return False
                left -= len(part)
        return True
    except OSError:
        return False


def _weigh(work, kept, place, rel, until):
    """原片变了，开工时的底还用不用收：现在这份里全都有（只是时间变了，或者那时还没拷完）回 True；「原片备份」里已经有一样的，回在哪；都不是回 None。"""
    if _within(kept, place, until):
        return True
    with contextlib.suppress(OSError):
        for day in sorted(Path(work, BACKUP).iterdir()):
            with contextlib.suppress(OSError):
                if os.lstat(day / rel).st_size == os.lstat(kept).st_size and _within(kept, day / rel, until):
                    return (day / rel).relative_to(work).as_posix()
    return None


def _stow(said, work, kept, place, rel, found, stamp=None):
    """变了的原片，开工时的底收进「原片备份」（_weigh 说不用收的就不要了），收在哪记进 said['aside']：[原来的位置, 现在在哪]。"""
    if found is None:
        stamp, n = stamp or time.strftime('%Y-%m-%d_%H-%M-%S'), 1
        dest = Path(work, BACKUP, stamp, rel)
        while os.path.lexists(dest):
            n += 1
            dest = Path(work, BACKUP, f'{stamp}_{n}', rel)
        _put(kept, dest)
        found = dest.relative_to(work).as_posix()
    else:
        _drop(kept)
    if found is not True:
        said.setdefault('aside', []).append([rel, found])


def _same(now, kept, sig):
    """开工以后没动过：大小、修改时间都对得上，而且留底以后没人碰过它。有的工具改完内容会把修改时间写回去，ctime 写不回去；碰过的由叫它的那一头去对内容。"""
    return _sig(now) == sig and now.st_ctime_ns <= os.lstat(kept).st_ctime_ns


def _look(guard, tool):
    """苹果：最后一位要干完了，先看变了的原片各自和底差在哪。要读盘，在锁外做。回 {路径: (那时的大小和时间, _weigh 的回话)}。"""
    with LOCK:
        if any(t != tool and not (tool.endswith(':') and t.startswith(tool)) for t in guard['tools']):
            return {}
        held = [(p, dict(e)) for p, e in guard['files'].items() if e['handle'] and p not in guard['touched']]
    until, out = time.monotonic() + READ, {}
    for p, entry in held:
        with contextlib.suppress(OSError):
            if not _same(now := os.lstat(p), entry['handle'], entry['sig']):
                out[p] = (_sig(now), _weigh(guard['work'], entry['handle'], p, entry['rel'], until))
    return out


def _put_back(guard, looked):
    """苹果：最后一位干完、放开之前，不见了的原片放回去，变了的把底收进「原片备份」。用户自己在素材里改名、挪过的认得出来，跟到新位置，不放回旧的。"""
    held = [(p, e) for p, e in guard['files'].items() if e['handle'] and p not in guard['touched']]
    if missing := [p for p, _ in held if not os.path.lexists(p)]:
        _rejoin(guard, missing)
    stamp = time.strftime('%Y-%m-%d_%H-%M-%S')
    ACTOR.putting = True   # 自己放回去的，钩子不管
    try:
        for p, entry in held:
            if guard['files'].get(p) is not entry:
                continue
            try:
                if not os.path.lexists(p):
                    _put(entry['handle'], p)
                    guard.setdefault('back', []).append(entry['rel'])
                    continue
                now = os.lstat(p)
                if p not in looked and _sig(now) == entry['sig'] and stat.S_ISREG(now.st_mode):
                    continue
                then, found = looked.get(p, (None, None))
                _stow(guard, guard['work'], entry['handle'], p, entry['rel'], found if then == _sig(now) else None, stamp)
                entry['sig'] = _sig(now)   # 说过了，end 不再说一遍
            except OSError:
                try:   # 放不回原处（比如那个文件夹的名字被一个文件占了）：收进「原片备份」，告诉用户在哪
                    _stow(guard, guard['work'], entry['handle'], p, entry['rel'], None, stamp)
                    if os.path.lexists(p):   # 说过了，end 不再说一遍
                        entry['sig'] = _sig(os.lstat(p))
                    else:
                        guard['files'].pop(p)
                except OSError:   # 也收不好的底不删，下次开工再试（_left_over）；照旧告诉用户它不见了、变了
                    entry['handle'] = None
    finally:
        ACTOR.putting = False


def _over(name, folder):
    """这份底是不是没人管了：留它的那个小薇已经不在。进程号会被别的程序再用上，所以连开始的时刻一起认。"""
    from .. import onmac
    pid, began = (name.split('-') + ['0'])[:2]
    if not pid.isdigit() or name in LIVE:
        return False
    if int(pid) == os.getpid() or not onmac.alive(int(pid)):
        return True
    now = onmac.started(int(pid))
    if now is None:   # 别的账号的程序，问不到
        return os.lstat(folder).st_uid == os.getuid()
    return began.isdigit() and int(began) > 0 and abs(now * 1000 - int(began)) > 1000


def _left_over(work):
    """苹果：上次没好好关掉（崩了、断电）留下的底。不见了的放回去，变了的收进「原片备份」，没变的不用留。
    回 dict(back, aside)：放回去的、收着的，要告诉用户（after_crash）；都没有回 None。"""
    root, said = Path(work).joinpath(*KEPT), dict(back=[], aside=[])
    until, stamp = time.monotonic() + READ, time.strftime('%Y-%m-%d_%H-%M-%S')
    try:
        olds = [d for d in root.iterdir() if _over(d.name, d)]
    except OSError:
        return None
    for old in olds:
        keeps, moved = {(Path(place) / name).relative_to(old).as_posix(): Path(place) / name for place, _, names in os.walk(old) for name in names}, None
        for rel, kept in keeps.items():
            with contextlib.suppress(OSError):
                place = Path(work) / rel
                if os.path.lexists(place):
                    if _same(os.lstat(place), kept, _sig(os.lstat(kept))):
                        _drop(kept)
                    else:
                        _stow(said, work, kept, place, rel, _weigh(work, kept, place, rel, until), stamp)
                    continue
                if moved is None:   # 用户后来自己改了名、挪了地方的：大小和修改时间都对得上，不再放一份回旧位置
                    moved = {_sig(st) for there, st in listing(work)[0].values() if there not in keeps}
                if _sig(os.lstat(kept)) in moved:
                    _drop(kept)
                    continue
                try:
                    _put(kept, place)
                    said['back'].append(rel)
                except OSError:
                    _stow(said, work, kept, place, rel, None, stamp)
        _sweep_dirs(old)
    return said if said['back'] or said['aside'] else None


def recover(work):
    """苹果：打开项目就先收拾上次没关好留下的，不等成员开工。有要告诉用户的回那一句，没有回空。"""
    left = _left_over(work) if MAC and _plain(work) not in ACTIVE else None
    return (after_crash(left), left) if left else None


def _news(said):
    """放回去的、收着的，说给用户的那几句。"""
    out = f'{_names(said["back"])} 不见了，小薇已经放回原处。' if said.get('back') else ''
    if said.get('aside'):
        folders = {}
        for rel, at in said['aside']:
            folders.setdefault(at[:-len(rel) - 1], []).append(rel)
        rels = [rel for rel, _ in said['aside']]
        where = f'「{next(iter(folders))}」' if len(folders) == 1 else '，'.join(f'{_names(r)} 在「{at}」' for at, r in list(folders.items())[:4]) + (' 等几处' if len(folders) > 4 else '')
        out += f'{_names(rels)} 变了，小薇没有动现在这份。原来的那一份收在项目里，位置是{where}。想用原来的，从那里拷回去就行。'
    return out


def after_crash(said):
    """上次没关好、这次开工时收拾出来的，给用户看的一句。"""
    return '上次小薇没有正常退出，那时有成员在干活。这次打开核对了一遍原片：' + _news(said)


def _sweep_dirs(top):
    """只收空文件夹：还有留着的底就不动。"""
    for place, _, _ in os.walk(top, topdown=False):
        with contextlib.suppress(OSError):
            os.rmdir(place)


def _cloud(st):
    """只在云上的占位文件（苹果是 SF_DATALESS）：不碰，碰了会整个下载下来。"""
    return bool(getattr(st, 'st_file_attributes', 0) & CLOUD or MAC and getattr(st, 'st_flags', 0) & 0x40000000)


def _let_go(entry):
    if MAC:
        if entry.get('handle'):
            with contextlib.suppress(OSError):
                _drop(entry['handle'])
    elif entry.get('handle'):
        _k32.CloseHandle(entry['handle'])
    entry['handle'] = None


def _jumps(st):
    """符号链接或目录联接（OneDrive 的占位文件也带 0x400，那不算）。"""
    return stat.S_ISLNK(st.st_mode) or getattr(st, 'st_reparse_tag', 0) == 0xA0000003


def _sig(st):
    return (st.st_size, st.st_mtime_ns)


def listing(work, most=MOST):
    """{规整过的路径: (rel, os.stat_result)}：几处原片文件夹下的文件，素材/ 先列，不进链接、目录联接和点开头的文件夹，最多 most 个；
    第二项是没列全。"""
    found = {}
    for root in ROOTS:
        todo = []
        with contextlib.suppress(OSError):
            if stat.S_ISDIR((st := os.lstat(Path(work) / root)).st_mode) and not _jumps(st):
                todo.append(Path(work) / root)
        while todo:
            try:
                entries = list(os.scandir(todo.pop()))
            except OSError:
                continue
            for entry in entries:
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if _jumps(st) or entry.name.startswith('.') or Path(entry.path).relative_to(work).as_posix() in OWN:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    todo.append(entry.path)
                elif stat.S_ISREG(st.st_mode) and not entry.name.casefold().endswith(SKIP):
                    if len(found) >= most:
                        return found, True
                    found[_plain(entry.path)] = (Path(entry.path).relative_to(work).as_posix(), st)
    return found, False


@contextlib.contextmanager
def acting(seat, action, args):
    """desk 替谁跑一条插件命令：钩子据此认是用户的还是成员的、是哪一条。"""
    was = getattr(ACTOR, 'now', None)
    ACTOR.now = (seat, action, str(args[0]) if args else '')
    try:
        yield
    finally:
        ACTOR.now = was


def _audit(event, args):
    """sys.addaudithook：这个进程要删、挪、写看守着的原片时动手前把关。成员发的、不在 MAY 里的命令抛 PermissionError（这次操作就失败），
    别的先放开句柄、记下来等 settle。成员在命令行里的操作在别的进程里，不经过这里。除了有意拒绝，钩子里的错都吞掉，不能让调用它的操作失败。"""
    if not ACTIVE or getattr(ACTOR, 'putting', False):
        return
    try:
        if event == 'open':
            mode, flags = args[1], args[2] if len(args) > 2 else 0
            if not (isinstance(mode, str) and set('wax+') & set(mode) or not isinstance(mode, str) and isinstance(flags, int)
                    and flags & (os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_APPEND)):
                return
            places = args[:1]
        elif event in ('os.remove', 'os.truncate', 'os.chmod', 'shutil.rmtree', 'os.rmdir'):
            places = args[:1]
        elif event in ('os.rename', 'shutil.move'):
            places = args[:2]
        else:
            return
        plain = [p for p in (_plain(x) for x in places if isinstance(x, (str, os.PathLike))) if p]
        hits = []
        with LOCK:
            for guard in ACTIVE.values():
                if not any(_one(p).startswith(_one(r)) or _one(r).startswith(_one(p) + os.sep) for p in plain for r in guard['roots']):
                    continue   # 这个进程别处的写（记录、草稿区）
                for p in [guard['files'].spelled(p) for p in plain] if MAC else plain:
                    if p in guard['files']:
                        hits.append((guard, p))
                    elif event in ('os.rename', 'shutil.move', 'shutil.rmtree', 'os.rmdir'):   # 整个文件夹：里面的都算
                        hits += [(guard, f) for f in guard['files'] if f.startswith(p + os.sep)]
            who = getattr(ACTOR, 'now', None)
            if hits and who and who[0] not in ('owner', '') and (who[1], who[2]) not in MAY:
                denied = hits[0][0]['files'][hits[0][1]]['rel']
            else:
                denied = None
                for guard, p in hits:
                    _let_go(guard['files'][p])
                    guard['touched'][p] = threading.get_ident()   # 哪个线程放开的：它的命令跑完由它自己接着守
                if hits and event in ('os.rename', 'shutil.move') and len(plain) == 2:
                    for guard in {id(g): g for g, _ in hits}.values():
                        guard['moves'].append((guard['files'].spelled(plain[0]), plain[1]) if MAC else tuple(plain))
    except Exception:   # noqa: BLE001
        return
    if denied:
        raise PermissionError(13, REFUSED.format(rel=denied))


def start(work):
    """每位开工前补登记新来的原片。已有的记录、句柄和正在改名的文件交给原来的看守处理。"""
    key = _plain(work)
    left = _left_over(work) if MAC and key not in ACTIVE else None
    found, partial = listing(work)   # 锁外列：素材多、网络盘慢时不挡别的线程
    with LOCK:
        if not HOOKED:
            sys.addaudithook(_audit)
            HOOKED.append(True)
        guard = ACTIVE.setdefault(key, dict(work=Path(work), users=0, tools=set(), moves=[], touched={}, partial=False,
                                           roots=tuple(_plain(Path(work) / r) + os.sep for r in ROOTS), files=_Files() if MAC else {}))
        if MAC and 'kept' not in guard:
            from .. import onmac
            GUARDS.append(None)
            name = f'{os.getpid()}-{int((onmac.started(os.getpid()) or 0) * 1000)}-{len(GUARDS)}'
            LIVE.add(name)
            guard['kept'] = guard['work'].joinpath(*KEPT, name)
        files = guard['files']
        if missing := [p for p, e in files.items() if p not in found and p not in guard['touched'] and not e['handle']]:
            _rejoin(guard, missing, found)
        guard['partial'] |= partial
        for p, (rel, st) in found.items():
            if p in files:
                files[p]['cloud'] = _cloud(st)
                continue
            if any(_one(p) == _one(dst) or _one(p).startswith(_one(dst) + os.sep) for _, dst in guard['moves']):
                continue
            if len(files) >= MOST:
                guard['partial'] = True
                break
            files[p] = dict(rel=rel, sig=_sig(st), handle=None, cloud=_cloud(st))
        guard['users'] += 1
        if left:   # 只有苹果上有：由叫它的那一头（desk.originals_for）告诉用户
            guard['left'] = left
        return guard


def hold(guard, tool):
    """一位开始干活（tool 是 '席位:'）：还没开句柄就给每个原片开上。有的不在原处了（上一轮之后改了名、挪了），先接到新位置再开。"""
    if not guard:
        return
    with LOCK:
        guard['tools'].add(tool)
        missing = []
        for p, entry in guard['files'].items():
            if not entry['handle'] and not entry['cloud'] and p not in guard['touched']:
                entry['handle'] = _keep(guard, p, entry['rel'])
                if not entry['handle'] and not os.path.lexists(p):
                    missing.append(p)
    if missing:
        _rejoin(guard, missing)


def _rejoin(guard, missing, found=None):
    """不在原处的原片：重列一遍（锁外列），新出现的文件里大小和修改时间只有一个对得上的，就是它改名、挪过去的，接到新位置；还有命令在跑就开上句柄。"""
    found = listing(guard['work'])[0] if found is None else found
    with LOCK:
        fresh, want = {}, {}
        for p, (rel, st) in found.items():
            if p not in guard['files']:
                fresh.setdefault(_sig(st), []).append((p, rel))
        for p in missing:
            if p in guard['files'] and not os.path.lexists(p):
                want.setdefault(guard['files'][p]['sig'], []).append(p)
        for sig, olds in want.items():
            if len(olds) == 1 and len(fresh.get(sig, ())) == 1:
                (p, rel), = fresh[sig]
                entry = guard['files'].pop(olds[0])
                _let_go(entry) if MAC else None   # 苹果上守着的也可能不在原处：旧的底不要了，下面照新位置再留
                cloud = _cloud(found[p][1])
                guard['files'][p] = dict(entry, rel=rel, cloud=cloud, handle=_keep(guard, p, rel) if guard['tools'] and not cloud else None)


def unhold(guard, tool):
    """一位这一轮结束（tool 以 : 结尾：这一位的都算）：没有别的在干活就全放开，用户照常动自己的文件。"""
    if not guard:
        return
    looked = _look(guard, tool) if MAC else None
    with LOCK:
        guard['tools'] -= {t for t in guard['tools'] if t == tool or tool.endswith(':') and t.startswith(tool)}
        if not guard['tools']:
            _put_back(guard, looked) if MAC else None
            for entry in guard['files'].values():
                _let_go(entry)


def settle(work):
    """软件自己的一条命令跑完：它挪走的原片在新位置接着守，改写过的按现在的样子接着守，删掉的不再守；没做成的（比如改名失败）照旧守。"""
    with LOCK:
        guard = ACTIVE.get(_plain(work))
        if guard:
            _settle(guard)


def _settle(guard):
    """放开过的原片接着守：只管这个线程自己放开的、和放开它的线程已经没了的。别的线程正在跑的那条命令（刚放开、还没改完名）不碰，
    不然一位结束时把锁开回去，另一位的改名就失败了。"""
    alive, me = {t.ident for t in threading.enumerate()}, threading.get_ident()
    touched = [p for p, who in guard['touched'].items() if who == me or who not in alive]
    if not touched:
        return
    moves = guard['moves']
    for p in touched:
        guard['touched'].pop(p)
    if not guard['touched']:
        guard['moves'] = []
    for p in touched:
        entry = guard['files'].pop(p, None)
        if not entry:
            continue
        place, there = p, os.path.lexists(p)
        if not there or MAC:
            for src, dst in moves:   # 改名、挪进分组（整个文件夹挪也算）：跟到新位置。苹果上只改大小写的，旧写法也还在
                if (place == src or place.startswith(src + os.sep)) and (not there or _one(dst + place[len(src):]) == _one(place)):
                    place = dst + place[len(src):]
        with contextlib.suppress(OSError, ValueError):
            st = os.stat(place, follow_symlinks=False)
            if stat.S_ISREG(st.st_mode):
                rel = Path(os.path.relpath(os.path.realpath(place), os.path.realpath(guard['work']))).as_posix()   # 名字照磁盘上的大小写（只改大小写的也是）
                guard['files'][place] = dict(rel=rel, sig=_sig(st), cloud=entry['cloud'],
                                             handle=_keep(guard, place, rel) if guard['tools'] and not entry['cloud'] else None)


def end(guard):
    """一位结束：先减计数，再对一遍；是最后一位就把句柄全关。回 dict(gone, changed, unreachable)：被软件之外删掉、改掉的原片，
    和整个文件夹或盘连不上的（拔了 U 盘、网络盘断了）。"""
    said = {k: [] for k in NEWS}
    if not guard:
        return said
    if MAC and guard['users'] <= 1:   # 没先放开就结束的：底要先放回去，不能直接丢
        for tool in list(guard['tools']):
            unhold(guard, tool)
    with LOCK:
        _settle(guard)
        missing = [p for p in guard['files'] if p not in guard['touched'] and not os.path.lexists(p)]
    if missing:
        _rejoin(guard, missing)   # 用户自己改名、挪过的不当成被删掉，接着对内容
    with LOCK:
        guard['users'] -= 1
        _settle(guard)
        roots_there = {r: os.path.isdir(r.rstrip(os.sep)) for r in guard['roots']}
        for p, entry in list(guard['files'].items()):
            if MAC and entry['handle']:   # 还有别的成员在干活，底留着：最后一位干完再对、再放回去
                continue
            if p in guard['touched']:   # 另一位的命令正在动它（软件自己动的），那条命令跑完它自己接着守
                continue
            try:
                st = os.stat(p, follow_symlinks=False)
            except FileNotFoundError:
                gone = all(roots_there.get(r, True) for r in guard['roots'] if p.startswith(r))
                if gone:
                    said['gone'].append(entry['rel'])
                    _let_go(guard['files'].pop(p))
                elif not entry.get('lost'):   # 盘连不上的接着记着，连回来还要对；同一回断开只说一次（几位都在干活时每位结束都会走到这里）
                    said['unreachable'].append(entry['rel'])
                entry['lost'] = True
                continue
            except OSError:
                if not entry.get('lost'):
                    said['unreachable'].append(entry['rel'])
                entry['lost'] = True
                continue
            entry.pop('lost', None)
            if _sig(st) != entry['sig']:
                said['changed'].append(entry['rel'])
                entry['sig'] = _sig(st)
        if guard['users'] <= 0:
            for entry in guard['files'].values():
                _let_go(entry)
            guard['tools'].clear()
            if MAC:
                said.update(back=guard.pop('back', []), aside=guard.pop('aside', []))
                _sweep_dirs(guard['kept'])
                LIVE.discard(guard['kept'].name)
            if ACTIVE.get(_plain(guard['work'])) is guard:
                ACTIVE.pop(_plain(guard['work']))
    return said


def any_news(said):
    return any((said or {}).get(k) for k in NEWS)


def _names(items, most=4):
    return '、'.join(items[:most]) + (f' 等 {len(items)} 个' if len(items) > most else '')


def for_user(said, name=''):
    """给用户看的一句（原样显示）。"""
    parts = [f'{_names(said["gone"])} 被删掉或挪走了'] * bool(said.get('gone')) + [f'{_names(said["changed"])} 被改动了'] * bool(said.get('changed'))
    text = (f'{name or "成员"}刚才干活时，有原片{"没能留底" if MAC else "被别的软件占着没能锁住"}：' + '，'.join(parts) + '。请确认一下是不是你自己动的，不是的话从备份里放回原片就行。') if parts else ''
    lost = f'{_names(said["unreachable"])} 所在的文件夹或盘刚才找不到了，没法核对原片。请检查一下 U 盘、硬盘有没有断开，或者文件夹是不是被挪走了。'
    back = f'{name or "成员"}刚才干活时，' + news if (news := _news(said)) else ''   # 只有苹果上有
    return ''.join(x for x in (back, text, lost if said.get('unreachable') else '') if x)
