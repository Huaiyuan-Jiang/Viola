"""What gen keeps inside the project: quotes, jobs, the user's no-ask limits, results and where they came from; and where service
descriptions are allowed to come from.

Everything is written under <work>/生成/, never through a link or junction that leads elsewhere. What the user approved is also kept
outside the project, in <user folder>/生成台账/: a project file someone edits can no longer change what goes out or what it costs.
Nothing here talks to a service.
"""
import contextlib
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import socket
import struct
import stat
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
NEEDED = dict(name=str, title=str, protocol=str, unit=str, kinds=list, detect=dict, how_to_get=str, charged=list, errors=list, source=str)
KINDS = ('image', 'video', 'audio', '3d')   # what a service can make, as `kinds` and `--kind` name it
LIVE = ('queued', 'sending', 'pending', 'unknown', 'handed', 'done')   # a job in one of these holds its content: no second paid submit
OWN = 'CREATOR_GEN_SERVICES'   # a folder of the user's own service descriptions, named in the user's environment
FRESH = 3600   # a price older than this may not go without asking
TAG = '（报价单 {}）'   # how a question to the user names its quote; the window finds it with TAG_FOUND, the user reads it as it is
TAG_FOUND = re.compile(r'（报价单 (Q[0-9a-f]{10})）')
SECRET_NAME = re.compile(r'KEY|TOKEN|SECRET|PASSWORD|PASSWD|AUTH|CREDENTIAL|COOKIE|_PASS$', re.I)   # _PASS: CREATOR_KIT_PASS, the seat's second key
SECRET_TEXT = [   # pattern-based, best effort: a token a command prints that is not in our environment can only be caught by its shape
    (re.compile(r'(?i)\b(bearer|basic)\s+[\w.~+/=-]{8,}'), r'\1 ***'),
    (re.compile(r'(?i)([?&#][\w.-]*(?:token|key|sig|signature|secret|auth|credential|policy|session|expires|code)[\w.-]*=)[^&#\s"\'<>]+'), r'\1***'),
    (re.compile(r'(?i)("?[\w-]*(?:api[_-]?key|token|secret|password|authorization)"?\s*[:=]\s*"?)[^"\s,;}]{6,}'), r'\1***'),
    (re.compile(r'(?i)(\w+://)[^/\s:@]+:[^/\s@]+@'), r'\1***@'),
    (re.compile(r'\b(?:sk-[\w-]{16,}|AIza[\w-]{30,}|hf_[A-Za-z0-9]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abprs]-[\w-]{10,}|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,})'), '***'),
]


QUOTE_ID = re.compile(r'^Q[0-9a-f]{10}$')
JOB_ID = re.compile(r'^J[0-9a-f]{10}(?:-[A-Za-z0-9_]+)?$')
SAFE_KEY = re.compile(r'^[A-Za-z0-9_-]{1,80}$')
LEDGER = '生成台账'   # in the user's own folder: trusted quotes, approved jobs, reference snapshots, the day's no-ask amounts
DAILY = '每日免问.json'
BUDGET_LOCK = '生成预算.lock'
HELD_ENV, KEY = 'CREATOR_SPEND_KEY', b''   # what the desk hands gen and its waiter alone (core/desk/priced.py spend_key): the key it marks the user's yes with, never on disk
MOVES = ('mac', 'revoked', 'charged')   # what is written into a trusted record after it was marked; that it went out is marked anew (consume)


class UnsafePath(Exception):
    """A folder gen would read or write leads somewhere else (a link, a junction, a name that climbs out); the text is for the AI."""


OUTSIDE = '项目里的 生成 文件夹（或它下面的某一层）是链接、目录联接，或者指到了项目外面，软件不往那里读写。请用户自己检查这个文件夹（你不要替用户改）。'


def linked(path):
    """Whether this path itself (not followed) is a symbolic link or a Windows reparse point such as a junction."""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)


def _part_ok(part):
    return isinstance(part, str) and part not in ('', '.', '..') and not re.search(r'[\\/:]', part) and not Path(part).is_absolute()


def fenced(work, *parts):
    """<work>/生成/<parts>, after checking every part is one plain name and every folder on the way that exists is neither a link nor
    outside the project. Built on `work` as given (callers compare it with paths they hold); checked on its real place."""
    if not all(_part_ok(p) for p in parts):
        raise UnsafePath(OUTSIDE)
    root = Path(work).resolve()
    top = root / '生成'
    here = top
    for part in (None,) + parts:
        here = here if part is None else here / part
        if not os.path.lexists(here):
            break
        if linked(here) or not here.resolve().is_relative_to(root):
            raise UnsafePath(OUTSIDE)
    if not top.joinpath(*parts).resolve().is_relative_to(top):
        raise UnsafePath(OUTSIDE)
    return Path(work, '生成', *parts)


def folder(work, *parts):
    return fenced(work, *parts)


def proj_hash(work):
    """The project's name in the user's folder (the same the host uses for its answers file)."""
    return hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24]


def user_path(*parts):
    """<user folder>/<parts>, checked like `fenced`: no link on the way from the user's folder down. None without a user folder."""
    base = user_folder()
    if base is None:
        return None
    if not all(_part_ok(p) for p in parts):
        raise UnsafePath(OUTSIDE)
    here = base
    for part in (None,) + parts:
        here = here if part is None else here / part
        if linked(here):
            raise UnsafePath('用户自己的文件夹里放生成台账的那一层是链接或目录联接，软件不往那里读写。请用户自己检查（你不要替用户改）。')
    return base.joinpath(*parts)


def ledger(work, *parts):
    """<user folder>/生成台账/<project>/<parts>: what the user approved for this project, out of reach of the project's files."""
    return user_path(LEDGER, proj_hash(work), *parts)


def hint(desc):
    """What to tell the AI about a service that is not set up: the user does it."""
    return f'要用户自己接上（你不要替用户安装或登录）：{desc["how_to_get"]}'


def scrub(text, also=()):
    """Text with secrets blanked: values of secret-looking environment variables, `also`, and anything shaped like a token."""
    text = str(text)
    for value in [v for k, v in os.environ.items() if SECRET_NAME.search(k) and not os.path.exists(v)] + list(also):   # a folder is not a secret
        if value and len(value) >= 8:
            text = text.replace(value, '***')
    for pattern, to in SECRET_TEXT:
        text = pattern.sub(to, text)
    return text


