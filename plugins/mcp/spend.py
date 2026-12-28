"""会扣用户钱或积分的外部工具（LibTV、即梦、配音这些）：项目放行了也一样，每次调会扣钱的函数前，都要用户答应过这一次。
gen 能报价的（LibTV 出图、出视频、出声音）只认 gen 登记好的那一单：带着它的防重复键来，内容和报价时一样。
别的要用户在窗口里答应一句问话：整句由软件照这次的参数写（哪家、做什么、哪个模型、什么设置、会扣积分），成员改过一个字都不算；末尾的记号由全部参数算出，换了参数就是另一句。

只认软件记在用户文件夹 答复/ 里、带着软件签名的用户答复（core/events.py 的 append_answer 写；成员的命令也写得到那个文件夹，所以没有签名的答应不算，成员转述的不算），
而且只看这个函数最近一次问答：问的就是这次的参数、答的是答应、还没用过，才放这一次；一次答应只管一次调用，用过的记在用户文件夹的 外部工具_用掉的同意.json，还没等到回话的也记在那里，同一单再问用户时开头写明上一单可能已经扣了。
桥接插件（main.py）调用前先问这里；本机启动器的中继（tools/mcp_launch.py）在成员的 AI 程序里跑，拿不到核对签名的钥匙，它请软件来问。
"""
import contextlib
import hashlib
import hmac
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import config

USED = '外部工具_用掉的同意.json'
KEY = b''   # 软件给用户的答复签名的钥匙，由台子每次交代（hold）；没有就什么答应都不认
MOVES = ('mac', 'revoked', 'charged')   # 单子登记、签名以后还会写进去的几项
KNOWN = config.CATALOG.with_name('mcp_known.json')   # paid：命令、参数、网址里带这些的，是目录里没有、按量收费的服务
SERVICES = Path(__file__).resolve().parents[1] / 'gen' / 'providers'   # 生成插件的服务说明，只当数据读：哪些函数扣钱、防重复键放在哪
FREE = re.compile(r'^(get|list|query|search|describe|check|fetch|read|find)(_|$)|_(status|info|list)$', re.I)   # 只查不做的函数，不问
QUESTION = '用 {name} {what}（{function}）；模型：{model}；设置：{settings}；参考素材：{media}；提示词开头：{head}。会扣你账号里的积分，软件报不了价，可以吗？'
TAG = '（{name} 扣积分 {function} {mark}）'
UNHEARD, AGAIN = ' 没等到结果', '上一单扣没扣积分不知道，这是另外再出一单，可能多扣一次：'   # 答应已经用掉、还没拿到回话的单子，和用掉的答应记在同一份账里；同一单再问，开头要说这一句，和生成插件说的一样
SPENT = {}   # 项目 → 这次打开以后在这个进程里用掉的，记在内存里：账上少了哪一笔，那句答应也不会再用得掉一次
ASKING = '答复', '要问的花费'   # 用户文件夹里放写好的问话，一个项目一个文件夹，一单一份，文件名是记号里的数；用户答的那句对不对，照这次的参数重新写一遍再比，不看这里
ASK = ('{name} 的 {function} 会扣用户账号里的积分，软件报不了价，软件不让它直接调。先用 ask owner 问用户，问题就用下面这一行，原样照抄（末尾的记号要留着，卡上的字由软件照这次的参数写）：\n{question}\n'
       '用户在窗口里答应以后，用一样的参数再调。参数变了要重新问；一次答应只管一次调用；问话不是软件写的这一句，用户答应了也不算。')
ORDER = ('{name} 的 {function} 会扣用户账号里的积分，要有这一单的报价和用户的答复才能调：先 gen quote 报价，照它给的那一行问用户，用户答应后 gen submit 登记，'
         '再照它给的防重复键、模型、提示词和设置来调。')
REWORDED = ('用户答应的那句问话不是软件照这一单写的（价钱、模型或者设置没写，或者改过字），或者那句答应、这一单的登记不是软件这次打开以后记下的（软件更新、关掉重开以前的也算在内），不算数，这次不调 {name} 的 {function}。'
            '用 ask owner 再问一次，问题末尾带上（报价单 {quote}）就行，卡上的字由软件写；用户答应后跑 gen submit {quote} --again，照新给的防重复键来调。')
