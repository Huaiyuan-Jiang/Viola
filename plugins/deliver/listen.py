"""试听小段：成片里请用户听一下的那几秒，前后各留几秒切成小的 .m4a，交付说明和回话里给链接，用户点开就是那一段。
交片自查：原来回话只说某一段大约在第几分几秒，让用户自己去听，用户要自己拖进度条找。
只切声音（处理器编码 AAC），不出画面，不用显卡。"""
import json
import math
import re
from pathlib import Path

from .common import Bad, _is_link, call, hear_from, inside, out_path, tail

AROUND = 3.0            # 前后各留几秒
MOST = 20               # 一次最多切几段
NOT_IN_NAME = re.compile(r'[\\/:*?"<>|()（）\[\]【】\s#%&{}$!\'@+`=\x00-\x1f\x7f]+')   # 控制字符（含 \x00）也不进文件名


def seconds(text):
    """68、68.5、1:08、1:08.5、0:01:08、1分08秒、68秒 -> 秒数；认不出回 None。"""
    t = str(text).strip()
    try:   # 几百位的数字算出来是无穷大或者超出浮点数范围，也当认不出
        m = re.fullmatch(r'(?:(\d+)\s*分)?\s*(\d+(?:\.\d+)?)\s*秒?', t)
        if m:
            sec = int(m[1] or 0) * 60 + float(m[2])
        else:
            m = re.fullmatch(r'(?:(\d+):)?(\d+):(\d{1,2}(?:\.\d+)?)', t)
            sec = int(m[1] or 0) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None
    except (ValueError, OverflowError):
        return None
    return sec if sec is not None and math.isfinite(sec) else None


def said(sec):
    """秒 -> 第1分08秒 / 第45秒 这种文件名里用的说法。"""
    whole = int(round(sec))
    m, s = divmod(whole, 60)
    return f'第{m}分{s:02d}秒' if m else f'第{s}秒'


def clock(sec):
    m, s = divmod(max(0.0, sec), 60)
    return f'{int(m)}:{s:04.1f}'


def spots_of(items):
    """命令行上的 时间[=说明]，可以用逗号连着写好几个。回 [(秒, 说明)]。"""
    out = []
    for item in items:
        for part in (p for p in re.split(r'[,，、]', str(item)) if p.strip()):
            when, _, what = part.partition('=')
            sec = seconds(when)
            if sec is None:
                raise Bad(f'「{when.strip()}」不是时间。写成 68、1:08 或 1分08秒，要带说明写 1:08=开场标题。')
            out.append((sec, NOT_IN_NAME.sub('', what.strip())[:24]))
    if not out:
        raise Bad('要写切哪几秒，比如 deliver clips 导出/成片.mp4 1:08=开场标题 86=片尾。')
    if len(out) > MOST:
        raise Bad(f'一次切了 {len(out)} 段，最多 {MOST} 段。挑最要紧的几处让用户听，别的分开再切。')
    return out


def probe(path):
    """回 (时长秒, 有没有声音)。"""
    done = call(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type', '-of', 'json', str(path)], timeout=30)
    if done.returncode:
        raise Bad(f'ffprobe 读不出「{Path(path).name}」：{tail(done.stderr)}')
    try:
        info = json.loads(done.stdout.decode('utf-8', 'replace'))
    except ValueError:
        info = {}
    try:
        length = float((info.get('format') or {}).get('duration') or 0)
    except (TypeError, ValueError):
        length = 0.0
    return length, any(s.get('codec_type') == 'audio' for s in info.get('streams') or [])


def confirmed(work, rel, scratch):
    """审片员用 cut review --confirm 记下的「要本人确认的位置」：这条成片最近一次出片的 proof.json 里 review.confirm 带秒数的几条。
    回 [(起, 说明, 止)]、没带秒数的条数。找不到这条成片的记录就照实说。"""
    root = Path(work).resolve()
    folder = root / scratch / 'cut'
    found = []
    for p in (folder.glob('*/proof.json') if folder.is_dir() and not _is_link(folder) else []):
        if _is_link(p) or _is_link(p.parent) or root not in p.resolve().parents:   # 链接、联接、指到项目外面的不读
            continue
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError, RecursionError):
            continue
        if isinstance(data, dict) and str(data.get('film') or '').replace('\\', '/') == rel:
            found.append((p.stat().st_mtime, data))
    if not found:
        raise Bad(f'没找到 {rel} 的交片自查记录（它跟着整片导出做），--confirm 没有可照的。照审片员的话自己写秒数：deliver clips {rel} 1:08=说明。')
    review = max(found, key=lambda f: f[0])[1].get('review')
    items = [x for x in (review.get('confirm') or [] if isinstance(review, dict) else []) if isinstance(x, dict)]
    def secs(v):   # 只认有限的非负数（nan、inf、负数、不是数的都不算）
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= float(v) < float('inf') else None
    timed = [(secs(x.get('at')), NOT_IN_NAME.sub('', str(x.get('say') or ''))[:24], max(secs(x.get('at')), secs(x.get('to')) or 0)) for x in items if secs(x.get('at')) is not None]
    if not timed:
        raise Bad(f'{rel} 的审片结论里没有带秒数的「要本人确认」的位置（cut review --confirm "1:08 为什么拿不准"），没有可切的。')
    return timed, len(items) - len(timed)


