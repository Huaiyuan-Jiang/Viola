"""nleout：把项目里的一条时间线出成别的剪辑软件能导入的交换文件。

  nleout 集名 [--to 文件夹] [--only otio|fcpxml]
出两份：集名.otio（OpenTimelineIO，Premiere 新版和达芬奇 18.5 起都能导入）和 集名.fcpxml（FCPXML 1.10，Final Cut Pro 和达芬奇都能导入），
另附 怎么打开.txt，文字轨各出一份 srt。素材写成本机的完整路径（file:///…），不复制；换电脑以后在剪辑软件里重新链接。
写完自己读回来核一遍：每个片段在第几帧开始、多长、从素材第几帧起，和时间线一样。
"""
import argparse
import json
import math
import os
import re
import stat
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote

from .mended import ONLY_THESE, RAW_HERE, Held, Swap, mended, noted

IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff'}
VIDEO_EXTS = {'.mp4', '.mov', '.mkv', '.avi', '.webm', '.ts', '.m4v', '.flv', '.wmv', '.mpg', '.mpeg', '.mxf'}
KEEP_DOC = '怎么打开.txt'
MAX_SEC = 7 * 24 * 3600   # a time past a week is no timeline's: said, never turned into a number too big for a frame
NOT_XML = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')   # what XML 1.0 cannot hold in a name or a marker
FCPXML_VERSION = '1.10'
HELP = ('nleout 集名 [--to 文件夹] [--only otio|fcpxml] [--keep-raw "一句原因"]：把 时间线/集名.json 出成 集名.otio（Premiere、达芬奇导入）和 集名.fcpxml（Final Cut Pro、达芬奇导入），'
        '默认放 导出/剪辑软件工程/集名/。要 Premiere 老版本用的 FCP7 XML 和素材打包，用 deliver pr。')


class Bad(Exception):
    pass


# ---- 项目里的路径：不出项目、不经链接、不碰 .creator（scratch 除外） --------------------------------------------------------------------
def _is_link(path):
    try:
        info = Path(path).lstat()
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    tag = getattr(info, 'st_reparse_tag', None)
    return tag in (0xA0000003, 0xA000000C) if tag is not None else bool(getattr(info, 'st_file_attributes', 0) & 0x400)


def inside(work, rel, must=True, what='文件', folder=False):
    raw = str(rel or '').replace('\\', '/').strip()
    parts = [p for p in raw.split('/') if p not in ('', '.')]
    if not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts or ':' in raw or '\0' in raw:
        raise Bad(f'{what}要写项目文件夹里的相对路径，你写的是 {rel!r}。项目外面的东西请先放进项目。')
    root = Path(work).resolve()
    path = root.joinpath(*parts)
    step = root
    for part in parts:
        step = step / part
        if _is_link(step):
            raise Bad(f'{"/".join(parts)} 经过符号链接或目录联接，请放真实文件或普通文件夹。')
    full = path.resolve()
    if full != root and root not in full.parents:
        raise Bad(f'{"/".join(parts)} 指到了项目文件夹外面。')
    rel_parts = full.relative_to(root).parts
    if rel_parts and rel_parts[0].lower() == '.creator' and not (len(rel_parts) > 1 and rel_parts[1].lower() == 'scratch'):
        raise Bad(f'{"/".join(parts)} 在 .creator 里，是软件自己的内部文件，不读也不写。')
    if must and not (full.is_dir() if folder else full.is_file()):
        raise Bad(f'项目里找不到{"文件夹" if folder else "文件"} {"/".join(parts)}。')
    return '/'.join(parts), full


def safe_name(name):
    out = ''.join('_' if ch in '\\/:*?"<>|' or ord(ch) < 32 else ch for ch in str(name)).strip(' .')
    return out or '未命名'


def load(work, given):
    text = str(given or '').strip()
    if text and '/' not in text and '\\' not in text and not text.lower().endswith('.json') and (Path(work) / '时间线' / f'{text}.json').is_file():
        text = f'时间线/{text}.json'
    norm, path = inside(work, text, what='时间线文件')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError) as error:
        raise Bad(f'时间线 {norm} 读不出来或不是 JSON：{error}。')
    if not isinstance(data, dict) or data.get('format') != 'creator-timeline' or not isinstance(data.get('tracks'), list):
        raise Bad(f'{norm} 不是软件的时间线文件（format 要写 creator-timeline，要有 tracks）。')
    canvas = data.get('canvas')
    if not isinstance(canvas, dict) or not all(isinstance(canvas.get(k), (int, float)) and not isinstance(canvas[k], bool) and math.isfinite(canvas[k]) and canvas[k] > 0
                                               for k in ('width', 'height', 'fps')) or not all(1 <= canvas[k] <= 16384 for k in ('width', 'height')):
        raise Bad(f'{norm} 的 canvas 里要有 width、height、fps 三个正数（宽高在 1 到 16384 之间，不能写 true、false）。')
    return norm, path.stem, data


# ---- 时间：一律按帧，帧率分 NTSC（23.976 这类）和整数 -----------------------------------------------------------------------------------
def rate_of(fps):
    """画布帧率 -> (每帧多长的分数秒, OTIO 用的帧率数)。"""
    fps = float(fps)
    for tb in (24, 30, 48, 60, 120):
        if abs(fps - tb * 1000 / 1001) < 0.01:
            return Fraction(1001, tb * 1000), tb * 1000 / 1001
    if fps > 240 or abs(fps - round(fps)) > 0.001:
        raise Bad(f'帧率 {fps} 不是整数帧，也不是 23.976、29.97 这种常见的分数帧，交换文件表示不了。把画布帧率改成 24、25、30 之类再出。')
    return Fraction(1, int(round(fps))), float(round(fps))


