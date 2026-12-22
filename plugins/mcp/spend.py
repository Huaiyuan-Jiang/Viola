"""会扣用户钱或积分的外部工具（LibTV、即梦、配音这些）：项目放行了也一样，每次调会扣钱的函数前，都要用户答应过这一次。
gen 能报价的（LibTV 出图、出视频、出声音）只认 gen 登记好的那一单：带着它的防重复键来，内容和报价时一样。
别的要用户在窗口里答应一句问话：做什么由成员用大白话写，开头和结尾是固定的，末尾的记号由这次的参数算出，换了参数就不算。

只认软件记在用户文件夹 答复/ 里的用户答复（core/events.py 的 append_answer 写，项目里的 AI 写不到，成员转述的不算），
而且只看这个函数最近一次问答：问的就是这次的参数、答的是答应、还没用过，才放这一次；一次答应只管一次调用，用过的记在用户文件夹的 外部工具_用掉的同意.json。
桥接插件（main.py）和本机启动器的中继（tools/mcp_launch.py）调用前都先问这里。
"""
import contextlib
import hashlib
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import config

USED = '外部工具_用掉的同意.json'
KNOWN = config.CATALOG.with_name('mcp_known.json')   # paid：命令、参数、网址里带这些的，是目录里没有、按量收费的服务
SERVICES = Path(__file__).resolve().parents[1] / 'gen' / 'providers'   # 生成插件的服务说明，只当数据读：哪些函数扣钱、防重复键放在哪
FREE = re.compile(r'^(get|list|query|search|describe|check|fetch|read|find)(_|$)|_(status|info|list)$', re.I)   # 只查不做的函数，不问
HEAD, TAIL = '这次要做：', '会扣你账号里的积分，软件报不了价，可以吗？'
TAG = '（{name} 扣积分 {function} {mark}）'
UNDONE = re.compile(r'[?？]|暂|先不|先别|不要?(?:出|做|扣|生成|提交|用)|别(?:出|做|扣|生成|提交|用)|取消|[查看]一?下')   # 中间夹着这些，用户答的「好」就不一定是答应这次扣费
ASK = ('{name} 的 {function} 会扣用户账号里的积分，软件报不了价，软件不让它直接调。先用 ask owner 问用户，照这个样子写：\n' + HEAD + '〔用大白话写清做什么、几份、多长〕。' + TAIL + TAG + '\n'
       '只换〔〕里的话，别的一字不动；里面不带问号，也不写先不做、取消、查一下这类话。用户在窗口里答应以后，用一样的参数再调。参数变了要重新问；一次答应只管一次调用。')
ORDER = ('{name} 的 {function} 会扣用户账号里的积分，要有这一单的报价和用户的答复才能调：先 gen quote 报价，照它给的那一行问用户（里面有用户看不懂的词就换成大白话，模型名和末尾的报价单号留着），用户答应后 gen submit 登记，'
         '再照它给的防重复键、模型、提示词和设置来调。')
MAKES = re.compile(r'^(generate|synthesize|submit|run|render|upscale|extend|design|clone|dub|promote)(_|$)|_(submit|run)$', re.I)   # 服务说明里没列到、名字像要做东西的，也问
WORDS = re.compile(r'(positive|text|main|user|final)?(prompt|text|content|input|script|lyrics)(text)?')   # 参数里放提示词的那一项；negative_prompt 不是
COUNT = re.compile(r'n|.*(count|num|number|batch|quantity|copies|samples|amount|times).*|images|videos|outputs')
MEDIA = re.compile(r'(reference|ref|input|source|first|last|start|end)?(image|video|audio|file|asset|media|mask|frame)?s?(ref|url|uri|id|path|key)?s?(type|role)?')   # 参考素材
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


