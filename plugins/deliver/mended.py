"""导工程以前，把用户在后期页选过「用这一版」的那几段换成处理好的画面（打码、去水印这类）。

换哪几段、换不换得上，只问软件自己的程序（shell/cut/mended-out.cjs，和预览、导出同一处算法），这里不算。
换不上的先退给成员一次，它看过、写一句原因（--keep-raw）就照导，和出片同一个规矩、同一份记录。
draftout、nleout、deliver 三个插件各有这一份，内容一字不差（shell/tests/cut-mended-out.test.cjs 核对）：插件之间不能互相引用。"""
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from . import clock

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
WAIT = 1800   # 要补倒、要把片段截成小片时会久一点
WHAT = dict(jianying='剪映草稿', nle='剪辑工程', pr='剪辑工程', board='分镜表')
NOT_SURE = '这次没有导出工程。这一集里有后期页处理过的画面，软件这次没法确认它们有没有换好，先不导，免得露出没处理过的原画面。请在小薇里打开这个项目再导一次。'
NOT_CUT = '这次没有导出{what}。后期页处理过的几段没能做成{what}里能用的画面文件：{why}。先不导，免得露出没处理过的原画面。解决后再导一次；一直不行就告诉用户。'
RAW_HERE = '以下片段放的是没处理过的原画面，发出去之前请先看一眼：'
ONLY_THESE = '换一台电脑打开时，只把下面这些文件拷过去，再在剪辑软件里重新链接。不要把整个素材文件夹发给别人，里面有没处理过的原片。'


class Held(Exception):
    """先不导：话说给成员听。"""


class Swap:
    """换好以后的那一份。没有换过、也没有露着的，里面都是空的，导出来的东西和没有这一步时一样。"""

    def __init__(self, doc, got=None):
        got = got or {}
        self.doc, self.look = got.get('doc') if got.get('changed') else doc, got.get('look') or {}
        self.swapped, self.raw, self.kept, self.bare = got.get('swapped') or 0, got.get('raw') or [], got.get('kept') or [], got.get('bare') or []
        self.good = got.get('good') is True
        self.seams = got.get('seams') or []   # [素材, 从, 到, 取帧早了几秒]：处理好的画面真从第几秒换到第几秒。最后一个数只有时刻记到毫秒的片源才带
        self.loose = [x for x in got.get('loose') or [] if isinstance(x, str)]   # 遮过的几秒没带着、用户又没点过「用」的：只提醒

    def said(self):
        """回给成员的。"""
        out = [f'其中 {self.swapped} 段放的是后期页处理好的画面。'] if self.swapped else []
        if self.raw:
            out.append('按用户自己选的，以下片段放的是没处理过的原画面：' + '、'.join(_span(r) for r in self.raw) + '。')
        return out + [f'{_span(r)}放的是没处理过的原画面，已按你写的原因导出：「{r.get("why") or ""}」。这句原因会原样给用户看。' for r in self.kept] + self.loose

    def written(self):
        """写进导出文件夹的说明里：哪几秒没处理过。"""
        rows = [f'- {_span(r)}，用户自己选的' for r in self.raw] + [f'- {_span(r)}，成员写的原因：「{r.get("why") or ""}」' for r in self.kept]
        return [RAW_HERE, *rows, ''] if rows else []

    def files(self):
        """工程里指着的文件（项目里的相对路径）。没换过、没露着的给空的。"""
        if not (self.swapped or self.raw or self.kept or self.bare):
            return []
        clips = [c for t in self.doc.get('tracks') or [] if isinstance(t, dict) and t.get('kind') in ('video', 'audio') for c in t.get('clips') or [] if isinstance(c, dict)]
        return list(dict.fromkeys(c['media'] for c in clips if isinstance(c.get('media'), str) and c['media'] and not c.get('solid')))


def _span(r):
    return f'第 {r["from"]:g} 秒到 {r["to"]:g} 秒的「{r["file"]}」'


def named(rel):
    """放进导出文件夹时叫什么。每一件后期的成片都叫 成片.mp4：换成那一件的编号，几件放在一起不撞名，剪辑的人也分得清。"""
    m = re.fullmatch(r'后期/([^/]+)/成片(\.[A-Za-z0-9]+)', str(rel).replace(chr(92), '/'))
    return m[1] + m[2] if m else Path(rel).name


def _says_use(path):
    try:
        with open(path, encoding='utf-8-sig') as f:
            return re.search(r'"state"\s*:\s*"用"', f.read(1 << 20)) is not None
    except (OSError, ValueError):
        return False


def records(work):
    """用户文件夹里这个项目的那一格；没设用户文件夹的给 None。"""
    top = os.environ.get('CREATOR_USER_DIR', '').strip()
    key = hashlib.sha256(os.path.normcase(str(Path(work).resolve())).encode('utf-8')).hexdigest()[:16]   # 和 shell/post-store.cjs 的 keyOf 同一个算法
    return Path(top) / '后期决定' / key if top else None


