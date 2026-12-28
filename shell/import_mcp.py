"""设置页「外部工具（MCP）」背后的读写：只读扫描别的软件里配好的外部工具，导入、添加、编辑、删除、测试，项目开关和放行。

    python -B shell/import_mcp.py 命令 [参数]      回一行 JSON；要传表单的命令从标准输入读 JSON

命令：status、scan、import 名字…、save（表单）、probe 名字、probe-new（表单）、remove 名字、default 名字 on|off、strict on|off、
project 项目文件夹、project-set 项目文件夹 名字 on|off、approve 项目文件夹 名字、needs 常用工具编号（它要的 Node.js、uv 在不在）。

只读别的软件的配置，绝不改它们。判为密钥的值存进 Windows 凭据管理器（条目名 creator-mcp/<名字>/<键>，有工具用着的就在后面加 ~2），用户目录的
外部工具.json 里只记条目名；不含任何密钥的 外部工具_挂载.json 跟着重写（内容没变就不动），核心只读这一份。
扫描时的家目录可以用 CREATOR_IMPORT_HOME 指到别处（测试用）。
"""
import base64
import contextlib
import ctypes
import hashlib
import json
import os
import re
import sys
import tomllib
import uuid
from functools import wraps
from urllib.parse import parse_qsl, urlsplit
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.desk import project as desk_project  # noqa: E402
from core.events import claim, let_go, patiently  # noqa: E402
from core.gate import facts  # noqa: E402
from plugins.mcp import config, rpc  # noqa: E402
from shell import mcp_needs, program_finder  # noqa: E402
from tools import mcp_launch, mcp_oauth  # noqa: E402

MOUNTS = '外部工具_挂载.json'
# 哪几条密钥可能没人用了，一行一个条目名。放在一轮结束不会被放回旧样子的文件夹里：外部工具.json 会被放回，记在它里面的跟着就没了
NOTED = Path('信箱') / '外部工具的密钥.txt'
HALFWAY = '外部工具_改到一半.json'   # 换这两份文件的工夫里才有，换好就删
KNOWN = ROOT / 'presets' / 'mcp_known.json'
CATALOG = ROOT / 'presets' / 'mcp_catalog.json'
SOURCES = ('Claude Code', 'Codex', 'OpenCode', 'Gemini CLI', 'dsh')
SHOWN_AS = {'dsh': 'DeepSeek'}   # 给人看时的叫法，和工牌、设置页「能用的 AI 程序」一样；存着的来源不改
SECRET_VALUE = re.compile(r'^(?:sk-|Bearer\s|ghp_|gho_|xox[bap]-|AIza)', re.I)
RANDOM = re.compile(r'[A-Za-z0-9_\-+/=.]{24,}')
# 值里夹着的密码：网址的「用户:密码@」（postgresql://u:p@host、redis://:p@host），连接串里的 Password=、Pwd=
IN_VALUE = re.compile(r'[a-z][a-z0-9+.-]*://[^/?#@\s:]*:[^/?#@\s]+@|(?:^|[;\s])(?:password|pwd)\s*=\s*[^;\s]', re.I)


def home():
    return Path(os.environ.get('CREATOR_IMPORT_HOME') or Path.home())


def user_dir():
    return Path(os.environ.get('CREATOR_USER_DIR') or Path(os.environ.get('APPDATA') or Path.home() / '.config') / '小薇')


_MISSING = object()


class Broken(config.Problem):
    """这份文件坏了，等一等也读不出来（和一时被别的程序占着不一样）。"""


def own_of(path):
    """有窗口开的活在干时，这份文件里用户自己的内容（mcp_oauth.grounded），没有这份是 None。别的时候盘上的就是用户的，回 _MISSING。"""
    return mcp_oauth.GROUND.get(facts._plain_path(path), _MISSING) if mcp_oauth.GROUND else _MISSING


def there(path):
    return Path(path).exists() if (own := own_of(path)) is _MISSING else own is not None


def raw_of(path):
    if (own := own_of(path)) is None:
        raise FileNotFoundError(path)
    return Path(path).read_bytes() if own is _MISSING else own


def read(path, kind='json', strict=False):
    try:
        raw = patiently(lambda: raw_of(path), 100 if strict else 10)   # 正被别的程序占着：要改的等约三秒，只看一眼的等一小会儿
    except FileNotFoundError:
        return _MISSING if strict else None
    except OSError:
        if strict:
            raise config.Problem(f'外部工具配置文件（{path}）现在读不到或被其他程序占着，这次没有改，免得丢掉原来的设置。等几秒再试。') from None
        return None
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:   # saved by Notepad as GBK: read as that, never as empty, so the next save keeps the user's servers
        try:
            text = raw.decode('gb18030')
        except UnicodeDecodeError:
            if strict:
                raise Broken(f'外部工具配置文件（{path}）编码不对，这次没有改，免得丢掉原来的设置。请先备份并检查该文件。') from None
            return None
    try:
        return tomllib.loads(text) if kind == 'toml' else json.loads(strip_comments(text) if kind == 'jsonc' else text)
    except (ValueError, RecursionError, tomllib.TOMLDecodeError):   # nested thousands deep reads as unreadable
        if strict:
            raise Broken(f'外部工具配置文件（{path}）坏了，这次没有改，免得丢掉原来的设置。请先备份并修复或删除该文件。') from None
        return None


def strip_comments(text):
    """JSONC：去掉字符串外面的 // 和 /* */ 注释，再去掉对象和数组最后多出来的逗号。"""
    out, i, quote = [], 0, False
    while i < len(text):
        c = text[i]
        if quote:
            out.append(c)
            if c == '\\':
                out.append(text[i + 1:i + 2])
                i += 1
            elif c == '"':
                quote = False
        elif c == '"':
            quote = True
            out.append(c)
        elif text.startswith('//', i):
            i = text.find('\n', i)
            i = len(text) if i < 0 else i
            continue
        elif text.startswith('/*', i):
            i = text.find('*/', i + 2)
            i = len(text) if i < 0 else i + 2
            continue
        else:
            out.append(c)
        i += 1
    return re.sub(r',(\s*[}\]])', r'\1', ''.join(out))


def sensitive(key, value):
    """按键名和值的样子判断是不是密钥。路径、网址这类带斜杠冒号的长串不算随机串。"""
    value = str(value)
    if config.SENSITIVE_KEY.search(str(key)) or str(key).lower() == 'authorization':
        return bool(value)
    if SECRET_VALUE.match(value) or IN_VALUE.search(value):
        return True
    return bool(RANDOM.fullmatch(value)) and not re.search(r'[\\/:]', value) and bool(re.search(r'\d', value)) and bool(re.search(r'[A-Za-z]', value))


URL_AUTH = re.compile(r'^(?:key|token|secret|api[-_]?key|auth|authorization|password|access[-_]?token|sig|signature)$', re.I)


def parsed_url(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None or parts.port == 0
                or parts.fragment or any(URL_AUTH.fullmatch(k) or config.SENSITIVE_KEY.search(k) or sensitive(k, v)
                                         for k, v in parse_qsl(parts.query, keep_blank_values=True))):
            return None
        return parts
    except ValueError:
        return None


def safe_url(url):
    if not parsed_url(url):
        raise config.Problem('请填以 http:// 或 https:// 开头且不含凭据的网址。凭据请填在请求头。')
    return url


SWITCH = re.compile(r'--[A-Za-z].*|-[A-Za-z]', re.S)   # 一看就是另一个开关，不是跟在前一个开关后面的值
SWITCH_NAME = re.compile(r'--[a-z][a-z0-9]*(?:[-_.][a-z0-9]+|[A-Z][a-z0-9]+)*')   # 只有名字的开关：再长、带着数字，自己也不是密钥
HINT = re.compile(config.SENSITIVE_KEY.pattern + '|HEADER', re.I)   # 说得上后面跟着什么的词


def before(args, index):
    """这一个参数跟在哪个开关后面；自己就是开关的，前一个本身是密钥、或者已经带着值（--mode=值）的，回 ''。
    前一个一看就是开关的，不问它像不像密钥：--aws-s3-secret-access-key 又长又带数字，后面跟着的是它的值。"""
    if isinstance(args[index], str) and SWITCH.fullmatch(args[index]):
        return ''
    start = index   # 前一个是不是密钥，要看它自己跟在谁后面：往前退到开关、存着的密钥，或者说不上后面跟着什么的词，再一个个往后认
    while start and isinstance(args[start - 1], str) and not SWITCH.fullmatch(args[start - 1]) and HINT.search(args[start - 1]):
        start -= 1
    switch = args[start - 1] if start and isinstance(args[start - 1], str) and not NAMED_ARG.match(args[start - 1]) else ''
    for value in args[start:index]:
        switch = '' if hides(switch, value) or NAMED_ARG.match(value) else value
    return switch


def arg_secret(args, index):
    return not isinstance(args[index], str) or hides(before(args, index), args[index])


def hides(switch, value):
    """跟在 switch 后面的这个参数是不是密钥，或者里面写着密钥。"""
    if SWITCH_NAME.fullmatch(value):
        return False
    flag, sep, inline = value.partition('=')
    head = config.header_arg(switch, value)
    return (sensitive(switch, value) or bool(sep and sensitive(flag, inline))
            or bool(head and (head['kind'] or sensitive(head['name'], value[head.end():]))))


