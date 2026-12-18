"""用本集的现场记录区分单次放片和按表放片。"""
import json
import re

from . import live
from .main import Bad


def _recent(work, name):
    from .ops import project_entry
    from .word_files import opened

    for suffix in ('.live.jsonl', '.live.1.jsonl'):
        path = project_entry(work, f'.creator/cut/{name}{suffix}')
        if not live.plain_file(path):
            return
        if not path.is_file():
            break
        with opened(work, path.relative_to(work)) as stream:
            start = max(0, stream.seek(0, 2) - 65536)
            stream.seek(start)
            if start:
                stream.readline(65536)
            lines = stream.read(65536).splitlines()
        for line in reversed(lines):
            yield json.loads(line)
        if start:
            return


def third(work, name, me, track, revision):
    """在集锁内读刚落下的 done。记录缺失、断版或换人时不猜。"""
    try:
        count = 0
        for row in _recent(work, name):
            if not isinstance(row, dict):
                return ''
            if row.get('phase') != ('done' if count % 2 == 0 else 'aim'):
                break
            if (row.get('op'), row.get('track'), row.get('seat'), row.get('job')) != (
                    'add', track, me['seat'], me['job']):
                break
            if count % 2 == 0:
                if row.get('single') is not True or row.get('rev') != revision - count // 2:
                    break
                if count == 6:
                    return ''
            count += 1
        if count == 6:
            if not re.fullmatch(r'[\w .-]+', name):
                name = '集名'
            if not re.fullmatch(r'[\w.-]+', track):
                track = '轨号'
            return (f'\n同一轨还有多段要放时，把素材、入点秒数、时长秒数用 Tab 隔开，每段一行，'
                    f'一次放完：cut add "{name}" --rows 单子.tsv --track "{track}"')
    except (Bad, OSError, ValueError, RecursionError):
        pass
    return ''
