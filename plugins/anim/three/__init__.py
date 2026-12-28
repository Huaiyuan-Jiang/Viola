"""anim 的 3D 部分：一句话的 3D 动画（Three.js 场景和镜头运动），需要模型时用 Sculta 建。

成员不手写 Three.js 页面。要么选一个 3d- 模板填几项文字，要么写一份小的场景说明 JSON（物体、材质、镜头关键帧），
这里校验后生成场景片段，交给 anim 装配和渲染。画面由同文件夹的 player.js 在渲染页里按时间画出，同一时间永远同一张图。
只用标准库；只写 anim 交进来的工程文件夹。
"""
import hashlib
import html
import json
import math
import os
import re
import shutil
import stat
from pathlib import Path

from . import sculta
from ..templates import fmt as _fmt

HERE = Path(__file__).resolve().parent
VENDOR = HERE / 'vendor'
MODEL_DIR = '素材/模型'

TEMPLATES = {
    '3d-转台': '产品或物件放在转台上慢慢转，镜头环绕推近，配标题。--title --sub，--text model=素材/模型/x.glb 或 shape=球；方块面上印字加 --text face=字，要转满一圈加 --text turn=1',
    '3d-推进': '镜头从远处穿过散落的几何体推到主体上。--title --sub，--text model=… 或 shape=…',
    '3d-标题': '有厚度、会反光的立体大字做片头。--title（16 字以内）--sub，--text motion=升起、转入（从侧面慢慢转正）或 环绕（镜头绕到正面，字是亮面金属、影子落在背后的墙上）；写法看 anim 3d-标题',
    '3d-柱状图': '三维柱子依次长高、头上标数值，镜头缓缓环绕。--bars "去年=120,今年=310"（2 到 8 根），可加 --title --unit',
    '3d-场景': '自己写一份场景说明 JSON（物体、材质、镜头关键帧），--text scene=场景/03.json；写法看 anim 3d help',
}

SHAPES = {'方块': 'box', '圆角方块': 'rbox', '球': 'sphere', '圆柱': 'cylinder', '圆锥': 'cone', '圆环': 'torus',
          '胶囊': 'capsule', '平面': 'plane', '环': 'ring'}
LOOKS = {'浅': 'studio', '亮': 'studio', '深': 'dark', '暗': 'dark', '暖': 'warm', '夜': 'night',
         'studio': 'studio', 'dark': 'dark', 'warm': 'warm', 'night': 'night'}
SPEC_SHAPES = ('box', 'sphere', 'cylinder', 'cone', 'torus', 'ring', 'capsule', 'plane', 'text', 'model', 'dots')
EASES = ('linear', 'in', 'out', 'inout', 'back', 'smooth')
OBJ_KEYS = {'id', 'shape', 'size', 'pos', 'rot', 'scale', 'color', 'metal', 'rough', 'glow', 'round', 'text', 'depth',
            'side', 'weight', 'shine', 'file', 'spin', 'keys', 'face', 'count', 'seed', 'dot', 'on'}
KEY_KEYS = {'t', 'pos', 'rot', 'scale', 'show', 'ease'}
TOP_KEYS = {'look', 'bg', 'floor', 'floorColor', 'exposure', 'shadows', 'fog', 'camera', 'objects', 'captions'}
CAM_KEYS = {'fov', 'keys', 'orbit', 'shift'}
CAMKEY_KEYS = {'t', 'pos', 'look', 'fov', 'ease'}
ORBIT_KEYS = {'center', 'radius', 'radiusTo', 'height', 'heightTo', 'from', 'to', 'ease'}
CAP_KEYS = {'text', 't', 'dur', 'at', 'size', 'color'}
MAX_OBJECTS = 300
HEX = re.compile(r'^#?(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$')


CAP_CSS = {
    'bottom': 'left:0;right:0;bottom:9%;text-align:center;',
    'bottom-sub': 'left:0;right:0;bottom:4.5%;text-align:center;',
    'top': 'left:0;right:0;top:7%;text-align:center;',
    'top-sub': 'left:0;right:0;top:15%;text-align:center;',
    'center': 'left:0;right:0;top:44%;text-align:center;',
    'center-sub': 'left:0;right:0;top:56%;text-align:center;',
    'left': 'left:7%;bottom:16%;text-align:left;',
    'left-sub': 'left:7%;bottom:10%;text-align:left;',
}


# ---------------- 场景说明校验 ----------------

def _num(v, where, lo=-1e4, hi=1e4):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f'{where} 要写数字，现在是 {json.dumps(v, ensure_ascii=False)}')
    if not lo <= v <= hi:
        raise ValueError(f'{where} 是 {v}，超出 {lo} 到 {hi}')
    return float(v)


def _vec(v, where, n=3, lo=-1e4, hi=1e4):
    if not isinstance(v, list) or len(v) != n:
        raise ValueError(f'{where} 要写 {n} 个数的列表，比如 [0, 1, 0]')
    return [_num(x, f'{where}[{i}]', lo, hi) for i, x in enumerate(v)]


def _color(v, where):
    """颜色带不带 # 都认（MG 的 --color 8b6cff 不带），统一回 #rrggbb 小写。"""
    if not isinstance(v, str) or not HEX.match(v.strip()):
        raise ValueError(f'{where} 要写 8b6cff 或 #8b6cff 这样的颜色，现在是 {json.dumps(v, ensure_ascii=False)}')
    v = v.strip().lstrip('#').lower()
    return '#' + (''.join(c * 2 for c in v) if len(v) == 3 else v)


def _linked(path):
    """符号链接或 Windows 目录联接（mklink /J，普通用户就能建，is_symlink() 看不出来）。"""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003


def _under(base, parts, what, make=False):
    """base 下面的相对路径：每一层都不能是链接或目录联接，真实位置也要还在 base 里。make 时逐层建文件夹。"""
    root = Path(base).resolve()
    cur = root
    for part in parts:
        cur = cur / part
        if _linked(cur):
            raise ValueError(f'{what} 路上的 {part} 是链接或目录联接，指到了别处，不碰。请用户把它换成普通文件夹。')
        if make:
            cur.mkdir(exist_ok=True)
    real = cur.resolve()
    if real != root and root not in real.parents:
        raise ValueError(f'{what} 真实位置出了项目文件夹，不碰')
    return cur


def _unknown(d, allowed, where):
    extra = sorted(set(d) - allowed)
    if extra:
        raise ValueError(f'{where} 里有认不出的键 {", ".join(extra)}；能写的是 {", ".join(sorted(allowed))}')


def _keys(keys, allowed, where, dur, check):
    if not isinstance(keys, list) or not keys:
        raise ValueError(f'{where} 要写关键帧列表，每帧至少有 t')
    if len(keys) > 60:
        raise ValueError(f'{where} 关键帧超过 60 个，拆简单一点')
    out = []
    for i, k in enumerate(keys):
        w = f'{where}[{i}]'
        if not isinstance(k, dict) or 't' not in k:
            raise ValueError(f'{w} 要写成 {{"t": 秒, …}}')
        _unknown(k, allowed, w)
        k = dict(k)
        k['t'] = _num(k['t'], w + '.t', 0, max(dur, 0.001) + 1e-6)
        if 'ease' in k and k['ease'] not in EASES:
            raise ValueError(f'{w}.ease 只能是 {", ".join(EASES)}')
        check(k, w)
        out.append(k)
    return out


