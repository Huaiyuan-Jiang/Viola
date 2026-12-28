"""panels：漫画页处理。split 分格裁图，stitch 跨页拼接，slice 条漫长图切页，check 检查一批页图。"""
import argparse
import json
import os
from pathlib import Path

from . import checks, layout, tools
from .common import Bad, cv2, inside, list_images, need, np, read_image, write_image, write_json
from .temp_folder import TempFolder

USAGE = ('用法：panels split 页或文件夹 [--direction rtl|ltr|ttb] [--size 1920x1080] [--out 文件夹]；'
         '自动切错的页手切：panels split 那一页 --boxes "x,y,w,h;x,y,w,h"（按读的顺序，写页面宽高的比例）[--out 文件夹]；'
         '好几页要手切就写一张框单子一起切：panels split 页文件夹 --boxes-file 框.json（{"页文件名": "x,y,w,h;x,y,w,h", …}，没写的页照自动切）；'
         'panels stitch 先读的页 后读的页 [--order rtl|ltr] [--align scale|top|center|bottom]；'
         'panels slice 长图 [--height 每段大约多少像素]；panels check 页或文件夹。'
         '日漫选 rtl（默认），条漫选 ttb。路径都写项目文件夹里的相对路径。')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'参数不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='panels', add_help=False)
    sub = p.add_subparsers(dest='cmd', required=True, parser_class=Parser)
    s = sub.add_parser('split', add_help=False)
    s.add_argument('src')
    s.add_argument('--direction', default='rtl', choices=('rtl', 'ltr', 'ttb'))
    s.add_argument('--size', default='1920x1080')
    s.add_argument('--out')
    s.add_argument('--max-scale', type=float, default=2.0)
    s.add_argument('--boxes', default='')
    s.add_argument('--boxes-file', default='')
    t = sub.add_parser('stitch', add_help=False)
    t.add_argument('first')
    t.add_argument('second')
    t.add_argument('--order', default='rtl')
    t.add_argument('--align', default='scale')
    t.add_argument('--gap', type=int, default=0)
    t.add_argument('--fill', default='auto')
    t.add_argument('--out')
    c = sub.add_parser('slice', add_help=False)
    c.add_argument('src')
    c.add_argument('--height', type=int)
    c.add_argument('--min-gap', type=int)
    c.add_argument('--out')
    k = sub.add_parser('check', add_help=False)
    k.add_argument('src')
    k.add_argument('--tol', type=float, default=0.05)
    return p


def parse_size(text):
    try:
        w, h = (int(v) for v in text.lower().split('x'))
    except ValueError:
        w = h = 0
    if not (64 <= w <= 8192 and 64 <= h <= 8192):
        raise Bad(f'--size 写 宽x高，各在 64 到 8192 之间，例如 1920x1080。你写的是 {text!r}。')
    return w, h


def out_folder(work, given, default):
    norm, path = inside(work, given or default, '输出位置')
    return norm, path


def cmd_split(a, ctx):
    width, height = parse_size(a.size)
    if not 1.0 <= a.max_scale <= 8:
        raise Bad('--max-scale 写 1 到 8，表示一格最多放大几倍（1 就是不放大）。')
    work = ctx['work']
    pages = list_images(work, a.src)
    if a.boxes and len(pages) != 1:
        raise Bad('--boxes 一次只给一页（写那一页的图片文件）；好几页要手切就用 --boxes-file 框.json 一起给。')
    if a.boxes and a.boxes_file:
        raise Bad('--boxes 和 --boxes-file 二选一：一页用 --boxes，几页用 --boxes-file。')
    by_page = boxes_file(work, a.boxes_file, pages) if a.boxes_file else {}
    stem = Path(pages[0][1]).stem if len(pages) == 1 else Path(a.src.replace('\\', '/').rstrip('/')).name
    norm, out = out_folder(work, a.out, f'分格/{stem}')
    out.parent.mkdir(parents=True, exist_ok=True)
    with TempFolder(dir=out.parent) as folder:
        stage = Path(folder)
        return split_pages(a, ctx, pages, by_page, norm, out, stage, width, height)


