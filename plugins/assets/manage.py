"""assets 的素材管理：分组、改名、删除。

只管项目里 素材/ 和 时间线/处理过的素材/ 下面的文件和文件夹。改名和挪进分组时，时间线（时间线/*.json）和项目里的剪映草稿里
引用它的地方一起改；删除时被时间线或草稿用着的拒绝，并说是哪一集在用。接进来的片源（.creator/外接片源.json 里记着的）不动，
让 AI 用 sources remove。只用标准库，不引用别的插件：时间线怎么拿锁、怎么存和 cut 插件里的做法一致（同一把锁文件）。
"""
import hashlib
import json
import os
import re
import stat
import sys
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path

try:
    import msvcrt
except ImportError:   # 不是 Windows
    msvcrt = None
    import fcntl

ROOTS = ('素材', '时间线/处理过的素材')
TL = '时间线'
BOOK = '.creator/外接片源.json'
FORMAT = 'creator-timeline'
SIDE = ('.json', '.txt', '.xmp', '.yaml')   # 旁车文件：跟在素材名后面的 名字.json 这类，和素材一起改名；删的时候只带走 .json
DRAFT_FILES = ('draft_content.json', 'draft_info.json', 'draft_meta_info.json')
LIMIT = 64 * 2 ** 20
LOCK_WAIT = 10.0
WALK_MOST = 60000     # 找项目里的剪映草稿时最多看这么多个文件夹条目


class Bad(Exception):
    """说给 AI 听的原因：哪里不对、下一步怎么办。"""


USAGE = """  assets groups                          看素材分组（素材/ 和 时间线/处理过的素材/ 下面的文件夹）：各有几个文件、多大
  assets group 分组名 [文件或文件夹…]     建分组（就是 素材/分组名 这个文件夹），可以顺手把这几个素材挪进去；时间线和草稿里的路径一起改
  assets rename 旧路径 新名字             给素材或分组改名（新名字只写名字，不带 /；素材要保留扩展名）；时间线和草稿里的路径一起改，回话列出改了哪几集
  assets delete 路径… [--yes]            删项目里的素材副本（不动项目外的原片）。不加 --yes 只列出会删什么；被时间线或草稿用着的拒绝并说哪集在用。
                                         成员删要用户在对话里确认：被拒时照它给的那句 ask owner 原样问，用户选了删掉再 --yes"""


# ---- 路径

def _clean(given):
    raw = str(given if given is not None else '').replace('\\', '/').strip()
    parts = [x for x in raw.split('/') if x not in ('', '.')]
    if (not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts
            or any(x != x.rstrip('. ') or re.search(r'[:*?"<>|\x00-\x1f]', x) or re.fullmatch(r'(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])', x.split('.')[0]) for x in parts)):
        raise Bad(f'{json.dumps(str(given), ensure_ascii=False)} 不是项目里的位置：要写相对项目文件夹的路径，用 / 分隔，比如 素材/开头.mp4；'
                  '不能带 ..、盘符，名字末尾不能是点或空格，不能有 : * ? " < > | 这些字，也不能叫 CON、NUL 这类 Windows 保留名。')
    return '/'.join(parts)


def _under(rel):
    """rel 在哪个管得着的文件夹里（并且不是那个文件夹本身、路上没有点开头的名字），不在回 None。"""
    low = rel.casefold()
    for root in ROOTS:
        if low.startswith(root.casefold() + '/') and not any(p.startswith('.') for p in rel.split('/')):
            return root
    return None


def _need_managed(rel):
    if _under(rel) is None:
        raise Bad(f'{rel} 不在管得着的地方：这几条命令只管 {ROOTS[0]}/ 和 {ROOTS[1]}/ 下面的文件和文件夹（不是那两个文件夹本身）。'
                  '先用 sources import 把素材放进 素材/，或者请用户在软件里处理这个位置。')


def _linked(path):
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)


def _solid(work, rel):
    """work/rel 路上每一层都不是链接或目录联接。"""
    here = Path(work)
    for part in rel.split('/'):
        here = here / part
        if os.path.lexists(here) and _linked(here):
            raise Bad(f'{rel} 路上有链接或目录联接（{part}），指到别处去了，不往里动。请用户把它换成普通文件夹。')
    return Path(work) / rel


