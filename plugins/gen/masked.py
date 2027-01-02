"""素材里哪几秒打过码、去过水印、消除过东西，要拿这份素材另外做一份新文件时，怎么让遮住的地方跟着走。

- dressed：要用的这几秒遮过，就改用遮好的那份成片，回话里说一句带着哪几件；带不了的说清楚为什么、怎么办。没遮过的原样交回，一句不说。
- laid：遮挡只盖着其中几秒、或者前后换了几件的，回每一份遮好的成片要铺在新文件的哪几秒（会自己合画面的命令用：切片段）。
- note_from：新文件做好以后记一笔它是哪份素材的哪几秒，放上时间线、导出时认得出里面有没有带着遮挡。

规矩只有一条：说带着某件遮挡，要一层层往下核到每一件现在的那一份，指纹对得上才算。对不上、读不出、没记指纹的，一律当没带着，照实说，不猜（_roots 的 chain 和 stale、_covered、_same）。

只看项目里 后期/<编号>/活.json 和 .creator/来历/。cut、clips、gfx、cover、post 各有这一份，内容一字不差（有考题核对）：插件之间不能互相引用。
"""
import uuid
import functools
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

HOME = '后期'
FROM = '.creator/来历'
HIDES = {'打码': '码会没', '去水印': '水印会回来', '消除': '擦掉的东西会回来', '去掉': '去掉的东西会回来'}
BIG = 200 << 20   # 比这大的素材不为了记一笔来历整份读一遍：记大小加头、中、尾几段的指纹（_quick），两边都有就照它比
WAIT = 60   # 成片重做过还没查的，软件自己补查，最多在这里等这么多秒；没查完的接着查，下次来就有结果
BROKEN = (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError)   # 活.json 读不出来、少东西、套了几千层


def _name(media):
    """后期/<编号>/成片.mp4 里的编号，抠像出的那一层也算（它才是放上时间线的）；不是后期做出来的回空的。"""
    hit = re.fullmatch(rf'{HOME}/([^/]+)/(?:成片\.mp4|人物层\.mov)', str(media), re.I)
    return hit[1] if hit else ''


def _sha(path):
    at = Path(path).stat()
    if abs(time.time_ns() - at.st_mtime_ns) < 3_000_000_000:   # 刚写好的：同一瞬间又换成一样大的，时间看不出来，从头读
        return _read.__wrapped__(str(path), at.st_size, at.st_mtime_ns)
    return _read(str(path), at.st_size, at.st_mtime_ns)


@functools.lru_cache(maxsize=256)
def _read(path, size, changed):
    """整份读一遍算指纹。一次命令里问好几遍的只读一次；大小、修改时间变了就重算。"""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def _quick(path):
    """大文件的指纹：大小，加上均匀取的五段各 1 MB（第一段是开头，最后一段是结尾）。shell/cut/post-footage.cjs 的 quick 是同一种算法。"""
    at = Path(path).stat()
    return _parts(str(path), at.st_size, at.st_mtime_ns)


