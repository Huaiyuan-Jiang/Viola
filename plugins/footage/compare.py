"""一条稿件原文与多处原片时间、静图同页核对。只做定位和证据核验，不猜图中对象。"""

import hashlib
import json
from pathlib import Path
import re
import uuid

from . import batch

FIELDS = ['行号', '原片', '秒数', '静图']
CHECK = ['编号', '原片核对', '静图核对']
SUBJECTS = ['编号', '原句', '取图秒数', '核实秒数', '稿中主体', '画面主体', '画面依据', '结论']
CLOCK = re.compile(r'(?<![\d:])(?:(\d{1,3}):)?(\d{1,3}):([0-5]\d(?:\.\d+)?)(?![\d:])')
SECOND = re.compile(r'第\s*(\d{1,6}(?:\.\d+)?)\s*秒|【(\d+(?:\.\d+)?(?:,\d+(?:\.\d+)?)*)秒】')
PAGE = re.compile(r'第\s*(\d{1,5})\s*页')


def citations(line):
    for mark in CLOCK.finditer(line):
        yield mark[0], int(mark[1] or 0) * 3600 + int(mark[2]) * 60 + float(mark[3])
    for mark in SECOND.finditer(line):
        for sec in (mark[1] or mark[2]).split(','):
            yield sec + ' 秒', float(sec)


def rows(r, work, lines, table):
    """同一行可列多组。每组的秒数只配本组静图，不做跨组笛卡尔积。"""
    if not table or table[0].split('\t') != FIELDS:
        raise r.Bad('对照表第一行用制表符分开行号、原片、秒数、静图。')
    if len(table) > 501:
        raise r.Bad('对照表超过 500 行，请分批核。')
    groups = {}
    listed = set()
    errors = []
    count = 0
    for n, raw in enumerate(table[1:], 2):
        if not raw.strip():
            continue
        cols = [s.strip() for s in raw.split('\t')]
        if len(cols) > 4 or not re.fullmatch(r'[1-9][0-9]{0,6}', cols[0]):
            raise r.Bad(f'对照表第 {n} 行要写稿件行号、原片、秒数、静图。')
        cols += [''] * (4 - len(cols))
        loc, video, seconds, still = cols
        pos = int(loc)
        if pos > len(lines) or not lines[pos - 1].strip() or len(lines[pos - 1]) > 450:
            raise r.Bad(f'稿件第 {pos} 行不存在、为空或超过 450 字。请核对定位或拆句。')
        listed.add(pos)
        label = f'稿件第 {pos} 行'
        for field, value in zip(FIELDS[1:], cols[1:]):
            if not value:
                errors.append(f'{label}缺{field}。')
        if not all(cols):
            continue
        movie = r.inside(work, video, label + '原片')
        pic = r.inside(work, still, label + '静图')
        if not movie.is_file() or movie.suffix.lower() not in r.VIDEO:
            errors.append(f'{label}缺原片 {video}。')
        if not pic.is_file() or pic.suffix.lower() not in ('.jpg', '.jpeg', '.png', '.webp', '.bmp'):
            errors.append(f'{label}缺静图 {still}。')
        if seconds.count(',') >= 100:
            raise r.Bad('一次最多核 100 对画面，请分开核。')
        times = [r.secs(s, label + '原片秒数') for s in seconds.split(',')]
        count += len(times)
        if count > 100:
            raise r.Bad('一次最多核 100 对画面，请分开核。')
        groups.setdefault(pos, []).extend((movie, t, pic) for t in times)
    for pos, line in enumerate(lines, 1):
        if pos not in groups:
            if pos not in listed and PAGE.search(line) and (CLOCK.search(line) or SECOND.search(line)):
                errors.append(f'稿件第 {pos} 行写有时间码和页码，对照表缺这一行。')
            continue
        pairs = groups[pos]
        for label, t in citations(line):
            if not any(abs(sec - t) < 0.0005 for _, sec, _ in pairs):
                errors.append(f'稿件第 {pos} 行缺原片 {label} 的画面。')
        for mark in PAGE.finditer(line):
            chapter = re.search(r'第\s*(\d{1,5})\s*话\s*$', line[: mark.start()])
            expected = (chapter[0].strip() if chapter else '') + mark[0]
            if not any(matches_page(pic, chapter, int(mark[1])) for _, _, pic in pairs):
                errors.append(f'稿件第 {pos} 行缺能对应{expected}的静图，请核对文件名里的话号和页码。')
    if errors:
        raise r.Bad(''.join(errors[:20]))
    if not groups:
        raise r.Bad('对照表没有画面。')
    return groups


