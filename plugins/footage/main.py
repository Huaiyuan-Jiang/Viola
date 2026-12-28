"""文字交付的核对页。读当前稿和实交目录，拒绝用旧截图或估算秒数代替。"""

from collections import Counter
from pathlib import Path
import importlib.util
import re
import uuid

from . import auto, batch, compare, handover as requirements, script as evidence

try:
    from PIL import ImageChops
except ImportError:
    ImageChops = None


def read(r, path):
    if not path.is_file() or path.stat().st_size > 2_000_000:
        raise r.Bad(f'找不到 {path.name} 或文件超过 2 MB。请给纯文字稿或表格。')
    try:
        return path.read_text(encoding='utf-8-sig').splitlines()
    except UnicodeError:
        raise r.Bad(f'{path.name} 要存成 UTF-8。') from None


def script_rows(r, movie, lines, table, duration, first=1):
    """表里只存定位短句。每次重读稿件，连同两处定位之间后来补写的句子一起核。"""
    marks = []
    for n, line in enumerate(table, 1):
        if not line.strip():
            continue
        parts = line.strip().split(maxsplit=1)
        if len(parts) != 2:
            raise r.Bad(f'秒表第 {n} 行要写原片秒数、空格、原稿这一行开头的几个字。')
        times = [r.secs(t, '原片秒数') for t in parts[0].split(',')]
        if not 1 <= len(times) <= 3 or any(t < 0 or t >= duration for t in times):
            raise r.Bad(f'秒表第 {n} 行每处写一到三个秒数，要在片长 {duration:g} 秒内。')
        anchor = re.fullmatch(r'@(\d{1,7})\s+(.+)', parts[1])
        if anchor:
            index = int(anchor[1]) - first
            found = [index] if 0 <= index < len(lines) and lines[index].strip().startswith(anchor[2]) else []
        else:
            found = [i for i, s in enumerate(lines) if s.strip().startswith(parts[1])]
        if len(found) != 1 or (marks and found[0] <= marks[-1][0]):
            raise r.Bad(
                f'秒表第 {n} 行「{parts[1]}」在稿里找不到、重复或顺序变了。请照当前稿改定位，重复时在短句前加 @稿件行号 和空格。'
            )
        marks.append((found[0], times))
    if not marks:
        raise r.Bad('秒表是空的。第一处从正文第一行起写。')
    if marks[0][0] and any(s.strip() for s in lines[: marks[0][0]]):
        raise r.Bad('正文开头漏标。请从第一句定位，标题和封面句用 --body 指定正文起始行跳过。')
    result = []
    for k, (start, times) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(lines)
        words = ' / '.join(s.strip() for s in lines[start:end] if s.strip())
        if len(words) > 450:
            raise r.Bad(f'「{lines[start][:16]}」起连续超过 450 字只有一组秒数。请在换场处补定位。')
        entries = compare.sentences(lines[start:end], first + start)
        if not entries:
            raise r.Bad(f'秒表第 {k+1} 处没有可核的正文。')
        result.append((f'第 {k+1} 处', [(movie, t) for t in times], entries))
    return result


def owner_limits(ctx):
    heard = ctx.get('heard')
    return requirements.parse([words for words, _ in heard()] if callable(heard) else [])


def same_source(movie, label):
    """只认完整片名或开头集号，不能拿段名里的数字猜原片。"""
    stem = re.sub(r'\s+', '', movie.stem).strip('《》')
    if stem.casefold() == label.strip('《》').casefold():
        return True
    ep = re.fullmatch(r'第?([\d零一二两三四五六七八九十百千]+)集', label)
    start = re.match(r'^(?:第|ep?)?([0-9]{1,4})(?!\d)', stem, re.I)
    return bool(ep and start and requirements.number(ep[1]) == int(start[1]))


def source_issues(rules, movies):
    """movies 按交付单顺序排列，只含在目录中找到同名文件的行。"""
    errors = []
    counts = Counter(movies)
    each = rules['each']
    if each is not None:
        for movie, count in counts.items():
            if count != each:
                errors.append(f'{movie.name} 对应 {count} 段，应有 {each} 段')
    for label, want in rules['sources'].items():
        matches = [movie for movie in counts if same_source(movie, label)]
        if len(matches) != 1 or want is None:
            errors.append(f'{label} 的分配没核，无法唯一对应到实交片段的片源和段数')
        elif counts[matches[0]] != want:
            errors.append(f'{label} 对应 {counts[matches[0]]} 段，应有 {want} 段')
    for side, n, label in rules['positions']:
        group = movies[:n] if side == '前' else movies[-n:]
        if len(group) != n or not all(same_source(m, label) for m in group):
            errors.append(f'按单子顺序，{side} {n} 段没有全部对应到{label}')
    return errors


