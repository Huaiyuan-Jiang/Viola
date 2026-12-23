"""What another AI program (headless/mcp.py) does to a timeline itself, with no member of the software in between: the cut plugin's own
commands (plugins/cut/outside.py), run in one child process kept warm between calls (loading the plugin takes seconds, a command moments).

No project lock and no background service: a cut command takes the timeline's own lock for the moment it writes, exactly as a member's
does while the window has the project open, and the window's editing page picks the new version up by itself. Nothing here starts a
model or reaches a paid service. The edits are the user's (seat owner), signed with the other program's name, so undo takes back only
that program's own last step, and a timeline a member is working on is not changed.

    python -m headless.direct      the child: one JSON request per line on stdin, one answer per line on stdout"""
import base64
import importlib.util
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import link
from .common import (CUT_APP_KEY, ROOT, assert_owner_caller, child_env, close_guard, effective_user_dir, fenced_meta_path, find_cut_app,
                     resolve_real_mode, start_contained)

TIMEOUT = 50.0        # hosts end a tool call at about a minute
LEAST = 5.0           # with less than this left when its turn comes, a call is not begun
IDLE = 300.0          # seconds without a call after which the child ends (a host's session can stay open for days)
FRAME_SIDE = 960      # a frame's long side, as sent to the other program
FRAME_BYTES = 3 << 20
PLUGIN = ROOT / 'plugins' / 'cut'
CHANGES = ('edit', 'undo', 'new')


class NotDone(Exception):
    """The plugin's own plain words for why nothing was changed."""


def _env():
    """The user's own environment, not the host program's (its keys and session variables stay out), with the programs the software installed
    for the user on its PATH, as the background service has it."""
    from .agent_host import service_env
    base = service_env()
    app = find_cut_app(base)
    overrides = dict(CREATOR_USER_DIR=str(effective_user_dir()))
    if app.get('app'):
        overrides[CUT_APP_KEY] = json.dumps(app['app'], ensure_ascii=False)
    return child_env(resolve_real_mode(None, os.environ, default_real=True), overrides, base=base)


class Behind(TimeoutError):
    """Its turn came too late: nothing was handed over."""


class Worker:
    """The one child of this process. Calls take turns; one past its time ends the child (nothing half-written: a timeline is saved whole
    under its own lock) and the next call starts another."""

    def __init__(self):
        self._turn, self._child, self._timer = threading.Lock(), None, None

    def _start(self):
        assert_owner_caller()
        proc, guard = start_contained([sys.executable, '-X', 'utf8', '-B', '-m', 'headless.direct'], cwd=str(ROOT), stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=_env())
        answers = queue.Queue()

        def read():
            for line in proc.stdout:
                answers.put(line)
            answers.put(None)
        threading.Thread(target=read, name='direct-read', daemon=True).start()
        self._child = proc, guard, answers

    def warm(self):
        """Load the plugin ahead of the first call, without waiting for it."""
        with self._turn:
            if self._child is None:
                self._start()
                self._rest()

    def ask(self, request, timeout):
        end = time.monotonic() + timeout
        if not self._turn.acquire(timeout=timeout):
            raise Behind
        try:
            if self._child is not None and self._child[0].poll() is not None:
                self._end()
            if end - time.monotonic() < LEAST:   # the one before took nearly all of it: never handed over only to be cut off
                raise Behind
            if self._child is None:
                self._start()
            proc, _, answers = self._child
            try:
                proc.stdin.write((json.dumps(request, ensure_ascii=False) + '\n').encode('utf-8'))
                proc.stdin.flush()
                line = answers.get(timeout=max(0.1, end - time.monotonic()))
            except queue.Empty:
                self._end()
                raise TimeoutError from None
            except OSError:
                line = None
            if line is None:
                self._end()
                raise RuntimeError('ended')
            return json.loads(line.decode('utf-8'))
        finally:
            self._rest()
            self._turn.release()

    def _rest(self):
        if self._timer:
            self._timer.cancel()
        self._timer = threading.Timer(IDLE, self.close)
        self._timer.daemon = True
        self._timer.start()

    def _end(self):
        child, self._child = self._child, None
        if child:
            close_guard(child[1])
            try:
                child[0].kill()
            except OSError:
                pass

    def close(self):
        if self._turn.acquire(timeout=1):
            try:
                self._end()
            finally:
                self._turn.release()


