"""场景文件：在项目哪儿、读写、查名字、按时间算出每样东西在哪（格式见插件 README 和场景格式文档）。"""
import datetime
import errno
import uuid
import tempfile
from contextlib import contextmanager
import json
import math
import os
import re
import stat
from pathlib import Path

from . import geom as g

DIR = '白模'
OUT = '白模/出图'
MAX_BYTES = 4 * 1024 * 1024
LIMITS = dict(objects=2000, cameras=64, shots=200, keys=500, depth=32)
KINDS = ('box', 'cylinder', 'sphere', 'cone', 'plane', 'person', 'light', 'group', 'stairs', 'ramp', 'arch', 'torus', 'halfcyl', 'model')
EXTRA = ('stairs', 'ramp', 'arch', 'torus', 'halfcyl')
ROUGH_MODEL_TRIS = 20000   # 糙画法里导入的模型超过这么多三角面就画成外框一块（出片快）
WORLD = {'sky': '#c9d3dc', 'ground': '#9a9a92', 'ambient': 0.45}
ASPECTS = {'16:9': 16 / 9, '9:16': 9 / 16, '1:1': 1.0, '4:3': 4 / 3, '3:4': 3 / 4, '2.39:1': 2.39, '21:9': 21 / 9}


class Bad(Exception):
    """给成员看的错：说清原因和下一步。"""
    code = 1


class NoShots(Bad):
    editor_code = 65


class EncoderMissing(Bad):
    editor_code = 69


class EncodingFailed(Bad):
    editor_code = 70


class SaveFailed(Bad):
    editor_code = 73


class FilmRunning(Bad):
    code = 74


class FilmStopped(Bad):
    pass


class EncoderUnconfirmed(EncodingFailed):
    pass


class FilmTimeout(Bad):
    """预演出片超时或本轮时间用完。编辑页用这个返回码识别可续做的任务。"""
    code = 75


# ---------- 项目里的路径（凡是要读写的都查：不出项目、路上不是链接或联接） ----------

def _is_link(p):
    try:
        info = os.lstat(p)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) in (0xA0000003, 0xA000000C)


def safe_dir(work, rel, make=True):
    """项目里的一个固定文件夹：路上任何一层是链接或联接、真实位置出了项目，都不碰。"""
    root = Path(work).resolve()
    here = root
    for part in [x for x in rel.split('/') if x]:
        here = here / part
        if _is_link(here):
            raise Bad(f'项目里的 {rel} 是链接或目录联接，指到了别处，不往里面读写。请用户把它换成普通文件夹。')
    if make:
        here.mkdir(parents=True, exist_ok=True)
    real = here.resolve()
    if real != root and root not in real.parents:
        raise Bad(f'项目里的 {rel} 真实位置在项目外面，不读也不写。')
    return here


def inside(work, rel, what='文件'):
    """成员给的一个项目里的文件（相对路径）：绝对路径、..、出项目、.creator 内部、链接一律不收。"""
    raw = str(rel).replace('\\', '/').strip()
    parts = [x for x in raw.split('/') if x not in ('', '.')]
    if not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts:
        raise Bad(f'{what}要写项目文件夹里的相对路径，比如 白模/镜头单.txt。你写的是 {raw!r}。')
    if parts[0].lower() == '.creator' and not (len(parts) > 1 and parts[1].lower() == 'scratch'):
        raise Bad(f'{"/".join(parts)} 在 .creator 里，是软件自己的内部文件，不读（.creator/scratch 除外）。')
    root = Path(work).resolve()
    here = root
    for part in parts:
        here = here / part
        if _is_link(here):
            raise Bad(f'{"/".join(parts)} 路上有链接或目录联接，指到了别处，不读。')
    real = here.resolve()
    if root not in real.parents:
        raise Bad(f'{"/".join(parts)} 指到了项目外面，不读。')
    if not real.is_file():
        raise Bad(f'项目里没有 {"/".join(parts)}。路径相对项目文件夹写。')
    return real


def scene_name(given):
    name = str(given or '').replace('\\', '/').strip().strip('/')
    if name.startswith(DIR + '/'):
        name = name[len(DIR) + 1:]
    if name.lower().endswith('.json'):
        name = name[:-5]
    # Windows 即使加了扩展名，仍会把首段当作设备名。
    stem = name.partition('.')[0].rstrip(' ')
    device = re.fullmatch(r'(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])', stem, re.I)
    if device:
        raise Bad(f'场景名写错了。Windows 把「{stem}」留作设备名，请换一个名字。')
    if (not name or name.startswith(('.', '-')) or name.endswith(('.', ' '))
            or name != name.strip() or re.search(r'[/:*?"<>|\x00-\x1f]', name) or len(name) > 60):
        raise Bad(f'场景名写错了：{given!r}。场景名就是 白模/ 里的文件名，不带 .json、不带 / ，不以 . 或 - 开头，比如 两人对话。看写法用 previs 子命令 -h。')
    return name


def scene_path(work, name):
    folder = safe_dir(work, DIR)
    p = folder / f'{name}.json'
    if _is_link(p):
        raise Bad(f'白模/{name}.json 是链接，指到了别处，不读也不写。')
    return p


