"""收藏（cut fav）和特效搜索（cut fx search）。

cut fav                         看全部收藏（按种类）
cut fav add 名字 [名字 …] [--kind 种类]   收藏：模板、片头片尾、贴纸、特效、转场、花字和文字动画、滤镜都行，按名字认是哪一种
cut fav rm 名字 [名字 …]        取消收藏
cut fx search 词 [词 …]          按用途、样子、调子搜画面特效和特效模板，收藏的排前面
"""
from . import filter_lib, fx, looks, looks_find, sticker_draw, tpl_lib, user_store
from .ops import Bad


def kinds_of(work, name):
    """这个名字可能是哪几种收藏：[(种类, 规范名, 中文名)]。"""
    out = []
    if name in tpl_lib.ALL:
        s = tpl_lib.ALL[name]
        out.append(('opener' if s['kind'] in ('intro', 'outro') else 'template', name, s['label']))
    elif name in user_store.mine_list(work):
        out.append(('template', name, name))
    if name in sticker_draw.LIB:
        out.append(('sticker', name, sticker_draw.LIB[name]['label']))
    if name in fx.EFFECT_DESC:
        out.append(('fx', name, fx.EFFECT_DESC[name][0]))
    if name in fx.TEMPLATE_DESC:
        out.append(('fx', name, fx.TEMPLATE_DESC[name][0]))
    if name in looks.TRANSITION_DESC:
        out.append(('transition', name, looks.TRANSITION_DESC[name][0]))
    if name in looks.LIB:
        out.append(('style', name, looks.LIB[name]['label']))
    if name in filter_lib.F:
        out.append(('filter', name, filter_lib.F[name]['name']))
    else:
        for fid, f in filter_lib.F.items():
            if f['name'] == name:
                out.append(('filter', fid, name))
    return out


def by_label(work, label):
    """按中文名找（比如「模糊」）：[(种类, 规范名, 中文名)]，只认中文名一字不差的。"""
    names = list(tpl_lib.ALL) + list(sticker_draw.LIB) + list(fx.EFFECT_DESC) + list(fx.TEMPLATE_DESC) + list(looks.TRANSITION_DESC) + list(looks.LIB)
    out = []
    for name in dict.fromkeys(names):
        out += [h for h in kinds_of(work, name) if h[2] == label and h not in out]
    return out


def label_of(work, kind, name):
    for k, n, lab in kinds_of(work, name):
        if k == kind:
            return lab
    return '（库里已经没有了）'