def validate(spec, dur, folder):
    """校验成员写的场景说明，回一份干净的；有问题 raise ValueError（中文，指明哪一项）。folder 是工程文件夹，用来查模型文件。"""
    if not isinstance(spec, dict):
        raise ValueError('场景说明要是一个 JSON 对象，比如 {"objects": [...], "camera": {...}}')
    _unknown(spec, TOP_KEYS, '场景说明')
    out = {}
    if 'look' in spec:
        if spec['look'] not in LOOKS:
            raise ValueError('look 只能是 浅、深、暖、夜（或 studio、dark、warm、night）')
        out['look'] = LOOKS[spec['look']]
    if 'bg' in spec:
        out['bg'] = 'none' if spec['bg'] in ('none', '透明') else _color(spec['bg'], 'bg')
    if 'floorColor' in spec:
        out['floorColor'] = _color(spec['floorColor'], 'floorColor')
    for b in ('floor', 'shadows', 'fog'):
        if b in spec:
            if not isinstance(spec[b], bool):
                raise ValueError(f'{b} 只能写 true 或 false')
            out[b] = spec[b]
    if 'exposure' in spec:
        out['exposure'] = _num(spec['exposure'], 'exposure', 0.1, 4)

    cam = spec.get('camera', {})
    if not isinstance(cam, dict):
        raise ValueError('camera 要写成 {"keys": [...]} 或 {"orbit": {...}}')
    _unknown(cam, CAM_KEYS, 'camera')
    c = {}
    if 'fov' in cam:
        c['fov'] = _num(cam['fov'], 'camera.fov', 10, 100)
    if 'shift' in cam:
        c['shift'] = _vec(cam['shift'], 'camera.shift', 2, -0.45, 0.45)
    if 'keys' in cam:
        def ck(k, w):
            if 'pos' in k:
                k['pos'] = _vec(k['pos'], w + '.pos', 3, -200, 200)
            if 'look' in k:
                k['look'] = _vec(k['look'], w + '.look', 3, -200, 200)
            if 'fov' in k:
                k['fov'] = _num(k['fov'], w + '.fov', 10, 100)
        c['keys'] = _keys(cam['keys'], CAMKEY_KEYS, 'camera.keys', dur, ck)
        if not any('pos' in k for k in c['keys']):
            raise ValueError('camera.keys 里至少一帧要写 pos（镜头位置）')
    if 'orbit' in cam:
        o = cam['orbit']
        if not isinstance(o, dict):
            raise ValueError('camera.orbit 要写成 {"center": [x,y,z], "radius": 米, "from": 度, "to": 度}')
        _unknown(o, ORBIT_KEYS, 'camera.orbit')
        oo = {}
        if 'center' in o:
            oo['center'] = _vec(o['center'], 'camera.orbit.center', 3, -200, 200)
        for k in ('radius', 'radiusTo', 'height', 'heightTo'):
            if k in o:
                oo[k] = _num(o[k], f'camera.orbit.{k}', -200 if k.startswith('height') else 0.1, 200)
        for k in ('from', 'to'):
            if k in o:
                oo[k] = _num(o[k], f'camera.orbit.{k}', -3600, 3600)
        if 'ease' in o:
            if o['ease'] not in EASES:
                raise ValueError(f'camera.orbit.ease 只能是 {", ".join(EASES)}')
            oo['ease'] = o['ease']
        c['orbit'] = oo
    out['camera'] = c

    objs = spec.get('objects', [])
    if not isinstance(objs, list):
        raise ValueError('objects 要写成列表')
    if len(objs) > MAX_OBJECTS:
        raise ValueError(f'物体超过 {MAX_OBJECTS} 个，渲起来太慢，减一些')
    clean, ids = [], set()
    for i, o in enumerate(objs):
        w = f'objects[{i}]'
        if not isinstance(o, dict):
            raise ValueError(f'{w} 要写成 {{"shape": "box", …}}')
        _unknown(o, OBJ_KEYS, w)
        shape = o.get('shape')
        if shape not in SPEC_SHAPES:
            raise ValueError(f'{w}.shape 只能是 {", ".join(SPEC_SHAPES)}')
        x = {'shape': shape}
        if 'id' in o:
            x['id'] = str(o['id'])[:40]
        if 'size' in o:
            s = o['size']
            if not isinstance(s, list) or not 1 <= len(s) <= 3:
                raise ValueError(f'{w}.size 要写 1 到 3 个数，单位米')
            x['size'] = [_num(v, f'{w}.size[{j}]', 0.001, 200) for j, v in enumerate(s)]
        for k in ('pos', 'rot', 'spin'):
            if k in o:
                x[k] = _vec(o[k], f'{w}.{k}', 3, -3600, 3600)
        if 'scale' in o:
            x['scale'] = _num(o['scale'], f'{w}.scale', 0, 100)
        for k in ('color', 'glow', 'side'):
            if k in o:
                x[k] = _color(o[k], f'{w}.{k}')
        for k in ('metal', 'rough'):
            if k in o:
                x[k] = _num(o[k], f'{w}.{k}', 0, 1)
        if 'round' in o:
            x['round'] = _num(o['round'], f'{w}.round', 0, 10)
        if 'depth' in o:
            x['depth'] = _num(o['depth'], f'{w}.depth', 0, 5)
        if 'weight' in o:
            x['weight'] = int(_num(o['weight'], f'{w}.weight', 100, 900))
        if 'dot' in o:
            x['dot'] = _num(o['dot'], f'{w}.dot', 0.001, 1)
        if 'count' in o:
            x['count'] = int(_num(o['count'], f'{w}.count', 1, 4000))
        if 'seed' in o:
            x['seed'] = int(_num(o['seed'], f'{w}.seed', 0, 1e9))
        if 'face' in o:
            x['face'] = bool(o['face'])
        if 'on' in o:   # 挂在前面某个物体上，跟着它动、跟着它转（字印在方块面上）
            on = str(o['on'])[:40]
            if on not in ids:
                raise ValueError(W_ON.format(w=w, on=on))
            if x.get('face'):
                raise ValueError(W_ON_FACE.format(w=w))
            x['on'] = on
        if 'id' in x:
            ids.add(x['id'])
        if shape == 'text':
            t = o.get('text')
            if not isinstance(t, str) or not t.strip():
                raise ValueError(f'{w} 是文字，要写 text')
            if len(t) > 60:
                raise ValueError(f'{w}.text 超过 60 个字，三维字放不下，长的话写进 captions')
            x['text'] = t
            if 'shine' in o:
                if not isinstance(o['shine'], bool):
                    raise ValueError(f'{w}.shine 要写 true 或 false')
                x['shine'] = o['shine']
        if shape == 'model':
            x['file'] = model_file(o.get('file'), folder, w + '.file')
        if 'keys' in o:
            def ok(k, kw):
                if 'pos' in k:
                    k['pos'] = _vec(k['pos'], kw + '.pos', 3, -200, 200)
                if 'rot' in k:
                    k['rot'] = _vec(k['rot'], kw + '.rot', 3, -3600, 3600)
                if 'scale' in k:
                    s = k['scale']
                    k['scale'] = _vec(s, kw + '.scale', 3, 0, 100) if isinstance(s, list) else _num(s, kw + '.scale', 0, 100)
                if 'show' in k:
                    k['show'] = _num(k['show'], kw + '.show', 0, 1)
            x['keys'] = _keys(o['keys'], KEY_KEYS, w + '.keys', dur, ok)
        clean.append(x)
    out['objects'] = clean

    caps = spec.get('captions', [])
    if not isinstance(caps, list) or len(caps) > 12:
        raise ValueError('captions 要写成列表，最多 12 条')
    cc = []
    for i, cp in enumerate(caps):
        w = f'captions[{i}]'
        if not isinstance(cp, dict) or not isinstance(cp.get('text'), str) or not cp['text'].strip():
            raise ValueError(f'{w} 要写成 {{"text": "字", "t": 秒}}')
        _unknown(cp, CAP_KEYS, w)
        if len(cp['text']) > 80:
            raise ValueError(f'{w}.text 超过 80 个字')
        y = {'text': cp['text'], 't': _num(cp.get('t', 0), w + '.t', 0, dur), 'dur': _num(cp.get('dur', dur), w + '.dur', 0.2, 600)}
        at = cp.get('at', 'bottom')
        if at not in CAP_CSS:
            raise ValueError(f'{w}.at 只能是 bottom、top、center、left（小一号的字加 -sub，比如 bottom-sub）')
        y['at'] = at
        if 'size' in cp:
            y['size'] = _num(cp['size'], w + '.size', 0.01, 0.3)
        if 'color' in cp:
            y['color'] = _color(cp['color'], w + '.color')
        cc.append(y)
    out['captions'] = cc
    if not clean and not cc:
        raise ValueError('场景里什么都没有：objects 和 captions 至少写一样')
    return out


