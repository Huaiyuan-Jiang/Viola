"""Small, resumable sampling windows. No remote inference. Similarity is not identity."""

import hashlib
import math
import os
import tempfile
import urllib.request
import subprocess
import time
from pathlib import Path

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = np = None

try:
    from PIL import Image
except ImportError:
    Image = None

from .story_input import picture

WEIGHTS = {
    'face_detection_yunet_2023mar.onnx': '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4',
    'face_recognition_sface_2021dec.onnx': '0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79',
}
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def provision(host, work):
    """Opt-in, fixed sources, no media or filenames in requests. Verify bytes before loading or caching."""
    require_libs()
    folder = host.store(work)
    for file, checksum in WEIGHTS.items():
        dest = host.inside(work, host.rel(work, folder / file), '模型缓存')
        if dest.exists():
            if (
                dest.is_file()
                and dest.stat().st_size <= 40_000_000
                and hashlib.sha256(dest.read_bytes()).hexdigest() == checksum
            ):
                continue
            raise ValueError(f'缓存中 {file} 不符合校验值，请先移走该文件。')
        family = file.rsplit('_', 1)[0]
        base = 'https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/'
        try:
            with urllib.request.urlopen(base + family + '/' + file, timeout=20) as r:
                data = r.read(40_000_001)
        except OSError:
            raise ValueError(f'{file} 下载失败。可用 --faces 指定项目内模型目录，或先查台词。') from None
        if len(data) > 40_000_000 or hashlib.sha256(data).hexdigest() != checksum:
            raise ValueError(f'{file} 下载校验失败，没有载入。')
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            tmp.write(data)
        try:
            os.replace(tmp.name, dest)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    return folder


def require_libs():
    if np is None or cv2 is None:
        raise ValueError('画面取样需要 OpenCV 和 numpy。仍可只查字幕和文稿。')


def normalized(row):
    norm = float(np.linalg.norm(row))
    if not math.isfinite(norm) or norm < 1e-6:
        raise ValueError('这个人脸样本没有有效特征。')
    return row / norm


class Portraits:
    def __init__(self, directory):
        require_libs()
        weights = []
        for file, checksum in WEIGHTS.items():
            p = Path(directory) / file
            if not p.is_file() or p.stat().st_size > 40_000_000:
                raise ValueError(f'缺本地模型 {file}。把官方文件放进模型目录，或不加 --faces。')
            data = p.read_bytes()
            if hashlib.sha256(data).hexdigest() != checksum:
                raise ValueError(f'{file} 与已核对的模型不符，未打开。')
            weights.append(np.frombuffer(data, dtype=np.uint8))
        try:
            self.detect = cv2.FaceDetectorYN.create(
                'onnx', weights[0], np.empty(0, np.uint8), (320, 320), 0.78
            )
            self.recognize = cv2.FaceRecognizerSF.create('onnx', weights[1], np.empty(0, np.uint8))
        except (AttributeError, TypeError, cv2.error):
            raise ValueError('当前 OpenCV 不能载入这两个模型，可先查台词。') from None

    def vectors(self, image):
        h, w = image.shape[:2]
        if min(w, h) < 32:
            return []
        self.detect.setInputSize((w, h))
        boxes = self.detect.detect(image)[1]
        result = []
        if boxes is not None:
            for b in sorted(boxes, key=lambda x: -x[2] * x[3])[:10]:
                if min(b[2:4]) < 28:
                    continue
                crop = self.recognize.alignCrop(image, b)
                feature = self.recognize.feature(crop).ravel()
                result.append((float((b[0] + b[2] / 2) / w), float(b[2] / w), normalized(feature)))
        return result

    def card(self, path, member):
        try:
            samples = self.vectors(picture_frame(picture(path, member)))
        except (ImportError, OSError, KeyError, ValueError, cv2.error):
            return [], '读图失败'
        if len(samples) != 1:
            return [], f'检测到 {len(samples)} 张脸，需指定单人参考'
        return [samples[0][2]], ''


def rank(matrix, names, vector, threshold=0.45, margin=0.055):
    if not names:
        return None, 0.0
    scores = matrix @ vector
    best = int(np.argmax(scores))
    score = float(scores[best])
    rival = max((float(v) for i, v in enumerate(scores) if names[i] != names[best]), default=-1.0)
    return (names[best] if score >= threshold and score - rival >= margin else None), round(score, 4)


