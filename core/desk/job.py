"""One agent's work: headless turns, delivery checks, messages, and an honest ending."""
import json
import os
import re
import subprocess
import sys
import time

from .. import bases, events
from . import factcard, ledger, listening, loops
from ..bases import consent
from ..bases.base import HIDE, SAY, Stop, user_file
from ..for_model import kit as model_kit
from ..gate import check, facts
from . import memory
from . import rules
from pathlib import Path

PLUGINS = Path(__file__).resolve().parents[2] / 'plugins'
task_guidance = follow_up = None   # optional host notes, separate from user words, checks and approvals

SCRATCH = '.creator/scratch'   # where the AI's own in-between files go (frames, measurements, trial encodes): never the top of the user's folder
PUSHBACK = '这是交活检查发回来的，不是新任务。'
# 一轮里成员用 AI 程序自带的放后台办法起了命令，然后提前结束了这一轮。这一轮一结束，软件就把这一轮起的程序都停掉，
# 那些命令多半没跑完，这件活也就没做完：叫它接着做一次
BACKGROUND = ('你这一轮用 AI 程序自带的放后台办法起了命令（{names}）。你这一轮一结束，软件就会把这一轮起的程序都停掉，它们多半没跑完，'
              '这件活还没做完。长命令用 python {kit}/tool.py later 加上命令起，再用 python {kit}/tool.py wait 等它跑完，确认结果齐了再回话。'
              '已经在这一轮里跑完、结果你也核对过的，回一句确认就行。')
ASIDE_RUN = re.compile(r'background', re.I)   # the harness's own background tools: a tool named so, or a shell call marked run_in_background


YIELDED = re.compile(r'<bash_background task_id="([^"]+)"')   # a command its harness moved to the background mid-run (past its own limit)
SETTLED = re.compile(r'<task_output status="(?!running)\w+"')   # a look at such a task that found it over


def backgrounded(record):
    """What the last round left running in its harness's own background, as said in its command (BACKGROUND): one started with a background
    tool, or one its harness moved there mid-run (a plain bash call past 60 s came back as <bash_background task_id=…>;
    Viola read it with task_output, saw it still running, said it would decide once that finished, and ended its round) that no later look found over."""
    evs = events.read(record)
    start = max((i for i, e in enumerate(evs) if e['kind'] == 'round.start'), default=-1)
    out, calls, pending = [], {}, {}
    for e in evs[start + 1:]:
        args = e.get('args') if isinstance(e.get('args'), dict) else {}
        if e['kind'] == 'tool':
            calls[e.get('id')] = args
            if ASIDE_RUN.search(str(e.get('name') or '')) or args.get('run_in_background') is True:
                out.append(' '.join(events.command_text(args.get('command') or e.get('name') or '').split())[:60])
        elif e['kind'] == 'tool_end':
            text, asked = str(e.get('text') or ''), calls.get(e.get('id')) or {}
            for task in YIELDED.findall(text):
                pending[task] = ' '.join(events.command_text(asked.get('command') or task).split())[:60]
            if asked.get('task_id') in pending and SETTLED.search(text):
                pending.pop(asked['task_id'])
    return out + [said for said in pending.values() if said not in out]


CUT = '上一轮你的回复在输出上限处被截断了，后面的事没有做成。这次不要在一条回复里写长内容：直接用写文件工具把文件写出来，一次一个文件，写完只回两三句。'
RECHECK = ('改完先跑 python {kit}/tool.py check，过了再回话。找你的那一位只收到你最后这一轮的回话，前面那一轮说的它看不到：交了什么、它要的改动都做到了没有、这次又补了什么，'
           '都写进这一轮的回话，不提这条命令。补的这几轮里说的话它看不到，也答不了：别在这几轮问它，要它拿主意的写进最后的回话。回话里不报检查量到的数值和单位，只说对它意味着什么。')   # otherwise the answer to one check gets lost behind the answer to another
SHOWN = '你第一次被打回前的回话是下面这段，这一轮的回话会换掉它：里面仍然对的照留，变了的改掉，再加上补了什么。\n「{reply}」'   # told only that, a member writes just what it added
AGAIN_LATER = '再对它说一句，它会接着做，之前对它说过的话不会丢。'   # true whether it goes on in the same conversation or a new one gets the record
GEAR = '点它工牌上的齿轮，'   # where the user changes a member's AI in the window
RETRIES, RETRY_S = 3, 10   # a lost connection tried again by itself after 10, 20, 30 seconds before the user hears of it; CREATOR_RETRIES, CREATOR_RETRY_S set them otherwise (0: a caller that tries again itself)
RETRY = '上一轮和 AI 服务的连接断了，软件替你重发了一次。已经做完的不用重做，接着做没做完的。'
STREAMY = re.compile(r'stream reading error|bad record mac|response may be truncated|stream stalled|stream broken', re.I)   # cut off while writing at length
SPLIT = ('这是软件发来的，不是新任务：上一轮你在写一大段东西的时候，和 AI 服务的连接在半路断了（一次写得太长，流断了）。'
         '先看看项目里已经写好的文件，接着做没做完的；别再一次写一个很大的文件，把要写的拆成几个小文件，一次写一小段。')
OUT_OF_ROOM = re.compile(r'output_limit_exhausted|ran out of output space', re.I)   # one step thought past the harness's output limit, thrown away and thought again until it gave up
CRAMPED = ('这是软件发来的，不是新任务：上一轮你一步想得太久，想到输出上限被截断，想过的都没留下。'
           '这一轮先把已经定下的写进文件（提纲、核对结果），每一步只做一小件事，几行想好就动手；长文一次写一段。')   # told only 「连接断了」, a member thinks just as long again
AFRESH = '这是一个新对话：上一个对话的连接连着断了，软件换了一个新的，把这件活从头交给你。'
STOP = dict(quota=f'它用的 AI 账号这段时间的额度用完了，这件活停在半路。等额度恢复，或者{GEAR}给它换一个 AI。', channel='和 AI 服务的连接出了问题，这件活停在半路。' + AGAIN_LATER,
            timeout='干活的时间超过了上限（{limit}，等答复的时间不算），被软件停掉了。' + AGAIN_LATER,
            empty='AI 说做完了，但既没回话也没动手，多半是和 AI 服务的连接出了问题。再说一句试试，或者换一位 AI 员工。', blocked='')
LOGGED_OUT = re.compile(r'\b(?:http|status|code|error)\b\W{0,3}40[13]\b|\b40[13] (?:unauthori|forbidden)|\bo?auth(?:entication|orization)?(?![a-z])|unauthori[sz]ed|forbidden|invalid.?(?:api.?key|subscription|token)'
                        r'|(?:subscription|token|session|credentials?|key|login) (?:has |is )?(?:expired|inactive|ended)|no (?:active )?subscription|not logged in|log ?in (?:again|required|first)|please (?:log|sign) ?in|sign ?in to [a-z]|\brun\W{0,3}[\w-]+ (?:auth )?login\b|登录|订阅|无权|过期', re.I)   # a harness's «Sign in to … Run `… login`», taken for a lost connection
NO_LOGIN = f'它用的 AI 账号登录失效或订阅过期了，再说一遍也做不了。{GEAR}给它换一个能用的 AI，或者重新登录那个 AI 程序以后再说一句。'
OPENING_MARKS = ('card_hash', 'turns_since_card', 'told_parallel', 'told_ui', 'told_persona')   # what desk.opening notes about a seat as it writes one
FENCE_TRIES = 2   # times the AI is told a stopped command and goes on by itself, before the user hears of it
SWAPPED = dict(quota='{old}额度用完了，已换成你订阅的{new}接着做。前面做好的都留着，不用你操作。以后想换回去，点工牌上的齿轮就行。',
               channel='{old}一直连不上或登录失效了，已换成你订阅的{new}接着做。前面做好的都留着，不用你操作。以后想换回去，点工牌上的齿轮就行。')   # the user's line when the software put a stopped member on another AI by itself
ANSWERED = 'AI 服务回话说做不了：{why}'   # 占位，等定稿，下面三句也是。它明说了为什么（Base.told_why），就不说成连接断了
ANSWERED_STOP = ANSWERED + f'。这件活停在半路。再对它说一句试试，之前对它说过的话不会丢；还不行，就{GEAR}给它换一个模型，或者换一个 AI。'
SWAPPED_WHY = '{old}那边做不了（{why}），已换成你订阅的{new}接着做。前面做好的都留着，不用你操作。以后想换回去，点工牌上的齿轮就行。'
NO_MORE_THINKING = '已经记下了：以后和这位成员说话都不带思考。想再试试带上，点它工牌上的齿轮，把模型或思考档重新选一次。'
SAME_FAMILY = '备选名单里的{names}和刚停下的是同一家，这次没换过去。'   # listed ones of the stopped one's family are not left out without a word


def same_family(current):
    """The names in the user's 备选AI.json order of the same family as `current` (swaps never takes them: their quota and connection go
    together), for the user to be told why the list was not followed."""
    try:
        prefs = user_file('备选AI.json', {})
    except Stop:
        return []
    order = prefs.get('order') if isinstance(prefs, dict) and isinstance(prefs.get('order'), list) else []
    return list(dict.fromkeys(str(x).partition(':')[0] for x in order if isinstance(x, str) and str(x).partition(':')[0].split('_')[0] == str(current).split('_')[0]))


CLASH = '{checks}连着没过，成员重交的和上次一样，多半是你这次的要求和检查对不上。哪边算数得你定，可以改这次的要求，也可以去交付检查里点放行一次或改检查要求，再让成员重新交。'
HANDOFF = ('这是一个新对话：这位成员原来用的 AI（{old}）停下来做不了了，软件把你换上来接着做这件活，下面把它从头交给你。'
           '先看项目里已经做好的文件和上一位留下的东西，做好的留着，从停下的地方接着做，不要从头重做。')   # the AI's words, not the user's
SINCE = '上面是开工时交代的。这件活做到一半时又对你说过下面这些（按先后），和前面冲突时以后面的为准：'


def swaps(current):
    """Other AIs a seat whose own stopped on its quota or its connection may go on with, in the window as in a headless run (headless/fallback.py
    is that run's own; CREATOR_SWAP_AI=0 turns this one off there): the subscriptions of bases.FITS this user is surely logged in to here
    (usable() True) and lets the software start (consent.may_start), of another family, in that order. Never one that may bill per use (FITS holds subscriptions only), never from or to a
    stand-in, none when the user's 备选AI.json says never or cannot be read. Its "order" (["base", "base:model"]) comes first when
    written, a name the user did not list after it; a name there that is no subscription of FITS is never taken. Asks no model."""
    if current == 'fake' or os.environ.get('CREATOR_SWAP_AI') == '0' or os.environ.get('CREATOR_FAKE_ONLY') or os.environ.get('CREATOR_SMOKE'):
        return []
    try:
        prefs = user_file('备选AI.json', {})
    except Stop:
        return []
    if not isinstance(prefs, dict) or prefs.get('never') is not False and 'never' in prefs:   # anything but a plain false keeps the user's AI
        return []
    fits = {name: model for name, model, _ in bases.FITS}
    order = [str(x).partition(':') for x in prefs.get('order') or [] if isinstance(x, str)] if isinstance(prefs.get('order'), list) else []
    wanted = [(n, m or fits[n]) for n, _, m in order if n in fits] + [(n, m) for n, m in fits.items() if n not in {o[0] for o in order}]
    out, may = [], consent.may_start()
    for name, model in wanted:
        try:
            if name.split('_')[0] != str(current).split('_')[0] and may(name) and bases.get(name).usable()[0] is True and (model := model or (bases.get(name).models() or [{}])[0].get('id')):
                out.append((name, model))
        except Exception:   # a program that cannot even be asked is not one to go on with
            continue
    return out
