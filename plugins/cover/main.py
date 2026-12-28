"""cover：做横竖视频封面、套透明模板、管理文字样式、检查封面合规。"""
import argparse
import copy
import json
import math
import os
import re
import sys
from pathlib import Path

from .common import (
    VIDEO_EXTS,
    Bad,
    check_not_psd,
    clean_stem,
    inside,
    kept,
    new_file as _new_file,
    out_dir_inside,
    parse_sizes,
    parse_subject,
    parse_time_sec,
    project_fonts,
)
from . import clock, masked, poster, handover, traced
from .inspect import face_requested, inspect_cover, record_layout, context_args, context_source, context_sheet, saved_context
from .render import (
    visible_rgb,
    check_template,
    protected_areas,
    reserve_title,
    _hits,
    _lanczos,
    compose_template,
    draw_title,
    fit_background,
    need_pil,
    open_image,
    parse_highlight_items,
    save_cover,
)
from .styles import apply_pos_override, parse_len, PRESET_ALIASES, PRESET_DESC, PRESETS, find_project_style, load_style
from .video import extract_frame, probe_video, timed_frame

# 照抄改字就能用的两条
EXAMPLES = ('横版：cover make 素材/片段.mp4 "第一次上台\\n她紧张到忘词" --at 12.5 --sizes 1300x731 --highlight 忘词 --pos 下 --style gold --out 封面/横版_v1.jpg\n'
            '竖版：cover make 素材/海报.png "一个人的旅行" --sizes 1080x1440 --highlight 旅行:#ff3b30 --subject 0.3,0.1,0.4,0.6 --pos 上 --style white --out 封面/竖版_v1.jpg')

HELP = '''cover：做横竖视频封面、套透明模板、改文字样式、检查封面图。
- cover base 图片 --size 1300x731,1080x1440
  给封面选底图时按主体裁横竖版，标出疑似气泡和拟声字，列出留给标题的位置。
- cover make 底图或视频 "标题" [--variants 3] [--min-px 48] [--at 秒|--frame 帧号] [--highlight 强调词] [--sizes 1300x731,1080x1440] [--fit crop|blur] [--subject 框] [--style 样式] [--format png|jpg] [--max-kb KB] [--out 输出]
  按多种尺寸做封面，不变形裁切或模糊衬底，支持多行标题、局部字色强调、自动换行缩小和体积上限控制。
- cover template 模板.png 底图或视频 ["标题"] [--at 秒|--frame 帧号] [--highlight 强调词] [--sizes ...] [--fit crop|blur] [--subject 框] [--style 样式] [--format png|jpg] [--max-kb KB] [--out 输出]
  把底图放在透明区域模板下方、模板盖在上面，再写标题字。遇到 PSD 会提示先导出成 PNG。
- cover style [list|show|init] [样式名或文件] [--out 封面样式.json]
  查看内置样式（gold、white、bar）、检查项目样式与字体，或生成可修改的样式文件。
- cover check 封面图 [--expect-size 宽x高] [--expect-ratio 宽:高] [--max-kb KB] [--text-box x,y,w,h] [--require-face] [--video 成片]
  检查封面图的尺寸、比例、文件大小、文字是否出画面或贴边太近，以及字和底的对比度。
- cover poster 内容.json --out 交付/海报名
  按文字和图片数量排 A4 海报，生成打印图、PDF 和核对小图。用 cover poster --help 看字段。
- cover probe 参考图
  量参考图（海报、封面、定稿）的版式：底色、从上到下几块内容各在哪、主色、用色、四边留白，都按百分比给，照着排，不用自己写脚本量像素。
只敲 cover 子命令 可以看各条的详细用法。

照抄改字就能用的两条（标题里写 \\n 换行；--highlight 写要强调的字，可以加 :#ff3b30 指定颜色，几个词用逗号隔开；--pos 写 上、下、左上、右下 或 top、bottom-left 这类；--subject 写主体在画面里的框 x,y,w,h，像素或 0 到 1 的比例，标题会躲开它；--style 写 gold、white、bar）：
'''+ EXAMPLES

USAGE = {
    'base': 'cover base 图片 --size 1300x731,1080x1440 [--subject 人脸|最大物体|x,y,w,h] [--clean 气泡,拟声字,白边] [--out 底图目录]',
    'make': 'cover make 底图或视频 "标题" [--variants 3] [--min-px 48] [--original 原图 --region x,y,w,h --before 前格 --after 后格 --script 原稿 --lines 1..2] [--at 秒|--frame 帧号] [--highlight 强调词] [--sizes 1300x731,1080x1440] [--fit crop|blur] [--subject 框] [--style 样式] [--font 字体] [--pos 位置] [--format png|jpg] [--max-kb KB] [--out 输出]',
    'template': 'cover template 模板.png 底图或视频 ["标题"] [--at 秒|--frame 帧号] [--highlight 强调词] [--sizes 宽x高] [--fit crop|blur] [--subject 框] [--style 样式] [--font 字体] [--pos 位置] [--format png|jpg] [--max-kb KB] [--out 输出]',
    'style': 'cover style [list|show [样式名或文件]|init [gold|white|bar] [--out 封面样式.json] [--force]]',
    'check': 'cover check 封面图 [--original 原图 --region x,y,w,h --before 前格 --after 后格 --script 原稿 --lines 1..2] [--expect-size 宽x高] [--expect-ratio 宽:高] [--max-kb KB] [--text-box x,y,w,h] [--require-face] [--video 成片]',
    'probe': 'cover probe 参考图',
    'poster': poster.USAGE + '。' + poster.FIELDS,
}


