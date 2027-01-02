"""出图：look（每镜一张静帧、联系表、站位俯视图、文字体检）和 film（预演小片，显卡编码，按镜缓存，能接着出）。"""
import csv
import errno
import hashlib
import queue
import threading
import json
import math
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import framing as fr
from . import geom as g
from . import render as rd
from . import scene as sc
from .scene import Bad

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
ENCODERS = (('h264_videotoolbox', 'h264_nvenc', 'h264_qsv', 'h264_amf') if sys.platform == 'darwin'
            else ('h264_nvenc', 'h264_qsv', 'h264_amf', 'h264_videotoolbox'))   # 先挨个试显卡或核显编码
CPU = 'libx264'   # 都起不来退回处理器（没有独立显卡的电脑也要出得了片），画质档、分辨率、帧率和显卡出的一样
_GOOD = {}
BUDGET = float(os.environ.get('PREVIS_BUDGET') or 85)   # 一次调用最多出多少秒的活，剩下的下次接着出（插件一次要在两分钟内回话）
CAM_COLORS = [(230, 70, 60), (60, 120, 230), (40, 170, 90), (220, 150, 30), (150, 80, 200), (30, 170, 180), (200, 90, 150), (120, 120, 120)]


def size_of(doc, spec, default_w):
    asp = sc.aspect(doc)
    if spec:
        m = re.fullmatch(r'\s*(\d{2,4})\s*[xX×*]\s*(\d{2,4})\s*', str(spec))
        if not m:
            raise Bad('--size 写成 宽x高，比如 1280x720。')
        w, h = int(m.group(1)), int(m.group(2))
    else:
        w = default_w if asp >= 1 else int(round(default_w * asp / (16 / 9)))
        h = int(round(w / asp))
    w, h = max(64, min(1920, w)) // 2 * 2, max(64, min(1920, h)) // 2 * 2
    return w, h


STYLES = {'糙': 'rough', 'rough': 'rough', '色块': 'rough', '人偶': 'detail', '细': 'detail', '小人': 'detail', '关节': 'detail', 'detail': 'detail', 'person': 'detail',
          '方块': 'block', 'block': 'block', '积木': 'block'}


def style_of(opts):
    v = opts.get('style')
    if v in (None, ''):
        return None
    if v not in STYLES:
        raise Bad('--style 写 糙（默认：人是几块同色方块，家具整件一块，摆设不画）、细（带胳膊手脚和五官的小人，家具画全）或 方块（一个人就一块）。')
    return STYLES[v]


def frame_rgb(doc, shot, start, t_local, w, h, detail=1, t_obj=None, style=None, shake_t=None, cache=None):
    """镜内第 t_local 秒的画面；t_obj 给了就按它摆人和东西（一拍二时人比镜头慢半拍更新）。
    cache 给一个 dict（出片时一镜一个）：镜头没动的帧，墙、地、家具这些不动的只画一次，每帧只在上面画会动的人和东西。"""
    c = sc.camera_at(doc, shot, t_local, shake_t)
    cam = rd.Cam(c['pos'], c['look_at'], c.get('rot'), c['lens'], c.get('sensor', 36), c.get('roll', 0))
    look = c['look_at'] if c.get('look_at') is not None else g.add(cam.pos, g.scale(cam.f, 5.0))
    t = start + (t_local if t_obj is None else t_obj)
    world = doc.get('world') or {}
    amb = float(world.get('ambient', sc.WORLD['ambient']) if isinstance(world.get('ambient', 0.45), (int, float)) else 0.45)
    amb = max(0.0, min(1.0, amb))
    sky = world.get('sky') or sc.WORLD['sky']
    # 运镜时每帧都要重画背景，直接把人物和布景一起画，省去分层复制和第二次描边。
    if cache is None or rd.np is None or shot.get('keys'):
        polys, lights, _ = sc.polygons(doc, t, detail, style, (cam.pos, look))
        polys = sc.ground_polys(doc, cam.pos) + polys
        tris = rd.prepare(polys, cam, w, h, lights or sc.DEFAULT_LIGHTS, amb, sc.draw_of(doc, style) != 'detail')
        return rd.raster(tris, w, h, sky)
    if 'moving' not in cache:
        cache['moving'] = sc.moving_ids(doc)
    sig = repr((tuple(round(x, 6) for x in cam.pos), tuple(round(x, 6) for x in cam.f), tuple(round(x, 6) for x in cam.u), cam.lens, w, h, style))
    if cache.get('sig') != sig:
        polys, lights, _ = sc.polygons(doc, t, detail, style, (cam.pos, look), skip=cache['moving'])
        polys = sc.ground_polys(doc, cam.pos) + polys
        cache['lights'] = lights or sc.DEFAULT_LIGHTS
        keep = {}
        rd.raster(rd.prepare(polys, cam, w, h, cache['lights'], amb, sc.draw_of(doc, style) != 'detail'), w, h, sky, outline=True, keep=keep)
        cache['layers'], cache['sig'] = (*keep['layers'], keep['outlined']), sig
    polys, _, _ = sc.polygons(doc, t, detail, style, (cam.pos, look), only=cache['moving'])
    tris = rd.prepare(polys, cam, w, h, cache['lights'], amb, sc.draw_of(doc, style) != 'detail')
    return rd.raster(tris, w, h, sky, base=cache['layers'])


def out_dir(ctx, name):
    return sc.safe_dir(ctx['work'], f'{sc.OUT}/{name}')


def rel(ctx, p):
    return Path(p).resolve().relative_to(Path(ctx['work']).resolve()).as_posix()


# ---------- look ----------