def _same_place(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _form(text):
    """苹果上 é、が 这类字在文件名里常是拆开存的，打出来的是合着的，比之前先收成一种。别的系统照原样。"""
    return unicodedata.normalize('NFC', text) if sys.platform == 'darwin' else text


def _key(rel):
    return _form(rel).replace('\\', '/').casefold()


def _book(work):
    """sources 接进来的片源（项目里的名字）：{小写路径}。读不出来就停下，免得把接进来的片源挪坏。"""
    path = Path(work) / BOOK
    try:
        book = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return set()
    except (OSError, ValueError, RecursionError):
        raise Bad(f'项目里的 {BOOK} 读不出来，先不动素材。请用户看一下这个文件。')
    files = book.get('files') if isinstance(book, dict) else None
    if not isinstance(files, list):
        raise Bad(f'项目里的 {BOOK} 格式不对，先不动素材。请用户看一下这个文件。')
    return {_key(str(e['rel'])) for e in files if isinstance(e, dict) and isinstance(e.get('rel'), str)}


def _sidecars(path):
    """素材旁边写着它来历的文件：名字.json、名字.txt……（整个名字后面加扩展名的；不猜 同主名 的那种，免得动到别的素材的旁车）。"""
    return [p for p in (path.with_name(path.name + ext) for ext in SIDE) if p.is_file() and not _linked(p)]


def _files_of(work, rel):
    """rel 是文件：[rel] 加上它的旁车；是文件夹：里面所有文件。返回 (相对路径列表, 总字节数)。"""
    path = Path(work) / rel
    if path.is_file():
        found = [path] + _sidecars(path)
    elif path.is_dir():
        found = []
        for top, dirs, names in os.walk(path):
            for d in dirs:
                if _linked(Path(top) / d):
                    raise Bad(f'{rel} 里有链接或目录联接（{d}），不整个动它。请用户先处理。')
            found += [Path(top) / n for n in names]
    else:
        raise Bad(f'项目里没有 {rel}。路径相对项目文件夹写，先用 assets groups 看有哪些分组。')
    out = []
    for p in sorted(found):
        if _linked(p):
            raise Bad(f'{p.relative_to(work).as_posix()} 是链接，不动它。请用户先处理。')
        out.append((p.relative_to(work).as_posix(), p.stat().st_size))
    return out


def _size(n):
    return f'{n / 2 ** 30:.1f} GB' if n >= 2 ** 30 else f'{n / 2 ** 20:.1f} MB' if n >= 2 ** 20 else f'{max(n, 0) / 1024:.0f} KB'


# ---- 时间线和剪映草稿里谁在用

def _norm(text):
    return '/'.join(p for p in str(text).replace('\\', '/').split('/') if p not in ('', '.'))


def _timelines(work):
    """[(集名, 路径)]：时间线/ 下的 *.json，认 format 是 creator-timeline 的才算。"""
    folder = Path(work) / TL
    out = []
    if folder.is_dir():
        for p in sorted(folder.glob('*.json')):
            if p.is_file() and not _linked(p) and p.stat().st_size <= LIMIT:
                out.append((p.stem, p))
    return out


def _load_tl(path):
    try:
        doc = json.loads(path.read_bytes().decode('utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return None
    return doc if isinstance(doc, dict) and doc.get('format') == FORMAT and isinstance(doc.get('tracks'), list) else None


NOT_PLACES = {'text', 'hl', 'name', 'label', 'shot', 'id', 'about', 'what', 'by'}   # 这几样是用户写的字，碰巧像路径也不当成素材位置


def _refs(doc):
    """时间线里写着素材位置的每一处：[(所在的字典或列表, 键)]。整份往下找，不按字段列：片段、原镜头、画布背景图、调色文件都在里面，以后加了新的也漏不掉。
    顶层的素材表 media（键是位置）和改动记录 changes 另外处理。"""
    out, stack = [], [doc]
    while stack:
        here = stack.pop()
        for key, value in here.items() if isinstance(here, dict) else enumerate(here):
            if here is doc and key in ('media', 'changes', 'source'):
                continue
            if isinstance(value, (dict, list)):
                stack.append(value)
            elif isinstance(value, str) and key not in NOT_PLACES and _under(_norm(value)):
                out.append((here, key))
    return out


def _mended(work, dependencies=False):
    """在后期页修过的原片：{小写位置: 各件后期的文件夹名}。这几份不能挪、不能改名：修好的那一段按原片的位置认，用户点「用」时又记下了那份
    记录的指纹，改不得。原片一挪就认不出来，出片会悄悄换回没打码、没去水印的原片。"""
    out, folder = {}, Path(work) / '后期'
    for path in sorted(folder.glob('*/活.json')) if folder.is_dir() and not _linked(folder) else []:
        try:
            job = json.loads(path.read_bytes().decode('utf-8-sig'))
            sources = [(job.get('source'), '')]
            if dependencies:
                for field, key, label in [('intent', 'sound', '（换入的声音）'), ('carried', 'source', '（带码前的原片）')]:
                    if isinstance(job.get(field), dict):
                        sources.append((job[field].get(key), label))
        except OSError:
            raise Bad(f'{path.relative_to(work).as_posix()} 读不了，看不出哪几份素材在后期页修过，什么都没动。请用户关掉正在用它的软件。') from None
        except (ValueError, AttributeError, RecursionError):   # 坏了的记录后期页自己也不认
            continue
        for source, label in sources:
            if isinstance(source, dict) and isinstance(source.get('file'), str) and source['file']:
                out.setdefault(_key(_norm(source['file'])), []).append(path.parent.name + label)
    return out


def _tl_uses(work):
    """{小写素材路径: {集名: 片段个数}}"""
    used = {}
    for name, path in _timelines(work):
        doc = _load_tl(path)
        if doc is None:
            continue
        for holder, field in _refs(doc):
            by = used.setdefault(_key(_norm(holder[field])), {})
            by[name] = by.get(name, 0) + 1
    return used


def _drafts(work):
    """项目里的明文剪映草稿文件夹：同一个文件夹里有 draft_content.json（或 draft_info.json）和 draft_meta_info.json。回 [(文件夹, [要看的文件])]。"""
    out, seen = [], 0
    for top, dirs, names in os.walk(work):
        dirs[:] = [d for d in dirs if not d.startswith('.') and not _linked(Path(top) / d)]
        if sys.platform == 'darwin' and Path(top) == Path(work):
            dirs[:] = [d for d in dirs if d != '原片备份']   # 软件替用户留的旧样子（core/gate/originals.py），不是在用的草稿
        seen += len(dirs) + len(names)
        if seen > WALK_MOST:
            break
        if 'draft_meta_info.json' in names and ('draft_content.json' in names or 'draft_info.json' in names):
            folder, files = Path(top), []
            for t2, _d2, n2 in os.walk(folder):
                rel = Path(t2).relative_to(folder).parts
                if len(rel) > 2 or (rel and rel[0] not in ('Timelines', 'timelines')):
                    continue
                files += [Path(t2) / n for n in n2 if n.lower().endswith(('.json', '.bak', '.tmp')) and not _linked(Path(t2) / n)]
            out.append((folder, [f for f in files if f.stat().st_size <= LIMIT]))
    return out


STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _draft_text(path):
    raw = path.read_bytes()
    bom = raw.startswith(b'\xef\xbb\xbf')
    try:
        return raw[3:].decode('utf-8') if bom else raw.decode('utf-8'), bom
    except UnicodeDecodeError:
        return None, bom


def _draft_find(work, folder, files, mapping, edit):
    """草稿文件里写着的素材位置：绝对路径（落在项目里这个文件上）、相对项目的路径、相对草稿文件夹的路径。
    mapping：{小写旧位置: (旧位置, 新位置或 None)}。edit=False 回引用个数；edit=True 回 (个数, [(文件, 新文本, 有无 BOM)])，只改引用的那一小段。"""
    absolute = {os.path.normcase(os.path.normpath(str(Path(work) / old))): key for key, (old, _new) in mapping.items()}
    variants = set()
    for _key_, (old, _new) in mapping.items():
        n = Path(old).name
        variants |= {n, json.dumps(n)[1:-1], json.dumps(n, ensure_ascii=False)[1:-1]}
    hint = re.compile('|'.join(re.escape(v) for v in sorted(variants, key=len, reverse=True)))
    count, changed = 0, []
    for f in files:
        text, bom = _draft_text(f)
        if text is None:
            continue
        hits = [0]

        def sub(m):
            if not hint.search(m.group(1)):
                return m.group(0)
            try:
                val = json.loads(m.group(0))
            except ValueError:
                return m.group(0)
            if not isinstance(val, str) or val.startswith('##_draftpath'):
                return m.group(0)
            flat = val.replace('\\', '/')
            if re.match(r'^([A-Za-z]:|/)', flat):
                key, how = absolute.get(os.path.normcase(os.path.normpath(flat))), 'abs'
            elif _key(_norm(flat)) in mapping and not flat.startswith('..'):
                key, how = _key(_norm(flat)), 'work'
            else:
                key, how = absolute.get(os.path.normcase(os.path.normpath(os.path.join(folder, flat)))), 'draft'
            if key is None:
                return m.group(0)
            hits[0] += 1
            new = mapping[key][1]
            if new is None or not edit:
                return m.group(0)
            val2 = (str(Path(work) / new) if how == 'abs' else new if how == 'work' else os.path.relpath(Path(work) / new, folder)).replace('\\', '/')
            if '\\' in val:
                val2 = val2.replace('/', '\\')
            return json.dumps(val2, ensure_ascii='\\u' in m.group(1))
        out = STRING.sub(sub, text)
        count += hits[0]
        if edit and hits[0] and out != text:
            changed.append((f, out, bom))
    return (count, changed) if edit else count


def _draft_uses(work, mapping):
    """{草稿文件夹相对路径: 引用个数}"""
    used = {}
    for folder, files in _drafts(work):
        n = _draft_find(work, folder, files, mapping, False)
        if n:
            used[folder.relative_to(work).as_posix()] = n
    return used


# ---- 锁和写

class _Lock:
    """和 cut 插件同一把锁：.creator/cut/<集名>.lock 的第一个字节。拿不到说明有人正在改这一集。"""

    def __init__(self, work, name, wait=None):
        folder = Path(work) / '.creator' / 'cut'
        for part in (Path(work) / '.creator', folder):
            if part.exists() and (_linked(part) or not Path(os.path.realpath(part)).is_relative_to(Path(os.path.realpath(work)))):
                raise Bad('项目里的 .creator 指到了项目外面，不往那里写。请用户把它换成普通文件夹。')
        folder.mkdir(parents=True, exist_ok=True)
        self.path, self.wait, self.file, self.name = folder / f'{name}.lock', LOCK_WAIT if wait is None else wait, None, name

    def __enter__(self):
        end = time.monotonic() + self.wait
        while True:
            f = open(self.path, 'a+b')
            try:
                f.seek(0)
                if msvcrt:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.file = f
                return self
            except OSError:
                f.close()
            if time.monotonic() >= end:
                raise Bad(f'「{self.name}」这一集现在有人在改，等了 {self.wait:.0f} 秒没轮到，什么都没动。先别重复敲这条命令，告诉用户这一集有人在改。')
            time.sleep(0.02)

    def __exit__(self, *_):
        f, self.file = self.file, None
        try:
            f.seek(0)
            if msvcrt:
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)
        except OSError:
            pass
        f.close()


def _replace(path, data):
    """先写临时文件再换名：读的人永远读到一整份；页面正好在读时等一下再换。"""
    tmp = path.with_name(f'{path.name}.{uuid.uuid4().hex[:8]}.tmp')
    tmp.write_bytes(data)
    for n in range(100):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if n == 99:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.03)


# ---- 一次挪动（改名、进分组）

def _affected(work, mapping):
    """时间线里有哪几集引用了 mapping 里的素材：{集名: 路径}。"""
    out = {}
    for name, path in _timelines(work):
        doc = _load_tl(path)
        if doc and (any(_key(_norm(h[f])) in mapping for h, f in _refs(doc))
                    or any(_key(_norm(k)) in mapping for k in (doc.get('media') or {}))):
            out[name] = path
    return out


def _stamped(doc, what):
    now = datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    rev = doc.get('revision')
    doc['revision'] = rev + 1 if isinstance(rev, (int, float)) and not isinstance(rev, bool) else 1
    doc['updated_at'], doc['updated_by'] = now, '素材管理'
    doc['changes'] = ([c for c in doc.get('changes') or [] if isinstance(c, dict)] + [dict(at=now, by='素材管理', what=what[:300])])[-50:]


def _refuse_mended(work, pairs):
    """要动的里面有在后期页修过的：什么都不动，说清是哪几份。"""
    mended = _mended(work)
    if held := [old for old, _ in pairs if _key(old) in mended]:
        raise Bad(f'这几份素材在后期页修过：{"、".join(held[:8])}{f" 等 {len(held)} 份" if len(held) > 8 else ""}。挪动或改名以后，修好的那一段（打码、去水印这类）就对不上，出片会换回没修过的原片，所以什么都没动。'
                  '去掉这几份再来；用户点名要动的就是它，照实告诉用户为什么不能动。')


def _relocate(work, pairs, fs_moves, what, made=()):
    """pairs：[(旧位置, 新位置)]，每项一个文件，说清楚引用要从哪改到哪。fs_moves：[(旧, 新)] 真正在磁盘上做的改名（文件，
    或者整个文件夹一步挪过去）。照着挪，再改时间线和项目里剪映草稿里的引用。任何一步没成都原样放回去。
    返回 dict(timelines={集名: 处数}, drafts={文件夹: 处数})。"""
    mapping = {_key(old): (old, new) for old, new in pairs}
    _refuse_mended(work, pairs)
    for src, dst in fs_moves:
        if not Path(src).exists():
            raise Bad(f'{Path(src).relative_to(work).as_posix()} 不见了，什么都没动。')
        if os.path.lexists(dst) and not _same_place(src, dst):
            raise Bad(f'{Path(dst).relative_to(work).as_posix()} 已经有了，什么都没动。换个名字，或者先 assets delete 掉那个。')
    affected = _affected(work, mapping)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    done, written, report, locks = [], [], dict(timelines={}, drafts={}), []
    try:
        for name in sorted(affected):
            locks.append(_Lock(work, name).__enter__())
        new_docs = {}
        for name, path in affected.items():   # 拿到锁以后再读：别人刚改完的也带上
            raw = path.read_bytes()
            doc = json.loads(raw.decode('utf-8-sig'))
            n = 0
            for holder, field in _refs(doc):
                hit = mapping.get(_key(_norm(holder[field])))
                if hit:
                    holder[field] = hit[1]
                    n += 1
            if isinstance(doc.get('media'), dict):
                n += sum(_key(_norm(k)) in mapping for k in doc['media'])   # 素材表里的记录也算一处
                doc['media'] = {(mapping[_key(_norm(k))][1] if _key(_norm(k)) in mapping else k): v for k, v in doc['media'].items()}
            _stamped(doc, what)
            new_docs[name] = (raw, json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False).encode('utf-8'))
            report['timelines'][name] = n
        edits = []
        for folder, files in _drafts(work):
            count, changed = _draft_find(work, folder, files, mapping, True)
            if count:
                report['drafts'][folder.relative_to(work).as_posix()] = count
                edits += changed
        for src, dst in fs_moves:   # 先挪文件，再写引用；哪一步没成，全部放回去
            Path(dst).parent.mkdir(parents=True, exist_ok=True)
            os.rename(src, dst)
            done.append((src, dst))
        backup = Path(work) / TL / '备份'
        for name, (raw, data) in new_docs.items():
            backup.mkdir(parents=True, exist_ok=True)
            (backup / f'{name}_素材改名前_{stamp}.json').write_bytes(raw)
            _replace(affected[name], data)
            written.append((affected[name], raw))
        for f, text, bom in edits:
            original = f.read_bytes()
            _replace(f, (b'\xef\xbb\xbf' if bom else b'') + text.encode('utf-8'))
            written.append((f, original))
    except BaseException:
        for path, raw in reversed(written):
            try:
                _replace(path, raw)
            except OSError:
                pass
        for src, dst in reversed(done):
            try:
                os.rename(dst, src)
            except OSError:
                pass
        for d in made:
            try:
                Path(d).rmdir()
            except OSError:
                pass
        raise
    finally:
        for lock in reversed(locks):
            lock.__exit__()
    return report


