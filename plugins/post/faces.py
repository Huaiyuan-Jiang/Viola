"""给人打码时认脸、跟脸：post 打码 --face 用。

每一帧认脸（YuNet，OpenCV Zoo 的人脸模型，MIT 许可，232 KB，第一次用时下载到用户文件夹并核对；下载不到就用 OpenCV 自带的正脸模型，回话照实说），
挑出要打的那个人（--box 框住他、或者 --at 那一刻最大的那张脸），之后每帧接着认离上一帧最近、大小差不多的那张脸。
认不出的帧（侧过去、被挡一下）：前后都认到了就按前后插出位置；开头结尾认不出的，码按最近认到的位置往外扩着停一秒。
开头结尾认不出脸（人背过身、走远，脸认不出但人还在），从最后认到脸那帧起按脸那块的样子在画面里接着找（follow_heads），找得到就接着打，找不到、出了画面、跟满 8 秒才停一秒再撤。
码盖整颗头：比脸宽、往上盖到头顶，侧脸时往后脑那边多盖（按鼻尖偏向哪边算），块的大小跟着脸大小走。
"""
import hashlib
import os
import urllib.request
from pathlib import Path

YUNET = dict(name='face_detection_yunet_2023mar.onnx', size=232589,
             sha256='8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4',
             urls=('https://hf-mirror.com/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx',
                   'https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx',
                   'https://huggingface.co/opencv/face_detection_yunet/resolve/main/face_detection_yunet_2023mar.onnx'))
