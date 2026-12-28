"""One command that runs a task to the end without anyone at the window, and says plainly how it ended.

run_task hands the prompt over (or an answer, or a resume), follows the project's events until every turn has settled, then
classifies the outcome from core's own state and job records. Every step shares one deadline (engine.deadline): opening, checks,
approval, the hand-over, every state read and the settlement. Settlement is a whitelist: the hand-over must be confirmed, every
job the run touched must end with a status this file knows, and a message other than tell must have started or moved on a job;
anything missing or unknown is an error, never 0. Exit codes by priority: cancelled by the owner 5 > waiting for the owner 2 >
quota 3 > blocked 4 > error 1 > done 0 ("waiting for the owner" only counts questions still open when the run ends).
It never answers for the owner, never approves a quote and never waives a check; checks are approved only when the caller
explicitly asks (auto_approve_checks), and a check list that still needs approval after that, or moves before the hand-over,
stops the run. While it runs, the owner may still answer a waiting question or tell a seat something (engine.SIDE_OK)."""
import json
import math
import os
import queue
import shlex
import sys
import time

from . import fallback as fb
from . import link, owed
from . import words as W
from .common import ERROR_WORDS, Conflict, ExitCode, fenced_words, normalize_folder, quote_tag_ids
from .engine import NO_SWAP, JOB_MAX, LOCK_HELD, RECORD_MAX, ChecksMoved, _ib, _read_fenced, deadline, job_files, job_marks, past_deadline, safe_text

LIMIT = 16000
WAIT_DEFAULT = 21600   # seconds a waiting command follows its work by default: room for a whole episode (helpers, a few full exports)
WAIT_MAX = 2_000_000   # the longest finite wait (a socket timeout must fit it); 0 means no limit at all
UNATTENDED_MARK = '〔无人值守〕'
UNATTENDED_SUFFIX = ('\n\n' + UNATTENDED_MARK + '这次是无人值守运行，用户现在不在窗口前。小的含糊处按最合理的理解自己定，接着往下做，'
                     '不要为小事问用户。只有这几种情况才用 ask owner：要花钱的生成需要用户点头（带报价单）、要动项目以外的东西、'
                     '做错了难改回来的事（删改原始素材、覆盖已有的成品）。素材坏了、缺一段、要求做不全时不问：用能用的先做完交一版，'
                     '回话第一段写清哪样没做到、为什么。最后的回话写得简短，只写事实；交的文件照用户要的写全。')
SHORT_SUFFIX = '\n\n' + UNATTENDED_MARK + '无人值守：小事自己定，只有花钱或动项目外的东西才 ask owner。'
# Added (for the model) when this machine has no export program for plugins/cut: the plugin itself would suggest exporting with
# ffmpeg instead, which leaves the cut page and the delivered file apart. The timeline is still the work; the cut waits for the owner.
NO_EXPORT_NOTE = ('\n\n〔出片〕这次软件自己的导出程序不在，cut export 出不了片。不要改用 ffmpeg 自己拼成片：照常把时间线剪完整，'
                  '交付时说明成片还没出，请用户在软件的剪辑页里导出，或把软件装完整以后再让你出片。')
# A run's time limit, told to Viola: at the start (with the task) and twice as it runs (tell). A model never told
# of a limit works as if there were none (exports a film several times, keeps checking after the end) and may run out of time before a
# first version of everything is out.
# A limit over CLOCK_MAX (the default is 6 hours) puts no pressure worth telling.
CLOCK_MARK = '〔时限〕'
CLOCK_MAX = 4 * 3600
CLOCK_NOTE = ('\n\n' + CLOCK_MARK + '这件活最多做 {minutes} 分钟：到这台电脑的钟 {at}（随时看钟就知道还剩多少），软件会停下它，那时还没放到位的文件和没写的回话都算没做。'
              '先尽快把用户要的每样东西各交出一版能用的，再拿剩下的时间改；快到点时软件会提醒你。')
CLOCK_HALF = CLOCK_MARK + '软件提醒：时间过半，还剩 {left} 分钟（到 {at} 停）。{owed}'
CLOCK_WRAP = (CLOCK_MARK + '软件提醒：还剩 {left} 分钟（到 {at} 停）。从现在起不开新的改动，不再整片重出，也不再请同伴核对（审片员这件活一次都没看过的，先请它看这一版再交）：'
              '把做好的放到交付的位置，写最后的回话，没做完的在回话第一段写清。后台正在出的片子来得及就等它，来不及就在回话里说它还在出。{owed}')
# What the reminders say about the owner's list of hand-overs (headless/owed.py: a rough look by file name and type). Jobs that
# hit the limit with the main film made tend to leave the extras out without a word, so the reminder names them.
OWED = dict(half='用户要的东西里哪样还一版都没有，现在先把它做出一版，再改别的。', wrap='',
            half_some='照用户的要求粗看了一下（只按文件名和格式看，可能看错，以你核对为准），项目里还找不到这几样：{items}。现在先把它们各做出一版，再改别的。',
            half_none='照用户的要求粗看了一下，要的几样项目里都找得到一版了；接着改，留出写回话的时间。',
            wrap_some='照用户的要求粗看，项目里还找不到：{items}。先把它们放到位，再写回话。', wrap_none='')
ERROR_STATUSES = ('gate_fault', 'crashed', 'channel', 'empty')
BLOCKED_STATUSES = ('check_fault', 'blocked', 'unfinished', 'stuck', 'timeout', 'waiting')
# How each job status core writes (core/events.py ENDING) settles; a status missing or not here is an error.
JOB_KINDS = dict(done='done', cancelled='cancelled', quota='quota', **{s: 'blocked' for s in BLOCKED_STATUSES}, **{s: 'error' for s in ERROR_STATUSES})
UNSENT = ('cancelled', 'blocked', 'crashed', 'unconfirmed', 'failed')   # 没收下，或者没法确认收没收
SEND_OK = ('started', 'handed', 'done', 'noted')   # a hand-over core confirmed (started: this command became the desk and ended normally)
RESULT_KEYS = ('listening', 'status', 'group', 'why', 'reply', 'changed', 'issues', 'outside', 'resets_at', 'resets_text', 'resume_hint', 'pushbacks', 'by',
               'told', 'commands')   # told: what the software itself said to the user as the job ended; commands: none of the member's software commands ran
CHECKS_UNSURE = '没经过你确认'
GATE_MARKS = (CHECKS_UNSURE, '链接或目录联接', '符号链接')
CHANGED_WHY = '检查清单在确认后又发生了变化，已拦下并等待重新确认。'
NO_JOB_WHY = '没有看到这次交出去的话产生或推进任何一件活，不能算做完。'
CHECKS_WORDS = dict(
    unapproved='项目里有还没经你确认的检查，没有开工（开工了检查也不会运行）。核对后确认，或用 --auto-approve-checks 明确同意运行它们。',
    unreadable='检查清单读不了，没有开工。',
    approve_failed='没能确认项目里的检查，没有开工。',
    changed=CHANGED_WHY)


# What `resume` hands Viola on the owner's behalf when its last job was stopped (shown in the chat as the owner's words, read by the
# model): why it stopped, keep what is done, carry on from there. By how that job ended.
CONTINUE = dict(
    quota='上次因为额度用完停了，现在额度恢复了。已经做好的留着，不要从头重做，从停下的地方接着把剩下的做完。',
    timeout='上次到时间上限停了，或者命令行结束把任务停了。已经做好的留着，不要从头重做，从停下的地方接着把剩下的做完。',
    desk='上次做到一半被软件停了，不是我叫停的。已经做好的留着，不要从头重做，从停下的地方接着把剩下的做完。',
    owner='上次是我先叫停的，现在继续。已经做好的留着，不要从头重做，从停下的地方接着把剩下的做完。',
    channel='上次和 AI 服务的连接断了，或者没回话就结束了。已经做好的留着，不要从头重做，从停下的地方接着把剩下的做完。')
