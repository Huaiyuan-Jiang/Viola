"""A custom subscription (a relay's address and a key) tried before it is kept: which of the ways of talking it takes (OpenAI's
chat completions, Anthropic's messages, or OpenAI's Responses, the only one some relays still answer), the models it lists, and one very short message sent to the model, so that 已启用 is said only of
one that answered. The user only types an address and a key; which way it talks is found here, and a relay works the same as a vendor's own line.

probe(address, key, model='', protocol='') -> {ok, code, why, protocol, base_url, auth, models, model}
  code: ok, busy (it answered that it is busy: key, model and address are right), pick-model (it lists models, none was named),
  bad-address (nothing answers there, or not over https; http only to this computer or the local network), offline, bad-key, bad-model, no-balance, not-api (it answers, neither way)
  wrong-protocol (the way the user chose is not the one it takes; the other one is), unreachable (its own error, 5xx).
  why: one fixed sentence for the user. base_url is what the program is given for that way. The key goes only to that address
  in a header; it never comes back, nor any of the relay's own words.
"""
import os
import re
import socket
import urllib.request
from urllib.parse import urlsplit

from tools import key_check
from tools.routes_loader import near, user_url

PROTOCOLS = ('openai-chat', 'anthropic', 'openai-responses')
HELLO = '1'   # what is sent: one character, one token back at most
WHY = {   # 原样给用户看
    'ok': '试发通过，这家能用。',
    'busy': '服务地址、API Key 和模型名都对，只是服务商这会儿太忙，过一会儿再试就行。',
    'pick-model': '已连上，请从列表里选一个模型再试。',
    'need-model': '已连上，但列不出可选模型，请手动填上模型名再试。',
    'bad-address': '连不上这个服务地址，或地址格式不对，请核对地址后再试。',
    'offline': '这台电脑现在没联网，暂时试不了。请检查网络后再试。',
    'bad-key': '服务地址是对的，但这个 API Key 没通过验证。请重新核对或复制后再试。',
    'bad-model': '服务地址和 API Key 都对，但这家没有这个模型。请换一个模型名再试。',
    'no-balance': '服务地址和 API Key 都对，但账户余额或额度不够了。请到服务商后台查看后再试。',
    'not-api': '这个地址有回应，但既不是 OpenAI 兼容接口，也不是 Anthropic 兼容接口。请检查地址有没有少写或多写一段，比如 /v1。',
    'wrong-protocol': '当前接口格式和这家不匹配，换成另一种接口格式再试。',
    'unreachable': '服务商那边暂时出错，过几分钟再试。',
    'unchecked': '',
}
RANK = ('ok', 'busy', 'bad-model', 'pick-model', 'need-model', 'no-balance', 'bad-key', 'unreachable', 'not-api', 'bad-address')   # the more it says, the earlier
MODEL_WORDS = re.compile(r'model|模型|channel|渠道|distributor', re.I)
NO_MODEL_WORDS = re.compile(r'not (?:found|exist|support|available)|does not exist|no available|unknown|invalid|无效|不存在|不支持|无可用', re.I)
MONEY_WORDS = re.compile(r'quota|balance|insufficient|credit|余额|额度', re.I)


AUTHS = {'openai-chat': ('bearer',), 'anthropic': ('bearer', 'x-api-key'), 'openai-responses': ('bearer',)}


def address(value):
    """The address as given: https, or http to this computer or the local network (routes_loader.user_url)."""
    return user_url(str(value or '').strip().rstrip('/'))


def here(value):
    """This computer only (localhost, 127.x): the only relay tried when only fakes run (tests, the window's own checks). Their fakes listen
    here; a relay on the local network is a real one, and the key would go to it."""
    try:
        host = urlsplit(address(value)).hostname
    except ValueError:
        return False
    return host == 'localhost' or (near(host) and host.startswith('127.'))


def knocks(value):
    """Does anything answer at that host at all (5 seconds), so a wrong address is told at once, not after every way timed out."""
    parts = urlsplit(value)
    if not near(parts.hostname) and urllib.request.getproxies().get(parts.scheme) and not urllib.request.proxy_bypass(parts.hostname):
        return True   # a proxy carries it (as most here have one): only a request through it can tell; a direct knock would say nothing answers
    try:
        socket.create_connection((parts.hostname, parts.port or (443 if parts.scheme == 'https' else 80)), timeout=5).close()
        return True
    except OSError:
        return False


def roots(value, protocol):
    """Where to knock for this way: the address with what people paste after it taken off, with /v1 added when it has no version."""
    base = re.sub(r'/(?:chat/completions|completions|messages|models|responses)$', '', value)
    if protocol == 'anthropic':
        base = re.sub(r'/v1$', '', base)
        return [base]   # the program adds /v1/messages itself
    return [base] if re.search(r'/v\d+[a-z0-9]*$', base) or urlsplit(base).path.count('/') > 2 else [base, base + '/v1']


def error_text(body):
    error = body.get('error')
    return str(error.get('message') or error.get('type') or '') if isinstance(error, dict) else str(error or body.get('message') or '')


