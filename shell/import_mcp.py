"""设置页「外部工具（MCP）」背后的读写：只读扫描别的软件里配好的外部工具，导入、添加、编辑、删除、测试，项目开关和放行。

    python -B shell/import_mcp.py 命令 [参数]      回一行 JSON；要传表单的命令从标准输入读 JSON

命令：status、scan、import 名字…、save（表单）、probe 名字、probe-new（表单）、remove 名字、default 名字 on|off、strict on|off、
project 项目文件夹、project-set 项目文件夹 名字 on|off、approve 项目文件夹 名字、needs 常用工具编号（它要的 Node.js、uv 在不在）。

只读别的软件的配置，绝不改它们。判为密钥的值存进 Windows 凭据管理器（条目名 creator-mcp/<名字>/<键>），用户目录的
外部工具.json 里只记条目名；不含任何密钥的 外部工具_挂载.json 每次改完都重写一遍，核心只读这一份。
扫描时的家目录可以用 CREATOR_IMPORT_HOME 指到别处（测试用）。
"""
import json
import os
import re
import sys
import tomllib
from functools import wraps
from urllib.parse import parse_qsl, urlsplit
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.desk import project as desk_project  # noqa: E402
from core.gate import facts  # noqa: E402
from plugins.mcp import config, rpc  # noqa: E402
from shell import mcp_needs  # noqa: E402
from tools import mcp_launch, mcp_oauth  # noqa: E402

MOUNTS = '外部工具_挂载.json'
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


def read(path, kind='json', strict=False):
    try:
        raw = Path(path).read_bytes()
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
                raise config.Problem(f'外部工具配置文件（{path}）编码不对，这次没有改，免得丢掉原来的设置。请先备份并检查该文件。') from None
            return None
    try:
        return tomllib.loads(text) if kind == 'toml' else json.loads(strip_comments(text) if kind == 'jsonc' else text)
    except (ValueError, RecursionError, tomllib.TOMLDecodeError):   # nested thousands deep reads as unreadable
        if strict:
            raise config.Problem(f'外部工具配置文件（{path}）坏了，这次没有改，免得丢掉原来的设置。请先备份并修复或删除该文件。') from None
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


def arg_secret(args, index):
    value = args[index]
    if not isinstance(value, str):
        return True
    flag, sep, inline = value.partition('=')
    return (sensitive(args[index - 1] if index else '', value)
            or bool(sep and sensitive(flag, inline)))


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
    """按「命令 + 参数」或网址去重，来源合在一起；名字一样、写法不同的，后来的加来源后缀。"""
    out, keys = {}, {}
    for item in found:
        key = ('url', item['url']) if item['type'] != 'stdio' else ('cmd', Path(item['command']).name.lower(), tuple(item['args']))
        if key in keys:
            had = out[keys[key]]
            had['from'] += [item['source']] if item['source'] not in had['from'] else []
            had['disabled'] = had['disabled'] and item['disabled']
            continue
        name = clean_name(item['raw'])
        if name in out:
            name = clean_name(f'{name}-{item["source"].split()[0].lower()}')
            n = 2
            while name in out:
                name, n = clean_name(f'{clean_name(item["raw"])}-{n}'), n + 1
        out[name], keys[key] = dict(item, name=name, **{'from': [item['source']]}), name
    return list(out.values())


def known(item):
    """presets/mcp_known.json 认出的风险：(写项目外的原因, 会调别的 AI 的原因)。"""
    table = read(KNOWN) or {}
    text = ' '.join([item.get('name', ''), item.get('command', ''), *item.get('args', []), item.get('url', '')]).lower()
    hit = lambda kind: next((k.get('why', '') for k in table.get(kind) or [] if isinstance(k, dict) and str(k.get('match', '')).lower() in text), '')   # noqa: E731
    return hit('writes_outside'), hit('calls_models')


def shown(item):
    """给界面看的一行：不带任何值。"""
    keys = sum(sensitive(k, v) for part in ('env', 'headers') for k, v in item[part].items())
    keys += sum(arg_secret(item['args'], i) for i in range(len(item.get('args', []))))
    keys += bool(item.get('url') and not parsed_url(item['url']))
    outside, models = known(item)
    return dict(name=item['name'], type=item['type'], **{'from': item['from']}, secrets=keys, writes_outside=bool(outside), calls_models=bool(models),
                why=outside or models, disabled=item['disabled'], summary=summary(item))


