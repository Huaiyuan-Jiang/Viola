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
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

if __name__ == '__main__' and not __package__:
    # 核心用文件名启动交片脚本，按软件自带的插件目录定位本包。
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = Path(__file__).resolve().parent.name

from . import audible, cut_words, delivery_facts, noticed, raw_kept, reasons, reply_files, under_voice

DRAFT_FILES = 8
from .grouping import group as combine
from .delivery_facts import AddedCheck, NeedsEvidence, SureCheck
from .proof import SLOW

chars = delivery_facts.chars

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
FILMS = ('.mp4', '.mov', '.mkv', '.webm', '.m4v')
TELL = dict(raw_kept=True, noticed=True, proof_reminder=True, proof_lost=True, cut_unavailable=True, proof_unheard='once')   # 软件自己在对话里对用户说的，几种拼成一段；once：同一个项目只说一次（job.py 看对话里说过没有，所以这一句里不写成片名）
KIND = dict(review_unfiled='审片员提的', review_disagreement='审片员提的')   # 不退回、又必须告诉用户的，是哪一类（for_user.py 的 KINDS）
NOT_RUN = '{films} 到交片时，软件在后台没查成：{what}。{ending}'   # 后台自查没跑成
ENDINGS = {(True, False): '请自己听一下。', (False, True): '请自己看一眼。', (True, True): '请自己听一下、看一眼。'}   # (缺了听的, 缺了看的)
NO_ASR = ('这台电脑没装转写工具，软件没有听成片里的口播，没查有没有同一句话说了两遍、前后声音大小差得多不多。'
          '打开「设置」，在「通用」的「转写」里找到「本地转写工具」点「下载安装」，以后出片就能听。')   # 没装转写
REREAD = ('回话说没有、去掉了或者都对上了，和软件出片后自己查到的对不上：\n{items}\n'
          '把片子的这几处重看一遍，再对一遍你的回话。能补做的就补做；不补做也行，不用为这个重新出片，把回话改成实际的样子，写清是哪条成片、第几秒、什么情况。'
          '软件也会看错，重看以后确认没有这回事的，照你看到的写。')   # 只退这一次（job.py）；不替成员判断是哪句话不对
COMPARED_FILE = '对照.json'   # 出片的格子里：每次交片，回话和自查对过没有、对不上的是哪几条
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
MARK = r'(?:台标|水印|角标|logo|台徽)'
GONE = rf'(?:去掉|去除|去了|去(?=\s*(?:原片|原来|素材|画面|[左右][上下]角|那个|这个|的)*\s*{MARK})|拿掉|删|裁|遮|抹)'
STAY = r'(?:保留|保持|留着|留下|留住|照留)'
STAYS = re.compile(rf'{STAY}.{{0,6}}{MARK}|{MARK}.{{0,6}}{STAY}', re.I)
GOES = re.compile(rf'{GONE}.{{0,8}}{MARK}|{MARK}.{{0,8}}{GONE}', re.I)
DOUBT = re.compile(r'[不别勿没无莫甭未]|禁止|避免|[?？吗呢么]|[能可是]否|被|已经|上一?[版次]|都行|都可以|看着办|随你|看情况')


def mark_wish(task):
    '''用户要不要去掉台标、水印：去掉、保留、说不准；没提回 None。
    那一句里带否定、是在问、两种都有的，一律算说不准，不替用户说他要去掉。'''
    got = set()
    for line in re.findall(r'[^。；;！!？?\n]+[？?]?', task or ''):   # 问号跟着它那一句
        for part in re.split('[，,]', line):
            goes, stays = GOES.search(part), STAYS.search(part)
            if not re.search(MARK, part, re.I) or not (goes or stays or DOUBT.search(part)):
                continue
            got.add('说不准' if DOUBT.search(line) or goes and stays else '去掉' if goes else '保留')
    return next(iter(got)) if len(got) == 1 else '说不准' if got or NO_MARK.search(task or '') else None


REVIEW = re.compile(r'审片|审核|核对|review|check|verif', re.I)   # 和 proof.py 认审片员同一条
INNER = re.compile(r'必须改\s*[0０零]\s*[条处项]|[0０零]\s*[条处项]\s*必须改|能交[，,]\s*必须改')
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