def model_file(rel, folder, where='model'):
    """模型只认工程里 素材/模型/ 下的 .glb；查绝对路径、..、链接和文件在不在。回相对工程文件夹的写法。"""
    raw = str(rel or '').replace('\\', '/').strip()
    if not raw:
        raise ValueError(f'{where} 要写模型文件，比如 {MODEL_DIR}/杯子.glb')
    if not raw.lower().endswith('.glb') or not raw.startswith(MODEL_DIR + '/') or '..' in raw.split('/') or ':' in raw:
        raise ValueError(f'{where} 只认 {MODEL_DIR}/ 下的 .glb，现在是 {raw}；先用 anim 3d model 建模，或把 glb 放进这个文件夹')
    p = _under(folder, raw.split('/'), f'{where} {raw}')
    if not p.is_file():
        raise ValueError(f'{where} 找不到文件 {raw}；先用 anim 3d model 建模，或把 glb 放进 {MODEL_DIR}/')
    if p.stat().st_size > 40 * 1024 * 1024:
        raise ValueError(f'{where} 超过 40 MB，渲染会很慢，先减面或换小一点的模型')
    return raw


# ---------------- 模板 ----------------

def _look(text, default='studio'):
    v = str(text.get('look', '') or '').strip()
    if v and v not in LOOKS:
        raise ValueError('look 只能是 浅、深、暖、夜')
    return LOOKS.get(v, default)


def _hero(text, folder, color, height=1.3):
    """主体：有 model 用模型，否则用 shape 的几何体（默认圆角方块）。"""
    if text.get('model'):
        return {'shape': 'model', 'file': model_file(text['model'], folder), 'size': [height, height]}
    name = str(text.get('shape', '圆角方块') or '圆角方块').strip()
    s = SHAPES.get(name, name)
    if s not in ('box', 'rbox', 'sphere', 'cylinder', 'cone', 'torus', 'capsule'):
        raise ValueError(f'shape 只能是 {"、".join(k for k in SHAPES if k not in ("平面", "环"))}，现在是 {name}')
    h = height
    o = {'color': color, 'metal': 0.35, 'rough': 0.28}
    if s == 'rbox':
        o.update(shape='box', size=[h * 0.8, h, h * 0.8], round=0.12)
    elif s == 'box':
        o.update(shape='box', size=[h * 0.8, h, h * 0.8])
    elif s == 'sphere':
        o.update(shape='sphere', size=[h])
    elif s == 'torus':
        o.update(shape='torus', size=[h, h, h * 0.3], rot=[90, 0, 0])
        o['pos_lift'] = h / 2
    elif s == 'capsule':
        o.update(shape='capsule', size=[h * 0.5, h])
    else:
        o.update(shape=s, size=[h * 0.8, h])
    return o


def _place_on(o, y):
    """几何体的原点在中心，模型的原点在底面；统一成底面落在 y。"""
    lift = o.pop('pos_lift', None)
    if o['shape'] == 'model':
        return y
    if lift is not None:
        return y + lift
    s = o['size']
    h = s[1] if len(s) > 1 else s[0]
    return y + h / 2


def _caps(text, dur, at='bottom'):
    caps = []
    if text.get('title'):
        caps.append({'text': str(text['title'])[:80], 't': min(0.6, dur * 0.15), 'dur': dur, 'at': at, 'size': 0.075})
    if text.get('sub'):
        caps.append({'text': str(text['sub'])[:80], 't': min(1.0, dur * 0.25), 'dur': dur, 'at': at + '-sub', 'size': 0.036})
    return caps


def _color_of(text, default):
    c = str(text.get('color', '') or '').strip()
    return _color(c, 'color') if c else default


def _darker(color, k):
    """同一个颜色压暗：每一路乘 k。"""
    return '#' + ''.join(f'{round(int(color[i:i + 2], 16) * k):02x}' for i in (1, 3, 5))


def _turns(v, dur):
    """turn=圈数（0.25 到 10）换成每秒转几度；没写回 0。"""
    v = str(v or '').strip()
    if not v:
        return 0
    try:
        n = float(v)
    except ValueError:
        raise ValueError(W_TURN) from None
    if not 0.25 <= n <= 10:
        raise ValueError(W_TURN)
    return round(360 * n / max(dur, 0.1), 3)


def _faces(hero, words):
    """方块四个侧面各印一份字，挂在方块上（on），跟着它转。字高按方块宽和字数定，贴在面外 1 厘米。"""
    words = str(words or '').strip()
    if not words:
        return []
    if hero.get('shape') != 'box':
        raise ValueError(W_FACE_SHAPE)
    if len(words) > 16:
        raise ValueError(W_FACE_LONG)
    w, h, d = hero['size']
    # size 是整张字图的高：player.js 的字图高是字号的 1.55 倍、宽多出 0.4 个字，按这个折回去，字连起来占面宽八成六，小了看不清
    tall = round(min(h * 0.28 * 1.55, w * 0.86 * 1.55 / (len(words) + 0.4)), 3)
    hero['id'] = hero.get('id') or '主体'
    out = []
    for rot, pos in ((0, [0, 0, d / 2 + 0.01]), (90, [w / 2 + 0.01, 0, 0]), (180, [0, 0, -d / 2 - 0.01]), (270, [-w / 2 - 0.01, 0, 0])):
        out.append({'shape': 'text', 'text': words, 'on': hero['id'], 'pos': [round(v, 4) for v in pos], 'rot': [0, rot, 0],
                    'size': [tall], 'depth': 0, 'color': '#ffffff'})
    return out


