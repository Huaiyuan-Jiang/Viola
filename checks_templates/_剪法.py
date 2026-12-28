"""剪法检查：对着导出成片用的那一版时间线和素材查，不只看成片。三条检查共用这一个脚本，第一个参数说查哪一样：

    python _剪法.py 闪帧 [--edge 0.5] [--scene 0.2]   剪开的地方闪进别的镜头：画面片段头尾 edge 秒以内压着素材里的换镜头处
    python _剪法.py 重复 [--overlap 0.2]               同一段画面用了两次：两个画面片段用到素材的同一段，重了超过 overlap 秒
    python _剪法.py 过短 [--min 0.5]                   太短的镜头：短于 min 秒的画面片段（同一素材连着切开的几段合起来算）

    python _剪法.py 空档 [--gap 0.04]                  画面轨中间空着超过 gap 秒、没有别的画面盖着（成片会黑一下）
    python _剪法.py 咔哒 [--fade 0.005 --level 0.02]   声音片段头尾没有淡入淡出、又切在有声处（量素材头尾 2 毫秒里最大的声音）
    python _剪法.py 字幕位置 [--overlap 0.1 --lines 2 --safe 0.01]  字幕出了画面（时间或位置），两条字幕在同一处叠了超过 overlap 秒，折行后超过 lines 行或上下边进了安全区
    python _剪法.py 字幕时长 [--min 0.7 --cps 10]      字幕停留不够读完（中文每字 1、字母数字 0.5，每秒读 cps 字，最短 min 秒）
    python _剪法.py 素材                               片段用到的素材文件不在或是空文件
    python _剪法.py 出片后 [--black 0.25 --silence 1.5] 读 cut export 出片后量到的黑屏、静音：时间线上是空的就不过；有画面但画面是黑的（素材本来就黑）也不过，
                                                      除非压着字卡或纯色块、贴着开头结尾 1 秒内、在闪黑转场上；口播停顿（有声音片段只是静）不报

数值写在说明文件的 run 里，用户把模板拷进项目以后改那里就行。

成片是哪一版时间线导出来的：先找这件活的出片草稿区（.creator/scratch/cut/<编号>/ 里 result.json 的 file 指着这份成片，旁边的
timeline.json 就是出片用的那一版），再找 时间线/备份/ 里「<集名>_成片_<成片名>.json」，都没有就在 时间线/ 和 时间线/备份/ 里找长度和成片
一样的那一份（只认唯一的一份）。同一集这次交了几版时只查最新的一版（旧版已经被新版替换）。
"""
import glob
import json
import math
import os
import re
import struct
import subprocess
import sys

import _ff as ff

VIDEO_EXT = ('.mp4', '.mov', '.m4v', '.mkv', '.webm', '.avi', '.mts', '.m2ts', '.ts', '.flv', '.wmv', '.3gp')
IMAGE_EXT = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff', '.heic')
FILM_EXT = ('.mp4', '.mov', '.m4v')
SPIKE = 2.5        # 换镜头那一帧的分数要比前后三帧里最大的高出这么多倍，才算换镜头（快速运动、闪光是一片高，不是孤零零一根）
MAX_ITEMS = 10
SPAN = 180       # 一个素材里要量的几段前后不超过这么多秒，就一次从头量到尾（少起几次程序，机器忙时每起一次都要排队）

# 用户读的字（检查页、对话、干活经过）。原样给用户看，改字只改这张表。变量用【】，fill() 填。
TEXT = {
    'A3': '【成片】第 【秒】 秒，片段开头带进了上一个镜头的 【帧】 帧（约 【长度】 秒）',
    'A4': '【成片】第 【秒】 秒，片段结尾带进了下一个镜头的 【帧】 帧（约 【长度】 秒）',
    'A5': '【成片】第 【秒】 秒',
    'A6': '这里会闪一下别的镜头。把这一段【方向】至少 【帧】 帧，让它停在同一个镜头里。',
    'A6b_head': '开头往后挪',
    'A6b_tail': '结尾往前收',
    'A7': '第 【秒】 秒前后的画面',
    'A8_label': '【成片】',
    'A8': '查了 【个数】 处剪开的地方，都没有闪进别的镜头。',
    'A9': '【素材】不在项目里了，用到它的片段没法查。',
    'B3': '【成片】第 【秒1】 秒和第 【秒2】 秒用了【素材】同一段（第 【素材起】 到 【素材止】 秒），重了约 【长度】 秒',
    'B4': '【素材】第 【素材起】 到 【素材止】 秒',
    'B5': '观众会在第 【秒1】 秒和第 【秒2】 秒看到一模一样的画面。换另一段画面；确实要重播就在交付检查页放行。',
    'B6_label': '【成片】',
    'B6': '比对了 【个数】 个画面片段，没有重复用同一段画面。',
    'C3': '【成片】第 【秒】 秒的镜头只有 【长度】 秒（【素材】），短于 【下限】 秒',
    'C4': '第 【秒】 秒，【素材】',
    'C5': '只有 【长度】 秒，还没看清就过去了。拉长到至少 【下限】 秒，或者删掉、和前后合并。',
    'C6_label': '【成片】',
    'C6': '查了 【个数】 个画面片段，都不短于 【下限】 秒。',
    'D1': '这次没有交新的、从时间线导出来的成片。',
    'D2': '这次交的成片不是从剪辑页的时间线导出来的，没法对着剪法查。',
    'D3': '这一集这次交了 【个数】 版，只查了最新的【成片】。',
    'E3': '【成片】第 【秒起】 到 【秒止】 秒（约 【长度】 秒）画面轨上是空的，成片这里会黑一下',
    'E4': '第 【秒起】 到 【秒止】 秒',
    'E5': '这一段没有任何画面，约 【长度】 秒，观众会看到黑屏。补一段画面，或者把后面的片段往前挪接上。',
    'E6': '查了 【个数】 个画面片段，中间没有空着的地方。',
    'F3': '【成片】第 【秒】 秒（【轨】）声音片段的 【边】 是硬切的，容易有咔哒声',
    'F4': '第 【秒】 秒，【轨】',
    'F5': '这里的声音是突然开始或突然断掉的，会咔哒一声。给这个 【边】 加一点淡入或淡出（0.02 秒就够）。',
    'F6_head': '开头',
    'F6_tail': '结尾',
    'F7_label': '没量的',
    'F7': '有 【个数】 处声音边缘没法量（素材不在或读不出来），没有判断。',
    'F8': '查了 【个数】 处声音接缝，没发现咔哒声。',
    'G3': '【成片】第 【秒】 秒的字幕「【字】」【原因】',
    'G4': '第 【秒】 秒，「【字】」',
    'G5': '【原因】。改一下它的时间或位置，让它整条都在画面里。',
    'G5b': '【原因】。把字拆成两条，或者缩小字号、放宽一行的宽度，让它整条都看得见。',
    'G6_late': '在画面结束（第 【秒】 秒）以后还留着',
    'G6_off': '的位置在画面外面，看不到',
    'G7': '【成片】第 【秒】 秒有两条字幕同时出现在同一个位置，叠了约 【长度】 秒',
    'G8': '第 【秒】 秒',
    'G9': '两条字幕叠在一起约 【长度】 秒，会糊成一团。把前一条收短，让它在后一条出现前消失。',
    'G11': '折成了 【行数】 行，超过 【最多】 行',
    'G12': '折行以后上下边贴着画面边缘，容易被切掉',
    'G10': '查了 【个数】 条文字，都在画面里，字幕也没有叠在一起。',
    'H3': '【成片】第 【秒】 秒的字幕「【字】」只停 【长度】 秒，读完至少要 【需要】 秒',
    'H4': '第 【秒】 秒，「【字】」',
    'H5': '只停 【长度】 秒，读不完。拉长到至少 【需要】 秒，或者把字拆成两条。',
    'H6': '查了 【个数】 条字幕，停的时间都够读完。',
    'I3': '【成片】用到的素材「【素材】」【原因】（第 【秒】 秒起有 【个数】 个片段用它）',
    'I4': '【素材】',
    'I5': '【原因】，第 【秒】 秒起的画面或声音出不来。把它放回项目里，或者换成别的素材。',
    'I6_gone': '已经不在项目里了',
    'I6_empty': '是个空文件',
    'I7': '查了 【个数】 份素材，文件都在。',
    'J1': '这次的成片不是用软件的剪辑出片命令出的，没有出片后量的黑屏和静音可看。',
    'J3': '【成片】第 【秒起】 到 【秒止】 秒（约 【长度】 秒）是黑屏，时间线上这一段没有画面',
    'J3b': '【成片】第 【秒起】 到 【秒止】 秒（约 【长度】 秒）画面是黑的，用的素材这里本来就是黑的，或者画面被调到看不见了',
    'J7b': '约 【长度】 秒是黑的，这里没有字卡，也不是开头结尾的淡入淡出。换一段画面，或者看看这段素材的入点对不对；故意的在交付检查页放行。',
    'J4': '【成片】第 【秒起】 到 【秒止】 秒（约 【长度】 秒）没有声音，时间线上这一段没有出声的片段',
    'J5': '黑屏，第 【秒起】 到 【秒止】 秒',
    'J6': '没有声音，第 【秒起】 到 【秒止】 秒',
    'J7': '约 【长度】 秒是黑的，不是故意留的。补一段画面，或者把后面的片段往前挪。',
    'J8': '约 【长度】 秒什么声音都没有。该有口播、原声或配乐的补上；本来就要停这么久，在交付检查页放行。',
    'J9': '出片后量过，没有时间线上空着的黑屏，也没有没留意的长静音（共量到 【个数】 段，都是有内容的黑场或安静处）。',
    'J1_0': '【成片】的【哪样】没量成，请看一遍、听一遍成片。',
    'J1_1': '出片后量过，整幅黑的和长静音共 【个数】 段，都是有内容的黑场或安静处。',
    'J1_2': '大部分是黑的画面没量成，请看一眼成片。',
    'J1_3': '第 【秒起】 到 【秒止】 秒',
    'J1_4': '这几秒大部分是黑的，请看一眼。',
    'J1_5': '这几秒整幅画面是一个颜色，请看一眼是不是你要的。',
    'J1_6': '整幅纯色画面没量成，请看一眼成片。',
    'OK_label': '【成片】',
}


