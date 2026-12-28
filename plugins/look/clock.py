"""时刻中途往回跳过的 ts、mpg：直播断线重连、几段录像直接接在一起，放到第 20 秒，后面的又从第 15 秒记起。

预览从头转，把后面的一直往后接；打码、单取一段照文件里写的时刻取。跳回去的那个时刻以后，两边放的不是同一处，码会盖错地方。
和 shell/cut/clock.cjs 同一个查法。几个插件里各有一份一样的，一起改。"""
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

HOW = '二'      # 第几版查法，写在记下的名字里：换了查法，以前查的就不认
BACK = .1       # 往回多少秒算跳，和 ffmpeg 自己往后接的门槛一样
FAR = 2 ** 33 / 90000 / 2   # 一下往后跳这么多秒（十三个多小时）的，其实也是往回跳：退到比开头还早的地方，ffmpeg 当成录满二十六个半小时绕回 0，读出来就成了隔着一天多
SLOW = 80       # 最多查多少秒：插件一次调用要在两分钟里回话
BOOK = '.creator/scratch/时刻查过'
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
MASK = '没有打码或去水印：「{名字}」能正常看，只是文件里记的时间中途往回跳过。预览和导出的画面不是同一处，会盖错地方。请先跟小薇说「把 {名字} 转成 mp4，换掉时间线上原来的」，再继续。'
EXPORT = '没有导出：「{名字}」能正常看，只是文件里记的时间中途往回跳过。导出的画面会和预览对不上，打过的码也可能遮不住。请先跟小薇说「把 {名字} 转成 mp4，换掉时间线上原来的」，打过码的要重新打，再导出。'
LATE = '没有打码或去水印：「{名字}」能正常看，只是文件太大，一时没查完里面记的时间，怕盖错地方。请先跟小薇说「把 {名字} 转成 mp4，换掉时间线上原来的」，再继续。'
LOOK = '这份时刻往回跳过，看到的可能不是预览里的那一处。'


class Unread(Exception):
    """查不成：文件读不动，或者太久没查完。"""


class Slow(Unread):
    """太久没查完，不是读不动：很大的一份，放在慢的硬盘上。"""


def loose(path):
    """是不是 ts、mpg 这一类。看内容认，不看名字，下载来的常有内容是 ts、名字叫 .mp4 的；读不到内容才看名字。"""
    try:
        with open(path, 'rb') as f:
            head = f.read(2048)
    except OSError:
        head = b''
    if len(head) < 1024:
        return str(path).lower().endswith(('.ts', '.mts', '.m2ts', '.m2t', '.mpg', '.mpeg', '.vob'))
    return head[:3] == b'\0\0\1' or any(all(head[k + n * i] == 0x47 for i in range(5)) for n in (188, 192, 204) for k in range(n))


def other(path):
    """开头明明白白是别的格式：mp4、mkv、flv、avi 这些，不用查。认不出来的不算：监控导出的 mpg 前面多一截自己的头，下载断过的 ts 开头空着几千字节，截掉过开头的 mpg，软件都照样能放。"""
    try:
        with open(path, 'rb') as f:
            head = f.read(2048)
    except OSError:
        return False
    return (len(head) < 1024 or head[4:8] in (b'ftyp', b'moov', b'mdat', b'free', b'skip', b'wide', b'pnot')
            or head[:4] in (b'RIFF', b'RF64') and head[8:12] in (b'AVI ', b'AVIX', b'WAVE', b'WEBP')
            or head.startswith((b'\x1a\x45\xdf\xa3', b'FLV', b'\x30\x26\xb2\x75', b'OggS', b'fLaC', b'ID3', b'\x89PNG', b'\xff\xd8\xff', b'GIF8')))


def back(rows, mine):
    """rows 是每个包的 (哪条轨, 解码时刻)：跳回去的那个时刻，没跳过回 None。要看解码时刻，带 B 帧的显示时刻本来就前后跳。"""
    top, low, gap, far = {}, None, None, False
    for i, t in rows:
        if i not in mine:
            continue
        was = top.get(i)
        if was is not None and t > was + 10 and (gap is None or was < gap):
            gap = was
        if was is not None and (t < was - BACK or t > was + FAR):
            at, far = min(t, was), far or t > was
            low = at if low is None else min(low, at)
            top[i] = t
        else:
            if low is not None and t < low:
                low = t
            top[i] = t if was is None else max(was, t)
    return min(low, gap) if far else low   # 隔着一天多的那一种，预览让 ffmpeg 自己接（shell/cut/media.cjs 的 makeProxy），前面断过 10 秒以上的也接上了：从那里起就对不上