def finite(value, default=0.0):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


class Plan:
    """时间线读成按帧的片段：每条画面、声音轨一条或几条（同一条轨上叠着的片段挪到紧跟着的新轨上），每段 (起点帧, 长度帧, 素材入点帧)。"""

    def __init__(self, work, data):
        self.work, self.data = work, data
        cv = data['canvas']
        self.w, self.h = int(cv['width']), int(cv['height'])
        self.frame, self.fps = rate_of(cv['fps'])
        self.media, self.dropped, self.missing, self.srts = {}, {}, [], []
        self.lost = {'otio': {}, 'fcpxml': {}}   # 只有某一种文件没写的：{格式: {什么: 处数}}
        self.carried = {}                          # 写进去了、但要提醒的：什么 -> 处数
        self.tracks = []   # [{kind, name, enabled, clips: [{start, dur, src_in, media, name, enabled, volume}]}]
        self.read()

    def F(self, sec):
        sec = finite(sec)
        if abs(sec) > MAX_SEC:
            raise Bad(f'时间线里有一个时间写成了 {sec:g} 秒，超过一周，不像真的时间。先把时间线里这个数改对再出。')
        return int(round(sec / float(self.frame)))

    def drop(self, what, only=None):
        for table in ([self.dropped] if only is None else [self.lost[only]]):
            table[what] = table.get(what, 0) + 1

    def carry(self, what):
        self.carried[what] = self.carried.get(what, 0) + 1

    def asset(self, rel):
        if rel in self.media:
            return self.media[rel]
        ext = Path(rel).suffix.lower()
        meta = (self.data.get('media') or {}).get(rel) if isinstance(self.data.get('media'), dict) else None
        meta = meta if isinstance(meta, dict) else {}
        kind = meta.get('kind') if meta.get('kind') in ('video', 'audio', 'image') else 'video' if ext in VIDEO_EXTS else 'image' if ext in IMAGE_EXTS else 'audio'
        try:
            _, path = inside(self.work, rel, what='素材')
        except Bad:
            path = None
            self.missing.append(rel)
        info = dict(rel=rel, path=path, kind=kind, name=Path(rel).name, frames=self.F(meta.get('duration') or 0),
                    has_audio=bool(meta.get('has_audio', kind != 'image')) and kind != 'image', w=int(finite(meta.get('width'), 0)) or self.w,
                    h=int(finite(meta.get('height'), 0)) or self.h, id=f'r{len(self.media) + 3}')
        self.media[rel] = info
        return info

    NOT_CARRIED = (('reverse', '倒放'), ('transition', '转场'), ('effects', '画面特效'), ('blur', '模糊'), ('crop', '裁剪'), ('flip_h', '镜像'), ('flip_v', '镜像'), ('x', '位置'), ('y', '位置'),
                   ('rotation', '旋转'), ('fade_in', '声音淡入淡出'), ('fade_out', '声音淡入淡出'), ('alpha_in', '画面渐显渐隐'), ('alpha_out', '画面渐显渐隐'),
                   ('brightness', '调色'), ('contrast', '调色'), ('saturation', '调色'), ('blend', '混合模式'), ('mask', '蒙版'), ('adjust', '调节片段'),
                   ('temperature', '调色'), ('tint', '调色'), ('light', '调色'), ('highlights', '调色'), ('shadows', '调色'), ('fade', '调色'), ('sharpen', '调色'),
                   ('vignette', '调色'), ('grain', '调色'), ('hsl', '调色'), ('curves', '调色'), ('wheels', '调色'), ('lut', '调色'))

    def note(self, c, kind):
        """没写进交换文件的东西记在这里。变速两种文件都写；不透明度、缩放和音量、不透明度、缩放的关键帧只有 FCPXML 写（OTIO 没有对应的标准写法）。"""
        speed = self.speed_of(c)
        if abs(speed - 1) > 1e-9:
            self.carry('变速（OTIO 写成 LinearTimeWarp，FCPXML 写成 timeMap）')
        for k, label in self.NOT_CARRIED:
            if c.get(k) not in (None, 0, 0.0, False, '', 'none', {}, []) and not (k in ('x', 'y', 'rotation') and c.get(k) == 0):
                self.drop(label)
        for k, label in (('opacity', '不透明度'), ('scale', '缩放')):
            if c.get(k) not in (None, 1, 1.0):
                self.drop(label, 'otio')
        keys = c.get('keys') if isinstance(c.get('keys'), dict) else {}
        for prop, raw in keys.items():
            if not raw:
                continue
            if prop in KEY_PROPS and kind != 'audio' or prop == 'volume':
                self.drop({'volume': '音量关键帧', 'opacity': '不透明度关键帧', 'scale': '缩放关键帧'}[prop], 'otio')
                if abs(speed - 1) > 1e-9:
                    self.drop('变速片段上的关键帧（变速和关键帧叠在一起时间对不准，没写）', 'fcpxml')
            else:
                self.drop({'x': '位置关键帧', 'y': '位置关键帧', 'rotation': '旋转关键帧'}.get(prop, f'关键帧（{prop}）'))
        if c.get('keep_pitch') is False and abs(speed - 1) > 1e-9:
            self.drop('变速时跟着变调（keep_pitch=false）')

    @staticmethod
    def speed_of(c):
        v = finite(c.get('speed'), 1.0)
        return min(10.0, max(0.1, v)) if v else 1.0

    def read(self):
        for tr in [t for t in self.data['tracks'] if isinstance(t, dict)]:
            kind, clips = tr.get('kind'), [c for c in tr.get('clips') or [] if isinstance(c, dict)]
            if kind == 'text':
                rows = [(finite(c.get('start')), finite(c.get('duration')), str(c.get('text'))) for c in clips if str(c.get('text') or '').strip() and not c.get('hidden')]
                if rows:
                    self.srts.append((str(tr.get('name') or '字幕'), rows))
                continue
            if kind not in ('video', 'audio'):
                continue
            lanes = []   # 每条子轨上最后一段的结尾帧
            enabled = not ((tr.get('hidden') and kind == 'video') or (tr.get('muted') and kind == 'audio'))
            for c in sorted(clips, key=lambda c: finite(c.get('start'))):
                if c.get('solid'):
                    self.drop('纯色片段（没有素材，跳过了）')
                    continue
                if c.get('adjust') not in (None, {}, False, 0):
                    self.drop('调节片段（一段时间里下面所有画面一起调色，没有素材，交换文件里没有对应的调节图层）')
                    continue
                if not isinstance(c.get('media'), str) or not c['media']:
                    continue
                start, dur = self.F(c.get('start')), self.F(finite(c.get('start')) + finite(c.get('duration'))) - self.F(c.get('start'))
                if dur <= 0 or start < 0:
                    self.drop('短于一帧或从负数时间开始的片段（跳过了）')
                    continue
                self.note(c, kind)
                info = self.asset(c['media'])
                if kind == 'video' and info['kind'] == 'audio':
                    raise Bad(f'画面轨「{tr.get("name", "")}」里放了音频文件 {c["media"]}，时间线有问题，先修好再出。')
                lane = next((i for i, end in enumerate(lanes) if end <= start), None)
                if lane is None:
                    lanes.append(0)
                    lane = len(lanes) - 1
                    if lane:
                        self.drop('同一条轨上叠着的片段（挪到了紧跟着的新轨上）')
                    self.tracks.append(dict(kind=kind, name=str(tr.get('name') or ('画面' if kind == 'video' else '声音')) + (f' {lane + 1}' if lane else ''),
                                            enabled=enabled, clips=[], src=id(tr), lane=lane))
                lanes[lane] = start + dur
                target = next(t for t in self.tracks if t['src'] == id(tr) and t['lane'] == lane)
                target['clips'].append(dict(start=start, dur=dur, src_in=0 if info['kind'] == 'image' else self.F(c.get('in') or 0), media=info, name=info['name'],
                                            enabled=not c.get('hidden'), volume=finite(c.get('volume'), 1.0) if c.get('volume') is not None else 1.0,
                                            speed=Fraction(self.speed_of(c)).limit_denominator(1000), keys=c.get('keys') if isinstance(c.get('keys'), dict) else {},
                                            opacity=min(1.0, max(0.0, finite(c.get('opacity'), 1.0))), scale=min(20.0, max(0.01, finite(c.get('scale'), 1.0)))))
        for t in self.tracks:
            t.pop('src')
        self.total = max((c['start'] + c['dur'] for t in self.tracks for c in t['clips']), default=0)
        self.markers = [(self.F(m['t']), str(m.get('label') or '')) for m in self.data.get('markers') or []
                        if isinstance(m, dict) and isinstance(m.get('t'), (int, float)) and 0 <= finite(m['t'], -1)]

    def url(self, info):
        return Path(info['path']).resolve().as_uri() if info['path'] is not None else 'file:///' + quote(info['rel'])


