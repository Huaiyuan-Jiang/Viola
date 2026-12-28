"""剪辑页只认具体出片编号。这里只读已有检查、记录意见，不启动检查或导出。"""
import hashlib
import json
import os
import re
import stat
import sys
import time
import uuid
from contextlib import contextmanager, ExitStack
from pathlib import Path

from . import proof

CHANGED = '时间线、成片或意见已有变化，请重新打开这个窗口。'
INVALID = '只能审项目里的普通文件，链接文件不可用。'
LIMIT = 1024 * 1024
SCRATCH = '.creator/scratch/cut'
ERRORS = (OSError, ValueError, TypeError, OverflowError, RecursionError)


def require(ok, message=CHANGED):
    if not ok:
        raise ValueError(message)


def relative(value, directory, suffix):
    require(isinstance(value, str) and value.startswith(directory + '/'), INVALID)
    name = value[len(directory)+1:]
    require(0 < len(name) <= 255 and name == name.strip() and not name.startswith('.')
            and name.lower().endswith(suffix) and not re.search(r'[\x00-\x1f<>:"/\\|?*]', name)
            and not re.fullmatch(r'(?i:con|nul|aux|prn|conin\$|conout\$|(?:com|lpt)[0-9¹²³])',
                                 name.split('.')[0].rstrip()), INVALID)
    return value


def plain(path, directory=False):
    info = path.lstat()
    require(not (getattr(info, 'st_file_attributes', 0) & 0x400)
            and (stat.S_ISDIR(info.st_mode) if directory else
                 stat.S_ISREG(info.st_mode) and info.st_nlink == 1), INVALID)
    return info


def check(path, directory=False):
    require(path.is_absolute() and '..' not in path.parts, INVALID)
    for parent in reversed(path.parents):
        plain(parent, True)
    return plain(path, directory)


def stable(path, handle, before):
    opened = os.fstat(handle.fileno())
    require(opened.st_nlink == 1 and os.path.samestat(before, opened)
            and os.path.samestat(opened, check(path)))
    return opened


def read(path, limit=LIMIT):
    info = check(path)
    require(0 < info.st_size <= limit)
    with path.open('rb') as src:
        stable(path, src, info)
        raw = src.read(info.st_size + 1)
        require(len(raw) == info.st_size and stable(path, src, info).st_mtime_ns == info.st_mtime_ns)
    return raw


def obj(raw):
    value = json.loads(raw.decode('utf-8-sig'))
    require(isinstance(value, dict))
    return value


def change_time(handle):
    # Windows 的 st_ctime 是创建时间。另取文件系统记录的更改时间，识别保留修改时间的覆盖。
    # 苹果上在访达里点开成片看一眼，系统就往文件上记一笔「上次打开」，更改时间跟着变，成片会被当成换过了。改认创建时间，换成另一份的由文件编号认出来。
    if sys.platform == 'darwin':
        return int(os.fstat(handle.fileno()).st_birthtime * 1e9)
    if os.name != 'nt':
        return os.fstat(handle.fileno()).st_ctime_ns
    import ctypes
    import msvcrt
    buf = (ctypes.c_longlong * 5)()
    require(ctypes.windll.kernel32.GetFileInformationByHandleEx(
        ctypes.c_void_p(msvcrt.get_osfhandle(handle.fileno())), 0, ctypes.byref(buf), ctypes.sizeof(buf)))
    return (buf[3] - 116444736000000000) * 100


def stamp(path):
    info = check(path)
    with path.open('rb') as src:
        current = stable(path, src, info)
        changed = change_time(src)
        require(current.st_size > 0 and current.st_ino and changed > 0)
        return [current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns, changed]


def digest(*values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=True, allow_nan=False).encode()).hexdigest()


def job_dir(root, job):
    require(isinstance(job, str) and re.fullmatch('[0-9a-f]{8}', job), INVALID)
    return root / SCRATCH / job


