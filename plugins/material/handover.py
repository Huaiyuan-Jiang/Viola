"""交片时逐条核对屏上文字。只读项目内的文字、排版记录和时间线，不打开视频。"""
import hashlib
import json
import os
import re
import shlex
import sys
import tempfile
import time
import zipfile
from xml.etree import ElementTree
from collections import Counter, defaultdict
from pathlib import Path

if __name__ == '__main__' and not __package__:
    # 交片入口以文件名启动。只从软件自带的插件目录导入本包。
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = Path(__file__).resolve().parent.name

from . import collate, convert, screen, sync
from .words import theirs

BAD = (OSError, ValueError, TypeError, RecursionError, convert.Refuse, zipfile.BadZipFile, ElementTree.ParseError)
FILMS = {'.mp4', '.mov', '.mkv', '.webm', '.avi'}
IMAGES = {'.png', '.jpg', '.jpeg', '.webp'}
TEXT = {'.txt', '.md', '.docx', '.srt'}


# 交片程序一次只处理一轮。平时被其它工具导入时不收集路径。
TRACE = None


def used(path):
    if TRACE is None:
        return
    try:
        key = Path(path).resolve().relative_to(TRACE['root']).as_posix()
        st = Path(path).stat()
        TRACE['versions'][key] = [st.st_ino, st.st_size, st.st_mtime_ns]
    except (OSError, RuntimeError, ValueError):
        return


def receipt(messages):
    row = TRACE.copy()
    row.pop('root')
    row['files'] = sorted(row['versions'])
    row['unchecked'] = row.get('unchecked', [])
    row['missing'] = [item['message'] for item in row['unchecked']]
    # 可补的逐项明细在屏上文字核对表中，统一退一条摘要。
    needs = any(item['actionable'] for item in row['unchecked'])
    row['state'] = ('没过' if len(messages) > int(needs) else '未核' if row['missing'] else
                    '通过' if row['trigger'] else '不适用')
    row['ended'] = time.time()
    return row


def files(work, folder, pattern, limit=16000000):
    try:
        for p in convert._fenced(work, folder).glob(pattern):
            try:
                if convert._fenced(work, p).is_file() and (limit is None or p.stat().st_size <= limit):
                    yield p
            except BAD:
                continue
    except BAD:
        return


def read(work, path):
    p = convert._fenced(work, path)
    if not p.is_file() or p.stat().st_size > 16000000:
        return ''
    content = p.read_text(encoding='utf-8-sig')
    used(p)
    return content


def data(work, path):
    try:
        return json.loads(read(work, path))
    except BAD:
        return None


def paragraphs(work, path):
    if path.suffix.lower() == '.docx':
        lines = [line for _, line in convert.docx(path)[0]]
        used(path)
        return lines
    return read(work, path).splitlines()


def grams(text):
    return {text[i:i+2] for i in range(len(text)-1)}


class Sources:
    """按共同的相邻两字找出处。先用原稿，没对上再用转写，绝不拿生成的标题当原稿。"""
    def __init__(self):
        self.rows = []
        self.sentences = []
        self.index = defaultdict(list)
        self.amounts = defaultdict(list)
        self.size = 0

    def add(self, label, text):
        if self.size >= 500000:
            return
        text = re.sub(r'^\s*[-*+]\s+', '', text)   # 「- 3月份开始卖」开头的短横是列表记号，不是负号
        for part in re.split(r'[。！？；\n]', text):
            s = screen.clean(part)
            if len(s) >= 2 and not s.isdigit():
                self.sentences.append((label, part.strip()))
            for i in range(0, len(s), 200):
                if self.size >= 500000:
                    return
                chunk = s[i:i+240]
                if len(chunk) < 2:
                    continue
                for pair in grams(chunk):
                    self.index[pair].append(len(self.rows))
                for _, (number, _, _) in screen.quantities(chunk):
                    self.amounts[number].append(len(self.rows))
                self.rows.append((label, chunk))
                self.size += len(chunk)

    def find(self, text):
        scores = Counter()
        cleaned = screen.clean(text)
        for _, (number, _, _) in screen.quantities(cleaned):
            for i in self.amounts.get(number, ()):
                scores[i] += 3
        for pair in grams(cleaned):
            scores.update(self.index.get(pair, ()))
        return [self.rows[i] for i, count in scores.most_common(12) if count >= 2 or len(text) <= 3]


def sources(work, scratch, products):
    # 同一个文件即使在素材和交付各有一个硬链接，也不能同时充当成品和出处。
    outputs = set()
    for path in products:
        try:
            st = path.stat()
            outputs.add((st.st_dev, st.st_ino))
        except OSError:
            continue

    def independent(p):
        st = p.stat()
        return (st.st_dev, st.st_ino) not in outputs

    docs, spoken = Sources(), Sources()
    for dirname in ('素材', '加进来的素材'):
        for p in files(work, work / dirname, '**/*'):
            if p.suffix.lower() not in TEXT or docs.size >= 500000:
                continue
            try:
                if not independent(p):
                    continue
                for no, line in enumerate(paragraphs(work, p), 1):
                    if line.strip().startswith(('[画面]', '[表情]', '[字幕]', '【画面】', '【字幕】')):
                        continue
                    docs.add(f'{p.name} 第{no}行', line)
            except BAD:
                continue
    for p in files(work, scratch / 'material', '*/_job/transcript.json'):
        manifest = data(work, p.parents[1]/'manifest.json')
        media = manifest.get('source') if isinstance(manifest, dict) else None
        if not isinstance(media, str) or not media:
            continue
        try:
            source = convert._fenced(work, work/media)
            if source.relative_to(work).parts[0] in ('交付', '导出') or not independent(p):
                continue
            if not source.is_file() or not independent(source):
                continue
            from . import main
            if not manifest.get('fingerprint') or not main.matches(manifest, main.fingerprint(source)):
                continue
            used(source)
        except (*BAD, IndexError):
            continue
        rows = data(work, p)
        if isinstance(rows, list):
            for i, row in enumerate(rows):
                if isinstance(row, dict):
                    spoken.add(f'{p.parents[1].name} 第{i+1}段', str(row.get('text') or ''))
    return docs, spoken


