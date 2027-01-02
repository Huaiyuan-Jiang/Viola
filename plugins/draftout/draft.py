"""时间线（creator-timeline 第 1 版）写成剪映专业版的明文草稿文件夹。

结构照剪映 11.x 原生写法：一段画面一条素材、画面片段带齐五种附属素材、素材登记进 draft_meta_info.json、
draft_content.json 的编号和 Timelines/project.json、timeline_layout.json 一致、Timelines/<编号>/ 下放内容副本。
素材复制进草稿文件夹自己的 video/ audio/ image/ 里（--link 时同一个盘先硬链接），路径写成剪映的占位符
##_draftpath_placeholder_<固定编号>_##/video/文件名，整个文件夹放进剪映的草稿目录就能打开，不依赖盘符。

时间线里剪映没有对应写法的（曲线、淡入淡出带起止点、渐显渐隐）烘成剪映的直线关键帧；
完全带不过去的记在 notes 里，命令照实告诉 AI。
"""
import json
import math
import os
import re
import shutil
import struct
import subprocess
import time
import uuid
import zlib
from pathlib import Path

from . import curves, moved
from .mended import named


def _linked(path):
    """符号链接或 Windows 目录联接（Python 3.11 的 os.path 没有 isjunction，联接就看有没有「挂载点」这种重解析标记）。"""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction:
        return isjunction(path)
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003   # IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


