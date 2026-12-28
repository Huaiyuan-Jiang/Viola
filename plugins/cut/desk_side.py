"""What only film work needs of a job's own flow, said for the core: core/for_model/kit.py side() finds this file by its name in whichever
plugin keeps one and calls a function of it by name, in the core's own process. The core names no plugin; with no such file, or when a
function here fails, a job goes on as in a project with no film work.

- the handover: an answer that says no black screen over a measured one (handed), a film its record has no line for (handed, record_films),
  a film made fast that nobody asked to be fast (fast_unasked); a number for each place that goes back (numbered), those let stand before (stood), its kind
  (sorts); how what is still owed, and what could not be checked, is told the user (closing);
- a film many phones cannot play (unplayable);
- work on speech: which words ask for it (speech), whether anything here turns speech into words (deaf), what a seat is told (hear);
- what a member taking over is shown of the timelines (so_far);
- the commands a member is told to copy, and those it sends back (copyable.py: told, asked for as as_told, and given; safe for
  those a plugin writes into a file; marked, reopened: one member passed on, told the same after the software was closed), and how what they
  wrote is kept in the record the user reads (recorded);
- the words of a command the user reads in the cut page (shown_why, why_words); what a cut command sets, for what is put away (settings, rows).

The words a member or the user reads are settled ones. Standard library only, nothing kept from one call to the next, nothing of core imported.
"""
import contextlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .copyable import given, marked, recorded, reopened, safe, told as as_told   # noqa: F401  the core asks this file for them. This file is a package to those beside it: a name here hides the file of that name (told.py)

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def load(path):
    """A JSON file of the software's, tried again for a few seconds while someone else holds it (as core/events.py load); None when it is not there."""
    for left in range(100, -1, -1):
        try:
            return json.loads(Path(path).read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            return None
        except RecursionError:
            raise ValueError('JSON 一层套一层太深，读不了') from None
        except PermissionError:
            if not left:
                raise
            time.sleep(0.03)


def peek(path):
    """The same, {} when it cannot be read or is not whole."""
    try:
        return load(path) or {}
    except (OSError, ValueError):
        return {}


def touched(p, since):
    """A file written at `since` or later; one removed or changed while it is looked at is not (as core/desk/job.py touched)."""
    try:
        return p.is_file() and p.stat().st_mtime >= since
    except OSError:
        return False


def sent(name, args, work, since, out, user=False, top=None):
    """A plugin's command has run: what it sent on or made that shows seconds a mask was asked for, without the mask as last asked, is said after its own words (unmade.py), and so are the drafts and projects exported before that still show them (earlier.py). Only said, never held back."""
    from . import earlier, unmade
    text, code = out if isinstance(out, tuple) else (str(out), 0)
    more = '\n'.join(x for x in (tell(name, args, str(text), work, since, user, top) for tell in (unmade.after, earlier.after)) if x)
    if not more or str(text).lstrip().startswith(('{', '[')):
        return out   # an answer that is JSON stays whole: the user is told of it at the handover
    return (f'{text}\n{more}', code) if isinstance(out, tuple) else f'{text}\n{more}'


def passed_on(work, path, top=None):
    """What the user should hear of one film before passing it on, looked at from a phone: a line for each stretch a mask was asked for and this film does not carry as last asked."""
    from . import unmade
    return unmade.told(work, path, top)


NO_BLACK = re.compile(r'没有[^，。；\n]{0,12}黑屏|无黑屏|不黑屏|no black', re.I)
BLACK = ('这是软件发回来的，不是新任务。你刚才给用户的回话说没有黑屏，可这件活最后一次出片，软件量到了黑屏：\n{items}\n'
         '逐段看一眼：真漏了画面的补上再出片；故意的（黑底字卡、黑场）不用填，照样出，在回话里单起一行写「照样出 编号：原因」，比如「照样出 1：转场的黑场」。用户看不到那一行。'
         '然后把回话完整地重写一遍，有黑屏的地方照实说。')


def black(record, started, reply, had=()):
    """Black stretches the latest export of this job measured (an export's measured.black in its result), when the answer says there are none: (a sentence for
    each that is to go back, the ones the member gave a reason for in an earlier job or was sent back over before it waited (had): not sent back, but the user, who reads that there is none, is told)."""
    if not NO_BLACK.search(reply or ''):
        return [], []
    job = load(Path(record) / 'job.json')
    scratch = Path(job['work']) / job['scratch']
    made = [(p.stat().st_mtime, p) for p in scratch.glob('*/*/result.json') if p.stat().st_mtime >= started - 1 and 'measured' in peek(p)]   # whichever plugin's
    result = (load(max(made)[1]) or {}) if made else {}
    from . import reasons
    found = [reasons.dark(Path(str(result.get('file') or '成片.mp4')).name, b) for b in (result.get('measured') or {}).get('black') or [] if isinstance(b, dict)]
    return reasons.stood(Path(record).parents[1], job['work'], job['scratch'], peek(Path(record) / 'card.json').get('task') or '', found, had) if found else ([], [])


UNLOGGED = ('这是软件发回来的，不是新任务，活不用重做。这一轮交给用户的成片还没记进 导出/交付记录.md：{names}。'
            '在它末尾追加一行（日期、文件名、和上一版差在哪、交到了哪里，没有这个文件就新建），再把回话完整地说一遍。')


def any_text(raw):
    """Bytes a member wrote, as text: UTF-8 (with or without a BOM), UTF-16 with its BOM, GB18030, the system's code page; never an error."""
    import locale
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16', 'replace')
    for code in ('utf-8-sig', 'gb18030', locale.getpreferredencoding(False)):   # cp1252 takes almost any bytes: last
        try:
            return raw.decode(code)
        except (UnicodeDecodeError, LookupError):
            pass
    return raw.decode('utf-8', 'replace')


def unlogged(work, started, reply):
    """Films this job put in 导出/ and its answer names that 导出/交付记录.md has no line for yet (every film handed over gets one)."""
    made = [p.name for p in (Path(work) / '导出').glob('*') if p.suffix.lower() in ('.mp4', '.mov', '.mkv', '.webm') and p.name in (reply or '')
            and touched(p, started - 1)]   # one removed meanwhile is not counted
    log = Path(work) / '导出' / '交付记录.md'
    kept = any_text(log.read_bytes()) if made and log.is_file() else ''   # in whatever encoding the member wrote it (PowerShell 5.1's
    # Add-Content writes the system's code page, and a finished, checked film was reported as stopped)
    return [n for n in made if n not in (kept or '')]


COLUMNS = dict(day=re.compile(r'日期|时间|日子'), file=re.compile(r'文件|成片|交了什么|名称|交付物|版本'), note=re.compile(r'说明|备注|改动|内容|变化|差别'))
NOTED = '软件补记：回话里交了这一版，成员没登记；和上一版差在哪没写'


def record_films(work, names):
    """「没记进交付记录」退回去常是白退，程序知道是哪个文件、在导出里，就自己在 导出/交付记录.md 补记，回补上的名字。
    没有表格的末尾加一行字；只有一张认得出的表格（表头、分隔行、有文件那一列）就照表头的列名填一行，接在表格最后一行后面；
    几张表、没有分隔行、认不出哪列是文件的不补，回空，交给只提示。原来的编码和换行；先写同目录的临时文件再整份替换，
    替换不成原文件不动。读不出是 UTF-8 的、是链接的不碰。"""
    from . import live
    log = Path(work) / '导出' / '交付记录.md'
    try:
        with live.Lock(work, '.交付记录'):
            for _ in range(3):
                result = _record_once(work, log, names)
                if result is not None:
                    return result
    except (OSError, live.Busy, live.Bad):
        pass
    return []


def _record_once(work, log, names):
    from . import live
    try:
        if not live.plain_file(log) or not log.resolve().is_relative_to(Path(work).resolve()):
            return []
        raw = log.read_bytes() if log.is_file() else None
        text = (raw or b'').decode('utf-8-sig')
    except (OSError, UnicodeDecodeError, ValueError):
        return []
    names = [n for n in dict.fromkeys(names) if n not in text and n.replace('|', '\\|') not in text]
    if not names:
        return []
    eol, day = '\r\n' if '\r\n' in text else '\n', time.strftime('%Y-%m-%d')
    lines = text.splitlines() if text else ['# 交付记录', '']
    rows = [i for i, x in enumerate(lines) if x.lstrip().startswith('|')]
    if rows:
        cut = lambda x: [c.strip() for c in x.strip().strip('|').split('|')]
        head, at = cut(lines[rows[0]]), rows[-1] + 1
        find = lambda kind, skip=-1: next((i for i, c in enumerate(head) if COLUMNS[kind].search(c) and i != skip), None)
        where = dict(day=find('day'), file=find('file'))
        where['note'] = find('note', where['file'])
        if (rows != list(range(rows[0], at)) or len(rows) < 2 or not re.fullmatch(r'[\s|:-]*-[\s|:-]*', lines[rows[0] + 1])
                or len(cut(lines[rows[0] + 1])) != len(head) or where['file'] is None):
            return []   # 几张表、没有分隔行、认不出文件那一列：认不准，不补
        def row(name):
            cells = [''] * len(head)
            for kind, said in (('day', day), ('file', name.replace('|', '\\|')), ('note', NOTED)):
                if where[kind] is not None:
                    cells[where[kind]] = said
            cells[where['file']] += f'（{NOTED}）' * (where['note'] is None)
            return '| ' + ' | '.join(cells) + ' |'
        added = lines[:at] + [row(n) for n in names] + lines[at:]
    else:
        added = lines + [f'- {day} {n}（{NOTED}，交到 导出/{n}）' for n in names]
    from .temp_folder import TempFolder
    log.parent.mkdir(exist_ok=True)
    with TempFolder(dir=log.parent) as stage:
        temp = Path(stage) / '交付记录.md'
        temp.write_bytes(b'\xef\xbb\xbf' * (raw or b'').startswith(b'\xef\xbb\xbf') + (eol.join(added) + eol).encode('utf-8'))
        if not live.plain_file(log) or not log.resolve().is_relative_to(Path(work).resolve()):
            return []
        if raw is None:
            try:
                if os.name == 'nt':
                    os.rename(temp, log)
                else:
                    from .new_files import link_new
                    link_new(temp, log)
            except FileExistsError:
                return None
        else:
            if not log.is_file() or log.read_bytes() != raw:
                return None
            os.replace(temp, log)
    return list(names)


def handed(record, work, started, reply, had=()):
    """What a handover says or leaves out of its films, against what is there: blacks, the black stretches measured when the answer says there
    are none; unkept, the films it names with no line in the record. Each with the words it goes back to the member with (black_said, its places
    to be put in; unkept_said). dark: the black it gave a reason for in an earlier job and still says is not there, for the user."""
    (blacks, dark), unkept = black(record, started, reply, had), unlogged(work, started, reply)
    return dict(blacks=blacks, dark=dark, unkept=unkept, unkept_said=UNLOGGED.format(names='、'.join(unkept)), black_said=BLACK)


def numbered(work, scratch, found, had=()):
    """What goes back to the member, each place under a number: texts, one for each of found; places, every place of this job with its number,
    given back as `had` the next time. The member lets a place stand by its number, 「照样出 1：原因」 (reasons.py)."""
    from . import reasons
    return reasons.numbered(work, scratch, found, had)


def sorts(found):
    """{place: its kind, one of for_user.KINDS or ''}: as the check that found it says (kind, or kinds place by place), or as for_user.py knows the sentence."""
    from . import reasons
    return reasons.sorts(found)


def stood(home, work, scratch, task, found, had=()):
    """What is about to go back to the member, less the places it gave a reason for in an earlier job that are as they were and that the user did
    not bring up, and those of `had`, sent back already in this piece of work before it waited for a teammate: (what still goes back, the places taken
    out). home: the project's .creator (reasons.py)."""
    from . import reasons
    return reasons.stood(home, work, scratch, task, found, had)


def closing(home, work, scratch, end):
    """The end of a job that hands over a film (reasons.py, told.py): its reasons set to the places still there and kept with the project (reasons, no_reason), the
    answer without the numbered lines (reply), and what the software tells the user itself: of what is still there (left), of what it could not check (unsure).
    end: places, as numbered; left, the places still there; replies, [(how many had a number as it was written, the answer)], the last the user's; kinds, as
    sorts; unchecked; said, what the user was told in the chat; settled, the ones already in words for the user; seat, whose job; up, the teammates who asked, when the user
    did not: nothing is said now, what the user must hear waits for the end of their job; seats, all there are; since, when this piece of work began.
    What was never sent back (unchecked) is told with the places still there when its check marked it a kind the user must hear; rest: the others, kept in the record only."""
    from . import reasons
    return reasons.closing(home, work, scratch, end)


def once(home, where, what, content, why='', job=None):
    """The same for any other check, a command's or a page's: (let by, the reason given). Once a job over one place, never again with a reason while its content is the same."""
    from . import reasons
    return reasons.once(home, where, what, content, why, job)


def sent_back(found):
    """What the user reads as the member is asked to go over it: what does not agree, and apart from it what could not be checked, each counted by itself."""
    from . import told
    return told.sent_back(found)


def plainly(left, settled=()):
    """Each place still owed as a fact in words for the user (for_user.py), never the words it went back to the member with."""
    from . import told
    return told.plainly(left, settled)


def fast_unasked(log):
    """Films it made fast (no panel motion) that the user never asked to be fast (cut export --fast): owed to the user, kept in missed."""
    return [f'{e.get("target") or "成片"} 这一版为了赶时间没带慢推（用户没说可以快出）' for e in log if e.get('kind') == 'cut.fast_unasked']


PLAYS, VIDEO = ('yuv420p', 'yuvj420p', 'nv12'), ('.mp4', '.mov', '.m4v', '.mkv')   # 8-bit 4:2:0, what every phone plays
RICH = re.compile(r'10\s*(?:位|bit|比特)|HDR|4:2:2|4:4:4|ProRes|无损|lossless', re.I)   # the user asked for more than phones play
PLAY_FIX = '重新导出画面，加上 -pix_fmt yuv420p（8 位 4:2:0），存回同一个文件名就行（这件活刚做的这份不算上一版）。用户明说要 10 位、HDR 成片时不用改，回话里说清手机可能放不了。'


def unplayable(work, films, task=''):
    """Those of a job's new pieces many phones and browsers cannot play, whatever checks the user switched on: H.264 kept in 10 bits, 4:2:2 or 4:4:4 (a 10-bit
    source exported as High 10 H.264 shows no picture in many players). Not when the user asked for such; nothing without ffprobe."""
    out = []
    for rel in [] if RICH.search(task or '') else [r for r in films if Path(r).suffix.lower() in VIDEO]:
        try:
            done = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name,pix_fmt', '-of', 'csv=p=0', str(Path(work) / rel)],
                                  capture_output=True, stdin=subprocess.DEVNULL, creationflags=HIDE, timeout=60)
        except (OSError, subprocess.SubprocessError):
            break
        codec, _, kind = done.stdout.decode('utf-8', 'replace').strip().partition(',')
        if codec == 'h264' and kind.strip() and kind.strip() not in PLAYS:
            out.append(dict(code='play', where=rel, problem='很多手机和浏览器放不了这个成片（画面存成了少见的格式）。', fix=PLAY_FIX))
    return out


