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
    'F8': '查了 【个数】 个出声的片段，剪开的地方都不会咔哒。',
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


def timeline_for(film, work):
    """(时间线, 集名) 或 None。"""
    work = os.path.abspath(work)
    rel = os.path.relpath(os.path.abspath(film), work).replace(os.sep, '/')
    stem = os.path.splitext(os.path.basename(film))[0]
    hits = []
    for result in glob.glob(os.path.join(work, '.creator', 'scratch', 'cut', '*', 'result.json')):
        done = read_json(result)
        if done and done.get('ok') and str(done.get('file', '')).replace('\\', '/') == rel:
            doc = read_json(os.path.join(os.path.dirname(result), 'timeline.json'))
            req = read_json(os.path.join(os.path.dirname(result), 'request.json')) or {}
            if timeline_ok(doc):
                fallback = os.path.splitext(os.path.basename(str(req.get('file') or '')))[0] or stem
                hits.append((os.path.getmtime(result), doc, episode_name(doc, fallback)))
    if hits:
        _, doc, name = max(hits, key=lambda h: h[0])
        return doc, name
    box = os.path.join(work, '时间线', '备份')
    for path in sorted(glob.glob(os.path.join(box, '*.json'))):
        base = os.path.basename(path)
        if base.endswith(f'_成片_{stem}.json'):
            doc = read_json(path)
            if timeline_ok(doc):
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
    """[(成片, 时间线, 集名)]：每一集只留这次交的最新一版。另外回 (这次交的成片个数, 认不出时间线的个数, 说明)。"""
    work = given['work']
    films = [f for f in given.get('files') or [] if f.lower().endswith(FILM_EXT) and os.path.isfile(f) and not ff.in_draft(f, work)]
    found, strangers = {}, 0
    for film in films:
        hit = timeline_for(film, work)
        if hit is None:
            strangers += 1
            continue
        doc, name = hit
        found.setdefault(name, []).append((os.path.getmtime(film), film, doc))
    picked, notes = [], []
    for name, versions in found.items():
        versions.sort(key=lambda v: v[0])
        _, film, doc = versions[-1]
        picked.append((film, doc, name))
        if len(versions) > 1:
            notes.append(dict(label=os.path.basename(film), text=fill('D3', 个数=len(versions), 成片=os.path.basename(film))))
    return picked, len(films), strangers, notes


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
            rows += scene_scores(group[0]['path'], lo, hi - lo, info)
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
    picked, total, strangers, notes = pick_films(given)
    if not picked:
        return skipped(total, strangers)
    problems, evidence, checked = [], [], 0
    for film, doc, _name in picked:
        film_name, film_rate = os.path.basename(film), fps_of(doc)
        clips = [c for c in picture_clips(doc, given['work']) if not c['still']]
        infos, missing, edges = {}, [], set()
        for clip in clips:
            if clip['media'] not in infos:
                infos[clip['media']] = source_info(clip['path']) if os.path.isfile(clip['path']) else None
                if infos[clip['media']] is None:
                    missing.append(clip['media'])
        scores = media_scores([c for c in clips if infos.get(c['media'])], infos, edge)
        for clip in clips:
            info = infos[clip['media']]
            if info is None:
                continue
            rate = info[0]
            edges.update({round(clip['start'], 2), round(clip['start'] + clip['dur'], 2)})
            rows = [r for r in scores[clip['media']] if clip['a'] - 4 / rate <= r[0] <= clip['b'] + 4 / rate]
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
        checked += len(edges)
        for media in dict.fromkeys(missing):
            evidence.append(dict(label=os.path.basename(media), text=fill('A9', 素材=os.path.basename(media))))
        if not problems:
            evidence.insert(0, dict(label=fill('A8_label', 成片=film_name), value=fill('A8', 个数=len(edges))))
    return finish(problems, notes + evidence)


# ---------------------------------------------------------------- 重复和过短

