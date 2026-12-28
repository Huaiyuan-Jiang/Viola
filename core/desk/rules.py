"""The user's own checks: rules the user wrote down as programs, which the software runs on what a job changed or delivered.

No rule lives here. A check is a JSON file in the project's .creator/检查/ or in the user's 检查/ folder:
{"rule": the rule in the user's words, "run": [program, arguments...] started in that folder, "files": ["*.mp4", ...] what it looks at
(any file by default), "tell": what the member is told when it fails, "limit_s": its time limit (60 s by default, 600 at most)}.
It gets CHECK_INPUT, a JSON file (work, files, seat, job), and CHECK_OUTPUT, a folder of its own, and writes CHECK_OUTPUT/result.json:
{"passed": true or false, "problems": ["..."], "evidence": [{"label": "...", "value" or "text" or "image": ..., "measured": the exact number for the member only}]}. A check that writes
no such file, ends past its limit or cannot start is broken: neither passed nor the member's fault. One that passed and writes "skipped": a
sentence, found none of what it was given its to look at (only a CapCut draft's copies of the material): skipped, saying that sentence."""
import contextlib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from pathlib import Path

from .. import events
from ..bases import lowbox
from ..bases.base import HIDE, kill_tree, release, spawn, user_dir
from ..for_model import kit as model_kit
from ..gate import check, facts

FOLDER, WORKSHOP_DIR, LIMIT_S, MOST_S, KIT_S, MOST_BYTES = '检查', 'checks', 60, 600, 100, 20_000_000   # a member's own run waits about as long as its other kit commands
TEMPLATES_DIR = Path(__file__).resolve().parents[2] / 'checks_templates'
USING = threading.Lock()   # one waiver is used once, whichever jobs fail the same check at the same moment
TAKEN = {}   # job record -> {'用户/rel', '项目/检查/rel' or '项目/checks/rel': bytes}: the checks it started with, held by this process, not in a folder members write to
BIG = '!'    # in a taking: the check folders were past MOST_BYTES and were not taken whole
LINKED, UNSURE = '项目里的链接', '未确认'   # in a taking: a link in the project's check folders was not followed; the project files the user never stood behind
APPROVED = 'approved_checks.json'   # in the user's folder, outside every project: {project folder: {'项目/<folder>/rel': sha256}} the user stands behind
LINK_WHY = '项目的检查文件夹里有链接或目录联接（可能指到项目外面），软件没有跟着它读，项目里的检查都没跑；请把它换成真的文件夹和文件'
UNSURE_WHY = ('项目里有【条数】条新加、改过或删掉的检查没经过你确认，这次没跑。要你先确认，是防止成员自己放宽检查标准。'   # shown to the user word for word
              '成员做好的文件还在项目文件夹里。请到「交付检查」页查看，点「同意运行」，再在对话里让成员重新交一次，软件才会查。')   # said once, however many it held; headless looks for 「没经过你确认」 in it
HELD = 'unconfirmed'   # the state of a check not run because the user has not stood behind the project's check files: neither passed nor broken
HELD_NOTE = '检查{names}这次没运行：项目里的检查文件有新加、改过或删掉的，用户还没确认，不是你的问题，不用改文件。跟用户说到时只说一次，照这句说：{why}。'
# A new project the user makes in the window starts with these on (every one off, the first film went out unchecked; the member
# switched on 13 itself). What holds for almost any film and needs nothing extra installed; not the ones about one kind of work (停顿 for talk,
# 过短镜头 that a beat edit trips on purpose, 重复画面), nor 人脸字幕遮挡 (OpenCV), 剪映草稿 and 后期 (only with those).
DEFAULT_ON = ('编码器', '响度', '交付响度', '字幕时长', '字幕位置', '素材都在', '出片后黑屏静音', '画面空档', '声音咔哒', '成片大小', '色彩标签')
RETIRED = {'480p预览': '预览.py'}   # templates no longer shipped, and their script: a project that has one on can still switch it off
UNFINISHED = '默认交付检查_没开完.json'   # 新建项目时还没开成的那几条；用户动过开关的随即划掉，所以不会把用户关掉的又打开
GONE = '（已被删除）'
UNSTARTED = '检查要用的文件写不进去，这条没能启动（{error}）'
WITHDRAWN = '"静止.py"'.encode()   # the built-in 静止画面, taken out: a picture that holds still is no fault, and members animated films to pass it. A project that has it on still has the files; they never run


def folders(home):
    return {'用户': user_dir() / FOLDER, f'项目/{FOLDER}': Path(home) / FOLDER, f'项目/{WORKSHOP_DIR}': Path(home) / WORKSHOP_DIR}


def _split(key):
    """(source, rel) of a key in a taking: the project's two folders are sources of their own, never merged."""
    n = 2 if key.startswith('项目/') else 1
    return '/'.join(key.split('/')[:n]), '/'.join(key.split('/')[n:])


def _owner_only():
    if os.environ.get('CREATOR_SEAT'):   # every program a member runs carries it: what it changes is never what the user stood behind
        raise PermissionError('只有用户能启用、确认或草拟检查，成员不能替用户做。')


def _fenced(top, *parts):
    """top/parts when nothing on the way below the project folder `top` is a link or a junction (none can point outside it); else ValueError."""
    path = Path(top).joinpath(*parts)
    try:
        same = os.path.normcase(str(path.resolve())) == os.path.normcase(str(Path(top).resolve().joinpath(*parts)))
    except (OSError, RuntimeError):
        same = False
    if not same:
        raise ValueError(f'项目里的 {"/".join(parts)} 是链接或目录联接，可能指到项目外面，软件不跟着它读写。')
    return path


@contextlib.contextmanager
def _held(lock, wait=10):
    """A lock file held across processes for one step (events.claim, tried again until `wait` seconds are up)."""
    end = time.time() + wait
    while not (hold := events.claim(lock)):
        if time.time() > end:
            raise TimeoutError(f'{Path(lock).name} 被别的程序占着，稍后再试。')
        time.sleep(0.05)
    try:
        yield
    finally:
        events.let_go(hold)


def read(home, judged=False):
    """{source/rel: bytes} for every file of the check folders as they are now, MOST_BYTES at most (past that: BIG). A file gone or held
    while it is read is taken as not there. Always read under the project's checks.lock, whether its folders are there yet or not, so no
    window switches a template on, approves or drafts meanwhile; judged: the user's approvals read in the same hold (UNSURE)."""
    home, lock = Path(home), None
    try:   # a link on the way to the lock: no project check is read without it, only the user's own
        lock = _fenced(home.parent, home.name, 'checks.lock')
    except ValueError:
        pass
    with _held(lock) if lock else contextlib.nullcontext():
        taken = _read(home) if lock else dict(_read(home, project=False), **{LINKED: b''})
        # what runs is held to what the user stood behind when the job began; no project file read (a lock behind a link): that alone, none told deleted
        if judged and (bad := unsure(home, taken) if lock else [LINKED]):
            taken[UNSURE] = '\n'.join(bad).encode('utf-8')
        return taken


