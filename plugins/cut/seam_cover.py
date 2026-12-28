"""上层画面盖住下层的转场：转场设在一条画面轨的切点上，那几秒上面另一条轨有一段不透明、把它整个盖住的画面，
成片里只看到上层那段在切点硬切，转场发生在被盖住的那一层（比如带背景的抠像成品放在 v2，叠化设在 v1）。

改完时间线的回话（reply_measure.after）、cut still 和 cut still --review 的提醒都用这里：说哪一处转场被谁盖住、盖住了哪一半。
上层那一段自己就盖满下层那一段（起止对齐、同速、换过去声音和画面设置都不变）时，给出把它换进这一层、替掉原段的照抄命令
（cut swap，位置大小不同再 cut paste，最后 cut rm），转场就落在它身上；换了会丢声音、丢画面设置或删掉上层多出来的部分时，只提醒不给命令。
只按摆法算（和 reply_measure、剪辑页同一套），不读画面；上层素材可能带透明（mov、webm、png 这类）时用 ffprobe 看一眼像素格式，看不出就当带透明、不报。"""
import json
import re
import shlex
import shutil
import subprocess
import time
from collections import Counter

from . import reply_measure as R

OPAQUE = .999     # 不透明度到这么多才算挡得住
FULL = .995       # 下层看得见的那些点里，被上层挡住这么多才算整个盖住
SPOTS = (.9, .5, .1)   # 每一半在离切点 转场半长 × 这几成 的地方取样，三处都整个盖住才算这一半被盖住
EPS = 1e-3
WALL = 0.5        # 一次最多算这么多秒，算不完的切点不说（长时间线上不拖慢命令）
LOOK = 20         # 一条命令里认脸一共最多花这么多秒：几十张配图每一头要看一两格，不设上限转场会加不上
LOCKED = 8        # 拿着锁时最多再花这么多秒：别的成员等锁等 10 秒就报没改成（live.wait_s）
ALPHA_EXT = re.compile(r'\.(mov|webm|mkv|avi|png|webp|gif|apng|tiff?)$', re.I)   # 这些格式可能带透明
ALPHA_FMT = re.compile(r'yuva|rgba|argb|bgra|abgr|gbrap|^ya|pal8')
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
PLACE = ('x', 'y', 'scale', 'rotation')   # cut paste --groups transform 搬的那几样（attributes.py 的 transform 组）
SOUND = ('volume', 'fade_in', 'fade_out', 'fade_in_from', 'fade_out_to', 'fade_in_curve', 'fade_out_curve', 'fade_in_part', 'fade_out_part')   # 声音那几样：上层出声时才比（落轨默认带的 30 毫秒声音淡入淡出不算画面不一样）
FREE = {'id', 'start', 'duration', 'media', 'in', 'transition', 'shot', 'shot_source', 'group', 'why', 'keys', 'speed'}   # 换段时本来就该不一样、或另外比的
DEFAULT = dict(x=0.0, y=0.0, scale=1.0, rotation=0.0, opacity=1.0, volume=1.0, speed=1.0, blend='normal', flip_h=False, flip_v=False,
               reverse=False, freeze=False, hidden=False, fade_in=0.0, fade_out=0.0, alpha_in=0.0, alpha_out=0.0)
_ALPHA = {}


def end(c):
    return R.num(c.get('start')) + R.num(c.get('duration'))


def seams(doc):
    """设了转场的切点：[(轨, 前段, 后段, 切点秒, 转场秒)]。和剪辑页 model.js 的 flatten 同一个认法：先去掉隐藏的片段，首尾相接，转场不长于两边任一段。"""
    out = []
    for tr in doc.get('tracks') or []:
        if not isinstance(tr, dict) or tr.get('kind') != 'video' or tr.get('hidden'):
            continue
        clips = sorted((c for c in tr.get('clips') or [] if isinstance(c, dict) and not c.get('hidden')), key=lambda c: R.num(c.get('start')))
        for a, b in zip(clips, clips[1:]):
            t = a.get('transition')
            if not isinstance(t, dict) or t.get('kind') in (None, 'none') or abs(R.num(b.get('start')) - end(a)) > EPS:
                continue
            d = min(R.num(t.get('duration'), .5), R.num(a.get('duration')), R.num(b.get('duration')))
            if d > .02:
                out.append((tr, a, b, end(a), d))
    return out


