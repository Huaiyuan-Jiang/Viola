"""Other AI programs (Claude Code, Codex, …) driving the software: the pieces both sides share.

- The entry other programs write in their configuration: a small program at a fixed place (entry_dir()) that reads
  which copy of the software is current (POINTER, rewritten each time the window or `mcp-entry` runs) and starts its Python with
  `-m headless mcp`. A full package unpacked somewhere else, a hot update or a source checkout never changes that command.
- Where a project came from (register()): one small file per project in the user folder, read by the window's home page.
- Whether this process runs under one of the software's own members (under_member()): then it must not offer the software back.

Standard library only."""
import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .common import ROOT, MEMBER_KEYS, MEMBER_WHY, assert_owner_caller, effective_user_dir, folder_key

NAME = 'xiaowei'   # the one name in every other program's configuration; members switch exactly this one off
STUB = 'xiaowei.exe' if os.name == 'nt' else 'xiaowei'
STUB_SOURCE = ROOT / 'shell' / 'launcher' / 'xiaowei.cs'
POINTER = '指向.txt'   # python=…, root=…, version=… (one per line, UTF-8): what the stub starts
VIA_ENTRY = 'XIAOWEI_VIA_ENTRY'   # set by the entry for `xiaowei.exe cli …` (headless/cli.py entry_cli)
STUB_MARK = 'xiaowei.ver'   # the stub source's hash the exe was built from, and the exe's own hash (a replaced exe is rebuilt)
FROM = {'claude-code': 'Claude Code', 'codex': 'Codex', 'gemini-cli': 'Gemini CLI', 'opencode': 'OpenCode',
        'cursor': 'Cursor', 'trae': 'Trae', 'codebuddy': 'CodeBuddy', 'dsh': 'DeepSeek Harness', 'other': '别的 AI'}
# what an MCP host says it is (clientInfo.name, lower case) when no --from was written: a best guess, never more than a label
CLIENT_NAMES = (('claude', 'claude-code'), ('codex', 'codex'), ('gemini', 'gemini-cli'), ('opencode', 'opencode'),
                ('cursor', 'cursor'), ('trae', 'trae'), ('codebuddy', 'codebuddy'), ('dsh', 'dsh'))
REGISTER = ('接入', '来源')   # in the user folder
SEAT_JOB = 'Local\\XiaoweiSeat-{pid}'   # tools/seat_job.py: the job object a member's harness runs in is named after its pid


