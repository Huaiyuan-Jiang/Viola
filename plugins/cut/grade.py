"""调色：cut set 能写的调色参数、写法检查，和调色前后从一帧量出来的亮度、饱和度、偏色。

算式和 shell/cut/grade.js 是同一套（预览、导出用那一份）；两边用同一批参考数对账。
"""
import json
import math
from pathlib import Path
import re
import shutil
import subprocess

try:
    import numpy as np   # optional (plugin.json needs python:numpy): measure() says nothing without it, the helpers below are reached only through it
except ImportError:
    np = None

from .main import Bad

NUMS = {'temperature': (-1, 1), 'tint': (-1, 1), 'light': (-1, 1), 'highlights': (-1, 1), 'shadows': (-1, 1),
        'fade': (0, 1), 'sharpen': (0, 1), 'vignette': (-1, 1), 'grain': (0, 1), 'lut_mix': (0, 1)}
KEYS = ('brightness', 'contrast', 'saturation', 'temperature', 'tint', 'light', 'highlights', 'shadows', 'fade', 'lut_mix')
KEYRANGE = {k: NUMS.get(k, (-1, 1)) for k in KEYS}
SPEC = 'grade'
FIELDS = {**NUMS, 'hsl': SPEC, 'curves': SPEC, 'wheels': SPEC, 'lut': SPEC}
BANDS = ('red', 'orange', 'yellow', 'green', 'cyan', 'blue', 'purple', 'magenta')
CENTER = {'red': 0, 'orange': 30, 'yellow': 60, 'green': 120, 'cyan': 180, 'blue': 240, 'purple': 270, 'magenta': 300}
BAND_ZH = {'红': 'red', '橙': 'orange', '黄': 'yellow', '绿': 'green', '青': 'cyan', '蓝': 'blue', '紫': 'purple', '洋红': 'magenta', '品红': 'magenta'}
WHEELS = ('shadows', 'midtones', 'highlights')
WHEEL_ZH = {'暗部': 'shadows', '中间调': 'midtones', '中灰': 'midtones', '亮部': 'highlights', 'lift': 'shadows', 'gamma': 'midtones', 'gain': 'highlights'}
CHANNELS = ('all', 'r', 'g', 'b')
COLOR_FIELDS = ('temperature', 'tint', 'light', 'highlights', 'shadows', 'fade', 'hsl', 'curves', 'wheels', 'lut')
SPATIAL = ('sharpen', 'vignette', 'grain')
WORDS = {
    'attr.temperature': '色温', 'attr.tint': '色调', 'attr.light': '光感', 'attr.highlights': '高光', 'attr.shadows': '阴影',
    'attr.fade': '褪色', 'attr.sharpen': '锐化', 'attr.vignette': '暗角', 'attr.grain': '颗粒', 'attr.hsl': 'HSL',
    'attr.curves': '曲线', 'attr.wheels': '色轮', 'attr.lut': 'LUT', 'attr.lut_mix': 'LUT 强度',
}
HOW = ('调色（都是时间线上能改的属性，不烤新素材，剪辑页和导出一样）：cut set 集名 片段 键=值，0 是不变，none 清掉。'
       '一个数的：brightness 亮度、contrast 对比度、saturation 饱和度、light 光感、temperature 色温（正暖负冷）、tint 色调（正偏品红负偏绿）、'
       'highlights 高光、shadows 阴影，都是 -1 到 1；fade 褪色、sharpen 锐化、grain 颗粒 0 到 1；vignette 暗角 -1 到 1（正压暗四角，负提亮四角）。'
       'HSL：hsl=red:h0.2,s-0.3,l0.1;blue:s0.4（颜色 red orange yellow green cyan blue purple magenta，h 色相 ±1 是 ±30 度，s 饱和度，l 亮度，都是 -1 到 1）。'
       '曲线：curves=all:0,0/0.25,0.18/0.75,0.85/1,1;r:0,0.05/1,1（all 是总的，r g b 单通道；每点「进,出」0 到 1，2 到 16 个点，按进的大小排，相邻至少差 0.01）。'
       '色轮：wheels=shadows:hue=210,amount=0.3;highlights:hue=40,amount=0.2,luma=0.1（暗部 shadows、中间调 midtones、亮部 highlights；hue 往哪个颜色推 0 到 360 度，amount 推多少 0 到 1，luma 提亮压暗 -1 到 1）。'
       'LUT：lut=调色/胶片.cube（项目里的三维 .cube 文件），lut_mix=0.6 只用六成。软件自带 50 种滤镜：cut filter list 看，cut filter 集名 pick 片段 量画面挑；'
       '一键调到好看 cut color 集名 auto 片段，和另一段颜色对齐 cut color 集名 match 片段 --to 参照片段，给人脸补光 cut color 集名 face 片段。'
       '调色参数能打关键帧：cut key 集名 片段 --prop temperature --at 2 --value 0.5，能打的有 ' + '、'.join(KEYS) + '。'
       '改完回话给这一段中间那一帧调色前后量出来的亮度、饱和度、偏色、高光溢出和死黑比例，调过头会直接说。')


