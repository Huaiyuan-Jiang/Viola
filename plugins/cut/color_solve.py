"""一键调色和色彩匹配的算法：拿几帧像素，按 grade.apply（剪辑页和导出同一套算式）一样样试，
自己量、自己调到目标，回要写进片段的调色参数和前后的数。只做计算，不读写文件。"""
from . import grade

np = grade.np

AUTO_FIELDS = ('brightness', 'contrast', 'saturation', 'light', 'temperature', 'tint', 'highlights', 'shadows')
MATCH_FIELDS = ('brightness', 'contrast', 'saturation', 'light', 'temperature', 'tint')
def luma(rgb):
    return rgb @ np.array([0.2126, 0.7152, 0.0722])


def calm_of(rgb):
    """量偏色用的像素：颜色不太浓、不太黑也不太白的。少于 5% 时用全部像素。"""
    L = luma(rgb)
    mx, mn = rgb.max(1), rgb.min(1)
    sat = np.where(mx > 1e-6, (mx - mn) / np.where(mx > 1e-6, mx, 1), 0)
    calm = (sat < 0.35) & (L > 0.06) & (L < 0.94)
    return calm if calm.mean() > 0.05 else np.ones(len(rgb), bool)


def metrics(rgb, mask=None, calm=None):
    """一批像素的几样数（都是 0 到 1 的小数）：平均亮度、反差（亮度 5% 到 95% 分位之差）、饱和度、偏色（冷暖、绿品，只算 calm 那些像素，
    不给就按这批像素自己挑颜色不太浓的）、高光溢出、死黑比例；mask 给了时另算这些像素（脸）的平均亮度。"""
    L = luma(rgb)
    mx, mn = rgb.max(1), rgb.min(1)
    sat = np.where(mx > 1e-6, (mx - mn) / np.where(mx > 1e-6, mx, 1), 0)
    r, g, b = rgb[calm_of(rgb) if calm is None else calm].mean(0)
    out = dict(L=float(L.mean()), spread=float(np.percentile(L, 95) - np.percentile(L, 5)), sat=float(sat.mean()),
               warm=float(r - b), green=float(g - (r + b) / 2), clip=float((mx >= 254 / 255).mean()), crush=float((L <= 3 / 255).mean()))
    if mask is not None and mask.any():
        out['face'] = float(L[mask].mean())
    return out


def shown(m):
    """给人看的：0 到 100 的数，偏色带方向。"""
    return dict(亮度=round(m['L'] * 100, 1), 反差=round(m['spread'] * 100, 1), 饱和度=round(m['sat'] * 100, 1),
                冷暖=round(m['warm'] * 100, 1), 绿品=round(m['green'] * 100, 1), 溢出=round(m['clip'] * 100, 1), 死黑=round(m['crush'] * 100, 1),
                **({'脸': round(m['face'] * 100, 1)} if 'face' in m else {}))


def cast(warm, green):
    return grade._cast(warm, green)


def line(a, z, face=False):
    """前 → 后 一句。a、z 是 shown() 的结果。"""
    s = (f'亮度 {a["亮度"]}→{z["亮度"]}，反差 {a["反差"]}→{z["反差"]}，饱和度 {a["饱和度"]}→{z["饱和度"]}，'
         f'偏色 {cast(a["冷暖"], a["绿品"])} → {cast(z["冷暖"], z["绿品"])}')
    if z['溢出'] or a['溢出']:
        s += f'，高光溢出 {a["溢出"]}%→{z["溢出"]}%'
    if z['死黑'] or a['死黑']:
        s += f'，死黑 {a["死黑"]}%→{z["死黑"]}%'
    if face and '脸' in a:
        s += f'，脸的亮度 {a["脸"]}→{z["脸"]}'
    return s


class Probe:
    """一段的几帧像素和它自己的调色参数（要解的那几样先清零），试一组参数就量一次。量偏色的像素按清零后的样子挑一次、之后不变，试的时候数才是单调的。"""

    def __init__(self, base_params, rgb, cube=None, fields=AUTO_FIELDS, mask=None):
        self.base = dict(base_params)
        for k in fields:
            self.base[k] = 0.0
        self.rgb, self.cube, self.mask = rgb, cube, mask
        self.calls = 0
        self.calm = calm_of(self.run({}))

    def run(self, x):
        self.calls += 1
        p = dict(self.base)
        p.update({k: v for k, v in x.items() if v})
        return grade.apply(p, self.rgb, self.cube)

    def m(self, x):
        return metrics(self.run(x), self.mask, self.calm)