def matches_page(pic, chapter, number):
    page = PAGE.search(pic.stem) or re.search(r'(?:^|[_ .-]|[pP])(\d{1,5})$', pic.stem)
    if not page or int(page[1]) != number:
        return False
    if chapter is None:
        return True
    issue = re.search(r'第?([0-9]{1,5})话', pic.stem) or re.search(r'第?([0-9]{1,5})话', pic.parent.name)
    return bool(issue and int(issue[1]) == int(chapter[1]))


def verdicts(r, data, fields=CHECK):
    if not data or data[0].split('\t') != fields:
        raise r.Bad('请使用本次生成的核对表，保留表头里的' + '、'.join(fields) + '。')
    result = {}
    for row in data[1:]:
        if row.strip():
            cells = [s.strip() for s in row.split('\t')]
            if len(cells) != len(fields) or not cells[0] or cells[0] in result:
                raise r.Bad('核对表有缺列、空编号或重复编号。')
            result[cells[0]] = cells[1:]
    return result


def sentences(lines, first):
    """换行也是断句。无主语的接话、动作和物件与前句同页，各自留一项。"""
    entries = []
    for n, line in enumerate(lines, first):
        parts = re.findall(r'[^。！？!?；;]+[。！？!?；;]*[”」』]*', line.replace('\t', ' '))
        for i, part in enumerate((x.strip() for x in parts if x.strip()), 1):
            entries.append((f'{n}.{i}', part))
    return entries


def subject_issue(choices, answer):
    at, written, seen, basis, decision = answer
    if not written or not seen:
        return '还没确认稿中主体和画面主体'
    if not at or not set(at.split(',')).issubset(choices):
        return '核实秒数须选本句已取图的时刻'
    if written != seen:
        return f'稿中是「{written}」，画面是「{seen}」'
    if seen in (
        '他',
        '她',
        '它',
        '他们',
        '她们',
        '有人',
        '不明',
        '不确定',
        '看不清',
        '相符',
        '同上',
        '无',
        '未知',
    ):
        return '主体未指明，请写人名、可辨身份或实物'
    if not basis or basis in ('相符', '同上', written):
        return '缺少画面依据'
    if decision != '相符':
        return decision or '缺少核对结论'
    return ''


def subject_card(r, work, entries, frames, pics, given, template, errors, previous):
    """原句沿用同一组大图。标识包含上句和本组上下文，改说话人后不能沿用下句的旧确认。"""
    choices = [str(t).removesuffix('.0') for _, t in frames]
    seconds = ','.join(choices)
    key = hashlib.sha256(json.dumps([r.rel(work, frames[0][0]), previous, entries, choices]).encode())
    for pic in pics:
        key.update(hashlib.sha256(pic.read_bytes()).digest())
    stamp = key.hexdigest()[:12]
    words = []
    for loc, sentence in entries:
        uid = f'{loc}-{stamp}'
        row = given.pop(uid, None)
        answer = [choices[0] if len(choices) == 1 else '', '', '', '', '']
        if row and row[:2] == [sentence, seconds]:
            if any(len(value) > 160 for value in row[2:]):
                raise r.Bad(f'{loc} 的核对栏超过 160 字，请只写画面依据和结论。')
            answer = row[2:]
        issue = subject_issue(choices, answer)
        if row and row[:2] != [sentence, seconds]:
            issue = '原句或取图秒数与核对表不符'
        if issue:
            errors.append(f'{loc}「{sentence}」原片 {seconds} 秒，{issue}。')
            if answer[-1] == '相符':
                answer[-1] = ''
        at, written, seen, basis, _ = answer
        status = '未核' if not row or not any(answer[1:]) else ('待改' if issue else '已核')
        words.append(f'{loc} {sentence}')
        words.append(
            f'{status}  {at or seconds} 秒  稿中 {written or "？"}  画面 {seen or "？"}'
            + (f'  {basis}' if basis else '')
        )
        template.append('\t'.join([uid, sentence, seconds, *answer]))
    return words


def still_hash(r, work, path):
    r.masked.safe(work, path, 0, .001, '核对静图', r.Bad)   # 以前截的图，后来那几秒打过码的，不再贴出来
    if path.stat().st_size > 32 * 1024 * 1024:
        raise r.Bad(f'静图 {path.name} 超过 32 MB，请先导出要核的页面。')
    try:
        with r.Image.open(path, formats=('PNG', 'JPEG', 'WEBP', 'BMP')) as im:
            if im.width * im.height > 24_000_000 or getattr(im, 'is_animated', False):
                raise r.Bad(f'静图 {path.name} 不是单页或超过 2400 万像素。')
            im.load()
    except (OSError, ValueError, r.Image.DecompressionBombError) as exc:
        raise r.Bad(f'静图 {path.name} 读不出，请换成可打开的单页。') from exc
    return hashlib.sha256(path.read_bytes()).hexdigest()


