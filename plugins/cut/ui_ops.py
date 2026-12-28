"""原来只有剪辑页上能点、AI 成员没有命令的几样，补成 cut 命令；行为和剪辑页上点的一样，回话带能核对的数。

- 锁轨：cut track 集名 lock|unlock 轨（和剪辑页轨头上的锁一样，只改轨上的 locked）。锁住以后 cut 命令改不了这条轨，联动、磁吸也不带它挪。
"""
import re
import sys

from . import ops


def track_lock(work, me, argv):
    """cut track 集名 lock|unlock 轨 [--why 为什么]。解锁要写 --why（锁多半是用户在剪辑页上锁的，解开前要问过用户）。"""
    p = ops.parser('track')
    p.add_argument('action', choices=('lock', 'unlock'))
    p.add_argument('what')
    a = p.parse_args([x.lower() if n == 1 else x for n, x in enumerate(argv)])
    name, _, _ = ops.episode(work, a.episode)
    on = a.action == 'lock'
    if not on and not a.why.strip():
        raise ops.Bad(f'解锁要写 --why 说明是用户让解的（锁多半是用户在剪辑页上锁的），比如 cut track {name} unlock {a.what} --why 用户说可以改字幕了。没问过用户就先问。')

    def plan(doc):
        t = ops.track_of(doc, a.what)
        clips = [c for c in t.get('clips') or [] if isinstance(c, dict)]
        span = f'{len(clips)} 段（{ops.sec(min(c["start"] for c in clips))} 到 {ops.sec(max(c["start"] + c["duration"] for c in clips))} 秒）' if clips else '0 段（空轨）'
        if bool(t.get('locked')) == on:
            return dict(what='', unchanged=True, say=lambda d: f'{ops.label(t)} 本来就{"锁着" if on else "没锁"}，没有改。上面有 {span}。')

        def apply(d):
            tr = ops.track_of(d, t['id'])
            tr['locked'] = on
            if on:   # 记下是哪位成员锁的，改它被拒时说对是谁锁的（剪辑页上点锁、存盘时会去掉这一项，那就当用户锁的）
                tr['locked_by'] = str((me or {}).get('title') or (me or {}).get('seat') or '成员')[:40]
            else:
                tr.pop('locked_by', None)

        def say(d):
            if on:
                return (f'{ops.label(t)} 锁住了：上面 {span}现在 cut 命令都改不了（改会被拒），联动删除、主轨磁吸也不带它挪；剪辑页上这条轨同样改不了。'
                        f'要解开先问用户，用户同意了再写 cut track {name} unlock {t["id"]} --why 后面写用户的原话。' + ops.rev(d))
            return f'{ops.label(t)} 解开了：上面 {span}又能改了，联动删除、磁吸也会带它挪。' + ops.rev(d)
        ops.guard(work, name, me, [t['id']], a.force)   # 别的成员这一轮正在用这条轨：不替它锁、解，和改它上面的片段一样拒
        # 不把这条轨放进 tracks：锁着的轨 step 会整步拒绝，解锁这一下要能做
        return dict(what=('锁住' if on else '解开') + ops.lane(t), track=t['id'], tracks=[], apply=apply, say=say)
    return ops.step(work, me, name, 'track', plan, a.why, a.force)


def cuts(doc):
    """和剪辑页 model.js 的 cuts 一样：0 加上每条轨每段的头尾（不管隐藏），去重排好。"""
    s = {0.0}
    for t in doc.get('tracks') or []:
        for c in t.get('clips') or []:
            if isinstance(c, dict):
                s.add(round(float(c.get('start') or 0), 6))
                s.add(round(float(c.get('start') or 0) + float(c.get('duration') or 0), 6))
    return sorted(s)


def timecode(t, fps):
    """和剪辑页 model.js 的 timecode 一样：时:分:秒:帧。"""
    f, fr = max(0, round(t * fps)), max(1, round(fps))
    s = f // fr
    return f'{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{f % fr:02d}'


