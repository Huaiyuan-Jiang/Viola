"""同一集以前导出过的几份还在，后来又要遮的那几秒它们没带着：导出完说一声是哪几份。只提醒，不拦，旧的不删、不改名。

没遮好的是哪几秒、怎么说，都照 unmade.py，这里只管找出旧的那几份：
- 成片照 .creator/成片来历 认，导出时记着是哪一集（shell/cut/post-film.cjs）。以前的版本没记的，只看和这次同名的，照实说查不到。
- 剪映草稿、PR 工程、交换文件没有来历，照它们自己写着的认：里面有这一集的名字，和每一段放的是哪个文件的哪几秒。认不出来的不说，不猜。
没做过后期的项目，看一眼就回去。"""
import json
import os
import re
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from urllib.parse import unquote, urlsplit
from urllib.request import url2pathname

from . import footage, masked, raw_kept, unmade

MOST = 3   # 一条回话里最多说几份，一份最多说几处
BARE = ('bare', 'left', 'old', 'older', 'without')
UNREAD = (*footage.BROKEN, LookupError, ArithmeticError, ET.ParseError)
DRAFT = 'draft_content.json'
KINDS = dict(draftout=(DRAFT,), nleout=('.otio', '.fcpxml'), deliver=('.xml',))


# ---- 成片 ----
def _note(book, path):
    """导出这条成片时记的那一笔，照内容认，改过名、挪过地方的也认得。没记过的回 None。"""
    book._load()
    return book.by_quick.get(masked._quick(path)) if path.stat().st_size in book.long else None


def _same(one, two):
    """两条成片是不是同一集：照集的编号，哪一条没有编号就照集名。"""
    key = 'ep' if one.get('ep') and two.get('ep') else 'name'
    return bool(one.get(key)) and one[key] == two.get(key)


def _stem(path):
    """「第1集」「第1集_2」「第1集_v2」是一个名字。"""
    return re.sub(r'(?:[_\-\s]*v\d+|_\d{1,3})+$', '', Path(path).stem, flags=re.I).casefold()


def films(work, files, top=None):
    """刚出好的是 files（项目里的相对路径，同一集的）。同一集以前出的成片里没遮好的，一处一句。"""
    try:
        if not unmade.worked(work):
            return []
        work = Path(work).resolve()
        book, new, every = footage.Book(work), [work / str(f) for f in files], []
        got = unmade.asks(work, top, book)
        if not any(got):
            return []
        for box in ('导出', '导出/旧版', '交付'):
            if (work / box).is_dir() and work in (work / box).resolve().parents:
                every += [p for p in (work / box).iterdir() if p.suffix.lower() in footage.VIDEO and p.is_file() and p not in new]
        mine, stems, found = [n for p in new if p.is_file() and (n := _note(book, p))], {_stem(p) for p in new}, []
        for path in sorted(every, key=lambda p: -p.stat().st_mtime):
            note = _note(book, path)
            if not (any(_same(note, n) for n in mine) if note else _stem(path) in stems):
                continue
            rows = [r for r in unmade.rows(work, path, got, book=book) if r['how'] in (*BARE, 'unsure', 'lost')]
            found.append([unmade.line(path.relative_to(work).as_posix(), r) for r in rows])
        return _told(found)
    except footage.BROKEN:
        return []


def _told(found):
    """found 是一份一串话，新的在前。"""
    found, out = [list(dict.fromkeys(x)) for x in found if x], []
    for lines in found[:MOST]:
        out += lines[:MOST] + ([f'另外还有 {len(lines) - MOST} 处也是这样。'] if len(lines) > MOST else [])
    return out + ([f'以前导出的还有 {len(found) - MOST} 份也是这样。'] if len(found) > MOST else [])