def fill(key, **values):
    text = TEXT[key]
    for name, value in values.items():
        text = text.replace(f'【{name}】', str(value))
    return text


def sec(x):
    """给用户看的秒数：最多一位小数（0.25 这种短的留两位）。"""
    if abs(x) < 1:
        return f'{x:.2f}'.rstrip('0').rstrip('.') or '0'
    return f'{x:.1f}'.rstrip('0').rstrip('.')


# ---------------------------------------------------------------- 找成片对应的那一版时间线

def read_json(path):
    try:
        with open(path, encoding='utf-8-sig') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def timeline_ok(doc):
    return isinstance(doc, dict) and doc.get('format') == 'creator-timeline' and isinstance(doc.get('tracks'), list)


def episode_name(doc, fallback):
    name = doc.get('name') if isinstance(doc, dict) else None
    return name if isinstance(name, str) and name.strip() else fallback


def timeline_length(doc):
    end = 0.0
    for track in listed(doc.get('tracks')):
        for clip in listed(track.get('clips')) if isinstance(track, dict) else []:
            try:
                end = max(end, float(clip.get('start', 0)) + float(clip.get('duration', 0)))
            except (TypeError, ValueError, AttributeError):
                continue
    return end


def excerpt(doc, part):
    """检查用成片秒数，保留原片段编号。倒放从尾部扣掉片外区间。"""
    if not isinstance(part, dict):
        return doc
    lo, hi = num(part.get('from')), num(part.get('to'))
    if lo < 0 or hi <= lo:
        return None
    tracks = []
    for track in listed(doc.get('tracks')):
        if not isinstance(track, dict):
            continue
        clips = []
        for c in listed(track.get('clips')):
            if not isinstance(c, dict):
                continue
            start = num(c.get('start'))
            end = start + num(c.get('duration'))
            a, b = max(start, lo), min(end, hi)
            if b <= a:
                continue
            cut = dict(c, start=a - lo, duration=b - a)
            if not c.get('freeze'):
                trim = end - b if c.get('reverse') else a - start
                cut['in'] = num(c.get('in')) + trim * (num(c.get('speed'), 1) or 1)
            clips.append(cut)
        tracks.append(dict(track, clips=clips))
    return dict(doc, tracks=tracks, excerpt_start=lo, excerpt_length=hi - lo)


def timeline_for(film, work):
    """(时间线, 集名) 或 None。"""
    work = os.path.abspath(work)
    stem = os.path.splitext(os.path.basename(film))[0]
    hit = record_for(film, work, timeline=True)
    if hit:
        same, _, result, item, _ = hit
        doc = read_json(os.path.join(os.path.dirname(result), 'timeline.json'))
        if not same or not timeline_ok(doc):
            return None
        if item.get('variant'):
            doc = dict(doc, export_variant=str(item['variant']))
            if item['variant'] == '无字幕':
                doc['tracks'] = [t for t in doc.get('tracks', []) if not (
                    isinstance(t, dict) and t.get('kind') == 'text' and '字幕' in str(t.get('name') or ''))]
        req = read_json(os.path.join(os.path.dirname(result), 'request.json')) or {}
        fallback = os.path.splitext(os.path.basename(str(req.get('file') or '')))[0] or stem
        view = excerpt(doc, item.get('range'))
        return (view, episode_name(doc, fallback)) if view else None
    box = os.path.join(work, '时间线', '备份')
    for path in sorted(glob.glob(os.path.join(box, '*.json'))):
        base = os.path.basename(path)
        if base.endswith(f'_成片_{stem}.json'):
            doc = read_json(path)
            if timeline_ok(doc):
                if os.path.getmtime(film) > os.path.getmtime(path) + 1:
                    return None
                return doc, episode_name(doc, base[:-len(f'_成片_{stem}.json')])
    length = ff.duration(film)
    if length is None:
        return None
    same = []
    for path in glob.glob(os.path.join(work, '时间线', '*.json')) + glob.glob(os.path.join(box, '*.json')):
        doc = read_json(path)
        if timeline_ok(doc) and abs(timeline_length(doc) - length) <= 1.5 / fps_of(doc):
            same.append((json.dumps(doc.get('tracks'), sort_keys=True), doc, episode_name(doc, os.path.splitext(os.path.basename(path))[0])))
    kinds = {s[0] for s in same}
    if len(kinds) == 1:
        return same[0][1], same[0][2]
    return None


def fps_of(doc):
    try:
        fps = float((doc.get('canvas') or {}).get('fps') or 30)
        return fps if 1 <= fps <= 240 else 30.0
    except (TypeError, ValueError, AttributeError):
        return 30.0


def pick_films(given):
    """[(成片, 时间线, 集名)]：每一集只留这次交的最新一版。另外回 (这次交的成片个数, 检查计数, 说明)。"""
    work = given['work']
    films = [f for f in given.get('files') or [] if f.lower().endswith(FILM_EXT) and not ff.in_draft(f, work)]
    found, readings = {}, ff.Readings()
    for film in films:
        try:
            hit = timeline_for(film, work) if os.path.isfile(film) else None
        except (OSError, SystemExit, ValueError, subprocess.SubprocessError):
            hit = None
        if hit is None:
            readings.miss(f'{os.path.basename(film)} 找不到对应的时间线')
            continue
        doc, name = hit
        found.setdefault((name, doc.get('export_variant')), []).append((os.path.getmtime(film), film, doc))
    picked, notes = [], []
    for (name, _variant), versions in found.items():
        versions.sort(key=lambda v: v[0])
        _, film, doc = versions[-1]
        picked.append((film, doc, name))
        if 'excerpt_start' in doc:
            notes.append(dict(label=os.path.basename(film), text=f"按成片秒数定位，成片开头是时间线第 {sec(doc['excerpt_start'])} 秒。"))
        if len(versions) > 1:
            notes.append(dict(label=os.path.basename(film), text=fill('D3', 个数=len(versions), 成片=os.path.basename(film))))
    return picked, len(films), readings, notes


# ---------------------------------------------------------------- 时间线里的画面片段

def listed(value):
    """时间线里该是列表的地方（轨、片段）被手改成数或文字时当没有，不让整条检查崩。"""
    return value if isinstance(value, list) else []


def num(value, default=0.0):
    try:
        value = float(value)
        return value if math.isfinite(value) else default
    except (TypeError, ValueError):
        return default


def picture_clips(doc, work):
    """可见画面轨上带素材的片段：dict(id, media, path, start, dur, a, b, speed, reverse, still, track)。a、b 是素材里用到的那一段。"""
    out = []
    for t_index, track in enumerate(listed(doc.get('tracks'))):
        if not isinstance(track, dict) or track.get('kind') != 'video' or track.get('hidden'):
            continue
        for clip in listed(track.get('clips')):
            if not isinstance(clip, dict) or clip.get('hidden') or not isinstance(clip.get('media'), str) or not clip['media']:
                continue
            media = clip['media'].replace('\\', '/')
            start, dur = num(clip.get('start')), num(clip.get('duration'))
            speed = num(clip.get('speed'), 1.0) or 1.0
            if dur <= 0:
                continue
            a = num(clip.get('in'))
            ext = os.path.splitext(media)[1].lower()
            still = bool(clip.get('freeze')) or ext in IMAGE_EXT or (doc.get('media') or {}).get(media, {}).get('kind') == 'image'
            out.append(dict(id=str(clip.get('id', '')), media=media, path=os.path.join(work, *media.split('/')), start=start, dur=dur,
                            a=a, b=a + dur * speed, speed=speed, reverse=bool(clip.get('reverse')), still=still, track=t_index,
                            main=bool(track.get('main'))))
    return out


def merged_shots(clips, frame):
    """同一条轨上、同一素材连着切开（时间线上挨着、素材里也接着）的几段合成一个镜头。"""
    shots = []
    for clip in sorted(clips, key=lambda c: (c['track'], c['start'])):
        last = shots[-1] if shots else None
        if (last and last['track'] == clip['track'] and last['media'] == clip['media'] and not last['still'] and not clip['still']
                and last['reverse'] == clip['reverse'] and abs(last['speed'] - clip['speed']) < 1e-6
                and abs(last['start'] + last['dur'] - clip['start']) <= frame
                and abs((last['b'] if not clip['reverse'] else last['a']) - (clip['a'] if not clip['reverse'] else clip['b'])) <= frame * clip['speed']):
            last['dur'] = clip['start'] + clip['dur'] - last['start']
            last['a'], last['b'] = min(last['a'], clip['a']), max(last['b'], clip['b'])
            last['ids'].append(clip['id'])
            continue
        shots.append(dict(clip, ids=[clip['id']]))
    return shots