# ---- 关键帧：和 shell/cut/model.js 同一套曲线（六种内置加 bezier:a:b），烘成 FCPXML 能写的点 -----------------------------------------------
CURVES = ('linear', 'in', 'out', 'in_out', 'power_up', 'power_down')
BEZIER = re.compile(r'^bezier:(0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?):(0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?)$')
KEY_PROPS = ('volume', 'opacity', 'scale')   # 交换文件里有对应写法、单位也对得上的三样；位置、转角在 FCPXML 里的单位没核对，不写


def ease(name, p):
    p = min(1.0, max(0.0, p))
    if name == 'in':
        return p ** 3
    if name == 'out':
        return 1 - (1 - p) ** 3
    if name == 'in_out':
        return 4 * p ** 3 if p < 0.5 else 1 - 4 * (1 - p) ** 3
    if name == 'power_up':
        return math.sin(math.pi * p / 2)
    if name == 'power_down':
        return 1 - math.cos(math.pi * p / 2)
    m = BEZIER.match(name) if isinstance(name, str) else None
    if m:
        a, b = float(m[1]), float(m[2])
        return p * (3 * (1 - p) * ((1 - p) * a + p * b) + p * p)
    return p


def part(name, p0, p1, s):
    s = min(1.0, max(0.0, s))
    if name == 'linear':
        return s
    e0, e1 = ease(name, p0), ease(name, p1)
    return (ease(name, p0 + (p1 - p0) * s) - e0) / (e1 - e0) if e1 - e0 > 1e-12 else s


