"""剪辑窗口只交接已经保存的那一版。格式和逐帧核对都交给 nleout。"""
import hashlib
import json
import math
import os
import re
import stat
from pathlib import Path

from plugins.nleout import main as nle
from plugins.nleout.mended import unsure


def _registered(root, path, info):
    from plugins.sources.link import config_folder
    try:
        book = root / '.creator' / '外接片源.json'
        if _check(root, book, False).st_size > 8 * 1024 * 1024:
            return False
        rows = json.loads(book.read_text(encoding='utf-8-sig'))['files']
        for row in rows:
            if row.get('how') != 'link' or Path(row['rel']) != path.relative_to(root):
                continue
            src = Path(row['src'])
            if not src.is_absolute():
                return False
            src = src.resolve(strict=True)
            if src.is_relative_to(root) or config_folder(src):
                return False
            return os.path.samestat(info, src.stat())
    except (OSError, KeyError, ValueError, TypeError, AttributeError, RuntimeError):
        pass
    return False


def _plain(path, directory, media_root=None):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and (info.st_nlink == 1 or
                    media_root is not None and _registered(media_root, path, info)))):
        raise ValueError('不支持符号链接和目录联接，请换用实际文件夹或文件。')
    return info


def _check(root, path, directory=True, media=False):
    info = _plain(root, True)
    step = root
    for part in path.relative_to(root).parts:
        step /= part
        info = _plain(step, step != path or directory, root if media else None)
        if step.resolve(strict=True) != step:
            raise ValueError('文件或文件夹路径已经变动，请重新确认位置。')
    return info


def _part(name):
    if (not name or name.startswith('.') or name.endswith((' ', '.'))
            or re.search(r'[\x00-\x1f<>:"/\\|?*]', name)
            or re.fullmatch(r'(?i:con|nul|aux|prn|conin\$|conout\$|(?:com|lpt)[0-9¹²³])', name.split('.')[0].rstrip())):
        raise ValueError('请使用普通文件名，不要带路径或特殊字符。')
    return name


class SavedPlan(nle.Plan):
    def asset(self, rel):
        if rel not in self.media:
            parts = rel.replace('\\', '/').split('/')
            if rel != rel.strip():
                raise ValueError('素材路径开头或结尾有空格，请先去掉空格。')
            try:
                _check(self.work, self.work.joinpath(*map(_part, parts)), False, media=True)
            except FileNotFoundError:
                raise ValueError('项目缺少原素材，先找回原素材再继续。') from None
        media = super().asset(rel)
        if media['path'] is None:
            raise ValueError('项目缺少原素材，先找回原素材再继续。')
        return media


