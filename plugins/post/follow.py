"""post 跟住：跟住时间线上一段视频里的一个人或一块地方，把跟到的位置写成另几个片段（标签、圆圈、箭头、三维小物）的位置（和大小）关键帧。

做法：读时间线文件，找到那段视频和要跟着走的叠层；把这段视频里用得到的那几秒解成小灰度图；从给的那一刻起往前、往后逐帧找那一块
（OpenCV 模板匹配，三档大小，找到就拿新的样子慢慢换旧的样子；--face 时每帧再认一次脸，认到就贴回脸上）；跟到的位置按这段视频在画布上
怎么摆（和剪辑页、导出同一套：素材按裁剪后的大小放进画布，再乘缩放、挪到 x、y）换成画布上的点；每个叠层保持那一刻它和被跟住的东西
之间的相对位置（--size 跟着时连距离和大小一起按被跟住的东西变大变小）；最后写一张改动单，交给 cut 一次存成一版（plugin.json 的 hands）。
"""
import hashlib
import uuid
import heapq
import json
import math
import re
import time
from pathlib import Path

LOST = 0.45        # 相似度低于它的一帧算跟丢：位置停在上一帧
REACQ = 0.7        # 跟丢以后要重新找到：要很像现在的样子，也要像最初的样子（REACQ_FIRST），防止跳到旁边穿得差不多的另一个人身上
REACQ_FIRST = 0.6
UPDATE = 0.7       # 相似度高于它、而且那一块没挨着画面边，才拿这一帧的样子去换旧的样子（换掉 10%）
BLEND = 0.1
SCALE_MARGIN = 0.02   # 换一档大小要比不换明显好这么多（平的衣服三档分数差不多，不然大小会一路漂）
SCALE_RANGE = (0.5, 2.0)   # 跟着的大小在最初的 0.5 到 2 倍之间
MOST_FRAMES = 1800    # 一次最多跟这么多帧（30 帧每秒约 60 秒）：再多内存和两分钟都不够
SMALL = 640        # 跟踪用的小图长边
SIDE = 960         # 认脸用的图长边（和打码一样）
SCALES = (1.0, 0.94, 1.06)   # 先算原大小：另两档只在明显更好时才换
FACE_SNAP = 0.6    # 认到的脸离跟着的位置不到「脸宽 × 这个数」就贴回脸上
RDP_PX = 0.4       # 关键帧化简：去掉的点离直线不到这么多像素（画布像素）
RDP_SCALE = 0.003
MOST_KEYS = 60     # 每条属性最多这么多个关键帧：导出把关键帧写成一层套一层的 if，ffmpeg 的表达式只收约 100 层，多了整条导不出来
STEADY = 3         # 那一刻看不出要跟的是谁时另找一刻：要连着这么多帧都看得清，免得一帧认错的脸当了起点
OFF_PX = 0.008     # 收到上限以后叠层离该在的地方还差超过画布高的这么多（1080 高约 9 像素），回话里照实说


def usage():
    return ('post 跟住 集名 视频片段 --face [左|右|中间|第几个] --put 片段@位置[,片段@位置…] [--at 秒] [--size 跟着]\n'
            'post 跟住 集名 视频片段 --box x,y,w,h@秒 --put 片段[@位置][,…] [--size 跟着]\n'
            'post 跟住 集名 视频片段 --like 已跟好的片段 --put 新片段[,…]\n'
            '让名字、圆圈、箭头、贴纸、三维小物跟着画面里一个人或一块东西走（写成它们的位置关键帧，镜头晃也跟得住）。人在哪不用自己量，软件认。\n'
            '例：画面左边那个女生，给她挂名字「林晓」、身上套个圈、加个箭头指着她：\n'
            '  先用 cut text 放三段字「林晓」「◯」「↙」，时长盖住要跟的那几秒，位置随便（大小、颜色照常调）；\n'
            '  再 post 跟住 集名 视频片段 --face 左 --put 名字片段@右,圈片段@身上,箭头片段@右上\n'
            '--face：认人脸跟。画面里有几个人时写 左、右、中间、最大，或第几个（从左数，--face 2）；不写就跟脸最大的那个，回话会说跟的是谁。'
            '人中途才走进画面：--at 写他露脸以后的一秒（时间线上的秒）；不写 --at 就从叠层出现的那一刻认。\n'
            '@位置：摆在人的 右、左、头上、脚下、身上、脸上、右上、左上、右下、左下；摆出画面会自动换到对面。箭头「↙」配 右上，「↘」配 左上。'
            '不写 @ 就保持你自己摆好的位置，之后一直保持这个相对位置。\n'
            '--box：跟的不是人脸（背包、车、招牌）时框住那一块：x,y,w,h 按视频原尺寸的像素，@ 写时间线上那一秒；框一块有花纹的，别框一片纯色。'
            '量坐标用 look frames 素材 --at 秒 --ruler。\n'
            '--like：已经跟好一个，再让别的字、贴纸走同一条路线（不再认人）。摆过位置的保持现在的位置；新放的字还没摆过，就放在借的那行字正上方。\n'
            '--size 跟着：人走近走远时叠层跟着变大变小；不写就大小不变。\n'
            '跟丢的几帧（被挡住、出画面）叠层停在最近一次认出来的位置，回话会说是哪几秒；人还没走进画面、已经走出画面的那几帧，回话给一条照抄的 cut trim 让叠层跟人一起出现、消失；跟得久又晃得厉害、关键帧收不下时回话会说偏了多少。'
            '写好以后是 cut 的一版改动，cut undo 能撤回。')