WORKER = Worker()


def run(root, source, do, **ask):
    """The answer of `cut outside` as data. NotDone when it changed nothing."""
    fenced_meta_path(Path(root), 'scratch')
    ctx = dict(work=str(root), scratch='.creator/scratch', seat='owner', job=None, title=link.FROM.get(source, link.FROM['other']),
               foreground_s=TIMEOUT - 5, outside=dict({k: v for k, v in ask.items() if v is not None}, do=do))
    try:
        try:
            got = WORKER.ask(ctx, TIMEOUT)
        except RuntimeError:   # the child is gone (ended from outside): looking again changes nothing, an edit is never sent twice
            if do not in ('list', 'read'):
                raise
            got = WORKER.ask(ctx, TIMEOUT)
    except Behind:
        raise NotDone('前一件还没做完，这一件没有开始，时间线没动。过几秒再交一次。') from None
    except TimeoutError:
        raise NotDone('等了快一分钟还没做完，停掉了。用 xiaowei_timeline 看一眼现在是第几版，没变就再试一次，一次少交几步；变了就是存上了，不要再做一遍。') from None
    except (RuntimeError, ValueError):
        got = dict(error=True)
    if got.get('error') and do in CHANGES:   # it may have been saved before that: never said not to be
        raise NotDone('小薇这一步中途断了，不知道存没存上。先用 xiaowei_timeline 看现在是第几版、最后是谁改的：版本号变大了就是存上了，不要再做一遍；没变再重试。')
    if got.get('error'):
        raise NotDone('小薇这一步出错了，没有改。用 xiaowei_timeline 看一眼现在的样子再试。')
    if got['code']:
        raise NotDone(got['text'])
    return json.loads(got['text'])


def frames(root, source, episode, at):
    """(facts, [JPEG bytes in base64]): the pictures the timeline shows at these seconds. The files are read back and removed."""
    got = run(root, source, 'frame', episode=episode, at=at)
    paths = [Path(root) / rel for rel in got.pop('images')]
    try:
        return got, [_small(p.read_bytes()) for p in paths]
    except (OSError, ValueError):
        raise NotDone('画面取到了，但没读出来，再试一次。') from None
    finally:
        for p in paths:
            _drop(p)


def _small(raw):
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as im:
        im = im.convert('RGB')
        im.thumbnail((FRAME_SIDE, FRAME_SIDE))
        kept = io.BytesIO()
        im.save(kept, 'JPEG', quality=82)
    if kept.tell() > FRAME_BYTES:
        raise ValueError('too big')
    return base64.b64encode(kept.getvalue()).decode('ascii')


def _drop(path):
    try:
        path.unlink()
        path.parent.rmdir()   # the folder this one call made (plugins/cut/still.py output), empty once its pictures are gone
    except OSError:
        pass


def _serve(stdin, out):
    if link.under_member():   # one of the software's own members has its own commands, under its own name
        sys.exit(1)
    folder = str(PLUGIN)
    spec = importlib.util.spec_from_file_location('creator_plugin_cut', PLUGIN / 'main.py', submodule_search_locations=[folder])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    importlib.import_module(spec.name + '.outside')   # the whole of it now, not at the first call
    for line in stdin:
        try:
            text, code = module.run(['outside'], json.loads(line.decode('utf-8')))
            answer = dict(text=str(text), code=int(code))
        except Exception:   # noqa: BLE001  one call's failure is that call's answer; never the program's own text
            answer = dict(error=True)
        out.write((json.dumps(answer, ensure_ascii=False) + '\n').encode('utf-8'))
        out.flush()


if __name__ == '__main__':
    answers = sys.stdout.buffer
    sys.stdout = sys.stderr   # nothing but answers there, whatever an import prints
    _serve(sys.stdin.buffer, answers)
