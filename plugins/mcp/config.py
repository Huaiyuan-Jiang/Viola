"""外部工具（MCP）的配置、密钥和禁表：桥接插件和本机启动器（tools/mcp_launch.py）共用这一份。

只读：用户目录的 外部工具.json、外部工具_放行.json，项目里的 .creator/project.json，软件自带的 presets/mcp_deny.json 和 mcp_catalog.json，
Windows 凭据管理器（苹果电脑上是登录钥匙串）里软件自己存的条目。这里不写任何文件，也不写凭据管理器（写入在外壳和启动器里做）。
用户目录只认环境变量 CREATOR_USER_DIR：桌面软件和启动器都会设它。
"""
import ctypes
import fnmatch
import json
import os
import re
import sys
from pathlib import Path

from . import rpc

TOOLS = '外部工具.json'          # 用户在设置里配好的外部工具（外壳写）
SWITCHES = '外部工具_项目开关.json'   # 用户逐个项目的开关：每个项目打开哪几个（软件写在用户文件夹里，项目里的 AI 写不到）
APPROVED = '外部工具_放行.json'   # 用户逐个项目放行的、会写项目外或会调别的 AI 的工具（外壳写）
NAME = re.compile(r'[A-Za-z0-9_-]{1,40}')   # 各家都认得的名字：底座的配置键、mcp__名字__函数
PRESET = Path(__file__).resolve().parents[2] / 'presets' / 'mcp_deny.json'
CATALOG = PRESET.with_name('mcp_catalog.json')   # 设置里「常用外部工具」的目录：每个工具会不会写项目外、会不会调别的 AI
# 会另开 AI、定时运行或给别处发消息的函数：名字里带这些词的一律不给（presets/mcp_deny.json 和用户的 deny_tools 只能再加）
DENY = ('delegate', 'spawn', 'subagent', 'schedule', 'cron', 'send_message', 'thread', 'workflow', 'remote_trigger')
TIMEOUT_S, MAX_CHARS = 100, 20000
PREFIX = 'creator-mcp/'   # 凭据管理器里软件自己的条目都以它开头
CHUNKED = '__CHUNKED__:'
LOGIN_REQUIRED = '请到「设置 > 外部工具（MCP）」登录或重新登录。'
SENSITIVE_KEY = re.compile(r'KEY|TOKEN|SECRET|AUTH|COOKIE|PASSWORD|PASSWD|CREDENTIAL', re.I)
# 一整句请求头写成的一个参数，到令牌前面为止：switch 是写在同一个参数里的开关（--header=），kind 是令牌前面的 Bearer 这类
HEADER_ARG = re.compile(r'(?P<switch>-H=?|--?[a-z][\w.-]*=)?(?P<name>[a-z][\w-]*)\s*:\s*'
                        r'(?P<kind>(?:Bearer|Basic|Token|Api-?Key|Key|Digest|Bot|OAuth|SSWS|Splunk|GenieKey)\s+)?(?=\S)', re.I)


class Problem(Exception):
    """给模型或用户看的一句话：哪里不对、怎么办。"""


def user_dir():
    given = os.environ.get('CREATOR_USER_DIR')
    if not given:
        raise Problem('找不到软件的用户目录（CREATOR_USER_DIR 没有设），外部工具用不了。请在软件里打开项目再试。')
    return Path(given)


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as error:
        raise Problem(f'{Path(path).name} 读不出来（{type(error).__name__}），去软件的「设置 → 外部工具（MCP）」里重新保存一次。') from error


def load():
    """外部工具.json，结构不对就说清楚。servers 里只留名字合规、写法完整的。"""
    given = read_json(user_dir() / TOOLS, {})
    if not isinstance(given, dict):
        raise Problem(f'{TOOLS} 的格式不对，去软件的「设置 → 外部工具（MCP）」里重新保存一次。')
    servers = given.get('servers') if isinstance(given.get('servers'), dict) else {}
    given['servers'] = {name: spec for name, spec in servers.items() if NAME.fullmatch(name) and well_formed(spec)}
    return given


def well_formed(spec):
    if not isinstance(spec, dict):
        return False
    if spec.get('type', 'stdio') == 'stdio':
        return isinstance(spec.get('command'), str) and bool(spec['command']) and all(isinstance(a, str) or isinstance(a, dict) and isinstance(a.get('secret'), str) for a in spec.get('args') or [])
    return spec.get('type') in ('http', 'sse') and isinstance(spec.get('url'), str) and spec['url'].startswith(('http://', 'https://'))


