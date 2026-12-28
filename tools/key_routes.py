"""The AI programs run on an API key the user gave this software: OpenCode, DeepSeek Harness (dsh), MiniMax Code, CodeBuddy Code.

Each is the program's own driver (core/bases) with one difference: before every turn the route (vendor, address, model) is looked up in
the user's route store (shell/routes_store.py), the key is read from the Windows credential vault, and it goes into that turn's process
environment only. Nothing is written into the program's own settings, its key store or a file; the key leaves with the process. A
seat names its model as "<route id>/<model>", as the Claude Code one (tools/routes_runtime.py) does.
"""
from copy import copy
import hashlib
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from core.bases.base import Stop, plainly
from core.bases.codebuddy import CodeBuddy
from core.bases.dsh import NAMED, Dsh
from core.bases.mcode import Mcode
from core.bases.opencode import OpenCode
from shell.routes_store import RouteStore
from tools.routes_loader import asked_by, model_info, near, said_to, thinking_of

KEY = 'CREATOR_ROUTE_KEY'   # the variable a program that names its key by variable (dsh, a custom OpenCode line) reads it from
ONCE_WITHOUT = '刚才那句话 AI 服务没有正常回复，软件已改成不请它先思考，自动重发了一遍。话没有丢，不用你操作。'
# What a turn without thinking would not mend: the balance, a limit, the key, the line. Read in what the program itself says went wrong; dsh's own name
# for it, TRANSPORT, is no sign of the line: an answer with an error inside or with nothing in it goes by that name as well (0.2.1).
CAUSE = re.compile(r'\b(?:401|402|429)\b|RATE_LIMIT|unauthori|not logged in|未登录|api.?key|密钥|令牌|rate.?limit|too many requests|限流|频繁|quota|usage.?(?:limit|cap|exceed)|资源包|限额'
                   r'|balance|credits|余额|额度|欠费|充值|\bnetwork\b|网络|unable to connect|connection|socket|fetch failed|ECONN|ENOTFOUND|timed? ?out', re.I)
# What says that it is the thinking: the vendor's words for it, dsh's name for a level it does not take, and the programs' own for an answer that never
# came (dsh 0.2.1, OpenCode 2.6.7). Words that say neither this nor CAUSE may be anything, a bill among them: nothing more is sent for their sake.
ABOUT = re.compile(NAMED.pattern + '|without finish_reason|empty-response|output-limit', re.I)
# The desk goes on in a new conversation by itself at the English words (core/desk/job.py STREAMY), what was said and done told anew.
AFRESH = 'AI 服务可能不收这个对话里以前的思考内容。软件试过不请它先思考再发一次，还是不行，要换一个新对话才能接着做。（stream broken）'   # 英文两个词要留着，放在最后
# A program that goes round in circles on a key costs the user by the round: OpenCode 1.19.3 took over a thousand empty steps in two minutes, CodeBuddy
# 2.191.3 asked 774 times in four, where an answer was thinking alone or ended in no way they know. So many rounds in a row with no tool used stop it.
ROUNDS, THOUGHTS = 6, 3
CIRCLES = '{title} 连着好几轮没有说话，也没有动手，软件已把它停下，免得一直花额度。再说一句试试，还不行就换一个模型。'
ANSWERED = re.compile(r'"output_tokens": ?[1-9]|"type": ?"(?:thinking|tool_use)"')   # in a line of CodeBuddy's: its vendor has answered something
GONE = '请先在引导里接好这家，再选这位成员的模型。'
# a relay that switched OpenAI's chat completions off says on every turn that only its Responses address (/v1/responses) is
# open, so the same turn sent again only fails again. A custom row is moved to Responses and sent again; one that cannot move (another program
# would run it) is not tried again and the user is told where to change it; a vendor's own line, which has no interface type to change, is
# told it cannot be used this way. SWITCHED is said beside the turn, never in its detail: it has 订阅 in it, which
# core/desk/job.py's LOGGED_OUT takes for a lost login (a turn then never sent again).
# Moved only when the vendor's words point this turn to Responses: its name after a pointer
# ("requires", 改用, 仅支持; a plain "use" only with "please", "instead" or 请 in the words), not refused around it in the same clause
# ("not allowed to use", 不要改用, "... has been disabled"), and nothing about a parameter or a tool: "reasoning.effort is only supported in
# Responses API" asks for that setting, not for the whole row. Words that are no pointer change nothing; the move itself waits for an answer.
NAME = r'(?:(?:/?v1)?/responses\b|(?-i:Responses)(?:\s*(?:api|endpoint|接口))?(?![a-z])|responses\s*(?:api|endpoint|接口))'
POINTED = re.compile(r'(?:(?P<weak>\buse\b|\busing\b|使用|走)|\brequire[sd]?\b|\bswitch(?:ed)?\s+to\b|\bmigrate\s+to\b|\bmove\s+to\b'
                     r'|\bonly\s+supports?\b|\b(?:is\s+)?only\s+(?:supported|available|works?)\s+(?:in|on|via|with|through)\b'
                     r'|改用|切换(?:到|至|成)?|仅支持|只支持|只能(?:用|使用|走)?|必须(?:用|使用))'
                     r'(?:(?!chat)[^.。;；,，!?！？\n]){0,30}?' + NAME, re.I)