def _num(text, what):
    try:
        v = float(text)
    except ValueError:
        raise Bad(f'{what} 的 {text!r} 不是数。') from None
    if not math.isfinite(v):
        raise Bad(f'{what} 要写有限的数。')
    return v


def _band(name):
    n = name.strip().lower()
    n = BAND_ZH.get(name.strip(), n)
    if n not in BANDS:
        raise Bad(f'HSL 的颜色 {name!r} 不认识，可用 {"、".join(BANDS)}（或 红 橙 黄 绿 青 蓝 紫 洋红）。')
    return n


def _hsl(v):
    if isinstance(v, str):
        out = {}
        for part in filter(None, (x.strip() for x in v.split(';'))):
            band, sep, rest = part.partition(':')
            if not sep:
                raise Bad('hsl 按这个例子写：hsl=red:h0.2,s-0.3,l0.1;blue:s0.4（颜色:h 色相,s 饱和度,l 亮度）。')
            b = _band(band)
            if b in out:
                raise Bad(f'hsl 里 {b} 写了两次。')
            o = {}
            for item in filter(None, (x.strip() for x in rest.split(','))):
                m = re.fullmatch(r'([hsl])\s*[:=]?\s*(.+)', item)
                if not m or m[1] in o:
                    raise Bad(f'hsl 里 {b} 的 {item!r} 写法不对，写 h0.2、s=-0.3、l0.1 这样，每样一次。')
                o[m[1]] = _num(m[2], f'hsl 的 {b}.{m[1]}')
            out[b] = o
        v = out
    if not isinstance(v, dict) or not v:
        raise Bad('hsl 写成 hsl=red:h0.2,s-0.3;blue:s0.4，或 JSON {"red":{"h":0.2}}。')
    out = {}
    for band, o in v.items():
        b = _band(band)
        if not isinstance(o, dict) or set(o) - {'h', 's', 'l'}:
            raise Bad(f'hsl 里 {b} 只能写 h、s、l 三样。')
        clean = {}
        for k, x in o.items():
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not -1 <= x <= 1:
                raise Bad(f'hsl 里 {b}.{k} 要是 -1 到 1 的数，你写的是 {x!r}，没有改。')
            if x:
                clean[k] = round(x, 6)
        if clean:
            out[b] = clean
    if not out:
        raise Bad('hsl 里的数都是 0，等于没调；要清掉写 hsl=none。')
    return out


def _curve(ch, pts):
    if isinstance(pts, str):
        try:
            pts = [[_num(a, f'curves 的 {ch}'), _num(b, f'curves 的 {ch}')] for a, b in (p.split(',') for p in pts.split('/') if p.strip())]
        except ValueError:
            raise Bad(f'curves 的 {ch} 按「进,出/进,出」写，例：all:0,0/0.25,0.18/0.75,0.85/1,1。') from None
    if not isinstance(pts, list) or not 2 <= len(pts) <= 16:
        raise Bad(f'curves 的 {ch} 要 2 到 16 个点。')
    out = []
    for p in pts:
        if not isinstance(p, list) or len(p) != 2 or any(isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x <= 1 for x in p):
            raise Bad(f'curves 的 {ch} 每个点是「进,出」两个 0 到 1 的数，{p!r} 不对。')
        out.append([round(p[0], 6), round(p[1], 6)])
    out.sort(key=lambda p: p[0])
    for a, b in zip(out, out[1:]):
        if b[0] - a[0] < 0.01:
            raise Bad(f'curves 的 {ch} 有两个点的「进」挨得太近（{a[0]} 和 {b[0]}），相邻至少差 0.01。')
    return out


def _curves(v):
    if isinstance(v, str):
        out = {}
        for part in filter(None, (x.strip() for x in v.split(';'))):
            ch, sep, rest = part.partition(':')
            ch = ch.strip().lower()
            if not sep or ch not in CHANNELS:
                raise Bad('curves 按这个例子写：curves=all:0,0/0.25,0.18/0.75,0.85/1,1;r:0,0.05/1,1（通道 all、r、g、b）。')
            out[ch] = rest
        v = out
    if not isinstance(v, dict) or not v or set(v) - set(CHANNELS):
        raise Bad('curves 的通道只有 all、r、g、b。例：curves=all:0,0/0.25,0.18/0.75,0.85/1,1。')
    return {ch: _curve(ch, pts) for ch, pts in v.items()}