# ---- 用户目录里的两份文件

def load(directory=None, strict=False):
    given = read((directory or user_dir()) / config.TOOLS, strict=strict)
    if strict and given is not _MISSING and (not isinstance(given, dict) or ('servers' in given and not isinstance(given['servers'], dict))):
        raise config.Problem('外部工具配置文件格式不对，这次没有改，免得丢掉原来的设置。')
    given = given if isinstance(given, dict) else {}
    given.setdefault('version', 1)
    given['servers'] = given.get('servers') if isinstance(given.get('servers'), dict) else {}
    return given


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'{path.name}.{os.getpid()}.tmp')
    tmp.write_bytes(text := (json.dumps(data, ensure_ascii=False, indent=1) + '\n').encode('utf-8'))
    facts.wrote(path, text)   # 先留回执再换上：用户在窗口里改的，成员干活时一轮结束不被当成成员改的改回去
    os.replace(tmp, path)


def store(given, directory=None):
    """外部工具.json 和不含密钥的 外部工具_挂载.json 一起写。"""
    directory = directory or user_dir()
    atomic(directory / config.TOOLS, given)
    # 挂给 AI 程序的只有能用的：导入的 npx、uvx 工具还没试通的不挂，试通以后存一次就挂上
    names = [n for n in given['servers'] if config.NAME.fullmatch(n) and config.ready(given['servers'][n])]
    timeouts = {n: min(1200, s) for n in names if (s := timeout_value(given['servers'][n].get('timeout_s'))) > config.TIMEOUT_S}
    mounts = dict(python=sys.executable, launcher=str(ROOT / 'tools' / 'mcp_launch.py'), servers=names,
                  default_on=[n for n in given.get('default_on', names) if n in names], strict=given.get('strict') is True)
    if timeouts:
        mounts['timeouts'] = timeouts
    atomic(directory / MOUNTS, mounts)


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
            return func(*args, **kwargs)
    return locked


def keep_secret(name, key, value):
    target = f'{config.PREFIX}{name}/{key}'
    mcp_launch.write_secret(target, value)
    return {'secret': target}


def saved_spec(item, name):
    """导入的一项 → 外部工具.json 里的一项：判为密钥的值存进凭据管理器。"""
    spec = dict(type=item['type'], **{'from': ', '.join(item.get('from') or [item.get('source', '')])})
    if item['type'] != 'stdio':
        spec['url'] = safe_url(item['url'])
    for part in ('env', 'headers'):
        spec[part] = {k: keep_secret(name, k, v) if sensitive(k, v) else v for k, v in item[part].items()}
    if item['type'] == 'stdio':
        spec.update(command=item['command'], args=[keep_secret(name, f'arg{i}', a) if arg_secret(item['args'], i) else a for i, a in enumerate(item['args'])])
        if item.get('cwd'):
            spec['cwd'] = item['cwd']
    outside, models = known(item)
    spec.update(writes_outside=bool(outside), calls_models=bool(models), timeout_s=config.TIMEOUT_S)
    return spec


def drop_secrets(spec):
    for value in [*(spec.get('env') or {}).values(), *(spec.get('headers') or {}).values(), *(spec.get('args') or [])]:
        if isinstance(value, dict) and str(value.get('secret', '')).startswith(config.PREFIX):
            mcp_launch.delete_chunked_secret(value['secret'])
    mcp_oauth.clear_credentials(spec.get('oauth') or {})