class AddedText(str):
    """工具轮增读的文字或新增的意见。原时间线字卡与封面排版仍按基线处理。"""


def card_events(work, job):
    """只从核心写的本件流水取制卡提醒和实际出图记录。"""
    if not str(job).isascii() or not str(job).isdigit():
        return
    try:
        path = convert._fenced(work, work/'.creator/jobs'/str(job)/'events.jsonl')
        with path.open('rb') as stream:
            for line in stream:
                if b'gfx.card_warning' not in line and b'gfx.card_kept' not in line:
                    continue
                try:
                    row = json.loads(line)
                except BAD:
                    continue
                if isinstance(row, dict) and row.get('kind') in ('gfx.card_warning', 'gfx.card_kept'):
                    yield row
    except BAD:
        return


def signature(*values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def kept_cards(work, job, started):
    warned_keys = set()
    for event in card_events(work, job):
        key = event.get('key')
        if not isinstance(key, str) or not isinstance(event.get('t'), (float, int)) or event['t'] < started - .001:
            continue
        if event['kind'] == 'gfx.card_warning':
            warned_keys.add(key)
        elif key in warned_keys and isinstance(event.get('issues'), list) and isinstance(event.get('path_id'), str):
            yield event['path_id'], event


class CardText(str):
    """只把提醒附到当时出图的文字上。同句字幕不继承。"""


class Graphics(dict):
    def __init__(self):
        super().__init__()
        self.editable = {}


def graphics(work, started=0):
    book, jobs = Graphics(), {}
    try:
        lines = read(work, work / '时间线/处理过的素材/图形来源.jsonl').splitlines()
    except BAD:
        return book
    for line in lines:
        try:
            item = json.loads(line)
            if not isinstance(item, dict):
                continue
            command = str(item.get('命令', ''))
            parts = shlex.split(command.replace('\\n', '\u3000'))
            if len(parts) < 2 or parts[0] != 'gfx':
                continue
            words = [parts[3].replace('\u3000', ' ')] if parts[1] == 'card' and len(parts) >= 4 else []
            words.extend(parts[i+1].replace('\u3000', r'\n' if parts[1] == 'card' else ' ')
                         for i, key in enumerate(parts[:-1]) if key in ('--title', '--label', '--caption', '--source'))
            for key, value in zip(parts, parts[1:]):
                if key == '--text':
                    words.append(AddedText(value.split(',', 2)[-1]))
                elif key == '--titles':
                    words.extend(map(AddedText, value.split('|')))
            rel = item.get('文件')
            if isinstance(rel, str) and rel.strip():
                rel = rel.replace('\\', '/')
                book[rel] = [w for w in words if w.strip()]
                editable = parts[1] == 'card' and '--editable' in parts
                # 可编辑卡的底图没有文字。只核时间线上实际放进的文字片段。
                if editable:
                    book[rel] = []
                book.editable.pop(rel, None)
                job = item.get('核对任务')
                if parts[1] == 'card' and isinstance(job, int):
                    if job not in jobs:
                        jobs[job] = dict(kept_cards(work, job, started))
                    kept = jobs[job].get(hashlib.sha256(rel.encode()).hexdigest())
                    if kept and image_digest(convert._fenced(work, work/rel)) == kept.get('digest'):
                        target = book.editable if editable else book
                        target[rel] = [CardText(w) for w in words if w.strip()]
                        for word in target[rel]:
                            word.issues = kept['issues']
        except BAD:
            continue
    return book


def timelines(work, scratch, products):
    """导出快照优先。只有一集时可用回传包中的时间线，不能从多集里猜。"""
    targets = {p.relative_to(work).as_posix() for p in products if p.suffix.lower() in FILMS}
    subs = [p for p in products if p.suffix.lower() == '.srt']
    if not targets and not subs:
        return
    found, exported = {}, set()
    # 出片文件与结果记录可能先后落盘。第一次没找到同版记录时只重读一次。
    for _ in range(2):
        for p in files(work, scratch/'cut', '*/result.json'):
            result = data(work, p)
            if not isinstance(result, dict):
                continue
            name = str(result.get('file', '')).replace('\\', '/')
            if name in targets:
                exported.add(name)
                if not result.get('range') and (work/name).stat().st_mtime <= p.stat().st_mtime + 1 and (
                        name not in found or p.stat().st_mtime > found[name].stat().st_mtime):
                    found[name] = p
        if not targets or targets == set(found):
            break
    for name, p in found.items():
        yield Path(name).name, data(work, p.with_name('timeline.json')), p.with_name('实测.md'), True
    if targets:
        projects = {p.stem for p in files(work, work/'时间线', '*.json')
                    if isinstance(doc := data(work, p), dict) and doc.get('tracks')}
        for name in sorted(targets - set(found)):
            stem = re.sub(r'[_-]v\d+$', '', Path(name).stem, flags=re.I)
            yield Path(name).name, None, None, stem in projects or name in exported
        return
    docs = [(p, data(work, p)) for p in files(work, work/'时间线', '*.json')]
    docs = [(p, d) for p, d in docs if isinstance(d, dict) and d.get('tracks') and
            any(s.stem == p.stem or s.stem.startswith(p.stem + '_') for s in subs)]
    if len(docs) == 1:
        yield docs[0][0].name, docs[0][1], None, True
    elif docs:
        yield '时间线', None, None, False


def clips(doc, book):
    items, subs, editable = [], [], defaultdict(list)
    for track in doc.get('tracks') or []:
        if not isinstance(track, dict) or track.get('hidden') or track.get('visible') is False:
            continue
        for clip in track.get('clips') or []:
            if not isinstance(clip, dict) or clip.get('hidden') or clip.get('opacity') == 0:
                continue
            start = float(clip.get('start', 0))
            stop = start + float(clip.get('duration', 0))
            name = str(track.get('name') or '文字')
            if track.get('kind') == 'text':
                text = str(clip.get('text') or '')
                if not text.strip():
                    continue
                if '字幕' in name:
                    subs.append((start, stop, text))
                items.append((start, stop, name, text, True))
            else:
                media = str(clip.get('media', '')).replace('\\', '/')
                for field in getattr(book, 'editable', {}).get(media, ()):
                    editable[(round(start, 3), round(stop, 3), ''.join(field.split()))].append(field)
                for text in book.get(media, ()):
                    items.append((start, stop, Path(media).name, text, False))
    subs.sort()
    previous = {start: subs[i-1][2] for i, (start, _, _) in enumerate(subs) if i and start - subs[i-1][1] < 1}
    for start, stop, name, text, is_text in items:
        if is_text and '字幕' not in name:
            # cut text 的行宽可造成额外换行。只认与这张底图同起止的同一句，一块字只抵一次。
            matches = editable.get((round(start, 3), round(stop, 3), ''.join(text.split())))
            if matches:
                field = matches.pop()
                text = CardText(text)
                text.issues = field.issues
                text.original = str(field)
        nearby = ''
        if '字幕' in name:
            text = joined(previous.get(start, ''), text)
        if '字幕' not in name and stop-start <= 25:
            nearby = ''.join(s for a, b, s in subs if a < stop and b > start)
        yield f'{name} 第{start:g}秒', text, nearby


def joined(previous, text):
    """「不一定」在上一行末尾时，下一行的「等于」并未漏字。"""
    tail = screen.clean(previous)
    if not previous.rstrip().endswith(tuple('。？！?!；;')) and tail.endswith((*screen.MOD, *screen.BOUND)):
        return previous + text
    return text


def image_layers(work, scratch, products, book):
    """图像后缀不表示加过字。原路径用图形命令，另存或改名的图用文件内容配对。"""
    pictures = [p for p in products if p.suffix.lower() in IMAGES]
    def added(word):
        text = AddedText(word)
        text.issues = getattr(word, 'issues', ())
        return text

    covers = data(work, scratch/'cover/manifest.json')
    layouts = {}
    named = set()
    for rel, item in (covers.items() if isinstance(covers, dict) else ()):
        info = item.get('text_info') if isinstance(item, dict) else None
        if not isinstance(info, dict) or not isinstance(info.get('lines'), list):
            continue
        text = ''.join(str(s) for s in info['lines']).strip()
        if not text:
            continue
        named.add(rel.replace('\\', '/'))
        if isinstance(item.get('sha1'), str):
            layouts[item['sha1']] = [text]
    if pictures:
        sizes = {p.stat().st_size for p in pictures}
        for rel, words in book.items():
            if not words or Path(rel).suffix.lower() not in IMAGES:
                continue
            try:
                source = convert._fenced(work, work/rel)
                if source.is_file() and source.stat().st_size in sizes:
                    layouts.setdefault(image_digest(source), list(map(added, words)))
            except BAD:
                continue
    for p in pictures:
        rel = p.relative_to(work).as_posix()
        words = list(map(added, book.get(rel, ())))
        if not words and layouts:
            try:
                words = layouts.get(image_digest(p))
            except BAD:
                pass
        if words:
            for text in words:
                yield p.name, text, ''
        elif rel in named:
            # 原路径有加字记录，文件已换版。不能沿用旧版字样。
            yield p.name, '', ''


def image_digest(path):
    digest = hashlib.sha1()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            digest.update(chunk)
    used(path)
    return digest.hexdigest()


def exported(work, products):
    for p in products:
        try:
            yield from product_text(work, p)
        except BAD:
            yield p.name, '', ''


def product_text(work, p):
    ext = p.suffix.lower()
    if ext == '.srt':
        previous = ''
        for i, part in enumerate(re.split(r'\n\s*\n', read(work, p).strip()), 1):
            _, sep, tail = part.partition('-->')
            if sep:
                text = tail.partition('\n')[2].replace('\n', '')
                yield f'{p.name} 第{i}条', joined(previous, text), ''
                previous = text
    elif ext in TEXT and ('标题' in p.stem or '封面' in p.stem or '文案' in p.stem):
        number = 0
        for i, line in enumerate(paragraphs(work, p), 1):
            line = line.strip()
            if not line or line.startswith(('卖点：', '说明：')):
                continue
            label = f'{p.name} 第{i}行'
            if '标题' in p.stem and line.startswith(('·', '•', '- ', '* ')):
                number += 1
                label += f' 第{number}条标题'
            yield label, line, ''


def fingerprint(work, media):
    """和修音程序核对文件头尾指纹，防止用同名但已另剪的声音。"""
    path = convert._fenced(work, work/media)
    size = path.stat().st_size
    h = hashlib.sha1(str(size).encode())
    with path.open('rb') as f:
        h.update(f.read(1 << 20))
        if size > 2 << 20:
            f.seek(-(1 << 20), 2)
            h.update(f.read())
    used(path)
    return h.hexdigest()


def recording_words(work, scratch, media):
    tables = defaultdict(list)
    for p in files(work, scratch/'material', '*/manifest.json'):
        item = data(work, p)
        if isinstance(item, dict) and isinstance(item.get('source'), str):
            tables[Path(item['source'])].append((item, p.with_name('逐词时间.tsv')))
    if not tables:
        return []
    ledger = []
    if Path(media) not in tables:
        for line in read(work, scratch/'audiofix/来源.jsonl').splitlines():
            try:
                row = json.loads(line)
                if isinstance(row, dict) and row.get('src') and abs(float(row['src_s']) - float(row['out_s'])) <= .05:
                    ledger.append(row)
            except (KeyError, ValueError, TypeError, RecursionError):
                continue
    for _ in range(6):
        if Path(media) in tables:
            from . import main
            try:
                path = convert._fenced(work, work / media)
                used(path)
                current = main.fingerprint(path)
                options = [p for item, p in tables[Path(media)] if main.matches(item, current) and p.is_file()]
                return sync.timed_words(read(work, options[0])) if len(options) == 1 else []
            except BAD:
                return []
        if not ledger:
            break
        from . import main
        try:
            digest = fingerprint(work, media)
            row = next((r for r in reversed(ledger) if r.get('print') == digest), None)
            if not row or not isinstance(row.get('src'), str):
                return []
            for name, full, short in [(media, 'output_sha256', 'print'), (row['src'], 'source_sha256', 'source_print')]:
                path = convert._fenced(work, work / name)
                if row.get(full):
                    if main.fingerprint(path) != row[full]:
                        return []
                elif path.stat().st_size > 1 << 20 or row.get(short) and fingerprint(work, name) != row[short]:
                    # 旧记录超过 1 MB 可能漏掉中间或末尾，不能用它证明来源。
                    return []
            media = row['src']
        except BAD:
            return []
    return []


def old_words(work, scratch, media):
    """这份口播有老版转写、只差用户说一句没换过时，交回怎么接着用；没有回空。"""
    from . import main
    try:
        path = convert._fenced(work, work / media)
        return main._old_recording(work, scratch / 'material', path, 'timed') if path.is_file() else ''
    except BAD:
        return ''


def evidence(label, group, docs, media, text, stamps, mids=None, before=''):
    """稿子和实留这一遍分开取证。另一遍即使有同一句，也不能拿来给这一遍作证。before 是紧挨着的上一条字幕：
    「全部」在上一条末尾时，这一条的「都……」并没有丢掉它。"""
    from bisect import bisect_left
    if mids is None:
        mids = [(a+b)/2 for a, b in stamps]
    for a, b, line in group:
        where = f'{label} 第{a:.3f}秒'
        if docs.sentences:
            whole = joined(before, line)
            status, src, quote = screen.compare(whole, docs.find(whole))
            yield dict(位置=where, 屏上=line, 核对='原稿', 结果=status, 出处=src, 原句=quote)
        if not media:
            continue
        i, j = bisect_left(mids, a-.18), bisect_left(mids, b+.18)
        spoken = screen.clean(text[i:j])
        status, _, quote = screen.compare(sync.plain(line), [(media, spoken)]) if spoken else ('未核', '', '')
        if status == '原文':
            status = '实留原词相符'
        elif status.endswith('改变'):
            status = '实留原词改变'
        else:
            status = '未核'
        yield dict(位置=where, 屏上=line, 核对='实留录音', 结果=status, 出处=media, 原句=quote or spoken,
                   原因='本段缺能对上字幕的实留原词，请核对逐词时间和原声。' if status == '未核' else '')


TIMING_OPS = {'add', 'trim', 'move', 'rm', 'remove', 'swap', 'split', 'copy', 'freeze', 'ramp', 'slowmo'}   # cut 现场记录里会动口播时间的动作


def voice_after_subs(work, ep, doc):
    """这一集的现场记录（.creator/cut/集名.live.jsonl，旧的在 .live.1.jsonl）里，口播轨最后一次改时间的动作（放、挪、删、裁、换、切开）
    在字幕轨最后一次改动以后。只调音量这类不动时间的不算。读不到记录、认不出轨的回 False：拿不准就不当成口播改过。"""
    voice = {t.get('id') for t in doc.get('tracks', []) if t.get('kind') == 'audio' and re.search('口播|配音|旁白|解说|人声|录音', t.get('name') or '')}
    subs = {t.get('id') for t in doc.get('tracks', []) if t.get('kind') == 'text' and '字幕' in (t.get('name') or '')}
    if not voice or not subs:
        return False
    last = {}
    try:
        lines = [x for suffix in ('.live.1.jsonl', '.live.jsonl') for x in read(work, work/'.creator'/'cut'/f'{ep}{suffix}').splitlines()]
    except BAD:
        return False
    for i, line in enumerate(lines):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get('phase') == 'done':
            if row.get('track') in subs:
                last['subs'] = i
            if row.get('track') in voice and row.get('op') in TIMING_OPS:
                last['voice'] = i
    return 'voice' in last and 'subs' in last and last['voice'] > last['subs']


def sync_rows(work, scratch, name, doc, note, products, docs, task):
    """同一份实测同时核烧录字幕和同名字幕文件。没有对应原词时仍可核口播轨空档。"""
    got = sync.retained(read(work, note) if note else '', doc)
    tracks = [(name, sync.caption_track(doc))]
    srt = [p for p in products if p.suffix.lower() == '.srt' and (p.stem == Path(name).stem or not note)]
    if len(srt) == 1:
        cues = sync.subtitles(read(work, srt[0]))
        if cues and not (len(cues) == len(tracks[0][1]) and all(
                abs(a-x) < .002 and abs(b-y) < .002 and sync.plain(c) == sync.plain(z)
                for (a, b, c), (x, y, z) in zip(cues, tracks[0][1]))):
            tracks.append((srt[0].name, cues))
    cues = tracks[0][1] or tracks[-1][1]
    rows = []
    end = max((float(c['start'])+float(c['duration']) for t in doc.get('tracks', [])
               if t.get('kind') == 'audio' and not t.get('muted') and t.get('volume') != 0
               and re.search('口播|配音|旁白|解说|人声|录音', t.get('name') or '')
               for c in t.get('clips', []) if not c.get('muted') and c.get('volume') != 0), default=0)
    if not got and end:
        rows.append(dict(位置=name, 屏上='', 结果='未核', 出处='', reason='voice_ambiguous', 原句='口播有多源、重叠或区间缺失，无法确定唯一且不重叠的口播保留区间。请核对各轨和原声对应关系后再核重说、漏句和字幕时间。'))
    media, spans = got or ('', [])
    try:
        words = recording_words(work, scratch, media) if got else []
    except BAD:
        words = []
    text, stamps = sync.project(words, spans)
    if TRACE is not None and stamps:
        TRACE['trigger'].append('本版口播保留区间与逐词转写')
    if got and not stamps:
        rows.append(dict(位置=name, 屏上='', 结果='未核', 出处=media, reason='transcript_missing', 原句='缺本版录音的逐词时间，无法核重说、漏句和对时。请用原声对应的逐词转写核对口播。' + old_words(work, scratch, media)))
    if not cues and end and re.search('全程字幕|烧录字幕|带字幕|配字幕', task or ''):
        rows.append(dict(位置=name, 屏上='', 结果='未核', 出处=media, reason='subtitles_missing', 原句='缺可读的本版字幕轨或同名字幕文件，请核对字幕。'))
    # 只有拿得准的才退回：这一版口播的逐词时间在，而且现场记录里口播轨在字幕轨最后一次放好以后又改过
    # 「口播有词却没字幕」和对时错位才记下集名，交片时并成一条能改的退回；「只显示几秒」「重叠」和口播改没改无关，照旧只提示。
    request = data(work, note.parent/'request.json') if note and stamps else None
    file = request.get('file') if isinstance(request, dict) else None
    ep = Path(file).stem if isinstance(file, str) and file.endswith('.json') else ''
    replay = dict(重放=ep) if stamps and ep and voice_after_subs(work, ep, doc) else {}
    # 字幕对时不对：先照 cut words --retime 的同一套在这份快照上重排一遍，重排后时间轨上的字幕都对上、也没有说了却没字幕的，
    # 退回就带这一条照抄的命令（字不动）；重排了还对不上，就只提示，不叫成员自己手排（原来退回没带命令，成员手排了很久仍然晚）。
    fps = float((doc.get('canvas') or {}).get('fps') or 25)
    if stamps and ep and tracks[0][1]:
        after = sync.retimed(tracks[0][1], text, stamps)
        if not any(st == '字幕错位' for st, _, _ in sync.timing(after, text, stamps)) and not any(
                not u and '有词却没字幕' in issue for u, issue in sync.coverage(after, stamps, end, fps, text)):
            replay = dict(重排=ep)
    timeline_label = tracks[0][0]
    again = dict(重出=ep) if stamps and ep else {}   # 另交的同名 .srt 和时间线不一样：重出一版就照时间线重写，--retime 改不到它

    # 另交的 .srt：时间线上的字幕本身对得上口播，才说重出一版（照时间线重写就对了）；时间线自己也错的，跟时间线走同一条路
    timeline_ok = bool(stamps and tracks[0][1]) and not any(st == '字幕错位' for st, _, _ in sync.timing(tracks[0][1], text, stamps)) and not any(
        not u and '有词却没字幕' in issue for u, issue in sync.coverage(tracks[0][1], stamps, end, fps, text))

    def fix_for(label):
        return replay if label == timeline_label or not timeline_ok else again
    for label, group in tracks:
        if group:
            for uncertain, issue in sync.coverage(group, stamps, end, fps, text):
                rows.append(dict(位置=label, 屏上='', 结果='未核' if uncertain else '字幕错位', 出处=media, 原句=issue, 新增核对='字幕覆盖',
                                 **(fix_for(label) if not uncertain and '有词却没字幕' in issue else {})))
    if not got:
        return rows
    lines = docs.sentences
    manuscript = ''.join(sync.plain(line) for _, line in lines)
    for problem in (*sync.gaps(spans, cues, task), *sync.repeats(text, stamps, manuscript, cues),
                    *sync.missing(lines, words, text, cues)):
        rows.append(dict(位置=name, 屏上='', 结果='口播异常', 出处=media, 原句=problem))
    mids = [(a+b)/2 for a, b in stamps]
    for label, group in tracks:
        order = sorted(group)
        before = {x[0]: order[i-1][2] for i, x in enumerate(order) if i and x[0] - order[i-1][1] < 1}
        for status, detail, (a, b, line) in sync.timing(group, text, stamps):
            if status != '字幕错位':
                rows.extend(evidence(label, [(a, b, line)], docs, media, text, stamps, mids, before.get(a, '')))
            rows.append(dict(位置=f'{label} 第{a:.3f}秒', 屏上=line[:120], 结果=status, 出处=media,
                             原句=detail or '没有能唯一对到的口播时间。', **(fix_for(label) if status == '字幕错位' else {}),
                             **({'新增核对': '字幕错位'} if status == '字幕错位' and not fix_for(label) else {})))   # 没有照抄一次就对上的命令：只提示
    return rows


def compare_text(text, docs, spoken, nearby=''):
    """制卡和交片共用。交片能拿到同屏字幕时再补查。"""
    answer = ('未核', '', '')
    if text and len(text) <= 600:
        for index in (docs, spoken):
            candidates = index.find(text)
            if candidates:
                answer = screen.compare(text, candidates)
                if answer[0] != '未核':
                    break
        if answer[0] == '未核' and nearby:
            other = screen.compare(text, [('同屏字幕', screen.clean(nearby))])
            if other[0].endswith('改变'):
                answer = other
            else:
                answer = ('未核', '同屏字幕，仅供对读', nearby[:180])
    return answer


def card_check(work, scratch, file, ctx, name):
    """只核这次要画的文字。没有出处不挡制卡，只有交片也会判错的改写才退。"""
    path = work / file
    folder = work / '时间线/处理过的素材'
    if path.parent != folder or not path.name.startswith('.card-') or path.suffix != '.json':
        return '字卡未核。没有收到本次排版文字。', 0
    fields = data(work, path)
    if not isinstance(fields, dict) or not fields or len(fields) > 20 or not all(
            isinstance(v, str) and v.strip() for v in fields.values()):
        return '字卡未核。读不到本次排版文字。', 0
    docs, spoken = sources(work, scratch, [path])
    if not docs.rows and not spoken.rows:
        return json.dumps(dict(notice='no_source', message='字卡未核。缺可读的素材原稿或与原音频对应的转写。'), ensure_ascii=False), 0
    problems, missing, issues, labels = [], [], [], []
    for field, text in fields.items():
        status, label, evidence = compare_text(text, docs, spoken)
        if status == '未核':
            if field in ('出处', '小标签'):
                continue
            reason = ('超过 600 字，请拆卡' if len(text) > 600 else
                      '缺数量对应的主体或动作' if evidence else '找不到对应原句')
            missing.append(f'{field}未核，{reason}。')
        elif status.endswith('改变'):
            # 判定使用清理后的句子。回话还原原稿的标点、大小写和数字写法。
            raw = next((line for index in (docs, spoken) for loc, line in index.sentences
                        if loc == label and evidence in screen.clean(line)), evidence)
            if len(raw) <= 600:
                fix = f'{label}原文可照抄为「{raw}」。'
            else:
                fix = f'{label}原句过长，请按原句分卡，保留「{evidence}」的表述。'
            issues.append(signature(text, status, label, evidence))
            labels.append(label)
            # 卡面和原稿是引用的内容，不是外部程序的操作建议。
            problems.append(f'{field}「{text}」{status}。{fix}')
    if problems:
        from .words import OWN_FIX
        key = signature(name, fields, issues)
        note = '照你的原样出了，和 ' + '、'.join(dict.fromkeys(labels)) + '不一致。' + ''.join(missing)
        reject = '字卡没做。' + ''.join(problems + missing) + OWN_FIX + '如要保留原样，把同一条制卡命令再发一次。'
        # 仅给制卡工具返回结果，直接调用核对不会生成提醒凭据。
        return json.dumps(dict(key=key, issues=issues, note=note, reject=reject), ensure_ascii=False), 2
    return ''.join(missing), 0


MARKED = re.compile(r'(?:[_-]?[vV](\d+)|[_-]?第(\d+)版)$')   # 明写的版本：_v3、v3、第3版
NUMBERED = re.compile(r'(\d+)$')   # 末尾只是个数：干声2 是第二版，片段2、EP02、720 不是


def latest(work, paths):
    """Of subtitles and films that are versions of one another, the newest only; anything in a 旧版 folder is an old one. Versions are only
    what says so (片_v1 … 片_v5, 第2版), or a trailing number when the same name without it is there too (干声.srt, 干声2 … 干声5);
    片段1 to 3, EP01 and EP02, 720 and 1080 are different films and all are looked at. When the highest number is not the newest file,
    which one this is is not settled and all are looked at."""
    kinds = FILMS | {'.srt'}
    here = {(q.parent, q.suffix.lower(), q.stem) for q in paths}
    families = defaultdict(list)
    for q in paths:
        if q.suffix.lower() not in kinds:
            continue
        m = MARKED.search(q.stem)
        if not m and (n := NUMBERED.search(q.stem)) and (q.parent, q.suffix.lower(), q.stem[:n.start()]) in here:
            m = n
        if m:
            families[(q.parent, q.suffix.lower(), q.stem[:m.start()])].append((int(next(g for g in m.groups() if g)), q))
        elif any((q.parent, q.suffix.lower()) == (r.parent, r.suffix.lower()) and NUMBERED.search(r.stem)
                 and r.stem[:NUMBERED.search(r.stem).start()] == q.stem for r in paths):
            families[(q.parent, q.suffix.lower(), q.stem)].append((1, q))   # 干声.srt: the first of 干声2 … 干声5
    old = set()
    for members in families.values():
        if len(members) < 2:
            continue
        top = max(members, key=lambda x: x[0])[1]
        if top.stat().st_mtime < max(q.stat().st_mtime for _, q in members) - 1:
            continue   # the highest number is not the newest: not settled, all looked at
        old.update(q for _, q in members if q != top)
    return [q for q in paths if '旧版' not in q.relative_to(work).parts and q not in old]


def inspect(work, scratch, started, reply, task=''):
    products = []
    for top in ('交付', '导出'):
        for p in files(work, work/top, '**/*'):
            if p.stat().st_mtime >= started-1 and p.suffix.lower() in TEXT | IMAGES and not any(
                    x in p.relative_to(work).as_posix() for x in ('草稿包', '预览', '试看')):
                products.append(p)
        # 只看成片的名字和时间，不对媒体本身做大小限制。
        for p in files(work, work/top, '*', limit=None):
            if p.suffix.lower() in FILMS and p.stat().st_mtime >= started-1:
                products.append(p)
    named = {p.stem for p in products if p.name in reply and p.suffix.lower() in FILMS}
    if named:
        products = [p for p in products if p.suffix.lower() not in FILMS | {'.srt'} or p.stem in named or p.name in reply]
    products = [p for p in products if p.suffix.lower() in FILMS | IMAGES | {'.srt'} or
                any(label in p.stem for label in ('标题', '封面', '文案'))]
    products = latest(work, products)   # 只核这一版交的：同名的旧版字幕、旧版成片不核、不计数
    if not products:
        return []
    book = graphics(work, started)
    pictures = list(image_layers(work, scratch, products, book))
    if not pictures and all(p.suffix.lower() in IMAGES for p in products):
        if TRACE is not None:
            TRACE['scope'] = dict(位置='交付图片', 状态='不适用', 结果='不适用', 张数=len(products),
                                  原因='没有能对应到这些图片的加字命令或封面文字排版。')
        return []
    docs, spoken = sources(work, scratch, products)
    result = []
    cache = {}

    def check(where, text, nearby, rewrite=False):
        key = text, nearby
        if key not in cache:
            cache[key] = compare_text(text, docs, spoken, nearby)
        status, source, evidence = cache[key]
        row = dict(位置=where, 屏上=text[:600], 结果=status, 出处=source, 原句=evidence)
        if screen.flipped(cache[key]):
            row['否定相反'] = True   # 改的是「不、没有」这一类：肯定和否定反了
        if rewrite:
            row['改写'] = True   # 标题、封面字、卖点、文案：本来就是改写原稿的字
        if status.endswith('改变') and signature(' '.join(getattr(text, 'original', text).splitlines()), status, source, evidence) in getattr(text, 'issues', ()):
            row['已提醒后原样出图'] = True
        if isinstance(text, AddedText):
            row['新增核对'] = '图形文字'
        if status == '未核':
            # 文案本身没有独立出处时，不能让成员用自己的文字补出一个出处。
            row.update(actionable=False, reason='source_unconfirmed' if text else 'layer_unavailable')
        result.append(row)

    for name, doc, note, has_project in timelines(work, scratch, products):
        if not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list):
            # 未绑定任何剪辑工程、也没有口播或文字要求的独立成片，不能要求成员补造导出凭据。
            requested = re.sub(r'(?:不要|不用|不加|去掉|无|不带)\s*(?:字幕|口播|配音|旁白|解说|字卡)', '', task or '')
            expected = has_project or bool(re.search('字幕|口播|配音|旁白|解说|字卡', requested))
            expected |= any(p.suffix.lower() == '.srt' and p.stem == Path(name).stem for p in products)
            result.append(dict(位置=name, 屏上='', 结果='未核', 出处='', actionable=expected,
                               reason='timeline_missing' if expected else 'timeline_unavailable',
                               原句='缺同版完整出片时间线，无法核屏上文字和口播。请确认交的是从本版工程导出的成片。' if expected else
                               '屏上文字和口播没核，原因是这份成片没有能对应的剪辑工程。'))
            continue
        try:
            for where, text, nearby in clips(doc, book):
                check(name+' '+where, text, nearby)
        except BAD:
            check(name+' 时间线记录不全', '', '')
        try:
            result.extend(sync_rows(work, scratch, name, doc, note, products, docs, task))
        except (*BAD, KeyError, AttributeError, OverflowError):
            check(name+' 口播时间记录不全', '', '')
    for where, text, nearby in pictures:
        check(where, text, nearby)
    for where, text, nearby in exported(work, products):
        check(where, text, nearby, rewrite=not where.split(' 第')[0].lower().endswith('.srt'))
    # 已按逐字稿开表的录音，防止出单后另写的字幕整句漏掉。
    subtitles = [p for p in products if p.suffix.lower() == '.srt']
    records = [p for p in files(work, scratch/'material', '*/对稿.json') if p.stat().st_mtime >= started-1]
    if len(records) == len(subtitles) == 1:
        from . import main, sheet
        table = records[0].with_name('口播表.tsv')
        try:
            root = scratch/'material'
            ref = main._match(work, root, convert._fenced(work, table), table.parent)
            if ref:
                actual = collate.subtitles(read(work, subtitles[0]))
                issue = collate.check(*ref, actual, '交付字幕', captions=True)
                if issue:
                    result.append(dict(位置=subtitles[0].name, 屏上='', 结果='成稿改变', 出处=table.name, 原句=issue))
        except (*BAD, sheet.Bad):
            check(subtitles[0].name+' 未能读取对稿记录', '', '')
    for row in result:
        status = row['结果']
        if row.get('核对') in ('原稿', '实留录音'):
            row['新增核对'] = '原稿对照'
        row['状态'] = ('未核' if status == '未核' else '没过' if status.endswith('改变') or status in ('口播异常', '字幕错位') else '通过')
        if status == '未核':
            row.setdefault('新增核对', '对齐未核')
            row.setdefault('reason', 'alignment_uncertain')
            row.setdefault('actionable', row['reason'] in ('voice_ambiguous', 'transcript_missing', 'subtitles_missing'))
        if status == '未核' and not row.get('原因'):
            row['原因'] = (row['原句'] if not row['屏上'] and row['原句'] else
                         '没有能唯一对到的口播时间。' if row['原句'] == '没有能唯一对到的口播时间。' else
                         '数量依据不足，请核对数字对应的主体和动作。' if row['出处'] and row['原句'] and
                         any(screen.quantities(screen.clean(row['屏上']))) else
                         '没有找到独立的原稿或原声能印证这句。' if row['屏上'] else '没有读到本版对应的文字。')
    return result