# Why a `resume` sent nothing, and the one-line notes in front of the commands it suggests.
RESUME_WORDS = dict(
    done='第 {job} 个任务已经做完，没有停在半路的任务，这次没发给 AI。',
    no_job='这个项目还没让 AI 做过任务，没有可以接着做的。',
    quota_wait='上次因为额度用完停了，额度还没回来，要 {when} 才恢复，这次没发给 AI。',
    stuck='原样接着做解决不了上次的问题，所以这次没自动继续。可以换个说法重新交给 AI、把任务拆小，或给对应成员换个模型。',
    next_quota='{when} 额度恢复后接着做',
    next_quota_no_time='等额度恢复后接着做',
    next_stopped='接着把没做完的做完',
    next_local_timeout='接着做，建议把等待时间写长或写 0')
CONTINUE_STATUSES = ('quota', 'timeout', 'cancelled', 'channel', 'empty')   # a job that ended this way is carried on by `resume`


def with_suffix(prompt):
    """The prompt as the agent gets it unattended: the owner's words first and whole, then the short note on working alone."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError('要写这次要做的事。')
    if len(prompt) > LIMIT:
        raise ValueError(f'要做的事最多 {LIMIT} 字。')
    if UNATTENDED_MARK in prompt:
        return prompt
    for suffix in (UNATTENDED_SUFFIX, SHORT_SUFFIX):
        if len(prompt) + len(suffix) <= LIMIT:
            return prompt + suffix
    raise ValueError(f'加上无人值守的说明后超过 {LIMIT} 字：把要做的事写短一点，或用 --interactive 不加说明。')


def powershell_quote(arg):
    """One argument for PowerShell: bare when it is plainly safe, else single-quoted with every single quote doubled (PowerShell
    expands nothing inside single quotes, and CMD metacharacters such as & ^ % mean nothing there)."""
    arg = str(arg)
    if arg and all(c.isalnum() and c.isascii() or c in '-_./:\\=' for c in arg):
        return arg
    return "'" + arg.replace("'", "''") + "'"


def shell_join(argv):
    """A command line to copy into this machine's terminal: PowerShell quoting on Windows (CMD would reinterpret & ^ % in a path),
    POSIX shell quoting elsewhere. argv stays the thing to execute; this is only for showing."""
    argv = [str(a) for a in argv]
    return ' '.join(powershell_quote(a) for a in argv) if os.name == 'nt' else shlex.join(argv)


def _next(kind, argv, method, path, body, why=''):
    argv = ['python', '-m', 'headless', *map(str, argv)]
    return dict(kind=kind, why=why, argv=argv, cli=shell_join(argv), http=dict(method=method, path=path, body=body))


def resume_next(folder, why, timeout=None):
    """The next action that carries stopped work on: `run <folder> --resume` (it waits, keeps the unattended note and takes --timeout)."""
    f = str(folder)
    more = ['--timeout', str(timeout)] if timeout is not None else []
    return _next('resume', ['run', f, '--resume', *more], 'POST', '/v1/projects/run',
                 dict(folder=f, resume=True, **({'timeout': timeout} if timeout is not None else {})), why)


def decorate(text, engine, unattended=True, limit=0):
    """A message as Viola gets it from a run: with the unattended note when unattended, the note about a missing export program
    when this machine has none (see NO_EXPORT_NOTE), and the time limit when the run has one worth telling (limit: seconds, see clock_note)."""
    out = with_suffix(text) if unattended else text
    if unattended and not (getattr(engine, 'cut_app', None) or {}).get('app') and NO_EXPORT_NOTE.strip() not in out \
            and len(out) + len(NO_EXPORT_NOTE) <= LIMIT:
        out += NO_EXPORT_NOTE
    note = clock_note(limit) if unattended else ''
    if note and len(out) + len(note) <= LIMIT:
        out += note
    return out


def clock_note(seconds, now=None):
    """The time-limit lines for Viola's message when a run has a limit worth telling (0 < seconds <= CLOCK_MAX), else ''."""
    if not isinstance(seconds, (int, float)) or not 0 < seconds <= CLOCK_MAX:
        return ''
    at = time.strftime('%H:%M', time.localtime((time.time() if now is None else now) + seconds))
    return CLOCK_NOTE.format(minutes=max(1, round(seconds / 60)), at=at)


def clock_reminders(seconds):
    """[(seconds after the start, words)] Viola of a run with this limit is told as it works: halfway (limits of 20 minutes and up)
    and when 5 to 10 minutes are left (15 percent of the limit; limits of 10 minutes and up)."""
    if not isinstance(seconds, (int, float)) or not 600 <= seconds <= CLOCK_MAX:
        return []
    wrap = max(300.0, min(600.0, 0.15 * seconds))
    return ([(seconds / 2, CLOCK_HALF)] if seconds >= 1200 else []) + [(seconds - wrap, CLOCK_WRAP)]


def _seat_last(state, to):
    seat = next((s for s in (state or {}).get('seats') or [] if s.get('seat') == to), None)
    return seat, (seat or {}).get('last')


def _old_card(folder, job):
    """(the task card of an earlier job without its words and carried link, or None; whether its words carried the unattended note)."""
    try:
        raw = _read_fenced(folder, ('jobs', str(int(job)), 'card.json'), JOB_MAX)
        card = json.loads(raw.decode('utf-8')) if raw is not None else None
    except (ValueError, TypeError):
        card = None
    if not isinstance(card, dict):
        return None, False
    marked = UNATTENDED_MARK in str(card.get('task') or '')
    rest = {k: v for k, v in card.items() if k not in ('task', 'carried')}
    return rest or None, marked


def resume_plan(folder, state, to='viola', now=None, force=False):
    """How `resume` carries on, from core's state and the job records. how: 'core' (a desk alive or a job whose desk died: core's own
    resume revives it), 'continue' (the seat's last job was stopped: quota, core's time limit, stopped, a dropped connection; a new message
    asks it to carry on, with the old task card), or 'none' (nothing to carry on, or carrying on as it is would not help: kind says why).
    Core's resume only revives a job whose desk died; every other stop leaves a finished record, so it would find nothing."""
    now = time.time() if now is None else now
    if not isinstance(state, dict):
        return dict(how='none', kind='no_job')
    seats = state.get('seats') or []
    if (state.get('desk') or {}).get('alive') or any((s.get('last') or {}).get('status') == 'crashed' for s in seats):
        return dict(how='core')
    if state.get('for_owner'):
        return dict(how='none', kind='waiting')
    seat, last = _seat_last(state, to)
    if seat is None or seat.get('temp'):
        return dict(how='none', kind='no_seat')
    if not isinstance(last, dict) or not isinstance(last.get('job'), int):
        return dict(how='none', kind='no_job')
    status, job = last.get('status'), last['job']
    if status == 'done':
        return dict(how='none', kind='done', job=job, status=status)
    if status not in CONTINUE_STATUSES and not (force and status in ('stuck', 'unfinished')):   # force: another AI takes it over, so what did not help the same one may help it
        return dict(how='none', kind='stuck', job=job, status=status)
    _, result = job_files(folder, job)
    by = (result or {}).get('by') if isinstance(result, dict) else None
    if status == 'quota' and not force:   # force: the seat was given another AI, whose quota is not the one that ran out
        at = last.get('resets_at', seat.get('resets_at'))
        if isinstance(at, (int, float)) and not isinstance(at, bool) and at > now:
            return dict(how='none', kind='quota_wait', job=job, status=status, when=last.get('resets_text') or seat.get('resets_text') or '')
    reason = dict(quota='quota', timeout='timeout', channel='channel', empty='channel', stuck='desk', unfinished='desk').get(status) or ('owner' if by == 'owner' else 'desk')
    card, marked = _old_card(folder, job)
    return dict(how='continue', reason=reason, job=job, status=status, by=by, seat=to, card=card, unattended=marked)