MAKES = re.compile(r'^(generate|synthesize|submit|run|render|upscale|extend|design|clone|dub|promote)(_|$)|_(submit|run)$', re.I)   # 服务说明里没列到、名字像要做东西的，也问
WORDS = re.compile(r'(positive|text|main|user|final)?(prompt|text|content|input|script|lyrics)(text)?')   # 参数里放提示词的那一项；negative_prompt 不是
COUNT = re.compile(r'n|.*(count|num|number|batch|quantity|copies|samples|amount|times).*|images|videos|outputs')
MEDIA = re.compile(r'(reference|ref|input|source|first|last|start|end)?(image|video|audio|file|asset|media|mask|frame)?s?(ref|url|uri|id|path|key)?s?(type|role)?')   # 参考素材
MADE = (('视频', r'video|movie|animat'), ('图片', r'image|picture|photo|poster'), ('声音', r'audio|speech|voice|music|sound|song|tts|dub'), ('3D 模型', r'3d|mesh'))   # 从函数名看它出什么：image2video 出视频，video_from_image 也是
PLACE = re.compile(r'(idempotency|project|canvas|node|group|workspace|session|parent|request)?(id|key|name|title|label)|displayname|position|x|y|run')   # 放在画布哪里、叫什么


# 插件可以单独安装。扣费前对肯定、拒绝和追问的判断与生成工具保持一致。
YES = re.compile(r'可以|行|好|同意|确认|没问题|出吧|做吧|就这样|再出|再来|再试|继续|提交|交吧|发吧|出一|ok\b|okay|yes\b|sure|go\b|嗯', re.I)
NO = re.compile(r'不|别|没同意|否|取消|算了|等等|等一|等下|稍等|先停|再说|晚点|晚些|回头|改天|明天|以后再|想想|考虑|吗|[?？]|贵|'
                r'no\b|not\b|nope|don\'?t|stop|cancel|wait|later|hold', re.I)   # putting it off or asking back is not a yes: asking again costs nothing


PIECE = re.compile(   # one stretch between punctuation that is nothing but agreeing: 「好的」「我同意」「可以扣积分」「那就出吧」「再出一张」「go」; 「行就出」「确认了再出」 are conditions
    r'(?:[那就我也都]{0,3}(?:(?:可以|行|好|同意|确认|确定|没问题|就这样|嗯)(?:的|吧|啊|呀|啦|哦)?)+)?'
    r'(?:(?:同意|确认)(?:了|这一?[次单笔])|(?:那就|^就)?(?:还是|直接|现在|马上|开始|继续|帮我|给我|[你快去])*'
    r'(?:试试|试一下|(?:出图?|做|来|交|发|生成|提交|继续|开始|扣)(?:这一?[次单笔]的?)?(?:积分|费)?)(?:吧|啊|呀|啦)?)?'
    r'|(?:(?:一模一样|还是|继续|直接|[那就])*再(?:(?:出|做|来|试|交|发|生成|提交)一[次版遍张条个份段首下]|[出来试]|试试)|可以再[出做来试发]一[次版遍张条个份段首])(?:吧|啊|呀|啦)?'
    r'|是的?|对的?|ok(?:ay)?|yes|yeah|yep|sure|go|ahead|please|do|it|proceed|confirmed|agreed?|fine|good|great|i', re.I)


CHECK = re.compile(r'好好(?!好*(?:$|[，,。.！!~～、；;👍👌]))|(?:确认|确定)(?:的|了|吧)?(?:好|行|可以|没问题)|(?:好|行|可以)的?(?:确认|确定)|(?:确认|确定|了).*再|(?:同意|没问题).*再(?!.{1,2}一)')   # 「好好确认」「确认好，再出一张」 ask for a check first


def yes(said):
    """Only an answer that agrees from end to end. One word left over (「没有同意」「拒绝」「出两张」「换竖屏」) may be a refusal or a condition: ask again."""
    said = ' '.join(str(said).split())
    if NO.search(said) or not YES.search(said) or CHECK.search(said.replace(' ', '')):
        return False
    said = re.sub(r'^就按「(.*)」来。?$', r'\1', re.sub(r'（报价单 Q[0-9a-f]{10}）', ' ', said).strip())   # a choice clicked, the quote number the window adds
    return len(said) <= 40 and all(PIECE.fullmatch(p) for p in re.split(r'[\s，,。.！!~～、；;👍👌]+', said))


