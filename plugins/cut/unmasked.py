"""换上时间线的是一件后期的成片（防抖、降噪、追踪拼贴……），它却是拿没遮过的那份做的，而这几秒的原片已经打过码、去过水印、做过消除：
换上以后遮住的东西会重新露出来。cut swap、cut add 的回话第一句就点名说清楚，并说怎么做才对。只提醒，不拦。

只看项目里 后期/<编号>/活.json：一层层找到最底下那份原片，比这一段用到的那几秒。按哪一件比，不按种类比：两张脸各打了一件码，
换上其中一件，另一张脸照样露。拿遮过的成片接着做的、换上去的写明是重做那件遮挡的、用户已经退回了那件遮挡的，都不多说一句。
给的做法照着做完还差哪一件，下次照样说差哪一件。
"""
import hashlib
import json
import re
from pathlib import Path

HOME = '后期'
HIDES = {'打码': '码会没', '去水印': '水印会回来', '消除': '擦掉的东西会回来'}
BROKEN = (OSError, ValueError, KeyError, TypeError, AttributeError)   # 活.json 读不出来、少东西


def _name(media):
    """后期/<编号>/成片.mp4 里的编号，抠像出的那一层也算（它才是放上时间线的）；不是后期做出来的回空的。"""
    hit = re.fullmatch(rf'{HOME}/([^/]+)/(?:成片\.mp4|人物层\.mov)', str(media), re.I)
    return hit[1] if hit else ''


def _sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def _spec(work, name):
    return json.loads((Path(work) / HOME / name / '活.json').read_text(encoding='utf-8-sig'))


def _kind(work, name):
    return str(_spec(work, name).get('note') or '').split(' ')[0]


def _ground(work, name, lo=0.0, hi=float('inf')):
    """这份成片的第 lo 到 hi 秒，一层层数下去是最底下那份原片的哪几秒：(原片的指纹, 从, 到, 一路上是哪几件, 秒数对不对得上)。"""
    chain, sha, exact = [], '', True
    while name and name not in chain:
        chain.append(name)
        spec = _spec(work, name)
        first, long = float(spec['range']['first']), float(spec['range']['frames']) * float(spec['range']['frame_dur'])
        if ((spec.get('intent') or {}).get('time') or {}).get('mode', '不变') != '不变':   # 变过速的，秒数对不上了：整段都算
            lo, hi, exact = 0.0, long, False
        lo, hi = first + lo, first + min(hi, long)
        name, sha = _name(spec['source']['file']), spec['source']['sha256']
    return sha, lo, hi, chain, exact


def _covered(work, chain):
    """画面里带着哪几件遮挡：一路上的每一件，和它们写明重做的（post --redo，建活时逐帧核过遮的是同一处）。
    旧的那件后来又改过、又重跑过的不算重做：说不准遮的还是不是同一处。"""
    got = set(chain)
    for name in chain:
        spec = _spec(work, name)
        for old in spec.get('redo') or []:
            was, home = (spec.get('took') or {}).get(old), Path(work) / HOME / old
            try:
                if not was or _sha(home / '活.json') == was['spec'] and (not was.get('out') or _sha(home / '成片.mp4') == was['out']):
                    got.add(old)
            except BROKEN:
                continue
    return got


def _kept(work, name):
    """做出了成片，用户也没有在后期页退回现在这一份。退回以后又重跑出新成片的，那次退回不算数了。"""
    film = Path(work) / HOME / name / '成片.mp4'
    if not film.is_file():
        return False
    try:
        said = json.loads((film.parent / '你的决定.json').read_text(encoding='utf-8-sig'))
        return said.get('state') != '退回' or said.get('output_sha256') != _sha(film)
    except BROKEN:   # 用户还没点过
        return True


