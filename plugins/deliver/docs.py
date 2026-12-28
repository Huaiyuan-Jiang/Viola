"""文稿：Markdown 或纯文本出成 docx 和 txt（txt 用 Windows 换行）。版式由样式文件定。"""
import copy
import json
import math
import re
import unicodedata
from pathlib import Path

from . import refs
from .new_files import save_new
from .common import Bad, inside, missing_lib, out_path

try:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Cm, Pt
except ImportError:
    docx = None

DEFAULT_STYLE = {
    '说明': '文稿样式。字号单位是磅，行距是倍数，首行缩进是几个字，页边距单位是厘米。改完放在项目根目录，deliver doc 会自动读；也可以用 --style 指定。',
    'font_zh': '微软雅黑',
    'font_en': 'Arial',
    'size': 12,
    'line_spacing': 1.5,
    'space_after': 6,
    'first_line_indent': 0,
    'margin_cm': {'top': 2.54, 'bottom': 2.54, 'left': 3.17, 'right': 3.17},
    'h1': {'size': 22, 'bold': True, 'align': 'center', 'space_before': 0, 'space_after': 14},
    'h2': {'size': 16, 'bold': True, 'align': 'left', 'space_before': 12, 'space_after': 8},
    'h3': {'size': 13, 'bold': True, 'align': 'left', 'space_before': 8, 'space_after': 6},
}
STYLE_NAMES = ('文稿样式.json', '时间线/文稿样式.json', '素材/文稿样式.json')
ALIGN = {'left': 0, 'center': 1, 'right': 2}
HEAD = re.compile(r'^(#{1,3})\s+(.*)$')
LIST = re.compile(r'^\s*(?:[-*+]|\d+[.、)])\s+')
BOLD = re.compile(r'\*\*(.+?)\*\*')


def load_style(work, given):
    """返回 (样式, 说明)。顺序：--style 指定的文件，项目里的 文稿样式.json，内置。缺的项用内置补。"""
    path = None
    if given:
        _, path = inside(work, given, what='样式文件', example='文稿样式.json')
    else:
        for name in STYLE_NAMES:
            try:
                path = inside(work, name, what='样式文件')[1]
                break
            except Bad:
                continue
    style = copy.deepcopy(DEFAULT_STYLE)
    if path is None:
        return style, '用内置样式（微软雅黑 12 磅、1.5 倍行距）'
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError) as e:   # 几千层套着的也算读不出来
        raise Bad(f'样式文件 {path.name} 读不出来或不是 JSON：{e}。可以用 deliver style init 重新生成一份再改。')
    if not isinstance(data, dict):
        raise Bad(f'样式文件 {path.name} 最外层要是一个对象。')
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(style.get(k), dict):
            style[k].update(v)
        else:
            style[k] = v
    check_style(style, path.name)
    return style, f'用样式文件 {path.name}'


def check_style(style, name='样式'):
    for k in ('size', 'line_spacing', 'space_after', 'first_line_indent'):
        v = style.get(k)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v < 0:   # NaN、无穷也不收
            raise Bad(f'{name} 里的 {k} 要写不小于 0 的数字，现在是 {v!r}。')
    m = style.get('margin_cm')
    if not isinstance(m, dict) or any(not isinstance(m.get(s), (int, float)) or isinstance(m.get(s), bool) or not math.isfinite(m[s]) or not 0 <= m[s] <= 10
                                       for s in ('top', 'bottom', 'left', 'right')):
        raise Bad(f'{name} 里的 margin_cm 要写成 {{"top": 2.54, "bottom": 2.54, "left": 3.17, "right": 3.17}}（厘米，0 到 10）。')
    if not 4 <= style['size'] <= 72:
        raise Bad(f'{name} 里的 size 要在 4 到 72 磅之间，现在是 {style["size"]}。')
    if not 0.5 <= style['line_spacing'] <= 5:
        raise Bad(f'{name} 里的 line_spacing 要在 0.5 到 5 倍之间，现在是 {style["line_spacing"]}。')
    for k in ('font_zh', 'font_en'):
        if not isinstance(style.get(k), str) or not style[k].strip():
            raise Bad(f'{name} 里的 {k} 要写字体名，比如 微软雅黑。')
    for h in ('h1', 'h2', 'h3'):
        d = style.get(h)
        if not isinstance(d, dict) or not isinstance(d.get('size'), (int, float)) or isinstance(d.get('size'), bool) or not math.isfinite(d['size']) \
                or not 4 <= d['size'] <= 96 or d.get('align', 'left') not in ALIGN:
            raise Bad(f'{name} 里的 {h} 要写成 {{"size": 磅数, "bold": true, "align": "left|center|right"}}。')


