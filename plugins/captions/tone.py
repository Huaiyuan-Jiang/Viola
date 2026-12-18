"""按底下画面的亮度选深浅字：给底下的视频和时间段，抽几帧量字要放的那一块有多亮。
只读视频，用 OpenCV 直接读帧，不开 ffmpeg。"""
from .common import Bad, readable, secs

USAGE = 'captions tone 视频 --from 秒 --to 秒 [--region 左,上,宽,高] [--size 1920x1080] [--threshold 0.62]'
SAMPLES = 3


def cv():
    try:
        import cv2
    except ImportError:
        raise Bad('这台电脑的 Python 没装 OpenCV（读视频帧用的库），量不了底下画面的亮度。装上再试：python -m pip install opencv-python。'
                  '或者不用自动选，在命令里写 --tone light（浅色字）或 --tone dark（深色字）。')
    return cv2


class Sampler:
    """一个视频打开一次，反复量不同时间、不同位置的亮度。"""

    def __init__(self, work, given, canvas_w, canvas_h):
        self.cv2 = cv()
        self.path = readable(work, given, what='底下的视频')
        self.cap = self.cv2.VideoCapture(str(self.path))
        if not self.cap.isOpened():
            raise Bad(f'{self.path.name} 打不开，量不了亮度。确认它是视频文件。')
        self.fw = self.cap.get(self.cv2.CAP_PROP_FRAME_WIDTH) or canvas_w
        self.fh = self.cap.get(self.cv2.CAP_PROP_FRAME_HEIGHT) or canvas_h
        self.cw, self.ch = canvas_w, canvas_h

    def close(self):
        self.cap.release()

    def luma(self, t0, t1, rect):
        """视频第 t0 到 t1 秒里，画布上 rect=(左, 上, 右, 下) 那一块的平均亮度，0（黑）到 1（白）；取三帧的中间值。"""
        c = self.cv2
        l, t, r, b = rect
        x0, x1 = int(max(0, l) * self.fw / self.cw), int(min(self.cw, r) * self.fw / self.cw)
        y0, y1 = int(max(0, t) * self.fh / self.ch), int(min(self.ch, b) * self.fh / self.ch)
        if x1 - x0 < 2 or y1 - y0 < 2:
            raise Bad('要量亮度的那一块太小或在画面外。')
        vals = []
        span = max(t1 - t0, 0.0)
        for i in range(SAMPLES):
            at = max(0.0, t0 + span * (i + 0.5) / SAMPLES)
            self.cap.set(c.CAP_PROP_POS_MSEC, at * 1000)
            ok, frame = self.cap.read()
            if not ok or frame is None:
                continue
            crop = frame[y0:y1, x0:x1].astype('float32') / 255.0
            vals.append(float((crop[..., 0] * 0.0722 + crop[..., 1] * 0.7152 + crop[..., 2] * 0.2126).mean()))
        if not vals:
            raise Bad(f'读不到 {self.path.name} 里第 {secs(t0)} 到 {secs(t1)} 秒的画面（时间超出视频长度了？）。')
        return sorted(vals)[len(vals) // 2]


def run(args, ctx):
    from .clip import Parser
    p = Parser(USAGE)
    p.add_argument('video')
    p.add_argument('--from', dest='t0', required=True)
    p.add_argument('--to', dest='t1', required=True)
    p.add_argument('--region', default='')
    p.add_argument('--size', default='1920x1080')
    p.add_argument('--threshold', default='0.62')
    a = p.parse_args(args)
    from .common import canvas_from, parse_time
    W, H, _, _, _ = canvas_from(ctx['work'], '', a.size, '')
    t0, t1 = parse_time(a.t0, '--from'), parse_time(a.t1, '--to')
    if t1 <= t0:
        raise Bad('--to 要比 --from 晚。')
    try:
        thr = float(a.threshold)
    except ValueError:
        raise Bad(f'--threshold 要写 0 到 1 的数，你写的是 {a.threshold!r}。')
    if a.region:
        try:
            x, y, w, h = [float(v) for v in a.region.split(',')]
        except ValueError:
            raise Bad(f'--region 写成 左,上,宽,高（画布上的像素），你写的是 {a.region!r}。')
        rect, where = (x, y, x + w, y + h), f'画布上 {a.region} 那一块'
    else:
        rect, where = (W * 0.1, H * 0.78, W * 0.9, H * 0.94), '画面下方放字幕的那一条'
    s = Sampler(ctx['work'], a.video, W, H)
    try:
        v = s.luma(t0, t1, rect)
    finally:
        s.close()
    dark = v >= thr
    return (f'{s.path.name} 第 {secs(t0)} 到 {secs(t1)} 秒，{where}：平均亮度 {v:.2f}（0 黑、1 白，门槛 {thr:g}）。'
            f'{"偏亮，字用深色加白描边（--tone dark）" if dark else "不亮，字用浅色加黑描边（--tone light，默认的白字）"}。'
            '做字幕时直接写 --tone-from 这个视频，每一段字幕各自量、各自选。'), 0