def _said(report):
    tl, dr = report['timelines'], report['drafts']
    lines = []
    if tl:
        lines.append('时间线里引用它的地方一起改了：' + '、'.join(f'{n}（{c} 处）' for n, c in sorted(tl.items()))
                     + '。改之前的那一版另存在 时间线/备份/，用 cut show 集名 可以核对。')
    if dr:
        lines.append('项目里的剪映草稿也改了：' + '、'.join(f'{n}（{c} 处）' for n, c in sorted(dr.items())) + '。')
    if not tl and not dr:
        lines.append('没有时间线和项目里的剪映草稿用到它，所以没有别的要改。')
    return '\n'.join(lines)


# ---- 命令

def _check_new_name(name):
    if not isinstance(name, str) or not name.strip():
        raise Bad('要写新名字。')
    n = name.replace('\\', '/').strip()
    if '/' in n:
        raise Bad(f'新名字只写名字，不带 /（你写的是 {name}）。要换分组用 assets group 分组名 素材。')
    return _clean(n)


def _expand(work, targets):
    """每个要动的路径：(路径, 是不是文件夹, [(文件, 大小)])；要在管得着的地方，不能重复、不能一个套着另一个，不能是 sources 接进来的片源。"""
    out, seen, books = [], [], _book(work)
    for given in targets:
        rel = _clean(given)
        _need_managed(rel)
        path = _solid(work, rel)
        if not path.exists():
            raise Bad(f'项目里没有 {rel}。先用 assets groups 看有哪些分组，assets find 找素材。')
        for other in seen:
            if _key(rel) == _key(other) or _key(rel).startswith(_key(other) + '/') or _key(other).startswith(_key(rel) + '/'):
                raise Bad(f'{rel} 和 {other} 是同一个、或者一个在另一个里面，分开写成两次命令。')
        seen.append(rel)
        listed = _files_of(work, rel)
        if any(_key(f) in books for f, _ in listed):
            raise Bad(f'{rel} 是 sources 接进来的片源（硬链接），这里不动它。取消接入用 sources remove；要改名，先取消，再用 sources import 复制进来。')
        out.append((rel, path.is_dir(), listed))
    return out


