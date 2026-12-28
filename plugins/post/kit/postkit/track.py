"""跟着画面上一块东西走：先在缩小四倍的图上粗找，再在原尺寸上细找，最后用抛物线估到小数像素。只用标准库。

参考区域只取第 at 帧那一块，不随帧更新（不会越跟越漂）；被挡住时分数会掉下来，交给调用的人决定那几帧怎么办。
"""
from itertools import chain, islice
from operator import sub


def _patch(data, w, x, y, pw, ph):
    return b''.join(data[(y + r) * w + x:(y + r) * w + x + pw] for r in range(ph))


def _sad(data, w, tpl, tw, th, x, y):
    return sum(sum(map(abs, map(sub, data[(y + r) * w + x:(y + r) * w + x + tw], tpl[r * tw:(r + 1) * tw]))) for r in range(th))


def _shrink(data, w, h, k=4):
    W, H = w // k, h // k
    out = bytearray(W * H)
    for Y in range(H):
        rows = [data[(Y * k + j) * w:(Y * k + j) * w + W * k] for j in range(k)]
        for X in range(W):
            out[Y * W + X] = sum(sum(row[X * k:X * k + k]) for row in rows) // (k * k)
    return bytes(out), W, H


def _zncc(a, b):
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    da, db = [v - ma for v in a], [v - mb for v in b]
    num = sum(x * y for x, y in zip(da, db))
    den = (sum(x * x for x in da) * sum(y * y for y in db)) ** 0.5
    return num / den if den else 0.0


def _vertex(l, c, r):
    den = l - 2 * c + r
    return 0.5 * (l - r) / den if den > 0 else 0.0


def follow(frames, region, box, at, search):
    """frames：[(灰度字节, 宽, 高)]，都是 region 那一块。box：第 at 帧上参考区域的整张画面坐标。返回每帧 dict(dx, dy, score)。"""
    # 中途选模板时，模板之前的画面仍从第一帧起顺序搜索。
    rest = iter(frames)
    prefix = list(islice(rest, at + 1 if at >= 0 else None))
    move = tracker(prefix[at][0], region, box, search)
    frames = chain(prefix, rest)
    del prefix
    return [move(data) for data, _, _ in frames]


def tracker(reference, region, box, search):
    rx, ry, rw, rh = region
    x, y, w, h = box
    tx, ty = x - rx, y - ry
    if tx < 0 or ty < 0 or tx + w > rw or ty + h > rh:
        raise ValueError('参考区域超出了画面。')
    tpl = _patch(reference, rw, tx, ty, w, h)
    small_tpl, sw, sh = _shrink(tpl, w, h)
    cur = (tx, ty)

    def move(data):
        nonlocal cur
        fw, fh = rw, rh
        small, SW, SH = _shrink(data, fw, fh)
        best, cx0, cy0 = None, cur[0] // 4, cur[1] // 4

        def away(x, y):   # 旁边有一模一样的（同样的头像、图标），或者框里是一片纯色：一样像的里面取离上一次最近的
            return abs(x - cur[0]) + abs(y - cur[1])
        reach = max(1, search // 4)
        if sw >= 2 and sh >= 2:
            for oy in range(max(0, cy0 - reach), min(SH - sh, cy0 + reach) + 1):
                for ox in range(max(0, cx0 - reach), min(SW - sw, cx0 + reach) + 1):
                    s = _sad(small, SW, small_tpl, sw, sh, ox, oy), away(ox * 4, oy * 4)
                    if best is None or s < best[0]:
                        best = (s, ox * 4, oy * 4)
        gx, gy = (best[1], best[2]) if best else cur
        near = 3 if best else search   # 参考区域太小、缩小以后不到两个像素时没有粗找：直接在原尺寸上把整个搜索范围找一遍（区域小，找得快）
        costs = {}
        for gx, gy in ((gx, gy), cur):   # 粗找去了远处的，上一次的位置旁边也细看一遍：缩小以后旁边那个可能凑巧更像
            if cur in costs:
                break
            for oy in range(max(0, gy - near), min(fh - h, gy + near) + 1):
                for ox in range(max(0, gx - near), min(fw - w, gx + near) + 1):
                    costs[(ox, oy)] = _sad(data, fw, tpl, w, h, ox, oy)
        bx, by = min(costs, key=lambda p: (costs[p], away(*p)))
        c = costs[(bx, by)]
        fx = bx + (_vertex(costs[(bx - 1, by)], c, costs[(bx + 1, by)]) if (bx - 1, by) in costs and (bx + 1, by) in costs else 0)
        fy = by + (_vertex(costs[(bx, by - 1)], c, costs[(bx, by + 1)]) if (bx, by - 1) in costs and (bx, by + 1) in costs else 0)
        cur = (bx, by)
        return dict(dx=round(fx - tx, 3), dy=round(fy - ty, 3), score=round(_zncc(tpl, _patch(data, fw, bx, by, w, h)), 4))

    return move
