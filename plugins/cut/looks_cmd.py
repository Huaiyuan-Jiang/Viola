"""cut style：套预设库里的文字动画、花字、画面和贴纸动画（looks.py），能先量底下的画面再挑。
量画面只抽一帧（ffmpeg 读一帧小图，OpenCV 找人脸），一段一帧，不拖慢命令。"""
import difflib
import re
import subprocess
import shutil

from . import fx, looks
from .main import HIDE, Bad

PICK_WORDS = ('pick', 'auto')
MOODS = ('综艺', '正式', '温柔', '科技', '紧张', '复古')
GRAB_W = 384


def args_of(argv):
    """集名 [pick|auto|预设名 …] 片段编号 … [--len 秒] [--mood 调子] [--replace] [--why 原因] [--force]"""
    opts = dict(len=None, mood='', replace=False, why='', force=False, words='')
    rest, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a in ('--replace', '--force'):
            opts[a[2:]] = True
        elif a in ('--len', '--mood', '--why', '--words'):
            if i + 1 >= len(argv):
                raise Bad(f'{a} 后面要写值。写法：{looks.USAGE}')
            opts[a[2:]] = argv[i + 1]
            i += 1
        elif a.startswith('--'):
            raise Bad(f'cut style 没有 {a} 这个选项。写法：{looks.USAGE}')
        else:
            rest.append(a)
        i += 1
    if not rest:
        raise Bad(f'写法：{looks.USAGE}')
    episode, words = rest[0], rest[1:]
    action = words[0] if words and words[0] in PICK_WORDS else 'apply'
    if action != 'apply':
        words = words[1:]
    names = [w for w in words if w in looks.LIB]
    ids = [w for w in words if w not in looks.LIB]
    if not ids:
        raise Bad('请写要套的片段编号（c_ 开头，用 cut show 集名 查），或者写轨的编号（比如 t1，整条轨上的片段一起套）。')
    if action == 'apply' and not names:
        odd = next((w for w in ids if not w.startswith('c_') and not re.fullmatch(r'[vt]\d+', w)), None)
        if odd:
            close = difflib.get_close_matches(odd, list(looks.LIB), 3, 0.6)
            raise Bad(f'没有叫 {odd} 的预设。' + (f'你要的可能是 {"、".join(close)}。' if close else '') + '用 cut style list 看全部预设名。')
        raise Bad('请写预设名，或者写 pick（只量不改）、auto（量完直接套）。用 cut style list 看全部预设名。')
    tpls = [n for n in names if looks.LIB[n]['part'] == 'tpl']
    if tpls and len(names) > 1:
        raise Bad(f'文字模板 {tpls[0]} 自己就带了花字和进出场，要单独写：cut style 集名 {tpls[0]} 主字片段 [副字片段]。套完想换哪一样再单独套。')
    if action != 'apply' and names:
        raise Bad(f'{action} 是让软件自己挑，不用再写预设名；要指定预设就去掉 {action}。')
    if opts['mood'] and opts['mood'] not in MOODS:
        raise Bad(f'--mood 写 {"、".join(MOODS)} 之一，你写的是 {opts["mood"]!r}。不写就按画面猜。')
    if opts['len'] is not None:
        try:
            opts['len'] = float(opts['len'])
        except ValueError:
            raise Bad(f'--len 写秒数，比如 0.4，你写的是 {opts["len"]!r}。')
        if not 0.05 <= opts['len'] <= 10:
            raise Bad('--len 写 0.05 到 10 秒。')
    opts['words'] = [w.strip() for w in opts['words'].replace('，', ',').split(',') if w.strip()]
    if any(looks.LIB[n]['part'] == 'key' for n in names) and not opts['words']:
        raise Bad('关键词高亮要用 --words 写出要突出的词，几个用英文逗号分开，比如 --words 三倍,免费。')
    if opts['words'] and not any(looks.LIB[n]['part'] == 'key' for n in names):
        raise Bad('--words 只给关键词高亮（key 开头的预设）用。')
    return episode, action, names, list(dict.fromkeys(ids)), opts


