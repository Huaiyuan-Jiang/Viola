"""A small process that stands beside a `run`: if the run itself is gone (its terminal closed, the computer's program killed, the
software closed) while the work is not finished, it carries the work on by the way `run --resume --watch` does; when the run
ends the way a run ends (a result, Ctrl+C, a stop by the owner) it is told so and leaves.

It is a process of its own (not under the run's job), needs no administrator rights, changes no system setting and writes nothing
into Windows' scheduled tasks. What it does not survive: the whole computer restarting, or someone killing it as well. Then the
owner opens the work again with `run <项目> --resume`.

Files, in <user folder>/watchdog/<one folder per project>/ (never in the project: a member can write there): <token>.json (what to
carry on with, written by the run; the watchdog builds the command line itself from a few checked fields, it never runs a command
written in a file), <token>.done (the run ended on its own: written by the run), <token>.log (what the watchdog did),
<token>.result.json (the last result of a carried-on run). A member's program may not start one or run one (assert_owner_caller).
"""
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import words as W
from .common import assert_owner_caller, effective_user_dir, folder_key, linked

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
DETACHED = getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
BREAKAWAY = 0x01000000   # CREATE_BREAKAWAY_FROM_JOB: not taken along when the run's own job is closed
SLACK = 5.0
INTERVAL = 5.0
MAX_RESUMES = 5


TOKEN = re.compile(r'[0-9A-Za-z_-]{1,64}')
SEAT = re.compile(r'[^\s\x00-\x1f/\\.-][^\s\x00-\x1f/\\]{0,63}')   # a member's name (Chinese too): no space, no slash, never starts like an option


def folder_of(project, user_dir=None):
    """The folder of this project's watchdog files: in the user folder, one folder per project (named by a hash of its real path)."""
    return effective_user_dir(user_dir) / 'watchdog' / hashlib.sha256(folder_key(project).encode('utf-8')).hexdigest()[:16]


def command_of(fields):
    """The command line that carries a run on, built here from a few checked fields (ValueError when one is not what it should be):
    the same mode, user folder and persistence as the run, `--resume --watch`, never a watchdog of its own."""
    def text(name, limit=1000):
        value = fields.get(name)
        if not isinstance(value, str) or not value.strip() or '\x00' in value or len(value) > limit:
            raise ValueError(f'看门进程的 {name} 不对。')
        return value

    def flag(name):
        if fields.get(name) not in (None, False, True):
            raise ValueError(f'看门进程的 {name} 不对。')
        return fields.get(name) is True

    def number(name, high):
        value = fields.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= high:
            raise ValueError(f'看门进程的 {name} 不对。')
        return value

    cmd = [sys.executable, '-B', '-m', 'headless', '--json']
    if fields.get('real') not in (None, False, True):
        raise ValueError('看门进程的 real 不对。')
    if fields.get('real') is not None:
        cmd.append('--real' if fields['real'] else '--fake')
    if fields.get('user_dir') is not None:
        cmd += ['--user-dir', text('user_dir')]
    if flag('keep_claude_config_dir'):
        cmd.append('--keep-claude-config-dir')
    cmd += ['run', text('folder'), '--resume', '--watch', '--timeout', '0', '--no-watchdog', '--persist', str(int(number('persist', 20))),
            '--persist-wait', str(number('persist_wait', 7 * 24 * 3600))]
    if flag('no_auto_fallback'):
        cmd.append('--no-auto-fallback')
    items = fields.get('fallback') or []
    if not isinstance(items, list) or len(items) > 10:
        raise ValueError('看门进程的 fallback 不对。')
    for item in items:
        if not isinstance(item, str) or not item.strip() or '\x00' in item or len(item) > 200:
            raise ValueError('看门进程的 fallback 不对。')
        cmd += ['--fallback', item]
    if flag('raw'):
        cmd.append('--interactive')
    to = fields.get('to') or 'viola'
    if not isinstance(to, str) or not SEAT.fullmatch(to):
        raise ValueError('看门进程的 to 不对。')
    if to != 'viola':
        cmd += ['--to', to]
    if flag('no_install'):
        cmd.append('--no-install')
    if flag('auto_approve_checks'):
        cmd.append('--auto-approve-checks')
    if fields.get('telemetry') not in (None, 'on', 'off'):
        raise ValueError('看门进程的 telemetry 不对。')
    if fields.get('telemetry') == 'off':   # 这一次说好了不发统计，接着做的也不发
        cmd[cmd.index('run'):cmd.index('run')] = ['--telemetry', 'off']
    return cmd


