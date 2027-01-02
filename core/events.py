"""One append-only event log per job, and one per project for what passes between agents. Everything the UI shows comes from them."""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
if os.name == 'nt':
    import msvcrt
else:
    import fcntl
import time
from pathlib import Path

NAME = 'events.jsonl'
SAVING = threading.Lock()   # two agents may save the same file at the same moment
WRITING = threading.RLock()   # one line at a time into any log of this process: two threads appending at once glued and lost lines
ENDED = {}   # log: its (size, time) just after this process wrote a whole line into it (append_line)
LIVE = {}   # logs this process is writing: decisions read these, so lines a model appends to the file change nothing
# The five endings a person tells apart: a stable code per status (the window acts on it); their words only in WORDS, never looked up.
ENDING = dict(done='done', unfinished='unfinished', stuck='unfinished', cancelled='unfinished', quota='quota', blocked='blocked', waiting='waiting',
              channel='broken', timeout='unfinished', empty='broken', gate_fault='broken', crashed='broken', check_fault='blocked')
WORDS = dict(done='做完', unfinished='没做完', quota='撞额度', blocked='被拦', broken='断了', waiting='在等答复')
GROUP = {status: WORDS[code] for status, code in ENDING.items()}


def emit(record, kind, **fields):
    event, key = dict(t=round(time.time(), 3), kind=kind, **redact(fields, kind.endswith('fault'))), str(Path(record))   # no credential lands in the project
    with WRITING:   # the file and the copy in memory in the same order
        if key not in LIVE:
            LIVE[key] = read(record)   # what earlier hosts wrote
        append_line(Path(record) / NAME, json.dumps(event, ensure_ascii=False))
        LIVE[key].append(event)
    return event


def append_line(path, text):
    """One line added whole, in one write. A file left without its last newline (a write cut off by a crash or a power cut) gets one
    first: what was cut off stays a bad line of its own, skipped by readers, never glued to this one. How it ends is read only when it is not
    as this process's last line left it (size and time): reading a file just written cost 12 to 22 ms a line where a virus scanner looks."""
    with WRITING:
        try:
            now = os.stat(path)
            ended = ENDED.get(str(path)) == (now.st_size, now.st_mtime_ns) or not now.st_size
        except FileNotFoundError:
            ended = True
        if not ended:
            with open(path, 'rb') as f:
                ended = f.seek(-1, os.SEEK_END) is not None and f.read(1) == b'\n'
        with open(path, 'ab') as f:   # appends wherever it stands
            f.write((b'' if ended else b'\n') + (text + '\n').encode('utf-8'))
            f.flush()
            done = os.fstat(f.fileno())
        ENDED[str(path)] = (done.st_size, done.st_mtime_ns)


SKIPPED = set()   # (log, offset) of bad lines already kept aside by this process


def events_of(path, upto=None):
    """[(offset, event)] of a log of one JSON event per line, read from its bytes: a line that is not whole (cut off inside a character,
    half written) or not an event is skipped and kept once in <log>.skipped; it never stops the rest from being read （one byte
    short and the project would not open). A last line without its newline may still be being written: left for the next read."""
    out, offset = [], 0
    with open(path, 'rb') as f:
        data = f.read() if upto is None else f.read(upto)
    for line in data.splitlines(keepends=True):
        if not line.endswith(b'\n'):
            break
        try:
            event = json.loads(line.decode('utf-8'))
            if not isinstance(event, dict) or not isinstance(event.get('kind'), str):
                raise ValueError('not an event')
            out.append((offset, event))
        except (ValueError, RecursionError):   # RecursionError: nested past what json reads, which no event is
            set_aside(path, offset, line)
        offset += len(line)
    return out


def set_aside(path, offset, line):
    if line.strip() and (str(path), offset) not in SKIPPED:
        SKIPPED.add((str(path), offset))
        try:
            with open(str(path) + '.skipped', 'ab') as f:
                f.write(f'{offset}\t'.encode('utf-8') + line.rstrip(b'\r\n') + b'\n')
        except OSError:   # kept aside if it can be; reading goes on either way
            pass