def expand(doc, ids, clip_of):
    """片段编号原样留着；写的是轨的编号或名字时换成这条轨上的全部片段。认不出的照实说。"""
    out = []
    clips = {c.get('id') for t in doc['tracks'] for c in t.get('clips') or []}
    for tok in ids:
        if tok in clips:
            out.append(tok)
            continue
        track = next((t for t in doc['tracks'] if tok in (t.get('id'), t.get('name'))), None)
        if track is not None and not tok.startswith('c_'):
            if track.get('kind') == 'audio':
                raise Bad(f'{tok} 是声音轨，没有样式动画可套。')
            if not track.get('clips'):
                raise Bad(f'{tok} 这条轨上没有片段。')
            out += [c['id'] for c in track['clips']]
        elif tok.startswith('c_'):
            out.append(tok)
        else:
            close = [n for n in looks.LIB if any(part in n for part in tok.split('-') if len(part) > 2)][:4]
            raise Bad(f'没有叫 {tok} 的预设，也不是片段编号或轨的编号。'
                      + (f'你要的可能是 {"、".join(close)}。' if close else '') + '用 cut style list 看全部预设名。')
    return list(dict.fromkeys(out))


# ---------- 量画面 ----------

def numpy():
    """量画面要用 numpy（cut 的 needs 里写了）；没装时照实说，不抛 Python 的错。"""
    try:
        import numpy as np
    except ImportError:
        raise Bad('这台电脑的 Python 没装 numpy，量不了画面。装上再试：python -m pip install numpy；也可以不量，直接写预设名套用。')
    return np