def told(work, media, start, seconds):
    """media 从第 start 秒起用 seconds 秒，放上时间线会不会让遮过的东西露出来：会就回一句，不会回空的。"""
    name = _name(media)
    if not name:
        return ''
    try:
        sha, lo, hi, chain, exact = _ground(work, name, start, start + seconds)
        half = float(_spec(work, name)['range']['frame_dur']) / 2   # 紧挨着的两段，两边的秒对不到一模一样：叠着不到半帧的不算
        have, kind = _covered(work, chain), _kind(work, name) or '这一件'
        keep = [x for x in chain[1:] if _kind(work, x) in HIDES]   # 底下已经带着的遮挡，重做的时候也不能丢；头一件是最上面的
    except BROKEN:
        return ''
    lost, newer = {}, {}   # 没带着的遮挡：{哪一件: (什么活, 它的成片里带着哪几件, 盖着原片从哪到哪, 秒数对不对得上)}；其中写明是重做这份画面里旧的那件的：{哪一件: 旧的}
    for folder in sorted((Path(work) / HOME).glob('*')):
        try:
            if folder.name in have or _kind(work, folder.name) not in HIDES:
                continue
            base, a, b, under, sure = _ground(work, folder.name)
            if base == sha and a < hi - half and b > lo + half and _kept(work, folder.name):
                lost[folder.name] = _kind(work, folder.name), _covered(work, under), a, b, sure and exact
                newer.update((folder.name, x) for x in lost[folder.name][1] - set(under) if x in chain)
        except BROKEN:
            continue
    if not lost:
        return ''
    back = '，'.join(dict.fromkeys(HIDES[x[0]] for x in lost.values()))
    short = [n for n, (_, _, a, b, sure) in lost.items() if not sure or a > lo + half or b < hi - half]   # 盖不满这一段的：它的成片没有这么长，当不了素材
    whole = next((x for x in reversed(lost) if x not in short and {*keep, *lost} <= lost[x][1]), '')   # 有一件的成片里几处都遮着，就用它
    what = '、'.join(f'{n}（{k}' + (f'，盖着这份的第 {max(a, lo) - lo + start:.2f} 到 {min(b, hi) - lo + start:.2f} 秒' if n in short and sure else '') + '）' for n, (k, _, a, b, sure) in lost.items())
    if newer.get(whole) == name:
        how = f'就直接换上 {HOME}/{whole}/成片.mp4。'
    elif whole:
        how = f'就把「{kind}」重做一次，素材换成 {HOME}/{whole}/成片.mp4，再换上新做的这份。'
    elif kind in HIDES or keep:   # 已经带着一部分的，接着那一份往上加
        how = f'拿 {HOME}/{name if kind in HIDES else keep[0]}/成片.mp4 当素材，从头到尾接着把还差的那一处遮上，' + ('' if kind in HIDES else f'再拿新的那份 成片.mp4 把「{kind}」重做一次，') + '换上新做的这份。'
    else:
        why = ([f'{"、".join(short)} 只做了其中几秒，成片没有这一段长，当不了素材'] if short else []) + (
            ['一件接着一件做，后一件拿前一件的 成片.mp4 当素材'] if len(lost) > 1 else [])
        how = f'先把{"这一段从头到尾重新遮一次" if short else "几处都遮进同一份成片"}（{"；".join(why)}），再拿最后那件的 成片.mp4 把「{kind}」重做一次，换上新做的这份。'
    if len(newer) == len(lost):
        return (f'先看这个：{"、".join(dict.fromkeys(newer.values()))} 后来重做过，新的是 {"、".join(newer)}，{name} 用的却还是旧的那份，旧的没遮全的地方会露出来。'
                f'要用新的，{how}用户要是说就用旧的，才照这样用。')
    if kind in HIDES and not whole or keep:
        mine = '、'.join(sorted({*keep, *([name] if kind in HIDES else [])}))
        return (f'先看这个：换上以后{back}。{name} 里只遮着 {mine} 那{"几" if "、" in mine else "一"}处，还差 {what}，没有带上。要遮着，{how}'
                '看过成片那一处已经遮住了，或者用户说不用遮，才照这样用。')
    it = '它' if len(lost) == 1 else '它们'
    return (f'先看这个：换上以后{back}。这几秒的原片已经做过 {what}，{name} 却不是接着{it}做的，'
            f'{it}遮住的地方在 {name} 里露着。要遮着，{how}用户要是说不用遮，才照这样用。')


def first(work, media, clip, said):
    """把提醒放在回话的第一句。clip 是放上去的那一段；没做成、没有这一段的原样交回。"""
    if not clip or not isinstance(said, str):
        return said
    long = 0.04 if clip.get('freeze') else float(clip['duration']) * abs(float(clip.get('speed', 1) or 1))
    note = told(work, media, float(clip.get('in', 0) or 0), long)
    return f'{note}\n{said}' if note else said
