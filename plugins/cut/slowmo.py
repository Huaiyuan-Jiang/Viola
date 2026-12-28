"""cut slowmo：播到某一秒突然放慢、拖几秒再恢复原速。成片跟着变长，后面的画面顺延（和定格一样，加 --linked 时挂在主轨后段的字幕、画面、声音跟着走）。
cut ramp 是等时长的曲线变速，成片长度不变，做不出「拖长」，要拖长用这一条。"""
from copy import deepcopy

from . import ops
from .ops import Bad, EPS, LONGEST, r6, sec

SLOWEST = 0.1   # 和 speed 的下限一样


def slow_at(doc, cid, at, length, rate, linked):
    """在时间线第 at 秒把片段放慢到 rate 倍、放 length 秒，再接回原速。回改好的 tracks、新的慢放片段编号和顺延了多少。"""
    if not all(ops.finite(v) for v in (at, length, rate)) or type(linked) is not bool:
        raise Bad(T['number'])
    if not 0 < rate < 1:
        raise Bad(T['rate'])
    if length < .04 or length > LONGEST:
        raise Bad(T['length'])
    tracks = deepcopy(doc['tracks'])
    tr, clip = ops.clip_of(dict(tracks=tracks), cid)
    ops.open_track(tr)
    if tr['kind'] not in ('video', 'audio') or clip.get('solid') or clip.get('freeze') or not clip.get('media'):
        raise Bad(T['kind'])
    if clip.get('reverse'):
        raise Bad(T['reverse'])
    if 'speed_curve' in clip:   # 曲线变速切出来的几段共用一条曲线的记号，从中间再切会把它拆乱
        raise Bad(T['curve'])
    speed = clip.get('speed', 1)
    if speed * rate < SLOWEST - EPS:
        raise Bad(T['slowest'].format(慢=sec(SLOWEST / speed)))
    start, dur = clip['start'], clip['duration']
    if not start - EPS <= at < start + dur - EPS:
        raise Bad(T['where'].format(起=sec(start),止=sec(start + dur)))
    u = max(0.0, r6(at - start))
    span = r6(length * rate)   # 原速时这一截在时间线上占多久
    if u + span > dur + EPS:
        raise Bad(T['short'].format(剩=sec(dur - u), 最长=sec((dur - u) / rate)))
    at, length = r6(start + u), r6(length)
    more = r6(length - span)
    tail = u + span >= dur - EPS   # 慢放到片段结尾：后面没有原速那一截，写在这段上的转场留给慢放这段
    mid = dict(ops.piece(clip, u, min(dur, u + span), tail), id=ops.new_id(dict(tracks=tracks)))
    mid.update(start=at, duration=length, speed=r6(speed * rate))
    if isinstance(mid.get('keys'), dict):   # 关键帧时间跟着拉长
        mid['keys'] = {k: [[r6(p[0] / rate), *p[1:]] for p in v] for k, v in mid['keys'].items()}
    for k in ('fade_in', 'fade_out', 'alpha_in', 'alpha_out'):   # 淡入淡出、渐显渐隐也跟着拉长，接缝处不跳
        if ops.finite(mid.get(k)) and mid[k] > 0:
            mid[k] = r6(mid[k] / rate)
    if isinstance(mid.get('effects'), list):   # 只糊其中几秒的模糊、马赛克也跟着拉长，不然慢放到一半就清楚了
        mid['effects'] = [dict(e, **{k: r6(e[k] / rate) for k in ('from', 'len') if ops.finite(e.get(k))}) if isinstance(e, dict) else e for e in mid['effects']]
    affected = {tr['id']}
    spans = [(max(at, c['start']), c['start'] + c['duration']) for c in tr['clips'] if c['start'] + c['duration'] > at + EPS]
    for t in tracks:   # 顺延：和定格同一套（只动这一刻以后开始的；别的轨只在 --linked、主轨、没锁、挂在后段画面上时动）
        if t is not tr and (not linked or not tr.get('main') or t.get('locked')):
            continue
        for c in t['clips']:
            if c is clip or c['start'] < at - EPS:
                continue
            if t is not tr and not any(a - EPS <= c['start'] < b - EPS for a, b in spans):
                continue
            c['start'] = r6(c['start'] + more)
            affected.add(t['id'])
    parts = [ops.piece(clip, 0, u, False)] if u > EPS else []
    parts.append(mid)
    if not tail:
        right = dict(ops.piece(clip, u + span, dur, True), id=ops.new_id(dict(tracks=tracks + [dict(clips=[mid])])))
        right['start'] = r6(at + length)
        parts.append(right)
    if u <= EPS:
        mid.pop('id')
        mid['id'] = clip['id']
    index = tr['clips'].index(clip)
    tr['clips'][index:index + 1] = parts
    for t in tracks:
        if t['id'] not in affected:
            continue
        last = 0
        for c in t['clips']:
            if c['start'] < last - EPS:
                raise Bad(T['overlap'].format(轨=ops.label(t)))
            last = c['start'] + c['duration']
            if last > LONGEST:
                raise Bad(T['long'])
    return dict(tracks=tracks, id=mid['id'], track=tr['id'], affected=sorted(affected), more=more, source=mid.get('in', 0),
                left=left_behind(doc, tracks, tr['id'], at) if tr['kind'] == 'video' else [])