def review(r, work, a, ctx, read):
    if r.Image is None:
        raise r.Bad('这台电脑没有 Pillow，无法生成图文核对页。')
    if a.src or a.outline or a.body != 1 or a.limits:
        raise r.Bad('对照模式从表里读原片和静图，只需 --compare、--text 和可选的 --checked。')
    if int(ctx.get('max_width') or 1600) < 640:
        raise r.Bad('核对页至少需要 640 像素宽。')
    lines = read(r, r.inside(work, a.text, '当前稿'))
    table = read(r, r.inside(work, a.compare, '对照表'))
    groups = rows(r, work, lines, table)
    given = verdicts(r, read(r, r.inside(work, a.checked, '核对表'))) if a.checked else {}
    folder = r.store(work) / f'proof_{uuid.uuid4().hex[:8]}'
    folder.mkdir()   # 不用 mkdtemp：它建的夹，共用这个项目的人打不开
    fp = r.tools()[1]
    durations, images = {}, {}
    for pos, pairs in groups.items():
        for movie, t, pic in pairs:
            if movie not in durations:
                durations[movie] = (r.probe(fp, movie) or {}).get('dur', 0)
            if not 0 <= t < (durations[movie] or 0):
                raise r.Bad(f'稿件第 {pos} 行原片 {movie.name} 第 {t:g} 秒越界或时长读不出。')
            if pic not in images:
                images[pic] = still_hash(r, work, pic)
    frames = batch.shown(r, work, folder, [(m, t) for pairs in groups.values() for m, t, _ in pairs])
    cards, details, errors, outs = [], [], [], []
    # reel 的横图格宽 240 像素。宽屏一行排两组，窄屏为正文留出空间。
    per_row = 2 if int(ctx.get('max_width') or 1600) >= 1280 else 1
    template = ['\t'.join(CHECK)]
    for pos, pairs in groups.items():
        sentence = lines[pos - 1].strip()
        for index, (movie, t, pic) in enumerate(dict.fromkeys(pairs)):
            if index % per_row == 0:
                pictures = []
                words = [sentence]
                cards.append((f'稿件第 {pos} 行', pictures, words))
            frame = frames[movie, t]
            left, right = r.rel(work, movie), r.rel(work, pic)
            key = json.dumps([pos, sentence, left, t, right, images[pic]]).encode()
            uid = f'{pos}-' + hashlib.sha256(key + frame.read_bytes()).hexdigest()[:12]
            answers = given.pop(uid, ['', ''])
            template.append('\t'.join([uid, *('相符' if answer == '相符' else '' for answer in answers)]))
            pictures.extend([frame, pic])
            words.extend([f'第 {index%per_row+1} 组 {uid}', f'左图 {left} 第 {t:g} 秒', f'右图 {right}'])
            details.append(f'{uid} 原片帧 {r.rel(work,frame)}，静图 {right}')
            for side, answer in zip(('原片', '静图'), answers):
                if answer != '相符':
                    errors.append(f'{uid} {side}' + (f'未通过，{answer[:100]}。' if answer else '没核。'))
    if given:
        errors.append('核对表含旧编号或多余编号，请按本次稿件和图片重新核对。')
    for i in range(0, len(cards), 5):
        out = folder / f'图文对照_{i//5+1}.jpg'
        r.draw_review(cards[i : i + 5], out, ctx)
        outs.append(r.rel(work, out))
    sheet = folder / '逐侧核对.tsv'
    sheet.write_text('\n'.join(template) + '\n', encoding='utf8')
    ctx.get('emit', lambda *args, **kwargs: None)('evidence', command='board', source=a.text, files=outs)
    head = f'对照表列了 {len(groups)} 行稿件、{len(details)} 对画面。每组左图为原片，右图为静图。'
    if errors:
        head += f'逐侧查看大图，在 {r.rel(work,sheet)} 两列分别写“相符”或具体差异，原命令加 --checked 和核对表路径复核。'
    else:
        head += '所列画面两侧均已标为相符。'
    return '\n'.join([head, *outs, *errors, *details]), int(bool(errors))