def _wheels(v):
    if isinstance(v, str):
        out = {}
        for part in filter(None, (x.strip() for x in v.split(';'))):
            name, sep, rest = part.partition(':')
            w = WHEEL_ZH.get(name.strip(), name.strip().lower())
            if not sep or w not in WHEELS:
                raise Bad('wheels 按这个例子写：wheels=shadows:hue=210,amount=0.3;highlights:hue=40,amount=0.2,luma=0.1（暗部 shadows、中间调 midtones、亮部 highlights）。')
            o = {}
            for item in filter(None, (x.strip() for x in rest.split(','))):
                k, s, x = item.partition('=')
                if not s or k.strip() not in ('hue', 'amount', 'luma') or k.strip() in o:
                    raise Bad(f'wheels 的 {w} 里只写 hue=、amount=、luma=，每样一次；{item!r} 不对。')
                o[k.strip()] = _num(x, f'wheels 的 {w}.{k.strip()}')
            out[w] = o
        v = out
    if not isinstance(v, dict) or not v or set(v) - set(WHEELS):
        raise Bad('wheels 只有 shadows（暗部）、midtones（中间调）、highlights（亮部）三个。')
    out = {}
    for w, o in v.items():
        if not isinstance(o, dict) or set(o) - {'hue', 'amount', 'luma'}:
            raise Bad(f'wheels 的 {w} 只写 hue、amount、luma。')
        hue, amount, luma = o.get('hue', 0), o.get('amount', 0), o.get('luma', 0)
        for k, x, lo, hi in (('hue', hue, 0, 360), ('amount', amount, 0, 1), ('luma', luma, -1, 1)):
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not lo <= x <= hi:
                raise Bad(f'wheels 的 {w}.{k} 要在 {lo} 到 {hi} 之间，你写的是 {x!r}，没有改。')
        if amount and not o.get('hue') and 'hue' not in o:
            raise Bad(f'wheels 的 {w} 写了 amount 没写 hue：hue 是往哪个颜色推（0 红、60 黄、120 绿、180 青、240 蓝、300 品红）。')
        if amount or luma:
            out[w] = {'hue': round(hue % 360, 6), 'amount': round(amount, 6), 'luma': round(luma, 6)}
    if not out:
        raise Bad('wheels 的 amount 和 luma 都是 0，等于没调；要清掉写 wheels=none。')
    return out


def _lut(v):
    if not isinstance(v, str) or not v.strip():
        raise Bad('lut 写项目里 .cube 文件的相对路径，例：lut=调色/胶片.cube。')
    v = v.strip().replace('\\', '/')
    if not v.lower().endswith('.cube') or v.startswith('/') or re.match(r'^[A-Za-z]:', v) or '..' in v.split('/') or re.search(r'[*?"<>|\x00-\x1f]', v):
        raise Bad(f'lut 只认项目里的 .cube 文件（相对路径，比如 调色/胶片.cube），{v!r} 不行。先把文件放进项目文件夹。')
    return v


def check(key, v):
    """ops.check 里 spec 是 grade 的那几样。"""
    if key == 'hsl':
        return _hsl(v)
    if key == 'curves':
        return _curves(v)
    if key == 'wheels':
        return _wheels(v)
    if key == 'lut':
        return _lut(v)
    raise Bad(f'{key} 改不了。')


# ---------- .cube ----------

def parse_cube(text):
    size, dmin, dmax, vals = 0, [0.0] * 3, [1.0] * 3, []
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s[0] == '#':
            continue
        w = s.split()
        k = w[0].upper()
        if k == 'LUT_3D_SIZE':
            size = int(w[1])
            continue
        if k == 'LUT_1D_SIZE':
            raise Bad('这是一维 LUT（LUT_1D_SIZE），只认三维的 .cube（LUT_3D_SIZE）。')
        if k == 'DOMAIN_MIN':
            dmin = [float(x) for x in w[1:4]]
            continue
        if k == 'DOMAIN_MAX':
            dmax = [float(x) for x in w[1:4]]
            continue
        if re.fullmatch(r'[A-Z_]+', k):
            continue
        try:
            vals.extend(float(x) for x in w[:3])
        except ValueError:
            raise Bad(f'.cube 里有一行读不出数：{s[:40]}') from None
        if len(w) < 3:
            raise Bad(f'.cube 里有一行不是三个数：{s[:40]}')
    if not 2 <= size <= 129:
        raise Bad('.cube 里没有写 LUT_3D_SIZE（2 到 129）。')
    if len(vals) != size ** 3 * 3:
        raise Bad(f'.cube 的数不够：LUT_3D_SIZE {size} 要 {size ** 3} 行，实际 {len(vals) // 3} 行。')
    if any(not b > a for a, b in zip(dmin, dmax)):
        raise Bad('.cube 的 DOMAIN_MIN、DOMAIN_MAX 不对。')
    return {'size': size, 'data': vals, 'dmin': dmin, 'dmax': dmax}


