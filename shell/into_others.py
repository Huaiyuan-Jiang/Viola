"""把小薇装进用户自己用的别家 AI 软件（Claude Code、Codex……），让那边也能叫小薇干活。第一次打开那一步和设置页用它。

    python -B shell/into_others.py 命令 [参数]      回一行 JSON

命令：status、install 家…、try 家、uninstall 家、answer yes|no、snippet。

规矩（改别的软件的配置，最严一档）：
- 只写用户点了「是」的那几家；写之前把原文件复制一份到用户目录的「装进别家的备份」，备份不覆盖、不删。
- 只在原文里插进一段连续的字：别的字节（格式、注释、顺序、BOM、换行符、编码）一个不动。写之前把新旧两份都解析一遍，
  除了多出我们这一条以外必须完全一样，否则不写。文件读不懂、我们的名字已经被别人占了，也不写，照实说。
- 卸掉时在现在的文件里重新找到我们那一条、只拿掉它；用户之后自己改的别的东西都留着。不拿备份盖回去。
- 写的时候别家可能也在写：读完到换上之间文件变了就重来，换上用同目录临时文件 + 原子替换。
- 家目录由 CREATOR_HOOKUP_HOME 指到别处（测试只用假的家目录）；用户目录同 import_mcp（CREATOR_USER_DIR）。
"""
import json
import os
import re
import shutil
import sys
import time
import tomllib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

LEDGER = '装进别家.json'
BACKUPS = '装进别家的备份'
APP = '小薇'

# 每一家：给人看的名字、认出它的地方（家目录下的文件夹或程序名）、配置文件、格式、放 MCP 的那个键、一条长什么样、能不能自动写。
# auto=False 的只认得出、只给能复制的接法（配置位置在本机实物和官方说明上没对上，见 乙_各家配置核对.md）。
HOSTS = {
    'claude': dict(title='Claude Code', dirs=['.claude'], exe=['claude'], files=['.claude.json'], kind='json', key='mcpServers', shape='std', auto=True,
                   providers=['claude']),
    'codex': dict(title='Codex', dirs=['.codex'], exe=['codex'], files=['.codex/config.toml'], kind='toml', key='mcp_servers', shape='toml', auto=True,
                  providers=['codex']),
    'gemini': dict(title='Gemini CLI', dirs=['.gemini'], exe=['gemini'], files=['.gemini/settings.json'], kind='jsonc', key='mcpServers', shape='std', auto=True,
                   providers=['gemini', 'agy']),
    'opencode': dict(title='OpenCode', dirs=['.config/opencode'], exe=['opencode'], files=['.config/opencode/opencode.json', '.config/opencode/opencode.jsonc'],
                     kind='jsonc', key='mcp', shape='opencode', auto=True, providers=['opencode']),
    'kimi': dict(title='Kimi Code', dirs=['.kimi-code', '.kimi'], exe=['kimi'], files=['.kimi-code/mcp.json'], kind='json', key='mcpServers', shape='std', auto=True,
                 providers=['kimi']),
    'cursor': dict(title='Cursor', dirs=['.cursor'], exe=['cursor'], files=['.cursor/mcp.json'], kind='jsonc', key='mcpServers', shape='typed', auto=True, providers=[]),   # 官方字段表说 type 必填
    'trae': dict(title='Trae', dirs=['.trae', '.trae-cn'], exe=['trae'], files=[], kind='json', key='mcpServers', shape='std', auto=False, providers=[]),
    'workbuddy': dict(title='WorkBuddy', dirs=['.workbuddy', '.workbuddy-ai'], exe=['workbuddy'], files=[], kind='json', key='mcpServers', shape='std', auto=False,
                      providers=[]),
    'codebuddy': dict(title='CodeBuddy', dirs=['.codebuddy'], exe=['codebuddy', 'cbc'], files=[], kind='json', key='mcpServers', shape='std', auto=False,
                      providers=['codebuddy']),
}
ORDER = list(HOSTS)


class Refuse(Exception):
    """没写、没卸：一句大白话原因。"""


def home():
    return Path(os.environ.get('CREATOR_HOOKUP_HOME') or Path.home())


def user_dir():
    return Path(os.environ.get('CREATOR_USER_DIR') or Path(os.environ.get('APPDATA') or Path.home() / '.config') / APP)


