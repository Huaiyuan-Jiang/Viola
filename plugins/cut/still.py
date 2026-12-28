"""按保存的时间线取图。临时文件不交给项目指定，项目里只落核对图。"""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

from . import history, main, masked, ops, saved_review, word_files
from .main import Bad

USAGE = {
    'review': 'cut review 集名 --since 版本号 [--page 页码] 并排看改动，版本号用 cut history list 集名 查。',
    'peek': 'cut peek 集名 --at 3,9,15.5 [--from-film 成片] 核对片段号、素材名和素材秒。',
    'still': 'cut still 集名 --at 0,1.5 按时间线秒看画面，不出视频；cut still 集名 --at 3 --save 导出/名字.png 把这一秒的整幅画面按画布原尺寸存成图交给用户。',
}
LIMIT = 24
SAVE_HINT = ('这几张是给你看画面的预览小图。用户要某一秒的截图时，用 cut still 集名 --at 秒 --save 导出/名字.png 存一张画布原尺寸的整幅画面'
             '（字幕、调色、叠的画面都在），不用自己写程序截图。')


def total(doc):
    return max((c['start'] + c['duration'] for t in doc['tracks']
                for c in t['clips'] if not c.get('hidden')), default=0)


def cell(doc, at):
    """问第 at 秒，剪辑程序渲的是时间线上的哪一格：退到不晚于它的整格，回那一格的秒数。和 shell/cut/still.cjs 的 samples、export.cjs 的 rational 同一个算法。"""
    fps = (doc.get('canvas') or {}).get('fps')
    fps = min(120., max(1., fps if type(fps) in (int, float) and math.isfinite(fps) else 30.))
    whole = math.floor(fps + .5)
    if whole >= 10 and abs(fps - whole) > .002 and abs(fps - whole * 1000 / 1001) < .002:
        num, den = whole * 1000, 1001
    else:
        num, den = (whole, 1) if abs(fps - whole) < 1e-6 else (math.floor(fps * 1000 + .5), 1000)
    last = math.floor(total(doc) * num / den + .5) - 1
    return max(0, min(last, math.floor(at * num / den + 1e-8))) * den / num


def times(value, length):
    parts = value.replace('，', ',').split(',')
    errors, result = [], []
    if len(parts) > LIMIT:
        raise Bad(f'一次最多取 {LIMIT} 格，请分批取图。')
    for i, part in enumerate(parts, 1):
        try:
            at = float(part)
        except ValueError:
            at = math.nan
        if not 0 <= at < length:
            errors.append(f'第 {i} 格给了 {part!r}')
        else:
            result.append(at)
    if errors:
        raise Bad('，'.join(errors) + f'。总长 {length:.9g} 秒，秒数须从 0 开始且小于总长。')
    return result


def snapshot(work, given, expected=None):
    name, rel, path = history._episode(work, given)
    raw = word_files.read(work, rel, history.LIMIT)
    if expected is not None and (rel != given or hashlib.sha1(raw).hexdigest() != expected):
        raise Bad('时间线已变，请重新打开这一集。')
    return name, ops.load_doc(path, rel, raw=raw)


def validate(work, doc):
    errors, seen = [], set()
    for track in doc['tracks']:
        for c in track['clips']:
            if c['id'] in seen or c['start'] < 0 or c['duration'] <= 0:
                errors.append(f'{c["id"]} 的编号须唯一，起点不能为负，时长须大于零')
            seen.add(c['id'])
            if track['kind'] != 'video' or track.get('hidden') or c.get('hidden'):
                continue
            if c.get('reverse') or c.get('pending_reverse'):
                errors.append(f'{c["id"]} 倒放未核，请改看成片')
            if c.get('media'):
                try:
                    word_files.checked(work, c['media'], names=True)
                except (Bad, OSError):
                    errors.append(f'{c["id"]} 的 {c["media"]} 缺失或含链接，请换成项目内独立文件')
    if errors:
        raise Bad('。'.join(errors) + '。')


