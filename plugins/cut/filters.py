"""cut filter：套小薇自己的滤镜库和调强度。滤镜烘成项目里 调色/滤镜/名字.cube，写进片段的 lut，强度是 lut_mix，
剪辑页和导出都照这一张表算，cut set、cut key 照常能改。pick 量画面挑三种并说为什么，auto 量完直接套上第一种。"""
import difflib
import uuid
import os
from pathlib import Path
import re

from . import colorkit, filter_lib as lib, grade
from .main import Bad
from .new_files import link_new

USAGE = ('cut filter list [分类]（看全部滤镜：' + '、'.join(lib.CATS) + '）；'
         'cut filter 集名 滤镜名 片段或画面轨 … [--mix 0 到 1] [--why 为什么]（套上，--mix 是强度，不写是 1）；'
         'cut filter 集名 pick 片段 [--cat 分类]（量画面挑三种，只说不改）；'
         'cut filter 集名 auto 片段或画面轨 … [--cat 分类] [--mix 0.8]（量完直接套挑中的）；'
         'cut filter 集名 none 片段 …（去掉滤镜）')
EXAMPLE = 'cut filter 第1集 auto c_ab12 --why "让画面好看点"'
HOW = (f'滤镜库（小薇自己做的 {len(lib.F)} 种，分 {"、".join(lib.CATS)} {len(lib.CATS)} 类）：cut filter list 看名字和适用说明。'
       '套的时候写滤镜名（中文名或编号都行），后面可以跟好几段或整条画面轨（v1）。强度 --mix 0 到 1，套完想改强度用 cut set 集名 片段 lut_mix=0.6，'
       '要强度随时间变用 cut key 集名 片段 --prop lut_mix --at 秒 --value 数。不知道选哪种就 cut filter 集名 pick 片段：软件量这一段画面（有没有人脸、亮暗、颜色浓淡、'
       '绿蓝暖色占几成）挑三种并说理由和套上以后的数；auto 直接套第一种（默认强度 0.8）。用户说了风格（复古、胶片、黑白……）就加 --cat 分类。'
       '滤镜存在项目的 调色/滤镜/ 里，是普通 .cube，lut= 也能直接写它。回话给套之前和套之后量出来的亮度、饱和度、偏色。')
AUTO_MIX = 0.8
FOLDER = '调色/滤镜'
SAY_MAX = 4   # 回话里最多逐段量几段，再多只说套上了


def lib_list(cat=''):
    if cat and cat not in lib.CATS:
        raise Bad(f'没有「{cat}」这一类，分类有：{"、".join(lib.CATS)}。')
    lines = []
    for c in (cat,) if cat else lib.CATS:
        lines.append(f'【{c}】{lib.CAT_HOW[c]}')
        lines += [f'- {f["name"]}（{fid}）：{f["desc"]}' for fid, f in lib.F.items() if f['cat'] == c]
    head = f'小薇滤镜库，共 {len(lib.F)} 种' + (f'，这里是「{cat}」类的 {sum(f["cat"] == cat for f in lib.F.values())} 种' if cat else '') + '。'
    return head + '\n' + '\n'.join(lines) + '\n套：cut filter 集名 名字 片段 [--mix 0.6]；不知道选哪个：cut filter 集名 pick 片段。'