@settings_write
def do_import(names):
    items, _, _ = scan()
    picked = [i for i in items if i['name'] in names]
    for item in picked:
        if item['type'] != 'stdio':
            safe_url(item['url'])
    given = load(strict=True)
    for item in picked:
        given['servers'][item['name']] = saved_spec(item, item['name'])
        if item['type'] == 'stdio' and rpc.fetches(item['command']):   # npx、uvx 起的：第一次下载用国内源，存进它的环境变量；试通之前不交给 AI
            given['servers'][item['name']]['env'].update(mcp_needs.mirrors_for(item['command'], given['servers'][item['name']]['env']))
            given['servers'][item['name']]['untried'] = True
        on = given.setdefault('default_on', [n for n in given['servers'] if n != item['name']])
        if not item['disabled'] and not any(known(item)) and item['name'] not in on:
            on.append(item['name'])
    if picked:
        given['strict'] = True   # 导入过以后，每位成员都只用这里的外部工具
    store(given)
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
        args, kept = split_args(form.get('args') or ''), (old or {}).get('args') or []
        spec.update(command=command, args=[kept[i] if a == '***' and i < len(kept) and isinstance(kept[i], dict)
                                          else ('secret', a) if arg_secret(args, i) else a for i, a in enumerate(args)])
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
            if row.get('secret') and not value and isinstance(kept, dict):   # 没改的密钥：留着原来那一条
                spec[part][key] = kept
            else:
                spec[part][key] = ('secret', value) if row.get('secret') or sensitive(key, value) else value
    timeout = form.get('timeout_s')
    if type(timeout) is not int or timeout < 1:
        timeout = timeout_value((old or {}).get('timeout_s'))
    spec['timeout_s'] = min(1200, timeout)
    if kind != 'stdio' and config.oauth_enabled(old or {}):
        spec['oauth'] = dict(old['oauth']) if spec['url'] == old.get('url') else dict(enabled=True)
    return spec


def split_args(text):
    """参数一栏：按空格分，双引号里的算一个。"""
    return [a[1:-1] if len(a) > 1 and a[0] == a[-1] == '"' else a for a in re.findall(r'"[^"]*"|\S+', str(text))]


@settings_write
def do_save(form):
    return save(form, load(strict=True))


def save(form, given, preset=None):
    name = str(form.get('name') or '').strip()
    if not config.NAME.fullmatch(name):
        raise config.Problem('名称只用英文字母、数字、横线和下划线，最多 40 个字。')
    old_name = str(form.get('old') or '')
    if name in given['servers'] and name != old_name:
        raise config.Problem(f'已经有叫 {name} 的外部工具了，换个名字。')
    old = given['servers'].get(old_name) or {}
    spec = form_spec(form, old)
    if preset:
        spec.update(preset=preset['id'], summary=preset['summary'], writes_outside=preset['writes_outside'], calls_models=preset['calls_models'])
        if preset.get('auth') == 'oauth':
            spec.setdefault('oauth', dict(enabled=True))
    for part in ('env', 'headers'):
        spec[part] = {k: keep_secret(name, k, v[1]) if isinstance(v, tuple) else v for k, v in spec[part].items()}
    if 'args' in spec:
        spec['args'] = [keep_secret(name, f'arg{i}', a[1]) if isinstance(a, tuple) else a for i, a in enumerate(spec['args'])]
    keep = {v['secret'] for part in ('env', 'headers') for v in spec[part].values() if isinstance(v, dict)}
    for part in ('env', 'headers'):   # 删掉了的、改名前的旧密钥条目
        for value in (old.get(part) or {}).values():
            if isinstance(value, dict) and value.get('secret') not in keep:
                mcp_launch.delete_secret(value['secret'])
    for key in ('writes_outside', 'calls_models', 'from', 'preset', 'summary'):
        if key in old:
            spec.setdefault(key, old[key])
    spec.setdefault('writes_outside', bool(form.get('writes_outside')))
    spec.setdefault('calls_models', bool(form.get('calls_models')))
    spec['from'] = spec.get('from') or '手动添加'
    if old_name and old_name != name:
        given['servers'].pop(old_name, None)
        given['default_on'] = [name if n == old_name else n for n in given.get('default_on', [*given['servers'], old_name])]
        for key in mcp_oauth.REF_FIELDS:
            oauth = spec.get('oauth') or {}
            ref = oauth.get(key)
            if ref and ref.startswith(f'{config.PREFIX}{old_name}/'):
                new_ref = f'{config.PREFIX}{name}/{ref.rsplit("/", 1)[1]}'
                if new_ref.lower() != ref.lower():
                    mcp_launch.write_chunked_secret(new_ref, config.read_chunked_secret(ref))
                oauth[key] = new_ref
    on = given.setdefault('default_on', [n for n in given['servers']])
    given['servers'][name] = spec
    # 会写项目外、会调别的 AI（按次收费的生成服务也算）的不默认打开，OAuth 的也一样：要在项目里单独允许
    if name not in on and not config.risky(spec) and (preset and preset.get('auth') == 'oauth' or not old_name):
        on.append(name)
    given['strict'] = True
    store(given)
    current_refs = {spec['oauth'].get(key, '').lower() for key in mcp_oauth.REF_FIELDS} if config.oauth_enabled(spec) else set()
    mcp_oauth.clear_credentials({key: ref for key, ref in (old.get('oauth') or {}).items()
                                 if key in mcp_oauth.REF_FIELDS and ref and ref.lower() not in current_refs})
    return dict(ok=True, name=name)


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
                     args=' '.join(preset.get('args', [])), url=url, env=env, timeout_s=preset['timeout_s']), given, preset)


