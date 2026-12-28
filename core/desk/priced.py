"""A question that has the user pay for something is the software's own, word for word: which service and model, what it makes, what it costs and
its settings, all read from the very order that would go out. A plugin whose work costs money gives each order a mark (plugin.json `order_mark`: a
pattern with the order's number in it) and words its question (its command `question <number>`: JSON with text and, when there are any, choices).
A member's question to the user that carries such a mark sends that one, whatever the member wrote around it; the plugin takes a yes only to
those very words, so one reworded, one without its price, one about another order buys nothing."""
import hashlib
import hmac
import json
import re
import secrets
import socket
import struct
import sys

from .. import events
from ..for_model import kit as model_kit
from ..gate import facts

SPEND_KEY, USERS_OWN = (getattr(sys.modules.get(__name__.split('.')[0]), name, '') or '' for name in ('SPEND_KEY', 'USERS_OWN'))   # core/__init__.py, read the way gate/facts.py reads WINDOW_KEY
WORDING, ALLOWING = 'question', 'allow'   # the command of such a plugin that words an order; the one that says whether a call may go (desk.paid)
ONE = '没有发出去：一次只能问用户一单，这句话里带了 {n} 单的记号。一单一单地问。'
GONE = '没有发出去：软件找不到这一单，或者这一单已经办过了，写不出问用户的话。先查它现在的情况；确实没办过的，重新做一单（报价单、发布单），或者把停下来的那一步再跑一次，照它给的那一句再问。'
NOT_HERS = ('这句答复没有算数，问题还在，可以再答。这个问题只能由用户本人答：请用户在小薇窗口或手机上点选。'
            '如果本来就是在那里点的，看有没有另外开着 serve 占着这个项目：没有，就把小薇关掉再打开，重新点一次；有，就不用重开小薇，等那边的活干完、在那边关掉这个项目再回来点（活没干完就关 serve，活会停下，这个问题也会一起收走，只能让成员重新问）。如果是在命令行里用，请用户自己在终端里敲答复，AI 敲的不算。')
OURS = '（卡上的字是软件照这一单写的，你另外写的话用户看不到；要说明什么，另用 tell owner 说。）'


def spend_key(window=None, own=None):
    """What marks the user's yes to spending and to publishing (events.marked). It is in the memory of the software's own processes alone, never in a
    file, and no other key gives it away: made from the window's, which cannot be got back from it. The one the answers about recordings are signed
    with (standing.py) has nothing to do with it. '' when this process was handed none (a command line of its own)."""
    window, own = facts.WINDOW_KEY if window is None else window, SPEND_KEY if own is None else own
    if not window:
        return own
    derived = hmac.new(window.encode('utf-8'), b'creator-spend-1', hashlib.sha256).hexdigest()
    return own if own.endswith(':' + derived) else derived


def take(key, mark, was=0, now=1):
    """Ask the holder of this key to advance one answer, or just check it (now == was). Only a signed yes lets anything out."""
    port, sep, secret = key.partition(':')
    if not sep:   # a desk on its own, with no parent sharing its key across processes
        return True
    body = secrets.token_bytes(16) + hashlib.sha256(mark.encode()).digest() + struct.pack('>QQ', was, now)
    sign = lambda kind: hmac.digest(secret.encode(), kind + body, 'sha256')
    with socket.create_connection(('127.0.0.1', int(port)), timeout=2) as link:
        link.sendall(body + sign(b'take'))
        with link.makefile('rb') as reader:
            reply = reader.read(32)
    if hmac.compare_digest(reply, sign(b'used')):
        return False
    if not hmac.compare_digest(reply, sign(b'ok')):
        raise OSError('没有收到用掉记录的回执')
    return True


def proof(nonce, said):
    """Who brought the user's words is told at the door they came in by, never from the words or from what they answer: the one place for it, for
    spending, publishing and sending recordings alike. A door where only the user speaks (the window, old and new, the phone, the task board, the
    user's own command line) starts core with CREATOR_USERS_OWN=1 beside the key in its memory (shell/interface_bridge.py core_env,
    headless/engine.py users=True); one for other programs leaves it out, and one that cannot tell is taken for theirs. project.hand puts this
    proof on the request, the desk checks it. Whatever keeps the user's words marks them with Desk.users_key(): events.append_answer(work, row,
    self.users_key()) is '' for another's words, which are kept and buy, publish and send nothing."""
    return events.signed(spend_key(), nonce, said) if USERS_OWN and spend_key() else ''


def checks(spec):
    """Is this a plugin that acts on the user's own yes, so it is handed the key (ctx['spend_key'], its waiter's CREATOR_SPEND_KEY)?"""
    return bool(spec.get('order_mark') or spec.get('only_user'))


def worded(work, text, key=''):
    """(the question, its answers to click, whether they are a confirmation's) of the order a member's question names; None when it names none."""
    found = {(path.parent.name, m[1]) for path in model_kit.PLUGINS.glob('*/plugin.json') if isinstance(rule := events.meta(path).get('order_mark'), str) for m in re.finditer(rule, text)}
    if len(found) > 1:
        raise model_kit.Bad(ONE.format(n=len(found)))
    for name, number in found:
        try:
            said, code = model_kit.run_plugin(name, [WORDING, number], dict(work=str(work), spend_key=key, emit=lambda *a, **k: None))
            given = json.loads(said) if code == 0 else {}
            if isinstance(given.get('text'), str) and given['text'].strip():
                return given['text'], given.get('choices') or [], given.get('confirm') is True
        except Exception:   # noqa: BLE001  a plugin gone wrong words nothing, and nothing is asked in its place
            pass
        raise model_kit.Bad(GONE)
    return None


def whose(text):
    """Who may answer this question of a member's: 'money' and 'user' only the user in person, '' anyone who passes the user's words on. The one place
    that tells, for whatever lets another AI program in (project.state says it with the question: `money`, `only_user`). A plugin adds its own
    questions in plugin.json: with `only_user` (a pattern) each it matches is 'user', with `order_mark` each other about an order of its is 'money'."""
    rules = [events.meta(path) for path in model_kit.PLUGINS.glob('*/plugin.json')]
    return next((kind for kind, field in (('user', 'only_user'), ('money', 'order_mark')) for rule in rules if isinstance(rule.get(field), str) and re.search(rule[field], text)), '')


def card(m):
    """What a question's card shows beside its words: the buttons and the line above them only as the words themselves have them (desk.serve writes
    both). The record lies in the project, where anything can write, and a click is kept as an answer to the words, so nothing else is shown."""
    given = m['card'] if isinstance(m.get('card'), dict) else {}
    choices, lead = given.get('choices') or [], given.get('lead')
    numbered = ''.join(f'\n{i}. {c}' for i, c in enumerate(choices, 1)) if isinstance(choices, list) else None
    same = numbered is not None and (m['text'].endswith(numbered) if lead is None else str(lead).rstrip() + numbered == m['text'].rstrip())
    return {k: v for k, v in given.items() if k == 'confirm' or same and k in ('choices', 'lead')}
