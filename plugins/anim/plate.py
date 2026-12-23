"""三维、图形动画叠到实拍上：拿实拍一段当参照（anim new --plate），放进时间线时连那段实拍一起交给 cut，--push 整体推近。

anim new 名字 --plate 素材 [--from 秒] [--to 秒]：分镜记 plate {media, from, to}，自动是叠加层（底透明，3D 地面只留影子）；
画面大小、帧率照那一集（没有集就照这段实拍），第一场不写 --dur 就和这段实拍一样长（一场最多 30 秒）。
anim put 名字 集名 [--at 秒] [--track 轨] [--x --y --scale] [--push 倍数] [--no-plate]：一张编辑清单交给 cut，一版放好：
实拍那段放主轨（不写 --at 接在主轨末尾）、叠加层挪到同一秒实拍上面一条轨（写了 --track 就放那条）、照 --x/--y/--scale 摆，
--push 加一行 cut motion --from --to --clips @实拍,@叠加层，只推这两段，角标、水印这些别的层不跟着动。
推近的算法在 cut 那边（plugins/cut/together.py）：每层绕同一点按同一条曲线放大，叠加层和实拍不错位。"""
import json
import math
import re
import subprocess
from pathlib import Path

from . import work as W
from .work import Bad

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
VIDEO = ('.mp4', '.mov', '.mkv', '.avi', '.webm', '.m4v', '.mxf', '.ts', '.mts', '.wmv', '.flv')
SCENE_MAX = 30.0   # 一场最长几秒（main.duration 的上限）


def probe(path):
    """{width, height, fps, duration}（手机竖拍带旋转的，宽高按看到的样子对调）；没有 ffprobe 或读不出回 None（和 cut 一样从 PATH 找 ffprobe）。"""
    try:
        done = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                               'stream=width,height,avg_frame_rate:stream_tags=rotate:stream_side_data=rotation:format=duration',
                               '-of', 'json', str(path)], capture_output=True, timeout=20, creationflags=HIDE, stdin=subprocess.DEVNULL)
        data = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')
        s = (data.get('streams') or [{}])[0]
        fps = None
        if re.fullmatch(r'\d+/\d+', str(s.get('avg_frame_rate') or '')):
            a, b = map(int, s['avg_frame_rate'].split('/'))
            fps = round(a / b, 3) if a and b else None
        w, h = int(s.get('width') or 0), int(s.get('height') or 0)
        turn = [(s.get('tags') or {}).get('rotate')] + [x.get('rotation') for x in s.get('side_data_list') or [] if isinstance(x, dict)]
        if any(t not in (None, '') and abs(int(float(t))) % 180 == 90 for t in turn):
            w, h = h, w
        return dict(width=w, height=h, fps=fps, duration=float((data.get('format') or {}).get('duration') or 0) or None)
    except (OSError, subprocess.SubprocessError, ValueError, TypeError):
        return None


def seconds(raw, what):
    try:
        v = float(str(raw).rstrip('s秒'))
    except ValueError:
        raise Bad(f'{what} 写秒数，比如 {what} 6。你写的是 {raw!r}。') from None
    if not math.isfinite(v) or v < 0:
        raise Bad(f'{what} 写一个不小于 0 的秒数。你写的是 {raw!r}。')
    return round(v, 6)


def of(work, a):
    """anim new --plate：核素材在项目里、是带画面的视频、秒数对，回 (plate 字典, 量到的素材信息或 None)。没写 --plate 回 (None, None)。"""
    media = (getattr(a, 'plate', '') or '').strip().replace('\\', '/')
    if not media:
        if getattr(a, 'plate_from', None) not in (None, '') or getattr(a, 'plate_to', None) not in (None, ''):
            raise Bad('--from、--to 是给 --plate 那段实拍用的：anim new 名字 --plate 素材/实拍.mp4 --from 0 --to 6。')
        return None, None
    root = Path(work).resolve()
    path = Path(work) / media
    parts = Path(media).parts
    inside = (not media.startswith('/') and ':' not in media and '..' not in parts and path.is_file()
              and not any(W.linked(Path(work).joinpath(*parts[:i + 1])) for i in range(len(parts))) and root in path.resolve().parents)
    if not inside:
        raise Bad(f'项目里没有 {media}。--plate 写项目里的实拍，从项目文件夹算起（比如 素材/街景.mp4）；不在项目里先拷进 素材/。')
    info = probe(path)
    if (info and not (info.get('width') and info.get('height'))) or (info is None and path.suffix.lower() not in VIDEO):
        raise Bad(f'{media} 不是带画面的视频。--plate 写一段实拍视频。')
    start = seconds(a.plate_from, '--from') if a.plate_from not in (None, '') else 0.0
    long = (info or {}).get('duration')
    if a.plate_to in (None, ''):
        if not long:
            raise Bad(f'量不出 {media} 有多长，写上 --to 秒（截到第几秒）。')
        end = round(long, 6)
    else:
        end = seconds(a.plate_to, '--to')
    if end - start < 0.5:
        raise Bad(f'--to 要比 --from 至少晚 0.5 秒（截 {start:g} 到 {end:g} 秒不行）。')
    if long and end > long + 0.05:
        raise Bad(f'{media} 只有 {long:g} 秒，截不到第 {end:g} 秒。')
    if end - start > W.MAX_TOTAL:
        raise Bad(f'参照的实拍最长 {W.MAX_TOTAL:g} 秒（一段动画最长这么多），现在是 {end - start:g} 秒；写 --from、--to 截短一点。')
    return {'media': media, 'from': start, 'to': end}, info


