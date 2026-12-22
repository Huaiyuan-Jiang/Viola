"""画面属性改完以后，回话里给软件自己量出来的数：蒙版留下的那一块在画布上的像素范围、有没有出画布；
混合模式这一段叠在哪条轨的哪一段上面。AI 不看画面也能核对改对没有。

蒙版的算式照 shell/cut/model.js 的 maskAlpha（剪辑页和成片同一套）；画面摆在哪照 ops.pic_rect（裁剪以后整个放进画布，再乘 scale，中心挪 x、y）。"""
import math
import os

from . import wrap



def quiet(fn):
    """量的那一句只是附带的：量不出（手写的时间线缺项、数不对）就不说，不能让改好的那一步失败。"""
    def wrapped(*a, **k):
        try:
            return fn(*a, **k)
        except (KeyError, TypeError, ValueError, ZeroDivisionError, AttributeError, OverflowError, IndexError):
            return ''
    wrapped.__name__, wrapped.__doc__ = fn.__name__, fn.__doc__
    return wrapped


GRID = 48   # 蒙版在画面上撒多少格点来量（48×48，一次不到 10 毫秒）


def mask_alpha(m, x, y, ar):
    """和 model.js 的 maskAlpha 一样：x、y 是这一层里的位置（0 到 1），ar 是这一层的宽高比。"""
    px, py = (x - m['x']) * ar, y - m['y']
    a = math.radians(m.get('angle') or 0)
    if a:
        px, py = px * math.cos(a) + py * math.sin(a), -px * math.sin(a) + py * math.cos(a)
    if m['shape'] == 'linear':
        f = m['feather'] * 0.5
        keep = min(1, max(0, 0.5 - py / f)) if f > 0 else float(py <= 0)
    else:
        u, v = abs(px * 2 / (m['w'] * ar)), abs(py * 2 / m['h'])
        r = v if m['shape'] == 'mirror' else max(u, v) if m['shape'] == 'rect' else math.hypot(u, v)
        keep = min(1, max(0, (1 - r) / m['feather'])) if m['feather'] > 0 else float(r <= 1)
    return 1 - keep if m.get('invert') else keep


def canvas_of(doc):
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    return wrap.num(cv.get('width'), 1920) or 1920, wrap.num(cv.get('height'), 1080) or 1080


def mask_facts(doc, clip, mw, mh):
    """蒙版留下的那一块：占画面几成、在画布上的外框（左上右下，像素）、几成落在画布外。素材宽高不知道时回 None。"""
    m = clip.get('mask')
    if not isinstance(m, dict) or not mw or not mh:
        return None
    W, H = canvas_of(doc)
    crop = clip.get('crop') if isinstance(clip.get('crop'), dict) else {}
    pw = max(1.0, mw * (1 - wrap.num(crop.get('l')) - wrap.num(crop.get('r'))))
    ph = max(1.0, mh * (1 - wrap.num(crop.get('t')) - wrap.num(crop.get('b'))))
    s = min(W / pw, H / ph) * (wrap.num(clip.get('scale'), 1.0) or 1.0)
    cx, cy = W / 2 + wrap.num(clip.get('x')) * W / 2, H / 2 - wrap.num(clip.get('y')) * H / 2
    rot = math.radians(wrap.num(clip.get('rotation')))
    co, si = math.cos(rot), math.sin(rot)
    fh, fv = -1 if clip.get('flip_h') else 1, -1 if clip.get('flip_v') else 1
    kept, inside, box = 0, 0, [math.inf, math.inf, -math.inf, -math.inf]
    for j in range(GRID):
        for i in range(GRID):
            u, v = (i + 0.5) / GRID, (j + 0.5) / GRID
            if mask_alpha(m, u, v, pw / ph) < 0.5:
                continue
            kept += 1
            dx, dy = (u - 0.5) * pw * s * fh, (v - 0.5) * ph * s * fv
            X, Y = cx + dx * co - dy * si, cy + dx * si + dy * co
            box = [min(box[0], X), min(box[1], Y), max(box[2], X), max(box[3], Y)]
            inside += 0 <= X <= W and 0 <= Y <= H
    if not kept:
        return dict(share=0, box=None, out=0, W=W, H=H)
    hx, hy = pw * s / GRID / 2, ph * s / GRID / 2   # 格点是格子中心：外框往外补半格（转了角的按两边里大的那个补）
    if rot % (2 * math.pi):
        hx = hy = max(hx, hy)
    box = [round(box[0] - hx), round(box[1] - hy), round(box[2] + hx), round(box[3] + hy)]
    return dict(share=kept / GRID / GRID, box=box, out=1 - inside / kept, W=W, H=H)


