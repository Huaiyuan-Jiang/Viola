"""出片时写实测，交片时用同一份字幕和出片快照核说明。只读项目内的文字，不出片、不听写。"""
import csv
import time
import json
import math
import os
import stat
import re
from collections import defaultdict
from pathlib import Path


# 交片程序一次只处理一轮。平时被其它工具导入时不收集路径。
TRACE = None
KIT = 'python .creator/kit/tool.py '


def used(path):
    if TRACE is None:
        return
    try:
        key = Path(path).resolve().relative_to(TRACE['root']).as_posix()
        st = Path(path).stat()
        TRACE['versions'][key] = [st.st_ino, st.st_size, st.st_mtime_ns]
    except (OSError, RuntimeError, ValueError):
        return


class AddedCheck(str):
    """工具轮新增意见。来源在检查处标明，不按提示里的关键词推断。"""


class SureCheck(AddedCheck):
    """对着实物核出来的硬错（回话里写了、实际没交的文件）：有实物为证，宽档也退回，和别的插件的同类并成一组。"""


class NeedsEvidence(AddedCheck):
    """仍是旧接口可用的句子，分类由命中它的检查指定。run 是成员照抄就能补上凭据的那条命令，有它才算成员能改。"""
    def __new__(cls, reason, message, run=''):
        item = super().__new__(cls, message + (f'\n照抄这条命令补上：{run}' if run else ''))
        item.reason, item.run = reason, run
        return item


def unavailable(reason, message):
    """程序自身没核到的项目只进回执，不占成员的退回名额。"""
    if TRACE is not None:
        item = dict(actionable=False, reason=reason, message=message)
        items = TRACE.setdefault('unchecked', [])
        if item not in items:
            items.append(item)


def probe_length(film, probe):
    """一次正常读取，只有失败才重读。成片、口播和所有附件共用这个结果。"""
    for _ in range(2):
        try:
            total, sound = probe(film)
            if total and math.isfinite(total) and total > 0:
                return total, sound
        except (OSError, TypeError, ValueError, OverflowError):
            pass
    duration_unreadable(film)
    return None, None


def duration_unreadable(film):
    unavailable('duration_unreadable', f'「{film.name}」的片长没核，原因是重读一次后仍读不到片长。')


def receipt(messages):
    row = TRACE.copy()
    row.pop('root')
    row['files'] = sorted(row['versions'])
    needs = [dict(actionable=True, reason=s.reason, message=str(s)) for s in messages if isinstance(s, NeedsEvidence)]
    row['unchecked'] = [*row.get('unchecked', []), *needs]
    row['missing'] = [item['message'] for item in row['unchecked']]
    row['state'] = ('没过' if len(messages) > len(needs) else '未核' if row['missing'] else
                    '通过' if row['trigger'] else '不适用')
    row['ended'] = time.time()
    return row


def completed(box):
    # 读的内容、核对的时间和交片记录中的文件名必须来自同一份回执。
    return box_data(box, 'result.json', with_time=True)


def box_data(box, name, *, with_time=False):
    """只读交片目录内指定的普通记录，目录联接或替换中的文件不读。"""
    if name not in ('timeline.json', 'proof.json', 'result.json', 'request.json'):
        raise ValueError
    path = Path(box).absolute() / name
    if name == 'result.json':
        from . import saved_review
        path = saved_review.receipt(path.parent)

    def checked():
        if '..' in path.parts:
            raise ValueError
        for part in reversed(path.parents):
            s = part.lstat()
            if not stat.S_ISDIR(s.st_mode) or getattr(s, 'st_file_attributes', 0) & 0x400:
                raise ValueError
        s = path.lstat()
        if not stat.S_ISREG(s.st_mode) or getattr(s, 'st_file_attributes', 0) & 0x400 or s.st_nlink != 1:
            raise ValueError
        return s

    before = checked()
    if not 0 < before.st_size <= 64 * 1024 ** 2:
        raise ValueError
    with path.open('rb') as stream:
        opened = os.fstat(stream.fileno())
        if opened.st_nlink != 1 or not os.path.samestat(before, opened) or not os.path.samestat(opened, checked()):
            raise ValueError
        data = stream.read(before.st_size + 1)
        after = checked()
        if len(data) != before.st_size or not os.path.samestat(opened, after) or after.st_mtime_ns != before.st_mtime_ns:
            raise ValueError
    doc = json.loads(data.decode('utf-8-sig'))
    if not isinstance(doc, dict):
        raise ValueError
    used(path)
    return (doc, before.st_mtime) if with_time else doc