PLEASE = re.compile(r'\bplease\b|\binstead\b|请|改用', re.I)
ABOUT_A_PART = re.compile(r'\b(?:param(?:eter)?s?|tools?|features?|fields?|arguments?)\b|参数|工具|功能|字段', re.I)
CLAUSE = re.compile(r'[.。;；,，!?！？\n]')
# ... and the words are about the whole row (e.g. "reasoning.effort is only supported in Responses API" limits one setting, and both
# ways may answer): chat refused in so many words, or the pointer said of the model or the relay, or said to the caller with nothing before it.
CHAT = r'(?:(?:/?v1)?/chat/completions|chat\s*completions?|chat\s*(?:api|接口)|该接口|此接口|this\s+endpoint)'
OFF = r'(?:not\s+support|unsupported|disabled|switched\s+off|turned\s+off|deprecated|no\s+longer|not\s+available|停用|不支持|关闭|不可用)'
CHAT_OFF = re.compile(CHAT + r'[^。；;，,\n]{0,40}?' + OFF + '|' + OFF + r'[^。；;，,\n]{0,40}?' + CHAT, re.I)
WHOLE = re.compile(r'\bmodels?\b|模型|\bthis\s+(?:site|relay|server|endpoint|api)\b|本站|该站|此站|中转站', re.I)
SENTENCE = re.compile(r'[.!?;](?=\s|$)|[。；！？，,\n]')
REFUSED_BEFORE = re.compile(r"\bnot\b|n't\b|\bunable\b|\bcannot\b|\bno\s+access\b|不要|不能|无法|禁止|勿|不可|无权|不支持|不允许", re.I)
REFUSED_AFTER = re.compile(r'\bnot\s+(?:be\s+)?(?:supported|enabled|allowed|available|permitted|accessible)\b|\bunsupported\b|\bdisabled\b'
                           r'|\bunavailable\b|\bno\s+longer\b|\bforbidden\b|\bdenied\b|不支持|不可用|停用|未开放|已关闭|禁止|无法使用', re.I)


def asks_for_responses(text):
    """Do the vendor's words, at work, send this turn to Responses?"""
    text = str(text or '')
    if ABOUT_A_PART.search(text):
        return False
    text = text.split('原话：', 1)[-1]   # the vendor's own words (core/bases/opencode.py explain())
    refused = CHAT_OFF.search(text)
    for found in POINTED.finditer(text):
        subject = re.sub(r'(?:please|kindly|请)\s*$', '', SENTENCE.split(text[:found.start()])[-1], flags=re.I)
        if not (refused or WHOLE.search(subject) or not subject.strip()):
            continue   # said of something else: a setting, a tool, an account
        before = re.split(r'please|请|supported', CLAUSE.split(text[:found.start()])[-1], flags=re.I)[-1][-24:]
        after = re.split(r'chat|please|请', CLAUSE.split(text[found.end():])[0], flags=re.I)[0][:40]
        if (not found.group('weak') or PLEASE.search(text)) and not REFUSED_BEFORE.search(before) and not REFUSED_AFTER.search(after):
            return True
    return False


FAILED = {}   # (route, address, model) -> when Responses was last tried there and did not answer: not asked again on the turn's retries
AGAIN = 600
SWITCHED = '服务商只支持 OpenAI Responses 接口，已自动把这条订阅改成这种接口并重发。'
NEED_RESPONSES = '当前服务商只支持 Responses 接口，请到「设置 → 订阅接入」把这条订阅的接口类型改成「OpenAI Responses」。'
NO_RESPONSES = '这家服务商只支持 Responses 接口，暂时用不了，建议换支持 OpenAI 兼容接口的服务商，或请对方打开 /v1/chat/completions。'


def stops_the_desk(detail):
    """Does the desk take these words for a lost login, and stop there?"""
    from core.desk.job import LOGGED_OUT
    return LOGGED_OUT.search(detail or '')


