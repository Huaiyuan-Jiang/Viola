"""Core v2 CLI transport; compatibility is presentation, never a second state reducer."""
import ctypes
import hashlib
import hmac
import json
import os
import queue
import re
import stat
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
from contextlib import contextmanager
from process_support import ROOT, FLAGS, contain_process, close_job, load, not_allowed, save, rows, watch_job
# 窗口回执的钥匙（见 user_wrote.cjs）：从本进程的环境里拿掉，只交给核心的进程（core_env），桥接起的别的程序拿不到
WINDOW_KEY = os.environ.pop('CREATOR_WINDOW_KEY', '')
SPEND_KEY = os.environ.pop('CREATOR_SPEND_KEY', '')
BROWSER = os.environ.pop('CREATOR_BROWSER', '')   # 内置浏览器的管道和钥匙（shell/browser/host.cjs），同样只交给核心


def listening_view_env():
    if not WINDOW_KEY:
        return dict(os.environ)
    return dict(os.environ, CREATOR_LISTEN_VIEW=hmac.digest(WINDOW_KEY.encode(), b'viola-listening-view-v1', 'sha256').hex())


def listening_args(pick):
    # Only the two button handlers and the signed-in phone pass this separate field.
    if pick is None:
        return []
    if (not WINDOW_KEY or not isinstance(pick, list) or len(pick) != 4 or type(pick[-1]) is not int
            or pick[-1] not in (0, 1)):
        raise ValueError('这次点选没有生效，请在听音卡上重新点选。')
    key = hmac.digest(WINDOW_KEY.encode(), b'viola-listening-v1', 'sha256').hex()
    return ['--listen-click', hmac.digest(key.encode(), json.dumps(pick).encode(), 'sha256').hex()]


def core_env(base=None, users=True):
    """users：这次交进去的话是不是用户本人说的（窗口新旧两种界面、手机、任务板都是）；替别的程序转交的写 False，花钱、发布、发录音就不认它（core/desk/priced.py 的 proof）。"""
    return dict(os.environ if base is None else base, **({'CREATOR_WINDOW_KEY': WINDOW_KEY, 'CREATOR_SPEND_KEY': SPEND_KEY} if WINDOW_KEY else {}), **({'CREATOR_BROWSER': BROWSER} if BROWSER else {}), CREATOR_USERS_OWN='1' if users else '')


import work_words   # 干活记录里「运行了一条命令」换成人话
import telemetry    # 匿名用量统计：每轮结束在后台组装、发送，不挡这里

# 台子活着时，ask/tell 只是把话递给它，核心说递到了（handed）才算。机器忙的时候这一步可能要一两秒，
# 所以最多等这么久；还没回就如实返回 pending，不当成递到了，也不丢掉状态：核心后来回的话 poll 会记进快照的 sends。
# 不等更久，因为桥接是一条线排队处理，等的时候取快照、取消都在后面排着。
HANDOFF_WAIT = 4.0
DESK_UP_WAIT = 15   # 秒：本窗口自己的活还在起台子时，补的一句、答复先等它起来（headless/engine.py 同名同值）
# 让它停下：核心要结束真底座的进程树，机器忙时要好几秒，所以比读状态等得久。和 transport.cjs 的传输期限读同一份 waits.json。
WAITS = json.loads((ROOT / 'shell' / 'waits.json').read_text(encoding='utf-8'))   # ROOT, not __file__: the reverse tests run this source without one
CANCEL_WAIT = WAITS['cancel']

# 一句话里指一个项目里的文件：@「相对项目文件夹的路径」。指过去，不复制；AI 在项目文件夹里干活，按这个路径读原文件。


def ref_paths(text, here):
    """一句话里每个 @「…」 指的路径（按出现先后，不重复）。和核心 core/desk/desk.py 的 pointed() 同一条规则：@「 后面 400 个字以内、同一行里，
    名字里带 」 时（「訪談」第一段.mp4）取到第一个之后在项目里找得到东西的 」（here(路径) 为真）；都找不到取到第一个 」。只有一个 」 时不去看磁盘。"""
    out, at = [], 0
    while (start := text.find('@「', at) + 2) >= 2:
        span = text[start:start + 401].split('\n', 1)[0]
        tries = [span[:i] for i in range(1, len(span)) if span[i] == '」']
        path = (tries[0] if len(tries) == 1 else next((t for t in tries if here(t)), tries[0])) if tries else ''
        if path and path not in out: out.append(path)
        at = start + len(path)
    return out


LIST_MAX = 1000      # 列一个文件夹时一页给这么多项（整个文件夹先排好序，页面要下一页再要），文件夹指纹也只细看这么多项
FIND_ORIGINAL_SECONDS = 0.5   # 指的文件换了编号时，在项目里找原来那个文件最多花这么久（结果记住，同一状态只找一次）
BACKUP_NAME = re.compile(r'(~$|\.(bak|tmp|swp|orig)$|^~)', re.I)   # 编辑器留的备份、临时文件：原文件改成这种名字不算「挪走了」
FIND_MAX = 20000     # 打 @ 搜文件时最多走这么多项
ABOUT_MAX = 256 * 1024   # 文件旁边的来历记录（<名字>.json）最多读这么大
ABOUT_TEXT = 20000       # 来历里的一段字（比如提示词）最多给页面这么长
FIND_TTL = 15.0      # 搜文件用的清单最多用这么多秒
FIND_IDLE = 3.0      # 停手超过这么多秒再打 @，清单重走一遍（刚放进去的文件也找得到）

DELIVERY = dict(message='它这一步做完就会看到。', when='next_tool_or_turn_end',
                interruptsTurn=False, mayRequireExtraRound=True)


def no_answer(code):
    """The core command ended without printing its answer. A normal exit says nothing about delivery; an abnormal one means
    the words most likely did not arrive, so the page keeps them in the box."""
    if code in (0, 2): return dict(status='unconfirmed', why='不确定这句话发出去没有。')
    return dict(status='crashed', why='软件出错，这句话可能没发出去。')


TAKEN = '这句话已经收下了。'


def in_hand(answer):
    """核心命令最后回的话。带着 record 的是一件活的结局：原来的台子刚好关了，这条命令自己起台子把活做了。话早就收下了，活停住、取消、
    崩溃都不是「没送到」：说成没送到，用户会再发一遍，同一件活就做两遍。活怎么结束的，看那件活自己的记录。"""
    return dict(status='started', why=TAKEN) if answer.get('record') else answer


def said_at(folder, text, to=None, question=None, run=''):
    """交话以前记下项目记录写到哪了、这句话是什么、给谁的、答的是几号、是哪一次交的（run）：核心没回话就退出时，从这里往后找它（in_record）。"""
    try: return meta_path(Path(folder), 'events.jsonl').stat().st_size, text, to, question, run
    except FileNotFoundError: return 0, text, to, question, run
    except (OSError, ValueError): return None


def said_by(folder, action, args):
    """同上，args 是交给核心命令的那几样（launch）。"""
    whom = args[args.index('--to') + 1] if action == 'ask' and '--to' in args else args[-2] if action == 'tell' and len(args) > 1 else None
    return said_at(folder, args[-1] if args else None, whom, args[-2] if action == 'answer' and len(args) > 1 else None, args[1] if args[:1] == ('--run',) else '')


def in_record(folder, said):
    """项目记录里有没有这句话：交到某件活手里了就是收下了；写进去了、还没有活接，下次开工会先看到。都没有回 None。"""
    if not said or not isinstance(said[1], str): return None
    start, text, to, question, run = said   # 同样的话可以说给几个人、答几个问题：是给谁的、答的几号也要对上，别的那句到了不算这一句
    # 像密钥的字在记录里是遮过的，原话对不上：记录里带着 run 的认 run，没带的（正在干活的是旧版）才比原话
    same = lambda e: (e['run'] == run if run and e.get('run') else e.get('text') == text) and (str(e.get('re')) == str(question) if question is not None else to is None or e.get('to') == to and not e.get('re'))
    ours = set()
    try:
        with meta_path(Path(folder), 'events.jsonl').open('rb') as f:
            f.seek(start)
            for line in f:
                try: e = json.loads(line)
                except ValueError: continue   # 写到一半的那行
                if not isinstance(e, dict): continue
                if e.get('kind') == 'msg' and e.get('sender') == 'owner' and same(e): ours.add(e.get('id'))
                elif e.get('kind') == 'msg.got' and e.get('id') in ours:
                    if e.get('via') != 'stop': return dict(status='started', why=TAKEN)
                    ours.discard(e['id'])   # 跟着按停的那件活一起收掉的，没有人看过
    except (OSError, ValueError): return None
    return dict(status='noted', why='已记下，它下次开工时会先看到。') if ours else None


def real_allowed(env):
    """Real bases (real models, real quota) only when the app itself asks for them. Automatic tests and window checks never do:
    they set CREATOR_FAKE_ONLY or CREATOR_SMOKE, and either one wins over CREATOR_BASES."""
    return env.get('CREATOR_BASES') == 'real' and env.get('CREATOR_SMOKE') != '1' and env.get('CREATOR_FAKE_ONLY') != '1'


# 加一位、去掉一位、换模型、列能选的模型要核心的新命令（seat、bases --json）。
# 核心还没有时：自查和截图里设 CREATOR_TEAM_STUB=1 用替身，
# 替身只改桥接内存里给页面看的样子，不写任何文件；没设就照实说还不能用。允许真模型的窗口里一律不认替身（不许有靠替身看起来成功的）。
TEAM_STUB = os.environ.get('CREATOR_TEAM_STUB') == '1' and not real_allowed(os.environ)
NOT_YET = '这一版还不能用。'
# 状态词只在 status-words.js 一处定：按两个 /*JSON*/ 记号把那张表读出来，页面和桥接用同一份
STATUS_WORDS = json.loads(re.search(r'/\*JSON\*/(.*?)/\*END\*/', (ROOT / 'shell' / 'status-words.js').read_text(encoding='utf-8'), re.S).group(1))
PILL = STATUS_WORDS['pill']
# 第一次在一个文件夹里干活要先建项目：这一步没成时说清是这一步。
# 读一遍就知道什么没成、话交没交出去；原因接在后面。新建项目那里不用这句（setup 只抛原因，projects.cjs 自己说）。
STEP_PROJECT = '新项目的成员没排好，这句话没发出去。原因：'   # 原来一句里「没成」「没做成」「没交出去」说三遍
STOP_LATER = '话已经交出去了，它一开工就让它停下。'
# 反馈默认只存在用户自己电脑上，送不出去，所以不再叫用户「点反馈告诉我们」，只说他自己能做的事；「这一步」「左下角」也指不到东西
CORE_FAILED = '软件出错了，刚才这件事没做成，项目里的文件都还在。再试一次；还不行就退出软件再打开。'   # 原来只说「运行出错」，详情是 Python 报错原文；原文现在不给人看，只随反馈带走。不点名「重新连接」：这句也摆在检查页、成员面板、看片页这些没有那个按钮的地方，出错条上按钮就在旁边
LATER_SETTLE = 15   # 补发的停交给核心以后，最多再等这么久让状态跟上；过了还在干活，页面照实说没停住


class StepProject(RuntimeError):
    """建项目那一步没成：str 是给发话时看的整句（STEP_PROJECT 开头），reason 只是原因（新建项目那里自己说前半句）。"""
    def __init__(self, reason):
        super().__init__(STEP_PROJECT + reason); self.reason = reason


OTHER_PROJECT = '项目已经换了，这次没有改动。'
# 最近项目的文件夹被改名、挪走、删掉，或者软件没权限在里面写东西。原来落成 CORE_FAILED「项目里的文件都还在，再试一次」，和事实相反。
# 窗口认这句开头（renderer.js 的 FOLDER_GONE）：问用户要不要从最近的项目里去掉它。
GONE_FOLDER = '找不到这个文件夹了，可能被改名、挪走或删掉了。'
NO_RIGHT = '软件没有权限在这个文件夹里写东西，换一个文件夹试试。'
SEAT_EXTRAS = ('resets_at', 'resets_text', 'resume_hint', 'temp', 'role', 'about', 'read_only', 'effort')   # 额度重置、接着做的提示、临时成员、岗位：有就原样给页面
QUOTA_KEYS = ('resets_at', 'resets_text', 'resume_hint')
# 打开项目前先核 .creator 里要读写的每一个路径：解析出来（跟着符号链接、目录联接走完）必须还在项目文件夹里，不然什么都不读不写
META_ESCAPE = '项目里的 .creator 指到了项目文件夹外面（符号链接或目录联接），软件没有打开这个项目，也没有往里写任何东西。'
def take_lock(handle):
    """项目锁（.creator/shell/owner.lock 的第一个字节）：拿到回 True，别的进程拿着回 False。进程没了系统自己放开。"""
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


META_PATHS = ((), ('shell',), ('shell', 'owner.lock'), ('shell', 'refs.jsonl'), ('shell', 'events.jsonl'), ('events.jsonl',), ('project.json',), ('jobs',), ('kit',), ('kit', 'box', 'alive'),
              ('检查',), ('checks',), ('checks', 'drafts'), ('checks.lock',))   # 检查工坊读写的几处也一样：指到项目外的联接不跟


def give_user_folder():
    """把用户文件夹交给本进程和它起的子进程（环境变量 CREATOR_USER_DIR）。定时插件只认这个变量，不自己猜（窗口里的定时到点要做、「定时」一页要读事项）。
    算法和核心 core/events.py 的 _user_folder 一样：已经给了的不动，没给（或给的是空的）就用 %APPDATA% 下的「小薇」，没有 APPDATA 就是 ~/.config 下。"""
    if not os.environ.get('CREATOR_USER_DIR'):
        os.environ['CREATOR_USER_DIR'] = str(Path(os.environ.get('APPDATA') or Path.home() / '.config') / '小薇')
    return os.environ['CREATOR_USER_DIR']


def linked(path):
    """符号链接或目录联接（任何重解析点），按不跟着它走的 lstat 认：Python 3.11 没有 Path.is_junction，也一样认得出。"""
    try: st = os.lstat(path)
    except (OSError, ValueError): return False
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, 'st_file_attributes', 0) & 0x400)   # 0x400：FILE_ATTRIBUTE_REPARSE_POINT


def meta_path(root, *parts):
    """项目根 root（已解析过的真实路径）下 .creator 里的一个路径。它连同中间每一层解析出来都要还在 root 里，否则抛 ValueError(META_ESCAPE)。
    路径还不存在时，按已经存在的那几层解析（中间某层是指到外面的联接照样拦）。"""
    path = Path(root).joinpath('.creator', *parts)
    try: real = path.resolve()
    except (OSError, RuntimeError): raise ValueError(META_ESCAPE) from None
    if real != root and root not in real.parents: raise ValueError(META_ESCAPE)
    return path


def quota_paused(seat):
    """这一位是不是真因为额度停着：上一件活是撞额度结束的，而且现在没在干活。只有这时重置时间和「届时可继续」才给页面。"""
    last = seat.get('last') if isinstance(seat, dict) else None
    last = last if isinstance(last, dict) else {}
    return (last.get('status') == 'quota' or last.get('code') == 'quota') and seat.get('code') in ('idle', 'quota', 'quota_paused')


def quota_only(now):
    """核心给每位都读了一遍底座的额度窗口（没撞额度的也带着重置时间和「届时可继续这项任务」）。只给真撞额度停着的那几位留着；
    项目整体和顶层的那一份换成第一位撞额度停着的，没有就去掉。"""
    if not isinstance(now, dict) or not isinstance(now.get('seats'), list): return now
    paused = [s for s in now['seats'] if quota_paused(s)]
    top = {k: paused[0].get(k) for k in QUOTA_KEYS if k in paused[0]} if paused else {}
    out = {k: v for k, v in now.items() if k not in QUOTA_KEYS}
    out.update(top)
    out['seats'] = [s if quota_paused(s) else {k: v for k, v in s.items() if k not in QUOTA_KEYS} for s in now['seats']]
    if isinstance(now.get('project'), dict): out['project'] = dict({k: v for k, v in now['project'].items() if k not in QUOTA_KEYS}, **top)
    return out
