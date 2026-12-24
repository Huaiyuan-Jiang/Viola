"""分场渲、改了哪场只重渲哪场：做一段动画要改很多版，每改一处都整段重渲太慢。

一段 = 一场普通的场加叠在它上面的叠层（它们同一段时间、画在一起）。每段按它用到的东西算一个指纹：
这几场的场景文件、时长和叠放、画幅、帧率、质量、外壳页面、素材/ 里的文件。渲好的段按指纹存在 动画/<名字>/.片段/，
下次渲时指纹没变的直接拿来用，只渲变了的段（每段单独装一页渲），最后按顺序接起来（软件 concat，只复制码流）。
要渲的段有两段以上（第一次渲、改了大家共用的东西）就整页一次渲，编码时在每段开头放关键帧，渲完按段切开存进缓存（软件 split，只复制码流）：
每起一次渲染程序开抓前要八九秒，一段一段渲比整页一次慢一倍。

草稿（试看）和全规格分开：草稿 DRAFT_FPS 帧/秒、draft 质量，只给成员自己看，出在 动画/<名字>/草稿.mp4；
全规格照分镜的帧率、标准质量，放进时间线的是它（anim put、anim make 出这个）。

渲多快记在 动画/.渲染速度.json（每次起渲染程序要多少秒准备、每帧多少秒），估时间用。"""
import hashlib
import json
import math
import time
from fractions import Fraction
from pathlib import Path

from . import build
from . import templates as T
from . import work as W

DRAFT_FPS = 15
CACHE = '.片段'
FULL = '.全规格.json'   # 最近一次全规格：{keys: [...], out: 相对项目的路径}
DRAFT = '草稿.mp4'
SPEED = '.渲染速度.json'
ONE_GO = 12.0   # 叠加层不长于这么多秒就不另出草稿：时间几乎都花在起渲染程序上，出了草稿再出全规格要多等一倍
KEEP = 40   # .片段/ 里最多留这么多段（最近用过的优先留）


def exact(fps):
    """帧率的精确值：29.97、23.976、59.94 这类按 30000/1001 这样的分数（和软件 fps_arg 同一套，渲染程序也按它出帧）。"""
    v = Fraction(str(fps)).limit_denominator(100000)
    for base in (24, 30, 48, 60, 120):
        if abs(v - Fraction(base * 1000, 1001)) < Fraction(1, 100) and v != base:
            return Fraction(base * 1000, 1001)
    return v.limit_denominator(1001)


def frame_at(t, fps):
    """从 t 秒起的那一场的第一帧：时刻不早于 t 的第一帧（帧号 k 的时刻是 k / 帧率）。
    不用 round：7.5 秒、一秒 15 帧是第 112.5 帧，round 取 112（时刻 7.467 秒，画的还是上一场），切开后上一场的最后一帧会混进下一段。"""
    return math.ceil(Fraction(str(round(float(t), 6))) * exact(fps))


def alpha(plan, full):
    """出带透明的 .mov（ProRes 4444）吗：叠加层（anim new --overlay）的全规格才是。草稿照旧出 .mp4（黑底，只给成员自己看）。"""
    return bool(plan.get('overlay')) and bool(full)


def one_go(plan):
    """短的叠加层：anim render 直接出全规格，看的就是要放进时间线的那一版，anim put 不再渲。"""
    return bool(plan.get('overlay')) and 0 < W.total(plan) <= ONE_GO


def ext(plan, full):
    return '.mov' if alpha(plan, full) else '.mp4'


def spec(plan, full):
    """(帧率, 质量)。"""
    return (float(plan.get('fps') or 30), 'standard') if full else (float(min(DRAFT_FPS, float(plan.get('fps') or 30))), 'draft')


def groups(plan):
    """[{ids, start, dur}]：一场普通的场加叠在它上面的叠层算一段，照装配时的先后和起点（和 build.assemble 同一套）。
    有手写场就整页算一段、不分段：手写场的样式和脚本可能管到别的场（选择器没加 #s场号、给后面的场用的全局函数），
    单独装一页渲会少了它们、画面变样，改了它别的段的缓存也不知道。"""
    if any(s.get('template') == T.HAND for s in plan['scenes']):
        return [{'ids': [str(s['id']) for s in plan['scenes']], 'start': 0.0, 'dur': W.total(plan)}]
    out, at = [], 0.0
    for s in plan['scenes']:
        if s.get('over'):
            continue
        tops = [str(x['id']) for x in plan['scenes'] if str(x.get('over') or '') == str(s['id'])]
        out.append({'ids': [str(s['id'])] + tops, 'start': at, 'dur': float(s['dur'])})
        at = round(at + float(s['dur']), 3)
    return out


def _sha(data):
    return hashlib.sha1(data).hexdigest()


OURS = {*build.LIBS, 'three.js', 'three-player.js', 'three-loaders.js'}   # 软件自己抄进 素材/ 的，跟着软件更新换；thorvg/ 里的也是


def assets_print(folder, theirs=False):
    """素材/ 里所有文件的指纹（改了图、模型、播放器，用到它的段都要重渲；分不清哪段用哪个，就当都用）。theirs：只算成员放进去的，软件自己抄的不算。"""
    base = folder / W.ASSETS
    rows = []
    if base.is_dir():
        for p in sorted(base.rglob('*')):
            try:
                if not p.is_file() or p.name.startswith('.') or W.linked(p) or theirs and (p.name in OURS or p.relative_to(base).parts[0] == 'thorvg'):
                    continue
                st = p.stat()
                rows.append(f'{p.relative_to(base).as_posix()}|{st.st_size}|' + (_sha(p.read_bytes()) if st.st_size < 8_000_000 else str(st.st_mtime_ns)))
            except OSError:
                rows.append(f'{p.name}|?')
    return _sha('\n'.join(rows).encode('utf-8'))


