"""cut motion 集名 --from 秒 --to 秒：这几秒里的画面轨当一整幅画面一起推近（或拉远）。

实拍上叠了三维、动画、贴图这些层时，一层层各推各的会错位：叠加层的中心不在画布中心，光放大不挪，它就离开了实拍上该在的地方。
这里把每一层都照「绕画布上同一个点放大 k 倍」换算：大小乘 k，中心到那一点的距离也乘 k（x' = 中心 + (x − 中心) × k，y 同样）。
k 从 1 缓入缓出走到 --zoom（pull 反过来），每一层用同一条曲线：片段只占这几秒的一截时，关键帧只取曲线的那一截（p0、p1），
本来就有位置、大小关键帧的层（跟踪写进来的）在这几秒里按固定间隔取点换算，之前的不动、之后的照推完的倍数换算，曲线照留。
不写 --track、--clips 时推这几秒里所有画面轨（文字轨不动，锁着的轨点名）；--track v1,v2 只推这几条轨，--clips 编号,编号 只推这几段
（anim put 写编辑清单时用 --clips @1,@2 只推它自己放的实拍和叠加层，角标、水印这类别的层不跟着动）。
片段伸出这几秒的部分停在推完（或推之前）的大小，回话里点名，免得和别的层对不上没人知道。"""
from . import ops as o

PROPS = ('scale', 'x', 'y')
STEP = 0.1        # 有自己关键帧的层，在推的这几秒里至少每隔多少秒取一个点
MAX_POINTS = 60   # 窗口再长，每样属性也最多取这么多个点
OVERLAP = 1e-3    # 和这几秒重叠不到这么多（帧取整、变速留下的零头）的片段不算在里面
STYLES = {'push': '慢推', 'pull': '慢拉'}


def center(text):
    raw = str(text or '').replace('，', ',').replace(' ', '')
    try:
        x, y = (float(v) for v in raw.split(','))
    except ValueError:
        raise o.Bad(f'--center 写画布上的一点「x,y」，和片段的 x、y 一样：0,0 是画面正中，右、上为正，1 是半个画布；'
                    f'负数写成 --center=-0.3,0.2。你写的是 {text!r}。') from None
    if not (-1 <= x <= 1 and -1 <= y <= 1):
        raise o.Bad('--center 的 x、y 各在 -1 到 1 之间（画布以内）。')
    return x, y


def names(text):
    return {x.strip() for x in str(text or '').replace('，', ',').split(',') if x.strip()}


