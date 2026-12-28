"""Hand a phone's words to the desktop window that started this daemon.

A project can be held by one process at a time (owner.lock). The window holds the project it shows, and this daemon's engine would hold
any project it opens for a phone, so the two used to refuse each other ("另一个窗口正在使用这个项目。"). While the window that spawned this
daemon is running, opening a project, asking, telling, answering, stopping, agreeing to the check list and letting a check pass are
handed to that window (shell/window-relay.cjs),
which runs them in its own bridge for that project: the work shows in the window and nothing is fought over. Reads stay here and are
lock-free. Without a window (the daemon started from the command line) everything works as before.

The window passes its address and a one-off token in two environment variables. They are taken out of os.environ before anything
else starts, so the members' programs, which inherit this process's environment, never see the token."""
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request

from headless.common import folder_key, normalize_folder
from headless.server import HttpError

ENV_URL = 'CREATOR_WINDOW_RELAY'
ENV_TOKEN = 'CREATOR_WINDOW_RELAY_TOKEN'
HEADER = 'X-Creator-Relay'
TALK_TIMEOUT = 60.0      # opening a project in the window (a new bridge) can take a few seconds; a send waits for core to take it
WATCH_EVERY = 1.0        # how often a watched project's record files are looked at (a stat each, nothing read)
HANDED = {'/v1/projects/open': 'open', '/v1/projects/ask': 'ask', '/v1/projects/tell': 'tell', '/v1/projects/answer': 'answer',
          '/v1/projects/cancel': 'cancel', '/v1/checks/approve': 'approve', '/v1/projects/waive': 'waive'}
# changing who is in the team (/v1/seats/*) is not handed over: the phone's badge page then gets the usual refusal while the window
# has the project open
SLOW = '电脑上的小薇这一下没回话。等一会儿看对话里有没有这句，没有再发。'
_URL = re.compile(r'^http://127\.0\.0\.1:\d{1,5}$')
_TOKEN = re.compile(r'^[0-9A-Za-z_-]{32,128}$')
# what changes when a member says something, a run starts or ends, or the project is set up: watched by size and time only
WATCHED = (('events.jsonl',), ('shell', 'events.jsonl'), ('project.json',), ('jobs',), ('kit', 'box', 'alive'), ('live',))


class WindowGone(Exception):
    """The window did not answer (closed, or closing): the daemon does the work itself, as before."""


class WindowRelay:
    def __init__(self, url, token):
        self.url, self.token = url, token

    @classmethod
    def from_env(cls, env):
        """Take the address and token out of `env` (always, even when they are no good) and return a relay, or None."""
        url, token = env.pop(ENV_URL, None), env.pop(ENV_TOKEN, None)
        if not isinstance(url, str) or not _URL.match(url) or not isinstance(token, str) or not _TOKEN.match(token):
            return None
        return cls(url, token)

    def talk(self, method, folder, fields):
        data = json.dumps(dict(method=method, folder=folder, fields=fields), ensure_ascii=False).encode('utf-8')
        req = urllib.request.Request(self.url + '/talk', data=data, method='POST',
                                     headers={'Content-Type': 'application/json', HEADER: self.token})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # loopback only, never through a proxy
        try:
            with opener.open(req, timeout=TALK_TIMEOUT) as resp:
                got = json.loads(resp.read().decode('utf-8') or '{}')
        except urllib.error.HTTPError as error:
            try:
                got = json.loads(error.read().decode('utf-8') or '{}')
            except (ValueError, OSError):
                got = {}
            if error.code == 403:
                raise WindowGone() from None   # not our window any more (restarted with a new token)
            why = got.get('error') if isinstance(got.get('error'), str) else '电脑上的小薇没做成这件事。'
            raise HttpError(error.code if 400 <= error.code < 600 else 502, why, 'conflict' if error.code == 409 else None) from None
        except (urllib.error.URLError, ConnectionRefusedError) as error:
            reason = getattr(error, 'reason', error)
            if isinstance(reason, (ConnectionRefusedError, socket.gaierror)):
                raise WindowGone() from None   # nobody listening: the window is closed, so this daemon does it, as before
            raise HttpError(504, SLOW) from None
        except (OSError, ValueError):
            # the window got the request (it may already have handed the words over) but its answer did not arrive in time or was
            # garbled: doing it here as well could say the same thing twice, so the phone is told to look before sending again
            raise HttpError(504, SLOW) from None
        result = got.get('result') if isinstance(got, dict) else None
        return result if isinstance(result, dict) else {}