def solve1(f, target, lo, hi, rising=True, steps=16):
    """f 单调时找 f(x)=target 的 x（夹在 lo 到 hi）。"""
    a, b = lo, hi
    fa, fb = f(a), f(b)
    if rising:
        if target <= fa:
            return a
        if target >= fb:
            return b
    else:
        if target >= fa:
            return a
        if target <= fb:
            return b
    for _ in range(steps):
        mid = (a + b) / 2
        v = f(mid)
        if (v < target) == rising:
            a = mid
        else:
            b = mid
    return round((a + b) / 2, 4)


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def balance(pr, x, warm_t, green_t, lim=(0.4, 0.3)):
    for _ in range(2):
        x['temperature'] = solve1(lambda v: pr.m({**x, 'temperature': v})['warm'], warm_t, -lim[0], lim[0], True)
        x['tint'] = solve1(lambda v: pr.m({**x, 'tint': v})['green'], green_t, -lim[1], lim[1], False)


def auto(pr):
    """一键调色：回 (要写的参数, 原样的数, 调完的数, 定的目标说明)。原样的数是这一段去掉要解的那几样以后的样子（重复跑不叠加）。"""
    m0 = pr.m({})
    x = {k: 0.0 for k in AUTO_FIELDS}
    notes = []
    # 1. 曝光：往 0.44 拉近三分之二，暗的场景还是偏暗、亮的还是偏亮
    L_t = clamp(0.44 + (m0['L'] - 0.44) * 0.35, 0.28, 0.56)
    x['light'] = solve1(lambda v: pr.m({**x, 'light': v})['L'], L_t, -0.7, 0.7)
    if x['light'] >= 0.7 and pr.m(x)['L'] < L_t - 0.02:   # 光感拉满还不够亮（很暗的夜景）：再加一点亮度
        x['brightness'] = solve1(lambda v: pr.m({**x, 'brightness': v})['L'], L_t, 0, 0.3)
    if 'face' in m0:   # 有人脸：脸比原来亮一档（最多到 0.45），整体不过 0.58
        face_t = min(0.45, m0['face'] + 0.2)
        if pr.m(x)['face'] < face_t:
            lf = solve1(lambda v: pr.m({**x, 'light': v})['face'], face_t, x['light'], 0.7)
            if pr.m({**x, 'light': lf})['L'] <= 0.58:
                x['light'] = lf
                notes.append(f'脸的亮度到 {face_t * 100:.0f}')
    # 2. 反差：只给灰蒙蒙的画面加，加到暗部开始死黑、亮部开始溢出就停
    m1 = pr.m(x)
    if m1['spread'] < 0.5:
        want = min(0.6, m1['spread'] + 0.15)
        k = solve1(lambda v: pr.m({**x, 'contrast': v})['spread'], want, 0, 0.3)
        while k > 0:
            mk = pr.m({**x, 'contrast': k})
            if mk['crush'] <= max(m1['crush'] + 0.005, 0.01) and mk['clip'] <= max(m1['clip'] + 0.005, 0.01):
                break
            k = round(k - 0.03, 3)
        if k > 0:
            x['contrast'] = k
            x['light'] = solve1(lambda v: pr.m({**x, 'light': v})['L'], max(L_t, pr.m(x)['L']) if 'face' in m0 else L_t, -0.7, 0.7)
            notes.append(f'反差从 {m1["spread"] * 100:.0f} 加到 {pr.m(x)["spread"] * 100:.0f}')
    # 3. 高光、暗部救回来
    m2 = pr.m(x)
    clip_t = max(0.01, m0['clip'] * 0.5)
    if m2['clip'] > clip_t:
        x['highlights'] = solve1(lambda v: pr.m({**x, 'highlights': v})['clip'], clip_t, -0.8, 0, True)
        notes.append(f'高光溢出压到 {clip_t * 100:.1f}% 以内')
    crush_t = max(0.01, m0['crush'] * 0.5)
    if m2['crush'] > crush_t:
        x['shadows'] = solve1(lambda v: pr.m({**x, 'shadows': v})['crush'], crush_t, 0, 0.6, False)
        notes.append(f'死黑压到 {crush_t * 100:.1f}% 以内')
    # 4. 白平衡：颜色不浓的像素平均下来不偏，留三成原来的冷暖（日落、灯光的味道不全抹掉）
    warm_t = clamp(m0['warm'] * 0.3, -0.015, 0.025)
    green_t = clamp(m0['green'] * 0.3, -0.01, 0.01)
    balance(pr, x, warm_t, green_t)
    # 5. 饱和度：淡的提起来，太艳的收一点；有人脸封顶 0.45
    s0 = m0['sat']   # 按原样的饱和度定目标：提亮以后颜色会变淡，要补回来
    sat_t = (min(0.3, s0 * 1.35 + 0.02) if s0 < 0.2 else 0.5 if s0 > 0.55 else s0 * 1.05)
    if 'face' in m0:
        sat_t = min(sat_t, 0.45)
    x['saturation'] = solve1(lambda v: pr.m({**x, 'saturation': v})['sat'], sat_t, -0.4, 0.4)
    balance(pr, x, warm_t, green_t)
    m3 = metrics(pr.run(x), pr.mask)   # 回话里的数按调完的样子自己挑像素量，和 cut set 回话、别处量法一样
    out = {k: round(float(v), 3) for k, v in x.items() if abs(v) >= 0.005}
    aim = (f'目标：亮度 {L_t * 100:.0f}（原来 {m0["L"] * 100:.0f}，往中间拉近三分之二）、偏色 {cast(warm_t * 100, green_t * 100)}（留三成原来的冷暖）、'
           f'饱和度 {sat_t * 100:.0f}' + ('；' + '、'.join(notes) if notes else ''))
    return out, m0, m3, aim


