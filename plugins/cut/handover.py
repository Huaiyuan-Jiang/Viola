"""交片前核对（core/desk/job.py 在成员交片的那一轮结束时起它，从 stdin 读、往 stdout 写）。

Before a film reaches the user: what the user's own words asked of it, what the answer says of it, and what cut's own look at it found
(proof.py writes proof.json beside each export) - set against the film as it is. Each mismatch is one sentence for the member:
which film, which seconds, what is wrong, what to do. job.py sends it back once; a stretch the answer names by its seconds counts as told.

What is held against the film itself, since a reviewer can miss it:
- what the user asked for: the length, the sound, the subtitles, corner logos taken away;
- the film's length as the answer gives it;
- a retake left in near the start (proof.json, kind retake).
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HANDOVER_LABEL = '成片与导出核对'

if __name__ == '__main__' and not __package__:
    # 核心用文件名启动交片脚本，按软件自带的插件目录定位本包。
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = Path(__file__).resolve().parent.name

from . import audible, delivery_facts, reply_files, under_voice

DRAFT_FILES = 8
from .grouping import group as combine
from .delivery_facts import AddedCheck, NeedsEvidence, SureCheck

chars = delivery_facts.chars

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
FILMS = ('.mp4', '.mov', '.mkv', '.webm', '.m4v')
WAIT_S = 150   # cut's look at the film in the background (listening for retakes) may still be going when the answer comes: wait this long at most

N = r'(\d+(?:\.\d+)?)'
UNIT = r'(秒钟|秒|分钟|分)'
SPAN = re.compile(rf'(?:{N}\s*分\s*{N}\s*秒|{N}\s*{UNIT})')   # 1 分 30 秒, 90 秒, 2 分钟
RANGE = re.compile(rf'{N}\s*{UNIT}?\s*(?:到|至|-|~|～|—|–)\s*{N}\s*{UNIT}')
WHOLE = re.compile(r'总长|总时长|时长|全片|整片|成片|视频|片子|短片|长度|片长|控制在|剪成|做成|剪到|压到|压缩到|不超过|不要超过|别超过|最多|最长')
NOT_WHOLE = re.compile(r'[每第从前后]|开头|结尾|片头|片尾')
UPTO_BEFORE = re.compile(r'(?:不超过|不要超过|别超过|最多|最长|控制在)\s*$')
UPTO_AFTER = re.compile(r'^\s*(?:以内|之内|内|以下)')
ABOUT_AFTER = re.compile(r'^\s*(?:左右|上下|的?(?:短视频|视频|成片|片子|竖屏|横屏|版))')
SOUNDS = {'人声': r'人声|口播|旁白|解说|配音|讲话|说话声', '原声': r'原声|现场声|同期声|原片(?:的)?声音?', '配乐': r'配乐|背景音乐|BGM|音乐', '音效': r'音效'}
DROP, KEEP = r'不要|去掉|去除|删掉|删除|拿掉|别要|别留|不留|不加|消掉|静音|无', r'保留|留着|留下|要留|只留|只要|带上|加上|保持'
WHOLE_SILENT = re.compile(r'(?:整片|全片|成片)?无声(?:无字幕)?(?:的)?(?=[^，。；\n]{0,12}(?:成片|视频|片子|参考片|版))|全静音|(?:整片|全片)静音|'
                          r'不要(?:任何)?\s*(?:音轨|声音)(?![^，。；\n]{0,2}[里中])|去掉(?:所有|全部)(?:的)?声音|没有声音的(?:成片|视频|片子)')


def sound_wish(task):
    """用户原话里对声音的要求，分开记：{'人声'|'原声'|'配乐'|'音效': '保留'|'去掉'|None, '整片无声': bool}。
    靠一个词就判整片无声会把「不要配乐，保留人声」当成要无声，所以整片无声只认明说的（无声的成片、全静音、
    不要任何音轨），并且哪样声音被说了保留就不算。说法没认出来的记 None，交片时不核。"""
    out = {}
    for name, words in SOUNDS.items():
        drop = re.search(rf'(?:{DROP})[^，。；\n]{{0,4}}?(?:{words})|(?:{words})[^，。；\n]{{0,3}}?(?:不要|去掉|去除|删掉|拿掉|静音)', task or '', re.I)
        keep = re.search(rf'(?:{KEEP})[^，。；\n]{{0,4}}?(?:{words})|(?:{words})[^，。；\n]{{0,3}}?(?:保留|留着|留下)', task or '', re.I)
        out[name] = '保留' if keep and not (drop and drop.start() > keep.start()) else '去掉' if drop else None
    out['整片无声'] = bool(WHOLE_SILENT.search(task or '')) and '保留' not in out.values()
    return out
NO_TEXT = re.compile(r'(?:无|不要|不加|别加|不用|去掉|不能有)\s*(?:任何)?\s*(?:字幕|文字|出处)|不要.{0,6}出字')   # 「画面里没有字幕」是在说画面，不是要求
BARE_TOO = re.compile(r'无字幕的?(?:版|一版|版本)|(?:另|再|加|多|还)(?:要|出|做)?.{0,8}(?:无|不带|没有)字幕')   # 另出一版无字幕的：带字幕的那版照常有字
BARE_NAME = re.compile(r'无字幕|不带字幕|纯净|nosub|no_sub|clean', re.I)
NO_MARK = re.compile(r'(?:去|去掉|去除|裁|裁掉|裁切|不要|别|删|遮|抹).{0,8}(?:台标|水印|角标|logo|LOGO|台徽)|(?:台标|水印|角标|logo|LOGO|台徽).{0,8}(?:去|裁|遮|删|不要|抹)')
REVIEW = re.compile(r'审片|审核|核对|review|check|verif', re.I)   # 和 proof.py 认审片员同一条
INNER = re.compile(r'必须改\s*[0０零]\s*[条处项]|[0０零]\s*[条处项]\s*必须改|能交[，,]\s*必须改')
KEYWORDS = {'still': re.compile(r'静止|不动|没有?推拉|幻灯片|static', re.I), 'echo': re.compile(r'重复|同一句|两遍|字卡和字幕|字幕和字卡', re.I),
            'boxed': re.compile(r'(?:有意|故意|特意|专门).{0,12}(?:框|标注|标红|红圈)|(?:框|标注|标注图|红框).{0,16}(?:有意|故意|特意|提前|预告|先出|意译|译文|不是此刻|和口播不同)', re.I)}   # 回话里照实说过这一样就不再退回
THINGS = r'配乐|背景音乐|BGM|音乐|水印|台标|角标|字幕|噪音|杂音|底噪|回声|人声'
NOT_DONE = re.compile(rf'(?:没能|未能|没有能|无法|没办法|做不到|去不掉|没去掉|去除不了|去不了)[^，。；\n]{{0,8}}?({THINGS})|({THINGS})[^，。；\n]{{0,4}}?(?:没能|未能|没有|无法)?(?:去掉|去除|去干净)不了|({THINGS})还在', re.I)   # 「配乐没能去掉」


def named_done(film, reply):
    """回话认了没去掉的东西，成片名字里却写着去掉了（回话说某样没能去掉，成片却叫 X_去配乐_v2.mp4 这样）。"""
    said = {next(g for g in m.groups() if g).upper() for m in NOT_DONE.finditer(reply or '')}
    hit = [t for t in said if re.search(rf'(?:去|无|除|删|消)\s*_?{re.escape(t)}', film.stem, re.I)]
    return [f'{film.name} 名字里写着去掉了{hit[0]}，回话却说{hit[0]}还在，用户在文件夹里看名字会以为做好了。名字照实改（比如去掉「去{hit[0]}」这几个字），'
            '回话和交付记录里的名字一起改。'] if hit else []


NAMED_LENGTH = re.compile(r'(?<![\d.])(\d{1,4})\s*(?:秒|s(?![a-z]))', re.I)   # 「片名60秒_v1.mp4」 may run longer than that: a number in a name is no length
CLAIM_BEFORE = re.compile(r'(?:(?:时长|总长|全长|片长|长度|一共|总共|篇幅|全片|整片)[^，。；\n]{0,12}|(?:成片|视频|片子|短片)[^，。；\n]{0,30}(?:约|大约|大概|长|共|总长)|(?:^|[，,：:])\s*长)[\s*：:]*$')   # 只认明说整条片子多长的；光一个「成片」后面跟的多是片里的位置（成片 0 分 52 秒：这里…）
LONG_AFTER = re.compile(r'^\s*(?:长|的长度)(?![^，。；\n]{0,6}(?:的|那|处))')   # 「成片 57 秒长」   # 成片 X_v5.mp4 约 2 分 40 秒；「在成片 1 分 03 秒」是位置，不是长度
AT_PLACE = re.compile(r'\s*(?:[，,、]\s*)?[「“"『]|\s*(?:的(?!成片|片子|视频|竖屏|横屏|长度)|处|时|那里|那儿|起|开始|前后|左右的|到|至|～|~|—|-\s*\d)')   # 片里的位置被当成了片长
IN_NAME = re.compile(r'[^\s，。；、（）()「」]*\.(?:mp4|mov|mkv|webm|m4v|srt|png|jpe?g|json|md)\b', re.I)
NOT_CLAIM = re.compile(r'原|录音|素材|源|剪掉|删|从|第|每|前|后|段|句|镜|在|到|于|处|提前|晚了|早了')
CLAIM_EN = re.compile(r'(\d+)\s*min(?:ute)?s?\s*(?:and\s*)?(\d+)\s*sec(?:ond)?s?\s*long|(\d+):(\d\d)\s*long|(\d+(?:\.\d+)?)\s*sec(?:ond)?s?\s*long', re.I)


def seconds(m):
    """A SPAN match as seconds."""
    if m.group(1) is not None:
        return float(m.group(1)) * 60 + float(m.group(2))
    value, unit = float(m.group(3)), m.group(4)
    return value * 60 if unit.startswith('分') else value


def asked_lengths(task):
    """[(lo, hi, words)]: how long the user said the film should be. Only a length said of the whole film (片子剪成 70 到 80 秒, 60 秒以内,
    做成 1 分钟左右的视频); a time of one part (每句, 第 30 秒, 开头 5 秒) is not that."""
    out = []
    for sentence in re.split(r'[。；;！!？?\n]', task or ''):
        taken = []
        for m in RANGE.finditer(sentence):
            before = sentence[max(0, m.start() - 8):m.start()]
            if not WHOLE.search(before) or NOT_WHOLE.search(before[-3:]):
                continue
            unit = m.group(4)
            k = 60 if unit.startswith('分') else 1
            lo, hi = float(m.group(1)) * (60 if (m.group(2) or unit).startswith('分') else 1), float(m.group(3)) * k
            if 0 < lo <= hi:
                out.append((lo - 1, hi + 1, m.group(0)))
                taken.append(m.span())
        for m in SPAN.finditer(sentence):
            if any(a <= m.start() < b for a, b in taken):
                continue
            before, after = sentence[max(0, m.start() - 8):m.start()], sentence[m.end():m.end() + 8]
            if NOT_WHOLE.search(before[-3:]):
                continue
            s = seconds(m)
            if s <= 0:
                continue
            if re.match(r'^\s*(?:左右|上下)', after) and WHOLE.search(before + after) or ABOUT_AFTER.search(after) and re.match(r'^\s*的?(?:短视频|视频|成片|片子)', after):
                out.append((s * 0.85, s * 1.15, (before[-4:] + m.group(0) + after[:2]).strip()))   # 控制在 1 分钟左右: about, not at most
            elif UPTO_BEFORE.search(before) or (UPTO_AFTER.search(after) and WHOLE.search(before + after)):
                out.append((0, s + 0.5, (before[-6:] + m.group(0) + after[:2]).strip()))
            elif re.search(r'(?:约|大约|大概)\s*$', before) and WHOLE.search(before):
                out.append((s * 0.85, s * 1.15, (before[-4:] + m.group(0)).strip()))
    return out


def claimed_lengths(reply):
    """[(seconds, words)]: how long the answer says the film is (成片约 2 分 12 秒, 时长 1:21, 1 minute 21 seconds long)."""
    out = []
    for m in re.finditer(rf'{SPAN.pattern}|(\d+):(\d\d)(?!\d)', reply or ''):
        before = (reply or '')[max(0, m.start() - 40):m.start()]
        after = (reply or '')[m.end():m.end() + 40]
        if re.match(r'\s*(?:和|及|与|、)\s*\d+(?:\.\d+)?\s*(?:分|秒|:)', after):
            continue  # 同一行的并列时间点，例如成片某秒和某秒出现了同一张卡。
        said = CLAIM_BEFORE.search(before) or re.search(r'(?:成片|视频|片子|短片)[^，。；\n]{0,30}$', before) and LONG_AFTER.match(after)
        if not said or NOT_CLAIM.search(before[-6:]) or IN_NAME.match(after) or AT_PLACE.match(after):   # 「片名60秒_v1.mp4」是名字；「成片 0 分 38 秒，「字卡」和……」是片里的位置，都不是说时长
            continue
        s = float(m.group(5)) * 60 + float(m.group(6)) if m.group(5) is not None else seconds(m)
        if s >= 3:
            out.append((s, m.group(0)))
    for m in CLAIM_EN.finditer(reply or ''):
        if re.search(r'original|source|recording|raw', (reply or '')[max(0, m.start() - 30):m.start()], re.I):
            continue
        s = (float(m.group(1)) * 60 + float(m.group(2)) if m.group(1) else float(m.group(3)) * 60 + float(m.group(4)) if m.group(3) else float(m.group(5)))
        out.append((s, m.group(0)))
    return out


def times_said(reply):
    """Every second the answer names (第 13 秒, 0:13, 13 到 16 秒, 1 分 5 秒), for whether it told the user of a stretch."""
    out = [seconds(m) for m in SPAN.finditer(reply or '')]
    out += [float(a) * 60 + float(b) for a, b in re.findall(r'(?<!\d)(\d{1,2}):(\d\d)(?!\d)', reply or '')]
    out += [float(x) for x in re.findall(r'(\d+(?:\.\d+)?)\s*(?:到|至|-|~|～)\s*\d+(?:\.\d+)?\s*秒', reply or '')]
    return out


def length(path):
    exe = shutil.which('ffprobe')
    if not exe:
        return None, None
    try:
        done = subprocess.run([exe, '-v', 'error', '-show_entries', 'format=duration:stream=codec_type', '-of', 'json', str(path)], capture_output=True,
                              timeout=60, creationflags=HIDE, stdin=subprocess.DEVNULL)
        info = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')
        return float(info['format']['duration']), any(s.get('codec_type') == 'audio' for s in info.get('streams') or [])
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None, None


TALL = re.compile(r'竖屏|竖版|竖着|9\s*[:：比/]\s*16|1080\s*[x×*]\s*1920|720\s*[x×*]\s*1280')
WIDE = re.compile(r'横屏|横版|16\s*[:：比/]\s*9|1920\s*[x×*]\s*1080|1280\s*[x×*]\s*720')
FULL_HD = re.compile(r'1080\s*[pP]|1080\s*[x×*]\s*1920|1920\s*[x×*]\s*1080')
SIXTY = re.compile(r'1080\s*[pP]\s*60|60\s*(?:帧|fps|FPS|p\b)')
SMALL_COPY = re.compile(r'预览|小样|480\s*[pP]|720\s*[pP]|preview|_\d{3,4}x\d{3,4}', re.I)   # 用户要的小一号、预览版不按正片的规格查


def shape(path):
    """(宽, 高, 每秒几帧)；量不出回 None。"""
    exe = shutil.which('ffprobe')
    if not exe:
        return None
    try:
        done = subprocess.run([exe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height,avg_frame_rate', '-of', 'json', str(path)],
                              capture_output=True, timeout=60, creationflags=HIDE, stdin=subprocess.DEVNULL)
        v = json.loads(done.stdout.decode('utf-8', 'replace') or '{}')['streams'][0]
        a, _, b = str(v.get('avg_frame_rate') or '0/1').partition('/')
        return int(v['width']), int(v['height']), float(a) / float(b or 1) if float(b or 1) else 0.0
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError, ZeroDivisionError):
        return None


def wrong_shape(film, task):
    """用户原话里写明的画幅、清晰度、帧率（竖屏、16:9、1080p、60 帧），正片不合的说一句；预览、小一号的不查。两种画幅都提到的不查画幅。"""
    tall, wide = bool(TALL.search(task or '')), bool(WIDE.search(task or ''))
    want = tall != wide or FULL_HD.search(task or '') or SIXTY.search(task or '')
    if not want or SMALL_COPY.search(film.stem) or not (got := shape(film)):
        return []
    w, h, fps = got
    out = []
    if tall and not wide and w >= h:
        out.append(f'{film.name} 是 {w}×{h} 横着的，用户要竖屏。用 cut export 集名 --frame 1080x1920 出竖屏这一版。')
    if wide and not tall and h > w:
        out.append(f'{film.name} 是 {w}×{h} 竖着的，用户要横屏。用 cut export 集名 --frame 1920x1080 出横屏这一版。')
    if FULL_HD.search(task or '') and min(w, h) < 1080:
        out.append(f'{film.name} 是 {w}×{h}，用户要 1080p。去掉 --height 或写 --height 1080 再出一版。')
    sixty = SIXTY.search(task or '')
    if sixty and '或' not in (task or '')[max(0, sixty.start() - 12):sixty.end() + 12] and 0 < fps < 59:   # 「30fps 或 60fps」两样都行
        out.append(f'{film.name} 每秒 {short(fps)} 帧，用户要 60 帧。加 --fps 60 再出一版。')
    return out


def short(v):
    return f'{v:.1f}'.rstrip('0').rstrip('.')


def clock(s):
    return f'{int(s // 60)} 分 {short(s % 60)} 秒（{short(s)} 秒）' if s >= 60 else f'{short(s)} 秒'


def handed(work, started, reply):
    """Films this job put in 导出/ and its answer names, newest version only as the answer names them (as job.unlogged finds them)."""
    folder = Path(work) / '导出'
    try:
        return [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in FILMS and p.name in (reply or '') and p.stat().st_mtime >= started - 1
                and p.resolve().is_relative_to(Path(work).resolve())]
    except OSError:
        return []


def proof_of(work, scratch, film, wait_s):
    """cut's own look at this film (proof.json in the export's box, the newest naming it), waited for while it is still listening."""
    rel = film.relative_to(Path(work)).as_posix()
    boxes = Path(work) / scratch / 'cut'
    end = time.time() + wait_s
    while True:
        found = []
        # 先选同版的导出，再看它是否已有自查。不能因为新版还没自查就取旧版的报告。
        for box in boxes.glob('*') if boxes.is_dir() else []:
            if not box.absolute().is_relative_to(Path(work).absolute()):
                continue
            try:
                try:
                    d = delivery_facts.box_data(box, 'proof.json')
                except (OSError, ValueError, RecursionError):
                    d = {}
                proof = d if d.get('film') == rel else None
                try:
                    result = delivery_facts.box_data(box, 'result.json')
                    stamp = (box/'result.json').stat().st_mtime
                except FileNotFoundError:
                    result = {}
                    stamp = (box/'proof.json').stat().st_mtime
                if result.get('range') or result.get('file', rel if proof else None) != rel:
                    continue
                if stamp+1 >= film.stat().st_mtime:
                    found.append((stamp, box, proof))
            except (OSError, ValueError, RecursionError):
                continue
        if not found:
            return None, None
        _, box, d = max(found, key=lambda x: x[0])
        if not d:
            return box, None
        started = d.get('started')
        if d.get('state') == 'done' or time.time() >= end or type(started) not in (int, float) or not time.time() - WAIT_S * 2 <= started <= time.time() + WAIT_S:
            return box, d
        time.sleep(2)


def texts_in(box, captions_only=False):
    """The words on screen in the timeline this film was made from: [(start, text)]."""
    try:
        doc = delivery_facts.box_data(box, 'timeline.json')
    except (OSError, ValueError, RecursionError):
        return []
    out = []
    tracks = doc.get('tracks')
    if not isinstance(tracks, list):
        return []
    for t in tracks:
        if not isinstance(t, dict) or t.get('kind') != 'text' or t.get('hidden') is True or not isinstance(t.get('clips'), list):
            continue
        if t.get('visible') is False or (captions_only and not audible.SUB.search(str(t.get('name') or ''))):
            continue
        for c in t['clips']:
            if not isinstance(c, dict) or c.get('hidden') is True:
                continue
            text, opacity, start = c.get('text'), c.get('opacity'), c.get('start', 0)
            if not isinstance(text, str) or not text.strip() or type(start) not in (int, float) or not 0 <= start <= 1e6:
                continue
            if opacity is not None and (type(opacity) not in (int, float) or not .02 < opacity <= 1):
                continue
            out.append((float(start), text.strip() if captions_only else text.strip().replace('\n', ' ')))
    return sorted(out)


TALL_LOUD = (-15.5, -12.5)   # 竖屏短视频（发抖音这类）整体响度该在这里：出片默认拉到 -14


def loudness(box, film=None):
    """整体响度（LUFS）：出片时量到的；成片不是 cut 出的就自己量一遍声音；量不到回 None。"""
    try:
        loud = json.loads((box / 'result.json').read_text(encoding='utf-8')).get('measured', {}).get('loudness') or {} if box is not None else {}
    except (OSError, ValueError, AttributeError):
        loud = {}
    i = loud.get('i')
    if isinstance(i, (int, float)) or film is None or not shutil.which('ffmpeg'):
        return float(i) if isinstance(i, (int, float)) and not loud.get('silent') and i > -60 else None
    try:
        done = subprocess.run([shutil.which('ffmpeg'), '-v', 'info', '-nostdin', '-i', str(film), '-vn', '-af', 'ebur128=framelog=quiet', '-f', 'null', '-'],
                              capture_output=True, timeout=120, creationflags=HIDE, stdin=subprocess.DEVNULL)
        got = re.findall(r'I: *(-?\d+(?:\.\d+)?)\s*LUFS', done.stderr.decode('utf-8', 'replace'))
        return float(got[-1]) if got and float(got[-1]) > -60 else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def silent(box):
    try:
        loud = json.loads((box / 'result.json').read_text(encoding='utf-8')).get('measured', {}).get('loudness') or {}
    except (OSError, ValueError, AttributeError):
        return None
    return bool(loud.get('silent') or isinstance(loud.get('i'), (int, float)) and loud['i'] <= -60) if loud else None   # -91 dB 的空音轨会量成 i=-70、silent=False


LINE_MOST = re.compile(r'(?<!尽量)(?<!尽可能)(?<!大约)(?<!约)(?:每行|单行|一行)\s*(?:最多|不超过|不多于|不要超过|别超过|控制在)\s*(\d+)\s*个?字(?!以上)')
EACH_COUNT = re.compile(r'([\u4e00-\u9fffA-Za-z]{2,8}?)\s*[（(]?\s*各\s*(\d+)\s*(?:到|至|-|~|～)\s*(\d+)\s*个?字')
TEXTS = ('.srt', '.txt', '.md')


def subtitle_lines(work, started, films, scratch):
    """这一轮交的字幕：成片的 .srt（字幕/ 里和成片同名的，或旧版本软件写在成片旁边的同名的），和出这条成片那一版时间线上字幕轨的字。[(哪里, 第几秒或第几行, 那一行)]。"""
    out, seen = [], set()
    root = Path(work).resolve()
    loose = [f for top in ('导出', '交付') if (root / top).is_dir() for f in (root / top).rglob('*.srt')
             if f.stat().st_mtime >= started - 1 and f.resolve().is_relative_to(root)]   # 成片没在回话里点名、只交了字幕文件的也算
    for film in [*films, *loose]:
        srt = film if film.suffix.lower() == '.srt' else delivery_facts.subtitle_of(film)
        if srt in seen:
            continue
        seen.add(srt)
        if srt.is_file():
            for n, cue in enumerate(delivery_facts.cues(root, srt), 1):
                out += [(srt.name, f'第 {n} 条', x) for x in cue]
        elif (box := proof_of(work, scratch, film, 0)[0]) is not None:
            out += [(film.name, f'第 {short(t)} 秒', x.strip()) for t, text in texts_in(box, captions_only=True) for x in text.split('\n') if x.strip()]
    return out


def phrase_positions(task, match, label):
    """读出用户指定的行号，或从上一固定行和空行数推算。"""
    start = match.start()+match[1].rfind(label)
    before = task[max(0, start-100):start]
    digits = '零一二三四五六七八九十'
    def num(s):
        return int(s) if s.isdecimal() else digits.index(s)
    n = r'(\d{1,4}|[一二三四五六七八九十两])'
    before = before.replace('两', '二')
    m = re.search(r'第\s*'+n+r'\s*行?\s*([、和与到至-])\s*第?\s*'+n+r'\s*行[^。，\n]{0,10}$', before)
    if m:
        a, b = num(m[1]), num(m[3])
        return [a, b] if m[2] in '、和与' else list(range(a, b+1))
    m = re.search(r'第\s*'+n+r'\s*行[^。；\n]{0,50}?空\s*'+n+r'\s*行[，, ]*(?:写|放|接)?\s*'+n+r'\s*行\s*$', before)
    if m:
        first = num(m[1])+num(m[2])+1
        return list(range(first, first+num(m[3])))
    return []


def group(messages):
    # 同一句字幕可能同时命中旧行长限制和新增的说明核对。先分流，不能让提示搭车退回。
    if delivery_facts.TRACE is None or delivery_facts.TRACE.get('strict', True):
        return combine(messages)
    base = combine([s for s in messages if not isinstance(s, AddedCheck)])
    added = [s for s in messages if isinstance(s, AddedCheck) and s not in base]
    return base + list(dict.fromkeys(added))


def phrases(files, task, match, label):
    positions = phrase_positions(task, match, label)
    seen = []
    for f in files:
        lines = f.read_text(encoding='utf-8-sig', errors='replace').splitlines()
        delivery_facts.used(f)
        for i, line in enumerate(lines):
            head, sep, rest = line.partition('：') if '：' in line else line.partition(':')
            if sep and label in head and rest.strip():
                seen.extend((f.name, i+1, x.strip()) for x in re.split(r'[，,、/｜|；;]\s*', rest.strip(' *#')) if x.strip())
            elif line.strip(' #*：:') == label:
                for j in range(i+1, min(i+3, len(lines))):
                    if lines[j].strip() and not lines[j].startswith('#'):
                        seen.append((f.name, j+1, AddedCheck(lines[j].strip(' ·*-'))))
        if positions and not re.search('说明|报告|记录|清单', f.stem) and not any(s[0] == f.name for s in seen):
            if len(lines) >= max(positions) and all(n > 0 for n in positions):
                seen.extend((f.name, n, AddedCheck(lines[n-1].strip())) for n in positions)
    return seen, positions


def counted(work, started, films, scratch, task, reply):
    """用户原话里写死的字数（字幕每行不超过 N 字；封面短句各 A 到 B 字），照交的字逐个数。数从用户的话里读；「尽量、大约」的不算硬要求。
    读出了要求、却在交的东西里认不出是哪几句的，列出查过的位置，不能用回话代替交付件。"""
    out = []
    most = LINE_MOST.search(task or '')
    if most:
        n = int(most.group(1))
        lines = subtitle_lines(work, started, films, scratch)
        if delivery_facts.TRACE is not None and (lines or '字幕' in task):
            delivery_facts.TRACE['trigger'].append('用户指定字幕行长')
        over = [(where, at, line) for where, at, line in lines if chars(line) > n]
        if not lines and '字幕' in task:
            out.append(NeedsEvidence('subtitles_missing', '未核。用户指定每行字数，缺本版可读字幕，请核对同版字幕文件或时间线。'))
        if over:
            for where, at, line in over:
                out.append(f'用户要字幕每行不超过 {n} 字，超限的是：{where} {at}「{line}」{chars(line)} 字。在词和词之间断开、拆成两行或两条，再出一版。')
    root = Path(work).resolve()
    texts = [f for top in ('导出', '交付') if (root / top).is_dir() for f in (root / top).rglob('*')
             if f.is_file() and f.suffix.lower() in ('.txt', '.md') and f.stat().st_mtime >= started - 1 and f.resolve().is_relative_to(root)]
    for m in EACH_COUNT.finditer(task or ''):
        label, lo, hi = m.group(1)[-4:], int(m.group(2)), int(m.group(3))   # 如「封面短句各 A 到 B 字」：取最后几个字「封面短句」
        found, positions = phrases(texts, task, m, label)
        for name, n, raw in found:
            if not lo <= chars(raw) <= hi:
                issue = f'用户要{label}各 {lo} 到 {hi} 字，{name} 第 {n} 行「{raw}」{chars(raw)} 字。请把这一行改到规定字数后再交。'
                out.append(AddedCheck(issue) if isinstance(raw, AddedCheck) else issue)
        if not found:
            scope = '、'.join(f.name for f in texts) or '交付和导出目录里没有本轮的 TXT 或 Markdown'
            where = '和第 '+'、'.join(map(str, positions))+' 行' if positions else ''
            out.append(NeedsEvidence('phrases_missing', f'未核。查过{scope}中的「{label}」标签、同名标题{where}，未能定位。请补齐实际交稿并按要求放好短句再核。'))
    return out


def draft(args, ctx):
    """在交付前读回话草稿，不启动交片，不运行用户的检查程序。"""
    if len(args) != 1:
        return '用法是 check --reply 回话草稿.md，交付前逐行核对回话和点名的成片。', 1
    root = Path(ctx['work']).resolve()
    path = root/args[0]
    try:
        rel = path.resolve().relative_to(root)
        if (not path.is_file() or path.stat().st_nlink != 1 or path.stat().st_size > 1024*1024
                or rel.suffix.lower() not in ('.txt', '.md') or ':' in str(rel)
                or (rel.parts[0].lower() == '.creator' and rel.parts[1].lower() != 'scratch')):
            raise ValueError
        reply = path.read_text(encoding='utf-8-sig')
        if not reply.strip():
            raise ValueError
    except (OSError, UnicodeError, ValueError, RuntimeError):
        return '未核。请把草稿放在项目内，另存为不超过 1 MB 的 UTF-8 文本，再用 check --reply 回话草稿.md。', 1
    if not ctx.get('reply_tests'):
        return '未核。请在当前项目使用 check --reply 回话草稿.md。', 1
    foreign, jargon, musing, overclaimed, unlogged = ctx['reply_tests']
    gate = ctx.get('reply_gate') or {}
    films = handed(root, 0, reply)
    lengths, issues, black = {}, [], {}
    for film in films:
        lengths[film] = delivery_facts.probe_length(film, length)[0]
        if not lengths[film]:
            issues.append(f'未核。{film.name} 没读到片长，请核对实际文件。')
        box, _ = proof_of(root, ctx['scratch'], film, 0)
        try:
            result = delivery_facts.box_data(box, 'result.json') if box else {}
            black[film] = (result.get('measured') or {}).get('black')
        except (OSError, ValueError, RecursionError):
            black[film] = None
    # 已有实查必须属于刚才点名的文件，且此后没有再覆盖。
    if not films or any(f.relative_to(root).as_posix() not in (gate.get('looked') or [])
                        or f.stat().st_mtime > gate.get('t', 0) for f in films):
        gate = {}
    missing = unlogged(root, 0, reply) if films else []
    denied = overclaimed(gate, reply)
    found = reply_files.absent(root, reply)   # 和交片一样有上限；只走一遍项目
    absent, more = {raw: said for raw, said, _ in found[:DRAFT_FILES]}, max(0, len(found) - DRAFT_FILES)
    for number, line in enumerate(reply.splitlines(), 1):
        if not line.strip():
            continue
        wrong = []
        if foreign(line):
            wrong.append('请用用户的语言写，不提内部命令。')
        if musing(line):
            wrong.append('删去推敲过程，只交代结果。')
        if words := jargon(line):
            wrong.append('请换成用户能读懂的说法。涉及「'+'、'.join(words)+'」。')
        if INNER.search(line):
            wrong.append('请将审片内部用语改成对用户有用的结果。')
        for name in missing:
            if name in line:
                wrong.append(f'请把 {name} 记进导出/交付记录.md。')
        wrong.extend(absent.pop(name) for name in reply_files.names(line) if name in absent)
        named = [f for f in films if f.name in line] or films
        for seconds_, raw in claimed_lengths(line):
            if len(named) > 1:
                wrong.append(f'未核。「{raw}」可能对应多版，请把片名和总时长写在同一行。')
            elif named and (actual := lengths[named[0]]) and abs(actual-seconds_) > max(2, .04*actual):
                wrong.append(f'{named[0].name} 实长 {clock(actual)}，请更正「{raw}」。')
        if re.search(r'没有[^，。；]{0,12}黑屏|无黑屏|不黑屏|no black', line, re.I):
            for f in named:
                if black[f] is None:
                    wrong.append(f'未核。缺 {f.name} 的同版黑屏实测。')
                elif black[f]:
                    wrong.append(f'{f.name} 有黑屏，请核对并说明时段。')
        checks = delivery_facts.checked_claims(rel, line, gate, [f.relative_to(root).as_posix() for f in named])
        if checks:
            wrong.extend(x.replace(f'{rel.name} 第 1 行「{line}」', '') for x in checks)
        elif denied and re.search('全|都|通过', line):
            wrong.append('请说明未通过或跳过的检查。'+'、'.join(c.get('title') or c['name'] for c in denied))
        if wrong:
            issues.append(f'第 {number} 行「{line}」'+''.join(wrong))
    summary = '对过 '+ '、'.join(f.name for f in films)+'。' if films else '只查了写法。没有可对应的成片，请在草稿里写明成片文件名。'
    if more > 0:
        issues.append(f'另有 {more} 个回话里写到的文件也没找到，先改上面这些再跑一遍。')
    return '\n'.join([summary, *issues]), 1 if issues or not films else 0


def overhang_fix(box, snap, total):
    """片尾画面比口播长时成员能改，给能照抄的改法。出片时已明确放行片尾空档的（cut export 的片尾确认）照旧只提示，回空串。"""
    try:
        request = delivery_facts.box_data(box, 'request.json') if box else {}
    except (OSError, ValueError, RecursionError):
        request = {}
    if request.get('tailApproved') is True or request.get('tailApprovedBefore') is True:
        return ''
    file = request.get('file')
    name = Path(file).stem if isinstance(file, str) and file.endswith('.json') else '集名'
    name = f'"{name}"' if re.search(r'\s', name) else name
    lane = '画面轨'
    try:   # 排到片尾的那条画面轨
        ends = {t['id']: max(c['start'] + c['duration'] for c in t['clips']) for t in snap['tracks'] if t.get('kind') == 'video' and t.get('clips')}
        lane = max(ends, key=ends.get) if ends and max(ends.values()) >= total - 0.5 else lane
    except (KeyError, TypeError, ValueError, AttributeError):
        pass
    return (f'这是画面排长了，你能改：照单子放的画面加 --fit 重放，软件按比例收到口播结尾（cut add {name} --rows 画面单子.tsv --track {lane} --replace --fit）；'
            f'只多最后一段就 cut trim {name} 片段 --dur 秒 收短。改好再出一版。片尾确实要留画面，出片时加 --allow-tail 确认留空，交片就不再退回。')


def _box_touched(box, since):
    """Return True if the export box or any direct status file inside it was modified at or after `since`."""
    try:
        if box.stat().st_mtime >= since:
            return True
        for entry in box.iterdir():
            try:
                if entry.is_file() and entry.stat().st_mtime >= since:
                    return True
            except OSError:
                continue
    except OSError:
        return True
    return False


def _box_meta(box):
    """Return (is_real_export_box, request_dict_or_None) for an 8-hex export box."""
    req = box / 'request.json'
    has_proc = (box / 'pid.txt').exists() or (box / 'exit.json').exists()
    if not req.exists():
        return has_proc, None
    try:
        data = json.loads(req.read_bytes().decode('utf-8-sig'))
    except (OSError, ValueError, RecursionError):
        return True, None
    if isinstance(data, dict) and (has_proc or any(k in data for k in ('folder', 'doc', 'result', 'exportId', 'queuedBy'))):
        return True, data
    return False, None


def _export_status_unknown(line):
    """Match only export-status segments (never title notes like 原时间线未核/当前时间线未核)."""
    return any(w in line for w in ('状态未知', '记录未核', '产物未核', '缺少结果，未核', '运行中。', '排队中，'))


def _archived_done(root, box, line):
    """Return True if a completed export (state=done, ok=True) only failed describe() because shelve_older moved it to 导出/旧版/."""
    if '产物未核' not in line or any(w in line for w in ('状态未知', '记录未核', '缺少结果，未核', '运行中。', '排队中，')):
        return False
    try:
        res = delivery_facts.box_data(box, 'result.json')
    except (OSError, ValueError, RecursionError):
        return False
    if res.get('state') != 'done' or res.get('ok') is not True:
        return False
    rel = res.get('file')
    if not isinstance(rel, str) or not rel:
        return False
    p = Path(rel)
    if len(p.parts) != 2 or p.parts[0] != '导出':
        return False
    shelf = root / '导出' / '旧版'
    if not shelf.is_dir() or shelf.is_symlink():
        return False
    try:
        return any(f.is_file() and not f.is_symlink() and f.suffix.lower() == p.suffix.lower()
                   and (f.name == p.name or re.fullmatch(re.escape(p.stem) + r'_\d+' + re.escape(p.suffix), f.name))
                   for f in shelf.iterdir())
    except OSError:
        return False


def _logged_unknown_exports(root, started, job):
    """Scan this job's event log (and project events filtered to this job's seat) since `started` for unknown export status notices."""
    ids, bare = [], False
    real_root = Path(os.path.realpath(root))
    seat = None
    paths = []
    if job is not None and str(job).isdigit():
        jdir = root / '.creator' / 'jobs' / str(job)
        paths.append((jdir / 'events.jsonl', False))
        try:
            jinfo = json.loads((jdir / 'job.json').read_bytes().decode('utf-8-sig'))
            if isinstance(jinfo, dict) and isinstance(jinfo.get('seat'), str):
                seat = jinfo['seat']
        except (OSError, ValueError):
            pass
    paths.append((root / '.creator' / 'events.jsonl', True))
    for path, project_level in paths:
        try:
            if not path.is_file() or path.is_symlink() or not Path(os.path.realpath(path)).is_relative_to(real_root):
                continue
            size = path.stat().st_size
            with path.open('rb') as f:
                if size > 4 * 1024 * 1024:
                    f.seek(size - 4 * 1024 * 1024)
                    f.readline(65536)
                while True:
                    raw = f.readline(65536)
                    if not raw:
                        break
                    if len(raw) >= 65536 and not raw.endswith(b'\n'):
                        while (chunk := f.readline(65536)) and not chunk.endswith(b'\n'):
                            pass
                        continue
                    if b'\xe6\xb2\xa1\xe5\x87\xba\xe6\x88\x90\xe6\x88\x96\xe6\xb2\xa1\xe6\xa0\xb8\xe5\xae\x9e' not in raw and b'\xe7\x8a\xb6\xe6\x80\x81\xe6\x9c\xaa\xe7\x9f\xa5' not in raw:
                        continue
                    try:
                        e = json.loads(raw.decode('utf-8', 'replace'))
                    except (ValueError, RecursionError):
                        continue
                    if not isinstance(e, dict) or not isinstance(e.get('t'), (int, float)) or e['t'] < started - 1:
                        continue
                    if project_level and (e.get('sender') != 'desk' or (seat and e.get('to') != seat)):
                        continue
                    text = str(e.get('text') or '')
                    if '状态未知' not in text and '没出成或没核实' not in text:
                        continue
                    found = re.findall(r'编号\s*([0-9a-f]{8})', text)
                    if found:
                        ids.extend(found)
                    elif '状态未知' in text:
                        bare = True
        except (OSError, ValueError):
            continue
    return list(dict.fromkeys(ids)), bare


def unknown_exports(work, scratch, started, job=None):
    """Find export boxes belonging to this job whose export status is unknown, unverified, or still in progress."""
    from . import export_status as status
    from .main import alive, started as proc_started
    root = Path(work).resolve()
    out, verified, reported = [], set(), set()
    verified_targets, pending = {}, []
    try:
        base = status.folder(root, scratch)
    except status.ERRORS:
        return [dict(said='导出记录目录读不出来，导出状态不清楚', fixable=False, kind='export_unknown', step='导出状态')]
    if status.optional(base, True):
        for box in sorted(base.iterdir()):
            if not status.JOB.fullmatch(box.name) or not _box_touched(box, started - 1):
                continue
            real_box, req = _box_meta(box)
            if not real_box:
                continue
            if job is not None and isinstance(req, dict) and req.get('piece') is not None and str(req['piece']) != str(job):
                continue
            target = (req.get('file'), req.get('name')) if isinstance(req, dict) and req.get('file') and req.get('name') else None
            try:
                mtime = box.stat().st_mtime
            except OSError:
                mtime = started
            try:
                line, ok = status.describe(root, box, alive, proc_started)
            except status.ERRORS:
                pending.append((box.name, target, mtime, '导出 {id} 状态不清楚（记录不完整）'))
                continue
            if ok or _archived_done(root, box, line):
                verified.add(box.name)
                if target:
                    verified_targets[target] = max(verified_targets.get(target, 0), mtime)
            elif _export_status_unknown(line):
                why = '还没出完' if ('运行中。' in line or '排队中，' in line) else '状态不清楚'
                pending.append((box.name, target, mtime, f'导出 {{id}} {why}'))
    for bid, target, mtime, tpl in pending:
        if target and verified_targets.get(target, 0) > mtime:
            continue
        reported.add(bid)
        out.append(dict(said=tpl.format(id=bid), fixable=False, kind='export_unknown', step='导出状态', export_id=bid))
    logged_ids, bare = _logged_unknown_exports(root, started, job)
    for eid in logged_ids:
        if eid in verified or eid in reported:
            continue
        box = base / eid
        if status.optional(box, True):
            _, req = _box_meta(box)
            if job is not None and isinstance(req, dict) and req.get('piece') is not None and str(req['piece']) != str(job):
                continue
            try:
                line, ok = status.describe(root, box, alive, proc_started)
                if ok or not _export_status_unknown(line):
                    continue
            except status.ERRORS:
                pass
        reported.add(eid)
        out.append(dict(said=f'导出 {eid} 状态不清楚', fixable=False, kind='export_unknown', step='导出状态', export_id=eid))
    if bare and not reported and not verified:
        out.append(dict(said='存在导出状态不清楚的记录', fixable=False, kind='export_unknown', step='导出状态'))
    return out


def unsaid(work, scratch, started, reply, task, wait_s=WAIT_S, mates=(), gate=None, *, strict=False, job=None):
    """What is wrong with the films this job hands over that the answer does not tell the user: [sentence]."""
    from . import review_log
    notices, dismissed = [], set()
    out = review_log.warnings(work, scratch, started, notices=notices, dismissed=dismissed)
    extra = unknown_exports(work, scratch, started, job)

    # Only the review ledger and the review copy in proof.json follow this switch.
    # Keep each original item for the owner's record, even when the gate groups other findings.
    advisory = []
    if strict is not True:
        advisory, out = out, []

    def grouped(messages):
        results = group(messages)
        for reason, lines in (('review_advisory', advisory), ('review_disagreement', notices)):
            for message in lines:
                if delivery_facts.TRACE is not None and hasattr(delivery_facts, 'unavailable'):
                    delivery_facts.unavailable(reason, message)
                else:
                    results.append(dict(said=message, fixable=False))
        for item in extra:
            if delivery_facts.TRACE is not None and hasattr(delivery_facts, 'unavailable'):
                delivery_facts.unavailable(item.get('kind', 'unchecked'), item['said'],
                                           kind=item.get('kind'), step=item.get('step'), export_id=item.get('export_id'))
            else:
                results.append(item)
        return results

    films = handed(work, started, reply)
    if delivery_facts.TRACE is not None:
        if films:
            delivery_facts.TRACE['trigger'].append('回话点名了本轮成片')
        if EACH_COUNT.search(task or ''):
            delivery_facts.TRACE['trigger'].append('用户指定短句字数')
    out += counted(work, started, films, scratch, task, reply)
    out += [SureCheck(said) if sure else AddedCheck(said) for _, said, sure in reply_files.absent(work, reply)]   # 回话列了没交的字幕文件；拿不准的只提示
    exports = {}

    def notes():
        return delivery_facts.check(work, scratch, started, exports, proof_of, length, loudness, LINE_MOST, gate)

    if not films:
        return grouped(out + notes())
    asked, claims, said, wish = asked_lengths(task), claimed_lengths(reply), times_said(reply), sound_wish(task)
    lengths = {}
    for film in films:
        lengths[film], sound = delivery_facts.probe_length(film, length)
        total = lengths[film]
        if total:
            delivery_facts.used(film)
        box, proof = proof_of(work, scratch, film, wait_s)
        if isinstance(proof, dict) and proof.get('state') not in (None, 'done'):
            why_p = '出错没查完' if proof.get('state') in ('failed', 'error') else '还没跑完'
            extra.append(dict(said=f'{film.name} 成片自查{why_p}', fixable=False, kind='incomplete', step='成片自查'))
        exports[film] = box, total
        if total and not wish['整片无声'] and wish['人声'] != '去掉':
            required = bool(re.search('口播|配音|旁白|人声解说', task or ''))
            try:
                snap = delivery_facts.box_data(box, 'timeline.json') if box else None
            except (OSError, ValueError, RecursionError):
                snap = None
            if snap is not None or required:
                _, issues = audible.evaluate(snap, total, required)
                for issue in issues:
                    if isinstance(issue, NeedsEvidence):
                        out.append(NeedsEvidence(issue.reason, f'未核。{film.name} {issue.removeprefix("未核。")}'))
                    elif isinstance(issue, audible.Overhang) and (fix := overhang_fix(box, snap, total)):
                        # 一定要带的（sure）：写法照 SureCheck。
                        out.append(SureCheck(f'{film.name} {issue}{fix}'))
                    else:
                        out.append(AddedCheck(f'{film.name} {issue}'))
            if snap is not None:   # original sound still heard under the narration, sent back whatever the strict switch
                out += under_voice.said(work, snap, film.name, reply, wish['原声'] == '保留')
        if total and asked and not any(lo <= total <= hi for lo, hi, _ in asked):
            out.append(f'{film.name} 长 {clock(total)}，用户要的是「{"」「".join(dict.fromkeys(w for _, _, w in asked))}」。把成片剪到这个长度再出一版；'
                       '实在做不到，回话第一句就告诉用户差多少、为什么。')
        out += wrong_shape(film, task) + named_done(film, reply)
        named = NAMED_LENGTH.search(film.stem)
        if total and named and abs(total - float(named.group(1))) > max(3.0, float(named.group(1)) * 0.15):
            out.append(f'{film.name} 文件名写着 {named.group(1)} 秒，成片长 {clock(total)}，用户在文件夹里看到会以为拿错了版本。'
                       '文件名照成片的长度改（或者不写秒数），回话和交付记录里的名字一起改。')
        bare = NO_TEXT.search(task or '') and (not BARE_TOO.search(task or '') or BARE_NAME.search(film.stem))
        if bare and box is not None and (words := texts_in(box)):
            where = '；'.join(f'第 {short(s)} 秒「{t[:20]}」' for s, t in words[:4]) + (f' 等 {len(words)} 处' if len(words) > 4 else '')
            out.append(f'用户说了不要字幕、不要出字，{film.name} 画面上还有字：{where}。去掉这些文字片段再出一版。')
        if wish['整片无声'] and sound and (box is None or silent(box) is not True):   # an all-silent track passes: the user hears nothing
            out.append(f'用户要无声的成片，{film.name} 带着有声音的音轨。出片时加 --without 声音轨，或去掉音轨再出一版。')
        if not SMALL_COPY.search(film.stem) and (got := shape(film)) and got[1] > got[0] and (i := loudness(box, film)) is not None \
                and not TALL_LOUD[0] <= i <= TALL_LOUD[1] and not wish['整片无声']:
            out.append(f'{film.name} 是竖屏，整体声音{"偏小" if i < TALL_LOUD[0] else "偏大"}（量到 {i:g} LUFS，竖屏短视频要在 -15.5 到 -12.5 之间，'
                       '平台上别的视频大多在 -14 上下）。出片时写 --loudness -14 再出一版。')
        rv = (proof or {}).get('review') if isinstance((proof or {}).get('review'), dict) else {}
        found, must = (proof or {}).get('findings'), rv.get('must')
        found = found if isinstance(found, list) else []
        must = must if isinstance(must, list) else []
        if must and dismissed:
            rel = film.relative_to(work).as_posix()
            if any(d[0] == rel for d in dismissed):
                digest = review_log.sha(film)
                must = [i for i in must if isinstance(i, dict) and
                        (rel, digest, i.get('at'), i.get('say'), rv.get('by')) not in dismissed]
        for f in [*found, *(dict(x, must=True, kind='review') for x in must if isinstance(x, dict) and 'at' in x)]:
            if not isinstance(f, dict) or not isinstance(f.get('kind', ''), str):
                continue
            if any(type(v) not in (int, float) or not 0 <= v <= 1e6 for v in (f.get('at', 0), f.get('to', 0)) if v is not None):
                continue
            if f.get('kind') == 'mark' and NO_MARK.search(task or ''):
                out.append(f'用户要去掉台标、角标、水印，{film.name}：{f.get("say")}')
            elif f.get('kind') in KEYWORDS and not KEYWORDS[f['kind']].search(reply or ''):   # 字卡全程静止、字卡和字幕几乎重复，审片员说了，回话里没跟用户说
                said = f'{film.name}：{f.get("say")}'
                out.append(AddedCheck(said) if f.get('kind') == 'boxed' else said)   # 是推断（意译、同音字都会对不上），宽档只提示
            elif f.get('must') and not any(float(f.get('at') or 0) - 3 <= s <= float(f.get('to') or 0) + 3 for s in said):
                target = advisory if strict is not True and f.get('kind') == 'review' else out
                target.append(f'{film.name}：{f.get("say")}')
    out += notes()
    idle = [m for m in mates if isinstance(m, dict) and not m.get('asked') and REVIEW.search(f'{m.get("trade") or ""} {m.get("title") or ""}')]
    if idle:   # 交了整片，审片员一次没被问过
        m = idle[0]
        out.append(f'这件活交了成片，团队里的{m.get("title") or m.get("seat")}（{m.get("seat")}）一次都没请它看过。请它对着用户的原话看一遍'
                   f'（python .creator/kit/tool.py ask {m.get("seat")} "看 导出/成片名.mp4，核对……"），它说必须改的改好再交。')
    if (inner := INNER.search(reply or '')):   # 「能交，必须改 0 条」是审片员的内部说法
        out.append(f'回话里「{inner.group(0)}」是审片的内部说法，用户读不懂。说成「审片通过，没有必须改的」这样的大白话（和成片卡片旁边那一行同一句）。')
    for s, words in claims:
        if lengths and all(lengths.values()) and not any(t and abs(t - s) <= max(2.0, t * 0.04) for t in lengths.values()):
            real = '、'.join(f'{f.name} 长 {clock(t)}' for f, t in lengths.items() if t)
            if real:
                out.append(AddedCheck(f'回话说成片「{words}」，量到的是 {real}。回话里的时长照量到的说。'))   # 这两类常误报，宽档只提示，攒够认得准的记录再升
    return grouped(out)


if __name__ == '__main__':   # core/desk/job.py runs it this way (core never imports a plugin): JSON in on stdin, sentences or {said, fixable} out
    try:
        given = json.loads(sys.stdin.buffer.read().decode('utf-8'))
        delivery_facts.TRACE = dict(handover=True, strict=given.get('strict') is True, root=Path(given['work']).resolve(), begun=time.time(), trigger=[], versions={})
        said = unsaid(given['work'], given['scratch'], float(given['started']), given.get('reply') or '', given.get('task') or '', mates=given.get('mates') or [], gate=given.get('gate'), strict=given.get('strict') is True, job=given.get('job'))
    except Exception as exc:
        if delivery_facts.TRACE is None:
            raise
        delivery_facts.TRACE['error'] = type(exc).__name__
        delivery_facts.unavailable('cut_unavailable', '成片与导出核对没查完（程序出错）。', kind='incomplete', step='成片与导出核对')
        said = []
    trace = delivery_facts.receipt(said)
    # 只读标准输出。能补的意见仍用原句，不能补的只告知用户，不重复发送逐条明细。
    notices = [dict(said=row['message'], fixable=False, **{k: row[k] for k in ('kind', 'step', 'export_id') if k in row}) for row in trace['unchecked'] if not row['actionable']]
    if not trace['strict']:
        trace['advisories'] = [str(s) for s in said if isinstance(s, AddedCheck) and not getattr(s, 'run', '') and not isinstance(s, SureCheck)]
        said = [dict(said=str(s), fixable=True, sure=True) if isinstance(s, SureCheck) else dict(said=str(s), fixable=False)
                if isinstance(s, AddedCheck) and not getattr(s, 'run', '') else s for s in said]
    # 带补核命令的未核两档都算能改，和别的插件的同类项在那一次退回里并成一组
    said = [dict(said=str(s), fixable=True, run=s.run) if getattr(s, 'run', '') else s for s in said]
    sys.stdout.buffer.write(json.dumps(said + notices, ensure_ascii=False).encode('utf-8'))
    sys.stderr.buffer.write(json.dumps(trace, ensure_ascii=False).encode('utf-8')+b'\n')
