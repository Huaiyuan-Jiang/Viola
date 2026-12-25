"""追踪拼贴和打码、去水印、消除凑在一起时：别让已经遮住的东西又露出来。只看项目里 后期/ 的 活.json，只提醒，不拦。

- 拿原片做拼贴，这几秒却已经有遮挡的活：点名说是哪一件、该拿哪一份来做（say_left_out）。
- 素材就是遮过的成片：脸被码盖住认不出来，头到没遮的那一份上去认，画面仍用遮过的（bare）。
- 对拼好的成片再打码：镜子里倒着、斜着的脸认不全，说清要先遮再拼（say_tiled，打码那条命令用）。
"""
import json
import re
from pathlib import Path

HIDES = ('打码', '去水印', '消除')
TILED = '追踪拼贴'
BROKEN = (OSError, ValueError, KeyError, TypeError, AttributeError)   # 活.json 读不出来、少东西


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
    """画面里带着哪几件遮挡：一路上的每一件，和它们写明重做的（post --redo，建活时逐帧核过遮的是同一处）。
    旧的那件后来又改过、又重跑过的不算重做：说不准遮的还是不是同一处。"""
    got = set(chain)
    for name in chain:
        try:
            spec = host.job_of(Path(work), name)
            for old in spec.get('redo') or []:
                was, home = (spec.get('took') or {}).get(old), Path(work) / host.HOME / old
                if not was or host.digest(home / '活.json') == was['spec'] and (not was.get('out') or host.digest(home / '成片.mp4') == was['out']):
                    got.add(old)
        except BROKEN:
            continue
    return got


def ground(host, work, spec):
    try:
        return host.ground(Path(work), spec)
    except BROKEN:   # 底下某一件被删了，或者 活.json 坏了
        return None, 0.0, []


def span_of(spec, add):
    """这件活盖住最底下那份原片的第几秒到第几秒。"""
    first = float(spec['range']['first']) + add
    return first, first + float(spec['range']['frames']) * float(spec['range']['frame_dur'])


def left_out(host, work, spec):
    """同一份原片的这几秒里，已经有哪些遮挡的活没被这一件带上：([dict(name, kind, lo, hi, below)], 这件的时间加多少是原片的时间)。"""
    sha, add, below = ground(host, work, spec)
    if not sha:
        return [], 0.0
    lo, hi = span_of(spec, add)
    out, have = [], covered(host, work, below)
    for name, old in jobs(host, work):
        try:
            if host.kind_of(old) not in HIDES or name in have or given_back(host, work, name):
                continue
            base, plus, under = ground(host, work, old)
            a, b = span_of(old, plus)
        except BROKEN:
            continue
        if base == sha and a < hi - 0.05 and b > lo + 0.05:
            out.append(dict(name=name, kind=host.kind_of(old), lo=a, hi=b, below=covered(host, work, [name, *under])))
    return out, add


def say_left_out(host, work, spec):
    """要放在回话第一句的提醒，没有就回空的。"""
    lost, add = left_out(host, work, spec)
    if not lost:
        return ''
    begin = float(spec['source'].get('start') or 0) + add
    lo, hi = span_of(spec, add)
    names = '、'.join(f'{x["name"]}（{x["kind"]}，第 {max(lo, x["lo"]) - begin:.2f} 到 {min(hi, x["hi"]) - begin:.2f} 秒）' for x in lost)
    said = f'先看这个：{spec["source"]["file"]} 这几秒已经做过 {names}，这次用的素材里却没有带着，换上时间线以后那里遮住的东西会重新露出来。'
    want = {y['name'] for y in lost} | {x for x in ground(host, work, spec)[2] if host.kind_of(host.job_of(Path(work), x)) in HIDES}   # 素材里已经带着的遮挡也不能丢
    for x in sorted(lost, key=lambda x: -len(x['below'])):   # 叠着做的，最上面那件的成片里底下几件都带着
        if want <= x['below'] and x['lo'] <= lo + 0.05 and x['hi'] >= hi - 0.05:
            return said + (f'素材要改成处理过的那份：post {TILED} {host.HOME}/{x["name"]}/成片.mp4 --from {max(0.0, lo - x["lo"]):.3f} --to {hi - x["lo"]:.3f}，'
                           '别的参数照旧（--parts、--at 里的秒也从那份成片的开头重新算）。')
    return said + '先把要遮的在这几秒里一次遮满（一件接着一件做，后一件拿前一件的 成片.mp4 当素材），再拿最后那件的 成片.mp4 来拼。'


def bare(host, work, spec):
    """素材是遮过的成片时，没遮的那一份在哪：(文件, 这一段从那份的文件开头数第几秒起)。素材不是遮过的回 None；是遮过的、没遮的那份却找不到了，文件回空的。"""
    file, at, seen = spec['source']['file'], float(spec['range']['first']) - float(spec['source'].get('start') or 0), set()
    top = Path(work).resolve()
    while hit := re.fullmatch(rf'{host.HOME}/([^/]+)/成片\.mp4', file):
        try:
            low = host.job_of(top, hit[1])
            if hit[1] in seen or host.kind_of(low) not in HIDES or (low['intent'].get('time') or {}).get('mode', '不变') != '不变':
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
        below = [(x, host.kind_of(host.job_of(Path(work), x))) for x in ground(host, work, spec)[2]]
    except BROKEN:
        return [], []
    masks = [x for x, kind in below if kind == '打码']
    return masks, [f'{x}（{kind}）' for x, kind in below if kind not in HIDES] if masks else []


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
