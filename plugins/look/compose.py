"""任意静图和视频时刻放在同一张编号图里，失败的输入原位保号。"""

import json
import re
from pathlib import Path
import tempfile
import uuid

from .outputs import kept, publish
from . import media, video, guides, traced

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except ImportError:
    Image = None


def frame(path, sec, folder, crop, width):
    meta = media.probe(str(path))
    if not meta.get('video'):
        raise ValueError('没有画面流')
    t = media.parse_time(sec, meta.get('duration'))
    box = video.parse_box(crop, meta)
    times, base = video.frame_times_near(str(path), meta, t)
    out, facts = video.grab(
        str(path), meta, times, t, str(folder), 'frame', width, box=box, label='', fmt='png', base=base
    )
    with Image.open(out) as im:
        return (
            guides.visible_rgb(im),
            box or (0, 0, meta['video']['width'], meta['video']['height']),
            facts['actual_time'],
            facts.get('exact_time', facts['actual_time']),
        )


def tile(path, sec, crop, folder, width):
    if not path.is_file():
        raise ValueError('文件不存在，请核对项目内的相对路径')
    if sec:
        return frame(path, sec, folder, crop, width)
    if not media.picture_format(path):
        raise ValueError('需要图片或视频时刻，例如 视频.mp4@2.5')
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        w, h = im.size
        x, y, a, b = video.parse_box(crop, {'video': {'width': w, 'height': h}}) or (0, 0, w, h)
        if not (a and b) or x + a > w or y + b > h:
            raise ValueError('裁切范围太小，请至少取 2×2 像素')
        return guides.visible_rgb(im.crop((x, y, x + a, y + b))), (x, y, a, b), None, 0