def note_rows(r, src, lines, duration):
    result = []
    for n, line in enumerate(lines, 1):
        if not re.search(r'【[\d.,]+秒】', line):
            continue
        marks = re.findall(r'【([\d.,]+)秒】', line)
        times = [r.secs(t, '原片秒数') for t in marks[0].split(',')]
        if len(line) > 450 or len(marks) != 1 or len(times) > 3 or any(not 0 <= t < duration for t in times):
            raise r.Bad(f'第 {n} 行请只写一句和一到三处片内秒数。')
        result.append((f'第 {n} 行', [(src, t) for t in times], [line]))
    if not result:
        raise r.Bad('没找到画面例句。请在例句旁写【12.5秒】，转场写【12,13秒】。')
    return result


def source_notes(lines, movie, second):
    """取用户提纲里覆盖这一帧的原话。按集号区分同秒不同集，不根据片名猜剧情。"""
    episode = re.search(r'^(?:第|[Ee][Pp]?)?0*(\d{1,4})(?!\d)', movie.stem)
    if not episode:
        return []
    matches = []
    for line in lines:
        for ep, m, s, end_m, end_s in re.findall(
            r'(\d{1,4})\s*集\s*(\d{1,3}):(\d{2})\s*[-至到]\s*(\d{1,3}):(\d{2})', line
        ):
            if (
                int(ep) == int(episode[1])
                and int(m) * 60 + int(s) <= second < int(end_m) * 60 + int(end_s) + 1
            ):
                matches.append('提纲原文（待核） ' + line.strip()[:240])
                break
    return matches[:2]


def clip_rows(r, work, folder, lines, table, rules):
    if rules['directory'] and r.inside(work, rules['directory'], '用户指定的目录') != folder:
        raise r.Bad(f"没核，用户指定的实交目录是 {rules['directory']}，请核这个目录。")
    if len(lines) > 20000:
        raise r.Bad('讲义超过两万行，请分批核。')
    if not table or table[0].split('\t')[:4] != ['名字', '片源', '起', '止']:
        raise r.Bad('请给 clips 用的制表符单子，前四列为名字、片源、起、止。')
    expected = {}
    for line in table[1:]:
        if not line.strip():
            continue
        cells = line.split('\t')
        if len(cells) < 4:
            raise r.Bad('片段单子里有一行不足四列。')
        name, src, start, end = (v.strip() for v in cells[:4])
        if not name.lower().endswith('.mp4'):
            name += '.mp4'
        if name in expected or Path(name).name != name:
            raise r.Bad(f'段名重复或带路径。请检查 {name}。')
        movie = r.inside(work, src, '原片')
        if not movie.is_file() or movie.suffix.lower() not in r.VIDEO:
            raise r.Bad(f'找不到原片 {src}。')
        begin, stop = r.secs(start, '起'), r.secs(end, '止')
        if begin < 0 or stop <= begin:
            raise r.Bad(f'{name} 的起止秒数有误。')
        expected[name] = movie, begin, stop
    try:
        files = requirements.inventory(folder, video=rules.get('video'))
    except ValueError as exc:
        raise r.Bad(str(exc)) from None
    errors = requirements.issues(rules, files)
    actual = {f.name for f in files}
    for name in sorted(expected.keys() - actual):   # clips 重切的另存成 名字_2.mp4，旧的删掉以后，它就是单子上这一段。内容照样往下核
        again = [x for x in actual - expected.keys() if re.fullmatch(re.escape(name[:-4]) + r'_\d+\.mp4', x, re.I)]
        if len(again) == 1:
            expected = {again[0] if k == name else k: v for k, v in expected.items()}
    errors.extend(source_issues(rules, [row[0] for name, row in expected.items() if name in actual]))
    for name in sorted(expected.keys() - actual):
        errors.append(f'缺 {name}')
    result = []
    for path, dur in files.items():
        name = path.name
        if name not in expected:
            first = re.sub(r'_\d+(?=\.mp4$)', '', name, flags=re.I)
            errors.append(f'{first} 和 {name} 是同一段切了两回，只交新切的那份。用 clips 加上 --clean 再跑一遍这张单子，按提示只留一份' if first in expected else f'单子外多了 {name}')
            continue
        if dur is None:
            continue
        movie, begin, stop = expected[name]
        if abs(stop - begin - dur) > 0.15:
            errors.append(f'{name} 实测 {dur:g} 秒，与单子 {stop-begin:g} 秒不符')
        claims = [s for s in lines if s.strip().startswith(name + '【')]
        if not claims:
            errors.append(f'讲义缺以 {name} 开头的一行，请在文件名后写【12秒】这样的原片时间和画面句')
        for s in claims:
            marks = re.findall(r'【([0-9.]+)秒】', s)
            if len(marks) != 1 or len(s) > 450 or not s.partition('】')[2].strip():
                raise r.Bad(f'{name} 每个画面另起一行，写一个秒数和对应那一句。')
            t = r.secs(marks[0], '画面秒数')
            if not begin <= t < min(stop, begin + dur):
                errors.append(f'{name} 标了 {t:g} 秒，落在 {begin:g} 至 {stop:g} 秒之外')
                continue
            result.append((f'原片 {t:g} 秒，片段 {t-begin:g} 秒', [(movie, t), (path, t - begin)], [s]))
    for line in lines:
        marked = re.match(r'(.+?\.mp4)【', line.strip(), re.I)
        if marked and marked[1] not in expected:
            errors.append(f'讲义引用单子外的 {marked[1]}')
    if errors:
        errors.append(requirements.unchecked(rules))
        raise r.Bad('请先修正片段和讲义。' + ''.join(e.rstrip('。') + '。' for e in errors if e))
    return result, requirements.receipt(work, rules, files)


