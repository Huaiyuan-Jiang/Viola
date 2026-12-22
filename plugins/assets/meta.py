"""从文件自己身上读来源信息：图片尺寸、PNG 文字块（ComfyUI、Automatic1111 等写的提示词和参数）、XMP、C2PA 标记、旁车文件。
只读，只用标准库；媒体时长和分辨率用用户电脑上已有的 ffprobe，没有就不记。
"""
import hashlib
import html
import json
import os
import re
import shutil
import stat
import struct
import subprocess
import urllib.parse
import zlib
from pathlib import Path

NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
# 按扩展名认类型，是写死了的假定（README 里列着）。认不出的算「其他」，照样建索引、按名字和备注搜得到。
# 声音这份和 material 插件的一样；视频这份比 material 多相机原始格式 .braw .r3d（material 转不了它们的声音）。插件之间不互相引用，所以各抄一份。
VIDEO = {'.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v', '.flv', '.wmv', '.mts', '.m2ts', '.ts', '.3gp', '.mxf',
         '.mpg', '.mpeg', '.vob', '.braw', '.r3d'}
AUDIO = {'.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma', '.amr', '.aiff', '.aif', '.mka'}
IMAGE = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.tif', '.tiff', '.heic', '.heif', '.avif', '.svg', '.psd', '.exr',
         '.dpx', '.dng', '.cr2', '.cr3', '.nef', '.arw', '.raf', '.orf', '.rw2'}
CAP = 50_000        # 一项文字（提示词、旁车）最多存这么多字；存不下的写明后面还有多少、全文在哪
WHOLE = 64 * 1024 ** 2   # 这么大以内的文件按全文算指纹；再大只比大小和头尾，「一样」只能说疑似
# material 插件能转成文字的文档，assets 都要算内容指纹，find 才对得上它转出的文字。插件之间不互相引用，所以照抄一份；
# material 认作文字的代码和配置（.py .js .json .yaml .ini .log 等）不放进来：它们多是旁车和配置，放进来会挤满 dupes
DOC = {'.txt', '.md', '.markdown', '.srt', '.vtt', '.ass', '.lrc', '.csv', '.tsv', '.rtf', '.tex', '.htm', '.html',
       '.docx', '.pptx', '.xlsx', '.odt', '.ods', '.odp', '.pdf'}
SIDECAR = ('.json', '.txt', '.xmp', '.yaml', '.yml')
PROMPT_KEYS = ('parameters', 'prompt', 'Description', 'Comment', 'description', 'negative_prompt', 'workflow', 'Software', 'Title')


def kind(path):
    ext = path.suffix.lower()
    return 'video' if ext in VIDEO else 'audio' if ext in AUDIO else 'image' if ext in IMAGE else 'doc' if ext in DOC else 'other'


def fingerprint(path, size):
    """内容指纹（和 material 插件同一种算法）：64MB 以内全文，再大取大小加头尾各 4MB。"""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        if size <= WHOLE:
            for block in iter(lambda: f.read(1024 ** 2), b''):
                h.update(block)
        else:
            h.update(str(size).encode())
            h.update(f.read(4 * 1024 ** 2))
            f.seek(-min(size, 4 * 1024 ** 2), 2)
            h.update(f.read())
    return h.hexdigest()