def args_of(argv):
    opts = dict(mix=None, why='', force=False, cat='')
    rest, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a == '--force':
            opts['force'] = True
        elif a.split('=', 1)[0] in ('--mix', '--why', '--cat'):
            key, eq, val = a.partition('=')
            if not eq:
                if i + 1 >= len(argv):
                    raise Bad(f'{a} 后面要写值。写法：{USAGE}')
                val = argv[i + 1]
                i += 1
            opts[key[2:]] = val
        elif a.startswith('--'):
            raise Bad(f'cut filter 没有 {a} 这个选项。写法：{USAGE}')
        else:
            rest.append(a)
        i += 1
    if opts['mix'] is not None:
        try:
            opts['mix'] = float(str(opts['mix']).rstrip('%')) / (100 if str(opts['mix']).endswith('%') else 1)
        except ValueError:
            raise Bad(f'--mix 写 0 到 1 的数（0.6 是六成），也可以写 60%；你写的是 {opts["mix"]!r}。') from None
        if not 0 < opts['mix'] <= 1:
            raise Bad(f'--mix 是滤镜强度，写大于 0、不超过 1 的数（0.6 是六成）；你写的是 {opts["mix"]}。要去掉滤镜用 cut filter 集名 none 片段。')
    if opts['cat'] and opts['cat'] not in lib.CATS:
        close = difflib.get_close_matches(opts['cat'], lib.CATS, 1, 0.3)
        raise Bad(f'--cat 写这几类之一：{"、".join(lib.CATS)}' + (f'（你要的可能是 {close[0]}）' if close else '') + '。')
    return rest, opts


def targets(doc, ids):
    """片段编号原样；写画面轨的编号或名字就换成这条轨上有素材的片段（调节片段也算）。"""
    from . import ops
    out = []
    for tok in ids:
        track = next((t for t in doc['tracks'] if tok in (t.get('id'), t.get('name'))), None)
        if track is not None and not tok.startswith('c_'):
            if track.get('kind') != 'video':
                raise Bad(f'{tok} 不是画面轨，滤镜只套画面。')
            got = [(track, c) for c in track.get('clips') or [] if c.get('media') or c.get('adjust')]
            if not got:
                raise Bad(f'{tok} 上没有画面片段。')
            out += got
            continue
        t, c = ops.clip_of(doc, tok)
        if t.get('kind') != 'video' or not (c.get('media') or c.get('adjust')):
            raise Bad(f'{tok} 不是画面片段（{ops.lane(t)}），滤镜只套画面和调节片段。')
        out.append((t, c))
    seen, uniq = set(), []
    for t, c in out:
        if c['id'] not in seen:
            seen.add(c['id'])
            uniq.append((t, c))
    return uniq


def ensure_cube(work, fid, *, text=None):
    """把这个滤镜烘成 调色/滤镜/名字.cube（已经有一模一样的就不写），回相对路径。同名但内容不同的（用户改过、旧配方）不盖，另存 _2。"""
    from . import word_files
    if text is None:
        text = lib.cube_text(fid)
    name = re.sub(r'[\\/:*?"<>|\s]+', '', lib.F[fid]['name']) or fid
    folder = Path(work) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    word_files.checked(work, FOLDER, directory=True)
    for n in range(1, 50):
        rel = f'{FOLDER}/{name}{"" if n == 1 else f"_{n}"}.cube'
        path = Path(work) / rel
        if path.exists():
            word_files.checked(work, rel)
            try:
                if path.read_text(encoding='utf-8') == text:
                    return rel
            except (OSError, UnicodeDecodeError):
                pass
            continue
        tmp = folder / f'.{uuid.uuid4().hex}.tmp'
        try:
            tmp.write_text(text, encoding='utf-8', newline='\n')
            try:
                (os.rename if os.name == 'nt' else link_new)(tmp, path)
            except FileExistsError:
                continue
        finally:
            tmp.unlink(missing_ok=True)
        word_files.checked(work, rel)
        return rel
    raise Bad(f'{FOLDER} 里同名的 {name}.cube 太多了，清一清再试。')


def numbers(a, z):
    return (f'亮度 {a["亮度"]}→{z["亮度"]}，饱和度 {a["饱和度"]}→{z["饱和度"]}，偏色 {grade._cast(a["冷暖"], a["绿品"])} → {grade._cast(z["冷暖"], z["绿品"])}'
            + (f'，高光溢出 {a["溢出"]}%→{z["溢出"]}%' if z['溢出'] - a['溢出'] > 1 else '') + (f'，死黑 {a["死黑"]}%→{z["死黑"]}%' if z['死黑'] - a['死黑'] > 1 else ''))