# ── 装进去的那条命令：照甲的接口约定（接口约定.md 第 1、2 节）向小薇要，不自己拼。名字固定 xiaowei，--from 写哪一家 ──
FROM = {'claude': 'claude-code', 'codex': 'codex', 'gemini': 'gemini-cli', 'kimi': 'kimi-code', 'opencode': 'opencode', 'cursor': 'cursor',
        'trae': 'trae', 'workbuddy': 'workbuddy', 'codebuddy': 'codebuddy', 'other': 'other'}
FREE = 'xiaowei_try'   # 试一句调的不花钱的那个函数（约定第 3 节）
NOT_YET = '这一版的小薇还不能被别的 AI 叫，更新以后再装。'


def launch(hid):
    """{name, command, args, env, free}。窗口里由 into-others-ipc.cjs 先向 mcp-entry.cjs 要好、经 CREATOR_HOOKUP_SPEC 交进来；
    单独跑本脚本时走约定里的命令行 python -m headless mcp-entry --from <家> --json。"""
    given = os.environ.get('CREATOR_HOOKUP_SPEC')
    if given:
        try:
            spec = json.loads(given)
        except ValueError:
            spec = None
    else:
        import subprocess
        try:
            done = subprocess.run([sys.executable, '-B', '-m', 'headless', 'mcp-entry', '--from', FROM[hid], '--json'], cwd=str(ROOT), capture_output=True,
                                  text=True, encoding='utf-8', timeout=60, creationflags=0x08000000 if os.name == 'nt' else 0)
            spec = json.loads(done.stdout.strip().splitlines()[-1]) if done.returncode == 0 and done.stdout.strip() else None
        except (OSError, ValueError, subprocess.TimeoutExpired):
            spec = None
    if not isinstance(spec, dict) or not isinstance(spec.get('command'), str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', str(spec.get('name') or '')):
        raise Refuse(NOT_YET)
    return dict(name=spec['name'], command=spec['command'], args=[str(a) for a in spec.get('args') or []],
                env={str(k): str(v) for k, v in (spec.get('env') or {}).items()}, free=spec.get('free', FREE) or '')


def entry_value(shape, spec):
    if shape == 'opencode':
        out = dict(type='local', command=[spec['command'], *spec['args']], enabled=True)
        if spec['env']:
            out['environment'] = spec['env']
        return out
    out = dict(type='stdio') if shape == 'typed' else {}
    out.update(command=spec['command'], args=spec['args'])
    if spec['env']:
        out['env'] = spec['env']
    return out


def spec_of(shape, value):
    """从别家配置里读回来的那一条 → {command, args, env}（「试一句」照它起，起的就是别家会起的那个）。"""
    if not isinstance(value, dict):
        return None
    if shape == 'opencode':
        cmd = value.get('command')
        if not isinstance(cmd, list) or not cmd or not all(isinstance(c, str) for c in cmd):
            return None
        return dict(command=cmd[0], args=cmd[1:], env=dict(value.get('environment') or {}))
    if not isinstance(value.get('command'), str):
        return None
    return dict(command=value['command'], args=[str(a) for a in value.get('args') or []], env={str(k): str(v) for k, v in (value.get('env') or {}).items()})


# ── 读文件：原样的字节 → (文字, 编码, BOM, 换行符) ──
def load_text(path):
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise Refuse('这家的设置文件打不开，可能正被它自己占着，关掉它再试。') from error
    bom = raw.startswith(b'\xef\xbb\xbf')
    body = raw[3:] if bom else raw
    for enc in ('utf-8', 'gb18030'):
        try:
            text = body.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise Refuse('这家的设置文件我读不懂，没敢改。')
    nl = '\r\n' if '\r\n' in text else '\n'
    return dict(raw=raw, text=text, enc=enc, bom=bom, nl=nl)


def encode(text, info):
    data = text.encode(info['enc'] if info else 'utf-8')
    return (b'\xef\xbb\xbf' + data) if info and info['bom'] else data


def strip_comments(text):
    """JSONC → JSON：去掉字符串外的注释和多出来的逗号（和 import_mcp 一样的算法）。"""
    from shell.import_mcp import strip_comments as strip
    return strip(text)


def parse(text, kind):
    try:
        if kind == 'toml':
            return tomllib.loads(text)
        return json.loads(strip_comments(text) if kind == 'jsonc' else text) if text.strip() else {}
    except (ValueError, RecursionError, tomllib.TOMLDecodeError):
        return None


# ── JSON / JSONC 里定位：不解析成对象再写回，只找位置 ──
def skip(text, i):
    """跳过空白和注释，回下一个有意义的字的位置。"""
    n = len(text)
    while i < n:
        c = text[i]
        if c in ' \t\r\n':
            i += 1
        elif text.startswith('//', i):
            j = text.find('\n', i)
            i = n if j < 0 else j
        elif text.startswith('/*', i):
            j = text.find('*/', i + 2)
            i = n if j < 0 else j + 2
        else:
            return i
    return n


def string_end(text, i):
    """text[i] 是开头的引号：回字符串结束后的位置。"""
    i += 1
    while i < len(text):
        if text[i] == '\\':
            i += 2
            continue
        if text[i] == '"':
            return i + 1
        i += 1
    raise ValueError('字符串没结束')


def value_end(text, i):
    """从值的第一个字开始，回值结束后的位置。"""
    c = text[i]
    if c == '"':
        return string_end(text, i)
    if c in '{[':
        depth, j = 0, i
        while j < len(text):
            j = skip(text, j)
            if j >= len(text):
                break
            ch = text[j]
            if ch == '"':
                j = string_end(text, j)
                continue
            if ch in '{[':
                depth += 1
            elif ch in '}]':
                depth -= 1
                if depth == 0:
                    return j + 1
            j += 1
        raise ValueError('括号没配上')
    m = re.compile(r'[^\s,}\]/]+').match(text, i)
    if not m:
        raise ValueError('值不对')
    return m.end()


def members(text, open_at):
    """text[open_at] 是 '{'：回 ([{key, k0, v0, v1}], 收尾 '}' 的位置)。k0 键开头的引号，v0/v1 值的头尾。"""
    out, i = [], skip(text, open_at + 1)
    while i < len(text) and text[i] != '}':
        if text[i] != '"':
            raise ValueError('键不对')
        k1 = string_end(text, i)
        key = json.loads(text[i:k1])
        j = skip(text, k1)
        if text[j] != ':':
            raise ValueError('少冒号')
        v0 = skip(text, j + 1)
        v1 = value_end(text, v0)
        out.append(dict(key=key, k0=i, v0=v0, v1=v1))
        i = skip(text, v1)
        if i < len(text) and text[i] == ',':
            i = skip(text, i + 1)
    if i >= len(text):
        raise ValueError('对象没结束')
    return out, i


def line_indent(text, at):
    start = text.rfind('\n', 0, at) + 1
    m = re.match(r'[ \t]*', text[start:at])
    return m.group(0) if m and start + len(m.group(0)) == at else None


def unit_of(text):
    m = re.search(r'\n([ \t]+)\S', text)
    if not m:
        return '  '
    ind = m.group(1)
    return '\t' if ind.startswith('\t') else ' ' * min(len(ind), 4)


def dumped(value, indent, unit, nl):
    body = json.dumps(value, ensure_ascii=False, indent=len(unit) if unit != '\t' else '\t')
    return body.replace('\n', nl + indent)


def line_end(text, i):
    """i 之后这一行剩下的只有空白或一个 // 注释：回这一行换行符的位置（插在注释后面，注释还跟着原来那一项）；否则回 None。"""
    j = text.find('\n', i)
    j = len(text) if j < 0 else (j - 1 if j > 0 and text[j - 1] == '\r' else j)
    rest = text[i:j].strip()
    return j if not rest or rest.startswith('//') else None


def insert_member(text, open_at, key, value, nl):
    """在对象（text[open_at] 是 '{'）末尾加一个成员。前一项后面补一个逗号（它本来没有的话），我们这一项另起一行接在前一项那行的末尾
    （那行的 // 注释还留在原处）。回新文字。"""
    found, close = members(text, open_at)
    unit = unit_of(text)
    name = json.dumps(key, ensure_ascii=False)
    if found:
        last = found[-1]
        ind = line_indent(text, last['k0'])
        tail = skip(text, last['v1'])
        trailing = text[tail] == ','   # 用户写了收尾的逗号（JSONC 许可）：我们这一项也带一个
        after = tail + 1 if trailing else last['v1']
        at = line_end(text, after) if ind is not None else None
        if at is None:   # 一行里写完的对象：接在后面
            piece = (' ' if trailing else ', ') + name + ': ' + dumped(value, '', unit, nl) + (',' if trailing else '')
            return text[:after] + piece + text[after:]
        piece = nl + ind + name + ': ' + dumped(value, ind, unit, nl) + (',' if trailing else '')
        text = text[:at] + piece + text[at:]
        return text if trailing else text[:last['v1']] + ',' + text[last['v1']:]
    outer = line_indent(text, open_at)
    if outer is None:
        outer = re.match(r'[ \t]*', text[text.rfind('\n', 0, open_at) + 1:]).group(0)
    ind = outer + unit
    piece = nl + ind + name + ': ' + dumped(value, ind, unit, nl)
    if not text[open_at + 1:close].strip():   # 空对象 {} 或 { }：收尾的 } 另起一行
        piece += nl + outer
    return text[:open_at + 1] + piece + text[open_at + 1:]


def remove_member(text, open_at, key):
    """在对象里找到 key 这一个成员，只拿掉它和它带来的那个逗号；别的字（注释、空白、别的成员）都不动。找不到回 None。
    和 insert_member 互逆：装上再卸掉，中间没别的改动时字节一模一样。"""
    found, close = members(text, open_at)
    idx = next((n for n, m in enumerate(found) if m['key'] == key), None)
    if idx is None:
        return None
    me = found[idx]
    after = skip(text, me['v1'])
    comma_after = after < len(text) and text[after] == ','
    last = idx == len(found) - 1
    own_line = line_indent(text, me['k0']) is not None
    if own_line:   # 从我们这一行前面的换行符拿起
        start = text.rfind('\n', 0, me['k0'])
        start = start - 1 if start > 0 and text[start - 1] == '\r' else start
    else:
        start = me['k0']
    if idx == 0 and last:
        if not (text[open_at + 1:me['k0']].strip() or text[(after + 1) if comma_after else me['v1']:close].strip()):
            return text[:open_at + 1] + text[close:]   # 只剩我们这一个：回到空对象
        return text[:start] + text[(after + 1) if comma_after else me['v1']:]
    if not last:   # 后面还有别人：连我们后面的逗号一起拿掉
        if not own_line:
            rest = text[after + 1:]
            return text[:me['k0']] + (rest[1:] if rest[:1] == ' ' else rest)
        return text[:start] + text[after + 1:]
    prev = found[idx - 1]
    pc = skip(text, prev['v1'])   # 前一项后面的逗号
    if comma_after:   # 收尾逗号的写法：前一项的逗号本来就有，留着
        return text[:start] + text[after + 1:] if own_line else text[:pc + 1] + text[after + 1:]
    if not own_line:
        return text[:pc] + text[me['v1']:]
    out = text[:start] + text[me['v1']:]
    return out[:pc] + out[pc + 1:] if out[pc] == ',' else out


def root_open(text):
    i = skip(text, 0)
    if i >= len(text) or text[i] != '{':
        raise ValueError('不是对象')
    return i


def json_add(text, host, name, value, nl):
    """回 (新文字, 记账)。记账里 made_key 表示 mcpServers 这个键是我们加的（卸的时候它空了就一起拿掉）。"""
    key = host['key']
    if not text.strip():
        body = {key: {name: value}}
        return dumped(body, '', '  ', nl) + nl, dict(made_file=True)
    r = root_open(text)
    found, _ = members(text, r)
    box = next((m for m in found if m['key'] == key), None)
    if box is None:
        return insert_member(text, r, key, {name: value}, nl), dict(made_key=True)
    if text[box['v0']] != '{':
        raise Refuse('这家的设置文件里外部工具那一栏的样子不对，没敢改。')
    inner = text[box['v0'] + 1:box['v1'] - 1]
    return insert_member(text, box['v0'], name, value, nl), (dict(inner=inner) if not inner.strip() else {})


def json_remove(text, host, name, made_key, inner=None):
    key = host['key']
    r = root_open(text)
    found, _ = members(text, r)
    box = next((m for m in found if m['key'] == key), None)
    if box is None or text[box['v0']] != '{':
        return None
    new = remove_member(text, box['v0'], name)
    if new is None:
        return None
    if inner is not None and not made_key:   # 这一栏装之前是空的：卸完把它原来的空白放回去（{ }、换行都照旧）
        r = root_open(new)
        box = next((m for m in members(new, r)[0] if m['key'] == key), None)
        if box and new[box['v0']] == '{' and not new[box['v0'] + 1:box['v1'] - 1].strip():
            new = new[:box['v0'] + 1] + inner + new[box['v1'] - 1:]
    if made_key:   # 这一栏是我们建的、拿掉以后空了：整栏一起拿掉，回到装之前的样子
        r = root_open(new)
        found, _ = members(new, r)
        box = next((m for m in found if m['key'] == key), None)
        if box and new[box['v0']] == '{' and not members(new, box['v0'])[0] and not re.search(r'//|/\*', new[box['v0']:box['v1']]):
            new = remove_member(new, r, key)
    return new


# ── TOML（Codex）：在文件末尾接一张表；卸的时候拿掉这张表 ──
def toml_str(s):
    return json.dumps(s, ensure_ascii=False)


def toml_block(name, spec, nl):
    lines = [f'[mcp_servers.{name}]', f'command = {toml_str(spec["command"])}', 'args = [' + ', '.join(toml_str(a) for a in spec['args']) + ']',
             'startup_timeout_sec = 30', 'tool_timeout_sec = 120']   # 约定第 1 节：Codex 多写这两项
    if spec['env']:
        lines.append('env = { ' + ', '.join(f'{toml_str(k)} = {toml_str(v)}' for k, v in spec['env'].items()) + ' }')
    return nl.join(lines) + nl


def toml_add(text, name, spec, nl):
    if not text:
        sep = ''
    elif text.endswith(nl + nl) or text.endswith('\n\n'):
        sep = ''
    elif text.endswith('\n'):
        sep = nl
    else:
        sep = nl + nl
    return text + sep + toml_block(name, spec, nl), dict(sep=sep)


HEADER = re.compile(r'^[ \t]*\[[ \t]*mcp_servers[ \t]*\.[ \t]*(?:"([^"]+)"|\'([^\']+)\'|([A-Za-z0-9_-]+))[ \t]*\][ \t]*(?:#.*)?$')


def toml_remove(text, name, sep):
    lines = text.splitlines(keepends=True)
    start = next((n for n, ln in enumerate(lines) if (m := HEADER.match(ln.rstrip('\r\n'))) and name in m.groups()), None)
    if start is None:
        return None
    end = start + 1
    while end < len(lines):   # 到下一张不是我们的表为止；我们的子表（用户自己加的 env 子表）也算这一条
        s = lines[end].strip()
        if s.startswith('[') and not s.startswith(f'[mcp_servers.{name}.'):
            break
        end += 1
    while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].strip().startswith('#')):   # 表尾的注释、空行多半是写给下一张的：留着
        end -= 1
    head = ''.join(lines[:start])
    rest = ''.join(lines[end:])
    if sep and head.endswith(sep) and not rest:   # 我们在末尾加的空行一起收回
        head = head[:-len(sep)]
    return head + rest