def png_text(data):
    """PNG 的 tEXt、zTXt、iTXt 文字块，以及有没有 C2PA 的 caBX 块。"""
    out, pos, c2pa = {}, 8, False
    while pos + 8 <= len(data):
        length, kind_ = struct.unpack('>I4s', data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        try:
            if kind_ == b'tEXt' and b'\x00' in body:
                key, value = body.split(b'\x00', 1)
                out[key.decode('latin-1')] = value.decode('utf-8', 'replace')
            elif kind_ == b'zTXt' and b'\x00' in body:
                key, value = body.split(b'\x00', 1)
                out[key.decode('latin-1')] = _inflate(value[1:])
            elif kind_ == b'iTXt' and b'\x00' in body:
                key, rest = body.split(b'\x00', 1)
                compressed, rest = rest[0], rest[2:]
                _, rest = rest.split(b'\x00', 1)
                _, value = rest.split(b'\x00', 1)
                out[key.decode('latin-1')] = _inflate(value) if compressed else value.decode('utf-8', 'replace')
            elif kind_ == b'caBX':
                c2pa = True
        except (ValueError, zlib.error, IndexError):
            pass
        if kind_ == b'IEND':
            break
        pos += 12 + length
    return out, c2pa


def _inflate(data, limit=8 * 1024 ** 2):
    """解压 PNG 文字块，最多解出 limit 字节（防压缩炸弹）。没解完的写明，不当成全文。"""
    z = zlib.decompressobj()
    text = z.decompress(data, limit).decode('utf-8', 'replace')
    if z.unconsumed_tail:
        why = f'这个文字块解开超过 {limit // 1024 ** 2}MB，没解完'
    elif not z.eof:
        why = '这个文字块的压缩数据不完整，没解完'
    else:
        return text
    keep = CAP - 100   # 连同这句说明不超过 CAP，后面 capped 不会再截一次把说明截掉
    return text[:keep] + f'…（{why}，索引里存了前 {min(len(text), keep)} 字）'



def capped(text, where):
    """一项文字存进索引：太长时只存前 CAP 字，并写明后面还有多少、全文在哪。"""
    return text if len(text) <= CAP else text[:CAP] + f'…（后面还有 {len(text) - CAP} 字没存进索引，全文在{where}里）'


def size_of_image(head):
    """(宽, 高) 或 None。只看文件头。"""
    if head.startswith(b'\x89PNG') and head[12:16] == b'IHDR':   # 第一块不是 IHDR 的 PNG 是坏的，不拿别的字节当尺寸
        return struct.unpack('>II', head[16:24])
    if head[:6] in (b'GIF87a', b'GIF89a'):   # 截断的读不出来会抛错，Store.entry 照样收进索引并写明文件头不完整
        return struct.unpack('<HH', head[6:10])
    if head.startswith(b'\xff\xd8'):
        pos = 2
        while pos + 9 < len(head):
            if head[pos] != 0xFF:
                break
            marker, length = head[pos + 1], struct.unpack('>H', head[pos + 2:pos + 4])[0]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack('>HH', head[pos + 5:pos + 9])
                return w, h
            pos += 2 + length
    if head[8:12] == b'WEBP' and head[12:16] == b'VP8X':
        if len(head) < 30:   # 截断的：不拿空字节当尺寸（会报成 1x1），Store.entry 照样收进索引并写明文件头不完整
            raise ValueError('WebP 文件头不完整')
        return 1 + int.from_bytes(head[24:27], 'little'), 1 + int.from_bytes(head[27:30], 'little')
    return None


def xmp(blob):
    """XMP 包里常见的几项：描述、标题、生成工具、关键词。"""
    found = re.search(rb'<x:xmpmeta.*?</x:xmpmeta>', blob, re.S)
    if not found:
        return {}
    text = found.group(0).decode('utf-8', 'replace')
    out = {}
    for key, tag in (('描述', 'dc:description'), ('标题', 'dc:title'), ('关键词', 'dc:subject'), ('生成工具', 'xmp:CreatorTool'),
                     ('来源', 'photoshop:Source'), ('版权', 'dc:rights'), ('来源类型', 'Iptc4xmpExt:DigitalSourceType')):
        attr = re.search(rf'{tag}="([^"]*)"', text)
        inner = re.search(rf'<{tag}>(.*?)</{tag}>', text, re.S)
        value = attr.group(1) if attr else re.sub(r'<[^>]+>', ' ', inner.group(1)) if inner else ''
        value = ' '.join(value.split())
        if value:
            out[key] = value
    return out


def read_meta(path, size):
    """{尺寸, 文字块, XMP, C2PA, 生成迹象}。只读头尾各 512KB。"""
    with open(path, 'rb') as f:
        head = f.read(512 * 1024)
        tail = b''
        if size > 1024 * 1024:
            f.seek(-512 * 1024, 2)
            tail = f.read()
    out = {}
    dims = size_of_image(head)
    if dims:
        out['尺寸'] = f'{dims[0]}x{dims[1]}'
    if head.startswith(b'\x89PNG'):
        data = head if size <= len(head) else path.read_bytes() if size < 64 * 1024 ** 2 else head
        texts, c2pa = png_text(data)
        out.update({f'文字块.{k}': capped(v, f'图片的 {k} 文字块') for k, v in texts.items() if k in PROMPT_KEYS or len(v) < 2000})
        out['C2PA'] = c2pa or None
    blob = head + tail
    out.update({f'XMP.{k}': v for k, v in xmp(blob).items()})
    if b'c2pa' in blob and b'jumb' in blob:
        out['C2PA'] = True
    if not out.get('C2PA'):
        out.pop('C2PA', None)
    return out


def linked(path):
    """符号链接或目录联接（任何重解析点），按不跟着它走的 lstat 认：Python 3.11 没有 Path.is_junction 也认得出。"""
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)   # 0x400：FILE_ATTRIBUTE_REPARSE_POINT


def _real(place):
    """place 现在的真实位置，和 place 本身一样（路上没有被换成链接或联接）才算，否则 None。"""
    try:
        real = Path(place).resolve()
    except (OSError, ValueError):
        return None
    return real if os.path.normcase(str(real)) == os.path.normcase(str(Path(place))) else None