def _read(home, project=True):
    out, size, top = {}, 0, Path(home).parent
    for source, root in folders(home).items():
        mine, found = source != '用户', []
        if mine and not project:
            continue
        try:   # nothing of the project's is read through a link, nor looked at before the fence: what it points at may be anywhere
            mine and _fenced(top, Path(home).name, root.name)
        except ValueError:
            out[LINKED] = b''
            continue
        for folder, dirs, names in os.walk(root):
            dirs[:] = [d for d in dirs if d != '__pycache__' and not (mine and root.name == WORKSHOP_DIR and d == 'drafts')]
            if mine and (links := [d for d in dirs if facts.linked(Path(folder) / d)]):
                out[LINKED], dirs[:] = b'', [d for d in dirs if d not in links]
            found += [Path(folder) / name for name in names]
        for path in sorted(found):
            try:
                mine and _fenced(top, Path(home).name, root.name, *path.relative_to(root).parts)
                size += path.stat().st_size
                if size > MOST_BYTES:
                    return dict(out, **{BIG: b''})
                out[f'{source}/{path.relative_to(root).as_posix()}'] = path.read_bytes()
            except ValueError:
                out[LINKED] = b''
            except OSError:
                continue
    return out


def unsure(home, taken):
    """The project's files in a taking that the user never stood behind as they are (APPROVED, read anew), a link not followed among them,
    and the ones the user stood behind that are gone: a check whose file was deleted never just vanishes from what is held to account."""
    table, key = events.peek(user_dir() / APPROVED, {}), str(Path(home).parent.resolve())
    mine = table[key] if isinstance(table, dict) and isinstance(table.get(key), dict) else {}
    gone = sorted(k + GONE for k in mine if k.startswith((f'项目/{FOLDER}/', f'项目/{WORKSHOP_DIR}/')) and k not in taken)
    return [LINKED] * (LINKED in taken) + sorted(k for k, data in taken.items() if k.startswith('项目/') and mine.get(k) != hashlib.sha256(data).hexdigest()
                                                 and not (k not in mine and shipped(k, data))) + gone


def shipped(key, data):
    """In the project's checks folder, byte for byte the built-in template of that name (toggle_template's copy): the software's own code, at most one
    more built-in check on, never a check loosened (the approvals put back by another project's turn, all 31 template files waited)."""
    source, rel = _split(key)
    try:
        return source == f'项目/{WORKSHOP_DIR}' and '/' not in rel and (TEMPLATES_DIR / rel).is_file() and (TEMPLATES_DIR / rel).read_bytes() == data
    except OSError:
        return False


ours = shipped   # what counts as the software's own check as it wrote it: tools/old_checks.py adds the versions shipped before
_MISSING = object()


def _approve(top, changes, whole=False):
    """Into the user's own table: {'项目/rel': sha256, or None to drop it} for the project folder `top`; whole: what it stands behind now."""
    with _held(user_dir() / 'approved_checks.lock'):
        path = user_dir() / APPROVED
        try: table = events.load(path, _MISSING)
        except (OSError, ValueError): table = False
        if table is not _MISSING and not isinstance(table, dict):
            raise ValueError(f'检查确认记录（{path}）现在读不到或格式不对，这次没有改，免得丢掉其他项目的确认记录。若确认文件已损坏，可先备份再删除它。')
        table, key = ({} if table is _MISSING else table), str(Path(top).resolve())
        previous = table[key] if isinstance(table.get(key), dict) else {}
        if whole:   # 重新批准用户的修改，不改变软件最初装入的版本。
            previous = {k: v for k, v in previous.items() if k.startswith('默认/')}
        table[key] = {k: v for k, v in dict(previous, **changes).items() if v}
        facts.wrote(user_dir() / APPROVED, data := (json.dumps(table, ensure_ascii=False, indent=1) + '\n').encode('utf-8'))   # what the software leaves there
        _atomic_bytes(user_dir() / APPROVED, data)   # told first to a desk at work in another process too: its put-back never falls between


def check_version(taken, source, name):
    """What can change the result of check `name`: its spec, the files that names, the ones those name in turn, and any file no check names (it may be
    found some other way). Never what only other checks are made of: one of them switched on, off or changed asks nothing of this one again."""
    files = {rel: data for (mine, rel), data in zip(map(_split, taken), taken.values()) if mine == source}
    if f'{name}.json' not in files:
        return None
    texts = {rel: '' if b'\0' in data else data.decode('utf-8', 'ignore') for rel, data in files.items()}
    texts.update({rel: re.sub(r'(?:\\u[0-9a-fA-F]{4})+', lambda m: json.loads(f'"{m[0]}"'), texts[rel]) for rel in files if rel.endswith('.json')})   # a name as json.dumps writes it unless told not to
    named = {rel: re.compile(rf'(?<!\w){re.escape(Path(rel).name)}(?!\w)' + rf'|\b(?:import|from)\b[^\n]*(?<!\w){re.escape(Path(rel).stem)}(?!\w)' * rel.endswith('.py'))
             for rel in files}

    def reach(spec):
        seen, todo = {spec}, [spec]
        while todo:
            text = texts[todo.pop()]
            todo += (more := [rel for rel in files.keys() - seen if Path(rel).stem in text and named[rel].search(text)])
            seen.update(more)
        return seen
    specs = {rel for rel in files if rel.endswith('.json') and '/' not in rel}
    own = reach(f'{name}.json')
    others = specs.union(*(reach(rel) for rel in specs)) | {rel for rel in files if ours(f'{source}/{rel}', files[rel])}   # a template's helper may outlive its check
    seen = sorted((rel, hashlib.sha256(data).hexdigest()) for rel, data in files.items() if rel in own or rel not in others)
    return hashlib.sha256(json.dumps(seen).encode()).hexdigest()


def version(taken):
    """One digest of the project's check files in a taking, and of a link or the size cap that kept some unread: what the user looked at."""
    seen = sorted((k, hashlib.sha256(data).hexdigest()) for k, data in taken.items() if k.startswith('项目/') or k in (LINKED, BIG))
    return hashlib.sha256(json.dumps(seen).encode('utf-8')).hexdigest()


def approve_checks(project_dir, expected=None):
    """The user stands behind the project's checks as they are now (ones they wrote or changed themselves). Only the user, never a member.
    expected: the version the user looked at (approval_state); when the files are no longer that, nothing is approved."""
    _owner_only()
    home = _checks_dir(project_dir).parent
    with _held(_fenced(home.parent, home.name, 'checks.lock')):
        taken = _read(home)
        if LINKED in taken or BIG in taken:
            raise ValueError(LINK_WHY if LINKED in taken else f'检查文件夹总大小超过 {MOST_BYTES // 1_000_000} MB，没有确认。')
        if expected is not None and expected != version(taken):
            raise ValueError('检查文件在你打开清单后又发生了变化，没有直接确认；请重新核对后再确认。')
        mine = {k: hashlib.sha256(data).hexdigest() for k, data in taken.items() if k.startswith('项目/')}
        _approve(home.parent, mine, whole=True)
    return dict(approved=sorted(mine))


def prints(home, taken=None):
    """{key: sha256} of the check folders now, or of a taking."""
    return {key: hashlib.sha256(data).hexdigest() for key, data in (read(home) if taken is None else taken).items()}