def read(root, path):
    try:
        if path.resolve().is_relative_to(root.resolve()) and path.is_file() and path.stat().st_size <= 16 * 1024 ** 2:
            content = path.read_text(encoding='utf-8-sig')
            used(path)
            return content
    except (OSError, ValueError, RuntimeError):
        pass
    return ''


def data(root, path):
    try:
        doc = json.loads(read(root, path) or '{}')
        return doc if isinstance(doc, dict) else {}
    except (ValueError, RecursionError):
        return {}


SUB_DIR = '字幕'   # 成片旁边放字幕文件的子文件夹


def subtitle_file(film):
    """字幕烧进了画面的成片，它的 .srt 写在哪：成片所在文件夹的 字幕/ 里，和成片同名（导出/字幕/X_v1.srt）。
    不和成片并排放：PotPlayer、VLC、系统自带的播放器会自动加载同一文件夹里同名的 .srt（VLC 连成片名开头的 X_v1_字幕.srt 也算），
    画面里烧着一套、播放器再叠一套，用户看到两套字幕。字幕/ 不在这几个播放器默认会去找的子文件夹里。"""
    film = Path(film)
    return film.parent / SUB_DIR / f'{film.stem}.srt'


def subtitle_of(film):
    """读一条成片的字幕文件：先找 字幕/ 里的；再找旧版本软件写在成片旁边的同名 .srt。都没有回 字幕/ 里的那个位置（不存在）。"""
    film = Path(film)
    return next((p for p in (subtitle_file(film), film.with_suffix('.srt')) if p.is_file()), subtitle_file(film))


def chars(line):
    """汉字、字母、数字和标点各算一个字，空白不算。"""
    return len(re.sub(r'\s', '', line))


def cues(root, path):
    """只剔掉时间行及以前的序号，纯数字台词也要数。"""
    out = []
    for block in re.split(r'\n\s*\n', read(root, path)):
        _, arrow, tail = block.partition('-->')
        if arrow:
            out.append([x.strip() for x in tail.splitlines()[1:] if x.strip()])
    return out


def longest(subs):
    return max(((chars(line), i, line) for i, cue in enumerate(subs, 1) for line in cue),
               key=lambda row: row[0], default=(0, 0, ''))


def voice(doc):
    """只认一份明确的录音。每段记原声起止、成片起点和倍速。"""
    from . import audible
    spans, sources = [], set()
    for track in doc.get('tracks') or []:
        if track.get('kind') != 'audio' or track.get('muted') or track.get('volume') == 0 or not re.search('口播|配音|旁白|解说|人声|录音', track.get('name') or ''):
            continue
        for c in track.get('clips') or []:
            if c.get('hidden'):
                continue
            try:
                t, end = audible.bounds(c)
                end = audible.voice_end(doc, track, c, t, end)
                if end is None or end <= t:
                    continue
                a, rate, dur = c.get('in', 0), c.get('speed', 1), end - t
            except (ValueError, TypeError, AttributeError, OverflowError):
                return None
            sources.add(c['media'])
            spans.append((a, a + dur * rate, t, rate))
    if len(sources) == 1:
        ordered = sorted(spans, key=lambda x: x[2])
        if any(t+(b-a)/r > nxt[2]+.002 for (a, b, t, r), nxt in zip(ordered, ordered[1:])):
            return None
        return sources.pop(), sorted(spans)


