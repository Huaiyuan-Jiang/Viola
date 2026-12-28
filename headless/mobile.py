"""手机只读数据：时间线摘要（viola-mobile-timeline）和白模清单（viola-mobile-previs），第 1 版。格式写在 docs/手机只读数据.md。

每次被问时现读项目里的 时间线/*.json、白模/*.json，按第 1 版的字段重新拼，不改任何项目文件。剪辑页、白模的内部格式只在这里的
「读」那几个函数里认，摘要的形状由 tests/test_mobile_readonly.py 守住。缩略图在本进程的一个后台线程里一张一张地出（低优先级、单线程解码，
不用显卡），存在 .creator/手机只读/缩略图/，摘要本身从不等它。"""
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .common import NotFound, fenced_meta_path, linked

TIMELINE_FORMAT, PREVIS_FORMAT, VERSION = 'viola-mobile-timeline', 'viola-mobile-previs', 1
THUMB_DIR = ('.creator', '手机只读', '缩略图')
THUMB_HEIGHT = 180
THUMB_KEEP = 3000          # 缓存最多留这么多张，多了删最旧的
MAX_DOC = 20 * 1024 * 1024
IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.jfif', '.webp', '.avif', '.bmp', '.gif', '.tif', '.tiff'}
AUDIO_EXT = {'.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma'}
RETRY_FAILED_S = 600
FFMPEG_TTL_S = 60           # 找 ffmpeg 的结果留这么久（中途装好了也能发现）
TMP = '.tmp.png'
BEIJING = timezone(timedelta(hours=8))


def now_iso():
    return datetime.now(BEIJING).isoformat(timespec='seconds')


def num(value, default=0.0):
    if isinstance(value, bool):
        return default
    try:
        x = float(value)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


def text_or_none(value, limit=200):
    return str(value)[:limit] if isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value).strip() else None


def natural(name):
    return [(0, int(p), '') if p.isascii() and p.isdigit() else (1, 0, p.lower()) for p in re.split(r'([0-9]+)', name)]


def safe_json(path):
    """(内容, 问题)：读一个项目里的 JSON。正在保存读到半截时等一下再读一次。"""
    for attempt in range(2):
        try:
            if linked(path):
                return None, '这个文件是链接，没有读。'
            if path.stat().st_size > MAX_DOC:
                return None, '文件太大，没有读。'
            data = json.loads(path.read_bytes().decode('utf-8-sig'))
            if not isinstance(data, dict):
                return None, '文件内容不是软件存的样子，读不了。'
            return data, None
        except (OSError, UnicodeDecodeError, ValueError, RecursionError):
            if attempt == 0:
                time.sleep(0.2)
    return None, '文件读不出来（可能正在保存，或者坏了），稍后再看。'


def inside(root, rel):
    """项目里一个相对路径对应的文件：不许绝对路径、..、路上有链接，真实位置要在项目里。不合格回 None。"""
    if not isinstance(rel, str) or not rel or '\0' in rel or len(rel) > 1000:
        return None
    parts = [p for p in rel.replace('\\', '/').split('/') if p not in ('', '.')]
    if (not parts or rel.replace('\\', '/').startswith('/') or re.match(r'^[A-Za-z]:', rel) or any(p == '..' or ':' in p for p in parts)
            or parts[0].lower() == '.creator'):   # 软件自己的记录不当素材
        return None
    here = root
    for part in parts:
        here = here / part
        if not os.path.lexists(here) or linked(here):
            return None
    try:
        real, base = os.path.realpath(here), os.path.realpath(root)
        if os.path.commonpath([os.path.normcase(real), os.path.normcase(base)]) != os.path.normcase(base) or not os.path.isfile(real):
            return None
    except ValueError:
        return None
    return here


def rel_of(root, path):
    return path.relative_to(root).as_posix()


def mtime(path):
    try:
        return path.stat().st_mtime
    except OSError:
        return None


# ---- 缩略图：后台一张一张出 ----

