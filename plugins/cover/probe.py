"""cover probe：量一张参考图（海报、封面、定稿）的版式，回一段话：底色、从上到下几块内容各在哪、主色、用色、四边留白。
照参考图排海报时，模型常自己写好几个 numpy 脚本量底色、内容分块的行列范围和取样颜色，
花了不少时间。这些量法每张参考图都一样，做成一条命令。只读图，不写任何文件。只用 Pillow，不要 numpy。"""
from collections import Counter

from .common import VIDEO_EXTS, Bad, check_not_psd, inside

USAGE = 'cover probe 参考图'
SIDE = 360        # 缩到长边这么多像素再量，大图也快
DIFF = 60         # 和底色三通道差加起来超过它，算内容
MAX_BANDS = 16


def hexc(c):
    return '#%02X%02X%02X' % c


def quant(c):
    return tuple(min(255, v // 24 * 24 + 12) for v in c)


def pct(v, whole):
    return f'{round(100 * v / whole)}%'


def merged(counter, close=72):
    """相近的颜色并成一类（三通道差加起来不到 close）：[(这一类里最多的那个颜色, 这一类的数目)]，多的在前。"""
    groups = []
    for c, v in counter.most_common():
        for g in groups:
            if sum(abs(c[i] - g[0][i]) for i in range(3)) < close:
                g[1] += v
                break
        else:
            groups.append([c, v])
    return sorted(((c, v) for c, v in groups), key=lambda x: -x[1])


def bands_of(rows, gap):
    """有内容的行连成块：(起行, 止行)，两块之间空不到 gap 行的并成一块。"""
    out = []
    for y, on in enumerate(rows):
        if not on:
            continue
        if out and y - out[-1][1] <= gap:
            out[-1][1] = y
        else:
            out.append([y, y])
    return out


def run(args, ctx):
    if not args or len(args) != 1 or args[0].startswith('-'):
        raise Bad(f'写法：{USAGE}（参考图写项目里的相对路径，比如 素材/参考定稿.png）。')
    from .render import Image
    if Image is None:
        raise Bad('这台电脑的 Python 没装 Pillow（读图用的库），量不了。装上再试：python -m pip install pillow。')
    norm, path = inside(ctx['work'], args[0], what='参考图')
    check_not_psd(path, label='参考图')
    if path.suffix.lower() in VIDEO_EXTS:
        raise Bad(f'{norm} 是视频。cover probe 只量图片；要量视频里的一帧，先 look sheet 取出那一帧的图再量。')
    try:
        with Image.open(path) as im:
            W, H = im.size
            im.draft('RGB', (SIDE, SIDE))
            small = im.convert('RGB')
    except (OSError, ValueError, Image.DecompressionBombError):
        raise Bad(f'{norm} 打不开，不像一张图片（png、jpg、webp 这类）。') from None
    k = SIDE / max(small.size)
    if k < 1:
        small = small.resize((max(1, round(small.width * k)), max(1, round(small.height * k))), Image.BOX)
    w, h = small.size
    raw = small.tobytes()
    px = [tuple(raw[i:i + 3]) for i in range(0, len(raw), 3)]

    edge = [px[x] for x in range(w)] + [px[(h - 1) * w + x] for x in range(w)] + [px[y * w] for y in range(h)] + [px[y * w + w - 1] for y in range(h)]
    count = Counter(quant(c) for c in edge)
    bgq, n = count.most_common(1)[0]
    near = [c for c in edge if quant(c) == bgq]
    bg = tuple(sum(c[i] for c in near) // len(near) for i in range(3))
    plain = n / len(edge) >= 0.4
    ink = [sum(abs(c[i] - bg[i]) for i in range(3)) > DIFF for c in px]

    orient = '竖' if H > W * 1.05 else '横' if W > H * 1.05 else '方'
    lines = [f'参考图 {norm}：{W}×{H}（{orient}，宽:高 = 1:{H / W:.3f}）。'
             + (f'底色约 {hexc(bg)}（四边最多的颜色）。' if plain else f'四边颜色很杂（最多的 {hexc(bg)} 只占四边的 {pct(n, len(edge))}），是照片或渐变底，下面按和它差得多的地方分块，只作参考。')]

    rows = [sum(ink[y * w:(y + 1) * w]) / w > 0.01 for y in range(h)]
    blocks = bands_of(rows, max(2, round(h * 0.012)))
    while len(blocks) > MAX_BANDS:   # 太碎就把挨得最近的两块并起来
        i = min(range(len(blocks) - 1), key=lambda j: blocks[j + 1][0] - blocks[j][1])
        blocks[i:i + 2] = [[blocks[i][0], blocks[i + 1][1]]]
    if blocks:
        lines.append(f'从上到下 {len(blocks)} 块内容（y 是离上边多远、x 是左右范围，都按整张的百分比；像素按原图算）：')
    xs_all = []
    for n_, (y0, y1) in enumerate(blocks, 1):
        cols = [x for x in range(w) if any(ink[y * w + x] for y in range(y0, y1 + 1))]
        x0, x1 = cols[0], cols[-1]
        xs_all += [x0, x1]
        colors = Counter(quant(px[y * w + x]) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1) if ink[y * w + x])
        total = sum(colors.values()) or 1
        groups = merged(colors)
        top = [f'{hexc(c)}（{pct(v, total)}）' for c, v in groups[:2] if v / total >= 0.15]
        mid = (x0 + x1) / 2 / w
        where = '居中' if abs(mid - 0.5) < 0.06 else '偏左' if mid < 0.5 else '偏右'
        lines.append(f'{n_}. y {pct(y0, h)} 到 {pct(y1 + 1, h)}（高约 {round((y1 + 1 - y0) / h * H)} 像素），x {pct(x0, w)} 到 {pct(x1 + 1, w)}，{where}；'
                     + (f'主色 {"、".join(top)}。' if top and sum(v for _, v in groups[:2]) / total >= 0.45 else '颜色多，像照片或插画。'))
    if not blocks:
        lines.append('整张几乎都是底色，没有量出成块的内容。')
    inks = Counter(quant(c) for c, on in zip(px, ink) if on)
    if inks:
        lines.append('用色（相近的并成一种，不算底色，占整张的比例）：' + '、'.join(f'{hexc(c)} {pct(v, len(px))}' for c, v in merged(inks)[:6]) + '。')
    if blocks and xs_all:
        lines.append(f'四边留白：内容最上在 {pct(blocks[0][0], h)}、最下在 {pct(blocks[-1][1] + 1, h)}、最左在 {pct(min(xs_all), w)}、最右在 {pct(max(xs_all) + 1, w)}。')
    lines.append('排版照这些比例换算到自己的画布上就行，不用再写脚本量像素；某一块要细看，用读图工具打开原图看那一块。')
    return '\n'.join(lines), 0