COMMAND = re.compile(r'-[a-z]{0,2}c|/[ck]|--?(?:command|call|exec)', re.I)   # 后面跟着一整条命令的开关：sh -c、cmd /c、powershell -Command
RUNS = re.compile(r'(?:^|[\s;&|])(?:npx|uvx?|bunx?|pnpm|yarn|node|deno|python[\d.]*|py|docker|bash|sh|cmd|pwsh|powershell)(?:\.cmd|\.exe)?\s', re.I)   # 没有这种开关，可里面写着要起哪个程序
WORD = re.compile(r'''(?:"[^"]*"|'[^']*'|[^\s"';&|])+''')   # 一整条命令里的一个词


def key_spots(switch, value):
    """跟在 switch 后面、当密钥存着的一个参数，里面哪几段是密钥、各叫什么：[(从第几个字, 到第几个字, 名字)]。写成 --api-key=值、一整句请求头、
    一整条命令的，只有密钥那一段是，别的字在编辑框里照样看得见，变了也要重新问。分不清的整个算；说不出叫什么的，名字是 ''。"""
    head, named = config.header_arg(switch, value), NAMED_ARG.match(value)
    if head and not sensitive('', head['name']):
        rest, end = value[head.end():], len(value)
        cut = re.search(r'[\s,;]', rest) if head['kind'] and head['kind'].strip().lower() not in ('digest', 'oauth') else None   # 那两种后面带着好几样，都是密钥
        if cut and not HINT.search(rest, cut.start()) and not any(hides('', word) for word in re.split(r'[\s,;]+', rest[cut.start():])):
            end = head.end() + cut.start()
        return [(head.end(), end, head['name'])]
    if not config.SENSITIVE_KEY.search(switch):
        if COMMAND.fullmatch(switch) or not switch.startswith('-') and RUNS.search(value):
            words = [(m.start() + q, m[0][q:len(m[0]) - q]) for m in WORD.finditer(value) for q in [int(len(m[0]) > 1 and m[0][0] == m[0][-1] and m[0][0] in '"\'')]]
            parts, found = [word for _, word in words], []
            for n, (at, word) in enumerate(words if len(words) > 1 else ()):   # 引号里的一整句也一样往里认
                found += [(at + start, at + end, name) for start, end, name in key_spots(before(parts, n), word)] if arg_secret(parts, n) else []
            odd = re.search(r"""\\["']|\b(?:Bearer|Basic)\s+[^\s*]""", MASK.join(outside(value, found))) or re.search('["\']', WORD.sub('', value))
            if found and not odd:   # 引号配不上对的、还露着令牌的：分不清，往下当成一整段
                return found
        if named and (named[1][0] == '-' or config.SENSITIVE_KEY.search(named[1])):
            return [(named.end(), len(value), named[1])]
    return [(0, len(value), switch if switch.startswith('-') and KEY_NAME.search(switch) else named[1] if named else '')]


def outside(value, cut):
    """key_spots 那几段以外的字，一段一段的。"""
    at = [0, *(n for start, end, _ in cut for n in (start, end)), len(value)]
    return [value[a:b] for a, b in zip(at[::2], at[1::2])]


def summary(item):
    if item.get('type', 'stdio') == 'stdio':
        return Path(item.get('command', '')).name[:120]
    parts = parsed_url(item.get('url', ''))
    return f'{parts.scheme}://{parts.netloc}' if parts else '网址含凭据或无效'


def entry(name, source, kind, command='', args=(), env=None, url='', headers=None, cwd='', disabled=False):
    out = dict(raw=name, source=source, type=kind, env={str(k): str(v) for k, v in (env or {}).items()}, headers={str(k): str(v) for k, v in (headers or {}).items()},
               disabled=bool(disabled))
    if kind == 'stdio':
        out.update(command=str(command), args=[str(a) for a in args])
        if cwd:
            out['cwd'] = str(cwd)
    else:
        out['url'] = str(url)
    return out


def from_standard(servers, source):
    """Claude Code、Gemini CLI 都用的 mcpServers 写法。"""
    out = []
    for name, s in (servers or {}).items() if isinstance(servers, dict) else ():
        if not isinstance(s, dict):
            continue
        url = s.get('url') or s.get('httpUrl') or s.get('serverUrl')
        if s.get('command'):
            out.append(entry(name, source, 'stdio', s['command'], s.get('args') or [], s.get('env'), cwd=s.get('cwd') or '', disabled=s.get('disabled')))
        elif url:
            kind = 'sse' if s.get('type') == 'sse' or (source == 'Gemini CLI' and s.get('url') and not s.get('httpUrl')) else 'http'
            out.append(entry(name, source, kind, url=url, headers=s.get('headers'), disabled=s.get('disabled')))
    return out


def scan():
    """[{名字、来源、写法}]，以及每个来源有没有读到。只读。"""
    h, found, seen = home(), [], {}
    claude = read(h / '.claude.json') or {}
    found += from_standard(claude.get('mcpServers'), 'Claude Code')
    for project in (claude.get('projects') or {}).values() if isinstance(claude.get('projects'), dict) else ():
        found += from_standard((project or {}).get('mcpServers') if isinstance(project, dict) else None, 'Claude Code')
    seen['Claude Code'] = bool(claude)
    codex = read(h / '.codex' / 'config.toml', 'toml') or {}
    for name, s in (codex.get('mcp_servers') or {}).items():
        if isinstance(s, dict) and s.get('command'):
            found.append(entry(name, 'Codex', 'stdio', s['command'], s.get('args') or [], s.get('env'), cwd=s.get('cwd') or '', disabled=s.get('enabled') is False))
        elif isinstance(s, dict) and s.get('url'):
            token = os.environ.get(s.get('bearer_token_env_var') or '') if s.get('bearer_token_env_var') else ''
            heads = dict(s.get('http_headers') or {}, **({'Authorization': f'Bearer {token}'} if token else {}))
            found.append(entry(name, 'Codex', 'http', url=s['url'], headers=heads, disabled=s.get('enabled') is False))
    seen['Codex'] = bool(codex)
    opencode = next((d for d in (read(h / '.config' / 'opencode' / f, 'jsonc') for f in ('opencode.json', 'opencode.jsonc')) if d), None) or {}
    for name, s in (opencode.get('mcp') or {}).items() if isinstance(opencode.get('mcp'), dict) else ():
        if isinstance(s, dict) and s.get('type') == 'local' and isinstance(s.get('command'), list) and s['command']:
            found.append(entry(name, 'OpenCode', 'stdio', s['command'][0], s['command'][1:], s.get('environment'), disabled=s.get('enabled') is False))
        elif isinstance(s, dict) and s.get('type') == 'remote' and s.get('url'):
            found.append(entry(name, 'OpenCode', 'http', url=s['url'], headers=s.get('headers'), disabled=s.get('enabled') is False))
    seen['OpenCode'] = bool(opencode)
    gemini = read(h / '.gemini' / 'settings.json') or {}
    found += from_standard(gemini.get('mcpServers'), 'Gemini CLI')
    seen['Gemini CLI'] = bool(gemini)
    skipped = []
    for patch in sorted((h / '.dsh' / 'profiles').glob('*/cordis.patch.yml')):
        got, odd = from_dsh(patch.read_text(encoding='utf-8', errors='replace'))
        found += got
        skipped += [f'dsh 的 {patch.parent.name} 配置里有 {odd} 条外部工具写法认不出，跳过了'] if odd else []
    seen['dsh'] = (h / '.dsh' / 'profiles').is_dir()
    return merge([f for f in found if not ours(f)]), seen, skipped


def ours(item):
    """小薇自己装进别家软件的那一条（headless/link.py：名字 xiaowei，命令是固定入口 xiaowei.exe）：不当外部工具导回来，不然成员会调回小薇自己。"""
    if str(item.get('raw') or '').strip().lower() == 'xiaowei':
        return True
    command = str(item.get('command') or '').replace('\\', '/').rsplit('/', 1)[-1].lower()
    return command in ('xiaowei.exe', 'xiaowei') and '接入' in str(item.get('command') or '')


def from_dsh(text):
    """只认 dsh-mcp-client 条目的固定写法（command 是带引号的字符串，args、env 是 JSON 样的一行）；认不出的数一下跳过。"""
    out, odd = [], 0
    for block in re.split(r'^\s*- id: ', text, flags=re.M)[1:]:
        if 'dsh-mcp-client' not in block:
            continue
        try:
            field = lambda key: re.search(rf'^\s+{key}: (.+)$', block, re.M)   # noqa: E731
            name, transport = field('serverName').group(1).strip().strip('\'"'), (field('transport').group(1).strip() if field('transport') else 'stdio')
            if transport != 'stdio':
                odd += 1
                continue
            command = json.loads(field('command').group(1).strip()) if field('command').group(1).strip().startswith('"') else field('command').group(1).strip().strip("'")
            args = json.loads(field('args').group(1)) if field('args') else []
            env = json.loads(field('env').group(1)) if field('env') else {}
            out.append(entry(name, 'dsh', 'stdio', command, args, env))
        except (AttributeError, ValueError):
            odd += 1
    return out, odd


def clean_name(raw):
    name = re.sub(r'[^A-Za-z0-9_-]+', '_', str(raw)).strip('_')[:40]
    return name or 'tool'


