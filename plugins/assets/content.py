"""按画面内容找素材、给素材加星（收藏）。

assets look [文件 … | --all] [--again]   量画面：每份视频取开头、中间、结尾三格（只解码，不编码），图片看整张，
    记下看得出来的：亮暗（夜景、白天）、主色、绿植、蓝天和水、暖光、有没有人脸、几个人、特写、动得多不多、竖横、黑白。
    记在索引旁边的 looked.json（按内容指纹认，改名挪位置还在），以后 assets find 夜景 人 这类词就能对上「画面」。
    认不出具体的东西（猫、咖啡、招牌上的字）：成员自己看一眼图，用 assets note 文件 "画面：…" 记下，find 一样搜得到。
assets star 文件 [文件 …] [--off]       加星（收藏）或去掉；assets stars 看全部加星的；assets find 词 --starred 只在加星的里找。
numpy、Pillow、cv2 都是可选的：缺了就只记竖横，回话照实说少量了什么。
"""
import json
import subprocess
import threading
import time
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None
try:
    from PIL import Image
except ImportError:
    Image = None
try:
    import cv2
except ImportError:
    cv2 = None

from . import meta

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
W = 256
BUDGET = 90
HUES = [(15, '红'), (40, '橙'), (70, '黄'), (165, '绿'), (200, '青'), (255, '蓝'), (290, '紫'), (335, '粉'), (360, '红')]


class Bad(Exception):
    pass


def _frame_at(path, t, width, height):
    h = max(2, int(round(W * height / max(1, width) / 2)) * 2)
    try:
        done = subprocess.run(['ffmpeg', '-v', 'error', '-dts_delta_threshold', '1000000', '-ss', f'{max(0, t):.3f}', '-i', str(path), '-frames:v', '1', '-an', '-vf', f'scale={W}:{h}',
                               '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'], capture_output=True, timeout=25, creationflags=HIDE, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if len(done.stdout) < W * h * 3:
        return None
    return np.frombuffer(done.stdout[:W * h * 3], dtype=np.uint8).reshape(h, W, 3)


def _probe(path):
    try:
        done = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height:format=duration', '-of', 'json', str(path)],
                              capture_output=True, timeout=20, creationflags=HIDE, stdin=subprocess.DEVNULL)
        data = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')
        s = (data.get('streams') or [{}])[0]
        return int(s.get('width') or 0), int(s.get('height') or 0), float((data.get('format') or {}).get('duration') or 0)
    except (OSError, subprocess.SubprocessError, ValueError):
        return 0, 0, 0.0


_MODEL = []


