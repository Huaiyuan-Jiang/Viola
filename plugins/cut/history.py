"""每次剪辑落盘时，按集保存时间线。只存剪法，不复制引用的媒体文件。
存档第一行是列表用的摘要，余下是压缩的原文或相对一份完整存档的改动。恢复时核对原文指纹，再按剪辑命令的规则校验。
"""
import hashlib
import json
import os
import re
import tempfile
import zlib
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import live, ops
from .main import Bad, DIR
from .new_files import link_new

USAGE = ('用 cut history list 查看集名，cut history list 集名 [--page 页码] 查看当前版本和存档，每页 20 份。'
         '要恢复旧版，用 cut history restore 集名 存档id 当前id，恢复前会另存当前版。'
         '用 cut history fork 集名 新集名 [存档id] 从当前版或指定存档分出一版，接着用 cut 命令剪新的一集。'
         '用 cut history compare 集名 另一集名 比较两版。')
LIMIT = 64 * 1024 * 1024   # 和剪辑页的 MAX_DOC 一致
ID = re.compile('[0-9a-f]{64}')
SHARE = False   # 相邻几版只存差别。0.1.35 和更早的只认整份，会说存档坏了；这一版先只学会读，等它铺开了再打开（True）
BROKEN = '这份存档不完整，不能恢复。换一份存档试试。'


def _id(data):
    return hashlib.sha256(data).hexdigest()


def _box(work, name):
    # 用集名摘要避免保留设备名和过长的路径。Windows 的同一文件名不分大小写。
    folder = _id(os.path.normcase(name).encode())[:24]
    return ops.project_entry(work, f'.creator/cut/history/{folder}')


def _plain(path):
    if not live.plain_file(path):
        raise Bad('时间线或存档里有链接。请换成项目里的独立文件再试。')
    return path


def _episode(work, given, must=True):
    if not isinstance(given, str) or given.strip().startswith(('/', '\\')):
        raise Bad('请只写项目里的集名。')
    return ops.episode(work, given, must)


def _lock(work, name):
    _plain(ops.project_entry(work, f'.creator/cut/{name}.lock'))
    _plain(ops.project_entry(work, f'.creator/cut/{name}.busy.json'))
    return live.Lock(work, name)


def _raw(path):
    with _plain(path).open('rb') as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise Bad('这份时间线超过了剪辑页能打开的 64 MB。请先拆成几集。')
    return data


class _Bytes:
    """把校验过指纹的字节交给 ops.load_doc，避免二次打开文件。"""
    def __init__(self, data):
        self.data = data

    def read_bytes(self):
        return self.data


def _doc(data, name):
    return ops.load_doc(_Bytes(data), f'{DIR}/{name}.json')


def _summary(name, digest, doc):
    tracks = doc['tracks']
    change = (doc.get('changes') or [{}])[-1]
    return dict(id=digest, episode=name, revision=doc['revision'], at=str(doc.get('updated_at') or '')[:40],
                by=str(doc.get('updated_by') or '')[:80], what=str(change.get('what') or '')[:300] if isinstance(change, dict) else '',
                tracks=len(tracks), clips=sum(len(t['clips']) for t in tracks),
                duration=round(max((ops.tail(t) for t in tracks), default=0), 6))


def _pack(info, raw, base):
    # 最多七份共用一份已核对的完整原文。只省掉完全相同的整块，绝不接成链。
    whole = zlib.compress(raw, 1)
    if not SHARE or not base or base[2] >= 7 or len(whole) < 1024:
        return whole
    digest, old, step = base
    n = min(len(old), len(raw))
    left = right = 0
    while left + 1024 <= n and old[left:left+1024] == raw[left:left+1024]:
        left += 1024
    while left + right + 1024 <= n and old[-right-1024:len(old)-right] == raw[-right-1024:len(raw)-right]:
        right += 1024
    # 剪辑页每次改开头的版本号、末尾的改动记录。中间不变的轨道可能整体错开了几个字节。
    if n >= 4096 and left + right < n // 2:
        start = len(raw) // 2
        offset = old.find(raw[start:start+1024])
        if offset >= 0:
            end = start + 1024
            while min(start, offset) >= 1024 and raw[start-1024:start] == old[offset-1024:offset]:
                start -= 1024
                offset -= 1024
            while end + 1024 <= len(raw) and raw[end:end+1024] == old[offset+end-start:offset+end-start+1024]:
                end += 1024
            if end - start > n // 2:
                part = zlib.compress(raw[:start] + raw[end:], 1)
                if len(part) + 180 < len(whole):
                    info.update(base=digest, left=0, right=0, step=step + 1, block=[start, offset, end - start])
                    return part
    if left or right:
        part = zlib.compress(raw[left:len(raw)-right], 1)
        if len(part) + 160 < len(whole):
            info.update(base=digest, left=left, right=right, step=step + 1)
            return part
    return whole


