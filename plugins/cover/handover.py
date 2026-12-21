"""交片只读取本轮终图的避脸检查结果，不在交片时重复识别人脸。"""

from pathlib import Path
import hashlib
import json
import os
import sys
import tempfile

HANDOVER_LABEL = '封面核对'

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = Path(__file__).resolve().parent.name

from .common import Bad, inside, is_link


def folder(ctx):
    scratch = ctx.get('scratch') or '.creator/scratch'
    return inside(ctx['work'], f'{scratch}/cover', must=False)[1]


def version(path):
    st = path.stat()
    return [st.st_ino, st.st_size, st.st_mtime_ns]


def record(ctx, name, path, missing):
    if name.split('/')[0] not in ('交付', '导出'):
        return
    root = folder(ctx)
    root.mkdir(parents=True, exist_ok=True)
    target = root / ('face_' + hashlib.sha256(name.encode()).hexdigest()[:24] + '.json')
    data = dict(name=name, version=version(path), missing=missing)
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as temp:
        temp.write(json.dumps(data).encode())
    os.replace(temp.name, target)


def handover(given):
    versions, findings = {}, []
    try:
        root = folder(given)
        for mark in root.glob('face_*.json'):
            if is_link(mark) or not mark.is_file() or mark.stat().st_mtime < given['started'] - 1:
                continue
            if mark.stat().st_size > 16384:
                raise ValueError
            data = json.loads(mark.read_bytes())
            name, path = inside(given['work'], data['name'], must=False)
            if name.split('/')[0] not in ('交付', '导出') or not path.is_file():
                continue
            if version(path) != data['version']:
                continue
            versions[mark.relative_to(Path(given['work']).resolve()).as_posix()] = version(mark)
            versions[name] = data['version']
            if data['missing']:
                findings.append(f'未核 {name} 的文字是否遮脸。这版缺有效人脸框或文字框，请核对终图。')
    except (Bad, ValueError, OSError, KeyError, TypeError, RecursionError):
        findings.append('未核，封面避脸记录读不出。请核对终图和草稿目录。')
        answer = [dict(said=x, fixable=False, kind='incomplete', step='封面核对') if '读不出' in x else (x if given.get('strict') is True else dict(said=x, fixable=False)) for x in findings]
        detail = dict(handover=True, files=list(versions), versions=versions, trigger='本轮封面终图避脸检查',
                      state='未核', missing=findings)
        return answer, detail
    answer = findings if given.get('strict') is True else [dict(said=x, fixable=False) for x in findings]
    detail = dict(handover=True, files=list(versions), versions=versions, trigger='本轮封面终图避脸检查',
                  state='未核' if findings else '通过' if versions else '不适用', missing=findings)
    return answer, detail


if __name__ == '__main__':
    answer, detail = handover(json.load(sys.stdin.buffer))
    sys.stderr.buffer.write((json.dumps(detail, ensure_ascii=False) + '\n').encode('utf8'))
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=False).encode('utf8'))