def tpl_turntable(text, dur, folder):
    look = _look(text)
    color = _color_of(text, '#3b82f6' if look in ('studio', 'warm') else '#9ec5ff')
    hero = _hero(text, folder, color, 1.3)
    faces = _faces(hero, text.get('face'))
    y = _place_on(hero, 0.16)
    hero['pos'] = [0, y, 0]
    rise = min(0.9, dur * 0.25)
    hero['keys'] = [{'t': 0, 'pos': [0, y - 0.35, 0], 'show': 0}, {'t': rise, 'pos': [0, y, 0], 'show': 1, 'ease': 'out'}]
    deg = _turns(text.get('turn'), dur) or 28   # 默认每秒 28 度；写了 turn=圈数 就在这一场里正好转这么多圈
    hero['spin'] = [0, deg if hero['shape'] != 'torus' else 0, deg if hero['shape'] == 'torus' else 0]
    base = '#d4d8de' if look == 'studio' else '#2a2f38' if look in ('dark', 'night') else '#d9c4a8'
    ped = {'shape': 'cylinder', 'size': [2.4, 0.16], 'pos': [0, 0.08, 0], 'color': base, 'metal': 0.1, 'rough': 0.5}
    spec = {'look': look, 'objects': [ped, hero] + faces,
            'camera': {'fov': 32, 'orbit': {'center': [0, 0.85, 0], 'radius': 5.6, 'radiusTo': 5.0, 'height': 2.1, 'heightTo': 1.6, 'from': -30, 'to': 25, 'ease': 'inout'}},
            'captions': _caps(text, dur, 'left')}
    if text.get('title') or text.get('sub'):
        spec['camera']['shift'] = [0.16, 0]
    return spec


def tpl_push(text, dur, folder):
    look = _look(text, 'dark')
    color = _color_of(text, '#f59e0b')
    hero = _hero(text, folder, color, 1.2)
    y = _place_on(hero, 0)
    hero['pos'] = [0, y, 0]
    hero['spin'] = [0, 14, 0]
    objs = [hero]
    # 散落的小几何体，位置用固定的一串数，镜头从它们中间穿过去
    pts = [(-2.2, 0.3, 4.5), (2.0, 1.4, 3.2), (-1.4, 1.9, 1.6), (1.6, 0.2, 6.0), (-2.6, 1.1, 7.5),
           (2.5, 1.8, 8.5), (-0.9, 0.15, 9.5), (1.1, 2.3, 5.0), (-2.0, 2.6, 3.8), (2.8, 0.6, 1.2)]
    shapes = ['box', 'sphere', 'torus', 'cone', 'cylinder']
    pal = ['#e5e7eb', '#94a3b8', color, '#64748b']
    for i, (x, yy, z) in enumerate(pts):
        s = shapes[i % len(shapes)]
        o = {'shape': s, 'size': [0.35 + 0.1 * (i % 3), 0.35 + 0.1 * (i % 3), 0.12], 'pos': [x, yy, z],
             'rot': [i * 37 % 360, i * 53 % 360, 0], 'spin': [10 + i * 3, 18 + i * 2, 0], 'color': pal[i % len(pal)], 'metal': 0.2, 'rough': 0.4}
        objs.append(o)
    spec = {'look': look, 'objects': objs,
            'camera': {'fov': 38, 'keys': [{'t': 0, 'pos': [0.6, 1.6, 12.5], 'look': [0, 1.0, 0]},
                                           {'t': dur, 'pos': [0.2, 1.1, 3.4], 'look': [0, y, 0], 'ease': 'inout'}]},
            'captions': _caps(text, dur, 'bottom')}
    return spec


MOTIONS = {'升起': '升起', 'rise': '升起', '转入': '转入', 'turn': '转入', '环绕': '环绕', 'orbit': '环绕'}


def staged(spec, motion):
    """立体标题自己用的几样，场景说明里不收：字按画幅缩到放得下；环绕时字面做成亮面金属，背后立一面墙，侧面一盏灯把影子打在墙上。"""
    spec['objects'][0]['fitTurn'] = 6 if motion in ('转入', '环绕') else 5.2   # 镜头离字多远；升起时镜头在 5.6 上下，斜着看近的那头再近一点
    if motion == '环绕':
        spec['objects'][0].update(chrome=True, gap=0.16)   # 字距放宽一点，从侧面看时前一个字的厚度不压住后一个字
        dark = spec.get('look') in ('dark', 'night')
        spec['stage'] = {'wall': spec['bg'] if spec.get('bg') not in (None, 'none') else '#3d4147' if dark else '#d9d3c8', 'lamp': [-5, 5.5, 6], 'power': 3.6 if dark else 4.8}


def tpl_title(text, dur, folder):
    title = str(text.get('title', '') or '').strip()
    if not title:
        raise ValueError('3d-标题 要写 title（标题文字）')
    if len(title) > 16:
        raise ValueError('3d-标题 的 title 超过 16 个字，立体字放不下；长句用 sub 或者换 MG 模板')
    look = _look(text, 'night')
    color = _color_of(text, '#ffffff')
    side = '#3b4a6b' if look in ('night', 'dark') else '#8a7a66'
    h = 0.9 if len(title) <= 6 else 0.6
    rise = min(1.2, dur * 0.35)
    t = {'shape': 'text', 'text': title, 'size': [h], 'depth': 0.22, 'color': color, 'side': side, 'pos': [0, 1.2, 0],
         'keys': [{'t': 0, 'pos': [0, 0.2, 0], 'rot': [-35, 0, 0], 'show': 0}, {'t': rise, 'pos': [0, 1.2, 0], 'rot': [0, 0, 0], 'show': 1, 'ease': 'back'}]}
    motion = str(text.get('motion', '升起')).strip()
    if motion not in MOTIONS:
        raise ValueError('3d-标题 的 motion 要写 升起、转入 或 环绕')
    turn, orbit = MOTIONS[motion] == '转入', MOTIONS[motion] == '环绕'
    shine = str(text.get('shine', '开' if turn or orbit else '关')).strip().lower()
    if shine not in ('开', '关', 'on', 'off'):
        raise ValueError('3d-标题 的 shine 要写 开 或 关')
    if shine in ('开', 'on'):
        t.update(shine=True, metal=0.5, rough=0.3)
    if turn:
        t.update(size=[1.58], depth=0.28, keys=[
            {'t': 0, 'rot': [-6, -64, 0]},
            {'t': dur, 'rot': [0, 0, 0], 'ease': 'linear'}])
    objs = [t, {'shape': 'dots', 'size': [24, 10, 24], 'pos': [0, 3, -4], 'count': 600, 'seed': 11, 'dot': 0.035,
                'color': '#cbd5ff' if look == 'night' else '#ffffff', 'spin': [0, 3, 0]}]
    caps = []
    if text.get('sub'):
        caps.append({'text': str(text['sub'])[:80], 't': min(rise + 0.2, dur * 0.6), 'dur': dur, 'at': 'bottom', 'size': 0.04})
    spec = {'look': look, 'objects': objs, 'floor': look not in ('night',),
            'camera': {'fov': 34, 'keys': [{'t': 0, 'pos': [-2.6, 0.4, 5.2], 'look': [0, 1.0, 0]},
                                           {'t': dur, 'pos': [0.3, 1.35, 5.6], 'look': [0, 1.15, 0], 'ease': 'inout'}]},
            'captions': caps}
    if turn:
        spec['floor'] = False
        spec['camera'] = {'fov': 34, 'keys': [{'t': 0, 'pos': [0, 1.2, 6], 'look': [0, 1.2, 0]}]}
        # 星点留在字后面，避免旋转时从笔画里穿过。
        objs[1].update(size=[18, 10, 5], pos=[0, 2, -8])
    if orbit:   # 字不动，镜头沿一段弧绕到正面，最后停一会儿让人看清；背后的墙和侧面那盏灯在 staged 里加
        if not str(text.get('color', '') or '').strip():   # 没写颜色就是银的：纯白照亮了是一片石膏，看不出金属
            color = '#9aa2ab'
        t.update(size=[1.9], depth=0.3, color=color, side=_darker(color, 0.6), metal=0.94, rough=0.22)
        t.pop('keys')
        del objs[1]
        spec['floor'] = False
        keys = []
        for i in range(13):
            u = i / 12
            a = math.radians(-42) * (1 - u * u * (3 - 2 * u))
            keys.append({'t': round(dur * 0.86 * u, 3), 'pos': [round(6 * math.sin(a), 3), round(2.25 - 0.1 * u, 3), round(6 * math.cos(a), 3)], 'look': [0, 1.2, 0], 'ease': 'linear'})
        spec['camera'] = {'fov': 34, 'keys': keys}
    return spec