def safe_url(url):
    """A result address as it may be written down: no query, fragment or login part (they can carry access tokens)."""
    head = re.sub(r'^(\w+://)[^/@]*@', r'\1', str(url))
    return re.split(r'[?#]', head, maxsplit=1)[0]


def strings(value):
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


WORDS = 'words'   # a list of text
HTTP_BLOCK = ('http', dict(base=str, key_env=WORDS), dict(base_env=str, revision=str))
SHAPES = {   # per way of talking: the block it needs, the fields that must be there and the ones that may, each with its type
    'cli-json': ('cli', dict(submit=WORDS, status=WORDS, job_field=str, status_field=str, done=WORDS, failed=WORDS, result_fields=WORDS),
                 dict(models=WORDS, model=WORDS, cost=WORDS, ref_flag=str, cost_field=str, not_charged=WORDS, submit_timeout=(int, float))),
    'openai-images': HTTP_BLOCK, 'gemini': HTTP_BLOCK,
    'mcp': ('mcp', dict(models=str, submit=dict, key_arg=dict), dict(status=str, cancel=str)),
}


def fits(value, kind):
    return strings(value) if kind == WORDS else isinstance(value, kind) and not isinstance(value, bool)


def problems(desc):
    """What is wrong with one service description, in words a user can fix; empty when it is fine."""
    if not isinstance(desc, dict):
        return ['要是一个对象']
    out = [f'缺了 {k} 或类型不对' for k, kind in NEEDED.items() if not isinstance(desc.get(k), kind)]
    if out:
        return out
    protocol, detect = desc['protocol'], desc['detect']
    if not desc['kinds'] or not all(k in KINDS for k in desc['kinds']):
        out.append(f'kinds 要写这家出什么，从 {"、".join(KINDS)} 里选')
    if protocol not in SHAPES:
        return [f'protocol 只能是 {"、".join(sorted(SHAPES))}']
    out += [f'detect.{k} 要是文字列表' for k in ('command', 'env') if k in detect and not strings(detect[k])]
    if protocol == 'cli-json' and (not detect.get('command') or not isinstance(detect.get('path_has'), str)):
        out.append('cli-json 要在 detect 里写 command（命令名）和 path_has（命令真正指向的文件路径里必须有的一段，比如 npm 包名），只靠命令名会认错')
    name, need, may = SHAPES[protocol]
    block = desc.get(name)
    if not isinstance(block, dict):
        return out + [f'{protocol} 接法要写 {name}（对象）']
    out += [f'{name}.{k} 缺了或类型不对' for k, kind in need.items() if not fits(block.get(k), kind) or block.get(k) in ([], '')]
    out += [f'{name}.{k} 类型不对' for k, kind in may.items() if k in block and not fits(block[k], kind)]
    for key, needs in (('submit', '{params}'), ('status', '{job}')):   # the prompt and settings, the service's job number
        if protocol == 'cli-json' and strings(block.get(key)) and needs not in block[key]:
            out.append(f'cli.{key} 里要有 {needs}')
    known = {'{params}', '{refs}', '{model}', '{job}'}
    out += [f'cli.{k} 里有不认识的占位：{part}' for k, v in block.items() if protocol == 'cli-json' and strings(v)
            for part in v if '{' in part and part not in known]
    if protocol == 'mcp' and isinstance(block.get('submit'), dict) and not all(isinstance(block['submit'].get(k), str) for k in desc['kinds']):
        out.append('mcp.submit 要给 kinds 里的每一种写上提交用的工具名')
    for row in desc['errors']:
        try:
            re.compile(row['match'])
            assert isinstance(row['say'], str)
        except (KeyError, TypeError, AssertionError, re.error):
            out.append(f'errors 里这一条写错了：{str(row)[:60]}')
            continue
        if row.get('safe') and not isinstance(row.get('basis'), str):
            out.append(f'errors 里标了 safe（没扣钱）的这一条要在 basis 里写凭什么：{row["match"][:40]}')
    return out


def services(work=None):
    """({name: description}, [notes]) from gen's own providers/, then the folder the user names in CREATOR_GEN_SERVICES (which
    may add or replace a service). A project's 生成/服务/ is never loaded: a folder someone sent you must not decide which commands
    run on your machine or where your keys go."""
    good, bad = {}, []
    own = Path(os.environ.get(OWN) or '.')
    places = [HERE / 'providers'] + ([own] if own.is_absolute() else [])   # a relative folder would resolve inside the project
    if os.environ.get(OWN) and not own.is_absolute():
        bad.append(f'环境变量 {OWN} 写的是相对路径，没有读。要用户自己把它改成文件夹的完整路径（你不要替用户改）。')
    for path in [p for place in places for p in sorted(place.glob('*.json'))]:
        try:
            desc = json.loads(path.read_text(encoding='utf-8-sig'))
            wrong = problems(desc)
        except (OSError, ValueError) as error:
            wrong = [f'读不出来（{type(error).__name__}）']
        if wrong:
            bad.append(f'这份服务描述有错，没有载入：{path.name}：{"；".join(wrong)}')
        else:
            good[desc['name']] = desc
    try:
        mine = folder(work, '服务') if work else None
    except UnsafePath:
        mine = None
        bad.append('项目里的 生成/服务/ 是链接或指到项目外面，没有去看。' + OUTSIDE)
    if mine is not None and any(mine.glob('*.json')):
        bad.append(f'项目里的 生成/服务/ 下的描述不载入（别人给的项目不能决定跑哪些命令、密钥发到哪）。要加自己的服务，'
                   f'要用户自己把描述放进一个文件夹、把环境变量 {OWN} 设成这个文件夹的完整路径（你不要替用户建文件夹或设这个变量）。')
    if fake_only():   # a test or self-check run: only services written as test doubles, never a real backend
        good = {k: v for k, v in good.items() if v.get('test_double') is True}
    return good, bad


def fake_only():
    """A run that must not reach any real generation service (set by the headless controller in its fake mode)."""
    return os.environ.get('CREATOR_GEN_FAKE') == '1'