class Thumbs:
    """一个进程一份。want() 不等，返回 (相对路径或 None, 是否排队中, 排队的键)；后台线程一张一张出图，带了集名的那批排到最前。
    缓存文件夹 .creator/手机只读/缩略图 每次用之前都过 fenced_meta_path：路上有链接、目录联接或出了项目就不写、不删。"""

    def __init__(self):
        self.lock = threading.Condition()
        self.queue = []            # [(key, 项目, 来源路径, 第几秒, 是图片)]
        self.queued = set()
        self.failed = {}           # key -> 失败的时刻，过一阵再试
        self.thread = None
        self.made = 0
        self._exe = (0.0, None)

    def ffmpeg(self):
        at, exe = self._exe
        if time.monotonic() - at < FFMPEG_TTL_S and at:
            return exe
        exe = shutil.which('ffmpeg')
        home = os.environ.get('CREATOR_PROGRAMS_DIR')
        if not exe and home:
            exe = next((str(Path(home) / 'ffmpeg' / n) for n in ('ffmpeg.exe', 'ffmpeg') if (Path(home) / 'ffmpeg' / n).is_file()), None)
        self._exe = (time.monotonic(), exe)
        return exe

    @staticmethod
    def folder(root):
        """缓存文件夹（还不一定有）。路上有链接、联接或在项目外：ValueError。"""
        return fenced_meta_path(root, *THUMB_DIR[1:])

    def want(self, root, src, at, image, front=False, make=True, seal=''):
        try:
            folder = self.folder(root)
        except ValueError:
            return None, False, None
        st = src.stat()
        # gap：以前中间断过十几秒的 ts、mpg，后面的画面被 ffmpeg 往前接了，那样取的小图不再认（见 shell/cut/media.cjs 的 byClock）
        gap = ['gap'] if not image and src.suffix.lower() in ('.ts', '.mts', '.m2ts', '.mpg', '.mpeg') else []
        key = hashlib.sha1(json.dumps([os.path.normcase(str(src.resolve())), st.st_size, st.st_mtime_ns, round(at, 2), THUMB_HEIGHT, *([seal] if seal else []), *gap]).encode()).hexdigest()[:24]
        target = folder / (key + '.png')
        if target.is_file() and not linked(target):
            try:
                if time.time() - target.stat().st_mtime > 3600:   # 还在用的图刷新时间，清旧图时不会先被删
                    os.utime(target)
            except OSError:
                pass
            return rel_of(root, target), False, None
        if not make:   # 不发起新任务，仍报告上一轮排队的图
            with self.lock:
                return (None, True, key) if key in self.queued else (None, False, None)
        exe = self.ffmpeg()
        with self.lock:
            if key in self.queued:
                if front:
                    job = next((j for j in self.queue if j[0] == key), None)
                    if job:
                        self.queue.remove(job)
                        self.queue.insert(0, job)
                return None, True, key
            if time.time() - self.failed.get(key, 0) < RETRY_FAILED_S or not exe:
                return None, False, None
            job = (key, root, src, at, image)
            self.queue.insert(0, job) if front else self.queue.append(job)
            self.queued.add(key)
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._work, name='手机缩略图', daemon=True)
                self.thread.start()
            self.lock.notify_all()
        return None, True, key

    def pending(self, keys=None):
        with self.lock:
            return len(self.queued) if keys is None else sum(1 for k in keys if k in self.queued)

    def wait(self, keys, seconds):
        """等这几张（不是整个队列）出完，最多 10 秒。"""
        keys = set(keys)
        end = time.monotonic() + max(0.0, min(seconds, 10.0))
        with self.lock:
            while keys & self.queued and time.monotonic() < end:
                self.lock.wait(end - time.monotonic())

    def _work(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.thread = None
                    return
                key, root, src, at, image = self.queue.pop(0)
            ok = self._make(key, root, src, at, image)
            with self.lock:
                self.queued.discard(key)
                if ok:
                    self.made += 1
                else:
                    self.failed[key] = time.time()
                    if len(self.failed) > 5000:
                        now = time.time()
                        self.failed = {k: v for k, v in self.failed.items() if now - v < RETRY_FAILED_S}
                self.lock.notify_all()

    def _make(self, key, root, src, at, image):
        exe = self.ffmpeg()
        if not exe:
            return False
        part = None
        try:
            from plugins.post.masked import still
            folder = self.folder(root)
            folder.mkdir(parents=True, exist_ok=True)
            folder = self.folder(root)                 # 建好以后再核一次，路上不许冒出联接
            target, part = folder / (key + '.png'), folder / f'{key}.{os.getpid()}{TMP}'
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) | getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0)
            extra = {} if os.name == 'nt' else dict(preexec_fn=lambda: os.nice(10))
            for t in ([None] if image else [max(0.0, at), None] if at > 0 else [0.0]):   # 取不到那一秒就退回第一帧
                film, sec, _ = (src, None, None) if image else still(root, src, t or 0.0, '手机缩略图', exe=exe)   # 第一帧也要照遮挡核
                film, seek = root / film, [] if sec is None or t is None and not sec else ['-ss', f'{sec:.3f}']
                cmd = [exe, '-hide_banner', '-nostdin', '-v', 'error', '-threads', '1', '-dts_delta_threshold', '1000000', *seek, '-i', str(film), '-frames:v', '1',
                       '-vf', f'scale=-2:{THUMB_HEIGHT}', '-c:v', 'png', '-y', str(part)]   # png：只存一张静帧，不走视频编码器
                done = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=30, creationflags=flags, **extra)
                if done.returncode == 0 and part.is_file() and not linked(part) and part.stat().st_size > 0:
                    break
            else:
                return False
            if self.folder(root) != folder or linked(target):
                return False
            os.replace(part, target)
            part = None
            self._prune(root)
            return True
        except (OSError, ValueError, ImportError, subprocess.SubprocessError):
            return False
        finally:
            if part is not None:
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass

    def _prune(self, root):
        if self.made % 50:
            return
        try:
            folder = self.folder(root)
            files = sorted((f for f in folder.glob('*.png') if not f.name.endswith(TMP) and not linked(f)), key=lambda f: f.stat().st_mtime)
            for f in files[:max(0, len(files) - THUMB_KEEP)]:
                f.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