def entry_dir(env=None):
    """The fixed folder of the entry: %LOCALAPPDATA%\\小薇\\接入 (elsewhere ~/.local/share/小薇/接入). CREATOR_LINK_DIR overrides it (tests)."""
    env = os.environ if env is None else env
    if env.get('CREATOR_LINK_DIR'):
        return Path(env['CREATOR_LINK_DIR'])
    if (os.name == 'nt' or sys.platform == 'darwin') and env.get('LOCALAPPDATA'):   # shell/agent-link.cjs entryDir 是同一处
        return Path(env['LOCALAPPDATA']) / '小薇' / '接入'
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / '小薇' / '接入'
    return Path(env.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / '小薇' / '接入'


def version():
    try:
        got = json.loads((ROOT / 'shell' / 'package.json').read_text(encoding='utf-8')).get('version')
        return got if isinstance(got, str) else ''
    except (OSError, ValueError):
        return ''


def packaged_python():
    """The Python that ships with this copy (runtime\\python), None in a source checkout."""
    packaged = ROOT / 'runtime' / 'python' / ('python.exe' if os.name == 'nt' else 'bin/python3')
    return packaged if packaged.is_file() else None


def this_python():
    """The Python this copy runs on: the packaged one when it is there, else the one running now."""
    return str(packaged_python() or sys.executable)


def mac_path(env):
    """苹果：从访达打开的别的 AI 软件，PATH 只有系统那几处，它起的小薇也一样，成员就找不到 ffmpeg、node 和各家命令行。补上包里自带的、
    窗口问过登录 shell 记下来的（shell/mac-runtime.cjs 的 path.json），和常见的几处；原来有的照旧排在前面。"""
    try:
        known = json.loads((Path(env.get('LOCALAPPDATA') or os.environ['LOCALAPPDATA']) / '小薇' / 'path.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, KeyError):
        known = []
    bundled, home = ROOT / 'runtime' / 'bin', Path.home()
    env['PATH'] = os.pathsep.join(dict.fromkeys([*([str(bundled)] if bundled.is_dir() else []), *(p for p in str(env.get('PATH') or '').split(os.pathsep) if p),
                                                 *(p for p in (known if isinstance(known, list) else []) if isinstance(p, str) and p.startswith('/')),
                                                 '/opt/homebrew/bin', '/opt/homebrew/sbin', '/usr/local/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin',
                                                 *(str(home / d) for d in ('.local/bin', '.claude/local', '.npm-global/bin', '.bun/bin', '.volta/bin', '.opencode/bin', 'bin'))]))


def own_python_first(env):
    """The `python` a member types is the software's own, as the launcher does for the window (shell/launcher/打开.cs): on a computer
    without Python it was the Microsoft Store's stand-in, which runs nothing, and no command of the software worked for a member that
    another AI program had called (headless/agent_host.py) or that was started from the command line (headless/cli.py). A user who named
    another one (CREATOR_PYTHON) gets that one. A source checkout ships none: the PATH stays as it is."""
    if sys.platform == 'darwin':
        mac_path(env)
    mine = packaged_python()
    if mine is None:
        return
    named = Path(env['CREATOR_PYTHON']) if env.get('CREATOR_PYTHON') else None
    chosen = named if named and named.is_absolute() and named.is_file() else mine
    key = next((k for k in env if k.upper() == 'PATH'), 'PATH')
    first = [str(chosen.parent), str(chosen.parent / 'Scripts')]
    same = {os.path.normcase(os.path.normpath(p)) for p in first}
    env[key] = os.pathsep.join(first + [p for p in str(env.get(key) or '').split(os.pathsep) if p and os.path.normcase(os.path.normpath(p)) not in same])
    env['PYTHONNOUSERSITE'] = '1'   # the user's own package folder is not read by the software's Python (as the launcher and the window have it)


def write_pointer(directory=None, python=None, root=None):
    """Point the entry at this copy of the software (atomically; unchanged files are not rewritten)."""
    directory = Path(directory) if directory else entry_dir()
    directory.mkdir(parents=True, exist_ok=True)
    text = f'python={python or this_python()}\nroot={root or ROOT}\nversion={version()}\n'
    target = directory / POINTER
    try:
        if target.read_text(encoding='utf-8') == text:
            return target
    except OSError:
        pass
    _atomic(target, text.encode('utf-8'))
    return target


def read_pointer(directory=None):
    directory = Path(directory) if directory else entry_dir()
    try:
        lines = (directory / POINTER).read_text(encoding='utf-8-sig').splitlines()
    except OSError:
        return {}
    return {k.strip(): v.strip() for k, _, v in (line.partition('=') for line in lines) if k.strip()}


def _atomic(target, data):
    fd, temp = tempfile.mkstemp(dir=str(target.parent), prefix='.' + target.name + '.')
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for n in range(20):
            try:
                os.replace(temp, target)
                break
            except PermissionError:   # someone reads it this moment (Windows): a little later
                if n == 19:
                    raise
                time.sleep(0.03)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise


def _csc():
    if not os.environ.get('WINDIR'):
        return None
    root = Path(os.environ['WINDIR']) / 'Microsoft.NET'
    for sub in ('Framework64', 'Framework'):
        csc = root / sub / 'v4.0.30319' / 'csc.exe'
        if csc.is_file():
            return csc
    return None


def _source_hash():
    return hashlib.sha256(STUB_SOURCE.read_bytes()).hexdigest()[:16] if STUB_SOURCE.is_file() else ''


def ensure_stub(directory=None):
    """The entry program at its fixed place, built from this copy's source when it is missing or older. Returns its path.
    Windows: a console exe made by the C# compiler that comes with Windows (the same one shell/make_launcher.py uses), or the one a
    release ships next to the source. Elsewhere: a shell script. ValueError with plain words when it cannot be made."""
    directory = Path(directory) if directory else entry_dir()
    directory.mkdir(parents=True, exist_ok=True)
    stub = directory / STUB
    if os.name != 'nt':
        text = ('#!/bin/sh\n# 小薇给别的 AI 软件用的入口：照「指向.txt」起当前这一版的小薇\nd="$(cd "$(dirname "$0")" && pwd)"\n'
                'py="$(sed -n \'s/^python=//p\' "$d/指向.txt")"; root="$(sed -n \'s/^root=//p\' "$d/指向.txt")"\n'
                '[ -x "$py" ] && [ -d "$root" ] || { echo "小薇没找到：先打开一次小薇。" >&2; exit 1; }\n'
                'cd "$root" || exit 1\nif [ "$1" = cli ]; then shift; exec "$py" -X utf8 -B -m headless "$@"; fi\n'
                'exec "$py" -X utf8 -B -m headless mcp "$@"\n')
        if not stub.is_file() or stub.read_text(encoding='utf-8', errors='replace') != text:
            _atomic(stub, text.encode('utf-8'))
        stub.chmod(0o755)
        return stub
    want = _source_hash()
    mark = directory / STUB_MARK
    try:
        have = mark.read_text(encoding='utf-8').split()
    except OSError:
        have = []
    if stub.is_file() and have == [want, _file_hash(stub)]:
        return stub
    shipped = STUB_SOURCE.with_suffix('.exe')   # a release builds it next to its source (shell/make_launcher.py)
    fresh = directory / f'.{STUB}.{os.getpid()}.new'   # two entries making it at once do not write the same file
    if shipped.is_file() and _shipped_matches(shipped, want):
        shutil.copyfile(shipped, fresh)
    else:
        csc = _csc()
        if csc is None or not STUB_SOURCE.is_file():
            if stub.is_file():
                return stub   # an older one still starts the current copy through the pointer
            raise ValueError('这台电脑上做不出小薇的入口程序（没找到 Windows 自带的 C# 编译器）。')
        r = subprocess.run([str(csc), '/nologo', '/target:exe', '/codepage:65001', '/optimize+', '/out:' + str(fresh), str(STUB_SOURCE)],
                           capture_output=True, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=120)
        if r.returncode != 0 or not fresh.is_file():
            if stub.is_file():
                return stub
            raise ValueError('小薇的入口程序没做出来。')
    _swap(fresh, stub)
    _atomic(mark, f'{want} {_file_hash(stub)}'.encode('utf-8'))
    return stub


def _file_hash(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return ''


def _shipped_matches(exe, want):
    try:
        return (exe.with_suffix('.ver')).read_text(encoding='utf-8').strip() == want
    except OSError:
        return False


def _swap(fresh, stub):
    """Put the new exe in place. One that runs (another program's session uses it) cannot be overwritten but can be renamed aside."""
    try:
        os.replace(fresh, stub)
        return
    except OSError:
        pass
    aside = stub.with_name(f'.{stub.name}.{int(time.time())}.old')
    os.replace(stub, aside)
    os.replace(fresh, stub)
    for old in stub.parent.glob(f'.{stub.name}.*.old'):   # the ones no longer running
        try:
            old.unlink()
        except OSError:
            pass


def entry(source, directory=None):
    """What another program's configuration gets for this source (an id of FROM): {name, command, args}. Makes sure the entry
    program and the pointer are in place."""
    if source not in FROM:
        raise ValueError(f'不认识的来源：{source}。')
    directory = Path(directory) if directory else entry_dir()
    stub = ensure_stub(directory)
    write_pointer(directory)
    return dict(name=NAME, command=str(stub), args=['--from', source])


def source_of(given, client_name=None):
    """The id the caller is known by: --from when it is one of FROM, else a guess from the MCP host's own name, else 'other'."""
    if isinstance(given, str) and given in FROM:
        return given
    low = (client_name or '').lower() if isinstance(client_name, str) else ''
    return next((sid for word, sid in CLIENT_NAMES if word in low), 'other')


# ---- where a project came from -------------------------------------------------------------------------------------------

def register_dir(user_dir=None):
    return effective_user_dir(user_dir).joinpath(*REGISTER)


def register(folder, source, user_dir=None, name=None, made=False):
    """Note that `source` created (made=True) or carried on with this project (one file per project; the newest note wins). A project
    made elsewhere stays made when another program carries on with it; one the user made in the window is only ever carried on."""
    folder = str(Path(folder).resolve())
    directory = register_dir(user_dir)
    directory.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha256(folder_key(folder).encode('utf-8')).hexdigest()[:16]
    target = directory / f'{key}.json'
    try:
        old = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        old = {}
    now = time.time()
    data = dict(folder=folder, name=name or Path(folder).name, source=source, label=FROM.get(source, FROM['other']),
                first=old.get('first') if isinstance(old.get('first'), (int, float)) else now, at=now,
                made=bool(made) or old.get('made') is True)
    _atomic(target, json.dumps(data, ensure_ascii=False).encode('utf-8'))
    return data


def registered(user_dir=None, limit=200):
    """Every noted project, newest first (unreadable notes skipped)."""
    out = []
    directory = register_dir(user_dir)
    try:
        files = [p for p in directory.iterdir() if re.fullmatch(r'[0-9a-f]{16}\.json', p.name)]
    except OSError:
        return []
    for p in files:
        try:
            got = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(got, dict) and isinstance(got.get('folder'), str) and isinstance(got.get('at'), (int, float)):
            out.append(got)
    return sorted(out, key=lambda x: -x['at'])[:limit]


# ---- which work in a project another program asked for, and which of it the user stopped on the home page ------------------
#
# Core's record says that words came from the user's side and that work was stopped; not that another program handed them over, nor whose
# stop it was. That is marked here, one small file per event (several processes write at once: nothing is ever read back and written over,
# so no mark is lost). The window and headless/mcp.py tell by these marks what is not the user's doing.
#
# A stop on the home page is of the pieces of work shown there (`jobs`, core's numbers). When that work is moving into the window just then,
# each side writes its own mark first and looks for the other's after (headless/outside_stop.py, agent_host.py let_go with
# shell/interface_bridge.py select): whichever comes first, one of the two sees the other.

KEPT = 400   # marks per project
_READ = {}   # marks read so far, by folder and file: a mark never changes, and an open project looks every second
ENTRY_ASKS = False   # this process is the entry's command line (headless/cli.py entry_cli): what it asks for is another program's
# said to the member when the user opens a project in the window while another program's work is going (headless/agent_host.py let_go)
HANDOVER = '刚才这件活是别的 AI 让你做的，现在用户在窗口里打开了这个项目，换到这里接着做。已经做好的留着，不要从头重做，从停下的地方接着把剩下的做完。'
HANDOVER_SHOWN = '别的 AI 叫的这件活，已换到这个窗口里接着做，用的是你的额度。想停就点「停下」。'   # what the conversation shows for it: shell/lite/界面文字.js out.carry, the same words
ONLY_USER = '这件事只能由用户本人回答或点选，这里不能代答。请用户到小薇窗口或手机上自己来。'
MOVES = (HANDOVER, HANDOVER_SHOWN)   # core's timeline gives the shown words, its record both
YOU_STOPPED = '你停掉了。'   # core/desk/desk.py: a stop for the user, as the state tells it
ENDED = re.compile(r'没有做成（[^（）]*）：(?:你|用户|软件)停掉了。')   # core/desk/desk.py finish
SOON = 120.0   # seconds between a mark here and what core writes for it
MOVING = 15.0   # the window says HANDOVER within a second or two of the stop: until then that stop is not shown as an ending


def _marks_dir(folder, user_dir=None):
    return register_dir(user_dir) / (hashlib.sha256(folder_key(folder).encode('utf-8')).hexdigest()[:16] + '.marks')


def _digest(text):
    return hashlib.sha256(str(text).strip().encode('utf-8', 'surrogatepass')).hexdigest()


def mark(folder, kind, user_dir=None, at=None, **fields):
    """Note one event of a project; the mark (its `file` too). kind: ask (who: the name that program gave, '' for none; words: only a digest is
    kept), taken (that ask was accepted, `at`: the ask's own time; or an answer it gave for the user), stop (that program stopped it, or with by='user' the user did,
    on the home page; jobs: the numbers of the work stopped), move (jobs are let go to the window, which carries them on), kept (the window did not: the user had
    stopped them), mixed (words of the user's own are in the work that was to be stopped: it goes on), told (words: what the software
    said to the user, given to that program to pass on). Raises OSError when it cannot be written."""
    directory = _marks_dir(folder, user_dir)
    directory.mkdir(parents=True, exist_ok=True)
    if 'words' in fields:
        fields['words'] = _digest(fields['words'])
    data = dict(at=at or time.time(), kind=kind, **fields)
    target = directory / f'{time.time_ns():020d}-{os.getpid()}-{os.urandom(3).hex()}.json'
    _atomic(target, json.dumps(data, ensure_ascii=False).encode('utf-8'))
    for old in sorted(x for x in os.listdir(directory) if x.endswith('.json'))[:-KEPT]:
        try:
            os.unlink(directory / old)
        except OSError:
            pass
    return dict(data, file=str(target))


def unmark(got):
    """Take back a mark of something that did not happen (words that were turned down)."""
    try:
        os.unlink(got['file'])
    except OSError:
        pass


def marks(folder, user_dir=None):
    """The marks of a project in the order they were made; [] when no other program ever handed work over there."""
    try:
        directory = _marks_dir(folder, user_dir)
        names = sorted(x for x in os.listdir(directory) if x.endswith('.json'))
    except OSError:
        return []
    out, seen = [], _READ.setdefault(str(directory), {})
    for gone in seen.keys() - set(names):
        seen.pop(gone, None)
    for name in names:
        try:
            got = seen.get(name) or json.loads((directory / name).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        seen[name] = got
        if isinstance(got, dict) and isinstance(got.get('at'), (int, float)) and got.get('kind') in ('ask', 'taken', 'stop', 'move', 'kept', 'mixed', 'told'):
            out.append(got)
    return sorted(out, key=lambda m: m['at'])


def _jobs(m):
    return {n for n in m['jobs'] if type(n) is int} if isinstance(m.get('jobs'), list) else set()


def stopped(got, jobs):
    """Whether that program stopped this very work (`jobs`: core's numbers of what is going now): then it is not carried on in the window. An
    earlier stop, of other work, says nothing about it. Stopped before the work had a number: the newest it handed over."""
    last = max((m['at'] for m in got if m['kind'] == 'taken'), default=0.0)
    return any(m['kind'] == 'stop' and m.get('by') != 'user' and (bool(_jobs(m) & set(jobs)) if _jobs(m) and jobs else m['at'] >= last) for m in got)


def only_user(text):
    """Whether these words settle what only the user in person may (core/desk/priced.py whose), read as the plugins read them: spaces and quotes aside."""
    from core.desk import priced
    return isinstance(text, str) and priced.whose(re.sub(r'[\s《》「」『』“”‘’"\']+', '', text)) == 'user'


def called_off(got):
    """Whether the work let go to the window last is work the user stopped on the home page: it is not carried on then. Its numbers could not be
    told (a busy computer): the newest that program handed over."""
    moved = next((_jobs(m) for m in reversed(got) if m['kind'] == 'move'), set())
    last = max((m['at'] for m in got if m['kind'] == 'taken'), default=0.0)
    return any(m['kind'] == 'stop' and m.get('by') == 'user' and (_jobs(m) & moved if moved else m['at'] >= last) for m in got)


def _claims(got, said):
    """{index in `said`: the ask mark it came from}. One mark stands for one message: the first with the same words after it, not taken yet."""
    out = {}
    for m in (m for m in got if m['kind'] == 'ask'):
        hit = next((i for i, e in enumerate(said) if i not in out and e.get('seat') == 'owner' and e.get('re') is None
                    and -0.05 <= (e.get('t') or 0) - m['at'] < SOON and _digest(e['text']) == m.get('words')), None)
        if hit is not None:
            out[hit] = m
    return out


def _who(got, t):
    return next((str(m.get('who') or '') for m in reversed(got) if m['kind'] == 'ask' and m['at'] <= t + 2), '')


def outside(got, events):
    """Of a project's conversation (core's timeline), what is not the user's doing: {event id: {kind, who}}. kind: asked (another program's words
    to a member), carry (the software's words when that work moved into the window), moved (the stop that move made: nobody stopped it),
    moving (the same, the words not said yet), stopped (that program stopped it itself), user (the software's stop as it moved, not carried on:
    the user had stopped it). carry has mixed=True when the user stopped it on the home page and it goes on with words of the user's own.
    `got`: marks(); the name is what the program said it is."""
    if not got:
        return {}
    out, said = {}, sorted((e for e in events if e.get('layer') == 'chat' and e.get('audience') != 'team' and isinstance(e.get('text'), str)), key=lambda e: e.get('t') or 0)
    claims, before = _claims(got, said), 0.0   # before: when the words this ending answers were said
    for i, e in enumerate(said):
        t = e.get('t') or 0
        if e.get('seat') == 'owner':
            before = t
            if i in claims:
                out[e['id']] = dict(kind='asked', who=str(claims[i].get('who') or ''))
            elif e['text'].strip() in MOVES:
                out[e['id']] = dict(kind='carry', who=_who(got, t), **({'mixed': True} if any(m['kind'] == 'mixed' and t - 1 <= m['at'] < t + SOON for m in got) else {}))
        elif ENDED.match(e['text']):
            after = next((x for x in said[i + 1:] if x.get('seat') == 'owner'), None)
            software = '：软件停掉了。' in e['text']
            if any(m['kind'] == 'stop' and m.get('by') != 'user' and before - 2 <= m['at'] <= t + 1 for m in got):   # marked before it is asked for (headless/agent_host.py)
                kind = 'stopped'
            elif software and after and after['text'].strip() in MOVES and (after.get('t') or 0) - t < SOON:
                kind = 'moved'
            elif software and any(m['kind'] == 'kept' and t - 1 <= m['at'] < t + SOON for m in got):
                kind = 'user'
            elif software and not after and 0 <= time.time() - t < MOVING and any(m['kind'] == 'move' and before <= m['at'] for m in got):
                kind = 'moving'
            else:
                kind = None
            if kind:
                out[e['id']] = dict(kind=kind, who='')
    return out


def ending(got, events):
    """The kind (outside()) of the newest stop told in the conversation; None when it is an ordinary one."""
    ends = [e for e in events if e.get('layer') == 'chat' and e.get('seat') != 'owner' and ENDED.match(str(e.get('text') or ''))]
    return outside(got, events).get(max(ends, key=lambda e: e.get('t') or 0)['id'], {}).get('kind') if got and ends else None


def origins(log, got):
    """Whose each piece of work in core's record (`log`: its msg and msg.got events) is. dict(said: what was asked from the user's side; theirs, own: the ids
    of those from another program, and of the user's own; carried: the software's words that carry work on; held: {job: its messages}; parents: {job: the jobs
    its messages came from, an answer counting for the work that asked, the software's own note for the seat's work before it, a message handed out again for
    the job that had it}; users: the jobs that are the user's: begun by their words or by such work. A word put in later, theirs or a member's, does not
    change whose it is; another program's ask does).
    Core hands a job all that lay waiting for the seat, not only what woke it (core/desk/desk.py wakes): notes, the software's word that a question need not be
    waited for any more. So what began it is told from the questions among them, and only when there is none from the answers."""
    words = {e['id']: e for e in log if e['kind'] == 'msg'}
    said = [e for e in words.values() if e.get('sender') == 'owner' and e.get('re') is None and isinstance(e.get('text'), str)]
    theirs = {said[i]['id'] for i in _claims(got, [dict(e, seat='owner') for e in said])}
    carried = {e['id'] for e in said if e['text'].strip() in MOVES}
    own = {e['id'] for e in said} - theirs - carried
    now, came, held, parents, began, first = {}, {}, {}, {}, {}, {}   # first: the job that had a message first; now: each seat's job so far; came: whose job a message was sent from; began: what each job was begun with
    for e in log:
        if e['kind'] == 'msg':
            came[e['id']] = now.get(e.get('to') if e.get('sender') == 'desk' and e.get('re') is None else e.get('sender'))
        elif e['kind'] == 'msg.got' and e.get('via') != 'stop' and e.get('id') in words:
            m, n = words[e['id']], e.get('job')
            now[m.get('to')] = n
            begins, up = n not in held or e.get('via') == 'job', came.get(m['id'] if m.get('re') is None else m['re'])
            if first.setdefault(m['id'], n) != n:   # handed out again: the software was closed over it
                up = first[m['id']]
            held.setdefault(n, []).append(m)
            parents.setdefault(n, set()).add(up)
            if begins:
                began.setdefault(n, []).append((m['id'], up))

    users = set()
    for n in sorted(held):   # what began a job is of an earlier one: each is told once, from those before it
        woke = [(i, up) for i, up in began[n] if words[i].get('ask', words[i].get('re') is None)] or [(i, up) for i, up in began[n] if words[i].get('re') is not None] or began[n]
        again = [first[i] for i, _ in woke if first[i] < n]
        ups = [up for i, up in woke if i not in own and up is not None]
        mine = any(i in own and first[i] == n for i, _ in woke) or (max(again) in users if again else bool(ups) and all(up in users for up in ups))
        if mine and not any(m['id'] in theirs or m['id'] in carried for m in held[n]):
            users.add(n)
    return dict(said=said, theirs=theirs, own=own, carried=carried, held=held, parents=parents, users=users)


def asked_by(folder, got, seats):
    """Of the work going now (`seats`: core's state), what another program asked for: dict(who: the name it gave, '' for none; jobs: core's numbers), when the
    newest thing asked for in this project came from it. None when that was the user's, or nothing. Only the end of the record is read."""
    if not any(m['kind'] == 'ask' for m in got):
        return None
    try:
        with open(Path(folder) / '.creator' / 'events.jsonl', 'rb') as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 1048576))
            lines = f.read().decode('utf-8', 'replace').split('\n')   # not splitlines: words may hold other line separators
    except OSError:
        return None
    log = []
    for line in lines:
        if '"msg' not in line:
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get('kind') in ('msg', 'msg.got') and 'id' in e:
            log.append(e)
    work = origins(log, got)
    if not work['said']:
        return None
    last = work['said'][-1]
    if last['id'] in work['carried']:
        who = _who(got, last.get('t') or 0)
    elif last['id'] in work['theirs']:
        who = next(str(m.get('who') or '') for i, m in _claims(got, [dict(e, seat='owner') for e in work['said']]).items() if work['said'][i] is last)
    else:
        return None
    going = {s['job']: s.get('code') for s in seats if s.get('code') != 'idle' and type(s.get('job')) is int and s['job'] not in work['users']}
    return dict(who=who, jobs=sorted(going)) if any(code != 'waiting' for code in going.values()) else None


# ---- run under one of the software's own members? ------------------------------------------------------------------------

def under_member(env=None):
    """True when this process belongs to a member's turn: its environment carries a member's identity, or (Windows) it runs inside
    the job object core gave that member's harness. The second covers hosts that pass their MCP servers only a few variables (Codex)."""
    return member_reason(env) is not None


def member_reason(env=None):
    """'env', 'container' (an AppContainer: a member in the isolation, or a host that sandboxes its servers that way) or 'job'; None
    when this process is not under a member."""
    env = os.environ if env is None else env
    if any(env.get(k) for k in MEMBER_KEYS):
        return 'env'
    if sys.platform == 'darwin':
        return 'job' if _under_keeper() else None
    if os.name != 'nt':
        return None
    return 'container' if _in_app_container() else 'job' if _in_seat_job() else None


def _under_keeper():
    """苹果：成员的程序都由 core/bases/keep.py 看着跑。往上数，有一个是它、又写着 seat，就是在成员下面。"""
    try:
        from core import onmac
        pid, up = os.getpid(), []
        while len(up) < 16 and (got := onmac._info(pid)) and got[0] > 1:
            pid = got[0]
            up.append(str(pid))
        said = subprocess.run(['/bin/ps', '-ww', '-o', 'command=', '-p', ','.join(up)], stdin=subprocess.DEVNULL, capture_output=True, timeout=5).stdout if up else b''
    except (OSError, AttributeError, subprocess.SubprocessError):
        return False
    return bool(re.search(rb'core/bases/keep\.py \d+ seat ', said))


def refuse_member():
    """PermissionError when a member started this command line: by the identity in its environment (common.assert_owner_caller), or, that wiped, by the
    job object its harness runs in. An AppContainer alone says nothing here: other programs may run the user's own commands in one."""
    assert_owner_caller()
    if _in_seat_job() if os.name == 'nt' else sys.platform == 'darwin' and _under_keeper():
        raise PermissionError(MEMBER_WHY)


def _in_app_container():
    """A member's harness in the isolation (core/bases/lowbox.py) runs in an AppContainer, where a job's name is looked up in the
    container's own namespace: there, being in a container at all is the sign."""
    try:
        from ctypes import wintypes as w
        a = ctypes.WinDLL('advapi32', use_last_error=True)
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.GetCurrentProcess.restype = w.HANDLE
        a.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
        a.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD)]
        k.CloseHandle.argtypes = [w.HANDLE]
        token = w.HANDLE()
        if not a.OpenProcessToken(k.GetCurrentProcess(), 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
            return False
        try:
            got, size = w.DWORD(0), w.DWORD(0)
            return bool(a.GetTokenInformation(token, 29, ctypes.byref(got), 4, ctypes.byref(size)) and got.value)   # TokenIsAppContainer
        finally:
            k.CloseHandle(token)
    except (OSError, AttributeError, ValueError):
        return False


def _in_seat_job():
    try:
        from ctypes import wintypes as w
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenJobObjectW.restype = w.HANDLE
        k.OpenJobObjectW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
        k.IsProcessInJob.argtypes = [w.HANDLE, w.HANDLE, ctypes.POINTER(w.BOOL)]
        k.GetCurrentProcess.restype = w.HANDLE
        k.CloseHandle.argtypes = [w.HANDLE]
        me = k.GetCurrentProcess()
        for pid in ancestors():
            job = k.OpenJobObjectW(0x0004, False, SEAT_JOB.format(pid=pid))   # JOB_OBJECT_QUERY
            if not job:
                continue
            try:
                inside = w.BOOL(False)
                if k.IsProcessInJob(me, job, ctypes.byref(inside)) and inside.value:
                    return True
            finally:
                k.CloseHandle(job)
    except (OSError, AttributeError, ValueError):
        return False
    return False


class _Entry(ctypes.Structure):
    _fields_ = [('dwSize', ctypes.c_uint32), ('cntUsage', ctypes.c_uint32), ('th32ProcessID', ctypes.c_uint32),
                ('th32DefaultHeapID', ctypes.c_size_t), ('th32ModuleID', ctypes.c_uint32), ('cntThreads', ctypes.c_uint32),
                ('th32ParentProcessID', ctypes.c_uint32), ('pcPriClassBase', ctypes.c_long), ('dwFlags', ctypes.c_uint32),
                ('szExeFile', ctypes.c_wchar * 260)]


def ancestors(limit=16):
    """This process's parent, grandparent, … (Windows), from one snapshot of the process list."""
    if os.name != 'nt':
        return []
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Entry)]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    snap = k.CreateToolhelp32Snapshot(2, 0)   # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return []
    parent = {}
    try:
        e = _Entry()
        e.dwSize = ctypes.sizeof(_Entry)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            parent[e.th32ProcessID] = e.th32ParentProcessID
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    out, pid, seen = [], os.getpid(), set()
    while len(out) < limit:
        pid = parent.get(pid)
        if not pid or pid in seen:
            break
        seen.add(pid)
        out.append(pid)
    return out