def cmd_seek(work, me, argv):
    """cut seek 集名 秒|第几帧f|start|end|next|prev [--from 秒] [--frames ±N]：剪辑页上挪播放头、逐帧、跳切点的那几下。
    回这一帧的时间码、全片第几帧，从上到下这一帧有哪些片段（画面读素材第几秒、字是哪句、声音多大），离前后切点几帧；
    再在剪辑页的动态里留一条，用户点它播放头就跳到这一帧。时间线不改。"""
    from . import live, reply_measure as R
    p = ops.parser('seek')
    p.add_argument('where')
    p.add_argument('--from', dest='base', default=None)
    p.add_argument('--frames', default='0')
    a = p.parse_args(argv)
    name, rel, path = ops.episode(work, a.episode)
    try:
        with live.Lock(work, name):
            doc = ops.load_doc(path, rel)
    except live.Busy:
        raise ops.Bad('这一集有人在改。等改完再定位。')
    fps = float((doc.get('canvas') or {}).get('fps') or 30)
    length = max((ops.tail(t) for t in doc['tracks']), default=0)
    if length <= 0:
        raise ops.Bad(f'这一集还没有片段。先用 cut add {name} 加一段。')
    last = max(0.0, round(length * fps - 1) / fps)   # 最后一帧开始的时刻
    try:
        step = int(str(a.frames).replace('帧', '').replace('f', '').replace('F', ''))
    except ValueError:
        raise ops.Bad('--frames 写整数帧数，往后 +1、往前 -5 这样。') from None
    w = str(a.where).strip().lower()
    base = ops.number(a.base, '--from') if a.base is not None else None
    edges = cuts(doc)
    if w in ('start', '开头', 'home'):
        t = 0.0
    elif w in ('end', '结尾'):
        t = last
    elif w in ('next', 'prev', '下一切点', '上一切点'):
        if base is None:
            raise ops.Bad(f'跳切点要写从哪儿跳：cut seek {name} {a.where} --from 秒。')
        fwd = w in ('next', '下一切点')
        hit = next((x for x in edges if x > base + 1e-3), None) if fwd else next((x for x in reversed(edges) if x < base - 1e-3), None)
        if hit is None:
            raise ops.Bad(f'第 {ops.sec(base)} 秒{"后面" if fwd else "前面"}没有切点了。全片切点：{"、".join(ops.sec(x) for x in edges[:20])} 秒。')
        t = hit
    elif ops.frame_count(w) is not None:
        t = ops.frame_count(w) / fps
    else:
        t = ops.number(a.where, '位置')
    t = round((t + step / fps) * fps) / fps
    if not -1e-9 <= t <= last + 1e-9:
        raise ops.Bad(f'这一集从第 0 帧到第 {round(last * fps)} 帧（0 到 {ops.sec(last)} 秒），第 {ops.sec(t)} 秒不在里面。')
    t = min(max(t, 0.0), last)
    total = round(length * fps)
    lines = [f'第 {ops.sec(t)} 秒，时间码 {timecode(t, fps)}，全片第 {round(t * fps)} 帧（从 0 数，共 {total} 帧，{ops.sec(fps)} 帧/秒）。']
    tracks = [tr for tr in doc['tracks'] if isinstance(tr, dict)]
    order = [tr for kind in ('text', 'video') for tr in reversed(tracks) if tr.get('kind') == kind] + [tr for tr in tracks if tr.get('kind') not in ('text', 'video')]   # 画面轨排在后面的盖在上面
    shown = []
    for tr in order:
        clips = [c for c in tr.get('clips') or [] if isinstance(c, dict) and c['start'] - 1e-6 <= t < c['start'] + c['duration'] - 1e-6]
        for c in clips:
            off = '（这条轨隐藏了）' if tr.get('hidden') or c.get('hidden') else '（这条轨静音了）' if tr.get('muted') and tr.get('kind') != 'text' else ''
            if tr.get('kind') == 'text':
                shown.append((tr, f'{tr["id"]} 的 {c["id"]}：「{str(c.get("text") or "")[:30]}」{off}'))
                continue
            if c.get('solid'):
                what = f'纯色 {c["solid"]}'
            else:
                at = R.source_time(doc, c, t)
                what = f'{c.get("media")}' + (f' 素材第 {at:.3f} 秒' if at is not None else '（图片）')
                src = R.media_path(work, c.get('media') or '') if at is not None and tr.get('kind') == 'video' else None
                g = ops.grid(src) if src else None
                if g and not g.get('vfr'):
                    what += f'（素材第 {ops.frame_of(g, at)} 帧）'
            if tr.get('kind') == 'audio' or (c.get('keys') or {}).get('volume') or c.get('volume') not in (None, 1, 1.0):
                what += f'，音量 ×{R.value_at(c, "volume", t):.2f}'
            shown.append((tr, f'{tr["id"]} 的 {c["id"]}：{what}{off}'))
    if shown:
        lines.append('这一帧从上到下：' + '；'.join(x for _, x in shown) + '。')
    else:
        lines.append('这一帧所有轨上都没有片段（黑场、没声音）。')
    prev = next((x for x in reversed(edges) if x < t - 1e-3), None)
    nxt = next((x for x in edges if x > t + 1e-3), None)
    near = []
    if prev is not None:
        near.append(f'上一个切点第 {ops.sec(prev)} 秒（往前 {round((t - prev) * fps)} 帧）')
    if nxt is not None:
        near.append(f'下一个切点第 {ops.sec(nxt)} 秒（往后 {round((nxt - t) * fps)} 帧）')
    if any(abs(x - t) < 1e-3 for x in edges):
        near.insert(0, '这一帧正好是切点')
    if near:
        lines.append('，'.join(near) + '。')
    first = shown[0][0]['id'] if shown else None
    try:
        with live.Lock(work, name):
            live.note(work, name, me if me.get('seat') else dict(me, seat='owner'), phase='done', op='note', at=t, track=first,
                      what=f'定位到 {timecode(t, fps)}')
        lines.append('剪辑页的动态里多了一条「定位到 ' + timecode(t, fps) + '」，用户点它播放头就跳到这一帧。时间线没改。')
    except live.Busy:
        lines.append('时间线没改。')
    return '\n'.join(lines), 0


