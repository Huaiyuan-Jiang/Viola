"""交片时重读文稿和本轮逐句对片证据，不需要图像库或解码器。"""

from contextvars import ContextVar
import hashlib
import json
from pathlib import Path
import re
import stat
from xml.etree import ElementTree
import zipfile

from . import batch, compare, references

VIDEO = set('.mp4 .mov .mkv .webm .m4v .avi .flv .ts .m2ts .mts .wmv .mpg .mpeg .vob'.split())
TEXT = {'.txt', '.md', '.docx'}
MANIFEST = '逐句凭据.json'
LOCATIONS = '出处核对.tsv'
RECEIPT = '出处凭据.json'
BIG = 200 << 20   # 比这大的片子不为了认是不是同一份整份读一遍，取几段算（parts）
SCRIPT = re.compile(
    r'文案|解说稿|口播稿|解说词|旁白稿?|讲解稿|配音稿|讲稿|讲述稿|台本|逐字稿|故事稿|叙述稿|脚本|正文'
)
AUX = re.compile(
    r'说明|清单|记录|审片|核对|提纲|大纲|时间码|时间线|制作报告|实测|检查|备选标题|素材表|字幕表|操作手册|字幕稿'
)
BAD = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    IndexError,
    OverflowError,
    RecursionError,
    zipfile.BadZipFile,
    ElementTree.ParseError,
    RuntimeError,
)


READS = ContextVar('footage_reads', default=None)


def reading(path, reason=None):
    active = READS.get()
    if active is None:
        return
    root, versions, reasons = active
    if reason:
        reasons.add(reason)
    st = path.stat()
    versions[path.relative_to(root).as_posix()] = [st.st_ino, st.st_size, st.st_mtime_ns]


def regular(path, directory=False):
    try:
        st = path.lstat()
    except FileNotFoundError:
        return False
    return not (getattr(st, 'st_file_attributes', 0) & 0x400) and (
        stat.S_ISDIR(st.st_mode) if directory else stat.S_ISREG(st.st_mode)
    )


def safe(root, name):
    parts = Path(name)
    if parts.anchor or not parts.parts or '..' in parts.parts or ':' in name or '\\' in name:
        raise ValueError('路径不合法')
    for part in parts.parts[:-1]:
        root = root / part
        if not regular(root, True):
            raise ValueError('文件夹不存在或是链接')
    path = root / parts.name
    if not regular(path):
        raise ValueError('文件不存在或是链接')
    return path


def lines_of(path, rows=False):
    reading(path)
    if path.stat().st_size > 16_000_000:
        raise ValueError('文件太大')
    if path.suffix.lower() != '.docx':
        return path.read_text('utf-8-sig').splitlines()
    with zipfile.ZipFile(path) as z:
        info = z.getinfo('word/document.xml')
        if info.file_size > 8_000_000:
            raise ValueError('正文太大')
        xml = z.read(info)
    if b'<!DOCTYPE' in xml:
        raise ValueError('文档格式不支持')
    w = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
    doc = ElementTree.fromstring(xml)

    def paragraph(p):
        return ''.join(
            t.text or '' if t.tag == w + 't' else '\n' if t.tag == w + 'br' else '' for t in p.iter()
        )

    if not rows:
        return [paragraph(p) for p in doc.iter(w + 'p')]
    # 同一表行的时间、页码、正文经常分属不同单元格。手填旧表仍按原来的段号读取。
    result = []

    def visit(node):
        if node.tag == w + 'tr':
            result.append(
                ' | '.join(' '.join(map(paragraph, c.iter(w + 'p'))) for c in node.findall(w + 'tc'))
            )
        elif node.tag == w + 'p':
            result.append(paragraph(node))
        else:
            for child in node:
                visit(child)

    visit(doc)
    return result