def publish_pages(work, out, stage, inputs):
    # 生成完整后才逐个换入，最后换清单。换入失败时按相反顺序还原。
    files = sorted((p for p in stage.rglob('*') if p.is_file()), key=lambda p: p.name == '分格清单.json')
    changes = []
    try:
        for src in files:
            dst = out / src.relative_to(stage)
            inside(work, dst.relative_to(Path(work).resolve()).as_posix())
            if dst in inputs or dst.is_dir():
                raise Bad('分格输出会盖住输入页或文件夹，请换个 --out。')
            dst.parent.mkdir(parents=True, exist_ok=True)
            backup = None
            if dst.exists():
                backup = dst.with_name('.' + stage.name + dst.name)
                if backup.exists():
                    raise Bad('备份位置被占用，请稍后重试。')
                dst.rename(backup)
            changes.append((dst, backup))
            src.replace(dst)
    except BaseException:
        for dst, backup in reversed(changes):
            if backup:
                backup.replace(dst)
            else:
                dst.unlink(missing_ok=True)
        raise
    for _, backup in changes:
        if backup:
            backup.unlink()


def tile(label, crop, why):
    h, w = crop.shape[:2]
    k = min(1.0, tools.TILE_W / max(1, w), tools.TILE_H / max(1, h))
    return label, cv2.resize(crop, (max(1, int(w * k)), max(1, int(h * k))), interpolation=cv2.INTER_AREA) if crop.size else None, bool(why)