def run(work, argv, host, ctx):
    if not argv or argv[0] in ('help', '-h', '--help'):
        return usage(), 0
    started = time.time()
    a = parse(argv, host)
    work = Path(work)
    doc, file, raw_before = load_episode(work, a['ep'], host)
    a['snapshot'] = hashlib.sha256(raw_before).hexdigest()
    canvas = doc.get('canvas') or {}
    W, H, fps_tl = float(canvas.get('width') or 1920), float(canvas.get('height') or 1080), float(canvas.get('fps') or 30)
    video = clip_by_id(doc, a['clip'], host)
    check_video(video, a['clip'], host)
    overlays = [clip_by_id(doc, cid, host) for cid in a['put']]
    if a['like']:
        return like(work, a, doc, file, raw_before, video, overlays, W, H, fps_tl, host, ctx)
    for cid, o in zip(a['put'], overlays):
        if cid == a['clip']:
            raise host.Bad(f'--put 里的 {cid} 就是要跟住的那段视频，叠层要另放一个片段（cut text 写字、cut add 放图片）。')
        if o['track_kind'] not in ('video', 'text'):
            raise host.Bad(f'{cid} 是声音片段，没有位置，跟不了。--put 写画面或文字片段。')
    v0, v1 = video['start'], video['start'] + video['duration']
    spans = [(max(v0, o['start']), min(v1, o['start'] + o['duration'])) for o in overlays]
    for cid, (s, e) in zip(a['put'], spans):
        if e - s < 1 / fps_tl:
            raise host.Bad(f'{cid} 和视频 {a["clip"]}（{v0:.2f} 到 {v1:.2f} 秒）在时间线上没有重叠，没东西可跟。')
    t_ref = a['at'] if a['at'] is not None else min(s for s, _ in spans)   # 不写 --at：从叠层出现的那一刻起认（人中途才进画面时视频开头多半没有他）
    if not v0 - 1e-6 <= t_ref < v1:
        raise host.Bad(f'@{t_ref:g} 秒不在视频 {a["clip"]} 里（它在时间线第 {v0:.2f} 到 {v1:.2f} 秒）。@ 写时间线上的秒。')
    t0, t1 = min(min(s for s, _ in spans), t_ref), max(max(e for _, e in spans), t_ref + 1 / fps_tl)
    rel = video['media']
    src = host.inside(str(work), rel, '素材')
    info = host.media().probe(str(src))
    mw, mh = info['width'], info['height']
    src_fps = fraction(info.get('fps')) or fps_tl
    speed = float(video.get('speed') or 1)
    s_of = lambda t: float(video.get('in') or 0) + (t - v0) * speed   # noqa: E731  时间线秒 → 素材秒
    s0, s1 = max(0.0, s_of(t0) - 1.5 / src_fps), s_of(t1) + 1 / src_fps   # 往前多读一帧半：起点落在两帧之间，不会和某一帧的时刻正好对上
    packets = packet_times(host, src, s0, s1, info)
    expected = len(packets) if packets else round((s1 - s0) * src_fps)   # 包头读不出才按帧率估
    if expected > MOST_FRAMES:
        raise host.Bad(f'要跟的这一段有 {s1 - s0:.0f} 秒（{expected} 帧），一次最多跟约 {MOST_FRAMES} 帧。'
                       '把叠层在中间切开（cut split），分几次跟，每次 --put 其中一段。')
    k = min(1.0, SMALL / max(mw, mh))
    face_k = min(1.0, SIDE / max(mw, mh))
    if a['box']:
        x, y, w, h = a['box']
        if w < 8 or h < 8 or x < 0 or y < 0 or x + w > mw or y + h > mh:
            raise host.Bad(f'--box {x},{y},{w},{h} 超出了画面（这段视频原尺寸 {mw}×{mh}），或者太小（宽高至少 8 像素）。')
    try:
        from . import faces
        cv2, np = faces.libs()
    except ImportError as error:
        raise host.Bad(f'{error} opencv 和 numpy 发布包自带的 Python 里都有；换回软件自带的 Python 再运行。')
    stopping = ctx.get('stopping') if isinstance(ctx, dict) and callable(ctx.get('stopping')) else (lambda: False)
    frames, found, first_time = decode(host, src, s0, s1, mw, mh, k, face_k if a['face'] else None, work, cv2, np, stopping)
    if not frames:
        raise host.Bad(f'{rel} 第 {s0:.2f} 到 {s1:.2f} 秒读不出画面。')
    if len(frames) < 0.9 * expected - 2:
        raise host.Bad(f'{rel} 第 {s0:.2f} 到 {s1:.2f} 秒只读出 {len(frames)} 帧（包头里有 {expected} 帧），文件可能没写完或坏了。')
    times = packets[:len(frames)] if len(packets) >= len(frames) else [s0 + i / src_fps for i in range(len(frames))]
    tol = 2e-6 * max(1.0, speed) + slack(host, src)   # 和导出 export.cjs 取帧同一个余量（TEPS×max(1, 变速) + 素材时刻取整的余量）
    frame_at = lambda t: max(0, max((i for i, x in enumerate(times) if x <= s_of(t) + tol), default=0))   # noqa: E731  时间线秒 → 第几帧（时刻不晚于它的最后一帧）
    ref = frame_at(t_ref)
    place = video_place(video, mw, mh, W, H)
    if a['face'] and not a['box'] and (a.get('who') in ('left', 'right') or isinstance(a.get('who'), int)):   # 要左边、右边或第几个人，那一刻却看不出是谁：在叠层那几秒里另找一刻
        better = clearer(a['who'], found, ref, [(frame_at(s), frame_at(e - 1 / fps_tl)) for s, e in spans], k, place, W, H)
        if better is not None:
            t_was, ref = t_ref, better
            t_ref = min(max(v0, v0 + (times[ref] - float(video.get('in') or 0)) / speed), v1 - 1e-6)
            a['moved'] = (t_was, t_ref)
    seed = seed_box(a, found, ref, k, face_k, place, W, H, host, t_ref)
    sx, sy, sw, sh = seed
    patch = frames[ref][max(0, int(sy + sh * 0.2)):int(sy + sh * 0.8), max(0, int(sx + sw * 0.2)):int(sx + sw * 0.8)]
    if patch.size and float(patch.std()) < 3:
        raise host.Bad('框住的那一块几乎是一片纯色，认不准它往哪儿走。换一块有花纹、有明暗的地方（衣服上的图案、背包、头发和脸）重新 --box。')
    centers, sizes, scores = track(frames, ref, seed, cv2, np, found=found)
    lost = lost_frames(spans, fps_tl, frame_at, scores)
    # 小图上的位置换回素材原尺寸
    pts = [None if c is None else (c[0] / k, c[1] / k) for c in centers]
    szs = [None if s is None else s / k for s in sizes]
    fill(pts, szs)
    if a['face']:   # 认脸每帧差一两个像素：前后几帧平均一下，标签不抖
        pts, szs = smooth(pts, szs)
    index_of = frame_at
    rows, notes = [], []
    person = [v / k for v in seed]   # 素材像素里那一刻跟住的那块（脸或框）
    who_txt = ''
    if a.get('moved'):
        said = SAY.get(a['who']) or f'从左数第 {a["who"]} 个'
        who_txt = f'第 {a["moved"][0]:g} 秒画面上看不出{said}那个人，改从第 {a["moved"][1]:.2f} 秒认起；'
    if a.get('picked'):
        i, n, side = a['picked']
        who_txt += (f'跟的是画面{side}那个人（那一刻画面上认出 {n} 张脸，从左数第 {i} 张）' if n > 1
                   else f'跟的是画面{side}那个人' + ('（那一刻画面上只认出这 1 张脸，分不了左右；不是这个人就换个时刻 --at 秒）' if a.get('who') is not None else ''))
        if n > 1 and a.get('who') is None:
            who_txt += '；不是要跟的人就写 --face 左、--face 右或 --face 第几个'
    for cid, o, (s, e) in zip(a['put'], overlays, spans):
        t_o = t_ref if a['at'] is not None else s   # 没写 --at：每个叠层保持它自己出现那一刻摆好的相对位置
        anchor = None
        if cid in a['where']:   # 摆在人的哪儿：按 t_ref 那一刻的人算，之后照这个相对位置跟
            half = half_size(o, W, H, media_size(work, o, host))
            here = box_at(person, pts[ref], szs[ref]) if pts[ref] is not None else person   # 和关键帧用同一条（抹平过的）路线，摆的位置和之后跟的位置对得上
            t_o, fit = t_ref, anchor_of(a['where'][cid], here, a['face'], W, H, place, half, strict=True)
            if fit is None:   # 那一刻人还贴着画面边（刚走进来），摆不下：找离它最近、跟到了又摆得下的一刻摆，不然往里推的那一截会一直偏着跟到底
                lo, hi = index_of(s), index_of(e - 1 / fps_tl)
                for i in sorted(range(lo, hi + 1), key=lambda i: (abs(i - ref), i < ref)):
                    if scores[i] < LOST or pts[i] is None:
                        continue
                    fit = anchor_of(a['where'][cid], box_at(person, pts[i], szs[i]), a['face'], W, H, place, half, strict=True)
                    if fit is not None:
                        t_o = min(max(s, v0 + (times[i] - float(video.get('in') or 0)) / speed), e - 1e-6)
                        notes.append(f'{cid} 在第 {t_ref:.2f} 秒摆{SAY[a["where"][cid]]}会出画面，按第 {t_o:.2f} 秒摆好再跟')
                        break
            if fit is None:   # 哪一刻都摆不全：「身上」「脸上」照旧对准人（边上露出画面一点）；挂在旁边的挑往里推得最少的一刻
                best = (anchor_of(a['where'][cid], here, a['face'], W, H, place, half, measure=True), t_ref)
                if a['where'][cid] not in ('body', 'face'):
                    for i in range(index_of(s), index_of(e - 1 / fps_tl) + 1):
                        if scores[i] >= LOST and pts[i] is not None:
                            m = anchor_of(a['where'][cid], box_at(person, pts[i], szs[i]), a['face'], W, H, place, half, measure=True)
                            if m[3] < best[0][3] - 0.5:
                                best = (m, min(max(s, v0 + (times[i] - float(video.get('in') or 0)) / speed), e - 1e-6))
                fit, t_o = best[0][:3], best[1]
                notes.append(f'{cid} 哪一刻摆{SAY[a["where"][cid]]}都放不全，' + ('照旧对准人，边上会露出画面一点' if a['where'][cid] in ('body', 'face')
                                                                         else f'按第 {t_o:.2f} 秒摆（这一刻往画面里推得最少）'))
            ax, ay, put_at = fit
            anchor = (ax, ay)
            if put_at != a['where'][cid]:
                notes.append(f'{cid} 摆{SAY[a["where"][cid]]}会出画面，改摆{SAY[put_at]}')
        keys, count, (off, off_t) = overlay_keys(o, s, e, t_o, fps_tl, W, H, place, pts, szs, index_of, index_of(t_o), a['size'], anchor)
        rows.append(['set', cid, 'keys=' + json.dumps(keys, ensure_ascii=False, separators=(',', ':'))])
        notes.append(f'{cid}（{s:.2f} 到 {e:.2f} 秒）写了 {count} 个关键帧（{"x、y、scale" if a["size"] else "x、y"}）')
        if off > OFF_PX * H:
            notes.append(f'{cid} 跟得久、晃得快，每条最多 {MOST_KEYS} 个关键帧收不下这么多来回，最多偏 {off:.0f} 像素（{off_t:.2f} 秒附近）；'
                         f'嫌偏就 cut split 把它在中间切开，两段各跟一次')
    if file.read_bytes() != raw_before:
        raise host.Bad(f'跟的这段时间里 {a["ep"]} 被改过了（挪了、剪了或加了东西），按旧位置算的关键帧没写进去。再运行一次这条命令就按改过的算。')
    rel_rows, text, code = hand_rows(work, a, rows, host, ctx)
    if code != 0:
        return f'跟住了，但写进时间线没成：{text}', 1
    span_txt = f'{t0:.2f} 到 {t1:.2f} 秒'
    lost_txt = ''
    if lost:
        runs = ranges(lost, fps_tl)
        lost_txt = f'\n跟丢的几段（被挡住、出画面或认不出）：{runs}。这几帧叠层停在最近一次认出来的位置。'
        middle = False
        for (cid, head, tail, inner), o in zip(edge_lost(a['put'], spans, set(lost), fps_tl), overlays):
            middle = middle or inner
            head = head and (o['start'], head[1])   # cut trim 从叠层自己的头尾剪：叠层比视频早开始、晚结束的那一截也要剪掉
            tail = tail and (tail[0], o['start'] + o['duration'])
            if head:   # 人还没走进画面：给一条照抄就行的命令，叠层等认出人再出现（不叫成员切开另放，切开的那一小段没人跟）
                lost_txt += (f'\n{cid} 开头 {head[0]:.2f} 到 {head[1]:.2f} 秒还没认出人（多半是人还没走进画面），这几帧它停在刚认出来的地方等着；'
                             f'要等认出人再出现就照抄：cut trim {a["ep"]} {cid} --head {head[1] - head[0]:.2f}')
            if tail:
                lost_txt += (f'\n{cid} 结尾 {tail[0]:.2f} 到 {tail[1]:.2f} 秒认不出人了（多半是走出了画面），这几帧它停在最后认出来的地方；'
                             f'要跟着一起消失就照抄：cut trim {a["ep"]} {cid} --tail {tail[1] - tail[0]:.2f}')
        if middle:
            lost_txt += '\n中间跟丢的几帧（被挡住、转身）不对的话，换一块好认的地方重新 --box 再跟一次。'
    how = '认脸加跟踪' if a['face'] else '跟踪'
    return (f'跟住了：视频 {a["clip"]} 时间线 {span_txt}，按{how}逐帧找（{len(frames)} 帧，{time.time() - started:.1f} 秒）' + (f'，{who_txt}' if who_txt else '') + '。\n'
            + '；'.join(notes) + '。' + lost_txt +
            f'\n这是 cut 的一版改动（改动单 {rel_rows}），cut undo 能撤回；'
            f'cut show {a["ep"]} {a["put"][0]} 看关键帧，剪辑页逐帧走看叠层是不是一直跟着。'), 0