def opened(word):
    """命令、参数、网址里的一处原文；藏起来的读出真值，只在内存里拿来认是哪一家。读不出来的是 None。"""
    try:
        return config.read_chunked_secret(word['secret']) if isinstance(word, dict) else word or ''
    except (config.Problem, KeyError, TypeError, ValueError, OSError):   # 错在哪不往外说：里面可能带着读到的内容
        return None


def paid(spec):
    """这个工具会不会扣钱：不会是 None；会就是它在常用工具目录里的那一行，目录里没有的是 {}。
    认的是网址和程序包，不看是从哪儿接进来的：从目录装的、以前从别的软件导入的、自己填的同一家都一样；目录读不到时，从目录装的一律当会扣。
    工具名、自己带着 Key 的网址也可能被当成密钥藏起来（用户在编辑框里换过参数）：读出来再认，有一处读不出来就当会扣。
    认不出收不收费的照旧，不拦。"""
    parts = [opened(w) for w in (spec.get('command'), *(spec.get('args') or []), spec.get('url'))]
    words = ' '.join(w for w in parts if isinstance(w, str)).lower()
    preset, listed = spec.get('preset'), config.read_json(config.CATALOG, None)
    if preset and not isinstance(listed, list):
        return {}
    asks = [p for p in listed or [] if isinstance(p, dict) and p.get('ask_each_call') and (p.get('id') == preset or (urlsplit(p.get('url') or '').hostname or (p.get('args') or ['\n'])[0]).lower() in words)]
    return asks[0] if asks else {} if None in parts or any(w in words for w in config.read_json(KNOWN, {}).get('paid') or []) else None


def leaves(value, key=''):
    """参数里的每一项：(名字, 值)，套在里面的也算。"""
    if isinstance(value, dict) and isinstance(value.get('name'), str) and 'value' in value:   # {"name": "count", "value": 4} 就是 count=4
        value = {**{k: v for k, v in value.items() if k not in ('name', 'value')}, value['name']: value['value']}
    if isinstance(value, dict):
        return [x for k, v in value.items() for x in leaves(v, str(k))]
    return [x for v in value for x in leaves(v, key)] if isinstance(value, list) else [(key, value)]


def service(row):
    """这一家在生成插件里的说明；没装生成插件或没有这一家，就是空的。"""
    return config.read_json(SERVICES / f'{row["id"]}.json', {}) if row.get('id') else {}


def charges(row, function, arguments):
    """这一次调用扣不扣钱：只查不做的、只做检查的预检（run 不是 true）不算。"""
    listed = service(row).get('charged') or []
    for rule in listed:
        if rule['tool'] == function:
            return all(any(k == key and str(v).lower() not in ('false', 'none', '0', '') for k, v in leaves(arguments)) for key in rule.get('when') or {})
    if FREE.search(function) or function in (row.get('free_calls') or []):
        return False
    return bool(MAKES.search(function)) if listed else True


def project(work):
    """这个项目在用户文件夹里的名字，软件记答复、生成插件记单子都用它。"""
    return hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24]


def hold(given):
    """收下台子交代的钥匙（ctx 里的 spend_key，只在软件自己的内存里，盘上没有）。没给就是没有：分不清是谁写的答应，一个都不认。"""
    global KEY
    KEY = str(given or '').encode('utf-8')


def mark(work, row):
    """软件的签名。签法和 core/events.py、gen 的 store.py 一样。"""
    said = json.dumps(['creator-kept-1', project(work), {k: v for k, v in row.items() if k not in MOVES}], sort_keys=True)
    return hmac.new(KEY, said.encode('utf-8'), hashlib.sha256).hexdigest()


def ours(work, row):
    """这一条答复、这张登记好的单子，是不是软件这次打开以后自己记的，记下以后没被改过。"""
    return bool(KEY) and hmac.compare_digest(str(row.get('mac')).encode('utf-8'), mark(work, row).encode('utf-8'))


def answers(work):
    """用户对这个项目里的问话怎么答的：[{id, asked, said, t}]，读不到就是空的。"""
    path = config.user_dir() / '答复' / f'{project(work)}.jsonl'
    rows = []
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').split('\n')[:-1]   # 最后一行可能还没写完
    except OSError:
        return []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and isinstance(r.get('asked'), str) and isinstance(r.get('said'), str) and isinstance(r.get('t'), (int, float)):
            rows.append(r)
    return rows


