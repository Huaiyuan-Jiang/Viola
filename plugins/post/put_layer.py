"""抠像不写 --bg 出的带透明的人物层，由软件放到指定那段实拍上面一条轨。整屏替换片会盖住下面的转场；
要的是人当一层叠在实拍上，实拍那条轨上的转场、换背景照常。

改时间线交给剪辑插件 cut 自己的命令，走核心现成的插件交接（plugin.json 的 hands，desk.hand；插件之间不互相导入）：cut add 集名 --rows .creator/scratch/post/*.json。
单子里一行：add 人物层 --above 实拍的片段编号 --at 秒 --in 0 --dur 这一层的帧数折成秒（不让 cut 照容器时长算：带声音的 mov 被 AAC 拖长几十毫秒）。--above 是 cut 自己的：放到那个片段所在画面轨紧挨着的上面一条，
那条这几秒被占着、锁着、藏着就在两条之间新加一条（不放到最上面，免得盖住原来叠在上面的字、标题）。
--over 写片段编号（c_ 开头）或放在时间线上的素材路径；--put 集名 说哪一集。拿不准的不动时间线，说为什么、给手动放的命令：
项目里没有时间线、找不到这段实拍、好几处都放着它、好几集都有它。单子里写着是照哪一版时间线算的，cut 在自己的锁里核，这中间被别人改过就一行都不存。
撤回命令只删这一段（cut rm）：退回整集旧版会把后来的、别人的改动一起退掉，有轨锁着时还退不了。"""
import hashlib
import json
import re
from pathlib import Path

HAND = 'post_cut_layer'   # 和 plugin.json 的 hands 里的 as 一致
ID_RE = re.compile(r'[A-Za-z0-9_]+')   # 片段编号的样子（c_ 开头；剪辑页建的是一长串字母数字）；素材路径里有斜杠和点


def hand_of(ctx):
    """核心照 post 的 plugin.json hands 放进 ctx 的交接；缺了（项目没开 cut、不是从核心来的）回 None。"""
    got = (ctx or {}).get(HAND)
    return got if callable(got) else None


def said(name):
    """回话里给成员照抄的命令里的集名：有空格这类就加引号。"""
    return f'"{name}"' if re.search(r'\s|["\'`]', name) else name


def _episodes(work):
    folder = Path(work) / '时间线'
    out = []
    for path in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        try:
            raw = path.read_bytes()
            doc = json.loads(raw.decode('utf-8-sig'))   # 和 cut 自己读时间线一样认 BOM
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and isinstance(doc.get('tracks'), list):
            out.append((path.stem, raw, doc))
    return out


def _videos(doc):
    return [t for t in doc['tracks'] if isinstance(t, dict) and t.get('kind') == 'video']


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def stamp(path):
    """文件是不是同一份：大小和改动时间。没有就回 None。"""
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns


def manual(layer, over='实拍的片段编号', at=None, sets=()):
    """手动放的命令（照抄，把「集名」换成你的）。over 不像片段编号（写的是素材路径）时换成占位：cut add --above 只认轨和片段。"""
    over = over if ID_RE.fullmatch(str(over or '')) else '实拍的片段编号'
    return (f'放进时间线（把「集名」换成你的）：cut add 集名 {layer} --above {over}' + (f' --at {at:g}' if at is not None else '') + ''.join(f' {x}' for x in sets)
            + '（放到那段实拍上面一条轨；cut show 集名 看实拍的片段编号）。')


SIDES = {'左': 0.25, '中': 0.5, '右': 0.75}
MOST = 20.0   # cut 的 scale 最大写到 20


def canvas(work, over, want='', episodes=None):
    """--over 那段实拍所在那一集的画布 (宽, 高)；认不准回 None。episodes 是已经读好的那一份，不给就现读。"""
    over = str(over or '').strip().replace('\\', '/')
    for name, _, doc in _episodes(work) if episodes is None else episodes:
        if want and want not in ('不放', name):
            continue
        if any(over in (c.get('id'), c.get('media')) for t in _videos(doc) for c in t.get('clips') or [] if isinstance(c, dict)):
            size = doc.get('canvas') or {}
            if size.get('width') and size.get('height'):
                return int(size['width']), int(size['height'])
    return None


