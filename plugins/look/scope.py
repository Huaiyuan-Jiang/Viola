"""look scope：量一帧画面的亮度和颜色分布，出一张示波器图（波形图、RGB 分量、矢量图、直方图），回话给不看图也能判断的数：
亮度分位、溢出和死黑各占多少、偏色、饱和度，再按这些数说一句「过曝 / 欠曝 / 发灰 / 偏色」。只解码一帧，不编码视频。"""
import json
import re
from pathlib import Path

from . import media, masked, guides, traced

try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
except ImportError:   # 可选库：没有时回一句装什么
    np = Image = ImageDraw = ImageFont = None

USAGE = ('look scope 文件 [--at 秒[,秒…]] [--out 存成.png]：量一帧画面的亮度和颜色分布，出示波器图，回话给亮度 1%/50%/99% 分位、溢出和死黑占比、偏色。'
         '文件是视频或图片；量剪辑好的时间线先 cut still 集名 --at 秒 出一张图再量它。')
PICTURES = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff'}
MAX_TIMES = 8
WIDTH = 960          # 量之前把画面缩到这么宽：够算分位和占比，一帧几十毫秒
TOP, BOTTOM = 0.98, 0.02   # 亮度到这两头算溢出、死黑（满分 1）
CLIP = 253 / 255     # 有一个通道到 253 以上算这一点溢出
SKIN_DEG = 123       # 矢量图上的肤色线（BT.709 Cb/Cr 平面，从 +Cb 轴逆时针算）


class Bad(media.LookError):
    pass


def font(size):
    for name in ('msyh.ttc', 'msyhbd.ttc', 'simhei.ttf', 'NotoSansCJK-Regular.ttc', 'PingFang.ttc',
                 '/System/Library/Fonts/Hiragino Sans GB.ttc', '/System/Library/Fonts/STHeiti Light.ttc'):   # 苹方是按需下载的，苹果上靠后面这两种自带的
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def safe_grab(work, path, info, t, width=WIDTH):
    if path.suffix.lower() in PICTURES:
        traced.mind(work, path)
        return grab(path, info, t, width=width)
    film, at, _ = masked.still(work, path, t, '取样', media.LookError, media.find_tool('ffmpeg'))
    picked, seen = Path(work) / film, []
    if picked != path:
        info = media.probe(str(picked))
    img = grab(picked, info, at, width=width, seen=seen)
    traced.used(work, picked, seen[0] if seen else at)
    return img


def grab(path, info, t, width=WIDTH, seen=None):
    """这一刻的一帧，RGB 0 到 1 的浮点数组。图片直接读，视频用 ffmpeg 解一帧成 PNG 管道（不编码视频）。给了 seen，取到的那一帧自己是第几秒放进去。"""
    if path.suffix.lower() in PICTURES:
        with Image.open(path) as f:
            im = guides.visible_rgb(f)
    else:
        vf = f"showinfo=checksum=0,scale='min({width},iw)':-2:flags=area"
        code, out, err = media.run([media.find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-nostats', '-v', 'level+info', '-dts_delta_threshold', '1000000', '-ss', f'{t:.3f}', '-i', str(path),
                                    '-frames:v', '1', '-vf', vf, '-f', 'image2pipe', '-c:v', 'png', '-'], binary=True, timeout=60)
        err = err.decode('utf-8', 'replace')
        if code != 0 or not out:
            wrong = ' '.join(re.sub(r'\[(error|fatal)\] ', '', x).strip() for x in err.splitlines() if '[error]' in x or '[fatal]' in x)
            raise Bad(f'第 {t:g} 秒取不出画面：{wrong[:200] or "片子在这里没有画面"}。换一个秒数，或先用 look probe 看片长。')
        if seen is not None:
            seen.append(media.landed(err, round(t, 3)))
        import io
        with Image.open(io.BytesIO(out)) as f:
            im = guides.visible_rgb(f)
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.BOX)
    return np.asarray(im, dtype=np.float32) / 255