def file_hash(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def fingerprint(service, model, prompt, params, refs, kind='image'):
    """One content, one value: the same service, model, kind, prompt, settings and reference files always give the same fingerprint."""
    body = dict(service=service, model=model, prompt=' '.join(prompt.split()), params={k: str(v) for k, v in sorted(params.items())},
                refs=[r['sha256'] for r in refs])
    if kind != 'image':
        body['kind'] = kind
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def payload_hash(row):
    """Everything that decides what is sent and what it costs, exactly as it is (the prompt not even re-spaced): a quote or a job."""
    price = row.get('price') or {}
    body = dict(quote=row['quote'] if 'quote' in row else row.get('id'), service=row.get('service'), model=row.get('model'),
                kind=row.get('kind', 'image'), prompt=row.get('prompt'), params=sorted([str(k), str(v)] for k, v in (row.get('params') or {}).items()),
                refs=[r.get('sha256') for r in row.get('refs') or []],
                price=dict(amount=price.get('amount'), unit=price.get('unit'), complete=price.get('complete')))
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


SAME = ('service', 'model', 'kind', 'prompt', 'params', 'fingerprint', 'price')


def recheck(row):
    """'' when a quote or job still agrees with itself: its fingerprint recomputed from its own fields, a price that leaves out the
    references never called complete; else what is wrong."""
    try:
        refs = [dict(sha256=r['sha256']) for r in row['refs']]
        fp = fingerprint(row['service'], row['model'], row['prompt'], row['params'], refs, row.get('kind', 'image'))
        price = row['price']
    except (KeyError, TypeError, AttributeError):
        return '记录缺了字段'
    if fp != row.get('fingerprint'):
        return '内容和它记下的指纹对不上'
    if price.get('complete') and (refs or price.get('amount') is None):
        return '价钱标成了算全的，但带着参考图或没有数字'
    return ''


def differs(row, trusted, keys=SAME):
    """The fields where a project record and the trusted copy kept outside the project disagree."""
    out = [k for k in keys if row.get(k) != trusted.get(k)]
    if [r.get('sha256') for r in row.get('refs') or []] != [r.get('sha256') for r in trusted.get('refs') or []]:
        out.append('refs')
    return out


def _win_handle(path, access, share, flags, folder):
    """(handle, kernel32) on `path` itself on Windows (a link or junction is opened as itself, never followed), once it is known to be
    a plain folder (folder=True) or file whose real place is where `path` resolves to; UnsafePath otherwise, OSError when it cannot be opened."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
    k.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.CreateFileW(str(path), access, share, None, 3, flags, None)   # OPEN_EXISTING
    if not h or h == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info, real = (wintypes.DWORD * 13)(), ctypes.create_unicode_buffer(32768)   # BY_HANDLE_FILE_INFORMATION starts with the attributes
        if not k.GetFileInformationByHandle(h, info) or not k.GetFinalPathNameByHandleW(h, real, 32768, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        where = re.sub(r'^\\\\\?\\(UNC\\)?', lambda m: '\\\\' if m.group(1) else '', real.value)
        if info[0] & 0x400 or bool(info[0] & 0x10) != folder or os.path.normcase(where) != os.path.normcase(str(Path(path).resolve())):
            raise UnsafePath(OUTSIDE)
        return h, k
    except BaseException:
        k.CloseHandle(h)
        raise


@contextlib.contextmanager
def pin_dir(parent):
    """`parent` (made when missing) held open as itself while files are made and moved in it. On Windows nobody can rename, delete
    or swap it (or a folder above it) for a link until the block ends, while files inside are still made, replaced and removed as
    usual; elsewhere its descriptor is held. UnsafePath when it is a link or not where it resolves to."""
    parent = Path(parent)
    parent.mkdir(parents=True, exist_ok=True)
    if linked(parent):
        raise UnsafePath(OUTSIDE)
    if os.name != 'nt':
        fd = os.open(parent, os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0) | getattr(os, 'O_NOFOLLOW', 0))
        try:
            yield parent
        finally:
            os.close(fd)
        return
    h, k = _win_handle(parent, 0x1, 0x1 | 0x2, 0x02000000 | 0x00200000, True)   # list it; others may read and write in it, not delete it
    try:
        yield parent
    finally:
        k.CloseHandle(h)


def fresh_temp(path):
    """(name, open file) of a new temporary file beside `path`: a random name, created here and now with O_EXCL, so a file or link
    someone put there beforehand is never written through. UnsafePath when the folder is a link."""
    path = Path(path)
    if linked(path.parent):
        raise UnsafePath(OUTSIDE)
    temp = path.with_name(f'{path.name}.{secrets.token_hex(6)}.part')
    fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0), 0o600)
    return temp, os.fdopen(fd, 'wb')


def put_in_place(temp, path):
    """Move a finished temporary file over `path`, the folder checked again first; the temporary file goes when it cannot."""
    try:
        if linked(Path(path).parent) or linked(path):
            raise UnsafePath(OUTSIDE)
        for pause in (0.05, 0.2, 0):   # Windows refuses the swap for a moment while someone is reading the file
            try:
                return Path(temp).replace(path)
            except PermissionError:
                if not pause:
                    raise
                time.sleep(pause)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def save(path, data):
    path = Path(path)
    if linked(path) or linked(path.parent):
        raise UnsafePath(OUTSIDE)
    with pin_dir(path.parent):   # made and put in place in the folder that was checked, never in one swapped in meanwhile
        temp, f = fresh_temp(path)
        with f:
            f.write(json.dumps(data, ensure_ascii=False, indent=1).encode('utf-8'))
        return put_in_place(temp, path)


def load(path):
    if linked(path):   # a record that is a link reads someone else's file
        return None
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


class Busy(Exception):
    """Someone else holds the lock."""


@contextlib.contextmanager
def locked(work, name, wait=30.0):
    """A lock on 生成/.gen/<name> held by the operating system, so a process that dies lets go of it. wait=0: Busy at once."""
    with _os_lock(folder(work, '.gen', name), name, wait):
        yield


@contextlib.contextmanager
def locked_user(name, wait=30.0):
    """The same lock on <user folder>/<name>, shared by every project. Whoever also needs a project's submit.lock takes this one first.
    Without a user folder there is nothing it guards (no budget, no approval) and it holds nothing."""
    path = user_path(name)
    if path is None:
        yield
        return
    with _os_lock(path, name, wait):
        yield


@contextlib.contextmanager
def locked_answers(work, wait=30.0):
    """The lock the host holds while it writes down one of the user's answers in this project (<user folder>/答复/<project>.lock):
    what is read holding it is everything the user said so far, and nothing new lands until it is let go. Take it after BUDGET_LOCK."""
    path = user_path('答复', f'{proj_hash(work)}.lock')
    if path is None:
        yield
        return
    with _os_lock(path, 'answers.lock', wait):
        yield


@contextlib.contextmanager
def _os_lock(path, name, wait):
    if linked(path) or linked(path.parent):
        raise UnsafePath(OUTSIDE)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a+b') as f:
        end = time.time() + wait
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
                if time.time() >= end:
                    raise Busy(name)
                time.sleep(0.05)
        try:
            yield
        finally:
            if os.name == 'nt':
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


def jobs(work):
    found = [(p.stem, load(p)) for p in sorted(folder(work, '.gen', 'jobs').glob('J*.json')) if JOB_ID.fullmatch(p.stem)]
    return [j for stem, j in found if j and j.get('id') == stem]


def trusted_quote(work, qid):
    path = ledger(work, 'quotes', f'{qid}.json') if QUOTE_ID.fullmatch(str(qid)) else None
    return load(path) if path else None


def trusted_job(work, jid):
    path = ledger(work, 'jobs', f'{jid}.json') if JOB_ID.fullmatch(str(jid)) else None
    found = load(path) if path else None
    return found if found and found.get('id') == jid else None


def trusted_jobs(work):
    place = ledger(work, 'jobs')
    if place is None or not place.is_dir():
        return []
    return [j for j in (load(p) for p in sorted(place.glob('J*.json')) if JOB_ID.fullmatch(p.stem)) if j]


def all_trusted_jobs():
    """[(project, job)]: the trusted jobs of every project in the user's folder, each folder and file reached without a link on the way."""
    base = user_path(LEDGER)
    if base is None or not base.is_dir():
        return []
    out = []
    for proj in sorted(base.iterdir()):
        place = proj / 'jobs'
        if not re.fullmatch(r'[0-9a-f]{24}', proj.name) or linked(proj) or linked(place) or not place.is_dir():
            continue
        for p in sorted(place.glob('J*.json')):
            j = load(p) if JOB_ID.fullmatch(p.stem) else None   # load never reads a link
            if j and j.get('id') == p.stem:
                out.append((proj.name, j))
    return out


def used_answers(work, but=None):
    """The answers that already sent a job, from the project's jobs and from the trusted ones (job `but` left out)."""
    return {(j.get('approval') or {}).get('answer') for j in jobs(work) + trusted_jobs(work) if j.get('id') != but} - {None}


def save_trusted(work, kind, row):
    """A trusted quote or job, written into the user's folder (only gen writes there; the model is told never to)."""
    path = ledger(work, kind, f'{row["id"]}.json')
    if path is None:
        raise UnsafePath('没有用户自己的文件夹（CREATOR_USER_DIR），软件记不下用户的同意，不登记。')
    old = load(path) if kind == 'jobs' else None
    if old and old.get('id') == row.get('id'):   # gone out once, or taken back: that stays so, whatever is written later
        row = dict(row, **{k: True for k in ('consumed', 'revoked') if old.get(k)})
    save(path, row)


def daily():
    """{date: {'<project>:<job>': {service, amount, charged}}}: what each project's jobs took from the day's no-ask amounts."""
    path = user_path(LEDGER, DAILY)
    return (load(path) or {}) if path else {}


# The waiter runs on its own without a desk or its callbacks. Same wire format as core/desk/priced.py and shell/spend.cjs.
def take(key, mark, was=0, now=1):
    """Ask the holder of this key to advance one answer, or just check it (now == was). Only a signed yes lets anything out."""
    port, sep, secret = key.partition(':')
    if not sep:   # a desk on its own, with no parent sharing its key across processes
        return True
    body = secrets.token_bytes(16) + hashlib.sha256(mark.encode()).digest() + struct.pack('>QQ', was, now)
    sign = lambda kind: hmac.digest(secret.encode(), kind + body, 'sha256')
    with socket.create_connection(('127.0.0.1', int(port)), timeout=2) as link:
        link.sendall(body + sign(b'take'))
        with link.makefile('rb') as reader:
            reply = reader.read(32)
    if hmac.compare_digest(reply, sign(b'used')):
        return False
    if not hmac.compare_digest(reply, sign(b'ok')):
        raise OSError('没有收到用掉记录的回执')
    return True


def hold(given):
    """Take the desk's key. None given: no yes counts and no job goes, for nobody's word on them can be told from a member's."""
    global KEY
    KEY = str(given or '').encode('utf-8')


def marked(work, row):
    """A record with the desk's mark on it (core/events.py marked does it to the answers). The user's folder is where a member's command can write
    too, so what lies there is taken for the software's only with the mark; the key goes with the software, so a yes, or a job not
    sent, from before it was last opened counts no more: it is asked again, nothing is sent and nothing is lost."""
    said = json.dumps(['creator-kept-1', proj_hash(work), {k: v for k, v in row.items() if k not in MOVES}], sort_keys=True)
    return dict(row, mac=hmac.new(KEY, said.encode('utf-8'), hashlib.sha256).hexdigest())


def ours(work, row):
    return bool(KEY) and hmac.compare_digest(str(row.get('mac')).encode('utf-8'), marked(work, row)['mac'].encode('utf-8'))


def _num(x):
    """Whether x is a real amount (a finite number, not negative); anything else is counted as the whole day."""
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0


def mark_daily(work, job, charged=None):
    """Write down (or release, charged='no') this job's amount in today's shared book. Call it holding locked_user(BUDGET_LOCK)."""
    path = user_path(LEDGER, DAILY)
    if path is None:
        return
    book, key = daily(), f'{proj_hash(work)}:{job["id"]}'
    day = next((d for d, rows in book.items() if isinstance(rows, dict) and key in rows), str(job.get('approved_at', ''))[:10] or time.strftime('%Y-%m-%d'))
    week = time.strftime('%Y-%m-%d', time.localtime(time.time() - 7 * 86400))
    book = {d: rows for d, rows in book.items() if isinstance(rows, dict) and d >= week}
    row, amount = book.setdefault(day, {}).get(key), (job.get('price') or {}).get('amount')
    if not isinstance(row, dict) or row.get('service') != job['service']:   # missing or broken: written whole again
        row = dict(service=job['service'], amount=amount, charged=None)
    elif charged is None:   # an old row (a smaller amount, a stale release) never holds less than this job may take
        old = row.get('amount')
        row.update(amount=max(old, amount) if _num(old) and _num(amount) else None, charged=None)
    if charged is not None:
        row['charged'] = charged
    book[day][key] = row
    save(path, book)


def release(work, job):
    """A job that ended without anything being charged gives its amount back to the day, in the shared book and the trusted record."""
    try:
        with locked_user(BUDGET_LOCK):
            mark_daily(work, job, 'no')
            trusted = trusted_job(work, job.get('id'))
            if trusted:
                save_trusted(work, 'jobs', dict(trusted, charged='no'))
    except (Busy, UnsafePath, OSError):
        pass   # the amount stays counted: the safe side


def unsure(job):
    """Whether a job may have been charged without anyone knowing: unknown, or failed without a basis that nothing was charged."""
    return job.get('state') in ('unknown', 'sending') or (job.get('state') == 'failed' and job.get('charged') != 'no')


def holding(work, fp):
    """The jobs that already hold this content (a paid submit that went out, or may have). The trusted records in the user's folder
    count too: a job file lost from the project, or an old backup put back, does not free content registered or sent before."""
    mine = jobs(work)
    out = [j for j in mine if j.get('fingerprint') == fp and (j.get('state') in LIVE or unsure(j))]
    seen = {j.get('id') for j in out}   # a project record of the same job that no longer holds (an old backup, say) hides nothing
    for tj in trusted_jobs(work):
        if tj.get('fingerprint') == fp and tj.get('id') not in seen and not (tj.get('revoked') and not tj.get('consumed')) and tj.get('charged') != 'no':
            out.append(dict(tj, state='unknown', heard='', title=tj.get('service'), unit=(tj.get('price') or {}).get('unit', ''), protocol='',
                            why='项目里这一单的任务文件不见了（也可能是从旧备份恢复的），用户文件夹里记着它登记过' + ('、提交过' if tj.get('consumed') else '')))
    return out


BUDGET = '生成预算.json'   # in the user's own folder, outside every project: the no-ask limits only the user writes
YES = re.compile(r'可以|行|好|同意|确认|没问题|出吧|做吧|就这样|再出|再来|再试|继续|提交|交吧|发吧|出一|ok\b|okay|yes\b|sure|go\b|嗯', re.I)
NO = re.compile(r'不|别|没同意|否|取消|算了|等等|等一|等下|稍等|先停|再说|晚点|晚些|回头|改天|明天|以后再|想想|考虑|吗|[?？]|贵|'
                r'no\b|not\b|nope|don\'?t|stop|cancel|wait|later|hold', re.I)   # putting it off or asking back is not a yes: asking again costs nothing


def user_folder():
    """The user's own folder for this software, as the core names it in CREATOR_USER_DIR (the desk always sets it); None when not
    named: then nothing is approved and there is no no-ask budget."""
    given = os.environ.get('CREATOR_USER_DIR', '').strip()
    return Path(given) if given and Path(given).is_absolute() else None


def answers(work, whoever=False):
    """What the user answered to the questions put to the user in this project, as the host recorded it in the user's folder (never a
    file in the project, never words a model passes on): [{id, q, asked, said, t}]. A yes without the desk's mark is left out (`whoever`: kept, to tell what is there, never to act on); a no counts whoever wrote it."""
    if user_folder() is None:
        return []
    path = user_folder() / '答复' / (hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24] + '.jsonl')
    rows = []
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').split('\n')[:-1]   # a last line still being written is left for next time
    except OSError:
        return []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get('id'), int) and isinstance(r.get('asked'), str) and isinstance(r.get('said'), str) and isinstance(r.get('t'), (int, float))]
    return [r for r in rows if whoever or not yes(r['said']) or ours(work, r)]