def voice_note(doc):
    from . import audible
    try:
        present, spans, unknown, _ = audible.scan(doc)
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
        return ['', '口播未核。请检查本版时间线的片段区间。']
    lines = []
    if present:
        lines = ['', '## 口播可能出声的区间（按轨道开关和片段推算）']
        lines.extend('- '+audible.interval(a, b) for a, b in spans)
        lines.extend(f'- 未核 {name} {audible.interval(a, b)}，请核音源和效果。' for a, b, name in unknown)
        if not spans and not unknown:
            lines.append('- 没有可出声的口播片段。')
    return lines + retained_note(doc)


def retained_note(doc):
    got = voice(doc)
    if not got:
        if any(t.get('kind') == 'audio' and re.search('口播|配音|旁白|解说|人声|录音', t.get('name') or '')
               for t in doc.get('tracks', [])):
            return ['', '口播删留未核。未找到唯一有效的口播源，请核对音轨开关、音量和原声来源。']
        return []
    source, spans = got
    duration = float(((doc.get('media') or {}).get(source) or {}).get('duration') or 0)
    lines = ['', f'## 口播保留 {len(spans)} 段（{source}，按原录音时间排列）', '']
    end = 0
    for a, b, t, rate in spans:
        if a > end + .001:
            lines.append(f'- 未用原录音 {end:.3f} 到 {a:.3f} 秒。')
        lines.append(f'- 保留原录音 {a:.3f} 到 {b:.3f} 秒，成片从 {t:.3f} 秒开始，{rate:g} 倍速。')
        end = max(end, b)
    if duration > end + .001:
        lines.append(f'- 未用原录音 {end:.3f} 到 {duration:.3f} 秒。')
    return lines


def retained(spans, start, end):
    """只有整段落在同一个片段内才算留着，不能把压气口算成没删。"""
    for a, b, t, rate in spans:
        if a - .001 <= start < end <= b + .001:
            return t + (start - a) / rate


def edit_rows(note, text, got, where):
    source, spans = got
    rows = csv.DictReader(text.splitlines(), delimiter='\t' if note.suffix.lower() == '.tsv' else ',')
    wrong, numbers = [], []
    for row in rows:
        op = row.get('类型') or row.get('操作') or row.get('删留')
        if op not in ('删掉', '删除', '删', '保留', '留'):
            continue
        named = row.get('素材') or row.get('原文件')
        if named and Path(named).name != Path(source).name:
            continue
        try:
            start = float(row.get('原录音起秒') or row.get('原声起秒') or row.get('原始起秒'))
            end = float(row.get('原录音止秒') or row.get('原声止秒') or row.get('原始止秒'))
        except (ValueError, TypeError):
            continue
        if not 0 <= start < end < math.inf:
            continue
        at = retained(spans, start, end)
        if op.startswith('删') and at is not None:
            fact = f'标删，{where}第 {at:.3f} 秒起整段保留'
        elif op.endswith('留') and not any(a < end - .001 and b > start + .001 for a, b, _, _ in spans):
            fact = f'标留，{where}没用这段录音'
        else:
            continue
        numbers.append(str(rows.line_num))
        if len(wrong) < 3:
            wrong.append(f'第 {rows.line_num} 行原录音 {start:.3f} 到 {end:.3f} 秒{fact}')
    if wrong:
        more = '，其余行号为 ' + '、'.join(numbers[3:120]) if len(numbers) > 3 else ''
        if len(numbers) > 120:
            more += ' 等'
        return [f'{note.name} 有 {len(numbers)} 行与{where}不符，' + '，'.join(wrong) + more + '。照这版口播的原录音起止时间重列删留表。']
    return []


def clean(text):
    return re.sub(r'[\W_]', '', text)