def segments(folder, plan, full):
    """[{ids, start, end, frames, key, file}]：每段在成片里从第几秒到第几秒（对齐到帧）、指纹、缓存文件。
    指纹里的版本号：切点算法、编码参数一变就加一，旧电脑上存的段全部作废（v2：切点从 round 改取首帧、英特尔和 AMD 不再切段）。"""
    fps, quality = spec(plan, full)
    common = json.dumps(['v2', fps, quality, plan.get('size'), build.PAGE, build.LIBS, assets_print(folder)] + (['alpha'] if alpha(plan, full) else []), ensure_ascii=False, default=str)
    by_id = {str(s['id']): s for s in plan['scenes']}
    out = []
    for g in groups(plan):
        f0, f1 = frame_at(g['start'], fps), frame_at(g['start'] + g['dur'], fps)
        parts = [common, str(f1 - f0)]
        for sid in g['ids']:
            s = by_id[sid]
            try:
                body = build.scene_path(folder, sid).read_text(encoding='utf-8', errors='replace')
            except OSError:
                body = '<没有>'
            parts.append(json.dumps([s.get('template'), s.get('dur'), s.get('over'), s.get('place'), g['ids'].index(sid)], ensure_ascii=False, default=str))
            parts.append(body)
        key = _sha('\0'.join(parts).encode('utf-8'))[:24]
        out.append({'ids': g['ids'], 'start': float(f0 / exact(fps)), 'end': float(f1 / exact(fps)), 'frames': f1 - f0, 'key': key, 'file': folder / CACHE / f'{key}{ext(plan, full)}'})
    return out


def todo(segs):
    return [s for s in segs if not (s['file'].is_file() and s['file'].stat().st_size > 1000)]


def whole_first(segs):
    """这次整页一次渲、渲完按段切开存：分了好几段，要渲的有两段以上。只差一段时只渲那一段，省一半时间。"""
    return len(segs) > 1 and len(todo(segs)) >= 2


def cuts(segs):
    """每段（第一段以外）在整段里从第几帧开始。"""
    out, at = [], 0
    for s in segs[:-1]:
        at += s['frames']
        out.append(at)
    return out


def full_record(folder):
    try:
        got = json.loads((folder / FULL).read_text(encoding='utf-8'))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def full_is_current(work, folder, segs):
    """上一次全规格就是现在这个样子（每段指纹都一样、成品还在）：回成品相对路径，不是回 None。"""
    rec = full_record(folder)
    out = rec.get('out')
    if rec.get('keys') == [s['key'] for s in segs] and isinstance(out, str) and (Path(work) / out).is_file():
        return out
    return None


def prune(folder, keep_keys):
    """.片段/ 只留这次用到的和最近用过的，最多 KEEP 段。"""
    base = folder / CACHE
    if not base.is_dir():
        return
    files = sorted((p for p in [*base.glob('*.mp4'), *base.glob('*.mov')]), key=lambda p: p.stat().st_mtime, reverse=True)
    left = KEEP
    for p in files:
        if p.stem in keep_keys:
            continue
        if left > 0:
            left -= 1
            continue
        for q in (p, p.with_suffix('.log')):   # 渲好的段和它的渲染日志一起清
            try:
                q.unlink()
            except OSError:
                pass


# ---- 渲多快（估时间用） ----

SETUP, PER_FRAME = 15.0, 0.12   # 还没量过时的估计：每起一次渲染程序准备约 15 秒，每帧约 0.12 秒


def _samples(work):
    try:
        got = json.loads((Path(work) / W.HOME / SPEED).read_text(encoding='utf-8'))
        return [(float(s), float(f)) for s, f in got.get('samples', []) if float(s) > 0 and float(f) > 0][-12:]
    except (OSError, ValueError, TypeError, AttributeError):
        return []


def speed(work):
    """(每起一次渲染程序准备几秒, 每帧几秒)：照这台电脑最近几次实测拟合（秒 = 准备 + 帧数 × 每帧）。
    只量过一种长短时分不开，就把每帧照估计的算、剩下的都算准备（慢的电脑光准备就要四五十秒，摊进每帧会把长片估得太久）。"""
    got = _samples(work)
    if not got:
        return SETUP, PER_FRAME
    n = len(got)
    mf, ms = sum(f for _, f in got) / n, sum(s for s, _ in got) / n
    var = sum((f - mf) ** 2 for _, f in got)
    if var > 1e-6 and len({round(f) for _, f in got}) > 1:
        per = sum((f - mf) * (s - ms) for s, f in got) / var
        per = min(5.0, max(0.005, per))
        setup = max(0.0, ms - per * mf)
        return setup, per
    return max(0.0, ms - PER_FRAME * mf), PER_FRAME


def learn(work, seconds, frames):
    """渲完一段记下来（秒、帧数），估时间用。"""
    got = (_samples(work) + [(round(seconds, 2), frames)])[-12:]
    try:
        W.write_text(Path(work) / W.HOME / SPEED, json.dumps({'samples': got, 'at': time.time()}))
    except OSError:
        pass


def guess_seconds(work, segs):
    setup, per = speed(work)
    if whole_first(segs):   # 整页一次：起一次渲染程序，所有帧，再切开
        return round(setup + sum(s['frames'] for s in segs) * per + 3)
    left = todo(segs)
    return round(len(left) * setup + sum(s['frames'] for s in left) * per + (3 if len(segs) > 1 else 0))


def said_time(seconds):
    if seconds < 50:
        return f'约 {max(5, round(seconds / 5) * 5)} 秒'
    if seconds < 100:
        return '约 1 分钟'
    return f'约 {round(seconds / 60)} 分钟'