def asked_about(row, q):
    """Does this question name this quote, however it is worded: enough for a no. A yes takes the software's own words (approval)."""
    return TAG.format(q['id']) in row['asked']


PIECE = re.compile(   # one stretch between punctuation that is nothing but agreeing: 「好的」「我同意」「可以扣积分」「那就出吧」「再出一张」「go」; 「行就出」「确认了再出」 are conditions
    r'(?:[那就我也都]{0,3}(?:(?:可以|行|好|同意|确认|确定|没问题|就这样|嗯)(?:的|吧|啊|呀|啦|哦)?)+)?'
    r'(?:(?:同意|确认)(?:了|这一?[次单笔])|(?:那就|^就)?(?:还是|直接|现在|马上|开始|继续|帮我|给我|[你快去])*'
    r'(?:试试|试一下|(?:出图?|做|来|交|发|生成|提交|继续|开始|扣)(?:这一?[次单笔]的?)?(?:积分|费)?)(?:吧|啊|呀|啦)?)?'
    r'|(?:(?:一模一样|还是|继续|直接|[那就])*再(?:(?:出|做|来|试|交|发|生成|提交)一[次版遍张条个份段首下]|[出来试]|试试)|可以再[出做来试发]一[次版遍张条个份段首])(?:吧|啊|呀|啦)?'
    r'|是的?|对的?|ok(?:ay)?|yes|yeah|yep|sure|go|ahead|please|do|it|proceed|confirmed|agreed?|fine|good|great|i', re.I)