def deny_words(given=None):
    """内置词 + presets/mcp_deny.json + 用户的 deny_tools：只能加，不能减。"""
    words = list(DENY)
    preset = read_json(PRESET, {}) if PRESET.is_file() else {}
    for extra in (preset.get('words') if isinstance(preset, dict) else None, (given or {}).get('deny_tools')):
        words += [w.lower() for w in extra or [] if isinstance(w, str) and w.strip()]
    return list(dict.fromkeys(words))


def denied(name, words):
    """名字含禁词（不分大小写），或合上用户写的通配（如 *publish*）。"""
    low = str(name).lower()
    return any(fnmatch.fnmatchcase(low, w) if any(c in w for c in '*?[') else w in low for w in words)


def risky(spec):
    """会写项目文件夹以外、或会调别的 AI 的工具（按次收费的生成服务也算）：要用户逐个项目放行才启动。
    从常用工具目录装的，也按目录里现在的标记算：目录后来把它标成这一类，早先装好、存着旧标记的也照样要放行。
    目录文件不见了（软件装得不完整）时，从目录装的一律当这一类，宁可多问一次，不让按次收费的工具悄悄启动。"""
    if spec.get('writes_outside') or spec.get('calls_models'):
        return True
    preset = spec.get('preset')
    listed = read_json(CATALOG, None) if preset else []
    if listed is None:
        return True
    return any(isinstance(p, dict) and p.get('id') == preset and bool(p.get('writes_outside') or p.get('calls_models')) for p in listed)


# 这句给 AI 看，AI 照着转告用户
NOT_READY = '外部工具 {name} 还没试过：它第一次用要先下载，下载要一会儿。请用户在「设置 → 外部工具（MCP）」里点它那一行的「现在试一下」，试通以后才能用。'


def ready(spec):
    """能不能交给 AI 用。从别的软件导入的 npx、uvx 工具第一次要先下载，而 AI 调用那条路只等 20 秒，所以导入时打上
    untried，要在设置里（或无头的 mcp-try）试通一次，记号才去掉。别的路子存下的都不带这个记号：设置页接入、添加、编辑本来就要先测通才能存，
    升级前就在配置里的也没有它，照旧能用，不用补记什么。"""
    if spec.get('type', 'stdio') != 'stdio' or not rpc.fetches(spec.get('command')):
        return True
    return spec.get('untried') is not True or isinstance(spec.get('probe'), dict) and spec['probe'].get('ok') is True


def project_key(work):
    return os.path.normcase(os.path.realpath(str(work)))


def revoked(given, kind, name):
    """用户换过这个工具的命令或地址（或者删了、改了名），它以前的放行（approved）、项目开关（switches）就不算数了。外壳把名字记在 外部工具.json 里，
    和新命令同一次写进去，然后才去清两份项目记录：清到一半断了、清不掉，旧的放行也套不到新命令上。"""
    marks = given.get('revoked') if isinstance(given, dict) else None
    names = marks.get(kind) if isinstance(marks, dict) else None
    return isinstance(names, list) and name in names


def approved(name, work):
    if revoked(read_json(user_dir() / TOOLS, {}), 'approved', name):
        return False
    table = read_json(user_dir() / APPROVED, {})
    listed = (table.get('projects') or {}).get(project_key(work)) if isinstance(table, dict) else None
    return isinstance(listed, list) and name in listed


def chosen(given, work):
    """这个项目用哪几个：以用户文件夹里 外部工具_项目开关.json 记的这个项目的 on / off 为准，没记就用 default_on（也没写就全用）。
    项目里 .creator/project.json 的 mcp 是项目里的 AI 也写得到的：这个项目在用户文件夹里还没有自己的开关时，它只能让用户的默认名单少开
    （on 里不在默认名单里的忽略、off 照认），不能多开。和核心 core/desk/project.py 的 mcp_switch 同一个算法。"""
    default = given.get('default_on') if isinstance(given.get('default_on'), list) else list(given['servers'])
    table = read_json(user_dir() / SWITCHES, {})
    listed = table.get('projects') if isinstance(table, dict) and isinstance(table.get('projects'), dict) else {}
    mine = listed.get(project_key(work)) if work else None
    if isinstance(mine, dict):
        on = [n for n in mine['on'] if not revoked(given, 'switches', n)] if isinstance(mine.get('on'), list) else default
        off = mine['off'] if isinstance(mine.get('off'), list) else []
    else:
        project = read_json(Path(work) / '.creator' / 'project.json', {}) if work else {}
        legacy = project.get('mcp') if isinstance(project, dict) and isinstance(project.get('mcp'), dict) else {}
        on = [n for n in (legacy['on'] if isinstance(legacy.get('on'), list) else [] if 'on' in legacy else default) if n in default]
        off = legacy['off'] if isinstance(legacy.get('off'), list) else []
    return [name for name in given['servers'] if name in on and name not in off]


