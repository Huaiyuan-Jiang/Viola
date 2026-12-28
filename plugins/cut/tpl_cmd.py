"""成片模板、片头片尾、一键成片的命令。

cut template list|search|show …          看模板（成片模板、片头、片尾、收藏的、我存的）
cut template apply 新集名 模板 素材 …      套模板：素材按坑位放好，一步建成一集（一版、一次撤销）
cut template text 集名 角色=新字 …        换模板里的字
cut template swap 集名 坑号 素材          按坑位换素材，长度、转场、动法、滤镜都不变
cut template add 集名 片头或片尾 [--text 角色=字]   给已有的一集加片头片尾
cut template save 集名 --name 名字          把自己剪好的一集存成模板
cut quick 新集名 素材 …                    一键成片：量素材挑模板再套
数据在 tpl_lib.py，配乐在 tpl_music.py，量素材在 tpl_pick.py，贴纸在 sticker_cmd.py。哪集是哪套模板套出来的、每个角色是哪几个片段，
记在项目的 .creator/cut/模板/集名.json（时间线文件不认的字段会被剪辑页丢掉，所以不写进时间线；坑号写在片段的镜名 shot 里：坑1、坑2……）。
"""
import hashlib
import json
import math
import os
import re
import uuid
from copy import deepcopy
from itertools import accumulate
from pathlib import Path

from . import beat_table, filters, fx, looks, looks_find, ops, presets, sticker_cmd, sticker_draw, tpl_lib, tpl_music, tpl_pick, user_store
from .new_files import link_new
from .ops import Bad, r6

SIDE = '.creator/cut/模板'
BG_FOLDER = '素材/片头片尾'
MEDIA_KINDS = ('video', 'image')


# ---------- 找模板 ----------

def all_specs(work):
    specs = dict(tpl_lib.ALL)
    try:
        for n, s in user_store.mine_list(work).items():
            specs.setdefault(n, dict(s, kind='mine'))
    except OSError:
        pass
    return specs


def score_spec(spec, words):
    hay = f'{spec["name"]} {spec["label"]} {spec["cat"]} {spec.get("tags", "")} {spec.get("desc", "")}'.lower()
    total = 0.0
    for w in words:
        best = 0.0
        for a in looks_find.expand(w):
            exact = 1.0 if a == w.lower() else 0.6
            if a in spec['label'].lower() or a == spec['name'].lower():
                best = max(best, 3 * exact)
            elif a in spec['cat'].lower():
                best = max(best, 2.5 * exact)
            elif a in hay:
                best = max(best, 1 * exact)
        if not best:
            return 0.0
        total += best
    return total


def find_spec(work, given, kinds=None):
    specs = all_specs(work)
    if given in specs and (not kinds or specs[given]['kind'] in kinds):
        return specs[given], ''
    by_label = [s for s in specs.values() if s['label'] == given and (not kinds or s['kind'] in kinds)]
    if len(by_label) == 1:
        return by_label[0], ''
    scored = sorted(((score_spec(s, [given]), s['name']) for s in specs.values() if not kinds or s['kind'] in kinds), reverse=True)
    scored = [x for x in scored if x[0] > 0]
    if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
        s = specs[scored[0][1]]
        return s, f'没有叫「{given}」的模板，按意思用了最贴的 {s["name"]}（{s["label"]}）。'
    what = '片头片尾' if kinds == ('intro', 'outro') else '模板'
    near = '、'.join(f'{n}' for _, n in scored[:6])
    raise Bad(f'没有叫「{given}」的{what}。' + (f'意思相近的有：{near}，写其中一个名字。' if near else '') + f'用 cut template list 或 cut template search 词 找。')


# ---------- 读参数 ----------

def opts(argv, flags=(), keys=()):
    o, rest, i = {}, [], 0
    texts = []
    while i < len(argv):
        a = argv[i]
        key, eq, val = a.partition('=')
        if a in flags:
            o[a[2:]] = True
        elif key in keys:
            if not eq:
                if i + 1 >= len(argv) or argv[i + 1].startswith('--'):
                    raise Bad(f'{key} 后面要写值。')
                val = argv[i + 1]
                i += 1
            if key == '--text':
                texts.append(val)
            else:
                o[key[2:]] = val
        elif a.startswith('--'):
            raise Bad(f'这条命令没有 {a} 这个选项。能写的：{"、".join(list(keys) + list(flags))}。')
        else:
            rest.append(a)
        i += 1
    o['text'] = texts
    return rest, o


def text_pairs(items):
    out = {}
    for it in items:
        role, eq, val = it.partition('=')
        if not eq or not role.strip():
            raise Bad(f'换字写成 角色=新字，比如 标题=周末去海边。你写的是 {it!r}。')
        out[role.strip()] = val.replace('\\n', '\n')
    return out


def number(v, what, lo, hi):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise Bad(f'{what} 要写数，你写的是 {v!r}。')
    if not lo <= x <= hi:
        raise Bad(f'{what} 要在 {lo:g} 到 {hi:g} 之间，你写的是 {x:g}。')
    return x


def size_of(v):
    m = re.fullmatch(r'\s*(\d{2,5})\s*[x×*]\s*(\d{2,5})\s*', str(v))
    if not m:
        raise Bad(f'--size 写 宽x高，比如 1080x1920（竖屏）、1920x1080（横屏）、1080x1080（方）。你写的是 {v!r}。')
    return int(m[1]), int(m[2])


# ---------- 素材 ----------

def materials(work, given, folder):
    rels = []
    if folder:
        base = ops.inside(work, folder.replace('\\', '/').strip('/'))
        if not base.is_dir():
            raise Bad(f'项目里没有文件夹 {folder}。写项目里的相对路径，比如 --from 素材/旅行。')
        for p in sorted(base.iterdir(), key=lambda p: p.name):
            if p.is_file() and ops.media_kind(p.name) in MEDIA_KINDS and not p.name.startswith('.'):
                rels.append(p.relative_to(Path(os.path.realpath(work))).as_posix())
        if not rels:
            raise Bad(f'{folder} 里没有视频或图片。')
    for g in given:
        rels.append(g)
    if not rels:
        raise Bad('写要放进去的素材（视频或图片），一个一个写，或者 --from 素材文件夹。')
    if len(rels) > 60:
        raise Bad(f'一次最多 60 份素材，你给了 {len(rels)} 份。先挑一挑。')
    out = []
    for g in rels:
        rel, path = ops.media_path(work, g)
        ops.placeable(rel)
        kind = ops.media_kind(rel)
        if kind not in MEDIA_KINDS:
            raise Bad(f'{rel} 不是视频或图片，不能放进坑位。配乐用 --music {rel}。')
        info = ops.probe(path)
        if not info or not info.get('width'):
            raise Bad(f'读不出 {rel} 的画面（文件坏了，或者这台电脑缺 ffprobe）。')
        out.append((rel, path, info))
    return out


def measure_all(mats, budget=80.0):
    import time
    t0 = time.monotonic()
    ms = []
    for rel, path, info in mats:
        if time.monotonic() - t0 > budget:
            m = dict(kind=info.get('kind'), portrait=(info.get('height') or 0) > (info.get('width') or 1) * 1.1, duration=float(info.get('duration') or 0),
                     lum=0.5, sat=0.3, warm=0.0, green=0.0, blue=0.0, faces=0, motion=0.0, measured=False)
        else:
            m = tpl_pick.measure(path, info)
        ms.append(m)
    return ms


# ---------- 配乐和坑长 ----------

OWN_BEATS = ('要踩拍就请用户自己定拍子：在剪辑页放着这首歌，跟着拍子连按 8 下以上 M 打标记，再 look beats {song} --marks 集名；'
             '他说得出第一拍在第几秒、每分钟多少拍，就 look beats {song} --first 秒 --bpm 速度。做完照抄它回话里写的那张拍点表，加上 --grid 那张表 再套一次')