def mask_note(doc, clip, mw, mh):
    f = mask_facts(doc, clip, mw, mh)
    if f is None:
        return ''
    if not f['share']:
        how = '挪一下 y 或 angle' if clip['mask'].get('shape') == 'linear' else '把 w、h 调大'
        return f'量了一下：这个蒙版把整段画面都挡掉了，什么都看不见；要反过来留就改 invert，或{how}。'
    l, t, r, b = f['box']
    where = f'量了一下：蒙版留下画面的 {f["share"]:.0%}，在 {int(f["W"])}×{int(f["H"])} 的画布上约从（{l}, {t}）到（{r}, {b}）像素'
    if f['out'] > 0.01:
        return where + f'，其中 {f["out"]:.0%} 落在画布外看不到。'
    return where + '，都在画布里。'


DARK = ('multiply', 'darken', 'color_burn', 'linear_burn', 'overlay', 'soft_light')   # 叠在纯黑上整块变黑
LIGHT = ('screen', 'lighten', 'color_dodge')   # 叠在纯黑上和正常叠一样
NAMES = {'multiply': '正片叠底', 'screen': '滤色', 'overlay': '叠加', 'soft_light': '柔光', 'hard_light': '强光', 'lighten': '变亮', 'darken': '变暗',
         'color_burn': '颜色加深', 'color_dodge': '颜色减淡', 'linear_burn': '线性加深'}


def blend_note(doc, track, clip):
    """混合模式混的是下面已经画好的画面：说清这一段时间里下面是哪条轨的哪一段，哪几秒下面是空的（只有底色）。"""
    s, e = float(clip['start']), float(clip['start']) + float(clip['duration'])
    tracks = doc.get('tracks') or []
    below = []
    for t in tracks[:tracks.index(track)] if track in tracks else []:
        if t.get('kind') != 'video' or t.get('hidden'):
            continue
        for c in t.get('clips') or []:
            a, b = max(s, float(c['start'])), min(e, float(c['start']) + float(c['duration']))
            if b - a > 1e-6 and not c.get('hidden'):
                below.append((a, b, t, c))
    mode = NAMES.get(clip['blend'], clip['blend'])
    said = [f'{t.get("id")} 的 {c.get("id")}（{c.get("media") or "纯色 " + str(c.get("solid"))}）第 {a:g} 到 {b:g} 秒' for a, b, t, c in sorted(below, key=lambda x: x[0])[:3]]
    more = f' 等 {len(below)} 段' if len(below) > 3 else ''
    gaps, at = [], s
    for a, b, _, _ in sorted(below, key=lambda x: x[0]):
        if a > at + 1e-3:
            gaps.append((at, a))
        at = max(at, b)
    if e > at + 1e-3:
        gaps.append((at, e))
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    bg = str(cv.get('background') or '#000000').lower()
    fill = cv.get('fill') if isinstance(cv.get('fill'), dict) else None
    under = f'底色 {bg}'
    if fill:   # 画布垫了背景（cut canvas --fill）：空的地方混在背景上，不是纯底色
        under = f'背景图 {fill.get("media")}' if fill.get('kind') == 'image' else '模糊背景（主轨画面放大模糊）'
    text = f'这一段按{mode}混在 ' + '、'.join(said) + more + ' 上面。' if said else f'这一段下面没有别的画面，只会按{mode}混在{under} 上。'
    if gaps and said:
        text += '其中 ' + '、'.join(f'{a:g} 到 {b:g} 秒' for a, b in gaps[:3]) + f' 下面是空的，只混在{under} 上。'
    if gaps and not fill and bg == '#000000' and clip['blend'] in DARK:
        text += f'{mode}混在纯黑底色上会整块变黑；要看到效果，先在下面一条画面轨放画面，或用 cut canvas 换底色。'
    elif gaps and not fill and bg == '#000000' and clip['blend'] in LIGHT:
        text += f'{mode}混在纯黑底色上和正常叠一样，看不出效果。'
    return text


