"""双语字幕：两份字幕按时间配成上下两行，放在两条文字轨上，每一行都是普通文字片段，放完还能一句句改字、改色、挪。

cut bilingual 集名 上行.srt 下行.srt [--track 上行轨] [--track2 下行轨] [--size2 下行字号] [--offset 秒] [--offset2 秒] [键=值 …]
- --offset 两份一起挪，--offset2 只挪下行那份（两份字幕整体差了几秒时用）。
- 配对：两句在时间上重叠的部分占较短那句的一半以上就算一对，一句只配一次；配不上的列出来，不放。
- 摆法：下行放在字幕常用的高度（横屏 y=-0.8，竖屏照 cut subs 的默认），上行照两行实际排出来的字块，贴在下行上面留一点缝。
  每一对单独算（上行折成两行时会往上让），回话报实测的两行间距、离画布下边多少、有没有出画。
"""
from . import ops, reply_measure as R

GAP = 0.012   # 两行字块之间留画布高的这么多
SECOND = '字幕（第二行）'


def pair(top, low):
    """[(上行序号, 下行序号)] 和两边没配上的序号。两句重叠的时间占较短那句一半以上才算一对，一句只用一次，先配重叠最多的。"""
    # 两份文件已各自核对过内部重叠。保留原句号，让平手时的排序与旧规则一致。
    cands, first = [], 0
    ordered = sorted(enumerate(low), key=lambda item: item[1][0])
    for i, (s1, e1, _) in sorted(enumerate(top), key=lambda item: item[1][0]):
        while first < len(ordered) and ordered[first][1][1] <= s1:
            first += 1
        for k in range(first, len(ordered)):
            j, (s2, e2, _) = ordered[k]
            if s2 >= e1:
                break
            both = min(e1, e2) - max(s1, s2)
            short = min(e1 - s1, e2 - s2)
            if short > 0 and both >= 0.5 * short:
                cands.append((-both, i, j))
    used_i, used_j, out = set(), set(), []
    for _, i, j in sorted(cands):
        if i not in used_i and j not in used_j:
            used_i.add(i)
            used_j.add(j)
            out.append((i, j))
    out.sort()
    return out, [i for i in range(len(top)) if i not in used_i], [j for j in range(len(low)) if j not in used_j]


def y_of(cy, H):
    return (H / 2 - cy) / (H / 2)