def see_through(work, doc, c):
    """上层这段素材可能带透明：带透明就挡不住下面，不报。mp4 这类不带；mov、webm、png 这类问 ffprobe，问不出当带透明。"""
    if c.get('solid'):
        return False
    rel = str(c.get('media') or '')
    if not ALPHA_EXT.search(rel):
        return False
    path = R.media_path(work, rel) if work else None
    if path is None:
        return True
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return True
    if key not in _ALPHA:
        exe = shutil.which('ffprobe')   # 只在要量的时候找：一次核对要问同一段几千遍，每遍都找一次要几十秒
        if not exe:
            return True
        try:
            done = subprocess.run([exe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=pix_fmt', '-of', 'json', str(path)],
                                  capture_output=True, timeout=R.room(2), creationflags=HIDE, stdin=subprocess.DEVNULL)
            fmt = str(((json.loads(done.stdout.decode('utf-8', 'replace') or '{}').get('streams') or [{}])[0]).get('pix_fmt') or '')
        except (OSError, subprocess.SubprocessError, ValueError, IndexError, AttributeError):
            return True
        if not fmt:
            return True
        _ALPHA[key] = bool(ALPHA_FMT.search(fmt))
    return _ALPHA[key]


def opaque_at(c, t):
    """这一刻这段画面整个不透明（不透明度、渐显渐隐、叠加模式都算上）。"""
    if R.value_at(c, 'opacity', t) < OPAQUE or str(c.get('blend') or 'normal') != 'normal':
        return False
    s, e = R.num(c.get('start')), end(c)
    return not (t < s + R.num(c.get('alpha_in')) - 1e-6 or t > e - R.num(c.get('alpha_out')) + 1e-6)


def hidden(work, doc, c, t, seen):
    """第 t 秒 c 是不是被上层不透明画面整个盖住：回 (整个盖住?, 挡得最多的 (轨, 片段), 它一段就盖满?)。"""
    layers = R.live_at(doc, t)
    at = next((i for i, x in enumerate(layers) if x[1] is c), None)
    if at is None:
        return False, None, False
    _, _, L, m = layers[at]
    above = []
    for x in layers[at + 1:]:
        if opaque_at(x[1], t):
            if id(x[1]) not in seen:   # 每段上层素材只问一次带不带透明
                seen[id(x[1])] = see_through(work, doc, x[1])
            if not seen[id(x[1])]:
                above.append(x)
    if not above:
        return False, None, False
    W, H, _ = R.canvas_of(doc)
    pts = R.grid(W, H)
    top = lambda X, Y: next(((x[0]['id'], x[1]['id']) for x in reversed(above) if R.shows(x[1], x[2], x[3], X, Y)), None)   # noqa: E731
    if any(R.shows(c, L, m, X, Y) and top(X, Y) is None for X, Y in pts[::97]):   # 先粗看二十几个点：有一点露着就不可能整个盖住（画中画、角标这类不用逐点算）
        return False, None, False
    mine = [(X, Y) for X, Y in pts if R.shows(c, L, m, X, Y)]
    if not mine:
        return False, None, False
    who = Counter(top(X, Y) for X, Y in mine)
    if 1 - who.pop(None, 0) / len(mine) < FULL or not who:
        return False, None, False
    (tid, cid), most = who.most_common(1)[0]
    return True, next((x[0], x[1]) for x in above if x[0]['id'] == tid and x[1]['id'] == cid), most / len(mine) >= FULL


def uppers(doc, tr, lo, hi):
    """tr 上面那几条画面轨里，和 lo 到 hi 秒有重叠的片段（还没看透不透明、盖不盖得住）。"""
    tracks = [t for t in doc.get('tracks') or [] if isinstance(t, dict)]
    at = next((i for i, t in enumerate(tracks) if t is tr), None)
    above = tracks[at + 1:] if at is not None else []
    return [c for t in above if t.get('kind') == 'video' and not t.get('hidden') for c in t.get('clips') or []
            if isinstance(c, dict) and not c.get('hidden') and R.num(c.get('start')) < hi and end(c) > lo]


def covered(work, doc, only=None):
    """被上层整个盖住的转场：[dict(track, a, b, cut, dur, sides={'a': (轨, 片段, 一段就盖满?), 'b': …})]，sides 是哪一半被谁盖住。
    一半里三处取样都整个盖住才算这一半被盖住。only 是片段编号：给了就只算转场两边或上层重叠片段里有它们的切点。算满 WALL 秒就停。"""
    out, seen, stop = [], {}, time.perf_counter() + WALL
    for tr, a, b, cut, d in seams(doc):
        if time.perf_counter() > stop:
            break
        lo, hi = cut - d / 2, cut + d / 2
        over = uppers(doc, tr, lo, hi)
        if not over or only is not None and not ({a.get('id'), b.get('id')} | {c.get('id') for c in over}) & only:
            continue
        sides = {}
        for side, c, times in (('a', a, [cut - f * d / 2 for f in SPOTS]), ('b', b, [cut + f * d / 2 for f in reversed(SPOTS)])):
            got = []
            for t in times:
                full, k, alone = hidden(work, doc, c, t, seen)
                if not full:
                    break
                got.append((k, alone))
            if len(got) == len(times):
                k = Counter((x[0]['id'], x[1]['id']) for x, _ in got).most_common(1)[0][0]
                pick = [(x, alone) for x, alone in got if (x[0]['id'], x[1]['id']) == k]
                sides[side] = (pick[0][0][0], pick[0][0][1], len(pick) == len(got) and all(alone for _, alone in pick))
        if sides:
            out.append(dict(track=tr, a=a, b=b, cut=cut, dur=d, sides=sides))
    return out


def alone_covers(work, doc, c, low, t, seen):
    """第 t 秒上层 c 自己一段就把下层 low 看得见的地方整个盖住（整张不透明、不带透明）。"""
    if not opaque_at(c, t):
        return False
    if id(c) not in seen:
        seen[id(c)] = see_through(work, doc, c)
    if seen[id(c)]:
        return False
    live = {id(x[1]): x for x in R.live_at(doc, t)}
    if id(c) not in live or id(low) not in live:
        return False
    _, _, L, m = live[id(low)]
    _, _, Lc, mc = live[id(c)]
    W, H, _ = R.canvas_of(doc)
    mine = [(X, Y) for X, Y in R.grid(W, H) if R.shows(low, L, m, X, Y)]
    return bool(mine) and sum(R.shows(c, Lc, mc, X, Y) for X, Y in mine) / len(mine) >= FULL


class Look:
    """一条命令里认脸的本子：同一格只看一次，一共最多花 left 秒，花完就不再看，late 记成 True（问每一段以前先改回 False）。"""

    def __init__(self, left=LOOK):
        self.left, self.seen, self.late = left, {}, False

    def __call__(self, path, at, image):
        from . import ops
        key = str(path), None if image else round(at, 3)
        if key in self.seen:
            return self.seen[key]
        begin = time.perf_counter()
        got = ops.face_boxes(path, at, image, self.left) if self.left > .1 else None   # 剩不到 0.1 秒看不完一格
        self.left -= time.perf_counter() - begin
        if got is None and self.left <= .1:
            self.late = True
        else:
            self.seen[key] = got
        return got


def hiding(work, doc, c, near, look):
    """上层这一段是不是拿来挡东西的：不透明的纯色块、自己糊着的都算；图片要底下真有一张脸被它盖住一半以上（near 是看哪几秒）。
    不是回 False，图片底下看不了回 None，时间用完了没看全、看过的那格里也没有脸回 'late'。"""
    if R.value_at(c, 'opacity', near[0]) < OPAQUE or str(c.get('blend') or 'normal') != 'normal':
        return False
    if c.get('solid') or R.num(c.get('blur')) > 0 or any(isinstance(e, dict) and e.get('kind') == 'blur' for e in c.get('effects') or []):
        return True
    from . import ops
    if ops.media_kind(str(c.get('media') or '')) != 'image':
        return False
    look.late = False
    face = ops.face_covered(work, doc, c, near, look)
    return face or ('late' if look.late else face)


def hold(c, clips, key, d):
    """挡东西的那一段跟着转场多盖半个转场：回 (键, 秒)。素材不够长的画面、旁边没空的不拉，回 ('bare', 0)，只点名。"""
    s, e = R.num(c.get('start')), end(c)
    others = [o for o in clips if o is not c]
    room = min([R.num(o.get('start')) - e for o in others if R.num(o.get('start')) >= e - EPS], default=d) if key == 'alpha_out' else s - max([end(o) for o in others if end(o) <= s + EPS], default=0)
    from . import ops
    still = c.get('solid') or ops.media_kind(str(c.get('media') or '')) == 'image'
    return ('longer' if key == 'alpha_out' else 'earlier', round(d / 2, 6)) if still and room >= d / 2 - EPS else ('bare', 0)


def follow(work, doc, tid, ids, look):
    """转场设在 tid 这条轨 ids 这几段的片尾时，上层画面轨里正好在切点收尾或开头的那一段（带透明的人物层、角标、画中画这类）
    跟着转场淡出、淡进半个转场长（片段比这短就整段淡），不在转场中间一下子没了、冒出来（比如 v2 的人物层在叠化中间硬切）。
    不动的：自己一段就整张盖住下层的（covered 会提醒把它换进这一层），写过画面淡入淡出（写成 0 也算）或不透明度关键帧的，
    锁了或隐藏的轨，上层那条轨在切点自己首尾相接的（它是连着的一层，要转场就设在它自己那条轨上）。
    拿来挡东西的（hiding）不淡：转场时底下那段还要多放半个转场，它一淡，挡着的就露出来。改成多盖半个转场（longer 往后、earlier 往前）；
    拉不了的、底下看不了的不动，记成 bare，回话点名。
    认脸的时间（look，见 Look）用完了，没看成的图片当成挡脸的多盖半个转场，回话点名：认错了是一张配图多停一会儿，用户撤得掉；照旧淡掉，错的是把脸露出去。
    每个切点、每个方向单独看。doc 是已经设好转场的样子，不改它。
    回 [(轨编号, 片段编号, 'alpha_out'、'alpha_in'、'longer'、'earlier' 或 'bare', 秒, 是不是没来得及看)]。"""
    tracks = [t for t in doc.get('tracks') or [] if isinstance(t, dict)]
    tol, out, seen = frame(doc), [], {}
    for tr, a, b, cut, d in seams(doc):
        if tr.get('id') != tid or a.get('id') not in ids:
            continue
        for t in tracks[next(i for i, x in enumerate(tracks) if x is tr) + 1:]:
            if t.get('kind') != 'video' or t.get('hidden') or t.get('locked'):
                continue
            clips = [c for c in t.get('clips') or [] if isinstance(c, dict) and not c.get('hidden')]
            for c in clips:
                s, e = R.num(c.get('start')), end(c)
                keys = c.get('keys') if isinstance(c.get('keys'), dict) else {}
                if e - s <= tol or keys.get('opacity'):
                    continue
                if abs(e - cut) <= tol and not any(abs(R.num(o.get('start')) - e) <= tol for o in clips if o is not c):
                    key, low, at = 'alpha_out', a, cut - d / 4
                elif abs(s - cut) <= tol and not any(abs(end(o) - s) <= tol for o in clips if o is not c):
                    key, low, at = 'alpha_in', b, cut + d / 4
                else:
                    continue
                if key in c or any(x[1] == c.get('id') and x[2] == key for x in out) or alone_covers(work, doc, c, low, at, seen):
                    continue
                hides = hiding(work, doc, c, [max(s, cut - x) for x in (.1, d)] if key == 'alpha_out' else [min(e - .01, cut + x) for x in (.1, d)], look)
                if hides is not False:
                    out.append((t.get('id'), c.get('id'), *(hold(c, clips, key, d) if hides else ('bare', 0)), hides == 'late'))
                    continue
                out.append((t.get('id'), c.get('id'), key, round(min(d / 2, e - s), 6), False))
    return out


def arg(text):
    """命令里的一个参数：有空格、引号这类字时加引号（照抄进 PowerShell 和 sh 都是一个参数）。"""
    text = str(text)
    return text if re.fullmatch(r'[^\s"\'`$;&|<>()]+', text) else shlex.quote(text) if "'" not in text else '"' + text.replace('"', '\\"') + '"'


def frame(doc):
    fps = R.num(((doc.get('canvas') or {}) if isinstance(doc.get('canvas'), dict) else {}).get('fps'), 30) or 30
    return max(EPS, 0.5 / fps)


def norm(c, key):
    v = c.get(key)
    return DEFAULT.get(key) if v is None or v == DEFAULT.get(key) else v


def keyset(c, props):
    keys = c.get('keys') if isinstance(c.get('keys'), dict) else {}
    return {p: json.dumps(keys.get(p)) for p in props if keys.get(p)}


def sounds(doc, c):
    """这一段在成片里出不出声：素材有声、不是图片定格、音量（或音量关键帧）不是全 0、轨没关声音。"""
    from . import ops
    tr = next((t for t in doc.get('tracks') or [] if isinstance(t, dict) and any(x is c for x in t.get('clips') or [])), None)
    return bool(tr) and ops.audible(doc, tr, c)


def fix(doc, name, low, cover):
    """cover = (轨, 上层片段, 它一段就盖满?)。上层那段自己盖满下层 low，换进这一层不会丢东西时回 (照抄命令, '')；不然回 ('', 为什么不给)。"""
    _, k, alone = cover
    half = frame(doc)
    why = ''
    if not alone:
        why = f'盖住它的不止 {k.get("id")} 一段'
    elif not k.get('media') or k.get('solid') or not low.get('media') or low.get('solid'):
        why = '纯色片段没有素材可换'
    elif any(norm(c, p) for c in (k, low) for p in ('reverse', 'freeze')) or k.get('speed_curve') or low.get('speed_curve') \
            or abs(R.num(k.get('speed'), 1) - R.num(low.get('speed'), 1)) > 1e-6:
        why = '两段的倒放、定格或变速不一样'
    elif abs(R.num(k.get('start')) - R.num(low.get('start'))) > half or abs(end(k) - end(low)) > half:
        why = f'{k.get("id")} 和 {low.get("id")} 起止不一样，换过去会删掉 {k.get("id")} 多出来的部分'
    if why:
        return '', why
    if sounds(doc, low):
        return '', f'{low.get("id")} 在成片里有声音（口播或原声），换段会把这段声音一起换掉'
    other = sorted(p for p in (set(k) | set(low)) - FREE - set(PLACE) - set(SOUND) if norm(k, p) != norm(low, p))
    if keyset(k, ('opacity',)) != keyset(low, ('opacity',)):
        other.append('不透明度关键帧')
    if other:
        return '', f'{k.get("id")} 和 {low.get("id")} 的 {"、".join(other[:4])} 不一样，换过去会按 {low.get("id")} 的来'
    sound_cmd = ''
    want = sounds(doc, k)
    low_tr = next((t for t in doc.get('tracks') or [] if isinstance(t, dict) and any(x is low for x in t.get('clips') or [])), None)
    from . import ops
    after = bool(low_tr) and ops.audible(doc, low_tr, dict(low, media=k['media']))   # 换过去以后：k 的素材、low 的音量和轨
    if want and low_tr and low_tr.get('muted'):
        return '', f'{low_tr.get("id")} 这条轨关了声音，{k.get("id")} 换过去声音就没了'
    if not want and after:
        sound_cmd = f'cut set {arg(name)} {low.get("id")} volume=0'   # 上层原来不出声：换过去别让它的原声响起来
    if want and any(norm(k, p) != norm(low, p) for p in SOUND[1:]):
        return '', f'{k.get("id")} 的声音淡入淡出换过去会按 {low.get("id")} 的来'
    if want and (norm(k, 'volume') != norm(low, 'volume') or keyset(k, ('volume',)) != keyset(low, ('volume',))):
        if keyset(k, ('volume',)):
            return '', f'{k.get("id")} 的音量关键帧换过去会按 {low.get("id")} 的来'
        sound_cmd = f'cut set {arg(name)} {low.get("id")} volume={R.num(k.get("volume"), 1):g}'   # 声音照上层的音量
    inn = max(0.0, R.num(k.get('in')) + (R.num(low.get('start')) - R.num(k.get('start'))) * (R.num(k.get('speed'), 1) or 1))
    steps = []
    if low.get('media') != k['media'] or abs(R.num(low.get('in')) - inn) > half:
        steps.append(f'cut swap {arg(name)} {low.get("id")} {arg(k["media"])} --in {("%.3f" % inn).rstrip("0").rstrip(".")}')
    if any(norm(k, p) != norm(low, p) for p in PLACE) or keyset(k, PLACE) != keyset(low, PLACE):
        steps.append(f'cut paste {arg(name)} {k.get("id")} {low.get("id")} --groups transform')   # 上层的位置、大小照搬过去
    if sound_cmd:
        steps.append(sound_cmd)
    steps.append(f'cut rm {arg(name)} {k.get("id")}')
    return '\n'.join(steps), ''   # 一行一条、后面不跟标点：成员整行照抄不会把句号抄进片段编号


def says(doc, name, hit):
    tr, a, b, cut, d = hit['track'], hit['a'], hit['b'], hit['cut'], hit['dur']
    kind = (a.get('transition') or {}).get('kind')
    head = (f'提醒：{tr["id"]} 第 {R.sec_(cut)} 秒 {a.get("id")} 接 {b.get("id")} 的{_name(kind)} {R.sec_(d)} 秒'
            f'（{R.sec_(cut - d / 2)} 到 {R.sec_(cut + d / 2)} 秒）')
    sides = hit['sides']
    covers = list(dict.fromkeys((k[0]['id'], k[1]['id']) for k in sides.values()))
    who = '、'.join(f'上层 {t} 的 {c}' for t, c in covers)
    part = '整个' if len(sides) == 2 else '前半段' if 'a' in sides else '后半段'
    said = (f'{head}{part}被{who} 盖住，成片里看不到这个转场' + ('' if len(sides) == 2 else f'，只看到{who} 在第 {R.sec_(cut)} 秒前后硬切') + '。')
    why = ''
    if len(sides) == 1:   # 一段上层跨过切点把两半都盖住时，换哪一半都会删掉它盖着另一半的部分，不给换段命令
        side, low = ('a', a) if 'a' in sides else ('b', b)
        cmd, why = fix(doc, name, low, sides[side])
        if cmd:
            k = sides[side][1]
            return said + (f'{k.get("id")} 整张不透明、和 {low.get("id")} 一样长，它就是这一段要看到的画面：把它换进 {tr["id"]} 替掉 {low.get("id")}，'
                           f'转场就落在它身上（位置、大小、音量不一样的照搬，最后删掉上层那段）。照抄下面几行，一行一条：\n{cmd}')
    return said + (f'这里不给换段命令：{why}。' if why else '') + \
        '要看到转场，把上层那段挪开、缩短到转场以外，或者把转场做在上层那条轨上（上层要和下一段在同一条轨上首尾相接）。'


def _name(kind):
    from . import presets
    return presets.TRANSITIONS.get(kind) or str(kind)


def lines(work, doc, name, only=None):
    """每处被盖住的转场一句；only 是改过的片段编号，给了就只说和它们有关的（转场两边或盖住它的那段）。"""
    out = []
    for hit in covered(work, doc, only):
        ids = {hit['a'].get('id'), hit['b'].get('id')} | {k[1].get('id') for k in hit['sides'].values()}
        if only is None or ids & only:
            out.append(says(doc, name, hit))
    return out


WATCH = {'transition', 'start', 'duration', 'track', 'opacity', 'keys', 'x', 'y', 'scale', 'rotation', 'mask', 'crop', 'media', 'solid',
         'hidden', 'blend', 'alpha_in', 'alpha_out', 'flip_h', 'flip_v'}


def reply(work, doc, hits, name):
    """改完以后的回话：这一步动过的片段（新加的、改了摆法、时间、转场、不透明度、隐藏的）牵涉到的被盖住的转场。"""
    only = {c.get('id') for _, c, new, keys in hits if new or keys & WATCH}
    return '\n'.join(lines(work, doc, name, only)) if only else ''
