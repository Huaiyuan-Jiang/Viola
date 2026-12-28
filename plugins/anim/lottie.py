"""「图形动画」模板：成员用一份图形说明 JSON 写这一场（文字、线条、框、圆，带关键帧、线一笔画出来、字一个一个出来），
软件把它翻成 Lottie，交给 ThorVG（官方网页版，WebGL）在 HyperFrames 里画。

图形说明的写法和剪辑页时间线一样（坐标、字号、关键帧、六种曲线同 shell/cut/model.js、text.js），写法全文见 anim list 和 HELP：
- 顶层 {"items": [片段, ...]}（也认时间线的 {"tracks": [{"clips": [...]}]}，只认其中的文字和形状片段；排在后面的画在上面）。
- 每个片段有 start、duration（本场里的秒；放到场尾以后的部分不画），x、y（-1 到 1，0 是画面中心，y 往上为正，1 是半个画面），
  scale、rotation（度）、opacity（0 到 1），alpha_in、alpha_out（渐显渐隐的秒数，配 alpha_in_from、alpha_out_to、alpha_in_curve、alpha_out_curve），
  keys（关键帧：{属性: [[片段里的秒, 值, 曲线名?], ...]}，曲线名 linear、in、out、in_out、power_up、power_down 或 bezier:a:b）。
- 文字片段：text、size（字号，同剪辑页）、color、bold、align（left、center、right）、stroke_color、stroke_width（同剪辑页）、line_width（折行宽，画面宽的几成）、
  reveal（{"by": "char" 或 "word", "from": 秒, "to": 秒, "curve": 曲线名}：一个字一个字出来）。
- 形状片段：shape 写 {"path": [[x, y], ...], "closed": false}、{"rect": [宽, 高], "round": 圆角} 或 {"ellipse": [宽, 高]}（画面单位，宽按半个画面宽，高按半个画面高），
  stroke_color、stroke_width（短边的几成）、fill_color，trim_start、trim_end、trim_offset（修剪路径，0 到 1：线一笔画出来就给 trim_end 从 0 到 1 打关键帧）。

翻译时能精确翻的曲线（linear、in、out、bezier）翻成 Lottie 贝塞尔，in_out 拆两截，power_up、power_down 和截过的曲线逐帧烘成直线关键帧。
渐显渐隐照剪辑页的 alphaAt（不透明度乘开头渐显乘结尾渐隐）逐帧烘。逐字出来用每行一张蒙版逐帧开（ThorVG 1.1.4 的文字范围选择器不按字分开，实测整段要么全选要么全不选）。
字宽用随软件带的字体的真实步进宽（字宽表），表里没有的字按剪辑页的估算。
字体：随软件带的 Noto Sans SC（思源黑体同源，SIL OFL）常规和粗体，截成常用 6914 字；用到字体里没有的字，检查时说出来。
"""
import errno
import json
import math
import os
import re
import shutil
import time
from pathlib import Path

from .temp_folder import TempFolder

HERE = Path(__file__).resolve().parent
VENDOR = HERE / 'vendor' / 'thorvg'
FONTS = {False: 'NotoSansSC-Regular.ttf', True: 'NotoSansSC-Bold.ttf'}
CHARS = VENDOR / 'NotoSansSC-字表.txt'
WIDTHS = VENDOR / 'NotoSansSC-字宽.json'
TEMPLATE = '图形动画'
LINE = '矢量图形动画：线条一笔画出来、框和圈、箭头、字一个一个出来、带关键帧移动缩放（ThorVG 画，WebGL）。写一份图形说明 JSON，--text graphic=图形/名字.json'
CURVES = ('linear', 'in', 'out', 'in_out', 'power_up', 'power_down')
EXACT = {'linear': (1 / 3, 2 / 3), 'in': (0.0, 0.0), 'out': (1.0, 1.0)}   # 纵坐标手柄（横坐标固定 1/3、2/3，剪辑页的曲线参数就是时间进度）
BEZIER = re.compile(r'^bezier:(0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?):(0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?)$')
KEYABLE = {'x': (-50, 50), 'y': (-50, 50), 'scale': (0.01, 20), 'rotation': (-36000, 36000), 'opacity': (0, 1),
           'trim_start': (0, 1), 'trim_end': (0, 1), 'trim_offset': (-10, 10)}
COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')
COMMON = {'start', 'duration', 'x', 'y', 'scale', 'rotation', 'opacity', 'keys', 'id', 'alpha_in', 'alpha_out', 'alpha_in_from', 'alpha_out_to',
          'alpha_in_curve', 'alpha_out_curve', 'alpha_in_part', 'alpha_out_part'}
TEXT_KEYS = COMMON | {'text', 'size', 'color', 'bold', 'align', 'stroke_color', 'stroke_width', 'line_width', 'reveal'}
SHAPE_KEYS = COMMON | {'shape', 'stroke_color', 'stroke_width', 'fill_color', 'trim_start', 'trim_end', 'trim_offset'}
WEBGL_SCENES = 12   # 一段动画里用 WebGL 的场（图形动画、3D）超过这么多，浏览器可能收回前面场的画布，画成空白
EXAMPLE = {   # 按 4 秒写的；放进别的时长的场时用 example(dur) 等比缩放
    'items': [
        {'start': 0, 'duration': 4, 'shape': {'rect': [1.1, 0.5], 'round': 0.04}, 'y': 0.05, 'stroke_color': '#ffd24a', 'stroke_width': 0.006,
         'keys': {'trim_end': [[0.2, 0, 'out'], [1.4, 1]]}},
        {'start': 0.3, 'duration': 3.7, 'text': '这里写标题', 'size': 11, 'bold': True, 'color': '#ffffff', 'y': 0.12,
         'reveal': {'by': 'char', 'from': 0.2, 'to': 1.4, 'curve': 'out'}},
        {'start': 0.6, 'duration': 3.4, 'shape': {'path': [[-0.42, 0], [0.42, 0]]}, 'y': -0.12, 'stroke_color': '#ffffff', 'stroke_width': 0.008,
         'keys': {'trim_start': [[0, 0.5, 'out'], [0.8, 0]], 'trim_end': [[0, 0.5, 'out'], [0.8, 1]]}},
    ]
}