# ---- 参数 ----
def parse(argv, host):
    if len(argv) < 2 or argv[0] in ('help', '-h', '--help'):
        raise host.Bad(usage())
    a = dict(ep=argv[0], clip=argv[1], box=None, at=None, face=False, who=None, put=[], where={}, size=False, like=None)
    rest, i = argv[2:], 0
    while i < len(rest):
        key = rest[i]
        val = rest[i + 1] if i + 1 < len(rest) else None
        if key == '--face':
            a['face'] = True
            if val is not None and not val.startswith('--'):   # --face 左：画面里有几个人时说跟哪一个
                a['who'] = who_of(val, host)
                i += 2
            else:
                i += 1
            continue
        if key in ('--box', '--put', '--size', '--at', '--like') and val is None:
            raise host.Bad(f'{key} 后面要写值。\n' + usage())
        if key == '--box':
            m = re.fullmatch(r'\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:@\s*(.+))?', val)
            if not m:
                raise host.Bad(f'--box「{val}」写成 x,y,w,h@秒（左上角和宽高，按视频原尺寸的像素；@ 后面是时间线上的秒）。')
            a['box'] = [int(m[1]), int(m[2]), int(m[3]), int(m[4])]
            if m[5]:
                a['at'] = host.seconds(m[5], '--box 的 @秒')
        elif key == '--at':
            a['at'] = host.seconds(val, '--at')
        elif key == '--put':
            for item in (x.strip() for x in re.split(r'[,，]', val) if x.strip()):
                cid, _, pos = item.partition('@')
                cid = cid.strip()
                a['put'].append(cid)
                if pos.strip():
                    a['where'][cid] = where_of(pos.strip(), host)
        elif key == '--like':
            a['like'] = val.strip()
        elif key == '--size':
            if val not in ('跟着', '不变', 'follow', 'keep'):
                raise host.Bad('--size 写 跟着（人走近走远时叠层跟着变大变小）或 不变。')
            a['size'] = val in ('跟着', 'follow')
        else:
            raise host.Bad(f'不认识 {key}。\n' + usage())
        i += 2
    if not a['put']:
        raise host.Bad('要写 --put：哪几个片段跟着走（cut show 看编号）。\n' + usage())
    if a['like']:
        if a['box'] or a['face'] or a['where']:
            raise host.Bad('--like 是照抄已经跟好的那个片段的路线，不再认人：不和 --face、--box、@位置 一起写。')
        return a
    if not a['box'] and not a['face']:
        raise host.Bad('要写 --face（跟着人脸走，几个人时写 --face 左、--face 右）或 --box x,y,w,h@秒 说跟住哪一块。\n' + usage())
    if a['box'] and a['at'] is None:
        raise host.Bad('--box 后面加 @秒：你框的是时间线上哪一秒的画面（那一刻这块看得清）。')
    return a


WHO = {'左': 'left', '左边': 'left', '最左': 'left', '最左边': 'left', 'left': 'left',
       '右': 'right', '右边': 'right', '最右': 'right', '最右边': 'right', 'right': 'right',
       '中': 'center', '中间': 'center', 'center': 'center', 'middle': 'center',
       '最大': 'biggest', '最近': 'biggest', '最大的': 'biggest', 'biggest': 'biggest'}
PLACES = {'右': 'right', '右边': 'right', '旁边': 'right', '身旁': 'right', '身边': 'right', 'right': 'right',
          '左': 'left', '左边': 'left', 'left': 'left',
          '上': 'above', '上面': 'above', '头上': 'above', '头顶': 'above', 'above': 'above',
          '下': 'below', '下面': 'below', '脚下': 'below', 'below': 'below',
          '身上': 'body', '中间': 'body', '套住': 'body', 'body': 'body',
          '脸上': 'face', '脸': 'face', 'face': 'face',
          '右上': 'upright', '左上': 'upleft', '右下': 'downright', '左下': 'downleft'}
FLIP = {'right': 'left', 'left': 'right', 'above': 'below', 'below': 'above', 'upright': 'upleft', 'upleft': 'upright',
        'downright': 'downleft', 'downleft': 'downright'}
SAY = {'right': '右边', 'left': '左边', 'above': '头上', 'below': '脚下', 'body': '身上', 'face': '脸上',
       'upright': '右上', 'upleft': '左上', 'downright': '右下', 'downleft': '左下'}


