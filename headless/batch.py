"""Many tasks in a row: `batch`.

A list file, one task a line, `项目文件夹 | 要做的一句话` (blank lines and lines starting with # are left out), or one project and a file
of sentences, one a line, done one after the other. Each is run as `run` runs it (persistence, swapping the AI, the watchdog's
carrying on do not change: they are run_task's); one that stops does not hold back the next; at the end one table of what each came to.

Exit code: 0 when every one was done; 5 when the owner stopped (Ctrl+C: the rest are left, said so in the table); otherwise 1 when some did
not come to done (the table says which and why, and each row has the exit code `run` would have given).
"""
import time
from pathlib import Path

from . import words as W
from .common import ExitCode

SEPARATOR = '|'
SKIPPED = 'skipped'


def parse_list(text, base=None):
    """[(folder, sentence)] from the text of a list file. A line without a separator, or with nothing on either side of it, is an error
    that says which line: a list is never half taken. Folders may be relative to `base` (the folder the list is in)."""
    items = []
    for n, line in enumerate(text.lstrip('\ufeff').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        folder, sep, sentence = line.partition(SEPARATOR)
        folder, sentence = folder.strip().strip('"'), sentence.strip()
        if not sep or not folder or not sentence:
            raise ValueError(W.say('batch.err.line', 行号=n, 原行=line[:60]))
        path = Path(folder)
        items.append((str(path if path.is_absolute() or base is None else Path(base) / path), sentence))
    if not items:
        raise ValueError(W.say('batch.err.empty_list'))
    return items


def parse_sentences(text):
    """[sentence] from a file of sentences, one a line."""
    out = [x.strip() for x in text.lstrip('\ufeff').splitlines() if x.strip() and not x.strip().startswith('#')]
    if not out:
        raise ValueError(W.say('batch.err.empty_prompts'))
    return out


def stopped_by(got):
    """Who stopped the job a run_task result ended on ('owner', 'desk' for the software, a seat): it is in that job's record, not at the
    top of the result."""
    if got.get('by') is not None:
        return got.get('by')
    job = next((j for j in reversed(got.get('jobs') or []) if isinstance(j, dict) and j.get('job') == got.get('job')), None)
    result = (job or {}).get('result')
    return result.get('by') if isinstance(result, dict) else None


def run_batch(items, run_one, on_row=None):
    """items: [(folder, sentence)]. run_one(folder, sentence) -> the result of run_task. Returns the whole result (rows, status, exit_code)."""
    rows, stopped = [], False
    began = time.monotonic()
    for n, (folder, sentence) in enumerate(items, 1):
        row = dict(n=n, folder=folder, prompt=sentence[:80])
        if stopped:
            row.update(status=SKIPPED, exit_code=None, why=W.say('batch.why.skipped'), seconds=0)
        else:
            started = time.monotonic()
            try:
                got = run_one(folder, sentence)
                row.update(status=got.get('status'), exit_code=got.get('exit_code'), why=str(got.get('why') or got.get('reply') or '')[:200],
                           auto_resumed=len(got.get('auto_resumed') or []), seconds=round(time.monotonic() - started, 1))
                if got.get('status') == 'cancelled' and stopped_by(got) != 'desk':   # stopped by the software (a desk closing): the next one still goes
                    stopped = True
            except KeyboardInterrupt:
                row.update(status='cancelled', exit_code=int(ExitCode.CANCELLED), why=W.say('batch.why.cancelled'), seconds=round(time.monotonic() - started, 1))
                stopped = True
            except Exception as error:   # one that cannot even start (no such folder, a refused word) does not hold back the next
                row.update(status='error', exit_code=int(ExitCode.ERROR), why=str(error).split('\x1e')[0][:200], seconds=round(time.monotonic() - started, 1))
        rows.append(row)
        if on_row:
            on_row(row)
    done = sum(r['status'] in ('done', 'noted') for r in rows)
    code = ExitCode.DONE if done == len(rows) else ExitCode.CANCELLED if stopped else ExitCode.ERROR
    return dict(ok=code == ExitCode.DONE, status='done' if code == ExitCode.DONE else 'cancelled' if stopped else 'partial', exit_code=int(code), total=len(rows), done=done,
                not_done=len(rows) - done, seconds=round(time.monotonic() - began, 1), rows=rows)


def table(result):
    """The result as lines a person reads."""
    names = dict(done=W.say('batch.status.done'), noted=W.say('batch.status.done'), cancelled=W.say('batch.status.cancelled'), quota=W.say('batch.status.quota'), blocked=W.say('batch.status.blocked'),
                 error=W.say('batch.status.error'), waiting_owner=W.say('batch.status.waiting'), timeout=W.say('batch.status.timeout'), **{SKIPPED: W.say('batch.status.skipped')})
    lines = [W.say('batch.head', 总数=result['total'], 做完=result['done'], 没做完=result['not_done'], 秒=result['seconds'])]
    for r in result['rows']:
        resumed, why = bool(r.get('auto_resumed')), r['status'] not in ('done', 'noted') and bool(r.get('why'))
        lines.append(W.say('batch.row' + ('.both' if resumed and why else '.resumed' if resumed else '.why' if why else ''), 序号=r['n'], 状态=names.get(r['status'], r['status']), 项目=Path(r['folder']).name,
                           话=r['prompt'][:30], 秒=r['seconds'], 次数=r.get('auto_resumed'), 原因=r.get('why')))
    return '\n'.join(lines)