@functools.lru_cache(maxsize=256)
def _parts(path, size, changed):
    h, one = hashlib.sha256(str(size).encode()), 1 << 20
    with open(path, 'rb') as f:
        for k in range(5):
            f.seek(max(0, size - one) * k // 4)
            h.update(f.read(one))
    return h.hexdigest()


def _json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def _spec(work, name):
    try:
        return _json(Path(work) / HOME / name / '活.json')
    except BROKEN as exc:
        raise ValueError(f'后期/{name}/活.json 读不出，请恢复这份记录或重做这件后期') from exc


def _kind(spec):
    return str(spec.get('note') or '').split(' ')[0]


def _hides(spec):
    """这一件是不是遮挡：打码、去水印、消除，和自己写脚本声明了「去掉」的。是就回叫什么，不是回空的。"""
    kind = _kind(spec)
    return kind if kind in HIDES else '去掉' if (spec.get('intent') or {}).get('what') == '去掉' else ''


def _script(work, name):
    return next((p for p in (Path(work) / HOME / name / '做.py', Path(work) / '.creator/scratch' / HOME / name / '做.py') if p.is_file()), None)


def _run(work, name):
    """这一件最近一次开跑的记录（工具包 job.py 的 _begin 记的）：dict(n 第几次, script, spec 照的是哪一份, at 什么时候, end 成、断，空的是没有下文)。没记过的（以前的版本）、读不出来的回空的。"""
    try:
        got = _json(Path(work) / '.creator/scratch' / HOME / name / '开跑.json')
        return got if isinstance(got['n'], int) and got['n'] > 0 else {}
    except BROKEN:
        return {}


def _tag(work, name):
    """这一刻的要求是哪一版：遮哪份素材的哪几秒、框在哪（活.json），怎么做（做.py），第几次跑（没有下文的多一个问号，后来有了下文就是另一版）。
    哪一样变了都是新的一版：用户点的「不用遮了」「退回」、后来那件写明的重做（took），只对那一版算数。shell/cut/post-undone.cjs 的 tagOf 是同一套。"""
    script, run = _script(work, name), _run(work, name)
    # 新记录把本次的标记和脚本一起算。旧记录没有标记，沿用原来的写法。
    code = _sha(script) if script else ''
    if run.get('stamp'):
        code = hashlib.sha256((code + '|' + run['stamp']).encode()).hexdigest()
    return _sha(Path(work) / HOME / name / '活.json')[:16] + '|' + code[:16] + (f'|{run["n"]}{"" if run.get("end") else "?"}' if run else '')


def _unread(work):
    """后期里有成片、记录（活.json）却读不出来的是哪几件：写坏了，或者正被占着。看不出它遮没遮、遮的是哪几秒，不能当成没有。用户退回了的不算。"""
    out = []
    for d in sorted((Path(work) / HOME).glob('*')):
        if not (d / '成片.mp4').is_file() or not (d / '活.json').exists() or _said(work, d.name) == '退回':
            continue
        try:
            spec = _spec(work, d.name)
            if _hides(spec) or spec.get('auto'):
                [float(spec['range'][k]) for k in ('first', 'frames', 'frame_dur')], spec['source']['file'], spec['source']['sha256']
        except BROKEN:
            out.append(d.name)
    return out


# ---- 从素材另外做出来的新文件：是哪份素材的哪几秒 ----
def note_from(work, made, pieces, how, bared=()):
    """记一笔：made 是刚做出来的新文件（项目里的相对路径），pieces 是它从头到尾用了哪几截：dict(file, from 素材第几秒起, at 新文件第几秒起, long 在新文件里多长, speed)。bared 是记录读不出来、写了原因没带的那几件。记不下来必须通知调用方。"""
    try:
        path = Path(work) / made
        sha, rows = _sha(path), []
        for p in pieces:
            low = Path(work) / p['file']
            big = low.stat().st_size > BIG
            rows.append(dict(file=p['file'], sha256='' if big else _sha(low), size=low.stat().st_size, **({'quick': _quick(low)} if big else {}), **{k: round(float(p[k]), 6) for k in ('from', 'at', 'long', 'speed')}))
            if p.get('whole'):
                span = float(p.get('seconds', p['long'] * p['speed']))
                if not 0 < span < math.inf:
                    raise ValueError('背景时长不明确')
                rows[-1].update(whole=True, seconds=span)
        home = Path(work) / FROM
        home.mkdir(parents=True, exist_ok=True)
        note = home / f'{sha[:16]}.json'
        half = note.with_name(f'.{note.stem}.{uuid.uuid4().hex}.写到一半')   # 先写旁边再换名：断电、盘满了也不会留下半份
        half.write_text(json.dumps(dict(kind='creator.from', version=1, how=how, sha256=sha, size=path.stat().st_size, pieces=rows, **({'bared': list(bared)} if bared else {})), ensure_ascii=False, indent=1), encoding='utf-8')
        # Windows 上同时登记或读取同一份时，文件可能短暂不允许替换。
        for delay in (.02, .05, .1, .2, None):
            try:
                os.replace(half, note)
                break
            except PermissionError:
                if delay is None:
                    raise
                time.sleep(delay)
    except BROKEN as exc:
        raise OSError('素材来历没能保存，请检查项目内的 .creator/来历 后重试。') from exc


def _note(work, media, sha=''):
    """这份素材是从别的素材做出来的：做它的时候记的那一笔（note_from）。没记过的回空的。sha 是已经知道的指纹，不知道就先比大小再算。"""
    home, path = Path(work) / FROM, Path(work) / str(media)
    for f in [home / f'{sha[:16]}.json'] if sha else sorted(home.glob('*.json')) if home.is_dir() else []:
        try:
            got = _json(f) if f.is_file() else {}
            if got.get('kind') == 'creator.from' and (got['sha256'] == sha if sha else path.stat().st_size == got['size'] and _sha(path) == got['sha256']):
                if not isinstance(got['pieces'], list) or not got['pieces'] or got.get('how') == '并排' and len(got['pieces']) < 2:
                    raise ValueError('片段来历不完整')
                return got
            if got.get('kind') == 'creator.from' and got.get('sha256', '')[:16] == f.stem:
                continue
        except BROKEN:
            pass
        # 只拦住指纹和坏记录对得上号的素材。旧项目从未登记过的图片可以照用。
        if f.exists() and f.stem == (sha or _sha(path))[:16]:
            raise ValueError(f'{media} 的来历读不出来')
    return {}


def _pieces(work, media, sha=''):
    """它用了哪几截。"""
    return _note(work, media, sha).get('pieces') or []


def _now(work, media, sha, size, quick):
    """上面记着它用的是 media 的哪一份（指纹），项目里现在放着的还是不是那一份。"""
    path = Path(work) / str(media)
    try:
        if sha:
            return _sha(path) == sha
        return bool(quick) and path.stat().st_size == size and _quick(path) == quick
    except BROKEN:
        return False


def _roots(work, media, lo, hi, sha='', size=0, quick='', chain=(), stale=(), exact=True, made=(), deep=0):
    """media 的第 lo 到 hi 秒（从文件开头数），一层层数下去是哪份素材的哪几秒。平常只有一条，就是原片；切片段、逐帧演示这类另外做出来的新文件，它自己一条，它用到的每一截素材再各一条（码可能就打在那一层上）。
    每一条：dict(file, sha 指纹、还没算过是空的, size, quick, lo, hi, chain 它上面核得上指纹的是哪几件后期, stale 再往下核不上的那几件（现在的已经不是当时用的那一份）,
    exact 秒数对不对得上, made 它上面隔着哪几份新文件, last 是不是最底下那一层)。第一条总是后期这一串底下的那份素材。"""
    name = _name(media)
    if name and name not in chain and name not in stale and deep < 64:
        spec = _spec(work, name)
        src, rng = spec['source'], spec['range']
        if stale or (deep and not _now(work, media, sha, size, quick)):   # 直接问的这一份就是现在的；往下每一层都要核
            stale = (*stale, name)
        else:
            chain = (*chain, name)
        first, long = float(rng['first']) - float(src.get('start') or 0), float(rng['frames']) * float(rng['frame_dur'])
        if ((spec.get('intent') or {}).get('time') or {}).get('mode', '不变') != '不变':   # 变过速的，秒数对不上了：整段都算
            lo, hi, exact = 0.0, long, False
        rows = _roots(work, src['file'], first + lo, first + min(hi, long), src['sha256'], src.get('size') or 0, src.get('quick') or '', chain, stale, exact, made, deep + 1)
        for bg in backgrounds(spec):
            if bg['file'] == media or str(media) in made:
                raise ValueError('背景重复引用自己')
            at = float(bg.get('start', 0))
            # 智能抠像可能循环，绿幕可能停在末帧。核整段背景，不能把前景上的码算给背景。
            rows += _roots(work, bg['file'], at, at + float(bg['seconds']), bg['sha256'], stale=stale,
                           exact=False, made=(*made, str(media)), deep=deep + 1)
        return rows
    out = []
    for p in _pieces(work, media, sha) if deep < 64 else []:
        a, b, k = max(lo, p['at']), min(hi, p['at'] + p['long']), p['speed']
        if b > a and p.get('whole'):
            out += _roots(work, p['file'], p['from'], p['from'] + p['seconds'], p['sha256'], p['size'],
                          p.get('quick') or '', chain, stale, False, (*made, str(media)), deep + 1)
        elif b > a:
            out += _roots(work, p['file'], p['from'] + (a - p['at']) * k, p['from'] + (b - p['at']) * k, p['sha256'], p['size'], p.get('quick') or '', chain, stale, exact, (*made, str(media)), deep + 1)
    return [dict(file=str(media), sha=sha, size=size, quick=quick, lo=lo, hi=hi, chain=list(chain), stale=list(stale), exact=exact, made=list(made), last=not out), *out]


def _covered(work, chain, only_auto=False):
    """画面里带着哪几件遮挡：一路上核得上的每一件，和它们写明重做的（post --redo，建活时逐帧核过遮的是同一处）。
    旧的那件后来又改过、又重跑过的不算重做：说不准遮的还是不是同一处。没记旧的是哪一份的（以前的版本），一样说不准，也不算。"""
    got = set(chain)
    for name in chain:
        try:
            spec = _spec(work, name)
            if only_auto and not spec.get('auto'):   # 提醒时只有自动合在一起的码照搬。普通重做由 unmade 逐帧验位置。
                continue
            for old in spec.get('redo') or []:
                was, home = (spec.get('took') or {}).get(old), f'{HOME}/{old}/'
                if was and _now(work, home + '活.json', was['spec'], 0, '') and _now(work, home + '成片.mp4', was.get('out') or '', 0, ''):
                    got.add(old)
        except BROKEN:
            continue
    return got


def _said(work, name):
    """用户在后期页对现在这一份成片点了什么：'用'、'退回'，还没点过、点的是旧的那份都是空的。没做出成片回 None。"""
    film = Path(work) / HOME / name / '成片.mp4'
    if not film.is_file():
        return None
    try:
        said = _json(film.parent / '你的决定.json')
        if said.get('state') == '退回' and said.get('asked') and said['asked'] != _tag(work, name):
            return ''
        return said.get('state') if said.get('output_sha256') == _sha(film) else ''
    except BROKEN:   # 用户还没点过
        return ''


def _withdrawn(work, name):
    """这一件没做成，用户自己在后期页点了「不用遮了」：记在用户文件夹里，照这一版的要求认。plugins/cut/unmade.py 的 _withdrawn 读的是同一份。"""
    top = os.environ.get('CREATOR_USER_DIR', '').strip()
    if not top:
        return False
    key = hashlib.sha256(os.path.normcase(str(Path(work).resolve())).encode('utf-8')).hexdigest()[:16]
    try:
        rows = json.loads((Path(top) / '后期决定' / key / '用原片.json').read_text(encoding='utf-8'))
        said = f'没做成|{name}|{_tag(work, name)}'
        return any(isinstance(x, list) and x and x[0] == said for x in rows)
    except BROKEN:
        return False


_LINE, _SEEN = threading.Lock(), {}
AGAIN = 60   # 没查完、没查成的只记这么多秒：同一步里不一遍遍地重试，下一次再用到它照样重新查
LIMIT = 1800   # 检查程序自己最多跑这么多秒，到了就退出，不会一直占着
RUN = ('import os, runpy, sys, threading; t = threading.Timer(float(sys.argv.pop(1)), os._exit, [1]); t.daemon = True; t.start(); '
       'runpy.run_module("plugins.post.checker", run_name="__main__", alter_sys=True)')


def _free(out):
    """没有检查程序正写着这张纸条，就把上一次留下的拿掉。Windows 上正写着的拿不掉；别的系统看空着的那张放了多久。"""
    try:
        if os.name != 'nt' and not out.stat().st_size and time.time() - out.stat().st_mtime < LIMIT:
            return False
        out.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return False
    return True


def _renew(work, name, film):
    """现在这一份成片（指纹 film）还没查过：软件自己补查一遍（post check 同一套程序），不用谁去点。查完了回空的，没查完、没查成的回一句差在哪。
    同一份只起一个检查，几个程序一起来问的等同一个；连排队一共等够 WAIT 秒还没完的先回去，检查接着跑。"""
    root = Path(__file__).resolve().parents[2]
    if name in os.environ.get('CREATOR_POST_CHECKING', '').split('|') or not (root / 'plugins/post/checker.py').is_file():
        return '还没查'
    home = os.path.normcase(str(Path(work).resolve()))
    out = Path(tempfile.gettempdir()) / f'creator_check_{hashlib.sha256(f"{home}|{name}|{film}".encode()).hexdigest()[:20]}.json'   # 检查程序说的话写在这里，空着的是还在查
    began, until, proc = time.time(), time.monotonic() + WAIT, None
    if not _LINE.acquire(timeout=WAIT):
        return '没查完'

    def over(said):
        _SEEN[out] = said, time.monotonic()
        return said
    try:
        said, at = _SEEN.get(out, ('', 0.))
        if said and time.monotonic() - at < AGAIN:
            if said != '没查完':
                return said
            until = 0.   # 刚等过一回：看一眼就回去
        while True:
            done, got = proc is not None and proc.poll() is not None, None
            try:
                if proc is not None or out.stat().st_mtime > began - .05:   # 以前留下的结果不算
                    got = json.loads(out.read_text(encoding='utf-8', errors='replace').strip().splitlines()[-1])
            except (OSError, ValueError, IndexError):   # 还没写、才写到一半
                pass
            if got is not None or done:
                break
            if proc is None and _free(out):
                try:
                    with out.open('x', encoding='utf-8') as f:
                        proc = subprocess.Popen([sys.executable, '-X', 'utf8', '-B', '-c', RUN, str(LIMIT), str(Path(work).resolve()), name, '--json'], cwd=root, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.DEVNULL,
                                                env=dict(os.environ, PYTHONIOENCODING='utf-8', CREATOR_POST_CHECKING='|'.join(filter(None, (os.environ.get('CREATOR_POST_CHECKING', ''), name)))),
                                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                except FileExistsError:   # 别的程序抢先了一步，等它的
                    pass
                except OSError:
                    return over('没查成：检查程序起不来')
            if time.monotonic() >= until:
                return over('没查完')
            time.sleep(.2)
        if isinstance(got, dict) and isinstance(got.get('passed'), bool):
            _SEEN.pop(out, None)
            try:
                if proc:
                    proc.wait(timeout=3)   # 话说完了还不退出的不等它
                out.unlink(missing_ok=True)
            except (subprocess.TimeoutExpired, OSError):
                pass
            return ''
        return over('没查成：' + (str(got['error']).replace(str(work), '').strip('。')[:200] if isinstance(got, dict) and got.get('error') else '检查程序出错退出了'))
    finally:
        _LINE.release()


CHANGED = '检查的时候成片又换过'


def _checked(work, name):
    """软件对现在这一份成片的检查：过了回空的；没过回「没过」；还没查、没查完、没查成的回一句差在哪。记录说的不是现在这一份（重新运行过、没跟着搬过来），先自己补查一遍再答。
    软件自己合的底（auto）不另外检查，照做完时记的那一份认。"""
    home, draft = Path(work) / HOME / name, Path(work) / '.creator/scratch' / HOME / name
    now = _sha(home / '成片.mp4')
    try:
        if _spec(work, name).get('auto') and _json(draft / '脚本.json')['film'] == now and _run(work, name).get('end') in (None, '成'):
            return ''
    except BROKEN:
        pass

    def read():
        try:
            got = _json(next(p for p in (home / '检查.json', draft / '检查.json') if p.is_file()))
            return {True: '', False: '没过'}.get(got['passed']) if got.get('output_sha256') == now and isinstance(got.get('passed'), bool) else None   # 没写明过没过的，当没查过
        except (StopIteration, *BROKEN):
            return None
    got = read()
    if got is None:
        why, film = _renew(work, name, now), home / '成片.mp4'
        if not film.is_file():
            return '不在'
        if _read.__wrapped__(str(film), 0, 0) != now:   # 等结果的工夫被换了：从头读一遍来比
            return CHANGED
        got = read()
        if got is None:
            return why or '还没查'
    return got


def _pending(work, name):
    """用户没点过头的这一件，现在这一份成片还没有检查结果：回差在哪一步。有结果的（过没过都算）、用户点过「用」或退回了的回空的。"""
    if _said(work, name) in (None, '用', '退回'):
        return ''
    got = _checked(work, name)
    return '' if got == '没过' else got


def _doubt(work, name, choice):
    """要遮的这一件，用户没点过「用」，现在能不能说准它遮好了。说得准的回空的；成片不在（还没做出来、停在半路、没跟着搬过来）回「不在」；在，可没有检查结果的回差在哪一步。
    用户退回了的、点过「不用遮了」的不算。"""
    film = Path(work) / HOME / name / '成片.mp4'
    now = _sha(film) if film.is_file() else ''
    if choice.get('state') == '退回' and (choice['asked'] == _tag(work, name) if choice.get('asked') else not now or choice.get('output_sha256') == now):
        return ''
    if not now:
        return '' if _withdrawn(work, name) else '不在'
    return _pending(work, name)


def _when(text):
    try:
        return datetime.fromisoformat(str(text).replace('Z', '+00:00')).timestamp()
    except (ValueError, OSError, OverflowError):
        return 0.


def _replaced(work, name, spec, source, root):
    """name 没有成片，可 root 这几秒后来另有一件盖得住：写明重做它的、查过了的；或者用户在那以后看过、点了「用」的。这样就不用停。"""
    asked, last = _sha(Path(work) / HOME / name / '活.json'), max(_when(spec.get('created')), float(_run(work, name).get('at') or 0))
    for d in (Path(work) / HOME).glob('*'):
        try:
            other = _spec(work, d.name) if d.name != name and (d / '成片.mp4').is_file() else {}
            if not _hides(other):
                continue
            said = _said(work, d.name)
            if said != '用' and (name not in (other.get('redo') or []) or ((other.get('took') or {}).get(name) or {}).get('spec') != asked or said == '退回' or _pending(work, d.name)):
                continue
            if said == '用' and name not in (other.get('redo') or []) and _when(_json(d / '你的决定.json').get('at')) < last:
                continue
            new, near = _roots(work, f'{HOME}/{d.name}/成片.mp4', 0., math.inf)[0], float(other['range']['frame_dur']) / 2
            if _same(work, new, source) and new['lo'] <= max(root['lo'], source['lo']) + near and new['hi'] >= min(root['hi'], source['hi']) - near:
                return True
        except BROKEN:
            continue
    return False


def _stop(name, doubt):
    """停下时说的话：哪一件，差在哪一步。"""
    no, film = name.split('_')[0], f'后期/{name}/成片.mp4'
    if doubt == '不在':
        return f'{film} 不在，这几秒遮好没有说不准。请先把 {no} 照原来的要求做完；不用遮了，请用户在后期页点「不用遮了」。'
    if doubt in ('没查完', CHANGED):
        return f'{film} 重新做过，软件正在检查，还没查完，这几秒先不能用。过一会儿再做这一步，查过了就接着用。'
    return f'{film} 现在这一份还没有检查结果（{doubt}），这几秒遮好没有说不准。请把 {no} 照原来的要求重新做一次，软件会自己再查。'


def selected_problem(work, media, start, seconds, without=()):
    """先按原片和时段认任务，再核对要读的成片：用户点过「用」的照他点的那一份，还没点过的照软件检查过的那一份（_doubt）。切片和取图共用。
    without：用户说了不用遮的那几件（切片段的 --without，写了原因），没点过「用」的不再为它停。"""
    roots = None
    for d in (Path(work) / HOME).glob('*'):
        decision, film, doubt = d / '你的决定.json', d / '成片.mp4', ''
        if not decision.is_file() and not (d / '活.json').is_file():
            continue
        try:
            bad = decision.name
            choice = _json(decision) if decision.is_file() else {}
            used, bad = choice.get('state') == '用', '活.json'
            if not used and (d.name in without or not (d / bad).is_file()):
                continue
            try:
                spec = _spec(work, d.name)
            except BROKEN:
                run = _run(work, d.name)
                if not used and 'note' in run and not _hides(dict(note=run['note'], intent=dict(what=run.get('what')))):   # 开跑时记着它不是遮挡
                    continue
                raise
            if not (_hides(spec) or spec.get('auto')):
                continue
            if roots is None:
                roots = _roots(work, media, start, start + seconds)
            source = _roots(work, f'{HOME}/{d.name}/成片.mp4', 0., math.inf)[0]
            held = lambda r: d.name in r['chain'] or d.name in r['stale']   # noqa: E731
            hit = [r for r in roots if held(r) or (r['lo'] < source['hi'] and source['lo'] < r['hi'] and
                                                   (r['file'].casefold() == source['file'].casefold() or _same(work, r, source)))]
            if not hit:
                continue
            bad = film.name
            if not used:
                doubt = _doubt(work, d.name, choice)
                if doubt == '不在':   # 软件自己合的底不在不要紧，几件码各自还在
                    hit = [r for r in hit if held(r) or not spec.get('auto') and not _replaced(work, d.name, spec, source, r)]
                if doubt and hit:
                    return _stop(d.name, doubt)
                continue
            if not film.is_file():
                return f'后期/{d.name}/成片.mp4 不见了。请恢复已选用的成片，或重新打码并选用。'
            if choice.get('output_sha256') != _sha(film):
                return f'{d.name}/成片.mp4 和选用时不同。请恢复原成片，或重新打码、核对后再选用。'
        except BROKEN as exc:
            if type(exc) is ValueError:
                return str(exc)
            return f'后期/{d.name}/{bad} 读不出。请恢复文件或关闭占用它的程序，再试。'
    return ''


def _failed(work, name):
    """用户没点过「用」，软件查过现在这一份成片、没过，或者还没有检查结果：遮没遮住说不准。"""
    try:
        said, spec = _said(work, name), _spec(work, name)
        if said in (None, '用'):
            return False
        return _refused(work, name) if said == '退回' or not (_hides(spec) or spec.get('auto')) else bool(_checked(work, name))
    except BROKEN:
        return True


def _refused(work, name):
    """软件查过现在这一份、没过。没查过的不算：退回了的、不是遮挡的用它。"""
    try:
        got = next(_json(p) for p in (Path(work) / HOME / name / '检查.json', Path(work) / '.creator/scratch' / HOME / name / '检查.json') if p.is_file())
        return got.get('passed') is False and got.get('output_sha256') == _sha(Path(work) / HOME / name / '成片.mp4')
    except (StopIteration, *BROKEN):
        return False


def _open(work, root):
    """它从素材的第几秒起遮着。画面比文件晚一点才开始、帧率又低的，成片从第一帧做起（post 的 lay_out）；合成台的活不管晚多少都这样（活.json 的 opens）。第一帧以前放出来的也是这一帧，算在它里面。"""
    spec = _spec(work, [*root['chain'], *root['stale']][-1])
    rng, start = spec['range'], float(spec['source'].get('start') or 0)
    asked, late = rng.get('asked'), float(rng['first']) - start
    if isinstance(asked, list) and (rng.get('from_head') or start <= 0.1) and float(asked[0]) < float(rng['first']) - 0.001 and (rng.get('opens') or late <= min(0.1, float(rng['frame_dur'])) + 1e-6) and abs(root['lo'] - late) <= 0.002:
        return min(root['lo'], max(0.0, float(asked[0]) - start))
    return root['lo']


def _masks(work):
    """项目里还作数的每一件遮挡：[dict(name, kind, spec, root 它打在哪份素材的哪几秒上, has 成片里带着哪几件, used 用户点过「用」, auto 软件合起来当底用的)]。"""
    out = []
    for d in sorted((Path(work) / HOME).glob('*')):
        try:
            spec = _spec(work, d.name)
            if not (_hides(spec) or spec.get('auto')) or (said := _said(work, d.name)) in (None, '退回'):
                continue
            root = _roots(work, f'{HOME}/{d.name}/成片.mp4', 0.0, float('inf'))[0]
            root['open'] = _open(work, root)
            out.append(dict(name=d.name, kind=_hides(spec), spec=spec, root=root, has=_covered(work, root['chain']), used=said == '用', auto=bool(spec.get('auto'))))
        except BROKEN:
            continue
    return out


def _same(work, one, two, sure=False):
    """两份素材是不是同一份。有指纹的照指纹；没有整份指纹的（很大的素材）照 _quick 比，再不行才整份算。
    文件找不着了、比不出来的，大小一样就当是同一份：多提醒一句不要紧，不能不说。sure：要拿另一份顶上去用的，比不出来一律不算。"""
    if one['sha'] and two['sha']:
        return one['sha'] == two['sha']
    try:
        size = [x['size'] or (Path(work) / x['file']).stat().st_size for x in (one, two)]
    except OSError:   # 没记过大小、文件也不在：什么都没有，不会是同一份
        return False
    try:
        if size[0] != size[1]:
            return False
        if not sure and one['file'].casefold() == two['file'].casefold():
            return True
        for x in (one, two):   # 直接问的这一份，现在放着的就是它；记下来的，先核现在放着的还是不是它
            if not x['sha'] and not x['quick'] and not x['size']:
                x['quick'] = _quick(Path(work) / x['file'])
        if one['quick'] and two['quick']:
            return one['quick'] == two['quick']
        for x, y in ((one, two), (two, one)):
            if x['sha']:
                continue
            for file in (x['file'], y['file']):   # 改过名的，照另一份写的地方找
                path = Path(work) / file
                if path.is_file() and path.stat().st_size == size[0] and (not x['quick'] or _quick(path) == x['quick']):
                    x['sha'] = _sha(path)
                    break
        if one['sha'] and two['sha']:
            return one['sha'] == two['sha']
    except BROKEN:
        pass
    return not sure


def _over(work, root, m, x):
    """这一截里 m 遮着的那几秒，x 从头到尾都带着它。"""
    near = float(m['spec']['range']['frame_dur']) / 2
    return x is not m and m['name'] in x['has'] and _same(work, x['root'], m['root']) and x['root']['lo'] <= max(root['lo'], m['root']['lo']) + near and x['root']['hi'] >= min(root['hi'], m['root']['hi']) - near


def _remade(work, root, m):
    """m 打在一份另外做出来的文件（切片段、补帧）上，那份文件后来用同一个名字重新做过：指纹对不上了，那处码不在现在这份里。
    只认软件自己记过来历的那一份；用户换了一份别的素材、两份素材对调了名字的，不算。"""
    was = m['root']
    if not was['sha'] or root['file'].casefold() != was['file'].casefold() or not (Path(work) / FROM / f'{was["sha"][:16]}.json').is_file():
        return False
    return (root['sha'] or _sha(Path(work) / root['file'])) != was['sha']


def _lost(work, root, masks, skip=()):
    """这一截里没带着的遮挡。秒数除不尽：叠着不到半帧的不算，够一帧就算（和做后期那边 tile_cover.py 的 missing 同一个标准）。"""
    have, out = _covered(work, root['chain']), []
    for m in masks:
        near = min(float(m['spec']['range']['frame_dur']) / 2, 0.6 * (root['hi'] - root['lo']))   # 定格、只有一两帧的：余量跟着变小
        if m['auto'] or m['name'] in have or m['name'] in skip or not (_same(work, root, m['root']) or _remade(work, root, m)) or m['root']['open'] >= root['hi'] - near or m['root']['hi'] <= root['lo'] + near:
            continue
        out.append(m)
    return [m for m in out if not any(_over(work, root, m, x) for x in out)]   # 已经被后来那件整个接过去的，只说后来那件；只接了其中几秒的，两件都说


def _thin(work, roots, masks, without=()):
    """以前的版本没做满的码：要管的那几秒里，后面（前面）有一截没做出来，正好落在 roots 这几秒里的是哪几件。后来 --redo 补上了的不算。
    和做后期那边带不带是同一套（post 的 checker.uncovered、carry.short）。"""
    out = {}
    for m in masks:
        rng, src, root = m['spec']['range'], m['spec']['source'], m['root']
        asked, start, whole = rng.get('asked'), float(src.get('start') or 0), float(src.get('duration') or 0)
        if m['auto'] or m['name'] in without or not root['exact'] or not (isinstance(asked, list) and len(asked) == 2 and all(isinstance(x, (int, float)) for x in asked)):
            continue
        (a, b), first, step = asked, float(rng['first']), float(rng['frame_dur'])
        last, until = first + float(rng['frames']) * step, start + whole if whole else None
        if start > 0.1 and not rng.get('from_head'):   # 更早的版本把从头数的秒直接当成帧的时间
            a, b = a if abs(a - start) <= 0.002 else a + start, b if until and b >= until - 0.02 else b + start
        b = b if until is None else min(b, until)
        holes = [(a, min(first, b))] if first - a > 0.1 + 1e-6 and not rng.get('opens') else []   # opens：前面那一截片源本来就没有画面
        if b - last > (0.1 + 1e-6 if until is not None and until - b <= 0.02 else step / 2 + 0.005):
            holes.append((max(last, a), b))
        holes = [(x - first + root['lo'], y - first + root['lo']) for x, y in holes]
        for z in masks:
            if z['name'] != m['name'] and m['name'] in z['has'] and m['name'] not in z['root']['chain'] and _same(work, z['root'], root):
                holes = [(p, q) for x, y in holes for p, q in ((x, min(y, z['root']['lo'])), (max(x, z['root']['hi']), y)) if q > p]
        if any(min(y, r['hi']) - max(x, r['lo']) > min(step / 2, 0.6 * (r['hi'] - r['lo'])) for r in roots if _same(work, r, root) for x, y in holes):
            out[m['name']] = m['kind']
    return out


def _plain(work, m):
    """这件的成片和它底下那份素材（root）除了遮住的地方都一样：一路上只有遮挡，声音没换，位置对得上。"""
    at = m['root']
    return at['exact'] and (m['spec']['intent'].get('sound') or {}).get('mode', '不变') == '不变' and all(
        _hides(s) or s.get('auto') for s in (_spec(work, x) for x in (*at['chain'], *at['stale'])))


def _left(work, m):
    """拿 m 的成片去用时说它叫什么。软件检查没过的，它是接着用户退回了的那件做的、那一处还在画面里的，要说清。"""
    fail = [x for x in dict.fromkeys((m['name'], *sorted(m['has']))) if _failed(work, x)]
    back = [x for x in m['root']['chain'] if x != m['name'] and _hides(_spec(work, x)) and _said(work, x) == '退回']
    return m['name'] + (f'（{"、".join(fail)} 软件检查没过，遮没遮住要先看一眼）' if fail else '') + (f'（里面还留着用户退回了的 {"、".join(back)}：不要它，就直接拿 {m["root"]["file"]} 把 {m["name"]} 重做一次，加上 --redo {m["name"].split("_")[0]}）' if back else '')


def _meet(here, a, b, step):
    """这一截（a 到 b，不到一帧半）里要遮的两件，是不是真的前后接着打：一件到这里结束，另一件从这里开始。"""
    return len(here) == 2 and any(x is not y and x['root']['hi'] <= b + step / 2 and y['root']['lo'] >= a - step / 2 for x in here for y in here)


def laid(work, media, start, seconds):
    """直接拿原片做、遮挡只盖着这几秒里的一截，或者前后换了几件的：回 (要一层层铺上去的, 带着哪几件)。
    每一层：dict(file 遮好的成片, at 它的第 0 秒放在新文件的第几秒（可以是负的）, 从, 到 新文件的哪几秒用它)。几个数都已经往前挪了不到一帧，铺的时候取显示时间不晚于这一帧的最后一张就对。从、到说的是这一份自己的帧挪过以后的时间。a、b 是没挪过的（真遮着新文件的哪几秒），起 是它的第 0 秒本来对着新文件的第几秒：记来历用这三个。
    同一刻有几件码的，要有一份里都带着才行；只有前后接着打的两件，接头那一帧可以只铺一件，那一层多一个 缺：[[新文件第几秒, 没遮的是哪几件]]。认不准回 ([], [])，照 dressed 说的办。"""
    try:
        masks = _masks(work)
        roots = _roots(work, media, start, start + seconds) if masks else []
        r = roots[0] if len(roots) == 1 else {}   # 素材自己又是另外做出来的，不在这里铺
        if not r or r['chain'] or r['stale'] or not r['exact'] or r['file'] != str(media):
            return [], []
        near = [m for m in masks if m['root']['lo'] < r['hi'] and m['root']['hi'] > r['lo'] and _same(work, r, m['root'])]
        if any(_remade(work, r, m) for m in _lost(work, r, masks)):   # 有一件对不上现在这份了：不能只铺别的几件
            return [], []
        want = [m for m in near if not m['auto']]
        fit = lambda m: _plain(work, m) and _same(work, r, m['root'], sure=True)   # noqa: E731
        if not want or not all(fit(m) for m in want):
            return [], []
        films = [m for m in near if fit(m)]
        cuts, rows = sorted({r['lo'], r['hi'], *(min(r['hi'], max(r['lo'], m['root'][k])) for m in want for k in ('lo', 'hi'))}), []
        for a, b in zip(cuts, cuts[1:]):
            here = [m for m in want if m['root']['lo'] <= a and m['root']['hi'] >= b]
            step = float((here or want)[0]['spec']['range']['frame_dur'])
            if not here:
                continue
            fits = [m for m in films if m['root']['lo'] <= a + 0.002 and m['root']['hi'] >= b - 0.002 and all(x['name'] in m['has'] for x in here)]
            seam = not fits and b - a >= step / 2
            if not fits and (not seam or b - a < step * 1.5 and _meet(here, a, b, step)):   # 紧挨着的两段都带上了切点那一帧
                fits = here
            if not fits:
                return [], []
            m = rows[-1]['m'] if rows and any(rows[-1]['m'] is x for x in fits) else max(fits, key=lambda m: (not m['auto'], len(m['has']), m['name']))
            if rows and rows[-1]['m'] is m and rows[-1]['b'] >= a - 0.002:
                rows[-1]['b'] = b
            else:
                rows.append(dict(m=m, a=a, b=b, seam=[]))
            if seam:
                rows[-1]['seam'].append([round(a - r['lo'], 6), [x['name'] for x in here if x['name'] not in m['has']]])
        out = []
        for i, x in enumerate(rows):
            rng = _spec(work, x['m']['root']['chain'][-1])['range']
            step = float(rng['frame_dur'])
            early = step - 0.002 if rng.get('fill') is not None else step / 2   # 有补帧的那种，一格放的是那一刻正显示着的那一帧，比原片那一帧晚不到一帧
            joined = i + 1 < len(rows) and rows[i + 1]['a'] <= x['b'] + 0.002 or x['m']['root']['hi'] > x['b'] + step / 2   # 后面紧接着另一份的，和这一份自己还有后文的，多铺一帧，收尾那一下不露空
            out.append({'file': f'{HOME}/{x["m"]["name"]}/成片.mp4', 'at': round(x['m']['root']['lo'] - r['lo'] - early, 6),
                        '从': round(x['a'] - r['lo'] - early, 6), '到': round(x['b'] - r['lo'] - early + (step if joined else 0), 6),
                        'a': round(x['a'] - r['lo'], 6), 'b': round(x['b'] - r['lo'], 6), '起': round(x['m']['root']['lo'] - r['lo'], 6), **({'缺': x['seam']} if x['seam'] else {})})
        return out, [_left(work, m) for m in want]
    except BROKEN:
        return [], []


def compared(work, media, start=0., seconds=1e12, masks=None):
    """media 是不是拿一份素材和它自己遮好的成片并排、看处理前后的（gfx pair 记的来历）。是就回 (遮好的是哪份成片, 另一边没遮的是哪几件)，不是回 None。
    那一边是特意没遮的，照原来的命令重做还是那样：要它不露，只能直接拿遮好的那份，或者两边都用遮好的重做一份。"""
    try:
        note = _note(work, media)
        if note.get('how') != '并排' or len(note['pieces']) != 2:
            return None
        masks, sides = _masks(work) if masks is None else masks, []
        for p in note['pieces']:
            lo, hi = (p['from'] + (min(max(t, p['at']), p['at'] + p['long']) - p['at']) * p['speed'] for t in (start, start + seconds))
            rows = _roots(work, p['file'], lo, hi, p['sha256'], p['size'], p.get('quick') or '', deep=1) if hi > lo else []
            sides.append((p['file'], [m['name'] for r in rows for m in _lost(work, r, masks)], {x for r in rows for x in _covered(work, r['chain'])}))
        for (_, lost, _), (film, short, has) in (sides, sides[::-1]):
            if lost and not short and has.issuperset(lost):
                return film, list(dict.fromkeys(lost))
    except BROKEN:   # 认不出来就照平常的话说，该停的照停
        pass
    return None


def dressed(work, media, start, seconds, what='补帧', *, strict=False, without=()):
    """要拿这几秒去另外做一份新文件（what 叫什么：补帧、切）：前面打过的码、去过的水印要跟着走。回 (改用哪份素材, 从它的第几秒起, 带着哪几件, 带不了时要说的话)。没遮过的原样交回，一句不说。
    要遮的那件成片不在、或者还没有检查结果的，不能说一句就交回去，抛 ValueError；without 是用户说了不用遮的那几件，不为它停。"""
    if not strict and (issue := selected_problem(work, media, start, seconds, without)):   # strict 是 safe 来问的，已经核过
        raise ValueError(issue)
    try:
        masks = _masks(work)
        roots = _roots(work, media, start, start + seconds) if masks else []
        lost = list({m['name']: m for r in roots for m in _lost(work, r, masks)}.values())
        half = _thin(work, roots, masks) if what != '切' else {}   # 切片段自己另外看，那边是不交
        if half:
            every, nos = {**half, **{m['name']: m['kind'] for m in lost}}, '、'.join('--redo ' + x.split('_')[0] for x in half)
            return media, start, list(every), (f'这几秒做过 {"、".join(f"{x}（{k}）" for x, k in every.items())}，{"、".join(half)} 当时没做满，这里有一截没做出来，{what}没能带上，遮住的东西会露出来。'
                                               f'要遮着：先照原来的要求把没做满的从头到尾重做一次，加上 {nos}，再{what}。用户说不用遮，才照这样用。')
        if not lost:
            return media, start, [], ''
        names, at, later = [m['name'] for m in lost], roots[0], ''
        old = list(dict.fromkeys(m['name'] for r in roots for m in lost if _remade(work, r, m)))   # 对不上现在这份了的：别的码的成片里没有它，不能拿来顶
        # 找一件码，它是拿同一份素材（at）做的、盖得住这几秒：换成它的成片以后，照同一条规矩再数一遍，一件都不少才换
        if not old and at['exact'] and all(_hides(s) or s.get('auto') for s in (_spec(work, x) for x in (*at['chain'], *at['stale']))):   # 底下做过防抖这类的，换成码那份就丢了那一处
            for m in sorted(masks, key=lambda m: (_left(work, m) != m['name'], m['auto'], m['name'])):   # 里面留着退回了的那处的、检查没过的，别的都不行才用
                rng = m['spec']['range']
                its, near = m['root'], float(rng['frame_dur']) * 1.5
                if strict and (its['lo'] > at['lo'] + .000001 or its['hi'] < at['hi'] - 2e-6 - float(rng['frames']) * 5e-10):   # 帧长只记九位小数，帧数多了结尾会差几微秒
                    continue
                began = its['open'] if what != '切' and (at['hi'] <= its['lo'] + near / 1.5 or its['lo'] - its['open'] <= near / 1.5) else its['lo']   # 只看第一帧以前那一截的，或者错开不到一帧的，才拿它的第 0 秒顶上；再长的，后面的画面会整段早一截
                if any(_pending(work, x) for x in its['chain'] if _hides(_spec(work, x))) or not _plain(work, m) or not _same(work, at, its, sure=True) or its['hi'] < at['hi'] - near:
                    continue
                if began > at['lo'] + 0.002:
                    fit = math.ceil((start + began - at['lo']) * 100 - 0.001) / 100   # 前面这一小截没有画面：从第一张画面起取，看带不带得上
                    if its['open'] <= at['lo'] + 0.002 and fit < start + seconds and not later and not dressed(work, media, fit, start + seconds - fit, what)[3]:
                        later = f'{media} 的画面从第 {fit:g} 秒才开始，前面只有声音。从 {fit:g} 秒起{what}就能带上，画面一张不少。'
                    continue
                film, on = f'{HOME}/{m["name"]}/成片.mp4', max(0.0, at['lo'] - its['lo'])
                got = _roots(work, film, on, on + seconds)
                keep = {x for r in roots for x in _covered(work, r['chain']) if _hides(_spec(work, x)) and _said(work, x) != '退回'}
                if not any(_lost(work, r, masks) for r in got) and keep <= {x for r in got for x in _covered(work, r['chain'])}:
                    return film, on, [_left(work, m) if x == m['name'] else x for x in names], ''
    except BROKEN:
        if strict:
            raise
        return media, start, [], ''
    said = '、'.join(f'{m["name"]}（{m["kind"]}）' for m in lost)
    made = [(r['made'][-1], r['file']) for r in roots if r['made'] and _lost(work, r, masks)]
    behind = [m for m in lost if any(x in m['root']['stale'] for x in names)]
    both = compared(work, made[0][0]) if made else None
    more = (later if later else
            f'{made[0][0]} 是看处理前后的并排，有一边特意没遮，照原来的命令重做还是那样。用 gfx pair 两边都写 {both[0]} 重做一份，拿它再{what}。' if both else
            f'{made[0][0]} 是从 {made[0][1]} 另外做出来的，做的时候还没有这几处。先照原来的命令把它重新做一次，软件会自动带上，再{what}。' if made else
            f'{"、".join(old)} 是打在以前那份 {media} 上的，{media} 后来重新做过，对不上了。先拿现在的 {media} 照原来的要求把这几处重新遮一遍（不写 --redo），再请用户在后期页把 {"、".join(old)} 点退回，再{what}。' if old else
            f'{behind[0]["name"]} 是接着以前那一份 {"、".join(x for x in behind[0]["root"]["stale"] if x in names)} 做的，那一件后来重做过：先拿 {HOME}/{[x for x in behind[0]["root"]["stale"] if x in names][0]}/成片.mp4 当素材，把 {behind[0]["name"]} 照原来的要求重做一次，加上 --redo {behind[0]["name"].split("_")[0]}，再{what}。' if behind else
            f'先照着要{what}的起止把这几处遮进同一份画面，一件接一件做，后一件拿前一件的 成片.mp4 当素材，命令里加上 --redo 和旧的编号，再{what}。' if len(lost) > 1 or what != '补帧' else
            '码只盖着其中几秒的，先在码开头和结尾的地方用 cut split 切开，再一段一段补帧；这一段做过防抖这类后期的，先拿做好码的那份重做它，再补帧。')
    return media, start, names, f'这几秒做过 {said}，{what}没能带上，遮住的东西会露出来。要遮着：{more}用户说不用遮，才照这样用。'



def backgrounds(spec):
    rows = [*([spec['background']] if spec.get('background') else []), *(spec.get('backgrounds') or [])]
    if rows:
        return rows
    # 旧抠像只在文字里记了背景，无法证明它带着后来才做的遮挡。
    old = re.fullmatch(r'(?:智能抠像 |抠像 幕布#\w+ )背景(.+\.\w+)', spec.get('note') or '', re.I)
    if old:
        r = spec['range']
        return [dict(file=old[1], seconds=float(r['frames']) * float(r['frame_dur']), sha256='')]
    return []


class _Both(Exception):
    """要取画面的是看处理前后的并排，话已经说全了，不用再接「请先核对后期记录」。"""


def _films(top):
    """每一件现在放着的成片：大小和时间。"""
    out = {}
    for d in (top / HOME).glob('*'):
        try:
            at = (d / '成片.mp4').stat()
            out[d.name] = at.st_size, at.st_mtime_ns
        except OSError:
            pass
    return out


def safe(work, media, start=0., seconds=None, what='取画面', error=ValueError, told=None):
    """返回项目相对路径、该文件内的连续时间（秒）、换用的遮挡编号。不能证明覆盖时抛 error。
    told 给一个列表（回话第一句能把它说出来的地方才给）：遮挡当时没做满、做了可软件检查没过的，照样交回去，要说的话写进 told，不抛。做好了的遮挡带不上，照样抛。
    start 从输入文件开头算，seconds 是使用时长。返回的起点不取整，取当前显示帧时用不晚于该时刻的最后一帧。
    活.json 可用 background 或 backgrounds 列表。file、start、seconds、sha256 对应实际用的版本。
    """
    try:
        top = Path(work).resolve()
        rel = (top / media).resolve().relative_to(top).as_posix()
        if not math.isfinite(start) or start < 0 or seconds is not None and not (0 < seconds < math.inf):
            raise ValueError('取画面的时间不明确')
        if not (top / HOME).exists():
            return rel, start, []
        films = _films(top)
        issue = selected_problem(top, rel, start, seconds if seconds is not None else math.inf)
        if issue:
            raise ValueError(issue)
        masks = _masks(top)
        found = {m['name'] for m in masks}
        for folder in (top / HOME).iterdir():
            if not (folder / '成片.mp4').is_file():
                continue
            if folder.name in found or _said(top, folder.name) == '退回':
                continue
            spec = _spec(top, folder.name)
            if not spec.get('source') or not spec.get('range') and not spec.get('note') or _hides(spec) or spec.get('auto'):
                raise ValueError(f'后期/{folder.name}/活.json 的来源或时间不完整，请恢复记录或重做这件后期')
        if not masks:
            return rel, start, []
        for m in masks:
            r = m['root']
            if not (math.isfinite(r['lo']) and r['lo'] < r['hi'] < math.inf and r['sha']):
                raise ValueError(m['name'])
        span = seconds if seconds is not None else 1e12
        if (top / FROM).exists() and not (top / FROM).is_dir():
            raise ValueError('来历文件夹被占用')
        both = compared(top, rel, start, span, masks)
        if both:
            raise _Both(f'{what}停下了：{Path(media).name} 是看处理前后的并排，有一边特意没遮，取出来会露出 {"、".join(both[1])} 遮住的东西。直接拿遮好的 {both[0]} 来取；要的就是并排，就用 gfx pair 两边都写 {both[0]} 重做一份。')
        film, at, names, why = dressed(top, rel, start, span, what, strict=True)
        if why:
            why = why.split('用户说不用遮')[0]
            rows = _roots(top, rel, start, start + span)
            if told is None or not _thin(top, rows, masks) or any(_lost(top, r, masks) for r in rows):
                raise ValueError(why)
            told.append(why)
        for root in _roots(top, film, at, at + span):
            if wait := next(((x, y) for x in root['chain'] if (_hides(_spec(top, x)) or _spec(top, x).get('auto')) and (y := _pending(top, x))), None):
                raise ValueError(_stop(*wait))
            fail = [x for x in root['chain'] if _failed(top, x)]
            if root['stale'] or fail and told is None:
                raise ValueError(film)
            if fail and not any(x in y for x in fail for y in told):
                told.append(f'{"、".join(fail)} 软件检查没过，遮没遮住要先看一眼。')
            for m in masks:
                r = m['root']
                # 切点保留六位小数，帧长保留九位。只容纳舍入误差，不吃掉短停帧。
                rng = m['spec']['range']
                near = min(.49 * float(rng['frame_dur']), .49 * (root['hi'] - root['lo']),
                           2e-6 + float(rng['frames']) * 5e-10)
                if m['auto'] or r['lo'] >= root['hi'] - near or r['hi'] <= root['lo'] + near:
                    continue
                if m['name'] not in _covered(top, root['chain']) and (
                        root['file'].casefold() == r['file'].casefold() or _same(top, root, r)):
                    raise ValueError(m['name'])
            now = _films(top)
            if moved := next((x for x in root['chain'] if films.get(x) != now.get(x)), None):   # 核着的工夫成片没了、换了
                raise ValueError(_stop(moved, CHANGED if moved in now else '不在'))
        return film, at, names
    except _Both as exc:
        raise error(str(exc)) from None
    except (*BROKEN, OverflowError) as exc:
        detail = str(exc) if type(exc) is ValueError else ''
        raise error(f'{what}时无法确认遮挡（{Path(media).name}）{detail}。请先核对后期记录，或把这段完整遮好再试。') from exc


# ---- 只取一格 ----
@functools.lru_cache(maxsize=1024)
def _landed(exe, path, size, changed, t):
    """ffmpeg 的 -ss t 落在两帧之间时，解出来的是后面那一帧。回那一帧从文件开头数的秒数；t 往后没有画面了回 None。"""
    got = subprocess.run([exe, '-hide_banner', '-nostdin', '-nostats', '-v', 'info', '-copyts', '-ss', f'{t:.3f}', '-i', path, '-an', '-sn', '-dn',
                          '-frames:v', '1', '-vf', 'showinfo', '-f', 'null', '-'],
                         capture_output=True, timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    text = got.stderr.decode('utf-8', 'replace')
    if got.returncode:
        raise OSError('这份视频读不出')
    frame = re.search(r'\bn: *0 +pts: *(-?\d+)', text)
    if not frame:
        return None
    grain, begin = re.search(r'time_base: *(\d+)/(\d+)', text), re.search(r'Duration:.*? start: *(-?[\d.]+)', text)
    return int(frame[1]) * int(grain[1]) / int(grain[2]) - (float(begin[1]) if begin else 0.)


def later(work, media, t):
    """从第 t 秒往后，有没有还没带上的遮挡。没有回空串；有就回项目里这几件遮挡现在的样子（出过的小图拿它当标识，多打一处码就不用旧图）。"""
    try:
        if not safe(work, media, t)[2]:
            return ''
    except ValueError:
        pass
    rows = [[m['name'], m['used'], m['root']['sha'], m['root']['lo'], m['root']['hi']] for m in _masks(work)]
    return hashlib.sha256(repr(rows).encode()).hexdigest()[:16]


def sure(work, media, t, what='取画面', error=ValueError):
    """不用解码就说得准第 t 秒这一格用哪份的，回 ((文件, 秒数, 带着哪几件), None)；后面还有遮挡、要看实际解出哪一帧的，回 (None, 原来的错误或 None)。"""
    try:
        film, at, names = safe(work, media, t, .001, what, error)
        if names:
            return (film, _cell(work, film, at), names), None
        return (None if later(work, media, t) else (film, at, names)), None
    except error as exc:   # 问的那一刻正跨在切点上，也要看实际那一帧
        return None, exc


def still(work, media, t, what='取画面', error=ValueError, exe='ffmpeg'):
    """只取一格时用，回 (文件, 给 -ss 的秒数, 带着哪几件)。遮挡照实际会解出来的那一帧核，不照问的那一刻核：
    问 0.99 秒，解出来的可能是第 1 秒那一帧，码正好从那里开始。exe 是取图用的那个 ffmpeg。"""
    if not (Path(work) / HOME).is_dir():
        return safe(work, media, t, .001, what, error)
    t = round(t, 3)   # 取图的地方都写到毫秒
    got, why = sure(work, media, t, what, error)
    if got:
        return got
    path = (Path(work) / media).resolve()
    try:
        now = path.stat()
        lands = _landed(str(exe), str(path), now.st_size, now.st_mtime_ns, t)
    except (OSError, TypeError, subprocess.SubprocessError) as exc:
        raise why or error(f'{what}时无法确认遮挡（{path.name}）：读不出第 {t:g} 秒是哪一帧。请先确认这份视频能播放，或直接用后期里遮好的成片。') from exc
    if lands is None:   # 这一刻往后没有画面
        if why:
            raise why
        return path.relative_to(Path(work).resolve()).as_posix(), t, []
    film, at, names = safe(work, media, lands + .0005, .001, what, error)
    return film, _cell(work, film, at) if names else max(0., lands - .0025), names   # 比那一帧早 2.5 毫秒，够不着前一帧


def _cell(work, film, at):
    """换成遮好的成片以后，给 -ss 的秒数：落在要的那一格前面一点。问到最后一格后面的，取最后一格。"""
    rng = _spec(work, _name(film))['range']
    step = float(rng['frame_dur'])
    return max(0., (min(int(rng['frames']) - 1, math.ceil((at - .001) / step - 1e-6)) - .25) * step)