def who_of(text, host):
    t = text.strip().lower()
    m = re.fullmatch(r'第?\s*(\d+|[一二两三四五六七八九十])\s*[个位张]?', t)
    if m:
        n = int(m[1]) if m[1].isdigit() else '一二三四五六七八九十'.find(m[1].replace('两', '二')) + 1
        if n >= 1:
            return n
    if t in WHO:
        return WHO[t]
    raise host.Bad(f'--face 后面写 左、右、中间、最大，或者第几个（从左数，比如 --face 2）；你写的是「{text}」。')


def where_of(text, host):
    t = text.strip().lower()
    if t in PLACES:
        return PLACES[t]
    raise host.Bad(f'@ 后面写摆在人的哪儿：右、左、头上、脚下、身上、脸上、右上、左上、右下、左下；你写的是「{text}」。')


def half_size(o, W, H, size=None):
    """叠层在画布上大约占多大：回 (半宽, 半高) 像素。字照 cut text 量压脸的算法（字号按画布短边换算、字宽按字数、上下各留 0.2 个字号）；
    图片、视频、纯色照剪辑页的摆法：素材（裁剪以后）整个放进画布再乘 scale。size 是素材宽高，纯色和量不到时按画布大小。"""
    k = float(o.get('scale') or 1)
    if o.get('track_kind') == 'text' or 'text' in o:
        px = float(o.get('size') or 8) * 7.5 * min(W, H) / 1080
        lines = str(o.get('text') or ' ').split(chr(10))
        wide = max(sum(0.55 if ord(ch) < 128 else 1.0 for ch in line) for line in lines)
        return (wide * px * k + px * 0.4) / 2, (len(lines) * px * 1.3 * k + px * 0.4) / 2
    mw, mh = (W, H) if o.get('solid') or not size else size
    crop = o.get('crop') if isinstance(o.get('crop'), dict) else {}
    l, t, r, b = (float(crop.get(x) or 0) for x in 'ltrb')
    pw, ph = max(1.0, mw * (1 - l - r)), max(1.0, mh * (1 - t - b))
    fit = min(W / pw, H / ph) * k
    return pw * fit / 2, ph * fit / 2


def media_size(work, o, host):
    """画面叠层的素材宽高（量不到回 None，按画布大小算）。"""
    if o.get('track_kind') == 'text' or 'text' in o or o.get('solid') or not o.get('media'):
        return None
    try:
        info = host.media().probe(str(Path(work) / o['media']))
        return float(info['width']), float(info['height'])
    except Exception:   # noqa: BLE001  量不到就按画布大小估
        return None


def anchor_of(where, person, face, W, H, place, half=(0.0, 0.0), strict=False, measure=False):
    """叠层在 t_ref 那一刻该摆的画布位置（叠层的中心）。person 是素材像素里的框 (x, y, w, h)；face=True 时它是脸，人的身子按脸往下推。
    左右上下都按画布上看到的算（片段镜像过也一样）；half 是叠层的半宽、半高，挂在旁边时贴着人留一小段空，不会因为脸大就甩到别人身上。
    摆出画面就换到对面（右换左、上换下）。回 (画布 X, Y, 实际摆的位置)；两边都摆不下时往画面里推（「身上」「脸上」不推，照旧对准人），
    strict 时不推、回 None；measure 时多回一项往里推了多少像素。"""
    px, py, pw, ph = person
    (x1, y1), (x2, y2) = to_canvas(place, (px, py)), to_canvas(place, (px + pw, py + ph))
    x, y, w, h = min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)
    cx, cy = x + w / 2, y + h / 2
    a, b = half
    if face:
        gap, top = 0.25 * w, y - 0.35 * h   # 头顶比认到的脸框再高一点
        chest, foot = y + 2.2 * h, y + 7.5 * h
        spots = dict(right=(x + w + gap + a, cy), left=(x - gap - a, cy), above=(cx, top - gap - b), below=(cx, foot + gap + b),
                     body=(cx, chest), face=(cx, cy), upright=(x + w + a, top - b), upleft=(x - a, top - b),
                     downright=(x + w + gap + a, y + 2 * h + b), downleft=(x - gap - a, y + 2 * h + b))
    else:
        gap = 0.15 * max(w, h)
        spots = dict(right=(x + w + gap + a, cy), left=(x - gap - a, cy), above=(cx, y - gap - b), below=(cx, y + h + gap + b), body=(cx, cy), face=(cx, cy),
                     upright=(x + w + a, y - b), upleft=(x - a, y - b), downright=(x + w + a, y + h + b), downleft=(x - a, y + h + b))

    def inside(p):
        X, Y = p
        ok = 0.02 * W <= X - a and X + a <= 0.98 * W and 0.02 * H <= Y - b and Y + b <= 0.98 * H
        return ok if (a or b) else 0.04 * W <= X <= 0.96 * W and 0.04 * H <= Y <= 0.96 * H, (X, Y)
    ok, XY = inside(spots[where])
    if not ok and where in FLIP:
        ok2, XY2 = inside(spots[FLIP[where]])
        if ok2:
            return XY2[0], XY2[1], FLIP[where]
    if strict and not ok:
        return None
    X, Y = XY
    PX, PY = (X, Y) if ok or where in ('body', 'face') else (min(0.98 * W - a, max(0.02 * W + a, X)), min(0.98 * H - b, max(0.02 * H + b, Y)))
    return (PX, PY, where, math.hypot(PX - X, PY - Y)) if measure else (PX, PY, where)


# ---- 时间线 ----
def load_episode(work, ep, host):
    if not ep or re.search(r'[\\/:]|\.\.', ep) or ep.startswith('.'):
        raise host.Bad(f'集名「{ep}」不对：只写集名（cut show 看有哪几集），不带斜杠、冒号和 ..。')
    file = work / '时间线' / f'{ep}.json'
    if linked(work, file) or not file.resolve().is_relative_to((work / '时间线').resolve()):
        raise host.Bad(f'时间线/{ep}.json 不在项目的 时间线/ 文件夹里（路上有链接），不读。')
    if not file.is_file():
        raise host.Bad(f'没有 {ep} 这一集（时间线/{ep}.json）。用 cut show 看有哪几集。')
    try:
        raw = file.read_bytes()
        doc = json.loads(raw.decode('utf-8-sig'))
    except ValueError:
        raise host.Bad(f'时间线/{ep}.json 读不出来，先用 cut show {ep} 看看。')
    return doc, file, raw


def clip_by_id(doc, cid, host):
    for t in doc.get('tracks') or []:
        for c in t.get('clips') or []:
            if c.get('id') == cid:
                return dict(c, track_kind=t.get('kind'), track_id=t.get('id'))
    raise host.Bad(f'这一集里没有片段 {cid}。用 cut show 看片段编号。')


def check_video(c, cid, host):
    if c['track_kind'] != 'video' or not c.get('media') or c.get('solid') or c.get('freeze'):
        raise host.Bad(f'{cid} 不是一段视频（文字、纯色、定格、声音不能跟）。写画面轨上那段实拍视频的编号。')
    if c.get('reverse'):
        raise host.Bad(f'{cid} 是倒放的，跟住还不会换算倒放；先取消倒放，或者跟住以后再倒放叠层。')
    moving = [p for p in ('x', 'y', 'scale', 'rotation') if (c.get('keys') or {}).get(p)]
    if moving or float(c.get('rotation') or 0):
        raise host.Bad(f'{cid} 自己在画布上动或转着（{"、".join(moving) or "rotation"}），跟住还不会换算；先去掉它的位置、缩放、转角关键帧和转角。')


def video_place(c, mw, mh, W, H):
    """这段视频在画布上怎么摆（和 model.js 的 layout 一样）：素材按裁剪后的大小放进画布，乘缩放，中心挪到 x、y（y 向上）。"""
    crop = c.get('crop') or {}
    l, t, r, b = (float(crop.get(k) or 0) for k in 'ltrb')
    sw, sh = mw * (1 - l - r), mh * (1 - t - b)
    s = min(W / sw, H / sh) * float(c.get('scale') or 1)
    return dict(s=s, ox=mw * l + sw / 2, oy=mh * t + sh / 2, cx=W / 2 + float(c.get('x') or 0) * W / 2, cy=H / 2 - float(c.get('y') or 0) * H / 2,
                fx=-1 if c.get('flip_h') else 1, fy=-1 if c.get('flip_v') else 1)