def parse(text, keep_blanks=False):
    """返回 [(种类, 内容)]：种类是 h1 h2 h3 p table。空行丢掉（keep_blanks 时每个空行留成一个空段，客户要的空行原样带进 docx 和 txt），
    每个非空行一段（口播文案一行一句）；连着的 | 行是表格，内容是行列表。"""
    out = []
    text = re.sub(r'[\x0b\x0c]', '\n', text)   # Word 的软换行、分页符当换行；别的控制字符 docx 存不了，去掉
    text = re.sub(r'[\x00-\x08\x0e-\x1f\x7f]', '', text)
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    while keep_blanks and lines and not lines[-1].strip():   # 文件末尾的换行不算空行
        lines.pop()
    in_table = False
    for line in lines:
        s = line.rstrip()
        in_table = in_table and s.lstrip().startswith('|')
        if keep_blanks and not s.strip():
            out.append(('p', ''))
            continue
        if not s.strip() or re.fullmatch(r'\s*(?:-{3,}|\*{3,}|_{3,})\s*', s):
            continue
        if s.lstrip().startswith('|'):
            cells = [c.strip() for c in s.strip().strip('|').split('|')]
            if all(re.fullmatch(r':?-{2,}:?', c) for c in cells if c):
                continue
            if in_table:
                out[-1][1].append(cells)
            else:
                out.append(('table', [cells]))
            in_table = True
            continue
        m = HEAD.match(s)
        if m:
            out.append((f'h{len(m.group(1))}', m.group(2).strip()))
        else:
            out.append(('p', LIST.sub('· ', s.strip(), count=1) if LIST.match(s) else s.strip()))
    return out


def plain(blocks):
    return [BOLD.sub(r'\1', t) if k != 'table' else '\n'.join('\t'.join(BOLD.sub(r'\1', c) for c in row) for row in t) for k, t in blocks]


def write_txt(path, blocks, bom=False):
    body = '\r\n'.join(x.replace('\n', '\r\n') for x in plain(blocks)) + '\r\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((b'\xef\xbb\xbf' if bom else b'') + body.encode('utf-8'))


def _font(run, zh, en, size, bold=False):
    run.font.name = en
    run._element.rPr.rFonts.set(qn('w:eastAsia'), zh)
    run.font.size = Pt(size)
    run.bold = bool(bold)


def _table(d, rows, style):
    width = max(len(r) for r in rows)
    t = d.add_table(rows=len(rows), cols=width)
    t.style = 'Table Grid'
    size = max(8, style['size'] - 1)
    for i, row in enumerate(rows):
        for j in range(width):
            cell = t.cell(i, j)
            para = cell.paragraphs[0]
            para.paragraph_format.line_spacing = 1.2
            _font(para.add_run(BOLD.sub(r'\1', row[j]) if j < len(row) else ''), style['font_zh'], style['font_en'], size, i == 0)
    d.add_paragraph().paragraph_format.space_after = Pt(style['space_after'])


IMAGE = re.compile(r'!\[[^\]]*\]\(([^)]+)\)|^(?:·\s*)?(?:图片|配图|插图|拼图)[：:]\s*(.+?\.(?:jpe?g|png))(?=$|[（(\s])', re.I)


def image_refs(work, src, blocks):
    """只取项目里的明确配图，不联网。只写文件名时，允许同级唯一的子目录命中。"""
    pictures, missing, seen = {}, [], set()
    for i, (kind, text) in enumerate(blocks):
        if kind == 'table':
            if any(IMAGE.search(cell) for row in text for cell in row):
                raise Bad('图片未核。请把表格内的图片引用放在表格下方另起一行。')
            continue
        for match in IMAGE.finditer(text):
            name = (match[1] or match[2]).strip()
            if match[2] and name in seen:
                continue  # 正文再次提及同一张图只引用。显式 Markdown 图照放。
            seen.add(name)
            try:
                if ':' in name or name.startswith(('/', '\\')) or '..' in name.replace('\\', '/').split('/'):
                    raise ValueError
                candidates = [src.parent/name]
                if not candidates[0].is_file() and '/' not in name and '\\' not in name:
                    candidates = [d/name for d in src.parent.iterdir() if d.is_dir() and not d.name.startswith('.')
                                  and d.resolve().is_relative_to(src.parent) and (d/name).is_file()]
                if len(candidates) != 1:
                    raise ValueError
                rel = candidates[0]
                _, picture = inside(work, rel.relative_to(Path(work).resolve()).as_posix())
                if picture.suffix.lower() not in ('.png', '.jpg', '.jpeg') or picture.stat().st_nlink != 1:
                    raise ValueError
                pictures.setdefault(i, []).append(picture)
            except (Bad, OSError, RuntimeError, ValueError):
                missing.append(name)
    if missing:
        raise Bad('图片未核。以下引用找不到唯一的本地图片。请写相对文稿的 PNG 或 JPG 路径。'+'、'.join(missing))
    return pictures


