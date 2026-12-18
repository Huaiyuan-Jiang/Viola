"""material spread：漫画分格按读的顺序、照每句口播的长短铺到口播表的「画面」格，只在换图的那一句写格名。

一步里把几十格逐一配到几百句口播上，容易超出单步的输出上限。
所以先由软件照顺序平均铺好，模型对着格子总览只改配得不对的几句。"""
import json
import math
from pathlib import Path

from . import sheet

HOW = ('写法：material spread 口播表.tsv 分格文件夹或分格清单.json [--skip 格名,格名…] [--from 句] [--to 句] [--replace]。'
       '分格照 panels split 的读的顺序（分格清单.json 里的先后；没有清单就按文件名），照每句口播的长短平均铺到留着的句子上，'
       '只在换图的那一句写格名，后面的句子空着就接着用这一格。panels split 标成「看着不像一格」的和 --skip 写的不铺。'
       '写了 --from、--to 就只铺这几句，别的句子不动。这几句的画面格里已经有东西就不铺，要重铺加 --replace。')
LONG = 8.0   # 和 material build --ep 报「停得太久」的线一样


class Bad(Exception):
    pass


def panels_of(work, src):
    """分格文件夹或分格清单.json → ([(项目里的相对路径, 写进表的名字)…], {格名: 看着不像一格的原因}, [清单里有、项目里找不到的])。"""
    manifest = src if src.is_file() else src / '分格清单.json'
    odd, given = {}, []
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_bytes().decode('utf-8-sig'))
        except (OSError, UnicodeDecodeError, ValueError):
            raise Bad(f'{manifest.name} 读不出来（要是 panels split 写的那份分格清单）。')
        for page in data.get('pages') or []:
            for cell in page.get('panels') or []:
                file = str(cell.get('file') or '')
                if file:
                    given.append(file)
                    if cell.get('odd'):
                        odd[Path(file).stem] = str(cell['odd'])
    elif src.is_dir():
        given = sorted(p.relative_to(work).as_posix() for p in src.iterdir() if p.is_file() and p.suffix.lower() in sheet.IMAGE)
    else:
        raise Bad(f'{src.name} 不是分格文件夹，也不是分格清单.json。')
    found, missing = [], []
    for file in given:
        rel = sheet.picture(work, file, sheet.IMAGE)
        if rel is None:
            missing.append(Path(file).stem)
            continue
        stem = Path(rel).stem
        found.append((rel, stem if sheet.picture(work, stem, sheet.IMAGE) == rel else rel))   # 格名在项目里只有这一张就写格名，好读
    return found, odd, missing


def pages_of(src):
    """分格清单.json 里每格在第几页：{格名: 页}；没有清单回空。"""
    manifest = src if src.is_file() else src / '分格清单.json'
    try:
        data = json.loads(manifest.read_bytes().decode('utf-8-sig'))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return {Path(str(c.get('file') or '')).stem: page.get('page', k) for k, page in enumerate(data.get('pages') or [], 1)
            for c in page.get('panels') or [] if c.get('file')}


def anchors(rows, layout, pages):
    """格号表.tsv 的文字：每格一行（格名、页、从第几句、到第几句、秒、那几句开头的话），删句、换格时照它查哪格配在哪。"""
    lab = lambda i: str(rows[i]['n'])   # noqa: E731
    out = ['\t'.join(('格名', '页', '从第几句', '到第几句', '秒', '开头的话'))]
    for name, a, b, d in layout:
        out.append('\t'.join((name, str(pages.get(Path(name).stem, '')), lab(a), lab(b), f'{d:.1f}', rows[a]['text'][:20])))
    return '\n'.join(out) + '\n'


def lost(rows):
    """画面格写了图、但从这句到下一个写了图的句子之间一句留着的都没有：成片里看不到这张图。交回 [(句号, 图)]。"""
    heads = [k for k, r in enumerate(rows) if r['pic'].strip()]
    out = []
    for k, h in enumerate(heads):
        end = heads[k + 1] if k + 1 < len(heads) else len(rows)
        if not any(r['keep'] for r in rows[h:end]):
            out.append((rows[h]['n'], rows[h]['pic'].strip()))
    return out


def lay(durs, n):
    """每句多长（秒）、铺几格 → 每格从第几句起（下标，严格递增，第一格是 0）。每一格都按「剩下的时长平分给剩下的格」定从哪句起，
    前面有一句特别长、一格占多了，后面的格照剩下的重新平分；每格至少一句；格子比句子多时只铺前面句子数那么多格。"""
    m = len(durs)
    n = min(n, m)
    acc = [0.0]
    for d in durs:
        acc.append(acc[-1] + d)
    starts = [0] if n else []
    for k in range(1, n):
        here = acc[starts[-1]]
        goal = here + (acc[-1] - here) / (n - k + 1)
        lo, hi = starts[-1] + 1, m - (n - k)
        starts.append(min(range(lo, hi + 1), key=lambda i: (abs(acc[i] - goal), i)))
    return starts