MASK = '[已遮住]'
SECRETS = re.compile(r'\b(?:sk-(?:ant-|proj-)?[A-Za-z0-9_\-]{16,}|AIza[0-9A-Za-z_\-]{30,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|AKIA[0-9A-Z]{16}'
                     r'|xox[abprs]-[A-Za-z0-9\-]{10,}|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{8,}'
                     r'|(?:sk|hf|glpat|npm)_[A-Za-z0-9_\-]{16,}|(?:tvly|xai|glpat)-[A-Za-z0-9_\-]{16,}|(?:cli|oc|ou)_[0-9a-f]{16,})'
                     r'|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)')   # the usual shapes of keys and signed tokens, a private key block whole
SECRET_PAIRS = re.compile(r'(\b(?:proxy-)?authorization\s*[:=]\s*["\']?(?:bearer\s+|basic\s+|token\s+)?)([^\s"\',;]{6,})'   # a header's value
                          r'|(\b(?:set-)?cookie\s*:\s*)([^\r\n]{6,})'   # a cookie header, all of it
                          r'|(["\']?\b[\w.\-]*(?:api[_\-]?key|apikey|access[_\-]?token|refresh[_\-]?token|auth[_\-]?token|token|secret|password|passwd|private[_\-]?key)\b["\']?'
                          r'\s*[:=]\s*["\']?)([^\s"\'&,;)}\]]{6,})', re.I)   # key=value, key: value, "key": "value", ?access_token=… in a URL
CREDENTIAL_ENV = re.compile(r'(?:KEY|TOKEN|SECRET|PASSWORD|PASS|AUTH|CREDENTIALS?)$', re.I)


def redact(value, fault=False):
    """What goes into a record with credentials masked; a fault's traceback also names the home folder as ~."""
    if isinstance(value, dict):
        return {k: redact(v, fault) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v, fault) for v in value]
    if not isinstance(value, str) or len(value) < 6:
        return value
    text = SECRET_PAIRS.sub(lambda m: (m.group(1) or m.group(3) or m.group(5)) + MASK, SECRETS.sub(MASK, value))
    for name, secret in os.environ.items():   # a credential of this machine's, wherever it shows
        if len(secret) >= 8 and CREDENTIAL_ENV.search(name) and secret in text:
            text = text.replace(secret, MASK)
    if fault:
        home = str(Path.home())
        text = text.replace(home, '~').replace(home.replace('\\', '/'), '~').replace(home.replace('\\', '\\\\'), '~')
    return text


def close(record):
    with WRITING:
        LIVE.pop(str(Path(record)), None)


def read(record):
    if (live := LIVE.get(str(Path(record)))) is not None:
        return list(live)
    path = Path(record) / NAME
    return [event for _offset, event in events_of(path)] if path.exists() else []


def patiently(act, tries=100):
    """On Windows a file cannot be replaced while someone has it open, nor opened in the instant it is being replaced. A window
    reads these files every second, so both sides try again for a few seconds instead of failing."""
    for left in range(tries, -1, -1):
        try:
            return act()
        except PermissionError:
            if not left:
                raise
            time.sleep(0.03)


def load(path, default=None):
    try:
        return json.loads(patiently(lambda: Path(path).read_text(encoding='utf-8-sig')))
    except FileNotFoundError:
        return default
    except RecursionError:   # nested thousands deep: not JSON anyone reads, as every caller already says of the rest
        raise ValueError('JSON 一层套一层太深，读不了') from None


def save(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(path) + '.tmp')
    with SAVING:
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        patiently(lambda: os.replace(tmp, path))


def peek(path, default=None):
    """A file another process writes and this one only reads (the heartbeat, the mailbox's requests and answers), as JSON:
    `default` when it is not there, cannot be opened, or is not whole JSON (empty, cut short). Never an error for the reader."""
    try:
        return load(path, default)
    except (OSError, ValueError):
        return default


def meta(path):
    """One job's own file (job.json, card.json, result.json, 检查.json) as a dict: {} when it is missing, cut short or not an object.
    one old job's file cut short by a power cut kept the whole project from opening."""
    got = peek(path, {})
    return got if isinstance(got, dict) else {}


