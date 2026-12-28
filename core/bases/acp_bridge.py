"""The go-between for one turn of a program that speaks ACP (Agent Client Protocol, version 1): core/bases/acp.py starts this file, which
starts the program, talks ACP with it over its stdin and stdout, and prints what happened as one JSON line per event for Acp.parse.

  python -I -B -X utf8 acp_bridge.py CONFIG     the words for the turn on stdin; CONFIG is JSON from Acp.argv:
      {"argv": [...], "session": id or null, "model": id or null, "hook": PreToolUse command line, "places": [the user's places],
       "mcp": [McpServerStdio...], "hide": [names of variables whose values never show]}

What it prints: {"session": id} {"saying": text} {"say": text} {"tool": name, "id": id, "args": {}} {"tool_end": id, "ok": bool, "text": str}
{"usage": {...}} {"condition": text} {"compacted": true}, and last {"end": stopReason} or {"error": {"code": int, "message": str}}.

The program reads and writes files through it (fs/read_text_file, fs/write_text_file) only inside the project folder this runs in, never through
a link or a junction, never into .creator/ other than .creator/scratch/, never in the user's places. A tool it asks leave for is judged by the
same PreToolUse hook the other harnesses run (core/gate/before.py); a write outside the project is turned down here first. It gets no terminal.
"""
import collections
import json
import os
import queue
import secrets
import stat
import subprocess
import sys
import threading
from pathlib import Path

VERSION = 1
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
REPARSE = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)
WAIT_S = 120   # for its answer to initialize and the session calls; the turn's own limit is the desk's, which ends this whole tree
MAX_READ = MAX_WRITE = 10 * 2**20   # one file read or written for it
MAX_LINE = 64 * 2**20   # one message from it; a longer one is dropped whole
KINDS = dict(read='read', search='read', edit='write', write='write', delete='write', move='write', execute='shell')   # ACP tool kinds -> the hook's names
WRITES = ('edit', 'write', 'delete', 'move')
PATH_KEYS = ('path', 'file_path', 'new_path', 'destination', 'target', 'filePath', 'abs_path')
OUTSIDE = '只能读写项目文件夹里的文件（不经过链接，不写 .creator 里软件自己的记录）。'


class Gone(Exception):
    """The program ended or its output closed."""


def linked(path):
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    tag = getattr(st, 'st_reparse_tag', None)   # a junction or a link; a cloud placeholder (OneDrive) is a reparse point too, and no way out
    return tag in (0xA0000003, 0xA000000C) if tag is not None else bool(getattr(st, 'st_file_attributes', 0) & REPARSE)


def inside(work, path, places, write):
    """The file `path` names, when it lies in the project `work` as the rules above say; else None."""
    if not isinstance(path, str) or not path or '\0' in path or path[:2] in ('\\\\', '//', '\\/', '/\\') or ':' in os.path.splitdrive(path)[1]:
        return None   # no UNC or device path (\\?\, \\.\); a colon past the drive is an alternate data stream
    given = Path(path)
    if not given.is_absolute():
        return None
    named = Path(os.path.normpath(os.path.abspath(work)))   # the project as the program was told it (its cwd), a junction above it kept
    root = named.resolve()
    plain = Path(os.path.normpath(given))
    for base in (named, root):   # a path under either spelling of the project; only what lies below the project is walked for links
        try:
            rel = plain.relative_to(base)
            break
        except ValueError:
            continue
    else:
        return None
    step = base
    for part in rel.parts:   # every folder on the way, and the file itself, is no link or junction
        step = step / part
        if linked(step):
            return None
    full = plain.resolve()
    if not full.is_relative_to(root) or full == root:
        return None
    parts = full.relative_to(root).parts
    if parts[0].lower() == '.creator' and (len(parts) < 3 or parts[1].lower() != 'scratch'):
        return None   # the software's own records, read or written: only its scratch folder is the members'
    for place in places:
        try:
            if full.is_relative_to(Path(place).resolve()):
                return None
        except OSError:
            return None
    if full.exists() and not full.is_file():
        return None
    return full