def listed(protocol, root, key, auth):
    """(status, [model ids]) of its model list, or (None, []) when nothing answered."""
    url = f'{root}/v1/models' if protocol == 'anthropic' else f'{root}/models'
    try:
        status, body = key_check.request('GET', url, key, auth=auth)
    except OSError:
        return None, []
    data = body.get('data')
    names = [m['id'] for m in data if isinstance(m, dict) and isinstance(m.get('id'), str)] if isinstance(data, list) else []
    return status, names


def said(protocol, root, key, auth, model):
    """The code of one very short message to the model."""
    if protocol == 'anthropic':
        url, body = f'{root}/v1/messages', dict(model=model, max_tokens=1, messages=[dict(role='user', content=HELLO)])
    elif protocol == 'openai-responses':   # 16: the fewest tokens out OpenAI's own Responses takes
        url, body = f'{root}/responses', dict(model=model, max_output_tokens=16, input=HELLO)
    else:
        url, body = f'{root}/chat/completions', dict(model=model, max_tokens=1, messages=[dict(role='user', content=HELLO)])
    try:
        status, answer = key_check.request('POST', url, key, body, auth=auth)
    except OSError:
        return 'bad-address'
    text = error_text(answer)
    if status == 200:
        right = (answer.get('choices') if protocol == 'openai-chat' else isinstance(answer.get('output'), list) or answer.get('object') == 'response'
                 if protocol == 'openai-responses' else (answer.get('content') is not None or answer.get('type') == 'message'))
        return 'ok' if right else 'not-api'
    if status in (401, 403):
        return 'bad-model' if MODEL_WORDS.search(text) and NO_MODEL_WORDS.search(text) else 'bad-key'
    if status == 402 or (status == 429 and MONEY_WORDS.search(text)):
        return 'no-balance'
    if status == 429:
        return 'busy'
    if MODEL_WORDS.search(text) and (NO_MODEL_WORDS.search(text) or status in (400, 404, 422)):
        return 'bad-model'
    if status in (404, 405) or not answer:
        return 'not-api'
    return 'unreachable' if status >= 500 else 'not-api'


def one_way(protocol, value, key, model):
    """What this way says: (code, root, auth, models)."""
    best = ('bad-address', None, 'bearer', [])
    for root in roots(value, protocol):
        for auth in AUTHS[protocol]:
            status, names = listed(protocol, root, key, auth)
            if status is None:
                continue
            if status in (401, 403) and auth == 'bearer' and protocol == 'anthropic':
                continue   # Anthropic's own takes its key as x-api-key
            if not model:
                code = 'pick-model' if status == 200 and names else 'bad-key' if status in (401, 403) else 'need-model' if status == 200 else 'not-api'
                found = (code, root, auth, names)
            else:
                code = said(protocol, root, key, auth, model)
                found = (code, root, auth, names)
                if code == 'bad-key' and auth == 'bearer' and protocol == 'anthropic':
                    continue
            if RANK.index(found[0]) < RANK.index(best[0]):
                best = found
            if best[0] in ('ok', 'busy'):
                return best
    return best


def probe(value, key, model='', protocol='', list_only=False):
    if os.environ.get('CREATOR_FAKE_ONLY') == '1' and not here(value):
        return dict(verdict('ok'), code='unchecked', why='')   # only fakes run: nothing outside this computer is asked
    try:
        value = address(value)
    except ValueError:
        return verdict('bad-address')
    model = str(model or '').strip()
    if not knocks(value):
        return verdict('bad-address' if key_check.online() else 'offline')
    first = protocol if protocol in PROTOCOLS else ('anthropic' if 'anthropic' in value.lower() or model.lower().startswith('claude') else 'openai-chat')
    ways = [first] + [p for p in PROTOCOLS if p != first]
    seen = {}
    for way in ways:
        seen[way] = one_way(way, value, key, model)
        if seen[way][0] in ('ok', 'busy', 'pick-model'):
            break
    way = min(seen, key=lambda w: RANK.index(seen[w][0]))
    code, root, auth, names = seen[way]
    if code == 'pick-model' and not list_only:   # list_only: the user has not picked a model, so nothing is sent to one. A model list looks the same both ways (/v1/models): which way it talks is known only once it answers
        found = next(((w, r, a) for w in ways for r in roots(value, w) for a in AUTHS[w] if said(w, r, key, a, names[0]) in ('ok', 'busy', 'no-balance')), None)
        way, root, auth = found or ('', root, auth)
    if code == 'bad-address' and not key_check.online():
        code = 'offline'
    if protocol in PROTOCOLS and way != protocol and code in ('ok', 'busy', 'pick-model'):
        return dict(verdict('wrong-protocol'), protocol=way, base_url=root, auth=auth, models=names[:200], model=model)
    if list_only and not model and protocol not in PROTOCOLS:   # nothing was sent, so which way it talks was only guessed: never told as found out, the user picks it
        way = ''
    return dict(verdict(code), protocol=way if root and way else '', base_url=root or '', auth=auth, models=names[:200], model=model)


def verdict(code):
    return dict(ok=code in ('ok', 'busy'), code=code, why=WHY[code], protocol='', base_url='', auth='bearer', models=[], model='')