def cast_curve(dr, dg):
    """偏色太重、色温色调拉满还对不上时用的分通道曲线：中间调红往上蓝往下（dr），绿往上（dg）。"""
    c = {}
    if abs(dr) >= 0.002:
        c['r'] = [[0, 0], [0.5, round(0.5 + dr / 2, 4)], [1, 1]]
        c['b'] = [[0, 0], [0.5, round(0.5 - dr / 2, 4)], [1, 1]]
    if abs(dg) >= 0.002:
        c['g'] = [[0, 0], [0.5, round(0.5 + dg, 4)], [1, 1]]
    return c or None


def match(pr, ref, curves=True):
    """把这一段调到和参照的数一样：亮度、反差、饱和度、冷暖、绿品。ref 是参照 metrics()。回 (参数, 原样的数, 调完的数)。
    curves 为真（这一段自己没有曲线）时，色温色调拉满还差得多的偏色再用分通道曲线补。"""
    m0 = pr.m({})
    x = {k: 0.0 for k in MATCH_FIELDS}

    def rounds(n):
        for _ in range(n):
            if abs(pr.m(x)['spread'] - ref['spread']) > 0.06:   # 反差只在差得明显时才动：降反差会把暗部抬灰、颜色变淡
                x['contrast'] = solve1(lambda v: pr.m({**x, 'contrast': v})['spread'], ref['spread'], -0.25, 0.3)
            x['light'] = solve1(lambda v: pr.m({**x, 'light': v})['L'], ref['L'], -0.9, 0.9)
            x['saturation'] = solve1(lambda v: pr.m({**x, 'saturation': v})['sat'], ref['sat'], -0.8, 0.6)   # 饱和度最多加六成：再多蓝、红这类本来就浓的颜色会艳到发假
            balance(pr, x, ref['warm'], ref['green'], (0.7, 0.5))
    rounds(3)
    m = pr.m(x)
    if curves and (abs(m['warm'] - ref['warm']) > 0.02 or abs(m['green'] - ref['green']) > 0.02):
        dr = solve1(lambda v: pr.m({**x, 'curves': cast_curve(v, 0)})['warm'], ref['warm'], -0.5, 0.5)
        dg = solve1(lambda v: pr.m({**x, 'curves': cast_curve(dr, v)})['green'], ref['green'], -0.3, 0.3)
        x['curves'] = cast_curve(dr, dg)
        rounds(2)
    for _ in range(2):   # 参照的偏色是按它自己调好的样子挑像素量的；这一段也按调完的样子重挑一次再对，两边才是同一个量法
        pr.calm = calm_of(pr.run(x))
        balance(pr, x, ref['warm'], ref['green'], (0.7, 0.5))
    m3 = metrics(pr.run(x), pr.mask)
    out = {k: (v if isinstance(v, dict) else round(float(v), 3)) for k, v in x.items() if v and (isinstance(v, dict) or abs(v) >= 0.005)}
    return out, m0, m3


def gap(a, b):
    """两组数差多远：亮度、反差、饱和度、冷暖、绿品的差（0 到 100 的单位），和一个总数（各项绝对值加起来）。"""
    d = dict(亮度=b['L'] - a['L'], 反差=b['spread'] - a['spread'], 饱和度=b['sat'] - a['sat'], 冷暖=b['warm'] - a['warm'], 绿品=b['green'] - a['green'])
    d = {k: round(v * 100, 1) for k, v in d.items()}
    return d, round(sum(abs(v) for v in d.values()), 1)