# 桥接不 import 核心（只走命令行和磁盘上的记录）。核心还没有命令行入口的几样（检查工坊、用户偏好、目标卡、素材来历）用一个单独的 Python 进程调一下
# 核心里那一个函数，答案是一行 JSON；做不成时是 {"error": 一句话}。脚本从标准输入给（python -），不拼进命令行。
CORE_PY = r'''
import json, sys
op = sys.argv[1]
a = json.loads(sys.stdin.buffer.read() if op == 'checks.waive' else sys.argv[2])
def go():
    if op == 'checks.list':
        from core.desk import rules; from tools import old_checks; old_checks.install(); state = rules.approval_state(a[0]); return dict(templates=rules.list_templates(a[0]), unapproved=state['unapproved'], approval_version=state['version'])
    if op == 'checks.waive':
        from core.desk import project; from tools import old_checks; old_checks.install(); return project.waive(*a)
    if op == 'checks.approve':
        from core.desk import rules; return rules.approve_checks(a[0], expected=a[1])
    if op == 'checks.toggle':
        from core.desk import rules; return rules.toggle_template(a[0], a[1], a[2])
    if op == 'checks.draft':
        from core.desk import rules; return rules.draft_check_scaffold(a[0], a[1], a[2])
    if op == 'profile':
        from core.desk.memory import UserProfile
        p = UserProfile()
        if a[0] == 'approve': p.approve_preference(a[1])
        elif a[0] == 'reject': p.reject_preference(a[1])
        elif a[0] != 'list': raise ValueError('不认识的操作。')
        keep = ('id', 'text', 'source_project', 'proposed_at')
        return dict(file=str(p.file), approved=p.approved(), pending=[{k: i.get(k) for k in keep} for i in p.pending()],
                    rejected_count=sum(1 for i in p._pool()['items'] if i.get('status') == 'rejected'))
    if op == 'memory':
        from tools import memory_line; return memory_line.call(a[0], a[1] if isinstance(a[1], dict) else {})   # 记忆和确认卡（tools/memory_line.py）
    if op == 'goal':
        from core.desk.memory import read_goal
        g = read_goal(a[0]); return g.to_dict() if g else None
    if op == 'lineage':
        from plugins.assets.main import lineage
        return lineage(a[0], a[1])
    raise ValueError('不认识的操作。')
try: out = go()
except KeyError as e: out = dict(error=str(e.args[0]) if e.args else '没找到。')
except Exception as e: out = dict(error=str(e) or type(e).__name__)
sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode('utf-8'))
'''

RAW = '\x1e'   # 给人看的那句和后台原文之间的记号（页面只认它，不认前面的字：chat.js 的 rawOf）
# 一句出错是不是写给人看的整句：只看有没有汉字不够，程序报错里常带中文路径（默认项目名「新项目 1」）、中文 Windows 自己的报错字，
# 核心转来的 KeyError 只剩一个键（「临时帮手」）。写给人看的：有汉字、有中文标点断句，并且没有程序报错的样子：
# [Errno 13]、[WinError 32]、本机路径（盘符、反斜杠、/Users 这类）、英文的 xxxError、Traceback、Python 的几句固定英文。
# 核心写给人看的话也会用 PermissionError、KeyError 抛出来，所以不看类型看字。
PROGRAM_TEXT = re.compile(r"\[(?:Errno|WinError) ?-?\d+\]|Traceback|\b[A-Za-z_]*(?:Error|Exception)\b|(?<![A-Za-z])[A-Za-z]:[\\/]|\\"
                          r"|(?<![\w.~])/(?:Users|home|tmp|var|private|mnt|Volumes|opt|usr|etc)/|is not in the subpath|codec can't|object is not")


def for_people(text):
    return bool(re.search('[一-鿿]', text) and re.search('[。！？，；：]', text)) and not PROGRAM_TEXT.search(text)


def people(error):
    """一个出错交给页面时的样子：已经分好（带记号 RAW）的、写给人看的整句原样给；别的都当程序报错，换成 CORE_FAILED 那句，
    原文接在记号后面，页面不显示，只随反馈带走。"""
    text = str(error)
    if RAW in text or isinstance(error, (ValueError, RuntimeError)) and for_people(text): return text
    return CORE_FAILED + RAW + f'{type(error).__name__}: {text}'


class CoreFailed(RuntimeError):
    """软件后台（核心）出错了：给人看的只有一句，后台原文接在记号后面，页面不显示，只随反馈带走。"""
    def __init__(self, raw):
        super().__init__(CORE_FAILED + RAW + str(raw).strip()); self.raw = str(raw).strip()


class CoreSlow(RuntimeError):
    """A core command did not answer in time (the machine is busy). Said in plain words; the page can retry."""


def folder_stamp(path, found=None):
    """A short fingerprint of one folder's entries (names, kinds, sizes, modification times), read in one directory listing.
    Changes when anything is added, removed, renamed or rewritten in it. The folder's own modification time is not used:
    on Windows it can lag behind when read through the parent folder, so a new subfolder would not show. Past LIST_MAX entries
    the folder's own modification time and the entry count stand in for the rest, so a huge folder costs no more per refresh.
    The count comes from the same listing (a big folder used to be listed twice every second); `found`, when given, gets every
    entry of that listing, so the file panel's list() does not list the folder again just for the stamp."""
    h, entries, count = hashlib.blake2b(digest_size=8), [], 0
    with os.scandir(path) as it:
        for e in it:
            if e.name.startswith('.'): continue
            count += 1
            if found is not None: found.append(e)
            if len(entries) >= LIST_MAX: continue   # 往后的只数个数
            try: st = e.stat(follow_symlinks=False); entries.append((e.name, e.is_dir(follow_symlinks=False), st.st_size, st.st_mtime_ns))
            except OSError: entries.append((e.name, None, 0, 0))
    for item in sorted(entries): h.update(repr(item).encode('utf-8', 'surrogatepass'))
    if len(entries) >= LIST_MAX:
        try: h.update(repr(('more', os.stat(path).st_mtime_ns, count)).encode())
        except OSError: pass
    return h.hexdigest()


def ref_rows(path):
    """The sent-sentence file marks in .creator/shell/refs.jsonl. Older rows have no 'kind', so this does
    not go through the strict event reader; a broken or half-written line is skipped instead of making the project unopenable."""
    try: lines = path.read_bytes().splitlines(keepends=True)
    except OSError: return []
    out = []
    for line in lines:
        if not line.endswith(b'\n'): continue
        try: row = json.loads(line)
        except ValueError: continue
        if isinstance(row, dict) and isinstance(row.get('text'), str): out.append(row)
    return out


def only_new(value, history, known):
    """When the page says which history it holds and how many entries (known = dict(history=..., count=...)), add only the new
    entries (eventsFrom, eventsNew) and return True; otherwise add the full sorted history (events) and return False."""
    total = len(history['arrival'])
    if isinstance(known, dict) and known.get('history') == history['id'] and isinstance(known.get('count'), int) and 0 <= known['count'] <= total:
        value['eventsFrom'], value['eventsNew'] = known['count'], history['arrival'][known['count']:]
        return True
    if history['sorted'] is None:
        history['sorted'] = sorted(history['arrival'], key=lambda e:(e['t'], e.get('seq', 0), e['id']))
    value['events'] = history['sorted']
    return False


def helpers_of(home, seen):
    """这个项目里来过的临时帮手用的哪家、哪个模型（events.jsonl 里的 seat.spawn），额度页「你的项目在用的」要算上它：
    帮手做完就走了，成员里没有它，可它花了那一家的额度（听写帮手花的是 Antigravity，额度页不列）。
    seen 按文件路径记着上次读到的大小和时间，没变就用上次的，不重读整份记录。读不到回空的。"""
    path = Path(home)/'events.jsonl'
    try: st = path.stat()
    except OSError: return []
    key, mark = str(path), (st.st_mtime_ns, st.st_size)
    if key in seen and seen[key][0] == mark: return seen[key][1]
    out = []
    try:
        with open(path, 'rb') as f:
            for line in f:
                if b'"seat.spawn"' not in line: continue
                try: e = json.loads(line)
                except ValueError: continue
                pair = dict(base=e.get('base'), model=e.get('model'))
                if e.get('kind') == 'seat.spawn' and isinstance(pair['base'], str) and pair not in out: out.append(pair)
    except OSError: return []
    seen[key] = (mark, out)
    return out


def calm(state):
    """Nothing can change by itself: no desk is running and nobody is working (a stale record of an interrupted job keeps counting
    its quiet seconds, so that case is still read every time)."""
    return bool(state) and not state['desk']['alive'] and all(s['code'] in ('idle', 'waiting') for s in state['seats'])


def legacy_latest(state):
    last = state['project'].get('last')
    candidates = [(s['job'], s) for s in state['seats'] if s.get('job') is not None]
    current = max(candidates, default=(0, None), key=lambda pair: pair[0])
    if current[1] and (not last or current[0] > last['job']):
        seat = current[1]
        return dict(state=seat['text'], code=seat['code'], status='waiting' if seat['code'] == 'waiting' else None,
                    group=seat['text'] if seat['code'] == 'waiting' else None, why=seat['line'], line=seat['line'])
    if last:
        return dict(last, group=last['text'], state=last['text'], line=last['text']+'：'+last['why'])
    return None


def legacy_lines(events, names):
    """Render JSON into the old page's format. Never parse core's terminal output."""
    out = []
    for e in events:
        clock = time.strftime('%H:%M:%S', time.localtime(e['t']))
        who = names.get(e['seat'], e['seat'])
        # 核心界面命令第 1 版的「加了一位」「去掉了一位」也在 chat 层，但没有收话人（to）：照软件说的一句排
        if e['layer'] == 'chat' and e.get('kind') in ('seat_added', 'seat_removed'):
            head = f'{clock}    · 软件：你'
        elif e['layer'] == 'chat' and e.get('to') is None:
            # 别的没有收话人的（检查有变化、你放行了检查）：照谁说的一句排。原来按 e['to'] 取，项目里有这种条目时整个快照报错打不开
            head = f'{clock}  {who}：'
        elif e['layer'] == 'chat':
            target = names.get(e['to'], e['to'])
            how = (f'问{target}（{e["msg"]} 号）' if e['kind'] == 'ask' else
                   f'回答{target}的 {e["re"]} 号' if e['kind'] == 'answer' else f'告诉{target}')
            head = f'{clock}  {who} {how}：'
        else:
            head = f'{clock}    · {who}：'
        out.extend((head + e['text']).split('\n'))
    return out


class Handing:
    """正在交的那一句：交给谁（to）。每一句一个，按停时比的是同一句（is）。"""
    __slots__ = ('to',)
    def __init__(self, to): self.to = to


def other_ai():
    """headless/link.py：别的 AI 软件叫小薇的成员干过活的项目，那边记下了是哪几句、谁叫的。用到才 import。读不了就当没有。"""
    if str(ROOT) not in sys.path: sys.path.append(str(ROOT))
    from headless import link
    return link


def new_events(events, known):
    """这一批里还没收过的条目，按时间排好；同一批里重复的编号只要一次（不太会发生的第二条：整批过滤完才记编号，同一条会显示两次）。"""
    seen, out = set(known), []
    for e in events:
        if e['id'] in seen: continue
        seen.add(e['id']); out.append(e)
    return sorted(out, key=lambda e: (e['t'], e.get('seq', 0), e['id']))


# 读状态、读对话（state、timeline）每秒都要（有人干活、台子开着、有被打断的旧活时）。原来每次新起一个 Python，冷起解释器、import 核心，
# 发布包不带 .pyc 时还要从源码重新编译，干活期间一刻不停地在起进程。现在这两样交给一个常驻的读状态进程
# （core_worker.py，跑的是同一个入口，答案逐字一样）；它忙着、起不来、中途断了，就照原来单独起一个进程。闲 WORKER_IDLE 秒关掉，省内存。
WORKER_OPS = ('state', 'timeline')
WORKER_PY = ('checks.list', 'goal', 'profile list', 'memory cards', 'memory list')   # CORE_PY 里只读的几样也交给它（profile 只有 list）；写的照旧单独起进程（常驻进程的设计）
WORKER_IDLE = 30.0
WORKER_BOOT = 60.0   # 新起的常驻读状态进程从起到说 ready 最多等多久；慢电脑上它冷起要好几秒，不算进那一次读的期限（原来算进 5 秒里，超了就结束它，下一个项目又冷起一次）
WORKER_TRIES = 3   # 连着这么多次起来就断（核心有错 import 不了之类），这个桥接就不再用它，一律单独起进程，免得每次白起一个
WORKER_CMD = [sys.executable, '-B', '-m', 'tools.runtime_boot']   # 它替换的就是这一条命令（Bridge.cli 照常给的那样）


def worker_py(op, args):
    """CORE_PY 的这一样能不能交给常驻进程（WORKER_PY）。"""
    return op in WORKER_PY or f'{op} {args[0] if args else ""}' in WORKER_PY