ops.COMMANDS['seek'] = cmd_seek
ops.USAGE['seek'] = 'cut seek 集名 秒|第几帧f|start|end|next|prev [--from 秒] [--frames ±N]（定位播放头、逐帧、跳到上一个或下一个切点：回这一帧有什么、离切点几帧，剪辑页动态里留一条点了就跳过去）'
ops.EXAMPLE['seek'] = 'cut seek 第1集 next --from 12.5'
ops.USAGE['track'] += '；cut track 集名 lock|unlock 轨 [--why 为什么]（锁轨，和剪辑页轨头的锁一样；解锁要写 --why，先问过用户）'


# ---------- 吸附 ----------

SNAP_S = 0.2   # 剪辑页默认缩放（每秒 40 像素）下吸附范围是 8 像素，也就是 0.2 秒


def snap_points(doc, skip):
    """和剪辑页 model.js 的 snapPoints 一样（没有播放头）：0、别的片段的头尾、标记。[(秒, 说法)]"""
    out = [(0.0, '开头')]
    for t in doc.get('tracks') or []:
        for c in t.get('clips') or []:
            if isinstance(c, dict) and c.get('id') not in skip:
                s = float(c.get('start') or 0)
                out += [(s, f'{t.get("id")} 的 {c.get("id")} 开头'), (s + float(c.get('duration') or 0), f'{t.get("id")} 的 {c.get("id")} 结尾')]
    for m in doc.get('markers') or []:
        if isinstance(m, dict):
            out.append((float(m.get('t') or 0), f'标记「{m.get("label") or ""}」' if m.get('label') else '标记'))
    return out


def done(res):
    return res if isinstance(res, tuple) else (res, 0)