def hdr_of(path):
    """画面是不是 HDR（PQ 或 HLG）：是就回传递函数的名字，不是回空。"""
    try:
        d = media.ffprobe_json(['-select_streams', 'v:0', '-show_entries', 'stream=color_transfer', str(path)], timeout=20)
    except media.LookError:
        return ''
    tr = ((d.get('streams') or [{}])[0] or {}).get('color_transfer') or ''
    return {'smpte2084': 'PQ', 'arib-std-b67': 'HLG'}.get(tr, '')


def luma(img):
    return img[..., 0] * 0.2126 + img[..., 1] * 0.7152 + img[..., 2] * 0.0722


def measure(img):
    """不看图也能判断的数。亮度、色度都乘 100，满分 100。"""
    y = luma(img)
    p1, p50, p99 = (float(np.percentile(y, q)) for q in (1, 50, 99))
    chroma = img.max(axis=2) - img.min(axis=2)
    over = float((img.max(axis=2) >= CLIP).mean())
    white = float((y >= TOP).mean())
    black = float((y <= BOTTOM).mean())
    neutral = (chroma < 0.12) & (y > 0.12) & (y < 0.9)   # 本来该是灰的地方最能看出偏色
    pick = neutral if neutral.mean() >= 0.03 else (y > 0.08) & (y < 0.95)
    if not pick.any():
        pick = np.ones_like(y, bool)
    r, g, b = (float(img[..., k][pick].mean()) for k in range(3))
    warm, green = (r - b) * 100, (g - (r + b) / 2) * 100
    return dict(p1=round(p1 * 100, 1), p50=round(p50 * 100, 1), p99=round(p99 * 100, 1), mean=round(float(y.mean()) * 100, 1),
                over=round(over * 100, 2), white=round(white * 100, 2), black=round(black * 100, 2),
                warm=round(warm, 1), green=round(green, 1), cast_from='灰色区域' if pick is neutral else '整幅中间调',
                sat=round(float(chroma.mean()) * 100, 1), vivid=round(float((chroma > 0.8).mean()) * 100, 2))


def verdict(m):
    """按量出来的数说一句人话；每条都写着是哪个数让它这么说的。"""
    out = []
    if m['over'] >= 2 or m['p50'] >= 80:
        out.append(f'过曝：{m["over"]:g}% 的点有通道到顶（溢出），中位亮度 {m["p50"]:g}' + ('，亮部细节没了' if m['over'] >= 5 else ''))
    elif m['over'] >= 0.3:
        out.append(f'有一小块溢出（{m["over"]:g}%），多半是灯、天空或反光；是主体就压高光')
    if m['black'] >= 5 or (m['p50'] <= 15 and m['p99'] <= 60):
        out.append(f'欠曝或死黑：{m["black"]:g}% 的点亮度在 2 以下，中位亮度 {m["p50"]:g}')
    if m['p99'] - m['p1'] < 35 and m['black'] < 5 and m['over'] < 2:
        out.append(f'发灰：最暗到最亮只占 {m["p1"]:g} 到 {m["p99"]:g}，对比低')
    cast = []
    if abs(m['warm']) >= 6:
        cast.append(('偏暖' if m['warm'] > 0 else '偏冷') + f' {abs(m["warm"]):g}')
    if abs(m['green']) >= 4:
        cast.append(('偏绿' if m['green'] > 0 else '偏品红') + f' {abs(m["green"]):g}')
    if cast:
        out.append('、'.join(cast) + f'（按{m["cast_from"]}算）')
    if m['vivid'] >= 3:
        out.append(f'饱和过头：{m["vivid"]:g}% 的点色度超过 80')
    return out or ['曝光和颜色都在常见范围里']


# ---------- 画图 ----------

def waveform(channel, w=480, h=256, tint=(255, 255, 255)):
    """按列统计亮度落在哪一格，越多越亮（对数）。0 在下，1 在上。"""
    cols = np.clip((np.arange(channel.shape[1]) * w / channel.shape[1]).astype(int), 0, w - 1)
    rows = np.clip(((1 - channel) * (h - 1)).round().astype(int), 0, h - 1)
    acc = np.bincount((rows * w + cols[None, :]).ravel(), minlength=h * w).reshape(h, w).astype(np.float32)
    acc = np.log1p(acc) / max(1e-6, np.log1p(acc).max())
    out = np.zeros((h, w, 3), np.uint8)
    for k in range(3):
        out[..., k] = (acc * tint[k]).clip(0, 255)
    return out