def split_pages(a, ctx, pages, by_page, norm, out, stage, width, height):
    work = ctx['work']
    manifest = dict(direction=a.direction, canvas=[width, height], max_scale=a.max_scale, source=a.src, pages=[])
    keep = {}
    _, previous = inside(work, f'{norm}/分格清单.json')
    if len(pages) == 1 and previous.exists():
        try:
            old = json.loads(previous.read_bytes())
            if len(old['pages']) == 1 and Path(old['pages'][0]['source']) != Path(pages[0][0]):
                raise Bad('这个目录已有另一页的分格结果，请换个 --out。')
            if len(old['pages']) > 1:
                paths = [inside(work, p['source']) for p in old['pages']]
                if pages[0][1] not in {path for _, path in paths}:
                    raise Bad('这页不在原清单里，请换个 --out 或重新切整本。')
                keep = {path: p for (_, path), p in zip(paths, old['pages']) if path != pages[0][1]}
                pages = paths
                manifest = dict(old, pages=[])
                width, height = old['canvas']
                a.direction, a.max_scale = old['direction'], old['max_scale']
        except (KeyError, TypeError, ValueError, RecursionError):
            raise Bad('原来的分格清单读不出来，请检查清单或换个 --out。') from None
    # 旧清单可能让两页指向同一格。先保留不重切的页实际使用的文件名。
    saved_paths = {inside(work, panel['file'])[1] for page in keep.values() for panel in page['panels']}
    used = {path.stem.rpartition('_')[0].casefold() for path in saved_paths}
    lines, total, whole = [], 0, 0
    tiles, odd, missed = [], [], []   # 总览里的每格、看着不像一格的、页上有画却没切进任何一格的
    for number, (rel, path) in enumerate(pages, 1):
        if path in keep:
            entry = keep[path]
            manifest['pages'].append(entry)
            for panel in entry['panels']:
                _, saved = inside(work, panel['file'])
                label = saved.stem if saved.stem.isascii() else f'p{number}_{panel["index"]:02d}'
                img = read_image(saved)
                tiles.append(tile(label, img, panel.get('odd')))
            continue
        name = path.stem
        suffix = 1
        while name.casefold() in used:
            suffix += 1
            name = f'{path.stem}_{suffix}'
        used.add(name.casefold())
        img = read_image(path)
        hand = a.boxes or by_page.get(rel)
        if hand:   # 自动分格切错的页，照给的框切
            panels, note = hand_boxes(hand, img.shape[1], img.shape[0]), dict(whole_page=False, reason='照你给的框切的')
        else:
            panels, note = layout.find_panels(img, a.direction)
        entry = dict(page=number, source=rel, size=[img.shape[1], img.shape[0]], whole_page=note['whole_page'], reason=note['reason'], panels=[])
        preview = img.copy()
        thick = max(3, img.shape[1] // 250)
        for i, panel in enumerate(panels, 1):
            canvas, ratio = layout.render_panel(img, panel, width, height, a.max_scale)
            file = f'{name}_{i:02d}.png'
            write_image(stage / file, canvas)
            why = '' if hand else checks.odd_cell(img, panel['box'])
            entry['panels'].append(dict(index=i, box=list(panel['box']), file=f'{norm}/{file}', scale=round(ratio, 3), **({'odd': why} if why else {})))   # material spread 照它跳过
            x, y, w, h = panel['box']
            label = f'{name}_{i:02d}' if name.isascii() else f'p{number}_{i:02d}'
            crop = img[y:y + h, x:x + w]
            tiles.append(tile(label, crop, why))
            if why:
                odd.append(f'{label}（{why}）')
            cv2.rectangle(preview, (x, y), (x + w, y + h), (0, 0, 255), thick)
            cv2.putText(preview, str(i), (x + 8, y + 8 + img.shape[1] // 14), cv2.FONT_HERSHEY_SIMPLEX, img.shape[1] / 320, (255, 0, 255), thick + 1)
        write_image(stage / '对照' / f'{name}_对照.jpg', preview, 85)
        if not note['whole_page'] and not hand:
            ph, pw = img.shape[:2]
            have = [p['box'] for p in panels]
            for mx, my, mw, mh in checks.missed_areas(img, have):
                boxes = ';'.join(','.join(f'{v:.2f}' for v in (bx / pw, by / ph, bw / pw, bh / ph)) for bx, by, bw, bh in have)
                missed.append((rel, f'第 {number} 页 {Path(path).name} 约 x {mx / pw:.2f}、y {my / ph:.2f}、宽 {mw / pw:.2f}、高 {mh / ph:.2f}（页面比例）', boxes))
        manifest['pages'].append(entry)
        total += len(panels)
        whole += note['whole_page']
        lines.append(f'第 {number} 页 {Path(path).name}：{len(panels)} 格' + (f'（整页当一格：{note["reason"]}）' if note['whole_page'] else ''))
    write_json(stage / '分格清单.json', manifest)
    sheets = tools.contact_sheets(tiles, stage / '总览', ctx.get('max_width') or 1200)
    publish_pages(work, out, stage, saved_paths | {path for _, path in pages})
    pages = [p for p in pages if p[1] not in keep]
    emit = ctx.get('emit')
    if emit:
        emit('split', pages=len(pages), panels=total, whole_page=whole)
    if a.boxes or by_page:
        lines.append(f'{"照你给的框切的" if a.boxes else f"{len(by_page)} 页照框单子切的、其余照自动切"}，顺序就是你写的顺序；对照图里画着框和号码，看一眼对不对。')
    head = f'分了 {len(pages)} 页，共 {total} 格，每格一张 {width}x{height} 的 PNG（黑底居中，等比缩放，最多放大 {a.max_scale:g} 倍）放在 {norm}/。清单是 {norm}/分格清单.json。'
    tail = (f'\n有 {whole} 页没找到格子，整页当一格，清单里 whole_page 为 true。' if whole else '')
    tail += f'\n每页的对照图（原页上画了框和顺序号）在 {norm}/对照/。先看对照图再用：自动分格对格间没有空隙、只靠黑框线相邻的页，可能分错。'
    if sheets:
        tail += (f'\n每格的原图裁块拼成了 {len(sheets)} 张格子总览：' + '、'.join(f'{norm}/总览/{n}' for n in sheets)
                 + '（一张最多 30 格，宽照你能看的图宽、不超过 1200；每格左上角是文件名去掉 .png，页名带中文的写成 p页号_格号）。认格子、写分镜先看这几张，不用自己写脚本拼图。')
    if odd:
        tail += '\n看着不像一格的（总览里标红）：' + '；'.join(odd[:12]) + ('……' if len(odd) > 12 else '') + '。不用就不放；要用就看对照图，照着手切那一页（--boxes）。'
    if odd or missed:
        tail += '\n上面这几条只是提醒，不等于切错：别的格照用，不要整本重切、也不要自己写脚本切；几页都要手切时写一张框单子，--boxes-file 一条命令切完。'
    for rel_page, where, boxes in missed[:4]:
        tail += (f'\n可能漏切了一格：{where}有画，没进任何一格（也可能只是页边的字或格外的零碎）。打开那一页的对照图看一眼；真是一格的话，'
                 f'在这页现有几格后面补上它的框，按读的顺序排好，重切这一页：panels split {rel_page} --boxes "{boxes};补的那格" --out {norm}')
    return head + '\n' + '\n'.join(lines) + tail, 0


def boxes_file(work, rel, pages):
    """--boxes-file 框.json：{"页文件名或相对路径": "x,y,w,h;x,y,w,h"}，回 {页的相对路径: 框}。好几页要手切时，
    成员原来只能自己写脚本按比例一格格切，反复改。"""
    norm, path = inside(work, rel, '框单子')
    if not path.is_file():
        raise Bad(f'项目里找不到 {norm}。')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        raise Bad(f'{norm} 不是能读的 JSON。写成 {{"00_003.jpg": "0.05,0.02,0.9,0.3;0.05,0.34,0.42,0.3"}}，一页一个键。') from None
    if not isinstance(data, dict) or not data or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise Bad(f'{norm} 要写成 {{"页文件名": "x,y,w,h;x,y,w,h", …}}，键是页的文件名，值是这一页按读的顺序的框。')
    names = {}
    for page_rel, _ in pages:
        names[page_rel] = page_rel
        names.setdefault(Path(page_rel).name, page_rel)
    out, unknown = {}, []
    for key, value in data.items():
        page = names.get(key.replace('\\', '/').strip())
        if page is None:
            unknown.append(key)
        else:
            out[page] = value
    if unknown:
        raise Bad(f'{norm} 里这几页不在要切的页里：{"、".join(unknown[:6])}。键写页的文件名（比如 00_003.jpg）。')
    return out


def hand_boxes(text, width, height):
    """--boxes "x,y,w,h;x,y,w,h"：按读的顺序写；数都不超过 1 时是页面宽高的比例，不然是像素。回 [{'box': (x, y, w, h)}]（像素，整数）。"""
    import math
    rows = [r for r in str(text).replace('；', ';').split(';') if r.strip()]
    if not rows or len(rows) > 60:
        raise Bad('--boxes 写成 "x,y,w,h;x,y,w,h"，按读的顺序，一页最多 60 格。')
    vals = []
    for r in rows:
        try:
            v = [float(x) for x in r.replace('，', ',').split(',')]
        except ValueError:
            raise Bad(f'--boxes 里的 {r.strip()!r} 要是 4 个用逗号隔开的数（x,y,w,h）。') from None
        if len(v) != 4 or not all(math.isfinite(x) and x >= 0 for x in v):
            raise Bad(f'--boxes 里的 {r.strip()!r} 要是 4 个不小于 0 的数（x,y,w,h）。')
        vals.append(v)
    ratio = max(x for v in vals for x in v) <= 1
    out = []
    for v, r in zip(vals, rows):
        x, y, w, h = (v[0] * width, v[1] * height, v[2] * width, v[3] * height) if ratio else v
        x, y, w, h = round(x), round(y), round(w), round(h)
        if w < 8 or h < 8:
            raise Bad(f'--boxes 里的 {r.strip()!r} 太小了（不到 8 像素宽或高）。')
        if x + w > width + 1 or y + h > height + 1:
            raise Bad(f'--boxes 里的 {r.strip()!r} 出了页面（这页 {width}x{height}）。')
        out.append(dict(box=(x, y, min(w, width - x), min(h, height - y))))
    return out


def cmd_stitch(a, ctx):
    work = ctx['work']
    firsts, seconds = list_images(work, a.first), list_images(work, a.second)
    if len(firsts) != 1 or len(seconds) != 1:
        raise Bad('stitch 要两个图片文件（每个参数写一张图），不要写文件夹。')
    first, second = firsts[0][1], seconds[0][1]
    img_a, img_b = read_image(first), read_image(second)
    result = tools.stitch(img_a, img_b, a.order, a.align, a.gap, a.fill)
    default = f'拼页/{Path(first).stem}+{Path(second).stem}.png'
    norm, path = out_folder(work, a.out, default)
    if path.exists() and any(path.samefile(src) for src in (first, second)):
        raise Bad('拼页会覆盖原图，请换个 --out。')
    write_image(path, result)
    side = ('右', '左') if a.order == 'rtl' else ('左', '右')
    return (f'拼好了：{norm}，{result.shape[1]}x{result.shape[0]}。{Path(first).name}（先读的页）放{side[0]}边，{Path(second).name} 放{side[1]}边'
            f'（--order {a.order}）；高度不一样时按 --align {a.align} 处理。'), 0


def cmd_slice(a, ctx):
    work = ctx['work']
    pages = list_images(work, a.src)
    if len(pages) != 1:
        raise Bad('slice 一次切一张长图，请写图片文件，不要写文件夹。')
    rel, path = pages[0]
    img = read_image(path)
    cuts, notes = tools.slice_strip(img, a.height, a.min_gap)
    norm, out = out_folder(work, a.out, f'切页/{Path(path).stem}')
    lines = []
    for n, (y0, y1) in enumerate(cuts, 1):
        file = f'{Path(path).stem}_{n:02d}.png'
        write_image(out / file, img[y0:y1])
        lines.append(f'{norm}/{file}：第 {y0} 到 {y1} 行（高 {y1 - y0}）')
    emit = ctx.get('emit')
    if emit:
        emit('sliced', parts=len(cuts))
    text = f'{Path(path).name}（{img.shape[1]}x{img.shape[0]}）在空白处切成 {len(cuts)} 段，放在 {norm}/：\n' + '\n'.join(lines)
    if len(cuts) == 1:
        text += '\n没有切：这张图里没找到够宽的整行空白，或者本来就不到一段的高度。可以用 --height 调小每段高度，或 --min-gap 调小要求的空白宽度。'
    return text + ''.join('\n注意：' + n for n in notes) + '\n只在整行同色的空白带里切，不会切到画面或对白气泡中间。', 0


def cmd_check(a, ctx):
    work = ctx['work']
    if not 0 < a.tol < 1:
        raise Bad('--tol 写 0 到 1 之间的小数，例如 0.05 表示宽度差 5% 以内算正常。')
    pages = list_images(work, a.src)
    rep = checks.check_pages(pages, a.tol)
    problems = 0
    out = [f'检查了 {len(pages)} 张图。']
    if rep['unreadable']:
        problems += len(rep['unreadable'])
        out += [f'读不了：{n}（{why}）' for n, why in rep['unreadable'].items()]
    if rep['outliers']:
        problems += len(rep['outliers'])
        out += [f'尺寸异常：{n}（{why}）' for n, why in rep['outliers'].items()]
    if rep['blank']:
        problems += len(rep['blank'])
        out += [f'几乎全{"白" if k == "white" else "黑"}：{n}' for n, k in rep['blank'].items()]
    if rep['duplicates']:
        problems += len(rep['duplicates'])
        out += [f'重复的页：{x} 和 {y}' for x, y in rep['duplicates']]
    for m in rep['watermarks']:
        problems += 1
        x, y, w, h = m['box']
        out.append(f'疑似水印：{m["corner"]}角（{m["size"][0]}x{m["size"][1]} 的图里，约 x={x} y={y} 宽{w} 高{h} 处）在 {len(m["names"])}/{m["pages"]} 张同尺寸的页上有同样的图案，例如 {m["names"][0]}')
    if not problems:
        out.append('没发现异常：尺寸一致，没有近乎空白的页，没有重复页，也没有角落里重复的图案。')
    else:
        out.append(f'共 {problems} 处。尺寸和空白页看页面本身；水印只在同尺寸的页至少 3 张时才查，要自己看一眼角落确认。')
    return '\n'.join(out), 0


COMMANDS = dict(split=cmd_split, stitch=cmd_stitch, slice=cmd_slice, check=cmd_check)


def run(args, ctx):
    if args and args[0] in ('help', '--help', '-h'):
        return USAGE, 0
    if args and args[0] in COMMANDS and args[1:2] in (['help'], ['-h'], ['--help']):   # 「panels split --help」是在看写法
        return USAGE, 0
    if not args or args[0] not in COMMANDS:
        return USAGE, 1
    try:
        a = parser().parse_args(args)
        need()
        return COMMANDS[a.cmd](a, ctx)
    except Bad as error:
        return str(error), 1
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