def structure(source, path, count):
    """独立扫描原 Markdown，再从保存的 Word 读回实际结构，避免生成和复核共享同一次误解析。"""
    heads, tables, active = [], [], False
    for n, line in enumerate(source.splitlines(), 1):
        raw = line.strip()
        if raw.startswith('|'):
            cells = raw[1:].removesuffix('|').split('|')
            if all(re.fullmatch(':?-{2,}:?', c.strip()) for c in cells):
                continue
            if not active:
                tables.append([0, len(cells)])
            if len(cells) != tables[-1][1] or len(cells) < 2:
                raise Bad(f'表格未核。第 {n} 行「{line}」列数不齐，请用 | 分列并补齐空格子。')
            tables[-1][0] += 1
            active = True
        else:
            active = False
            if m := HEAD.match(line):
                heads.append((len(m[1]), BOLD.sub(r'\1', m[2].strip())))
            if '|' in line and re.fullmatch(r'[\s|:-]+', line):
                raise Bad(f'表格未核。第 {n} 行「{line}」请给每一行开头和末尾加 |。')
    try:
        doc = docx.Document(str(path))
        actual = [[len(t.rows), len(t.columns)] for t in doc.tables]
        titles = [(int(p.style.name[-1]), p.text) for p in doc.paragraphs if re.fullmatch('Heading [123]', p.style.name)]
        images = len(doc.inline_shapes)
    except Exception as exc:
        raise Bad(f'Word 结构未核。请确认能打开成品后再试（{type(exc).__name__}）。') from None

    def describe(t, h, i):
        dims = '、'.join(f'{rows} 行 {cols} 列' for rows, cols in t) or '无'
        return f'表格 {dims}，标题 {len(h)} 个，图片 {i} 张'
    result = f'原稿{describe(tables, heads, count)}。Word {describe(actual, titles, images)}。'
    if (tables, heads, count) != (actual, titles, images):
        raise Bad(result+'结构不符，请核对原稿的表格、标题层级和图片引用，修正后重新生成。')
    return result


def write_docx(path, blocks, style, title='', pictures=None):
    if docx is None:
        raise missing_lib('python-docx', '做 docx')
    d = docx.Document()
    sec = d.sections[0]
    m = style['margin_cm']
    sec.top_margin, sec.bottom_margin = Cm(m['top']), Cm(m['bottom'])
    sec.left_margin, sec.right_margin = Cm(m['left']), Cm(m['right'])
    normal = d.styles['Normal']
    normal.font.name = style['font_en']
    normal.element.rPr.rFonts.set(qn('w:eastAsia'), style['font_zh'])
    normal.font.size = Pt(style['size'])
    for index, (kind, text) in enumerate(blocks):
        if kind == 'table':
            _table(d, text, style)
            continue
        para = d.add_paragraph()
        pf = para.paragraph_format
        if kind == 'p':
            size, bold, align = style['size'], False, 0
            pf.space_before, pf.space_after = Pt(0), Pt(style['space_after'])
            if style['first_line_indent']:
                pf.first_line_indent = Pt(style['first_line_indent'] * style['size'])
        else:
            para.style = 'Heading '+kind[1:]
            h = style[kind]
            size, bold, align = h['size'], h.get('bold', True), ALIGN[h.get('align', 'left')]
            pf.space_before, pf.space_after = Pt(h.get('space_before', 0)), Pt(h.get('space_after', 0))
        pf.line_spacing = style['line_spacing']
        para.alignment = (WD_ALIGN_PARAGRAPH.LEFT, WD_ALIGN_PARAGRAPH.CENTER, WD_ALIGN_PARAGRAPH.RIGHT)[align]
        pos = 0
        for hit in BOLD.finditer(text):
            if hit.start() > pos:
                _font(para.add_run(text[pos:hit.start()]), style['font_zh'], style['font_en'], size, bold)
            _font(para.add_run(hit.group(1)), style['font_zh'], style['font_en'], size, True)
            pos = hit.end()
        if pos < len(text):
            _font(para.add_run(text[pos:]), style['font_zh'], style['font_en'], size, bold)
        for picture in (pictures or {}).get(index, []):
            try:
                d.add_picture(str(picture), width=min(Cm(15), sec.page_width-sec.left_margin-sec.right_margin))
            except Exception:
                raise Bad(f'图片未核。请把「{picture.name}」另存为可打开的 PNG 或 JPG 再试。') from None
    if title:
        d.core_properties.title = title
    path.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(path))


