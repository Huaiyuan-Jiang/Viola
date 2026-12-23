"""Load shipped route presets and resolve model capabilities without starting a model."""
from functools import lru_cache
import ipaddress
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

PRESETS = Path(__file__).resolve().parents[1] / 'presets'
IDENT = re.compile(r'[a-z0-9][a-z0-9-]{0,63}\Z')
MODEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._:+-]{0,127}\Z')
CAPS = frozenset(('text', 'image', 'audio', 'video', 'tools', 'mcp_native', 'streams', 'steers'))
# Each program a route runs on and the protocols it speaks to a vendor. claude_route: Claude Code taking the key from the software's
# vault; the others take it in their own process environment only (tools/key_routes.py), never in their settings.
CHANNELS = {'claude_route': {'anthropic'}, 'opencode': {'openai-chat', 'anthropic'}, 'dsh': {'openai-chat', 'anthropic'},
            'mcode': {'anthropic', 'openai-chat'}, 'codebuddy': {'codebuddy'}}
CHANNEL_FIELDS = {'harness', 'protocol', 'base_url', 'auth', 'env', 'source'}
CHANNEL_MORE = {'provider', 'extra'}   # provider: the program's own name for this vendor (OpenCode's built-in one, dsh's line); extra: its settings for the line
ENV_NAME = re.compile(r'[A-Z][A-Z0-9_]{1,40}\Z')
PRESET_FIELDS = {'version', 'id', 'title', 'billing', 'key_page', 'channels', 'prefer', 'models', 'sources', 'notes', 'quota', 'errors', 'key_prefixes'}


def require(condition, message='订阅配置的格式有误。'):
    if not condition:
        raise ValueError(message)


def https_url(value, *, document=False):
    """A base URL may not carry credentials or query parameters."""
    try:
        parsed = urlsplit(value)
        path_chars = r'(?:[A-Za-z0-9._~/-]|%[0-9A-Fa-f]{2})*' if document else r'[A-Za-z0-9._~/-]*'
        require(isinstance(value, str) and value.isascii() and
                re.fullmatch(r'https://[A-Za-z0-9.-]+(?::[0-9]+)?(?:/' + path_chars + r')?', value)
                and parsed.hostname and '..' not in parsed.hostname and parsed.port != 0)
        require(not any(part in ('.', '..') for part in parsed.path.split('/')))
    except (TypeError, ValueError, AttributeError):
        raise ValueError('请填写 HTTPS 地址，地址里不能带账号、密钥或参数。') from None
    return value.rstrip('/')


# Where a relay the user gave may be reached over plain http (a relay on another computer at home, http://<LAN IP>:<port>/v1, was
# refused): this computer and the local network, written as an address (never a name, which anyone's DNS could point anywhere).
NEAR = tuple(ipaddress.ip_network(n) for n in ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16', '100.64.0.0/10'))   # 100.64/10: Tailscale and the like
ADDRESS = '公网地址请以 https 开头，本机或局域网可用 http，地址里不能带账号、密钥或参数。'


def near(host):
    """Is this host this computer or the local network: localhost, or an IPv4 address written out in one of those ranges."""
    if host == 'localhost':
        return True
    try:
        return any(ipaddress.IPv4Address(host) in net for net in NEAR)
    except ValueError:   # a name, a number alone, 0x7f.1, 127.1, leading zeros: never taken as near
        return False


def user_url(value):
    """An address the user gave (a custom relay): https, or http to this computer or the local network only. Credentials and query
    parameters are refused either way (the rules of https_url, applied to the same address over https)."""
    try:
        if isinstance(value, str) and value.startswith('http://'):
            rest = https_url('https://' + value[7:])[8:]
            require(near(urlsplit('http://' + rest).hostname))
            return 'http://' + rest
        return https_url(value)
    except ValueError:
        raise ValueError(ADDRESS) from None


def plain(value, depth=0):
    """A program's settings for a line: names, numbers and switches only, nothing named like where a key goes."""
    if isinstance(value, dict):
        return depth < 4 and all(isinstance(k, str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,40}', k) and 'key' not in k.lower()
                                 and plain(v, depth + 1) for k, v in value.items())
    return type(value) in (bool, int) or isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9._-]{0,64}', value) is not None


LEVELS = ('low', 'medium', 'high', 'xhigh', 'max')   # a thinking level a user may pick, low to high; none of them turns thinking off


SAYS = ('opencode', 'dsh')