def snapping(op, run):
    """cut move / copy / add 带 --snap：照剪辑页拖片段时的吸附，把 --at 吸到 0.2 秒内最近的片段头尾或标记上（片段的头和尾都算），再照常做。"""
    def wrapped(work, me, argv, **kw):
        if '--snap' not in argv:
            return run(work, me, argv, **kw)
        argv = [y for x in argv if x != '--snap' for y in (x.split('=', 1) if x.startswith('--at=') else [x])]   # --at=3 也认
        at = next((n for n, x in enumerate(argv) if x == '--at'), None)
        if at is None or at + 1 >= len(argv) or argv[at + 1].lower() == 'end':
            raise ops.Bad(f'--snap 要和 --at 秒 一起用（照这个秒数找附近 {SNAP_S:g} 秒内的片段头尾、标记吸过去）。')
        name, rel, path = ops.episode(work, argv[0])
        doc = ops.load_doc(path, rel)
        fps = float((doc.get('canvas') or {}).get('fps') or 30)
        given = ops.frame_count(argv[at + 1])
        t = given / fps if given is not None else ops.number(argv[at + 1], '--at')
        heads = []
        for x in argv[1:]:
            if x.startswith('--') or '=' in x:
                break
            heads.append(x)
        if op == 'add':
            skip, extra = set(), 0.0
            if '--dur' in argv and argv.index('--dur') + 1 < len(argv):
                d = argv[argv.index('--dur') + 1]
                extra = ops.frame_count(d) / fps if ops.frame_count(d) is not None else ops.number(d, '--dur')
        else:
            skip = set(heads)
            first = next((c for tr in doc['tracks'] for c in tr.get('clips') or [] if isinstance(c, dict) and c.get('id') in heads[:1]), None)
            extra = float(first.get('duration') or 0) if first else 0.0
        best = None
        for p, what in snap_points(doc, skip):
            for edge, shift in (('开头', 0.0), ('结尾', extra)):
                if edge == '结尾' and not extra:
                    continue
                d = abs(t + shift - p)
                if d < SNAP_S and (best is None or d < best[0] - 1e-9):
                    best = (d, p - shift, what, edge)
        if best is None:
            text, code = done(run(work, me, argv, **kw))
            return text + f'\n吸附：第 {ops.sec(t)} 秒附近 {SNAP_S:g} 秒内没有片段头尾或标记，照写的放。', code
        _, new, what, edge = best
        argv[at + 1] = f'{new:.6f}'.rstrip('0').rstrip('.') or '0'
        text, code = done(run(work, me, argv, **kw))
        if code == 0:
            text += f'\n吸附：--at {ops.sec(t)} 吸到了 {ops.sec(new)} 秒，这段的{edge}正好对上 {what}（第 {ops.sec(new + (extra if edge == "结尾" else 0))} 秒，挪了 {round(abs(new - t) * fps)} 帧）。'
        return text, code
    return wrapped


for _op in ('move', 'copy', 'add'):
    ops.COMMANDS[_op] = snapping(_op, ops.COMMANDS[_op])
    ops.USAGE[_op] += f' 加 --snap：--at 吸到附近 {SNAP_S:g} 秒内的片段头尾或标记上，和剪辑页拖动时的吸附一样。'


# ---------- 快捷键 ----------

SAME = {   # 剪辑页快捷键的编号 → AI 做同一件事敲的命令
    'split': 'cut split', 'left': 'cut trim --head', 'right': 'cut trim --tail', 'del': 'cut rm', 'ripple': 'cut rm --ripple',
    'dissolve': 'cut transition', 'attributes': 'cut paste', 'find': 'cut find', 'prevKey': 'cut keys 集名 prev 秒 片段',
    'nextKey': 'cut keys 集名 next 秒 片段', 'play': 'cut play', 'reverse': 'cut play --rate -1', 'pause': '（不用：命令不占着播放）',
    'forward': 'cut play --rate 2', 'in': 'cut play --from', 'out': 'cut play --to', 'loop': 'cut play --loop', 'clear': '（不用：每次 cut play 自己写范围）',
    'prev': 'cut seek 集名 秒 --frames -1', 'next': 'cut seek 集名 秒 --frames 1', 'back5': 'cut seek 集名 秒 --frames -5', 'ahead5': 'cut seek 集名 秒 --frames 5',
    'prevCut': 'cut seek 集名 prev --from 秒', 'nextCut': 'cut seek 集名 next --from 秒', 'start': 'cut seek 集名 start', 'end': 'cut seek 集名 end',
    'full': 'cut preview full', 'undo': 'cut undo', 'redo': 'cut undo --redo', 'copy': 'cut copy', 'cut': 'cut copy --cut',
    'paste': 'cut copy --at', 'all': '（不用：命令一次写多个编号）', 'group': 'cut group', 'ungroup': 'cut ungroup', 'snap': '加 --snap',
    'magnet': '加 --magnet', 'mark': 'cut mark add', 'zoomIn': 'cut zoom 集名 起 止', 'zoomOut': 'cut zoom 集名 起 止',
    'fit': 'cut zoom 集名 all', 'export': 'cut export 集名 --name 成片名', 'help': 'cut help',
}