def clean_keys(raw):
    """[[秒, 值, 曲线, p0, p1], ...] 读成排好的 [(秒, 值, 曲线, p0, p1)]；写坏的关键帧不要。"""
    out = []
    for e in raw if isinstance(raw, list) else []:
        if not isinstance(e, (list, tuple)) or len(e) not in (2, 3, 5):
            continue
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in e[:2]):
            continue
        name = e[2] if len(e) >= 3 else 'linear'
        if name not in CURVES and not (isinstance(name, str) and BEZIER.match(name)):
            continue
        p0, p1 = (e[3], e[4]) if len(e) == 5 and all(isinstance(x, (int, float)) for x in e[3:]) and 0 <= e[3] < e[4] <= 1 else (0.0, 1.0)
        out.append((float(e[0]), float(e[1]), name, float(p0), float(p1)))
    return sorted(out, key=lambda k: k[0])


def key_value(keys, u, prop):
    if u <= keys[0][0]:
        return keys[0][1]
    if u >= keys[-1][0]:
        return keys[-1][1]
    i = next(i for i in range(1, len(keys)) if keys[i][0] >= u)
    a, b = keys[i - 1], keys[i]
    if b[0] - a[0] <= 1e-9:
        return b[1]
    p = part(a[2], a[3], a[4], (u - a[0]) / (b[0] - a[0]))
    if prop == 'volume' and a[2] in ('in', 'out', 'in_out'):   # 这几段在分贝上走，和剪辑页一样
        db = lambda v: 20 * math.log10(max(v, 0.001))   # noqa: E731
        return 10 ** ((db(a[1]) + (db(b[1]) - db(a[1])) * p) / 20)
    return a[1] + (b[1] - a[1]) * p


def baked(raw, prop, dur_frames, fps):
    """关键帧烘成 [(片段里的第几帧, 值)]：关键帧自己的点都留着，弯的那一段（曲线不是直线，音量落差大的）中间补点。"""
    keys = clean_keys(raw)
    if not keys:
        return []
    sec = lambda f: f / fps   # noqa: E731
    marks = {0, dur_frames}
    for k in keys:
        marks.add(min(dur_frames, max(0, int(round(k[0] * fps)))))
    frames = sorted(marks)
    out = set(frames)
    for a, b in zip(frames, frames[1:]):
        seg = next((k for k in reversed(keys) if k[0] <= sec(a) + 1e-9), keys[0])
        bend = seg[2] != 'linear' or (prop == 'volume' and abs(key_value(keys, sec(a), prop) - key_value(keys, sec(b), prop)) > 0.05)
        if bend and b - a > 1:
            n = min(8, b - a)
            out |= {a + round((b - a) * i / n) for i in range(1, n)}
    return [(f, key_value(keys, sec(f), prop)) for f in sorted(out)]


# ---- OTIO：OpenTimelineIO 的 JSON（Timeline.1、Stack.1、Track.1、Clip.2、Gap.1） ----------------------------------------------------------
def rt(value, rate):
    return {'OTIO_SCHEMA': 'RationalTime.1', 'rate': rate, 'value': float(value)}


def tr_(start, dur, rate):
    return {'OTIO_SCHEMA': 'TimeRange.1', 'start_time': rt(start, rate), 'duration': rt(dur, rate)}


def otio(plan, name):
    rate = plan.fps
    tracks = []
    for t in plan.tracks:
        children, at = [], 0
        for c in t['clips']:
            if c['start'] > at:
                children.append({'OTIO_SCHEMA': 'Gap.1', 'name': '', 'source_range': tr_(0, c['start'] - at, rate), 'effects': [], 'markers': [], 'enabled': True, 'metadata': {}})
            m = c['media']
            ref = {'OTIO_SCHEMA': 'ExternalReference.1', 'name': m['name'], 'target_url': plan.url(m), 'metadata': {},
                   'available_range': tr_(0, m['frames'], rate) if m['frames'] > 0 and m['kind'] != 'image' else None, 'available_image_bounds': None}
            info = {'media': m['rel']}
            if abs(c['volume'] - 1) > 1e-9:
                info['volume'] = c['volume']
            effects = []
            if c['speed'] != 1:
                # 片段在轨上占的长度（source_range 的 duration）仍是时间线上的长度，轨上的位置不会错；LinearTimeWarp 的 time_scalar 是变速倍数，
                # 用掉的素材长度是 duration × time_scalar。导入软件认不认这个特效没有在真软件里验过。
                effects.append({'OTIO_SCHEMA': 'LinearTimeWarp.1', 'name': '', 'effect_name': 'LinearTimeWarp', 'time_scalar': float(c['speed']), 'metadata': {}})
                info['speed'] = float(c['speed'])
                info['source_frames_used'] = float(c['dur'] * c['speed'])
            kept = {k: v for k, v in c['keys'].items() if k in KEY_PROPS and clean_keys(v)}
            if kept:   # OTIO 没有关键帧的标准写法：原样记在 metadata 里，导入软件不会照着动，要在软件里重新打
                info['keyframes_not_applied'] = kept
            if c['opacity'] != 1:
                info['opacity_not_applied'] = c['opacity']
            if c['scale'] != 1:
                info['scale_not_applied'] = c['scale']
            meta = {'creator_interface': info}
            children.append({'OTIO_SCHEMA': 'Clip.2', 'name': c['name'], 'source_range': tr_(c['src_in'], c['dur'], rate), 'effects': effects, 'markers': [],
                             'enabled': bool(c['enabled']), 'metadata': meta, 'media_references': {'DEFAULT_MEDIA': ref}, 'active_media_reference_key': 'DEFAULT_MEDIA'})
            at = c['start'] + c['dur']
        tracks.append({'OTIO_SCHEMA': 'Track.1', 'name': t['name'], 'kind': 'Video' if t['kind'] == 'video' else 'Audio', 'children': children,
                       'source_range': None, 'effects': [], 'markers': [], 'enabled': bool(t['enabled']), 'metadata': {}})
    tracks.sort(key=lambda t: t['kind'] != 'Video')   # 画面轨在前（下面的先），声音轨在后
    markers = [{'OTIO_SCHEMA': 'Marker.2', 'name': label, 'marked_range': tr_(f, 0, rate), 'color': 'RED', 'comment': '', 'metadata': {}} for f, label in plan.markers]
    doc = {'OTIO_SCHEMA': 'Timeline.1', 'name': name, 'global_start_time': None, 'metadata': {'creator_interface': {'width': plan.w, 'height': plan.h}},
           'tracks': {'OTIO_SCHEMA': 'Stack.1', 'name': 'tracks', 'children': tracks, 'source_range': None, 'effects': [], 'markers': markers, 'enabled': True, 'metadata': {}}}
    return json.dumps(doc, ensure_ascii=False, indent=2) + '\n'