class Parser(argparse.ArgumentParser):
    def __init__(self, subcmd, *args, **kwargs):
        self._subcmd = subcmd
        super().__init__(*args, **kwargs)

    def error(self, message):
        raise Bad(f'参数写法不对（{message}）。用法：{USAGE[self._subcmd]}' + (f'\n例：\n{EXAMPLES}' if self._subcmd == 'make' else ''))


POS_ZH = {'top': '上方', 'center': '正中', 'bottom': '下方', 'left': '靠左', 'right': '靠右'}


def _pos_zh(code):
    v, h = code.split('/')
    return POS_ZH[v] + ('居中' if h == 'center' else POS_ZH[h])


def _text_note(text_info):
    """一行结果后面跟着的文字说明：字号、行数、有没有为避开主体换过位置。"""
    note = f'，字号 {text_info["font_px"]:.0f}px，共 {len(text_info["lines"])} 行'
    if text_info.get('start_px', 0) > text_info['font_px']:
        note += f'，为放下标题从 {text_info["start_px"]:.0f}px 缩到 {text_info["font_px"]:.0f}px'
    if text_info.get('reframed'):
        note += '，原图没有足够空位，已缩小底图给标题留位'
    if text_info.get('detection'):
        note += '。' + text_info['detection']
    if text_info.get('subject_boxes'):
        note += '。实测文字' + ('和底条' if text_info.get('paint_box') else '') + '没有压到保护框'
    if text_info.get('moved'):
        was, now = text_info['moved'].split('→')
        note += f'，为避开主体框文字从{_pos_zh(was)}换到了{_pos_zh(now)}'
    return note


def _add_common_render_args(p):
    p.add_argument('--at', default='')
    p.add_argument('--frame', default='')
    p.add_argument('--highlight', action='append', default=[])
    p.add_argument('--sizes', default='')
    p.add_argument('--fit', default='crop', choices=['crop', 'blur'])
    p.add_argument('--subject', action='append', default=[])
    p.add_argument('--style', default='')
    p.add_argument('--font', default='')
    p.add_argument('--pos', default='')
    p.add_argument('--format', dest='fmt', default='', choices=['', 'png', 'jpg', 'jpeg'])
    p.add_argument('--max-kb', default='')
    p.add_argument('--out', default='')


def moments(work, rel, second, img):
    """取出来的这一帧要照哪几个时刻查遮挡：问的那一刻；它开始放的那一刻，画面停住时问的可能已经在码的后面；它停住以后才开始的码，照那件码的开头查。
    画面比声音晚一点开始、问的比第一张还早时，取到的就是第一张，问的那一刻还没有画面，只照第一张开始放的那一刻查。"""
    since = getattr(img, 'info', {}).get('since', second)
    yield max(second, since)
    if since < second:
        yield since
    try:
        held = [m['root']['lo'] for m in masked._masks(work) if m['root']['file'] == rel and m['spec']['range'].get('fill') is not None
                and abs(float(m['spec']['range']['fill']) - float(m['spec']['source'].get('start') or 0) - since) < 0.002]
    except masked.BROKEN:
        held = []
    yield from held