def review(r, work, a, ctx):
    if r.Image is None or ImageChops is None:
        raise r.Bad('这台电脑没装好 Pillow，无法拼核对页。请先用 look frames 打开原片和片段的对应帧。')
    src = r.inside(work, a.src, '原片或实交目录')
    manuscript = r.inside(work, a.text, '当前稿')
    try:
        lines = evidence.lines_of(manuscript) if manuscript.suffix.lower() == '.docx' else read(r, manuscript)
    except evidence.BAD:
        raise r.Bad('未核，文稿打不开。请另存为 UTF-8 文本。') from None
    table = [] if a.notes else read(r, r.inside(work, a.proof, '核对单'))
    fp = r.tools()[1]

    def info(path):
        found = r.probe(fp, path)
        if not found:
            raise r.Bad(f'读不到 {path.name} 的画面或时长。')
        return found

    if len(table) > 501:
        raise r.Bad('核对单超过 500 行。请分批核。')
    clips = src.is_dir()
    script = not clips and not a.notes
    if a.checked is not None and not script:
        raise r.Bad('--checked 用于口播稿或图文对照，请提供原片或 --compare。')
    if not src.exists():
        raise r.Bad(f'没核，找不到原片或实交目录 {a.src}。')
    if a.notes and (clips or a.body != 1):
        raise r.Bad('样片例句需要一部原片和完整手册。')
    if clips and a.body != 1:
        raise r.Bad('片段核对读整份讲义，不能跳过开头。')
    if clips:
        rules = owner_limits(ctx)
        rows, receipt = clip_rows(r, work, src, lines, table, rules)
    else:
        if a.limits or src.suffix.lower() not in r.VIDEO or not src.is_file():
            raise r.Bad('请给原片或实交目录。')
        if not 1 <= a.body <= len(lines):
            raise r.Bad('--body 要填正文第一行的行号。')
        duration = info(src)['dur']
        rows = (
            note_rows(r, src, lines, duration)
            if a.notes
            else script_rows(r, src, lines[a.body - 1 :], table, duration, a.body)
        )
    limit = 500 if script else 100
    if not rows or len(rows) > limit:
        raise r.Bad(f'一次请核 1 至 {limit} 处。')
    if int(ctx.get('max_width') or 1600) < 640:
        raise r.Bad('核对页至少需要 640 像素宽。')
    folder = r.store(work) / f'proof_{uuid.uuid4().hex[:8]}'
    folder.mkdir()   # 不用 mkdtemp：它建的夹，共用这个项目的人打不开
    outline = read(r, r.inside(work, a.outline, '提纲')) if a.outline else []
    cards, errors, details = [], [], []
    if script:
        if sum(len(entries) for _, _, entries in rows) > 1000:
            raise r.Bad('一次最多核对 1000 句，请将长稿分开核对。')
        given = (
            compare.verdicts(r, read(r, r.inside(work, a.checked, '逐句核对表')), compare.SUBJECTS)
            if a.checked
            else {}
        )
        template = ['\t'.join(compare.SUBJECTS)]
        previous = ''
        evidence_frames = []
        source_stamp = evidence.stamp(src)
        checksum = evidence.content(src, source_stamp) if a.checked else None
    if clips and requirements.unchecked(rules):
        errors.append(requirements.unchecked(rules))
    images = batch.shown(r, work, folder, [pair for _, frames, _ in rows for pair in frames])
    for title, frames, words in rows:
        pics = [images[pair] for pair in frames]
        if clips:
            with r.Image.open(pics[0]) as p, r.Image.open(pics[1]) as q:
                diff = ImageChops.difference(
                    p.convert('RGB').resize((64, 36)), q.convert('RGB').resize((64, 36))
                )
                if sum(r.ImageStat.Stat(diff).mean) / 3 > 18:
                    errors.append(
                        f'{frames[1][0].name} 与原片第 {frames[0][1]:g} 秒差别大，请查文件名、切点和片源。'
                    )
        else:
            title += '  ' + '、'.join(f'{t:g}' for _, t in frames) + ' 秒'
        if script:
            title += f'  第 {words[0][0].split(".")[0]} 行起'
            evidence_frames.extend(pics)
            entries = words
            words = compare.subject_card(r, work, entries, frames, pics, given, template, errors, previous)
            previous = entries[-1][1]
        details.append(f'{title} 大图 ' + ' '.join(r.rel(work, p) for p in pics))
        notes = source_notes(outline, *frames[0]) if outline else []
        details.extend(notes)
        if script:
            # 一组帧可供多句共用。长段分卡，图始终紧挨着对应的句子。
            for begin in range(0, len(words), 12):
                cards.append((title, pics, words[begin : begin + 12] + notes))
        else:
            cards.append((title, pics, words + notes))
    outs = []
    for i in range(0, len(cards), 5):
        out = folder / f'对片_{i//5+1}.jpg'
        r.draw_review(cards[i : i + 5], out, ctx)
        outs.append(r.rel(work, out))
    if clips and not errors:
        (folder / receipt).touch(exist_ok=False)
    ctx.get('emit', lambda *x, **kw: None)('evidence', command='board', source=a.src, files=outs)
    note = (
        f'实交 {len({frames[1][0] for _,frames,_ in rows})} 段。左图是原片，右图是实交片段。'
        if clips
        else '图按原片秒数排列。'
    )
    if script:
        if given:
            errors.append('逐句核对表有失效或多余编号。请用新表重核改动的部分。')
        sheet = folder / '逐句核对.tsv'
        sheet.write_text('\n'.join(template) + '\n', encoding='utf8')
        note += f'共 {len(template)-1} 句。编号开头是稿件行号和句序。逐句核对表 {r.rel(work,sheet)}。'
        if errors:
            note += '逐句看大图，从取图秒数中选核实秒数。分别写稿中和画面里的说话人、动作人或物件，再写画面依据与结论。只有核准才写“相符”。同一主体两栏写相同称呼。字幕不能单独证明谁在说话。看不清就补前后帧或改稿，原命令加 --checked 和填好的表路径。'
        else:
            if not evidence.save(work, folder, src, manuscript, lines, a.body, sheet, evidence_frames, source_stamp, checksum):
                raise r.Bad('片源已换或无法读取，未保存逐句凭据。请重新核对。')
            note += '逐句核对表中的主体一致，结论均已标为相符。已保存本轮逐句凭据，改稿后请按实交路径重核。'
    return '\n'.join(
        [
            f'当前稿共 {len(rows)} 处。' + note,
            *outs,
            *errors,
            *details,
            '请打开每页。看不清的打开大图。先排除倒影再数人，看头顶和脚下地面判机位，看手指和头顶有无重叠判触碰。逐句核动作、背景和文件名。画外台词不能证明人出镜。看不清就删掉推断，尤其是“没有”和“只有”。改稿或重切后重跑。',
        ]
    ), int(bool(errors))