def read_cube(work, rel):
    from . import word_files
    path = Path(work) / rel
    if not path.is_file():
        raise Bad(f'项目里没有 {rel}。LUT 文件先放进项目文件夹（比如 调色/胶片.cube），再写 lut=那个相对路径。')
    word_files.checked(work, rel)
    if path.stat().st_size > 32e6:
        raise Bad(f'{rel} 超过 32 MB，不像 .cube。')
    try:
        text = path.read_text(encoding='utf-8-sig')
    except (OSError, UnicodeDecodeError):
        raise Bad(f'{rel} 读不出来（不是文本的 .cube）。') from None
    return parse_cube(text)


# ---------- 一个像素怎么变（和 grade.js 的 prepare 一样，numpy 一次算一批） ----------

def _spline(pts):
    n = len(pts)
    xs = np.array([p[0] for p in pts], float)
    ys = np.array([p[1] for p in pts], float)
    d = [(ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]) for i in range(n - 1)]
    m = [0.0] * n
    m[0], m[-1] = d[0], d[-1]
    for i in range(1, n - 1):
        m[i] = 0.0 if d[i - 1] * d[i] <= 0 else (d[i - 1] + d[i]) / 2
    for i in range(n - 1):
        if d[i] == 0:
            m[i] = m[i + 1] = 0.0
            continue
        a, b = m[i] / d[i], m[i + 1] / d[i]
        s = a * a + b * b
        if s > 9:
            t = 3 / math.sqrt(s)
            m[i], m[i + 1] = t * a * d[i], t * b * d[i]
    m = np.array(m)

    def f(x):
        i = np.clip(np.searchsorted(xs, x, side='left') - 1, 0, n - 2)
        h = xs[i + 1] - xs[i]
        t = (x - xs[i]) / h
        t2, t3 = t * t, t * t * t
        y = (2 * t3 - 3 * t2 + 1) * ys[i] + (t3 - 2 * t2 + t) * h * m[i] + (-2 * t3 + 3 * t2) * ys[i + 1] + (t3 - t2) * h * m[i + 1]
        return np.where(x <= xs[0], ys[0], np.where(x >= xs[-1], ys[-1], y))
    return f


def _hue_rgb(h):
    h = (h % 360) / 60
    x = 1 - abs(h % 2 - 1)
    return [(1, x, 0), (x, 1, 0), (0, 1, x), (0, x, 1), (x, 0, 1), (1, 0, x)][int(math.floor(h)) % 6]


def _wheel(w):
    if not w:
        return (0.0, 0.0, 0.0)
    c = _hue_rgb(w['hue'])
    mean = sum(c) / 3
    return tuple((v - mean) * w['amount'] * 0.3 + w['luma'] * 0.25 for v in c)


def _sample_cube(cube, rgb):
    n = cube['size']
    data = np.asarray(cube['data'], np.float64).reshape(n, n, n, 3)   # [b][g][r]
    lo, hi = np.array(cube['dmin']), np.array(cube['dmax'])
    u = np.clip((rgb - lo) / (hi - lo), 0, 1) * (n - 1)
    i0 = np.minimum(n - 2, np.floor(u).astype(int))
    f = u - i0
    out = np.zeros_like(rgb)
    for dz in (0, 1):
        for dy in (0, 1):
            for dx in (0, 1):
                w = (f[:, 0] if dx else 1 - f[:, 0]) * (f[:, 1] if dy else 1 - f[:, 1]) * (f[:, 2] if dz else 1 - f[:, 2])
                out += w[:, None] * data[i0[:, 2] + dz, i0[:, 1] + dy, i0[:, 0] + dx]
    return out


def _rgb2hsl(rgb):
    r, g, b = rgb[:, 0], rgb[:, 1], rgb[:, 2]
    mx, mn = rgb.max(1), rgb.min(1)
    l = (mx + mn) / 2
    d = mx - mn
    flat = d < 1e-9
    dd = np.where(flat, 1, d)
    s = np.where(flat, 0, np.where(l > 0.5, d / np.where(2 - mx - mn == 0, 1, 2 - mx - mn), d / np.where(mx + mn == 0, 1, mx + mn)))
    h = np.where(mx == r, (g - b) / dd + np.where(g < b, 6, 0), np.where(mx == g, (b - r) / dd + 2, (r - g) / dd + 4))
    return np.where(flat, 0, h * 60), s, l