# ---- 剪映草稿、剪辑工程：把软件自己写的那一份读回来 ----
# 每一种都回 (这一集叫什么, [(哪个文件, 从它的第几秒起, 用了几秒, 放在第几秒, 占几秒)], [导的时候就写明没遮的是第几秒到第几秒])。只看画面，关掉的不看
def _draft(path):
    doc, about = json.loads(path.read_text(encoding='utf-8')), (path.parent / '剪映草稿说明.txt').read_text(encoding='utf-8')
    files = {m['id']: path.parent.joinpath(*m['path'].split('/')[-2:]) for m in doc['materials']['videos']}
    clips = [(files[s['material_id']], *(s[k][x] / 1e6 for k in ('source_timerange', 'target_timerange') for x in ('start', 'duration')))
             for t in doc['tracks'] if t['type'] == 'video' for s in t['segments'] if s['visible']]
    return re.match('这份剪映草稿由小薇从时间线「(.+)」导出。', about)[1], clips, re.findall(r'^- (第 [\d.]+ 秒到 [\d.]+ 秒)的「', about, re.M)


def _otio(path):
    doc, clips = json.loads(path.read_text(encoding='utf-8')), []
    for t in doc['tracks']['children']:
        at = 0.0
        for c in t['children']:
            if not (span := c.get('source_range')):   # 叠化不占地方
                continue
            start, long = (span[k]['value'] / span[k]['rate'] for k in ('start_time', 'duration'))
            if c['OTIO_SCHEMA'].startswith('Clip') and t['kind'] == 'Video' and t['enabled'] and c['enabled']:
                info = c['metadata']['creator_interface']
                clips.append((info['media'], start, long * info.get('speed', 1), at, long))
            at += long
    return doc['name'], clips, []


def _fcpxml(path):
    root, clips = ET.parse(path).getroot(), []
    sec = lambda node, key: float(Fraction((node.get(key) or '0s')[:-1]))   # noqa: E731
    files = {a.get('id'): url2pathname(urlsplit(a.find('media-rep').get('src')).path) for a in root.iter('asset')}
    project = root.find('library/event/project')
    for item in project.find('sequence/spine'):
        for c in (item, *item.findall('asset-clip')):
            if c.tag == 'asset-clip' and c.get('enabled') != '0' and int(c.get('lane') or 0) >= 0:
                at = sec(item, 'offset') + (0 if c is item else sec(c, 'offset') - sec(item, 'start'))   # 接在下面的，照主轨那一段自己的秒数写
                pts = c.findall('timeMap/timept')
                clips.append((files[c.get('ref')], sec(c, 'start'), sec(pts[-1], 'value') if pts else sec(c, 'duration'), at, sec(c, 'duration')))
    return project.get('name'), clips, []


def _xml(path):
    seq, clips = ET.parse(path).getroot().find('sequence'), []
    fps = int(seq.findtext('rate/timebase')) * (1000 / 1001 if seq.findtext('rate/ntsc') == 'TRUE' else 1)
    files = {f.get('id'): path.parent / unquote(f.findtext('pathurl')) for f in seq.iter('file') if f.findtext('pathurl')}
    for t in seq.findall('media/video/track'):
        joint = 0
        for c in t if t.findtext('enabled') != 'FALSE' else []:
            if c.tag == 'transitionitem':
                joint = int(c.findtext('start'))
            if c.tag != 'clipitem' or c.findtext('enabled') == 'FALSE':
                continue
            first, last, start = (int(c.findtext(k)) for k in ('in', 'out', 'start'))
            speed = float(c.findtext(".//parameter[parameterid='speed']/value") or 100) / 100
            shown = {k.findtext('when'): float(k.findtext('value')) for k in c.iterfind(".//parameter[parameterid='graphdict']/keyframe")}   # 变速的剪点落在两帧中间时，写着准的那一刻
            clips.append((files[c.find('file').get('id')], shown.get(str(first), first * speed) / fps, (last - first) * speed / fps, (joint if start < 0 else start) / fps, (last - first) / fps))   # 开头是转场的，起点写在转场上
    return seq.findtext('name'), clips, []


def _read(path):
    """读不出来的（剪映打开过、改成它自己格式的，别的软件写的，写坏了的）是空的。"""
    try:
        return {'.json': _draft, '.otio': _otio, '.fcpxml': _fcpxml, '.xml': _xml}[path.suffix.lower()](path)
    except UNREAD:
        return '', [], []