class KeyRoute:
    channel = ''   # the program's name in a preset's channels and in the route store
    mends = False   # is a turn that asked for thinking and was turned down before any work sent once more without it (once_more)
    bare = False   # set for that second one: this line is asked to the letter as 0.1.19 asked it, not a word about thinking
    shy = 0   # how often it went wrong after work, or for a reason nobody can tell: not sent again here, but as the desk goes on with these same words, no thinking is asked for
    did = False   # has anything been said or done yet for this piece of work: its conversation is then never left for a new one, where it might all be done again
    plain = False   # is this one asked with the old thinking in its conversation handed back as plain words (DshKey.relayed)
    says_words = False   # can it be told to put a vendor's own word for thinking into its requests (asked_by)

    def __init__(self, store=None):
        super().__init__()
        self.store, self.link, self.secret, self.expected = store, None, None, None   # link: the route this turn runs on

    def _store(self):
        if self.store is None:
            self.store = RouteStore()
        return self.store

    def resolve_route(self, selector):
        try:
            return self._store().resolve(self.channel, selector)
        except (OSError, ValueError) as error:
            raise Stop(str(error) if isinstance(error, ValueError) else '接入设置或存的 API Key 读不出来。') from None

    def preset(self):
        return self._store().presets.get((self.link or {}).get('preset_id')) or {}

    def line(self):
        """This route's channel as the preset describes it."""
        return (self.link or {}).get('channel') or {}

    def address(self):
        return self.link['endpoint']

    @staticmethod
    def binding(route):
        return hashlib.sha256(json.dumps([route[k] for k in ('id', 'preset_id', 'endpoint')]).encode('utf-8')).hexdigest()

    def line_of(self, model):
        try:
            return self.binding(self.resolve_route(model))
        except Stop:
            return 'unavailable'

    def session_key(self, model):
        try:
            self.expected = self.binding(self.resolve_route(model))
        except Stop:
            self.expected = 'unavailable'
        return self.expected

    def preflight(self, model):
        """The route as the store has it now, and its key; nothing starts without both. A route changed since the seat's conversation
        began asks for a new word rather than going on with another vendor."""
        self.link = self.resolve_route(model)
        if self.expected is not None and self.binding(self.link) != self.expected:
            raise Stop('接入设置刚刚改过，请重新发消息。')
        try:
            self.secret = self._store().vault.read(self.link['slot'])
        except (OSError, ValueError):
            raise Stop('存的 API Key 读不出来。') from None
        if not self.secret:
            raise Stop('还没有存 API Key。' + GONE)

    def env(self, *argv):   # dsh's env takes what it starts (Dsh.ask passes it); the other programs' take nothing
        out = {**super().env(*argv), **(self.key_env() if self.secret else {})}
        host = urlsplit(self.address()).hostname if self.link else None
        if host and near(host):   # a relay at home: never through a proxy set for the internet, whichever program asks it
            out['NO_PROXY'] = out['no_proxy'] = ','.join(filter(None, [os.environ.get('NO_PROXY') or os.environ.get('no_proxy'), host]))
        return out

    def key_env(self):
        return {}

    def hide(self, text):
        key = self.secret
        if not key or not isinstance(text, str):
            return text
        for form in {key, json.dumps(key)[1:-1]}:
            text = text.replace(form, '***')
        return text

    def parse(self, line):   # a program that repeats its key in its output never gets it on screen or into the record
        return super().parse(self.hide(line))

    def turn(self, *args, **kwargs):
        if os.environ.get('CREATOR_FAKE_ONLY') == '1':
            self.secret = None
            return dict(session=args[1] if len(args) > 1 else None, verdict='blocked', detail='当前只运行离线测试。', reply='')
        try:
            result = self.once_more(super().turn, *args, **kwargs) if self.mends else super().turn(*args, **kwargs)
            if result.get('verdict') == 'quota' and not result.get('resets_at'):   # its program did not say when: the plan's own page may
                result['resets_at'] = self.back()
            result['detail'] = self.hide(result.get('detail') or '')   # while the key is still known (its stderr comes into the detail unread)
        finally:
            self.secret = None
        self.relearn(result, args[4] if len(args) > 4 else kwargs.get('emit'))
        return result

    def once_more(self, run, prompt, session, model, work, emit, limit_s, *rest, **kw):
        """One turn. Asked for thinking and over before a word or a tool, for its thinking's sake (ABOUT, or not a word of what went wrong): at once the same
        words again without it, once, and the user is told. Over after work, or for a reason nobody can tell: not sent again here, but the desk's own going
        on asks without (shy), as often as it ever did; at once only where the desk would not go on. Never where the line only broke off (over): the words may have
        been taken. Nothing is kept here for the user's next words: the desk is told what got it through (unthinking) and whether the
        thinking was said to be why (named), and asks so from then on (known)."""
        told = []
        hear = lambda kind, **f: (told.append((kind, str(f.get('text') or '').strip())), emit(kind, **f))[1]   # noqa: E731

        def ask(bare, limit, plain=False, say=True):
            told.clear()
            self.bare, self.plain = bare, plain and self.relayed(self.selector())
            bare and say and emit('condition', text=ONCE_WITHOUT, live=True)
            try:
                result = run(prompt, session, model, work, hear, limit, *rest, **kw)
            finally:
                self.bare = self.plain = False
            wrong = self.wrong()
            # over with nothing said, nor what went wrong (OpenCode at its output limit): sent again below, so it counts as one that nobody gave a reason for
            if failed(result) and (said(result) or not wrong.strip() and not over(result) if result['verdict'] == 'channel' else not self.worked(told)) and not re.search(r'\b5\d\d\b', wrong) and (not bare or ABOUT.search(wrong)):
                self.blamed = max(self.blamed, 1 + bool(result['verdict'] in ('channel', 'quota') and NAMED.search(wrong)))
            if bare and self.blamed and result['verdict'] == 'ok':
                result.update(unthinking=1 + bool(plain), named=self.blamed > 1)
                self.known = True
            return result

        def failed(result):   # what a program takes for a used-up plan is one, unless it is the thinking that is named
            wrong = self.wrong()
            return result['verdict'] in ('channel', 'cut', 'empty', *['quota'] * bool(ABOUT.search(wrong))) and not CAUSE.search(wrong)

        def said(result):   # did the other side plainly say no, or that it failed? An answer closed with nothing in it and no reason given is one (Dsh.told_why)
            return result.get('cause') or 'without finish_reason' in self.wrong() or self.told_why() or plainly(self.wrong(), ABOUT)

        def over(result):   # it did something, or may have: the line broke off, and nobody knows what it had taken by then
            return bool(self.worked(told) or result.get('delivery') == 'unknown' or result['verdict'] == 'channel' and self.wrong().strip() and not said(result))
        shy = self.shy
        first, stop = ask(bool(shy), limit_s, shy > 1, not self.known), kw.get('stop')
        self.did = self.did or over(first)
        if not self.link or not self.minds() or not failed(first) or stop and stop():
            return first
        sure = not self.wrong().strip() or ABOUT.search(self.wrong())
        if over(first) or not sure and shy < 2 and first['verdict'] == 'channel' and not stops_the_desk(first['detail']):
            self.shy = shy + 1
            return first
        second = first if shy else ask(True, limit_s - (first.get('worked') or 0))
        spent = 0 if shy else second.get('worked') or 0
        self.did, self.shy = self.did or over(second), max(shy, 1)
        if session and shy < 2 and self.relayed(self.selector()) and failed(second) and not over(second) and ABOUT.search(self.wrong()):
            second = ask(True, limit_s - (first.get('worked') or 0) - spent, True, self.known)   # the old thinking itself is not taken: the conversation is kept, with it as words
            spent, self.did, self.shy = spent + (second.get('worked') or 0), self.did or over(second), 2
        if not failed(second) or over(second):
            return dict(second, worked=(first.get('worked') or 0) + spent)
        out = dict(first, session=second.get('session'), worked=(first.get('worked') or 0) + spent)   # no better without: the first answer is the one to tell
        if session and not self.did and not re.search(r'\b5\d\d\b', self.wrong()):   # an old conversation may hold thinking its vendor does not take
            out.update(session=None, detail=f"{out.get('detail') or ''} {AFRESH}")
        return out

    def relayed(self, model):
        """Is this one a relay that may send thinking and yet take none back in its conversation (DshKey)?"""
        return False

    def worked(self, told):
        """Did this turn say or do anything? What a program says of its own failure as if it were its answer (CodeBuddy) is not a word said."""
        t, wrong = getattr(self, 't', {}), self.wrong()
        return any(kind == 'tool' or kind == 'say' and text and text not in wrong for kind, text in told) or t.get('reason') == 'tool-calls'

    def wrong(self):
        """What the program or the vendor said went wrong, its number with it."""
        return ''

    def relearn(self, result, emit=None):
        """A relay that takes only Responses: a custom row moved to it when it stays on the same program, the turn then sent again
        as for a lost connection (core/desk/job.py); else `tell`, what the user has to do, and the turn is not sent again."""
        if result.get('verdict') != 'channel' or self.line().get('protocol') != 'openai-chat' or not asks_for_responses(result['detail']):
            return
        custom = (self.link or {}).get('preset_id') == 'custom'
        mark = tuple(self.link[k] for k in ('id', 'endpoint', 'model'))
        if custom and time.monotonic() - FAILED.get(mark, -AGAIN) < AGAIN:
            return   # tried a moment ago and not answered: the turn is told as it was
        try:
            same = custom and self._store().relearn(self.link['id'], 'openai-responses', self.link['endpoint'])
        except (OSError, ValueError):
            same = None   # the store could not be read or written right now: nothing to tell the user to change
        if same is None:
            FAILED[mark] = time.monotonic()
        if same and emit:
            emit('condition', text=SWITCHED, live=True)
        elif same is False:   # None: not answered on Responses, or the row changed; the row stays, the turn is told as it was
            result['tell'] = NEED_RESPONSES if custom else NO_RESPONSES

    def back(self):
        """When the used-up plan this route runs on is back (seconds since 1970), asked of its vendor for free; None when it cannot say."""
        from tools import key_check
        link = self.link or {}
        look = key_check.LEFT.get(link.get('preset_id'))
        if look and not self._store().at_vendor(link.get('preset_id'), self.channel, link.get('endpoint')):
            return None   # a vendor's row at an address of the user's: that key is never asked of the vendor
        try:
            left = look(self.secret) if look and self.secret else None
        except Exception:   # noqa: BLE001  a quota stop is told as it is, never turned into another failure
            return None
        return left[1] if left and left[0] else None

    def keyed(self):
        try:
            return [r for r in self._store().list() if r['harness'] == self.channel and r['enabled'] and r['has_key']]
        except (OSError, ValueError):
            return []

    def usable(self):
        if os.environ.get('CREATOR_FAKE_ONLY') == '1':
            return False, '当前只运行离线测试。'
        state = super().usable()
        if state[0] is False:
            return state
        return (True, '用你接好的 API Key，第一次干活时才知道额度够不够。') if self.keyed() else (False, '还没有接好 API Key。')   # a key kept, on: connected (the home card counts only true)

    def models(self):
        return [dict(id=row['selector'], title=f"{row['name']} · {row['model']}") for row in self.keyed()]

    def model_capabilities(self, model):
        try:
            route = self.resolve_route(model)
        except Stop:
            return None
        return model_info(route['model'], preset=self._store().presets.get(route['preset_id']))['caps']

    def sees_images(self, model):
        return (self.model_capabilities(model) or {}).get('image')

    def declared(self, model):
        """What the vendor's preset says of this model's thinking (routes_loader.thinking_said); None for one it does not name, and where the user
        changed the preset's address for one of their own. A seat names its
        route (<route id>/<model>); the program's own spelling of a model, as argv hands it on, is the one the turn at work runs on."""
        if self.bare:
            return None
        try:
            link = self.resolve_route(model)
        except Stop:
            link = self.link
        return thinking_of(link['model'], self._store().presets.get(link['preset_id'])) if link and self._store().at_vendor(link['preset_id'], self.channel, link['endpoint']) else None

    def thinks(self, model):
        """None for a line the user typed in: whether it thinks is its vendor's to say, unless the software knows the word for it."""
        said = self.declared(model)
        if said is not None:
            return said is not False
        try:
            link = self.resolve_route(model)
        except Stop:
            link = self.link
        chat = link and (link.get('channel') or {}).get('protocol') == 'openai-chat'
        return True if chat and self.says_words and asked_by(link['endpoint'], link['model']) else None

    def efforts(self, model):
        return list((self.declared(model) or {}).get('levels', ()))

    def effort_default(self, model):
        return (self.declared(model) or {}).get('default') or None

    def asked_on(self):
        """The word that asks for thinking where it must be said and there is no level to name, else '': where the vendor gives none unless asked. Never
        on a relay of the user's own, whichever way it speaks: one that does not take the word turns every request down, and no turn gets done."""
        said = self.declared(self.selector())
        if said is None or self.bare:
            return '' if self.bare else asked_by(self.address(), self.link['model']) if self.line().get('protocol') == 'openai-chat' else ''
        return 'thinking' if said_to(said, self.channel) else ''

    def minds(self):
        """Is anything about thinking said on this line at all? Where not, its turn is put together as if the software knew nothing of thinking."""
        return bool(self.asked_on() or self.efforts(self.selector()))

    def thinking_by(self, model):   # Base.thinking_by, asked of this route as a turn on it would be
        turn = copy(self)
        turn.link = self.resolve_route(model)
        said = turn.declared(model)
        if isinstance(said_to(said, self.channel), dict):   # asked for as its vendor writes, never tried with a key: the card says that it cannot tell
            return 'asked'
        return 'us' if turn.minds() else 'vendor' if said and not said.get('say') else 'route'

    def selector(self):
        return f"{self.link['id']}/{self.link['model']}"

    def conditions(self, work=None):
        return ['每轮开工前会查这家接好没有、API Key 存了没有。API Key 只交给这一轮的程序，不写进它自己的设置。', *super().conditions(work)]