def to_timeline(clip, src_t):
    """素材里的 src_t 秒在时间线上是第几秒（倒放的从尾往头走）。"""
    offset = (clip['b'] - src_t) if clip['reverse'] else (src_t - clip['a'])
    return clip['start'] + offset / clip['speed']


# ---------------------------------------------------------------- 闪帧：素材里的换镜头处

def source_info(path):
    """(帧率, 起点秒)，读不出来回 None。"""
    done = ff.tool(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=avg_frame_rate,r_frame_rate,start_time',
                    '-of', 'json', path], 120)
    try:
        if done.returncode:
            return None
        stream = json.loads(ff.words(done.stdout))['streams'][0]
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    rate = 0.0
    for key in ('avg_frame_rate', 'r_frame_rate'):
        top, _, bottom = str(stream.get(key) or '0/0').partition('/')
        try:
            rate = float(top) / float(bottom or 1)
        except (ValueError, ZeroDivisionError):
            rate = 0.0
        if 1 <= rate <= 240:
            break
    if not 1 <= rate <= 240:
        return None
    return rate, num(stream.get('start_time'))


def scene_scores(path, start, length, info):
    """素材 [start, start+length] 这一段每一帧的 (秒, 换镜头分数)。秒从素材开头算（和时间线的 in 一样）：从 start 处起读，读出来的帧从 0 起，
    加回 start 就是素材里的秒。不用 -copyts：带着它时 -t 会按原来的时间戳截，只读出开头几帧。"""
    rate, _origin = info
    seek = max(0.0, math.floor(start * rate + 1e-6) / rate)   # 对齐到帧的开头：读出来的第一帧时刻就是 0，加回 seek 不差一帧
    done = ff.tool(['ffmpeg', '-hide_banner', '-nostats', '-v', 'error', '-ss', f'{seek:.4f}', '-i', path,
                    '-t', f'{max(length - (seek - start), 2 / rate):.4f}', '-an', '-sn', '-dn',
                    '-vf', r"scale=320:-2,select='gte(scene\,0)',metadata=print:file=-", '-f', 'null', '-'], 300)
    if done.returncode:
        return []
    said, rows, t = ff.words(done.stdout), [], None
    for line in said.splitlines():
        hit = re.search(r'pts_time:\s*(-?[\d.]+)', line)
        if hit:
            t = seek + float(hit.group(1))
            continue
        hit = re.search(r'lavfi\.scene_score=([\d.]+)', line)
        if hit and t is not None:
            rows.append((round(t, 4), float(hit.group(1))))
            t = None
    return rows


def windows_of(clip, rate, edge):
    """素材里要量的几段：片段头尾各 edge 秒，前后各多带四帧（判断换镜头要和前后几帧比）。片段短就整段量。"""
    span = clip['b'] - clip['a']
    if span <= 2 * edge + 1:
        return [(clip['a'] - 4 / rate, clip['b'] + 4 / rate)]
    return [(clip['a'] - 4 / rate, clip['a'] + edge + 4 / rate), (clip['b'] - edge - 4 / rate, clip['b'] + 4 / rate)]


def media_scores(clips, infos, edge):
    """每个素材要量的帧的 (秒, 分数)，一个素材尽量只起一次程序：要量的几段前后不超过 SPAN 秒就一口气量完，否则把挨着的几段并起来分几次量。"""
    out = {}
    by_media = {}
    for clip in clips:
        by_media.setdefault(clip['media'], []).append(clip)
    for media, group in by_media.items():
        info = infos[media]
        spans = sorted(w for c in group for w in windows_of(c, info[0], edge))
        if spans[-1][1] - spans[0][0] <= SPAN:
            spans = [(spans[0][0], max(w[1] for w in spans))]
        merged = []
        for lo, hi in spans:
            if merged and lo <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        rows = []
        for lo, hi in merged:
            try:
                rows += scene_scores(group[0]['path'], lo, hi - lo, info)
            except (OSError, SystemExit, ValueError, subprocess.SubprocessError):
                continue
        out[media] = sorted(set(rows))
    return out


def cuts_in(rows, threshold):
    """换镜头那一帧的时刻：分数够高，并且比前后三帧里最大的高出 SPIKE 倍。第一帧没有前一帧可比，不算。"""
    found = []
    for i, (t, score) in enumerate(rows):
        if i == 0 or score < threshold:
            continue
        near = [rows[j][1] for j in range(max(0, i - 3), min(len(rows), i + 4)) if j != i]
        if not near or score >= SPIKE * max(max(near), 1e-6):
            found.append((t, score))
    return found


def strip_image(film, t0, t1, rate, out, name):
    """成片 t0 到 t1 这几帧排成一排存成图（前后各多带两帧）。存不了回 None。"""
    start = max(0.0, t0 - 2 / rate)
    length = ff.duration(film)
    frames = max(3, min(10, int(round((t1 - t0) * rate)) + 4))
    if length:   # 闪在片尾时后面没有帧了，不拿黑格子凑
        frames = max(1, min(frames, int(math.floor((length - start) * rate + 1e-6))))
    done = ff.tool(['ffmpeg', '-hide_banner', '-v', 'error', '-y', '-ss', f'{start:.4f}', '-i', film, '-frames:v', '1', '-update', '1',
                    '-vf', f'scale=200:-2,tile={frames}x1', os.path.join(out, name)], 120)
    path = os.path.join(out, name)
    return name if done.returncode == 0 and os.path.isfile(path) and 0 < os.path.getsize(path) <= 5 * 1024 * 1024 else None


def check_flash(given, out, args):
    edge, threshold = flag(args, '--edge', 0.5), flag(args, '--scene', 0.2)
    picked, total, readings, notes = pick_films(given)
    if not picked:
        return skipped(total, readings)
    problems, evidence = [], []
    for film, doc, _name in picked:
        film_name, film_rate = os.path.basename(film), fps_of(doc)
        clips = [c for c in picture_clips(doc, given['work']) if not c['still']]
        infos, missing, edges = {}, [], set()
        for clip in clips:
            if clip['media'] not in infos:
                try:
                    infos[clip['media']] = source_info(clip['path']) if os.path.isfile(clip['path']) else None
                except (OSError, SystemExit, subprocess.SubprocessError):
                    infos[clip['media']] = None
                if infos[clip['media']] is None:
                    missing.append(clip['media'])
        scores = media_scores([c for c in clips if infos.get(c['media'])], infos, edge)
        for clip in clips:
            info = infos[clip['media']]
            if info is None:
                readings.miss(f'{film_name} 有素材读不出画面', 2)
                continue
            rate = info[0]
            rows = [r for r in scores[clip['media']] if clip['a'] - 4 / rate <= r[0] <= clip['b'] + 4 / rate]
            for head, point in ((True, clip['a']), (False, clip['b'])):
                lo, hi = (point, min(point + edge, clip['b'])) if head else (max(clip['a'], point - edge), point)
                nearby = [t for t, _ in rows if lo - 1 / rate <= t <= hi + 1 / rate]
                if not nearby or nearby[0] > lo + 1.5 / rate or nearby[-1] < hi - 1.5 / rate:
                    readings.miss(f'{film_name} 第 {sec(to_timeline(clip, point))} 秒画面没读全')
                else:
                    edges.add(round(to_timeline(clip, point), 2))
            half = 0.5 / rate
            for t_cut, score in cuts_in(rows, threshold):
                if not clip['a'] + half < t_cut < clip['b'] - half:
                    continue
                for lo, hi in ((clip['a'], t_cut), (t_cut, clip['b'])):
                    if hi - lo > edge + 1e-6:
                        continue
                    ends = sorted((to_timeline(clip, lo), to_timeline(clip, hi)))
                    at_head = abs(ends[0] - clip['start']) < 1e-6 + half
                    length = ends[1] - ends[0]
                    count = max(1, int(round(length * film_rate)))
                    problems.append(fill('A3' if at_head else 'A4', 成片=film_name, 秒=sec(ends[0]), 帧=count, 长度=sec(length)))
                    side = 'A6b_head' if at_head else 'A6b_tail'
                    evidence.append(dict(label=fill('A5', 成片=film_name, 秒=sec(ends[0])), value=fill('A6', 方向=TEXT[side], 帧=count + 1),
                                         measured=(f'片段 {clip["id"]} 用 {clip["media"]} 的 {clip["a"]:.3f} 到 {clip["b"]:.3f} 秒，素材 {t_cut:.3f} 秒是换镜头处'
                                                   f'（分数 {score:.2f}），成片 {ends[0]:.3f} 到 {ends[1]:.3f} 秒是另一个镜头，约 {count} 帧；'
                                                   f'改法：cut trim 集名 {clip["id"]} --{"head" if at_head else "tail"} {count + 1}f')[:200]))
                    image = strip_image(film, ends[0], ends[1], film_rate, out, f'闪帧_{len(evidence)}.png')
                    if image:
                        evidence.append(dict(label=fill('A7', 秒=sec(ends[0])), image=image))
        readings.checked += len(edges)
        for media in dict.fromkeys(missing):
            evidence.append(dict(label=os.path.basename(media), text=fill('A9', 素材=os.path.basename(media))))
        if edges and not problems and not readings.unchecked:
            evidence.insert(0, dict(label=fill('A8_label', 成片=film_name), value=fill('A8', 个数=len(edges))))
    return readings.result(problems, notes + evidence, MAX_ITEMS)