US = 1_000_000
EPS = 1e-6
GUID = '0E685133-18CE-45ED-8CB8-2904A212EC80'   # 剪映所有草稿通用的占位符编号
PLACEHOLDER = f'##_draftpath_placeholder_{GUID}_##'
NS = uuid.UUID('6f1d1c64-63e2-4b38-9f4e-1d5b0c7a2e11')
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
PHOTO_DURATION = 10_800_000_000
VIDEO_EXT = {'.mp4', '.mov', '.m4v', '.mkv', '.avi', '.webm', '.flv', '.ts', '.mts', '.wmv'}
AUDIO_EXT = {'.wav', '.mp3', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma', '.aif', '.aiff'}
IMAGE_EXT = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff', '.heic'}
KEYABLE = {'video': ('x', 'y', 'scale', 'rotation', 'opacity', 'volume'), 'audio': ('volume',), 'text': ('x', 'y', 'scale', 'rotation', 'opacity')}
KEYRANGE = {'x': (-50, 50), 'y': (-50, 50), 'scale': (0.01, 20), 'rotation': (-36000, 36000), 'opacity': (0, 1), 'volume': (0, 4)}
# 剪映自带的三种转场（编号是剪映素材库里的固定编号；本机没有缓存时剪映打开草稿会自己下载）
TRANSITIONS = {
    'dissolve': ('叠化', '6724845717472416269', '322577', True),
    'black': ('闪黑', '6724239388189921806', '321493', False),
    'white': ('闪白', '6724845376098013708', '322575', False),
}


class Bad(Exception):
    """时间线本身写错了、或者素材找不到：照实告诉 AI，不硬出一份不对的草稿。"""


class Exposed(Bad):
    """要整份放进安装包的这份文件（rel）里，还有没遮好的画面。"""

    def __init__(self, rel, why):
        super().__init__(why)
        self.rel = rel


def uid(*parts):
    return str(uuid.uuid5(NS, '/'.join(str(p) for p in parts))).upper()


def us(sec):
    return int(round(sec * US))


LONGEST = 1e6   # 秒：时间线上、素材里的时间都不会超过它（和 cut 的一样）


def num(v, d):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else d


def clamp(v, a, b):
    return min(b, max(a, v))


COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')


def color(v, d):
    return v.lower() if isinstance(v, str) and COLOR.match(v) else d


def rgb(hexstr):
    h = hexstr.lstrip('#')
    return [round(int(h[i:i + 2], 16) / 255, 6) for i in (0, 2, 4)]


# ---------------------------------------------------------------- 时间线读进来（默认值和剪辑页的 model.js 一样）

def _curve_field(c, key, where):
    v = c.get(key)
    if v is None:
        return 'linear'
    if not curves.known(v):
        raise Bad(f'{where}的 {key} 写的是 {v!r}，不是 {"、".join(curves.NAMES)} 之一，也不是 bezier:0.1:0.8 这样的写法。改对再导出。')
    return v


def _part_field(c, key, default, lo_open, where):
    v = c.get(key)
    if v is None:
        return default
    if not isinstance(v, (int, float)) or isinstance(v, bool) or not (0 <= v <= 1) or (lo_open and v == 0) or (not lo_open and v == 1):
        raise Bad(f'{where}的 {key} 写的是 {v!r}，超出范围。改对再导出。')
    return float(v)


# 时间线上的新属性：剪映草稿里没有可以不借剪映素材库编号就写出来的对应项（混合模式、蒙版、调色、运动转场、花字），
# 或者这里还没有对上单位（字间距、行间距、阴影距离和模糊）。带不过去的一律数出来写进回话和草稿说明，不悄悄丢。
COLOR_KEYS = ('temperature', 'tint', 'light', 'highlights', 'shadows', 'fade', 'sharpen', 'vignette', 'grain', 'hsl', 'curves', 'wheels', 'lut')   # 调色字段，名字和 plugins/cut/grade.py 的 FIELDS 对过（lut_mix 只在有 lut 时才有意义，不单独算）
COLOR_KEY_PROPS = ('temperature', 'tint', 'light', 'highlights', 'shadows', 'fade', 'lut_mix', 'brightness', 'contrast', 'saturation')   # 能打关键帧的调色参数（同 grade.py 的 KEYS）


ADJUST_NOTE = '调节片段（adjust，一段时间里下面所有画面一起调色，没有素材，草稿里没有对应的调节图层）'


def lost_of(kind, c):
    """这个片段上有哪几样没带进草稿：[说明]。"""
    out = []
    keys = c.get('keys') if isinstance(c.get('keys'), dict) else {}
    if kind == 'video':
        if c.get('blend') not in (None, '', 'none'):
            out.append('混合模式（blend）')
        if c.get('mask') not in (None, '', 'none', {}):
            out.append('蒙版（mask，含线性、镜面和转角）')
        if any(str(k).startswith('mask.') for k in keys):
            out.append('蒙版关键帧（mask.x 等）')
        if any(c.get(k) not in (None, 0, 0.0, '', 'none', {}, []) for k in COLOR_KEYS):
            out.append('调色（色温、色调、光感、高光、阴影、褪色、锐化、暗角、颗粒、HSL、曲线、色轮、LUT）')
        if any(k in keys for k in COLOR_KEY_PROPS):
            out.append('调色参数的关键帧（色温、色调、亮度、饱和度等随时间变化）')
        tr = c.get('transition') if isinstance(c.get('transition'), dict) else None
        if tr and tr.get('kind') not in TRANSITIONS:
            out.append(f'转场「{tr.get("kind")}」（运动转场，剪映没有同名的）')
        if c.get('effects'):
            out.append('画面特效（effects：抖动、胶片、分屏等，剪映草稿写不进去）')
        if (isinstance(c.get('blur'), (int, float)) and not isinstance(c.get('blur'), bool) and c.get('blur')) or 'blur' in keys:
            out.append('模糊（blur，含模糊关键帧，剪映草稿写不进去）')
    if kind == 'text':
        if c.get('vertical') is True:
            out.append('竖排')
        if any(isinstance(c.get(k), (int, float)) and not isinstance(c.get(k), bool) and c.get(k) for k in ('letter_spacing', 'line_spacing')):
            out.append('字间距、行间距（单位和剪映没有核对，没写）')
        if any(isinstance(c.get(k), (int, float)) and not isinstance(c.get(k), bool) and c.get(k) for k in ('shadow_distance', 'shadow_blur')):
            out.append('阴影的距离和模糊（单位和剪映没有核对，用了剪映默认的）')
        if isinstance(c.get('fx'), dict) and c['fx']:
            out.append('花字和关键词高亮（fx：渐变、双描边、立体厚度、发光、荧光笔）')
    if kind in ('video', 'audio') and c.get('keep_pitch') is False and abs(num(c.get('speed'), 1) - 1) > 1e-9:
        out.append('变速时跟着变调（keep_pitch=false，剪映的变速默认不变调）')
    if c.get('label'):
        out.append('颜色标签（label，只在剪辑页里有）')
    return out


def clean_clip(kind, c, where):
    if not isinstance(c, dict):
        return None
    dur = num(c.get('duration'), 0)
    if not dur > EPS:
        return None
    if any(num(c.get(k), 0) > LONGEST for k in ('start', 'duration', 'in')):   # 换成微秒是无穷大，草稿写不出来
        raise Bad(f'{where}的 start、duration 或 in 超过 100 万秒，不像真的时间。改对再导出。')
    out = {'id': c.get('id') if isinstance(c.get('id'), str) else '', 'start': max(0.0, num(c.get('start'), 0)), 'duration': dur,
           'hidden': c.get('hidden') is True}
    for side in ('in', 'out'):
        ln = clamp(num(c.get(f'alpha_{side}'), 0), 0, 600)
        out[f'alpha_{side}'] = ln
        out[f'alpha_{side}_' + ('from' if side == 'in' else 'to')] = clamp(num(c.get(f'alpha_{side}_' + ('from' if side == 'in' else 'to')), 0), 0, 1)
        out[f'alpha_{side}_curve'] = _curve_field(c, f'alpha_{side}_curve', where)
        out[f'alpha_{side}_part'] = _part_field(c, f'alpha_{side}_part', 0.0 if side == 'in' else 1.0, side == 'out', where)
    keys = {}
    raw = c.get('keys') if isinstance(c.get('keys'), dict) else {}
    for p in KEYABLE[kind]:
        if p not in raw:
            continue
        try:
            k = curves.parse_keys(raw[p], p)
        except curves.BadCurve as e:
            raise Bad(f'{where}的关键帧写错了：{e}。改对再导出。') from None
        k = [(clamp(t, 0, dur), clamp(v, *KEYRANGE[p]), n, p0, p1) for t, v, n, p0, p1 in k]
        if k:
            keys[p] = k
    out['keys'] = keys
    if kind == 'text':
        out.update(text=c.get('text') if isinstance(c.get('text'), str) else '', font=c.get('font') if isinstance(c.get('font'), str) else '',
                   size=clamp(num(c.get('size'), 8), 1, 200), color=color(c.get('color'), '#ffffff'), bold=c.get('bold') is True, italic=c.get('italic') is True,
                   align=c.get('align') if c.get('align') in ('left', 'center', 'right') else 'center',
                   stroke_color=color(c.get('stroke_color'), '#000000'), stroke_width=clamp(num(c.get('stroke_width'), 0), 0, 1),
                   bg_color=color(c.get('bg_color'), '#000000'), bg_alpha=clamp(num(c.get('bg_alpha'), 0), 0, 1), shadow=clamp(num(c.get('shadow'), 0), 0, 1),
                   line_width=clamp(num(c.get('line_width'), 0.82), 0.1, 1), x=num(c.get('x'), 0), y=num(c.get('y'), -0.8),
                   underline=c.get('underline') is True, shadow_color=color(c.get('shadow_color'), '#000000'), shadow_angle=clamp(num(c.get('shadow_angle'), 45), -360, 360),
                   scale=clamp(num(c.get('scale'), 1), 0.01, 20), rotation=num(c.get('rotation'), 0), opacity=clamp(num(c.get('opacity'), 1), 0, 1))
        return out
    media = c.get('media') if isinstance(c.get('media'), str) else ''
    solid = color(c.get('solid'), None) if kind == 'video' and not media else None
    if not media and not solid:
        return None
    out.update(media=media, solid=solid, **{'in': max(0.0, num(c.get('in'), 0))}, speed=clamp(num(c.get('speed'), 1), 0.1, 10),
               volume=0.0 if solid else clamp(num(c.get('volume'), 1), 0, 4), freeze=c.get('freeze') is True or bool(solid))
    for side, lim in (('in', 'from'), ('out', 'to')):
        out[f'fade_{side}'] = clamp(num(c.get(f'fade_{side}'), 0), 0, 600)
        out[f'fade_{side}_{lim}'] = clamp(num(c.get(f'fade_{side}_{lim}'), 0), 0, 1)
        out[f'fade_{side}_curve'] = _curve_field(c, f'fade_{side}_curve', where)
        out[f'fade_{side}_part'] = _part_field(c, f'fade_{side}_part', 0.0 if side == 'in' else 1.0, side == 'out', where)
    if kind == 'video':
        out.update(x=num(c.get('x'), 0), y=num(c.get('y'), 0), scale=clamp(num(c.get('scale'), 1), 0.01, 20), rotation=num(c.get('rotation'), 0),
                   opacity=clamp(num(c.get('opacity'), 1), 0, 1), flip_h=c.get('flip_h') is True, flip_v=c.get('flip_v') is True)
        cr = c.get('crop') if isinstance(c.get('crop'), dict) else None
        crop = None
        if cr:
            l, r, t, b = (clamp(num(cr.get(k), 0), 0, 0.95) for k in ('l', 'r', 't', 'b'))
            if l + r > 0.95:
                r = max(0, 0.95 - l)
            if t + b > 0.95:
                b = max(0, 0.95 - t)
            if l or r or t or b:
                crop = {'l': l, 't': t, 'r': r, 'b': b}
        out['crop'] = crop
        for k in ('brightness', 'contrast', 'saturation'):
            out[k] = clamp(num(c.get(k), 0), -1, 1)
        out['reverse'] = c.get('reverse') is True and not solid and c.get('freeze') is not True
        tr = c.get('transition') if isinstance(c.get('transition'), dict) else None
        out['transition'] = {'kind': tr['kind'], 'duration': clamp(num(tr.get('duration'), 0.5), 0.1, 5)} if tr and tr.get('kind') in TRANSITIONS else None
    return out


def read_timeline(doc):
    """读进来整理好：{name, canvas, media, tracks:[{kind,name,main,muted,hidden,clips}]}，同一条轨上叠着的后一个挪到新轨（和剪辑页一样）。"""
    if not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list):
        raise Bad('这不是软件的时间线文件（没有 tracks）。')
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    out = {'name': doc.get('name') if isinstance(doc.get('name'), str) and doc.get('name') else '时间线',
           'canvas': {'width': int(clamp(round(num(cv.get('width'), 1920)), 16, 8192)), 'height': int(clamp(round(num(cv.get('height'), 1080)), 16, 8192)),
                      'fps': clamp(num(cv.get('fps'), 30), 1, 120), 'background': color(cv.get('background'), '#000000')},
           'media': doc.get('media') if isinstance(doc.get('media'), dict) else {}, 'tracks': [], 'dropped': 0, 'lost': {}}
    fill = cv.get('fill')
    if fill not in (None, '', 'none', {}, False):
        out['lost']['画布背景填充（canvas.fill，模糊背景或垫图）'] = 1
    for ti, t in enumerate(doc['tracks']):
        if not isinstance(t, dict) or t.get('kind') not in KEYABLE:
            out['dropped'] += 1
            continue
        kind = t['kind']
        tname = t.get('name') if isinstance(t.get('name'), str) else ''
        clips = []
        for ci, c in enumerate(t.get('clips') if isinstance(t.get('clips'), list) else []):
            if kind == 'video' and isinstance(c, dict) and c.get('adjust') not in (None, {}, False):   # 调节片段没有素材，剪映草稿里写不出对应的调节图层：数出来，不算「认不出」
                out['lost'][ADJUST_NOTE] = out['lost'].get(ADJUST_NOTE, 0) + 1
                continue
            k = clean_clip(kind, c, f'第 {ti + 1} 条轨（{tname or kind}）第 {ci + 1} 个片段')
            if k:
                for what in lost_of(kind, c):
                    out['lost'][what] = out['lost'].get(what, 0) + 1
                clips.append(k)
            else:
                out['dropped'] += 1
        clips.sort(key=lambda c: c['start'])
        lanes = [[]]
        for c in clips:
            for lane in lanes:
                if not lane or c['start'] >= lane[-1]['start'] + lane[-1]['duration'] - EPS:
                    lane.append(c)
                    break
            else:
                lanes.append([c])
        for li, lane in enumerate(lanes):
            out['tracks'].append({'kind': kind, 'name': tname, 'main': t.get('main') is True and kind == 'video' and li == 0,
                                  'muted': t.get('muted') is True, 'hidden': t.get('hidden') is True, 'clips': lane})
    vids = [t for t in out['tracks'] if t['kind'] == 'video']
    if vids and not any(t['main'] for t in vids):
        vids[0]['main'] = True
    return out