def cmd_bilingual(work, me, argv):
    rest, sets = ops.split_sets(ops.loosen(argv))
    p = ops.parser('bilingual')
    p.add_argument('top')
    p.add_argument('low')
    p.add_argument('--track', default='')
    p.add_argument('--track2', default='')
    p.add_argument('--size2', default='')
    p.add_argument('--offset', default='0')
    p.add_argument('--offset2', default='0')
    a = p.parse_args(rest)
    name, rel, path = ops.episode(work, a.episode)
    if any(k in ('y', 'text') for k, _ in sets):
        raise ops.Bad('双语字幕的上下位置由软件按两行实际排出来的大小摆，text 来自两份字幕文件，这两项不写；放好以后要挪用 cut set 改某一句的 y。')
    files = []
    for given, extra in ((a.top, 0), (a.low, ops.number(a.offset2, '--offset2'))):
        frel, text = ops.small_text(work, given, {'.srt', '.vtt'}, '字幕文件')
        lines, _, _, _ = ops.subtitle_range(text, frel, repr(ops.number(a.offset, '--offset') + extra), '1', None)
        files.append((frel, lines))
    (top_rel, top), (low_rel, low) = files
    pairs, lone_top, lone_low = pair(top, low)
    if not pairs:
        raise ops.Bad(f'{top_rel} 和 {low_rel} 一对也没配上（两句在时间上重叠要占较短那句的一半以上）。两份要是同一段话，多半是下行那份整体错开了：用 --offset2 秒只挪下行（比如 --offset2 -1.5 往前挪一秒半）；--offset 是两份一起挪。')

    def plan(doc):
        W, H, _ = R.canvas_of(doc)
        t1 = ops.track_of(doc, a.track) if a.track else ops.first(doc, 'text')
        if t1 is None or t1.get('kind') != 'text':
            raise ops.Bad(f'上行要放在文字轨上。{"这一集没有文字轨，先 cut track " + name + " add text 加一条" if t1 is None else ops.label(t1) + " 不是文字轨"}。')
        made = None
        if a.track2:
            t2 = ops.track_of(doc, a.track2)
            if t2.get('kind') != 'text' or t2 is t1:
                raise ops.Bad(f'--track2 要写另一条文字轨（{ops.label(t2)} 不行）。不写就新建一条「{SECOND}」。')
        else:   # 上一次放过留下的「字幕（第二行）」轨接着用，不再新建一条空着
            t2 = next((t for t in doc['tracks'] if t.get('kind') == 'text' and t.get('name') == SECOND and t is not t1), None)
            if t2 is None:
                t2 = made = ops.track_edit(doc, 'add', 'text', SECOND)
        look = ops.subs_look(sets, doc)
        probe = ops.apply_sets('text', dict(id='x', start=0, duration=1, text='x'), look)   # 写错的样式（size=abc 这类）先在这里照 cut set 的说法拒绝
        base_y = float(probe.get('y', -0.8))
        size1 = float(probe.get('size', 8))
        size2 = ops.number(a.size2, '--size2') if a.size2 else max(1.0, round(size1 * 0.72, 2))
        if not 1 <= size2 <= 200:
            raise ops.Bad('--size2 写 1 到 200 之间的字号（上行默认 8，下行默认是上行的 0.72 倍）。')
        ups, downs, rows = [], [], []
        allocate = ops.reserve_ids(doc)
        pairs.sort(key=lambda ij: min(top[ij[0]][0], low[ij[1]][0]))
        spans = [(min(top[i][0], low[j][0]), max(top[i][1], low[j][1])) for i, j in pairs]
        spans = [(s, min(e, spans[n + 1][0]) if n + 1 < len(spans) else e) for n, (s, e) in enumerate(spans)]   # 两份时间略有出入：一对从早的那句出到晚的那句收，但不压到下一对
        for (i, j), (s, e) in zip(pairs, spans):
            ids = [allocate('c_'), allocate('c_')]
            down = ops.apply_sets('text', dict(id=ids[1], start=s, duration=ops.r6(e - s), text=low[j][2]), look + [('size', f'{size2:g}'), ('y', f'{base_y:g}')])
            box2, rows2 = R.text_box(doc, down, s)
            up = ops.apply_sets('text', dict(id=ids[0], start=s, duration=ops.r6(e - s), text=top[i][2]), look)
            box1, rows1 = R.text_box(doc, dict(up, y=0), s)
            half = (box1[3] - box1[1]) / 2
            up['y'] = round(y_of(box2[1] - GAP * H - half, H), 4)
            box1, _ = R.text_box(doc, up, s)
            ups.append(up)
            downs.append(down)
            rows.append((box1, box2, rows1, rows2))
        for tt, clips in ((t1, ups), (t2, downs)):
            old = sorted(tt['clips'], key=lambda c: c['start'])
            k = 0
            for n, c in enumerate(clips):
                start, end = c['start'], c['start'] + c['duration']
                if not 0 <= start < end <= ops.LONGEST:
                    raise ops.Bad('双语字幕的起止时间不对，一对也没放。')
                while k < len(old) and old[k]['start'] + old[k]['duration'] - ops.EPS <= start:
                    k += 1
                if k < len(old) and old[k]['start'] < end - ops.EPS:
                    raise ops.Bad(f'{ops.label(tt)} 上 {ops.sec(start)} 到 {ops.sec(end)} 秒已经有 {old[k]["id"]}，一对也没放。'
                                  '要重放先清掉原来的（cut rm 那几段，或者 cut track 加两条新文字轨再用 --track、--track2 指过去）；字幕要往后挪就加 --offset 秒。')
                if n and clips[n - 1]['start'] + clips[n - 1]['duration'] - ops.EPS > start:
                    raise ops.Bad(f'两份字幕里有几句时间互相重叠（{ops.sec(start)} 秒附近），先把字幕文件的时间理顺再放。')

        def apply(d):
            if made is not None:
                d['tracks'].append(made)
            for tt, clips in ((t1, ups), (t2, downs)):
                target = ops.track_of(d, tt['id'])
                target['clips'] = sorted(target['clips'] + clips, key=lambda c: c['start'])

        def say(d):
            gaps = [b2[1] - b1[3] for b1, b2, _, _ in rows]
            lowest = min(H - b2[3] for _, b2, _, _ in rows)
            highest = min(b1[1] for b1, _, _, _ in rows)
            out = [R.outside(b, W, H) for b1, b2, _, _ in rows for b in (b1, b2)]
            out_n = sum(1 for o in out if o)
            wrapped = sum(1 for _, _, r1, r2 in rows if r1 > 1 or r2 > 1)
            lines = [f'放好了 {len(pairs)} 对双语字幕，整件事算一版：上行在 {ops.label(t1)}（{ups[0]["id"]} 到 {ups[-1]["id"]}），'
                     f'下行在 {ops.label(ops.track_of(d, t2["id"]))}（{downs[0]["id"]} 到 {downs[-1]["id"]}，字号 {size2:g}），'
                     f'{ops.sec(ups[0]["start"])} 到 {ops.sec(max(c["start"] + c["duration"] for c in ups))} 秒。现在是第 {d["revision"]} 版。',
                     f'核对（按画布 {R.px(W)}×{R.px(H)} 和字宽算，和剪辑页、导出同一套排法）：两行字块之间 {R.px(min(gaps))}'
                     + (f' 到 {R.px(max(gaps))}' if R.px(max(gaps)) != R.px(min(gaps)) else '') + ' 像素，'
                     f'上行最高到第 {R.px(highest)} 像素，下行最低离画布下边 {R.px(lowest)} 像素，'
                     + (f'有 {out_n} 处出画：用 cut set 把那一句的 size 改小。' if out_n else '两行都没出画。')
                     + (f'有 {wrapped} 对折成了两行以上（上行已经往上让开）。' if wrapped else '')]
            if lone_top or lone_low:
                miss = [f'{top_rel} 第 {i + 1} 句「{top[i][2][:16]}」' for i in lone_top[:5]] + [f'{low_rel} 第 {j + 1} 句「{low[j][2][:16]}」' for j in lone_low[:5]]
                more = len(lone_top) + len(lone_low) - len(miss)
                lines.append(f'没配上、没放的 {len(lone_top) + len(lone_low)} 句：' + '；'.join(miss) + (f'；还有 {more} 句' if more > 0 else '')
                             + '。要放就改好时间再导，或者 cut text 单放。')
            lines.append('每一行都是普通文字片段：改字、改色用 cut set 片段 text=… color=…；挪一对就给这两个编号各 cut set 一次 y，上下差照现在的留着。')
            return '\n'.join(lines)
        return dict(what=f'放了 {len(pairs)} 对双语字幕', track=t1['id'], at=ups[0]['start'], tracks=[t1['id']] + ([t2['id']] if made is None else []),
                    new=ups[0]['id'], apply=apply, say=say)
    return ops.step(work, me, name, 'subs', plan, a.why, a.force, gap=0)


ops.COMMANDS['bilingual'] = cmd_bilingual
ops.USAGE['bilingual'] = ('cut bilingual 集名 上行.srt 下行.srt [--track 上行轨] [--track2 下行轨] [--size2 下行字号] [--offset 两份一起挪的秒数] [--offset2 只挪下行的秒数] [键=值 …]'
                          '（双语字幕：两份字幕按时间配成上下两行，放成两条轨上的普通文字片段，放完能一句句改；配不上的列出来）')
ops.EXAMPLE['bilingual'] = 'cut bilingual 第1集 字幕/中文.srt 字幕/英文.srt'
