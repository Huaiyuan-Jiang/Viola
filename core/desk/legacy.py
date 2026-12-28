"""The one place that still knows the old name of the member who leads the team (seat `lead` and its old title, both now `viola` and Viola).
A project or a default team written before the rename is read here, converted and saved; nothing else in the software looks for the old
names. tests/test_legacy.py keeps its own copy of the old shapes."""
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from ..gate import facts

TITLE = '441ed3a44f4826e9'   # the old title is known only by this (sha256, first 16 hex digits): the word is not in the software
digest = lambda text: hashlib.sha256(str(text).encode('utf-8')).hexdigest()[:16]   # noqa: E731


def is_title(text):
    """text is the old title, as it is or as the \\u escapes some writers leave."""
    try:
        return isinstance(text, str) and digest(json.loads(f'"{text}"') if text.startswith('\\u') else text) == TITLE
    except ValueError:
        return False


SKIP = {'kit', 'scratch'}   # what the software writes anew for every job (the kit's launcher, a member's scratch): never converted
BIG = 200 * 1024 * 1024
DONE = set()   # project folders this process has already looked at

# A whole JSON string, as a key or a value: "lead" and the old title (any three Chinese characters, or their \u escapes, whose digest is TITLE). Text that only mentions them stays.
WORDS = re.compile(r'(?<!\\)"(lead|[一-鿿]{3}|(?:\\u[0-9a-f]{4}){3})"')
TOKEN = re.compile(r'"(?:\\.|[^"\\])*"')
SEATS = {'sender', 'seat', 'to', 'from', 'by', 'member', 'target', 'owner', 'via'}


def convert(text):
    """Walk JSON values in source order. Change only seat names, keeping user strings and formatting byte for byte."""
    try:
        data = json.loads(text.lstrip('\ufeff'))
    except ValueError:
        return text

    def strings(obj, field=None, parent=None):
        if isinstance(obj, dict):
            for key, value in obj.items():
                index = field in ('seats', 'team', 'names') or (field is None and isinstance(value, dict) and 'title' in value)
                yield key, 'viola' if index and key == 'lead' and 'viola' not in obj else key
                yield from strings(value, key, field)
        elif isinstance(obj, list):
            for v in obj:
                yield from strings(v, field, parent)
        elif isinstance(obj, str):
            if field in SEATS and obj == 'lead':
                yield obj, 'viola'
            elif ((field == 'title' and parent in ('lead', 'viola')) or
                  (field in ('lead', 'viola') and parent == 'names')) and is_title(obj):
                yield obj, 'Viola'
            else:
                yield obj, obj

    values = strings(data)
    chunks, end = [], 0
    for token in TOKEN.finditer(text):
        old, new = next(values, (None, None))
        if old is None or json.loads(token.group()) != old:
            return text  # duplicate keys: leave ambiguous records alone
        if old != new:
            chunks.extend((text[end:token.start()], json.dumps(new)))
            end = token.end()
    return ''.join(chunks) + text[end:]


def lines_ok(old, new):   # a converted line still has to be the JSON it was
    try:
        json.loads(new)
        return True
    except ValueError:
        try:
            json.loads(old)
        except ValueError:
            return True   # it was a bad line already (cut off by a crash): kept as it was
        return False


def rewrite(path):
    """One file of the project's records (.json or .jsonl), converted in place when it holds the old names; True when it was changed."""
    if path.stat().st_size > BIG:
        raise OSError(f'记录过大，未升级：{path.name}')
    old = path.read_bytes().decode('utf-8', errors='surrogateescape')
    if '"lead"' not in old and not any(is_title(m.group(1)) for m in WORDS.finditer(old)):
        return False
    if path.suffix == '.jsonl':
        parts = old.split('\n')
        new = '\n'.join(c if (c := convert(p)) == p or lines_ok(p, c) else p for p in parts)
    else:
        new = convert(old)
        if new != old and not lines_ok(old, new):
            return False
    if new == old:
        return False
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        spare = Path(f.name)
    try:
        spare.write_bytes(new.encode('utf-8', errors='surrogateescape'))
        if path.read_bytes() != old.encode('utf-8', errors='surrogateescape'):
            raise OSError('升级期间记录改变，请重新打开项目。')
        os.replace(spare, path)
    finally:
        spare.unlink(missing_ok=True)
    return True


def upgrade(home):
    """`home` is a project's .creator folder. Records first, project.json last: a stop in between is finished the next time. Anything that
    is a link or a junction is left alone, and a .creator that leads out of the project is not opened."""
    home = Path(home)
    folder = home.parent
    if str(home) in DONE or not home.is_dir() or facts.leads_out(home, folder):
        return
    try:
        mine = json.loads((home / 'project.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return
    if not isinstance(mine, dict) or not isinstance(mine.get('seats'), dict) or 'lead' not in mine['seats'] or 'viola' in mine['seats']:
        return
    def failed(error):
        raise error

    for place, names, files in os.walk(home, onerror=failed):
        names[:] = [n for n in names if n not in SKIP and not facts.linked(Path(place) / n)]
        for name in files:
            path = Path(place) / name
            if name != 'project.json' and path.suffix in ('.json', '.jsonl') and not facts.linked(path):
                rewrite(path)
    spare = home / 'project.json.before-viola'
    if not spare.exists():
        spare.write_bytes((home / 'project.json').read_bytes())
    if not rewrite(home / 'project.json'):
        raise OSError('项目成员记录未升级，请重新打开项目。')
    DONE.add(str(home))


def defaults(value):
    """The user's own default team as it was saved before the rename: its `lead` is read as `viola` (the file itself is written anew when the
    user next saves a team)."""
    if isinstance(value, dict) and 'lead' in value and 'viola' not in value:
        value = {('viola' if k == 'lead' else k): v for k, v in value.items()}
        if isinstance(value['viola'], dict) and is_title(value['viola'].get('title')):
            value['viola'] = dict(value['viola'], title='Viola')
    return value
