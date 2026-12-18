"""出片前只按时间线看结尾。素材里的黑帧和静音仍由出片测量。"""
import math

from .audible import OVERHANG, VOICE, bounds, gaps, number
from .ops import media_kind


def approved(work, boxes, rel, source, snapshot):
    """只复用本项目、本集、同一原版和同一出片快照的明确放行。两份摘要都包括时间线版本。"""
    from . import export_status as status
    for box in boxes:
        try:
            request = status.safe.obj(status.safe.read(box / 'request.json'))
            if (request.get('tailApproved') is not True or request.get('file') != rel
                    or request.get('sourceHash') != source or request.get('snapshotHash') != snapshot
                    or request.get('draft') or request.get('sound') or request.get('ranges')
                    or request.get('start') is not None or request.get('end') is not None):
                continue
            # 再核项目、记录路径、编号和实际写出的快照。损坏或带链接的记录不能放行。
            if status.record(work, box) == (request, snapshot):
                return True
        except status.ERRORS:
            continue
    return False


def enabled(clip, key):
    points = (clip.get('keys') or {}).get(key)
    if points:
        # 只把整条曲线都是零的算成关闭。不从一个端点推断整段。
        return any(number(point[1]) > 0 for point in points)
    return number(clip.get(key, 1)) > 0


def inspect(doc, start=None, end=None, *, audio=False):
    """返回提示和应在整片导出前确认的空档。时间用原时间线秒数。"""
    try:
        return _inspect(doc, start, end, audio)
    except (ValueError, TypeError, IndexError, KeyError, AttributeError, OverflowError):
        return '片尾未核。请用 cut show 核对轨道、片段起止、透明度和音量。', False


def _inspect(doc, start, end, audio):
    lo = number(start if start is not None else 0)
    limit = number(end) if end is not None else math.inf
    video, text, sound, voice, possible = [], [], [], [], []
    total = 0
    for track in doc['tracks']:
        kind = track['kind']
        if kind not in ('video', 'text', 'audio'):
            raise ValueError
        for clip in track['clips']:
            a, b = bounds(clip)
            if not math.isfinite(b):
                raise ValueError
            total = max(total, b)
            a, b = max(a, lo), min(b, limit)
            if clip.get('hidden') or b <= a:
                continue
            if kind != 'audio' and not track.get('hidden') and enabled(clip, 'opacity'):
                if kind == 'video' and (clip.get('media') or clip.get('solid')):
                    video.append((a, b))
                if kind == 'text' and str(clip.get('text') or '').strip():
                    text.append((a, b))
            # 隐藏画面轨不等于关闭原声。
            media = clip.get('media')
            if (kind == 'text' or track.get('muted') or not media or clip.get('solid')
                    or clip.get('freeze') or not enabled(clip, 'volume')):
                continue
            info = (doc.get('media') or {}).get(media) or {}
            source = info.get('kind') or media_kind(media)
            if source == 'image' or info.get('has_audio') is False:
                continue
            if source != 'audio' and info.get('has_audio') is not True:
                possible.append((a, b))
                continue
            sound.append((a, b))
            if kind == 'audio' and VOICE.search(str(track.get('name') or '')):
                voice.append((a, b))
    hi = min(total, limit)
    if hi <= lo:
        return '片尾未核。所选范围没有时间线内容，请用 cut show 核对起止秒数。', False

    def sec(n):
        return f'{n:.3f}'.rstrip('0').rstrip('.')

    def last(seq):
        return max((b for _, b in seq), default=lo)

    def holes(seq, minimum):
        # 把片尾附近两个镜头之间的空隙也算上，长空档保留实际起点。
        for a, b in gaps([(0, lo)] + seq, hi):
            if b > hi - 10 and b - a + 1e-6 >= minimum:
                yield f'{sec(a)} 到 {sec(b)} 秒（{sec(b - a)} 秒）'

    warnings = []
    confirm = False
    if not audio:
        background = str((doc.get('canvas') or {}).get('background') or '#000000').lower()
        blank = '可能黑屏' if background in ('#000000', '#000', 'black') else '只有背景色'
        for span in holes(video + text, .25):
            warnings.append(f'{span}没有可见画面或文字，{blank}。')
            confirm |= bool(video and voice)
        if voice and video:
            delta = last(video) - last(voice)
            if abs(delta) >= .5:
                side = '长' if delta > 0 else '短'
                warnings.append(f'画面到 {sec(last(video))} 秒，配音到 {sec(last(voice))} 秒，'
                                f'画面比配音{side} {sec(abs(delta))} 秒。')
    if not sound and not possible:
        warnings.append(f'{sec(lo)} 到 {sec(hi)} 秒（{sec(hi - lo)} 秒）没有出声的片段，预计无声。')
    else:
        # 只看最后一段声音结束后还剩多久。句间停顿不属于片尾。
        quiet_from = max(last(sound), last(possible))
        if hi - quiet_from + 1e-6 >= OVERHANG:
            warnings.append(f'{sec(quiet_from)} 到 {sec(hi)} 秒（{sec(hi - quiet_from)} 秒）没有出声的片段，预计无声。')
            confirm |= bool(voice and video)
        if last(possible) > last(sound):
            warnings.append('片尾视频有没有原声未核，缺少音轨信息。')
    return ''.join(warnings), confirm