def mirrors(preset, old=None):
    """这个常用工具第一次下载用的源（presets/mcp_catalog.json 的 mirrors，国内镜像）。重新接入时用户在「编辑」里改过的照旧。"""
    wanted = preset.get('mirrors') or {}
    if not old:
        return dict(wanted)
    had = old.get('env') or {}
    return {k: had[k] for k in wanted if isinstance(had.get(k), str)}   # 删掉了的不再加回去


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
        if current and (current.get('url'), current.get('command')) == (spec.get('url'), spec.get('command')):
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


@settings_write
def do_remove(name):
    given = load(strict=True)
    spec = given['servers'].pop(name, None)
    if spec is None:
        raise config.Problem(f'没有叫 {name} 的外部工具。')
    drop_secrets(spec)
    given['default_on'] = [n for n in given.get('default_on', []) if n != name]
    store(given)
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
    return ' '.join('***' if arg_secret(args, i) else f'"{a}"' if not a or any(c.isspace() for c in a) else a
                    for i, a in enumerate(args))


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
    on = [n for n in given['servers'] if n in (mine['on'] if own else default) and n not in off]
    return dict(project=bool(project), own=own, servers=[dict(name=n, on=n in on, risky=config.risky(s), approved=config.approved(n, folder),
                                                     writes_outside=bool(s.get('writes_outside')), calls_models=bool(s.get('calls_models')))
                                                for n, s in given['servers'].items()])


def do_project_set(folder, name, on):
    """项目 .creator/project.json 的 mcp.on 写成完整名单（第一次改时从默认名单抄过来）。只改这一个键，核心读到会照着用。"""
    owner_only()
    given = load()
    if name not in given['servers']:
        raise config.Problem(f'没有叫 {name} 的外部工具。')
    os.environ['CREATOR_USER_DIR'] = str(user_dir())
    if on and config.risky(given['servers'][name]) and not config.approved(name, folder):   # 先要用户点「允许这个项目用」
        return dict(ok=False, ask=True)
    default = given.get('default_on')
    defaults = default if isinstance(default, list) else list(given['servers'])
    try:
        return desk_project.change(folder, 'mcp', name=name, on=on, defaults=defaults, available=list(given['servers']))
    except desk_project.No as error:
        raise config.Problem(error.out['error']) from None


@settings_write
def do_approve(folder, name):
    path = user_dir() / config.APPROVED
    table = read(path, strict=True)
    if table is not _MISSING and (not isinstance(table, dict) or ('projects' in table and not isinstance(table['projects'], dict))):
        raise config.Problem('外部工具放行记录格式不对，这次没有改，免得丢掉原来的放行记录。')
    table = table if isinstance(table, dict) else {}
    projects = table.setdefault('projects', {})
    listed = projects.setdefault(config.project_key(folder), [])
    if name not in listed:
        listed.append(name)
    atomic(path, table)
    return dict(ok=True)


def main(argv):
    sys.stdout.reconfigure(encoding='utf-8')
    form = lambda: json.loads(sys.stdin.buffer.read().decode('utf-8-sig') or '{}')   # noqa: E731
    try:
        owner_only()   # 只有设置页（主进程）调这里；成员的程序带着席位的变量，读也不给
        command, rest = (argv[0], argv[1:]) if argv else ('status', [])
        if command == 'status':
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
            out = dict(found=[dict(shown(i), saved=i['name'] in have) for i in items], sources=seen, skipped=skipped)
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