def listed(taken):
    """{label: (source, name)}: each .json file at the top of a check folder is one check, every folder's its own. One whose name another
    folder has too is labelled with its folder: a project check the user never stood behind never stands in for the user's of that name."""
    found = [(source, rel[:-5]) for source, rel in (_split(k) for k in taken if WITHDRAWN not in taken[k]) if rel.endswith('.json') and '/' not in rel]
    names, out = [name for _, name in found], {}
    for source, name in found:   # in the order taken: a label another check's own name or an earlier label has gets a number, never one overwritten
        first = name if names.count(name) == 1 else f'{name}（{source}）'
        out[next(k for k in [first, *(f'{first} #{n}' for n in range(2, 2 * len(found) + 3))] if k not in out and (k == name or k not in names))] = (source, name)
    return out


def title_of(name, spec=None):
    """What the user reads a check as: the title its spec gives, else the built-in template's of that name (a copy switched on before
    templates had titles), else its name. The window's check page calls the built-in ones the same (test_rules holds them together)."""
    return next((' '.join(t.split())[:60] for t in (g.get('title') for g in (spec, events.peek(TEMPLATES_DIR / f'{name}.json', {})) if isinstance(g, dict))
                 if isinstance(t, str) and t.strip()), name)   # one line, short: it goes into sentences


def _named(key, taken):
    """What the user reads for a file of the check folders (notice): the title of its check, a program by the check of its folder that names it,
    else the built-in one that does, else its own name; '' for one starting with _ (the program several checks share); a mark as it is."""
    source, rel = _split(key)
    if '/' not in key or rel.startswith('_'):
        return key if '/' not in key else ''
    mine = next((k[len(source) + 1:-5] for k, data in taken.items() if k.startswith(source + '/') and k.endswith('.json') and f'"{rel}"'.encode() in data), None)
    built = next((p.stem for p in TEMPLATES_DIR.glob('*.json') if f'"{rel}"' in p.read_text(encoding='utf-8')), None)
    return f'「{title_of(rel[:-5] if rel.endswith(".json") else mine or built or Path(rel).stem)}」'


def take(home, record, earlier=None):
    """At the start of a job: the checks it is held to, kept in this process, so that changing them meanwhile (the folders, or a copy in the
    project) changes nothing for it. A job that carries on one that waited for an answer keeps that one's checks."""
    taken = TAKEN.pop(str(Path(earlier)), None) if earlier else None   # its record is kept with forward slashes
    taken = read(home, judged=True) if taken is None else taken
    TAKEN[str(record)] = taken
    names = dict(listed(taken), **{mark: mark for mark in (BIG, LINKED) if mark in taken})   # not all taken: the gate runs and says so, whatever was read
    events.save(Path(record) / '检查.json', dict(prints=prints(home, taken), checks=sorted(names)))   # for the record; never read back
    return names


def unpack(taken, source):
    """A folder of its own, outside the project, with one source's checks as they were taken; the error itself when they could not be written."""
    folder = None
    try:
        folder = Path(tempfile.mkdtemp(prefix='creator_check_'))
        for (mine, rel), data in zip(map(_split, taken), taken.values()):
            if mine == source and rel:
                (folder / rel).parent.mkdir(parents=True, exist_ok=True)
                (folder / rel).write_bytes(data)
    except OSError as error:   # 准备不好只算这一处的检查没能启动，别处的照跑，做好的片子照交
        folder and shutil.rmtree(folder, ignore_errors=True)
        return error
    return folder


def notice(home, job=None, seat=None, busy=(), carried=False):
    """Tell the user when the checks are not what they were when the software last looked (at the start and the end of every job), by
    the checks the changed files belong to, as the user reads them: the folders are where members work too. Never the echo of what the
    user just switched on or off in the window (every change one the user stands behind, no job held to the checks before). Returns the words, or ''."""
    with USING:
        now = prints(home, taken := read(home))
        last = next((e.get('prints') for e in reversed(events.read(home)) if e['kind'] == 'checks.seen'), {})
        last = last if isinstance(last, dict) else {}   # a line without its prints, or prints not a table: as if nothing was seen
        if now == last:
            return ''
        events.emit(home, 'checks.seen', prints=now)
    changes = [(how, keys) for how, keys in (('新增了', now.keys() - last.keys()), ('删除了', last.keys() - now.keys()),
                                             ('修改了', {k for k in now.keys() & last.keys() if now[k] != last[k]})) if keys]
    if not (job or busy or carried) and not {k for _, keys in changes for k in keys} & {k.removesuffix(GONE) for k in unsure(home, taken)} and all(
            k.startswith('项目/') for _, keys in changes for k in keys):
        return ''
    parts = [f'{how}{"、".join(dict.fromkeys(n for n in (_named(k, taken) for k in sorted(keys)) if n)) or "几条检查共用的程序"}' for how, keys in changes]
    others = f'（期间 {"、".join(busy)} 也在处理中）' if busy else ''
    when = f'是在{seat}开始任务后改的{others}，这次仍按开始前的规则检查' if job else f'变动时 {"、".join(busy)} 正在处理任务' if busy else ''
    kept = '；这次是接着之前等你回复的任务继续，仍按那次开始前的规则检查' if carried else ''
    tail = (when + kept).lstrip('；')
    text = f'交付检查变了：{"；".join(parts)}。' + (f'{tail}。' if tail else '')
    events.emit(home, 'checks.changed', sender='desk', audience='owner', text=text, job=job, seat=seat)
    return text


def waive(home, name, reason='', seat=None, rid=None, scope=None):
    """The user lets check `name` pass once (for `seat` only, when given): the next time it fails or breaks at a delivery.
    `rid`: the request's own id, so that one handed to a desk that stopped just then is not written twice."""
    with USING:
        log = events.read(home)
        if rid and any(e.get('rid') == rid for e in log if e['kind'] in ('waive', 'waive.scoped')):
            return None
        if scope is not None:  # Old versions must never read a selection as a whole-check waiver.
            return events.emit(home, 'waive.scoped', sender='owner', id=rid or uuid.uuid4().hex, check=name, reason=reason, seat=seat, rid=rid, scope=scope)
        return events.emit(home, 'waive', sender='owner', id=1 + sum(e['kind'] == 'waive' for e in log), check=name, reason=reason, seat=seat, rid=rid)


def _stamp(work, rel):
    try:
        info = (Path(work) / rel).stat()
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
    except OSError:
        return None


def _content_id(work, files, starting, cached):
    """Only failed checks need an identity. Share reads within one delivery, never across submissions."""
    hashes = []
    for rel in files:
        before = starting.get(rel)
        if not before or not check.inside(work, rel) or _stamp(work, rel) != before:
            return None
        if rel not in cached:
            digest = hashlib.sha256()
            try:
                with (Path(work) / rel).open('rb') as stream:
                    for block in iter(lambda: stream.read(1024 * 1024), b''):
                        digest.update(block)
            except OSError:
                return None
            if _stamp(work, rel) != before:
                return None
            cached[rel] = digest.hexdigest()
        hashes.append((rel, cached[rel]))
    return hashlib.sha256(json.dumps(hashes).encode()).hexdigest()