@quiet
def after_set(doc, track, clip, keys, info):
    """cut set 改完画面属性以后接在回话里的一句；这次没改这几样就回空串。info 是 doc['media'] 里记的素材宽高。"""
    if track.get('kind') != 'video' or clip.get('solid'):
        return ''
    out = []
    if 'blend' in keys and clip.get('blend'):
        out.append(blend_note(doc, track, clip))
    if 'mask' in keys and clip.get('mask'):
        mw, mh = (info or {}).get('width'), (info or {}).get('height')
        out.append(mask_note(doc, clip, mw, mh))
    if {'crop', 'scale', 'x', 'y'} & set(keys):
        out.append(place_note(doc, clip, info))
    return ''.join(x for x in out if x)


@quiet
def place_note(doc, clip, info):
    """改了裁剪、大小、位置以后：这段画面在画布上多大、什么形状、在哪一块（裁成竖条不说成方形，右侧偏中不说成右下角）。不算旋转和关键帧。"""
    from .ops import pic_rect
    W, H = float(doc['canvas']['width']), float(doc['canvas']['height'])
    mw, mh = float((info or {}).get('width') or 0), float((info or {}).get('height') or 0)
    moving = set(clip.get('keys') or {}) & {'x', 'y', 'scale', 'rotation', 'crop'}
    if mw <= 0 or mh <= 0 or float(clip.get('rotation') or 0) % 180 or moving:   # 转过、打了关键帧的外框会变，这里只量静止不转的，不说错
        return ''
    L, T, R, B = pic_rect(W, H, clip, mw, mh)
    w, h = R - L, B - T
    shape = '方形' if abs(w / h - 1) < 0.06 else ('横长方形' if w > h else '竖长方形')
    if L <= 1 and T <= 1 and R >= W - 1 and B >= H - 1:
        return f'量了一下：这段铺满画面，画面上是 {w:.0f}×{h:.0f} 像素的{shape}（画面 {W:.0f}×{H:.0f}）。'
    col = '左中右'[min(2, max(0, int((L + R) / 2 / W * 3)))]
    row = '上中下'[min(2, max(0, int((T + B) / 2 / H * 3)))]
    spot = {'中中': '正中'}.get(col + row) or (f'{row}边中间' if col == '中' else f'{col}边中间' if row == '中' else f'{col}{row}角')
    return (f'量了一下：这段在画面上是 {w:.0f}×{h:.0f} 像素的{shape}（宽占画面 {w / W:.0%}、高占 {h / H:.0%}），从左 {L:.0f}、上 {T:.0f} 到左 {R:.0f}、上 {B:.0f}（画面 {W:.0f}×{H:.0f}），'
            f'在画面{spot}{"，有一部分出了画面" if L < -1 or T < -1 or R > W + 1 or B > H + 1 else ""}。')


@quiet
def key_note(doc, clip, at, info):
    """蒙版打了关键帧以后：量第 at 秒（全片时间）那一刻的蒙版留下哪一块。"""
    from .ops import MASK_KEYS, interp
    m = dict(clip.get('mask') or {})
    u = at - float(clip['start'])
    for prop in MASK_KEYS:
        rows = (clip.get('keys') or {}).get(prop)
        if rows:
            m[prop[5:]] = interp(rows, u, prop)
    note = mask_note(doc, dict(clip, mask=m), (info or {}).get('width'), (info or {}).get('height'))
    return note.replace('量了一下：', f'量了一下第 {at:g} 秒：', 1)


# ---------- 背景填充（cut canvas --fill） ----------
FILL_HOW = ('背景填充写 --fill blur（主轨画面放大铺满再模糊，垫在没铺满的地方）、--fill blur:0.08（模糊半径占画布高的几成，0.005 到 0.2，默认 0.04）、'
            '--fill 素材/背景.png（一张图铺满垫底）或 --fill none（去掉，只留底色）。')


