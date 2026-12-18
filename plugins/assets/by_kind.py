"""assets 按类型筛：assets list --type 视频 [名字里的词…]，assets find 词 --type 视频。

只读 scan 建好的索引，不碰文件。回话先给每类的个数和总大小（筛过以后的），再列文件。
"""
from .manage import _size

NAMES = dict(video='视频', audio='音频', image='图片', doc='文档', other='其他')
SAY = {'video': 'video', '视频': 'video', '影片': 'video', 'audio': 'audio', '音频': 'audio', '声音': 'audio', '音乐': 'audio',
       'image': 'image', '图片': 'image', '图': 'image', '照片': 'image', 'doc': 'doc', '文档': 'doc', 'other': 'other', '其他': 'other'}
MOST = 50
USAGE = """  assets list [--type 视频|音频|图片] [名字里的词…]  按类型列素材，可以再按名字筛；回话先给每类几个、一共多大
  assets find 词 [词…] --type 视频|音频|图片      和 find 一样搜，只在这一类里找（--type 可写多个，用逗号隔开）"""


class Bad(Exception):
    pass


def split(rest):
    """拆出 --type（可写多次、逗号隔开），回 (类型集合, 剩下的词)。"""
    kinds, words, rest = set(), [], list(rest)
    while rest:
        x = rest.pop(0)
        if x == '--type' or x.startswith('--type='):
            value = x.split('=', 1)[1] if '=' in x else (rest.pop(0) if rest else '')
            for v in filter(None, (s.strip() for s in value.replace('，', ',').split(','))):
                if v.lower() not in SAY:
                    raise Bad(f'--type 写的「{v}」认不出。能写：视频（video）、音频（audio，也认声音、音乐）、图片（image）、文档（doc）、其他（other）。')
                kinds.add(SAY[v.lower()])
            if not value:
                raise Bad('--type 后面要写类型，比如 assets list --type 视频。')
        elif x.startswith('--'):
            raise Bad(f'assets list 不认 {x}。写法：\n{USAGE}')
        else:
            words.append(x)
    return kinds, words


def tally(rows):
    by = {}
    for _, e in rows:
        n, size = by.get(e['kind'], (0, 0))
        by[e['kind']] = (n + 1, size + max(e.get('size') or 0, 0))
    return '；'.join(f'{NAMES.get(k, k)} {n} 个，共 {_size(s)}' for k, (n, s) in sorted(by.items(), key=lambda kv: -kv[1][0]))


def scope(kinds):
    return '、'.join(NAMES[k] for k in sorted(kinds)) if kinds else '全部类型'


def listing(store, rest):
    kinds, words = split(rest)
    store.need_index()
    rows = sorted(((k, e) for k, e in store.index.items()
                   if (not kinds or e['kind'] in kinds) and all(w.lower() in k.lower() for w in words)), key=lambda r: r[0])
    asked = scope(kinds) + (f'、名字里有「{" ".join(words)}」' if words else '')
    if not rows:
        return f'{asked}的素材一个也没有。全部的有：{tally(store.index.items()) or "还没有"}。换个类型或少写几个词再找。', 0
    lines = [f'{asked}的素材 {len(rows)} 个：{tally(rows)}。']
    lines += [f'- {k}（{store.describe(e)}，{_size(e.get("size") or 0)}）' for k, e in rows[:MOST]]
    if len(rows) > MOST:
        lines.append(f'只列了前 {MOST} 个，还有 {len(rows) - MOST} 个，加名字里的词缩小范围。')
    if not kinds:
        lines.append('只看一类就加 --type 视频（或 音频、图片）。')
    return '\n'.join(lines), 0


def find(store, rest):
    kinds, words = split(rest)
    if not kinds:
        return store.find(words)
    store.need_index()
    whole = store.index
    store.index = {k: e for k, e in whole.items() if e['kind'] in kinds}
    try:
        if not store.index:
            return f'项目里没有{scope(kinds)}素材。全部的有：{tally(whole.items()) or "还没有"}。', 0
        text, code = store.find(words)
    finally:
        store.index = whole
    return f'只在{scope(kinds)}里找（这一类一共 {tally([(k, e) for k, e in whole.items() if e["kind"] in kinds])}）。\n' + text, code
