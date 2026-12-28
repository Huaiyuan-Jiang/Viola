"""滤镜、一键调色、色彩匹配、人脸补光共用的几样：从片段取一帧（按片段的入点、速度、裁剪）、认脸、量画面里是什么（亮暗、颜色多少、绿和蓝占几成、暖色占几成）、
按片段现在的调色参数把一批像素调一遍。只读素材，不改时间线。"""
from pathlib import Path
import shutil
import subprocess

from . import grade
from .main import Bad

np = grade.np


def need_numpy():
    if np is None:
        raise Bad('这台电脑的 Python 没装 numpy，量不了画面，滤镜和自动调色用不了。装好 numpy 再试（软件自带的 Python 里本来就有，多半是环境被改过）。')


def src_time(clip, t, fps=30):
    """时间线第 t 秒对应素材的第几秒。"""
    from .follow_core import src_at
    at = src_at(clip, max(0, t - clip['start']))
    if clip.get('reverse') and not clip.get('freeze'):
        start = clip.get('in', 0)
        end = start + clip['duration'] * clip.get('speed', 1)
        return max(start, min(at, end - 1 / max(1, fps)))
    return at


def grab(path, at, image=False, crop=None, width=256):
    """素材第 at 秒的一帧，缩到 width 宽，0 到 1 的 H×W×3；读不到回 None。"""
    exe = shutil.which('ffmpeg')
    if not exe:
        return None
    try:
        done = subprocess.run([exe, '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', *([] if image else ['-ss', f'{max(0.0, at):.3f}']), '-i', str(path), '-frames:v', '1',
                               '-vf', f'scale={width}:-2', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                              capture_output=True, timeout=30, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return None
    raw = done.stdout
    if done.returncode or not raw or len(raw) % (width * 3):
        return None
    h = len(raw) // (width * 3)
    img = np.frombuffer(raw, np.uint8).reshape(h, width, 3).astype(np.float64) / 255
    if crop:
        y0, y1 = int(round(h * crop.get('t', 0))), h - int(round(h * crop.get('b', 0)))
        x0, x1 = int(round(width * crop.get('l', 0))), width - int(round(width * crop.get('r', 0)))
        if y1 - y0 >= 2 and x1 - x0 >= 2:
            img = img[y0:y1, x0:x1]
    return img


def picture(doc, clip):
    """(素材相对路径, 是不是图片)；不是有素材的画面片段回 None。"""
    from . import ops
    rel = clip.get('media')
    if not rel or clip.get('adjust'):
        return None
    kind = (ops.known(doc, rel) or {}).get('kind') or ops.media_kind(rel)
    if kind not in ('video', 'image'):
        return None
    return rel, kind == 'image'


def frames(work, doc, clip, times=None, width=256):
    """这一段在时间线 times（默认中间一刻）那几刻的原始画面（还没调色）：[(时间线秒, H×W×3), …]，读不到的跳过。"""
    got = picture(doc, clip)
    if not got:
        return []
    rel, image = got
    if times is None:
        times = [clip['start'] + clip['duration'] / 2]
    out = []
    fps = float(((doc.get('media') or {}).get(rel) or {}).get('fps') or 30)
    for t in times:
        img = grab(Path(work) / rel, src_time(clip, t, fps), image, clip.get('crop'), width)
        if img is not None:
            out.append((t, img))
        if image:
            break
    return out


def spread_times(clip, n):
    """片段里均匀取 n 刻（避开头尾 8%）。"""
    s, d = clip['start'], clip['duration']
    if n <= 1:
        return [s + d / 2]
    return [s + d * (0.08 + 0.84 * i / (n - 1)) for i in range(n)]


_DET = []


def faces(img):
    """人脸框（占画面的几成：左、上、右、下），按大小从大到小；没装 OpenCV 回 None。"""
    try:
        import cv2
    except ImportError:
        return None
    if not _DET:
        from .ops import face_model   # 按字节载：软件装在「程序文件-…」下，OpenCV 按中文路径打不开模型文件
        det = face_model(cv2)
        if det is None:
            return None
        _DET.append(det)
    gray = cv2.cvtColor((np.clip(img, 0, 1) * 255).astype(np.uint8), cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    found = _DET[0].detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(max(16, w // 24), max(16, w // 24)))
    boxes = [(x / w, y / h, (x + fw) / w, (y + fh) / h) for x, y, fw, fh in (found if len(found) else [])]
    return sorted(boxes, key=lambda b: -(b[2] - b[0]) * (b[3] - b[1]))


def graded(work, clip, rgb, t, over=None, w=None, h=None):
    """N×3 像素按这一段在时间线第 t 秒的调色参数调一遍（over 里的键盖过片段上的；有暗角且给了宽高时也算上）。"""
    p = grade.params_at(clip, t)
    if over:
        p.update(over)
    out = grade.apply(p, rgb, grade.read_cube(work, p['lut']) if p.get('lut') else None)
    if p.get('vignette') and w and h:
        out = grade.vignette(out, w, h, p['vignette'])
    return out


def scene(img, boxes=None):
    """一帧画面里有什么：亮度、饱和度、绿和蓝占几成、暖色占几成、人脸占几成。都是 0 到 1。"""
    px = img.reshape(-1, 3)
    h, s, l = grade._rgb2hsl(px)
    mx, mn = px.max(1), px.min(1)
    sat = np.where(mx > 1e-6, (mx - mn) / np.where(mx > 1e-6, mx, 1), 0)
    L = px @ np.array([0.2126, 0.7152, 0.0722])
    colored = (sat > 0.2) & (L > 0.08)
    green = float((colored & (h >= 70) & (h < 170)).mean())
    blue = float((colored & (h >= 175) & (h < 255)).mean())
    warm = float(((sat > 0.3) & (L > 0.15) & ((h < 55) | (h >= 340))).mean())
    face = 0.0
    if boxes:
        x0, y0, x1, y1 = boxes[0]
        face = (x1 - x0) * (y1 - y0)
    return dict(light=float(L.mean()), sat=float(sat.mean()), green=green, blue=blue, warm=warm, face=face, faces=len(boxes or []),
                p5=float(np.percentile(L, 5)), p95=float(np.percentile(L, 95)))


def words(sc):
    """scene() 的结果说成一句人话。"""
    bits = []
    if sc['faces']:
        bits.append(f'有 {sc["faces"]} 张人脸（最大的占画面 {sc["face"] * 100:.0f}%）')
    bits.append(f'亮度 {sc["light"] * 100:.0f}' + ('（偏暗）' if sc['light'] < 0.25 else '（偏亮）' if sc['light'] > 0.6 else ''))
    bits.append(f'饱和度 {sc["sat"] * 100:.0f}' + ('（颜色淡）' if sc['sat'] < 0.18 else '（颜色浓）' if sc['sat'] > 0.42 else ''))
    for key, name in (('green', '绿色'), ('blue', '蓝色'), ('warm', '红橙暖色')):
        if sc[key] >= 0.12:
            bits.append(f'{name}占 {sc[key] * 100:.0f}%')
    return '，'.join(bits)
