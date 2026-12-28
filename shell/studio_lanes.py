"""给独立对话准备草稿。只复制普通素材和创作文件，不继承会话、待办或授权。"""
import os
import shutil
import time
import uuid
from pathlib import Path

from core.desk import legacy, project
from plugins.studio import workspace as w
from plugins.studio.assets import changes, walk, stamp, imported, imported_media


def copy_file(source, dest, expected, media_id=None):
    if stamp(source) != expected or (source.stat().st_nlink != 1 and not imported(source, media_id)):
        raise ValueError
    dest.parent.mkdir(exist_ok=True, parents=True)
    w.safe(dest.parent, dest.name)
    with source.open('rb') as inp, dest.open('xb') as out:
        if not os.path.samestat(os.fstat(inp.fileno()), source.stat()):
            raise ValueError
        shutil.copyfileobj(inp, out, 1024*1024)
    if expected != stamp(source) or dest.stat().st_size != source.stat().st_size:
        raise ValueError


def record(work, key):
    return w.private(work, 'lanes', w.ident(key)+'.json')


def get(work, key):
    row = w.read(record(work, key))
    folder = w.safe(work.parent, row['dir'])
    if folder.parent != work.parent or folder.name != '创作草稿-'+key or w.token(folder) != row['identity']:
        raise ValueError
    return row, folder


def manifest(work, inputs, copies=1):
    media = imported_media(work) if inputs != [] else {}
    sources = sorted((rel, stamp(p), p.stat().st_size) for rel,p in walk(work, inputs, media))
    if copies * sum(size for _,_,size in sources) > shutil.disk_usage(work.parent).free - 64*1024*1024:
        raise OSError
    return sources, media, w.digest(sources)


def prepare(work, task, inputs, fingerprint=None):
    # 每份草稿都是完整独立的项目。不要硬链接可写素材，不复制项目配置里的权限和对话。
    row, = w.tasks([task])
    if w.private(work, 'draft.json').exists():
        raise ValueError
    origin = w.token(work)
    legacy.upgrade(Path(work) / '.creator')   # 旧版存的项目先转成现在的写法
    cfg = w.read(w.safe(work, '.creator', 'project.json'))
    viola = cfg['seats']['viola']
    sources, media, mark = manifest(work, inputs)
    if fingerprint and mark != fingerprint:
        raise ValueError
    key = w.new_id()
    dest = w.safe(work.parent, '创作草稿-'+key)
    dest.mkdir()
    try:
        before = {}
        for rel, version, _ in sources:
            target = w.safe(dest, rel)
            copy_file(w.safe(work, rel), target, version, media.get(rel))
            before[rel] = stamp(target)
        cfg_team = {name: dict(seat) for name,seat in cfg['seats'].items()
                    if name != 'viola' and not seat.get('temporary') and not seat.get('temp')}
        project.setup(dest, base=viola['base'], model=viola.get('model'), title=viola.get('title'),
                      trade=viola.get('trade'), read_only=viola.get('read_only'), name=row['name'],
                      plugins=cfg.get('plugins'), team=cfg_team)
        rules = w.safe(work, '.creator', '规矩.md')
        if rules.is_file() and rules.stat().st_nlink == 1 and rules.stat().st_size <= 512000:
            w.safe(dest, '.creator', '规矩.md').write_bytes(rules.read_bytes())
        client = w.client_of(work)
        if client:
            w.write(w.private(dest, 'client.json'), dict(id=client))
        w.write(w.private(dest, 'draft.json'), dict(parent=origin))
        if origin != w.token(work):
            raise ValueError
        w.write(w.private(work, 'base', key+'.json'), before)
        row.update(id=key, dir=dest.name, identity=w.token(dest), at=time.time_ns(), collected=[])
        w.write(record(work, key), row)
    except Exception:
        # 只清理本次创建、还没有交给成员的临时工程。
        if dest.resolve() == dest and dest.parent == work.parent and dest.name == '创作草稿-'+key:
            shutil.rmtree(dest, ignore_errors=True)
        raise
    return dict(id=key, name=row['name'], text=row['text'], folder=str(dest),identity=row['identity'])


def collect(work, key, files):
    chosen = w.files(files)
    row, folder = get(work, key)
    actual = {f['path']: f['version'] for f in changes(work, key, folder)}
    for f in chosen:
        if actual.get(f['path']) != f['version']:
            raise ValueError
    # 不覆盖任何主文件。只在整批都复制完后把临时目录改成收件目录。
    out = w.safe(work, '成品')
    out.mkdir(exist_ok=True)
    bundle = '收稿-' + key[:8] + '-' + w.new_id()[:8]
    dest = w.safe(out, bundle)
    tmp = out / f'.收稿-{uuid.uuid4().hex[:8]}'
    tmp.mkdir()   # 不用 mkdtemp：它建的夹别人打不开，挪出去的文件也跟着打不开
    try:
        for f in chosen:
            copy_file(w.safe(folder, f['path']), w.safe(tmp, f['path']), f['version'])
        if get(work, key)[1] != folder or w.safe(work, '成品', tmp.name) != tmp or dest.exists():
            raise ValueError
        tmp.rename(dest)
    finally:
        if tmp.exists() and tmp.resolve() == tmp and tmp.parent == out:
            shutil.rmtree(tmp, ignore_errors=True)
    rel = dest.relative_to(work).as_posix()
    row['collected'].append(rel)
    w.write(record(work, key), row)
    return dict(path=rel)