def matches(event, got, job):
    if 'scope' not in event:
        # The old picker saved a partial selection as prose alone, with no files or member.
        return event['kind'] == 'waive' and not str(event.get('reason', '')).startswith('只放行这几处：')
    s = event['scope']
    if not got or not isinstance(s, dict) or s.get('state') != got['state'] or not s.get('seat') or s['seat'] != event.get('seat'):
        return False
    if s.get('check_version') != got.get('check_version'):
        return False
    files = got.get('files', [])
    if s.get('files') != files or (not files and str(s.get('job')) != str(job)):
        return False
    if files and (not got.get('content_id') or s.get('content_id') != got['content_id']):
        return False
    if not got['problems']:
        return s.get('problems') == [] and s.get('why') == got['why']
    return bool(Counter(got['problems']) & Counter(s.get('problems') or []))


def waiver(home, name, seat, job, got=None):
    """The user's unused waiver for this check, now used by this job; None when there is none."""
    with USING:
        log = events.read(home)
        used = {e['waive'] for e in log if e['kind'] == 'waive.used'}
        found = next((e for e in log if e['kind'] in ('waive', 'waive.scoped') and e['check'] == name and e['id'] not in used
                      and e.get('seat') in (None, seat) and matches(e, got, job)), None)
        if found:
            events.emit(home, 'waive.used', waive=found['id'], job=job, seat=seat, check=name)
        return found


def let_pass(home, label, seat, job, got, used):
    """Every waiver the user gave for this very result, all used by this delivery (one place let pass in the window, another on the phone):
    the places they name are taken out, and with none left the check is waived. A place no waiver names stays."""
    whole, covered, reasons = got['problems'], [], []
    while used:
        scope, remaining = used.get('scope'), list(got['problems'])
        reasons += [used['reason']] * bool(used['reason'])
        if scope is not None:
            got.setdefault('waived_round', scope.get('round'))
            # Keep earlier choices only in the result for the remaining places.
            # A fresh waiver must still match a newly selected place.
            for problem in scope['problems'] + (scope.get('previous') or []):
                if problem in remaining:
                    remaining.remove(problem)
                    covered.append(problem)
        if scope is None or not remaining:
            got.update(state='waived', problems=whole, why=f'{got["why"] or "；".join(whole)}；你放行了这一次' + (f'：{"；".join(reasons)}' if reasons else ''))
            got.pop('waived_problems', None)
            return
        got.update(waived_problems=covered, problems=remaining)
        used = waiver(home, label, seat, job, got)


def subtitle_choices(work, record, checks, said):
    """A numbered answer can explain only the same short captions sent back by our own template."""
    c = next((x for x in checks if x['name'] == '字幕时长' and x.get('source') == '项目/checks'
              and x['state'] == 'failed' and x['problems']), None)
    if not c:
        return said
    taken = TAKEN.get(str(record), {})
    try:
        for name in ('字幕时长.json', '_剪法.py', '_ff.py'):
            key = '项目/checks/' + name
            if not ours(key, taken.get(key)):   # one the user changed says what it says
                return said
        files = []
        for rel in c['files']:
            info = (Path(work) / rel).stat()
            files.append([rel, info.st_size, info.st_mtime_ns])
        path = Path(record) / '字幕时长.json'
        last = events.load(path, {})
        scope = dict(files=files, problems=c['problems'], evidence=c['evidence'], version=c['check_version'])
        same = isinstance(last, dict) and last.get('scope') == scope
        reasons = dict(last.get('reasons', {})) if same else {}
        numbers = {str(i) for i in range(1, len(c['problems']) + 1)}
        keep = []
        for line in said.splitlines():
            m = re.fullmatch(r'\s*照样出\s*([0-9]+(?:\s*[、,，]\s*[0-9]+)*)\s*[:：]\s*(\S.*)', line)
            selected = set(re.split(r'\s*[、,，]\s*', m[1])) if m else set()
            if same and selected and selected <= numbers - reasons.keys():
                reasons.update(dict.fromkeys(selected, m[2].strip()))
            else:
                keep.append(line)
        events.save(path, dict(scope=scope, reasons=reasons))
    except (OSError, ValueError, TypeError):
        return said
    left = [(str(i), p) for i, p in enumerate(c['problems'], 1) if str(i) not in reasons]
    c['problems'] = [p for _, p in left]
    if reasons:
        c['explanations'] = reasons
    if left:
        c['tell'] += ' 若有意保留，单起一行写「照样出 编号：原因」。字幕编号为' + '；'.join(f'{n} {p}' for n, p in left) + '。'
    else:
        c.update(state='skipped', why='成员已逐处说明保留短字幕的原因')
    return '\n'.join(keep) if reasons else said


def judged(work, record, stop=None, kit=False, said=''):
    """The delivery check, then the user's checks on the files as it left them, as one result: check.run's, plus `checks` and `broken`.
    kit: a member's own run before it reports (slow checks may be left for the delivery; it uses up no waiver of the user's).
    said: its answer; a job that made no piece (nothing, or only a CapCut draft's own files) hands again what earlier jobs made and it names
    (asked to hand one version again, or for a draft to go with one, it makes nothing new and the earlier piece is what is handed)."""
    result = check.run(work, record, stop)
    card, job = events.load(Path(record) / 'card.json', {}), events.load(Path(record) / 'job.json', {})
    mine = bool(TAKEN.get(str(record)) or card.get('deliver'))   # checks to run (or a fault of their folders to tell): with none, no earlier job's record is read
    made = [] if result['fault'] or not mine else newest(result['changed']) + (again(work, record, said) if not facts.handed(work, result['changed']) else [])   # a gate fault looks at nothing
    matched = set()
    checks = [] if result['fault'] or not mine else run(work, record, made, card.get('deliver', {}), job.get('seat'), stop, kit, matched)
    if not kit and checks:
        clean = subtitle_choices(work, record, checks, said)
        if clean != said:
            result['clean_reply'] = clean
    told = {n for c in checks if c['state'] == 'failed' for n in map(Path, made) if n.name in ''.join(c['problems'])}   # a check of the user's said it already
    made = facts.handed(work, matched)   # the batch offered to the checks, not every change in the project
    result.update(looked=made, check_counts=Counter((c['state'] for c in checks), passed=0, failed=0, skipped=0))
    pieces = [] if result['fault'] else sorted(set(events.load(Path(record) / 'pieces.json', [])) | set(facts.handed(work, result['changed'])))   # every piece this job showed at a check, a file that came and went among them
    pieces and events.save(Path(record) / 'pieces.json', pieces)
    floor = [] if result['fault'] else hidden(work, pieces + job.get('top', [])) + [
        i for i in model_kit.side('unplayable', work, facts.handed(work, result['changed']), card.get('task', ''), other=[]) if Path(i['where']) not in told]
    if not checks and not floor:
        return dict(result, checks=[], broken=[], unconfirmed=[])
    issues = list(result['issues']) + floor
    reminders = [c for c in checks if c.get('advisory') and c['state'] in ('failed', 'broken', 'later')]
    for c in reminders:
        c['reminder'] = f'「{c["title"]}」' + ('；'.join(c['problems']) or c['why'] or '未能核实')
    for c in checks:
        if c['state'] == 'failed' and not c.get('advisory'):   # what it is told is what the check said, the sentence its writer gave and what it measured, as they are
            problem, seen = '；'.join(c['problems']).rstrip('。') or '检查未返回具体原因', '；'.join(f'{x["label"]} {x.get("measured", x["value"])}' for x in c['evidence'] if 'value' in x)
            issues.append(dict(code='rule', where=f'检查「{c.get("title", c["name"])}」', problem=problem + '。', fix=c['tell'] + f'（量到的：{seen}）' * bool(seen),
                               **({'parts': [p.rstrip('。') + '。' for p in c['problems']]} if len(c['problems']) > 1 else {}), sign=f'rule{c["name"]}{problem}{seen}'))   # the numbers are in the evidence: one that moved is something new
    broken, later, held = ([c for c in checks if c['state'] == s and not c.get('advisory')] for s in ('broken', 'later', HELD))
    shut = lambda c: ('出错了' if c in broken else '', c['why'])   # noqa: E731   the checks one reason kept from running are named together, the reason once
    skipped = {}
    for i, c in enumerate(checks):
        if c['state'] == 'skipped' and c.get('why'):
            why = c['why']
            group = None if '找不到对应的时间线' in why else i
            skipped.setdefault((group, why), []).append(f'「{c.get("title", c["name"])}」')
    notes = [c['reminder'] for c in reminders] + ['检查' + '、'.join(f'「{c.get("title", c["name"])}」' for c in broken + later if shut(c) == (state, why)) + f'{state}（{why}），不是你的问题。' for state, why in dict.fromkeys(map(shut, broken + later))] + [
        HELD_NOTE.format(names='、'.join(f'「{c.get("title", c["name"])}」' for c in held), why=held_why(held))] * bool(held) + [   # one note for them all, the reason once
        f'检查{"、".join(names)}这次跳过了：{why}。跟用户说到它时照这个原因说。' for (_, why), names in skipped.items()]   # the reason is passed on, so the reply never says no reason was given
    return dict(result, passed=not issues and not broken and not later and not held, issues=issues, checks=checks, broken=broken, unconfirmed=held,   # not run through is not passed
                feedback=check.words(issues, result['fixed'], notes, held=bool(broken or later or held)))