class DshKey(KeyRoute, Dsh):
    """dsh on a key: a patch that defines this one line (the key named by variable only) and picks its model."""
    name, title, channel = 'dsh_key', 'DeepSeek Harness（用 API Key）', 'dsh'
    mends = says_words = True
    fix = '装好 DeepSeek Harness，再在引导里填 API Key'
    APIS = {'openai-chat': 'openai-completions', 'anthropic': 'anthropic-messages'}

    def provider(self):
        return self.line().get('provider') or f"creator-{self.link['preset_id']}"

    def argv(self, prompt, session, model):
        return super().argv(prompt, session, f"{self.provider()}/{self.link['model']}" + '@high' * (bool(self.asked_on()) and not self.efforts(self.selector())))

    def effort_for(self, model):   # the @high argv adds stands: this line is written here, so what it takes is known (Dsh.effort_for goes by dsh's own list)
        if self.effort == 'off' and self.moved(model):   # kept by an older version
            return 'off'
        return 'high' if model.endswith('@high') and self.asked_on() and not self.efforts(self.selector()) else super().effort_for(model)

    def efforts(self, model):   # a DeepSeek row the user moved to an address of theirs: one picked is handed on there too, as 0.1.19 did, and nothing else is said
        return super().efforts(model) or list(self.EFFORTS['deepseek'] if self.moved(model) else ())

    def moved(self, model):
        try:
            link = self.link or self.resolve_route(model)
        except Stop:
            return False
        return not self.bare and (link.get('channel') or {}).get('provider') == 'deepseek' and not self._store().at_vendor(link['preset_id'], self.channel, link['endpoint'])

    def opened(self, model):
        """Is this a relay for DeepSeek (relayed) with no level picked and not switched off? There alone a relay is asked to think, in DeepSeek's own words:
        told nothing, dsh writes thinking off on a line named deepseek, whatever its address (0.2.1), and the user is left without it unawares. A relay
        that does not take the words turns the turn down, and it goes again as 0.1.19 asked it (once_more)."""
        return not self.bare and self.relayed(model) and self.effort not in ('off', *self.efforts(model))

    def relayed(self, model):   # a DeepSeek model at an address the user typed in
        try:
            link = self.link or self.resolve_route(model)
        except Stop:
            return False
        return (link.get('channel') or {}).get('protocol') == 'openai-chat' and model_info(link['model'])['family'] == 'deepseek' \
            and not self._store().at_vendor(link['preset_id'], self.channel, link['endpoint'])

    def asked_on(self):
        return super().asked_on() or 'thinking' * self.opened(self.selector())

    def effort_default(self, model):
        return super().effort_default(model) or ('high' if self.opened(model) else None)

    def thinking_by(self, model):   # what a relay makes of it is not known here
        return 'asked' if self.opened(model) else super().thinking_by(model)

    def minds(self):
        return self.opened(self.selector()) or not self.moved(self.selector()) and super().minds()

    def worked(self, told):   # a second step, or a first one with no word of how it ended (the program gone): what was done may not have been told
        return super().worked(told) or self.t['steps'] > 1 or self.t['steps'] and self.t['ended'] is None

    def wrong(self):
        error = (self.t['ended'] or {}).get('error')
        return f"{error.get('code')} {error.get('message')}" if isinstance(error, dict) else str(error or self.t['error'] or '')

    def route(self, provider):   # Dsh.route: the line its headless profile lacks is this one, written here
        return self.line_patch() if self.link and provider == self.provider() else None

    def line_patch(self):
        model = self.link['model']
        entry = dict(id=model, input=['text', 'image'] if (self.model_capabilities(self.selector()) or {}).get('image') else ['text'])
        line = dict(apiKeyEnv=KEY, baseURL=self.address(), models=[entry], **self.line().get('extra', {}))
        levels = self.efforts(self.selector()) if self.minds() else []
        if not self.minds() and 'compat' in line:   # the word for a level belongs to the vendor's own address
            line['compat'] = {k: v for k, v in line['compat'].items() if k != 'supportsReasoningEffort'}
        if levels or self.asked_on():   # its levels declared with no "off" among them: dsh then has no way to write thinking off into the request
            entry['reasoningEfforts'] = {lv: lv for lv in levels or ['high']}
            if self.line().get('protocol') == 'anthropic':
                line['compat'] = dict(line.get('compat') or {}, forceAdaptiveThinking=True)
            elif not levels:   # thinking: enabled (or enable_thinking: true), and no level its vendor does not take
                line['compat'] = dict(line.get('compat') or {}, thinkingFormat='qwen' if self.asked_on() == 'enable_thinking' else 'deepseek', supportsReasoningEffort=False)
                if self.opened(self.selector()):
                    # As dsh has it on its own deepseek line: the level named, every answer handed back with its thinking, or with an empty one, and the system's words
                    # sent as "system". Of a line it does not know that thinks, it would make them "developer", which DeepSeek turns down without a word of thinking.
                    line['compat'].update(supportsReasoningEffort=True, requiresReasoningContentOnAssistantMessages=True, supportsDeveloperRole=False)
        if self.plain:
            line['compat'] = dict(line.get('compat') or {}, requiresThinkingAsText=True, requiresReasoningContentOnAssistantMessages=False)
        if not self.line().get('provider'):
            line['api'] = self.APIS[self.line()['protocol']]
        path = self.record / 'dsh_key_line.yml'
        path.write_text('- id: llm-pi-ai\n  config:\n    providers:\n      ' + json.dumps(self.provider()) + ': ' + json.dumps(line) + '\n', encoding='utf-8')
        return path

    def key_env(self):
        return {KEY: self.secret}


