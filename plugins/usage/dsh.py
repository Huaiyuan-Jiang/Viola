"""读会话记录（dsh 的 v4 会话和无界面输出流，Kimi 的 wire.jsonl 也走 read_rows）。压缩的 dsh 会话要用可选库 zstandard。"""
import io
import json
from pathlib import Path
MAX_LINE = 8_000_000

def read_rows(path):
    path = Path(path)
    if path.suffix == '.zstd':
        try:
            from compression import zstd
            raw = zstd.open(path, 'rt', encoding='utf-8')
        except ImportError:
            try:
                import zstandard
            except ImportError as exc:
                raise ValueError('此 Python 没有 zstd 支持。请安装可选的 zstandard，或传入已解压 JSONL。') from exc
            raw = io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(path.open('rb')), encoding='utf-8')
    else:
        raw = path.open(encoding='utf-8-sig')
    rows = []
    with raw:
        size = 0
        while line := raw.readline(MAX_LINE + 1):   # one line read at most this far: a huge one is turned down before it is all in memory
            if len(line) > MAX_LINE:
                raise ValueError('记录里有一行超过 8MB，不像会话记录，没有读完。')
            size += len(line)
            if size > 128_000_000:
                raise ValueError('记录超过 128MB，请只传一个会话。')
            if not line.strip():
                continue
            try:
                r = json.loads(line)
                if not isinstance(r, dict):
                    raise ValueError()
                rows.append(r)
            except (ValueError, TypeError) as exc:
                raise ValueError('记录包含损坏或未写完的 JSON 行，无法给出完整统计。') from exc
    return rows

def parse_session(rows):
    calls = {}
    ends = []
    retries = []
    open_turn = False
    for i,r in enumerate(rows):
        t, d = r.get('type'), r.get('data') or {}
        if t == 'turn/start' or t == 'status' and r.get('phase') == 'turn_start':
            open_turn = True
        if t == 'assistant/message' and isinstance(d.get('usage'), dict):
            calls[(d.get('turn'), d.get('step', i))] = d['usage']
        elif t == 'status' and r.get('phase') == 'step_end' and isinstance(r.get('usage'), dict):
            calls[(r.get('turn'), r.get('step', i))] = r['usage']
        if t == 'turn/end':
            ends.append(d)
            open_turn = False
        elif t == 'status' and r.get('phase') == 'turn_end':
            ends.append(r)
            open_turn = False
        if t == 'llm/retry':
            retries.append(d.get('failure'))
    raw = None
    if ends and not open_turn:
        reason = ends[-1].get('reason')
        kind = reason.get('kind') if isinstance(reason, dict) else reason
        if kind not in ('completed','done','stop',None):
            raw = reason
    keys = {'input': 'inputTokens', 'output': 'outputTokens', 'cache_read': 'cacheReadTokens', 'cache_write': 'cacheWriteTokens', 'total': 'totalTokens'}
    return list(calls.values()), len(ends), raw, bool(ends) and not open_turn, keys, retries[-1] if retries else None