def merge(found):
    """按完整连接设置和启用状态去重，来源合在一起；名字一样、写法不同的，后来的加来源后缀。"""
    out, keys = {}, {}
    for item in found:
        key = json.dumps({k: v for k, v in item.items() if k not in ('raw', 'source')}, sort_keys=True)
        if key in keys:
            had = out[keys[key]]
            had['from'] += [item['source']] if item['source'] not in had['from'] else []
            continue
        name = clean_name(item['raw'])
        if name in out:
            name = clean_name(f'{name}-{item["source"].split()[0].lower()}')
            n = 2
            while name in out:
                suffix = f'-{n}'
                name, n = clean_name(item['raw'])[:40-len(suffix)] + suffix, n + 1
        out[name], keys[key] = dict(item, name=name, **{'from': [item['source']]}), name
    return list(out.values())


def known(item):
    """presets/mcp_known.json 认出的风险：(写项目外的原因, 会调别的 AI 的原因)。"""
    table = read(KNOWN) or {}
    text = ' '.join([item.get('name', ''), item.get('command', ''), *item.get('args', []), item.get('url', '')]).lower()
    hit = lambda kind: next((k.get('why', '') for k in table.get(kind) or [] if isinstance(k, dict) and str(k.get('match', '')).lower() in text), '')   # noqa: E731
    return hit('writes_outside'), hit('calls_models')


def revision(item):
    return hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()


def shown(item):
    """给界面看的一行：不带任何值。"""
    keys = sum(sensitive(k, v) for part in ('env', 'headers') for k, v in item[part].items())
    keys += sum(arg_secret(item['args'], i) for i in range(len(item.get('args', []))))
    keys += bool(item.get('url') and not parsed_url(item['url']))
    outside, models = known(item)
    return dict(name=item['name'], type=item['type'], **{'from': item['from']}, secrets=keys, writes_outside=bool(outside), calls_models=bool(models),
                why=outside or models, disabled=item['disabled'], summary=summary(item))


# ---- 用户目录里的两份文件

def digest_of(path):
    try:
        return hashlib.sha256(patiently(lambda: raw_of(path))).hexdigest()
    except FileNotFoundError:
        return ''


def halfway(directory):
    """上次保存换好了 外部工具.json、还没换 外部工具_挂载.json 就退出了：给改之前的那份（字节，原来没有这份是 None）。没有这回事是 _MISSING。"""
    note = read(directory / HALFWAY)
    if not isinstance(note, dict) or digest_of(directory / config.TOOLS) != note.get('settings') or digest_of(directory / MOUNTS) == note.get('mounts'):
        return _MISSING
    return None if note.get('before') is None else base64.b64decode(note['before'])


def take_out(path, told=True):
    if there(path) or path.exists():
        facts.wrote(path, removed=True) if told else None
        patiently(lambda: path.unlink(missing_ok=True))
        remember(path, None)


def switch_back(directory, before, told=True):
    """外部工具.json 换回改之前的那份（字节；None 是原来没有这份）。"""
    if before is None:
        take_out(directory / config.TOOLS, told)
    else:
        atomic_bytes(directory / config.TOOLS, before, told)


def settle(directory):
    """两份只换了一份的，把换过的那份退回去：成员一直用着没换的那份，页面这样才和成员一致。拿着写锁时才能调。
    不留回执：退回去的是 HALFWAY 里写着的，成员也写得了那一份，不能因为用户打开一下页面就算成用户改的。照用户自己那一份读的（own_of）才留。"""
    if there(directory / HALFWAY):
        before, told = halfway(directory), bool(mcp_oauth.GROUND)
        if before is not _MISSING:
            switch_back(directory, before, told)
        take_out(directory / HALFWAY, told)


def looked_at(directory):
    """只看不改时：没人在写就把停在半路的退回去再读；有人正在写、有活在干，或者现在退不回去，就照改之前的那份给。"""
    if there(directory / HALFWAY):
        hold = None
        with contextlib.suppress(OSError):
            hold = None if any(str(os.environ.get(k) or '').strip() for k in MEMBER_KEYS) or facts.at_work() else claim(directory / '.oauth.lock')
        try:
            hold and settle(directory)
        except OSError:
            pass
        finally:
            hold and let_go(hold)
        with contextlib.suppress(OSError, ValueError):
            if (before := halfway(directory)) is not _MISSING:
                return json.loads((before or b'{}').decode('utf-8-sig'))
    return read(directory / config.TOOLS)


def load(directory=None, strict=False):
    directory = directory or user_dir()
    if strict:
        try:
            settle(directory)
        except (OSError, ValueError):
            raise config.Problem(f'外部工具配置文件（{directory / config.TOOLS}）现在读不到或被其他程序占着，这次没有改，免得丢掉原来的设置。等几秒再试。') from None
    given = read(directory / config.TOOLS, strict=True) if strict else looked_at(directory)
    if strict and given is not _MISSING and (not isinstance(given, dict) or ('servers' in given and not isinstance(given['servers'], dict))):
        raise config.Problem('外部工具配置文件格式不对，这次没有改，免得丢掉原来的设置。')
    return shaped(given)


def shaped(given):
    given = given if isinstance(given, dict) else {}
    given.setdefault('version', 1)
    given['servers'] = given.get('servers') if isinstance(given.get('servers'), dict) else {}
    for spec in given['servers'].values():   # 手改设置时参数里写了没带引号的数字、true：当成文字，不然整页打不开
        if isinstance(spec, dict) and isinstance(spec.get('args'), list):
            spec['args'] = [a if isinstance(a, (str, dict)) else json.dumps(a, ensure_ascii=False) for a in spec['args']]
    return given


def packed(data):
    return (json.dumps(data, ensure_ascii=False, indent=1) + '\n').encode('utf-8')