NOTED = re.compile(r'我看完了 @「.+?」，有 [0-9]+ 处要改：.*?（审片单 [0-9a-f]{8}）', re.S)   # shell/film-review/talk.cjs 的 message()


def overall(task):
    """The task without the notes the user made while watching a film: each is about one place in it (这一段剪到 2 秒, 这里不要字幕), never the whole film."""
    return NOTED.sub('', task or '')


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


def length_issues(line, named, lengths, final=False):
    for seconds_, raw in claimed_lengths(reply_files.folded(line)):
        if len(named) > 1:
            yield f'未核。「{raw}」可能对应多版，请把片名和总时长写在同一行。'
        elif named and (actual := lengths[named[0]]) and abs(actual-seconds_) > max(2, .04*actual):
            if final:
                yield f'回话说成片「{raw}」，量到的是 {named[0].name} 长 {clock(actual)}。回话里的时长照量到的说。'
                continue
            yield f'{named[0].name} 实长 {clock(actual)}，请更正「{raw}」。'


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


def folded_with_places(original):
    """转成统一写法的字，和其中每个字在原文里的起止。圈码、带浊点的半角假名会一个变两个、两个变一个，不能拿转换后的下标去截原文。"""
    text, places, at = '', [], 0
    while at < len(original):
        stop, piece = at + 1, reply_files.folded(original[at])
        while stop < len(original) and (whole := reply_files.folded(original[at:stop+1])) != piece + reply_files.folded(original[stop]):
            stop, piece = stop + 1, whole
        text += piece
        places += [(at, stop)] * len(piece)
        at = stop
    return text, places


def mentioned(films, reply):
    """按每次出现的位置取最长片名。短片名在另一处单独出现时仍要核对。"""
    original = reply or ''
    text, places = folded_with_places(original)
    groups, hits = {}, []
    for film in films:
        groups.setdefault(reply_files.folded(film.name), []).append(film)
    for name, group in groups.items():
        pos = text.find(name)
        while pos >= 0:
            hits.append((pos, pos + len(name), group))
            pos = text.find(name, pos + len(name))
    named = set()
    end = -1
    for start, stop, group in sorted(hits, key=lambda h: (h[0], -h[1])):
        if start >= end:
            # 磁盘上两版恰好只差全半角时，优先按原写法认。仍分不清就留给未核提示。
            written = original[places[start][0]:places[stop-1][1]].casefold()
            exact = [f for f in group if f.name.casefold() == written]
            named.update(exact or group)
            end = stop
    return [f for f in films if f in named]


def handed(work, started, reply):
    """Films this job put in 导出/ and its answer names, newest version only as the answer names them (as desk_side.unlogged finds them)."""
    folder = Path(work) / '导出'
    try:
        films = [p for p in folder.iterdir() if reply_files.folded(p.suffix) in FILMS]
        return [p for p in mentioned(films, reply) if p.is_file() and p.stat().st_mtime >= started - 1
                and p.resolve().is_relative_to(Path(work).resolve())]
    except OSError:
        return []


def cut_short(box, film):
    """这次整片导出没留下读得全的完成回执，而这条成片是它出的：片名对得上，又是它开始以后才有的。还在正常出的、没启动起来的不算。"""
    from . import export_status, main
    try:
        req, asked = delivery_facts.box_data(box, 'request.json', with_time=True)
        made = film.stat().st_mtime
        if made < asked - 1 or any(req.get(k) for k in ('draft', 'sound')) or any(req.get(k) is not None for k in ('start', 'end')):
            return False
        if isinstance(req.get('name'), str) and req['name']:
            if not re.fullmatch(re.escape(req['name']) + r'(?:_\d+)?', film.stem):
                return False
        elif made > max(p.stat().st_mtime for p in box.iterdir()) + 1:   # 老记录没写片名，只认这次导出期间出来的
            return False
        try:
            if delivery_facts.completed(box)[0].get('state') in (None, 'done', 'failed', 'stopped'):
                return False
        except FileNotFoundError:
            if not (box / 'pid.txt').is_file() or (box / 'exit.json').is_file():
                return False
        except (OSError, ValueError, TypeError, OverflowError, RecursionError):
            pass   # 写坏了，或者只写了一半
        try:
            pid = export_status.process(box)
            return not (main.alive(pid) and export_status.matches(box, pid, main.started))
        except (OSError, ValueError):
            return True
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return False