def vectorscope(img, size=256):
    r, g, b = img[..., 0].ravel(), img[..., 1].ravel(), img[..., 2].ravel()
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    cb, cr = (b - y) / 1.8556, (r - y) / 1.5748
    x = np.clip((0.5 + cb) * (size - 1), 0, size - 1).astype(int)
    yy = np.clip((0.5 - cr) * (size - 1), 0, size - 1).astype(int)
    idx = yy * size + x
    acc = np.bincount(idx, minlength=size * size).reshape(size, size).astype(np.float32)
    lum = np.log1p(acc) / max(1e-6, np.log1p(acc).max())
    col = np.zeros((size, size, 3), np.float32)
    for k, ch in enumerate((r, g, b)):
        col[..., k] = np.bincount(idx, weights=ch, minlength=size * size).reshape(size, size) / np.maximum(acc, 1)
    col = col / np.maximum(col.max(axis=2, keepdims=True), 1e-3)
    return (col * lum[..., None] * 255).clip(0, 255).astype(np.uint8)


def histogram(img, w=480, h=160):
    out = Image.new('RGB', (w, h), (16, 16, 16))
    d = ImageDraw.Draw(out, 'RGBA')
    chans = [(img[..., k], c) for k, c in enumerate(((255, 70, 70, 110), (70, 255, 70, 110), (80, 120, 255, 110)))] + [(luma(img), (235, 235, 235, 160))]
    for ch, color in chans:
        hist, _ = np.histogram(ch, bins=256, range=(0, 1))   # 8 位画面只有 256 级，格子分细了会出梳齿
        hist = np.sqrt(hist / max(1, hist.max()))
        d.line([(i * (w - 1) / 255, h - 1 - v * (h - 4)) for i, v in enumerate(hist)], fill=color, width=1)
    return out


def graticule(im, labels=True, f=None):
    d = ImageDraw.Draw(im, 'RGBA')
    h = im.height
    for v in (0, 25, 50, 75, 100):
        yy = round((1 - v / 100) * (h - 1))
        d.line([(0, yy), (im.width, yy)], fill=(120, 120, 120, 90))
        if labels:
            d.text((3, max(0, yy - 14)), str(v), fill=(170, 170, 170), font=f)
    d.rectangle([0, 0, im.width, round((1 - TOP) * (h - 1))], fill=(255, 40, 40, 70))
    d.rectangle([0, round((1 - BOTTOM) * (h - 1)), im.width, h], fill=(60, 90, 255, 70))
    return im


def scope_targets(im, f):
    """矢量图的圈、六个 75% 色块的位置、肤色线。"""
    d = ImageDraw.Draw(im, 'RGBA')
    s = im.width
    c = (s - 1) / 2
    d.ellipse([0, 0, s - 1, s - 1], outline=(110, 110, 110, 140))
    d.line([(c, 0), (c, s)], fill=(90, 90, 90, 100))
    d.line([(0, c), (s, c)], fill=(90, 90, 90, 100))
    import math
    a = math.radians(SKIN_DEG)
    d.line([(c, c), (c + math.cos(a) * c, c - math.sin(a) * c)], fill=(255, 200, 150, 150))
    for name, (r, g, b) in (('R', (0.75, 0, 0)), ('Mg', (0.75, 0, 0.75)), ('B', (0, 0, 0.75)), ('Cy', (0, 0.75, 0.75)), ('G', (0, 0.75, 0)), ('Yl', (0.75, 0.75, 0))):
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        px, py = (0.5 + (b - y) / 1.8556) * (s - 1), (0.5 - (r - y) / 1.5748) * (s - 1)
        d.rectangle([px - 5, py - 5, px + 5, py + 5], outline=(200, 200, 200, 180))
        d.text((px + 7, py - 7), name, fill=(200, 200, 200), font=f)
    return im