def check_repeat(given, out, args):
    tolerance = flag(args, '--overlap', 0.2)
    picked, total, strangers, notes = pick_films(given)
    if not picked:
        return skipped(total, strangers)
    problems, evidence = [], []
    for film, doc, _name in picked:
        film_name, frame = os.path.basename(film), 1 / fps_of(doc)
        shots = merged_shots([c for c in picture_clips(doc, given['work']) if not c['still']], frame)
        found = 0
        for i, one in enumerate(shots):
            for two in shots[i + 1:]:
                if one['media'] != two['media']:
                    continue
                lo, hi = max(one['a'], two['a']), min(one['b'], two['b'])
                if hi - lo <= tolerance:
                    continue
                if min(one['start'] + one['dur'], two['start'] + two['dur']) - max(one['start'], two['start']) > frame:
                    continue   # 同一时刻叠着放的（比如垫在下面做虚化底的那份）不算重播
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
    return finish(problems, notes + evidence)


def check_short(given, out, args):
    shortest = flag(args, '--min', 0.5)
    picked, total, strangers, notes = pick_films(given)
    if not picked:
        return skipped(total, strangers)
    problems, evidence = [], []
    for film, doc, _name in picked:
        film_name, frame = os.path.basename(film), 1 / fps_of(doc)
        shots = merged_shots(picture_clips(doc, given['work']), frame)
        short = [s for s in shots if s['dur'] < shortest - frame / 2]
        for shot in short:
            name = os.path.basename(shot['media'])
            problems.append(fill('C3', 成片=film_name, 秒=sec(shot['start']), 长度=sec(shot['dur']), 下限=sec(shortest), 素材=name))
            evidence.append(dict(label=fill('C4', 秒=sec(shot['start']), 素材=name), value=fill('C5', 长度=sec(shot['dur']), 下限=sec(shortest)),
                                 measured=(f'片段 {"、".join(shot["ids"])}：时间线 {shot["start"]:.3f} 秒起 {shot["dur"]:.3f} 秒'
                                           f'（{int(round(shot["dur"] / frame))} 帧），下限 {shortest:g} 秒；改法：cut trim 拉长、cut rm 删掉，或和前后合并')[:200]))
        if not short:
            evidence.insert(0, dict(label=fill('C6_label', 成片=film_name), value=fill('C6', 个数=len(shots), 下限=sec(shortest))))
    return finish(problems, notes + evidence)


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
    return max([num(c.get('start')) + num(c.get('duration')) for _, _, c in live_clips(doc, ('video', 'audio', 'text'))] or [0.0])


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

def edge_level(path, t, head):
    """素材里 t 秒这个头（head）或尾边上 EDGE_SAMPLES 秒里最大的声音（0 到 1）。读不出来回 None。"""
    t0 = max(0.0, t if head else t - EDGE_SAMPLES)
    try:
        done = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-v', 'error', '-ss', f'{t0:.5f}', '-t', f'{EDGE_SAMPLES:.5f}', '-i', path,
                               '-vn', '-ac', '1', '-ar', '48000', '-f', 'f32le', '-'], capture_output=True, stdin=subprocess.DEVNULL, creationflags=ff.HIDE, timeout=60)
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
    end, problems, evidence, probes, unread = timeline_end(doc), [], [], 0, 0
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
            if peak is None:
                unread += 1
                continue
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
    return problems, evidence, None if unread and not probes else len(clips)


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