def _nothing_to_resume(engine, folder, plan, state, to):
    """The result of a `resume` that handed nothing over (plan how='none'): what the last job left, said plainly."""
    f, kind = str(folder), plan.get('kind')
    resumed = {k: plan.get(k) for k in ('how', 'kind', 'job', 'status')}
    if kind == 'waiting':
        status, code, primary, extra, actions = classify(engine, folder, state, [], to, delivery=dict(status='noted'), action='tell')
        return dict(ok=False, status=status, exit_code=int(code), folder=f, why=None, next_actions=actions, resumed=resumed, **extra)
    if kind == 'done':
        return dict(ok=True, status='noted', exit_code=int(ExitCode.DONE), folder=f, why=RESUME_WORDS['done'].format(job=plan['job']),
                    next_actions=[], resumed=resumed)
    if kind == 'quota_wait':
        when = plan.get('when') or ''
        seat, last = _seat_last(state, to)
        quota = dict(resets_at=(last or {}).get('resets_at', (seat or {}).get('resets_at')), resets_text=when,
                     resume_hint=(last or {}).get('resume_hint') or (seat or {}).get('resume_hint'), seat=to)
        return dict(ok=False, status='quota', exit_code=int(ExitCode.QUOTA), folder=f, why=RESUME_WORDS['quota_wait'].format(when=when), quota=quota,
                    next_actions=[resume_next(f, RESUME_WORDS['next_quota'].format(when=when) if when else RESUME_WORDS['next_quota_no_time'])],
                    resumed=resumed)
    if kind == 'stuck':
        job, result = job_files(folder, plan['job'])
        jobs = [dict(job=plan['job'], seat=(job or {}).get('seat') or to,
                     result={k: result[k] for k in RESULT_KEYS if k in result} if isinstance(result, dict) else None)]
        status, code, primary, extra, actions = classify(engine, folder, state, jobs, to, delivery=dict(status='noted'), action='tell')
        got = (primary or {}).get('result') or {}
        why = '\n'.join(w for w in (got.get('why'), RESUME_WORDS['stuck']) if w)
        return dict(ok=False, status=status, exit_code=int(code), folder=f, job=plan['job'], why=why, reply=got.get('reply'), jobs=jobs,
                    next_actions=actions, resumed=dict(resumed, from_earlier=True), **{k: v for k, v in extra.items() if k != 'why'})
    retry = _next('retry', ['run', f, '<要做的事>'], 'POST', '/v1/projects/run', dict(folder=f, prompt='<要做的事>'))
    why = RESUME_WORDS['no_job'] if kind == 'no_job' else f'项目里找不到成员 {to}，resume 没有执行。请运行 python -m headless state 项目文件夹 查看现有成员。'   # shown to the user word for word
    return dict(ok=False, status='error', exit_code=int(ExitCode.ERROR), folder=f, why=why, next_actions=[retry], resumed=resumed)


def resume_now(engine, folder, to='viola'):
    """`resume` handed over without waiting (POST /v1/projects/resume, resume --no-wait): the same plan as a waiting resume."""
    target = normalize_folder(folder)
    plan = resume_plan(target, engine.state(target), to)
    if plan['how'] == 'core':
        return dict(engine.resume(target), resumed=dict(how='core'))
    if plan['how'] == 'continue':
        sent = engine.ask(target, decorate(CONTINUE[plan['reason']], engine, plan['unattended']), plan['seat'], plan['card'])
        return dict(sent, resumed={k: plan.get(k) for k in ('how', 'reason', 'job', 'status', 'by')})
    return _nothing_to_resume(engine, target, plan, engine.state(target), to)


def error_code(error):
    """A controlled code for an error that leaves this process (see common.ERROR_WORDS)."""
    if isinstance(error, (TimeoutError, _ib.CoreSlow)):
        return 'slow'
    if isinstance(error, _ib.CoreFailed):
        return 'core_failed'
    if isinstance(error, Conflict):
        return 'conflict'
    if fenced_words(error):
        return 'fence'
    if isinstance(error, (ValueError, PermissionError)):
        return 'refused'
    return 'internal'


def _state(session):
    """The project's state, read through the session this run already holds (a project being closed refuses new readers)."""
    return session.call(session.bridge.state)


def _settled(session):
    """(settled, state): nothing this engine started is running, no desk is alive, nobody is at work."""
    if session.busy():
        return False, None
    now = _state(session)
    if now is None:
        return True, None
    return (not now['desk']['alive'] and now['project']['code'] != 'working'), now


def _quote_details(engine, folder, qids):
    return [dict(id=qid, quote=engine.plugins.read_quote(folder, qid)) for qid in qids]


def _questions(engine, folder, state):
    """Every question waiting for the owner, with the quotes it names and whether it is about paid generation."""
    asks = []
    for m in (state or {}).get('for_owner') or []:
        qids = quote_tag_ids(m.get('text', ''))
        asks.append(dict(id=m.get('id'), sender=m.get('sender'), text=m.get('text'), t=m.get('t'), quote_ids=qids, is_paid_gen=bool(qids or m.get('money')), **({'only_user': True} if m.get('only_user') else {}),
                         quotes=_quote_details(engine, folder, qids) if engine is not None else []))
    return asks


def _jobs(folder, before):
    """The jobs this run made or moved on: new numbers; older ones whose result appeared, changed or went away; and older ones whose
    record grew while they have no result (they moved on and left none). A job that only gained a side note keeps its old result."""
    out = []
    for n, mark in job_marks(folder).items():
        old = before.get(n)
        if old is not None:
            result_same = old[0] == mark[0]
            grew = mark[1] is not None and old[1] is not None and mark[1] > old[1]
            if result_same and not (grew and mark[0] is None):
                continue
        job, result = job_files(folder, n)
        out.append(dict(job=n, seat=(job or {}).get('seat'), result={k: result[k] for k in RESULT_KEYS if k in result} if isinstance(result, dict) else None))
    return out


def _crashed(folder, run):
    """How the core command a run started ended, from the bridge's own record, when it ended abnormally; else None."""
    if not run:
        return None
    try:
        raw = _read_fenced(folder, ('shell', 'events.jsonl'), RECORD_MAX)
    except ValueError:
        return None
    for line in reversed((raw or b'').split(b'\n')[:-1]):
        try:
            row = json.loads(line.decode('utf-8'))
        except ValueError:
            continue
        if isinstance(row, dict) and row.get('kind') == 'shell.end' and row.get('run') == run:
            return dict(code=row.get('code'), why=row.get('why')) if row.get('status') in ('crashed', 'interrupted') else None
    return None


def _gate_fault(result):
    text = str(result.get('why') or '') + str(result.get('issues') or '')
    return any(mark in text for mark in GATE_MARKS) or fenced_words(text)


def _kind(job):
    result = job.get('result')
    return JOB_KINDS.get(result.get('status'), 'error') if isinstance(result, dict) else 'error'


SIDE_STATUSES = ('channel', 'empty', 'quota', 'timeout', 'cancelled', 'unfinished', 'stuck')   # a helper ending like this, beside Viola that finished, is not the run's ending
# never a side matter: a job that crashed or left no result (the software's own fault), a check that is broken (check_fault, gate_fault), a stop by the owner


