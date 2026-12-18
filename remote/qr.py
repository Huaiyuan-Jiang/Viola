"""A small QR Code generator (byte mode, versions 1-10, error correction L or M), standard library only, SVG output.

Enough for an address or a one-time pairing link (up to about 210 bytes). Written after the ISO/IEC 18004 layout rules:
finder, timing and alignment patterns, BCH-protected format and version words, Reed-Solomon codewords over GF(256) (0x11D),
and the best of the eight masks by the usual four-rule penalty."""

# level -> {version: (ecc codewords per block, [(block count, data codewords per block), ...])}
_BLOCKS = {
    'L': {1: (7, [(1, 19)]), 2: (10, [(1, 34)]), 3: (15, [(1, 55)]), 4: (20, [(1, 80)]), 5: (26, [(1, 108)]),
          6: (18, [(2, 68)]), 7: (20, [(2, 78)]), 8: (24, [(2, 97)]), 9: (30, [(2, 116)]), 10: (18, [(2, 68), (2, 69)])},
    'M': {1: (10, [(1, 16)]), 2: (16, [(1, 28)]), 3: (26, [(1, 44)]), 4: (18, [(2, 32)]), 5: (24, [(2, 43)]),
          6: (16, [(4, 27)]), 7: (18, [(4, 31)]), 8: (22, [(2, 38), (2, 39)]), 9: (22, [(3, 36), (2, 37)]), 10: (26, [(4, 43), (1, 44)])},
}
_FORMAT_BITS = {'L': 1, 'M': 0}
_ALIGN = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34], 7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}
MAX_VERSION = 10

_EXP, _LOG = [0] * 512, [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i], _LOG[_x] = _x, _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _mul(a, b):
    return 0 if not a or not b else _EXP[_LOG[a] + _LOG[b]]


def _generator(degree):
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        for j, c in enumerate(poly):
            nxt[j] ^= c
            nxt[j + 1] ^= _mul(c, _EXP[i])
        poly = nxt
    return poly


def _remainder(data, degree):
    gen = _generator(degree)
    rest = [0] * degree
    for byte in data:
        factor = byte ^ rest[0]
        rest = rest[1:] + [0]
        for i in range(degree):
            rest[i] ^= _mul(gen[i + 1], factor)
    return rest


def _capacity(version, level):
    ecc, groups = _BLOCKS[level][version]
    return sum(n * d for n, d in groups)