# ---------------------------------------------------------------- 重复和过短

def check_repeat(given, out, args):
    tolerance = flag(args, '--overlap', 0.2)
    picked, total, readings, notes = pick_films(given)
    if not picked:
        return skipped(total, readings)
    problems, evidence = [], []
    for film, doc, _name in picked:
        film_name, frame = os.path.basename(film), 1 / fps_of(doc)
        shots = merged_shots([c for c in picture_clips(doc, given['work']) if not c['still']], frame)
        readings.checked += len(shots)
        found = 0
        for i, one in enumerate(shots):
            for two in shots[i + 1:]:
                if one['media'] != two['media']:
                    continue
                lo, hi = max(one['a'], two['a']), min(one['b'], two['b'])
                if hi - lo <= tolerance:
                    continue
                # 素材时间到成片时间是线性的。两端都同步才是同一时刻的垫底画面。
                if all(abs(to_timeline(one, t) - to_timeline(two, t)) <= frame + 1e-6 for t in (lo, hi)):
                    continue
                first, second = sorted((one, two), key=lambda c: c['start'])
                t1, t2 = (min(to_timeline(c, lo), to_timeline(c, hi)) for c in (first, second))
                found += 1
                name = os.path.basename(one['media'])
                problems.append(fill('B3', 成片=film_name, 素材=name, 素材起=sec(lo), 素材止=sec(hi), 秒1=sec(t1), 秒2=sec(t2), 长度=sec(hi - lo)))
                evidence.append(dict(label=fill('B4', 素材=name, 素材起=sec(lo), 素材止=sec(hi)), value=fill('B5', 秒1=sec(t1), 秒2=sec(t2)),
                                     measured=(f'片段 {"、".join(first["ids"])} 和 {"、".join(second["ids"])} 都用了 {one["media"]} 的 {lo:.3f} 到 {hi:.3f} 秒'
                                               f'（{hi - lo:.2f} 秒），在成片 {t1:.2f} 秒和 {t2:.2f} 秒')[:200]))
        if not found:
            evidence.insert(0, dict(label=fill('B6_label', 成片=film_name), value=fill('B6', 个数=len(shots))))
    return readings.result(problems, notes + evidence, MAX_ITEMS)


def check_short(given, out, args):
    shortest = flag(args, '--min', 0.5)
    picked, total, readings, notes = pick_films(given)
    if not picked:
        return skipped(total, readings)
    problems, evidence = [], []
    for film, doc, _name in picked:
        film_name, frame = os.path.basename(film), 1 / fps_of(doc)
        shots = merged_shots(picture_clips(doc, given['work']), frame)
        readings.checked += len(shots)
        short = [s for s in shots if s['dur'] < shortest - frame / 2]
        for shot in short:
            name = os.path.basename(shot['media'])
            problems.append(fill('C3', 成片=film_name, 秒=sec(shot['start']), 长度=sec(shot['dur']), 下限=sec(shortest), 素材=name))
            evidence.append(dict(label=fill('C4', 秒=sec(shot['start']), 素材=name), value=fill('C5', 长度=sec(shot['dur']), 下限=sec(shortest)),
                                 measured=(f'片段 {"、".join(shot["ids"])}：时间线 {shot["start"]:.3f} 秒起 {shot["dur"]:.3f} 秒'
                                           f'（{int(round(shot["dur"] / frame))} 帧），下限 {shortest:g} 秒；改法：cut trim 拉长、cut rm 删掉，或和前后合并')[:200]))
        if not short:
            evidence.insert(0, dict(label=fill('C6_label', 成片=film_name), value=fill('C6', 个数=len(shots), 下限=sec(shortest))))
    return readings.result(problems, notes + evidence, MAX_ITEMS)


# ---------------------------------------------------------------- 只看时间线的几条（不出片、不开素材也能查，咔哒那条要读素材的头尾几毫秒）

SUB_Y = -0.3     # 字幕在画面偏下的地方：文字片段 y 不比这个大，或者所在的轨叫「字幕」
GAP = 0.04       # 画面轨上空着多久才算空档（秒）。差不多一帧；时间线里小数的误差远小于它
EDGE_SAMPLES = 0.002   # 咔哒：量片段头尾各这么长（秒）里最大的声音


def media_path(work, media):
    media = str(media).replace('\\', '/')
    return media if os.path.isabs(media) else os.path.join(work, *media.split('/'))


def live_clips(doc, kinds):
    """没被隐藏的轨上、没被隐藏的片段：[(轨序号, 轨, 片段)]。kinds 写要哪几种轨。"""
    out = []
    for t_index, track in enumerate(listed(doc.get('tracks'))):
        if not isinstance(track, dict) or track.get('kind') not in kinds or track.get('hidden'):
            continue
        for clip in listed(track.get('clips')):
            if isinstance(clip, dict) and not clip.get('hidden') and num(clip.get('duration')) > 0:
                out.append((t_index, track, clip))
    return out


def timeline_end(doc):
    return doc.get('excerpt_length') or max([num(c.get('start')) + num(c.get('duration')) for _, _, c in live_clips(doc, ('video', 'audio', 'text'))] or [0.0])


def is_subtitle(track, clip):
    return isinstance(clip.get('text'), str) and ('字幕' in str(track.get('name') or '') or num(clip.get('y')) <= SUB_Y)


def where(track, t_index):
    return str(track.get('name') or track.get('id') or f'第 {t_index + 1} 条轨')


# ---- 画面空档

def scan_gap(doc, work, args, name):
    thr = flag(args, '--gap', GAP)
    shown = sorted((num(c.get('start')), num(c.get('start')) + num(c.get('duration')), str(c.get('id', '')), where(t, i))
                   for i, t, c in live_clips(doc, ('video',)) if (c.get('media') or c.get('solid')) and num(c.get('opacity'), 1.0) > 0.02)
    end, cursor, last, problems, evidence = timeline_end(doc), 0.0, None, [], []
    pieces = shown + [(end, end, '', '')]
    for start, stop, cid, lane in pieces:
        if start - cursor > thr + 1e-6:
            before = f'前一个片段 {last[0]}（{last[1]}）{sec(cursor)} 秒结束' if last else '时间线开头就没有画面'
            after = f'后一个片段 {cid}（{lane}）{sec(start)} 秒才开始' if cid else '到时间线结尾都没有画面'
            problems.append(fill('E3', 成片=name, 秒起=sec(cursor), 秒止=sec(start), 长度=sec(start - cursor)))
            evidence.append(dict(label=fill('E4', 秒起=sec(cursor), 秒止=sec(start)), value=fill('E5', 长度=sec(start - cursor)),
                                 measured=f'{before}，{after}；没有别的画面轨盖着这一段；改法：cut move 把后面的片段挪过来，或 cut trim --tail 把前一个拉长，或 cut add 补一段画面'[:200]))
        if stop > cursor:
            cursor, last = stop, (cid, lane)
    return problems, evidence, len(shown)


# ---- 声音接口咔哒

def loose(path):
    """是不是 ts、mpg 这一类：里面没有跳转用的目录，跳过去靠估。看内容认，不看名字，下载来的常有内容是 ts、名字叫 .mp4 的；读不到内容才看名字。"""
    try:
        with open(path, 'rb') as f:
            head = f.read(2048)
    except OSError:
        head = b''
    if len(head) < 1024:
        return str(path).lower().endswith(('.ts', '.mts', '.m2ts', '.m2t', '.mpg', '.mpeg', '.vob'))
    return head[:3] == b'\0\0\1' or any(all(head[k + n * i] == 0x47 for i in range(5)) for n in (188, 192, 204) for k in range(n))


def hear_from(path, at, length=None):
    """从第 at 秒起读声音（给了 length 就只读这么多秒）：(写在 -i 前面的参数, 接在滤镜最前面的一截)，出来第 0 秒就是 at。
    新版 ffmpeg（9.0.2 量过）跳过去以后，解出来的第一包声音是丢掉的（AAC 最多二十几毫秒），起点正好落在那一包里，读到的就从后面开始。
    所以早跳 1 秒再按样本截准；不到 1.2 秒的从头读，不写 -ss（连 -ss 0 都会丢）。多出来的 0.2 秒是给带 B 帧的 flv 留的：跳到离开头太近的地方，ffmpeg 会错跳到一两秒以后。
    1 秒在什么采样率下都是整数个样本，截出来和直接跳落在同一个样本上。"""
    at = max(0.0, round(at, 6))
    if loose(path):   # 这一类照旧直接跳：不丢第一包；从头读的话，ffmpeg 会把第一声当成第 0 秒
        seek, skip = ['-ss', f'{at:.6f}'], 0.0
    else:
        seek, skip = (['-ss', f'{at - 1:.6f}'], 1.0) if at > 1.2 else ([], at)
    until = '' if length is None else f':end={skip + length:.6f}'
    return seek, f'atrim=start={skip:.6f}{until},asetpts=PTS-round({skip:.6f}*SR)'