class Bridge:
    def __init__(self, config, words):
        self.config, self.words, self.work = config, words, os.getcwd()
        self.secrets = [v for v in (os.environ.get(n) for n in config.get('hide') or []) if v]
        self.next_id, self.waiting, self.lines = 0, {}, queue.Queue()
        self.said, self.said_id, self.open_tools, self.replaying = [], None, set(), False
        self.lock = threading.Lock()

    # ---- what this prints ---------------------------------------------------------------------------------------------------------------
    def hide(self, text):
        for secret in self.secrets:
            text = text.replace(secret, '***')
        return text

    def out(self, **event):
        line = self.hide(json.dumps(event, ensure_ascii=False))
        with self.lock:
            sys.stdout.write(line + '\n')
            sys.stdout.flush()

    def flush(self):
        if self.said:
            self.out(say=''.join(self.said))
        self.said, self.said_id = [], None

    # ---- the wire -----------------------------------------------------------------------------------------------------------------------
    def trace(self, way, text):   # CREATOR_ACP_LOG: a file every message both ways goes to, secrets hidden (finding out what a program does)
        if os.environ.get('CREATOR_ACP_LOG'):
            with open(os.environ['CREATOR_ACP_LOG'], 'a', encoding='utf-8') as log:
                log.write(f'{way} {self.hide(text.strip())[:4000]}\n')

    def send(self, message):
        data = (json.dumps(dict(jsonrpc='2.0', **message), ensure_ascii=False) + '\n').encode('utf-8')
        self.trace('>>', data.decode('utf-8'))
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except OSError as error:
            raise Gone(str(error)) from None

    def pump(self):
        too_long = False
        while raw := self.proc.stdout.readline(MAX_LINE):
            if too_long or not raw.endswith(b'\n') and len(raw) >= MAX_LINE:   # the rest of a line past the limit is dropped too
                too_long = not raw.endswith(b'\n')
                continue
            self.trace('<<', raw.decode('utf-8', 'replace'))
            try:
                msg = json.loads(raw.decode('utf-8', 'replace'))
            except (ValueError, RecursionError):
                continue   # a program may print a stray line of its own; ACP is one JSON object per line
            if isinstance(msg, dict):
                self.lines.put(msg)
        self.lines.put(None)

    def call(self, method, params, wait=WAIT_S):
        """Send a request and handle all that comes meanwhile; its result, or raise Failed with its error."""
        self.next_id += 1
        mine = self.next_id
        self.send(dict(id=mine, method=method, params=params))
        while True:
            try:
                msg = self.lines.get(timeout=wait)
            except queue.Empty:
                raise Failed(dict(code=-32603, message=f'{method} 等了 {wait} 秒没有回音')) from None
            if msg is None:
                raise Gone(method)
            if 'method' not in msg and msg.get('id') == mine:
                if 'error' in msg:
                    raise Failed(msg['error'] if isinstance(msg['error'], dict) else dict(code=-32603, message=str(msg['error'])))
                return msg.get('result') if isinstance(msg.get('result'), dict) else {}
            self.handle(msg)

    def handle(self, msg):
        method, params = msg.get('method'), msg.get('params') if isinstance(msg.get('params'), dict) else {}
        if method is None:
            return   # an answer to nothing we asked
        if 'id' not in msg:
            if method == 'session/update' and not self.replaying:
                self.update(params.get('update') if isinstance(params.get('update'), dict) else {})
            return
        try:
            if method == 'session/request_permission':
                result = self.permission(params)
            elif method == 'fs/read_text_file':
                result = self.read(params)
            elif method == 'fs/write_text_file':
                result = self.write(params)
            else:
                return self.send(dict(id=msg['id'], error=dict(code=-32601, message=f'{method} 软件不提供')))
        except Failed as no:
            return self.send(dict(id=msg['id'], error=no.error))
        self.send(dict(id=msg['id'], result=result))

    # ---- what it tells ------------------------------------------------------------------------------------------------------------------
    def update(self, up):
        kind = up.get('sessionUpdate')
        content = up.get('content') if isinstance(up.get('content'), dict) else {}
        if kind == 'agent_message_chunk' and content.get('type') == 'text' and isinstance(content.get('text'), str):
            if up.get('messageId') and self.said_id and up['messageId'] != self.said_id:
                self.flush()
            self.said_id = up.get('messageId') or self.said_id
            self.said.append(content['text'])
            self.out(saying=content['text'])
        elif kind == 'tool_call':
            self.flush()
            tid = str(up.get('toolCallId'))
            self.open_tools.add(tid)
            self.out(tool=self.tool_name(up), id=tid, args=self.tool_args(up))
            self.tool_status(tid, up)
        elif kind == 'tool_call_update':
            tid = str(up.get('toolCallId'))
            if tid not in self.open_tools and up.get('status') in ('pending', 'in_progress', 'completed', 'failed'):
                self.open_tools.add(tid)   # told only by its updates
                self.out(tool=self.tool_name(up), id=tid, args=self.tool_args(up))
            self.tool_status(tid, up)
        elif kind == 'usage_update' and isinstance(up.get('used'), int):
            self.out(usage=dict(input=up['used'], size=up.get('size'), scope='context'))

    @staticmethod
    def tool_name(up):
        return str(up.get('kind') or up.get('name') or 'other')

    @staticmethod
    def tool_args(up):
        args = dict(up['rawInput']) if isinstance(up.get('rawInput'), dict) else {}
        where = [loc.get('path') for loc in up.get('locations') or [] if isinstance(loc, dict) and isinstance(loc.get('path'), str)]
        if where and not any(k in args for k in ('path', 'file_path')):
            args['path'] = where[0]
        command = args.get('command')
        # Preserve argument boundaries for the path report and permission checks.
        if up.get('kind') == 'execute' and not isinstance(command, (str, list)) and isinstance(up.get('title'), str):
            args['command'] = up['title']
        if isinstance(up.get('title'), str):
            args.setdefault('title', up['title'])
        return args

    def tool_status(self, tid, up):
        if up.get('status') in ('completed', 'failed') and tid in self.open_tools:
            self.open_tools.discard(tid)
            texts = []
            for item in up.get('content') or []:
                if not isinstance(item, dict):
                    continue
                inner = item.get('content') if isinstance(item.get('content'), dict) else {}
                if item.get('type') == 'content' and isinstance(inner.get('text'), str):
                    texts.append(inner['text'])
                elif item.get('type') == 'diff' and isinstance(item.get('path'), str):
                    texts.append(f'改了 {item["path"]}')
            if not texts and isinstance(up.get('rawOutput'), (str, dict)):
                texts.append(up['rawOutput'] if isinstance(up['rawOutput'], str) else json.dumps(up['rawOutput'], ensure_ascii=False))
            self.out(tool_end=tid, ok=up['status'] == 'completed', text='\n'.join(texts)[-2000:])

    # ---- what it asks -------------------------------------------------------------------------------------------------------------------
    def permission(self, params):
        call = params.get('toolCall') if isinstance(params.get('toolCall'), dict) else {}
        options = [o for o in params.get('options') or [] if isinstance(o, dict) and isinstance(o.get('optionId'), str)]
        kind, args = call.get('kind'), self.tool_args(call)
        why = self.judged(KINDS.get(kind) or str(kind or call.get('name') or 'other'), args)
        if why is None and (kind in WRITES or KINDS.get(kind) == 'write' or not kind and any(isinstance(args.get(k), str) for k in PATH_KEYS)):
            spots = [args.get(k) for k in PATH_KEYS if isinstance(args.get(k), str)]   # every place it names, every location too
            spots += [loc['path'] for loc in call.get('locations') or [] if isinstance(loc, dict) and isinstance(loc.get('path'), str)]
            if not spots or any(inside(self.work, s if Path(s).is_absolute() else str(Path(self.work) / s), self.config.get('places') or [], True) is None for s in spots):
                why = OUTSIDE
        pick = lambda *kinds: next((o['optionId'] for k in kinds for o in options if o.get('kind') == k), None)  # noqa: E731
        if why is None and (chosen := pick('allow_once', 'allow_always')):
            return dict(outcome=dict(outcome='selected', optionId=chosen))
        self.out(condition=f'软件没让它用这个工具（{call.get("title") or kind}）：{why or "它没给能选的放行项"}')
        chosen = pick('reject_once', 'reject_always')
        return dict(outcome=dict(outcome='selected', optionId=chosen) if chosen else dict(outcome='cancelled'))

    def judged(self, name, args):
        """Why the PreToolUse hook turns this down, or None. A hook that cannot be run turns it down."""
        hook = self.config.get('hook')
        if not hook:
            return None
        try:
            ran = subprocess.run(hook, shell=True, input=json.dumps(dict(tool_name=name, tool_input=args), ensure_ascii=False).encode('utf-8'),
                                 capture_output=True, creationflags=HIDE, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return '软件的把关程序没能运行，为了安全没让它执行。'
        if ran.returncode == 0:
            return None
        return ran.stderr.decode('utf-8', 'replace').strip() or '不让执行。'

    def read(self, params):
        path = inside(self.work, params.get('path'), self.config.get('places') or [], False)
        if path is None or not path.is_file():
            raise Failed(dict(code=-32602, message=OUTSIDE if path is None else '没有这个文件。'))
        if path.stat().st_size > MAX_READ:
            raise Failed(dict(code=-32602, message='文件太大，一次读不了。'))
        text = path.read_text(encoding='utf-8', errors='replace')
        line, limit = params.get('line'), params.get('limit')
        if isinstance(line, int) or isinstance(limit, int):
            rows = text.splitlines(keepends=True)
            start = max((line if isinstance(line, int) else 1) - 1, 0)
            text = ''.join(rows[start:start + limit] if isinstance(limit, int) and limit >= 0 else rows[start:])
        return dict(content=text)

    def write(self, params):
        path = inside(self.work, params.get('path'), self.config.get('places') or [], True)
        content = params.get('content')
        if path is None or not isinstance(content, str):
            raise Failed(dict(code=-32602, message=OUTSIDE if path is None else '要写的内容不是文字。'))
        if len(content) > MAX_WRITE:
            raise Failed(dict(code=-32602, message='要写的内容太大。'))
        why = self.judged('write', dict(file_path=str(path), content=content[:200]))
        if why:
            raise Failed(dict(code=-32602, message=why))
        path.parent.mkdir(parents=True, exist_ok=True)
        if inside(self.work, str(path), self.config.get('places') or [], True) != path or linked(path.parent):   # nothing swapped for a link meanwhile
            raise Failed(dict(code=-32602, message=OUTSIDE))
        tmp = path.with_name(f'.{path.name}.{secrets.token_hex(8)}.acp')   # a name the program cannot guess, made new or not at all
        try:
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0), 0o600), 'wb') as out:
                out.write(content.encode('utf-8'))
            if linked(path) or linked(path.parent):
                raise Failed(dict(code=-32602, message=OUTSIDE))
            os.replace(tmp, path)   # whole or not at all
        finally:
            tmp.unlink(missing_ok=True)
        return {}

    # ---- one turn -----------------------------------------------------------------------------------------------------------------------
    def session(self, started):
        caps = started.get('agentCapabilities') if isinstance(started.get('agentCapabilities'), dict) else {}
        old, servers = self.config.get('session'), self.config.get('mcp') or []
        place = dict(cwd=self.work, mcpServers=servers)
        if old:
            way = 'session/resume' if isinstance((caps.get('sessionCapabilities') or {}).get('resume'), dict) else 'session/load' if caps.get('loadSession') else None
            if way:
                self.replaying = way == 'session/load'   # load plays the old conversation back first: not this turn's words
                try:
                    return old, self.call(way, dict(sessionId=old, **place))
                except Failed:
                    pass
                finally:
                    self.replaying = False
            self.out(condition='这个程序接不上上一轮的对话，软件给它开了新对话，开场的话会重新交代。')
            if self.config.get('restart'):
                self.words = self.config['restart'] + '\n\n' + self.words
            else:
                self.out(compacted=True)
        got = self.call('session/new', place)
        if not isinstance(got.get('sessionId'), str):
            raise Failed(dict(code=-32603, message='它没给对话编号'))
        return got['sessionId'], got

    def pick_model(self, sid, got):
        model = self.config.get('model')
        if not model:
            return
        for option in got.get('configOptions') or []:
            if isinstance(option, dict) and (option.get('category') == 'model' or option.get('id') == 'model'):
                try:
                    return self.call('session/set_config_option', dict(sessionId=sid, configId=option['id'], value=model))
                except Failed as no:
                    return self.out(condition=f'它没接受选的模型 {model}（{no.error.get("message")}），用的是它自己默认的。')
        if isinstance(got.get('models'), dict):   # the older, unstable way some still use
            try:
                return self.call('session/set_model', dict(sessionId=sid, modelId=model))
            except Failed as no:
                return self.out(condition=f'它没接受选的模型 {model}（{no.error.get("message")}），用的是它自己默认的。')
        self.out(condition=f'这个程序在 ACP 里不让选模型，选的 {model} 没用上，用的是它自己默认的。')

    def run(self):
        argv = self.config['argv']
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=HIDE, cwd=self.work)
        errors = collections.deque(maxlen=200)   # its last lines only: a program that floods its error output fills no memory
        threading.Thread(target=self.pump, daemon=True).start()
        threading.Thread(target=lambda: errors.extend(ln.decode('utf-8', 'replace') for ln in self.proc.stderr), daemon=True).start()
        try:
            started = self.call('initialize', dict(protocolVersion=VERSION, clientInfo=dict(name='viola', version='1'),
                                                   clientCapabilities=dict(fs=dict(readTextFile=True, writeTextFile=True), terminal=False)))
            if self.config.get('auth_method') and started.get('authMethods'):
                self.call('authenticate', dict(methodId=self.config['auth_method']))
            sid, got = self.session(started)
            self.out(session=sid)
            self.pick_model(sid, got)
            done = self.call('session/prompt', dict(sessionId=sid, prompt=[dict(type='text', text=self.words)]), wait=None)
            self.flush()
            used = done.get('usage') if isinstance(done.get('usage'), dict) else {}   # the turn's tokens, where a program gives them (Antigravity 1.5.29 does)
            if isinstance(used.get('inputTokens'), int):
                self.out(usage=dict(input=used['inputTokens'], output=used.get('outputTokens') or 0, cache_read=used.get('cachedReadTokens') or 0, scope='turn'))
            self.out(end=str(done.get('stopReason') or 'end_turn'))
        except Failed as no:
            self.flush()
            self.out(error=dict(code=no.error.get('code'), message=str(no.error.get('message') or '')[:600]))
        except Gone:
            self.flush()
            self.out(error=dict(code=None, message='程序自己退出了。' + ''.join(errors)[-600:].strip()))
        finally:
            self.stop()
            sys.stderr.write(self.hide(''.join(errors)[-4000:]))

    def stop(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(3)
        except subprocess.TimeoutExpired:
            if os.name == 'nt':   # 苹果上它起过的由外面的 keep.py 收，这一位一退就收
                subprocess.run(['taskkill', '/T', '/F', '/PID', str(self.proc.pid)], capture_output=True, creationflags=HIDE, timeout=15)
            self.proc.kill()


class Failed(Exception):
    def __init__(self, error):
        super().__init__(str(error))
        self.error = error


def main():
    config = json.loads(sys.argv[1])
    words, config['restart'] = json.loads(sys.stdin.buffer.read().decode('utf-8'))
    Bridge(config, words).run()


if __name__ == '__main__':
    main()