SPEECH = re.compile(r'字幕|台词|讲话|说的话|口播|转写|听写|subtitle|caption|transcri', re.I)
# taken out first, as no work on speech: subtitles taken away or restyled, how loud the talk is, words to the AI about its own talk, a part with no talk made shorter
UNSPEECH = re.compile(r'(?:去掉|删掉|删除|去除|不要|别加|不加|关掉|拿掉)[^，。,.\n]{0,4}字幕|字幕[^，。,.\n]{0,4}(?:去掉|删掉|删除|去除|不要|关掉|拿掉)|remove (?:the )?subtitles?|no subtitles?'
                      r'|字幕的?(?:文字|字)?(?:太大|太小|大一|小一|大些|小些|大点|小点|改大|改小|调大|调小|放大|缩小|大小|颜色|字体|字号|位置|样式|描边|居中|往上|往下|上移|下移)'
                      r'|(?:说话|讲话|人声|口播)的?(?:声音|音量|声|语气)|(?:你|您)(?:的|刚才|刚刚|之前|上次|这次|回话里|回复里)*(?:说|讲)|(?:回话|回复|回答)[^，。,.\n]{0,3}(?:精简|简短|简单|啰嗦|客气)'
                      r'|(?:转场|片头|片尾|黑场|空镜|风景|延时|背景音乐|音乐|BGM|文字|标题|logo)[^，。,.\n把将和]{0,3}?(?:剪短|缩短|精简|浓缩|缩到|剪到|剪成|压到|压成|缩成)|shorten (?:the )?(?:transitions?|intro|outro|titles?|music|logo)', re.I)