def list_scenes(work):
    folder = Path(work) / DIR
    if not folder.is_dir() or _is_link(folder):
        return []
    names = []
    for p in folder.glob('*.json'):
        try:
            if scene_name(p.name) == p.stem and p.is_file() and not _is_link(p):
                names.append(p.stem)
        except Bad:
            continue
    return sorted(names)


def blank(name):
    return {'format': 'creator-previs', 'version': 1, 'name': name, 'fps': 24, 'aspect': '16:9', 'world': dict(WORLD),
            'objects': [], 'cameras': [], 'shots': [], 'rev': 0, 'updated_by': ''}


def _check_depth(value, level=0):
    # 有些 JSON 能读入，但在复制未知字段或缩进写回时才耗尽调用栈。
    if level > 128:
        raise RecursionError
    for part in value.values() if isinstance(value, dict) else value:
        if isinstance(part, (list, dict)):
            _check_depth(part, level + 1)


def read_scene(p):
    """读场景或历史快照。强制重建和保存前核对版本也走同一入口。"""
    try:
        with p.open('rb') as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise Bad(f'{p.name} 超过 4 MB，不打开。')
        doc = json.loads(data.decode('utf-8-sig'))
        if not isinstance(doc, dict):
            raise Bad(f'{p.name} 最外层不是一个对象，不是白模场景文件。')
        _check_depth(doc)
        if _fin(doc.get('version'), default=1) > 1:
            raise Bad(f'{p.name} 是新版软件存的（第 {doc.get("version")} 版格式），这一版只能看不能改。')
    except RecursionError as e:
        raise Bad(f'{p.name} 的 JSON 嵌套太深，无法读取。原文件没有改动。') from e
    except (ValueError, OverflowError) as e:
        raise Bad(f'{p.name} 不是正确的 JSON（{str(e)[:80]}）。请修复文件或另建场景。') from e
    except OSError as e:
        raise Bad(f'无法读取 {p.name}。{e.strerror or e}。') from e
    return doc


def load(work, name):
    p = scene_path(work, name)
    if not p.is_file():
        have = list_scenes(work)
        tip = f'现有的：{"、".join(have)}。' if have else '还没有场景，先 previs new 场景名 --preset 客厅 建一个。'
        raise Bad(f'没有 白模/{name}.json。{tip}')
    doc = read_scene(p)
    tame(doc)
    doc['_work'] = str(work)   # 画导入的模型时要按项目找文件；存盘时带下划线的键不写
    doc['rev'] = rev_of(doc)
    doc['_rev_read'] = doc['rev']
    return doc


# ---------- 读进来先整理：编辑页、手改写坏的字段换成能用的值，认不出的字段原样留着 ----------

def _fin(v, lo=None, hi=None, default=0.0):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return float(default) if isinstance(default, (int, float)) and not isinstance(default, bool) else default
    v = float(v)
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def _vec(v, default, lo=-10000.0, hi=10000.0):
    if not isinstance(v, (list, tuple)):
        return list(default)
    out = [_fin(x, lo, hi, d) for x, d in zip(list(v)[:3] + [None] * 3, default)]
    return out


