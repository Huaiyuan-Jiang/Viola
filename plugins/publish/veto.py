"""发布前查一遍用户有没有叫停。叫停看三处：项目的消息记录（.creator/events.jsonl）、用户在浏览器确认卡上点过的「先不发」
（.creator/publish-hold）、软件记在用户文件夹「答复」里的用户原话。
停住以后只有一条路放行：软件照这一张发布单写的卡（card），用户本人在上面点了「发布」，答复带着软件的签名，而且没用过。聊天里说的、成员自己写的问话，都放不开。
成员的命令也写得到「答复」那个文件夹，没有签名的「可以」当它没有；说了不的，谁记的都算。"""
import functools
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import struct
import time
import unicodedata

from . import ledger, said
from .checks import Wait

KIND = re.compile(rb'"kind"\s*:\s*"([\w.]+)"')
SENDER = re.compile(rb'"sender"\s*:\s*"([^"]*)"')
HELD_ENV, KEY = 'CREATOR_SPEND_KEY', b''   # 软件签用户答应的钥匙（core/desk/priced.py 的 spend_key），只在软件的内存里，盘上没有，每次打开换一把。台子每次交代（hold），后台那个进程从环境变量里拿
AGAIN = '记录里有一条同意，但软件核对不了是不是用户本人给的（可能是软件重开过、老版本记下的，或别的程序交进来的），所以要再问一次。'
USED = '用户上次在卡上点的「发布」已经用过一次了，一次只发一条，所以要再问一次。'
ALONE = '这条命令没有经过小薇，软件核对不了用户答过什么，在这里再问也不算数。请在小薇里打开这个项目，让里面的 AI 重新运行 publish 发。'
MARK = '（发布单 {}）'   # 成员问用户的话里带着它，摆给用户的就是这张单的卡（plugin.json 的 order_mark，core/desk/priced.py 的 worded）
MARKED = re.compile(r'（发布单 ([0-9A-Za-z_.-]+)）')
CHOICES = ('先不发：这一条先停着', '发布：照上面写的发出去，公开以后收不回来')
TIMED, TURNED = '定时事项里写着「', '用户在发布单的卡上答的是「'
TIMING = re.compile(r'（定时 \w+）.+同意吗[？?]', re.S)   # 定时插件问用户同不同意一项定时（plugins/timer/main.py 的 asked_text）：正文到点再看


def hold(given):
    """收下台子交代的钥匙。没给就是没有：分不清是谁写的答应，一个都不认。"""
    global KEY
    KEY = str(given or '').encode('utf-8')


def ours(place, row):
    """这句话是不是软件这次打开以后自己记的，记下以后没被改过。签法和 core/events.py 的 marked 一样，没被问到时说的话另用一个记号。"""
    said = json.dumps(['creator-kept-1' if row.get('q') else 'creator-said-1', place.name, {k: v for k, v in row.items() if k != 'mac'}], sort_keys=True)
    return bool(KEY) and hmac.compare_digest(str(row.get('mac')).encode('utf-8'), hmac.new(KEY, said.encode('utf-8'), hashlib.sha256).hexdigest().encode('utf-8'))


def card(sheet, mod):
    """这张发布单的卡，整段由软件照单子写，成员改不了一个字。单号、平台、账号、片名都在里面，核对码是整张单的封印（main.py 的 seal_of），成片、简介、封面也算进去了，换了哪一样都是另一张卡。"""
    title, when = ' '.join(sheet['title'].split()), f'定时 {sheet["at"]}（北京时间）' if sheet['at'] else '点了「发布」就发'
    return (f'要把《{title}》发布到{mod.LABEL.replace(" ", "")}「{sheet["account"]}」吗？\n成片：{sheet["video"]}，{sheet["facts"]["video"]["seconds"]:.0f} 秒，核对码 {sheet["seal"][:16]}（成片、标题、简介、话题、封面，改过一样就会变）\n'
            f'时间：{when}\n点一次只发这一条。发布单改过或重做，会重新问你。\n' + MARK.format(sheet['id']))


def flat(text):
    return ' '.join(str(text or '').split())


