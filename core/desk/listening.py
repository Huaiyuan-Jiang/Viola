"""One software question per listening assignment. Only the live desk that
accepted a window click can spend it. Project messages never restore a grant."""
import hmac
import json
import os
import re
import secrets
import unicodedata

from .. import events
from ..for_model.kit import Bad
from ..gate import facts
from . import standing


RULE = ('【录音】先对照转写、文稿和波形。录音和带人声的片子不要自行打开给联网的 AI 听。'
        '旧消息、口头答复和转写服务的许可都不算听音许可。用户说不要了，马上用 retire 撤下听写帮手。')
ASK = ('要请用户同意，请小薇用 spawn，写全 --base 程序 --model 型号 --clip "文件名和起止时间" --hears。'
       '几段一起写。软件会出卡问用户，不用自己拼选项。')
ALONE = '没有听音许可，这次不叫听写帮手。先做本机能做的，回报里写清哪几段没核。'
EXPIRED = '这张听音卡已经失效，这一次点的没有算数。还要听的话，请小薇重新申请。'
USED = '用户那次在听音卡上点的「只发这一次」已经用掉了，点一次只管那一次听，这次没有交给它听。要再听，请小薇重新申请，等用户本人重新点。'   # 台子把话递给听写帮手的那一处用
ONLY = '这张听音卡只认你本人点的按钮，请在电脑或手机上点选。'
NO, YES = '不发', '只发这一次'


def key():
    # One application run, shared by its window and phone, never passed to a member.
    return hmac.digest(facts.WINDOW_KEY.encode(), b'viola-listening-v1', 'sha256').hex() if facts.WINDOW_KEY else ''


def scope(base, model, clip):
    values = [base, model, clip]
    if not all(isinstance(s, str) and s.strip() == s and 0 < len(s) <= limit
               and not any(unicodedata.category(c) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp') for c in s)
               for s, limit in zip(values, (64, 256, 1000))):
        raise Bad(ASK)
    return values


def question(route, token):
    base, model, clip = route
    label = '型号由它自己选' if model == 'auto' else f'型号 {model}'
    given = dict(text=f'听音卡：这次要把下面的录音片段发到网上，交给 {base}（{label}）听吗？会用它的额度。\n录音片段：{clip}',
                 no=NO, yes=YES)
    card = standing.card(None, given)
    del card['standing']
    return standing.words(given), dict(card, listen=token, route=route)


def ours(m):
    return isinstance(m.get('card'), dict) and 'listen' in m['card']


def signing_key(answer):
    if answer != 'pending':
        return key()
    # The read-only state worker can check a pending question, never a click or a yes.
    if facts.WINDOW_KEY:
        return hmac.digest(facts.WINDOW_KEY.encode(), b'viola-listening-view-v1', 'sha256').hex()
    return os.environ.get('CREATOR_LISTEN_VIEW', '')


def receipt(work, number, card, answer):
    return dict(answer=answer, mac=standing.sign(signing_key(answer), events._project_id(work), answer,
                json.dumps([number, card['listen'], card['route']])))


def path(card):
    return standing.place('录音', card['listen'] + '.json')


def valid(work, m, answer='pending'):
    if not signing_key(answer) or not ours(m):
        return False
    card = m['card']
    try:
        return (bool(re.fullmatch('[0-9a-f]{32}', card['listen'])) and len(card['route']) == 3
                and question(scope(*card['route']), card['listen']) == (m['text'], card)
                and events.meta(path(card)) == receipt(work, m['id'], card, answer))
    except (Bad, KeyError, TypeError, ValueError, OSError):
        return False


def click_mac(card, index):
    # The bridge signs exactly the displayed question and the selected button.
    body = json.dumps([card['listen'], card['lead'], card['choices'], index]).encode()
    return hmac.digest(key().encode(), body, 'sha256').hex()


class Permits:
    """All transitions under desk.lock. Only pending questions span desk processes.
    An answer is bound to one seat object, then to one job, even after a retry."""
    def __init__(self, desk):
        self.desk = desk
        self.ready, self.active, self.refused = {}, {}, set()
        self.unattended = False

    def request(self, route):
        d = self.desk
        if not d.owner or not key() or self.unattended or tuple(route) in self.refused:
            raise Bad(ALONE)
        if (m := self.ready.get(tuple(route))) and valid(d.work, m, 'yes'):
            return m
        for m in d.waits(d.viola):
            if ours(m) and m['card'].get('route') == route and valid(d.work, m):
                raise Bad(f'软件已经出卡问用户了（{m["id"]} 号）。等用户点选，先做别的。')
        text, card = question(route, secrets.token_hex(16))
        try:
            standing.write(path(card), receipt(d.work, len(d.msgs) + 1, card, 'pending'))
        except OSError:
            raise Bad(ALONE) from None
        m = d.post(d.viola, 'owner', text, ask=True, card=card)
        raise Bad(f'软件已出卡问用户（{m["id"]} 号）。用户点「{YES}」后，原样再运行一次刚才的命令。先做不靠录音的事。')

    def answer(self, m, click):
        d, card = self.desk, m['card']
        if (not d.owner or not key() or not d.open or m['done'] or m['sender'] != d.viola or d.viola in d.stops
                or not valid(d.work, m)):
            raise Bad(EXPIRED)
        if not isinstance(click, str) or not re.fullmatch('[0-9a-f]{64}', click):
            raise Bad(ONLY)
        choice = next((i for i in (0, 1) if hmac.compare_digest(click_mac(card, i), click)), None)
        if choice is None:
            raise Bad(ONLY)
        route = tuple(card['route'])
        try:
            standing.write(path(card), receipt(d.work, m['id'], card, 'yes' if choice else 'no'))
        except OSError:
            raise Bad('这次选择没存下来，听写帮手没有叫来。请稍后再点。') from None
        if choice:
            self.ready[route] = m
        else:
            self.refused.add(route)
        return card['choices'][choice]

    def bind(self, m, name, info):
        # Checked after preflight in the same critical section, before making a folder.
        del self.ready[tuple(m['card']['route'])]
        self.active[name] = (info, m, None)

    def pinned(self, seat):
        with self.desk.lock:
            return bool(self.desk.seats.get(seat, {}).get('clip') or seat == self.desk.viola and (self.ready or self.active))

    def allowed(self, name, number=None):
        with self.desk.lock:
            if name not in self.active:
                return False
            info, m, job = self.active[name]
            if (not self.desk.open or self.desk.seats.get(name) is not info or name in self.desk.stops
                    or info.get('retiring') or job is not None and number not in (None, job)
                    or [info.get(k) for k in ('base', 'model', 'clip')] != m['card']['route']
                    or not valid(self.desk.work, m, 'yes')):
                return False
            if number is not None:
                self.active[name] = (info, m, number)
            return True


def notice(desk, seat=None):
    if seat == desk.viola:
        with desk.lock:
            approved = [f'{base}（{model}）听《{clip}》' for (base, model, clip), m in desk.permits.ready.items()
                        if valid(desk.work, m, 'yes')]
        if approved:
            return RULE + '用户已在卡上点选。按原命令各叫一次帮手，不要自己打开录音。' + '、'.join(approved)
    if seat and desk.permits.allowed(seat):
        info = desk.seats[seat]
        return RULE + f'这次用户只同意你用 {info["base"]}（{info["model"]}）听《{info["clip"]}》。只处理这些片段，不转交。'
    return RULE + '你没有听音许可。需要核原声时由小薇申请听写帮手。'