class CoreWorker:
    """桥接里的那一个常驻读状态进程。一次只办一件（几条道同时要时，后来的照原来单独起进程，不排队）。
    argv：怎么起它（无头的假模式先跑只留假底座的那几行）；env：单独起进程时会用的那一份环境，每次都拿来比。"""
    def __init__(self, argv=None, env=None):
        self.proc = self.lines = self.env = None
        self.used, self.failed, self.mu = 0.0, 0, threading.Lock()
        self.hold = False   # 提前起好、还没用过的（warm）：先不按闲置关掉
        self.argv, self.env_of = argv or [sys.executable, '-B', str(ROOT / 'shell' / 'core_worker.py')], env or listening_view_env   # 只办只读的几样，不给窗口的钥匙

    def popen(self, argv, **kw):
        return subprocess.Popen(argv, creationflags=FLAGS, **kw)

    def start(self):
        env = self.env_of()   # 环境变了（比如转写轨道），下一次换一个新的，和单独起进程时一样带着当时的环境
        proc = self.popen(self.argv, cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        lines = queue.Queue()
        def read():
            with proc.stdout:
                for raw in proc.stdout: lines.put(raw)
            lines.put(None)
        threading.Thread(target=read, daemon=True).start()
        self.proc, self.lines, self.env = proc, lines, env

    def close(self, wait=1.0):
        """关掉它：先关标准输入让它自己退，等不到就结束这一个（是本桥接自己起的那个进程）。"""
        proc, self.proc = self.proc, None
        if proc is None: return
        try: proc.stdin.close()
        except OSError: pass
        try: proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            proc.kill(); proc.wait(timeout=5)

    def run(self, args, timeout, script=None):
        """(退出码, 标准输出, 标准错误)，和单独起进程一样；None：忙着、用不了或中途断了，调用方单独起进程再做。超时抛 subprocess.TimeoutExpired。
        script：args 不是核心命令行的参数，是给这段脚本的（python - op 参数，见 CORE_PY）。"""
        if self.failed >= WORKER_TRIES or not self.mu.acquire(blocking=False): return None
        self.hold = False
        try:
            if self.proc is not None and (self.proc.poll() is not None or self.env != self.env_of()): self.close(0)
            fresh = self.proc is None
            if fresh:
                try: self.start()
                except OSError: self.failed += 1; return None
            deadline, proc, lines = time.monotonic() + (WORKER_BOOT if fresh else timeout), self.proc, self.lines   # 新起的先等它说 ready（下面收到 ready 再按 timeout 起算）； 关软件时 stop() 可能在另一条线程里关掉它：这一次只用手上这一个
            try:
                ask = dict(args=[str(a) for a in args], **({'script': script} if script is not None else {}))
                proc.stdin.write((json.dumps(ask, ensure_ascii=False) + '\n').encode('utf-8')); proc.stdin.flush()
            except (OSError, ValueError):   # 写不进去（它退了，或者刚被关掉、管道已关）：照原来单独起进程
                self.close(0); self.failed += fresh; return None
            while True:
                try: raw = lines.get(timeout=max(0.0, deadline - time.monotonic()))
                except queue.Empty:   # 到点了还没答。和单独起的进程超时一样：结束它，报慢
                    self.close(0); raise subprocess.TimeoutExpired(args, timeout) from None
                try: reply = json.loads(raw) if raw is not None else None
                except ValueError: reply = None
                if reply is None:
                    self.close(0); self.failed += fresh; return None
                if reply.get('ready'): deadline = time.monotonic() + timeout; continue
                self.used, self.failed = time.monotonic(), 0
                return reply['code'], reply['out'], reply['err']
        finally:
            self.mu.release()

    def warm(self):
        """提前把它起好（窗口备着下一个项目用的桥接时叫）：跑一次什么都不读的命令，核心的模块就都载进来了。隔一阵再叫一次，它就不会因为没人用自己退。"""
        done = self.run(['--help'], WORKER_BOOT) is not None
        self.hold = done
        return done

    def idle(self):
        """闲了 WORKER_IDLE 秒就关掉（桥接空下来时每 0.1 秒问一次，很便宜）。"""
        if self.hold or self.proc is None or time.monotonic() - self.used < WORKER_IDLE or not self.mu.acquire(blocking=False): return
        try:
            if self.proc is not None and time.monotonic() - self.used >= WORKER_IDLE: self.close()
        finally:
            self.mu.release()


class Bridge:
    def __init__(self, emit, real=False):
        # real=False：只许假底座（测试、验收）。real=True：按项目配置起真底座，新文件夹用核心的默认项目。
        self.real = real is True
        self.emit, self.folder, self.lock = emit, None, None
        self._telemetry = None
        self.raw_events, self.seen = True, set()
        self.runs, self.history, self.sends, self.took = {}, {}, {}, {}
        self.watched, self.found, self.ref_marks = {''}, None, {}
        # 几条道共用一把锁（见 bridge.py serve）：held 一个请求从头拿到尾，等核心子进程时 unlocked 让出；inflight 是正在做的请求有几件
        self.mu = threading.Lock(); self.cv = threading.Condition(self.mu); self.mu_owner = None; self.inflight = 0
        # sending：正在交的那一句（还没交到核心手里）；stop_asked：按停时正在交的是哪一句，交出去之前看到就不交了（见 launch）
        self.sending = self.stop_asked = None
        # stop_later：按停时话已经交出去（交话的命令在跑），可这一位还没开工，核心说没有要停的。记下来，等它一开工就补一次停（见 snapshot）
        self.stop_later = None
        self.team_stub = {}   # 替身（TEAM_STUB）：每个项目文件夹一份 dict(added, removed, changed)
        self.last_note = None
        self.cached_snapshot = None
        self.stopping = False
        self.recent_seen = {}   # 最近项目：路径 -> (核心会读的那几个文件的样子, 上次的 state)
        self.helpers_seen = {}   # 最近项目里来过的临时帮手：events.jsonl 路径 -> ((时间, 大小), [{base, model}])（helpers_of）
        self.worker = CoreWorker()   # 常驻的读状态进程（WORKER_OPS），第一次要读时才起
        give_user_folder()

    @property
    def home(self):
        return self.folder / '.creator'

    @property
    def proc(self):
        return next((r['proc'] for r in self.runs.values()), None)

    @contextmanager
    def held(self):
        """一个请求（或一次 poll）整段拿着锁。"""
        with self.mu:
            self.mu_owner = threading.get_ident(); self.inflight += 1
            try: yield
            finally: self.inflight -= 1; self.mu_owner = None; self.cv.notify_all()

    @contextmanager
    def unlocked(self):
        """等核心子进程时让出锁，别的道照常走。没拿着锁时（测试直接调方法）什么都不做。"""
        mine = self.mu_owner == threading.get_ident()
        if mine: self.mu_owner = None; self.mu.release()
        try: yield
        finally:
            if mine: self.mu.acquire(); self.mu_owner = threading.get_ident()

    @contextmanager
    def aside(self):
        """只读项目里的文件、不碰桥接自己记着的东西、又要做很久的：让出锁，也不算正在做的请求，换项目、关窗口都不等它。"""
        mine = self.mu_owner == threading.get_ident()
        if mine: self.inflight -= 1
        try:
            with self.unlocked(): yield
        finally:
            if mine: self.inflight += 1   # 锁已经拿回来了，held 收尾时再减掉

    def alone(self):
        """换项目之前：等别的请求都做完（它们可能正让着锁在等核心），免得它们接着做的时候项目已经换了。"""
        if self.mu_owner != threading.get_ident(): return
        while self.inflight > 1:
            self.mu_owner = None; self.cv.wait(.05); self.mu_owner = threading.get_ident()

    @contextmanager
    def handing(self, to=None):
        """正在交一句话：从开始到交给核心（或决定不交）。to 是交给谁（None 是说不准交给谁，比如接着做）：按停只拦交给同一位的那句（见 cancel）。"""
        self.sending = token = Handing(to)
        try: yield
        finally:
            if self.sending is token: self.sending = None

    def cli(self, *args):
        # 只给自查和截图（CREATOR_TEAM_STUB=1 时才认）：CREATOR_SLOW_START=秒数 让交话的命令先睡这么久再交给核心，拍真成员开工前准备很久的样子；
        # CREATOR_FAIL_PROJECT=1 让建项目那一步失败，拍「说是哪一步」。平时不设，设了也不碰真模型。
        # 它的报错按 UTF-8 写（单独跑测试、没设 PYTHONIOENCODING 时，按系统编码写出来桥接读不了）
        if TEAM_STUB and args:
            slow = os.environ.get('CREATOR_SLOW_START', '')
            if args[0] in ('ask', 'tell', 'answer') and re.fullmatch(r'\d{1,3}(\.\d+)?', slow):
                return [sys.executable, '-B', '-c', f'import time,runpy;time.sleep({float(slow)});runpy.run_module("core",run_name="__main__",alter_sys=True)', *map(str, args)]
            if args[0] == 'project' and os.environ.get('CREATOR_FAIL_PROJECT') == '1':
                return [sys.executable, '-B', '-c', 'import sys;sys.stderr.reconfigure(encoding="utf-8");sys.stderr.write("（自查故意的）建项目时读不了这个文件夹。");sys.exit(1)']
        return [sys.executable, '-B', '-m', 'tools.runtime_boot', *map(str, args)]

    def query(self, *args, as_json=True, timeout=5):
        try:
            with self.unlocked():
                # 读状态、读对话先交给常驻的读状态进程；它办不了（忙着、没起来、断了）才单独起一个，和原来一样。
                # 只替换照常的那条命令（cli 给的是 python -B -m tools.runtime_boot ...）：cli 被换成别的（自查、测试造慢）时照它单独起
                cmd = self.cli(*args)
                done = self.worker.run(cmd[4:], timeout) if args and args[0] in WORKER_OPS and cmd[:4] == WORKER_CMD else None
                if done is None:
                    result = subprocess.run(cmd, cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, env=core_env(),
                                            creationflags=FLAGS, timeout=timeout, encoding='utf-8', errors='replace')
                    done = result.returncode, result.stdout, result.stderr
        except subprocess.TimeoutExpired:
            raise CoreSlow(f'软件 {timeout} 秒没反应，电脑可能很忙，稍后再试。') from None
        code, stdout, stderr = done
        if code not in (0, 2):
            try:   # 核心自己用人话说了项目哪里不对（设置文件坏了、名字被占了）：这句是给人看的，不藏在「再试一次」后面（无头模式也这样说）
                said = json.loads(stdout)
                said = str(said.get('error') or '') if isinstance(said, dict) else ''
            except (ValueError, TypeError):
                said = ''
            if said and for_people(said):
                raise ValueError(said)
            raise CoreFailed((stderr or stdout or '')[-600:])   # 读不出的字换成问号：读报错本身不能再出错（见过 'NoneType' 那句）
        if not stdout.strip():
            raise RuntimeError('软件没有回应，请再试一次。')
        return json.loads(stdout) if as_json else stdout.splitlines()

    def note(self, kind, **fields):
        path = meta_path(self.folder, 'shell', 'events.jsonl')
        path.parent.mkdir(parents=True, exist_ok=True)
        note = dict(t=time.time(), kind=kind, seat='shell', **fields)
        with path.open('a+b') as f:
            # 上次写到一半软件就没了（断电、被结束），文件末尾留着没有换行的半行：先去掉它再接着写，不然新的一条拼在它后面成了坏行，
            # 这个项目从此打不开（rows 读到坏行就报错）。读的人本来就不认没写完的最后一行，去掉它不少任何一条。项目锁在本窗口手里，没有别人同时写
            end = f.seek(0, os.SEEK_END)
            if end:
                f.seek(max(0, end - 65536)); tail = f.read()
                if not tail.endswith(b'\n'):
                    cut = tail.rfind(b'\n')
                    if cut >= 0 or end <= 65536: f.truncate(end - len(tail) + cut + 1)
                    else: f.write(b'\n')   # 半行比 64 KB 还长：不往前找了，补个换行让它自成一行
            f.write((json.dumps(note, ensure_ascii=False)+'\n').encode('utf-8'))
        self.last_note = note  # snapshot reads this instead of re-reading the whole file every second

    def same_folder(self, folder):
        """页面发话时显示的项目还是不是桥接现在的项目（点了别的项目、还没换过去时按的发送，不能交到新项目里）。"""
        try: return self.folder is not None and Path(folder).resolve() == self.folder
        except (OSError, ValueError, TypeError): return False

    def select(self, folder, raw_events=True, name=None):   # name：新建项目时用户起的名字，建的时候一起写进去
        try: target = Path(folder).resolve(strict=True)
        except FileNotFoundError: raise ValueError(GONE_FOLDER) from None
        if not target.is_dir():
            raise ValueError('请选择文件夹。')
        self.alone()
        self.poll()
        if target == self.folder and self.lock and not self.lock.closed:
            self.raw_events = raw_events
            return dict(folder=str(target), mode='real' if self.real else 'fake')
        if self.runs:
            raise ValueError('这个项目还有活在做，暂时不能换项目。')
        # 建文件夹、开锁文件都算写：在任何读写之前，先核 .creator 里要碰的每一个路径都还在项目里（共享项目里的联接不能把锁、日志写到项目外）
        for parts in META_PATHS: meta_path(target, *parts)
        path = meta_path(target, 'shell', 'owner.lock')
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            meta_path(target, 'shell', 'owner.lock')   # 建的工夫被换成联接：再核一次
            handle = path.open('a+b')
        except PermissionError as error: raise ValueError(not_allowed(error, target) or NO_RIGHT) from None
        # 打开的就是项目里那一个文件（不是开的一瞬间被换成指到外面的）：先比对再写那一个字节
        try: same = os.path.samestat(os.fstat(handle.fileno()), os.stat(meta_path(target, 'shell', 'owner.lock')))
        except (OSError, ValueError): same = False
        if not same:
            handle.close(); raise ValueError(META_ESCAPE)
        handle.write(b'0'); handle.flush(); handle.seek(0)
        carry = None
        if not take_lock(handle):
            handle.close()
            handle, carry = self.from_agent(target)   # 别的 AI 的接入后台拿着它：请它让出来（忙着就停下、换到这里接着做）
        if self.lock:
            self.stop_telemetry()
            self.lock.close()
        self.folder, self.lock, self.seen, self.raw_events, self.sends, self.took = target, handle, set(), raw_events, {}, {}
        self.watched, self.found = {''}, None
        self.ref_marks, self.ref_versions = {}, {}
        for mark in ref_rows(self.home/'shell'/'refs.jsonl'):
            self.remember_refs(mark)
        self.cached_snapshot = None
        starts, ends = {}, set()
        notes = rows(self.home/'shell'/'events.jsonl')
        self.last_note = notes[-1][1] if notes else None
        for _, event in notes:
            if event['kind'] == 'shell.start': starts[event['run']] = event
            if event['kind'] == 'shell.end': ends.add(event['run'])
        for run in starts.keys()-ends:
            self.note('shell.end', run=run, status='interrupted', why='软件上次意外关了，那件活不确定做完没有。')
            # This marker belongs to the dead bridge protected by its kill-on-close job.
            if starts[run].get('mayOwnDesk', True) or sys.platform == 'darwin' and starts[run].get('pid') == self.desk_pid():   # 苹果：接着起台子的那条也认（took_over），不然要等它的心跳过期，三十秒打不开项目
                meta_path(target, 'kit', 'box', 'alive').unlink(missing_ok=True)
        self.emit(dict(type='reset', folder=str(target)))
        self.poll()
        if self.real and not (self.home/'project.json').exists():
            # 进来第一眼就要看到这个项目有谁：先建好核心的默认项目（只写配置，不起模型）。建不成也照样打开，发话时再试并说清原因。
            try: self.prepare(name)
            except Exception as error: self.note('shell.note', why='新项目没建好：' + str(error)[:300])
        elif self.real and (self.home/'默认交付检查_没开完.json').exists(): self.default_checks()   # 新建时没开成的那几条，这次补上
        if carry:   # 别的 AI 那边做到一半的活停在那边了：在这里接着做，用户眼前就看得到
            try:
                link = other_ai()
                # 后台先记了「换手」才放开项目，这里在交话前一刻看用户有没有在首页停过这几件：停过就不接着做，记一笔（headless/outside_stop.py 在等这一笔）
                if link.called_off(link.marks(target)): link.mark(target, 'kept')
                else: self.ask(carry, shown=link.HANDOVER_SHOWN)   # 这段话是说给成员听的，对话里只显示一句短的
            except Exception as error: self.note('shell.note', why='接着做没交出去：' + str(error)[:300])
        return dict(folder=str(target), mode='real' if self.real else 'fake')

    def from_agent(self, target):
        """项目锁在别的进程手里。是别的 AI 的接入后台（headless/agent_host.py）拿着的，请它让出来：闲着就直接放；在干活就停下、放开，
        回一句让这里接着做的话。等它放开再拿锁（最多十秒）。不是它拿着的（另一个窗口），照原来说。回 (锁文件, 接着做的话或 None)。"""
        try: import agent_letgo
        except ImportError: from shell import agent_letgo   # loaded by headless (headless/common.py load_bridge_module): the repository root is on the path
        got = agent_letgo.let_go(str(target))
        if not got or not got.get('released'):
            who = got.get('who') if got else None
            if got and got.get('busy'):   # the service has it (working or still opening it); who: the program that asked, when it is known
                raise ValueError(f'{who} 正在用这个项目，等一会儿再打开。' if who else '小薇正在别处用这个项目，等一会儿再打开。')
            raise ValueError('另一个窗口正在使用这个项目。')
        path = meta_path(target, 'shell', 'owner.lock')
        for _ in range(40):
            handle = path.open('a+b')
            try: same = os.path.samestat(os.fstat(handle.fileno()), os.stat(meta_path(target, 'shell', 'owner.lock')))
            except (OSError, ValueError): same = False
            if not same:
                handle.close(); raise ValueError(META_ESCAPE)
            if not os.fstat(handle.fileno()).st_size: handle.write(b'0'); handle.flush()   # the lock byte, written once
            handle.seek(0)
            if take_lock(handle): return handle, got.get('carry_on') if isinstance(got.get('carry_on'), str) else None
            handle.close(); time.sleep(0.25)
        raise ValueError('另一个窗口正在使用这个项目。')

    def open_project(self, folder, raw_events=True, legacy=True, known=None):
        """选中一个项目并马上取它的第一份快照，在同一件请求里做完：主进程原来分两次要，两次之间别的选择插进来，打开 A 会拿回 B 的快照。"""
        picked = self.select(folder, raw_events)
        return dict(picked, snapshot=self.snapshot(known=known if isinstance(known, dict) else None, legacy=legacy))   # known：页面手上已经有的对话，只给新来的

    def transcribe_mode(self, mode):
        """设置页选的转写轨道（timed 带毫秒时间、text 纯文字）：放进桥接自己的环境，之后起的核心、插件进程都带着 CREATOR_TRANSCRIBE_MODE。"""
        if mode not in ('timed', 'text'): raise ValueError('转写只有 timed（带时间）和 text（纯文字）两种。')
        os.environ['CREATOR_TRANSCRIBE_MODE'] = mode
        return dict(ok=True, mode=mode)

    def state(self, folder=None):
        target = Path(folder) if folder is not None else self.folder
        if target is None: raise ValueError('先选项目文件夹。')
        target = target.resolve(strict=True)
        if not target.is_dir(): raise ValueError('项目路径不是文件夹。')
        home = target/'.creator'
        has_cfg = (home/'project.json').exists()
        if not has_cfg and not (home/'kit'/'box'/'alive').exists(): return None
        got = self.query('state', target)
        return got if has_cfg or (got and (got.get('desk') or {}).get('alive')) else None

    def recent_states(self, folders):
        if not isinstance(folders, list) or len(folders) > 3:
            raise ValueError('最近项目最多三个。')
        out = []
        for folder in folders:
            try:
                # 和当前项目的快照一样：台子不在、没人在干活、核心读的那几个文件都没变，就用上一次的，不再起核心（首页每 5 秒、
                # 窗口在后面时提醒每 10 秒都会来查最近三个项目，一次要起三个核心进程）。
                home = Path(folder).resolve(strict=True) / '.creator'
                mark, seen = self.quiet_mark(home), self.recent_seen.get(str(home))
                if seen and seen[0] == mark and calm(seen[1]): now = seen[1]
                else:
                    now = self.state(folder)
                    if now: self.recent_seen[str(home)] = (mark, now)
                now = quota_only(now)
                out.append(dict(folder=folder, **self.asked_elsewhere(folder, now), state=now, names=now['names'] if now else {}, helpers=helpers_of(home, self.helpers_seen),
                                project=now['project'] if now else None,
                                for_owner=now['for_owner'] if now else [],
                                pendingOwnerCount=len(now['for_owner']) if now else 0))
            except FileNotFoundError:
                out.append(dict(folder=folder, state=None, pendingOwnerCount=None, missing=True, error=GONE_FOLDER))   # 文件夹不在了：首页、左栏照实写，不说读不出来
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
                out.append(dict(folder=folder, state=None, pendingOwnerCount=None, error=str(error)))
        return out

    def asked_elsewhere(self, folder, now):
        """首页那一行：正在干的活是别的 AI 软件叫的，回 {outside: {who, jobs}}：who 是它自己报的名字（没报是空的），jobs 是它叫的那几件（活的编号），用户自己叫的不在里面。那家软件没叫过活的项目什么都不带。"""
        try:
            link = other_ai(); got = link.marks(folder)
            if not got: return {}
            return dict(outside=link.asked_by(folder, got, now.get('seats') or []) if now and now['project'].get('code') == 'working' else None)
        except Exception: return {}   # 记录读不出来：这一行不画，项目照常

    def plan_peek(self, folders):
        """计划视图样张的首页那一版：每个最近项目的 state 和对话层、每件活的开工和结束（只读，调核心 state 和 timeline）。
        每次都读全部历史，所以只在首页开着样张时、隔几秒调一次。"""
        if not isinstance(folders, list) or len(folders) > 3:
            raise ValueError('最近项目最多三个。')
        out = []
        for folder in folders:
            try:
                seen = self.state(folder)
                line = self.query('timeline', str(Path(folder)), '--json')
                keep = [e for e in line.get('events', []) if e.get('layer') == 'chat' or e.get('kind') in ('start', 'end')]
                out.append(dict(folder=folder, state=seen, events=keep))
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
                out.append(dict(folder=folder, state=None, events=[], error=str(error)))
        return out

    def timeline(self, after=None):
        args = ['timeline', self.folder, '--json']
        if after is not None: args += ['--after', after]
        return self.query(*args)

    def snapshot(self, force=False, known=None, legacy=True):
        """Everything the page shows. Idle cost must not grow with the history: core's timeline is read from the last cursor,
        and when the page says how many events it already has (`known` = dict(history=..., count=...)) only the new ones are
        sent (`eventsNew`, starting at `eventsFrom`). Without `known` the full history comes back as before (`events`, `timeline`).
        `legacy=False` (the window asks so, it reads `events` only) leaves out the two old copies of a full history: `timeline`,
        the old page's text lines, and `timelineDelta`, the events new in this call; a long project's first snapshot was sent three times over."""
        if not self.folder: raise ValueError('先选项目文件夹。')
        self.poll()
        key = str(self.folder)
        history = self.history.get(key)
        if history is None:
            history = self.history[key] = dict(id=uuid.uuid4().hex, arrival=[], ids=set(), cursor=None, sorted=None, lines=None)
        # 台子不在、没有人在干活、核心会读的那几个文件都没变：核心的回答不会变，不再调核心（它要读全部消息和每件活的目录）。
        mark, stale = self.quiet_mark(), None
        # 本窗口起的活还在跑时不走这条近路：刚交出去那一下读到的是「都空闲」，台子起来、成员开工以后这几个文件不一定变，
        # 页面就一直以为Viola空闲（成员栏、退出时问的那句都写不出是谁在干活）。
        if mark == history.get('mark') and calm(history.get('now')) and not self.runs:
            delta, now = dict(events=[], cursor=history['cursor']), history['now']
        else:
            try:
                # 先问状态、再问记录：两次之间活可能干完。先问记录的话，会拿到「状态说空闲、回话还没读进来」，
                # 页面上Viola空闲了、对话里却没有它的回话，要等下一秒。先问状态：状态说空闲，回话在这之前就记下了，后问的记录里一定有。
                now = self.state()
                has_log = (self.home/'project.json').exists() or (self.home/'events.jsonl').exists()
                delta = self.timeline(history['cursor']) if has_log else dict(events=[], cursor=None)
            except (subprocess.TimeoutExpired, RuntimeError, ValueError) as error:  # CoreSlow 是 RuntimeError
                # 真模型干活时机器可能很忙，核心偶尔一秒答不上来：已经有上一次的状态就先给它，并如实说这一下没读到，下一秒再读；
                # 不让页面整个变成出错、点不了「让它停下」。从没读到过才算真出错；配置暂时读不到时仍尽量补读对话时间线，免得答复卡在记录里。
                if 'now' not in history: raise
                now = history['now']
                delta = dict(events=[], cursor=history['cursor'])
                if isinstance(error, ValueError):
                    try:
                        has_log = (self.home/'project.json').exists() or (self.home/'events.jsonl').exists()
                        if has_log: delta = self.timeline(history['cursor'])
                    except (subprocess.TimeoutExpired, RuntimeError, ValueError):
                        pass
                why = str(error).strip() if isinstance(error, ValueError) else ''
                stale = '状态暂时没更新，先显示上一次的。' if isinstance(error, (subprocess.TimeoutExpired, CoreSlow)) else (why or '没读到最新状态，先显示上一次的。')
            else:
                history['mark'], history['now'] = mark, now
        fresh = new_events(delta['events'], history['ids'])
        if fresh: work_words.describe(self.home, fresh)   # 「运行了一条命令」写成在做什么、命令开头
        if fresh:
            history['arrival'].extend(fresh)
            history['ids'].update(e['id'] for e in fresh)
            history['sorted'] = history['lines'] = None
        history['cursor'] = delta['cursor']
        now = quota_only(now)   # 没撞额度的成员不带重置时间和「届时可继续」
        names = now['names'] if now else {}
        members = self.seat_extras(now['seats']) if now else []
        if self.team_stub.get(key): members, names = self.stub_view(self.team_stub[key], members, names)
        working = dict(working=[dict(s) for s in members if s.get('job') is not None], for_owner=now['for_owner']) if now else dict(working=None, for_owner=None)
        stop_later = self.later_stop(key, members)
        # 资源管理器：只看页面展开过的那几个文件夹的修改时间（文件夹里加、删、改名时会变），不随文件个数涨。
        tree = {}
        for rel in sorted(self.watched):
            try: tree[rel] = folder_stamp(self.inside(rel))
            except (OSError, ValueError): tree[rel] = None
        total = len(history['arrival'])
        # 项目名：核心有了项目名（rename，state 里的 project.name）就用它，没有就是文件夹名
        pname = now['project'].get('name') if now and isinstance(now.get('project'), dict) else None
        value = dict(folder=key, name=pname if isinstance(pname, str) and pname.strip() else self.folder.name, seats=[s['seat'] for s in members],
                     state=now, names=names, seatStates=members, project=now['project'] if now else None,
                     desk=now['desk'] if now else None, for_owner=now['for_owner'] if now else [],
                     pendingOwnerCount=len(now['for_owner']) if now else 0,
                     working=working, latest=legacy_latest(now) if now else None,
                     historyId=history['id'], eventTotal=total, cursor=history['cursor'],
                     tree=tree, initialized=now is not None, stale=stale, process=self.last_note, sends=dict(self.sends),
                     busy=bool(self.runs), ownedPid=self.proc.pid if self.proc else None,
                     canSend=True, capabilities=dict(sendWhileWorking=True, interruptTurn=False, cancel=True, resume=True),
                     delivery=DELIVERY, timelineFormat='core-json-compat-text', stopLater=stop_later,
                     scope=dict(writable=self.folder.name, mode='folder-only'))
        marks = self.not_the_users(history)
        if marks: value['outside'] = marks
        if self.took: value['took'] = list(self.took)   # 自己起台子的那几句，已经进了项目记录的（launch 的 unseen）
        # Revision changes only when something the page shows changed; the history is represented by its length, so the
        # comparison does not walk the history.
        previous = self.cached_snapshot
        revision = previous['revision'] if previous and {k:v for k,v in previous.items() if k != 'revision'} == value else time.time_ns()
        value['revision'] = revision
        self.cached_snapshot = dict(value)
        if not only_new(value, history, known) and legacy:
            value['timelineDelta'] = fresh
            if history['lines'] is None or history['lines'][0] != names:
                history['lines'] = (names, legacy_lines(history['sorted'], names))
            value['events'], value['timeline'] = history['sorted'], history['lines'][1]
        return value

    def not_the_users(self, history):
        """对话里哪几句不是用户说的、哪一次停不是用户按的：别的 AI 软件交代的、换到窗口接着做的（headless/link.py outside）。没有别的 AI 叫过活的项目回空的。"""
        try:
            link = other_ai(); got = link.marks(self.folder); key = (len(history['arrival']), len(got), got[-1]['at'] if got else 0)
            if history.get('outsideKey') != key or any(m['kind'] == 'moving' for m in history['outside'].values()):   # 刚停下、还没说接着做的那几秒会变，每次重算
                history['outsideKey'], history['outside'] = key, link.outside(got, history['arrival'])
            return history['outside']
        except Exception: return {}

    def inside(self, rel):
        """A path inside the project folder from a project-relative path; never outside it, never into hidden folders."""
        if not self.folder: raise ValueError('先选项目文件夹。')
        if not isinstance(rel, str) or len(rel) > 400 or '\x00' in rel: raise ValueError('路径无效。')
        parts = [p for p in rel.replace('\\', '/').split('/') if p not in ('', '.')]
        if any(p == '..' or p.startswith('.') for p in parts): raise ValueError('路径不在项目文件夹里。')
        path = self.folder.joinpath(*parts)
        base = self.folder.resolve()
        real = path.resolve()
        if real != base and base not in real.parents: raise ValueError('路径不在项目文件夹里。')
        return path

    def list(self, rel='', offset=0, limit=LIST_MAX):
        """One page of one folder of the project, for the file panel: the whole folder is sorted first (folders first, then
        files by name), then items [offset, offset+limit) are returned with the total, so every entry can be reached page by
        page however big the folder is. Opening a folder also starts watching it, so the snapshot can say when it changed."""
        path = self.inside(rel)
        if not path.is_dir(): raise ValueError('这个文件夹不在了。')
        offset = max(0, int(offset or 0)); limit = max(1, min(int(limit or LIST_MAX), LIST_MAX * 5))
        found = []
        stamp = folder_stamp(path, found)   # 列和指纹用同一次目录列表：不再为了指纹把整个文件夹再列一遍，指纹也正好对得上列出来的这些
        names = []
        for e in found:
            try: names.append((not e.is_dir(), e.name.casefold(), e))
            except OSError: continue
        # 名字里的数字按大小排（镜头2 在 镜头10 前面），和资源管理器一样；数字和字分开比，不会拿数和字去比
        names.sort(key=lambda x: (x[0], [(0, int(p), p) if i % 2 else (1, p) for i, p in enumerate(re.split(r'(\d+)', x[1]))]))
        prefix = rel.strip('/').replace('\\', '/') + '/' if rel.strip('/') else ''
        items = []
        for not_dir, _, e in names[offset:offset + limit]:
            try: st = e.stat()
            except OSError: continue
            items.append(dict(name=e.name, path=prefix + e.name, dir=not not_dir, size=None if not not_dir else st.st_size, mtime=st.st_mtime))
        clean = '/'.join(p for p in rel.replace('\\', '/').split('/') if p)
        if len(self.watched) < 64: self.watched.add(clean)
        # 下一页从扫到哪里接着来（next_offset）：中间有读不了的条目被跳过时，游标照样往前走，不按拿到的条数算，免得重复、卡在同一页
        scanned = min(len(names), offset + limit)
        return dict(path=clean, items=items, offset=offset, next_offset=scanned, total=len(names), more=max(0, len(names) - scanned), stamp=stamp)

    def exists(self, rel=''):
        """Whether a project-relative path is a file or folder inside the project (for opening it with the default program)."""
        try: path = self.inside(rel)
        except ValueError: return dict(exists=False, dir=False)
        return dict(exists=path.exists(), dir=path.is_dir())

    # 看来历这一栏先关掉：来历记录的内容还没核对可靠（记录里的话会被当成事实、写坏的金额会卡住窗口）。
    # 核对可靠以前，桥接一律不读来历记录；改回 False 就恢复。
    ABOUT_OFF = True

    def record_of(self, rel):
        """(the file, what its record says) for a file with a record beside it named <name>.json whose 文件 is that name, as the
        gen plugin writes for what it makes; (path, None) when there is none or it cannot be read.
        The record may come from someone else's project folder: it is read as data only, capped, and nothing in it is run."""
        path = self.inside(rel)
        side = path.with_name(path.name + '.json')
        try:
            if not path.is_file() or side.stat().st_size > ABOUT_MAX: return path, None
            data = json.loads(side.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError): return path, None
        return path, data if isinstance(data, dict) and data.get('文件') == path.name else None

    def about(self, rel=''):
        """Where a file came from, for the panel that opens when the owner clicks it; None when the file has no record."""
        if self.ABOUT_OFF: return None
        path, data = self.record_of(rel)
        if data is None: return None
        text = lambda v, cap=ABOUT_TEXT: v[:cap] if isinstance(v, str) else ''
        price, approval = data.get('花费'), data.get('同意')
        price = dict(amount=price.get('amount') if isinstance(price.get('amount'), (int, float)) and not isinstance(price.get('amount'), bool) else None,
                     unit=text(price.get('unit'), 40), how=text(price.get('how'), 400), complete=price.get('complete') is True) if isinstance(price, dict) else None
        approval = dict(by=text(approval.get('by'), 40), said=text(approval.get('said'), 2000)) if isinstance(approval, dict) else None
        params = data.get('参数') if isinstance(data.get('参数'), dict) else {}
        refs = data.get('参考') if isinstance(data.get('参考'), list) else []
        remote = data.get('对方任务号') if isinstance(data.get('对方任务号'), list) else []
        return dict(name=path.name, rel=path.relative_to(self.folder).as_posix(), service=text(data.get('服务'), 200), model=text(data.get('模型'), 200),
                    prompt=text(data.get('提示词')), params=[[text(str(k), 100), text(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False), 400)] for k, v in list(params.items())[:40]],
                    refs=[self.ref_of(r) for r in refs[:40]], price=price, approval=approval, made=text(data.get('生成于'), 40),
                    job=text(data.get('本地任务'), 80), remote=[text(r, 120) for r in remote[:10] if isinstance(r, str)])

    def ref_of(self, raw):
        """One reference file of a record: inside the project (and not hidden) it can be opened by its project path; anywhere else
        it can only be shown in its folder."""
        p = raw.get('path') if isinstance(raw, dict) else raw
        if not isinstance(p, str) or not p.strip() or len(p) > 1000 or '\x00' in p or p.lstrip().startswith(('\\\\', '//')): return dict(name='（记录里写坏了）', rel=None, inside=False, exists=False, where='')
        path = Path(p) if Path(p).is_absolute() else self.folder / p
        try: real, base = path.resolve(), self.folder.resolve()
        except OSError: return dict(name=Path(p).name, rel=None, inside=False, exists=False, where='')
        try: exists = real.is_file()
        except OSError: exists = False
        if base in real.parents:
            rel = real.relative_to(base).as_posix()
            if not any(x.startswith('.') for x in rel.split('/')): return dict(name=real.name, rel=rel, inside=True, exists=exists, where='')
        return dict(name=real.name, rel=None, inside=False, exists=exists, where=str(real.parent))

    def ref_path(self, rel='', index=0):
        """The full path of one reference file of a file's record, to show it in its folder (never to run it)."""
        if self.ABOUT_OFF: raise ValueError('看来历这一版关掉了。')
        _, data = self.record_of(rel)
        refs = data.get('参考') if data and isinstance(data.get('参考'), list) else []
        if type(index) is not int or not 0 <= index < min(len(refs), 40): raise ValueError('这个参考文件不在记录里了。')
        ref = self.ref_of(refs[index])
        if not ref['exists']: raise ValueError('这个参考文件找不到了。')
        return dict(path=str(Path(ref['where']) / ref['name']) if not ref['inside'] else str(self.inside(ref['rel'])))

    def unwatch(self, rel=''):
        clean = '/'.join(p for p in str(rel).replace('\\', '/').split('/') if p)
        if clean: self.watched.discard(clean)
        return dict(ok=True)

    def find(self, query='', limit=40):
        """Files whose path contains the query, for typing @ in the composer. Walks the folder once and keeps the list while
        the owner keeps typing (each keystroke reuses it); after a pause of FIND_IDLE, after FIND_TTL, or when the top folder
        changed, it walks again, so files just added are found. Only runs when the owner types @, never every second."""
        if not self.folder: raise ValueError('先选项目文件夹。')
        now, top = time.monotonic(), folder_stamp(self.folder)
        if not self.found or self.found[0] != self.folder or now - self.found[1] > FIND_TTL or now - self.found[4] > FIND_IDLE or self.found[5] != top:
            names, stack, cut = [], [(self.folder, '')], False
            while stack and not cut:
                path, rel = stack.pop()
                try:
                    with os.scandir(path) as it:
                        for e in it:
                            if e.name.startswith('.'): continue
                            sub = (rel + '/' if rel else '') + e.name
                            try: is_dir = e.is_dir(follow_symlinks=False)
                            except OSError: continue
                            names.append((sub, e.name, is_dir))
                            if is_dir: stack.append((Path(e.path), sub))
                            if len(names) >= FIND_MAX: cut = True; break
                except OSError: continue
            self.found = [self.folder, now, names, cut, now, top]
        self.found[4] = now
        one = (lambda s: unicodedata.normalize('NFC', s)) if sys.platform == 'darwin' else str   # 苹果：é、が、한 这类字在文件名里常是拆开存的，用户打出来的是合着的，先收成一种再比
        q = one(str(query or '')).strip().casefold()
        def rank(item):
            path, name, is_dir = item
            n, p = one(name).casefold(), one(path).casefold()
            return 0 if n.startswith(q) else 1 if q in n else 2 if q in p else 9
        hits = sorted((i for i in self.found[2] if rank(i) < 9), key=lambda i:(rank(i), i[2], len(i[0]), i[0].casefold()))[:max(1, min(int(limit), 100))]
        return dict(items=[dict(path=p, name=n, dir=d) for p, n, d in hits], partial=self.found[3])

    def remember_refs(self, mark):
        text, refs = mark['text'], mark.get('refs') or {}
        self.ref_marks.setdefault(text, refs)
        self.__dict__.setdefault('ref_versions', {}).setdefault(text, []).append(mark)

    def mark_refs(self, text, submit=None):
        """Remember which file each @「…」 in a sent sentence pointed at (its identity on disk), so later the page can tell a
        renamed or deleted file, or a different file now sitting under the same name, from the one that was meant."""
        found, now = {}, time.time()
        for rel in ref_paths(text, self.names_something):
            try: path = self.inside(rel); st = path.stat(); found[rel] = [st.st_ino, st.st_size, st.st_mtime_ns, now]
            except (OSError, ValueError): found[rel] = None
        row = dict(t=now, kind='ref', text=text, refs=found)
        if not submit:
            self.save_refs(row)
            return
        result = submit()
        if result.get('status') == 'pending':
            run = result.get('run')
            if run in self.runs:
                self.runs[run]['ref_row'] = row
            elif self.sends.get(run, {}).get('status') in ('handed', 'started', 'noted', 'done'):
                self.save_refs(row)
        elif result.get('status') in ('handed', 'started', 'noted') and result.get('submitted') is not False:
            self.save_refs(row)
        return result

    def save_refs(self, row):
        if not row['refs']:
            return
        self.remember_refs(row)
        try:
            path = meta_path(self.folder, 'shell', 'refs.jsonl'); path.parent.mkdir(parents=True, exist_ok=True)
            with path.open('a+b') as f:
                end = f.tell()
                if end:
                    f.seek(end - 1)
                    if f.read(1) != b'\n':
                        f.seek(0)
                        tail = f.read().rsplit(b'\n', 1)[-1]
                        with path.with_name(path.name + '.' + uuid.uuid4().hex + '.bak').open('xb') as backup:
                            backup.write(tail)
                        if os.fstat(f.fileno()).st_size != end:
                            raise OSError('引用记录已变化')
                        f.truncate(end - len(tail))
                f.write((json.dumps(row, ensure_ascii=False)+'\n').encode('utf-8'))
        except OSError:
            self.note('shell.note', why='素材记录未保存，请核对附件。')

    def refs(self, texts):
        """For each sentence, whether every file it points at is still the one it meant: ok (unchanged), edited (the same file,
        changed in place), rewritten (a new file was written at that path after the sentence was sent and the original is gone:
        an editor's save through a temporary file, or deleted and created again), replaced (the original was renamed or moved
        elsewhere in the project, or a file whose content predates the sentence was moved or copied in), missing (nothing at that
        path; absent when there was no such file when the sentence was sent either) or outside (not a path in this project)."""
        out = {}
        for request in list(texts or [])[:300]:
            text = request.get('text') if isinstance(request, dict) else request
            if not isinstance(text, str): continue
            key, marks, states = text, self.ref_marks.get(text, {}), {}
            if isinstance(request, dict) and isinstance(request.get('at'), (float, int)):
                key = request.get('key') if isinstance(request.get('key'), str) else text
                choices = (r for r in getattr(self, 'ref_versions', {}).get(text, [])
                           if isinstance(r.get('t'), (int, float)) and round(r['t'], 3) <= round(request['at'], 3))
                marks = max(choices, key=lambda r:r['t'], default={}).get('refs', marks)
            # 发话时记下的就照那时认出来的（核心交给 AI 时也是那一刻认的）；没记过的（AI 的回话、旧的话）照现在项目里有什么认
            for rel in (list(marks) if text in self.ref_marks else ref_paths(text, self.names_something)):
                try: path = self.inside(rel); st = path.stat()
                except ValueError: states[rel] = 'outside'; continue
                except OSError: states[rel] = 'absent' if rel in marks and marks[rel] is None else 'missing'; continue   # 发话时就没有，和核心对 AI 的说法一致
                states[rel] = self.ref_state(path, st, marks.get(rel))
            out[key] = states
        return out

    def names_something(self, rel):
        """@「…」 里的这一截在项目里找不找得到东西，和核心 facts.ident 不是 None 的几种一样：有这个文件或文件夹、出了项目、读不了都算；只有「没有」不算。"""
        if not self.folder: return False
        if os.path.isabs(rel): return True
        try: (self.folder / rel).stat(); return True
        except (FileNotFoundError, NotADirectoryError): return False
        # 系统不收的名字（Windows 上带 * ? " < > | 的，报 WinError 123；名字里有空字符的报 ValueError）不可能是项目里的文件，当没有：
        # 不然 @「不在的文件」后面同一行还有「…」时，小块会把后半句吞进去，显示成一个很长的「找不到了」
        except OSError as error: return getattr(error, 'winerror', None) != 123
        except ValueError: return False

    def ref_state(self, path, st, mark):
        if not mark or not mark[0] or not st.st_ino: return 'ok'
        if mark[0] == st.st_ino: return 'ok' if (st.st_size, st.st_mtime_ns) == (mark[1], mark[2]) else 'edited'
        sent = mark[3] if len(mark) > 3 else None
        # 修改时间早于发话：这份内容发话前就有，是别的文件挪进来或拷进来（Windows 拷贝、改名都保留修改时间）。
        # 不看创建时间：NTFS 会把被顶掉的那个名字的创建时间转给新顶上来的文件（实测），分不出来。
        if sent is None or st.st_mtime < sent - 1: return 'replaced'
        key = (str(path), st.st_ino, st.st_size, st.st_mtime_ns, mark[0])   # 找原文件只在文件又变了时做一次
        cache = self.__dict__.setdefault('ref_cache', {})
        if key not in cache:
            if len(cache) >= 2000: cache.pop(next(iter(cache)))
            cache[key] = 'replaced' if self.original_elsewhere(path, mark[0]) else 'rewritten'
        return cache[key]

    def original_elsewhere(self, path, ino):
        """Whether the file that was meant (by its file id) still exists under another name in the project: renamed or moved
        away, so what sits at the path now is a different file. Looks in the same folder first, then the rest of the project,
        for at most FIND_ORIGINAL_SECONDS. Editor backup names (name~, .bak, .tmp, ~...) do not count."""
        end = time.monotonic() + FIND_ORIGINAL_SECONDS
        def look(folder, deeper):
            try:
                with os.scandir(folder) as it:
                    for e in it:
                        if e.name.startswith('.') or time.monotonic() > end: continue
                        try:
                            if e.is_dir(follow_symlinks=False): deeper.append(Path(e.path))
                            elif e.inode() == ino and not BACKUP_NAME.search(e.name): return True
                        except OSError: pass
            except OSError: pass
            return False
        if look(path.parent, []): return True
        stack = [self.folder]
        while stack and time.monotonic() < end:
            if look(stack.pop(), stack): return True
        return False

    def talk(self, known=None):
        """What the window for the agents' own conversation needs. Served from the history the main window already keeps
        fresh, so it never calls core; only new entries go out when the window says how many it has."""
        if not self.folder: raise ValueError('先选项目文件夹。')
        history = self.history.get(str(self.folder))
        if history is None:
            self.snapshot(); history = self.history[str(self.folder)]
        last = self.cached_snapshot or {}
        total = len(history['arrival'])
        value = dict(historyId=history['id'], eventTotal=total, names=last.get('names') or {}, seats=last.get('seats') or [],
                     projectName=self.folder.name, folder=str(self.folder), revision=f"{history['id']}:{total}:{json.dumps(last.get('names') or {}, sort_keys=True)}")
        only_new(value, history, known)
        return value

    def quiet_mark(self, home=None):
        """What core's state and timeline read while no desk is running: the heartbeat, the project config, the message log and
        the job folders. A few stat calls, independent of how long the history is."""
        out, home = [], home or self.home
        for path in (home/'kit'/'box'/'alive', home/'project.json', home/'events.jsonl', home/'jobs'):
            try: st = path.stat(); out.append((st.st_mtime_ns, st.st_size))
            except OSError: out.append(None)
        return tuple(out)

    def setup(self, name=None):
        """新建项目：文件夹刚建好，马上按核心的默认一组建项目（和第一次发话时一样，见 prepare），页面一进来就看得到有谁。
        name 也交给核心存成项目名（核心：单独的 rename 命令）。核心还没有 rename 时不用管：名字就是文件夹名。
        改名没成不算新建失败（文件夹名已经是这个名字），不往外抛。"""
        try: self.prepare(name or self.folder.name)
        except StepProject as error: raise RuntimeError(error.reason) from None
        if name and (self.settings() or {}).get('name') != name:   # 选中那一步已经带着名字建好了：不用再起一个进程
            try: self.core_new('rename', self.folder, name, '--json')
            except Exception: pass
        return dict(ok=True)

    def mode_plugins(self, add):
        """首页按模式新建的项目（lite/home-modes.js、lite-host.cjs）：在项目已开的插件上再开几样（比如动画模式开 anim）。只加不减，
        只认 plugins/ 下真有的插件名；已经都开着就什么都不改。做事的是核心的 project --plugins（和建项目同一条路）。"""
        if not isinstance(add, list) or len(add) > 20 or not all(isinstance(n, str) and n.isidentifier() for n in add): raise ValueError('参数不对。')
        add = [n for n in add if (Path(ROOT) / 'plugins' / n / 'plugin.json').is_file()]
        if not self.real: return dict(ok=False, added=[], why='假底座窗口不开插件。')   # fake_only：和 setup 一样只在真窗口做；ok=False 让调用的不再说「用 anim 做」
        try: self.prepare()
        except StepProject as error: raise RuntimeError(error.reason) from None
        have = list((self.settings() or {}).get('plugins') or [])
        more = [n for n in add if n not in have]
        if more: self.core_new('project', str(self.folder), '--plugins', ','.join(have + more))
        return dict(ok=True, added=more)

    def caps(self):
        """核心有哪些新命令：seat（加一位、改一位、去掉一位）、bases --json（能选的模型）、defaults（新项目默认一组）、rename。
        问两次核心的说明（python -m core --help、bases --help），不起模型；问过就记住，核心换了要重开窗口。替身开着时都当有。"""
        if getattr(self, 'caps_seen', None) is not None: return self.caps_seen
        if TEAM_STUB: self.caps_seen = dict(seat=True, bases=True, defaults=False, rename=False, stub=True); return self.caps_seen
        def helptext(*args):
            try:
                with self.unlocked():
                    r = subprocess.run(self.cli(*args), cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, creationflags=FLAGS, timeout=30, encoding='utf-8', errors='replace', env=core_env())
                return r.stdout if r.returncode == 0 else ''
            except (OSError, subprocess.TimeoutExpired): return None
        top = helptext('--help')
        bases = helptext('bases', '--help') if top is not None else None   # 第一次就没问到（多半是电脑忙超时）：不再白等第二次
        if top is None or bases is None: return dict(seat=False, bases=False, defaults=False, rename=False, why='问不到这一版有哪些功能。')   # 没问到不记住，下次再问
        choices = set(re.findall(r'[a-z_]+', (re.search(r'\{([a-z_,]+)\}', top) or [None, ''])[1]))
        self.caps_seen = dict(seat='seat' in choices, bases='--json' in bases, fresh='--fresh' in bases, defaults='defaults' in choices, rename='rename' in choices)
        return self.caps_seen

    def defaults(self):
        """新项目默认的一组：核心有 defaults 就读它（它建新项目时用的就是这份），没有回 None（页面读自带的 默认项目.json，核心那时也只用这份）。"""
        return self.core_new('defaults', '--json') if self.has_defaults() else None

    def has_defaults(self):
        """核心有没有 defaults 命令。问不到（电脑忙，问核心说明超时）不能当成老核心没有：那样页面会悄悄换成软件自带的一组，存的时候也会说「还不能用」"""
        caps = self.caps()
        if caps.get('why'): raise CoreSlow('软件 30 秒没反应，电脑可能很忙，稍后再试。')
        return bool(caps.get('defaults'))

    def defaults_set(self, data):
        """存用户自己的新项目默认一组（核心 defaults set --file）：先写进临时文件交给核心，核心校验、存好、回存好以后读出来的样子；
        有底座在这台电脑上确定用不了时多一个 warning。核心没有这个命令时照实说还不能用。"""
        if not self.has_defaults(): raise ValueError(NOT_YET)
        if not isinstance(data, dict) or not isinstance(data.get('viola'), dict): raise ValueError('参数不对。')
        keep = {k: data[k] for k in ('viola', 'team', 'plugins') if k in data}
        fd, name = tempfile.mkstemp(suffix='.json', prefix='creator-defaults-')
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as f: json.dump(keep, f, ensure_ascii=False)
            out = self.core_new('defaults', 'set', '--file', name, '--json')
            if out is None: raise ValueError(NOT_YET)   # 核心不认这条命令：不能当成存好了
            return out
        finally:
            try: os.unlink(name)
            except OSError: pass

    def defaults_reset(self):
        if not self.has_defaults(): raise ValueError(NOT_YET)
        out = self.core_new('defaults', 'reset', '--json')
        if out is None: raise ValueError(NOT_YET)
        return out

    def core_new(self, *args, timeout=30):
        """调核心的新命令（seat、bases --json）。核心还没有这个命令或参数时回 None；做不成时把核心给用户看的那句话原样抛出。"""
        try:
            with self.unlocked():
                r = subprocess.run(self.cli(*args), cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, creationflags=FLAGS, timeout=timeout, encoding='utf-8', errors='replace', env=core_env())
        except subprocess.TimeoutExpired:
            raise CoreSlow(f'软件 {timeout} 秒没反应，电脑可能很忙，稍后再试。') from None
        if r.returncode == 2 and ('invalid choice' in r.stderr or 'unrecognized arguments' in r.stderr): return None
        try: out = json.loads(r.stdout)
        except ValueError: raise CoreFailed((r.stderr or r.stdout)[-600:]) from None
        if r.returncode != 0 or (isinstance(out, dict) and out.get('error')):
            said = str(out.get('error')) if isinstance(out, dict) and out.get('error') else '没做成，请再试一次。'
            raise ValueError(said) if for_people(said) else CoreFailed(said)   # 核心把程序报错原文放进 error 时，不原样给人看
        return out

    def bases(self, fresh=False, folder=None):
        """能选的底座和模型（核心 bases --json）：ok=False 时 why 照实说为什么列不出来。
        核心存着一份清单；fresh=True 时加 --fresh 让它重查（起底座自己的命令，一两秒，这期间桥接不接别的请求）。"""
        # 核心界面命令第 1 版每次现查、没有 --fresh（带了会被当成不认识的参数）：核心说有才带
        more, mine = ['--fresh'] if fresh and self.caps().get('fresh') else [], ['--folder', folder] if isinstance(folder, str) and folder else []   # folder：现在打开的项目，它自己的设置也算进去
        out = self.core_new('bases', '--json', *more, *mine)
        if out is None and mine: out = self.core_new('bases', '--json', *more)   # 老核心不认 --folder
        if out is None and TEAM_STUB and os.environ.get('CREATOR_BASES_STUB'):
            out = load(Path(os.environ['CREATOR_BASES_STUB'])) or []
        if out is None: return dict(ok=False, bases=[], why='还读不到可选的模型。')
        return dict(ok=True, bases=out)

    def seat_extras(self, seats):
        """核心给的成员状态原样给页面（额度重置、接着做的提示等核心有了就带着）；核心没写、但项目配置里记着的岗位（trade）和临时标记（temp）补上。"""
        try: info = (load(self.home/'project.json') or {}).get('seats') or {}
        except (OSError, ValueError): info = {}
        out = []
        for s in seats:
            mine = info.get(s['seat']) if isinstance(info, dict) else None
            mine = mine if isinstance(mine, dict) else {}
            more = {}
            if 'temp' not in s and mine.get('temp') is True: more['temp'] = True
            if 'role' not in s and isinstance(mine.get('role') or mine.get('trade'), str): more['role'] = mine.get('role') or mine.get('trade')
            out.append(dict(s, **more) if more else s)
        return out

    def need_folder(self, folder=None, must=False):
        """现在打开的项目文件夹；页面发话时显示的是另一个项目，就如实拒绝，不往新项目里写。must：改东西的请求一定要带页面当时的项目（和 waive 一样），没带也不做。"""
        if not self.folder: raise ValueError('先选项目文件夹。')
        if must and folder is None: raise ValueError('没说是哪个项目。')
        if folder is not None and not self.same_folder(folder): raise ValueError(OTHER_PROJECT)
        return self.folder

    def core_py(self, op, *args, timeout=12):
        """让一个单独的 Python 进程调一下核心里的一个函数（见 CORE_PY）。比页面等的 15 秒短，做不成时先给一句人话。"""
        try:
            with self.unlocked():
                done = self.worker.run([op, json.dumps(args)], timeout, CORE_PY) if worker_py(op, args) else None   # 只读的几样先交给常驻进程
                if done is None:
                    if op == 'checks.waive':  # 路径清单可能超过 Windows 命令行长度，原样交给标准输入。
                        command, data = ['-c', CORE_PY, op], json.dumps(args, ensure_ascii=False)
                    else:
                        command, data = ['-', op, json.dumps(args)], CORE_PY
                    r = subprocess.run([sys.executable, '-B', *command], cwd=ROOT, input=data.encode('utf-8'), capture_output=True,
                                       creationflags=FLAGS, timeout=timeout, env=core_env(dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')))
                    done = r.returncode, r.stdout.decode('utf-8', 'replace'), r.stderr.decode('utf-8', 'replace')
        except subprocess.TimeoutExpired:
            raise CoreSlow(f'软件 {timeout} 秒没反应，电脑可能很忙，稍后再试。') from None
        try: out = json.loads(done[1])
        except ValueError: raise CoreFailed(done[2][-600:]) from None
        if isinstance(out, dict) and isinstance(out.get('error'), str) and len(out) == 1:
            raise ValueError(out['error']) if for_people(out['error']) else CoreFailed(out['error'])   # CORE_PY 把任何异常都变成 error=str(e)：程序报错不原样给人看
        return out

    def presets(self):
        """岗位预设（presets/roles.json 加 presets/rules/<工种>.md，只读）：每个岗位的名字、介绍、推荐的底座和模型（取软件自带默认项目里同名那一位，没有就用Viola的）、
        规矩的头几行、推荐的插件。规矩文件找不到不挡住这个岗位，rules_preview 给空。"""
        try:
            data = load(ROOT/'presets'/'roles.json')
            default = load(ROOT/'默认项目.json', {})
        except (OSError, ValueError): raise ValueError('岗位预设读不出来。') from None
        if not isinstance(data, dict) or not isinstance(data.get('roles'), list): raise ValueError('岗位预设读不出来。')
        default = default if isinstance(default, dict) else {}
        team = default.get('team') if isinstance(default.get('team'), dict) else {}
        viola = default.get('viola') if isinstance(default.get('viola'), dict) else {}
        roles = []
        for r in data['roles']:
            if not isinstance(r, dict) or not isinstance(r.get('id'), str) or not isinstance(r.get('title'), str): continue
            trade = r.get('trade') if isinstance(r.get('trade'), str) else ''
            lines = []
            if trade and Path(trade).name == trade:
                try: lines = [x.strip() for x in (ROOT/'presets'/'rules'/f'{trade}.md').read_text(encoding='utf-8-sig').splitlines() if x.strip() and not x.lstrip().startswith('#')]
                except OSError: pass
            base = team.get(r['id']) if isinstance(team.get(r['id']), dict) else viola
            roles.append(dict(id=r['id'], title=r['title'], about=str(r.get('about') or ''), trade=trade, recommended_base=base.get('base'), default_model=base.get('model'),
                              rules_preview='\n'.join(lines[:3])[:300], plugins=[p for p in (r.get('recommended_plugins') or []) if isinstance(p, str)],
                              model_hint=str(r.get('default_model_hint') or ''), needs_image_reading=r.get('needs_image_reading') is True))
        return dict(ok=True, roles=roles)

    def preset_apply(self, folder=None, role_id=None, base=None, model=None):
        """按一个岗位预设加一位成员；项目里已经有同名那一位就改它的工种（不动它的底座和模型，除非明说）。做事的是核心的 seat 命令。"""
        self.need_folder(folder, must=True)
        role = next((r for r in self.presets()['roles'] if r['id'] == role_id), None)
        if not isinstance(role_id, str) or not role: raise ValueError('没有这个岗位预设。')
        # 和 seat 一样：页面没选的 AI 程序和模型会送空串，当作没给，用预设推荐的（和 seat 同一类问题）
        base, model = (None if isinstance(v, str) and not v.strip() else v for v in (base, model))
        for v in (base, model):
            if v is not None and (not isinstance(v, str) or len(v) > 200): raise ValueError('参数不对。')
        try: self.prepare()
        except StepProject as error: raise RuntimeError(error.reason) from None
        now = self.state()
        called = now['names'] if now else {}
        same = next((n for n, t in called.items() if t == role['title'] and n not in ('owner', 'desk')), None)
        if same:
            here = next((s for s in now['seats'] if s['seat'] == same), {})
            out = self.seat('set', same, base or here.get('base'), model or here.get('model'), trade=role['trade'] or None)
        else:
            out = self.seat('add', None, base or role['recommended_base'], model or role['default_model'], role['title'], trade=role['trade'] or None, about=role['about'] or None)
        return dict(out, ok=True, role_id=role['id'], op='set' if same else 'add', plugins=role['plugins'])

    def check_templates(self, folder):
        """检查工坊的清单：软件自带的模板（开了没有）加项目里的草稿（.creator/checks/drafts，不会自动生效），
        以及项目里还没经用户确认的检查文件（新加的、改过的、删掉的，要用户在工坊点确认才会跑）。返回 dict(templates, unapproved, needs_approval)。"""
        got = self.core_py('checks.list', str(folder))   # 自带的叫法（title）是核心从模板里读的，和页面、核心说的同一个来源
        out = [dict(id=t['name'], title=t['title'] if isinstance(t.get('title'), str) and t['title'].strip() else t['name'], rule=t.get('rule', ''), tell=t.get('tell', ''), target='、'.join(t.get('files') or []), files=t.get('files') or [],
                    enabled=t.get('enabled') is True, draft=False) for t in got['templates']]
        try: root = Path(folder).resolve(); drafts = sorted(meta_path(root, 'checks', 'drafts').glob('*.json'))[:50]
        except (OSError, ValueError): drafts = []
        for path in drafts:
            try:   # 一份草稿写坏了（字段类型不对、不是 JSON）只跳过它自己，不拖垮整张清单
                # 草稿文件本身是链接、或解析出来落到项目外面：不读，外面的内容不进清单
                if linked(path) or root not in path.resolve().parents or path.stat().st_size > ABOUT_MAX: continue
                spec = json.loads(path.read_text(encoding='utf-8-sig'))
                if not isinstance(spec, dict): continue
                # 名字先用草稿里写的 _title（人写的那句标题），没有才退回文件名（文件名里空格换成了下划线，不好读）
                named = ' '.join(spec['_title'].split())[:120] if isinstance(spec.get('_title'), str) else ''
                files = [f for f in spec['files'] if isinstance(f, str)] if isinstance(spec.get('files'), list) else []
                # 规则和提示只认写成一段字的；写成列表、对象的不硬转成字
                text = lambda k: spec[k] if isinstance(spec.get(k), str) else ''   # noqa: E731
                out.append(dict(id='drafts/' + path.stem, title=named or path.stem, rule=text('rule'), tell=text('tell'),
                                target='、'.join(files), files=files, enabled=False, draft=True))
            except (OSError, ValueError, TypeError, AttributeError, RecursionError): continue   # RecursionError：嵌套极深的 JSON
        listed = [str(k) for k in got.get('unapproved') or []] if isinstance(got.get('unapproved'), list) else []
        version = got.get('approval_version') if isinstance(got.get('approval_version'), str) else None
        # 要用户核对的文件全列出来，确认时带上这一版的 approval_version：核对以后又变了的，核心不替用户确认
        return dict(templates=out, unapproved=listed, unapproved_count=len(listed), needs_approval=bool(listed), approval_version=version)

    def checks_workshop(self, op, folder=None, id=None, enabled=None, title=None, rule=None, version=None):
        """检查工坊（list 看清单、toggle 开关一个自带模板、draft 把一句话写成草稿、approve 用户确认允许运行项目里现在的检查）。都在现在打开的项目里。
        approve 以宿主的身份交给核心，并带上用户核对过的清单版本（version）；成员的程序带着 CREATOR_SEAT，核心照样拒绝。"""
        here = self.need_folder(folder, must=op in ('toggle', 'draft', 'approve'))
        if op == 'list': return dict(ok=True, **self.check_templates(here))
        if op == 'approve':
            if not isinstance(version, str) or not version.strip() or len(version) > 200: raise ValueError('没带上你核对过的检查清单版本，没有确认；请重新打开清单核对后再确认。')
            done = self.core_py('checks.approve', str(here), version)
            approved = done.get('approved', []) if isinstance(done, dict) else []
            # 确认已经写下了，只是随后重读清单没成：照实说已确认，只是清单没刷新（和开关一样，不说「没确认成」）
            try: listed = self.check_templates(here)
            except (RuntimeError, ValueError, OSError) as error:
                return dict(ok=True, approved=approved, written=True, refreshed=False, templates=None, unapproved=None,
                            why=('已经确认并存下了，只是没能重读清单：' + people(error))[:900])   # 原文留在记号后面，页面切得开、不显示
            return dict(ok=True, approved=approved, written=True, refreshed=True, **listed)
        if op == 'toggle':
            if not isinstance(id, str) or not id.strip() or len(id) > 200 or not isinstance(enabled, bool): raise ValueError('参数不对。')
            self.core_py('checks.toggle', str(here), id, enabled)
            # 写盘成功以后重读清单没成（机器忙、核心慢）：照实说开关已经存下了，只是清单没刷新，页面不能说「没改成」
            try: listed = self.check_templates(here)
            except (RuntimeError, ValueError, OSError) as error:
                return dict(ok=True, written=True, refreshed=False, templates=None, template=id, enabled=enabled,
                            why=('开关已经存下了，只是没能重读清单：' + people(error))[:900])
            return dict(ok=True, written=True, refreshed=True, **listed)
        if op == 'draft':
            if not all(isinstance(v, str) and v.strip() and len(v) <= 2000 for v in (title, rule)): raise ValueError('要写清标题和规则。')
            made = self.core_py('checks.draft', str(here), title, rule)
            # 页面上只说项目里的相对位置，不把整条本机路径露出去
            spec = Path(made['spec_path'])
            try: shown = spec.resolve().relative_to(Path(here).resolve()).as_posix()
            except (OSError, ValueError): shown = '.creator/checks/drafts/' + spec.name
            return dict(ok=True, path=shown, title=made['title'],
                        note='这条还是草稿。')   # 写完它交给Viola（检查页的「让Viola写完这条检查」），不叫用户自己改 .py、挪文件
        raise ValueError('软件出了问题，这一步没做成：' + RAW + '不认识的操作。')

    def timers(self, op, folder=None, id=None, version=None):
        """窗口里「定时」一页（shell/timer_panel.py）：list 读这个项目的定时事项和最近的记录；approve、reject、pause、resume、remove 对一项做，
        都经 timer 插件自己的命令和闸门，以用户自己的身份。页面带着它看到的项目和那一项的版本，项目换了、事项变了就不做，回 code 让页面照实说。"""
        if op not in ('list', 'approve', 'reject', 'pause', 'resume', 'remove'): raise ValueError('软件出了问题，这一步没做成：' + RAW + '不认识的操作。')
        give_user_folder()
        if not isinstance(folder, str) or not self.same_folder(folder): return dict(ok=False, code='other_project')
        import timer_panel
        if op == 'list': return timer_panel.view(self.folder)
        return timer_panel.act(op, self.folder, id, version)

    def user_profile(self, op, id=None, memory=None):
        """跨项目的用户偏好：list 看档案和待确认的提议，approve 点头写进档案，reject 不要这一条。只有这里（用户自己的窗口）能点头。
        记忆（tools/memory_line.py）走同一个口子：带 memory（一个对象）时 op 是 cards、list、confirm、later、edit、remove、clear、auto、approve、reject、wrap。"""
        if isinstance(memory, dict): return dict(self.core_py('memory', op, memory), ok=True)
        if op not in ('list', 'approve', 'reject'): raise ValueError('软件出了问题，这一步没做成：' + RAW + '不认识的操作。')
        if op != 'list' and (type(id) is not int or id < 1): raise ValueError('要说是哪一条。')
        return dict(self.core_py('profile', op, id), ok=True)

    def goal_card(self, folder):
        """项目最近定下的五行目标卡（.creator/goal.json，只读）；还没定过就是 None。"""
        try: path = Path(folder).resolve(strict=True)
        except (OSError, ValueError, TypeError): raise ValueError('项目文件夹找不到。') from None
        if not path.is_dir(): raise ValueError('项目路径不是文件夹。')
        return dict(ok=True, goal=self.core_py('goal', str(path)))

    def asset_lineage(self, folder=None, rel=''):
        """一份素材的来历（素材插件的 lineage，只读）：模型、提示词、参考、审片意见、入选、备注、哪几件活改过它。只看项目里的文件。"""
        here = self.need_folder(folder, must=True)
        if not isinstance(rel, str) or not rel.strip('/\\ '): raise ValueError('要说是哪个文件。')
        self.inside(rel)
        return dict(self.core_py('lineage', str(here), rel), ok=True)

    def recents_summary(self, folders):
        """首页每个最近项目一行：叫什么、整体怎么样、有几个问题在等用户、有没有因为额度停着、几位在干活。走 recent_states 的缓存，
        台子不在、没人干活、文件没变就不再起核心，不读完整历史。"""
        out = []
        for r in self.recent_states(folders):
            now, folder = r.get('state'), r['folder']
            project = now['project'] if now else None
            seats = now['seats'] if now else []
            code = 'missing' if r.get('missing') else 'error' if r.get('error') else project['code'] if project else 'new'
            paused = any(quota_paused(s) for s in seats)
            # pill：首页卡片上那一个字眼（在干活、等你回复、额度用完、做完、没做完、空闲），字眼取自 status-words.js，页面不用自己再按 code 和 quota_paused 拼。
            # 上一件活没做成（没做完、被拦、断了）写「没做完」，和左栏图块的「没做完，停下了」对得上；你自己停的不算（原来写「空闲」）
            last = (project or {}).get('last') or {}
            ended = 'done' if last.get('code') == 'done' else 'failed' if last.get('code') in ('unfinished', 'blocked', 'broken') and last.get('status') != 'cancelled' else 'idle'
            pill = PILL['missing' if code == 'missing' else 'unreadable' if code == 'error' else 'wait' if code == 'needs_you' else 'doing' if code == 'working' else 'quota' if paused
                        else ended]
            out.append(dict(folder=folder, name=(project or {}).get('name') or Path(folder).name, code=code, pill=pill,
                            state=(project or {}).get('text') or (PILL['missing'] if code == 'missing' else '读不出来' if code == 'error' else '还没开始干活'),
                            pending_questions=len(now['for_owner']) if now else 0,
                            quota_paused=paused,
                            active_seats=sum(1 for s in seats if s.get('job') is not None),
                            **(dict(error=r['error']) if r.get('error') else {})))
        # 首页汇总条照卡片上的同一个字眼数：读不出来的单数，不算进「空闲」；卡片和汇总条的先后一样
        kinds = {word: code for code, word in PILL.items()}
        summary = dict.fromkeys(kinds.values(), 0)
        for p in out: summary[kinds[p['pill']]] += 1
        return dict(ok=True, projects=out, summary=summary)

    def seat(self, op, seat=None, base=None, model=None, title=None, stop=False, trade=None, about=None, read_only=None, effort=None, stop_job=None):
        """加一位（add）、改一位的模型（set）、去掉一位（remove）。只交给核心；核心还没有这个命令时用替身或照实说还不能用。"""
        if not self.folder: raise ValueError('先选项目文件夹。')
        if op not in ('add', 'set', 'remove'): raise ValueError('软件出了问题，这一步没做成：' + RAW + '不认识的操作。')
        # 页面没填的称呼、工种、模型送来的是空串，和没给一样；不是文字或太长才是参数不对
        seat, base, model, title, trade = (None if isinstance(v, str) and not v.strip() else v for v in (seat, base, model, title, trade))
        for v in (seat, base, model, title, trade):
            if v is not None and (not isinstance(v, str) or len(v) > 200): raise ValueError('参数不对。')
        if about is not None and (not isinstance(about, str) or len(about) > 2000): raise ValueError('参数不对。')   # 空串是清掉
        if read_only is not None and not isinstance(read_only, bool): raise ValueError('参数不对。')
        if effort is not None and not (isinstance(effort, str) and re.fullmatch(r'[a-z]{0,16}', effort)): raise ValueError('参数不对。')   # 思考档：空串是回到这家程序自己的设置，没给是不动
        if op != 'add' and not seat: raise ValueError('要说是哪一位。')
        if op == 'add' and not (base and model) or op == 'set' and base and not model: raise ValueError('要选一个模型。')
        args = ['seat', op, self.folder] + ([seat] if op != 'add' else []) + (['--base', base] if base and op != 'remove' else []) + (['--model', model] if model and op != 'remove' else [])
        args += (['--title', title] if title else []) + (['--trade', trade] if trade and op != 'remove' else []) + (['--about', about] if about is not None and op != 'remove' else [])
        args += ([] if read_only is None or op == 'remove' else ['--read-only'] if read_only else ['--writable'])
        args += ([] if effort is None or op == 'remove' else ['--effort', effort or 'default'])
        if stop and type(stop_job) is int:
            args += ['--stop-job', str(stop_job)]
        args += (['--stop'] if stop else []) + ['--json']
        # 带 --stop 时核心最多等 60 秒让它停住再换，桥接等 90 秒
        out = self.core_new(*args, timeout=90 if stop else 30)
        if out is None:
            if not TEAM_STUB: raise ValueError(NOT_YET)
            out = self.stub_seat(op, seat, base, model, title, stop)
        self.history.get(str(self.folder), {}).pop('mark', None)   # 成员变了：下一次快照重新问核心
        return out

    def stub_seat(self, op, seat, base, model, title, stop):
        """替身：照约定的样子回话，只记在内存里，不写任何文件。"""
        st = self.team_stub.setdefault(str(self.folder), dict(added={}, removed=[], changed={}))
        # 底座、模型能不能用：清单里说用不了（核心判断得了）就拒绝；说不准（usable 是 null）就照改，带一句提醒
        warning = None
        if op != 'remove':
            info = next((b for b in (load(Path(os.environ['CREATOR_BASES_STUB'])) or [] if os.environ.get('CREATOR_BASES_STUB') else []) if b.get('name') == base), None)
            if info and info.get('usable') is False: raise ValueError('这台电脑上用不了' + (info.get('title') or base) + '：' + (info.get('why') or '原因没说。'))
            if not info or info.get('usable') is not True: warning = '没法确认' + ((info or {}).get('title') or base) + '里有这个模型，第一次干活时才知道。'
        extra = dict(warning=warning) if warning else {}
        now = self.state() if (self.home/'project.json').exists() else None
        live = {s['seat']: s for s in (now['seats'] if now else []) if s['seat'] not in st['removed']}
        live.update({k: dict(seat=k, job=None) for k in st['added']})
        if op == 'add':
            n = 1
            while f'helper-{n}' in live: n += 1
            seat = f'helper-{n}'
            st['added'][seat] = dict(base=base, model=model, title=title or f'助手 {n}')
            return dict(seat=seat, title=st['added'][seat]['title'], base=base, model=model, stub=True, **extra)
        if seat not in live: raise ValueError('这个项目里没有这一位了。')
        if op == 'remove':
            if seat == 'viola': raise ValueError('Viola不能去掉，可以给它换模型。')
            job = live[seat].get('job')
            if job is not None and not stop: raise ValueError('它手上有活，先让它停下才能去掉。')
            if seat in st['added']: st['added'].pop(seat)
            else: st['removed'].append(seat)
            return dict(seat=seat, removed=True, stopped_job=job, stub=True)
        mine = {k: v for k, v in dict(base=base, model=model).items() if v}
        if seat in st['added']: st['added'][seat].update(mine)
        else: st['changed'].setdefault(seat, {}).update(mine)
        return dict(seat=seat, base=base, model=model, new_session=True, stub=True, **extra)

    @staticmethod
    def stub_view(st, members, names):
        """替身改过的成员，叠在核心给的成员上给页面看。"""
        names, out = dict(names), []
        for s in members:
            if s['seat'] in st['removed']: continue
            out.append(dict(s, **st['changed'].get(s['seat'], {})))
        idle = next((s for s in members if s.get('code') == 'idle'), None)
        for seat, info in st['added'].items():
            out.append(dict(idle or {}, seat=seat, base=info['base'], model=info['model'], code='idle', job=None, last=None, doing='', act='',
                            waiting_on=[], pushbacks=[], line=(idle or {}).get('line', '没在干活')))
            names[seat] = info['title']
        return out, names

    def settings(self):
        """项目设置文件（project.json）读出来，还没建是 None。文件坏了（不是 JSON，或不是设置的样子）时，页面要看到核心自己说的那句人话
        （怎么改回去、素材和对话都还在），不是「再试一次」：照核心读一遍，它的 project.No 经 query 变成 ValueError 原样出去。"""
        if str(ROOT) not in sys.path: sys.path.append(str(ROOT))   # 窗口进程平时不 import 核心
        from core.desk import legacy as renamed; renamed.upgrade(self.home)   # 旧版存的项目先转成现在的写法（唯一认旧名字的地方）
        try: value = load(self.home/'project.json')
        except (OSError, ValueError): value = False
        seats = value.get('seats') if isinstance(value, dict) else None
        if value is None or isinstance(seats, dict) and all(isinstance(one, dict) for one in seats.values()): return value
        self.query('state', self.folder, timeout=60)
        raise CoreFailed('project.json 读不出设置，核心却读得了。')   # 核心没拦（两边判断不一样）：当后台出错，页面是「再试一次」那句

    def fake_only(self, config):
        if not self.real and config and (any(s.get('base') != 'fake' for s in config.get('seats',{}).values()) or config.get('plugins')):
            raise ValueError('这个窗口只允许假底座且不启用插件（测试或验收在用它），不起真模型。')

    def prepare(self, name=None):
        if not self.folder: raise ValueError('先选项目文件夹。')
        config = self.settings()
        if not config and (self.home/'kit'/'box'/'alive').exists():
            try: live = self.state()
            except Exception as error:
                raise StepProject(people(error) or '项目还在运行，但暂时读不到项目设置，请等几秒再试。') from None
            if live and (live.get('desk') or {}).get('alive'):
                self.fake_only(dict(seats={s['seat']: s for s in live.get('seats', [])}))
                return
        self.fake_only(config)
        if config and 'viola' not in config.get('seats', {}): raise ValueError('这个项目没有Viola，暂时不能开始做事。')
        if not config and self.real:
            # 新文件夹：核心的默认项目（底座、模型、插件都由核心定，见仓库根目录 README.md）。
            try: self.query('project', self.folder, *([f'--name={name}'] if name else []), timeout=60)
            except Exception as error: raise StepProject(people(error)) from None   # 里面的程序报错原文不拼进给人看的那句
            if name: self.default_checks()
        elif not config:
            script = self.home/'shell'/'demo.json'
            # 新界面自查（lite/新界面自查.cjs）：CREATOR_FAKE_DEMO 指一份剧本 {viola:{turns}, team:{名字:{title, turns}}}，新项目一建出来就是这几位假成员，
            # 用户第一句话交给的就是剧本里的 Viola（不然第一句只能回演示话，提议、分工都演不了）。只在只许假底座的窗口里认。
            demo = load(Path(os.environ['CREATOR_FAKE_DEMO'])) if os.environ.get('CREATOR_FAKE_DEMO') and os.environ.get('CREATOR_FAKE_ONLY') == '1' else None
            save(script,dict(turns=demo['viola']['turns']) if demo else dict(turns=[dict(write={'shell-demo.txt':'假底座已运行。'},sleep=1,say='假底座已完成这句话的演示。')]))
            more=()
            if demo and demo.get('team'):
                team={}
                for seat,info in demo['team'].items():
                    save(self.home/'shell'/f'demo_{seat}.json',dict(turns=info['turns']))
                    team[seat]=dict(base='fake',model=str(self.home/'shell'/f'demo_{seat}.json'),title=info.get('title'),about=info.get('about') or '')
                save(self.home/'shell'/'demo_team.json',team); more=('--team',str(self.home/'shell'/'demo_team.json'))
            # 和上面真项目一样等 60 秒：建项目要起一个核心进程，电脑忙时 5 秒不够
            try: self.query('project',self.folder,'--base','fake','--model',script,*more,timeout=60)
            except Exception as error: raise StepProject(people(error)) from None   # 里面的程序报错原文不拼进给人看的那句

    def default_checks(self):
        try:
            from core.desk import rules
            rules.default_checks(self.folder)
        except (OSError, ValueError, TimeoutError):
            self.note('shell.note', why='默认交付检查没有全部开启，请在交付检查页核对。')

    def launch(self, action, *args):
        self.prepare(); self.poll()
        now = self.state()
        waited = time.monotonic() + DESK_UP_WAIT
        while action != 'ask' and not now['desk']['alive'] and time.monotonic() < waited and any(
                r.get('mayOwnDesk') and r['proc'].poll() is None for r in self.runs.values()):   # 本窗口自己的活还在起台子：补的话交给那个台子，
            with self.unlocked(): time.sleep(0.1)                                               # 不自己另起一个（原来读得慢藏住了这一刻）
            now = self.state()
        run = uuid.uuid4().hex
        if action != 'resume': args = ('--run', run, *args)   # 跟着话写进项目记录，in_record 认它
        output = meta_path(self.folder, 'shell', f'process-{run}.log').open('w+b')
        env = core_env(dict(os.environ,FAKE_HOME=str(self.home/'shell'/'fake'),PYTHONIOENCODING='utf-8'))
        if self.sending is not None and self.stop_asked is self.sending:
            # 交出去之前用户按了停（见 cancel）：不交了，话还在框里
            self.stop_asked = None; output.close(); (self.home/'shell'/f'process-{run}.log').unlink(missing_ok=True)
            return dict(submitted=False, status='cancelled', why='你让它停下了，这句话没有交出去。')
        proc, guard, said = None, None, said_by(self.folder, action, args)
        try:
            proc = subprocess.Popen(self.cli(action,self.folder,*args),cwd=ROOT,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,
                                    creationflags=FLAGS | (4 if os.name=='nt' else 0),env=env,start_new_session=os.name!='nt')
            if os.name=='nt':
                guard = contain_process(int(proc._handle))
                resume = ctypes.WinDLL('ntdll').NtResumeProcess; resume.argtypes=[ctypes.c_void_p]
                if resume(int(proc._handle)) != 0: raise RuntimeError('没能启动 AI，请再发一次消息。')
            else:
                guard = watch_job(proc.pid)
        except Exception:
            if proc: proc.kill(); proc.wait()
            close_job(guard); output.close(); raise
        # handing：下面等核心回话时让着锁，poll 在别的道上先别收这一件，等这里看完回话再说。
        # 中间出任何错（写记录时盘满等）都在 finally 里拿掉：这件活照样记在 runs 里，进程结束后 poll 收走，不会一直算「还在交」
        self.runs[run] = dict(proc=proc, guard=guard, output=output, action=action, mayOwnDesk=not now['desk']['alive'], handing=True, said=said)
        try:
            self.note('shell.start',run=run,pid=proc.pid,action=action,mayOwnDesk=not now['desk']['alive'],status='running',why='已向项目递交命令。')
            result = dict(run=run,pid=proc.pid,submitted=True,interruptsTurn=False,delivery=DELIVERY,status='started',why='这条命令自己起了台子，正在干活。')
            if now['desk']['alive']:
                try:
                    with self.unlocked(): proc.wait(timeout=HANDOFF_WAIT)
                except subprocess.TimeoutExpired: pass
                if proc.poll() is None:
                    # 还在等核心回话：先如实说还没确认；它回话以后 poll 记下结果，快照的 sends 里按 run 给页面。
                    result.update(status='pending', why='还没确认递到。')
                    self.runs[run]['pendingSend'] = True
                else:
                    output.seek(0)
                    try: result.update(in_hand(json.loads(output.read().decode('utf-8'))))
                    except ValueError: result.update(in_record(self.folder, said) or no_answer(proc.returncode))
            elif action in ('ask', 'tell', 'answer'):
                # 自己起台子的那条命令，这会儿只是起来了，话还没进项目记录：没起稳就退了，这句话就没了。进没进、退没退由 poll 看
                result['unseen'] = self.runs[run]['unseen'] = self.runs[run]['pendingSend'] = True
        finally:
            self.runs[run].pop('handing', None)
        self.poll()
        return result

    def ask(self, text, question=None, to='viola', shown='', workflow='', listen_pick=None):
        """shown：页面按钮替用户发长请求时，对话里只显示这一句短话，AI 照样收到整段（核心 ask 的 --shown，只认用户发的）。"""
        if not isinstance(text,str) or not text.strip() or len(text)>16000: raise ValueError('请输入 1 到 16000 字。')
        if workflow and (not isinstance(workflow, str) or not re.fullmatch(r'(mix|cut|anim|gen)(:[a-z0-9-]{1,40})?', workflow)):
            raise ValueError('做法编号不正确，请重新选择。')
        shown = shown.strip() if isinstance(shown,str) and '\n' not in shown and len(shown)<=500 else ''
        if question is not None:
            if type(question) is not int or question<1: raise ValueError('问题编号无效。')
            with self.handing(to): return self.mark_refs(text, lambda: self.launch('answer', *listening_args(listen_pick), '--', question, text))   # to：问这个问题的那位（页面给的，没给是 None）
        with self.handing(to):
            self.prepare()
            if to not in self.state()['names'] or to in ('owner','desk'): raise ValueError('项目里没有这位成员。')
            # 不加时间上限：一件活能跑多久、等用户等同伴算不算，归核心管。
            # 选项放在前面，话放在 -- 后面：「-_-」「--help」这种减号开头的话不被核心的命令行当成选项
            return self.mark_refs(text, lambda: self.launch('ask','--to',to,*(['--shown',shown] if shown else []),*(['--workflow',workflow] if workflow else []),'--',text))

    def tell(self, text, to='viola'):
        if not isinstance(text,str) or not text.strip() or len(text)>16000: raise ValueError('请输入 1 到 16000 字。')
        with self.handing(to):
            self.prepare()
            if to not in self.state()['names'] or to in ('owner','desk'): raise ValueError('项目里没有这位成员。')
            return self.mark_refs(text, lambda: self.launch('tell','--',to,text))

    def cancel(self, seat='', by='owner'):
        """by：owner 是你按的停；desk 是软件自己停的（关窗口、关机），核心不会对你说「你停掉了」。"""
        if not self.folder: raise ValueError('先选项目文件夹。')
        # 停走单独一条道（bridge.py serve），不等交话。话还在交的路上（第一次建项目、叫核心）：记下来，交出去之前看到就不交了（见 launch）
        # 只拦交给这一位的那句：正在交给 B 的话，按「让 A 停下」不能把它拦掉。说不准交给谁的（to 是 None）照旧拦
        hit = self.sending is not None and (not seat or self.sending.to is None or self.sending.to == seat)
        if hit: self.stop_asked = self.sending
        config = self.settings()
        if not config:
            return dict(status='stopped', why='话还没交出去，不会再交了。' if hit else '还没开始干活，没有要停的。')
        self.fake_only(config)
        if seat and seat not in [s['seat'] for s in self.state()['seats']]: raise ValueError('项目里没有这位成员。')
        result = self.query('cancel',self.folder,*([seat] if seat else []),*(['--by','desk'] if by=='desk' else []),timeout=CANCEL_WAIT)
        self.poll()
        # 补的停可能连这之后、它开工前又对它发的话一起停（核心把它们并进同一件活），
        # 分不开；照样停（用户按了停），快照的 stopLater 一直记着到停下，页面在用户又发话的那一刻照实提醒（team-ui.js 的 sent）
        if self.sends_alive() and not self.started(self.state()['seats'], seat):
            self.stop_later = dict(folder=str(self.folder), seat=seat or '', at=time.monotonic(), fired=None)
            return dict(status='stopping', why=STOP_LATER)
        return result

    def waive(self, name, reason='', scope=None):
        """放行一条检查一次（交付检查页的「放行一次」）：交给核心记下，下一次这条检查在交付时没过或坏了算放行。只有用户能放行，窗口就是用户。"""
        if not self.folder: raise ValueError('先选项目文件夹。')
        if not isinstance(name, str) or not name.strip() or len(name) > 200: raise ValueError('没说放行哪条检查。')
        if not isinstance(reason, str) or len(reason) > 2000: raise ValueError('理由最多 2000 字。')
        if not (self.home/'project.json').exists(): raise ValueError('这个项目还没开始干活，没有要放行的检查。')
        if scope is not None:
            if not isinstance(scope, dict) or not scope.get('seat') or not isinstance(scope.get('files'), list) or not isinstance(scope.get('problems'), list):
                raise ValueError('没认出要放行的交付，请重新打开检查。')
            return self.core_py('checks.waive', str(self.folder), name.strip(), reason.strip(), scope['seat'], scope, timeout=WAITS['waive'])
        return self.query('waive', self.folder, name.strip(), *([reason.strip()] if reason.strip() else []), timeout=WAITS['waive'])

    def sends_alive(self):
        return any(item['proc'].poll() is None for item in self.runs.values())

    @staticmethod
    def started(members, seat):
        """点名的这一位（seat 空着就是任何一位）已经开工了：在干活，或者手上有活。"""
        return any(s.get('code') != 'idle' or s.get('job') is not None for s in members if not seat or s['seat'] == seat)

    def later_stop(self, key, members):
        """按停时还没开工的那一位：一开工就补一次停；补过以后停下了，或者过了 LATER_SETTLE 秒，就不再记着。"""
        sl = self.stop_later
        if not sl or sl['folder'] != key: return None
        if sl['fired'] is None:
            if not self.sends_alive() and not self.started(members, sl['seat']) or time.monotonic() - sl['at'] > 900:
                self.stop_later = None; return None
            if not self.started(members, sl['seat']): return sl['seat']
            sl['fired'] = time.monotonic()
            # 补的这一次交出去就回，不在这里等核心停完：这里是读状态的请求，传输层只给它 15 秒，停最多要 CANCEL_WAIT 秒。下一次快照看它的结果
            try: sl['proc'] = subprocess.Popen(self.cli('cancel', self.folder, *([sl['seat']] if sl['seat'] else [])), cwd=ROOT, stdin=subprocess.DEVNULL,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=FLAGS)
            except OSError: sl['fired'] -= LATER_SETTLE   # 补的这一次没交到：不再说正在停，页面照实说没停住
            return sl['seat']
        if sl.get('proc') and sl['proc'].poll() not in (None, 0, 2): sl['proc'] = None; sl['fired'] -= LATER_SETTLE   # 核心没接下这次停
        if not self.started(members, sl['seat']) or time.monotonic() - sl['fired'] > LATER_SETTLE:
            self.stop_later = None; return None
        return sl['seat']

    def resume(self):
        with self.handing(): return self.launch('resume')

    TIMER_EVERY = 30   # 秒：窗口开着时每隔这么久看一遍这个项目有没有到点的定时事项

    def timer_tick(self):
        """定时事项（plugins/timer）：窗口开着、这个项目打开着，每 30 秒在后台线程里看一遍它有没有到点的；一句话的交给Viola，
        一条命令的在子进程里跑那个插件。别的项目的事项等它被打开时才做，错过的按事项自己写的补或不补（无头服务才会替所有项目看）。"""
        give_user_folder()
        now = time.time()
        if now - getattr(self, '_timer_at', 0) < self.TIMER_EVERY or getattr(self, '_timer_busy', False) or not self.folder: return
        self._timer_at, self._timer_busy, folder = now, True, self.folder
        def same():   # 窗口还停在要交话的那个项目上吗（用户切走了，这句话不能交给别的项目）
            try: return bool(self.folder) and os.path.normcase(os.path.abspath(self.folder)) == os.path.normcase(os.path.abspath(folder))
            except (OSError, ValueError, TypeError): return False
        def ask(work, text):
            try:
                if hasattr(self, 'held'):   # a window request holds the lock the whole way; this thread is one more request, not a second hand on the bridge's state
                    with self.held():
                        if not same(): return False, '窗口已经切到别的项目，这一次没有交。'
                        result = self.ask(text)
                else:
                    if not same(): return False, '窗口已经切到别的项目，这一次没有交。'
                    result = self.ask(text)
                if result.get('submitted') is False or result.get('status') not in ('started', 'handed'):
                    return False, result.get('why') or '未确认送达，请先核对项目对话。'
                return True, ''
            except Exception as error: return False, f'没交成功（{type(error).__name__}）：{str(error)[:200]}'
        def go():
            try:
                import importlib.util
                here = Path(ROOT) / 'plugins' / 'timer'
                if not (here / 'driver.py').is_file(): return
                name = '_creator_timer'
                spec = importlib.util.spec_from_file_location(name, here / '__init__.py', submodule_search_locations=[str(here)])
                package = importlib.util.module_from_spec(spec); sys.modules[name] = package; spec.loader.exec_module(package)
                inner = importlib.util.spec_from_file_location(name + '.driver', here / 'driver.py')
                driver = importlib.util.module_from_spec(inner); sys.modules[name + '.driver'] = driver; inner.loader.exec_module(driver)
                driver.tick_all(ask, only=folder)
            except Exception: pass
            finally: self._timer_busy = False
        threading.Thread(target=go, name='timer-tick', daemon=True).start()

    def stop_telemetry(self):
        # 在交出项目锁之前撤销扫描，不能读到接手者的日志。
        if self._telemetry is not None:
            self._telemetry.forget(self.home)
            self._telemetry = None

    def desk_pid(self):
        """台子的进程号（核心写在 kit/box/alive 里的），没有或读不出是 None。"""
        try: pid = load(self.home/'kit'/'box'/'alive')
        except (OSError, ValueError): return None
        return pid if type(pid) is int else None

    def took_over(self):
        """苹果：上一个台子正收着时交进去的那句，会自己接着起台子（core/desk/project.py 的 send），交的那一刻记的却是「交给别人的台子」。
        不认回来，退出时就没人叫它停：干等十秒、整个被强制收掉，原片来不及放回。认法是台子写下的进程号就是这条命令的。
        Windows 照旧：那边原片锁着删不掉，作业对象会一起收。"""
        if sys.platform != 'darwin' or all(r['mayOwnDesk'] for r in self.runs.values()): return
        pid = self.desk_pid()
        for item in self.runs.values():
            if pid is not None and item['proc'].pid == pid: item['mayOwnDesk'] = True

    def poll(self):
        self.worker.idle()
        if not self.folder: return
        if self.lock is not None and not self.lock.closed:
            self._telemetry = telemetry.kick(self.home, self.lock)
        self.timer_tick()
        self.took_over()
        for run, item in list(self.runs.items()):
            if item.get('handing'): continue
            proc = item['proc']
            ended = proc.poll() is not None
            if item.get('unseen') and in_record(self.folder, item['said']):   # 写进项目记录就是收下了，不等这件活做完
                item.update(unseen=False, pendingSend=False); self.took[run] = dict(status='started', why=TAKEN)
                for old in list(self.took)[:-10]: del self.took[old]
            if not ended: continue
            code = proc.returncode
            if item.get('pendingSend'):
                item['output'].seek(0)
                try: answer = in_hand(json.loads(item['output'].read().decode('utf-8')))
                except ValueError: answer = in_record(self.folder, item.get('said')) or no_answer(code)
                if item.get('ref_row') and answer.get('status') in ('handed','started','noted','done'):
                    self.save_refs(item['ref_row'])
                self.sends[run] = dict(status=answer.get('status') or 'unconfirmed', why=answer.get('why') or '不确定这句话发出去没有。')
                for old in list(self.sends)[:-10]: del self.sends[old]
            close_job(item['guard']); item['output'].close(); del self.runs[run]
            if item['mayOwnDesk'] and code not in (0,2):
                (self.home/'kit'/'box'/'alive').unlink(missing_ok=True)
            self.note('shell.end',run=run,code=code,status='stopped' if self.stopping else 'exited' if code in (0,2) else 'crashed',
                      why='窗口关闭，已通过核心停止后台。' if self.stopping else '后台命令已退出。' if code in (0,2) else '后台命令异常退出。')
            self.emit(dict(type='busy',busy=bool(self.runs)))
        if not self.raw_events: return
        paths=[(self.home/'events.jsonl','project',{})]
        for directory in (self.home/'jobs').glob('*'):
            if directory.name.isdigit() and self.meta_ok('jobs', directory.name) and (directory/'job.json').exists():
                job=load(directory/'job.json'); paths.append((directory/'events.jsonl','jobs/'+directory.name,dict(job=directory.name,seat=job['seat'],model=job['model'])))
        paths.append((self.home/'shell'/'events.jsonl','shell',{}))
        fresh=[]
        for path,source,meta in paths:
            for i,e in rows(path):
                key=source+':'+str(i)
                if key not in self.seen: fresh.append(dict(id=key,source=source,event=dict(meta,**e)))
        for item in sorted(fresh,key=lambda v:(v['event']['t'],v['id'])):
            self.seen.add(item['id']);self.emit(dict(type='event',**item))

    def meta_ok(self, *parts):
        """.creator 里这个路径还在项目里（读每件活的记录前核一下：指到项目外的联接不读）。"""
        try: meta_path(self.folder, *parts); return True
        except ValueError: return False

    def busy(self, runs=()):
        # 关窗口时先问一句：本窗口起的活还有没有在跑。有就收进托盘接着跑，没有才照原来退出
        # sends：晚一点才知道收没收的那几句。窗口回收这个桥接以前留一份（bridges.cjs 的 reap）
        # runs：问的人在等哪几句。自己起台子的那几句（launch 的 unseen）没收下照样在 sends 里，收下了的问到才说
        self.poll()
        sends = {**self.sends, **{r: self.took[r] for r in runs if r in self.took}}
        return dict(busy=bool(self.runs), **(dict(sends=sends) if sends else {}))

    def stop(self):
        self.worker.close()
        if not self.runs: return dict(stopped=True)
        self.poll()
        if self.runs:
            self.stopping=True
            owns = any(r['mayOwnDesk'] for r in self.runs.values())
            if owns: self.cancel(by='desk')   # 关窗口、托盘退出、关机注销：软件自己停的，不算你按的停
            last_cancel = time.monotonic()
            deadline=time.monotonic()+10
            while self.runs and time.monotonic()<deadline:
                self.poll()
                if sys.platform == 'darwin': owns = owns or any(r['mayOwnDesk'] for r in self.runs.values())   # 刚接着起的台子，这会儿才认出来
                with self.unlocked(): time.sleep(.03)
                # Core may wake a queued ask as a new job after cancelling the previous one.
                # Closing the window means stopping that owned desk too, still via core.
                if self.runs and owns and time.monotonic()-last_cancel>.6:
                    self.cancel(by='desk');last_cancel=time.monotonic()
            if self.runs: raise RuntimeError('核心取消后后台未退出，窗口不能把它报成已停止。')
        self.stopping=False
        return dict(stopped=True)