# choosing what to keep by what is said (highlights, cutting a talk shorter): as deaf without an ear as subtitles; pictures alone cut it blind
CONTENT = re.compile(r'精华|集锦|金句|摘要|讲了什么|说了什么|(?:挑|选|找|剪|做|留)[^，。,.\n]{0,3}(?:高光|亮点)|(?:高光|亮点)(?:片段|时刻|镜头|集锦|合集|部分|瞬间)|剪短|缩短|精简|浓缩|说话的'
                     r'|(?:剪|删|去|拿)[^，。,.\n]{0,6}(?:废话|口误|卡壳)|(?:废话|口误|卡壳)[^，。,.\n]{0,6}(?:剪|删|去|拿)|(?:剪|压|缩)(?:成|到)[^，。,.\n]{0,6}(?:秒|分钟)|highlights? (?:reel|video|clip)|shorten|summar', re.I)
LIGHT = '用户同意它听哪一段，就只截出那一段，请它听一遍照写，时间到半秒左右就够；剪开的地方要卡到零点几秒，拿到听写后自己用工具量，别叫它切小段、量音量、放慢重听（它每多走一步都要想一两分钟，用户在等）。用户同意它听的录音超过 1 分钟时例外：先用 ffmpeg 切成 60 秒以内的小段，一段一段交给它，整段几分钟的声音交给它，会撑爆它的上下文、以连接断收场。'   # a hearer told 0.1 s spent 10 to 24 slow steps measuring
# an AI that hears is on the network: the recording leaves the user's computer with it, so it listens when the user said it may, never because the software says so
SAID_SO = '录音会发到网上给它，用户同意只认本人点听音卡。项目开着 material 时先用它转一遍。'
UNLESS = dict(ask='让 {title} 核原声前，由软件出卡。用户不发就用现成文字，或请用户在设置里装本地转写工具。',
              alone='这次也不能再问用户，不申请帮手。先把本机能做的做完，说清哪些没核。下次可以装本地转写工具，或申请让 {title} 核原声。',
              picked='挑精华先凭画面和声音的起伏做完，需要按讲话挑时说清哪些没核。可以装本地转写工具，或申请让 {title} 核原声。')