# ---- FCPXML 1.10：第一条画面轨放主故事情节（空处补 gap），其余的轨接在它下面（lane 正数画面、负数声音） -------------------------------------
def ft(frames, frame):
    """帧数 -> FCPXML 的有理数时间，比如 1001/24000s、3s。"""
    v = Fraction(frames) * frame
    return f'{v.numerator}s' if v.denominator == 1 else f'{v.numerator}/{v.denominator}s'


def fcpxml(plan, name):
    frame = plan.frame
    root = ET.Element('fcpxml', version=FCPXML_VERSION)
    res = ET.SubElement(root, 'resources')
    ET.SubElement(res, 'format', id='r1', frameDuration=ft(1, frame), width=str(plan.w), height=str(plan.h), colorSpace='1-1-1 (Rec. 709)')
    ET.SubElement(res, 'format', id='r2', name='FFVideoFormatRateUndefined', width=str(plan.w), height=str(plan.h))   # 静帧图片
    for info in plan.media.values():
        attrs = dict(id=info['id'], name=info['name'], start='0s', duration='0s' if info['kind'] == 'image' else ft(max(info['frames'], 1), frame),
                     hasVideo='1' if info['kind'] != 'audio' else '0', hasAudio='1' if info['has_audio'] else '0')
        if info['kind'] != 'audio':
            attrs['format'] = 'r2' if info['kind'] == 'image' else 'r1'
        if info['has_audio']:
            attrs.update(audioSources='1', audioChannels='2', audioRate='48000')
        asset = ET.SubElement(res, 'asset', attrs)
        ET.SubElement(asset, 'media-rep', kind='original-media', src=plan.url(info))
    lib = ET.SubElement(root, 'library')
    seq = ET.SubElement(ET.SubElement(ET.SubElement(lib, 'event', name='小薇'), 'project', name=name), 'sequence',
                        format='r1', duration=ft(plan.total, frame), tcStart='0s', tcFormat='NDF', audioLayout='stereo', audioRate='48k')
    spine = ET.SubElement(seq, 'spine')
    videos = [t for t in plan.tracks if t['kind'] == 'video']
    main = videos[0] if videos else None
    items, at = [], 0   # 主故事情节：(起点帧, 长度帧, 节点, 节点自己的起点帧)
    for c in (main['clips'] if main else []):
        if c['start'] > at:
            g = ET.SubElement(spine, 'gap', name='空', offset=ft(at, frame), start='0s', duration=ft(c['start'] - at, frame))
            items.append((at, c['start'] - at, g, 0))
        node = clip_node(spine, c, frame, offset=c['start'], lane=None, enabled=main['enabled'], fps=plan.fps)
        items.append((c['start'], c['dur'], node, c['src_in']))
        at = c['start'] + c['dur']
    if plan.total > at:
        g = ET.SubElement(spine, 'gap', name='空', offset=ft(at, frame), start='0s', duration=ft(plan.total - at, frame))
        items.append((at, plan.total - at, g, 0))
    lanes = [t for t in plan.tracks if t is not main]
    up, down = 0, 0
    for t in lanes:
        if t['kind'] == 'video':
            up += 1
            lane = up
        else:
            down -= 1
            lane = down
        for c in t['clips']:
            at_, dur_, parent, own_start = next(i for i in items if i[0] <= c['start'] < i[0] + i[1])
            clip_node(parent, c, frame, offset=own_start + (c['start'] - at_), lane=lane, enabled=t['enabled'], fps=plan.fps)
    for f, label in plan.markers:
        found = next((i for i in items if i[0] <= f < i[0] + i[1]), None)
        if found:
            ET.SubElement(found[2], 'marker', start=ft(found[3] + f - found[0], frame), duration=ft(1, frame), value=label or '标记')
    for node in root.iter():   # names, markers, paths: a control character XML cannot hold is left out, never a file no editor opens
        node.attrib.update({k: NOT_XML.sub('', v) for k, v in node.attrib.items()})
        if node.text:
            node.text = NOT_XML.sub('', node.text)
    ET.indent(root, space='  ')
    return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + ET.tostring(root, encoding='unicode') + '\n'