def command(work, me, argv):
    kind, rest, i = '', [], 0
    while i < len(argv):
        a = argv[i]
        if a.startswith('--kind'):
            kind = a.partition('=')[2] or (argv[i + 1] if i + 1 < len(argv) else '')
            i += 1 if '=' in a else 2
            continue
        if a.startswith('--'):
            raise Bad(f'cut fav 不认 {a.partition("=")[0]}：只写名字，同名时加 --kind 说是哪种。')
        rest.append(a)
        i += 1
    if kind and kind not in user_store.KINDS:   # 中文种类名也认：特效、贴纸、花字……
        said = [k for k, lab in user_store.KINDS.items() if kind == lab or kind in lab.split('和')]
        if len(said) != 1:
            raise Bad(f'--kind 写 {"、".join(f"{k}（{lab}）" for k, lab in user_store.KINDS.items())} 之一。')
        kind = said[0]
    if not rest or rest[0] == 'list':
        favs = user_store.favs(work)
        rows = [f'【{user_store.KINDS[k]}】' + '、'.join(f'{n} {label_of(work, k, n)}' for n in favs[k]) for k in user_store.KINDS if favs.get(k)]
        if not rows:
            return '还没有收藏。收藏：cut fav add 名字（模板、片头片尾、贴纸、特效、转场、花字、滤镜都行）。' + user_store.where_said(work)
        return '收藏的：\n' + '\n'.join(rows) + '\n模板、片头片尾、贴纸、特效搜的时候收藏的排前面、带★。取消：cut fav rm 名字。' + user_store.where_said(work)
    act, names = rest[0], rest[1:]
    if act not in ('add', 'rm', 'remove', 'del'):
        names, act = rest, 'add'
    if not names:
        raise Bad('写要收藏的名字，比如 cut fav add vlog-daily face-lol tpl-hype。')
    said, todo = [], []
    have = user_store.favs(work) if act != 'add' else {}
    for n in names:   # 先全部认一遍，有一个不认识就一个都不改
        hits = [h for h in kinds_of(work, n) if not kind or h[0] == kind] or [h for h in by_label(work, n) if not kind or h[0] == kind]
        if not hits and act != 'add':   # 库里已经没有了（比如删掉的我的模板），收藏里还记着：照样能取消
            hits = [(k, n, '（库里已经没有了）') for k in user_store.KINDS if n in have.get(k, []) and (not kind or k == kind)]
        if not hits:
            raise Bad(f'不认识「{n}」：不是模板、片头片尾、贴纸、特效、转场、花字或滤镜的名字。用各自的 list 或 search 查名字（cut template search、cut sticker search、cut fx search、cut style search、cut filter list）。')
        if len(hits) > 1 and len({h[0] for h in hits}) > 1:
            raise Bad(f'「{n}」既是' + '、又是'.join(user_store.KINDS[h[0]] for h in hits) + f'，加 --kind 说是哪种（{"、".join(h[0] for h in hits)}）。')
        todo.append(hits[0])
    for k, real, lab in todo:
        user_store.set_fav(work, k, real, act == 'add')
        said.append(f'{"收藏了" if act == "add" else "取消收藏"} {user_store.KINDS[k]} {real} {lab}')
    return '；'.join(said) + '。' + user_store.where_said(work)


# ---------- 特效搜索 ----------

def fx_rows():
    for n, (lab, grp, kind, desc) in fx.EFFECT_DESC.items():
        yield n, lab, grp, f'{n} {lab} {grp} {kind} {desc} 特效'.lower(), desc, '特效'
    for n, (lab, grp, parts, desc) in fx.TEMPLATE_DESC.items():
        yield n, lab, grp, f'{n} {lab} {grp} {" ".join(fx.EFFECT_DESC[p][0] for p in parts)} {desc} 特效模板'.lower(), desc, '特效模板'


def fx_search(work, words):
    words = [w for w in words if w.strip()]
    if not words:
        raise Bad('写要搜的词，比如 cut fx search 回忆、cut fx search 卡点 闪、cut fx search 复古。')
    fav = set(user_store.favs(work).get('fx', []))
    found = []
    for n, lab, grp, hay, desc, what in fx_rows():
        score = 0.0
        for w in words:
            best = 0.0
            for a in looks_find.expand(w):
                exact = 1.0 if a == w.lower() else 0.6
                if a in n.lower() or a in lab.lower():
                    best = max(best, 3 * exact)
                elif a in grp.lower():
                    best = max(best, 2 * exact)
                elif a in hay:
                    best = max(best, 1 * exact)
            if not best:
                break
            score += best
        else:
            found.append((-(score + (0.5 if n in fav else 0)), n, lab, grp, desc, what))
    if not found:
        return f'没搜到「{" ".join(words)}」的特效。换个说法（用途：卡点、回忆、片头、恐怖；样子：闪、抖、光、模糊、分屏），或者 cut fx list 看全部。'
    found.sort()
    out = [f'搜「{" ".join(words)}」找到 {len(found)} 种特效（★ 收藏的排前面）：']
    for _, n, lab, grp, desc, what in found[:15]:
        out.append(f'- {"★" if n in fav else ""}{n} {lab}（{what}·{grp}）：{desc}')
    out.append('加上：cut fx 集名 名字 片段编号；收藏：cut fav add 名字。')
    return '\n'.join(out)


from . import batch4 as _batch4   # noqa: E402  先 import 这个文件时，ops 里还没接上的命令在这里接上（见 batch4.register）
getattr(_batch4, 'retry', lambda: None)()