def arrange(board, layer, box, side='', tall=0):
    """人在这一层里占 box（左、上、右、下，0 到 1），要站在画面 side 边、个头占画面高 tall：算出 cut 的 x、y、scale。
    这一层先按画布放进去不裁（和 cut 一样），再放大 scale 倍、挪 x（半个画面宽是 1）、y（半个画面高是 1，往上为正）。
    脚底：原片里踩到底边的照旧踩到画面底边，没踩到底边的留在原来的高度。头顶、两边会出画、而整个人放得下时，挪回画面里。"""
    W, H = board
    fit = min(W / layer[0], H / layer[1])
    w, h = layer[0] * fit / W, layer[1] * fit / H   # 这一层不缩放时占画布宽、高的几成
    u0, v0, u1, v1 = box
    scale = min(MOST, tall / ((v1 - v0) * h)) if tall else 1.0
    foot = 1.0 if v1 > 0.97 else 0.5 + (v1 - 0.5) * h
    high, wide = (v1 - v0) * h * scale, (u1 - u0) * w * scale
    if high <= 1:
        foot = min(1.0, max(foot, high))
    middle = SIDES[side] if side else 0.5 + ((u0 + u1) / 2 - 0.5) * w
    if wide <= 1:
        middle = min(1 - wide / 2, max(wide / 2, middle))
    x = 2 * (middle - 0.5 - ((u0 + u1) / 2 - 0.5) * w * scale)
    y = -2 * (foot - 0.5 - (v1 - 0.5) * h * scale)
    return [f'x={x:.3f}', f'y={y:.3f}', f'scale={scale:.3f}']


def run_of(track, plate):
    """实拍那条轨上，从 plate 起首尾相接连着的那几段（换镜头也算连着）。"""
    clips = sorted((c for c in track.get('clips') or [] if isinstance(c, dict) and not c.get('hidden')), key=lambda c: float(c.get('start') or 0))
    out = []
    for c in clips:
        if c is plate or out and abs(float(c.get('start') or 0) - float(out[-1].get('start') or 0) - float(out[-1].get('duration') or 0)) < 1e-3:
            out.append(c)
        elif out:
            break
    return out or [plate]


SOFT = {'alpha_out': ('收尾', '淡出'), 'alpha_in': ('开头', '淡进')}


def with_seams(track, start, stop, tol):
    """人物层正好在有转场的切点收尾、开头：跟着淡半个转场长，不在转场中间一下子没了、冒出来。先放人后加转场的，剪辑插件自己会这么做；这里管先加好转场的。
    回 [('alpha_out' 或 'alpha_in', 秒)]。"""
    clips = sorted((c for c in track.get('clips') or [] if isinstance(c, dict) and not c.get('hidden')), key=lambda c: float(c.get('start') or 0))
    out = {}
    for a, b in zip(clips, clips[1:]):
        turn, cut = a.get('transition') if isinstance(a.get('transition'), dict) else {}, float(a.get('start') or 0) + float(a.get('duration') or 0)
        if turn.get('kind') in (None, 'none') or abs(float(b.get('start') or 0) - cut) > tol:
            continue
        half = round(min(min(float(turn.get('duration') or 0.5), float(a['duration']), float(b['duration'])) / 2, stop - start), 6)
        if abs(stop - cut) <= tol:
            out['alpha_out'] = half
        elif abs(start - cut) <= tol:
            out['alpha_in'] = half
    return list(out.items())


def under(work, over, want='', at=None, secs=0.0, episodes=None):
    """人物层从时间线第 at 秒（不给就从那段实拍开头）起盖 secs 秒，底下是哪几段实拍：[(文件路径, 盖着的那截正中间是素材第几秒, 盖了几秒, (左, 上, 右, 下) 各裁掉几成), …]。
    认不准（没找到、好几处、纯色块）回空，不调色。"""
    over, root = str(over or '').strip().replace('\\', '/'), Path(work).resolve()
    every = [(t, c) for name, _, doc in (_episodes(work) if episodes is None else episodes) if not want or want == '不放' or name == want for t in _videos(doc) for c in t.get('clips') or [] if isinstance(c, dict)]
    hits = [h for h in every if h[1].get('id') == over] or [h for h in every if h[1].get('media') == over]
    if len(hits) != 1:
        return []
    out = []
    try:
        lo = float(hits[0][1].get('start') or 0) if at is None else float(at)
        for c in run_of(*hits[0]):
            s = float(c.get('start') or 0)
            a, b = max(lo, s), min(lo + secs, s + float(c.get('duration') or 0))
            path = root / str(c.get('media') or '')
            if b - a > 0.05 and c.get('media') and path.is_file() and root in path.resolve().parents:
                into, speed = (a + b) / 2 - s, float(c.get('speed') or 1)
                if c.get('freeze'):
                    into = 0.0
                elif c.get('reverse'):
                    into = float(c.get('duration') or 0) - into
                cut = c.get('crop') if isinstance(c.get('crop'), dict) else {}
                out.append((path, max(0.0, float(c.get('in') or 0) + into * speed), b - a,
                            tuple(min(0.95, max(0.0, float(cut.get(k) or 0))) for k in ('l', 't', 'r', 'b'))))
    except (TypeError, ValueError):
        return []
    return out