HEAR_MATE = '同伴 {name} 能直接听音频。' + SAID_SO + '同伴先用文字，不自行打开原声。需要用户同意时，请小薇用这个型号申请一次听写帮手（spawn 加 --base {base} --model {model} --clip "文件名和起止时间" --hears）。' + LIGHT
HEAR_SPAWN = '这台电脑上有能直接听音频的 {title}。' + SAID_SO + '要申请用户同意，请运行 python {kit}/tool.py spawn hearer "听写讲话" --base {base} --model {model} --clip "文件名和起止时间" --hears --title 听写帮手，几段一起写。用户点「只发这一次」后原样重试，再一次交代完。' + LIGHT
HEAR_VIOLA = '这台电脑上有能直接听音频的 {title}。' + SAID_SO + '要申请用户同意，请运行 python {kit}/tool.py ask {viola} "请申请一次听写帮手（spawn 加 --base {base} --model {model} --clip 片段 --hears），把指定片段的讲话按时间写出来，时间到半秒左右就够"。'
NO_EARS = ('软件查过：这台电脑没配转写，也没有能直接听音频的 AI，听不出视频里说的话。要是这件活得按讲话内容挑片段或剪短（挑精华、剪掉废话这类），先凭画面和声音的起伏做完，'
           '回话里照实说一句这次没听到讲话；用不着听讲话的活照常做，回话里不提这件事。')