def owner(beat, within=30):
    """The process id in a heartbeat file kept fresh by a host still running, else None (gone, stale, or holding anything but an id).
    True for one that is fresh but some reader holds shut past what patiently waits: alive, its id unread."""
    try:
        pid = load(beat) if time.time() - os.path.getmtime(beat) < within else None
    except PermissionError:
        return True
    except (OSError, ValueError):
        return None
    return pid if type(pid) is int else None


def claim(lock):
    """The one right to run the desk of a project: a file held locked by this process, let go when it closes or the process dies.
    None when another holds it. A file of its own: a lock on the heartbeat would shut out the readers of the heartbeat."""
    Path(lock).parent.mkdir(parents=True, exist_ok=True)
    f = open(lock, 'a+b')
    try:
        f.seek(0)   # appending starts at the end: Windows locks from where the file stands, and let_go unlocks byte 0
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1) if os.name == 'nt' else fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()


def let_go(hold):
    """Give the right back now (only closing it, Windows may let go of it some time later)."""
    if os.name == 'nt':
        hold.seek(0)
        msvcrt.locking(hold.fileno(), msvcrt.LK_UNLCK, 1)
    hold.close()


def alive(beat, within=30):
    """Is the host that owns this heartbeat file still running?"""
    return owner(beat, within) is not None


def last_seq(record, size=8192):
    """The largest seq in a log, read from its end: a project of thousands of jobs opens without reading every job's whole log."""
    try:
        with open(Path(record) / NAME, 'rb') as f:
            whole = f.seek(max(0, f.seek(0, 2) - size)) == 0
            seen = [int(n) for n in re.findall(rb'"seq": (\d+)', f.read())]   # as json.dumps writes it; one found inside a field only makes it larger
    except FileNotFoundError:
        return 0
    return max(seen) if seen else 0 if whole else max((e.get('seq', 0) for e in read(record)), default=0)   # none in its end: the whole log


class Unreadable(ValueError):
    """A text file of the user's the software cannot read: the message names it and says how to fix it, in words the user reads."""


def readable(path, read):
    """What `read` reads from a text file the user may write with any editor (用户偏好.md, 通用规矩.md, 规矩.md); one not in UTF-8 is Unreadable."""
    try:
        return read()
    except UnicodeDecodeError:
        raise Unreadable(f'软件读不了 {Path(path).name}：它不是 UTF-8 编码。用记事本打开它（{path}），点「另存为」，编码选「UTF-8」保存，再说一遍要做什么。') from None


def tail(record, offset=0):
    """The complete lines of a log after a byte offset, straight from the file: ([(offset, event)], next offset)."""
    path, out = Path(record) / NAME, []
    if not path.exists() or path.stat().st_size <= offset:
        return out, offset
    with open(path, 'rb') as f:
        f.seek(offset)
        for line in f:
            if not line.endswith(b'\n'):
                break
            try:
                event = json.loads(line.decode('utf-8'))
                out.append((offset, event)) if isinstance(event, dict) and isinstance(event.get('kind'), str) else set_aside(path, offset, line)
            except (ValueError, RecursionError):   # cut off inside a character, or not JSON: skipped, kept aside (events_of)
                set_aside(path, offset, line)
            offset += len(line)
    return out, offset


