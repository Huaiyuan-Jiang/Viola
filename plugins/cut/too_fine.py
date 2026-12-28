"""以前的版本默认打的码偏细：框贴着字时，车牌、电话打完还读得出。这样的画面又导进成片里了，导出完说一声是哪几件。只提醒，不拦，同一份只说一次。

用了哪几件照成片的来历认（.creator/成片来历），真用了多大照那一次的做.py 认。认不出来的不说，不猜。跟着脸走的不看，那边一直是按脸的大小算的。"""
import json
import re
from pathlib import Path

from . import earlier, footage, masked, raw_kept, unmade

FULL = 200   # 软件最粗打到这么大，到顶了的不算细
ROWS = dict(马赛克=5, 模糊=4)   # 框的短边是一块（半径）的几倍以上，算细。和 post/easy.py 的 light 是同一条线


def _fine(work, name):
    """这一件打得细不细：细的回 马赛克 或 模糊。"""
    spec = masked._spec(work, name)
    kind = next((k for k in ROWS if str(spec.get('note') or '').split(' ')[:2] == ['打码', k]), '')
    text = unmade._text(work, name) if kind else ''
    hit = re.search(r'^SIZES? = (\d+|\[[\d, ]+\])(?=\s|$)', text, re.M)
    boxes = unmade._boxes(text, spec) if hit else None
    if not boxes:
        return ''
    used = json.loads(hit[1])
    used = used if isinstance(used, list) else [used] * len(boxes)
    sides = [min(next(r for r in one if r)[2:]) for one in boxes if any(one)]
    return kind if len(used) == len(sides) and any(k < FULL and k * ROWS[kind] < side for k, side in zip(used, sides)) else ''


def films(work, files):
    """刚出好的 files 里，带着打得偏细的码的是哪几件：一件一句。说过的那一份不再说。"""
    try:
        work = Path(work).resolve()
        if not unmade.worked(work):
            return []
        book, found, where = footage.Book(work), {}, {}
        for file in files:
            for p in (earlier._note(book, work / str(file)) or {}).get('pieces') or []:
                for root in masked._roots(work, p['file'], p['from'], p['from'] + p['long'] * abs(p['speed'])):
                    for name in root['chain']:
                        if name not in found:
                            found[name] = _fine(work, name)
                        if found[name]:
                            where.setdefault(name, []).append((p['at'], p['at'] + p['long']))
        told = _told(work)
        fresh = {name: masked._sha(work / masked.HOME / name / '成片.mp4') for name in where}
        fresh = {name: sha for name, sha in fresh.items() if sha not in told}
        out = [f'第 {min(a for a, _ in where[n]):.1f} 秒起的{found[n]}（{n}）力度偏小，车牌、电话这类字放大看可能还读得出。发出去之前先放大看一眼；要遮严实些，把这一件照原来的要求重做一次，不写力度就行。' for n in sorted(fresh)]
        _told(work, told + sorted(fresh.values()))
        return out[:earlier.MOST] + ([f'另外还有 {len(out) - earlier.MOST} 件也是这样。'] if len(out) > earlier.MOST else [])
    except (*footage.BROKEN, StopIteration):
        return []


def _told(work, add=None):
    """说过的是哪几份成片，记在用户文件夹里。记不下来就下次再说一遍。"""
    box = raw_kept.home(work)
    if not box:
        return []
    path = box / '说过码偏细.json'
    try:
        if add is None:
            got = json.loads(path.read_text(encoding='utf-8'))
            return [x for x in got if isinstance(x, str)] if isinstance(got, list) else []
        if add:
            box.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(add[-500:]), encoding='utf-8')
    except (OSError, ValueError, RecursionError):
        pass
    return []
