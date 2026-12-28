"""按项目读取出片记录。列表只查快照、进程和文件身份，不触发收尾或重出。"""
import hashlib
import re
import time
from pathlib import Path

from . import saved_review as safe
from .delivery_facts import subtitle_file
from .export_error import NO_LAUNCH, NOT_UP, code_said, explain, exit_note

ERRORS = safe.ERRORS
LIMIT = 64 * safe.LIMIT
JOB = re.compile('[0-9a-f]{8}')
ACTIVE = ('starting', 'reverse', 'texts', 'running', 'measuring')
UNKNOWN = '状态未知（未核），请核对项目、快照和结果。先用 cut wait 查记录，别重复出片。'
LAUNCH_WHYS = ('程序文件找不到了', '没有权限，或者被安全软件拦下了', '没有给出原因')
SENSITIVE = re.compile(r'(?i)token|secret|password|bearer|cookie|api[_-]?key|sk-|[a-z0-9_-]{32,}')


HIDDEN = '（名称已隐藏）'


def label(value):
    return HIDDEN if SENSITIVE.search(value) else value


def hide(text, req, result):
    """片名、集名里有像密钥的字：回话里只盖住名字，别的照说。盖完还有的（旧版、备份的名字），那一行不写。名字都正常就原样还回去。"""
    names = [req.get('name'), Path(str(req.get('file'))).stem] + [
        Path(v['file']).stem for v in [result, *(result.get('more') or [])] if isinstance(v, dict) and isinstance(v.get('file'), str)]
    names = [n for n in names if isinstance(n, str) and SENSITIVE.search(n)]
    if not names:
        return text
    for name in sorted(names, key=len, reverse=True):
        text = text.replace(name, HIDDEN)
    return '\n'.join('（这一行里有像密钥的名字，没有写出来。）' if SENSITIVE.search(line) else line for line in text.split('\n'))


def optional(path, directory=False):
    try:
        return safe.check(path, directory)
    except FileNotFoundError:
        return None


def folder(root, scratch):
    rel = Path(scratch)
    safe.require(not rel.anchor and '..' not in rel.parts and not re.search(r'[:\0]|[. ](?:[/\\]|$)', scratch),
                 '草稿区要写成项目里的相对位置（软件给的是 .creator/scratch），这次拿到的是完整路径或带「..」的路径')
    safe.check(root, True)
    dest = root / rel / 'cut'
    optional(dest, True)
    optional(root / '导出', True)
    return dest


def guard(box):
    safe.check(box, True)
    for name in ('request.json', 'pid.txt', 'result.json', 'timeline.json', 'done.txt',
                 'sources.json', 'stop.txt', 'exit.json'):
        optional(box / name)
    for name in ('profile', '试看'):
        optional(box / name, True)
    for tmp in box.glob('result.json.*.tmp'):
        safe.check(tmp)


def write(box, name, raw):
    with safe.pin(box):
        with (box / name).open('xb') as stream:
            stream.write(raw)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def record(root, box):
    guard(box)
    req = safe.obj(safe.read(box / 'request.json'))
    safe.require(JOB.fullmatch(box.name) and req.get('folder') == str(root)
                 and req.get('doc') == str(box / 'timeline.json')
                 and req.get('result') == str(box / 'result.json')
                 and req.get('draft') in (None, str(box / '试看')))
    safe.relative(req.get('file'), '时间线', '.json')
    raw = safe.read(box / 'timeline.json', LIMIT)
    doc = safe.obj(raw)
    safe.require(doc.get('format') == 'creator-timeline' and isinstance(doc.get('tracks'), list))
    version = digest(raw)
    if 'snapshotHash' in req:
        safe.require(req.get('without') or req.get('sourceHash') == version)
        safe.require(req['snapshotHash'] == version and req.get('exportId') == box.name
                     and re.fullmatch('[0-9a-f]{64}', str(req.get('sourceHash'))))
    else:
        safe.require(safe.check(box / 'timeline.json').st_mtime_ns <= safe.check(box / 'request.json').st_mtime_ns)
    return req, version


def current(root, req, version):
    try:
        source = req.get('sourceHash', version)
        if req.get('without') and 'sourceHash' not in req:
            return '原时间线未核'
        now = digest(safe.read(root / req['file'], LIMIT))
        return '当前保存版' if source == now else '旧版，时间线已变'
    except ERRORS:
        return '当前时间线未核'


def process(box):
    pid = int(safe.read(box / 'pid.txt', 32))
    safe.require(0 < pid <= 0xffffffff)
    return pid