def ordered(row, function, arguments, work, said):
    """这次调的是不是 gen 登记好的那一单：(防重复键, 用户点头的那条答复)，对不上时第二项是哪里不对；没带登记用的那种键是 (None, None)。
    单子和答复都读用户文件夹里的（生成台账、答复），认不认看软件的签名（ours）。"""
    how = service(row).get('mcp') or {}
    kinds = [k for k, tool in (how.get('submit') or {}).items() if tool == function]
    key = str(arguments.get((how.get('key_arg') or {}).get(function)))
    parts = re.fullmatch(r'creator-([0-9a-f]{32})-run([1-9]\d{0,5})', key)
    if not kinds or not parts:
        return None, None
    jid = f'J{parts[1][:10]}' + (f'-{parts[2]}' if parts[2] != '1' else '')   # 和 gen submit 起的名字一样
    job = config.read_json(config.user_dir() / '生成台账' / project(work) / 'jobs' / f'{jid}.json', {})
    if job.get('service') != row['id'] or job.get('kind') not in kinds or not str(job.get('fingerprint')).startswith(parts[1]):
        return key, '没有登记过带这个防重复键的单子'
    asked = [r for r in said if f'（报价单 {job["quote"]}）' in r['asked'] and r['t'] >= job['at']]
    agreed = next((r for r in asked if r.get('id') == job['approval'].get('answer')), None)
    last = next((r for r in reversed(asked) if not yes(r['said']) or ours(work, r)), agreed)   # 别人替他补的一句「好」盖不掉他说的不
    if job.get('revoked') or not agreed or not yes(agreed['said']) or not yes(last['said']):
        return key, '用户没有答应这张报价单，或者后来又说了不'
    return key, '、'.join(changed(job, kinds, arguments)) or dict(agreed, quote=job['quote'], sure=job['approval'].get('asked') == agreed['asked'] and ours(work, job) and ours(work, agreed))   # sure：答应的是软件写的那句（gen submit 核过、记下的），单子和答复都是软件记的


def changed(job, kinds, arguments):
    """这次的参数和报价单哪里不一样。每一项都要有来历：报价单里的模型、提示词、设置，参考素材，或者放在画布哪里、叫什么；说不清的就算不一样。"""
    flat, plain = (lambda v: ' '.join(str(v).split())), (lambda k: re.sub(r'[^a-z0-9]', '', k.lower()))
    left, seen, extra = {plain(k): (k, flat(v)) for k, v in job['params'].items()}, set(), []
    given = sorted(((plain(k), k, flat(v)) for k, v in leaves(arguments)), key=lambda x: x[0] not in left)   # 名字一样的设置先对
    named = {k for k, _, _ in given} & set(left)
    for name, shown, value in given:
        low = value.lower()
        if name in named:
            ok = low == left[name][1].lower()
            seen.add(name)
        elif WORDS.fullmatch(name):
            ok = value == flat(job['prompt']) and '提示词' not in seen   # 同一句写两遍就是出两份
            seen.add('提示词')
        elif 'model' in name:
            ok = value == job['model'] and '模型' not in seen
            seen.add('模型')
        elif low in ('', 'none', 'false') or PLACE.fullmatch(name):
            ok = True
        elif same := next((k for k, (_, v) in left.items() if k not in seen | named and v.lower() == low and bool(COUNT.fullmatch(k)) == bool(COUNT.fullmatch(name))), None):   # 同一项设置在两边叫法不同：size=2K 写成 resolution=2K
            ok = not seen.add(same)
        else:
            ok = COUNT.fullmatch(name) and low == '1' or bool(job.get('refs')) and MEDIA.fullmatch(name) and not re.fullmatch(r'[\d.]+', low) or name in ('type', 'kind') and (low in kinds or bool(job.get('refs')))
        extra += [] if ok else [f'{shown}={value[:80]} 和报价单不一样']
    return ([] if '模型' in seen else [f'要写模型 {job["model"]}']) + ([] if '提示词' in seen else ['要写报价时的提示词']) + [f'要写 {k}={v}' for n, (k, v) in left.items() if n not in seen] + extra


def marked(name, function, arguments):
    """问话末尾的记号，由这次的全部参数算出：参数写的先后不同算同一单，内容变了就对不上。只用数字，免得被当成用户看不懂的词。"""
    said = json.dumps([name, function, arguments], sort_keys=True).encode('utf-8')
    return TAG.format(name=name, function=function, mark=int(hashlib.sha256(said).hexdigest(), 16) % 10 ** 10)