def _color(v, default):
    return v.lower() if isinstance(v, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', v) else default


def _str(v, default=None, n=80):
    if isinstance(v, str):
        return v[:n]
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        return str(v)
    return default


def _joints(v):
    if not isinstance(v, dict):
        return {}
    return {j: _vec(v[j], (0, 0, 0), -360, 360) for j in g.JOINTS if j in v}


def _keys(v, cam=False):
    out = []
    for k in (v if isinstance(v, list) else [])[:LIMITS['keys']]:
        if not isinstance(k, dict) or _fin(k.get('t'), default=None) is None:
            continue
        k = dict(k)
        k['t'] = _fin(k['t'], 0, 36000)
        for f in ('pos', 'rot', 'look_at'):
            if f in k:
                if k[f] is None and f == 'look_at':
                    continue
                k[f] = _vec(k[f], (0, 0, 0))
        if 'joints' in k:
            k['joints'] = _joints(k['joints'])
        if 'pose' in k:
            k['pose'] = _str(k['pose'], '自定义', 40)
        if 'hidden' in k:
            k['hidden'] = k['hidden'] is True
        for f in ('lens', 'roll'):
            if f in k:
                k[f] = _fin(k[f], 4 if f == 'lens' else -180, 1200 if f == 'lens' else 180, 35 if f == 'lens' else 0)
        out.append(k)
    out.sort(key=lambda k: k['t'])
    return out


def tame(doc):
    w = doc.get('world') if isinstance(doc.get('world'), dict) else {}
    doc['world'] = dict(w, sky=_color(w.get('sky'), WORLD['sky']),
                        ground=None if 'ground' in w and w['ground'] is None else _color(w.get('ground'), WORLD['ground']),
                        ambient=_fin(w.get('ambient'), 0, 1, WORLD['ambient']))
    doc['fps'] = int(_fin(doc.get('fps'), 1, 60, 24))
    if not isinstance(doc.get('aspect'), str) or doc['aspect'] not in ASPECTS:
        doc['aspect'] = '16:9'
    seen = set()

    def ok_id(x):
        i = _str(x.get('id'), None, 40) if isinstance(x, dict) else None
        if not i or i in seen:
            return None
        seen.add(i)
        return i
    objs = []
    for o in (doc.get('objects') if isinstance(doc.get('objects'), list) else []):
        i = ok_id(o)
        if i is None or len(objs) >= LIMITS['objects']:
            continue
        o = dict(o, id=i)
        o['name'] = _str(o.get('name'), i)
        o['kind'] = _str(o.get('kind'), 'box', 20)
        o['parent'] = _str(o.get('parent'), None, 40)
        if o['parent'] is None:
            o.pop('parent')
        o['pos'] = _vec(o.get('pos'), (0, 0, 0))
        o['rot'] = _vec(o.get('rot'), (0, 0, 0), -36000, 36000)
        if o['kind'] not in ('person', 'group', 'light') or 'size' in o:
            o['size'] = _vec(o.get('size'), (1, 1, 1), 0.001, 1000) if o['kind'] != 'plane' else _vec(o.get('size'), (1, 1, 0), 0, 1000)
        if 'color' in o or o['kind'] not in ('group', 'light'):
            o['color'] = _color(o.get('color'), '#888888' if o['kind'] != 'person' else '#7f8fa6')
        if o.get('hidden') is True:
            o['hidden'] = True
        else:
            o.pop('hidden', None)
        if o['kind'] == 'person':
            width = _fin(o.get('buildScale'), .8, 1.25, 1.0)
            if width == 1:
                o.pop('buildScale', None)
            else:
                o['buildScale'] = width
            o['height'] = _fin(o.get('height'), 0.3, 3.0, 1.75)
            o['pose'] = _str(o.get('pose'), '站', 40)
            o['joints'] = _joints(o.get('joints'))
        if o['kind'] == 'light':
            lt = o.get('light') if isinstance(o.get('light'), dict) else {}
            o['light'] = dict(lt, type=lt.get('type') if lt.get('type') in ('sun', 'point', 'spot') else 'point',
                              power=_fin(lt.get('power'), 0, 3, 1.0), color=_color(lt.get('color'), '#ffffff'), cone=_fin(lt.get('cone'), 1, 179, 45))
        if 'look_at' in o:
            if o['look_at'] is None or not isinstance(o['look_at'], (list, tuple)):
                o.pop('look_at')
            else:
                o['look_at'] = _vec(o['look_at'], (0, 0, 0))
        if 'keys' in o:
            o['keys'] = _keys(o['keys'])
            if not o['keys']:
                o.pop('keys')
        if 'draw' in doc and doc['draw'] not in DRAWS:
            doc.pop('draw')
        if 'cutaway' in o:
            if o['cutaway'] is True:
                o['cutaway'] = True
            else:
                o.pop('cutaway')
        if o['kind'] == 'stairs':
            o['steps'] = g.steps_of(o)
        if o['kind'] == 'arch':
            sx_, _, sz_ = o.get('size') or (1, 1, 1)
            o['opening'] = list(g.opening_of(o, sx_, sz_))
        if o['kind'] == 'model':
            o['file'] = _str(o.get('file'), '', 300)
            if o.get('up') not in ('y', 'z'):
                o.pop('up', None)
        if 'seats' in o:
            o['seats'] = [_vec(x, (0, 0, 0)) for x in (o['seats'] if isinstance(o['seats'], list) else [])[:16]]
        objs.append(o)
    doc['objects'] = objs
    cams = []
    for c in (doc.get('cameras') if isinstance(doc.get('cameras'), list) else []):
        i = ok_id(c)
        if i is None or len(cams) >= LIMITS['cameras']:
            continue
        c = dict(c, id=i, name=_str(c.get('name'), i), pos=_vec(c.get('pos'), (0, -5, 1.5)), lens=_fin(c.get('lens'), 4, 1200, 35),
                 sensor=_fin(c.get('sensor'), 1, 100, 36))
        if c.get('look_at') is not None:
            c['look_at'] = _vec(c['look_at'], (0, 0, 1))
        else:
            c.pop('look_at', None)
            c['rot'] = _vec(c.get('rot'), (90, 0, 0), -36000, 36000)
        if 'roll' in c:
            c['roll'] = _fin(c['roll'], -180, 180, 0)
        cams.append(c)
    doc['cameras'] = cams
    shots = []
    for s in (doc.get('shots') if isinstance(doc.get('shots'), list) else []):
        i = ok_id(s)
        if i is None or len(shots) >= LIMITS['shots']:
            continue
        s = dict(s, id=i, name=_str(s.get('name'), i), camera=_str(s.get('camera'), '', 40), duration=_fin(s.get('duration'), 0.04, 600, 3.0))
        if s.get('ease') not in ('smooth', 'linear', 'hold'):
            s['ease'] = 'smooth'
        if 'handheld' in s and s['handheld'] not in HANDHELD:
            s.pop('handheld')
        if 'keys' in s:
            s['keys'] = _keys(s['keys'], True)
        for f in ('move', 'note'):
            if f in s and _str(s[f]) is None:
                s.pop(f)
        if 'framing' in s and not isinstance(s['framing'], dict):
            s.pop('framing')
        if isinstance(s.get('framing'), dict):
            fr_ = s['framing']
            fr_['on'] = [x for x in (fr_.get('on') if isinstance(fr_.get('on'), list) else []) if isinstance(x, str)]
            fr_['with'] = [x for x in (fr_.get('with') if isinstance(fr_.get('with'), list) else []) if isinstance(x, str)]
            if not isinstance(fr_.get('rig'), str):
                fr_['rig'] = '中景'
            for f in ('angle', 'elev', 'lens'):
                if f in fr_:
                    fr_[f] = _fin(fr_[f], -360 if f != 'lens' else 4, 360 if f != 'lens' else 1200, 0 if f != 'lens' else 35)
            if 'side' in fr_ and not isinstance(fr_['side'], str):
                fr_.pop('side')
        shots.append(s)
    doc['shots'] = shots
    return doc


def rev_of(doc):
    r = doc.get('rev') if isinstance(doc, dict) else 0
    return int(r) if isinstance(r, (int, float)) and not isinstance(r, bool) and 0 <= r < 1e15 else 0


def _owner_dead(pid):
    """只有能肯定进程已退出才回真。查不到权限、进程号已复用时保留锁。"""
    if not 0 < pid <= 0xffffffff:
        return False
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        api = ctypes.WinDLL('kernel32', use_last_error=True)
        api.OpenProcess.restype = wintypes.HANDLE
        handle = api.OpenProcess(0x00100000, False, wintypes.DWORD(pid))  # SYNCHRONIZE
        if not handle:
            return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER，无此进程
        try:
            return api.WaitForSingleObject(wintypes.HANDLE(handle), 0) == 0
        finally:
            api.CloseHandle(wintypes.HANDLE(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, OverflowError):
        pass
    return False


def _release(lock, marker):
    try:
        if _is_link(lock):
            return
        if marker:
            (lock / marker).unlink()
        lock.rmdir()
    except OSError:
        pass  # 不能清理时保留现场，不能把已经写好的场景报成没存成。


def _recover(lock):
    try:
        if _is_link(lock):
            return
        with os.scandir(lock) as items:
            entry = next(items, None)
            if next(items, None) is not None:
                return
        if entry is None:
            _release(lock, None)
            return
        match = re.fullmatch(r'owner-([1-9][0-9]{0,9})-[0-9a-f]{32}', entry.name)
        if (match and entry.is_file(follow_symlinks=False) and not _is_link(Path(entry.path))
                and entry.stat(follow_symlinks=False).st_size == 0 and _owner_dead(int(match[1]))):
            _release(lock, entry.name)
    except OSError:
        pass


@contextmanager
def editing(work, name):
    lock = scene_path(work, name).with_suffix('.json.saving')
    stage = lock.parent / f'.saving-{uuid.uuid4().hex[:8]}'
    stage.mkdir()   # 不用 mkdtemp：断在半路留下的锁，换个人就收不掉
    marker = f'owner-{os.getpid()}-{uuid.uuid4().hex}'
    try:
        (stage / marker).touch(exist_ok=False)
        for attempt in range(2):
            try:
                stage.rename(lock)  # 先放好标记，窗口和插件都不会看见正在建立的空锁。
                break
            except OSError as exc:
                if exc.errno not in (errno.EEXIST, errno.ENOTEMPTY) and not lock.exists():
                    raise
                if attempt:
                    raise Bad('有人正在保存这个场景，请稍后重试。') from None
                _recover(lock)
    except BaseException:
        _release(stage, marker)
        raise
    try:
        yield
    finally:
        _release(lock, marker)


def save(work, name, doc, who, before=None):
    with editing(work, name):
        save_locked(work, name, doc, who, before)


def save_locked(work, name, doc, who, before=None):
    p = scene_path(work, name)
    now = rev_of(read_scene(p)) if p.is_file() else None
    if now != doc.get('_rev_read'):
        raise Bad('用户刚在编辑页里改了这个场景，这条命令没写进去。请重新读取后再试。')
    for s in doc['shots']:
        s.pop('_note', None)
    doc['rev'] = rev_of(doc) + 1
    doc['updated_by'] = who or 'owner'
    doc['updated_at'] = datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat(timespec='seconds')
    data = json.dumps({k: v for k, v in doc.items() if not str(k).startswith('_')}, ensure_ascii=False, indent=1).encode('utf-8')
    if len(data) > MAX_BYTES:
        raise Bad('场景超过 4 MB 了，没存。删掉一些东西再试。')
    tmp = tempfile.NamedTemporaryFile(dir=p.parent, delete=False)
    try:
        with tmp:
            tmp.write(data)
        history = before() if before else None
        try:
            os.replace(tmp.name, p)
        except OSError:
            if history:
                history.unlink(missing_ok=True)
            raise
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    doc['_rev_read'] = doc['rev']


# ---------- 编号和找东西 ----------

def new_id(doc, prefix='o'):
    used = {str(x.get('id')) for k in ('objects', 'cameras', 'shots') for x in doc[k]}
    n = 1
    while f'{prefix}{n}' in used:
        n += 1
    return f'{prefix}{n}'


def unique_name(doc, want, pool=('objects', 'cameras', 'shots')):
    names = {str(x.get('name')) for k in pool for x in doc[k]}
    if want not in names:
        return want
    n = 2
    while f'{want}{n}' in names:
        n += 1
    return f'{want}{n}'


def by_id(doc):
    return {o['id']: o for o in doc['objects']}


def find(doc, name, kinds=None, pool='objects', *, exact=False):
    """按名字或 id 找；找不到就列出相近的。"""
    items = sorted(doc[pool], key=lambda o: bool(o.get('parent')))   # 先找最上层的，子物体（桌腿之类）重名不要紧
    if kinds:
        items = [o for o in items if o.get('kind') in kinds]
    for o in items:
        if str(o.get('name')) == str(name) or str(o.get('id')) == str(name):
            return o
    near = [str(o.get('name')) for o in items if str(name) in str(o.get('name')) or str(o.get('name')) in str(name)]
    if not exact and len(near) == 1:
        return next(o for o in items if str(o.get('name')) == near[0])
    allnames = [str(o.get('name')) for o in items if o.get('parent') in (None, '') or pool != 'objects']
    what = {'objects': '东西', 'cameras': '镜头', 'shots': '分镜'}[pool]
    raise Bad(f'场景里没有叫「{name}」的{what}。' + (f'有：{"、".join(allnames[:30])}。' if allnames else '现在一个都没有。'))


def children(doc, oid):
    return [o for o in doc['objects'] if o.get('parent') == oid]


def remove_tree(doc, oid):
    gone = {oid}
    changed = True
    while changed:
        changed = False
        for o in doc['objects']:
            if o.get('parent') in gone and o['id'] not in gone:
                gone.add(o['id'])
                changed = True
    doc['objects'] = [o for o in doc['objects'] if o['id'] not in gone]
    return gone


# ---------- 时间 ----------

def shot_starts(doc):
    """每一镜在整场时间里从第几秒开始。"""
    t, out = 0.0, []
    for s in doc['shots']:
        out.append(t)
        t += dur(s)
    return out, t


def frame_count(shot, start, fps):
    # 镜头首尾在整场时间上取整，出片、剪辑表和回话共用。
    return max(1, round((start + dur(shot)) * fps) - round(start * fps))


def dur(s):
    try:
        d = float(s.get('duration') or 0)
    except (TypeError, ValueError):
        d = 0
    return min(600.0, max(0.04, d if math.isfinite(d) else 3.0))


def num3(v, default=(0, 0, 0)):
    try:
        out = [float(x) for x in list(v)[:3]]
        out += list(default)[len(out):]
        if all(math.isfinite(x) and abs(x) <= 10000 for x in out):
            return tuple(out)
    except (TypeError, ValueError):
        pass
    return tuple(float(x) for x in default)


def _lerp(a, b, k):
    return tuple(x + (y - x) * k for x, y in zip(a, b))


def state_at(o, t):
    """物体在整场第 t 秒：pos、rot、joints、hidden（关键帧之间位置直线插，姿势到点换）。"""
    st = {'pos': num3(o.get('pos')), 'rot': num3(o.get('rot')), 'joints': o.get('joints'), 'pose': o.get('pose'),
          'hidden': bool(o.get('hidden'))}
    keys = [k for k in (o.get('keys') or []) if isinstance(k, dict) and isinstance(k.get('t'), (int, float))][:LIMITS['keys']]
    if not keys:
        return st
    keys.sort(key=lambda k: k['t'])
    prev = keys[0]
    for k in keys:
        if k['t'] <= t:
            prev = k
    nxt = next((k for k in keys if k['t'] > t), None)
    a = num3(prev.get('pos'), st['pos'])
    r = num3(prev.get('rot'), st['rot'])
    if nxt is not None and t >= keys[0]['t']:
        span = nxt['t'] - prev['t']
        k = (t - prev['t']) / span if span > 1e-9 else 0
        a = _lerp(a, num3(nxt.get('pos'), a), k)
        r = _lerp(r, num3(nxt.get('rot'), r), k)
    st['pos'], st['rot'] = a, r
    for f in ('joints', 'pose', 'hidden'):
        for kk in keys:
            if kk['t'] <= t and f in kk:
                st[f] = kk[f]
    st['hidden'] = bool(st['hidden'])
    return st


def world_xf(doc, t):
    """整场第 t 秒每个物体的世界坐标系和状态：{id: (Xf, 状态)}，看不见的不在里面。"""
    objs = by_id(doc)
    states = {oid: state_at(o, t) for oid, o in objs.items()}
    out, busy = {}, set()

    def xf(oid, depth=0):
        if oid in out:
            return out[oid][0]
        if oid in busy or depth > LIMITS['depth']:
            return None
        busy.add(oid)
        o, st = objs[oid], states[oid]
        base = g.Xf()
        par = o.get('parent')
        if par:
            if par not in objs:
                par = None
            else:
                base = xf(par, depth + 1)
                if base is None:
                    busy.discard(oid)
                    return None
        me = base.then(g.euler(st['rot']), st['pos'])
        busy.discard(oid)
        out[oid] = (me, st)
        return me
    for oid in objs:
        xf(oid)

    def hidden(oid, depth=0):
        o = objs.get(oid)
        if o is None or depth > LIMITS['depth']:
            return False
        return states[oid]['hidden'] or (bool(o.get('parent')) and hidden(o.get('parent'), depth + 1))
    return {oid: v for oid, v in out.items() if not hidden(oid)}


# ---------- 镜头在镜内第 t 秒 ----------

def ease_u(t, d, mode):
    if mode == 'linear' or d <= 0:
        return t
    x = max(0.0, min(1.0, t / d))
    return d * x * x * (3 - 2 * x)


HANDHELD = {   # 档：(位置幅度 米, 角度幅度 度, 三个频率 Hz)。breath 只有一点呼吸感，看不出抖
    'none': (0.0, 0.0, (0, 0, 0)),
    'breath': (0.001, 0.018, (0.08, 0.13, 0.21)),
    'light': (0.0025, 0.05, (0.12, 0.19, 0.29)),
    'medium': (0.005, 0.12, (0.22, 0.37, 0.57)),
    'strong': (0.015, 0.35, (0.34, 0.6, 0.91)),
}


def _wobble(t, k, f):
    """第 k 路的慢漂移，-1 到 1 之间。编辑页照同一个式子算（场景格式第 8 节）。"""
    return (0.5 * math.sin(2 * math.pi * f[0] * t + 1.3 * k) + 0.3 * math.sin(2 * math.pi * f[1] * t + 2.1 * k + 0.7)
            + 0.2 * math.sin(2 * math.pi * f[2] * t + 0.9 * k + 1.9))


def camera_at(doc, shot, t, shake_t=None):
    """这一镜第 t 秒（镜内时间）镜头的 pos、look_at 或 rot、lens、roll、sensor，叠上手持（handheld）。
    shake_t 给了就按它算手持（出片时呼吸档每 0.25 秒更新一次，动不到 0.1 像素，静止镜头照样能重用画面）。"""
    c = _camera_path(doc, shot, t)
    t = t if shake_t is None else shake_t
    level = HANDHELD.get(shot.get('handheld') or 'none')
    if not level or not level[0]:
        return c
    amp, ang, f = level
    c = dict(c)
    c['pos'] = tuple(c['pos'][i] + amp * _wobble(t, i, f) for i in range(3))
    yaw, pitch = ang * _wobble(t, 3, f), ang * _wobble(t, 4, f)
    if c.get('look_at') is not None:
        fwd = g.sub(c['look_at'], c['pos'])
        dist = g.length(fwd) or 1.0
        right = g.cross(g.norm(fwd), (0, 0, 1))
        right = g.norm(right) if g.length(right) > 1e-6 else (1.0, 0.0, 0.0)
        up = g.cross(right, g.norm(fwd))
        c['look_at'] = g.add(c['look_at'], g.add(g.scale(right, dist * math.tan(math.radians(yaw))), g.scale(up, dist * math.tan(math.radians(pitch)))))
    else:
        r = c['rot']
        c['rot'] = (r[0] + pitch, r[1], r[2] - yaw)
    return c


def _camera_path(doc, shot, t):
    """这一镜第 t 秒（镜内时间）照关键帧插出来的镜头，不带手持。"""
    cams = {c['id']: c for c in doc['cameras']}
    cam = cams.get(shot.get('camera'))
    if cam is None:
        raise Bad(f'分镜「{shot.get("name") or shot.get("id")}」用的镜头 {shot.get("camera")} 不在场景里。用 previs shot 重新架一个。')
    base = {'pos': num3(cam.get('pos'), (0, -5, 1.5)), 'look_at': num3(cam['look_at']) if cam.get('look_at') is not None else None,
            'rot': num3(cam.get('rot'), (90, 0, 0)), 'lens': float(cam.get('lens') or 35), 'roll': float(cam.get('roll') or 0),
            'sensor': float(cam.get('sensor') or 36)}
    keys = [k for k in (shot.get('keys') or []) if isinstance(k, dict) and isinstance(k.get('t'), (int, float))][:LIMITS['keys']]
    if len(keys) < 2:
        return base
    keys.sort(key=lambda k: k['t'])
    mode = shot.get('ease') or 'smooth'
    d = dur(shot)
    u = ease_u(t, d, mode)
    full = []
    last = dict(base)
    for k in keys:
        st = dict(last)
        st['pos'] = num3(k.get('pos'), last['pos'])
        if k.get('look_at') is not None:
            st['look_at'] = num3(k['look_at'])
        elif k.get('rot') is not None:
            st['look_at'], st['rot'] = None, num3(k['rot'])
        for f in ('lens', 'roll'):
            if isinstance(k.get(f), (int, float)):
                st[f] = float(k[f])
        full.append((float(k['t']), st))
        last = st
    if u <= full[0][0]:
        return full[0][1]
    if u >= full[-1][0]:
        return full[-1][1]
    for (ta, a), (tb, b) in zip(full, full[1:]):
        if ta <= u <= tb:
            if mode == 'hold':
                return a
            k = (u - ta) / (tb - ta) if tb > ta else 0
            out = dict(a)
            out['pos'] = _lerp(a['pos'], b['pos'], k)
            if a['look_at'] is not None and b['look_at'] is not None:
                out['look_at'] = _lerp(a['look_at'], b['look_at'], k)
            elif a['look_at'] is None and b['look_at'] is None:
                out['rot'] = _lerp(a['rot'], b['rot'], k)
            out['lens'] = a['lens'] + (b['lens'] - a['lens']) * k
            out['roll'] = a['roll'] + (b['roll'] - a['roll']) * k
            return out
    return full[-1][1]


def aspect(doc):
    return ASPECTS.get(str(doc.get('aspect') or '16:9'), 16 / 9)


# ---------- 拆成多边形 ----------

def cut_box(o, xf):
    sx, sy, sz = num3(o.get('size'), (1, 1, 1))
    return g.bbox_of([xf.pt((a, b, c)) for a in (-sx / 2, sx / 2) for b in (-sy / 2, sy / 2) for c in (0, sz)])


def cut_away(o, xf, view, center):
    """cutaway 的墙：镜头站在墙外（和屋子中心隔着这堵墙），或者镜头就在墙里，这一帧就不画它。
    在屋里往这面墙拍，墙照画，外面的天和地不会穿帮。"""
    if not view or not o.get('cutaway') or center is None:
        return False
    lo, hi = cut_box(o, xf)
    cam = view[0]
    if all(lo[i] - 0.05 <= cam[i] <= hi[i] + 0.05 for i in range(3)):
        return True
    axis = min(range(3), key=lambda i: hi[i] - lo[i])          # 墙、天花板薄的那个方向
    mid = (lo[axis] + hi[axis]) / 2
    if axis == 2 and len(center) > 3:   # 天花板、车顶：镜头站在屋子（车厢）外面，从旁边往里拍时也不画，免得一道顶边横在画面中间
        rx0, ry0, rx1, ry1 = center[3]
        if not (rx0 <= cam[0] <= rx1 and ry0 <= cam[1] <= ry1):
            return True
    return (cam[axis] - mid) * (center[axis] - mid) < 0


def room_center(doc, xfs):
    """所有 cutaway 墙围出来的那块地方的中心；没有就是 None。"""
    pts = []
    objs = by_id(doc)
    for oid, (xf, _) in xfs.items():
        if objs[oid].get('cutaway'):
            pts += list(cut_box(objs[oid], xf))
    if not pts:
        return None
    lo, hi = g.bbox_of(pts)
    return ((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, 0.0, (lo[0], lo[1], hi[0], hi[1]))


def moving_ids(doc):
    """会动的东西：所有人、带关键帧的东西，连同它们的子物体。镜头不动时只有这些要每帧重画。"""
    ids = {o['id'] for o in doc['objects'] if o.get('kind') == 'person' or o.get('keys')}
    changed = True
    while changed:
        changed = False
        for o in doc['objects']:
            if o.get('parent') in ids and o['id'] not in ids:
                ids.add(o['id'])
                changed = True
    return ids


DRAWS = ('rough', 'detail', 'block')
DECOR = ('盆栽', '杯子', '手机', '书', '包', '话筒架', '笔记本电脑', '纸箱')   # 糙画法里不画的摆设


def draw_of(doc, style=None):
    """这一帧用哪种画法：出图时给的 > 场景里写的 draw > 默认 rough（糙）。"""
    s = style or doc.get('draw') or 'rough'
    return s if s in DRAWS else 'rough'


def group_blocks(doc, gid, xfs, objs, kids):
    """糙画法里一件家具画成大色块：零件在它自己坐标里合成一块外框，颜色用最大那块零件的。
    能坐的家具（椅子、沙发、长椅、床）座面以下合成一块，靠背、扶手各画各的，坐在上面的人的腿和屁股不会被一整块吞掉。
    回 [(Xf, size, color)]。"""
    gxf = xfs[gid][0]
    inv = tuple(tuple(gxf.m[j][i] for j in range(3)) for i in range(3))   # 旋转的逆就是转置
    seat_z = None
    seats = objs[gid].get('seats')
    if isinstance(seats, list) and seats:
        seat_z = min(num3(x)[2] for x in seats)
    groups = {'all': [], 'low': []}
    upper = []
    stack, seen = list(kids.get(gid, ())), {gid}
    while stack:
        cid = stack.pop()
        if cid in seen:
            continue
        seen.add(cid)
        stack.extend(kids.get(cid, ()))
        if cid not in xfs or objs[cid].get('kind') in ('group', 'light', 'person'):
            continue
        cxf = xfs[cid][0]
        sx, sy, sz = num3(objs[cid].get('size'), (1, 1, 1))
        pts = [g.app(inv, g.sub(c, gxf.o)) for c in [cxf.pt((a, b, z)) for a in (-sx / 2, sx / 2) for b in (-sy / 2, sy / 2) for z in (0, sz)]]
        part = (pts, abs(sx * sy * max(sz, 0.01)), objs[cid].get('color') or '#9a9a9a')
        if objs[gid].get('preset') == '门' or (seat_z is not None and min(p_[2] for p_ in pts) >= seat_z - 0.03):
            upper.append(part)
        else:
            groups['low' if seat_z is not None else 'all'].append(part)

    def block(parts):
        pts = [p_ for ps, _, _ in parts for p_ in ps]
        lo, hi = g.bbox_of(pts)
        color = max(parts, key=lambda x: x[1])[2]
        size = (max(hi[0] - lo[0], 0.01), max(hi[1] - lo[1], 0.01), max(hi[2] - lo[2], 0.01))
        return g.Xf(gxf.m, gxf.pt(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, lo[2]))), size, color
    out = [block(v) for v in groups.values() if v]
    out += [block([u]) for u in upper]
    return out


def model_polys(doc, o, size, draw):
    """导入的模型：外框不等比拉伸到 size、底面中心对准原点；读不了画成一块灰方块，糙画法里面太多也画成一块。"""
    from . import models
    got = models.load(doc.get('_work') or '.', o.get('file'), o.get('up', 'y')) if o.get('file') else None
    if not got or (draw != 'detail' and len(got[0]) > ROUGH_MODEL_TRIS):
        return g.shape_polys('box', size)
    tris, (lo, hi) = got
    k = [size[i] / (hi[i] - lo[i]) if hi[i] - lo[i] > 1e-9 else 0.0 for i in range(3)]
    cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    return [([((v[0] - cx) * k[0], (v[1] - cy) * k[1], (v[2] - lo[2]) * k[2]) for v in t], True) for t in tris]


def polygons(doc, t, detail=1, style=None, view=None, only=None, skip=None):
    """整场第 t 秒要画的多边形 [(世界顶点, 颜色, 双面, 物体号)]、灯、小人的位置。view=(镜头位置, 看的点) 时，挡在中间的 cutaway 墙不画。
    only、skip 是物体 id 的集合：只画这些、不画这些（背景只画一次时分开画）。"""
    xfs = world_xf(doc, t)
    objs = by_id(doc)
    order = {oid: n for n, oid in enumerate(objs)}
    center = room_center(doc, xfs) if view else None
    draw = draw_of(doc, style)
    kids = {}
    for o in doc['objects']:
        if o.get('parent'):
            kids.setdefault(o['parent'], []).append(o['id'])
    in_group = set()
    if draw != 'detail':   # 糙画法：家具整件一块，零件不单画
        for gid in kids:
            if objs.get(gid, {}).get('kind') == 'group' and objs[gid].get('silhouette') is not True:
                stack = list(kids[gid])
                while stack:
                    cid = stack.pop()
                    if cid in in_group or cid == gid:   # 父子成环的坏数据不跟着转圈
                        continue
                    in_group.add(cid)
                    stack.extend(kids.get(cid, ()))
    polys, lights, people = [], [], []
    for oid, (xf, st) in xfs.items():
        o = objs[oid]
        kind = o.get('kind')
        n = order[oid]
        if (only is not None and oid not in only) or (skip is not None and oid in skip):
            continue
        if kind in ('group',):
            if draw != 'detail' and o.get('silhouette') is not True and oid in kids and oid not in in_group and str(o.get('preset') or '') not in DECOR:
                for bxf, bsize, bcol in group_blocks(doc, oid, xfs, objs, kids):
                    for pts, two in g.shape_polys('box', bsize, detail):
                        polys.append(([bxf.pt(p) for p in pts], bcol, two, n))
            continue
        if oid in in_group:
            continue
        if cut_away(o, xf, view, center):
            continue
        if kind == 'light':
            lt = o.get('light') if isinstance(o.get('light'), dict) else {}
            typ = lt.get('type') if lt.get('type') in ('sun', 'point', 'spot') else 'point'
            look = num3(o['look_at']) if o.get('look_at') is not None else None
            direction = g.norm(g.sub(xf.o, look)) if look is not None else g.scale(xf.vec((0, 0, -1)), -1)
            try:
                power = max(0.0, min(3.0, float(lt.get('power', 1))))
            except (TypeError, ValueError):
                power = 1.0
            lights.append({'type': typ, 'pos': xf.o, 'dir': direction if typ == 'sun' else g.scale(direction, -1),
                           'power': power, 'rgb': g.rgb(lt.get('color') or '#ffffff'), 'cone': float(lt.get('cone') or 45)})
            continue
        if kind == 'person':
            person = dict(o, joints=st['joints'])
            people.append((o, xf, person))
            xf = g.body_xf(person, xf)
            parts = g.block_parts(person) if draw == 'block' else (g.person_parts(person) if draw == 'detail' else g.rough_parts(person))
            for shape, pxf, size, color in parts:
                w = xf.then(pxf.m, pxf.o)
                for pts, two in g.shape_polys(shape, size, detail):
                    polys.append(([w.pt(p) for p in pts], color, two, n))
            continue
        size = num3(o.get('size'), (1, 1, 1))
        size = tuple(min(1000.0, max(0.001, abs(x))) for x in size)
        shape = kind if kind in KINDS else 'box'
        color = o.get('color') or ('#888888' if kind in KINDS else '#9a9a9a')
        if kind == 'model':
            for pts, two in model_polys(doc, o, size, draw):
                polys.append(([xf.pt(p) for p in pts], o.get('color') or '#9a9a9a', two, n))
            continue
        extra = g.extra_polys(kind, size, o, detail) if kind in EXTRA else None
        for pts, two in (extra if extra is not None else g.shape_polys(shape, size, detail)):
            polys.append(([xf.pt(p) for p in pts], color, two, n))
    return polys, lights, people


def ground_polys(doc, around):
    col = (doc.get('world') or {}).get('ground', WORLD['ground'])
    if col is None:
        return []
    cx, cy = round(around[0] / 50) * 50, round(around[1] / 50) * 50
    s = 400
    return [([(cx - s, cy - s, 0), (cx + s, cy - s, 0), (cx + s, cy + s, 0), (cx - s, cy + s, 0)], col, True, -2)]


DEFAULT_LIGHTS = [{'type': 'sun', 'pos': (4, -6, 8), 'dir': g.norm((0.45, -0.6, 0.75)), 'power': 0.75, 'rgb': (255, 246, 232), 'cone': 45}]
