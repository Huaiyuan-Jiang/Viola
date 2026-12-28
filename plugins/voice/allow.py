"""云端配音花用户账号里的额度：稿子送出去以前，要有用户对这家服务、这个字数的准许。项目开着 voice、成员自己填了 --max-chars，都不算。
两样都行：
1. 用户在这件活里答应了软件给的那句问话（question，连两个按钮在内一字不差；成员的问话里只要带着核对码，摆给用户的就是这一句）。只认软件记在用户文件夹 答复/ 里、带着软件签名的答复（成员的命令也写得到那里，没有签名的答应不算，成员转述的不算），看最近一句；
   问话里的核对码由稿子的位置、每句念什么、用什么声音算出来，换了稿子、改了内容就是另一句问话，要再问。一次答应只管那么多字符，
   用掉的记在用户文件夹的 配音_用掉的字数.json，送每一句之前先记，记不下就不送。
2. 用户预先写在偏好文件夹「不用问.md」里的一行：写明哪家、配音、不用问，和每次字符上限。这一行带了别的话、旁边有看不懂的话、别处有收回的话，一律当作还要问。
用户这次对同类问话点过「先不配」，或者说过「只用本机」「别配了」「不要扣费」这类话，在他后来又明确答应以前，两样都不算。"""
import contextlib
import hashlib
import hmac
import json
import os
import re
import sys
import time
from pathlib import Path

SHOWN = {'elevenlabs': 'ElevenLabs', 'minimax': 'MiniMax'}
USED = '配音_用掉的字数.json'
ASKING = '答复', '要问的花费'   # 用户文件夹里放写好的问话；用户答的那句对不对，照这一单重新写一遍再比，不看这里
FILES = ('不用问.md', '不用问的事.md')
DEPTH = 3
CHOICES = ('现在配：用你账号里的额度，不超过上面的字数', '先不配：不花额度，稿子也不送出去')
# 整句都是肯定的才算；带着「不过」「但」「先」、反问、另外的字数，都再问一次
YES = re.compile('(?![吧啊呀的]+$)(?:就按「现在配」来|现在|可以|配音|配|用|好|行|是|嗯|同意|确定|确认|没问题|ok|yes|吧|啊|呀|的)+', re.I)
PAID = r'(?:花钱|花我|扣费|扣钱|扣我|额度|云端|付费|收费|要钱|elevenlabs|eleven|minimax|海螺)'
_SEP = '，' + '。' + '！？,.!?;；'
_IN = f'[^{_SEP}]'
STOP = re.compile(rf'(?:只|就|改|换|都|全|先|还是|用){_IN}{{0,6}}本[机地]|本[机地]{_IN}{{0,4}}(?:配音|念|声音|音色|模型|就)'
                  rf'|(?:不|别|勿|甭|没|免){_IN}{{0,8}}(?:{PAID}|配|念|送)'
                  r'|别(?:弄|做|搞|发|动|用|再)|不(?:做|弄|用|要)了|先(?:别|不|停|等)|暂停|停(?:下|一下|掉|止|了)|^停|算了|取消|免费|免了|放一放|自带|等等|等我|等一下', re.I)
NO = re.compile(r'不|别|勿|甭|没|算了|先|等|停|取消|免')
ASK = ('用 {name} 配音会花用户的额度，要先得到用户准许。稿子还没送出去，没花额度。如果你直接和用户对话，原样用这句问他：'
       'ask owner "{q}" --choice "{yes}" --choice "{no}"。'
       '他同意了，就再运行同一条命令，--max-chars 还写 {n}。他不同意，就改用本机配音（不写 --provider，不花钱），不要再问。如果你不直接和用户对话，在回报里写明这一步需要用户准许。')