FENCE_BACK = ('这是软件发来的，不是新任务：你刚才那条命令被软件拦下了，没有执行完。{why}不要从整个盘或整个个人文件夹起头找东西。'
              '用户指过的具体文件或文件夹，直接用完整路径读；项目文件夹里的按文件名用；都找不到再问交给你活的那一位。换个做法，接着把活做完。')
UNATTENDED = '〔无人值守〕'   # what headless puts after the user's words when nobody is at the window: the user cannot be asked then
LENT = '这次听视频里的讲话，用的是你电脑上登录的 {title}，花的是它那边的额度。'


served = lambda plugins: False   # noqa: E731  a speech-to-text service of the software's own on a key the user kept (set at start: tools/runtime_boot.py)


def deaf(plugins):
    """No way to turn speech into words is set up here, as the plugin that works on films looks for one."""
    return model_kit.side('deaf', plugins, served, bases.base.programs_dir, other=False)


def listeners():
    """The harnesses with a model that hears audio itself, here or not; one its maker is moving its users off comes last."""
    return sorted((n for n in bases.ALL if n != 'fake' and (bases.ALL[n].hears or bases.ALL[n].may_hear)), key=lambda n: bases.ALL[n].fading)


def ear(name):
    """The first model of harness `name` that hears audio (a harness may list some that do and some that do not); None when it has none."""
    return next((m['id'] for m in bases.get(name).models() or [] if bases.hears(name, m['id'])), None)


def hearers():
    """Those of them on this computer that are not surely unusable (installed, a login found, not refused for this account). One whose
    login was really checked comes before one with only a login record."""
    may = consent.may_start()   # one the user has not let the software look at is not asked
    here = {n: bases.get(n).usable()[0] for n in listeners() if may(n)}
    return sorted((n for n in here if here[n] is not False and ear(n)), key=lambda n: here[n] is not True)


def hearers_for(desk):
    """hearers() this job may use: when its viola is on a model made in China (bases.domestic), only the domestic ones; the user's domestic
    models are never helped by one from abroad the software found by itself (a job on a domestic model opened another
    harness's foreign model to listen). None left: nothing here hears, said as such, and local transcription is used as ever."""
    found = hearers()
    return [n for n in found if bases.domestic(n, ear(n)) is True] if home_only(desk) else found


PARALLEL_FILE, PARALLEL_ENV, UI_FILE, FACE_ENV = 'parallelism.json', 'CREATOR_PARALLELISM', '界面.json', 'CREATOR_WINDOW_FACE'   # UI_FILE {"ui": "lite"|"classic"}: the face the window shows the user now (shell/lite/ui-mode.cjs tellCore), read only where the window started the desk (FACE_ENV, shell/transport.cjs)


def parallelism():
    """The user's 并行三档: low, normal or high, from the user's folder (parallelism.json, {"parallelism": ...}, the window's
    setting); none, another value or a file unread is normal. CREATOR_PARALLELISM is the test bench's, for a user who chose none:
    what the user chose is never overridden."""
    got = events.peek(events._user_folder() / PARALLEL_FILE, {})
    got = got.get('parallelism') if isinstance(got, dict) else None
    got = got if isinstance(got, str) and got in model_kit.PARALLEL else os.environ.get(PARALLEL_ENV, '').strip()
    return got if got in model_kit.PARALLEL else 'normal'


def interface():
    """'lite' while the user is on the window's new face; a desk the window did not start (headless, python -m core), no file or another value: 'classic'."""
    got = events.peek(events._user_folder() / UI_FILE, {}) if os.environ.get(FACE_ENV) == '1' else {}
    return 'lite' if isinstance(got, dict) and got.get('ui') == 'lite' else 'classic'


def home_only(desk):
    """The job's viola is on a model made in China."""
    viola = desk.seats.get(desk.viola) or {}
    return bases.domestic(viola.get('base'), viola.get('model')) is True


def hearing(desk, seat, kit, by_owner, exact=True):
    """What a seat asked for work on speech is told at once when no transcription is set up: a teammate that hears, a harness here that
    hears for a temporary seat (Viola's to open), each only if the user said it may listen, else one plain question for the user, or, where the
    user cannot be asked, what to say."""
    if bases.hears(desk.seats[seat]['base'], desk.seats[seat]['model']):
        return ''
    asks = 'ask' if desk.owner and by_owner else 'alone'
    unless = asks if exact else 'picked'   # nobody asked for what is done from the picture
    for name, info in desk.seats.copy().items():
        if name == seat or info.get('retiring') or not bases.hears(info['base'], info['model']):
            continue
        if info.get('clip'):
            continue
        return model_kit.side('hear', 'mate', unless, name=name, title=info.get('title') or '能听声音的那位成员', kit=kit,
                              base=info['base'], model=info['model'], other='')
    if here := hearers_for(desk):
        program, model = here[0], ear(here[0]) or '待核实的型号'
    else:
        program = model = None
    if program:
        return model_kit.side('hear', 'spawn' if seat == desk.viola else 'viola', unless, title=bases.get(program).title, kit=kit,
                              base=program, model=model, viola=desk.viola, other='')
    if not exact:   # picking by what is said, not putting the words on screen: done from the picture, nobody asked
        return model_kit.side('hear', 'none', other='')
    may = consent.may_start()   # told of none the software may not look at: only naming its models would ask for its login
    fix = next((f'{bases.get(n).fix.rstrip("。")}，' for n in listeners() if may(n) and bases.get(n).fix and (not home_only(desk) or bases.domestic(n, ear(n)) is True)),
               '在「设置 → 通用 → 转写」里接好转写程序，')   # a domestic viola's user is never told to install one from abroad
    return model_kit.side('hear', asks, fix=fix, other='')


FENCE_END = '{why}软件没让它这样做，它换了几次做法还是绕不开，活停在这里了。可以再说一遍要做什么，或者换一位 AI 员工来做。'
NO_EYES = f'它用的 AI 看不了图，这件活要先看过画面才能交，项目里也没有能看图的同伴。{GEAR}给它换一个能看图的 AI，或者给项目加一位能看图的成员。'
USE_EYES = '你用的模型在这个程序里读不了图，再试也一样。要看画面就请能看图的同伴看：python {kit}/tool.py ask {name} "看 图片路径，告诉我……"。它打开过的图算你们看过。'
NO_SIGHT = '它用的 AI 看不了图。'
LOST = '{title} 里找不到它原来那段对话了（被清理了，或换了配置目录），这次换成新对话，从头告诉它该知道的。'
HIDDEN = '它用了会叫起别的模型的工具 {name}，那一头软件看不到，也算不了额度。'
HEARD = '你不在的时候，用户在群里对别人说了这些。只是让你知道，不用回：'
FADED = ('这是软件发来的，不是新任务：你刚才一步收到的内容比上一步少了一成以上，软件推测你前面的对话被压缩成了摘要（只是推测，可能看错），'
         '开场时交代的话可能不全了，下面原样再发一遍。手上的活照常接着做。')
CONDENSED = ('这一步发给它的内容从 {was} 降到 {now}，软件推测它前面的对话被压缩成了摘要（只是推测，可能看错；压掉不到一成的认不出）。'
             '开场时的话会随它下一次用小工具的输出或下一条消息再发；它用的程序要是做完一次才报用量，这一次之内就赶不上，要等下一条消息。')
SAID_AGAIN = dict(message='这次发给它的消息里带上了开场时的话，它的程序这次有了回应；它读没读到，软件看不到。',
                  kit='开场时的话放进了它这次用小工具的输出里；它读没读到，软件看不到。')
GUESS = '补发是因为软件按发给它的内容变少推测它的对话被压缩过（它自己没报压缩过），可能看错；压掉不到一成的压缩认不出，那时不会补发。'
AGAIN = '这是软件发回来的，不是新任务，活不用重做。你刚才给用户的回话有用户读不懂的地方：不是用户说话的语言，或者提到了软件小工具的名字（用户没见过这些小工具）。用用户说话的语言把那段回话完整地重说一遍，只说给用户听的话：交了什么、文件在哪、有什么要他知道的，不提小工具和检查的过程；用户点名要的别种语言的内容（译文、字幕、文案这一类）原样留着。'
FOREIGN = ('给你的回话有你读不懂的地方（不是你说话的语言，或者提到了软件小工具的名字），请它重说一遍。', '它给你的回话有你读不懂的地方（不是你说话的语言，或者提到了软件小工具的名字），请它重说了一遍还是这样，照原样递给你了。')   # shown to the user only
ALL_PASSED = re.compile(r'(?<!不是)(?<!没有)(?<![没未不])(?:全部|全都|都|均)(?:已经?)?(?:检查)?通过|全过了|项项通过')
NOT_PASSED = dict(failed='没通过', broken='检查出错', skipped='跳过了', waived='没通过，用户放行了这一次', later='没查完', stopped='停了', unconfirmed='没运行，等用户确认')
CLAIMED = ('这是软件发回来的，不是新任务，活不用重做，片子也不用为这个改。你刚才给用户的回话说交付检查全部通过，和记录对不上，这几项回话里没说到：{items}。'
           '{files}{counts}把回话完整地重说一遍，上面这几项照实说是哪一项、怎么了、为什么，别说成全部通过；觉得是软件看错了的，也照实说一句。')


def overclaimed(result, reply):
    """The checks of this job that did not pass and the answer leaves out, when it says they all passed (「交付检查全部通过」
    over 12 passed and 1 skipped, which file each was run on never said)."""
    if not ALL_PASSED.search(reply or ''):
        return []
    names = [c.get('title', c['name']) for c in result.get('checks') or []]
    return [c for c in result.get('checks') or [] if not c.get('advisory') and c['state'] != 'passed' and not said_truly(c, reply, names)]   # result['looked']: the files sent to the checks (rules.judged)


# 一整句说的就是软件那整套检查才改。只说一项的、带条件的、文件名和引号里的一个字不动；拿不准就不改，提醒末尾会说以那里为准
CHECKS_PASSED = re.compile(r'(?m)(?P<lead>^[ \t]*(?:[-*•][ \t]*|\d+[.、)][ \t]*)?|[。！!；;，,][ \t]*|\.\w{2,5}[ \t]+)(?P<whose>(?:(?:软件|交付)前?的? ?)*(?:(?:这|共)? ?\d+ ?项)?(?:软件|交付)?)'
                           r'(?P<all>所有|全部)?检查(?:项目?|结果)?(?:[:：] ?)?(?:(?:全部|全都|都|均)(?:已经?)?通过|全过|项项通过)了?(?P<end>[。！!；;，,]|[ \t]*$)')
UNSURE = re.compile('如果|要是|假如|倘若|若|只要|只有|除|一旦|等|待|直到|之前|以前|以后|之后|再|才|就|请|应该|应当|争取|希望|目标|下次|上次|上一|上回|旧版|原来|当时|但|不过|据|说|写着|显示|是指|意思')


def put_right(reply, count):
    """默认提醒有没过的，回话却说检查全部通过：这不值得退回重说，软件把那句改成照实的，别处一个字不动。"""
    text = reply or ''

    def mend(m):
        left, right = text[:m.start('whose')], text[m.start('end'):]
        around = re.split(r'[。！？!?；;\n]', left)[-1] + re.split(r'[。！？!?；;\n]', right)[0]
        quoted = any(left.count(a) > left.count(b) for a, b in ('「」', '『』', '《》', '“”', '‘’', '（）', '()', '【】', '[]')) or left.count('`') % 2 or left.count('"') % 2
        a_name = re.search(r'[/\\][^\s.]*$', left) or re.match(r'[，,]\S*?\.\w{2,5}\b', right)   # 逗号也可能是文件名里的
        bare = not (m['whose'] or m['all'] or m['end'].strip())   # 单独一行「检查全部通过」：也可能是片子里的字
        return m[0] if quoted or a_name or bare or UNSURE.search(around) else f'{m["lead"]}{m["whose"]}检查有 {count} 项要留意，见交付提醒{m["end"]}'
    return CHECKS_PASSED.sub(mend, text)


