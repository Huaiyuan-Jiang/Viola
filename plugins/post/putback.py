"""一条命令的后期（打码、抠像、防抖、去水印、降噪，还有智能抠像、消除）检查过了以后，软件自己把成片换进时间线上原片那一段
（成员做出了后期成片却放不进时间线，手动拷进项目再放，或者盖在上面一条轨上把转场盖住了）。
做法照对口型那套放回交接：改时间线交给剪辑插件 cut 自己的命令，走核心现成的插件交接
（plugin.json 的 hands，desk.hand：插件之间不互相导入），两条：
- post_cut_new：cut new 集名 --from 素材/…（项目里一集时间线都没有时，新建一集放整段原片）
- post_cut_put：cut add 集名 --rows .creator/scratch/post/放回_*.json（两刀加一换，一次存成一版）
换哪一段：时间线上放着这段原片的那一段，按原片帧号切两刀、中间换成成片（cut split --at N帧 按片段素材的帧号切，落在时间线帧线上；
cut swap 只换素材和入点，位置、长短、音量、关键帧、淡入淡出都留着）。上回同一种后期放回的成片占着同一段：防抖、降噪、抠像这类整段重做的换掉它；
打码、去水印、消除这类会一处一处叠着做的不换（换了上回打的那处就没了），说怎么撤回上回那步或拿它当原片再做。
抠像的背景是一段视频、时间线上没放绿幕原片时，换背景开头那一段（成片就是这段背景加上抠出来的人）。
拿不准的都不动时间线，说为什么、照旧给手动的命令：好几集或一集里好几段都放着、同一集里另有没盖住或已经做过别的后期的那一段、
项目里有时间线但都没放这段原片、变速倒放定格、片段开头没对在原片帧线上、尾巴不到一帧又紧挨着下一段、原片或背景开始时间不是 0（或画面和容器起点不同）、这一集里别处已经放着这份成片、
读了以后到存进去之间这一集被别人改过。存进去以后核对（正好一段、位置、长短、入点、只多了一版），不对就照实说时间线已改、给撤回命令。
不导出：后期之后多半还要调色、加字、剪，导出是剪辑那头的事。"""
import hashlib
import json
import re
from pathlib import Path

HANDS = dict(new='post_cut_new', put='post_cut_put')   # 和 plugin.json 的 hands 里的 as 一致
EPS = 0.004
FILM_RE = re.compile(r'后期/([^/]+)/成片\.mp4')
LAYERED = ('打码', '去水印', '消除')   # 一处一处叠着做的：同一段上回的成品不换掉


def hands_of(ctx):
    """核心照 post 的 plugin.json hands 放进 ctx 的两个交接；缺了（项目没开 cut、不是从核心来的）回 None。"""
    got = {k: (ctx or {}).get(v) for k, v in HANDS.items()}
    return got if all(callable(f) for f in got.values()) else None


def said(name):
    """回话里给成员照抄的命令里的集名：有空格这类就加引号。"""
    return f'"{name}"' if re.search(r'\s|["\'`]', name) else name


def label_of(spec):
    """一件后期活是哪一种一条命令做的：活.json 的 note 第一个词（打码、抠像……）；手写的 post new 回空。"""
    note = (spec or {}).get('note') or ''
    return note.split()[0] if isinstance(note, str) and note.split() else ''


def _episodes(work):
    folder = Path(work) / '时间线'
    out = []
    for path in sorted(folder.glob('*.json')) if folder.is_dir() else []:
        try:
            raw = path.read_bytes()
            doc = json.loads(raw.decode('utf-8-sig'))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and isinstance(doc.get('tracks'), list):
            out.append((path.stem, raw, doc))
    return out


def _job_of(work, media):
    """media 是 后期/<编号>/成片.mp4 时那件活的 活.json，不是回 None。"""
    m = FILM_RE.fullmatch(media or '')
    if not m:
        return None
    try:
        spec = json.loads((Path(work) / '后期' / m[1] / '活.json').read_text(encoding='utf-8'))
        return spec if isinstance(spec, dict) else None
    except (OSError, ValueError):
        return None


def _speed(c):
    speed = c.get('speed')
    try:
        return 1.0 if speed is None else float(speed)
    except (TypeError, ValueError):
        return 0.0