def fixed_roots(work, roots):
    """项目文件夹加用户登记的位置，开始时就按真实位置定下来。登记时记的是真实位置，现在解析出来对不上（被换成了指到别处的链接或联接）的不算。"""
    return [Path(work).resolve()] + [r for r in map(_real, roots) if r is not None]


def within(path, allowed):
    """按真实位置（链接、.. 都解开）落在 allowed 里的某个文件夹里吗；allowed 是 None 时不限。allowed 传的是真实位置（fixed_roots）：
    哪一个后来被换成了链接或联接、解析出来和传进来的对不上，它就不算，不跟着去别处。"""
    if allowed is None:
        return True
    try:
        real = Path(path).resolve()
        return any(real == a or real.is_relative_to(a) for a in map(_real, allowed) if a is not None)
    except (OSError, ValueError):
        return False


def _candidates(path, allowed=None):
    """同名旁车文件的候选；allowed：每一个都要按真实位置落在这些文件夹里，指到外面去的链接不读。"""
    return [c for c in [path.with_name(path.name + ext) for ext in SIDECAR] + [path.with_suffix(ext) for ext in SIDECAR] if c != path and within(c, allowed)]


def sidecar_stamp(path, allowed=None):
    """旁车文件的名字、大小、修改时间：素材没变而旁车新加或改了，扫描时要认出来重读。"""
    out = []
    for c in _candidates(path, allowed):
        try:
            st = c.stat()
            out.append([c.name, st.st_size, st.st_mtime_ns])
        except OSError:
            continue
    return out


def _side_text(data):
    """旁车文件的文字：带 BOM 的 UTF-8、UTF-16（Windows PowerShell 5.1 的 > 写出的就是这种），或者 UTF-8。别的不猜。"""
    for bom, codec in ((b'\xef\xbb\xbf', 'utf-8-sig'), (b'\xff\xfe', 'utf-16'), (b'\xfe\xff', 'utf-16')):
        if data.startswith(bom):
            return data.decode(codec, 'replace')
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None


def sidecars(path, allowed=None, parsed=False):
    """同名旁车文件：图.png.json、图.json、图.txt、图.xmp 之类，取其中的文字（太长的写明后面还有多少）。
    parsed：2MB 以内的 JSON 旁车整份解析好原样交回（先取来历字段，展示时再另外截短），不先截成文字再解析。"""
    out = {}
    for candidate in _candidates(path, allowed):
        if not candidate.is_file() or candidate.stat().st_size > 2 * 1024 ** 2:
            continue
        text = _side_text(candidate.read_bytes())
        if text is None:
            out[candidate.name] = '（这个旁车文件不是 UTF-8 或 UTF-16，认不准编码，没读）'
            continue
        if candidate.suffix == '.json':
            try:
                value = json.loads(text)
                if parsed and isinstance(value, (dict, list)):
                    out[candidate.name] = value
                    continue
                text = json.dumps(value, ensure_ascii=False)
            except ValueError:
                pass
        elif candidate.suffix == '.xmp':
            text = json.dumps(xmp(text.encode('utf-8')), ensure_ascii=False)
        out[candidate.name] = capped(text, f'旁车文件 {candidate.name} ')
    return out


def probe(path):
    """ffprobe 给的时长、分辨率、帧率、有没有声音；电脑上没有或读不了返回 {}。"""
    exe = shutil.which('ffprobe')
    if not exe:
        return {}
    try:
        done = subprocess.run([exe, '-v', 'error', '-print_format', 'json', '-show_format', '-show_streams', str(path)],
                              capture_output=True, timeout=15, creationflags=NOWIN)
        info = json.loads(done.stdout or b'{}')
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}
    out = {}
    if info.get('format', {}).get('duration'):
        out['时长秒'] = round(float(info['format']['duration']), 2)
    for s in info.get('streams', []):
        if s.get('codec_type') == 'video' and s.get('width') and '尺寸' not in out:
            out['尺寸'] = f'{s["width"]}x{s["height"]}'
            if s.get('avg_frame_rate', '0/0') != '0/0':
                n, d = s['avg_frame_rate'].split('/')
                out['帧率'] = round(int(n) / int(d), 3) if int(d) else None
        if s.get('codec_type') == 'audio':
            out['有声音'] = True
    tags = info.get('format', {}).get('tags', {})
    for key in ('comment', 'description', 'title', 'encoder'):
        if tags.get(key):
            out[f'标签.{key}'] = capped(str(tags[key]), f'这个文件的 {key} 标签')
    return out


def generated_hint(meta, side):
    """看得出是 AI 生成的迹象（只按文件里写着的东西判断，没写不等于不是）。"""
    text = json.dumps(meta, ensure_ascii=False) + json.dumps(side, ensure_ascii=False)
    words = ('提示词', '文字块.parameters', '文字块.prompt', '文字块.workflow', 'trainedAlgorithmicMedia', 'C2PA', 'prompt', 'Midjourney', 'DALL', 'Stable Diffusion', 'ComfyUI')
    return any(w in text for w in words)


