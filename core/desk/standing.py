"""A question the software itself puts to the user once and remembers for every project, till the user changes it in the settings.
Its fixed words and its two answers are in a plugin's plugin.json (`asks`), so no member words it, and only the user's own click answers it.
The plugin's work looks the answer up by itself at every step; while there is none it waits and keeps a note fresh (要问/), which the project's
desk turns into a card for the user like any question of a member's: seen in the window, the tray, on the phone, from any project.
The files are where a member's command can write, so each answer is signed as it is given: by the desk that took the click in, or by the settings
window (shell/settings.cjs). One key serves every project and every way of starting the software, so no desk takes another's for a member's. See Held."""
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import threading
import time
from pathlib import Path

from .. import events
from ..for_model import kit as model_kit
from ..gate import facts

FRESH = 30   # s: a note older than this is of work that is gone
KEY = re.compile(r'([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)')   # plugin.question
SIGNED_BY = 'answers.send_key.json'   # called like the answers: a member's script that reaches for it is stopped before it runs (gate/facts.py GUARDED)
ASKED = '这件事要用户本人答应，软件已经替你问了（{n} 号），用户答了以后等着的活自己接着做。别替用户答，也别再问一遍；不靠它的活接着做。'
OPEN = '这件事软件已经在问用户了（{n} 号），用户还没答。别替用户答，也别再问一遍；不靠它的活接着做。'
ELSEWHERE = '这件事软件正在另一个项目里问用户，答一次所有项目都算数，用户还没答。不靠它的活接着做。'
SETTLED = {True: '用户已经在设置里选了允许，等着的活会自己接着做。', False: '用户已经在设置里选了不允许。这件事不要再做，也不要再问。'}
NOT_KEPT = '你刚才的选择没能存下来，软件当作还没选：什么都没有发出去，稍后会再问你一次。要是一直存不下，看看这台电脑的磁盘是不是满了。'
REWORDED = '{n} 号的字和软件自己的对不上，这张卡已经收回，用户点了也不算。还需要问的话，软件会自己重新问。'
UNCLEAR = '刚才那句话没看出你选的是哪一个，软件当作还没选，什么都没有发出去。请点按钮，或者直接回「{no}」或「{yes}」。'
REFUSED = re.compile('(?:好|嗯|那|就|还是|先|暂时)*(?:(?:不|别)(?:要|用|行|可以|允许|同意|能|准|许)?(?:发送|发|转写|转|送)?|算了|取消|拒绝|no)(?:出去|吧|啊|呀|的|了)*', re.I)
UNDONE = '有程序动了你对「{asked}」的回答，改动没有生效，软件已经改回原来的样子。这件事只认你本人选的，想改主意请到「设置 → 通用」。'
OURS = '{n} 号是软件自己问用户的，只能由用户本人点，不能改它的字，也不能替用户答或撤回。先做不靠它的活。'


def place(*parts):
    return events._user_folder().joinpath('答复', '只问一次', *parts)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    facts._write(str(path), json.dumps(value).encode('utf-8'), False)


def signer(make=False):
    """What the answers are signed with, and when the user last gave each (an older one copied back is no answer). No key when there is nothing yet
    (make: made then). OSError: not to be read right now, no reason to make another."""
    try:
        got = json.loads(place(SIGNED_BY).read_bytes())
    except (FileNotFoundError, ValueError, RecursionError):
        got = None
    if isinstance(got, dict) and re.fullmatch('[0-9a-f]{64}', str(got.get('key'))) and isinstance(got.get('last'), dict):
        return got
    return write(place(SIGNED_BY), dict(key=secrets.token_hex(32), last={})) or signer() if make else dict(key='', last={})


def last(by, key):
    return int(t) if re.fullmatch('[0-9]{1,19}', t := str(by['last'].get(key))) else 0


def sign(by, key, answer, t):   # plugins/material/consent.py and shell/settings.cjs do the same
    return hmac.new(by.encode('ascii'), '\n'.join(('creator-answer-1', key, answer, t)).encode('utf-8'), hashlib.sha256).hexdigest()