# ---- Windows 凭据管理器（只读）

class _Credential(ctypes.Structure):
    _fields_ = [('Flags', ctypes.c_uint32), ('Type', ctypes.c_uint32), ('TargetName', ctypes.c_wchar_p), ('Comment', ctypes.c_wchar_p),
                ('LastWritten', ctypes.c_uint64), ('CredentialBlobSize', ctypes.c_uint32), ('CredentialBlob', ctypes.POINTER(ctypes.c_ubyte)),
                ('Persist', ctypes.c_uint32), ('AttributeCount', ctypes.c_uint32), ('Attributes', ctypes.c_void_p),
                ('TargetAlias', ctypes.c_wchar_p), ('UserName', ctypes.c_wchar_p)]


def _advapi():
    if os.name != 'nt':
        raise Problem('密钥存在 Windows 凭据管理器里，这台电脑不是 Windows，读不到。')
    api = ctypes.WinDLL('advapi32', use_last_error=True)
    api.CredReadW.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.POINTER(_Credential)))
    api.CredReadW.restype = ctypes.c_bool
    api.CredFree.argtypes = (ctypes.c_void_p,)
    return api


KEYCHAIN_ACCOUNT = b'xiaowei'   # 钥匙串里软件自己的条目都记在这个账户名下（和 core/onmac.py 的 ACCOUNT 一样），服务名就是条目名


def _keychain(target):
    """苹果的登录钥匙串里的一条：(值, 错误码)，没有这一条是 (None, -25300)。存法和 core/onmac.py 的 keychain_get 一样，值是 UTF-8。
    钥匙串锁着、不给看时直接回错误码，不弹没人看见的密码框，成员的命令不会卡在那里。"""
    sec = ctypes.CDLL('/System/Library/Frameworks/Security.framework/Security')
    ptr, u32, name = ctypes.c_void_p, ctypes.c_uint32, str(target).encode('utf-8')
    sec.SecKeychainSetUserInteractionAllowed.argtypes = [ctypes.c_ubyte]
    sec.SecKeychainFindGenericPassword.argtypes = [ptr, u32, ctypes.c_char_p, u32, ctypes.c_char_p, ctypes.POINTER(u32), ctypes.POINTER(ptr), ptr]
    sec.SecKeychainFindGenericPassword.restype = ctypes.c_int32
    sec.SecKeychainItemFreeContent.argtypes = [ptr, ptr]
    sec.SecKeychainSetUserInteractionAllowed(0)
    size, data = u32(), ptr()
    code = sec.SecKeychainFindGenericPassword(None, len(name), name, len(KEYCHAIN_ACCOUNT), KEYCHAIN_ACCOUNT, ctypes.byref(size), ctypes.byref(data), None)
    if code:
        return None, code
    try:
        return ctypes.string_at(data, size.value).decode('utf-8') if data and size.value else '', 0
    finally:
        sec.SecKeychainItemFreeContent(None, data)


def read_secret(target):
    """凭据管理器里软件自己的一条（类型 GENERIC），值按 UTF-16 存。只认 creator-mcp/ 开头的条目名。"""
    if not str(target).startswith(PREFIX):
        raise Problem(f'密钥条目名 {target} 不是软件存的，不读。')
    if sys.platform == 'darwin':
        value, code = _keychain(target)
        if code == -25300:
            raise Problem(f'钥匙串里没有 {target} 这一条密钥。请打开小薇的「设置」，点「外部工具」，重新填一次。')
        if code:
            raise Problem(f'钥匙串不让读 {target} 这一条密钥（错误 {code}）。请用户解锁登录钥匙串再试，还不行就打开小薇的「设置」，点「外部工具」，重新填一次。')
        return value
    api, found = _advapi(), ctypes.POINTER(_Credential)()
    if not api.CredReadW(target, 1, 0, ctypes.byref(found)):
        raise Problem(f'凭据管理器里没有 {target} 这一条密钥，去软件的「设置 → 外部工具（MCP）」里重新填一次。')
    try:
        size = found.contents.CredentialBlobSize
        return bytes(found.contents.CredentialBlob[:size]).decode('utf-16-le') if size else ''
    finally:
        api.CredFree(found)