def receipt(box):
    """回执换名受阻时只认该导出进程的完成回执。旧记录可以没有进程号。"""
    from . import export_status
    check(box, True)
    path = box / 'result.json'
    if not any(box.glob('result.json.*.tmp')):
        return path
    try:
        pid = export_status.process(box)
    except FileNotFoundError:
        pid = obj(read(path)).get('pid')
        require(type(pid) is int and pid > 0)
    result, when = export_status.result_for(box, pid)
    require(result.get('state') in ('done', 'failed', 'stopped'))
    tmp = box / f'result.json.{pid}.tmp'
    if export_status.optional(path) and obj(read(path, 8 * LIMIT)) == result:
        return path
    require(check(tmp).st_mtime_ns == when and obj(read(tmp, 8 * LIMIT)) == result)
    return tmp


def metadata(root, box, file, film):
    req = obj(read(box / 'request.json'))
    result = obj(read(receipt(box), 8 * LIMIT))
    require(req.get('folder') == str(root) and req.get('file') == file
            and req.get('doc') == str(box / 'timeline.json') and req.get('result') == str(box / 'result.json')
            and all(req.get(key) is None for key in ('draft', 'sound', 'start', 'end'))
            and not req.get('without') and result.get('range') is None
            and result.get('ok') is True and result.get('state') == 'done' and result.get('file') == film)
    return req, result


def binding(root, box, file, film, req, result, snapshot):
    identity = stamp(root / film)
    # 片子在写请求后生成，写完结果后若再被换过，不能补认成这次导出。
    require(check(box / 'request.json').st_mtime_ns <= identity[3]
            and max(identity[3:]) <= check(receipt(box)).st_mtime_ns)
    return digest(str(root), box.name, file, film, req, result, snapshot, identity)


def capture(work, box, film):
    """出片时记录身份，不读成片内容。证据不足时仍保留原来的自查。"""
    try:
        root, box = Path(work), Path(box)
        require(box == job_dir(root, box.name))
        relative(film, '导出', ('.mp4', '.mov'))
        file = relative(obj(read(box / 'request.json')).get('file'), '时间线', '.json')
        req, result = metadata(root, box, file, film)
        snapshot = hashlib.sha256(read(box / 'timeline.json', 64 * LIMIT)).hexdigest()
        return binding(root, box, file, film, req, result, snapshot)
    except ERRORS:
        return None


def newest(box):
    """这个目录里最后动过的时间。看不了就当刚动过。"""
    try:
        return max(p.lstat().st_mtime_ns for p in box.iterdir())
    except (OSError, ValueError):
        return float('inf')


def exported(box):
    """这次出片是什么时候出完的。回执读得全就照它的时间，出完以后又往这个目录里添的记录不算；读不全就照最后动过的时间。"""
    try:
        path = receipt(box)
        if obj(read(path, 8 * LIMIT)).get('state') in (None, 'done'):
            return path.lstat().st_mtime_ns
    except ERRORS:
        pass
    return newest(box)


def torn(box):
    """自查文件自己坏了：文件在，也读得到，内容却不是一份自查记录。这一版只有重新导出才会再有自查。"""
    from . import export_status
    for left in (2, 1, 0):
        try:
            film = obj(read(box / 'proof.json')).get('film')
            return not (isinstance(film, str) and film)
        except OSError:
            return False
        except ERRORS:
            if not left:
                try:
                    return bool(export_status.optional(box / 'proof.json'))   # 链接、联接不是坏了，照旧按读不出来说
                except ERRORS:
                    return False
            time.sleep(0.05)   # 可能正好在换名


