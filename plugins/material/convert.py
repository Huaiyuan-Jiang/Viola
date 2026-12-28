"""把一份材料拆成「位置 + 文字」的小块。只用标准库；PDF 用可选的 pypdf。

每个转换器返回 (pieces, gaps)：pieces 是 [(位置, 文字)]，gaps 是没转成的部分，要原样告诉 AI。
原则：取到的字不丢；取不到的写进 gaps，原因说对；认不准的不硬转。
"""
import collections
import html.parser
import os
import re
import shutil
import stat
import tarfile
import zipfile
from pathlib import Path, PurePosixPath, PureWindowsPath
from xml.etree import ElementTree as ET

from .words import theirs

TEXT_EXT = {'.txt', '.md', '.markdown', '.srt', '.vtt', '.ass', '.csv', '.tsv', '.json', '.jsonl', '.xml', '.yaml', '.yml',
            '.log', '.ini', '.toml', '.py', '.js', '.lrc', '.rtf', '.tex', '.htm', '.html', '.fcpxml', '.edl', '.otio'}
# 认音视频的扩展名。声音和 assets 插件的一样；视频 assets 多 .braw .r3d（这里转不了它们的声音）。插件之间不互相引用，所以各抄一份
AUDIO_EXT = {'.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma', '.amr', '.aiff', '.aif', '.mka'}
VIDEO_EXT = {'.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v', '.flv', '.wmv', '.mts', '.m2ts', '.ts', '.3gp', '.mxf',
             '.mpg', '.mpeg', '.vob'}
IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.tif', '.tiff', '.heic', '.heif', '.avif'}
MAX_TEXT_BYTES = 80_000_000    # 纯文字文件超过这么多字节先让人拆
MAX_PART = 200 * 1024 ** 2      # Office 文件里一个部件解开后最多这么大
MAX_MEMBERS, MAX_UNPACK = 2000, 2 * 1024 ** 3   # 压缩包里最多看这么多文件、解出这么多字节
LINES_PER_PIECE = 100          # 纯文字每这么多行标一次行号

PUNCT = set('，。、；：？！“”‘’（）《》【】—…·「」『』〈〉￥　')
WESTERN = set(map(chr, range(0xC0, 0x100))) - {'\xd7', '\xf7'} | set('‘’“”–—…€«»¡¿°·\xa0')
DECLARED = re.compile(rb'''<meta[^>]*?charset\s*=\s*["']?([\w.:-]+)|<\?xml[^>]*?encoding\s*=\s*["']([\w.:-]+)''', re.I)


LINKED = ('材料的结果文件夹（或它上面、下面的某一层）是链接、目录联接，或者指到了工作目录外面，软件不往那里写，也不删那里的东西。'
          '请用户检查这个文件夹。')


WIN_RESERVED = re.compile(r'^(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\s*\.|$)', re.I)   # Windows 的设备名：带不带扩展名、扩展名前有没有空格、上标数字都是