def shortcut_rows():
    """读剪辑页的 shell/cut/shortcuts.js（和界面同一份），回 [(分组, 编号, 做什么, 默认键)]；读不到回 []。"""
    import re
    from pathlib import Path
    path = Path(__file__).resolve().parents[2] / 'shell' / 'cut' / 'shortcuts.js'
    try:
        text = path.read_text(encoding='utf-8')
    except OSError:
        return []
    out, group = [], ''
    for m in re.finditer(r"\[\s*'([^'\[\]]+)'\s*,\s*\[|\['(\w+)','([^']*)','([^']*)'", text.split('const rows=')[0]):
        if m[1]:
            group = m[1]
        else:
            out.append((group, m[2], m[3], m[4]))
    return out


def cmd_shortcuts(work, me, argv):
    """cut shortcuts [关键词]：剪辑页的快捷键和 AI 做同一件事的命令。剪辑页开着时列用户现在用的键，没开着列默认键。
    cut shortcuts --use pr|默认 [--yes]：一下换成整套 Pr 键位或换回默认。"""
    rows = shortcut_rows()
    if not rows:
        raise ops.Bad('读不到剪辑页的快捷键表（shell/cut/shortcuts.js）。')
    if any(x == '--use' or x.startswith('--use=') for x in argv):
        return use_preset(work, rows, list(argv))
    from . import preview_cmd as P
    now = ((P.state_now(work) or {}).get('keys') or {})
    if now.get('changed'):
        rows = [(g, k, w, now['changed'].get(k, d)) for g, k, w, d in rows]
    want = ' '.join(argv).strip().lower()
    hits = [r for r in rows if not want or want in (r[2] + r[3] + r[1]).lower() or want in SAME.get(r[1], '').lower()]
    if not hits:
        raise ops.Bad(f'快捷键里没有「{want}」。不带关键词写 cut shortcuts 看全部 {len(rows)} 个。')
    if now:
        lines = [f'剪辑页快捷键 {len(hits)} 个（共 {len(rows)} 个；剪辑页开着，这是用户这台电脑上现在用的键，是{PRESET_SAID.get(now.get("preset"), "不知道哪一套")}）：']
    else:
        lines = [f'剪辑页快捷键 {len(hits)} 个（共 {len(rows)} 个；这是默认键，用户在剪辑页改过的键存在他这台电脑的浏览器里，剪辑页开着时这里才看得到）：']
    group = None
    for g, key, what, keys in hits:
        if g != group:
            lines.append(f'【{g}】')
            group = g
        lines.append(f'{what}：{keys}　→ AI 用 {SAME.get(key, "（没有对应命令）")}')
    return '\n'.join(lines), 0


ops.COMMANDS['shortcuts'] = cmd_shortcuts
if sys.platform == 'darwin':   # 键名存的、列的都写 Ctrl、Alt，苹果键盘上按的是另外两个（shell/cut/shortcuts.js 显示给用户的是 ⌘、⌥）
    def mac_shortcuts(work, me, argv):
        text, code = cmd_shortcuts(work, me, argv)
        return text + ('\n这台是苹果电脑：上面写的 Ctrl 按 Command（⌘），Alt 按 Option（⌥），跟用户说的时候照这样写。' if re.search(r'Ctrl|Alt', text) else ''), code
    ops.COMMANDS['shortcuts'] = mac_shortcuts
ops.USAGE['shortcuts'] = 'cut shortcuts [关键词]（剪辑页的快捷键和 AI 做同一件事的命令；用户问「怎么按」时查）；cut shortcuts --use pr|默认 [--yes]（把用户剪辑页的快捷键一下换成 Premiere Pro 的键位，或换回默认；剪辑页要开着）'
ops.EXAMPLE['shortcuts'] = 'cut shortcuts 分割'


# ---------- 时间线缩放 ----------