def spoken(root, scratch, source):
    """逐词表按原录音路径归属。重说同一句时，单凭引文不能断定是哪一遍。"""
    manifests = [p for p in (root / scratch / 'material').glob('*/manifest.json') if data(root, p).get('source') == source]
    if len(manifests) != 1:
        return {}
    table = read(root, manifests[0].with_name('逐词时间.tsv'))
    sentences = defaultdict(list)
    for row in csv.DictReader(table.splitlines(), delimiter='\t'):
        sentences[row['句']].append((float(row['开始']), float(row['结束']), row['词']))
    times = defaultdict(list)
    for words in sentences.values():
        times[clean(''.join(w for _, _, w in words))].append((words[0][0], words[-1][1]))
    return times


def deletions(text):
    indent = None
    for n, line in enumerate(text.splitlines(), 1):
        depth = len(line) - len(line.lstrip())
        if line.strip() and indent is not None and depth <= indent and not (depth == 0 and line.startswith(('- ', '* '))):
            indent = None
        body = line.lstrip(' \t-*#')
        match = re.match(r'(?:已经|已)?删(?:掉|除)(?:的内容和原因|的内容|的句子|了)?[：:\s]*', body)
        if match:
            indent = depth if not body[match.end():] else None
        elif indent is None:
            continue
        body = re.sub(r'（[^）]*）|\([^)]*\)', '', body)
        for part in re.split('[，。；]', body):
            if re.search('保留|留了|留着|没删|未删|留下|改成', part):
                continue
            for quote in re.finditer(r'[「“"]([^」”"]+)[」”"](?!的?前一遍|前的|之前)', part):
                yield n, quote[1]


def quote_issues(root, scratch, note, text, got, where):
    source, spans = got
    quotes = list(deletions(text))
    if not quotes:
        return []
    times = spoken(root, scratch, source)
    out = []
    for n, quote in quotes:
        found = times.get(clean(quote), [])
        if len(found) == 1:
            a, b = found[0]
            at = retained(spans, a, b)
            if at is not None:
                out.append(f'{note.name} 第 {n} 行把「{quote[:40]}」列为已删，原录音 {a:.3f} 到 {b:.3f} 秒仍在{where}第 {at:.1f} 秒。核对这句的逐词时间，按实际取舍改说明或重新出片。')
    return out[:4]


SUB_COUNT = re.compile(r'(?:字幕(?:文件)?[：:，,\s]*(?:共|有|共计)?\s*(\d+)\s*[句条段]|(\d+)\s*[条句段]字幕)')
MAX_LINE = re.compile(r'字幕(?:每行|单行)?\s*(?:最多|不超过|最长)\s*(\d+)\s*个?字')
DURATION = re.compile(r'(?:^|[\s，,|：:])(?:成片|成品|全片|总)?(?:时长|片长|总长)[：:\s]*(?:(\d+)\s*分\s*)?(\d+(?:\.\d+)?)\s*秒(?!左右|以内|以上|到)')
LOUD = re.compile(r'(?:^|[\s，,|：:])(?:成片|成品|全片)?(?:综合|整体)?响度[：:\s]*(?:整体\s*)?([-−]?\d+(?:\.\d+)?)\s*LUFS', re.I)
SEGMENTS = re.compile(r'(口播|配音|旁白|主轨|画面)(?:轨)?[：:\s]*(?:共|保留|共计|有)?\s*(\d+)\s*段')
OTHER = re.compile(r'原录音|原片|原素材|预处理|修音后|目标|要求|建议|上一版|旧版|计划|希望|每段|片头|片尾')
MEDIA = ('.mp4', '.mov', '.mkv', '.webm', '.m4v', '.wav', '.mp3', '.m4a', '.flac')


def named_rows(text, file):
    """只核明确点名这一版的行，保留说明里的行号。"""
    return '\n'.join(line if file.name in line else '' for line in text.splitlines())


def claims(text):
    for n, raw in enumerate(text.splitlines(), 1):
        row = raw.replace('*', '').replace(chr(96), '').lstrip('- #')
        if row and not OTHER.search(row):
            yield n, row