def edge_level(path, t, head):
    """素材里 t 秒这个头（head）或尾边上 EDGE_SAMPLES 秒里最大的声音（0 到 1）。读不出来回 None。"""
    t0 = max(0.0, t if head else t - EDGE_SAMPLES)
    seek, cut = hear_from(path, round(t0, 5), EDGE_SAMPLES)
    try:
        done = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', *seek, '-i', path,
                               '-vn', '-af', cut, '-ac', '1', '-ar', '48000', '-f', 'f32le', '-'], capture_output=True, stdin=subprocess.DEVNULL, creationflags=ff.HIDE, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    data = done.stdout
    count = len(data) // 4
    if done.returncode != 0 or count == 0:
        return None
    return max(abs(v) for v in struct.unpack(f'<{count}f', data[:count * 4]))


def sound_clips(doc):
    """出声的片段：声音轨（没静音）上的，和画面轨上带原声的。[(轨序号, 轨, 片段)]。"""
    out = []
    for i, track, clip in live_clips(doc, ('audio', 'video')):
        media = clip.get('media')
        if not isinstance(media, str) or not media or clip.get('freeze') or clip.get('solid') or clip.get('reverse'):
            continue
        info = (doc.get('media') or {}).get(media.replace('\\', '/'), {})
        if track.get('muted') or num(clip.get('volume'), 1.0) <= 0.001 or info.get('kind') == 'image' or info.get('has_audio') is False:
            continue
        if os.path.splitext(media)[1].lower() in IMAGE_EXT:
            continue
        out.append((i, track, clip))
    return out


def seamless(before, clip):
    """前一个片段在同一轨上原样接着放（同一素材、素材里也接得上）：中间没有断开，不会咔哒。"""
    speed = num(clip.get('speed'), 1.0) or 1.0
    return (before.get('media') == clip.get('media') and abs(num(before.get('start')) + num(before.get('duration')) - num(clip.get('start'))) < 1e-3
            and abs(num(before.get('in')) + num(before.get('duration')) * (num(before.get('speed'), 1.0) or 1.0) - num(clip.get('in'))) < 1e-3
            and abs((num(before.get('speed'), 1.0) or 1.0) - speed) < 1e-6)


def scan_click(doc, work, args, name):
    least, level, limit = flag(args, '--fade', 0.005), flag(args, '--level', 0.02), int(flag(args, '--probes', 120))
    end, problems, evidence, probes, unread, measured = timeline_end(doc), [], [], 0, 0, 0
    clips = sound_clips(doc)
    for i, track, clip in sorted(clips, key=lambda x: (x[0], num(x[2].get('start')))):
        start, stop = num(clip.get('start')), num(clip.get('start')) + num(clip.get('duration'))
        speed = num(clip.get('speed'), 1.0) or 1.0
        a = num(clip.get('in'))
        b = a + num(clip.get('duration')) * speed
        path = media_path(work, clip['media'])
        for head in (True, False):
            if (head and (start < 1e-3 or num(clip.get('fade_in')) >= least)) or (not head and (stop > end - 1e-3 or num(clip.get('fade_out')) >= least)):
                continue
            near = [c for _, t2, c in clips if t2 is track and c is not clip]
            if head and any(seamless(c, clip) for c in near):
                continue
            if not head and any(seamless(clip, c) for c in near):
                continue
            if probes >= limit or not os.path.isfile(path):
                unread += 1
                continue
            probes += 1
            peak = edge_level(path, a if head else b, head)
            if peak is None or not math.isfinite(peak):
                unread += 1
                continue
            measured += 1
            if peak < level:
                continue
            at = start if head else stop
            side = fill('F6_head') if head else fill('F6_tail')
            key = 'fade_in' if head else 'fade_out'
            problems.append(fill('F3', 成片=name, 秒=sec(at), 轨=where(track, i), 边=side))
            evidence.append(dict(label=fill('F4', 秒=sec(at), 轨=where(track, i)), value=fill('F5', 边=side),
                                 measured=(f'片段 {clip.get("id")} 的 {key} 是 {num(clip.get(key)):g}，素材 {(a if head else b):.3f} 秒处边上最大声音 {peak:.3f}（满幅是 1，高于 {level:g} 会咔哒）；'
                                           f'改法：cut set 集名 {clip.get("id")} {key}=0.02')[:200]))
    if unread and not problems:
        evidence.append(dict(label=fill('F7_label'), text=fill('F7', 个数=unread)))
    return problems, evidence, measured, unread


# ---- 字幕：出画面、叠在一起、停留太短

def glyph_width(ch):
    """一个字在导出器里大约占字号的几倍（导出器用浏览器画布量字，这里按常见中文字体的平均宽度估，差一成以内）。"""
    code = ord(ch)
    if code >= 0x2E80 or 0xFF00 <= code <= 0xFFEF or 0x3000 <= code <= 0x303F:
        return 1.0
    if ch == ' ':
        return 0.28
    if ch.isdigit():
        return 0.57
    if ch.isupper():
        return 0.62
    if ch.isalpha():
        return 0.5
    return 0.3 if ch in ".,;:'!|\u2019" else 0.5


def wrap_lines(text, px, room, spacing=0.):
    """照 shell/cut/text.js 的 wrap 断行：中文一个字一断，英文按词断（词和后面的空格一起走），原文里的换行照留。room 是一行最宽多少像素。"""
    width = lambda t: sum(glyph_width(c) for c in t) * px + len(t) * spacing
    out = []
    for para in str(text).replace('\r', '').split('\n'):
        line = ''
        for tok in re.findall(r"[A-Za-z0-9'\u2019\-.,!?;:]+\s*|\s+|.", para) or ['']:
            if line and width((line + tok).rstrip()) > room:
                out.append(line.rstrip())
                line = tok.lstrip()
            else:
                line += tok
        out.append(line.rstrip())
    return out


def text_box(doc, clip):
    """一条文字折行以后：(行数, 画出来的上边和下边各在画布高度的几成)。字号、行高、折行宽度同 shell/cut/text.js、model.js 的 textPx。"""
    canvas = doc.get('canvas') or {}
    width, height = num(canvas.get('width'), 1920) or 1920, num(canvas.get('height'), 1080) or 1080
    px = num(clip.get('size'), 8.0) * 7.5 * min(width, height) / 1080
    text, space = clip.get('text') or '', num(clip.get('letter_spacing')) * px
    room = num(clip.get('line_width'), .82) or .82
    line = px * max(.5, 1.25 + num(clip.get('line_spacing')))
    if clip.get('vertical'):
        step = max(px * .3, px + space)
        limit = max(1, int(room * height / step))
        lengths = [len(re.sub(r'\s+', ' ', s)) for s in text.split('\n')]
        count = sum(max(1, math.ceil(n / limit)) for n in lengths)
        wide, high = count * line, min(limit, max(lengths)) * step
    else:
        lines = wrap_lines(text, px, room * width, space)
        count, high = len(lines), len(lines) * line
        wide = max((sum(map(glyph_width, s)) * px + max(0, len(s) - 1) * space for s in lines), default=0.)
    scale = num(clip.get('scale'), 1.) or 1.
    pad = px * .25 if num(clip.get('bg_alpha')) > 0 else 0.
    dx, dy = scale * (wide / 2 + pad) / width, scale * (high / 2 + .6 * pad) / height
    x, y = (1 + num(clip.get('x'))) / 2, (1 - num(clip.get('y'))) / 2
    return count, y - dy, y + dy, x - dx, x + dx