def read_grid(work, given, song):
    """look beats 存的拍点表：每一拍在歌里第几秒。记着没把握的不收，照它剪和瞎剪一样。"""
    rel, path = ops.media_path(work, given)
    if not path.is_file():
        raise Bad(f'项目里没有拍点表 {rel}。先 look beats {song} --tsv {rel}。')
    told = beat_table.wrong(path, rel, song)
    if told:
        raise Bad(told)
    rows = [line.split('\t') for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    head = [x.strip() for x in rows[0]] if rows else []
    if '秒' not in head:
        raise Bad(f'{rel} 不是拍点表（第一行要有「秒」这一列）。用 look beats {song} --tsv {rel} 存一份。')
    if '把握' in head and any(len(r) > head.index('把握') and r[head.index('把握')].strip() == '没把握' for r in rows[1:]):
        raise Bad(f'{rel} 里记着这首歌的拍子没把握，不能照它剪。' + OWN_BEATS.format(song=song) + '。')
    try:
        beats = sorted(float(r[head.index('秒')]) for r in rows[1:])
    except (ValueError, IndexError):
        raise Bad(f'{rel} 里有一行的秒数读不出来。用 look beats {song} --tsv {rel} 重新存一份。') from None
    if len(beats) < 8 or not all(math.isfinite(b) for b in beats) or beats[-1] <= beats[0]:
        raise Bad(f'{rel} 里的拍点不到 8 个，不够剪一集。')
    return beats


def music_plan(work, spec, o, slots, beats_per):
    """回 dict(kind: synth|user|none, rel, beats（从 0 起的拍点）, bl, offset, note)。"""
    want = (o.get('music') or '').strip()
    style = spec.get('music') or '轻快'
    if spec.get('kind') == 'mine':
        if want and spec.get('lock') and spec.get('music') and not o.get('force'):
            raise Bad('这套模板存的时候锁了配乐（剪点是照它剪的），换歌、去掉配乐都会对不上。真要换加 --force。')
        if want.lower() in ('none', '无', '不要'):
            return dict(kind='none', note='没有配乐（--music none）')
        if not want:
            if spec.get('music') in tpl_music.STYLES:
                return dict(kind='synth', style=style, note=f'重新合成自带配乐「{style}」')
            return dict(kind='none', note='模板不带原配乐')
    if want and want != style and spec.get('lock') and not o.get('force') and not o.get('music-over'):
        raise Bad(f'{spec["label"]}的剪点是一拍一拍踩着自带「{style}」配乐剪的（模板锁了配乐），换歌会踩不准。'
                  f'真要换就加 --force（换成你的歌时软件会重新找拍点，听得准才踩），或者换一套没锁配乐的模板（cut template list 看，带🔒的是锁了的）。')
    if want.lower() in ('none', '无', '不要'):
        bl = tpl_music.beat_len(tpl_music.STYLES[style]['bpm'])
        return dict(kind='none', bl=bl, beats=None, note='没有配乐（--music none），坑长照模板的拍子算成秒')
    if want and want in tpl_music.STYLES:
        style = want
        want = ''
    if want:
        rel, path = ops.media_path(work, want)
        if ops.media_kind(rel) not in ('audio', 'video'):
            raise Bad(f'--music 写项目里的音频（mp3、wav、m4a…），或者自带配乐的风格：{"、".join(tpl_music.STYLES)}，或者 none。')
        info = ops.probe(path) or {}
        if o.get('grid'):
            grid = read_grid(work, o['grid'], rel)
            bl = (grid[-1] - grid[0]) / (len(grid) - 1)
            return dict(kind='user', rel=rel, info=info, beats=[round(b - grid[0], 4) for b in grid], bl=bl, offset=grid[0], loose=beat_table.facts(ops.media_path(work, o['grid'])[1])[1],
                        note=f'用你的歌 {rel}，剪点落在拍点表 {o["grid"]} 的拍子上（{60 / bl:.0f} 拍/分，从歌的 {grid[0]:g} 秒开始放）')
        tb = tpl_music.track_beats(path)
        if tb and tb['sure'] != '没把握' and len(tb['beats']) > 8:
            off = tb['beats'][0]
            beats = [round(b - off, 4) for b in tb['beats']]
            return dict(kind='user', rel=rel, info=info, beats=beats, bl=60 / tb['bpm'], offset=off,
                        note=f'用你的歌 {rel}：软件听出来的速度是 {tb["bpm"]:g} 拍/分（把握{tb["sure"]}），第一拍在歌的 {off:g} 秒，从那里开始放，剪点踩在听出来的拍上' + ('' if tb['sure'] == '高' else '，放一遍确认'))
        bl = tpl_music.beat_len(tpl_music.STYLES[style]['bpm'])
        why = tb['why'] if tb else '太短、太安静，或者解不开'
        return dict(kind='user', rel=rel, info=info, beats=None, bl=bl, offset=0.0,
                    note=f'用你的歌 {rel}：拍子听不准（{why}），剪点没有踩拍，按 {bl * beats_per:.2f} 秒一段。' + OWN_BEATS.format(song=rel))
    if o.get('grid'):
        raise Bad('--grid 是用户自己那首歌的拍点表，要和 --music 素材/歌.mp3 一起写。')
    if not tpl_music.ok():
        bl = tpl_music.beat_len(tpl_music.STYLES[style]['bpm'])
        return dict(kind='none', bl=bl, beats=None, note='这台电脑的 Python 缺 numpy，自带配乐合成不了，这一集先没有配乐；用 --music 素材/你的歌.mp3 加上')
    bl = tpl_music.beat_len(tpl_music.STYLES[style]['bpm'])
    return dict(kind='synth', style=style, bl=bl, beats=None, offset=0.0,
                note=f'配乐是小薇自己合成的「{style}」（{tpl_music.STYLES[style]["bpm"]} 拍/分，{tpl_music.STYLES[style]["desc"]}），剪点全落在拍上')


def slot_lengths(spec, o, n, mus):
    """每个坑多长（秒）。回 (列表, 一句说明)。"""
    if spec.get('kind') == 'mine':
        base = [float(x) for x in spec.get('slot_secs') or [2.0]]
        secs = [base[i % len(base)] for i in range(n)]
        if o.get('len'):
            k = number(o['len'], '--len', 2, 600) / sum(secs)
            secs = [max(0.3, s * k) for s in secs]
        if o.get('each'):
            e = number(o['each'], '--each', 0.2, 60)
            secs = [e] * n
        return [r6(s) for s in secs], '照你存模板时每段的长度'
    bl = mus['bl']
    k = int(spec.get('beats') or max(1, round(float(spec.get('each') or 2) / bl)))
    first = int(spec.get('first') or 0)
    if o.get('beats'):
        k = int(number(o['beats'], '--beats', 1, 64))
    if o.get('each'):
        k = max(1, round(number(o['each'], '--each', 0.2, 60) / bl))
    if o.get('len'):
        target = number(o['len'], '--len', 2, 600)
        k = max(1, round((target / bl - first) / n))
    counts = [k + (first if i == 0 else 0) for i in range(n)]
    grid = mus.get('beats')
    if grid:
        need = sum(counts) + 1
        g = list(grid)
        while len(g) < need:
            g.append(round(g[-1] + bl, 4))
        idx = [0]
        for c in counts:
            idx.append(idx[-1] + c)
        secs = [r6(g[idx[i + 1]] - g[idx[i]]) for i in range(n)]
    else:
        secs = [r6(c * bl) for c in counts]
    if mus['kind'] == 'user' and not grid:
        return secs, f'每段 {k * bl:.2f} 秒（没有踩拍）' + (f'，开头那段多 {first * bl:.2f} 秒留给标题' if first else '')
    why = f'每段 {k} 拍（{k * bl:.2f} 秒）' + (f'，开头那段多 {first} 拍留给标题' if first else '')
    return secs, why


# ---------- 搭一集 ----------

def canvas_of(o, ms, info0):
    if o.get('size'):
        w, h = size_of(o['size'])
    else:
        tall = sum(1 for m in ms if m['portrait']) > len(ms) / 2
        square = all(abs((i.get('width') or 1) / max(1, i.get('height') or 1) - 1) < 0.1 for i in [info0])
        w, h = (1080, 1920) if tall else (1080, 1080) if square and len(ms) == 1 else (1920, 1080)
    return dict(width=w, height=h, fps=30, background='#000000', fill=dict(kind='blur', amount=0.04))


def gradient_png(work, c1, c2, W, H):
    """渐变底图，画好回项目里的相对路径；没装 Pillow 回 None，片头片尾用纯色底。"""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    rel = f'{BG_FOLDER}/底-{c1.strip("#")}-{c2.strip("#")}-{W}x{H}.png'
    path = Path(work) / rel
    if not path.is_file():
        path.parent.mkdir(parents=True, exist_ok=True)
        a = tuple(int(c1.strip('#')[i:i + 2], 16) for i in (0, 2, 4))
        b = tuple(int(c2.strip('#')[i:i + 2], 16) for i in (0, 2, 4))
        im = Image.new('RGB', (W, H))
        d = ImageDraw.Draw(im)
        for y in range(H):
            t = y / max(1, H - 1)
            d.line([(0, y), (W, y)], fill=tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)))
        tmp = path.with_name(f'.{path.stem}.{uuid.uuid4().hex}.tmp.png')
        im.save(tmp)
        tmp.replace(path)
    return rel


def text_clips(doc, item, start, dur, values, canvas):
    """一个模板字条目 → 一两个文字片段（主字、副字），按 cut style 的文字模板或花字加动画画好。回 [(角色, 片段)]。"""
    main_text = values.get(item['role'], item['text'])
    out = []
    c1 = dict(id=ops.new_id(doc), start=r6(start), duration=r6(dur), text=main_text)
    layers = [('text', c1)]
    roles = [item['role']]
    if item.get('sub'):
        sub_role, sub_text = item['sub']
        sub_id = ops.new_id(doc)
        while sub_id == c1['id']:
            sub_id = ops.new_id(doc)
        c2 = dict(id=sub_id, start=r6(start), duration=r6(dur), text=values.get(sub_role, sub_text))
        layers.append(('text', c2))
        roles.append(sub_role)
    styled = None
    if item.get('tpl'):
        try:
            styled, _ = looks.apply_template(item['tpl'], layers, canvas)
        except ValueError:   # 字太短（--len 很小）放不下模板的入场出场：退回只上字样、不加动画
            styled = None
    if styled is None:
        styled = []
        for _, c in layers:
            names = ([item['art']] if item.get('art') else []) + list(item.get('anim') or [])
            for tried in (names, [x for x in names if not x.startswith('loop')], [x for x in names if not x.startswith(('in-', 'out-', 'loop-'))]):
                try:
                    c2, _ = looks.apply('text', dict(c), tried) if tried else (dict(c), [])
                    break
                except ValueError:
                    continue
            else:
                c2 = dict(c)
            styled.append(c2)
    for role, c in zip(roles, styled):
        if item.get('y') is not None and role == item['role']:
            c['y'] = item['y']
        if item.get('size') and role == item['role']:
            c['size'] = item['size']
        out.append((role, c))
    return out


def sticker_clip(doc, work, item, start, dur, canvas):
    rel = sticker_cmd.ensure_png(work, item['name'])
    size = float(item.get('size') or 0.18)
    x, y = sticker_cmd.position(item.get('pos') or '右上', size, canvas)
    return sticker_cmd.make_clip(doc, ops.new_id(doc), rel, start, dur, x, y, size, item.get('anim') or [])


