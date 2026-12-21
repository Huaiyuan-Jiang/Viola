"""Is an API key good, before it is kept: asked of the vendor the cheapest way it allows. Most vendors answer for free (their model list,
their balance, what is left of a plan); two only answer by a one-word reply (GLM metered, MiniMax metered), sent as short as it goes.

check(preset_id, key) -> {ok: True} or {ok: False, code, why}. code is one the first-run guide knows:
bad-key, wrong-kind, no-balance, offline, unreachable. why is one plain sentence for the user. A right plan key whose window is spent
right now is {ok: True, code: 'used-up', why, resets_at}: kept, and the user told about when it works. The key never appears in what comes back,
in an error, or anywhere on disk: it only goes to the vendor's own address in the request's header.
"""
import http.client
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from tools.routes_loader import near


class Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):   # a redirect answered as it is: the key in the header never follows it elsewhere
        return None


DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}), Stay())   # this computer and the local network: no proxy
PUBLIC = urllib.request.build_opener(Stay())   # the rest through the proxy set here, if any; a redirect never takes the key elsewhere either

TIMEOUT = 15
ONE = [dict(role='user', content='1')]
GLM = 'https://open.bigmodel.cn/api'
NAMES = {'zhipu-coding': '智谱', 'zhipu-api': '智谱', 'minimax-plan': 'MiniMax', 'minimax-api': 'MiniMax', 'kimi-code': 'Kimi', 'kimi-api': 'Kimi',
         'deepseek-api': 'DeepSeek', 'codebuddy': 'CodeBuddy'}
# What it may cost: GLM and MiniMax metered have no free way to see a balance, so one request with one word out (max_tokens 1) is sent.
COST = {'zhipu-api': '一次约十几个计费单位（glm-5.3-flash），不到 0.001 元', 'minimax-api': '一次约十几个计费单位（MiniMax-M3.1-Flash），不到 0.001 元'}
PROBES = (('www.baidu.com', 443), ('www.qq.com', 443), ('223.5.5.5', 53))   # any of them answering: this computer is online


def request(method, url, key, body=None, auth='bearer'):
    """(status, parsed JSON or {}) of one call, or raises OSError when nothing answered. The key goes in the header only."""
    headers = {'Content-Type': 'application/json', 'User-Agent': 'viola-keycheck'}
    headers.update({'Authorization': 'Bearer ' + key} if auth == 'bearer' else {'x-api-key': key, 'anthropic-version': '2023-06-01'})
    data = json.dumps(body).encode('utf-8') if body is not None else None
    # a relay on this computer or the local network is asked directly, never through a proxy set for the internet
    send = (DIRECT if near(urllib.parse.urlsplit(url).hostname) else PUBLIC).open
    try:
        with send(urllib.request.Request(url, data=data, method=method, headers=headers), timeout=TIMEOUT) as answer:
            status, raw = answer.status, answer.read(65536)
    except urllib.error.HTTPError as error:
        status, raw = error.code, error.read(65536)
    except (urllib.error.URLError, TimeoutError, ConnectionError, socket.timeout, http.client.HTTPException) as error:   # HTTPException: an answer that is not HTTP
        raise OSError('no answer') from error
    try:
        parsed = json.loads(raw.decode('utf-8', 'replace'))
    except ValueError:
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}


def online():
    """Does anything well known answer this computer? Asked only after a vendor did not. When only fakes run (tests, the window's own
    checks) nothing outside this computer is knocked on: taken as yes."""
    if os.environ.get('CREATOR_FAKE_ONLY') == '1':
        return True
    def knock(host):
        try:
            socket.create_connection(host, timeout=3).close()
            return True
        except OSError:
            return False
    with ThreadPoolExecutor(len(PROBES)) as pool:
        return any(pool.map(knock, PROBES))


class Answer(Exception):
    """The verdict, raised from inside a check as soon as it is known. resets: when a used-up plan is back (seconds since 1970)."""
    def __init__(self, code, resets=None):
        super().__init__(code)
        self.code, self.resets = code, resets


REMAINS = 'https://www.minimax.cn/v1/token_plan/remains'   # free for a plan key: what is left of its windows, and when each ends


