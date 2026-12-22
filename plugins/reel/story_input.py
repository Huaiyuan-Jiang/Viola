"""Read local source cues, scripts, role cards and Word notes without opening external resources."""

import hashlib
import math
import re
import zipfile
from xml.etree import ElementTree as ET

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
IMAGE = '{http://schemas.openxmlformats.org/drawingml/2006/main}blip'
EMBED = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed'
TIMES = re.compile(r'(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})')


def digest(*parts):
    h = hashlib.sha256()
    for s in parts:
        part = str(s).encode('utf-8')
        h.update(len(part).to_bytes(8, 'big'))
        h.update(part)
    return h.hexdigest()


def cues(data):
    def clock(h, m, s, ms):
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, '0')) / 1000

    rows = []
    for block in re.split(r'\n\s*\n', data.replace('\r', '').strip()):
        m = TIMES.search(block)
        if not m:
            continue
        a, b = clock(*m.groups()[:4]), clock(*m.groups()[4:])
        text = ' '.join(re.sub(r'<[^>]{1,120}>', '', block[m.end() :]).split())
        if 0 <= a < b and math.isfinite(b) and text:
            rows.append((a, b, text))
    return sorted(rows)


def text_file(path):
    if path.stat().st_size > 8 << 20:
        raise ValueError('文本太大，请按集拆开。')
    return path.read_text(encoding='utf-8-sig')


def xml(z, name):
    if z.getinfo(name).file_size > 12 << 20:
        raise ValueError('文档的正文或批注太大，请拆成几份。')
    data = z.read(name)
    if b'<!DOCTYPE' in data.upper() or b'\x00' in data:
        raise ValueError('只支持普通 Word 文档。')
    return ET.fromstring(data)


def script(path):
    """Each row has a stable paragraph id. Picture references stay in the archive."""
    if path is None:
        return []
    if path.suffix.lower() in {'.txt', '.md'}:
        return [
            dict(id=i, text=t.strip(), pictures=[], notes=[])
            for i, t in enumerate(text_file(path).splitlines(), 1)
            if t.strip()
        ]
    if path.suffix.lower() != '.docx' or path.stat().st_size > 256 << 20:
        raise ValueError('文稿请用不超过 256 MB 的 docx，或 UTF-8 文本。')
    with zipfile.ZipFile(path) as z:
        files = set(z.namelist())

        def links(name):
            name = 'word/_rels/' + name + '.xml.rels'
            if name not in files:
                return {}
            return {
                r.get('Id'): 'word/' + r.get('Target')
                for r in xml(z, name)
                if r.get('TargetMode') != 'External'
                and re.fullmatch(r'media/[^\\/:]+[.](?:png|jpe?g|webp)', r.get('Target', ''), re.I)
            }

        def pictures(node, refs):
            return [refs[e.get(EMBED)] for e in node.iter(IMAGE) if e.get(EMBED) in refs]

        def words(node):
            return ''.join(t.text or '' for t in node.iter(W + 't')).strip()

        notes = {}
        if 'word/comments.xml' in files:
            refs = links('comments')
            for n in xml(z, 'word/comments.xml').iter(W + 'comment'):
                notes[n.get(W + 'id')] = dict(text=words(n), pictures=pictures(n, refs))
        refs = links('document')
        rows = []
        used = set()
        for i, p in enumerate(xml(z, 'word/document.xml').iter(W + 'p'), 1):
            ids = [
                n.get(W + 'id')
                for n in p.iter()
                if n.tag in (W + 'commentRangeStart', W + 'commentReference')
            ]
            attached = [notes[k] for k in dict.fromkeys(ids) if k in notes and k not in used]
            used.update(ids)
            line, images = words(p), pictures(p, refs)
            if not line and rows:
                rows[-1]['pictures'].extend(images)
                rows[-1]['notes'].extend(attached)
            elif line or images or attached:
                rows.append(dict(id=i, text=line, pictures=images, notes=attached))
    return rows


def picture(path, name):
    with zipfile.ZipFile(path) as z:
        if not name.startswith('word/media/') or z.getinfo(name).file_size > 16 << 20:
            raise ValueError('角色卡图片太大或不在文稿里。')
        return z.read(name)