def example(dur):
    """按这一场的时长缩放的例子（例子是按 4 秒写的，场短了照比例缩，长了不拉长）。"""
    k = min(1.0, float(dur) / 4)
    out = json.loads(json.dumps(EXAMPLE))
    for c in out['items']:
        c['start'] = round(c['start'] * k, 3)
        c['duration'] = round(float(dur) - c['start'], 3)
        for rows in c.get('keys', {}).values():
            for row in rows:
                row[0] = round(row[0] * k, 3)
        if 'reveal' in c:
            c['reveal']['from'] = round(c['reveal']['from'] * k, 3)
            c['reveal']['to'] = round(c['reveal']['to'] * k, 3)
    return out


# ---------------- 曲线（同 shell/cut/model.js 的 curve、part） ----------------

def curve(name, p):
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
    m = isinstance(name, str) and BEZIER.match(name)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        return p * (3 * (1 - p) * ((1 - p) * a + p * b) + p * p)
    return p


def part(name, p0, p1, s):
    s = min(1.0, max(0.0, s))
    if not name or name == 'linear':
        return s
    p0, p1 = 0.0 if p0 is None else p0, 1.0 if p1 is None else p1
    e0, e1 = curve(name, p0), curve(name, p1)
    return (curve(name, p0 + (p1 - p0) * s) - e0) / (e1 - e0) if e1 - e0 > 1e-12 else s


def handles_of(name):
    if not isinstance(name, str):
        return None
    if name in EXACT:
        return EXACT[name]
    m = BEZIER.match(name)
    return (float(m.group(1)), float(m.group(2))) if m else None


def curve_ok(name):
    return isinstance(name, str) and (name in CURVES or handles_of(name) is not None)


# ---------------- 读和查图形说明 ----------------

def _linked(path):
    import stat
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003


def read_graphic(text, folder):
    """--text graphic=图形/名字.json（相对这个动画的文件夹）。回 (路径, 内容)。文件不在时回 (路径, None)。"""
    rel = str((text or {}).get('graphic', '') or '').replace('\\', '/').strip()
    if not rel or not rel.lower().endswith('.json') or rel.startswith('/') or ':' in rel or '..' in rel.split('/'):
        raise ValueError(f'{TEMPLATE} 要写 --text graphic=图形说明的路径（相对这个动画的文件夹，.json），比如 --text graphic=图形/01.json')
    parts = [x for x in rel.split('/') if x not in ('', '.')]
    if parts[0] in ('素材', '场景') or parts[-1] in ('分镜.json',) or any(p.startswith('.') for p in parts):
        raise ValueError(f'图形说明 {rel} 和软件自己的文件放在一起了（素材/、场景/、分镜.json 是软件写的）。换个地方，比如 图形/01.json。')
    root = Path(folder).resolve()
    cur = root
    for part_ in parts:
        cur = cur / part_
        if _linked(cur):
            raise ValueError(f'图形说明 {rel} 路上的 {part_} 是链接或目录联接，指到了别处，不碰。请把它换成普通文件夹。')
    if root not in cur.resolve().parents:
        raise ValueError(f'图形说明 {rel} 出了这个动画的文件夹，不碰。')
    if cur.exists() and not cur.is_file():
        raise ValueError(f'图形说明 {rel} 是个文件夹，不是 .json 文件。换一个文件名。')
    if not cur.is_file():
        return cur, None
    if cur.stat().st_size > 256 * 1024:
        raise ValueError(f'图形说明 {rel} 超过 256 KB，拆成几场。')
    try:
        return cur, json.loads(cur.read_text(encoding='utf-8-sig'))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f'图形说明 {rel} 不是合法的 JSON：{error}')


def _show(v):
    return json.dumps(v, ensure_ascii=False)[:60]


def clips_of(doc):
    """[(位置, 片段)]：items 一个一条；tracks 照时间线（排在后面的轨道画在上面），只要文字和形状片段。"""
    if not isinstance(doc, dict):
        raise ValueError('图形说明要写成 {"items": [片段, ...]}。')
    if isinstance(doc.get('items'), list):
        return [(f'items 第 {i + 1} 个', c) for i, c in enumerate(doc['items'])]
    if isinstance(doc.get('tracks'), list):
        out = []
        for ti, t in enumerate(doc['tracks']):
            if not isinstance(t, dict) or not isinstance(t.get('clips', []), list):
                raise ValueError(f'tracks 第 {ti + 1} 条要写成 {{"clips": [片段, ...]}}。')
            for ci, c in enumerate(t.get('clips', [])):
                if isinstance(c, dict) and (isinstance(c.get('text'), str) or isinstance(c.get('shape'), dict)):
                    out.append((f'tracks 第 {ti + 1} 条第 {ci + 1} 段', c))
        return out
    raise ValueError('图形说明里要有 items（片段的列表），比如 {"items": [{"start": 0, "duration": 3, "text": "标题"}]}。')


def _num(v, where, lo, hi):
    if type(v) not in (int, float) or not math.isfinite(v) or not lo <= v <= hi:
        raise ValueError(f'{where} 要是 {lo:g} 到 {hi:g} 之间的数，写的是 {_show(v)}。')
    return float(v)


def _color(v, where):
    if not isinstance(v, str) or not COLOR.match(v):
        raise ValueError(f'{where} 要写成 #rrggbb 的颜色，比如 #ffd24a，写的是 {_show(v)}。')


def _curve(v, where):
    if not curve_ok(v):
        raise ValueError(f'{where} 写 {"、".join(CURVES)} 之一，或 bezier:a:b（a、b 是 0 到 1 的数，比如 bezier:0.2:0.8），写的是 {_show(v)}。')