def result_for(box, pid, times=5):
    # Windows 换名失败时最后的回执仍在同一进程的临时文件里。
    # 导出器每半秒换一次 result.json，读的那一下正好被换掉不算记录坏了：隔 50 毫秒重读，五次（times）都不行才照旧抛出。
    for left in range(times - 1, -1, -1):
        try:
            values = []
            for path in (box / 'result.json', box / f'result.json.{pid}.tmp'):
                if optional(path):
                    try:
                        result = safe.obj(safe.read(path, 8 * safe.LIMIT))
                    except ERRORS:
                        if values:   # 临时文件正写到一半，已经有一份读得好的进度，用那一份
                            continue
                        raise
                    safe.require(result.get('pid') == pid and type(result['pid']) is int)
                    when = safe.check(path).st_mtime_ns
                    safe.require(when >= safe.check(box / 'request.json').st_mtime_ns)
                    values.append((result, when))
            return next((v for v in values if v[0].get('state') in ('done', 'failed', 'stopped')),
                        values[-1] if values else ({}, 0))
        except ERRORS:
            if not left:
                raise
            time.sleep(0.05)


def output(root, box, req, result, when, name):
    directory = (box / '试看').relative_to(root).as_posix() if req.get('draft') else '导出'
    file = safe.relative(result.get('file'), directory, ('.mov', '.mp4', '.mp3', '.wav'))
    ext = req.get('sound') or req.get('format') or 'mp4'
    safe.require(isinstance(name, str) and re.fullmatch(re.escape(name) + r'(?:_\d+)?\.' + re.escape(ext), Path(file).name))
    stamp = safe.stamp(root / file)
    safe.require(safe.check(box / 'request.json').st_mtime_ns <= stamp[3] and max(stamp[3:]) <= when)
    optional((root / file).with_suffix('.srt'))
    optional(subtitle_file(root / file))   # 烧进画面的字幕文件在成片旁边的 字幕/ 里
    return label(file)


def parts(root, box, req, result, when):
    versions = req.get('also') or []
    more = result.get('more') or []
    safe.require(isinstance(versions, list) and isinstance(more, list))
    specs, titles = [req, *versions], ['主版'] + [f'附版{i+1}' for i in range(len(versions))]
    kinds, ranges = req.get('variants'), req.get('ranges')
    if kinds is not None or ranges is not None:
        name = req.get('name')
        safe.require(isinstance(name, str) and not versions)
        if kinds is not None:
            safe.require(ranges is None and isinstance(kinds, list) and 2 <= len(kinds) <= 3
                         and kinds[0] == '有字幕' and all(k in ('无字幕', '预览480') for k in kinds[1:])
                         and len(set(kinds)) == len(kinds))
            titles = kinds
            specs = [req] + [dict(name=name[:70]+'_'+k) for k in kinds[1:]]
        else:
            safe.require(req.get('draft') and isinstance(ranges, list) and ranges)
            titles = [f'试看{i+1}' for i in range(len(ranges))]
            specs = [dict(name=name[:60]+f'_{i+1}') for i in range(len(ranges))]
    safe.require(len(more) < len(specs))
    for index, spec in enumerate(specs):
        item = result if not index else more[index-1] if index <= len(more) else {}
        title = titles[index]
        if not isinstance(item, dict) or not isinstance(spec, dict):
            yield title + '记录未核', None
        elif item.get('state') == 'done' and item.get('ok') is True:
            try:
                if kinds:
                    safe.require(item.get('variant') == title)
                if ranges:
                    span, actual = ranges[index], item.get('range')
                    safe.require(isinstance(span, list) and len(span) == 2 and isinstance(actual, dict))
                    fps = item.get('fps')
                    tolerance = fps[1] / fps[0] + 1e-6 if (isinstance(fps, list) and len(fps) == 2 and
                        all(type(x) in (int, float) and 0 < x < 1e9 for x in fps) and 1 <= fps[0]/fps[1] <= 240) else 1e-6
                    safe.require(all(type(a) in (int, float) and type(b) in (int, float) and abs(a-b) <= tolerance
                                     for a, b in zip(span, [actual.get('from'), actual.get('to')])))
                file = output(root, box, req, item, when, spec.get('name'))
                yield f'{title}完成 {file}', True
            except ERRORS:
                yield title + '产物未核（文件缺失、被替换或路径不符）', None
        elif item.get('state') in ('failed', 'stopped') and not item.get('ok'):
            yield title + ('已停止' if item['state'] == 'stopped' else '失败。' + explain(item)), False
        else:
            yield title + '缺少结果，未核', None


def made(box):
    """这次请求以后导出/（试看在自己的文件夹）里有没有多出这一片。只在出片程序刚退的时候看，以后再看会把后来出好的算进来。拿不准就当有。"""
    try:
        req = safe.obj(safe.read(box / 'request.json'))
        began, places = safe.check(box / 'request.json').st_mtime, [Path(str(req.get('folder'))) / '导出', box / '试看']
        return any(f.is_file() and f.name.startswith(str(req.get('name') or '')) and f.stat().st_mtime >= began - 1 for p in places if p.is_dir() for f in p.iterdir())
    except ERRORS:
        return True