def scan_subtitle_place(doc, work, args, name):
    overlap, most, safe = flag(args, '--overlap', 0.1), int(flag(args, '--lines', 2)), flag(args, '--safe', 0.01)
    frame = 1 / fps_of(doc)
    picture = max([num(c.get('start')) + num(c.get('duration')) for _, _, c in live_clips(doc, ('video',)) if c.get('media') or c.get('solid')] or [0.0])
    texts = [(i, t, c) for i, t, c in live_clips(doc, ('text',)) if isinstance(c.get('text'), str) and c['text'].strip()]
    problems, evidence = [], []
    for i, track, clip in texts:
        start, stop = num(clip.get('start')), num(clip.get('start')) + num(clip.get('duration'))
        label = clip['text'].strip().replace('\n', ' ')[:12]
        reason = None
        if picture and stop > picture + frame:
            reason = fill('G6_late', 秒=sec(picture))
        elif abs(num(clip.get('x'))) > 1 or abs(num(clip.get('y'))) > 1:
            reason = fill('G6_off')
        if reason:
            problems.append(fill('G3', 成片=name, 秒=sec(start), 字=label, 原因=reason))
            evidence.append(dict(label=fill('G4', 秒=sec(start), 字=label), value=fill('G5', 原因=reason),
                                 measured=(f'片段 {clip.get("id")}（{where(track, i)}）{start:.3f} 到 {stop:.3f} 秒，x={num(clip.get("x")):g} y={num(clip.get("y")):g}，画面到 {picture:.3f} 秒结束；'
                                           f'改法：cut trim 缩短，或 cut set 集名 {clip.get("id")} x=0 y=-0.8')[:200]))
    for i, track, clip in texts:   # 折行以后超过几行，或者上下边出了安全区（导出器换画幅时也留这么宽，见 export.cjs 的 SAFE）
        if not is_subtitle(track, clip):
            continue
        if abs(num(clip.get('x'))) > 1 or abs(num(clip.get('y'))) > 1:
            continue
        count, top, bottom, left, right = text_box(doc, clip)
        label = clip['text'].strip().replace('\n', ' ')[:12]
        start = num(clip.get('start'))
        reason = fill('G11', 行数=count, 最多=most) if count > most else fill('G12') if top < safe or bottom > 1 - safe else None
        if not reason and (left < safe or right > 1 - safe):
            reason = '字幕左边可能被切掉' if left < safe else '字幕右边可能被切掉'
        if reason:
            problems.append(fill('G3', 成片=name, 秒=sec(start), 字=label, 原因=reason))
            evidence.append(dict(label=fill('G4', 秒=sec(start), 字=label), value=fill('G5b', 原因=reason),
                                 measured=(f'片段 {clip.get("id")}（{where(track, i)}）折成 {count} 行，估计横向 {left * 100:.0f}% 到 {right * 100:.0f}%，占画面高度的 {top * 100:.0f}% 到 {bottom * 100:.0f}%（安全区 {safe * 100:.0f}% 到 {(1 - safe) * 100:.0f}%），'
                                           f'字号 {num(clip.get("size"), 8.0):g}，折行宽 {num(clip.get("line_width"), 0.82):g}；改法：cut set 集名 {clip.get("id")} line_width=0.9 size=更小，或把字拆成两条')[:200]))
    subs = sorted(((num(c.get('start')), num(c.get('start')) + num(c.get('duration')), c, i, t) for i, t, c in texts if is_subtitle(t, c)), key=lambda x: x[0])
    for n, (s1, e1, c1, i1, t1) in enumerate(subs):
        for s2, e2, c2, i2, t2 in subs[n + 1:]:
            if s2 >= e1:
                break
            if min(e1, e2) - s2 > overlap and abs(num(c1.get('y')) - num(c2.get('y'))) < 0.12:
                problems.append(fill('G7', 成片=name, 秒=sec(s2), 长度=sec(min(e1, e2) - s2)))
                evidence.append(dict(label=fill('G8', 秒=sec(s2)), value=fill('G9', 长度=sec(min(e1, e2) - s2)),
                                     measured=(f'片段 {c1.get("id")}（{where(t1, i1)}）{s1:.3f} 到 {e1:.3f} 秒和 {c2.get("id")}（{where(t2, i2)}）{s2:.3f} 到 {e2:.3f} 秒叠了 '
                                               f'{min(e1, e2) - s2:.3f} 秒，位置也在一处；改法：cut trim 把前一条收短到后一条开始')[:200]))
    return problems, evidence, len(texts)


def reading_units(text):
    """读一条字幕要多少「字」：中文每个字 1，别的字符（字母、数字）0.5，空白不算。"""
    units = 0.0
    for ch in text:
        if ch.isspace():
            continue
        units += 1.0 if '一' <= ch <= '鿿' or '　' <= ch <= '〿' or '＀' <= ch <= '￯' else 0.5
    return units


def scan_subtitle_time(doc, work, args, name):
    least, per = flag(args, '--min', 0.7), flag(args, '--cps', 10.0) or 10.0
    frame = 1 / fps_of(doc)
    problems, evidence, count = [], [], 0
    for i, track, clip in live_clips(doc, ('text',)):
        if not isinstance(clip.get('text'), str) or not clip['text'].strip() or not is_subtitle(track, clip):
            continue
        count += 1
        dur, units = num(clip.get('duration')), reading_units(clip['text'])
        need = max(least, units / per)
        if dur >= need - frame / 2:
            continue
        start, label = num(clip.get('start')), clip['text'].strip().replace('\n', ' ')[:12]
        problems.append(fill('H3', 成片=name, 秒=sec(start), 字=label, 长度=sec(dur), 需要=sec(need)))
        evidence.append(dict(label=fill('H4', 秒=sec(start), 字=label), value=fill('H5', 长度=sec(dur), 需要=sec(need)),
                             measured=(f'片段 {clip.get("id")}（{where(track, i)}）{dur:.2f} 秒，约 {units:g} 字，按每秒 {per:g} 字至少要 {units / per:.2f} 秒，最短 {least:g} 秒；'
                                       f'改法：cut trim 拉长（后面有字幕就先挪开），或把字拆短')[:200]))
    return problems, evidence, count


# ---- 用到的素材文件都在

def scan_media(doc, work, args, name):
    problems, evidence, seen = [], [], {}

    def add(media, clip, role):
        if isinstance(media, str) and media:
            seen.setdefault(media.replace('\\', '/'), []).append((clip, role))

    canvas = doc.get('canvas')
    bg = canvas.get('fill') if isinstance(canvas, dict) else None
    if isinstance(bg, dict) and bg.get('kind') == 'image':
        add(bg.get('media'), {}, '画布背景')
    for track in listed(doc.get('tracks')):
        if not isinstance(track, dict):
            continue
        for clip in listed(track.get('clips')):
            if not isinstance(clip, dict):
                continue
            add(clip.get('lut'), clip, '调色表')
            if track.get('kind') not in ('audio', 'video') or clip.get('hidden') or clip.get('solid') or num(clip.get('duration')) <= 0:
                continue
            keys = clip.get('keys')
            sound = not track.get('muted') and not clip.get('freeze') and (
                num(clip.get('volume'), 1) > 0 or isinstance(keys, dict) and keys.get('volume'))
            if sound or (track['kind'] == 'video' and not track.get('hidden')):
                add(clip.get('media'), clip, '素材')
    for media, users in seen.items():
        path = media_path(work, media)
        size = os.path.getsize(path) if os.path.isfile(path) else None
        if size:
            continue
        base = os.path.basename(media)
        first = min(num(c.get('start')) for c, _ in users)
        why = fill('I6_empty') if size == 0 else fill('I6_gone')
        role = users[0][1]
        if role == '素材':
            problems.append(fill('I3', 成片=name, 素材=base, 秒=sec(first), 个数=len(users), 原因=why))
        else:
            problems.append(f'{name} 用到的{role}「{base}」{why}。')
        refs = '、'.join(str(c.get('id') or kind) for c, kind in users[:6])
        evidence.append(dict(label=fill('I4', 素材=base), value=fill('I5', 原因=why, 秒=sec(first)),
                             measured=f'{media}（{"空文件" if size == 0 else "不存在"}），用在 {refs}。请把{role}放回原来的位置，或换成其他文件。'[:200]))
    return problems, evidence, len(seen)


# ---- 出片以后量到的黑屏、长静音（cut export 出完片自己量，写在这件活草稿区的 result.json 的 measured 里）

def film_stamp(stamp, film, job):
    """出片时记下的文件编号、大小、修改时间、任务编号，和现在这个文件对不对得上。"""
    st = os.stat(film)
    return (isinstance(stamp, dict) and (stamp.get('job'), stamp.get('size'), stamp.get('mtime')) == (job, str(st.st_size), str(st.st_mtime_ns))
            and (stamp.get('id') == str(st.st_ino) or st.st_ino >> 64 != 0))   # 超过 64 位的编号（ReFS）出片那边读不全，只核另外几样


def record_for(film, work, timeline=False):
    """这条成片的 (实测, 出它的那一版时间线, 起, 止)，主版、副版都找，都取自同一份记录。没有记录回 None。
    量的得是现在这个文件，对不上就当没量成。以前的记录没有 stamp，只核成片不比记录新。实测里哪一样缺了、坏了、段落说不通，哪一样就是 None。"""
    work = os.path.abspath(work)
    rel = os.path.relpath(os.path.abspath(film), work).replace(os.sep, '/')
    hits = []
    for path in glob.glob(os.path.join(work, '.creator', 'scratch', 'cut', '*', 'result.json')):
        done = read_json(path)
        for item in [done, *listed(done.get('more'))] if isinstance(done, dict) else []:
            if not isinstance(item, dict) or not item.get('ok') or str(item.get('file', '')).replace('\\', '/') != rel:
                continue
            if item is not done and 'range' not in item:
                item = dict(item, range=done.get('range'))
            if done.get('more') and not item.get('variant'):
                item = dict(item, variant=rel)
            m, when = item.get('measured'), os.path.getmtime(path)
            new = 'stamp' in item or isinstance(m, dict) and ('format' in m or 'mostly_black' in m)
            if timeline or new or isinstance(m, dict):
                same = film_stamp(item.get('stamp'), film, os.path.basename(os.path.dirname(path))) if new else os.path.getmtime(film) <= when + 1
                if same and timeline and not new and item.get('frames') and isinstance(item.get('fps'), list):
                    fps = item['fps']
                    if len(fps) == 2 and num(fps[0]) > 0 and num(fps[1]) > 0:
                        length = ff.duration(film)
                        same = length is not None and abs(length * num(fps[0]) / num(fps[1]) - num(item['frames'])) <= 1.5
                hits.append((same, when, path, item, new))
    if not hits:
        return None
    return max(hits, key=lambda h: h[:2])