def decode(ff, path, info, start, length, rate, limit, faces=False, *, allow_empty_tail=False):
    require_libs()
    scale = min((640 if faces else 320) / max(info['w'], info['h']), 1.0)
    w, h = [max(2, int(info[k] * scale) // 2 * 2) for k in ('w', 'h')]
    count = math.ceil(length * rate)
    args = [
        ff,
        '-nostdin',
        '-v',
        'error',
        '-threads',
        '2',
        '-protocol_whitelist',
        'file',
        '-format_whitelist',
        'mov,matroska,avi,mpegts,mpeg,asf,flv,webm',
        '-dts_delta_threshold',
        '1000000',
        '-ss',
        f'{start:.6f}',
        '-i',
        str(path),
        '-an',
        '-sn',
        '-vf',
        f'fps={rate}:round=up,scale={w}:{h}:flags=fast_bilinear',
        '-frames:v',
        str(count),
        '-pix_fmt',
        'bgr24',
        '-f',
        'rawvideo',
        '-',
    ]
    r = subprocess.run(args, capture_output=True, creationflags=HIDE, timeout=limit)
    if r.returncode or (not r.stdout and not allow_empty_tail) or len(r.stdout) % (w * h * 3):
        raise ValueError(f'第 {start:g} 秒取样失败，请用 look probe 检查片源。')
    return np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, h, w, 3)


def sample(ff, path, info, start, length, rate, until, detector, stopping):
    before = time.monotonic()
    images = decode(ff, path, info, start, length, rate, max(0.05, until - before), bool(detector))
    prev = None
    rows = []
    people = []
    last = -10
    for i, img in enumerate(images):
        if time.monotonic() >= until or stopping():
            raise TimeoutError()
        t = round(start + i / rate, 4)
        tiny = cv2.resize(img, (64, 36), interpolation=cv2.INTER_AREA)
        delta = float(cv2.absdiff(prev, tiny).mean()) if prev is not None else 0.0
        prev = tiny
        gray = cv2.cvtColor(tiny, cv2.COLOR_BGR2GRAY)
        detail = float(cv2.Laplacian(gray, cv2.CV_32F).var())
        rows.append((t, round(delta, 1), round(float(gray.mean()), 1), round(detail, 1), signature(img)))
        if detector and (t - last >= 1 or delta >= 26):
            last = t
            try:
                found = detector.vectors(img)
            except cv2.error:
                raise ValueError('这台设备的人脸取样失败。可不加 --faces 只取画面。') from None
            for x, width, vector in found:
                people.append((t, x, width, vector.astype('<f4').tobytes()))
    if time.monotonic() > until or stopping():
        raise TimeoutError()
    return rows, people, time.monotonic() - before


def signature(frame):
    """A tiny color thumbnail for finding visual references. No extra model."""
    return cv2.resize(frame, (20, 12), interpolation=cv2.INTER_AREA).tobytes()


def picture_frame(data):
    require_libs()
    if Image is None:
        raise ValueError('请安装 Pillow 以读取参考图。')
    import io

    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.width * img.height > 24_000_000:
                raise ValueError('参考图太大，请缩小后再试。')
            img.thumbnail((1024, 1024))
            return cv2.cvtColor(np.array(img.convert('RGB')), cv2.COLOR_RGB2BGR)
    except (Image.DecompressionBombError, cv2.error):
        raise ValueError('参考图过大或无法读取。') from None


def references(query, samples, count):
    """Nearby frames often repeat. Retain the closest match in each two-second neighborhood."""
    require_libs()
    ref = np.frombuffer(signature(query), np.uint8).astype('float32')
    ref -= ref.mean()
    norm = max(float(np.linalg.norm(ref)), 1.0)
    scores = []
    for t, blob in samples:
        if not isinstance(blob, bytes) or len(blob) != len(ref):
            continue
        row = np.frombuffer(blob, np.uint8).astype('float32')
        row -= row.mean()
        scores.append((float(row @ ref) / (norm * max(float(np.linalg.norm(row)), 1.0)), t))
    out = []
    for score, t in sorted(scores, reverse=True):
        if all(abs(t - s) > 2 for s, _ in out):
            out.append((t, round(score, 4)))
        if len(out) >= count:
            break
    return out