class OpenCodeKey(KeyRoute, OpenCode):
    """OpenCode on a key: its own provider for this vendor, given the key in its process environment (OPENCODE_AUTH_CONTENT, which
    it reads instead of its key file, and the provider's own variable), the address pinned in OPENCODE_CONFIG_CONTENT."""
    name, title, channel = 'opencode_key', 'OpenCode（用 API Key）', 'opencode'
    mends = says_words = True
    fix = '装好 OpenCode，再在引导里填 API Key'
    # openai-responses: OpenAI's own package, which talks Responses to the address given (tried on OpenCode 1.19.6 against a relay that
    # answers only /v1/responses); the compatible one only ever asks /chat/completions
    NPM = {'openai-chat': '@ai-sdk/openai-compatible', 'anthropic': '@ai-sdk/anthropic', 'openai-responses': '@ai-sdk/openai'}

    def provider(self):
        return self.line().get('provider') or f"creator-{self.link['preset_id']}"

    def address(self):   # the line's own: a custom Anthropic relay's has /v1 for OpenCode's package (routes_store._program_url), the one kept has not
        return self.line().get('base_url') or super().address()

    def argv(self, prompt, session, model):
        return super().argv(prompt, session, f"{self.provider()}/{self.link['model']}" + (f'@{level}' if (level := self.effort_for(self.selector())) else ''))

    def parse(self, line):   # one usage event a step; 2.x goes on twice by itself after an empty answer, and a full conversation is made shorter in one more
        out = super().parse(line)
        for kind in (event['kind'] for event in out):
            self.t['shut'] = self.t.get('shut', 0) + (kind == 'usage')
            self.t['idle'] = 0 if kind == 'tool' else self.t.get('idle', 0) + (kind == 'usage')
        if self.t.get('idle', 0) >= ROUNDS:
            raise Stop(CIRCLES.format(title='OpenCode'), out, verdict='channel')
        return out

    def worked(self, told):   # a step begun and not ended: 1.19.3 tells of a tool only once it is done, so one may have run
        return super().worked(told) or self.t['steps'] > self.t.get('shut', 0) or self.t['reason'] is None and not self.t['error']   # the last: gone without a word

    def wrong(self):
        return f"{self.t['status'] or ''} {self.t['error'] or ''}"

    def told_why(self):   # its number is kept beside its words; where that is no number the words are read alone
        return plainly(self.wrong() if str(self.t['status'] or '').isdigit() else self.t['error'], ABOUT)

    def key_env(self):
        name, line = self.provider(), self.line()
        env = dict(OPENCODE_AUTH_CONTENT=json.dumps({name: dict(type='api', key=self.secret)}), **{KEY: self.secret})
        if 'api_key' in line.get('env', {}):
            env[line['env']['api_key']] = self.secret
        return env

    def env(self):
        out = super().env()
        if self.secret:   # the address and the model added to what the driver gives it (its external tools)
            config = json.loads(out.get('OPENCODE_CONFIG_CONTENT') or '{}')
            config.setdefault('provider', {})[self.provider()] = self.provider_config()
            out['OPENCODE_CONFIG_CONTENT'] = json.dumps(config, ensure_ascii=False)
        return out

    def variants(self, model):   # its levels are the preset's (efforts), written into this turn's settings by mind(): no look at its catalog
        return {}

    def asked_on(self):   # OpenCode 1.x has M3 think by itself: it does whether told to or not, so there is nothing to take back
        return '' if self.line().get('provider') == 'minimax-cn' and not self.alone() else super().asked_on()

    def turn_on(self, plain, picked):   # a line nothing is said on: not what the user's own settings switch off either
        self.forced = {}
        return super().turn_on(plain, picked) if self.untitled() else ''

    def untitled(self):   # on an address the user typed in the one word asked_by knows is all that is added
        return self.minds() and self.declared(self.selector()) is not None

    def thinking_word(self, plain):
        words = said_to(self.declared(self.selector()), self.channel)
        return dict(words) if isinstance(words, dict) else dict(type='adaptive' if self.line()['protocol'] == 'anthropic' else 'enabled')

    def mind(self):
        """The model's thinking as OpenCode is told of it: its levels as variants, and thinking asked for where that must be said."""
        levels, anthropic, word = self.efforts(self.selector()), self.line()['protocol'] == 'anthropic', self.asked_on()
        variants = {lv: dict(effort=lv) if anthropic else dict(reasoningEffort=lv) for lv in levels}
        for level, on in self.forced.get(f"{self.provider()}/{self.link['model']}", {}).get('variants', {}).items():   # what the user's own settings switch off (turn_on)
            variants[level] = {**on, **variants.get(level, {})}
        return dict(**(dict(reasoning=True) if levels or word else {}), **(dict(variants=variants) if variants else {}),
                    **(dict(options=dict(enable_thinking=True) if word == 'enable_thinking' else dict(thinking=self.thinking_word(self.selector()))) if word else {}))

    def provider_config(self):   # a model its catalog does not know is taken as text only unless told it sees pictures
        line, model = self.line(), self.link['model']
        sees = bool((self.model_capabilities(f"{self.link['id']}/{model}") or {}).get('image'))
        given = dict(options=dict(baseURL=self.address()), models={model: dict(**(dict(attachment=True, modalities=dict(input=['text', 'image'], output=['text'])) if sees else {}), **self.mind())})
        if not line.get('provider'):
            given.update(npm=self.NPM[line['protocol']], name=self.preset().get('title', self.provider()))
            given['options']['apiKey'] = '{env:%s}' % KEY
        return given