def _outs(work, kinds):
    """导出、交付里的草稿、工程，新的在前：[(什么时候写的, 哪个文件)]。"""
    out = []
    for box in ('导出', '交付'):
        for at, dirs, names in os.walk(work / box) if work in (work / box).resolve().parents else []:
            dirs[:] = [] if DRAFT in names else [d for d in dirs if not d.startswith('.')]
            out += [((Path(at) / n).stat().st_mtime, Path(at) / n) for n in names if n.lower().endswith(kinds)]
    return sorted(out, key=lambda x: -x[0])


def _rows(work, book, got, clips):
    """这几段里没遮好的，秒数照它自己的时间线。"""
    found = []
    for file, start, used, at, long in clips:
        path = work / file
        if path.suffix.lower() in footage.VIDEO:
            found += book.layers(path.relative_to(work).as_posix() if work in path.parents else path, start, start + used, at, long / used if used else 0.0, None if used else at + long)
    return [r for r in unmade._find(work, book, found, got, None, False) if r['how'] in BARE]


def projects(work, plugin, since, text='', top=None):
    """刚导好的草稿、工程是 since 以后写的那几份。回 (哪一集, 同一集以前导的几份里没遮好的，一处一句)；这一次没导成的，集名是空的。text 是它自己的回话，里面点过名的不再说。"""
    try:
        if not unmade.worked(work):
            return '', []
        work = Path(work).resolve()
        every = _outs(work, KINDS[plugin])
        names = {name for at, path in every if at >= since - 0.05 and (name := _read(path)[0])}
        if not names:
            return '', []
        book, found = footage.Book(work), {}
        got = unmade.asks(work, top, book)
        for at, path in every if any(got) else []:
            if at >= since - 0.05 or f'旧工程「{path.name}」含' in text:
                continue
            name, clips, spans = _read(path)
            rows = _rows(work, book, got, clips) if name in names else []
            if rows or spans and name in names:   # 一次导出的两种格式说的是同几秒，并成一份说
                found.setdefault((path.parent, *(unmade.line('', r) for r in rows), *spans), (rows, spans, []))[2].append(path.name)
        said = []
        for (folder, *_), (rows, spans, files) in found.items():
            if files == [DRAFT]:
                name = (folder.parent if (folder.parent / '_setup').is_dir() else folder).relative_to(work).as_posix()   # 安装包说的是整个包
            else:
                name = f'{folder.relative_to(work).as_posix()}/{"、".join(files)}'
            said.append([unmade.line(name, r) for r in rows] + ([f'旧草稿「{name}」里有没处理过的原画面（{"、".join(spans)}），发之前先看一眼。'] if spans else []))
        return min(names), _told(said)
    except footage.BROKEN:
        return '', []


def asked(work, files):
    """窗口导完来问：files 是刚写好的那几份（项目里的相对路径），是成片就查旧成片，是剪辑工程就查旧工程。工程是什么时候写的，看文件自己的时间。"""
    new = [Path(work) / str(f) for f in files if str(f).lower().endswith(KINDS['nleout'])]
    try:
        return projects(work, 'nleout', min(p.stat().st_mtime for p in new))[1] if new else films(work, files)
    except OSError:   # 刚写好就被挪走、删掉了
        return []


# ---- 接在回话后面 ----
def said(work, what, name, lines, user=False, top=None):
    """成员听的，后面带一句要照实告诉用户；也记下来，交片时软件自己再对用户说。这一次没有的也记，不然旧的拿走了还照上一次的去说。用户自己跑的，直接说给他听。"""
    if not user:
        raw_kept.keep(work, 'old:' + what, name, lines, top)
    return '\n'.join([*lines, *([] if user or not lines else [unmade.SEE])])


def after(plugin, args, text, work, since, user=False, top=None):
    """导剪映草稿、剪辑工程的命令跑完：要接在回话后面的话，没有回空的。成片的在 main.py 的 finish 里说。"""
    if plugin not in KINDS or plugin == 'deliver' and list(args[:1]) != ['pr'] or not work:
        return ''
    name, lines = projects(work, plugin, since, text, top)
    return said(work, plugin, name, lines, user, top) if name else ''