def _bool(v, where):
    if type(v) is not bool:
        raise ValueError(f'{where} 写 true 或 false（不带引号），写的是 {_show(v)}。')


def validate(doc, dur):
    """查一遍图形说明，有问题 raise ValueError（中文，说清是哪一段哪一项、怎么改）。回 [(位置, 片段)]。
    片段放到场尾以后的部分不画（不报错：底下那场改短了，叠在上面的图形动画照样过得去）。"""
    items = clips_of(doc)
    if not items:
        raise ValueError('图形说明里一个文字或形状片段都没有。')
    if len(items) > 60:
        raise ValueError(f'图形说明有 {len(items)} 个片段，太多了（最多 60 个），拆成几场。')
    for where, c in items:
        if not isinstance(c, dict):
            raise ValueError(f'{where} 要写成 {{...}}。')
        has_text, has_shape = 'text' in c, 'shape' in c
        if has_text == has_shape:
            raise ValueError(f'{where} 要么写 text（一段字），要么写 shape（线、框、圆），只写一样。')
        extra = sorted(set(c) - (TEXT_KEYS if has_text else SHAPE_KEYS))
        if extra:
            allowed = '、'.join(sorted((TEXT_KEYS if has_text else SHAPE_KEYS) - {'id'}))
            raise ValueError(f'{where} 有不认识的项 {"、".join(extra)}。{"文字" if has_text else "形状"}片段能写：{allowed}。')
        start = _num(c.get('start', 0), f'{where} 的 start', 0, 600)
        if start >= dur:
            raise ValueError(f'{where} 从 {start:g} 秒开始，这一场只有 {dur:g} 秒。start 改早一点，或者用 anim set 把这一场改长。')
        length = _num(c.get('duration', dur - start), f'{where} 的 duration', 0.05, 600)
        if has_text:
            if not isinstance(c['text'], str) or not c['text'].strip():
                raise ValueError(f'{where} 的 text 要写一段字（带引号），写的是 {_show(c["text"])}。')
            if len(c['text']) > 400:
                raise ValueError(f'{where} 的字太多（{len(c["text"])} 个），一段最多 400 个。')
            _num(c.get('size', 8), f'{where} 的 size', 1, 200)
            if c.get('align', 'center') not in ('left', 'center', 'right'):
                raise ValueError(f'{where} 的 align 写 left、center、right 之一，写的是 {_show(c.get("align"))}。')
            if 'bold' in c:
                _bool(c['bold'], f'{where} 的 bold')
            _num(c.get('stroke_width', 0), f'{where} 的 stroke_width', 0, 1)
            _num(c.get('line_width', 0.82), f'{where} 的 line_width', 0.05, 1)
            rv = c.get('reveal')
            if rv is not None:
                if not isinstance(rv, dict) or rv.get('by', 'char') not in ('char', 'word') or set(rv) - {'by', 'from', 'to', 'curve'}:
                    raise ValueError(f'{where} 的 reveal 写成 {{"by": "char", "from": 秒, "to": 秒, "curve": 曲线名}}（by 写 char 或 word）。')
                a = _num(rv.get('from', 0), f'{where} 的 reveal.from', 0, length)
                b = _num(rv.get('to', min(1.0, length)), f'{where} 的 reveal.to', 0, length)
                if b <= a:
                    raise ValueError(f'{where} 的 reveal.to 要比 reveal.from 晚。')
                _curve(rv.get('curve', 'linear'), f'{where} 的 reveal.curve')
        else:
            sh = c['shape']
            kinds = [k for k in ('path', 'rect', 'ellipse') if isinstance(sh, dict) and k in sh]
            if len(kinds) != 1 or set(sh) - {'path', 'closed', 'rect', 'round', 'ellipse'}:
                raise ValueError(f'{where} 的 shape 写 {{"path": [[x, y], ...]}}（折线，可加 "closed": true 封口）、{{"rect": [宽, 高], "round": 圆角}} 或 {{"ellipse": [宽, 高]}} 其中一样。')
            if 'path' in sh:
                pts = sh['path']
                if not isinstance(pts, list) or not 2 <= len(pts) <= 200 or not all(isinstance(p, list) and len(p) == 2 for p in pts):
                    raise ValueError(f'{where} 的 path 写成 [[x, y], [x, y], ...]，2 到 200 个点。')
                for i, p in enumerate(pts, 1):
                    _num(p[0], f'{where} 的 path 第 {i} 个点的 x', -4, 4)
                    _num(p[1], f'{where} 的 path 第 {i} 个点的 y', -4, 4)
                if 'closed' in sh:
                    _bool(sh['closed'], f'{where} 的 closed')
            else:
                k = kinds[0]
                wh = sh[k]
                if not isinstance(wh, list) or len(wh) != 2:
                    raise ValueError(f'{where} 的 {k} 写成 [宽, 高]。')
                _num(wh[0], f'{where} 的 {k} 宽', 0.001, 8)
                _num(wh[1], f'{where} 的 {k} 高', 0.001, 8)
                _num(sh.get('round', 0), f'{where} 的 round', 0, 4)
            sw = _num(c.get('stroke_width', 0.01), f'{where} 的 stroke_width', 0, 0.2)
            if not (c.get('stroke_color') and sw > 0) and not c.get('fill_color'):
                raise ValueError(f'{where} 画出来看不见：写 stroke_color（线的颜色，stroke_width 不能是 0）或 fill_color（填充色）。')
        for k in ('color', 'stroke_color', 'fill_color'):
            if k in c:
                _color(c[k], f'{where} 的 {k}')
        for k in ('x', 'y', 'scale', 'rotation', 'opacity', 'trim_start', 'trim_end', 'trim_offset'):
            if k in c:
                _num(c[k], f'{where} 的 {k}', *KEYABLE[k])
        for side in ('in', 'out'):
            if f'alpha_{side}' in c:
                _num(c[f'alpha_{side}'], f'{where} 的 alpha_{side}', 0, length)
            if f'alpha_{side}_{"from" if side == "in" else "to"}' in c:
                k = f'alpha_{side}_{"from" if side == "in" else "to"}'
                _num(c[k], f'{where} 的 {k}', 0, 1)
            if f'alpha_{side}_curve' in c:
                _curve(c[f'alpha_{side}_curve'], f'{where} 的 alpha_{side}_curve')
            if f'alpha_{side}_part' in c:
                v = _num(c[f'alpha_{side}_part'], f'{where} 的 alpha_{side}_part', 0, 1)
                if (side == 'in' and v >= 1) or (side == 'out' and v <= 0):
                    raise ValueError(f'{where} 的 alpha_{side}_part 要在 0 到 1 之间（不含 {"1" if side == "in" else "0"}）。')
        keys = c.get('keys', {})
        if not isinstance(keys, dict):
            raise ValueError(f'{where} 的 keys 写成 {{属性: [[秒, 值, 曲线], ...]}}。')
        for prop, rows in keys.items():
            if prop not in KEYABLE or (prop.startswith('trim') and not has_shape):
                raise ValueError(f'{where} 的 keys 里 {prop} 打不了关键帧。能打的：x、y、scale、rotation、opacity，形状还有 trim_start、trim_end、trim_offset。')
            if not isinstance(rows, list) or not rows:
                raise ValueError(f'{where} 的 {prop} 关键帧要是非空列表。')
            last = -1.0
            for i, row in enumerate(rows):
                label = f'{where} 的 {prop} 第 {i + 1} 个关键帧'
                if not isinstance(row, list) or len(row) not in (2, 3, 5):
                    raise ValueError(f'{label}写成 [秒, 值] 或 [秒, 值, 曲线名]。')
                t = _num(row[0], label + '的秒', 0, length)
                _num(row[1], label + '的值', *KEYABLE[prop])
                if t <= last:
                    raise ValueError(f'{label}的秒要比前一个晚。')
                last = t
                if len(row) > 2:
                    if i == len(rows) - 1:
                        raise ValueError(f'{label}是最后一个，不带曲线（曲线写在前一个关键帧上，管它到下一个）。')
                    _curve(row[2], label + '的曲线')
                if len(row) == 5:
                    p0, p1 = _num(row[3], label + '的曲线起点', 0, 1), _num(row[4], label + '的曲线终点', 0, 1)
                    if p0 >= p1:
                        raise ValueError(f'{label}的曲线起点要比终点小。')
    return items


