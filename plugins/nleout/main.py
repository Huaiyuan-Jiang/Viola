"""nleout：把项目里的一条时间线出成别的剪辑软件能导入的交换文件。

  nleout 集名 [--to 文件夹] [--only otio|fcpxml]
出两份：集名.otio（OpenTimelineIO，Premiere 新版和达芬奇 18.5 起都能导入）和 集名.fcpxml（FCPXML 1.10，Final Cut Pro 和达芬奇都能导入），
另附 怎么打开.txt，文字轨各出一份 srt。素材写成本机的完整路径（file:///…），不复制；换电脑以后在剪辑软件里重新链接。
写完自己读回来核一遍：每个片段在第几帧开始、多长、从素材第几帧起，和时间线一样。
"""
import argparse
import hashlib
import json
import math
import os
import re
import stat
import sys
import time
import xml.etree.ElementTree as ET
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote

from .new_files import candidates, publish, save_new
from .temp_folder import TempFolder
from .mended import ONLY_THESE, RAW_HERE, Held, Swap, mended, named, noted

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
        self.unseen = []   # 整条藏起来的文字轨：多半是内部备注，不带进要交出去的文件，只在回话里点名
        self.lost = {'otio': {}, 'fcpxml': {}}   # 只有某一种文件没写的：{格式: {什么: 处数}}
        self.tracks = []   # [{kind, name, enabled, clips: [{start, dur, src_in, media, name, enabled, volume}]}]
        self.details = {}
        self.read()

    def F(self, sec):
        sec = finite(sec)
        if abs(sec) > MAX_SEC:
            raise Bad(f'时间线里有一个时间写成了 {sec:g} 秒，超过一周，不像真的时间。先把时间线里这个数改对再出。')
        return int(round(sec / float(self.frame)))

    def drop(self, what, only=None, recorded=False):
        self.details.setdefault((only, what, 'record' if recorded else 'redo'), set()).add(self.where)
        for table in ([self.dropped] if only is None else [self.lost[only]]):
            table[what] = table.get(what, 0) + 1

    def carry(self, what, only=None):
        self.details.setdefault((only, what, 'check'), set()).add(self.where)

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

    NOT_CARRIED = (('reverse', '倒放'), ('grade', '调色'), ('effects', '画面特效'), ('blur', '模糊'), ('crop', '裁剪'), ('flip_h', '镜像'), ('flip_v', '镜像'), ('x', '位置'), ('y', '位置'),
                   ('rotation', '旋转'),
                   ('brightness', '调色'), ('contrast', '调色'), ('saturation', '调色'), ('blend', '混合模式'), ('mask', '蒙版'), ('adjust', '调节片段'),
                   ('temperature', '调色'), ('tint', '调色'), ('light', '调色'), ('highlights', '调色'), ('shadows', '调色'), ('fade', '调色'), ('sharpen', '调色'),
                   ('vignette', '调色'), ('grain', '调色'), ('hsl', '调色'), ('curves', '调色'), ('wheels', '调色'), ('lut', '调色'))

    def note(self, c, kind):
        """没写进交换文件的东西记在这里。变速两种文件都写；不透明度、缩放和音量、不透明度、缩放的关键帧只有 FCPXML 写（OTIO 没有对应的标准写法）。"""
        speed = self.speed_of(c)
        if abs(speed - 1) > 1e-9:
            self.carry(f'变速 {speed:g} 倍（LinearTimeWarp）', 'otio')
            self.carry(f'变速 {speed:g} 倍（timeMap）', 'fcpxml')
        if c.get('pitch'):
            self.drop(f'音调调整（{c["pitch"]} 个半音）')
        if c.get('freeze') and kind == 'video' and self.asset(c['media'])['kind'] == 'video':
            self.drop('视频定格')
        seen = set()
        for k, label in self.NOT_CARRIED:
            if c.get(k) not in (None, 0, 0.0, False, '', 'none', {}, []) and label not in seen:
                self.drop(label, recorded=k in ('x', 'y', 'rotation'))
                seen.add(label)
        for k, label in (('opacity', '不透明度'), ('scale', '缩放'), ('volume', '音量')):
            if c.get(k) not in (None, 1, 1.0):
                self.drop(label, 'otio', recorded=True)
        keys = c.get('keys') if isinstance(c.get('keys'), dict) else {}
        for prop, raw in keys.items():
            if not raw:
                continue
            if prop in KEY_PROPS and kind != 'audio' or prop == 'volume':
                label = {'volume': '音量关键帧', 'opacity': '不透明度关键帧', 'scale': '缩放关键帧'}[prop]
                self.drop(label, 'otio', recorded=True)
                if abs(speed - 1) > 1e-9:
                    self.drop(f'变速片段上的关键帧（{label}）', 'fcpxml')
            else:
                if prop.startswith('mask.'):
                    self.drop('蒙版关键帧', recorded=True)
                elif prop == 'blur':
                    self.drop('模糊关键帧', recorded=True)
                elif prop == 'lut_mix' or (prop, '调色') in self.NOT_CARRIED:
                    self.drop(f'调色关键帧（{prop}）', recorded=True)
                else:
                    self.drop({'x': '位置关键帧', 'y': '位置关键帧', 'rotation': '旋转关键帧'}.get(prop, f'关键帧（{prop}）'), recorded=True)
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
                if rows and tr.get('hidden'):
                    name = str(tr.get('name') or '文字')   # 没起名字的，叫法和剪辑页轨头上写的一样
                    if name not in self.unseen:
                        self.unseen.append(name)
                elif rows:
                    self.srts.append((str(tr.get('name') or '字幕'), rows))
                continue
            if kind not in ('video', 'audio'):
                continue
            lanes = []   # 每条子轨上最后一段的结尾帧
            enabled = not ((tr.get('hidden') and kind == 'video') or (tr.get('muted') and kind == 'audio'))
            for c in sorted(clips, key=lambda c: finite(c.get('start'))):
                a = finite(c.get('start'))
                self.where = f'{c.get("id", "")} {named(c.get("media") or "")}（{a:g} 到 {a+finite(c.get("duration")):g} 秒）'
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
                muted = bool(kind == 'video' and tr.get('muted') and info['has_audio'])
                if muted:
                    self.drop('画面轨原声静音，请在导入后关闭该片段原声', 'otio', recorded=True)
                if kind == 'video' and info['kind'] == 'audio':
                    raise Bad(f'画面轨「{tr.get("name", "")}」里放了音频文件 {c["media"]}，时间线有问题，先修好再出。')
                lane = next((i for i, end in enumerate(lanes) if end <= start), None)
                if lane is None:
                    lanes.append(0)
                    lane = len(lanes) - 1
                    if lane:
                        self.carry('重叠片段已挪到新轨，请核对上下层顺序')
                    self.tracks.append(dict(kind=kind, name=str(tr.get('name') or ('画面' if kind == 'video' else '声音')) + (f' {lane + 1}' if lane else ''),
                                            enabled=enabled, clips=[], src=id(tr), lane=lane))
                lanes[lane] = start + dur
                target = next(t for t in self.tracks if t['src'] == id(tr) and t['lane'] == lane)
                target['clips'].append(dict(original=c, where=self.where, muted=muted, start=start, dur=dur, src_in=0 if info['kind'] == 'image' else self.F(c.get('in') or 0), media=info, name=info['name'],
                                            enabled=not c.get('hidden'), volume=finite(c.get('volume'), 1.0) if c.get('volume') is not None else 1.0,
                                            speed=Fraction(self.speed_of(c)).limit_denominator(1000), keys=c.get('keys') if isinstance(c.get('keys'), dict) else {},
                                            opacity=min(1.0, max(0.0, finite(c.get('opacity'), 1.0))), scale=min(20.0, max(0.01, finite(c.get('scale'), 1.0)))))
        for t in self.tracks:
            t.pop('src')
            self.transitions(t)
        self.total = max((c['start'] + c['dur'] for t in self.tracks for c in t['clips']), default=0)
        self.markers = [(self.F(m['t']), str(m.get('label') or '')) for m in self.data.get('markers') or []
                        if isinstance(m, dict) and isinstance(m.get('t'), (int, float)) and 0 <= finite(m['t'], -1)]

    def transitions(self, t):
        for i, clip in enumerate(t['clips']):
            spec = clip['original'].get('transition')
            if not spec:
                continue
            self.where = clip['where']
            nxt = t['clips'][i+1] if i+1 < len(t['clips']) else None
            if (t['kind'] == 'video' and isinstance(spec, dict) and spec.get('kind') == 'dissolve' and nxt and
                    clip['start'] + clip['dur'] == nxt['start'] and clip['enabled'] and nxt['enabled']):
                length = min(clip['dur'], nxt['dur'], self.F(spec.get('duration', .5)))
                if length > 0:
                    before, after = length//2, (length+1)//2
                    if nxt['media']['kind'] != 'image':
                        before = min(before, int(nxt['src_in']/nxt['speed']))
                    if clip['media']['kind'] != 'image':
                        available = int((clip['media']['frames']-clip['src_in'])/clip['speed']) - clip['dur']
                        after = min(after, max(0, available))
                    if not before+after:
                        self.drop('叠化前后都没有多余素材，已改为直接切换', recorded=True)
                        continue
                    if before and after and before+after < length:
                        before = after = min(before, after)
                    if before+after < length:
                        self.carry(f'叠化素材不足，已从 {length} 帧缩短到 {before+after} 帧', 'otio')
                    clip['dissolve'] = before, after
                    self.drop('叠化转场', 'fcpxml')
                    if clip['media']['has_audio'] or nxt['media']['has_audio']:
                        self.drop('视频原声的交叉淡变', 'otio')
                    continue
            kind = spec.get('kind', '') if isinstance(spec, dict) else ''
            label = {'black': '闪黑', 'white': '闪白', 'wipe-left': '向左擦除', 'dissolve': '叠化'}.get(kind, kind)
            self.drop(f'{label}转场', recorded=True)
        for i, clip in enumerate(t['clips']):
            self.where = clip['where']
            raw = clip['original']
            left = t['clips'][i-1].get('dissolve', (0, 0))[1] if i else 0
            right = clip.get('dissolve', (0, 0))[0]
            clip['edges'] = {}
            for prefix, label in [('alpha', '画面渐显渐隐'), ('fade', '声音淡入淡出')]:
                total = sum(self.F(raw.get(prefix+'_'+side)) for side in ('in', 'out'))
                for side, bound, overlap in [('in', 'from', i and 'dissolve' in t['clips'][i-1]), ('out', 'to', 'dissolve' in clip)]:
                    field = prefix+'_'+side
                    length = self.F(raw.get(field))
                    if not raw.get(field):
                        continue
                    # OTIO 可以和零长的透明空段叠化。视频自带声音不能在视频轨上单独叠化。
                    if ((t['kind'] == 'audio') == (prefix == 'fade') and not overlap and length > 0
                            and total + left + right <= clip['dur']
                            and raw.get(field+'_curve', 'linear') == 'linear' and not raw.get(field+'_'+bound)):
                        clip['edges'][field] = (0, length) if side == 'in' else (length, 0)
                        self.drop(label, 'fcpxml')
                    else:
                        self.drop(label, recorded=True)
            if 'dissolve' in clip:
                clip['edges']['transition'] = clip['dissolve']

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
    def gap(n):
        return {'OTIO_SCHEMA': 'Gap.1', 'name': '', 'source_range': tr_(0, n, rate), 'effects': [], 'markers': [], 'enabled': True, 'metadata': {}}

    def dissolve(before, after):
        return {'OTIO_SCHEMA': 'Transition.1', 'name': 'Cross Dissolve', 'transition_type': 'SMPTE_Dissolve',
                'in_offset': rt(before, rate), 'out_offset': rt(after, rate), 'metadata': {}}

    tracks = []
    for t in plan.tracks:
        children, at = [], 0
        for c in t['clips']:
            head = c['edges'].get('alpha_in') or c['edges'].get('fade_in')
            if c['start'] > at or head:
                children.append(gap(c['start'] - at))
            if head:
                children.append(dissolve(*head))
            m = c['media']
            ref = {'OTIO_SCHEMA': 'ExternalReference.1', 'name': m['name'], 'target_url': plan.url(m), 'metadata': {},
                   'available_range': tr_(0, m['frames'], rate) if m['frames'] > 0 and m['kind'] != 'image' else None, 'available_image_bounds': None}
            info = {'media': m['rel']}
            if c['muted']:
                info['audio_muted'] = True
            if abs(c['volume'] - 1) > 1e-9:
                info['volume'] = c['volume']
            effects = []
            if c['speed'] != 1:
                # 片段在轨上占的长度（source_range 的 duration）仍是时间线上的长度，轨上的位置不会错；LinearTimeWarp 的 time_scalar 是变速倍数，
                # 用掉的素材长度是 duration × time_scalar。导入软件认不认这个特效没有在真软件里验过。
                effects.append({'OTIO_SCHEMA': 'LinearTimeWarp.1', 'name': '', 'effect_name': 'LinearTimeWarp', 'time_scalar': float(c['speed']), 'metadata': {}})
                info['speed'] = float(c['speed'])
                info['source_frames_used'] = float(c['dur'] * c['speed'])
            raw = c['original']
            for key, val in raw.items():
                if any(key.startswith(field) for field in c['edges']):
                    continue
                if val and (key in ('x', 'y', 'rotation') or key.startswith(('fade_in', 'fade_out', 'alpha_in', 'alpha_out'))):
                    info[key + '_not_applied'] = val
            if raw.get('transition') and not c.get('dissolve'):
                info['transition_not_applied'] = raw['transition']
            kept = {k: v for k, v in c['keys'].items() if v}
            if kept:   # OTIO 没有关键帧的标准写法：原样记在 metadata 里，导入软件不会照着动，要在软件里重新打
                info['keyframes_not_applied'] = kept
            if c['opacity'] != 1:
                info['opacity_not_applied'] = c['opacity']
            if c['scale'] != 1:
                info['scale_not_applied'] = c['scale']
            meta = {'creator_interface': info}
            children.append({'OTIO_SCHEMA': 'Clip.2', 'name': c['name'], 'source_range': tr_(c['src_in'], c['dur'], rate), 'effects': effects, 'markers': [],
                             'enabled': bool(c['enabled']), 'metadata': meta, 'media_references': {'DEFAULT_MEDIA': ref}, 'active_media_reference_key': 'DEFAULT_MEDIA'})
            for field, edge in c['edges'].items():
                if field.endswith('_in'):
                    continue
                children.append(dissolve(*edge))
                if field.endswith('_out'):
                    children.append(gap(0))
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
    if c['muted']:
        attrs['srcEnable'] = 'video'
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
    if c['muted']:
        return node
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
    dissolves = []
    for t in doc['tracks']['children']:
        at = 0
        for ch in t['children']:
            if ch['OTIO_SCHEMA'].startswith('Transition'):
                dissolves.append((t['kind'][0].lower(), at, ch['transition_type'], ch['in_offset']['value'], ch['out_offset']['value']))
                continue
            d = round(ch['source_range']['duration']['value'])
            if ch['OTIO_SCHEMA'].startswith('Clip'):
                speed = next((e['time_scalar'] for e in ch['effects'] if e['OTIO_SCHEMA'].startswith('LinearTimeWarp')), 1.0)
                got.append((t['kind'][0].lower(), at, d, round(ch['source_range']['start_time']['value']), round(speed, 3), ch['metadata']['creator_interface'].get('audio_muted', False)))
            at += d
    edges = [(t['kind'][0], c['start'] + (0 if k.endswith('_in') else c['dur']), 'SMPTE_Dissolve', *edge)
             for t in plan.tracks for c in t['clips'] for k, edge in c['edges'].items()]
    if sorted(edges) != sorted(dissolves):
        return ['OTIO 读回来的叠化位置或时长和时间线对不上']
    want = [(t['kind'][0], c['start'], c['dur'], c['src_in'], round(float(c['speed']), 3), c['muted']) for t in plan.tracks for c in t['clips']]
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
            got.append(('v', item_at, sec(item.get('duration')), item_start, speed_of(item), item.get('srcEnable') == 'video'))
        for child in item.findall('asset-clip'):   # connected: a positive lane is picture, a negative one sound
            kind = 'a' if int(child.get('lane') or 0) < 0 else 'v'
            got.append((kind, item_at + sec(child.get('offset')) - item_start, sec(child.get('duration')), sec(child.get('start')), speed_of(child), child.get('srcEnable') == 'video'))
    want = [(t['kind'][0], c['start'] * frame, c['dur'] * frame, c['src_in'] * frame, c['speed'], c['muted']) for t in plan.tracks for c in t['clips']]
    return [] if sorted(got) == sorted(want) else [f'FCPXML 读回来的片段和时间线对不上（{len(got)} 段对 {len(want)} 段）']