SIDE = 960          # 认脸时画面缩到这么宽（大画面认得一样准，快很多）
GROW = (1.9, 2.0)   # 码框比认到的脸宽多少倍、高多少倍（盖整颗头：头发、耳朵、后脑）
TURN = 2.5          # 侧脸时往后脑那边多盖多少（乘鼻尖偏离两眼中间的比例和脸高；侧脸时脸框变窄，后脑的长短跟脸高走）。实测侧脸约 0.22，多盖半个脸高
HOLD = 1.0          # 开头结尾认不出脸时，码按最近的位置停多少秒（往外扩着）
FOLLOW = 8.0        # 认不出脸以后按头的样子最多接着跟多少秒
FOLLOW_MIN = 0.55   # 头那块对得上多少才算还找得到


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
    opener = opener or (lambda url: urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Viola'}), timeout=20))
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
            tmp = path.with_suffix(f'.{os.getpid()}.part')
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError:
            pass   # 存不下也照用这一次
        return data, f'第一次用，人脸模型从 {host} 下载好了（{spec["size"] // 1024} KB，已核对）。'
    return None, '人脸模型没下载成：' + '；'.join(why) + '。'


def read_face_model(cv2, xml):
    """载 OpenCV 的级联模型文件，载不进来回 None。软件装在带中文的目录里时 OpenCV 按路径打不开模型文件
    （载出来是空的，一用就抛 cv2.error），所以先按字节读出来从内存里载，老版本不认内存再按路径载（和 cut 插件 ops.py 里载人脸模型的做法一样）。"""
    try:
        with open(xml, 'rb') as f:
            store = cv2.FileStorage(f.read().decode('utf-8'), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
        model = cv2.CascadeClassifier()
        if model.read(store.getFirstTopLevelNode()) and not model.empty():
            return model
    except (cv2.error, AttributeError, OSError, UnicodeDecodeError, SystemError):   # 坏模型文件抛的是 SystemError
        pass
    try:
        model = cv2.CascadeClassifier(xml)
    except (cv2.error, SystemError):
        return None
    return None if model.empty() else model


def libs():
    """认脸、跟头、查露脸要的两个库（plugin.json 的 needs 里写了 python:cv2、python:numpy，发布包自带的 Python 里有）。
    缺了就说缺的是哪一个，调用的地方（easy.py）接住 ImportError 照实告诉用户。"""
    try:
        import cv2
        import numpy as np
    except ImportError as error:
        name = {'cv2': 'opencv（cv2）', 'numpy': 'numpy'}.get(getattr(error, 'name', None) or '', getattr(error, 'name', None) or 'opencv 或 numpy')
        raise ImportError(f'这台电脑的 Python 里没有 {name}，认脸打码要用它。', name=getattr(error, 'name', None)) from error
    return cv2, np


class Detector:
    """认脸：优先 YuNet（侧脸、小脸都认得出），下载不到就用 OpenCV 自带的正脸模型。faces(rgb) 回 [[x, y, w, h, 分数], ...]，原画面坐标。"""

    def __init__(self, work, fetch=fetch_model):
        cv2, np = libs()
        self.cv2, self.np = cv2, np
        data, self.note = fetch(work)
        self.det = self.haar = None
        if data is not None:
            try:
                self.det = cv2.FaceDetectorYN.create('onnx', np.frombuffer(data, np.uint8), np.array([], np.uint8), (320, 320), 0.6, 0.3, 50)
                self.kind = 'YuNet'
            except (cv2.error, AttributeError, TypeError) as error:
                self.note += f'YuNet 用不了（{type(error).__name__}）。'
        if self.det is None:
            xml = os.path.join(getattr(getattr(cv2, 'data', None), 'haarcascades', ''), 'haarcascade_frontalface_default.xml')
            self.haar = read_face_model(cv2, xml)
            self.kind = 'OpenCV 自带的正脸模型（侧脸认不出，码可能跟不上）'

    def faces(self, rgb):
        cv2, np = self.cv2, self.np
        h, w = rgb.shape[:2]
        k = min(1.0, SIDE / w)
        small = cv2.resize(np.ascontiguousarray(rgb[..., :3]), (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA) if k < 1 else np.ascontiguousarray(rgb[..., :3])
        bgr = cv2.cvtColor(small, cv2.COLOR_RGB2BGR)
        if self.det is not None:
            self.det.setInputSize((bgr.shape[1], bgr.shape[0]))
            _, found = self.det.detect(bgr)
            got = [] if found is None else [[float(v) / k for v in f[:4]] + [float(f[-1]), turn(f)] for f in found]
        else:
            got = [[float(v) / k for v in b] + [1.0, 0.0] for b in self.haar.detectMultiScale(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), 1.1, 5, minSize=(24, 24))]
        return got


def turn(f):
    """脸往哪边侧：鼻尖偏离两眼中间多少（按脸宽算，往左负、往右正，正脸约 0）。YuNet 一行是 框4、右眼2、左眼2、鼻尖2、嘴角4、分数。"""
    w = float(f[2]) or 1.0
    return max(-0.6, min(0.6, (float(f[8]) - (float(f[4]) + float(f[6])) / 2) / w))


def _turn(f):
    return f[5] if len(f) > 5 else 0.0


def _center(b):
    return b[0] + b[2] / 2, b[1] + b[3] / 2


def pick(found, hint=None):
    """第一张要打的脸：给了框（他在那一刻的大致位置）就挑中心离框中心最近、落在框里的；没给就挑最大的。"""
    if not found:
        return None
    if hint:
        hx, hy = hint[0] + hint[2] / 2, hint[1] + hint[3] / 2
        inside = [f for f in found if hint[0] <= _center(f)[0] <= hint[0] + hint[2] and hint[1] <= _center(f)[1] <= hint[1] + hint[3]]
        pool = inside or found
        return min(pool, key=lambda f: (_center(f)[0] - hx) ** 2 + (_center(f)[1] - hy) ** 2)
    return max(found, key=lambda f: f[2] * f[3])


SIDES = {'左': 'left', '左边': 'left', 'left': 'left', '右': 'right', '右边': 'right', 'right': 'right',
         '中间': 'center', '中': 'center', 'center': 'center', '最大': 'biggest', 'biggest': 'biggest',
         '全部': 'all', '全都': 'all', '都': 'all', '所有人': 'all', '每个人': 'all', 'all': 'all'}


def who_of(text):
    """--face 后面写的是哪一个：回 'left'、'right'、'center'、'biggest'、'all'（画面里每个人）、从左数第几个（整数）；没写回 None；认不出回 False。"""
    t = (text or '').strip().lower()
    if not t:
        return None
    if t in SIDES:
        return SIDES[t]
    import re
    m = re.fullmatch(r'第?\s*(\d+|[一二两三四五六七八九十])\s*[个位张]?', t)
    if m:
        n = int(m[1]) if m[1].isdigit() else '一二三四五六七八九十'.find(m[1].replace('两', '二')) + 1
        return n if n >= 1 else False
    return False


def crowd(all_tracks, fps):
    """几个人同时在画面里的那一刻：回 (帧号, [那一帧的脸，从左到右])；只算各自出现半秒以上的人；没有这种时刻回 None。"""
    big = [t for t in all_tracks if len(t) >= max(3, fps / 2)]
    best = None
    for i in sorted(set().union(*big)) if len(big) > 1 else []:
        here = [t[i] for t in big if i in t]
        if len(here) >= 2 and (best is None or len(here) > len(best[1])):
            best = (i, sorted(here, key=lambda f: _center(f)[0]))
    return best


def by_side(faces_lr, who, width):
    """从左到右排好的几张脸里挑 who 说的那一张；没有那么多张回 None。"""
    if isinstance(who, int):
        return faces_lr[who - 1] if who <= len(faces_lr) else None
    if who == 'left':
        return faces_lr[0]
    if who == 'right':
        return faces_lr[-1]
    if who == 'center':
        return faces_lr[len(faces_lr) // 2] if len(faces_lr) % 2 else None   # 从左到右数正中间的那个人，不是离画面中线最近的；人数是双数没有正中间
    return max(faces_lr, key=lambda f: f[2] * f[3])


def tracks(found_per_frame, fps):
    """把每帧认到的脸连成一条条轨迹（同一个人）。每条轨迹按最近两次的位置推算这一帧该在哪（两人交错走过时不换人），
    这一帧所有「脸-轨迹」配对按离推算位置多近一起排，近的先配；离推算位置不超过两张脸宽（隔一秒最多放到四张半）、大小在一半到两倍之间才算。
    隔了一秒以上没再出现就算断了。回 [每条轨迹 {帧号: 脸}]，按出现的帧数从多到少排。"""
    from itertools import islice
    done, live = [], []

    def guess(t, i):
        # 活跃轨迹按帧号递增插入，只需最后两次出现的位置。
        ks = list(islice(reversed(t), 2))[::-1]
        last = t[ks[-1]]
        cx, cy = _center(last)
        if len(ks) == 2 and ks[1] > ks[0]:
            px, py = _center(t[ks[0]])
            step = i - ks[1]
            cx += (cx - px) / (ks[1] - ks[0]) * step
            cy += (cy - py) / (ks[1] - ks[0]) * step
        return cx, cy, last
    for i, found in enumerate(found_per_frame):
        for t in list(live):
            if i - next(reversed(t)) > fps:
                live.remove(t)
                done.append(t)
        pairs = []
        for fi, f in enumerate(found):
            for ti, t in enumerate(live):
                cx, cy, last = guess(t, i)
                gap = i - next(reversed(t))
                d = ((_center(f)[0] - cx) ** 2 + (_center(f)[1] - cy) ** 2) ** 0.5
                if d <= last[2] * (2.0 + 0.1 * min(gap, int(fps))) and 0.5 <= f[2] / max(last[2], 1) <= 2.0:
                    pairs.append((d, fi, ti))
        used_f, used_t = set(), set()
        for d, fi, ti in sorted(pairs):
            if fi in used_f or ti in used_t:
                continue
            live[ti][i] = found[fi]
            used_f.add(fi)
            used_t.add(ti)
        for fi, f in enumerate(found):
            if fi not in used_f:
                live.append({i: f})
    done += live
    return sorted(done, key=lambda t: (-len(t), -sum(f[2] * f[3] for f in t.values())))


def main_track(all_tracks, at=None, hint=None):
    """要打的那个人那条轨迹：给了那一刻（和框）就挑那一刻在场、离框最近（没给框就最大）的那条；没给就挑出现最多的那条。"""
    if not all_tracks:
        return None
    if at is None:
        return all_tracks[0]
    here = [t for t in all_tracks if at in t]
    if not here:
        return None
    face = pick([t[at] for t in here], hint)
    return next(t for t in here if t[at] is face)


def chosen(all_tracks, n, at=None, hint=None, fps=25, everyone=False):
    """要打码的几串（每串每帧一张脸或 None）：他那条轨迹，加上所有和他不同时在画面里的轨迹（出画再回来、被挡一秒以上断开的那几段，
    分不清是不是他就一起打上，宁可多打）。时间上不重叠的接成一串，重叠的另起一串。和他同时在画面里的是别人，不打；everyone 时认到的每一张脸都打。"""
    t = main_track(all_tracks, at, hint)
    if t is None:
        return None
    return pack([t] + [o for o in all_tracks if o is not t and (everyone or not any(k in t for k in range(min(o), max(o) + 1)))], n)


def pack(segs, n):
    """几段轨迹排成几串（每串每帧一张脸或 None）：时间上不重叠的接成一串，重叠的另起一串。"""
    series = []
    for seg in sorted((s for s in segs if s), key=min):
        for one in series:
            if max(one) < min(seg):
                one.update(seg)
                break
        else:
            series.append(dict(seg))
    return [[one.get(i) for i in range(n)] for one in series]


def others(all_tracks, series):
    """没打码的脸（和他同时在画面里的别人）：{帧号: [脸, ...]}。"""
    mine = {id(f) for one in series for f in one if f}
    out = {}
    for t in all_tracks:
        for k, f in t.items():
            if id(f) not in mine:
                out.setdefault(k, []).append(f)
    return out


def look(rgb, found):
    """这一帧的样子：(整幅缩成 48×27 的灰度, {id(脸): 脸那块缩成 16×16、减平均除标准差；太平的不记})。认镜头切换、认同一个人用。"""
    cv2, np = libs()
    whole = cv2.cvtColor(cv2.resize(np.ascontiguousarray(rgb[..., :3]), (48, 27), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY).astype(np.float32)
    each = {}
    for f in found:
        x, y, w, h = (int(round(v)) for v in f[:4])
        a = rgb[max(0, y):max(0, y + h), max(0, x):max(0, x + w), :3]
        if a.shape[0] < 6 or a.shape[1] < 6:
            continue
        p = cv2.resize(cv2.cvtColor(np.ascontiguousarray(a), cv2.COLOR_RGB2GRAY), (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)
        if float(p.std()) >= 4.0:
            each[id(f)] = (p - p.mean()) / p.std()
    return whole, each


class Scene:
    """整段画面的样子：分镜头、判断两次认到的脸是不是同一个人。两个人的脸缩小以后也常有四五成像，所以只凭样子要很像才算；位置要几乎没动才算。
    说不准一律当成两个人：顶多是提醒得勤、遮得宽，不会把一个人露着的那段算到别人头上。"""

    def __init__(self, wholes, looks, fps):
        self.wholes, self.looks, self.fps = wholes, looks, fps
        self.shots = shots_of(wholes, fps)
        self.breaks = [i for i in range(1, len(wholes)) if self._off(i - 1, i) > 6]

    def _off(self, a, b):
        _, np = libs()
        return float(np.median(abs(self.wholes[a] - self.wholes[b])))

    def changed(self, a, b):
        """第 a 帧到第 b 帧之间画面整个变过、没变回来（可能是没分出来的切镜头：两个镜头亮度差不多）。"""
        return any(a < x <= b for x in self.breaks) and self._off(a, b) > 6

    def alike(self, f, g):
        """两张脸长得多像（-1 到 1）；有一张太平、太小比不了回 None。"""
        p, q = self.looks.get(id(f)), self.looks.get(id(g))
        return None if p is None or q is None else float((p * q).mean())

    def same(self, a, f, b, g):
        """第 a 帧的脸 f 和后来第 b 帧的脸 g 敢不敢说是同一个人。"""
        c, d = self.alike(f, g), apart(f, g)
        if c is not None and c >= 0.8:
            return True
        if self.changed(a, b):
            return False
        if b - a <= max(1, 0.3 * self.fps):
            return d <= min(1.0, 0.5 + 0.1 * (b - a))
        return d <= 0.5 and (c is None or c >= 0.4) or d <= 4 and c is not None and c >= 0.7

    def shot(self, i):
        return next(x for x in self.shots if x[0] <= i < x[1])


def apart(f, g):
    """两张脸的中心隔几个脸宽。"""
    return ((_center(f)[0] - _center(g)[0]) ** 2 + (_center(f)[1] - _center(g)[1]) ** 2) ** 0.5 / max(f[2], g[2], 1)


def shots_of(wholes, fps, least=25.0):
    """按镜头分段：[(起帧, 止帧的下一帧)]。整幅缩小图和上一帧平均差得多就是换了镜头；半秒里又变回原来的样子（闪光灯、打雷、舞台灯）不算。"""
    cuts = [i for i in range(1, len(wholes)) if float(abs(wholes[i] - wholes[i - 1]).mean()) > least]
    at, k = [0], 0
    while k < len(cuts):
        back = [m for m in range(k + 1, len(cuts)) if cuts[m] - cuts[k] <= max(1, fps / 2) and float(abs(wholes[cuts[m]] - wholes[cuts[k] - 1]).mean()) <= 12]
        if back:
            k = back[-1] + 1
            continue
        at.append(cuts[k])
        k += 1
    at.append(len(wholes))
    return list(zip(at, at[1:]))


def tracks_by_shot(found, scene):
    """每个镜头里各跟各的，轨迹不跨镜头；轨迹里前后两次不敢说是同一个人的地方断开（旁边的人接着被认到，就不会当成他还在）。"""
    out = []
    for s, e in scene.shots:
        for t in tracks(found[s:e], scene.fps):
            ks = sorted(t)
            part = {s + ks[0]: t[ks[0]]}
            for a, b in zip(ks, ks[1:]):
                if not scene.same(s + a, t[a], s + b, t[b]):
                    out.append(part)
                    part = {}
                part[s + b] = t[b]
            out.append(part)
    return sorted(out, key=lambda t: (-len(t), -sum(f[2] * f[3] for f in t.values())))


def people(segs, scene):
    """断开的几段轨迹接回同一个人：同一个镜头里、时间不重叠、敢说是同一个人才接。回 [(镜头起, 镜头止, {帧号: 脸})]，一个人一份。"""
    out = []
    for seg in sorted((s for s in segs if s), key=min):
        i = min(seg)
        s, e = scene.shot(i)
        best = None
        for one in out:
            if one[0] != s or one[2].keys() & seg.keys():
                continue
            before = sorted(k for k in one[2] if k < i)
            if max(one[2]) > i:   # 两段时间上交错（一个人来回切机位）：要长得很像才算一个人
                c = scene.alike(one[2][before[-1]], seg[i])
                if c is not None and c >= 0.8 and (best is None or c > best[0]):
                    best = (c, one)
                continue
            for k in before[:-13:-1]:   # 往回看他最近十来次：闪光灯那几帧的样子和前后都不像
                if scene.same(k, one[2][k], i, seg[i]):
                    c = scene.alike(one[2][k], seg[i]) or 0
                    if best is None or c > best[0]:
                        best = (c, one)
                    break
        if best:
            best[1][2].update(seg)
        else:
            out.append((s, e, dict(seg)))
    return out


def sure_span(him, others, k0, scene):
    """从挑人的那一帧往两头看，到哪一帧为止还敢说跟的是他：回 (起, 止)，不出这个镜头。
    他的脸忽然变了样，或者和别人挨得很近时有一个没认到（两人交叉，出来时可能已经换了人），就到那里为止；前后长得很像、或者两个人都没动，不算。"""
    ks = sorted(him)
    s, e = scene.shot(k0)
    lo, hi = s, e - 1
    near = lambda k: min(ks, key=lambda x: abs(x - k))
    doubt = []   # (他在这之前最后认到的帧, 之后头一次认到的帧)
    for a, b in zip(ks, ks[1:]):
        c = scene.alike(him[a], him[b])
        if c is not None and c < 0.4:
            doubt.append((a, b))
        elif b - a > 1:
            for o in others:
                here = [k for k in o if a - 1 <= k <= b + 1]
                if here and min(apart(him[x], o[k]) for x in (a, b) for k in here) <= 2.5:
                    still = apart(him[a], him[b]) <= 0.3 and apart(o[min(here)], o[max(here)]) <= 0.3 and len(here) >= b - a
                    if not still and not (c is not None and c >= 0.8):
                        doubt.append((a, b))
    for o in others:   # 别人在他旁边忽然没了、忽然冒出来
        for k, edge in ((max(o), e - 1), (min(o), s)):
            if k == edge or apart(him[near(k)], o[k]) > 1.5 or abs(near(k) - k) > scene.fps:
                continue
            w = max(1, round(0.3 * scene.fps))
            a, b = near(k - w), near(k + w)
            c = scene.alike(him[a], him[b])
            if a < b and not (c is not None and c >= 0.8) and apart(him[a], him[b]) > 0.3:
                doubt.append((a, b))
    for o in others:   # 他在别人旁边没了、或者在别人旁边才冒出来，那个别人又走动过：走开的可能是他
        for k, edge, a, b in ((ks[-1], e - 1, ks[-1], e), (ks[0], s, s - 1, ks[0])):
            later = [x for x in o if (x > k if a == k else x < k)]
            if k == edge or not later:
                continue
            x = min(o, key=lambda x: abs(x - k))
            if abs(x - k) <= scene.fps and apart(him[k], o[x]) <= 2.5 and max(apart(o[x], o[y]) for y in later) > 1:
                doubt.append((a, b))
    for a, b in doubt:
        if a >= k0:
            hi = min(hi, a)
        elif b <= k0:
            lo = max(lo, b)
        else:   # 挑人的那一刻正好挨在一起
            lo, hi = max(lo, k0), min(hi, k0)
    return lo, hi


def blind_spans(one, fps, width, height):
    """这个人在这个镜头里哪几段没认到脸、说不准盖没盖住：[(起帧, 止帧)]。零点三秒以内、前后离得不远的不算（前后一插就盖住了）；
    认到的最后几下正往外走、已经有一截出了画面（从左右或者下面走出去），第一下是从那边走进来的，那一头不算。只是贴着边不算走了。"""
    least = max(3, round(0.3 * fps))
    seen = [i for i, f in enumerate(one) if f]

    def out_of(i, back):
        """第 i 帧有一截在画面外、而且是往外走（back：倒着看，刚走进来）。"""
        x, y, w, h = one[i][:4]
        span = [k for k in seen if (0 <= k - i if back else 0 <= i - k) and abs(k - i) <= max(3, fps / 2)]
        x0, y0 = one[span[-1] if back else span[0]][:2]
        return x <= 0 and x < x0 - 0.1 * w or x + w >= width and x > x0 + 0.1 * w or y + h >= height and y > y0 + 0.1 * h
    out = []
    for before, after in zip([None, *seen], [*seen, None]):
        s, e = 0 if before is None else before + 1, len(one) - 1 if after is None else after - 1
        far = before is not None and after is not None and apart(one[before], one[after]) > 1
        if e >= s and (e - s + 1 >= least or far) and not ((before is None or out_of(before, False)) and (after is None or out_of(after, True))):
            out.append((s, e))
    return out


def fewer(lines_all, scene):
    """换过镜头时：(一张脸都没认到的帧, 认到的人比最多的那个镜头少的帧)。一闪而过的不算人数。"""
    least = max(3, round(0.3 * scene.fps))
    n = []
    for s, e in scene.shots:
        here = [t for t in lines_all if s <= min(t) < e and len(t) >= least]
        n.append(max((sum(k in t for t in here) for k in range(s, e)), default=0))
    most = max(n)
    none = {k for (s, e), c in zip(scene.shots, n) if not c and e - s >= least for k in range(s, e) if len(scene.shots) > 1}
    return none, {k for (s, e), c in zip(scene.shots, n) if 0 < c < most and e - s >= least for k in range(s, e)}


def inside(f, box, least=0.9):
    """这张脸有没有基本落在码框里。"""
    if not box:
        return False
    w = min(f[0] + f[2], box[0] + box[2]) - max(f[0], box[0])
    h = min(f[1] + f[3], box[1] + box[3]) - max(f[1], box[1])
    return w > 0 and h > 0 and w * h >= least * f[2] * f[3]


def cover_boxes(faces_per_frame, fps, width, height):
    """每帧的码框 [x, y, w, h]（没有码的帧是 None），和 (认到的帧, 插出来的帧, 停着的帧) 三个数。"""
    n = len(faces_per_frame)
    seen = [i for i, f in enumerate(faces_per_frame) if f]
    boxes = [None] * n
    counts = dict(认到=len(seen), 插出=0, 停着=0)
    if not seen:
        return boxes, counts
    hold = max(1, round(HOLD * fps))
    for i in range(n):
        f = faces_per_frame[i]
        if f:
            b, grow, yaw = f[:4], 1.0, _turn(f)
        else:
            before = max((k for k in seen if k < i), default=None)
            after = min((k for k in seen if k > i), default=None)
            a_, c_ = (faces_per_frame[before], faces_per_frame[after]) if before is not None and after is not None else (None, None)
            near_ = a_ is not None and ((_center(a_)[0] - _center(c_)[0]) ** 2 + (_center(a_)[1] - _center(c_)[1]) ** 2) ** 0.5 <= 4 * max(a_[2], c_[2])
            if before is not None and after is not None and (after - before <= 2 * fps or near_):   # 前后都认到了、人还在附近（或者两秒以内）：按前后插，框再放大一点
                t = (i - before) / (after - before)
                a, c = faces_per_frame[before], faces_per_frame[after]
                b, grow = [a[j] + (c[j] - a[j]) * t for j in range(4)], 1.25 + 0.75 * min(1.0, (after - before) / fps)   # 空档越长，人越可能走偏、转头，框越大（空一秒以上是平时的两倍）
                yaw = _turn(a) + (_turn(c) - _turn(a)) * t
                counts['插出'] += 1
            else:   # 开头、结尾或者人走开了好久：按最近认到的停一秒，越久扩得越大
                near = min((k for k in (before, after) if k is not None), key=lambda k: abs(i - k))
                away = abs(i - near)
                if away > hold:
                    continue
                b, grow, yaw = faces_per_frame[near][:4], 1.25 + 0.75 * away / hold, _turn(faces_per_frame[near])
                counts['停着'] += 1
        boxes[i] = head_box(b, yaw, grow, width, height)
    return boxes, counts


def head_box(b, yaw, grow, width, height):
    """脸框 b 换成盖整颗头的码框：比脸宽 GROW 倍、往上多盖到头顶；侧脸（yaw 不是 0）时往后脑那边加宽、挪过去。出了画面的部分切掉，整个在画面外回 None。脸再小码也不小于 12 像素。"""
    back = -1 if yaw > 0 else 1   # 鼻尖往右偏，后脑在左边
    extra = min(TURN * abs(yaw), 0.6) * b[3]
    cx = b[0] + b[2] / 2 + back * extra / 2
    cy = b[1] + b[3] / 2 - 0.15 * b[3]
    w, h = max(12, b[2] * GROW[0] * grow + extra), max(12, b[3] * GROW[1] * grow)   # 往后脑加宽的那部分不跟着空档放大（不然会盖到旁边的人）
    x0, y0 = max(0, int(cx - w / 2)), max(0, int(cy - h / 2))
    x1, y1 = min(width, int(cx + w / 2 + 1)), min(height, int(cy + h / 2 + 1))
    return [x0, y0, x1 - x0, y1 - y0] if x1 - x0 >= 4 and y1 - y0 >= 4 else None


def _loose_runs(faces_per_frame, boxes):
    """没认到脸、也不是夹在两次认到之间按前后插的那几段（开头、结尾、码停着或撤了的）：[(起, 止, 挨着的认到脸的帧, 方向)]。"""
    n = len(boxes)
    runs, i = [], 0
    while i < n:
        if faces_per_frame[i]:
            i += 1
            continue
        s = i
        while i < n and not faces_per_frame[i]:
            i += 1
        e = i - 1
        loose = s == 0 or e == n - 1 or any(boxes[k] is None for k in range(s, e + 1))
        if loose:
            if s > 0:
                runs.append((s, e, s - 1, 1))
            if e < n - 1:
                runs.append((s, e, e + 1, -1))
    return runs


def follow_wanted(faces_per_frame, boxes, fps):
    """follow_heads 要读哪几帧：没认到脸的那几段（见 _loose_runs）里离认到脸的帧 FOLLOW 秒以内的，加上挨着的那一帧认到脸的。"""
    far = max(1, round(FOLLOW * fps))
    want = set()
    for s, e, a, step in _loose_runs(faces_per_frame, boxes):
        want.add(a)
        j = a + step
        while s <= j <= e and abs(j - a) <= far:
            want.add(j)
            j += step
    return want


def follow_heads(faces_per_frame, boxes, frames, fps, width, height):
    """认不出脸的开头、结尾（背过身、走远）：从挨着的那一帧认到脸的地方取脸那块当样子（只取脸那么大，少带背景），在下一帧附近找最像的，
    大小按 0.92、1、1.08 三档各找一次（人走远走近框跟着缩放），找到了码就挪过去；接着往后（或往前）找，每一帧拿上一帧找到的那块当样子（人慢慢转身也跟得住）。
    跟的是脸那块的中心，不切边：头框贴着画面上下边、人原地转身也跟得起来。对得上不到 FOLLOW_MIN、那块是平的（人走了只剩墙）、那块一半出了画面（人走出去了）、
    或者跟满 FOLLOW 秒就停；停了以后按最后跟到的位置往外扩着停一秒再撤（和认不出脸时一样）。
    frames 是 {帧号: 灰度小图}（follow_wanted 那几帧，按同一个比例缩小），框按原画面坐标。
    回 (新的框, 跟上的帧数, 「停着」的帧数要加减多少)。"""
    cv2, np = libs()
    out = list(boxes)
    if not frames:
        return out, 0, 0
    k = next(iter(frames.values())).shape[1] / width
    far = max(1, round(FOLLOW * fps))
    hold = max(1, round(HOLD * fps))
    written, followed, held_delta = set(), 0, 0
    for s, e, a, step in _loose_runs(faces_per_frame, boxes):
        f = faces_per_frame[a]
        if a not in frames or not f:
            continue
        yaw = _turn(f)
        cx, cy, fw, fh = f[0] + f[2] / 2, f[1] + f[3] / 2, f[2], f[3]
        last, j = a, a + step
        while s <= j <= e and j in frames and j - step in frames and abs(j - a) <= far and j not in written:
            prev, cur = frames[j - step], frames[j]
            H, W = prev.shape[:2]
            tw, th = fw * k, fh * k
            x0, y0 = int(round(cx * k - tw / 2)), int(round(cy * k - th / 2))
            x1, y1 = int(round(cx * k + tw / 2)), int(round(cy * k + th / 2))
            cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(W, x1), min(H, y1)
            if cx1 - cx0 < 6 or cy1 - cy0 < 6 or (cx1 - cx0) * (cy1 - cy0) < 0.5 * tw * th:
                break
            tpl = prev[cy0:cy1, cx0:cx1]
            if float(tpl.std()) < 4.0:
                break
            pad = int(max(tw, th) * 0.8) + 2
            sx0, sy0 = max(0, cx0 - pad), max(0, cy0 - pad)
            area = cur[sy0:cy1 + pad, sx0:cx1 + pad]
            best = None
            for z in (1.0, 0.92, 1.08):
                t = tpl if z == 1.0 else cv2.resize(tpl, (max(6, round(tpl.shape[1] * z)), max(6, round(tpl.shape[0] * z))), interpolation=cv2.INTER_AREA)
                if area.shape[0] < t.shape[0] or area.shape[1] < t.shape[1]:
                    continue
                _, score, _, (mx, my) = cv2.minMaxLoc(cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED))
                if np.isfinite(score) and (best is None or score > best[0] + 0.01):
                    best = (score, z, sx0 + mx + t.shape[1] / 2, sy0 + my + t.shape[0] / 2)
            if best is None or best[0] < FOLLOW_MIN:
                break
            score, z, mcx, mcy = best
            ocx, ocy = (cx0 + cx1) / 2, (cy0 + cy1) / 2   # 样子（切边以后）的中心，和脸那块中心差多少照搬过去
            cx, cy = cx + (mcx - ocx) / k, cy + (mcy - ocy) / k
            fw, fh = fw * z, fh * z
            if not (0 <= cx < width and 0 <= cy < height):
                break
            out[j] = head_box([cx - fw / 2, cy - fh / 2, fw, fh], yaw, 1.25, width, height)
            written.add(j)
            followed += 1
            last, j = j, j + step
        before = sum(1 for m in range(1, hold + 1) if s <= a + step * m <= e and boxes[a + step * m] is not None)
        after = 0
        for m in range(1, hold + 1):   # 停了以后：按最后跟到的位置往外扩着停一秒
            j = last + step * m
            if not s <= j <= e or j in written:
                break
            out[j] = head_box([cx - fw / 2, cy - fh / 2, fw, fh], yaw, 1.25 + 0.75 * m / hold, width, height)
            written.add(j)
            after += 1
        held_delta += after - before
    return out, followed, held_delta


def same_texture(src_gray, out_gray, face):
    """脸那块原片和成片的细纹理（减去 2 像素模糊后剩下的）对得上多少：没盖上约 1，马赛克、模糊以后接近 0。
    脸分成 3×3 格各比一次，回每格的数（纹理太少的格不算，不在里面），露出下巴、半张脸也查得到。"""
    cv2, np = libs()
    x, y, w, h = (int(round(v)) for v in face[:4])
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(src_gray.shape[1], x + w), min(src_gray.shape[0], y + h)
    if x1 - x0 < 6 or y1 - y0 < 6:
        return []
    a = src_gray[y0:y1, x0:x1].astype(np.float32)
    c = out_gray[y0:y1, x0:x1].astype(np.float32)
    a -= cv2.GaussianBlur(a, (0, 0), 2)
    c -= cv2.GaussianBlur(c, (0, 0), 2)
    each, H, W = [], a.shape[0], a.shape[1]
    for r in range(3):
        for q in range(3):
            aa = a[r * H // 3:(r + 1) * H // 3, q * W // 3:(q + 1) * W // 3]
            cc = c[r * H // 3:(r + 1) * H // 3, q * W // 3:(q + 1) * W // 3]
            if aa.size < 4 or float((aa * aa).mean()) < 4.0:
                continue
            den = float(np.sqrt((aa * aa).sum() * (cc * cc).sum()))
            each.append(float((aa * cc).sum() / den) if den > 1e-6 else 0.0)
    return each


def showing(each, least=0.5, sure=0.8):
    """一张脸算露着：两格以上对得上一半（least），或者有一格几乎原样（sure）。
    脸小、码块和格差不多大时，一格里马赛克的块边会碰巧和原来的轮廓对上一半多（实测到 0.65），只一格不算。"""
    return sum(v >= least for v in each) >= 2 or any(v >= sure for v in each)


def still_showing(src_frames, out_frames, must, least=0.5, unsure=None):
    """做完以后自己查：must 是 {帧号: [该盖住的脸, ...]}（原片里认到的、不是旁人的每一张脸）。成片同一块的细纹理还和原片对得上（见 showing），
    就是没盖住。回 (露脸的帧号, 成片读到几帧)。脸太小、太糊、没有纹理可比的帧记进 unsure（给了列表才记）：这种说不出盖没盖住。src_frames、out_frames 是两串灰度画面（一样大、一帧对一帧）。"""
    bad, count = [], 0
    for i, (s, o) in enumerate(zip(src_frames, out_frames)):
        count += 1
        if s.shape != o.shape:
            return bad, -1
        each = [same_texture(s, o, f) for f in must.get(i, ())]
        if any(showing(e, least) for e in each):
            bad.append(i)
        elif unsure is not None and not all(each):
            unsure.append(i)
    return bad, count