def question(name, function, arguments):
    """这一次怎么问用户：整句照参数写，认的就是这一句。参数的名字是各家自己起的，认不出是什么的一律当设置列出来；写不下的说一句还有几项。"""
    short = lambda v, n: (v if len(v) <= n else v[:n] + '…').replace('（', '(').replace('）', ')')   # 全角括号只留给末尾的记号
    model, head, media, settings = '', '', 0, []
    for key, value in leaves(json.loads(json.dumps(arguments, sort_keys=True))):   # 参数写的先后不同也是同一句
        plain, value = re.sub(r'[^a-z0-9]', '', key.lower()), ' '.join(str(value).split())
        if value in ('', 'None'):
            continue
        if 'model' in plain and not model:
            model = value
        elif WORDS.fullmatch(plain) and not head:
            head = value
        elif re.match(r'(?:https?|file|data):', value, re.I) or MEDIA.fullmatch(plain) and re.search(r'[\\/]|\.\w{2,4}$', value):
            media += 1
        else:
            settings.append(f'{short(key, 30)}={short(value, 40)}')
    target = re.split(r'_from_|_with_', function.lower())[0]
    found = max(((max((m.start() for m in re.finditer(words, target)), default=-1), kind) for kind, words in MADE), default=(-1, ''))
    return QUESTION.format(name=name, function=function, what=f'出{found[1]}' if found[0] >= 0 else '做一次', model=short(model, 60) or '没有写，用它默认的',
                           settings='、'.join(settings[:12]) + (f'，还有 {len(settings) - 12} 项没列出来' if len(settings) > 12 else '') or '都用默认',
                           media=f'{media} 个' if media else '没有', head=short(head, 30) or '没有') + marked(name, function, arguments)


def asking(work, mark):
    return config.user_dir().joinpath(*ASKING, project(work), f'{mark}.json')


def written(work, mark):
    """写好的那句问话（ask owner 带着这个记号来时，软件摆的就是它）；没有就是 None。"""
    kept = config.read_json(asking(work, mark), {}) if re.fullmatch(r'\d{1,10}', str(mark)) else {}
    return kept.get('text') if isinstance(kept, dict) else None