def zoom_range(work, name, rel, path, words):
    """cut zoom 的范围：(起, 止, 说的是什么)。words 是集名后面写的：两个秒数（或帧号 120f）、一个或几个片段编号、all。
    只读不改，和 cut show 一样不拿这一集的锁：别的命令正在改这一集时也能缩"""
    doc = ops.load_doc(path, rel)
    fps = float((doc.get('canvas') or {}).get('fps') or 30)
    length = max((ops.tail(t) for t in doc['tracks']), default=0)
    if length <= 0:
        raise ops.Bad(f'这一集还没有片段，没什么可缩放的。先用 cut add {name} 加一段。')
    if [w.lower() for w in words] in (['all'], ['fit'], ['全部'], ['整集']):
        return 0.0, length, '整集'
    clips = {c['id']: c for t in doc['tracks'] for c in t.get('clips') or [] if isinstance(c, dict) and c.get('id')}
    if all(w in clips for w in words):
        a = min(clips[w]['start'] for w in words)
        b = max(clips[w]['start'] + clips[w]['duration'] for w in words)
        return a, b, '、'.join(words)
    if len(words) == 2 and all(ops.frame_count(w) is not None or _is_number(w) for w in words):   # 两个都是数（或帧号）才当起止；别的落到下面说清楚
        def at(w):
            f = ops.frame_count(w)
            return f / fps if f is not None else ops.number(w, '缩放的起止')
        a, b = at(words[0]), at(words[1])
        if b <= a:
            raise ops.Bad(f'起点要比终点早：你写的是第 {ops.sec(a)} 秒到第 {ops.sec(b)} 秒。比如 cut zoom {name} 12 20。')
        if b - a < 1 / fps - 1e-9:
            raise ops.Bad(f'这段不到一帧（{ops.sec(b - a)} 秒），缩不了。最短写一帧：{ops.sec(1 / fps)} 秒。')
        if a < -1e-9 or b > length + 1e-6:
            raise ops.Bad(f'这一集从 0 到 {ops.sec(length)} 秒，第 {ops.sec(a)} 到 {ops.sec(b)} 秒超出去了。')
        return max(0.0, a), min(b, length), ''   # 起止本来就是秒，回话不再重复一遍
    bad = [w for w in words if w not in clips and ops.frame_count(w) is None and not _is_number(w)]
    if bad and any(w.startswith('c_') for w in bad):
        raise ops.Bad(f'这一集没有片段 {"、".join(w for w in bad if w.startswith("c_"))}。用 cut show {name} 查编号。')
    raise ops.Bad(f'cut zoom 不认「{" ".join(words)}」。写法：cut zoom {name} 起 止（秒，或 120f 这样的帧号）、'
                  f'cut zoom {name} 片段编号…（缩到这几段）、cut zoom {name} all（整集）；只写集名是看剪辑页现在看得见哪一段。')


def _is_number(w):
    try:
        float(w)
        return True
    except ValueError:
        return False


def seen(z):
    """剪辑页报来的看得见的范围 → 一句话"""
    return (f'第 {ops.sec(round(z["from"], 2))} 到第 {ops.sec(round(z["to"], 2))} 秒（每秒 {ops.sec(round(z["pps"], 1))} 像素'
            + ('，整条收进一屏的样子' if z.get('whole') else '') + '）')