def wrap_lines(text, px, room):
    """照 shell/cut/text.js 的 wrap 断行：中文一个字一断，英文按词断（词和后面的空格一起走），原文里的换行照留。room 是一行最宽多少像素。"""
    width = lambda t: sum(glyph_width(c) for c in t) * px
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
    lines = wrap_lines(clip.get('text') or '', px, (num(clip.get('line_width'), 0.82) or 0.82) * width)
    half = len(lines) * px * 1.25 * (num(clip.get('scale'), 1.0) or 1.0) / 2 + (px * 0.15 if num(clip.get('bg_alpha')) > 0 else 0)
    centre = height / 2 - num(clip.get('y')) * height / 2
    return len(lines), (centre - half) / height, (centre + half) / height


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
        count, top, bottom = text_box(doc, clip)
        label = clip['text'].strip().replace('\n', ' ')[:12]
        start = num(clip.get('start'))
        reason = fill('G11', 行数=count, 最多=most) if count > most else fill('G12') if top < safe or bottom > 1 - safe else None
        if reason:
            problems.append(fill('G3', 成片=name, 秒=sec(start), 字=label, 原因=reason))
            evidence.append(dict(label=fill('G4', 秒=sec(start), 字=label), value=fill('G5b', 原因=reason),
                                 measured=(f'片段 {clip.get("id")}（{where(track, i)}）折成 {count} 行，估计占画面高度的 {top * 100:.0f}% 到 {bottom * 100:.0f}%（安全区 {safe * 100:.0f}% 到 {(1 - safe) * 100:.0f}%），'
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
    for i, track, clip in live_clips(doc, ('video', 'audio')):
        media = clip.get('media')
        if isinstance(media, str) and media:
            seen.setdefault(media.replace('\\', '/'), []).append((i, track, clip))
    for media, users in seen.items():
        path = media_path(work, media)
        size = os.path.getsize(path) if os.path.isfile(path) else None
        if size:
            continue
        base = os.path.basename(media)
        first = min(num(c.get('start')) for _, _, c in users)
        why = fill('I6_empty') if size == 0 else fill('I6_gone')
        problems.append(fill('I3', 成片=name, 素材=base, 秒=sec(first), 个数=len(users), 原因=why))
        evidence.append(dict(label=fill('I4', 素材=base), value=fill('I5', 原因=why, 秒=sec(first)),
                             measured=(f'{media}（{"空文件" if size == 0 else "不存在"}）被 {len(users)} 个片段用：' + '、'.join(str(c.get('id')) for _, _, c in users[:6]) +
                                       '；改法：把素材放回原来的位置，或 cut set 集名 片段 media=别的素材，或 cut rm 删掉这些片段')[:200]))
    return problems, evidence, len(seen)


# ---- 出片以后量到的黑屏、长静音（cut export 出完片自己量，写在这件活草稿区的 result.json 的 measured 里）

def export_result_for(film, work):
    work = os.path.abspath(work)
    rel = os.path.relpath(os.path.abspath(film), work).replace(os.sep, '/')
    hits = []
    for path in glob.glob(os.path.join(work, '.creator', 'scratch', 'cut', '*', 'result.json')):
        done = read_json(path)
        if done and done.get('ok') and str(done.get('file', '')).replace('\\', '/') == rel:
            hits.append((os.path.getmtime(path), done))
    return max(hits, key=lambda h: h[0])[1] if hits else None


EDGE_FADE = 1.0   # 离成片开头、结尾这么近（秒）的黑，当成淡入淡出的黑，不算


def deliberate_black(doc, a, b):
    """时间线上 a 到 b 秒这一段，有内容但画面是黑的，是不是故意的：压着字卡或纯色块（黑底字卡），贴着成片开头结尾（淡入淡出），或者在闪黑转场上。"""
    if a < EDGE_FADE or b > timeline_end(doc) - EDGE_FADE:
        return True
    covered = 0.0
    for _, _, c in live_clips(doc, ('video', 'text')):
        start, stop = num(c.get('start')), num(c.get('start')) + num(c.get('duration'))
        trans = c.get('transition') if isinstance(c.get('transition'), dict) else None
        if trans and trans.get('kind') == 'black' and stop - num(trans.get('duration')) <= b and stop + num(trans.get('duration')) >= a:
            return True
        if (c.get('solid') or (isinstance(c.get('text'), str) and c['text'].strip())) and min(stop, b) > max(start, a):
            covered = max(covered, min(stop, b) - max(start, a))
    return covered >= 0.5 * (b - a)


def judge_measured(measured, name, black_min, silence_min, doc=None):
    """出片后量到的数 → (没过的原因, 证据, 量了几段)。时间线上是空的（empty，mixed 里空的那几截）算没留意的；有内容的静音（口播停着）不算；
    有内容的黑屏（素材这里本来就是黑的）也算，除非压着字卡或纯色块、贴着开头结尾、在闪黑转场上（给了时间线才看）。"""
    problems, evidence, found = [], [], 0
    quiet = measured.get('silence') or []
    if (measured.get('loudness') or {}).get('silent') and quiet and all(isinstance(x, dict) and x.get('timeline') == 'empty' for x in quiet):
        quiet = []   # 时间线上一个出声的片段都没有：做成无声的（白模预演小片这类），不算没留意的静音
    for kind, items, least in (('black', measured.get('black') or [], black_min), ('silence', quiet, silence_min)):
        for x in items:
            if not isinstance(x, dict):
                continue
            found += 1
            spans = [[num(x.get('from')), num(x.get('to'))]] if x.get('timeline') == 'empty' else [p for p in (x.get('empty') or []) if isinstance(p, list) and len(p) == 2]
            if x.get('timeline') == 'content':
                a, b = num(x.get('from')), num(x.get('to'))
                if kind == 'black' and doc is not None and b - a >= least - 1e-6 and not deliberate_black(doc, a, b):
                    problems.append(fill('J3b', 成片=name, 秒起=sec(a), 秒止=sec(b), 长度=sec(b - a)))
                    evidence.append(dict(label=fill('J5', 秒起=sec(a), 秒止=sec(b)), value=fill('J7b', 长度=sec(b - a)),
                                         measured=(f'出片后量到成片 {a:.3f} 到 {b:.3f} 秒黑屏，时间线上这一段有画面片段、没有字卡和纯色块，'
                                                   f'不在开头结尾 {EDGE_FADE:g} 秒内、也不在闪黑转场上；改法：看这一段用的素材入点和不透明度，换一段画面')[:200]))
                continue
            for a, b in spans:
                a, b = num(a), num(b)
                if b - a < least - 1e-6:
                    continue
                problems.append(fill('J3' if kind == 'black' else 'J4', 成片=name, 秒起=sec(a), 秒止=sec(b), 长度=sec(b - a)))
                evidence.append(dict(label=fill('J5' if kind == 'black' else 'J6', 秒起=sec(a), 秒止=sec(b)),
                                     value=fill('J7' if kind == 'black' else 'J8', 长度=sec(b - a)),
                                     measured=(f'出片后量到成片 {num(x.get("from")):.3f} 到 {num(x.get("to")):.3f} 秒{"黑屏" if kind == "black" else "静音"}，其中时间线上空的是 {a:.3f} 到 {b:.3f} 秒；'
                                               f'改法：{"补画面或把后面的片段往前挪" if kind == "black" else "补口播、原声或配乐，本来就要停就在交付检查页放行"}，再重新出片')[:200]))
    return problems, evidence, found


# ---------------------------------------------------------------- 每条检查：对着每一集的时间线跑一个 scan

def over_timelines(scan, ok_key, given, args):
    picked, total, strangers, notes = pick_films(given)
    if not picked:
        return skipped(total, strangers)
    problems, evidence = [], []
    for film, doc, _name in picked:
        film_name = os.path.basename(film)
        found, shown, counted = scan(doc, given['work'], args, film_name)
        problems += found
        evidence += shown
        if not found and counted is not None:   # 一个都没法量（素材不在）时不说「都没问题」，只留没量的说明
            evidence.insert(0, dict(label=fill('OK_label', 成片=film_name), value=fill(ok_key, 个数=counted)))
    return finish(problems, notes + evidence)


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
    problems, evidence, looked = [], [], 0
    for film in films:
        done = export_result_for(film, given['work'])
        measured = done.get('measured') if done else None
        if not isinstance(measured, dict) or measured.get('error'):
            continue
        looked += 1
        hit = timeline_for(film, given['work'])
        found, shown, count = judge_measured(measured, os.path.basename(film), black_min, silence_min, hit[0] if hit else None)
        problems += found
        evidence += shown
        if not found:
            evidence.insert(0, dict(label=fill('OK_label', 成片=os.path.basename(film)), value=fill('J9', 个数=count)))
    if not looked:
        return dict(passed=True, skipped=TEXT['J1'], problems=[], evidence=[])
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


def skipped(total, strangers):
    return dict(passed=True, skipped=TEXT['D2'] if total and strangers == total else TEXT['D1'], problems=[], evidence=[])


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
