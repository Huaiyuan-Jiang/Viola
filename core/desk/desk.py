"""One folder's message desk. Ask wakes an idle seat; tell waits for its next activity."""
import inspect
import json
import os
import re
import secrets
import subprocess
import sys
import shutil
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import unquote

from .. import events
from ..events import owner_key
from ..bases.base import LAUNCH, Awake, Stop, allowed, bind, kept, kill_tree, launch_pattern, programs_dir, user_dir
from ..for_model import kit as model_kit
from ..gate import check, facts, originals
from . import listening, memory
from . import rules
from . import job
from . import standing
from . import priced
from .project import HELD, HELPER, messages, quota_reset, title_of   # a helper given no title is called so in words; the one reading of a harness's last limits, shared with state()

BROWSER = getattr(sys.modules.get(__name__.split('.')[0]), 'BROWSER', '') or ''   # the built-in browser's pipe (core/__init__.py), read the way gate/facts.py reads WINDOW_KEY
LIVE_S = 0.1   # how often at most the words being said are written out for the window
# A helper asked to listen that no AI here can give ears to is not made: otherwise a lead on a harness that cannot hear would call a 听写帮手 that could not
# hear either and end up judging by the transcript alone. Named for listening counts as asked to listen.
EARS_NAMED = re.compile(r'听写|听音|听录音|听声|听讲话')
NO_EARS = ('指定的 AI 现在不能听这份录音，听写帮手没有叫来。录音先按用户的转写设置用 material 插件转成文字（python {kit}/tool.py material 录音文件），再拿文字去核对。要听语气、配乐这类文字里没有的，照实告诉用户这一处没人听过，请用户自己听一下。'
           '前后两句定不下来该留哪句，就两句都留着，交片时告诉用户在第几秒，请用户听一下再定。')
MADE_UNCHECKED = ('这件活没有交付卡，项目里也没打开交付检查，所以 check 这次一个文件都没查（不是查了没通过）。这件活里插件做出来的：{files}。'
                  '这只说明文件出来了、不是空的，没人看过画面、听过声音。回话里不提检查（不说检查过了，也不说没通过、没检查），照常交，请用户自己看一眼。')   # 「没过」会被读成查了失败；回话规矩不说内部怎么检查
TOLD_OWNER = '已经发到对话里，用户看得到。这不是问题，不用等回答，接着做。'
MAX_TEMP_SEATS = 6   # cap on active viola-spawned temporary seats per project (3 at first: one episode cut from three recordings and a dozen films needs
                     # someone trimming the talk, several looking through films at once and one placing subtitles)
RESERVED = {'viola', 'owner', 'desk', 'box', 'con', 'prn', 'aux', 'nul', *(f'{d}{n}' for d in ('com', 'lpt') for n in range(1, 10))}   # no folder may have these names
SHUT = 4   # answer code: the user's request reached a desk closing down and was not done (see project.hand)
RETRY, CRASHED = '重新说了一遍', '软件出错中断了'   # why a piece was cut off, besides how its turn ended

WHO = dict(owner='用户', desk='软件')
YOU_STOPPED = '你停掉了。'   # a stop by the user, as the user reads it on screen; its record and the agents say 用户 (see stopped)
LINKED = re.compile(r'\[([^\]\n]+)\]\(file:///[^)\n]+\)|file:///((?:[^\s/)）。，,]+(?: [^\s/)）。，,]+)*/)*[^\s/)）。，,]*)')   # a file link as a model writes it: the user reads the name, the window finds the file


def PLAIN(text):   # a space in a bare link counts only in a folder's name of a path that is there (新项目 1/精华.mp4)
    def name(m):
        path = m[2] if ' ' not in (m[2] or '') or os.path.exists(('' if re.match(r'[A-Za-z]:', m[2]) else '/') + unquote(m[2])) else m[2].split(' ')[0]
        return m[1] or unquote(path.rstrip('/').split('/')[-1]) + m[2][len(path):]
    return LINKED.sub(name, text)
REF = re.compile(r'@「([^」\n]{1,400})」')   # how a sentence points at a file in the project folder; the window writes it the same way


def pointed(work, text):
    """{path: which file it is now} for each @「path」 in a sentence. A name with 」 in it (「訪談」第一段.mp4) runs to the first 」 after
    which it names something here; when none does, to the first 」, as REF reads it."""
    out, at = {}, 0
    while (start := text.find('@「', at) + 2) >= 2:
        span = text[start:start + 401].split('\n', 1)[0]
        tries = [(span[:i], facts.ident(work, span[:i])) for i in range(1, len(span)) if span[i] == '」']
        path, was = next((t for t in tries if t[1] is not None), tries[0]) if tries else ('', None)
        out.update({path: was} if path else {})
        at = start + len(path)
    return out
POINTED = '\n这句话里 @ 的是项目文件夹里的原文件，按路径直接读，不要复制：{files}。带括号的在回话里提一句。'
NOW = {False: '不在项目文件夹里，不要去读', None: '发话时就没有这个文件'}
RESTORED = ('{name}刚才动了只有你能改的文件（{files}），软件已恢复原样，改动不算数。改过的版本已移到用户文件夹里的「{folder}」，如果是你自己在设置里或手动改的，等成员这一轮干完再改一次，或去那里取回。',
            '有成员刚才动了只有你能改的文件（{files}），软件已恢复原样，改动不算数。改过的版本已移到用户文件夹里的「{folder}」，如果是你自己在设置里或手动改的，等成员这一轮干完再改一次，或去那里取回。')   # shown to the user word for word; the user finds the files in the project
PATIENCE = float(os.environ.get('CREATOR_ASK_PATIENCE') or 600)   # s a question to a teammate is waited for before the asker is told to go on
LATE = '{who}还没答复你的 {n} 号（已经过了 {minutes} 分钟，它可能还在细查）。别干等：先做不靠它的部分，或者先按你自己的判断往下做；它的答复到了软件会发给你。'
OWED = '它也在等你答复它的 {ns} 号。'
FIRST = '\n先用一两句答复要点；要细查的先把答复交了再接着查，查完再补一句。'   # a reviewer once spent most of a job checking with tool after tool, and the asker waited it out
STILL = '话已经发出去了，还没有答复（在等 {names}）。有不依赖答复的事先做；没有就直接结束这一轮，回一句你在等谁。答复一到软件会发给你，你再接着干，不用反复来查。'
LATER = ('已经在后台跑了。软件接手等待，结束这一轮不会停掉后台任务，也不会交活。结果到了软件会自动开启下一轮，把结果和原会话一起交还给你。{n} 号是软件消息号，job_list 里看不到，不能拿去 job_output 或 wait。不要 Start-Sleep、翻目录或查日志。'
         '有不依赖结果的收尾先做。只剩等结果时，下一条只发这句纯文字，不调用任何工具，发完停下。「' + events.WAIT_SAY + '」')   # no number: the user reads it
LATER_WAIT = '你刚才要等的任务已经登记，软件负责等。现在结束本轮，后台仍会继续，不算交活。完成或失败后，软件自动在原会话里发来结果。{n} 号只是消息号，job_list 里看不到，不用 job_output、wait、Start-Sleep，也不查目录。请现在直接回复「' + events.WAIT_SAY + '」不要再调用工具。'
FAULT = dict(before='软件在开工前{step}时出了错，这句话还没交给 AI。再发一次试试。', after='软件自己出了错，这件活停在半路。AI 已经收到这句话，可能做了一部分。' + job.AGAIN_LATER,
             unsure='软件自己出了错，这件活停在半路。这句话可能交给了 AI，也可能没有，AI 没有回过话。' + job.AGAIN_LATER)
TOO_MANY = '这次改了【总数】个文件，太多了，下面只列了【列出】个，剩下的在项目文件夹里。'   # more changed files than the reply lists; the user is told, not only the AI that asked
MOVED = '\n\nAI 干活时留在项目文件夹里的 {n} 个中间文件（{names}）已经收起来了，不再摆在外面。要用的话跟 AI 说一声，它知道放在哪。'   # never the software's hidden folder
FAULT_REST = '还是这样的话，把「第 {n} 件出错」告诉开发的人，出错的原文记在这件活的记录里。'   # the user reads what happened, whether it got the words, what to do
GONE = '这条后台命令没跑完就停了（这件活被停掉过，或者软件重启过），结果没有收到。还要的话重新跑。'
BUDGET = '你和{who}之间这一轮已经来回 {n} 条，到了上限，{what}设这个上限是怕两位 AI 来回绕圈。别再找它了，{how}'   # counted per pair (see post): whom, why, what now
BUDGET_HOW = ('把现状和卡在哪告诉Viola，或者写进你这一轮最后的回话里。', '把现状和卡在哪写进你这一轮最后的回话里，回话照样送得到。')   # with Viola in the pair, going to it is what is stopped
PLAN_CAP = ('{name} 按账号的套餐算额度，一个项目里同时最多 {cap} 位用它的临时帮手（现在：{now}），再多会很快把用户这一周的额度用完。'
            '先等它们交回、撤回用完的，或者叫用别的 AI 的帮手（--base 和 --model）；交出去的活迟迟不交回，就撤回它自己做。')
ABROAD = '小薇用的是国产模型，这件活的帮手也只用国产模型：换一个项目里已有的国产模型（--base 和 --model），或者自己做。'
ASK_BG = '已交给它，是 {n} 号。答复到了会跟着你下一条小工具命令的输出给你；手上没别的事时用 wait 等。'   # asked without waiting
WITHDRAW = re.compile(r'^\W*(?:不用答了|不用回答|不用再答|撤回)')   # how 说明.md says a question to the user is taken back
FOR_OWNER = ('没有发出去：{n} 号是你问用户的问题，答复只能用户自己给。你替用户写的答复不算用户同意，还会以你的名义出现在对话里。'
             '要撤回这个问题，写成 answer {n} "不用答了：原因"；要等用户，先做不靠这个答复的事。')
LEFT = '问这个问题的成员已经不在项目里了，这个问题不用再答。'   # closes what one gone from the team asked and nobody took up
ASKER_GONE = '问这个问题的成员已经不在项目里了，这句话没有交给谁。要接着做，直接对小薇说。'


def job_limit():
    """A job's working time: CREATOR_JOB_LIMIT_S (600 to 43200 seconds), else 4 hours (a whole episode in one job can pass 2).
    A hung turn is stopped long before it (base.STUCK_S), so a long limit never keeps one running."""
    try:
        return min(max(int(os.environ.get('CREATOR_JOB_LIMIT_S') or 14400), 600), 43200)
    except ValueError:
        return 14400


def stopped(by):
    """Why a job was stopped, as its record and the agents put it: by the user, or by the teammate named."""
    return f'{WHO.get(by, by)}停掉了。'


def woken(folder):
    """(wait, done): wait(s) sleeps s seconds at most, ending as soon as a file in `folder` is made, renamed or removed (Windows tells it); a plain sleep elsewhere."""
    try:
        import ctypes
        k32, void = ctypes.WinDLL('kernel32'), ctypes.c_void_p
        k32.FindFirstChangeNotificationW.restype, k32.WaitForSingleObject.argtypes = void, (void, ctypes.c_uint32)
        k32.FindNextChangeNotification.argtypes = k32.FindCloseChangeNotification.argtypes = (void,)
        if (handle := k32.FindFirstChangeNotificationW(str(folder), False, 1)) in (None, void(-1).value):   # 1: FILE_NOTIFY_CHANGE_FILE_NAME
            raise OSError
    except (ImportError, AttributeError, OSError):
        return time.sleep, lambda: None

    def wait(seconds):
        if (told := k32.WaitForSingleObject(handle, int(seconds * 1000))) == 0:   # a change: told again of the next one from now on
            k32.FindNextChangeNotification(handle)
        elif told != 258:   # neither a change nor the time up (WAIT_TIMEOUT): it failed, so a plain sleep
            time.sleep(seconds)
    return wait, lambda: k32.FindCloseChangeNotification(handle)


class Closed(model_kit.Bad):
    """The desk is on its way out and took nothing: the user's words go to the next desk (see project.take_over), never in another's name."""


