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
import json
import os
import tempfile
import shutil
import stat
import time
import uuid
from pathlib import Path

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
    return 'appdata' in names or bool(names and names[0] in ROOT_CONFIG_FOLDERS) or any(n.startswith(('.', '$')) for n in names)   # 点开头、$ 开头的（.claude、.config、回收站）也是软件自己的位置，扫描时本来就不进，直接指到它们也不接


def _source(work, given):
    src = Path(str(given or '').strip().strip('"'))
    if not str(given or '').strip():
        raise Bad('要写片源文件夹的完整路径（从盘符写起），比如 sources add "片源所在的盘/文件夹/某部电影"。')
    if not src.is_absolute():
        raise Bad(f'片源文件夹要写完整的路径（从盘符写起），你写的是 {given}。')
    if not src.is_dir():
        raise Bad(f'没有找到文件夹 {given}。确认路径写对了；要接的是一个文件夹，不是单个文件。')
    real = _real(src)
    if real.parent == real:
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
                                                         and f.get('mtime') == st.st_mtime_ns for f in book['files']) else 'clash'
        else:
            how = 'link' if _same_disk(st, work) else 'copy'
        files.append(dict(rel=f'{into}/{rel}', src=str(path), size=st.st_size, how=how))
    copy_bytes = sum(f['size'] for f in files if f['how'] == 'copy')
    free = shutil.disk_usage(work).free
    return dict(source=str(src), into=into, files=files, skipped=skipped,
                link=sum(f['how'] == 'link' for f in files), copy=sum(f['how'] == 'copy' for f in files),
                have=sum(f['how'] == 'have' for f in files), clash=[f['rel'] for f in files if f['how'] == 'clash'],
                copy_bytes=copy_bytes, copy_seconds=round(copy_bytes / RATE), free=free, enough=copy_bytes + KEEP_FREE <= free)


def _clean_partial(folder):
    """上次复制到一半被停下、程序被关掉留下的 .<名字>.复制中。"""
    if folder.is_dir():
        for top, _dirs, files in os.walk(folder):
            for name in files:
                if name.startswith('.') and name.endswith(TEMP):
                    try:
                        os.remove(os.path.join(top, name))
                    except OSError:
                        pass


def _copy(src, dst, step):
    tmp = dst.with_name('.' + dst.name + TEMP)
    try:
        with open(src, 'rb') as a, open(tmp, 'wb') as b:
            while chunk := a.read(CHUNK):
                b.write(chunk)
                step(len(chunk))
        st = os.stat(src)
        os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def add(work, given, name=None, copy=False, progress=None, stop=None):
    """接进来：能做硬链接的都做上并设只读；要复制的，copy=True 才复制，不然原样报回去等用户点头。
    progress({'index','count','name','done','total'}) 复制途中最多每 0.2 秒报一次；stop() 回真就停下，复制到一半的那个删掉。"""
    p = plan(work, given, name)
    work = _project(work)
    book, now = read_book(work), time.strftime('%Y-%m-%dT%H:%M:%S')
    start = json.loads(json.dumps(book))
    if not any(f.get('into') == p['into'] for f in book['folders']):
        book['folders'].append({'into': p['into'], 'from': p['source'], 'at': now})
    done = dict(linked=[], copied=[], have=[f['rel'] for f in p['files'] if f['how'] == 'have'], clash=p['clash'], failed=[], need_copy=[])
    _clean_partial(work / p['into'])
    try:
        for f in p['files']:
            if f['how'] != 'link':
                continue
            target, src = work / f['rel'], Path(f['src'])
            target.parent.mkdir(parents=True, exist_ok=True)
            before = os.stat(src)
            try:
                os.link(src, target)
            except OSError as error:   # 这个盘不支持硬链接（FAT、exFAT、网络盘），或者没有权限：改成要复制
                f['how'], f['why'] = 'copy', why(error)
                continue
            try:
                set_readonly(target, True)
            except OSError as error:   # 设不上只读就不留这个链接：没有保护的链接，写一下就改到原片
                os.remove(target)
                done['failed'].append(dict(rel=f['rel'], why=f'设不上只读（{why(error)}），没有接'))
                continue
            book['files'] = [e for e in book['files'] if e.get('rel') != f['rel']] + [dict(
                rel=f['rel'], src=f['src'], how='link', size=f['size'], dev=before.st_dev, ino=before.st_ino, at=now,
                was_readonly=readonly(before) and before.st_nlink == 1)]   # 已经有别的名字（别的项目接过）时的只读算我们设的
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
                _copy(f['src'], target, step)
                st = os.stat(target)
                book['files'] = [e for e in book['files'] if e.get('rel') != f['rel']] + [dict(
                    rel=f['rel'], src=f['src'], how='copy', size=st.st_size, mtime=st.st_mtime_ns, at=now)]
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