def when(at, dur, total):
    s = total + at if at < 0 else at
    s = max(0.0, min(s, max(0.0, total - 0.3)))
    return r6(s), r6(max(0.3, min(dur, total - s)))


def build(work, name, spec, mats, ms, o, report):
    """按模板搭整集。回 (doc, 记录)。不写文件。"""
    values = text_pairs(o.get('text') or [])
    if spec.get('kind') == 'mine' and values:
        known = {item['role'] for item in spec['text_clips']}
        renamed = {}
        for key, value in values.items():
            role = spec.get('_aliases', {}).get(hashlib.sha256(key.encode()).hexdigest(), key)
            if role not in known or role in renamed:
                raise Bad('换字位置不存在或重复。能换的字：' + ('、'.join(sorted(known)) or '没有'))
            renamed[role] = value
        values = renamed
    n_mats = len(mats)
    images = sum(1 for m in ms if m['kind'] == 'image')
    lo, hi = int(spec.get('lo') or 1), int(spec.get('hi') or 60)
    if o.get('slots'):
        n = int(number(o['slots'], '--slots', 1, 60))
        if not lo <= n <= hi:
            raise Bad(f'{spec["label"]}的坑位能改到 {lo} 到 {hi} 个，你写的是 {n}。')
    else:
        default = int(spec.get('n') or n_mats)
        n = max(lo, min(hi, n_mats if images == n_mats else max(n_mats, default)))
    beats_per = int(spec.get('beats') or 4)
    mus = music_plan(work, spec, o, n, beats_per)
    secs, why_len = slot_lengths(spec, o, n, mus)
    if not o.get('slots'):   # 素材不够切出这么多不重样的段：坑位收到够用为止（不少于模板的下限）
        room = sum(1 if m['kind'] == 'image' else max(1, int(m['duration'] // max(0.3, secs[-1]))) for m in ms)
        if room < n:
            n = max(lo, room)
            secs, why_len = slot_lengths(spec, o, n, mus)
    total = r6(sum(secs))
    canvas = canvas_of(o, ms, mats[0][2])
    doc = dict(format=ops.FORMAT, version=1, about=ops.ABOUT, name=name, revision=0, updated_at='', updated_by='', canvas=canvas, source=None, media={},
               tracks=[dict(id='v1', kind='video', name='主轨', main=True, muted=False, hidden=False, locked=False, clips=[]),
                       dict(id='t1', kind='text', name='字幕', muted=False, hidden=False, locked=False, clips=[]),
                       dict(id='a1', kind='audio', name='音乐', muted=False, hidden=False, locked=False, clips=[]),
                       dict(id='a2', kind='audio', name='音效', muted=False, hidden=False, locked=False, clips=[])],
               markers=[], changes=[], post_off=[])
    main = doc['tracks'][0]
    for rel, path, info in mats:
        ops.remember(doc, rel, info)
    keep = bool(o.get('keep-sound'))
    lut = None
    if spec.get('filter'):
        fid, mix = spec['filter']
        lut = (filters.ensure_cube(work, fid), mix, filters.lib.F[fid]['name'])
    trans = spec.get('trans') or []
    motion = spec.get('motion') or [None]
    fxs = spec.get('fx') or {}
    tall = canvas['height'] >= 1.5 * canvas['width']
    used = {}
    slots = []
    at = 0.0
    for i in range(n):
        rel, path, info = mats[i % n_mats]
        m = ms[i % n_mats]
        need = secs[i]
        c = dict(id=ops.new_id(doc), start=r6(at), duration=need, media=rel, shot=f'坑{i + 1}', **{'in': 0})
        why = ''
        if m['kind'] == 'image':
            c['freeze'] = True
            why = '图片'
        else:
            inn, can, why = tpl_pick.best_in(m, need, used.get(rel, []))
            c['in'] = inn
            if can + 1e-3 < need:
                c['speed'] = max(0.1, round(can / need * 0.995, 4))
                why += f'，只有 {can:.1f} 秒，放慢到 {c["speed"]:g} 倍填满'
            used.setdefault(rel, []).append((inn, inn + min(can, need)))
            c['volume'] = 0.6 if keep else 0 if mus['kind'] != 'none' else 1
        if lut:
            c['lut'], c['lut_mix'] = lut[0], lut[1]
        if spec.get('kind') == 'mine':
            raw = (spec.get('slot_clips') or [{}])[i % max(1, len(spec.get('slot_clips') or [{}]))]
            for k, v in raw.items():
                if not k.startswith('_'):
                    c[k] = deepcopy(v)
            if 'keys' in c:   # 关键帧按新长度缩放
                k0 = float(raw.get('_dur') or need) or need
                c['keys'] = {p: [[r6(min(need, row[0] * need / k0))] + row[1:] for row in rows] for p, rows in c['keys'].items()}
            if raw.get('_lut') in spec.get('_tables', {}):
                c['lut'] = spec['_tables'][raw['_lut']]
        else:
            mv = motion[i % len(motion)]
            if mv:
                c = presets.preset('video', c, mv)
            names = list(fxs.get('every') or [])
            if i == 0:
                names += list(fxs.get('first') or [])
            if fxs.get('down') and mus.get('bl'):
                beat_no = round(at / mus['bl'])
                if beat_no % 4 == 0:
                    names += list(fxs['down'])
            if fxs.get('cycle'):
                names += list(fxs['cycle'][i % len(fxs['cycle'])])
            if tall:
                names = [x for x in names if x != 'letterbox']
            names = list(dict.fromkeys(names))
            if names:
                c['effects'] = fx.expand(names)
            if trans and i < n - 1:
                kind, td = trans[i % len(trans)]
                td = min(td, 0.45 * min(need, secs[i + 1]))
                if td >= 0.1:
                    c['transition'] = dict(kind=kind, duration=r6(td))
        ops.place(main, c)
        slots.append(c['id'])
        report.append(f'坑{i + 1} {c["id"]}：{rel}' + ('' if m['kind'] == 'image' else f' 从 {c["in"]:g} 秒起') + f'，{need:.2f} 秒（{why}）')
        at = r6(at + need)
    # 配乐
    music = None
    if mus['kind'] == 'synth':
        rel, _, _, mlen = tpl_music.ensure(work, mus['style'], total + 1)
        ops.remember(doc, rel, dict(kind='audio', width=0, height=0, duration=mlen, has_audio=True))
        music = dict(id=ops.new_id(doc), start=0, duration=total, media=rel, volume=0.8, fade_out=r6(min(1.5, total / 3)), **{'in': 0})
    elif mus['kind'] == 'user':
        rel, info = mus['rel'], mus['info']
        mdur = float(info.get('duration') or total)
        use = r6(max(0.5, min(total, mdur - mus['offset'])))
        ops.remember(doc, rel, info)
        music = dict(id=ops.new_id(doc), start=0, duration=use, media=rel, volume=0.8, fade_out=r6(min(1.5, use / 3)), **{'in': r6(mus['offset'])})
        if use + 0.05 < total:
            report.append(f'注意：配乐只有 {use:.1f} 秒，比片子（{total:.1f} 秒）短，后面没有音乐；换长一点的歌或 --len 改短。')
    if music:
        ops.place(doc['tracks'][2], music)
    # 字
    roles = {}
    items = list(spec.get('texts') or [])
    if spec.get('kind') == 'mine':
        for item in spec.get('text_clips') or []:
            c = deepcopy(item['clip'])
            s, d = when(item['at'], float(c['duration']), total)
            c.update(id=ops.new_id(doc), start=s, duration=d)
            if item['role'] in values:
                c['text'] = values[item['role']]
            sticker_cmd.put(doc, 'text', '模板字', c)
            roles.setdefault(item['role'], []).append(c['id'])
    elif items or spec.get('steps'):
        for item in items:
            s, d = when(item['at'], item['dur'], total)
            for role, c in text_clips(doc, item, s, d, values, canvas):
                sticker_cmd.put(doc, 'text', '模板字', c)
                roles.setdefault(role, []).append(c['id'])
        if spec.get('steps'):
            t0 = secs[0]
            for k in range(1, n):
                role = f'步骤{k}'
                item = dict(role=role, text=spec['steps'].format(n=k), tpl='tpl-steps')
                for r, c in text_clips(doc, item, t0 + 0.1, secs[k] - 0.2, values, canvas):
                    sticker_cmd.put(doc, 'text', '步骤', c)
                    roles.setdefault(r, []).append(c['id'])
                t0 += secs[k]
    # 贴纸
    stickers = list(spec.get('stickers') or [])
    if stickers:
        for item in stickers:
            s, d = when(item['at'], item['dur'], total)
            sticker_cmd.put(doc, 'video', '贴纸', sticker_clip(doc, work, item, s, d, canvas))
    for t in doc['tracks']:
        t['clips'].sort(key=lambda c: c['start'])
    side = dict(template=spec['name'], label=spec['label'], roles=roles, slots=slots, slot_secs=secs, music=music['media'] if music else None,
                bpm=round(60 / mus['bl'], 2) if mus.get('bl') and (mus['kind'] != 'user' or mus['beats']) else None, total=total)
    blind = beat_table.blind([mus['offset'] + t for t in accumulate(secs[:-1])], mus['loose']) if mus.get('loose') else 0
    head = [f'模板：{spec["name"]} {spec["label"]}（{spec["cat"]}）。{n} 个坑，{why_len}，一共 {total:.2f} 秒。',
            mus['note'] + '。' + (f'其中 {blind} 个剪点对着的拍子没贴上鼓点（用户定的拍子和声音里的鼓点对不上），是照他说的剪的：踩没踩准放一遍听，不能跟他说都踩准了。' if blind else '')]
    if lut:
        head.append(f'滤镜：{lut[2]}，用 {lut[1]:.0%}（{lut[0]}）。')
    report[:0] = head
    return doc, side


def touched(old, new):
    """原来就有、这一步改了的轨（锁着的轨要拦、别人正在改的轨要提醒，都按这个报给 step）。"""
    before = {t.get('id'): t for t in old.get('tracks', [])}
    return [t['id'] for t in new.get('tracks', []) if t.get('id') in before and t != before[t['id']]]


def side_path(work, name):
    return Path(work) / SIDE / f'{name}.json'


def save_side(work, name, side):
    p = side_path(work, name)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f'.{p.name}.{uuid.uuid4().hex}.tmp')
    tmp.write_text(json.dumps(side, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, p)


def load_side(work, name):
    p = side_path(work, name)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def create(work, me, episode, spec, mats, ms, o, report, extra=''):
    name, rel, path = ops.episode(work, episode, must=False)
    if path.exists():
        raise Bad(f'{rel} 已经有了，套模板是新建一集。换个集名（比如 {name}_模板），或者先 cut rename {name} 新名字 把原来的挪开。')
    if spec['kind'] in ('intro', 'outro'):
        raise Bad(f'{spec["name"]} 是{spec["cat"]}，不是成片模板。给已有的一集加{spec["cat"]}用 cut template add 集名 {spec["name"]}。')
    doc, side = build(work, name, spec, mats, ms, o, report)
    holder = {}

    def plan(_):
        holder['doc'] = doc
        return dict(what=f'用模板「{spec["label"]}」建了这一集', doc=doc, apply=lambda _: doc, tracks=['v1'],
                    say=lambda d: '')
    ops.step(work, me, name, 'new', plan, o.get('why') or f'套模板 {spec["label"]}', create=True)
    save_side(work, name, side)
    roles = side['roles']
    lines = [extra] if extra else []
    lines += [f'建好了 {rel}（第 {holder["doc"]["revision"]} 版），整集一步写好，cut undo {name} 一次撤掉。'] + report
    if roles:
        lines.append('能换的字：' + '、'.join(f'{r}「{_text_of(holder["doc"], ids[0])}」' for r, ids in roles.items()))
        first = next(iter(roles))
        lines.append(f'换字：cut template text {name} {first}=新的字（一次可写几个）；换某个坑的素材：cut template swap {name} 坑号 素材；'
                     f'加片尾：cut template add {name} outro-follow；出片看看：cut export {name} --name {name}。')
    else:
        lines.append(f'换某个坑的素材：cut template swap {name} 坑号 素材；出片：cut export {name} --name {name}。')
    return '\n'.join(x for x in lines if x)


def _text_of(doc, cid):
    for t in doc['tracks']:
        for c in t['clips']:
            if c.get('id') == cid:
                return str(c.get('text', ''))[:16]
    return ''


# ---------- 换字、换素材 ----------

def cmd_text(work, me, argv):
    rest, o = opts(argv, flags=('--force',), keys=('--why',))
    if len(rest) < 2:
        raise Bad('写集名和 角色=新字，比如 cut template text 第1集 标题=周末去海边 地名=厦门。')
    name, rel, path = ops.episode(work, rest[0])
    want = text_pairs(rest[1:])
    side = load_side(work, name)
    if not side:
        raise Bad(f'{name} 不是用模板套出来的（没有模板记录），不知道哪句是「{next(iter(want))}」。改字用 cut find {name} 旧字 --with 新字，或者 cut set {name} 片段编号 text=新字。')
    roles = side.get('roles') or {}
    bad = [r for r in want if r not in roles]
    if bad:
        raise Bad(f'这一集的模板里没有「{"、".join(bad)}」。能换的：{"、".join(roles) or "没有字"}。')

    def plan(doc):
        new = deepcopy(doc)
        said = []
        for role, text in want.items():
            hit = 0
            for cid in roles[role]:
                for t in new['tracks']:
                    for c in t['clips']:
                        if c.get('id') == cid and t.get('kind') == 'text':
                            old = c.get('text', '')
                            c['text'] = text
                            hit += 1
                            said.append(f'{cid} {role}：「{old}」→「{text}」')
            if not hit:
                raise Bad(f'「{role}」那条字已经被删掉了（{"、".join(roles[role])} 都找不到），没有改。要加回来用 cut text 放一条。')
        moved = touched(doc, new)
        return dict(what=f'换了模板里的 {len(want)} 处字', track=(moved or ['t1'])[0], at=0, dur=1, tracks=moved, apply=lambda d: new,
                    say=lambda d: '换好了：\n' + '\n'.join(said) + '\n样式、位置、动画都没动。' + ops.rev(d))
    return ops.step(work, me, name, 'set', plan, o.get('why') or '换模板字', o.get('force', False))


def cmd_swap(work, me, argv):
    rest, o = opts(argv, flags=('--force', '--keep-sound'), keys=('--in', '--why'))
    if len(rest) != 3:
        raise Bad('写集名、坑号、新素材，比如 cut template swap 第1集 3 素材/海边.mp4（坑号写 3 或 坑3）。')
    name, rel_ep, path = ops.episode(work, rest[0])
    slot = rest[1].replace('坑', '').strip()
    (mrel, mpath, info), = materials(work, [rest[2]], '')

    def plan(doc):
        new = deepcopy(doc)
        main = next(t for t in new['tracks'] if t.get('main'))
        target = next((c for c in main['clips'] if c.get('shot') == f'坑{slot}' or c.get('id') == rest[1]), None)
        if target is None:
            have = [c['shot'] for c in main['clips'] if str(c.get('shot', '')).startswith('坑')]
            raise Bad(f'主轨上没有坑{slot}。' + (f'现有：{"、".join(have)}。' if have else '这一集不是模板套出来的，按镜号换用 cut swap。'))
        need = float(target['duration'])
        m = tpl_pick.measure(mpath, info)
        for k in ('freeze', 'speed', 'shot_source', 'reverse'):
            target.pop(k, None)
        target['media'] = mrel
        if m['kind'] == 'image':
            target['in'], target['freeze'], why = 0, True, '图片'
            target.pop('volume', None)
        else:
            # 原声照套模板时的规矩：有配乐时静音（--keep-sound 留 0.6），没配乐时原声照放
            music = any(c.get('media') for t in new['tracks'] if t.get('kind') == 'audio' for c in t['clips'])
            target['volume'] = (0.6 if o.get('keep-sound') else 0) if music else 1
            if o.get('in') is not None:
                inn = number(o['in'], '--in', 0, 36000)
                if m['duration'] and inn > m['duration'] - 0.1:
                    raise Bad(f'{mrel} 只有 {m["duration"]:.1f} 秒，--in {inn:g} 已经到了结尾之后。写 0 到 {max(0.0, m["duration"] - 0.1):.1f} 之间的秒数，或者不写让软件挑。')
                can, why = min(need, (m['duration'] or need) - inn), '照你给的入点'
            else:
                inn, can, why = tpl_pick.best_in(m, need)
            target['in'] = r6(inn)
            if can + 1e-3 < need:
                target['speed'] = max(0.1, round(max(0.05, can) / need * 0.995, 4))
                why += f'，只有 {can:.1f} 秒，放慢到 {target["speed"]:g} 倍'
        ops.remember(new, mrel, info)
        return dict(what=f'坑{slot}换成 {Path(mrel).name}', track=main['id'], clip=target['id'], at=target['start'], dur=need, tracks=[main['id']], apply=lambda d: new,
                    say=lambda d: f'坑{slot}（{target["id"]}）换成 {mrel}' + ('' if m['kind'] == 'image' else f'，从 {target["in"]:g} 秒起') + f'（{why}）' + ('' if m['kind'] == 'image' else f'，原声音量 {target["volume"]:g}') + f'；长度 {need:.2f} 秒、转场、动法、滤镜、特效都没变。' + ops.rev(d))
    return ops.step(work, me, name, 'set', plan, o.get('why') or '按坑位换素材', o.get('force', False))


# ---------- 片头片尾 ----------

def cmd_add(work, me, argv):
    rest, o = opts(argv, flags=('--force',), keys=('--text', '--mode', '--why'))
    if len(rest) != 2:
        raise Bad('写集名和片头片尾的名字，比如 cut template add 第1集 outro-follow。cut template list 片头（片尾）看全部。')
    name, rel, path = ops.episode(work, rest[0])
    spec, guessed = find_spec(work, rest[1], kinds=('intro', 'outro'))
    values = text_pairs(o['text'])
    mode = o.get('mode') or spec['mode']
    if mode not in ('before', 'after', 'over'):
        raise Bad('--mode 写 before（放在片子前面）、after（接在片尾后面）或 over（叠在开头或结尾的画面上）。')
    if spec['kind'] == 'intro' and mode == 'after' or spec['kind'] == 'outro' and mode == 'before':
        raise Bad(f'{spec["label"]}是{spec["cat"]}，--mode 写 {"before 或 over" if spec["kind"] == "intro" else "after 或 over"}。')
    known = {i['role'] for i in spec['texts']} | {i['sub'][0] for i in spec['texts'] if i.get('sub')} | {f'第{k + 1}行' for k in range(len(spec.get('roll') or []))}
    bad = [r for r in values if r not in known]
    if bad:
        raise Bad(f'{spec["label"]}里没有「{"、".join(bad)}」这句字。能换的：{"、".join(known) or "没有字"}。')
    doc0 = ops.load_doc(path, rel)
    canvas = doc0.get('canvas') or {}
    W, H = int(canvas.get('width') or 1920), int(canvas.get('height') or 1080)
    bg_rel = None
    if spec.get('bg') and mode != 'over' and spec['bg'][0] != spec['bg'][1]:
        bg_rel = gradient_png(work, spec['bg'][0], spec['bg'][1], W, H)
    for item in spec.get('stickers') or []:
        sticker_cmd.ensure_png(work, item['name'])

    def plan(doc):
        new = deepcopy(doc)
        D = float(spec['dur'])
        end = max((c['start'] + c['duration'] for t in new['tracks'] for c in t['clips']), default=0.0)
        if mode == 'before':
            for t in new['tracks']:
                for c in t['clips']:
                    c['start'] = r6(c['start'] + D)
            for mk in new.get('markers') or []:
                mk['t'] = r6(float(mk.get('t', 0)) + D)
            base = 0.0
        elif mode == 'after':
            base = end
        else:
            base = 0.0 if spec['kind'] == 'intro' else max(0.0, end - D)
        if mode == 'over' and spec['kind'] == 'outro' and end < D:
            raise Bad(f'这一集只有 {end:.1f} 秒，比{spec["label"]}（{D:g} 秒）还短，叠不下。用 --mode after 接在后面。')
        main = next(t for t in new['tracks'] if t.get('main'))
        said = []
        if mode != 'over' and spec.get('bg'):
            cid = ops.new_id(new)
            if bg_rel:
                bg = dict(id=cid, start=r6(base), duration=r6(D), media=bg_rel, freeze=True, volume=0, **{'in': 0})
                ops.remember(new, bg_rel, dict(kind='image', width=W, height=H, duration=0, has_audio=False))
            else:
                bg = dict(id=cid, start=r6(base), duration=r6(D), media='', solid=spec['bg'][0], **{'in': 0})
            if mode == 'before':
                nxt = min((c for c in main['clips'] if c is not bg), key=lambda c: c['start'], default=None)
                if nxt is not None and abs(nxt['start'] - (base + D)) < 1e-4:
                    bg['transition'] = dict(kind='white' if spec.get('count') else 'dissolve', duration=0.4 if not spec.get('count') else 0.3)
            else:
                prev = max((c for c in main['clips']), key=lambda c: c['start'] + c['duration'], default=None)
                if prev is not None and abs(prev['start'] + prev['duration'] - base) < 1e-4 and not prev.get('transition'):
                    prev['transition'] = dict(kind='dissolve', duration=r6(min(0.5, 0.45 * prev['duration'], 0.45 * D)))
            ops.free(main, bg['start'], bg['duration'])
            ops.place(main, bg)
            said.append(f'{cid} 底（{spec["bg"][0]} 到 {spec["bg"][1]}）在主轨 {base:g} 到 {base + D:g} 秒')
        for item in spec.get('texts') or []:
            s = base + item['at']
            for role, c in text_clips(new, item, s, min(item['dur'], D - item['at']), values, canvas):
                sticker_cmd.put(new, 'text', '片头片尾', c)
                said.append(f'{c["id"]} {role}「{c["text"]}」{c["start"]:g} 秒起 {c["duration"]:g} 秒')
        if spec.get('count'):
            k = int(spec['count'])
            step_len = D / k
            for i in range(k):
                c = dict(id=ops.new_id(new), start=r6(base + i * step_len), duration=r6(step_len), text=str(k - i), size=26, bold=True)
                c, _ = looks.apply('text', c, ['art-punch', 'in-pop', 'out-zoom'])
                c['y'] = 0
                sticker_cmd.put(new, 'text', '片头片尾', c)
                said.append(f'{c["id"]} 倒数「{k - i}」{c["start"]:g} 秒')
        if spec.get('roll'):
            lines = spec['roll']
            text = '\n'.join(values.get(f'第{i + 1}行', x) for i, x in enumerate(lines))
            size = 6.0
            hy = len(lines) * size * 7.5 * min(W, H) / 1080 * 1.5 / (H / 2)
            c = dict(id=ops.new_id(new), start=r6(base + 0.2), duration=r6(D - 0.2), text=text, size=size, color='#ffffff', align='center',
                     keys={'y': [[0, r6(-1 - hy / 2)], [r6(D - 0.2), r6(1 + hy / 2)]]})
            sticker_cmd.put(new, 'text', '片头片尾', c)
            said.append(f'{c["id"]} 滚动字幕 {len(lines)} 行（改某一行：--text 第2行=剪辑 小王）')
        if spec.get('stickers'):
            for item in spec['stickers']:
                c = sticker_clip(new, work, item, base + item['at'], min(item['dur'], D - item['at']), canvas)
                sticker_cmd.put(new, 'video', '片头片尾贴纸', c)
                said.append(f'{c["id"]} 贴纸 {item["name"]} {c["start"]:g} 秒起')
        if spec.get('fade'):
            c = dict(id=ops.new_id(new), start=r6(base), duration=r6(D), media='', solid=spec['fade'], alpha_in=r6(D * 0.9), **{'in': 0})
            sticker_cmd.put(new, 'video', '淡出', c)
            n_fade = 0
            for t in new['tracks']:
                if t['kind'] in ('audio', 'video'):
                    for x in t['clips']:
                        if abs(x['start'] + x['duration'] - end) < 0.05 and (t['kind'] == 'audio' or x.get('media')):
                            x['fade_out'] = r6(max(float(x.get('fade_out') or 0), min(D, x['duration'])))
                            n_fade += 1
            said.append(f'{c["id"]} {"黑" if spec["fade"] == "#000000" else "白"}场在最后 {D:g} 秒慢慢盖上来；{n_fade} 段声音一起淡出')
        new_end = max((c['start'] + c['duration'] for t in new['tracks'] for c in t['clips']), default=0.0)
        where = {'before': f'放在片子前面，原来的内容整体往后挪了 {D:g} 秒（字幕、声音、标记一起挪）', 'after': f'接在片尾 {base:g} 秒后面',
                 'over': f'叠在{"开头" if spec["kind"] == "intro" else "最后"} {D:g} 秒的画面上（{base:g} 到 {base + D:g} 秒）'}[mode]
        return dict(what=f'加了{spec["cat"]}「{spec["label"]}」', track=main['id'], at=base, dur=D, tracks=touched(doc, new) or [main['id']], apply=lambda d: new,
                    say=lambda d: (guessed + '\n' if guessed else '') + f'加好了{spec["cat"]}「{spec["label"]}」，{where}。这一集现在 {new_end:.2f} 秒。\n'
                    + '\n'.join(said) + f'\n不满意 cut undo {name} 一次撤掉；换字加 --text 角色=字 重加。' + ops.rev(d))
    return ops.step(work, me, name, 'add', plan, o.get('why') or f'加{spec["cat"]}', o.get('force', False))


# ---------- 存成模板 ----------

# 0.1.34 只把这些主轨属性套进新片。旧模板里还有编辑原片时用过的其他属性。
SLOT_STYLE = {'transition', 'keys', 'lut_mix', 'brightness', 'contrast', 'saturation', 'temperature', 'tint',
              'light', 'highlights', 'shadows', 'fade', 'sharpen', 'vignette', 'grain', 'hsl', 'curves', 'wheels',
              'alpha_in', 'alpha_out', 'x', 'y', 'scale', 'rotation', 'mask'}


def style_fields(c, kind):
    """只取已校验的样式。原文、关键词、文件路径和未知字段都不能过项目边界。"""
    out = {}
    for k in ops.ALLOWED[kind].keys() & c.keys():
        if k in ('hidden', 'label') or (kind == 'video' and k not in SLOT_STYLE):
            continue
        if ops.ALLOWED[kind][k] == ops.TEXT:
            continue
        try:
            out[k] = ops.check(kind, k, deepcopy(c[k]), c)
        except (Bad, ValueError, KeyError, TypeError, IndexError):
            continue
    if kind == 'text':
        out.update(duration=float(c['duration']), text='')
        from . import more_ops
        font = c.get('font')
        if isinstance(font, str) and font:
            installed = more_ops.installed_fonts() or []
            if (font in looks.ART_FONTS or font in more_ops.ZH_FONTS or font in more_ops.ZH_FONTS.values()
                    or font == 'Arial' or any(font.casefold() == f.casefold() for f in installed)):
                out['font'] = font
        for key in ('alpha_in_part', 'alpha_out_part'):
            if isinstance(c.get(key), (int, float)) and 0 <= c[key] <= 1:
                out[key] = c[key]
        if isinstance(c.get('fx'), dict):
            out['fx'] = {k: v for k, v in c['fx'].items() if k in (
                'fill2', 'depth', 'depth_color', 'glow', 'glow_size', 'stroke2', 'stroke2_width')
                and (isinstance(v, (float, int)) or re.fullmatch('#[a-fA-F0-9]{6}', str(v)))}
    else:
        if isinstance(c.get('blur'), (int, float)) and 0 <= c['blur'] <= 1:
            out['blur'] = c['blur']
        for e in c.get('effects') or []:
            if not isinstance(e, dict) or e.get('kind') not in fx.EFFECT_DESC:
                continue
            effect = dict(kind=e['kind'], **{k: e[k] for k in ('amount', 'from', 'len') if isinstance(e.get(k), (int, float))})
            if e.get('whole') is True:
                effect['whole'] = True
            if re.fullmatch(r'c_[0-9a-f]{4,32}\|[0-9]+\|(shake|glitch|film|vhs)', str(e.get('seed'))):
                effect['seed'] = e['seed']
            out.setdefault('effects', []).append(effect)
    return out


# 仅模板库定义的通用角色可以随新片写盘。旧模板的其他名字只在套用时匹配。
ROLES = {r for s in tpl_lib.ALL.values() for i in s.get('texts', [])
         for r in (i['role'], (i.get('sub') or ('',))[0]) if r}


def personal(spec, *, loading=False):
    """旧模板只在内存里取样式。角色名以前可能是原文前八个字。"""
    name = spec['name']
    secs = [float(v) for v in spec['slot_secs']]
    new = spec.get('style_version') == 1
    music = spec.get('music') if new and spec.get('music') in tpl_music.STYLES else None
    texts, slots = [], []
    items = [i for i in spec.get('text_clips') or [] if not i['clip'].get('hidden')]
    names = {i.get('role') for i in items}
    aliases, used = {}, set()
    for n, item in enumerate(items, 1):
        old = item.get('role')
        role = old if old in ROLES or re.fullmatch(r'(?:(?:字|步骤)[0-9]{1,3}|第[0-9]{1,3}行)', old or '') else None
        if not role or role in used:
            role = '标题' if n == 1 else f'字{n}'
            while role in used or role in names:
                role += '2'
        used.add(role)
        if old and old != role:
            aliases[hashlib.sha256(old.encode()).hexdigest()] = role
        texts.append(dict(role=role, at=float(item['at']), clip=style_fields(item['clip'], 'text')))
    for i, c in enumerate(spec.get('slot_clips') or []):
        dur = secs[i % len(secs)]
        raw = style_fields(dict(c, duration=dur), 'video')
        table = c.get('_lut')
        if table and not re.fullmatch(r'[a-f0-9]{64}\.cube', str(table)):
            table = '滤镜.cube'
        slots.append(dict(raw, _dur=dur, _lut=table or None))
    desc = (spec.get('desc') if new else '') or f'{len(secs)} 段，{sum(secs):.1f} 秒'
    clean = dict(name=name, label=name, kind='mine', cat=spec['cat'] if new else '我的', desc=desc, tags=desc,
                n=len(secs), lo=1, hi=max(16, len(secs) * 3), slot_secs=secs, slot_clips=slots, text_clips=texts,
                music=music, lock=bool(music and spec.get('lock')), style_version=1)
    if loading and aliases:
        clean['_aliases'] = aliases
    return clean


def clean_cube(path):
    from . import grade
    cube = grade.parse_cube(path.read_text(encoding='utf-8-sig'))
    data = iter(cube['data'])
    lines = [f'LUT_3D_SIZE {cube["size"]}', 'DOMAIN_MIN {} {} {}'.format(*cube['dmin']), 'DOMAIN_MAX {} {} {}'.format(*cube['dmax'])]
    lines.extend('{} {} {}'.format(*rgb) for rgb in zip(data, data, data))
    return ('\n'.join(lines) + '\n').encode()


def cmd_save(work, me, argv):
    rest, o = opts(argv, flags=('--lock-music', '--replace'), keys=('--name', '--cat', '--desc'))
    if len(rest) != 1 or not o.get('name'):
        raise Bad('写集名和模板名，比如 cut template save 第1集 --name 我的旅行模板 [--cat 旅行] [--desc 一句说明] [--lock-music]。')
    tname = o['name'].strip()
    if not user_store.mine_name_ok(tname) or tname.casefold() in {n.casefold() for n in tpl_lib.ALL}:
        raise Bad(f'模板名「{tname}」不能用：40 个字以内，不带 \\ / : * ? " < > |，不和自带模板重名（{tname.casefold() in {n.casefold() for n in tpl_lib.ALL} and "和自带的重名了" or "有不能用的字"}）。')
    name, rel, path = ops.episode(work, rest[0])
    doc = ops.load_doc(path, rel)
    main = next((t for t in doc['tracks'] if t.get('main')), None)
    clips = sorted((c for c in (main or {}).get('clips') or []   # 片头片尾的底（纯色块、渐变底图）不是坑，不存成坑
                    if not main.get('hidden') and not c.get('hidden') and not c.get('solid') and not str(c.get('media') or '').startswith(BG_FOLDER + '/')), key=lambda c: c['start'])
    if not clips:
        raise Bad(f'{name} 的主轨上没有片段，存不成模板（坑位就是主轨上的一段段画面）。')
    files = {}
    slot_clips, by_path = [], {}
    for c in clips:
        raw = dict(c, _lut=False)
        if c.get('lut'):
            from . import word_files
            filename = Path(c['lut']).name
            try:
                lp, info = word_files.checked(work, c['lut'])
                if info.st_size >= 8_000_000:
                    raise Bad(f'滤镜「{filename}」太大，请换用小于 8 MB 的文件。')
                if lp not in by_path:
                    data = clean_cube(lp)
                    dest = hashlib.sha256(data).hexdigest() + '.cube'
                    files[dest] = data
                    by_path[lp] = dest
                raw['_lut'] = by_path[lp]
            except FileNotFoundError:
                raise Bad(f'找不到滤镜「{filename}」，请放回原处再存模板。') from None
            except (OSError, UnicodeError):
                raise Bad(f'读不了滤镜「{filename}」，请检查文件后再存模板。') from None
        slot_clips.append(raw)
    text_items, music = [], None
    side = load_side(work, name)
    roles = side.get('roles') if isinstance(side, dict) else None
    named = {cid: role for role, ids in roles.items() if isinstance(ids, list) for cid in ids
             if isinstance(cid, str)} if isinstance(roles, dict) else {}
    for t in doc['tracks']:
        if t.get('hidden'):
            continue
        visible = [c for c in t['clips'] if not c.get('hidden')]
        if t['kind'] == 'text' and '字幕' not in str(t.get('name') or ''):
            text_items.extend(dict(at=c['start'], clip=c, role=named.get(c.get('id'))) for c in visible)
        if t['kind'] == 'audio' and visible and not t.get('muted') and any(w in t.get('name', '') for w in ('音乐', '配乐', 'BGM', 'bgm')):
            rel = min(visible, key=lambda c: c['start']).get('media') or ''
            music = next((k for k in tpl_music.STYLES if rel.startswith(f'{tpl_music.FOLDER}/小薇配乐-{k}-')), None)
    if o.get('lock-music') and not music:
        raise Bad('模板只能锁定自带配乐。去掉 --lock-music，套用时用 --music 选歌。')
    total = clips[-1]['start'] + clips[-1]['duration'] - clips[0]['start']
    base0 = clips[0]['start']   # 主轨第一段不在 0 秒（前面接了片头）时，字和叠加图的时刻也从第一段算起

    def rel_at(at):
        r = max(0.0, at - base0)
        return r if r < total / 2 else r - total   # 后半段的记成离结尾多少秒，套到别的长度上照样贴着结尾
    spec = personal(dict(name=tname, style_version=1, cat=o.get('cat') or '我的', desc=o.get('desc'),
                         slot_secs=[c['duration'] for c in clips], slot_clips=slot_clips,
                         text_clips=[dict(i, at=rel_at(i['at'])) for i in text_items], music=music, lock=o.get('lock-music')))
    text_items = spec['text_clips']
    tname = user_store.mine_save(work, spec, files, replace=o.get('replace')).name
    return (f'存好了模板「{tname}」{user_store.where_said(work)}：{len(clips)} 个坑（每段长度照原来的：' + '、'.join(f'{c["duration"]:.1f}' for c in clips[:12])
            + ('…' if len(clips) > 12 else '') + f' 秒），{len(text_items)} 条字（能换：' + ('、'.join(i['role'] for i in text_items[:8]) or '没有') + f'），'
            f'自带配乐：{"有（" + ("锁了，套用时不让换" if spec["lock"] else "套用时能换") + "）" if music else "没有"}，'
            f'滤镜：{"有" if files else "没有"}。只存样式和节奏，不带原字、图片和录音。\n'
            f'套用：cut template apply 新集名 {tname} 素材1 素材2 …（--slots 改坑位数，--text 角色=字 换字）；看参数：cut template show {tname}。')


def ensure_mine_lut(work, spec):
    tables = spec['_tables'] = {}
    for raw in spec['slot_clips']:
        source = raw.get('_lut')
        if not source or source in tables:
            continue
        path = user_store.inside(work, Path(spec['_dir']) / source)
        if not path.is_file():
            raise Bad('模板里的滤镜文件不在了，请重新保存模板。')
        try:
            if path.stat().st_size > 32_000_000:
                raise Bad('滤镜文件过大。')
            data = clean_cube(path)
        except (Bad, OSError, ValueError, IndexError):
            raise Bad('模板里的滤镜读不了，请重新保存模板。') from None
        if source != '滤镜.cube' and source != hashlib.sha256(data).hexdigest() + '.cube':
            raise Bad('模板里的滤镜已被修改，请重新保存模板。')
        rel = f'调色/滤镜/{hashlib.sha256(data).hexdigest()}.cube'
        dest = ops.inside(Path(work), rel)
        if dest.exists() and dest.read_bytes() != data:
            raise Bad('项目里已有同名滤镜，请换个位置保存原文件。')
        if not dest.exists():
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_name(f'.{uuid.uuid4().hex}.tmp')
            try:
                tmp.write_bytes(data)
                try:
                    (os.rename if os.name == 'nt' else link_new)(tmp, dest)
                except FileExistsError:
                    if dest.read_bytes() != data:
                        raise Bad('同名滤镜已被修改，没有覆盖。') from None
            finally:
                tmp.unlink(missing_ok=True)
        tables[source] = rel


# ---------- 看 ----------

def lock_mark(s):
    return '🔒' if s.get('lock') else ''


def cmd_list(work, argv):
    which = argv[0] if argv else ''
    favs = user_store.favs(work)
    fav = set(favs.get('template', [])) | set(favs.get('opener', []))
    mine = user_store.mine_list(work)
    out = []
    if which in ('--fav', '收藏'):
        rows = [n for n in fav if n in tpl_lib.ALL or n in mine]
        if not rows:
            return '还没收藏模板。收藏：cut template fav 名字（cut fav add 名字 也行）。'
        specs = all_specs(work)
        return '收藏的模板：\n' + '\n'.join(f'- ★{n} {specs[n]["label"]}（{specs[n]["cat"]}）：{specs[n]["desc"]}' for n in rows)
    if which in ('--mine', '我的'):
        if not mine:
            return '还没有自己存的模板。剪好一集后 cut template save 集名 --name 名字 存成模板。'
        return '我存的模板：\n' + '\n'.join(f'- {n}（{s["cat"]}，{s["n"]} 个坑）：{s["desc"]}' for n, s in mine.items())
    if which in ('片头', '片尾', 'intro', 'outro'):
        k = 'intro' if which in ('片头', 'intro') else 'outro'
        rows = [s for s in tpl_lib.OPENERS.values() if s['kind'] == k]
        out.append(f'{"片头" if k == "intro" else "片尾"} {len(rows)} 套（cut template add 集名 名字 加到已有的一集；before 放在前面、after 接在后面、over 叠在画面上）：')
        out += [f'- {"★" if s["name"] in fav else ""}{s["name"]} {s["label"]}（{s["dur"]:g} 秒，{dict(before="放在片子前面", after="接在片尾后面", over="叠在画面上")[s["mode"]]}）：{s["desc"]}'
                + (f'；能换的字：{"、".join([i["role"] for i in s["texts"]] + [i["sub"][0] for i in s["texts"] if i.get("sub")])}' if s['texts'] else '') for s in rows]
        return '\n'.join(out)
    cats = tpl_lib.CATS
    if which and which not in cats:
        hits = [s for s in tpl_lib.TEMPLATES.values() if score_spec(s, [which])]
        if not hits:
            raise Bad(f'模板分类写 {"、".join(cats)} 之一，或者 片头、片尾、--fav、--mine。')
        cats = sorted({s['cat'] for s in hits}, key=list(tpl_lib.CATS).index)
    out.append(f'成片模板 {len(tpl_lib.TEMPLATES)} 套，片头 {sum(1 for s in tpl_lib.OPENERS.values() if s["kind"] == "intro")} 套、片尾 {sum(1 for s in tpl_lib.OPENERS.values() if s["kind"] == "outro")} 套'
               + (f'，我存的 {len(mine)} 套' if mine else '') + '（★ 收藏，🔒 锁了配乐）：')
    for c in cats:
        rows = [s for s in tpl_lib.TEMPLATES.values() if s['cat'] == c]
        out.append(f'【{c}】' + '；'.join(f'{"★" if s["name"] in fav else ""}{s["name"]} {s["label"]}{lock_mark(s)}（{s["n"]} 坑）' for s in rows))
    out.append('看一套的参数：cut template show 名字；套：cut template apply 新集名 名字 素材…；片头片尾：cut template list 片头（片尾）；'
               '不知道挑哪套就 cut quick 新集名 素材…，软件量素材替你挑。')
    return '\n'.join(out)


def cmd_show(work, argv):
    if not argv:
        raise Bad('写模板名，比如 cut template show vlog-daily。')
    s, guessed = find_spec(work, argv[0])
    out = [guessed] if guessed else []
    if s['kind'] in ('intro', 'outro'):
        out.append(f'{s["name"]} {s["label"]}（{s["cat"]}，{s["dur"]:g} 秒，默认{dict(before="放在片子前面", after="接在片尾后面", over="叠在画面上")[s["mode"]]}）：{s["desc"]}')
        roles = [i['role'] for i in s['texts']] + [i['sub'][0] for i in s['texts'] if i.get('sub')]
        out.append(f'能换的字：{"、".join(roles) if roles else "没有"}' + ('；滚动字幕按行换：--text 第1行=…' if s.get('roll') else ''))
        out.append(f'用法：cut template add 集名 {s["name"]}' + (f' --text {roles[0]}=新字' if roles else '') + ' [--mode before|after|over]')
        return '\n'.join(out)
    if s['kind'] == 'mine':
        out.append(f'{s["name"]}（我存的，{s["cat"]}）：{s["desc"]}')
        out.append(f'坑位：默认 {s["n"]} 个（--slots 1 到 {s["hi"]}），每段长度：' + '、'.join(f'{x:.1f}' for x in s['slot_secs'][:16]) + ' 秒（--each 秒 统一改，--len 秒 按比例缩放）')
        out.append(f'配乐：{("有，" + ("锁了" if s.get("lock") else "能换（--music 素材/歌 或 none）")) if s.get("music") else "没有（--music 能加）"}')
        out.append('能换的字：' + ('、'.join(i['role'] for i in s.get('text_clips') or []) or '没有'))
        return '\n'.join(out)
    bpm = tpl_music.STYLES[s['music']]['bpm']
    bl = 60 / bpm
    k = s.get('beats') or 4
    out.append(f'{s["name"]} {s["label"]}（{s["cat"]}）：{s["desc"]}')
    out.append(f'坑位：默认 {s["n"]} 个，能改 {s["lo"]} 到 {s["hi"]} 个（--slots）；素材比坑少时视频挑不同的段、图片轮着用。')
    out.append(f'每段：{k} 拍 = {k * bl:.2f} 秒' + (f'，第一段多 {s["first"]} 拍' if s.get('first') else '') + '（--beats 拍数、--each 秒、--len 总秒数都能改，改了仍踩拍）。')
    out.append(f'配乐：自带合成的「{s["music"]}」{bpm} 拍/分' + ('，🔒 锁了：剪点踩着它的拍，换歌要 --force（会按你的歌重新找拍点，听得准才踩）' if s.get('lock') else '，能换：--music 风格名（' + '、'.join(tpl_music.STYLES) + '）、--music 素材/你的歌.mp3 或 --music none') + '。')
    out.append('转场：' + ('、'.join(f'{a}（{looks.TRANSITION_DESC.get(a, (a,))[0]}）{b:g} 秒' for a, b in s['trans']) if s['trans'] else '硬切') +
               '；画面动法：' + '、'.join({'push': '慢推', 'pull': '慢拉', None: '不动'}[m] for m in s['motion']) +
               (f'；滤镜：{filters.lib.F[s["filter"][0]]["name"]} {s["filter"][1]:.0%}' if s.get('filter') else '') +
               ('；特效：' + '，'.join(f'{dict(every="每段", first="第一段", down="落在重拍上的段", cycle="轮着")[w]} ' + ('、'.join(v) if isinstance(v[0], str) else ' → '.join('、'.join(x) or '无' for x in v)) for w, v in s['fx'].items() if v) if s['fx'] else ''))
    roles = [i['role'] for i in s['texts']] + [i['sub'][0] for i in s['texts'] if i.get('sub')] + (['步骤1…'] if s.get('steps') else [])
    out.append('能换的字：' + ('、'.join(f'{r}' for r in roles) if roles else '没有') + '；贴纸：' + ('、'.join(f'{i["name"]}（{sticker_draw.LIB[i["name"]]["label"]}）' for i in s['stickers']) or '没有'))
    out.append(f'套：cut template apply 新集名 {s["name"]} 素材1 素材2 …' + (f' --text {roles[0]}=新字' if roles else ''))
    return '\n'.join(out)


def cmd_search(work, argv):
    words = [w for w in argv if w.strip()]
    if not words:
        raise Bad('写要搜的词，比如 cut template search 旅行、cut template search 卡点 竖屏、cut template search 片尾 关注。')
    favs = user_store.favs(work)
    fav = set(favs.get('template', [])) | set(favs.get('opener', []))
    found = sorted(((score_spec(s, words) + (0.5 if s['name'] in fav else 0), s['name'], s) for s in all_specs(work).values()), key=lambda x: (-x[0], x[1]))
    found = [x for x in found if x[0] > 0.5 or (x[0] > 0 and x[1] not in fav)]
    from . import three_hint
    three = three_hint.say(words)   # 搜三维的：先指到 anim 的三维模板
    if not found:
        return (three + '\n' if three else '') + f'没搜到「{" ".join(words)}」的成片模板。换个说法（用途：vlog、旅行、卡点、生日、片尾；调子：燃、温柔、复古），或者 cut template list 看全部。'
    out = ([three, ''] if three else []) + [f'搜「{" ".join(words)}」找到 {len(found)} 套成片模板（★ 收藏的排前面）：']
    for _, n, s in found[:15]:
        out.append(f'- {"★" if n in fav else ""}{n} {s["label"]}（{s["cat"]}）：{s["desc"]}')
    out.append('看参数：cut template show 名字；收藏：cut template fav 名字。')
    return '\n'.join(out)


def cmd_fav(work, argv):
    rest, o = opts(argv, flags=('--off',), keys=())
    if not rest:
        return cmd_list(work, ['--fav'])
    said = []
    for g in rest:
        s, guessed = find_spec(work, g)
        kind = 'opener' if s['kind'] in ('intro', 'outro') else 'template'
        user_store.set_fav(work, kind, s['name'], not o.get('off'))
        said.append(f'{"取消收藏" if o.get("off") else "收藏了"} {s["name"]} {s["label"]}' + (f'（{guessed}）' if guessed else ''))
    return '；'.join(said) + user_store.where_said(work) + '。cut template list --fav 看收藏。'


# ---------- 套 ----------

def cmd_apply(work, me, argv):
    rest, o = opts(argv, flags=('--force', '--keep-sound'), keys=('--from', '--slots', '--each', '--beats', '--len', '--music', '--grid', '--text', '--size', '--why'))
    if len(rest) < 2:
        raise Bad('写新集名、模板名和素材，比如 cut template apply 海边vlog vlog-daily 素材/1.mp4 素材/2.mp4（或 --from 素材/海边）。')
    episode, tname, given = rest[0], rest[1], rest[2:]
    spec, guessed = find_spec(work, tname)
    if spec['kind'] == 'mine':
        ensure_mine_lut(work, spec)
    mats = materials(work, given, o.get('from'))
    ms = measure_all(mats)
    report = []
    return create(work, me, episode, spec, mats, ms, o, report, guessed)


# ---------- 一键成片 ----------

RULES = [   # (模板, 打分函数, 为什么)
    ('kd-fast', lambda f: 2.0 * (f['motion'] > 0.06) + 1.0 * f['portrait'] + 0.8 * (f['count'] >= 6) - 2 * (f['images'] == f['count']), '画面动得多，适合一拍一切的快剪'),
    ('travel-epic', lambda f: 3.0 * f['blue'] + 3.0 * f['green'] + 0.8 * (not f['portrait']) + 0.5 * (f['faces'] == 0), '天空、山水颜色多，横屏风景，适合大片感'),
    ('food-explore', lambda f: 4.0 * max(0, f['warm']) + 1.5 * f['sat'] - 1.5 * f['blue'], '暖色、颜色浓，像吃的'),
    ('love-memory', lambda f: 1.5 * (f['images'] >= f['count'] * 0.7) + 0.8 * (f['faces'] > 0), '大多是照片，适合慢慢叠化的回忆相册'),
    ('retro-hk', lambda f: 2.0 * (f['lum'] < 0.22) + 1.0 * max(0, f['warm']), '偏暗的夜景，适合港风复古'),
    ('vlog-daily', lambda f: 1.0 + 0.5 * f['portrait'] + 0.3 * (f['faces'] > 0), '日常素材，清新 vlog 最稳'),
    ('pet-cute', lambda f: 0.0, ''), ('sport-fire', lambda f: 1.5 * (f['motion'] > 0.09) + 0.5 * (f['count'] >= 5), '画面动得很猛，适合燃剪'),
]


def cmd_quick(work, me, argv):
    rest, o = opts(argv, flags=('--force', '--keep-sound'), keys=('--from', '--style', '--len', '--music', '--grid', '--title', '--size', '--slots', '--why'))
    if len(rest) < 1:
        raise Bad('写新集名和素材，比如 cut quick 周末 素材/1.mp4 素材/2.mp4 素材/3.jpg（或 --from 素材/周末），可加 --style vlog|卡点|旅行… --len 秒 --title 标题。')
    episode, given = rest[0], rest[1:]
    mats = materials(work, given, o.get('from'))
    ms = measure_all(mats)
    f = tpl_pick.summary(ms)
    why = ''
    if o.get('style'):
        order = list(tpl_lib.TEMPLATES)
        scored = sorted(((score_spec(s, re.split(r'[\s,，]+', o['style'])), n) for n, s in tpl_lib.TEMPLATES.items()), key=lambda x: (-x[0], order.index(x[1])))
        if not scored or scored[0][0] <= 0:
            raise Bad(f'--style「{o["style"]}」没对上任何模板。写用途或调子：vlog、卡点、旅行、情侣、生日、春节、美食、萌宠、运动、毕业、开箱、港风、知识、宝宝、婚礼。')
        pick = scored[0][1]
        why = f'按你说的「{o["style"]}」挑的'
        alts = [n for _, n in scored[1:4] if _ > 0]
    else:
        scored = sorted(((fn(f), n, w) for n, fn, w in RULES), reverse=True)
        pick, why = scored[0][1], scored[0][2]
        alts = [n for _, n, _ in scored[1:4]]
    spec = tpl_lib.TEMPLATES[pick]
    song = (o.get('music') or '').strip()
    if song and spec.get('lock') and song != spec.get('music'):   # 模板是 quick 自己挑的：用户给了歌就照歌重新估拍再踩，不拒
        o['music-over'] = True
        why += f'；这套原本踩着自带的「{spec["music"]}」配乐剪，你给了 {song}，按它重新估拍，踩没踩上看配乐那一句'
    if o.get('title'):
        roles = [i['role'] for i in spec['texts']]
        if roles:
            o['text'] = [f'{roles[0]}={o["title"]}'] + list(o.get('text') or [])
    if not o.get('len') and not o.get('slots'):   # 一键成片默认 15 到 30 秒，素材少就短一点，不把同一段翻来覆去地用
        bl = tpl_music.beat_len(tpl_music.STYLES[spec['music']]['bpm'])
        each = int(spec.get('beats') or 4) * bl
        room = sum(1 if m['kind'] == 'image' else max(1, int(m['duration'] // each)) for m in ms)
        want = max(15.0, min(30.0, sum(min(m['duration'], 12) if m['kind'] == 'video' else 2.5 for m in ms) * 0.7))
        o['slots'] = str(max(spec['lo'], min(spec['hi'], room, max(1, round(want / each)))))
    look = (f'量了 {f["measured"]}/{f["count"]} 份素材：{"竖屏为主" if f["portrait"] else "横屏为主"}，平均亮度 {f["lum"]:.2f}、'
            f'{"偏暖" if f["warm"] > 0.03 else "偏冷" if f["warm"] < -0.03 else "冷暖适中"}、绿 {f["green"]:.0%} 蓝 {f["blue"]:.0%}、{f["faces"]} 份有人脸、'
            f'动得{"多" if f["motion"] > 0.06 else "少"}（{f["images"]} 张图片）。')
    others = '、'.join(f'{a} {tpl_lib.TEMPLATES[a]["label"]}' for a in alts)   # 别写进下面的花括号里：Python 3.11 不认里外同一种引号，整份文件读不进来
    extra = (f'{look}\n挑了 {pick} {spec["label"]}：{why}。' + (f'别的候选：{others}；'
             f'换一套：cut quick 新集名 同样的素材 --style 词，或 cut template apply 新集名 模板名 素材…。' if alts else ''))
    return create(work, me, episode, spec, mats, ms, o, [], extra)


# ---------- 分派 ----------

ACTIONS = dict(list=None, search=None, show=None, fav=None, apply=None, text=None, swap=None, add=None, save=None)


def command(work, me, argv):
    if not argv or argv[0] in ('-h', '--help', 'help'):
        return f'写法：{USAGE}\n{HOW}'
    if argv[0] not in ACTIONS and len(argv) > 1 and argv[1] in ACTIONS and argv[1] not in ('list', 'search', 'show', 'fav'):
        argv = [argv[1], argv[0]] + argv[2:]   # cut template 集名 apply … 也认
    act, rest = argv[0], argv[1:]
    if act not in ACTIONS:
        raise Bad(f'cut template 后面写 {"、".join(ACTIONS)} 之一。写法：{USAGE}')
    if act == 'list':
        return cmd_list(work, rest)
    if act == 'search':
        return cmd_search(work, rest)
    if act == 'show':
        return cmd_show(work, rest)
    if act == 'fav':
        return cmd_fav(work, rest)
    if act == 'save':
        return cmd_save(work, me, rest)
    return dict(apply=cmd_apply, text=cmd_text, swap=cmd_swap, add=cmd_add)[act](work, me, rest)


USAGE = ('cut template list [分类|片头|片尾|--fav|--mine]；cut template search 词；cut template show 名字；cut template fav 名字 [--off]；'
         'cut template apply 新集名 模板 素材… [--from 文件夹] [--slots 坑数] [--beats 拍|--each 秒|--len 总秒] [--music 风格|素材/歌|none] [--grid 拍点.tsv] [--text 角色=字] [--size 1080x1920] [--keep-sound]；'
         'cut template text 集名 角色=字 …；cut template swap 集名 坑号 素材 [--in 秒]；'
         'cut template add 集名 片头或片尾 [--text 角色=字] [--mode before|after|over]；cut template save 集名 --name 名字 [--cat 分类] [--lock-music]')
EXAMPLE = 'cut template apply 周末vlog vlog-daily 素材/1.mp4 素材/2.mp4 素材/3.jpg --text 标题=去海边'
HOW = (f'成片模板 {len(tpl_lib.TEMPLATES)} 套（卡点、vlog、旅行、情侣、节日、美食、萌宠、运动、回忆、数码、复古、知识、亲子），片头片尾 {len(tpl_lib.OPENERS)} 套，都是小薇自己做的。'
       '套模板一步建成一集：素材按坑位放（视频自动挑动得最足、最清楚、不跨硬切的一段），转场、动法、滤镜、特效、模板字、贴纸、配乐一起上；'
       '卡点类按配乐的拍子剪，剪点一帧不差。套完能换字（template text）、按坑换素材（template swap）、加片头片尾（template add）。'
       '自己剪得满意的一集用 template save 存成模板，以后照着套。不知道挑哪套：cut quick 新集名 素材…。')
QUICK_USAGE = 'cut quick 新集名 素材… [--from 文件夹] [--style vlog|卡点|旅行…] [--len 秒] [--title 标题] [--music 风格|素材/歌|none] [--grid 拍点.tsv] [--size 1080x1920]'
QUICK_EXAMPLE = 'cut quick 周末 --from 素材/周末 --title 去海边'
QUICK_HOW = ('一键成片：量每份素材（竖横、亮暗、冷暖、绿蓝多少、人脸、动得多少），挑一套成片模板套上，带配乐、转场、标题，一步建成一集；'
             '回话写量到的数、为什么挑这套、另外几套候选。不满意 --style 换调子，或者 cut template apply 指定模板。')


from . import batch4 as _batch4   # noqa: E402  先 import 这个文件时，ops 里还没接上的命令在这里接上（见 batch4.register）
getattr(_batch4, 'retry', lambda: None)()