CHECK = re.compile(r'好好(?!好*(?:$|[，,。.！!~～、；;👍👌]))|(?:确认|确定)(?:的|了|吧)?(?:好|行|可以|没问题)|(?:好|行|可以)的?(?:确认|确定)|(?:确认|确定|了).*再|(?:同意|没问题).*再(?!.{1,2}一)')   # 「好好确认」「确认好，再出一张」 ask for a check first


def yes(said):
    """Only an answer that agrees from end to end. One word left over (「没有同意」「拒绝」「出两张」「换竖屏」) may be a refusal or a condition: ask again."""
    said = ' '.join(str(said).split())
    if NO.search(said) or not YES.search(said) or CHECK.search(said.replace(' ', '')):
        return False
    said = re.sub(r'^就按「(.*)」来。?$', r'\1', re.sub(r'（报价单 Q[0-9a-f]{10}）', ' ', said).strip())   # a choice clicked, the quote number the window adds
    return len(said) <= 40 and all(PIECE.fullmatch(p) for p in re.split(r'[\s，,。.！!~～、；;👍👌]+', said))


def approval(work, q, after=0, used=(), words=(), whoever=False):
    """The user's own yes to this quote, as the host recorded it: an answer to the question about it in the software's own `words` (service, model,
    price, settings: main.question), after the quote was made (and after `after`), not already used by another job (each yes sends one job).
    A card clicked twice is one yes, its first: that click may have said it did not go through when it had, and sent a job. None when there is none."""
    said = [r for r in answers(work, whoever) if asked_about(r, q)]
    past = lambda r: r['t'] <= after or r['id'] in used   # noqa: E731
    same = lambda a, b: a.get('q') is not None and a.get('q') == b.get('q') and a['asked'] == b['asked'] and yes(a['said']) and yes(b['said'])   # noqa: E731
    rows = [r for r in said if r['t'] >= q.get('at', 0) and not past(r) and not any(past(a) and same(a, r) for a in said)]
    last = rows[-1] if rows else None   # the user's latest word on it decides: a later no takes back an earlier yes
    if not last or not yes(last['said']):
        return None
    last = next((r for r in reversed(rows) if r['asked'] in words), None)
    if not last or not yes(last['said']):
        return None
    no = max((i for i, r in enumerate(said) if not yes(r['said'])), default=-1)   # a yes from before a no stays taken back
    last = next((r for r in said[no + 1:] if same(r, last)), last)
    return dict(last, digest=hashlib.sha256(f'{last["id"]}|{q["fingerprint"]}|{last["said"]}'.encode('utf-8')).hexdigest())