def clip_node(parent, c, frame, offset, lane, enabled, fps):
    m = c['media']
    attrs = dict(ref=m['id'], name=c['name'], offset=ft(offset, frame), start=ft(c['src_in'], frame), duration=ft(c['dur'], frame))
    if lane is not None:
        attrs['lane'] = str(lane)
    if m['kind'] == 'video':   # a still keeps the sequence's format on the clip (its own, without a frame rate, stays on the asset)
        attrs['format'] = 'r1'
    if not (enabled and c['enabled']):
        attrs['enabled'] = '0'
    if lane is not None and lane < 0:   # on a sound track: only its sound, even from a video file
        attrs['audioRole'] = 'dialogue'
        if m['kind'] != 'audio':
            attrs['srcEnable'] = 'audio'
    node = ET.SubElement(parent, 'asset-clip', attrs)
    speed, keys_ok = c['speed'], c['speed'] == 1   # 变速的片段不写关键帧：两样叠在一起时间要换算，没法核对
    if speed != 1:   # timeMap：片段里第 time 秒放素材的第 value 秒（都从片段自己的开头算，start 管素材从哪里起）
        tm = ET.SubElement(node, 'timeMap')
        ET.SubElement(tm, 'timept', time='0s', value='0s', interp='linear')
        ET.SubElement(tm, 'timept', time=ft(c['dur'], frame), value=ft(c['dur'] * speed, frame), interp='linear')
    if m['kind'] != 'audio':
        sk = baked(c['keys'].get('scale'), 'scale', c['dur'], fps) if keys_ok else []
        if sk or abs(c['scale'] - 1) > 1e-9:
            tf = ET.SubElement(node, 'adjust-transform', **({} if sk else {'scale': f'{c["scale"]:.6g} {c["scale"]:.6g}'}))
            if sk:
                anim = ET.SubElement(ET.SubElement(tf, 'param', name='scale'), 'keyframeAnimation')
                for f, v in sk:
                    ET.SubElement(anim, 'keyframe', time=ft(c['src_in'] + f, frame), value=f'{v:.6g} {v:.6g}')
        ok = baked(c['keys'].get('opacity'), 'opacity', c['dur'], fps) if keys_ok else []
        if ok or abs(c['opacity'] - 1) > 1e-9:
            bl = ET.SubElement(node, 'adjust-blend', **({} if ok else {'amount': f'{c["opacity"]:.6g}'}))
            if ok:
                anim = ET.SubElement(ET.SubElement(bl, 'param', name='amount'), 'keyframeAnimation')
                for f, v in ok:
                    ET.SubElement(anim, 'keyframe', time=ft(c['src_in'] + f, frame), value=f'{min(1.0, max(0.0, v)):.6g}')
    vk = baked(c['keys'].get('volume'), 'volume', c['dur'], fps) if keys_ok and m['has_audio'] else []
    if m['has_audio'] and (vk or abs(c['volume'] - 1) > 1e-9):
        db = lambda g: -96.0 if g <= 0.0001 else 20 * math.log10(g)   # noqa: E731
        av = ET.SubElement(node, 'adjust-volume', **({} if vk else {'amount': f'{db(c["volume"]):.2f}dB'}))
        if vk:   # 打了关键帧的属性，片段上写的那个数就不用了（时间线格式里的约定）
            anim = ET.SubElement(ET.SubElement(av, 'param', name='amount'), 'keyframeAnimation')
            for f, v in vk:
                ET.SubElement(anim, 'keyframe', time=ft(c['src_in'] + f, frame), value=f'{db(v):.2f}dB')
    return node


# ---- 写完读回来核一遍（只用标准库；仓库外的验证用 OpenTimelineIO 和 FCPXML 的 DTD，见 README） ----------------------------------------
def check_otio(text, plan):
    doc = json.loads(text)
    got = []
    for t in doc['tracks']['children']:
        at = 0
        for ch in t['children']:
            d = round(ch['source_range']['duration']['value'])
            if ch['OTIO_SCHEMA'].startswith('Clip'):
                speed = next((e['time_scalar'] for e in ch['effects'] if e['OTIO_SCHEMA'].startswith('LinearTimeWarp')), 1.0)
                got.append((t['kind'][0].lower(), at, d, round(ch['source_range']['start_time']['value']), round(speed, 3)))
            at += d
    want = [(t['kind'][0], c['start'], c['dur'], c['src_in'], round(float(c['speed']), 3)) for t in plan.tracks for c in t['clips']]
    return [] if sorted(got) == sorted(want) else [f'OTIO 读回来的片段和时间线对不上（{len(got)} 段对 {len(want)} 段）']


def check_fcpxml(text, plan):
    root = ET.fromstring(text.split('\n', 2)[2])
    frame = plan.frame
    sec = lambda s: Fraction(s[:-1]) if s and s.endswith('s') else Fraction(0)  # noqa: E731

    def speed_of(node):   # timeMap 的两个点：素材走的秒数 / 片段里走的秒数
        pts = node.findall('timeMap/timept')
        return (sec(pts[-1].get('value')) - sec(pts[0].get('value'))) / (sec(pts[-1].get('time')) - sec(pts[0].get('time'))) if len(pts) >= 2 else Fraction(1)
    got = []
    for item in root.find('library/event/project/sequence/spine'):
        item_at, item_start = sec(item.get('offset')), sec(item.get('start'))
        if item.tag == 'asset-clip':   # the primary storyline: the first picture track
            got.append(('v', item_at, sec(item.get('duration')), item_start, speed_of(item)))
        for child in item.findall('asset-clip'):   # connected: a positive lane is picture, a negative one sound
            kind = 'a' if int(child.get('lane') or 0) < 0 else 'v'
            got.append((kind, item_at + sec(child.get('offset')) - item_start, sec(child.get('duration')), sec(child.get('start')), speed_of(child)))
    want = [(t['kind'][0], c['start'] * frame, c['dur'] * frame, c['src_in'] * frame, c['speed']) for t in plan.tracks for c in t['clips']]
    return [] if sorted(got) == sorted(want) else [f'FCPXML 读回来的片段和时间线对不上（{len(got)} 段对 {len(want)} 段）']