def said_to(said, program):
    """The words a preset has for asking this program's requests to think: True (the program's own), those its vendor writes, or None."""
    say = (said or {}).get('say')
    return say.get(program) if isinstance(say, dict) else say


def thinking_said(value):
    """What a preset says of a model's thinking: False (the model has none, so nothing about it is ever sent), or {levels: the ones its vendor
    takes, default: the one it uses when none is named ('' when it has no levels), say: true where a request that says nothing about
    thinking gets none (or its vendor does not write what it gets), so it is always asked for; or {program: words}, the very ones its vendor writes
    for that program, and nothing on any other (SAYS: the programs that can be told them; dsh sends no more than the type)}."""
    if value is False:
        return True
    if isinstance(value, dict) and isinstance(say := value.get('say'), dict):
        if not say or not all(p in SAYS and isinstance(w, dict) and w.get('type') in ('enabled', 'adaptive') and w.keys() <= {'type', 'budgetTokens'}
                              and type(w.get('budgetTokens', 1)) is int and w.get('budgetTokens', 1) > 0 and (p != 'dsh' or w == dict(type='enabled')) for p, w in say.items()):
            return False
        value = dict(value, say=True)
    return (isinstance(value, dict) and {'levels', 'default'} <= value.keys() <= {'levels', 'default', 'say'} and value.get('say', True) is True
            and isinstance(value['levels'], list) and value['levels'] == [lv for lv in LEVELS if lv in value['levels']]
            and (value['default'] in value['levels'] if value['levels'] else value['default'] == ''))


def validate_preset(item, *, channels=CHANNELS):
    require(isinstance(item, dict) and item.keys() == PRESET_FIELDS and type(item['version']) is int and item['version'] == 1)
    require(isinstance(item['id'], str) and IDENT.fullmatch(item['id']))
    require(all(isinstance(item[k], str) for k in ('title', 'billing', 'prefer', 'notes', 'quota')) and item['title'].strip())
    require(item['billing'] in ('plan', 'metered') and isinstance(item['errors'], dict)
            and all(isinstance(k, str) and v in ('quota', 'bad_request', 'channel') for k, v in item['errors'].items()))
    prefixes = item['key_prefixes']
    require(isinstance(prefixes, list) and all(isinstance(p, str) and re.fullmatch(r'[A-Za-z0-9-]{2,16}', p) for p in prefixes))
    https_url(item['key_page'], document=True)
    require(isinstance(item['sources'], list) and item['sources'])
    for source in item['sources']:
        https_url(source, document=True)
    require(isinstance(item['channels'], list) and item['channels'])
    seen = set()
    for channel in item['channels']:
        require(isinstance(channel, dict) and CHANNEL_FIELDS <= channel.keys() <= CHANNEL_FIELDS | CHANNEL_MORE)
        protocol, harness = channel['protocol'], channel['harness']
        require(isinstance(protocol, str) and isinstance(harness, str) and protocol in channels.get(harness, ())
                and harness not in seen and channel['source'] in item['sources'])
        require(channel['auth'] in (('bearer', 'x-api-key') if protocol == 'anthropic' else ('bearer',)))
        if harness == 'claude_route':
            require(channel['env'] == {'base_url': 'ANTHROPIC_BASE_URL',
                                       'api_key': 'ANTHROPIC_API_KEY' if channel['auth'] == 'x-api-key' else 'ANTHROPIC_AUTH_TOKEN'})
        else:   # only the name of the variable a program reads its key from, never a key
            require(isinstance(channel['env'], dict) and channel['env'].keys() <= {'api_key'}
                    and all(isinstance(v, str) and ENV_NAME.fullmatch(v) for v in channel['env'].values()))
        require('provider' not in channel or isinstance(channel['provider'], str) and IDENT.fullmatch(channel['provider']))
        require('extra' not in channel or plain(channel['extra']))
        https_url(channel['base_url'])
        seen.add(harness)
    require(item['prefer'] in seen and isinstance(item['models'], list) and item['models'])
    seen.clear()
    for model in item['models']:
        require(isinstance(model, dict) and {'id', 'caps'} <= model.keys() <= {'id', 'caps', 'thinking'} and thinking_said(model.get('thinking', False)))
        name, caps = model['id'], model['caps']
        require(isinstance(name, str) and MODEL.fullmatch(name) and name.casefold() not in seen)
        require(isinstance(caps, list) and all(isinstance(c, str) and c in CAPS for c in caps) and 'text' in caps)
        seen.add(name.casefold())
    return item


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _retired_preset(raw, stem):
    """A full, valid preset file left behind from an older version whose own preferred harness and self-named protocol were removed."""
    if not isinstance(raw, dict):
        return False
    prefer = raw.get('prefer')
    channels = raw.get('channels')
    if not (isinstance(prefer, str) and IDENT.fullmatch(prefer) and prefer not in CHANNELS and isinstance(channels, list)):
        return False
    if not any(isinstance(c, dict) and c.get('harness') == prefer and c.get('protocol') == prefer for c in channels):
        return False
    validate_preset(raw, channels={**CHANNELS, prefer: {prefer}})
    require(stem == raw['id'])
    return True