def _fields(kind, params):
    """What the window's bridge takes for each kind (shell/bridge.py), or None when this one stays here."""
    to = params.get('to') if isinstance(params.get('to'), str) and params.get('to') else None
    if kind == 'open':
        return {}
    if kind in ('ask', 'tell'):
        if kind == 'ask' and params.get('card') is not None:
            return None   # a task card belongs to the unattended runs this daemon does itself
        return dict(text=params.get('text'), to=to or 'viola')
    if kind == 'answer':
        q = params.get('question')
        q = int(q) if isinstance(q, str) and q.isdigit() else q
        if type(q) is not int or q < 1:
            raise HttpError(400, '问题编号无效。')
        return dict(question=q, text=params.get('text'), to=to, **({'listenPick': params['listenPick']} if 'listenPick' in params else {}))
    if kind == 'cancel':
        return dict(seat=params.get('seat') if isinstance(params.get('seat'), str) else '')
    if kind == 'approve':   # 「同意」 on the check list the members proposed, for the version the phone was shown
        if not isinstance(params.get('version'), str) or not params['version']:
            raise HttpError(400, '缺少要同意的清单版本。')
        return dict(version=params['version'])
    if kind == 'waive':     # 「放行」 one check that did not pass
        if not isinstance(params.get('name'), str) or not params['name'].strip():
            raise HttpError(400, '缺少要放行的检查。')
        fields = dict(name=params['name'], reason=params.get('reason') if isinstance(params.get('reason'), str) else '')
        if 'scope' in params:
            if not isinstance(params['scope'], dict):
                raise HttpError(400, '没认出要放行的交付，请重新打开检查。')
            fields['scope'] = params['scope']
        return fields
    return None


def _let_go(engine, folder):
    """Close this daemon's own session of the folder so the window can take it. False when work still runs here (then it stays here)."""
    if not engine.is_open(folder):
        return True
    try:
        engine.close_project(folder)
    except Exception:   # still working, or closing: leave it with this daemon
        return False
    return not engine.is_open(folder)


def route(daemon, engine, method, path, params, call):
    """The reply for a request the window takes, or None for the usual route table. `call()` runs the usual route (used for init)."""
    relay = daemon.window
    if relay is None or method != 'POST':
        return None
    folder = params.get('folder')
    if not isinstance(folder, str) or not folder.strip():
        return None
    if path == '/v1/projects/init':
        result = call()   # sets the project up here; then let it go so the window can open it
        _let_go(engine, folder)
        return result
    kind = HANDED.get(path)
    if kind is None:
        return None
    fields = _fields(kind, params)
    if fields is None or not _let_go(engine, folder):
        return None
    try:
        got = relay.talk(kind, folder, fields)
    except WindowGone:
        return None
    if kind == 'open':
        real = got.get('folder') if isinstance(got.get('folder'), str) else folder
        return dict(ok=True, folder=real, mode='real' if engine.real else 'fake', real=engine.real, already_open=True,
                    initialized=os.path.isfile(os.path.join(real, '.creator', 'project.json')), window=True)
    return dict(got, ok=True, window=True)


class Watches:
    """A phone following a project this daemon has not opened (the window runs it) gets an event named `changed` whenever the project's
    record files move; the phone then reads again, lock-free. One thread per watched folder, while anyone watches it."""

    def __init__(self, engine):
        self.engine = engine
        self._lock = threading.Lock()
        self._held = {}    # folder key -> [count, stop event]
        self._stopped = False

    def hold(self, folder):
        target = normalize_folder(folder)
        key = os.path.normcase(str(target))
        with self._lock:
            if self._stopped:
                return _Hold(self, None)
            if key in self._held:
                self._held[key][0] += 1
            else:
                stop = threading.Event()
                self._held[key] = [1, stop]
                # the first look is taken now, when the phone starts listening: a phone that opens a project and sends at once has the
                # window write everything within a second and then wait for an answer, so a first look taken a tick later sees no change
                first = None if self.engine.is_open(str(target)) else self._signature(str(target))
                threading.Thread(target=self._run, args=(key, str(target), stop, first), name='remote-watch', daemon=True).start()
        return _Hold(self, key)

    def _drop(self, key):
        with self._lock:
            got = self._held.get(key)
            if got is None:
                return
            got[0] -= 1
            if got[0] <= 0:
                got[1].set()
                del self._held[key]

    def stop(self):
        with self._lock:
            self._stopped = True
            for got in self._held.values():
                got[1].set()
            self._held.clear()

    @staticmethod
    def _signature(folder):
        home = os.path.join(folder, '.creator')
        out = []
        for parts in WATCHED:
            try:
                st = os.stat(os.path.join(home, *parts), follow_symlinks=False)
                out.append((st.st_mtime_ns, st.st_size))
            except (OSError, ValueError):
                out.append(None)
        return tuple(out)

    def _run(self, key, folder, stop, before=None):
        while not stop.wait(WATCH_EVERY):
            try:
                if self.engine.is_open(folder):
                    before = None   # this daemon's own session publishes the real events
                    continue
                now = self._signature(folder)
                if before is not None and now != before:
                    self.engine.publish(folder_key(normalize_folder(folder)), folder, 'changed', dict(t=time.time()))
                before = now
            except Exception:   # a folder that went away or a closed engine: try again next time, stop when told
                before = None


class _Hold:
    def __init__(self, owner, key):
        self.owner, self.key = owner, key

    def release(self):
        if self.key is not None:
            self.owner._drop(self.key)
            self.key = None