# ── 一家：配置文件在哪、读、写 ──
def config_path(host):
    h = home()
    for rel in host['files']:
        if (h / rel).exists():
            return h / rel
    return h / host['files'][0] if host['files'] else None


def found(host):
    h = home()
    return any((h / d).is_dir() for d in host['dirs']) or any(shutil.which(e) for e in host['exe']) or \
        any((h / f).exists() for f in host['files'])


def ledger():
    try:
        data = json.loads((user_dir() / LEDGER).read_text('utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_ledger(data):
    path = user_dir() / LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), 'utf-8')
    os.replace(tmp, path)


def backup(hid, path, raw):
    folder = user_dir() / BACKUPS / hid
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    for n in range(1000):
        dest = folder / f'{stamp}-{n:03d}-{path.name}'
        try:
            with open(dest, 'xb') as f:   # 不覆盖已有的备份
                f.write(raw)
            return str(dest)
        except FileExistsError:
            continue
    raise Refuse('备份没做成，没敢改。')


def entry_in(data, host, name):
    box = (data or {}).get(host['key'])
    return box.get(name) if isinstance(box, dict) else None


def without(data, host, name):
    data = json.loads(json.dumps(data))
    box = data.get(host['key'])
    if isinstance(box, dict):
        box.pop(name, None)
    return data