PASS = re.compile(r'(?:已?通过\s*(\d+)\s*[项条]|(\d+)\s*[项条](?:检查)?(?:都|全|全部|已)?通过|(?:检查|核对)(?:都|全|全部)通过)')
EXACT_LINE = re.compile(r'(?:最长(?:一行|单行)?|最大行长)[：:\s]*(\d+)\s*个?字')


def checked_claims(note, text, gate, films):
    """只用本轮、同一批文件的实查数。跳过项不能算通过。"""
    out, given = [], gate is not None
    gate = gate or {}
    looked = set(str(x).replace('\\', '/') for x in gate.get('looked') or [])
    checks = gate.get('checks') or []
    counts = gate.get('check_counts') or {}
    passed, failed, skipped = [counts.get(k, 0) for k in ('passed', 'failed', 'skipped')]
    for n, row in claims(text):
        m = PASS.search(row)
        if not m or '草稿包' in row or '未通过' in row or '没通过' in row or '不通过' in row:
            continue
        where = f'{note.name} 第 {n} 行「{row}」'
        if (not films or not looked or not counts or passed+failed+skipped == 0 or
                any(x not in looked for x in films) or
                (checks and len(checks) != passed+failed+skipped)):
            out.append(NeedsEvidence('checks_missing', f'未核。{where}没有同版检查记录，请对本版运行 check 后引用实查数。',
                                     KIT + 'check' if given else ''))   # 交片时拿不到这一轮的检查记录，跑了也补不上，就不给命令
            continue
        value = m[1] or m[2]
        if (value and int(value) != passed) or ((not value or re.search('都|全', m[0])) and failed+skipped):
            reasons = '，'.join(f"{c.get('title') or '检查项'}（{c.get('why') or c['state']}）"
                               for c in checks if c.get('state') != 'passed')
            out.append(AddedCheck(f'{where}请改为「{"、".join(sorted(looked))} 实查通过 {passed} 项，查到不对的 {failed} 项，跳过 {skipped} 项。{reasons}」'))
    return out


def subtitle_issues(note, text, subs, subtitle, line_limit):
    out = []
    size, number, line = longest(subs)
    for n, row in claims(text):
        prefix = f'{note.name} 第 {n} 行'
        if ('字幕' in row or '.srt' in row.lower() or '字幕' in note.name) and ('.srt' not in row.lower() or subtitle.name in row):
            limit = line_limit.search(row) or MAX_LINE.search(row)
            exact = EXACT_LINE.search(row)
            explicit_count = SUB_COUNT.search(row)
            count = explicit_count or re.search(r'(?:\.srt|字幕)[^。]{0,50}?[，,：:]\s*(\d+)\s*[句条段]', row, re.I)
            if (limit or exact or count) and (not subs or not all(subs)):
                out.append(NeedsEvidence('subtitles_incomplete', f'未核。{prefix}「{row}」缺同版完整字幕，请补齐本版字幕再核。'))
                continue
            if exact and size != int(exact[1]):
                out.append(AddedCheck(f'{prefix}写「{exact[0]}」，请照 {subtitle.name} 第 {number} 条「{line}」改为最长一行 {size} 字。'))
            elif limit and size > int(limit[1]):
                out.append(f'{prefix}写每行最多 {limit[1]} 字，{subtitle.name} 第 {number} 条「{line}」有 {size} 字。按实际最长行改说明，用户限字时先拆行。')
            if count and int(count[1] or count[2]) != len(subs):
                issue = f'{prefix}写「{count[0]}」，{subtitle.name} 实有 {len(subs)} 条。按交的字幕改条数。'
                out.append(issue if explicit_count else AddedCheck(issue))
    return out


