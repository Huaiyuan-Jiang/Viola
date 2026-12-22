"""What the host itself observed about a job: which files changed, which images the model opened."""
import base64
import ctypes
import fnmatch
import hashlib
import itertools
import json
import os
import re
import shutil
import stat
import sys
import threading
import time
from itertools import takewhile
from pathlib import Path

from .. import events, old_folders

# The window's key for its receipts, made in memory by the window (shell/user_wrote.cjs); core/__init__.py took it out of the environment
WINDOW_KEY = getattr(sys.modules.get(__name__.split('.')[0]), 'WINDOW_KEY', '') or ''

CAP, LIMIT_S, AFTER_STOP, FILES = 2000, 5, 1, 100_000   # changed paths kept per job; the longest a look at the folder may hold the user up,
# and once stop is pressed; files one walk keeps at most (what bounds its memory, and baseline.json where the folder cannot be watched)
WATCHES = {}             # record -> Watch, for the jobs this process is watching for
BY_TIME = '删掉的文件，以及改名、挪进来或复制进来但修改时间还是旧的文件，都查不到'   # what a look by time written cannot see
UNREAD = '读不了'          # the look of a file that is there but cannot be looked at (no permission, an odd name)
REPARSE = 0x400          # FILE_ATTRIBUTE_REPARSE_POINT: a junction, a link or another stand-in for something elsewhere (Windows)

START = r"(?:[A-Za-z]:[\\/]|\.\.(?=[\\/\s'\";|&)]|$)|~(?=[\\/]))" if os.name == 'nt' else r"(?:/(?=\w)|\.\.(?=[/\s'\";|&)]|$)|~(?=/))"
UP = r"[\\/]\.\.(?=[\\/\s'\";|&)]|$)" if os.name == 'nt' else r"/\.\.(?=[/\s'\";|&)]|$)"   # a `..` further in, as in sub/../../x
NAMED = re.compile(rf"""(['"])((?:{START}|(?=[^'"\n]*?{UP}))[^'"\n]*)\1|(?<![\w$%{{.:\\/)*?,-])((?:{START}|(?=[^\s'"|;<>,()*?`]*?{UP}))[^\s'"|;<>,()*?`]*)""")   # a path a command spells out, quoted or not
VARS = re.compile(r'\$\{?env:(\w+)\}?|%(\w+)%|\$\{?(HOME)\b\}?', re.I)   # what a shell fills in from the environment; PowerShell's own $PWD and the like are not that
ANY_VARS = re.compile(VARS.pattern + r'|\$\{?([A-Za-z_]\w*)\}?|!([A-Za-z_]\w*)!', re.I)   # for the fence, Git Bash's $APPDATA and ${USERPROFILE} too, and cmd /v:on's !APPDATA!: a name the environment lacks stays as it is
QUIET = events.load(Path(__file__).with_name('不算外面.json'))[os.name]   # system, program and cache folders: nobody's material
LOUD_WRITES = ('%LOCALAPPDATA%/Programs', '%LOCALAPPDATA%/Microsoft/WindowsApps') if os.name == 'nt' else ()   # quiet, but the user's own and on PATH: a member writing a
# a program's .cmd shim there is told
HEREDOC = re.compile(r"(?<!<)<<-?[ \t]*(['\"]?)([A-Za-z_][\w.-]*)\1|@(['\"])[ \t]*(?=\r?\n)")   # a script handed in with the command: bash <<EOF, PowerShell @' '@
WRITES = re.compile(r'(?i)(?:^|\s)cat\b[^|]*>|(?:^|[\s|])(?:tee|Set-Content|Add-Content|Out-File)\b')   # a command that puts the script it is handed into a file
RUNS = re.compile(r'(?i)\|(?![ \t]*(?:tee|Set-Content|Add-Content|Out-File)\b)|(?:^|[\s(/\\])(?:python[\w.]*|py|node|deno|bun|ruby|perl|php|(?:ba|z|da|k)?sh|pwsh|powershell|cmd|iex|invoke-expression|eval|source|exec|xargs)(?:\.exe)?(?=[\s;&|)]|$)')
CD = re.compile(r"""(?:^|(?<=[;&|(\n{]))[ \t]*(?:cd|chdir|pushd|popd|Set-Location|Push-Location|Pop-Location|sl)\b[ \t]*(?:/d[ \t]+|-(?:Literal)?Path[ \t]+)?("[^"\n]*"|'[^'\n]*'|[^\s;&|()<>]*)""", re.I)


def _bodies(text):
    """[(start, end, inert)]: the scripts handed in with the command (a heredoc, a PowerShell here-string), each up to the line that closes it.
    inert: the command around it only writes it into a file. Any other (run by python, a shell, iex, ...) and one never closed is command text."""
    out, after, cut = [], 0, lambda s: re.split(r'&&|\|\||;', s)
    for m in (m for m in HEREDOC.finditer(text) if '\n' in text[m.end():] and not any(s <= m.start() < e for s, e, _ in out)):
        nl = text.index('\n', m.end())
        close = re.compile(rf'^[ \t]*{re.escape(m.group(2) or m.group(3) + "@")}' + r'[ \t]*\r?$' * bool(m.group(2)), re.M).search(text, max(nl + 1, after))
        if not close:
            continue
        cmd = cut(text[text.rfind('\n', 0, m.start()) + 1:m.start()])[-1] + cut(text[m.end():nl])[0] + cut(text[close.end():(text + '\n').index('\n', close.end())])[0]
        out.append((max(nl + 1, after), close.start(), bool(WRITES.search(cmd)) and not RUNS.search(cmd)))
        after = close.end()
    return out


def _spelled(work, text, base, end=()):
    """Paths a command spells out (as relkey gives them), each read from the folder the command is in at that point: a `cd` outside quotes to a
    folder that is there moves it until the bracket it is in closes; one the shell may not run (in quotes or a script, to no such folder) puts it
    back to `base`, and a `|`, `||` or `&` right after a cd to where it was. Relative paths in a script only written into a file are not read.
    `end` (a list) gets the folder it is in when it is done."""
    bodies = _bodies(text)
    inert, shell = [(s, e) for s, e, i in bodies if i], [(s, e) for s, e, i in bodies if not i]
    within = lambda at, spans: any(s <= at < e for s, e in spans)
    level, quote, tick, marks, skip = [1] * (len(text) + 1), '', False, [], False   # level: inside quotes, `...` or a script (a cd there is not sure)
    for i, ch in enumerate(text):
        if skip or within(i, inert):   # skip: the quote after a backslash inside "..."
            skip = False
            continue
        if quote:
            quote, skip = ('' if ch == quote else quote), ch == '\\' and quote == '"' and text[i + 1:i + 2] == '"'
        elif ch in '\'"`':
            quote, tick = (ch if ch in '\'"' else ''), tick != (ch == '`')
        elif ch in '();\n' or text[i:i + 2] == '&&':   # brackets open and close a scope; `;`, a new line and `&&` let what came before stand
            marks.append((i, ch if ch in '()' else 'stand', None))
        elif ch == '|' or (ch == '&' and text[i + 1:i + 2] not in '&>' and text[i - 1:i] not in ('&', '>')):   # a pipe, `||`, a job in the background
            marks.append((i, 'unsure', None))
        level[i] = 1 if quote or tick or within(i, shell) else 0
    for m in (m for m in CD.finditer(text) if not within(m.start(), inert)):   # `popd`, `cd -`, `cd $X` name no folder that is there: not sure either
        arg, sure = m.group(1).strip('\'"'), not level[m.start() + len(m.group(0)) - len(m.group(0).lstrip())]
        marks.append((m.end(), 'cd', arg if sure and arg else None))
    marks += [(m.start(), 'path', m) for m in NAMED.finditer(text)]
    out, here, back, outer = [], base, None, []   # back: where the shell was before a cd nothing let stand yet; outer: the folder outside each open bracket
    for at, kind, what in sorted(marks, key=lambda x: (x[0], ('path', 'cd').index(x[1]) if x[1] in ('path', 'cd') else 2)):
        if kind == 'path':
            raw = os.path.expanduser(what.group(2) or what.group(3))
            full = os.path.normpath(os.path.join(here, raw))
            if within(at, inert) and not os.path.isabs(raw) or what.group(3) and _cut(work, full, text, what.end()) and not os.path.exists(full):   # cut at a space, the shell touches the part before it if it is there
                continue
            if os.path.exists(full) or os.path.isdir(os.path.dirname(full)):   # a mistyped path names nothing
                out.append(relkey(work, full))
            continue
        if kind != 'cd':
            if kind == '(':
                outer.append(here)
            here, back = outer.pop() if kind == ')' and outer else back if kind == 'unsure' and back else here, None
            continue
        target, back = os.path.normpath(os.path.join(here, os.path.expanduser(what))) if what else base, here
        if _cut(work, target, text, at):
            here = base
        elif os.path.isdir(target):
            out.append(relkey(work, target))   # also a way out NAMED cannot see the start of, like sub/../.. (base itself is dropped later)
            here = target
        else:
            here = base
    end.append(here) if isinstance(end, list) else None
    return out


def _cut(work, full, text, end):
    """An unquoted path that stopped at a space where the command goes on spelling the project folder (新项目 1): the folder's own, never outside."""
    root, full = os.path.normpath(work).replace('\\', '/'), full.replace('\\', '/')
    rest, after = root[len(full):], text[end:end + len(root) - len(full) + 1].replace('\\', '/')
    return root.casefold().startswith(full.casefold()) and rest[:1] == ' ' and after[:len(rest)].casefold() == rest.casefold() and not after[len(rest):].strip('/\'" ;|&)')


def relkey(work, path):
    """One spelling per file: relative to the workdir when inside it, forward slashes, case-folded."""
    p = Path(path) if os.path.isabs(str(path)) else Path(work) / str(path)
    full, root = os.path.normpath(p).replace('\\', '/'), os.path.normpath(work).replace('\\', '/')
    if full.casefold().startswith(root.casefold() + '/'):
        full = full[len(root) + 1:]
    return full.casefold()


def sha(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


def ident(work, rel):
    """Which file a path names right now, to tell later whether it still is that file. None: no such file (one gone while looked at too); False: the
    path leads out of the folder; UNREAD: it cannot be looked at. One look, so nothing that goes meanwhile breaks it."""
    try:
        st = not os.path.isabs(relkey(work, rel)) and (Path(work) / rel).stat()
    except (OSError, ValueError) as error:   # a name the system refuses (* ? " < > | on Windows, a NUL) is no file: never what a sentence points at
        return None if isinstance(error, (FileNotFoundError, NotADirectoryError, ValueError)) or getattr(error, 'winerror', None) == 123 else UNREAD
    return st and [st.st_ino, st.st_size, st.st_mtime_ns]


def long(path):
    """The spelling under which Windows takes any name as it is (ending in a dot or a space, or past 260 characters)."""
    full = str(path) if os.path.isabs(path) else os.path.join(os.getcwd(), path)   # abspath would drop a trailing dot or space
    return '\\\\?\\' + full if os.name == 'nt' and not full.startswith('\\\\') else full


def why(error):
    return '查的时候已经不在了' if isinstance(error, FileNotFoundError) else '没有权限读' if isinstance(error, PermissionError) else error.strerror or type(error).__name__


def plain_dir(st):
    """From a stat that did not follow links: a real folder to go into, not a link or a junction. Python 3.11 has no is_junction."""
    return stat.S_ISDIR(st.st_mode) and not getattr(st, 'st_file_attributes', 0) & REPARSE


def linked(path):
    """A link or a junction (any reparse point), told from a stat that did not follow it, on every Python; False for what is not there."""
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & REPARSE)


def leads_out(path, root):
    """`path` is a link or a junction that the system resolves to somewhere outside `root`."""
    return linked(path) and not Path(path).resolve().is_relative_to(Path(root).resolve())