def paid(spec):
    """这个工具会不会扣钱：不会是 None；会就是它在常用工具目录里的那一行，目录里没有的是 {}。
    认的是网址和程序包，不看是从哪儿接进来的：从目录装的、以前从别的软件导入的、自己填的同一家都一样；目录读不到时，从目录装的一律当会扣。
    认不出收不收费的照旧，不拦。"""
    words = ' '.join(w for w in (spec.get('command'), *(spec.get('args') or []), spec.get('url')) if isinstance(w, str)).lower()
    preset, listed = spec.get('preset'), config.read_json(config.CATALOG, None)
    if preset and not isinstance(listed, list):
        return {}
    asks = [p for p in listed or [] if isinstance(p, dict) and p.get('ask_each_call') and (p.get('id') == preset or (urlsplit(p.get('url') or '').hostname or (p.get('args') or ['\n'])[0]).lower() in words)]
    return asks[0] if asks else {} if any(w in words for w in config.read_json(KNOWN, {}).get('paid') or []) else None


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
    单子和答复都读用户文件夹里的（生成台账、答复），项目里的 AI 写不到。"""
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
    asked = [r for r in said if f'（报价单 {job["quote"]}）' in r['asked'] and job['model'] in r['asked'] and r['t'] >= job['at']]
    agreed = next((r for r in asked if r.get('id') == job['approval'].get('answer')), None)
    if job.get('revoked') or not agreed or not yes(agreed['said']) or not yes(asked[-1]['said']):
        return key, '用户没有答应这张报价单，或者后来又说了不'
    return key, '、'.join(changed(job, kinds, arguments)) or agreed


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


def about(asked, tag):
    """这一句问的是不是「做这一次、会扣积分，可以吗」：开头结尾是固定的，中间只写要做什么。"""
    asked = ' '.join(asked.split())
    inside = asked[len(HEAD):-len(TAIL + tag)].strip(' 。')
    return asked.startswith(HEAD) and asked.endswith(TAIL + tag) and len(inside) > 1 and not UNDONE.search(inside)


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


def check(name, function, work, row=None, arguments=None):
    """None：这次可以调（不扣钱，或用掉了一个答应）；不然是给成员的那句话。row 是 paid 给的那一行。"""
    row, arguments, function = row or {}, arguments if isinstance(arguments, dict) else {}, str(function)
    if not charges(row, function, arguments):
        return None
    try:
        with alone(config.user_dir() / (USED + '.lock')):   # 读答复、看用没用过、记下用掉了，是一步
            return _check(name, function, work, row, arguments)
    except OSError:   # 等不到锁，或记不下这次用掉了，就不放：不然同一个答应能用好几次
        return f'软件没能在用户文件夹里记下这次答应，这次不调 {name} 的 {function}。过几秒可以再试一次。'


def _check(name, function, work, row, arguments):
    tag, said = marked(name, function, arguments), answers(work)
    path = config.user_dir() / USED
    book = config.read_json(path, {})
    book = book if isinstance(book, dict) else {}
    key = config.project_key(work)
    used = [u for u in book.get(key) or [] if isinstance(u, str)]
    order, last = ordered(row, function, arguments, work, said)
    if isinstance(last, str):
        return f'{name} 的 {function} 会扣用户账号里的积分，这一次和用户点过头的报价单对不上：{last}。照登记的那一单改好再调；要改内容就重新 gen quote、再问用户。'
    if order:   # 同一个键、同样的参数再交，对方只会找回原来那一单，不会再扣：没拿到回话时可以重试
        order += ' ' + hashlib.sha256(json.dumps(arguments, sort_keys=True).encode('utf-8')).hexdigest()
        if order in used:
            return None
    elif function in ((service(row).get('mcp') or {}).get('submit') or {}).values():   # 能报价的不走问话这条路
        return ORDER.format(name=name, function=function)
    else:
        start = f'（{name} 扣积分 {function}'
        last = next((r for r in reversed(said) if start + ' ' in r['asked'] or start + '）' in r['asked']), None)   # 这个函数最近一次问答，不管问的是哪一单：后来说了不，前面的答应就不算
    mark = f'{last.get("id")}@{last["t"]}' if last else ''
    if order and mark in used:
        return f'用户的这次答应已经用掉了，{name} 的 {function} 这次不调。先查原来那一单的进度；要再出就重新 gen quote、再问用户。'
    if not last or mark in used or not yes(last['said']) or not order and not about(last['asked'], tag):
        return ASK.format(name=name, function=function, mark=tag[:-1].rsplit(' ', 1)[1])
    book[key] = used + [mark] + ([order] if order else [])   # 全留着：丢了哪一条，那句答应就又能用一次
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(book, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)
    return None