def _used(work):
    """这个项目里用户选过「用这一版」没有：「用」是选过，「没准」是做过后期、可是哪儿都没写着选过，「」是没做过。
    选过没有看三样：用户文件夹里的记录，项目里的抄件，后期自己的编号。最外面的「后期」被改了名的也找得到。
    「没准」的多半是真没选过，也可能是项目搬了家、抄件又丢了：也去问软件一声，问不成就当没选过。"""
    work, box = Path(work), records(work)
    if any(work.glob('*/项目编号.txt')) or any(_says_use(p) for p in [*(box.glob('*.json') if box and box.is_dir() else []), *work.glob('*/*/你的决定.json')]):
        return '用'
    return '没准' if any(work.glob('*/*/活.json')) else ''


def unsure(work, doc):
    """时间线用到了时刻往回跳过的 ts、mpg 里说不准的那一截（clock.py）：回那句话，没有回空的。藏起来的也看，工程里都带着。
    换成后期成片的那几段，底下的原片由软件自己的程序查（shell/cut/clock.cjs）。"""
    bad = []
    for c in (c for t in doc.get('tracks') or [] for c in t.get('clips') or [] if c.get('media') and not c.get('solid')):
        start = float(c.get('in') or 0)
        end = start + (.002 if c.get('freeze') else float(c.get('duration') or 0) * float(c.get('speed') or 1))
        try:
            at = clock.jump(Path(work) / c['media'], work)
        except clock.Unread:   # 没打码的照常导；打过码的，软件自己的程序那边不放行
            continue
        if at is not None and end > at + 1e-3 and c['media'] not in bad:
            bad.append(c['media'])
    return clock.said(clock.EXPORT, *bad) if bad else ''


def mended(work, doc, name, to, why=''):
    """回 Swap。name 是集名，to：jianying、nle、pr、board，why 是成员写的原因。不用换的，时间线原样交回。"""
    if to != 'board' and (why_not := unsure(work, doc)):
        raise Held(why_not)
    used = _used(work)
    if not used:
        return Swap(doc)
    try:
        app = json.loads(os.environ.get('CREATOR_CUT_APP') or 'null')
    except ValueError:
        app = None
    if not (isinstance(app, list) and app and all(isinstance(a, str) and a for a in app)):
        if used != '用':
            return Swap(doc)
        raise Held(NOT_SURE)
    with tempfile.TemporaryDirectory(prefix='creator-mended-', ignore_cleanup_errors=True) as box:
        ask, answer = Path(box) / 'request.json', Path(box) / 'result.json'
        ask.write_text(json.dumps(dict(folder=str(Path(work).resolve()), doc=doc, ep=name, to=to, why=' '.join((why or '').split()), result=str(answer)), ensure_ascii=False), encoding='utf-8')
        env = {k: v for k, v in os.environ.items() if k != 'ELECTRON_RUN_AS_NODE'}
        env['CREATOR_CUT_MENDED'] = str(ask)
        try:
            subprocess.run([*app, '--creator-cut-mended'], env=env, cwd=box, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=HIDE, timeout=WAIT)
            got = json.loads(answer.read_text(encoding='utf-8'))
        except (OSError, ValueError, subprocess.SubprocessError):
            got = None
    if not isinstance(got, dict) or not (got.get('held') or got.get('ok') or got.get('cut')):
        if used != '用':
            return Swap(doc)
        raise Held(NOT_SURE)
    if got.get('cut'):
        raise Held(NOT_CUT.format(what=WHAT[to], why=str(got['cut']).rstrip('。.')))
    if got.get('held'):
        raise Held(f'这次没有导出{WHAT[to]}。{got.get("why")}')
    return Swap(doc, got)


def noted(work, name, file, to, swap, parts=()):
    """导好了：记一行，交片时软件照它对用户说（plugins/cut/raw_kept.py）。这一次没有露着的也记，不然还会拿上一次的去说；从来没露过的不写。file 是导在项目里的哪儿；parts 是这次在里面写了哪几个文件，只重导一种格式时，另一种格式的提示还在。"""
    box = records(work)
    book = box / '用了没处理过的.jsonl' if box else None
    if not book or not (swap.kept or book.is_file()):
        return
    try:
        box.mkdir(parents=True, exist_ok=True)
        with book.open('a', encoding='utf-8', newline='\n') as f:
            f.write(json.dumps(dict(at=time.time(), what=to, file=str(file), ep=name, rows=swap.kept, **({'parts': list(parts)} if parts else {})), ensure_ascii=False) + '\n')
    except OSError:
        pass