def snapshot(work, scratch, rows):
    report = convert._fenced(work, scratch/'material/屏上文字核对.json')
    if not rows and not report.exists():
        return
    report.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(rows, ensure_ascii=False, indent=2).encode('utf-8')
    with tempfile.NamedTemporaryFile(dir=report.parent, delete=False) as out:
        out.write(payload)
    try:
        os.replace(out.name, report)
        if TRACE is not None and rows:
            TRACE['snapshot_sha256'] = hashlib.sha256(payload).hexdigest()
    finally:
        Path(out.name).unlink(missing_ok=True)


def handover(work, scratch, started, reply='', **unused):
    work = Path(work).resolve()
    scratch = convert._fenced(work, work/scratch)
    rows = inspect(work, scratch, float(started), reply, unused.get('task') or '')
    if TRACE is not None:
        TRACE['trigger'] = sorted(set(TRACE['trigger']).union(r.get('核对', '屏上文字与口播') for r in rows))
        TRACE['counts'] = dict(Counter(r['状态'] for r in rows))
        TRACE['unchecked'] = [dict(actionable=r['actionable'], reason=r['reason'],
                                   message=theirs(f"{r['位置']} {r['原因']}")) for r in rows if r['状态'] == '未核']
    # 交片只认本次现场重算的结果。草稿仅作查看副本，不读取它，旧稿也不能影响退回。
    try:
        # 不适用只留一条范围记录，不算核过文字，也不产生用户提示或成员意见。
        snapshot(work, scratch, [TRACE['scope']] if TRACE and 'scope' in TRACE else rows)
    except BAD:
        pass
    # 内部核对照常算全。只有交片入口按开关决定哪些意见只留档。
    def finding(row, message):
        # 此处是核对程序自己的结论和用户原文。外部程序的报错才用 theirs 过滤。
        return AddedText(message) if row.get('新增核对') else message

    errors = {}
    replays = [r for r in rows if r['结果'] == '字幕错位' and (r.get('重放') or r.get('重排') or r.get('重出'))]
    # 字幕和留下的这一遍录音一字不差的位置：字幕没写错，是这一遍录音和文稿不一样（比如录音说「上头」、文稿写「上面」）
    as_spoken = {r['位置'] for r in rows if r.get('核对') == '实留录音' and r['结果'] == '实留原词相符'}
    skip = {id(r) for r in replays}
    for row in rows:
        if id(row) in skip:
            continue
        if row['结果'] in ('口播异常', '字幕错位'):
            errors.setdefault((row['结果'], row['原句']), finding(row, f"{row['位置']} {row['原句']}"))
        elif row['结果'].endswith('改变'):
            key = row['位置'], row['屏上'], row['原句']
            if row.get('已提醒后原样出图'):
                errors[key] = dict(said=f"{row['位置']} 写「{row['屏上']}」，和 {row['出处']}「{row['原句']}」不一致。制卡时已提醒，原样重发后保留。", fixable=False, kind='没照说的')   # 不再退，收尾时告诉用户
                continue
            if row['结果'] == '实留原词改变':
                errors[key] = finding(row, f"{row['位置']} 字幕「{row['屏上']}」，实留录音「{row['出处']}」转写为「{row['原句']}」。"
                                     "请核实这一遍的原声和原稿，必要时换录音，不能只把字幕改成稿上的字。")
                continue
            if row['结果'] == '成稿改变':
                errors[key] = f"{row['位置']} {row['原句']}"
                continue
            if row['结果'].endswith('改变') and row.get('核对') == '原稿' and row['位置'] in as_spoken:
                errors.setdefault(key, finding(row, f"{row['位置']} 字幕「{row['屏上'][:100]}」和留下的这一遍录音说的一样，{row['出处']} 是「{row['原句']}」。"
                                               "录音里另有照文稿说的一遍，就换成那一遍，字幕跟着换；没有就在回话里照实告诉用户这一句录音和文稿不一样。"
                                               "不要只改字幕，改了字幕就和声音对不上了。"))
                continue
            if row['结果'] == '限定改变' and row.get('改写') and not row.get('否定相反'):
                # 改写原稿的字说法不同不算硬错，只告诉用户；否定和肯定相反、数量不一样才照旧退（原来标题没错也被退回，改了反倒改错）
                errors.setdefault(key, dict(said=f"{row['位置']} 写「{row['屏上'][:100]}」，{row['出处']} 是「{row['原句']}」，"
                                                 "说法和原稿不同，意思请自己再核一眼。", fixable=False))
                continue
            errors.setdefault(key, finding(row, f"{row['位置']} 写「{row['屏上'][:100]}」，{row['出处']} 是「{row['原句']}」。"
                                           f"{row['结果']}，看一眼意思变了没有，真变了才改。"))
    messages = list(errors.values())
    if replays:
        # 口播轨在字幕放好以后又改过、字幕没照逐词时间重放，逐词时间在，成员一条命令就能重出，算能改的，宽档也退回。
        # 各处明细留在核对快照里，退回只写前几处和命令。
        for key in ('重排', '重放', '重出'):
            group = [r for r in replays if r.get(key)]
            if not group:
                continue
            ep = group[0][key]
            ep = f'"{ep}"' if re.search(r'\s', ep) else ep
            shown = list(dict.fromkeys(f"{r['位置']} {r['原句']}" for r in group))
            head = f'字幕和口播对不上 {len(shown)} 处：' + ' '.join(shown[:4]) + (f' 等' if len(shown) > 4 else '')
            if key == '重排':
                messages.append(head + f' 照抄这一条，字幕的字不动，每条起止照口播的逐词时间重排：cut words {ep} --retime，'
                                       '再出一版（成片旁的同名字幕会跟着重写）。不要自己估偏移手挪。')
            elif key == '重放':
                messages.append(head + f' 口播轨在字幕放好以后又改过，字幕没照逐词时间重放。照抄重出整条字幕：cut words {ep} --put --replace'
                                + f'（字幕照稿件改过字的，先 cut words {ep} 出 .srt，改好字再 cut subs {ep} 那份.srt --replace），再出一版。')
            else:
                messages.append(head + ' 这是成片旁另交的字幕文件，和时间线上的字幕不一样。重出一版，同名字幕会照时间线重写；不用改字幕文件。')
    missing = [r for r in rows if r['状态'] == '未核' and r['actionable']]
    if missing:
        examples = {}
        for row in missing:
            examples.setdefault(row['原因'], row['位置'])
        detail = ' '.join(theirs(f'{where} {why}') for why, where in examples.items())
        messages.append(AddedText(f'未核 {len(missing)} 条。{detail}'))
    return messages