def take(mark, now=1):
    """软件的内存里也记着哪句答应用掉了（core/desk/priced.py 的 take，后台那个进程没有 core，照样写一份）：now=0 只看用过没有，1 是用掉。回 False 是用过了。"""
    port, sep, secret = KEY.decode('utf-8').partition(':')
    if not sep:   # 单独的台子，没有别的进程一起记，只看台账
        return True
    body = secrets.token_bytes(16) + hashlib.sha256(mark.encode()).digest() + struct.pack('>QQ', 0, now)
    sign = lambda kind: hmac.digest(secret.encode(), kind + body, 'sha256')
    try:
        with socket.create_connection(('127.0.0.1', int(port)), timeout=2) as link:
            link.sendall(body + sign(b'take'))
            with link.makefile('rb') as reader:
                reply = reader.read(32)
    except (OSError, ValueError):
        reply = b''
    if hmac.compare_digest(reply, sign(b'used')):
        return False
    if not hmac.compare_digest(reply, sign(b'ok')):
        raise Wait('没有发：小薇这会儿核对不了用户那次同意用过没有。平台网页上的发布按钮没点过，什么都没发出去。请等一会儿重新运行同一条命令；一直这样就请用户把小薇关掉再打开，再在卡上点一次。')
    return True


def how(ask, answer, again, then):
    """怎么请用户点头，再接着做什么。again：答应过，但核对不了，说一声为什么又问，免得 AI 当成用户答过了。"""
    return (AGAIN if again else '') + said.how(ask, answer) + then if KEY else ALONE


def mark(text):
    """和浏览器记下的比：只记片名和文件名的指纹，不记原文。写法要和 shell/browser/host.cjs 里的一样。"""
    return hashlib.sha256(' '.join(unicodedata.normalize('NFC', str(text or '')).split()).encode('utf-8')).hexdigest()


def film(row, copy):
    """认是哪条片用的几样：片名、文件名、成片指纹。两张单有一样相同，就是同一条。"""
    return {(k, v) for k, v in (('片名', row.get('title') or copy.get('title')), ('文件', copy.get('video')), ('指纹', row.get('video_hash'))) if v}


def answers(work):
    """用户在这个项目里说过的话，软件记在用户文件夹里的那一份，从早到晚：[(时间, 原话, 他回答的问题, 软件的签名，没有就是空的)]。"""
    place = ledger.folder(work)
    path = place and place.parent.parent / '答复' / f'{place.name}.jsonl'
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').split('\n')[:-1] if path else []   # 最后一行可能还没写完
    except FileNotFoundError:
        return []
    except OSError:
        raise Wait('没有发：用户文件夹里的答复记录这会儿读不了。等一会儿重新运行同一条命令。')
    rows = []
    for line in lines:
        try:
            r = json.loads(line)
            rows.append((r['t'] + 0, str(r['said']), str(r.get('asked') or ''), ours(place, r) and r['mac']))
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
    return rows