# ---------------------------------------------------------------- 素材

def kind_of(rel, media):
    m = media.get(rel) if isinstance(media.get(rel), dict) else {}
    k = m.get('kind')
    ext = os.path.splitext(rel)[1].lower()
    if k in ('video', 'audio', 'image'):
        return k
    return 'image' if ext in IMAGE_EXT else 'audio' if ext in AUDIO_EXT else 'video'


def safe_rel(rel):
    p = rel.replace('\\', '/')
    if not p or p.startswith('/') or re.match(r'^[A-Za-z]:', p) or any(s in ('', '.', '..') for s in p.split('/')):
        return None
    return p


def check_picture(work, rel, start=0., seconds=None):
    # 交付文件可能包含使用区间以外的画面。已由剪辑页换过片，不能再把原片装进去。
    from .masked import safe
    try:
        _, _, masks = safe(work, rel, start, seconds, '导出剪映安装包', Bad)
    except Bad:
        if hit := [j for j, _, _ in moved.bare(work, rel, start, seconds) if (Path(work) / '后期' / j['name']).is_dir()]:   # 以前做好的那件在改了名的文件夹里、编号又被新的占着：先说那件在哪
            raise Bad(moved.said(work, rel, hit[0])) from None
        raise
    if masks:
        raise Bad(f'{Path(rel).name} 还有没遮好的画面。请先换成遮好的那份再导出。')
    if hit := moved.bare(work, rel, start, seconds):
        raise Bad(moved.said(work, rel, hit[0][0]))


def which(name):
    return shutil.which(name)


def probe(path, ffprobe):
    """素材的宽高、长度、有没有声音。没有 ffprobe 时回 None。"""
    if not ffprobe:
        return None
    try:
        r = subprocess.run([ffprobe, '-v', 'error', '-show_entries', 'stream=codec_type,width,height:format=duration', '-of', 'json', str(path)],
                           capture_output=True, timeout=60, creationflags=HIDE)
        j = json.loads(r.stdout.decode('utf-8', 'replace') or '{}')
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    info = {'width': 0, 'height': 0, 'duration': float(num(float(j.get('format', {}).get('duration') or 0), 0)), 'has_audio': False}
    for st in j.get('streams', []):
        if st.get('codec_type') == 'video' and not info['width']:
            info['width'], info['height'] = int(st.get('width') or 0), int(st.get('height') or 0)
        if st.get('codec_type') == 'audio':
            info['has_audio'] = True
    return info


def png_solid(path, w, h, hexcolor):
    """一张纯色 PNG（只用标准库）。"""
    r, g, b = (int(hexcolor[i:i + 2], 16) for i in (1, 3, 5))
    row = b'\x00' + bytes((r, g, b)) * w
    raw = zlib.compress(row * h, 9)

    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)
    path.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + chunk(b'IDAT', raw) + chunk(b'IEND', b''))


def place_file(src, dst, mode):
    """把素材放进草稿文件夹：默认复制；mode 是 link（用户写了 --link）才先硬链接，同盘不占地方，不行再复制。回实际用的办法。
    默认不硬链接：项目里的素材有了第二个名字以后，cut 的安全检查（只读链接数是 1 的普通文件）会拒绝它，导出和量黑边都被挡住。"""
    if dst.exists():
        return 'exists'
    if mode == 'link' and os.access(src, os.W_OK):   # 只读的片源不硬链接：链接共用同一个只读位，之后 --replace 删不掉
        try:
            os.link(src, dst)
            return 'link'
        except OSError:
            pass
    shutil.copy2(src, dst)
    os.chmod(dst, os.stat(dst).st_mode | 0o600)
    return 'copy'


# ---------------------------------------------------------------- 关键帧烘焙

def bake(fn, dur, breaks, tol, step, err=None):
    """把片段里随时间变的值 fn(u) 烘成直线关键帧 [(u, v)]：转折点都留着，弯的地方对半分到误差在 tol 以内或者一帧。"""
    err = err or (lambda a, b: abs(a - b))
    pts = sorted({0.0, dur, *[b for b in breaks if 0 < b < dur]})
    out = [(pts[0], fn(pts[0]))]

    def rec(a, fa, b, fb, depth):
        if b - a > step * 1.01 and depth < 14:
            worst = max(err(fn(a + (b - a) * q), fa + (fb - fa) * q) for q in (0.25, 0.5, 0.75))
            if worst > tol:
                m = (a + b) / 2
                fm = fn(m)
                rec(a, fa, m, fm, depth + 1)
                rec(m, fm, b, fb, depth + 1)
                return
        out.append((b, fb))
    for a, b in zip(pts, pts[1:]):
        if b - a > EPS:
            rec(a, out[-1][1], b, fn(b), 0)
    # 前后一样的中间点去掉
    slim = [out[0]]
    for i in range(1, len(out) - 1):
        if not (abs(out[i][1] - slim[-1][1]) < 1e-9 and abs(out[i + 1][1] - out[i][1]) < 1e-9):
            slim.append(out[i])
    if len(out) > 1:
        slim.append(out[-1])
    return slim


def db_err(a, b):
    return abs(20 * math.log10(max(a, 1e-3)) - 20 * math.log10(max(b, 1e-3)))


def key_breaks(keys):
    return [k[0] for k in keys]


# ---------------------------------------------------------------- 写草稿