def quantities(note, text, film, total, loud, doc, got):
    out = []
    for n, row in claims(text):
        prefix = f'{note.name} 第 {n} 行'
        if any(ext in row.lower() for ext in MEDIA) and film.name not in row:
            continue
        length = DURATION.search(row)
        if length and not total:
            duration_unreadable(film)
        elif length and total and abs(int(length[1] or 0) * 60 + float(length[2]) - total) > tolerance(length[2]):
            out.append(f'{prefix}写「{length[0].strip()}」，{film.name} 实长 {total:.3f} 秒。按成品改时长。')
        volume = LOUD.search(row)
        if volume and loud is None:
            out.append(NeedsEvidence('loudness_missing', f'未核。{prefix}「{volume[0]}」缺 {film.name} 的同版响度记录，请实测整体响度。'))
        elif volume and loud is not None and abs(float(volume[1].replace('−', '-')) - loud) > tolerance(volume[1]):
            out.append(f'{prefix}写「{volume[0].strip()}」，{film.name} 实测 {loud:g} LUFS。按成品改整体响度。')
        for claim in SEGMENTS.finditer(row):
            if claim[1] in ('主轨', '画面'):
                tracks = [t for t in doc.get('tracks', []) if t.get('kind') == 'video' and not t.get('hidden') and t.get('clips')]
                real = len(tracks[0]['clips']) if len(tracks) == 1 else None
            else:
                real = len(got[1]) if got else None
            if real is None:
                out.append(NeedsEvidence('tracks_missing', f'未核。{prefix}「{claim[0]}」缺 {film.name} 的同版有效轨道，核对出片快照后再填段数。'))
            elif int(claim[2]) != real:
                out.append(f'{prefix}写「{claim[0]}」，{film.name} 出片时间线的{claim[1]}有 {real} 段。按这版改段数。')
    return out


def tolerance(value):
    # 报到整秒允许四舍五入，报到十分之一秒就按十分之一秒算。
    return .5 * 10 ** -len(value.partition('.')[2]) + .000001


def choices(paths, note, text, handed=()):
    """同名清单绑定版本。说明列了多个版本时，先认本次交的主片，不猜最新一份。"""
    named = [p for p in paths if p.name in text]
    prefix = re.fullmatch(r'(.+)[_ -](?:(?:交付|修改|剪辑)说明|剪辑点清单|删留表|清单)', note.stem)
    if prefix:
        paths = [p for p in paths if p.stem == prefix[1]]
    elif named:
        paths = named
    elif paths and any(p.suffix.lower() in text.lower() for p in paths):
        return []   # 说明点的是别的文件
    if len(paths) > 1:
        main = [p for p in paths if p in handed]
        if len(main) == 1:
            return main
        local = [p for p in paths if p.parent == note.parent]
        if len({p.name for p in paths}) == 1 and len(local) == 1:
            return local
    return paths if named or prefix or len({p.stem for p in paths}) == 1 else []


def attachments(root, started):
    for top in ('导出', '交付'):
        if not (root / top).resolve().is_relative_to(root):
            continue
        for path in (root / top).rglob('*'):
            try:
                if path.is_file() and path.stat().st_mtime >= started - 1 and path.resolve().is_relative_to(root):
                    yield path
            except (OSError, RuntimeError):
                continue


