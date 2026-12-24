"""用户在后期页处理过（打码、去水印这类）、这次照成员写的原因用了没处理过的画面：出好以后回给成员的话，和交片时软件自己对用户说的话。
是哪几秒由出片前那一道算（shell/cut/post-guard.cjs），每出一次片、每导一次工程（draftout、nleout、deliver 的 mended.py）在用户文件夹里记一行，没有露着的也记，这里只念。"""
import hashlib
import json
import os
from pathlib import Path


NOUN = dict(jianying='剪映草稿', nle='剪辑工程', pr='剪辑工程', board='分镜表')   # 别的都是成片

RAW = '你在后期页处理过，这次用的是没处理过的原画面'
OLDER = '这次用的是工程文件夹里原来的那份画面，和后期页现在的不是同一份，发出去之前请先看一眼'   # 后期重做过，照成员写的原因用了工程文件夹里原来的那一份


def _span(r):
    return f'第 {r["from"]:g} 秒到 {r["to"]:g} 秒的「{r["file"]}」'


def said(rows, trial=False):
    """出好以后回给成员的，一处一行。试看片用户看不到，不说后半句。"""
    return [f'{_span(r)}放的是没处理过的原画面，已按你写的原因导出：「{r.get("why") or ""}」。' + ('' if trial else '这句原因会原样给用户看。') for r in rows or [] if isinstance(r, dict)]


def tells(work, started, reply=''):
    """这件活里出过的，软件自己对用户说的那一段；没有就是空。默认都说：成片后来改了名、挪进别的文件夹、加了封面盖回去，用户拿到的还是那条。
    只有后来又出过一次顶替了它才不说：同名的后一次；或者同一集、同一种的后来又整条出过，而旧的那个文件已经不在原处，或者回话里交的是后来那条。"""
    top = os.environ.get('CREATOR_USER_DIR', '').strip()
    if not top:
        return ''
    key = hashlib.sha256(os.path.normcase(str(Path(work).resolve())).encode('utf-8')).hexdigest()[:16]   # 和 shell/post-store.cjs 的 keyOf 同一个算法
    last = {}
    try:
        lines = (Path(top) / '后期决定' / key / '用了没处理过的.jsonl').read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return ''
    for line in lines:
        try:
            e = json.loads(line)
            e = dict(at=float(e['at']), what=str(e['what']), file=str(e['file']), ep=str(e['ep']), part=e.get('part') is True,
                     rows=[f'{_span(r)}，{OLDER if r.get("older") else RAW}。成员写的原因：「{r.get("why") or ""}」。' for r in e['rows']])
        except (ValueError, KeyError, TypeError, AttributeError):   # 写了一半的行
            continue
        if e['at'] >= started - 1:
            last.pop((e['what'], e['file']), None)
            last[e['what'], e['file']] = e
    films = [dict(e, name=e['file'].split('/')[-1]) for e in last.values()]
    given = [e['name'] in (reply or '') for e in films]
    out = []
    for i, e in enumerate(films):
        later = [k for k in range(i + 1, len(films)) if (films[k]['ep'], films[k]['what'], films[k]['part']) == (e['ep'], e['what'], False)]
        if later and (not (Path(work) / e['file']).exists() or not given[i] and any(given[k] for k in later)):
            continue
        out += [f'{NOUN.get(e["what"], "成片")}「{e["name"]}」{x}' for x in e['rows']]
    return '\n'.join(dict.fromkeys(out))