def to_canvas(place, p):
    return place['cx'] + (p[0] - place['ox']) * place['s'] * place['fx'], place['cy'] + (p[1] - place['oy']) * place['s'] * place['fy']


def value_at(c, prop, t_local, default):
    """片段 c 在它自己第 t_local 秒的 prop（有关键帧时按直线插，曲线不算；没有就用静态值）。"""
    points = (c.get('keys') or {}).get(prop)
    if not points:
        v = c.get(prop)
        return float(default if v is None else v)
    pts = sorted(points, key=lambda p: p[0])
    if t_local <= pts[0][0]:
        return float(pts[0][1])
    for p, q in zip(pts, pts[1:]):
        if p[0] <= t_local <= q[0]:
            u = (t_local - p[0]) / (q[0] - p[0]) if q[0] > p[0] else 1
            return float(p[1]) + (float(q[1]) - float(p[1])) * u
    return float(pts[-1][1])


def overlay_keys(o, s, e, t_ref, fps_tl, W, H, place, pts, szs, frame_at, ref, follow_size, anchor=None):
    """叠层 o 在时间线 [s, e) 里每一格的 x、y（和 scale）：保持 t_ref 那一刻它和被跟住的东西之间的相对位置。
    frame_at(时间线秒) 回那一刻对着第几帧。回 (新的 keys, 关键帧个数, (x、y 离该在的地方最多差几画布像素, 在时间线第几秒))。"""
    X0, Y0 = to_canvas(place, pts[ref])
    size0 = szs[ref] or 1
    local_ref = t_ref - o['start']
    text = o.get('track_kind') == 'text' or 'text' in o
    ox, oy = value_at(o, 'x', local_ref, 0), value_at(o, 'y', local_ref, -0.8 if text else 0)   # 没写 y 的文字片段剪辑页、导出放在 -0.8（model.js）
    sc0 = value_at(o, 'scale', local_ref, 1)
    dX, dY = (W / 2 + ox * W / 2) - X0, (H / 2 - oy * H / 2) - Y0
    if anchor is not None:   # --put 片段@右 这样说了摆在哪：那一刻摆到 anchor（画布像素），之后保持这个相对位置
        dX, dY = anchor[0] - X0, anchor[1] - Y0
    xs, ys, ss = [], [], []
    # 关键帧打在时间线的帧格上（导出、预览就在这些时刻取画面），两头再各加一个
    grid = [g / fps_tl for g in range(math.ceil(s * fps_tl - 1e-6), math.floor(e * fps_tl + 1e-6) + 1)]
    times = sorted({round(s, 6), *(round(g, 6) for g in grid if s < g < e), round(e, 6)})
    for t in times:
        i = frame_at(t)
        X, Y = to_canvas(place, pts[i])
        f = (szs[i] or size0) / size0 if follow_size else 1.0
        lt = max(0.0, round(t - o['start'], 6))
        cx, cy = X + dX * f, Y + dY * f
        xs.append([lt, round(min(50.0, max(-50.0, (cx - W / 2) / (W / 2))), 6)])   # cut 收的范围（KEYRANGE）
        ys.append([lt, round(min(50.0, max(-50.0, (H / 2 - cy) / (H / 2))), 6)])
        ss.append([lt, round(min(20.0, max(0.01, sc0 * f)), 6)])
    keys = {k: v for k, v in (o.get('keys') or {}).items() if v and k not in ('x', 'y') and not (follow_size and k == 'scale')}   # 空的不带（cut 不收）
    a_l, b_l = s - o['start'] - 1e-6, e - o['start'] + 1e-6   # 叠层比视频长时，跟的那几秒以外它自己原来的位置关键帧留着，也占导出的名额
    off, off_t = 0.0, s
    for prop, pts_, tol, px in (('x', xs, RDP_PX / (W / 2), W / 2), ('y', ys, RDP_PX / (H / 2), H / 2), ('scale', ss, RDP_SCALE, 0)):
        if prop == 'scale' and not follow_size:
            continue
        outside = [p for p in (o.get('keys') or {}).get(prop) or [] if not a_l <= p[0] <= b_l]
        kept, worst, at = fewest(pts_, tol, max(2, MOST_KEYS - len(outside)))
        keys[prop] = sorted(kept + outside, key=lambda p: p[0])
        if worst * px > off:
            off, off_t = worst * px, at + o['start']
    return keys, sum(len(keys[p]) for p in ('x', 'y', 'scale') if p in keys and (p != 'scale' or follow_size)), (off, off_t)


def like(work, a, doc, file, raw_before, video, overlays, W, H, fps_tl, host, ctx):
    """--like 已跟好的片段：不再认人，照抄它的 x、y（和 scale）路线给新的叠层，各自保持出现那一刻摆好的相对位置。"""
    src = clip_by_id(doc, a['like'], host)
    if not any((src.get('keys') or {}).get(p) for p in ('x', 'y')):
        raise host.Bad(f'{a["like"]} 没有位置关键帧，没有路线可抄。先用 post 跟住 让它跟上人，再 --like {a["like"]}。')
    rows, notes = [], []
    for cid, o in zip(a['put'], overlays):
        if cid == a['like']:
            raise host.Bad(f'--put 里的 {cid} 就是 --like 的那个，抄给它自己没有意思。')
        s, e = max(o['start'], src['start']), min(o['start'] + o['duration'], src['start'] + src['duration'])
        if e - s < 1 / fps_tl:
            raise host.Bad(f'{cid} 和 {a["like"]} 在时间线上没有重叠的时候，抄不了路线。')
        props = [p for p in ('x', 'y', 'scale') if (src.get('keys') or {}).get(p)]
        keys = {k_: v for k_, v in (o.get('keys') or {}).items() if v and k_ not in props}   # 没抄到的（比如它自己的弹出大小）照留
        grid = sorted({round(s, 6), *(round(g / fps_tl, 6) for g in range(math.ceil(s * fps_tl), math.floor(e * fps_tl) + 1) if s < g / fps_tl < e), round(e, 6)})
        n = 0
        # 新叠层还没摆过位置（没写 x、y，或者剪辑页加的、停在正中）：摆在借的那个正上方，上面放不下放正下方
        loose = not any((o.get('keys') or {}).get(p) for p in ('x', 'y')) and all(abs(float(o.get(p) or 0)) < 1e-9 for p in ('x', 'y'))
        if loose:
            bs, bn = half_size(src, W, H, media_size(work, src, host))[1], half_size(o, W, H, media_size(work, o, host))[1]
            y_src = value_at(src, 'y', s - src['start'], 0)
            lift = (bs + bn + 4) / (H / 2)
            if y_src + lift + bn / (H / 2) > 1:   # 上面出画面
                lift = -lift
        if loose:
            notes.append(f'{cid} 原来没摆位置，放在 {a["like"]} 正{"上" if lift > 0 else "下"}方')
        for p in props:
            d0 = 0.0 if p == 'scale' else value_at(src, p, s - src['start'], 0)
            mine = value_at(o, p, s - o['start'], -0.8 if p == 'y' and o.get('track_kind') == 'text' else (1 if p == 'scale' else 0))
            if loose and p in ('x', 'y'):
                mine = d0 + (0 if p == 'x' else lift)
            k0 = value_at(src, p, s - src['start'], 1) if p == 'scale' else None
            pts_ = []
            for t in grid:
                v = value_at(src, p, t - src['start'], 0)
                v = mine * v / k0 if p == 'scale' and k0 else mine + (v - d0)   # 位置平移同样多；大小按同样的倍数变
                pts_.append([round(max(0.0, t - o['start']), 6), round(v, 6)])
            outside = [q for q in (o.get('keys') or {}).get(p) or [] if not s - o['start'] - 1e-6 <= q[0] <= e - o['start'] + 1e-6]
            kept, _, _ = fewest(pts_, (RDP_SCALE if p == 'scale' else RDP_PX / (W / 2 if p == 'x' else H / 2)), max(2, MOST_KEYS - len(outside)))
            keys[p] = sorted(kept + outside, key=lambda q: q[0])
            n += len(keys[p])
        rows.append(['set', cid, 'keys=' + json.dumps(keys, ensure_ascii=False, separators=(',', ':'))])
        notes.append(f'{cid}（{s:.2f} 到 {e:.2f} 秒）照 {a["like"]} 的路线写了 {n} 个关键帧')
    if file.read_bytes() != raw_before:
        raise host.Bad(f'这段时间里 {a["ep"]} 被改过了，关键帧没写进去。再运行一次这条命令就按改过的算。')
    rel_rows, text, code = hand_rows(work, a, rows, host, ctx)
    if code != 0:
        return f'路线抄好了，但写进时间线没成：{text}', 1
    return ('照抄了路线：' + '；'.join(notes) + f'。\n这是 cut 的一版改动（改动单 {rel_rows}），cut undo 能撤回。'), 0