BEFORE = set('\\/"\'>=:,;|(\t\n\r ')


def mentioned(name, text):
    """工程文字里有没有提到这个文件名。text 要先 casefold（不分大小写）。前面得是开头、路径分隔符、引号、等号、尖括号、
    逗号、分号、空白；后面不能接着还是文件名的字。这样 1.mp4 不会被 11.mp4、1.mp4.bak 的引用算成用过。
    用字符串查找而不是正则：大工程上几千个名字也要在时限内查完。"""
    name = name.casefold()
    i = text.find(name)
    while i >= 0:
        j = i + len(name)
        if (i == 0 or text[i - 1] in BEFORE) and (j == len(text) or not (text[j].isalnum() or text[j] in '_.-')):
            return True
        i = text.find(name, i + 1)
    return False


def read_project(path, size_cap=60 * 1024 ** 2):
    """剪辑工程文件的文字（外层 gzip、zip 自动拆）。读不了返回 None 和原因。"""
    import gzip
    import zipfile
    if path.stat().st_size > size_cap:
        return None, '太大，没读'
    raw = path.read_bytes()
    try:
        if raw.startswith(b'\x1f\x8b'):
            with gzip.GzipFile(path) as g:
                raw = g.read(size_cap + 1)   # 解开后最多读这么多，防压缩炸弹
        elif raw.startswith(b'PK\x03\x04'):
            with zipfile.ZipFile(path) as z:
                inner = [i for i in z.infolist() if i.filename.lower().endswith(('.xml', '.json', '.fcpxml', '.txt', '.otio'))]
                if not inner:
                    return None, '压缩包里没有认得出的工程文字'
                if sum(i.file_size for i in inner) > size_cap:
                    return None, '解开后太大，没读'
                raw = b'\n'.join(z.read(i) for i in inner)
    except (OSError, zipfile.BadZipFile, EOFError, RuntimeError):
        return None, '外层压缩坏了或加了密'
    if len(raw) > size_cap:
        return None, '解开后太大，没读'
    codec = 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8'
    try:
        text = raw.decode(codec)
    except UnicodeDecodeError:
        return None, '不是文字（二进制或加了密），认不出里面用了哪些素材'
    sample = text[:20000]
    if sum(ch < ' ' and ch not in '\t\r\n' for ch in sample) > len(sample) // 100:   # 控制字符多就是二进制
        return None, '不是文字（二进制或加了密），认不出里面用了哪些素材'
    if path.suffix.lower() == '.json' and path.parent.name == '时间线':
        text = in_use(text)
    if not any(c in text for c in '%&\\'):   # 没有转义写法就不另做一份，大工程省内存
        return text, None
    plain = urllib.parse.unquote(html.unescape(text))   # FCPXML、XML 常把路径写成 file:///…%E7%B4%A0… 或 &amp;
    if '\\u' in plain:   # JSON 工程常把中文文件名写成 \u7d20\u6750
        plain = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), plain)
    return (text if plain == text else text + '\n' + plain), None


PROJECT_EXT = {'.fcpxml', '.xml', '.edl', '.otio', '.kdenlive', '.mlt', '.osp', '.prproj', '.drp', '.aaf', '.aep', '.veg',
               '.drt', '.json', '.ale', '.csv', '.mogrt', '.blend', '.shotcut', '.olive', '.vpj', '.draft'}
PROJECT_HINT = re.compile(r'draft_content|draft_info|timeline|project|sequence|工程|草稿', re.I)


def in_use(text):
    """本软件的时间线只算轨道、画布、标记里现在还用着的：顶层 media 是读过的素材信息（删了片段也还留着），changes 是改动记录，
    about 和 saved_presets 是说明和样板，都不算用到。不是这种格式就原样回。"""
    try:
        doc = json.loads(text.lstrip(chr(0xfeff)))
    except ValueError:
        return text
    if not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list):
        return text
    return json.dumps({k: v for k, v in doc.items() if k not in ('media', 'changes', 'about', 'saved_presets')}, ensure_ascii=False)


def is_project(path):
    """像不像剪辑工程文件：按扩展名，json 和 xml 还要名字像工程。不按某一家软件写死。"""
    ext = path.suffix.lower()
    if ext == '.json' and path.parent.name == '时间线':   # 本软件自己的剪辑：时间线/集名.json，集名随用户起，不一定像工程名
        return True
    if ext in ('.json', '.xml', '.csv'):
        return bool(PROJECT_HINT.search(path.stem))
    return ext in PROJECT_EXT


def short(text, around, width=60):
    i = text.lower().find(around.lower())
    if i < 0:
        return ''
    return ' '.join(text[max(0, i - width // 2): i + len(around) + width // 2].split())