def proof_of(work, scratch, film, wait_s):
    """cut's own look at this film (proof.json in the export's box, the newest naming it), waited for while it is still listening.
    An export of this film cut short, with no such look: its box and None, never (None, None) as for a film made elsewhere."""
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
                    d, proof_time = delivery_facts.box_data(box, 'proof.json', with_time=True)
                except (OSError, ValueError, RecursionError):
                    d, proof_time = {}, 0
                proof = d if d.get('film') == rel else None
                try:
                    result, stamp = delivery_facts.completed(box)
                    incomplete = result.get('state') not in (None, 'done') or result.get('ok') is False
                except (OSError, ValueError, TypeError, OverflowError, RecursionError) as error:
                    if not proof:
                        continue
                    # 旧自查可以没有回执。回执损坏时，仍要核对同一成片已有的意见。
                    result, stamp = {}, proof_time
                    incomplete = not isinstance(error, FileNotFoundError) or 'exportIdentity' in proof
                if result.get('range') or result.get('file', rel if proof else None) != rel:
                    continue
                if proof and incomplete:
                    stamp = proof.get('started') if type(proof.get('started')) in (int, float) else proof_time
                if stamp+1 >= film.stat().st_mtime:
                    found.append((stamp, box, proof, incomplete))
            except (OSError, ValueError, RecursionError):
                continue
        if not found:   # 没有一份读得全的回执说出过它：回执写坏、又没有自查的那次也要认出来，不能当成不是这里出的
            lost = [((box / 'request.json').stat().st_mtime, box) for box in (boxes.glob('*') if boxes.is_dir() else [])
                    if box.absolute().is_relative_to(Path(work).absolute()) and cut_short(box, film)]
            return (max(lost)[1] if lost else None), None
        _, box, d, incomplete = max(found, key=lambda x: x[0])
        if not d:
            return box, None
        from .proof import settled
        d = settled(box, d)
        started = d.get('started')
        if d.get('state') == 'done' or time.time() >= end or type(started) not in (int, float) or not time.time() - WAIT_S * 2 <= started <= time.time() + WAIT_S:
            return box, dict(d, receiptIncomplete=True) if incomplete else d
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
        loud = delivery_facts.completed(box)[0].get('measured', {}).get('loudness') or {} if box is not None else {}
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


def held(box):
    """出片时已经调过响度，是响的地方顶住了才没到目标：原样再出多少遍都一样，不退回。"""
    try:
        loud = delivery_facts.completed(box)[0].get('loudness') or {} if box is not None else {}
        return float(loud['to']) - float(loud['got']) > 0.5
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return False


def silent(box):
    try:
        loud = delivery_facts.completed(box)[0].get('measured', {}).get('loudness') or {}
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


NO_BLACK = re.compile(r'没有[^，。；]{0,12}黑屏|无黑屏|不黑屏|no black', re.I)


def black_denied(film, got):
    """回话说没有黑屏时，这条成片的实测（main.measured_film）撑不撑得住。撑得住回空，撑不住回该改什么。"""
    from .main import spans
    black, mostly = (got or {}).get('black'), (got or {}).get('mostly_black')
    if black is None or mostly is None:   # 没有记录、量的不是这个文件，或者有一遍没量成
        return f'未核。缺 {film.name} 的同版黑屏实测。'
    if black:
        return f'{film.name} 有黑屏，请核对并说明时段。'
    return f'{film.name} {"、".join(map(spans, mostly))}大部分是黑的，请核对并说明时段。' if mostly else ''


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
    from .main import measured_film
    lengths, issues, measured = {}, [], {}
    for film in films:
        lengths[film] = delivery_facts.probe_length(film, length)[0]
        if not lengths[film]:
            issues.append(f'未核。{film.name} 没读到片长，请核对实际文件。')
        measured[film] = measured_film(root, ctx['scratch'], film)
    # 已有实查必须属于刚才点名的文件，且此后没有再覆盖。
    if not films or any(f.relative_to(root).as_posix() not in (gate.get('looked') or [])
                        or f.stat().st_mtime > gate.get('t', 0) for f in films):
        gate = {}
    missing = unlogged(root, 0, reply) if films else []
    denied = overclaimed(gate, reply)
    rest = []   # 去掉写对的路径以后的各行：同一个文件名一处写对、一处写错时，点名写错的那一行
    found = reply_files.absent(root, reply, rest)   # 和交片一样有上限；只走一遍项目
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
        wrong.extend(absent.pop(name) for name in (reply_files.names(rest[number - 1]) if absent else ()) if name in absent)
        named = mentioned(films, line) or films
        wrong.extend(length_issues(line, named, lengths))
        if NO_BLACK.search(line):
            wrong.extend(filter(None, (black_denied(f, measured[f]) for f in named)))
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