DEAF = ('软件查过：未配本机转写，当前任务没有能直接听音频的 AI 可用，听不出视频里说的话。要是按讲话来做，先别分析声音，马上问用户一句，意思照这样说：'
        '「我现在还听不出视频里说的话。把要显示的字直接发给我，我就照着加；想让我自己听，可以{fix}再说一遍。」其他不靠讲话的活（比如加标题字）照常做。')
DEAF_ALONE = '软件查过：未配本机转写，当前任务没有能直接听音频的 AI 可用，听不出视频里说的话，这次不能再问用户。按讲话来做的部分先不做，其他不靠讲话的活照常做完；回话里照实说这次听不出视频里说的话、没做的是哪部分，把要显示的字发过来就能做，或者{fix}再说一遍。'
HEARS = ('CREATOR_TRANSCRIBE_CMD', 'CREATOR_TRANSCRIBE_TIMED_CMD', 'CREATOR_TRANSCRIBE_TEXT_CMD')   # and a 转写命令*.json beside any plugin


ASR = (*(('libsherpa-onnx-c-' + 'ap' + 'i.dylib', 'libonnxruntime.dylib') if sys.platform == 'darwin' else ('sherpa-onnx-c-' + 'ap' + 'i.dll', 'onnxruntime.dll')), 'c-' + 'ap' + 'i.h', 'sense-voice/model.int8.onnx', 'sense-voice/tokens.txt',
       'silero_vad.onnx')   # what the software's own local transcription needs (plugins/material/local_asr.py FILES, which this plugin may not import)


