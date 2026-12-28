"""跟踪的共用核心（人脸识别跟踪，文字跟踪、贴纸跟踪、智能运镜、智能横竖屏都用它）。

只读素材、不改时间线：按片段的入点、变速、倒放读一串画面，认脸（YuNet，认不到模型就退回 OpenCV 自带的正脸模型）或跟一块框，
每个时刻给出被跟的东西在「裁剪后的画面」里的中心和大小（0 到 1，左上角是 0,0，和蒙版 mask.x、mask.y 同一套坐标）。
命令在 follow_cmds.py。"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import uuid
from pathlib import Path

from .main import Bad

READ_TIMEOUT = 60
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
RATE = 10              # 每秒时间线量几次
MOST = 900             # 一段最多量这么多次（再长就降低每秒次数）
WIDTH = 640            # 认脸时把画面缩到这么宽
LOST = 0.5             # 跟框时相似度低于它算跟丢

# YuNet 人脸模型（OpenCV Zoo，MIT 许可）：第一次要用时下载到用户文件夹，核对大小和 SHA256。国内的镜像放前面。
YUNET = dict(name='face_detection_yunet_2023mar.onnx', size=232589,
             sha256='8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4',
             urls=('https://hf-mirror.com/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx',
                   'https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx',
                   'https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx'))


def libs():
    try:
        import numpy as np
        import cv2
    except ImportError:
        raise Bad('这台电脑的 Python 没装 numpy 或 OpenCV（cv2），认不了脸、跟不了东西。软件自带的 Python 里本来就有，多半是环境被改过；装好再试。') from None
    return np, cv2


# ---------- 模型 ----------

def model_dir(work):
    """模型放用户文件夹（CREATOR_USER_DIR，软件总会设好）；没有时放这个项目的草稿区，不碰别处。"""
    user = os.environ.get('CREATOR_USER_DIR', '').strip()
    return (Path(user) if user else Path(work) / '.creator' / 'scratch') / '模型'


def fetch_model(work, spec=YUNET, opener=None):
    """(字节, 说明)。已有且对得上就直接用；没有就挨个源下载，核对大小和 SHA256 后存好。都下不来回 (None, 原因)。"""
    folder = model_dir(work)
    path = folder / spec['name']
    try:
        data = path.read_bytes()
        if len(data) == spec['size'] and hashlib.sha256(data).hexdigest() == spec['sha256']:
            return data, ''
    except OSError:
        pass
    opener = opener or (lambda url: urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=20))
    why = []
    for url in spec['urls']:
        host = url.split('/')[2]
        try:
            with opener(url) as r:
                data = r.read(spec['size'] + 1)
        except Exception as error:   # noqa: BLE001  网断、超时、被墙都算这个源下不来
            why.append(f'{host} 连不上（{type(error).__name__}）')
            continue
        if len(data) != spec['size'] or hashlib.sha256(data).hexdigest() != spec['sha256']:
            why.append(f'{host} 下来的文件对不上（{len(data)} 字节）')
            continue
        try:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f'{path.stem}.{uuid.uuid4().hex}.part')   # 两条命令同时第一次下载时各写各的
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError:
            pass   # 存不下也照用这一次
        return data, f'第一次用，人脸模型从 {host} 下载好了（{spec["size"] // 1024} KB，已核对）。'
    return None, '人脸模型没下载成：' + '；'.join(why) + '。'


_FACES = {}


def faces_for(work):
    """同一个进程里按模型文件夹只建一次认脸器（下不来退回正脸模型的结果也一起记住），reframe、camera 逐段量时不每段重下。"""
    key = (str(model_dir(work)), Faces)
    if key not in _FACES:
        _FACES[key] = Faces(work)
    return _FACES[key]


class Faces:
    """认脸：优先 YuNet（侧脸、小脸、戴口罩都认得出），下载不到就用 OpenCV 自带的正脸模型，回话里照实说用的哪个。"""

    def __init__(self, work, fetch=fetch_model):
        np, cv2 = libs()
        self.np, self.cv2, self.det, self.size, self.note = np, cv2, None, None, ''
        data, said = fetch(work) if hasattr(cv2, 'FaceDetectorYN') else (None, '这台电脑的 OpenCV 太旧，没有 YuNet。')
        if data is not None:
            try:
                self.det = cv2.FaceDetectorYN.create('onnx', np.frombuffer(data, np.uint8), np.array([], np.uint8), (320, 320), 0.6, 0.3, 50)
                self.kind = 'YuNet'
                self.note = said
                return
            except (cv2.error, TypeError, AttributeError) as error:
                said = f'人脸模型载不进来（{type(error).__name__}）。'
        xml = os.path.join(getattr(getattr(cv2, 'data', None), 'haarcascades', ''), 'haarcascade_frontalface_default.xml')
        try:
            with open(xml, 'rb') as f:   # 按字节从内存载：装在中文目录里时 OpenCV 按路径打不开
                store = cv2.FileStorage(f.read().decode('utf-8'), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
            casc = cv2.CascadeClassifier()
            if not casc.read(store.getFirstTopLevelNode()) or casc.empty():
                casc = None
        except (OSError, cv2.error, UnicodeDecodeError, SystemError):
            casc = None
        if casc is None:
            raise Bad(said + 'OpenCV 自带的正脸模型也载不进来，认不了脸。可以改用 --box x,y,w,h 框住要跟的东西（占画面的几成）。')
        self.det, self.kind = casc, '正脸模型（OpenCV 自带）'
        self.note = said + '这次退回 OpenCV 自带的正脸模型：只认正脸，侧脸、低头会丢。联网后再跑一次会自动换成 YuNet。'

    def __call__(self, img):
        """BGR 画面 → [(中心 u, 中心 v, 宽, 高, 把握)]，都占画面的几成，按大小从大到小。"""
        h, w = img.shape[:2]
        if self.kind == 'YuNet':
            if self.size != (w, h):
                self.det.setInputSize((w, h))
                self.size = (w, h)
            _, found = self.det.detect(img)
            rows = [] if found is None else [(float(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[14])) for f in found]
        else:
            gray = self.cv2.cvtColor(img, self.cv2.COLOR_BGR2GRAY)
            found = self.det.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(max(16, w // 30), max(16, w // 30)))
            rows = [(float(x), float(y), float(fw), float(fh), 0.8) for x, y, fw, fh in (found if len(found) else [])]
        out = [((x + fw / 2) / w, (y + fh / 2) / h, fw / w, fh / h, s) for x, y, fw, fh, s in rows if fw > 2 and fh > 2]
        return sorted(out, key=lambda b: -b[2] * b[3])


# ---------- 读画面 ----------

def media_path(work, clip):
    from . import ops
    rel = clip.get('media')
    if not rel or clip.get('solid') or clip.get('adjust'):
        raise Bad(f'{clip.get("id")} 不是有素材的画面片段（纯色、调节片段没有画面可跟）。')
    path = ops.project_entry(work, rel)
    if not path.is_file():
        raise Bad(f'{clip.get("id")} 的素材 {rel} 不在项目里了，读不了画面。')
    return rel, path


def is_still(doc, clip):
    from . import ops
    rel = clip.get('media') or ''
    return bool(clip.get('freeze')) or ((ops.known(doc, rel) or {}).get('kind') or ops.media_kind(rel)) == 'image'


def plan_times(clip, rate=RATE, span=None):
    """片段里要量的时刻（从片段开头算的秒）和每秒几次。span=(a, b) 只量片段里这一截。"""
    d = float(clip['duration'])
    a, b = span or (0.0, d)
    a, b = max(0.0, a), min(d, b)
    if b - a < 1e-3:
        return [a], rate
    r = min(rate, MOST / (b - a))
    n = max(2, int(math.floor((b - a) * r + 1e-6)) + 1)
    return [a + (b - a) * k / (n - 1) for k in range(n)], r


def src_at(clip, tc):
    """片段里第 tc 秒对应素材的第几秒（倒放的倒着走）。"""
    speed = float(clip.get('speed', 1) or 1)
    inn = float(clip.get('in', 0) or 0)
    if clip.get('freeze'):
        return inn
    if clip.get('reverse'):
        return inn + (float(clip['duration']) - tc) * speed
    return inn + tc * speed


def crop_box(clip, w, h):
    k = clip.get('crop') if isinstance(clip.get('crop'), dict) else {}
    x0, x1 = int(round(w * float(k.get('l', 0) or 0))), w - int(round(w * float(k.get('r', 0) or 0)))
    y0, y1 = int(round(h * float(k.get('t', 0) or 0))), h - int(round(h * float(k.get('b', 0) or 0)))
    return (x0, y0, x1, y1) if x1 - x0 >= 8 and y1 - y0 >= 8 else (0, 0, w, h)


def frames(work, doc, clip, times, width=WIDTH, run=None, each=None):
    """按 times（片段里的秒）读画面：[(片段秒, 画面)]，已按片段的裁剪切好。each 给了就每读一帧马上算 each(BGR 画面)、只留结果
    （认脸时只留几个框，不把几百张画面都放在内存里）。一条 ffmpeg 管道边读边算，不逐帧开程序。"""
    import tempfile
    np, _ = libs()
    each = each or (lambda img: img)
    _, path = media_path(work, clip)
    exe = shutil.which('ffmpeg')
    if not exe:
        raise Bad('没找到 ffmpeg，读不了画面。')
    run = run or subprocess.run
    first = run([exe, '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', '-i', str(path), '-frames:v', '1', '-vf', f'scale={width}:-2', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'],
                capture_output=True, timeout=60, stdin=subprocess.DEVNULL, creationflags=HIDE)
    raw = first.stdout
    if first.returncode or not raw or len(raw) % (width * 3):
        raise Bad(f'{clip.get("id")} 的素材读不出画面（{Path(path).name}）。')
    h = len(raw) // (width * 3)
    x0, y0, x1, y1 = crop_box(clip, width, h)
    if is_still(doc, clip):
        img = np.frombuffer(raw, np.uint8).reshape(h, width, 3)
        if not ops_kind_image(doc, clip):   # 定格的视频：停在入点那一帧
            got = grab_at(run, exe, path, src_at(clip, 0), width, h)
            if got is None:
                raise Bad('定格位置读不出画面，跟踪没做成。')
            img = got
        got = each(img[y0:y1, x0:x1])
        return [(t, got) for t in times]
    srcs = [src_at(clip, t) for t in times]
    lo, hi = min(srcs), max(srcs)
    step = (hi - lo) / max(1, len(srcs) - 1)
    # 按真实时刻挑帧：select 每隔 step 秒留一帧，showinfo 报出留下那帧在素材里的时刻，再给每个要量的时刻配最近的那帧。
    # （fps 滤镜会差出一帧左右，量快动作时框就偏了。）
    gap = max(step * 0.98, 0.001)
    pick = ("select='isnan(prev_selected_t)+gte(t-prev_selected_t\\," + f'{gap:.6f}' + ")'") if step > 1e-6 else "select='eq(n\\,0)'"
    size = width * h * 3
    got = []
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen([exe, '-v', 'info', '-hide_banner', '-nostdin', '-xerror', '-dts_delta_threshold', '1000000', '-ss', f'{max(0.0, lo):.4f}', '-i', str(path), '-t', f'{hi - lo + 0.05:.4f}',
                                 '-vf', f'{pick},showinfo,scale={width}:{h}', '-fps_mode', 'passthrough', '-an', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'],
                                stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL, creationflags=HIDE)
        # stdout.read 也可能卡住。只限制等下一张的时间，不把识别用时算进去。
        stop = threading.Event()
        deadline = math.inf
        def watchdog():
            while not stop.wait(min(1, READ_TIMEOUT)):
                if time.monotonic() >= deadline:
                    proc.kill()
                    return
        watcher = threading.Thread(target=watchdog, daemon=True)
        watcher.start()
        try:
            while True:
                deadline = time.monotonic() + READ_TIMEOUT
                buf = proc.stdout.read(size)
                deadline = math.inf
                if not buf:
                    break
                if len(buf) != size:
                    raise Bad('画面只读到一半，跟踪没做成。')
                got.append(each(np.frombuffer(buf, np.uint8).reshape(h, width, 3)[y0:y1, x0:x1]))
            if proc.wait(timeout=READ_TIMEOUT):
                raise Bad('素材没读完，跟踪没做成。')
        except (subprocess.TimeoutExpired, OSError):
            raise Bad('读取画面超时或中断，跟踪没做成。') from None
        finally:
            stop.set()
            watcher.join()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
        err.seek(0)
        log = err.read()
    n = len(got)
    if not n:
        raise Bad(f'{clip.get("id")} 的素材读到一半出错了，跟踪没做成。')
    stamps = [max(0.0, lo) + float(m) for m in re.findall(rb'pts_time:\s*(-?[0-9.]+)', log)]
    if len(stamps) < n:
        raise Bad('画面的时间记录不完整，跟踪没做成。')
    rate = re.search(rb'frame_rate:\s*([1-9]\d*)/([1-9]\d*)', log)
    fps = (int(rate[1]) / int(rate[2]) if rate else
           float((doc.get('media', {}).get(clip['media']) or {}).get('fps') or 24))
    frame = 1 / max(1, fps)
    tolerance = max(step, frame) + 0.01
    # 结束时刻不一定有帧。select 跳过的尾段不到 gap，最后一帧占一帧时长，再允许素材少一帧。
    tail = gap + 2 * frame + .001
    out, j = [], 0
    for t, s in sorted(zip(times, srcs), key=lambda p: p[1]):
        while j + 1 < n and abs(stamps[j + 1] - s) <= abs(stamps[j] - s):
            j += 1
        limit = max(tolerance, tail) if s > stamps[n - 1] else tolerance
        if abs(stamps[j] - s) > limit:
            raise Bad(f'第 {t:.2f} 秒附近没有读到画面，跟踪没做成。')
        out.append((t, got[j]))
    out.sort(key=lambda p: p[0])
    return out


def ops_kind_image(doc, clip):
    from . import ops
    rel = clip.get('media') or ''
    return ((ops.known(doc, rel) or {}).get('kind') or ops.media_kind(rel)) == 'image'


def grab_at(run, exe, path, at, width, h):
    np, _ = libs()
    done = run([exe, '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', '-ss', f'{max(0.0, at):.4f}', '-i', str(path), '-frames:v', '1', '-vf', f'scale={width}:{h}',
                '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-'], capture_output=True, timeout=60, stdin=subprocess.DEVNULL, creationflags=HIDE)
    if done.returncode or len(done.stdout) != width * h * 3:
        return None
    return np.frombuffer(done.stdout, np.uint8).reshape(h, width, 3)


# ---------- 跟踪 ----------

def link_faces(seen, gate=0.22, idle_most=20):
    """每个时刻认到的脸 → 几条轨迹（同一个人的连起来）：按离上一次位置最近、大小差不多来接。
    seen：[[(u, v, w, h, s), ...], ...]。回 [轨迹]，轨迹是和 seen 一样长的列表，每项 (u, v, w, h) 或 None。按出现次数从多到少。"""
    tracks = []   # 每条：dict(points=[...], last=(u, v, w, h), idle=几次没接上)
    for k, boxes in enumerate(seen):
        free = list(boxes)
        for tr in sorted(tracks, key=lambda tr: tr['idle']):
            if not free:
                break
            if tr['idle'] > idle_most:   # 离开太久（约两秒）：再出现的当成另一条，免得把画面另一边新来的人接进来
                continue
            u, v, w, h = tr['last']
            reach = min(gate + 0.5 * w + 0.05 * tr['idle'], 0.45)
            best = min(free, key=lambda b: math.hypot(b[0] - u, b[1] - v))
            if math.hypot(best[0] - u, best[1] - v) <= reach and 0.5 < best[2] / max(w, 1e-6) < 2:
                tr['points'][k] = best[:4]
                tr['last'], tr['idle'] = best[:4], 0
                free.remove(best)
        for tr in tracks:
            if tr['points'][k] is None:
                tr['idle'] += 1
        for b in free:
            tr = dict(points=[None] * len(seen), last=b[:4], idle=0)
            tr['points'][k] = b[:4]
            tracks.append(tr)
    out = [tr['points'] for tr in tracks]
    return sorted(out, key=lambda p: -sum(1 for x in p if x) * (1 + sum(x[2] for x in p if x) / max(1, sum(1 for x in p if x))))


def pick_track(tracks, how):
    if not tracks:
        return None
    if how in ('', 'main', 'biggest'):
        return tracks[0]
    if how.isdigit():
        n = int(how)
        if not 1 <= n <= len(tracks):
            raise Bad(f'--face 写 1 到 {len(tracks)}（这段一共认到 {len(tracks)} 个人），或者写 left、right、center、all。')
        return tracks[n - 1]
    seen = [t for t in tracks if sum(1 for x in t if x) >= max(2, 0.3 * max(sum(1 for x in tr if x) for tr in tracks))]
    seen = seen or [t for t in tracks if any(t)]   # 每个人都只认到一两次时，就在全部里挑
    mean_u = lambda t: sum(x[0] for x in t if x) / max(1, sum(1 for x in t if x))   # noqa: E731
    if how == 'left':
        return min(seen, key=mean_u)
    if how == 'right':
        return max(seen, key=mean_u)
    if how == 'center':
        return min(seen, key=lambda t: abs(mean_u(t) - 0.5))
    raise Bad(f'--face 写 1、2…（第几个人，按出现多少排）、left、right、center 或 all，你写的是 {how!r}。')


def fill_gaps(points):
    """没认到的时刻：前后都有就按直线补，只有一边就照那一边。回 (补好的, 补了几处)。"""
    known = [k for k, p in enumerate(points) if p is not None]
    if not known:
        return None, len(points)
    out = list(points)
    for k in range(len(points)):
        if out[k] is not None:
            continue
        a = max((j for j in known if j < k), default=None)
        b = min((j for j in known if j > k), default=None)
        if a is None or b is None:
            out[k] = points[a if b is None else b]
        else:
            f = (k - a) / (b - a)
            out[k] = tuple(points[a][i] + (points[b][i] - points[a][i]) * f for i in range(4))
    return out, len(points) - len(known)


def smooth(points, window):
    """居中滑动平均，window 是几个点（单数），两头缩窗口。"""
    if window <= 1 or len(points) < 3:
        return list(points)
    half = window // 2
    out = []
    for k in range(len(points)):
        r = min(half, k, len(points) - 1 - k)   # 两头窗口对称地缩：匀速走的东西在头尾也不被拉偏
        a, b = k - r, k + r + 1
        part = points[a:b]
        out.append(tuple(sum(p[i] for p in part) / len(part) for i in range(4)))
    return out


def to_gray(img):
    _, cv2 = libs()
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


class GrayFrames:
    """按解码顺序暂存灰度图，跟踪时按时间戳索引从任意一帧往两边取。"""

    def __init__(self, stream):
        self.stream = stream
        self.rows = []

    def add(self, gray):
        pos = self.stream.tell()
        self.stream.write(gray.tobytes())
        return pos, gray.shape, gray.nbytes

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        np, _ = libs()
        pos, shape, n = self.rows[index]
        self.stream.seek(pos)
        return np.frombuffer(self.stream.read(n), np.uint8).reshape(shape)


def follow_box(grays, box, at_index):
    """跟一块框（物体、不是脸）：grays 是每个时刻的灰度画面，box=(u, v, w, h) 是第 at_index 个画面上要跟的那块的中心和大小（占几成）。
    用 OpenCV 的模板匹配逐帧找，模板按把握高的帧慢慢更新。回 ([(u, v, w, h) 或 None], [把握])。"""
    np, cv2 = libs()
    H, W = grays[0].shape
    bw, bh = max(8, int(round(box[2] * W))), max(8, int(round(box[3] * H)))
    cx, cy = box[0] * W, box[1] * H
    x0, y0 = int(round(cx - bw / 2)), int(round(cy - bh / 2))
    x0, y0 = min(max(0, x0), W - bw), min(max(0, y0), H - bh)
    tpl = grays[at_index][y0:y0 + bh, x0:x0 + bw].astype(np.float32)
    if float(tpl.std()) < 2:
        raise Bad('框住的那一块几乎是纯色，没有花纹可跟。把框画在要跟的东西上（有边、有字、有图案的地方）。')
    out, scores = [None] * len(grays), [0.0] * len(grays)
    out[at_index], scores[at_index] = (box[0], box[1], bw / W, bh / H), 1.0

    def run(order):
        ref, (px, py) = tpl.copy(), (x0, y0)
        for k in order:
            g = grays[k].astype(np.float32)
            reach = int(max(bw, bh) * 0.9) + 8
            sx0, sy0 = max(0, px - reach), max(0, py - reach)
            sx1, sy1 = min(W, px + bw + reach), min(H, py + bh + reach)
            area = g[sy0:sy1, sx0:sx1]
            if area.shape[0] < bh or area.shape[1] < bw:
                continue
            res = cv2.matchTemplate(area, ref, cv2.TM_CCOEFF_NORMED)
            _, score, _, loc = cv2.minMaxLoc(res)
            scores[k] = round(float(score), 3)
            if score < LOST:
                continue
            px, py = sx0 + loc[0], sy0 + loc[1]
            out[k] = ((px + bw / 2) / W, (py + bh / 2) / H, bw / W, bh / H)
            if score > 0.8:
                ref = 0.9 * ref + 0.1 * g[py:py + bh, px:px + bw]

    run(range(at_index + 1, len(grays)))
    run(range(at_index - 1, -1, -1))
    return out, scores


def busy_center(img):
    """没有脸时的退路：画面里东西最多（边缘最密）的那一块的中心。回 (u, v)。"""
    np, cv2 = libs()
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    e = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1))
    e = cv2.GaussianBlur(e, (0, 0), max(2.0, g.shape[1] / 40))
    total = float(e.sum())
    if total <= 1e-6:
        return 0.5, 0.5
    ys, xs = np.mgrid[0:g.shape[0], 0:g.shape[1]]
    w = e ** 2
    return float((w * xs).sum() / w.sum() + 0.5) / g.shape[1], float((w * ys).sum() / w.sum() + 0.5) / g.shape[0]


class Track:
    """一段画面里被跟的东西：times（片段里的秒），boxes（每个时刻 (u, v, w, h)，已补洞、已平滑），raw（平滑前，没认到是 None）。"""

    def __init__(self, clip, times, raw, boxes, how, note='', others=(), size=(1, 1)):
        self.clip, self.times, self.raw, self.boxes, self.how, self.note, self.others = clip, times, raw, boxes, how, note, list(others)
        self.size = size   # 素材画面（裁剪后）多大，像素：算「平滑后离实测多远」用

    def drift(self):
        """平滑后的中心和每个时刻量到的中心最多差多少（素材像素）；没量到的时刻不算。"""
        w, h = self.size
        d = [math.hypot((b[0] - r[0]) * w, (b[1] - r[1]) * h) for r, b in zip(self.raw, self.boxes) if r is not None]
        return max(d) if d else 0.0

    @property
    def found(self):
        return sum(1 for b in self.raw if b is not None)

    def lost_spans(self):
        """没认到的连续几段（片段里的秒）。"""
        spans, a = [], None
        for t, b in zip(self.times, self.raw):
            if b is None and a is None:
                a = t
            elif b is not None and a is not None:
                spans.append((a, t))
                a = None
        if a is not None:
            spans.append((a, self.times[-1]))
        return spans

    def at(self, tc):
        """片段里第 tc 秒的 (u, v, w, h)：按相邻两次量的结果直线插。"""
        ts = self.times
        if tc <= ts[0]:
            return self.boxes[0]
        if tc >= ts[-1]:
            return self.boxes[-1]
        lo, hi = 0, len(ts) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            lo, hi = (mid, hi) if ts[mid] <= tc else (lo, mid)
        f = (tc - ts[lo]) / max(1e-9, ts[hi] - ts[lo])
        return tuple(self.boxes[lo][i] + (self.boxes[hi][i] - self.boxes[lo][i]) * f for i in range(4))


def src_size(doc, clip, seen):
    """裁剪后的素材画面有多大（素材像素）。量的时候画面缩到 640 宽，「离实测多远」要换回素材像素说；素材大小不知道就照量的那张。"""
    from . import reply_measure as rm
    size = rm.media_size(doc, clip)
    if not size or clip.get('solid'):
        return seen or (1, 1)
    k = clip.get('crop') if isinstance(clip.get('crop'), dict) else {}
    return size[0] * (1 - rm.num(k.get('l')) - rm.num(k.get('r'))), size[1] * (1 - rm.num(k.get('t')) - rm.num(k.get('b')))


def measure(work, doc, clip, *, box=None, box_at=0.0, face='', span=None, rate=RATE, window_s=0.5, fallback=False, detector=None, reader=frames):
    """量一段：box 给了就跟框，不然认脸。fallback=True 时没脸就跟画面重心（横竖屏用）。回 Track。
    读画面时每一帧当场算（认脸、转灰度、量重心），只留结果，不把整段画面放在内存里。"""
    times, r = plan_times(clip, rate, span)
    window = max(1, int(round(window_s * r)) | 1)
    size = [None]

    def sized(img):
        size[0] = size[0] or (img.shape[1], img.shape[0])
        return img
    if box is not None:
        import tempfile
        try:
            with tempfile.SpooledTemporaryFile(max_size=2 << 20) as stream:
                gray = GrayFrames(stream)
                got = reader(work, doc, clip, times, each=lambda img: gray.add(to_gray(sized(img))))
                if not got:
                    raise Bad(f'{clip["id"]} 读不出画面，跟不了。')
                times = [t for t, _ in got]
                gray.rows = [g for _, g in got]
                at_index = min(range(len(times)), key=lambda k: abs(times[k] - box_at))
                raw, scores = follow_box(gray, box, at_index)
        except OSError:
            raise Bad('跟踪时临时画面读写失败，请检查磁盘空间。') from None
        filled, _ = fill_gaps(raw)
        if filled is None:
            raise Bad('框住的东西一帧都没跟上。')
        return Track(clip, times, raw, smooth(filled, window), 'box', f'跟的是你框的那块（模板匹配，相似度低于 {LOST} 算跟丢）。', size=src_size(doc, clip, size[0]))
    det = detector or faces_for(work)
    got = reader(work, doc, clip, times, each=lambda img: (det(sized(img)), busy_center(img) if fallback else None))
    if not got:
        raise Bad(f'{clip["id"]} 读不出画面，跟不了。')
    times = [t for t, _ in got]
    seen = [g[0] for _, g in got]
    tracks = link_faces(seen)
    chosen = pick_track(tracks, face) if face != 'all' else (tracks[0] if tracks else None)
    if chosen is None or sum(1 for x in chosen if x) < max(1, 0.1 * len(times)):
        if not fallback:
            raise Bad(f'{clip["id"]} 里没认到脸（量了 {len(times)} 个时刻，用的{det.kind}）。' + (det.note or '')
                      + '要跟的不是人脸就用 --box x,y,w,h 框住它（中心和宽高占画面的几成，在 --at 那一秒的画面上框）。')
        filled = [(g[1][0], g[1][1], 0.0, 0.0) for _, g in got]
        return Track(clip, times, [None] * len(times), smooth(filled, max(window, int(round(1.5 * r)) | 1)), 'busy',
                     det.note + '这段没认到脸，跟的是画面里东西最多的那一块（边缘最密处）。', size=src_size(doc, clip, size[0]))
    filled, _ = fill_gaps(chosen)
    others = []
    if face == 'all':
        for tr in tracks:
            if sum(1 for x in tr if x) >= max(2, 0.05 * len(times)):   # 路人走过、只露一会儿的也算一个人
                f2, _ = fill_gaps(tr)
                others.append((tr, smooth(f2, window)))
    return Track(clip, times, chosen, smooth(filled, window), 'face', det.note, others, size=src_size(doc, clip, size[0]))


# ---------- 抽稀关键帧 ----------

def thin(ts, vs, tol):
    """把密的一串点抽成关键帧（Ramer–Douglas–Peucker）：抽完按直线插回去，离原来每个点都不超过 tol。回下标列表。"""
    n = len(ts)
    if n <= 2:
        return list(range(n))
    keep = {0, n - 1}
    stack = [(0, n - 1)]
    while stack:
        a, b = stack.pop()
        worst, at = -1.0, None
        for k in range(a + 1, b):
            f = (ts[k] - ts[a]) / max(1e-9, ts[b] - ts[a])
            d = abs(vs[k] - (vs[a] + (vs[b] - vs[a]) * f))
            if d > worst:
                worst, at = d, k
        if at is not None and worst > tol:
            keep.add(at)
            stack += [(a, at), (at, b)]
    return sorted(keep)


def keys_for(ts, vs, tol, digits=5):
    """[[秒, 值], …] 抽稀后的关键帧和插回去最大差多少。"""
    idx = thin(ts, vs, tol)
    keys = [[round(ts[i], 4), round(vs[i], digits)] for i in idx]
    worst = 0.0
    for t, v in zip(ts, vs):
        j = max(0, min(len(keys) - 2, next((i for i in range(len(keys) - 1) if keys[i + 1][0] >= t), len(keys) - 2)))
        if len(keys) == 1:
            got = keys[0][1]
        else:
            (t0, v0), (t1, v1) = keys[j], keys[j + 1]
            got = v0 + (v1 - v0) * min(1, max(0, (t - t0) / max(1e-9, t1 - t0)))
        worst = max(worst, abs(got - v))
    return keys, worst


# ---------- 存下来给人核对 ----------

def save(work, name, clip, track, extra=None):
    """每个时刻的框存成 json，放项目草稿区 .creator/scratch/跟踪/；回相对路径。"""
    folder = Path(work) / '.creator' / 'scratch' / '跟踪'
    folder.mkdir(parents=True, exist_ok=True)
    rel = f'.creator/scratch/跟踪/{name}_{clip["id"]}_{track.how}.json'
    rows = [dict(t_clip=round(t, 3), t_timeline=round(float(clip['start']) + t, 3), found=r is not None,
                 u=round(b[0], 4), v=round(b[1], 4), w=round(b[2], 4), h=round(b[3], 4),
                 **(dict(raw_u=round(r[0], 4), raw_v=round(r[1], 4), raw_w=round(r[2], 4), raw_h=round(r[3], 4)) if r is not None else {}))
            for t, r, b in zip(track.times, track.raw, track.boxes)]
    data = dict(episode=name, clip=clip['id'], media=clip.get('media'), how=track.how, note=track.note,
                coords='u、v 是中心，w、h 是宽高，都占裁剪后画面的几成，左上角 0,0；u、v、w、h 是平滑、补洞以后的（关键帧照它写），raw_ 开头的是这一刻实测的（没认到就没有）', rows=rows, **(extra or {}))
    (Path(work) / rel).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    return rel