def hand_rows(work, a, rows, host, ctx):
    """改动单写进 时间线/处理过的素材/跟踪/，交给 cut 写进时间线。回 (改动单相对路径, cut 的回话, 退出码)。"""
    out_dir = work / '时间线' / '处理过的素材' / '跟踪'
    if linked(work, out_dir):
        raise host.Bad('项目的 时间线/处理过的素材/跟踪 路上有链接（指到别处的文件夹），改动单不往那里写。')
    out_dir.mkdir(parents=True, exist_ok=True)
    name = re.sub(r'[\\/:*?"<>|\s]+', '_', f'{a["ep"]}_{a["clip"]}')
    if a.get('snapshot'):
        rows = dict(timeline=a['snapshot'], rows=rows)
    rows_file = out_dir / f'{name[:80]}_{uuid.uuid4().hex}.json'
    with rows_file.open('x', encoding='utf-8') as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    rel = rows_file.relative_to(work).as_posix()
    hand = ctx.get('post_follow') if isinstance(ctx, dict) else None
    if not callable(hand):
        raise host.Bad('这个项目没开 cut 插件，跟到的位置写不进时间线。改动单在 ' + rel + '，开了 cut 以后用 cut add 集名 --rows 这张单子。')
    text, code = hand(a['ep'], rel)
    return rel, text, code


def fewest(points, tol, most=MOST_KEYS):
    """化简关键帧：每次在离连线最远的那一点切开（rdp），直到都不差过 tol，或者到了 most 个。
    名额不够时先留住最大的来回。回 (留下的点, 留下的点之间最多差多少, 差最多的那一点的时刻)。"""
    n = len(points)
    if n < 3:
        return list(points), 0.0, points[0][0] if points else 0.0

    def worst(a, b):
        (ta, va), (tb, vb) = points[a][:2], points[b][:2]
        far, at = -1.0, None
        for i in range(a + 1, b):
            t, v = points[i][:2]
            u = (t - ta) / (tb - ta) if tb > ta else 0
            d = abs(v - (va + (vb - va) * u))
            if d > far:
                far, at = d, i
        return far, at

    keep = {0, n - 1}
    far, at = worst(0, n - 1)
    heap = [(-far, at, 0, n - 1)] if at is not None else []
    while heap and len(keep) < most and -heap[0][0] > tol:
        _, at, a, b = heapq.heappop(heap)
        keep.add(at)
        for x, y in ((a, at), (at, b)):
            far, mid = worst(x, y)
            if mid is not None:
                heapq.heappush(heap, (-far, mid, x, y))
    left = max(heap, key=lambda h: -h[0], default=None)
    off = max(0.0, -left[0]) if left else 0.0
    return [points[i] for i in sorted(keep)], off, points[left[1]][0] if left else points[0][0]


def rdp(points, tol):
    """去掉落在前后两点连线附近（差不到 tol）的关键帧，形状不变，关键帧少很多。"""
    return fewest(points, tol, len(points))[0]


def lost_frames(spans, fps, frame_at, scores):
    """跟丢的帧，按时间线上叠层真放出来的那几格算（导出在 [开始, 结束) 里每一格取一帧），回时间线第几格。"""
    out = set()
    for s, e in spans:
        g = math.ceil(s * fps - 1e-6)
        while g / fps < e - 1e-6:
            if scores[frame_at(g / fps)] < LOST:
                out.add(g)
            g += 1
    return sorted(out)


def edge_lost(put, spans, lost, fps):
    """每个叠层开头、结尾连着跟丢的那几格（人还没走进画面、已经走出画面）和中间有没有跟丢的：
    [(片段, (起秒, 认出那一刻的秒) 或 None, (最后认出之后的秒, 止秒) 或 None, 中间有没有丢)]。整段都丢的不列。"""
    out = []
    for cid, (s, e) in zip(put, spans):
        gs = list(range(math.ceil(s * fps - 1e-6), math.ceil(e * fps - 1e-6)))
        seen = [g for g in gs if g not in lost]
        if not seen:
            continue
        head = (s, seen[0] / fps) if seen[0] > gs[0] else None
        tail = ((seen[-1] + 1) / fps, e) if seen[-1] < gs[-1] else None
        out.append((cid, head, tail, any(g in lost for g in range(seen[0], seen[-1]))))
    return out


def ranges(frames, fps):
    """时间线第几格 → 「0.36 秒、0.44 到 0.6 秒」：只把挨着的格连成一段。"""
    if not frames:
        return ''
    out, a, b = [], frames[0], frames[0]
    for g in frames[1:]:
        if g == b + 1:
            b = g
            continue
        out.append((a, b))
        a = b = g
    out.append((a, b))
    say = lambda g: f'{round(g / fps, 2):g}'   # noqa: E731
    return '、'.join(f'{say(x)} 秒' if x == y else f'{say(x)} 到 {say(y)} 秒' for x, y in out[:10]) + (f' 等 {len(out)} 段' if len(out) > 10 else '')


def fraction(text):
    m = re.fullmatch(r'(\d+)/(\d+)', str(text or ''))
    return int(m[1]) / int(m[2]) if m and int(m[2]) else None


# ---- 读画面 ----
def decode(host, src, s0, s1, mw, mh, k, face_k, work, cv2, np, stopping=lambda: False):
    """素材第 s0 到 s1 秒解成小灰度图（长边 SMALL）；--face 时同时在长边 SIDE 的彩色图上认脸。回 (小图列表, 每帧认到的脸, 第一帧的素材秒)。"""
    media = host.media()
    big = face_k if face_k else k
    bw, bh = max(2, round(mw * big / 2) * 2), max(2, round(mh * big / 2) * 2)
    fmt = 'rgb24' if face_k else 'gray'
    args = ['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', '-ss', f'{s0:.6f}', '-i', str(src), '-t', f'{max(0.05, s1 - s0):.6f}', '-an', '-sn',
            '-vf', f'scale={bw}:{bh}:flags=area,format={fmt}', '-fps_mode', 'passthrough', '-f', 'rawvideo', '-pix_fmt', fmt, '-']   # 一帧一帧原样出，不补不丢
    det = None
    if face_k:
        from . import faces
        det = faces.Detector(str(work))
        if det.det is None and (det.haar is None or det.haar.empty()):
            raise host.Bad('人脸模型没下载成，这台电脑上也没有 OpenCV 自带的正脸模型，认不了脸。' + (det.note or '') + '连上网再做一次，或者不写 --face、用 --box 框住要跟的那一块。')
    proc = media.start(args, stdout=True)
    watch = media.Watch(proc)
    size = bw * bh * (3 if face_k else 1)
    frames, found = [], []
    sw, sh = max(2, round(mw * k)), max(2, round(mh * k))
    try:
        while True:
            if stopping():   # 这件活被停下：结束 ffmpeg，照实说
                raise host.Bad('这件活被停下了，跟住没做完，时间线没改。')
            watch.waiting()
            buf = proc.stdout.read(size)
            watch.alive()
            if not buf or len(buf) < size:
                break
            img = np.frombuffer(buf, np.uint8).reshape(bh, bw, 3 if face_k else 1)
            if face_k:
                found.append([[v * k / big for v in f[:4]] for f in det.faces(img)])   # 换到小图坐标
                g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
            else:
                g = img[..., 0]
            frames.append(cv2.resize(g, (sw, sh), interpolation=cv2.INTER_AREA) if (bw, bh) != (sw, sh) else g.copy())
        proc.wait()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        err = watch.done()
    if watch.stalled:
        raise host.Bad(f'读画面的 ffmpeg 卡住了 {watch.limit} 秒没动静，被停掉了，只读到 {len(frames)} 帧；没拿截短的画面写关键帧。再运行一次，还卡就把叠层切短分几次跟。')
    if proc.returncode not in (0, None) and not frames:
        raise host.Bad(f'读画面没成：{err.strip()[-300:]}')
    return frames, found if face_k else None, s0