held_why = lambda held: UNSURE_WHY.replace('【条数】', str(len(held))).rstrip('。')   # noqa: E731   what the user reads, once, of the checks a job did not run for want of the user's confirmation


def before(work, record):
    """What earlier jobs of the project made (never the user's own material) and is still in the folder."""
    made = {c for r in Path(record).parent.glob('*/result.json') if r.parent != Path(record) for c in events.meta(r).get('changed') or []}   # meta: one old job's file cut short by a power cut is passed over, never the end of every later job
    return [c for c in sorted(made) if check.inside(work, c) and (Path(work) / c).is_file()]


def again(work, record, said):
    """What earlier jobs made and `said` names by its file name."""
    return [c for c in before(work, record) if re.search(rf'(?<![\w.-]){re.escape(Path(c).name)}(?![\w.-])', said or '', re.I)]


VERSION = re.compile(r'^(.*?)[_\-\s]*v(\d+)$', re.I)


def newest(changed):
    """The files a job changed but for one a later version of the same job stands in for: X_v1 when X_v2 is there too (the same stem, its number bigger: a check measures the newest version only, so an older one left beside it never fails a job)."""
    def parts(rel):
        m = VERSION.match(Path(rel).stem)
        return m and (Path(rel).parent, Path(rel).suffix.lower(), m.group(1).casefold(), int(m.group(2)))
    seen = [parts(rel) for rel in changed]
    return [rel for rel, a in zip(changed, seen) if not (a and any(b and b[:2] == a[:2] and b[3] > a[3] and b[2] == a[2] for b in seen))]


def hidden(work, shown):
    """Of the pieces the user had in the folder during the job (`shown`), those now gone from it and found in the software's own (.creator), where the user
    never looks (an old version moved there so that a check would pass is put back, not hidden). A scrap the AI put away itself is no piece."""
    away = [d for d in (Path(work) / '.creator').glob('*') if d.is_dir() and d.name != 'jobs']
    return [dict(code='hidden', where=rel, problem='这个文件从项目文件夹挪进了软件自己的文件夹，用户在项目文件夹里找不到它了。', fix=HIDDEN) for rel in dict.fromkeys(shown) if not rel.startswith('.')
            and Path(rel).suffix.lower() in facts.MEDIA and not facts.SCRAPPY(Path(rel)) and not (Path(work) / rel).exists() and any(next(d.rglob(Path(rel).name), None) for d in away)]


HIDDEN = '把它放回原来的地方。上一版留在项目文件夹里，不挪不删；检查只量每份成片最新的那一版，留着的旧版不会让检查不过。用户明说不要旧版时才删。'


def _reminders(home, taken):
    """只认当初装进去的说明和程序。旧项目没有副本指纹时，仍要和随包文件核对。"""
    table = events.peek(user_dir() / APPROVED, {})
    mine = table.get(str(home.parent.resolve())) if isinstance(table, dict) else None
    mine = mine if isinstance(mine, dict) else {}
    try:
        enabled = events.load(_fenced(home.parent, home.name, '默认交付检查.json'), [])
    except (OSError, ValueError):
        enabled = DEFAULT_ON
    prefix = f'项目/{WORKSHOP_DIR}/'
    reminders = set()
    for name in DEFAULT_ON:
        spec = f'{name}.json'
        if prefix + spec not in taken:
            continue
        saved = '默认/' + spec in mine
        if not saved and (not isinstance(enabled, (list, tuple)) or name not in enabled):
            continue
        try:
            script = json.loads(taken[prefix + spec])['run'][1]
            if not isinstance(script, str) or Path(script).name != script:
                continue
        except (ValueError, IndexError, KeyError, TypeError, RecursionError):
            continue
        files = (spec, script, '_ff.py')
        if all(prefix + f in taken and (
                mine.get('默认/' + f) == hashlib.sha256(taken[prefix + f]).hexdigest() if saved
                else shipped(prefix + f, taken[prefix + f])) for f in files):
            reminders.add(name)
    return reminders