def _face_model():
    """OpenCV 自带的正脸模型，载一次；载不进来回 None，当作认不出脸。
    软件放在带中文的目录里时 OpenCV 按路径打不开模型（载出来是空的，一用就抛 cv2.error），所以先按字节读出来从内存里载。"""
    if _MODEL:
        return _MODEL[0]
    model = None
    try:
        xml = str(Path(cv2.data.haarcascades) / 'haarcascade_frontalface_default.xml')
        try:
            store = cv2.FileStorage(Path(xml).read_bytes().decode('utf-8'), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
            model = cv2.CascadeClassifier()
            if not model.read(store.getFirstTopLevelNode()) or model.empty():
                model = None
        except (cv2.error, OSError, UnicodeDecodeError, SystemError):
            model = None
        if model is None:
            model = cv2.CascadeClassifier(xml)
            model = None if model.empty() else model
    except (AttributeError, cv2.error, SystemError):
        model = None
    _MODEL.append(model)
    return model


def _faces(frames):
    if cv2 is None:
        return None, 0.0
    det = _face_model()
    if det is None:
        return None, 0.0
    most, big = 0, 0.0
    for f in frames:
        g = cv2.cvtColor(np.ascontiguousarray(f), cv2.COLOR_RGB2GRAY)
        g = cv2.resize(g, (g.shape[1] * 2, g.shape[0] * 2))
        try:
            hits = det.detectMultiScale(g, 1.12, 5, minSize=(30, 30))
        except cv2.error:
            return int(most), float(big)
        most = max(most, len(hits))
        for (x, y, w, h) in hits:
            big = max(big, w * h / (g.shape[0] * g.shape[1]))
    return int(most), float(big)


def tags_of(frames, portrait, motion=None):
    """几格画面 → (标签列表, 量到的数)。"""
    x = np.concatenate([f.reshape(-1, 3) for f in frames]).astype('float32') / 255
    r, g, b = x[:, 0], x[:, 1], x[:, 2]
    mx, mn = x.max(axis=1), x.min(axis=1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    hue = np.zeros_like(mx)
    d = np.maximum(mx - mn, 1e-6)
    hue = np.where(mx == r, (60 * ((g - b) / d)) % 360, np.where(mx == g, 60 * ((b - r) / d) + 120, 60 * ((r - g) / d) + 240))
    colorful = (sat > 0.3) & (mx > 0.2)
    tags = []
    L, S = float(lum.mean()), float(sat.mean())
    if L < 0.22:
        tags += ['暗', '夜景', '夜晚']
    elif L > 0.62:
        tags += ['明亮', '白天', '亮']
    if S < 0.08:
        tags += ['黑白', '灰调', '素']
    if colorful.mean() > 0.05:
        hs = hue[colorful]
        counts = {}
        lo = 0
        for top, name in HUES:
            counts[name] = counts.get(name, 0) + int(((hs >= lo) & (hs < top)).sum())
            lo = top
        main = sorted(counts.items(), key=lambda kv: -kv[1])
        total = max(1, sum(counts.values()))
        for name, c in main[:2]:
            if c / total > 0.18:
                tags.append(f'{name}色')
    green = float(((g > r * 1.08) & (g > b * 1.02) & colorful).mean())
    blue = float(((b > r * 1.15) & (b >= g) & (sat > 0.2) & (mx > 0.25)).mean())   # 不看太暗的：接近全黑、略偏蓝的夜景不算蓝
    h = frames[0].shape[0]
    top_blue = 0.0
    if h >= 3:
        top = np.concatenate([f[:h // 3].reshape(-1, 3) for f in frames]).astype('float32') / 255
        top_blue = float(((top[:, 2] > top[:, 0] * 1.15) & (top[:, 2] >= top[:, 1]) & (top.max(axis=1) > 0.45)).mean())
    warm = float((r - b).mean())
    if green > 0.22:
        tags += ['绿植', '草地', '树', '自然', '户外']
    if top_blue > 0.3:
        tags += ['蓝天', '天空', '户外']
    elif blue > 0.25:
        tags += ['蓝色调'] + (['水', '海'] if blue > 0.4 and L >= 0.22 else [])
    if warm > 0.1 and S > 0.25:
        tags += ['暖色', '暖光']   # 不写「夕阳」：室内暖光、美食也是这个颜色
    elif warm < -0.06:
        tags += ['冷色', '冷调']
    faces, big = _faces(frames) if h >= 24 else (0, 0.0)
    if faces is None:   # 认脸的模型用不了：有没有人不知道，不打人也不打空镜
        pass
    elif faces:
        tags += ['人', '人物', '人脸', '有人']
        if faces >= 2:
            tags += ['多人', '合影', '两个人' if faces == 2 else '一群人']
        if big > 0.06:
            tags += ['特写', '近景', '自拍', '脸']
    else:
        tags += ['空镜']   # 不写「没人」：find 按字找，「人」会对上「没人」
    if motion is not None:
        if motion > 0.07:
            tags += ['动得多', '运动', '动感', '晃']
        elif motion < 0.015:
            tags += ['静止', '固定镜头', '稳']
    tags.append('竖屏' if portrait else '横屏')
    nums = dict(亮度=round(L, 2), 饱和度=round(S, 2), 绿=round(green, 2), 蓝=round(blue, 2), 天空蓝=round(top_blue, 2), 冷暖=round(warm, 2), 人脸=faces)
    if motion is not None:
        nums['动'] = round(float(motion), 3)
    return list(dict.fromkeys(tags)), nums


def look_one(path, kind):
    if np is None:
        return None, '这台电脑的 Python 缺 numpy，量不了画面'
    if kind == 'image':
        if Image is None:
            return None, '这台电脑的 Python 缺 Pillow，量不了图片'
        try:
            with Image.open(path) as im:
                portrait = im.height > im.width * 1.1
                im = im.convert('RGBA')
                im.thumbnail((W, W))
                rgba = np.asarray(im)
            solid = rgba[..., 3] > 128   # 透明底的图（贴纸、叠加图）只量不透明的部分
            arr = rgba[..., :3] if solid.mean() > 0.95 else rgba[..., :3][solid].reshape(1, -1, 3)
            if arr.size == 0:
                return None, '整张都是透明的'
        except OSError:
            return None, '图片打不开'
        tags, nums = tags_of([arr], portrait)
        return dict(tags=tags, nums=nums), ''
    w, h, dur = _probe(path)
    if not w:
        return None, '读不出画面'
    times = [min(dur * 0.1, 1.0), dur * 0.5, max(0.0, dur * 0.9 - 0.1)] if dur > 1.5 else [0.0]
    frames = [f for f in (_frame_at(path, t, w, h) for t in times) if f is not None]
    if not frames:
        return None, '取不出画面'
    nxt = _frame_at(path, dur * 0.5 + 0.5, w, h) if dur > 2 else None
    motion = float(np.abs(nxt.astype('float32') - frames[len(frames) // 2].astype('float32')).mean() / 255) if nxt is not None and len(frames) > 1 else None
    tags, nums = tags_of(frames, h > w * 1.1, motion)
    return dict(tags=tags, nums=nums), ''


# ---------- 接进 Store ----------

def looked(store):
    try:
        return store._load('looked.json', {})
    except Exception:   # noqa: BLE001  量出来的数坏了当没有，下次重量；它不是用户写的东西
        return {}


def seen_text(table, e):
    rec = table.get(e.get('sha') or '')
    return ' '.join(rec.get('tags') or []) if isinstance(rec, dict) else ''


def unknown_options(rest, known, command):
    bad = [x for x in rest if x.startswith('--') and x not in known]
    if bad:
        raise Bad(f'assets {command} 不认 {bad[0]}，能写的：{"、".join(known)}。')


def look(store, rest):
    unknown_options(rest, ('--all', '--again'), 'look')
    store.need_index()
    again = '--again' in rest
    names = [x for x in rest if not x.startswith('--')]
    if names:
        keys = []
        for n in names:
            path = store.locate(n)
            k = store.key(path)
            if k not in store.index:
                raise Bad(f'{k} 不在索引里，先跑 assets scan。')
            keys.append(k)
    elif '--all' in rest:
        keys = sorted(k for k, e in store.index.items() if e['kind'] in ('video', 'image'))
    else:
        raise Bad('写要量的文件（assets look 素材/a.mp4 素材/b.jpg），或者 assets look --all 量全部视频和图片。')
    table = looked(store)
    t0, done, skipped, failed, lines = time.monotonic(), 0, 0, [], []
    left = []
    for k in keys:
        e = store.index[k]
        if e['kind'] not in ('video', 'image'):
            failed.append(f'{k}（不是视频或图片）')
            continue
        sha = e.get('sha') or ''
        if sha and sha in table and not again:
            skipped += 1
            if names:
                lines.append(f'- {k}：{"、".join(table[sha]["tags"])}（之前量过）')
            continue
        if time.monotonic() - t0 > BUDGET:
            left.append(k)
            continue
        path = Path(k) if Path(k).is_absolute() else store.work / k
        if meta.linked(path) or not meta.within(path, store.allowed):   # 扫过以后被换成指到项目外的链接：不读
            failed.append(f'{k}（现在是指到项目外面的链接，没量）')
            continue
        rec, why = look_one(path, e['kind'])
        if not rec:
            failed.append(f'{k}（{why}）')
            continue
        rec['at'] = time.strftime('%Y-%m-%d %H:%M')
        rec['file'] = k
        table[sha or k] = rec
        done += 1
        lines.append(f'- {k}：{"、".join(rec["tags"])}（' + '，'.join(f'{a} {b}' for a, b in rec['nums'].items()) + '）')
    if done:
        store._save('looked.json', table)
    head = f'量了 {done} 份画面' + (f'，{skipped} 份之前量过没重量（--again 重量）' if skipped else '') + (f'，{len(failed)} 份没量成：' + '、'.join(failed[:8]) if failed else '') + '。'
    tail = ['以后 assets find 夜景、assets find 人 户外 这样按画面找，回话会写「在画面里对上」。',
            '量得出的是亮暗、颜色、绿植蓝天、暖光、人脸和人数、特写、动得多少、竖横；具体是什么东西（猫、咖啡、招牌字）请看一眼图后用 assets note 文件 "画面：…" 记下，find 一样搜得到。']
    if left:
        tail.insert(0, f'快到时间了，还有 {len(left)} 份没量，再敲一次同一条命令接着量（量过的认得）。')
    if done and (cv2 is None or _face_model() is None):
        tail.insert(0, '这台电脑认不了人脸（缺 OpenCV 或它的正脸模型），「人」「空镜」这几类没打，按人找会找不到。')
    return '\n'.join([head] + lines[:60] + tail), 0


# ---------- 加星 ----------

STARS = threading.Lock()   # 核心在同一个进程里用多个线程同时调插件：加星的读改写一次只让一个来，不丢别人刚加的


def stars(store):
    return store._load('stars.json', {})


def star(store, rest):
    unknown_options(rest, ('--off',), 'star')
    off = '--off' in rest
    names = [x for x in rest if not x.startswith('--')]
    if not names:
        raise Bad('写要加星的文件：assets star 素材/a.mp4 [更多文件]；去掉星加 --off；assets stars 看全部加星的。')
    store.need_index()
    found = []
    for n in names:   # 先全部认一遍：有一个不在索引里就一个都不改，免得加了星却在 stars、find --starred 里看不到
        path = store.locate(n)
        k = store.key(path)
        if k not in store.index and not off:
            raise Bad(f'{k} 还不在索引里，先跑 assets scan 再加星。')
        found.append((path, k))
    with STARS:
        table = stars(store)
        said = []
        for path, k in found:
            sha = meta.fingerprint(path, path.stat().st_size)
            if off:
                table.pop(sha, None)
                said.append(f'{k} 去掉了星')
            else:
                table[sha] = dict(file=k, at=time.strftime('%Y-%m-%d %H:%M'))
                said.append(f'★ {k}')
        store._save('stars.json', table)
    return '；'.join(said) + '。按内容认，改名、挪位置星还在；assets stars 看全部，assets find 词 --starred 只在加星的里找。', 0


def starred_keys(store):
    table = stars(store)
    out = []
    for k, e in store.index.items():
        if e.get('sha') in table:
            out.append(k)
    known = set(out)
    for sha, rec in table.items():   # 索引里没算指纹的，按加星时的位置认
        if rec.get('file') in store.index and rec['file'] not in known:
            out.append(rec['file'])
    return sorted(out)


def list_stars(store):
    store.need_index()
    keys = starred_keys(store)
    if not keys:
        return '还没有加星的素材。加星：assets star 文件。', 0
    return f'加星的素材 {len(keys)} 个：\n' + '\n'.join(f'- ★ {k}（{store.describe(store.index[k])}）' for k in keys), 0


def find_starred(store, words):
    store.need_index()
    keep = set(starred_keys(store))
    if not keep:
        return '还没有加星的素材，--starred 没东西可找。加星：assets star 文件。', 0
    whole = store.index
    store.index = {k: e for k, e in whole.items() if k in keep}
    try:
        from . import by_kind   # --type 图片 这类照样认：在加星的里再按类筛
        text, code = by_kind.find(store, words)
    finally:
        store.index = whole
    return f'只在加星的 {len(keep)} 个里找。\n' + text, code