def read_source(path):
    raw = path.read_bytes()
    for enc in ('utf-8-sig', 'gb18030'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise Bad(f'{path.name} 不是 UTF-8 也不是 GBK 编码，读不出文字。用编辑器另存成 UTF-8 再试。')


def count_chars(blocks):
    return sum(1 for t in plain(blocks) for ch in t if not ch.isspace())


def make(work, source, out, style_file, bom, title, keep_blanks=False):
    rel, src = inside(work, source, what='文稿', example='文稿/第1集.md')
    source_text = read_source(src)
    blocks = parse(source_text, keep_blanks)
    if not any(t for _, t in blocks):
        raise Bad(f'{rel} 里没有文字（只有空行或分隔线）。检查是不是传错了文件。')
    style, note = load_style(work, style_file)
    stem = src.stem
    base = out
    for ext in ('.docx', '.txt'):
        if base and base.lower().endswith(ext):
            base = base[:-len(ext)]
    docx_rel, docx_path = out_path(work, base and base + '.docx', f'交付/文稿/{stem}.docx')
    txt_rel, txt_path = out_path(work, base and base + '.txt', f'交付/文稿/{stem}.txt')
    pictures = image_refs(work, src, blocks)
    write_docx(docx_path, blocks, style, title or stem, pictures)
    report = structure(source_text, docx_path, sum(map(len, pictures.values())))
    same = txt_path.resolve() == src.resolve()   # 原稿就是 交付/某某.txt、--out 又写同名：不拿转出来的盖掉原稿（原来这样会把原稿的空行吞掉）
    if not same:
        write_txt(txt_path, blocks, bom)
    heads = sum(1 for k, _ in blocks if k.startswith('h'))
    tables = sum(1 for k, _ in blocks if k == 'table')
    blanks = sum(1 for k, t in blocks if k == 'p' and not t)
    made = (f'已出 {docx_rel}（{note}）；{txt_rel} 就是原稿，没有改它。' if same else
            f'已出两份：{docx_rel}（{note}）和 {txt_rel}（Windows 换行，UTF-8{"带 BOM" if bom else ""}）。')
    cited = refs.findings(work, rel, source_text)   # 引用的编号、逐页清单的页码，出 Word 时一并说
    return (made + f'共 {len(blocks) - blanks} 段（其中标题 {heads} 个、表格 {tables} 个）' + (f'，照原稿留了 {blanks} 个空行' if keep_blanks else '')
            + f'，{count_chars(blocks)} 个字符。txt 里表格每行用制表符隔开。{report}' + ''.join('\n' + x for x in cited)
            + ('' if keep_blanks or src.suffix.lower() != '.txt' or '\n\n' not in read_source(src).replace('\r\n', '\n') else '原稿里的空行没带进来；客户要空行就加 --keep-blanks。'))


PUNC = set('，。、；：？！…—～·“”‘’「」『』（）《》〈〉【】,.;:?!"\'()[]-')
CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')


ITEM = re.compile(r'^(?:#{1,6}\s*)?(?:[·•*+-]\s+|(?:标题\s*)?(?:[（(]\d+[）)]|\d+[.、:：)）])\s*|第\d+条[：:、 ]+)(.+)$')
WHY = re.compile(r'^(?:卖点(?:说明)?|说明|理由|推荐理由)[：:]\s*\S')


def item_lint(work, source, items, length, exclude):
    """按条核编号、标题长度和随后的说明。标题本身的书名号和数字也按使用者指定的口径数。"""
    limits = re.fullmatch(r'(\d+)\s*[-到至~]\s*(\d+)', length or '')
    if not limits or not items or items < 1 or not 0 < int(limits[1]) <= int(limits[2]):
        raise Bad('请写正数条数和从小到大的字数范围，例如 deliver lint 标题.txt --items 10 --len 30-38。')
    lo, hi = map(int, limits.groups())
    rel, path = inside(work, source, what='标题稿')
    if path.suffix.lower() == '.docx':
        if docx is None:
            raise missing_lib('python-docx', '核标题')
        try:
            lines = [p.text for p in docx.Document(str(path)).paragraphs]
        except Exception:
            raise Bad(f'未核。{rel} 读不出 Word 段落，请另存为纯文本再核。') from None
    else:
        lines = read_source(path).splitlines()
    rows = [(n, s.strip()) for n, s in enumerate(lines, 1) if s.strip()]
    report = [f'{rel} 每条须 {lo} 到 {hi} 字，不计编号和空白，'+('不计标点。' if exclude else '标点算字。')]
    count, wrong = 0, 0
    for i, (n, row) in enumerate(rows):
        m = ITEM.match(row)
        if not m or WHY.match(m[1]):
            continue
        count += 1
        title = BOLD.sub(r'\1', m[1])
        size = sum(not c.isspace() and not (exclude and unicodedata.category(c).startswith('P')) for c in title)
        why = i+1 < len(rows) and WHY.match(rows[i+1][1])
        status = ('字数合规' if lo <= size <= hi else f'须改到 {lo} 到 {hi} 字')
        report.append(f'第 {count} 条，第 {n} 行「{title}」{size} 字，{status}，'+('有说明。' if why else '请在下面补「卖点：一句话」。'))
        wrong += int(not lo <= size <= hi or not why)
    report.append(f'要求 {items} 条，实有 {count} 条，其中 {wrong} 条要改。')
    if count != items:
        report.extend(f'第 {n} 行「{line}」' for n, line in rows if not ITEM.match(line) and not WHY.match(line))
        report.append('未核的行请用「1. 标题」起行，下一行写「卖点：一句话」，再按要求补齐或删去多余条目。')
    return '\n'.join(report), count == items and not wrong


def blank_numbers(blanks):
    try:
        nums = sorted({int(x) for x in blanks.replace('，', ',').split(',')})
        if min(nums) < 1:
            raise ValueError
        return nums
    except ValueError:
        raise Bad('--blanks 写第几行要空着，用逗号隔开，比如 --blanks 2,3,6。') from None


def reflow(line, limit):
    if not limit or len(''.join(line.split())) <= limit:
        return [line]
    rows, row, count = [], [], 0
    for word in line.split():
        if row and count+len(word) > limit:
            rows.append(' '.join(row))
            row, count = [], 0
        row.append(word)
        count += len(word)
    return rows + [' '.join(row)]


def fit(work, source, min_chars, max_chars, max_line, no_punc, blanks, out):
    rel, src = inside(work, source, what='文案', example='交付/文案.txt')
    if src.suffix.lower() != '.txt':
        raise Bad('未核。格式修正只读纯文本，请另存成文案.txt 再试。')
    want = set(blank_numbers(blanks)) if blanks else set()
    original = read_source(src)
    if not original.strip() or (max_line is not None and max_line < 1):
        raise Bad('未核。请提供有正文的文件，并把 --max-line 设为正整数。')
    lines, changes = [], []
    for n, raw in enumerate(original.splitlines(), 1):
        line = ''.join(' ' if no_punc and c in PUNC else c for c in raw)
        parts = reflow(line, max_line)
        if raw != line or len(parts) > 1:
            changes.append(f'第 {n} 行「{raw}」改为「'+'」「'.join(parts)+'」。')
        for part in parts:
            if blanks:
                if not part.strip():
                    continue
                while len(lines)+1 in want:
                    lines.append('')
            lines.append(part)
    if not any(s.strip() for s in lines):
        raise Bad('未核。去标点后没有正文，请补上文案。')
    if blanks:
        changes.append('按要求排空行，实排在第 '+ '、'.join(str(n) for n, s in enumerate(lines, 1) if not s.strip())+' 行。')
    dest, path = out_path(work, out, f'.creator/scratch/deliver/{src.stem}_排版.txt')
    if path.suffix.lower() != '.txt':
        raise Bad('输出请用 --out 交付/排版.txt。')
    path.parent.mkdir(parents=True, exist_ok=True)
    body = ('\r\n'.join(lines)+'\r\n').encode('utf-8')
    try:
        save_new(path, body, number=False)
    except FileExistsError:
        if path == src or not path.is_file() or path.read_bytes() != body:
            raise Bad(f'{dest} 已有文件，没有覆盖。请指定新名字，例如 --out 交付/排版新稿.txt。') from None
    report, passed = lint(work, dest, min_chars, max_chars, max_line, no_punc, blanks)
    return '\n'.join([f'已另存 {dest}，原稿 {rel} 没有改动。', *changes, report]), passed


def lint(work, source, min_chars=None, max_chars=None, max_line=None, no_punc=False, blanks=''):
    """文案交付前一条命令查完：汉字数、空行在哪几行、哪几行带标点、哪几行太长，和要求对不对得上。回 (话, 过没过)。"""
    rel, src = inside(work, source, what='文案', example='交付/第1集_文案.txt')
    lines = read_source(src).replace('\r\n', '\n').replace('\r', '\n').split('\n')
    while lines and not lines[-1].strip():
        lines.pop()
    if not any(s.strip() for s in lines):
        return f'未核。{rel} 没有正文，请补上文案再查。', False
    if max_line is not None and max_line < 1:
        raise Bad('--max-line 请写正整数，例如 --max-line 21。')
    text = '\n'.join(lines)
    hans = len(CJK.findall(text))
    empty = [n for n, line in enumerate(lines, 1) if not line.strip()]
    wrong = []
    out = [f'{rel}：{len(lines)} 行，汉字 {hans} 个（不算空格的字符 {sum(1 for ch in text if not ch.isspace())} 个），空行在第 '
           + ('、'.join(map(str, empty)) if empty else '（没有）') + ' 行。']
    if min_chars is not None and hans < min_chars:
        groups = [(m.start(), m.group()) for m in re.finditer(r'[^\n]+(?:\n(?![ \t]*\n)[^\n]+)*', text)]
        out.extend(f'第 {i} 段从第 {text.count(chr(10), 0, pos)+1} 行起，有 {len(CJK.findall(group))} 个汉字。'
                   for i, (pos, group) in enumerate(groups, 1))
        wrong.append(f'汉字 {hans} 个，比要求的至少 {min_chars} 个少 {min_chars - hans} 个：照素材补写，不交短稿。')
    if max_chars is not None and hans > max_chars:
        wrong.append(f'汉字 {hans} 个，比要求的至多 {max_chars} 个多 {hans - max_chars} 个。')
    if blanks:
        want = blank_numbers(blanks)
        miss = [n for n in want if n > len(lines) or lines[n - 1].strip()]
        extra = [n for n in empty if n not in want]
        if miss:
            wrong.append('这几行该是空行却有字或者没有这一行：第 ' + '、'.join(f'{n} 行「{lines[n-1] if n <= len(lines) else "缺行"}」' for n in miss) + '。')
        if extra:
            wrong.append('这几行多出来的空行：第 ' + '、'.join(f'{n} 行「空行」' for n in extra) + '。')
    if max_line is not None:
        long = [(n, len(re.sub(r'\s', '', line))) for n, line in enumerate(lines, 1) if len(re.sub(r'\s', '', line)) > max_line]
        if long:
            wrong.append(f'这几行超过 {max_line} 个字：' + '\n'.join(
                f'第 {n} 行（{k} 字）「{lines[n-1]}」，建议断在第 {max_line} 字或更早的词界。' for n, k in long))
    if no_punc:
        bad = [(n, ''.join(sorted({ch for ch in line if ch in PUNC}))) for n, line in enumerate(lines, 1) if any(ch in PUNC for ch in line)]
        if bad:
            wrong.append('这几行带了标点：' + '\n'.join(f'第 {n} 行（{marks}）「{lines[n-1]}」' for n, marks in bad))
    out.insert(0, '通过：要求的几项都对得上。' if not wrong else f'不通过，有 {len(wrong)} 项要改：')
    out.extend(f'- {w}' for w in wrong)
    return '\n'.join(out), not wrong


def init_style(work, out, force):
    rel, path = out_path(work, out, '文稿样式.json')
    if path.exists() and not force:
        raise Bad(f'项目里已经有 {rel} 了。要覆盖请加 --force，或用 --out 写别的文件名。')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(DEFAULT_STYLE, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
    return f'已生成 {rel}。改里面的字体、字号、行距、标题样式，之后 deliver doc 会自动读它（放在项目根目录时）。'