def draw(img, m, notes, title):
    f, fs = font(15), font(13)
    thumb = Image.fromarray((img * 255).astype(np.uint8))
    thumb = thumb.resize((480, max(1, round(thumb.height * 480 / thumb.width))), Image.BILINEAR)
    if thumb.height > 270:
        thumb = thumb.resize((round(thumb.width * 270 / thumb.height), 270), Image.BILINEAR)
    wave = graticule(Image.fromarray(waveform(luma(img))), f=fs)
    parade = Image.new('RGB', (480, 256))
    for k, tint in enumerate(((255, 90, 90), (90, 255, 90), (110, 140, 255))):
        part = waveform(img[..., k], 160, 256, tint)
        parade.paste(Image.fromarray(part), (k * 160, 0))
    parade = graticule(parade, labels=False)
    vec = scope_targets(Image.fromarray(vectorscope(img)), fs)
    hist = histogram(img)
    W, pad, head = 1000, 12, 74
    H = head + max(thumb.height, 270) + 256 + 160 + pad * 5 + 3 * 22
    sheet = Image.new('RGB', (W, H), (24, 24, 24))
    d = ImageDraw.Draw(sheet)
    d.text((pad, 8), title, fill=(240, 240, 240), font=f)
    d.text((pad, 30), f'亮度 1%={m["p1"]:g}  中位={m["p50"]:g}  99%={m["p99"]:g}  溢出 {m["over"]:g}%  死黑 {m["black"]:g}%  '
                      f'{"暖" if m["warm"] >= 0 else "冷"} {abs(m["warm"]):g}  {"绿" if m["green"] >= 0 else "品红"} {abs(m["green"]):g}  平均色度 {m["sat"]:g}', fill=(220, 220, 220), font=fs)
    d.text((pad, 50), '；'.join(notes), fill=(255, 210, 120), font=fs)
    y0 = head
    sheet.paste(thumb, (pad, y0 + 22))
    d.text((pad, y0), '画面', fill=(200, 200, 200), font=fs)
    sheet.paste(vec, (W - 256 - pad - 110, y0 + 22))
    d.text((W - 256 - pad - 110, y0), '矢量图（色度方向和多少，斜线是肤色线）', fill=(200, 200, 200), font=fs)
    y1 = y0 + 22 + max(thumb.height, 256) + pad
    d.text((pad, y1), '亮度波形（横着是画面从左到右，竖着 0 到 100；红带溢出、蓝带死黑）', fill=(200, 200, 200), font=fs)
    sheet.paste(wave, (pad, y1 + 20))
    d.text((W - 480 - pad, y1), 'RGB 分量（红、绿、蓝各一段）', fill=(200, 200, 200), font=fs)
    sheet.paste(parade, (W - 480 - pad, y1 + 20))
    y2 = y1 + 20 + 256 + pad
    d.text((pad, y2), '直方图（红绿蓝和亮度，左暗右亮）', fill=(200, 200, 200), font=fs)
    sheet.paste(hist, (pad, y2 + 20))
    return sheet.crop((0, 0, W, y2 + 20 + 160 + pad))


# ---------- 命令 ----------

def parse(args):
    src, at, out = None, None, None
    i = 0
    while i < len(args):
        x = args[i]
        if x in ('--at', '--out'):
            if i + 1 >= len(args):
                raise Bad(f'{x} 后面要写值。{USAGE}')
            if x == '--at':
                at = args[i + 1]
            else:
                out = args[i + 1]
            i += 2
            continue
        if x.startswith('--at='):
            at = x[5:]
        elif x.startswith('--out='):
            out = x[6:]
        elif x.startswith('-'):
            raise Bad(f'look scope 不认 {x}。{USAGE}')
        elif src is None:
            src = x
        else:
            raise Bad(f'look scope 一次量一个文件，多写了「{x}」。要量几个时刻用 --at 1,4.5。')
        i += 1
    if not src:
        raise Bad(f'要写量哪个文件。{USAGE}')
    return src, at, out