def atomic(path, data, told=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_bytes(path, packed(data), told)


def atomic_bytes(path, text, told=True):
    """told：这是用户改的，留回执。软件自己收拾的不留（tidy）：整份里别的内容不一定是用户写的。"""
    tmp = path.with_name(f'{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        tmp.write_bytes(text)
        facts.wrote(path, text) if told else None   # 先留回执再换上：用户在窗口里改的，成员干活时一轮结束不被当成成员改的改回去
        patiently(lambda: os.replace(tmp, path))   # 正被别的程序占着：等一等再试，约三秒还不行才算没存成
        remember(path, text)
    finally:
        tmp.unlink(missing_ok=True)


def remember(path, data):
    """这一趟里自己刚写的（删掉的是 None），接着读的就是它。"""
    if own_of(path) is not _MISSING:
        mcp_oauth.GROUND[facts._plain_path(path)] = data


def store(given, directory=None, told=True):
    """外部工具.json 和不含密钥的 外部工具_挂载.json 一起写。"""
    directory = directory or user_dir()
    settings = directory / config.TOOLS
    # 挂给 AI 程序的只有能用的：导入的 npx、uvx 工具还没试通的不挂，试通以后存一次就挂上
    names = [n for n in given['servers'] if config.NAME.fullmatch(n) and config.ready(given['servers'][n])]
    timeouts = {n: min(1200, s) for n in names if (s := timeout_value(given['servers'][n].get('timeout_s'))) > config.TIMEOUT_S}
    mounts = dict(python=sys.executable, launcher=str(ROOT / 'tools' / 'mcp_launch.py'), servers=names,
                  default_on=[n for n in given.get('default_on', names) if n in names], strict=given.get('strict') is True)
    if timeouts:
        mounts['timeouts'] = timeouts
    if digest_of(directory / MOUNTS) == hashlib.sha256(packed(mounts)).hexdigest():   # 只换了密钥、参数、网址：第二份一个字不变，不用换，换好第一份就是存成了
        return atomic(settings, given, told)
    before, changed = patiently(lambda: raw_of(settings)) if there(settings) else None, False
    # 先记下改之前的样子：换完第一份就退出，下次读的时候认得出来、退得回去（settle）
    atomic(directory / HALFWAY, dict(before=before if before is None else base64.b64encode(before).decode('ascii'),
                                     settings=hashlib.sha256(packed(given)).hexdigest(), mounts=hashlib.sha256(packed(mounts)).hexdigest()), told)
    try:
        atomic(settings, given, told)
        changed = True
        atomic(directory / MOUNTS, mounts, told)
    except OSError:   # 说没存成，就要真的还是旧的那套：换过第一份的换回去。实在换不回去的，记录留着，下次读的时候再退（settle）
        with contextlib.suppress(OSError):
            switch_back(directory, before, told) if changed else None
            take_out(directory / HALFWAY, told)
        raise
    with contextlib.suppress(OSError):   # 两份都换好了，这份记录留着也不会再退
        take_out(directory / HALFWAY, told)


def timeout_value(value):
    return value if type(value) is int and value > 0 else config.TIMEOUT_S


# 成员的程序带着这几个变量（headless/common.py、tools/acp_seats.py 同一组）：外部工具只有用户在设置里能接、改、测，成员调这里一律拒
MEMBER_KEYS = ('CREATOR_SEAT', 'CREATOR_KIT_TOKEN', 'CREATOR_KIT_PASS', 'CREATOR_JOB')
MEMBER_WHY = '外部工具只有用户在设置里能接、改、测，AI 成员不能自己改。要用的话请用户在「设置 → 外部工具（MCP）」里弄好。'


def owner_only():
    """照 tools/acp_seats.owner_only：成员的进程不能替用户改外部工具的配置、起它们来测、给项目放行。"""
    if any(str(os.environ.get(k) or '').strip() for k in MEMBER_KEYS):
        raise config.Problem(MEMBER_WHY)


def settings_write(func):
    @wraps(func)
    def locked(*args, **kwargs):
        owner_only()
        with mcp_oauth.locked(user_dir()):
            try:
                return func(*args, **kwargs)
            finally:   # 存成了删换下来的，没存成删刚存进去的
                drop_keys()
    return locked


def noted_keys(directory=None):
    """记着的条目名（note_keys）。读不懂的一行跳过。"""
    try:
        lines = patiently(((directory or user_dir()) / NOTED).read_bytes).decode('utf-8', 'replace').splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            ref = json.loads(line)
        except ValueError:
            continue
        if isinstance(ref, str) and ref.startswith(config.PREFIX) and len(ref) <= 256 and ref not in out:
            out.append(ref)
    return out


def note_keys(refs, directory=None):
    """这几条以后可能没人用：刚要存进去的、换下来的、删掉了的。先记下再动手，断在哪一步 drop_keys 都收拾得到。"""
    path = (directory or user_dir()) / NOTED
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'a', encoding='utf-8') as f:
        f.write(''.join('\n' + json.dumps(ref) for ref in refs))


def new_keys(given):
    """回 keep(工具名, 键, 密钥)：新填的密钥先存进没人用着的条目，外部工具.json 存好以后才换过去。原来的几条一个字不动：没存成，或者一轮活结束时
    设置被放回原来的样子，工具照旧拿得到原来的密钥。别的工具用着的、还记着没收拾的也避开：改过名的工具，密钥还放在用旧名字起的条目里。"""
    used = used_refs(given) | {ref.lower() for ref in noted_keys()}

    def keep(name, key, value):
        base = target = f'{config.PREFIX}{name}/{key}'
        n = 2
        while target.lower() in used:
            target, n = f'{base}~{n}', n + 1
        used.add(target.lower())
        note_keys([target])
        mcp_launch.write_chunked_secret(target, value)
        return {'secret': target}
    return keep


def open_args(spec):
    """照原样写在 外部工具.json 里的参数，哪几个是密钥。以前的版本认不出写成一整句请求头的令牌，就这样存着。"""
    args = spec.get('args') if isinstance(spec, dict) and isinstance(spec.get('args'), list) else []
    return [i for i, a in enumerate(args) if isinstance(a, str) and arg_secret(args, i)]


def put_away(given):
    """调用方持有工具配置锁。open_args 找到的挪进本机系统：先存进去、读回来一字不差，才把 given 里的换成条目名。放行和开关不动。
    没挪成的照原样留着，工具照常能用，下次再挪。只改 given，由调用方存盘；回有没有挪成的。"""
    keep, moved = new_keys(given), False
    for name, spec in list(given['servers'].items()):
        if not (spots := open_args(spec)):
            continue
        try:
            args = list(spec['args'])
            for i in spots:
                args[i] = keep(name, f'arg{i}', spec['args'][i])
                if config.read_chunked_secret(args[i]['secret']) != spec['args'][i]:
                    raise config.Problem('密钥存进去和读出来的不一样。')
        except (config.Problem, KeyError, OSError):
            continue
        given['servers'][name], moved = dict(spec, args=args), True
    return moved


def saved_spec(item, name, keep):
    """导入的一项 → 外部工具.json 里的一项：判为密钥的值存进凭据管理器。"""
    spec = dict(type=item['type'], **{'from': ', '.join(item.get('from') or [item.get('source', '')])})
    if item['type'] != 'stdio':
        spec['url'] = safe_url(item['url'])
    for part in ('env', 'headers'):
        spec[part] = {k: keep(name, k, v) if sensitive(k, v) else v for k, v in item[part].items()}
    if item['type'] == 'stdio':
        spec.update(command=item['command'], args=[keep(name, f'arg{i}', a) if arg_secret(item['args'], i) else a for i, a in enumerate(item['args'])])
        if item.get('cwd'):
            spec['cwd'] = item['cwd']
    outside, models = known(item)
    spec.update(writes_outside=bool(outside), calls_models=bool(models), timeout_s=config.TIMEOUT_S)
    return spec


def key_refs(spec):
    """这个工具用着的密钥条目名（只是名字，不是密钥）。"""
    oauth = spec.get('oauth') if isinstance(spec.get('oauth'), dict) else {}
    refs = [v.get('secret') for v in [*(spec.get('env') or {}).values(), *(spec.get('headers') or {}).values(), *(spec.get('args') or [])] if isinstance(v, dict)]
    return [r for r in [*refs, *(oauth.get(k) for k in mcp_oauth.REF_FIELDS)] if isinstance(r, str) and r.startswith(config.PREFIX)]


def used_refs(given):
    """现在有工具用着的密钥条目名。Windows 认条目名不分大小写，都按小写比。"""
    return {ref.lower() for spec in given['servers'].values() if isinstance(spec, dict) for ref in key_refs(spec)}


def let_go_keys(given, refs, directory=None):
    """given 里不再用着的这几条密钥：外部工具.json 存盘以前记下，存好以后才删（drop_keys）。"""
    if loose := sorted({ref for ref in refs if ref.lower() not in used_refs(given)}):
        note_keys(loose, directory)


def drop_keys(directory=None):
    """调用方持有工具配置锁。记着的几条密钥里，盘上的设置没指着的从本机系统里删掉，再划掉。回 {还留着的条目名: 为什么}。
    有活在干时一条都不动：那一轮结束，设置可能被放回这一轮开始时的样子（core/gate/facts.py 的 unseal），那一份指着的密钥要还在。
    断在中间、系统不让删的还记着，下次接着删。"""
    directory = directory or user_dir()
    noted, left = noted_keys(directory), {}
    if not noted:
        return left
    try:
        if facts.at_work():
            return dict.fromkeys(noted, '现在有活在干，它的密钥等活干完再删')
        used = used_refs(load(directory, strict=True))   # 查过没有活在干以后才读：这以后开始的一轮，放回的也是现在这一份
    except (config.Problem, OSError):
        return dict.fromkeys(noted, '这会儿读不到设置，它的密钥先留着')
    for ref in noted:
        if ref.lower() not in used:
            try:
                mcp_launch.delete_chunked_secret(ref)
            except config.Problem:
                left[ref] = '它的密钥系统这会儿不让删'
    try:
        if not left:
            (directory / NOTED).unlink()
        elif [*left] != noted:
            spare = (directory / NOTED).with_suffix('.tmp')
            spare.write_text('\n'.join(map(json.dumps, left)), encoding='utf-8')
            os.replace(spare, directory / NOTED)
    except OSError:   # 密钥已经删了，只是没划掉：下次会再删一遍，删过的不碍事
        pass
    return left


@settings_write
def do_import(names):
    items, _, _ = scan()
    # 旧调用只给名字，新设置页还带上扫描时的内容指纹。先检查整批，避免部分写入。
    expected = {entry.partition(':')[0]: entry.partition(':')[2] for entry in names}
    picked = [i for i in items if i['name'] in expected]
    if len(picked) != len(expected) or any(expected[i['name']] not in ('', revision(i)) for i in picked):
        raise config.Problem('工具信息已变化，请重新扫描。')
    for item in picked:
        if item['type'] != 'stdio':
            safe_url(item['url'])
    given = load(strict=True)
    if any(name in given['servers'] for name in expected):
        raise config.Problem('已有同名工具，请重新扫描。')
    if picked:
        revoke(given, set(expected))
    keep = new_keys(given)
    for item in picked:
        given['servers'][item['name']] = saved_spec(item, item['name'], keep)
        if item['type'] == 'stdio' and rpc.fetches(item['command']):   # npx、uvx 起的：第一次下载用国内源，存进它的环境变量；试通之前不交给 AI
            given['servers'][item['name']]['env'].update(mcp_needs.mirrors_for(item['command'], given['servers'][item['name']]['env']))
            given['servers'][item['name']]['untried'] = True
        on = given.setdefault('default_on', [n for n in given['servers'] if n != item['name']])
        if not item['disabled'] and not any(known(item)) and item['name'] not in on:
            on.append(item['name'])
    if picked:
        given['strict'] = True   # 导入过以后，每位成员都只用这里的外部工具
    store(given)
    forget_access(given)
    fetching = [n for n in (i['name'] for i in picked) if not config.ready(given['servers'][n])]
    return dict(imported=len(picked), names=[i['name'] for i in picked], fetches=fetching, strict=given.get('strict') is True)


def form_spec(form, old=None):
    """设置页的表单 → 一项（secrets 未存）；值像密钥时自动当密钥。"""
    kind = 'stdio' if form.get('type') in (None, 'stdio') else form['type']
    if kind not in ('stdio', 'http', 'sse'):
        raise config.Problem('连接方式只能是本机程序或网址。')
    spec = dict(type=kind)
    if kind == 'stdio':
        command = str(form.get('command') or '').strip()
        if not command:
            raise config.Problem('要填命令，比如 python。')
        if (old or {}).get('cwd'):
            spec['cwd'] = old['cwd']
        args = form.get('args') or ''   # 一个个列好的是软件自己写的（install_preset），编辑框里的是一行字
        args = list(args) if isinstance(args, list) else typed_args(args, (old or {}).get('args') or [])
        spec.update(command=command, args=[('secret', a) if isinstance(a, str) and arg_secret(args, i) else a for i, a in enumerate(args)])
    else:
        url = str(form.get('url') or '').strip()
        spec['url'] = safe_url(url)
    for part in ('env', 'headers'):
        rows = form.get(part) if isinstance(form.get(part), list) else []
        spec[part] = {}
        for row in rows:
            key, value = str(row.get('key') or '').strip(), str(row.get('value') or '')
            if not key:
                continue
            kept = ((old or {}).get(part) or {}).get(key)
            if row.get('secret') and not value and kept:   # 没改的密钥：留着原来那一条；以前没当密钥存的（那时还认不出），这次存进去
                spec[part][key] = kept if isinstance(kept, dict) else ('secret', str(kept))
            else:
                spec[part][key] = ('secret', value) if row.get('secret') or sensitive(key, value) else value
    timeout = form.get('timeout_s')
    if type(timeout) is not int or timeout < 1:
        timeout = timeout_value((old or {}).get('timeout_s'))
    spec['timeout_s'] = min(1200, timeout)
    if kind != 'stdio' and config.oauth_enabled(old or {}):
        spec['oauth'] = dict(old['oauth']) if spec['url'] == old.get('url') else dict(enabled=True)
    return spec


# 名字说得明明白白是 Key 的（API_KEY、和它成对的 ACCESS_KEY_ID、--token、Authorization）。AUTH 不算：AUTH_URL、--no-auth 都不是 Key
KEY_NAME = re.compile(r'(?:(?:KEY|SECRET)(?:S|[-_]?ID)?|(?:PASSWORD|COOKIE|CREDENTIAL)S?|TOKEN|PASSWD|PASSPHRASE|AUTHORIZATION|(?:^|[-_])(?:PASS|PWD|PAT|JWT|BEARER))[-_]?\d*$', re.I)
KEY_OPTION = re.compile(r'(?:^|[-_])(?:NO|NOT|WITHOUT|SKIP|DISABLE|ENABLE|ALLOW|USE|WITH|REQUIRE|IGNORE|INSECURE)[-_]', re.I)   # --no-token、USE_API_KEY：说的是要不要用
# 里面写着地址或文件路径：带斜杠的，连接串，a.example.com、helper.exe、主机:端口 这类
PLACE = re.compile(r'''[/\\]|^~|^localhost\b|(?:^|[;,\s])(?:server|host(?:name)?|addr(?:ess)?|endpoint|data\s?source|database|ur[li])\s*=
                   |^(?:[\w-]+\.)+[a-z]{2,24}(?::\d+)?$|^(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?$|:\d{1,5}$|@[\w-]+(?:\.[\w-]+)+$''', re.I | re.X)
ONOFF = re.compile(r'\s*(?:true|false|yes|no|on|off|none|null|[01])?\s*', re.I)
NAMED_ARG = re.compile(r'(--?[A-Za-z][\w.-]*|[A-Za-z_][\w.-]*)=(?=[^=])')   # --api-key=值、API_KEY=值；末尾补齐用的等号不算


def key_asks(name, new, old):
    """按密钥存着的一处换了值，要不要重新放行。不用回 None；要就回一句补充，说清为什么换个密钥还要问（可以是空的）。
    不用问只有一种：名字说得清是 Key，里面写的也不是地址、文件路径、开关。拿不准的都问。"""
    if any(PLACE.search(v) for v in (new, old)):
        return '（按密钥存着，可里面像是写着地址或文件路径）'
    if not KEY_NAME.search(name) or KEY_OPTION.search(name):
        return '（按密钥存着，可从名字看不出是密钥）'
    return '' if any(ONOFF.fullmatch(v) for v in (new, old)) else None


MORE = '（按密钥存着，可里面还写着别的内容）'


def asks(name, now, was, rows=None):
    """这一处换过以后要不要重新放行，回法和 key_asks 一样。只有软件一直当密钥存着的那一处换了值，才看它是不是只换了 Key；别的一变就问。
    now：文字、没动过的密钥条目，或者新填的密钥 ('secret', 值)。was：原来存着的那一处，没有是 None。
    rows：是参数的，(改过的全部参数, 原来的全部参数, 第几个)；密钥以外的字变了一个就问，密钥那一段里还跟着别的字的，那些字变了也问。"""
    if now == was:
        return None
    new = now[1] if isinstance(now, tuple) else now
    try:
        old = config.read_chunked_secret(was['secret']) if isinstance(was, dict) else was
    except (config.Problem, KeyError):
        return '（原来的密钥读不出来，没法比）'
    if isinstance(new, str) and new == old:
        return None
    if not isinstance(now, tuple) or not isinstance(was, dict):
        return ''
    if not rows:
        return key_asks(name, new, old)
    switches = [before([*row[:rows[2]], text], rows[2]) for row, text in zip(rows, (new, old))]
    cuts = [key_spots(switch, text) for switch, text in zip(switches, (new, old))]
    seen, seen_was = outside(new, cuts[0]), outside(old, cuts[1])
    if seen != seen_was or [spot[2] for spot in cuts[0]] != [spot[2] for spot in cuts[1]]:
        return ''
    command = any(map(str.isspace, ''.join(seen))) and not config.header_arg(switches[0], new)
    for (start, end, key), (start_was, end_was, _) in zip(*cuts):
        pair = new[start:end], old[start_was:end_was]
        if pair[0] == pair[1]:
            continue
        if not key:
            return ''
        after = [re.split(r'(?=[\s,;&|])', text, maxsplit=1)[1:] for text in pair]
        if after[0] != after[1] or command and any(re.search(r'[$`()<>%^\r\n]', text) for text in pair):   # 命令里的 $(…) 也会运行别的
            return MORE
        if (why := key_asks(key, *pair)) is not None:
            return why
    return None


def args_ask(new, old):
    """参数换过以后要不要重新放行。包名、模块名长得再像密钥也不算 Key：前面有开关说清是 Key，写成 --api-key=值 的，或者一整句请求头、一整条命令里的密钥才算。"""
    if len(new) != len(old):
        return ''
    return next((why for i in range(len(new)) if (why := asks('', new[i], old[i], (new, old, i))) is not None), None)


def changes(spec, old):
    """和原来比，除了换 Key 还变了哪几处，写成给人看的叫法（「启动命令」「环境变量「LANG」」）。一处都没有，它在各项目里的放行和开关照旧。
    等多久（timeout_s）不算：工具能做什么没变。"""
    if spec['type'] != old.get('type', 'stdio'):
        return ['连接方式']
    out = ['启动命令'] if any(spec.get(k) != old.get(k) for k in ('command', 'cwd')) else []
    if (why := args_ask(spec.get('args') or [], old.get('args') or [])) is not None:
        out.append('参数' + why)
    out += ['网址'] if spec.get('url') != old.get('url') else []
    for part, said in (('env', '环境变量'), ('headers', '请求头')):
        now, was = spec.get(part) or {}, old.get(part) or {}
        out += [f'{said}「{k}」{why}' for k in dict.fromkeys([*now, *was]) if (why := asks(k, now.get(k), was.get(k))) is not None]
    return out


# 参数一栏：按空格分，双引号里的算一个，引号里面的引号写两遍
WORDS = re.compile(r'"(?:[^"]|"")*"(?!\S)|"[^"]*"|\S+')
MASK = '***'


def unquoted(word):
    return word[1:-1].replace('""', '"') if len(word) > 1 and word[0] == word[-1] == '"' else word


def opened(arg):
    """一个参数的原文；存着的密钥读不出来回 ''。"""
    try:
        return config.read_chunked_secret(arg['secret']) if isinstance(arg, dict) else arg
    except (config.Problem, KeyError):
        return ''


def shown_args(args):
    """一个个参数在编辑框里的写法：只盖住密钥那几段（key_spots），别的照原样，读回来（typed_args）一字不差。
    参数自己就是三个星号的（以前存坏的也有）加上引号，和盖住的分得开。"""
    out = []
    for i, arg in enumerate(args):
        if covered := arg_secret(args, i):
            value = opened(arg)
            arg = MASK.join(outside(value, key_spots(before([*args[:i], value], i), value)))
        plain = arg and arg[0] != '"' and not any(c.isspace() for c in arg) and (covered or arg != MASK and not arg.endswith('=' + MASK))
        out.append(arg if plain else '"' + arg.replace('"', '""') + '"')
    return out


def refilled(text, old, n):
    """编辑框里第 n 个参数只动了密钥后面的字（命令里换了个包、加了个开关）：星号还是原来那个密钥，换回去。密钥前面的字变了的、对不上的回 ''。"""
    value = opened(old[n])
    cut = key_spots(before([*old[:n], value], n), value)
    start, end, _ = cut[0]
    after = text[start + len(MASK):]
    same = len(cut) == 1 and 0 < start and end < len(value) and text.startswith(value[:start] + MASK) and MASK not in after and after[:1] == value[end]
    return value[:end] + after if same else ''


NOT_KEY = re.compile(r'\d{1,5}|\$\{\w+\}|@[\w.-]+/[\w.@^~-]+|(?:[A-Za-z]:|\.{1,2}|~)[\\/][^\s=;&|]*')   # 小数字、${变量名}、@作者/包名、文件路径


def harmless(word):
    """一眼就说得清不是密钥的参数：只有名字的开关，是或否，NOT_KEY 那几样，不带凭据的网址。写着「名字=」「名字:」的看后面那一截。"""
    if SWITCH_NAME.fullmatch(word) or COMMAND.fullmatch(word) or re.fullmatch(r'-[A-Za-z]', word):
        return True
    named = NAMED_ARG.match(word) or config.HEADER_ARG.match(word)
    return any(ONOFF.fullmatch(v) or NOT_KEY.fullmatch(v) or not re.search(r'\s', v) and parsed_url(v) for v in (word, word[named.end():] if named else word))


def typed_args(text, old):
    """编辑框里的参数 → 一个个参数。盖住没动的密钥认回原来存着的那一条，前后加减了别的参数也认得回；认不出是哪一条就说清楚，绝不把三个星号当真的存进去。
    原来盖住的密钥不见了，新填的里面又认不出哪一段是密钥：说不清的几个都当密钥，回 ('secret', 值)，不写进设置文件。"""
    line = lambda word: re.sub(r'[\r\n]', '', word)   # noqa: E731 - 输入框只有一行，参数里的换行显示不出来，没动过的也认回原来的
    words, shown = WORDS.findall(str(text)), [line(w) for w in shown_args(old)]
    typed, hidden, found = [line(w) for w in words], [i for i, w in enumerate(shown) if unquoted(w) != old[i]], {}
    if typed == shown:   # 一处没动
        return list(old)
    for around in (lambda row, i: (row[i], row[i - 1] if i else ''), lambda row, i: row[i]):   # 先认前面那个参数也一样的，剩下的按先后认
        old_at, new_at = {}, {}
        for spots, row, at in ((hidden, shown, old_at), (range(len(typed)), typed, new_at)):
            for n in spots:
                if n not in (found.values() if row is shown else found):
                    at.setdefault(around(row, n), []).append(n)
        for key, spots in old_at.items():
            if len(new_at.get(key, ())) == len(spots):
                found.update(zip(new_at[key], spots))
    args, keys = [old[found[j]] if j in found else unquoted(w) for j, w in enumerate(words)], set()
    lost, plain = [n for n in hidden if n not in found.values()], {w for i, w in enumerate(shown) if i not in hidden}
    for j in [j for j, w in enumerate(typed) if j not in found and MASK in w]:
        kept = {text: n for n in lost if (text := refilled(args[j], old, n))}
        if len(kept) == 1:
            (args[j], n), = kept.items()
            lost.remove(n)
            keys.add(j)
    starred = lambda j: arg_secret(args, j) and any(MASK in args[j][start:end] for start, end, _ in key_spots(before(args, j), args[j]))   # noqa: E731 - "X-API-Key: ***"
    fresh = [j for j, w in enumerate(typed) if j not in found and j not in keys and w not in plain]   # 改过的、新加的
    if hidden and any(MASK in typed[j] and (lost or typed[j] == MASK or typed[j].endswith('=' + MASK) or starred(j)) for j in fresh):
        raise config.Problem('参数里有一处 *** 对不上原来是哪个密钥。把那一处重新填成完整的密钥，再测试并保存。')
    if sum(arg_secret(args, j) for j in fresh) < len(lost):
        keys.update(j for j in fresh if not harmless(args[j]))
    return [('secret', a) if j in keys else a for j, a in enumerate(args)]


@settings_write
def do_save(form):
    given = load(strict=True)
    put_away(given)
    return save(form, given)


def save(form, given, preset=None):
    name = str(form.get('name') or '').strip()
    if not config.NAME.fullmatch(name):
        raise config.Problem('名称只用英文字母、数字、横线和下划线，最多 40 个字。')
    old_name = str(form.get('old') or '')
    if name in given['servers'] and name != old_name:
        raise config.Problem(f'已经有叫 {name} 的外部工具了，换个名字。')
    old = given['servers'].get(old_name) or {}
    spec = form_spec(form, old)
    told, changed = {}, ['名称'] * (name != old_name) + changes(spec, old) if old else []
    if changed or not old:
        if old:
            left = reopen(given, old_name)
            told = dict(reopen=left, changed=changed) if left else dict(reopen_unknown=True, changed=changed) if left is None else {}
        revoke(given, {name, old_name} - {''})
    if preset:
        spec.update(preset=preset['id'], summary=preset['summary'], writes_outside=preset['writes_outside'], calls_models=preset['calls_models'])
        if preset.get('auth') == 'oauth':
            spec.setdefault('oauth', dict(enabled=True))
    for key in ('writes_outside', 'calls_models', 'from', 'preset', 'summary'):
        if key in old:
            spec.setdefault(key, old[key])
    spec.setdefault('writes_outside', bool(form.get('writes_outside')))
    spec.setdefault('calls_models', bool(form.get('calls_models')))
    spec['from'] = spec.get('from') or '手动添加'
    keep = new_keys(given)
    for part in ('env', 'headers'):
        spec[part] = {k: keep(name, k, v[1]) if isinstance(v, tuple) else v for k, v in spec[part].items()}
    if 'args' in spec:
        spec['args'] = [keep(name, f'arg{i}', a[1]) if isinstance(a, tuple) else a for i, a in enumerate(spec['args'])]
    if old_name and old_name != name:
        given['servers'].pop(old_name, None)
        given['default_on'] = [name if n == old_name else n for n in given.get('default_on', [*given['servers'], old_name])]
        for key in mcp_oauth.REF_FIELDS if old_name.lower() != name.lower() else ():
            oauth = spec.get('oauth') or {}
            ref = oauth.get(key)
            if ref and ref.startswith(f'{config.PREFIX}{old_name}/'):
                oauth[key] = keep(name, ref.rsplit('/', 1)[1], config.read_chunked_secret(ref))['secret']
    on = given.setdefault('default_on', [n for n in given['servers']])
    given['servers'][name] = spec
    # 会写项目外、会调别的 AI（按次收费的生成服务也算）的不默认打开，OAuth 的也一样：要在项目里单独允许
    if name not in on and not config.risky(spec) and (preset and preset.get('auth') == 'oauth' or not old_name):
        on.append(name)
    given['strict'] = True
    let_go_keys(given, key_refs(old))   # 换下来的、删掉了的、改名前的
    store(given)
    forget_access(given)
    return dict(ok=True, name=name, **told)


def catalog():
    servers = load()['servers']
    entries = []
    for preset in read(CATALOG) or []:
        name = next((n for n, spec in servers.items() if spec.get('preset') == preset['id']), preset['id'])
        entries.append(dict(preset, name=name, installed=name in servers, logged_in=mcp_oauth.logged_in(servers.get(name, {})),
                            fetches=preset.get('type') == 'stdio' and rpc.fetches(preset.get('command'))))
    return dict(catalog=entries)


def needs(pid):
    """常用工具要先装好的程序在不在（接入的弹框一打开、点「再查一次」时问）：{needs: 结果或 None}。"""
    preset = mcp_needs.preset_of(pid)
    if preset is None:
        raise config.Problem('找不到这个推荐工具。')
    return dict(needs=mcp_needs.shown(mcp_needs.check(preset.get('command'), preset)) if preset.get('type') == 'stdio' else None)


@settings_write
def install_preset(form):
    preset = next((p for p in read(CATALOG) or [] if p['id'] == form.get('id')), None)
    if preset is None:
        raise config.Problem('找不到这个推荐工具。')
    given = load(strict=True)
    name = next((n for n, spec in given['servers'].items() if spec.get('preset') == preset['id']), preset['id'])
    old = given['servers'].get(name) or {}
    values = form.get('values') if isinstance(form.get('values'), dict) else {}
    env = []
    for field in preset.get('env_fields', []):
        key = field['key']
        value = values.get(key, field.get('default', ''))
        if not isinstance(value, str):
            raise config.Problem(f'请填写 {field["label"]}。')
        if field.get('required') and not value.strip() and not (old.get('env') or {}).get(key):
            raise config.Problem(f'请填写 {field["label"]}。')
        env.append(dict(key=key, value=value, secret=field.get('secret', False)))
    for key, value in mirrors(preset, old).items():   # 下载源（国内镜像）：存进这个工具的环境变量，「编辑」里看得到、改得了、删得掉
        env.append(dict(key=key, value=value, secret=False))
    url = form.get('url') or preset.get('url')
    if preset.get('auth') == 'oauth':
        mcp_oauth.checked_url(url) if url != preset.get('url') else safe_url(url)
    return save(dict(name=name, old=name if old else '', type=preset['type'], command=preset.get('command'),
                     args=[*preset.get('args', [])], url=url, env=env, timeout_s=preset['timeout_s']), given, preset)


def mirrors(preset, old=None):
    """这个常用工具第一次下载用的源（presets/mcp_catalog.json 的 mirrors，国内镜像）。重新接入时用户在「编辑」里改过的照旧。"""
    wanted = preset.get('mirrors') or {}
    if not old:
        return dict(wanted)
    had = old.get('env') or {}
    return {k: had[k] for k in wanted if isinstance(had.get(k), str)}   # 删掉了的不再加回去


def same_tool(now, was):
    """测试前后是不是同一个工具：连接方式、命令、文件夹、网址、参数、环境变量、请求头都没变，密钥比的是内容。
    软件自己给登录续了期、把照原样写着的令牌挪进本机系统（put_away），不算变。"""
    parts = lambda spec, value: [spec.get('type', 'stdio'), *(spec.get(k) for k in ('command', 'cwd', 'url')), [value(a) for a in spec.get('args') or []],   # noqa: E731
                                 *({k: value(v) for k, v in (spec.get(part) or {}).items()} for part in ('env', 'headers'))]
    return any(parts(now, value) == parts(was, value) for value in (lambda v: v, opened))


@mcp_oauth.grounded(change=False, later=True)
def do_probe(name):
    owner_only()
    given = load()
    spec = given['servers'].get(name)
    if not spec:
        raise config.Problem(f'没有叫 {name} 的外部工具。')
    os.environ['CREATOR_USER_DIR'] = str(user_dir())
    if spec.get('type', 'stdio') != 'stdio':
        safe_url(spec.get('url') or '')
    found = mcp_launch.probe(dict(spec), given, name=name)
    with mcp_oauth.locked(user_dir()):
        given = load(strict=True)
        current = given['servers'].get(name)
        if not current or not same_tool(current, spec):
            return dict(ok=False, why='测试期间设置变了，请重新测试。')
        current['probe'] = probe_status(found) if 'detail' in found else found
        if found.get('ok'):
            current.pop('untried', None)   # 试通了：以后交给 AI，再没连上也不收回
        store(given)
    return found


def untried(directory=None):
    """还没试通、AI 用不到的外部工具名（导入的 npx、uvx 工具）。无头的 doctor 和开跑前那几行用它。"""
    return [n for n, s in load(directory)['servers'].items() if not config.ready(s)]


def try_tools(names=None):
    """试一次（无头的 mcp-try）：names 不给时试全部还没试通的。[{name, ok, why...}]，试通的从此交给 AI。"""
    out = []
    for name in list(names or untried()):
        try:
            out.append(dict(do_probe(name), name=name))
        except config.Problem as why:
            out.append(dict(name=name, ok=False, why=str(why)))
    return out


def do_probe_new(form):
    owner_only()
    spec = form_spec(form, load()['servers'].get(form.get('old')))
    if spec['type'] == 'stdio' and mcp_needs.preset_of(form.get('preset')):   # 常用工具接入时测的：命令是软件写的
        spec['preset'] = form['preset']
    temporary = {}
    for part in ('env', 'headers'):
        for key, value in spec[part].items():
            if isinstance(value, tuple):
                temporary[f'{part}/{key}'] = value[1]
                spec[part][key] = dict(secret=f'{part}/{key}')
    os.environ['CREATOR_USER_DIR'] = str(user_dir())
    if 'args' in spec:
        for i, arg in enumerate(spec['args']):
            if isinstance(arg, tuple):
                key = str(i)
                temporary[key] = arg[1]
                spec['args'][i] = dict(secret=key)
    return mcp_launch.probe(spec, load(), reader=lambda key: temporary[key] if key in temporary else config.read_secret(key))


RECORDS = dict(approved=config.APPROVED, switches=config.SWITCHES)   # 两份项目记录：放行、开关。键也是 外部工具.json 的 revoked 里那两份名单的键


def records(kind):
    """一份项目记录：{项目: 内容}。没有这份文件回 {}，读不出来抛 Problem。"""
    table = read(user_dir() / RECORDS[kind], strict=True)
    if table is _MISSING:
        return dict(projects={})
    if not isinstance(table, dict) or not isinstance(table.setdefault('projects', {}), dict):
        raise Broken('外部工具的项目记录读不懂，这次没有改工具。')
    return table


def revoke(given, names):
    """删除、改用途、改名和重新使用旧名时：这几个名字以前的放行和项目开关都不算数了。只记进 given，跟这次的改动同一次写进 外部工具.json：
    没存成，放行和开关就都是原来的样子；存成了，旧的放行从那一刻起就不算数（config.approved），不用等 forget_access 清完。
    两份项目记录这会儿坏了、读不到也照记：加、改、移除工具不用等它们修好。"""
    for kind, filename in RECORDS.items():
        if there(user_dir() / filename):
            marks = given.setdefault('revoked', {})
            marks[kind] = sorted({*marks.get(kind, []), *names})


def reopen(given, name):
    """这个工具现在在哪些项目里开着：换了命令或地址以后，它在这些项目里会变成关着，要用户重新打开。回文件夹名（重名的给全路径）；项目记录读不出来回 None。"""
    try:
        switches, passed = records('switches')['projects'], records('approved')['projects']
    except config.Problem:
        return None
    default, on = given.get('default_on', list(given['servers'])), []
    for key in sorted({*switches, *passed}):
        mine = switches.get(key) if isinstance(switches.get(key), dict) else {}
        listed = mine['on'] if isinstance(mine.get('on'), list) else default if name in (passed.get(key) or []) else []   # 没单独改过的项目跟着默认：放行没了就起不来
        if name in listed and name not in (mine.get('off') or []) and (folder := real_folder(key)):
            on.append(folder)
    names = [Path(folder).name or folder for folder in on]
    return [folder if names.count(n) > 1 else n for folder, n in zip(on, names)]


def real_folder(key):
    """项目记录里的键（全小写的路径）→ 文件夹真正的写法；已经删掉的回 ''。只看本机硬盘上的：网络盘、移动盘没接上时一碰就卡很久，照记着的写。"""
    if os.name == 'nt' and ctypes.windll.kernel32.GetDriveTypeW(Path(key).anchor) != 3:   # DRIVE_FIXED
        return key
    return os.path.realpath(key) if os.path.isdir(key) else ''


def forget_access(given, told=True):
    """调用方持有工具配置锁，given 是刚存好的。把不算数的旧放行、旧开关从两份项目记录里清掉，清好一份划掉一份。
    清不掉（记录坏了、被占着）不算出错：记号还在就一直不算数，下次再清。回 {哪一份: 清不掉的原因}。"""
    marks, why = dict(given.get('revoked') or {}), {}
    for kind, names in list(marks.items()):
        try:
            if kind in RECORDS:
                with desk_project._sw_lock() if kind == 'switches' else contextlib.nullcontext():
                    table, changed = records(kind), False
                    for project in table['projects'].values():
                        lists = (project,) if kind == 'approved' else (project.get('on'), project.get('off')) if isinstance(project, dict) else ()
                        for entries in lists:
                            if isinstance(entries, list) and any(n in names for n in entries):
                                entries[:] = [n for n in entries if n not in names]
                                changed = True
                    if changed:
                        atomic(user_dir() / RECORDS[kind], table, told)
            del marks[kind]
        except desk_project.No as error:
            why[kind] = error.out['error']
        except config.Problem as error:
            why[kind] = str(error)
        except OSError:
            why[kind] = '外部工具的设置没读写成，再试一次。'
    if marks != (given.get('revoked') or {}):
        left = {k: v for k, v in given.items() if k != 'revoked'} | (dict(revoked=marks) if marks else {})
        try:
            atomic(user_dir() / config.TOOLS, left, told)
        except OSError:   # 记号没划掉：下次还会再清一遍，那之前不能记新的放行，不然会被一起清掉
            return dict.fromkeys(RECORDS, '外部工具的设置没读写成，再试一次。')
        given.pop('revoked', None)
        given.update(left)
    return why


def tidy():
    """打开设置页时顺手做：上次没清完的接着清，以前照原样存着的密钥挪进本机系统。别处正在改设置就不等，下次再说。
    有活在干时先不动，收拾了也不留回执：成员这时往里写的东西，一轮结束要照旧改回去，用户只是打开一下页面，不能就算成用户改的。"""
    given = load()
    if 'revoked' not in given and not noted_keys() and not any(map(open_args, given['servers'].values())) or facts.at_work() or not (hold := claim(user_dir() / '.oauth.lock')):
        return
    try:
        try:
            given = load(strict=True)
            if put_away(given):
                store(given, told=False)
            forget_access(given, told=False)
        except (config.Problem, OSError):
            pass
        drop_keys()
    finally:
        let_go(hold)


def settled(given, kind, name):
    """要给这个工具记新的放行、新的开关之前：旧的得先清掉，不然下次清的时候会把新的也清掉。"""
    why = forget_access(given).get(kind) if config.revoked(given, kind, name) else None
    if why:
        raise config.Problem(why)


@settings_write
def do_remove(name):
    given = load(strict=True)
    spec = given['servers'].pop(name, None)
    if spec is None:
        raise config.Problem(f'没有叫 {name} 的外部工具。')
    if facts.under_way(others=True):   # 那种活认不出设置是用户改的，干完一律放回开工时的样子：工具连密钥、放行一起回来，AI 接着能用
        raise config.Problem('现在有定时的活，或者别的 AI 软件叫来的活在干。它干完会把外部工具的设置恢复成开工时的样子，现在移除了，工具也会再回来。'
                             '所以这次先没有移除，等它干完再移除一次。')
    revoke(given, {name})
    given['default_on'] = [n for n in given.get('default_on', []) if n != name]
    let_go_keys(given, refs := key_refs(spec))
    store(given)
    forget_access(given)
    left = drop_keys()
    if why := next((left[ref] for ref in refs if ref in left), ''):
        raise config.Problem(f'工具已经移除了。{why}，软件下次打开「外部工具」时会接着删。')
    return dict(ok=True)


@settings_write
def do_default(name, on):
    given = load(strict=True)
    if name not in given['servers']:
        raise config.Problem(f'没有叫 {name} 的外部工具。')
    names = [n for n in given.get('default_on', list(given['servers'])) if n != name]
    given['default_on'] = names + [name] * on
    store(given)
    return dict(ok=True)


@settings_write
def do_strict(on):
    given = load(strict=True)
    given['strict'] = bool(on)
    store(given)
    return dict(ok=True, strict=bool(on))


def edit_args(args):
    return ' '.join(shown_args(args))


def probe_status(probe):
    if not isinstance(probe, dict):
        return None
    if probe.get('ok') is True:
        return {k: probe[k] for k in ('ok', 'tools', 'hidden') if type(probe.get(k)) in (bool, int)}
    if probe.get('oauth_required') is True:
        return dict(ok=False, oauth_required=True, why=config.LOGIN_REQUIRED)
    return dict(ok=False, why='上次测试没连上。')


def described(spec):
    """工具行下面那句：常用工具用目录里的说明；别的写从哪来（「来自 Claude Code」「手动添加」），不写 npx、python 这种命令名。"""
    if spec.get('summary'):
        return spec['summary']
    source = str(spec.get('from') or '').strip()
    if source and source != '手动添加':
        return '来自 ' + '、'.join(SHOWN_AS.get(part.strip(), part.strip()) for part in source.split(',') if part.strip())
    return '手动添加'


def status():
    given = load()
    mounts = read(user_dir() / MOUNTS) or {}
    default = given.get('default_on', list(given['servers']))
    titles = {p['id']: p['title'] for p in read(CATALOG) or [] if isinstance(p, dict) and p.get('id') and p.get('title')}
    return dict(strict=given.get('strict') is True, mounted=bool(mounts), servers=[
        dict(name=name, type=spec.get('type', 'stdio'), **{'from': spec.get('from', '')}, default_on=name in default,
             **({'title': titles[spec['preset']]} if spec.get('preset') in titles else {}),
             writes_outside=bool(spec.get('writes_outside')), calls_models=bool(spec.get('calls_models')), probe=probe_status(spec.get('probe')),
             secrets=sum(isinstance(v, dict) for part in ('env', 'headers') for v in (spec.get(part) or {}).values()) + sum(isinstance(a, dict) for a in spec.get('args') or []),
             oauth=config.oauth_enabled(spec), logged_in=mcp_oauth.logged_in(spec), timeout_s=timeout_value(spec.get('timeout_s')),
             fetches=spec.get('type', 'stdio') == 'stdio' and rpc.fetches(spec.get('command')), ready=config.ready(spec),
             summary=described(spec),
             edit=dict(command=spec.get('command', ''), args=edit_args(spec.get('args') or []),
                       url=spec['url'] if parsed_url(spec.get('url', '')) else '',
                       env=[dict(key=k, value='' if isinstance(v, dict) or sensitive(k, v) else v, secret=isinstance(v, dict) or sensitive(k, v)) for k, v in (spec.get('env') or {}).items()],
                       headers=[dict(key=k, value='' if isinstance(v, dict) or sensitive(k, v) else v, secret=isinstance(v, dict) or sensitive(k, v)) for k, v in (spec.get('headers') or {}).items()]))
        for name, spec in given['servers'].items()])


def let_through(name, folder):
    """这个项目放行过它没有。放行记录坏了、读不到，都当没放行：设置页照常摆出来，点「允许」时换一份新的（do_approve）。"""
    try:
        return config.approved(name, folder)
    except (config.Problem, AttributeError):   # AttributeError：是 JSON，里面不是该有的样子
        return False


def project_file(folder):
    return Path(folder) / '.creator' / 'project.json'


def do_project(folder):
    """这个项目里每个外部工具开没开、有风险的放没放行；own：这个项目单独改过（有自己的名单，不再跟着默认），设置页照这个说现在跟不跟着默认。"""
    given, project = load(), read(project_file(folder)) or {}
    os.environ['CREATOR_USER_DIR'] = str(user_dir())
    # 开关以用户文件夹里记的为准（核心也从那里读）；成员改项目里的 project.json 只能让这里少开、不能多开
    mine = desk_project.mcp_switch(folder, project.get('mcp') if isinstance(project, dict) else None)
    own = isinstance(mine, dict) and isinstance(mine.get('on'), list)
    default = given.get('default_on') if isinstance(given.get('default_on'), list) else list(given['servers'])
    off = mine.get('off') if own and isinstance(mine.get('off'), list) else []
    on = [n for n in given['servers'] if n not in off and (n in mine['on'] and not config.revoked(given, 'switches', n) if own else n in default)]
    passed = {n: let_through(n, folder) for n in given['servers']}   # 要放行才能用的，没放行就写关着：点「开」时会问，不然看着是开、其实起不来
    return dict(project=bool(project), own=own, servers=[dict(name=n, on=n in on and (passed[n] or not config.risky(s)), risky=config.risky(s), approved=passed[n],
                                                     writes_outside=bool(s.get('writes_outside')), calls_models=bool(s.get('calls_models')))
                                                for n, s in given['servers'].items()])


@settings_write
def do_project_set(folder, name, on):
    """项目 .creator/project.json 的 mcp.on 写成完整名单（第一次改时从默认名单抄过来）。只改这一个键，核心读到会照着用。"""
    given = load(strict=True)
    if name not in given['servers']:
        raise config.Problem(f'没有叫 {name} 的外部工具。')
    os.environ['CREATOR_USER_DIR'] = str(user_dir())
    settled(given, 'switches', name)
    if on and config.risky(given['servers'][name]) and not let_through(name, folder):   # 先要用户点「允许这个项目用」
        return dict(ok=False, ask=True)
    default = given.get('default_on')
    defaults = default if isinstance(default, list) else list(given['servers'])
    try:
        out = desk_project.change(folder, 'mcp', name=name, on=on, defaults=defaults, available=list(given['servers']))
        if mcp_oauth.GROUND and out.get('ok'):   # 这个项目里有成员在干活时，是那边的进程替用户写的，不留回执：照用户自己的那一份再写一遍，算用户的
            with desk_project._sw_lock():
                table = records('switches')
                table['projects'][config.project_key(folder)] = dict(on=out['on'], off=[])
                atomic(user_dir() / config.SWITCHES, table)
        return out
    except desk_project.No as error:
        raise config.Problem(error.out['error']) from None


@settings_write
def do_approve(folder, name):
    """放行记录坏了：坏的那份原样另存在旁边，换一份空的，回 again，请用户再点一次。以前的放行跟着没了，只会多问，不会多放。"""
    given = load(strict=True)
    if name not in given['servers']:
        raise config.Problem(f'没有叫 {name} 的外部工具。')
    path = user_dir() / config.APPROVED
    try:
        records('approved')
    except Broken:
        try:
            program_finder._set_aside(path, patiently(lambda: raw_of(path)))
            atomic(path, dict(projects={}))
        except OSError:
            raise config.Problem('记着哪个项目允许用哪个外部工具的文件坏了，软件要换一份新的，可这会儿换不了，多半是它正被别的程序占着。这次没有允许成，等几秒再试一次。') from None
        return dict(ok=False, again=True, error='记着哪个项目允许用哪个外部工具的文件坏了，这次没有允许成。软件已经把坏的那份另外存好，换了一份新的，'
                                                '再点一次「允许这个项目用」就行。其他项目以前允许过的外部工具，也要重新允许一次。')
    settled(given, 'approved', name)
    table = records('approved')   # 旧的放行清掉以后再读一遍
    key = config.project_key(folder)
    listed = table['projects'].get(key) if isinstance(table['projects'].get(key), list) else []
    table['projects'][key] = listed if name in listed else [*listed, name]
    atomic(path, table)
    return dict(ok=True)


@mcp_oauth.grounded(change=False)   # 有活在干时，页面上摆的、编辑框里填的也都是用户自己的那一份
def main(argv):
    sys.stdout.reconfigure(encoding='utf-8')
    form = lambda: json.loads(sys.stdin.buffer.read().decode('utf-8-sig') or '{}')   # noqa: E731
    try:
        owner_only()   # 只有设置页（主进程）调这里；成员的程序带着席位的变量，读也不给
        command, rest = (argv[0], argv[1:]) if argv else ('status', [])
        if command == 'status':
            tidy()
            out = status()
        elif command == 'catalog':
            out = catalog()
        elif command == 'needs':
            out = needs(rest[0])
        elif command == 'install-preset':
            out = install_preset(form())
        elif command == 'oauth-logout':
            out = mcp_oauth.logout(user_dir(), rest[0])
        elif command == 'scan':
            items, seen, skipped = scan()
            have = load()['servers']
            out = dict(found=[dict(shown(i), revision=revision(i), saved=i['name'] in have) for i in items], sources=seen, skipped=skipped)
        elif command == 'import':
            out = do_import(rest)
        elif command == 'save':
            out = do_save(form())
        elif command == 'probe':
            out = do_probe(rest[0])
        elif command == 'probe-new':
            out = do_probe_new(form())
        elif command == 'remove':
            out = do_remove(rest[0])
        elif command == 'default':
            out = do_default(rest[0], rest[1] == 'on')
        elif command == 'strict':
            out = do_strict(rest[0] == 'on')
        elif command == 'project':
            out = do_project(rest[0])
        elif command == 'project-set':
            out = do_project_set(rest[0], rest[1], rest[2] == 'on')
        elif command == 'approve':
            out = do_approve(rest[0], rest[1])
        else:
            raise config.Problem(f'不认识的命令 {command}。')
    except (config.Problem, IndexError, OSError, ValueError) as why:
        out = dict(ok=False, error=str(why) if isinstance(why, config.Problem) else '外部工具的设置没读写成，再试一次。')
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out.get('ok', True) else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