# Stable codes the UI shows its screens by (a window acts on these and no others), and the words a person reads.
STATE = {'job.prep': 'starting', 'job.start': 'starting', 'round.start': 'working', 'turn.end': 'checking', 'pushback': 'fixing', 'wait': 'waiting', 'job.end': 'ended'}
TEXT = dict(idle='空闲', starting='准备中', working='在干活', checking='在检查交付', fixing='被打回，在改', waiting='在等答复', ended='结束')
DOING = dict(read_image='在看画面', write='在写文件', read='在读文件', shell='在处理素材')
# What a member says while the software waits for its background job (「正在等后台第 10 号的结果。」 showed an inner message
# number on the cut page). this sentence is fixed: desk.LATER and LATER_WAIT ask for it word for word.
WAIT_SAY = '后台还在处理，收到结果我就接着做，不用你操作。'
OLD_WAIT = re.compile(r'^「?(?:正在)?等后台第\s*\d+\s*号的结果[^」]*」?$')   # the sentence records written before hold
THINK, CHECKING = '在想下一步怎么做', '在检查做好的东西'   # a turn under way with nothing to show yet: never a blank while it works
ASKING = '在请同伴帮忙'   # project.state names whom, when it knows
RUNS = [(r'tool\.py["\s]+later["\s]+\S*anim', '在导出动画视频'), (r'tool\.py["\s]+anim', '在做动画'), (r'tool\.py["\s]+look', '在看画面'), (r'tool\.py["\s]+(ask|wait)', ASKING), (r'tool\.py["\s]+check', '在检查做好的东西'), (r'tool\.py["\s]+material', '在读素材'),
        (r'ffprobe|mediainfo', '在查看视频的信息'), (r'\bwhisper|transcri|\basr\b', '在听讲话的内容'), (r'ffmpeg.*(subtitles=|ass=|drawtext)', '在把字加进画面'),
        (r'ffmpeg.*(volumedetect|ebur128|astats|silencedetect|showwaves|showspectrum|loudnorm=.*print)', '在听声音的大小和起伏'),
        (r'ffmpeg.*(\.jpe?g|\.png|\.bmp|-frames:v|fps=|select=|thumbnail|tile=)', '在从视频里截画面'), (r'ffmpeg', '在剪辑、导出视频')]   # what a command does, in a creator's words


ASIDE = re.compile(r'python|powershell|bash|json|转义|字符串|引号|语法|变量|函数|代码|正则|报错|traceback|syntax|exception|error|`', re.I)   # shell/chat.js codeAside: the same


def aside(text):
    """A member talking to itself about its program (say, a line on how Python read a backslash in a path): one short line on code, never a whole answer."""
    said = str(text or '').strip()
    return '\n' not in said and len(said) <= 80 and bool(ASIDE.search(said))


TOLD = re.compile(r'tool\.py["\s]+tell["\s]+owner\s+(?:--\S+\s+)*(["\'])(.+?)(?<!\\)\1', re.S)


def command_text(command):
    """For display and matching only. Keep an argument with spaces together and leave shell text alone."""
    return subprocess.list2cmdline(list(map(str, command))) if isinstance(command, list) else str(command or '')


def shell_command(e):
    args = e.get('args')
    return command_text(args.get('command')) if e.get('canon') == 'shell' and isinstance(args, dict) else ''


def told_owner(e):
    """What a member's kit call `tell owner "…"` told the user, its first sentence: the progress it reports between steps
    (a long round with one say at its start, its steps told with tell owner, and the line under the dots
    went back to that first say each time a tool ended)."""
    said = shell_command(e)
    m = TOLD.search(said) if 'tell' in said else None
    text = ' '.join(m.group(2).replace('\\"', '"').split()) if m else ''
    return (re.match(r'.+?[。！？!?](?=\s|$|\S)', text) or re.match(r'.*', text)).group(0)[:80] if text else ''


def doing(e):
    """What one tool call is doing, in plain words, and where."""
    said = shell_command(e)
    plain = next((text for sign, text in RUNS if re.search(sign, said, re.I | re.S)), None) if said else None
    return plain or f'{DOING.get(e.get("canon")) or "在处理素材"} {e.get("path") or ""}'.strip()
ACT = dict(read_image='look', write='write', read='read', shell='run')   # what the agent did last, as a code: these, 'tool', 'say', or ''
WRAP = '在收尾，整理做好的文件'   # after its last turn, when there is no delivery to check


def extract_resets_at(data, now=None):
    """Extract a unix reset timestamp generically from a harness limits snapshot dict, or None."""
    if not isinstance(data, dict):
        return None
    now = time.time() if now is None else now
    found = []   # (used up, reset): a window used up blocks on its own, so the latest of those is when work can go on

    def take(obj, top=False):
        if not isinstance(obj, dict):
            return
        for key in ('resetsAt', 'resets_at'):
            val = obj.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                used = obj.get('used_percent') if obj.get('used_percent') is not None else (obj.get('utilization') or 0) * 100
                found.append((top or used >= 100 or obj.get('status') in ('rejected', 'exhausted'), float(val)))

    take(data, top=True)   # a reset the harness gave for the turn itself
    for key in ('primary', 'secondary'):
        take(data.get(key))
    windows = data.get('unifiedWindows')
    if isinstance(windows, dict):
        for win in windows.values():
            take(win)
    if not found:
        return None
    blocking = [t for full, t in found if full and t > now]
    future = [t for _, t in found if t > now]
    return max(blocking) if blocking else min(future) if future else max(t for _, t in found)