def groups(work):
    lines = []
    for root in ROOTS:
        base = Path(work) / root
        if not base.is_dir() or _linked(base):
            continue
        subs, loose = [], 0
        for entry in sorted(base.iterdir()):
            if entry.name.startswith('.'):
                continue
            if entry.is_dir() and not _linked(entry):
                files = [p.stat().st_size for p in entry.rglob('*') if p.is_file()]
                subs.append(f'  - {root}/{entry.name}：{len(files)} 个文件，{_size(sum(files))}')
            elif entry.is_file():
                loose += 1
        lines.append(f'{root}/：{len(subs)} 个分组，分组外还有 {loose} 个文件')
        lines += subs
    return '\n'.join(lines) if lines else f'项目里还没有 {ROOTS[0]}/ 文件夹。用 sources import 把素材文件夹复制进来，或者 assets group 分组名 建一个分组。'


def group(work, rest):
    if not rest:
        raise Bad('写法：assets group 分组名 [要挪进去的素材…]，例如 assets group 采访 素材/a.mp4 素材/b.mp4')
    rel = _clean(rest[0])
    if _under(rel) is None:   # 只写了名字：放在 素材/ 下面
        rel = f'{ROOTS[0]}/{rel}'
    _need_managed(rel)
    reserved = _key(f'{ROOTS[0]}/片源')
    if _key(rel) == reserved or _key(rel).startswith(reserved + '/'):
        raise Bad('素材/片源 是 sources add 接片源用的位置，分组请换个名字。')
    folder = _solid(work, rel)
    if folder.exists() and not folder.is_dir():
        raise Bad(f'{rel} 已经是一个文件，不能当分组。换个分组名。')
    pairs, fs_moves, skipped, names = [], [], [], {}
    for target, is_dir, listed in _expand(work, rest[1:]):
        base = target.rsplit('/', 1)[-1]
        if _key(target.rsplit('/', 1)[0]) == _key(rel):
            skipped.append(target)
            continue
        if is_dir and (_key(rel) + '/').startswith(_key(target) + '/'):
            raise Bad(f'{target} 是分组 {rel} 的上一层，不能把它挪进自己里面。')
        if _key(base) in names:
            raise Bad(f'{target} 和 {names[_key(base)]} 挪进来会叫同一个名字（{base}），什么都没动。先分别改名。')
        names[_key(base)] = target
        top = f'{rel}/{base}'
        if os.path.lexists(Path(work) / top):
            raise Bad(f'分组 {rel} 里已经有叫 {base} 的了，什么都没动。先 assets rename 改个名字再挪。')
        pairs += [(f, top + f[len(target):]) for f, _ in listed]
        fs_moves += [(Path(work) / target, Path(work) / top)] if is_dir else [(Path(work) / f, Path(work) / (top + f[len(target):])) for f, _ in listed]
    _refuse_mended(work, pairs)   # 在建文件夹之前：拦下来的时候别留一个空分组
    made = []
    probe = folder
    while not probe.exists():
        made.append(probe)
        probe = probe.parent
    existed = not made
    folder.mkdir(parents=True, exist_ok=True)
    text = [f'分组 {rel} ' + ('已经有了。' if existed else '建好了。')]
    if pairs:
        report = _relocate(work, pairs, fs_moves, f'素材挪进分组 {rel}', made)
        text += [f'挪进去 {len(pairs)} 个文件（含旁车文件）。', _said(report)]
    if skipped:
        text.append(f'{"、".join(skipped)} 本来就在这个分组里，没动。')
    return '\n'.join(text), pairs, []