class Writer:
    def __init__(self, tl, work, out, name, mode, ffmpeg, ffprobe, pack=False):
        self.pack = pack
        self.tl, self.work, self.out, self.name, self.mode = tl, work, out, name, mode
        self.ffmpeg, self.ffprobe = ffmpeg, ffprobe
        cv = tl['canvas']
        self.W, self.H, self.fps = cv['width'], cv['height'], cv['fps']
        self.step = 1.0 / self.fps
        self.mats = {k: [] for k in ('videos', 'audios', 'texts', 'speeds', 'canvases', 'sound_channel_mappings', 'vocal_separations',
                                     'placeholder_infos', 'audio_fades', 'transitions')}
        self.files = {}          # 项目里的相对路径或生成的东西 → {sub, name, ph, lid, info, kind}
        self.names = set()
        self.notes = {}          # 带不过去或近似的 → 次数
        for what, n in tl.get('lost', {}).items():
            self.notes['没带过去：' + what] = n
        self.placed = {'link': 0, 'copy': 0, 'made': 0}
        self.bytes = 0
        self.mkv = set()
        self.font_missing = set()

    def note(self, what, n=1):
        self.notes[what] = self.notes.get(what, 0) + n

    # 素材文件 ---------------------------------------------------
    def _unique(self, sub, base):
        stem, ext = os.path.splitext(base)
        name, i = base, 2
        while (sub, name.lower()) in self.names:
            name = f'{stem}_{i}{ext}'
            i += 1
        self.names.add((sub, name.lower()))
        return name

    def media_file(self, rel):
        """先读素材信息。片段选定文件后再复制。"""
        if rel in self.files:
            return self.files[rel]
        p = safe_rel(rel)
        if not p:
            raise Bad(f'素材路径 {rel!r} 不是项目里的相对路径（剪辑页和导出也不认）。先把素材放进项目、改成相对路径。')
        src = self.work / p
        root = Path(os.path.abspath(self.work)).resolve()
        if any(_linked(q) for q in (src, *src.parents) if q == root or root in q.parents)                 or (src.exists() and root not in src.resolve().parents):
            raise Bad(f'素材 {rel} 是指到项目外面的链接，不放进草稿。把真实文件复制进项目，或用 sources add 接进项目。')
        if not src.is_file():
            raise Bad(f'找不到素材 {rel}（时间线里写着它，项目里没有这个文件）。先补上素材或从时间线上去掉再导出。')
        kind = kind_of(rel, self.tl['media'])
        sub = {'video': 'video', 'audio': 'audio', 'image': 'image'}[kind]
        name = self._unique(sub, named(p))
        known = self.tl['media'].get(rel) if isinstance(self.tl['media'].get(rel), dict) else {}
        info = {'width': int(num(known.get('width'), 0)), 'height': int(num(known.get('height'), 0)), 'duration': float(num(known.get('duration'), 0)),
                'has_audio': known.get('has_audio') is not False}
        if kind != 'image' and not info['duration'] or kind != 'audio' and not info['width']:
            got = probe(src, self.ffprobe)
            if got:
                for k in ('width', 'height', 'duration'):
                    if not info[k]:
                        info[k] = got[k]
                if not known:
                    info['has_audio'] = got['has_audio']
        if kind != 'image' and not info['duration']:
            raise Bad(f'读不出素材 {rel} 的长度（时间线的 media 里没写，也没有 ffprobe）。装好 ffmpeg 或在剪辑页打开一次这一集再导出。')
        reg = {'sub': sub, 'name': name, 'ph': f'{PLACEHOLDER}/{sub}/{name}', 'lid': str(uuid.uuid5(NS, 'file/' + p)), 'info': info, 'kind': kind, 'rel': p}
        self.files[rel] = reg
        return reg

    def place_used(self, content):
        used = {s['material_id'] for t in content['tracks'] for s in t['segments']}
        paths = {m['path'] for k in ('videos', 'audios') for m in self.mats[k] if m['id'] in used}
        self.files = {k: f for k, f in self.files.items() if f['ph'] in paths}
        for reg in self.files.values():
            rel = reg['rel']
            if not rel:  # 已经生成的图片
                continue
            if self.pack:
                try:
                    check_picture(self.work, rel)
                except Bad as e:
                    raise Exposed(rel, str(e)) from e
            src, folder = self.work / rel, self.out / reg['sub']
            folder.mkdir(exist_ok=True)
            how = place_file(src, folder / reg['name'], self.mode)
            if how not in self.placed:
                raise Bad(f'草稿里已有同名文件 {reg["name"]}，请换个空文件夹再导出。')
            self.placed[how] += 1
            self.bytes += src.stat().st_size
            if src.suffix.lower() == '.mkv':
                self.mkv.add(rel)

    def made_file(self, key, base, make, info):
        """软件自己生成的素材（纯色、定格画面）放进 image/。"""
        if key in self.files:
            return self.files[key]
        (self.out / 'image').mkdir(exist_ok=True)
        name = self._unique('image', base)
        make(self.out / 'image' / name)
        self.placed['made'] += 1
        reg = {'sub': 'image', 'name': name, 'ph': f'{PLACEHOLDER}/image/{name}', 'lid': str(uuid.uuid5(NS, 'made/' + key)), 'info': info, 'kind': 'image', 'rel': ''}
        self.files[key] = reg
        return reg

    def still(self, rel, at):
        """视频定格：抽 at 秒那一帧做成 PNG。"""
        reg = self.media_file(rel)
        if self.pack:
            check_picture(self.work, rel, at, self.step)
        key = f'still/{reg["rel"]}/{round(at * 1000)}'
        if key in self.files:
            return self.files[key]
        if not self.ffmpeg:
            raise Bad(f'{rel} 有定格片段，要用 ffmpeg 抽那一帧，这台电脑上找不到 ffmpeg。')
        src = self.work / reg['rel']

        def make(dst):
            from .compat import see_from
            seek, begin = see_from(src, at, digits=6)
            r = subprocess.run([self.ffmpeg, '-hide_banner', '-nostdin', '-loglevel', 'error', '-y', '-dts_delta_threshold', '1000000', *seek, '-i', str(src), *(['-vf', begin.rstrip(',')] if begin else []), '-frames:v', '1', str(dst)],
                               capture_output=True, timeout=90, creationflags=HIDE)
            if r.returncode or not dst.exists():
                raise Bad(f'从 {rel} 抽第 {at:.3f} 秒那一帧没成功：{r.stderr.decode("utf-8", "replace")[-200:]}')
        stem = os.path.splitext(reg['name'])[0]
        return self.made_file(key, f'{stem}_定格_{at:.3f}s.png', make, {'width': reg['info']['width'], 'height': reg['info']['height'], 'duration': 0, 'has_audio': False})

    # 附属素材 ---------------------------------------------------
    def _add(self, kind, obj):
        self.mats[kind].append(obj)
        return obj['id']

    def speed_ref(self, sid, speed):
        return self._add('speeds', {'curve_speed': None, 'id': uid(sid, 'speed'), 'mode': 0, 'speed': speed, 'type': 'speed'})

    def video_refs(self, sid, speed, bg):
        return [self.speed_ref(sid, speed),
                self._add('placeholder_infos', {'id': uid(sid, 'ph'), 'type': 'placeholder_info', 'meta_type': 'none', 'res_path': '', 'res_text': '', 'error_path': '', 'error_text': ''}),
                self._add('canvases', {'id': uid(sid, 'canvas'), 'type': 'canvas_color', 'album_image': '', 'blur': 0.0, 'color': bg, 'image': '', 'image_id': '',
                                       'image_name': '', 'source_platform': 0, 'team_id': ''}),
                self._add('sound_channel_mappings', {'id': uid(sid, 'scm'), 'type': 'none', 'audio_channel_mapping': 0, 'is_config_open': False}),
                self._add('vocal_separations', {'id': uid(sid, 'vs'), 'type': 'vocal_separation', 'choice': 0, 'production_path': '', 'removed_sounds': [], 'time_range': None})]

    # 关键帧 -----------------------------------------------------
    def kf_list(self, sid, prop, pts, offset):
        return {'id': uid(sid, 'kf', prop), 'keyframe_list': [
            {'curveType': 'Line', 'graphID': '', 'left_control': {'x': 0.0, 'y': 0.0}, 'right_control': {'x': 0.0, 'y': 0.0},
             'id': uid(sid, 'kf', prop, i), 'time_offset': offset(u), 'values': [round(v, 9)], 'string_value': ''} for i, (u, v) in enumerate(pts)],
            'material_id': '', 'property_type': prop}

    def visual_keys(self, c, sid, offset):
        """位置、大小、转角、不透明度（含渐显渐隐）要不要关键帧；回 (关键帧列表, 片段开头那一刻的静态值)。"""
        dur, out, static = c['duration'], [], {}
        tol = {'x': 0.001, 'y': 0.001, 'scale': 0.001, 'rotation': 0.1}
        prop = {'x': 'KFTypePositionX', 'y': 'KFTypePositionY', 'scale': 'KFTypeScaleX', 'rotation': 'KFTypeRotation'}
        for p in ('x', 'y', 'scale', 'rotation'):
            k = c['keys'].get(p)
            if not k:
                static[p] = c[p]
                continue
            pts = bake(lambda u, k=k, p=p: curves.interp(k, u, p), dur, key_breaks(k), tol[p], self.step)
            static[p] = pts[0][1]
            if len(pts) > 1 or pts[0][1] != c[p]:
                out.append(self.kf_list(sid, prop[p], pts, offset))
            if any(e[2] != 'linear' for e in k):
                self.note('曲线关键帧（缓入缓出等）烘成了逐段直线关键帧')
            if any(curves.handles(e[2]) for e in k):
                self.note('自定义贝塞尔曲线（bezier，cut curve 打出来的）没有对应的剪映曲线，按每个点算出真实的值，烘成了更密的直线关键帧（位置、大小误差在千分之一以内，转角在 0.1 度以内）')
        k = c['keys'].get('opacity')
        if k or c['alpha_in'] > 0 or c['alpha_out'] > 0:
            def alpha(u):
                a = curves.interp(k, u, 'opacity') if k else c['opacity']
                a *= curves.ramp_in(u, c['alpha_in'], c['alpha_in_from'], c['alpha_in_curve'], c['alpha_in_part'])
                a *= curves.ramp_out(dur - u, c['alpha_out'], c['alpha_out_to'], c['alpha_out_curve'], c['alpha_out_part'])
                return clamp(a, 0, 1)
            brk = (key_breaks(k) if k else []) + [c['alpha_in'], dur - c['alpha_out']]
            pts = bake(alpha, dur, brk, 0.002, min(self.step, 0.01))
            static['opacity'] = pts[0][1]
            out.append(self.kf_list(sid, 'KFTypeAlpha', pts, offset))
            if c['alpha_in'] > 0 or c['alpha_out'] > 0:
                self.note('渐显渐隐写成了不透明度关键帧')
        else:
            static['opacity'] = c['opacity']
        return out, static

    def volume_keys(self, c, sid, offset):
        """音量：没有关键帧、淡入淡出是普通直线的，用剪映自己的淡入淡出；别的全部烘成音量关键帧。回 (关键帧列表, 淡入淡出素材 id 或 None, 静态音量)。"""
        dur = c['duration']
        k = c['keys'].get('volume')
        plain = (c['fade_in_curve'] == 'linear' and c['fade_out_curve'] == 'linear' and not c['fade_in_from'] and not c['fade_out_to']
                 and not c['fade_in_part'] and c['fade_out_part'] == 1.0 and c['fade_in'] <= dur + EPS and c['fade_out'] <= dur + EPS
                 and c['fade_in'] + c['fade_out'] <= dur + EPS)
        if not k and plain:
            fid = None
            if c['fade_in'] > 0 or c['fade_out'] > 0:
                fid = self._add('audio_fades', {'id': uid(sid, 'fade'), 'fade_in_duration': us(c['fade_in']), 'fade_out_duration': us(c['fade_out']),
                                                'fade_type': 0, 'type': 'audio_fade'})
            return [], fid, c['volume']

        def gain(u):
            g = curves.interp(k, u, 'volume') if k else c['volume']
            g *= curves.ramp_in(u, c['fade_in'], c['fade_in_from'], c['fade_in_curve'], c['fade_in_part'])
            g *= curves.ramp_out(dur - u, c['fade_out'], c['fade_out_to'], c['fade_out_curve'], c['fade_out_part'])
            return clamp(g, 0, 4)
        brk = (key_breaks(k) if k else []) + [c['fade_in'], dur - c['fade_out']]
        pts = bake(gain, dur, brk, 0.15, min(self.step, 0.01), db_err)
        if k and any(e[2] != 'linear' for e in k):
            self.note('音量关键帧的曲线（压低、抬回的斜坡）烘成了逐段直线关键帧')
        if k and any(curves.handles(e[2]) for e in k):
            self.note('音量关键帧里的自定义贝塞尔曲线（bezier）按倍数算真实的值，烘成了直线关键帧')
        if c['fade_in'] > 0 or c['fade_out'] > 0:
            self.note('淡入淡出带曲线或起止点（或者和音量关键帧同在一段上），写成了音量关键帧')
        return [self.kf_list(sid, 'KFTypeVolume', pts, offset)], None, pts[0][1]

    # 片段 -------------------------------------------------------
    def segment_base(self, sid, mid, c, tgt, src, speed, volume, refs, kfs, render_index, visible):
        return {'enable_adjust': True, 'enable_color_correct_adjust': False, 'enable_color_curves': True, 'enable_color_match_adjust': False,
                'enable_color_wheels': True, 'enable_lut': True, 'enable_smart_color_adjust': False, 'last_nonzero_volume': 1.0, 'reverse': False,
                'track_attribute': 0, 'track_render_index': 0, 'visible': visible, 'id': sid, 'material_id': mid, 'target_timerange': tgt,
                'common_keyframes': kfs, 'keyframe_refs': [], 'source_timerange': src, 'speed': speed, 'volume': volume, 'extra_material_refs': refs,
                'is_tone_modify': False, 'render_index': render_index}

    def clip_settings(self, st, flip_h=False, flip_v=False):
        return {'alpha': round(st['opacity'], 9), 'flip': {'horizontal': flip_h, 'vertical': flip_v}, 'rotation': st['rotation'],
                'scale': {'x': st['scale'], 'y': st['scale']}, 'transform': {'x': st['x'], 'y': st['y']}}

    def timing(self, c):
        a = us(c['start'])
        return a, us(c['start'] + c['duration']) - a

    def video_segment(self, ti, track, ci, c, render_index, nxt):
        sid = uid(self.name, ti, ci, c['id'], 'seg')
        start, dur = self.timing(c)
        hidden = c['hidden'] or track['hidden']
        if c['solid']:
            reg = self.made_file(f'solid/{c["solid"]}', f'纯色_{c["solid"][1:]}.png', lambda p: png_solid(p, self.W, self.H, c['solid']),
                                 {'width': self.W, 'height': self.H, 'duration': 0, 'has_audio': False})
            photo, src_in, speed = True, 0.0, 1.0
            self.note('纯色片段做成了一张纯色图片')
        elif kind_of(c['media'], self.tl['media']) == 'image':
            reg, photo, src_in, speed = self.media_file(c['media']), True, 0.0, 1.0
        elif c['freeze']:
            reg, photo, src_in, speed = self.still(c['media'], c['in']), True, 0.0, 1.0
            self.note('视频定格抽成了一张图片（定格那一帧）')
        else:
            reg, photo, src_in, speed = self.media_file(c['media']), False, c['in'], c['speed']
            if c['reverse']:
                rv = self.reversed_copy(c)
                if rv:
                    reg, src_in = rv
                    self.note('倒放片段换成了软件做好的倒放副本（正着放）')
                else:
                    self.note('倒放片段没有倒放副本，草稿里是正着放的（先在剪辑页做好倒放再导出）')
        info = reg['info']
        mid = uid(sid, 'mat')
        crop = c['crop'] or {'l': 0, 't': 0, 'r': 0, 'b': 0}
        mat = {'audio_fade': None, 'category_id': '', 'category_name': 'local', 'check_flag': 63487,
               'crop': {'upper_left_x': crop['l'], 'upper_left_y': crop['t'], 'upper_right_x': 1 - crop['r'], 'upper_right_y': crop['t'],
                        'lower_left_x': crop['l'], 'lower_left_y': 1 - crop['b'], 'lower_right_x': 1 - crop['r'], 'lower_right_y': 1 - crop['b']},
               'crop_ratio': 'free', 'crop_scale': 1.0, 'duration': PHOTO_DURATION if photo else us(info['duration']), 'height': info['height'], 'id': mid,
               'local_material_id': reg['lid'], 'material_id': mid, 'material_name': reg['name'], 'media_path': '', 'path': reg['ph'],
               'type': 'photo' if photo else 'video', 'width': info['width'], 'has_audio': (not photo) and info['has_audio'], 'extra_type_option': 0,
               'source_platform': 0, 'aigc_type': 'none', 'reverse_path': '', 'intensifies_path': '',
               'stable': {'time_range': {'start': 0, 'duration': 0}, 'stable_level': 0, 'matrix_path': ''},
               'matting': {'flag': 0, 'path': '', 'interactiveTime': [], 'has_use_quick_brush': False, 'has_use_quick_eraser': False, 'strokes': [],
                           'custom_matting_id': '', 'expansion': 0, 'feather': 0, 'reverse': False},
               'video_algorithm': {'path': '', 'algorithms': [], 'time_range': None}}
        self.mats['videos'].append(mat)
        if c['crop']:
            self.note('裁剪写进了素材的 crop（剪映里裁剪后的摆放没有和剪辑页逐像素核对过）')
        for k in ('brightness', 'contrast', 'saturation'):
            if c[k]:
                self.note('调节（亮度、对比度、饱和度）没带过去，剪映里要自己调')
                break
        src_start = us(src_in)
        src_dur = int(round(dur * speed))
        if not photo and info['duration'] and src_start + src_dur > us(info['duration']) + us(self.step):
            self.note('有片段用到的素材超出了素材的长度（剪映里那一截会是黑的或被截短）')
        offset = (lambda u: src_start + int(round(u * speed * US))) if not photo else (lambda u: int(round(u * US)))
        bg = self.tl['canvas']['background']
        refs = self.video_refs(sid, speed, '' if bg == '#000000' else '#' + bg[1:].upper() + 'FF')
        kfs, st = self.visual_keys(c, sid, offset)
        vol_kfs, fade, vol = ([], None, 0.0) if photo else self.volume_keys(c, sid, offset)
        if fade:
            refs.append(fade)
        if c['transition'] and nxt is not None and abs(nxt['start'] - (c['start'] + c['duration'])) < 0.002:
            nm, res, eff, overlap = TRANSITIONS[c['transition']['kind']]
            refs.append(self._add('transitions', {'category_id': '', 'category_name': '', 'duration': us(min(c['transition']['duration'], c['duration'], nxt['duration'])),
                                                  'effect_id': eff, 'id': uid(sid, 'transition'), 'is_overlap': overlap, 'name': nm, 'platform': 'all',
                                                  'resource_id': res, 'third_resource_id': res, 'path': '', 'request_id': '', 'type': 'transition'}))
            self.note(f'转场（{nm}）用的是剪映自己的同名转场，过渡的算法和剪辑页不完全一样')
        elif c['transition']:
            self.note('转场后面没有紧挨着的片段，没带过去')
        seg = self.segment_base(sid, mid, c, {'start': start, 'duration': dur}, {'start': 0 if photo else src_start, 'duration': dur if photo else src_dur},
                                speed, round(vol, 9), refs, kfs + vol_kfs, render_index, not hidden)
        seg.update(clip=self.clip_settings(st, c['flip_h'], c['flip_v']), uniform_scale={'on': True, 'value': 1.0},
                   hdr_settings={'intensity': 1.0, 'mode': 1, 'nits': 1000}, source='segmentsourcenormal', render_timerange={'start': 0, 'duration': 0})
        return seg

    def reversed_copy(self, c):
        m = self.tl['media'].get(c['media']) if isinstance(self.tl['media'].get(c['media']), dict) else {}
        a, b = c['in'], c['in'] + c['duration'] * c['speed']
        for r in m.get('reversed') or []:
            if not isinstance(r, dict) or not isinstance(r.get('file'), str):
                continue
            f, ln = num(r.get('from'), -1), num(r.get('len'), 0)
            if f <= a + 0.002 and f + ln >= b - 0.002 and safe_rel(r['file']) and (self.work / r['file']).is_file():
                if self.pack:
                    check_picture(self.work, c['media'], f, ln)
                reg = self.media_file(r['file'])
                return reg, max(0.0, f + ln - b)
        return None

    def audio_segment(self, ti, track, ci, c, render_index):
        sid = uid(self.name, ti, ci, c['id'], 'seg')
        start, dur = self.timing(c)
        reg = self.media_file(c['media'])
        if reg['kind'] == 'image':
            raise Bad(f'声音轨上第 {ci + 1} 个片段放的是图片 {c["media"]}，剪映里放不了。')
        mid = uid(sid, 'mat')
        info = reg['info']
        self.mats['audios'].append({'app_id': 0, 'category_id': '', 'category_name': 'local', 'check_flag': 3, 'copyright_limit_type': 'none',
                                    'duration': us(info['duration']), 'effect_id': '', 'formula_id': '', 'id': mid, 'local_material_id': reg['lid'],
                                    'music_id': mid, 'name': reg['name'], 'path': reg['ph'], 'source_platform': 0, 'type': 'extract_music', 'wave_points': []})
        speed = c['speed']
        src_start, src_dur = us(c['in']), int(round(dur * speed))
        if info['duration'] and src_start + src_dur > us(info['duration']) + us(self.step):
            self.note('有片段用到的素材超出了素材的长度（剪映里那一截会是黑的或被截短）')
        if c['freeze']:
            self.note('声音轨上的定格片段在剪映里照常放声音')
        offset = lambda u: src_start + int(round(u * speed * US))
        refs = [self.speed_ref(sid, speed)]
        kfs, fade, vol = self.volume_keys(c, sid, offset)
        if fade:
            refs.append(fade)
        seg = self.segment_base(sid, mid, c, {'start': start, 'duration': dur}, {'start': src_start, 'duration': src_dur}, speed, round(vol, 9), refs, kfs,
                                render_index, not (c['hidden'] or track['hidden']))
        seg.update(clip=None, hdr_settings=None)
        return seg

    def text_segment(self, ti, track, ci, c, render_index):
        sid = uid(self.name, ti, ci, c['id'], 'seg')
        start, dur = self.timing(c)
        mid = uid(sid, 'mat')
        text = c['text']
        style = {'fill': {'alpha': 1.0, 'content': {'render_type': 'solid', 'solid': {'alpha': 1.0, 'color': rgb(c['color'])}}},
                 'range': [0, len(text.encode('utf-16-le')) // 2], 'size': c['size'], 'bold': c['bold'], 'italic': c['italic'], 'underline': c['underline'],
                 'strokes': []}
        flag = 7
        mat = {'id': mid, 'typesetting': 0, 'alignment': {'left': 0, 'center': 1, 'right': 2}[c['align']], 'letter_spacing': 0.0, 'line_spacing': 0.02,
               'line_feed': 1, 'line_max_width': c['line_width'], 'force_apply_line_max_width': False, 'type': 'subtitle', 'global_alpha': 1.0,
               'text_color': c['color'], 'text_alpha': 1.0, 'text_size': 30, 'font_size': c['size']}
        if c['stroke_width'] > 0:
            style['strokes'] = [{'content': {'render_type': 'solid', 'solid': {'alpha': 1.0, 'color': rgb(c['stroke_color'])}}, 'width': round(c['stroke_width'] * 0.2, 6), 'mode': 0}]
            mat.update(border_color=c['stroke_color'], border_width=round(c['stroke_width'] * 0.2, 6), border_alpha=1.0, border_mode=0)
            flag |= 8
        if c['bg_alpha'] > 0:
            mat.update(background_style=1, background_color=c['bg_color'], background_alpha=c['bg_alpha'], background_round_radius=0.0,
                       background_height=0.14, background_width=0.14, background_horizontal_offset=0.0, background_vertical_offset=0.0)
            flag |= 16
        else:
            mat.update(background_style=0, background_color='', background_alpha=1.0)
        if c['shadow'] > 0:
            ang = -c['shadow_angle']   # 软件里 0 度向右、90 度向下（顺时针）；剪映里 -45 是右下（逆时针为正）
            rad = math.radians(ang)
            style['shadows'] = [{'alpha': c['shadow'], 'angle': ang, 'distance': 5.0, 'diffuse': 0.025, 'content': {'render_type': 'solid', 'solid': {'color': rgb(c['shadow_color'])}},
                                 'thickness_projection_angle': ang, 'thickness_projection_enable': False, 'thickness_projection_distance': 0}]
            mat.update(has_shadow=True, shadow_alpha=c['shadow'], shadow_color=c['shadow_color'], shadow_angle=ang, shadow_distance=5.0, shadow_smoothing=0.45,
                       shadow_point={'x': round(0.9 * math.cos(rad), 6), 'y': round(0.9 * math.sin(rad), 6)})
            flag |= 32
        if c['font']:
            self.font_missing.add(c['font'])
        mat['check_flag'] = flag
        mat['content'] = json.dumps({'styles': [style], 'text': text}, ensure_ascii=False)
        self.mats['texts'].append(mat)
        offset = lambda u: int(round(u * US))
        kfs, st = self.visual_keys(c, sid, offset)
        seg = self.segment_base(sid, mid, c, {'start': start, 'duration': dur}, None, 1.0, 1.0, [], kfs, render_index, not (c['hidden'] or track['hidden']))
        seg.update(clip=self.clip_settings(st), uniform_scale={'on': True, 'value': 1.0})
        return seg

    # 整份 -------------------------------------------------------
    def content(self):
        tl = self.tl
        order = [t for t in tl['tracks'] if t['kind'] == 'video' and t['main']] + [t for t in tl['tracks'] if t['kind'] == 'video' and not t['main']] \
            + [t for t in tl['tracks'] if t['kind'] == 'audio'] + [t for t in tl['tracks'] if t['kind'] == 'text']
        vids = [t for t in tl['tracks'] if t['kind'] == 'video']
        if vids and not vids[0]['main']:
            self.note('主轨不是最下面那条画面轨：剪映的主轨总在最下面，草稿里把主轨放到了最下面，画面上下顺序可能和剪辑页不同')
        tracks = []
        for ri, t in enumerate(order):
            ti = tl['tracks'].index(t)
            segs = []
            for ci, c in enumerate(t['clips']):
                if t['kind'] == 'video':
                    segs.append(self.video_segment(ti, t, ci, c, ri, t['clips'][ci + 1] if ci + 1 < len(t['clips']) else None))
                elif t['kind'] == 'audio':
                    segs.append(self.audio_segment(ti, t, ci, c, ri))
                else:
                    segs.append(self.text_segment(ti, t, ci, c, ri))
            if t['muted'] and t['kind'] != 'text':
                self.note('静音的轨道在剪映里也是静音（轨道 attribute）')
            if t['hidden']:
                self.note('隐藏的轨道：草稿里把这条轨上的片段都设成不显示')
            tracks.append({'attribute': 1 if t['muted'] and t['kind'] != 'text' else 0, 'flag': 0, 'id': uid(self.name, 'track', ti), 'is_default_name': not t['name'],
                           'name': t['name'], 'segments': segs, 'type': t['kind']})
        if self.font_missing:
            self.note('文字指定的字体（' + '、'.join(sorted(self.font_missing)) + '）没带过去，剪映里显示成它的默认字体')
        if self.mkv:
            self.note('用到了 mkv 片源（剪映 11.5 及以前读不出画面，草稿检查也会拦）；要给 11.5 用，先转封装成 mp4 再放进时间线')
        duration = max([s['target_timerange']['start'] + s['target_timerange']['duration'] for t in tracks for s in t['segments']] or [0])
        self.tid = uid(self.name, 'timeline')
        mats = {k: v for k, v in self.mats.items()}
        for k in ('effects', 'stickers', 'filters', 'material_animations', 'beats', 'loudnesses', 'drafts', 'video_effects', 'masks', 'flowers',
                  'chromas', 'color_curves', 'hsl', 'images', 'log_color_wheels', 'manual_deformations', 'plugin_effects', 'primary_color_wheels',
                  'realtime_denoises', 'shapes', 'smart_crops', 'tail_leaders', 'text_templates', 'time_marks', 'vocal_beautifys', 'ai_translates',
                  'audio_balances', 'audio_effects', 'audio_pannings', 'audio_pitch_shifts', 'digital_humans', 'green_screens', 'handwrites',
                  'material_colors', 'multi_language_refs', 'placeholders', 'smart_relights'):
            mats.setdefault(k, [])
        self.duration = duration
        return {'canvas_config': {'width': self.W, 'height': self.H, 'ratio': 'original'}, 'color_space': 0,
                'config': {'adjust_max_index': 1, 'attachment_info': [], 'combination_max_index': 1, 'export_range': None, 'extract_audio_last_index': 1,
                           'lyrics_recognition_id': '', 'lyrics_sync': True, 'lyrics_taskinfo': [], 'maintrack_adsorb': False, 'material_save_mode': 0,
                           'multi_language_current': 'none', 'multi_language_list': [], 'multi_language_main': 'none', 'multi_language_mode': 'none',
                           'original_sound_last_index': 1, 'record_audio_last_index': 1, 'sticker_max_index': 1, 'subtitle_keywords_config': None,
                           'subtitle_recognition_id': '', 'subtitle_sync': True, 'subtitle_taskinfo': [], 'system_font_list': [], 'video_mute': False,
                           'zoom_info_params': None},
                'cover': None, 'create_time': 0, 'duration': duration, 'extra_info': None, 'fps': self.fps, 'free_render_index_mode_on': False,
                'group_container': None, 'id': self.tid, 'keyframe_graph_list': [],
                'keyframes': {'adjusts': [], 'audios': [], 'effects': [], 'filters': [], 'handwrites': [], 'stickers': [], 'texts': [], 'videos': []},
                'last_modified_platform': {'app_id': 3704, 'app_source': 'lv', 'app_version': '5.9.0', 'os': 'windows'},
                'platform': {'app_id': 3704, 'app_source': 'lv', 'app_version': '5.9.0', 'os': 'windows'},
                'materials': mats, 'mutable_config': None, 'name': '', 'new_version': '110.0.0', 'relationships': [], 'render_index_track_mode_on': False,
                'retouch_cover': None, 'source': 'default', 'static_cover_image_path': '', 'time_marks': None, 'tracks': tracks, 'update_time': 0,
                'version': 360000}

    def meta(self, now):
        def entry(reg, mt):
            info = reg['info']
            return {'ai_group_type': '', 'create_time': now, 'duration': PHOTO_DURATION if mt == 'photo' else us(info['duration']), 'enter_from': 0,
                    'extra_info': reg['name'], 'file_Path': reg['ph'], 'height': 0 if mt == 'music' else info['height'], 'id': uid('meta', reg['ph']),
                    'import_time': now, 'import_time_ms': -1, 'item_source': 1, 'material_color_tag': '', 'md5': '', 'metetype': mt,
                    'roughcut_time_range': {'duration': -1, 'start': -1}, 'sub_time_range': {'duration': -1, 'start': -1}, 'type': 0,
                    'width': 0 if mt == 'music' else info['width']}
        used = {}
        for reg in self.files.values():
            used[reg['ph']] = entry(reg, {'video': 'video', 'audio': 'music', 'image': 'photo'}[reg['kind']])
        groups = [{'type': t, 'value': list(used.values()) if t == 0 else []} for t in (0, 1, 2, 3, 6, 7, 8)]
        return {'cloud_draft_cover': False, 'cloud_draft_sync': False, 'cloud_package_completed_time': '', 'draft_cloud_capcut_purchase_info': '',
                'draft_cloud_last_action_download': False, 'draft_cloud_package_type': '', 'draft_cloud_purchase_info': '', 'draft_cloud_template_id': '',
                'draft_cloud_tutorial_info': '', 'draft_cloud_videocut_purchase_info': '', 'draft_cover': 'draft_cover.jpg', 'draft_deeplink_url': '',
                'draft_enterprise_info': {'draft_enterprise_extra': '', 'draft_enterprise_id': '', 'draft_enterprise_name': '', 'enterprise_material': []},
                'draft_fold_path': '', 'draft_id': uid(self.name, 'draft'), 'draft_is_ai_shorts': False, 'draft_is_article_video_draft': False,
                'draft_is_from_deeplink': 'false', 'draft_is_invisible': False, 'draft_json_file': '', 'draft_materials': groups, 'draft_materials_copied_info': [],
                'draft_name': self.out.name, 'draft_new_version': '', 'draft_removable_storage_device': '', 'draft_root_path': '', 'draft_segment_extra_info': [],
                'draft_timeline_materials_size_': 0, 'draft_type': '', 'tm_draft_cloud_completed': '', 'tm_draft_cloud_modified': 0,
                'tm_draft_create': now * US, 'tm_draft_modified': now * US, 'tm_draft_removed': 0, 'tm_duration': self.duration}

    def write(self, now=None):
        now = int(now if now is not None else time.time())
        content = self.content()
        self.place_used(content)
        text = json.dumps(content, ensure_ascii=False)
        tid = self.tid
        w = lambda rel, s: (self.out / rel).write_bytes(s.encode('utf-8'))
        for rel in ('draft_content.json', 'draft_content.json.bak', 'template-2.tmp'):
            w(rel, text)
        (self.out / 'Timelines' / tid).mkdir(parents=True, exist_ok=True)
        for rel in ('draft_content.json', 'draft_content.json.bak', 'template.json', 'template-2.tmp'):
            w(f'Timelines/{tid}/{rel}', text)
        nowus = now * US
        w('Timelines/project.json', json.dumps({'config': {'color_space': -1, 'mixed_track_mode_on': False, 'render_index_track_mode_on': False,
                                                           'use_float_render': False}, 'create_time': nowus, 'id': uid(self.name, 'project'),
                                                'main_timeline_id': tid, 'timelines': [{'create_time': nowus, 'id': tid, 'is_marked_delete': False,
                                                                                        'name': '时间线01', 'update_time': nowus}],
                                                'update_time': nowus, 'version': 0}, ensure_ascii=False))
        w('timeline_layout.json', json.dumps({'activeTimeline': tid, 'dockItems': [{'dockIndex': 0, 'ratio': 1, 'timelineIds': [tid], 'timelineNames': ['时间线01']}],
                                              'layoutOrientation': 1}, ensure_ascii=False))
        for rel, val in {'performance_opt_info.json': {'manual_cancle_precombine_segs': None, 'need_auto_precombine_segs': None},
                         'draft_agency_config.json': {'is_auto_agency_enabled': False, 'is_auto_agency_popup': False, 'is_single_agency_mode': False,
                                                      'marterials': None, 'use_converter': False, 'video_resolution': 720},
                         'draft_biz_config.json': {'timeline_settings': {tid: {'linkage_enabled': False}}}, 'key_value.json': {},
                         'draft_virtual_store.json': {'draft_materials': [], 'draft_virtual_store': [{'type': 0, 'value': []}, {'type': 1, 'value': []},
                                                                                                    {'type': 2, 'value': []}]}}.items():
            w(rel, json.dumps(val, ensure_ascii=False))
        # 剪映看到 draft_meta_info.json 才当它是一份完整草稿，所以最后写
        w('draft_meta_info.json', json.dumps(self.meta(now), ensure_ascii=False))
        return content


def build(doc, work, out, *, name=None, mode='copy', ffmpeg=None, ffprobe=None, now=None, pack=False):
    """doc：时间线文件读出来的字典；work：项目文件夹；out：草稿文件夹（要不存在或是空的）。回 (draft_content, Writer)。"""
    tl = read_timeline(doc)
    out.mkdir(parents=True, exist_ok=True)
    wr = Writer(tl, Path(work), Path(out), name or tl['name'], mode, ffmpeg, ffprobe, pack)
    content = wr.write(now)
    return content, wr


def _cuts(doc):
    """按轨核对素材及源区间、落点。忽略缓存、时间戳等无关字段。"""
    files = {m.get('id'): (m.get('path'), m.get('video_id')) for k in ('videos', 'audios')
             for m in doc.get('materials', {}).get(k, [])}
    return [(t.get('type'), [(s.get('material_id'), files.get(s.get('material_id')), s.get('source_timerange'),
                             s.get('target_timerange'), s.get('speed', 1), s.get('reverse', False))
                            for s in t.get('segments', [])]) for t in doc.get('tracks', []) if t.get('type') in ('video', 'audio')]


def _captions(doc):
    """只比对实际使用的文字及其出现时间，忽略排版缓存。"""
    def text(item):
        value = item.get('content', item.get('text', ''))
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return value
        return value.get('text', value) if isinstance(value, dict) else value
    items = {m.get('id'): text(m) for m in doc.get('materials', {}).get('texts', []) if isinstance(m, dict)}
    return [[(s.get('target_timerange'), items.get(s.get('material_id'))) for s in t.get('segments', [])]
            for t in doc.get('tracks', []) if t.get('type') == 'text']


def self_check(out, notices=None):
    """写完自己核一遍：编号对得上、引用都在、素材文件都在草稿文件夹里、没写死盘符。回问题列表（空就是没问题）。"""
    errs = []
    try:
        c = json.loads((out / 'draft_content.json').read_text(encoding='utf-8'))
        pj = json.loads((out / 'Timelines' / 'project.json').read_text(encoding='utf-8'))
        lay = json.loads((out / 'timeline_layout.json').read_text(encoding='utf-8'))
        meta = json.loads((out / 'draft_meta_info.json').read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        return [f'草稿文件读不回来：{e}']
    if not (c.get('id') == pj.get('main_timeline_id') == lay.get('activeTimeline')):
        errs.append('时间线编号三处不一致')
    try:
        other = json.loads((out / 'Timelines' / c['id'] / 'draft_content.json').read_text('utf-8-sig'))
        if other.get('id') != c['id'] or _cuts(c) != _cuts(other):
            errs.append('Timelines 主时间线副本和根文件的剪法不一致')
        if notices is not None and _captions(c) != _captions(other):
            notices.append('主时间线副本和根文件的字幕不一致，请在剪映里确认。')
    except (OSError, ValueError, TypeError, AttributeError):
        errs.append('Timelines 下少了内容副本或副本读不出来')
    ids = {m['id'] for v in c['materials'].values() if isinstance(v, list) for m in v if isinstance(m, dict) and 'id' in m}
    for t in c['tracks']:
        for s in t['segments']:
            for r in [s['material_id'], *s.get('extra_material_refs', [])]:
                if r not in ids:
                    errs.append(f'片段引用了不存在的编号 {r}')
    for k in ('videos', 'audios'):
        for m in c['materials'][k]:
            p = m.get('path', '')
            if not p.startswith(PLACEHOLDER + '/'):
                errs.append(f'素材路径不是占位符：{p}')
            elif not (out / p[len(PLACEHOLDER) + 1:]).is_file() or not (out / p[len(PLACEHOLDER) + 1:]).stat().st_size:
                errs.append(f'素材不在草稿文件夹里或文件是空的：{p[len(PLACEHOLDER) + 1:]}')
    if not any(g.get('value') for g in meta.get('draft_materials', [])) and (c['materials']['videos'] or c['materials']['audios']):
        errs.append('素材没登记进 draft_meta_info.json')
    raw = (out / 'draft_content.json').read_bytes()
    if re.search(rb'(?<![A-Za-z0-9])[A-Za-z]:[\\/]', raw):
        errs.append('草稿里写死了盘符路径')
    return errs