class Until:
    """When a look at the folder ends: LIMIT_S from now, or `after` seconds once `stop()` says so. One for all the walks of one look."""
    def __init__(self, stop=None, after=AFTER_STOP):
        self.end, self.stop, self.after, self.why = time.time() + LIMIT_S, stop, after, '时间到了'

    def over(self):   # '' while there is time, else why not
        if self.stop and self.why == '时间到了' and self.stop():
            self.end, self.why = min(self.end, time.time() + self.after), '按了停'
        return self.why if time.time() >= self.end else ''   # at once when `after` is 0


def walk(work, skip=(), since=None, until=None, name='项目文件夹本身'):
    """(files, missed, left): files is {relative path: [size, mtime_ns]}, with `since` only those written since then (seconds); missed says in plain words
    what it could not see, or is ''; left: the folders it did not get through. What vanishes mid-walk, may not be read or has an odd name is passed over
    and said. A link is an entry of its own, not followed. It stops when `until` is over, also inside a folder, or with FILES files kept, never more.
    What else it holds: the folders still to look into (names only, at most as many as the folders in the project) and three of what it missed."""
    out, root, stack, skip, missed, more, end = {}, long(work), [''], {s.casefold() for s in skip}, [], 0, ''
    over = lambda: (until and until.over()) or (len(out) >= FILES and f'记满了 {FILES} 个文件') or ''   # why it has to stop now, or ''

    def miss(where, error):   # three are said by name, the rest only counted
        nonlocal more
        more += len(missed) >= 3
        missed.extend([f'{where}（{why(error)}）'] if len(missed) < 3 else [])
    while stack and not (end := over()):
        rel = stack.pop()
        try:
            with os.scandir(os.path.join(root, rel.replace('/', os.sep))) as listing:   # on Windows the listing already carries size and time
                for n, entry in enumerate(listing, 1):
                    if (not n % 256 or len(out) >= FILES) and (end := over()):   # the clock now and then, the count every time
                        stack.append(rel)   # not through this one either
                        break
                    sub = f'{rel}/{entry.name}' if rel else entry.name
                    try:
                        st = entry.stat(follow_symlinks=False)   # on Windows from the listing, no extra call
                        if plain_dir(st):
                            stack += [sub] if sub.casefold() not in skip else []
                        elif since is None or st.st_mtime >= since:
                            out[sub] = [st.st_size, st.st_mtime_ns]
                    except OSError as error:
                        miss(sub, error)
        except OSError as error:
            miss(rel or name, error)
    missed += [f'另有 {more} 处'] if more else []
    if end:
        names = '、'.join(rel or name for rel in sorted(stack)[:3]) + (' 等' if len(stack) > 3 else '')
        missed.append(f'{end}，{len(stack)} 个文件夹没查完（{names}），里面新建、改过、删掉的文件都看不到')
    return out, '；'.join(missed), sorted(stack)


class Watch:
    """The project folder watched from the start of a job (Windows), so that what changed is known at the end without a walk. `lost`: why it missed
    some; it stops listening then, and what changed is found by time written. Once CAP files are kept it stops too: nothing past that would be listed."""
    BUFFER = 1 << 16
    AT = {True: dict(attributes=56, size=80, name=84), False: dict(size=8, name=12)}   # where one record holds these (extended form, plain form); the next record's offset is at 0, the action at 4

    def __init__(self, work, skip):
        self.work, self.skip, self.first, self.lost, self.handle, self.thread = Path(work), [s.casefold() + '/' for s in skip], {}, None, None, None
        self.at = self.work / skip[0] if skip and (self.work / skip[0]).is_dir() else self.work   # where it makes the change it waits to see, see settle
        self.mark, self.marked = None, threading.Event()
        if os.name == 'nt':
            k = self.k = ctypes.WinDLL('kernel32', use_last_error=True)
            k.CreateFileW.restype = ctypes.c_void_p
            handle = k.CreateFileW(long(work), 0x1, 0x7, None, 3, 0x02000000, None)   # list the folder; let anyone read, write, rename or delete in it
            if handle not in (None, ctypes.c_void_p(-1).value) and getattr(k, 'ReadDirectoryChangesExW', None):
                self.handle, self.thread = handle, threading.Thread(target=self.listen, daemon=True)
                self.thread.start()

    def listen(self):
        buf, got, ex = ctypes.create_string_buffer(self.BUFFER), ctypes.c_ulong(), True   # ex: the form that says whether what went was a folder
        while self.handle and not self.lost:
            asked = (ctypes.c_void_p(self.handle), buf, len(buf), True, 0x5B, ctypes.byref(got), None, None)
            if not (self.k.ReadDirectoryChangesExW(*asked, 2) if ex else self.k.ReadDirectoryChangesW(*asked)):
                if not (ex and ctypes.get_last_error() == 1):   # 1: that form is not there, as on a network share; the plain one is
                    break
                ex = False
                continue
            if not got.value:   # more changes than the buffer holds: which ones is lost
                self.lost = '同一时间改动太多，软件没跟上'
            raw, at = buf.raw[:got.value], 0   # one copy for the whole batch
            where = self.AT[ex]
            while raw:
                number = lambda i: int.from_bytes(raw[at + i:at + i + 4], 'little')   # one 4-byte number of this record
                step, start = number(0), at + where['name']
                folder = bool(number(where['attributes']) & 0x10) if ex else None   # 0x10: a folder; the plain form does not say
                self.take(raw[start:start + number(where['size'])].decode('utf-16-le').replace('\\', '/'), number(4), folder)
                if not step:
                    break
                at += step
        if self.handle and not self.lost:   # the folder itself went away, or the system gave up on it
            self.lost = '软件盯着项目文件夹时出了错（文件夹可能被移走、删掉，或者在不支持盯改动的网络盘上）'

    def take(self, rel, action, folder):   # one change: what happened to it first (1, 5: added); a folder? (None: cannot tell)
        if rel == self.mark:
            self.marked.set()
        elif any((rel.casefold() + '/').startswith(s) for s in self.skip):
            pass
        elif rel in self.first or len(self.first) < CAP:
            self.first.setdefault(rel, (action, folder))
        else:
            self.lost = f'改动太多，软件记满 {CAP} 个文件以后没再盯'

    def settle(self, until):
        """Whether every change made before now has reached the watch: it makes a change of its own and waits to see it, as changes come in order."""
        if self.lost or not (self.handle and self.thread.is_alive()):
            return False
        path = self.at / f'.settled-{os.urandom(4).hex()}'
        self.mark = path.relative_to(self.work).as_posix()   # two at once: the first misses its mark and says it could not tell
        self.marked.clear()
        try:
            path.write_bytes(b'')
            path.unlink()
        except OSError:
            return False
        give_up = time.time() + max(0, until.end - time.time()) / 2   # half the time at most: the look by time written may need the rest
        while not self.marked.wait(0.05):
            if until.over() or time.time() > give_up or not self.thread.is_alive():
                return False
        return True

    def stop(self):
        handle, self.handle = self.handle, None
        if handle:
            if self.thread.is_alive():   # it may be waiting on the system for the next change: wake it
                thread = self.k.OpenThread(0x1, False, self.thread.native_id)
                while self.thread.is_alive():   # until it has left: a cancel sent just before it got back to the system finds nothing, and closing the folder would then wait for its next change
                    self.k.CancelSynchronousIo(thread), self.thread.join(0.01)
                self.k.CloseHandle(thread)
            self.k.CloseHandle(ctypes.c_void_p(handle))

    def changed(self, until):
        """(files made, altered or deleted since the start, first seen first; what it could not see). Not a file that came and went; a folder moved in
        by its files, as far as time allows; a link by its own name only; a folder deleted or moved away said by its name, its files cannot be known."""
        out, missed, gone = {}, [], []
        for rel, (action, folder) in list(self.first.items()):   # the watch adds to it meanwhile
            path = long(self.work / rel)
            try:
                st = os.lstat(path)
            except OSError:
                st = None
            there = st is not None
            if there and plain_dir(st):
                if action in (1, 5):   # added: only its files say what is new
                    found, gap, _ = walk(path, until=until, name=f'{rel} 本身')
                    out.update(dict.fromkeys(f'{rel}/{inner}' for inner in found))
                    missed += [f'放进来的文件夹 {rel} 里：{gap}'] if gap else []
            elif there or action not in (1, 5):   # added and gone again: not there before either
                if there or not folder:   # a folder gone is no file of the job's
                    out[rel] = None
                gone += [(rel, folder)] if not there and folder is not False else []
        folders, unclear = [r for r, f in gone if f], [r for r, f in gone if f is None]
        for names, said in ((folders, '文件夹 {}被删掉或移走了'), (unclear, '{}被删掉或移走了，这里看不出原来是文件还是文件夹（网络盘上常这样）')):
            if names:
                listed = '、'.join(names[:3]) + (f' 等 {len(names)} 个' if len(names) > 3 else '')
                missed.append(said.format(listed) + '，里面原来有哪些文件，只知道软件看着被删的那些')
        return list(out), '；'.join(missed)


def watch(work, record, skip, earlier=None, stop=None):
    """Start watching for the job in `record`; start.json says since when, what the job it carries on (one that waited for an answer) changed, and what
    is said whatever comes later: what changed in the wait, not counted (a file of that job too, once not as it left it), and what a look by time misses. Without a watch a walk stands in."""
    key, before, until = Path(record).as_posix(), earlier and Path(earlier).as_posix(), Until(stop, after=0)
    start = dict(since=os.stat(Path(record) / 'job.json').st_mtime, carried=[], said=[])   # file times run on a coarser clock than time.time()
    if earlier:
        found, old = events.load(Path(earlier) / 'watched.json', {}), WATCHES.pop(before, None)
        start['carried'], start['said'] = found.get('changed', []), [found.get('unseen')]
        if old and old.settle(until):   # the desk lived on and watched the wait too (settle says no once the watch missed some): known, not found by time
            (files, missed), by_time = old.changed(until), ''
        else:
            since = os.stat(Path(earlier) / 'watched.json').st_mtime if found else start['since']
            files, missed, _ = walk(work, skip, since=since, until=until)   # the user's, or left running by the AI
            by_time = f'等答复的那段时间是按修改时间查的，{BY_TIME}'
        if old:
            old.stop()
        mine, kept = set(start['carried']), found.get('idents', {})
        now = {r: ident(work, r) for r in takewhile(lambda r: not until.over(), [r for r in start['carried'] if r in kept])}   # as far as time and a stop allow
        unread = {r for r, look in now.items() if look == UNREAD or (kept[r] == UNREAD and look is not None)}
        again = [r for r, look in now.items() if look != kept[r] and r not in unread]   # altered, deleted or put back since that job's last look
        cut = [r for r in start['carried'] if r not in now]
        why = '，'.join(filter(None, [until.over(), '上一段收尾时没来得及记下它们的样子' if set(cut) - kept.keys() else '']))
        for names, said in (([r for r in files if r not in mine], '等答复的那段时间里有 {} 个文件被改过（{}），分不清是谁改的（人改的，还是 AI 留在后台的程序改的），没算进改动的文件里'),
                            (again, '上一段改过的文件里有 {} 个在等答复的那段时间里又被改过或删掉了（{}），分不清是谁动的，照旧列在改动的文件里，但现在的样子不一定是 AI 留下的'),
                            (unread, '上一段改过的文件里有 {} 个读不了现在的样子（{}），等答复的那段时间里有没有又被动过，不知道'),
                            (cut, '上一段改过的文件里有 {} 个没比现在的样子（{}），' + why + '，等答复的那段时间里有没有又被动过，不知道')):
            start['said'].append(said.format(len(names), '、'.join(sorted(names)[:3]) + (' 等' if len(names) > 3 else '')) if names else '')
        start['said'] += [by_time, missed and f'那段时间的改动没查完：{missed}']
    w = WATCHES[key] = Watch(work, skip)
    if w.handle is None:
        del WATCHES[key]
        found, missed, _ = walk(work, skip, until=until)
        if not missed:
            events.save(Path(record) / 'baseline.json', found)
    events.save(Path(record) / 'start.json', dict(start, stopped=until.why == '按了停'))   # stopped: why the walk standing in for a watch may have kept nothing


def unwatch(*records, work=None):
    """Stop watching for these jobs, or for every job in `work` (a desk that ends)."""
    for key in [k for k, w in WATCHES.items() if k in {Path(r).as_posix() for r in records} or (work and w.work == Path(work))]:
        WATCHES.pop(key).stop()