def _render(root, file, expected, only, swap):
    path = root / '时间线' / _part(file.split('/')[1])
    info = _check(root, path, False)
    if info.st_size > 64 * 1024 * 1024:
        raise ValueError('时间线超过了 64 MB 上限，需要精简后再导出。')
    with path.open('rb') as src:
        opened = os.fstat(src.fileno())
        if not os.path.samestat(info, opened) or not os.path.samestat(opened, _check(root, path, False)):
            raise ValueError('磁盘里的文件已变动，请先核对内容。')
        raw = src.read(info.st_size + 1)
    if hashlib.sha1(raw).hexdigest() != expected:
        raise ValueError('磁盘里的文件已变动，请先核对内容。')
    doc = json.loads(raw.decode('utf-8-sig'))
    canvas = doc.get('canvas') if isinstance(doc, dict) else None
    if (not isinstance(canvas, dict) or doc.get('format') != 'creator-timeline'
            or not isinstance(doc.get('tracks'), list)
            or not all(isinstance(canvas.get(k), (int, float)) and math.isfinite(canvas[k]) and canvas[k] > 0
                       for k in ('width', 'height', 'fps'))):
        raise ValueError('时间线或画布信息不完整，请回剪辑页检查。')
    kept = doc
    swap = nle.Swap(doc, swap if isinstance(swap, dict) else None)   # 后期页处理好的画面换上以后的那一份（主进程照同一个指纹算的）
    doc = swap.doc
    plan = SavedPlan(root, doc)
    if not plan.tracks:
        raise ValueError('这条时间线里没有视频或音频片段，还不能生成工程。')
    if why := unsure(root, kept):   # 时刻往回跳过的 ts、mpg，用到说不准的那一截：和出片一样不放行。项目没用过后期的，前面那一道（mended-out.cjs 的 forWindow）不查
        raise ValueError(why)
    stem = _part(nle.safe_name(path.stem))
    name = str(doc.get('name') or stem)
    files = {}
    for fmt, render, check in [('otio', nle.otio, nle.check_otio), ('fcpxml', nle.fcpxml, nle.check_fcpxml)]:
        if only is None or only == fmt:
            text = render(plan, name)
            if check(text, plan):
                raise ValueError('内容核对不一致，这次没有写出文件。')
            files[f'{stem}.{fmt}'] = text
    guide = nle.howto(stem, list(files), plan, swap)
    for i, (label, rows) in enumerate(plan.srts, 1):
        files[f'{stem}_{i}_{nle.safe_name(label)}.srt'] = nle.srt(rows)
    notes = ''
    if plan.srts:
        notes += f'导出完成。已生成{len(plan.srts)}份 SRT 字幕，需在剪辑软件另行导入。'
    if plan.unseen:   # 和 nleout 回话里的是同一句。这几句直接连着显示，不带换行
        notes += '隐藏的文字轨没放进去：' + '、'.join(f'「{n}」' for n in plan.unseen) + '。要带上，先在时间线上显示出来再导出一次。'
    if plan.dropped:
        notes += '导入其他剪辑软件后请检查这些变化：' + '，'.join(f'{k}{v}处' for k, v in plan.dropped.items()) + '。'
    files[nle.KEEP_DOC] = (guide + '\n工程不保留定格、变速、倒放、转场、关键帧、裁剪、蒙版、镜像、位置、缩放、旋转、'
                           '透明度、调色、淡入淡出、纯色片段、' + ('分组和文字样式。' if swap.swapped else '分组、文字样式和预览里的后期效果。') +
                           'OTIO 只在附加信息里记录音量。\n')
    return stem, files, notes


def _reserve(root, stem):
    parent = root
    for part in ('导出', '剪辑软件工程'):
        _check(root, parent)
        parent /= part
        try:
            parent.mkdir()
        except FileExistsError:
            pass
        _check(root, parent)
    for i in range(1, 1001):
        dest = parent / (stem if i == 1 else f'{stem} ({i})')
        _check(root, parent)
        try:
            dest.mkdir()
        except FileExistsError:
            _check(root, dest)
            continue
        _check(root, dest)
        return dest
    raise ValueError('同名工程文件夹太多，先整理导出目录再试。')


def handoff(folder, file, expected, only, swap=None):
    if (not isinstance(file, str) or not re.fullmatch(r'时间线/[^/]+\.json', file, re.I)
            or not isinstance(expected, str) or not re.fullmatch('[a-f0-9]{40}', expected)
            or only not in (None, 'otio', 'fcpxml')):
        raise ValueError('请选好已保存的一集和支持的工程格式。')
    root = Path(folder)
    if not root.is_absolute() or '..' in root.parts:
        raise ValueError('请先选择一个项目。')
    for parent in reversed(root.parents):
        _plain(parent, True)
    _plain(root, True)
    root = root.resolve(strict=True)
    try:
        stem, files, notes = _render(root, file, expected, only, swap)
    except nle.Bad as error:
        raise ValueError(str(error)) from None
    except (OSError, ArithmeticError, TypeError, AttributeError, RecursionError, json.JSONDecodeError):
        raise ValueError('读不到这一集的内容，请检查时间线和素材。') from None
    try:
        dest = _reserve(root, stem)
    except OSError:
        raise ValueError('创建工程文件夹失败，请检查导出目录。') from None
    rel = dest.relative_to(root).as_posix()
    try:
        for filename, text in files.items():
            target = dest / _part(filename)
            _check(root, dest)
            with target.open('xb') as stream:
                if not os.path.samestat(os.fstat(stream.fileno()), _check(root, target, False)):
                    raise ValueError('工程文件变了。')
                stream.write(text.encode('utf-8'))
    except (OSError, ValueError):
        raise ValueError(f'文件没写完，不要使用{rel}里的文件，重新生成会新建文件夹。') from None
    return dict(folder=rel, files=list(files), notes=notes)   # 同一集以前导的几份有没有没遮好的，窗口另外来问（bridge.py 的 cutEarlier）：要整份读素材，不在这里等