def side_jobs(jobs, to):
    """(jobs that decide how the run ended, jobs that failed on the side). What the person handed the work to finished is what the run
    delivered: a helper's job that did not end well is only listed (side_problems), it does not make the run an error, a quota or a
    block, and neither does a job of a seat that was done again later by that same seat. A crash, a missing result, a broken check and a stop by the owner always decide."""
    last = {}
    for j in jobs:
        last[j.get('seat')] = j
    viola = last.get(to)
    viola_done = viola is not None and _kind(viola) == 'done'
    keep, side = [], []
    for j in jobs:
        k = _kind(j)
        later_done = last[j.get('seat')] is not j and _kind(last[j.get('seat')]) == 'done'
        by_owner = k == 'cancelled' and (j.get('result') or {}).get('by') == 'owner'
        status = (j.get('result') or {}).get('status') if isinstance(j.get('result'), dict) else None
        if k != 'done' and not by_owner and ((viola_done and j.get('seat') != to and status in SIDE_STATUSES) or (later_done and status in SIDE_STATUSES)):
            side.append(j)
        else:
            keep.append(j)
    return keep, side


def classify(engine, folder, state, jobs, to, checks=None, crashed=None, delivery=None, action='ask'):
    """_classify over the jobs that decide the ending (side_jobs); the ones that failed on the side come along as `side_problems`."""
    keep, side = side_jobs(jobs, to)
    status, code, primary, extra, actions = _classify(engine, folder, state, keep, to, checks, crashed, delivery, action)
    if side:
        extra = dict(extra, side_problems=[dict(job=j.get('job'), seat=j.get('seat'), status=_kind(j), why=str((j.get('result') or {}).get('why') or '')[:160]) for j in side])
    return status, code, primary, extra, actions


def _classify(engine, folder, state, jobs, to, checks=None, crashed=None, delivery=None, action='ask'):
    """(status, exit code, primary job, extra fields, next actions) from what core recorded. Every job the run touched counts, not
    only the primary one. delivery: how core confirmed the hand-over (status, why); a status outside SEND_OK, a missing one included,
    is never success. crashed: how the command this run started ended, when abnormally. action: ask, answer, resume or tell (only a
    tell may end with no job at all)."""
    f = str(folder)
    asks = _questions(engine, folder, state)
    primary = next((j for j in reversed(jobs) if j['seat'] == to), jobs[-1] if jobs else None)
    result = (primary or {}).get('result') or {}
    actions = []
    retry = _next('retry', ['run', f, '<再说一遍>'], 'POST', '/v1/projects/run', dict(folder=f, prompt='<再说一遍>'))
    kinds = [_kind(j) for j in jobs]
    by_owner = next((j for j in jobs if _kind(j) == 'cancelled' and (j.get('result') or {}).get('by') == 'owner'), None)
    if by_owner:   # the owner stopped it: that is how it ended, whatever questions are still open (they come along)
        return 'cancelled', ExitCode.CANCELLED, primary if primary is by_owner else by_owner, dict(for_owner=asks) if asks else {}, actions
    if asks:
        for a in asks:
            hers = W.say('cmd.only_user') if a.get('only_user') else ''   # whoever reads this may be another AI program: it types none of these for the user
            reply = '<用户本人的答复>' if hers else '<你的答复>'
            actions.append(_next('answer', ['answer', f, a['id'], reply], 'POST', '/v1/projects/answer', dict(folder=f, question=a['id'], text=reply),
                                 hers or '回答这个问题（花钱的报价单只认你自己的答复）。'))
            actions.append(_next('answer_and_run', ['run', f, '--answer', a['id'], reply], 'POST', '/v1/projects/run',
                                 dict(folder=f, answer_question=dict(id=a['id'], text=reply)), '回答后一直跑到结束。' + hers))
        return 'waiting_owner', ExitCode.WAITING_OWNER, primary, dict(for_owner=asks), actions
    sent_status = (delivery or {}).get('status')
    if sent_status not in SEND_OK:
        extra = dict(delivery=dict(status=sent_status, why=(delivery or {}).get('why') or '没有确认这句话交到了。'))
        if sent_status == 'blocked':
            return 'blocked', ExitCode.BLOCKED, primary, dict(extra, blocked_kind='send'), [retry]
        return 'error', ExitCode.ERROR, primary, dict(extra, process=crashed) if crashed else extra, [retry]
    if 'cancelled' in kinds:
        hit = next(j for j in jobs if _kind(j) == 'cancelled')
        # stopped by the software (a desk closing, Viola's own end taking its helpers): carry on; stopped by the owner: theirs to say
        return 'cancelled', ExitCode.CANCELLED, primary if result.get('status') == 'cancelled' else hit, {}, [resume_next(f, RESUME_WORDS['next_stopped'])]
    seats = (state or {}).get('seats') or []
    hit = next((j for j in jobs if _kind(j) == 'quota'), None)   # only this run's jobs, never an old pause
    if hit:
        paused = next((s for s in seats if s.get('seat') == hit['seat']), None)
        got = hit['result']
        quota = dict(resets_at=got.get('resets_at', (paused or {}).get('resets_at')), resets_text=got.get('resets_text') or (paused or {}).get('resets_text'),
                     resume_hint=got.get('resume_hint') or (paused or {}).get('resume_hint'), seat=(paused or {}).get('seat') or hit.get('seat'))
        seat = quota['seat'] or 'viola'
        when = quota.get('resets_text')
        actions.append(resume_next(f, RESUME_WORDS['next_quota'].format(when=when) if when else RESUME_WORDS['next_quota_no_time']))
        actions.append(_next('seat_set', ['seat', 'set', f, seat, '--base', '<底座>', '--model', '<模型>'], 'POST', '/v1/seats/set',
                             dict(folder=f, seat=seat, base='<底座>', model='<模型>'), '或者换一个模型接手。'))
        return 'quota', ExitCode.QUOTA, hit, dict(quota=quota), actions
    unsure_checks = bool(checks and checks.get('needs_approval'))
    blocked = [j for j in jobs if _kind(j) == 'blocked' or (_kind(j) == 'error' and j.get('result') and (unsure_checks or _gate_fault(j['result'])))]
    if blocked:
        worst = primary if primary in blocked else blocked[-1]
        got = worst.get('result') or {}
        unsure = unsure_checks or CHECKS_UNSURE in str(got.get('why') or '') + str(got.get('issues') or '')
        if unsure and checks and checks.get('approval_version'):
            v = checks['approval_version']
            actions.append(_next('checks_approve', ['checks', 'approve', f, '--version', v], 'POST', '/v1/checks/approve', dict(folder=f, version=v),
                                 '核对项目里的检查后确认允许运行。'))
        rules = sorted({str(i.get('where', '')).strip('检查「」') for i in got.get('issues') or [] if isinstance(i, dict) and i.get('code') == 'rule'} - {''})
        for name in rules:
            actions.append(_next('waive', ['waive', f, name, '<理由>'], 'POST', '/v1/projects/waive', dict(folder=f, name=name, reason='<理由>'),
                                 '只有你能放行一次检查。'))
        if got.get('status') == 'timeout':   # core's own time limit for one job: carry on from where it stopped
            actions.append(resume_next(f, RESUME_WORDS['next_stopped']))
        actions.append(_next('retry', ['run', f, '<接着做什么>'], 'POST', '/v1/projects/run', dict(folder=f, prompt='<接着做什么>')))
        kind = 'checks' if unsure or rules or got.get('status') == 'check_fault' else 'fence' if _gate_fault(got) else 'work'
        more = dict(unapproved_checks=(checks or {}).get('unapproved') if unsure else None, blocked_kind=kind)
        if got.get('status') == 'waiting':
            more['waiting_on'] = [s.get('waiting_on') for s in seats if s.get('code') == 'waiting']
        return 'blocked', ExitCode.BLOCKED, worst, more, actions
    failed = [j for j in jobs if _kind(j) == 'error']
    if failed or crashed:
        worst = primary if primary in failed else failed[-1] if failed else primary
        extra = {}
        if worst is None or not worst.get('result'):
            extra['why'] = NO_JOB_WHY if not jobs else '有一件活没有留下结果（可能中途断了）。'
        elif worst.get('result', {}).get('status') not in JOB_KINDS:
            extra['why'] = '有一件活的结果不认识（没有写状态，或状态不是软件认得的几种），不能算做完。'
        if crashed:
            extra['process'] = crashed
            extra.setdefault('why', '这次交出去的命令异常退出了。')
        dropped = bool((worst or {}).get('result')) and worst['result'].get('status') in ('channel', 'empty')
        return 'error', ExitCode.ERROR, worst, extra, ([resume_next(f, RESUME_WORDS['next_stopped'])] if dropped or crashed else []) + [retry]
    if not jobs:
        if action != 'tell':
            return 'error', ExitCode.ERROR, None, dict(why=NO_JOB_WHY), [retry]
        return 'noted', ExitCode.DONE, None, {}, actions
    return 'done', ExitCode.DONE, primary, {}, actions