# 工具由 kit 分别加载，不能假定 plugins 在 sys.path。只加载同一套安装目录里的 reel。
# 用到时才加载：reel 不在或读不出来时 footage 照样能 import、能回用法，跑核对时回一句明白的话。
REEL = Path(__file__).resolve().parents[1] / 'reel' / 'main.py'
NO_REEL = '安装目录里的 reel 文件缺失或读取失败，footage 这次无法核对素材。请尝试别的办法完成这一步，如果还是不行，回报时说明 reel 不可用。'
_loaded = {}


def load_reel(path=None):
    """同一套安装目录里的 reel 模块；不在或读不出来回 None。加载过就复用同一个，测试替换的函数才能作用到 run 上。"""
    path = Path(path or REEL)
    if path in _loaded:
        return _loaded[path]
    if not path.is_file():
        return None
    try:
        spec = importlib.util.spec_from_file_location('footage_reel', path, submodule_search_locations=[str(path.parent)])
        import sys
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
        finally:
            sys.modules.pop(spec.name, None)
    except Exception:   # reel 坏了不连累 footage 起不来，run 里照实说少了 reel
        return None
    _loaded[path] = module
    return module


USAGE = (
    '稿中写了时间码或页码，用 footage --auto --text 当前稿。没有定位时用 footage --draft --text 当前稿 生成定位草表。'
    'footage 原片 --proof 秒表.tsv --text 当前稿 [--body 正文第一行行号]。秒表无表头，一行写原片秒数、空格、稿中唯一的行首短句。'
    '口播稿按核对页逐句确认说话人、动作人和物件，原命令加 --checked 和实际生成的表路径复核。'
    '手册用 footage 原片 --notes --text 手册.md，画面例句标【12秒】。'
    '多帧用英文逗号隔开。预切用 footage 实交目录 --proof 片段单子.tsv --text 讲义.md。段数、片源分配和时长从用户原话读取，按实交文件核。'
    '有逐集时间码提纲时加 --outline 提纲.md。'
    '讲义每个画面另起一行，写 段名.mp4【12秒】画面句。'
    '原片与静图并排用 footage --compare 对照.tsv --text 当前稿。表头用制表符分隔行号、原片、秒数、静图。'
    '同一行有多个秒数用英文逗号分开，换原片或静图就另列一行。逐侧看图后加 --checked 核对表路径复核。'
)


