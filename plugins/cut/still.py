"""按保存的时间线取图。临时文件不交给项目指定，项目里只落核对图。"""
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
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


def render(work, doc, points, ctx):
    try:
        from PIL import Image
    except ImportError:
        raise Bad('取图未核，请检查软件自带的 Pillow。') from None
    validate(work, doc)
    try:
        app = main.program()
    except Bad:
        raise Bad('找不到剪辑程序，请在软件里打开项目后再取图。') from None
    env = {k: v for k, v in os.environ.items() if k != 'ELECTRON_RUN_AS_NODE'}
    with tempfile.TemporaryDirectory(prefix='cut-still-') as temp:
        box = word_files.root(Path(temp).absolute())
        env['CREATOR_STILL_DIR'] = str(box)
        request = dict(folder=str(work), doc=doc, times=points, film=ctx.get("film"), full=bool(ctx.get('full')))
        with saved_review.pin(box), (box / 'request.json').open('xb') as stream:
            stream.write(json.dumps(request, allow_nan=False).encode())
        stop = ctx.get('stopping')
        deadline = ctx['deadline']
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
        w, h = reply['W'], reply['H']
        if proc.returncode or not 0 < w*h <= (4096*4096 if ctx.get('full') else 4500000) or len(reply['result']) != len(points):   # --save：到 4K 的原尺寸
            raise Bad('画面不完整，请减少取图数量。')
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
        notes.append('后期替换未核，图中使用时间线原素材。')
    return notes


def execute(work, mode, given, options, ctx, expected=None):
    if os.environ.get('CREATOR_CUT_NO_FFMPEG') == '1':
        raise Bad('本次自查已关闭取图。')
    name, doc = snapshot(work, given, expected)
    if mode == 'review':
        from .still_review import review
        result = review(work, name, doc, options, ctx)
        if expected is not None:
            snapshot(work, given, expected)
        return result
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
    return '\n'.join(notes), images


def covered(work, doc, at):
    """这一刻放着的画面，打过码、去过水印的换成遮好的那份：存出去的图不能又露出来。回 (时间线, 带不了的几句话, 带着哪几件)。不改项目里的时间线。"""
    doc, bare, masks = json.loads(json.dumps(doc)), [], []
    for track in doc['tracks']:
        if track['kind'] != 'video' or track.get('hidden'):
            continue
        for c in track['clips']:
            if c.get('hidden') or c.get('solid') or not c.get('media') or not c['start'] <= at < c['start'] + c['duration']:
                continue
            old, inn = c['media'], float(c.get('in', 0) or 0)
            step = 1 / float(((doc.get('media') or {}).get(old) or {}).get('fps') or 25)
            when = inn + (0 if c.get('freeze') else (at - c['start']) * float(c.get('speed', 1) or 1))
            film, there, names, said = masked.dressed(work, old, when, step, '截图')
            if film != old:
                c.update(media=film, freeze=True, **{'in': there})   # 只取这一刻：定在遮好那份的同一帧上
                doc.setdefault('media', {})[film] = dict((doc.get('media') or {}).get(old) or {})
                masks += [x for x in names if x not in masks]
            elif said:
                bare.append(f'{c["id"]} {said}')
    return doc, bare, masks


def keep(work, doc, points, rel, ctx, notes):
    """cut still --save：一秒的整幅画面按画布原尺寸存进 导出/（预览小图不够大时用它，不用另外从原片截、丢了字幕）。不盖已有的文件。"""
    rel = rel.replace('\\', '/').strip()
    if len(points) != 1 or not rel.startswith('导出/') or not rel.lower().endswith('.png') or '..' in rel.split('/'):
        raise Bad('--save 一次存一张：--at 只写一个秒数，存到 导出/名字.png。')
    target = main.inside(work, rel)
    if target.exists():
        raise Bad(f'{rel} 已经有了，换个名字。')
    target.parent.mkdir(parents=True, exist_ok=True)
    doc, bare, masks = covered(work, doc, points[0])
    notes = [*([f'先看这个：{" ".join(bare)}'] if bare else []), *notes, *([f'这一秒做过 {"、".join(masks)}，图里用的是遮好的画面。'] if masks else [])]
    for image, row in render(work, doc, points, dict(ctx, full=True)):
        try:
            with target.open('xb') as stream:
                image.save(stream, format='PNG')
        except BaseException:   # 存到一半（盘满、出错）不留半截文件，下次同名还能存
            target.unlink(missing_ok=True)
            raise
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
        message = f'{SAVE_HINT}\n{message}'   # 放在前面：最后一段照旧是图的位置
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
                                    {'work':folder, 'stopping':cancelled, 'review_spans':spans}, edit['hash'])
    result = dict(message=message, images=images)
    if edit['mode'] == 'review' and code == 0:
        result['spans'] = spans
    return result