def _hsl2rgb(h, s, l):
    q = np.where(l < 0.5, l * (1 + s), l + s - l * s)
    p = 2 * l - q
    h = h / 360

    def f(t):
        t = t % 1
        return np.where(t < 1 / 6, p + (q - p) * 6 * t, np.where(t < 1 / 2, q, np.where(t < 2 / 3, p + (q - p) * (2 / 3 - t) * 6, p)))
    out = np.stack([f(h + 1 / 3), f(h), f(h - 1 / 3)], 1)
    return np.where((s <= 0)[:, None], l[:, None], out)


def _band_weights(h):
    centers = [CENTER[b] for b in BANDS] + [360]
    w = {b: np.zeros_like(h) for b in BANDS}
    for i, band in enumerate(BANDS):
        a, z = centers[i], centers[i + 1]
        inside = (h >= a) & (h < z)
        t = (h - a) / (z - a)
        w[band] = w[band] + np.where(inside, 1 - t, 0)
        nxt = BANDS[(i + 1) % len(BANDS)]
        w[nxt] = w[nxt] + np.where(inside, t, 0)
    return w


def apply(p, rgb, cube=None):
    """rgb：N×3、0 到 1 的 numpy 数组。p：和 grade.js paramsAt 一样的参数表。回调完的 N×3。"""
    c01 = lambda v: np.clip(v, 0, 1)   # noqa: E731
    rgb = np.asarray(rgb, np.float64).copy()
    g = lambda k, d=0.0: p.get(k) if p.get(k) is not None else d   # noqa: E731
    b, k, S = g('brightness'), g('contrast'), 1 + g('saturation')
    light, T, Ti, hi, sh, fade = g('light'), g('temperature'), g('tint'), g('highlights'), g('shadows'), g('fade')
    mix = min(1, max(0, g('lut_mix', 1.0))) if cube is not None and p.get('lut') else 0
    if mix > 0:
        o = c01(_sample_cube(cube, rgb))
        rgb = rgb + (o - rgb) * mix
    if b or k:
        rgb = c01((c01(rgb * (1 + b)) - 0.5) * (1 + k) + 0.5)
    if light:
        rgb = np.power(rgb, 2.0 ** -light)
    if T or Ti:
        rgb = c01(rgb * np.array([1 + 0.2 * T + 0.05 * Ti, 1 - 0.2 * Ti, 1 - 0.2 * T + 0.05 * Ti]))
    if hi or sh:
        L = rgb @ np.array([0.2126, 0.7152, 0.0722])
        th = np.clip((L - 0.5) / 0.5, 0, 1)
        wH = th * th * (3 - 2 * th)
        ts = np.clip(L / 0.5, 0, 1)
        wS = 1 - ts * ts * (3 - 2 * ts)
        if hi:
            d = (hi * wH * 0.5)[:, None]
            rgb = rgb + (1 - rgb) * d if hi > 0 else rgb * (1 + d)
        if sh:
            d = (sh * wS * 0.5)[:, None]
            rgb = rgb + (1 - rgb) * d if sh > 0 else rgb * (1 + d)
        rgb = c01(rgb)
    cv = p.get('curves') or {}
    if cv.get('all'):
        rgb = c01(_spline(cv['all'])(rgb))
    for i, ch in enumerate('rgb'):
        if cv.get(ch):
            rgb[:, i] = c01(_spline(cv[ch])(rgb[:, i]))
    wh = p.get('wheels') or {}
    if any(wh.get(w) for w in WHEELS):
        oS, oM, oH = (np.array(_wheel(wh.get(w))) for w in WHEELS)
        rgb = c01(rgb + oS * (1 - rgb))
        rgb = np.power(rgb, 2.0 ** (-2 * oM))
        rgb = c01(rgb * (1 + oH))
    hsl = p.get('hsl')
    if hsl:
        h, s, l = _rgb2hsl(rgb)
        w = _band_weights(h)
        dh = sum(w[bd] * hsl[bd].get('h', 0) for bd in hsl)
        ds = sum(w[bd] * hsl[bd].get('s', 0) for bd in hsl)
        dl = sum(w[bd] * hsl[bd].get('l', 0) for bd in hsl)
        moved = (s > 0) & ((dh != 0) | (ds != 0) | (dl != 0))
        new = _hsl2rgb(h + 30 * dh, c01(s * (1 + ds)), c01(l + 0.25 * dl * s))
        rgb = np.where(moved[:, None], new, rgb)
    if S != 1:
        m = np.array([[0.213 + 0.787 * S, 0.715 - 0.715 * S, 0.072 - 0.072 * S],
                      [0.213 - 0.213 * S, 0.715 + 0.285 * S, 0.072 - 0.072 * S],
                      [0.213 - 0.213 * S, 0.715 - 0.715 * S, 0.072 + 0.928 * S]])
        rgb = c01(rgb @ m.T)
    if fade:
        rgb = 0.2 * fade + rgb * (1 - 0.3 * fade)
    return rgb