def _arguments(values):
    """Quote each path for the file report. A shell switch can introduce a script with several paths."""
    words = []
    script = False
    for value in map(str, values):
        word = VARS.sub(_var, value)
        if not script and (match := re.fullmatch(r'(--?[\w-]+=)?([^"\n]+)', word)):
            option, path = match.groups('')
            if os.path.isabs(path) or re.match(START, path) or re.search(UP, path):
                word = f'{option}"{path.replace(os.sep, "/")}"'
        words.append(word)
        script = value.lower() in ('-c', '-lc', '-ic', '-command', '/c', '/k')
    return ' '.join(words)


def _mentioned(args, shell):
    command = args.get('command')
    for key, value in args.items():
        if shell and key in ('cwd', 'workdir', 'path', 'file_path') and isinstance(value, str):
            value = [value]
        elif key == 'title' and isinstance(command, list) and isinstance(value, str):
            # The display title can repeat the command without its argument boundaries.
            value = value.removesuffix(' '.join(map(str, command)))
        yield _arguments(value) if isinstance(value, list) else VARS.sub(_var, str(value))


def elsewhere(work, record, own=(), keeps=False):
    """Places outside the project folder this job touched, as far as its tool calls spell them out: [dict(how, path, quiet)]. how: 'wrote' or 'read' with
    a file tool, 'named' in a command or a tool the software does not know (reading and writing look alike there). quiet: on the QUIET list, this Python's, or the base's `own`.
    keeps: the base's shell stays in the folder a command ends in, inside the project, for its next one (e.g. cd ../.. from .creator/scratch)."""
    log, here = events.read(record), relkey(work, '.')
    zone = [relkey(work, os.path.expandvars(os.path.expanduser(folder))) for folder in [*QUIET, sys.prefix, sys.base_prefix, *own]]
    loud = [relkey(work, os.path.expandvars(folder)) for folder in LOUD_WRITES]   # quiet to read or name, never to write
    found = {(e['how'], e['path']): dict(how=e['how'], path=e['path'], quiet=e['quiet']) for e in log if e['kind'] == 'outside'}   # by a teammate, or earlier in the same work
    folder = str(work)
    for e in [e for e in log if e['kind'] == 'tool']:
        how = 'wrote' if e.get('canon') == 'write' else 'read' if e.get('canon') in ('read', 'read_image') else 'named'
        args = e.get('args', {})
        said = list(_mentioned(args, e.get('canon') == 'shell')) if how == 'named' else []   # a file tool is given a path and a file's text
        start = next((str(v) for k, v in args.items() if k in ('workdir', 'cwd') and isinstance(v, str) and os.path.isabs(v)), folder if e.get('canon') == 'shell' else str(work))
        whole = [v for v in said if e.get('canon') != 'shell' and 'command' not in args and re.fullmatch(rf'(?:{START}|(?=.*?{UP})).*', v)]   # what a tool (no shell) is given as a path is one path, spaces and all
        named = [relkey(work, f) for f in (os.path.normpath(os.path.join(start, os.path.expanduser(v))) for v in whole) if os.path.exists(f) or os.path.isdir(os.path.dirname(f))]
        named += _spelled(work, ' '.join(v for v in said if v not in whole), start, end := [])   # each relative path read from the folder the command is in by then
        if keeps and e.get('canon') == 'shell':   # left outside the project, the harness puts it back at the project
            folder = end[0] if relkey(work, end[0]) == here or not os.path.isabs(relkey(work, end[0])) else str(work)
        for kind, path in [h for h in [(how, e.get('path') or ''), *(('named', p) for p in named)] if os.path.isabs(h[1]) and h[1] != here]:
            inside = lambda places: any((path + '/').startswith(z.rstrip('/') + '/') for z in places)   # noqa: E731
            found[kind, path] = dict(how=kind, path=path, quiet=inside(zone) and not (kind == 'wrote' and inside(loud)))
    return list(found.values())


def _place(text):
    """One spelling of a place for the fence: `~` filled in, forward slashes, no slash at the end but a root's, case-folded on Windows."""
    full = os.path.normpath(os.path.expanduser(text)).replace('\\', '/').rstrip('/') or '/'
    full += '/' if re.fullmatch(r'[^/]:', full) else ''   # D: alone is that drive's root too
    return full.casefold() if os.name == 'nt' else full


def _words(text):
    """The words of a command; a quoted part is one word when it starts like a path, else its own words (bash -c "find D:/ ...")."""
    for m in WORD.finditer(text):
        part = m.group(1) if m.group(1) is not None else m.group(2)
        yield from [m.group(3)] if part is None else [part] if re.match(r'[A-Za-z]:|[~/\\%$]', part) else _words(part)


def _short(path):
    """Windows' short (8.3) spelling of a place that exists, else ''."""
    if os.name != 'nt' or not Path(path).exists():
        return ''
    buf = ctypes.create_unicode_buffer(1024)
    return buf.value if ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, 1024) else ''


GUARDED = re.compile(r'反馈设置\.json|shell-settings\.json|低完整性[^/\s"\']*\.json|偏好文件夹\.json|不用问(?:的事)?\.md|插件密钥|发布账号\.json|外部工具(?:_放行|_项目开关)?\.json|飞书/+允许名单\.json|发布台账|备选ai\.json|remote_secrets|prefs_folder|creator_user_dir'
                     r'|appdata/+roaming/+(?:小薇|创作者interface)|appdata/+local/+(?:小薇|创作者interface)/+窗口|appdata/+roaming/+creator-shell|/创作者偏好|创作者偏好/|key_helper|transcribe_key|mcp_launch|import_mcp|read_(?:chunked_)?secret|\.creator/+project\.json'
                     r'|(?:^|[/\s"\'])\.\w+/+(?:settings[^/\s"\']*\.json|config\.toml)|(?:^|[/\s"\'])hooks\.json'
                     r'|onboard_host|tools[./]+onboard(?!\w)|程序位置\.json|找程序记录\.json|允许的线路\.json', re.I)   # also the software's own key readers and the project's settings, whose tool switches a member could turn back on;
# the guide's backend and the core's connecting entry, and what they keep (a program the user picked, where programs were looked for, own keys
# agreed to): a member called them to have its own program taken for the user's and to agree to a metered key;
# the switch that runs members at low integrity and its record; a harness's own settings in a dot folder (.x/settings.local.json, .x/config.toml, hooks.json): one in the project turned the hook off


# The built-in browser's logins (shell/browser/host.cjs: the window folder's Partitions; Chromium's names inside):
# its names count by a path
# sign or quoted alone, in a sentence they are words. Matching by wording cannot catch everything; the real fence is the isolation (lowbox.py)
STORE = re.compile(r'''/(?:partitions|local state)(?=[/'"`\s]|$)|(?:^|[\s'"`])(?:partitions|local state)/|['"`](?:partitions|local state)['"`]|network\s*[/'"`,+][/'"`\s,+]*cookies|(?:小薇|创作者interface)\s*[/'"`,+][/'"`\s,+]*窗口|creator_user_data''', re.I)
ENV_CALL = re.compile(r'''(\$?\{\s*)?(?:os\.environ\[\s*\\?['"](\w+)\\?['"]\s*\]|os\.(?:environ\.get|getenv)\(\s*\\?['"](\w+)\\?['"][^)]*\)|process\.env(?:\.(\w+)|\[\s*\\?['"](\w+)\\?['"]\s*\])|\[(?:system\.)?environment\]::getenvironmentvariable\(\s*\\?['"](\w+)\\?['"][^)]*\))(?(1)\s*\})''', re.I)


def _env_call(m):
    """A script's read of an environment variable (os.environ['X'], process.env.X) that gives a path, as the quoted text it gives (bare inside {…}), so the path joined to it reads whole."""
    name = next(g for g in m.groups()[1:] if g)
    return (v if m.group(1) else "'" + v + "'") if os.path.isabs(v := os.environ.get(name, '')) else m.group(0)


def _wild(said):
    """A wildcard path in `said` that can reach the browser's logins: one at the software's own folder or below matching the way to Partitions."""
    for word in (w for w in _words(said) if re.search(r'[*?\[]', w) and os.path.isabs(os.path.expanduser(w))):
        parts = _place(word).split('/')
        for home in shell_dirs():
            want = _place(str(home / 'Partitions')).split('/')
            if len(parts) >= len(want) - 2 and all(fnmatch.fnmatchcase(t, g) for t, g in zip(want, parts)) and not (len(parts) == len(want) - 2 and parts[-1] == '*'):
                return word
    return None


DEEP = re.compile(r"""(?:^|[\s'"`])(?:/s|/e|/mir|-r(?!\s+\d)|-recurse)(?=$|[\s'"`])|robocopy|xcopy|\btar\s|compress-archive|\b(?:zip|7z)\s|\bfind\s+(?!/[a-z]\s|"[^"/:]*")|\bcp\s+-\w*[ra]|/\*\*|\*\*/""")   # a command that goes down through folders
WALKS = re.compile(r"""\b(?:os\.walk|walk(?:sync)?|copytree|make_archive|i?glob|rglob|readdir(?:sync)?)\(""")   # a script's own call that may
ASKED = re.compile(r"""(?:-(?:i?name|filter|include)\s+|(?:endswith|rglob)\(\s*|==\s*)['"`*/]*(?:cookies|partitions)(?=$|[\s'"`)/,;])""")


MOVES = re.compile(r"""(?:^|[\s("'`])(?:cd|chdir|pushd|set-location|sl)(?=[\s(])|\bchdir\(""")   # the commands after it start there
GIVEN_TO = re.compile(r"""(?:^|(?P<set>\bset\s+"?)|[\s"'({,;])(?P<ps>\$(?:script:|global:)?)?(?P<name>[^\W\d]\w*)(?:\s*:\s*[\w.\[\]| ]{1,60}?)?\s*(?P<more>[-+*/.%]|\|\||\?\?)?=(?![=>])""")   # a name given something, or something more
BOUND = re.compile(r"""\bfor(?:each)?\b\s*\(?\s*(?:const\s|let\s|var\s)?\s*([$\w,\s\[\]()]{1,200}?)\s(?:in|of)\s|\b(?:def|function|param)\b\s*[\w:-]*\s*\(([^()]{0,400})|\blambda\s+([\w,\s*]{0,200}):|\(?([\w$,\s]{1,200})\)?\s*=>|\bas\s+(\w+)""")   # names a loop or a function holds for itself from there on
FULL = re.compile(r"""(?:^|[\s'"`(=,])(?:[a-z]:|~)/""")   # a place of its own, wherever the command stands
COPIES = re.compile(r"""\b(robocopy|xcopy|copy-item|cpi|cp|compress-archive|tar|zip|7z)\s""")   # what they write to is named beside what they read
LOOKS = re.compile(r"""\b(?:dir|ls|gci|get-childitem|find|fd|where|where\.exe|tree|rg|e?grep|findstr|select-string|sls|forfiles|attrib|icacls|del|erase|rd|rmdir|rm|ri|remove-item|move-item|mv)\b(?!["'\w.]*\()""")   # commands that go through folders
FED = re.compile(r"""\b(?:get-childitem|gci|ls|dir|find|copy-item|cpi|robocopy|tar|compress-archive|xargs)\b(?!\()|\$_|\{\}""")   # goes on from what the command before the | gave it
AT = '[\ue000-\ue01f]'   # one letter stands for each place above the window's folder: a path with spaces in it stays one word, and what is joined to it is seen
JOINS = re.compile(rf"""(?:\b(?:\w+\.)*(?:join|resolve|(?:pure)?(?:windows)?path)\(\s*['"]?({AT})['"]?\s*(?=,)|({AT})(['"]?\)*)\.joinpath\()""")   # os.path.join(a, …), Path(a, …), Path(a).joinpath(…)
SLASH = re.compile(rf"""({AT})(['"]?\)*)((?:\s*/\s*['"][^'"]*['"]|\s*/\s+[^\W\d][\w.]*|(?<=[)\w])/[^\W\d][\w.]*(?=[)\s./,]|$))+)""")   # Path(a) / 'b' / c; never dir a /s
ONTO = re.compile(rf"""({AT})(?:['"]?\s*\+\s*(?:['"]([^'"]*)['"]|[^\W\d][\w.]*)|(/[^\s'"`),;|&<>]+))""")   # a + '/b', $a/b
CHILD = re.compile(rf"""\bjoin-path\s+(?:-path\s+)?['"(]*({AT})['")]*\s+(?:-childpath\s+)?(?:['"]([^'"]*)['"]|([^\s'"|;)]+))""")
SAME = re.compile(r"""\.(?:resolve|absolute|expanduser|as_posix|tostring)\(\)|\b(?:os\.path\.\w+|os\.fspath|path\.(?:resolve|normalize)|(?:pathlib\.)?(?:pure)?(?:windows|posix)?path|str|string|new|resolve-path)\b(?=\s*[('"\ue000-\ue01f])""")   # says the same place another way


