"""套模板、一键成片时量素材。

每段视频解码成每秒 2 张的小图（只解码，不编码），量亮度、颜色、动得多不多、清不清楚、有没有硬切，
按坑位要的长度挑「动得最足、最清楚、不跨硬切、不黑不爆」的一段；图片量颜色和亮暗。
整批的量数也给一键成片挑模板用（竖横、亮暗、冷暖、绿多蓝多、有没有人脸、动得快慢）。
numpy、cv2、Pillow 都是可选的：缺了就不量，坑位从头取、回话照实说没量。
"""
import subprocess

try:
    import numpy as np
except ImportError:
    np = None
cv2 = Image = None
_TRIED = False


def _load():
    """cv2、Pillow 用到时才 import（cut 每条命令都会 import 这个文件）。"""
    global cv2, Image, _TRIED
    if not _TRIED:
        _TRIED = True
        try:
            import cv2
        except ImportError:
            pass
        try:
            from PIL import Image
        except ImportError:
            pass

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
FPS = 2.0
W = 192
MOST = 150.0   # 一段素材最多看前这么多秒


def _stats(rgb):
    """一张或一叠 RGB（0 到 255）的亮度、饱和度、冷暖、绿、蓝的占比。"""
    x = rgb.reshape(-1, 3).astype('float32') / 255
    r, g, b = x[:, 0], x[:, 1], x[:, 2]
    mx, mn = x.max(axis=1), x.min(axis=1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    colorful = sat > 0.25
    green = float(((g > r * 1.08) & (g > b * 1.02) & colorful).mean())
    blue = float(((b > r * 1.15) & (b > g * 1.0) & colorful).mean())
    warm = float((r - b).mean())
    return dict(lum=float(lum.mean()), sat=float(sat.mean()), warm=warm, green=green, blue=blue)


def _faces(frames):
    if cv2 is None or not len(frames):
        return 0
    from .ops import face_model   # 软件装在带中文的目录里时按路径载不进模型，它从内存载；载不进来回 None
    det = face_model(cv2)
    if det is None:
        return 0
    best = 0
    for f in frames:
        g = cv2.cvtColor(np.ascontiguousarray(f), cv2.COLOR_RGB2GRAY)
        g = cv2.resize(g, (g.shape[1] * 2, g.shape[0] * 2))
        try:
            hits = det.detectMultiScale(g, 1.15, 5, minSize=(28, 28))
        except cv2.error:
            return int(best)
        best = max(best, len(hits))
    return int(best)


def _decode(path, duration, width, height):
    h = max(2, int(round(W * height / max(1, width) / 2)) * 2)
    t = min(duration or MOST, MOST)
    try:
        done = subprocess.run(['ffmpeg', '-v', 'error', '-dts_delta_threshold', '1000000', '-t', f'{t:.3f}', '-i', str(path), '-an', '-vf', f'fps={FPS},scale={W}:{h}', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'],
                              capture_output=True, timeout=40, creationflags=HIDE, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    n = len(done.stdout) // (W * h * 3)
    if n < 1:
        return None
    return np.frombuffer(done.stdout[:n * W * h * 3], dtype=np.uint8).reshape(n, h, W, 3)


def measure(path, info):
    """量一份素材。info 是 ops.probe 的结果。回 dict：kind、portrait、lum、sat、warm、green、blue、faces、motion、
    以及视频的逐格 score（每 0.5 秒一格的好坏）、cuts（硬切在第几格）、measured（量没量成）。"""
    kind = info.get('kind')
    m = dict(kind=kind, portrait=(info.get('height') or 0) > (info.get('width') or 1) * 1.1, duration=float(info.get('duration') or 0),
             lum=0.5, sat=0.3, warm=0.0, green=0.0, blue=0.0, faces=0, motion=0.0, measured=False)
    _load()
    if np is None:
        return m
    if kind == 'image':
        if Image is None:
            return m
        try:
            with Image.open(path) as im:
                im = im.convert('RGB')
                im.thumbnail((W, W))
                arr = np.asarray(im)
        except OSError:
            return m
        m.update(_stats(arr), faces=_faces([arr]), measured=True)
        return m
    if kind != 'video':
        return m
    frames = _decode(path, m['duration'], info.get('width') or 16, info.get('height') or 9)
    if frames is None:
        return m
    gray = frames.astype('float32').mean(axis=3) / 255
    diff = np.zeros(len(gray), dtype='float32')
    if len(gray) > 1:
        diff[1:] = np.abs(np.diff(gray, axis=0)).mean(axis=(1, 2))
    lap = np.abs(gray[:, 1:-1, 1:-1] * 4 - gray[:, :-2, 1:-1] - gray[:, 2:, 1:-1] - gray[:, 1:-1, :-2] - gray[:, 1:-1, 2:]).mean(axis=(1, 2))
    lum = gray.mean(axis=(1, 2))
    med = float(np.median(diff[1:])) if len(diff) > 2 else 0.0
    cuts = [i for i in range(1, len(diff)) if diff[i] > max(0.12, med * 5)]
    mot = np.clip(diff / max(0.02, float(np.percentile(diff, 90)) if len(diff) > 3 else 0.05), 0, 1.5)
    sharp = lap / max(1e-4, float(lap.max()))
    ok_light = 1 - np.clip(np.abs(lum - 0.5) * 2.2 - 0.6, 0, 1)
    score = 0.45 * np.minimum(mot, 1) + 0.4 * sharp + 0.15 * ok_light
    score = np.where((lum < 0.06) | (lum > 0.96), -1.0, score)
    picks = frames[[0, len(frames) // 2, -1]] if len(frames) >= 3 else frames
    m.update(_stats(frames[::max(1, len(frames) // 12)]), faces=_faces(picks), motion=float(np.mean(diff[1:])) if len(diff) > 1 else 0.0,
             score=score.tolist(), cuts=cuts, measured=True)
    return m


def best_in(m, need, used=()):
    """这段视频里挑一段 need 秒：回 (入点秒, 实际能用几秒, 为什么)。used 是这段素材已经挑走的 (入, 出)，不重叠。"""
    dur = m.get('duration') or 0
    if dur <= need + 0.05:
        return 0.0, dur, '素材不够长，从头用'
    score = m.get('score')
    if not score:
        start = 0.0
        for a, z in sorted(used):
            if start + need > a and start < z:
                start = z
        return (start if start + need <= dur else 0.0), need, '没量画面，按顺序取'
    step = 1 / FPS
    n = len(score)
    cuts = set(m.get('cuts') or ())
    span = max(1, int(round(need * FPS)))
    best, at = None, 0.0
    usable = min(dur, n * step)
    t = 0.0
    while t + need <= usable + 1e-6:
        i = int(round(t * FPS))
        window = score[i:i + span]
        crosses = any(j in cuts for j in range(i + 1, i + span))
        overlap = any(t < z and t + need > a for a, z in used)
        if window and not overlap:
            v = sum(window) / len(window) - (0.6 if crosses else 0) - (5 if min(window) < 0 else 0)
            if best is None or v > best:
                best, at = v, t
        t += step / 2
    if best is None:
        return 0.0, need, '挑不出不重叠的一段，从头用'
    return round(at, 3), need, ('动得足、清楚' if best > 0.5 else '这段素材里相对最好的一段') + ('' if best > -0.3 else '（跨了一个硬切）')


def summary(ms):
    """整批素材的样子：给一键成片挑模板。"""
    if not ms:
        return {}
    k = len(ms)
    avg = lambda key: sum(x.get(key, 0) for x in ms) / k   # noqa: E731
    return dict(count=k, portrait=sum(x['portrait'] for x in ms) > k / 2, images=sum(x['kind'] == 'image' for x in ms),
                lum=avg('lum'), sat=avg('sat'), warm=avg('warm'), green=avg('green'), blue=avg('blue'),
                faces=sum(1 for x in ms if x.get('faces')), motion=avg('motion'), measured=sum(1 for x in ms if x.get('measured')))