def pid_alive(pid, since=None):
    """Is the process `pid` (named in a spec written at `since`) still running? A process of that number created later is another one."""
    if os.name == 'nt':
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.OpenProcess.restype = ctypes.c_void_p
        handle = k.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not k.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code)) or code.value != 259:
                return False
            if since is None:
                return True
            times = [ctypes.c_ulonglong() for _ in range(4)]
            if not k.GetProcessTimes(ctypes.c_void_p(handle), *[ctypes.byref(t) for t in times]):
                return True
            return (times[0].value - 116444736000000000) / 1e7 <= since + SLACK
        finally:
            k.CloseHandle(ctypes.c_void_p(handle))
    if sys.platform == 'darwin':
        from core import onmac
        began = onmac.started(int(pid))
        return bool(began) and (since is None or began <= since + SLACK)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def start(project, fields, token=None, interval=INTERVAL, max_resumes=MAX_RESUMES, user_dir=None):
    """Start a watchdog beside this process. fields: what carries the work on (see command_of; checked here as well as there).
    PermissionError when this process carries a member's identity. Returns a handle for end(), or None when it could not be started
    (the run goes on without one, and says nothing false about it)."""
    assert_owner_caller()
    token = token or f'{os.getpid()}-{int(time.time())}'
    if not TOKEN.fullmatch(token):
        return None
    try:
        command_of(fields)
    except ValueError:
        return None
    try:
        folder = folder_of(project, user_dir)
        spec = folder / f'{token}.json'
        from .server import write_state_file   # only this user can read or write it, and nothing on the way to it is a link
        write_state_file(spec, dict(pid=os.getpid(), since=time.time(), project=str(project), fields=fields, interval=interval, max_resumes=max_resumes,
                                    token=token))
        args = [sys.executable, '-B', '-m', 'headless.watchdog', str(spec)]
        root = Path(__file__).resolve().parents[1]
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('CREATOR_SEAT', 'CREATOR_KIT', 'CREATOR_JOB', 'CREATOR_HEADLESS_'))}
        env.setdefault('PYTHONIOENCODING', 'utf-8')
        proc = None
        for flags in (DETACHED | HIDE | BREAKAWAY, DETACHED | HIDE):   # a job that forbids breaking away refuses the first: the second still stands alone
            try:
                proc = subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=flags if os.name == 'nt' else 0, start_new_session=os.name != 'nt')
                break
            except OSError:
                continue
        return None if proc is None else dict(proc=proc, folder=folder, token=token)
    except (OSError, ValueError):
        return None


def end(handle):
    """The run ended on its own (whatever its result): tell the watchdog and make sure it is gone."""
    if not handle:
        return
    try:
        (handle['folder'] / f'{handle["token"]}.done').write_bytes(b'1')
    except OSError:
        pass
    proc = handle['proc']
    try:
        proc.terminate()
        proc.wait(5)
    except (OSError, subprocess.TimeoutExpired):
        pass
    for name in (f'{handle["token"]}.json', f'{handle["token"]}.done'):
        try:
            (handle['folder'] / name).unlink()
        except OSError:
            pass


def _log(folder, token, text):
    try:
        with open(folder / f'{token}.log', 'ab') as f:
            f.write(f'{time.strftime("%Y-%m-%d %H:%M:%S")} {text}\n'.encode('utf-8'))
    except OSError:
        pass


def _result_of(output):
    for line in reversed(output.decode('utf-8', 'replace').splitlines()):
        line = line.strip()
        if line.startswith('{') and line.endswith('}'):
            try:
                got = json.loads(line)
            except ValueError:
                continue
            if isinstance(got, dict) and 'status' in got:
                return got
    try:
        got = json.loads(output.decode('utf-8', 'replace'))
        return got if isinstance(got, dict) and 'status' in got else None
    except ValueError:
        return None


def _spec_of(spec_path):
    """The checked spec at `spec_path`, or None: a plain file named <token>.json, in a folder called watchdog's child, no link on the way,
    holding the fields this module writes (and none that runs a command)."""
    try:
        if linked(spec_path) or not spec_path.is_file() or spec_path.suffix != '.json' or spec_path.parent.parent.name != 'watchdog':
            return None
        if any(linked(p) for p in spec_path.parents if p != p.parent):
            return None
        spec = json.loads(spec_path.read_text(encoding='utf-8'))
        if not isinstance(spec, dict) or spec.get('token') != spec_path.stem or not TOKEN.fullmatch(str(spec.get('token'))):
            return None
        for key in ('pid', 'since', 'interval', 'max_resumes'):
            if isinstance(spec.get(key), bool) or not isinstance(spec.get(key), (int, float)):
                return None
        if not 0.05 <= spec['interval'] <= 3600 or not 0 <= spec['max_resumes'] <= 20 or not isinstance(spec.get('project'), str):
            return None
        spec['command'] = command_of(spec.get('fields') or {})   # built here from checked fields: a command written in the file is never run
        return spec
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def main(argv):
    try:
        assert_owner_caller()   # run by hand from a member's program: refused
    except PermissionError:
        return 3
    spec_path = Path(argv[0]) if argv else None
    spec = _spec_of(spec_path) if spec_path is not None else None
    if spec is None:
        return 2
    folder, token = spec_path.parent, spec['token']
    done = folder / f'{token}.done'
    while pid_alive(spec['pid'], spec['since']):
        if done.exists() or not spec_path.exists():
            return 0
        time.sleep(spec['interval'])
    time.sleep(1.0)
    if done.exists() or not spec_path.exists():   # it ended on its own just now
        return 0
    _log(folder, token, W.say('watch.log.lost', 进程号=spec['pid']))
    for n in range(1, spec['max_resumes'] + 1):
        try:
            done_proc = subprocess.run(spec['command'], capture_output=True, stdin=subprocess.DEVNULL, creationflags=HIDE, cwd=Path(__file__).resolve().parents[1],
                                       env=dict(os.environ, CREATOR_UNSEEN='1'))   # 它印的只有这里收着，没人看得到：统计的说明留到下一次有人看的时候再说（cli.with_notice）
        except OSError as error:
            _log(folder, token, W.say('watch.log.start_failed', 次数=n, 原因=error))
            time.sleep(spec['interval'] * 2)
            continue
        got = _result_of(done_proc.stdout)
        if got is not None:
            try:
                from .server import write_state_file
                write_state_file(folder / f'{token}.result.json', got)
            except (OSError, ValueError) as error:
                _log(folder, token, W.say('watch.log.not_saved', 原因=error))
            _log(folder, token, W.say('watch.log.done', 次数=n, 状态=got.get('status'), 码=done_proc.returncode))
            break
        _log(folder, token, W.say('watch.log.no_result', 次数=n, 码=done_proc.returncode, 秒=f'{spec["interval"] * 2:g}'))
        time.sleep(spec['interval'] * 2)
    for name in (f'{token}.json', f'{token}.done'):
        try:
            (folder / name).unlink()
        except OSError:
            pass
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