def plan(rows, panels, first=None, last=None, replace=False):
    """rows：sheet.read 的结果；panels：[(相对路径, 名字)]。交回 (要改的格 [(列, 句号写法, 值)], 铺法 [(名字, 起下标, 止下标, 秒)], 留着的句子)。"""
    seen, spec_of = {}, []
    count = {}
    for r in rows:
        count[r['n']] = count.get(r['n'], 0) + 1
    for r in rows:   # 同一句拆成几行时写 7.2（material set 的写法）
        seen[r['n']] = seen.get(r['n'], 0) + 1
        spec_of.append(str(r['n']) if count[r['n']] == 1 else f"{r['n']}.{seen[r['n']]}")
    inside = [i for i, r in enumerate(rows) if (first is None or r['n'] >= first) and (last is None or r['n'] <= last)]
    if not inside:
        raise Bad(f'口播表里没有第 {first or 1} 到 {last or "最后"} 句。')
    filled = [rows[i]['n'] for i in inside if rows[i]['pic'].strip()]
    if filled and not replace:
        raise Bad(f'第 {"、".join(map(str, filled[:8]))}{"……" if len(filled) > 8 else ""} 句的画面格已经填了（共 {len(filled)} 句），没有铺。'
                  '要整段重铺加 --replace；只想铺还空着的那一段，用 --from、--to 圈出来。')
    kept = [i for i in inside if rows[i]['keep']]
    if not kept:
        raise Bad('这几句都标了「删」，没有要配画面的句子。')
    durs = [max(0.05, rows[i]['end'] - rows[i]['start']) + rows[i]['stop'] for i in kept]
    starts = lay(durs, len(panels))
    ends = starts[1:] + [len(kept)]
    head = {kept[s]: panels[k][1] for k, s in enumerate(starts)}
    changes = []
    for i in inside:
        want = head.get(i, '')
        if want != rows[i]['pic'].strip():
            changes.append(('画面', spec_of[i], want))
    layout = [(panels[k][1], kept[s], kept[e - 1], sum(durs[s:e])) for k, (s, e) in enumerate(zip(starts, ends))]
    return changes, layout, kept


def words(rows, layout, kept, skipped, missing, extra, rel, table=''):
    """回话：铺了几格、平均多长、格够不够、每格落在哪几句（多了只列头尾，全表在 格号表.tsv），再说下一步。"""
    secs = [d for *_x, d in layout]
    total = sum(secs)
    lab = lambda i: str(rows[i]['n'])   # noqa: E731
    say = [f'铺好了 {rel}：{len(layout)} 格铺到第 {lab(kept[0])} 到 {lab(kept[-1])} 句（留着的 {len(kept)} 句，原录音约 {total:.0f} 秒），'
           f'平均一格 {total / len(layout):.1f} 秒，最短 {min(secs):.1f} 秒，最长 {max(secs):.1f} 秒。']
    if total / len(layout) > LONG:   # 格不够时明说差几格、有哪几条路
        need = math.ceil(total / LONG)
        say.append(f'格不够：{len(layout)} 格要撑 {total:.0f} 秒，平均每格 {total / len(layout):.1f} 秒，超过 {LONG:g} 秒；每格不超过 {LONG:g} 秒要 {need} 格，差 {need - len(layout)} 格。'
                   '办法：切错或切得太粗的页用 panels split 手切细一点再铺；或者让一格在后面再出现一次（material set 画面 句=格名）；或者长句中间写 格名|原录音第几秒 换格。')
    if skipped:
        say.append('没铺的：' + '；'.join(skipped[:12]) + ('……' if len(skipped) > 12 else '') + '。')
    if missing:
        say.append(f'清单里有、项目里找不到的格：{"、".join(missing[:10])}，没铺。')
    if extra:
        say.append(f'格子比句子多，后面 {len(extra)} 格没铺上：{"、".join(extra[:10])}{"……" if len(extra) > 10 else ""}。'
                   '一句话长、要说到一半换图，写 格名|原录音第几秒。')
    say.append('每格从哪句起、到哪句（秒是原录音里这几句的长短）' + (f'，{len(layout)} 格只列头尾，全部在 {table}：' if len(layout) > 20 and table else '：'))
    shown = layout if len(layout) <= 20 or not table else layout[:15] + [None] + layout[-5:]
    for item in shown:
        if item is None:
            say.append(f'  ……中间 {len(layout) - 20} 格见 {table}')
            continue
        name, a, b, d = item
        span = lab(a) if a == b else f'{lab(a)}-{lab(b)}'
        say.append(f'  {name}　第 {span} 句　{d:.1f} 秒　「{rows[a]["text"][:14]}」')
    long_ = [f'{name}（{d:.0f} 秒）' for name, _a, _b, d in layout if d > LONG]
    if long_:
        say.append(f'停超过 {LONG:g} 秒的：{"、".join(long_[:10])}。在中间那句上换一格，或者写 格名|原录音第几秒。')
    say.append(f'这是照读的顺序平均铺的，没看画面。对着格子总览和口播，只改配得不对的几句：material set {rel} 画面 句=格名（后面的句子空着就接着用这一格）。'
               f'改完 material build {rel}；口播放上时间线以后 material build {rel} --ep 集名。')
    return '\n'.join(say)