def srt(rows):
    def ts(s):
        ms = int(round(max(0.0, s) * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s2, ms = divmod(ms, 1000)
        return f'{h:02d}:{m:02d}:{s2:02d},{ms:03d}'
    return '\n'.join(f'{n}\n{ts(s)} --> {ts(s + d)}\n{t.strip()}\n' for n, (s, d, t) in enumerate(sorted(rows), 1))


def loss_details(plan, files):
    lines = []
    for filename in files:
        kind = filename.rsplit('.', 1)[-1]
        groups = {'redo': {}, 'check': {}, 'record': {}}
        for (only, label, status), places in plan.details.items():
            if only and only != kind:
                continue
            if status == 'record' and kind != 'otio':
                status = 'redo'
            for place in sorted(places):
                groups[status].setdefault(place, []).append(label)
        for key, title in [('redo', '没带过去，要重做'), ('check', '带过去了，请核对'),
                           ('record', '只记了数，不会动。导入后不会自动生效，请照着数值补做')]:
            if groups[key]:
                lines.append(f'{filename}  {title}')
                lines.extend(f'- {place} ' + '、'.join(dict.fromkeys(labels)) + '。' for place, labels in groups[key].items())
    return lines


def export_history(dest, source, stem, files):
    """时间线改名后原处可以新建另一集。用真实文件编号认来源，另记同目录旧工程的风险。"""
    info = source.stat()
    identity = (os.path.normcase(str(source)), 0 if sys.platform == 'darwin' else info.st_dev, info.st_ino,   # 苹果的盘号每次开机都可能换
                getattr(info, 'st_birthtime_ns', 0))
    key = hashlib.sha256(repr(identity).encode('utf-8')).hexdigest()[:16]
    evidence = {}
    history = []
    version = 0
    for guide in dest.glob('怎么打开*.txt'):
        if _is_link(guide) or not guide.is_file():
            continue
        try:
            text = guide.read_text(encoding='utf-8-sig')
            modified = guide.stat().st_mtime_ns
        except (OSError, ValueError):
            continue
        blocks = [b.strip().splitlines() for b in text.split('\n\n') if b.strip()]
        if not blocks or not blocks[0][0].endswith('」给别的剪辑软件的交换文件'):
            continue
        # 风险提醒按实际文件名保留，即使本集已经不能沿用那份拷贝清单。
        for section in blocks[1:3]:
            heading = re.fullmatch(r'(.+\.(?:otio|fcpxml))（(?:OpenTimelineIO|FCPXML [^）]+)）：', section[0])
            if heading:
                previous = heading[1]
                rows = next((b[1:] for b in blocks if b[0] in (previous + '：' + RAW_HERE, RAW_HERE)), [])
                evidence[previous] = rows or evidence.get(previous, [])
        if blocks[0][0] != f'「{stem}」给别的剪辑软件的交换文件':
            continue
        if modified < getattr(info, 'st_birthtime_ns', 0):
            continue
        if len(blocks[0]) == 1:   # 旧说明没有编号，只按完整集名和说明中明确列出的文件认领。
            history.append((0, modified, blocks, ()))
        elif match := re.fullmatch(rf'导出编号 {key} / ([1-9][0-9]{{0,17}})（(OTIO|FCPXML|OTIO、FCPXML)）', blocks[0][1]):
            number = int(match[1])
            version = max(version, number)
            history.append((number, 0, blocks, match[2].split('、')))
    history.sort(key=lambda row: row[:2], reverse=True)
    formats = '、'.join(Path(n).suffix[1:].upper() for n in files)
    return f'导出编号 {key} / {version + 1}（{formats}）', history, evidence


def old_warnings(dest, evidence, past):
    reported = {name for name, _, rows in past[0] if rows}
    notices = []
    for path in sorted(dest.iterdir()):
        if path.suffix.lower() not in ('.otio', '.fcpxml') or path.name in reported:
            continue
        if not _is_link(path) and path.is_dir():
            continue
        rows = evidence.get(path.name)
        if rows is None or _is_link(path):
            notices.append(f'「{path.name}」这份旧工程查不到记录，发之前先看一眼。')
        elif rows:
            spans = re.findall(r'第 [0-9.]+ 秒到 [0-9.]+ 秒', ' '.join(rows))
            notices.append(f'旧工程「{path.name}」含没处理过的原画面{"（" + "、".join(spans) + "）" if spans else ""}，发之前先看一眼。')
    return notices


def last_time(dest, history, files, stem):
    """只补一种格式时，找同一条时间线另一种格式的最近记录和原画面提示。"""
    if len(files) != 1:
        return [], []
    ext = '.fcpxml' if next(iter(files)).endswith('.otio') else '.otio'
    label = ext + ('（OpenTimelineIO）：' if ext == '.otio' else '（FCPXML ')
    carried = None
    for _, _, blocks, formats in history:
        mine = next((b for b in blocks[1:3] if label in b[0] and b[0].endswith('）：')), None)
        if not mine:
            continue
        name = mine[0].rsplit(ext + '（', 1)[0] + ext
        named_raw = next((b[1:] for b in blocks if b[0] == name + '：' + RAW_HERE), [])
        # 0.1.34 覆盖唯一的说明。第二节里明确点名的原画面也算，不能把两份共用的拷贝清单带过来。
        inherited = not formats and mine is not blocks[1] and (ext == '.otio' or any(
            b[0] in (name + '：' + RAW_HERE, name + '：' + ONLY_THESE) for b in blocks))
        if inherited and (name != stem + ext or not named_raw):
            continue
        if Path(name).name != name or _is_link(dest / name) or not (dest / name).is_file():
            continue
        if inherited or formats and ext[1:].upper() not in formats:
            # 优先用原始说明；原始说明被删仍保留点名的警告，不继承旧清单。
            if named_raw and not carried:
                carried = [(name, mine, named_raw)]
            continue
        raw = named_raw or next((b[1:] for b in blocks if b[0] == RAW_HERE), [])
        # 新说明按文件列清单。旧说明两种格式共用一张清单。
        paths = [x[2:] for b in blocks if ONLY_THESE in b[0] and
                 (b[0].startswith('素材写的是') or name in b[0].split('：', 1)[0].split('、'))
                 for x in b[1:] if x.startswith('- ')]
        return ([(name, mine, raw)], paths) if raw or paths else ([], [])
    return carried or [], []


def howto(stem, files, plan, swap=None, before=((), ()), record=None):
    others, past = before
    only = swap.files() if swap else []
    if past and not only:
        only = list(dict.fromkeys(c['media']['rel'] for t in plan.tracks for c in t['clips']))
    lines = [f'「{stem}」给别的剪辑软件的交换文件', *([record] if record else []), '']
    otio_name = next((n for n in files if n.endswith('.otio')), '')
    if otio_name:
        lines += [f'{otio_name}（OpenTimelineIO）：',
                  '- Premiere Pro：文件，导入，选这个文件（要支持 OTIO 的版本）。',
                  '- 达芬奇（18.5 起）：文件，导入，时间线，选这个文件。', '']
    xml_name = next((n for n in files if n.endswith('.fcpxml')), '')
    if xml_name:
        lines += [f'{xml_name}（FCPXML {FCPXML_VERSION}）：',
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
    lines += ['素材写的是这台电脑上的完整路径，没有复制。', '']
    if only or past:
        for label, paths in [('、'.join(files), only), ('、'.join(name for name, _, _ in others), past)]:
            if paths:
                lines += [label + '：' + ONLY_THESE, *(f'- {f}' for f in paths), '']
    else:
        lines += ['换电脑时请一起拷贝素材，在剪辑软件里重新链接。', '']
    if plan.srts:
        lines += ['文字轨已另存为 srt，请按字幕导入。', '']
    lines += loss_details(plan, files)
    lines += ['导入后请核对剪点。还没有在剪辑软件里实际打开过。']
    return '\n'.join(lines) + '\n'


@contextmanager
def writing(dest):
    """从读上一版到写好整套文件，同一个目录里只让一份工程选名字。"""
    lock = dest / '.nleout-writing'
    end = time.monotonic() + 10
    temporary = getattr(os, 'O_TEMPORARY', 0)
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY | temporary)
            break
        except (FileExistsError, PermissionError) as error:
            if isinstance(error, PermissionError) and not os.path.lexists(lock) and getattr(error, 'winerror', 0) != 32:
                raise
            if time.monotonic() >= end:
                raise Bad('这个文件夹正在写工程，请稍后再导。')
            time.sleep(.05)
    try:
        with TempFolder(prefix='.nle-', dir=dest) as box:
            yield Path(box)
    finally:
        os.close(fd)
        if not temporary:
            lock.unlink(missing_ok=True)


def publish_set(dest, stage, names):
    # 说明先就位，工程最后才可见。后续改名失败，只撤回本次放入且没有被换过的文件。
    written = []
    try:
        for name in names:
            src, target = stage / name, dest / name
            before = src.stat()
            publish(src, target, number=False)
            written.append((target, before))
    except BaseException:
        stuck = []
        for path, before in reversed(written):
            if stuck and path.name == names[0]:   # 有文件被占着，原画面提示必须跟它一起留下。
                break
            try:
                now = path.lstat()
                if os.path.samestat(before, now) and before.st_mtime_ns == now.st_mtime_ns and before.st_size == now.st_size:
                    path.unlink()
                else:
                    stuck.append(path.name)
            except FileNotFoundError:
                pass
            except OSError:
                stuck.append(path.name)
        if stuck:
            raise Bad('工程没写完，以下文件没能撤回，请勿交付。' + '、'.join(stuck)) from None
        raise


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
    with writing(dest) as stage:
        pending, reserved = {}, set()

        def prepare(filename, content):
            # 名字还要避开这一批里的其他字幕，大小写不同也算重名。
            path = next(p for p in candidates(dest / filename) if p.name.casefold() not in reserved)
            reserved.add(path.name.casefold())
            pending[path.name] = content
            return path.name

        record, history, evidence = export_history(dest, Path(work).resolve() / norm, safe_name(stem), outputs)
        past = last_time(dest, history, outputs, safe_name(stem))
        warnings = old_warnings(dest, evidence, past)
        outputs = [prepare(fn, text) for fn, (text, _) in outputs.items()]
        srts = [prepare(f'{safe_name(stem)}_{safe_name(tname)}.srt', srt(rows)) for tname, rows in plan.srts]
        doc = howto(safe_name(stem), outputs, plan, swap, past, record)
        if srts:
            doc += '字幕文件：' + '、'.join(srts) + '。\n'
        doc += ''.join('\n' + line + '\n' for line in warnings)
        guide = prepare(KEEP_DOC, doc)
        names = [guide, *srts, *outputs]
        for filename in names:   # 连临时目录也要先写好说明，才写可能指向原画面的工程。
            save_new(stage / filename, pending[filename].encode('utf-8'))
        publish_set(dest, stage, names)
        noted(work, stem, rel_dir, 'nle', swap, list(outputs))
    n = sum(len(t['clips']) for t in plan.tracks)
    text = (f'已出 {rel_dir}：{"、".join(outputs)}{"、" + "、".join(srts) if srts else ""}、{guide}。{plan.w}×{plan.h}，{plan.fps:g} 帧，'
            f'共 {plan.total} 帧，画面轨和声音轨 {len(plan.tracks)} 条、片段 {n} 段。自检过了：读回来每段的起点、长度、素材入点都和时间线一样。')
    text += ''.join('\n' + s for s in swap.said())
    text += ''.join('\n' + line for line in warnings)
    for old_name, _, rows in past[0]:
        if rows:
            text += '\n' + old_name + '：' + RAW_HERE + '\n' + '\n'.join(rows)
    if plan.missing:
        text += f'\n有 {len(set(plan.missing))} 个素材在项目里没找到，按名字留了位置，打开后会显示离线：{"、".join(sorted(set(plan.missing))[:6])}。'
    if plan.unseen:
        text += '\n隐藏的文字轨没放进去：' + '、'.join(f'「{n}」' for n in plan.unseen) + '。要带上，先在时间线上显示出来再导出一次。'
    text += ''.join('\n' + line for line in loss_details(plan, outputs))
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
    except OSError as e:
        return f'没有写完交换工程，请检查磁盘空间和文件夹权限。{e.strerror or str(e)}', 1