def seed_box(a, found, ref, k, face_k, place, W, H, host, t_ref):
    """从哪一块开始跟（小图坐标 x, y, w, h）。--face 时取那一刻框里（没框就最大）的那张脸。
    左、右、中间按画布上看到的算（片段镜像、裁剪、放大过也一样），画面外看不见的脸不算。"""
    if not a['face']:
        x, y, w, h = a['box']
        return [x * k, y * k, w * k, h * k]
    faces_now = found[ref] if found else []
    if a['box']:
        x, y, w, h = (v * k for v in a['box'])
        faces_now = [f for f in faces_now if x <= f[0] + f[2] / 2 <= x + w and y <= f[1] + f[3] / 2 <= y + h]
    if not faces_now:
        where = '--box 框里' if a['box'] else '这一刻画面里'
        raise host.Bad(f'时间线第 {t_ref:g} 秒{where}没认出脸。换一个他脸看得清的时刻（--at 秒，或 --box …@秒；时间线上的秒），或者不写 --face、直接框住他身上的一块。')
    seen = canvas_faces(faces_now, k, place, W, H, None)
    if not seen:
        raise host.Bad(f'时间线第 {t_ref:g} 秒认出的脸都在画面外（片段裁掉或放大出去的那块），画面上看不见。换一个时刻（--at 秒），或者 --box 框住要跟的人。')
    who = a.get('who')
    seen = canvas_faces(faces_now, k, place, W, H, who)
    order = [f for _, f in seen]
    if isinstance(who, int):
        if who > len(order):
            raise host.Bad(f'时间线第 {t_ref:g} 秒画面里只认出 {len(order)} 张脸，没有从左数第 {who} 个。换一个时刻（--at 秒）或者少数一个。')
        f = order[who - 1]
    elif who == 'left':
        f = order[0]
    elif who == 'right':
        f = order[-1]
    elif who == 'center':
        f = seen[min(range(len(seen)), key=lambda i: abs(seen[i][0] - W / 2))][1]
    else:
        f = max(order, key=lambda f: f[2] * f[3])
    X = seen[order.index(f)][0]
    side = X < W / 3 and '左边' or X > W * 2 / 3 and '右边' or '中间'
    if len(order) == 1 and (who == 'left' and X > W / 2 or who == 'right' and X < W / 2):
        say, there = ('左边', '右半边') if who == 'left' else ('右边', '左半边')
        raise host.Bad(f'时间线第 {t_ref:g} 秒画面上只认出一张脸，在画面{there}；{say}那个人的脸没认出来（侧着、被挡住、打了码或太小）。'
                       f'换一个{say}那人脸看得清的时刻（--at 秒），或者用 --box 框住{say}那人身上一块（look frames 素材 --at 秒 --ruler 量坐标）。'
                       f'画面里本来就只有这一个人的话，去掉「{say[0]}」只写 --face 就行。')
    a['picked'] = (order.index(f) + 1, len(order), side)
    return list(f[:4])


def box_at(person, center, size):
    """第 ref 帧跟住的那块 person（素材像素 x, y, w, h）挪到另一帧：中心换成那一帧跟到的位置，大小按那一帧的对角线放大缩小。"""
    x, y, w, h = person
    r = size / math.hypot(w, h) if size else 1.0
    return [center[0] - w * r / 2, center[1] - h * r / 2, w * r, h * r]


def canvas_faces(faces_now, k, place, W, H, who):
    """这一帧认到的脸里画面上看得见的那些，按画布上从左到右排：[(画布上的中心 X, 脸)]。按左、右、中间挑人时边上很小的路人脸不算。"""
    seen = []
    for f in faces_now:
        X, Y = to_canvas(place, ((f[0] + f[2] / 2) / k, (f[1] + f[3] / 2) / k))
        if 0 <= X <= W and 0 <= Y <= H:
            seen.append((X, f))
    if seen and who in ('left', 'right', 'center'):
        big = max(f[2] * f[3] for _, f in seen)
        seen = [(X, f) for X, f in seen if f[2] * f[3] >= big * 0.25]
    return sorted(seen, key=lambda q: q[0])


def clearer(who, found, ref, spans, k, place, W, H):
    """要左边、右边或从左数第几个人，第 ref 帧却看不出是谁（只认出中间或另一边一张脸、人数不够）：在叠层的那几段帧里找离 ref 最近、
    连着 STEADY 帧都看得出是谁的一帧（认出两张以上的脸，或者唯一那张就在要的那一边的三分之一里）。ref 本来就看得出、或者哪儿都找不到回 None。"""
    memo = {}

    def plain(i):
        if i not in memo:
            seen = canvas_faces(found[i], k, place, W, H, who) if 0 <= i < len(found) else []
            memo[i] = (len(seen) >= who if isinstance(who, int) else
                       len(seen) >= 2 or len(seen) == 1 and (seen[0][0] < W / 3 if who == 'left' else seen[0][0] > W * 2 / 3))
        return memo[i]
    if plain(ref):
        return None
    steady = [i for lo, hi in spans for i in range(lo, hi - STEADY + 2) if all(plain(j) for j in range(i, i + STEADY))]
    return min(steady, key=lambda i: abs(i - ref), default=None)