def _blocked_checks(folder, listed, reason='unapproved', code=None):
    f = str(folder)
    v = listed.get('approval_version')
    actions = [_next('run_auto_approve', ['run', f, '<要做的事>', '--auto-approve-checks'], 'POST', '/v1/projects/run',
                     dict(folder=f, prompt='<要做的事>', auto_approve_checks=True))]
    if v:
        actions.insert(0, _next('checks_approve', ['checks', 'approve', f, '--version', v], 'POST', '/v1/checks/approve', dict(folder=f, version=v)))
    why = CHECKS_WORDS[reason]
    if code:
        why += ERROR_WORDS.get(code, '')
    return dict(ok=False, status='blocked', exit_code=int(ExitCode.BLOCKED), folder=f, reason='unapproved_checks' if reason in ('unapproved', 'changed') else reason,
                blocked_kind='fence' if code == 'fence' else 'checks', code=code, unapproved_checks=listed.get('unapproved'), approval_version=v,
                why=why, next_actions=actions)


def _list_checks(session):
    """(listed, None), or (None, a blocked result) when the list cannot be had for any reason (a link in the check folder, core slow
    or failing, a child that died): the run never starts on a list it could not read."""
    try:
        return session.call(session.bridge.checks_workshop, 'list', str(session.folder)), None
    except _Expired:
        raise
    except Exception as error:
        if _expired():
            raise _Expired() from None
        return None, _blocked_checks(session.folder, dict(unapproved=[], approval_version=None), 'unreadable', error_code(error))


class _Expired(Exception):
    """The run's one deadline passed in the middle of a step."""


def _expired():
    return past_deadline()


def _timeout_result(engine, session, target, started, sent, events, before, cancel_on_timeout):
    def read_state():
        try:
            return _state(session)
        except Exception:
            return None
    state = read_state()
    out = dict(ok=False, status='timeout', exit_code=int(ExitCode.TIMEOUT), folder=str(target), seconds=round(time.monotonic() - started, 1),
               sent=sent, events=len(events), jobs=_jobs(target, before) if before is not None else [], cancel_requested=bool(cancel_on_timeout),
               cancel_result=None, cancelled=False,
               next_actions=[_next('cancel', ['cancel', str(target)], 'POST', '/v1/projects/cancel', dict(folder=str(target)))])
    if cancel_on_timeout:
        try:
            out['cancel_result'] = session.call(session.bridge.cancel, '', 'desk')
        except Exception as error:
            out['cancel_result'] = dict(ok=False, error=safe_text(error))
        end = time.monotonic() + 5   # the clean-up gets its own few seconds after the deadline
        while time.monotonic() < end:
            state = read_state() if not session.busy() else None
            if state is not None and not state['desk']['alive'] and all(s.get('code') in ('idle', 'ended') for s in state.get('seats') or []):
                break
            time.sleep(0.2)
        # stopped only when nothing this engine started still runs and core itself says every seat stopped
        out['cancelled'] = not session.busy() and state is not None and not state['desk']['alive'] \
            and all(s.get('code') in ('idle', 'ended') for s in state.get('seats') or [])
    working = [dict(seat=s.get('seat'), job=s.get('job'), code=s.get('code')) for s in (state or {}).get('seats') or [] if s.get('code') not in ('idle',)]
    out['still_running'] = dict(pids=[r['proc'].pid for r in list(session.bridge.runs.values())], seats=working, desk=(state or {}).get('desk'))
    return out


def _delivery(session, sent, jobs=()):
    """How core confirmed the hand-over: the answer core gave at once; a pending one by what it said later; one that made this command
    the desk by how that command ended (normally: started; abnormally: crashed, unless it had work going (jobs): then the words were in,
    and it is the work that broke; not reaped: unconfirmed)."""
    run, status = sent.get('run'), sent.get('status')
    if status == 'pending':
        late = session.bridge.sends.get(run) or dict(status='unconfirmed', why='没等到核心确认这句话交到了。')
        return late if late.get('status') in SEND_OK + UNSENT else dict(status='started')   # 原来的台子刚好关了，这条命令自己把活做了：回的是那件活怎么结束的
    if status == 'started':
        end = session.bridge.ended.get(run)
        if end is None:
            return dict(status='unconfirmed', why='交出去的命令还没结束。')
        return dict(status='started') if end.get('code') in (0, 2) or jobs else dict(status='crashed', why=end.get('why') or '交出去的命令异常退出了。')
    return dict(status=status, why=sent.get('why'))


def _handed_elsewhere(engine, target, action, answer_question, final, to, rules):
    """The project is held by another process (its own run, say): an answer or a note goes to that process's running desk through
    core and this call ends there; the other process follows the work and settles it."""
    if rules is not None:
        raise Conflict('项目正由另一个进程运行，这时不改它的规矩。')
    if action == 'answer':
        qid, text, answer_to = _answer_parts(answer_question)
        sent = engine.answer(target, qid, text, answer_to)
    else:
        sent = engine.tell(target, final, to)
    engine.said('answer' if action == 'answer' else 'say', sent)
    ok = sent.get('status') in ('handed', 'done', 'noted')
    code = ExitCode.DONE if ok else ExitCode.BLOCKED if sent.get('status') == 'blocked' else ExitCode.ERROR
    return dict(ok=ok, status='handed' if ok else sent.get('status') or 'error', exit_code=int(code), folder=str(target), elsewhere=True, sent=sent,
                why='项目正由另一个进程运行，这句话已经交给它正在干活的台子；后面怎么样在那个进程里看。' if ok else sent.get('why'),
                **({} if ok else dict(blocked_kind='send') if code == ExitCode.BLOCKED else {}), next_actions=[])


def _answer_parts(answer_question):
    if isinstance(answer_question, dict):
        return answer_question.get('id'), answer_question.get('text'), answer_question.get('to')
    (qid, text), answer_to = answer_question, None
    return qid, text, answer_to