def _items(raw):
    if isinstance(raw, list):
        pairs = raw
    else:
        pairs = [p for p in re.split(r'[,，;；\n]', str(raw or '')) if p.strip()]
    out = []
    for p in pairs:
        if isinstance(p, (list, tuple)) and len(p) == 2:
            name, v = p
        else:
            m = re.match(r'^\s*(.+?)\s*[:：=]\s*(-?[\d.]+)\s*$', str(p))
            if not m:
                raise ValueError(f'bars 里「{p}」认不出，每根写成 名字=数，用逗号隔开')
            name, v = m.group(1), m.group(2)
        try:
            v = float(v)
        except ValueError:
            raise ValueError(f'bars 里「{name}」的数认不出')
        if not math.isfinite(v) or v < 0:
            raise ValueError(f'bars 里「{name}」的数不能是负的')
        out.append((str(name).strip()[:10], v))
    if not 2 <= len(out) <= 8:
        raise ValueError('3d-柱状图 的 bars 要 2 到 8 根，写成 名字=数,名字=数，比如 --bars "去年=120,今年=310"')
    return out


def tpl_bars(text, dur, folder):
    items = _items(text.get('bars') or text.get('items'))
    look = _look(text)
    color = _color_of(text, '#3b82f6')
    unit = str(text.get('unit', '') or '')[:6]
    top = max(v for _, v in items) or 1
    n = len(items)
    gap = 0.9
    x0 = -(n - 1) * gap / 2
    grow = max(0.6, min(1.0, dur * 0.2))
    step = min(0.25, max(0.08, (dur * 0.45 - grow) / max(1, n - 1)))
    see_through = str(text.get('bg', '') or '').strip() in ('透明', 'none')   # 叠在别的场上：底下多半是深色画面，字用浅色
    label = '#1f2937' if look in ('studio', 'warm') and not see_through else '#f8fafc'
    objs = []
    for i, (name, v) in enumerate(items):
        h = 2.6 * v / top   # 高低严格照数：零没有柱子，很小的就是薄薄一片，不垫高
        x = x0 + i * gap
        t0 = 0.3 + i * step
        hi = i == max(range(n), key=lambda j: items[j][1])
        c = color if hi else ('#9ca3af' if look in ('studio', 'warm') else '#475569')
        if v:
            objs.append({'shape': 'box', 'size': [0.56, max(h, 0.001), 0.56], 'round': 0.04 if h > 0.01 else 0, 'pos': [x, h / 2, 0], 'color': c, 'metal': 0.15, 'rough': 0.35,
                         'keys': [{'t': 0, 'pos': [x, 0.002, 0], 'scale': [1, 0.001, 1], 'show': 0}, {'t': t0, 'pos': [x, 0.002, 0], 'scale': [1, 0.001, 1], 'show': 0},
                                  {'t': t0 + 0.12, 'show': 1, 'ease': 'linear'}, {'t': t0 + grow, 'pos': [x, h / 2, 0], 'scale': [1, 1, 1], 'ease': 'out'}]})
        objs.append({'shape': 'text', 'text': _fmt(v) + unit, 'size': [0.24], 'depth': 0, 'color': label, 'face': True, 'pos': [x, h + 0.25, 0],
                     'keys': [{'t': 0, 'show': 0, 'pos': [x, 0.25, 0]}, {'t': t0, 'show': 0, 'pos': [x, 0.25, 0]},
                              {'t': t0 + grow, 'show': 1, 'pos': [x, h + 0.25, 0], 'ease': 'out'}]})
        objs.append({'shape': 'text', 'text': name, 'size': [0.26], 'depth': 0, 'color': label, 'face': True, 'pos': [x, 0.2, 0.62],
                     'keys': [{'t': 0, 'show': 0}, {'t': t0, 'show': 1, 'ease': 'out'}]})
    span = (n - 1) * gap + 1.4
    r = max(7.2, span * 1.8)
    spec = {'look': look, 'objects': objs,
            'camera': {'fov': 34, 'orbit': {'center': [0, 1.15, 0], 'radius': r, 'radiusTo': r * 0.95, 'height': 2.6, 'heightTo': 2.0, 'from': -20, 'to': 10, 'ease': 'inout'}},
            'captions': _caps(text, dur, 'top')}
    if text.get('title'):
        spec['camera']['shift'] = [0, -0.07]
    return spec


def tpl_custom(text, dur, folder):
    rel = str(text.get('scene', '') or '').replace('\\', '/').strip()
    if not rel or not rel.lower().endswith('.json') or rel.startswith('/') or ':' in rel or '..' in rel.split('/'):
        raise ValueError('3d-场景 要在 text 里写 scene：场景说明 JSON 相对工程文件夹的路径，比如 场景/03.json')
    p = _under(folder, rel.split('/'), f'场景说明 {rel}')
    if not p.is_file():
        raise ValueError(f'找不到场景说明 {rel}')
    if p.stat().st_size > 256 * 1024:
        raise ValueError(f'场景说明 {rel} 超过 256 KB，拆成几场')
    try:
        spec = json.loads(p.read_text(encoding='utf-8-sig'))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f'场景说明 {rel} 不是合法的 JSON：{e}')
    return spec


BUILDERS = {'3d-转台': tpl_turntable, '3d-推进': tpl_push, '3d-标题': tpl_title, '3d-柱状图': tpl_bars, '3d-场景': tpl_custom}


# ---------------- 生成场景片段 ----------------

def _js_json(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':')).replace('</', '<\\/').replace('<!--', '<\\!--')




