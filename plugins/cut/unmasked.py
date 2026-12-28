"""放上时间线的画面，会不会让打过码、去过水印、消除过的东西重新露出来。会就在回话第一句点名说清时间线第几秒、少了哪一件、怎么做才对。只提醒，不拦。

平常后期做新的一件（防抖、降噪、抠像……）会自动把前面的码带上（post 的 carry.py），补帧也会自己拿带着码的那份去烘（dressed）。这里管的是带不过来的：
以前做的、做完以后才打码的、位置对不上的，和直接放没遮过的原片。
只看项目里 后期/<编号>/活.json 和 .creator/来历/（从素材另外做出来的新文件，记着它是哪份素材的哪几秒）：一层层找到最底下那份原片，比这一段用到的那几秒。
按哪一件比，不按种类比：两张脸各打了一件码，换上其中一件，另一张脸照样露。拿遮过的成片接着做的、写明重做那件的、用户已经退回了那件的，都不多说一句。
"""
from pathlib import Path

from .masked import BROKEN, FROM, HIDES, HOME, _hides, _kind, _lost, _masks, _name, _note, _pieces, _remade, _roots, _sha, _spec, _unread, compared, dressed, note_from   # noqa: F401   认素材的那一半在 masked.py，别处照旧从这里取


def told(work, media, start, seconds):
    """media 从第 start 秒起用 seconds 秒，放上时间线会不会让遮过的东西露出来。不会回 None，会就回 dict(from, to 会露的是 media 的哪几秒, key 同一件事的记号, say(时间线哪几秒) 要说的话)。"""
    try:
        masks, dumb = _masks(work), _unread(work)
        if not masks and not dumb:
            return None
        name = _name(media)
        spec = _spec(work, name) if name else {}
        roots = _roots(work, media, start, start + seconds)
        skip = (spec.get('bared') or {}).get('names') or ()   # 写过原因不带的，做的时候已经说过
        rows = [(r, m) for r in roots for m in _lost(work, r, masks, skip) if r['chain'] or r['file'] != str(media) or not m['used'] or _remade(work, r, m)]   # 直接放原片的：点过「用」的那件，出片时软件会自己换上
        dumb = [x for x in dumb if any(x in (_note(work, r['file'], r['sha']).get('bared') or ()) for r in roots if not r['last'])]   # 切它的时候写了原因没带，看不出那件遮的是哪里
        if not rows:
            return dict({'from': start, 'to': start + seconds}, key=(name or str(media), *dumb), say=lambda when: f'先看这个：{when}，{_dumb(media, dumb)}') if dumb else None
        lost = list({m['name']: m for _, m in rows}.values())
        stale = {x for r in roots for x in r['stale']}   # 带着的是重做以前的那一份
        cuts = [r['made'][-1] for r, _ in rows if r['made']]   # 素材是另外做出来的新文件，做它的时候还没有这几处
        whole = sum(r['last'] for r in roots) > 1 or len({id(r) for r, _ in rows}) > 1 or not all(r['exact'] and m['root']['exact'] for r, m in rows)
        on = rows[0][0]
        k = 1.0 if whole else (on['hi'] - on['lo']) / seconds   # 补过帧的，原片走得比它慢
        a, b = (start, start + seconds) if whole else (start + (max(on['lo'], min(m['root']['lo'] for _, m in rows)) - on['lo']) / k,
                                                       start + (min(on['hi'], max(m['root']['hi'] for _, m in rows)) - on['lo']) / k)
        chain = list(dict.fromkeys(x for r in roots for x in r['chain']))
        old = [x for x in chain if any(x in m['has'] and x not in m['root']['chain'] for m in lost)]   # 画面里带着的是旧的那件，后来重做过
        gone = [m for m in lost if any(_remade(work, r, m) for r, _ in rows)]
        text = _apart(str(media), gone, [m for m in lost if m not in gone]) if gone else _beside(name, str(media), lost, cuts[0], both[0]) if (both := compared(work, cuts[0]) if cuts else None) else _words(name, str(media), spec, lost, old, chain, stale, cuts)
        if dumb:
            text = lambda when, text=text: f'{text(when)}另外，{_dumb(media, dumb)}'   # noqa: E731
    except BROKEN:
        return None
    return dict({'from': a, 'to': b}, key=(name or str(media), *sorted(m['name'] for m in lost)), say=text)


def _dumb(media, names):
    """切的时候写了原因没带、记录又读不出来的那几件：遮的是哪里看不出来，照实说。"""
    return (f'{media} 里没带 {"、".join(names)}，做的时候它的记录（活.json）读不出来，看不出遮的是哪里，那里遮住的东西可能露着。先看一遍这几秒。'
            '要遮着，就把那一件照原来的要求重做一遍，再照原来的命令重新切，--why 里写明已经重做成哪一件。用户说过不用遮，才照这样用。')