@traced.told
def run(args, ctx, source_of, own_folder):
    if np is None:
        return '量画面要 numpy 和 Pillow，这台电脑没装。请用户装上（pip install numpy pillow）再量。', 1
    if not args or args[0] in ('help', '-h', '--help'):
        return USAGE, 0
    src, at, out = parse(args)
    work = Path(ctx['work']).resolve()
    if not (work / src).exists() and re.fullmatch(r'[^/\\.]+', src) and (work / '时间线' / f'{src}.json').is_file():
        raise Bad(f'「{src}」是一集时间线，不是文件。先 cut still {src} --at 秒 出一张图，再 look scope 那张图。')
    path = source_of(work, src)
    if not path.is_file():
        raise Bad(f'项目里没有 {src}。请写项目文件夹里的相对路径。')
    pic = path.suffix.lower() in PICTURES
    info = None if pic else media.probe(str(path))
    hdr = not pic and hdr_of(path)
    if out and Path(out).suffix.lower() not in ('.png', '.jpg', '.jpeg'):
        out = out + '.png'   # 没写扩展名就存 PNG（PIL 不认没扩展名的）
    if info is not None and not info.get('video'):
        raise Bad(f'{src} 里没有画面，量不了。要看声音起伏用 look listen 或 look timeline。')
    dur = (info or {}).get('duration')
    times = [0.0] if pic else (media.parse_times(at, dur) if at else [round((dur or 0) / 2, 3)])
    if pic and at:
        times = [0.0]
    if not times or len(times) > MAX_TIMES:
        raise Bad(f'--at 一次写 1 到 {MAX_TIMES} 个秒数，用逗号隔开。')
    for t in times:
        if dur and t > dur:
            raise Bad(f'第 {t:g} 秒超出片长（{dur:.2f} 秒）。')
    folder = own_folder(work, ctx.get('scratch', '.creator/scratch')) / 'look' / 'scope'
    folder.mkdir(parents=True, exist_ok=True)
    stem = path.stem if not path.stem.isdigit() else f'{path.parent.name[:8]}_{path.stem}'   # cut still 出的图叫 01.png、02.png，带上文件夹名免得几批互相盖掉
    lines, facts = [], []
    for k, t in enumerate(times):
        img = safe_grab(work, path, info, t)
        m = measure(img)
        notes = verdict(m)
        name = stem + ('' if pic else f'_{t:g}s')
        if out:   # 几个时刻都写 --out 时，每张图名后面加上第几秒
            given = Path(out)
            dest = source_of(work, out if len(times) == 1 else str(given.with_name(f'{given.stem}_{t:g}s{given.suffix or ".png"}')), '输出位置', '写')
        else:
            dest = folder / f'示波器_{name}.png'
        from .outputs import kept, publish
        asked = dest.relative_to(work).as_posix()
        dest = publish(dest, draw(img, m, notes, f'{src}' + ('' if pic else f'  第 {t:g} 秒')).save)
        traced.made(work, dest, '示波器')
        rel = dest.relative_to(work).as_posix()
        facts.append(dict(at=None if pic else t, image=rel, **m, notes=notes))
        when = '' if pic else f'第 {t:g} 秒：'
        lines.append(f'{when}亮度 1% 分位 {m["p1"]:g}、中位 {m["p50"]:g}、99% 分位 {m["p99"]:g}（满分 100）；溢出 {m["over"]:g}%，死黑 {m["black"]:g}%；'
                     f'{"偏暖" if m["warm"] >= 0 else "偏冷"} {abs(m["warm"]):g}、{"偏绿" if m["green"] >= 0 else "偏品红"} {abs(m["green"]):g}'
                     f'（按{m["cast_from"]}算，暖冷 6 以内、绿品红 4 以内看不出）；平均色度 {m["sat"]:g}。判断：{"；".join(notes)}。图 {rel}' + ('。' + kept(asked, rel) if out and asked != rel else ''))
    data = folder / f'示波器_{stem}.json'
    from .new_files import save_new
    data = data.with_name(save_new(data, json.dumps(dict(source=src, frames=facts), ensure_ascii=False, indent=1)))
    head = f'量了 {src} 的 {len(times)} 帧' if not pic else f'量了 {src}'
    if hdr:
        lines.append(f'注意：这是 HDR 素材（{hdr}），上面的数按没映射成普通亮度的原值算，亮度偏低、颜色偏淡，不能据此判过曝或发灰；要判断先出一帧普通画面的成片再量。')
    return head + '（只解码画面，没出视频）：\n' + '\n'.join(lines) + f'\n逐项数字在 {data.relative_to(work).as_posix()}。要看图就打开上面的 PNG。', 0