def local_asr(programs):
    """The software's own local transcription is installed (material uses it): its folder as local_asr.asr_dir finds it, every file there."""
    folder = Path(os.environ.get('CREATOR_LOCAL_ASR_DIR') or programs() / 'asr')
    return all((folder / f).is_file() for f in ASR)


def own_command():
    """On a Mac the owner's command is kept in the user folder, not beside a plugin: nothing may be written inside the .app (shell/settings.cjs, cmdDir)."""
    user = os.environ.get('CREATOR_USER_DIR')   # the desk hands it on; a plugin may not look for the home folder itself
    return sys.platform == 'darwin' and bool(user) and any((Path(user) / '转写').glob('转写命令*.json'))


def deaf(plugins, served, programs):
    """No way to turn speech into words is set up: none of the variables a plugin reads it from, no settings file for it beside a plugin, no service,
    and not the software's own local transcription either (told nothing hears, weaker models cut the talk into 60-second pieces for a
    listening helper and missed the cuts, when material would have given every word's time)."""
    return (not any(os.environ.get(h) for h in HEARS) and not any(Path(plugins).glob('*/转写命令*.json')) and not own_command() and not served(plugins)
            and not local_asr(programs))


def speech(task):
    """Whether the words of a job ask for work on speech: 'exact', the words themselves are wanted (subtitles); 'picked', choosing what to keep
    by what is said (highlights, cutting a talk shorter); '' neither."""
    asked = UNSPEECH.sub('', task)   # taking subtitles away needs no ear
    return 'exact' if SPEECH.search(asked) else 'picked' if CONTENT.search(asked) else ''


def hear(kind, unless='', **facts):
    """What a seat asked for work on speech is told when nothing here turns speech into words: a teammate hears (mate), a harness here that
    hears for a temporary seat, told to Viola (spawn) or to another seat (viola), nothing hears and it is done from the picture (none), the
    user is asked (ask), or cannot be (alone). unless: what to do when something hears and the user has not said it may (UNLESS)."""
    return (dict(mate=HEAR_MATE, spawn=HEAR_SPAWN, viola=HEAR_VIOLA, none=NO_EARS, ask=DEAF, alone=DEAF_ALONE)[kind] + UNLESS.get(unless, '')).format(**facts)