def canvas_of(seen):
    """没有集时照实拍定画布：宽高取双数、最长边不超过 3840（同比例缩），帧率不在 10 到 60 之间按 30。回 (size, fps, 补一句)。"""
    w, h = int(seen['width']), int(seen['height'])
    if max(w, h) > 3840:
        f = 3840 / max(w, h)
        w, h = w * f, h * f
    w, h = max(240, int(round(w / 2)) * 2), max(240, int(round(h / 2)) * 2)
    fps = float(seen.get('fps') or 30)
    note = ''
    if not 10 <= fps <= 60:
        note = f'（实拍是 {fps:g} 帧/秒，动画按 30 帧/秒做；要别的写 --fps）'
        fps = 30.0
    return [w, h], fps, note


def length(plate):
    return round(float(plate['to']) - float(plate['from']), 6)


def said_new(name, plate):
    n = length(plate)
    first = (f'第一场不写 --dur 就是 {n:g} 秒' if n <= SCENE_MAX
             else f'一场最长 {SCENE_MAX:g} 秒，第一场不写 --dur 是 {SCENE_MAX:g} 秒，后面接着加场凑够 {n:g} 秒')
    return (f'参照的实拍是 {plate["media"]} 第 {plate["from"]:g} 到 {plate["to"]:g} 秒（{n:g} 秒）：每场加起来凑够 {n:g} 秒，{first}。'
            f'加标题卡、图表：anim add {name} 标题|柱状 …（--place 摆位置）。渲好会给一张叠在这段实拍上的看样图。'
            f'放进时间线：anim put {name} 集名 [--push 1.08]，实拍那段和叠加层一起放好，--push 整幅画面连叠加层一起缓缓推近。')


def zoom(raw):
    try:
        z = float(raw)
    except ValueError:
        raise Bad(f'--push 写推到原来的几倍，比如 --push 1.08。你写的是 {raw!r}。') from None
    if not 1.01 <= z <= 1.5:
        raise Bad('--push 写 1.01 到 1.5 之间的数：推到原来的多少倍，常用 1.05 到 1.1。')
    return z


def check(a, plan):
    """放之前先核参数，别等全规格渲完才说写错了。"""
    if getattr(a, 'push', None) not in (None, ''):
        zoom(a.push)
        if not plan.get('overlay'):
            raise Bad(f'--push 是给叠在实拍上的叠加层用的（anim new 名字 --plate 素材 或 --overlay）。{a.name} 是整屏动画，要推近用 cut motion 集名 --from 秒 --to 秒。')
    if a.at and a.at != 'end':
        seconds(a.at, '--at')