SAID_AS = dict(skipped='跳过|没查|未查', failed='没通过|未通过|不通过|没过|不对|没对上', broken='出错|没跑成|没跑完', later='没查完|未查完|没查', waived='放行|没通过', stopped='停|没查完', unconfirmed='没运行|没跑|没查|确认')


def said_truly(c, reply, names=()):
    """Its real state said beside its name (up to the end of that sentence or the next check's name, 40 characters at most), never only
    its name: a pass over a skipped check is not told as a pass of both."""
    title, said = c.get('title', c['name']), SAID_AS.get(c['state'], '(?!)')
    stop = '|'.join([r'[。；;\n]', *(re.escape(n) for n in names if n and n != title and title not in n)])
    return any(re.search(said, re.split(stop, reply[m.end():m.end() + 40])[0]) for m in re.finditer(re.escape(title), reply))


# what a handover owes goes back to the member once a job, whatever the switch, how many films or what a mend brings up; an answer unlike what the software
# saw (a plugin's {said, reread}) goes in the same one, unless under REREAD_LEAST seconds are left. The member mends what is truly wrong, or says why it
# stands in a line of its answer (WEIGH), by the number it went back under (numbered). The plugin that knows the films takes that line out of what the user reads and keeps it with the project,
# so the same place unchanged is not sent back in a later job either (stood); which of them the user is told all the same is the plugin's to know (closing). At most GROUPS_MOST things in the one, the rest counted, all kept in the job's record.
GROUPS_MOST, OWED_FILE = 3, '交片核对.json'
REREAD_LEAST = 600
MORE = '另有 {n} 处这次没列出，编号和明细在 {where}，一并看完；这几处软件不会再单独发回来。'
LEFT = dict(claimed='成员说检查全过了但有的没过或跳过了',   # in words for the user, with no comma
            claimed_told='回话说交付检查全部通过，但软件记录显示：{items}。', unnamed='未命名项', unlogged='这版成片没在导出文件夹里留记录以后翻文件夹可能分不清哪份是最新版',
            halted='成员重看 {n} 处时中途停了（{why}），现在交给你的是重看前的那一版，这几处没核完，请自己看一眼{items}。',
            words='成员回话里夹着它自己的思考过程或你可能看不懂的话')
NOT_LOOKED = dict(said='交片前软件有一项检查没做完，请自己看一眼成片。', fixable=False, tell=True)   # a plugin's look that failed


def fixable(item):
    """A plugin's finding the member can mend: a plain sentence, or {said, fixable} not marked false. One it cannot mend (a file nothing
    reads, something missing from this computer) is never sent back nor counted against the send-backs: kept, and told the user."""
    return not (isinstance(item, dict) and item.get('fixable') is False)


def said_of(item):
    return str(item.get('said') or item.get('text') or '') if isinstance(item, dict) else str(item)


RUNS_MOST = 5
RUNS = '下面这几项软件没核成，缺的是凭据，不是做错了。照抄每项后面那条命令就能补上；补不上的，在回话里照实说一句：\n{items}'
SURE = '下面这几处看着和交出的实物对不上（交的文件、发出的消息、用户说的字数、文中的编号和页）：\n{items}'


def runs_of(items):
    """What was not checked and the member fills in by running one command (a plugin's {said, run}), as one thing to mend; '' when none."""
    runs = list(dict.fromkeys(said_of(x) for x in items if isinstance(x, dict) and x.get('run') and fixable(x)))
    more = f'\n另有 {len(runs) - RUNS_MOST} 项同类没列出，补完上面的再跑一遍同样的命令会看到。' if len(runs) > RUNS_MOST else ''
    return RUNS.format(items='\n'.join(f'- {x}' for x in runs[:RUNS_MOST])) + more if runs else ''


def sure_of(items):
    """On a loose handover: what a plugin set against a thing that is there (a plugin's {said, sure}), one thing to mend; '' when none."""
    sure = list(dict.fromkeys(said_of(x) for x in items if isinstance(x, dict) and x.get('sure') and not x.get('run') and fixable(x)))
    return SURE.format(items='\n'.join(f'- {x}' for x in sure)) if sure else ''   # all of them: one left out had no number, and the user heard of fewer than there are


def claimed_told(claimed):
    """What the user is told when the answer said all passed: the checks that did not, those that failed first, six at most, by the names the user knows; '' when none."""
    title = lambda c: c.get('title', c['name'])   # noqa: E731
    name = lambda c: LEFT['unnamed'] if title(c) == c['name'] and re.search('[A-Za-z]|^[^一-鿿]+$', c['name']) else title(c)   # noqa: E731
    first = sorted(claimed, key=lambda c: c['state'] not in ('failed', 'broken', 'waived'))[:6]
    items = '、'.join(f'「{name(c)}」{NOT_PASSED.get(c["state"], c["state"]).split("，")[0]}' for c in first) + f'等 {len(claimed)} 项' * (len(claimed) > 6)
    return LEFT['claimed_told'].format(items=items) if claimed else ''


def owed_units(blacks, claimed, filmed, unkept, wording):
    """Everything a handover owes, one unit each, in the order it is best mended: what the film is (a black stretch, what it shows or says
    against what was asked), then what the answer claims, then the record, then the words."""
    return ([('black', '\n'.join(f'- {x}' for x in blacks))] * bool(blacks) + [('film', str(x)) for x in filmed] + [('claimed', '')] * bool(claimed)
            + [('unlogged', '')] * bool(unkept) + [('words', '')] * bool(wording))


def handed_prints(work, since):
    """What is in 导出/ and 交付/ now and written this job, by name, size and time: the version a send-back was over (the same
    findings over files it did not touch are not sent again; over files it changed, they are)."""
    out = []
    for top in ('导出', '交付'):
        try:
            for p in (Path(work) / top).rglob('*'):
                try:
                    if touched(p, since):
                        st = p.stat()
                        out.append(f'{p.relative_to(work).as_posix()}|{st.st_size}|{st.st_mtime_ns}')
                except OSError:
                    pass
        except OSError:
            pass
    return sorted(out)


def owed_said(units):
    """What is still owed, as the result keeps it."""
    return [x or LEFT[kind] for kind, x in units]


WEIGH = ('软件也会看错，只发回来这一次。逐处看一眼：真有毛病的才改；没毛病的，或者用户就是要这样的，不用改，照样出。不改的在回话里单起一行写「照样出 编号：原因」，'
         '比如「照样出 1：用户上次说要留」，几处同一个原因写「照样出 1、3：原因」。软件只认编号，原因写一句就行，前后不用写引子。那一行软件会收走记下来，以后没变过就不再问。用户看不到那一行，要告诉用户的话另起一行，照平常写。'
         '不要为了让软件不再提醒去加动画、挪卡片、挪字幕、改时长。')
FILMED = ('这是软件发回来的，不是新任务。交片前软件把这次交的成片和用户的要求、你的回话、出片后自己量到的对了一遍，有几处看着对不上：\n{items}\n'
          + WEIGH + '改了片子的再出一版，交付记录跟着补一行。最后把回话完整地重说一遍。')
FACTS = ('这是软件发回来的，不是新任务。交片前软件把这次交的东西和回话对了一遍，有几处请你看一眼：\n{items}\n'
         + WEIGH + '只改回话或补一条命令的，不用重新出片。最后把回话完整地重说一遍。')   # only the command group and the plugin-set groups


def touched(p, since):
    """A file written at `since` or later; one removed or changed while it is looked at is not (a member's tools still
    write and delete in 导出/ and 交付/ as the turn's answer is judged)."""
    try:
        return p.is_file() and p.stat().st_mtime >= since
    except OSError:
        return False


def handed_since(work, since):
    """Anything in 导出/ or 交付/ written since then; a folder that goes away while it is walked counts as something handed over (the look decides)."""
    try:
        return any(touched(p, since) for top in ('导出', '交付') for p in (Path(work) / top).rglob('*'))
    except OSError:
        return True


STRICT_FILE, STRICT_ENV = '交片核对.json', 'CREATOR_STRICT_HANDOVER'


def strict():
    """The handover checks' switch (「宽」 by default). Either way one send-back at most. Strict: every check goes in it. Loose: the checks
    that are often wrong come back from their plugins as not the member's to mend (told, kept, never sent back). Read from the user's folder (交片核对.json, {"strict": true}); CREATOR_STRICT_HANDOVER=1 or 0 overrides it (the test bench)."""
    told = os.environ.get(STRICT_ENV, '').strip()
    if told in ('0', '1'):
        return told == '1'
    return (events.peek(events._user_folder() / STRICT_FILE, {}) or {}).get('strict') is True


def film_owed(work, scratch, started, reply, task, mates=(), strict=False, job=None, resume=None):
    """The films handed over set against the user's words, the answer and what the plugins measured (each plugin's handover.py, run as a program:
    core never imports a plugin; JSON in on stdin, a list of sentences out), never an error: a look that fails holds nothing up and is told the user. Only a turn whose answer names a new film in 导出/."""
    if not handed_since(work, started - 1):   # nothing handed over this turn
        return []
    out = []
    for program in sorted(PLUGINS.glob('*/handover.py')):   # a plugin's own look at what is handed over, found by its file name
        try:
            done = subprocess.run([sys.executable, '-B', str(program)], capture_output=True, timeout=240, creationflags=HIDE,
                                  input=json.dumps(dict(work=str(work), scratch=scratch, started=started, reply=reply, task=task, mates=list(mates), strict=strict, job=job, path_args=bool(resume)), ensure_ascii=False).encode('utf-8'))
            said = json.loads(done.stdout.decode('utf-8') or ('' if done.returncode else '[]'))   # died without a word: not looked at
            for item in said if isinstance(said, list) else ():
                if resume and isinstance(item, dict) and (args := item.pop('resume_args', None)):
                    line = resume(program.parent.name, *args)
                    item = dict(item, run=item['run'] + line, said=item['said'] + line) if 'run' in item else item['said'] + line
                out.append(item if isinstance(item, dict) else str(item))
        except (OSError, ValueError, subprocess.SubprocessError, model_kit.Bad):
            out.append(NOT_LOOKED)
    return out


CROSSED = ('这是软件发来的提醒，不是新任务。{who}在等你答复它的 {n} 号：「{text}」。你也在等它的答复，两边都等就会一直卡着：'
           '先用 python {kit}/tool.py answer {n} "答复" 回它这一条，再接着做或等。')   # otherwise two members can each wait for the other


MUSED = ('这是软件发回来的，不是新任务，活不用重做。你刚才给用户的回话里写进了你自己的思考过程（「让我想想」「等等」「我重新判断」这类），用户只要结果。'
         '把那段回话完整地重写一遍：只写做了什么、成品在哪、要用户定什么，怎么想、怎么权衡的都不写。')
PLAINER = ('这是软件发回来的，不是新任务，活不用重做。你刚才给用户的回话里有用户读不懂的词：{words}。把那段回话完整地重说一遍，这些词换成大白话（声音大小、剪开的地方、画面和声音的格式这类），'
           '用户没问的数值和单位不用报，只说对用户意味着什么（比如声音大小合适、手机上都能放）；用户问到的数（多长、多大、一秒多少张画面）照样告诉用户，换成大白话的说法（一秒 24 张画面）；别的照原样，用户指定要原样保留的原文（字幕、文案这一类）一字不改。')   # 成片约 -15.6 LUFS
PLAINER_KIT = '没有发出去：这句话里有用户读不懂的词（{words}）。换成大白话再发：用户没问的数值和单位不用报，只说对用户意味着什么；用户问到的数照样说，换个说法（一秒 24 张画面、画面 1280×720）。'
OUTSIDE = '软件看到这件活碰过项目文件夹以外的地方（只看得到工具和命令里写明的路径）：'
PROGRAM = re.compile(r'\.(?:exe|cmd|bat|ps1|com)$', re.I)   # a place a command names that is a program it runs
GATE_FAULT = ('软件自己的检查程序出了错，这件活先停在这里。{how}，做出来的都留在文件夹里，只是软件没能检查。'
              '可以自己打开看看；还是这样的话，把「第 {n} 件检查出错」告诉开发的人。')   # what happened, whether it got the words, what to do