def shots(rows):
    """under 的回话加上每份底片现在的大小和改动时间：同一个路径换了内容也认得出。"""
    return [(row, stamp(row[0])) for row in rows]


def place(*args, **kw):
    """放人物层（_place）。算好到保存之间这一集被别人改了，就照新的那一版重算重放，最多三次：抠像、检查要几分钟，不为别人存了一下就叫成员重做。"""
    for _ in range(3):
        put = _place(*args, **kw)
        if not put.pop('retry', False):
            break
    return put


def _place(work, hand, layer, frames, fps, over, want='', at=None, later=False, sets=(), made=None, graded=(), secs=0.0):
    """把人物层 layer（项目里的相对路径）放到 over 那段实拍上面一条轨。回 dict(ok=True, episode, track, base, plate, start, end, revision, undo, new_track, sets)
    或 dict(ok=False, why[, changed][, again][, nohand])。frames、fps 是这一层的帧数和帧率；at 是放在时间线第几秒，不给就从那段实拍开头；
    sets 是位置、大小（['x=-0.4', 'scale=0.6']），或者给画布大小算出它们的函数：画幅也照这一刻的时间线算；
    made 是检查过的那份人物层的 stamp，不给就不核；graded 是调明暗颜色时照的那几段实拍（shots(under(…))，secs 是当时的秒数），现在底下不是它们就不放。"""
    work = Path(work)
    over = str(over or '').strip().replace('\\', '/')
    if hand is None:
        if later:
            return dict(ok=False, why='这次是放到后台跑的（later），后台拿不到剪辑插件的交接，软件放不进时间线')
        return dict(ok=False, why='这个项目没开剪辑插件 cut（或者不是从软件里跑的），软件放不进时间线')
    episodes = _episodes(work)
    if not episodes:
        return dict(ok=False, why='项目里还没有时间线：先把实拍放进时间线（cut new、cut add），再照下面的命令放这一层')
    if want:
        if want not in {n for n, _, _ in episodes}:
            return dict(ok=False, why=f'时间线里没有「{want}」这一集')
        episodes = [e for e in episodes if e[0] == want]
    every = [(name, t, c) for name, _, doc in episodes for t in _videos(doc) for c in t.get('clips') or [] if isinstance(c, dict)]
    hits = [h for h in every if h[2].get('id') == over] or [h for h in every if h[2].get('media') == over]
    if not hits:
        where = f'「{want}」' if want else '时间线'
        return dict(ok=False, why=f'{where}的画面轨上没找到 {over}（--over 写那段实拍的片段编号，或它在时间线上用的素材路径；cut show 集名 看）')
    if len({h[0] for h in hits}) > 1:
        listing = '、'.join(f'「{n}」的 {c["id"]}' for n, _, c in hits)
        return dict(ok=False, why=f'好几集都放着 {over}（{listing}），不知道放进哪一集：加 --put 集名 再做一次，或者 --over 写片段编号')
    if len(hits) > 1:
        listing = '、'.join(f'{c["id"]}（{t["id"]}，时间线 {float(c["start"]):.2f} 秒起）' for _, t, c in hits)
        return dict(ok=False, why=f'「{hits[0][0]}」里好几段都是 {over}：{listing}，不知道叠在哪一段上：--over 写其中一段的片段编号')
    name, base, plate = hits[0]
    if graded and shots(under(work, over, want, at, secs, episodes)) != list(graded):
        return dict(ok=False, again=True, why='抠的这段时间里，底下的实拍换过、挪过、裁过，或者那个文件被重新存过，人物的明暗颜色是照原来那段调的')
    if plate.get('hidden') or base.get('hidden'):   # 导出跳过隐藏的轨和片段：放上去成片里人物背后只剩底色
        what = f'实拍 {plate["id"]}' if plate.get('hidden') else f'实拍所在的画面轨 {base["id"]}'
        return dict(ok=False, why=f'{what} 现在是隐藏的，导出看不到它，人物背后只剩底色：先在剪辑页把它显示出来（片段可以 '
                    f'cut set {said(name)} {plate["id"]} hidden=false），再照下面放')
    raw_before = next(raw for n, raw, _ in episodes if n == name)
    doc = json.loads(raw_before.decode('utf-8-sig'))
    if any(c.get('media') == layer for t in doc['tracks'] for c in t.get('clips') or []):
        return dict(ok=False, why=f'「{name}」里已经放着 {layer}，再放一份分不清是哪一段')
    start = float(plate['start']) if at is None else float(at)
    first, last = float(plate['start']), run_of(base, plate)[-1]   # 后面首尾相接的实拍（换了镜头）也托着这一层
    p1, stop = float(last['start']) + float(last.get('duration') or 0), start + frames / fps
    long = p1 - start if 1e-6 < stop - p1 < 1 / fps else frames / fps   # 补满到片尾的，比底下的实拍最多长出不到一帧：照实拍收住，不然片尾多出一帧只有人、没有底
    if stop <= first + 0.5 / fps or start >= p1 - 0.5 / fps:
        return dict(ok=False, nohand=True, why=f'这一层要放在第 {start:.2f} 到 {stop:.2f} 秒，可是实拍 {plate["id"]}（连着它后面的镜头）在第 {first:.2f} 到 {p1:.2f} 秒，底下没有它：'
                    f'--at 写这中间的秒数，或者 --over 换成那几秒真在用的那段实拍')
    if callable(sets):
        size = doc.get('canvas') or {}
        sets = sets((int(size['width']), int(size['height'])) if size.get('width') and size.get('height') else None)
    soft = with_seams(base, start, stop, 0.5 / fps)
    row = ['add', layer, '--above', plate['id'], '--at', f'{start:.6f}', '--in', '0', '--dur', f'{long:.6f}', *sets, *(f'{key}={value:g}' for key, value in soft)]
    sheet = work / '.creator' / 'scratch' / 'post' / f'叠层_{Path(layer).parent.name}.json'
    sheet.parent.mkdir(parents=True, exist_ok=True)
    sheet.write_text(json.dumps(dict(timeline=_sha(raw_before), rows=[row]), ensure_ascii=False), encoding='utf-8')
    path = work / '时间线' / f'{name}.json'
    old_ids = {t.get('id') for t in doc['tracks']}
    swapped = f'{layer} 在检查以后又被重新出过，下面量的、检查的都是原来那一份'
    if made is not None and stamp(work / layer) != made:
        return dict(ok=False, again=True, why=swapped)
    text, code = hand(name, sheet.relative_to(work).as_posix())
    mine = re.search(r'@1 是 ([A-Za-z0-9_]+)', text)   # cut 存好以后说的：这次新放的是哪一段。只认它，同一份素材别人也可能自己放了一段
    try:
        raw_after = path.read_bytes()
        after = json.loads(raw_after.decode('utf-8-sig'))
        videos = _videos(after)
        put = [(t, c) for t in videos for c in t.get('clips') or [] if mine and c.get('id') == mine[1]]
        same = [str(c.get('id')) for t in videos for c in t.get('clips') or [] if c.get('media') == layer]
    except (OSError, ValueError, KeyError, AttributeError) as error:
        return dict(ok=False, changed=not code, why=f'放完以后「{name}」读不出来（{type(error).__name__}），没核对成：cut show {said(name)} 看一眼')
    look = f'cut show {said(name)} 看一眼'
    if code or not mine:
        if same:   # 分不清是这次放的（存好了才报错，比如磁盘满了），还是别人自己放的：不给删除命令
            return dict(ok=False, changed=True, why=f'剪辑命令没说放成（{text.strip()[:200]}），可是「{name}」里现在有 {layer}（{"、".join(same)}），可能是这次放的，也可能是别人放的：{look}，别急着再放一次')
        if raw_after != raw_before:   # 这一集刚被别人改过：cut 照单子里写的那一版核出来，一行都没存
            return dict(ok=False, retry=True, sets=sets, why=f'「{name}」一直有人在改，放了几次都没赶上：等他改完，再照下面手动放')
        return dict(ok=False, sets=sets, why=f'放进时间线时剪辑命令没办成：{text.strip()[:300]}')
    if not put or put[0][1].get('media') != layer:
        return dict(ok=False, changed=True, why=f'放好以后那一段（{mine[1]}）又被别人删掉或换成了别的素材：{look}')
    undo = f'cut rm {said(name)} {mine[1]}'
    ids = [t.get('id') for t in videos]
    now = next((c for t in videos for c in t.get('clips') or [] if c.get('id') == plate['id']), None)
    bad = ''
    if made is not None and stamp(work / layer) != made:
        bad = swapped
    elif len(same) > 1:
        bad = f'「{name}」里现在有 {len(same)} 段 {layer}（{"、".join(same)}），这次放的是 {mine[1]}'
    elif base['id'] not in ids or ids.index(put[0][0]['id']) != ids.index(base['id']) + 1:
        bad = f'放进去以后 {layer} 在 {put[0][0]["id"]}，不是紧挨在实拍那条 {base["id"]} 上面'
    elif abs(float(put[0][1]['duration']) - long) > 0.5 / fps:
        bad = f'放进去以后那一段长 {float(put[0][1]["duration"]):.3f} 秒，这一层是 {frames} 帧（{frames / fps:.3f} 秒），对不上'
    elif now is None or abs(float(now['start']) - float(plate['start'])) > 0.5 / fps:
        bad = f'放的时候实拍 {plate["id"]} 被挪动或删掉了，人物层可能没对上它'
    elif abs(float(put[0][1]['start']) - start) > 0.5 / fps:
        bad = f'放进去以后那一段从第 {float(put[0][1]["start"]):.3f} 秒起，要的是第 {start:.3f} 秒'
    if bad:   # 已经存进去了：照实说改了，给撤回命令，不说「没放」
        return dict(ok=False, changed=True, why=f'{bad}。时间线已经改了，先照这条拿掉这一段再重放：{undo}')
    track, clip = put[0]
    s0, s1 = float(clip['start']), float(clip['start']) + float(clip['duration'])
    on = [str(c.get('id')) for c in run_of(base, plate) if float(c['start']) < s1 - 0.5 / fps and s0 < float(c['start']) + float(c.get('duration') or 0) - 0.5 / fps]   # 这一层真盖着的那几段
    return dict(ok=True, sets=sets, episode=name, track=track['id'], base=base['id'], plate='、'.join(on) or plate['id'], start=s0, end=s1, revision=after.get('revision'),
                undo=undo, new_track=track['id'] not in old_ids, past=s1 > p1 + 0.5 / fps, plate_end=p1, early=s0 < first - 0.5 / fps, plate_start=first,
                notes=[x.strip() for x in text.splitlines() if '转场' in x and '盖' in x]   # cut 回话里的转场提醒（比如上层盖住了转场）照转给成员
                + [f'上层 {track["id"]} 的 {clip["id"]} 在切点{SOFT[key][0]}，跟着转场{SOFT[key][1]} {value:g} 秒，不在转场中间硬切（不要就 cut set {said(name)} {clip["id"]} {key}=0）。' for key, value in soft])