def chunk_count(value):
    if isinstance(value, str) and value.startswith(CHUNKED):
        count = value[len(CHUNKED):]
        if count.isascii() and count.isdecimal() and len(count) <= 3 and 1 <= int(count) <= 999:
            return int(count)
        raise Problem('钥匙串里这条长密钥的数据对不上，读不出来。' if sys.platform == 'darwin' else '凭据管理器中的分片索引无效。')
    return 0


def read_chunked_secret(target, reader=None):
    reader = reader or read_secret
    value = reader(target)
    count = chunk_count(value)
    return ''.join(reader(f'{target}#{i}') for i in range(count)) if count else value


def oauth_enabled(spec):
    oauth = spec.get('oauth')
    return isinstance(oauth, dict) and bool(oauth.get('enabled') or oauth.get('token_ref'))


def has_authorization(headers):
    return isinstance(headers, dict) and any(str(k).lower() == 'authorization' for k in headers)


def header_arg(switch, value):
    """这个参数是不是一整句请求头：--header "Authorization: Bearer 令牌"、-H "X-API-Key: 令牌"、--header=… 都是。switch 是它前面那个参数。
    是就回匹配：name 是请求头的名字，end() 是令牌从第几个字开始。令牌那里写的是 ${变量名} 的不算，那不是令牌。"""
    head = HEADER_ARG.match(value)
    if not head or re.fullmatch(r'\$\{\w+\}', value[head.end():]):
        return None
    switch = (head['switch'] or switch).rstrip('=')
    return head if switch == '-H' or 'header' in switch.lower() or head['name'].lower().endswith('authorization') else None


def resolve(spec, reader=None):
    """(env, headers, secrets)：把 {"secret": 条目名} 换成真值，只给要启动的那个服务用（环境变量、请求头，导入时带在参数里的也换回参数里）；
    spec 里的 args 原地换成真值后的一份在 spec['_args']。secrets 是全部真值，报错前拿来替换成 ***。"""
    reader, secrets, out = reader or read_secret, [], {}

    def real(key, value):
        if isinstance(value, dict) and isinstance(value.get('secret'), str):
            value = read_chunked_secret(value['secret'], reader)
            secrets.append(value)
        elif SENSITIVE_KEY.search(str(key)):   # a key typed in but not stored yet (a test before saving) is still never shown
            secrets.append(str(value))
        return str(value)
    for part in ('env', 'headers'):
        given = spec.get(part) if isinstance(spec.get(part), dict) else {}
        out[part] = {str(key): real(key, value) for key, value in given.items()}
    args = spec.get('args') or []
    spec['_args'] = [real('', a) for a in args]
    for given, before, value in zip(args, ['', *spec['_args']], spec['_args']):   # 一整句请求头：工具只说出令牌那一段时也盖住；以前的版本照原样存着的也一样
        head = header_arg(before, value)
        if head and (isinstance(given, dict) or head['kind'] or SENSITIVE_KEY.search(head['name'])) and len(value) - head.end() >= 8:   # 太短的不是令牌，盖了会把 true 这类也盖掉
            secrets.append(value[head.end():])
    if oauth_enabled(spec) and not has_authorization(out['headers']):
        try:
            target = spec['oauth'].get('token_ref')
            resource = spec['oauth'].get('resource')
            token = read_chunked_secret(target, reader) if target and resource in (None, spec.get('url')) else None
        except (Problem, KeyError, TypeError, ValueError):
            token = None
        if not token:
            raise Problem(LOGIN_REQUIRED)
        out['headers']['Authorization'] = f'Bearer {token}'
        secrets.append(token)
    return out['env'], out['headers'], [s for s in secrets if s]


def redact(text, secrets):
    for secret in sorted(set(secrets), key=len, reverse=True):
        if len(secret) >= 4:
            text = text.replace(secret, '***')
    return text


def clip(text, limit):
    text = str(text)
    return text if len(text) <= limit else text[:limit] + f'\n……（后面还有 {len(text) - limit} 个字，超过 {limit} 字的上限，截掉了）'