def vignette(rgb, w, h, v):
    ys, xs = np.mgrid[0:h, 0:w]
    x, y = (xs + 0.5) / w * 2 - 1, (ys + 0.5) / h * 2 - 1
    r = np.minimum(1, np.sqrt(x * x + y * y) / math.sqrt(2))
    s = r * r
    ww = (s * s * (3 - 2 * s)).reshape(-1, 1)
    return rgb * (1 - v * ww) if v > 0 else rgb + (1 - rgb) * (-v * ww)


# ---------- 量 ----------

def params_at(clip, t):
    """片段里时间线第 t 秒的参数（关键帧照 ops.interp 算）。"""
    from . import ops
    p = {}
    keys = clip.get('keys') if isinstance(clip.get('keys'), dict) else {}
    for k in KEYS:
        pts = keys.get(k)
        if pts:
            p[k] = ops.interp(pts, t - clip['start'], k) if hasattr(ops, 'interp') else pts[0][1]
        else:
            v = clip.get(k)
            p[k] = v if isinstance(v, (int, float)) and not isinstance(v, bool) else (1.0 if k == 'lut_mix' else 0.0)
    for k in ('hsl', 'curves', 'wheels', 'lut', 'sharpen', 'vignette', 'grain'):
        p[k] = clip.get(k)
    return p


def touched(keys):
    return any(k in FIELDS or k in ('brightness', 'contrast', 'saturation') for k in keys)