THUMBS = Thumbs()


# ---- 时间线：只有这里认剪辑页的内部格式 ----

def clip_kind(track_kind, clip):
    if track_kind == 'text':
        return 'text'
    if track_kind == 'audio':
        return 'audio'
    if clip.get('adjust'):
        return 'adjust'
    if clip.get('solid') and not clip.get('media'):
        return 'solid'
    media = str(clip.get('media') or '')
    ext = os.path.splitext(media)[1].lower()
    return 'image' if ext in IMAGE_EXT else 'audio' if ext in AUDIO_EXT else 'video'


def clip_name(kind, clip):
    if kind == 'text':
        return (text_or_none(clip.get('text'), 40) or '').replace('\n', ' ').strip()
    if kind == 'solid':
        return '纯色'
    if kind == 'adjust':
        return '调节'
    shot = text_or_none(clip.get('shot'), 200)
    if shot and kind != 'audio':
        return shot.strip()
    media = str(clip.get('media') or '')
    return Path(media.replace('\\', '/')).stem if media else ''


def track_order(tracks):
    """剪辑页时间线上从上到下的顺序（shell/cut/tracks.js 的 order）：文字轨倒着、非主画面轨倒着、主轨、音频轨照原样。"""
    text = [t for t in tracks if t.get('kind') == 'text'][::-1]
    video = [t for t in tracks if t.get('kind') == 'video' and not t.get('main')][::-1]
    main = [t for t in tracks if t.get('kind') == 'video' and t.get('main')]
    audio = [t for t in tracks if t.get('kind') == 'audio']
    return text + video + main + audio