GOT = ('say', 'tool', 'tool_end', 'usage')   # the AI got the words: it said or did something, or its model was called; a session id alone is not that
HOW = dict(wrote='用写文件工具写了', read='用读文件工具读了', named='命令或别的工具里提到的（分不清是读还是写）')
BROKEN = ('检查{names}出错了（{why}），没能查完，任务先停在这里，做好的文件都还留在项目文件夹里。'
          '修好检查，或者在「交付检查」页点「放行一次」后，再发消息让它重新提交就行。')
UNSEEN = '不过这次改了哪些文件没能完全检测到（{why}），只检查了检测到的部分，可能有漏查。'
ENDED = '这一轮提前结束了'
READ_ONLY, RO_WRITE = '这是只读成员，项目文件不能改动：{how}', '这是只读成员，不允许修改项目文件（触发了写文件工具）。'
LOOSE = re.compile(r'(?:^|[\s;&|(])(?:start|nohup|setsid|disown|Start-Process)\b|&\s*$|tool\.py["\']?\s+later\b', re.I | re.M)   # a command that may go on writing after it returns
UNVERIFIED = '这是只读成员，但这次改了哪些文件没能完全检测到（{why}），只读检查可能有漏，请自己复核一下项目文件。'
UNSENT = '上次对你说的这些没有送到你那里（当时 AI 程序没有开工），按先后补在这里，和后面的话冲突时以后面的为准：\n\n'
STRAY ='这一轮里，这个文件夹下多出了 {n} 个不是软件起的会话，多半是模型自己另开了 AI 程序。那一头软件看不到，也算不了额度。'


def told(outside):
    """What the owner is told about places a job touched outside the project folder: those that are somebody's, not the quiet ones."""
    loud = {how: [o['path'] for o in outside if o['how'] == how and not o['quiet'] and not (how == 'named' and PROGRAM.search(o['path']))] for how in HOW}   # a program named in a
    # command is no one's material; any other place a command names is told: a member reading the user's files with Get-Content or type is
    parts = [f'{HOW[how]} {"、".join(paths[:8])}' + f' 等 {len(paths)} 处' * (len(paths) > 8) for how, paths in loud.items() if paths]
    return (OUTSIDE + '；'.join(parts) + '。') * bool(parts)


def run(desk, seat, number, msgs, first, max_pushbacks=2):
    held, closing = [False], [None]
    try:
        return _run(desk, seat, number, msgs, first, max_pushbacks, held, closing)
    except BaseException:   # a seat that only reads is still checked when its job broke off: the files say what the tools did not
        try:
            closing[0] and closing[0]()
        except Exception:
            pass
        raise
    finally:
        if held[0]:
            desk.lock.release()