def _exact(value):
    """The letter of the place `value` is, when it is that and nothing else ('' when anything is joined to it, chosen from it or done with it)."""
    bare = re.sub(r"""\s+(?:or\b|\?\?|\#).*$""", '', SAME.sub('', value), flags=re.S)
    bare = re.sub(r"""\br(?=['"])|['"`()\s;:{}\[\]]""", '', bare)
    return bare if re.fullmatch(AT, bare) else ''


def _upto(text, at, most=2000):
    """`text` from there to the comma or bracket that ends the argument or the value."""
    depth, end, quote = 0, at, ''
    while end < min(len(text), at + most):
        c = text[end]
        if quote:
            quote = '' if c == quote else quote
        elif c in '\'"' and c in text[end + 1:at + most]:
            quote = c
        elif c in '([{':
            depth += 1
        elif c in ')]}':
            if not depth:
                break
            depth -= 1
        elif c == ',' and not depth:
            break
        end += 1
    return text[at:end]


def _whole_lines(text):
    """`text` with a line that goes on (a bracket not closed, a sign for it at the end, the next one starting with / or a dot) made one with the next."""
    out, depth, joined = [], 0, 0
    for line in text.split('\n'):
        if out and joined < 40 and (depth > 0 or re.search(r'(?:\s/|[\^`])\s*$', out[-1]) or re.match(r'\s*(?:/\s|\.\w)', line)):
            out[-1], joined = out[-1] + ' ' + line.strip(), joined + 1
        else:
            out.append(line)
            depth = joined = 0
        bare = re.sub(r"""'[^']*'|"[^"]*\"""", '', line)
        depth = max(0, depth + sum(map(bare.count, '([')) - sum(map(bare.count, ')]')))
    return '\n'.join(out)


def _owner(text, at):
    """The expression a method is called on, read back from its dot: (Path(a) / 'b c').rglob, Path(a).joinpath('b').rglob, p.rglob."""
    j, least = at, max(0, at - 2000)
    while j > least:
        c = text[j - 1]
        if c in ')]':
            depth, j = 1, j - 1
            while j > least and depth:
                j -= 1
                depth += (text[j] in ')]') - (text[j] in '([')
        elif c in '\'"':
            j = max(least, text.rfind(c, least, j - 1))
        elif c.isalnum() or c in '_.$' or re.match(AT, c):
            j -= 1
        else:
            break
    return text[j:at]


def _goes_down(step):
    """(whether one step searches downward, where from as written): what a script's own call is given, or what a shell command reads (not what it writes to)."""
    out, deep = [], False
    for m in WALKS.finditer(step):
        first = _upto(step, m.end())
        on = _owner(step, m.start() - 1) if step[m.start() - 1:m.start()] == '.' else ''
        if m.group(0) == 'rglob(':
            out.append(on)
        elif 'glob' in m.group(0) or 'readdir' in m.group(0):
            if re.search(r'\*\*|recursive\s*[:=]\s*true', step[m.end():m.end() + 2000].split(')')[0] + first):
                out += [first, on]
        elif m.group(0) == 'make_archive(':
            rest = step[m.end():m.end() + 2000].split(',')
            out += rest[2:3]
        else:
            out.append(first)
    if out or not DEEP.search(step):
        return bool(out), out
    text = re.sub(r"""\d?>+\s*(?:"[^"]*"|'[^']*'|\S+)""", ' ', step)   # the list it writes
    if not (m := COPIES.search(text)):
        return True, [text[m.end():]] if (m := LOOKS.search(text)) else [text] if re.match(r'\s*[^\s\'"]*\*\*', text) else []   # a search tool's own pattern and folder
    name, rest = m.group(1), re.sub(r"""['",\[\]]""", ' ', text[m.end():])
    if name == 'tar':
        return True, [] if re.match(r"""\s*-?\w*x""", rest) else [re.sub(r"""^\s*-?\w*f\s+\S+|\s-\w*f\s+\S+|--file[=\s]\S+""", ' ', rest)]
    words = [w for w in re.sub(r'-destinationpath\s+\S+|-destination\s+\S+', ' ', rest).split() if not re.fullmatch(r'-\S+|/\w+(?::\S*)?', w)]
    if name in ('zip', '7z'):
        return True, [' '.join(words[1 + (name == '7z'):])]   # the pack comes first
    return True, [' '.join(words[:-1] or words) if name == 'cp' else words[0] if words else '']


def _on_way(base, pieces):
    """Whether base with these pieces joined to it (None: not written out) is still on the way down to the browser's logins, or below there."""
    known = '/'.join(pieces[:pieces.index(None)] if None in pieces else pieces).strip('/')
    first = known.split('**')[0].strip('/')   # what every folder below is looked for from
    if not first:
        return bool(known) or None not in pieces   # joined to a name nobody can read here: the user's own as likely as not
    full = _place(base + '/' + first).split('/')
    wants = [_place(str(d / 'Partitions')).split('/') for d in shell_dirs()]
    return len(full) < len(base.split('/')) or any(all(fnmatch.fnmatchcase(w, g) for w, g in zip(want, full)) for want in wants)


def _join(text, bases):
    """`text` with every place and what is joined to it made one: the place's letter while still on the way to the logins, else the path as it comes to be."""
    def one(sign, pieces, tail=''):
        return (sign if _on_way(bases[sign], pieces) else '/'.join([bases[sign], *(x.strip('/') if x is not None else '_' for x in pieces)])) + tail
    said = lambda words: [w[1:-1] if len(w) > 1 and w[0] == w[-1] and w[0] in '\'"' else None for w in words]   # noqa: E731
    text = re.sub(rf'\$?\{{({AT})\}}|\$\(({AT})\)', lambda m: m.group(1) or m.group(2), text)
    for _ in range(5):
        was, at = text, 0
        while m := JOINS.search(text, at):
            depth, end = 1, m.end()
            while end < min(len(text), m.end() + 2000) and depth:
                depth += {'(': 1, ')': -1}.get(text[end], 0)
                end += 1
            words = [w.strip() for w in text[m.end():end - (not depth)].split(',') if w.strip()]
            text = text[:m.start()] + one(m.group(1) or m.group(2), said(words), m.group(3) or '') + text[end:]
            at = max(0, m.start() - 200)
        text = SLASH.sub(lambda m: one(m.group(1), said(re.findall(r"""['"][^'"]*['"]|[^\s/'"]+""", m.group(3))), m.group(2)), text)
        text = CHILD.sub(lambda m: one(m.group(1), [m.group(2) if m.group(2) is not None else None if m.group(3).startswith('$') else m.group(3)]), text)
        text = ONTO.sub(lambda m: one(m.group(1), [m.group(2) or m.group(3)]), text)
        if text == was:
            break
    return text


def _login_reach(said, here=None):
    """What in `said` goes down through folders to the browser's logins without naming the window's folder, else None. From a place above that
    folder any such search counts; a relative one only when it may start there (`here` unknown or above it, or moved to in a step before):
    in the project, a folder called cookies or a part*.mp4 is the user's own. Step by step: a place only printed or written to is no search,
    and one with some other folder joined to it (the user's fonts, another program's drafts) is that folder."""
    home = _place(str(Path.home())) + '/'
    above = sorted({p for d in shell_dirs() for p in (_place(str(up)) for up in list(d.parents)[:3]) if not p.endswith('/') and not home.startswith(p + '/')})
    bases = {chr(0xe000 + n): p for n, p in enumerate(above)}
    spots = {sign: re.compile(re.escape(p) + r"""(?:(?:/\**)+(?:cookies|partitions)?)?(?=$|[\s'"`)\],;|&}])""") for sign, p in bases.items()}
    moved, kept, down = '', {}, False   # kept: a name -> (the place it holds and nothing else, how it is written where it is used)
    for step in re.split(r'&&|\|\||[;\n]|(?<![<>&])&(?!&)', _whole_lines(re.sub(AT, ' ', said))):
        fed = ''
        for part in step.split('|'):
            for sign, spot in spots.items():
                part = spot.sub(sign, part)
            if kept:
                for m in BOUND.finditer(part):
                    for name in re.findall(r'(?:^|[,\s$\[(])\$?([^\W\d]\w*)', next(g for g in m.groups() if g is not None)):
                        kept.pop(name, None)
            if kept:   # a name stands for the place kept in it
                given = {m.start('name') for m in GIVEN_TO.finditer(part)}
                ways = dict(set=r'%({})%|!({})!', ps=r'\$({})(?!\w)|\$\{{({})\}}', script=r"""\$\{{({})\}}|\$({})(?!\w)|(?<![\w./$%!'"-])({})(?!\w)""")
                names = {w: '|'.join(re.escape(k) for k, v in kept.items() if v[1] == w) for w in ways}
                part = re.sub('|'.join(ways[w].replace('{}', n) .replace('{{', '{').replace('}}', '}') for w, n in names.items() if n),
                              lambda m: m.group(0) if m.start(m.lastindex) in given else kept[m.group(m.lastindex)][0], part)
            part = _join(part, bases)
            signs, goes_on = re.findall(AT, part), None
            deep, starts = _goes_down(part)
            down = down or deep
            for start in starts:
                if hit := _exact(start) or next((x for x in signs if re.search(rf"""(?:^|[\s'"]){x}(?=$|[\s'"])""", start)), '') * ('(' not in start):
                    return bases[hit]
                below = re.fullmatch(r"""\s*['"]?([^'"\s*?()]+)['"]?\s*""", start) or re.match(r"""\s*['"]?([^-/'"\s*?][^'"\s*?]*)""", start) if 'gci' in part or 'get-childitem' in part else re.fullmatch(r"""\s*['"]?([^'"\s*?()]+)['"]?\s*""", start)
                if moved and below and not _on_way(bases[moved], [below.group(1)]):
                    continue   # some other folder below the place moved to
                if (moved or fed) and not FULL.search(start):
                    goes_on = bool(FED.search(part)) if goes_on is None else goes_on
                    if hit := moved or fed * goes_on:
                        return bases[hit]
            for m in GIVEN_TO.finditer(part):
                kept.pop(m.group('name'), None)
                if not m.group('more') and len(kept) < 200 and (sign := _exact(_upto(part, m.end()))):
                    kept[m.group('name')] = sign, 'set' if m.group('set') else 'ps' if m.group('ps') else 'script'
            fed = signs[0] if signs else fed
            if re.search(r'\b(?:popd|pop-location)\b', part):
                moved = ''
            elif MOVES.search(part):   # the last place moved to; a folder below it is another place
                into = re.sub(r"""['"()]""", ' ', part[MOVES.search(part).end():]).split()
                into = next((w for w in into if not re.fullmatch(r'/d|-\w+', w)), '')
                moved = signs[0] if signs else '' if FULL.search(part) or moved and into and not _on_way(bases[moved], [into]) else moved
    if here and not moved and not any((_place(str(d)) + '/').startswith(_place(str(here)).rstrip('/') + '/') for d in shell_dirs()):
        return None
    if down and (m := ASKED.search(said)) or (m := re.search(r"""\.rglob\(['\"`]?(?:cookies|partitions)""", said)):
        return m.group(0)
    for word in (w for w in re.split(r"""[\s'"`(),;|&<>=\[\]{}]+""", said) if '*' in w or '?' in w):
        parts = [(i, re.sub(r'[*?]', '', p), p) for i, p in enumerate(word.split('/'))]
        fits = {n: [(i, '*' in p and len(bare) > 4) for i, bare, p in parts if bare and fnmatch.fnmatchcase(n, p)] for n in ('partitions', 'cookies')}
        if any(a + 2 <= b for a, _ in fits['partitions'] for b, _ in fits['cookies']) or down and any(near for n in fits.values() for _, near in n):
            return word
    return None