def _load_source_image(work, src_rel, at_str, frame_str, ctx=None):
    ctx = {} if ctx is None else ctx
    norm, path = inside(work, src_rel, what='底图或视频')
    check_not_psd(path, label='底图')
    if at_str and frame_str:
        raise Bad('--at 和 --frame 不能同时写，选一个就行。')
    is_video = path.suffix.lower() in VIDEO_EXTS
    if is_video or at_str or frame_str:
        if not is_video and (at_str or frame_str):
            # 允许无常见后缀的视频试探，但常见图片后缀直接拦截
            if path.suffix.lower() in {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff'}:
                raise Bad(f'「{norm}」是图片，不能用 --at 或 --frame 取视频帧。')
        at_sec = parse_time_sec(at_str) if at_str else None
        frame_idx = None
        if frame_str:
            try:
                frame_idx = int(frame_str)
            except ValueError:
                raise Bad(f'--frame 要写整数帧号（从 0 开始），你写的是 {frame_str!r}。')
        try:
            unsure = clock.jump(path, work)
        except clock.Unread:   # 查不成的照取
            unsure = None
        if unsure is not None and (at_sec if at_sec is not None else (frame_idx or 0) / float(probe_video(path)['fps'] or 30)) >= unsure - 1e-3:   # 时刻往回跳过的 ts、mpg，这一刻说不准是哪一处
            raise Bad(clock.said(clock.EXPORT, path))
        bare = []
        if (Path(work) / masked.HOME).is_dir() and (at_sec is not None or frame_idx is not None):   # 打过码、去过水印的那一帧，用遮好的画面做封面
            img, src_note, second, fps = timed_frame(path, at_sec, frame_idx)
            for now in moments(work, norm, second, img):
                told = []
                film, inn, names = masked.safe(work, norm, now, 1 / fps, '取封面这一帧', Bad, told)
                bare += [x for x in told if x not in bare]
                if film != norm:
                    break
            if film != norm:
                fps = float(probe_video(Path(work) / film)['fps'] or 0)
                img, src_note = extract_frame(Path(work) / film, **(dict(frame_idx=max(0, math.ceil(inn * fps - 0.05))) if fps else dict(at_sec=inn)))
                second = getattr(img, 'info', {}).pop('second', None)
                second = inn if second is None else second
                traced.used(work, film, second, final=True)
                ctx['shot'] = [dict(file=film, at=0, long=10000, speed=1e-6, **{'from': second})]
                return norm, path, img, f'{src_note}，这一帧做过 {"、".join(names)}，用的是遮好的画面', f'先看这个：{" ".join(bare)}\n' if bare else ''
        else:
            img, src_note = extract_frame(path, at_sec=at_sec, frame_idx=frame_idx)
            second = getattr(img, 'info', {}).pop('second', None)   # 以后要认这张封面是第几秒的：记取到的那一帧自己的时间，帧不匀的片子和要的秒数会差很多
        traced.used(work, path, second, final=True)
        if second is not None:
            ctx['shot'] = [dict(file=norm, at=0, long=10000, speed=1e-6, **{'from': second})]
        return norm, path, img, src_note, f'先看这个：{" ".join(bare)}\n' if bare else ''
    img = open_image(path, label='底图')
    ctx['shot'] = [dict(file=norm, at=0, long=10000, speed=1e-6, **{'from': 0})]
    return norm, path, img, f'读取底图 {norm}（{img.width}×{img.height}）', ''


def _note(ctx, rel):
    if ctx.get('shot'):
        masked.note_from(ctx['work'], rel, ctx['shot'], '封面')


def _parse_max_kb(raw):
    if not raw:
        return None
    try:
        kb = float(raw)
    except ValueError:
        raise Bad(f'--max-kb 要写正数（单位 KB），你写的是 {raw!r}。')
    if not math.isfinite(kb) or kb < 5:
        raise Bad(f'--max-kb 要写 5 以上的有限数字（KB），不能是 nan 或 inf、不能小于 5 KB（当前为 {kb}）。')
    if kb > 1e7:   # 再大换成字节就溢出了；封面也不会有这么大
        raise Bad(f'--max-kb 最多写 10000000（约 10 GB），你写的是 {raw}。封面一般几百 KB 以内。')
    return kb


def _resolve_out_targets(work, out_arg, default_stem, sizes, fmt_arg):
    """为每个输出尺寸生成 (输出相对路径, 输出绝对路径, 实际格式)。"""
    fmt = (fmt_arg or '').lower()
    if fmt == 'jpeg':
        fmt = 'jpg'
    raw_out = str(out_arg or '').strip().replace('\\', '/')
    if not fmt:
        if raw_out.lower().endswith(('.jpg', '.jpeg')):
            fmt = 'jpg'
        else:
            fmt = 'png'

    if not raw_out:
        base_rel = f'封面/{clean_stem(default_stem)}'
        out_dir_inside(work, base_rel)
        targets = []
        for w, h, label in sizes:
            rel = f'{base_rel}_{label}.{fmt}'
            _, abs_p = out_dir_inside(work, rel)
            targets.append((w, h, rel, abs_p))
        return fmt, targets

    is_dir_hint = raw_out.endswith('/')
    norm, abs_base = out_dir_inside(work, raw_out)
    if is_dir_hint or abs_base.is_dir():
        stem = clean_stem(default_stem)
        targets = []
        for w, h, label in sizes:
            rel = f'{norm}/{stem}_{label}.{fmt}'
            _, abs_p = out_dir_inside(work, rel)
            targets.append((w, h, rel, abs_p))
        return fmt, targets

    p_norm = Path(norm)
    if p_norm.suffix.lower() in ('.png', '.jpg', '.jpeg'):
        ext = fmt
        stem_rel = norm[:-len(p_norm.suffix)]
        if len(sizes) == 1:
            rel = f'{stem_rel}.{ext}'
            _, abs_p = out_dir_inside(work, rel)
            return fmt, [(sizes[0][0], sizes[0][1], rel, abs_p)]
        targets = []
        for w, h, label in sizes:
            rel = f'{stem_rel}_{label}.{ext}'
            _, abs_p = out_dir_inside(work, rel)
            targets.append((w, h, rel, abs_p))
        return fmt, targets

    targets = []
    for w, h, label in sizes:
        rel = f'{norm}_{label}.{fmt}'
        _, abs_p = out_dir_inside(work, rel)
        targets.append((w, h, rel, abs_p))
    return fmt, targets


def _save(work, image, target, fmt, max_kb):
    path, saved = _new_file(target, lambda p: save_cover(image, p, fmt, max_kb=max_kb))
    asked, rel = (p.relative_to(Path(work).resolve()).as_posix() for p in (target, path))
    return rel, path, dict(saved, kept='\n  ' + kept(asked, rel) if asked != rel else '')


def _preview_image(ctx, image, targets):
    side = max(480, min(1200, int(ctx.get('max_width') or 1200)))
    height = min(max(t[1] for t in targets), round(side * 4 / 3))
    width = max(1, round(image.width * height / image.height))
    return visible_rgb(image).resize((width, height), _lanczos())


def _preview(ctx, images, stem):
    """这次做的几张封面并排缩成一张小图（总宽照底座能看的图宽，不超过 1200），放 scratch，回一句话；做不出就回空。
    封面是 1080×1920，原图太大，模型要看一眼效果就得自己写脚本缩图。"""
    from .common import scratch_dir
    from .render import visible_rgb
    if not images:
        return ''
    try:
        from PIL import Image
        side = max(480, min(1200, int(ctx.get('max_width') or 1200)))
        h = min(max(im.height for im in images), round(side * 4 / 3))
        smalls = [visible_rgb(im).resize((max(1, round(im.width * h / im.height)), h), Image.LANCZOS) for im in images]
        gaps = 12 * (len(smalls) - 1)
        if sum(x.width for x in smalls) + gaps > side:
            k = (side - gaps) / sum(x.width for x in smalls)
            smalls = [x.resize((max(1, round(x.width * k)), max(1, round(x.height * k))), Image.LANCZOS) for x in smalls]
        sheet = Image.new('RGB', (sum(x.width for x in smalls) + 12 * (len(smalls) - 1), max(x.height for x in smalls)), (40, 40, 40))
        x = 0
        for im in smalls:
            sheet.paste(im, (x, 0))
            x += im.width + 12
        folder = scratch_dir(ctx)
        name = f'预览_{clean_stem(stem)[:40]}.jpg'
        path, _ = _new_file(folder / name, lambda p: sheet.save(p, 'JPEG', quality=85))
        rel = path.relative_to(Path(ctx['work']).resolve()).as_posix()
    except (OSError, ValueError, ImportError):
        return ''
    return f'这几张并排缩成了一张小图：{rel}（{sheet.width}×{sheet.height}），要看效果打开它，不用自己写脚本缩图。'


def _where(targets):
    """回话末尾说清封面放在哪个文件夹，免得成员只报文件名；成片导出在 导出/，不是同一个文件夹。"""
    folders = sorted({r[2].rsplit('/', 1)[0] if '/' in r[2] else '项目根目录' for r in targets})
    line = f'封面文件都在项目的 {"、".join(folders)} 里（成片在 导出/，不是同一个文件夹）；告诉用户时带上这个相对路径。'
    many = _recent_covers(targets)
    if many:
        line += (f'\n「{many[0]}」这三小时已经出了 {many[1]} 版（同一张封面一版版重出最耗时间）：先挑定一版，cover check 它，把定下的那版告诉用户；'
                 '还要改就只改一处、只出这一版，别的不用再重出。')
    return line


MANY_VERSIONS = 4   # 同一张封面三小时里出到这么多版才提醒
SIZE_TAIL = re.compile(r'_\d{2,5}x\d{2,5}$')
VERSION_TAIL = re.compile(r'_(?:[b-z]|v\d{1,3}|改\d*|新|再改|最终|final\d*)$', re.I)


def deliverable(stem):
    """(交付项, 这一版)：去掉尺寸后缀是这一版，再去掉 _b、_v3、_改 这类版本后缀是交付项。_01、_02 这种编号是一批不同的图，不当版本。"""
    one = SIZE_TAIL.sub('', stem)
    item = one
    while VERSION_TAIL.search(item):
        item = VERSION_TAIL.sub('', item)
    return item, one


def _recent_covers(targets):
    """这次写的封面所在文件夹里，同一个交付项三小时内出了几版：到 MANY_VERSIONS 版回 (那个交付项, 版数)，不到回 None。
    按交付项数，不按文件夹里有几张：一次批量做十张不同的封面不算返工。只数这一层，不跟链接。"""
    import time
    versions = {}
    for folder in {Path(abs_p).parent for _w, _h, _rel, abs_p in targets}:
        try:
            with os.scandir(folder) as it:
                for e in it:
                    if e.name.lower().endswith(('.png', '.jpg', '.jpeg')) and not e.is_symlink() and e.is_file(follow_symlinks=False) \
                            and time.time() - e.stat(follow_symlinks=False).st_mtime < 3 * 3600:
                        item, one = deliverable(Path(e.name).stem)
                        versions.setdefault(item, set()).add(one)
        except OSError:
            continue
    top = max(((item, len(v)) for item, v in versions.items()), key=lambda x: x[1], default=None)
    return top if top and top[1] >= MANY_VERSIONS else None


def _fits(info, style, w, h):
    left, top, right, bottom = info['intended_box']
    limit = style.get('max_lines')
    return (0 <= left < right <= w and 0 <= top < bottom <= h
            and (not limit or len(info['lines']) <= limit))


def _safe_title(canvas, work, style, title, highlights, subjects, stay, template=None):
    if not title.strip():
        return (compose_template(canvas, template) if template else canvas), None
    evidence = {'manual_count': len(subjects)}
    boxes, note = protected_areas(canvas, subjects, evidence)
    original = canvas
    if template:
        canvas = compose_template(canvas, template)

    def paint(image, avoid):
        rendered, info = draw_title(image, work, style, title, highlights, avoid=avoid, stay=stay)
        # 逐张核实最终字形遮罩的包围框，不以排版前估计的行高作为验收依据。
        collision = any(_hits(b, avoid) for b in (info['text_box'], info.get('paint_box')) if b)
        return rendered, info, collision

    rendered, info, collision = paint(canvas, boxes)
    if (not template and len(boxes) > len(subjects) and
            (collision or info['covers_subject'] or info['font_px'] < .6 * info['start_px'])):
        reduced, mapped = reserve_title(original, boxes, style['position']['vertical'] == 'top')
        second, layout, hit = paint(reduced, mapped)
        if not hit and (collision or layout['font_px'] > info['font_px']):
            rendered, info, collision = second, layout, False
            info['reframed'] = True
    if not _fits(info, style, *rendered.size):
        raise Bad('标题放不下，没保存这张封面。请缩短标题或调小字号。')
    if collision:
        raise Bad('实际文字或底条压住了主体框，没保存这张封面。请缩短标题、换底图或核准 --subject 的位置。')
    info.update(evidence)
    info['detection'] = note
    info['covers_subject'] = False
    return rendered, info


def _variants(ctx, a, src_img, targets, fmt, style, highlights, subjects, max_kb, bare):
    """每个尺寸只量一次主体。试排不写文件，去重后才保存。"""
    work = ctx['work']
    made, notes, previews, failures = [], [], [], []
    for w, h, rel, _ in targets:
        canvas, _, mapped = fit_background(src_img, w, h, fit=a.fit, subjects=subjects)
        evidence = {'manual_count': len(mapped) if all(',' in s for s in a.subject) else 0}
        boxes, detection = protected_areas(canvas, mapped, evidence)
        start = parse_len(style['font_size'], w)
        floor = max(10, a.min_px or math.ceil(parse_len(style['min_font_size'], w)))
        prefix = f'{w}×{h}，最小字号 {floor}px'
        if floor > min(w, h):
            failures.append(f'{prefix} 超出短边，未出候选。')
            continue
        seen, thumbs, issues = set(), [], []
        positions = ['', '中上', '右下', '左上', '中下', '右上', '左下', '左中', '右中', '正中']
        for i, pos in enumerate(positions):
            current = apply_pos_override(copy.deepcopy(style), pos)
            current.update(font_size=max(floor, round(start * (1, 0.86, 0.74)[i % 3])), min_font_size=floor)
            place = current['position']
            name = _pos_zh(place['vertical'] + '/' + place['horizontal'])
            image, info = draw_title(canvas.copy(), work, current, a.title, highlights, avoid=boxes, stay=True)
            if (
                info['moved']
                or info['covers_subject']
                or any(_hits(q, boxes) for q in (info['text_box'], info['paint_box']) if q)
            ):
                issues.append(name + '遮挡主体或保护区')
                continue
            if not _fits(info, current, w, h) or info['font_px'] < floor:
                issues.append(name + '达到最小字号仍放不下')
                continue
            key = tuple(info['text_box'])
            if key in seen:
                continue
            seen.add(key)
            candidate = Path(rel)
            dest, path = out_dir_inside(
                work, candidate.with_name(f'{candidate.stem}_候选{len(seen)}{candidate.suffix}').as_posix()
            )
            dest, path, saved = _save(work, image, path, fmt, max_kb)
            _note(ctx, dest)
            info.update(evidence, detection=detection)
            notes.append(context_sheet(ctx,a.context,path,info))
            record_layout(ctx, dest, path, info)
            made.append((w, h, dest, path))
            image.thumbnail((480, 480))
            thumbs.append(image)
            warning = '，超过文件大小限制' if saved['over_limit'] else ''
            if not boxes or (a.subject and not evidence['manual_count'] and not evidence.get('face_count')):
                warning += '，主体遮挡未核，请补 --subject x,y,w,h'
            if bare:
                warning += '，打码未带全'
            notes.append(f'{dest}，{prefix}，位置 {name}，文字框 {list(key)}' + _text_note(info) + warning + saved['kept'])
            if len(seen) == a.variants:
                break
        if issues:
            notes.append(f'{prefix}，未采用：' + '、'.join(dict.fromkeys(issues)) + '。')
        if not thumbs:
            failures.append(
                f'{prefix} 没有可用布局。请缩短标题或换主体留白更多的底图，例如 --variants 3 --min-px {floor}。'
            )
        else:
            previews.append(_preview(ctx, thumbs, Path(rel).stem[:24] + f'_{w}x{h}'))
            if len(thumbs) < a.variants:
                notes.append(f'{prefix} 只有 {len(thumbs)} 种不同布局可用。')
    if durations(a.title):
        notes.append('标题时长未核，请用 cover check 封面 --video 成片 核对。')
    if made and ctx.get('emit'):
        ctx['emit']('made', mode='make', count=len(made), files=[r[2] for r in made])
    return '\n'.join([f'{bare}共 {len(made)} 张候选，未自动选定。', *failures, *notes, *previews]), int(bool(failures))


def _cmd_make(args, ctx):
    if not args:
        return f'用法：{USAGE["make"]}\n例：\n{EXAMPLES}', 1
    p = Parser('make', prog='cover make', add_help=False, allow_abbrev=False)
    p.add_argument('src')
    p.add_argument('title', nargs='?', default=None)
    _add_common_render_args(p)
    context_args(p)
    p.add_argument('--variants','--candidates',type=int,default=1)
    p.add_argument('--min-px',type=int)
    a = p.parse_args(args)
    if not 1 <= a.variants <= 6 or (a.min_px is not None and not 10 <= a.min_px <= 8192):
        raise Bad(f'候选数 {a.variants} 要在 1 到 6 之间，最小字号 {a.min_px} 要在 10 到 8192 之间。例如 --variants 3 --min-px 48。')
    if a.title is None:
        raise Bad(f'缺少标题参数（不需要文字可以传 ""）。用法：{USAGE["make"]}')

    inside(ctx['work'], a.src, what='底图或视频')   # 路径越界先说，不必等到查 Pillow
    need_pil()
    work = ctx['work']
    src_norm, src_path, src_img, src_note, bare = _load_source_image(work, a.src, a.at, a.frame, ctx)
    sizes = parse_sizes(a.sizes or '1300x731,1080x1440')
    max_kb = _parse_max_kb(a.max_kb)
    subjects = [parse_subject(s, src_img.width, src_img.height) for s in a.subject]
    style, style_note = load_style(work, a.style, font_override=a.font, pos_override=a.pos)
    stay = bool(a.pos) or bool(style.get('_position_given'))
    highlights = parse_highlight_items(a.highlight, style['highlight_color'])

    title_clean = a.title.strip()
    stem = clean_stem(title_clean.splitlines()[0] if title_clean else src_path.stem)
    fmt, targets = _resolve_out_targets(work, a.out, stem, sizes, a.fmt)

    a.context = context_source(ctx,a,src_norm,src_img)
    if a.variants > 1 or a.min_px is not None:
        if not title_clean:
            raise Bad('文字候选需要标题，例如 cover make 底图.png "标题" --variants 3。')
        text, code = _variants(ctx,a,src_img,targets,fmt,style,highlights,subjects,max_kb,bare)
        return (src_note + '\n' if src_note and not bare else '') + text, code

    results = []
    warnings = []
    shown = []
    for i, (w, h, rel, abs_p) in enumerate(targets):
        canvas, fit_note, subj_boxes = fit_background(src_img, w, h, fit=a.fit, subjects=subjects)
        rendered, text_info = _safe_title(canvas, work, style, a.title, highlights, subj_boxes, stay)
        rel, abs_p, saved = _save(work, rendered, abs_p, fmt, max_kb)
        _note(ctx, rel)
        targets[i] = w, h, rel, abs_p
        shown.append(_preview_image(ctx, rendered, targets))
        del rendered, canvas
        if text_info and not all(',' in raw for raw in a.subject):
            text_info['manual_count'] = 0  # 「上」「居中」是构图偏好，不能当作量过的脸框。
        layout = text_info if text_info is not None else {}
        compare = context_sheet(ctx,a.context,abs_p,layout)
        record_layout(ctx, rel, abs_p, layout)
        kb = saved['bytes'] / 1024.0
        msg = f'- {rel}：{w}×{h}，{kb:.1f} KB（{fit_note}，{saved["note"]}）'
        if text_info:
            msg += _text_note(text_info)
        results.append(msg + saved['kept'] + '\n' + compare)
        if saved['over_limit']:
            extra = '，建议改用 --format jpg' if fmt == 'png' else ''
            warnings.append(f'{rel} 压缩后仍有 {kb:.1f} KB，超过了上限 {max_kb:g} KB{extra}。')

    emit = ctx.get('emit')
    if emit:
        emit('made', mode='make', count=len(results), files=[r[2] for r in targets])

    if durations(a.title):   # 封面上写时长要和成片对得上
        warnings.append('封面上写了时长「' + '」「'.join(r for r, _ in durations(a.title)) + '」：照成片量到的写，出完片用 cover check 封面 --video 成片 对一下。')
    head = f'{bare}做好了 {len(results)} 张封面（{src_note}；{style_note}）：'
    lines = [head, *results, _where(targets), _preview(ctx, shown, stem)]
    if warnings:
        lines.append('注意：')
        lines.extend(f'- {w}' for w in warnings)
    return '\n'.join(lines), 0


def _cmd_template(args, ctx):
    if not args:
        return f'用法：{USAGE["template"]}', 1
    p = Parser('template', prog='cover template', add_help=False, allow_abbrev=False)
    p.add_argument('tpl')
    p.add_argument('bg', nargs='?', default=None)
    p.add_argument('title', nargs='?', default='')
    _add_common_render_args(p)
    a = p.parse_args(args)

    work = ctx['work']
    tpl_norm, tpl_path = inside(work, a.tpl, what='模板文件', guess=False)
    check_not_psd(tpl_path, label='模板')
    if a.bg is None:
        raise Bad(f'缺少底图或视频参数。用法：{USAGE["template"]}')

    need_pil()
    tpl_img = open_image(tpl_path, label='模板图')
    tw, th = tpl_img.size
    sizes = parse_sizes(a.sizes) if a.sizes else [(tw, th, f'{tw}x{th}')]
    check_template(tpl_img, tpl_norm, sizes)

    src_norm, src_path, src_img, src_note, bare = _load_source_image(work, a.bg, a.at, a.frame, ctx)
    max_kb = _parse_max_kb(a.max_kb)
    subjects = [parse_subject(s, src_img.width, src_img.height) for s in a.subject]
    style, style_note = load_style(work, a.style, font_override=a.font, pos_override=a.pos)
    stay = bool(a.pos) or bool(style.get('_position_given'))
    highlights = parse_highlight_items(a.highlight, style['highlight_color'])

    title_clean = (a.title or '').strip()
    stem = clean_stem(title_clean.splitlines()[0] if title_clean else f'{tpl_path.stem}_{src_path.stem}')
    fmt, targets = _resolve_out_targets(work, a.out, stem, sizes, a.fmt)

    results = []
    warnings = []
    shown = []
    for i, (w, h, rel, abs_p) in enumerate(targets):
        canvas, fit_note, subj_boxes = fit_background(src_img, w, h, fit=a.fit, subjects=subjects)
        rendered, text_info = _safe_title(canvas, work, style, a.title or '', highlights, subj_boxes, stay, tpl_img)
        rel, abs_p, saved = _save(work, rendered, abs_p, fmt, max_kb)
        _note(ctx, rel)
        targets[i] = w, h, rel, abs_p
        shown.append(_preview_image(ctx, rendered, targets))
        del rendered, canvas
        if text_info and not all(',' in raw for raw in a.subject):
            text_info['manual_count'] = 0  # 「上」「居中」是构图偏好，不能当作量过的脸框。
        record_layout(ctx, rel, abs_p, text_info)
        kb = saved['bytes'] / 1024.0
        msg = f'- {rel}：{w}×{h}，{kb:.1f} KB（套模板 {tpl_norm}，{fit_note}，{saved["note"]}）'
        if text_info:
            msg += _text_note(text_info)
        results.append(msg + saved['kept'])
        if saved['over_limit']:
            extra = '，建议改用 --format jpg' if fmt == 'png' else ''
            warnings.append(f'{rel} 压缩后仍有 {kb:.1f} KB，超过了上限 {max_kb:g} KB{extra}。')

    emit = ctx.get('emit')
    if emit:
        emit('made', mode='template', count=len(results), files=[r[2] for r in targets])

    head = f'{bare}按模板做好了 {len(results)} 张封面（模板 {tpl_norm}；{src_note}；{style_note}）：'
    lines = [head, *results, _where(targets), _preview(ctx, shown, Path(tpl_norm).stem)]
    if warnings:
        lines.append('注意：')
        lines.extend(f'- {w}' for w in warnings)
    return '\n'.join(lines), 0


def _cmd_style(args, ctx):
    work = ctx['work']
    action = args[0] if args else 'list'
    rest = list(args[1:]) if args else []

    if action in ('list', 'ls'):
        if rest:
            raise Bad(f'cover style list 不需要多余参数。用法：{USAGE["style"]}')
        proj_style = find_project_style(work)
        u_fonts = project_fonts(work)
        lines = ['封面内置样式：']
        for name in ('gold', 'white', 'bar'):
            lines.append(f'- {name}：{PRESET_DESC[name]}')
        lines.append(f'项目自定义样式：{proj_style if proj_style else "暂无（可在项目根目录放 封面样式.json，或运行 cover style init 生成）"}')
        if u_fonts:
            lines.append('项目自定义字体：' + '、'.join(p.name for p in u_fonts))
        else:
            lines.append('项目自定义字体：暂无（把 .ttf 或 .otf 字体放进 字体/ 或 素材/字体/ 会优先选用，没有则用系统中文粗黑体）')
        return '\n'.join(lines), 0

    if action == 'show':
        p = Parser('style', prog='cover style show', add_help=False, allow_abbrev=False)
        p.add_argument('target', nargs='?', default='')
        a = p.parse_args(rest)
        style, note = load_style(work, a.target)
        return f'{note}：\n' + json.dumps(style, ensure_ascii=False, indent=2), 0

    if action == 'init':
        p = Parser('style', prog='cover style init', add_help=False, allow_abbrev=False)
        p.add_argument('preset', nargs='?', default='gold')
        p.add_argument('--out', default='封面样式.json')
        p.add_argument('--force', action='store_true')
        a = p.parse_args(rest)
        key = PRESET_ALIASES.get(a.preset.strip().lower())
        if not key:
            raise Bad(f'内置样式里没有「{a.preset}」，可选 gold、white、bar。')
        rel, abs_p = out_dir_inside(work, a.out)
        if abs_p.exists() and not a.force:
            raise Bad(f'项目里已经有 {rel} 了。要覆盖请加 --force，或用 --out 写别的文件名。')
        abs_p.parent.mkdir(parents=True, exist_ok=True)
        body = copy.deepcopy(PRESETS[key])
        abs_p.write_bytes((json.dumps(body, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
        return f'已按内置样式 {key} 生成 {rel}。直接改里面的 font、font_size（可写如 "11%"）、color、stroke_width、position 即可生效。', 0

    raise Bad(f'不认识 style 的子动作「{action}」。用法：{USAGE["style"]}')


def _cmd_check(args, ctx):
    if not args:
        return f'用法：{USAGE["check"]}', 1
    p = Parser('check', prog='cover check', add_help=False, allow_abbrev=False)
    p.add_argument('img')
    context_args(p)
    p.add_argument('--expect-size', default='')
    p.add_argument('--expect-ratio', default='')
    p.add_argument('--max-kb', default='')
    p.add_argument('--text-box', default='')
    p.add_argument('--require-face', action='store_true')
    p.add_argument('--video', default='')
    a = p.parse_args(args)

    work = ctx['work']
    norm, path = inside(work, a.img, what='封面图')
    check_not_psd(path, label='封面图')

    expect_size = None
    if a.expect_size:
        parsed = parse_sizes(a.expect_size)
        if len(parsed) != 1:
            raise Bad('--expect-size 一次只写一个尺寸，例如 1300x731。')
        expect_size = (parsed[0][0], parsed[0][1])

    expect_ratio = None
    if a.expect_ratio:
        m = re.fullmatch(r'(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)', a.expect_ratio.strip())
        if not m or float(m.group(1)) <= 0 or float(m.group(2)) <= 0:
            raise Bad(f'--expect-ratio 写成 宽:高（如 4:3、16:9），你写的是 {a.expect_ratio!r}。')
        expect_ratio = (float(m.group(1)), float(m.group(2)))

    max_kb = _parse_max_kb(a.max_kb)

    text_box = None
    if a.text_box:
        parts = [x.strip() for x in a.text_box.split(',') if x.strip()]
        if len(parts) != 4:
            raise Bad('--text-box 写成 x,y,w,h（像素）。')
        try:
            x, y, w, h = [float(v) for v in parts]
        except ValueError:
            raise Bad('--text-box 只能写数字，格式为 x,y,w,h。')
        if not all(math.isfinite(v) and abs(v) <= 100000 for v in (x, y, w, h)):
            raise Bad('--text-box 的四个数要是正常的像素数，不能是 nan、inf 或特别大的数。')
        if w <= 0 or h <= 0:
            raise Bad('--text-box 的宽和高必须大于 0。')
        text_box = (x, y, x + w, y + h)

    report, problems = inspect_cover(
        ctx, norm, path, expect_size=expect_size, expect_ratio=expect_ratio, max_kb=max_kb,
        text_box=text_box, require_face=a.require_face
    )
    if a.require_face or face_requested(ctx):
        try:
            handover.record(ctx, norm, path, any(p.startswith('避脸未核') for p in problems),
                            any(p.startswith('文字压住') for p in problems))
        except (Bad, OSError):
            problems.append('避脸未核，记录未保存，请检查草稿目录。')
            report = report.replace('封面检查结果：通过', '封面检查结果：未核', 1) + '\n' + problems[-1]
    report, problems = check_duration(ctx, work, norm, path, a.video, report, problems)
    source = context_source(ctx,a)
    report += '\n' + (context_sheet(ctx,source,path,{}) if source else saved_context(ctx,norm,path))
    emit = ctx.get('emit')
    if emit:
        emit('checked', file=norm, problems=len(problems))
    return report, (1 if problems else 0)


def durations(text):
    """封面字里写的时长：[(原字, 秒)]。认「60 秒」「1 分 45 秒」「3 分钟」「1:45」这几种。"""
    text = str(text or '')
    found = []
    for pat, conv in ((r'(\d+)\s*分(?:钟)?\s*(\d+)\s*秒', lambda m: int(m[1]) * 60 + int(m[2])),
                      (r'(\d+)\s*分钟', lambda m: int(m[1]) * 60),
                      (r'(\d+(?:\.\d+)?)\s*秒', lambda m: float(m[1])),
                      (r'(?<!\d)(\d{1,2}):([0-5]\d)(?!\d)', lambda m: int(m[1]) * 60 + int(m[2]))):
        for m in re.finditer(pat, text):
            found.append((m.start(), m[0], conv(m)))
        text = re.sub(pat, lambda m: ' ' * len(m[0]), text)
    return [(raw, round(sec) if float(sec).is_integer() else sec) for _, raw, sec in sorted(found)]


def check_duration(ctx, work, norm, path, video, report, problems):
    """封面上写了时长就和成片对一下。字从本插件做封面时记下的文字里取。"""
    from .inspect import lookup_layout
    info = lookup_layout(ctx, norm, path) or {}
    said = durations(' '.join(info.get('lines') or []))
    if not said:
        return report, problems
    if not video:
        return report + '\n- 封面上写了时长「' + '」「'.join(r for r, _ in said) + '」：交之前和成片对一下，加 --video 成片 会帮你对。', problems
    vnorm, vpath = inside(work, video, what='成片')
    length = probe_video(vpath)['duration']
    wrong = [(r, s) for r, s in said if abs(float(s) - length) > max(3.0, length * 0.1)]
    if not wrong:
        return report + f'\n- 封面上的时长「{said[0][0]}」和成片 {length:.0f} 秒对得上。', problems
    note = '、'.join(f'「{r}」' for r, _ in wrong) + f'和成片 {vnorm}（{length:.0f} 秒）对不上，照成片量到的改了再出封面。'
    problems = problems + [note]
    report = report.replace('封面检查结果：通过', f'封面检查结果：不通过（发现 {len(problems)} 处问题）', 1)
    return report + '\n- ' + note, problems


@traced.told
def run(args, ctx):
    if not args or args[0] in ('help', '-h', '--help'):
        return HELP, 0
    sub, rest = args[0], list(args[1:])
    if sub in USAGE and rest[:1] in (['help'], ['-h'], ['--help']):   # 「cover make --help」是在看写法，不是写错了
        return f'用法：{USAGE[sub]}' + (f'\n例：\n{EXAMPLES}' if sub == 'make' else ''), 0
    try:
        if sub == 'base':
            from . import base
            return base.run(Parser('base', prog='cover base', add_help=False, allow_abbrev=False), rest, ctx)
        if sub == 'make':
            return _cmd_make(rest, ctx)
        if sub == 'template':
            return _cmd_template(rest, ctx)
        if sub == 'style':
            return _cmd_style(rest, ctx)
        if sub == 'check':
            return _cmd_check(rest, ctx)
        if sub == 'poster':
            return poster.run(rest, ctx)
        if sub == 'probe':
            from . import probe
            return probe.run(rest, ctx)
        return f'cover 没有 {sub} 这条命令。\n{HELP}', 1
    except Bad as error:
        return scrub(error, ctx.get('work')), 1
    except OSError as error:   # 目标文件只读、被别的软件占着、没有权限
        return busy(error, ctx), 1


def busy(error, ctx):
    """读写文件出错时给 AI 和用户的一句话：只写项目里的相对位置（项目外的只写文件名），不带本机的完整路径和原始报错。"""
    where = ''
    if getattr(error, 'filename', None):
        path, work = Path(os.path.abspath(error.filename)), Path(os.path.abspath(ctx.get('work') or '.'))
        where = path.relative_to(work).as_posix() if path.is_relative_to(work) else path.name
    why = '没有权限，或者被别的软件（比如看图软件、播放器）占着' if isinstance(error, PermissionError) else '读写出错'
    return f'{where or "要用的文件"} 打不开（{why}），这次没有做成。请用户关掉占着它的软件、看一下权限后再试。'


def scrub(text, work):
    """回给 AI 和用户的话里不带本机的完整路径：项目文件夹的前缀去掉、只留项目里的位置，用户目录名也抹掉。"""
    out = str(text)
    if work:
        root = Path(work)
        for base in {str(root), str(root.resolve()), os.path.abspath(root)}:
            for form in {base, base.replace('\\', '/'), base.replace('/', '\\'), base.replace('\\', '\\\\')}:   # 最后一种是报错文字里把路径写成 repr 的样子
                if form:
                    out = re.sub(re.escape(form) + r'[\\/]?', '', out, flags=re.I)
    out = re.sub(r'[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s:*?"<>|]+', '~', out)
    return re.sub(r'(?<![\w.])/(?:Users|home)/[^/\s:*?"<>|]+', '~', out) if sys.platform == 'darwin' else out   # Mac 的用户目录