def run_task_once(engine, folder, prompt=None, *, to='viola', unattended=True, auto_approve_checks=False, answer_question=None, resume_existing=False,
             timeout=WAIT_DEFAULT, poll_interval=0.1, on_event=None, close_on_exit=True, cancel_on_timeout=False, card=None, tell_only=False, rules=None, force=False):
    """Run one task in `folder` to the end (or `timeout` seconds, one deadline for every step; 0: no limit) and return how it ended (see
    classify). rules: text written as the project's .creator/规矩.md before the hand-over. resume_existing: carry on what was stopped
    (resume_plan); a prompt given with it is what Viola is told instead of the default words."""
    target = normalize_folder(folder)
    if sum(bool(x) for x in (answer_question, resume_existing, prompt is not None and not resume_existing)) != 1:
        raise ValueError('要么写要做的事，要么 --answer 回答一个问题，要么 --resume 接着做，只能选一种。')
    if resume_existing and prompt is not None and not str(prompt).strip():
        prompt = None
    try:
        seconds = float(timeout)
    except (TypeError, ValueError):
        seconds = -1.0
    if not math.isfinite(seconds) or seconds < 0 or seconds > WAIT_MAX:   # the message below is shown to the user word for word
        raise ValueError(f'timeout 的值不对。请改成 0 到 {WAIT_MAX} 之间的数字，单位是秒。设为 0 会一直等到做完。')
    final = (decorate(prompt, engine, unattended, seconds) if not tell_only else prompt) if prompt is not None else None
    if final is not None and (not isinstance(final, str) or not final.strip() or len(final) > LIMIT):
        raise ValueError(f'请输入 1 到 {LIMIT} 字。')
    if seconds == 0 and cancel_on_timeout:
        raise ValueError('timeout 设为 0 会一直等，不会超时，不能和 cancel_on_timeout 同时用。请去掉其中一个。')
    started = time.monotonic()
    end_at = math.inf if seconds == 0 else started + max(0.2, seconds)
    action = 'answer' if answer_question else 'resume' if resume_existing else 'tell' if tell_only else 'ask'
    with deadline(end_at):
        key = engine.begin_task(target)
        return _run_owned(engine, target, key, started, end_at, final, action, to, auto_approve_checks, answer_question, poll_interval, on_event,
                          close_on_exit, cancel_on_timeout, card, rules, unattended, force)


WATCH_WORDS = dict(no_job=W.say('watch.no_job'), owner_stop=W.say('watch.owner_stop'))
PERSIST_BACKOFF = (20, 60, 180)   # seconds between one failed attempt and the next automatic "carry on"
PERSIST_WAIT = 3600   # a used-up quota that comes back within this many seconds is waited for; a later one is left to the person
LOGIN_WORDS = ('登录失效', '订阅过期')   # job.NO_LOGIN: saying it again does nothing, a person has to log in or change the AI


def persist_plan(result, tried, persist, wait_max=PERSIST_WAIT, backoff=PERSIST_BACKOFF, now=None, to='viola'):
    """(reason, seconds to wait before carrying on) when a run that ended this way may be carried on by itself, else None. Only the endings
    where nothing is lost by saying "carry on" again: the connection dropped, the AI said nothing, a job ran into its time limit, a quota
    that comes back soon. Never: a stop by the owner, a question waiting for the owner, a check that is not passed or is broken, a login
    gone, a quota with no known return time (waiting for it blind would only burn the run)."""
    if not isinstance(result, dict) or result.get('status') in (None, 'done', 'noted', 'cancelled', 'waiting_owner') or tried >= persist:
        return None
    kinds = [((j or {}).get('result') or {}).get('status') for j in result.get('jobs') or []]
    if not kinds or 'cancelled' in kinds or any(k in ('check_fault', 'gate_fault', 'unfinished', 'stuck', 'waiting', 'blocked') for k in kinds):
        return None
    mine = [((j or {}).get('result') or {}).get('status') for j in result.get('jobs') or [] if (j or {}).get('seat') == to]
    last = mine[-1] if mine else None   # the seat the run was handed to: a helper's failed job is not a reason to say it again to Viola
    why = str(result.get('why') or '')
    if last == 'quota':
        at = (result.get('quota') or {}).get('resets_at')
        if not isinstance(at, (int, float)) or isinstance(at, bool):
            return None
        wait = at - (time.time() if now is None else now) + 10
        return ('quota', max(wait, 1.0)) if wait <= wait_max else None
    if last in ('channel', 'empty') and not any(w in why for w in LOGIN_WORDS):
        return 'channel', float(backoff[min(tried, len(backoff) - 1)])
    if last == 'timeout':
        return 'timeout', float(backoff[0])
    return None


def cause_words(result, seat):
    mine = [((j or {}).get('result') or {}).get('status') for j in result.get('jobs') or [] if (j or {}).get('seat') == seat]
    why = str(result.get('why') or '')
    if any(w in why for w in LOGIN_WORDS):
        return '登录失效了'
    return dict(quota='额度用完了', channel='和 AI 服务的连接一直断', empty='一直没有回话', timeout='干活时间到了上限', stuck='交付检查打回几次还是同一个问题', unfinished='交付检查打回几次也没过').get(mine[-1] if mine else '', '停下了')


def seat_words(engine, folder, seat):
    try:
        row = next((x for x in engine.state(normalize_folder(folder)).get('seats') or [] if x.get('seat') == seat), None) or {}
    except Exception:
        row = {}
    return f'{row.get("base") or "?"} {row.get("model") or ""}'.strip()


def auto_pick(engine, folder, seat, swapped):
    """(candidate, None) or (None, why there is none): the next AI for a seat, by headless.fallback (the owner's file, what this computer can use)."""
    prefs, problem = fb.read_prefs(engine.user_dir) if hasattr(engine, 'user_dir') else (dict(order=[], never=False, metered=False, subscription=[]), None)
    if problem:
        return None, problem
    if prefs['never']:
        return None, W.say('swap.never')
    try:
        row = next((x for x in engine.state(normalize_folder(folder)).get('seats') or [] if x.get('seat') == seat), None) or {}
        have = engine.bases().get('bases') or []
    except Exception as error:
        return None, W.say('swap.cannot_list')
    from core import bases
    got, skipped = fb.pick(have, row.get('base') or '', prefs, tried=swapped, fits=lambda name: not row.get('read_only') or bases.may_follow(row.get('base'), name))
    if got:
        return got[0], None
    return None, W.say('swap.none') if not skipped else W.say('swap.none_with', 全部原因=' '.join(w for _, w in skipped))


def fallback_plan(result, fallback, to='viola'):
    """True when the seat the run was handed to ended on something another AI could carry on (quota of any length, a login gone, the
    connection or the AI itself keeps failing, the time limit) and the owner named one more to try (run --fallback)."""
    if not fallback or not isinstance(result, dict) or result.get('status') in (None, 'done', 'noted', 'cancelled', 'waiting_owner'):
        return None
    mine = [((j or {}).get('result') or {}) for j in result.get('jobs') or [] if (j or {}).get('seat') == to]
    last = mine[-1] if mine else {}
    if last.get('listening'):
        return None
    issues = last.get('issues') or []
    if last.get('status') == 'stuck' and issues and all((i or {}).get('code') == 'rule' for i in issues):
        return None   # only the owner's own checks keep failing, the same twice: their words and a check disagree, a different AI cannot settle that
    return True if last.get('status') in ('quota', 'channel', 'empty', 'timeout', 'stuck', 'unfinished') else None   # the last two: its checks still fail after every send-back ("换一个模型接手")