def run(work, record, changed, deliver, seat, stop=None, kit=False, matched=None):
    """Each check of this job on the files it changed or delivered: [dict(name, source, rule, tell, state, problems, evidence, why, seconds)].
    state: passed, failed, broken, skipped (none of its files in this job), waived (the user let a failure pass), later (a member's own run
    ran out of time: the delivery runs it whole), stopped. Only the delivery uses up a waiver, never a member's own run."""
    home = Path(record).parent.parent
    taken = TAKEN.get(str(record)) or {}
    files = [rel for rel in dict.fromkeys([*changed, *deliver]) if check.inside(work, rel) and (Path(work) / rel).is_file()   # one deleted is not there to look at, one outside is never handed over
             and not any(part.startswith('.') for part in Path(rel).parts)]   # nor the software's own in a hidden folder 
    starting, cached = {rel: _stamp(work, rel) for rel in files} if not kit else {}, {}
    end, out, places = time.time() + KIT_S if kit else None, [], {source: unpack(taken, source) for source in folders(home)}
    fault = dict(name='检查文件夹', source='项目', rule='', tell='', state='broken', problems=[], evidence=[], seconds=0)
    if BIG in taken:   # a fault of the gate on every job it holds, however many checks were read before the cap
        out.append(dict(fault, why=f'检查文件夹总大小超过 {MOST_BYTES // 1_000_000} MB，没能完整加载，所有检查都没跑；请只保留检查需要的文件'))
    if LINKED in taken and BIG not in taken:
        out.append(dict(fault, why=LINK_WHY))
    if (want := events.load(Path(record) / 'card.json', {}).get('approval_version')) and want != version(taken):   # the version the user confirmed when handing the work over
        out.append(dict(fault, why='检查文件在你确认之后又变了，和交这件活时确认的那一版对不上，这次没有按它检查；请重新核对检查清单再确认'))
    bad, checks = taken.get(UNSURE, b'').decode('utf-8').split('\n'), sorted(listed(taken).items()) if BIG not in taken else []
    earlier = [str(Path(work) / rel) for rel in before(work, record) if rel not in files] if checks else []   # for a check that tells pieces from material (成片大小)
    if any(b.endswith(GONE) for b in bad) and BIG not in taken and LINKED not in taken and all(source == '用户' for _, (source, _) in checks):   # said even with no check left; nothing can be confirmed until a link is gone
        out.append(dict(fault, name='项目里的检查', state=HELD, why=''))
    advisory = _reminders(home, taken) if checks else set()
    try:
        for label, (source, name) in checks:
            # never started when not every file of the project's is what the user stood behind; the user's own of the same name still runs
            got = dict(fault, source=source, why=LINK_WHY) if source != '用户' and LINKED in taken else dict(fault, source=source, state=HELD, why='') if (
                source != '用户' and UNSURE in taken) else dict(fault, source=source, why=UNSTARTED.format(error=places[source])) if isinstance(places[source], OSError) else one(work, record, places[source], name, source, files, seat, stop, end, earlier, matched)
            if got['state'] == 'broken':
                got.setdefault('files', sorted(files))
            if got['state'] in ('failed', 'broken'):
                got['check_version'] = check_version(taken, source, name)
            got.update(name=label, title=got.get('title', title_of(name)) + label[len(name):])
            if name in advisory and source == f'项目/{WORKSHOP_DIR}' and got['state'] != HELD:
                got['advisory'] = True
            if not kit and got['state'] in ('failed', 'broken') and got.get('files') and not got.get('advisory'):   # a reminder holds nothing up: there is nothing to let pass
                got['content_id'] = _content_id(work, got['files'], starting, cached)
            if not kit and got['state'] in ('failed', 'broken') and got['why'] != LINK_WHY and not got.get('advisory') and (used := waiver(home, label, seat, Path(record).name, got)):
                let_pass(home, label, seat, Path(record).name, got, used)
            out.append(got)
    finally:
        for folder in places.values():
            isinstance(folder, OSError) or shutil.rmtree(folder, ignore_errors=True)
    return out


def one(work, record, folder, name, source, files, seat, stop, end, earlier=(), matched=None):
    got = dict(name=name, title=title_of(name), source=source, rule='', tell='', state='broken', problems=[], evidence=[], why='', seconds=0)
    try:
        spec = json.loads((folder / f'{name}.json').read_text(encoding='utf-8-sig'))
        run, patterns, limit = spec['run'], spec.get('files') or ['*'], spec.get('limit_s', LIMIT_S)
        if not (run and all(isinstance(a, str) for a in run + patterns) and isinstance(limit, (int, float)) and limit == limit):   # NaN: no deadline ever
            raise TypeError('run 和 files 需要写成文本列表，limit_s 填秒数')
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:   # a check written wrong is said, never skipped
        return dict(got, why=f'{source}的检查文件 {name}.json 无法读取或格式不对（{error}）')
    got.update(rule=str(spec.get('rule', '')), tell=str(spec.get('tell', '')), title=title_of(name, spec))
    mine = [rel for rel in files if any(fnmatch.fnmatch(rel.casefold(), p.casefold()) for p in patterns)]
    got['files'] = sorted(mine)
    if not mine:
        return dict(got, state='skipped', why='这次没有改到或交出它要查的文件')
    if stop and stop() or end and time.time() > end:   # nothing more is started once stopped, or once a member's own run is out of time
        return dict(got, state='stopped' if stop and stop() else 'later', why='按了停' if stop and stop() else '这次没查完，正式交付时会完整检查')
    if matched is not None:   # the files offered to this round's checks, never inferred from an earlier answer or the folder afterwards
        matched.update(mine)
    out = Path(record) / 'checks' / f'{uuid.uuid4().hex[:8]}_{name}'   # each run its own folder: a member's run and the delivery's may overlap
    try:
        out.mkdir(parents=True)
        events.save(out / 'input.json', dict(work=str(work), files=[str(Path(work) / rel) for rel in mine], seat=seat, job=Path(record).name, earlier=list(earlier)))
    except OSError as error:   # 结果没地方写，这条就没跑成；不能让整件活跟着断
        return dict(got, why=UNSTARTED.format(error=error))
    program = sys.executable if run[0] in ('python', 'python3', 'py') else str(folder / run[0]) if (folder / run[0]).is_file() else run[0]
    started, deadline, late = time.time(), time.time() + min(max(limit, 1), MOST_S), None
    try:
        with open(out / 'output.txt', 'wb') as said:
            kw = dict(cwd=folder, stdin=subprocess.DEVNULL, stdout=said, stderr=subprocess.STDOUT, creationflags=HIDE,
                      env=dict(os.environ, CHECK_INPUT=str(out / 'input.json'), CHECK_OUTPUT=str(out), PYTHONIOENCODING='utf-8'))
            # a check of the project's is the members' writing: as low as they run when the user turned that on; the user's own is not
            proc = lowbox.spawn(None, [program, *run[1:]], work=work, **kw) if source != '用户' and lowbox.on() else spawn([program, *run[1:]], **kw)
    except (OSError, ValueError) as error:   # ValueError: an argument no program can be given (a null character)
        return dict(got, why=f'检查程序无法启动：{error}')
    while proc.poll() is None and not late:
        late = 'stopped' if stop and stop() else 'timeout' if time.time() > deadline else 'later' if end and time.time() > end else None
        if late:
            kill_tree(proc)
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:   # what the system would not end is left to it; the turn goes on
                pass
        time.sleep(0.05)
    got['seconds'] = round(time.time() - started, 1)
    release(proc)
    if late:
        return dict(got, state='broken' if late == 'timeout' else late, why=dict(stopped='按了停', later='这次没查完，正式交付时会完整检查',
                                                                          timeout=f'运行超时，超过了 {round(deadline - started)} 秒')[late])
    try:
        result = json.loads((out / 'result.json').read_text(encoding='utf-8-sig'))
        if type(result['passed']) is not bool:
            raise TypeError
    except (OSError, ValueError, KeyError, TypeError):   # a program that crashed exits 1 as well: only the file says passed or failed
        try:
            tail = (out / 'output.txt').read_text(encoding='utf-8', errors='replace')[-300:].strip()
        except OSError:
            tail = ''
        raw = 'Traceback' in tail or 'File "' in tail   # a program's own crash goes to the evidence; a sentence a check wrote for people stays in the words
        return dict(got, why=f'这条检查自己出错了，没有查完（错误码 {proc.returncode}），不算没通过' + f'：{tail}' * bool(tail and not raw), evidence=[dict(label='检查程序最后的输出', text=tail)] * raw)
    if result['passed'] and isinstance(result.get('skipped'), str) and result['skipped'].strip():   # none of what it was given is its to look at
        return dict(got, state='skipped', why=' '.join(result['skipped'].split())[:200])
    problems = result.get('problems') if isinstance(result.get('problems'), list) else [result['problems']] if result.get('problems') else []
    return dict(got, state='passed' if result['passed'] else 'failed', problems=[str(p)[:500] for p in problems[:10]], evidence=proof(work, out, result.get('evidence')))