def listing(work):
    """接进来的每个文件现在怎样：ok、gone（项目里这个名字被删了）、changed（这个名字现在是另一个文件了）。"""
    work = _project(work)
    book, out = read_book(work), []
    for e in book['files']:
        path = work / e['rel']
        try:
            st = os.stat(path)
        except OSError:
            state = 'gone'
        else:
            state = 'ok' if e.get('how') == 'copy' or (st.st_ino == e.get('ino') and st.st_dev == e.get('dev')) else 'changed'
        out.append(dict(e, state=state, origin_there=Path(e['src']).is_file()))
    return dict(folders=book['folders'], files=out)


def is_linked(work, rel):
    """项目里这个相对路径是不是接进来的片源（硬链接）。"""
    rel = str(rel).replace('\\', '/').strip('/')
    return any(e.get('rel') == rel and e.get('how') == 'link' for e in read_book(_project(work))['files'])


def remove(work, rel):
    """取消接入：只删项目里的名字（一个文件，或者 素材/片源/<名字> 整个文件夹接进来的那些），原片不动；
    硬链接的只读改回接之前的样子（还有别的项目接着它时留着只读）。只认 .creator/外接片源.json 里记着的，别的文件一概不删。"""
    work = _project(work)
    rel = str(rel or '').replace('\\', '/').strip().strip('/')
    book = read_book(work)
    start = json.loads(json.dumps(book))
    hits = [e for e in book['files'] if e['rel'] == rel or e['rel'].startswith(rel + '/')] if rel else []
    if not hits:
        raise Bad(f'{rel or "（没写）"} 不是接进来的片源，没有删。只能取消 {INTO}/ 下面接进来的文件或文件夹，sources list 看有哪些。')
    removed, kept, busy = [], [], []
    for e in hits:
        path = work / e['rel']
        if not _within(work / INTO, Path(os.path.normpath(path))):   # 记录里的位置不在 素材/片源 里（记录被手改过）：不碰它
            kept.append(e['rel'])
            continue
        try:
            st = os.stat(path)
        except OSError:
            st = None
        mine = st is not None and (e.get('how') == 'copy' or (st.st_ino == e.get('ino') and st.st_dev == e.get('dev')))
        if st is not None and not mine:   # 这个名字已经换成别的文件了：不删，只从记录里去掉
            kept.append(e['rel'])
        elif mine:
            if readonly(st):
                set_readonly(path, False)
            try:
                os.remove(path)
            except OSError:   # 被播放器、剪辑软件开着：删不掉的名字还连着原片，只读放回去，留在记录里，关掉后再取消
                if readonly(st):
                    with contextlib.suppress(OSError):
                        set_readonly(path, True)
                busy.append(e['rel'])
                continue
            origin = Path(e['src'])
            if e.get('how') == 'link' and origin.is_file() and os.stat(origin).st_ino == e.get('ino'):
                set_readonly(origin, os.stat(origin).st_nlink > 1 or bool(e.get('was_readonly')))
            removed.append(e['rel'])
        book['files'].remove(e)
    folders = {e['rel'].rsplit('/', 1)[0] for e in hits}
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
    return dict(removed=removed, kept=kept, busy=busy)