def so_far(work, home, now):
    """The lines a member taking over is shown of the work on the timelines, from the folder as it is: each episode's clips and length, and the last cut note."""
    work, home, out = Path(work), Path(home), []
    ago = lambda t: '刚才' if now - t < 90 else f'{int((now - t) // 60)} 分钟前' if now - t < 7200 else f'{int((now - t) // 3600)} 小时前'   # noqa: E731
    num = lambda v: float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0   # noqa: E731
    clock = lambda s: f'{int(s // 60)} 分 {s % 60:.0f} 秒' if s >= 60 else f'{s:.1f} 秒'   # noqa: E731
    eps = []
    for p in sorted((work / '时间线').glob('*.json'), key=lambda p: -p.stat().st_mtime)[:8] if (work / '时间线').is_dir() else []:
        try:
            doc = json.loads(p.read_bytes().decode('utf-8-sig'))
            clips = [c for t in doc.get('tracks') or [] if isinstance(t, dict) for c in t.get('clips') or [] if isinstance(c, dict)]
            eps.append(f'「{p.stem}」{len(clips)} 段，共 {clock(max((num(c.get("start")) + num(c.get("duration")) for c in clips), default=0))}（{ago(p.stat().st_mtime)}改的）')
        except (OSError, ValueError, AttributeError):
            eps.append(f'「{p.stem}」没读出来')
    eps and out.append('- 时间线：' + '；'.join(eps))
    notes = []
    for p in home.glob('*/*.live.jsonl'):   # a plugin's live record of an episode, whichever plugin keeps one (core names none)
        try:
            for line in p.read_text(encoding='utf-8', errors='replace').splitlines()[-400:]:
                e = json.loads(line) if line.strip().startswith('{') else {}
                if isinstance(e, dict) and e.get('op') == 'note' and e.get('phase') == 'done' and e.get('what'):
                    notes.append((num(e.get('t')), p.name.removesuffix('.live.jsonl'), str(e['what'])[:80], e.get('step')))
        except (OSError, ValueError):
            pass
    if notes:
        t, ep, what, step = max(notes, key=lambda n: n[0])
        out.append(f'- 最后一条 cut note：「{ep}」{what}' + (f'（第 {step} 步）' if step else '') + (f'，{ago(t)}' if t else ''))
    return out


WHY_WORDS = ('这条命令没有运行：--why 和 cut note 的那句话显示在「剪辑」里给用户看，要用用户说话的语言写（素材、字幕是别的语言也一样）。'
             '用用户的语言重写这一句再发；片名、人名、要放的原话可以照原样夹在里面。')


def shown_why(args):
    """The words of a plugin command the user reads in the cut page, each on its own: its --why, and the line of a cut note."""
    said = [a.split('=', 1)[1] if a.startswith('--why=') else args[i + 1] for i, a in enumerate(args) if (a == '--why' and i + 1 < len(args)) or a.startswith('--why=')]
    return said + ([args[2]] if args[:1] == ['note'] and len(args) > 2 else [])


def why_words():
    return WHY_WORDS


def rows(command, words, work='.'):
    """The commands a cut command's --rows .json list stands for, read from the project as cut reads it."""
    out = []
    for i, (key, eq, given) in enumerate(w.partition('=') for w in words):
        given = given if eq else words[i + 1] if i + 1 < len(words) else ''
        if command[0] == 'cut' and key == '--rows' and given.strip().lower().endswith('.json'):
            with contextlib.suppress(OSError, ValueError, RecursionError), open(Path(work) / given.replace('\\', '/').strip(), 'rb') as f:
                listed = json.loads(f.read(5 * 2**20 + 1).decode('utf-8-sig'))
                listed = listed.get('rows') if isinstance(listed, dict) else listed   # the list may come with the timeline it was made for (cut mixed_rows)
                out += [['cut', str(r[0]), '集', *map(str, r[1:])] for r in listed if isinstance(r, list) and r] if isinstance(listed, list) else []
    return out


def settings(words, free=('--why', '--name', '--note', '--title')):
    """(property, value) of each one a command sets, as cut reads them: 键=值, --键 值 or --键=值, --prop 键 (as prop.键), and the keys inside a JSON value or a short
    one like mask=ellipse,invert=true (as mask.invert), in any case. The word after --why and the like (`free`) is the member's own, never a setting."""
    found = []

    def add(name, value, depth=0):
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except (ValueError, RecursionError):
                value = dict(part.strip().partition('=')[::2] for part in value.split(',')[1:] if '=' in part) or value
        found.append((name.lower(), value))
        for key, inner in value.items() if isinstance(value, dict) and depth < 4 else ():
            add(f'{name}.{key}', inner, depth + 1)

    for i, word in enumerate(words):
        key, eq, value = word.partition('=')
        name, value = key.lstrip('-').replace('-', '_'), value if eq else words[i + 1] if i + 1 < len(words) and not words[i + 1].startswith('--') else True
        if (word.startswith('--') or eq and re.fullmatch(r'[A-Za-z_][\w.]*', key)) and not (i and words[i - 1].lower() in free or key.lower() in free):
            add(f'prop.{value}', True) if name.lower() == 'prop' else add(name, value)
    return found