def _apart(media, lost, rest=()):
    """码打在另外做出来的那份文件上，那份后来用同一个名字重新做过。rest 是这几秒里别的没带着的。"""
    names, file = '、'.join(f'{m["name"]}（{m["kind"]}）' for m in lost), lost[0]['root']['file']
    back = '，'.join(dict.fromkeys(HIDES[m['kind']] for m in (*lost, *rest)))
    also = f'这几秒还做过 {"、".join(m["name"] for m in rest)}，也没有带着，要一起重新遮。' if rest else ''
    return lambda when: (f'先看这个：{when}，换上以后{back}。{names} 是打在以前那份 {file} 上的，{file} 后来重新做过，对不上了，现在这份里没有。{also}'
                         f'要遮着，就拿 {media} 当素材，照原来的要求把这几处重新遮一遍（不写 --redo），换上最后那件；已经重新遮过的，看一眼遮好了没有。都好了，再请用户在后期页把 {"、".join(m["name"] for m in lost)} 点退回。用户要是说不用遮，才照这样用。')


def _beside(name, media, lost, pair, film):
    """画面里有一份看处理前后的并排（gfx pair）：有一边是特意没遮的，照原来的命令重做还是那样。"""
    names = '、'.join(f'{m["name"]}（{m["kind"]}）' for m in lost)
    whole = f'{pair} 是' if media == pair else f'{name or media} 是从 {pair} 做出来的，那是'
    then = '换上它' if media == pair else '照原来的命令拿它再做一次，换上新做的'
    return lambda when: (f'先看这个：{when}，{whole}看处理前后的并排，有一边特意没遮，做过 {names} 的地方看得见。用户就是要这样比，照放。'
                         f'不想露出来，就用 gfx pair 两边都写 {film} 重做一份，{then}。')


def _words(name, media, spec, lost, old, chain, stale=(), cuts=()):
    names = '、'.join(f'{m["name"]}（{m["kind"]}）' for m in lost)
    films = '、'.join(f'{HOME}/{m["name"]}/成片.mp4' for m in lost)
    back = '，'.join(dict.fromkeys(HIDES[m['kind']] for m in lost))
    kind, hides = _kind(spec) or '这一件', _hides(spec)
    stop = '用户要是说不用遮，才照这样用。'
    if cuts and name:
        return lambda when: (f'先看这个：{when}，换上以后{back}。{name} 是拿 {cuts[0]} 做的，{cuts[0]} 又是从别的素材另外做出来的，这几秒做过 {names}，它没有带着。'
                             f'要遮着，就先把 {cuts[0]} 照原来的命令重新做一次，软件会自动带上，再把「{kind}」照原来的命令重做一次，换上新做的这份。{stop}')
    if name and all(m['name'] in stale for m in lost):
        first, no = lost[0]['name'], name.split('_')[0]
        how = f'就拿 {HOME}/{first}/成片.mp4 当素材，把 {name} 照原来的要求重做一次，加上 --redo {no}，' if hides else f'就把「{kind}」照原来的命令重做一次，加上 --redo {no}，软件会自动带上新的，'
        return lambda when: f'先看这个：{when}，{name} 里带着的 {names} 还是以前做的那一份，后来重做过。旧的没遮全的地方会露出来。要用新的，{how}再换上新做的这份。用户要是说就用旧的，才照这样用。'
    failed = set((spec.get('uncarried') or {}).get('names') or ())
    if name and old and all(set(old) & m['has'] for m in lost):
        how = (f'就直接换上 {films}。' if name in old and len(lost) == 1 else f'就把「{kind}」照原来的命令重做一次，软件会自动带上新的，再换上新做的这份。')
        return lambda when: f'先看这个：{when}，{"、".join(old)} 后来重做过，新的是 {"、".join(m["name"] for m in lost)}，{name} 用的却还是旧的那份，旧的没遮全的地方会露出来。要用新的，{how}用户要是说就用旧的，才照这样用。'
    if not name and chain or not name and not chain and any(m['root']['file'].casefold() != media.casefold() for m in lost):
        was = f'{media} 里带着的 {names} 还是以前做的那一份，后来重做过，旧的没遮全的地方会露出来。' if all(m['name'] in stale for m in lost) else f'{media} 是拿没遮过的画面另外做出来的，这几秒做过 {names}，它没有带着。'
        return lambda when: (f'先看这个：{when}，放上去以后{back}。{was}'
                             f'要遮着，就照原来的命令重做一次，软件会自动拿遮好的那份去做；带不过去的，拿 {films} 当素材做，再换上新做的这份。{stop}')
    if not name:
        return lambda when: (f'先看这个：{when}，放的是没遮过的原片，这几秒做过 {names}。请用户到后期页看过给它点「用这一版」，软件会自动换成遮好的；'
                             f'或者直接换上 {films}。没点也没换，出片时那里遮住的东西会露出来。用户不要它了，就请他在后期页点退回。')
    thin = [x for x in (spec.get('uncarried') or {}).get('short') or () if x in {m['name'] for m in lost}]
    if thin:   # 没做满的不带，重做满了才带得上
        how = f'先照原来的要求把 {"、".join(thin)} 重新做一次，命令里各自加上 {"、".join("--redo " + x.split("_")[0] for x in thin)}，再把「{kind}」照原来的命令重做一次，换上新做的这份。'
    elif failed & {m['name'] for m in lost}:   # 自动带的时候没带上，照原样重做还是带不上
        how = ('先从原片把这几处一次遮成一件，从头盖到尾，再照原来的命令重做一次抠像，换上新做的这份。' if media.lower().endswith('.mov')
               else f'拿 {HOME}/{name}/成片.mp4 当素材，把这几处从头到尾重新遮一遍，换上最后那件。')
    elif hides:
        nos = [m['name'].split('_')[0] for m in lost]   # 遮挡自己不带别的遮挡：接着这一件，把还差的那几处遮上
        how = (f'拿 {HOME}/{name}/成片.mp4 当素材，照原来的要求把 {"、".join(m["name"] for m in lost)} 那{"几" if len(lost) > 1 else "一"}处从头到尾再遮一次'
               + ('，一处接一处，后一处拿前一处的 成片.mp4 当素材' if len(lost) > 1 else '') + f'，命令里{"各自" if len(lost) > 1 else ""}加上 {"、".join("--redo " + x for x in nos)}，再换上最后那件。')
    else:
        how = f'就把「{kind}」照原来的命令重做一次，软件会自动带上，再换上新做的这份。'
    return lambda when: f'先看这个：{when}，换上以后{back}。这几秒做过 {names}，{name} 里没有带着，那里遮住的东西会露出来。要遮着，{how}{stop}'