class McodeKey(KeyRoute, Mcode):
    """MiniMax Code on a key: its data in the software's own folder (MINIMAX_DATA_DIR), never the user's ~/.minimax; the vendor in a
    settings file of this job's record handed over with --config, the key in it only as ${CREATOR_ROUTE_KEY}, read from the process
    environment. `mcode provider add` and `set-minimax-key` would write the key itself into its settings, so they are never used."""
    name, title, channel = 'mcode_key', 'MiniMax Code（用 API Key）', 'mcode'
    effort_how = 'flag'   # its --effort, for a model its settings file declares levels for (tried on 0.6.12 and 0.8.5)
    says_words = True   # a model's compat.thinkingFormat "qwen" is enable_thinking: true in its requests (both of them too)
    # Its own sub-agents (the task tool, features.delegation), web search and built-in agent tools are left out when it starts, so the model
    # never reaches for one: the software cannot see a helper of its own and stops the turn when one shows up. Its shell tool still moves
    # a long command to the background (task_output reads it), which is no helper. The names are those its 0.8.5 settings take (its own
    # data-minimal.yaml does the same).
    AGENT = dict(tools=['read', 'write', 'edit', 'bash', 'grep', 'glob', 'todowrite'], builtinTools=[], skills=[],
                 features=dict(mavis=False, delegation=False, webSearch=False))
    # The rest of its own data-minimal.yaml (the agent settings above alone still leave its global skill list in every system prompt
    # and extra goal tools among the tools; these switches make the system prompt much shorter and drop the unneeded tools). Its skill tool and task_query, task_output,
    # task_stop it adds whatever the settings say; the task tools are how a command it moved to its background is read, which it needs.
    MINIMAL = dict(memory=dict(enabled=False, proactive=False), askUser=dict(enabled=False), skills=dict(external=dict(enabled=False)),
                   skillEvolve=dict(enabled=False), beta=dict(autoMemory=False, skillEvolve=False, skillProposal=False, keepAlive=False,
                                                              threadGoal=False, mcodeTools=False, promptOverride=False, peek=False))
    # Its own fallback for a model on a custom line is 16384 tokens out (0.6.12; its own MiniMax catalog says 128000), and M4's thinking,
    # which no setting turns off, counts against it: a step thinking past it is thrown away and retried from scratch up to three times
    # (a long write can lose many minutes this way and write nothing, each retry taking minutes;
    # steps of a little under 15000 tokens that got through are common). About twice the largest seen, not its 128000: a step
    # that never stops would then cost four times as much before it gives up.
    OUTPUT = 32768
    record = None   # this job's record folder (prepare)
    fix = '装好 MiniMax Code，再在引导里填 MiniMax 的 API Key'
    APIS = {'openai-chat': 'openai-completions', 'anthropic': 'anthropic-messages'}

    def home(self):
        return self._store().folder / '运行' / 'MiniMax Code'

    def settings(self):
        model = self.link['model']
        sees = bool((self.model_capabilities(f"{self.link['id']}/{model}") or {}).get('image'))   # else it hands a picture over as words
        levels, level = self.efforts(self.selector()), self.effort_for(self.selector())   # a model with levels thinks at the one named here; one it is only told "reasons" thinks on a budget
        mind = dict(reasoning=True, thinking=dict(effortOptions=levels, defaultEffort=level)) if levels else dict(reasoning=True) if (word := self.asked_on()) else {}
        if not levels and word == 'enable_thinking':
            mind['compat'] = dict(thinkingFormat='qwen', supportsReasoningEffort=False)
        line = dict(name='creator', kind='custom', enabled=True, api=self.APIS[self.line()['protocol']],
                    options=dict(apiKey='${%s}' % KEY, baseURL=self.address(), authMode='api-key'),
                    models={model: dict(**(dict(modalities=dict(input=['text', 'image']), attachment=True) if sees else {}), limit=dict(output=self.OUTPUT), **mind)})
        path = Path(self.record or self.home()) / 'mcode_settings.yaml'   # JSON is YAML too
        path.write_text(json.dumps(dict(defaultModel=f'custom_provider:creator/{model}', dataContribution=dict(enabled=False),
                                        custom_provider=dict(creator=line), agents=dict(default=dict(self.AGENT, persona=dict(enabled=False))), **self.MINIMAL),
                                   ensure_ascii=False), encoding='utf-8')
        return path

    def argv(self, prompt, session, model):
        args = super().argv(prompt, session, f"custom_provider:creator/{self.link['model']}")
        at, level = args.index('exec') + 1, self.effort_for(self.selector())
        named = ['--effort', level] if level and '--effort' in self.helped.get(self.exe(), '') else []   # flags() asked its help
        return args[:at] + ['--config', str(self.settings()), *named] + args[at:]

    def prepare(self, record):
        self.record = Path(record)

    def key_env(self):
        self.home().mkdir(parents=True, exist_ok=True)
        return {KEY: self.secret, 'MINIMAX_DATA_DIR': str(self.home())}