def not_run(proof):
    """后台自查没跑成的几样（proof.py 的 SLOW，没装转写的是 asr）：没写成记录、到交片还没查完的三样都算；查完了的照它自己记的，以前的记录没有这一项就不说。"""
    broke = list(SLOW) if not proof or proof.get('state') != 'done' else proof.get('broke', [])
    return tuple(n for n in (*SLOW, 'asr') if (n in broke if isinstance(broke, list) else n in SLOW))


def not_run_said(films, kinds):
    """没查成的那一句。结尾按缺的是哪几样：说了两遍、声音大小要听，台标要看，出片时量的和对着原片核的两样都要。"""
    ending = ENDINGS[any(n != 'mark' for n in kinds), any(n not in ('retake', 'level') for n in kinds)]
    return NOT_RUN.format(films='、'.join(films), what='、'.join(SLOW.get(n, n) for n in kinds), ending=ending)


def repeated(name, found):
    """字卡和字幕几乎同一句的几处（proof.py 的 echo），一处一行一个号；太多的，剩下的合成最后一行。以前的记录没有写着是哪几个字的，回空的。"""
    try:
        hits, most = [f'第 {short(a)} 到 {short(b)} 秒「{text}」' for (a, b), text in zip(found['where'][0]['spans'], found['cards'], strict=True)], under_voice.MOST
    except (KeyError, IndexError, TypeError, ValueError):
        return ''
    some = hits if len(hits) <= most else [*hits[:most - 1], '；'.join(hits[most - 1:])]
    rows = [f'- {name}：这些字卡和同时出的字幕几乎是同一句话，观众同一句要读两遍：{x}。' for x in some]
    return '' if not rows else '字卡和同时出的字幕几乎是同一句话。优先把字卡缩成关键词或数字，保留原意；用户要求全程烧录字幕时，保留每句字幕。不要为了不再提醒去挪字卡、删字幕。有意重复强调的、用户点名要两样都出的，写明原因：\n' + '\n'.join(rows)


def told_only(message, reason):
    """不退回成员的一条。tell：软件自己在对话里对用户说；kind：收尾时和还在的几处一起告诉用户。"""
    return dict(said=message, fixable=False, **({'tell': TELL[reason]} if reason in TELL else {}), **({'kind': KIND[reason]} if reason in KIND else {}))


class Reread(str):
    """回话和自查对不上的那几条，请成员重看一遍。few：哪几条，成员没看完就中断时，软件照它对用户说。"""
    few = ()


def reread(rows):
    out = Reread(REREAD.format(items='\n'.join(f'- {x}' for x in rows)))
    out.few = rows
    return [out]


def note_compared(box, film, found, rows, number):
    """在出片的格子里记一笔：这次交片，拿哪几条和回话对过、对不上的是哪几条。记不成不影响交片。"""
    path = Path(box) / COMPARED_FILE
    try:
        if path.is_symlink():
            return
        try:
            kept = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            kept = []
        kept = [*(kept if isinstance(kept, list) else [])[-19:], dict(at=time.strftime('%Y-%m-%d %H:%M:%S'), job=number, film=film, found=found, against=rows)]
        spare = path.with_name(path.name + '.tmp')
        spare.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(spare, path)
    except OSError:
        pass