def cmd_zoom(work, me, argv):
    """cut zoom 集名 [起 止 | 片段… | all]：把用户剪辑页的时间线缩到这一段，铺满看得见的宽度。和用户在剪辑页上缩放时间线一样，不写进时间线。"""
    from . import preview_cmd as P
    p = ops.parser('zoom')
    p.add_argument('what', nargs='*')
    a = p.parse_args(argv)
    name, rel, path = ops.episode(work, a.episode)
    words = [w for w in a.what if w.strip()]
    s = P.state_now(work)
    looking = P.name_of((s or {}).get('file') or '')
    if not words:
        if s is None or not s.get('zoom'):
            return P.CLOSED + '看不到时间线现在缩在哪。' + P.REOPEN, 1
        if not looking:
            return '剪辑页开着，但还没打开哪一集。', 0
        if looking != name:
            return f'剪辑页开着，但在看「{looking}」，不是「{name}」。它的时间线现在看得见{seen(s["zoom"])}。', 0
        return f'剪辑页开着，在看「{name}」，时间线现在看得见{seen(s["zoom"])}。', 0
    if s is not None and looking != name:   # 先说开的不是这一集：比「这一集还没有片段」之类有用
        return ((f'剪辑页现在开的是「{looking}」，不是「{name}」，没缩放。' if looking else '剪辑页开着，但还没打开哪一集，没缩放。')
                + f'要缩「{name}」，先请用户在剪辑页上切到这一集再发；剪辑页不会自己换集，免得打断用户。'), 1
    lo, hi, what = zoom_range(work, name, rel, path, words)
    got, open_now = P.ask_page(work, {'zoom': {'file': rel, 'from': round(lo, 6), 'to': round(hi, 6)}})
    if got is None:
        if not open_now:
            return P.CLOSED + '没缩放。' + P.REOPEN + '缩放只改剪辑页上怎么看，时间线不变。', 1
        return f'剪辑页开着，但 {P.WAIT:g} 秒内没接到这条命令，没缩放。再发一次试试。', 1
    z, now_ep = got.get('zoom'), P.name_of(got.get('file') or '')
    if now_ep != name:
        return (f'剪辑页接到命令时已经换到「{now_ep}」了，没缩放。' if now_ep else '剪辑页接到命令时已经关了这一集，没缩放。'), 1
    if not z:
        return '剪辑页接到了命令，但没报时间线看得见哪一段（时间线还没画出来），没缩放。再发一次试试。', 1
    if z['from'] > lo + 0.02 or z['to'] < hi - 0.02:
        return f'剪辑页接到了命令，但没缩成：要看第 {ops.sec(lo)} 到 {ops.sec(hi)} 秒，现在看得见{seen(z)}。再发一次试试。', 1
    tight = z['pps'] >= 599 and (z['to'] - z['from']) > (hi - lo) * 1.2   # 放到了每秒 600 像素的上限还铺不满
    return (f'剪辑页的时间线缩到了 {what + "（" if what else ""}第 {ops.sec(round(lo, 3))} 到 {ops.sec(round(hi, 3))} 秒{"）" if what else ""}。现在看得见{seen(z)}。'
            + ('这段太短，放到最大也铺不满，放在中间。' if tight else '')
            + '只改剪辑页上怎么看，时间线没改；用户自己缩放、滚动照常。'), 0


ops.COMMANDS['zoom'] = cmd_zoom
ops.USAGE['zoom'] = 'cut zoom 集名 [起 止 | 片段编号… | all]（把用户剪辑页的时间线缩到这一段、铺满看得见的宽度；只写集名是看现在看得见哪一段。剪辑页要开着、在看这一集）'
ops.EXAMPLE['zoom'] = 'cut zoom 第1集 12 20'
ops.HOW['zoom'] = ('和用户在剪辑页上缩放时间线是同一件事，只改剪辑页上怎么看，时间线和出片都不变。跟用户说到某一段（「第 12 到 20 秒这里」「c_ab12 这一段」）时，'
                   '先发 cut zoom 让他的剪辑页正好看到这一段。起止写秒或 120f 这样的帧号；写片段编号就缩到这几段从头到尾；all 是整集。'
                   '剪辑页没开着、或者在看别的集时命令会说，不会替用户换集。回话给出现在看得见第几秒到第几秒；'
                   '用户正在播放时时间线会跟着播放头走，看得见的范围会变，要再看就再发一次 cut zoom 集名。')
ops.HOW_OF['zoom'] = 'zoom'


# ---------- 成套换快捷键 ----------

PRESETS = {'pr': 'pr', 'premiere': 'pr', 'premierepro': 'pr', '默认': 'default', 'default': 'default', '恢复默认': 'default'}
PRESET_SAID = {'pr': 'Pr 键位', 'default': '默认键位', 'custom': '用户自己改过的键位'}


def key_lines(rows, changed):
    """和默认不一样的键 → 「分割 Ctrl+B → Ctrl+K」"""
    what = {k: (w, d) for _, k, w, d in rows}
    return [f'{what[k][0]} {what[k][1]} → {v}' for k, v in changed.items() if k in what]


def preset_args(argv):
    """--use 的写法：--use pr、--use=pr、前后带 --yes、--why 为什么（或 --why=为什么）都认。回 (键位名, 有没有 --yes, 多写的词)"""
    args, force, name, i = [], False, None, 0
    while i < len(argv):
        x = argv[i]
        if x == '--yes':
            force = True
        elif x == '--why':
            i += 1
        elif x.startswith('--why='):
            pass
        elif x == '--use':
            name = argv[i + 1] if i + 1 < len(argv) else ''
            i += 1
        elif x.startswith('--use='):
            name = x[len('--use='):]
        else:
            args.append(x)
        i += 1
    return name, force, args