def again(root, req, film):
    """照那一次的写法另存一份的导出命令。片名是新的，也不带 --replace，照抄不会换掉现有的成片。画幅、不出的轨这些有一样带不准就报错。"""
    from .main import clean, command_target, without
    episode = Path(relative(req.get('file'), '时间线', '.json')).stem
    require(not any(req.get(key) for key in ('draft', 'sound', 'variants', 'ranges')) and req.get('start') is None and req.get('end') is None)
    name = clean(Path(film).stem or req.get('name') or episode)[:77] + '_重出'   # 片名最多留 80 个字，后面这三个不能被截掉
    given = ['--name', command_target(name)]
    size = lambda f: f'{f["width"]:d}x{f["height"]:d}'   # noqa: E731
    frames = [f for f in (req.get('frame'), *(x['frame'] for x in req.get('also') or [])) if f]
    if req.get('frame'):
        given += ['--frame', size(req['frame'])]
    if req.get('also'):
        given += ['--also', command_target(','.join(size(x['frame']) for x in req['also']))]
    if frames and frames[0].get('fill') == 'crop':
        given += ['--fill', 'crop']
    gone = req.get('without')
    if gone:
        tracks = ','.join(x.split('「')[0] for x in gone)
        require(without(obj(read(root / req['file'], 64 * LIMIT)), tracks)[1] == gone)   # 现在的时间线里还得是那几条轨
        given += ['--without', command_target(tracks)]
    for key in ('height', 'fps', 'bitrate'):
        if req.get(key):
            given += ['--' + key, f'{float(req[key]):.10g}']
    for key, usual, other in (('format', 'mp4', ('mov',)), ('quality', 'standard', ('high', 'small')), ('codec', 'h264', ('hevc',))):
        if req.get(key, usual) != usual:
            require(req[key] in other)
            given += ['--' + key, req[key]]
    if 'loudness' in req:
        given += ['--loudness', '原样' if req['loudness'] is None else f'{float(req["loudness"]):g}']
    if req.get('still'):
        given.append('--fast')
    return ' '.join(['cut export', command_target(episode), *given])


def redo(root, box, others=''):
    """自查坏了时说清是哪一版、怎么办。能照那一次的写法带全的，给一条另存一份的导出命令。带不全的不给，免得照抄出来是另一种样子。"""
    from .main import Bad
    film = command = ''
    try:
        film = Path(str(obj(read(receipt(box), 8 * LIMIT)).get('file') or '')).name
    except ERRORS:
        pass
    try:
        command = again(root, obj(read(box / 'request.json')), film)
    except (*ERRORS, LookupError, AttributeError, Bad):
        pass
    how = (f'命令是 {command}，出来的是另存的一份，现有的成片都不动。' if command else
           '片名写一个没用过的，不加 --replace，免得换掉现有的成片。那一次的画幅、不出的轨这些从记录里带不全，先核对清楚再写命令。')
    return (f'{film + "（" if film else ""}导出记录 {box.name}{"）" if film else " "}的交片自查记录坏了，写编号也看不了、登记不了。'
            f'要一版能核的，请重新导出整片，{how}重出的不一定是原来那一版，时间线、素材后来改过的，会照现在的出。看自查、登记意见都写新的那一份。'
            + (f'另外几版读得全，有 {others}，要用请写编号。' if others else ''))