# ---- 跟踪 ----
def track(frames, ref, box, cv2, np, found=None):
    """从第 ref 帧那一块往前、往后逐帧找。回 (每帧中心 (x, y) 或 None, 每帧大小（框的对角线）或 None, 每帧相似度)。"""
    n = len(frames)
    H, W = frames[0].shape[:2]
    x, y, w, h = box
    iw, ih = max(8, int(w * 0.6)), max(8, int(h * 0.6))   # 框中间的一块当样子：框边上多半是背景
    cx, cy = x + w / 2, y + h / 2
    tpl0 = crop(frames[ref], cx, cy, iw, ih)
    diag0 = math.hypot(w, h)
    centers, sizes, scores = [None] * n, [None] * n, [0.0] * n
    centers[ref], sizes[ref], scores[ref] = (cx, cy), diag0, 1.0
    for step in (1, -1):
        tpl = tpl0.astype(np.float32)
        px, py, k, miss, vx, vy = cx, cy, 1.0, 0, 0.0, 0.0   # 这一路上每帧平均走多少（跟丢时照这个往前估它在哪）
        i = ref + step
        while 0 <= i < n:
            g = frames[i]
            # 找的范围：平时是样子的 1.5 倍加画面的 5%；跟丢以后按它自己走的速度往前估位置，范围只按它的速度放大（最多 25 帧的路），不往四面八方一直扩
            qx, qy = min(max(0.0, px + vx * miss), W - 1.0), min(max(0.0, py + vy * miss), H - 1.0)   # 估的位置不出画面：它从哪儿不见的就还在那附近等它回来
            reach = max(iw, ih) * 1.5 + 0.05 * max(W, H) + math.hypot(vx, vy) * min(miss, 25)
            best = None
            for s in SCALES:
                if found is None and not SCALE_RANGE[0] <= k * s <= SCALE_RANGE[1]:   # 认脸时大小跟着认到的脸走，不会漂，不限
                    continue
                tw, th = max(8, round(tpl0.shape[1] * k * s)), max(8, round(tpl0.shape[0] * k * s))
                x0, y0 = max(0, int(qx - tw / 2 - reach)), max(0, int(qy - th / 2 - reach))
                x1, y1 = min(W, int(qx + tw / 2 + reach) + 1), min(H, int(qy + th / 2 + reach) + 1)
                if x1 - x0 < tw or y1 - y0 < th:
                    continue
                t = cv2.resize(tpl, (tw, th), interpolation=cv2.INTER_AREA).astype(np.uint8)
                res = cv2.matchTemplate(g[y0:y1, x0:x1], t, cv2.TM_CCOEFF_NORMED)
                _, val, _, loc = cv2.minMaxLoc(res)
                if best is None or val > best[0] + (SCALE_MARGIN if s != 1.0 else 0):
                    best = (val, x0 + loc[0] + tw / 2, y0 + loc[1] + th / 2, k * s)
            hit = best is not None and best[0] >= (REACQ if miss else LOST)
            if hit and miss:   # 跟丢以后找到的那一块还得像最初那个样子，不然多半是旁边另一个人
                tw, th = max(8, round(tpl0.shape[1] * best[3])), max(8, round(tpl0.shape[0] * best[3]))
                here = crop(g, best[1], best[2], tw, th)
                if here.shape[:2] != (th, tw) or float(cv2.matchTemplate(here, cv2.resize(tpl0, (tw, th), interpolation=cv2.INTER_AREA), cv2.TM_CCOEFF_NORMED).max()) < REACQ_FIRST:
                    hit = False
            if found is not None:   # --face：跟着的位置附近认到脸，就贴回脸上（位置和大小都按脸）
                cur = diag0 * k
                near = [f for f in found[i] if math.hypot(f[0] + f[2] / 2 - (best[1] if hit else px), f[1] + f[3] / 2 - (best[2] if hit else py)) < FACE_SNAP * max(f[2], w * k)
                        and 0.75 <= math.hypot(f[2], f[3]) / cur <= 1.33]   # 大小差不多的才算同一个人（远处、近处另一张脸不贴）
                if near and (miss or not hit):   # 这一帧花纹没对上（被挡住、跟丢）：认到的脸还要像最初那个样子才贴（旁边那个人走过挡住她时，他的脸会从她的位置过去）
                    near = [f for f in near if same_look(g, f, tpl0, cv2, math.hypot(f[2], f[3]) / diag0)]
                if not near and hit:   # 认脸跟时人走到画面边上、脸出了画面：花纹多半对到了别处（背景、旁人），算跟丢，停在她露脸的最后位置
                    ew, eh = 0.75 * w * k, 0.75 * h * k   # 上一帧她的脸框离画面边不到四分之一张脸就算在边上
                    if px < ew or px > W - ew or py < eh or py > H - eh:
                        hit = False
                if near:
                    f = min(near, key=lambda f: math.hypot(f[0] + f[2] / 2 - px, f[1] + f[3] / 2 - py))
                    best = (max(best[0] if best else 0, 0.99), f[0] + f[2] / 2, f[1] + f[3] / 2, math.hypot(f[2], f[3]) / diag0)
                    hit = True
            if hit:
                if not miss:   # 连着跟到的才算进速度（跟丢后重新找到那一下的跳不算）
                    vx, vy = vx * 0.7 + (best[1] - px) * 0.3, vy * 0.7 + (best[2] - py) * 0.3
                val, px, py, k = best
                centers[i], sizes[i], scores[i], miss = (px, py), diag0 * k, val, 0
                tw, th = max(8, round(tpl0.shape[1] * k)), max(8, round(tpl0.shape[0] * k))
                inside = tw / 2 <= px <= W - tw / 2 and th / 2 <= py <= H - th / 2
                if val >= UPDATE and inside:   # 慢慢换成新的样子：人转身、光变了也跟得住，又不会被背景带跑；挨着画面边时不换（那一块是歪的）
                    new = crop(g, px, py, tw, th)
                    if new.shape[:2] == (th, tw):
                        new = cv2.resize(new, (tpl0.shape[1], tpl0.shape[0]), interpolation=cv2.INTER_AREA).astype(np.float32)
                        tpl = tpl * (1 - BLEND) + new * BLEND
            else:
                scores[i], miss = min(best[0] if best else 0.0, LOST * 0.999), miss + 1   # 没认的一帧都算跟丢（像但不够像、没过重新找到那一关的也算）
            i += step
    return centers, sizes, scores


def packet_times(host, src, s0, s1, info):
    """素材第 s0 到 s1 秒里每一帧的时间（和时间线的 in 一样从容器起点算），读包头不解码；读不出回 []。
    解码从 s0 起（-ss），出来的第 i 帧就是这里的第 i 个（-fps_mode passthrough：不补不丢）。变帧率的片子也照真的帧算。"""
    start = float(info.get('start') or 0)
    try:
        got = [t - start for t in host.media().frame_times(str(src), s0 + start - 1, s1 + start + 1)]
    except Exception:   # 包头读不出（坏文件、ffprobe 超时）：由调用的人按帧率估
        return []
    return [t for t in got if s0 <= t < s1]


def slack(host, src):
    """素材帧时刻取整带来的余量（秒），和 export.cjs 的 slackOf 一样：时间单位不粗于 2 毫秒、一帧又不是整数个单位时给半个单位。"""
    try:
        code, out, err = host.media().run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=time_base,r_frame_rate', '-of', 'json', str(src)], timeout=60)
    except Exception:   # ffprobe 超时、起不来：不给余量（和量不到时间单位一样）
        return 0.0
    try:
        st = (json.loads(out or b'{}').get('streams') or [{}])[0]
        a, b = (int(x) for x in st.get('time_base', '').split('/'))
        fa, fb = (int(x) for x in st.get('r_frame_rate', '').split('/'))
    except (ValueError, TypeError):
        return 0.0
    tick = a / b if a > 0 and b > 0 else 0
    if not 0 < tick <= 2e-3 or fa > 0 and fb > 0 and (fb * b) % (fa * a) == 0:
        return 0.0
    return tick / 2


def linked(work, path):
    """从项目文件夹到 path 的路上有没有链接或目录联接（指到项目外面去）。"""
    top, cur = Path(work), Path(path)
    parts = cur.relative_to(top).parts if cur.is_relative_to(top) else ()
    p = top
    for part in parts:
        p = p / part
        try:
            if p.is_symlink() or (hasattr(p, 'is_junction') and p.is_junction()):
                return True
        except OSError:
            return True
    return False


def smooth(pts, szs, r=2):
    """前后 r 帧平均（认脸的位置和大小每帧差一两个像素，不平均标签会抖、会一胀一缩）。"""
    out_p, out_s = [], []
    for i in range(len(pts)):
        near = [j for j in range(max(0, i - r), min(len(pts), i + r + 1)) if pts[j] is not None]
        if pts[i] is None or not near:
            out_p.append(pts[i])
            out_s.append(szs[i])
            continue
        out_p.append((sum(pts[j][0] for j in near) / len(near), sum(pts[j][1] for j in near) / len(near)))
        out_s.append(sum(szs[j] for j in near) / len(near))
    return out_p, out_s


def same_look(g, f, tpl0, cv2, ratio=1.0):
    """认到的这张脸那一块，和最初跟的那一块像不像（不低于 REACQ_FIRST）。ratio 是这张脸比最初大几倍：按它取一块再缩回最初的大小比。"""
    cx, cy = f[0] + f[2] / 2, f[1] + f[3] / 2
    th, tw = tpl0.shape[:2]
    sw, sh = max(2, round(tw * ratio)), max(2, round(th * ratio))
    here = crop(g, cx, cy, sw, sh)
    if here.shape[:2] != (sh, sw):
        return False
    if (sw, sh) != (tw, th):
        here = cv2.resize(here, (tw, th), interpolation=cv2.INTER_AREA)
    return float(cv2.matchTemplate(here, tpl0, cv2.TM_CCOEFF_NORMED).max()) >= REACQ_FIRST


def crop(g, cx, cy, w, h):
    H, W = g.shape[:2]
    x0, y0 = int(round(cx - w / 2)), int(round(cy - h / 2))
    x0, y0 = min(max(0, x0), max(0, W - w)), min(max(0, y0), max(0, H - h))
    return g[y0:y0 + h, x0:x0 + w]


def fill(pts, szs):
    """跟丢的帧（None）停在最近一次跟到的位置：往后的接前一个，开头接后一个。"""
    last = next((i for i, p in enumerate(pts) if p is not None), None)
    if last is None:
        return
    for i in range(len(pts)):
        if pts[i] is None:
            j = i - 1 if i > 0 and pts[i - 1] is not None else next((x for x in range(i, len(pts)) if pts[x] is not None), last)
            pts[i], szs[i] = pts[j], szs[j]