def run_task(engine, folder, prompt=None, *, persist=0, persist_wait=PERSIST_WAIT, backoff=PERSIST_BACKOFF, timeout=WAIT_DEFAULT, on_event=None, watch=False, fallback=(), auto_fallback=False, **kw):
    """run_task_once, and when the run ends in a way that only needs "carry on" (persist_plan) and `persist` allows, say that for the owner
    after a pause (resume), up to `persist` times, inside the same overall `timeout`. The result says what was done: `auto_resumed`,
    one entry per carry-on (why it stopped, how long it waited); when it still ends badly its `why` says so."""
    def attempt(*args, **kwargs):
        token = NO_SWAP.set(not auto_fallback)
        try:
            return run_task_once(*args, **kwargs)
        finally:
            NO_SWAP.reset(token)

    began, tried, log = time.monotonic(), 0, []
    if watch:   # a scheduled look-in: carry on what stopped by itself, leave alone what the owner stopped and what only a person can answer
        target = normalize_folder(folder)
        try:
            plan = resume_plan(target, engine.state(target), kw.get('to') or 'viola')
        except (TimeoutError, _ib.CoreSlow, ValueError, Conflict):   # a desk killed a moment ago still holds the project: that is what carrying on is for
            plan = dict(how='none')
        if plan['how'] == 'none' and plan.get('kind') == 'no_job':   # nothing was ever done here: nothing to carry on
            return dict(ok=True, status='noted', exit_code=0, folder=str(target), why=WATCH_WORDS['no_job'], jobs=[], next_actions=[], resumed=dict(plan))
        if plan['how'] == 'continue' and (plan.get('by') == 'owner' or plan.get('status') == 'cancelled' and link.ending(link.marks(target), (engine.timeline(target) or {}).get('events') or []) == 'user'):   # or stopped by the software as it moved into the window, and the user had stopped it
            return dict(ok=True, status='noted', exit_code=0, folder=str(target), why=WATCH_WORDS['owner_stop'], jobs=[], next_actions=[], resumed=dict(plan, how='none', kind='owner_stop'))
    got = attempt(engine, folder, prompt, timeout=timeout, on_event=on_event, **kw)
    fallback, force, words, swapped, failed = list(fallback or ()), False, None, [], []
    while True:
        plan = persist_plan(got, tried, persist, persist_wait, backoff, to=kw.get('to') or 'viola') if not kw.get('answer_question') and not kw.get('tell_only') else None
        left = (timeout - (time.monotonic() - began)) if timeout else math.inf
        if plan is not None and plan[1] + 5 >= left:
            break
        if plan is None:   # nothing more to say to the same AI: give the seat another one, the owner's named one first
            if kw.get('answer_question') or kw.get('tell_only') or left <= 10 or not fallback_plan(got, True, to=kw.get('to') or 'viola'):
                break
            seat = kw.get('to') or 'viola'
            cause = cause_words(got, seat)
            if fallback:
                base, model = fallback.pop(0)
                old, new = seat_words(engine, folder, seat), f'{base} {model}'
            else:
                pick, note = auto_pick(engine, folder, seat, swapped) if auto_fallback and len(swapped) < fb.MAX_SWAPS else (None, None)
                if pick is None:
                    if note:
                        got['why'] = f'{got.get("why") or ""} {note}'.strip()
                        got['fallback_skipped'] = note
                    break
                base, model = pick['base'], pick['model']
                old, new = seat_words(engine, folder, seat), f'{pick["title"]} {model}'
            swapped.append(base)
            try:
                engine.seat(folder, 'set', seat=seat, base=base, model=model)
            except Exception as error:   # a named one that does not exist or is refused here: keep how the run ended, say why, try the next
                from .server import scrub
                note = f'{base}:{model} {scrub(error, 300) if isinstance(error, (ValueError, Conflict)) else safe_text(error)}'
                failed.append(note)
                continue
            log.append(dict(n=len(log) + 1, reason='fallback', status=got.get('status'), why=str(got.get('why') or '')[:160], waited=0, base=base, model=model, was=old, cause=cause))
            if on_event:
                on_event(dict(type='run.auto_resume', data=log[-1]))
            force, words = True, fb.handoff_words(old, new, cause)
        else:
            reason, wait = plan
            log.append(dict(n=tried + 1, reason=reason, status=got.get('status'), why=str(got.get('why') or '')[:160], waited=round(wait, 1)))
            if on_event:
                on_event(dict(type='run.auto_resume', data=log[-1]))
            time.sleep(wait)
            tried, force, words = tried + 1, False, None
        left = (timeout - (time.monotonic() - began)) if timeout else 0
        again = {k: v for k, v in kw.items() if k not in ('card', 'rules', 'resume_existing', 'answer_question', 'tell_only')}
        got = attempt(engine, folder, words, resume_existing=True, timeout=left if timeout else 0, on_event=on_event, force=force, **again)
    if failed:
        got['fallback_failed'] = failed
        if got.get('status') != 'done':
            got['why'] = f'{got.get("why") or ""} {" ".join(failed)}'.strip()
    if log:
        got['auto_resumed'] = log
        if got.get('status') != 'done':
            got['why'] = f'{got.get("why") or ""}（软件已自己接着做了 {len(log)} 次，还是没做完，不再自动重试。）'.strip()
    return got


def _owed_words(which, asked, target):
    """The part of a reminder about the owner's hand-overs: which ones the project has no version of yet, when the owner's words list them
    (owed.missing); the plain words when they do not, or the look fails. which: 'half' or 'wrap'. (words, the labels still missing or None)."""
    try:
        miss = owed.missing(asked, target) if asked else None
    except Exception:   # a rough look that breaks says nothing specific, never stops the reminder
        miss = None
    if miss is None:
        return OWED[which], None
    return (OWED[which + '_some'].format(items='；'.join(miss)) if miss else OWED[which + '_none']), miss


def _asked_text(target, final):
    """The owner's words the run works for: what it handed over, else the task of the newest job that has one (a resume says only "carry on")."""
    if final and owed.asked(final):
        return final
    try:
        for n in sorted(job_marks(target), key=lambda x: -int(x) if str(x).isdigit() else 0)[:20]:
            raw = _read_fenced(target, ('jobs', str(n), 'card.json'), JOB_MAX)
            task = (json.loads(raw.decode('utf-8')) or {}).get('task') if raw else None
            if isinstance(task, str) and owed.asked(task):
                return task
    except Exception:
        pass
    return final