def _frame(path, at, image, crop):
    exe = shutil.which('ffmpeg')
    if not exe:
        return None
    try:
        done = subprocess.run([exe, '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', *([] if image else ['-ss', f'{max(0.0, at):.3f}']), '-i', str(path), '-frames:v', '1',
                               '-vf', 'scale=256:-2', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                              capture_output=True, timeout=30, stdin=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return None
    raw = done.stdout
    if done.returncode or not raw or len(raw) % (256 * 3):
        return None
    h = len(raw) // (256 * 3)
    img = np.frombuffer(raw, np.uint8).reshape(h, 256, 3).astype(np.float64) / 255
    if crop:
        y0, y1 = int(round(h * crop.get('t', 0))), h - int(round(h * crop.get('b', 0)))
        x0, x1 = int(round(256 * crop.get('l', 0))), 256 - int(round(256 * crop.get('r', 0)))
        if y1 - y0 >= 2 and x1 - x0 >= 2:
            img = img[y0:y1, x0:x1]
    return img


def stats(rgb):
    L = rgb @ np.array([0.2126, 0.7152, 0.0722])
    mx, mn = rgb.max(1), rgb.min(1)
    sat = np.where(mx > 1e-6, (mx - mn) / np.where(mx > 1e-6, mx, 1), 0)
    r, g, b = rgb.mean(0)
    return {'亮度': round(float(L.mean()) * 100, 1), '饱和度': round(float(sat.mean()) * 100, 1),
            '冷暖': round(float(r - b) * 100, 1), '绿品': round(float(g - (r + b) / 2) * 100, 1),
            '溢出': round(float((rgb.max(1) >= 254 / 255).mean()) * 100, 1), '死黑': round(float((L <= 3 / 255).mean()) * 100, 1)}


def _cast(warm, green):
    a = f'偏暖 {warm:+.1f}' if warm >= 0 else f'偏冷 {warm:+.1f}'
    b = f'偏绿 {green:+.1f}' if green >= 0 else f'偏品红 {green:+.1f}'
    return f'{a}、{b}'


def measure(work, doc, clip, at=None, look=None):
    """这一段在时间线第 at 秒（默认中间）那一帧调色前后的量，回一句话；量不了回空串。
    look 是盖在它上面的调节片段：这时「前」是这一段自己调好的样子，「后」再叠上调节片段。"""
    if np is None:
        return ''
    if clip.get('adjust'):
        tid = next((t['id'] for t in doc['tracks'] if any(c.get('id') == clip['id'] for c in t.get('clips') or [])), None)
        return measure_adjust(work, doc, tid, clip, at) if tid else ''
    if not clip.get('media'):
        return ''
    from . import ops
    rel = clip['media']
    kind = (ops.known(doc, rel) or {}).get('kind') or ops.media_kind(rel)
    if kind not in ('video', 'image'):
        return ''
    t = clip['start'] + clip['duration'] / 2 if at is None else at
    src = clip.get('in', 0) + (0 if clip.get('freeze') else (t - clip['start']) * clip.get('speed', 1))
    img = _frame(Path(work) / rel, src, kind == 'image', clip.get('crop'))
    if img is None:
        return ''
    h, w = img.shape[:2]
    before = img.reshape(-1, 3)

    def graded(c, rgb):
        p = params_at(c, t)
        out = apply(p, rgb, read_cube(work, p['lut']) if p.get('lut') else None)
        return vignette(out, w, h, p['vignette']) if p.get('vignette') else out
    if look is not None:
        before = graded(clip, before)
    after = graded(look if look is not None else clip, before)
    a, z = stats(before), stats(after)
    line = (f'量了第 {t:.2f} 秒那一帧（调色前→后）：亮度 {a["亮度"]}→{z["亮度"]}，饱和度 {a["饱和度"]}→{z["饱和度"]}，'
            f'偏色 {_cast(a["冷暖"], a["绿品"])} → {_cast(z["冷暖"], z["绿品"])}，高光溢出 {a["溢出"]}%→{z["溢出"]}%，死黑 {a["死黑"]}%→{z["死黑"]}%'
            '（亮度、饱和度 0 到 100；偏色是红减蓝、绿减红蓝平均，0 是不偏）。')
    warn = []
    if z['溢出'] > 5 and z['溢出'] - a['溢出'] > 2:
        warn.append(f'高光有 {z["溢出"]}% 溢出成纯白，像是调过头了，可以把 highlights 往负调或 light、brightness 调小')
    if z['死黑'] > 5 and z['死黑'] - a['死黑'] > 2:
        warn.append(f'暗部有 {z["死黑"]}% 死黑，可以把 shadows 往正调或 contrast 调小')
    if z['饱和度'] > 75 and z['饱和度'] - a['饱和度'] > 5:
        warn.append(f'饱和度到了 {z["饱和度"]}，颜色可能发艳，人脸会发红，可以把 saturation 调小')
    if abs(z['冷暖']) > 25 and abs(z['冷暖']) - abs(a['冷暖']) > 5:
        warn.append(f'冷暖偏了 {z["冷暖"]:+.1f}，偏得很重，确认是想要的风格')
    return line + ('注意：' + '；'.join(warn) + '。' if warn else '')


# ---------- 调节片段：cut adjust ----------

ADJUST_KEYS = ('brightness', 'contrast', 'saturation', *FIELDS, 'hidden', 'group', 'keys')
USAGE = 'cut adjust 集名 --at 秒 --dur 秒 [--track 画面轨] 键=值 … [--why 为什么]（放一段调节：这段时间里它下面所有画面一起调色，键同 cut set 的调色参数）'
EXAMPLE = 'cut adjust 第1集 --at 0 --dur 12 temperature=0.3 vignette=0.3 --why "整集统一偏暖、压四角"'
HOW_ADJUST = ('调节片段（adjust）：一条画面轨上放一段不带素材的调节，它那段时间里下面所有画面轨一起按它调色（色温、HSL、曲线、色轮、LUT、暗角都行，键同 cut set），'
              '文字轨不受影响。不写 --track 就放在最上面一条空着的画面轨（没有就新加一条「调节」轨）。之后用 cut set 集名 片段 键=值 改、cut key 打关键帧、cut trim、cut move、cut rm 照常用。'
              '回话给它下面那一段画面调色前后量出来的数。')


def under(doc, track_id, t):
    """调节片段下面、时间线第 t 秒那一刻最上面那段有素材的画面。"""
    best = None
    for tr in doc['tracks']:
        if tr.get('id') == track_id:
            break
        if tr.get('kind') != 'video' or tr.get('hidden'):
            continue
        for c in tr.get('clips') or []:
            if c.get('media') and not c.get('hidden') and c['start'] - 1e-6 <= t < c['start'] + c['duration']:
                best = c
    return best


def measure_adjust(work, doc, track_id, clip, at=None):
    t = clip['start'] + clip['duration'] / 2 if at is None else at
    base = under(doc, track_id, t)
    if base is None:
        return '它下面这段时间没有画面，量不了调色前后。'
    said = measure(work, doc, base, t, look=clip)
    return f'（量的是它下面 {base["id"]} 的画面，前是它自己调好的样子，后是叠上调节以后）' + said if said else ''


def cmd_adjust(work, me, argv, *, batch=None):
    from . import ops
    rest, sets = ops.split_sets(ops.loosen(argv))
    p = ops.parser('adjust')
    p.add_argument('--at', default=None)
    p.add_argument('--dur', default=None)
    p.add_argument('--track', default='')
    a = p.parse_args(rest)
    name, _, _ = ops.episode(work, a.episode)
    if a.at is None or a.dur is None:
        raise Bad(f'调节片段要写从第几秒开始、管几秒：{EXAMPLE}')
    if not sets:
        raise Bad(f'后面要写怎么调，比如 temperature=0.3。{EXAMPLE}')
    wrong = [k for k, _ in sets if k not in ADJUST_KEYS]
    if wrong:
        raise Bad(f'调节片段只管调色，没有 {"、".join(wrong)}。能写的：brightness、contrast、saturation、{"、".join(FIELDS)}。')
    dur = ops.number(a.dur, '--dur')
    if dur <= 1e-6:
        raise Bad('--dur 要大于 0。')

    def plan(doc):
        new_track = None
        if a.track:
            t = ops.track_of(doc, a.track)
            if t is None or t.get('kind') != 'video':
                raise Bad(f'{a.track} 不是这一集的画面轨（cut show {name} 看轨号）；调节片段要放在画面轨上，它管它下面的轨。')
            start = ops.where(t, a.at)
            ops.free(t, start, dur)
        else:
            start = ops.number(a.at, '--at') if a.at not in ('end',) else None
            if start is None:
                raise Bad('不写 --track 时 --at 要写秒数。')
            t = None
            tops = [x for x in doc['tracks'] if x.get('kind') == 'video' and not x.get('main')]
            if tops:
                try:
                    ops.free(tops[-1], start, dur)
                    t = tops[-1]
                except Bad:
                    t = None
            if t is None:
                new_track = ops.track_edit(doc, 'add', 'video', '调节')
                t = new_track
        cid = ops.new_id(doc)
        clip = ops.apply_sets('video', dict(id=cid, start=ops.r6(start), duration=ops.r6(dur), media='', adjust=True), sets)
        for k in [k for k, v in clip.items() if k in NUMS and v == (1 if k == 'lut_mix' else 0)]:
            clip.pop(k)
        if not any(clip.get(k) for k in (*FIELDS, 'brightness', 'contrast', 'saturation')) and not clip.get('keys'):
            raise Bad('写的调色参数都是 0，等于没调。')
        if clip.get('lut'):
            read_cube(work, clip['lut'])
        tid = t['id']
        probe_doc = {**doc, 'tracks': doc['tracks'] + ([new_track] if new_track else [])}
        said = measure_adjust(work, probe_doc, tid, clip)

        def apply(d):
            if new_track:
                d['tracks'].append(new_track)
            ops.place(ops.track_of(d, tid), clip)
        keys = '、'.join(ops.fill(f'attr.{k}') for k, _ in sets)
        return dict(what=f'在 {ops.lane(t)} 加了一段调节（{keys}）', track=tid, at=clip['start'], dur=clip['duration'], tracks=[tid], new=cid, apply=apply,
                    say=lambda d: (f'放好了：调节片段 {cid} 在 {tid}' + ('（新加的「调节」轨）' if new_track else '') +
                                   f' 的 {ops.sec(clip["start"])} 到 {ops.sec(clip["start"] + clip["duration"])} 秒，这段时间它下面所有画面轨都按它调：'
                                   + '，'.join(f'{k}={json.dumps(clip.get(k), ensure_ascii=False)}' for k, _ in sets) + '。' + said + ops.rev(d)))
    return ops.step(work, me, name, 'adjust', plan, a.why, a.force, batch=batch, near=dict(track=a.track or 'v1', at=a.at))


def key_note(work, doc, clip, at):
    """cut key 打了调色参数关键帧以后，量这一刻的调色前后。"""
    try:
        if clip.get('adjust'):
            tid = next(t['id'] for t in doc['tracks'] if any(c.get('id') == clip['id'] for c in t.get('clips') or []))
            return measure_adjust(work, doc, tid, clip, min(max(at, clip['start']), clip['start'] + clip['duration'] - 1e-3))
        return measure(work, doc, clip, min(max(at, clip['start']), clip['start'] + clip['duration'] - 1e-3))
    except (Bad, StopIteration, OSError, ValueError, KeyError, TypeError):
        return ''


def shown(c):
    """cut show、改动记录里调节片段的叫法：调节（调了哪几样）。"""
    names = [WORDS.get(f'attr.{k}', {'brightness': '亮度', 'contrast': '对比度', 'saturation': '饱和度'}.get(k, k))
             for k in ('brightness', 'contrast', 'saturation', *FIELDS) if c.get(k)]
    keyed = [k for k in (c.get('keys') or {}) if k in KEYS]
    return '调节（' + ('、'.join(names) or '没调') + (f'，{"、".join(keyed)} 打了关键帧' if keyed else '') + '）'
