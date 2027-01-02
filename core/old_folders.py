"""The software's own folders under their earlier name (%APPDATA% and %LOCALAPPDATA%), moved to the new one the first time this
version runs: settings, logins, default teams and installed programs come along, the user does nothing. shell/old-folders.cjs does the
same for the window (it runs first); this one covers the command line and the headless engine started without the window.
With both folders there, what the new one lacks is moved in and nothing in it is overwritten; what cannot be moved now (a file an
older copy still holds open) stays and is tried again next time. Paths to the old folder written inside the moved JSON files are
pointed at the new one. Nothing else in the software knows the old name."""
import json
import os
import shutil
import sys
from pathlib import Path

OLD, NEW = '创作者Interface', '小薇'
TEXT = ('.json', '.jsonl')
BIG = 20 * 1024 * 1024
RELEASED = Path(__file__).resolve().parents[1] / '版本.txt'   # written when a release is packed: only a released copy has it
DONE = set()


def _spellings(old, new):
    """The ways a path to the old folder is written inside JSON: as is, with doubled backslashes, with forward slashes, and with the
    Chinese as \\u escapes (Python's json.dumps writes it so)."""
    pairs = []
    for a, b in ((str(old), str(new)), (str(old).replace('\\', '/'), str(new).replace('\\', '/'))):
        pairs += [(a, b), (a.replace('\\', '\\\\'), b.replace('\\', '\\\\')), (json.dumps(a)[1:-1], json.dumps(b)[1:-1])]
    return [(a, b) for a, b in dict(pairs).items() if a]


def _repoint(root, pairs):
    spell = [s for old, new in pairs for s in _spellings(old, new)]
    for place, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != 'node_modules' and not os.path.islink(os.path.join(place, d))]
        for name in files:
            path = Path(place) / name
            if path.suffix.lower() not in TEXT or path.is_symlink():
                continue
            try:
                if path.stat().st_size > BIG:
                    continue
                text = path.read_text(encoding='utf-8')
            except (OSError, UnicodeDecodeError):
                continue
            new_text = text
            for a, b in spell:
                new_text = new_text.replace(a, b)
            if new_text != text:
                tmp = path.with_name(path.name + '.moving')
                try:
                    tmp.write_text(new_text, encoding='utf-8', newline='')
                    os.replace(tmp, path)
                except OSError:
                    tmp.unlink(missing_ok=True)


def _merge(old, new):
    """Move what new lacks from old into new, entry by entry; return True when old is empty afterwards."""
    for entry in list(old.iterdir()):
        target = new / entry.name
        if target.exists() or target.is_symlink():
            if entry.is_dir() and not entry.is_symlink() and target.is_dir() and not target.is_symlink():
                _merge(entry, target)
            continue
        try:
            shutil.move(str(entry), str(target))
        except OSError:
            pass
    try:
        old.rmdir()
        return True
    except OSError:
        return False


def move(base):
    """Move <base>/<old name> to <base>/<new name>. Returns (old, new) when something was moved, else None."""
    if not base:
        return None
    old, new = Path(base) / OLD, Path(base) / NEW
    if old in DONE:
        return None
    DONE.add(old)
    if not old.is_dir() or old.is_symlink():
        return None
    if not new.exists():
        try:
            os.rename(old, new)
        except OSError:
            new.mkdir(parents=True, exist_ok=True)
            _merge(old, new)
    elif new.is_dir():
        _merge(old, new)
    else:
        return None
    return old, new


def folders(env=None):
    """Both of the software's own folders, unless a test or a check gave its own (CREATOR_USER_DIR, CREATOR_PROGRAMS_DIR)."""
    env = os.environ if env is None else env
    if env.get('CREATOR_KEEP_OLD_FOLDERS') or env.get('CREATOR_FAKE_ONLY'):   # a test run: the real folders on this computer stay as they are
        return False
    if not RELEASED.is_file() and not env.get('CREATOR_MOVE_OLD_FOLDERS'):   # running from the source tree (a checkout, an exported copy, packaging):
        return False   # the computer's installed older version still uses its folders; only a released copy moves them
    moved = []
    if not env.get('CREATOR_USER_DIR'):
        cfg_base = env.get('APPDATA') or (str(Path.home() / 'Library' / 'Application Support') if sys.platform == 'darwin' else env.get('XDG_CONFIG_HOME') or str(Path.home() / '.config'))
        moved.append(move(cfg_base))
    if not env.get('CREATOR_PROGRAMS_DIR') and not env.get('CREATOR_USER_DATA'):
        if os.name == 'nt':
            local_base = env.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
        elif sys.platform == 'darwin':
            local_base = env.get('LOCALAPPDATA') or str(Path.home() / 'Library' / 'Application Support')
        else:
            local_base = env.get('LOCALAPPDATA') or env.get('XDG_DATA_HOME') or str(Path.home() / '.local' / 'share')
        moved.append(move(local_base))
    moved = [m for m in moved if m]
    for _, new in moved:   # a setting in one folder may name the other (the programs under %LOCALAPPDATA%)
        _repoint(new, moved)
    return bool(moved)