def fill_value(text):
    """--fill 的写法换成 canvas 里的 fill；none 回空表（去掉）。图片路径在 fill_media 里核。"""
    from .ops import Bad
    s = str(text).strip()
    if s.lower() in ('none', 'off', '无', '不垫'):
        return {}
    if s.lower() in ('blur', '模糊') or s.lower().startswith('blur:'):
        amount = 0.04
        if ':' in s:
            try:
                amount = float(s.split(':', 1)[1])
            except ValueError:
                amount = -1
        if not math.isfinite(amount) or not 0.005 <= amount <= 0.2:
            raise Bad('模糊半径写 0.005 到 0.2 之间的数（占画布高的几成），比如 --fill blur:0.06。' + FILL_HOW)
        return {'fill': {'kind': 'blur', 'amount': round(amount, 6)}}
    return {'fill': {'kind': 'image', 'media': s.replace(chr(92), '/').strip('/')}}


def fill_media(work, text):
    """--fill 写的是图片时：核它在项目里、是图片，量好大小。回 (相对路径, 量到的信息) 或 None。"""
    from .ops import Bad, media_kind, media_path, probe
    if text is None:
        return None
    value = fill_value(text).get('fill')
    if not value or value['kind'] != 'image':
        return None
    rel = value['media']
    if media_kind(rel) != 'image':
        raise Bad(f'--fill 后面要写 blur 或者项目里一张图片的路径（png、jpg 这类），{rel} 不是。' + FILL_HOW)
    missing = Bad(f'项目里找不到 {rel}，先把图片放进项目（比如 素材/ 文件夹）再写 --fill 素材/图名.png。')
    try:
        rel, path = media_path(work, rel)
    except Bad:
        raise missing from None
    if not os.path.isfile(path):
        raise missing
    info = probe(path)
    if not info or not info.get('width'):
        raise Bad(f'{rel} 读不出来，换一张图片。')
    return rel, info


@quiet
def fill_note(doc, cv, known):
    """垫了背景以后：主轨哪几段没铺满画布、空出多少像素（就是背景露出来的地方）。"""
    fill = cv.get('fill')
    if not fill:
        return '已去掉背景填充，没铺满的地方是底色。'
    W, H = canvas_of({'canvas': cv})
    tracks = [t for t in doc.get('tracks') or [] if t.get('kind') == 'video']
    main = next((t for t in tracks if t.get('main')), tracks[0] if tracks else None)
    clips = [c for c in (main or {}).get('clips') or [] if c.get('media') and not c.get('solid')]
    gaps = []
    for c in clips:
        info = known(c['media']) or {}
        if not info.get('width'):
            continue
        from .ops import pic_rect
        l, t, r, b = pic_rect(W, H, c, info['width'], info['height'])
        left, top, right, bottom = max(0, l), max(0, t), max(0, W - r), max(0, H - b)
        if max(left, top, right, bottom) >= 1:
            gaps.append(f'{c["id"]}（{c["media"]}）只占 {round(min(r, W) - max(l, 0))}×{round(min(b, H) - max(t, 0))}，'
                        + '、'.join(f'{side}空 {round(v)}' for side, v in (('左', left), ('右', right), ('上', top), ('下', bottom)) if v >= 1) + ' 像素')
    what = f'背景垫的是 {fill["media"]}（铺满整个画布）' if fill['kind'] == 'image' else f'背景垫的是主轨画面放大模糊（半径 {fill["amount"]:g} × 画布高 = {fill["amount"] * H:.0f} 像素）'
    if not clips:
        return what + '。主轨上还没有画面。'
    if not gaps:
        return what + f'。量了一下：主轨 {len(clips)} 段画面都铺满了 {int(W)}×{int(H)} 的画布，背景暂时看不到，换画幅或缩小画面时才露出来。'
    return what + f'。量了一下：主轨 {len(clips)} 段里 {len(gaps)} 段没铺满 {int(W)}×{int(H)} 的画布，背景露在这里：' + '；'.join(gaps[:5]) + ('…' if len(gaps) > 5 else '') + '。'