def ask_editor(box, request, ctx):
    """读打码的终点和取图都走剪辑程序自己的入口。两步共用这次取图的时间上限和停止请求。"""
    try:
        app = main.program()
    except Bad:
        raise Bad('找不到剪辑程序，请在软件里打开项目后再取图。') from None
    env = {k: v for k, v in os.environ.items() if k != 'ELECTRON_RUN_AS_NODE'}
    env['CREATOR_STILL_DIR'] = str(box)
    with saved_review.pin(box), (box / 'request.json').open('xb') as stream:
        stream.write(json.dumps(request, allow_nan=False).encode())
    stop = ctx.get('stopping')
    deadline = ctx.get('deadline', time.monotonic() + 60)
    if time.monotonic() >= deadline or (stop and stop()):
        raise Bad('取图已停止或超时，请减少取图数量。')
    proc = subprocess.Popen([*app, '--creator-cut-still'], cwd=box, env=env, creationflags=main.HIDE,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        while proc.poll() is None:
            if time.monotonic() >= deadline or (stop and stop()):
                raise Bad('取图已停止或超时，请减少取图数量。')
            time.sleep(.05)
    finally:
        if proc.poll() is None:
            (box / 'stop').touch(exist_ok=False)
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    reply = json.loads(word_files.read(box, 'response.json', 2 << 20))
    if reply.get('error'):
        raise Bad(str(reply['error']))
    if proc.returncode:
        raise Bad('画面不完整，请减少取图数量。')
    return reply


def render(work, doc, points, ctx):
    try:
        from PIL import Image
    except ImportError:
        raise Bad('取图未核，请检查软件自带的 Pillow。') from None
    if points and (Path(work) / masked.HOME).is_dir():
        # 多个时刻的遮挡可以不同，不能把第一格的冻结画面套给后面的格子。
        if len(points) > 1:
            for point in points:
                yield from render(work, doc, [point], ctx)
            return
        if ctx.get('film'):
            src = ctx['film']
            for now, long, _, _ in showing(work, src['rel'], max(0., points[0] - src.get('offset', 0)), .001):
                film, at, names = masked.safe(work, src['rel'], now, long, '成片截图', Bad)
                if names:
                    ctx = dict(ctx, film=dict(rel=film, offset=src.get('offset', 0) + now - at))
                    break
        else:
            doc, bare, _ = covered(work, doc, points[0], ctx=ctx)
            told = ctx.get('told', [])
            told += [x for x in bare if x not in told]
    validate(work, doc)
    with tempfile.TemporaryDirectory(prefix='cut-still-') as temp:
        box = word_files.root(Path(os.path.realpath(temp) if sys.platform == 'darwin' else temp).absolute())   # 苹果的临时文件夹在 /var 底下，/var 本身是个链接，下面逐层核对时会被当成链接拒掉
        request = dict(folder=str(work), doc=doc, times=points, film=ctx.get('film'), full=bool(ctx.get('full')))
        reply = ask_editor(box, request, ctx)
        w, h = reply['W'], reply['H']
        if not 0 < w*h <= (4096*4096 if ctx.get('full') else 4500000) or len(reply['result']) != len(points):   # --save：到 4K 的原尺寸
            raise Bad('画面不完整，请减少取图数量。')
        if (Path(work) / masked.HOME).is_dir():   # 上面是照算出来的那一格核的。真渲出来的要是另一格，图不交出去
            src, row = ctx.get('film'), reply['result'][0]
            if src:
                off = masked.safe(work, src['rel'], max(0., row['film']) + .0005, .001, '成片截图', Bad)[2]
            else:   # shown 是这一层真正解出来的是素材第几秒的那一帧。它要是在码里，放的又是没遮过的原片，就是放错了
                off = abs(row['time'] - cell(doc, points[0])) > 1e-6 or any(
                    masked.safe(work, x['media'], max(0., x['shown']) + .0005, .001, '截图', Bad, [])[2] for x in row.get('layers') or () if x.get('shown') is not None)
            if off:
                raise Bad('渲出来的那一格和查过遮挡的那一格对不上，图没有交出来。请换一个秒数再取。')
        for i, row in enumerate(reply['result']):
            raw = word_files.read(box, f'{i}.rgb', w*h*3)
            yield Image.frombytes('RGB', (w,h), raw), row


def output(work):
    directory = work
    key = uuid.uuid4().hex
    for part in ('.creator', 'scratch', 'stills', key):
        with saved_review.pin(directory):
            directory = directory / part
            directory.mkdir(exist_ok=part != key)
            word_files.checked(work, directory.relative_to(work), True)
    return directory


def save(work, directory, index, image):
    file = directory / f'{index:02}.png'
    with saved_review.pin(directory), file.open('xb') as stream:
        image.save(stream, format='PNG')
    return file.relative_to(work).as_posix()


def warnings(work, doc, name=None):
    notes = []
    if any(c.get('transition') for t in doc['tracks'] for c in t['clips']):
        if name:   # 被上层整个盖住、成片里看不到的转场照摆法算得出，先说
            from . import seam_cover
            try:
                notes += seam_cover.lines(work, doc, name)
            except Exception:   # noqa: BLE001  提醒是附加的，算不出不挡取图
                pass
        notes.append('跨段转场未核，请复查切点两侧。')
    try:
        word_files.checked(work, '后期', True)
    except FileNotFoundError:
        pass
    else:
        notes.append('请核对截图里的后期效果。')
    return notes


def execute(work, mode, given, options, ctx, expected=None):
    if os.environ.get('CREATOR_CUT_NO_FFMPEG') == '1':
        raise Bad('本次自查已关闭取图。')
    name, doc = snapshot(work, given, expected)
    told = []   # 图里用到的遮挡有没做满的、软件检查没过的，放在回话第一句
    ctx = dict(ctx, told=told)
    if mode == 'review':
        from .still_review import review
        message, *rest = review(work, name, doc, options, ctx)
        if expected is not None:
            snapshot(work, given, expected)
        return (first_say(told, ctx) + message, *rest)
    points = times(options['--at'], total(doc))
    notes = warnings(work, doc, name)
    if options.get('--save'):
        return keep(work, doc, points, options['--save'], ctx, notes)
    if mode == 'peek':
        from .still_sheet import peek
        images = peek(work, name, doc, points, options, ctx, notes)
    else:
        images = []
        for i, (image, row) in enumerate(render(work, doc, points, ctx), 1):
            if not images:
                folder = output(work)
            rel = save(work, folder, i, image)
            images.append(rel)
            notes.append(f'第 {i} 格，时间线 {row["time"]:.9g} 秒，{rel}')
    if not images:
        raise Bad('没有取到画面，请检查时间线。')
    if expected is not None:
        snapshot(work, given, expected)
    return first_say(told, ctx) + '\n'.join(notes), images


def first_say(told, ctx):
    """遮挡没做好的那一句。剪辑页里是用户自己在看（ctx 带 plain），不说命令和编号。"""
    if not told:
        return ''
    if ctx.get('plain'):
        return '先看这个：这里有遮挡当时没做好，图里可能看得见本来要遮的地方，请先到后期页看一眼。\n'
    return f'先看这个：{" ".join(told)}\n'


def visible(track, at):
    """和导出相同，接缝两侧各借半段转场。按较宽的范围查，非叠化也宁可多查一次。"""
    clips = track['clips']
    for i, clip in enumerate(clips):
        if clip.get('hidden') or clip.get('solid') or not clip.get('media'):
            continue
        first, last = clip['start'], clip['start'] + clip['duration']
        def extra(a, b):
            if abs(a['start'] + a['duration'] - b['start']) > .001:
                return 0.
            return min(float((a.get('transition') or {}).get('duration') or 0), a['duration'], b['duration']) / 2
        left = extra(clips[i-1], clip) if i else 0.
        right = extra(clip, clips[i+1]) if i+1 < len(clips) else 0.
        if first - left - 1.1e-6 <= at < last + right - .9e-6:   # 从哪一格起露面，界线和导出的 trackSlots 一样，正好压在线上的两边都查
            offset = 0 if clip.get('freeze') else (at - first) * float(clip.get('speed') or 1)
            yield clip, max(0., float(clip.get('in') or 0) + offset)


def showing(work, rel, at, step):
    """素材第 at 秒屏幕上放着的是哪一帧，遮挡要照哪几刻核：[(哪一刻, 核多长, 那一帧从第几秒开始放, 放多久)]。
    画面停住好几秒的，码可能只打在其中一截，所以它开始放的那一刻、问的那一刻都核。下一帧离得不到一毫秒的，导出会照素材的时间单位多容一点，说不准取哪一帧，两帧都核。
    图片、读不出帧的，帧的起点回 None，先照问的那一刻核。"""
    from .smooth_cmd import measured
    rows = []
    for back in (2, 15, 60, at) if ops.media_kind(rel) == 'video' else ():
        rows = measured(Path(work) / rel, at - back, at + 3)
        if at <= back or rows and rows[0] <= at:
            break
    if not rows:
        return [(at, step, None, step)]
    out = []
    for first in sorted({max((t for t in rows if t <= at + near), default=rows[0]) for near in (1e-6, .0011)}):
        after = min((t for t in rows if t > first), default=max(at, first) + 3)
        asked = min(at, after - .0015)
        out += [(now, .001, first, max(.001, after - first - .0005)) for now in ([asked] if asked > first + .0005 else []) + [first + .0005]]
    return out


def tail_spot(work, c, when, first, ctx):
    """这一帧开始显示后才打的码，查帧的起点和截图时刻都可能查不到。请预览算它真正盖到哪一刻。
    这里仅筛出可能停住的画面和定格。选中后仍要经 masked.safe 核对文件和遮挡，不能直接拿成片。"""
    media, freeze = c['media'], bool(c.get('freeze'))
    spans = []
    for m in masked._masks(work):
        spec, root = m['spec'], m['root']
        end = root['hi']
        if m['auto'] or not root['exact'] or when < end - 5e-6:
            continue
        if first is not None and first >= end and not (freeze and when < end + .006002):
            continue
        if not masked._same(work, dict(file=media, sha='', size=0, quick=''), root):
            continue
        original = spec.get('carried') or {}
        if not isinstance(original.get('range'), dict) or not isinstance(original.get('source'), dict):
            original = spec
        # 只传算时间用的记录。接着另一件做的，原片里的头尾已经由 _roots 换算过。
        spans.append(dict(end=end, fd=float(spec['range']['frame_dur']), note=spec.get('note', ''),
                          source={k: original['source'].get(k) for k in ('start', 'duration')}, range=original['range']))
    if not spans:
        return None
    with tempfile.TemporaryDirectory(prefix='cut-still-') as temp:
        box = word_files.root(Path(temp).absolute())
        reply = ask_editor(box, dict(folder=str(work), media=media, freeze=freeze, maskEnds=spans), ctx or {})
    ends = reply['ends']
    if len(ends) != len(spans) or not all(math.isfinite(x) for x in ends):
        raise Bad('画面不完整，请减少取图数量。')
    for span, limit in zip(spans, ends):
        if when < limit:
            return max(0., span['end'] - span['fd'] / 2), min(.001, span['fd'] / 4)
    return None


def edges(c, when):
    """这一刻落在片段头尾那几毫秒里，或者是转场往外借出去的：成片里停着的是码过的第一格、最后一格（shell/cut/model.js 的 useMended），所以还要照头尾那一刻核。
    回 [(照素材哪一刻核, 换成遮好的那份以后往回挪多少秒)]。结尾写到毫秒的让 1 毫秒，写两位小数的让 6 毫秒，打码的命令就是这样往里让的。"""
    begin = float(c.get('in') or 0)
    end = begin + (0 if c.get('freeze') else c['duration'] * float(c.get('speed') or 1))
    out = []
    if not c.get('freeze') and when > end - .006002:
        out += [(max(0., end - less), 0.) for less in (.001002, .006002)]
    if when < begin + .001002:
        out.append((begin + (.002 if c.get('freeze') else .001002), max(0., begin - when)))
    return out


def covered(work, doc, at, pieces=None, ctx=None):
    """这一刻放着的画面，打过码、去过水印的换成遮好的那份：存出去的图不能又露出来。照真正渲出来的那一格核，不照问的那一刻。
    回 (时间线, 带不了的几句话, 带着哪几件)。不改项目里的时间线。"""
    doc, bare, masks = json.loads(json.dumps(doc)), [], []
    at = cell(doc, at)
    for track in doc['tracks']:
        if track['kind'] != 'video' or track.get('hidden'):
            continue
        for c, when in [*visible(track, at)]:
            old = c['media']
            step = 1 / float(((doc.get('media') or {}).get(old) or {}).get('fps') or 25)
            shown = showing(work, old, when, step)
            for now, span, first, long in shown:
                told = []
                film, there, names = masked.safe(work, old, now, span, '截图', Bad, told)
                bare += [x for x in told if x not in bare]
                if names:
                    break
            if not names and ops.media_kind(old) == 'video':
                # 帧时间读不到时也请剪辑程序查，不能把问的那一刻当成换了画面。
                tail = tail_spot(work, c, when, shown[0][2], ctx)
                if tail is not None:
                    told = []
                    film, there, names = masked.safe(work, old, *tail, '截图', Bad, told)
                    if not names or film == old:
                        raise Bad('渲出来的那一格和查过遮挡的那一格对不上，图没有交出来。请换一个秒数再取。')
                    bare += [x for x in told if x not in bare]
            for spot, back in edges(c, when) if not names else ():
                for now, span, *_ in showing(work, old, spot, step):
                    told = []
                    film, there, names = masked.safe(work, old, now, span, '截图', Bad, told)
                    if names:
                        bare += [x for x in told if x not in bare]
                        there = max(0., there - back)
                        break
                if names:
                    break
            if pieces is not None:   # 来历记渲出来的那一帧：没遮过的原片记它从头到尾放着的那几秒，以后码打在哪一截都认得出
                pieces.append(dict(file=film, at=0, long=1, speed=1, whole=True, seconds=step if names else long, **{'from': there if names else when if first is None else first}))
            if film != old:
                c.update(media=film, freeze=True, **{'in': there})   # 只取这一刻：定在遮好那份的同一帧上
                doc.setdefault('media', {})[film] = dict((doc.get('media') or {}).get(old) or {})
                masks += [x for x in names if x not in masks]
    return doc, bare, masks


def publish_new(draft, target):
    """Windows 同卷改名遇到重名会失败，移动盘也能用。"""
    if os.name == 'nt':
        draft.rename(target)
        return
    try:
        os.link(draft, target)
    except FileExistsError:
        raise
    except OSError:
        import shutil
        with draft.open('rb') as src, target.open('xb') as dest:
            shutil.copyfileobj(src, dest)
    draft.unlink()


def keep(work, doc, points, rel, ctx, notes):
    """cut still --save：一秒的整幅画面按画布原尺寸存进 导出/（预览小图不够大时用它，不用另外从原片截、丢了字幕）。不盖已有的文件。"""
    rel = rel.replace('\\', '/').strip()
    if len(points) != 1 or not rel.startswith('导出/') or not rel.lower().endswith('.png') or '..' in rel.split('/'):
        raise Bad('--save 一次存一张：--at 只写一个秒数，存到 导出/名字.png。')
    target = main.inside(work, rel)
    if target.exists():
        raise Bad(f'{rel} 已经有了，换个名字。')
    target.parent.mkdir(parents=True, exist_ok=True)
    pieces = []
    doc, bare, masks = covered(work, doc, points[0], pieces, ctx)
    notes = [*([f'先看这个：{" ".join(bare)}'] if bare else []), *notes, *([f'这一秒做过 {"、".join(masks)}，图里用的是遮好的画面。'] if masks else [])]
    for image, row in render(work, doc, points, dict(ctx, full=True)):
        draft = target.with_name('.' + uuid.uuid4().hex + '.tmp')
        try:
            with draft.open('xb') as stream:
                image.save(stream, format='PNG')
            try:
                if pieces:
                    masked.note_from(work, draft.relative_to(work).as_posix(), pieces, '截图')
                publish_new(draft, target)   # 名字被别人抢先占了就失败，不盖
            except FileExistsError:
                raise Bad(f'{rel} 已经有了，换个名字。') from None
            except OSError as exc:
                raise Bad('截图或来历未能保存，请检查同名文件和目录权限。') from exc
        finally:   # 存到一半（盘满、出错）不留半截文件，下次同名还能存
            draft.unlink(missing_ok=True)
        from . import unmade
        left = unmade.still(work, doc, points[0], rel, ' '.join(bare), sources=pieces)
        notes = [*([f'先看这个：{chr(10).join(left)}{unmade.tail(left)}'] if left else []), *notes]
        notes.append(f'存好了：{rel}（{image.width}×{image.height}，时间线第 {row["time"]:.9g} 秒的整幅画面）')
        return '\n'.join(notes), [rel]
    raise Bad('没有取到画面，请检查时间线。')


def request(mode, given, options, ctx, expected=None):
    try:
        work = word_files.root(Path(ctx['work']).absolute())
        limit = main.wait_limit(ctx)
        return (*execute(work, mode, given, options, dict(ctx, deadline=time.monotonic()+limit), expected), 0)
    except Bad as e:
        reason = str(e)
    except ImportError:
        reason = '缺少取图组件，请检查软件自带的 Python 和 Pillow。'
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        reason = '无法读取完整画面，请检查时间线、文件权限和剪辑程序。'
    return f'未核。{reason}\n{USAGE[mode]}', [], 1


def command(args, ctx):
    mode = args[0]
    if any(v in ('-h','--help') for v in args[1:]) or args[1:] == ['help']:
        return USAGE[mode], 0
    options = {}
    if mode == 'review':
        if len(args) >= 3 and args[2].startswith('--since='):
            args = [*args[:2],'--since',args[2][8:],*args[3:]]
        if len(args) == 6 and args[4] == '--page':
            options['--page'] = args[5]
            args = args[:4]
        if len(args) != 4 or args[2] != '--since':
            return f'未核。对照版本不能同时写审片结论。{USAGE[mode]}', 1
        message, _, code = request(mode, args[1], {'--since':args[3], **options}, ctx)
        return message, code
    if mode == 'peek' and len(args) == 6 and '--from-film' in args[2::2]:
        i = args.index('--from-film', 2)
        options['--from-film'] = args[i+1]
        args = args[:i] + args[i+2:]
    if mode == 'still' and len(args) == 6 and args[4] == '--save':
        options['--save'] = args[5]
        args = args[:4]
    if len(args) != 4 or args[2] != '--at':
        return f'未核。请检查参数。{USAGE[mode]}', 1
    message, _, code = request(mode, args[1], {'--at':args[3], **options}, ctx)
    if mode == 'still' and code == 0 and '--save' not in options:   # the preview is small: say how to save a full-size one
        warn, rest = message.split('\n', 1) if message.startswith('先看这个：') else ('', message)
        message = '\n'.join(x for x in (warn, SAVE_HINT, rest) if x)   # 放在前面：最后一段照旧是图的位置
    return message, code


def window(folder, edit, cancelled=None):
    keys = {'style','file','hash','mode','at'}
    if edit.get('mode') == 'peek' and 'film' in edit:
        keys.add('film')
    if edit.get('mode') == 'review' and 'page' in edit:
        keys.add('page')
    if (set(edit) != keys or not isinstance(edit.get('mode'), str) or edit.get('mode') not in USAGE
            or not all(isinstance(v,str) and 0 < len(v) <= 1024 for v in edit.values())):
        return dict(message='未核。请重新选择已保存的时间线和秒数。')
    options = {'--at':edit['at']}
    if edit['mode'] == 'review':
        options = {'--since':edit['at'], '--page':edit.get('page','1')}
    if 'film' in edit:
        options['--from-film'] = edit['film']
    spans = []
    message, images, code = request(edit['mode'], edit['file'], options,
                                    {'work':folder, 'stopping':cancelled, 'review_spans':spans, 'plain':True}, edit['hash'])
    result = dict(message=message, images=images)
    if edit['mode'] == 'review' and code == 0:
        result['spans'] = spans
    return result