def left_behind(doc, tracks, tid, at):
    """压在这条画面轨上面、到这一刻还没完，却没跟着变长、也没跟着往后挪的：[(轨, 片段, 原来的结尾)]。图片和纯色块排最前面，它们多半是拿来挡东西的。"""
    was = {c.get('id'): c['start'] for t in doc['tracks'] for c in t.get('clips') or []}
    i = next(n for n, t in enumerate(tracks) if t['id'] == tid)
    rows = [(t, c) for n, t in enumerate(tracks) if (n > i and t['kind'] == 'video' or t['kind'] == 'text') and not t.get('hidden')
            for c in t['clips'] if not c.get('hidden') and c['start'] + c['duration'] > at + EPS and abs(c['start'] - was.get(c['id'], c['start'])) <= EPS]
    return sorted(((t['id'], c['id'], c['start'] + c['duration'], blocks(c)) for t, c in rows), key=lambda r: (not r[3], r[2]))


def blocks(c):
    """图片、纯色块：常拿来挡脸、挡字的。"""
    return bool(c.get('solid')) or not c.get('text') and ops.media_kind(str(c.get('media') or '')) == 'image'


def left_words(name, left, more):
    front, rest = [r for r in left if r[3]], [r for r in left if not r[3]]
    out = ''
    if front:
        out += T['front'].format(段='、'.join(f'{t} 的 {c}（到第 {sec(e)} 秒）' for t, c, e, _ in front[:6]) + (f' 等 {len(front)} 段' if len(front) > 6 else ''),
                                 写法=f'cut trim "{name}" {front[0][1]} --tail -{sec(more)}')
    if rest:
        out += T['rest'].format(段='、'.join(f'{t} 的 {c}' for t, c, _, _ in rest[:6]) + (f' 等 {len(rest)} 段' if len(rest) > 6 else ''))
    return out