AGAIN = '上一单扣没扣额度不知道，这是另外再配一次，可能多扣一次。'
SHORT = '用户上次准许的 {n} 个字符已经用了 {used} 个，剩下的不够这次的 {need} 个，要再问他一次。'
FREELY = re.compile(r'不用再?问(?:我)?|不必再?问(?:我)?|可以直接(?:用|配)')
EACH = re.compile(r'每次\s*(?:配音)?\s*(?:最多|至多|不超过|上限)\s*(?:用|花)?\s*(\d[\d,，]*)\s*(?:个)?\s*(?:字符|字)')
BUT = re.compile(r'不|别|勿|没|未|非|除|只|但|如果|要是|假如|的话|先|等|才|必须|需要|每天|每日|每周|每月|一天|一共|总共|累计|仅|限|最多|至多|字符|字数|暂|停|取消|撤|收回|作废|失效|过期|明天|以后|吗|[?？]')
OTHER = re.compile(r'图片|生图|出图|发布|投稿|抖音|b\s*站|bilibili|小红书|快手|视频号|youtube|网盘|下载|定时|归档', re.I)   # 明明白白在说别的事
VOICE = re.compile('配|念|声|音|稿|' + PAID, re.I)
ITEM = re.compile(r'^(\s*)(?:[-*+•·]|\d+[.、)）])\s*')
PLAIN = re.compile(r'elevenlabs|minimax|配音|偏好|以后|直接|可以|预先|同意|用户|花钱|事情|事|用|我|的|都|和|或|跟|及|[\s，,。.、；;：:！!「」“”"\'#*_`（）()]', re.I)


def shown(name):
    """问话里写的稿子名。命令行会改掉的几个字换成下划线：成员照着问出去的要和这句一字不差。"""
    return re.sub(r'[$`"%!\\^\r\n]', '_', name)


def question(name, provider, n, order):
    code = hashlib.sha256(json.dumps([name, provider, order], ensure_ascii=False).encode('utf-8')).hexdigest()[:8]
    with_ = f'（模型 {shown(str(order[0]))}，声音 {shown(str(order[1]))}）' if len(order) > 1 else ''
    return f'准备用 {SHOWN.get(provider, provider)}{with_}给《{shown(name.rsplit("/", 1)[-1])}》配音，会花你账号里的额度，最多 {n} 个字符（这版核对码 {code}，稿子有变动会重新问你）。现在配吗？'


def asking(work, code):
    return user_dir().joinpath(*ASKING, project_key(work), f'配音-{code}.json')


def kept_question(work, code):
    """写好的那句问话和两个按钮：dict(text, choices)；没有就是 None。"""
    try:
        kept = json.loads(asking(work, code).read_text(encoding='utf-8')) if re.fullmatch('[0-9a-f]{8}', str(code)) else None
    except (OSError, ValueError, AttributeError):
        return None
    return kept if isinstance(kept, dict) and isinstance(kept.get('text'), str) else None


def write_down(work, q):
    """把这句问话留给软件：成员带着核对码去问时，摆给用户的就是它。留不下来就不耽误别的，成员再跑一次会重写。"""
    with contextlib.suppress(OSError, AttributeError):
        path = asking(work, re.search('核对码 ([0-9a-f]{8})', q)[1])
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(text=q, choices=list(CHOICES)), ensure_ascii=False), encoding='utf-8')


def same(asked, q):
    """问出去的就是软件给的那句，一字不差：后面接了别的话的、按钮换了说法的，用户答应的不是这件事。"""
    return str(asked or '').strip().removeprefix(AGAIN) == q + ''.join(f'\n{i}. {c}' for i, c in enumerate(CHOICES, 1))


def yes(said):
    return len(said) <= 40 and bool(YES.fullmatch(re.sub(r'[\s，,。.！!~～、]+', '', said)))


def user_dir():
    raw = os.environ.get('CREATOR_USER_DIR', '').strip()
    return Path(raw) if raw and Path(raw).is_absolute() else None


def project_key(work):
    return hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24]


def mark(work, row, given):
    """软件的签名，given 是台子交代的钥匙（ctx 里的 spend_key，只在软件自己的内存里，盘上没有）；没给是 None。签法和 core/events.py 一样。"""
    if not given:
        return None
    said = json.dumps(['creator-kept-1', project_key(work), {k: v for k, v in row.items() if k != 'mac'}], sort_keys=True)
    return hmac.new(str(given).encode('utf-8'), said.encode('utf-8'), hashlib.sha256).hexdigest()