def _store(box, name, raw, *, previous=None, base=None):
    digest = _id(raw)
    dest = _plain(box / (digest + '.snap'))
    existed = dest.exists()
    if existed:
        try:
            _unpack(dest, digest, len(raw), previous=previous)
            return None
        except (Bad, ValueError, zlib.error, FileNotFoundError, RecursionError):
            # 损坏的存档恰好有对应的原件。先用原件修复，不能让这次写入覆盖唯一好的一份。
            pass
    if len(raw) > LIMIT:
        raise Bad('这份时间线超过了剪辑页能打开的 64 MB。请先拆成几集。')
    info = _summary(name, digest, _doc(raw, name))
    # 修复时一律写全，旧版可能正以这份为基准。
    payload = _pack(info, raw, None if existed else base)
    header = json.dumps(info, ensure_ascii=False, allow_nan=False).encode('utf-8')
    live.save(dest, header + b'\n' + payload)
    if previous is not None:
        previous.append((digest, raw, 0))
    return None if existed else dest


def checkpoint(path, data):
    """在持有集锁时保存两份。上一份也要看，用户可能刚在剪辑页保存过。"""
    path = Path(path)
    work = path.parent.parent
    name, _, checked = _episode(work, path.name, False)
    if checked != path.resolve() or path.parent.name != DIR:
        raise Bad('请先把时间线放在项目的时间线文件夹里。')
    box = _box(work, name)
    box.mkdir(parents=True, exist_ok=True)
    previous = []
    if path.exists():
        _store(box, name, _raw(path), previous=previous)
    return _store(box, name, data, base=previous[0] if previous else None)


def _create(path, data):
    """另起一版时绝不替换已有文件，即使保存过程中剪辑页也选了这个名字。"""
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, suffix='.tmp')
    tmp = Path(f.name)
    try:
        with f:
            f.write(data)
        if os.name == 'nt':
            tmp.rename(path)
        else:
            link_new(tmp, path)
    except FileExistsError:
        raise Bad('这版已经有人存了。请换个新集名。')
    finally:
        tmp.unlink(missing_ok=True)


def save(path, data, *, expected=None, creating=False):
    """和 ops.write 共用 live.save 的原子替换。存不下来时撤销新建的存档，原版仍保留。"""
    path = Path(path)
    seen = ops.mark(path)
    if creating and seen is not None:
        raise Bad('这版已经有人存了。请换个新集名。')
    if expected is not None and _id(_raw(path)) != expected:
        raise Bad('当前版本已经变了。重新用 cut history list 查看，再决定是否恢复。')
    created = checkpoint(path, data)
    try:
        if ops.mark(path) != seen:
            raise Bad('存档时有人改过这一集。请查看当前版本再试。')
        if seen is None:
            _create(path, data)
        else:
            live.save(path, data)
    except Exception:
        if created is not None:
            created.unlink(missing_ok=True)
        raise


def _version(work, name, digest):
    if not ID.fullmatch(digest):
        raise Bad('存档编号写错了。用 cut history list 集名 查这集的存档编号。')
    path = _plain(_box(work, name) / (digest + '.snap'))
    if not path.is_file():
        raise Bad('这一集没有这份存档。用 cut history list 集名 重新查看。')
    return _doc(_unpack(path, digest, LIMIT), name)


def _unpack(path, digest, limit, *, previous=None, nested=False):
    with path.open('rb') as stream:
        header = stream.readline(8192)
        if not header.endswith(b'\n'):
            raise Bad(BROKEN)
        row = json.loads(header)
        if not isinstance(row, dict) or row.get('id') != digest:
            raise Bad(BROKEN)
        decoder = zlib.decompressobj()
        # 不信任项目带的压缩数据，输入和输出都限长。
        raw = decoder.decompress(stream.read(limit + 1024 * 1024), limit + 1)
        if not decoder.eof or decoder.unused_data or len(raw) > limit:
            raise Bad(BROKEN)
    base = row.get('base')
    if base is not None:
        left, right, step = (row.get(k) for k in ('left', 'right', 'step'))
        if (nested or not isinstance(base, str) or not ID.fullmatch(base) or base == digest
                or any(type(v) is not int or v < 0 for v in (left, right, step))
                or not 1 <= step <= 7 or left + right + len(raw) > limit):
            raise Bad(BROKEN)
        try:
            old = _unpack(_plain(path.with_name(base + '.snap')), base, LIMIT, nested=True)
        except FileNotFoundError:
            raise Bad(BROKEN) from None
        if left + right > len(old):
            raise Bad(BROKEN)
        if 'block' in row:
            block = row['block']
            if (left or right or not isinstance(block, list) or len(block) != 3
                    or any(type(v) is not int or v < 0 for v in block)):
                raise Bad(BROKEN)
            start, offset, size = block
            if start > len(raw) or offset + size > len(old) or len(raw) + size > limit:
                raise Bad(BROKEN)
            raw = raw[:start] + old[offset:offset+size] + raw[start:]
        else:
            raw = old[:left] + raw + old[len(old)-right:]
    if _id(raw) != digest:
        raise Bad(BROKEN)
    if previous is not None:
        previous.append((base, old, step) if base else (digest, raw, 0))
    return raw