def format_reset(resets_at):
    """Human-readable local timestamp for a quota reset, or ''."""
    if not isinstance(resets_at, (int, float)) or isinstance(resets_at, bool):
        return ''
    return time.strftime('%m-%d %H:%M', time.localtime(resets_at))


def quota_state(resets_at=None, is_quota=False, now=None):
    """Normalized quota reset & resume hint fields for events.summary() and project.state()."""
    now = time.time() if now is None else now
    has_ts = isinstance(resets_at, (int, float)) and not isinstance(resets_at, bool) and resets_at > 0
    ts = float(resets_at) if has_ts else None
    text = format_reset(ts) if has_ts else ''
    if not is_quota:   # a reset time read for a seat that never hit its limit is the account's next window, not a way back
        hint = ''
    elif has_ts and now >= ts:
        hint = '额度预计已恢复，可直接续跑继续这项任务。'
    elif has_ts:
        hint = f'预计 {text} 恢复额度，届时可继续这项任务，或先换一个模型接手。'
    else:
        hint = '撞了额度上限，可换一个模型接手，或等额度重置后继续。'
    return dict(resets_at=ts, resets_text=text, resume_hint=hint)


def _user_folder():
    from . import old_folders
    old_folders.folders()
    if os.environ.get('CREATOR_USER_DIR'):
        return Path(os.environ['CREATOR_USER_DIR'])
    if os.environ.get('APPDATA'):
        base = Path(os.environ['APPDATA'])
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    else:
        base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / '小薇'


def _quota_snapshot(base_name):
    return (peek(_user_folder() / f'额度_{base_name}.json', {}) or {}) if base_name else {}


def _project_id(work):
    return hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24]


def signed(key, nonce, said):
    """A request's signature with its sender's key (core/for_model/kit.py LAUNCHER signs the same way): the key is never written into a
    request a member could read before the desk takes it, and a request copied under another name or changed is no one's."""
    import hmac
    body = json.dumps([nonce, said.get('seat'), said.get('argv'), said.get('cwd'), said.get('job'), said.get('card')], ensure_ascii=False)
    return hmac.new(str(key or '').encode('utf-8'), body.encode('utf-8'), hashlib.sha256).hexdigest()


def owner_key(work):
    """Where the key of the user's own requests to the desk of this folder is kept: in the user's folder, never in the project."""
    return _user_folder() / '信箱' / (_project_id(work) + '.json')


def answers_file(work):
    """Where the host keeps what the user answered to questions put to the user in this folder: in the user's folder, written by the
    desk alone, so a plugin can check a decision the user really made (plugins/gen: paid work) instead of words a model passes on."""
    return _user_folder() / '答复' / (_project_id(work) + '.jsonl')


def marked(key, work, row):
    """The answer with the desk's mark on it (key: desk/priced.py spend_key, never on disk). The file lies where a member's command can write
    too: what costs money or goes public takes only a yes that carries the mark, a no is a no whoever wrote it (gen, mcp, voice and publish each check
    it the same way). Words said unasked get a mark of their own kind, so nothing is ever paid for on them."""
    import hmac
    said = json.dumps(['creator-kept-1' if row.get('q') else 'creator-said-1', _project_id(work), row], sort_keys=True)
    return dict(row, mac=hmac.new(key.encode('utf-8'), said.encode('utf-8'), hashlib.sha256).hexdigest())


def append_answer(work, row, key=''):
    """One answer appended holding <hash>.lock beside the file (gen reads the answers holding it before it sends); never dropped. With no key
    it carries no mark, so nothing is ever paid for on it."""
    path, end = answers_file(work), time.monotonic() + 30
    row = marked(key, work, row) if key else row
    while not (hold := claim(path.with_suffix('.lock'))) and time.monotonic() < end:
        time.sleep(0.02)
    try:
        append_line(path, json.dumps(row, ensure_ascii=False))
    finally:
        hold and let_go(hold)