def fragment(spec, sid, size, dur, uses_model):
    W, H = size
    look = spec.get('look', 'studio')
    bg = spec.get('bg')
    if bg == 'none':          # 透明叠在别的画面上：白字带阴影
        light_bg = False
    elif bg:
        r, g, b = (int(bg[i:i + 2], 16) for i in (1, 3, 5))
        light_bg = 0.299 * r + 0.587 * g + 0.114 * b > 150
    else:
        light_bg = look in ('studio', 'warm')
    caps = []
    for c in spec.get('captions', []):
        px = round(H * c.get('size', 0.05))
        color = c.get('color') or ('#111827' if light_bg else '#ffffff')
        shadow = '' if light_bg else 'text-shadow:0 2px 12px rgba(0,0,0,.45);'
        weight = 800 if c.get('size', 0.05) >= 0.06 else 500
        caps.append(f'<div data-v3d-cap data-t="{c["t"]}" data-dur="{c["dur"]}" style="position:absolute;{CAP_CSS[c["at"]]}'
                    f'font-size:{px}px;font-weight:{weight};color:{color};{shadow}line-height:1.2;opacity:0;white-space:pre;">'
                    f'{html.escape(c["text"])}</div>')
    full = dict(spec, size=[W, H], dur=dur)
    rid = f'v3d-{sid}'
    scripts = ['<script src="素材/three.js"></script>']
    if uses_model:
        scripts.append('<script src="素材/three-loaders.js"></script>')
    scripts.append('<script src="素材/three-player.js"></script>')
    return '\n'.join([
        f'<div id="{rid}" class="v3d" style="position:absolute;inset:0;overflow:hidden;font-family:inherit;">',
        f'  <canvas width="{W}" height="{H}" style="position:absolute;inset:0;width:100%;height:100%;display:block;"></canvas>',
        *('  ' + c for c in caps),
        '</div>',
        *scripts,
        f'<script type="application/json" id="{rid}-spec">{_js_json(full)}</script>',
        '<script>',
        '(function () {',
        f'  var root = document.getElementById({json.dumps(rid)});',
        f'  var spec = JSON.parse(document.getElementById({json.dumps(rid + "-spec")}).textContent);',
        '  var p = window.Viola3D.mount(root, spec);',
        '  window.__hf = window.__hf || {};',
        '  window.__hf.buildReady = window.__hf.buildReady || {};',
        f'  window.__hf.buildReady[{json.dumps(rid)}] = p.ready;',
        '  // 场号写明：HyperFrames 装配时会挪动脚本，document.currentScript 找不到所在的场',
        '  var clock = { seek: function (ms) { p.seek(ms); } };',
        f'  scene(clock, {json.dumps(sid)});',
        '  // HyperFrames 有 three.js 时每寻一帧都发 hf-seek（整段的秒数）；也听它，换成本场的时间。两条路给的时间一样时播放器只画一次',
        "  var sec = root.closest('[data-start]');",
        '  window.addEventListener("hf-seek", function (e) {',
        '    var t = Number(e.detail && e.detail.time) || 0, st = sec ? parseFloat(sec.dataset.start) || 0 : 0;',
        '    p.seek((t - st) * 1000);',
        '  });',
        '})();',
        '</script>',
        '',
    ])


def _copy(src, dst):
    if _linked(dst):
        raise ValueError(f'{dst.name} 是链接，不覆盖')
    if dst.is_file() and dst.stat().st_size == src.stat().st_size and dst.read_bytes() == src.read_bytes():
        return
    tmp = dst.with_name(f'{dst.name}.{os.getpid()}.tmp')   # 带进程号：check、render 同时抄同一个文件不撞
    shutil.copyfile(src, tmp)
    tmp.replace(dst)


def build_spec(template, text, dur, folder):
    if template not in BUILDERS:
        raise ValueError(f'没有 3D 模板「{template}」；有：{"、".join(TEMPLATES)}')
    if not isinstance(text, dict):
        raise ValueError('text 要写成 {"键": "值"}')
    dur = float(dur)
    if not 0.5 <= dur <= 60:
        raise ValueError('3D 一场要 0.5 到 60 秒；更长的拆成几场')
    raw = BUILDERS[template](text, dur, folder)
    bg = str(text.get('bg', '') or '').strip()   # --bg：每个模板都用；场景说明里自己写了 bg 的以它为准，只有透明（叠在别的场上）一定照 --bg
    if bg and (template != '3d-场景' or 'bg' not in raw or bg in ('透明', 'none')):
        raw['bg'] = 'none' if bg in ('透明', 'none') else _color(bg, 'bg')
    if template != '3d-场景':   # 模板的节奏按常见时长排的，很短的一场里超出的关键帧压到场尾
        for o in raw.get('objects', []):
            for k in o.get('keys', []):
                k['t'] = min(k['t'], dur)
        for c in raw.get('captions', []):
            c['t'] = min(c['t'], dur)
    return validate(raw, dur, folder)


PLAYER_RECORD = '.3d播放器记录.json'   # 素材/ 里每个播放器文件当初抄进来时的指纹


def _digest(path):
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def _put_players(assets, uses_model):
    """把播放器抄进 素材/。抄进来以后没动过的（包括软件旧版抄的）换成现在的；成员手改过的留着不换（不然每次生成都会把成员改过的播放器冲掉）。回留着没换的文件名。"""
    record = assets / PLAYER_RECORD
    try:
        seen = json.loads(record.read_text(encoding='utf-8'))
        seen = seen if isinstance(seen, dict) else {}
    except (OSError, ValueError):
        seen = {}
    kept = []
    pairs = [(VENDOR / 'three.js', assets / 'three.js'), (HERE / 'player.js', assets / 'three-player.js')]
    if uses_model:
        pairs.append((VENDOR / 'three-loaders.js', assets / 'three-loaders.js'))
    for src, dst in pairs:
        new = _digest(src)
        if dst.is_file() and not _linked(dst):
            have = _digest(dst)
            if have == new:
                seen[dst.name] = new
                continue
            if seen.get(dst.name) != have:   # 抄进来以后被改过：是成员的，留着
                kept.append(dst.name)
                continue
        _copy(src, dst)
        seen[dst.name] = new
    tmp = record.with_name(f'{record.name}.{os.getpid()}.tmp')
    tmp.write_text(json.dumps(seen, ensure_ascii=False, indent=1), encoding='utf-8')
    tmp.replace(record)
    return kept


