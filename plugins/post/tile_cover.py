"""追踪拼贴和打码、去水印、消除凑在一起时：别让已经遮住的东西又露出来。只看项目里 后期/ 的 活.json，只提醒，不拦。

- 同一份原片的这几秒里还有哪些遮挡没带上（missing）：carry.py 照它把遮挡带过来，带不了的点名说。
- 素材就是遮过的成片：脸被码盖住认不出来，头到没遮的那一份上去认，画面仍用遮过的（bare）。
- 对拼好的成片再打码：镜子里倒着、斜着的脸认不全，说清要先遮再拼（say_tiled，打码那条命令用）。
"""
import json
import re
from pathlib import Path

from . import masked

HIDES = ('打码', '去水印', '消除')
TILED = '追踪拼贴'
BROKEN = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)   # 活.json 读不出来、少东西、套了几千层


def hides(spec):
    """这一件是不是遮挡：打码、去水印、消除，和自己写脚本声明了「去掉」的。是就回叫什么，不是回空的。"""
    word = str(spec.get('note') or '').split(' ')[0]
    return word if word in HIDES else '去掉' if (spec.get('intent') or {}).get('what') == '去掉' else ''


def jobs(host, work):
    """项目里做出了成片的后期活：[(文件夹名, 活.json)]。读不出来的跳过。"""
    out = []
    for d in sorted((Path(work) / host.HOME).glob('*')):
        try:
            if (d / '成片.mp4').is_file():
                out.append((d.name, host.job_of(Path(work), d.name)))
        except BROKEN:
            continue
    return out


def given_back(host, work, name):
    """用户在后期页把现在这一份退回了：不要它遮，就不提。退回以后又重跑出新成片的，那次退回不算数了。"""
    home = Path(work) / host.HOME / name
    try:
        said = json.loads((home / '你的决定.json').read_text(encoding='utf-8-sig'))
        return said.get('state') == '退回' and said.get('output_sha256') == host.digest(home / '成片.mp4')
    except BROKEN:   # 还没点过
        return False


def covered(host, work, chain):
    """画面里带着哪几件遮挡。chain 是一路上核得上指纹的那几件（reach 的 held）。和切片段、放上时间线那边是同一套（masked.py）。"""
    return masked._covered(work, chain)


def reach(host, work, spec):
    """这件活做的是最底下那份原片的哪几秒：dict(sha 原片的指纹, lo, hi, below 一路上底下是哪几件, held 其中从上往下一层层核得上指纹、画面里真带着的那几件, exact 秒数对不对得上)。
    底下有一件变过速的，秒数对不上了：它做的那一整段都算。"""
    lo = float(spec['range']['first'])
    hi, exact, below, held = lo + float(spec['range']['frames']) * float(spec['range']['frame_dur']), True, [], []
    src = spec['source']
    while (hit := re.fullmatch(rf'{host.HOME}/([^/]+)/成片\.mp4', src['file'])) and hit[1] not in below and len(below) < 64:
        low = host.job_of(Path(work), hit[1])
        if len(held) == len(below) and masked._now(work, src['file'], src['sha256'], 0, ''):   # 现在的那一份还是当时用的那一份
            held.append(hit[1])
        below.append(hit[1])
        first, begin = float(low['range']['first']), float(src.get('start') or 0)
        if ((low.get('intent') or {}).get('time') or {}).get('mode', '不变') != '不变':
            lo, hi, exact = first, first + float(low['range']['frames']) * float(low['range']['frame_dur']), False
        else:
            lo, hi = lo - begin + first, hi - begin + first
        src = low['source']
    return dict(sha=src['sha256'], lo=lo, hi=hi, below=below, held=held, exact=exact)