def thumb_for(root, kind, clip, front=False, make=True):
    if kind not in ('video', 'image'):
        return None, False, None
    src = inside(root, clip.get('media'))
    if src is None:
        return None, False, None
    used = num(clip.get('duration')) * (num(clip.get('speed'), 1.0) or 1.0)
    at = 0.0 if kind == 'image' else num(clip.get('in')) if clip.get('freeze') else num(clip.get('in')) + max(0.0, used) / 2
    try:
        from plugins.post.masked import later, safe, sure
        if kind == 'image':
            return THUMBS.want(root, Path(root) / safe(root, src, at, .001, '手机缩略图')[0], at, True, front, make)
        film, at, names = sure(root, src, at, '手机缩略图')[0] or (src, at, [])   # 要解一帧才知道带不带码的，后台出图时再核，摘要不等它
        return THUMBS.want(root, Path(root) / film, at, False, front, make, '' if names else later(root, src, 0.))
    except (OSError, ValueError, ImportError):
        return None, False, None


def as_list(value):
    return value if isinstance(value, list) else []


def episode_summary(root, path, thumbs=True, keys=None, front=False, make=True):
    doc, problem = safe_json(path)
    out = dict(name=path.stem, file=rel_of(root, path), revision=None, updated_at=None, duration=0.0, width=None, height=None, fps=None,
               problem=problem, tracks=[])
    if doc is None:
        return out
    if doc.get('format') not in (None, 'creator-timeline'):
        out['problem'] = '这个文件不是时间线。'
        return out
    if num(doc.get('version'), 1) > 1:
        out['problem'] = '这一集是更新版本的软件存的，摘要可能不全。'
    out['name'] = text_or_none(doc.get('name'), 200) or path.stem
    out['revision'] = int(num(doc.get('revision'))) if doc.get('revision') is not None else None
    out['updated_at'] = text_or_none(doc.get('updated_at'), 64)
    canvas = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    out['width'] = int(num(canvas.get('width'))) or None
    out['height'] = int(num(canvas.get('height'))) or None
    out['fps'] = num(canvas.get('fps')) or None
    tracks = [t for t in as_list(doc.get('tracks')) if isinstance(t, dict) and t.get('kind') in ('video', 'audio', 'text')]
    end_all = 0.0
    for t in track_order(tracks):
        clips = []
        for c in as_list(t.get('clips')):
            if not isinstance(c, dict):
                continue
            start, dur = max(0.0, num(c.get('start'))), max(0.0, num(c.get('duration')))
            kind = clip_kind(t['kind'], c)
            thumb, pending, key = thumb_for(root, kind, c, front, make) if thumbs else (None, False, None)
            if key and keys is not None:
                keys.add(key)
            item = dict(id=text_or_none(c.get('id'), 64), kind=kind, name=clip_name(kind, c), start=round(start, 3), end=round(start + dur, 3),
                        duration=round(dur, 3), hidden=bool(c.get('hidden')), thumb=thumb, thumb_pending=pending)
            if kind == 'solid':
                color = str(c.get('solid'))
                item['color'] = color if re.fullmatch(r'#[0-9a-fA-F]{6}', color) else '#000000'
            clips.append(item)
            end_all = max(end_all, start + dur)
        clips.sort(key=lambda x: (x['start'], x['end']))
        out['tracks'].append(dict(id=text_or_none(t.get('id'), 64), name=text_or_none(t.get('name'), 200) or '', kind=t['kind'],
                                  main=bool(t.get('main')), hidden=bool(t.get('hidden')), muted=bool(t.get('muted')), clips=clips))
    out['duration'] = round(end_all, 3)
    return out


