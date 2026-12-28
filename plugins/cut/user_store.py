"""收藏（模板、片头片尾、贴纸、特效、转场、花字和文字动画、滤镜）和「我的模板」存在哪、怎么读写。

收藏和自己存的模板跟着人走、不跟着项目走：软件设了用户文件夹（环境变量 CREATOR_USER_DIR，软件的桌子总会设好）就存在
它下面的 剪辑收藏/；没设（命令行里单跑、测试）就存在这个项目的 .creator/cut/收藏/，回话里说一句「只在这个项目里」。
只写这一个文件夹，先写临时文件再换名，读坏了不拿空表盖掉原文件。
"""
import hashlib
import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .main import Bad

KINDS = {'template': '成片模板', 'opener': '片头片尾', 'sticker': '贴纸', 'fx': '特效', 'transition': '转场', 'style': '花字和文字动画', 'filter': '滤镜'}


class StoreError(Bad):
    pass


def _base(work):
    """收藏文件夹的上一层：软件给的用户文件夹（CREATOR_USER_DIR），没给就是这个项目的 .creator/cut。不从命令参数拼。"""
    given = os.environ.get('CREATOR_USER_DIR', '').strip()
    if given and Path(given).is_absolute() and Path(given).is_dir():
        return Path(given), True
    return Path(work) / '.creator' / 'cut', False


def home(work):
    """(文件夹, 是不是用户自己的)。只写这一个固定的子文件夹：用户文件夹下的 剪辑收藏/，或项目的 .creator/cut/收藏/。"""
    base, mine = _base(work)
    return base / ('剪辑收藏' if mine else '收藏'), mine


def _linked(path):
    """符号链接或目录联接（Windows 的重解析点）。"""
    try:
        return path.is_symlink() or bool(getattr(os.lstat(path), 'st_file_attributes', 0) & 0x400)
    except OSError:
        return False


def inside(work, path):
    """要读写的 path 必须在收藏文件夹里：解析以后还在里面，从用户文件夹往下每一层都不是链接或联接（挡 ..、联接、符号链接把写入引到别处）。
    不在就拒，什么都不写。回 path。"""
    base, _ = _base(work)
    root, _ = home(work)
    try:
        rel = Path(path).relative_to(base)
        real, top = Path(os.path.realpath(path)), Path(os.path.realpath(root))
    except (ValueError, OSError):
        raise StoreError('收藏要写的位置不在收藏文件夹里，没有写。') from None
    if '..' in rel.parts or (real != top and top not in real.parents):
        raise StoreError('收藏要写的位置跑到了收藏文件夹外面，没有写。')
    cur = base
    for part in rel.parts:
        cur = cur / part
        if _linked(cur):
            raise StoreError(f'收藏文件夹里的 {cur.name} 是个链接或联接，指到别处去了，没有写。请用户把它挪走再试。')
    return path


def where_said(work):
    _, mine = home(work)
    return '' if mine else '（软件没告诉用户文件夹在哪，这次存在本项目的 .creator/cut/收藏/ 里，只在这个项目里看得到）'


_THREADS = threading.Lock()