def answered(key):
    """(is there a file, (when, answer) when it holds the last one the user gave themselves, else None, when they last gave one). OSError: not to be
    read right now."""
    by = signer()
    try:
        got = json.loads(place(key + '.json').read_bytes())
        answer, t = got['answer'], got['t']
        ours = by['key'] and answer in ('yes', 'no') and t.isdecimal() and int(t) >= last(by, key) and hmac.compare_digest(sign(by['key'], key, answer, t), got['mac'])
        return True, (int(t), answer == 'yes') if ours else None, last(by, key)
    except FileNotFoundError:
        return False, None, last(by, key)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return True, None, last(by, key)


def decided(key):
    """What the user answered, read afresh: True, False, or None (not answered yet, or not readable right now, which is never taken for a no)."""
    try:
        got = events.patiently(lambda: answered(key), 5)[1]
    except OSError:
        return None
    return got and got[1]


class Held:
    """The answers as one desk knows them for as long as it lives, and the only guard over their files: the user's newest word counts, whoever took
    it in (this desk, another, the settings window, the phone), and anything else found there is put back within seconds. The plugin's processes
    check the signature themselves at every step, so nothing counts meanwhile."""
    def __init__(self, told):
        self.told, self.lock, self.known = told, threading.RLock(), {}   # known: key -> (when, answer)

    def look(self, key):
        """True, False, or None: not answered. When the file is not to be read right now: as last known."""
        theirs = False
        with self.lock:
            when, was = self.known.setdefault(key, (0, None))
            try:
                there, got, since = answered(key)
                if got and got[0] > when:   # the user's newest word, whoever took it in
                    when, was = got
                elif since > when + 1 and was is not False:   # there was a newer one, written over before it was seen here: the desk that took it in puts it back by the next look, or it is asked for again
                    when, was = since - 1, None
                elif got != (when, was) and (there or was is False):   # another's writing, an older word copied back, a no taken away: a no stands whatever was done to the files
                    when = max(when, since) if was is False else when
                    self.put(key, when, was)
                    theirs = True
                elif not there:   # a consent gone is one taken back: the settings do that when a no cannot be written
                    was = None
            except OSError:   # held open just now: looked at again in 2 s
                return was
            self.known[key] = when, was
        self.told(key) if theirs else None   # out of the lock: what is said takes the desk's own
        return was

    @staticmethod
    def put(key, when, answer):
        path = place(key + '.json')
        if answer is None:
            os.chmod(path, stat.S_IWRITE)
            return path.unlink()
        by, answer, t = signer(make=True), 'yes' if answer else 'no', str(when)
        write(path, dict(answer=answer, t=t, mac=sign(by['key'], key, answer, t)))
        if last(by, key) < when:   # after the answer, never before: another desk would take the one still there for nobody's
            with contextlib.suppress(OSError):
                write(place(SIGNED_BY), dict(by, last={**by['last'], key: t}))

    def says(self, key):
        """The last known, no file read."""
        return self.known[key][1] if key in self.known else decided(key)


def keep(held, key, answer):
    """The user clicked."""
    with held.lock:
        held.look(key)
        when = max(time.time_ns(), held.known[key][0] + 2)   # newer than any before, whatever the clock says
        events.patiently(lambda: held.put(key, when, answer))
        held.known[key] = when, answer


def spec(key):
    """The question's words as its plugin ships them, or None."""
    found = KEY.fullmatch(str(key))
    asks = events.meta(model_kit.PLUGINS / found[1] / 'plugin.json').get('asks') if found else None   # this one file: every look at a project's state comes here
    got = asks.get(found[2]) if isinstance(asks, dict) else None
    return got if isinstance(got, dict) and all(isinstance(got.get(k), str) and got[k] for k in ('text', 'yes', 'no', 'after_yes', 'after_no')) else None


def undone(key):
    return UNDONE.format(asked=re.split('(?<=？)', (spec(key) or {}).get('text', key))[0])


def keys(given):
    """The questions a plugin asks, by their full names; none for one that asks none."""
    return [f'{given["name"]}.{q}' for q in given['asks']] if given and isinstance(given.get('asks'), dict) else []