def before_after(work, doc, old, new):
    """同一帧：改之前的样子 → 改之后的样子，回一句；量不了回空串。"""
    try:
        got = colorkit.frames(work, doc, old)
    except Bad:
        got = []
    if not got:
        return ''
    t, img = got[0]
    h, w = img.shape[:2]
    px = img.reshape(-1, 3)
    a = grade.stats(colorkit.graded(work, old, px, t, w=w, h=h))
    z = grade.stats(colorkit.graded(work, new, px, t, w=w, h=h))
    return f'{old["id"]} 第 {t:.1f} 秒（套之前→套之后）：' + numbers(a, z)


# ---------- 挑 ----------

def score(fid, sc, cat=''):
    f = lib.F[fid]
    tags, c = set(f['tags']), f['cat']
    s, why = 0.0, []
    face = sc['faces'] and sc['face'] >= 0.012
    if cat:
        s += 6 if c == cat else -20
    if face:
        if c == '人像' or 'face' in tags:
            s += 3 + (1 if c == '人像' else 0)
            why.append('画面里有人脸')
        if c in ('风景', '美食'):
            s -= 2.5
    if sc['light'] < 0.25:
        if 'dark' in tags:
            s += 1.5
            why.append('画面偏暗')
        if c == '夜景' and (sc['sat'] > 0.25 or sc['warm'] > 0.08):
            s += 2
        if 'bright' in tags:
            s -= 1.5
    elif sc['light'] > 0.55 and 'bright' in tags:
        s += 1
        why.append('画面偏亮')
    elif c == '夜景':
        s -= 3
    if sc['green'] >= 0.18 and not face:
        s += (1.5 if 'green' in tags else 0) + (1.5 if c == '风景' else 0)
        if 'green' in tags or c == '风景':
            why.append(f'绿色占 {sc["green"] * 100:.0f}%')
    if sc['blue'] >= 0.15 and not face:
        s += (1.5 if 'blue' in tags else 0) + (1 if c == '风景' else 0)
        if 'blue' in tags:
            why.append(f'蓝色占 {sc["blue"] * 100:.0f}%')
    if sc['warm'] >= 0.25 and not face:
        s += (1 if 'warm' in tags else 0) + (2.5 if c == '美食' else 0)
        if c == '美食' or 'warm' in tags:
            why.append(f'红橙暖色占 {sc["warm"] * 100:.0f}%')
    elif c == '美食' and not cat:
        s -= 1.5
    if sc['sat'] < 0.18 and 'dull' in tags:
        s += 1.5
        why.append('颜色偏淡')
    if sc['sat'] > 0.42 and 'vivid' in tags:
        s += 1
    if 'any' in tags:
        s += 0.5
    if c == '黑白' and not cat:
        s -= 1.5   # 去色是很重的决定，用户没说就不往前排
    return s, why


