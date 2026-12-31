"""cut：剪辑的活出片。AI 把剪法写进项目的 时间线/<集名>.json（用户点「剪辑」看到、能接着改的就是这一份），用这个插件出片：
成片放进 导出/，和用户在剪辑页上点导出是同一个导出器、同一套算式（shell/cut/export.cjs）。

出片要照剪辑页的画法画字，所以由软件自己的程序起一个不显示的窗口来做（shell/cut/headless.cjs）；程序的路径由软件放在环境变量
CREATOR_CUT_APP 里。请求、结果、那个程序自己的临时用户目录都放在这件活的草稿区里，做完删掉临时用户目录。

一次调用最多等 90 秒（插件约定：两分钟内返回）；没出完就回一个编号，用 later '@cut' wait 编号 在后台等到出完（@cut 加单引号：PowerShell 会把不加引号的 @cut 当成变量吃掉，bash 里加了也照样能用）。这件活被停下时（ctx 的 stopping）出片的程序一起停。
出成功以后：这一版时间线另存一份进 时间线/备份/（名字带成片的名字），时间线里有名字带「字幕」的文字轨时，这些字烧进画面，另写一份 .srt 放在成片旁边的 字幕/ 里、和成片同名（不和成片并排，免得播放器自动再叠一套）。"""
import argparse
import contextvars
import copy
import functools
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path

from .new_files import candidates, publish, save_text

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
FORMAT, DIR, BACKUP = 'creator-timeline', '时间线', '时间线/备份'
WAIT = 90             # 一次调用最多等几秒（底座跑一条命令常见的上限是 120 秒，留出余量）
IN_LATER = contextvars.ContextVar('cut_in_later', default=False)
CALL_END = None      # 墙上时间：这次调用最晚这时候回话（headless 带时限调插件时给，headless/plugins_ctl.py）；起出片前花的时间也算进去
WAIT_NOW = contextvars.ContextVar('cut_wait', default=WAIT)   # 这一次调用实际等几秒：核心按底座给 ctx['foreground_s'] 时更短（MiniMax Code 一条命令 60 秒就转后台）


HOLD_S = 6 * 3600     # 占着排队位子时最多等几秒：和 wait_hint 里写的「等了六小时」一致
STATE = '出片状态：'    # 每条出片回话的第一行都以它开头，机器按这一行判断，不用读后面的话


def holds_slot():
    """这条命令是不是包在重活排队里跑的（环境变量 CREATOR_CUT_HOLD=1，或上层进程是软件的排队工具；CREATOR_CUT_HOLD=0 关掉）。
    排队的位子在外层命令结束时放掉，而出片是另起的进程，前台等到时限就返回，位子放了出片还在写，后面的重活就和它撞在一起。
    包在排队里时前台一直等到出片结束（成功、失败、被停、进程没了都算结束），位子才放。"""
    flag = os.environ.get('CREATOR_CUT_HOLD')
    if flag in ('0', '1'):
        return flag == '1'
    try:
        import psutil
        return any('重活排队' in ' '.join(p.cmdline()) for p in psutil.Process().parents())   # a parent process is the queue tool
    except Exception:
        return False


def state_line(text, code):
    """出片回话第一行写明状态，给机器认：已出完 / 还在出片 / 成片已经写好还在量 / 没出成或没核实。"""
    if text.startswith(STATE):
        return text, code
    head = '已出完。' if code == 0 else '没出成或没核实。'
    return STATE + head + '\n' + text, code


def wait_limit(ctx):
    """这一次前台最多等几秒：WAIT，核心给了 foreground_s（这个底座一条命令最多等几秒）就取 min(WAIT, foreground_s - 5)，最少 10 秒。"""
    given = (ctx or {}).get('foreground_s')
    if isinstance(given, (int, float)) and not isinstance(given, bool) and math.isfinite(given):
        return max(10, min(WAIT, given - 5))
    return WAIT
LOUDNESS = -16.0      # 横屏和只出声音时，出片默认把整条声音调到的响度（LUFS），只加一个固定的分贝数，成片真峰值不过 -1 dBTP；和「响度」检查的 -18 到 -12 对得上
LOUDNESS_TALL = -14.0   # 竖屏（发抖音这类）默认；真峰值照样不过 -1 dBTP
RUNNING = []          # 起了还没收的程序：留着引用，出完再收（不留没人管的进程对象）
SPEC = Path(__file__).resolve().parents[2] / 'shell' / 'cut' / '时间线格式.md'   # 软件自带的格式说明，只读
PACKAGE = SPEC.parents[1] / 'package.json'   # 软件的版本号记在这里：做包和每次更新都换，窗口里显示的、发给软件的都是它
USAGE = ('用法：cut export 集名 [--name 成片名] [--height 短边像素] [--fps 帧率] [--from 秒 --to 秒] [--frame 宽x高] [--also 宽x高,…] [--fill blur|crop] [--bitrate 每秒多少兆] [--audio wav|mp3] [--draft] [--fast] [--replace] [--loudness 数|原样] [--without 轨,…] [--cpu]；cut wait（续做时查各版进度，长出片只按回话用 later \'@cut\' wait 编号 等一次）；cut wait 编号 --stop（只停止本次任务指定的导出，保留时间线和已保存的成片）；cut keep 集名；cut proof [编号或集名]（看交片自查：出片后软件自己量的字卡不动、字卡和字幕重复、重录没剪净、角上台标）；'
         'cut format（看时间线文件怎么写）。集名就是 时间线/ 里的文件名（不带 .json），也可以写 时间线/集名.json。\n'
         '--fps：成片每秒几帧，不写就照这一集时间线的帧率（建集时按素材定的）。写 60、30、25、24，或 23.976（也可以写 24000/1001），'
         '29.97、59.94 同理。不插帧也不混帧：成片每一帧取那一刻正在显示的素材帧。所以从 23.976 的时间线出 60 帧时，素材的一帧在成片里重复 2 次或 3 次（2、3 交替），'
         '画面和原片一样，但匀速移动的画面会有一点一顿一顿；讲帧率、演示一拍一这类片子要原片的节奏，就出和素材一样的帧率。\n'
         'cut export 集名 --check-tail 只查片尾的画面、配音和无声空档，不出片。\n'
         '还要交剪映草稿时，用 cut export 集名 --check-jianying 在出片前核对剪辑点，不改时间线。\n'
         '--variants 有字幕,无字幕,预览480 一次出多版，后两版可任选。--without t1 单独隐藏轨道。--draft --changed 只试看上次整片后改过的片段。\n'
         '--from 秒 --to 秒：只导时间线上这一段（比如 --from 125 --to 160，也可以写 2:05 和 2:40），给审片、预览用，不是成片，交给用户的成片要整片导出。'
         '只写 --from 就导到结尾。导出来的这一段从 0 秒开始，每一帧和整片导出时同一位置的那一帧一样；不写字幕文件，也不另存时间线。\n'
         '--frame 1080x1920：换个画幅出这一版，时间线文件不改。原画面整个等比放进新画幅，空出来的地方用同一画面放大模糊垫底（--fill crop 改成居中裁满）；'
         '字幕和文字按新画幅重新摆进安全区（四边各留 5%），放不下就等比缩小，不出画面。--also 1080x1920 是在原画幅这一版之后再多出一版（几版用逗号隔开），'
         '一条命令出横竖两版。手工摆过位置、大小、裁剪的画面片段，以及转了角度、在动的字，没法自动重排，回话里会列出来。\n'
         '--audio wav 或 --audio mp3：只出声音（修过的口播、有声书这类只交音频的活），wav 是 48 kHz 16 位双声道，mp3 按画质档的码率；'
         '响度照 --loudness（不写就是 -16，可以写原样），出完照样量静音和响度；算交付，放在「导出」里，字幕文件和时间线另存照常。\n'
         '--bitrate 8（也可以写 8M、8000k）：画面码率，每秒多少兆，0.5 到 100。用户点名要多大码率、要文件小一点或画质高一点时用；不写就按清晰度那张表定（竖屏 1080p 约 8 兆）。\n'
         '--fast：快出片，漫画格不带慢推（推拉），出得快一半左右，别的和成片一样；试看片本来就不带。交给用户的成片只在用户说了要快、或者不要推拉时才加；用户没说就加了，回话里要照实告诉用户这一版没带慢推。\n'
         '--draft：只出一份试看片，自己看效果用：放在这件活的草稿区（.creator/scratch/cut/编号/试看/），不进「导出」，分辨率比成片低一档，不写字幕、不另存时间线，'
         '不算交出去的文件，回话里也不要当成片提。看完觉得行，再不带 --draft 整片导出。\n'
         '同名：「导出」里已经有同名的成片时，默认不盖，这次存成 名字_2（_3…），回话会说存成了哪个名字；加 --replace 也会保留原件。'
         '时间线、写法、用到的素材和后期都没变，上一份也还在的，不另出，回上一次的结果；真要重出加 --replace。'
         '同一集同样画幅在这件活里已经整片出过 3 次，第 4 次起先不出，回和上一次整片出的那版差在哪几秒；只为看改过的几处就出 --draft --from --to 的一小段，'
         '确实要整片出（比如交给用户的最后一版）加 --again。'
         '已经交给过用户的那一份无论如何不盖。不要自己删成片、改名来腾名字。\n'
         '--cpu：旧写法，不用再加。这台电脑的显卡编码都用不了时，软件自动改用处理器编码出片（慢几倍），回话会说，照着告诉用户。')


class Bad(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        """argparse 的英文报错换成一句人话。"""
        m = re.search(r'the following arguments are required: (.*)', message)
        if m:
            words = {'target': '集名', 'job': '编号', 'op': '子命令'}
            raise Bad(f'参数写法不对：少写了{"、".join(words.get(x.strip(), x.strip()) for x in m[1].split(","))}。{USAGE}')
        m = re.search(r'unrecognized arguments: (.*)', message)
        if m:
            raise Bad(f'参数写法不对：不认识 {m[1].strip()}。{USAGE}')
        m = re.search(r'argument (\S+): (?:invalid choice|expected one argument|invalid \w+ value)', message)
        if m:
            raise Bad(('参数写法不对：没有这个子命令。' if m[1] == 'op' else f'参数写法不对：{m[1].split("/")[0]} 后面写的不对。') + USAGE)
        raise Bad(f'参数写法不对。{USAGE}')


def remembered_loudness():
    """用户确认过的记忆里的整片响度（记忆功能放的 CREATOR_PRESET_MEMORY 文件，{"全部": {"整片响度": -14.8}}）；没有、读不出、不在 -30 到 -5 之间都当没有。"""
    try:
        value = json.loads(Path(os.environ['CREATOR_PRESET_MEMORY']).read_text(encoding='utf-8'))['全部']['整片响度']
        return float(value) if not isinstance(value, bool) and -30 <= float(value) <= -5 else None
    except (KeyError, OSError, ValueError, TypeError):
        return None


def parser():
    p = Parser(prog='cut', add_help=False)
    sub = p.add_subparsers(dest='op', parser_class=lambda **kw: Parser(add_help=False, **kw))
    e = sub.add_parser('export')
    e.add_argument('target')
    e.add_argument('--name', default='')
    e.add_argument('--height', type=int, default=0)
    e.add_argument('--fps', default='')
    e.add_argument('--from', dest='start', default=None)
    e.add_argument('--to', dest='end', default=None)
    e.add_argument('--quality', choices=('standard', 'high', 'small'), default='standard')
    e.add_argument('--bitrate', default='')   # 画面码率，每秒多少兆：8、8M、8000k；不写照清晰度那张表
    e.add_argument('--codec', choices=('h264', 'hevc', 'h265'), default='h264')   # HEVC（H.265）
    e.add_argument('--format', choices=('mp4', 'mov'), default='mp4')
    e.add_argument('--loudness', default='')   # 不写：竖屏 -14，横屏和只出声音 -16
    e.add_argument('--audio', choices=('wav', 'mp3'), default=None)   # 只出声音
    e.add_argument('--frame', default='')   # 换画幅：1080x1920 这种
    e.add_argument('--variants', action='append')
    e.add_argument('--changed', action='store_true')
    e.add_argument('--check-tail', action='store_true')
    e.add_argument('--allow-tail', action='store_true')
    e.add_argument('--check-jianying', action='store_true')
    e.add_argument('--also', default='')    # 再多出几版别的画幅：1080x1920,1080x1080
    e.add_argument('--fill', choices=('blur', 'crop'), default='blur')
    e.add_argument('--replace', action='store_true')   # 重新导出，旧成片仍保留
    e.add_argument('--draft', action='store_true')   # 试看片：放草稿区、低一档分辨率、不算交付；漫画格不带慢推
    e.add_argument('--fast', action='store_true')   # 快出片：漫画格不带慢推（推拉），快一半左右；正式成片只在用户说了要快、不要推拉时用
    e.add_argument('--again', action='store_true')   # 这件活里同一集同样画幅已经整片出过 3 次，确实还要整片出
    e.add_argument('--cpu', action='store_true')   # 旧写法，留着不报错：显卡编码都用不了时出片的程序自动改用处理器，不用再加
    e.add_argument('--without', default='')   # 这一版不出的轨：t1 或 t1,a2
    e.add_argument('--keep-raw', default='')   # 有几秒该是处理过的画面、现在露着原画面，看过没问题或者用户就要原画面：写一句原因照出，交片时原样给用户看（raw_kept.py）
    w = sub.add_parser('wait', allow_abbrev=False)
    w.add_argument('job', nargs='?')
    w.add_argument('--stop', action='store_true')
    sub.add_parser('keep').add_argument('target')
    sub.add_parser('format')
    return p


def junction_or_link(path):
    """符号链接或 Windows 目录联接。Python 3.11 的 os.path 没有 isjunction，联接就看「挂载点」重解析标记，
    不看 0x400 那一位：OneDrive 占位文件也有它。"""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction:
        return bool(isjunction(path))
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003   # IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


def inside(work, rel):
    """工作目录里的一个位置；走到外面（.. 或链接指出去）就不认。"""
    target = Path(os.path.realpath(work / rel))
    root = Path(os.path.realpath(work))
    if target != root and root not in target.parents:
        raise Bad(f'{rel} 不在项目文件夹里。')
    return target


def timeline(work, given):
    """(相对路径, 绝对路径)：集名或 时间线/集名.json。"""
    rel = given.replace('\\', '/').strip().strip('/')
    if not rel.lower().endswith('.json'):
        rel = f'{DIR}/{rel}.json'
    if not rel.startswith(DIR + '/') or rel.startswith(BACKUP + '/'):
        raise Bad(f'时间线文件要在项目的「{DIR}」文件夹里（不是 {BACKUP}），比如 {DIR}/精华30秒.json，或者只写集名 精华30秒。')
    path = inside(work, rel)
    if not path.is_file():
        raise Bad(f'没有 {rel}。先把剪法写进这个文件（格式用 cut format 看），再出片。')
    return rel, path


def read(path, rel, *, raw=None):
    try:
        doc = json.loads((path.read_bytes() if raw is None else raw).decode('utf-8-sig'))
    except (OSError, ValueError) as error:
        raise Bad(f'{rel} 读不出来（{error}）。它要是一份完整的 JSON。')
    except RecursionError:   # 几千层套着的
        raise Bad(f'{rel} 读不出来（套了太多层）。它要是一份完整的时间线 JSON，看 时间线/备份/ 里有没有好的一份。') from None
    if not isinstance(doc, dict) or doc.get('format') != FORMAT or not isinstance(doc.get('tracks'), list):
        raise Bad(f'{rel} 不是时间线文件：顶层要有 "format": "{FORMAT}" 和 tracks（格式用 cut format 看）。')
    return doc


def problems(work, doc, *, selected=False, audio=False):
    """出片前能直接看出来的错：素材不在项目里、片段长度不对。重叠、超出素材长度这类软件自己会处理，不在这里拦。"""
    out, seen = [], set()
    for t in doc['tracks']:
        if not isinstance(t, dict) or t.get('kind') not in ('video', 'audio', 'text') or not isinstance(t.get('clips'), list):
            out.append('有一条轨道不对：kind 要是 video、audio、text 之一，clips 要是列表。')
            continue
        for c in t['clips']:
            if not isinstance(c, dict) or not isinstance(c.get('duration'), (int, float)) or c['duration'] <= 0:
                out.append(f'{t.get("name") or t["kind"]} 轨上有片段没有正的 duration（秒）。')
                continue
            media = c.get('media')
            key = media if isinstance(media, str) else repr(media)
            if t['kind'] != 'text' and not c.get('solid') and not (c.get('adjust') is True and not media) and key not in seen:   # 调节片段没有素材
                seen.add(key)
                if not isinstance(media, str) or not media or media.startswith('/') or re.match(r'^[A-Za-z]:', media) or '..' in media.split('/'):
                    out.append('素材要写项目文件夹里的相对路径，用 / 分隔。')
                # 选区和纯声音由导出器展开转场、倒放和后期替换后，按实际输入核对文件。
                elif not (selected or audio) and not (work / media).is_file():
                    out.append(f'素材不在项目里：{media}')
    fill = (doc.get('canvas') or {}).get('fill') if isinstance(doc.get('canvas'), dict) else None   # 背景图（cut canvas --fill）
    if not audio and isinstance(fill, dict) and fill.get('kind') == 'image' and not (isinstance(fill.get('media'), str) and '..' not in fill['media'].split('/') and (work / fill['media']).is_file()):
        out.append(f'背景图不在项目里：{fill.get("media")}（换一张用 cut canvas 集名 --fill 素材/图名.png，不要背景图写 --fill none）')
    return out


def frame(text, what):
    """--frame、--also 里的一个画幅：1080x1920（x、X、×、* 都认），回 (宽, 高)。"""
    m = re.fullmatch(r'\s*(\d{2,4})\s*[xX×*]\s*(\d{2,4})\s*', str(text))
    if not m or not (16 <= int(m[1]) <= 4096 and 16 <= int(m[2]) <= 4096):
        raise Bad(f'{what} 写成 宽x高，比如 1080x1920，每边 16 到 4096 像素（现在是 {text}）。')
    return int(m[1]) // 2 * 2, int(m[2]) // 2 * 2


def tall(doc, frame_given=''):
    """这一版是不是竖屏：写了 --frame 照它，没写照这一集的画布。"""
    m = re.fullmatch(r'\s*(\d+)\s*[xX×*]\s*(\d+)\s*', str(frame_given or ''))
    if m:
        return int(m[2]) > int(m[1])
    cv = doc.get('canvas') if isinstance(doc, dict) and isinstance(doc.get('canvas'), dict) else {}
    try:
        return float(cv.get('height') or 0) > float(cv.get('width') or 0) > 0
    except (TypeError, ValueError):
        return False


def shape(w, h):
    return '竖版' if h > w else '横版' if w > h else '方版'


def rate(text):
    """--fps：60、23.976、24000/1001 这类写法，回每秒几帧（1 到 120）；没写回 None。"""
    text = str(text or '').strip()
    if not text:
        return None
    m = re.fullmatch(r'(\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?', text)
    value = float(m[1]) / float(m[2]) if m and m[2] and float(m[2]) else float(m[1]) if m and not m[2] else None
    if value is None or not 1 <= value <= 120:
        raise Bad(f'--fps 写每秒几帧，1 到 120 之间，比如 60、30、23.976 或 24000/1001（现在是 {text}）。')
    return value


def bitrate(text):
    """--bitrate 写的画面码率，回每秒多少兆（0.5 到 100）；没写回 None。8、8M、8m、8000k 都认。"""
    t = str(text or '').strip().lower().replace('mbps', 'm').replace('kbps', 'k').replace(' ', '')
    if not t:
        return None
    m = re.fullmatch(r'(\d+(?:\.\d+)?)([mk]?)', t)
    if not m:
        raise Bad(f'--bitrate 写每秒多少兆，比如 --bitrate 8 或 --bitrate 8000k（现在写的是 {text}）。')
    v = float(m.group(1)) / (1000 if m.group(2) == 'k' else 1)
    if not 0.5 <= v <= 100:
        raise Bad(f'--bitrate 要在 0.5 到 100 兆之间（现在是 {v:g} 兆）。竖屏 1080p 一般 8 兆，4K 一般 35 兆。')
    return v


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


def asked(*args):
    """问 ffmpeg、ffprobe 一句，回它打出来的字；没起来、超过 20 秒没答完，回 None。"""
    try:
        return subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=20, creationflags=HIDE).stdout.decode('utf-8', 'replace')
    except (OSError, subprocess.SubprocessError):
        return None


@functools.lru_cache(maxsize=1)
def lost():
    """PATH 上这份 ffmpeg 是不是 6.x、7.x：只读 ts、mpg 里的一路时，照旧写 -ss 会跳错（出片那边的 lost 是同一件事）。"""
    found = re.search(r'version n?(\d+)\.', asked('ffmpeg', '-version') or '')
    return bool(found) and found[1] in ('6', '7')


@functools.lru_cache(maxsize=256)
def opening(path, stamp):
    """ts、mpg 从哪一刻开始，画面、第一条声音各比它晚多少秒：(开始, {'v': 秒, 'a': 秒})。问不出当成都从 0 开始。"""
    try:
        got = json.loads(asked('ffprobe', '-v', 'error', '-show_entries', 'format=start_time:stream=codec_type,start_time', '-of', 'json', path))
        at, late = float(got['format']['start_time']), {}
        for s in got['streams']:
            if s.get('codec_type') in ('video', 'audio') and str(s.get('start_time'))[:1].isdigit():
                late.setdefault(s['codec_type'][0], max(0.0, float(s['start_time']) - at))
        return at, late
    except (ValueError, KeyError, TypeError):
        return 0.0, {}