def plan_left(key, answer=None):
    """A MiniMax plan's windows as its own page tells them: (used up now, when it is back in seconds since 1970 or None), or None when
    the page cannot be read. A window at 0 percent ends at its end_time (the 5-hour one) or weekly_end_time; the later of those is when
    work can go on. Only the text models' row counts (model_name general), the one any program here spends."""
    try:
        status, body = answer or request('GET', REMAINS, key)   # answer: the page as a caller already read it
    except OSError:
        return None
    rows = [r for r in body.get('model_remains') or [] if isinstance(r, dict) and r.get('model_name') == 'general']
    if status != 200 or code_of(body) not in ('', '0') or not rows:
        return None
    ends = [r[end] / 1000 for r in rows for left, end in (('current_interval_remaining_percent', 'end_time'), ('current_weekly_remaining_percent', 'weekly_end_time'))
            if r.get(left) == 0 and isinstance(r.get(end), (int, float)) and not isinstance(r.get(end), bool)]
    return (True, max(ends)) if ends else (False, None)


LEFT = {'minimax-plan': plan_left}   # presets whose own page says when a used-up window is back


def clock(when, now=None):
    """A reset time as people say it: 23:00 within the next day, 1 月 5 日 08:00 further off. None for a time this computer's clock
    cannot show (year 9999, before 1970 on Windows): the vendor's page said something odd, and the key is still right."""
    try:
        at = time.localtime(when)
    except (OverflowError, OSError, ValueError):
        return None
    near = when - (time.time() if now is None else now) < 20 * 3600
    return f'{at.tm_hour:02d}:{at.tm_min:02d}' if near else f'{at.tm_mon} 月 {at.tm_mday} 日 {at.tm_hour:02d}:{at.tm_min:02d}'


def code_of(body):
    """A vendor's own error code, as text: GLM {"error": {"code": "1113"}}, MiniMax {"base_resp": {"status_code": 1004}}."""
    error = body.get('error') if isinstance(body.get('error'), dict) else {}
    base = body.get('base_resp') if isinstance(body.get('base_resp'), dict) else {}
    return str(error.get('code') or base.get('status_code') or '')


def judged(status, body, *, plan=False):
    """The usual reading of an answer: 401 and 403 a key that is not right, 402 no money, 5xx nobody home."""
    if status in (401, 403):
        raise Answer('bad-key')
    if status == 402:
        raise Answer('no-balance')
    if status >= 500:
        raise Answer('unreachable')
    return status, body


def glm(key, plan):
    judged(*request('GET', f'{GLM}/paas/v4/models', key))   # free: says whether the key is one of theirs, not which kind
    status, body = request('POST', f'{GLM}/{"coding/" if plan else ""}paas/v4/chat/completions', key,
                           dict(model='glm-5.3-flash', messages=ONE, max_tokens=1))
    code = code_of(body)
    if code in ('1000', '1001', '1003', '1005') or status in (401, 403):
        raise Answer('bad-key')
    if code == '1315':   # a key of their enterprise plan
        raise Answer('wrong-kind')
    if code in ('1113', '1309', '1311', '1314'):   # in arrears, plan expired, plan without this model, enterprise plan over
        raise Answer('no-balance')
    if status >= 500:
        raise Answer('unreachable')
    # 200, a limit of the moment (1302, 1305, 1308, 1310, 1316, 1317): the key and the plan are both there


def minimax(key, plan):
    if key.startswith('sk-api-' if plan else 'sk-cp-'):
        raise Answer('wrong-kind')
    judged(*request('GET', 'https://api.minimax.cn/v1/models', key))
    if plan:
        status, body = judged(*request('GET', 'https://www.minimax.cn/v1/token_plan/remains', key))
        code = code_of(body)
        if code in ('1004', '2049'):
            raise Answer('bad-key')
        if status == 200 and code in ('', '0') and not body.get('model_remains'):
            raise Answer('no-balance')
        left = plan_left(key, (status, body))
        if left and left[0]:   # the key is right; this stretch of the plan is spent
            raise Answer('used-up', left[1])
        return
    status, body = judged(*request('POST', 'https://api.minimax.cn/v1/chat/completions', key,
                                   dict(model='MiniMax-M3.1-Flash', messages=ONE, max_tokens=1)))
    code = code_of(body)
    if code in ('1004', '2049'):
        raise Answer('bad-key')
    if code == '1008':   # insufficient balance
        raise Answer('no-balance')