def _plain(text):
    text = re.sub(r'''\\?['"]\s*\+\s*\\?['"]''', '', ENV_CALL.sub(_env_call, text))   # '<folder>' + "/小薇" is one path, whichever quotes
    text = re.sub(r'/+', '/', ANY_VARS.sub(_var, text).replace('\\', '/'))
    while (shorter := re.sub(r'/\.(?=/)|(?<=/)[^/\s"\']+/\.\.(?=/)', '', text).replace('//', '/')) != text:   # .creator/./project.json, a/../b
        text = shorter
    return text.casefold()


def _var(m):
    name = m.group(1) or m.group(2) or (m.group(4) if m.re.groups > 3 else None) or (m.group(5) if m.re.groups > 4 else None) or ''
    if name == '_':
        return m.group(0)   # PowerShell's $_, whatever a unix shell keeps under that name
    return os.environ.get(name, os.path.expanduser('~') if m.group(3) else m.group(0))


def _strings(value):
    """Every piece of text in a tool call's arguments, however deep (an MCP call nests its path in params)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in _strings(v)]
    return []


def guarded_places():
    """The folders only the user changes, as places (what guarded() looks for by name): the software's user folder and the preference folders."""
    user = events._user_folder()
    places = [user, user.parent / old_folders.OLD, Path.home() / 'Documents' / '创作者偏好']   # the earlier name's folder: what is left there moves into the new one
    got = events.peek(user / '偏好文件夹.json', {})
    if isinstance(got, dict) and isinstance(got.get('folder'), str):
        places.append(Path(got['folder']))
    return places + shell_dirs()   # and the window's own settings: its feedback setting runs a command it names


SHELL_ONLY = ('反馈设置.json', 'shell-settings.json')   # in the window's own folder: a setting that runs a command, the window's settings


def shell_dirs():
    """Where the window's userData is or may be (shell/main.cjs): CREATOR_USER_DATA when given; else %LOCALAPPDATA%/小薇/窗口, where it
    moved (under %APPDATA%/creator-shell, a name like nothing else of the software, a user's clean-up missed it), and
    %APPDATA%/creator-shell, used while it could not be moved, and the same folder under the earlier product name while a part of it
    could not be moved yet (core/old_folders.py). All are the user's: a member that made the new one first could put a command
    there for the window to run."""
    if os.environ.get('CREATOR_USER_DATA'):
        return [Path(os.environ['CREATOR_USER_DATA'])]
    old = Path(os.environ.get('APPDATA') or Path.home() / '.config') / 'creator-shell'
    local = Path(os.environ['LOCALAPPDATA']) if os.environ.get('LOCALAPPDATA') else None
    return [local / old_folders.NEW / '窗口', old, local / old_folders.OLD / '窗口'] if local else [old]


def shell_dir():
    """The window's userData now: the new place once it is there, the old one while only that is."""
    places = shell_dirs()
    return next((p for p in places if p.is_dir()), places[0])


SEAL_FILE, SEAL_ALL, SEAL_COUNT = 2 * 2 ** 20, 32 * 2 ** 20, 50_000   # the most of one file and of all kept to put back; of what one place lists
ASIDE, ASIDE_KEEP = '未生效的改动', 10   # in the user's folder: what the last few put-backs took away or wrote over, never removed outright
PREF_TEXT, PREF_DEPTH = ('.md', '.txt', '.json'), 4   # in a preference folder only what the software reads there: text, three folders down
LEFT = re.compile(r'\.(?:lock|tmp)$', re.I)   # another writer's lock or half-written file: never taken away
USER_ONLY = re.compile(r'^(?:偏好文件夹\.json|备选ai\.json|外部工具[^/]*\.json|已装技能\.json|设置里选的规矩\.json|parallelism\.json|界面\.json|交片核对\.json|通用规矩\.md|默认项目\.json|生成预算\.json'
                       r'|approved_checks\.json|remote_secrets[^/]*|插件密钥/.+|飞书/.+|创作者偏好/.+|低完整性[^/]*\.json'
                       r'|程序位置\.json|找程序记录\.json|允许的线路\.json)$', re.I)   # in the user's folder: what only the user sets
BOOKS = re.compile(r'^(?:发布台账|生成台账|定时|答复|信箱|运行|后期验收|素材位置|统计|watchdog|未生效的改动)(?:/|$)', re.I)   # the software's own records: never put back
# (putting them back undid money spent or publications counted: a member tripped the fence to clear the day's limits); a member
# writing them is for the plugins' own checks and the system to stop, not for this
SEAL_LOCK, PUT_BACKS = threading.RLock(), itertools.count(1)   # one put-back at a time in this process; each its own folder aside
WROTE, WATCHED, PUTTING, HOOKED, WRITTEN, REMOVED = {}, (), threading.local(), [], {}, {}   # WRITTEN: place -> (when, digest) the software's own writer left there (wrote)   # place (plain) -> when this process last wrote, made or removed it (an audit hook); the folders that is noted for


def _plain_path(path):
    try:
        return os.path.normcase(os.path.abspath(os.fspath(path)))
    except (TypeError, ValueError):
        return None


def _noted(event, args):
    """sys.addaudithook: what this process itself writes in the sealed folders (the desk, the plugins it runs, the window's bridge, the user's
    answers it takes in) is the software's doing; a member's commands run in other processes and never pass here. It never raises: an
    error in an audit hook would fail the open() or rename that called it, anywhere in this process."""
    try:
        _note(event, args)
    except Exception:   # noqa: BLE001
        pass


def _note(event, args):
    watched = WATCHED   # a tuple, only ever replaced whole: another thread sealing meanwhile changes nothing under this loop
    if not watched or getattr(PUTTING, 'on', False):   # the put-back's own writes are no one's change
        return
    if event == 'open':
        mode, flags = args[1], args[2] if len(args) > 2 else 0
        if not (isinstance(mode, str) and set('wax+') & set(mode) or not isinstance(mode, str) and isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)):
            return
        paths = args[:1]
    elif event in ('os.remove', 'os.rmdir', 'os.mkdir', 'os.chmod', 'shutil.rmtree', 'os.truncate'):
        paths = args[:1]
    elif event in ('os.rename', 'shutil.copyfile', 'shutil.move'):
        paths = args[:2]
    else:
        return
    for path in paths:
        if isinstance(path, (str, os.PathLike)) and (plain := _plain_path(path)) and any(plain.startswith(w) for w in watched):
            WROTE[plain] = (time.monotonic(), time.time())   # the wall clock too: a file changed after this write is not this write
            if event in ('os.remove', 'shutil.rmtree', 'os.rmdir') or event in ('os.rename', 'shutil.move') and path is paths[0]:
                REMOVED[plain] = WROTE[plain][0]   # taken away by this process (moved from, or removed)


class Sealed(dict):
    """seal()'s answer: places [(folder, whole)], kept {file: bytes or None (too big)}, sigs {file: (size, mtime, read-only)}, links
    {link: where it leads}, partial (places too big to seal), t (when, on this process's clock)."""
    __hash__, __eq__ = object.__hash__, object.__eq__   # one turn's seal, told from another's by itself


def _jumps(path, st=None):
    """A symbolic link or a Windows junction itself (not followed): the put-back never goes through one."""
    try:
        st = st or os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, 'st_reparse_tag', 0) == 0xA0000003


def _mine(place, path, whole):
    """A file this seal watches: in the user's folder (whole) only what the user alone sets, never the software's books; in a preference
    folder the text the software reads there; in the window's own folder its settings only."""
    if _shell(place):
        return Path(path).relative_to(place).as_posix() in SHELL_ONLY
    if not whole:
        return path.lower().endswith(PREF_TEXT)
    rel = Path(path).relative_to(place).as_posix()
    return not BOOKS.match(rel) and bool(USER_ONLY.match(rel) or GUARDED.search(rel))


def _shell(place):
    return any(os.path.normcase(str(place)) == os.path.normcase(str(p)) for p in shell_dirs())


def _listing(place, whole):
    """({file: sig}, [links]) under place, never through a link or a junction; the files are the ones _mine() says. The files are None past
    SEAL_COUNT entries (a folder this big is not sealed: nothing there is taken away or put back)."""
    files, links, todo, seen = {}, [], [(place, 1)], 0
    if _shell(place):   # its two settings only, never its caches
        for name in SHELL_ONLY:
            try:
                st = os.lstat(Path(place) / name)
            except OSError:
                continue
            (links.append(str(Path(place) / name)) if _jumps(str(Path(place) / name), st) else
             files.__setitem__(str(Path(place) / name), (st.st_size, st.st_mtime_ns, not st.st_mode & stat.S_IWRITE)))
        return files, links
    while todo:
        folder, depth = todo.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for entry in entries:
            seen += 1
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if _jumps(entry.path, st):
                links.append(entry.path) if whole or depth <= PREF_DEPTH else None
            elif stat.S_ISDIR(st.st_mode):
                if not whole and depth < PREF_DEPTH or whole and not (depth == 1 and (entry.name == ASIDE or BOOKS.match(entry.name))):   # the books are never sealed:
                    # a member filling one with 50,000 files no longer leaves the whole user's folder unsealed
                    todo.append((entry.path, depth + 1))
            elif _mine(place, entry.path, whole):
                files[entry.path] = (st.st_size, st.st_mtime_ns, not st.st_mode & stat.S_IWRITE)
        if seen > SEAL_COUNT and not whole:   # a preference folder may be all of Documents; the user's folder is looked through whatever it holds
            return None, links
    return files, links


def _take(sealed):
    """What the sealed places hold now, into the seal: the small ones kept first."""
    files, links = {}, {}
    for place, whole in sealed['places']:
        got, ways = (None, []) if place in sealed['partial'] else _listing(place, whole)
        sealed['partial'].add(place) if got is None else files.update(got)
        links.update((way, _target(way)) for way in ways)
    kept, size = {}, 0
    for path, sig in sorted(files.items(), key=lambda item: item[1][0]):   # settings and keys before pictures
        data = _read(path, sig, files) if sig[0] <= SEAL_FILE and size + sig[0] <= SEAL_ALL else None
        data = data if data is None or size + len(data) <= SEAL_ALL else None
        kept[path], size = data, size + len(data or b'')
    sealed['kept'], sealed['sigs'], sealed['links'] = kept, files, links


def _read(path, sig, files):
    """A file's bytes as they stand still: one changing while it was read is read again, so a put-back never writes half a file. None when it
    will not stand still or cannot be read."""
    for _ in range(3):
        try:
            data, st = Path(path).read_bytes(), os.stat(path)
        except OSError:
            return None
        if (st.st_size, st.st_mtime_ns) == sig[:2] and len(data) == st.st_size:
            return data
        sig = files[path] = (st.st_size, st.st_mtime_ns, sig[2])
    return None


def _target(link):
    try:
        return os.readlink(link)
    except (OSError, ValueError):
        return None