def _index(path):
    # 索引只用于列表。恢复仍直接读存档、核对原文。索引损坏或不可写都不影响保存和恢复。
    try:
        with _plain(path).open('rb') as stream:
            checksum, data = stream.readline(66), stream.read(16 * 1024 * 1024)
        if checksum == _id(data).encode() + b'\n':
            rows = json.loads(data)
            if isinstance(rows, dict):
                return rows
    except (Bad, OSError, ValueError, RecursionError):
        pass
    return {}


def _versions(work, name, current):
    found, skipped = [], 0
    box = _box(work, name)
    index = box / 'summaries.idx'
    cache, updated = _index(index), {}
    for path in box.glob('*.snap'):
        if path.stem == current or not ID.fullmatch(path.stem):
            continue
        try:
            st = _plain(path).stat()
            key = f'{path.stem}/{st.st_size}/{st.st_mtime_ns}/{st.st_ino}'
            row = cache.get(key)
            if not isinstance(row, dict) or row.get('id') != path.stem:
                with path.open('rb') as stream:
                    row = json.loads(stream.readline(8192))
            if not isinstance(row, dict) or row.get('id') != path.stem:
                raise Bad(BROKEN)
            info = dict(id=path.stem, episode=name)
            for field in ('revision', 'at', 'by', 'what', 'tracks', 'clips', 'duration'):
                v = row.get(field)
                if type(v) not in ((str,) if field in ('at', 'by', 'what') else (int, float)):
                    raise Bad(BROKEN)
                info[field] = v
            json.dumps(info, allow_nan=False)
            updated[key] = info
            found.append((st.st_mtime_ns, info))
        except (Bad, OSError, ValueError, RecursionError):
            skipped += 1
    if cache != updated:
        try:
            data = json.dumps(updated, ensure_ascii=False, separators=(',', ':')).encode()
            if len(data) <= 16 * 1024 * 1024:
                live.save(_plain(index), _id(data).encode() + b'\n' + data)
        except (Bad, OSError, ValueError):
            pass
    return dict(versions=[v for _, v in sorted(found, key=lambda r: (r[0], r[1]['revision']), reverse=True)], skipped=skipped)


def _open(work, given):
    name, _, path = _episode(work, given)
    raw = _raw(path)
    doc = _doc(raw, name)
    return _summary(name, _id(raw), doc), doc


def _clips(doc):
    return {c['id']: (t['id'], c) for t in doc['tracks'] for c in t['clips']}


def _compare(work, left, right):
    a, x = _open(work, left)
    b, y = _open(work, right)
    old, new = _clips(x), _clips(y)
    first, second = ({t['id']: t for t in doc['tracks']} for doc in (x, y))
    fields = ('muted', 'hidden', 'locked', 'main')
    tracks = {}
    for tid in dict.fromkeys([*first, *second]):
        if tid not in first or tid not in second:
            tracks[tid] = ['added' if tid in second else 'removed']
            continue
        diff = [k for k in fields if bool(first[tid].get(k)) != bool(second[tid].get(k))]
        diff.extend(k for k in ('kind', 'name') if first[tid].get(k) != second[tid].get(k))
        if diff:
            tracks[tid] = diff
    one, two = x.get('canvas') or {}, y.get('canvas') or {}
    canvas = sorted(k for k in one.keys() | two.keys() if one.get(k) != two.get(k))
    order = [k for k in first if k in second] != [k for k in second if k in first]
    return dict(left=a, right=b, tracks_changed=tracks, order_changed=order, canvas_changed=canvas,
                added=len(new.keys() - old.keys()), removed=len(old.keys() - new.keys()),
                changed=sum(old[k] != new[k] for k in old.keys() & new.keys()))