def reworded(work, q, after, words):
    """Did the user say yes to a question about this quote that is not in the software's words (a member's, or an older version's)?"""
    return any(r['t'] >= q.get('at', 0) and r['t'] > after and asked_about(r, q) and yes(r['said']) and r['asked'] not in words for r in answers(work))


def refused(work, q, rows=None):
    """Whether the user said anything but yes to this quote since it was made (q['at']), as the host recorded it."""
    return any(r['t'] >= q.get('at', 0) and asked_about(r, q) and not yes(r['said']) for r in (answers(work) if rows is None else rows))


def limits(work=None):
    """The user's no-ask limits, <user folder>/生成预算.json: {service: {"每次": amount, "每天": amount}} in that service's own unit.
    A 生成/预算.json inside a project is not read: a file a model can write must not let it spend."""
    data = load(user_folder() / BUDGET) if user_folder() else None
    return data if isinstance(data, dict) else {}


def spent_today(work, service, skip=None):
    """Today's approved amounts for this service in every project (`skip`: one job of this project left out): the shared book in the
    user's folder, the trusted jobs of every project and this project's own jobs, each job counted once at the most any of them says
    (so a row lost, broken, low or put back from an old copy hides nothing). A failed job counts too unless it is known that nothing was
    charged; an unknown price counts as the whole day (so nothing more goes without asking)."""
    today, mine, by_key = time.strftime('%Y-%m-%d'), proj_hash(work), {}
    left_out = f'{mine}:{skip}'

    def take(key, amount):   # each job once, at the most any record of it says (a low, zero or stale row never hides what it took)
        if key != left_out:
            by_key[key] = max(by_key.get(key, 0), float(amount) if _num(amount) else float('inf'))
    day = daily().get(today)
    for key, row in (day.items() if isinstance(day, dict) else ()):
        if isinstance(row, dict) and isinstance(row.get('service'), str) and row['service'] == service and row.get('charged') != 'no':
            take(key, row.get('amount'))
    released = set()
    for proj, j in all_trusted_jobs():   # a trusted job the book missed, or holds broken, still holds its amount, whichever project it is in
        key = f'{proj}:{j.get("id")}'
        if j.get('service') != service or not str(j.get('approved_at', '')).startswith(today):
            continue
        if not (j.get('revoked') and not j.get('consumed')) and j.get('charged') != 'no':
            take(key, (j.get('price') or {}).get('amount'))
        else:
            released.add(key)
    for j in jobs(work):   # this project's own jobs, unless the trusted copy says nothing was taken
        key = f'{mine}:{j.get("id")}'
        if key in released or j.get('service') != service or not str(j.get('approved_at', '')).startswith(today):
            continue
        if not (j.get('state') == 'failed' and j.get('charged') == 'no'):
            take(key, (j.get('price') or {}).get('amount'))
    return sum(by_key.values())


def within(work, q, skip=None):
    """Whether a quote may go without asking: never a video; a fresh price that covers everything, under both limits the user wrote."""
    rule = limits(work).get(q['service'])
    rule = rule if isinstance(rule, dict) else {}
    each, day, price = rule.get('每次'), rule.get('每天'), q['price']
    if q.get('kind') == 'video' or not _num(price.get('amount')) or not price.get('complete') or time.time() - q.get('at', 0) > FRESH:
        return False
    if not _num(each) or not _num(day):
        return False
    return price['amount'] <= each and spent_today(work, q['service'], skip) + price['amount'] <= day


TRUSTED = ('quote', 'service', 'model', 'kind', 'price', 'fingerprint', 'payload_hash', 'approval')
NOT_FOUND = '找不到用户在窗口里同意这一单的答复记录，软件不提交。'
OTHER_WORDS = ('用户答应的那句问话不是软件照这一单写的，或者那句答应、这一单的登记不是软件这次打开以后记下的（软件更新、关掉重开以前的也算在内），不算数，这一单作废，软件不提交。'
               '要出就重新报价、再问用户一次。')
STALE = '这一单的登记不是软件这次打开以后记下的（可能中间关掉重开过，也可能被改过），软件不提交、没花钱。重新报价再 submit 就行。'


def cleared(work, job):
    """Checked again right before a job is sent, from the host's records and the trusted copy in the user's folder alone (never from
    the job file): '' when it may go, else why not. For a no-ask job, call it holding locked_user(BUDGET_LOCK)."""
    how = job.get('approval') or {}
    if how.get('by') == '用户' and how.get('answer') in used_answers(work, but=job.get('id')):
        return '用户的这次同意已经用在另一单上了，一次同意只提交一单。'
    trusted = trusted_job(work, job.get('id'))
    if not trusted:
        return '找不到这一单登记时记在用户文件夹里的同意记录，软件不提交。'
    if recheck(job) or payload_hash(job) != trusted.get('payload_hash') or differs(job, trusted, TRUSTED):
        return '这一单登记以后被改过（和登记时记在用户文件夹里的对不上），软件不提交。'
    if trusted.get('revoked'):
        return '用户后来对这张报价单说了不，这一单已经作废，软件不提交。'
    if trusted.get('consumed'):
        return '这一单已经提交过一次，软件不会再提交。'
    why = answers_ok(work, job, trusted)
    if why or how.get('by') != '免问范围':
        return why
    if not within(work, trusted, skip=job['id']):
        return '免问范围现在不够了（或用户改了预算、报价过了一小时），这一单要重新问用户。'
    key, amount = f'{proj_hash(work)}:{job["id"]}', (trusted.get('price') or {}).get('amount')
    rows = [day[key] for day in daily().values() if isinstance(day, dict) and isinstance(day.get(key), dict)]
    if not any(r.get('service') == trusted['service'] and r.get('charged') != 'no' and not (_num(r.get('amount')) and not (_num(amount) and r['amount'] >= amount)) for r in rows):
        mark_daily(work, trusted)   # the day's book lost it (or holds it broken, low or released): written again before it may go
    return ''