def _bent(c):
    return abs(_speed(c) - 1) > 1e-9 or c.get('freeze') or c.get('reverse')


def _spots(work, episodes, media_first, source, frames, fps, label, film):
    """各集里放着这一段的地方：[(集名, 片段, 片段里那一段从素材第几秒起（None 表示整段是上回的成品）, 不能放回的原因)]；
    另回和这一段重叠、但不能照这回换的 [(集名, 说明)]。media_first：{素材: 这一段在它里面从第几秒起}。和这一段不重叠的片段不管。"""
    length = frames / fps
    eps = min(EPS, 0.25 / fps)
    spots, near = [], []
    for name, _, doc in episodes:
        for track in doc['tracks']:
            if track.get('kind') != 'video':
                continue
            for c in track.get('clips') or []:
                media = c.get('media')
                try:
                    cin, dur = float(c.get('in') or 0), float(c.get('duration') or 0)
                except (TypeError, ValueError):
                    continue
                if media in media_first:
                    a = media_first[media]
                    reach = 0.0 if c.get('freeze') else dur * abs(_speed(c) or 1)
                    lo, hi = (cin - reach, cin + reach) if c.get('reverse') else (cin, cin + reach)   # 倒放的入点在哪头拿不准：两头都算上
                    if not (lo < a + length - eps and hi > a + eps) and not (c.get('freeze') and a - eps <= cin <= a + length + eps):
                        continue   # 放的是这段素材别的几秒（上回放回以后两头剩下的也是）
                    if _bent(c):
                        spots.append((name, c, a, f'「{name}」里放着这一段的 {c["id"]} 变了速、定格或倒放'))
                        continue
                    if not (cin <= a + eps and cin + dur >= a + length - eps):
                        near.append((name, f'「{name}」里的 {c["id"]} 放着 {media} 的一部分，没整个盖住这一段'))
                        continue
                    why = ''
                    if eps < (a - cin) % (1 / fps) < 1 / fps - eps:   # 差一帧半也算：按整帧切不出这一段
                        why = f'「{name}」里 {c["id"]} 的开头没对在原片的帧线上（差的不是整帧），切不出正好这一段'
                    spots.append((name, c, a, why))
                    continue
                spec = _job_of(work, media)
                if not spec or (spec.get('source') or {}).get('file') != source or media == film or source not in media_first:
                    continue
                try:
                    rng = spec.get('range') or {}
                    of, ofr = float(rng['first']), int(rng['frames'])
                except (KeyError, TypeError, ValueError):
                    continue
                a = media_first[source]
                if not (of < a + length - eps and of + ofr / fps > a + eps):
                    continue   # 拿这段原片别的几秒做的后期
                old = label_of(spec) or '后期'
                if abs(of - a) >= 0.5 / fps or ofr != frames:
                    near.append((name, f'「{name}」里的 {c["id"]} 是拿这段原片做的{old}成品 {media}（从 {of:.2f} 秒起 {ofr} 帧），和这回的范围不一样'))
                    continue
                if old != label:
                    near.append((name, f'「{name}」里这一段已经是{old}的成品 {media}，换上这回的会把{old}丢掉；要在它上面再{label}，拿它当原片：post {label} {media} …'))
                    continue
                if label in LAYERED:
                    near.append((name, f'「{name}」里这一段已经是上回{label}的成品 {media}，换上这回的上回{label}的那处就没了。'
                                       f'要改参数重做：先照上回回话里的撤回命令撤掉那一步再跑；要再{label}一处：拿它当原片，post {label} {media} …'))
                    continue
                if abs(cin) > eps or abs(dur - length) > 0.5 / fps:
                    near.append((name, f'「{name}」里的 {c["id"]} 是上回放回的 {media}，被剪短或挪过入点'))
                    continue
                spots.append((name, c, None, f'「{name}」里放着上回成品的 {c["id"]} 变了速、定格或倒放' if _bent(c) else ''))
    return spots, near


def _new_name(work, source, label):
    stem = Path(source).stem + (f'_{label}' if label else '')
    taken = {p.stem for p in (Path(work) / '时间线').glob('*.json')} if (Path(work) / '时间线').is_dir() else set()
    name, n = stem, 2
    while name in taken:
        name, n = f'{stem}{n}', n + 1
    return name


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _empty(doc):
    return not any(t.get('clips') for t in doc.get('tracks') or [])