def kimi(key, plan):
    mine, other = (('https://api.kimi.com/coding/v1/usages', 'https://api.moonshot.cn/v1/models') if plan else
                   ('https://api.moonshot.cn/v1/users/me/balance', 'https://api.kimi.com/coding/v1/models'))
    status, body = request('GET', mine, key)
    if plan and status == 404:   # their usage page is not in the docs; the model list is the fallback
        status, body = request('GET', 'https://api.kimi.com/coding/v1/models', key)
    if status in (401, 403):   # one of the other kind: a member's key given as pay-as-you-go, or the reverse
        raise Answer('wrong-kind' if request('GET', other, key)[0] == 200 else 'bad-key')
    judged(status, body)
    data = body.get('data') if isinstance(body.get('data'), dict) else {}
    if not plan and isinstance(data.get('available_balance'), (int, float)) and data['available_balance'] <= 0:
        raise Answer('no-balance')


def deepseek(key, plan):
    status, body = judged(*request('GET', 'https://api.deepseek.com/user/balance', key))
    if status != 200 or not isinstance(body, dict) or type(body.get('is_available')) is not bool:
        raise Answer('unreachable')
    if not body['is_available']:
        raise Answer('no-balance')


CHECKS = {'zhipu-coding': (glm, True), 'zhipu-api': (glm, False), 'minimax-plan': (minimax, True), 'minimax-api': (minimax, False),
          'kimi-code': (kimi, True), 'kimi-api': (kimi, False), 'deepseek-api': (deepseek, False)}


def say(code, preset_id, plan, resets=None):
    name = NAMES.get(preset_id, '服务商')
    head, mid = (name + ' ', f' {name} ') if name.isascii() else (name, name)   # a space between an English name and Chinese, as everywhere on screen
    if code == 'bad-key':
        return f'{head}说这个 API Key 不对，可能复制漏了几个字，或者已经删掉了。重新复制一个再试。'
    if code == 'wrong-kind':
        if preset_id.startswith('kimi'):
            return ('这是 Kimi 开放平台按量付费的 API Key。Kimi 会员要用 Kimi Code 控制台里新建的那个。' if plan else
                    '这是 Kimi 会员（Kimi Code）的 API Key。按量付费要用 Kimi 开放平台的 API Key。')
        return '这是按量付费的 API Key，套餐要用套餐专用的那个。' if plan else '这是套餐专用的 API Key，按量付费要用普通的那个。'
    if code == 'no-balance':
        return (f'API Key 是对的，但这个账号现在没有能用的套餐，可能没买或者过期了。去{mid}网站买好再试。' if plan else
                f'API Key 是对的，但账户里没有余额了。去{mid}网站充值以后再试。')
    if code == 'offline':
        return '连不上网，测不了这个 API Key。'
    if code == 'used-up':
        at = clock(resets) if resets else None
        return (f'API Key 是对的，但这个套餐这段时间的额度已经用完了，大约 {at} 恢复。Key 已经存好，到时候就能用。' if at else
                'API Key 是对的，但这个套餐这段时间的额度已经用完了。Key 已经存好，额度恢复以后就能用。')
    return f'{head}那边没有回应，过几分钟再试。'


def check(preset_id, key):
    """{ok: True} when the vendor takes the key; else {ok: False, code, why}. A preset without a way to ask counts as not checked."""
    if preset_id not in CHECKS:
        return dict(ok=False, code='unchecked', why='')
    run, plan = CHECKS[preset_id]
    try:
        run(key, plan)
        return dict(ok=True)
    except Answer as verdict:
        code, resets = verdict.code, verdict.resets
    except OSError:
        code, resets = ('unreachable' if online() else 'offline'), None
    if code == 'used-up':   # a right key: kept, and the user told when it works
        return dict(ok=True, code=code, why=say(code, preset_id, plan, resets), **({'resets_at': resets} if resets else {}))
    return dict(ok=False, code=code, why=say(code, preset_id, plan))