def build(work, source, items, around=AROUND, out='', confirm=False, scratch='.creator/scratch'):
    rel, src = inside(work, source, what='要切的成片', example='导出/成片.mp4')
    if not 0 < around <= 30:
        raise Bad(f'--around 写的是前后各留几秒，要在 0 到 30 之间，你写的是 {around:g}。')
    untimed = 0
    if confirm:   # 照审片员记的「要本人确认的位置」切，和窗口里成片卡片旁边那几处是同一份
        spots, untimed = confirmed(work, rel, scratch)
        spots += [(s, w, s) for s, w in spots_of(items)] if items else []
        if len(spots) > MOST:
            raise Bad(f'审片员记的和你写的一共 {len(spots)} 处，一次最多切 {MOST} 处。挑最要紧的几处让用户听，别的分开再切。')
    else:
        spots = [(s, w, s) for s, w in spots_of(items)]
    length, sound = probe(src)
    if not sound:
        raise Bad(f'{rel} 里没有声音，切不出试听小段。')
    late = [clock(s) for s, _, _ in spots if length and s > length]
    if late:
        raise Bad(f'{rel} 只有 {clock(length)} 长，{"、".join(late)} 超出了。')
    folder_rel, folder = out_path(work, out, '导出/请听一下')
    folder.mkdir(parents=True, exist_ok=True)
    made, used = [], set()
    for sec, what, until in spots:
        start = max(0.0, sec - around)
        end = min(length, max(sec, until) + around) if length else max(sec, until) + around
        name = f'{said(sec)}_{what}' if what else said(sec)
        n = 2
        while name in used:
            name, n = f'{said(sec)}_{what}_{n}' if what else f'{said(sec)}_{n}', n + 1
        used.add(name)
        dest = folder / f'{name}.m4a'
        seek, cut = hear_from(src, round(start, 3), round(end - start, 3))
        done = call(['ffmpeg', '-v', 'error', '-y', '-dts_delta_threshold', '1000000', *seek, '-i', str(src), '-map', '0:a:0', '-vn',
                     '-af', cut, '-c:a', 'aac', '-b:a', '160k', '-movflags', '+faststart', str(dest)], timeout=120)
        if done.returncode or not dest.is_file() or dest.stat().st_size == 0:
            raise Bad(f'{clock(sec)} 那一段没切出来：{tail(done.stderr)}')
        made.append((sec, what, start, end, f'{folder_rel}/{name}.m4a'))
    lines = [f'- [{clock(sec)} {what}（{clock(start)} 到 {clock(end)}）](<{path}>)' if what else f'- [{clock(sec)}（{clock(start)} 到 {clock(end)}）](<{path}>)'
             for sec, what, start, end, path in made]
    return (f'切好 {len(made)} 段试听，每段前后各留 {around:g} 秒，放在 {folder_rel}/。交付说明和回话里请用户听哪几秒，就贴下面这几行，'
            '用户点开就是那一小段，不用自己拖进度条找：\n' + '\n'.join(lines)
            + (f'\n审片结论里另有 {untimed} 处没写秒数，没切，交付说明里照原话列出来。' if untimed else ''))