class Desk:
    def __init__(self, home, work, seats, kit='creator_kit', viola='viola', rules='', plugins=(), limit_s=None, budget=40, owner=False,
                 attended=False, after_round=None, remember=None, history=None, hold=None):
        self.hold, self.decided = hold, set()   # the right to be the folder's one desk (see project.take_over); records of jobs whose ending is settled
        self.home, self.work, self.kit, self.viola = self.fenced(home, work).resolve(), Path(work).resolve(), kit, viola
        self.seats, self.rules, self.plugins, self.limit_s, self.budget, self.owner = seats, rules, list(plugins), limit_s or job_limit(), budget, owner
        self.attended = attended   # is the owner there to answer while this desk runs
        self.after_round, self.remember, told = after_round, remember or (lambda: None), history or (lambda seat, skip=0: '')
        self.history = told if 'skip' in inspect.signature(told).parameters else lambda seat, skip=0: told(seat)   # one given by a caller that
        # knows no job to leave out (the skip) still serves: once it was handed a second argument and the job broke
        self.box, self.lock, self.running, self.results, self.spent, self.open = self.work / kit / 'box', threading.Condition(), {}, {}, {}, True   # spent: messages per pair since the user last spoke
        if self.linked_on_way(self.box) or not self.box.resolve().is_relative_to(self.work):   # before anything is made or written in them
            raise ValueError('项目里的 kit 或 kit/box 是链接或目录联接，可能指到项目外面，软件不打开这个项目。')
        self.seals = {}   # seat -> the seal of what only the user sets its turn is checked against (seal_for)
        self.guards = {}   # seat -> the watch over the project's 素材/ its turn is under (originals_for)
        self.together, self.idle, self.retired_temp, self.lent, self.sessions = {}, set(), {}, {}, set()   # sessions: every one a seat of this desk had, a helper gone among them; lent: viola job -> the harness of this computer a seat that hears was opened on; job record -> the other seats at work in the folder meanwhile (what changed may be theirs); seats blocked on an answer
        # last: seat -> its latest result; stops: seat -> why its job is being stopped; commands: `later` message number -> its seat (None: must die)
        # waited: seat -> seconds it has spent waiting for answers, which do not use up its job's time
        self.handoffs = model_kit.Handoffs(self.work)
        self.last, self.deadlines, self.stops, self.commands, self.waited, self.owner_calls = {}, {}, {}, {}, {}, dict(cancel=self.cancel, paid=self.paid)
        self.levels = {}   # seat -> the thinking level its turn at work started with (job.py); changed since, the user's words wait for its next turn
        self.stood, self.standing = {}, threading.Lock()   # a question asked once for every project (standing.py) -> (since when its work waits, the card's number)
        self.answers = standing.Held(lambda key: self.emit(self.home, 'condition', text=standing.undone(key), live=True))   # what the user answered to them, told from what anything else writes there
        self.asked_at = {}   # number of a question to a teammate -> when it was asked: one not answered within PATIENCE gets its asker told to go on
        self.home.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault('CREATOR_USER_DIR', str(user_dir()))   # plugins and the commands members hand over find the user's folder by this name
        os.environ.setdefault('CREATOR_PROGRAMS_DIR', str(programs_dir()))   # and the programs the software installed (material's local transcription)
        self.live, self.showing = {}, threading.Lock()   # seat -> the piece of words it is saying now, as live/<seat>.json shows it to the window
        for stale in (self.home / 'live').glob('*.json'):   # left by a desk that died: nobody is saying anything now
            stale.unlink(missing_ok=True)
        self.count = max([int(p.name) for p in self.home.glob('jobs/*') if p.name.isdigit()], default=0)
        logged = events.read(self.home)
        self.sequence = max([e.get('seq', 0) for e in logged] + [events.last_seq(p) for p in self.home.glob('jobs/*')], default=0)   # a job's log read from its end only
        self.msgs = model_kit.side('reopened', msgs := messages(logged), other=msgs)   # a command one member passed on to another is told as it was copied, after the software was closed too
        self.permits = listening.Permits(self)
        for m in self.msgs:
            if listening.ours(m) and not listening.valid(self.work, m):
                m['done'] = True
        self.held_told = any(e['kind'] == 'originals.held' and e.get('run', '') == os.environ.get('CREATOR_APP_RUN', '') for e in logged)   # once per opening of the app (no app: once)
        for e in logged:
            if e['kind'] == 'msg.got' and isinstance(e.get('id'), int) and 0 < e['id'] <= len(self.msgs) and isinstance(e.get('job'), int):
                self.msgs[e['id'] - 1]['got'] = e['job']
        for m in self.msgs:
            if isinstance(m['re'], int) and 0 < m['re'] <= len(self.msgs):
                self.msgs[m['re'] - 1]['done'] = True
        left, ended = [], {n for n in {m['got'] for m in self.msgs if m['got'] and not m['done']} if (self.home / 'jobs' / str(n) / 'result.json').exists()}   # only those jobs looked at
        for m in self.msgs:   # work handed to a job that never finished is handed out again
            if m['got'] and m['got'] not in ended and m['to'] in self.seats and not m['done']:
                m['got'] = None
            left += [m] if m['ask'] and not m['done'] and m['to'] not in (*self.seats, 'owner', 'desk') and m['sender'] in self.seats else []   # asked of one gone from the team (a helper the software closed on)
        self.box.mkdir(parents=True, exist_ok=True)
        for seat in seats:
            self.fit(seat)
        self.open = False   # the asker is told nobody answers, and woken by run() like by any answer, not before this desk is made
        self.called = {e['seat'] for e in logged if e['kind'] == 'seat.spawn'}   # every name a helper had here: one made up is never given twice (whose words are whose)
        for name in self.called - {e['seat'] for e in logged if e['kind'] == 'seat.retire'} - set(self.seats):   # a helper the software closed on
            if not self.linked_on_way(folder := self.work / self.kit_of(name)) and folder.resolve().parent == (self.work / self.kit).resolve():   # its tools folder goes: the name can be used again
                shutil.rmtree(folder, ignore_errors=True)
        for m in left:
            self.post('desk', m['sender'], f'{m["to"]} 已经不在了（软件上次关掉时它还没答完），这个问题没人答。你自己接着做，或者重新找人。', re=m['id'])
        for name in {m['sender'] for m in self.msgs if m['ask'] and not m['done']} - {*self.seats, 'owner', 'desk'}:   # asked by one gone (removed, a helper the software closed on)
            self.forget(name)
        self.open = True
        try:   # macOS only: the software was cut off last time; the originals are put back as the project opens, not when a member next starts
            if back := originals.recover(self.work):
                self.emit(self.home, 'originals.moved', sender='desk', audience='owner', text=back[0], **back[1])
        except Exception:   # noqa: BLE001  the project opens all the same; originals_for looks again
            pass
        # who sent a request is known by a key only the software hands out: each seat's in its harness's environment (never on disk in
        # the folder), the user's in the user's own folder; what a request says about its sender is never believed
        self.spend_key = priced.spend_key() or secrets.token_hex(32)   # marks the user's own yes to spending: in memory alone
        self.door = threading.local()   # .outside: the words this thread has in hand came in by a door that is not the user's alone (priced.proof)
        self.tokens, self.owner_key, self.nonces = {}, secrets.token_hex(16), set()   # nonces: the names of the signed requests taken, each good once
        if owner:
            events.save(owner_key(self.work), self.owner_key)
        events.save(self.box / 'alive', os.getpid())   # in one step: a window reading it never finds it half written
        self.kit_reached = set()   # the jobs at least one kit command of has reached the software (heard() is what the user said)
        [self.answers.look(key) for given in model_kit.plugins(self.plugins).values() for key in standing.keys(given)]   # before any member is at work
        self.answering, self.postman = [], threading.Thread(target=self.mailbox, daemon=True)
        self.postman.start()

    @staticmethod
    def fenced(home, work):
        """`home` as it is, unless it is a link or a junction leading out of the project `work`: resolved first, every fence after it would be off."""
        if facts.leads_out(home, work):
            raise ValueError('项目里的 .creator 是指到项目外面的链接或目录联接，软件不打开这个项目。')
        return Path(home)

    def token_of(self, seat):
        """The key a seat's harness carries (CREATOR_KIT_TOKEN, and CREATOR_KIT_PASS for a shell that drops names like that), made on first use and kept for this desk's life."""
        with self.lock:
            return self.tokens.setdefault(seat, secrets.token_hex(16))

    def sender(self, request, nonce=''):
        """Whose request this is, by its key alone: 'owner', a seat, or None. The launchers are looked at first. A request is signed
        with its sender's key under its own name (nonce) and a name is good once; a key given whole is still taken."""
        self.launchers_kept()
        keys = ([('owner', self.owner_key)] if self.owner else []) + list(self.tokens.items())
        if mac := str(request.get('mac') or ''):
            who = next((seat for seat, mine in keys if nonce and secrets.compare_digest(mac, events.signed(mine, nonce, request))), None)
            if who is None or nonce in self.nonces:
                return None
            self.nonces.add(nonce)
            return who
        key = str(request.get('token') or '')
        return next((seat for seat, mine in keys if key and secrets.compare_digest(key, mine)), None)

    def users_key(self):
        """What to mark the words in hand with as the user's own; '' when another program brought them, or nobody can tell who did (priced.proof)."""
        return '' if getattr(self.door, 'outside', False) else self.spend_key

    def paid(self, name, *args):
        """May this one paid call of an external tool go? Asked by the software's own launcher of the user's tools (tools/mcp_launch.py), which runs
        inside a member's harness and so never holds the key the user's yes is marked with. A yes is used up by it."""
        said, code = model_kit.run_plugin(name, [priced.ALLOWING, *args], dict(work=str(self.work), spend_key=self.spend_key, take=priced.take))
        return said if code else '', code   # the launcher takes any words for a no, and run_plugin may put a reminder about a film behind a yes

    def background(self, seat, command, cwd, env, checks=None):
        """A `later` command (kit.background): a member's own command runs at low integrity when the user turned that on, as the member
        itself does (started here at the desk's level, a member out of the sandbox had the desk read the keys for it); a plugin's
        command (@name) is the software's and stays at the desk's level, as its keys need."""
        argv = model_kit.handle(command, self.plugins, self.work)
        if argv is not command and (defaults := model_kit.SERVICES.get(command[0].lstrip('@'), {}).get('later_defaults')):
            argv.extend(defaults(self.work, self.number_of(seat), command))   # only the installed plugin's waiter
        member = self.seats.get(seat, {}).get('base')
        if member and argv is command and os.name == 'nt':   # a plugin, named with its @ or without, is no member's own command
            from ..bases import lowbox
            if lowbox.on():
                import tempfile
                log = tempfile.TemporaryFile()
                try:
                    return lowbox.spawn(None, [shutil.which(argv[0]) or argv[0], *argv[1:]], work=self.work, cwd=cwd if Path(cwd).resolve().is_relative_to(Path(self.work).resolve()) else self.work, env=env, stdin=subprocess.DEVNULL, stdout=log,
                                        stderr=subprocess.STDOUT), log
                except OSError as error:
                    log.close()
                    raise model_kit.Bad(f'这条命令起不来：{error}。') from None
        if sys.platform == 'darwin' and argv is command:   # 苹果没有作业对象：成员自己的命令由 keep.py 看着，停的时候它起过的一起收
            try:
                argv = command = kept(command, env=env, cwd=cwd)
            except OSError as error:
                raise model_kit.Bad(f'这条命令起不来：{error}。程序名和每个参数分开写，不要给整条命令加引号。') from None
        if argv is not command and priced.checks(model_kit.plugins(self.plugins).get(command[0].lstrip('@')) or {}):   # the plugin's own waiter, never a member's command
            env = dict(env, CREATOR_SPEND_KEY=self.spend_key)
        got = model_kit.background(argv, cwd, env, checks) if checks is not None and argv is not command else model_kit.background(argv, cwd, env)
        if argv is command:   # a member's own command: in a job of its own, as its harness is, so the guard around the desk (which lets a plugin's keeper break away) does not let this one
            bind(got[0])
            if sys.platform == 'darwin':
                got[0].kept = True   # kill_tree 认这个：先叫 keep.py 收
        return got

    def launcher(self, seat):
        return model_kit.LAUNCHER.format(box='box' if seat == self.viola else '../box', seat=seat)

    def launchers_kept(self):
        """Every seat's tool.py as fit() wrote it, looked at before any request is answered and as any member's call is said (one
        member rewrote Viola's launcher, Viola's key was written where it could read it, and it then spoke as Viola). One that differs:
        all are written again and every key is changed at once, so a key let out is good for nothing; the turns at work get theirs anew."""
        changed, missing = [], []
        for seat in list(self.seats):
            path = self.work / self.kit_of(seat) / 'tool.py'
            try:
                changed += [] if path.read_text(encoding='utf-8') == self.launcher(seat) else [seat]
            except FileNotFoundError:   # gone, or not written yet: nothing in it ran
                missing.append(seat)
            except (OSError, UnicodeDecodeError):
                changed.append(seat)
        if not changed and not missing:
            return True
        with self.lock:
            self.tokens.clear() if changed else None
            for seat in list(self.seats) if changed else missing:
                try:
                    self.fit(seat)
                except (OSError, ValueError) as error:   # made read-only, or a folder put in its place: the keys are changed all the same, and
                    self.emit(self.home, 'kit.unwritten', seat=seat, error=type(error).__name__)   # no request is left unanswered for it
        if not changed:
            return True
        self.emit(self.home, 'kit.rewritten', seats=changed)
        return False

    def fit(self, seat):   # the seat's kit folder and the launcher its model calls
        folder = self.work / self.kit_of(seat)
        folder.mkdir(parents=True, exist_ok=True)
        skill = folder / 'ui4a' / 'SKILL.md'
        if self.linked_on_way(skill) or self.linked_on_way(folder / 'tool.py'):
            raise ValueError('项目成员的工具目录或文件是链接。')
        (folder / 'tool.py').write_text(self.launcher(seat), encoding='utf-8')
        skill.parent.mkdir(exist_ok=True)
        skill.write_bytes((Path(__file__).resolve().parents[2] / 'presets/ui4a/SKILL.md').read_bytes())

    def resume(self):
        with self.lock:
            for seat in self.seats:
                if seat not in self.running and self.wakes(seat, self.pending(seat)):
                    self.running[seat] = None
                    threading.Thread(target=self.work_seat, args=(seat,), daemon=True).start()

    def cancel(self, seat='', by='owner', jobs=''):   # by: 'owner', 'desk' (the software), or the seat that stopped it; jobs: '3,4', only these pieces of work ('' any)
        """Stop what one seat (or every seat) is doing now, or the job it left waiting for an answer. See finish for what ends with it."""
        retire_parent, only = False, {int(n) for n in jobs.split(',') if n}
        with self.lock:
            targets = {seat} if seat else set()
            if seat == self.viola:
                targets |= {n for n, info in self.seats.items() if info.get('temp') and info.get('parent') == self.viola}
            hit = [name for name in self.running if (not seat or name in targets) and (not only or self.number_of(name) in only)]
            if self.viola in hit or not only and seat in ('', self.viola):
                self.permits.ready.clear()
                hit.extend(n for n in self.permits.active if n in self.running and n not in hit)
                self.permits.active.clear()
            elif seat and (not only or seat in hit):
                self.permits.active.pop(seat, None)
            self.stops.update({name: self.stops.get(name, by) for name in hit})   # who stopped it: the record keeps that, not only the words; the first stop's (the user's, before the software retires the helper)
            for name in [n for n in hit if self.running[n] and not self.over(n)]:   # not one handing back: that job is over
                # what is queued for it ends with this job; a question asked from now on is its next job
                self.take(name, self.number_of(name), asks=True, via='stop')   # ended with it, never read: the window says it did not reach it
            for name in [n for n in list(self.seats) if n not in self.running and 'open_card' in self.seats[n] and (not seat or n in targets) and (not only or self.latest(n) in only)]:
                self.unwait(name, by)
                hit.append(name)
                if name == self.viola:
                    retire_parent = True
            self.lock.notify_all()
        if by == 'owner' and (whose := hit if only else targets or ['*']):
            standing.let_go(self.work, whose)
        if retire_parent:
            self.retire_temp_seats(self.viola, reason='parent_cancelled')
        return dict(status='noted', why=f'正在停：{"、".join(hit)}。' if hit else '现在没有在干的活。')

    def latest(self, name):
        return max((m['got'] for m in self.msgs if m['to'] == name and m['got']), default=0)   # the job it ended waiting in, when it waits

    def unwait(self, name, by):
        """Under the lock: end the job a seat left waiting for an answer, as stopped by `by`."""
        number = self.latest(name)
        record, _ = self.home / 'jobs' / str(number), self.seats[name].pop('open_card')
        result = dict(events.load(record / 'result.json'), status='cancelled', group=events.GROUP['cancelled'], why=stopped(by), by=by)
        self.end(name, number, result)   # it reads as waiting until the record says it ended
        facts.unwatch(record)
        [self.post('desk', name, f'这件活被{WHO.get(by, by)}停掉了，这个问题不用再等。', re=m['id']) for m in self.waits(name)]   # it waits for nothing now

    def forget(self, name):
        """One is gone from the team: what it asked that nobody took up yet is closed (the user's question among them), so nobody works
        for no one; a question a member is at work on is answered into the record when it is done (see post)."""
        with self.lock:
            [self.post('desk', name, LEFT, re=m['id']) for m in self.waits(name) if m['got'] is None]

    def stop_why(self, seat):
        return stopped(self.stops[seat]) if seat in self.stops else None

    def hand(self, context, record, entry, name, file):
        """A plugin's file handed to another plugin's command, as its plugin.json hands says (previs's cut list made into an
        episode through cut new --plan, the way a member would): {"as": the ctx name, "to": the plugin, "argv": with {name} and {file},
        "under": the project folder the file must be in, "types": its suffixes}. Only a file in that folder, relative to the project, no link on
        the way. (text, code) as that plugin answers."""
        argv, under, types = entry.get('argv'), entry.get('under'), entry.get('types') or []
        if not (isinstance(argv, list) and all(isinstance(x, str) for x in argv) and isinstance(under, str) and under.strip('/')):
            return '这个插件写的交接方式不对，没有交出去。', 1
        if not isinstance(name, str) or not name.strip() or not isinstance(file, str) or not file.strip():
            return '没给名字或文件。', 1
        rel, kinds = Path(file.replace('\\', '/')), '、'.join(types) or '文件'
        told = f'只认 {under.strip("/")}/ 下的 {kinds}，相对项目写：{file}'
        if rel.is_absolute() or rel.drive or '..' in rel.parts or types and rel.suffix.lower() not in types:
            return told, 1
        full = self.work / rel
        if not full.resolve().is_relative_to((self.work / under.strip('/')).resolve()) or self.linked_on_way(full) or not full.is_file():
            return told, 1
        ctx = {k: v for k, v in context.items() if k != entry.get('as')}
        ctx['emit'] = lambda kind, **f: record and events.emit(record, f'{entry["to"]}.{kind}', **f)
        target, command = entry['to'], [x.replace('{name}', name).replace('{file}', rel.as_posix()) for x in argv]   # names only from the plugin's own plugin.json
        out = model_kit.run_plugin(target, command, ctx)
        return out if isinstance(out, tuple) else (str(out), 0)

    def made_said(self, record):
        """No card to deliver, no check of the user's: what plugins made in this job (their `made` events with file or files) is said as it is,
        there and not empty, never as checked (a check that found no delivery file must not read as a check of the delivery)."""
        if not record:
            return ''
        names = [f for e in events.read(record) if str(e.get('kind', '')).endswith('.made')
                 for f in ([e['file']] if isinstance(e.get('file'), str) else e.get('files') if isinstance(e.get('files'), list) else []) if isinstance(f, str) and f]
        seen = []
        root = self.work.resolve()
        for name in dict.fromkeys(names):
            path = (Path(name) if Path(name).is_absolute() else self.work / name).resolve()
            if not path.is_relative_to(root):   # one outside the project is never looked at, only named
                seen.append(f'{Path(name).name}（不在项目里，没看）')
                continue
            size = path.stat().st_size if path.is_file() else -1
            seen.append(f'{path.relative_to(root).as_posix()}（' + ('没找到' if size < 0 else '是空文件' if size == 0 else f'在，{size / 1e6:.1f} MB' if size >= 1e5 else f'在，{size} 字节') + '）')
        return (MADE_UNCHECKED.format(files='、'.join(seen[:12]) + f' 等 {len(seen)} 个' * (len(seen) > 12)) if seen else '')

    def linked_on_way(self, path):   # a link or a junction at `path` or any folder between it and the project
        return any(facts.linked(p) for p in (path, *path.parents) if p != self.work and p.is_relative_to(self.work))

    def mates(self, seat):
        """The rest of the team for a plugin to name: seat, title, trade, and whether `seat` put a question to it in the piece of work at hand."""
        with self.lock:
            first = min((m['id'] for m in self.msgs if m['sender'] == 'owner' and m['ask'] and not m['done']), default=None)
            asked = {m['to'] for m in self.msgs if first and m['id'] >= first and m['sender'] == seat and m['ask']}
            return [dict(seat=s, title=title_of(i, s), trade=i.get('trade') or '', asked=s in asked) for s, i in self.seats.items() if s != seat]

    def heard(self):
        """What the user said in the piece of work at hand, from its first question still open on: (their words, the question they answer).
        A job a user's question did not start (its first one closed) hears from what the user said that a running job took (an
        answer to Viola's own question was heard as nothing, its consent never counted)."""
        with self.lock:
            first = min((m['id'] for m in self.msgs if m['sender'] == 'owner' and (m['ask'] and not m['done'] or m['got'] and m['got'] == self.number_of(m['to']))), default=None)
            return [(m['text'], self.msgs[m['re'] - 1]['text'] if type(m['re']) is int and 0 < m['re'] <= len(self.msgs) else '')   # a number no message has
                    for m in self.msgs if first and m['id'] >= first and m['sender'] == 'owner']   # answers nothing asked

    def kit_of(self, seat):
        return self.kit if seat == self.viola else f'{self.kit}/{seat}'

    def sticky_card(self, seat):
        """Compact <=450-char hard-rule reminder card for `seat`."""
        info = self.seats[seat]
        others = {n: o for n, o in self.seats.items() if n != seat}
        others = {n: dict(o, title=o.get('title') or '小薇') if n == self.viola else o for n, o in others.items()}   # a member's card names who leads as the user hears it
        return memory.build_sticky_card(seat, info.get('title') or '', self.kit_of(seat), '当前项目文件夹', others, (['只读成员：只能读文件和给建议，禁止新建、修改或删除项目里的任何文件'] if info.get('read_only') else []) + list(memory.chosen_rules()),
                                        persona=model_kit.persona('一句话版') if seat == self.viola else '')

    def quota_reset(self, base_name, is_quota=False, now=None):
        return quota_reset(base_name, is_quota=is_quota, now=now)

    def propose_preference(self, text):
        """Add a model-proposed preference to the pending queue ONLY (never touches approved profile or .creator/)."""
        return memory.propose_preference(text, source_project=self.work.name)

    def active_temp_seats(self, parent=None):
        return [n for n, info in self.seats.items() if info.get('temp') and (parent is None or info.get('parent') == parent)]

    def spawn_temp_seat(self, seat, name, about='', title='', trade=None, base=None, model=None, asked_in=None, hears=False, clip=None):
        """Viola-only creation of a controlled temporary seat (max MAX_TEMP_SEATS), inheriting workspace & no-spend rules.
        asked_in: the number of Viola's job its request came from; one from a job that ended creates nothing for the next."""
        if seat != self.viola:
            raise model_kit.Bad('只有小薇能叫临时帮手。')
        name = str(name or '').strip()
        made_up = not name.isascii()   # a name in the user's words (听写帮手): the title they see; its folder and commands get an English one
        title, name = (str(title or '').strip() or name, 'hearer' if hears else 'helper') if made_up else (title, name)
        if not name or not name.isascii() or not name.replace('-', '').replace('_', '').isalnum() or name in ('viola', 'owner', 'desk', 'box'):
            raise model_kit.Bad(f'临时帮手的名字只用英文字母、数字、横线或下划线，且不能用保留名：{name}')
        if trade and Path(trade).name != trade:
            raise model_kit.Bad(f'工种只写名字：{trade!r}')
        if len(name) > 32 or len(str(title or '').strip()) > 40:   # names that fit the hard-rule card of every seat
            raise model_kit.Bad('临时帮手的名字最多 32 个字符，称呼最多 40 个字。')
        hears = hears or bool(EARS_NAMED.search(str(title or '')))
        route = listening.scope(base, model, clip) if hears else None
        viola_info, home = self.seats[self.viola], job.home_only(self)
        base_name = base or viola_info['base']
        if base_name not in job.bases.ALL:
            raise model_kit.Bad(f'没有叫 {base_name} 的底座。')
        if base and base != viola_info['base'] and not model:
            raise model_kit.Bad('指定别的底座时，也要同时给出 --model。')
        model_name = model or viola_info['model']
        configured = {(i['base'], i['model']) for i in self.seats.copy().values() if not i.get('temp')}
        hearing = job.bases.hears(base_name, model_name)
        if hears and not hearing:
            raise model_kit.Bad(NO_EARS.format(kit=self.kit))
        if home and job.bases.domestic(base_name, model_name) is False:   # a domestic job's every helper domestic, not only the one that listens
            raise model_kit.Bad(ABROAD)
        if base_name not in job.bases.ALL:
            raise model_kit.Bad(f'这个 AI 程序（{base_name}）已不再内置，请到成员栏换一家。')
        # the host's own check, the same as for every seat's every turn: a route the user set up for a seat of the project, or listed
        borrowed = hears and (base_name, model_name) not in configured
        if job.bases.ALL[base_name].billed and (base_name, model_name) not in configured and not allowed(base_name, model_name) and not (
                borrowed and base_name in job.hearers_for(self) and model_name == job.ear(base_name)):
            raise model_kit.Bad(f'临时帮手只能用项目里用户已经给成员设好的底座和模型，{base_name} 的 {model_name} 不在其中，用户也没把它写进允许的线路。换一个项目里已有的模型。')

        def still(job_then=None):   # under the lock: Viola's job that asked is the one at work, not stopped and not handing back
            if seat not in self.running or seat in self.stops or self.over(seat) or job_then not in (None, self.number_of(seat)):
                raise model_kit.Bad('小薇这件活已经结束或被停了，临时帮手没有叫来。')
            return self.number_of(seat)
        with self.lock:
            parent_job = still(asked_in)
            if hears:
                permit = self.permits.request(route)
        driver = job.bases.get(base_name)
        try:   # a slow look at the harness, outside the lock: the job that asked may end meanwhile, so it is looked at again below
            driver.preflight(model_name)
            if hears:
                driver.ready_for(self.work)
        except Stop as why:
            if hears:
                raise model_kit.Bad(f'{why} ' + NO_EARS.format(kit=self.kit)) from None
            raise model_kit.Bad(f'{why} 临时帮手没有叫来。') from None
        usable, why = driver.usable()
        if usable is False:
            if hears:
                raise model_kit.Bad(f'{driver.title} 现在用不了：{why}。' + NO_EARS.format(kit=self.kit))
            raise model_kit.Bad(f'{driver.title} 现在用不了：{why}。临时帮手没有叫来。')
        with self.lock:
            still(parent_job)
            if hears and (self.permits.ready.get(tuple(route)) is not permit or not listening.valid(self.work, permit, 'yes')):
                raise model_kit.Bad(listening.EXPIRED)
            if self.linked_on_way(kit := self.work / self.kit) or not kit.resolve().is_relative_to(self.work):   # before a name in it is looked at
                raise model_kit.Bad('项目里的 kit 文件夹是链接或目录联接，临时帮手没有叫来。')
            # one folder per seat in the kit, on a system that may not tell case apart: no name another seat, the mailbox, a device or an old folder has
            taken = {n.casefold() for n in [*self.seats, *getattr(self, 'project', {}).get('removed', {}), *(p.name for p in (kit.iterdir() if kit.is_dir() else ()))]}
            taken |= {n.casefold() for n in self.called} if made_up else set()   # a name of a helper gone: what it said stays its own
            name = next((n for k in range(1, 99) if (n := name + str(k) * (k > 1)).casefold() not in taken | RESERVED), name) if made_up else name   # helper, helper2, …
            title = next((t for k in range(1, 99) if (t := title + f' {k}' * (k > 1)) not in {i.get('title') for i in self.seats.values() if not i.get('retiring')}), title) if title else title   # no two the user cannot tell apart, a title given or a Chinese name
            if name.casefold() in taken | RESERVED:
                raise model_kit.Bad(f'名字 {name} 已被占用，换一个名字。')
            active, (most, plan) = self.active_temp_seats(), model_kit.PARALLEL[job.parallelism()]   # read at each call: the setting changed counts from the next helper
            most = min(most, MAX_TEMP_SEATS)
            if len(active) >= most:
                raise model_kit.Bad(f'临时帮手最多同时存在 {most} 个，现在在场 {len(active)} 个（{"、".join(active)}）：等它们交回、用 retire 撤回用完的，或者自己先做。')
            if (cap := min(job.bases.ALL[base_name].at_once or 0, plan)) and len(same := [n for n in active if self.seats[n].get('base') == base_name]) >= cap:   # a plan's own limit never raised
                raise model_kit.Bad(PLAN_CAP.format(name=job.bases.ALL[base_name].title, cap=cap, now='、'.join(same)))
            try:
                (made := self.work / self.kit_of(name)).mkdir(parents=True, exist_ok=False)   # its own, new: only then is it removed with the seat
            except FileExistsError:
                raise model_kit.Bad(f'名字 {name} 已被占用，换一个名字。') from None
            shown_title, st, kit_st = (title or '').strip() or next(t for k in range(1, 99) if (t := HELPER[hears] + f' {k}' * (k > 1)) not in {i.get('title') for i in self.seats.values()}), os.lstat(made), os.lstat(kit)   # it, the kit it is in, and where it really is
            self.seats[name] = dict(base=base_name, model=model_name, session=None, title=shown_title, named=bool((title or '').strip()), about=str(about or '').strip(), trade=trade or ('听写' if hears else None), temp=True, parent=seat,
                                    parent_job=parent_job, owned_kit=[st.st_dev, st.st_ino, kit_st.st_dev, kit_st.st_ino, os.path.normcase(str(made.resolve()))],
                                    since=self.count, mail=len(self.msgs))   # jobs and words for its name before this were another helper's: never told as its own (project.history, pending)
            if hears:
                self.seats[name]['clip'] = clip
                self.permits.bind(permit, name, self.seats[name])
            self.fit(name)
            self.called.add(name)
            if borrowed:
                self.lent[parent_job] = driver.title
        self.emit(self.home, 'seat.spawn', sender=seat, seat=name, title=shown_title, base=base_name, model=model_name,
                  parent=seat, parent_job=parent_job, temp=True, named=bool((title or '').strip()))   # named: Viola's own title, even one spelled like the seat
        return dict(seat=name, title=shown_title, base=base_name, model=model_name, active=len(self.active_temp_seats()), hears=hearing, most=most, **({'clip': clip} if hears else {}))

    def retire_temp_seat(self, by, name, reason='retired'):
        """Retire one temporary seat: from this moment it takes no work and still counts toward the cap; its job is stopped and questions
        to it are answered. Once its worker has finished its job and left, its kit folder goes and seat.retire is written (drop).
        Retired by Viola while it still owes others (owing), nothing is stopped: it finishes that first. A retire by the software or the user stops at once."""
        if by not in (self.viola, 'desk', 'owner'):
            raise model_kit.Bad('只有小薇能撤回临时帮手。')
        with self.lock:
            info = self.seats.get(name)
            if not info or not info.get('temp'):
                raise model_kit.Bad(f'{name} 不是可撤回的临时帮手。')
            retiring = info.setdefault('retiring', dict(by=by, reason=reason, finishing=True))
            self.permits.active.pop(name, None)
            retiring['finishing'] = retiring.get('finishing') and by == self.viola and not info.get('clip')   # once the software or the user retired it, nothing is finished
            owed = self.owing(name)
            owes = [(WHO.get(m['sender']) or title_of(self.seats.get(m['sender'], {}), m['sender']), ' '.join(m['text'].split())) for m in owed]
            title, busy = info.get('title') or name, (name in self.running or 'open_card' in info) and not owed   # what it does for another is not stopped with it (配乐 lost its ear)
        if busy:
            self.cancel(name, by=by)
        with self.lock:
            for m in [m for m in self.msgs if m['to'] == name and m['ask'] and not m['done'] and m['got'] is None and m not in owed]:   # one it took is answered by its ending
                self.post('desk', m['sender'], f'临时帮手 {title}（{name}）已经撤回，这个问题没人答。', re=m['id'])
            gone = not owed and self.lock.wait_for(lambda: name not in self.running, 15)
        self.drop(name)
        return dict(seat=name, title=title, reason=reason, **({} if gone else dict(state='retiring')), owes=[f'{who}托的「{said[:40]}{"…" * (len(said) > 40)}」' for who, said in owes])

    def owing(self, name):
        """Under the lock: what a helper Viola is retiring still has to answer for others here (a member, the user); Viola's own goes with it."""
        return [m for m in self.msgs if m['to'] == name and m['ask'] and not m['done'] and m['sender'] != self.viola and m['sender'] in (*self.seats, 'owner')] if (
            self.seats.get(name, {}).get('retiring') or {}).get('finishing') else []

    def drop(self, name):
        """A retiring seat whose worker has left: out of the team, its key and kit folder gone, seat.retire written. Once; never while it works
        or still owes others an answer (a job of theirs waiting for one)."""
        with self.lock:
            info = self.seats.get(name)
            if not info or 'retiring' not in info or name in self.running or self.owing(name):
                return
            self.seats.pop(name)
            self.tokens.pop(name, None)
            self.retired_temp[name] = info.get('title') or name
        folder, own = self.work / self.kit_of(name), info.get('owned_kit') or [None] * 5
        try:   # only the folder made new for it, still that one by its id, in the same kit, where it was: never through a link put on the way
            if self.linked_on_way(folder):   # before it or the kit is looked at
                raise OSError
            st, kit_st, real = os.lstat(folder), os.lstat(self.work / self.kit), folder.resolve()
            kept = os.path.normcase(str(real)) == own[4] and real.is_relative_to(self.work)
        except (OSError, RuntimeError):
            st, kept = None, False
        if kept and [own[1], own[3]] == [st.st_ino, kit_st.st_ino] and (sys.platform == 'darwin' or [own[0], own[2]] == [st.st_dev, kit_st.st_dev]):   # a Mac may number its volumes anew at every start
            shutil.rmtree(folder, ignore_errors=True)
        self.forget(name)
        self.emit(self.home, 'seat.retire', sender=info['retiring']['by'], seat=name, title=self.retired_temp[name], reason=info['retiring']['reason'], temp=True, named=bool(info.get('named')))

    def retire_temp_seats(self, parent=None, reason='parent_ended'):
        """Auto-retire all active temporary seats belonging to `parent` (or all when None)."""
        retired = []
        for name in list(self.active_temp_seats(parent)):
            try:
                retired.append(self.retire_temp_seat('desk', name, reason=reason))
            except model_kit.Bad:
                continue
        return retired

    def opening(self, seat, card=None):
        """What an agent is told when its session starts, and again after its harness condensed the conversation. Kept in its kit folder too.
        card: the sticky card going out again on its own, so the copy it points to says the same; job.py counts it as sent once the harness answers."""
        info, mates = self.seats[seat], {name: dict(other, hears=job.bases.hears(other['base'], other['model']))
                                        for name, other in self.seats.items() if name != seat}
        named = events.meta(self.home / 'project.json').get('name')   # what the user calls the project, one short line with no placeholder in it (a member can write project.json)
        said = model_kit.brief(self.kit_of(seat), mates, self.owner, self.plugins, seat == self.viola, info.get('title'), info.get('about'),
                               has=('mcp',) * (info['base'] in job.bases.ALL and bool(job.bases.get(info['base']).mcp)), parallel=(tier := job.parallelism()), ui=(face := job.interface()), project=re.sub(r'[\s{}`]+', ' ', named).strip()[:40] if isinstance(named, str) and named.strip() else self.work.name)   # a base that mounts the external tools itself is not told the plugin's way to them
        if card is None:   # the whole opening sent: the 并行档 this session was told, a change said with Viola's next job (job.run); a card sent again alone tells none
            info['told_parallel'], info['told_ui'] = tier, face
            info['told_persona'] = model_kit.persona_mark('人设卡' if seat == self.viola else '成员版')
        from ..bases import lowbox
        base_parts = (said, self.rules(seat) if callable(self.rules) else self.rules, lowbox.told())   # told(): whether the isolation is on, for the member to say when it is what stops a job
        told, card = card is None, card or self.sticky_card(seat)
        profile = memory.UserProfile().render_profile_snippet()
        if told:
            info['card_hash'], info['turns_since_card'] = memory.card_hash(card), 0
        text = '\n\n'.join(p for p in (*base_parts, card, profile) if p)
        (self.work / self.kit_of(seat) / '说明.md').write_text(text, encoding='utf-8')
        return text

    def emit(self, record, kind, **fields):
        with self.lock:
            self.sequence += 1
            return events.emit(record, kind, seq=self.sequence, **fields)

    def speak(self, seat, number, text, record, start=False):
        """The next bit of what it is saying (start: a new piece begins, so one still open was cut off). The piece so far goes to
        live/<seat>.json whole, at most every LIVE_S; what came in between is written when that time is up, more words or not."""
        now = self.live.get(seat)
        if start and now and now['job'] == number and now['state'] == 'speaking':
            self.hush(seat, number, record, RETRY)
        if not now or now['job'] != number or now['state'] != 'speaking':
            same = now and now['job'] == number   # the pieces of this job cut off before go along, so a read that missed one still sees it
            cuts = now['cuts'] + [{k: now[k] for k in ('part', 'said', 'why')}] * (now['state'] == 'cut') if same else []
            now = self.live[seat] = dict(seat=seat, job=number, part=now['part'] + 1 if same else 1, seq=0, text='', state='speaking', said=None, why=None,
                                         cuts=cuts, shown=0, written='', timer=None)
        now['raw'] = now.get('raw', '') + text
        now['text'] = model_kit.side('recorded', now['raw'], partly=True, other=now['raw']) if '_' in now['raw'] else now['raw']   # as the record will have it
        if time.time() - now['shown'] >= LIVE_S:
            self.show(now)
        elif not now['timer']:
            now['timer'] = threading.Timer(LIVE_S, lambda: now['state'] == 'speaking' and now['text'] != now['written'] and self.show(now))
            now['timer'].daemon = True
            now['timer'].start()

    def spoke(self, seat, number, event):
        """The piece it was saying is whole: the record's words for it (`said`: that say event's seq), which the window puts in its place."""
        now = self.live.get(seat)
        if now and now['job'] == number and now['state'] == 'speaking':   # only what was shown as it came is closed here
            text = event['text'].strip()   # as the timeline shows it; nothing but blanks is not shown there at all
            now.update(text=text, state='done', said=event['seq'] if text else None)
            self.show(now)

    def hush(self, seat, number, record, why, limit=False):
        """Its turn ended in the middle of a piece, or at its output limit (`limit`), or it began again: the piece is marked cut and why,
        and one never closed is kept so in the record. Returns (the words cut off that are not in its answer yet, why), or None.
        At the output limit the answer is cut wherever it stopped: with no piece shown as it came (a harness that hands out whole pieces) too."""
        now = self.live.get(seat)
        if now and now['job'] == number and now['state'] == 'speaking':
            now.update(state='cut', why=why, said=self.emit(record, 'say.cut', text=now['text'], why=why)['seq'])
            self.show(now)
            if now['text'].strip():
                return now['text'].strip(), why
        elif now and now['job'] == number and now['state'] == 'done' and limit:   # whole as a piece, but the answer stopped there
            now.update(state='cut', why=why)
            self.show(now)
        return ('', why) if limit else None

    def show(self, now):
        with self.showing:   # its own turn and the timer for what came in between
            now.update(shown=time.time(), seq=now['seq'] + 1, written=now['text'], timer=None)
            try:
                events.save(self.home / 'live' / f'{now["seat"]}.json', dict({k: v for k, v in now.items() if k not in ('raw', 'shown', 'written', 'timer')}, t=round(now['shown'], 3)))
            except OSError:   # held by a reader too long: only the window's view lags, the turn goes on
                pass

    def eyes(self, seat):
        return [name for name, info in self.seats.items() if name != seat and not info.get('blind')]

    # ---- messages

    def post(self, sender, to, text, ask=False, card=None, re=None, files=(), fixes=None, covers=None, cut=None, withdrawn=False, shown='', delivered=(), run='', click=None):
        with self.lock:
            if not self.open and sender == 'owner':   # the desk is on its way out: say so, the message would sit there unseen
                raise Closed('台子正好停了，这句话没有递到，请再发一次。')
            if to not in self.seats and to != 'owner' and not (to == 'desk' and ask and sender in self.seats) and not (re and self.msgs[re - 1]['sender'] == to):   # an answer to one gone stays in the record
                raise model_kit.Bad('项目里没有这一位了。' if to in getattr(self, 'project', {}).get('removed', {}) else f'这里没有叫 {to} 的。可以找：{"、".join(self.seats)}。')   # as serve says it
            if to in self.seats and self.seats[to].get('retiring') and not re:
                raise model_kit.Bad(f'临时帮手 {to} 正在撤回，不再接活。')
            if not re and self.seats.get(to, {}).get('clip') and (not self.permits.allowed(to) or ask and self.seats[to].get('assigned')):
                raise model_kit.Bad(listening.USED)
            if re and listening.ours(self.msgs[re - 1]) and sender != 'desk':
                if sender != 'owner':
                    raise model_kit.Bad(listening.ONLY)
                text = self.permits.answer(self.msgs[re - 1], click)
            workflow = card.get('workflow') if sender == 'owner' and ask and card else None
            if workflow is not None:   # the choice travels with the message but never becomes a delivery card
                card = {k: v for k, v in card.items() if k != 'workflow'} or None
            if card and (outside := [rel for rel in card.get('deliver') or {} if not check.inside(self.work, rel)]):   # names the gate would read and rewrite
                raise model_kit.Bad(f'要交的文件只能写项目文件夹里的相对路径，这些不行：{"、".join(map(str, outside[:5]))}。')
            if sender == 'owner':
                self.spent = {}
            elif 'desk' not in (sender, to) and to != 'owner' and (ask or re):   # a note starts nobody's work: no circle; nothing said to the user is held back (its last report among them); each pair on its own: six helpers at work side by side never use up one another's, two going round and round still stop
                pair = frozenset((sender, to))
                self.spent[pair] = self.spent.get(pair, 0) + 1
                if self.spent[pair] > self.budget:
                    other = sender if re else to   # an answer goes all the same (see reply): the asker reads this, about the one answering
                    title = title_of(self.seats[other], other) if other in self.seats else WHO.get(other, other)
                    raise model_kit.Bad(BUDGET.format(who=title + f'（{other}）' * (other in self.seats and title != other), n=self.budget,
                                                      what='它这次的答复照样附在下面。' if re else '这句没发出去。', how=BUDGET_HOW[self.viola in pair]))
            if fixes is not None and (not 0 < fixes <= len(self.msgs) or (self.msgs[fixes - 1]['sender'], self.msgs[fixes - 1]['to']) != (sender, to)):
                raise model_kit.Bad(f'{fixes} 号不是你对 {to} 说过的话，更正不了。')
            if fixes is not None and (standing.key_of(self.msgs[fixes - 1]) or listening.ours(self.msgs[fixes - 1])):
                raise model_kit.Bad(standing.OURS.format(n=fixes))
            m = dict(id=len(self.msgs) + 1, sender=sender, to=to, text=text, ask=ask, card=card, re=re, files=list(files), fixes=fixes, covers=covers,
                     refs=pointed(self.work, text), **({} if sender == 'owner' else model_kit.side('marked', text, other={})), **({'cut': cut} if cut else {}), **({'withdrawn': True} if withdrawn else {}), **({'delivered': list(delivered)} if delivered else {}),   # which files it points at, as they are now; what its last words hand over
                     **({'assigned_by': self.number_of(sender)} if ask and sender in self.seats and to in self.seats else {}),
                     **({'workflow': workflow} if workflow else {}),
                     **({'shown': ' '.join(shown.split())[:200]} if sender == 'owner' and shown and shown.strip() else {}),
                     **({'run': run} if sender == 'owner' and run else {}))   # run: which hand-over brought the user's words (what looks like a key is masked in the record, so the words alone do not tell). shown: the user's short words for a button's long request; a member's words are always shown whole
            self.emit(self.home, 'msg', **m)
            if sender == 'owner' and self.owner:
                if re and listening.ours(self.msgs[re - 1]):   # a listening card: its own signed receipt is the only record of the choice
                    pass
                elif re and self.msgs[re - 1]['to'] == 'owner':   # the user's own answer, kept by the host
                    events.append_answer(self.work, dict(id=m['id'], q=re, asked=self.msgs[re - 1]['text'], said=text, t=time.time()), self.users_key())
                    self.told_us(self.msgs[re - 1], text)
                else:   # and what the user said unasked: a plugin that needs a yes looks here, the project's own log is within a member's reach
                    events.keep_words(self.work, dict(id=m['id'], q=None, asked='', said=text, t=time.time()), self.users_key())
            self.msgs.append(dict(m, got=None, done=False))
            self.asked_at.update({m['id']: time.time()} if ask and to not in ('owner', 'desk') and sender != 'owner' else {})
            if re:
                self.msgs[re - 1]['done'] = True
            self.lock.notify_all()
            if ask and to in self.seats:
                if self.seats[to].get('clip'):
                    self.seats[to]['assigned'] = True
                self.seats[to].pop('stopped', None)
            if self.open and to in self.seats and to not in self.running and (not self.seats[to].get('retiring') or self.owing(to)) and self.wakes(to, [m]):   # one leaving wakes only for the answer to what it does for others
                self.running[to] = None
                threading.Thread(target=self.work_seat, args=(to,), daemon=True).start()
        return self.msgs[m['id'] - 1]

    def told_us(self, asked, said):
        """The user answered a question the software asks once for every project: a click on one of its two answers, or the button's own words typed, is kept; others leave it open."""
        if not standing.whole(asked) or (answer := standing.picked(given := standing.spec(key := standing.key_of(asked)), said)) is None:
            return
        try:
            standing.keep(self.answers, key, answer)
            told = given['after_yes' if answer else 'after_no']
        except OSError:
            told = standing.NOT_KEPT
        else:
            # The plugin may have lost its worker when the previous desk closed. Keep this desk
            # alive for the handover, even if the member finishes first. Never wait under the lock.
            name = key.split('.')[0]
            if not asked['done'] and name in self.plugins:
                def deliver():
                    try:
                        hook = getattr(model_kit.loaded(name), 'after_answer', None)
                        if hook:
                            hook(self.work, key, answer)
                    except Exception:
                        traceback.print_exc()
                    finally:
                        with self.lock:
                            self.commands.pop(asked['id'], None)
                            self.lock.notify_all()
                self.commands[asked['id']] = None  # this question number belongs to no later command
                try:
                    threading.Thread(target=deliver, daemon=True).start()
                except RuntimeError:
                    self.commands.pop(asked['id'], None)
                    traceback.print_exc()
        self.emit(self.home, 'film.unchecked', sender='desk', audience='owner', text=told, job=None, seat=None)   # the software's words in the chat

    def stand(self):
        """Put up the questions asked once for every project that work here waits on, one card however many wait; take down those decided in the
        settings meanwhile. Returns what the member is told."""
        told = []
        with self.standing:
            [self.answers.look(key) for key in list(self.answers.known)]
            up = {}
            for m in [m for m in list(self.msgs) if m['ask'] and not m['done'] and standing.key_of(m)]:
                if standing.whole(m):
                    up[standing.key_of(m)] = m
                else:   # reworded in the record, or asked by another version of the software: taken down, and asked again in the software's words
                    self.reply(m, 'desk', standing.REWORDED.format(n=m['id']))
            for key, m in up.items():
                if (now := self.answers.look(key)) is not None:
                    self.reply(m, 'desk', standing.SETTLED[now])
            for key, (seat, since) in (standing.waiting(self.work) if self.owner and self.open else {}).items():
                if self.answers.look(key) is not None or not (given := standing.spec(key)):
                    continue
                last = self.stood.get(key) or (None, 0)
                if key in up and not up[key]['done']:
                    told.append(standing.OPEN.format(n=up[key]['id']))
                elif last[0] == since and not any(m['re'] == last[1] and m['sender'] == 'owner' for m in list(self.msgs)):
                    continue   # closed with the work that was stopped: not asked again till a member needs it again
                elif standing.elsewhere(key, self.work):
                    told.append(standing.ELSEWHERE)
                elif hold := events.claim(standing.place(key + '.lock')):   # two projects at once: one of them asks
                    try:
                        if any(m['re'] == last[1] and m['sender'] == 'owner' and standing.picked(given, m['text']) is None for m in list(self.msgs) if last[1]):
                            given = standing.explained(given)   # the user did answer, in words that say neither: never the same card again without a word
                        asked = self.post(seat if seat in self.seats and not self.seats[seat].get('temp') else self.viola, 'owner', standing.words(given), ask=True, card=standing.card(key, given))
                        self.stood[key] = (since, asked['id'])
                        standing.put_up(key, self.work, asked['id'])
                    finally:
                        events.let_go(hold)
                    told.append(standing.ASKED.format(n=asked['id']))
        return '\n'.join(told)

    def reply(self, m, seat, text, record=None, files=(), covers=None, cut=None, delivered=(), run='', click=None):
        """Answer a question once; returns the answer's number. What the answering job looked at counts as seen by the job that asked."""
        with self.lock:
            if seat == 'owner' and (listening.ours(m) or click is not None):
                if not listening.ours(m):
                    raise model_kit.Bad(listening.EXPIRED)
                return self.post('owner', m['sender'], text, re=m['id'], run=run, click=click)['id']
            if seat == 'owner' and m['sender'] not in self.seats:
                raise model_kit.Bad(ASKER_GONE)
            if seat == 'owner' and not self.users_key() and (standing.key_of(m) or priced.whose(m['text'])):
                raise model_kit.Bad(priced.NOT_HERS)   # and the question stays open
            if m['done'] and seat != 'owner':   # the user's words are kept even for a question closed meanwhile (a stop, an answer sent twice)
                return
            asker = self.running.get(m['sender'])
        if record and asker:
            failed = {e.get('id') for e in events.read(record) if e['kind'] == 'tool_end' and e.get('ok') is False}
            for e in events.read(record):
                if e['kind'] == 'tool' and e.get('canon') == 'read_image' and e.get('id') not in failed:
                    self.emit(asker, 'seen', by=seat, path=e['path'], sha=e.get('sha'))
            base_name = (self.seats.get(seat) or {}).get('base') or events.meta(Path(record) / 'job.json').get('base')
            if base_name in job.bases.ALL:
                ran = job.bases.get(base_name)
                for touched in facts.elsewhere(self.work, record, ran.own, ran.keeps_cd):   # what it touched outside the folder is the asker's to report
                    self.emit(asker, 'outside', **touched)
        with self.lock:
            if not m['done'] or seat == 'owner':
                try:
                    return self.post(seat, m['sender'], text, re=m['id'], files=files, covers=covers, cut=cut, delivered=delivered, run=run)['id']
                except Closed:
                    raise
                except model_kit.Bad as problem:   # over the budget, say: the answer still goes, with why it is the software's
                    return self.post('desk', m['sender'], str(problem) + '\n' + text, re=m['id'], files=files, covers=covers, cut=cut, delivered=delivered)['id']

    def pending(self, seat):
        return [m for m in self.msgs[self.seats.get(seat, {}).get('mail', 0):] if m['to'] == seat and m['got'] is None and not (m['ask'] and m['done'])]   # a question already answered for it is no work for a new seat of that name

    def wakes(self, seat, msgs):
        """Does any of these start this agent working? A question always; an answer too, unless the agent was stopped."""
        return any(m['ask'] or m['re'] and not self.seats[seat].get('stopped') for m in msgs)

    def waits(self, seat):
        """The questions this agent still waits on, a command handed to the software among them."""
        return [m for m in self.msgs if m['sender'] == seat and m['ask'] and not m['done']]

    def crossed(self, seat):
        """questions to this agent it has taken and not answered, from a teammate it waits on: each waits for the other."""
        on = {m['to'] for m in self.waits(seat) if m['to'] in self.seats}   # teammates: a user waited on is not one (they answer when they can)
        return [m for m in self.msgs if m['to'] == seat and m['ask'] and not m['done'] and m['got'] is not None and m['sender'] in on]

    def outstanding(self, seat, words=False):   # the seats it waits for ('owner', 'desk' or a member); words: as the agents are told them
        return sorted({WHO.get(m['to'], m['to']) if words else m['to'] for m in self.waits(seat)})

    def take(self, seat, number, asks=False, said=True, via='turn'):
        """Hand what waits for it to job `number`. said=False: only held for it; settle() records them once they reach it.
        via, as msg.got records it: how they reach it (job: as its work starts; turn: its next round; wait: a kit wait of its; kit: with a
        kit command's answer; step: its next step, written to it as it works; stop: ended with a stopped job, never read)."""
        with self.lock:
            fresh = [m for m in self.pending(seat) if m['ask'] or not asks]
            for m in fresh:
                m['got'] = number
                said and self.emit(self.home, 'msg.got', id=m['id'], job=number, via=via)
        return fresh

    def settle(self, msgs, number, ok):
        """Words held for a running job: recorded as got once written to it, else waiting again for its next turn."""
        with self.lock:
            for m in [m for m in msgs if m['got'] == number]:
                if ok:
                    self.emit(self.home, 'msg.got', id=m['id'], job=number, via='step')
                elif m['ask'] and m['to'] in self.stops:   # unread when its job was stopped: it ends with that job, as a stop's own take does (cancel)
                    self.emit(self.home, 'msg.got', id=m['id'], job=number, via='stop')
                else:
                    m['got'] = None
            self.lock.notify_all()

    def park(self, seat, number):
        """Block until something arrives for this agent. Nothing arrives while only the owner can answer and is not at the desk."""
        with self.lock:
            self.idle.add(seat)
            while self.open and not self.pending(seat):
                if not self.can_come(seat) or seat in self.stops:
                    break
                self.nudge(seat)
                left = self.deadlines.get(seat, time.time() + 1) - time.time()
                if left <= 0 and seat not in self.commands.values():   # a command it handed over has its own time limit
                    break
                self.lock.wait(min(1, left) if left > 0 else 1)
            self.idle.discard(seat), self.meet(seat)
            return [] if seat in self.stops else self.take(seat, number)   # what comes after a stop waits for its next job

    def nudge(self, seat):
        """Under the lock: a question of this agent's to a teammate unanswered past PATIENCE tells it, once, to go on without it (a reviewer once
        took most of a job and its asker, waiting in `ask` and then between turns, never got on). True when it was told."""
        late = [m for m in self.waits(seat) if time.time() - self.asked_at.get(m['id'], time.time()) >= PATIENCE]
        for m in late:
            del self.asked_at[m['id']]
            owed = [q['id'] for q in self.crossed(seat) if q['sender'] == m['to']]   # it waits for this one too
            self.post('desk', seat, LATE.format(who=title_of(self.seats.get(m['to'], {}), m['to']), n=m['id'], minutes=round(PATIENCE / 60)) + OWED.format(ns='、'.join(map(str, owed))) * bool(owed))
        return bool(late)

    def can_come(self, seat):
        """Is any answer this agent waits for able to arrive while this desk runs?"""
        return any(m['to'] != 'owner' or self.attended for m in self.waits(seat))

    def image_width(self, seat):
        """How wide a picture a plugin makes for this seat: kit.MAX_WIDTH, or less when its harness asks for smaller ones (image_width)."""
        cap = getattr(job.bases.ALL.get(self.seats.get(seat, {}).get('base') or ''), 'image_width', None)
        return min(model_kit.MAX_WIDTH, cap) if isinstance(cap, int) and cap > 0 else model_kit.MAX_WIDTH

    def wait_limit(self, seat, limit=100):
        """How long ask and wait hold this seat: `limit`, or 15 s less than its harness lets a command run (command_limit_s), at least 10."""
        cap = getattr(job.bases.ALL.get(self.seats.get(seat, {}).get('base') or ''), 'command_limit_s', None)
        return min(limit, max(10, cap - 15)) if isinstance(cap, (int, float)) and cap > 0 else limit

    def wait(self, seat, limit=100):
        deadline = time.time() + self.wait_limit(seat, limit)
        with self.lock:
            deadline = min(deadline, self.deadlines.get(seat, deadline))
            self.idle.add(seat)
            while self.open and not self.nudge(seat) and not self.pending(seat) and self.can_come(seat) and seat not in self.stops and (began := time.time()) < deadline:
                self.lock.wait(min(1, max(0, deadline - time.time())))
                self.waited[seat] = self.waited.get(seat, 0) + min(time.time() - began, Awake.GAP)   # as a turn counts its time (Awake): a sleep is neither
            fresh = [] if seat in self.stops else self.take(seat, self.number_of(seat), via='wait')   # before it leaves idle: its turn takes nothing meant for this wait
            self.idle.discard(seat), self.meet(seat)
        if fresh:
            return self.render(fresh, True)
        return STILL.format(names='、'.join(self.outstanding(seat, True))) if self.outstanding(seat) else '没有在等的答复。'

    def render(self, msgs, busy, incoming=False, with_notice=True):
        note = job.follow_up(self, msgs) if job.follow_up and (busy or incoming) else ''
        out = [note] if note else []
        for m in msgs:
            who = WHO.get(m['sender'], m['sender'])
            if m['re'] and m['re'] != (m.get('covers') or [m['re']])[0]:
                continue   # the same answer, already shown for the first question it covers
            elif m['re']:
                files = m.get('files') or []   # what changed in the folder during its job, whoever changed it
                more = f'（共 {len(files)} 个，这里只列前 20 个）' if len(files) > 20 else ''
                out.append(f'【{who} 答复你的 {"、".join(map(str, m.get("covers") or [m["re"]]))} 号。下面是它自己说的】{m["text"]}'
                           + (f'\n这件活期间项目里变了的文件（软件分不出是谁改的）：{files[:20]}{more}' if files else ''))
            elif not m['ask']:
                out.append(f'【{who} {"更正 %s 号，以这条为准" % m["fixes"] if m.get("fixes") else "告诉你"}】{m["text"]}')
            elif m['sender'] == 'owner' and not busy:
                out.append(m['text'])
            else:
                files = f'\n要交的文件：{"、".join(m["card"]["deliver"])}' if (m['card'] or {}).get('deliver') else ''
                how = f'\n回答它：python {self.kit_of(m["to"])}/tool.py answer {m["id"]} "你的回答"' if busy else '\n你这一轮的回报就是给它的答复。'
                out.append(f'【{who} 问你，{m["id"]} 号】{m["text"]}{files}{how}' + (FIRST if m['sender'] not in ('owner', 'desk') else ''))
            if m.get('refs'):   # told when the sentence is handed over: what changed after that it has to see for itself
                is_now = lambda path, was: NOW[was] if not was else '' if facts.ident(self.work, path) == was else '发话以后没有了' if not facts.ident(self.work, path) else '发话以后改过或换过'
                out[-1] += POINTED.format(files='、'.join(path + f'（{is_now(path, was)}）' * bool(is_now(path, was)) for path, was in m['refs'].items()))
        if with_notice and (busy or incoming) and msgs:
            out.append(listening.notice(self, msgs[0]['to']))
        return '\n\n'.join(out)

    # ---- agents at work

    def number_of(self, seat):
        record = self.running.get(seat)
        return int(Path(record).name) if record else 0

    def over(self, seat):
        """Its job's ending is settled and it is only handing back the answer: nothing it does can change another job any more, and
        nothing more goes into that job (see cancel). Settled under the lock, in the step that takes in its stop (job.py, work_seat)."""
        return self.running.get(seat) in self.decided

    def meet(self, seat):
        """Under the lock, when a seat starts or goes back to work (not when a stop ends its wait): it and each seat at work now may change what the other's job reports."""
        for other, busy in self.running.items() if self.running.get(seat) and seat not in self.stops else ():
            if busy and other != seat and other not in self.idle and not self.over(other):
                self.together.setdefault(busy, set()).add(seat)
                self.together.setdefault(self.running[seat], set()).add(other)

    def work_seat(self, seat):
        while True:
            with self.lock:
                self.handoffs.pending.pop((seat, self.running.get(seat)), None)
                msgs = self.pending(seat)
                if seat not in self.seats or self.seats[seat].get('retiring') and not self.owing(seat) or not self.open or not self.wakes(seat, msgs):   # one leaving goes on only with what it owes others
                    self.running.pop(seat, None), self.stops.pop(seat, None)   # a stop that found nothing to stop must not hit the next job
                    self.lock.notify_all()
                    return self.drop(seat)   # a seat retired while it worked goes once its job has ended
                for m in self.msgs:   # a command that died with a stopped job or an earlier desk: say so now that its agent works again
                    if m['sender'] == seat and m['to'] == 'desk' and not m['done'] and not self.commands.get(m['id']):
                        self.post('desk', seat, GONE, re=m['id'])
                self.count += 1
                number, self.running[seat] = self.count, str(self.home / 'jobs' / str(self.count))
                self.meet(seat)
                self.deadlines[seat] = time.time() + self.limit_s
            info, first, record, result = self.seats[seat], '', self.home / 'jobs' / str(number), None
            try:   # whatever fails below, even taking messages or writing down that it failed, the seat stops reading as at work (last lines)
                msgs = self.take(seat, number, via='job')
                try:
                    if not info.get('base'):
                        raise events.Unreadable('项目设置里找不到这位成员可用的 AI 配置（可能未配置、已下线或配置文件损坏）。请检查 .creator/project.json 后再试。')
                    if info['base'] not in job.bases.ALL:
                        raise Stop(f'这位成员用的 AI 程序（{info["base"]}）已不再内置，请到成员栏换一家。')
                    if info.get('session') and job.bases.get(info['base']).lost(info['session']):   # going on with it would fail every time
                        info['lost'], info['session'] = True, None   # None, never taken out: project.keep fills a missing one in from the file, the old one
                        self.remember()
                    if not info.get('session'):
                        first = '\n\n'.join(p for p in (self.opening(seat), self.history(seat, *filter(None, [info.get('unsent_jobs')]))) if p)
                    first = '\n\n'.join(p for p in (first, *info.pop('news', [])) if p)   # what changed in the team meanwhile, said once (see project.apply)
                    result = job.run(self, seat, number, msgs, first)
                except Exception as error:   # the desk must outlive a broken job
                    with self.lock:
                        self.decided.add(str(record))
                    record.mkdir(parents=True, exist_ok=True)
                    if not (record / 'job.json').exists():
                        events.save(record / 'job.json', dict(seat=seat, base=info.get('base'), model=info.get('model')))   # a seat set up without them broke here too
                        events.save(record / 'card.json', dict(task=self.render(msgs, False)))
                    log = events.read(record)
                    prep = next((e for e in reversed(log) if e['kind'] in ('job.prep', 'job.prep.end')), {})   # the last slow step, if one was under way
                    step = prep.get('what') or '准备这件活'
                    said = any(e['kind'] in job.GOT for e in log)
                    begun = any(e['kind'] == 'round.start' for e in log)
                    why = FAULT['after' if said else 'unsure' if begun else 'before'].format(step=step) + FAULT_REST.format(n=number)
                    from .project import No
                    mine = isinstance(error, (events.Unreadable, No, Stop))   # a file of the user's unreadable, bad project settings, or a retired built-in harness: named, with how to fix it
                    why = str(error) if mine else why
                    self.emit(record, 'job.fault', error=repr(error), trace=traceback.format_exc()[-3000:])   # the raw error is kept, not shown
                    try:
                        changed = facts.observe(self.work, record, lambda: seat in self.stops)['changed'] if (record / 'job.json').exists() else []
                    except Exception:   # what failed may be the very look at the folder
                        changed = []
                    facts.unwatch(record)
                    cut = self.hush(seat, number, record, CRASHED)   # what it was saying when it broke: not a whole piece either
                    result = dict(status='blocked' if mine else 'crashed', group=events.GROUP['blocked' if mine else 'crashed'], why=why, reply=cut[0] if cut else '', changed=changed, rounds=0, others=self.coworkers(record),
                                  pushbacks=[], seconds=0, record=str(record), seat=seat, **({'cut': cut[1]} if cut else {}))
                with self.lock:   # the job is over: no command outlives it, and none can be handed over for it from here on
                    if self.permits.pinned(seat):
                        result['listening'] = True
                        self.permits.active.pop(seat, None)
                    self.last[seat] = result
                    self.together.pop(str(record), None)
                    self.commands.update({n: None for n, name in self.commands.items() if name == seat})
                self.end(seat, number, result)   # while it still reads as at work: a window that sees it idle finds the answer there
                if seat == self.viola and result['status'] != 'waiting':
                    with self.lock:
                        self.permits.ready.clear()
                        self.permits.refused.clear()
                    self.retire_temp_seats(seat, reason=f'parent_{result["status"]}')
            except Exception:
                traceback.print_exc()
                fail_why = ('软件在开工准备或读取任务时出错，这句话还没处理完。请检查项目文件夹和 .creator/project.json 后再试。' if result is None else
                            '成员已经处理完，但软件保存或回传答复时出错（项目设置或记录文件可能读不到或写不进去）。请检查项目文件夹和 .creator/project.json 后再试。')
                fail_res = dict(result or {}, status='crashed', group=events.GROUP['crashed'], why=fail_why, seat=seat, record=str(record))
                with self.lock:
                    asked = [m for m in self.msgs if m['to'] == seat and m['ask'] and not m['done'] and (m['got'] is not None or result is None)]
                    if asked:
                        self.last[seat] = fail_res
                        self.results.update({m['id']: fail_res for m in asked})
                for m in asked if self.open else ():
                    try:
                        self.reply(m, 'desk', fail_why)
                    except Exception:
                        traceback.print_exc()
            cancelled_wait = False
            with self.lock:
                self.running[seat], by = None, self.stops.pop(seat, None)
                self.decided.discard(str(record))
                try:   # stopped while it handed back a job that now waits: that stop ends the wait
                    if by and 'open_card' in info:
                        self.unwait(seat, by)
                        cancelled_wait = True
                except Exception:
                    traceback.print_exc()
            if cancelled_wait and seat == self.viola:
                self.retire_temp_seats(seat, reason='parent_cancelled')

    def coworkers(self, record):
        """The other seats at work in the folder at some time during that job, by the names people see."""
        return [self.seats.get(o, {}).get('title') or self.retired_temp.get(o) or o for o in sorted(self.together.get(str(record), ()))]

    def foreign(self, text):
        """Not words the owner can read: not in the writing he uses (what he said in this project tells which), or naming the kit's check command."""
        return check.foreign(text, ' '.join(m['text'] for m in self.msgs if m['sender'] == 'owner'))

    def jargon(self, text):
        """The trade's or a program's words in `text` the owner never used in this project himself."""
        return check.jargon(text, ' '.join(m['text'] for m in self.msgs if m['sender'] == 'owner'))

    def end(self, seat, number, result):
        """However a job ended: whoever asked hears it first, then its record says it ended (job.end, then result.json). A desk that dies
        in between leaves a job with no ending, which reads as broken and whose questions the next desk hands out again; never one that
        reads as done with its answer lost."""
        record = self.home / 'jobs' / str(number)
        self.finish(seat, number, result)
        quota_fields = {k: result[k] for k in ('resets_at', 'resets_text', 'resume_hint') if k in result and result[k] not in (None, '')}
        self.emit(record, 'job.end', status=result['status'], why=result['why'], **quota_fields, **({'by': result['by']} if result.get('by') else {}))
        events.save(record / 'result.json', result)
        events.close(record)

    def finish(self, seat, number, result):
        """A job is over, by itself or stopped while it waited: whoever asked hears how it ended, whatever the ending."""
        if result['status'] == 'cancelled':   # stop means stop: only a new question moves it again, a late answer does not
            self.seats[seat]['stopped'] = not any(m['ask'] for m in self.pending(seat))
            self.remember()
        asked = [m for m in self.msgs if m['to'] == seat and m['ask'] and not m['done'] and m['got'] is not None]
        self.results.update({m['id']: result for m in asked})
        said = (result['reply'] or '（没有回话）') + (f'……（未说完：{result["cut"].rstrip("。")}）' if result.get('cut') else '')   # whole, as it was shown: never shortened here
        result['answers'] = []
        how_far = ''.join(f'\n还差 {i["where"]}：{i["problem"]}' for i in result.get('issues', [])[:5])
        moved = facts.tidy(self.work, events.meta(Path(result['record']) / 'job.json').get('top'), said, self.home / 'scratch' / f'第{number}件', result['record']) if (
            any(m['sender'] == 'owner' for m in asked) and result['status'] == 'done' and not any(at for s, at in self.running.items() if s != seat)) else []   # stopped halfway, the next job finds it all where it was
        self.emit(Path(result['record']), 'tidied', moved=moved) if moved else None
        if result['status'] == 'waiting':   # still waiting: only what it took up in a job carrying on an earlier one is answered now, it did that
            asked = [m for m in asked if m['got'] == number] if any(m['got'] != number for m in asked) else []
        lent = self.lent.pop(number, None) if any(m['sender'] == 'owner' for m in asked) else None
        lent = job.LENT.format(title=lent) if lent and not any(job.LENT.format(title=lent) in m['text'] for m in self.msgs if m['to'] == 'owner') else ''   # said once in a project
        for m in asked:   # one answer for all one asker had asked; `covers` lets it show once
            owner = m['sender'] == 'owner'
            aside = owner and (result['status'] not in ('unfinished', 'stuck', 'gate_fault') or self.foreign(said))   # cut off mid-work it was talking to itself
            again = job.AGAIN_LATER if result['status'] == 'cancelled' and owner else ''   # the owner who stopped it reads how to go on
            why = YOU_STOPPED if owner and result.get('by') == 'owner' else result['why'] + (f'（出错原文：{result["detail"][:300]}）' if not owner and result.get('detail') and result['status'] in ('channel', 'quota', 'empty') else '')
            text = (PLAIN if owner else str)(said if result['status'] in ('done', 'waiting') else f'没有做成（{result["group"]}）：{why}{again}{how_far}' + ('' if aside else f'\n它最后说：{said}'))
            note = job.told(result.get('outside', [])) + (MOVED.format(n=len(moved), names='、'.join(moved[:3]) + ' 等' * (len(moved) > 3), number=number) if moved else '') + (
                lent) if owner else ''   # an agent that asked hears what the software cannot tell apart; the user is spared it
            others = [o for o in result.get('others') or [] if o not in (m['sender'], self.seats.get(m['sender'], {}).get('title'))]   # never the one asking (Viola was once told Viola was at work too, Viola being the asker)
            note += '\n\n' + TOO_MANY.replace('【总数】', str(result['changed_total'])).replace('【列出】', str(len(result['changed']))) if owner and result.get('changed_total') else ''
            if not owner and result.get('review') and result['status'] in ('done', 'waiting'):
                note += '\n\n' + result['review']
            note += f'\n\n停下时，这件活期间项目里有 {len(result["changed"])} 个文件变了（软件分不出是谁改的），见下面列的文件。' * bool(result['changed'] and not owner and result['status'] != 'done')
            note += f'\n\n这件活期间变了哪些文件，软件没看全：{result.get("unseen")}。下面只列了看到的。' * bool(result.get('unseen') and not owner)
            note += f'\n\n这件活期间{"、".join(others)}也在这个项目里干活，下面列的文件有的可能是{"它们" if len(others) > 1 else "它"}改的。' * bool(others and result['changed'] and not owner)
            result['answers'].append(self.reply(m, seat, text + '\n\n' * bool(note.strip()) + note.strip(), result['record'],
                                                facts.handed(self.work, result['changed']) if owner else result['changed'],
                                                [a['id'] for a in asked if a['sender'] == m['sender']], result.get('cut'), result.get('delivered') or ()))
        # one already answered is not answered again; one answer to several questions is listed once, as the timeline shows it
        result['answers'] = [n for n in result['answers'] if n and self.msgs[n - 1]['re'] == (self.msgs[n - 1].get('covers') or [self.msgs[n - 1]['re']])[0]]
        if result['status'] == 'cancelled':   # stopped at work: its question to the user goes as when it was stopped waiting (see unwait)
            [self.post('desk', seat, f'这件活被{WHO.get(result.get("by"), result.get("by"))}停掉了，这个问题不用再等。', re=m['id']) for m in self.waits(seat) if m['to'] == 'owner']

    def run(self):
        """Serve until every agent has stopped. Returns when there is nothing left that can move by itself."""
        self.resume()
        with self.lock:
            while self.running or self.commands:
                self.lock.wait(0.5)
            self.open = False
        facts.unwatch(work=self.work)   # a job still waiting is taken up by the next desk, which watches anew
        self.postman.join()   # it takes no request from now on, and no heartbeat can come back after the one below is gone
        [self.answers.look(key) for key in list(self.answers.known)]   # what a member wrote there last is put back too
        for answering in self.answering:   # what it took is answered while it still reads as alive (see project.hand)
            answering.join(30)
        if self.active_temp_seats():
            self.retire_temp_seats(reason='desk_closed')
        events.patiently(lambda: (self.box / 'alive').unlink(missing_ok=True))   # a window may be reading it this instant
        if self.owner and events.peek(owner_key(self.work)) == self.owner_key:
            events.patiently(lambda: owner_key(self.work).unlink(missing_ok=True))
        events.close(self.home)
        if self.hold:   # last: whoever takes over finds no heartbeat of this one left (see project.take_over)
            events.let_go(self.hold)

    # ---- the kit: what agents (and the owner's command line) ask the desk to do

    def mailbox(self):
        beat, busy = 0, 0   # busy: when a request last came; for a few seconds after, look every 0.01 s (a working model calls the kit again and again)
        wait, done = woken(self.box)   # a request coming in wakes it at once; the times below are only how long it may sleep
        try:
            while self.open or self.running:
                if time.time() - beat > 2:
                    try:
                        os.utime(self.box / 'alive')   # never makes one: a heartbeat removed stays removed
                    except FileNotFoundError:
                        return
                    beat = time.time()
                    try:
                        self.stand()
                    except Exception as error:   # noqa: BLE001  it never stops the mail; tried again in 2 s, in the record once
                        self.stood.get('') == repr(error) or self.emit(self.home, 'stand.fault', error=repr(error))
                        self.stood[''] = repr(error)
                for path in list(self.box.glob('*.q')):
                    try:
                        request = events.peek(path)
                        request and path.unlink()   # one withdrawn meanwhile is not answered (see project.hand)
                    except OSError:
                        continue
                    if request:
                        busy = time.time()
                        self.answering = [t for t in self.answering if t.is_alive()] + [threading.Thread(target=self.answer_request, args=(path.with_suffix('.a'), request), daemon=True)]
                        self.answering[-1].start()
                wait(0.01 if time.time() - busy < 5 else 0.1)
        finally:
            done()

    def reach(self, name, action):
        """When words the user says now reach this agent, by the harness it runs on; the window tells the user so."""
        if name in self.seats and not self.running.get(name):
            return 'now' if action == 'ask' else 'next_job'   # an ask starts its work; a note waits for the next one
        steers = job.bases.get(self.seats[name]['base']).steers and self.seats[name].get('effort') == self.levels.get(name) if name in self.seats else False
        return name in self.seats and ('next_step' if name in self.idle or steers else 'turn_end')

    def answer_request(self, path, request):
        reach, argv, who = None, request.get('argv') or [''], self.sender(request, Path(path).stem)
        request = dict(request, seat=who)   # the seat it claims is never believed
        self.door.outside = not secrets.compare_digest(str(request.get('own')).encode('utf-8'), events.signed(self.spend_key, Path(path).stem, request).encode('utf-8'))
        try:
            if who is None:
                raise model_kit.Bad('这个请求不是软件交给你的小工具发来的（没有对应的凭据），没有办。只用软件给你的 tool.py，不要自己往信箱里写文件。')
            self.kit_reached.add(str(self.running.get(who)))
            reach = who == 'owner' and argv[0] in ('ask', 'tell') and len(argv) > 1 and self.reach(argv[1], argv[0])   # before the words are posted
            if who == 'owner' and argv[0] in self.owner_calls:
                text, code = json.dumps(self.owner_calls[argv[0]](*argv[1:]), ensure_ascii=False), 0
            else:
                text, code = self.serve(who, argv, request['cwd'], request.get('card') if who == 'owner' else None, str(request.get('job', '')), str(request.get('run', '')))
        except model_kit.Bad as problem:   # turned down; or the user's, by a desk closing down: whoever sent it does it then (see project.hand)
            text, code = str(problem) if who == 'owner' else model_kit.side('as_told', said := model_kit.shelved(text=str(problem)), self.work, argv, other=said), SHUT if request['seat'] == 'owner' and not self.open else 1
        except (Exception, SystemExit) as error:   # a plugin that asks the program to end ends only this thread: whoever sent it would wait for ever
            text, code = f'小工具的 {" ".join(request["argv"][:1])} 命令自己出了错，不是你的问题：{type(error).__name__}：{error}。照常把活做完，在回报里提一句。', 0
            if request['seat'] == 'owner':   # the user's command line: an error is never handed over as an answer
                text, code = f'运行出错：{type(error).__name__}：{error}', 2
            if self.running.get(request['seat']):
                self.emit(self.running[request['seat']], 'kit.fault', argv=model_kit.side('recorded', request['argv'], other=request['argv']), error=repr(error))
        events.save(path, dict(text=text, code=code, **({'reach': reach} if reach and code == 0 else {})))

    def serve(self, seat, argv, cwd, card=None, job_of='', run=''):
        """One kit command, as answered. A member's words come in and go out here: the marks it copied a name with are read back, and whatever it is
        answered (a plugin's words, a teammate's, a background result) has commands it can copy into any shell, whatever the names."""
        if seat == 'owner':
            return self.served(seat, argv, cwd, card, job_of, run)
        argv = model_kit.side('given', argv, other=argv)
        text, code = self.served(seat, argv, cwd, card, job_of, run)
        return model_kit.side('as_told', text, self.work, argv, other=text), code

    def served(self, seat, argv, cwd, card=None, job_of='', run=''):   # job_of: CREATOR_JOB of the program that sent it; run: see post
        enabled = model_kit.plugins(self.plugins)
        owner = seat, self.running.get(seat)
        original, checks, skipped = argv, {}, []
        argv = self.handoffs.expand(original, owner, checks, skipped)
        if seat != 'owner' and model_kit.shelved(argv, work=self.work):   # put away for members for now (core/for_model/先收起.json): as a command that is not there
            raise model_kit.Bad(f'没有这样写的命令：{" ".join(map(str, argv))[:80]}。运行 python tool.py {next((str(a).lstrip("@") for a in argv if a != "later"), "")} 看能用的写法；做不到的照实告诉用户。')
        action, args = model_kit.parse(argv, enabled)
        record, text, code = self.running.get(seat), '', 0
        if action in ('ask', 'tell', 'cancel', 'retire') and args.name not in self.seats and args.name != 'owner':   # a helper called by its title (听写帮手) when no other has it
            hits = [n for n, i in self.seats.copy().items() if i.get('temp') and not i.get('retiring') and i.get('title') == args.name]
            args.name = hits[0] if len(hits) == 1 else args.name
        order = priced.worded(self.work, args.text, self.spend_key) if action == 'ask' and args.name == 'owner' and seat != 'owner' else None
        if order:   # it has the user pay, or publishes: asked in the software's words alone
            said_so = '' if ' '.join(args.text.split()) == ' '.join(order[0].split()) else priced.OURS
            args.text, args.choice, args.confirm = *order[:2], order[2] or getattr(args, 'confirm', False)
        if action == 'ask' and args.choice:   # ways for the user to pick from: kept as they are for the window's buttons, and written under the question for any other view of it
            args.lead, args.choice = args.text, [' '.join(c.split()) for c in args.choice]
            if args.name != 'owner' or not 2 <= len(args.choice) <= 4 or not all(0 < len(c) <= 80 for c in args.choice):
                raise model_kit.Bad('没有发出去：--choice 只在 ask owner 时用，给两到四种做法，每种一句，写成「叫法：一句说明」，不超过 80 个字。')
            args.text = args.text.rstrip() + ''.join(f'\n{i}. {c}' for i, c in enumerate(args.choice, 1))
        if action in ('ask', 'tell', 'cancel'):
            names = [name for name in list(self.seats) + ['owner'] * self.owner if name != seat]
            if args.name not in names:
                gone = args.name in getattr(self, 'project', {}).get('removed', {})   # the user took it out of the project
                raise model_kit.Bad('项目里没有这一位了。' if gone else f'这里没有叫 {args.name} 的。可以找：{"、".join(names) or "没有别人"}。')
            if args.name == 'owner' and action != 'cancel' and not order and (words := self.jargon(args.text)):
                raise model_kit.Bad(job.PLAINER_KIT.format(words='、'.join(words)))
            if args.name == 'owner' and action == 'tell' and not args.fixes and (before := self.told_before(seat, args.text)):   # the same plan twice, long apart
                raise model_kit.Bad(f'没有发出去：这句和你前面发给用户的 {before["id"]} 号说的一模一样（只差标点或空格也算），用户已经看到了。没有新进展就不用再说；有新进展只说新的那部分（做完了第几步、剪掉了什么、片子多长）。')
            if args.name == 'owner' and action != 'cancel' and not order and self.foreign(args.text):
                raise model_kit.Bad('没有发出去：对用户说的话要用用户说话的语言，也不提软件小工具的名字（用户没见过它们）。用用户的语言把这句话重写一遍再发；用户点名要的别种语言的内容（译文、字幕、文案这一类）原样留着，长的放进文件。')
        if seat != 'owner' and isinstance(args, list) and any(map(self.foreign, model_kit.side('shown_why', args, other=[]))):   # what the user watches beside its place in the cut
            raise model_kit.Bad(model_kit.side('why_words'))
        if action == 'check' and record and (events.load(Path(record) / 'card.json', {}).get('deliver') or events.load(Path(record) / '检查.json', {}).get('checks')):
            result = rules.judged(self.work, record, lambda: seat in self.stops, kit=True)
            text, code = result['feedback'] or '检查程序自己出了错，不是你的问题。照常回报，软件会处理。', 0 if result['passed'] or result['fault'] else 2
        elif action == 'check':
            text = self.made_said(record) or '这件活没有要检查的交付文件，用户也没有设检查。这一步不用写进回报。'
        elif action == 'ask':
            if args.name == 'owner' and (args.deliver or not set('？?') & set(args.text)):   # a report sent as a question leaves the owner a question that is none
                raise model_kit.Bad('没有发出去：ask owner 只用来要用户做决定，要写成一句带问号的问话，也不带 --deliver（那是要对方交回文件，不是给对方附文件）。'
                                    '交活的回报不用 ask：你这一轮最后说的话就是给用户的回报，这件活期间项目里变了哪些文件，软件会自己附上。')
            with self.lock:   # it waits from the moment it asks: the one asked does not find it at work
                asked = self.post(seat, args.name, args.text, ask=True, card=card or (dict(deliver={p: None for p in args.deliver}) if args.deliver else None)
                                  or (dict(choices=args.choice, lead=args.lead, **({'confirm': True} if getattr(args, 'confirm', False) else {})) if args.choice else None), shown=args.shown, run=run)
                self.idle.add(seat) if not args.bg else None
            if args.bg and seat != 'owner':   # back at once with its number; the answer comes with a later kit command, a wait, or its next round
                return ASK_BG.format(n=asked['id']) + (said_so if order else ''), 0
            return ((said_so if order else '') + self.wait(seat) + self.said_again(seat, record), 0) if seat != 'owner' else ('已交给它。', 0)
        elif action == 'tell':
            told = self.post(seat, args.name, args.text, fixes=args.fixes, shown=args.shown, run=run)
            text = (TOLD_OWNER if args.name == 'owner' else f'已记下，是 {told["id"]} 号。' +   # 对用户说的也回「它现在没在干活」，看不懂
                    ('它正在干活，下次用小工具或这一轮结束时会看到。' if args.name in self.running else '它现在没在干活，下次开工时会先看到。'))
        elif action == 'answer':
            asked = self.msgs[args.id - 1] if 0 < args.id <= len(self.msgs) else None
            if asked and asked['sender'] == seat and asked['to'] == 'owner' and asked['ask'] and not asked['done']:   # its own question to the user, taken back
                if standing.key_of(asked) or listening.ours(asked):
                    raise model_kit.Bad(standing.OURS.format(n=args.id))
                if not WITHDRAW.match(args.text):   # taking it back says so; words that read as the user's answer are turned down
                    raise model_kit.Bad(FOR_OWNER.format(n=args.id))
                text = self.post(seat, 'owner', args.text, re=args.id, withdrawn=True) and '已撤回，用户那边不再显示这个问题。'
            elif not asked or asked['to'] != seat or not asked['ask']:
                raise model_kit.Bad(f'没有发给你的 {args.id} 号问题，你自己问用户、还没答复的问题才能撤回。')
            else:
                self.reply(asked, seat, args.text, record, run=run, click=(card or {}).get('listen_click') if seat == 'owner' else None)
                text = HELD if seat == 'owner' and self.seats.get(asked['sender'], {}).get('stopped') else '已答复。'
        elif action == 'wait':
            return self.wait(seat) + self.said_again(seat, record), 0
        elif action == 'cancel':
            if not any(m['to'] == args.name for m in self.waits(seat)):
                raise model_kit.Bad(f'只能停你正在等它答复的同伴，你现在没有在等 {args.name}。')
            text = self.cancel(args.name, seat)['why']
        elif action == 'spawn':
            made = self.spawn_temp_seat(seat, args.name, about=args.about, title=args.title, trade=args.trade, base=args.base, model=args.model,
                                        asked_in=int(job_of) if job_of.isdigit() else -1, hears=args.hears, clip=args.clip)   # one with no job of its own is from no job at work
            text = f'已叫来临时帮手 `{made["seat"]}`（{made["title"]}，当前 {made["active"]}/{made["most"]}）。用 `ask {made["seat"]}` 派活，用完用 `retire {made["seat"]}` 撤回。跟用户提到它时叫它「{made["title"]}」，不写 {made["seat"]}。'
            if made.get('clip'):
                text += f' 实际用的是 {job.bases.ALL[made["base"]].title}（程序 {made["base"]}，型号 {made["model"]}），本次只准它听《{made["clip"]}》。请一次交代完，听完就撤下。'
        elif action == 'retire':
            done = self.retire_temp_seat(seat, args.name, reason='retired')
            text = f'已撤回临时帮手 `{done["seat"]}`（{done["title"]}）。' if not done.get('state') else f'临时帮手 `{done["seat"]}` 不再接活，正在收尾，收完自动撤下。'
            text = f'临时帮手 `{done["seat"]}`（{done["title"]}）从现在起不再接新活。它手上还有别人托的事：{"、".join(done["owes"])}。这些做完它自动撤回，不用再管它；走之前照旧占一个名额。' if done['owes'] else text
        elif action == 'propose':
            try:
                item_id = self.propose_preference(args.text)
            except ValueError as error:
                raise model_kit.Bad(str(error)) from error
            self.emit(self.home, 'preference.proposed', sender=seat, id=item_id)   # its words stay in the user's own folder
            text = f'已提交到待确认偏好池（{item_id} 号），需用户确认后才会写入正式偏好档案。'
        elif action == 'later':
            with self.lock:   # one step, so a stop cannot fall between starting the command and the desk knowing about it
                if not record or self.running.get(seat) != record or seat in self.stops or not args.command or (launch := launch_pattern()).search(events.command_text(args.command[:1])) or any(launch.search(a) for a in args.command):
                    raise model_kit.Bad('later 后面写一条要等的命令（渲染、测试这一类），只能在干活时用，也不能用它起 AI 程序：要别的模型帮忙就用 ask 找同伴。'
                                        + model_kit.later_names(self.plugins) + '。')
                if len(args.command) == 2 and args.command[0] == 'wait' and any(str(n) == args.command[1] and who == seat for n, who in self.commands.items()):
                    return LATER.format(n=args.command[1]), 0
                began, number = time.time(), len(self.msgs) + 1   # the number post gives it next: the lock is held from here to the post
                proc, log = self.background(seat, args.command, cwd, dict(os.environ, CREATOR_SEAT=seat, CREATOR_JOB=str(self.number_of(seat)),   # still its own: a command it hands over cannot waive a check
                                                 CREATOR_SEAT_TITLE=str(title_of(self.seats.get(seat, {}), seat)),   # a plugin's own waiter learns who sent it, as ctx tells a plugin
                                                 CREATOR_LAUNCH_ID=str(number),   # the background job's number, for a plugin to keep beside what it starts (cut: its export's number)
                                                 CREATOR_LATER_PROGRESS=str(Path(record) / f'later-{number}.txt')), checks if argv is not original else None)   # one line a plugin's waiter writes on how far it is (see progress)
                asked = self.post(seat, 'desk', events.command_text(args.command if argv is original else [args.command[0], *original[-2:]]), ask=True)
                self.commands[asked['id']] = seat
                self.originals_for(f'later:{asked["id"]}', record)   # it goes on after the member's turn: what it changes in the originals is said when it ends
            first = str(model_kit.side('sent', args.command[0].lstrip('@'), args.command[1:], str(self.work), float('inf'), '', other='')) if args.command[0].lstrip('@') in self.plugins else ''
            # a file sent on in the background: what the user should first hear of it is said now, as for one sent at once (nothing is made yet: only what is sent on)
            threading.Thread(target=self.watch, args=(asked, proc, log, record, Path(record) / f'later-{number}.txt', (args.command, began, first)), daemon=True).start()
        else:
            if seat in self.stops:   # as later: nothing more starts for a piece of work being stopped
                raise model_kit.Bad('这件活正在被停下，这条命令没有运行。')
            context = dict(work=str(self.work), scratch=events.meta(Path(record) / 'job.json').get('scratch') or job.SCRATCH if record else job.SCRATCH,
                           max_width=self.image_width(seat), emit=lambda kind, **f: record and events.emit(record, f'{action}.{kind}', **f))
            context['resume'] = lambda name, *words, files=(): self.handoffs.save(owner, name, *words, direct=True, files=files)
            context['handoff'] = lambda name, *words, files=(): self.handoffs.save(owner, name, *words, files=files)
            context.update(seat=seat, listed=action in self.plugins, job=self.number_of(seat) or None, title='用户' if seat == 'owner' else title_of(self.seats.get(seat, {}), seat),   # who asks and its piece of work, numbered as the project's state numbers it
                           stopping=lambda: seat in self.stops or bool(record) and self.running.get(seat) != record,   # a plugin that waits long looks at it and lets go
                           once=lambda where, what, content, why='': model_kit.side('once', self.home, where, what, content, why, self.number_of(seat) or None, other=(True, '')),   # a check that sends a place back once and lets it by with a reason
                           heard=lambda: self.heard(), mates=lambda: self.mates(seat), copyable=lambda text, *argv: text if seat == 'owner' else model_kit.side('safe', text, self.work, argv, other=text))   # what the user said in this piece of work: a place to archive to is theirs to give; whom it asked; commands a plugin writes into a file, made to copy as those in a reply are
            context.update(browser=BROWSER) if BROWSER and enabled[action].get('window') else None   # the window's browser pipe: only a plugin that says it drives the window
            if args[:1] == ['--reply'] and enabled[action].get('reply_check'):
                context.update(reply_tests=(self.foreign, self.jargon, check.musing, job.overclaimed, lambda *given: model_kit.side('unlogged', *given, other=[])), reply_gate=next((e for e in reversed(events.read(record)) if e.get('kind') == 'gate'), {}) if record else {})
            [self.answers.look(key) for key in standing.keys(enabled[action])]   # as the user left them before the plugin reads them
            context.update(spend_key=self.spend_key, take=priced.take) if priced.checks(enabled[action]) else None
            if (sealed := self.seals.get(seat) or next(iter(self.seals.values()), None)) and any(back := facts.unseal(sealed)):   # a grant a member wrote is never what
                # a plugin reads, the user's own call while members are at work included
                self.restored(seat, record, back, sealed)
                if back[1]:
                    raise model_kit.Bad('设置尚未恢复。这条命令没有运行，请先关闭占用设置的程序再试。')
            for entry in (enabled.get(action) or {}).get('hands') or []:   # a plugin hands a file it wrote to another one's command (plugin.json hands): plugins never import each other
                if isinstance(entry, dict) and isinstance(entry.get('as'), str) and entry.get('to') in enabled and entry['as'] not in context:
                    context[entry['as']] = lambda name, file, entry=entry: self.hand(context, record, entry, name, file)
            try:
                with originals.acting(seat, action, args):   # a member's command may change the user's originals only where originals.MAY says
                    out = model_kit.run_plugin(action, args, context)
            finally:   # what the command moved in the user's originals is watched at its new place
                originals.settle(self.work)
            text, code = out if isinstance(out, tuple) else (str(out), 0)
            text += '\n' + said if enabled[action].get('asks') and (said := self.stand()) else ''
        fresh = self.take(seat, self.number_of(seat), via='kit') if seat in self.seats else []
        if action == 'later':
            waiting = args.command[1:-1] in (['wait'], ['wait', '--']) and args.command[0].lstrip('@') in self.plugins
            text = ('后台第 {n} 号已经有结果了，请看下面的答复。' if any(m.get('re') == asked['id'] for m in fresh) else LATER_WAIT if waiting and not fresh else LATER).format(n=asked['id']) + first
        text = '\n'.join([text, *skipped])
        text = text if seat == 'owner' else model_kit.shelved(text=text)
        return text + self.said_again(seat, record) + ('\n\n' + self.render(fresh, True) if fresh else ''), code

    def told_before(self, seat, text):
        """An earlier message of this seat's to the user that says the very same, punctuation and spaces aside; one word or number different is news.
        A mark between two digits and a minus before one belong to the number: 1.5 is not 15, nor 1、2 the same as 12."""
        marks = r'(?:[\s，。、,.：:；;！!？?（）()《》【】"“”‘’「」…—~]|-(?!\d))++'
        bare = lambda s: re.sub(rf'(?<!\d){marks}|{marks}(?!\d)', '', str(s or ''))   # noqa: E731
        said = bare(text)
        with self.lock:
            earlier = [m for m in self.msgs if m['sender'] == seat and m['to'] == 'owner' and not m.get('re') and not m.get('withdrawn')][-20:]
        return next((m for m in reversed(earlier) if said and bare(m['text']) == said), None)

    def seal_for(self, seat):
        """The seal a turn starting now is checked against. Taken afresh only while no other seat of this desk is at work (the user's own
        changes between turns are the user's); else the one the seats at work have, so what one member changed is never the next one's
        starting point (a member wrote a grant, woke Viola, and Viola's seal took the grant for the user's)."""
        with self.lock:
            sealed = next(iter(self.seals.values()), None)
        sealed = sealed or facts.seal()
        with self.lock:
            self.seals[seat] = sealed
        return sealed

    def originals_for(self, seat, record=None):
        """A turn (or a background command of a member's) starting now: the user's originals in the project are noted and held until it
        ends (gate/originals.py), before its harness starts: a harness may tell of a tool only once it has run, or never."""
        try:
            guard = originals.start(self.work)
            with self.lock:   # kept before it is held: a hold that breaks halfway is let go when the turn ends
                self.guards[seat] = guard
            originals.hold(guard, f'{seat}:')
        except Exception as error:   # noqa: BLE001  the watch never stops the work; that it is not on is said
            self.unwatched(seat, record, '这一轮软件出了点状况，没能锁住项目里的原片。这轮里软件拦不住对原片的改动，结束后顺手确认一下原片是不是都好好的就行。', error)
            return None
        if left := guard.pop('left', None):   # macOS only: the software was cut off last time; what it kept of the originals then was put back or set aside
            self.emit(self.home, 'originals.moved', sender='desk', audience='owner', text=originals.after_crash(left), seat=seat, **left)
        with self.lock:   # looked at and said in one step, as seats start side by side; out of the try: a log that cannot be written is not told as originals left unheld
            entries = list(guard['files'].values())
            missing = [e['rel'] for e in entries if not e.get('handle')]
            if missing or guard.get('partial'):
                note = originals.UNHELD.format(names='、'.join(missing[:6]) + (' 等' if len(missing) > 6 else '')) if missing else ''
                if guard.get('partial'):
                    note += '原片清单未读全，其他文件也可能没锁住。'
                if guard.get('warned') != note:
                    self.emit(self.home, 'film.unchecked', sender='desk', audience='owner', text=note, seat=seat,
                              job=int(Path(record).name) if record and Path(record).name.isdigit() else None)
                    guard['warned'] = note
            elif not self.held_told and entries:   # the first time any is held: why Windows will say Python has them open
                self.emit(self.home, 'originals.held', sender='desk', audience='owner', text=originals.HELD_NOTE, seat=seat, run=os.environ.get('CREATOR_APP_RUN', '')); self.held_told = True   # noqa: E702
        return guard

    def unwatched(self, seat, record, text, error):
        """The watch over the originals broke: the user, who is asked to look himself, reads it in the chat, once a job however many turns it breaks in. What broke is kept in the record alone."""
        job = int(Path(record).name) if record else None
        if not any(e['kind'] == 'film.unchecked' and e['text'] == text and e.get('job') == job for e in events.read(self.home)):
            self.emit(self.home, 'film.unchecked', sender='desk', audience='owner', text=text, job=job, seat=seat, error=type(error).__name__)

    def originals_done(self, seat, record=None):
        """It ended: when nobody else is at work the originals are let go; one deleted or changed by anything but the software is said to the user
        word for word (it may be the user's own doing, so the member is not sent back over it)."""
        with self.lock:
            guard = self.guards.pop(seat, None)
        try:
            originals.unhold(guard, f'{seat}:')
            said = originals.end(guard)
        except Exception as error:   # noqa: BLE001
            self.unwatched(seat, record, '这一轮结束时软件出了点状况，没能核对项目里的原片。不放心的话可以打开素材文件夹看一眼，确认原片都好好的就行。', error)
            return {}
        if originals.any_news(said):
            name = title_of(self.seats.get(seat, {}), seat) if seat in self.seats else ''
            self.emit(self.home, 'originals.moved', sender='desk', audience='owner', text=originals.for_user(said, name), job=self.number_of(seat) or None, seat=seat, **said)   # the software's words in the chat, as checks.changed
        return said

    def restored(self, seat, record, back, sealed):
        """What only the user sets, changed during a member's turn by anything but the software, was put back (facts.unseal): in the
        record, and said in the project where the user reads it."""
        files, failed = back
        aside = f"{facts.ASIDE}/{Path(sealed['into']).name}" if sealed.get('into') else None
        if record:
            self.emit(record, 'fence.restored', files=files, failed=failed, aside=aside)   # places within the user's folders, never this computer's paths
        if failed:
            self.emit(record or self.home, 'condition', text='这些设置没能恢复或核实：' + '、'.join(failed) +
                      '。请关闭占用文件的程序，核对设置后再试。', live=True)
        shown = '、'.join(files[:4]) + (' 等' if len(files) > 4 else '')
        if files:
            name = title_of(self.seats.get(seat, {}), seat) if seat in self.seats else ''
            self.emit(record or self.home, 'condition', text=RESTORED[not name].format(name=name, files=shown, folder=facts.ASIDE), live=True)

    def said_again(self, seat, record):
        """What changed in the team, and the opening words when a seat is owed them (see job.FADED), to go out with whatever its kit command answers."""
        news = ''.join('\n\n' + said for said in self.seats.get(seat, {}).pop('news', []))
        if seat not in self.seats or not self.seats[seat].pop('faded', None):
            return news
        if record:
            self.emit(record, 'opening.again', via='kit', note=job.SAID_AGAIN['kit'] + job.GUESS)
        return f'{news}\n\n{job.FADED}\n\n{self.opening(seat)}'

    def watch(self, asked, proc, log, record=None, note=None, ran=None):
        """A background command an agent waits for: its end is the answer, which wakes the agent. What its waiter writes in `note` on how far it
        is (a render's percent, a download's MB) goes to the window as the member's line, every 3 seconds at most and only when it changed.
        `ran`, (the command, when it began, what was said as it began of the files it sends on): what a plugin's command made in the background is looked at as one run at once is (kit.run_plugin), and what the user should first hear of it is in the answer."""
        try:
            awake, said, at = Awake(), '', 0.0
            while proc.poll() is None and self.open and self.commands.get(asked['id']) and awake() < self.limit_s:
                time.sleep(0.2)
                if note and time.monotonic() - at > 3:
                    at = time.monotonic()
                    try:
                        line = note.read_text(encoding='utf-8', errors='replace').strip()[:40]
                    except OSError:
                        continue   # 进度只是提示，读不到也要继续看停止和超时
                    if line and line != said:
                        self.emit(record, 'later.progress', text=line)
                        said = line
            how = f'结束了，退出码 {proc.returncode}' if proc.poll() is not None else '超过时间上限，被软件停掉了'
        except Exception:
            how = '监看出了问题，软件已要求停止'
        try:
            if proc.poll() is None:
                kill_tree(proc)
            proc.wait(timeout=10)
        except (OSError, subprocess.SubprocessError):
            how = '还不能确认已经停止，请先核对进度，不要重复执行'
        try:
            if self.open and self.commands.get(asked['id']):
                try:
                    log.seek(max(0, log.seek(0, 2) - 400000))
                    whole = log.read(400000).decode('utf-8', 'replace')
                except (OSError, ValueError):
                    whole = '输出暂时读不到。'
                name = asked['text'].split(' ')[0].lstrip('@')
                said = f'后台命令{how}。输出的最后一段：\n{whole[-1500:]}'
                if name in self.plugins and ran and not ran[2]:
                    said += str(model_kit.side('sent', name, ran[0][1:], str(self.work), ran[1], whole, other=whole))[len(whole):]
                self.reply(asked, 'desk', model_kit.shelved(text=said) if name in self.plugins else said)
        finally:
            def release_when_stopped():
                while proc.poll() is None:
                    time.sleep(1)
                self.originals_done(f'later:{asked["id"]}', record)
            try:
                if proc.poll() is None:   # 停止未确认时只保留原片保护，成员和项目不再等这个线程。
                    threading.Thread(target=release_when_stopped, daemon=True).start()
                else:
                    release_when_stopped()
            finally:
                with self.lock:
                    self.commands.pop(asked['id'], None)
                    self.lock.notify_all()


def run_job(card, work, base_name, model, record, targets=None, session=None, kit='creator_kit', limit_s=None, after_round=None):
    """One job outside any project: a desk with one working agent (and whoever it may ask), gone when the job ends."""
    seats = dict(viola=dict(base=base_name, model=model, session=session), **{name: dict(info) for name, info in (targets or {}).items()})
    desk = Desk(record, work, seats, kit=kit, rules=card.get('rules') or '', limit_s=limit_s, after_round=after_round)
    asked = desk.post('owner', 'viola', card['task'], ask=True, card={k: v for k, v in card.items() if k not in ('task', 'rules')})
    desk.run()
    return desk.results[asked['id']]
