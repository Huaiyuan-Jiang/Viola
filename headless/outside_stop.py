"""The stop on the window's home page, for work another AI program asked the members to do: it stops the pieces of work shown there when it was
pressed (core's job numbers), and nothing said since. One short process per press (shell/main.cjs creator:outside-stop), so projects never wait
for each other.

    python -m headless.outside_stop <folder> <3,4> <when it was pressed, seconds>      one JSON line: {"stopped": bool, "mixed": bool}

What makes it hold when that work is just moving into the window (agent_host.py let_go stops job 3 and the window carries it on as job 4):
the press is marked first (link.mark stop, by the window's main process), and only then is it looked for whether the work moves; the other side
marks the move first and only then looks for a stop. Whichever comes first, one of the two sees the other: either the window does not carry the
work on ('kept'), or this process sees the move and stops job 4 too.

Work that is the user's alone is never stopped here, even when its number was pressed (a member they asked, waiting for their answer, beside the one that
program asked). Words the user says themselves always win: work that holds words of the user's own said after the press, or beside the software's words that
carry it on, is not stopped (core cannot part them); the conversation says so ('mixed')."""
import json
import subprocess
import sys
import time

from . import link
from .common import normalize_folder

WAIT = 60.0   # seconds: not stopped by then is told as not stopped. Moving into the window may take most of it (agent_host.HANDOVER_WAIT)
LOOK = 0.4


def trace(log, got, jobs, at):
    """What became of the work `jobs`, pressed at `at`: from core's record of the project (`log`) and the marks (`got`).
    dict(ours: the job numbers to stop, mixed: those not to stop for words of the user's own, moving: it is on its way into the window and
    core has not begun it there yet)."""
    work = link.origins(log, got)
    held, own, users = work['held'], work['own'], work['users']   # users: the user's alone, whatever numbers were pressed: never stopped here
    carried = [e for e in work['said'] if e['id'] in work['carried']]
    moves = sorted((m for m in got if m['kind'] == 'move'), key=lambda m: m['at'])
    ours, more = set(jobs) - users, True

    def moved(e):   # the software's words that carry on work of ours
        last = next((m for m in reversed(moves) if m['at'] <= (e.get('t') or 0) + 0.05), None)
        return bool(link._jobs(last) & ours) if last is not None and link._jobs(last) else (e.get('t') or 0) > at - link.SOON   # no mark could be written: what is carried on about now is taken for it
    while more:   # what that work handed on to a teammate, or went on with once answered; that work, carried on
        more = False
        for n in sorted(held):
            if n not in ours and n not in users and (work['parents'][n] & ours or any(m['id'] in work['carried'] and moved(m) for m in held[n])):
                ours.add(n)
                more = True
    taken = {m['id'] for ms in held.values() for m in ms} | {e.get('id') for e in log if e['kind'] == 'msg.got'}
    waiting = {e.get('to') for e in work['said'] if e['id'] in own and e['id'] not in taken}   # said, not begun: a stop of that seat would end it too
    newer = {n for n, ms in held.items() if n not in jobs and any(m['id'] in own or m['id'] in work['theirs'] for m in ms) and not any(m['id'] in work['carried'] for m in ms)}   # asked for since, whatever of the old work's also reached it
    mixed = {n for n in ours - newer if any(m['id'] in own and (n not in jobs or (m.get('t') or 0) > at) for m in held.get(n, []))
             or any(m.get('to') in waiting for m in held.get(n, []))}
    follow = [m for m in moves if link._jobs(m) & ours]
    begun = [c for c in carried if moved(c)]
    kept = any(m['kind'] == 'kept' and follow and m['at'] >= follow[-1]['at'] for m in got)
    moving = bool(follow) and not kept and (not any((c.get('t') or 0) >= follow[-1]['at'] - 0.05 for c in begun) or any(c['id'] not in taken for c in begun))
    return dict(ours=ours - newer - mixed, mixed=mixed, moving=moving)


def cancel(folder, jobs, timeout):
    """Core's own stop, of these pieces of work only, whichever process they run in. Whether it was taken."""
    from .engine import _ib
    try:
        done = subprocess.run([sys.executable, '-B', '-m', 'tools.runtime_boot', 'cancel', str(folder), '--jobs', ','.join(map(str, sorted(jobs)))], cwd=str(_ib.ROOT),
                              stdin=subprocess.DEVNULL, capture_output=True, env=_ib.core_env(users=False), creationflags=_ib.FLAGS, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False
    return done.returncode == 0


def going(folder):
    """The numbers of the work not over in this project, as core tells it."""
    from core.desk import project
    return {s['job'] for s in project.state(str(folder)).get('seats') or [] if s.get('code') != 'idle' and type(s.get('job')) is int}


def stop(folder, jobs, at, wait=WAIT):
    """See above. {"stopped": nothing of that work goes on, "mixed": some of it goes on for the user's own words}."""
    from core import events
    folder, jobs, end, asked, quiet = normalize_folder(folder), set(jobs), time.monotonic() + wait, set(), 0
    if not any(m['kind'] == 'stop' and m.get('by') == 'user' and link._jobs(m) & jobs and abs(m['at'] - at) < 1 for m in link.marks(folder)):
        try:   # the window could not write it
            link.mark(folder, 'stop', at=at, by='user', jobs=sorted(jobs))
        except OSError:
            pass
    while True:
        try:
            live = going(folder)   # before the record is read: work that begins between the two is seen the next time round
            seen = trace(events.read(folder / '.creator'), link.marks(folder), jobs, at)
        except Exception:   # a busy computer, a file being replaced: nobody can tell this time, so it is not told as stopped
            live = seen = None
        if seen is not None:
            left = seen['ours'] & live
            quiet = quiet + 1 if not left and not seen['moving'] else 0
            if quiet > 1:   # twice in a row
                mixed = bool(seen['mixed'] & live)
                if mixed:
                    try:
                        link.mark(folder, 'mixed')
                    except OSError:
                        pass
                return dict(stopped=not mixed, mixed=mixed)
            if (new := left - asked) and cancel(folder, new, max(5.0, min(30.0, end - time.monotonic()))):
                asked |= new
        if time.monotonic() >= end:
            return dict(stopped=False, mixed=False)
        time.sleep(LOOK)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    print(json.dumps(stop(sys.argv[1], [int(n) for n in sys.argv[2].split(',')], float(sys.argv[3]))))