def rename(work, rest):
    if len(rest) != 2:
        raise Bad('写法：assets rename 旧路径 新名字，例如 assets rename 素材/a.mp4 开场.mp4（新名字只写名字，不带 /）')
    (rel, is_dir, listed), = _expand(work, rest[:1])
    new_name = _check_new_name(rest[1])
    if new_name == rel.rsplit('/', 1)[-1]:
        raise Bad('新名字和旧名字一样，没有改。')
    if not is_dir and Path(new_name).suffix.lower() != Path(rel).suffix.lower():
        raise Bad(f'素材改名要保留扩展名 {Path(rel).suffix or "（它本来没有扩展名）"}：扩展名一改，软件就认不出它是什么了。写成 {Path(new_name).stem}{Path(rel).suffix}。')
    parent = rel.rsplit('/', 1)[0]
    new_rel = f'{parent}/{new_name}'
    dst = _solid(work, new_rel)
    if os.path.lexists(dst) and not _same_place(Path(work) / rel, dst):
        raise Bad(f'{new_rel} 已经有了，没有改。换个名字。')
    if is_dir:   # 分组改名：整个文件夹一步挪过去，引用按每个文件改
        pairs, fs_moves = [(f, new_rel + f[len(rel):]) for f, _ in listed], [(Path(work) / rel, dst)]
    else:        # 素材和它的旁车文件：旁车名字里的旧名字换成新名字
        old_name = rel.rsplit('/', 1)[-1]
        pairs = [(f, f'{parent}/{new_name}' + f.rsplit('/', 1)[-1][len(old_name):]) for f, _ in listed]
        fs_moves = [(Path(work) / old, Path(work) / new) for old, new in pairs]
    report = _relocate(work, pairs, fs_moves, f'素材改名 {rel} → {new_rel}')
    text = [f'{rel} 改成了 {new_rel}' + (f'（里面 {len(pairs)} 个文件）' if is_dir else '') + '。']
    if not is_dir and len(pairs) > 1:
        text.append('旁车文件跟着改了名：' + '、'.join(n.rsplit('/', 1)[-1] for _, n in pairs[1:]) + '。')
    text.append(_said(report))
    return '\n'.join(text), pairs, []