def episode_doc(work, episode):
    try:
        return json.loads((Path(work) / W.EPISODES / f'{episode}.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None


def main_track(doc):
    videos = [t for t in (doc or {}).get('tracks') or [] if isinstance(t, dict) and t.get('kind') == 'video']
    return next((t for t in videos if t.get('main')), videos[0] if videos else None)


def main_end(work, episode):
    """这一集主轨最后一段在第几秒结束（集不在或读不出回 0，交给 cut 自己说）。"""
    ends = [float(c.get('start') or 0) + float(c.get('duration') or 0) for c in (main_track(episode_doc(work, episode)) or {}).get('clips') or [] if isinstance(c, dict)]
    return round(max(ends, default=0.0), 6)


def main_busy(work, episode, start, end):
    """主轨 start 到 end 秒有片段吗：回挡着的片段编号（没有回空）。"""
    for c in (main_track(episode_doc(work, episode)) or {}).get('clips') or []:
        if isinstance(c, dict) and float(c.get('start') or 0) < end - 1e-3 and start < float(c.get('start') or 0) + float(c.get('duration') or 0) - 1e-3:
            return str(c.get('id') or '一段')
    return ''


def num(v):
    return f'{round(float(v), 6):.6f}'.rstrip('0').rstrip('.')


def quoted(path):
    return f'"{path}"' if re.search(r'\s', path) else path


def rows(work, a, plan, done, sets, episode_arg):
    """叠到实拍上那张编辑清单和给成员抄的备用命令：(rows, command, 实际放在第几秒, 推几秒)。"""
    plate = plan.get('plate') if not getattr(a, 'no_plate', False) else None
    push = zoom(a.push) if getattr(a, 'push', None) not in (None, '') else None
    if a.at and a.at != 'end':
        at = seconds(a.at, '--at')
    elif plate:
        at = main_end(work, a.episode)   # 实拍那段接在主轨末尾
    elif isinstance(plan.get('at'), (int, float)) and plan['at'] >= 0:
        at = float(plan['at'])
    else:
        at = 0.0
    ep = episode_arg(a.episode)
    out, said, mine = [], [], []
    span = length(plate) if plate else W.total(plan)
    if plate:
        busy = main_busy(work, a.episode, at, at + span)
        if busy:
            raise Bad(f'{a.episode} 主轨 {num(at)} 到 {num(at + span)} 秒有 {busy}，实拍那段放不进去。不写 --at 就接在主轨末尾；'
                      f'实拍已经自己放好了就加 --no-plate 只放叠加层。')
        out.append(['add', plate['media'], '--at', num(at), '--in', num(plate['from']), '--dur', num(span), '--why', f'放 {a.name} 参照的实拍那段'])
        said.append(f'cut add {ep} {quoted(plate["media"])} --at {num(at)} --in {num(plate["from"])} --dur {num(span)}')
        mine.append(f'@{len(out)}')
    if a.track:
        out.append(['add', done, '--at', num(at), '--track', a.track, '--why', f'放叠加层 {a.name}'])
        me = f'@{len(out)}'
        said.append(f'cut add {ep} {done} --at {num(at)} --track {a.track}' + (' ' + ' '.join(sets) if sets else ''))
    else:   # 和普通叠加层同一个放法（main.overlay_lane）：那几秒有画面的轨和主轨上面第一条空着的画面轨，没有就同一次保存里新加一条
        from .main import overlay_lane
        lane, fresh = overlay_lane(work, a.episode, at, span)
        if fresh:
            out.append(['track', 'add', 'video', '--name', '叠加层', '--why', f'叠加层 {a.name} 放在实拍上面'])
            said.append(f'cut track {ep} add video --name 叠加层')
        out.append(['add', done, '--at', num(at)] + (['--track', lane] if lane else []) + ['--why', f'放叠加层 {a.name}'])
        me = f'@{len(out)}'
        said.append(f'cut add {ep} {done} --at {num(at)}' + (f' --track {lane}' if lane else '') + (' ' + ' '.join(sets) if sets else ''))
    mine.append(me)
    if sets:
        out.append(['set', me, *sets, '--why', f'叠加层 {a.name} 的位置和大小'])
    if push:
        only = ['--clips', ','.join(mine)] if plate else []   # 实拍是这张清单放的：只推这两段；--no-plate 时实拍是成员自己放的，推这几秒里所有画面轨
        out.append(['motion', '--from', num(at), '--to', num(at + span), '--zoom', f'{push:g}', *only, '--why', f'实拍和 {a.name} 一起推近'])
        said.append(f'cut motion {ep} --from {num(at)} --to {num(at + span)} --zoom {push:g}' + (' --clips 实拍和叠加层的编号' if plate else ''))
    return out, '；'.join(said), at, span


def look(a, episode_arg, at, span):
    """放好以后：怎么看合在一起的样子、带推近的怎么改位置（照这次实际放的秒数和倍数写）。"""
    ep = episode_arg(a.episode)
    mid = num(at + span / 2)
    text = f'看合在一起的样子：cut still {ep} --at {mid}。'
    if getattr(a, 'push', None) not in (None, ''):
        text += (f'位置大小不对不用重渲：推近以后叠加层的 x、y、scale 都成了关键帧，光 cut set 画面不动；'
                 f'先 cut set {ep} 叠加层编号 x=… y=… scale=…，再 cut motion {ep} --from {num(at)} --to {num(at + span)} --zoom {float(a.push):g} --clips 实拍编号,叠加层编号 --replace 照新位置重推。')
    else:
        text += f'位置大小不对不用重渲：cut set {ep} 叠加层编号 x=… y=… scale=…。'
    return text