def _data_codewords(payload, version, level):
    bits = [0, 1, 0, 0]   # byte mode
    count_bits = 8 if version < 10 else 16
    bits += [(len(payload) >> i) & 1 for i in range(count_bits - 1, -1, -1)]
    for byte in payload:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    total = _capacity(version, level) * 8
    bits += [0] * min(4, total - len(bits))
    bits += [0] * (-len(bits) % 8)
    words = [int(''.join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    used = len(words)
    while len(words) < total // 8:
        words.append((0xEC, 0x11)[(len(words) - used) % 2])
    return words


def _interleave(words, version, level):
    ecc, groups = _BLOCKS[level][version]
    blocks, at = [], 0
    for count, size in groups:
        for _ in range(count):
            blocks.append(words[at:at + size])
            at += size
    ecc_blocks = [_remainder(b, ecc) for b in blocks]
    out = []
    for i in range(max(len(b) for b in blocks)):
        for b in blocks:
            if i < len(b):
                out.append(b[i])
    for i in range(ecc):
        for b in ecc_blocks:
            out.append(b[i])
    return out


def _bch(value, poly, bits_total, shift):
    value <<= shift
    for i in range(bits_total - 1, shift - 1, -1):
        if (value >> i) & 1:
            value ^= poly << (i - shift)
    return value


class _Matrix:
    def __init__(self, version):
        self.version = version
        self.size = 17 + 4 * version
        self.cells = [[False] * self.size for _ in range(self.size)]
        self.fixed = [[False] * self.size for _ in range(self.size)]

    def put(self, x, y, dark, fixed=True):
        if 0 <= x < self.size and 0 <= y < self.size:
            self.cells[y][x] = bool(dark)
            if fixed:
                self.fixed[y][x] = True

    def finder(self, cx, cy):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                d = max(abs(dx), abs(dy))
                self.put(cx + dx, cy + dy, d not in (2, 4))

    def alignment(self, cx, cy):
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                self.put(cx + dx, cy + dy, max(abs(dx), abs(dy)) != 1)

    def function_patterns(self):
        n = self.size
        for i in range(n):
            self.put(6, i, i % 2 == 0)
            self.put(i, 6, i % 2 == 0)
        self.finder(3, 3)
        self.finder(n - 4, 3)
        self.finder(3, n - 4)
        pos = _ALIGN[self.version]
        for i, cy in enumerate(pos):
            for j, cx in enumerate(pos):
                if (i == 0 and j == 0) or (i == 0 and j == len(pos) - 1) or (i == len(pos) - 1 and j == 0):
                    continue
                self.alignment(cx, cy)
        self.format_bits(0, 'M')   # reserve the areas
        if self.version >= 7:
            word = (self.version << 12) | _bch(self.version, 0x1F25, 18, 12)
            for i in range(18):
                bit = (word >> i) & 1
                a, b = n - 11 + i % 3, i // 3
                self.put(a, b, bit)
                self.put(b, a, bit)
        self.put(8, n - 8, True)   # the always-dark module

    def format_bits(self, mask, level):
        data = (_FORMAT_BITS[level] << 3) | mask
        word = ((data << 10) | _bch(data, 0x537, 15, 10)) ^ 0x5412
        n = self.size

        def bit(i):
            return (word >> i) & 1
        for i in range(0, 6):
            self.put(8, i, bit(i))
        self.put(8, 7, bit(6))
        self.put(8, 8, bit(7))
        self.put(7, 8, bit(8))
        for i in range(9, 15):
            self.put(14 - i, 8, bit(i))
        for i in range(0, 8):
            self.put(n - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.put(8, n - 15 + i, bit(i))
        self.put(8, n - 8, True)

    def place(self, codewords):
        bits = [(w >> i) & 1 for w in codewords for i in range(7, -1, -1)]
        n, k, up = self.size, 0, True
        x = n - 1
        while x > 0:
            if x == 6:
                x -= 1
            for step in range(n):
                y = n - 1 - step if up else step
                for dx in (0, 1):
                    xx = x - dx
                    if not self.fixed[y][xx]:
                        self.cells[y][xx] = bool(bits[k]) if k < len(bits) else False
                        k += 1
            up = not up
            x -= 2


_MASKS = [lambda x, y: (x + y) % 2 == 0, lambda x, y: y % 2 == 0, lambda x, y: x % 3 == 0, lambda x, y: (x + y) % 3 == 0,
          lambda x, y: (x // 3 + y // 2) % 2 == 0, lambda x, y: x * y % 2 + x * y % 3 == 0,
          lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0, lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0]


def _penalty(cells):
    n, score = len(cells), 0
    for grid in (cells, [list(r) for r in zip(*cells)]):
        for row in grid:
            run = 1
            for i in range(1, n):
                if row[i] == row[i - 1]:
                    run += 1
                    if run == 5:
                        score += 3
                    elif run > 5:
                        score += 1
                else:
                    run = 1
            text = ''.join('1' if c else '0' for c in row)
            score += 40 * (text.count('10111010000') + text.count('00001011101'))
    for y in range(n - 1):
        for x in range(n - 1):
            if cells[y][x] == cells[y][x + 1] == cells[y + 1][x] == cells[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, cells))
    score += 10 * (abs(dark * 20 - n * n * 10) // (n * n))
    return score


def encode(text, level='M'):
    """The module grid (list of rows of bool, True = dark) for the text, quiet zone not included."""
    if level not in _BLOCKS:
        raise ValueError('纠错等级只支持 L 或 M。')
    payload = text.encode('utf-8')
    for version in range(1, MAX_VERSION + 1):
        capacity = _capacity(version, level) - (2 if version < 10 else 3)
        if len(payload) <= capacity:
            break
    else:
        raise ValueError('二维码装不下这么长的内容。')
    words = _data_codewords(payload, version, level)
    codewords = _interleave(words, version, level)
    base = _Matrix(version)
    base.function_patterns()
    base.place(codewords)
    best = None
    for mask, rule in enumerate(_MASKS):
        m = _Matrix(version)
        m.fixed = [row[:] for row in base.fixed]
        m.cells = [row[:] for row in base.cells]
        for y in range(m.size):
            for x in range(m.size):
                if not m.fixed[y][x] and rule(x, y):
                    m.cells[y][x] = not m.cells[y][x]
        m.format_bits(mask, level)
        score = _penalty(m.cells)
        if best is None or score < best[0]:
            best = (score, m.cells)
    return best[1]


def to_svg(text, level='M', border=4, scale=6, dark='#000000', light='#ffffff'):
    """A self-contained SVG document for the text (one path of dark squares on a light background)."""
    cells = encode(text, level)
    n = len(cells)
    parts = []
    for y, row in enumerate(cells):
        x = 0
        while x < n:
            if row[x]:
                start = x
                while x < n and row[x]:
                    x += 1
                parts.append(f'M{start + border},{y + border}h{x - start}v1h-{x - start}z')
            else:
                x += 1
    size = n + border * 2
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="{size * scale}" height="{size * scale}" '
            f'shape-rendering="crispEdges" role="img" aria-label="二维码"><rect width="100%" height="100%" fill="{light}"/>'
            f'<path d="{"".join(parts)}" fill="{dark}"/></svg>')


def to_data_url(text, level='M'):
    from urllib.parse import quote
    return 'data:image/svg+xml;charset=utf-8,' + quote(to_svg(text, level), safe='')