# 成员删素材文件要用户在对话里确认（软件这一层守，不靠说明）。用户说「把某个片子删掉」多半是从时间线上拿掉，不是删文件：
# 成员会把这句话当成删素材文件。从用户的随口一句里猜同意会误放（带否定的话也像同意），所以只认软件定好的一问一答：问话照 ASK 写、列出每一个要删的路径，用户点「删掉文件」或回一句很短的
# 肯定；要删的每一个都在那句问话里列着；之后用户又说了不删、留着这类话的，作废。改字以前问出去的问话（ASKED_BEFORE、点「删掉这几个文件」）照样认。
ASK = '要从项目里删掉文件吗？删了找不回来：'
ASKED_BEFORE = '要把这几个文件从项目里删掉吗？删了找不回来：'
PICK = '删掉文件'
YES = re.compile(r'^\s*(?:就按「删掉文件」来|删掉文件|就按「删掉这几个文件」来|删掉这几个文件|删掉吧?|删吧|删了吧|删|是|是的|好|好的|可以|可以删|确定|确定删除|确认|同意|嗯+|行|ok|yes)[。！!.~～\s]*$', re.I)
NO = re.compile(r'不要|不用|不能|不许|不必|先别|先不|暂时不|暂不|别|不删|不动|留着|保留|留下|放着|算了|等等|取消|以后再说|^\s*(?:就按「)?(?:否|不|不了)(?:」来)?[。！!.\s]*$')
CONSENT = ('删素材文件要用户在对话里确认，这一步什么都没删。用户说「把某个片子删掉」一般是从时间线上拿掉（cut rm 集名 片段编号），素材文件留着；'
           '不要为了能删文件去另存副本、cut swap 换进时间线。用户明说要删文件本身时，原样用这一句问他（路径照这次要删的写全，用顿号隔开）：'
           'ask owner "' + ASK + '{paths}" --choice "留着" --choice "' + PICK + '" --confirm（留着一定放第一个，不然他点了也不算数；--confirm 表示这是在确认删不删）。他选了删掉，再运行一次这条 assets delete … --yes。')
IN_USE = ('用户说把这个片子删掉，多半是要它从这一集里消失：用 cut rm 集名 片段编号 把那几段拿掉（编号用 cut show 看），素材文件留着不动。'
          '不要为了能删文件去另存副本、cut swap 换进时间线。用户明说要删文件本身，先把这几段从时间线上拿掉，再照 assets delete 给的那句问用户。')


def member(ctx):
    """这条命令是干活的成员发的（不是用户在窗口里点的，也不是用户自己在命令行里跑的）。"""
    seat = (ctx or {}).get('seat')
    return bool(seat) and seat != 'owner'