def pick(work, doc, clip, cat='', mix=AUTO_MIX, n=3):
    """量这一段的中间和两头各一帧，回 (排好的 [(分, 编号, 理由, 套上后的数)], 画面说明)。"""
    colorkit.need_numpy()
    got = colorkit.frames(work, doc, clip, colorkit.spread_times(clip, 3), width=384)
    if not got:
        raise Bad(f'{clip["id"]} 读不出画面（不是视频或图片，或者素材打不开），挑不了。可以直接写滤镜名套上。')
    t, img = got[len(got) // 2]
    boxes = colorkit.faces(img) or []
    sc = colorkit.scene(img, boxes)
    px = (img[::2, ::2] if img.shape[1] > 200 else img).reshape(-1, 3)
    base = colorkit.graded(work, {**clip, 'lut': None, 'lut_mix': None}, px, t)   # 片段自己的其它调色照算，原来的滤镜不算
    a = grade.stats(base)
    rows = []
    for fid in lib.F:
        s, why = score(fid, sc, cat)
        z = grade.stats(lib.blend(fid, base, mix))
        if z['溢出'] - a['溢出'] > 2:
            s -= 2
            why = why + [f'会让 {z["溢出"]}% 的亮部溢出']
        if z['死黑'] - a['死黑'] > 2:
            s -= 2
            why = why + [f'会让 {z["死黑"]}% 的暗部死黑']
        if sc['faces'] and z['饱和度'] > 60:
            s -= 1.5
        rows.append((s, fid, why, (a, z)))
    rows.sort(key=lambda r: -r[0])
    out, per = [], {}
    for r in rows:
        c = lib.F[r[1]]['cat']
        if per.get(c, 0) >= 2:
            continue
        per[c] = per.get(c, 0) + 1
        out.append(r)
        if len(out) >= n:
            break
    return out, f'量了第 {t:.1f} 秒：' + colorkit.words(sc)


def pick_text(clip_id, rows, said, cat):
    lines = [f'{clip_id} {said}。' + (f'只在「{cat}」类里挑。' if cat else '') + '挑了这几种（按合适程度排，数是按强度 0.8 套上以后量的）：']
    for i, (s, fid, why, (a, z)) in enumerate(rows, 1):
        f = lib.F[fid]
        lines.append(f'{i}. {f["name"]}（{f["cat"]}，{fid}）：' + ('；'.join(dict.fromkeys(why)) + '。' if why else '') + f['desc'] + '。套上后 ' + numbers(a, z) + '。')
    return '\n'.join(lines)


# ---------- 命令 ----------

def command(work, me, argv):
    from . import ops
    if argv[:1] in (['list'], ['ls'], ['库']):
        return lib_list(argv[1] if len(argv) > 1 else '')
    rest, opts = args_of(argv)
    if not rest:
        raise Bad(f'写法：{USAGE}')
    if len(rest) < 2:
        raise Bad(f'后面要写滤镜名和片段编号。例：{EXAMPLE}。看有哪些滤镜：cut filter list。')
    episode, what, ids = rest[0], rest[1], rest[2:]
    if what in ('pick', 'auto', 'none', 'off'):
        action, fid = what, None
    else:
        fid = lib.find(what)
        action = 'apply'
        if fid is None:
            if what.startswith('c_') or re.fullmatch(r'[vt]\d+', what):
                raise Bad(f'{what} 是片段或轨。顺序是：cut filter 集名 滤镜名 片段。不知道选哪个滤镜就写 pick（只看）或 auto（直接套）。')
            close = difflib.get_close_matches(what, list(lib.NAME) + list(lib.F), 3, 0.4)
            raise Bad(f'没有叫「{what}」的滤镜。' + (f'你要的可能是 {"、".join(close)}。' if close else '') + '用 cut filter list 看全部名字，或者 cut filter 集名 pick 片段 让软件挑。')
    if not ids:
        raise Bad(f'后面要写片段编号（c_ 开头，cut show {episode} 查）或画面轨（v1）。例：{EXAMPLE}')
    if action != 'apply' and opts['cat'] and action not in ('pick', 'auto'):
        raise Bad('--cat 只给 pick、auto 用。')
    name, rel, path = ops.episode(work, episode)
    if action == 'pick':
        doc = ops.load_doc(path, rel)
        texts = []
        for t, c in targets(doc, ids)[:SAY_MAX]:
            if not c.get('media'):
                texts.append(f'{c["id"]} 是调节片段，没有自己的画面，挑不了；量它下面那一段：cut filter {name} pick 下面那段的编号。')
                continue
            rows, said = pick(work, doc, c, opts['cat'])
            texts.append(pick_text(c['id'], rows, said, opts['cat']))
        return '\n'.join(texts) + f'\n只看没改。套第一种：cut filter {name} auto {" ".join(ids)}' + (f' --cat {opts["cat"]}' if opts['cat'] else '') + '；或写名字套。'

    def plan(doc):
        from . import word_files
        tables = {}
        picked = targets(doc, ids)
        changes = []
        for t, c in picked:
            if action in ('none', 'off'):
                if not c.get('lut'):
                    continue
                fresh = {k: v for k, v in c.items() if k not in ('lut', 'lut_mix')}
                keys = dict(c.get('keys') or {})
                if keys.pop('lut_mix', None) is not None:
                    fresh['keys'] = keys
                    if not keys:
                        fresh.pop('keys')
                changes.append((t, c, fresh, c.get('lut'), None))
                continue
            chosen, why = fid, None
            if action == 'auto':
                if not c.get('media'):
                    raise Bad(f'{c["id"]} 是调节片段，没有自己的画面，auto 挑不了。写滤镜名套：cut filter {name} 滤镜名 {c["id"]}。')
                rows, said = pick(work, doc, c, opts['cat'], opts['mix'] or AUTO_MIX, 1)
                chosen, why = rows[0][1], ('；'.join(dict.fromkeys(rows[0][2])) or lib.F[rows[0][1]]['desc'])
            key = (chosen, lib.VERSION)
            if key not in tables:
                text = lib.cube_text(chosen)
                tables[key] = ensure_cube(work, chosen, text=text), text
            rel, _ = tables[key]
            mix = opts['mix'] if opts['mix'] is not None else (AUTO_MIX if action == 'auto' else 1.0)
            fresh = dict(c, lut=rel, lut_mix=round(mix, 4))
            if mix >= 1:
                fresh.pop('lut_mix')
            changes.append((t, c, fresh, chosen, why))
        if not changes:
            raise Bad('这几段都没有套滤镜，不用去。' if action in ('none', 'off') else '没有能套的画面片段。')
        said = []
        for i, (t, old, fresh, chosen, why) in enumerate(changes):
            head = (f'{old["id"]} 去掉了滤镜（原来是 {chosen}）' if action in ('none', 'off') else
                    f'{old["id"]} 套上「{lib.F[chosen]["name"]}」（{lib.F[chosen]["cat"]}），强度 {fresh.get("lut_mix", 1):g}'
                    + (f'，挑它是因为{why}' if why else '') + (f'；原来的 {old["lut"]} 换掉了' if old.get('lut') and old.get('lut') != fresh['lut'] else ''))
            if (old.get('keys') or {}).get('lut_mix') and action not in ('none', 'off'):
                head += '；这一段的强度打过关键帧，照关键帧走，--mix 只改了没打关键帧时的值'
            if i < SAY_MAX:
                num = before_after(work, doc, old, fresh)
                said.append(head + ('。' + num if num else ''))
            else:
                said.append(head)
        rest_n = len(changes) - SAY_MAX
        tracks = list(dict.fromkeys(t['id'] for t, *_ in changes))

        def apply(d):
            for rel, text in tables.values():
                path, _ = word_files.checked(work, rel)
                if path.read_text(encoding='utf-8') != text:
                    raise Bad('套滤镜时颜色表变了，请重新套用。')
            for t, old, fresh, *_ in changes:
                tt, cc = ops.clip_of(d, old['id'])
                tt['clips'][tt['clips'].index(cc)] = fresh
        what = ('去掉滤镜' if action in ('none', 'off') else '套滤镜') + f'（{len(changes)} 段）'
        tail = ('' if action in ('none', 'off') else
                f'\n改强度：cut set {name} 片段 lut_mix=0.6；强度随时间变：cut key {name} 片段 --prop lut_mix --at 秒 --value 数；去掉：cut filter {name} none 片段。')
        first = changes[0][1]
        return dict(what=what, track=tracks[0], clip=first['id'], at=first['start'], dur=first['duration'], tracks=tracks, apply=apply,
                    say=lambda d: '\n'.join(said) + (f'\n另外 {rest_n} 段同样套好了，没逐段量。' if rest_n > 0 else '') + tail + '\n' + ops.rev(d))
    return ops.step(work, me, name, 'filter', plan, opts['why'], opts['force'], near=dict(clip=ids[0]))
