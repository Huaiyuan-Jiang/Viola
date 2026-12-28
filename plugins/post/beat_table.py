"""拍点表里除了每一拍的秒数还记着什么：是哪首歌的，哪几拍没贴上鼓点。look beats 写，beatcut、成片模板、追踪拼贴读。

plugins/look、plugins/beatcut、plugins/cut、plugins/post 里的 beat_table.py 是同一份（插件之间不互相引用，有考题核对一字不差）。
旧表和别的软件做的表没有「歌」「把握」这两列，读出来是空的，照旧能用。"""
import glob
import re
import unicodedata
from pathlib import Path

HIS = '用户定'         # 「把握」拿这几个字开头的：用户自己定的拍子，不是软件听的
LOOSE = '没贴上鼓点'   # 「把握」里带这几个字的那几拍：用户定了、声音里的鼓点对不上


def facts(path):
    """(是哪首歌的, [没贴上鼓点的那几拍在第几秒], 头一拍, 末一拍, 记着没把握, 用户自己定的)。读不出来的、没记的都是空的。"""
    try:
        rows = [[x.strip() for x in line.split('\t')] for line in Path(path).read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    except (OSError, UnicodeError):
        rows = []
    song, times, loose, unsure, his = '', [], [], False, False
    for r in rows[1:]:
        r = dict(zip(rows[0], r))
        try:
            times.append(float(r['秒']))
        except (KeyError, ValueError):
            continue
        song = song or r.get('歌', '')
        if LOOSE in r.get('把握', ''):
            loose.append(times[-1])
        unsure = unsure or r.get('把握') == '没把握'
        his = his or r.get('把握', '').startswith(HIS)
    return song, loose, min(times, default=0.0), max(times, default=0.0), unsure, his


def blind(cuts, loose):
    """这些刀里有几刀对着的是没贴上鼓点的拍子。两边都按歌里的秒。"""
    return sum(any(abs(c - t) <= .02 for t in loose) for c in cuts)


def same(a, b):
    """两个项目里的写法指的是不是同一个文件：斜杠方向、开头的 ./、大小写不算不同。"""
    a, b = (unicodedata.normalize('NFC', '/'.join(x for x in str(v).replace('\\', '/').split('/') if x not in ('', '.'))).casefold() for v in (a, b))
    return a == b


def beside(path):
    """重名的表会另存成 名字_2、名字_3：回同一个名字的那一串里别的几张，[(第几张, 表)]，后存的在前。"""
    stem = re.sub(r'_\d+$', '', path.stem)
    near = [p for p in path.parent.glob(glob.escape(stem) + '*' + path.suffix) if re.fullmatch(re.escape(stem) + r'(_\d+)?', p.stem) and p.name != path.name]
    return sorted(((turn(p), p) for p in near), reverse=True)


def turn(path):
    return int((re.search(r'_(\d+)$', path.stem) or [0, 1])[1])


def over(start, end, a, b):
    """从 a 到 b 秒的那一张，盖住了从 start 到 end 秒的这一张一半以上。"""
    return min(end, b) - max(start, a) >= .5 * (end - start)


def his_own(path):
    """path 是软件自己听的：同一个名字的那一串里，用户给同一首歌的这一段自己定过的那张（定过几张的，最后一张）。没有、或者 path 就是他定的，回 None。"""
    song, _, start, end, _, his = facts(path)
    if his or not song:
        return None
    for _, p in beside(path):
        whose, _, a, b, _, own = facts(p)
        if own and same(whose, song) and over(start, end, a, b):
            return p
    return None


def wrong(path, rel, song=''):
    """这张表不该照着切的，回一句为什么、该换哪张；能用的回空的。song 是这次要踩的歌，不知道就不写。"""
    path, rel = Path(path), Path(rel)
    theirs, _, start, end, _, own = facts(path)
    if not theirs:
        return ''
    near = sorted(((count, p, *facts(p)) for count, p in beside(path)), key=lambda r: not r[-1])   # 用户自己定的那几张排在前面
    if song and not same(theirs, song):
        mine = next((rel.with_name(p.name).as_posix() for _, p, whose, *_ in near if same(whose, song)), '')
        return (f'{rel.as_posix()} 是 {theirs} 的拍点表，不是 {song} 的，这次没有用它。' + (f'{song} 的那张是 {mine}，换成它再来。' if mine else f'先 look beats {song}，用它回话里写的那张表。')
                + '两个文件其实是同一段声音（改过名、复制过）的话，把表里「歌」那一格改成这次的名字再来。')
    for count, p, whose, _, a, b, unsure, his in near:   # 序号和存的时间都在后才算后来量的；只量了其中一小截的、没把握的，不顶掉这一张；这一张是用户定的，软件自己听的也不顶掉
        if (his or not own) and count > turn(path) and p.stat().st_mtime_ns > path.stat().st_mtime_ns and same(whose, theirs) and not unsure and over(start, end, a, b):
            name = rel.with_name(p.name).as_posix()
            return f'{theirs} 后来又量过一次拍子，新的存在 {name}，旧的 {rel.as_posix()} 这次没有用。换成 {name} 再来；就是要用旧的那张，把它另存一个名字。'
    return ''