def _write(work, name, doc, me, expected=None):
    with _lock(work, name):
        _, _, path = _episode(work, name, must=False)
        old = None
        if expected is None:
            if path.exists():
                raise Bad('新集名已经有人用了。换个集名，原来的版本会保留。')
            doc['name'], doc['revision'] = name, 0
        else:
            if not path.exists():
                raise Bad('原来的时间线已经不在了。用 cut history list 重新查看。')
            current, old = _open(work, name)
            if current['id'] != expected:
                raise Bad('当前版本已经变了。重新用 cut history list 查看，再决定是否恢复。')
            for track in old['tracks']:
                ops.open_track(track)
            doc['revision'] = old['revision']
        # 另建一集不能沿用原集的恢复副本，恢复旧版本不能换掉当前集的编号。
        doc['episode_id'] = (old or {}).get('episode_id') or str(uuid.uuid4())
        doc.pop('last_edit', None)
        tracks = {t['id'] for t in doc['tracks']}
        if expected is not None:
            tracks.update(t['id'] for t in old['tracks'])
        ops.guard(work, name, me, tracks, False)
        # 剪辑页按递增的版本号跟进。保留旧版的改动说明，当前写入另记时间和身份。
        doc['revision'] += 1
        doc['updated_at'] = datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        doc['updated_by'] = me['title']
        data = json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False).encode('utf-8')
        live.register(work, name, me, sorted(tracks))
        before = live.snapshot(old, me)
        changes = live.clip_changes(before, doc)
        save(path, data, expected=expected, creating=expected is None)
        if before is not None:
            # 整集恢复和分集没有单一落点。仍持有集锁，只记录这次确实写入的差异。
            op, what = ('fork', '另建时间线') if expected is None else ('restore', '恢复旧版本')
            try:
                for suffix in ('.live.jsonl', '.live.1.jsonl'):
                    _plain(ops.project_entry(work, f'.creator/cut/{name}{suffix}'))
                live.note(work, name, me, 'done', op, what=what, rev=doc['revision'], **changes)
            except (Bad, OSError):
                # 现场记录不可写时不让成员重复恢复已经存好的版本。
                pass
        return dict(episode=name, current=_summary(name, _id(data), doc))


def _action(work, args, ctx):
    if args == ['list']:
        names = []
        for path in ops.project_entry(work, DIR).glob('*.json'):
            try:
                info, _ = _open(work, path.name)
                names.append(info['episode'])
            except (Bad, OSError, ValueError, TypeError, RecursionError):
                continue
        return dict(episodes=sorted(names))
    if len(args) == 2 and args[0] == 'list':
        current, _ = _open(work, args[1])
        name = current['episode']
        return dict(episode=name, current=current, **_versions(work, name, current['id']))
    if len(args) == 3 and args[0] == 'compare':
        return _compare(work, args[1], args[2])
    if len(args) in (3, 4) and args[0] == 'fork':
        source, dest = _episode(work, args[1])[0], _episode(work, args[2], False)[0]
        doc = _version(work, source, args[3]) if len(args) == 4 else _open(work, source)[1]
        return _write(work, dest, doc, _who(work, ctx))
    if len(args) == 4 and args[0] == 'restore':
        name = _episode(work, args[1])[0]
        return _write(work, name, _version(work, name, args[2]), _who(work, ctx), args[3])
    raise Bad(USAGE)


def _who(work, ctx):
    me = live.who(ctx or {}, work)
    if not me['seat']:
        me = dict(seat='owner', title='用户', job=None)
    return me


def run(work, args, ctx=None):
    """桌面和命令共用的结构化接口。错误只给原因，不带堆栈和机器路径。"""
    try:
        if not isinstance(args, (list, tuple)) or any(not isinstance(x, str) for x in args):
            raise Bad(USAGE)
        return dict(ok=True, **_action(Path(work).resolve(), list(args), ctx))
    except live.Busy:
        return dict(ok=False, error='这一集还在保存。请稍后再试。')
    except Bad as error:
        return dict(ok=False, error=str(error))
    except OSError as error:
        return dict(ok=False, error=f'没能读写存档，{ops.plain_os(error)}。请检查项目文件夹后再试。')
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError, zlib.error):
        return dict(ok=False, error=BROKEN)


def command(args, ctx):
    if args[:1] == ['history']:
        args = args[1:]
    if not args or args[0] in ('help', '-h', '--help'):
        return USAGE, 0
    page = 1
    if args[0] == 'list' and len(args) == 4 and args[2] == '--page':
        if not re.fullmatch('[1-9][0-9]{0,5}', args[3]):
            return '页码从 1 开始。用 cut history list 集名 查看第一页。', 1
        page, args = int(args[3]), args[:2]
    result = run(ctx['work'], args, ctx)
    if not result['ok']:
        return result['error'], 1
    if 'versions' in result:
        rows = result['versions']
        result.update(page=page, pages=max(1, (len(rows) + 19) // 20), versions=rows[(page - 1) * 20:page * 20])
        if page > result['pages']:
            return f'这一集的存档只有 {result["pages"]} 页。请换个页码。', 1
    return json.dumps(result, ensure_ascii=False, allow_nan=False), 0