def proof(work, out, items):
    """What the check left to look at, ten at most: a number or a text as it is, a picture as its path (from the project folder when inside it)
    when it is in the check's own folder and 5 MB at most."""
    kept = []
    for item in (items if isinstance(items, list) else [])[:10]:
        item = item if isinstance(item, dict) else dict(text=item)
        label, picture = str(item.get('label', ''))[:80], (out / str(item['image'])).resolve() if 'image' in item else None
        if picture and picture.is_file() and picture.is_relative_to(out.resolve()) and picture.stat().st_size <= 5_000_000:
            kept.append(dict(label=label, image=(picture.relative_to(Path(work).resolve()) if picture.is_relative_to(Path(work).resolve()) else picture).as_posix()))
        elif picture:
            kept.append(dict(label=label, text='图片未保存：文件不存在、超过 5 MB 或不在检查目录内'))
        elif isinstance(item.get('value'), (int, float, str)) and not isinstance(item.get('value'), bool):
            kept.append(dict(label=label, value=item['value'][:200] if isinstance(item['value'], str) else item['value'],
                             **({'measured': str(item['measured'])[:200]} if isinstance(item.get('measured'), (int, float, str)) and not isinstance(item.get('measured'), bool) else {})))   # in units the user does not read: the member's only
        else:
            kept.append(dict(label=label, text=str(item.get('text', ''))[:2000]))
    return kept


def _checks_dir(project_dir):
    folder = Path(project_dir)
    home = folder if folder.name == '.creator' else folder / '.creator'
    return home / WORKSHOP_DIR


def _atomic_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.part')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def list_templates(project_dir):
    """List all built-in check templates in checks_templates/ and whether each is enabled in .creator/checks/ (never read through a link)."""
    target = _checks_dir(project_dir)
    fence = lambda *rel: _fenced(target.parent.parent, target.parent.name, WORKSHOP_DIR, *rel)   # noqa: E731  each name, before it is looked at
    fence()
    out = []
    if not TEMPLATES_DIR.is_dir():
        return out
    for spec_path in sorted(TEMPLATES_DIR.glob('*.json')):
        try:
            spec = json.loads(spec_path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError):
            continue
        if not isinstance(spec, dict) or not isinstance(spec.get('run'), list):
            continue
        name = spec_path.stem
        run_cmd = spec.get('run') or []
        script = run_cmd[1] if len(run_cmd) > 1 and isinstance(run_cmd[1], str) else ''
        out.append(dict(name=name, title=title_of(name, spec), rule=str(spec.get('rule', '')), files=list(spec.get('files') or ['*']),
                        tell=str(spec.get('tell', '')), limit_s=spec.get('limit_s', LIMIT_S), script=script,
                        enabled=fence(f'{name}.json').is_file()))
    return out + [dict(name=name, title=name, rule='软件不再自带这条检查，关掉以后就不会再出现。', files=[], tell='', limit_s=LIMIT_S, script=script, enabled=True)
                  for name, script in RETIRED.items() if not (TEMPLATES_DIR / f'{name}.json').is_file() and fence(f'{name}.json').is_file()]


def approvals(project_dir):
    return approval_state(project_dir)['unapproved']


def approval_state(project_dir):
    """dict(unapproved: the project's check files the user has not stood behind as they are now (new, changed, gone, or a link), version:
    of the files as read in that same hold), for the workshop to ask about and approve just what the user saw. A .creator that is a link is
    never looked into; with none, no lock file is made."""
    home = _checks_dir(project_dir).parent
    try:
        _fenced(home.parent, home.name)
    except ValueError:
        return dict(unapproved=[LINKED], version=version({LINKED: b''}))
    taken = read(home, judged=True) if home.is_dir() else {}
    return dict(unapproved=[k for k in taken.get(UNSURE, b'').decode('utf-8').split('\n') if k], version=version(taken))


def toggle_template(project_dir, name, enabled):
    """Atomically enable (copy spec, script, and shared _ff.py) or disable a built-in check template in .creator/checks/. The files it writes
    are what the user stands behind (APPROVED); only the user, never a member, and never through a link or while a job takes its checks."""
    _owner_only()
    name = str(name or '').strip()
    if not name or Path(name).name != name or name in ('.', '..'):
        raise ValueError(f'模板名不合法：{name!r}')
    spec_src = TEMPLATES_DIR / f'{name}.json'
    gone = name in RETIRED and not spec_src.is_file()   # one no longer shipped is only ever switched off
    if not spec_src.is_file() and not gone or gone and enabled:
        raise ValueError(f'找不到内置检查模板：{name}')
    spec = dict(run=['python', RETIRED[name]]) if gone else json.loads(spec_src.read_text(encoding='utf-8-sig'))
    run_cmd = spec.get('run') or []
    script_name = run_cmd[1] if len(run_cmd) > 1 and isinstance(run_cmd[1], str) else ''
    target = _checks_dir(project_dir)
    top, spec_dst = target.parent.parent, target / f'{name}.json'
    with _held(_fenced(top, target.parent.name, 'checks.lock')):
        return _toggle(top, target, name, script_name, spec_dst, enabled)


def _toggle(top, target, name, script_name, spec_dst, enabled):
    fence = lambda *rel: _fenced(top, target.parent.name, WORKSHOP_DIR, *rel)   # noqa: E731
    fence()

    def crossed_off():
        path = _fenced(top, target.parent.name, UNFINISHED)
        left = events.peek(path, []) if path.exists() else []
        if isinstance(left, list) and name in left:
            events.save(path, [n for n in left if n != name])

    if enabled:
        files = [f for f in dict.fromkeys(['_ff.py', script_name, f'{name}.json']) if f and (TEMPLATES_DIR / f).is_file()]
        prev = {f: fence(f).read_bytes() if fence(f).is_file() else None for f in files}
        wrote = {}
        try:
            for file in files:   # the spec last: a check is there once all it needs is
                _atomic_bytes(fence(file), data := (TEMPLATES_DIR / file).read_bytes())
                wrote[f'项目/{WORKSHOP_DIR}/{file}'] = hashlib.sha256(data).hexdigest()
            defaults = events.peek(_fenced(top, target.parent.name, '默认交付检查.json'), [])
            if name in DEFAULT_ON and isinstance(defaults, list) and name in defaults:
                wrote.update({'默认/' + k.split('/')[-1]: v for k, v in wrote.items()})
            _approve(top, wrote)
        except BaseException:
            for file, old in reversed(list(prev.items())):
                with contextlib.suppress(OSError, ValueError):
                    _atomic_bytes(fence(file), old) if old is not None else fence(file).unlink(missing_ok=True)
            raise
        with contextlib.suppress(OSError):   # 没划掉也只是再开一遍同一条
            crossed_off()
    else:   # every other spec looked at first, whatever is written in it; only then anything deleted
        crossed_off()   # 划不掉就不关，免得下次打开项目又给他开上
        remaining_specs = [p for p in target.glob('*.json') if p.name != spec_dst.name] if target.is_dir() else []
        used_scripts = set()
        for other in remaining_specs:
            try:   # one that leads out is not read (ValueError)
                other_spec = json.loads(fence(other.name).read_text(encoding='utf-8-sig'))
                other_run = other_spec.get('run') if isinstance(other_spec, dict) else None
                if isinstance(other_run, list) and len(other_run) > 1 and isinstance(other_run[1], str):
                    used_scripts.add(other_run[1])
            except (OSError, ValueError, TypeError, AttributeError, RecursionError):
                continue
        gone, removed = [script_name] * bool(script_name and script_name not in used_scripts) + ['_ff.py'] * (not remaining_specs) + [spec_dst.name], []
        kept = {file: fence(file).read_bytes() for file in gone if fence(file).is_file()}
        try:   # the spec last, then the approvals; a step that fails puts back what was deleted: the switch stays whole to try again
            for file in gone:
                fence(file).unlink(missing_ok=True)
                removed.append(file)
            _approve(top, {f'项目/{WORKSHOP_DIR}/{file}': None for file in removed})
        except BaseException:
            for file in reversed(removed):
                with contextlib.suppress(OSError, ValueError, KeyError):
                    _atomic_bytes(fence(file), kept[file])
                    del kept[file]
            with contextlib.suppress(OSError, ValueError):   # one that could not come back leaves the approvals
                kept.keys() & removed and _approve(top, {f'项目/{WORKSHOP_DIR}/{file}': None for file in kept.keys() & removed})
            raise
    return dict(name=name, enabled=bool(enabled), path=str(spec_dst))