def _run(desk, seat, number, msgs, first, max_pushbacks, held, closing):
    """msgs woke this agent; `first` goes in front when its session is new (instructions, rules, what happened before)."""
    info, record, kit = desk.seats[seat], desk.home / 'jobs' / str(number), desk.kit_of(seat)
    base = bases.get(info['base'])
    def refresh_mcp():   # the user's folder holds the switches; project.json only narrows them, a member can write it
        from .project import mcp_switch
        base.chosen = mcp_switch(desk.work, events.peek(desk.home / 'project.json', {}).get('mcp'))
    read_only = bool(info.get('read_only'))   # one answer for the whole job: its tools, its events and its check never differ halfway
    base.dir, base.read_only = str(desk.work), read_only
    base.persona = model_kit.persona() if seat == desk.viola else ''   # 小薇's card in its own system words, where the harness takes some
    refresh_mcp()
    if not info.get('session'):   # a new conversation: the opening goes out with `first`, and nothing is owed or measured yet
        info.pop('sent', None)
        info.pop('faded', None)
    stored = info.pop('open_card', None)
    card = dict(next((m['card'] for m in msgs if m.get('card')), None) or stored or {})
    earlier, _ = (stored or {}).get('carried') and (desk.home / 'jobs' / Path(stored['carried']).name).as_posix(), card.pop('carried', None)   # the record of the job this one carries on, if it waited for an answer: by its number, the folder may have moved
    went, _ = (stored or {}).get('went') or {}, card.pop('went', None)   # what that job was through with: since when, the places it was sent back over, its answers
    if stored:
        desk.remember()
    previous_task = card.get('task', '')
    card['task'] = '\n\n'.join(p for p in (previous_task, desk.render(msgs, False)) if p)
    record.mkdir(parents=True)
    job = dict(work=desk.work.as_posix(), kit=kit, skip=[desk.kit.split('/')[0]], reads_visible=base.reads_visible, seat=seat,
               base=info['base'], model=info['model'], beat=str(desk.box / 'alive'), scratch=card.get('scratch', SCRATCH), top=sorted(os.listdir(desk.work)))
    events.save(record / 'card.json', card)
    events.save(record / 'job.json', job)
    desk.emit(record, 'job.prep', what='记下项目文件夹现在的样子')   # what goes on before the AI starts is said, never silence
    stopping = lambda: seat in desk.stops
    facts.watch(desk.work, record, job['skip'], earlier, stopping)   # one piece of work, one starting point; a few seconds at most
    busy = lambda: [s for s, at in desk.running.items() if at and s != seat]   # noqa: E731  who else was at work when a check changed
    ruled = rules.take(desk.home, record, earlier)   # the user's checks this job is held to: as they are now, or as the job it carries on had them
    rules.notice(desk.home, busy=busy(), carried=bool(earlier and ruled))
    desk.emit(record, 'job.prep.end')
    needs_eyes, noted, heard, fence = bool(card.get('report', {}).get('viewed')), set(), [False], [None, 0]   # fence: what stopped this turn, times told back
    tries = dict(again=0, cut=0, stream=0, swap=0, bg=0)   # a lost connection tried again; a reply cut off at its output limit told how to go on; streams cut off; AIs swapped

    def unlocked(look):   # a look at the folder can take seconds: a stop, a message or another seat's record does not wait for it
        if not held[0]:
            return look()
        held[0] = False
        desk.lock.release()
        try:
            return look()
        finally:
            desk.lock.acquire()
            held[0] = True

    writing, review, warned = {}, '', False
    writes = {k for e in (events.read(earlier) if read_only and earlier else ()) if e['kind'] == 'tool_end' and e.get('ok') for k in e.get('outputs', {})}

    def read_issue(obs):
        nonlocal review, warned
        if obs.get('unseen') and not warned:
            warned = True
            emit('condition', text=UNVERIFIED.format(why=obs['unseen']), live=True)
        # 文件变动只能证明项目变了。成员自己的工具记录才能证明它写了哪一份。
        own, unknown = [], []
        for r in obs['changed']:
            (own if r.casefold() in writes else unknown).append(r)
        names = '、'.join(unknown[:10]) + (' 等，详见改动清单' if len(unknown) > 10 else '')
        note = f'只读成员提醒，这期间有 {len(unknown)} 个文件变了，说不准是谁改的。请小薇核对这些文件（{names}）。' if unknown else ''
        if note and note != review:
            emit('condition', text=note, live=True)
        review = note
        if own:
            return dict(code='read_only', where='、'.join(own[:10]) + f' 等 {len(own)} 个' * (len(own) > 10), problem=READ_ONLY.format(how='请核对这些改动。只处理你自己改过的文件。'))

    def close_ro(obs=None):
        if read_only and (issue := read_issue(obs or unlocked(lambda: facts.observe(desk.work, record, stopping)))):
            emit('condition', text=f'{issue["problem"]}（{issue["where"]}）', live=True)
    closing[0] = close_ro

    told_to = lambda text: model_kit.side('as_told', text, desk.work, other=text)   # all this seat is ever sent goes through here: a command in it can be copied into any shell, whoever passed it on   # noqa: E731

    def more():   # what came for it while it works, as a tool's output would carry it; not what a kit command of its is waiting for
        with desk.lock:   # its thinking level changed since this turn started: the words wait for the next turn, which starts at the new level
            fresh = [] if seat in desk.idle or info.get('effort') != base.effort else desk.take(seat, number, said=False)
        return (told_to(desk.render(fresh, True)), lambda ok: desk.settle(fresh, number, ok)) if fresh else None

    circles, looped = loops.Watch(), [None]   # the same thing tried and failed again and again: told while the turn goes on, or the turn stopped and told

    def emit(kind, **fields):
        heard[0] = heard[0] or kind in GOT
        if kind == 'saying':   # words still being said: for the window to show as they come, never into the record
            return desk.speak(seat, number, fields['text'], record, fields.get('start', False))
        if kind == 'tool':
            path = fields['args'].get('path') or fields['args'].get('file_path')
            canon = 'delegate' if fields['name'] in base.delegates else base.canon_of(fields['name'], fields['args'])
            fields.update(canon=canon, path=facts.relkey(desk.work, path) if path else None, **({'on': desk.outstanding(seat)} if re.search(r'tool\.py\W+wait\b', events.command_text(fields['args'].get('command'))) else {}))   # whom its wait is for
            if read_only and canon == 'write':
                if fields['path']:
                    writes.add(fields['path'])   # 有些底座在写完后才报告工具
                raise Stop(RO_WRITE)
            if fields.get('id') is not None:
                writing[fields['id']] = {fields['path']: None} if canon == 'write' and fields['path'] else facts.outputs(desk.work, fields['args'], read_only) if canon == 'shell' else {}
            if canon == 'read_image':
                fields['sha'] = facts.sha(desk.work / path)
        if kind == 'tool_end' and (output := writing.pop(fields.get('id'), None)) and fields.get('ok') is True:
            writes.update(output)
            fields.update(outputs=dict.fromkeys(output) if read_only else {k: facts.ident(desk.work, k, record, data) for k, data in output.items()})
        if kind == 'compacted':   # the harness said it condensed the conversation: the opening words are owed, no guessing
            info['faded'] = True
        desk.sessions.add(fields['id']) if kind == 'session' else None
        if kind == 'session' and fields['id'] != info.get('session'):
            info['session'] = fields['id']
            desk.remember()
        if kind == 'usage' and fields.get('scope') != 'turn' and (size := sum(fields.get(k) or 0 for k in ('input', 'cache_read', 'cache_write'))):   # no size, or a harness saying
            # it does not know it, tells nothing; a whole turn's sum (three harnesses give one) is no step's size to compare
            # A guess: within one conversation the model is sent more at every step, so a step sent a tenth less than the one before
            # most likely means the harness condensed the conversation. Taking another drop for it costs one repeated opening; a
            # condensing that takes off less than a tenth goes unseen. A harness that gives its sizes only when its turn is over
            # gets the opening with the next message, never inside the turn in which the conversation was condensed.
            partial = fields.get('cache_read') is None and info.get('cached') and size < 0.1 * info.get('sent', 0)   # a step that left out the
            if size < 0.9 * info.get('sent', 0) and not partial:   # cached part the one before gave (a large cached count, then a tiny one, while the opening was sent again in full)
                info['faded'] = True   # owed before the record says so: a kit command that waits for the record finds it owed
                desk.emit(record, 'condensed', was=info['sent'], now=size, note=CONDENSED.format(was=info['sent'], now=size))
            info['sent'], info['cached'] = (info['sent'], True) if partial else (size, fields.get('cache_read') is not None)
        event = desk.emit(record, kind, **model_kit.side('recorded', fields, other=fields))   # the record is what the user reads: names as they are, never the marks a member copied them with
        if kind == 'say':
            desk.spoke(seat, number, event)
        if kind == 'sessions' and (alien := set(fields['others']) - desk.sessions - {s.get('session') for s in desk.seats.values()}):
            desk.emit(record, 'condition', text=STRAY.format(n=len(alien)), live=True)
        if kind == 'tool' and fields['canon'] == 'delegate' and fields['name'] not in noted:
            noted.add(fields['name'])
            desk.emit(record, 'condition', text=HIDDEN.format(name=fields['name']), live=True)
        if kind == 'tool' and fields['canon'] == 'delegate':   # the harness's own sub-agents (two harnesses only noted theirs): stopped, as the harnesses that stop them themselves do
            raise Stop(f'{base.title} 想另外叫一个 AI 帮忙，那一头软件看不到、也算不了额度，这件活停在这里了。再说一遍要做什么，它会换个做法。')
        if kind == 'tool':
            desk.launchers_kept()   # a launcher rewritten by now: every key changed before it can be used
            circles.tool(fields)
        if kind == 'tool_end' and (round_and_round := circles.end(fields, kit, str(record) in desk.kit_reached)):
            desk.emit(record, 'loop', what=round_and_round['what'], n=round_and_round['n'], stopped=not base.steers)
            if base.steers:   # words reach it at its next step
                desk.post('desk', seat, round_and_round['text'])
            else:   # nothing reaches it before its turn ends: the turn ends here, and the next one starts with this
                looped[0] = round_and_round['text']
                raise Stop(round_and_round['text'][:200], verdict='looped')
        if kind == 'tool' and (why := facts.fenced(fields['canon'], fields['args'], desk.work)):   # a picture too, in the user's places
            fence[0] = why
            raise Stop(why)   # a sweep of the whole computer or its credentials: already recorded above, stopped before it can go on
        if kind == 'tool_end' and fields.get('ok') is False and base.blind_sign and base.blind_sign in fields['text'] and not info.get('blind'):
            info['blind'] = True
            desk.remember()
            desk.emit(record, 'condition', text=NO_SIGHT, live=True)
            if desk.eyes(seat):
                desk.post('desk', seat, USE_EYES.format(kit=kit, name=desk.eyes(seat)[0]))
            elif needs_eyes:
                raise Stop(NO_EYES)
        return event

    base.prepare(record)
    if base.sees_images(info['model']) is False and not info.get('blind'):
        info['blind'] = True
        desk.remember()
    emit('job.start', seat=seat, base=info['base'], model=info['model'], work=job['work'], task=card['task'][:300])
    for text in base.conditions(desk.work):
        emit('condition', text=text)
    if info.pop('lost', None):
        desk.remember()
        emit('condition', text=LOST.format(title=base.title), live=True)
    for path, sha in (facts.reads(earlier) or {}).items() if earlier else ():   # what it looked at before the answer still counts
        emit('seen', by=seat, path=path, sha=sha)
    for touched in facts.elsewhere(desk.work, earlier, base.own, base.keeps_cd) if earlier else ():   # and what it touched outside the folder still gets told
        emit('outside', **touched)
    unanswered = [m for m in desk.msgs if m['sender'] == seat and m['ask'] and not m['done']]

    def question(q):   # one it put. A command handed to the background stands in backquotes: that is how it is known for one, and can be copied whatever the names in it (plugins/cut/copyable.py)
        if q['to'] == 'desk':
            return f'你之前交给后台的 {q["id"]} 号命令 `{q["text"]}`' + ('' if q['done'] else ' 还没有结果')
        return f'你之前问 {q["to"]} 的 {q["id"]} 号{"是" if q["done"] else "还没答复"}：{q["text"]}'

    waiting = '\n'.join(map(question, unanswered))
    missed = [f'对 {m["to"]}：{m["text"]}' for m in desk.msgs[info.get('heard', 0):] if m['sender'] == 'owner' and m['to'] != seat][-10:]
    info['heard'] = len(desk.msgs)   # everyone is in the group: what the user told others reaches a seat when it next starts work
    desk.remember()
    if seat == desk.viola:
        desk.permits.unattended = UNATTENDED in card['task'] or '【定时事项 ' in card['task']
    speech = model_kit.side('speech', card['task'], other='')
    told = hearing(desk, seat, kit, any(m['sender'] == 'owner' for m in msgs) and not desk.permits.unattended,
                   speech == 'exact') if speech and deaf(PLUGINS) else ''   # said at once, not after minutes of measuring the sound
    guide, short_guide, updated = task_guidance(desk, seat, number, msgs, earlier, base, emit) if task_guidance else ('', '', '')
    parts = [p for p in (first if info.get('session') else '', '\n'.join([HEARD] + missed) if missed else '', info.pop('unlisted', ''), guide, card['task'], waiting, told) if p]   # first: to a conversation that goes on, what changed in the team
    unsent, late = info.pop('unsent', ''), info.pop('unsent_jobs', [])   # late: whose words they are, which history() then leaves out
    unsent = unsent if info.get('session') or late else ''   # kept by an older version, without its jobs: a new conversation is told them by history()
    whole = '\n\n'.join([UNSENT + unsent] * bool(unsent) + parts)   # the work as handed over: a new conversation gets it again, should the old one keep breaking (anew)

    def asked():   # 答复里只说是几号：新对话没听过当时问的是什么，把原话带上；还在等答复的也说（开工时就在等的，whole 里有）
        answers = [m for m in desk.msgs if m['got'] in (number, *late) and m['to'] == seat] + desk.pending(seat)
        of = {n for m in answers if m['re'] for n in m.get('covers') or [m['re']]}
        return '\n'.join(question(q) for q in desk.msgs if q['sender'] == seat and q['ask'] and q not in unanswered and (q['id'] in of or not q['done']))

    def anew(but=(), opening=True):   # what a conversation that heard nothing yet is told, each thing once; but: by number, what the turn's message carries already
        return '\n\n'.join(p for p in (desk.opening(seat) if opening else '', desk.history(seat, (number, *late)), asked(), '' if 0 in but else whole, since(but)) if p)

    message = whole if info.get('session') else '\n\n'.join(p for p in (first, asked(), whole) if p)
    has = {0, *(m['id'] for m in msgs)}   # what `message` carries, by number: the words that came for it, 0 for the work as handed over (whole)
    plain = [m for m in msgs if m['ask'] and not m.get('card')]
    started, spent, last_sign, pushbacks, rounds, again, card_sent, persona_sent, shown = time.time(), 0, None, [], 0, False, None, None, ''
    tier_at = parallelism()   # the 并行档 the job began under, kept in result.json for the test bench
    began_with, told_crossed = {m['id'] for m in msgs if m['ask']}, set()   # the questions it started on; crossed ones put before it once
    strictly = strict()   # read once a job: one switch for its whole handover (loose: one send-back)
    opened_at = went.get('opened_at', started)   # a film a teammate made while it waited is looked at as one of its own

    def since(but=()):   # 开工以后、这件活里又收到的话：换了新对话，开工时那份里没有它们。but：这一轮的消息里已经带着的，照编号认，「不要」这样的短话也不会和别的话弄混
        later = [m for m in desk.msgs if m['got'] == number and m['to'] == seat and m not in msgs and (m['sender'] != 'desk' or m['re']) and m['id'] not in but]
        return SINCE + '\n\n' + desk.render(later, False) if later else ''

    everything = lambda: {0, *(m['id'] for m in desk.msgs if m['got'] == number and m['to'] == seat)}   # noqa: E731  a message made for a new conversation carries it all
    marks, replies, kinds_of = [*went.get('marks', ())], [*went.get('replies', ())], {**went.get('kinds', {})}   # every place sent back, under its number; each answer, with how many had one as it was written; what kind each place is
    asking = lambda: {m['sender'] for m in desk.msgs if m['to'] == seat and m['ask'] and not m['done'] and m['got']}   # who waits for this answer   # noqa: E731
    handed, left, unchecked, hinted, recorded, aloud = [], [], [], [], [], []   # what a handover was sent back over, the once it may be; what is owed at the end, what was not checked and no member can mend
    before, halted = None, ''   # the version last sent back, and why the member never got through it
    turn, result = dict(verdict='blocked', detail=NO_EYES, reply='', session=info.get('session')), dict(issues=[])
    unheard = False   # this conversation was begun in this job, and its harness has not answered in it so far
    while seat not in desk.stops and not (rounds == 0 and info.get('blind') and needs_eyes and not desk.eyes(seat)):
        if held[0]:
            held[0] = False
            desk.lock.release()
        rounds += 1
        if info.get('clip') and not desk.permits.allowed(seat, number):
            turn.update(verdict='blocked', detail=listening.EXPIRED, reply='')
            break
        binding = base.session_key(info['model'])
        if info.get('session') and info.get('session_key') != binding:
            info['session'] = None
            for key in ('sent', 'faded', 'card_hash', 'turns_since_card'):
                info.pop(key, None)
            message, has = '\n\n'.join((anew(has), message)), everything()   # this conversation heard none of it, whichever turn it starts at
        if binding != info.get('session_key'):
            info['session_key'] = binding
            desk.remember()
        owed = info.pop('faded', None)
        if owed:   # what it was told when the session began may be gone from what it is sent: say it again
            known = factcard.facts(desk.work, desk.home, record, number, seat)   # and the job's facts, kept by the software, never its summary of them
            factcard.keep(record, known, [f'{e["kind"]}：{e.get("what") or e.get("why") or ""}'[:200] for e in events.read(record) if e['kind'] in ('loop', 'pushback')])
            message = '\n\n'.join((FADED, desk.opening(seat), factcard.card(known), message))
        elif info.get('session'):
            card_text = desk.sticky_card(seat)
            chash = memory.card_hash(card_text)
            reason = memory.reinject_reason(info.get('turns_since_card', 0), False, chash, info.get('card_hash'))
            if reason:   # counted as delivered only once its harness answers (below)
                message, card_sent = '\n\n'.join((card_text, message)), chash
                desk.opening(seat, card_text)   # the 说明.md it says to read again: the same rules, not the ones of an earlier card
                emit('sticky.reinject', reason=reason)
        if rounds == 1 and updated and info.get('session') and not owed:   # a full opening already has the new tool list
            message = '\n\n'.join((updated, message))
        if seat == desk.viola and info.get('session') and info.get('told_parallel', 'normal') != (tier := parallelism()):   # the user changed it mid-session
            message, info['told_parallel'] = '\n\n'.join((model_kit.parallel_now(tier), message)), tier
        if seat == desk.viola and info.get('session') and info.get('told_ui', 'classic') != (ui := interface()):   # the user switched faces mid-session
            message, info['told_ui'] = '\n\n'.join((model_kit.ui_now(ui), message)), ui
        part = '人设卡' if seat == desk.viola else '成员版'
        if info.get('session') and info.get('told_persona') != (mark := model_kit.persona_mark(part)):   # a session begun before this card (or an older one)
            message, persona_sent = '\n\n'.join((model_kit.persona(part), message)), mark   # counted as told only once its harness answers (below)
        heard[0], fence[0] = False, None
        base.effort = desk.levels[seat] = info.get('effort')   # the seat's thinking level as it is now: one the user changed mid-job counts from this turn on
        kept = info.get('no_thinking')   # its line turned thinking down before: left out from the start, with nothing to tell, until another line, model or level is picked
        if kept and not (isinstance(kept, dict) and kept.get('how') in (1, 2) and kept.get('at') == base.line_of(info['model'])):
            kept = info.pop('no_thinking') and None
        if kept and kept.get('job') not in (None, number):   # nobody said why, and it was another job: asked for again, and left out for good only where it comes to this once more
            kept = None
        if bool(kept) != base.known:
            base.shy, base.known, base.blamed = kept['how'] if kept else 0, bool(kept), 0
        emit('round.start', n=rounds, **({'effort': level} if (level := None if base.shy else base.effort_for(info['model'])) else {}))   # the record shows the level each turn was handed
        began, waited = time.time(), desk.waited.get(seat, 0)   # time it waits for an answer inside a turn is not its working time
        if hasattr(base, 'restart'):
            base.restart = None
            if info.get('session'):
                # The bridge supplies this only if resuming fails, before its first prompt. Making it ready sends nothing:
                # what this conversation was told, and how many turns ago, stays as it was (the opening counts itself as sent).
                as_told = {k: info[k] for k in OPENING_MARKS if k in info}
                base.restart = told_to(anew(has, not owed))
                for k in OPENING_MARKS:
                    info.pop(k, None)
                info.update(as_told)
        unheard, talk = unheard or not info.get('session'), info.get('session')
        refresh_mcp()
        sealed = unlocked(lambda: desk.seal_for(seat))   # every harness (a hook reads only the words of a call): what only the user sets, checked when the turn ends
        unlocked(lambda: desk.originals_for(seat, record))   # and the user's originals: noted and held now, before its harness starts, until the turn ends
        try:
            if seat in desk.stops or info.get('clip') and not desk.permits.allowed(seat, number):
                turn.update(verdict='blocked', detail=desk.stop_why(seat) or listening.EXPIRED, reply='')
                break
            notice = listening.notice(desk, seat)
            turn = base.turn(told_to(message + '\n\n' + notice), info.get('session'), info['model'], desk.work, emit, desk.limit_s - spent,
                             stop=lambda: desk.stop_why(seat), waited=lambda: desk.waited.get(seat, 0) - waited,
                             more=more, spill_note='\n'.join(filter(None, (short_guide, notice))), extra_env=dict(CREATOR_SEAT=seat, CREATOR_KIT_TOKEN=desk.token_of(seat), CREATOR_KIT_PASS=desk.token_of(seat), CREATOR_JOB=str(number)), spill=record / f'第{rounds}轮的消息.md')
        finally:   # a turn that broke off is checked too
            desk.seals.pop(seat, None)
            try:
                back = unlocked(lambda: facts.unseal(sealed))   # changed by anything but this process (a member's command, however spelled): put back
            finally:   # the originals are let go whatever the put-back did
                unlocked(lambda: desk.originals_done(seat, record))   # an original changed meanwhile by anything but the software: said to the user
        if turn.get('delivery') == 'unknown':
            turn.update(verdict='blocked', detail='', tell=turn.get('tell') or '没法确认 AI 有没有收到，请先核对对话。')
        if any(back):
            desk.restored(seat, record, back, sealed)
        sealed = None   # over: kept, the next round's would find it still at work
        cut = desk.hush(seat, number, record, ('已停止' if turn['detail'] == desk.stop_why(seat) else turn['detail'] or SAY['blocked']) if turn['verdict'] == 'blocked' else
                        SAY[turn['verdict']] if turn['verdict'] != 'ok' else ENDED, turn['verdict'] == 'cut')   # what it was still saying when its turn ended is not a whole piece
        if cut:   # its answer ends with what was shown of it, marked; only the last turn's answer is the one handed back
            turn.update(reply='\n\n'.join(p for p in (turn['reply'], cut[0]) if p), cut=cut[1])
        turn['reply'] = model_kit.side('recorded', turn['reply'], other=turn['reply'])
        desk.lock.acquire()
        held[0] = True
        if turn.get('unthinking'):
            old = info.get('no_thinking') or {}
            sure = turn.get('named') or old and old.get('job') != number   # said to be why, known already, or the second job it comes to this in; else for this job alone
            info['no_thinking'] = dict(at=base.line_of(info['model']), how=turn['unthinking'], **({} if sure else {'job': number}))
            desk.remember()
            if sure and (not old or 'job' in old):
                emit('condition', text=NO_MORE_THINKING, live=True)
        answered = ANSWERED.format(why=turn['cause']) if turn['verdict'] == 'channel' and turn.get('cause') else ''
        spent += turn.get('worked', time.time() - began - (desk.waited.get(seat, 0) - waited))   # a sleep of the computer meanwhile is no working time
        if owed and heard[0]:   # recorded once its harness has said something back: a turn that never started was told nothing
            emit('opening.again', via='message', note=SAID_AGAIN['message'] + GUESS)
        elif owed:   # and it is still owed
            info['faded'] = True
        by = desk.stops.get(seat) if turn['verdict'] == 'blocked' and turn['detail'] == desk.stop_why(seat) else None   # killed by that stop
        unheard = not (heard[0] or turn.get('reply')) and (unheard or bool(getattr(base, 'restart', None)) and info.get('session') != talk)   # restart: resuming failed, and its bridge began another
        if heard[0]:   # a turn its harness never answered delivered nothing: the card stays owed and the count stays
            info['card_hash'], info['turns_since_card'] = (card_sent, 0) if card_sent else (info.get('card_hash'), info.get('turns_since_card', 0) + 1)
            info['told_persona'] = persona_sent or info.get('told_persona')
        card_sent = persona_sent = None
        flagged = read_issue(unlocked(lambda: facts.observe(desk.work, record, stopping))) if read_only else None   # before anything the turn said is taken in
        if seat == desk.viola and turn.get('reply') and turn['verdict'] == 'ok' and not flagged:   # words of a turn cut short, stopped or broken are no card
            found_goal = memory.GoalCard.find_in_reply(turn['reply'])
            if found_goal is not None:
                memory.save_goal(desk.home, found_goal, job=number, seat=seat)
                desk.emit(desk.home, 'goal.saved', sender=seat, job=number, goal=found_goal.to_dict())
        detour = turn['verdict'] == 'blocked' and fence[0] and fence[1] < FENCE_TRIES and seat not in desk.stops   # its own detour: told to it, never the user's to sort out
        emit('turn.end', verdict=turn['verdict'], detail=turn['detail'], say=answered or SAY[turn['verdict']], **({'by': by} if by else {}), **({'detour': True} if detour else {}))
        if turn['verdict'] == 'channel' and tries['again'] < int(os.environ.get('CREATOR_RETRIES') or RETRIES) and seat not in desk.stops and not turn.get('tell') and not LOGGED_OUT.search(turn['detail'] or '') and not base.lost(turn.get('session') or info.get('session') or ''):   # tell: what only the user can change, never sent again
            tries['again'] += 1   # the window as the headless run: gone on with by itself, the user told only if it keeps failing
            emit('retry', n=tries['again'], verdict=turn['verdict'], detail=(turn['detail'] or '')[:300])
            unlocked(lambda: [time.sleep(0.5) for _ in range(int(float(os.environ.get('CREATOR_RETRY_S') or RETRY_S) * tries['again'] * 2)) if seat not in desk.stops])
            if turn.get('delivery') == 'unsent':
                continue   # keep this turn's exact prompt, even when resuming a previous session
            message, has = (RETRY, set()) if turn.get('session') else (message, has)   # a conversation that started has the work in it; one that did not gets it whole
            if turn.get('session') and OUT_OF_ROOM.search(turn['detail'] or ''):   # not a lost connection: told what happened, on the same conversation
                message = CRAMPED
            if STREAMY.search(turn['detail'] or ''):   # cut off writing at length: told to write in small pieces; twice, on a new conversation
                tries['stream'] += 1
                fresh_talk = tries['stream'] >= 2 or not turn.get('session')
                if fresh_talk and info.get('session'):
                    info['session'] = None
                    for key in ('sent', 'faded', 'card_hash', 'turns_since_card'):   # what the old conversation was sent is not the new one's
                        info.pop(key, None)
                message, has = ('\n\n'.join((AFRESH + SPLIT, anew())), everything()) if fresh_talk else (SPLIT, set())
            continue
        if (turn['verdict'] in ('quota', 'channel') and not desk.permits.pinned(seat)
                and not tries['swap'] and not turn.get('tell') and seat not in desk.stops and (other := [s for s in unlocked(lambda: swaps(info['base'])) if not read_only or bases.may_follow(info['base'], s[0])])):
            if desk.permits.pinned(seat) or seat in desk.stops:
                break
            tries['swap'] += 1   # once a job: still stopped on the next, it ends as it would have
            old, old_name, (name, model) = base.title, info['base'], other[0]
            try:
                saved = events.load(desk.home / 'project.json', None)   # the seat stays on it (the desk takes a seat's settings from the file); the gear changes it back
                if isinstance(saved, dict) and isinstance(saved.get('seats'), dict) and isinstance(saved['seats'].get(seat), dict):
                    saved['seats'][seat].update(base=name, model=model)
                    events.save(desk.home / 'project.json', saved)
            except (OSError, ValueError):
                break
            info.update(base=name, model=model, session=None)
            for key in ('sent', 'faded', 'card_hash', 'turns_since_card', 'session_key', 'no_thinking'):
                info.pop(key, None)
            base = bases.get(name)
            base.dir, base.read_only, base.persona = str(desk.work), read_only, model_kit.persona() if seat == desk.viola else ''
            base.prepare(record)   # its own settings for this job (the external tools, the words that keep it to the software's ways)
            info.pop('blind', None)   # whether it sees pictures is the new one's to show
            tries.update(again=0, stream=0)   # the new one gets its own tries at a broken connection
            job.update(base=name, model=model, reads_visible=base.reads_visible)
            events.save(record / 'job.json', job)
            desk.remember()
            emit('swap', old=old, new=base.title, base=name, model=model, why=turn['verdict'])
            same = [bases.get(n).title if n in bases.ALL else n for n in same_family(old_name)]
            emit('condition', text=(SWAPPED_WHY if answered else SWAPPED[turn['verdict']]).format(old=old, new=base.title, why=turn.get('cause')) + (SAME_FAMILY.format(names='、'.join(same)) if same else ''), live=True)
            message, has = '\n\n'.join((HANDOFF.format(old=old), anew())), everything()
            continue
        if detour:
            fence[1] += 1
            message = (facts.VOICE_BACK if fence[0] == facts.VOICE_WHY else FENCE_BACK.format(why=fence[0])) + ('' if info.get('session') else '\n\n' + message)
            has = set() if info.get('session') else has
            emit('fence.back', n=fence[1], sent=message[:300])
            continue
        for m in plain:
            if m not in msgs and m['sender'] != 'owner' and turn['verdict'] == 'ok' and not flagged:
                desk.reply(m, seat, (turn['reply'] or SAY['ok']) + ('\n\n' + review if review else ''), record)
        replies.append((len(marks), turn['reply']))
        result = dict(passed=True, fault=None, issues=[], fixed=[], feedback='', checks=[], broken=[], unconfirmed=[])
        if card.get('deliver') or ruled or not read_only:   # the user's checks hold for every job that changed their files, asked with a card or not; what phones cannot play for every job (rules.unplayable)
            result = unlocked(lambda: rules.judged(desk.work, record, stopping, said=turn['reply']))
            if 'clean_reply' in result:
                turn['reply'] = result.pop('clean_reply')
                replies[-1] = (len(marks), turn['reply'])
        if flagged:   # whatever the tools were, the files say it
            result = dict(result, passed=False, feedback=f'{result["feedback"]} {flagged["problem"]}改动的是：{flagged["where"]}。'.strip(), issues=[*result['issues'], flagged])
        emit('gate', passed=result['passed'], issues=result['issues'], fixed=result['fixed'], fault=result['fault'],
             **({'checks': result['checks'], 'unseen': result['unseen'], 'looked': result.get('looked', []), 'check_counts': result.get('check_counts', {})} if result['checks'] else {}))   # looked: the files the checks ran on, so each result has its version
        if desk.after_round:
            desk.after_round(rounds, turn, result, record)
        if result['fault'] or result['broken'] or result.get('unconfirmed') or turn['verdict'] in STOP or seat in desk.stops:   # nothing a member mends: held for the user's confirmation
            break
        fresh = [m for m in desk.take(seat, number) if not (m['sender'] == 'desk' and not m['re'] and result['passed'])]
        sign = [turn['verdict']] + sorted(i.get('sign') or i['code'] + i['where'] for i in result['issues'])   # a check saying something new is not the same problem
        checkable = result['passed'] and turn['verdict'] == 'ok'   # every version it hands over, the last one too
        film = model_kit.side('handed', record, desk.work, opened_at, turn['reply'], went.get('marks', ()), other={}, failed=dict(lost=[NOT_LOOKED])) if checkable else {}
        blacks, unkept = film.get('blacks', []), film.get('unkept', [])   # said no black and some measured; handed over, not in the record
        wording = checkable and bool(desk.foreign(turn['reply']) or desk.jargon(turn['reply']) or check.musing(turn['reply']))
        if not strictly and checkable:   # 常白退的两类，宽档不进那一次退回
            done_now = model_kit.side('record_films', desk.work, unkept, other=[]) if unkept else []   # 交付记录：程序自己补记
            recorded += [n for n in done_now if n not in recorded]
            if done_now:
                emit('condition', text=f'成员没把 {"、".join(done_now)} 记进导出里的交付记录，软件补记了一行。', live=False)
            hinted = (['、'.join(n for n in unkept if n not in done_now) + '，' + LEFT['unlogged']] * bool(set(unkept) - set(done_now))
                      + [LEFT['words']] * wording)   # 回话措辞、补记不成的交付记录：只告诉用户
            unkept, wording = [], False
        filmed = film_owed(desk.work, card.get('scratch', SCRATCH), opened_at, turn['reply'], card.get('task', ''), desk.mates(seat), strictly, number,
                           lambda name, *args: desk.handoffs.save((seat, str(record)), name, *args, direct=True, files=[args[-1]])) + film.get('lost', []) + film.get('dark', []) if checkable else []   # the film is not what was asked or said
        found = filmed
        filmed, stood = model_kit.side('stood', desk.home, desk.work, card.get('scratch', SCRATCH), card.get('task', ''), filmed, went.get('marks', ()), other=(filmed, [])) if filmed else ([], [])   # given a reason in an earlier job, the same since and not brought up by the user, or sent back already before it waited: not sent back
        kinds_of.update(model_kit.side('sorts', [*found, *filmed], other={}) if found else {})   # as the check that found it says
        claimed = overclaimed(result, turn['reply']) if checkable else []   # said all passed over a skipped one
        fill, sure = runs_of(filmed), sure_of(filmed)   # one group each, always in the one send-back a loose handover has
        groups = [g for g in (sure, fill) if g]
        differ = [x for x in filmed if isinstance(x, dict) and isinstance(x.get('reread'), list) and x['reread'] and desk.limit_s - spent > REREAD_LEAST]   # an answer unlike what the software saw
        beyond = [said_of(x) for x in filmed if not fixable(x) and not x.get('tell')]   # what no member can mend is not sent back
        spoken = [x for x in filmed if isinstance(x, dict) and x.get('tell')]   # said to the user in the chat too (once: once a project)
        filmed = [said_of(x) for x in filmed if fixable(x) and not (isinstance(x, dict) and (x.get('run') or x.get('sure') or x.get('reread')))] + groups
        units = owed_units(blacks, claimed, filmed, unkept, wording)
        owed = not handed and bool(units or differ) and 'owner' in asking()   # its answer said again first, waiting or not
        if checkable:
            unchecked, aloud = beyond, spoken + [dict(said=x, tell=True) for x in [claimed_told(claimed)] if x]
            left, before = [] if owed else owed_said(units) + stood, None
        crossing, surfaced = '', []
        if not fresh and desk.outstanding(seat) and not owed:   # what it says as it waits is what the user reads (not its private weighing of what to ask)
            crossed = [m for m in desk.crossed(seat) if m['id'] not in told_crossed | began_with]   # the one it waits for waits for it. The
            # question this job began with is answered by its end alone, never by what a round says midway (「我还在做，稍等」 went
            # back as the answer, the file asked for not made yet): the other side is shown what it took and left, and that untangles the two
            if crossed:   # one it took up as it worked: put before it once, not waited over
                told_crossed.update(m['id'] for m in crossed)
                surfaced = crossed   # answered by what this round says, as a question a round begins with is (otherwise Viola not running answer waited it out)
                crossing = '\n\n'.join(CROSSED.format(who=desk.seats.get(m['sender'], {}).get('title') or m['sender'], n=m['id'], text=m['text'][:300], kit=kit) for m in crossed)
                emit('crossed', told=[m['id'] for m in crossed])
            elif desk.outstanding(seat):
                emit('wait', on=desk.outstanding(seat))
                fresh = desk.park(seat, number)
                if not fresh:
                    break
        if crossing:   # with why it was stopped, when it was: neither said over the other
            message, plain = '\n\n'.join(filter(None, (looped[0] if turn['verdict'] == 'looped' else '', crossing))), surfaced
            looped[0] = None if turn['verdict'] == 'looped' else looped[0]
        elif fresh:
            message = '\n'.join([desk.render(fresh, False, incoming=True, with_notice=False)] + ([result['feedback'], RECHECK.format(kit=kit) + shown] if not result['passed'] else []))
            plain = [m for m in fresh if m['ask'] and not m.get('card')]
        elif owed:
            foreign, words = desk.foreign(turn['reply']), '、'.join(desk.jargon(turn['reply']))   # the work is done; only the words for the owner are said again, once
            mused = check.musing(turn['reply']) and not foreign   # its own weighing in the answer: said again with the result only
            # sent back once, so everything owed goes in that once, what was measured first (near the time limit a second one never came)
            reread, places = [y for x in differ for y in x['reread']], model_kit.side('plainly', owed_said(units), list(LEFT.values()), other=[''] * len(units))   # places: in words for the user
            unlike = '\n'.join(map(said_of, differ))
            if reread:
                units, groups = [*units, ('film', unlike)], [*groups, unlike]
            # three things to mend at most, the rest counted and kept for it to read; core's own findings first, then the plain facts
            # (the plugin-set groups) and the commands, then the plugins' other findings
            rank = lambda u: 1 + len(groups) if u[0] == 'film' and u[1] not in groups else 1 + groups.index(u[1]) if u[0] == 'film' else 0   # noqa: E731
            chosen = sorted(units, key=rank)[:GROUPS_MOST]
            shown_units = [u for u in units if u in chosen]
            kinds, filmed = {k for k, _ in shown_units}, [x for k, x in shown_units if k == 'film']
            blacks, claimed, unkept = blacks if 'black' in kinds else [], claimed if 'claimed' in kinds else [], unkept if 'unlogged' in kinds else []
            if 'words' not in kinds:
                foreign, words, mused = False, '', False
            kept = events.load(record / OWED_FILE, []) if (record / OWED_FILE).is_file() else []
            asked = [x for k, x in [*shown_units, *(u for u in units if u not in shown_units)] if k in ('black', 'film')]   # those shown first, the rest under a number too
            under = model_kit.side('numbered', desk.work, card.get('scratch', SCRATCH), asked, marks, other=dict(texts=[f'{n}. {x}' for n, x in enumerate(asked, 1)], places=[]))
            shown_to, had, marks = dict(zip(asked, under['texts'])), len(marks), under['places']
            sent = dict(send=1, owed=[dict(kind=k, said=x or LEFT[k]) for k, x in units], shown=len(shown_units), places=[dict(n=p['n'], said=p['said']) for p in marks[had:]], **({'reread': reread} if reread else {}))
            events.save(record / OWED_FILE, [*(kept if isinstance(kept, list) else []), sent])
            parts = [film.get('black_said', '').format(items=shown_to.get(units[0][1], ''))] * bool(blacks) + [CLAIMED.format(
                items='；'.join(f'「{c.get("title", c["name"])}」{NOT_PASSED.get(c["state"], c["state"]).replace("没通过", "查到有地方不对")}（{c.get("why") or "；".join(c.get("problems") or []) or "没写原因"}）' for c in claimed),
                files=f'这次查的是：{"、".join(result["looked"])}。' if result.get('looked') else '',   # 按这批的实查数说
                counts='这批实查：' + '，'.join(f'{w} {n} 项' for w, n in ((w, sum(c['state'] == k for c in result['checks'])) for k, w in (('passed', '没查出不对'), ('failed', '查到不对'), ('skipped', '跳过'))) if n) + '，回话照这个数说。')] * bool(claimed) + [(FACTS if set(filmed) <= set(groups) else FILMED).format(items='\n'.join(
                shown_to[x] for x in filmed))] * bool(filmed) + [film.get('unkept_said', '')] * bool(unkept) + [
                MUSED if mused else AGAIN if foreign else PLAINER.format(words=words)] * bool(mused or foreign or words)
            message, again, plain = parts[0] + ''.join('\n\n另外，' + re.sub(r'^这是软件发回来的，不是新任务[，。](?:活不用重做。)?', '', x) for x in parts[1:]), True, []
            if len(units) > len(shown_units):
                message += '\n\n' + MORE.format(n=sum(len(re.findall('^- ', x, re.M)) or 1 for k, x in units if (k, x) not in shown_units), where=f'{record.relative_to(desk.work).as_posix()}/{OWED_FILE}' if record.is_relative_to(desk.work) else OWED_FILE)
            handed = [x or LEFT[k] for k, x in units]
            films = [p for p in handed_prints(desk.work, started - 1) if '.md|' not in p and Path(p.split('|')[0]).name in turn['reply']]
            before = turn, result, [*places, *reread], films
            emit('condition', text='成员说的和软件查到的对不上，已退回让它重看一遍再交。' if units == [('film', unlike)] else '成员回话说成片没黑屏，但查出有黑屏，已退回请它逐段重看。' if blacks else f'成员说交付检查全部通过，其实有 {len(claimed)} 项没通过或跳过了，已请它照实重说。' if claimed else '有几项软件没核成，已请它照抄命令补上凭据再交。' if filmed == [fill] else '回话或交的文件里有几处和实物对不上（没交的文件、发出的消息条数字数、文中的编号或页）' + ('，还有几项缺凭据' if fill in filmed and sure in filmed else '') + '，已请它改好再交。' if filmed and set(filmed) <= set(groups) else model_kit.side('sent_back', [x for x in filmed if x != unlike], other=f'交片核对有 {len(filmed)} 处还要处理（详情在交片核对记录里），已请成员改好、补齐或照实说。') if filmed else '这版成片还没写进导出文件夹里的交付记录，已请它补上再回话。' if unkept else '成员回话里带了自己的思考过程，已退回请它只留结果重写。' if mused else FOREIGN[0] if foreign else f'回话里有你读不懂的词（{words}），请它换成大白话重说一遍。', live=foreign)   # a word of the trade swapped is no news to the user
        elif turn['verdict'] == 'looped' and looped[0]:   # stopped going round in circles; told why, it goes on
            message, plain, looped[0] = looped[0], [], None
        elif turn['verdict'] == 'cut' and result['passed'] and tries['cut'] < 2:   # cut off at its output limit with nothing to send it back over: not done
            tries['cut'] += 1
            message, plain = CUT, []
            emit('condition', text=SAY['cut'] + '，请它分开写、接着做。', live=False)
        elif turn['verdict'] == 'ok' and result['passed'] and tries['bg'] < 2 and (bg := backgrounded(record)):   # its own background commands die with the round: not done
            tries['bg'] += 1
            message, plain = BACKGROUND.format(names='；'.join(dict.fromkeys(bg)), kit=kit), []
            emit('background', commands=bg)
        elif result['passed'] or sign == last_sign or len(pushbacks) >= max_pushbacks:
            break
        else:
            shown = shown or ('\n' + SHOWN.format(reply=turn['reply'][:3000])) * bool(turn['verdict'] == 'ok' and turn['reply'].strip())   # what the user sees while it mends (the window keeps it)
            message = '\n'.join(part for part in (PUSHBACK, CUT if turn['verdict'] == 'cut' else '', result['feedback'],
                                                  RECHECK.format(kit=kit) + shown) if part)
            pushbacks.append(dict(round=rounds, verdict=turn['verdict'], issues=result['issues'], sent=message))
            emit('pushback', n=len(pushbacks), why='；'.join(([SAY['cut']] if turn['verdict'] == 'cut' else []) +
                                                         [f'{i["where"]}：{i["problem"]}' for i in result['issues']]), sent=message)
            last_sign, plain = sign, []
        has = {m['id'] for m in fresh}
    seen = unlocked(lambda: facts.observe(desk.work, record, stopping))   # before the stop is taken in: one pressed meanwhile still stops it
    close_ro(seen)
    with desk.lock:   # one step: a stop or a question from now on is not this job's (see desk.over)
        why, by = desk.stop_why(seat), desk.stops.pop(seat, None)
        desk.decided.add(str(record))
    if (before and not by and (turn['verdict'] in STOP or turn['verdict'] != 'ok' and not turn['reply'].strip()) and not desk.outstanding(seat)
            and set(before[3]) <= set(handed_prints(desk.work, started - 1))):   # broke off over a send-back, the films it had handed over still there as they were: that version stands
        said = ''.join([LEFT['claimed'], *map(said_of, aloud)])   # what was not gone over is said, its places only when not told already (which checks it claimed always is, claimed_told)
        places = '' if all(x.split(' ', 1)[-1] in said for x in before[2]) else '：' + '；'.join(before[2])
        halted = LEFT['halted'].format(n=len(before[2]), why=SAY[turn['verdict']], items=places)
        aloud, (turn, result, left) = [*aloud, dict(said=halted, tell=True)], before[:3]
        replies = [(0, turn['reply'])]
    if silent := circles.unheard if str(record) not in desk.kit_reached else 0:   # every kit command it ran failed to start: its words were never checked by the software
        aloud = [*aloud, dict(said=loops.NOT_RUN.format(n=silent), tell=True)]
    if by:
        status = 'cancelled'
    elif result.get('fault'):
        status, why = 'gate_fault', GATE_FAULT.format(n=number, how=('AI 收到了这句话' if heard[0] else '这一轮 AI 没有回过话') + '，' + SAY[turn['verdict']])
    elif (result.get('broken') or result.get('unconfirmed')) and turn['verdict'] not in STOP:   # neither passed nor the member's to fix; each reason once, the held ones in a sentence of their own
        status, why = 'check_fault', (BROKEN.format(names='、'.join(f'「{c.get("title", c["name"])}」' for c in result['broken']), why='；'.join(dict.fromkeys(c['why'] for c in result['broken'])))
                                      if result.get('broken') else '') + (rules.held_why(result['unconfirmed']) + '。' if result.get('unconfirmed') else '')
    elif turn['verdict'] in STOP and (turn['verdict'] == 'blocked' or not card.get('deliver') or not result.get('passed') or desk.pending(seat)):
        said = (facts.VOICE_END if fence[0] == facts.VOICE_WHY else FENCE_END.format(why=turn['detail'])) if fence[0] else turn['detail'] if turn['verdict'] == 'blocked' else ''   # the harness's own words stay in the record (detail)
        viola = NO_LOGIN if turn['verdict'] == 'channel' and LOGGED_OUT.search(turn['detail'] or '') and not turn.get('tell') else turn.get('tell') or (ANSWERED_STOP.format(why=turn['cause']) if turn['verdict'] == 'channel' and turn.get('cause') else STOP[turn['verdict']])   # tell
        unpassed = '交付没有通过检查。' if (card.get('deliver') or ruled) and not result.get('passed') and turn['verdict'] != 'blocked' else ''   # only when that is what the record says
        status, why = turn['verdict'], viola.format(limit=f'{round(desk.limit_s / 60)} 分钟' if desk.limit_s >= 120 else f'{round(desk.limit_s)} 秒') + unpassed + said
    elif result['passed'] and not desk.outstanding(seat):
        status, why = 'done', (halted or ('交付通过检查。' if card.get('deliver') else '答复了。')) + ('' if turn['verdict'] == 'ok' else f'（最后一轮{SAY[turn["verdict"]]}）') + (
            UNSEEN.format(why=result['unseen']) if result.get('checks') and result.get('unseen') else '')
    elif desk.outstanding(seat):
        status, why, info['open_card'] = 'waiting', f'在等 {"、".join(desk.outstanding(seat, True))} 的答复，答复到了会接着做。', dict(card, carried=record.as_posix(), went=dict(opened_at=opened_at, marks=marks, replies=replies, kinds=kinds_of))
    elif len(pushbacks) >= max_pushbacks:
        status, why = 'unfinished', f'打回 {max_pushbacks} 次以后仍没通过检查。'
    elif result['issues'] and all(i.get('code') == 'rule' for i in result['issues']):   # only the user's own checks, the same twice: their words and a check disagree, no AI mends that
        status, why = 'stuck', CLASH.format(checks='、'.join(dict.fromkeys(i['where'] for i in result['issues'])))
    else:
        status, why = 'stuck', '打回以后还是同样的问题，再发同样的话没有用。换一个模型接手，或者把任务拆小。'
    if recorded or status == 'done' and hinted:   # 补记了什么、哪几处只告诉用户，进给用户看的那句结果
        why += f'软件替成员在 导出/交付记录.md 补记了 {"、".join(recorded)}。' * bool(recorded) + f'这里没让成员改，先跟你说一声：{"；".join(hinted)}。' * bool(status == 'done' and hinted)
    reminders = [c['reminder'] for c in result.get('checks', []) if c.get('reminder')]
    if status == 'done' and reminders:
        turn = dict(turn, reply=put_right(turn['reply'], len(reminders)))
        replies = [*replies[:-1], (replies[-1][0], turn['reply'])] if replies else replies
        over = '。回话里说全部通过的地方，以这里为准' if ALL_PASSED.search(turn['reply'] or '') else ''   # 换了说法、软件没敢改的
        aloud.append(dict(said='交付提醒：' + '；'.join(reminders) + over, tell=True))
        why = why.replace('交付通过检查。', '已交付，请核对提醒。')
    owing = [x for x in left if x != LEFT['claimed']]   # that one is told in the chat, with which checks they were (claimed_told)
    above = [] if 'owner' in asking() | {m['sender'] for m in msgs} else sorted(asking() & set(desk.seats))   # only teammates wait for this one: the user is told nothing yet, what he must hear is kept for the end of theirs
    ends = model_kit.side('closing', desk.home, desk.work, card.get('scratch', SCRATCH), dict(places=marks, left=[] if halted else owing, replies=replies, kinds=kinds_of, unchecked=unchecked, said=[said_of(x) for x in aloud], settled=list(LEFT.values()), seat=seat, up=above, seats=list(desk.seats), since=opened_at),
                          other={}, failed=dict(unsure=NOT_LOOKED['said'] * bool(unchecked and not above))) if status == 'done' else {}   # the reasons kept, and what the user is told
    aloud = aloud + [dict(said=x, tell=True) for x in [ends.get('unsure')] if x and x not in map(said_of, aloud)]
    qinfo = (events.quota_state(turn['resets_at'], is_quota=True) if turn.get('resets_at') else desk.quota_reset(info['base'], is_quota=True)) if status == 'quota' else {}
    final = dict(status=status, **({'delivery': turn['delivery']} if turn.get('delivery') else {}), group=events.GROUP[status], why=why + review, rounds=rounds, **({'review': review} if review else {}), pushbacks=pushbacks, reply=ends.get('reply', turn['reply']), cut=turn.get('cut'), issues=result['issues'],
                 changed=seen['changed'], unseen=seen['unseen'], others=desk.coworkers(record), **({'changed_total': seen['total']} if seen.get('total') else {}),
                 delivered=sorted((c for c in seen['changed'] if Path(c).name in (turn['reply'] or '')), key=lambda c: (turn['reply'].find(Path(c).name), c)),   # what its last words hand over, in the order they name it (a card shows the first)
                 session=info.get('session'), seat=seat, base=info['base'],
                 model=info['model'], seconds=round(time.time() - started, 1), detail=turn['detail'], record=record.as_posix(), outside=facts.elsewhere(desk.work, record, base.own, base.keeps_cd), **qinfo, **({'by': by} if by else {}),
                 **({'missed': lost} if status == 'done' and (lost := check.missed(turn['reply']) + model_kit.side('fast_unasked', events.read(record), other=[])) else {}),
                 **({'left': left} if status == 'done' and left else {}), **{k: ends[k] for k in ('reasons', 'no_reason') if ends.get(k)},   # what the last version still owes after the one send-back: with why it stands in the member's own words, or with none given
                 **({'unchecked': unchecked} if status == 'done' and unchecked else {}), **({'told': [said_of(x) for x in aloud]} if status == 'done' and aloud else {}), **({'commands': dict(tried=silent, reached=0)} if silent else {}),   # checks no member could mend, kept for the user; told: what the software says to the user itself
                 **({'hinted': hinted} if status == 'done' and hinted else {}),   # 宽档只告诉用户、没退回的：回话措辞、补记不成的交付记录
                 **({'recorded': recorded} if recorded else {}),   # 软件替成员补记进交付记录的成片
                 parallel=dict(tier=tier_at, temp_most=model_kit.PARALLEL[tier_at][0], plan_most=model_kit.PARALLEL[tier_at][1]),
                 spent=ledger.of_record(record))   # where its time went, from its own record   # done, but its answer says it could not do something (check.missed)
    unlocked(lambda: rules.notice(desk.home, number, seat, busy()))   # a check changed while it worked: the user is told, the job used the one it started with
    if status == 'done' and (unchecked or aloud):   # not checked, and nothing a member can mend: said once, never sent back; what the user is told by the software itself, in one piece
        if ends.get('rest', unchecked):   # but for those told with what is still there
            emit('condition', text='成片里有些地方软件没法核对，请你完整看一遍再用。', live=True)
        log = events.read(desk.home)
        last = max((i for i, e in enumerate(log) if e['kind'] == 'msg' and e.get('sender') == 'owner'), default=-1)
        told = lambda x: any(e['kind'] == 'film.unchecked' and said_of(x) in e['text'] and (x['tell'] == 'once' or i > last)
                             for i, e in enumerate(log))   # noqa: E731   said already since the user last spoke (a member's film handed on by another), or ever (once)
        if words := ''.join(dict.fromkeys(said_of(x) for x in aloud if not told(x))):   # the software's words in the chat, as originals.moved
            desk.emit(desk.home, 'film.unchecked', sender='desk', audience='owner', text=words, job=number, seat=seat)
    if status == 'done' and (text := ends.get('left', '软件核对成片，发现有地方需要你确认，请从头到尾看一遍再用。要改再跟成员说。' * bool(owing and not halted and not above))):
        desk.emit(desk.home, 'film.unchecked', sender='desk', audience='owner', text=text, job=number, seat=seat)   # in the chat, as what the export guard let by: the user hears what the last version still owes, never in the words it went back to the member with
        info['unlisted'] = ends.get('note', '')   # said there in short: the member has the whole list from its next piece of work on, should the user ask for it
    if again and status == 'done' and desk.foreign(turn['reply']):
        emit('condition', text=FOREIGN[1], live=True)
    if status != 'waiting':   # its ending is written by desk.end, after the answers
        facts.unwatch(record)
        rules.TAKEN.pop(str(record), None)
    if turn.get('delivery') != 'unknown' and status not in ('done', 'waiting', 'cancelled') and info.get('session'):   # turned down before it started (a login, a quota); never what the user or a teammate stopped
        if not any(e['kind'] in GOT for e in events.read(record)):
            info['unsent'], info['unsent_jobs'] = '\n\n'.join(p for p in (unsent, *parts, since()) if p), [*late, number]   # none of it reached the model: it goes with the next words, once
        if unheard:   # nor did the opening and what came before: the next words begin a new conversation, which is told it all
            info['session'] = None
    desk.remember()   # what the seat carries to its next piece of work: the card it waits with, how much it was last sent, whether it is owed the opening words
    return final
