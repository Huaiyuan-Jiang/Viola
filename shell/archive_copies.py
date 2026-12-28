"""归档中的跨盘副本。检查和删除都在后台做，不让大文件占住窗口。"""
import json
import sys
from pathlib import Path

from plugins.sources import owned


def copies(folder, rows, remove):
    base = folder.resolve(strict=True)
    if base != folder:
        return False
    book = base / '.creator' / '外接片源.json'
    if book.resolve(strict=True) != book:
        return False
    # 用原始清单里的整数。JavaScript 的数字可能装不下 Windows 的文件编号。
    files = json.loads(book.read_text(encoding='utf-8'))['files']
    known = {r['rel'].replace(chr(92), '/'): r for r in files if r.get('how') == 'copy'}
    for rel, src, digest in rows:
        entry = known[rel]
        if (entry['src'] != src or not digest or entry['sha'] != digest or
                not rel.startswith('素材/片源/') or any(x in ('', '.', '..') or ':' in x for x in rel.split('/'))):
            return False
        path, source = base / rel, Path(src)
        if (not source.is_absolute() or source.anchor.startswith(chr(92) * 2) or
                source.resolve(strict=True).is_relative_to(base) or path.resolve(strict=True) != path):
            return False
        target, origin = [entry['dev'], entry['ino']], entry['origin']
        if not origin or origin == target:
            return False
        if remove:
            # 通过已经验证过的文件句柄删，外面的原件同时禁止换名和改写。
            if not owned.discard(path, target, digest, source, origin):
                return False
        else:
            for file, expected in ((source, origin), (path, target)):
                if owned.identity(file.lstat()) != expected or owned.fingerprint(file) != digest:
                    return False
    return True


if __name__ == '__main__':
    try:
        data = json.load(sys.stdin)
        ok = copies(Path(data['base']), data['rows'], data['remove'])
    except (KeyError, TypeError, OSError, ValueError, AttributeError):
        ok = False
    sys.exit(0 if ok else 1)