def answers_ok(work, job, trusted=None):
    """Whether this project's answers, read again now, still let the job go: '' or why not. Quick (no other project looked at, the day's
    book not touched), so drive reads it holding locked_answers right before it takes the right to send and once more right after."""
    how, trusted = job.get('approval') or {}, trusted or trusted_job(work, job.get('id'))
    if not trusted:
        return '找不到这一单登记时记在用户文件夹里的同意记录，软件不提交。'
    if not ours(work, trusted):   # written or changed by another hand than the desk's, or registered before the software was last opened
        return STALE if how.get('by') == '免问范围' else OTHER_WORDS
    rows, quote = answers(work), dict(trusted, id=trusted['quote'])
    if how.get('by') == '免问范围':   # no question was needed, but a no the user said to this quote all the same takes it back
        if refused(work, quote, rows):
            save_trusted(work, 'jobs', dict(trusted, revoked=True))
            return '用户对这张报价单说了不（或撤回了），这一单已经作废，软件不提交。'
        return ''
    if how.get('by') != '用户':
        return NOT_FOUND
    at = next((i for i, r in enumerate(rows) if r['id'] == how.get('answer')), None)
    row = rows[at] if at is not None else None
    if not row or not asked_about(row, quote) or not yes(row['said']) or hashlib.sha256(f'{row["id"]}|{trusted["fingerprint"]}|{row["said"]}'.encode('utf-8')).hexdigest() != how.get('digest'):
        return NOT_FOUND
    if how.get('asked') != row['asked']:   # registered on a question worded by a member, by a version that took those
        return OTHER_WORDS
    later = [r for i, r in enumerate(rows) if i != at and asked_about(r, quote) and (r['id'] > row['id'] or (i > at and r['t'] >= row['t']))]
    if any(not yes(r['said']) for r in later):   # the user's latest word on the quote decides: a later no takes the yes back
        save_trusted(work, 'jobs', dict(trusted, revoked=True))
        return '用户同意以后又对这张报价单说了不（或撤回了），这一单已经作废，软件不提交。'
    return ''


class Changed(Exception):
    """A reference file is no longer what the user approved."""


class UnsafePicture(Changed):
    """用户同意的是原来那张图。不能把有新遮挡的旧图发出去，也不能擅自换一份。"""


def check_picture(work, ref):
    from . import masked
    root = Path(work).resolve()
    if not (root / masked.HOME).exists():
        return
    name = ref.get('name') or Path(ref.get('path', '')).name
    try:
        # 按报价时的内容找，登记后改名、移出项目或换了原文件也不能绕过检查。
        sha = ref['sha256']
        if not masked._note(root, name, sha):
            return
        path = Path(ref['path']).resolve()
        if root not in path.parents or file_hash(path) != sha:
            raise ValueError('原图不在原处或内容有变')
        picked, _, _ = masked.safe(root, path, 0, .001, '核对参考图')
        if root / picked != path:
            raise ValueError('需要改用遮好的画面')
    except masked.BROKEN as exc:
        reason = str(exc) if type(exc) is ValueError else '原图或来历读不出'
        raise UnsafePicture(f'参考图「{name}」的遮挡未核实，未提交。{reason}。请用遮好的画面重新截图、报价。') from exc


def snapshot(work, jid, n, ref):
    """Copy one reference file, as it is now, into <user folder>/生成台账/<project>/refs/<job>/, hashing what is written; Changed
    (and nothing kept) when those bytes are not the ones the quote saw. What is sent later is this copy, never the file again."""
    name = re.sub(r'[^\w.-]+', '_', Path(ref['path']).name)[:80].strip('._') or 'ref'
    check_picture(work, ref)
    path = ledger(work, 'refs', jid, f'{n}_{name}')
    if path is None:
        raise UnsafePath('没有用户自己的文件夹（CREATOR_USER_DIR），软件存不下参考图，不登记。')
    path.parent.mkdir(parents=True, exist_ok=True)
    ledger(work, 'refs', jid, path.name)   # checked again now that the folders exist
    with pin_dir(path.parent):
        temp, sink = fresh_temp(path)
        h = hashlib.sha256()
        try:
            with open(ref['path'], 'rb') as source, sink:
                for block in iter(lambda: source.read(1 << 20), b''):
                    h.update(block)
                    sink.write(block)
            if h.hexdigest() != ref['sha256']:
                raise Changed(ref['path'])
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
        if os.path.lexists(path) and not linked(path):   # left by a registration cut short: read-only, so made writable to be replaced
            os.chmod(path, 0o644)
        put_in_place(temp, path)
        try:
            os.chmod(path, 0o444)   # read-only: nothing changes the approved copy by accident (the hash is checked again anyway)
        except OSError:
            pass
    return dict(path=ref['path'], name=Path(ref['path']).name, sha256=ref['sha256'], snap=str(path))


def trusted_snap_path(work, ref):
    """The snapshot a reference names, once it is known to lie in this project's refs folder in the user's folder, reached from the
    user's folder down without a link or junction on the way; Changed otherwise."""
    base, refs, given = user_folder(), ledger(work, 'refs'), ref.get('snap')
    if base is None or refs is None or not isinstance(given, str) or not given:
        raise Changed(ref.get('name') or '')
    snap = Path(given)
    try:
        rel = snap.relative_to(base)
    except ValueError:
        raise Changed(ref.get('name') or '') from None
    here = base
    for part in rel.parts:
        here = here / part
        if part in ('', '.', '..') or linked(here):
            raise Changed(ref.get('name') or '')
    if not snap.resolve().is_relative_to(refs.resolve()) or not snap.is_file():
        raise Changed(ref.get('name') or '')
    return snap