def _when(spans):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 0.05:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    said = '、'.join(f'第 {a:.1f} 到 {b:.1f} 秒' if round(b, 1) > round(a, 1) else f'第 {a:.2f} 秒' for a, b in out[:6])
    return '时间线' + said + (f'等 {len(out)} 处' if len(out) > 6 else '')


def _clip(work, clip, fps=0.0):
    """这一段会露出来的：(told 的那份, 时间线从, 到)。"""
    speed, start, long = abs(float(clip.get('speed', 1) or 1)), float(clip.get('start', 0) or 0), float(clip['duration'])
    inn = float(clip.get('in', 0) or 0)
    use = max(1 / fps if fps else 0.04, 0.0) if clip.get('freeze') else long * speed   # 定格只停在一帧上：照这份素材一帧有多长算
    got = told(work, clip['media'], inn, use)
    if not got:
        return None
    a, b = (0.0, long) if clip.get('freeze') else ((got['from'] - inn) / speed, (got['to'] - inn) / speed)
    if clip.get('reverse'):
        a, b = long - b, long - a
    return got, start + max(0.0, a), start + min(long, b)


def _fps(doc, media):
    try:
        return float(((doc or {}).get('media') or {}).get(media, {}).get('fps') or 0)
    except BROKEN:
        return 0.0


def first(work, media, clip, said, fps=0.0):
    """把提醒放在回话的第一句。clip 是放上去的那一段；没做成、没有这一段的原样交回。"""
    if not clip or not isinstance(said, str) or not (Path(work) / HOME).is_dir():
        return said
    got = _clip(work, dict(clip, media=media), fps)
    return f'{got[0]["say"](_when([got[1:]]))}\n{said}' if got else said


def pictures(doc):
    """时间线上每一段画面用的是什么：{编号: (素材, 从第几秒, 用多久, 速度, 那一段)}。"""
    return {c['id']: (c['media'], c.get('in', 0), c.get('duration'), c.get('speed', 1), c) for t in doc['tracks'] if t.get('kind') == 'video' and not t.get('hidden')
            for c in t['clips'] if c.get('media') and not c.get('solid') and not c.get('hidden')}


def batch(work, before, after, said):
    """一次放了、换了好几段的（单子、整批换）：新放的和换过素材的每一段都看，同一件事并成一句，都放在回话最前面。before、after 是改之前、改之后的时间线（或者 pictures 的结果）。"""
    if not isinstance(said, str) or after is None or not (Path(work) / HOME).is_dir():
        return said
    try:
        old, rows = before if 'tracks' not in before else pictures(before), {}
        for cid, now in pictures(after).items():
            if cid in old and old[cid][:4] == now[:4]:
                continue
            got = _clip(work, now[4], _fps(after, now[0]))
            if got:
                rows.setdefault(got[0]['key'], (got[0]['say'], []))[1].append(got[1:])
    except BROKEN:
        return said
    return '\n'.join([*(say(_when(spans)) for say, spans in rows.values()), said])