def srt(rows):
    def ts(s):
        ms = int(round(max(0.0, s) * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s2, ms = divmod(ms, 1000)
        return f'{h:02d}:{m:02d}:{s2:02d},{ms:03d}'
    return '\n'.join(f'{n}\n{ts(s)} --> {ts(s + d)}\n{t.strip()}\n' for n, (s, d, t) in enumerate(sorted(rows), 1))


def lost_lines(plan, files):
    """没带过去的，一项一行：[(说明, 处数)]。只列这次真出了的那几种文件里没写的。"""
    rows = dict(plan.dropped)
    for kind, ext in (('otio', '.otio'), ('fcpxml', '.fcpxml')):
        if any(f.endswith(ext) for f in files):
            for what, n in plan.lost[kind].items():
                rows[f'{what}（{ext} 里没写）' if len(files) > 1 else what] = n
    return list(rows.items())


def last_time(dest, stem, files):
    """这次没重导的那种格式，上次的说明里写了什么：[(文件名, 它那一节, 里面没处理过的那几秒)]，和上次列的、只该拷过去的那些文件。它还在文件夹里，提示不能跟着没了。"""
    left = [f'{stem}{ext}' for ext in ('.otio', '.fcpxml') if f'{stem}{ext}' not in files and (dest / f'{stem}{ext}').is_file()]
    try:
        text = (dest / KEEP_DOC).read_text(encoding='utf-8') if left else ''
    except (OSError, ValueError):
        text = ''
    if RAW_HERE not in text and ONLY_THESE not in text:   # 上次那份没有要提醒的：说明照旧只写这次导的
        return [], []
    blocks = [b.splitlines() for b in text.replace('\r\n', '\n').split('\n\n')]
    raw = next((b for b in blocks if b and b[0] == RAW_HERE), [])
    out = []
    for name in left:
        mine = next((b for b in blocks if b and b[0].startswith(name + '（')), [])
        own = next((b[1:] for b in blocks if b and b[0] == f'{name}：{RAW_HERE}'), None)
        if mine:
            out.append((name, mine, own if own is not None else raw[1:]))
    return out, [x[2:] for b in blocks if any(ONLY_THESE in y for y in b) for x in b if x.startswith('- ')]


def howto(stem, files, plan, swap=None, before=((), ())):
    others, past = before
    only = list(dict.fromkeys([*(swap.files() if swap else []), *past]))
    if only and past and swap and not swap.files():
        only += [f for f in dict.fromkeys(c['media']['rel'] for t in plan.tracks for c in t['clips']) if f not in only]
    lines = [f'「{stem}」给别的剪辑软件的交换文件', '']
    if f'{stem}.otio' in files:
        lines += [f'{stem}.otio（OpenTimelineIO）：',
                  '- Premiere Pro：文件，导入，选这个文件（要支持 OTIO 的版本）。',
                  '- 达芬奇（18.5 起）：文件，导入，时间线，选这个文件。', '']
    if f'{stem}.fcpxml' in files:
        lines += [f'{stem}.fcpxml（FCPXML {FCPXML_VERSION}）：',
                  '- Final Cut Pro：文件，导入，XML，选这个文件。第一条画面轨在主故事情节里，其余的轨是接在它下面的片段。',
                  '- 达芬奇：文件，导入，时间线，选这个文件。', '']
    for _, section, _ in others:
        lines += [*section, '']
    mine = swap.written() if swap else []
    if mine and others:   # 两份是分两次导的：各写各的，说清是哪一份
        mine = [f'{"、".join(files)}：{mine[0]}', *mine[1:]]
    lines += mine
    for name, _, rows in others:
        lines += [f'{name}：{RAW_HERE}', *rows, ''] if rows else []
    lines += [*(['素材写的是这台电脑上的完整路径，没有复制。' + ONLY_THESE, *(f'- {f}' for f in only), ''] if only else
                ['素材写的是这台电脑上的完整路径，没有复制。换一台电脑打开时，剪辑软件会说素材离线，把项目里的素材文件夹一起拷过去，再在软件里重新链接。']),
              '要 Premiere 老版本也能打开的 FCP7 XML、素材打包在一起，用 deliver pr。', '']
    if plan.srts:
        lines += ['文字轨没有写进这两份文件，每条文字轨另出了一份 srt，在剪辑软件里按字幕导入。', '']
    rows = lost_lines(plan, files)
    if rows:
        lines += ['没带过去的（交换文件里没写）：'] + [f'- {k}：{v} 处' for k, v in rows] + ['']
    if plan.carried:
        lines += ['带过去了、但要留意的：'] + [f'- {k}：{v} 处' for k, v in plan.carried.items()] + [
            '  变速：.otio 里片段在轨上的长度是时间线上的长度，素材用掉多少 = 长度 × 倍数；.fcpxml 用 timeMap 写。导入软件认不认、算得对不对，还没有在真软件里核过，第一次打开请看一眼变速的片段。', '']
    if any(c['keys'] for t in plan.tracks for c in t['clips']):
        lines += ['关键帧：.fcpxml 写了音量、不透明度、缩放的关键帧（弯的曲线烘成了更密的直线点，变速的片段除外）；.otio 没有关键帧的标准写法，原样记在片段 metadata 的 keyframes_not_applied 里，导入后不会自己动。位置和转角的关键帧两种文件都没写。', '']
    lines += ['这两份文件的片段位置、长度、入点和变速，写完在内存里读回来核过；变速和关键帧还没有在真的 Premiere、达芬奇、Final Cut Pro 里打开验证过。第一次打开时看一眼片段位置和变速对不对得上。']
    return '\n'.join(lines) + '\n'


def build(work, given, to=None, only=None, why=''):
    norm, stem, data = load(work, given)
    name = str(data.get('name') or stem)
    try:   # 选过「用这一版」的几段换成处理好的画面；换不上的先退一次
        swap = mended(work, data, stem, 'nle', why)
        data = swap.doc
    except Held as e:
        raise Bad(str(e)) from None
    plan = Plan(work, data)
    if not any(t['clips'] for t in plan.tracks):
        raise Bad(f'{norm} 里没有能导出的片段（画面轨和声音轨上没有带素材的片段）。')
    rel_dir, dest = inside(work, to or f'导出/剪辑软件工程/{safe_name(stem)}', must=False, what='输出位置')
    if dest.exists() and not dest.is_dir():
        raise Bad(f'{rel_dir} 已经是一个文件了，输出要是一个文件夹。换个 --to。')
    outputs = {}
    if only in (None, 'otio'):
        outputs[f'{safe_name(stem)}.otio'] = (otio(plan, name), check_otio)
    if only in (None, 'fcpxml'):
        outputs[f'{safe_name(stem)}.fcpxml'] = (fcpxml(plan, name), check_fcpxml)
    problems = [p for fn, (text, check) in outputs.items() for p in check(text, plan)]
    if problems:
        raise Bad('写出来的文件自检没过，没有落盘：' + '；'.join(problems))
    dest.mkdir(parents=True, exist_ok=True)
    for fn, (text, _) in outputs.items():
        (dest / fn).write_bytes(text.encode('utf-8'))
    srts = []
    for tname, rows in plan.srts:
        fn = f'{safe_name(stem)}_{safe_name(tname)}.srt'
        n = 2
        while fn in srts:   # two text tracks with one name: each keeps a file of its own
            fn = f'{safe_name(stem)}_{safe_name(tname)}_{n}.srt'
            n += 1
        (dest / fn).write_bytes(srt(rows).encode('utf-8'))
        srts.append(fn)
    (dest / KEEP_DOC).write_bytes(howto(safe_name(stem), list(outputs), plan, swap, last_time(dest, safe_name(stem), outputs)).encode('utf-8'))
    noted(work, stem, rel_dir, 'nle', swap, list(outputs))
    n = sum(len(t['clips']) for t in plan.tracks)
    text = (f'已出 {rel_dir}：{"、".join(outputs)}{"、" + "、".join(srts) if srts else ""}、{KEEP_DOC}。{plan.w}×{plan.h}，{plan.fps:g} 帧，'
            f'共 {plan.total} 帧，画面轨和声音轨 {len(plan.tracks)} 条、片段 {n} 段。自检过了：读回来每段的起点、长度、素材入点都和时间线一样。')
    text += ''.join('\n' + s for s in swap.said())
    if plan.missing:
        text += f'\n有 {len(set(plan.missing))} 个素材在项目里没找到，按名字留了位置，打开后会显示离线：{"、".join(sorted(set(plan.missing))[:6])}。'
    rows = lost_lines(plan, list(outputs))
    if rows:
        text += '\n没带过去的：' + '；'.join(f'{k} {v} 处' for k, v in rows) + '。'
    if plan.carried:
        text += '\n带过去了：' + '；'.join(f'{k} {v} 处' for k, v in plan.carried.items()) + '。变速的写法没在真软件里核过，第一次打开请看一眼变速的片段。'
    text += '\n还没有在真的 Premiere、达芬奇、Final Cut Pro 里打开过。'
    return text


class Parser(argparse.ArgumentParser):
    def error(self, message):   # argparse 的英文报错换成一句人话
        m = re.search(r'unrecognized arguments: (.*)', message) or re.search(r'argument (\S+): (?:invalid choice|expected one argument)', message)
        raise Bad(f'不认识 {m[1].strip() if m else "这种写法"}。{HELP}')


def parser():
    p = Parser(prog='nleout', add_help=False)
    p.add_argument('episode')
    p.add_argument('--to')
    p.add_argument('--only', choices=('otio', 'fcpxml'))
    p.add_argument('--keep-raw', default='')   # 有几秒换不上处理过的画面，看过没问题：写一句原因照导，和 cut export 的同一个
    return p


def run(args, ctx):
    args = list(args or [])
    if not args or args[0] in ('-h', '--help', 'help'):
        return HELP, 0 if args else 2
    try:
        o = parser().parse_args(args)
        return build(ctx['work'], o.episode, o.to, o.only, o.keep_raw), 0
    except Bad as why:
        return str(why), 1