def never_up(box):
    """出片程序没启动起来：起它的那次亲眼看着它带着错误码退了，一个字的进度都没写过（它第一件事就是写进度），导出/ 里也没多出这一片，所以没有成片，可以再出。
    以 0 退出的不算：那多半是出好了、进度没写成，照旧说状态未知。"""
    if not optional(box / 'exit.json') or optional(box / 'result.json') or optional(box / 'done.txt') or any(box.glob('result.json.*.tmp')):
        return False
    data = safe.obj(safe.read(box / 'exit.json'))
    code = data.get('exitCode')
    return data.get('made') is False and type(code) is int and code != 0 and -2**31 <= code < 2**32


def describe(root, box, alive, started, read=None):
    req, version = record(root, box)
    title = label(req['file']) + ' ' + version[:12] + '（' + current(root, req, version) + '）'
    if req.get('sound'):
        title += ' 音频'
    if req.get('draft'):
        title += ' 试看'
    if req.get('start') is not None:
        title += ' 片段'
    if req.get('without'):
        title += ' 已排除部分轨道'
    name = req.get('name')
    if isinstance(name, str) and name:
        safe.relative(f'导出/{name}.mp4', '导出', '.mp4')
        title += ' ' + label(name)
    data = {}
    if optional(box / 'exit.json'):
        data = safe.obj(safe.read(box / 'exit.json'))
        if data.get('launchFailed') is True:
            return title + ' ' + NO_LAUNCH.format(why=data.get('launchWhy') if data.get('launchWhy') in LAUNCH_WHYS or re.fullmatch(r'错误码是 \d{1,10}', str(data.get('launchWhy'))) else '没有给出原因'), False
    if not optional(box / 'pid.txt'):
        owner = req.get('queuedBy')
        age = time.time() - safe.check(box / 'request.json').st_mtime
        if (type(owner) is int and 0 < owner <= 0xffffffff and 0 <= age < 30
                and req.get('queuedAt') is not None and alive(owner) and started(owner) == req['queuedAt']):
            return title + ' 排队中，等待出片程序启动。', False
        return title + ' 状态未知（未核），缺少进程号。', False
    pid = process(box)
    result, when = (read or result_for)(box, pid)
    state = result.get('state')
    if state == 'failed' and 'exitCode' in data:
        result.setdefault('exitCode', data['exitCode'])
    if state in ('done', 'failed', 'stopped'):
        rows = list(parts(root, box, req, result, when))
        return title + ' ' + '，'.join(row for row, _ in rows), all(ok for _, ok in rows)
    if state in ACTIVE and alive(pid) and matches(box, pid, started):
        return title + f" 运行中。还没交给软件等待时，只运行一次 later '@cut' wait {box.name}。", False
    code = data.get('exitCode')
    if not result and never_up(box):
        return title + ' ' + NOT_UP.format(code=code_said(code)), False
    return title + ' 状态未知（未核），缺少最终结果或无法确认进程。' + exit_note(code), False


def listing(root, scratch):
    from .main import alive, started
    rows = []

    def running(box):
        try:
            pid = process(box)
            return alive(pid) and matches(box, pid, started)
        except ERRORS:
            return False

    try:
        base = folder(root, scratch)
        if optional(base, True):
            for box in base.iterdir():
                if not JOB.fullmatch(box.name):
                    continue
                try:
                    at = safe.check(box, True).st_mtime_ns
                    live = running(box)   # 只有还在出的那份会正好读在换进度文件的那一下，隔一会儿再读；早就停了的读一次就算，不然几十份旧记录要等很久，按停也听不见
                    for again in (1, 1, 0) if live else (0,):
                        try:
                            line, _ = describe(root, box, alive, started, None if live else lambda b, pid: result_for(b, pid, 1))
                            break
                        except ERRORS:
                            if not again:
                                raise
                            time.sleep(.2)
                    rows.append((at, f'{box.name} {line}'))
                except ERRORS:
                    rows.append((0, f'{box.name} 项目、快照或回执未核，状态未知。'))
    except ERRORS:
        return UNKNOWN, 1
    if not rows:
        return '未核。没有本项目的出片记录，尚未启动的后台任务请查 later 消息。', 1
    return '\n'.join([line for _, line in sorted(rows, reverse=True)] +
                     ['只列已登记的出片。已交给软件等待的会自动回报，别重复出片。']), 0


def note_exit(box, **info):
    import json
    try:
        write(box, 'exit.json', json.dumps(info).encode())
    except ERRORS:
        pass


def matches(box, pid, started):
    began = started(pid)
    return (began is not None
            and safe.check(box / 'request.json').st_mtime * 1000 - 10 <= began
            <= safe.check(box / 'pid.txt').st_mtime * 1000 + 10)