def plan(a, name):
    if a.frm in (None, '') or a.to in (None, ''):
        raise o.Bad('一起推近要写清从哪秒到哪秒：--from 秒 --to 秒（时间线上的秒），比如 cut motion 第1集 --from 0 --to 6 --zoom 1.08。')
    t0, t1 = o.number(a.frm, '--from'), o.number(a.to, '--to')
    if t0 < 0 or t1 - t0 < 0.1:
        raise o.Bad(f'--to 要比 --from 至少晚 0.1 秒，--from 不小于 0。你写的是 --from {a.frm} --to {a.to}。')
    style = a.style.strip().lower()
    style = 'push' if style == 'alternate' else style
    if style not in STYLES:
        raise o.Bad('几层一起推拉只认 --style push、pull（慢推、慢拉，默认慢推）；平移、一段段交替的写法不带 --from、--to。')
    if a.keep != 'center':
        raise o.Bad('几层一起推拉用 --center x,y 定推向哪一点，不认 --keep。')
    if a.every:
        raise o.Bad('--from --to 本来就连会动的视频一起推，不用写 --all。')
    zoom = o.number(a.zoom, '--zoom')
    if not 1.01 <= zoom <= 1.5:
        raise o.Bad('--zoom 写 1.01 到 1.5 之间的数：推到原来的多少倍，常用 1.05 到 1.1。')
    px, py = center(a.center)
    only_tracks, only_clips = names(a.track), names(a.clips)
    k0, k1 = (1.0, zoom) if style == 'push' else (zoom, 1.0)
    span = t1 - t0

    def share(t):
        return min(1.0, max(0.0, (t - t0) / span))

    def k(t):
        return k0 + (k1 - k0) * o.curve_e('in_out', share(t))

    def moved(prop, v, kv):
        if prop == 'scale':
            return v * kv
        p = px if prop == 'x' else py
        return p + (v - p) * kv

    def plain(c, prop):
        v = c.get(prop)
        return float(v) if v is not None else (1.0 if prop == 'scale' else 0.0)

    def static_keys(c, prop, base):
        cs, d = c['start'], c['duration']
        s, e = max(cs, t0), min(cs + d, t1)
        out = []
        if cs < t0 - o.EPS:
            out.append(o.kl(0, moved(prop, base, k0)))
        if o.r6(share(e)) - o.r6(share(s)) > o.EPS:
            out.append(o.kl(s - cs, moved(prop, base, k(s)), 'in_out', share(s), share(e)))
        else:   # 只碰到很小一截：短得记不下曲线，算没动过
            out.append(o.kl(s - cs, moved(prop, base, k(s))))
        out.append(o.kl(e - cs, moved(prop, base, k(e))))
        return out

    def keyed(c, prop, points):
        cs, d = c['start'], c['duration']
        l0, l1 = max(0.0, t0 - cs), min(d, t1 - cs)
        out = []
        if l0 > o.EPS:   # 推之前那一截：照 k0 换算（慢推时就是原样），曲线照留；末尾补在 l0 上的那个点由下面取点补上
            before = [o.kt(p) for p in o.keys_before(points, l0, prop)]
            if before and abs(before[-1][0] - l0) <= o.EPS:
                before = before[:-1]
            out += [o.kl(t, moved(prop, v, k0), cv, q0, q1) for t, v, cv, q0, q1 in before]
        after = [o.kt(p) for p in o.keys_after(points, l1, prop)] if l1 < d - o.EPS else []
        starts_at_l1 = bool(after) and abs(after[0][0]) <= o.EPS
        step = max(STEP, (l1 - l0) / MAX_POINTS)
        times = {l0, l1} | {o.kt(p)[0] for p in points if l0 < o.kt(p)[0] < l1}
        times |= {l0 + i * step for i in range(1, int((l1 - l0) / step) + 1) if l0 + i * step < l1 - o.EPS}
        for u in sorted(times):
            if starts_at_l1 and u >= l1 - o.EPS:
                break   # l1 上的点由推完以后那一截的第一个关键帧给（它带着往后的曲线）
            out.append(o.kl(u, moved(prop, o.interp(points, u, prop), k(cs + u))))
        out += [o.kl(t + l1, moved(prop, v, k1), cv, q0, q1) for t, v, cv, q0, q1 in after]   # 推完以后：照推完的倍数换算，曲线照留
        return out

    def build(doc):
        picked, locked, words = [], [], 0
        for t in doc.get('tracks') or []:
            near = [c for c in t.get('clips') or [] if isinstance(c, dict) and min(c['start'] + c['duration'], t1) - max(c['start'], t0) > OVERLAP]
            if only_clips:
                near = [c for c in near if c.get('id') in only_clips]
            if t.get('kind') == 'text':
                words += len(near)
                continue
            if t.get('kind') != 'video' or (only_tracks and t.get('id') not in only_tracks):
                continue
            near = [c for c in near if not c.get('adjust')]
            if not near:
                continue
            if t.get('locked'):
                locked.append(t)
                continue
            picked += [(t, c) for c in near]
        return picked, locked, words

    def plan_doc(doc):
        picked, locked, words = build(doc)
        if not picked:
            what = '、'.join(sorted(only_clips or only_tracks))
            raise o.Bad(f'从 {t0:g} 到 {t1:g} 秒没有画面片段可推' + (f'（只推 {what}）' if what else '')
                        + (f'（{"、".join(o.label(t) for t in locked)} 锁着）' if locked else '') + '。cut show 集名 看片段在哪几秒。')
        fresh = {}
        for t, c in picked:
            keys = dict(c.get('keys') or {})
            for prop in PROPS:
                points = None if a.replace else keys.get(prop)
                if points:
                    keys[prop] = keyed(c, prop, points)
                    continue
                base = plain(c, prop)
                if prop != 'scale' and abs(base - (px if prop == 'x' else py)) < o.EPS:
                    keys.pop(prop, None)   # 正好在推向的那一点上：不用挪
                    continue
                keys[prop] = static_keys(c, prop, base)
            fresh[c['id']] = o.apply_sets('video', c, [('keys', o.json.dumps(keys))])
        tracks = list(dict.fromkeys(t['id'] for t, _ in picked))
        outside = []   # 伸出这几秒的部分停在推完（慢拉时是推之前）的大小
        for _, c in picked:
            tail = c['start'] + c['duration'] - t1
            head = t0 - c['start']
            if style == 'push' and tail > OVERLAP:
                outside.append(f'{c["id"]} 在 {t1:g} 秒以后还有 {tail:g} 秒')
            elif style == 'pull' and head > OVERLAP:
                outside.append(f'{c["id"]} 在 {t0:g} 秒以前还有 {head:g} 秒')

        def apply(d2):
            for tid in tracks:
                tt = o.track_of(d2, tid)
                tt['clips'] = [fresh.get(x.get('id'), x) if isinstance(x, dict) else x for x in tt['clips']]

        def say(d2):
            notes = [f'从 {t0:g} 到 {t1:g} 秒，{"、".join(o.label(o.track_of(d2, tid)) for tid in tracks)} 上 {len(picked)} 段画面'
                     f'（{"、".join(c["id"] for _, c in picked)}）当一整幅画面一起{STYLES[style]}（{zoom:g} 倍，缓入缓出，推向 {px:g},{py:g}），这几秒里层和层不错位，算一版。']
            if outside:
                notes.append(f'{"；".join(outside)}，那一截一直停在{"推近后" if style == "push" else "放大"}的大小；'
                             '同一时刻别的层要是没跟着停，会对不上，要么把这几段剪到这几秒里，要么用 --clips 只推该一起动的几段。')
            if locked:
                notes.append(f'{"、".join(o.label(t) for t in locked)} 锁着，没推（要推先问用户解锁）。')
            if words:
                notes.append(f'文字轨上这几秒有 {words} 段字没跟着推（字幕、标题一般留在原地）。')
            notes.append('再运行一次会在这个基础上再推。--replace 会先去掉这几段原有的位置、大小关键帧（跟踪写进来的也去掉），'
                         '只给没跟踪过的层用：先 cut set 改好 x、y、scale，再带 --replace 重推。' + o.rev(d2))
            return ''.join(notes)
        first = picked[0][1]
        return dict(what=o.fill('op.set'), track=tracks[0], clip=first['id'], at=t0, dur=span,
                    tracks=tracks, apply=apply, say=say, affected=list(fresh))
    return plan_doc