def _tell_clock(engine, target, to, words, left, asked=None):
    """Tell Viola how long it has left (CLOCK_HALF, CLOCK_WRAP), with what of the owner's list is still missing. Never fails the run: a
    note that cannot get in is only recorded as not told."""
    owed_text, miss = _owed_words('half' if words is CLOCK_HALF else 'wrap', asked, target)
    text = words.format(left=max(1, int(left // 60)), at=time.strftime('%H:%M', time.localtime(time.time() + left)), owed=owed_text)
    try:
        result = engine.tell(target, text, to, from_task=True)
        if result.get('submitted') is False or result.get('status') not in ('started', 'handed'):
            return dict(left_s=round(left), told=False, why='未确认送达')
        return dict(left_s=round(left), told=True, **({'missing': miss} if miss is not None else {}))
    except Exception as error:   # a desk going away this instant, core slow: the run goes on, the record says why
        return dict(left_s=round(left), told=False, why=safe_text(error)[:160])


def _run_owned(engine, target, key, started, end_at, final, action, to, auto_approve_checks, answer_question, poll_interval, on_event,
               close_on_exit, cancel_on_timeout, card, rules, unattended=True, force=False):
    feed, events, still, borrowed, session, sent, before, resumed = None, [], False, None, None, None, None, None
    budget_s, told = (end_at - started if math.isfinite(end_at) else 0), []

    def timed_out():
        nonlocal still
        if session is None:
            return dict(ok=False, status='timeout', exit_code=int(ExitCode.TIMEOUT), folder=str(target), seconds=round(time.monotonic() - started, 1),
                        sent=sent, events=len(events), jobs=[], still_running=dict(pids=[], seats=[], desk=None), next_actions=[])
        with deadline(time.monotonic() + 5 + (8 if cancel_on_timeout else 0), replace=True):   # reading what is left gets its own short budget once the run's own has run out
            result = _timeout_result(engine, session, target, started, sent, events, before, cancel_on_timeout)
        still = bool(result['still_running']['pids'] or result['still_running']['seats'])
        return result
    try:
        try:
            borrowing = engine.borrow(target)
            session, created = borrowing.__enter__()
        except ValueError as error:
            if str(error) == LOCK_HELD and action in ('answer', 'tell'):
                return _handed_elsewhere(engine, target, action, answer_question, final, to, rules)
            raise
        except (TimeoutError, _ib.CoreSlow):
            if time.monotonic() >= end_at:
                return timed_out()
            raise
        except Conflict:
            if time.monotonic() >= end_at:
                return timed_out()
            raise
        borrowed = (session, created)
        try:
            if not (target / '.creator' / 'project.json').exists():
                engine.project_init(target)
            if rules is not None:
                engine.set_rules(target, rules)
            listed, refused = _list_checks(session)
            if refused:
                return refused
            if listed.get('needs_approval'):
                if not auto_approve_checks:
                    return _blocked_checks(target, listed)
                try:
                    engine.checks_workshop(target, 'approve', version=listed.get('approval_version'))
                except (TimeoutError, _ib.CoreSlow):
                    if time.monotonic() >= end_at:
                        return timed_out()
                    return _blocked_checks(target, listed, 'approve_failed', 'slow')
                except Exception as error:
                    return _blocked_checks(target, listed, 'approve_failed', error_code(error))
                listed, refused = _list_checks(session)
                if refused:
                    return refused
                if listed.get('needs_approval'):
                    return _blocked_checks(target, listed, 'changed')
            version = listed.get('approval_version')
            before = job_marks(target)
            start_state = _state(session)
            spoke = 'answer' if action == 'answer' else 'say' if final is not None and not force else None   # 用户这次真说了话。没带话的接着做、换一家 AI 时软件自己说的（force）都不是
            feed = engine.subscribe(target)
            try:
                if action == 'answer':
                    qid, text, answer_to = _answer_parts(answer_question)
                    sent = engine.answer(target, qid, text, answer_to, from_task=True, checks_version=version)
                elif action == 'resume':
                    plan = resume_plan(target, start_state, to, force=force)
                    if plan['how'] == 'none':
                        return _nothing_to_resume(engine, target, plan, start_state, to)
                    if plan['how'] == 'continue':
                        words = final if final is not None else decorate(CONTINUE[plan['reason']], engine, unattended or plan['unattended'], budget_s)
                        sent = engine.ask(target, words, plan['seat'], plan['card'], from_task=True, checks_version=version)
                        action = 'ask'   # settled like any message: it must start or move on a job
                    else:
                        sent = engine.resume(target, from_task=True, checks_version=version)
                    resumed = {k: plan.get(k) for k in ('how', 'reason', 'job', 'status', 'by')}
                elif action == 'tell':
                    sent = engine.tell(target, final, to, from_task=True, checks_version=version)
                else:
                    sent = engine.ask(target, final, to, card, from_task=True, checks_version=version)
                if spoke:
                    engine.said(spoke, sent)
            except ChecksMoved:
                return _blocked_checks(target, dict(unapproved=None, approval_version=None), 'changed')
            def not_sent(got):
                status = got.get('status') or 'blocked'
                code = ExitCode.CANCELLED if status == 'cancelled' else ExitCode.BLOCKED if status == 'blocked' else ExitCode.ERROR
                return dict(ok=False, status=status, exit_code=int(code), folder=str(target), why=got.get('why'), sent=got,
                            **(dict(blocked_kind='send') if code == ExitCode.BLOCKED else {}), next_actions=[])
            pending = sent.get('status') == 'pending'   # 核心还没回话，不是没收：接着等它的回执，等到这次运行的时限为止
            if not pending and (not sent.get('submitted', True) or sent.get('status') in UNSENT):
                return not_sent(sent)
            state, settled, last_state_check, closed_ids = None, False, 0.0, []
            clock = sorted(clock_reminders(budget_s)) if unattended and action != 'tell' else []   # the time limit, told as it runs
            while True:
                try:
                    while True:
                        item = feed.get_nowait()
                        events.append(item)
                        if item.get('type') == 'question.closed' and isinstance((item.get('data') or {}).get('id'), int):
                            closed_ids.append(item['data']['id'])
                        if on_event:
                            on_event(item)
                except queue.Empty:
                    pass
                now = time.monotonic()
                if now >= end_at:
                    break
                while clock and now - started >= clock[0][0]:
                    _, words = clock.pop(0)
                    if not clock or now - started < clock[0][0]:   # a later reminder already due (a slow start) says it instead
                        told.append(_tell_clock(engine, target, to, words, end_at - now, _asked_text(target, final)))
                if pending and (late := session.bridge.sends.get(sent.get('run'))):
                    pending = False
                    if late.get('status') in UNSENT and not job_marks(target).keys() - before.keys():   # 晚到的回执说没收，也没有新的活
                        return not_sent(dict(sent, **late))
                if not session.busy() and now - last_state_check >= 0.5:
                    last_state_check = now
                    settled, state = _settled(session)
                    if settled:
                        break
                time.sleep(max(0.02, min(float(poll_interval), end_at - now if end_at > now else 0.02)))
            if not settled:
                return timed_out()
            try:   # the poll that settled it may have published its last frames (a question the owner is asked) after the drain above: hand those over too
                while True:
                    item = feed.get_nowait()
                    events.append(item)
                    if item.get('type') == 'question.closed' and isinstance((item.get('data') or {}).get('id'), int):
                        closed_ids.append(item['data']['id'])
                    if on_event:
                        on_event(item)
            except queue.Empty:
                pass
            jobs = _jobs(target, before)
            checks, refused = _list_checks(session)
            status, code, primary, extra, actions = classify(engine, target, state, jobs, to, checks, _crashed(target, sent.get('run')),
                                                             _delivery(session, sent, jobs), action)
            result = (primary or {}).get('result') or {}
            open_now = {m.get('id') for m in (state or {}).get('for_owner') or []}
            was_open = {m.get('id') for m in (start_state or {}).get('for_owner') or []}
            answered = sorted({q for q in closed_ids + engine.task_answers(key) + sorted(was_open - open_now) if isinstance(q, int) and q not in open_now})
            out = dict(ok=code == ExitCode.DONE, status=status, exit_code=int(code), folder=str(target), seat=(primary or {}).get('seat') or to,
                       job=(primary or {}).get('job'), reply=result.get('reply'), why=result.get('why'), changed=result.get('changed'),
                       issues=result.get('issues'), jobs=jobs, seconds=round(time.monotonic() - started, 1), events=len(events),
                       project=(state or {}).get('project'), dropped_events=feed.dropped, answered_during=answered,
                       checks=dict(needs_approval=checks.get('needs_approval'), unapproved=checks.get('unapproved'),
                                   approval_version=checks.get('approval_version')) if checks else dict(error=refused.get('why'), code=refused.get('code')),
                       next_actions=actions)
            out.update({k: result[k] for k in ('told', 'commands') if result.get(k)})
            out.update(extra)
            if resumed:
                out['resumed'] = resumed
            if told:
                out['clock_told'] = told
            engine.publish(key, str(target), 'run.settled', dict(status=status, exit_code=int(code), job=out['job']))
            return out
        finally:
            borrowing.__exit__(None, None, None)
    except (TimeoutError, _ib.CoreSlow, _Expired):
        if isinstance(sys.exc_info()[1], _Expired) or time.monotonic() >= end_at:
            return timed_out()
        raise
    finally:
        try:
            if feed is not None:
                engine.unsubscribe(feed)
        finally:
            engine.end_task(key)
        try:
            if close_on_exit and borrowed and borrowed[1] and not still:
                engine.close_project(target, only_if_auto=True)
        except (Conflict, ValueError):
            pass
