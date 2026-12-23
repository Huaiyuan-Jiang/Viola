"""剪辑页只认具体出片编号。这里只读已有检查、记录意见，不启动检查或导出。"""
import hashlib
import json
import os
import re
import stat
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


def metadata(root, box, file, film):
    req = obj(read(box / 'request.json'))
    result = obj(read(box / 'result.json'))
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
            and max(identity[3:]) <= check(box / 'result.json').st_mtime_ns)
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


def command_boxes(root, scratch, want):
    """成员也按项目内的普通目录找记录。保留按编号、集名或成片名查看旧记录的用法。"""
    folder = root / scratch / 'cut'
    require(folder.is_relative_to(root), INVALID)
    try:
        check(folder, True)
    except FileNotFoundError:
        return []
    found = []
    for box in folder.iterdir():
        if not re.fullmatch('[0-9a-f]{8}', box.name):
            continue
        try:
            path = box / 'proof.json'
            stamp_ns = check(path).st_mtime_ns
            if want and box.name != want:
                episode = obj(read(box / 'request.json')).get('file')
                if (Path(str(episode or '')).stem != want
                        and Path(str(obj(read(path)).get('film') or '')).stem != want):
                    continue
            found.append((stamp_ns, box))
        except ERRORS:
            continue
    return [box for _, box in sorted(found, reverse=True)]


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
                                        box / 'result.json', box / 'proof.json')), data.get('state') == 'listening' and proof.gone(box, data))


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
        try:
            handle = lock.open('xb')
        except FileExistsError:
            raise ValueError('其他人正在保存意见，请稍后再打开。') from None
        try:
            with handle:
                yield
        finally:
            lock.unlink()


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