class Talk:
    """一次发布里用户说过的话。check 可以反复叫，消息记录只往下接着读。"""

    def __init__(self, work, sheet, mod):
        self.work, self.home, self.sheet, self.mod = work, work / '.creator', sheet, mod
        self.card = flat(card(sheet, mod) + ''.join(f'\n{i}. {c}' for i, c in enumerate(CHOICES, 1)))   # 台子写进记录的样子
        self.yes = self.booked = ''   # 这一次靠哪句答应放行；已经写进台账的那一句
        self.film, rows = said.Film(sheet['title'], mod.ALIASES, sheet['account']), ledger.entries(work)
        self.stops = functools.lru_cache(None)(self.film.stops)   # 一次发布要查三四遍，每遍都从头看用户说过的话
        self.since = ledger.made_at(rows.get(sheet['id'], {})) - 0.001   # 消息的时间只写到毫秒
        sent = {sid: ledger._sent_at(r, ledger._path(work, sid)) for sid, r in rows.items() if r.get('state') in ('sent', 'scheduled')}
        # 停住过的接着停：同一条片的，直到用户在卡上放行；看不出是不是同一条的，直到这个项目里又发过片（self.sent）。只有文件名一样的（每天定时导出的常常叫同一个名字），
        # 用这个文件名的在这个账号上又发出去过、又过了一周，就不再管新做的
        mine = film(rows.get(sheet['id'], {}), sheet)
        same = {sid: {k for k, _ in mine & film(r, ledger.copy_of(work, sid))} for sid, r in rows.items()}
        self.sent, self.others = max(sent.values(), default=0), {sid for sid in same if not same[sid]}
        self.strange = {sid for sid in same if not same[sid] - {'文件'}}   # 片名、成片都不一样的单，是别的片
        gone = min(self.since - said.WEEK, max((t for sid, t in sent.items() if same[sid] and all(rows[sid].get(k) == sheet[k] for k in ('platform', 'account'))), default=0))
        near = lambda sid, t: same[sid] - {'文件'} or same[sid] and t > gone
        self.before = max((tuple(r['held']) for sid, r in rows.items() if r.get('held') and (r['held'][0] > self.sent or near(sid, r['held'][0]))), default=(0, ''))
        self.old = min([self.since, *(t for sid, r in rows.items() if near(sid, t := ledger.made_at(r)))]) - said.WEEK   # 比这条片头一张单还早一周的话，点了名或者说的是全部才算
        # 答「平台上没有」「账号没错」，说的不是发不发
        self.aside = [said.account(mod, said.ANY)], [said.gone(t, sheet, mod) for t in {sheet['title'], *(r['title'] for r in rows.values() if r.get('title'))}]
        self.restart()

    def restart(self):
        self.place, self.inode, self.asked, self.seen, self.held, self.torn, self.mtime = 0, None, {}, set(), self.before, b'', 0

    def hold(self, t, why):
        self.held = max(self.held, (t, why))

    def hear(self, text, asked, t):
        after, mine, other = t >= self.since, flat(asked) == self.card, MARKED.search(asked)
        if TIMING.fullmatch(asked.strip()):   # 答的是一项定时做不做，正文到点再看
            asked = ''
        if other and said.agreed(text):   # 在软件写的卡上答应的。是这一张的，算不算放行由 check 看签名
            if not mine and (after or other[1] not in self.strange):   # 点的是同一条片的另一张单（别的平台、账号，打码版、原版，发过又重做的），早在做这张以前点的也算
                self.hold(self.since if after else t, '用户只在另一张发布单的卡上点过「发布」。')
        elif other and other[1] in self.others and t < self.sent and said.agreed(text, '先不发'):   # 别的片的卡上点的「先不发」，那以后这个项目里又发过片
            pass
        elif mine:
            self.hold(t, f'{TURNED}{flat(text)[:40]}」，没有点「发布」。')
        elif any(said.verdict(one, text, asked) for one in self.aside['管理里' in f'{text}{asked}']):
            pass
        elif (t >= self.old or self.film.named(text)) and self.stops(text, asked, after):
            self.hold(t, f'{TIMED if said.TIMER.match(str(text)) else "用户说过「"}{flat(said.TIMER.sub("", str(text)))[:40]}」，拿不准是不是先不要发。')

    def broken(self, line, t):
        """坏掉的一行：看得出不是用户说的话就不管，看不出就当成可能叫停过。"""
        kind, sender = KIND.search(line), SENDER.search(line)
        if t >= self.since and not (kind and kind[1] != b'msg' or sender and sender[1] != b'owner'):
            self.hold(t, '对话记录里有一行坏了，看不出用户当时是不是叫了停。')

    def read(self):
        try:
            f = (self.home / 'events.jsonl').open('rb')
        except FileNotFoundError:
            if self.place:   # 看到一半不见了：这一次先不发
                raise
            return b''
        with f:
            info = os.fstat(f.fileno())
            self.mtime = info.st_mtime
            if self.inode is not None and (info.st_ino != self.inode or info.st_size < self.place):   # 记录换过一份：从头再看
                self.restart()
            self.inode = info.st_ino
            f.seek(self.place)
            for line in f:
                try:
                    event = json.loads(line)
                    if not isinstance(event, dict):
                        raise ValueError
                except (ValueError, RecursionError):
                    if not line.endswith(b'\n'):
                        return line   # 可能正写到一半：不算读过
                    self.torn = self.torn or line.strip()
                    self.place = f.tell()
                    continue
                self.place = f.tell()
                t = event.get('t') if isinstance(event.get('t'), (int, float)) else time.time()
                if self.torn:   # 坏行自己没有时间，照它后面那一条的算
                    self.broken(self.torn, t)
                    self.torn = b''
                if event.get('kind') != 'msg':
                    continue
                text = str(event.get('text') or '')
                if event.get('sender') == 'owner':
                    self.seen.add(''.join(text.split()))
                    self.hear(text, self.asked.get(event.get('re'), ''), t)
                self.asked[event.get('id')] = text
            if self.torn:
                self.broken(self.torn, self.mtime)
                self.torn = b''
        return b''

    def cards(self):
        """浏览器确认卡上点过的「先不发」：明说是别的网站、别的片的不算。"""
        path = self.home / 'publish-hold'
        try:
            raw, at = path.read_bytes(), path.stat().st_mtime
        except FileNotFoundError:
            return
        try:
            rows = json.loads(raw)
        except (ValueError, RecursionError):
            rows = None
        if not isinstance(rows, list) or not all(isinstance(r, dict) and isinstance(r.get('t'), (int, float)) for r in rows):
            rows = [dict(t=at * 1000)]   # 早先只记一个时间，不知道是哪条片、哪个网站
        film = [mark(self.sheet['title']), mark(self.sheet['video'].split('/')[-1])]
        sites = {''.join(a.split()).lower() for a in self.mod.ALIASES}
        for row in rows:
            t, site = row['t'] / 1000, ''.join(str(row.get('site') or '').split()).lower()
            known = [row.get(k) == mine for k, mine in zip(('title', 'video'), film) if row.get(k)]
            if not (site and site not in sites or known and not any(known) or not known and self.since - t > said.WEEK):
                self.hold(t, '用户在浏览器的确认卡上点过「先不发」。')

    def check(self, heard=None):
        for wait in (0.05, 0.2, 0.5, None):
            try:
                tail = self.read()
            except OSError as error:
                tail = error
            if not tail:
                break
            if wait is None:
                if isinstance(tail, bytes):
                    self.broken(tail, self.mtime)
                    break
                raise Wait('没有发：对话记录这会儿读不了，没法核对用户是不是叫过停。等一会儿重新运行同一条命令；一直这样就请用户重开软件。')
            time.sleep(wait)
        free, unsure = (0, ''), 0
        for t, text, asked, mac in answers(self.work):
            self.seen.add(''.join(text.split()))
            if flat(asked) == self.card and said.agreed(text):
                free, unsure = (max(free, (t, mac)), unsure) if mac else (free, max(unsure, t))
            self.hear(text, asked, t)
        for text, asked in (heard() or []) if callable(heard) else []:   # 当前对话的话正常都在记录里。哪份记录里都没有的，当成刚做好发布单时说的
            if ''.join(str(text).split()) not in self.seen:
                self.hear(text, asked, self.since)
        try:
            self.cards()
        except OSError:
            raise Wait('没有发：用户在确认卡上点过什么，这会儿读不出来。等一会儿重新运行同一条命令。')
        self.yes = ''
        if not self.held[0]:
            return
        used = (ledger.read(self.work, self.sheet['id']) or {}).get('used') or []
        if free[0] < self.held[0] or free[1] in used and free[1] != self.booked or not take('publish:' + free[1], 0):
            ledger.mark(self.work, self.sheet['id'], held=self.held)   # 记下来：换新单、改标题、过多久、软件重开，都还停着
            why = USED if free[0] >= self.held[0] else AGAIN if unsure > self.held[0] else '不要接着再问，等用户说要发了再问。' if self.held[1].startswith(TURNED + '就按「先不发」') else '软件只认在卡上点「发布」，或者在卡上只打「发布」「可以」这样一句。' if self.held[1].startswith(TURNED) else ''
            raise Wait(f'没有发，等用户确认：{self.held[1]}\n' + (f'{why}用 ask owner 问用户，问话只写这一句：可以发布吗？{MARK.format(self.sheet["id"])}\n'
                       '摆给用户的字和两个按钮由软件照这张发布单写，你另外写的话用户看不到。等用户在卡上点了「发布」，再重新运行同一条命令。你自己写的问话、用户在对话里说的「可以发」，都不算数。' if KEY else ALONE)
                       + ('\n这句写在定时事项的正文里，每次到点都会停下来问。用户想让它到点自己发，就请他把要等人、不让发的字从正文里去掉。' if self.held[1].startswith(TIMED) else ''))
        self.yes = free[1]

    def book(self, row):
        """要用掉的那句答应，和「正在发」一起先记进台账。一直没停过的单不用卡，也就没有这一笔。row 是台账里现在的这一行。"""
        self.booked = self.yes
        return dict(held=None, used=[*(row.get('used') or []), *([self.yes] if self.yes else [])])

    def spend(self):
        """点按钮以前最后一步：到软件的内存里登记这句答应用掉了。登记不成就不点。"""
        if self.yes and not take('publish:' + self.yes):
            raise Wait(f'没有发，等用户确认：{USED}重新运行同一条命令，照它写的再问。发布按钮没点过，什么都没发出去。')


def last(work, ask, since, whoever=False):
    """since 以后，用户对这一问最后是怎么说的：(认了没有, 什么时候)。认过又改口的算没认，没说到就是 (None, 0)。没有签名的「认了」不算，whoever 是连它也看，只用来说明为什么又问。"""
    got = [(is_so, t) for t, text, asked, sure in answers(work) if t >= since - 0.001 and (is_so := said.verdict(ask, text, asked)) is not None and (sure or whoever or not is_so)]
    return got[-1] if got else (None, 0)
