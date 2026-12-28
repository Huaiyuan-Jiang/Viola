"""项目身份、用户自己保存的记录和项目内待确认的提议。成员只写提议。"""
import hashlib
import json
import os
import re
import sys
import uuid
from pathlib import Path

ID = re.compile(r'[0-9a-f]{24}')
SECRET = re.compile(r'''(?i)(?:\b(?:sk-|AIza|AKIA|gh[pousr]_|xox[baprs]-)[\w.-]{4,}|(?:api[_ -]?key|access[_ -]?key|password|bearer|token|密钥|口令|cookie)\s*["']?\s*[:=： ]\s*["']?[!-~]{4,}|[a-z0-9_+/=-]{28,})''')


def clean(value, limit=4000, empty=False):
    if not isinstance(value, str) or len(value) > limit or '\0' in value or (not empty and not value.strip()):
        raise ValueError
    if SECRET.search(value.replace('\u200b', '').replace('\ufeff', '')):
        raise ValueError
    return value.strip()


def show(value, limit=400):
    try:
        return clean(value, 100000)[:limit]
    except ValueError:
        return ''


def ident(value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError
    return value


def new_id():
    return uuid.uuid4().hex[:24]


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def safe(root, *names):
    root = Path(root)
    path = root.joinpath(*names)
    if not path.is_absolute() or '..' in path.parts or not path.is_relative_to(root):
        raise ValueError
    # 并行创建父目录时，Windows 对尚不存在的末段有时会拼回两次。只解析实际存在的祖先。
    current = path
    while True:
        try:
            if current.resolve(strict=True) != current:
                raise ValueError
            return path
        except FileNotFoundError:
            if current.is_symlink() or getattr(current, 'is_junction', lambda: False)() or current == current.parent:
                raise ValueError
            current = current.parent


def token(work):
    work = Path(work)
    meta = safe(work, '.creator')
    if not meta.is_dir():
        raise ValueError
    s = meta.stat()
    return digest([os.path.normcase(str(work)), 0 if sys.platform == 'darwin' else s.st_dev, s.st_ino,   # 苹果的盘号每次开机都可能换
                   getattr(s, 'st_birthtime_ns', 0)])


def store(*names):
    root = Path(os.environ['CREATOR_USER_DIR']).resolve(strict=True)
    return safe(root, 'studio-next', *names)


def private(work, *names):
    return store('projects', token(work), *names)


def read(file, limit=2_000_000):
    if not file.is_file() or file.stat().st_nlink != 1:
        raise ValueError
    with file.open('rb') as f:
        data = f.read(limit+1)
    if len(data) > limit:
        raise ValueError
    obj = json.loads(data)
    if not isinstance(obj, dict):
        raise ValueError
    return obj


def write(file, obj):
    file.parent.mkdir(exist_ok=True, parents=True)
    temp = file.with_name(uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('xb') as stream:
            stream.write(json.dumps(obj, ensure_ascii=False, allow_nan=False).encode())
        os.replace(temp, file)
    finally:
        temp.unlink(missing_ok=True)


def records(folder):
    for file in folder.glob('*.json'):
        if not ID.fullmatch(file.stem):
            continue
        try:
            yield file.stem, read(safe(folder, file.name))
        except (OSError, ValueError, RecursionError):
            continue


def client_of(work):
    file = private(work, 'client.json')
    return ident(read(file)['id']) if file.exists() else ''


def memory(work):
    key = client_of(work)
    if not key:
        return {}
    row = read(store('clients', key + '.json'))
    return dict(id=key, name=clean(row['name'], 80), text=clean(row['text'], 8000))


def job_number(n):
    if isinstance(n, bool) or not re.fullmatch('[1-9][0-9]{0,8}', str(n)):
        raise ValueError
    return int(n)


def files(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 100:
        raise ValueError
    return [dict(path=clean(f['path'], 400), version=ident(f['version'])) for f in value]


def tasks(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 3:
        raise ValueError
    rows = [dict(name=clean(r['name'], 60), text=clean(r['text'])) for r in value]
    if len({r['name'].casefold() for r in rows}) != len(rows):
        raise ValueError
    return rows


def proposal(data):
    """只取允许提议的参数，特别是不能让成员自己批准、答题、指向硬盘路径或执行命令。"""
    act = data['action']
    out = dict(action=act)
    if act == 'search':
        out['text'] = clean(data['text'],120)
    elif act == 'start':
        out.update(tasks=tasks(data['tasks']))
    elif act in ('speak', 'collect', 'flowRun'):
        out['id'] = ident(data['id'])
        if act == 'collect':
            out['files'] = files(data['files'])
        else:
            out['text'] = clean(data['text'], empty=act == 'flowRun')
    elif act == 'dispatch':
        if data.get('mode') not in ('task', 'tell'):
            raise ValueError
        out.update(target=ident(data['target']), mode=data['mode'], text=clean(data['text']))
    elif act == 'create':
        out.update(name=clean(data['name'], 60))
    elif act == 'flowSave':
        out.update(name=clean(data['name'], 80), text=clean(data['text'], 8000), job=job_number(data['job']))
    elif act == 'clientSave':
        out.update(name=clean(data['name'], 80), text=clean(data['text'], 8000))
        if data.get('id'):
            out.update(id=ident(data['id']))
    else:
        raise ValueError
    return out


def proposals(work):
    folder = safe(work, '.creator', 'studio', 'requests')
    for key, row in records(folder):
        try:
            body = proposal(row)
            if body == row:
                yield key, digest([token(work), key, row]), body
        except (ValueError, OSError, KeyError, TypeError):
            continue


def submit(work, body):
    body = proposal(body)
    folder = safe(work, '.creator', 'studio', 'requests')
    if sum(1 for _ in folder.glob('*.json')) >= 60:
        raise ValueError
    write(folder / (new_id()+'.json'), body)
    return '已交给用户在收件箱确认。用户同意前不会执行。', 0
