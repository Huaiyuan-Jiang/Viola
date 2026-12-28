"""安装包停下来时说什么：露着的是哪几件，怎么办就能导。

点一下「用这一版」就好的，就教用户点它。点了也换不进去的（和别的一件撞在同几秒、放的是另外做出来的新文件、当时没做满），照实说要成员做什么。
用户说过用原片、成员写过原因的那几件和这次停没关系，只说一句它们管的是哪几件，不叫人去动。"""
import math
from pathlib import Path

from . import masked

LOOK = '请用户在后期页看一眼{it}，要用就点「用这一版」，不要就点「退回原片」，再导一次。'


def pieces(work):
    """后期里有成片、没退回的每一件，调色、防抖这类也算：{哪一件: dict(used 用户点过「用」, auto 软件合起来当底用的, fits 点了「用」会照原来的时间换进原片里, carried 软件自动接着别的做的,
    file, lo, hi 是哪份素材的哪几秒, step 一帧多久, chain 接着哪几件做的, has 画面里带着哪几件)}。记录读不出来的不在里面。"""
    out = {}
    for d in sorted((work / masked.HOME).glob('*')):
        try:
            if (said := masked._said(work, d.name)) in (None, '退回'):
                continue
            spec, at = masked._spec(work, d.name), masked._roots(work, f'{masked.HOME}/{d.name}/成片.mp4', 0., math.inf)[0]
            fits = at['exact'] and not at['stale'] and not str(spec.get('note') or '').endswith('透明人物层') and masked._now(work, at['file'], at['sha'], at['size'], at['quick'])
            out[d.name] = dict(used=said == '用', auto=spec.get('auto') is True, fits=fits, carried=bool(spec.get('carried')), file=at['file'].casefold(), lo=at['lo'], hi=at['hi'],
                               step=float(spec['range']['frame_dur']), chain=set(at['chain']) - {d.name}, has=masked._covered(work, at['chain']))
        except masked.BROKEN:
            continue
    return out


def clash(a, b):
    """两件管着同几秒、谁也不是接着谁做的、也没写明重做谁：剪辑页一件都不换。"""
    return a['file'] == b['file'] and min(a['hi'], b['hi']) - max(a['lo'], b['lo']) > min(a['step'], b['step']) / 2


def ask(have, names):
    """这几件点了「用这一版」就好：回 (要点的, 和它们接着做的、也还没点的, None)。撞着另一件的：后面是 (露着的那一件, 撞着的那一件)。"""
    todo = [n for n in names if not any(n in have[m]['has'] - have[m]['chain'] and have[m]['lo'] <= have[n]['lo'] + have[n]['step'] / 2 and have[m]['hi'] >= have[n]['hi'] - have[n]['step'] / 2
                                        for m in names if m != n)]   # 后来那件写明重做了它、又全接过去了的，只点后来那件
    more = [m for m, p in have.items() if m not in names and not p['used'] and not p['auto'] and any(m in have[n]['chain'] or n in p['chain'] and not p['carried'] for n in todo)]
    for n in (*todo, *more):
        for m, p in have.items():
            if m != n and p['fits'] and (p['used'] or m in todo or m in more) and m not in have[n]['has'] and n not in p['has'] and clash(have[n], p):
                return todo, more, (n, m)
    return todo, more, None


def easy(have, x):
    """点「用这一版」换得进去的：成片好好的，时间线上放的就是它做的那份素材，它下面的几件也都在。"""
    p = have.get(x['name'])
    return bool(p) and not (x['job'] or x['used'] or x['odd']) and p['fits'] and p['file'] == x['clip']['media'].replace('\\', '/').casefold() and p['chain'] <= set(have)


def say(work, found, note=''):
    """found 是 seen.py 找出来的，头一处决定怎么说；能点一下就好的，一次全说出来。note：说过用原片的那几句。"""
    x = found[0]
    if x['job'] or not x['name']:
        return x['why'] + note
    have = pieces(work)
    if easy(have, x):
        them = [y for y in found if easy(have, y)]
        todo, more, hit = ask(have, list(dict.fromkeys(y['name'] for y in them)))
        said = f'{"、".join(dict.fromkeys(y["file"] for y in them))} 里还有没遮好的画面：{"、".join(f"{masked.HOME}/{n}" for n in todo)} 遮过的那几秒这里没有带上，这次先没有导出。{note}'
        if hit:
            return (f'{said}{hit[0]} 和 {hit[1]} 管着同几秒，又不是接着做的，不能一起用。只要其中一件的，请用户在后期页给那一件点「用这一版」，给另一件点「退回原片」。'
                    '两件都要的，请成员一件接一件做进同一份画面：后一件拿前一件的 成片.mp4 当素材，命令里加上 --redo 和旧的编号，做好以后请用户给新的那一件点「用这一版」。再导一次。')
        if more:
            said += f'{"、".join(more)} 和它们是接着做的，也还没点，要一起看。' if len(todo) > 1 else f'{"、".join(more)} 和它是接着做的，也还没点，要一起看。'
        return said + LOOK.format(it='那一件' if len(todo) + len(more) == 1 else '这几件')
    other = {p.name for p in (work / masked.HOME).glob('*')} - {y['name'] for y in found}
    if x['name'] in x['why'] and not any(n in x['why'] for n in other):
        return x['why'].replace('。。', '。') + note
    # 原话没说是哪一件，或者把用户同意过的也点了名
    return (f'{x["file"]} 里还有没遮好的画面：{masked.HOME}/{x["name"]} 遮过的那几秒这里没有带上，这次先没有导出。{note}请让成员把那几秒重新遮好，'
            + ('再导一次。' if x['used'] else '请用户在后期页点「用这一版」，再导一次。'))