@functools.lru_cache(maxsize=1024)
def whole_before(path, stamp, at):
    """第 at 秒的画面要从哪个完整帧解起：回那个完整帧在第几秒。先往前看 12 秒，没有就看 24 秒、48 秒；一直到开头都没有，或者没问成，回 0：从头读慢一些，画面不会错。"""
    start, back = opening(path, stamp)[0], 12.0
    while True:
        rows = asked('ffprobe', '-v', 'error', '-select_streams', 'v:0', '-read_intervals', f'{start + max(0.0, at - back):.6f}%{start + at + 1:.6f}',
                     '-show_entries', 'packet=pts_time,flags', '-of', 'csv=p=0', path)
        if rows is None:
            return 0.0
        keys = [float(r.split(',')[0]) - start for r in rows.split() if re.match(r'\d+\.\d+,K', r)]
        keys = [k for k in keys if k <= at + 0.001]
        if keys or at <= back:
            return max(keys, default=0.0)
        back *= 2


def into(path, stamp, kind, at, begin):
    """从 ts、mpg 里只读一路（kind：v 画面，a 第一条声音），从第 begin 秒读起：(写在 -i 前面的参数, 第 at 秒落在读出来的第几秒)。
    要的那一路还没开始，或者离开头太近，就从头读、不写 -ss：这时哪一版 ffmpeg 都拿这一路自己的第一刻当第 0 秒。
    读声音还要等画面也开始了才跳：跳到画面开始以前，会落到画面的第一个完整帧，前面那截声音就没了。"""
    start, late = opening(path, stamp)
    if begin <= max(late.get('v', 0.0) if kind == 'a' else 0.0, late.get(kind, 0.0)) + 0.2:
        return [], at - late.get(kind, 0.0)
    return (['-seek_timestamp', '1', '-ss', f'{start + begin:.6f}'] if lost() else ['-ss', f'{begin:.6f}']), at - begin   # 绝对时刻只给会跳错的那几版：别的版本写了反而晚一截


def stamp_of(path):
    try:
        s = os.stat(path)
        return s.st_size, s.st_mtime_ns
    except OSError:
        return 0, 0


def see_from(path, at, length=None, digits=3):
    """从第 at 秒起读画面（给了 length 就只读这么多秒）：(写在 -i 前面的参数, 接在滤镜最前面的一截)，出来第 0 秒就是 at。
    这个输入只取画面，声音用 hear_from 另开一个。第二样是空的就是照旧直接跳，命令和以前一字不差（digits 是 -ss 写几位小数）；不空的自己带逗号，拼在别的滤镜前面，长度也由它管。
    ts、mpg 直接跳会落在两个完整帧中间，画面要到下一个完整帧才有，前面停住不动或者空着：先问好起点前面那个完整帧在哪，从它前面 1 秒读起，多读的截掉。
    带 B 帧的 flv 从最前面 0.2 秒里起，跳转会错过第一个完整帧：从头读，不写 -ss。"""
    at = max(0.0, round(at, 6))
    if loose(path):
        path, stamp = str(path), stamp_of(path)
        seek, skip = into(path, stamp, 'v', at, whole_before(path, stamp, at) - 1)
        seek = seek and ['-noaccurate_seek', *seek]
    elif at < 0.2 and is_flv(path):
        seek, skip = [], at
    else:
        return ['-ss', f'{at:.{digits}f}'], ''
    if skip < 0:   # 画面比起点晚开始：前面拿它的第一帧垫上。空着的话，9.0.2 切出来开头没有画面，补帧会把后面的画面整个提前
        return seek, f'tpad=start_mode=clone:start_duration={-skip:.6f},' + ('' if length is None else f'trim=end={length:.6f},')
    until = '' if length is None else f':end={skip + length:.6f}'
    return seek, f'trim=start={max(0.0, skip - 0.001):.6f}{until},setpts=PTS-({skip:.6f})/TB,'


def is_flv(path):
    try:
        with open(path, 'rb') as f:
            return f.read(3) == b'FLV'
    except OSError:
        return False


def hear_from(path, at, length=None):
    """从第 at 秒起读声音（给了 length 就只读这么多秒）：(写在 -i 前面的参数, 接在滤镜最前面的一截)，出来第 0 秒就是 at。
    新版 ffmpeg（9.0.2 量过）跳过去以后，解出来的第一包声音是丢掉的（AAC 最多二十几毫秒），起点正好落在那一包里，读到的就从后面开始。
    所以早跳 1 秒再按样本截准；不到 1.2 秒的从头读，不写 -ss（连 -ss 0 都会丢）。多出来的 0.2 秒是给带 B 帧的 flv 留的：跳到离开头太近的地方，ffmpeg 会错跳到一两秒以后。
    1 秒在什么采样率下都是整数个样本，截出来和直接跳落在同一个样本上。ts、mpg 也早跳 1 秒，跳法见 into。"""
    at = max(0.0, round(at, 6))
    if loose(path):
        seek, skip = into(str(path), stamp_of(path), 'a', at, at - 1)
    else:
        seek, skip = (['-ss', f'{at - 1:.6f}'], 1.0) if at > 1.2 else ([], at)
    until = '' if length is None else f':end={skip + length:.6f}'
    return seek, f'atrim=start={max(0.0, skip):.6f}{until},asetpts=PTS-round({skip:.6f}*SR)'


def when(text, what):
    """--from、--to：秒数（125、12.5），或 分:秒（2:05、2:05.5），或 时:分:秒。回秒。"""
    text = str(text).strip()
    m = re.fullmatch(r'(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)', text)
    if not m:
        raise Bad(f'{what} 写时间线上的秒数，比如 125 或 2:05（现在是 {text}）。')
    parts = [float(x) for x in m.groups() if x is not None]
    value = 0.0
    for x in parts:
        value = value * 60 + x
    return value


def short(v):
    return f'{v:.3f}'.rstrip('0').rstrip('.')


def clean(name):
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '', str(name))
    value = re.sub(r'^[\s.]+|[\s.]+$', '', value)[:80].rstrip(' .　')
    return '成片' if not value or re.fullmatch(r'(?i)con|prn|aux|nul|com[0-9]|lpt[0-9]', value) else value


def _backup(work, rel, data, why, current):
    """只保留一份内容相同的备份。路径由项目和集名生成，不接收窗口传来的输出路径。"""
    from . import history, saved_review, word_files
    root = word_files.root(work)
    parent = word_files.checked(root, DIR, True)[0]
    try:
        with saved_review.pin(parent):
            box = root / BACKUP
            box.mkdir(exist_ok=True)
            word_files.checked(root, BACKUP, True)
            with saved_review.pin(box):
                for old in box.glob('*.json'):
                    entry = f'{BACKUP}/{old.name}'
                    try:
                        if (word_files.checked(root, entry)[1].st_size == len(data)
                                and word_files.read(root, entry, len(data)) == data):
                            return entry, True
                    except (Bad, OSError):
                        continue
                stem = clean(f'{Path(rel).stem}_{why}')
                for dst in candidates(box / f'{stem}.json'):
                    if not current():
                        raise Bad('项目或集已变化，请重新选择。')
                    try:
                        history._create(dst, data)
                    except Bad:
                        if os.path.lexists(dst):
                            continue
                        raise
                    return f'{BACKUP}/{dst.name}', False
                raise Bad('同名备份太多。请先整理时间线里的备份。')
    except ValueError:
        raise Bad(word_files.UNSAFE) from None


def keep(work, rel, data, why):
    """整片导出后，保留本次导出使用的时间线快照。"""
    return _backup(work, rel, data, why, lambda: True)[0]


def keep_current(work, given, *, edit=None, current=lambda: True):
    """窗口与 cut keep 都读取磁盘原文，保存前再确认集、项目和内容。"""
    from . import history, live, word_files
    root = word_files.root(work)
    name, rel, path = history._episode(root, given)
    stale = '项目或集已变化，请重新选择。'
    if edit is not None and (given != rel or not isinstance(edit.get('hash'), str)):
        raise Bad(stale)
    try:
        with history._lock(root, name):
            data = word_files.read(root, rel, history.LIMIT)
            if edit is not None and hashlib.sha1(data).hexdigest() != edit['hash']:
                raise Bad(stale)
            revision = read(path, rel, raw=data).get('revision')
            why = f'第{revision}版' if isinstance(revision, int) else '改之前'

            def unchanged():
                return current() and word_files.read(root, rel, history.LIMIT) == data
            if not current():
                raise Bad(stale)
            file, duplicate = _backup(root, rel, data, why, unchanged)
            if duplicate and not unchanged():
                raise Bad(stale)
            return dict(file=file, duplicate=duplicate, source=rel)
    except live.Busy:
        raise Bad('这一集正在保存。请稍后再试。') from None


def stamp(seconds):
    ms = max(0, round(seconds * 1000))
    return f'{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}'


def seconds(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float('inf') else None


def subtitle_cues(doc):
    """要写进 .srt 的字：名字带「字幕」的文字轨上的片段，按 .srt 里的顺序排好（开始时间、长短、字），[(开始, 长短, 字, 片段)]。
    开始时间、长短读不成数的那一段不要。字幕折行的报告（wrap.py）用同一份，编号才和 .srt 里的一样。"""
    clips = []
    tracks = doc.get('tracks') if isinstance(doc, dict) else None
    for t in tracks if isinstance(tracks, list) else []:
        if isinstance(t, dict) and t.get('kind') == 'text' and '字幕' in str(t.get('name') or '') and t.get('hidden') is not True:
            for c in t.get('clips') if isinstance(t.get('clips'), list) else []:
                start, dur = (seconds(c.get('start')) or 0.0, seconds(c.get('duration'))) if isinstance(c, dict) else (0.0, None)
                if dur and dur > 0 and isinstance(c.get('text'), str) and c['text'].strip() and c.get('hidden') is not True:
                    lines = [x for x in c['text'].strip().splitlines() if x.strip()]   # 字里的空行会让 .srt 在这里断成两条，去掉
                    clips.append((max(0.0, start), dur, '\n'.join(lines), c))
    clips.sort(key=lambda x: x[:3])
    return clips


def subtitles(doc):
    """名字带「字幕」的文字轨上的字，按时间排好写成 .srt；没有这样的轨回 None。"""
    clips = subtitle_cues(doc)
    if not clips:
        return None
    return ''.join(f'{n}\n{stamp(start)} --> {stamp(start + dur)}\n{text}\n\n' for n, (start, dur, text, _) in enumerate(clips, 1))


def handed(work, names=(), ext="mp4"):
    """交给过用户的成片：各件活 result.json 里的 delivered（项目里的相对路径）。"""
    out = set()
    for f in (work / '.creator' / 'jobs').glob('*/result.json'):
        got = load(f) or {}
        out.update(str(x) for x in got.get('delivered') or [] if isinstance(x, str))
    # 后台按原字符串查保护名单，把这次请求中同一个文件的写法也列进去。
    keys = {os.path.normpath(p.replace('\\', '/')).casefold() for p in out}
    for name in names:
        wanted = f'导出/{name}.{ext}'
        if os.path.normpath(wanted).casefold() in keys:
            out.add(wanted)
        elif (work / wanted).is_file():
            for rel in list(out):
                try:
                    if (work / wanted).samefile(inside(work, rel)):
                        out.add(wanted)
                        break
                except (OSError, Bad, ValueError):
                    continue
    return sorted(out)


def naming(result):
    """同名的时候这次存成了什么、盖没盖，说给成员听。"""
    file, wanted = str(result.get('file') or ''), str(result.get('wanted') or '')
    if result.get('variant') and wanted and wanted != file:
        return [f'已保留旧文件，这一版另存为 {file}。']
    if result.get('replaced'):
        return [f'已覆盖：{file} 换成了这次出的（原来那一份没交给过用户）。']
    if not wanted or wanted == file:
        return []
    why = ('它已经交给过用户，不能盖掉，' if result.get('protectedName') else '要盖的那一份正被别的程序打开着，换不了，' if result.get('locked')
           else '保留了已有的成片，')
    return [f'「导出」里已经有同名的 {Path(wanted).name}，{why}这次存成了 {Path(file).name}。不要自己删成片、改名来腾名字。']


def program():
    try:
        app = json.loads(os.environ.get('CREATOR_CUT_APP') or 'null')
    except ValueError:
        app = None
    if not (isinstance(app, list) and app and all(isinstance(a, str) and a for a in app)):
        raise Bad('这次找不到软件自己的程序，出不了片（软件从别的地方起的核心）。请用户在软件里打开这个项目再让你出片；这一次可以先照旧用 ffmpeg 出，回话里说清剪辑里没有这一版。')
    return app


def alive(pid):
    if os.name == 'nt':
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, int(pid))   # 只查状态
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return bool(ok) and code.value == 259   # 还在跑
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def kill(pid):
    """结束出片的程序和它起的 ffmpeg（只按自己起的那个进程号）。"""
    try:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(int(pid)), '/T', '/F'], capture_output=True, creationflags=HIDE, timeout=30)
        else:
            os.kill(int(pid), 15)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


SLACK = 500   # 毫秒：pid.txt 是起了程序以后才写的，出片的程序一定比它起得早；留一点余量给两个钟的颗粒


def ours(box, pid):
    """这个进程号还是这次出片的程序（Windows 会把用完的进程号给别的程序）。读得到这个进程是什么时候起的（Windows 上），
    就先看它是不是在 pid.txt 写下以前起的：后来拿到这个进程号的程序一定起得更晚，结果里写的进程号再对也不算（出片的程序死了、
    号给了别的程序，cut wait 原来会把那个程序当成还在出片，一直等下去）。再看它写的结果里带不带同一个进程号；
    结果一时读不到（它换名写结果的那一下，Windows 上去读会被拒）或者还没写时，只凭起的时间认。
    原来只看结果、读不到就当成别人的程序，cut wait 会在出片还在跑的时候误报中断。"""
    if not pid:
        return False
    began = started(pid)
    try:
        noted = (box / 'pid.txt').stat().st_mtime * 1000
    except OSError:
        noted = None
    if began is not None and noted is not None and began > noted + SLACK:
        return False
    pids = [r.get('pid') for r in results(box) if r.get('pid')]
    if pids:
        return pid in pids
    return began is not None and noted is not None


END = ('done', 'failed', 'stopped')   # 结果里这几种 state 是出片的程序最后写的那一下
GRACE = 25   # 停出片时先等它自己收拾（停 ffmpeg、删 导出/ 里的临时文件夹、写结果）最多几秒，等不到再强行结束
TMP = '.creator-export-'   # 导出器在 导出/ 里放临时文件的文件夹名开头（shell/cut/export.cjs）


def stop(work, box, pid, proc=None):
    """停掉这次出片：先在请求旁边放 stop.txt 请它自己停（出片的程序会停掉 ffmpeg、删掉 导出/ 里的临时文件夹、写结果再退出），
    GRACE 秒还没退才结束那棵进程树（只在进程号还是它的时候）；退了以后删它的临时用户目录，再把 导出/ 里没人要的临时文件夹扫一遍。"""
    def running():
        return proc.poll() is None if proc is not None else alive(pid) and ours(box, pid)
    if running():
        try:
            from . import export_status as status
            status.write(box, 'stop.txt', b'stop')
        except OSError:
            pass
        deadline = time.time() + GRACE
        while running() and time.time() < deadline:
            time.sleep(0.2)
        if running():
            kill(pid)
        for _ in range(50):
            if not running():
                break
            time.sleep(0.2)
    shutil.rmtree(box / 'profile', ignore_errors=True)
    leftovers(work)


def started(pid):
    """进程是什么时候起的（毫秒，和 Date.now() 同一个钟）；读不到回 None。用来认出进程号已经给了后来的程序。"""
    if os.name != 'nt':
        return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return None
    try:
        t = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *[ctypes.byref(x) for x in t]):
            return None
        return ((t[0].dwHighDateTime << 32 | t[0].dwLowDateTime) - 116444736000000000) / 10000
    finally:
        kernel.CloseHandle(handle)


def image(pid):
    """进程的程序文件名（小写，只要文件名）；读不到回空串。"""
    if os.name != 'nt':
        return ''
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return ''
    try:
        buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        return os.path.basename(buf.value).lower() if kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ''
    finally:
        kernel.CloseHandle(handle)


def _stop_ffmpeg(pid, birth, at):
    # 持有同一个句柄核对并停止，期间号码即使被重用也不会指向别的进程。
    if os.name != 'nt' or not 0 < pid < 2**32 or birth < (at - 1000) * 10000 + 116444736000000000:
        return
    import ctypes
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    handle = k.OpenProcess(0x1001, False, pid)
    if not handle:
        return
    try:
        times = [ctypes.c_ulonglong() for _ in range(4)]
        buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        if (k.GetProcessTimes(handle, *map(ctypes.byref, times)) and times[0].value == birth
                and k.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
                and os.path.basename(buf.value).lower().startswith('ffmpeg')):
            k.TerminateProcess(handle, 1)
    finally:
        k.CloseHandle(handle)


def orphans(folder, at):
    """旧记录只有号码，无法确认身份时不结束进程。"""
    try:
        for row in (folder / 'ffmpeg.pids').read_text(encoding='utf-8', errors='replace').splitlines():
            m = re.fullmatch(r'([0-9]{1,10}):([0-9]{18,19})', row)
            if m:
                _stop_ffmpeg(int(m[1]), int(m[2]), at)
    except OSError:
        pass


def leftovers(work):
    """导出/ 里没人要的临时文件夹（出片被强行结束、软件被关时留下的 .creator-export-…）删掉，回删了几个。
    写下它的程序（owner.txt 里的进程号）已经不在、或者那个进程号现在是后来起的别的程序，才算没人要；
    还在导出的不动；没有 owner.txt 的放了一小时以上才删。只删 导出/ 这一层里、真在项目里的文件夹，不跟链接出去。"""
    try:
        root = Path(os.path.realpath(work))
        box = root / '导出'
        items = list(box.iterdir()) if box.is_dir() else []
    except OSError:
        return 0
    gone = 0
    for d in items:
        try:
            if not d.name.startswith(TMP) or junction_or_link(d) or not d.is_dir():
                continue
            if Path(os.path.realpath(d)).parent != Path(os.path.realpath(box)) or root not in Path(os.path.realpath(d)).parents:
                continue
            try:
                m = re.match(r'creator-export pid=(\d+) at=(\d+)', (d / 'owner.txt').read_text(encoding='utf-8', errors='replace'))
            except OSError:
                m = None
                if time.time() - d.stat().st_mtime < 3600:
                    continue
            if m:
                pid, at = int(m[1]), int(m[2])
                if alive(pid):
                    began = started(pid)
                    if began is None or began <= at + 1000:
                        continue   # 还是那个程序，还在导
                orphans(d, at)
            for _ in range(20):   # 刚结束的 ffmpeg 放开文件要一会儿
                shutil.rmtree(d, ignore_errors=True)
                if not d.exists():
                    break
                time.sleep(0.25)
            gone += not d.exists()
        except OSError:
            continue
    return gone


def watch(work, box, pid, proc, stopping):
    """cut export 先回了编号以后，台子这边接着看：这件活被停下就停掉出片（later @cut wait 那个进程管不到台子起的这个程序）。"""
    while proc.poll() is None:
        if stopping():
            stop(work, box, pid, proc)
            return
        time.sleep(1)


def final(box):
    """最后那一下的结果：result.json，或者它没换成名时留在旁边的临时文件（Windows 上有程序正读着 result.json 时换名会失败）。"""
    seen = results(box)
    return next((r for r in seen if r.get('state') in END), seen[0])


def results(box):
    """result.json 和它旁边没换成名的临时文件里的结果，result.json 在最前；读不到的算空的。"""
    return [settled(box / 'result.json') or {}, *[load(p) or {} for p in sorted(box.glob('result.json.*.tmp'))]]


def settled(path, tries=8):
    """读出片的程序写的结果。它换名写这个文件的那一下，Windows 上去读会被拒（PermissionError；一边换名一边读，试下来一成的读被拒），
    就隔 0.05 秒再读，几次都读不到才算读不到。文件不在直接回 None。"""
    for n in range(tries):
        try:
            got = json.loads(path.read_text(encoding='utf-8'))
            return got if isinstance(got, dict) else None
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            if n + 1 < tries:
                time.sleep(0.05)
    return None