def first_line(put):
    """回话第一句：放到哪了；没放就说为什么。"""
    if not put or not put.get('ok'):
        why = (put or {}).get('why') or '这次没放'
        if (put or {}).get('changed'):
            return f'放进时间线出了岔子：{why}'   # why 以撤回命令结尾，后面不跟标点
        if (put or {}).get('again'):
            return f'没放进时间线：{why}。这一次的结果不算，再做一次。'
        if (put or {}).get('nohand'):
            return f'没放进时间线：{why}。人物层已经做好了，不用重抠：改对秒数再放，cut add 集名 人物层.mov --above 实拍的片段编号 --at 秒。'
        return f'没放进时间线：{why}。下面照旧给手动放的命令。'
    lane = f'新加的一条画面轨 {put["track"]}（夹在 {put["base"]} 和它原来上面那条之间）' if put.get('new_track') else f'画面轨 {put["track"]}'
    where = (f'人物层已放进「{put["episode"]}」{lane}，在实拍 {put["plate"]}（{put["base"]}）上面，时间线第 {put["start"]:.2f} 到 {put["end"]:.2f} 秒，'
             f'存成第 {put.get("revision")} 版。')
    if put.get('early'):
        where += f'第 {put["start"]:.2f} 到 {put["plate_start"]:.2f} 秒底下还不是这段实拍，要一起开始就 cut move 到第 {put["plate_start"]:.2f} 秒。'
    if put.get('past'):
        where += f'这一层比下面的实拍长，{put["plate_end"]:.2f} 秒以后下面没有实拍，要剪短用 cut trim。'
    # 撤回命令放在这一句最后、后面不跟字：跟着全角标点时照抄会把标点抄进版本号
    where += ''.join(n if n.endswith(('。', '）', ')')) else n + '。' for n in put.get('notes') or [])
    return where + f'要撤回放进去这一步：{put["undo"]}'
