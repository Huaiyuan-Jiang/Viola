"""交片时核这一轮交的文稿里引用的编号和逐页清单的页码（规则在 refs.py），文稿自己的日期和运行日期（dates.py）。只读项目内这一轮写的文字文件。"""
import json
import sys
from pathlib import Path

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = Path(__file__).resolve().parent.name

from . import dates, refs

TEXTS = ('.md', '.txt')
MOST_DOCS, MOST_BYTES = 40, 2 * 1024 * 1024


def handed(work, started):
    """This job's text documents: in 交付/ and 导出/ (any depth) and at the top of the project, never through a link out of it."""
    root = Path(work).resolve()
    found = []
    for folder, deep in ((root / '交付', True), (root / '导出', True), (root, False)):
        if not folder.is_dir() or folder.is_symlink():
            continue
        for p in sorted(folder.rglob('*') if deep else folder.iterdir()):
            try:
                if (p.suffix.lower() in TEXTS and p.is_file() and not p.is_symlink() and p.stat().st_mtime >= started - 1
                        and p.stat().st_size <= MOST_BYTES and p.resolve().is_relative_to(root)):
                    found.append(p)
            except OSError:
                continue
            if len(found) >= MOST_DOCS:
                return found
    return found


def handover(given):
    root, out, guessed = Path(given['work']).resolve(), [], []   # sure ones, only told ones
    try:
        started = float(given['started'])
        docs = handed(root, started)
    except (OSError, ValueError, KeyError, TypeError):
        docs = []
        guessed.append('这次没能列出交付文稿，请检查交付和导出文件夹。')
    for p in docs:
        rel = p.relative_to(root).as_posix()
        try:
            text = p.read_text(encoding='utf-8-sig', errors='replace')
            for said, sure in refs.checked(root, rel, text, given.get('task') or '', since=started):
                (out if sure else guessed).append(said)
            for said, hard in dates.checked(rel, text, started, given.get('task') or ''):
                (out if hard else guessed).append(said)
        except (OSError, ValueError, KeyError, TypeError):
            guessed.append(f'{rel} 没能查完，请确认文件还在并能打开，再核对页码、编号和日期。')
    # 严档都退回。宽档：对着这份交付自己的文件和页核出的编号、页码也退回，并进那一次；别的编号和日期拿不准，只告诉用户，不因为猜错把活退回
    if given.get('strict') is True:
        return out + guessed
    return [dict(said=x, fixable=True, sure=True) for x in out] + [dict(said=x, fixable=False) for x in guessed]


if __name__ == '__main__':
    answer = handover(json.loads(sys.stdin.buffer.read().decode('utf-8')))
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode('utf-8'))