def ours(work, row, given):
    """这条答复是不是软件这次打开以后自己记的，记下以后没被改过。"""
    made = mark(work, row, given)
    return bool(made) and hmac.compare_digest(str(row.get('mac')).encode('utf-8'), made.encode('utf-8'))


def answered(work, q, given):
    """用户对这句问话最近的一次答复，没有就回 None。没有软件签名的「好」当它没有，说了不的谁记的都算。"""
    try:
        lines = (user_dir() / '答复' / (project_key(work) + '.jsonl')).read_text(encoding='utf-8', errors='replace').split('\n')[:-1]
    except (OSError, TypeError):
        return None
    last = None
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and isinstance(r.get('said'), str) and isinstance(r.get('t'), (int, float)) and same(r.get('asked'), q) and (not yes(r['said']) or ours(work, r, given)):
            again = last and r.get('q') is not None and r.get('q') == last.get('q') and yes(r['said']) and yes(last['said'])
            last = last if again else r   # 同一张卡点了两次「好」还是一份答应，字数不多给一份
    return last


def mood(ctx, q):
    """(答应了, 叫停了)：用户在这件活里最后的意思。答应只认这一句问话；叫停认同类问话的「先不配」，以及只用本机、别配了、不要花钱等表态。"""
    heard, agreed, stop = ctx.get('heard'), False, False
    for said, asked in (heard() if callable(heard) else None) or []:
        said, asked = str(said or ''), str(asked or '')
        if same(asked, q) and yes(said):
            agreed, stop = True, False
        elif same(asked, q) or STOP.search(said) or ('配音，会花你账号里的额度' in asked and not yes(said)) or (re.search('配音|' + PAID, asked, re.I) and NO.search(said)):
            agreed, stop = False, True
    return agreed, stop


def link(path):
    if os.path.islink(path):
        return True
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003   # Windows 的目录联接
    except OSError:
        return False


def written():
    """偏好文件夹里「不用问.md」的内容，一份一个。文件夹是链接、在项目里面（项目里的 AI 写得到）就不认。算法和 publish/grant.py 一样。"""
    base = user_dir()
    if base is None:
        return []
    top = base / '创作者偏好'
    try:
        got = json.loads((base / '偏好文件夹.json').read_text(encoding='utf-8-sig')).get('folder')
        top = Path(got) if isinstance(got, str) and got.strip() and Path(got).is_absolute() else top
    except (OSError, ValueError, AttributeError):
        pass
    if link(base / '偏好文件夹.json') or any(link(p) for p in (top, *top.parents) if p != Path(p.anchor)) or any((p / '.creator').is_dir() for p in (top, *top.parents)):
        return []
    out = []
    for here, dirs, files in os.walk(top):
        deep = len(Path(here).relative_to(top).parts)
        dirs[:] = [d for d in dirs if not d.startswith(('.', '$')) and deep < DEPTH and not link(Path(here) / d)]
        for name in files:
            if name in FILES and not link(Path(here) / name):
                try:
                    out.append((Path(here) / name).read_text(encoding='utf-8-sig'))
                except (OSError, ValueError):
                    return []   # 有一份读不出来，里面可能写着收回：都不算
    return out


def plain(line):
    """这一行除了哪家、配音、不用问、每次多少字符，没有别的话：多出来的可能是条件或范围，软件看不懂就不当准许。"""
    return not PLAIN.sub('', EACH.sub('', FREELY.sub('', ITEM.sub('', line))))