def words(given):   # as ask owner --choice writes them (desk.serve): the safe one first
    return given['text'] + ''.join(f'\n{i}. {c}' for i, c in enumerate((given['no'], given['yes']), 1))


def card(key, given):
    return dict(choices=[given['no'], given['yes']], lead=given['text'], confirm=True, standing=key)


def key_of(m):
    return m['card'].get('standing') if isinstance(m.get('card'), dict) else None


def named(choice):
    return re.split('[：:]', choice, maxsplit=1)[0].strip()


def bare(said):   # without the marks and blanks around it; a question mark stays: 允许发送？ is asked, not said
    return re.sub(r'^[\s，,。.！!、~～…；;：:“”‘’"\'「」]+|[\s，,。.！!、~～…；;：:“”‘’"\'「」]+$', '', said)


def explained(given):
    """The question put again after words nobody can take for either answer: it says first how to answer."""
    return dict(given, text=UNCLEAR.format(no=named(given['no']), yes=named(given['yes'])) + '\n' + given['text'])


def whole(m):
    """The card in the software's own words, when the record holds the very same ones; None when it is not this question: the record lies in the
    project, where anything can write, and what the user was shown must be what their click is taken for."""
    key, given = key_of(m), spec(key_of(m))
    fixed = next((card(key, g) for g in (given, explained(given)) if m.get('text') == words(g)), None) if given else None
    return fixed if fixed and all(m['card'].get(k) == v for k, v in fixed.items()) else None


def shown(m):
    """What a line of the talk shows of such a question: the software's words, never the record's. None for any other message."""
    given = spec(key_of(m))
    return given and next((words(g) for g in (given, explained(given)) if m.get('text') == words(g)), words(given))


def picked(given, said):
    """Which answer the user clicked (the window and the phone send the same words) or typed. A yes is only what the button itself says: 可以, 好了
    said of something else sent every recording out. A no is taken in any plain wording; None for all else."""
    for answer, choice in ((False, given['no']), (True, given['yes'])):
        if bare(said) in (named(choice), bare(choice), f'就按「{named(choice)}」来'):
            return answer
    return False if len(said) <= 40 and REFUSED.fullmatch(re.sub(r'[\s，,。.！!~～、]+', '', said)) else None


def waiting(work):
    """{key: (the member whose work waits, when it began to)} for this project."""
    out = {}
    for path in place('要问').glob(events._project_id(work) + '.*.json'):
        try:
            fresh = time.time() - path.stat().st_mtime < FRESH
        except OSError:
            continue
        got = events.meta(path) if fresh else {}
        if KEY.fullmatch(str(got.get('key'))):
            out[got['key']] = (str(got.get('seat') or ''), got.get('t'))
    return out


def let_go(work, seats):
    """The user stopped these members ('*': everything here): work of theirs still waiting for an answer ends (the plugin looks here before it
    takes one), so an answer given later sets nothing going behind the user. The notes go too: whoever still waits writes them anew and is asked for."""
    mark, notes = place('要问', events._project_id(work) + '.停.json'), [p for p in place('要问').glob(events._project_id(work) + '.*.json') if KEY.fullmatch(str(events.meta(p).get('key')))]
    if notes or mark.exists():   # with neither, nothing here ever waited for an answer
        events.save(mark, {**events.meta(mark), **dict.fromkeys(seats, time.time())})
        for path in notes:
            with contextlib.suppress(OSError):
                path.unlink()


def put_up(key, work, number):
    events.save(place(key + '.问着.json'), dict(work=str(work), q=number))


def elsewhere(key, work):
    """Is this question in front of the user in another project already?"""
    at = events.meta(place(key + '.问着.json'))
    if not at.get('work') or Path(str(at['work'])) == Path(work):
        return False
    from . import project
    try:
        return any(q['id'] == at.get('q') and q.get('only_user') for q in project.state(at['work'], ask_desk=False)['for_owner'])
    except Exception:   # noqa: BLE001  a project gone or unreadable: nobody can answer it there
        return False