class CodeBuddyKey(KeyRoute, CodeBuddy):
    """CodeBuddy Code on the user's CodeBuddy API key (CODEBUDDY_API_KEY, the China site), its settings and records in the software's
    own folder (CODEBUDDY_CONFIG_DIR) so the user's own CodeBuddy stays as it is and nothing of theirs is reused."""
    name, title, channel = 'codebuddy_key', 'CodeBuddy Code（用 API Key）', 'codebuddy'
    mends, answered, thoughts = True, False, frozenset()   # thoughts: the answers of thinking alone since the last word or tool (parse)
    effort_how = 'flag'   # its --effort; with none it sends a level of its own for each model (2.191.3 against a stand-in: glm-5.3 medium, deepseek high)
    fix = '装好 CodeBuddy Code，再在引导里填 CodeBuddy 的 API Key'

    def home(self):
        return self._store().folder / '运行' / 'CodeBuddy Code'

    def argv(self, prompt, session, model):
        self.answered, self.thoughts, level = False, set(), self.effort_for(self.selector())
        return super().argv(prompt, session, self.link['model']) + (['--effort', level] if level else [])

    def parse(self, line):   # an answer of thinking alone, counted by its id: said words or a tool start the count anew
        out = super().parse(line)
        self.answered = self.answered or bool(ANSWERED.search(line))
        try:
            body = json.loads(line).get('message')
            kinds = [b['type'] for b in body['content']]
        except (ValueError, AttributeError, TypeError, KeyError):
            return out
        self.thoughts = {*self.thoughts, body.get('id')} if kinds and set(kinds) == {'thinking'} else set()
        if len(self.thoughts) >= THOUGHTS:
            raise Stop(CIRCLES.format(title='CodeBuddy Code'), out, verdict='channel')
        return out

    def worked(self, told):
        """Gone with no word of how it ended, or any answer had at all unless it says itself that it is done: it tells of an answer only as the next one
        begins (2.191.3), so a tool may have run that nobody was told of."""
        return super().worked(told) or self.result is None and not self.error or self.answered and (self.result or {}).get('subtype') != 'success'

    def minds(self):   # no level of its vendor's to name: its thinking is switched on by a setting for the turn (flags)
        return bool(self.flags() or self.effort_for(self.selector()))

    def wrong(self):
        said = self.result or {}   # its own name for a kind only where it is the balance: it files a 403 under auth, whatever the vendor says (2.191.3)
        return ' '.join([self.error or '', *map(str, said.get('errors') or []), *['quota' for i in said.get('errors_info') or [] if isinstance(i, dict) and i.get('category') == 'quota']])

    def elsewhere(self):
        return self.bare or not self._store().at_vendor(self.link['preset_id'], self.channel, self.link['endpoint']) or super().elsewhere()

    def effort_default(self, model):   # none is handed over: its own is the vendor's
        return None

    def effort_now(self, model):
        return super().effort_default(model)

    def thinking_by(self, model):   # its thinking is switched on by a setting for the turn (flags), no word of a level's
        (turn := copy(self)).link = self.resolve_route(model)
        return CodeBuddy.thinking_by(turn, model) if self._store().at_vendor(turn.link['preset_id'], self.channel, turn.link['endpoint']) else 'route'

    def key_env(self):
        self.home().mkdir(parents=True, exist_ok=True)
        env = dict(CODEBUDDY_API_KEY=self.secret, CODEBUDDY_INTERNET_ENVIRONMENT='internal', CODEBUDDY_CONFIG_DIR=str(self.home()),
                   DISABLE_AUTOUPDATER='1', CODEBUDDY_AUTH_TOKEN=None)
        if self.address() != self.line().get('base_url'):   # a stand-in vendor (tests); the real one is the program's own default
            env['CODEBUDDY_BASE_URL'] = self.address()
        return env


ROUTED = (DshKey, OpenCodeKey, McodeKey, CodeBuddyKey)