@contextmanager
def _locked(folder):
    """收藏文件夹是各项目、各位成员共用的：读改写期间占着它。同一进程里的线程用线程锁，别的进程用一个只许一家建的锁文件；
    锁文件放了 30 秒还在当作上次没收好，拿掉重来。等 10 秒还轮不到就照实说。"""
    folder.mkdir(parents=True, exist_ok=True)
    flag = folder / '.收藏.lock'
    with _THREADS:
        end = time.monotonic() + 10
        while True:
            try:
                os.close(os.open(flag, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                break
            except FileExistsError:
                try:
                    if time.time() - flag.stat().st_mtime > 30:
                        flag.unlink()
                        continue
                except OSError:
                    pass
            except PermissionError:   # Windows 上锁文件正被删的那一下
                pass
            if time.monotonic() > end:
                raise StoreError('收藏正被别的成员改着，等了 10 秒还没轮到，过一会儿再试。')
            time.sleep(0.02)
        try:
            yield
        finally:
            try:
                flag.unlink()
            except OSError:
                pass


def _replace(tmp, path):
    """换名；Windows 上目标正被别的程序读着时会拒，稍等再试。"""
    for i in range(50):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if i == 49:
                raise
            time.sleep(0.05)


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
        _replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _read(path, empty):
    if not path.exists():
        return empty
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, UnicodeDecodeError):
        raise StoreError(f'收藏文件 {path.name} 读不了（内容坏了或被占着），没有改它。请用户把它挪走再试，软件会新建一份。')
    if not isinstance(data, type(empty)):
        raise StoreError(f'收藏文件 {path.name} 的内容不是该有的样子，没有改它。请用户把它挪走再试。')
    return data


def favs(work):
    folder, _ = home(work)
    inside(work, folder / '收藏.json')
    if not (folder / '收藏.json').exists():
        return {}
    with _locked(folder):
        data = _read(folder / '收藏.json', {})
    return {k: [x for x in v if isinstance(x, str)] for k, v in data.items() if k in KINDS and isinstance(v, list)}


def set_fav(work, kind, name, on=True):
    folder, _ = home(work)
    path = inside(work, folder / '收藏.json')
    with _locked(folder):
        data = _read(path, {})
        have = [x for x in data.get(kind) or [] if isinstance(x, str)]
        if on and name not in have:
            have.insert(0, name)
        if not on:
            have = [x for x in have if x != name]
        data[kind] = have
        _write(path, data)
    return have


def is_fav(work, kind, name):
    try:
        return name in favs(work).get(kind, [])
    except StoreError:
        return False


# ---------- 我的模板 ----------

SAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def mine_dir(work):
    folder, _ = home(work)
    return folder / '我的模板'


def mine_name_ok(name):
    return bool(name) and len(name) <= 40 and not SAFE.search(name) and name == name.strip(' .') and not name.startswith('.')


def mine_list(work):
    folder = mine_dir(work)
    from .tpl_cmd import personal
    out = {}
    try:
        inside(work, folder)
    except StoreError:
        return out   # 被换成链接的「我的模板」文件夹：不读
    if not folder.is_dir():
        return out
    for p in sorted(folder.glob('*/模板.json')):
        try:
            inside(work, p)
            spec = json.loads(p.read_text(encoding='utf-8-sig'))
            if not isinstance(spec, dict) or str(spec.get('name')).casefold() != p.parent.name.casefold():
                continue
            spec = personal(dict(spec, name=p.parent.name), loading=True)
            spec['_dir'] = str(p.parent)
            out[spec['name']] = spec
        except (Bad, OSError, KeyError, TypeError, ValueError, AttributeError, IndexError, ZeroDivisionError):
            continue
    return out


def mine_save(work, spec, files, replace=False):
    """先写滤镜，最后一次换掉模板说明。旧文件还可能有人在用。"""
    if not mine_name_ok(str(spec.get('name') or '')):
        raise StoreError('模板名字不能带 / \\ : * ? " < > | 这些字，不能是 . 开头，最多 40 个字。')
    root = inside(work, mine_dir(work))
    with _locked(root):
        name = spec['name']
        old = next((q for q in root.iterdir() if q.name.casefold() == name.casefold()), None)
        folder = inside(work, old or root / name)
        if old or folder.exists():
            if not replace:
                raise StoreError(f'已经存过叫「{folder.name}」的模板。要盖掉加 --replace，或者换个名字。')
            spec.update(name=folder.name, label=folder.name)
        created = False
        try:
            if old is None:
                folder.mkdir()
                created = True
            return _store_template(work, folder, spec, files)
        except BaseException:
            if created:
                try:
                    folder.rmdir()   # 只撤回本次新建且仍为空的目录
                except OSError:
                    pass
            raise


def _store_template(work, folder, spec, files):
    created = []
    try:
        for data in files.values():
            dest = hashlib.sha256(data).hexdigest() + '.cube'
            target = inside(work, folder / dest)
            if target.exists():
                if target.read_bytes() != data:
                    raise StoreError('已有滤镜文件内容不符，没有覆盖。')
            else:
                tmp = folder / f'.{uuid.uuid4().hex}.tmp'
                try:
                    tmp.write_bytes(data)
                    _replace(tmp, target)
                    created.append(target)
                finally:
                    tmp.unlink(missing_ok=True)
        _write(inside(work, folder / '模板.json'), spec)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return folder