def missing(host, work, spec, skip=()):
    """同一份原片的这几秒里，已经有哪些遮挡没被这一件带上。回 (没带上的, 软件合过的底, 这一件自己的 reach)。
    每一项：dict(name, kind, lo, hi, exact, under 它底下是哪几件, has 它的成片里带着哪几件, spec, frames, step)。"""
    try:
        mine = reach(host, work, spec)
    except BROKEN:   # 底下某一件被删了，或者 活.json 坏了
        return [], [], dict(sha='', lo=0.0, hi=0.0, below=[], held=[], exact=False)
    lost, bases = [], []
    have = covered(host, work, mine['held']) | set(spec.get('redo') or [])   # 写明重做的那几件，这一件自己就遮着
    for name, old in jobs(host, work):
        try:
            if not hides(old) or name in have or name == spec.get('id') or name in skip:
                continue
            got = reach(host, work, old)
            near = min(float(old['range']['frame_dur']), float(spec['range']['frame_dur'])) / 2   # 紧挨着的两段，两边的秒对不到一模一样：叠着不到半帧的不算
            if got['sha'] != mine['sha'] or got['lo'] >= mine['hi'] - near or got['hi'] <= mine['lo'] + near or given_back(host, work, name):
                continue
            row = dict(name=name, kind=hides(old), lo=got['lo'], hi=got['hi'], exact=got['exact'], under=got['below'], has=covered(host, work, [name, *got['held']]),
                       spec=old, frames=int(old['range']['frames']), step=float(old['range']['frame_dur']))
        except BROKEN:
            continue
        (bases if old.get('auto') else lost).append(row)
    return lost, bases, mine


def bare(host, work, spec):
    """素材是遮过的成片时，没遮的那一份在哪：(文件, 这一段从那份的文件开头数第几秒起)。素材不是遮过的回 None；是遮过的、没遮的那份却找不到了，文件回空的。"""
    file, at, seen = spec['source']['file'], float(spec['range']['first']) - float(spec['source'].get('start') or 0), set()
    top = Path(work).resolve()
    while hit := re.fullmatch(rf'{host.HOME}/([^/]+)/成片\.mp4', file):
        try:
            low = host.job_of(top, hit[1])
            if hit[1] in seen or not hides(low) or (low['intent'].get('time') or {}).get('mode', '不变') != '不变':
                break
            seen.add(hit[1])
            file, at = low['source']['file'], at + float(low['range']['first']) - float(low['source'].get('start') or 0)
            path = (top / file).resolve()
            if top not in path.parents or not path.is_file() or path.stat().st_size != int(low['source']['size']):   # 不在了，或者换过了
                return '', 0.0
        except BROKEN:
            return ('', 0.0) if seen else None
    return (file, at) if seen else None


def beneath(host, work, spec):
    """素材底下有打码的活，可它上面又隔着别的后期（防抖、调色……），画面挪过、变过，没法到没遮的那一份上去认头：回 (打码那几件, 隔着的那几件)。"""
    try:
        below = [(x, hides(low) or host.kind_of(low)) for x in reach(host, work, spec)['below'] for low in [host.job_of(Path(work), x)]]
    except BROKEN:
        return [], []
    masks = [x for x, kind in below if kind == '打码']
    return masks, [f'{x}（{kind}）' for x, kind in below if kind not in (*HIDES, '去掉')] if masks else []


def tiled(host, work, file):
    """素材是拼好的成片（或者在它上面接着做的）：回那一件的名字，不是回空的。"""
    seen = set()
    while (hit := re.fullmatch(rf'{host.HOME}/([^/]+)/成片\.mp4', file)) and hit[1] not in seen:
        try:
            low = host.job_of(Path(work), hit[1])
            if host.kind_of(low) == TILED:
                return hit[1]
            seen.add(hit[1])
            file = low['source']['file']
        except BROKEN:
            break
    return ''


def plain(work, text):
    """命令里写的路径收成活.json 里记的那种写法：多一条斜杠、大小写不同、绝对路径，指的都是同一份。不是项目里的文件回空的。"""
    try:
        top, path = Path(work).resolve(), (Path(work).resolve() / str(text)).resolve()
        return path.relative_to(top).as_posix() if path.is_file() else ''
    except (OSError, ValueError):   # 不是路径，或者在项目外面
        return ''


def say_tiled(host, work, argv):
    """打码那条命令的素材是拼好的成片时，回话的第一句；不是就回空的。argv 是打码后面写的那些。"""
    name = next((got for got in (tiled(host, work, plain(work, x)) for x in argv) if got), '')
    if not name:
        return ''
    return (f'先看这个：素材是「{TILED}」拼好的（{name}），镜子里有很多倒着、斜着的脸，软件认不全，这样打码一定有漏的，别当遮好了用。'
            f'次序要反过来：先在原片上打码，再拿打过码的那份 成片.mp4 重新做一次 post {TILED}。')
