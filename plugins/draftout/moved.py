"""「后期」文件夹被改了名，里面打过的码、去过的水印照样要认得出来，不然没遮的原片会跟着草稿出去。

masked.py 只看「后期」这个名字，它和别的几个插件里的内容一字不差，不在那里改。这里只补一样：项目最外面别的文件夹里也有后期的记录时，
照同一套规矩判那几秒。画面里已经带着同一种遮挡的不算露；现在的「后期」里还留着同一件、也做出了成片的，由 masked.py 判。"""
import functools
import re
import stat
from pathlib import Path

from . import masked


def _linked(path):
    info = path.lstat()
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003


def _said(folder):
    """用户对这一件点了什么，和 masked._said 同一个判法。没有成片、又没点过「用」的回 None。"""
    film = folder / '成片.mp4'
    try:
        said = masked._json(folder / '你的决定.json')
        if film.is_file():
            return said.get('state') if said.get('output_sha256') == masked._sha(film) else ''
        return '用' if said.get('state') == '用' else None
    except masked.BROKEN:
        return '' if film.is_file() else None


def _root(work, home, spec, deep=0):
    """它遮的是哪份素材的哪几秒。接着同一个文件夹里别的几件做的，一层层数下去。"""
    src, rng = spec['source'], spec['range']
    lo = float(rng['first']) - float(src.get('start') or 0)
    hi = lo + float(rng['frames']) * float(rng['frame_dur'])
    name = masked._name(src['file'])
    if name and deep < 64 and (home / name / '活.json').is_file():
        inner = masked._json(home / name / '活.json')
        under = _root(work, home, inner, deep + 1)
        if ((inner.get('intent') or {}).get('time') or {}).get('mode', '不变') != '不变':   # 变过速的，秒数对不上：整段都算
            return under
        return dict(under, lo=under['lo'] + lo, hi=min(under['hi'], under['lo'] + hi))
    return masked._roots(work, src['file'], lo, hi, src['sha256'], src.get('size') or 0, src.get('quick') or '')[0]


def ident(folder, spec):
    """剪辑页认这一件用的编号，和 shell/cut/post.cjs 的 scan 同一个认法：单把这一个文件夹改了名的，还是记录里写的那个。"""
    old = str(spec.get('id') or '')
    return old if old != folder.name and re.fullmatch(r'\d{3,}(?:_.+)?', old) and not (folder.parent / old).exists() else folder.name


def _backup(work, folder):
    """读不出记录的这一件，是不是现在「后期」里同名那一件的备份：成片一字节不差，现在那一件的记录又好好的。"""
    now = work / masked.HOME / folder.name
    try:
        _key(masked._spec(work, folder.name))
        return masked._sha(folder / '成片.mp4') == masked._sha(now / '成片.mp4')
    except masked.BROKEN:
        return False


def _key(spec):
    return masked._hides(spec), spec['source']['sha256'], [float(spec['range'][k]) for k in ('first', 'frames', 'frame_dur')]


@functools.lru_cache(maxsize=4)
def jobs(work):
    """别的文件夹里还作数的每一件遮挡。读不出来的 root 是空的：看不出遮的是哪几秒。一次导出只找一遍，run() 开头清掉。"""
    out = []
    for home in sorted(work.iterdir()):
        try:
            if home.name.startswith('.') or home.name == masked.HOME or not home.is_dir() or _linked(home):
                continue
            files = sorted(home.glob('*/活.json'))
        except OSError:
            continue
        for file in files:
            folder, said = file.parent, _said(file.parent)
            row = dict(home=home.name, name=folder.name, kind='', root=None, near=0., used=said == '用', id=folder.name)
            if said in (None, '退回'):
                continue
            try:
                spec = masked._json(file)
                if not (kind := masked._hides(spec)):
                    continue
                try:
                    # 现在那一件还没做出成片的（正在做、断在半路），masked.py 当它没有：不能指望它，照旧看这一件
                    if _key(masked._spec(work, folder.name)) == _key(spec) and _backup(work, folder):
                        continue
                except masked.BROKEN:   # 现在的「后期」里没有这一件
                    pass
                rng = spec['range']
                row.update(kind=kind, id=ident(folder, spec), root=_root(work, home, spec), near=2e-6 + float(rng['frames']) * 5e-10, step=float(rng['frame_dur']))
            except masked.BROKEN:
                if _backup(work, folder):   # 只是备份里这份记录坏了，照现在的那一件看
                    continue
            out.append(row)
    return out


def bare(work, media, start=0., seconds=None):
    """media 的这几秒里，别的文件夹里做过、画面里又没带着的是哪几件：[(哪一件, 从, 到)]，用 media 自己的秒数。说不准的整段都算。"""
    work = Path(work)
    found = jobs(work)
    if not found:
        return []
    top, end = work.resolve(), start + (seconds if seconds is not None else 1e12)
    out = []
    try:
        rel = (top / media).resolve().relative_to(top).as_posix()
        roots = masked._roots(work, rel, start, end)
        for r in roots:
            kinds = {masked._hides(masked._spec(work, x)) for x in masked._covered(work, r['chain'])}
            for job in found:
                its = job['root']
                if its is None:
                    out.append((job, start, end))
                    continue
                near = min(.49 * job['step'], .49 * (r['hi'] - r['lo']), job['near'])
                if its['lo'] >= r['hi'] - near or its['hi'] <= r['lo'] + near or job['kind'] in kinds:
                    continue
                if r['file'].casefold() == its['file'].casefold() or masked._same(work, r, its):
                    a, b = start + its['lo'] - r['lo'], start + its['hi'] - r['lo']   # 放的是处理好的成片时，换算成成片自己的秒数
                    out.append((job, max(start, a), min(end, b)) if len(roots) == 1 and r['exact'] else (job, start, end))
    except masked.BROKEN:
        return [(job, start, end) for job in found]
    return out


def said(work, media, job):
    """安装包停下来时说的话。"""
    name = Path(media).name
    why = (f'{name} 里有几秒在后期页处理过（{job["kind"]}），可是那一件现在在「{job["home"]}」文件夹里，软件只认「后期」这个名字，没法换成处理好的画面。' if job['root']
           else f'「{job["home"]}/{job["name"]}」的记录读不出来，没法确认 {name} 里有没有没遮好的画面。')
    return f'{why}先不导，免得露出没处理过的原画面。{how(work, job)}放好以后再导一次。'


def how(work, job):
    """请用户怎么放回去。"""
    if (Path(work) / masked.HOME / job['name']).exists():   # 编号占着，挪不进去
        return (f'「后期」里已经有同名的「{job["name"]}」，「{job["home"]}」里的这一件挪不回去。请用户在后期页把那几秒重新遮好，点「用这一版」。'
                + ('' if job['root'] else f'再把「{job["home"]}」里的「{job["name"]}」挪到项目外面。'))
    if (Path(work) / masked.HOME).is_dir():
        return (f'请用户把「{job["home"]}」里的「{job["name"]}」文件夹挪回「后期」里。'
                '那几秒已经在现在的「后期」里重新遮过的，不用挪，请用户在后期页对新的那一件点「用这一版」。')
    return f'请用户把「{job["home"]}」文件夹的名字改回「后期」。'