def plan_view(doc, w, h):
    """从正上方往下看的站位图：人、东西、每个镜头的位置和朝向（镜号用数字标）。"""
    people = [sc.num3(o.get('pos')) for o in doc['objects'] if o.get('kind') == 'person' and not o.get('parent')]
    paths = []
    for o in doc['objects']:
        if o.get('kind') != 'person' or o.get('parent'):
            continue
        path = [sc.num3(o.get('pos'))]
        for key in o.get('keys', []):
            if key.get('pos') and sc.num3(key['pos']) != path[-1]:
                path.append(sc.num3(key['pos']))
        if len(path) > 1:
            paths.append((path, g.rgb(o.get('color') or '#555555')))
            people.extend(path[1:])
    pts = list(people)
    if people and not paths:   # 有走位时只框住人的路径，远处的机位标在图边。
        px, py = sum(p[0] for p in people) / len(people), sum(p[1] for p in people) / len(people)
        near = lambda q: math.hypot(q[0] - px, q[1] - py) < 3.0 + max(math.hypot(p[0] - px, p[1] - py) for p in people)
        for c in doc['cameras']:
            q = sc.num3(c.get('pos'))
            if near(q):
                pts.append(q)
    elif not people:
        for o in doc['objects']:
            if not o.get('parent') and o.get('kind') not in ('light', 'plane'):
                pts.append(sc.num3(o.get('pos')))
        for c in doc['cameras']:
            pts.append(sc.num3(c.get('pos')))
    if not pts:
        pts = [(0, 0, 0)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    span = max(max(xs) - min(xs) + 1.2, (max(ys) - min(ys) + 1.2) * w / h, 3.5) * 1.15
    height = 200.0
    lens = 36.0 * height / span
    cam = rd.Cam((cx, cy - 0.001, height), (cx, cy, 0), None, lens, 36.0)
    polys, lights, _ = sc.polygons(doc, 0.0, view=(cam.pos, (cx, cy, 0)))   # 从上往下看：天花板这类 cutaway 自己隐身
    polys = sc.ground_polys(doc, cam.pos) + polys
    tris = rd.prepare(polys, cam, w, h, [{'type': 'sun', 'pos': (0, 0, 1), 'dir': (0, 0, 1), 'power': 0.55, 'rgb': (255, 255, 255), 'cone': 45}], 0.5)
    img = bytearray(rd.raster(tris, w, h, '#dfe3e6'))
    labels = []
    for n, shot in enumerate(doc['shots']):
        col = CAM_COLORS[n % len(CAM_COLORS)]
        try:
            c = sc.camera_at(doc, shot, 0)
        except Bad:
            continue
        p = cam.project(c['pos'], w, h)
        look = c['look_at'] if c['look_at'] is not None else g.add(c['pos'], g.app(g.euler(c['rot']), (0, 0, -2)))
        q = cam.project(look, w, h)
        if not p:
            continue
        if not (8 <= p[0] <= w - 8 and 8 <= p[1] <= h - 8) and q:   # 镜头在图外：沿着朝向那条线贴到图边上
            k = 1.0
            for _ in range(40):
                k *= 0.9
                pp = (q[0] + (p[0] - q[0]) * k, q[1] + (p[1] - q[1]) * k)
                if 8 <= pp[0] <= w - 8 and 8 <= pp[1] <= h - 8:
                    break
            p = (pp[0], pp[1], p[2])
        if q:
            line(img, w, h, p[0], p[1], q[0], q[1], col)
        rd.fill_rect(img, w, h, int(p[0]) - 4, int(p[1]) - 4, 9, 9, col)
        width = (4 * len(str(n + 1)) + 1) * 2
        x = max(3, min(w - width, int(p[0]) + 7))
        for offset in (0, -17, 17, -34, 34, -51, 51):
            y = max(3, min(h - 14, int(p[1]) - 3 + offset))
            if all(abs(x - a) > max(width, b) or abs(y - c) >= 16 for a, b, c, _, _ in labels):
                break
        labels.append((x, width, y, col, n + 1))
    for x, _, y, col, n in labels:
        rd.draw_digits(img, w, h, n, x, y, 2, (255, 255, 255), col)
    for i, (path, col) in enumerate(paths):
        # 两个人走同一路线时把轨迹错开几个像素。
        offset = (i % 3 - 1) * 4 if len(paths) > 1 else 0
        points = [cam.project(p, w, h) for p in path]
        for a, b in zip(points, points[1:]):
            if a and b:
                line(img, w, h, a[0], a[1] + offset, b[0], b[1] + offset, col)
        end = points[-1]
        if end:
            rd.fill_rect(img, w, h, int(end[0]) - 3, int(end[1]) + offset - 3, 7, 7, col)
    for p in fr.people_at(doc, 0).values():
        a = cam.project(p['face'], w, h)
        b = cam.project(g.add(p['face'], g.scale(p['gaze'], 0.45)), w, h)
        if a and b:
            line(img, w, h, *a[:2], *b[:2], (27, 33, 41))
            rd.fill_rect(img, w, h, int(b[0]) - 2, int(b[1]) - 2, 5, 5, (27, 33, 41))
    label_people(img, w, h, cam, doc, labels)
    return bytes(img)


FONT_NAMES = ('msyh.ttc', 'PingFang.ttc', 'Hiragino Sans GB.ttc', 'STHeiti Medium.ttc', 'Songti.ttc', 'Arial Unicode.ttf', 'NotoSansCJK-Regular.ttc', 'NotoSansSC-VF.ttf', 'simhei.ttf', 'wqy-microhei.ttc')


def font_path():
    """系统字体文件夹里一份能写中文的字体（只读）；找不到回 None。"""
    if sys.platform == 'win32':
        roots = [Path(os.environ.get('SystemRoot') or os.environ.get('WINDIR') or 'C:/Windows/') / 'Fonts']
    elif sys.platform == 'darwin':
        roots = [Path('/System/Library/Fonts'), Path('/System/Library/Fonts/Supplemental'), Path('/Library/Fonts'), Path.home() / 'Library' / 'Fonts']
    else:
        roots = [Path('/usr/share/fonts'), Path('/usr/local/share/fonts'), Path.home() / '.local' / 'share' / 'fonts']
    for root in roots:
        for name in FONT_NAMES:
            if (root / name).is_file():
                return root / name
        if root.is_dir() and sys.platform not in ('win32', 'darwin'):
            for name in FONT_NAMES:
                hit = next(root.rglob(name), None)
                if hit:
                    return hit
    return None


def label_people(img, w, h, cam, doc, labels=()):
    """站位图上在每个人旁边写名字（要 Pillow 和一份中文字体；缺一样就不写，回 False）。"""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return False
    fp = font_path()
    if fp is None:
        return False
    fs = max(11, min(w // 40, h // 10, 20))
    try:
        font = ImageFont.truetype(str(fp), fs)
    except OSError:
        return False
    im = Image.frombytes('RGB', (w, h), bytes(img))
    dr = ImageDraw.Draw(im)
    xfs = sc.world_xf(doc, 0.0)
    placed = [(x - 3, y - 3, x + width + 3, y + 16) for x, width, y, _, _ in labels]
    for o in doc['objects']:
        if o.get('kind') != 'person' or o['id'] not in xfs:
            continue
        p = cam.project(xfs[o['id']][0].o, w, h)
        if not p:
            continue
        text = str(o.get('name'))[:8]
        tw = dr.textlength(text, font=font)
        x = max(3, min(int(w - tw - 4), int(p[0] - tw / 2)))
        for offset in (-2, 1, -3, 2, -4, 3, -5, 4):
            y = max(3, min(h - fs - 6, int(p[1]) + offset * (fs + 4)))
            if all(x >= bx1 or x + tw <= bx0 or y >= by1 or y + fs + 2 <= by0 for bx0, by0, bx1, by1 in placed):
                break
        placed.append((x, y, x + tw, y + fs + 2))
        dr.text((x, y), text, font=font, fill=(20, 20, 20), stroke_width=2, stroke_fill=(255, 255, 255))
    img[:] = im.tobytes()
    return True


def color_word(hexcolor):
    r, g_, b = g.rgb(hexcolor)
    names = {'红': (192, 80, 77), '橙': (200, 120, 79), '黄': (201, 164, 60), '绿': (122, 163, 90), '青': (90, 163, 160), '蓝': (79, 127, 168),
             '紫': (163, 90, 140), '棕': (140, 106, 79), '灰': (128, 128, 128), '白': (230, 230, 230), '黑': (50, 50, 50)}
    return min(names, key=lambda k: sum((a - b_) ** 2 for a, b_ in zip(names[k], (r, g_, b))))


def line(img, w, h, x0, y0, x1, y1, col):
    n = int(max(abs(x1 - x0), abs(y1 - y0))) + 1
    pix = bytes(col)
    for i in range(n + 1):
        t = i / n
        x, y = int(x0 + (x1 - x0) * t), int(y0 + (y1 - y0) * t)
        for dx, dy in ((0, 0), (1, 0), (0, 1)):
            if 0 <= x + dx < w and 0 <= y + dy < h:
                k = ((y + dy) * w + x + dx) * 3
                img[k:k + 3] = pix


def caption(img, shot, w, h):
    text = shot.get('caption')
    if not isinstance(text, str) or not text.strip():
        return
    try:
        from PIL import Image, ImageDraw, ImageFont
        fp = font_path()
        if not fp:
            raise Bad('没有中文字体，无法标出台词。请安装字体或用 --clean 出无字版。')
        font = ImageFont.truetype(str(fp), max(8, w // 36))
    except (ImportError, OSError):
        raise Bad('画台词需要 Pillow 和中文字体。也可以用 --clean 出无字版。')
    canvas = Image.frombytes('RGB', (w, h), bytes(img))
    draw = ImageDraw.Draw(canvas)
    lines, row = [], ''
    for c in ' '.join(text[:64].split()):
        if row and draw.textlength(row + c, font=font) > w * 0.92:
            lines.append(row)
            row = ''
        row += c
    lines.append(row)
    draw.multiline_text((w // 30, h - (font.size + 5) * len(lines) - 4), '\n'.join(lines),
                        fill='white', font=font, stroke_width=1, stroke_fill='black')
    img[:] = canvas.tobytes()


def cast_strip(doc, width):
    """在联系表上方用人物的原色标名字，不盖住画面。"""
    people = [o for o in doc['objects'] if o.get('kind') == 'person' and not o.get('hidden')]
    if len(people) < 2:
        return b''
    try:
        from PIL import Image, ImageDraw, ImageFont
        fp = font_path()
        if not fp:
            return b''
        size = max(12, min(width // 48, 20))
        font = ImageFont.truetype(str(fp), size)
    except (ImportError, OSError):
        return b''
    bar = Image.new('RGB', (width, size + 12), (40, 40, 44))
    dr = ImageDraw.Draw(bar)
    x = 8
    for person in people:
        name = ' '.join(str(person.get('name', '')).split())[:12]
        end = x + size + 6 + int(dr.textlength(name, font=font))
        if end > width - 6:
            return b''  # 不给不完整的图例，仍能在站位图上按名字看。
        dr.rectangle((x, 6, x + size - 1, 5 + size), fill=g.rgb(person.get('color')))
        dr.text((x + size + 6, 5), name, font=font, fill='white')
        x = end + size
    return bar.tobytes()


def sheet_tile(rgb, w, h, number, seconds, name=''):
    # 标在缩小后的图片上，保证每一格的字号相同。
    try:
        from PIL import Image, ImageDraw, ImageFont
        fp = font_path()
        if fp:
            font = ImageFont.truetype(str(fp), max(11, min(20, w // 25)))
            im = Image.frombytes('RGB', (w, h), rgb)
            draw = ImageDraw.Draw(im)
            label = ' '.join(str(name).split())[:12]
            while label and draw.textlength(f'镜{number} {label}  {seconds:.2f} 秒', font=font) > w * 0.68:
                label = label[:-1]
            title = f'镜{number} {label}  {seconds:.2f} 秒'
            box = draw.textbbox((6, 3), title, font=font)
            draw.rectangle((0, 0, box[2] + 6, box[3] + 4), fill=(25, 30, 38))
            draw.text((6, 3), title, font=font, fill='white')
            return im.tobytes(), w, h
    except (ImportError, OSError):
        pass
    img = bytearray(rgb)
    rd.draw_digits(img, w, h, f'{number}#{round(seconds * 100)}', 4, 4, 2)
    return bytes(img), w, h


def has_motion(doc, shot, start):
    if shot.get('keys'):
        return True
    end = start + sc.dur(shot)
    for o in doc['objects']:
        if o.get('keys') and (any(start < k['t'] < end for k in o['keys']) or
                              sc.state_at(o, start) != sc.state_at(o, end)):
            return True
    return False


def look(ctx, doc, name, opts, checked=False):
    t_begin = time.monotonic()
    folder = out_dir(ctx, name)
    w, h = size_of(doc, opts.get('size'), 1280)
    starts, total = sc.shot_starts(doc)
    shots = doc['shots']
    pick = None
    if opts.get('shot'):
        from .cmds import find_shot
        pick = find_shot(doc, opts['shot'])
    lines, files = [], []
    style = style_of(opts)
    maxw = max(128, int(ctx.get('max_width') or 1200))
    if opts.get('motion') and len(shots) > 24:
        maxw = min(maxw, 512)
    samples = bool(opts.get('motion'))
    fps = doc.get('fps') or 24
    cols = 3 if samples else (2 if sc.aspect(doc) >= 1 else 4)
    tw = min(maxw, 1200) // cols // 2 * 2
    th = int(round(tw / sc.aspect(doc))) // 2 * 2
    tiles = []
    for n, shot in enumerate(shots):
        if pick is not None and shot is not pick:
            continue
        d = sc.dur(shot)
        at = num_arg(opts['at'], '--at') if opts.get('at') and pick is not None else d / 2
        count = sc.frame_count(shot, starts[n], fps)
        at = count // 2 / fps if samples else max(0.0, min(d, at))
        def sample_frame(t, width, height, detail=1):
            shake = math.floor(t) if samples and shot.get('handheld') == 'breath' else None
            return frame_rgb(doc, shot, starts[n], t, width, height, detail=detail, style=style, shake_t=shake)
        rgb = sample_frame(at, w, h, detail=2)
        img = bytearray(rgb)
        if not opts.get('clean'):
            caption(img, shot, w, h)
        unnumbered = bytes(img)
        rd.draw_digits(img, w, h, n + 1, 12, 12, 4)
        p = folder / f'镜{n + 1}.png'
        p.write_bytes(rd.png_bytes(bytes(img), w, h))
        files.append(rel(ctx, p))
        # 缩略图要保留画面四边，不能把贴边的人裁掉。
        try:
            from PIL import Image
            small = Image.frombytes('RGB', (w, h), unnumbered).resize((tw, th)).tobytes()
            sw, shh = tw, th
        except ImportError:
            small, sw, shh = rd.downscale(unnumbered, w, h, max(1, math.ceil(w / tw)))
        if samples:
            fixed = shot.get('handheld') in (None, 'none') and not has_motion(doc, shot, starts[n])
            def sample(t):
                if fixed or t == at:
                    return sheet_tile(small, sw, shh, n + 1, t, name=shot.get('name', ''))
                frame = bytearray(sample_frame(t, tw, th))
                if not opts.get('clean'):
                    caption(frame, shot, tw, th)
                return sheet_tile(bytes(frame), tw, th, n + 1, t, name=shot.get('name', ''))
            tiles.extend([sample(0), sample(at), sample((count - 1) / fps)])
        else:
            tiles.append(sheet_tile(small, sw, shh, n + 1, at, name=shot.get('name', '')))
        cams = {c['id']: c for c in doc['cameras']}
        c = cams.get(shot.get('camera'), {})
        text, _, _ = fr.inspect(doc, shot, starts[n], at, sc.aspect(doc), style=style)
        mv = shot.get('move') or ('固定' if not shot.get('keys') else '自定义')
        lines.append(f'镜{n + 1}「{shot.get("name")}」{c.get("name", "")} {float(c.get("lens") or 35):g}mm，{d:g} 秒，{mv}（整场 {starts[n]:g}～{starts[n] + d:g} 秒）：{text}')
    if not shots:
        lines.append('还没有分镜。先 previs shot 场景 --rig 两人中景 --on 甲 --with 乙，或者 --coverage 正反打。')
    warn = [] if checked else review(doc, None if pick is None else [shots.index(pick)], style)
    sheet = None
    if tiles and (pick is None or samples):
        wide_plan = pick is None and samples and sc.aspect(doc) >= 1
        if pick is None and not wide_plan:
            tiles.append((plan_view(doc, tw, th), tw, th))
        rows = (len(tiles) + cols - 1) // cols + int(wide_plan)
        cw, ch = cols * tw + (cols + 1) * 6, rows * th + (rows + 1) * 6
        canvas = bytearray(bytes((40, 40, 44)) * cw * ch)
        for i, (img, sw, shh) in enumerate(tiles):
            r, cidx = divmod(i, cols)
            rd.paste(canvas, cw, img, min(sw, tw), min(shh, th), 6 + cidx * (tw + 6), 6 + r * (th + 6)) if (sw, shh) == (tw, th) else \
                rd.paste(canvas, cw, crop(img, sw, shh, tw, th), tw, th, 6 + cidx * (tw + 6), 6 + r * (th + 6))
        if wide_plan:
            # 每镜的三格占满一行。站位图独占末行，保持联系表总尺寸不变。
            rd.paste(canvas, cw, plan_view(doc, cw - 12, th), cw - 12, th, 6, ch - th - 6)
        bar = cast_strip(doc, cw)
        if bar:
            canvas[:0] = bar
            ch += len(bar) // (cw * 3)
        p = folder / ('联系表.png' if pick is None else f'镜{shots.index(pick) + 1}_动作.png')
        p.write_bytes(rd.png_bytes(bytes(canvas), cw, ch))
        sheet = rel(ctx, p)
        files.append(sheet)
    if callable(ctx.get('emit')):
        for f in files:
            ctx['emit']('made', file=f)
    ppl = [o for o in doc['objects'] if o.get('kind') == 'person']
    out = [f'白模「{name}」，{len(shots)} 镜共 {total:g} 秒。' + (f'人的衣服颜色：{"，".join(o["name"] + color_word(o.get("color")) for o in ppl)}。' if ppl else '')]
    out += lines
    if sheet and pick is not None:
        out.append(f'本镜首帧、中间帧和末帧在「{sheet}」。')
    elif sheet:
        out.append(f'联系表（每镜中间一帧，开启 motion 后每镜另有首尾两帧，左上角标出镜号、镜名和镜内秒数。最后一格是俯视图，彩色数字标机位，黑线标脸朝向，人物同色线标走位）：{sheet}。打开这一张就能看全，不用一张张开。')
    elif files:
        out.append(f'静帧：{files[0]}')
    if warn:
        out.append('要注意：' + ' '.join(dict.fromkeys(warn)))
    out.append(f'用了 {time.monotonic() - t_begin:.1f} 秒。下一步：要改就 previs set 场景 名字 键=值（人：at、near、face、pose、sit；镜：rig、on、angle、dur、move、lens）；没问题就 previs film {name} 出预演小片。')
    return '\n'.join(out)


def num_arg(v, what):
    from .cmds import num
    return num(v, what, 0, 36000)


def review(doc, picked=None, style=None):
    """不出图，只核对：每镜抽五个时刻看挡脸、出画、切头、扎墙，相邻两镜看越轴。回问题列表（空就是没问题）。"""
    starts, _ = sc.shot_starts(doc)
    issues, orders, setups = [], [], []
    for n, shot in enumerate(doc['shots']):
        if picked is not None and n not in picked:
            continue
        d = sc.dur(shot)
        found, o0, o1 = {}, {}, {}
        for k in range(5):
            tk = d * k / 4
            try:
                _, o_k, iss = fr.inspect(doc, shot, starts[n], tk, sc.aspect(doc), 640, style)
            except Bad as e:
                iss, o_k = [str(e)], {}
            if k == 0:
                o0 = o_k
            if k == 4:
                o1 = o_k
            for x in iss:
                found.setdefault(x, []).append(f'{tk:g}')
        orders.append((n, o0, o1))
        # 两个不同景别或主角的静机位，实际位置、方向和视角却几乎没变。
        framing = shot.get('framing') or {}
        if framing and not shot.get('keys') and o0:
            c = sc.camera_at(doc, shot, d / 2)
            if c.get('look_at') is not None:
                aim = g.norm(g.sub(c['look_at'], c['pos']))
                zoom = c['lens'] / c.get('sensor', 36)
                intent = (framing.get('rig'), framing.get('on'))
                for prev, pos, vec, scale, target in setups:
                    if (target != intent and math.dist(pos, c['pos']) < 0.2 and g.dot(vec, aim) > 0.995
                            and abs(scale - zoom) < zoom * 0.08):
                        issues.append(f'镜{prev}和镜{n + 1}预定的景别或主角不同，机位和视角却很接近，请核对。')
                        break
                setups.append((n + 1, c['pos'], aim, zoom, intent))
        if found:
            issues.append(f'镜{n + 1}「{shot.get("name")}」：' + '，'.join(f'{x}（第 {"、".join(ts)} 秒）' for x, ts in found.items()) + '。')
    for i in range(1, len(orders)):
        if orders[i][0] != orders[i - 1][0] + 1:
            continue
        for _, p, q in fr.axis_jumps([orders[i - 1][2], orders[i][1]]):
            issues.append(f'镜{orders[i - 1][0] + 1} 接 镜{orders[i][0] + 1}：{p} 和 {q} 左右换了位置，越轴了。')
    return issues


def crop(img, w, h, tw, th):
    out = bytearray(bytes((40, 40, 44)) * tw * th)
    for y in range(min(h, th)):
        out[y * tw * 3:(y * tw + min(w, tw)) * 3] = img[y * w * 3:(y * w + min(w, tw)) * 3]
    return bytes(out)


# ---------- film ----------

class Writer:
    """后台线程送帧并读错误。编码器提前退出就切换，只有真的等到截止时间才报超时。"""

    def __init__(self, path, w, h, fps, enc, deadline=None, stride=1):
        self.path, self.count = Path(path), 0
        self.deadline = deadline or (time.monotonic() + 110)
        self.err = None
        self.sent = 0
        self.diagnostic = b''
        self.stopped = threading.Event()
        q = {'h264_nvenc': ['-preset', 'p4', '-rc', 'vbr', '-cq', '23', '-b:v', '0'],
             'h264_qsv': ['-preset', 'medium', '-global_quality', '23'],
             'h264_amf': ['-quality', 'balanced', '-rc', 'cqp', '-qp_i', '22', '-qp_p', '24'],
             'h264_videotoolbox': ['-q:v', '60'], CPU: ['-preset', 'veryfast', '-crf', '23']}[enc]
        pix = 'nv12' if enc == 'h264_qsv' else 'yuv420p'
        filters = 'scale=out_color_matrix=bt709:out_range=tv'
        if stride > 1:
            filters += f',fps={fps}'
        cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-n', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{w}x{h}', '-r', str(fps // stride), '-i', '-',
               '-vf', filters, '-c:v', enc, *q, '-pix_fmt', pix, '-g', str(int(fps)),
               '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-movflags', '+faststart', '-an', str(self.path)]
        try:
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=HIDE)
        except FileNotFoundError:
            raise sc.EncoderMissing('这台电脑找不到 ffmpeg，出不了预演小片。静帧（previs look）照样能出。')
        except OSError as e:
            raise sc.EncoderMissing(f'无法启动 ffmpeg，预演小片没出成。{e.strerror}') from e
        self.q = queue.Queue(maxsize=6)
        self.pump = threading.Thread(target=self._pump, daemon=True)
        self.reader = threading.Thread(target=self._read_errors, daemon=True)
        self.reader.start()
        self.pump.start()

    def _read_errors(self):
        # 驱动可能连续输出很多行。边送帧边排空管道，只保留开头的诊断。
        with self.proc.stderr as stream:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                if len(self.diagnostic) < 8192:
                    self.diagnostic += chunk[:8192 - len(self.diagnostic)]

    def _pump(self):
        try:
            while not self.stopped.is_set():
                item = self.q.get()
                if item is None:
                    break
                self.proc.stdin.write(item)
                self.sent += 1
        except (OSError, ValueError) as e:
            self.err = e
        finally:
            try:
                self.proc.stdin.close()
            except (OSError, ValueError) as e:
                self.err = self.err or e

    def left(self):
        return max(0.0, self.deadline - time.monotonic())

    def reason(self):
        rows = self.diagnostic.decode('utf-8', 'replace').splitlines()
        detail = ' '.join(row.strip() for row in rows if row.strip())[:260]
        return detail or str(self.err or '编码器没有给出诊断信息')

    def failed(self):
        try:
            self.proc.wait(timeout=min(2, self.left()))
        except subprocess.TimeoutExpired:
            pass
        code = self.proc.returncode
        self.abort()
        status = f'退出码 {code}' if code is not None else '输入管道已断开'
        raise EncodeFail(f'{status}，已送入 {self.sent} 帧。{self.reason()}')

    def timeout(self, phase):
        if self.err is not None or self.proc.returncode not in (0, None):
            self.failed()
        self.abort()
        raise Busy(f'{phase}超时，已送入 {self.sent} 帧。{self.reason()}')

    def _enqueue(self, item):
        # 不能一次等到总截止时间。写线程若在队列已满时退出，之后就没人取帧了。
        while True:
            if self.err is not None or self.proc.returncode is not None:
                self.failed()
            if not self.left():
                self.timeout('等待编码器接收画面')
            try:
                self.q.put(item, timeout=min(0.1, self.left()))
                return
            except queue.Full:
                continue

    def put(self, rgb):
        self._enqueue(rgb)
        self.count += 1

    def close(self):
        self._enqueue(None)
        self.pump.join(timeout=self.left())
        if self.pump.is_alive():
            self.timeout('送入最后一帧')
        if self.err is not None:
            self.failed()
        try:
            self.proc.wait(timeout=self.left())
        except subprocess.TimeoutExpired:
            self.timeout('等待编码器写完文件')
        self.reader.join(timeout=1)
        if self.proc.returncode != 0 or not self.path.is_file() or not self.path.stat().st_size:
            self.failed()

    def abort(self):
        if self.stopped.is_set():
            return
        self.stopped.set()
        try:
            self.q.put_nowait(None)
        except queue.Full:
            pass
        try:
            if self.proc.returncode is None:
                self.proc.kill()
            self.proc.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired) as exc:
            if self.proc.poll() is None:
                raise sc.EncoderUnconfirmed('未能确认本次编码器已经退出。请先核查原任务，暂勿重试。') from exc
        self.pump.join(timeout=0.2)
        self.reader.join(timeout=0.2)


class EncodeFail(Exception):
    pass


class Busy(Exception):
    """本次操作超时。没有证据时不推断显卡被占用。"""


def busy_text(name, made, reason):
    kept = f'已存下 {made} 镜。' if made else ''
    reason = (reason or '等待编码器超时').rstrip('。')
    return (f'预演小片没出成。{reason}。{kept}'
            f'本次任务已结束。用 previs status {name} 核对任务状态。先说明原因和继续所需的条件，不要连续重试。')


def tail(raw):
    text = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else str(raw or '')
    rows = [x.strip() for x in text.splitlines() if x.strip()]
    return rows[-1][:200] if rows else '（没有输出）'


def encoder_order():
    want = os.environ.get('PREVIS_ENCODER', '').strip()
    first = _GOOD.get('enc') or (want if want in ENCODERS else ENCODERS[0])
    return [first] + [e for e in (*ENCODERS, CPU) if e != first]   # 显卡的都起不来，最后退回处理器


def model_hashes(work, doc):
    from . import models
    stamps = {}
    for obj in doc['objects']:
        rel = obj.get('file')
        if obj.get('kind') != 'model' or not isinstance(rel, str) or rel in stamps:
            continue
        path = models.model_path(work, rel)
        try:
            stamps[rel] = hashlib.sha256(path.read_bytes()).hexdigest() if path and path.stat().st_size <= models.MAX_BYTES else None
        except OSError:
            stamps[rel] = None
    return stamps


def shot_key(doc, shot, start, w, h, fps, twos=False, style=None, models=None, number=None):
    cams = [c for c in doc['cameras'] if c['id'] == shot.get('camera')]
    blob = json.dumps({'v': 6, 'models': models, 'number': number, 'o': doc['objects'], 'w': doc.get('world'), 'c': cams, 's': {k: v for k, v in shot.items() if k not in ('name', 'note')},
                       'n': start, 'size': [w, h], 'fps': fps, 'twos': twos, 'style': style}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(blob.encode('utf-8')).hexdigest()[:16]


def shot_frames(doc, shot, n, start, w, h, fps, label, twos=False, style=None, stride=1):
    """一镜的每一帧（RGB 字节）。画面没变的帧直接重用上一帧；镜头不动时背景只画一次。
    帧数按整场时间取整再相减，各镜加起来正好等于整场的帧数，不会每镜四舍五入攒出一两帧的误差。"""
    count = sc.frame_count(shot, start, fps)
    moving = [o for o in doc['objects'] if o.get('keys')]
    last_sig, last = None, None
    layer_cache = {}
    for i in range(0, count, stride):
        t = i / fps
        t_obj = (i - i % 2) / fps if twos else t   # 一拍二：人和东西两帧换一次，镜头每帧都动
        shake_t = math.floor(t) if shot.get('handheld') == 'breath' else None   # 呼吸档动不到半个像素，一秒换一次就够，静止镜头一秒只画一帧
        c = sc.camera_at(doc, shot, t, shake_t)
        sig = json.dumps([c, [sc.state_at(o, start + t_obj) for o in moving]], default=str, sort_keys=True)
        if sig != last_sig:
            img = bytearray(frame_rgb(doc, shot, start, t, w, h, t_obj=t_obj, style=style, shake_t=shake_t, cache=layer_cache))
            if label:
                caption(img, shot, w, h)
                rd.draw_digits(img, w, h, n + 1, max(8, w // 100), max(8, w // 100), max(2, w // 320))
            last, last_sig = bytes(img), sig
        yield last


def encode_frames(path, w, h, fps, frames_of, deadline=None, stride=1):
    """frames_of() 每次调用都从头给出全部帧；优先用硬件编码器，最后再试处理器。一个编码器编不成就换下一个从头再编。回用了哪个编码器。"""
    errors = []
    for enc in encoder_order():
        part = path.with_name(f'.{uuid.uuid4().hex}.part.mp4')
        try:
            wr = Writer(part, w, h, fps, enc, deadline, stride) if stride > 1 else Writer(part, w, h, fps, enc, deadline)
        except Busy as e:
            raise Busy(f'{enc}：{str(e) or "等待编码器超时。"}') from e
        except EncodeFail as e:
            errors.append(f'{enc}：{e}')
            continue
        try:
            for frame in frames_of():
                wr.put(frame)
            wr.close()
            try:
                os.rename(part, path)
            except OSError as e:
                raise sc.SaveFailed(f'编码已完成，但无法保存「{path.name}」。{e.strerror}') from e
            _GOOD['enc'] = enc
            return enc
        except EncodeFail as e:
            wr.abort()
            errors.append(f'{enc}：{e}')
            continue
        except Busy as e:
            wr.abort()
            raise Busy('。'.join(errors + [f'{enc}：{str(e) or "等待编码器超时。"}'])) from e
        except BaseException:
            wr.abort()
            raise
    raise sc.EncodingFailed('预演小片没出成。' + '。'.join(errors) + '。显卡编码和处理器都没编成。'
              '场景仍在，可以用 previs look 查看静帧。')


def film_frames(ctx, doc, shot, n, start, w, h, fps, label, twos, style, stride=1, finish=True):
    progress = ctx.get('film_progress')
    stopping = ctx.get('stopping')
    if callable(stopping) and stopping():
        raise sc.FilmStopped('这件活被停下了，预演小片没出完。')
    if progress:
        progress('render', n + 1, len(doc['shots']))
    for frame in shot_frames(doc, shot, n, start, w, h, fps, label, twos, style, stride):
        if callable(stopping) and stopping():
            raise sc.FilmStopped('这件活被停下了，预演小片没出完。')
        yield frame
    if progress and finish:
        progress('write', n + 1, len(doc['shots']))


def render_shot(ctx, doc, shot, n, start, w, h, fps, path, label, twos=False, style=None, deadline=None):
    """一镜编成一个 mp4（长片分镜缓存用）。"""
    return encode_frames(path, w, h, fps, lambda: film_frames(ctx, doc, shot, n, start, w, h, fps, label, twos, style), deadline)


SINGLE_MAX = 120   # 两分钟以内的片子一个编码器一口气出完（只起一次 ffmpeg，不分镜、不拼接）


def frame_stride(doc, starts, fps):
    # 固定机位、人物没有位移或转身时，只有姿势关键帧和呼吸档的整秒会变。
    if any(s.get('keys') or s.get('handheld') not in (None, 'none', 'breath') for s in doc['shots']):
        return 1
    if any(abs(t * fps - round(t * fps)) > 1e-7 for t in starts):
        return 1
    stride = math.gcd(fps, *(sc.frame_count(s, t, fps) for t, s in zip(starts, doc['shots'])))
    for o in doc['objects']:
        keys = o.get('keys') or []
        if not keys:
            continue
        if o.get('kind') != 'person' or any(k.get('pos') != keys[0].get('pos') or k.get('rot') != keys[0].get('rot')
                                             for k in keys):
            return 1
        for key in keys:
            stride = math.gcd(stride, round(key['t'] * fps))
            if abs(round(key['t'] * fps) - key['t'] * fps) > 1e-7 or stride == 1:
                return 1
    return stride


def receipt(path):
    h = hashlib.sha256(path.name.encode())
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.digest()


def recorded(path):
    mark = path.with_name(path.name + '.sha256')
    try:
        return (not sc._is_link(path.parent) and all(p.is_file() and not sc._is_link(p) and p.stat().st_nlink == 1
                                                    for p in (path, mark))
                and mark.stat().st_size == 32 and mark.read_bytes() == receipt(path))
    except OSError:
        return False


def remember(path):
    stamp = receipt(path)
    with path.with_name(path.name + '.sha256').open('xb') as f:
        f.write(stamp)


def forget(path):
    if recorded(path):
        path.unlink()
        path.with_name(path.name + '.sha256').unlink()


def film(ctx, doc, name, opts, quick=False):
    t_begin = time.monotonic()
    # 同一长片的各镜复用成功的编码器。下次独立出片时再试一次硬件。
    if _GOOD.get('enc') == CPU:
        _GOOD.pop('enc', None)
    shots = doc['shots']
    if not shots:
        raise sc.NoShots('还没有分镜，出不了片。先 previs shot 场景 --coverage 正反打 --on 甲 --with 乙，或 previs shot 场景 --rig 中景 --on 甲。')
    progress = ctx.get('film_progress')
    if callable(ctx.get('stopping')) and ctx['stopping']():
        raise sc.FilmStopped('这件活被停下了，预演小片没出完。')
    w, h = size_of(doc, opts.get('size'), 960)
    fps = int(doc.get('fps') or 24)
    fps = fps if 1 <= fps <= 60 else 24
    folder = out_dir(ctx, name)
    cache = sc.safe_dir(ctx['work'], f'{sc.OUT}/{name}/.片段')
    starts, total = sc.shot_starts(doc)
    label = not opts.get('clean')
    twos = bool(opts.get('twos'))
    style = sc.draw_of(doc, style_of(opts))   # 定下这次用哪种画法（也进出片缓存的键）
    project = Path(ctx['work']).resolve().name
    episode = (name if name.startswith(project) else f'{project}_{name}')[:80].rstrip('. ')
    if opts.get('update') and opts.get('timeline'):
        raise Bad('新建集用 --timeline，更新已有镜头用 --update。一次只选一种。')
    timeline = 'update' if opts.get('update') else bool(opts.get('timeline'))
    stem = episode if quick or timeline else '预演'
    single = opts.get('shot', opts.get('shots'))
    if single is not None:
        from .cmds import find_shot
        if timeline:
            raise Bad('单镜试片不改变整场剪辑。更新剪辑请去掉镜号。')
        selected = find_shot(doc, single)
        n = shots.index(selected)
        stem = f'镜{n + 1}_试片'
    version = 1
    if opts.get('name'):
        given = re.sub(r'(?i)\.mp4$', '', str(opts['name']).strip())
        suffix = re.search(r'(?i)_v([0-9]{1,8})$', given)
        if suffix:
            version = max(1, int(suffix[1]))
            given = given[:suffix.start()]
        stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', given)[:80].strip(' .') or stem
    while (folder / f'{stem}_v{version}.mp4').exists():
        version += 1
    final = folder / f'{stem}_v{version}.mp4'
    if single is not None:
        try:
            render_shot(ctx, doc, selected, n, starts[n], w, h, fps, final, label, twos, style, t_begin + 110)
        except Busy as e:
            raise sc.FilmTimeout(f'镜{n + 1}试片超时。{e}') from e
        seconds = sc.frame_count(selected, starts[n], fps) / fps
        if callable(ctx.get('emit')):
            ctx['emit']('made', file=rel(ctx, final), seconds=round(seconds, 3))
        return f'镜{n + 1}试片已写入「{rel(ctx, final)}」，共 {seconds:g} 秒。整场剪辑表没有改动。'
    if total <= SINGLE_MAX:
        stride = frame_stride(doc, starts, fps) if (quick or ctx.get('seat') == 'user') and not twos else 1

        def frames_of():
            for n, shot in enumerate(shots):
                yield from film_frames(ctx, doc, shot, n, starts[n], w, h, fps, label, twos, style, stride, n + 1 == len(shots))
        try:
            enc = encode_frames(final, w, h, fps, frames_of, t_begin + (900 if ctx.get('background') else 110), stride)
        except Busy as e:
            raise sc.FilmTimeout(busy_text(name, 0, str(e)))
        return film_reply(ctx, final, w, h, fps, shots, enc, t_begin, episode, timeline)
    models = model_hashes(ctx['work'], doc)
    parts, made, used = [], 0, set()
    for n, shot in enumerate(shots):
        key = shot_key(doc, shot, starts[n], w, h, fps, twos, style, models, n if label else None)
        p = next((file for file in cache.glob(f'{key}.*.mp4') if recorded(file)), None)
        if p is None:
            p = cache / f'{key}.{uuid.uuid4().hex}.mp4'
            if made and time.monotonic() - t_begin > BUDGET:
                raise sc.FilmTimeout(busy_text(name, made, f'本次出片已用完 {BUDGET:g} 秒，还剩 {len(shots) - n} 镜。'))
            if callable(ctx.get('stopping')) and ctx['stopping']():
                raise sc.FilmStopped('这件活被停下了，预演小片没出完。')
            try:
                used.add(render_shot(ctx, doc, shot, n, starts[n], w, h, fps, p, label, twos, style, t_begin + 110))
            except Busy as e:
                raise sc.FilmTimeout(busy_text(name, made, str(e)))
            remember(p)
            made += 1
        parts.append(p)
    spent = time.monotonic() - t_begin
    if made and spent > BUDGET:
        raise sc.FilmTimeout(busy_text(name, made, f'本次出片已用完 {BUDGET:g} 秒，各镜已存好，还差拼接。'))
    if callable(ctx.get('stopping')) and ctx['stopping']():
        raise sc.FilmStopped('这件活被停下了，预演小片没出完。')
    if progress:
        progress('join', len(shots), len(shots))
    if not all(recorded(p) for p in parts):
        raise sc.SaveFailed('拼接前发现片段有变动，请重试。')
    token = uuid.uuid4().hex
    listing = cache / f'.{token}.txt'
    data = ''.join(f"file '{p.name}'\n" for p in parts).encode()
    with listing.open('xb') as f:
        f.write(data)
    tmp = folder / f'.{token}.part.mp4'
    try:
        r = subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-n', '-f', 'concat', '-safe', '0', '-i', str(listing), '-c', 'copy', '-movflags', '+faststart', str(tmp)],
                           capture_output=True, timeout=max(5.0, 112 - spent), creationflags=HIDE)
    except OSError as e:
        raise sc.EncoderMissing(f'拼接小片时无法启动 ffmpeg。{e.strerror}。') from e
    except subprocess.TimeoutExpired:
        raise sc.FilmTimeout(busy_text(name, made, '各镜已经编码，拼接文件超时。'))
    finally:
        if listing.is_file() and not sc._is_link(listing) and listing.read_bytes() == data:
            listing.unlink()
    if r.returncode != 0 or not tmp.is_file() or not tmp.stat().st_size:
        raise sc.EncodingFailed(busy_text(name, made, f'拼接没有生成可用文件。ffmpeg 退出码 {r.returncode}。{tail(r.stderr)}。'))
    if not all(recorded(p) for p in parts):
        raise sc.SaveFailed('拼接期间片段有变动，请重试。')
    os.rename(tmp, final)
    keep = set(parts)
    for old in cache.glob('*.mp4'):
        if old not in keep:
            try:
                forget(old)
            except OSError:
                pass
    return film_reply(ctx, final, w, h, fps, shots, '、'.join(sorted(used)) or _GOOD.get('enc') or '缓存', t_begin, episode, timeline)


def no_links(error):
    """这个盘不支持硬链接（移动硬盘常用的 exFAT、FAT），不是名字被占或者没有权限。"""
    return not isinstance(error, FileExistsError) and not (isinstance(error, PermissionError) and error.errno != errno.EPERM)


def put_new(tmp, dst):
    """把写完整的临时文件放到 dst。dst 已经有了就报 FileExistsError，不覆盖。
    没有硬链接时改用改名。Windows 改名不会顶掉已有文件；别的系统会顶掉，所以先占住名字，再换上写完整的那份。"""
    try:
        os.link(tmp, dst)
        return
    except OSError as error:
        if not no_links(error):
            raise
    if os.name == 'nt':
        os.rename(tmp, dst)
        return
    os.close(os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
    os.replace(tmp, dst)


def film_reply(ctx, final, w, h, fps, shots, enc, t_begin, episode, timeline):
    out = rel(ctx, final)
    plan = final.with_suffix('.csv')
    rows = []
    start, frame = 0.0, 0
    for i, shot in enumerate(shots, 1):
        stop = frame + sc.frame_count(shot, start, fps)
        start += sc.dur(shot)
        title = ' '.join(str(shot.get('name', '')).split())
        rows.append([out, round(frame / fps, 8), round((stop - frame) / fps, 8), f'镜{i} {title}'])
        frame = stop
    if callable(ctx.get('emit')):
        ctx['emit']('made', file=out, seconds=round(frame / fps, 3))
    if sc._is_link(plan):
        raise sc.SaveFailed(f'小片已写入「{out}」。剪辑表是链接，不能写入。')
    try:
        import tempfile
        tmp = tempfile.NamedTemporaryFile(mode='w', dir=plan.parent, newline='', encoding='utf-8', delete=False)
        try:
            with tmp:
                writer = csv.writer(tmp)
                writer.writerow(['素材', '从第几秒', '用几秒', '为什么'])
                writer.writerows(rows)
            put_new(tmp.name, plan)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    except OSError as exc:
        raise sc.SaveFailed(f'小片已写入「{out}」。剪辑表写入失败。{exc.strerror or exc}。') from exc
    info = (f'预演小片：{out}，{frame / fps:g} 秒，{w}x{h}，每秒 {fps} 帧，{len(shots)} 镜，无声。'
            f'出片用了 {time.monotonic() - t_begin:.1f} 秒（含排队，编码 {enc}）。')
    if CPU in str(enc):   # 显卡编码都起不来，退回了处理器
        secs = frame * (w * h) / (1920 * 1080) / 25
        info += f'这台电脑没有可用的显卡编码，改用处理器出片，会慢一些（这样长的一段大约要{"不到半分钟" if secs < 30 else f"约 {max(1, round(secs / 60))} 分钟"}）。'
    info += '这条无声预演保存在「白模」里，未再剪辑可直接交片。无需另存到「导出」。'
    path = rel(ctx, plan)
    def quote(arg):
        return arg if re.fullmatch(r'[\w./-]+', arg) else "'" + arg.replace("'", "''") + "'"
    ep, csv_path = quote(episode), quote(path)
    swap = f'cut swap {ep} --rows {csv_path}'
    if timeline == 'update':
        if not callable(ctx.get('previs_update')):
            raise Bad(info + f'\n剪辑尚未更新。请在前台执行 {swap}。')
        if callable(ctx.get('emit')):
            ctx['emit']('progress', stage='timeline', shots=len(shots))
        try:
            text, code = ctx['previs_update'](episode, path)
        except (OSError, ValueError):
            raise Bad(info + '\n更新剪辑时中断。请先核对原有片段。')
        if code != 0:
            raise Bad(info + f'\n未能更新剪辑「{episode}」。{text}')
        return info + f'\n已更新剪辑「{episode}」中的白模镜头。{text}'
    if (Path(ctx['work']) / '时间线' / f'{episode}.json').exists():
        return info + f'\n剪辑里已有「{episode}」，没有改动。要用这版替换原镜头，执行 {swap}。以后修改白模后可用 previs film {quote(final.parent.name)} --update。'
    if timeline and callable(ctx.get('previs_cut')):
        if callable(ctx.get('emit')):
            ctx['emit']('progress', stage='timeline', shots=len(shots))
        try:
            text, code = ctx['previs_cut'](episode, path)
        except (OSError, ValueError):
            return info + '\n小片已保存，剪辑导入中断。请先核对已有片段。'
        if not code:
            return info + f'\n已按镜头放进剪辑「{episode}」，共 {len(shots)} 段。各段共用同一条预演，可分别调整。'
        return info + f'\n剪辑导入未完成。{text} 请先核对已有片段。'
    return info + f'\n还没放进剪辑。用生成的分镜表建集并逐镜导入。\ncut new {ep} --plan {csv_path} --why "白模预演"'
