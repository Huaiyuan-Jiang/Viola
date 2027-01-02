"""原素材看守：成员干活时，项目里用户放进来的原片（素材/、加进来的素材/、拖进来的文件/ 下已有的文件）不被删、不被挪、不被改写。

成员能直接在命令行里动文件（有的底座在 Windows 上只能用完全访问模式跑），命令再怎么拦也拦不住绕开命令的那一下，所以在文件这一层守。
成员和用户在系统看来是同一个账号，文件这一层分不出谁是谁，所以在成员这一轮干活期间（它交给软件的后台命令跑着也算）挡（hold）：
软件这个进程给每个原片开一个只许别人读的句柄，别的程序照样能读（出片、预览不受影响），删、挪、改名、覆盖都被系统拒掉，带 -Force 也一样。
在底座起来之前就开好：有的底座命令跑完才说、有的不说，跟着命令开会被抢在前面。这一轮结束（做完、被停、出错）就放开；
进程崩了、关了，句柄由系统收回，什么都不留下，下次打开不用清。这期间用户在资源管理器里也动不了原片（发布说明写了）。
软件这个进程里跑的命令（成员发的 kit 命令也在这里跑）要删、挪、写原片时，审计钩子在动手前把关：成员发的、又不是 MAY 里的命令，直接拒；
用户的、或 MAY 里的（assets delete 自己会要用户确认），先放开那个句柄再让它做，命令跑完按新样子接着守（settle）。
一轮开始时记下每个原片的大小和修改时间，结束时对一遍：被软件之外删掉、改掉的告诉用户（不一定是成员干的，所以不打回成员）。
点开头的文件夹、链接、目录联接不看守；云盘只在云上的占位文件不开句柄（开了会把整个文件下载下来）。只用标准库。
"""
import contextlib
import ctypes
import os
import stat
import sys
import threading
import time
from pathlib import Path

ROOTS = ('素材', '加进来的素材', '拖进来的文件')   # 用户放原片的地方：素材/，窗口「添加素材」和拖进对话的（老项目叫 拖进来的文件）
CAN_HOLD = (os.name == 'nt')   # 仅 Windows 支持通过独占共享方式（只留 FILE_SHARE_READ）在文件句柄层锁住原片；非 Windows 依靠进程内审计钩子与轮前后快照核对
MOST = 20000   # 一个项目最多看守这么多个文件，素材/ 先列
OWN = ('素材/音效',)   # 软件替成员放的（sfx 下的音效和署名表），不是用户的原片
SKIP = ('.lock', '.tmp', '.part', '.crdownload', '.qkdownloading', '.复制中')   # 别的程序写到一半的
CLOUD = 0x1000 | 0x40000 | 0x400000   # FILE_ATTRIBUTE_OFFLINE、RECALL_ON_OPEN、RECALL_ON_DATA_ACCESS：只在云上的占位文件
MAY = {('assets', 'delete'), ('assets', 'rename'), ('assets', 'group'), ('sources', 'remove')}   # 成员发的命令里，能动原片的只有这几条（删要用户确认，改名、分组不丢东西，取消接入只去掉项目里的链接或副本，项目外的原片不动）
NEWS = ('gone', 'changed', 'unreachable')
HELD_NOTE = '成员干活期间原片被保护着，看和播不受影响，干完就放开。这会儿在文件夹里暂时删不了、改不了名，Windows 要是提示文件在 Python 里打开着，是正常保护，不是出错。'   # 第一回锁上时对用户说一次（界面字定稿过）：资源管理器只会说文件在 Python 里打开着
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


def _let_go(entry):
    if entry.get('handle'):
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
    if not ACTIVE:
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
                if not any(p.startswith(r) or r.startswith(p + os.sep) for p in plain for r in guard['roots']):
                    continue   # 这个进程别处的写（记录、草稿区）
                for p in plain:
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
                        guard['moves'].append(tuple(plain))
    except Exception:   # noqa: BLE001
        return
    if denied:
        raise PermissionError(13, REFUSED.format(rel=denied))