def scene_files(template, text, size, dur, scene_path, assets, write=None):
    """写出一场 3D：scene_path 是场景片段，assets 是工程的 素材/。回一句给成员看的中文；出错 raise ValueError。"""
    scene_path, assets = Path(scene_path), Path(assets)
    folder = assets.parent
    try:
        W, H = int(size[0]), int(size[1])
    except (TypeError, ValueError, IndexError):
        raise ValueError('画幅要写 [宽, 高]')
    if not (64 <= W <= 4096 and 64 <= H <= 4096):
        raise ValueError('画幅宽高要在 64 到 4096 之间')
    spec = build_spec(template, text, dur, folder)
    if template == '3d-标题':
        staged(spec, MOTIONS[str(text.get('motion', '升起')).strip()])
    uses_model = any(o['shape'] == 'model' for o in spec['objects'])
    assets.mkdir(parents=True, exist_ok=True)
    kept = _put_players(assets, uses_model)
    sid = re.sub(r'[^0-9A-Za-z_-]', '_', scene_path.stem) or 'x'
    scene_path.parent.mkdir(parents=True, exist_ok=True)
    page = fragment(spec, sid, (W, H), float(dur), uses_model)
    if write:
        write(scene_path, page)
    else:
        tmp = scene_path.with_name(f'{scene_path.name}.{os.getpid()}.tmp')
        tmp.write_text(page, encoding='utf-8')
        tmp.replace(scene_path)
    n = len(spec['objects'])
    extra = '，用了模型' if uses_model else ''
    keep = (f'。素材/{"、".join(kept)} 你改过，留着没换成软件带的版本；要换回去就删掉它再 anim check') if kept else ''
    return f'3D 场 {scene_path.stem}（{template}）：{n} 个物体，{float(dur):g} 秒{extra}{keep}'


def check(scene_html):
    """装配前额外查 3D 场景片段：播放器和 scene() 登记在不在。"""
    probs = []
    if 'Viola3D.mount' in scene_html:
        if 'scene(' not in scene_html:
            probs.append('3D 场景没有用 scene() 登记，渲出来不会动')
        if 'src="素材/three.js"' not in scene_html:
            probs.append('3D 场景没载入 素材/three.js')
    return probs


# ---------------- anim 3d 子命令 ----------------

# 用户和成员看得见的字
W_ON = '{w}.on 写的是 {on}，前面找不到这个 id 的物体，先给要挂的物体写 id 并写在字前面'
W_ON_FACE = '{w} 不能同时写 on 和 face: true，挂在物体上会跟着物体转，不再一直对着镜头'
W_FACE_SHAPE = 'face 只能印在方块上（shape=方块 或 圆角方块），球、圆柱这些没有平的面'
W_FACE_LONG = 'face 最多印 16 个字，字多就写进 --title'
W_TURN = 'turn 表示转几圈，要写 0.25 到 10 之间的数，比如 turn=1'

TITLE_HELP = """立体大字做片头或标题（有厚度、会反光，16 字以内），一条命令：
  anim make 片头 3d-标题 --title 海岸线 --dur 4 --text motion=转入 --text look=夜 --like 集名
  anim put 片头 集名 --at 0
  motion 是怎么出场：升起（从下面升起，默认）、转入（从侧面慢慢转到正面，转满 --dur 写的秒数，深色背景）、环绕（字不动，镜头从侧面慢慢绕到正面，字是亮面金属，侧面一盏灯把影子打在背后的墙上）。
  还能写 look（浅、深、暖、夜，默认夜）、color（字的颜色，比如 color=ffd36b；环绕时不写就是银色）、bg（背景色，环绕时是墙的颜色，比如 bg=3a3d42）、shine=关（不要那道扫过字面的反光）。副标题写 --sub。
  厚度、反光、影子、横竖屏放不放得下都由软件算，生成出来的网页不用手改。要改就 anim set 片头 01 --text motion=…，再 anim render。要踩着配乐切到下一个画面，先 look beats 音乐 --near 秒 找拍点，再把 --dur 写成那一秒。
"""

HELP = """anim 3d：三维动画（Three.js 场景和镜头运动）。不用写网页，像 MG 模板一样加一场：
  anim add 动画名 3d-标题 --title 海岸线 --dur 5 --text motion=转入 --text look=夜   （立体大字的写法另看 anim 3d-标题）
  anim add 动画名 3d-转台 --title 新品马克杯 --sub 350ml --text shape=圆角方块 --text look=暖
  anim add 动画名 3d-柱状图 --bars "一月=12,二月=18,三月=25" --unit 万 --title 季度销量
加完照常 anim render、anim put。3D 场和 MG 场可以放在同一个动画里，一场接一场；要同时出现就加 --over 场号，把图形字叠在 3D 场上（或反过来），叠的那一场底是透明的。

模板：
{templates}

--text 能写的键（键=值）：
  model  模型文件，只认这个动画文件夹里 素材/模型/ 下的 .glb（用 anim 3d model 建）；不写就用 shape
  shape  {shapes}
  face   3d-转台用方块（shape=方块 或 圆角方块）时，把字印在四个侧面上，跟着方块转，最多 16 字
  turn   3d-转台主体这一场转几圈（0.25 到 10，比如 turn=1 正好转一圈），不写按每秒 28 度慢慢转
  look   浅、深、暖、夜；color 主色（8b6cff，带不带 # 都行）；bg 背景色，所有模板都认；要叠在别的场上同时放，用 anim add … --over 场号（自动透明），光写 bg=透明 还是一场接一场

建模：anim 3d model 动画名 模型名 --from 脚本.sculta（anim 3d help model 看 Sculta 的写法）
  出来的文件在 动画/动画名/素材/模型/模型名.glb，加场时写 --text model=素材/模型/模型名.glb。
  建模工具下不来或出错时，模板照样能用 shape 的几何体，别卡在建模上。

自己写场景（3d-场景）：写一份 JSON 放进这个动画文件夹，比如 场景/03.json，先 anim 3d check 动画名 场景/03.json 查错，
再 anim add 动画名 3d-场景 --text scene=场景/03.json。一份只写一场，物体别太多，写短一点不容易断。
  加好以后要改就直接改这份 JSON，再 anim render（渲之前会照改过的重新生成，不用重新 add）。
  {{"look": "深", "objects": [{{"shape": "box", "size": [1,1,1], "pos": [0,0.5,0], "color": "#3b82f6",
     "keys": [{{"t": 0, "show": 0}}, {{"t": 0.8, "show": 1, "ease": "out"}}], "spin": [0,30,0]}}],
   "camera": {{"keys": [{{"t": 0, "pos": [0,2,8], "look": [0,0.5,0]}}, {{"t": 4, "pos": [0,1.2,4], "ease": "inout"}}]}},
   "captions": [{{"text": "标题", "t": 0.5, "at": "bottom"}}]}}
  单位是米，y 朝上，地面在 y=0，镜头默认看向 [0,0.6,0]。shape 可以是 {spec_shapes}。
  物体可写 size、pos、rot（度）、spin（每秒转几度）、color、metal、rough、glow、round、keys（t、pos、rot、scale、show、ease）。
  文字用 shape "text" 加 text，depth 控制厚度，shine: true 让反光扫过字面，face: true 让它一直对着镜头。要把字印在物体面上、跟着它动和转：先给物体写 id（物体要写在字前面），字写 on: 那个 id，不要再写 face: true，depth 写 0 像印上去的。字的 pos、rot 按这个物体自己的中心和朝向算，比如边长 1 的方块，正面写 pos [0,0,0.51]，右面写 pos [0.51,0,0]、rot [0,90,0]。镜头可以用 keys，也可以用 orbit（center、radius、from、to 度）。
  镜头 shift: [x, y] 把主体往右、往上挪（画幅的比例，-0.45 到 0.45），给字留地方。"""