def export_result_for(film, work):
    hit = record_for(film, work)
    if not hit:
        return None
    same, _, path, item, new = hit
    m, part, fps = item.get('measured') if same and isinstance(item.get('measured'), dict) else dict(error=True), item.get('range'), item.get('fps')
    lo, hi = 0.0, 0.0
    if isinstance(part, dict):
        lo, hi = num(part.get('from')), num(part.get('to'))
    elif isinstance(fps, list) and len(fps) == 2 and num(fps[0]) > 0:
        hi = num(item.get('frames')) * num(fps[1]) / num(fps[0])
    doc = read_json(os.path.join(os.path.dirname(path), 'timeline.json'))
    doc = doc if timeline_ok(doc) else None
    top = hi if hi > lo else math.inf
    lost = bool(m.get('error'))
    got = dict(m, black=None if lost else stretches(m.get('black'), lo, top, True), silence=None if lost else stretches(m.get('silence'), lo, top, True),
               mostly_black=stretches(m.get('mostly_black'), lo, top) if new or 'mostly_black' in m else None if lost else [],
               one_colour=stretches(m.get('one_colour', []), lo, top))   # 比大部分是黑的更晚才有，记录里没有这一项就不说
    return got, doc, lo, hi if hi > lo else timeline_end(doc) if doc else lo


EDGE_FADE = 1.0    # 离成片开头、结尾这么近（秒）起止的黑，才可能是淡入淡出
EDGE_LONG = 2.0    # 淡入淡出的黑最多这么长（秒）。再长就不是了，照报。自己要的黑场（没有字的）比这长，请人看一眼
SLACK = 1.0        # 字卡、渐变、闪黑前后顺带多黑这么一点（秒）不算
DARK = 0.04        # 纯色比全黑亮不到这么多，才算深色
WHOLE = 0.9        # 黑的占到这次导出的这么多，就是整片都黑；字从头到尾占到这么多，就是一直挂着的，不算字卡


def value_at(clip, key, into, default):
    """片段里第 into 秒这一项的值：有关键帧照关键帧（两个之间按直线）。"""
    keys = [(num(k[0]), num(k[1])) for k in listed((clip.get('keys') or {}).get(key)) if isinstance(k, list) and len(k) >= 2]
    if not keys:
        return num(clip.get(key), default)
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t0 <= into < t1:
            return v0 + (v1 - v0) * (into - t0) / (t1 - t0)
    return keys[0][1] if into < keys[0][0] else keys[-1][1]


def alpha_at(clip, t):
    """时间线第 t 秒这个片段的不透明度：不透明度乘上开头的渐显、结尾的渐隐。"""
    into, length = t - num(clip.get('start')), num(clip.get('duration'))
    into = min(max(into, 0), length)
    alpha, head, tail = value_at(clip, 'opacity', into, 1.0), num(clip.get('alpha_in')), num(clip.get('alpha_out'))
    if into < head:
        alpha *= num(clip.get('alpha_in_from')) + (1 - num(clip.get('alpha_in_from'))) * into / head
    if length - into < tail:
        alpha *= num(clip.get('alpha_out_to')) + (1 - num(clip.get('alpha_out_to'))) * (length - into) / tail
    return alpha


def dark_fill(clip, t):
    """这块纯色这时是不是深色、确实盖满整幅。False：不是深色。None：是深色，但只盖一块、挪开、转过、裁过、带蒙版或混合模式，说不准。"""
    try:
        r, g, b = (int(str(clip['solid'])[i:i + 2], 16) for i in (1, 3, 5))
    except ValueError:
        return False
    if .2126 * r + .7152 * g + .0722 * b > 255 * DARK:
        return False
    if any(clip.get(k) for k in ('mask', 'crop', 'blend', 'effects')):
        return None
    x, y, scale, turn = (value_at(clip, k, t - num(clip.get('start')), d) for k, d in (('x', 0.0), ('y', 0.0), ('scale', 1.0), ('rotation', 0.0)))
    return True if turn % 180 == 0 and scale >= 1 + max(abs(x), abs(y)) - 1e-3 else None


def black_from(doc, t, a, b, lo, hi):
    """时间线第 t 秒，整幅黑是怎么来的（这段黑是 a 到 b 秒，这次导出的是 lo 到 hi 秒）。从最上面一层往下看：
    card 字卡（普通字幕不算；它得和这段黑差不多同起同落，又不是从头挂到尾的频道名这类）；flash 闪黑转场；solid 盖满整幅的深色块；fade 画面正在渐隐渐显；
    unsure 有深色块，但说不准盖没盖满，或者整片黑着、上面只有一直挂着的字；footage 画面自己是黑的；gap 根本没有画面。"""
    live = [(i, track, c) for i, track, c in live_clips(doc, ('video', 'text')) if num(c.get('start')) <= t < num(c.get('start')) + num(c.get('duration'))]
    fading = unsure = False
    for _, track, c in sorted(live, key=lambda x: -x[0]):
        start, stop = num(c.get('start')), num(c.get('start')) + num(c.get('duration'))
        if track.get('kind') == 'text':
            if isinstance(c.get('text'), str) and c['text'].strip() and not is_subtitle(track, c) and start >= a - EDGE_LONG and stop <= b + EDGE_LONG:
                if min(stop, hi) - max(start, lo) < WHOLE * (hi - lo):
                    return 'card'
                unsure = True   # 和整片一样长：是字卡还是频道名分不出，看它底下是什么
            continue
        if c.get('adjust'):
            continue
        alpha = alpha_at(c, t)
        ramp = any(abs(alpha_at(c, x) - alpha) > .02 for x in (t - .5, t + .5))
        if c.get('solid'):
            dark = dark_fill(c, t)
            if dark and (alpha >= .98 or alpha > .5 and ramp):
                return 'solid'
            unsure = unsure or dark is not False and alpha > .02
        elif value_at(c, 'scale', t - start, 1.0) >= .5:   # 小画面（角标、小人）跳过不看
            if alpha >= (.35 if ramp else .15):
                return 'unsure' if unsure else 'footage'
            fading = fading or ramp
    return 'fade' if fading else 'unsure' if unsure else 'gap'


def flashes(doc):
    """闪黑转场那几下：[(起, 止)]。"""
    out = []
    for _, _, c in live_clips(doc, ('video',)):
        trans = c.get('transition') if isinstance(c.get('transition'), dict) else None
        if trans and trans.get('kind') == 'black':
            stop, half = num(c.get('start')) + num(c.get('duration')), num(trans.get('duration'))
            out.append((stop - half, stop + half))
    return out


def black_parts(doc, a, b, least, lo, hi, whole):
    """时间线上 a 到 b 秒有内容、画面却是整幅黑的，分成几截：[(起, 止, 哪种)]。problem 要处理（footage 画面自己黑，gap 没有画面）；look 请人看一眼。
    自己要的（字卡、短的淡入淡出、闪黑、不长的黑场）不列。whole：这次导出的（lo 到 hi 秒）整片都是黑的，这时没有片头片尾可言，只有盖满整幅的深色块和字卡才不列。"""
    if doc is None:   # 找不到这一版时间线：分不出是不是自己要的，只请人看
        return [(a, b, 'look')]
    if not whole and (a < EDGE_FADE or b > timeline_end(doc) - EDGE_FADE) and b - a <= EDGE_LONG:
        return []
    cuts, runs, step = flashes(doc), [], max(1 / fps_of(doc), (b - a) / 2000)
    for n in range(max(1, math.ceil((b - a) / step - 1e-6))):
        t0, t1 = a + n * step, min(b, a + (n + 1) * step)
        mid = (t0 + t1) / 2
        why = 'flash' if any(x <= mid <= y for x, y in cuts) else black_from(doc, mid, a, b, lo, hi)
        if runs and runs[-1][2] == why:
            runs[-1][1] = t1
        else:
            runs.append([t0, t1, why])
    meant, out = not whole and any(why in ('card', 'flash', 'solid', 'fade') for _, _, why in runs), []
    for x, y, why in runs:
        if why in ('footage', 'gap', 'unsure'):
            if y - x >= least - 1e-6 and not (meant and y - x <= SLACK + 1e-6):
                out.append((x, y, 'look' if why == 'unsure' else why))
        elif why != 'card' and y - x > EDGE_LONG + 1e-6 or whole and why in ('flash', 'fade') and y - x >= least - 1e-6:
            out.append((x, y, 'look'))
    return out


def span_ok(a, b, lo=0.0, hi=math.inf):
    """一段的起止说得通：都是正常的数，止比起晚，没跑出 lo 到 hi（两头容半秒）。"""
    return all(type(v) in (int, float) and math.isfinite(v) for v in (a, b)) and max(0, lo - .5) <= a < b <= hi + .5


def stretches(got, lo=0.0, hi=math.inf, placed=False):
    """量到的那几段原样回。placed：整幅黑和静音，每段还得写明时间线上那里空没空（timeline，空的那几截在 empty）。
    缺了哪样、哪段说不通，整份都回 None，当没量成，不当成零段。"""
    if not isinstance(got, list):
        return None
    for x in got:
        if not isinstance(x, dict) or not span_ok(x.get('from'), x.get('to'), lo, hi):
            return None
        if placed:
            kind = x.get('timeline')
            holes = x.get('empty', None if kind == 'mixed' else [])
            if (kind not in ('empty', 'content', 'mixed') or not isinstance(holes, list) or kind == 'mixed' and not holes
                    or not all(isinstance(p, list) and len(p) == 2 and span_ok(*p, x['from'], x['to']) for p in holes)):
                return None
    return got