def seal():
    """What only the user changes holds now, at the start of a member's turn, on every harness (a hook judges the words of a
    call, and judging by wording cannot catch everything): in the user's folder the settings, keys, accounts and grants (never the
    software's books), in the preference folders the text the software reads. The folders as they are now (a member may not move them
    later); a folder that is itself a link or a junction is left out. What this process writes there from now on is noted (_noted).
    What the window writes meanwhile, from processes of its own, is checked by the key this process holds (_vouched)."""
    places, found = {}, guarded_places()
    found = found[:1] + found[2:] if os.environ.get('CREATOR_USER_DIR') else found   # then the default preference folder is in the user's (tools/prefs_folder.py)
    for n, place in enumerate(found):
        places.setdefault(str(place), n == 0)   # one folder named twice: as the user's
    places = list(places.items())
    sealed = Sealed(places=[(p, whole) for p, whole in places if os.path.isdir(p) and not _jumps(p)], kept={}, sigs={}, links={}, partial=set(),
                    aside=str(events._user_folder() / ASIDE), t=time.monotonic())
    SEALS.append(True) if not SEALS else None
    sealed.wall, sealed.vouch = time.time_ns(), WINDOW_KEY or None   # attributes, never items: nothing that shows the seal shows the key
    global WATCHED
    with SEAL_LOCK:
        if not HOOKED:
            sys.addaudithook(_noted)
            HOOKED.append(True)
        WATCHED = tuple(sorted(set(WATCHED) | {p for p in (_plain_path(place) for place, _ in sealed['places']) if p}))
        _take(sealed)
    return sealed


def wrote(path, data=None, removed=False):
    """Called by the software's own writers of what only the user sets (the external tools' switches, the checks the user approves) right
    after writing: what they left there, by its digest, is what the put-back takes for theirs (by content, not by time). data: the
    bytes it means to leave (else read back now), removed: it is taking it away. Also a receipt for the desks at work in other processes
    (the window writes from processes of its own, and a desk's put-back took the user's change for a member's): given data or
    removed, call it before the write itself, so a put-back never falls between the two."""
    try:
        data = None if removed else data if data is not None else Path(path).read_bytes()
        digest = GONE_FILE if removed else hashlib.sha256(data).hexdigest()
    except OSError:   # not there: the writer removed it; there but unreadable: no word on it
        digest = None if os.path.lexists(path) else GONE_FILE
    if digest and digest != GONE_FILE:
        WRITTEN[_plain_path(path)] = (time.monotonic(), digest)
    _receipt(path, digest, data)


RECEIPT_V, GONE_FILE, RECEIPT_KEEP_S, RECEIPT_READ, RECEIPT_MOST = 'creator-user-wrote-2', 'gone', 86400, 400, 64 * 1024
SLACK_NS, SEALS = 5 * 10 ** 9, []   # a receipt this much before the seal still counts (the system clock set back a little); SEALS: this process sealed
MEMBER_ENV = ('CREATOR_SEAT', 'CREATOR_KIT_TOKEN', 'CREATOR_KIT_PASS')   # what the desk puts in every member's environment (tools/acp_seats.py MEMBER_KEYS)


def receipts_dir():
    """In the user's folder, beside the desks' mailbox keys (信箱, one of the software's books: never sealed or put back)."""
    return events._user_folder() / '信箱' / '用户改的'


def receipt_body(nonce, path, digest, t):
    """What a receipt's signature is over; shell/user_wrote.cjs signs the same."""
    return '\n'.join([RECEIPT_V, nonce, path, digest, t]).encode('utf-8')


def _receipt(path, digest, data=None):
    """A receipt that the window wrote `path` (digest of what it left, GONE_FILE if it removed it), signed with WINDOW_KEY: a desk the
    window started, sealed in another process, takes the change for the user's (_vouched). Only a process that holds the key (the window's
    own) leaves one; a member's never does (no key, and the desk takes it out of its own environment before any member starts), nor does a
    desk (SEALS: a plugin a member called runs there, and what it writes is the software's, never the user's). Never raises. What was
    written is kept beside it by its digest (内容/), so a put-back can give the user's version back when something changed it after."""
    if not digest or not WINDOW_KEY or SEALS or any(os.environ.get(name) for name in MEMBER_ENV):
        return
    import hmac
    import secrets
    try:
        nonce, t, plain = secrets.token_hex(8), str(time.time_ns()), _plain_path(path)
        mac = hmac.new(WINDOW_KEY.encode('utf-8'), receipt_body(nonce, plain, digest, t), hashlib.sha256).hexdigest()
        folder = receipts_dir()
        (folder / '内容').mkdir(parents=True, exist_ok=True)
        old = str(time.time_ns() - RECEIPT_KEEP_S * 10 ** 9)
        for stale in folder.glob('*.json'):
            stamp = stale.name.split('-')[0]
            if stamp.isdigit() and (len(stamp), stamp) < (len(old), old):
                stale.unlink(missing_ok=True)
        for stale in (folder / '内容').iterdir():
            stale.unlink(missing_ok=True) if stale.stat().st_mtime < time.time() - RECEIPT_KEEP_S else None
        if data is not None and len(data) <= SEAL_FILE and not (folder / '内容' / digest).is_file():
            (spare := folder / '内容' / f'{digest}.{os.getpid()}.tmp').write_bytes(data)
            os.replace(spare, folder / '内容' / digest)
        events.save(folder / f'{t}-{nonce}.json', dict(v=RECEIPT_V, nonce=nonce, path=plain, digest=digest, t=t, mac=mac))   # a temporary file, then a rename
    except Exception:   # noqa: BLE001 - the write itself is done; a receipt not left only means it may be put back, as before
        pass


def _vouched(sealed):
    """{place (plain): digest or GONE_FILE}: what the newest receipt since this seal, signed with the key this desk holds in memory, says
    the window left there. Its time must be after the seal (one from an earlier turn is no word on this one) and only the newest per file
    counts. Read afresh at each put-back. A desk with no key (not started by the window: headless, the timer) believes none."""
    import hmac
    key = getattr(sealed, 'vouch', None)
    if not key:
        return {}
    try:
        files = sorted((f for f in receipts_dir().glob('*.json') if f.name.split('-')[0].isdigit()), key=lambda f: (len(f.name), f.name), reverse=True)
    except OSError:
        return {}
    newest = {}
    for file in files[:RECEIPT_READ]:   # a member filling the folder only pushes the user's own out: put back, as before
        try:
            if _jumps(str(file)) or file.stat().st_size > RECEIPT_MOST:
                continue
            got = events.peek(file)
            nonce, place, digest, t, mac = (str(got.get(k) or '') for k in ('nonce', 'path', 'digest', 't', 'mac'))
        except (OSError, AttributeError):
            continue
        if not (t.isdigit() and int(t) >= sealed.wall - SLACK_NS and nonce and place and digest and mac):
            continue
        if hmac.compare_digest(mac, hmac.new(key.encode('utf-8'), receipt_body(nonce, place, digest, t), hashlib.sha256).hexdigest()):
            plain = _plain_path(place)
            if plain and int(t) >= newest.get(plain, (0, ''))[0]:
                newest[plain] = (int(t), digest)
    return {plain: digest for plain, (_, digest) in newest.items()}


def _by_receipt(sealed, path):
    """The newest receipt since the seal says the software left exactly what is there now (or removed what is gone)."""
    digest = getattr(sealed, 'vouched', {}).get(_plain_path(path))
    if not digest:
        return False
    if digest == GONE_FILE:
        return not os.path.lexists(path)
    try:
        return not _jumps(path) and os.path.isfile(path) and hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest
    except OSError:
        return False


def _ours(sealed, path):
    """This process wrote, made or removed it since the seal, and nothing changed it after that write: the software's own doing (or the
    user's, through the software). A file the software wrote once this turn and a member changed later is the member's. Where the
    writer said what it left (wrote), the content decides; else the time. Or the
    software wrote it in another process (the window) and left a receipt this desk can check (_by_receipt)."""
    if _by_receipt(sealed, path):
        return True
    when, digest = WRITTEN.get(_plain_path(path), (-1, ''))
    if when >= sealed['t'] and os.path.lexists(path):
        try:
            return hashlib.sha256(Path(path).read_bytes()).hexdigest() == digest
        except OSError:
            return False
    when, wall = WROTE.get(_plain_path(path), (-1, 0))   # gone, or no writer said what it left: did this process do it, and nothing after
    if when < sealed['t']:
        return False
    try:
        return os.lstat(path).st_mtime <= wall + 0.005   # written no later than this write: a process started after it takes longer than that
    except OSError:   # gone: this process's removal only if its last touch was a removal (a member deleting what the software wrote is not)
        return REMOVED.get(_plain_path(path), -1) >= when


def _links(path):
    out, todo = [], [path]
    while todo:
        try:
            entries = list(os.scandir(todo.pop()))
        except OSError:
            continue
        out += [e.path for e in entries if _jumps(e.path)]
        todo += [e.path for e in entries if not _jumps(e.path) and e.is_dir(follow_symlinks=False)]
    return out


def _gone(path):
    """A link or junction itself, never what it leads to."""
    os.rmdir(path) if os.path.isdir(path) else os.unlink(path)