def check(work, scratch, started, exports, proof_of, length, loudness, line_limit, gate=None):
    root = Path(work).resolve()
    try:
        files = list(attachments(root, started))
    except (OSError, RuntimeError):
        return []
    media = [p for p in files if p.suffix.lower() in MEDIA]
    srts = [p for p in files if p.suffix.lower() == '.srt']
    handed = set(exports)
    cache = {}
    probed = set(exports)

    def measured(film, need_length):
        if film not in cache:
            if film in exports:
                box, total = exports[film]
            else:
                box, total = proof_of(root, scratch, film, 0)[0], None
            doc, loud = {}, None
            try:
                result, when = completed(box) if box and box.resolve().is_relative_to(root) else ({}, 0)
            except (OSError, ValueError, RecursionError):
                result, when = {}, 0
            if result.get('file') == film.relative_to(root).as_posix() and not result.get('range') and film.stat().st_mtime <= when + 1:
                doc = data(root, box / 'timeline.json')
                loud = loudness(box)
            cache[film] = doc, total, loud
        doc, total, loud = cache[film]
        if need_length and total is None and film not in probed:
            probed.add(film)
            total = probe_length(film, length)[0]
            cache[film] = doc, total, loud
        return doc, total, loud

    out = []
    for note in files:
        table = note.suffix.lower() in ('.csv', '.tsv')
        if not table and not (note.suffix.lower() in ('.md', '.txt') and re.search('说明|报告|清单|剪辑点|实测|交付单', note.stem)):
            continue
        try:
            text = read(root, note)
            if not text:
                continue
            if table:
                header = text.splitlines()[0]
                if '起秒' not in header or '止秒' not in header or not any(k in header for k in ('类型', '操作', '删留')):
                    continue
            if not table and not any(deletions(text)) and not any(
                    any(pattern.search(row) for pattern in (PASS, DURATION, LOUD, SEGMENTS, SUB_COUNT, MAX_LINE, EXACT_LINE, line_limit))
                    or re.search(r'(?:\.srt|字幕)[^。]{0,50}?[，,：:]\s*\d+\s*[句条段]', row, re.I) for _, row in claims(text)):
                continue
            if TRACE is not None:
                TRACE['trigger'].append('核对附件 '+note.name)
            films = choices(media, note, text, handed)
            if not table:
                subtitles = choices(srts, note, text)
                if films and not any(s.name in text for s in subtitles):
                    subtitles = [s for s in subtitles if s.stem in {f.stem for f in films}]
                scope = films or subtitles
                out += checked_claims(note, text, gate, [f.relative_to(root).as_posix() for f in scope])
                if not subtitles:
                    for n, row in claims(text):
                        if ('字幕' in row or '.srt' in row.lower()) and any(rx.search(row) for rx in (SUB_COUNT, line_limit, MAX_LINE, EXACT_LINE)):
                            out.append(NeedsEvidence('subtitles_missing', f'未核。{note.name} 第 {n} 行「{row}」找不到同版字幕，请指明字幕文件名。'))
                if not films:
                    for n, row in claims(text):
                        if DURATION.search(row) or LOUD.search(row) or SEGMENTS.search(row):
                            if not media and not re.search('成片|全片|片长|口播|配音|旁白|画面|响度', row) and not any(ext in row.lower() for ext in MEDIA):
                                unavailable('scope_unclear', f'{note.name} 第 {n} 行没核，无法确认所写时长是否指交付成片。')
                                continue
                            out.append(NeedsEvidence('version_missing', f'未核。{note.name} 第 {n} 行「{row}」找不到同版成片，请指明本版成片文件，按实际时长、响度或段数修改说明。'))
                for srt in subtitles:
                    rows = named_rows(text, srt) if len(subtitles) > 1 else text
                    out += subtitle_issues(note, rows, cues(root, srt), srt, line_limit)
            where, got = '项目时间线', None
            if films:
                versions = []
                for film in films:
                    rows = named_rows(text, film) if len(films) > 1 else text
                    doc, total, loud = measured(film, not table and DURATION.search(rows))
                    spans = voice(doc)
                    versions.append(spans)
                    if not table:
                        out += quantities(note, rows, film, total, loud, doc, spans)
                # 同一版有多种格式时，只有各份快照用的是同一组口播片段，才共用一张删留表。
                if len({f.stem for f in films}) == 1 and all(v == versions[0] for v in versions):
                    got, where = versions[0], f'{films[0].name} 的出片时间线'
            elif table and not media:
                # 只有清单和一集时间线时只说两者矛盾，不能说成听过成品。
                docs = list((root / '时间线').glob('*.json'))
                if len(docs) == 1:
                    got = voice(data(root, docs[0]))
            if got:
                out += edit_rows(note, text, got, where) if table else quote_issues(root, scratch, note, text, got, where)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, csv.Error, OverflowError, RuntimeError):
            out.append(NeedsEvidence('note_invalid', f"未核。请检查 {note.name} 和本版导出记录能否读取。"))
    return list(dict.fromkeys(out))