def rest_of(x):
    """量到的一段黑里，时间线上有内容的那几截（去掉空着的）。"""
    a, b, out = num(x.get('from')), num(x.get('to')), []
    if x.get('timeline') == 'empty':
        return out
    for p, q in sorted((num(p[0]), num(p[1])) for p in listed(x.get('empty')) if isinstance(p, list) and len(p) == 2):
        if p > a:
            out.append((a, p))
        a = max(a, q)
    return out + ([(a, b)] if b > a else [])


def judge_measured(measured, name, black_min, silence_min, doc=None, lo=0.0, hi=0.0):
    """出片后量到的数 → (没过的原因, 证据, 量了几段, 请人看一眼的)。lo 到 hi 是这次导出的范围（时间线上的秒）。
    黑屏：时间线上空着的、画面自己黑的，都算没过；字卡、短的淡入淡出、闪黑转场、盖满整幅的深色块是自己要的，不算。
    静音：时间线上空着的算没过；有内容的（口播停着）不算。"""
    problems, evidence, look = [], [], []
    black, quiet = measured.get('black') or [], measured.get('silence') or []
    if (measured.get('loudness') if isinstance(measured.get('loudness'), dict) else {}).get('silent') and all(x.get('timeline') == 'empty' for x in quiet):
        quiet = []   # 时间线上一个出声的片段都没有：做成无声的（白模预演小片这类），不算没留意的静音
    whole = hi > lo and sum(min(num(x.get('to')), hi) - max(num(x.get('from')), lo) for x in black) >= WHOLE * (hi - lo)

    def bad(kind, a, b, reason, value, text):
        problems.append(fill(reason, 成片=name, 秒起=sec(a), 秒止=sec(b), 长度=sec(b - a)))
        evidence.append(dict(label=fill('J5' if kind == 'black' else 'J6', 秒起=sec(a), 秒止=sec(b)), value=fill(value, 长度=sec(b - a)), measured=text[:200]))

    for kind, items, least in (('black', black, black_min), ('silence', quiet, silence_min)):
        for x in items:
            before = len(problems)
            for a, b in ([(num(x.get('from')), num(x.get('to')))] if x.get('timeline') == 'empty' else listed(x.get('empty'))):
                a, b = num(a), num(b)
                if b - a < least - 1e-6:
                    continue
                if kind == 'black' and not whole and doc is not None and all(black_from(doc, t, a, b, lo, hi) == 'fade' for t in (a + .01, (a + b) / 2, b - .01)):
                    continue   # 渐隐渐显很慢时，最淡的那一下几乎看不见，不是没有画面
                bad(kind, a, b, 'J3' if kind == 'black' else 'J4', 'J7' if kind == 'black' else 'J8',
                    f'出片后量到成片 {num(x.get("from")):.3f} 到 {num(x.get("to")):.3f} 秒{"黑屏" if kind == "black" else "静音"}，其中时间线上空的是 {a:.3f} 到 {b:.3f} 秒；'
                    f'改法：{"补画面或把后面的片段往前挪" if kind == "black" else "补口播、原声或配乐，本来就要停就在交付检查页放行"}，再重新出片')
            for a, b in rest_of(x) if kind == 'black' else []:
                if b - a < least - 1e-6 or b - a <= SLACK + 1e-6 and len(problems) > before:   # 空着的那一截已经报了，旁边顺带黑的一点不再报一条
                    continue
                for p, q, why in black_parts(doc, a, b, least, lo, hi, whole):
                    if why == 'look':
                        look.append(dict(label=fill('J1_3', 秒起=sec(p), 秒止=sec(q)), value=TEXT['J1_4']))
                    elif why == 'gap':
                        bad(kind, p, q, 'J3', 'J7', f'出片后量到成片 {p:.3f} 到 {q:.3f} 秒黑屏，时间线上这一段只有字幕或小块的东西，没有画面片段；改法：补画面或把后面的片段往前挪，再重新出片')
                    else:
                        bad(kind, p, q, 'J3b', 'J7b', f'出片后量到成片 {p:.3f} 到 {q:.3f} 秒黑屏，时间线上这一段有画面片段，不是字卡、淡入淡出、闪黑转场或盖满整幅的黑色块；改法：看这一段用的素材入点和不透明度，换一段画面')
    return problems, evidence, len(black) + len(quiet), look


# ---------------------------------------------------------------- 每条检查：对着每一集的时间线跑一个 scan

def over_timelines(scan, ok_key, given, args):
    picked, total, readings, notes = pick_films(given)
    if not picked:
        return skipped(total, readings)
    problems, evidence = [], []
    for film, doc, _name in picked:
        film_name = os.path.basename(film)
        found, shown, counted, *missed = scan(doc, given['work'], args, film_name)
        if missed and missed[0]:
            readings.miss(f'{film_name} 有声音接缝没量到', missed[0])
        problems += found
        evidence += shown
        readings.checked += counted or 0
        if not found and counted and not any(missed):   # 一个都没法量（素材不在）时不说「都没问题」，只留没量的说明
            evidence.insert(0, dict(label=fill('OK_label', 成片=film_name), value=fill(ok_key, 个数=counted)))
    return readings.result(problems, notes + evidence, MAX_ITEMS)


def check_gap(given, out, args):
    return over_timelines(scan_gap, 'E6', given, args)


def check_click(given, out, args):
    return over_timelines(scan_click, 'F8', given, args)


def check_subplace(given, out, args):
    return over_timelines(scan_subtitle_place, 'G10', given, args)


def check_subtime(given, out, args):
    return over_timelines(scan_subtitle_time, 'H6', given, args)


def check_media(given, out, args):
    return over_timelines(scan_media, 'I7', given, args)


def check_after(given, out, args):
    black_min, silence_min = flag(args, '--black', 0.25), flag(args, '--silence', 1.5)
    films = [f for f in given.get('files') or [] if f.lower().endswith(FILM_EXT) and os.path.isfile(f) and not ff.in_draft(f, given['work'])]
    problems, bad, notes, looks, fine, lost, looked = [], [], [], [], [], [], 0
    for film in films:   # 一次交几版时逐版查，没量的那版点名
        name = os.path.basename(film)
        hit = export_result_for(film, given['work'])
        looked += hit is not None
        measured, doc, lo, hi = hit or (dict(error=True, black=None, silence=None, mostly_black=None), None, 0.0, 0.0)
        near, plain = measured['mostly_black'], measured.get('one_colour', [])
        # 整幅黑、大部分是黑的、静音各量各的：哪一样没量成就照说，量成的照报
        gone = ['黑屏、静音和响度'] if measured.get('error') else [what for what, key in (('整幅黑屏', 'black'), ('长静音', 'silence')) if measured[key] is None]
        mine = [fill('J1_0', 成片=name, 哪样=what) for what in gone]
        lost += mine
        notes += [dict(label=fill('OK_label', 成片=name), value=x) for x in [*mine, *(TEXT[k] for k, got in (('J1_2', near), ('J1_6', plain)) if got is None and hit)]]
        found, shown, count, look = judge_measured(measured, name, black_min, silence_min, doc, lo, hi)
        asked = [dict(label=fill('J1_3', 秒起=sec(x['from']), 秒止=sec(x['to'])), value=TEXT[k]) for k, got in (('J1_4', near), ('J1_5', plain)) for x in got or []]
        look = asked + look
        tag = [dict(e, label=f'{name} {e["label"]}') for e in shown + look] if len(films) > 1 else shown + look   # 几条片子一起查，每条证据带上片名
        problems += found
        bad += tag[:len(shown)]
        looks += tag[len(shown):]
        if not found and not gone and len(look) == len(asked):   # 整幅黑里有要请人看的，就不说都是有内容的黑场
            fine.append(dict(label=fill('OK_label', 成片=name), value=fill('J1_1' if near is None or near else 'J9', 个数=count)))
    if not looked:
        return dict(passed=True, skipped=TEXT['J1'], problems=[], evidence=[])
    evidence = bad + fine + notes + looks   # 页面只列前几条：打回的排最前，请人看一眼的排最后
    if lost and not problems:   # 没量成的不能算通过，也不是成员的错
        return dict(passed=True, skipped=''.join(lost), problems=[], evidence=evidence[:MAX_ITEMS])
    return finish(problems, evidence)


# ---------------------------------------------------------------- 共用

def flag(args, name, default):
    if name in args:
        i = args.index(name)
        try:
            value = float(args[i + 1])
            if math.isfinite(value) and value >= 0:
                return value
        except (IndexError, ValueError):
            pass
        sys.exit(f'这条检查的数值写错了（{name} 后面要跟一个不小于 0 的数），改好说明文件里的写法再打开。')
    return default


def skipped(total, readings):
    return readings.result([], [], skip=TEXT['D2'] if total else TEXT['D1'])


def finish(problems, evidence):
    return dict(passed=not problems, problems=problems[:MAX_ITEMS], evidence=evidence[:MAX_ITEMS])


CHECKS = {'闪帧': check_flash, '重复': check_repeat, '过短': check_short, '空档': check_gap, '咔哒': check_click, '字幕位置': check_subplace,
          '字幕时长': check_subtime, '素材': check_media, '出片后': check_after}


def main():
    args = sys.argv[1:]
    if not args or args[0] not in CHECKS:
        sys.exit('这条检查的说明文件写错了：要写查哪一样（闪帧、重复、过短、空档、咔哒、字幕位置、字幕时长、素材、出片后）。')
    given, out = ff.start()
    result = CHECKS[args[0]](given, out, args[1:])
    with open(os.path.join(out, 'result.json'), 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