def command_boxes(root, scratch, want, *, writing=False, showing=False):
    """成员也按项目内的普通目录找记录。保留按编号、集名或成片名查看旧记录的用法。
    showing 是只拿最近一版给人看，writing 是给最近一版登记意见：更新的一版读不全时都停下说明，不拿旧版顶上。"""
    folder = root / scratch / 'cut'
    require(folder.is_relative_to(root), INVALID)
    try:
        check(folder, True)
    except FileNotFoundError:
        return []
    from . import export_status
    found = []
    uncertain = []
    by_id = folder / want if want and re.fullmatch('[0-9a-f]{8}', want) else None
    for box in ([by_id] if by_id and by_id.is_dir() else folder.iterdir()):
        if not re.fullmatch('[0-9a-f]{8}', box.name):
            continue
        episode = None
        try:
            path = box / 'proof.json'
            info = export_status.optional(path)
            if want == box.name:
                if info:
                    obj(read(path))
                    return [box]
                return []
            if not info and not writing:
                continue
            if not info and not export_status.optional(box / 'request.json'):
                continue
            req = obj(read(box / 'request.json'))
            episode = req.get('file')
            require(isinstance(episode, str) and episode)
            if not info and (req.get('draft') or req.get('sound') or req.get('start') is not None or req.get('end') is not None):
                continue
            data = obj(read(path)) if info else {}
            film = data.get('film')
            if info:
                require(isinstance(film, str) and film)
            if want and info and want not in (Path(episode).stem, Path(film).stem):
                continue
            result_path = receipt(box)
            result_info = export_status.optional(result_path)
            result = obj(read(result_path, 8 * LIMIT)) if result_info else {}
            if not info and result.get('state') != 'done':
                continue
            if want and not info and want not in (Path(episode).stem, Path(str(result.get('file') or '')).stem):
                continue
            if result_info:
                require(result.get('state') in (None, 'done') and result.get('ok') is not False)
                require(not film or result.get('file', film) == film)
                stamp_ns = result_info.st_mtime_ns
            else:
                require('snapshotHash' not in req)
                stamp_ns = int(float(data.get('started') or info.st_mtime) * 1e9)
            found.append((stamp_ns, box))
        except ERRORS:
            if want == box.name and (writing or showing):   # 已经写了编号，不能再叫人写编号
                raise ValueError(redo(root, box) if torn(box) else f'导出记录 {box.name} 的交片自查记录现在读不出来，可能正被别的程序占着。'
                                 '请稍后再试，一直这样就重新导出整片。') from None
            uncertain.append((box, episode))
    # 坏记录说的是别的集，或者早就有更新的好版本，就不用管它。认不出是哪一集、又比好的那一版新，不能退回旧版。仍允许直接指定另一个有效编号。
    found.sort(reverse=True)

    def listed():
        seen = [b for _, b in found if (b / 'proof.json').is_file()][:3]
        return '、'.join(f"{Path(str(obj(read(b / 'proof.json')).get('film'))).name}（{b.name}）" for b in seen)

    if writing or showing and not by_id:
        named = bool(want) and (root / '时间线' / f'{want}.json').is_file()
        for box, episode in uncertain:
            if named and isinstance(episode, str) and Path(episode).stem != want:
                continue   # 说的是别的集
            if found and exported(box) < found[0][0]:
                continue   # 比能读的这一版还早
            others = listed()
            if torn(box):
                raise ValueError(redo(root, box, others))
            if writing:
                raise ValueError(f'导出记录 {box.name} 读不全，请用编号登记审片意见。')
            raise ValueError(f'导出记录 {box.name} 读不全，不能确定哪一版最新。请运行 cut proof {box.name} 按编号核对。'
                             + (f'读得全的有 {others}，要看也写编号。' if others else ''))
    for when, box in found:
        if writing and when == found[0][0] and not (box / 'proof.json').is_file():
            raise ValueError(f'请先运行 cut wait {box.name} 完成自查登记。')
    if writing and len(found) > 1 and found[0][0] == found[1][0]:
        choices = '、'.join(f"{obj(read(b / 'proof.json')).get('film')}（{b.name}）" for stamp, b in found if stamp == found[0][0])
        raise ValueError(f'有几版同时导出，请用编号登记审片意见。{choices}')
    return [box for _, box in found]


def jobs(root):
    directory = root / SCRATCH
    try:
        check(directory, True)
    except FileNotFoundError:
        return []
    return sorted((p.name for p in directory.iterdir() if re.fullmatch('[0-9a-f]{8}', p.name)))


def records(root, file=None, film=None):
    for job in jobs(root):
        try:
            box = job_dir(root, job)
            req = obj(read(box / 'request.json'))
            if file and req.get('file') != file:
                continue
            data = obj(read(box / 'proof.json'))
            if film and data.get('film') != film:
                continue
            name = relative(data.get('film'), '导出', ('.mp4', '.mov'))
            episode = relative(req.get('file'), '时间线', '.json')
            _, result = metadata(root, box, episode, name)
            check(root / name)
            check(box / 'timeline.json')
            yield dict(job=job, file=episode, film=name, at=int(result.get('at') or 0))
        except ERRORS:
            continue


def timeline(root, file, expected):
    path = root / relative(file, '时间线', '.json')
    raw = read(path, 64 * LIMIT)
    require(hashlib.sha1(raw).hexdigest() == expected)
    return hashlib.sha256(raw).hexdigest()