def place(work, hands, source, film, first, frames, fps, s0=0.0, want='', total=None, label='', bg=None):
    """把后期成片 film 换进时间线。回 dict(ok=True, episode, start, end, revision, undo, created, over) 或 dict(ok=False, why[, changed])。
    hands 是 hands_of(ctx)；first 是这一段在原片里的开头（秒，和 s0 同一套），s0 是原片的开始时间，total 是原片多长（秒），frames 是成片的帧数，
    label 是哪一种后期（打码、抠像……），bg 是抠像换上的背景视频 (项目里的相对路径, 帧率, 开始时间)：时间线上没放原片时换背景那段开头。over 是换掉的素材。"""
    work = Path(work)
    if hands is None:
        return dict(ok=False, why='这次没拿到放回时间线的交接（后台做完的、项目没开剪辑插件 cut、或者不是从软件里跑的），软件没自己放')
    if abs(s0) > 1e-3:   # 原片开始时间不是 0：画面起点和容器起点不一样的片子，按帧号切会差一帧，没用真片核过，不自己动时间线
        return dict(ok=False, why=f'这段原片的开始时间是 {s0:.3f} 秒（不是 0），自动放回还没核过这种片子')
    first = first - s0
    eps = min(EPS, 0.25 / fps)
    length = frames / fps
    episodes = _episodes(work)
    if want and want not in {n for n, _, _ in episodes}:
        return dict(ok=False, why=f'时间线里没有「{want}」这一集')

    def find(media_first):
        spots, near = _spots(work, episodes, media_first, source, frames, fps, label, film)
        if want:
            spots, near = [s for s in spots if s[0] == want], [n for n in near if n[0] == want]
        return spots, near

    spots, near = find({source: first})
    if not spots and not near and bg:
        b_spots, b_near = find({bg[0]: 0.0})
        if b_spots or b_near:   # 时间线上放着背景那段视频：帧率、开始时间对得上才换
            if abs(bg[1] - fps) > 1e-3:
                return dict(ok=False, why=f'背景 {bg[0]} 每秒 {bg[1]:g} 帧，成片每秒 {fps:g} 帧，换不进背景那一段')
            if len(bg) > 2 and abs(bg[2]) > 1e-3:
                return dict(ok=False, why=f'背景 {bg[0]} 的开始时间是 {bg[2]:.3f} 秒（不是 0），自动放回还没核过这种片子')
            if len(bg) > 3 and abs(bg[3] - (bg[2] if len(bg) > 2 else 0.0)) > 1e-3:
                return dict(ok=False, why=f'背景 {bg[0]} 的画面从 {bg[3]:.3f} 秒起、容器从 {bg[2]:.3f} 秒起，对不齐，自动放回会差几帧')
            spots, near = b_spots, b_near
    if want and not spots and (near or not any(n == want and _empty(e) for n, _, e in episodes)):   # 说好放回的那一集是空的：放进去
        return dict(ok=False, why=(near[0][1] if near else f'「{want}」里没有放着 {source} 第 {first:.2f} 到 {first + length:.2f} 秒这一段的片段'))
    names = list(dict.fromkeys([s[0] for s in spots] + [n[0] for n in near]))
    if len(names) > 1:
        listing = '；'.join([f'「{s[0]}」的 {s[1]["id"]}' + (f'（{s[3]}）' if s[3] else '（能放）') for s in spots] + [n[1] for n in near])
        return dict(ok=False, why=f'好几集都放着这一段（{listing}），不知道放回哪一集：要放回哪集就加 --put 集名 再跑一次')
    if len(spots) > 1:
        listing = '、'.join(f'{s[1]["id"]}（时间线 {float(s[1]["start"]):.2f} 秒起）' for s in spots)
        return dict(ok=False, why=f'「{spots[0][0]}」里有好几段都放着这一段（{listing}），不知道换哪一段，照下面的命令手动换')
    if near:
        also = f'；同一集里另有 {spots[0][1]["id"]} 放着这一段，不知道该换哪一段，照下面的命令手动换' if spots else ''
        return dict(ok=False, why=near[0][1] + also)
    if spots and spots[0][3]:
        return dict(ok=False, why=spots[0][3])
    created, direct = not spots, False
    if created:
        blank = [e for e in episodes if e[0] == want] if want else [e for e in episodes if _empty(e[2])]
        direct = bool(bg and blank)   # 抠像放进空的一集：只放成片（换好背景的整段），不先铺绿幕原片
        if episodes and not want and not (len(episodes) == 1 and blank):   # 有时间线，只是都没放这段原片（放的可能是代理文件、别的素材）：不另建一集
            return dict(ok=False, why=f'项目里有时间线（{"、".join("「" + n + "」" for n, _, _ in episodes)}），都没放着 {source}')
        if not direct and (not Path(source).parts or Path(source).parts[0] != '素材'):
            return dict(ok=False, why=f'项目里还没有时间线，原片 {source} 不在 素材/ 里，软件不自己新建一集')
        if total is None and not direct:
            return dict(ok=False, why=f'读不出 {source} 有多长，软件不自己新建一集')
        if blank:   # 只有一集、一段都没有（上回新建的那一集撤回以后就是这样）：放进这一集，不再新建
            name, raw_before = blank[0][0], blank[0][1]
            made = False
        else:
            name = _new_name(work, source, label)
            text, code = hands['new'](name, source)
            if code:
                return dict(ok=False, why=f'新建一集没成：{text.strip()[:200]}')
            raw_before = (work / '时间线' / f'{name}.json').read_bytes()
            made = True
        rows, target, at = [['add', source, '--in', '0', '--at', '0']], '@1', first
        cin, dur, over, start0 = 0.0, float(total), source, 0.0
        muted, touching = False, []
    else:
        made = False
        name, clip, at, _ = spots[0]
        raw_before = next(raw for n, raw, _ in episodes if n == name)
        doc = json.loads(raw_before.decode('utf-8-sig'))
        if any(c.get('media') == film for t in doc['tracks'] for c in t.get('clips') or []):
            return dict(ok=False, why=f'「{name}」里别处已经放着 {film}，放回以后分不清是哪一段')
        rows, target = [], clip['id']
        cin, dur, over, start0 = float(clip.get('in') or 0), float(clip.get('duration') or 0), clip.get('media'), float(clip['start'])
        own = next(t for t in doc['tracks'] if clip in (t.get('clips') or []))
        muted = clip.get('volume') == 0 or bool(own.get('muted'))
        touching = [c['id'] for c in own.get('clips') or [] if c is not clip and abs(float(c.get('start') or 0) - (start0 + dur)) < 0.5 / fps]
    if direct:
        rows, expect, over = [['add', film, '--in', '0', '--at', '0']], 0.0, None
    elif at is None:   # 上回同一种后期放回的成片：整段换掉
        rows = [['swap', target, film, '--in', '0']]
        expect = start0
    else:
        f0 = int(round(at * fps))
        if at - cin > eps:
            rows.append(['split', target, '--at', f'{f0}f'])
            target = f'@{len(rows)}'
        tail = (cin + dur) - (at + length)
        if tail >= 1 / fps - eps:
            rows.append(['split', target, '--at', f'{f0 + int(frames)}f'])
        elif tail > eps:   # 后面剩下不到一帧（原片的声音比画面长一点这种）：不切，剪成正好这么多帧再换
            if touching:   # 剪短以后和紧跟着的那一段之间留一条不到一帧的缝，导出那一帧是黑的
                return dict(ok=False, why=f'「{name}」里 {clip["id"]} 后面只剩不到一帧、又紧挨着 {touching[0]}，剪短再换会在两段之间留一条缝')
            rows.append(['trim', target, '--dur', f'{int(frames)}f'])
        rows.append(['swap', target, film, '--in', '0'])
        expect = start0 + (at - cin)
    path = work / '时间线' / f'{name}.json'
    try:
        if path.read_bytes() != raw_before:
            return dict(ok=False, why=f'「{name}」刚被改过（读了以后、放回以前），没动它：再跑一次这条命令就按改过的放')
    except OSError:
        return dict(ok=False, why=f'读不了 时间线/{name}.json')
    sheet = work / '.creator' / 'scratch' / 'post' / f'放回_{Path(film).parent.name}.json'
    sheet.parent.mkdir(parents=True, exist_ok=True)
    sheet.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    text, code = hands['put'](name, sheet.relative_to(work).as_posix())
    if code:
        if made:
            path.unlink(missing_ok=True)   # 这回新建的空集：放不成就不留
        return dict(ok=False, why=f'放回时剪辑命令没办成：{text.strip()[:300]}' + ('（新建的那一集已删掉）' if made else ''))
    raw_after = path.read_bytes()
    undo = f'cut history restore {said(name)} {_sha(raw_before)} {_sha(raw_after)}'
    doc = json.loads(raw_after.decode('utf-8-sig'))
    rev0 = json.loads(raw_before.decode('utf-8-sig')).get('revision')
    put = [c for t in doc['tracks'] if t.get('kind') == 'video' for c in t.get('clips') or [] if c.get('media') == film]
    bad = ''
    if len(put) != 1:
        bad = f'放回以后在「{name}」里找到 {len(put)} 段 {film}，不是正好一段'
    elif abs(float(put[0]['duration']) - length) > 0.5 / fps:
        bad = f'放回以后「{name}」里那一段长 {float(put[0]["duration"]):.3f} 秒，成片是 {frames} 帧（{length:.3f} 秒），对不上'
    elif abs(float(put[0]['start']) - expect) > 0.5 / fps:
        bad = f'放回以后「{name}」里那一段从 {float(put[0]["start"]):.3f} 秒起，应该从 {expect:.3f} 秒起'
    elif abs(float(put[0].get('in') or 0)) > 0.5 / fps:
        bad = f'放回以后「{name}」里那一段的入点是 {float(put[0].get("in") or 0):.3f} 秒，不是成片开头'
    elif isinstance(rev0, int) and doc.get('revision') != rev0 + 1:
        bad = f'放回前「{name}」是第 {rev0} 版，放回以后是第 {doc.get("revision")} 版，中间有别人存过'
    if bad:   # 已经存进去了：照实说改了，给撤回命令，不说「没放回」
        return dict(ok=False, changed=True, why=f'{bad}。时间线已经改了，先照这条撤回再手动放：{undo}')
    start = float(put[0]['start'])
    return dict(ok=True, episode=name, start=start, end=start + float(put[0]['duration']), revision=doc.get('revision'), undo=undo,
                created='成片' if direct else created, over=over, muted=muted)