def default_checks(project_dir):
    """Switch on DEFAULT_ON in a project the user has just made, as the user switching each on (toggle_template); one already there or no longer
    shipped is passed over. The names switched on."""
    home = _checks_dir(project_dir).parent
    marker, unfinished = (_fenced(home.parent, home.name, n) for n in ('默认交付检查.json', UNFINISHED))
    missing = lambda names: [n for n in names if (TEMPLATES_DIR / f'{n}.json').is_file() and not (_checks_dir(project_dir) / f'{n}.json').is_file()]   # noqa: E731
    if marker.exists():   # 开过的项目只补当初没开成的，用户关掉的不动
        left = events.load(unfinished, [])
        new = missing([n for n in DEFAULT_ON if n in left]) if isinstance(left, list) else []
    else:
        new = missing(DEFAULT_ON)
        events.save(unfinished, new)   # 先记下要开哪几条：开到一半断了，下次打开项目接着开
        events.save(marker, new)
    failed = None
    for name in new:
        try:
            toggle_template(project_dir, name, True)
        except TimeoutError:   # 别的程序占着这个项目的检查，后面的也一样要等：留到下次
            raise
        except (ValueError, OSError) as error:   # 这一条没开成，别的照开
            failed = failed or error
    if failed:
        raise failed
    unfinished.unlink(missing_ok=True)
    return new


def draft_check_scaffold(project_dir, title, natural_rule, replace=False):
    """Write a non-auto-active draft check spec and a fixed Python stub into .creator/checks/drafts/ for human/AI completion.
    A draft pair already there is never replaced unless replace=True (the user asked for it); a different title that gives the same name gets a fresh one.
    The user's words go in the JSON only, never into the program: no title can break or change its source."""
    _owner_only()
    title = ' '.join(str(title or '').split())
    natural_rule = ' '.join(str(natural_rule or '').split())
    if not title:
        raise ValueError('规则标题不能为空。')
    if not natural_rule:
        raise ValueError('自然语言规则说明不能为空。')
    slug = re.sub(r'[\\/:*?"<>|\s\x00-\x1f\x7f]+', '_', title).strip('._')[:60].rstrip('._')   # control characters too; the title whole goes in the JSON; a file name of 300 letters is one Windows cannot write
    if not slug or slug in ('.', '..'):
        raise ValueError(f'无法根据标题生成安全文件名：{title!r}')
    target = _checks_dir(project_dir)
    with _held(_fenced(target.parent.parent, target.parent.name, 'checks.lock')):
        return _draft(target, title, natural_rule, slug, replace)


def _draft(target, title, natural_rule, slug, replace):
    fence = lambda *rel: _fenced(target.parent.parent, target.parent.name, WORKSHOP_DIR, 'drafts', *rel)   # noqa: E731
    drafts, base = fence(), slug
    for n in range(2, 1000):
        there = [p for p in (fence(f'{slug}.json'), fence(f'{slug}.py')) if p.exists()]   # a link among them: ValueError before it is looked at
        mine = (events.peek(drafts / f'{slug}.json', {}) or {}).get('_title', title) == title if there else True
        if not there or mine:
            break
        slug = f'{base}_{n}'
    spec_path, script_path = fence(f'{slug}.json'), fence(f'{slug}.py')
    if (spec_path.exists() or script_path.exists()) and not replace:
        raise ValueError(f'草稿「{title}」已经有了（{spec_path.name}、{script_path.name}），没有覆盖，免得丢掉里面改过的内容。要重写就明确选择替换。')
    spec = {
        '_draft': True,
        '_title': title,
        '_note': '草稿不会自动生效；补完脚本并测试通过后，将本 JSON 与同名 .py 移到上一级 .creator/checks/ 目录，告诉用户；用户在项目的「交付检查」页同意以后才会运行。',
        'rule': natural_rule,
        'run': ['python', f'{slug}.py'],
        'files': ['*'],
        'tell': f'请按规则「{title}」修正后再提交：{natural_rule}',
        'limit_s': LIMIT_S,
    }
    stub = (
        '"""检查草稿：标题和规则写在同名 .json 的 _title、rule 里。\n'
        '状态：草稿（放在 .creator/checks/drafts/ 下不会自动运行；补完逻辑并验证后再移到 .creator/checks/，用户在交付检查页同意后才会运行）。\n'
        '"""\n'
        'import json\n'
        'import os\n'
        'import subprocess\n\n'
        "HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)   # 启动子进程时务必传 creationflags=HIDE\n\n\n"
        'def main():\n'
        "    with open(os.environ['CHECK_INPUT'], encoding='utf-8-sig') as handle:\n"
        '        given = json.load(handle)\n'
        "    out = os.environ['CHECK_OUTPUT']\n"
        "    files = given.get('files') or []\n"
        '    # TODO: 按同名 .json 里 rule 写的规则逐个检查 files，并把发现的问题写入 problems\n'
        "    problems = ['检查脚本仍为草稿，尚未实现具体检查逻辑']\n"
        "    evidence = [dict(label='待检查文件数', value=len(files))]\n"
        "    final = os.path.join(out, 'result.json')\n"
        "    temp = os.path.join(out, 'result.json.part')\n"
        "    with open(temp, 'w', encoding='utf-8') as handle:\n"
        '        json.dump(dict(passed=not problems, problems=problems, evidence=evidence), handle, ensure_ascii=False)\n'
        '    os.replace(temp, final)\n\n\n'
        "if __name__ == '__main__':\n"
        '    main()\n'
    )
    compile(stub, str(script_path), 'exec')
    _atomic_bytes(spec_path, (json.dumps(spec, ensure_ascii=False, indent=1) + '\n').encode('utf-8'))
    _atomic_bytes(script_path, stub.encode('utf-8'))
    return dict(title=title, slug=slug, spec_path=str(spec_path), script_path=str(script_path), active=False)