def beforehand(provider, n):
    """用户预先写明了：这家的配音不用问，每次最多的字符数够这一次。写了几条的，按最小的那个数。看不懂的话可能是在限制它，就当还要问。"""
    caps, granted = [], False
    for text in written():
        heads, under = [], False   # 现在在哪几层标题下面：(几级, 看得懂)；上一条是不是准许
        for line in filter(str.strip, text.splitlines()):
            clear, limits = plain(line), BUT.search(FREELY.sub('', line)) and not OTHER.search(line)
            head = re.match(r'(#+)\s', line)
            if head:
                heads, under = [h for h in heads if h[0] < len(head[1])] + [(len(head[1]), clear)], False
                if not clear and limits:
                    return False
                continue
            item, each, low = ITEM.match(line), EACH.search(line), line.lower()
            named = provider in low
            inside = line[0].isspace()
            if not clear and (not item or under and inside or limits or VOICE.search(OTHER.sub('', line))):
                return False
            if clear and each and (named or not any(x in low for x in SHOWN)):
                caps.append(int(re.sub('[,，]', '', each[1])))
                if named and '配音' in line and FREELY.search(line):
                    if inside or not all(ok for _, ok in heads):   # 只在某个范围里准许
                        return False
                    granted = under = True
                    continue
            under = under and inside
    return granted and n <= min(caps)


@contextlib.contextmanager
def book():
    """用掉的字数那份账：拿着锁读和写，两位成员同时送也不会多用。"""
    base = user_dir()
    with open(base / (USED + '.lock'), 'a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            end = time.monotonic() + 10
            while True:
                try:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() > end:
                        raise
                    time.sleep(0.05)
        elif sys.platform == 'darwin':
            import fcntl
            end = time.monotonic() + 10
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError:
                    if time.monotonic() > end:
                        raise
                    time.sleep(0.05)
        path = base / USED
        try:
            rows = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        except ValueError:
            rows = {}
        yield rows if isinstance(rows, dict) else {}, path


def check(work, ctx, name, provider, n, need, order):
    """回 (spend, '')：可以送，送每一句之前先 spend(这句的字符数)，回 False 就不送；不能送回 (None, 给成员的话)。
    name 是稿子在项目里的位置；order 是这一单念什么、用什么声音念（换了稿子、改了内容就不是同一单，要再问）。"""
    if not ctx.get('seat') or ctx['seat'] == 'owner':   # 用户自己在命令行里跑的
        return (lambda chars: True), ''
    q = question(name, provider, n, order)
    ask = ASK.format(name=SHOWN.get(provider, provider), q=q, yes=CHOICES[0], no=CHOICES[1], n=n)
    agreed, stop = mood(ctx, q)
    got = answered(work, q, ctx.get('spend_key'))
    write_down(work, q)
    if stop or got and not yes(got['said']):
        return None, ask
    if beforehand(provider, n):
        return (lambda chars: True), ''
    if not agreed or not got:
        return None, ask
    key = f'{project_key(work)}|{got.get("id")}@{got["t"]}'

    def spend(chars, only_look=False):
        nonlocal used, trouble
        try:
            with book() as (rows, path):
                used = rows.get(key, 0)
                if type(used) is not int or not 0 <= used <= n:
                    used = 0
                if used + chars > n:
                    return False
                total = used if only_look else used + chars
                if not only_look:
                    rows[key] = total
                    tmp = path.with_name(path.name + '.tmp')
                    tmp.write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
                    os.replace(tmp, path)
                # 同一段稿子分句送。磁盘和窗口记的字数必须相同，缺账不能把额度补回来。
                if ':' in ctx['spend_key'] and (not ctx.get('take') or not ctx['take'](ctx['spend_key'], 'voice:' + got['mac'], used, total)):
                    trouble = '用掉的字数和小薇窗口或后台服务记的对不上。'
                    return False
                return True
        except (OSError, ValueError, TypeError, OverflowError):
            trouble = '用掉的字数记录读不出来，没能核对。请检查用户文件夹和小薇窗口或后台服务。'
            return False
    used, trouble = 0, ''
    if not spend(need, only_look=True):
        if trouble:
            write_down(work, AGAIN + q)
            return None, trouble + ask.replace(q, AGAIN + q)
        return None, SHORT.format(n=n, used=used, need=need) + ask
    return spend, ''