def cmd_slowmo(work, me, argv):
    p, rest, _ = ops.clip_args('slowmo', argv)
    p.add_argument('--at', required=True)
    p.add_argument('--dur', default='3')
    p.add_argument('--rate', default='0.2')
    p.add_argument('--linked', action='store_true')
    a = p.parse_args(rest)
    name, _, _ = ops.episode(work, a.episode)
    at, length, rate = ops.number(a.at, '--at'), ops.number(a.dur, '--dur'), ops.number(a.rate, '--rate')

    def plan(doc):
        result = slow_at(doc, a.clip, at, length, rate, a.linked)
        what = T['what'].format(秒=sec(at),长=sec(length), 倍=sec(rate))
        cid = result['id']

        def apply(d):
            d['tracks'] = result['tracks']
        return dict(what=what, track=result['track'], clip=a.clip, at=at, dur=length, tracks=result['affected'], new=cid, apply=apply,
                    say=lambda d: T['say'].format(做了=what, 段=cid, 素材秒=sec(result['source']), 多=sec(result['more']),
                                                   轨='、'.join(result['affected'])) + left_words(name, result['left'], result['more']) + ops.rev(d) + T['check'].format(集=name, 段=cid))
    return ops.step(work, me, name, 'slowmo', plan, a.why, a.force, near=dict(clip=a.clip, at=at))


# 用户和成员看得见的字
T = dict(
    number='--at、--dur、--rate 都要写数字。',
    rate='--rate 是放慢到原来的几倍，要大于 0、小于 1，比如 0.2 就是慢 5 倍。',
    length='慢放时长（--dur）至少要 0.04 秒。',
    kind='这段不能慢放，要选带素材的画面或声音片段（纯色、定格不行）。',
    reverse='倒放的片段不能慢放，先用 cut set 把 reverse 去掉再试。',
    curve='这段是 cut ramp 曲线变速切出来的，不能再慢放；想要中间很慢，用 cut ramp 换曲线重调（比如 bullet 子弹时间）；想让成片变长，先 cut undo 撤掉变速（只能撤自己刚做的那一步），再对原片段用 cut slowmo',
    slowest='这段本身带变速，再放慢会低于 0.1 倍，--rate 最小只能写 {慢}。',
    where='--at 要落在这个片段里，这段在第 {起} 秒到第 {止} 秒。',
    short='这段从 --at 往后只剩 {剩} 秒，按这个倍数最多拖 {最长} 秒，把 --dur 改小，或把 --rate 改小（放得更慢）再试。',
    overlap='放慢后 {轨} 上的片段会重叠，没改动，先不加 --linked 再试。',
    long='放慢后时间线太长，没改动。',
    what='第 {秒} 秒起放慢到 {倍} 倍、拖 {长} 秒',
    say='{做了}，再接回原速。慢放的是 {段}（从素材第 {素材秒} 秒起）。成片多了 {多} 秒，后面已顺延，动到的轨：{轨}。',
    front='注意：放慢后，上面盖着的 {段} 没变长也没后挪。要是挡脸、挡字的，底下会露出来，先看一遍这几秒；要多盖一会儿就拉长，比如 {写法}。',
    rest='还留在原来时刻的：{段}。',
    check='用 cut show "{集}" {段} 核对。',
)
ops.USAGE['slowmo'] = 'cut slowmo 集名 片段 --at 时间线第几秒 [--dur 慢放几秒] [--rate 放慢到几倍] [--linked] [--why 为什么]'
ops.EXAMPLE['slowmo'] = 'cut slowmo 第1集 c_ab12 --at 4 --dur 3 --linked'
ops.HOW['slowmo'] = '播到某一秒突然放慢，拖几秒再恢复原速，成片跟着变长，后面的片段往后顺延。默认放慢到 0.2 倍、拖 3 秒。加 --linked 时，挂在主轨后段的字幕、画面和声音一起往后移。例：cut slowmo 第1集 c_ab12 --at 4 --dur 3 --rate 0.2 --linked'
ops.HOW_OF['slowmo'] = 'slowmo'
ops.OP_WORDS['slowmo'] = 'set'   # 没改成时实时记录写「改片段设置」，不出 〔op.slowmo〕
ops.HOW['ramp'] += '想在某一秒突然放慢、拖几秒再恢复，让成片跟着变长，用 cut slowmo（cut ramp 不改成片总长）。'
COMMANDS = dict(slowmo=cmd_slowmo)