def keep_words(work, row, key=''):
    """What the user said unasked, beside the answers. It does not wait for gen's lock: it answers nothing gen reads, and a desk held up
    here holds everyone. A line that cannot be written is let go: a consent is then not found, never made up."""
    path, row = answers_file(work), redact(row)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        append_line(path, json.dumps(marked(key, work, row) if key else row, ensure_ascii=False))
    except OSError:
        pass


def summary(record, live=False):
    """What the UI shows for one job right now: state, what it is doing, why it was pushed back, whom it is waiting for."""
    out = dict(code='idle', state='', status=None, group=None, why='', round=0, doing='', act='', quiet_s=0, pushbacks=[], conditions=[], waiting_on=[],
               resets_at=None, resets_text='', resume_hint='')
    log, deliver = read(record), meta(Path(record) / 'card.json').get('deliver') or meta(Path(record) / '检查.json').get('checks')
    tools = {}   # the tools under way: once the last one has ended it thinks, it is no longer doing what that one did
    plan = ''   # what it said last in this round: between tools it is still at that, not blank (Viola spent minutes
    # between tools writing a script it had just announced, and the line read 在想下一步怎么做 all the while)
    for e in log:   # a line missing a field its kind has (written by an older or broken host) shows what it has, never stops the page
        kind, text = e['kind'], e.get('text') if isinstance(e.get('text'), str) else ''
        out['code'] = STATE.get(kind, out['code'])
        if kind == 'turn.end':   # nothing to check: what is left is the look at the folder
            out['code'], out['doing'] = ('working', WRAP) if not deliver else (out['code'], CHECKING)
        if kind == 'wait':
            on = e['on'] if isinstance(e.get('on'), list) else []
            out['waiting_on'], out['doing'] = on, '在等你回话' if 'owner' in on else '在等同伴回话'
        elif kind in ('job.prep', 'job.prep.end'):   # what it prepares, and nothing once that is done
            out['doing'] = e.get('what', '')
        elif kind == 'round.start':
            out['round'], out['waiting_on'], out['doing'] = e.get('n', out['round'] + 1), [], THINK
            tools, plan = {}, ''
        elif kind == 'tool':
            out['doing'], out['act'] = doing(e), ACT.get(e.get('canon'), 'tool')
            tools[e.get('id')] = out['doing']
            plan = told_owner(e) or plan   # what it told the user it is at now counts as what it said
        elif kind == 'tool_end' and tools.pop(e.get('id'), None):
            out['doing'] = list(tools.values())[-1] if tools else plan or THINK
        elif kind == 'say' and text.strip():
            text = WAIT_SAY if OLD_WAIT.match(text.strip()) else text   # an older record's number never shown
            plan = plan if aside(text) else text.strip()[:80]
            out['doing'], out['act'] = out['doing'] if aside(text) else plan, 'say'
        elif kind in ('later.progress', 'anim.progress') and text:   # how far a render or a download a member waits on has got, as its waiter says
            out['doing'] = text[:40]
        elif kind == 'condition' and text:
            out['conditions'].append(text)
        elif kind == 'pushback' and e.get('why'):
            out['pushbacks'].append(str(e['why']))
        elif kind == 'job.end':
            out.update(status=e['status'] if isinstance(e.get('status'), str) else 'crashed', why=str(e.get('why') or ''), by=e.get('by'))
            if e.get('resets_at') is not None:
                out['resets_at'] = e.get('resets_at')
    job = meta(Path(record) / 'job.json')
    if log and not (Path(record) / 'result.json').exists() and not live and job.get('beat') and not alive(job['beat']):   # the desk running it needs no file to know it lives
        out.update(status='crashed', why='软件自己断了，这件活停在半路。再发一次消息，接手的会从项目文件夹接着做。', code='ended')
    if log and out['status'] is None and isinstance(log[-1].get('t'), (int, float)):
        out['quiet_s'] = round(time.time() - log[-1]['t'])
    if out['status'] == 'quota' or out['resets_at'] is not None:
        if out['resets_at'] is None and job.get('base'):
            out['resets_at'] = extract_resets_at(_quota_snapshot(job['base']))
        out.update(quota_state(out['resets_at'], is_quota=out['status'] == 'quota'))
    out['group'], out['state'] = GROUP.get(out['status']), TEXT[out['code']]
    return out