def _aside(path, place, into, keep=False):
    """Move what stands at path into the put-back's own folder, at its place there (keep: copy it, the file is written over next); a link or a
    junction is only removed (nothing of anyone's is in one, and what it leads to is never touched). Nothing is removed outright."""
    if _jumps(path):
        return _gone(path)
    dest = Path(into()) / Path(place).name / Path(path).relative_to(place)
    while os.path.lexists(dest):
        dest = dest.with_name('_' + dest.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if keep:
        return shutil.copyfile(path, dest)
    if os.path.isdir(path):
        for inner in _links(path):   # the aside never holds a way out
            _gone(inner)
    try:
        os.replace(path, dest)   # a rename on the same drive: nothing lost should it be cut short
    except OSError as error:
        if getattr(error, 'winerror', None) != 17 and error.errno != 18:   # another drive (a preference folder on D:)
            raise
        shutil.copytree(path, dest) if os.path.isdir(path) else shutil.copyfile(path, dest)
        shutil.rmtree(path, onerror=lambda f, at, _: (os.chmod(at, stat.S_IWRITE), f(at))) if os.path.isdir(path) else (os.chmod(path, stat.S_IWRITE), os.remove(path))
    return dest


def _set_aside(sealed, path, place, into, keep=False, now=None):
    """_aside, and for a file what it held then, by digest, so the user can have it back from the window (restorable)."""
    try:
        st = now or os.lstat(path)
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest() if stat.S_ISREG(st.st_mode) and st.st_size <= SEAL_FILE and not _jumps(path, st) else None
    except OSError:
        digest = None
    dest = _aside(path, place, into, keep)
    if digest and dest:
        sealed.__dict__.setdefault('moved', {})[_plain_path(path)] = [Path(dest).relative_to(into()).as_posix(), digest, *_lost(sealed, path)]


def _lost(sealed, path):
    """When the window wrote this file since the seal and something changed it after: ['over'] if the user's version was given back
    (_users), ['lost'] if it could not be. Either way what was set aside is not the user's and is never offered back as theirs (put_back.py)."""
    return [] if _plain_path(path) not in getattr(sealed, 'vouched', {}) else ['over'] if _users(sealed, path) is not None else ['lost']


def _users(sealed, path):
    """What the newest receipt since the seal says the user left at path: its bytes (kept beside the receipts, checked against the signed
    digest), GONE_FILE if the user removed it, None when there is no such receipt or the bytes are not there whole."""
    digest = getattr(sealed, 'vouched', {}).get(_plain_path(path))
    if digest in (None, GONE_FILE):
        return digest
    try:
        kept = receipts_dir() / '内容' / digest
        data = None if _jumps(str(kept)) or kept.stat().st_size > SEAL_FILE else kept.read_bytes()
    except OSError:
        return None
    return data if data is not None and hashlib.sha256(data).hexdigest() == digest else None


def restorable(sealed):
    """What this put-back set aside or took back, signed with the window's key (seal): 清单.json in its own folder, for the window to offer
    the user one step to have it all back (shell/put_back.py checks the signature and each file's digest first). None without a key."""
    import hmac
    moved = getattr(sealed, 'moved', None)
    if not moved or not getattr(sealed, 'vouch', None):
        return None
    body = dict(v=RECEIPT_V, t=str(time.time_ns()), name=Path(_into(sealed)).name, files=moved)   # its own folder's name: a copy elsewhere is no one's
    mac = hmac.new(sealed.vouch.encode('utf-8'), json.dumps(body, ensure_ascii=False, sort_keys=True).encode('utf-8'), hashlib.sha256).hexdigest()
    events.save(Path(_into(sealed)) / '清单.json', dict(body, mac=mac))
    return Path(sealed['into']).name


def _into(sealed):
    """The put-back's own folder in the user's folder, made the first time it is needed; the oldest beyond ASIDE_KEEP go."""
    if not sealed.get('into'):
        root = Path(sealed['aside'])
        if _jumps(root.parent) or not root.parent.is_dir():
            raise OSError('the user folder is not a folder here')
        if _jumps(root):
            _gone(root)
        elif os.path.lexists(root) and not os.path.isdir(root):
            os.replace(root, root.with_name(f'{ASIDE}.{time.time_ns()}'))
        here = root / f'{time.strftime("%Y%m%d-%H%M%S")}-{os.getpid()}-{next(PUT_BACKS)}'
        here.mkdir(parents=True)
        for old in sorted(p for p in root.iterdir() if p.is_dir() and not _jumps(p))[:-ASIDE_KEEP]:
            shutil.rmtree(old, ignore_errors=True)
        sealed['into'] = str(here)
    return sealed['into']


def _write(path, data, read_only):
    """Old bytes back in one step (a temporary file beside it, then a rename): cut short, the file is either as it was or as it is now."""
    spare = f'{path}.{os.getpid()}.put-back.tmp'
    try:
        Path(spare).write_bytes(data)
        if os.path.lexists(path):
            os.chmod(path, stat.S_IWRITE)
        os.replace(spare, path)
    finally:
        if os.path.lexists(spare):
            os.remove(spare)
    os.chmod(path, stat.S_IREAD) if read_only else None


def unseal(sealed):
    """At the end of every turn, and before a plugin runs (a grant a member wrote is never honoured): put back what only the user changes as
    seal() found it, unless this process itself wrote it since (_ours: the software, or the user through it). A file changed or removed gets its
    old bytes, a file or link that was not there is taken away (a link itself, never what it leads to), a read-only mark or a folder put in a
    file's place does not stop it; only the sealed folders, never the ones a settings file names now. What is taken away or written over is
    moved into 未生效的改动 in the user's folder (a change the user made by hand meanwhile is not lost); one that cannot be moved (held open)
    does not stop the others. (put back, not put back), as places in their folder (user/…); sealed['into'] where the moved ones are."""
    places, kept = [p for p, _ in sealed['places']], sealed['kept']
    back, stuck = [], []
    shown = lambda path: next((f'{Path(pl).name}/{Path(path).relative_to(pl).as_posix()}' for pl in places if Path(path).is_relative_to(pl)), Path(path).name)  # noqa: E731
    into = lambda: _into(sealed)  # noqa: E731
    sealed.vouched = _vouched(sealed)   # what the window wrote meanwhile, by receipts this desk can check
    with SEAL_LOCK:
        PUTTING.on = True
        try:
            sealed.moved = {}
            done = _put_back(sealed, places, kept, back, stuck, shown, into)
            try:
                sealed.restorable = restorable(sealed) if done[0] else None   #
            except OSError:
                sealed.restorable = None
            return done
        finally:
            PUTTING.on = False


def _put_back(sealed, places, kept, back, stuck, shown, into):
    """unseal()'s work, with this process's writes not noted as its own."""
    for place, whole in sealed['places']:
        try:
            if _jumps(place) or not os.path.isdir(place):   # the folder itself swapped for a link, a file or nothing
                _aside(place, place, into) if os.path.lexists(place) else None
                os.makedirs(place, exist_ok=True)
                back.append(Path(place).name)
        except OSError:
            stuck.append(Path(place).name)
            continue
        files, links = (None, []) if place in sealed['partial'] else _listing(place, whole)
        stuck += [Path(place).name] if files is None else []   # too big to have been sealed: said, never passed over in silence
        links = [way for way in links if way not in sealed['links']]   # the user's own links stay (Documents has a few of the system's)
        stuck += [shown(way) for way in sealed['links'] if Path(way).is_relative_to(place) and os.path.lexists(way) and _target(way) != sealed['links'][way]]
        for path in links + sorted(f for f in files or () if f not in kept and not LEFT.search(f) and not _ours(sealed, f)):
            try:
                _set_aside(sealed, path, place, into)
                _write(path, users, False) if isinstance(users := _users(sealed, path), bytes) else None   # the user's, written over by another
                back.append(shown(path))
            except OSError:
                stuck.append(shown(path))
    for path, data in kept.items():
        try:
            now = os.lstat(path) if os.path.lexists(path) else None
            same = now and not _jumps(path, now) and stat.S_ISREG(now.st_mode) and (
                Path(path).read_bytes() == data if data is not None else (now.st_size, now.st_mtime_ns) == sealed['sigs'][path][:2])
            if same or _ours(sealed, path):
                continue
            if data is None:   # too big to have kept: it stays as it is now, said so
                stuck.append(shown(path))
                continue
            place = next(pl for pl in places if Path(path).is_relative_to(pl))
            here = Path(place)
            for part in Path(path).relative_to(place).parts[:-1]:   # nothing on the way may point elsewhere
                here = here / part
                if _jumps(here) or os.path.lexists(here) and not os.path.isdir(here):
                    _aside(str(here), place, into)
                here.mkdir(exist_ok=True)
            users = _users(sealed, path)   # the user changed it through the window, and something after: the user's version, not the seal's
            if now is not None:
                _set_aside(sealed, path, place, into, keep=users != GONE_FILE and not (_jumps(path, now) or stat.S_ISDIR(now.st_mode)), now=now)
            else:   # the user removed it, maybe: taking it away again is what having the change back means
                sealed.__dict__.setdefault('moved', {})[_plain_path(path)] = ['', GONE_FILE, *_lost(sealed, path)]
            _write(path, users, False) if isinstance(users, bytes) else None if users == GONE_FILE else _write(path, data, sealed['sigs'][path][2])
            back.append(shown(path))
        except (OSError, StopIteration):
            stuck.append(shown(path))
    return sorted(set(back)), sorted(set(stuck))


def guarded(args, spared=None):
    """What a member's tool call names of the places only the user changes: the software's user folder, with the
    settings, the plugins' keys and the publishing accounts in it, and the user's preference folder with its grants. Any spelling a command
    may use counts: the path whole or short, %APPDATA%, $env:, ~, the environment variable that names it, a relative way through AppData."""
    said = re.sub(spared, ' ', _plain(' '.join(_strings(args)))) if spared else _plain(' '.join(_strings(args)))   # what it may name, taken out
    if hit := GUARDED.search(said) or STORE.search(said):   # of all it says before anything is looked for
        return hit.group(0)
    if hit := _wild(said):
        return hit
    for value in args.values():
        if isinstance(value, list) and (hit := _wild(_plain(_arguments(value)))):
            return hit
    for place in guarded_places():
        for spelling in {str(place), _short(place)} - {''}:
            if _plain(spelling).rstrip('/') in said:
                return spelling
    return None


def _local(path):
    """A path on this computer's own disk: never a network path (two slashes in front), nor a drive letter mapped to one (a read there can hang
    for 20 s and more, past a harness's hook limit)."""
    if str(path).replace('\\', '/').startswith('//') or not path.is_absolute():
        return False
    try:
        return os.name != 'nt' or ctypes.windll.kernel32.GetDriveTypeW(path.drive + '\\') in (2, 3)   # a removable or fixed disk
    except (AttributeError, OSError):
        return False


def _scripts(names, here):
    """The text of the script files a command names (SCRIPT_MOST at most, from `here` when relative), read aside for SCRIPT_S at most:
    what is not read by then counts as not there, so a slow disk never holds the fence past its hook's time."""
    got = []

    def read():
        for name in names[:SCRIPT_MOST]:
            try:
                path = Path(name) if Path(name).is_absolute() else Path(here or os.getcwd()) / name
                raw = path.read_bytes() if _local(path) and path.is_file() and path.stat().st_size < 1 << 20 else b''
                got.append(raw.decode('utf-16' if b'\x00' in raw[:200] else 'utf-8', 'replace'))   # Windows PowerShell writes UTF-16 by default
            except (OSError, ValueError):
                pass
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    reader.join(SCRIPT_S)
    return '\n' + '\n'.join(list(got))


def spoken(canon, args, here=None):
    """Whether this call makes the computer's own speech say something (so that, with no voice service set up, a member does not
    fall back to reading the narration out with System.Speech): a command, a script file written (a note may name it) or one a command runs, read from
    `here` when its name is relative; joins of quoted pieces, PowerShell's ` and cmd's ^ taken out, -EncodedCommand decoded first."""
    texts = _strings(args)
    if canon not in ('shell', 'write') or canon == 'write' and not SCRIPT.search(' '.join(texts)):
        return False
    said = PATTERN.sub(r'\1_', ' '.join(texts)) if canon == 'shell' else ' '.join(texts)   # what grep is told to look for says nothing
    if canon == 'shell':
        paths = [word for value in args.values() if isinstance(value, list) for word in value
                 if isinstance(word, str) and re.search(EXT + '$', word, re.I)]
        names = paths + [next(filter(None, m)) for m in SCRIPT.findall(said)]
        said += _scripts(list(dict.fromkeys(names)), here)
    for code in ENCODED.findall(said):
        try:
            said += '\n' + base64.b64decode(code).decode('utf-16-le', 'replace')
        except ValueError:
            pass
    return bool(VOICES.search(JOINED.sub('', said)))


def fenced(canon, args, here=None):
    """Why this tool call stops the turn on the spot, or None: it starts a search at a whole drive or a whole user folder (不准扫.json),
    or a command reaches for the credential manager, or the computer's own speech (spoken). Judging by wording cannot catch everything; a file in such a folder is reported afterwards."""
    texts = ' '.join(_strings(args))
    if hit := (guarded(args, r'\.creator/+project\.json' if canon in ('read', 'grep', 'glob') else None)   # settings, keys, accounts
               or (canon != 'write' or any(SCRIPT_NAME.search(t) for t in _strings(args) if len(t) < 400)) and _login_reach(_plain(texts), here)):   # a script file may do it later; other text written only says it
        # and grants: the user's alone, read or written; the project's settings only written (its tool switches): read, as most models do
        # at the start, a turn was stopped for nothing
        return f'它刚才要碰{hit}，这类设置、账号、密钥、个人偏好和免确认清单只有用户本人能在软件里改。软件拦下了，没让它读也没让它改。'   # shown to the user word for word
    if canon == 'shell':
        said = ' '.join(_strings(args))   # command, cmd, argv: whatever a harness calls it (exec_command's cmd went unread)
        if SECRETS.search(said):
            return f'它要去翻系统里存的密码（{SECRETS.search(said).group(0)}）。'
    else:
        said = ' '.join(v for k, v in args.items() if isinstance(v, str) and re.search(r'path|dir|folder|root|cwd|location', k, re.I))
    said = ANY_VARS.sub(_var, said)
    bare = DIVIDED.sub(' ÷', PATTERN.sub(r'\1_', said))   # what grep is told to look for and a division are no place; a place after them still is
    for word in _words(said):
        place, w = _place(re.split(r'[*?\[]', word)[0] or '.'), re.escape(word)
        text = canon == 'shell' and re.fullmatch(r'[A-Za-z]:|~|/', word) and not re.search(GIVEN % w, bare) and not re.search(CALLED % (w, w), bare)   # `D:` alone in a command: a drive only as what something is given, not `lambda m:` or `if b:`
        text = text or canon == 'shell' and re.fullmatch(r'[A-Za-z]:[\\/]+|~[\\/]+', word) and not re.search(w, bare)   # 'D:\\' only as what grep or -Pattern looks for (one in a list of strings is no longer let by)
        bash = os.name == 'nt' and re.fullmatch(r'/[A-Za-z]/?', word) and (word.endswith('/') or re.search(BASH % w, bare))   # Git Bash's /d is drive D:, a /s after dir is not
        if bash or place not in OPEN and not text and (any(p.fullmatch(place) for p in FENCED) or place in {_place(os.path.expanduser('~')), _place(os.environ.get('USERPROFILE') or '~')}):   # the home folder as it is now, too
            return f'它要从 {word} 开始翻找，那是整个盘或整个个人文件夹。'
    return VOICE_WHY if spoken(canon, args, here) else None   # last: a command that also reaches for credentials or a whole drive is told as that


FENCE = events.load(Path(__file__).with_name('不准扫.json'))
SECRETS = re.compile(r'(?<![\w-])(?:%s)(?:\.(?:exe|com|bat|cmd|ps1))?(?![\w-]|\.(?:txt|md|json|csv|log|srt|vtt|png|wav|mp4)\b)' % '|'.join(map(re.escape, FENCE['secrets'])), re.I)
GIVEN = r'''(?:^|[;&|\n(]|[ \t][-/]\w+[ \t]+["'])[ \t]*(?!(?:if|elif|else|while|for(?![ \t]+/)|with|lambda|case|except|def|class|return|print|echo|printf|assert|yield|Write-Host|Write-Output)\b)[\w.-]+(?:[ \t]+[^\s;&|()<>'"=:{}\[\]]+)*?[ \t]+["']?%s(?=["']?(?:[\s;&|)]|$))'''   # a command and its words (flags, globs), then the place
CALLED = r'''\b(?!print\()[\w.]+\([ \t]*(?:[rRbBuU]|[rR][bB]|[bB][rR])?["']%s["']|(?:^|[\s\w])=[ \t]*["']?%s["']?(?=[\s;&|)]|$)'''   # os.walk('D:'), or $d = "D:" handed on later
PATTERN = re.compile(r'''((?:grep|egrep|fgrep|rg|findstr|sed|awk|Select-String|sls)(?:[ \t]+[-/]\S+)*[ \t]+|[ \t]-(?:Pattern|-regexp)[ \t]+)(["'])[^"'\n]*\2''', re.I)   # what a search tool is told to look for, quoted, before any place or after -Pattern (-e alone is node's and perl's code too)
DIVIDED = re.compile(r'''(?<=[\w).\]])[ \t]+/(?=[ \t]+[\w(.])''')   # d / 2 in a script
VOICES = re.compile('|'.join(f'(?:{v})' for v in FENCE['voices']), re.I)
EXT = r'\.(?:ps1|psm1|py|pyw|js|mjs|cjs|ts|vbs|vbe|wsf|jse|bat|cmd|sh|rb|pl|cs)'   # what a script is called (a .txt is the user's words, never read)
SCRIPT_NAME = re.compile(rf'{EXT}\s*$', re.I)   # the file written is a script, not a note that speaks of one
SCRIPT = re.compile(rf'''"([^"\n]+{EXT})"|'([^'\n]+{EXT})'|([^\s"'|;&<>()=,]+{EXT})(?![\w.])''', re.I)
JOINED = re.compile(r'''["']\s*\+\s*["']|`(?=\w)|\^(?=\w)''')   # 'Sys'+'tem.Speech', Sys`tem, Sys^tem
SCRIPT_MOST, SCRIPT_S = 3, 1.5   # script files read for one call, and the seconds they may take altogether
ENCODED = re.compile(r'''(?i)(?:^|\s)[-/]e(?:c|n\w*)?\s+["']?([A-Za-z0-9+/]{16,}={0,2})(?=["']?(?:\s|$))''')   # powershell -EncodedCommand, -enc, -e
VOICE_WHY = '它要用电脑自带的语音合成做旁白，听起来像机器念的，不能当成片配音。'   # shown to the user word for word
VOICE_BACK = ('这是软件发来的，不是新任务：你刚才要用电脑自带的语音合成（系统语音）做旁白，软件拦下了，没有执行。系统语音一听就是机器念的，'
              '换一种写法、换一个本机的语音程序也一样会被拦。旁白只用软件的配音命令 voice 合成（本机念、不花钱，没装就照它说的先 get 本机配音）；'
              '它实在装不上、用不了时不要自己凑，停下来照实告诉用户配音这一步没做成、原因是什么。请用户从两条路里选一条：'
              '一，用户自己录一条旁白放进项目文件夹；二，这一版不要旁白，只留字幕。能问用户就用 ask owner 问这一句、等用户选；'
              '不能问用户就照第二条做，回话第一句说没配旁白和原因。')
VOICE_END = ('它想用电脑自带的语音合成做旁白，听起来像机器念的，软件拦下了，软件自己的配音这次也没做成。'
             '你可以自己录一条旁白放进项目文件夹，或者告诉它这一版不要旁白，只留字幕。')   # shown to the user word for word
BASH = r'''\b(?:find|ls|du|tree|fd|rg|grep)\b[^;&|\n]*?[ \t]%s(?=[ \t]+-|[ \t]*(?:[;&|)\n]|$))'''   # a POSIX tool given /d: Git Bash's drive D:
WORD = re.compile(r'''"([^"]*)"|'([^']*)'|([^\s"'|;&<>(),=`]+)''')   # a quoted part, or a run up to a space or a shell sign
FENCED = [re.compile(re.escape(_place(os.path.expandvars(p))).replace(r'\*', '[^/]+').replace(r'\?', '[a-z]')) for p in FENCE[os.name]]
OPEN = {_place(os.path.expandvars(q)) for q in QUIET}   # the white list wins should a place be on both


def reads(record):
    """{path: sha} of the images the job opened (or a teammate it asked did), or None when its base does not show what it reads."""
    if not events.load(Path(record) / 'job.json')['reads_visible']:
        return None
    log = events.read(record)
    failed = {e.get('id') for e in log if e['kind'] == 'tool_end' and e.get('ok') is False}
    return {e['path']: e.get('sha') for e in log if (e['kind'] == 'tool' and e.get('canon') == 'read_image' and e.get('id') not in failed)
            or e['kind'] == 'seen'}   # 'seen': a teammate asked by this job opened it


def observe(work, record, stop=None):
    """dict(changed, reads, unseen), holding the user up LIMIT_S at most, AFTER_STOP once `stop()` says so. `unseen` says in plain words why `changed`
    may not be all; `changed` keeps CAP paths, what the job's file tool wrote first. Run at every check, it starts from start.json each time."""
    record, until = Path(record), Until(stop)
    job, w = events.load(record / 'job.json'), WATCHES.get(record.as_posix())
    start = events.load(record / 'start.json', dict(since=0, carried=[], said=[]))
    changed, notes = list(start['carried']), list(start['said'])
    if w is not None:
        settled = w.settle(until)
        found, gap = w.changed(until)
        changed, notes = changed + found, notes + [gap]
        if w.lost or not settled:   # what the watch missed, or may not have had yet: found by time written, as far as time allows
            found, gap, _ = walk(work, job['skip'], since=start['since'], until=until)
            changed += sorted(found, key=lambda r: found[r][1])   # first written first
            notes += [f'{w.lost}，那以后的改动只能按修改时间补查，{BY_TIME}' if w.lost else
                      f'软件没能确认最后的改动都已收到，又按修改时间补查了一遍，最后那一下{BY_TIME}', gap]
    elif (record / 'baseline.json').exists():   # walked through at the start, in time: walk again and compare
        base = events.load(record / 'baseline.json')
        now, gap, left = walk(work, job['skip'], until=until)
        unknown = lambda r: any(not f or r.startswith(f + '/') for f in left)   # in a folder it did not get through: gone or not, it cannot tell
        moved = [r for r in now.keys() | base.keys() if base.get(r) != now.get(r) and (r in now or not unknown(r))]   # made, altered or deleted
        changed += sorted(moved, key=lambda r: (now.get(r) or base[r])[1])
        notes.append(gap)
    else:   # neither watched nor walked through in time at the start: found by time written only
        found, gap, _ = walk(work, job['skip'], since=start['since'], until=until)
        changed += sorted(found, key=lambda r: found[r][1])
        notes += [('开工前就按了停，' if start.get('stopped') else '项目文件夹太大或者太慢（比如在网络盘上），开工前') + f'没来得及记下里面的文件，改动只能按修改时间查，{BY_TIME}', gap]
    changed = list(dict.fromkeys(changed))
    total = len(changed) if len(changed) > CAP else None   # the user is told how many there were
    if len(changed) > CAP:   # what the job's file tool wrote stays, then what was seen first
        own = {e['path'] for e in events.read(record) if e['kind'] == 'tool' and e.get('canon') == 'write' and e.get('path')}
        notes.append(f'改动的文件太多：一共看到 {len(changed)} 个，只列了 {CAP} 个，AI 自己写的文件排在前面，其余留的是先改的')
        changed = sorted(changed, key=lambda r: r.casefold() not in own)[:CAP]
    changed, unseen = sorted(changed), '；'.join(dict.fromkeys(n for n in notes if n)) or None
    events.save(record / 'watched.json', dict(changed=changed, unseen=unseen, idents={r: ident(work, r) for r in takewhile(lambda r: not until.over(), changed)}))   # what a job carrying this one on starts from
    return dict(changed=changed, reads=reads(record), unseen=unseen, **({'total': total} if total else {}))


MEDIA = ('.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v', '.mp3', '.wav', '.m4a', '.aac', '.flac', '.srt', '.ass', '.vtt')   # what a finished piece usually is
TRIAL, SCRAP = (re.compile(r'(?:^|[_\-.\s\d~])(?:%s)(?=$|[_\-.\s\d])' % w, re.I) for w in ('test|tmp|temp|probe|chk|enc|debug', 'frames?|work|cache|scratch|rms|scene|crop|diff|sheet|loud(?:ness)?|volume|ebur\\d*|silence'))   # a whole word of how the AI names a trial, or a measurement (never a video's name)
SCRAPPY = lambda p: TRIAL.search(p.stem) or SCRAP.search(p.stem) and p.suffix.lower() not in MEDIA   # noqa: E731
WHOLE = r'(?<![\w.-]){}(?![\w.-])'   # a name as a whole word, never part of a longer one


def tidy(work, top, said, into, record):
    """After a job the user asked for ended well: what the AI made at the top of the user's folder that is surely its own scrap moves to `into`:
    new since the job began (`top`: the names there then; None: nothing moves), named by the job's own tools (a file the user put in meanwhile
    and the AI never touched stays), named as a trial or a measurement by a whole word (SCRAP), never named in the answer (a folder by `name/`,
    `name` in backticks or a link), and no finished piece in it. Returns what moved, for the user to be told."""
    moved, log = [], ' '.join(f'{e.get("path") or ""} {e.get("args")}' for e in events.read(record) if e['kind'] == 'tool')
    for p in [p for p in Path(work).iterdir() if top is not None and p.name not in top and not p.name.startswith('.')]:
        told = re.search(WHOLE.format(re.escape(p.name)) if p.is_file() else rf'(?<![\w.-]){re.escape(p.name)}(?=/|`|\]|\\)', said)
        mine = re.search(WHOLE.format(re.escape(p.name)), log) and (SCRAPPY(p) if p.is_file() else TRIAL.search(p.name) or SCRAP.search(p.name))
        mine = mine or p.is_file() and not p.suffix and p.stat().st_size == 0   # an empty file no tool named: a redirect gone astray (「C」)
        if mine and not told and not (p.is_dir() and any(f.suffix.lower() in MEDIA and not TRIAL.search(f.stem) for f in p.rglob('*'))) and not (Path(into) / p.name).exists():
            try:
                Path(into).mkdir(parents=True, exist_ok=True)
                os.replace(p, Path(into) / p.name)
                moved.append(p.name)
            except OSError:   # in use, say: it stays where it is
                pass
    return moved


def handed(work, changed):
    """The changed files a user is shown with an answer: those still in their folder, outside the software's own, finished pieces first."""
    drafts = lambda c: any((Path(work) / d / n).is_file() for d in list(Path(c).parents)[:-1] for n in ('draft_content.json', 'draft_info.json'))   # noqa: E731
    here = [c for c in changed if not any(part.startswith('.') for part in Path(c).parts) and (Path(work) / c).is_file() and not drafts(c)]   # a CapCut draft's own copies are its folder's, not pieces;
    # nor what sits in a hidden folder anywhere (a stopped export left 导出/.creator-export-…, a hundred pieces listed to the user)
    return sorted(here, key=lambda c: (Path(c).suffix.lower() not in MEDIA, c.count('/'), c))
