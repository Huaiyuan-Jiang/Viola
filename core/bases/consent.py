"""May the software look at the AI programs on this computer? The one place that decides; everything else asks here.

Three answers come out of what the user said and of what is already in use:
  may_start(name)  its program may be started, its login looked at: after a yes, or for one the user works with already
  may_read()       whose own keys and records may be read (the quota page): after a yes, or on a record that is surely in order
  settled()        whatever the answer, something of the user's is saved here, even in a shape nobody can read any more: never told that no AI is connected

A saved file that is broken or in an old shape still counts for starting (nobody who worked yesterday is shut out today) and never for reading keys."""
import json
import os
import re
import threading
import time
from collections import namedtuple
from pathlib import Path

from .base import ROUTES, user_dir

ANSWER = '看已装的AI.json'   # in the user's folder: {"look": true or false, "asked": 1}, written by shell/onboard_programs.py remember_look only
UNASKED = {'look': True}     # what versions to 0.1.17 wrote without asking anyone: no answer
RECENTS = 'CREATOR_RECENTS'  # where the window keeps its list of projects, set by shell/main.cjs
BASE = re.compile(r'"base"\s*:\s*"([a-z][a-z0-9_-]{0,63})"')
Using = namedtuple('Using', 'start read saved')   # harness names that may be started, whose keys may be read; is anything saved at all
READ = dict(team=lambda team: team, seats=lambda folder: [][0])   # how a default team by its old names, and the seats of a project, are read: set in core/desk/project.py
routed = lambda: (set(), False)   # (harnesses of the lines on a key the user gave the software, is any line saved), set at start (tools/runtime_boot.py)


def load(path):
    """(what the JSON file holds, its text): (None, None) when it is not there, (None, text) when it is no JSON or cannot be read."""
    try:
        text = Path(path).read_bytes().decode('utf-8-sig', errors='replace')
    except (FileNotFoundError, NotADirectoryError):
        return None, None
    except OSError:
        return None, ''
    try:
        return json.loads(text), text
    except (ValueError, RecursionError):
        return None, text


def answer():
    """True or False as the user said, None when never asked. A file that is there and says neither in its own words is a no.
    CREATOR_LOOK=1: the owner started this run by hand (headless), which stands in for an answer never given, never for a no."""
    said, text = load(user_dir() / ANSWER)
    if text is None or said == UNASKED and said['look'] is True:
        return True if os.environ.get('CREATOR_LOOK') == '1' else None
    return isinstance(said, dict) and said.get('look') is True and type(said.get('asked')) is int and said['asked'] == 1


def seats_of(value):
    """The seats of a default team when it is wholly in order (the leader's old name read as the core reads it), else None."""
    value = READ['team'](value)
    if not isinstance(value, dict) or not isinstance(value.get('team', {}), dict):
        return None
    seats = [value.get('viola'), *value.get('team', {}).values()]
    return seats if all(isinstance(s, dict) and isinstance(s.get('base'), str) and s['base'] and isinstance(s.get('model', 0), (str, type(None))) for s in seats) else None


def picked(seat):
    """Is this seat somebody's choice? Not a stand-in, nor the free model the software's own team comes with before it has ever answered here."""
    from .opencode import free
    return seat['base'] != 'fake' and not (seat['base'] == 'opencode' and free(seat.get('model') or '') and not seat.get('session'))


def projects(wait=5):
    """(harnesses surely in use, harnesses only named in settings that are broken, is there any project) over the window's recent projects, each looked up now.
    A project on a drive that does not answer within `wait` seconds is only known to be there."""
    where = os.environ.get(RECENTS)
    listed, text = load(where) if where else (None, None)
    folders = [p['folder'] for p in (listed if isinstance(listed, list) else [listed]) if isinstance(p, dict) and isinstance(p.get('folder'), str) and p['folder']]
    sure, named, broken = [], [], [bool(text) and listed is None]

    def look(folder):
        try:
            sure.extend(s['base'] for s in READ['seats'](folder) if picked(s))
        except (OSError, ValueError, IndexError):
            text = load(Path(folder) / '.creator' / 'project.json')[1]
            named.extend(BASE.findall(text or ''))
            broken.append(text is not None)
    looks = [threading.Thread(target=look, args=(f,), daemon=True) for f in dict.fromkeys(folders)]
    end = [t.start() for t in looks] and time.monotonic() + wait
    [t.join(max(0, end - time.monotonic())) for t in looks]
    return set(list(sure)), set(list(named)) - {'fake'}, any(broken) or any(t.is_alive() for t in looks)


def using():
    """What the user already works with here: the team they saved, their projects, keys they gave the software, a program let to run on its own key,
    a free model they have used here and, while they were never asked, Claude when it has worked for the software before."""
    from .opencode import tried
    folder = user_dir()
    read, named, saved = projects()
    team, text = load(folder / '默认项目.json')
    if text is not None:
        seats = seats_of(team)
        chosen = {s['base'] for s in seats or () if picked(s)}   # a team kept with only the free model it came with (a tool switched off in settings) is nobody's choice
        read |= chosen
        named |= set(BASE.findall(text)) if seats is None else chosen
        saved = saved or seats is None or bool(chosen)
    lines, text = load(folder / ROUTES)
    if isinstance(lines, dict):
        named |= {n for n, models in lines.items() if models}
        read |= {n for n, models in lines.items() if isinstance(models, list) and any(isinstance(m, str) and m.strip() for m in models)}
        saved = saved or any(lines.values())
    elif text is not None:
        saved = True
    keyed, kept = routed()
    if answer() is None and (folder / '额度_claude.json').is_file():
        read |= {'claude'}
    if tried():   # it ran for them here, whatever came of the last time
        named |= {'opencode'}
    start = read | named | keyed
    return Using(start - {'fake'}, read, saved or kept or bool(start))


def may_start():
    """A test on a harness name. Beside what is in use: the programs the software put in itself, and an ACP program whose command the user confirmed
    (asking that starts nothing)."""
    from . import get, mine
    if answer():
        return lambda name: True
    known = using().start
    return lambda name: name in known or name == 'fake' or mine(get(name)) or name.startswith('acp-') and get(name).usable()[0] is not False


def may_read():
    """The harnesses whose own keys and records the software may read, or '*': every one (the usage plugin's ctx `may`)."""
    return '*' if answer() else sorted(using().read)


def settled():
    return using().saved


def copy_for(name):
    """The very copy of a program the user pointed at or let the software use, or None: while there is no yes to looking around, it goes before whatever
    lies on PATH, so that one they never agreed to is not started in its place. Always when it is the one the software put in."""
    from .acp import in_a_project
    from .base import programs_dir, windowed
    kept, _ = load(user_dir() / '程序位置.json')
    path = Path(kept[name]) if isinstance(kept, dict) and isinstance(kept.get(name), str) and kept[name] else None
    if path is None or not path.is_file() or in_a_project(path) or windowed(path):
        return None
    ours = path.resolve().is_relative_to(Path(programs_dir()).resolve())
    return str(path) if ours or not answer() else None
