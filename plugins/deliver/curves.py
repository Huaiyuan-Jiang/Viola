"""时间线里的曲线、关键帧、淡入淡出怎么算（照时间线格式「关键帧」一节和缓动的约定），给 Premiere XML 的直线关键帧用。

和剪辑页、导出器同一套算式：曲线六种，一截曲线 P(名字, p0, p1, s)，音量关键帧里 in、out、in_out 那几段按分贝走。
"""
import math
from bisect import bisect_left
import re

EPS = 1e-6
NAMES = ('linear', 'in', 'out', 'in_out', 'power_up', 'power_down')
DB_CURVES = ('in', 'out', 'in_out')


class BadCurve(ValueError):
    pass


# bezier:0.1:0.8：三次贝塞尔，两个数是控制柄的高度（0 到 1，最多六位小数），横坐标固定在 1/3 和 2/3，所以曲线参数就是时间进度。
# 和 shell/cut/model.js 的 handles、curve 是同一套。
BEZIER = re.compile(r'^bezier:(0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?):(0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?)$')


def handles(name):
    m = BEZIER.match(name) if isinstance(name, str) else None
    return (float(m[1]), float(m[2])) if m else None


def known(name):
    return name in NAMES or handles(name) is not None


def ease(name, p):
    p = min(1.0, max(0.0, p))
    if name == 'linear':
        return p
    if name == 'in':
        return p ** 3
    if name == 'out':
        return 1 - (1 - p) ** 3
    if name == 'in_out':
        return 4 * p ** 3 if p < 0.5 else 1 - 4 * (1 - p) ** 3
    if name == 'power_up':
        return math.sin(math.pi * p / 2)
    if name == 'power_down':
        return 1 - math.cos(math.pi * p / 2)
    h = handles(name)
    if h:
        return p * (3 * (1 - p) * ((1 - p) * h[0] + p * h[1]) + p * p)
    raise BadCurve(f'认不出的曲线名 {name!r}（只认 {"、".join(NAMES)}，还有 bezier:0.1:0.8 这样的写法）')


def part(name, p0, p1, s):
    """曲线 name 从 p0 到 p1 的那一截，重新拉满到 0 到 1；s 是这一截里的进度。"""
    s = min(1.0, max(0.0, s))
    if name == 'linear':
        return s
    a, b = ease(name, p0), ease(name, p1)
    if b - a <= 1e-12:
        return s
    return (ease(name, p0 + (p1 - p0) * s) - a) / (b - a)


def parse_keys(raw, prop=''):
    """[[t, v], [t, v, 曲线], [t, v, 曲线, p0, p1], ...] 读成 [(t, v, 曲线, p0, p1)]，写错照实报。"""
    out = []
    for i, e in enumerate(raw or []):
        where = f'{prop} 第 {i + 1} 个关键帧'
        if not isinstance(e, (list, tuple)) or len(e) not in (2, 3, 5):
            raise BadCurve(f'{where}不是 2、3、5 个元素的列表')
        t, v = e[0], e[1]
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in (t, v)):
            raise BadCurve(f'{where}的时间或值不是数')
        name, p0, p1 = 'linear', 0.0, 1.0
        if len(e) >= 3:
            name = e[2]
            if not known(name):
                raise BadCurve(f'{where}的曲线名 {name!r} 认不出（只认 {"、".join(NAMES)}，还有 bezier:0.1:0.8 这样的写法）')
        if len(e) == 5:
            p0, p1 = e[3], e[4]
            if not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in (p0, p1)) or not (0 <= p0 < p1 <= 1):
                raise BadCurve(f'{where}的 p0、p1 不满足 0 ≤ p0 < p1 ≤ 1')
        out.append((float(t), float(v), name, float(p0), float(p1)))
    out.sort(key=lambda k: k[0])
    return out


def _db(v):
    return 20 * math.log10(max(v, 0.001))


def interp(keys, u, prop=''):
    """片段里第 u 秒的值。keys 是 parse_keys 的结果。"""
    if u <= keys[0][0]:
        return keys[0][1]
    if u >= keys[-1][0]:
        return keys[-1][1]
    i = bisect_left(keys, (u,))
    a, b = keys[i - 1], keys[i]
    if b[0] - a[0] <= EPS:
        return b[1]
    s = (u - a[0]) / (b[0] - a[0])
    p = part(a[2], a[3], a[4], s)
    if prop == 'volume' and a[2] in DB_CURVES:
        if s >= 1:
            return b[1]
        return 10 ** ((_db(a[1]) + (_db(b[1]) - _db(a[1])) * p) / 20)
    return a[1] + (b[1] - a[1]) * p


def ramp_in(into, length, start, name='linear', p0=0.0):
    """淡入（渐显）在离片段开头 into 秒时的倍数。"""
    if not (length > 0) or into >= length:
        return 1.0
    return start + (1 - start) * part(name, p0, 1.0, max(0.0, into) / length)


def ramp_out(left, length, end, name='linear', p1=1.0):
    """淡出（渐隐）在离片段结尾 left 秒时的倍数。"""
    if not (length > 0) or left >= length:
        return 1.0
    return 1 - (1 - end) * part(name, 0.0, p1, 1 - max(0.0, left) / length)