def watch(root, file, film, job):
    box = job_dir(root, job)
    episode = root / relative(file, '时间线', '.json')
    output = root / relative(film, '导出', ('.mp4', '.mov'))
    data = obj(read(box / 'proof.json'))   # 后台没写完就没了，文件不会再变：开着的窗口也要知道
    return digest(*(stamp(p) for p in (episode, output, box / 'timeline.json', box / 'request.json',
                                        receipt(box), box / 'proof.json')), data.get('state') == 'listening' and proof.gone(box, data))


def details(root, file, snapshot, job):
    box = job_dir(root, job)
    before = stamp(box / 'proof.json')
    raw = read(box / 'proof.json')
    film = relative(obj(raw).get('film'), '导出', ('.mp4', '.mov'))
    guard = watch(root, file, film, job)
    data = proof.settled(box, obj(raw))   # 在 guard 后面看：guard 已经记成后台没了，这里就不会还当它在听
    require(before == stamp(box / 'proof.json'))
    req, result = metadata(root, box, file, film)
    require(snapshot == hashlib.sha256(read(box / 'timeline.json', 64 * LIMIT)).hexdigest(),
            '出片后时间线有改动，请改选和当前时间线一致的版本。')
    length = proof.num(data.get('length'))
    require(length and length > 0 and data.get('state') in ('done', 'listening'))
    review = data.get('review')
    if 'review' in data:
        require(isinstance(review, dict) and review.get('verdict') in proof.VERDICTS)
    for source, key in [(data, 'findings'), *((review or {}, k) for k in ('must', 'suggest', 'confirm'))]:
        items = source.get(key, [])
        require(isinstance(items, list) and len(items) <= 500)
        for item in items:
            require(isinstance(item, dict) and isinstance(item.get('say'), str))
            for field in ('at', 'to'):
                if item.get(field) is not None:
                    require(proof.num(item[field]) is not None and 0 <= item[field] <= length + .5)
    notes = data.get('notes', [])
    require(isinstance(notes, list) and all(isinstance(x, str) for x in notes))
    legacy = not data.get('exportIdentity')
    identity = stamp(root / film) if legacy else binding(root, box, file, film, req, result, snapshot)
    require(legacy or identity == data['exportIdentity'], '自查后成片文件已换过，不能沿用原来的结论。')
    require(guard == watch(root, file, film, job))
    token = digest(str(root), file, snapshot, job, req, result, identity, guard, hashlib.sha256(raw).hexdigest())
    return data, dict(job=job, film=film, legacy=legacy, guard=guard, token=token, state=data['state'], length=length,
                      findings=[dict(x, must=False) if x.get('must') else x for x in data.get('findings', [])], notes=notes, review=review,   # 软件量到的都只是提醒，以前标着 must 的也一样
                      stopped=data['state'] == 'done' and obj(raw).get('state') == 'listening')


@contextmanager
def pin(directory):
    # 写入期间禁止 Windows 重命名或替换目录。逐层打开，不跟随重解析点。
    if os.name != 'nt':
        check(directory, True)
        yield
        return
    import ctypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.restype = ctypes.c_void_p
    with ExitStack() as stack:
        for parent in [*reversed(directory.parents), directory]:
            plain(parent, True)
            handle = create(str(parent), 0, 3, None, 3, 0x02200000, None)
            require(handle not in (None, ctypes.c_void_p(-1).value), INVALID)
            stack.callback(kernel.CloseHandle, ctypes.c_void_p(handle))
            plain(parent, True)
        yield


@contextmanager
def exclusive(box):
    lock = box / '.review.lock'
    with pin(box):
        # 持有者退出时由系统释放。Windows 的独占打开也能接管旧版崩溃留下的空锁。
        busy = '其他人正在保存意见，请稍后再打开。'
        try:
            require(check(lock).st_size == 0)
        except FileNotFoundError:
            pass
        if os.name == 'nt':
            import ctypes
            kernel = ctypes.WinDLL('kernel32', use_last_error=True)
            create = kernel.CreateFileW
            create.restype = ctypes.c_void_p
            # DELETE, 不共享, OPEN_ALWAYS, DELETE_ON_CLOSE | OPEN_REPARSE_POINT
            handle = create(str(lock), 0x10000, 0, None, 4, 0x04200000, None)
            require(handle not in (None, ctypes.c_void_p(-1).value), busy)
            try:
                yield
            finally:
                kernel.CloseHandle(ctypes.c_void_p(handle))
        else:
            import fcntl
            with lock.open('ab') as handle:
                stable(lock, handle, check(lock))
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise ValueError(busy) from None
                yield