def timeline_summary(root, episode=None, wait=0.0, thumbs=True):
    root = Path(root)
    folder = root / '时间线'
    files = []
    if folder.is_dir() and not linked(folder):
        files = sorted((p for p in folder.glob('*.json') if p.is_file() and not linked(p) and not p.name.startswith('.')), key=lambda p: natural(p.stem))
    if episode is not None:
        files = [p for p in files if p.stem == str(episode)]
        if not files:
            raise NotFound(f'没有「{str(episode)[:60]}」这一集。')
    # 点名的那一集排到队首；一次要全部集时只给最近改过的那一集排缩略图（主机内存紧），别的集只给已经出好的
    keys, front = set(), episode is not None
    busy = max(files, key=lambda p: (mtime(p) or 0, natural(p.stem))) if files else None
    episodes = [episode_summary(root, p, thumbs, keys, front, p == busy) for p in files]
    if num(wait) > 0 and keys:
        THUMBS.wait(keys, num(wait))
        episodes = [episode_summary(root, p, thumbs, make=False) for p in files]
    pending = sum(1 for e in episodes for t in e['tracks'] for c in t['clips'] if c['thumb_pending'])
    return dict(ok=True, format=TIMELINE_FORMAT, version=VERSION, generated_at=now_iso(), thumbs_pending=pending, episodes=episodes)


# ---- 白模：只有这里认 previs 的内部格式；不出图，只指向 previs 已经出好的 ----

def scene_summary(root, path):
    doc, problem = safe_json(path)
    name = path.stem
    out = dict(name=name, file=rel_of(root, path), rev=None, updated_at=None, fps=None, aspect=None, duration=0.0, problem=problem,
               contact_sheet=None, preview=None, shots=[])
    made = root / '白模' / '出图' / name
    scene_time = mtime(path) or 0
    sheet = inside(root, f'白模/出图/{name}/联系表.png')
    out['contact_sheet'] = rel_of(root, sheet) if sheet else None
    films = []
    if made.is_dir() and not linked(made):
        for p in made.glob('*_v*.mp4'):   # 整场小片：预演_vN（裸 film）、<项目>_<场景>_vN（quick、--timeline、--update）、<--name>_vN；单镜试片不算
            m = re.fullmatch(r'(.+)_v(\d{1,8})\.mp4', p.name)
            if m and not re.fullmatch(r'镜\d+_试片', m.group(1)) and inside(root, rel_of(root, p)):
                films.append((mtime(p) or 0, int(m.group(2)), p))
    if films:
        t, v, p = max(films)   # 最后出的那一版
        out['preview'] = dict(file=rel_of(root, p), version=v, stale=t < scene_time)
    if doc is None:
        return out
    if doc.get('format') not in (None, 'creator-previs'):
        out['problem'] = '这个文件不是白模场景。'
        return out
    if num(doc.get('version'), 1) > 1:
        out['problem'] = '这一场是更新版本的软件存的，清单可能不全。'
    out['rev'] = int(num(doc.get('rev'))) if doc.get('rev') is not None else None
    out['updated_at'] = text_or_none(doc.get('updated_at'), 64)
    out['fps'] = num(doc.get('fps'), 24) or 24
    out['aspect'] = text_or_none(doc.get('aspect'), 16) or '16:9'
    at = 0.0
    for i, s in enumerate([s for s in as_list(doc.get('shots')) if isinstance(s, dict)][:200]):
        dur = max(0.0, num(s.get('duration')))
        img = inside(root, f'白模/出图/{name}/镜{i + 1}.png')
        out['shots'].append(dict(index=i + 1, id=text_or_none(s.get('id'), 64), name=text_or_none(s.get('name'), 200) or f'镜{i + 1}',
                                 start=round(at, 3), end=round(at + dur, 3), duration=round(dur, 3), note=text_or_none(s.get('note'), 500),
                                 image=rel_of(root, img) if img else None, image_stale=bool(img) and (mtime(img) or 0) < scene_time))
        at += dur
    out['duration'] = round(at, 3)
    return out


def previs_summary(root):
    root = Path(root)
    folder = root / '白模'
    files = []
    if folder.is_dir() and not linked(folder):
        files = sorted((p for p in folder.glob('*.json') if p.is_file() and not linked(p) and not p.name.startswith('.')), key=lambda p: natural(p.stem))
    return dict(ok=True, format=PREVIS_FORMAT, version=VERSION, generated_at=now_iso(), scenes=[scene_summary(root, p) for p in files])