def start(work):
    """每位开工前补登记新来的原片。已有的记录、句柄和正在改名的文件交给原来的看守处理。"""
    key = _plain(work)
    found, partial = listing(work)   # 锁外列：素材多、网络盘慢时不挡别的线程
    with LOCK:
        if not HOOKED:
            sys.addaudithook(_audit)
            HOOKED.append(True)
        guard = ACTIVE.setdefault(key, dict(work=Path(work), users=0, tools=set(), moves=[], touched={}, partial=False,
                                           roots=tuple(_plain(Path(work) / r) + os.sep for r in ROOTS), files={}))
        files = guard['files']
        if missing := [p for p, e in files.items() if p not in found and p not in guard['touched'] and not e['handle']]:
            _rejoin(guard, missing, found)
        guard['partial'] |= partial
        for p, (rel, st) in found.items():
            if p in files:
                files[p]['cloud'] = bool(getattr(st, 'st_file_attributes', 0) & CLOUD)
                continue
            if any(p == dst or p.startswith(dst + os.sep) for _, dst in guard['moves']):
                continue
            if len(files) >= MOST:
                guard['partial'] = True
                break
            files[p] = dict(rel=rel, sig=_sig(st), handle=None, cloud=bool(getattr(st, 'st_file_attributes', 0) & CLOUD))
        guard['users'] += 1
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
                entry['handle'] = _hold(p)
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
                cloud = bool(getattr(found[p][1], 'st_file_attributes', 0) & CLOUD)
                guard['files'][p] = dict(entry, rel=rel, cloud=cloud, handle=_hold(p) if guard['tools'] and not cloud else None)


def unhold(guard, tool):
    """一位这一轮结束（tool 以 : 结尾：这一位的都算）：没有别的在干活就全放开，用户照常动自己的文件。"""
    if not guard:
        return
    with LOCK:
        guard['tools'] -= {t for t in guard['tools'] if t == tool or tool.endswith(':') and t.startswith(tool)}
        if not guard['tools']:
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
        place = p
        if not os.path.lexists(p):
            for src, dst in moves:   # 改名、挪进分组（整个文件夹挪也算）：跟到新位置
                if place == src or place.startswith(src + os.sep):
                    place = dst + place[len(src):]
        with contextlib.suppress(OSError, ValueError):
            st = os.stat(place, follow_symlinks=False)
            if stat.S_ISREG(st.st_mode):
                rel = Path(os.path.relpath(os.path.realpath(place), os.path.realpath(guard['work']))).as_posix()   # 名字照磁盘上的大小写（只改大小写的也是）
                guard['files'][place] = dict(rel=rel, sig=_sig(st), cloud=entry['cloud'],
                                             handle=_hold(place) if guard['tools'] and not entry['cloud'] else None)


def end(guard):
    """一位结束：先减计数，再对一遍；是最后一位就把句柄全关。回 dict(gone, changed, unreachable)：被软件之外删掉、改掉的原片，
    和整个文件夹或盘连不上的（拔了 U 盘、网络盘断了）。"""
    said = {k: [] for k in NEWS}
    if not guard:
        return said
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
    if parts:
        lead = f'{name or "成员"}刚才干活时，有原片被别的软件占着没能锁住：' if CAN_HOLD else f'{name or "成员"}刚才干活期间，检测到原片有变化：'
        text = lead + '，'.join(parts) + '。请确认一下是不是你自己动的，不是的话从备份里放回原片就行。'
    else:
        text = ''
    lost = f'{_names(said["unreachable"])} 所在的文件夹或盘刚才找不到了，没法核对原片。请检查一下 U 盘、硬盘有没有断开，或者文件夹是不是被挪走了。'
    return ''.join(x for x in (text, lost if said.get('unreachable') else '') if x)