def write(box, data, verify):
    content = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=1).encode()
    require(len(content) <= LIMIT, '意见内容太长，精简后再保存。')
    target = box / 'proof.json'
    temp = box / ('.review-' + uuid.uuid4().hex)
    handle = temp.open('xb')
    try:
        with handle:
            info = os.fstat(handle.fileno())
            stable(temp, handle, info)
            handle.write(content)
        verify()
        require(os.path.samestat(info, check(temp)))
        check(target)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def save(root, file, expected, args, current):
    box = job_dir(root, args.get('job'))

    def verify():
        episode = root / relative(file, '时间线', '.json')
        before = stamp(episode)
        snapshot = timeline(root, file, expected)
        data, view = details(root, file, snapshot, box.name)
        require(before == stamp(episode) and current() and view['token'] == args.get('token') and view['state'] == 'done'
                and not view['legacy'] and view['film'] == args.get('film'))
        return data
    verify()
    with exclusive(box):
        data = verify()
        if 'review' in data:
            require(args.get('replace') is True, '更新原记录前，请先勾选确认。')
        groups = []
        for key in ('must', 'suggest', 'confirm'):
            value = args.get(key, '')
            require(isinstance(value, str) and len(value) <= 4000)
            groups.append(value.splitlines())
        verdict = args.get('verdict')
        require(isinstance(verdict, str) and verdict in proof.VERDICTS, '请先选择一个结论。')
        error = proof.set_review(data, verdict, *groups, '本人')
        if error:
            raise ValueError('还有必须修改的意见，不能选通过，请改选需要修改。' if verdict == 'pass' and groups[0]
                             else '意见的开始时间要早于结束时间，且不能超出成片时长。')
        for key in ('must', 'suggest', 'confirm'):
            require(len(data['review'][key]) <= 500, '每类意见最多写 500 条。')
            for item in data['review'][key]:
                require(item.get('at', 0) <= data['length'], '意见里写的时间超出了成片时长。')
        write(box, data, verify)
    return {'saved': True}


def reply(folder, args, current):
    require(isinstance(folder, str) and current() and isinstance(args, dict))
    root = Path(folder)
    require(root.is_absolute() and not root.drive.startswith('\\\\'), INVALID)
    if sys.platform == 'darwin':   # 和 main.run_now 一样，网盘文件夹是链接时先换成真正的位置
        root = Path(os.path.realpath(root))
    check(root, True)
    op, file, expected = args.get('action'), args.get('file'), args.get('hash')
    if op == 'card':
        film = relative(args.get('film'), '导出', ('.mp4', '.mov'))
        matches = []
        for row in records(root, film=film):
            try:
                path = root / row['file']
                snapshot = hashlib.sha256(read(path, 64 * LIMIT)).hexdigest()
                _, view = details(root, row['file'], snapshot, row['job'])
                if not view['legacy']:
                    matches.append(view)
            except ERRORS:
                continue
        return matches[0] if len(matches) == 1 and current() else None
    if op == 'watch':
        return watch(root, file, args.get('film'), args.get('job'))
    if op == 'save':
        return save(root, file, expected, args, current)
    episode = root / relative(file, '时间线', '.json')
    before = stamp(episode)
    snapshot = timeline(root, file, expected)
    if op == 'list':
        rows = sorted(records(root, file=file), key=lambda r: -r['at'])
        require(current() and before == stamp(episode))
        return rows
    require(op == 'read')
    _, view = details(root, file, snapshot, args.get('job'))
    require(before == stamp(episode) and view['film'] == args.get('film') and current())
    return view