def listed(text):
    """ffprobe 列出来的字：({画面、声音各是哪条轨}, [(哪条轨, 解码时刻)])。只要第一条画面和第一条声音，预览和出片用的是这两条。"""
    mine, rows = {}, []
    for line in text.splitlines():
        parts = line.strip().split(',')
        kind = next((k for k in ('packet', 'stream') if k in parts), None)
        if not kind:
            continue
        a, b = (*parts[parts.index(kind) + 1:], '', '')[:2]
        if kind == 'stream':
            if b in ('video', 'audio'):
                mine.setdefault(b, a)
            continue
        try:
            rows.append((a, float(b)))
        except ValueError:
            continue
    return mine, rows


def read(text):
    """跳回去的那个时刻（文件里写的数），没跳过回 None；一个包都没有的算查不成。"""
    mine, rows = listed(text)
    if not rows:
        raise Unread
    return back(rows, set(mine.values()))


def doubtful(text):
    """说跳过的，要不要换平常的读法再问一遍。有的编码器每帧只写显示时刻，快的读法拿它当解码时刻，连着三四个 B 帧的看着就像一直在往回跳。
    那种只有画面在退，每一下不到两秒。声音也退了的、一下退得多的是真跳过，不再问。"""
    mine, rows = listed(text)
    if back(rows, {mine.get('audio')}) is not None:
        return False
    was = None
    for i, t in rows:
        if i == mine.get('video'):
            if was is not None and not was - 2 < t < was + FAR:
                return False
            was = t
    return True


def ask(path, slow, *more):
    """问一遍 ffprobe，回它列出来的字。没起来、没读成、太久没答完抛 Unread。"""
    try:
        done = subprocess.run([os.environ.get('LOOK_FFPROBE') or 'ffprobe', '-v', 'error', *more, '-of', 'csv', str(path)],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=HIDE, timeout=slow)
    except subprocess.TimeoutExpired as error:
        raise Slow from error
    except (OSError, subprocess.SubprocessError) as error:
        raise Unread from error
    if done.returncode:
        raise Unread
    return done.stdout.decode('ascii', 'replace')


def opening(text):
    """文件从哪一刻开始。没写的回 None。"""
    try:
        return float(text.strip().split(',')[-1])
    except ValueError:
        return None


def theirs(path, st):
    """剪辑页、后台出片查过的记在用户文件夹里（shell/cut/clock.cjs 的 jump），名字照它的算法算出来。没设用户文件夹的回 None。"""
    top = os.environ.get('CREATOR_USER_DIR')
    if not top:
        return None
    at = repr(st.st_mtime_ns // 10 ** 9 * 1000 + st.st_mtime_ns % 10 ** 9 / 1e6).removesuffix('.0')   # 那边写的是毫秒数，整数不带小数点
    return Path(top) / '时刻查过' / ('k' + hashlib.sha1(f'时刻{HOW}|{path.resolve()}|{st.st_size}|{at}'.encode()).hexdigest()[:20] + '.json')


def jump(path, work=None, slow=SLOW):
    """从文件开头数第几秒起说不准，没跳过的（和别的格式）回 None。查不成抛 Unread，没查完抛 Slow。给了 work，查过的记在项目的草稿区，同一份不再查；剪辑页查过的也认。"""
    path = Path(path)
    sure = loose(path)
    if not sure and other(path):
        return None
    try:
        st = path.stat()
    except OSError as error:
        raise Unread from error
    note = Path(work) / BOOK / (hashlib.sha1(f'时刻{HOW}|{path.resolve()}|{st.st_size}|{st.st_mtime_ns}'.encode()).hexdigest()[:20] + '.json') if work else None
    for told in filter(None, (note, theirs(path, st))):
        try:
            got = json.loads(told.read_text(encoding='utf-8'))['from']
            if got is None or isinstance(got, (int, float)) and got >= 0:
                return got
        except (OSError, ValueError, KeyError, TypeError):
            pass
    got = None
    if sure or ask(path, slow, '-show_entries', 'format=format_name').strip().split(',')[-1] in ('mpeg', 'mpegts'):
        # 只要每个包自己写着的时刻：不拆包、不补没写的，快好几倍，也不会被补出来的数骗过去
        began, want = time.monotonic(), ('-show_entries', 'packet=stream_index,dts_time:stream=index,codec_type')
        text = ask(path, slow, '-fflags', 'noparse+nofillin', *want)
        got = read(text)
        if got is not None and doubtful(text) and read(ask(path, max(.01, slow - (time.monotonic() - began)), *want)) is None:   # 两遍都说跳过才算
            got = None
    if got is not None:   # 换成从文件开头数的秒数。开头那一刻要另问一次：上面那种读法不算它。问不出来的，从头起就当说不准
        start = opening(ask(path, slow, '-show_entries', 'format=start_time'))
        got = 0.0 if start is None else max(0.0, got - start)
    if note:
        try:
            note.parent.mkdir(parents=True, exist_ok=True)
            note.write_text(json.dumps({'from': got}), encoding='utf-8')
        except OSError:
            pass
    return got


def said(text, *paths):
    return text.replace('{名字}', '、'.join(Path(p).name for p in paths))