MODEL_HELP = """Sculta 建模脚本（anim 3d model 工程名 模型名 --from 脚本.sculta）：
- 一行一个零件：名字 = 形状 | 操作 | 操作，可以换行接 |。z 朝上，默认单位米，开头写 units("cm") 改单位。
- 以 _ 开头的名字是辅助件，不导出；其余每个名字都是一个零件，一起导出成一个 glb。
- 形状：box(长,宽,高, z0=底的高度)、cyl(半径,高)、cone(底半径,顶半径,高)、sphere(半径)、torus(大半径,管半径)、pipe(外半径,内半径,高)、
  revolve([(半径,高),…]) 车床旋转、extrude2d([(x,y),…], 底z, 顶z) 平面挤出、arc_tube(center=(x,y,z), rx=, rz=, start=-85, end=85, r=粗细) 把手、
  text3d("字", height=0.3, depth=0.08) 立体字（只认它字体里有的字，中文用 anim 的 3d-标题）。都可以加 at=(x,y,z)、rot=(x,y,z)。
- 操作：add(另一件) 合并、cut(另一件) 挖掉、intersect(另一件)、bevel(vertical 或 top_rim 或 all, 宽度) 倒角、shell(壁厚, open_top=true) 掏空、
  move(x,y,z)、rot(x,y,z)、scale(x,y,z)、on(另一件) 放到它上面、mat("名字", color=(r,g,b), metallic=0, roughness=0.5) 材质（颜色 0 到 1）。
- 挖洞的东西要比被挖的高一点；两件合并时稍微重叠一点，别正好贴着。
例（马克杯）：
  _body = cyl(0.5, 1.0, z0=0) | shell(0.08, open_top=true)
  _handle = arc_tube(center=(0.48, 0, 0.5), rx=0.26, rz=0.28, start=-85, end=85, r=0.065)
  mug = _body | add(_handle) | mat("陶瓷", color=(0.95, 0.95, 0.92), roughness=0.35)
例（带孔的金属法兰）：
  flange = box(4, 2, 0.4) | cut(cyl(0.5, 1.0)) | cut(cyl(0.25, 1.0), at=[(-1.4,-0.5,0), (1.4,0.5,0)])
    | bevel(vertical, 0.1) | mat("钢", color=(0.55, 0.68, 0.85), metallic=0.9, roughness=0.25)
Sculta 只做硬边的物件（产品、零件、家具、建筑、几何造型），不做人物、动物，不画贴图。模型放进模板时会自动缩放到合适大小。"""


def help_text():
    return HELP.format(templates='\n'.join(f'  {k}：{v}' for k, v in TEMPLATES.items()),
                       shapes='、'.join(k for k in SHAPES if k not in ('平面', '环')),
                       spec_shapes='、'.join(SPEC_SHAPES))


def _project_folder(work, name):
    if not name or '/' in name or '\\' in name or name in ('.', '..') or ':' in name:
        raise ValueError(f'工程名「{name}」不对，写 动画/ 下面那个文件夹的名字')
    return _under(work, ['动画', name], f'工程 动画/{name}')


def _rel_inside(work, rel, what):
    raw = str(rel or '').replace('\\', '/').strip()
    if not raw or raw.startswith('/') or ':' in raw or '..' in raw.split('/'):
        raise ValueError(f'{what} 要写相对项目的路径，不能用绝对路径和 ..')
    return _under(work, raw.split('/'), what)


def cmd_check(args, ctx):
    if len(args) < 2:
        return '用法：anim 3d check 工程名 场景说明.json（路径相对工程文件夹）', 2
    folder = _project_folder(ctx['work'], args[0])
    dur, used = 60.0, ''
    if '--dur' in args:
        i = args.index('--dur')
        try:
            dur = float(args[i + 1])
        except (IndexError, ValueError):
            return '--dur 后面写秒数', 2
    else:   # 已经加进分镜的，按那一场的时长查（不然按 60 秒查过了，渲的时候才说关键帧超出场长）
        want = args[1].replace('\\', '/').strip()
        try:
            plan = json.loads((folder / '分镜.json').read_text(encoding='utf-8'))
            hit = next(s for s in plan.get('scenes', []) if s.get('template') == '3d-场景'
                       and str((s.get('text') or {}).get('scene', '')).replace('\\', '/').strip() == want)
            dur, used = float(hit['dur']), f'（按第 {hit["id"]} 场的 {float(hit["dur"]):g} 秒查）'
        except (OSError, ValueError, StopIteration, KeyError, TypeError, AttributeError):
            pass
    spec = tpl_custom({'scene': args[1]}, dur, folder)
    clean = validate(spec, dur, folder)
    n = len(clean['objects'])
    return (f'场景说明没问题{used}：{n} 个物体，{len(clean["captions"])} 条字幕。还没加的用 anim add {args[0]} 3d-场景 --text scene={args[1]} --dur 秒数 加一场'
            f'（不写 --dur 时这里按 60 秒查，关键帧的 t 别超过那一场的秒数）；已经加过的直接 anim render {args[0]}，渲之前会照改过的重新生成。'), 0


def cmd_model(args, ctx):
    pos = [a for a in args if not a.startswith('--')]
    if len(pos) < 2 or '--from' not in args:
        return '用法：anim 3d model 工程名 模型名 --from 脚本.sculta（脚本路径相对项目）', 2
    try:
        src = args[args.index('--from') + 1]
    except IndexError:
        return '--from 后面写脚本文件', 2
    name = pos[1]
    if not re.fullmatch(r'[\w一-鿿-]{1,40}', name):
        return f'模型名「{name}」只用中文、字母、数字、下划线和减号，40 个字以内', 2
    folder = _project_folder(ctx['work'], pos[0])
    script = _rel_inside(ctx['work'], src, '脚本')
    if not script.is_file():
        return f'找不到脚本 {src}', 2
    if script.stat().st_size > 64 * 1024:
        return '建模脚本超过 64 KB，拆成几个零件分别建', 2
    out_dir = _under(ctx['work'], ['动画', pos[0]] + MODEL_DIR.split('/'), '模型文件夹', make=True)
    out = out_dir / f'{name}.glb'
    i = 1
    while os.path.lexists(out):
        i += 1
        out = out_dir / f'{name}_{i}.glb'
    name = out.stem
    emit = ctx.get('emit')
    if emit:
        emit('progress', phase='model', name=name)
    ok, msg = sculta.build(script, out, stopping=ctx.get('stopping'))
    if not ok:
        return msg, 1
    return f'模型建好了：动画/{pos[0]}/{MODEL_DIR}/{name}.glb（{out.stat().st_size // 1024} KB）。分镜里写 "model": "{MODEL_DIR}/{name}.glb"。{msg}'.rstrip(), 0


def run(args, ctx):
    """anim 3d … 后面的参数。"""
    if not args or args[0] in ('help', '-h', '--help', '帮助'):
        if len(args) > 1 and args[1] in ('model', '建模', 'sculta'):
            return MODEL_HELP, 0
        return help_text(), 0
    sub, rest = args[0], list(args[1:])
    try:
        if sub == 'model':
            return cmd_model(rest, ctx)
        if sub == 'check':
            return cmd_check(rest, ctx)
        if sub in ('list', 'templates'):
            return '\n'.join(f'{k}：{v}' for k, v in TEMPLATES.items()), 0
    except ValueError as e:
        return str(e), 2
    return f'anim 3d 没有「{sub}」这个子命令；有 help、list、check、model', 2
