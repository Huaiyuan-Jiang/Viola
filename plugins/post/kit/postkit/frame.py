"""一帧画面（或画面上的一块）：RGB 或 RGBA 字节，坐标一律按整张原画面算（左上角是 0,0）。

不装 numpy 也能逐个像素改（框不大时够快）；装了 numpy 用 array() 拿到可以直接改的数组，整张画面的活用它。
"""
try:
    import numpy
except ImportError:   # 没装就只能逐个像素改
    numpy = None


class Frame:
    def __init__(self, w, h, data=None, ch=3, x0=0, y0=0, i=0, t=0.0):
        self.w, self.h, self.ch, self.x0, self.y0 = int(w), int(h), int(ch), int(x0), int(y0)
        self.i, self.t = i, t   # 第几帧（这一段里从 0 数）、它在原片里的时间（秒）
        self.data = bytearray(data) if data is not None else bytearray(self.w * self.h * self.ch)
        if len(self.data) != self.w * self.h * self.ch:
            raise ValueError(f'字节数不对：{self.w}x{self.h}x{self.ch} 要 {self.w * self.h * self.ch}，给了 {len(self.data)}')

    def box(self):
        """这一块在整张画面上的位置 [x, y, w, h]。"""
        return [self.x0, self.y0, self.w, self.h]

    def inside(self, x, y):
        return self.x0 <= x < self.x0 + self.w and self.y0 <= y < self.y0 + self.h

    def _at(self, x, y):
        return ((int(y) - self.y0) * self.w + (int(x) - self.x0)) * self.ch

    def get(self, x, y):
        """(r, g, b) 或 (r, g, b, a)。坐标在这一块外面时报错。"""
        if not self.inside(x, y):
            raise IndexError(f'({x}, {y}) 不在这一块里（这一块是 {self.box()}）')
        k = self._at(x, y)
        return tuple(self.data[k:k + self.ch])

    def put(self, x, y, color):
        if self.inside(x, y):
            k = self._at(x, y)
            self.data[k:k + 3] = bytes(max(0, min(255, int(round(c)))) for c in color[:3])

    def mix(self, x, y, color, a):
        """把颜色按不透明度 a（0 到 1）叠上去。"""
        if self.inside(x, y) and a > 0:
            k, a = self._at(x, y), min(1.0, a)
            self.data[k:k + 3] = bytes(max(0, min(255, int(round(o * (1 - a) + c * a)))) for o, c in zip(self.data[k:k + 3], color[:3]))

    def copy(self):
        return Frame(self.w, self.h, self.data, self.ch, self.x0, self.y0, self.i, self.t)

    def crop(self, x, y, w, h):
        """取出其中一块（坐标按整张画面），返回新的 Frame。"""
        if not (self.inside(x, y) and self.inside(x + w - 1, y + h - 1)):
            raise IndexError(f'[{x}, {y}, {w}, {h}] 超出了这一块 {self.box()}')
        rows = [self.data[self._at(x, yy):self._at(x, yy) + w * self.ch] for yy in range(y, y + h)]
        return Frame(w, h, b''.join(rows), self.ch, x, y, self.i, self.t)

    def paste(self, img, x, y, opacity=1.0):
        """把另一张图（Frame，RGBA 时按它的透明度）贴到 (x, y)，坐标按整张画面，超出部分不贴。"""
        x, y = int(round(x)), int(round(y))
        for yy in range(max(y, self.y0), min(y + img.h, self.y0 + self.h)):
            for xx in range(max(x, self.x0), min(x + img.w, self.x0 + self.w)):
                k = ((yy - y) * img.w + (xx - x)) * img.ch
                a = (img.data[k + 3] / 255 if img.ch == 4 else 1.0) * opacity
                if a >= 1:
                    self.put(xx, yy, img.data[k:k + 3])
                elif a > 0:
                    self.mix(xx, yy, img.data[k:k + 3], a)

    def array(self):
        """numpy 数组（高, 宽, 通道），和这一帧共用同一块内存：改数组就是改这一帧。没装 numpy 时报错。"""
        if numpy is None:
            raise RuntimeError('这台电脑的 Python 没装 numpy：逐个像素用 get/put/mix 改，或者走 job.filter 用 ffmpeg 滤镜。')
        return numpy.frombuffer(self.data, dtype=numpy.uint8).reshape(self.h, self.w, self.ch)

    def set_array(self, arr):
        """把一个同样大小的 numpy 数组（uint8，或 0 到 255 的小数）写回这一帧。"""
        arr = numpy.clip(numpy.asarray(arr), 0, 255).astype(numpy.uint8).reshape(self.h, self.w, self.ch)
        self.data[:] = arr.tobytes()