def grab(work, clip, t, w, h):
    """片段在时间线第 t 秒的那一帧，缩到 w×h，回 numpy 数组（h, w, 3）0 到 1；读不了回 None。"""
    np = numpy()
    if clip.get('solid'):
        return np.ones((h, w, 3), dtype='float32') * np.array(looks.hex_rgb(clip['solid']), dtype='float32')
    exe = shutil.which('ffmpeg')
    path = (work / clip.get('media', '')) if clip.get('media') else None
    if not exe or not path or not path.is_file():
        return None
    src = clip.get('in', 0) if clip.get('freeze') else clip.get('in', 0) + (t - clip['start']) * clip.get('speed', 1)
    image = path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff')
    cmd = [exe, '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000'] + ([] if image else ['-ss', f'{max(0.0, src):.3f}']) + [
        '-i', str(path), '-frames:v', '1', '-vf', f'scale={w}:{h}', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-']
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=20, creationflags=HIDE, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0 or len(done.stdout) < w * h * 3:
        return None
    return np.frombuffer(done.stdout[:w * h * 3], dtype='uint8').reshape(h, w, 3).astype('float32') / 255


def placed(doc, c, W, H):
    """画面片段在画布上占的框（左、上、右、下，像素），按素材大小、scale、x、y 算，不算旋转和关键帧。纯色、量不出大小的当铺满。"""
    info = (doc.get('media') or {}).get(c.get('media') or '') or {}
    mw, mh = float(info.get('width') or 0), float(info.get('height') or 0)
    if c.get('solid') or mw <= 0 or mh <= 0:
        mw, mh = W, H
    k = min(W / mw, H / mh) * float(c.get('scale') or 1)
    cx, cy = W / 2 + float(c.get('x') or 0) * W / 2, H / 2 - float(c.get('y') or 0) * H / 2
    return cx - mw * k / 2, cy - mh * k / 2, cx + mw * k / 2, cy + mh * k / 2


def layer_under(doc, t, skip, point=None, W=1920, H=1080):
    """第 t 秒盖住 point（画布像素）的最上面那段画面（不算 skip 自己）。画面轨排在后面的画在上面；角上的小贴纸没盖到字就往下找。"""
    for tr in reversed([x for x in doc['tracks'] if x.get('kind') == 'video' and not x.get('hidden')]):
        for c in tr.get('clips') or []:
            if c.get('hidden') or c.get('id') == skip or c.get('opacity', 1) < 0.5:
                continue
            if not c['start'] - 1e-6 <= t < c['start'] + c['duration'] - 1e-6:
                continue
            if point:
                l, top, r, b = placed(doc, c, W, H)
                if not (l <= point[0] <= r and top <= point[1] <= b):
                    continue
            return tr, c
    return None, None


def text_box(doc, c, W, H):
    """文字大约占画布哪一块（左、上、右、下，像素），按字号、行宽估，往外多留一点：量的是字周围的底。"""
    size = float(c.get('size') or 8) * float(c.get('scale') or 1)
    line_h = size * 7.5 * min(W, H) / 1080
    rows = str(c.get('text') or ' ').split('\n')
    wide = min(max(len(r) for r in rows) * line_h, float(c.get('line_width') or 0.82) * W) * 1.3
    tall = line_h * len(rows) * 1.6
    cx, cy = W * (1 + float(c.get('x') or 0)) / 2, H * (1 - float(c.get('y') or 0)) / 2
    return max(0, cx - wide / 2), max(0, cy - tall / 2), min(W, cx + wide / 2), min(H, cy + tall / 2)


HUES = ((15, '红'), (45, '橙'), (70, '黄'), (165, '绿'), (200, '青'), (255, '蓝'), (290, '紫'), (335, '粉'), (361, '红'))


def color_name(rgb, sat):
    import colorsys
    h, l, s = colorsys.rgb_to_hls(*rgb)
    if sat < 0.15:
        return '黑' if l < 0.2 else '白' if l > 0.8 else '灰'
    deg = h * 360
    return next(n for lim, n in HUES if deg < lim)


def faces(frame):
    """整幅画面里的人脸框（占画面的几成：左、上、右、下）。没装 OpenCV 回 None。"""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    gray = cv2.cvtColor((frame * 255).astype(np.uint8), cv2.COLOR_RGB2GRAY)
    from .ops import face_model   # 按字节载：软件装在「程序文件-…」下，OpenCV 按中文路径打不开模型文件
    det = face_model(cv2)
    if det is None:
        return None
    h, w = gray.shape
    found = det.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(max(16, w // 24), max(16, w // 24)))
    return [(x / w, y / h, (x + fw) / w, (y + fh) / h) for x, y, fw, fh in (found if len(found) else [])]


def stats(region):
    np = numpy()
    lum = region[..., 0] * 0.2126 + region[..., 1] * 0.7152 + region[..., 2] * 0.0722
    mx, mn = region.max(axis=2), region.min(axis=2)
    sat = float(np.where(mx > 0.05, (mx - mn) / np.maximum(mx, 1e-6), 0).mean())
    gx, gy = np.abs(np.diff(lum, axis=1)), np.abs(np.diff(lum, axis=0))
    grad = (gx[:-1, :] + gy[:, :-1]) if gx.size and gy.size else np.zeros((1, 1))
    rgb = tuple(float(v) for v in region.reshape(-1, 3).mean(axis=0))
    return dict(luma=float(lum.mean()), rgb=rgb, sat=sat, warm=float((region[..., 0] - region[..., 2]).mean()),
                busy=min(1.0, float(grad.mean()) * 5), edges=float((grad > 0.25).mean()))


def measure(work, doc, c, kind):
    """量这一段（文字量它底下那块，画面量它自己）。回 (数, 说明底下是谁的一句)；量不了抛 Bad。"""
    cv = doc.get('canvas') or {}
    W, H = float(cv.get('width') or 1920), float(cv.get('height') or 1080)
    gw, gh = GRAB_W, max(2, int(round(GRAB_W * H / W / 2)) * 2)
    t = c['start'] + min(c['duration'] / 2, 1.0)
    if kind == 'text':
        l, top, r, b = text_box(doc, c, W, H)
        tr, under = layer_under(doc, t, c.get('id'), ((l + r) / 2, (top + b) / 2), W, H)
        if not under:
            frame = numpy().zeros((gh, gw, 3), dtype='float32') + looks.hex_rgb(cv.get('background') or '#000000')
            where = f'第 {t:g} 秒文字底下没有画面，量的是画布底色 {cv.get("background") or "#000000"}'
            L, T, R, B = 0, 0, W, H
        else:
            L, T, R, B = placed(doc, under, W, H)
            uh = max(2, int(round(GRAB_W * (B - T) / max(R - L, 1) / 2)) * 2)
            frame = grab(work, under, t, GRAB_W, uh)
            gw, gh = GRAB_W, uh
            where = f'第 {t:g} 秒字底下是 {tr["id"]} 的 {under["id"]}（{under.get("media") or "纯色 " + str(under.get("solid"))}）'
        if frame is None:
            raise Bad(f'读不出 {under.get("media")} 第 {t:g} 秒的画面（素材不在、或时间超出素材长度），量不了。可以直接写预设名套用。')
        # 字的框换成底下那段画面自己的坐标（0 到 1）；字伸到那段画面外面的部分不量
        u0, u1 = max(0.0, (l - L) / (R - L)), min(1.0, (r - L) / (R - L))
        v0, v1 = max(0.0, (top - T) / (B - T)), min(1.0, (b - T) / (B - T))
        x0, y0 = int(u0 * gw), int(v0 * gh)
        x1, y1 = max(int(u1 * gw), x0 + 2), max(int(v1 * gh), y0 + 2)
        m = stats(frame[y0:y1, x0:x1])
        box = (u0, v0, u1, v1)
    else:
        frame = grab(work, c, t, gw, gh)
        if frame is None:
            raise Bad(f'读不出 {c.get("media")} 第 {t:g} 秒的画面，量不了。可以直接写预设名套用。')
        m = stats(frame)
        where = f'第 {t:g} 秒这段自己的画面（{c.get("media") or "纯色"}）'
        box = (0, 0, 1, 1)
    fs = faces(frame)
    m['faces_all'] = None if fs is None else len(fs)
    m['faces'] = None if fs is None else sum(1 for f in fs if f[0] < box[2] and f[2] > box[0] and f[1] < box[3] and f[3] > box[1])
    m['face_boxes'] = fs or []
    return m, where


def describe(m):
    face = '人脸量不了（没装 OpenCV）' if m['faces'] is None else (
        f'整幅画面 {m["faces_all"]} 张人脸' + (f'，{m["faces"]} 张压在字的位置上' if m['faces'] else '，没有压在字的位置上') if m['faces_all'] else '没找到人脸')
    return (f'平均亮度 {m["luma"]:.2f}（0 黑 1 白），主色{color_name(m["rgb"], m["sat"])}，饱和度 {m["sat"]:.2f}，'
            f'细碎程度 {m["busy"]:.2f}（{"很花" if m["busy"] > 0.32 else "不花"}），高反差细边占 {m["edges"] * 100:.1f}%'
            f'（{"像有字或密集花纹" if m["edges"] > 0.06 else "不像有字"}），{face}')


def next_clip(track, c):
    """同一条画面轨上紧接着这一段的下一段（首尾相接才算，转场只放在这种切点上）。"""
    end = c['start'] + c['duration']
    return next((x for x in track.get('clips') or [] if abs(x['start'] - end) < 1e-3 and not x.get('hidden')), None)


def role_of(track, c):
    if track.get('kind') == 'text':
        sub = '字幕' in str(track.get('name') or '') or (float(c.get('y') or 0) <= -0.6 and len(str(c.get('text') or '')) > 8)
        return 'subtitle' if sub else 'title'
    return 'sticker' if not track.get('main') else 'video'


def face_hint(m, name, cid):
    if not m.get('faces'):
        return ''
    top = sum((f[1] + f[3]) / 2 for f in m['face_boxes']) / len(m['face_boxes']) < 0.5
    y = -0.72 if top else 0.72
    return f'字压在人脸上了，挪开：cut set {name} {cid} y={y:g}（挪到画面{"下" if top else "上"}方）。'


def contrast_line(m, art):
    cr, what = looks.art_contrast(art, m['rgb'])
    ok = '手机上看得清' if cr >= 4.5 else '勉强' if cr >= 3 else '看不清'
    return cr, f'{looks.LIB[art]["label"]}的{what}对比度 {cr:.1f}:1（{ok}）'


# ---------- 命令 ----------

def find_args(argv):
    """search 和 list … --find 的参数：词 … [--kind 类]。"""
    words, kind, i = [], '', 0
    while i < len(argv):
        if argv[i] in ('--kind', '--find'):
            if i + 1 >= len(argv):
                raise Bad(f'{argv[i]} 后面要写值。写法：cut style search 关键词 [--kind 类]')
            if argv[i] == '--kind':
                kind = argv[i + 1]
            else:
                words.append(argv[i + 1])
            i += 2
            continue
        if argv[i].startswith('--'):
            raise Bad(f'cut style search 没有 {argv[i]} 这个选项。写法：cut style search 关键词 [更多关键词] [--kind 类]')
        words.append(argv[i])
        i += 1
    return words, kind


def command(work, me, argv):
    from .ops import episode, load_doc, clip_of, step, rev
    from . import looks_find
    from . import favs
    if argv[:1] == ['fav']:   # 收藏
        try:
            return favs.command(work, argv[1:])
        except favs.Bad as e:
            raise Bad(str(e))
    if argv[:1] == ['search'] or (argv[:1] == ['list'] and '--find' in argv):
        words, kind = find_args(argv[1:])
        if argv[0] == 'list' and len(argv) > 1 and not argv[1].startswith('--') and argv[1] in looks_find.KIND_OF:
            kind, words = argv[1], [w for w in words if w != argv[1]]
        try:
            return looks_find.say_search(words, kind, starred=favs.names(work))
        except ValueError as e:
            raise Bad(str(e))
    if argv[:1] == ['list'] and len(argv) == 1:
        return looks.overview()
    if len(argv) >= 2 and argv[1] == 'pack':
        from .looks_pack import command as pack
        return pack(work, me, argv)
    if argv[:1] == ['list']:
        mine = [n for n in favs.names(work) if len(argv) < 2 or argv[1] == 'all' or favs.kind_of(n)[0] == looks_find.KIND_OF.get(argv[1], (argv[1],))[0]]
        top = ('你收藏的（排最前面）：' + '、'.join(f'★ {n} {favs.kind_of(n)[1]}' for n in mine) + '\n') if mine else ''
        try:
            return top + looks.listing(argv[1] if len(argv) > 1 else 'all') + (
                '\n挑法：先 cut style 集名 pick 片段编号，软件量底下的画面（亮度、主色、花不花、有没有人脸）按上面的说明挑，回话说为什么；'
                '想直接套用 auto；要指定就写名字，花字、入场、出场、循环可以一起写。') + (
                '\n这里的「立体」花字是平面画出来的厚度；要真三维（能转、有光影）的标题用 anim 的 3d-标题，cut style search 3D 看怎么写。'
                if len(argv) < 2 or argv[1] in ('all', 'art', 'tpl') else '')
        except ValueError as e:
            raise Bad(str(e))
    name, action, names, ids, o = args_of(argv)
    name, rel, path = episode(work, name)
    doc = load_doc(path, rel)
    ids = expand(doc, ids, clip_of)
    if action in PICK_WORDS and len(ids) > 12:
        raise Bad(f'{action} 一次最多量 12 段（每段要读一帧画面），你选了 {len(ids)} 段。先挑一段量，再把挑中的名字套到整条轨上。')
    found = []
    for cid in ids:
        tr, c = clip_of(doc, cid)
        if tr.get('kind') == 'audio':
            raise Bad(f'{cid} 是声音片段，没有样式动画可套。选文字或画面片段。')
        found.append((tr, c))
    picks, cuts = {}, {}
    if action in PICK_WORDS:
        lines = []
        for tr, c in found:
            m, where = measure(work, doc, c, tr['kind'])
            role = role_of(tr, c)
            mood, chosen, table = looks.pick(m, o['mood'], 'text' if tr['kind'] == 'text' else 'clip', role, c['duration'], seed=c['id'])
            picks[c['id']] = [n for n, _ in chosen.values()]
            label = f'「{str(c.get("text"))[:12]}」' if tr['kind'] == 'text' else ''
            lines.append(f'{c["id"]}{label}：{where}。{describe(m)}。')
            lines.append(f'- 调子按「{mood}」挑' + ('' if o['mood'] else '（没写 --mood，按画面的颜色、亮度猜的，不对就加 --mood 重挑）')
                         + f'；这一段当{dict(subtitle="字幕", title="标题或花字", sticker="贴纸", video="画面")[role]}看。')
            for cat, (n, why) in chosen.items():
                lines.append(f'- {looks.KINDS[cat]} {n} {looks.LIB[n]["label"]}：{why}。')
            if tr['kind'] == 'text':
                lines.append('- 挑选得分前 4 的花字和对比度：' + '、'.join(f'{n} {cr:.1f}:1' for _, n, cr, _ in table[:4])
                             + '（字的边缘和紧挨着的东西，WCAG 算法，4.5 以上手机上看得清）。')
                hint = face_hint(m, name, c['id'])
                if hint:
                    lines.append('- ' + hint)
                if role != 'subtitle':
                    tpl, why_t = looks_find.pick_template(c.get('text'), mood, m['rgb'])
                    lines.append(f'- 想整套换成模板（位置、字号、花字、进出场一起）：{tpl} {looks.LIB[tpl]["label"]}，{why_t}。照抄：cut style {name} {tpl} {c["id"]}')
            lines.append(f'- 照抄套上：cut style {name} {" ".join(picks[c["id"]])} {c["id"]}')
            nxt = next_clip(tr, c) if tr['kind'] == 'video' else None
            if nxt is not None:
                cv_ = doc.get('canvas') or {}
                gw = GRAB_W // 2
                gh = max(2, int(round(gw * float(cv_.get('height') or 1080) / float(cv_.get('width') or 1920) / 2)) * 2)
                fa, fb = grab(work, c, c['start'] + c['duration'] - 0.04, gw, gh), grab(work, nxt, nxt['start'] + 0.04, gw, gh)
                if fa is not None and fb is not None:
                    kind, secs_, why = fx.pick_transition(stats(fa), stats(fb), mood)
                    if not any((x.get('keys') or {}).get(p) for x in (c, nxt) for p in looks.TRANSITION_PROPS[kind]):
                        cuts[c['id']] = dict(kind=kind, duration=secs_)
                    lines.append(f'- 和后面 {nxt["id"]} 之间的转场 {kind} {looks.TRANSITION_DESC[kind][0]}：{why}。照抄：cut set {name} {c["id"]} transition={kind}:{secs_:g}')
        if action == 'pick':
            return '\n'.join(lines + ['只量了、没改。要换哪一类就把那个名字换掉再套；cut style list 看全部说明。'])
        report = lines
    else:
        report = []

    def plan(d):
        changed, notes, skipped = [], [], 0
        if names and looks.LIB[names[0]]['part'] == 'tpl':
            pairs = [clip_of(d, cid) for cid in ids]
            if any(t.get('locked') for t, _ in pairs):
                raise Bad('有片段在锁住的轨上，先解锁。')
            try:
                news, notes = looks.apply_template(names[0], [(t['kind'], c) for t, c in pairs], d.get('canvas') or {})
            except ValueError as e:
                raise Bad(str(e))
            changed = [(t, c, new, names) for (t, c), new in zip(pairs, news) if new != c]
            ids_ = []
        else:
            ids_ = ids
        for cid in ids_:
            tr, c = clip_of(d, cid)
            if tr.get('locked'):
                raise Bad(f'{cid} 在锁住的轨 {tr["id"]} 上，先解锁。')
            want = picks.get(cid, names)
            kind = 'text' if tr['kind'] == 'text' else 'video'
            try:
                new, more = looks.apply(kind, c, want, o['len'], o['replace'], o['words'])
            except looks.Conflict as e:
                raise Bad(str(e) + f'确认要换掉就加 --replace。用 cut show {name} {cid} 看现有的关键帧。')
            except ValueError as e:
                raise Bad(f'{cid}：{e}')
            notes += [f'{cid} {x}' for x in more if '没有要突出的词' not in x]
            skipped += any('没有要突出的词' in x for x in more)
            if cid in cuts and not c.get('transition'):   # auto：量出来的转场也放上（已有转场的不动）
                new = dict(new, transition=cuts[cid])
            if new != c:
                changed.append((tr, c, new, want))
        if not changed:
            raise Bad('字幕里都没有 --words 写的词，没有改动。核对一下用词（要和字幕里的字一模一样）。' if skipped == len(ids) and o['words']
                      else '选中的片段已经是这个样子了，没有改动。')
        labels = sorted({looks.LIB[n]['label'] for *_, want in changed for n in want})
        what = f'给 {len(changed)} 个片段套了「{"、".join(labels)}」'

        def apply(_d):
            for _, clip, new, _ in changed:
                clip.clear()
                clip.update(new)

        def say(d2):
            out = [what + '。' + rev(d2)]
            for i, (tr, _, new, want) in enumerate(changed[:5]):
                arts = [n for n in want if looks.LIB[n]['part'] == 'art']
                keys_ = [n for n in want if looks.LIB[n]['part'] == 'key']
                if looks.LIB[want[0]]['part'] == 'tpl':
                    layer = [x[2]['id'] for x in changed].index(new['id'])
                    want = looks.LIB[want[0]]['parts'][layer]['names']
                    arts = [n for n in want if looks.LIB[n]['part'] == 'art']
                moves = [n for n in want if looks.LIB[n]['part'] not in ('art', 'key')]
                bits = []
                if keys_ and (new.get('fx') or {}).get('hl'):
                    bits.append(f'{looks.LIB[keys_[0]]["label"]}标了「{"、".join(new["fx"]["hl"].split("|"))}」')
                for n in moves:
                    props = [p for p in looks.LIB[n]['props']] or ['不透明度']
                    bits.append(f'{n}（{looks.LIB[n]["label"]}，写成 {"、".join(props)} 关键帧' + ('和渐显渐隐' if looks.LIB[n].get('alpha') else '') + '）')
                if arts and not picks and i < 3:   # 量一帧要零点几秒，整条轨一起套时只量前三段
                    try:
                        m, _ = measure(work, d2, new, 'text')
                        cr, line = contrast_line(m, arts[0])
                        bits.append(line + (f'；底下亮度 {m["luma"]:.2f}，换 {max(looks.ART, key=lambda a: looks.art_contrast(a, m["rgb"])[0])} 最清楚' if cr < 3 else ''))
                        hint = face_hint(m, name, new['id'])
                        if hint:
                            bits.append(hint)
                    except Bad as e:
                        bits.append(str(e))
                elif arts:
                    bits.append(f'花字 {arts[0]}')
                if new['id'] in cuts and new.get('transition') == cuts[new['id']]:
                    tr_ = cuts[new['id']]
                    bits.append(f'片尾和下一段之间放了{looks.TRANSITION_DESC[tr_["kind"]][0]} {tr_["duration"]:g} 秒')
                out.append(f'- {new["id"]}：' + '；'.join(bits) + '。')
            if len(changed) > 5:
                out.append(f'- 另外 {len(changed) - 5} 段同样套好了，不一一列。')
            if skipped:
                out.append(f'- {skipped} 段字里没有 {"、".join(o["words"])}，没标高亮。')
            if notes:
                out.append('- ' + '；'.join(notes[:8]) + '。')
            out.append(f'都是普通的关键帧和文字样式，剪辑页里能逐项改。用 cut show {name} {changed[0][2]["id"]} 核对，导出前可以 cut export {name} --draft 看效果。')
            return '\n'.join(report + out)
        first = changed[0]
        return dict(what=what, track=first[0]['id'], clip=first[1]['id'], at=first[1]['start'], dur=first[1]['duration'],
                    tracks=list(dict.fromkeys(t['id'] for t, *_ in changed)), apply=apply, say=say)
    return step(work, me, name, 'preset', plan, o['why'], o['force'], near=dict(clip=ids[0]))