def refused(rows, k, want, name):
    """用户自己改过键、没说问过：拒绝的那句，列出他在哪一套上改了哪几个"""
    what = {key: w for _, key, w, _ in rows}
    own = [f'{what.get(i, i)} {a} → {b}' for i, (a, b) in (k.get('own') or {}).items()] or key_lines(rows, k.get('changed') or {})
    near = PRESET_SAID.get(k.get('near'), '默认键位')
    return (f'用户在{near}的基础上自己改过 {len(own)} 个快捷键（{"；".join(own[:6])}{"…" if len(own) > 6 else ""}），换成{PRESET_SAID[want]}会把这些盖掉，没换。'
            f'先问用户，同意了再发 cut shortcuts --use {name} --yes。')


def use_preset(work, rows, argv):
    from . import preview_cmd as P
    name, force, extra = preset_args(list(argv))
    if not name:
        raise ops.Bad('换整套快捷键写 cut shortcuts --use pr（换成 Premiere Pro 的键位）或 cut shortcuts --use 默认（换回来）。')
    if extra:   # cut shortcuts 分割 --use pr：查键和换整套不能一起写
        raise ops.Bad(f'换整套快捷键只写 cut shortcuts --use {name}，后面不跟关键词（多写了「{" ".join(extra)}」）。要查某个键另发 cut shortcuts {" ".join(extra)}。')
    want = PRESETS.get(name.strip().lower().replace(' ', ''))
    if not want:
        raise ops.Bad(f'没有「{name}」这套键位。能写：pr、默认。')
    s = P.state_now(work)
    k = (s or {}).get('keys')
    if k and k.get('preset') == want:
        return f'剪辑页的快捷键本来就是{PRESET_SAID[want]}，没有改。', 0
    if k and k.get('preset') == 'custom' and not force:
        return refused(rows, k, want, name), 1
    # 这里看的样子可能是旧的（剪辑页刚打开、用户刚点了保存）：带上 force，剪辑页换之前照它当时的样子再拦一次
    got, open_now = P.ask_page(work, {'keys': want, 'force': force})
    if got is None:
        if not open_now:
            return P.CLOSED + '没换成。快捷键存在用户这台电脑的剪辑页里，要剪辑页开着才换得了。' + P.REOPEN, 1
        return f'剪辑页开着，但 {P.WAIT:g} 秒内没接到这条命令，没换成。再发一次试试。', 1
    k = got.get('keys') or {}
    if k.get('preset') != want:
        said = str(k.get('said') or '').rstrip('。')
        if '自己改过' in said and k.get('preset') == 'custom':
            return refused(rows, k, want, name), 1
        busy = '用户正在快捷键窗口里改键' in said
        return (f'剪辑页接到了命令，但没换成{PRESET_SAID[want]}' + (f'：{said}' if said else '') + f'。现在是{PRESET_SAID.get(k.get("preset"), "不知道哪一套")}。'
                + ('换了会被用户在那个窗口里点的「保存」盖回去，等用户关了快捷键窗口再发。' if busy else '')), 1
    diff = key_lines(rows, k.get('changed') or {})
    if want == 'default':
        return f'剪辑页的快捷键换回了默认键位（{len(rows)} 个全是默认）。存在用户这台电脑上，不写进时间线。', 0
    return (f'剪辑页的快捷键换成了{PRESET_SAID[want]}：和默认不一样的 {len(diff)} 个是 {"；".join(diff)}。其余 {len(rows) - len(diff)} 个没动。'
            '马上生效，存在用户这台电脑上，换项目也还是这套；不写进时间线。要换回来发 cut shortcuts --use 默认。'), 0
ops.HOW['shortcuts'] = ('快捷键存在用户这台电脑的剪辑页里，不写进时间线。剪辑页开着时 cut shortcuts 列的是他现在用的键。'
                        '用户说「我习惯 Pr」「换成 Premiere 的快捷键」时发 cut shortcuts --use pr，马上生效，回话列出换了哪几个键；换回来是 cut shortcuts --use 默认。'
                        '用户自己一个个改过键的，命令会拒绝并列出他改过的键，问过用户再加 --yes。')
ops.HOW_OF['shortcuts'] = 'shortcuts'