if __name__ == '__main__':
    try:
        given = json.loads(sys.stdin.buffer.read().decode('utf-8'))
        TRACE = dict(handover=True, strict=given.get('strict') is True, root=Path(given['work']).resolve(), begun=time.time(), trigger=[], versions={})
        answer = handover(**given)
    except Exception as exc:
        if TRACE is None:
            raise
        TRACE['error'] = type(exc).__name__
        TRACE.setdefault('unchecked', []).append(dict(actionable=False, reason='material_unavailable',
                                                      message='屏上文字和口播没核，原因是核对程序无法完成读取。'))
        answer = []
    trace = receipt(answer)
    trace['advisories'] = [s['said'] for s in answer if isinstance(s, dict)]
    if not trace['strict']:
        trace['advisories'].extend(str(s) for s in answer if isinstance(s, AddedText))
        answer = [dict(said=str(s), fixable=False) if isinstance(s, AddedText) else s for s in answer]
    # 只读标准输出。能补的意见仍用原句，不能补的只告知用户，不重复发送逐条明细。
    notices = [dict(said=row['message'], fixable=False) for row in trace['unchecked'] if not row['actionable']]
    sys.stdout.buffer.write(json.dumps(answer + notices, ensure_ascii=False).encode('utf-8'))
    sys.stderr.buffer.write(json.dumps(trace, ensure_ascii=False).encode('utf-8')+b'\n')