def run(args, ctx):
    if not args or args[0] in ('help', '-h', '--help'):
        return USAGE, 0 if args else 1
    reel = load_reel()
    if reel is None:
        return NO_REEL, 1
    parser = reel.Parser(prog='footage', add_help=False)
    parser.add_argument('src', nargs='?')
    parser.add_argument('--text', required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--auto', action='store_true')
    group.add_argument('--draft', action='store_true')
    group.add_argument('--proof')
    group.add_argument('--register-proof')
    group.add_argument('--compare')
    parser.add_argument('--checked')
    group.add_argument('--notes', action='store_true')
    parser.add_argument('--body', type=int, default=1)
    parser.add_argument('--outline', default='')
    parser.add_argument('--limits', default='')  # 兼容旧调用，不采信手填值。
    try:
        a = parser.parse_args(args)
        if a.register_proof:
            if not a.src or not ctx.get('resume'):
                raise reel.Bad('请在软件中重新生成定位草表。')
            work = Path(ctx['work']).resolve()
            files = [reel.rel(work, reel.inside(work, name, '核对文件')) for name in (a.src, a.register_proof, a.text)]
            line = ctx['resume']('footage', a.src, '--proof', a.register_proof, '--text', a.text, files=files)
            return '已登记原片、填好的表和文稿。运行这条命令核对。\npython .creator/kit/tool.py ' + line, 0
        if a.auto or a.draft:
            try:
                return auto.review(reel, Path(ctx['work']).resolve(), a, ctx)
            except reel.Bad:
                raise
            except evidence.BAD as exc:
                raise reel.Bad(f'未核，请检查稿件、素材和读取权限。{exc}') from None
        if a.compare is not None:
            return compare.review(reel, Path(ctx['work']).resolve(), a, ctx, read)
        if not a.src:
            raise reel.Bad(USAGE)
        return review(reel, Path(ctx['work']).resolve(), a, ctx)
    except reel.Bad as e:
        return str(e).replace(reel.USAGE, USAGE), 1
    except OSError as e:
        return f'读写核对页失败，请检查文件。{e.strerror or e}', 1