SPENT = '.creator/删素材用过的确认.json'   # 用过的确认：一条确认每个路径只删一次（删完把别的文件改成那个名字再删不认）；记在项目里，软件重开也认得


def _name(path):
    """比的时候用的写法：/ 分隔、不分大小写、顿号两边的空格不算。"""
    return '、'.join(x.strip() for x in _form(path).replace('\\', '/').strip().strip('/').casefold().split('、'))


def _asked(first):
    """问话第一行是软件定的那句（现在的，或者改字以前的）就回它的开头，不是回空。认问话只在这一处。"""
    return next((a for a in (ASK, ASKED_BEFORE) if first.startswith(a)), '')


def _paths_in(first):
    """问话第一行列的路径：按顿号拆开，以 素材/、时间线/处理过的素材/ 开头的才是新的一条，别的接回上一条（名字里带顿号）。"""
    out = []
    for part in first[len(_asked(first)):].split('、'):
        if out and not any(_name(part).startswith(r + '/') for r in ROOTS):
            out[-1] += '、' + part
        else:
            out.append(part)
    return {_name(x) for x in out} | {_name(x).rstrip('。？?') for x in out}


def _spent(work):
    try:
        return set(json.loads((Path(work) / SPENT).read_text(encoding='utf-8')))
    except (OSError, ValueError, TypeError):
        return set()


KEEP = re.compile(r'(?:(?:这些|这几[个条]|它们?|全部|暂时|先|都|全|还是|就)*(?:文件|素材|原片|视频)?(?:先|都|全|就)*(?:留着|保留|留下|放着|不删除?|不用删除?|别删除?|不要删除?|不动|别动)(?:这些|这几[个条]|原|全部)?(?:文件|素材|原片|视频|它们?)?(?:[，,]?(?:留着|保留|不删|不动))?[吧了。]?|取消|算了|以后再说|先不处理|留着备用|否|不用了?|不了)[吧了。]?')   # 不动手的那一项，整个叫法就是这个意思（「保留副本，删除原文件」不是）


def _unsafe_first(asked):
    """带编号选项的问话，第一项不是「留着」这类认得的：第一个按钮最显眼、最容易随手点上，不能是删，也不能是看不出删不删的。
    按钮是软件接在问话最后面的那几行（core/desk/desk.py 的 --choice），从末尾往前认；正文里自己写的编号不算，只有正文里有编号、后面没有按钮的，分不清，也不认。
    软件这一层守，不靠说明叫成员排对；成员排错了就不认，让它照 CONSENT 重问。没带选项、用户自己打字答的照旧。"""
    rows, first = asked.rstrip().split('\n')[1:], None
    for i, row in enumerate(reversed(rows)):
        if not (m := re.fullmatch(r'(\d)\. (.+)', row.strip())):
            break
        if m.group(1) == '1':
            first = re.split(r'[：:]', m.group(2), maxsplit=1)[0].strip() if i else None   # 只有一项的不是按钮
            break
    return not KEEP.fullmatch(first) if first else any(re.match(r'\s*\d\. ', row) for row in rows)


def _not_again(said, asked, want):
    """后来又问过要删的里面哪一个，这次没答应：以最后那次为准，前面答应过的作废。"""
    first = asked.split('\n', 1)[0].strip()
    return bool(_asked(first) and want & _paths_in(first)) and not (YES.match(said) and not NO.search(said))


def consented(heard, targets, work='', job=None):
    """用户在这件活里有没有确认删这几个路径：有的话给出这条确认的编号（删前交给 spend），没有给 None。heard 是 [(用户的话, 它回答的问题)]，
    targets 是相对项目的路径（素材/a.mp4、素材/某分组）。只认：问话第一行照 ASK 写、列出的路径里有每一个 target，用户回的是 YES 那几种、
    这条确认还没删过这几个路径；之后用户说过 NO 那类话的作废。确认的编号：第几件活、这一问一答、同样的一问一答这是第几次。"""
    said_all = [(str(s or ''), str(a or '')) for s, a in heard or []]
    want, spent, seen = {_name(t) for t in targets}, _spent(work), {}
    for i, (said, asked) in enumerate(said_all):
        seen[said, asked] = n = seen.get((said, asked), -1) + 1
        first = asked.split('\n', 1)[0].strip()
        if not _asked(first) or _unsafe_first(asked.strip()) or not YES.match(said) or NO.search(said):   # 带选项的，第一项还得是「留着」这类
            continue
        key = hashlib.sha1(json.dumps([str(job), said, asked, n], ensure_ascii=False).encode('utf-8')).hexdigest()
        if want <= _paths_in(first) and not any(f'{key} {t}' in spent for t in want) and not any(NO.search(later) or _not_again(later, a, want) for later, a in said_all[i + 1:]):
            return key
    return None


def spend(work, key, targets):
    path = Path(work) / SPENT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(_spent(work) | {f'{key} {_name(t)}' for t in targets}), ensure_ascii=False), encoding='utf-8')