def linked(path):
    """这个路径本身（不跟过去）是不是符号链接，或者 Windows 的重解析点（目录联接也是）。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)


def _fenced(work, target, must_under=None):
    """target 本身和从基准目录（work，target 不在 work 下面时用 must_under）到它之间已经存在的每一层，都不是链接、真实位置也都还在
    基准目录里，才交回 target；不然抛 Refuse，什么都不写不删。"""
    target = Path(target)
    base = Path(work) if target.is_relative_to(Path(work)) else Path(must_under if must_under is not None else work)
    real = base.resolve()
    if not target.is_relative_to(base) or '..' in target.relative_to(base).parts:
        raise Refuse(LINKED)
    here = base
    for part in target.relative_to(base).parts:
        here = here / part
        if not os.path.lexists(here):
            break
        if linked(here) or not here.resolve().is_relative_to(real):
            raise Refuse(LINKED)
    if must_under is not None and os.path.lexists(target) and not target.resolve().is_relative_to(Path(must_under).resolve()):
        raise Refuse(LINKED)
    return target


class Refuse(Exception):
    """转不了，文字是给 AI 和用户看的原因。"""


def kind(path, head):
    """看文件头和扩展名，认出是什么。"""
    ext = path.suffix.lower()
    if head.startswith(b'%PDF'):
        return 'pdf'
    if head.startswith(b'PK\x03\x04'):
        try:
            with zipfile.ZipFile(path) as z:
                names = set(z.namelist())
        except (zipfile.BadZipFile, OSError):
            raise Refuse('这个文件看起来是压缩包或 Office 文件，但打不开，可能不完整或已损坏。')
        if 'word/document.xml' in names:
            return 'docx'
        if 'ppt/presentation.xml' in names:
            return 'pptx'
        if 'xl/workbook.xml' in names:
            return 'xlsx'
        if 'content.xml' in names and 'mimetype' in names:
            return 'odf'
        return 'zip'
    stream = head[:1] == b'\x47' and head[188:189] == b'\x47'   # MPEG-TS 每 188 字节一个包，包头都是 0x47
    if b'\x00' not in head and (ext in TEXT_EXT or (ext == '.ts' and not stream)):
        return 'html' if ext in ('.htm', '.html') else 'text'   # 第一行是 FORMAT 的 csv、TypeScript 的 .ts 都是文字
    if head.startswith(b'\xd0\xcf\x11\xe0'):
        raise Refuse('这是旧版 Office 格式（doc、xls、ppt），这里读不了。请用户用 Office 或 WPS 另存为 docx、xlsx、pptx。')
    if head.startswith(b'\x1f\x8b') or ext in ('.tar', '.tgz') or head[257:262] == b'ustar':
        return 'tar'
    if head.startswith((b'Rar!', b"7z\xbc\xaf'\x1c")):
        raise Refuse('这是 rar 或 7z 压缩包，这里只拆得开 zip 和 tar。请用户解压后把文件放进项目，或者另存成 zip。')
    if head.startswith((b'\x89PNG', b'\xff\xd8\xff', b'GIF8', b'BM')) or head[8:12] == b'WEBP' or ext in IMAGE_EXT:
        return 'image'
    if ext in AUDIO_EXT or head.startswith((b'ID3', b'\xff\xfb', b'\xff\xf3', b'\xff\xf1', b'fLaC', b'OggS', b'FORM')) or (
            head.startswith(b'RIFF') and head[8:12] == b'WAVE') or (head[4:8] == b'ftyp' and head[8:11] == b'M4A'):
        return 'audio'
    if ext in VIDEO_EXT or head[4:8] == b'ftyp' or head.startswith((b'RIFF', b'\x1aE\xdf\xa3', b'0&\xb2u')):
        return 'video'
    if ext in ('.htm', '.html'):
        return 'html'
    if b'\x00' in head and not head.startswith((b'\xff\xfe', b'\xfe\xff')):
        raise Refuse(f'认不出这是什么文件（扩展名 {ext or "没有"}），里面也不是文字。问用户它是用什么软件做的，或者请用户导出成常见格式。')
    return 'text'


def _chinese(text):
    """像简体中文：非 ASCII 字符里至少 95% 是 GB2312 的汉字、GB2312 A1–A3 区的符号（标点、×、℃、№、①、全角字母），
    或者少量 GBK 才有的字（喆、镕）。Big5、日文被错当 GBK 读出来的多是假名、希腊字母和一串 GBK 扩展区的字，过不了：
    GBK 才有的字最多 3 个或汉字的四分之一，而且不能比 GB2312 的汉字多。EUC-KR 的韩文读出来正好全是 GB2312 B0–C8
    这几行的字；真中文的高频字（是、我、一、在、有、这、中……）在 C9 以后，所以汉字够多时要求至少一成在 C9 以后。"""
    other = good = han = high = rare = 0
    for ch, n in collections.Counter(c for c in text if c >= '\x80').items():
        other += n
        try:
            code = ch.encode('gb2312')
        except UnicodeEncodeError:
            code = b''
        if code and 0xB0 <= code[0] <= 0xF7:
            han, high = han + n, high + n * (code[0] >= 0xC9)
        elif code and code[0] <= 0xA3 or ch in PUNCT:
            good += n
        elif '一' <= ch <= '鿿' or ch == '〇':
            rare += n
    return bool(other) and good + han + rare >= other * 0.95 and rare <= max(3, han * 0.25) and rare <= han and (
        han < 8 or high >= han * 0.1)


def _western(text):
    """像西欧文字：非 ASCII 字符都在西文字符集里，而且只占字母的少数（重音字母）。俄文、阿拉伯文被错当
    Windows-1252 读出来几乎全是非 ASCII 字母，过不了。"""
    letters = [c for c in text if c.isalpha()]
    accented = sum(c >= '\x80' for c in letters)
    return all(c < '\x80' or c in WESTERN for c in text) and accented <= len(letters) * 0.3


GUESS = ('这份文字没写明编码，是按{}猜着读的。读出来不通顺就告诉用户（很短的外文有时会被误猜成几个中文字）；'
         '用户说了原来是什么编码，可以用 material 这个文件 --encoding 编码名（例如 big5、shift_jis、cp1251）按那个编码读。')


def decode(data, declared=None, chosen=None, say=GUESS):
    """(文字, 说明)。说明不是 None 时是猜的，要原样告诉 AI。
    认得准的：用户指定的、BOM、文件或网址自己声明的、UTF-8。猜的：像简体中文的 GBK、像西文的 Windows-1252。
    都不像就不解，免得把乱码当成转好的文字交出去。"""
    if chosen:
        try:
            return data.decode(chosen), None
        except UnicodeDecodeError as error:
            raise Refuse(f'按 {chosen} 读不通（第 {error.start} 个字节起不是 {chosen}），没有转。请用户再确认一下原来的编码。')
    for bom, codec in ((b'\xef\xbb\xbf', 'utf-8-sig'), (b'\xff\xfe\x00\x00', 'utf-32'), (b'\x00\x00\xfe\xff', 'utf-32'),
                       (b'\xff\xfe', 'utf-16'), (b'\xfe\xff', 'utf-16')):
        if data.startswith(bom):
            try:
                return data.decode(codec), None
            except UnicodeDecodeError:
                raise Refuse(f'这份文字开头标着是 {codec}，后面的内容却不是，可能文件坏了或者被截断了，没有转。'
                             '请用户用原来的软件打开再另存一次。')
    if b'\x00' in data[:4096] and not declared:   # 没带 BOM 的 UTF-16、或者根本不是文字：按 UTF-8 也「读得通」，读出来却是一串空字节
        raise Refuse('这份文字里夹着空字节，像是没带 BOM 的 UTF-16，或者根本不是文字，没有转。'
                     '请用户另存为 UTF-8；用户知道原来的编码的话，可以用 material 这个文件 --encoding 编码名（例如 utf-16-le）按那个编码读。')
    found = None if declared else DECLARED.search(data[:4096])
    declared = declared or (found and (found.group(1) or found.group(2)).decode('ascii', 'ignore'))
    for codec in ([declared] if declared else []) + ['utf-8']:
        try:
            return data.decode(codec), None
        except (UnicodeDecodeError, LookupError):
            continue
    for codec, name, looks in (('gb18030', ' GBK（简体中文）', _chinese), ('cp1252', ' Windows-1252（西欧文字）', _western)):
        try:
            text = data.decode(codec)
        except UnicodeDecodeError:
            continue
        if looks(text):
            return text, say.format(name)
    raise Refuse('认不准这份文字用的是什么编码（不是 UTF-8，也不像简体中文的 GBK 或西欧文字的 Windows-1252），没有转，'
                 '免得交出去的是乱码。请用户说一下原来是什么编码，用 material 这个文件 --encoding 编码名'
                 '（例如 big5、shift_jis、cp1251）按那个编码读；或者请用户另存为 UTF-8。')


def text_file(path, chosen=None):
    size = path.stat().st_size
    if size > MAX_TEXT_BYTES:
        raise Refuse(f'这份文字有 {size // 1024 // 1024} MB，太长了。请用户拆成几份。')
    text, guess = decode(path.read_bytes(), chosen=chosen)
    if path.suffix.lower() in ('.htm', '.html') or text.lstrip()[:200].lower().startswith(('<!doctype html', '<html')):
        pieces, gaps = html_text(text)
    else:
        pieces, gaps = numbered(text), []
    return pieces, gaps + ([guess] if guess else [])


def numbered(text):
    """纯文字按行号分块，位置写「第 a–b 行」。"""
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    return [(f'第 {i + 1}–{min(i + LINES_PER_PIECE, len(lines))} 行', '\n'.join(lines[i:i + LINES_PER_PIECE]))
            for i in range(0, len(lines), LINES_PER_PIECE)]


class _Html(html.parser.HTMLParser):
    SKIP = {'script', 'style', 'noscript', 'template', 'svg'}
    BLOCK = {'p', 'div', 'br', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'section', 'article', 'header', 'footer', 'pre', 'table',
             'blockquote', 'dt', 'dd', 'caption', 'figcaption', 'hr', 'summary', 'legend', 'option'}
    APART = {'button', 'label', 'input', 'select', 'textarea', 'img'}   # 行内的，前后补个空格免得和旁边的字粘在一起

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip, self.title, self.in_title, self.cells = [], 0, '', False, 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in self.SKIP
        self.in_title = tag == 'title'
        if tag in self.BLOCK:
            self.out.append('\n')
        if tag == 'tr':
            self.cells = 0
        elif tag in ('td', 'th'):
            self.out.append(' | ' if self.cells else '')
            self.cells += 1
        elif tag in self.APART:
            self.out.append(' ')
        if tag in ('h1', 'h2', 'h3'):
            self.out.append('#' * int(tag[1]) + ' ')

    def handle_endtag(self, tag):
        self.skip -= tag in self.SKIP and self.skip > 0
        self.in_title = False
        if tag in self.BLOCK:
            self.out.append('\n')
        elif tag in self.APART:
            self.out.append(' ')

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)


def html_text(text):
    parser = _Html()
    parser.feed(text)
    body = re.sub(r'[ \t\r\f\v]+', ' ', ''.join(parser.out))
    body = re.sub(r'\n\s*\n+', '\n\n', body).strip()
    gaps = [] if len(body) > 200 else ['网页里能取到的文字很少，可能要登录、要跑脚本才显示内容，或者内容主要是图片和视频。']
    return [('网页' + (f'「{parser.title.strip()}」' if parser.title.strip() else ''), body)], gaps


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _xml(z, name):
    try:
        if z.getinfo(name).file_size > MAX_PART:
            raise Refuse(f'文件里的 {name} 解开后超过 {MAX_PART // 1024 ** 2}MB，太大了，没有转。请用户拆成几份。')
        return ET.fromstring(z.read(name))
    except KeyError:
        return None
    except RuntimeError:   # 加了密的成员
        raise Refuse('文件设了密码，读不出来。请用户去掉密码。')
    except (ET.ParseError, zipfile.BadZipFile, OSError):
        raise Refuse(f'文件里的 {name} 坏了，读不出来。请用户用原来的软件打开再另存一次。')
    except (ValueError, LookupError):   # XML 里声明了 GBK 这类解析器读不了的编码
        raise Refuse(f'文件里的 {name} 声明的编码这里读不了，没有转。Office 文件里的 XML 应当是 UTF-8 或 UTF-16，请用户用原来的软件打开再另存一次。')


def _runs(node, text_tags=('t',), breaks=('tab', 'br', 'cr')):
    """一块里的文字。mc:AlternateContent 里同一段字有 Choice 和 Fallback 两份，只取 Choice；
    Excel 的注音（rPh）不拼进字里；文本框的字另起一行。"""
    out = []

    def walk(e):
        name = _local(e.tag)
        if name in ('Fallback', 'rPh'):
            return
        if name == 'txbxContent':
            out.append('\n')
        if name in text_tags and e.text:
            out.append(e.text)
        elif name in breaks:
            out.append('\t' if name == 'tab' else '\n')
        for child in e:
            walk(child)
        if name == 'p' and e is not node:   # 文本框、单元格里的几个段落之间断开，不粘在一起
            out.append('\n')
    walk(node)
    return ''.join(out)


def _open_zip(path):
    try:
        return zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as error:
        raise Refuse(f'文件打不开（{theirs(error)}）。请用户用原来的软件打开再另存一次。')


QUIET = {'sectPr', 'bookmarkStart', 'bookmarkEnd', 'proofErr', 'permStart', 'permEnd', 'commentRangeStart', 'commentRangeEnd',
         'moveFromRangeStart', 'moveFromRangeEnd', 'moveToRangeStart', 'moveToRangeEnd'}


def _blocks(parent):
    """正文里的块，钻进内容控件（w:sdt，封面、目录、表单常用）和自定义 XML（w:customXml）里面。"""
    for block in parent:
        name = _local(block.tag)
        if name == 'sdt':
            content = next((c for c in block if _local(c.tag) == 'sdtContent'), None)
            if content is not None:
                yield from _blocks(content)
        elif name == 'customXml':
            yield from _blocks(block)
        elif name not in QUIET:
            yield name, block


def _paras(node):
    """node 下面一个个段落：不钻进段落里面（里面的文本框由 _runs 取），跳过 AlternateContent 的 Fallback 那一份。"""
    for child in node:
        name = _local(child.tag)
        if name == 'p':
            yield child
        elif name != 'Fallback':
            yield from _paras(child)


def docx(path):
    z = _open_zip(path)
    root = _xml(z, 'word/document.xml')
    body = next((e for e in root if _local(e.tag) == 'body'), root)
    pieces, n, odd = [], 0, set()
    for name, block in _blocks(body):
        if name == 'tbl':
            n += 1
            rows = [' | '.join(_runs(c).strip().replace('\n', ' / ') for kind, c in _blocks(r) if kind == 'tc')
                    for kind, r in _blocks(block) if kind == 'tr']   # 整行、单个格子包在内容控件里的也钻进去
            pieces.append((f'第 {n} 段（表格）', '\n'.join(rows)))
            continue
        text = _runs(block).strip()
        if not text:
            continue
        n += 1
        if name != 'p':   # 认不出的块也不丢字，只在位置里写明
            odd.add(name)
            pieces.append((f'第 {n} 段（{name}）', text))
            continue
        style = next((s.get(next(iter(s.attrib), '')) for s in block.iter() if _local(s.tag) == 'pStyle'), '') or ''
        level = re.search(r'(?:heading|标题)\s*(\d)', style, re.I)
        pieces.append((f'第 {n} 段', ('#' * int(level.group(1)) + ' ' if level else '') + text))
    names = z.namelist()
    for label, pattern in (('页眉', r'word/header\d*\.xml'), ('页脚', r'word/footer\d*\.xml')):
        seen = []
        for part in sorted(p for p in names if re.fullmatch(pattern, p)):
            text = '\n'.join(t for t in (_runs(p).strip() for p in _paras(_xml(z, part))) if t)
            if text and text not in seen:
                seen.append(text)
        if seen:
            pieces.append((label, '\n'.join(seen)))
    for part, label in (('word/footnotes.xml', '脚注'), ('word/endnotes.xml', '尾注'), ('word/comments.xml', '批注')):
        node = _xml(z, part)
        if node is not None:
            items = [_runs(e).strip() for e in node if _runs(e).strip()]
            if items:
                pieces.append((label, '\n'.join(items)))
    gaps = _not_text(names, 'word')
    if odd:
        gaps.append(f'正文里有认不出的块（{"、".join(sorted(odd))}），字照取了，排版和含义可能不全。')
    return pieces, gaps


def _not_text(names, top):
    """Office 文件里没转成文字的东西，照实数出来：图片、SmartArt、图表、嵌入的对象。"""
    count = lambda pattern: sum(bool(re.fullmatch(pattern, n)) for n in names)
    found = [(count(rf'{top}/media/.+'), '张图片或视频'), (count(rf'{top}/diagrams/data\d*\.xml'), '个 SmartArt 图形'),
             (count(rf'{top}/charts/chart\d*\.xml'), '个图表'), (count(rf'{top}/embeddings/.+'), '个嵌入的对象（别的文件、公式、表格等）')]
    found = [f'{n} {what}' for n, what in found if n]
    return [f'里面有 {"、".join(found)}，这些里面的字和内容没转成文字。'] if found else []


def _num(name):
    found = re.search(r'(\d+)\.xml$', name)
    return int(found.group(1)) if found else 0


def _slide_order(z):
    """幻灯片的真实顺序：presentation.xml 里 sldIdLst 的顺序；读不出时按文件名里的数字。"""
    names = [n for n in z.namelist() if re.fullmatch(r'ppt/slides/slide\d+\.xml', n)]
    pres, rels = _xml(z, 'ppt/presentation.xml'), _xml(z, 'ppt/_rels/presentation.xml.rels')
    if pres is not None and rels is not None:
        target = {r.get('Id'): 'ppt/' + r.get('Target', '').lstrip('/').removeprefix('ppt/') for r in rels}
        order = [target.get(next((v for k, v in s.attrib.items() if _local(k) == 'id' and k != 'id'), None))
                 for s in pres.iter() if _local(s.tag) == 'sldId']
        order = [o for o in order if o in names]
        if order:
            return order + sorted(set(names) - set(order), key=_num)
    return sorted(names, key=_num)


def pptx(path):
    z = _open_zip(path)
    pieces = []
    for i, name in enumerate(_slide_order(z), 1):
        text = '\n'.join(t for t in (_runs(p).strip() for p in _paras(_xml(z, name))) if t)
        rels = _xml(z, f'ppt/slides/_rels/{name.rsplit("/", 1)[1]}.rels')
        notes = ''
        for rel in rels if rels is not None else ():
            if rel.get('Target', '').startswith('../notesSlides/'):
                node = _xml(z, 'ppt/notesSlides/' + rel.get('Target').rsplit('/', 1)[1])
                if node is not None:
                    notes = '\n'.join(t for t in (_runs(p).strip() for p in _paras(node)) if t and not t.isdigit())
        pieces.append((f'第 {i} 页', (text or '（这一页没有文字）') + (f'\n备注：{notes}' if notes else '')))
    return pieces, _not_text(z.namelist(), 'ppt')


def _col(ref):
    letters = re.match(r'[A-Z]+', ref or '')
    value = 0
    for ch in letters.group(0) if letters else '':
        value = value * 26 + ord(ch) - 64
    return value


def xlsx(path):
    z = _open_zip(path)
    strings = _xml(z, 'xl/sharedStrings.xml')
    shared = [_runs(si) for si in strings] if strings is not None else []
    book, rels = _xml(z, 'xl/workbook.xml'), _xml(z, 'xl/_rels/workbook.xml.rels')
    target = {r.get('Id'): r.get('Target') for r in rels} if rels is not None else {}
    pieces = []
    for sheet in (e for e in book.iter() if _local(e.tag) == 'sheet'):
        rid = next((v for k, v in sheet.attrib.items() if _local(k) == 'id'), None)
        where = target.get(rid, '')
        where = where.lstrip('/') if where.startswith('/xl/') else 'xl/' + where.lstrip('./')
        node = _xml(z, where)
        lines = []
        for row in (e for e in node.iter() if _local(e.tag) == 'row') if node is not None else ():
            cells = {}
            for c in (e for e in row if _local(e.tag) == 'c'):
                v = next((e.text for e in c if _local(e.tag) == 'v'), None)
                if c.get('t') == 's' and v is not None and v.isdigit() and int(v) < len(shared):
                    v = shared[int(v)]
                elif c.get('t') == 'inlineStr':
                    v = _runs(c)
                if v not in (None, ''):
                    cells[_col(c.get('r')) or len(cells) + 1] = v.replace('\n', ' ').replace('\t', ' ')
            if cells:
                if max(cells) > len(cells) + 256:
                    body = '\t'.join(f'第 {i} 列：{cells[i]}' for i in sorted(cells))
                else:
                    body = '\t'.join(cells.get(i, '') for i in range(1, max(cells) + 1))
                lines.append(f'{row.get("r", len(lines) + 1)}\t{body}')
        pieces.append((f'表「{sheet.get("name")}」', '行号\t各列（制表符隔开）\n' + '\n'.join(lines) if lines else '（空表）'))
    return pieces, ['公式只给了算好的值，没有公式本身；日期和时间显示成表格内部的序号（例如 45123），没换成日期。'] + _not_text(z.namelist(), 'xl')


def _odf_text(e):
    """ODF 一个元素里的字：text:line-break 是换行，text:tab 是制表符，text:s 是 c 个空格，几个段落之间断行。"""
    out = [e.text or '']
    for child in e:
        name = _local(child.tag)
        if name == 'line-break':
            out.append('\n')
        elif name == 'tab':
            out.append('\t')
        elif name == 's':
            out.append(' ' * int(next((v for k, v in child.attrib.items() if _local(k) == 'c'), 1)))
        else:
            out.append(_odf_text(child) + ('\n' if name in ('p', 'h') else ''))
        out.append(child.tail or '')
    return ''.join(out)


def odf(path):
    z = _open_zip(path)
    root = _xml(z, 'content.xml')
    pieces = []

    def walk(e):
        name = _local(e.tag)
        if name == 'table-row':   # 一行一条，不再钻进格子里重复取；重复的格子（多是空的）照重复数留位置，最多 1000 个
            cells = []
            for c in e:
                if _local(c.tag) in ('table-cell', 'covered-table-cell'):
                    times = next((v for k, v in c.attrib.items() if _local(k) == 'number-columns-repeated'), '1')
                    cells += [_odf_text(c).strip().replace('\n', ' / ').replace('\t', ' ')] * min(int(times) if times.isdigit() else 1, 1000)
            text = '\t'.join(cells).rstrip('\t')
        elif name in ('h', 'p'):
            text = _odf_text(e).strip()
        else:
            for child in e:
                walk(child)
            return
        if text.strip():
            pieces.append((f'第 {len(pieces) + 1} 段', text))
    walk(root)
    names = z.namelist()
    found = [(sum(n.startswith('Pictures/') and not n.endswith('/') for n in names), '张图片'),
             (sum(bool(re.fullmatch(r'Object \d+/content\.xml', n)) for n in names), '个图表或嵌入的对象')]
    found = [f'{n} {what}' for n, what in found if n]
    return pieces, [f'里面有 {"、".join(found)}，这些里面的字和内容没转成文字。'] if found else []


def pdf(path):
    try:
        import logging
        import pypdf
        logging.getLogger('pypdf').setLevel(logging.ERROR)   # 字体表的小毛病它会刷屏，不影响取字
    except ImportError:
        raise Refuse('这是 PDF。这台电脑上没有读 PDF 的组件，所以取不出里面的字。'
                     '请用户用 PDF 阅读器另存为文字，或者把要看的几页截图放进项目。', 'pypdf')
    try:
        reader = pypdf.PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(''):
            raise Refuse('这份 PDF 设了打开密码，取不出字。请用户去掉密码。')
        pages = reader.pages
        count = len(pages)
    except Refuse:
        raise
    except Exception as error:
        raise Refuse(f'这份 PDF 打不开（{theirs(type(error).__name__)}），可能文件不完整。请用户用 PDF 阅读器打开再另存一次。')
    pieces, empty, pictures, broken, unknown = [], [], [], [], []
    for i in range(1, count + 1):
        try:
            page = pages[i - 1]
            text = (page.extract_text() or '').strip()
        except Exception:   # 一页坏了只记这一页，别的页照给
            broken.append(i)
            continue
        (pieces.append((f'第 {i} 页', text)) if text else empty.append(i))
        has = _has_picture(page)
        if has:
            pictures.append(i)
        elif has is None:
            unknown.append(i)
    gaps = [f'第 {_ranges(empty)} 页取不出文字（可能是扫描页或整页图片），要看这些页得把它们当图片看。'] if empty else []
    if broken:
        gaps.append(f'第 {_ranges(broken)} 页读的时候出错了（这几页的内容可能坏了），没取到字。')
    shown = [p for p in pictures if p not in empty]
    if shown:
        gaps.append(f'第 {_ranges(shown)} 页上有图片，图里的字没有取。')
    if unknown:
        gaps.append(f'第 {_ranges(unknown)} 页查不了有没有图片，有的话图里的字也没取。')
    return pieces, gaps


def _has_picture(page):
    deref = lambda o: o.get_object() if hasattr(o, 'get_object') else o   # 没有这张表时拿到的是普通的 {}
    try:
        objects = deref(deref(page.get('/Resources', {})).get('/XObject', {}))
        return any(deref(o).get('/Subtype') == '/Image' for o in objects.values())
    except Exception:   # 资源表坏了：不知道有没有图，不说成没有
        return None


def _ranges(numbers):
    out, start = [], None
    for i, n in enumerate(numbers):
        start = n if start is None else start
        if i + 1 == len(numbers) or numbers[i + 1] != n + 1:
            out.append(f'{start}' if start == n else f'{start}–{n}')
            start = None
    return '、'.join(out)


def _member_name(info):
    """zip 成员名：不带 UTF-8 标记的，Python 按 cp437 读；中文 Windows 的压缩工具存的其实多是 GBK。按读文字的规则再认一次，认不准就照原样。"""
    if info.flag_bits & 0x800:
        return info.filename
    try:
        return decode(info.filename.encode('cp437'))[0]
    except (UnicodeEncodeError, Refuse):
        return info.filename


def _tar_name(name):
    """tar 成员名：tarfile 按 UTF-8 读，读不通的字节成了写不进文字的代理字符。按读文字的规则再认一次，认不准返回 None。"""
    try:
        name.encode('utf-8')
        return name
    except UnicodeEncodeError:
        try:
            return decode(name.encode('utf-8', 'surrogateescape'))[0]
        except Refuse:
            return None


def unpack(path, dest, archive):
    """安全解包：不解到 dest 外面、不跟链接、限个数和大小、边读边写不整个读进内存。
    一个成员解不出（名字在这台电脑上不能用、坏了、加了密）只记下，接着解别的。返回解出的文件列表和跳过的说明。
    dest 和它的上一层是链接就不解；每个成员写出前，从 dest 到它之间已有的每一层和它自己都不能是链接。"""
    dest = Path(dest)
    if linked(dest) or linked(dest.parent):
        raise Refuse(LINKED)
    dest.mkdir(parents=True, exist_ok=True)
    root, got, skipped, total, seen = dest.resolve(), [], [], 0, set()

    def clean(target):
        here = root
        for part in target.relative_to(root).parts:
            here = here / part
            if linked(here):
                return False
        return True
    if archive == 'zip':
        z = _open_zip(path)
        members = [(_member_name(i), i.file_size, lambda i=i: z.open(i), None) for i in z.infolist() if not i.is_dir()]
    else:
        t = None
        try:
            t = tarfile.open(path)
            listed = t.getmembers()
        except (tarfile.TarError, OSError, EOFError) as error:
            if t is not None:   # 打开了却读不完成员表，也要关掉
                t.close()
            raise Refuse(f'压缩包打不开（{theirs(error)}）。请用户检查文件是否完整。')
        members = [(_tar_name(m.name) or f'第 {n} 个成员', m.size, lambda m=m: t.extractfile(m),
                    '名字认不出是什么编码，没解' if _tar_name(m.name) is None else None if m.isfile() else '是链接或特殊文件，没跟')
                   for n, m in enumerate(listed, 1) if not m.isdir()]
    with (z if archive == 'zip' else t):   # 用完关掉压缩包
        for name, size, opener, why in members:
            rel, win = PurePosixPath(name.replace('\\', '/')), PureWindowsPath(name)
            # 按 Windows 的规矩也先查一遍再拼路径：带盘符（盘符加冒号，后面跟不跟斜杠都算）、绝对路径、段里带冒号（流名）的都跳过，不让拼路径时出错中止整包
            outside = rel.is_absolute() or '..' in rel.parts or bool(win.drive) or win.is_absolute() or any(':' in p for p in rel.parts)
            target = None if outside else root.joinpath(*[p for p in rel.parts if p not in ('', '/')])
            # Windows 的设备名（CON、NUL、COM1……）和以点或空格结尾的段：写出去的名字和看到的不一样，甚至写到设备上，跳过
            reserved = not outside and any(WIN_RESERVED.match(p) or p.endswith(('.', ' ')) for p in rel.parts if p not in ('', '/', '.'))
            if why:
                skipped.append(f'{name}（{why}）')
            elif outside:
                skipped.append(f'{name}（路径指到包外面，没解）')
            elif reserved:
                skipped.append(f'{name}（名字是 Windows 的设备名或以点、空格结尾，在 Windows 上不能这样用，没解）')
            elif not clean(target):
                raise Refuse(LINKED)
            elif not target.resolve().is_relative_to(root):
                skipped.append(f'{name}（路径指到包外面，没解）')
            elif os.path.normcase(str(target)) in seen:   # 只差大小写的两个名字在 Windows 上是同一个文件
                skipped.append(f'{name}（和前面一个成员同名，没解）')
            elif len(got) >= MAX_MEMBERS or total + size > MAX_UNPACK:
                skipped.append(f'{name} 及后面的（包太大，没解）')
                break
            else:
                try:
                    created = False
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not clean(target):   # 查过之后才建的那几层，再查一遍
                        raise Refuse(LINKED)
                    with opener() as source, open(target, 'xb') as sink:
                        created = True
                        shutil.copyfileobj(source, sink, 1024 ** 2)
                except RuntimeError:
                    skipped.append(f'{name}（设了密码，没解）')
                    if created:
                        target.unlink(missing_ok=True)
                    continue
                except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError) as error:
                    skipped.append(f'{name}（解不出：{theirs(type(error).__name__)}，可能是文件名在这台电脑上不能用或成员坏了）')
                    if created:
                        target.unlink(missing_ok=True)
                    continue
                got.append(target)
                seen.add(os.path.normcase(str(target)))
                total += size
    return got, skipped


DOCS = dict(docx=docx, pptx=pptx, xlsx=xlsx, odf=odf, pdf=pdf, text=text_file, html=text_file)


def head_of(path):
    with open(path, 'rb') as f:
        return f.read(512)


def readable(data, declared=None, chosen=None):
    """给网页链接用：把下载到的字节当网页或文字转。declared 是网址回来时声明的编码，chosen 是用户指定的。"""
    text, guess = decode(data, declared, chosen)
    pieces, gaps = html_text(text) if '<html' in text[:2000].lower() or '<body' in text[:5000].lower() else (numbered(text), [])
    return pieces, gaps + ([guess] if guess else [])