@traced.told
def run(parser, args, ctx, source_of):
    parser.add_argument('items', nargs='+')
    parser.add_argument('--crop', action='append', default=[])
    parser.add_argument('--cols', type=int, default=4)
    parser.add_argument('--label', action='store_true')
    parser.add_argument('--out')
    a = parser.parse_args(args)
    if Image is None:
        return '拼图未核。缺 Pillow，请补齐后重试，或用 look gallery 文件夹 看整图。', 1
    work = Path(ctx['work']).resolve()
    n = len(a.items)
    if not 1 <= n <= 96 or not 1 <= a.cols <= 8:
        return '一次拼 1 到 96 格，每排 1 到 8 格。例如 look compose 图1.png 图2.png --cols 2。', 1
    crops = {}
    for raw in a.crop:
        idx, sep, box = raw.partition(':')
        if sep and (not idx.isdecimal() or not 1 <= int(idx) <= n):
            raise ValueError(f'格号「{idx}」应在 1 到 {n}。例如 --crop 1:10,10,200,200。')
        crops[int(idx) if sep else 0] = box if sep else raw
    tmp = source_of(work, ctx.get('scratch', '.creator/scratch'))
    out = source_of(work, a.out or tmp / f'compose_{uuid.uuid4().hex[:12]}.jpg')
    if out.suffix.lower() not in ('.jpg', '.jpeg', '.png'):
        raise ValueError('输出图请写 --out 对照.jpg 或 --out 对照.png。')
    def sources(dest):
        return dest.with_name(dest.name + '.sources.json')

    table = source_of(work, sources(out))
    items = []
    for token in a.items:
        file, sep, sec = token.rpartition('@')
        if not sep or not re.fullmatch(r'[0-9:.]+', sec):
            file, sec = token, ''
        try:
            path = source_of(work, file)
        except media.LookError:
            path = None
        if path and path.is_file():
            if sec:
                t = media.parse_time(sec, media.probe(str(path)).get('duration'))
                film, at, _ = video.covered(work, path, t, '拼图')
                path, sec = Path(work) / film, str(at)
            else:
                traced.mind(work, path)
        if path in (out, table):
            raise ValueError('输出不能覆盖输入，请换 --out 对照_新版.jpg。')
        items.append((path, sec))
    cols = min(n, a.cols)
    rows = (n + cols - 1) // cols
    tw = max(64, min(720, int(ctx.get('max_width') or 1200) // cols))
    th = min(860, round(tw * 1.12), max(54, 9600 // rows - 28))
    canvas = Image.new('RGB', (cols * tw, rows * (th + 28)), '#18191d')
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype('msyh.ttc', 16)
    except OSError:
        font = ImageFont.load_default()
    results, seen = [], []
    lines = []
    tmp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tmp, ignore_cleanup_errors=True) as folder:
        for i, (path, sec) in enumerate(items, 1):
            x, y = ((i - 1) % cols) * tw, ((i - 1) // cols) * (th + 28)
            src = path.relative_to(work).as_posix() if path else '无效路径'
            entry = dict(number=i, source=src, second=sec or None, crop=crops.get(i, crops.get(0)))
            results.append(entry)
            label = f'{i}  ' + ((Path(src).name[: max(1, tw // 18 - 3)]) if a.label else '')
            if sec:
                label += f' @{sec[:12]}'
            try:
                if not path:
                    raise ValueError('路径越界或经过链接，请放进项目')
                took, moment = path, sec
                try:
                    im, box, actual, exact = tile(path, sec, entry['crop'], Path(folder), tw)
                except video.Late as late:   # 那一刻解不出画面：给往后第一张解得出的，遮挡照那一张重新核
                    film, at, _ = video.covered(work, path, late.now, '拼图')
                    took, moment = Path(work) / film, f'{at:.6f}'
                    im, box, actual, exact = tile(took, moment, entry['crop'], Path(folder), tw)
                    entry['source'] = film
                seen.append((took, exact, media.parse_time(moment) if sec else None))   # 来历记真正取的那一份
                entry.update(box=box, actual_time=actual)
                scale = min((tw - 6) / im.width, (th - 6) / im.height)
                shown = im.resize(
                    (max(1, round(im.width * scale)), max(1, round(im.height * scale))),
                    Image.Resampling.LANCZOS,
                )
                canvas.paste(shown, (x + (tw - shown.width) // 2, y + 28 + (th - shown.height) // 2))
                msg = f'原图裁框 {list(box)}' + (f'，实取 {actual} 秒' if sec else '')
            except Exception as err:
                msg = '未核。' + str(err).replace(str(work), '项目').split('\n')[0][:150]
                entry['error'] = msg
                draw.rectangle((x + 2, y + 28, x + tw - 2, y + th + 25), fill='#58272b')
                draw.text((x + 5, y + th // 2 + 10), f'#{i} 未核', fill='#ffffff', font=font)
            header = Image.new('RGB', (tw, 28), '#18191d')
            ImageDraw.Draw(header).text((4, 3), label, fill='#fada73', font=font)
            canvas.paste(header, (x, y))
            lines.append(f'{i}. {src}' + (f'@{sec}' if sec else '') + f'，{msg}。')
    failed = any('error' in r for r in results)
    if failed:
        out = out.with_name(f'{out.stem}_未核{out.suffix}')
    asked = out.relative_to(work).as_posix()
    out = publish(out, lambda p: canvas.save(p, quality=94),
                  (sources, json.dumps(results, ensure_ascii=False, indent=2)))
    traced.keep(work, out, seen, '拼图')
    table = sources(out)
    rel = out.relative_to(work).as_posix()
    if ctx.get('emit'):
        ctx['emit']('evidence', command='compose', source='拼图', files=[rel])
    lines.insert(
        0, f'编号图 {rel}，逐格来源和原图裁框（左、上、宽、高）在 {table.relative_to(work).as_posix()}。' + kept(asked, rel)
    )
    if failed:
        lines.append(
            '请按格号补文件或改框后重拼，例如 look compose 图片.png 视频.mp4@1 --crop 1:0,0,200,200 --cols 2。'
        )
    return '\n'.join(lines), int(failed)