def delete(work, rest, ctx=None):
    if '--user-said' in rest:   # 早先的写法：确认看的是对话，这一项不用了
        at = rest.index('--user-said')
        rest = rest[:at] + rest[at + 2:]
    yes = '--yes' in rest
    flags = [a for a in rest if a.startswith('--')]
    if set(flags) - {'--yes'}:
        raise Bad(f'不认识 {" ".join(set(flags) - {"--yes"})}。写法：assets delete 路径… [--yes]')
    targets = [a for a in rest if not a.startswith('--')]
    if not targets:
        raise Bad('写法：assets delete 素材/a.mp4 [素材/某分组] [--yes]。不加 --yes 只列出会删什么。')
    expanded, spared = _expand(work, targets), []
    for i, (rel, is_dir, listed) in enumerate(expanded):   # 旁边的 .txt、.xmp、.yaml 多半是用户自己写的笔记、调色，没说要删；软件记来历用的是 .json，跟着一起删
        side = [] if is_dir else [f for f, _ in listed if f != rel and not f.lower().endswith('.json')]
        expanded[i] = (rel, is_dir, [x for x in listed if x[0] not in side])
        spared += [f for f in side if _key(f) not in {_key(r) for r, _, _ in expanded}]
    kept = f'旁边的 {"、".join(spared)} 没动，要删就把它也写上。' if spared else ''
    mapping = {_key(f): (f, None) for _, _, listed in expanded for f, _ in listed}
    used = _tl_uses(work)
    blocked = {}
    for key, (f, _n) in mapping.items():
        for ep, n in used.get(key, {}).items():
            blocked.setdefault(ep, []).append(f'{f}（{n} 个片段）')
    drafts = _draft_uses(work, mapping)
    mended = _mended(work, dependencies=True)
    jobs = [job for key in mapping for job in mended.get(key, [])]
    warning = f'后期 {"、".join(jobs)} 还要用这些原片，删除后无法复查或重做。' if jobs else ''
    if blocked or drafts:
        lines = ['有素材正被用着，没有删（时间线上的片段会变成找不到素材）：']
        lines += [f'- 「{ep}」这一集用着 {"、".join(items[:5])}' + (f' 等 {len(items)} 个' if len(items) > 5 else '') for ep, items in sorted(blocked.items())]
        lines += [f'- 剪映草稿 {d} 引用了 {n} 处' for d, n in sorted(drafts.items())]
        if warning:
            lines.append(warning)
        lines.append(IN_USE if member(ctx) else '先在那几集里换掉或删掉这些片段（cut swap、cut rm），或者只删没人用的那几个；确实要删被用着的，请先问用户。')
        raise Bad('\n'.join(lines))
    total = sum(s for _, _, listed in expanded for _, s in listed)
    count = sum(len(listed) for _, _, listed in expanded)
    head = f'要删 {count} 个文件（含旁车文件），共 {_size(total)}：' + '、'.join(rel for rel, _, _ in expanded) + '。没有时间线和剪映草稿用着它们。' + kept + warning
    if not yes:
        return head + '\n只列出来，没有删。确认要删就在命令后面加 --yes' + ('（要用户先在对话里确认，见 assets delete 被拒时给的那句）' if member(ctx) else '') + '。删的只是项目里的这份副本，项目外的原片不动，删了没有回收站。', [], []
    if member(ctx):
        heard = (ctx or {}).get('heard')
        if not (key := consented(heard() if callable(heard) else [], [rel for rel, _, _ in expanded], work, (ctx or {}).get('job'))):
            raise Bad(warning + CONSENT.format(paths='、'.join(rel for rel, _, _ in expanded)))
        spend(work, key, [rel for rel, _, _ in expanded])   # 先记上：删到一半出错也不能再用
    gone = []
    for rel, is_dir, listed in expanded:
        for f, _ in listed:
            p = Path(work) / f
            try:
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
                p.unlink()
            except FileNotFoundError:
                pass
            except OSError as error:
                raise Bad(f'{f} 删不掉（{error.strerror or type(error).__name__}），可能被别的软件开着。已经删了 {len(gone)} 个；这次的确认已经用掉了，请用户关掉开着它的软件，再用那句问话问一次用户、点了删掉再删。')
            gone.append(f)
        if is_dir:
            for top, dirs, _n in sorted(os.walk(Path(work) / rel), key=lambda x: -len(x[0])):
                try:
                    Path(top).rmdir()
                except OSError:
                    pass
    return f'删了 {len(gone)} 个文件，共 {_size(total)}（只删了项目里的这份副本）。' + kept + warning, [], gone


def run(command, rest, work, ctx=None):
    """回 (给 AI 的话, [(旧位置, 新位置)], [删掉的位置])；后两项给索引跟着改。ctx：谁发的命令、用户在这件活里说过什么（删素材要用）。"""
    work = Path(work).resolve()
    actions = dict(groups=lambda: (groups(work), [], []), group=lambda: group(work, rest), rename=lambda: rename(work, rest), delete=lambda: delete(work, rest, ctx))
    if command in actions:
        try:
            return actions[command]()
        except OSError as error:   # 中途没成的，_relocate 已经全部放回去了
            raise Bad(f'没做成：{error.strerror or type(error).__name__}（可能被剪辑软件或别的程序开着）。已经全部放回原样，什么都没改。告诉用户是哪个软件开着这些文件，请用户关掉它。') from None
    raise Bad(f'没有 {command} 这个子命令。\n{USAGE}')