def missing_chars(items):
    """字体里没有的字（按随软件带的字表查）。字表读不到时回空（不挡）。"""
    try:
        have = set(CHARS.read_text(encoding='utf-8'))
    except OSError:
        return ''
    used = set(''.join(c.get('text', '') for _, c in items if isinstance(c.get('text'), str)))
    return ''.join(sorted(ch for ch in used if not ch.isspace() and ch not in have))


# ---------------- 翻成 Lottie ----------------

class Ctx:
    def __init__(self, size, fps, dur=None):
        self.W, self.H = int(size[0]), int(size[1])
        self.fps = float(fps)
        self.dur = dur

    def frame(self, sec):
        return sec * self.fps


def _value_at(rows, base, t):
    """关键帧在片段里第 t 秒的值（同 shell/cut/model.js 的 interp：曲线写在前一个关键帧上，五项的是截过的曲线）。"""
    if not rows:
        return float(base)
    if t <= rows[0][0]:
        return float(rows[0][1])
    for a, b in zip(rows, rows[1:]):
        if t <= b[0]:
            s = (t - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 1.0
            name = a[2] if len(a) > 2 else 'linear'
            e = part(name, a[3], a[4], s) if len(a) == 5 else curve(name, s)
            return float(a[1]) + (float(b[1]) - float(a[1])) * e
    return float(rows[-1][1])


def _baked(ctx, clip, fn, dims):
    """逐帧烘：片段从头到尾每一个整帧一个直线关键帧，值是 fn(片段里的秒)。"""
    t0, length = float(clip.get('start', 0)), float(clip['duration'])
    f0, f1 = ctx.frame(t0), ctx.frame(t0 + length)
    frames = sorted({f0, *range(int(math.ceil(f0)), int(math.floor(f1)) + 1), f1})
    lin = {'o': {'x': [0] * dims, 'y': [0] * dims}, 'i': {'x': [1] * dims, 'y': [1] * dims}}
    out = [dict({'t': f, 's': fn((f - f0) / ctx.fps)}, **lin) for f in frames[:-1]]
    return {'a': 1, 'k': out + [{'t': frames[-1], 's': fn(length)}]}


def animated(ctx, clip, prop, base, conv, dims=1):
    rows = (clip.get('keys') or {}).get(prop)
    if not rows:
        v = conv(clip.get(prop, base))
        return {'a': 0, 'k': v if dims > 1 else v[0]}
    if len(rows) == 1:
        v = conv(rows[0][1])
        return {'a': 0, 'k': v if dims > 1 else v[0]}
    t0 = float(clip.get('start', 0))
    out = []
    for i, row in enumerate(rows):
        t, v = float(row[0]), float(row[1])
        f = ctx.frame(t0 + t)
        if i == len(rows) - 1 or t >= float(clip['duration']):
            out.append({'t': f, 's': conv(v)})
            break
        name = row[2] if len(row) > 2 else 'linear'
        t1, v1 = float(rows[i + 1][0]), float(rows[i + 1][1])
        f1 = ctx.frame(t0 + t1)
        h = handles_of(name) if len(row) < 5 else None
        if h is not None:
            out.append({'t': f, 's': conv(v), 'o': {'x': [1 / 3] * dims, 'y': [h[0]] * dims}, 'i': {'x': [2 / 3] * dims, 'y': [h[1]] * dims}})
        elif name == 'in_out' and len(row) < 5:   # 前半截是 in、后半截是 out，各自精确
            out.append({'t': f, 's': conv(v), 'o': {'x': [1 / 3] * dims, 'y': [0] * dims}, 'i': {'x': [2 / 3] * dims, 'y': [0] * dims}})
            out.append({'t': (f + f1) / 2, 's': conv(v + (v1 - v) * 0.5), 'o': {'x': [1 / 3] * dims, 'y': [1] * dims}, 'i': {'x': [2 / 3] * dims, 'y': [1] * dims}})
        else:   # power_up、power_down、截过的曲线：在两头之间的每一个整帧烘一个直线关键帧，每一帧的值和剪辑页一样
            lin = {'o': {'x': [0] * dims, 'y': [0] * dims}, 'i': {'x': [1] * dims, 'y': [1] * dims}}
            stop = min(f1, ctx.frame(t0 + float(clip['duration'])))
            for fr in sorted({f, *range(int(math.ceil(f)), int(math.ceil(stop)))}):
                if fr < f1:
                    s = (fr - f) / (f1 - f)
                    e = part(name, row[3], row[4], s) if len(row) == 5 else curve(name, s)
                    out.append(dict({'t': fr, 's': conv(v + (v1 - v) * e)}, **lin))
            if stop < f1:
                s = (stop - f) / (f1 - f)
                e = part(name, row[3], row[4], s) if len(row) == 5 else curve(name, s)
                out.append({'t': stop, 's': conv(v + (v1 - v) * e)})
                break
    return {'a': 1, 'k': out}


def rgb(hex_, default='#ffffff'):
    h = hex_ if isinstance(hex_, str) and COLOR.match(hex_) else default
    return [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]


def opacity(ctx, clip):
    """不透明度照剪辑页的 alphaAt：opacity（含关键帧）乘开头渐显、乘结尾渐隐。有渐显渐隐时逐帧烘。"""
    if not (clip.get('alpha_in') or clip.get('alpha_out')):
        return animated(ctx, clip, 'opacity', 1, lambda v: [float(v) * 100])
    rows = (clip.get('keys') or {}).get('opacity')
    base, length = float(clip.get('opacity', 1)), float(clip['duration'])

    def ramp_in(into):
        n = float(clip.get('alpha_in') or 0)
        if not (n > 0 and into < n):
            return 1.0
        frm = float(clip.get('alpha_in_from') or 0)
        return frm + (1 - frm) * part(clip.get('alpha_in_curve'), clip.get('alpha_in_part') or 0, 1, max(0.0, into / n))

    def ramp_out(left):
        n = float(clip.get('alpha_out') or 0)
        if not (n > 0 and left < n):
            return 1.0
        to = float(clip.get('alpha_out_to') or 0)
        p1 = clip.get('alpha_out_part')
        return 1 - (1 - to) * part(clip.get('alpha_out_curve'), 0, 1 if p1 is None else p1, 1 - max(0.0, left / n))

    def at(t):
        return [max(0.0, min(1.0, _value_at(rows, base, t) * ramp_in(t) * ramp_out(length - t))) * 100]
    return _baked(ctx, clip, at, 1)


def transform(ctx, clip, anchor=(0, 0)):
    W, H = ctx.W, ctx.H
    return {'a': {'a': 0, 'k': [anchor[0], anchor[1], 0]},
            'p': {'s': True, 'x': animated(ctx, clip, 'x', 0, lambda v: [W / 2 + float(v) * W / 2]),
                  'y': animated(ctx, clip, 'y', 0, lambda v: [H / 2 - float(v) * H / 2])},
            's': animated(ctx, clip, 'scale', 1, lambda v: [float(v) * 100, float(v) * 100, 100], dims=3),
            'r': animated(ctx, clip, 'rotation', 0, lambda v: [float(v)]),
            'o': opacity(ctx, clip)}


def glyph_width(ch):
    """字宽表里没有的字按剪辑页的估算（中文一个字号宽）。"""
    if '⺀' <= ch <= '鿿' or '＀' <= ch <= '￯' or '　' <= ch <= '〿':
        return 1.0
    if ch == ' ':
        return 0.3
    if ch.isdigit():
        return 0.57
    if ch.isupper():
        return 0.62
    if ch.isalpha():
        return 0.5
    return 0.3 if ch in ".,;:'!|’" else 0.5


_TABLE = {}


def width_of(ch, bold):
    """一个字的步进宽（按字号的几倍）：随软件带的字体的字宽表，表里没有的按估算。"""
    if not _TABLE:
        try:
            _TABLE.update(json.loads(WIDTHS.read_text(encoding='utf-8')))
        except (OSError, ValueError):
            _TABLE['regular'] = _TABLE['bold'] = {}
    return _TABLE['bold' if bold else 'regular'].get(ch, glyph_width(ch))


def wrap_lines(text, px, room, bold=False):
    """同 shell/cut/text.js 的折行：中文一字一断，英文按词断（词和后面的空格一起走），原文里的换行照留。字宽按字体的真实步进宽。"""
    width = lambda t: sum(width_of(c, bold) for c in t) * px
    out = []
    for para in str(text).replace('\r', '').split('\n'):
        line = ''
        for tok in re.findall(r"[A-Za-z0-9'’\-.,!?;:]+\s*|\s+|.", para) or ['']:
            if line and width((line + tok).rstrip()) > room:
                out.append(line.rstrip())
                line = tok.lstrip()
            else:
                line += tok
        out.append(line.rstrip())
    return out


def reveal_masks(ctx, clip, rv, lines, px, lh, just, stroke, bold):
    """逐字（或逐词）出来：每行一张矩形蒙版，逐帧按曲线算到第几个字，蒙版右边开到那个字的右边。
    蒙版左边和显完以后的右边推到画面外很远（字宽算偏一点也不会永久切掉字）；没显完时右边停在下一个字的起点前一点。"""
    units = []
    for k, line in enumerate(lines):
        toks = re.findall(r'\S+\s*|\s+', line) if rv.get('by') == 'word' else list(line)
        w = 0.0
        for tok in toks:
            if tok.strip():
                units.append((k, w + sum(width_of(c, bold) for c in tok.rstrip()) * px))
            w += sum(width_of(c, bold) for c in tok) * px
    widths = [sum(width_of(c, bold) for c in line) * px for line in lines]
    far = 4 * (ctx.W + ctx.H)
    t0, length = float(clip.get('start', 0)), float(clip['duration'])
    f_in, f_out = ctx.frame(t0), ctx.frame(t0 + length)
    last_frame = max(f_in, math.ceil(f_out) - 1)   # 片段最后能看见的那一帧
    f_from = ctx.frame(t0 + float(rv.get('from', 0)))
    f_to = min(ctx.frame(t0 + float(rv.get('to', min(1.0, length)))), last_frame)   # 显完不晚于最后能看见的那一帧
    pad = stroke + 0.1 * px

    def rect(k, w, full):
        x_line = {0: 0.0, 1: -widths[k], 2: -widths[k] / 2}[just]
        y0, y1 = k * lh - 0.95 * px - pad, k * lh + 0.3 * px + pad
        x0 = -far
        x1 = far if full else (x0 if w <= 0 else x_line + w + 0.04 * px)
        return {'c': True, 'v': [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], 'i': [[0, 0]] * 4, 'o': [[0, 0]] * 4}
    frames = sorted({f_in, *[f for f in range(int(math.ceil(f_from)), int(math.floor(f_to)) + 1)], min(float(math.ceil(f_to)), last_frame)})
    keys = {k: [] for k in range(len(lines))}
    last = {}
    for f in frames:
        if f < f_in or f > last_frame:
            continue
        p = 0.0 if f <= f_from else 1.0 if f >= f_to - 1e-6 else (f - f_from) / (f_to - f_from)
        shown = int(math.floor(curve(rv.get('curve', 'linear'), p) * len(units) + 1e-9))
        for k in range(len(lines)):
            mine = [i for i, u in enumerate(units) if u[0] == k]
            got = [units[i][1] for i in mine if i < shown]
            full = bool(mine) and len(got) == len(mine)
            state = ('full',) if full else (max(got) if got else 0.0)
            if last.get(k) != state:
                keys[k].append({'t': f, 's': [rect(k, max(got) if got else 0.0, full)], 'h': 1})
                last[k] = state
    out = []
    for k in range(len(lines)):
        if not keys[k]:
            continue
        rows = keys[k]
        if len(rows) > 1:
            if f_out > rows[-1]['t']:
                rows = rows + [{'t': f_out, 's': rows[-1]['s']}]
            pt = {'a': 1, 'k': rows}
        else:
            pt = {'a': 0, 'k': rows[0]['s'][0]}
        out.append({'nm': f'reveal{k}', 'mode': 'a', 'inv': False, 'o': {'a': 0, 'k': 100}, 'x': {'a': 0, 'k': 0}, 'pt': pt})
    return out


def font_name(bold):
    return FONTS[bool(bold)].rsplit('.', 1)[0]


def text_layer(ctx, clip, ind):
    W, H = ctx.W, ctx.H
    bold = bool(clip.get('bold'))
    px = float(clip.get('size', 8)) * 7.5 * min(W, H) / 1080
    lines = wrap_lines(clip['text'], px, float(clip.get('line_width', 0.82)) * W, bold)
    lh = 1.25 * px
    just = {'left': 0, 'right': 1, 'center': 2}[clip.get('align', 'center')]
    max_w = max([sum(width_of(c, bold) for c in line) * px for line in lines] or [0.0])
    # 剪辑页把整块字的中心摆在 x、y、按中心转：左对齐的字从图层原点往右排，锚点挪到半个块宽；右对齐反过来。字身上下沿是估的
    anchor = ({0: max_w / 2, 1: -max_w / 2, 2: 0.0}[just], ((len(lines) - 1) * lh + 0.2 * px - 0.8 * px) / 2)
    doc = {'s': px, 'f': font_name(bold), 't': '\r'.join(lines), 'j': just, 'tr': 0, 'lh': lh, 'ls': 0, 'fc': rgb(clip.get('color'), '#ffffff')}
    sw = float(clip.get('stroke_width') or 0) * px * 0.6   # 同剪辑页：描边画笔宽 0.6 倍 stroke_width × 字号，压在字下面（露出外面一半）
    if sw > 0:
        doc.update(sc=rgb(clip.get('stroke_color'), '#000000'), sw=sw, of=False)
    layer = {'ty': 5, 'ind': ind, 'nm': f'text{ind}', 'ip': ctx.frame(clip.get('start', 0)), 'op': ctx.frame(clip.get('start', 0) + clip['duration']),
             'st': 0, 'ks': transform(ctx, clip, anchor),   # st 一律 0：图层时间就是整场时间，关键帧按整场帧号写
             't': {'d': {'k': [{'s': doc, 't': 0}]}, 'p': {}, 'm': {'g': 1, 'a': {'a': 0, 'k': [0, 0]}}, 'a': []}}
    if isinstance(clip.get('reveal'), dict):
        layer['masksProperties'] = reveal_masks(ctx, clip, clip['reveal'], lines, px, lh, just, sw / 2, bold)
    return layer


def shape_layer(ctx, clip, ind):
    W, H = ctx.W, ctx.H
    sh, sx, sy = clip['shape'], W / 2, H / 2
    if 'path' in sh:
        pts = [[float(x) * sx, -float(y) * sy] for x, y in sh['path']]
        geo = {'ty': 'sh', 'ks': {'a': 0, 'k': {'c': sh.get('closed') is True, 'v': pts, 'i': [[0, 0]] * len(pts), 'o': [[0, 0]] * len(pts)}}}
    elif 'rect' in sh:
        w, h = sh['rect']
        geo = {'ty': 'rc', 'p': {'a': 0, 'k': [0, 0]}, 's': {'a': 0, 'k': [float(w) * sx, float(h) * sy]}, 'r': {'a': 0, 'k': float(sh.get('round', 0)) * min(sx, sy)}}
    else:
        w, h = sh['ellipse']
        geo = {'ty': 'el', 'p': {'a': 0, 'k': [0, 0]}, 's': {'a': 0, 'k': [float(w) * sx, float(h) * sy]}}
    items = [geo]
    if any(k in clip or k in (clip.get('keys') or {}) for k in ('trim_start', 'trim_end', 'trim_offset')):
        items.append({'ty': 'tm', 'm': 1, 's': animated(ctx, clip, 'trim_start', 0, lambda v: [float(v) * 100]),
                      'e': animated(ctx, clip, 'trim_end', 1, lambda v: [float(v) * 100]),
                      'o': animated(ctx, clip, 'trim_offset', 0, lambda v: [float(v) * 360])})
    if clip.get('stroke_color') and float(clip.get('stroke_width', 0.01)) > 0:
        items.append({'ty': 'st', 'c': {'a': 0, 'k': rgb(clip['stroke_color']) + [1]}, 'o': {'a': 0, 'k': 100},
                      'w': {'a': 0, 'k': float(clip.get('stroke_width', 0.01)) * min(W, H)}, 'lc': 2, 'lj': 2})
    if clip.get('fill_color'):
        items.append({'ty': 'fl', 'c': {'a': 0, 'k': rgb(clip['fill_color']) + [1]}, 'o': {'a': 0, 'k': 100}})
    items.append({'ty': 'tr', 'p': {'a': 0, 'k': [0, 0]}, 'a': {'a': 0, 'k': [0, 0]}, 's': {'a': 0, 'k': [100, 100]}, 'r': {'a': 0, 'k': 0}, 'o': {'a': 0, 'k': 100}})
    return {'ty': 4, 'ind': ind, 'nm': f'shape{ind}', 'ip': ctx.frame(clip.get('start', 0)), 'op': ctx.frame(clip.get('start', 0) + clip['duration']),
            'st': 0, 'ks': transform(ctx, clip), 'shapes': [{'ty': 'gr', 'it': items}]}


def to_lottie(items, size, fps, dur):
    """[(位置, 片段)] 翻成 Lottie 字典。放到场尾以后的部分截掉。字体只写名字和文件路径（素材/thorvg/字体），网页里读进来再嵌。"""
    ctx = Ctx(size, fps, dur)
    layers, bold = [], set()
    for i, (_, c) in enumerate(items, 1):
        start = float(c.get('start', 0))
        c = dict(c, duration=min(float(c.get('duration', dur - start)), dur - start))
        if isinstance(c.get('text'), str):
            layers.append(text_layer(ctx, c, i))
            bold.add(c.get('bold') is True)
        else:
            layers.append(shape_layer(ctx, c, i))
    layers.reverse()   # Lottie 第一层画在最上面；排在后面的片段画在上面
    fonts = [{'fName': font_name(b), 'fFamily': font_name(b), 'fStyle': 'Bold' if b else 'Regular', 'ascent': 80,
              'fPath': f'素材/thorvg/{FONTS[b]}', 'origin': 3} for b in sorted(bold)]
    return {'v': '5.7.0', 'fr': ctx.fps, 'ip': 0, 'op': ctx.frame(dur), 'w': ctx.W, 'h': ctx.H, 'nm': TEMPLATE, 'ddd': 0,
            'fonts': {'list': fonts}, 'layers': layers}


# ---------------- 生成这一场 ----------------

def fragment(data_rel, sid, size, dur, bg=None):
    """data_rel：这一场的 Lottie 数据文件（素材/thorvg/图形-场号.json，场景文件有字数上限，数据不放在里面）。
    bg：底色的 CSS（单独一场时铺 MG 同款渐变）；None 是叠层，底透明。"""
    W, H = int(size[0]), int(size[1])
    rid = f'vlot-{sid}'
    return '\n'.join([
        *([f'<div style="position:absolute;inset:0;background:{bg}"></div>'] if bg else []),
        f'<div id="{rid}" style="position:absolute;left:0;top:0;width:{W}px;height:{H}px;overflow:hidden;"></div>',
        '<script src="素材/thorvg/lottie-player.js"></script>',
        '<script src="素材/thorvg/viola-lottie.js"></script>',
        '<script>',
        '(function () {',
        f'  var host = document.getElementById({json.dumps(rid)});',
        f'  var p = window.ViolaLottie.mount(host, {json.dumps(data_rel)}, {{ width: {W}, height: {H}, duration: {float(dur) * 1000:g} }});',
        '  window.__hf = window.__hf || {};',
        '  window.__hf.buildReady = window.__hf.buildReady || {};',
        f'  window.__hf.buildReady[{json.dumps(rid)}] = p.ready;',
        f'  scene({{ seek: function (ms) {{ p.seek(ms); }} }}, {json.dumps(sid)});',
        '})();',
        '</script>',
        '',
    ])


def _replace(tmp, dst):
    """先写临时文件再换名；Windows 上别的进程正读着时换名会被拒，等一下再换，最后还不行就删掉临时文件再报。"""
    try:
        for i in range(40):
            try:
                os.replace(tmp, dst)
                return
            except PermissionError:
                if i == 39:
                    raise
                time.sleep(0.05)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def no_links(error):
    """这个盘不支持硬链接（移动硬盘常用的 exFAT、FAT），不是名字被占或者没有权限。"""
    return not isinstance(error, FileExistsError) and not (isinstance(error, PermissionError) and error.errno != errno.EPERM)


def put_new(tmp, dst):
    """把写完整的临时文件放到 dst。dst 已经有了就报 FileExistsError，不覆盖。
    没有硬链接时改用改名。Windows 改名不会顶掉已有文件；别的系统会顶掉，所以先占住名字，再换上写完整的那份。"""
    try:
        os.link(tmp, dst)
        return
    except OSError as error:
        if not no_links(error):
            raise
    if os.name == 'nt':
        os.rename(tmp, dst)
        return
    os.close(os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
    os.replace(tmp, dst)


def _copy(src, dst):
    if _linked(dst):
        raise ValueError(f'{dst.name} 是链接，不覆盖。')
    if dst.is_file() and dst.stat().st_size == src.stat().st_size and dst.read_bytes() == src.read_bytes():
        return
    # 旧项目没有记录播放器来源。更新自带脚本和字体前先保留磁盘上的原件。
    with TempFolder(dir=dst.parent) as folder:
        tmp = Path(folder) / 'player'
        shutil.copyfile(src, tmp)
        if dst.is_file():
            i = 1
            while True:
                backup = dst.with_name(f'{dst.name}.改前{i}')
                try:
                    os.link(dst, backup)
                    break
                except FileExistsError:
                    i += 1
                except OSError as error:
                    if not no_links(error):
                        raise
                    kept = Path(folder) / 'old'
                    shutil.copyfile(dst, kept)
                    try:
                        put_new(kept, backup)
                        break
                    except FileExistsError:
                        i += 1
            if not dst.samefile(backup) and dst.read_bytes() != backup.read_bytes():
                raise ValueError(f'{dst.name} 刚被改过，请重试。')
            _replace(tmp, dst)
        else:
            put_new(tmp, dst)


def _write(dst, text):
    if _linked(dst):
        raise ValueError(f'{dst.name} 是链接，不覆盖。')
    tmp = dst.with_name(f'{dst.name}.{os.getpid()}.tmp')
    tmp.write_text(text, encoding='utf-8')
    _replace(tmp, dst)


def scene_files(text, size, fps, dur, scene_path, assets, bg=None, allow_example=False, write=_write):
    """写出一场图形动画：scene_path 是场景片段，assets 是这个动画的 素材/。回一句给成员看的中文；出错 raise ValueError。
    allow_example：加场时图形说明还不在，先放一份能用的例子告诉成员去改；检查、渲染时文件不在就照实说，不偷偷换成例子。"""
    scene_path, assets = Path(scene_path), Path(assets)
    folder = assets.parent
    path, doc = read_graphic(text, folder)
    made = ''
    rel = path.relative_to(folder.resolve()).as_posix() if folder.resolve() in path.parents else path.name
    if doc is None:
        if not allow_example:
            raise ValueError(f'找不到图形说明 {rel}：是不是改名或删掉了？放回去，或者 anim set 这一场换一个新文件名（软件会放一份例子）。')
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = example(dur)
        write(path, json.dumps(doc, ensure_ascii=False, indent=1))
        made = f'图形说明 {rel} 原来没有，放了一份例子（框一笔画出来、标题一个字一个字出来、下划线从中间长出来），照着改成要的样子，改完 anim check。'
    items = validate(doc, float(dur))
    lottie = to_lottie(items, size, fps, float(dur))
    out = assets / 'thorvg'
    if _linked(out) or _linked(scene_path) or _linked(scene_path.parent):
        raise ValueError('素材/thorvg 或场景文件是链接或目录联接，指到了别处，不碰。请把它换成普通文件夹。')
    out.mkdir(parents=True, exist_ok=True)
    if assets.resolve() not in out.resolve().parents:
        raise ValueError('素材/thorvg 真实位置出了这个动画的文件夹，不碰。')
    for name in ('lottie-player.js', 'thorvg.wasm', 'viola-lottie.js'):
        _copy(VENDOR / name, out / name)
    for f in lottie['fonts']['list']:
        _copy(VENDOR / f['fPath'].rsplit('/', 1)[1], out / f['fPath'].rsplit('/', 1)[1])
    sid = re.sub(r'[^0-9A-Za-z_-]', '_', scene_path.stem) or 'x'
    data = out / f'图形-{sid}.json'
    write(data, json.dumps(lottie, ensure_ascii=False, separators=(',', ':')))
    scene_path.parent.mkdir(parents=True, exist_ok=True)
    write(scene_path, fragment(f'素材/thorvg/{data.name}', sid, size, dur, bg))
    said = f'图形动画 {scene_path.stem}：{len(items)} 个片段，{float(dur):g} 秒。'
    return (made + said + ''.join(warnings_of(items, float(dur)))).strip()


def warnings_of(items, dur):
    """给成员看的提醒：缺字、放到场尾以后被截掉的片段。"""
    out = []
    gone = missing_chars(items)
    if gone:
        out.append(f'这几个字随软件带的字体里没有，画出来是空的：{gone[:30]}。换成常用字，或者这几个字改用剪辑页的文字。')
    cut = [w for w, c in items if float(c.get('start', 0)) + float(c.get('duration', dur)) > dur + 1e-6]
    if cut:
        out.append(f'{"、".join(cut[:5])} 放到这一场结尾（{dur:g} 秒）以后的部分不画。')
    return out


def warnings(folder, plan):
    """检查时的提醒（每场的缺字、被截掉的片段，和用 WebGL 的场太多）。读不了的图形说明交给检查本身去报，这里不重复。"""
    out = []
    for s in plan['scenes']:
        if s.get('template') != TEMPLATE:
            continue
        try:
            doc = read_graphic(s.get('text') or {}, folder)[1]
            if doc is not None:
                out += [f'第 {s["id"]} 场：{w}' for w in warnings_of(validate(doc, float(s['dur'])), float(s['dur']))]
        except ValueError:
            pass
    webgl = [s for s in plan['scenes'] if s.get('template') == TEMPLATE or str(s.get('template', '')).startswith('3d-')]
    if len(webgl) > WEBGL_SCENES:
        out.append(f'这段动画有 {len(webgl)} 场用 WebGL（图形动画和 3D），超过 {WEBGL_SCENES} 场时浏览器可能把前面的场画成空白。拆成两个动画。')
    return out
