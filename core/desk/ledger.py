"""where a job's time went, from its own record (events.jsonl), as a ledger: each stretch between two events put in one
kind, never guessed. A silence of more than QUIET seconds with no tool running is 「不知道」, never counted as thinking (a record can
hold many long silences, and a long wait for a first response that no event shows). Tools that ran at once are counted once.

python -B -m core.desk.ledger <a job's record folder>   prints the ledger as JSON; job.py keeps its totals in result.json (spent).
"""
import json
import sys
from pathlib import Path

QUIET = 120
KINDS = dict(first='等模型开口', tool='工具在跑', model='模型在想和写', waiting='等同伴或用户回话', checking='软件检查交付', unknown='不知道（长时间没有动静）')
MODEL = ('say', 'session', 'usage', 'tool', 'tool_end', 'saying', 'steered', 'compacted', 'condensed')


def ledger(log):
    """The events of one job, in order -> dict(total, seconds by kind, rounds, longest stretches). Times as the record has them (t)."""
    rows = [e for e in log if isinstance(e, dict) and isinstance(e.get('t'), (int, float))]
    out = dict(total=0.0, seconds={k: 0.0 for k in KINDS}, rounds=0, longest=[], unknown_note='')
    if len(rows) < 2:
        out['unknown_note'] = '记录不够两条，算不了'
        return out
    if any(b['t'] < a['t'] for a, b in zip(rows, rows[1:])):
        out['unknown_note'] = '记录里的时间有倒退（电脑改过钟或睡过），倒退那几段算不知道'
    running, state, spans = set(), 'model', []
    for a, b in zip(rows, rows[1:]):
        kind = a['kind']
        if kind == 'round.start':
            out['rounds'] += 1
            state, running = 'first', set()
        elif kind == 'tool':
            running.add(a.get('id'))
        elif kind == 'tool_end':
            running.discard(a.get('id'))
        elif kind == 'wait':
            state = 'waiting'
        elif kind == 'turn.end':
            state = 'checking'
        if kind in MODEL and state in ('first', 'waiting'):
            state = 'model'
        gap = b['t'] - a['t']
        what = ('unknown' if gap < 0 else 'tool' if running else state if state in ('first', 'waiting', 'checking') else
                'unknown' if gap > QUIET else 'model')
        gap = max(gap, 0.0)
        out['seconds'][what] += gap
        out['total'] += gap
        spans.append((gap, what, a.get('seq'), b.get('seq')))
    out['seconds'] = {KINDS[k]: round(v, 1) for k, v in out['seconds'].items()}
    out['total'] = round(out['total'], 1)
    out['longest'] = [dict(seconds=round(g, 1), kind=KINDS[w], from_seq=s1, to_seq=s2) for g, w, s1, s2 in sorted(spans, key=lambda x: -x[0])[:5]]
    return out


def of_record(record):
    """The ledger of a job's record folder; a record that cannot be read says so."""
    path = Path(record) / 'events.jsonl'
    try:
        log = [json.loads(line) for line in path.read_text(encoding='utf-8', errors='replace').splitlines() if line.strip().startswith('{')]
    except (OSError, ValueError):
        return dict(total=0.0, seconds={}, rounds=0, longest=[], unknown_note=f'读不了 {path.name}')
    return ledger(log)


if __name__ == '__main__':
    print(json.dumps(of_record(sys.argv[1]), ensure_ascii=False, indent=1))