def first_line(put, source='', voice=True):
    """回话第一句：放回到哪；没放回就说为什么。voice 是原片有没有声音（换的是背景那段时说声音变成什么）。"""
    if not put or not put.get('ok'):
        why = (put or {}).get('why') or '这次没放'
        if (put or {}).get('changed'):
            return f'放回时间线出了岔子：{why}'   # why 以撤回命令结尾，后面不跟标点（照抄会把标点抄进版本号）
        return f'没放回时间线：{why}。下面照旧给手动放回的命令。'
    if put.get('created') == '成片':
        return (f'已放进「{put["episode"]}」第 {put["start"]:.2f} 到 {put["end"]:.2f} 秒（这一集原来是空的，存成第 {put.get("revision")} 版）。'
                f'不用再自己放。要撤回这一步：{put["undo"]}')
    where = f'已放回「{put["episode"]}」第 {put["start"]:.2f} 秒（换掉原来 {put["start"]:.2f} 到 {put["end"]:.2f} 秒那一段，存成第 {put.get("revision")} 版'
    if put.get('created'):
        where += '；这一集是这次放进去的整段原片，撤回以后这一集是空的'
    elif put.get('over') and source and put['over'] != source and not FILM_RE.fullmatch(put['over']):
        if put.get('muted'):
            where += f'；换的是背景 {put["over"]} 那一段，那一段原来是静音的，换上去照样静音'
        elif voice:
            where += f'；换的是背景 {put["over"]} 那一段，这一段的声音跟着换成了 {source} 的'
        else:
            where += f'；换的是背景 {put["over"]} 那一段，{source} 没有声音，这一段现在没声音了（背景原来的声音跟着去掉了）'
    # 撤回命令放在这一句最后、后面不跟字：跟着全角标点时照抄会把标点抄进版本号
    return where + f'）。不用再自己放。要撤回这一步：{put["undo"]}'