@contextlib.contextmanager
def pin_snapshot(work, ref):
    """The approved snapshot of one reference, held open from the check of its bytes until the block ends, so a command that reads it
    meanwhile reads what was checked: on Windows nobody may write, delete, replace or rename it or a folder above it (reading stays
    allowed). Changed when it is not the approved bytes or not where it should be; OSError when it cannot be opened."""
    snap, name = trusted_snap_path(work, ref), ref.get('name') or ''
    if os.name == 'nt':
        import msvcrt
        try:
            h, k = _win_handle(snap, 0x80000000, 0x1, 0x00200000, False)   # read it; others may only read it
        except UnsafePath:
            raise Changed(name) from None
        try:
            fd = msvcrt.open_osfhandle(h, os.O_RDONLY)
        except BaseException:
            k.CloseHandle(h)
            raise
    else:
        fd = os.open(snap, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    try:
        digest = hashlib.sha256()
        for block in iter(lambda: os.read(fd, 1 << 20), b''):
            digest.update(block)
        if not stat.S_ISREG(os.fstat(fd).st_mode) or digest.hexdigest() != ref.get('sha256'):
            raise Changed(name)
        check_picture(work, ref)
        yield snap
    finally:
        os.close(fd)


def snapshot_bytes(work, ref):
    """The approved bytes of one reference, read once from its snapshot and checked in memory: Changed when they are not."""
    raw = trusted_snap_path(work, ref).read_bytes()
    if hashlib.sha256(raw).hexdigest() != ref.get('sha256'):
        raise Changed(ref.get('name') or '')
    check_picture(work, ref)
    return raw


def consume(work, job):
    """The trusted record says this job went out: nothing can send it a second time, whatever the project's files say."""
    trusted = trusted_job(work, job['id'])
    if not trusted or not ours(work, trusted) or trusted.get('consumed'):
        return False
    save_trusted(work, 'jobs', marked(work, dict(trusted, consumed=True)))
    try:
        # Even restoring the signed, not-yet-sent job and removing its .sent file cannot send it twice.
        return take(KEY.decode(), 'send:' + trusted['mac'])
    except OSError:
        return False


def shown_ref(work, ref):
    """一张参考图在来历和记录里怎么写：这两份跟着结果走，可能发给客户，所以不写本机的完整路径。项目里的写项目里的位置，项目外的只写文件名。"""
    real, root = Path(str(ref.get('path', ''))).resolve(), Path(os.path.abspath(work)).resolve()
    return dict(path=real.relative_to(root).as_posix() if real.is_relative_to(root) else real.name, sha256=ref.get('sha256'))


def keep(work, job, temp, suffix, source):
    """Move one downloaded or copied result (a temporary file inside 生成/) into place, with a same-named .json beside it saying
    where it came from; append it to 记录.jsonl."""
    day = time.strftime('%Y%m%d')
    suffix = suffix.lower() if re.fullmatch(r'\.[A-Za-z0-9]{1,5}', suffix or '') else '.bin'   # a name part, never a path
    n = len(job.get('files') or []) + 1
    try:
        if not JOB_ID.fullmatch(str(job.get('id'))):
            raise UnsafePath(OUTSIDE)
        path = folder(work, day, f'{job["id"]}_{n}{suffix}')
        path.parent.mkdir(parents=True, exist_ok=True)
        folder(work, day, path.name)   # checked again now that the day's folder exists
        if linked(path):
            raise UnsafePath(OUTSIDE)
    except UnsafePath:
        Path(temp).unlink(missing_ok=True)
        raise
    try:
        with pin_dir(Path(temp).parent), pin_dir(path.parent):   # both folders held as themselves until the file has moved
            if linked(temp):
                raise UnsafePath(OUTSIDE)
            os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    about = dict(文件=path.name, 服务=job['title'], 模型=job['model'], 提示词=job['prompt'], 参数=job['params'],
                 参考=[shown_ref(work, r) for r in job['refs']], 花费=job['price'], 同意={k: v for k, v in job['approval'].items() if k != 'asked'}, 对方任务号=job.get('remote') or [],
                 本地任务=job['id'], 来源={k: scrub(v) for k, v in source.items()}, 生成于=time.strftime('%Y-%m-%d %H:%M:%S'))
    save(path.with_name(path.name + '.json'), about)
    record = folder(work, '记录.jsonl')
    if linked(record):
        raise UnsafePath(OUTSIDE)
    with open(record, 'a', encoding='utf-8') as f:
        f.write(json.dumps(dict(about, 文件=path.relative_to(Path(work)).as_posix()), ensure_ascii=False) + '\n')
    job.setdefault('files', []).append(path.relative_to(Path(work)).as_posix())
    return path


def note(work, job_id, kind, **fields):
    """An event for the timeline, written by whoever saw it (the waiter cannot reach the timeline); gen hands it on later."""
    if not SAFE_KEY.fullmatch(str(job_id)):
        raise UnsafePath(OUTSIDE)
    path = folder(work, '.gen', 'jobs', f'{job_id}.events.jsonl')
    path.parent.mkdir(parents=True, exist_ok=True)
    if linked(path):
        raise UnsafePath(OUTSIDE)
    fields = {k: scrub(v) if isinstance(v, str) else v for k, v in fields.items()}
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(dict(kind=kind, **fields), ensure_ascii=False) + '\n')


def unsent_events(work):
    """Events not yet handed to the timeline, marking them handed: [(kind, fields)]. A last line still being written is left for
    next time; a line that cannot be read is skipped."""
    out = []
    for path in sorted(folder(work, '.gen', 'jobs').glob('J*.events.jsonl')):
        mark = path.with_name(path.name.replace('.events.jsonl', '.handed'))
        if not SAFE_KEY.fullmatch(path.name[:-len('.events.jsonl')]) or linked(path) or linked(mark):
            continue
        try:
            text = path.read_text(encoding='utf-8', errors='replace')
            lines = text.split('\n')[:-1]   # only lines that already end with a line break
            done = int(mark.read_text() or 0) if mark.is_file() else 0
        except (OSError, ValueError):
            continue
        for line in lines[done:]:
            try:
                row = json.loads(line)
                out.append((str(row.pop('kind')), row))
            except (ValueError, KeyError, TypeError, AttributeError):
                pass
        try:
            mark.write_text(str(len(lines)))
        except OSError:
            pass   # a read-only disk: handed on again next time rather than stopping every command
    return out