def unsaid(work, scratch, started, reply, task, wait_s=WAIT_S, mates=(), gate=None, *, strict=False, job=None):
    """What is wrong with the films this job hands over that the answer does not tell the user: [sentence]."""
    from . import review_log
    task = overall(task)
    notices, dismissed, standing, reminders = [], set(), set(), []   # reminders：后台自查的提醒，两档都不退回成员
    seen, unrun, unheard, differ = {}, {}, [], []   # 软件自己对用户说的：成片名 -> 还在的几处（noticed.py）；没跑成的几样 -> 哪几条成片；没装转写；回话和自查对不上的几条
    out = review_log.warnings(work, scratch, started, notices=notices, dismissed=dismissed, standing=standing, mates=mates, reply=reply)

    # Whatever the ledger holds as must-fix goes back once, loose or strict, and the user is told whether a reason came back or not.
    # Loose, what the ledger only lacks proof of is not sent back: each item is kept for the owner's record; a must-fix in an answer with no form filed is told to the user.
    advisory, unfiled = [], []
    if strict is not True:
        unfiled = [x for x in out if getattr(x, 'reason', '') == 'review_unfiled']
        advisory, out = [x for x in out if isinstance(x, NeedsEvidence) and x not in unfiled], [x for x in out if not isinstance(x, NeedsEvidence)]

    def grouped(messages):
        results = group(messages)
        unrun_said = [not_run_said(names, kinds) for kinds, names in unrun.items()]
        reasoned = reasons.excused(work, scratch, job, reply, messages, seen) if any(seen.values()) else ()   # 成员写了原因的，不再拿来问用户
        listed = noticed.listed({name: [x for x in note if not noticed.answered(name, x, reasoned)] for name, note in seen.items()})
        for reason, lines in (('raw_kept', list(filter(None, [raw_kept.tells(work, started, reply)]))), ('noticed', [listed] * bool(listed)), ('review_advisory', advisory), ('review_unfiled', unfiled), ('review_disagreement', notices), ('proof_reminder', reminders), ('proof_lost', unrun_said), ('proof_unheard', unheard)):
            for message in lines:
                if delivery_facts.TRACE is not None and hasattr(delivery_facts, 'unavailable'):
                    delivery_facts.unavailable(reason, message)
                else:
                    results.append(told_only(message, reason))
        return results + (reread(differ) if differ else [])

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
    # 直接交片的回话说没有黑屏，和 check --reply 用同一个判断。量到整幅黑的由核心逐段退回（desk_side.py 的 black_denied），这里不重复
    for film in dict.fromkeys(f for line in (reply or '').splitlines() if NO_BLACK.search(line) for f in (mentioned(films, line) or films)):
        from .main import measured_film
        if (got := measured_film(work, scratch, film)) and not got['black']:
            out += filter(None, [black_denied(film, got)])
    asked, wish = asked_lengths(task), sound_wish(task)
    lengths, until = {}, time.time() + wait_s   # 几条成片一共等这么久：各等各的会超过 job.py 给的时间，整个核对被停掉，什么都说不出来
    for film in films:
        lengths[film], sound = delivery_facts.probe_length(film, length)
        total = lengths[film]
        if total:
            delivery_facts.used(film)
        box, proof = proof_of(work, scratch, film, max(0.0, until - time.time()))
        if proof and proof.get('receiptIncomplete'):
            reminders.append(f'{film.name} 的导出回执读不全，这一版没核成。请按编号 {box.name} 核对。')
        if lost := bool(box and not proof and cut_short(box, film)):
            reminders.append(f'{film.name} 的导出回执读不全，也没有自查记录，这一版没查过。请自己从头看一遍、听一遍，或者重新导出整片。')
        exports[film] = box, total
        kinds = not_run(proof) if box and not lost else ()
        wish_mark = mark_wish(task) if proof else None
        note, lame = noticed.film(work, scratch, box, proof, total, wish['整片无声'], wish_mark == '保留') if box else ([], [])
        seen[film.name] = note
        if not lost and (known := (*(n for n in kinds if n in SLOW), *lame)):
            unrun.setdefault(known, []).append(film.name)
        unheard += [NO_ASR] * ('asr' in kinds and not unheard)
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
                        if noticed.bare(snap, *issue.at[0]):   # 上面只看了口播轨、字幕轨和盖住一半以上的配乐：画面自带的原声、别的字也没有才对用户说
                            note[:] = noticed.tail(note, *issue.at[0])
                    else:
                        out.append(AddedCheck(f'{film.name} {issue}'))
                        if not isinstance(issue, audible.Overhang):   # 片尾留空是出片时确认过的，不说；放着原声、对白的那几秒有人说话，也不说
                            note += [noticed.row('unspoken', a, b) for a, b in issue.at if b - a >= noticed.UNSPOKEN_LEAST - 1e-6 and noticed.bare(snap, a, b, talk=True)]
            if snap is not None:   # original sound still heard under the narration, sent back whatever the strict switch
                under = under_voice.said(work, snap, film.name, wish['原声'] == '保留')
                out += under
                note += [noticed.row('under', a, b) for s in under for a, b in s.spans]
                cut = cut_words.said(work, snap, film.name)   # words on screen that the recording was cut before, a slip kept instead of its correction
                out += cut_words.back_to_member(cut, film.name)
                note += [noticed.row(s.kind, *s.at, words=s.words) for s in cut]
        if total and asked and not any(lo <= total <= hi for lo, hi, _ in asked):
            out.append(f'{film.name} 长 {clock(total)}，用户要的是「{"」「".join(dict.fromkeys(w for _, _, w in asked))}」。把成片剪到这个长度再出一版；'
                       '实在做不到，回话第一句就告诉用户差多少、为什么。')
            note.append((math.inf, noticed.LONG.format(length=clock(total).split('（')[0], asked='」「'.join(dict.fromkeys(w for _, _, w in asked)))))
        out += wrong_shape(film, task) + named_done(film, reply)
        named = NAMED_LENGTH.search(film.stem)
        if total and named and abs(total - float(named.group(1))) > max(3.0, float(named.group(1)) * 0.15):
            out.append(f'{film.name} 文件名写着 {named.group(1)} 秒，成片长 {clock(total)}，用户在文件夹里看到会以为拿错了版本。'
                       '文件名照成片的长度改（或者不写秒数），回话和交付记录里的名字一起改。')
        bare = NO_TEXT.search(task or '') and (not BARE_TOO.search(task or '') or BARE_NAME.search(film.stem))
        if bare and box is not None and (words := texts_in(box)):
            where = '；'.join(f'第 {short(s)} 秒「{t[:20]}」' for s, t in words[:4]) + (f' 等 {len(words)} 处' if len(words) > 4 else '')
            # 这一条和下面要无声那一条只退回成员，不对用户说：用户只提了片子里某一部分、后来改了口，软件都认不准
            out.append(f'{film.name} 画面上还有字：{where}。用户说了不要字幕、不要出字，去掉这些文字片段再出一版。')
        if wish['整片无声'] and sound and (box is None or silent(box) is not True):   # an all-silent track passes: the user hears nothing
            out.append(f'{film.name} 带着有声音的音轨。用户要无声的成片，出片时加 --without 声音轨，或去掉音轨再出一版。')
        if not SMALL_COPY.search(film.stem) and (got := shape(film)) and got[1] > got[0] and (i := loudness(box, film)) is not None \
                and not TALL_LOUD[0] <= i <= TALL_LOUD[1] and not wish['整片无声'] and not (i < TALL_LOUD[0] and held(box)):
            out.append(f'{film.name} 是竖屏，整体声音{"偏小" if i < TALL_LOUD[0] else "偏大"}（量到 {i:g} LUFS，竖屏短视频要在 -15.5 到 -12.5 之间，'
                       '平台上别的视频大多在 -14 上下）。出片时写 --loudness -14 再出一版。')
        rv = (proof or {}).get('review') if isinstance((proof or {}).get('review'), dict) else {}
        found, must = (proof or {}).get('findings'), rv.get('must')
        found = found if isinstance(found, list) else []
        rel = film.relative_to(work).as_posix()
        second = lambda v: v is None or type(v) in (int, float) and 0 <= v <= 1e6   # noqa: E731
        must = [i for i in must if isinstance(i, dict) and isinstance(i.get('say'), str) and i['say'].strip() and second(i.get('at')) and second(i.get('to'))
                and (rel, i.get('at'), i['say']) not in standing] if isinstance(must, list) else []   # 审片记录里有的，上面已经说了
        if must and any(d[0] == rel for d in dismissed):
            digest = review_log.sha(film)
            must = [i for i in must if (rel, digest, i.get('at'), i['say'], rv.get('by')) not in dismissed]
        left = (proof or {}).get('unchecked', [])   # 以前的记录没有这一项；坏了只当角标没核成，别的意见照退
        if wish_mark in ('去掉', '说不准') and 'mark' not in kinds and ((proof or {}).get('state') != 'done' or not isinstance(left, list) or 'mark' in left):
            reminders.append(f'请看一眼，四个角有没有台标、水印，软件没查成（{film.name}）。')
        out += [review_log.still_there(film.name, i, rv.get('by')) for i in must]
        for f in found:
            if not isinstance(f, dict) or not isinstance(f.get('kind', ''), str):
                continue
            if any(type(v) not in (int, float) or not 0 <= v <= 1e6 for v in (f.get('at', 0), f.get('to', 0)) if v is not None):
                continue
            if f.get('kind') in ('echo', 'boxed'):   # 字卡和字幕几乎重复；框的字和口播对不上
                line = f'{film.name}：{f.get("say")}'
                out.append(AddedCheck(line) if f.get('kind') == 'boxed' else repeated(film.name, f) or line)   # 框的那条是推断（意译、同音字都会对不上），宽档只提示
        rows = noticed.against(film.name, note, reply, times_said)
        differ += rows
        if box:
            note_compared(box, film.name, [text for _, text, _ in noticed.merged(note)], rows, job)
    out += notes()
    idle = [m for m in mates if isinstance(m, dict) and not m.get('asked') and REVIEW.search(f'{m.get("trade") or ""} {m.get("title") or ""}')]
    if idle:   # 交了整片，审片员一次没被问过
        m = idle[0]
        out.append(f'这件活交了成片，团队里的{m.get("title") or m.get("seat")}（{m.get("seat")}）一次都没请它看过。请它对着用户的原话看一遍'
                   f'（python .creator/kit/tool.py ask {m.get("seat")} "看 导出/成片名.mp4，核对……"），它说必须改的改好再交。')
    if (inner := INNER.search(reply or '')):   # 「能交，必须改 0 条」是审片员的内部说法
        out.append(f'回话里「{inner.group(0)}」是审片的内部说法，用户读不懂。说成「审片通过，没有必须改的」这样的大白话（和成片卡片旁边那一行同一句）。')
    for line in (reply or '').splitlines():
        named = mentioned(films, line) or films
        out.extend(AddedCheck(issue) for issue in length_issues(line, named, lengths, final=True))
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
        delivery_facts.unavailable('cut_unavailable', '软件没有查过这条成片，请自己看一遍。')
        said = []
    trace = delivery_facts.receipt(said)
    # 只读标准输出。能补的意见仍用原句，不能补的只告知用户，不重复发送逐条明细。
    notices = [told_only(row['message'], row['reason']) for row in trace['unchecked'] if not row['actionable']]
    if not trace['strict']:
        trace['advisories'] = [str(s) for s in said if isinstance(s, AddedCheck) and not getattr(s, 'run', '') and not isinstance(s, SureCheck)]
        said = [dict(said=str(s), fixable=True, sure=True) if isinstance(s, SureCheck) else dict(said=str(s), fixable=False)
                if isinstance(s, AddedCheck) and not getattr(s, 'run', '') else s for s in said]
    # 带补核命令的未核两档都算能改，和别的插件的同类项在那一次退回里并成一组
    said = [dict(said=str(s), fixable=True, run=s.run) if getattr(s, 'run', '') else dict(said=str(s), reread=s.few) if isinstance(s, Reread) else s for s in said]
    sys.stdout.buffer.write(json.dumps(said + notices, ensure_ascii=False).encode('utf-8'))
    sys.stderr.buffer.write(json.dumps(trace, ensure_ascii=False).encode('utf-8')+b'\n')