def load(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def without(doc, given):
    """cut export --without：这一版不出的轨（轨号或轨名，逗号隔开），在出片用的那一份里标成隐藏、静音，时间线文件不动。
    带字幕版和无字幕版常要一起出，原来只能删了字幕出片、出完再放回去。回 (改过的那一份, [轨的说法])。"""
    tracks = [t for t in doc.get('tracks') or [] if isinstance(t, dict)]
    picked, said = [], []
    for want in [x.strip() for x in re.split(r'[,，、]', str(given)) if x.strip()]:
        if not any(want in (x.get('id'), x.get('name')) for x in tracks):
            have = '、'.join(f'{x.get("id")}「{x.get("name")}」' if x.get('name') else str(x.get('id')) for x in tracks)
            raise Bad(f'--without 写这一集里的轨号或轨名，没有 {want}。现有的轨：{have}。')
        from .ops import track_of
        t = track_of(doc, want)
        if t.get('id') not in picked:
            picked.append(t.get('id'))
            said.append(f'{t.get("id")}「{t.get("name")}」' if t.get('name') else str(t.get('id')))
    if not picked:
        raise Bad('--without 后面写这一版不出的轨，比如 --without t1。')
    out = copy.deepcopy(doc)
    for t in out.get('tracks') or []:
        if isinstance(t, dict) and t.get('id') in picked:
            t['hidden'], t['muted'] = True, True
    return out, said


# 原来 --cpu 要用户在这件活里说过可以才出片（cpu_allowed），拿掉了：没有独立显卡的电脑上成员出不了成片。
# 要有回退：显卡编码都用不了时出片的程序自动改用处理器编码，不用先问，
# 出片中、出完的回话说清这一遍是处理器出的、会慢，成员照着告诉用户。
def cpu_said(result, running=False):
    """这一遍用的是处理器编码（出片的程序回 encoder 是 libx264）：回给成员的一句；不是就回空。"""
    if not isinstance(result, dict):
        return []
    if old := [x for x in result.get('switched') or [] if isinstance(x, str)]:   # 编到一半断了、换了一种从头出完的
        how = '处理器编码，所以慢一些' if result.get('encoder') == 'libx264' else str(result.get('encoder'))
        return [f'出到一半 {"、".join(old)} 自己出错断了，软件已经自动换成{" " if how.startswith("h264") else ""}{how}，画面从头出了一遍，清晰度、尺寸和帧率不受影响。回话里跟用户说一句。']
    if result.get('encoder') != 'libx264':
        return []
    if running:
        return ['这台电脑没有能用的显卡编码，这一遍软件自动改用处理器编码在出，比显卡慢几倍，出片期间电脑会卡一些。跟用户说一句在用处理器出、会慢，不用问要不要。']
    took = result.get('seconds')
    took = f'，{short(float(took))} 秒出完' if type(took) in (int, float) and took >= 0 else ''
    return [f'这一遍是处理器编码出的（这台电脑没有能用的显卡编码，软件自动改用了处理器{took}），比显卡慢，清晰度、尺寸和帧率不受影响。回话里告诉用户这次是用处理器出的，所以慢。']


def wait_hint(job):
    if IN_LATER.get():
        return '软件已等待六小时，最终结果未核。请用 cut wait 核对原编号，别重复出片。'
    return ('只运行下面这条命令一次。收到软件接手的确认后就可以结束这一轮，完成时软件会带结果叫你继续。'
            '即使外层用了 run_in_background，也不用再查 job_output 或重发 export。'
            f"\npython .creator/kit/tool.py later '@cut' wait {job}")


class VideoEstimate:
    """只估当前画面阶段。导出器的画面阶段占进度 5% 到 97%，后面还有封装和自查。"""
    def __init__(self):
        self.first = self.latest = None

    def observe(self, result, now):
        pct = result.get('percent')
        if (result.get('state') != 'running' or result.get('stage') != 'video'
                or type(pct) not in (float, int) or not 5 <= pct < 97):
            self.first = self.latest = None
        elif self.latest is None or pct < self.latest[1]:
            self.first = self.latest = (now, pct)
        elif pct > self.latest[1]:
            self.latest = (now, pct)

    def hint(self, now):
        if self.latest:
            elapsed = self.latest[0] - self.first[0]
            moved = self.latest[1] - self.first[1]
            if elapsed >= 3 and moved >= 1 and now - self.latest[0] <= 3:
                seconds_left = math.ceil((97 - self.latest[1]) * elapsed / moved)
                return f'按当前速度，画面还需约 {seconds_left} 秒，另有封装和检查。'
        return '剩余时间未核。'


# 快出片（出片慢）：漫画格的推拉逐帧做透视占出片一半时间。试看片默认不带；交给用户的正式成片照旧带，用户说了要快、不要推拉才用 --fast。
# 用户没说就加了：照出（时限快到了的时候有用），但成员要在回话里照实说，软件把这一句记进这件活的 missed。没有 heard（命令行自己调）照旧放行
FAST_SAID = re.compile(r'快(?:一点|点|些)?出|出快|赶时间|来不及|不(?:要|用|带|加)[^，。,.!！?？]{0,4}(?:推拉|慢推|推镜|缩放|动效|动起来|动)|别(?:推拉|动)|(?:推拉|慢推|动效)[^，。,.!！?？]{0,3}(?:不要|不用|去掉|拿掉)')
FAST_UNASKED = ('这一版是快出片（加了 --fast），漫画格没带慢推，可用户在这件活里没说过要快或者不要推拉。回话里要对用户照实说：'
                '「这一版为了赶时间没带慢推，要带的话我再出一遍。」软件已经把这件事记进这件活的记录。')


def fast_allowed(ctx):
    heard = (ctx or {}).get('heard')
    return not callable(heard) or any(FAST_SAID.search(said or '') for said, _ in heard())


def motion_said(result, request):
    """这一版的漫画格带没带慢推，用大白话一句；时间线里没有在动的漫画格就不说。"""
    m = result.get('motion') if isinstance(result.get('motion'), dict) else {}
    if not m.get('panels'):
        return []
    if m.get('pinned'):
        why = '试看片默认这样' if request.get('draft') else '这一版是快出片（--fast）'
        return [f'这一版漫画格没带慢推（推拉），{m["pinned"]} 格都停在各自开头那一刻的样子，{why}；字、字幕、时长、声音和带慢推的成片一模一样。'
                + ('' if request.get('draft') else '交给用户时要说这一版没带慢推。')]
    return [f'这一版漫画格带慢推（{m["panels"]} 格在推拉）。']


VERSIONED = re.compile(r'^(.*?)[_\-\s]*v(\d+)$', re.I)   # 成片名末尾的版本号：X_v1、X-v2、X v3（和核心认新旧版本的写法一样）


SUBTITLES = {'.srt', '.vtt', '.ass', '.lrc'}
SHELVED = {'.mp4', '.mov', '.m4v', '.mkv', '.webm', *SUBTITLES}   # 只挪成片和它的字幕


def linked(path):
    """链接或目录联接（成员不用管理员就能建目录联接）。"""
    return path.is_symlink() or bool(getattr(path, 'is_junction', lambda: False)())


# 名字比旧的多出一截（精华_v1 → 精华_字幕拉长_v2），那一截说得清改了片子的哪里，才是同一条片子的下一版。竖版、花絮、第二天、英文配音说的都是另一条；
# 认不准的也当另一条，两份都留在「导出」里：多留一份看得见，把用户的正片搬走他会以为丢了。
PART = ('字幕|标题|片头|片尾|片名|开头|结尾|音乐|配乐|bgm|声音|原声|音量|响度|人声|口播|配音|旁白|音效|画面|镜头|空镜|颜色|调色|节奏|转场|时长|封面|水印|角标|贴纸|动画|特效|'
        '字体|字号|错字|错别字|停顿|气口|黑边|黑屏|黑场')
HOW = '改|换|修|调|加|减|删|去|补|拉长|延长|缩短|剪短|压低|提高|提前|推后|放大|缩小|挪|对齐|统一|重新|重[做配录排调]|[大小轻响快慢紧松亮暗淡长短高低]一?[点些]'
EDITED = re.compile(rf'(?!.*(?:[竖横方版]|花絮|预告|预览|(?:去|删|加)[掉上了]?字幕$|字幕[去删]掉?$))(?:再?(?:{HOW})[掉上了正]?(?:一下)?(?:{PART}).{{0,8}}'
                    rf'|(?:{PART})(?:位置|颜色|大小|样式|整体|往[上下左右前后]|都|再|重新)?(?:{HOW}).{{0,8}})'
                    r'|(?:新|定|终|最终|改|修|修改|修正|修订|精修)[版稿]|修改|修正|返工|重剪|重做|重出|重导|最终|final|fix(?:ed)?', re.I)


def next_of(base, old):
    """base 这个名字是不是 old 那条片子的下一版（都不带版本号、都是小写）。"""
    return base == old or base.startswith(old + '_') and all(EDITED.fullmatch(x) for x in base[len(old) + 1:].split('_'))


def film_sizes(box):
    """以前出过的成片各多宽多高：{不带后缀的小写名字: (宽, 高)}，照出片记录。box 是这一次的记录，别次的和它并排。"""
    sizes = {}
    try:
        for b in sorted(box.parent.iterdir(), key=lambda b: b.stat().st_mtime):
            r = final(b)
            if r.get('ok') is True and isinstance(r.get('file'), str) and Path(r['file']).suffix.lower() in SHELVED and all(isinstance(r.get(k), (int, float)) and r[k] > 0 for k in ('width', 'height')):
                sizes[Path(r['file']).stem.casefold()] = (r['width'], r['height'])
    except (OSError, ValueError):
        pass
    return sizes


def shelve_older(work, rel, sizes=None):
    """「导出」里同一条成片更早的版本（X_v1 旁边出了 X_v2、X_某处改了_v2），连同同名的字幕（字幕挪进 导出/旧版/字幕/），挪进 导出/旧版/，不删：
    留在导出里和新版并排，用户分不清交哪条。只挪成片和字幕；导出、导出/旧版 是链接或目录联接、指到项目外的一律不挪
    （成员把 旧版 建成指到项目外的目录联接，就能借出片把文件搬出去）；重名的放不下就留在原处。回挪了哪些。
    sizes 是各条成片的宽高（见 film_sizes）：画幅和这一版不一样的（横版旁边出竖版）不是旧版，不挪。"""
    work = Path(work)
    path, out = work / rel, work / '导出'
    m = VERSIONED.match(path.stem)
    if not m or path.parent != out or linked(out) or not out.is_dir() or Path(os.path.realpath(out)) != Path(os.path.realpath(work)) / '导出':
        return []
    # 其他集也可能拿旧版继续剪。读不全时不自动挪文件。
    used = set()
    pending = [work / DIR]
    try:
        while pending:
            folder = pending.pop()
            if linked(folder):
                return []
            for p in folder.iterdir():
                if p == work / BACKUP or p == work / DIR / '处理过的素材':
                    continue
                if linked(p):
                    return []
                if p.is_dir():
                    pending.append(p)
                elif p.suffix.lower() == '.json':
                    doc = read(p, p.name)
                    used.update(inside(work, m).as_posix().casefold() for m in media_used(doc))
    except (Bad, OSError, ValueError, TypeError):
        return []
    shelf = out / '旧版'
    if os.path.lexists(shelf) and (linked(shelf) or not shelf.is_dir()):
        return []
    from .delivery_facts import SUB_DIR
    base, n, moved = m.group(1).casefold(), int(m.group(2)), []
    subs = out / SUB_DIR   # 字幕烧进画面的成片，字幕文件在 导出/字幕/ 里；旧版的挪进 导出/旧版/字幕/，同样不和旧成片并排同名
    mine = (sizes or {}).get(path.stem.casefold())

    def other_shape(stem):
        old = (sizes or {}).get(stem.casefold())
        return bool(mine and old) and abs(mine[0] * old[1] - mine[1] * old[0]) > 0.01 * mine[0] * old[1]
    plain = lambda d, up: not linked(d) and d.is_dir() and Path(os.path.realpath(d)) == Path(os.path.realpath(up)) / d.name   # noqa: E731
    for other in [*sorted(out.iterdir()), *(sorted(subs.iterdir()) if plain(subs, out) else [])]:
        o = VERSIONED.match(other.stem) if other.suffix.lower() in SHELVED and not linked(other) and other.is_file() else None
        if not o or int(o.group(2)) >= n or not next_of(base, o.group(1).casefold()) or other_shape(other.stem):
            continue
        if other.resolve().as_posix().casefold() in used:
            continue
        film = other.suffix.lower() not in SUBTITLES
        try:
            shelf.mkdir(exist_ok=True)
            if linked(shelf) or Path(os.path.realpath(shelf)) != Path(os.path.realpath(out)) / '旧版':
                break
            dest = shelf if film else shelf / SUB_DIR
            if not film:
                dest.mkdir(exist_ok=True)
                if not plain(dest, shelf):
                    continue
            target = publish(other, dest / other.name)
            moved.append(target.relative_to(shelf).as_posix())
        except OSError:   # 正开着、被占着：留在原处
            continue
    return moved


VARIANTS = ('有字幕', '无字幕', '预览480')


def variant_options(a, doc):
    if a.variants is None and not a.changed:
        return None
    errors = []
    flags = ('audio', 'also', 'without', 'replace', 'start', 'end')
    if a.changed:
        flags += ('variants',)
        if not a.draft:
            errors.append('只看改动要加 --draft。')
    else:
        flags += ('draft',)
    for key in flags:
        value = getattr(a, key)
        if value is not None and value != '' and value is not False:
            flag = {'start': 'from', 'end': 'to'}.get(key, key)
            errors.append(f'请去掉 --{flag} {value if value is not True else ""}。')
    selected = []
    if not a.changed:
        for i, item in enumerate(a.variants, 1):
            for j, raw in enumerate(re.split('[,，]', item), 1):
                v = raw.strip()
                if v not in VARIANTS or v in selected:
                    errors.append(f'--variants 第 {i} 组第 {j} 项「{raw}」{"重复" if v in selected else "不认识"}。')
                selected.append(v)
        if '有字幕' not in selected or not set(selected).intersection(VARIANTS[1:]):
            errors.append('请保留有字幕主版，再选无字幕或预览480，或两版都选。')
        if not subtitle_cues(doc):
            errors.append('无字幕版需要先有字幕轨，当前没有。请把可见的字幕文字轨命名为「字幕」，并放入字幕。'
                          if '无字幕' in selected else '有字幕版缺少可见字幕。请在「字幕」文字轨放入字幕。')
    if errors:
        fix = '--draft --changed' if a.changed else '--variants 有字幕,无字幕,预览480'
        raise Bad('未核。' + '\n'.join(errors) + f'\n改好后运行 cut export "{a.target}" {fix}')
    return [v for v in VARIANTS if v in selected] or None


def plain_export_path(work, rel, directory=False, optional=False):
    """在 realpath 之前逐层检查。目录联接即使仍指向本项目也拒绝。"""
    import stat
    path = work / rel
    if (Path(rel).anchor or not path.is_relative_to(work) or '..' in path.parts or
            any(':' in part or part.endswith((' ', '.')) for part in path.relative_to(work).parts)):
        raise Bad(f'未核。请改用项目内的普通路径，当前是 {rel}。')
    for part in [*reversed(path.parents), path]:
        try:
            st = part.lstat()
        except FileNotFoundError:
            if optional and part != work and part.is_relative_to(work):
                return
            raise Bad(f'未核。请先补齐项目内的 {rel}。') from None
        if (getattr(st, 'st_file_attributes', 0) & 0x400 or
                not (stat.S_ISDIR(st.st_mode) if directory or part != path else
                     stat.S_ISREG(st.st_mode) and st.st_nlink == 1)):
            if part == path and not directory and stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
                from .link_words import two_names
                raise Bad(two_names(rel))
            raise Bad(f'未核。{rel} 含链接或文件类型不对，请换成项目内的普通文件和目录。')


def changed_ranges(work, scratch, rel, framed, piece, doc, now):
    made = full_exports(work, scratch, rel, framed, piece)
    base = next((b for _, b, _ in reversed(made) if not (load(b / 'request.json') or {}).get('without')), None)
    from . import export_status as status
    fix = f'请先运行 cut export "{Path(rel).stem}" 保存整片基准。'
    if base is None:
        raise Bad('未核。缺少同一任务同画幅的整片记录。' + fix)
    try:
        request, version = status.record(work, base)
        raw = status.safe.read(base / 'timeline.json', status.LIMIT)
        status.safe.require(status.digest(raw) == version and request.get('file') == rel
                            and request.get('piece') == piece and request.get('frame') == framed)
        old = status.safe.obj(raw)
    except status.ERRORS:
        raise Bad('未核。整片快照与原出片记录不一致，不能确定改了哪几秒。' + fix) from None
    if any(not isinstance(t, dict) or not isinstance(t.get('clips'), list) or
           any(not isinstance(c, dict) for c in t['clips']) for t in old['tracks']):
        raise Bad('未核。整片记录缺少轨道或片段。' + fix)
    previous = load(base / 'sources.json')
    if (not isinstance(previous, dict) or not isinstance(previous.get('media'), dict)
            or set(previous['media']) != media_used(old) or any(v is None for v in previous['media'].values())):
        raise Bad('未核。上次的素材记录不完整。' + fix)
    invalid = []
    for label, snapshot in (('整片快照', old), ('当前时间线', doc)):
        tracks = snapshot['tracks']
        for track in tracks:
            for c in track['clips']:
                for key, value in (('start', c.get('start', 0)), ('duration', c.get('duration'))):
                    if (type(value) not in (float, int) or not math.isfinite(value)
                            or value < 0 or (key == 'duration' and value == 0)):
                        invalid.append(f'{label}的轨道 {track.get("id")} 片段 {c.get("id")} 的 {key} 写成了 {value!r}。')
        ids = [c.get('id') for t in tracks for c in t['clips']]
        tids = [t.get('id') for t in tracks]
        if any(not all(isinstance(i, str) and i for i in group) or len(set(group)) != len(group)
               for group in (ids, tids)):
            raise Bad('未核。请给每条轨和每个片段填写唯一的 id。' + fix)
    if invalid:
        raise Bad('未核。' + '\n'.join(invalid) + '\n请用 cut show 核对。起点要填不小于零的秒数，时长要填大于零的秒数。')
    media, note = changed_media(base, now, doc)
    if note:
        raise Bad('未核。' + note + fix)
    before = [t['id'] for t in old['tracks']]
    after = [t['id'] for t in doc['tracks']]
    if [i for i in before if i in after] != [i for i in after if i in before]:
        raise Bad('未核。轨道顺序变了，无法确定局部范围。' + fix)
    total = max((v[2] for v in clip_spans(doc).values()), default=0)
    spans = changed_spans(old, doc, gap=0) + [[a, b] for a, b, _ in media]
    ranges = []
    for a, b in sorted(spans):
        a, b = max(0, a), min(total, b)
        if b <= a:
            continue
        if ranges and a <= ranges[-1][1]:
            ranges[-1][1] = max(ranges[-1][1], b)
        else:
            ranges.append([a, b])
    previous_end = max((v[2] for v in clip_spans(old).values()), default=0)
    if not ranges and previous_end > total:
        check = (f'看新片尾请运行 cut export "{Path(rel).stem}" --draft --from {max(0, total - 1):.6f} --to {total:.6f}。'
                 if total else '请先用 cut show 确认还要保留哪些片段。')
        raise Bad(f'片尾从 {previous_end:g} 秒缩短到 {total:g} 秒。删掉的部分已经没有画面可供试看，本次没有出片。' + check)
    if ranges == [[0, total]]:
        raise Bad('未核。改动涉及全片，未自动重出。要看整片请用 --draft。')
    return ranges


def export(work, scratch, a, stopping=None, piece=None):
    if getattr(a, 'codec', 'h264') in ('hevc', 'h265') and (getattr(a, 'variants', None) is not None or a.audio or a.check_tail):
        raise Bad('--codec hevc 只给整片或一段画面用，不能和 --variants、--audio、--check-tail 一起写。先不带 --codec 出多版，或单独再出一份 HEVC。')
    strict = getattr(a, 'variants', None) is not None or getattr(a, 'changed', False)
    if strict and not a.check_tail:
        plain_export_path(work, f'{scratch}/cut', True, True)
        plain_export_path(work, '导出', True, True)
        plain_export_path(work, BACKUP, True, True)
        plain_export_path(work, POST, True, True)
        for here, dirs, files in os.walk(work / POST):
            for child in dirs + files:
                plain_export_path(work, (Path(here) / child).relative_to(work), child in dirs)
        # 旧记录会参与去重和草稿对比，不能沿链接读取。
        history_dir = work / scratch / 'cut'
        if history_dir.is_dir():
            for prior_box in history_dir.iterdir():
                if not re.fullmatch('[0-9a-f]{8}', prior_box.name):
                    continue
                plain_export_path(work, prior_box.relative_to(work), True)
                for entry in prior_box.iterdir():
                    if entry.name in ('request.json', 'timeline.json', 'sources.json', 'result.json', 'done.txt', 'pid.txt') or entry.name.startswith('result.json.'):
                        plain_export_path(work, entry.relative_to(work), optional=True)
    from . import export_status as status
    given = a.target.replace('\\', '/').strip().strip('/')
    expected = given if given.lower().endswith('.json') else f'{DIR}/{given}.json'
    if not expected.startswith(DIR + '/') or expected.startswith(BACKUP + '/'):
        raise Bad('时间线文件要在项目的「时间线」文件夹里（不是 时间线/备份）。')
    try:
        status.safe.relative(expected, DIR, '.json')
        status.optional(work / expected)
    except status.ERRORS:
        raise Bad('时间线未核。请把这一集保存为项目内的普通文件，不能含链接。') from None
    rel, path = timeline(work, a.target)
    data = status.safe.read(path, status.LIMIT)
    source_hash = status.digest(data)
    doc = read(path, rel, raw=data)
    from . import tail_check
    if a.check_tail:
        if a.changed or a.allow_tail:
            raise Bad('只查片尾请用 cut export 集名 --check-tail，去掉 --changed 和 --allow-tail。')
        selected = without(doc, a.without)[0] if a.without else doc
        start = when(a.start, '--from') if a.start is not None else None
        end = when(a.end, '--to') if a.end is not None else None
        note, _ = tail_check.inspect(selected, start, end, audio=bool(a.audio))
        if note.startswith('片尾未核'):
            raise Bad(note)
        return ('只查时间线，没有出片。' + (note or '片尾未见明显空档。')
                + '素材本身的黑帧和静音未核。'), 0
    variants = variant_options(a, doc) if strict else None
    if strict:
        for media in media_used(doc):
            plain_export_path(work, media)
    wrong = problems(work, doc, selected=a.start is not None or a.end is not None, audio=bool(a.audio))
    if wrong:
        raise Bad('没有开始出片，时间线里有这些要先改：\n- ' + '\n- '.join(wrong[:12]))
    if getattr(a, 'check_jianying', False):
        from .draft_points import inspect
        a.draft_note = inspect(rel, getattr(a, 'draft_hand', None))
        if status.digest(status.safe.read(path, status.LIMIT)) != source_hash:
            raise Bad('核对剪映草稿时，时间线变了。这次没有出片，请用 cut show 核对后重试。')
    gone = []
    if a.without:   # 出片、写字幕、另存时间线都照这一份：这几条轨标成隐藏、静音
        doc, gone = without(doc, a.without)
        data = json.dumps(doc, ensure_ascii=False).encode('utf-8')
    if not str(a.loudness).strip():   # 没写：用户确认过的记忆里有整片响度就照它（用户亲口定的盖过软件默认），没有再照这一版是不是竖屏定
        loudness = getattr(a, 'task_loudness', None) or remembered_loudness() or (LOUDNESS_TALL if not a.audio and tall(doc, a.frame) else LOUDNESS)
    else:
        loudness = None if a.loudness in ('原样', 'off', 'none') else float(a.loudness) if re.fullmatch(r'-?\d+(\.\d+)?', a.loudness) else 'bad'
    if loudness == 'bad' or loudness is not None and not -30 <= loudness <= -5:
        raise Bad('--loudness 写一个 -30 到 -5 之间的数（LUFS；不写时竖屏 -14、横屏 -16），或者写「原样」表示不动响度。')
    fps = rate(a.fps)
    start = when(a.start, '--from') if a.start is not None else None
    end = when(a.end, '--to') if a.end is not None else None
    if end is not None and start is None:
        start = 0.0
    if start is not None and end is not None and end <= start:
        raise Bad(f'--to 要比 --from 大（现在是 {short(start)} 到 {short(end)} 秒）。')
    name = clean(a.name or doc.get('name') or path.stem)
    if gone and not a.name:
        name = clean(f'{name}_不含{"、".join(x.split("「")[-1].rstrip("」") for x in gone)}')
    if start is not None and not a.name:   # 只导一段：名字里带上是哪一段，不和成片混
        name = clean(f'{name}_{short(start)}-{short(end)}秒' if end is not None else f'{name}_{short(start)}秒起')
    height = a.height or None
    if a.draft:   # 试看片：名字带上「试看」，没写 --height 就比画布低一档
        name = clean(f'{name}_试看') if not a.name else name
        cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
        side = min(int(cv.get('width') or 1920), int(cv.get('height') or 1080))
        height = height or next((h for h in (1080, 720, 540, 360) if h < side), side)
    main_frame = frame(a.frame, '--frame') if a.frame else None
    also = [frame(x, '--also') for x in a.also.split(',') if x.strip()] if a.also else []
    if (main_frame or also) and a.audio:
        raise Bad('--audio 只出声音，没有画面，不能和 --frame、--also 一起用。')
    if main_frame and not a.name:
        name = clean(f'{name}_{shape(*main_frame)}')
    used = {name}
    extra = []
    canvas = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    base_w, base_h = main_frame or (int(canvas.get('width') or 1920), int(canvas.get('height') or 1080))
    for w, h in also:   # 每一版一个名字，同一种形状的再带上尺寸
        smaller = abs(w * base_h - h * base_w) <= 0.01 * w * base_h and min(w, h) < min(base_w, base_h)
        n = clean(f'{name}_{min(w, h)}p' if smaller else f'{name}_{shape(w, h)}')   # 同一形状小一号的叫 成片名_720p，和主版本分得出（用户要的小尺寸一条命令出齐）
        n = clean(f'{name}_{w}x{h}') if n in used else n
        used.add(n)
        extra.append(dict(frame=dict(width=w, height=h, fill=a.fill), name=n))
    framed = dict(width=main_frame[0], height=main_frame[1], fill=a.fill) if main_frame else None
    now = sources(work, doc)
    want = dict(file=rel, name=name, height=height, fps=fps, start=start, end=end, quality=a.quality, format=a.format,
                loudness=loudness, allowCpu=a.cpu, sound=a.audio, frame=framed, also=extra, draft=bool(a.draft), **({'still': True} if a.draft or a.fast else {}),
                **({'bitrate': mbps} if (mbps := bitrate(a.bitrate)) else {}))
    if getattr(a, 'codec', 'h264') in ('hevc', 'h265'):
        want['codec'] = 'hevc'
    if variants:
        want['variants'] = variants
    if strict and a.changed:
        ranges = changed_ranges(work, scratch, rel, framed, piece, doc, now)
        if not ranges:
            return '上次整片之后没有可试看的改动区间，未出片。', 0
        want.update(ranges=ranges, start=ranges[0][0], end=ranges[0][1])
        start, end = ranges[0]
    note = audio_note(doc) if piece is not None and not a.audio else ''
    if a.fast and not a.draft and getattr(a, 'unasked', False):   # 用户没说要快：照出，但成员要在回话里照实说，结果里也记下（run 里已记进这件活）
        note += '\n' + FAST_UNASKED
    # 先认正在出的版本。之前的同名成片可能还在，不能把它当成本次重出的结果。
    same = running_same(work, scratch, data, now, want, confirmed=a.again)
    if same:
        if IN_LATER.get():
            return wait(work, scratch, same, stopping=stopping)
        return (f'同一份成片正在出（编号 {same}），用的时间线和写法跟这次一样，没有另起一件。'
                + wait_hint(same) + note), 0
    if not a.draft and not a.replace:
        prior = already(work, scratch, data, now, want)
        if prior:
            return prior[0] + note, prior[1]
    if piece is not None and not (a.draft or a.audio) and start is None and end is None:
        made = [m for m in full_exports(work, scratch, rel, framed, piece) if same_software(load(m[1] / 'request.json'))]   # 别的版本出的不算：更新以后重导的头一份不能拦
        if len(made) >= AGAIN_FROM and not a.again:
            return status.hide(enough(a.target, data, made, now=now) + note, want, made[-1][2]), 1
        if len(made) >= AGAIN_FROM - 1:
            note += '\n' + enough(a.target, data, made, blocked=False, now=now)
    approve_tail = reused_tail = False
    if not a.audio and not a.changed:
        tail, confirm = tail_check.inspect(doc, start, end)
        full_gap = confirm and not a.draft and start is None and end is None
        approve_tail = full_gap and a.allow_tail
        # 同一集同一版前面确认过片尾留空：这次照出，记下是照前一次的确认出的，交片也认（换名字重出后交片不再退）
        reused_tail = (full_gap and not approve_tail
                       and tail_check.approved(work, export_boxes(work, scratch), rel, source_hash, status.digest(data)))
        if piece is not None and full_gap and not approve_tail and not reused_tail:
            return ('片尾有空档，这次没有出片。' + tail + '素材本身的黑帧和静音未核。'
                    + f'请用 cut show {command_target(a.target)} 核对剪点。若有意留空，在原命令末尾加 --allow-tail。'), 1
        if tail:
            note += '\n片尾按时间线估算。' + tail
    if not a.draft and not a.replace and (why := remade(work, scratch, data, now, want)):   # 放在前面几道拦下来的后面：到这里才真的要出
        note += '\n' + why
    app, job = program(), uuid.uuid4().hex[:8]
    if not strict:
        leftovers(work)   # 上次被强行结束、软件被关时留在 导出/ 里的临时文件夹，先顺手删掉
    box = status.folder(work, scratch) / job
    box.mkdir(parents=True)
    status.safe.check(box, True)
    status.write(box, 'timeline.json', data)
    status.write(box, 'sources.json', json.dumps(now, ensure_ascii=False).encode())
    request = dict(folder=str(work), file=rel, doc=str(box / 'timeline.json'), name=name, height=height, draft=str(box / '试看') if a.draft else None,
                   fps=fps, start=start, end=end, quality=a.quality, format=a.format, loudness=loudness, allowCpu=a.cpu, sound=a.audio, replace=a.replace, keep=[] if strict else handed(work, [name, *(v['name'] for v in extra)], a.audio or a.format), frame=framed, also=extra, without=gone, result=str(box / 'result.json'), profile=str(box / 'profile'), stop=str(box / 'stop.txt'), piece=piece)
    for key in ('variants', 'ranges', 'codec'):
        if key in want:
            request[key] = want[key]
    if a.draft or a.fast:
        request['still'] = True
    if a.keep_raw.strip():
        request['keepRaw'] = ' '.join(a.keep_raw.split())
    if want.get('bitrate'):
        request['bitrate'] = want['bitrate']
    if approve_tail:
        request['tailApproved'] = True
    elif reused_tail:
        request['tailApprovedBefore'] = True   # 不写 tailApproved：后面出片只认当初那一次明确的确认，那份记录坏了照旧要再确认
    if note:
        request['exportNote'] = note.strip()
    request['software'] = software()   # 只给 same_software 看。不进 SAME 也不进 sources.json：换了版本不等于写法或素材变了，正在出的那一份也照旧认得出
    request.update(exportId=job, sourceHash=source_hash, snapshotHash=status.digest(data),
                   queuedBy=os.getpid(), queuedAt=started(os.getpid()))
    status.write(box, 'request.json', json.dumps(request, ensure_ascii=False).encode())
    env = {k: v for k, v in os.environ.items() if k != 'ELECTRON_RUN_AS_NODE'}
    env['CREATOR_CUT_REQUEST'] = str(box / 'request.json')
    try:
        with status.safe.pin(box):
            proc = subprocess.Popen([*app, '--creator-cut-export'], env=env, cwd=str(box), stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, creationflags=HIDE)
    except OSError as error:
        from .export_error import NO_LAUNCH, launch_why
        status.note_exit(box, launchFailed=True, launchWhy=launch_why(error))
        return f'编号 {job} ' + NO_LAUNCH.format(why=launch_why(error)), 1
    status.write(box, 'pid.txt', str(proc.pid).encode())
    RUNNING[:] = [p for p in RUNNING if p.poll() is None] + [proc]
    text, code = wait(work, scratch, job, proc, stopping)
    note = status.hide(note, request, {})   # 这几句里也会提到片名
    return (text + note if note and note.strip() not in text else text), code


def request_stop(ctx, scratch, job):
    # 只给本项目、本次任务的出片程序留停止请求。进程和清理由导出器自己管理。
    from . import saved_review as checked
    if not re.fullmatch(r'[0-9a-f]{8}', job):
        raise Bad('停止导出要用 cut export 返回的八位编号。比如 cut wait 1234abcd --stop。')
    root = Path(ctx['work']).absolute()
    box = root / scratch / 'cut' / job
    marker = box / 'stop.txt'
    follow = f'用 cut wait {job} 查看结果。'
    try:
        if not box.is_relative_to(root) or '..' in box.parts:
            raise ValueError
        folder = checked.check(box, True)
        request = checked.read(box / 'request.json')
        req = checked.obj(request)
        if (req.get('piece') != ctx.get('job') or req.get('folder') != str(root)
                or req.get('stop') != str(marker) or req.get('result') != str(box / 'result.json')
                or req.get('doc') != str(box / 'timeline.json')):
            raise Bad('这份出片记录不属于当前项目和任务，不能停止。请核对 cut export 返回的编号。')

        def status():
            return checked.obj(checked.read(box / 'result.json'))

        def ended(state):
            if state == 'stopped':
                return f'编号 {job} 的导出已停止。时间线和已保存的文件都保留了。', 0
            if state in ('done', 'failed'):
                return f'编号 {job} 的导出已经结束，未再请求停止。' + follow, 1
            return None

        result = status()
        reply = ended(result.get('state'))
        if reply:
            return reply
        pid = int(checked.read(box / 'pid.txt', 32))
        unclear = '没有确认这次导出仍在运行，未发停止请求。' + follow
        if (result.get('state') not in ('starting', 'reverse', 'texts', 'running', 'measuring')   # measuring：成片放好了，还在读它来量
                or not 0 < pid <= 0xffffffff or result.get('pid') != pid or not alive(pid)):
            raise Bad(unclear)
        began = started(pid)
        if began is not None and began > checked.check(box / 'pid.txt').st_mtime * 1000 + SLACK:
            raise Bad(unclear)
        if not os.path.samestat(folder, checked.check(box, True)) or checked.read(box / 'request.json') != request:
            raise ValueError
        try:
            with marker.open('xb'):
                pass
        except FileExistsError:
            checked.check(marker)
    except (OSError, ValueError, TypeError, RecursionError, OverflowError):
        raise Bad('无法核对这次导出的记录，请检查项目和编号。没有改动已有文件。') from None

    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            reply = ended(status().get('state'))
            if reply:
                return reply
        except (OSError, ValueError, RecursionError):
            pass  # 结果文件正被导出器原子替换，等下一次读。
        time.sleep(0.1)
    return f'已请求停止编号 {job} 的导出，还没有收到停止确认。' + follow, 0


def wait(work, scratch, job, proc=None, stopping=None):
    if not job:
        from . import export_status as status
        return status.listing(work, scratch)
    return state_line(*wait_job(work, scratch, job, proc, stopping))


def wait_job(work, scratch, job, proc=None, stopping=None):
    from . import export_status as status
    if not status.JOB.fullmatch(job):
        short_id = job if re.fullmatch('[A-Za-z0-9]{1,7}', job) else ''
        raise Bad(f'没有编号 {short_id} 的出片。请用 cut wait 查八位编号，later 的消息号不能用来等出片。')
    try:
        box = status.folder(work, scratch) / job
        if not status.optional(box, True):
            return f'没有编号 {job} 的出片，状态未核。用 cut wait 查本项目记录。', 1
        req, version = status.record(work, box)
        if not status.optional(box / 'pid.txt'):
            return status.describe(work, box, alive, started)[0], 1
        pid = status.process(box)
        if proc is not None and proc.pid != pid:
            raise ValueError
        return _wait(work, box, req, version, pid, proc, stopping)
    except status.ERRORS:
        return f'编号 {job} ' + status.UNKNOWN, 1


def wait_deadline():
    """这次前台等到什么时候（monotonic）：从现在起等 WAIT_NOW，有 CALL_END 就不过它（慢的电脑上起出片要几十秒，调用的时限到了插件会被停掉，出片跟着没了）。"""
    deadline = time.monotonic() + WAIT_NOW.get()
    if isinstance(CALL_END, (int, float)) and not isinstance(CALL_END, bool):
        deadline = min(deadline, time.monotonic() + max(1.0, CALL_END - time.time()))
    return deadline


def _wait(work, box, req, version, pid, proc, stopping):
    from . import export_status as status
    job = box.name
    deadline = wait_deadline()
    estimate = VideoEstimate()
    misses = torn = 0
    while True:
        result, when, wrong = {}, 0, None
        try:
            result, when = status.result_for(box, pid)
        except (PermissionError, FileNotFoundError, json.JSONDecodeError):
            pass  # 文件正在换名或被别的程序占着，出片还在跑就接着等，退出前再读几次。
        except status.ERRORS as e:   # 出片程序每隔一会儿换一次进度文件，正好读在换的那一下，读前读后就不是同一个文件
            wrong = e
        if result.get('state') in END:
            reap(proc)
            if status.record(work, box) != (req, version) or status.process(box) != pid:
                raise ValueError
            rows = list(status.parts(work, box, req, result, when))
            summary = f'编号 {job}，快照 {version[:12]}。' + '，'.join(line for line, _ in rows)
            current = status.current(work, req, version)
            if current != '当前保存版':
                return current + '。' + summary + '。不能当成当前版。', 1
            if result['state'] != 'done':
                if result.get('ok'):
                    raise ValueError
                if proc is not None and proc.poll() is not None:
                    status.note_exit(box, exitCode=proc.poll(), made=status.made(box))
                    result.setdefault('exitCode', proc.poll())
                text, code = finish(work, box, result)
                return f'编号 {job}，快照 {version[:12]}。' + text, code
            if not rows[0][1] or any(ok is None for _, ok in rows):
                return summary + '。先用 cut wait 核对，别重复出片。', 1
            code = int(not all(ok for _, ok in rows))
            if 'snapshotHash' not in req or status.optional(box / 'done.txt'):
                # 不回放历史自由文本。它可能含旧的失败建议，也可能已被替换。
                return status.hide('\n'.join([*proof_missing(work, box, req, result), summary]), req, result), code
            try:
                text, rc = finish(work, box, result)
            except Bad as e:
                raise Bad(status.hide(str(e), req, result)) from None
            except RecursionError:
                raise
            except Exception:   # 成片上面已经核过，在那里了。说明没写成就少说几句，不能把出好的片说成状态未知
                text, rc = report(None)[0], 0
            if status.HIDDEN in summary:
                summary += '。片名里有像密钥的字，回话里没有写出来。文件没有改名，还是出片时起的那个名字。'
            return status.hide(text + '\n' + summary, req, result), rc or code
        # 每一次（读对了、读错了要重试、读错太多次要放弃）都先看有没有要停。只停确实是这次出片的那个进程，不只凭进程号
        running = proc.poll() is None if proc else alive(pid) and status.matches(box, pid, started)
        if running and stopping and stopping():
            try:
                status.guard(box)
            except status.ERRORS as e:   # 也可能正好撞上换文件，再试
                wrong = e
            else:
                stop(work, box, pid, proc)
                return '这件活被停下了，出片也一起停了。请用 cut wait 核对各版结果。', 1
        if wrong:   # 连着几次都读不对才算真有问题
            torn += 1
            if torn >= 9:
                if running and proc is not None and stopping:   # 它还在出：接着看着，这件活被停下时照样停得掉
                    threading.Thread(target=watch, args=(work, box, pid, proc, stopping), daemon=True).start()
                raise wrong
            time.sleep(0.25)
            continue
        torn = 0
        if not (running and (proc or result.get('state') in status.ACTIVE)):
            misses += 1
            if misses >= 9:
                if proc is not None:
                    status.note_exit(box, exitCode=proc.poll(), made=status.made(box))
                    shutil.rmtree(box / 'profile', ignore_errors=True)
                    leftovers(work)
                text = status.describe(work, box, alive, started)[0].rstrip('。') + '。'
                return text + '先用 cut wait 核对，别重复出片。' * (not status.never_up(box)), 1   # 没启动起来的，那句话里写了下一步，再出一次不会重复
            time.sleep(0.25)
            continue
        misses = 0
        now = time.monotonic()
        estimate.observe(result, now)
        if now >= deadline:
            break
        time.sleep(min(0.5, max(0, deadline - time.monotonic())))
    percent = result.get('percent')
    done = f'，做了 {percent}%' if type(percent) in (int, float) and 0 <= percent <= 100 else ''
    if proc is not None and stopping:
        threading.Thread(target=watch, args=(work, box, pid, proc, stopping), daemon=True).start()
    remaining = '多版或多段的总耗时未核。' if any(req.get(k) for k in ('ranges', 'also', 'variants')) else estimate.hint(now)
    cpu = ''.join(cpu_said(result, running=True))
    if result.get('state') == 'measuring' and not req.get('also') and not req.get('ranges'):   # 成片放好了，还在读它来量。一次出几版的，后面几版还没出，照旧说还在出片
        read, total = result.get('done'), result.get('total')
        far = f'，量了 {min(99, read * 100 // total)}%' if type(read) is int and type(total) is int and 0 < read <= total else ''
        return (STATE + '成片已经写好，还在量黑屏，没量完。\n' + f'正在量（编号 {job}{far}）。快照 {version[:12]}。等量完的结果，别重出。'
                + cpu + remaining + wait_hint(job), int(IN_LATER.get()))
    return (STATE + '还在出片，没出完。\n' + f'还在出片（编号 {job}{done}）。快照 {version[:12]}。成片还没写完，现在去拿到的是半个文件，不要当成出好了。'
            + cpu + remaining + wait_hint(job), int(IN_LATER.get()))



SAME = ('codec', 'variants', 'ranges', 'file', 'name', 'height', 'fps', 'start', 'end', 'quality', 'format', 'loudness', 'allowCpu', 'sound', 'frame', 'also', 'still', 'bitrate')   # 这些一样才算同一种写法


def export_options(request):
    options = {k: request.get(k) for k in SAME}
    options['codec'] = 'hevc' if options['codec'] == 'h265' else options['codec'] or 'h264'
    return options


def background_image(doc):
    canvas = doc.get('canvas')
    fill = canvas.get('fill') if isinstance(canvas, dict) else None
    if isinstance(fill, dict) and fill.get('kind') == 'image' and isinstance(fill.get('media'), str):
        return fill['media']


def media_used(doc):
    used = {c[k] for t in doc.get('tracks') or [] if isinstance(t, dict)
            for c in t.get('clips') or [] if isinstance(c, dict)
            for k in ('media', 'lut') if (k == 'lut' or t.get('kind') != 'text') and isinstance(c.get(k), str) and c[k]}
    if bg := background_image(doc):
        used.add(bg)
    return used


POST = '后期'   # 视频后期做完的片段放在这里；出片的程序会把用户点了「用」的段换进成片（shell/cut/post.cjs 的 scan）


def sources(work, doc, cap=5000):
    """出片用到的、时间线文件里看不出变没变的东西现在的样子，出片时记在这件活的草稿区（sources.json），下次同名同写法再出时比一比：
    时间线用到的每个素材的大小和修改时间（只比修改时间不够：Copy-Item、资源管理器、shutil.copy2 盖掉文件时留下的是源文件更早的修改时间），
    后期/ 下每个文件的名字、大小和修改时间合成的一个指纹（用户改决定时项目里那份「你的决定.json」副本跟着变）。
    后期/ 下的文件多过 cap 个就不算指纹（None），当成变了。"""
    media = {}
    for m in sorted(media_used(doc)):
        try:
            st = inside(work, m).stat()
            media[m] = [st.st_size, st.st_mtime_ns]
        except (Bad, OSError, ValueError):
            media[m] = None
    return dict(media=media, post=post_print(work, cap))


def post_print(work, cap):
    """后期/ 的指纹（见 sources）：没有这个文件夹回空串，文件多过 cap 个回 None。"""
    root = work / POST
    if not root.is_dir():
        return ''
    seen = []
    for here, dirs, files in os.walk(root):   # 不跟链接和目录联接进去
        dirs[:] = sorted(d for d in dirs if not junction_or_link(os.path.join(here, d)))
        for f in sorted(files):
            p = os.path.join(here, f)
            try:
                st = os.stat(p)
                seen.append([os.path.relpath(p, root), st.st_size, st.st_mtime_ns])
            except OSError:
                seen.append([os.path.relpath(p, root), None, None])
        if len(seen) > cap:
            return None
    return hashlib.sha1(json.dumps(seen, ensure_ascii=False).encode('utf-8')).hexdigest()


AGAIN_FROM = 3   # 这件活里同一集同样画幅已经整片出成过这么多次，再整片出先拦一下（第 3 次多半是改完要交的那一版，第 4 次起才是收不了手）


def export_boxes(work, scratch):
    """只认项目内真实的出片记录，忽略联接、符号链接和无关目录。"""
    try:
        from . import export_status as status
        found = []
        for box in status.folder(work, scratch).iterdir():
            if status.JOB.fullmatch(box.name):
                try:
                    status.guard(box)
                    found.append(box)
                except status.ERRORS:
                    continue
        return found
    except (OSError, ValueError, Bad):
        return []


def full_exports(work, scratch, rel, framed, piece, *, include_previews=False):
    """这件活（piece 是第几件活，没有就是不在哪件活里）里这一集同样画幅整片出成的几次：出成了的、不是试看、不是只出一段、不是只出声音。
    按出完的先后排，回 [(出完的时间, 那次的文件夹, 结果)]。"""
    boxes = export_boxes(work, scratch)
    want = json.loads(json.dumps(framed))
    made = []
    for b in boxes:
        old = load(b / 'request.json') or {}
        if not isinstance(old, dict):
            continue
        if old.get('file') != rel or old.get('sound') or old.get('frame') != want or old.get('piece') != piece:
            continue
        if old.get('draft') and include_previews:
            # 仅给重做运镜后的局部核对找上一版，绝不把试看算进整片交付次数。
            if old.get('start') not in (None, 0):
                continue
            if old.get('end') is not None:
                snapshot = load(b / 'timeline.json')
                if not snapshot or old['end'] + 0.001 < max((c[2] for c in clip_spans(snapshot).values()), default=0):
                    continue
        elif old.get('draft') or old.get('start') is not None or old.get('end') is not None:
            continue
        r = final(b)
        if r.get('state') != 'done' or r.get('ok') is not True:
            continue
        try:
            at = float(r['at']) / 1000 if isinstance(r.get('at'), (int, float)) else (b / 'result.json').stat().st_mtime
        except OSError:
            continue
        made.append((at, b, r))
    return sorted(made, key=lambda m: m[0])


def clip_spans(doc):
    """时间线上每个片段：编号 -> (轨号, 起, 止, 片段内容)。"""
    out = {}
    for t in doc.get('tracks') or [] if isinstance(doc, dict) else []:
        for c in (t.get('clips') or []) if isinstance(t, dict) else []:
            if isinstance(c, dict):
                try:
                    s = float(c.get('start') or 0)
                    out[str(c.get('id'))] = (t.get('id'), s, s + float(c.get('duration') or 0), {k: v for k, v in c.items() if k != 'why'})
                except (TypeError, ValueError):
                    continue
    return out


def changed_spans(old, new, *, gap=0.5):
    """两版时间线差在哪几秒：照片段编号比，新加的、删掉的、改了的片段占的时间段合起来（相隔半秒以内的并成一段）。轨的开关、静音改了算整条轨。
    回 [[起, 止], …]。"""
    a, b = clip_spans(old), clip_spans(new)
    # 按表重铺后片段会换编号。同一轨同一位置内容没变的片段，不要把它算进改动。
    unchanged = set()
    tracks = {t.get('id'): t for t in old.get('tracks') or [] if isinstance(t, dict)}
    for t in new.get('tracks') or []:
        if not isinstance(t, dict):
            continue
        previous = tracks.get(t.get('id'), {})
        for left, right in zip(previous.get('clips') or [], t.get('clips') or []):
            if not isinstance(left, dict) or not isinstance(right, dict):
                continue
            x, y = str(left.get('id')), str(right.get('id'))
            if x not in b and y not in a and x in a and y in b and {**a[x][3], 'id': y} == b[y][3]:
                unchanged.update((x, y))
    spans = []
    for cid in (set(a) | set(b)) - unchanged:
        x, y = a.get(cid), b.get(cid)
        if (x and y and x[0] == y[0] and x[2] != y[2]
                and not any(x[3].get(k) for k in ('keys', 'transition', 'fade_out', 'alpha_out'))
                and {**x[3], 'duration': 0} == {**y[3], 'duration': 0}):
            # 只收短或延长静态片段，核对新旧尾点之间就够了。
            spans.append((min(x[2], y[2]), max(x[2], y[2])))
        elif x is None or y is None or x[0] != y[0] or x[3] != y[3]:
            spans += [(v[1], v[2]) for v in (x, y) if v]
    lanes = lambda doc: {t.get('id'): {k: v for k, v in t.items() if k != 'clips'} for t in doc.get('tracks') or [] if isinstance(t, dict)}
    la, lb = lanes(old), lanes(new)
    for tid in set(la) | set(lb):
        if la.get(tid) != lb.get(tid):
            spans += [(v[1], v[2]) for v in list(a.values()) + list(b.values()) if v[0] == tid]
    if (old.get('canvas'), old.get('post_off') or []) != (new.get('canvas'), new.get('post_off') or []):
        spans += [(v[1], v[2]) for v in b.values()]
    merged = []
    for s, e in sorted(spans):
        if merged and s <= merged[-1][1] + gap:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return merged


def audio_note(doc):
    tracks = [t for t in doc['tracks'] if isinstance(t, dict) and not t.get('hidden')
              and any(isinstance(c, dict) and not c.get('hidden') for c in t.get('clips') or [])]
    if any(t.get('kind') == 'audio' and not t.get('muted') for t in tracks) and not any(t.get('kind') == 'video' for t in tracks):
        return '\n本集有声音，没有画面素材。只交音频就直接核对 WAV 和 SRT，别导出视频。需要导出干声时用 cut export 集名 --audio wav --loudness 原样。'
    return ''


def command_target(target):
    if re.fullmatch(r'[\w./-]+', target):
        return target
    if "'" in target and '"' not in target:   # 单引号写两遍只有 PowerShell 认，别的读出来少一个，就成了另一集
        return f'"{target}"'
    return "'" + target.replace("'", "''") + "'"


def preview_commands(target, spans, total):
    """分开的改动分开看。删了片尾就看新结尾，整轨有变只抽查首尾，不能把全片当局部。"""
    name = command_target(target)
    windows = []
    for start, end in spans:
        lo, hi = max(0., min(start, total) - 1), min(total, end + 1)
        parts = [(lo, hi)] if hi - lo <= 12 else [(lo, lo + 5), (hi - 5, hi)]
        for x, y in parts:
            if windows and x <= windows[-1][1] and y - windows[-1][0] <= 12:
                windows[-1][1] = max(y, windows[-1][1])
            elif round(y, 1) > round(x, 1):
                windows.append([x, y])
    if len(windows) > 3:
        windows = [windows[0], windows[len(windows) // 2], windows[-1]]
    return ' 或 '.join(f'cut export {name} --draft --from {a:.1f} --to {b:.1f}' for a, b in windows)


def edit_preview(target, doc, cid):
    clips = clip_spans(doc)
    if cid not in clips:
        return ''
    _, start, end, _ = clips[cid]
    cmd = preview_commands(target, [(start, end)], max(v[2] for v in clips.values()))
    return f'这段在 {start:g} 到 {end:g} 秒。只核对改动就用 {cmd}。收齐必改项再一次更新成片。' if cmd else ''


def motion_preview(target, doc, before):
    spans = changed_spans(before, doc)
    if not spans:
        return '\n和上次全长版本相比，时间线没有变化。素材也没换过就直接核对已有的文件。'
    total = max((c[2] for c in clip_spans(doc).values()), default=0)
    cmd = preview_commands(target, spans, total)
    if not cmd:
        return ''
    return (f'\n和上次全长版本比，改动涉及 {len(spans)} 处，共 {sum(b-a for a, b in spans):.1f} 秒。'
            f'已有整片，不要再从 0 看到 {total:g} 秒。只抽查改动和切点，用 {cmd}。')


def previewed(work, scratch, rel, piece, since, doc, checks):
    """出过局部不等于看过。只标记这次改动仍在那段试看片里的区间，不能替成员确认。"""
    ready = set()
    for box in export_boxes(work, scratch):
        req = load(box / 'request.json')
        if not isinstance(req, dict) or not req.get('draft') or req.get('piece') != piece or req.get('file') != rel:
            continue
        if req.get('frame') or req.get('sound') or req.get('without'):
            continue
        left, right = req.get('start'), req.get('end')
        if not isinstance(left, (int, float)) or not isinstance(right, (int, float)):
            continue
        covered = {(s, e) for s, e in checks if left <= s and right >= e} - ready
        if not covered:
            continue
        result = final(box)
        if result.get('state') != 'done' or result.get('ok') is not True:
            continue
        try:
            if (box / 'result.json').stat().st_mtime < since or not inside(work, result['file']).is_file():
                continue
        except (Bad, OSError, TypeError, KeyError):
            continue
        prev = load(box / 'timeline.json')
        if not isinstance(prev, dict) or not isinstance(prev.get('tracks'), list):
            continue
        changed = changed_spans(prev, doc)
        if any(a < right and b > left for a, b in changed):
            continue
        saved = load(box / 'sources.json')
        if not isinstance(saved, dict) or not isinstance(saved.get('media'), dict):
            continue
        media = {c['media'] for _, a, b, c in clip_spans(doc).values() if a < right and b > left and c.get('media')}
        for m in media:
            try:
                st = inside(work, m).stat()
            except (Bad, OSError):
                break
            if saved['media'].get(m) != [st.st_size, st.st_mtime_ns]:
                break
        else:
            ready.update(covered)
    return ready


def review_changes(target, doc, old, result, previews=None):
    """把首版之后仍在的变动按用途列在一起。黑屏用上次实测的具体位置。"""
    total = max((v[2] for v in clip_spans(doc).values()), default=0)
    if not total:
        return ''
    checks, urgent = {}, set()
    kinds = {}
    for kind, task in [('text', '看字幕或标题的排版和起止'), ('video', '看画面和切点'), ('audio', '听声音衔接和音量')]:
        def tracks(d):
            return dict(tracks=[t for t in d['tracks'] if t.get('kind') == kind])
        kinds[task] = changed_spans(tracks(old), tracks(doc))
    # 同一处的画面、字幕和上次实测黑屏只给一条命令。长段优先抽查原来黑屏的位置。
    measured = result.get('measured') or {}
    samples = {}
    for a, b in changed_spans(old, doc):
        tasks = [task for task, spans in kinds.items() if any(s < b and e > a for s, e in spans)]
        checks[a, b] = tasks or ['看画幅和后期效果']
        for x in measured.get('black') or []:
            s, e = x.get('from'), x.get('to')
            if isinstance(s, (int, float)) and isinstance(e, (int, float)) and 0 <= s < e <= total + .001 and s < b and e > a:
                checks[a, b].append(f'上次 {s:g} 到 {e:g} 秒报过黑屏，查画面有没有补齐')
                urgent.add((a, b))
                if b - a > 10:
                    samples.setdefault((a, b), []).append((s, e))
    if not checks:
        return ''
    ready = previews(checks) if previews else set()
    # 黑屏和短改动优先。一个长段覆盖了短段时，仍明确标出原来报错的秒数。
    order = sorted(checks, key=lambda p: (p in ready, p not in urgent, p[1]-p[0], p[0]))
    chosen = sorted(order[:4])
    lines = []
    for s, e in chosen:
        cmd = preview_commands(target, samples.get((s, e), [(s, e)]), total)
        if not cmd:
            continue
        how = '已有这段的试看，直接看已有文件' if (s, e) in ready else cmd
        lines.append(f'{s:g} 到 {e:g} 秒，{"，".join(checks[s, e])}。{how}')
    if not lines:
        return ''
    if len(order) > len(chosen):
        lines.append(f'另有 {len(order)-len(chosen)} 处改动，可用 reel board {command_target(target)} 对照画面。')
    lines.append('要看开头排版和全片顺序，直接用 look overview 看已有首版，看过就跳过。')
    return f'\n上次成片之后改过 {len(checks)} 处。请分别核对下面还没看过的地方，改齐后一次更新成片。\n' + '\n'.join(lines)


def edit_note(args, ctx):
    """只给成员成功的改动加提示。提示读不到快照也不能让已写好的改动报失败。"""
    if ctx.get('job') is None or len(args) < 3 or args[0] not in ('add', 'subs', 'trim', 'set', 'swap', 'motion', 'rm'):
        return ''
    try:
        work = Path(ctx['work']).resolve()
        rel, path = timeline(work, args[1])
        doc = read(path, rel)
        scratch = ctx.get('scratch') or '.creator/scratch'
        made = full_exports(work, scratch, rel, None, ctx['job'], include_previews=args[0] == 'motion')
        if not made and args[0] in ('add', 'subs'):
            return audio_note(doc) if args[0] == 'subs' or subtitle_cues(doc) else ''
        if made and args[0] == 'motion':
            if not any(not (load(b / 'request.json') or {}).get('draft') for _, b, _ in made):
                return ''
            before = load(made[-1][1] / 'timeline.json')
            return motion_preview(args[1], doc, before) if isinstance(before, dict) and isinstance(before.get('tracks'), list) else ''
        if made:
            since, box, result = made[-1]
            before = load(box / 'timeline.json')
            if isinstance(before, dict) and isinstance(before.get('tracks'), list):
                def previews(checks):
                    return previewed(work, scratch, rel, ctx['job'], since, doc, checks)
                return review_changes(args[1], doc, before, result, previews)
            if args[0] not in ('add', 'subs'):
                hint = edit_preview(args[1], doc, args[2])
                return '\n' + hint if hint else ''
    except (Bad, OSError, TypeError, ValueError, AttributeError, RecursionError):
        pass
    return ''


def changed_media(box, now, doc):
    """只比两版都用到的路径。文件记录变化能提示重新核对，不能证明内容一定不同。"""
    before = load(box / 'sources.json')
    if not all(isinstance(v, dict) and isinstance(v.get('media'), dict) for v in (before, now)):
        return [], '缺少素材记录，不能确认素材是否换过。'
    first, last = before['media'], now['media']
    names = {m for m in first.keys() & last.keys() if first[m] != last[m]}
    spans = clip_spans(doc).values()
    changes = [(s, e, c[k]) for _, s, e, c in spans for k in ('media', 'lut')
               if isinstance(c.get(k), str) and c[k] in names]
    if (bg := background_image(doc)) in names:
        changes.append((0, max((e for _, _, e, _ in spans), default=0), bg))
    note = ''
    if before.get('post') != now.get('post'):
        note = '后期文件有变化，需核对受影响的画面。'
    elif now.get('post') is None or any(v is None for v in last.values()):
        note = '素材或后期记录不完整，不能确认画面和声音是否相同。'
    return sorted(changes), note


def media_note(target, changes, total):
    if not changes:
        return ''
    names = list(dict.fromkeys(Path(m).name for _, _, m in changes))
    spans = [(s, e) for s, e, _ in changes]
    where = '、'.join(f'{s:g} 到 {e:g} 秒' for s, e in spans[:4]) + ('等处' if len(spans) > 4 else '')
    cmd = preview_commands(target, spans, total)
    return (f'同路径素材「{"、".join(names[:3])}」的大小或修改时间变了，影响 {where}。'
            + (f'先用 {cmd} 核对新素材，再一起更新成片。' if cmd else ''))


def enough(target, data, made, blocked=True, *, now=None):
    """第 3 次在出片回话里提示，第 4 次起先拦。两处用同一份差异和试看命令。"""
    _, box, r = made[-1]
    last = r.get('file') or '上一版'
    again = '确实要现在整片出（比如这就是交给用户的最后一版），同一条命令后面加 --again 再发一次。' if blocked else ''
    status = '这次没有出片。' if blocked else '请直接核对本次成片，别为试看再出整片。'
    prefix = f'这一集同样画幅在这件活里已经整片出过 {len(made)} 次' if blocked else f'这是这一集同样画幅第 {len(made)+1} 次整片导出'
    try:
        old, new = json.loads((box / 'timeline.json').read_bytes()), json.loads(data)
        if not all(isinstance(d, dict) and isinstance(d.get('tracks'), list) for d in (old, new)):
            raise ValueError
        spans = changed_spans(old, new)
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        return f'{prefix}，读不到两版完整时间线，无法确认改动区间。{status}{again}'
    total = max([v[2] for v in clip_spans(new).values()] or [0])
    changes, note = changed_media(box, now, new)
    files = media_note(target, changes, total) + note
    if not spans:
        return (f'{prefix}，和上一次整片出的 {last} 比，时间线一处没变。{status}'
                + (files or '审片员说过能交、用户要的都齐了，就写回话交活。') + again)
    where = '、'.join(f'{s:.1f} 到 {e:.1f} 秒' for s, e in spans[:4]) + ('等几处' if len(spans) > 4 else '')
    before = old.get('changes') if isinstance(old.get('changes'), list) else []
    said = [str(c.get('what'))[:100] for c in (new.get('changes') or []) if isinstance(c, dict) and c not in before and c.get('what')]
    sample = spans
    # 铺底音乐改长短或音量时，整轨都算受影响。画面核对仍从真的换画面、改字幕处开始。
    if len(spans) == 1 and spans[0][0] == 0 and spans[0][1] >= total > 12:
        def visual(d):
            return dict(d, tracks=[t for t in d['tracks'] if isinstance(t, dict) and t.get('kind') != 'audio'])
        sample = changed_spans(visual(old), visual(new)) or spans
    commands = preview_commands(target, sample, total)
    look = f'只为看这几处，用 {commands} 出一小段试看，或 reel board {command_target(target)} 看每镜那一格。' if commands else ''
    if sample != spans:
        look = f'画面或字幕从 {sample[0][0]:.1f} 秒起有改动。' + look
    return (f'{prefix}，和上一次整片出的 {last} 比，时间线只差 {len(spans)} 处，落在 {where}'
            f'（整片 {total:.0f} 秒，改到的一共 {sum(e - s for s, e in spans):.1f} 秒）。'
            + (f'上次以后的改动：{"；".join(said[-5:])}。' if said else '')
            + status + '\n' + files + look + '审片通过、用户要的都齐了就交活。' + again)


def running_same(work, scratch, data, now, want, *, confirmed=False):
    """同一条时间线（一字不差）、同样写法（SAME 那几样，试看不试看也一样）、素材和后期也没变的出片还在跑：回它的编号，没有回 None。
    状态不明时先核对。确认进程已退出且用户要求重试时，沿用 --again。"""
    boxes = export_boxes(work, scratch)
    for b in boxes:
        if final(b).get('state') in END:
            continue
        old = load(b / 'request.json') or {}
        if not isinstance(old, dict) or bool(old.get('draft')) != want['draft'] or export_options(old) != json.loads(json.dumps(export_options(want))):
            continue
        if load(b / 'sources.json') != json.loads(json.dumps(now)):
            continue
        from . import export_status as status
        try:
            if status.safe.read(b / 'timeline.json', status.LIMIT) != data:
                continue
            status.record(work, b)
            if status.optional(b / 'exit.json'):
                if status.safe.obj(status.safe.read(b / 'exit.json')).get('launchFailed') is True or status.never_up(b):
                    continue
            pid = status.process(b)
            if alive(pid):
                if status.matches(b, pid, started):
                    return b.name
            elif confirmed:
                continue
        except status.ERRORS:
            pass
        raise Bad(f'同版出片 {b.name} 状态未核。未重复出片。先用 cut wait {b.name} 核对，确认程序已退出且缺片后才加 --again。')
    return None


def software():
    """这个软件现在是哪一版，取不到回空的。"""
    got = load(PACKAGE)
    got = got.get('version') if isinstance(got, dict) else ''
    return got if isinstance(got, str) else ''


def same_software(request):
    """那一次出片（它的 request.json）是不是现在这一版软件出的。没记版本的（0.1.35 和更早的都没记）、这会儿取不到版本的都算不是：宁可多出一次。"""
    now = software()
    return bool(now) and isinstance(request, dict) and request.get('software') == now


def finished(work, scratch, data, now, want, other=False):
    """最后一次出成 导出/成片名.后缀 的那次：出片结果是出成了（--also 的几版也都出成了），用的时间线和这次一字不差，写法（帧率、响度、画幅这些）也一样，
    用到的素材和后期/ 下的文件和那次出片时记下的一样（now 是现在的，见 sources）。回 (那次的文件夹, 结果, request.json)，对不上回 None。
    只找现在这一版软件出的；other 反过来，只找别的版本出的。成片在那以后有没有被换过，这里不看。"""
    target = f'导出/{want["name"]}.{want.get("sound") or want.get("format") or "mp4"}'
    boxes = export_boxes(work, scratch)
    best = None
    for b in boxes:
        r = final(b)
        actual = r.get('file')
        numbered = r.get('wanted') == target and isinstance(actual, str) and re.fullmatch(
            re.escape(target[:-4]) + r'_\d+' + re.escape(target[-4:]), actual)
        if r.get('state') == 'done' and r.get('ok') is True and (actual == target or numbered):
            try:
                at = float(r['at']) / 1000 if isinstance(r.get('at'), (int, float)) else (b / 'result.json').stat().st_mtime
            except OSError:
                continue
            if best is None or at > best[0]:
                best = (at, b, r)
    if best is None:
        return None
    at, b, r = best
    old = load(b / 'request.json') or {}
    if not isinstance(old, dict) or old.get('draft') or same_software(old) is other or export_options(old) != json.loads(json.dumps(export_options(want))):
        return None
    more = r.get('more') or []
    if want.get('variants'):
        if [r.get('variant'), *[m.get('variant') for m in more if isinstance(m, dict)]] != want['variants']:
            return None
        for item in [r, *more]:
            if not isinstance(item, dict) or not str(item.get('file')).startswith('导出/'):
                return None
            plain_export_path(work, item['file'], optional=True)
    if any(not (isinstance(m, dict) and m.get('ok') is True) for m in more):   # 有一版没出成：同一条命令就是再试那一版的办法
        return None
    if now.get('post') is None or load(b / 'sources.json') != json.loads(json.dumps(now)):   # 素材、后期有一样变了，后期算不清，或者那次没记下来
        return None
    try:
        return None if (b / 'timeline.json').read_bytes() != data else (b, r, old)
    except OSError:
        return None


def remade(work, scratch, data, now, want):
    """这次重出只因为上一份是旧版软件出的：回要说的那一句，不然「导出」里怎么又多一份，没人知道为什么。
    时间线、写法、素材变了的，旧的那一份不在原处、换过了的，说不准是哪一版出的，都回空的。"""
    from . import export_status as status
    number = lambda v: [int(x) for x in re.findall(r'\d+', v)] if isinstance(v, str) else []   # noqa: E731  没记的是 0.1.35 和更早的，排在最前
    try:
        found = finished(work, scratch, data, now, want, other=True)
        if not found or found[2].get('software') == '' or not number(found[2].get('software')) < number(software()) or not status.describe(work, found[0], alive, started)[1]:
            return ''
        return f'「{status.label(found[1]["file"])}」是旧版软件导出的，新版修过导出问题，所以这次重新出了一份。旧的那份别再用了，请用新的这一份。'
    except (Bad, *status.ERRORS):
        return ''


def already(work, scratch, data, now, want):
    """同一份成片上一次其实已经出完了（见 finished），成片和另几版在那以后也没被换过。是就回 (回话, 0)，不是回 None。回话里说真要重出加 --replace。
    那一次是别的版本的软件出的，不算出完过：出片改好了的地方（打过码的片段尾巴多露一格那种），旧的那份里没有，用户更新以后来重导，不能把旧的又交给他。
    那一次没收尾的（cut wait 误报中断，没写字幕文件、没另存时间线）这时补上。不然成员会照误报重出，「导出」里多一份一样的。"""
    found = finished(work, scratch, data, now, want)
    if not found:
        return None
    b, r, old = found
    from . import export_status as status
    try:
        text, complete = status.describe(work, b, alive, started)
        bound, version = status.record(work, b)
        if complete and status.current(work, bound, version) != '当前保存版':
            raise Bad('时间线已变，不能复用旧版。请用 cut wait 核对。')
        if not complete:
            raise Bad(f'编号 {b.name} 产物未核，先用 cut wait 核对。')
        if not status.optional(b / 'done.txt'):
            text, code = wait(work, scratch, b.name)
            if code:
                return text, code
    except status.ERRORS:
        raise Bad('旧版出片记录未核，请先用 cut wait 核对。') from None
    if want.get('variants'):
        return f'编号 {b.name} 已出齐同样的版本。要另出一组，请用 --name 新片名。\n' + text, 0
    return status.hide(f'上一次其实已经出完：{r["file"]}，不用再出。那一次是编号 {b.name} 出的，用的时间线和这次一字不差，写法也一样，用到的素材和后期也都没变。'
                       f'真要重出一份（比如上一份有问题，或者用户要求重出），加 --replace 再运行一次。下面是它出完时的结果。\n'
                       + text, old, r), 0


def reap(proc):
    try:
        proc and proc.wait(15)   # 写完结果就退出；等它一下，不留没人收的进程
    except subprocess.TimeoutExpired:
        pass


def spans(x):
    return f'{short(float(x["from"]))} 到 {short(float(x["to"]))} 秒'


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


def loudness_ok(loud):
    """整体响度那一项写全了、数也正常。"""
    return (isinstance(loud, dict) and 'i' in loud and type(loud.get('ok')) is bool and type(loud.get('silent', False)) is bool
            and (loud['i'] is None and not loud['ok'] or type(loud['i']) in (int, float) and math.isfinite(loud['i'])))


def checked_measure(m, lo=0.0, hi=math.inf):
    """出片程序写的那份实测，一样一样核过再用：整幅黑、静音、响度、大部分是黑的，哪一样缺了、坏了，哪一样就是 None（没量成），别的照用。
    大部分是黑的（mostly_black）是后来才量的。认得出是以前的记录（没有它，也没有 format）才放过，回空列表。
    整幅一个颜色的（one_colour）和它是同一遍量的，更晚才有：记录里没有这一项就不说。"""
    old = 'format' not in m and 'mostly_black' not in m
    return dict(m, black=stretches(m.get('black'), lo, hi, True), silence=stretches(m.get('silence'), lo, hi, True),
                loudness=m.get('loudness') if loudness_ok(m.get('loudness')) else None,
                mostly_black=[] if old else stretches(m.get('mostly_black'), lo, hi),
                one_colour=stretches(m.get('one_colour', []), lo, hi))


SWAPPED = '量的记录和现在这条成片对不上'


def measured_of(work, item, job, when=None):
    """result.json 里这一版（主版，或者 more 里的一版）的实测，核过再回；没有这一项回 None。
    量的得是现在这个文件：出片时记下的文件编号、大小、修改时间、任务编号（stamp）都对得上，对不上就整份算没量，片子出没出好不归这里说。
    以前的记录没有 stamp，只核成片不比记录新（when 是写记录的时刻）。"""
    m = item.get('measured')
    new = 'stamp' in item or isinstance(m, dict) and ('format' in m or 'mostly_black' in m)
    if not isinstance(m, dict):
        return None
    try:
        st, stamp = (Path(work) / item['file']).stat(), item.get('stamp')
        same = (isinstance(stamp, dict) and (stamp.get('job'), stamp.get('size'), stamp.get('mtime')) == (job, str(st.st_size), str(st.st_mtime_ns))
                and (stamp.get('id') == str(st.st_ino) or st.st_ino >> 64 != 0)) if new else when is None or st.st_mtime <= when + 1   # 超过 64 位的编号（ReFS）出片那边读不全，只核另外几样
    except (OSError, KeyError, TypeError, ValueError):
        same = False
    if not same:
        return checked_measure(dict(error=SWAPPED, mostly_black=None))
    part, fr, frames, lo, hi = item.get('range'), item.get('fps'), item.get('frames'), 0.0, math.inf
    if isinstance(part, dict) and span_ok(part.get('from'), part.get('to')):
        lo, hi = part['from'], part['to']
    elif not part and isinstance(fr, list) and len(fr) == 2 and all(type(v) in (int, float) and v > 0 for v in (*fr, frames)):
        hi = frames * fr[1] / fr[0]
    return checked_measure({**({'mostly_black': None} if new else {}), **m}, lo, hi)


def measured_film(work, scratch, film):
    """这条成片的实测，主版、副版都找。几次出片都写着这个名字时，取量的就是现在这个文件的那一次。没有记录回 None。"""
    from . import delivery_facts
    rel, hits = Path(film).relative_to(work).as_posix(), []
    for box in (Path(work) / scratch / 'cut').glob('*'):
        try:
            result, when = delivery_facts.completed(box)
            for item in [result, *(result.get('more') or [])]:
                if not isinstance(item, dict) or item.get('file') != rel:
                    continue
                got = measured_of(work, item, box.name, when)
                if got is None and item.get('stamp'):   # 一次编出两版的第二版没有单独量：有出片记录，算没量成
                    got = checked_measure(dict(mostly_black=None))
                if got is not None:
                    hits.append((got.get('error') != SWAPPED, when, got))
        except (OSError, ValueError, TypeError, AttributeError, RecursionError):
            continue
    return max(hits, key=lambda h: h[:2])[2] if hits else None


def black_said(black, mostly):
    """整幅黑（black）和大部分是黑的（mostly）是分开量的两遍，各说各的：None 是这一遍没量成，不说成一处也没有。两遍都量成、都没量到时回空。"""
    if black is not None and mostly is not None and not mostly:
        return '、'.join(map(spans, black))
    whole = '整幅黑的没量成' if black is None else f'整幅黑的 {"、".join(map(spans, black)) or "0 段"}'
    return whole + '；' + ('大部分是黑的没量成' if mostly is None else f'{"、".join(map(spans, mostly))}大部分是黑的，请看一眼' if mostly else '大部分是黑的 0 段')


ONE_COLOUR = '这几秒整幅画面是一个颜色，请看一眼是不是你要的。'   # 多半是显卡解码出错，也可能是自己的底色、绿幕：只请人看，不说成坏了


def report(m, sound=False):
    """出片后软件自己量的黑屏、静音、整体响度（出片的程序写在结果的 measured 里，见 shell/cut/export.cjs 的 inspect）写成给成员看的几行。
    时间都是时间线上的秒；有问题的单独列，说清时间线上那一段是空的还是有内容、下一步做什么。"""
    if not isinstance(m, dict):
        return ['这次出片的程序没量黑屏、静音和响度，回话前自己抽帧看画面、用 look listen 量声音，没确认的照实说没量成。']
    m = checked_measure(m)
    black, silence, loud = m['black'], m['silence'], m['loudness'] or {}
    mostly = m['mostly_black']   # 压着字幕、角标的黑，也可能是黑底的卡、片尾：请人看，不说成黑屏
    plain = [f'- {spans(x)}：{ONE_COLOUR}' for x in m['one_colour'] or []]
    if m.get('error'):
        return [f'出片后软件量黑屏、静音、响度没量成（{m["error"]}），回话前自己抽帧看画面、用 look listen 量声音，没确认的照实说没量成。',
                *(f'- {spans(x)}：这几秒大部分是黑的，请看一眼。' for x in mostly or []), *plain]
    lost = [] if sound else [f'- {what}没量成，回话前自己抽帧确认。' for what, got in (('整幅黑屏', black), ('大部分是黑的画面', mostly), ('整幅纯色画面', m['one_colour']))
                             if got is None]   # 哪一遍没量成就说哪一遍，另一遍照说
    lost += ['- 长静音没量成，回话前用 look listen 量一遍。'] if silence is None else []
    black, silence, mostly = black or [], silence or [], mostly or []
    # 时间线上一个出声的片段都没有（白模预演小片这类）：做成无声的，不是坏片（cut export 把无声预演当成坏片）
    mute = bool(loud.get('silent') and silence and all(isinstance(x, dict) and x.get('timeline') == 'empty' for x in silence))
    silence = [] if mute else silence
    head = f'出片后软件自己量过（多花 {m.get("seconds")} 秒，时间都是时间线上的秒）：'
    if not black and not mostly and not plain and not lost and not silence and loud.get('ok'):
        return [head + ('' if sound else '没有 0.25 秒以上的黑屏，') + f'没有 1.5 秒以上的静音，整体响度 {loud.get("i")} LUFS。这几个数是给你核对的，对用户只说' + ('' if sound else '没有黑屏、') + '没有长静音、声音大小合适，不报数。']
    if mute and not black and not mostly and not plain and not lost:
        return [head + MUTE_FILM]
    out = [head + '下面这几处要处理或确认。回话里照实说' + ('。' if lost else '，量出来有黑屏、静音的，不能说没有。'), *lost]
    for x in black:
        if x.get('timeline') == 'empty':
            out.append(f'- 黑屏 {spans(x)}：时间线上这一段是空的，画面轨、文字轨都没有看得见的片段。先看是不是故意留的：换场、停一下的不用改，回话里说一句是第几秒、为什么。真漏了画面才补一段，再重新出片；不为了去掉黑屏把后面的片段往前挪，声音和字幕会错开。')
        elif x.get('timeline') == 'content':
            out.append(f'- 黑屏 {spans(x)}：时间线上这一段有内容，画面是黑的（黑底字卡、黑场、素材这里本来就黑，或者不透明度太低）。故意的就不用改，回话里说一句；不是故意的，看这一段用的素材、入点和不透明度。')
        else:
            gaps = '、'.join(f'{short(a)} 到 {short(b)} 秒' for a, b in x.get('empty') or [])
            out.append(f'- 黑屏 {spans(x)}：其中 {gaps} 时间线上是空的，其余部分有内容但画面是黑的。先看是不是故意留的，故意的不用改，回话里说一句；真漏了画面才补上。')
    out.extend(f'- {spans(x)}：这几秒大部分是黑的，请看一眼。' for x in mostly)
    out.extend(plain)
    for x in silence:
        if x.get('timeline') == 'empty':
            out.append(f'- 静音 {spans(x)}：时间线上这一段没有出声的片段（声音轨、画面里的原声都没有）。该有口播、原声或配乐的话补上；本来就要停这么久，回话里说一句。')
        elif x.get('timeline') == 'content':
            out.append(f'- 静音 {spans(x)}：时间线上这一段有声音片段，但声音低于 -50 dB（素材这里本来就静，或者音量、淡入淡出把它压没了）。看一下这一段的音量。')
        else:
            gaps = '、'.join(f'{short(a)} 到 {short(b)} 秒' for a, b in x.get('empty') or [])
            out.append(f'- 静音 {spans(x)}：其中 {gaps} 时间线上没有出声的片段，其余有片段但很静。')
    if mute:
        out.append('- ' + MUTE_FILM)
    elif not loud.get('ok'):
        if loud.get('silent'):
            out.append('- 整片没有声音。确认声音轨没被静音、片段音量不是 0。')
        elif loud.get('i') is None:
            out.append('- 整体响度没量出来，用 look listen 量一遍。')
        else:
            out.append(f'- 整体响度 {loud.get("i")} LUFS，不在 -18 到 -12 之间，交付检查会打回。出片默认把声音调到竖屏 -14、横屏 -16；写了 --loudness 原样的，去掉再出一次。已经调过还不到的，原样再出也不会变，照上面调响度那一句做，先问用户。')
    return out


MUTE_FILM = ('时间线上一个出声的片段都没有，这条成片是无声的（比如白模预演小片），不是坏片，交付检查也不量它的声音。用户没要声音就照这样交，'
             '回话里说一句「这一版没有声音」；要声音就补上口播、配乐再出。')
VOICE_TRACK = re.compile(r'口播|旁白|配音|人声|解说|讲解|主讲|voice|\bvo\b|narrat', re.I)   # 和 ops.py 的 duck 认口播轨同一类名字
LATE_TAIL = 3.0   # 成片比口播、字幕多出这么多秒以上才提


def mix_hint(doc, name):
    """时间线上既有口播轨、又有别的有声片段（配乐、原声、音效）时，提一句 cut mix：用 cut mix 量，不用另出人声版。"""
    tracks = [t for t in (doc or {}).get('tracks') or [] if isinstance(t, dict) and t.get('kind') in ('audio', 'video') and not t.get('muted')
              and any(isinstance(c, dict) and not c.get('hidden') for c in t.get('clips') or [])]
    voice = [t for t in tracks if VOICE_TRACK.search(str(t.get('name') or ''))]
    if not voice or not any(t.get('kind') == 'audio' and t not in voice for t in tracks):
        return []
    return [f'口播比配乐、原声高几 dB：cut mix {name} 一条量出来（只看不改），不用另出只有人声的版本去听。']


def data_doc(data):
    """出片那一版时间线（字节）读成 dict；读不了回 {}。"""
    try:
        d = json.loads(data.decode('utf-8-sig') if isinstance(data, bytes) else data)
    except (ValueError, UnicodeDecodeError):
        return {}
    return d if isinstance(d, dict) else {}


def film_length(result, doc):
    """成片长几秒：帧数除以帧率（出片结果里的 fps，没有就用时间线画布的）；算不出回 None。"""
    frames, fr = result.get('frames'), result.get('fps')
    rate = fr[0] / fr[1] if isinstance(fr, list) and len(fr) == 2 and all(isinstance(x, (int, float)) and x > 0 for x in fr) else None
    if rate is None:
        canvas = doc.get('canvas') if isinstance(doc, dict) else None
        fps = seconds((canvas or {}).get('fps')) if isinstance(canvas, dict) else None
        rate = fps if fps and fps > 0 else None
    return frames / rate if isinstance(frames, (int, float)) and frames > 0 and rate else None


def clock(s):
    """188.4 -> 3 分 8.4 秒（188.4 秒）；不到一分钟只写秒。"""
    s = round(float(s), 1)
    return f'{int(s // 60)} 分 {short(round(s % 60, 1))} 秒（{short(s)} 秒）' if s >= 60 else f'{short(s)} 秒'


CONTRAST = 0.22   # 字的颜色和底下画面的亮度差（0 到 1）小于它算看不清


def luma(color):
    """#rrggbb 的亮度（0 到 1）；不是这种写法回 None。"""
    m = re.fullmatch(r'#?([0-9a-fA-F]{6})', str(color or '').strip())
    if not m:
        return None
    r, g, b = (int(m[1][k:k + 2], 16) / 255 for k in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def under_text(path, t, box, light_text):
    """成片第 t 秒、box（左、上、宽、高，都是占画面的几成）那一块画面有多亮（0 到 1）。字也在这一块里：字是浅色就取偏暗的那三成处，
    字是深色就取偏亮的那三成处，量的是字周围的底。量不出回 None。"""
    exe = shutil.which('ffmpeg')
    if not exe:
        return None
    x, y, w, h = box
    try:
        done = subprocess.run([exe, '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', '-ss', f'{max(0.0, t):.3f}', '-i', str(path), '-frames:v', '1', '-vf',
                               f'crop=iw*{w:.4f}:ih*{h:.4f}:iw*{x:.4f}:ih*{y:.4f},scale=64:-2,format=gray', '-f', 'rawvideo', '-'],
                              capture_output=True, timeout=30, creationflags=HIDE, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    data = sorted(done.stdout) if done.returncode == 0 else []
    if len(data) < 16:
        return None
    return data[int(len(data) * (0.3 if light_text else 0.7))] / 255


def contrast_report(work, doc, file, name):
    """没描边、没底条、没阴影的字，和成片里它底下那块画面差不多亮的，列出来。最多看 10 段。"""
    if not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list):
        return []
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    try:
        W, H = float(cv.get('width') or 1920), float(cv.get('height') or 1080)
    except (TypeError, ValueError):
        return []
    picks = []
    for t in doc['tracks']:
        if not isinstance(t, dict) or t.get('kind') != 'text' or t.get('hidden'):
            continue
        for c in t.get('clips') or []:
            try:
                if not isinstance(c, dict) or c.get('hidden') or not str(c.get('text') or '').strip():
                    continue
                if float(c.get('stroke_width') or 0) >= 0.15 or float(c.get('bg_alpha') or 0) >= 0.3 or float(c.get('shadow') or 0) >= 0.5:
                    continue
                lt = luma(c.get('color') or '#ffffff')
                if lt is not None:
                    picks.append((c, lt))
            except (TypeError, ValueError):
                continue
    found = []
    for c, lt in picks[:10]:
        try:
            text = str(c['text'])
            size = float(c.get('size') or 8) * float(c.get('scale') or 1)
            line_h = size * 7.5 * min(W, H) / 1080   # 1080 高的画布上字号 7.2 大约 54 像素高
            rows = text.split('\n')
            wide = min(max(len(r) for r in rows) * line_h, float(c.get('line_width') or 0.82) * W)
            tall = line_h * len(rows) * 1.3
            cx, cy = W * (1 + float(c.get('x') or 0)) / 2, H * (1 - float(c.get('y') or 0)) / 2
            w, h = min(1.0, wide * 1.4 / W), min(1.0, tall * 1.6 / H)   # 往外多留一点，量的是字周围的底
            x, y = min(max(0.0, cx / W - w / 2), 1 - w), min(max(0.0, cy / H - h / 2), 1 - h)
            lb = under_text(Path(work) / file, float(c['start']) + float(c['duration']) / 2, (x, y, w, h), lt >= 0.5)
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
        if lb is not None and abs(lt - lb) < CONTRAST:
            found.append((c, lt, lb))
    if not found:
        return []
    dark = all(lt < 0.5 for _, lt, _ in found)
    first = found[0][0].get('id') or '片段'
    return ['这几处字和底下的画面差不多亮，手机上看不清：' + '；'.join(
        f'{c.get("id")} 第 {short(float(c["start"]))} 到 {short(float(c["start"]) + float(c["duration"]))} 秒「{str(c["text"]).replace(chr(10), " ")[:12]}」'
        f'（{"深" if lt < 0.5 else "浅"}色字压在{"暗" if lb < 0.5 else "亮"}的画面上）' for c, lt, lb in found)
        + f'。给字加描边或底条再出一次：cut set {name} {first} stroke_width=0.3 stroke_color={"#ffffff" if dark else "#000000"}，或者 bg_alpha=0.5；'
        + f'也可以换{"浅" if dark else "深"}色字。']


def measure_note(work, box, doc, file, result, total):
    """出完整片后把剪辑说明、交付说明要的几样量好写成 实测.md（这次出片的草稿格子里，不进「导出」）：成片、时长、画幅帧率、编码码率、响度、
    黑屏静音、字幕条数、各轨几段、主轨每段用的哪个文件的第几秒到第几秒、口播实际用到和没用的原录音区间。回给回话的一句；写不成回空。
    主片出了、收尾没交齐的，多半缺的是说明：说明排在成片之后、还要自己再量一遍，到点没轮到。"""
    try:
        work = Path(work)
        tracks = [t for t in (doc or {}).get('tracks') or [] if isinstance(t, dict)]
        m = result.get('measured') if isinstance(result.get('measured'), dict) else {}
        lost, m = not m or bool(m.get('error')), checked_measure(m)   # 出错时也是一份非空的记录，不能当成量过
        loud = m['loudness'] or {}
        fr = result.get('fps')
        fps = f'{short(fr[0] / fr[1])} 帧/秒' if isinstance(fr, list) and len(fr) == 2 and fr[1] else '帧率没读到'
        quiet = '没量成' if m['silence'] is None else '、'.join(map(spans, m['silence'])) or '没有'
        black = black_said(m['black'], None if lost and not m['mostly_black'] else m['mostly_black']) or '没有'
        stem = Path(file).stem
        from . import delivery_facts
        srt = delivery_facts.subtitle_of(work / file)
        subs = subtitle_cues(doc)
        main_track = next((t for t in tracks if t.get('main')), None) or next((t for t in tracks if t.get('kind') == 'video'), None)
        cues = delivery_facts.cues(work, srt)
        size, number, _ = delivery_facts.longest(cues)
        sound = Path(file).suffix.lower() in ('.mp3', '.wav')
        lines = [f'# {stem} 实测（软件出片后量的，剪辑说明、交付说明照抄这几样，不用再量）', '',
                 f'- 成片：{file}', f'- 时长：{clock(total) if total else "没读到"}',
                 None if sound else f'- 画幅和帧率：{result.get("width")}×{result.get("height")}，{fps}，{result.get("frames")} 帧',
                 None if sound else f'- 编码：{result.get("encoder")}' + (f'，画面码率约 {result["rate"] / 1e6:g} Mbps' if isinstance(result.get('rate'), (int, float)) and result['rate'] > 0 else ''),
                 f'- 整体响度：{loud.get("i")} LUFS' if loud.get('i') is not None and not loud.get('silent') else '- 整体响度：这次没量到',
                 None if sound else f'- 黑屏（0.25 秒以上）：{black}',
                 None if sound or m['one_colour'] == [] else '- 整幅纯色画面（0.5 秒以上）：' + ('没量成，请看一眼成片。' if m['one_colour'] is None else f'{"、".join(map(spans, m["one_colour"]))}，请看一眼是不是你要的。'),
                 f'- 静音（1.5 秒以上）：{quiet}',
                 f'- 字幕：{len(cues)} 条，最长一行 {size} 字（第 {number} 条），字幕文件 {srt.relative_to(work).as_posix()}' if cues
                 else f'- 字幕：时间线有 {len(subs)} 条，没读到这条成片的字幕文件。',
                 '- 各轨：' + '；'.join(f'{t.get("id")}「{t.get("name") or ""}」{len([c for c in t.get("clips") or [] if isinstance(c, dict)])} 段' for t in tracks if t.get('clips')),
                 *delivery_facts.voice_note(doc or {})]
        if not sound and main_track and main_track.get('clips'):
            lines += ['', f'## 主轨 {main_track.get("id")}「{main_track.get("name") or ""}」每段用的素材（成片里第几秒 ← 素材第几秒）', '']
            for c in sorted((c for c in main_track['clips'] if isinstance(c, dict)), key=lambda c: c.get('start', 0))[:300]:
                s, d = float(c.get('start', 0)), float(c.get('duration', 0))
                if c.get('solid'):
                    what = f'纯色 {c["solid"]}'
                else:
                    i0, sp = float(c.get('in', 0) or 0), float(c.get('speed', 1) or 1)
                    what = f'{c.get("media")} 第 {short(i0)} 到 {short(i0 + d * sp)} 秒' + ('（定格）' if c.get('freeze') else '')
                lines.append(f'- {short(s)} 到 {short(s + d)} 秒 ← {what}')
        note = inside(work, box) / '实测.md'
        note = save_text(note, '\n'.join(x for x in lines if x is not None) + '\n', encoding='utf-8')
        return [f'本版能核实的时长、响度、字幕行长、各轨段数和口播删留都量好写在 {note.relative_to(work.resolve()).as_posix()}。交付说明里的数字和删留照这份填，只补剪辑理由，没量到的别猜。']
    except (Bad, OSError, ValueError, TypeError, KeyError, AttributeError, ZeroDivisionError):
        return []


def layout_report(doc):
    """竖屏成片的字是不是都挤在画面上半：最低的一段字（字幕也算）还在 65% 高度以上、最高的在上面两成里时，说一句并给能照抄的挪法。
    常见的是标题、要点、大字和字幕都挤在上半，下面一大截什么都没有。
    y 是画面中心往上多少（1 等于半个画面高），高度百分比 = (1 - y) / 2。"""
    if not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list):
        return []
    cv = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    try:
        if not float(cv.get('height') or 0) > float(cv.get('width') or 0) > 0:
            return []
    except (TypeError, ValueError):
        return []
    ys = {}
    for t in doc['tracks']:
        if isinstance(t, dict) and t.get('kind') == 'text' and not t.get('hidden'):
            got = [seconds(c.get('y')) or 0.0 for c in t.get('clips') or [] if isinstance(c, dict) and not c.get('hidden') and str(c.get('text') or '').strip()]
            if got:
                ys[t.get('id')] = (str(t.get('name') or ''), sorted(got)[len(got) // 2])
    if not ys:
        return []
    low, high = min(y for _, y in ys.values()), max(y for _, y in ys.values())
    if low <= -0.3 or high < 0.6:
        return []
    ep = str(doc.get('name') or '集名')
    tips = []
    for tid, (name, y) in ys.items():
        to = -0.42 if '字幕' in name else 0.62 if '标题' in name or y >= 0.75 else round(max(-0.2, min(0.3, y - (low + 0.42) * 0.6)), 2)
        if abs(to - y) >= 0.05:
            tips.append(f'cut set {ep} {tid} y={to:g}')
    return [f'注意竖屏版面：字都在画面上面 {round((1 - low) / 2 * 100)}% 以内，再往下三分之一什么都没有，平台上看着头重脚轻。'
            + (f'把字往中间挪（整条轨一起改）：{"；".join(tips)}；' if tips else '')
            + '字幕放在 y=-0.42（离底边 500 像素以上），要点在画面中间，标题在 y=0.62 上下；底不要纯黑，铺一张背景图或模糊画面。改好再出一版。']


def tail_report(doc, total):
    """口播和字幕停在第几秒、成片比它们长出多少：口播和字幕说完后还有很长一段只剩原声时提一句。只看名字像口播的声音轨和字幕轨；没有口播轨就不说。"""
    if not total or not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list):
        return []
    voice = None
    for t in doc['tracks']:
        if not isinstance(t, dict) or t.get('kind') != 'audio' or t.get('muted') is True or not VOICE_TRACK.search(str(t.get('name') or '')):
            continue
        for c in t.get('clips') if isinstance(t.get('clips'), list) else []:
            start, dur = (seconds(c.get('start')) or 0.0, seconds(c.get('duration'))) if isinstance(c, dict) else (0.0, None)
            if dur and dur > 0 and c.get('muted') is not True:
                voice = max(voice or 0.0, start + dur)
    if voice is None:
        return []
    cues = subtitle_cues(doc)
    subs = max((start + dur for start, dur, _, _ in cues), default=None)
    end = max(voice, subs or 0.0)
    if total - end <= LATE_TAIL:
        return []
    said = f'口播到第 {short(round(voice, 1))} 秒就完了' + (f'，字幕到第 {short(round(subs, 1))} 秒' if subs is not None else '，没有字幕')
    return [f'成片长 {clock(total)}，{said}：后面 {short(round(total - end, 1))} 秒没有口播也没有字幕，只有画面和原声。'
            '是有意留的就在回话里说一句；不是就把多出的画面和原声剪掉（cut rm 或 cut trim），再出一次。回话里说成片多长，照这里的数说。']


def review_nudge(ctx):
    """团队里有审片员、这件活还没问过它：出片时说一句（proof.py 的 nudge）。"""
    try:
        from . import proof
        return proof.nudge(ctx.get('mates'))
    except Exception:
        return ''


def proof_lines(work, box, file, doc, total, result, ep):
    """交片自查（proof.py）：字卡全程不动、字卡和字幕同一句当场说；同一句说了两遍、前后声音大小、角上的台标水印交给后台，查到的只提醒。"""
    try:
        from . import proof
        return proof.begin(work, box, file, doc, total, (result.get('width') or 0, result.get('height') or 0), ep)[0]
    except Exception:   # 这一项是提醒，算不出来不能拖垮出片的回话
        return []


def proof_missing(work, box, req, result):
    """整片早收过尾，自查记录却没写成（当时那份记录正被占着）：这次补建。已有的不动，不做自查的几种照旧不做。"""
    from . import export_status as status
    try:
        if ('snapshotHash' not in req or req.get('draft') or req.get('sound') or req.get('start') is not None or req.get('end') is not None
                or result.get('range') or status.SENSITIVE.search(req['file']) or status.optional(box / 'proof.json')):
            return []
        doc = data_doc(status.safe.read(box / 'timeline.json', status.LIMIT))
    except status.ERRORS:   # 成片已经核过了，补不了也照旧报
        return []
    return proof_lines(work, box, result['file'], doc, film_length(result, doc), result, Path(req['file']).stem)


def proof_show(work, scratch, args):
    """cut proof [编号或集名]：看某次出片的交片自查；不写就看最近一次。后台还在听的，等一会儿。"""
    from . import export_status as status
    from . import proof
    from . import saved_review
    want = args[0] if args else ''
    try:
        boxes = saved_review.command_boxes(work, scratch, want, showing=True)
    except ValueError as error:
        return str(error), 1
    if not boxes:
        return (f'没找到{"「" + want + "」" if want else ""}的交片自查记录。它跟着整片导出做（试看片、只导一段、只出声音的不做）：'
                '先 cut export 集名 出一版。'), 1
    text, code = proof.show(boxes[0], max(0, WAIT_NOW.get() - 5))
    return status.hide(text, load(boxes[0] / 'request.json') or {}, {}), code


def review_usage():
    from . import proof
    from . import review_log
    from . import delivery
    from . import closeout
    return closeout.USAGE + "\n" + delivery.USAGE + "\n" + review_log.USAGE + "\n" + review_log.GUIDE + "\n" + proof.REVIEW_USAGE


def review_cmd(work, scratch, args, ctx):
    """cut review [编号或集名] --verdict … ：找这一版出片的 proof.json（和 cut proof 同一个找法），写进审片结论。"""
    from . import proof
    p = argparse.ArgumentParser(prog='cut review', add_help=False)
    from . import review_log
    p.add_argument('--file')
    if args == ['--close']:
        from . import closeout
        result = closeout.run(ctx, ctx.get('emit'))
        return result['text'], int(not result['done'])
    if args[:1] == ['--reply']:
        from . import delivery
        return delivery.reply(work, scratch, args[1:])
    p.add_argument('--pending', action='store_true')
    p.add_argument('--from-message', type=int)
    for action in review_log.ACTIONS:
        p.add_argument('--' + action.replace('_', '-'))
    p.add_argument('--reason')
    p.add_argument('--locate')
    p.add_argument('--resolve', action='append', default=[])
    p.add_argument('--evidence', action='append', default=[])
    p.add_argument('target', nargs='?')
    p.add_argument('--verdict', default='')
    for k in ('must', 'suggest', 'confirm'):
        p.add_argument(f'--{k}', action='append', default=[])
    try:
        a, extra = p.parse_known_args(args)
    except SystemExit:
        return review_usage(), 1
    if extra:
        return f'不认识 {" ".join(extra)}。{review_usage()}', 1
    if a.reason is not None or any(getattr(a, name) is not None for name in review_log.ACTIONS):
        return review_log.decide(work, scratch, a, ctx)
    if a.pending:
        if len(args) != 1:
            return review_log.USAGE, 1
        try:
            items, stale = review_log.pending(work, scratch)
            lines = [f'未核。{path} 已变或缺失。' for path in stale]
            for item in items:
                if item.get('dispute') and ctx.get('seat') != 'viola':
                    ident = item['id']
                    lines.append(f'待裁定。{review_log.describe(item)}。Viola的依据为{item["dispute"]}。'
                                 f'撤销用 cut review --cancel {ident} --reason "撤销依据"。'
                                 f'维持用 cut review --uphold {ident} --reason "维持依据"。')
                elif item['kind'] == 'must':
                    lines.append(review_log.advice(item))
                else:
                    lines.append(('可以再改 ' if item['kind'] == 'suggest' else '拿不准 ') + review_log.describe(item))
            return '\n'.join(lines) or '没有登记待核项，不能据此认定审片通过。', 0
        except (Bad, OSError, ValueError, TypeError, KeyError):
            return '未核。请检查审片记录。', 1
    if a.file:
        if a.target:
            return '意见文字前加 --confirm。' + review_log.USAGE + review_log.GUIDE, 1
        return review_log.submit(work, scratch, a, ctx, a.file)
    from . import saved_review
    try:
        boxes = saved_review.command_boxes(work, scratch, a.target, writing=True)
    except ValueError as error:
        return str(error), 1
    if not boxes:
        return '没找到这一版出片的交片自查记录。先整片导出（cut export 集名），再记审片结论。', 1
    if callable(ctx.get('emit')):
        data = saved_review.obj(saved_review.read(boxes[0] / 'proof.json'))
        deferred = []
        capture = dict(ctx, emit=lambda tag, **fields: deferred.append((tag, fields)))
        receipt, code = review_log.submit(work, scratch, a, capture, data.get('film'), data.get('length'))
        if code:
            # A failed recheck has no new proof, but its round must still be recorded.
            for tag, fields in deferred:
                if fields.get('action') in ('retry', 'archive'):
                    ctx['emit'](tag, **fields)
            return receipt, code
    elif a.resolve or a.evidence:
        return '未核。请在审片任务中登记证据。', 1
    result = proof.review(boxes[0], a.verdict, a.must, a.suggest, a.confirm, str(ctx.get('seat') or ''))
    if result[1] == 0 and callable(ctx.get('emit')):
        for tag, fields in deferred:
            ctx['emit'](tag, **fields)
        return result[0] + '\n' + receipt, 0
    return result


def wrap_report(doc):
    try:
        from . import wrap
        return wrap.report(doc)
    except Exception:   # 这一项是提醒，算不出来不能拖垮出片的回话
        return []


def reframed(result):
    """换画幅那一版：怎么放进去的，哪些没法自动重排。"""
    f = result.get('frame')
    if not isinstance(f, dict):
        return []
    how = '原画面整个等比放进去，空出来的地方用同一画面放大模糊垫底' if f.get('fill') != 'crop' else '原画面居中裁满'
    out = [f'这一版换成了 {f.get("width")}×{f.get("height")}：{how}；字幕和文字摆进了新画幅的安全区。']
    moved = f.get('moved') or {}
    if moved.get('pictures'):
        out.append(f'这些画面片段手工摆过位置、大小或裁剪（编号 {"、".join(moved["pictures"][:12])}），换画幅时只是跟着原画面一起缩放、没有单独重排；'
                   '在新画幅里要另摆，就把这一集复制成新的一集改。')
    if moved.get('texts'):
        out.append(f'这些字转了角度或在动（编号 {"、".join(moved["texts"][:12])}），照原来的摆法放，可能出画面，看一眼这一版。')
    return out


def make_dir(folder):
    """建 字幕/ 文件夹。两个导出同时建它时，Windows 上后到的那个会回「拒绝访问」，可文件夹其实已经有了；这时不当成失败（字幕文件一份丢一份的原因）。"""
    for tries in range(6):
        try:
            folder.mkdir(exist_ok=True)
            return
        except OSError:
            if folder.is_dir():
                return
            if tries == 5:
                raise
            time.sleep(0.05 * (tries + 1))


def caption(work, data, file, replaced):
    """照出片用的那一版时间线（data），在成片旁边的 字幕/ 里写和成片同名的 .srt（名字带「字幕」的文字轨上的字，这些字已经烧进了画面）。回 (读出来的时间线或 None, 要说的几句)。
    兼容旧回执的 replaced 字段。旁挂和手改字幕都留在原处。"""
    lines, doc = [], None
    try:
        doc = json.loads(data.decode('utf-8-sig'))
        srt = subtitles(doc)
    except (ValueError, TypeError, AttributeError) as error:
        srt = None
        lines.append(f'字幕文件没写成（{error}），成片照样出好了。')
    if srt and file:
        # 这些字已经烧进了画面：字幕文件放进成片旁边的 字幕/ 里，不和成片并排同名，免得播放器自动再叠一套字幕
        from .delivery_facts import subtitle_file
        target = subtitle_file(file)
        try:
            if linked(work / target) or linked(work / Path(file).with_suffix('.srt')):
                raise Bad('字幕是链接')
            here = inside(work, target.parent) / target.name
        except Bad:
            return doc, lines + [f'字幕文件没写成：{target.parent.as_posix()} 指到了项目文件夹外面，成片照样出好了。']
        try:   # 成片已经出好了：字幕文件写不进去（只读、被播放器占着）只说一句，不把整次出片说成出错
            make_dir(here.parent)
            actual = save_text(here, srt, encoding='utf-8')
            if actual != here:
                target = target.with_name(actual.name)
                lines.append(f'原字幕已保留，新字幕另存为 {target.as_posix()}。')
            lines.append(f'字幕文件：{target.as_posix()}（照名字带「字幕」的文字轨写的，用户要单独的字幕文件、上传平台要传字幕时就是它）。'
                         '这些字已经烧进了画面，字幕文件特意放在「字幕」文件夹里、不放在成片旁边：放在旁边的话播放器会自动再叠一套，用户看到两套字幕。'
                         '跟用户提字幕文件时照这个说，不要把它挪到成片旁边。')
        except OSError as error:
            if error.errno == 28 or getattr(error, 'winerror', None) in (39, 112):
                lines.append(f'成片已出好，磁盘空间不足，没能写入 {target.as_posix()}。请腾出空间后再导字幕。')
                return doc, lines
            lines.append(f'字幕文件没写成：{target.as_posix()} 是只读的或者正被别的程序打开着，成片照样出好了。要字幕文件的话，关掉占着它的程序或去掉只读，再导一次。')
    return doc, lines


def stacked_subtitles(work, doc):
    """这一版的字幕轨和画面里已有的一层字幕叠在同一段时间上，成片会有两套字幕（比如画面轨用的是之前出的、已经烧了字幕的成片，
    时间线上又铺了一条双语字幕轨）。认得出的两种：画面轨用了之前出的成片，出它的那一版时间线（时间线/备份/ 里另存的）有可见的字幕轨，
    也就是字幕已经烧进了那条视频；画面轨用了 captions 做的字幕片（时间线/处理过的素材/ 里 字幕_、双语_ 开头的，本身就是一层字幕）。
    片源或生成的视频画面里本来就有的字认不出（要逐帧认字），不在这里。回要说的几句，最多 3 句。"""
    cues = subtitle_cues(doc)
    if not cues:
        return []
    work, out, seen = Path(work), [], set()
    try:
        kept = [f for f in (work / BACKUP).iterdir() if f.suffix.lower() == '.json' and f.is_file()]
    except OSError:
        kept = []
    for t in doc.get('tracks') or []:
        if not isinstance(t, dict) or t.get('kind') != 'video' or t.get('hidden') is True:
            continue
        for c in t.get('clips') if isinstance(t.get('clips'), list) else []:
            media = c.get('media') if isinstance(c, dict) and c.get('hidden') is not True else None
            start, dur = (seconds(c.get('start')) or 0.0, seconds(c.get('duration'))) if isinstance(media, str) else (0.0, None)
            if not dur or media in seen:
                continue
            over = [(s, d) for s, d, _, _ in cues if s < start + dur and s + d > start]
            if not over:
                continue
            path, why = Path(media), None
            if path.parent.as_posix() == '时间线/处理过的素材' and path.stem.startswith(('字幕_', '双语_')):
                why = f'{media} 是 captions 做的字幕片，本身就是一层字幕'
            else:
                tail = re.compile(re.escape('_成片_' + clean(path.stem)) + r'(?:_\d+)?$')
                made = next((f for f in kept if tail.search(f.stem) and subtitle_cues(load(f) or {})), None)
                if made is not None:
                    why = f'{media} 是之前出的成片，出它的那一版时间线（{BACKUP}/{made.name}）有字幕轨，字幕已经烧进了这条视频'
            if why:
                seen.add(media)
                a, z = max(start, min(s for s, _ in over)), min(start + dur, max(s + d for s, d in over))
                out.append(f'注意，成片里会有两套字幕：{t.get("id")} 轨上的 {why}；这一版又在第 {short(a)} 到 {short(z)} 秒铺了名字带「字幕」的文字轨，两套叠在画面上。'
                           '只留一套再出：用没烧字幕的那一版视频（出它时加 --without 字幕轨，或用 --variants 出的无字幕版），或者把这一版的字幕轨藏起来、删掉。')
    return out[:3]


def loudness_said(loud):
    """调响度那一步的回话：整条加了多少、成片量出来多少、压没压尖峰、离目标差多少。"""
    n = {k: float(loud[k]) if isinstance(loud.get(k), (int, float)) else None for k in ('from', 'to', 'gain', 'got', 'peak')}
    if n['got'] is None or n['gain'] is None:
        return f'整条声音调过响度（目标 {n["to"] or 0:g} LUFS），出完没量出来，用 look listen 量一遍。'
    said = (f'整条声音一起{"调大" if n["gain"] >= 0 else "调小"} {abs(n["gain"]):.1f} dB，从 {n["from"] or 0:.1f} LUFS 到 {n["got"]:.1f} LUFS（目标 {n["to"] or 0:g}），各处的音量比例没变'
            + (f'，真峰值 {n["peak"]:.1f} dBTP。' if n['peak'] is not None else '。'))
    if loud.get('limited'):
        said += '超过上限的短尖峰单独压到了上限以内，别处没动。'
    gap = (n['to'] or 0) - n['got']
    if gap > 0.5:
        said += f'离目标还差 {gap:.1f} LU，再推就会压扁响的地方，所以没有硬推。把这个差值照实告诉用户。' + spots_said(loud, n['got'])
    return said


def spots_said(loud, got):
    """哪几处把整条顶住了、各要降几分贝：一次列清楚，改一遍再出就够。"""
    found = loud.get('spots') if isinstance(loud.get('spots'), dict) else {}
    rows = [x for x in found.get('list') or [] if isinstance(x, dict)]
    said = '这个响度过得了交付检查，不用为它再出一次。' if got >= -18 else ''
    if rows:
        return said + (f'要更响得把下面 {len(rows)} 处调低（时间线上的秒），这会改掉用户调好的轻重，先拿这几处问用户，同意了再一次全调低、再导出，就能到 {found["goal"]:g} LUFS 上下：'
                       + '；'.join(f'{short(x["from"])} 到 {short(x["to"])} 秒降 {x["db"]:g} dB（音量乘 {10 ** (-x["db"] / 20):.2f}）' for x in rows)
                       + '。用 cut key --prop volume，每处四个关键帧：两头写原来的音量，里面 0.03 秒各写一个乘过的，别处不动。')
    if found:
        return said + '响的地方散在全片，逐处调不值得，原样再出也不会变。要更响得给声音做轻压缩（audiofix clean --compress），会改变轻重，先问用户。'
    return said


def finish(work, box, result):
    shutil.rmtree(box / 'profile', ignore_errors=True)   # 那个程序自己的临时用户目录，出成没出成都删
    leftovers(work)
    from .export_error import explain
    from . import export_status as status
    if not result.get('ok'):
        return '没出成片：' + explain(result) + f'用 cut wait {box.name} 核对这次记录。', 1
    # 各版的实测先核一遍：量的是不是现在这个文件、记录全不全。下面说到黑屏、静音、响度都只用核过的
    result = dict(result, measured=measured_of(work, result, box.name),
                  more=[dict(v, measured=measured_of(work, v, box.name)) if isinstance(v, dict) else v for v in result.get('more') or []])
    request = load(box / 'request.json') or {}
    if request.get('variants') or request.get('ranges'):
        items = [result, *(result.get('more') or [])]
        if not all(isinstance(m, dict) and m.get('ok') is True for m in items):
            return '未核。导出记录有缺失，请核对各版文件。', 1
        if request.get('variants'):
            if [m.get('variant') for m in items] != request['variants']:
                return '未核。多版导出结果不齐，请核对导出器版本。', 1
            folder = work / '导出'
        else:
            if len(items) != len(request['ranges']) or any(not isinstance(m.get('range'), dict) for m in items):
                return '未核。改动区间和试看文件数量不符。', 1
            folder = box / '试看'
        for item in items:
            rel = item.get('file')
            if not isinstance(rel, str) or (work / rel).parent != folder:
                return '未核。导出文件位置不对，请检查本次记录。', 1
            plain_export_path(work, rel)
        if request.get('variants'):
            from .delivery_facts import subtitle_file
            plain_export_path(work, subtitle_file(result['file']), optional=True)
            plain_export_path(work, Path(result['file']).with_suffix('.srt'), optional=True)
    from . import raw_kept
    data = (box / 'timeline.json').read_bytes()
    file = str(result.get('file') or '')
    stem = Path(file).stem
    fr = result.get('fps')
    per = f'每秒 {short(fr[0] / fr[1])} 帧，' if isinstance(fr, list) and len(fr) == 2 and all(isinstance(x, (int, float)) and x > 0 for x in fr) else ''
    if request.get('draft'):   # 试看片：在草稿区，不算交付，不写字幕、不另存时间线
        where = f'时间线第 {short(float(result["range"]["from"]))} 到 {short(float(result["range"]["to"]))} 秒，' if isinstance(result.get('range'), dict) else ''
        text = '\n'.join([
            f'试看片（不是成片）：{file}（{where}{result.get("width")}×{result.get("height")}，{per}{result.get("frames")} 帧，{result.get("seconds")} 秒出完）。',
            *[f'另有试看 {v["range"]["from"]:g} 到 {v["range"]["to"]:g} 秒，{v["file"]}。'
              for v in result.get('more', []) if request.get('ranges') and v.get('ok')],
            *dict.fromkeys(s for v in [result, *(result.get('more') or [])] if isinstance(v, dict) for s in raw_kept.said(v.get('rawKept'), trial=True)),
            *raw_kept.loose(result), *motion_said(result, request), *cpu_said(result),
            '它在这件活的草稿区，不在「导出」里，不算交出去的文件；自己看效果用，回话里不要把它当成片提，也不用删。用户看不到它，跟用户说进度时不提试看片，说「我先自己看了一遍」就行。看完觉得行，再不带 --draft 整片导出。',
            *report(result.get('measured'))])
        status.write(box, 'done.txt', text.encode())
        return text, 0
    part = result.get('range')
    if isinstance(part, dict):   # 只导了一段：审片、预览用，不写字幕文件、不另存时间线
        text = '\n'.join([
            f'只导了时间线第 {short(float(part.get("from") or 0))} 到 {short(float(part.get("to") or 0))} 秒这一段（整集 {short(float(part.get("of") or 0))} 秒）：{file}'
            f'（{result.get("width")}×{result.get("height")}，{per}{result.get("frames")} 帧，{result.get("seconds")} 秒出完）。',
            '这一段从 0 秒开始，每一帧画面、混出来的声音和整片导出时同一位置的一样（响度是按这一段单独拉的，和整片的会差一点），给审片、预览用；'
            '它不是成片，不要当成片交给用户。交付的成片要整片导出（不写 --from、--to）。', *raw_kept.said(result.get('rawKept')), *raw_kept.loose(result), *motion_said(result, request), *cpu_said(result), *report(result.get('measured'))])
        status.write(box, 'done.txt', text.encode())
        return text, 0
    kept = keep(work, request.get('file') or 'x.json', data, f'成片_{stem}')
    if request.get('sound'):
        lines = [f'声音：{file}（只有声音，{"wav 48 kHz 16 位双声道" if request["sound"] == "wav" else "mp3"}，{short(float(result.get("frames") or 0) / (fr[0] / fr[1]) if per else 0)} 秒，{result.get("seconds")} 秒出完）。']
    else:
        total = film_length(result, data_doc(data))
        lines = [f'成片：{file}（{result.get("width")}×{result.get("height")}，{per}{result.get("frames")} 帧，' + (f'长 {clock(total)}，' if total else '')
                 + f'用 {result.get("encoder")} 编码，{result.get("seconds")} 秒出完）。']
        lines.extend(cpu_said(result))
    lines.extend(raw_kept.loose(result))
    lines.extend(motion_said(result, request))
    if not request.get('variants') and not request.get('sound') and (older := shelve_older(work, file, film_sizes(box))):   # 只要一份声音：成片还是上一版那条，不挪
        lines.append(f'上一版 {"、".join(older)} 挪进了 导出/旧版/（没删），「导出」里只留这一版，用户不会拿错；回话里说一句旧版在哪。')
    if isinstance(request.get('exportNote'), str):
        lines.append(request['exportNote'])
    if request.get('codec') == 'hevc':
        from .more_export import hevc_said
        lines.append(hevc_said(work, file, result))
    if request.get('without'):
        lines.append(f'这一版没出 {"、".join(request["without"])}（--without），时间线文件本身没动。')
    if isinstance(result.get('rate'), (int, float)) and result['rate'] > 0 and not request.get('sound'):
        lines.append(f'画面码率照 --bitrate 定在 {result["rate"] / 1e6:g} Mbps。' if request.get('bitrate') else
                     f'画面码率按清晰度定在约 {result["rate"] / 1e6:g} Mbps（和剪辑规矩那张表一样，不用另外设）。')
    loud = result.get('loudness')
    if isinstance(loud, dict):
        lines.append(loudness_said(loud))
    doc, words = caption(work, data, file, result.get('replaced'))
    lines.extend(words)
    if not request.get('sound') and isinstance(doc, dict):
        lines.extend(stacked_subtitles(work, doc))
    lines.extend(raw_kept.said(result.get('rawKept')))
    lines.extend(naming(result))
    lines.extend(reframed(result))
    lines.extend(measure_note(work, box, doc, file, result, film_length(result, doc)))
    if not request.get('sound'):
        lines.extend(wrap_report(doc))   # 字幕折成三行以上的列出来
        lines.extend(tail_report(doc, film_length(result, doc)))
        lines.extend(layout_report(doc))
        if not request.get('without'):
            from . import quiet_film
            lines.extend(quiet_film.recheck(work, '.creator/scratch', Path(request.get('file') or '').stem, doc))
        lines.extend(contrast_report(work, doc, file, Path(request.get('file') or '').stem))
        lines.extend(proof_lines(work, box, file, doc, film_length(result, doc), result, Path(request.get('file') or '').stem))
    lines.extend(report(result.get('measured'), bool(request.get('sound'))))
    lines.extend(mix_hint(doc, Path(request.get('file') or '').stem))
    for more in result.get('more') or []:   # --also 多出的几版
        if more.get('ok'):
            lines.append(f'另一版：{more.get("file")}（{more.get("width")}×{more.get("height")}，{more.get("frames")} 帧，{more.get("seconds")} 秒出完）。')
            lines.extend(raw_kept.said(more.get('rawKept')))
            lines.extend(naming(more))
            lines.extend(reframed(more))
            lines.extend(report(more.get('measured')))
        else:
            lines.append('另一版没出成：' + explain(more))
    if not request.get('sound'):
        from . import earlier, too_fine, unmade
        made = [v for v in [result, *(result.get('more') or [])] if isinstance(v, dict) and v.get('ok') and v.get('file')]
        for v in made:
            unmade.film(work, [v['file']], [(r['from'], r['to']) for r in v.get('rawKept') or []])
        if older := earlier.said(work, 'film', Path(request.get('file') or '').stem, earlier.films(work, [v['file'] for v in made])):   # 同一集以前出的还在、没遮好的
            lines.append(older)
        if fine := earlier.said(work, 'fine', Path(request.get('file') or '').stem, too_fine.films(work, [v['file'] for v in made])):   # 以前的版本默认打得偏细的码，又导进来了
            lines.append(fine)
    lines.append(f'出这条成片的那一版时间线另存在 {kept}，以后改了时间线也找得回来。')
    lines.append(f'回话时告诉用户：在「剪辑」里打开「{Path(request.get("file") or "").stem}」就是出这条成片的那一版，能接着改、再导出。')
    text = '\n'.join(lines)
    status.write(box, 'done.txt', text.encode())
    return text, 0


MINE = ('export', 'wait', 'keep', 'format', 'proof', 'review')   # 出片这一半；别的子命令（new、add、show、subs…）是一步一步改时间线的那一半，在 ops.py 的 run 里


def overview():
    """cut 不带子命令或 cut help：先列全部子命令一行一条，再是出片的细写法。原来只给出片那一半，模型查不到怎么建一集、放片段
    。"""
    try:
        from . import ops
        lines = ['cut 的子命令，一条一行（要看某一条的细写法就运行 cut 子命令 -h，比如 cut add -h）：'] + [f'- {u}' for u in ops.USAGE.values()]
        from .cards import USAGE as card_usage
        lines.append(f'- {card_usage} 给竖屏字卡添加配乐、音效和运动。')
        from .evidence import USAGE as evidence_usage
        lines.append('- ' + evidence_usage)
        from .still import USAGE as still_usage
        lines.extend('- ' + line for line in still_usage.values())
        lines.append('- cut review [编号或集名] --verdict pass|fix|unsure 写审片结论。用 cut review -h 看写法。')
        from .project_cmd import USAGE as project_usage
        lines.append('- ' + project_usage)
        lines.append('- cut history list [集名] 查看各集或某一集的存档。用 cut history --help 查看恢复、比较和分出新版本的方法。')
        names = list(dict.fromkeys(m.group(1) for line in lines[1:] if (m := re.match(r'^- (?:\S+用 )?cut ([a-z][\w-]*)', line))))
        lines.insert(1, '全部子命令（先看这一行，下面一条一行细写）：' + ' '.join(names + [m for m in MINE if m not in names]))   # 输出被截短时也看得到每一个名字（免得成员漏看某个子命令）
    except ImportError:
        lines = []
    return '\n'.join(lines + ['- cut export 集名 …、cut wait 编号、cut keep 集名、cut format：出片这一半，写法在下面。', '', USAGE])


def run(args, ctx):
    later = IN_LATER.set(ctx.get('cut_later') is True)
    token = WAIT_NOW.set(HOLD_S if holds_slot() else wait_limit(ctx))
    try:
        return run_now(args, ctx)
    finally:
        WAIT_NOW.reset(token)
        IN_LATER.reset(later)


def figures_landed(work, target, ctx):
    """出片以前，时间线上的数字卡照现在的口播再算一遍（anim landed）：放好以后卡挪过、变过速、口播又剪过的，说到那个数时画面上可能还没停稳。
    回 (给成员的话, 要不要先等渲完)。换不成的照原来那一版出片，不因为一张卡出不了片。没有动画、接不上动画插件、集名不对的都当没事，后面出片自己会说。"""
    hand = ctx.get('cut_landed')
    name = str(target).replace('\\', '/').strip().strip('/')
    name = (name[len(DIR) + 1:] if name.startswith(DIR + '/') else name).removesuffix('.json')
    path = Path(work) / DIR / f'{name}.json'
    try:
        if not callable(hand) or '/' in name or '处理过的素材/动画/' not in path.read_text(encoding='utf-8'):
            return '', 0
    except (OSError, ValueError):
        return '', 0
    # 由剪辑这边叫动画插件时，核心只带剪辑自己的交接；动画那边要问讲话、要把卡换上，用的都是剪辑的命令，在这里给它
    ctx.setdefault('anim_said', lambda called, file: run(['said', called, file], ctx))
    ctx.setdefault('anim_put', lambda called, file: run(['add', called, '--rows', file, '--producer-exit', '0'], ctx))
    began = time.monotonic()
    text, code = hand(name, f'{DIR}/{name}.json')
    WAIT_NOW.set(max(10, WAIT_NOW.get() - (time.monotonic() - began)))   # 换卡用掉的时间算在这一次调用里，出片少等一会儿
    text = str(text or '').strip()
    if code in (0, 2):   # 2：正在渲，先等一次
        return text, code == 2
    return f'时间线上的数字卡这次没能照口播再对一遍（{(text.splitlines() or ["没有回话"])[0].rstrip("。")}），照现在的样子出片。', False


def run_now(args, ctx):
    if args[:1] == ['--reply']:
        from .handover import draft
        return draft(args[1:], ctx)
    if args[:1] == ['outside'] and ctx.get('outside'):   # 别的 AI 软件直接改（headless/direct.py）；成员的 ctx 里没有它
        from .outside import command
        return command(args, ctx)
    if args[:1] == ['evidence']:
        from .evidence import command
        return command(args[1:], ctx)
    if args and (args[0] in ('still', 'peek') or
                 (args[0] == 'review' and any(x == '--since' or x.startswith('--since=') for x in args[1:]))):
        from .still import command
        return command(args, ctx)
    if args[:1] == ['project']:   # 小薇工程文件：发给别人接着剪、收回对方改好的
        from .project_cmd import command
        return command(args[1:], ctx)
    if args and args[0] == 'history':
        try:
            from .history import command as history_command
        except ModuleNotFoundError as error:
            if error.name == f'{__package__}.history':
                return '这个版本还没有剪辑历史。请先用 cut show 查看当前时间线。', 1
            return '剪辑历史缺少依赖。请检查安装是否完整。', 1
        except ImportError:
            return '剪辑历史未能加载。请检查安装是否完整。', 1
        return history_command(args, ctx)
    if not args or args[0] in ('-h', '--help', 'help'):
        return overview(), 1 if not args else 0
    if args[0] in MINE and (args[1:2] == ['help'] or '-h' in args[1:] or '--help' in args[1:]):
        if args[0] == 'review':
            from .still import USAGE as still_usage
            return review_usage() + '\n' + still_usage['review'], 0
        return USAGE, 0   # cut export -h：照实给写法、退出码 0
    if args[0] not in MINE:
        try:
            from . import ops
        except ImportError:
            ops = None
        if ops is not None:
            text, code = ops.run(args, ctx)
            if not code and not any(x in ('--help', '-h', 'help') for x in args):
                text += edit_note(args, ctx)
            return text, code
    scratch = str(ctx.get('scratch') or '.creator/scratch')
    try:
        if args[0] == 'wait':
            from . import project_cmd
            a = parser().parse_args(args)
            if a.stop:
                if not a.job:
                    raise Bad('停止导出需要八位编号，请先用 cut wait 查看。')
                if project_cmd.mine(Path(ctx['work']).resolve(), scratch, a.job):
                    return project_cmd.wait(Path(ctx['work']).resolve(), scratch, a.job, ctx, stop=True)
                return request_stop(ctx, scratch, a.job)
            if project_cmd.mine(Path(ctx['work']).resolve(), scratch, a.job):
                return project_cmd.wait(Path(ctx['work']).resolve(), scratch, a.job, ctx)
            if not a.job and (going := project_cmd.listing(Path(ctx['work']).resolve(), scratch)):
                text, code = wait(Path(ctx['work']).absolute(), scratch, a.job)
                return '\n'.join([*going, text]), code
            return wait(Path(ctx['work']).absolute(), scratch, a.job, stopping=ctx.get('stopping'))
        if args[0] == 'export':
            from . import export_status as status
            status.folder(Path(ctx['work']).absolute(), scratch)
        work = Path(ctx['work']).resolve()
        if args[0] == 'proof':   # 交片自查：成员交片前自己看一遍
            return proof_show(Path(ctx['work']).absolute(), scratch, args[1:2])
        if args[0] == 'review':   # 审片结论记进那一版的 proof.json，窗口在成片卡片旁边列出来
            return review_cmd(Path(ctx['work']).absolute(), scratch, args[1:], ctx)
        a = parser().parse_args(args)
        if a.op == 'format':
            return SPEC.read_text(encoding='utf-8'), 0
        if a.op == 'keep':
            result = keep_current(Path(ctx['work']).absolute(), a.target)
            label = '当前内容已有备份，不重复保存' if result['duplicate'] else '已另存一份'
            return f"{label}：{result['file']}。现在可以改 {result['source']} 了。", 0
        if a.op == 'export':
            if a.fast and not a.draft and not fast_allowed(ctx):   # 正式成片降成快的，用户没说：照出，记进这件活（result.json 的 missed）
                a.unasked = True
                emit = (ctx or {}).get('emit')
                callable(emit) and emit('fast_unasked', target=a.target)
            from .draft_points import requested
            if not (a.check_tail or a.audio or a.draft or a.start is not None or a.end is not None):
                a.check_jianying = a.check_jianying or requested(ctx)
            if a.check_jianying:
                a.draft_hand = ctx.get('cut_draft_points')
            if a.variants is not None or a.changed or a.check_jianying:
                work = Path(ctx['work']).absolute()
            if not str(a.loudness).strip() and ctx.get('sound_target'):
                a.task_loudness = ctx['sound_target'](work, ctx.get('job'))[0]
            before, waiting = ('', False) if a.check_tail or a.audio else figures_landed(work, a.target, ctx)
            if waiting:
                return before + '\n这次还没出片，渲好以后原样再运行一次。', 1
            try:
                text, code = export(work, scratch, a, ctx.get('stopping'), ctx.get('job'))
            except Bad as error:   # 没出成片，数字卡重定过的那句也得说；剪辑点那几句不带，时间线中途变了它就过期了
                return before + '\n' * bool(before) + str(error), 1
            text = before + '\n' * bool(before) + text
            if getattr(a, 'draft_note', ''):
                text = a.draft_note + '\n' + text
            if "later '@cut' wait " in text or a.check_tail:
                return text, code
            return text + review_nudge(ctx) * (code == 0), code
        return USAGE, 1
    except Bad as error:
        return str(error), 1
    except (ValueError, RecursionError, OverflowError) as error:
        if args[0] in ('export', 'wait'):
            from .export_error import swallowed
            return swallowed(error, args[0]), 1
        raise
    except OSError as error:
        if args[0] in ('export', 'wait'):
            from .export_error import swallowed
            return swallowed(error, args[0]), 1
        return f'读写文件出错：{error.strerror or error}。确认文件没被别的程序占着再试。', 1