@contextlib.contextmanager
def alone(path, wait=15.0):
    """一次只让一个进程核对和记下：两位成员同时调，也只有一个用得掉那句答应。等不到就抛 OSError。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a+b') as f:
        end = time.monotonic() + wait
        while True:
            try:
                f.seek(0)
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise
                time.sleep(0.05)
        yield   # 关掉文件就松开；进程没了系统也会松开


def check(name, function, work, row=None, arguments=None, take=None):
    """None：这次可以调（不扣钱，或用掉了一个答应）；不然是给成员的那句话。row 是 paid 给的那一行。"""
    row, arguments, function = row or {}, arguments if isinstance(arguments, dict) else {}, str(function)
    if not charges(row, function, arguments):
        return None
    try:
        with alone(config.user_dir() / (USED + '.lock')):   # 读答复、看用没用过、记下用掉了，是一步
            return _check(name, function, work, row, arguments, take)
    except OSError:   # 等不到锁，或记不下这次用掉了，就不放：不然同一个答应能用好几次
        return f'软件没能在用户文件夹里记下这次答应，这次不调 {name} 的 {function}。过几秒可以再试一次。'


def heard(name, function, work, arguments):
    """这一单对方回话了（做成、没做成都算）：同样的参数再问用户，不用再说上一单不知道扣没扣。记不下就算了，最多再提醒一句。"""
    number, path = number_of(marked(name, str(function), arguments if isinstance(arguments, dict) else {})), config.user_dir() / USED
    with contextlib.suppress(OSError, config.Problem), alone(path.with_name(USED + '.lock')):   # 排上队才读：别的进程正换上新的一份时，读不出来
        if number in unheard(work):
            keep(path, dict(config.read_json(path, {}), **{config.project_key(work) + UNHEARD: [n for n in unheard(work) if n != number]}))


def read_book():
    try:
        book = config.read_json(config.user_dir() / USED, {})
    except config.Problem as error:
        if not isinstance(error.__cause__, ValueError):
            raise OSError from error
        book = {}   # 格式损坏和缺账一样，由窗口核对每一笔
    return {k: v for k, v in book.items() if isinstance(v, list)} if isinstance(book, dict) else {}


def unheard(work):
    return read_book().get(config.project_key(work) + UNHEARD, [])


def number_of(asks):
    """问话末尾那个记号里的数。"""
    return asks[:-1].rsplit(' ', 1)[1]


def card(name, function, work, arguments):
    """这一次摆给用户的整句：同一单上一次没等到回话的，开头先说可能已经扣过。用户答应的必须就是这一句。"""
    asks = question(name, function, arguments)
    return AGAIN * (number_of(asks) in unheard(work)) + asks


def keep(path, book):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(book, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)


def _check(name, function, work, row, arguments, take):
    plain, said = question(name, function, arguments), answers(work)
    path, book, key = config.user_dir() / USED, read_book(), config.project_key(work)
    used = [u for u in book.get(key, []) if isinstance(u, str)]
    pending, number = book.get(key + UNHEARD, []), number_of(plain)
    asks = AGAIN * (number in pending) + plain
    order, last = ordered(row, function, arguments, work, said)
    if isinstance(last, str):
        return f'{name} 的 {function} 会扣用户账号里的积分，这一次和用户点过头的报价单对不上：{last}。照登记的那一单改好再调；要改内容就重新 gen quote、再问用户。'
    if order:   # 同一个键、同样的参数再交，对方只会找回原来那一单，不会再扣：没拿到回话时可以重试
        order += ' ' + hashlib.sha256(json.dumps(arguments, sort_keys=True).encode('utf-8')).hexdigest()
        if order in used and b':' not in KEY:
            return None
        if not last['sure']:
            return REWORDED.format(name=name, function=function, quote=last['quote'])
    elif function in ((service(row).get('mcp') or {}).get('submit') or {}).values():   # 能报价的不走问话这条路
        return ORDER.format(name=name, function=function)
    else:
        said = [r for r in said if not yes(r['said']) or ours(work, r)]   # 没有签名的答应当它没有；说了不的，谁记的都算
        start = f'（{name} 扣积分 {function}'
        last = next((r for r in reversed(said) if start + ' ' in r['asked'] or start + '）' in r['asked']), None)   # 这个函数最近一次问答，不管问的是哪一单：后来说了不，前面的答应就不算
        if last and last.get('q') is not None and yes(last['said']):   # 同一张卡点了两次「好」还是一份答应，认头一次的：头一次可能说没交成，其实已经交进来、用掉了
            last = next(r for r in said if r.get('q') == last['q'] and r['asked'] == last['asked'] and yes(r['said']))
    mark = f'{last.get("id")}@{last["t"]}' if last else ''
    here = asking(work, number)

    def ask(uncertain=False):
        if order:
            return (f'用户的这次答应已经用掉了，{name} 的 {function} 这次不调。先查原来那一单的进度。上一单可能已经扣了积分，'
                    f'要再出就用 ask owner 重新问用户，问题末尾带上（报价单 {last["quote"]}），同意后用 gen submit {last["quote"]} --again。')
        text = AGAIN + plain if uncertain else asks
        here.parent.mkdir(parents=True, exist_ok=True)
        here.write_text(json.dumps(dict(text=text), ensure_ascii=False), encoding='utf-8')
        return ASK.format(name=name, function=function, question=text)

    if not last or not yes(last['said']) or not order and last['asked'] not in (asks, AGAIN + plain):
        return ask()
    # 同一笔登记和参数，账上和窗口都还认得，才是找回原单。账少了一笔时不凭旧答复再调。
    token = 'call:' + last['mac']
    amount = (int(hashlib.sha256(order.encode()).hexdigest()[:16], 16) or 1) if order else 1
    if mark in used or order and order in used:
        if order and order in used and mark in used and take:
            try:
                if take(KEY.decode(), token, amount, amount):
                    return None
            except OSError:
                pass
        return ask()
    if mark in SPENT.get(key, ()):
        return ask(True)
    book[key] = used + [mark]
    if not order:
        book[key + UNHEARD] = [n for n in pending if n != number] + [number]
    keep(path, book)   # 落盘以后再等窗口确认。没收到回执也不撤销，不发单。
    SPENT.setdefault(key, set()).add(mark)
    try:
        if b':' in KEY and (not take or not take(KEY.decode(), token, 0, amount)):
            return ask(True)
    except OSError:
        return '没能和小薇窗口或后台服务核对这次同意有没有用过，这次没有提交。请重新打开软件再问用户。\n' + ask(True)
    if order:   # 只有窗口也确认了，才留下原样找回的凭据
        book[key].append(order)
        keep(path, book)
    with contextlib.suppress(OSError):
        here.unlink(missing_ok=True)
    return None