def load_presets(root=PRESETS):
    result = {}
    for path in sorted((root / 'routes').glob('*.json')):
        raw = read(path)
        if _retired_preset(raw, path.stem):
            continue
        item = validate_preset(raw)
        require(path.stem == item['id'])
        result[item['id']] = item
    return result


@lru_cache
def load_families(root=PRESETS):
    data = read(root / 'model_families.json')
    require(isinstance(data, dict) and data.keys() == {'version', 'fallback', 'families'} and data['version'] == 1)
    families = data['families']
    require(isinstance(families, dict) and data['fallback'] in families)
    for name, rule in families.items():
        require(IDENT.fullmatch(name) and rule.keys() - {'region'} == {'match', 'profile', 'caps', 'context_hint'}
                and rule.get('region', '国内') in ('国内', '国外'))   # region: where the model is made, for a domestic job's helpers (optional)
        require(rule['profile'] in (name + '.md', data['fallback'] + '.md') and
                (root / 'model_profiles' / rule['profile']).is_file())
        require(isinstance(rule['match'], list) and (not rule['match']) == (name == data['fallback']))
        for pattern in rule['match']:
            re.compile(pattern, re.I)
        require(rule['caps'].keys() == CAPS and all(type(v) is bool for v in rule['caps'].values()))
        require(isinstance(rule['context_hint'], str) and rule['context_hint'])
    return data


def model_info(model, *, preset=None, root=PRESETS):
    """The route's exact model declaration overrides family input capabilities."""
    data = load_families(root)
    name = str(model or '').rsplit('/', 1)[-1]
    family = next((family for family, rule in data['families'].items()
                   if any(re.fullmatch(pattern, name, re.I) for pattern in rule['match'])), data['fallback'])
    info = data['families'][family]
    caps = dict(info['caps'])
    declared = next((m for m in (preset or {}).get('models', []) if m['id'].casefold() == name.casefold()), None)
    if declared:
        caps.update({key: key in declared['caps'] for key in ('text', 'image', 'audio', 'video', 'tools')})
    return dict(family=family, profile=info['profile'], caps=caps, context_hint=info['context_hint'], region=info.get('region'))   # region: 国内、国外 or None (unknown)


# Models that do not think unless told to, in the words their vendor takes, by its address (its documents). For a line the user typed in.
# Only the two addresses and the names their pages list (help.aliyun.com/zh/model-studio: deep-thinking, kimi-api): not the -character ones, nor the dated ones older than the first the pattern takes.
QUIET_MODELS = ((re.compile(r'dashscope(?:-intl)?\.aliyuncs\.com'),
                 re.compile(r'kimi-k2\.[56]|qwen-plus(?:-latest|-2025-(?:04-(?:2[89]|30)|0[5-9]-\d\d|1[0-2]-\d\d)|-202[6-9]-\d\d-\d\d)?'
                            r'|qwen-flash(?:-2025-(?:07-(?:2[89]|3[01])|0[89]-\d\d|1[0-2]-\d\d)|-202[6-9]-\d\d-\d\d)?', re.I), 'enable_thinking'),)


def asked_by(address, model):
    """The word that switches this model's thinking on at this address, or '' when the vendor needs none or is not known."""
    host = urlsplit(str(address)).hostname or ''
    return next((word for where, models, word in QUIET_MODELS if where.fullmatch(host) and models.fullmatch(str(model))), '')


def thinking_of(model, preset):
    """What this vendor's preset says of the model's thinking (thinking_said); None for a model it does not name (a relay of the user's)."""
    name = str(model or '').casefold()
    return next((m.get('thinking') for m in (preset or {}).get('models', []) if m['id'].casefold() == name), None)


def profile_for(model, *, root=PRESETS):
    body = (root / 'model_profiles' / model_info(model, root=root)['profile']).read_text(encoding='utf-8')
    return body.split('## 提示补丁\n', 1)[1].split('\n## 怎么验', 1)[0].strip()