if os.name == 'nt':
    import ctypes
    from ctypes import wintypes
    _k32 = ctypes.WinDLL('kernel32', use_last_error=True)
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _k32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    _k32.WriteFile.argtypes = [wintypes.HANDLE, wintypes.LPCVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    _k32.SetFilePointerEx.argtypes = [wintypes.HANDLE, ctypes.c_longlong, wintypes.LPVOID, wintypes.DWORD]
    _k32.SetEndOfFile.argtypes = [wintypes.HANDLE]
    _k32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _INVALID = wintypes.HANDLE(-1).value


def _exclusive(path, create):
    """Windows：只许别人读的句柄（别家这时既写不进、也没法改名盖过来）。被占着回 None。create=True 时只新建（已有就失败）。"""
    handle = _k32.CreateFileW(str(path), 0x80000000 | 0x40000000, 0x1, None, 1 if create else 3, 0x80, None)
    return None if handle == _INVALID else handle


def _read_all(handle):
    out, buf, got = bytearray(), ctypes.create_string_buffer(65536), wintypes.DWORD()
    while _k32.ReadFile(handle, buf, len(buf), ctypes.byref(got), None) and got.value:
        out += buf.raw[:got.value]
    return bytes(out)


def _write_all(handle, data):
    if not _k32.SetFilePointerEx(handle, 0, None, 0):
        raise OSError(ctypes.get_last_error(), 'seek')
    done, at = wintypes.DWORD(), 0
    while at < len(data):
        chunk = data[at:at + (1 << 20)]
        if not _k32.WriteFile(handle, chunk, len(chunk), ctypes.byref(done), None):
            raise OSError(ctypes.get_last_error(), 'write')
        at += done.value
    if not _k32.SetEndOfFile(handle) or not _k32.FlushFileBuffers(handle):
        raise OSError(ctypes.get_last_error(), 'flush')


def swap(path, old_raw, new_raw):
    """读到的还是 old_raw 才换上 new_raw；不是就回 False 让调用的重读重来。
    Windows 上「比对」和「写」都在一个只许别人读的句柄里做，别家在这中间既写不进、也没法改名盖过来（它那次会失败重试，不会丢）；
    别家正占着文件时等一会儿再试，一直占着就照实说。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name != 'nt':   # 别的系统（开发机）：同目录临时文件 + 原子替换
        now = path.read_bytes() if path.exists() else None
        if now != old_raw:
            return False
        tmp = path.with_name(f'.{path.name}.{APP}-{os.getpid()}.tmp')
        tmp.write_bytes(new_raw)
        os.replace(tmp, path)
        return True
    for n in range(6):
        handle = _exclusive(path, old_raw is None)
        if handle is None:
            if old_raw is None and path.exists():
                return False   # 要新建的时候别家先建好了：重读
            if old_raw is not None and not path.exists():
                return False
            time.sleep(0.2 * (n + 1))
            continue
        try:
            if old_raw is not None and _read_all(handle) != old_raw:
                return False
            _write_all(handle, new_raw)
            return True
        except OSError as error:
            raise Refuse('这家的设置文件没写成，原来的已经备份好了。关掉它再试。') from error
        finally:
            _k32.CloseHandle(handle)
    raise Refuse('这家的设置文件正被它自己占着，关掉它再试。')


def edit(path, change):
    """change(info 或 None) → (新文字, 附带) 或 None（不用改）。文件被别家改了就重读重来，最多三次。"""
    for _ in range(3):
        info = load_text(path)
        done = change(info)
        if done is None:
            return None
        text, extra = done
        if swap(path, info['raw'] if info else None, encode(text, info)):
            return extra
    raise Refuse('这家的设置文件一直在变，可能它正开着，关掉它再试。')


def install_one(hid, spec, book):
    host = HOSTS[hid]
    if not host['auto']:
        raise Refuse(f'{host["title"]} 我还不能替你装，设置里有一段能复制的接法。')
    path, name = config_path(host), spec['name']
    mine = (book.get('hosts') or {}).get(hid)
    made = {}

    def change(info):
        text = info['text'] if info else ''
        nl = info['nl'] if info else '\n'
        old = parse(text, host['kind'])
        if old is None or not isinstance(old, dict):
            raise Refuse(f'{host["title"]} 的设置文件我读不懂，没敢改。')
        have = entry_in(old, host, name)
        if have is not None:
            if mine and mine.get('path') == str(path):
                return None   # 已经是我们装的
            raise Refuse(f'{host["title"]} 里已经有一个同名的「{name}」，不是我装的，没敢动。')
        value = entry_value(host['shape'], spec)
        try:
            if host['kind'] == 'toml':
                new, extra = toml_add(text, name, spec, nl)
            else:
                new, extra = json_add(text, host, name, value, nl)
        except ValueError as error:
            raise Refuse(f'{host["title"]} 的设置文件我读不懂，没敢改。') from error
        back = parse(new, host['kind'])
        want = json.loads(json.dumps(spec_of(host['shape'], value)))
        rest = without(back, host, name) if back is not None else None
        if rest is not None and host['key'] not in old:   # 这一栏是我们新建的
            rest = without_key(rest, host, True)
        if back is None or rest != json.loads(json.dumps(old)) or spec_of(host['shape'], entry_in(back, host, name)) != want:
            raise Refuse(f'{host["title"]} 的设置文件样子特殊，改了会出错，没敢改。')
        extra['backup'] = backup(hid, path, info['raw']) if info else None
        made.update(extra)
        return new, extra

    before = dict(book.get('hosts') or {})
    if not (mine and mine.get('path') == str(path)):   # 写别家配置之前先在账本里记下这一条由我们写进 path，并落盘；写不进账本就不动别家
        book.setdefault('hosts', {})[hid] = dict(path=str(path), name=name, pending=True, backups=(mine or {}).get('backups', []))
        save_ledger(book)
    try:
        extra = edit(path, change)
    except Refuse:
        book['hosts'] = before
        save_ledger(book)
        raise
    if extra is None and mine and not mine.get('pending'):
        return dict(already=True)
    book.setdefault('hosts', {})[hid] = dict(path=str(path), name=name, at=datetime.now().isoformat(timespec='seconds'),
                                              made_key=bool(made.get('made_key')), made_file=bool(made.get('made_file')), sep=made.get('sep', ''), inner=made.get('inner'),
                                              backups=[*(mine or {}).get('backups', []), *([made['backup']] if made.get('backup') else [])])
    save_ledger(book)
    return {}


def uninstall_one(hid, book):
    host = HOSTS[hid]
    mine = (book.get('hosts') or {}).get(hid)
    if not mine:
        raise Refuse(f'{host["title"]} 里没有我装的那一条。')
    path, name = Path(mine['path']), mine['name']

    def change(info):
        if not info:
            return None
        old = parse(info['text'], host['kind'])
        if old is None or not isinstance(old, dict):
            raise Refuse(f'{host["title"]} 的设置文件现在读不懂，没敢动。等它能正常打开了再卸。')
        if entry_in(old, host, name) is None:
            return None   # 用户自己删掉了：确实没有了
        try:
            if host['kind'] == 'toml':
                new = toml_remove(info['text'], name, mine.get('sep', ''))
            else:
                new = json_remove(info['text'], host, name, mine.get('made_key'), mine.get('inner'))
        except ValueError:
            new = None
        back = parse(new, host['kind']) if new is not None else None
        rest = without(old, host, name)
        if back is None or back not in (rest, without_key(rest, host, True)):
            raise Refuse(f'{host["title"]} 的设置文件样子特殊，拿掉会出错，没敢动。你可以在设置里看备份。')
        backup(hid, path, info['raw'])
        return new, {}

    edit(path, change)
    book['hosts'].pop(hid, None)
    save_ledger(book)
    return {}


def without_key(data, host, made_key):
    box = data.get(host['key'])
    if made_key and isinstance(box, dict) and not box:
        data = dict(data)
        data.pop(host['key'])
    return data


# ── 试一句：照别家配置里现在写的那条起小薇，握手、列函数、调那个不花钱的函数 ──
def try_one(hid, spec, book):
    host = HOSTS[hid]
    mine = (book.get('hosts') or {}).get(hid)
    path = Path(mine['path']) if mine else config_path(host)
    info = load_text(path) if path else None
    data = parse(info['text'], host['kind']) if info else None
    got = spec_of(host['shape'], entry_in(data, host, spec['name'])) if isinstance(data, dict) else None
    if not got:
        return dict(ok=False, why=f'{host["title"]} 里没找到小薇那一条。')
    from plugins.mcp import rpc
    session = None
    try:
        child = dict(os.environ, **got['env'])
        session = rpc.Session(dict(type='stdio', command=got['command'], args=got['args']), child, {}, str(home()))
        session.open(30)
        names = [t['name'] for t in session.tools(20)]
        if not names:
            return dict(ok=False, why='小薇起来了，但没有能用的功能，重开小薇再试。')
        if spec['free']:
            if spec['free'] not in names:
                return dict(ok=False, why='小薇起来了，但这一版对不上，更新小薇以后再试。')
            said = session.call(spec['free'], {}, 30)
            if said.get('isError'):
                return dict(ok=False, why='小薇起来了，但试的那一句没成，重开小薇再试。')
        return dict(ok=True)
    except rpc.Gone:
        return dict(ok=False, why=f'{host["title"]} 叫不起小薇：启动小薇的那条命令没跑起来。重装一次，还不行就重装小薇。')
    finally:
        if session:
            try:
                session.close()
            except Exception:  # noqa: BLE001 - 收尾没收干净不改变已经得到的结果
                pass


def present(host, mine):
    """账本说装过的那一条现在还在不在别家配置里；文件读不懂（看不出来）时照账本算在。"""
    try:
        info = load_text(Path(mine['path']))
    except Refuse:
        return True
    if not info:
        return False
    data = parse(info['text'], host['kind'])
    return True if not isinstance(data, dict) else entry_in(data, host, mine['name']) is not None


# ── 对外的几个命令 ──
def status():
    book = ledger()
    rows = []
    for hid in ORDER:
        host = HOSTS[hid]
        mine = (book.get('hosts') or {}).get(hid)
        rows.append(dict(id=hid, title=host['title'], found=bool(found(host)), auto=host['auto'], installed=bool(mine) and present(host, mine),
                         providers=host['providers']))
    return dict(ok=True, asked=book.get('asked'), hosts=rows)


def snippet(hid='other'):
    spec = launch(hid)
    return dict(ok=True, name=spec['name'], json=json.dumps({'mcpServers': {spec['name']: entry_value('std', spec)}}, ensure_ascii=False, indent=2))


def do(kind, ids):
    if kind in ('install', 'uninstall', 'try'):
        bad = [i for i in ids if i not in HOSTS]
        if bad or not ids:
            raise Refuse('参数不对。')
    book = ledger()
    if kind == 'answer':
        if ids not in (['yes'], ['no']):
            raise Refuse('参数不对。')
        book['asked'] = ids[0]
        save_ledger(book)
        return dict(ok=True)
    out = []
    for hid in ids:
        title = HOSTS[hid]['title']
        try:
            spec = launch(hid) if kind in ('install', 'try') else None
            if kind == 'install':
                r = install_one(hid, spec, book)
                tried = try_one(hid, spec, book)
                out.append(dict(id=hid, title=title, ok=True, tried=tried, **r))
            elif kind == 'uninstall':
                uninstall_one(hid, book)
                out.append(dict(id=hid, title=title, ok=True))
            else:
                out.append(dict(id=hid, title=title, **try_one(hid, spec, book)))
        except Refuse as why:
            out.append(dict(id=hid, title=title, ok=False, why=str(why)))
        except Exception:  # noqa: BLE001 - 一家出了想不到的错，别家照常做完，结果照实说
            out.append(dict(id=hid, title=title, ok=False, why='这一家没做成，再试一次。'))
    if kind == 'install':
        book = ledger()
        book['asked'] = 'yes'
        save_ledger(book)
    return dict(ok=all(r['ok'] for r in out), results=out)


def main(argv):
    if not argv:
        print(json.dumps(dict(ok=False, why='参数不对。'), ensure_ascii=False))
        return 2
    try:
        if argv[0] == 'status':
            out = status()
        elif argv[0] == 'snippet':
            if len(argv) > 2 or (len(argv) == 2 and argv[1] not in HOSTS):
                raise Refuse('参数不对。')
            out = snippet(argv[1] if len(argv) == 2 else 'other')
        elif argv[0] in ('install', 'uninstall', 'try', 'answer'):
            out = do(argv[0], argv[1:])
        else:
            raise Refuse('参数不对。')
    except Refuse as why:
        out = dict(ok=False, why=str(why))
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