def digest(path):
    if not regular(path) or path.stat().st_size > 16_000_000:
        raise ValueError('凭据缺失或大小异常')
    reading(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stamp(movie):
    reading(movie)
    st = movie.stat()
    return [st.st_size, st.st_mtime_ns, st.st_ino, batch.changed(movie)]


def parts(source, size):
    """大文件的指纹：大小，加上均匀取的五段各 1 MB（第一段是开头，最后一段是结尾）。plugins/gfx/common.py 的 parts 是同一种算法。"""
    h, one = hashlib.sha256(str(size).encode()), 1 << 20
    for k in range(5):
        source.seek(max(0, size - one) * k // 4)
        h.update(source.read(one))
    return h.hexdigest()


def content(movie, version, quick=None):
    """内容指纹。取几段算的前面写 quick:，和整份算的分得开：以前存下的凭据记的是整份的，照旧整份核对。"""
    # Windows 取不到更改时间时，batch.changed 已经返回了整份文件的摘要。
    if not quick and isinstance(version[3], str):
        return version[3]
    if quick is None:
        quick = version[0] > BIG
    with movie.open('rb') as source:
        result = 'quick:' + parts(source, version[0]) if quick else hashlib.file_digest(source, 'sha256').hexdigest()
    if stamp(movie) != version:
        raise OSError('读片期间文件有变，请重新核对。')
    return result


def matches(movie, saved, checksum=None):
    current = stamp(movie)
    if current == saved:
        return True
    # 旧记录没有内容指纹。文件信息有变时，不能仅凭大小和日期认定还是原片。
    return bool(checksum and current[0] == saved[0] and content(movie, current, str(checksum).startswith('quick:')) == checksum)


def still_key(movie, version):
    # 出处表中的截图名绑定取图当时的文件编号。还原同一份备份后编号可能不同。
    return (movie, version[2], version[0], version[1]) if len(version) >= 3 else batch.version(movie)


def _still(folder, checksum):
    if not re.fullmatch('[a-f0-9]{64}', checksum):
        raise ValueError('单帧指纹不对')
    path = safe(folder.parent, f'{batch.STILLS}/{checksum}.jpg')
    if digest(path) != checksum:
        raise ValueError('截图已变')
    return f'../{batch.STILLS}/{path.name}'


def save(root, folder, movie, manuscript, lines, first, sheet, frames, source_stamp, checksum):
    record = dict(
        source=movie.relative_to(root).as_posix(),
        stamp=source_stamp,
        source_sha256=checksum,
        text=manuscript.relative_to(root).as_posix(),
        body=first,
        lines=lines,
        table=digest(sheet),
        frames={p.name: digest(p) for p in set(frames)},
        shared=True,
    )
    body = json.dumps(record, ensure_ascii=False)
    try:
        if not matches(movie, source_stamp, checksum):
            return False
    except OSError:
        return False
    (folder / MANIFEST).write_text(body, encoding='utf8')
    return True


def proofs(root, started, filename=MANIFEST):
    folder = root
    for part in ('.creator', 'scratch', 'reel'):
        folder = folder / part
        if not regular(folder, True):
            return
    for page in folder.glob('proof_*'):
        if not regular(page, True):
            continue
        proof = page / filename
        if regular(proof) and proof.stat().st_mtime >= started - 1:
            yield proof


def open_record(root, proof, videos):
    reading(proof)
    if proof.stat().st_size > 4_000_000:
        raise ValueError('凭据太大')
    data = json.loads(proof.read_text('utf8'))
    if (
        not isinstance(data, dict)
        or not isinstance(data.get('frames'), dict)
        or not isinstance(data.get('text'), str)
    ):
        raise ValueError('凭据格式不对')
    movie = safe(root, data['source'])
    if movie.suffix.lower() not in VIDEO or (videos and movie not in videos) or not matches(
        movie, data['stamp'], data.get('source_sha256')
    ):
        raise ValueError('原片已换')
    folder = proof.parent
    sheet = safe(folder, '逐句核对.tsv')
    if digest(sheet) != data['table'] or not data['frames']:
        raise ValueError('核对表已变')
    for name, checksum in data['frames'].items():
        if data.get('shared') is True:
            _still(folder, checksum)
        elif digest(safe(folder, name)) != checksum:
            raise ValueError('截图已变')
    old = data['lines']
    first = data['body']
    if (
        type(first) is not int
        or not isinstance(old, list)
        or not all(isinstance(x, str) for x in old)
        or not 1 <= first <= len(old)
    ):
        raise ValueError('正文范围不对')
    entries = compare.sentences(old[first - 1 :], first)
    table = lines_of(sheet)
    if not entries or len(entries) + 1 != len(table) or table[0].split('\t') != compare.SUBJECTS:
        raise ValueError('缺行')
    for (loc, sentence), line in zip(entries, table[1:]):
        fields = line.split('\t')
        if (
            len(fields) != 8
            or not fields[0].startswith(loc + '-')
            or fields[1] != sentence
            or compare.subject_issue(fields[2].split(','), fields[3:])
        ):
            raise ValueError('未逐句确认')
    return data


def installation_note(path):
    if path.name == '先看这里.txt':
        package, prefix = path.parent, '【剪映草稿安装包：'
    elif path.name == 'installed.txt' and path.parent.name == '_setup':
        package, prefix = path.parent.parent, '草稿「'
    else:
        return False
    if not regular(package / '双击安装剪映草稿.bat') or not regular(package / '_setup/install.ps1'):
        return False
    try:
        with path.open('r', encoding='utf-8-sig') as f:
            first = f.readline(256)
        return first.startswith(prefix) and (path.name != 'installed.txt' or '」已经装进剪映' in first)
    except (OSError, UnicodeError):
        return False


def documents(root, started, *, include_root=False, images=None):
    videos, docs = [], []
    pending = [root]
    while pending:
        here = pending.pop()
        for p in here.iterdir():
            if p.name.startswith('.') or p.name in ('旧版', 'node_modules'):
                continue
            if regular(p, True):
                if here != root or p.name in ('素材', '原片', '导出', '交付'):
                    pending.append(p)
                continue
            ext = p.suffix.lower()
            if images is not None and ext in references.IMAGES and regular(p):
                if p.relative_to(root).parts[0] not in ('导出', '交付'):
                    images.append(p)
            if ext not in TEXT | VIDEO or not regular(p):
                continue
            parts = p.relative_to(root).parts
            if ext in VIDEO and parts[0] not in ('导出', '交付'):
                videos.append(p)
            elif (
                ext in TEXT
                and (parts[0] in ('导出', '交付') or (include_root and here == root))
                and not AUX.search(p.stem)
                and p.stat().st_mtime >= started - 1
                and not installation_note(p)
            ):
                docs.append(p)
    return videos, docs


def missing(lines, old, first):
    before = dict(compare.sentences(old[first - 1 :], first))
    pending = []
    previous = False
    for loc, sentence in compare.sentences(lines[first - 1 :], first):
        changed = before.pop(loc, None) != sentence
        if changed or previous:
            pending.append(f'第{loc.split(".")[0]}行「{sentence}」')
        previous = changed
    if before:
        pending.append('原表多出' + '、'.join(before) + '，请按现稿重新核对')
    return pending


def objections(root, started, path, lines):
    # cut.review 是原始审片事件。同一份文稿按条目 id 消项，旧版确认不算。
    if not regular(root / '.creator', True) or not regular(root / '.creator/jobs', True):
        return []
    events = []
    for job in (root / '.creator/jobs').iterdir():
        log = job / 'events.jsonl'
        if (
            not job.name.isdecimal()
            or not regular(job, True)
            or not regular(log)
            or log.stat().st_mtime < started - 1
        ):
            continue
        reading(log)
        with log.open(encoding='utf-8-sig') as stream:
            for raw in stream:
                if 'cut.review' not in raw:
                    continue
                try:
                    event = json.loads(raw)
                except ValueError:
                    continue
                if (
                    isinstance(event, dict)
                    and event.get('kind') == 'cut.review'
                    and event.get('t', 0) >= started
                    and Path(event.get('path', '')) == path.relative_to(root)
                ):
                    events.append(event)
    pending = {}
    for event in sorted(events, key=lambda x: x['t']):
        if event.get('action') in ('withdraw', 'cancel', 'archive'):
            # cut reports archived disagreements to the user separately.
            pending.pop(event.get('issue'), None)
        for item in event.get('items', []):
            if item.get('kind') == 'must':
                pending[item.get('id') or str(len(pending))] = item
            elif (
                item.get('kind') == 'confirm' and item.get('evidence') and event.get('sha256') == digest(path)
            ):
                ids = item.get('resolves', [])
                for key in ids if isinstance(ids, list) else [ids]:
                    pending.pop(key, None)
    errors = []
    for key, item in pending.items():
        n = item.get('line')
        where = (
            f'第{n}行「{lines[int(n)-1]}」'
            if str(n).isdecimal() and 1 <= int(n) <= len(lines)
            else '位置未明'
        )
        errors.append(
            f'未核 {path.name} {where}，审片必改项 {key}「{item.get("say","")}」缺本版复核证据。请审片员看改后画面逐项确认。'
        )
    return errors


def located(root, started, videos, drafts):
    bodies = {p.relative_to(root).as_posix(): digest(p) for p in drafts}
    for proof in sorted(proofs(root, started, RECEIPT), key=lambda p: p.stat().st_mtime_ns, reverse=True):
        try:
            reading(proof)
            if proof.stat().st_size > 4_000_000:
                continue
            data = json.loads(proof.read_text('utf8'))
            if not isinstance(data, dict) or not isinstance(data.get('bodies'), dict):
                continue
            if any(data['bodies'].get(k) != v for k, v in bodies.items()):
                continue
            folder = proof.parent
            sheet = safe(folder, LOCATIONS)
            sources, files = data['sources'], data['files']
            if not isinstance(sources, dict) or not isinstance(files, dict) or not sources or not files:
                continue
            if digest(sheet) != data['table'] or not any(name.startswith('出处_') for name in files):
                continue
            checksums = data.get('source_sha256', {})
            if not isinstance(checksums, dict) or any(
                not matches(safe(root, k), v, checksums.get(k)) for k, v in sources.items()
            ):
                continue
            if any(digest(safe(folder, k)) != v for k, v in files.items()):
                continue
            stills = data.get('stills')
            if stills is not None and not isinstance(stills, dict):
                continue
            table = lines_of(sheet)[1:]
            expected = references.group(drafts)
            if len(table) != len(expected):
                continue
            index = references.page_index(
                [root / k for k in sources if Path(k).suffix.lower() in references.IMAGES]
            )
            for row, ((_, times, refs), spots) in zip(table, expected.items()):
                movie = row.split('\t')[2]
                frames = []
                if times:
                    if movie not in sources or safe(root, movie) not in videos:
                        break
                    key = still_key(root / movie, sources[movie])
                    frames = [batch.basename(key, int(round(t * 1000))) + '.jpg' for t in times]
                    if stills is not None:
                        frames = [_still(folder, stills[k]) for k in frames]
                    elif any(k not in files for k in frames):
                        break
                if any(len(index[p]) != 1 for p in refs):
                    break
                paths = [index[p][0].relative_to(root).as_posix() for p in refs]
                if row != references.row(spots, movie, times, frames, paths):
                    break
            else:
                return True
        except BAD:
            continue
    return False


def review(given, commands=None, counts=None):
    root = Path(given['work']).resolve()
    task = given.get('task') or ''
    started = float(given['started'])
    # 根目录也可直接交图文稿。只认这件活里新写、正文确有出处的文件。
    videos, docs = documents(
        root, started, include_root=bool(started and re.search('图文|对照|页码|时间码', task))
    )
    # “看素材”也可能是读静图。没有视频时，只有明确要以视频为来源的稿件才报缺片。
    requested = re.search(
        r'原片|片源|(?:看|播放|根据|对照|从|参考)[^。\n，、写做编拍]{0,18}(?:视频|动画|电影|剧集|影片|录像)'
        r'|(?:视频|动画|电影|剧集|影片|录像)(?:里|中|文件)',
        task,
    ) or any(ext in task.lower() for ext in VIDEO)
    explicit = SCRIPT.search(task) and (requested or (videos and re.search('看|素材|视频|动画|电影|剧集|影片', task)))
    if not docs:
        return []
    named = [p for p in videos if p.name in task]
    records = []
    for proof in sorted(proofs(root, started), key=lambda p: p.stat().st_mtime_ns, reverse=True):
        try:
            data = open_record(root, proof, named or videos)
            records.append(data)
        except BAD:
            continue
    errors, seen, drafts = [], set(), {}

    def request(head, path, draft=False):
        separate = commands is not None and given.get('path_args')
        line = references.command(path, draft, path_args=separate)
        if commands is not None:
            commands[len(errors)] = head, line, path, draft
        errors.append(head if separate else head + '\n' + line)

    for path in sorted(docs, key=lambda p: (p.suffix.lower() == '.docx', p)):
        if (
            not SCRIPT.search(path.stem)
            or not explicit
            and re.search('标题|文案说明|配文|素材|备选|字幕|笔记|报告', path.stem)
        ) and (
            re.search('标题|讲义|手册|笔记|报告|转写|文档目录|简介|策划|对照表', path.stem)
            or not explicit
            and re.search('剪辑|成片|封面|转写|提取字幕|剪映|混剪|预切|听写|拉片', task)
        ):
            continue
        try:
            if videos or explicit:
                reading(path, '实交文稿逐句对片')
            lines = lines_of(path)
        except BAD:
            errors.append(f'未核 {path.name}，正文读取失败。请另存为 UTF-8 纯文本再核对。')
            continue
        try:
            anchors = list(
                references.entries(lines_of(path, True) if path.suffix.lower() == '.docx' else lines)
            )
        except BAD:
            errors.append(f'未核 {path.name}，正文范围读不出。请拆开过长的行或页码范围。')
            continue
        if not videos and not explicit:
            if any(pages for _, _, _, pages in anchors):
                reading(path, '实交文稿的页码')
                drafts.setdefault(path.with_suffix(''), {})[path] = anchors
            continue
        if path.parent == root and not anchors:
            continue
        errors.extend(objections(root, started, path, lines))
        if anchors and not explicit and not SCRIPT.search(path.stem):
            drafts.setdefault(path.with_suffix(''), {})[path] = anchors
            continue
        key = (path.with_suffix(''), tuple(lines))
        if key in seen:
            continue
        seen.add(key)
        rel = path.relative_to(root).as_posix()
        record = next(
            (d for d in records if Path(d['text']).with_suffix('') == Path(rel).with_suffix('')), None
        )
        first = record['body'] if record else 1
        old = record['lines'] if record else []
        # 只允许略过简短的标题和封面语，不能靠 --body 从中段起核。
        if first > 1 and (
            first > 8
            or len([x for x in lines[: first - 1] if x.strip()]) > 3
            or lines[: first - 1] != old[: first - 1]
        ):
            old, first = [], 1
        bad = missing(lines, old, first)
        if record and not bad and first == record['body'] and old == lines:
            continue
        why = '看片写稿' if explicit else '有原片且交付为文稿，按看片写稿核对'
        if not videos:
            why += '，缺原片，请先把原片放回素材目录'
        examples = '、'.join(x[:60] for x in bad[:2]) or '正文为空或行号有变'
        request(f'未核 {rel}（{why}）。本轮逐句凭据缺失或已失效，{len(bad)} 句待核。{examples}。请生成定位草表。', rel, draft=True)
    for family in drafts.values():
        family = dict(sorted(family.items()))
        verified = located(root, started, named or videos, family)
        count = len(references.group(family))
        if counts is not None:
            counts['checked' if verified else 'unchecked'] += count
        if verified:
            continue
        rel = min(family, key=lambda p: p.suffix.lower() == '.docx').relative_to(root).as_posix()
        request(f'未核 {rel}，共 {count} 处带时间或页码的引用缺本版凭据。', rel)
    return errors
