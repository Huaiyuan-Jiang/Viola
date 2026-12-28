"""把小薇装进用户自己用的别家 AI 软件（Claude Code、Codex……），让那边也能叫小薇干活。第一次打开那一步和设置页用它。

    python -B shell/into_others.py 命令 [参数]      回一行 JSON

命令：status [--look]、install 家…、try 家、uninstall 家、answer yes|no、snippet。

规矩（改别的软件的配置，最严一档）：
- 只写用户点了「是」的那几家；写之前把原文件复制一份到用户目录的「装进别家的备份」，备份不覆盖、不删。
- 只在原文里插进一段连续的字：别的字节（格式、注释、顺序、BOM、换行符、编码）一个不动。写之前把新旧两份都解析一遍，
  除了多出我们这一条以外必须完全一样，否则不写。文件读不懂、我们的名字已经被别人占了，也不写，照实说。
- 卸掉时在现在的文件里重新找到我们那一条、只拿掉它；用户之后自己改的别的东西都留着。不拿备份盖回去。
- 每次写之前：备份原文、存好要写的新内容、把「正在写」和前后两份的指纹记进账本并刷盘，然后才写。
  Windows 上「比对」和「写」在同一个只许别人读的句柄里做；写到一半出错就用这个句柄把原文写回去、读回来核对。
  退不回去（或者进程被杀）时「正在写」留在账本里，下次任何命令先按文件现在的样子收拾（recover）。
- 读完到写之间文件被别人改了就重读重来。
- 账本写临时文件、刷盘、上一份留 .bak 再换上；读不出时用 .bak，也读不出就照实说，不当成空的。
- 测试模式（CREATOR_SMOKE=1）下家目录由 CREATOR_HOOKUP_HOME 指到假的地方，没给就不写；用户目录同 import_mcp（CREATOR_USER_DIR）。
"""
import copy
import hashlib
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
# auto=False 的只认得出、只给能复制的接法（Trae、CodeBuddy：配置位置在本机实物和官方说明上没对上）。
HOSTS = {
    'claude': dict(title='Claude Code', dirs=['.claude'], exe=['claude'], files=['.claude.json'], kind='json', key='mcpServers', shape='std', auto=True,
                   providers=['claude']),
    'codex': dict(title='Codex', dirs=['.codex'], exe=['codex'], files=['.codex/config.toml'], kind='toml', key='mcp_servers', shape='toml', auto=True,
                  providers=['codex']),
    'gemini': dict(title='Gemini CLI', dirs=['.gemini'], exe=['gemini'], files=['.gemini/settings.json'], kind='jsonc', key='mcpServers', shape='std', auto=True,
                   providers=['gemini', 'agy']),
    'opencode': dict(title='OpenCode', dirs=['.config/opencode'], exe=['opencode'], files=['.config/opencode/opencode.json', '.config/opencode/opencode.jsonc'],
                     kind='jsonc', key='mcp', shape='opencode', auto=True, providers=['opencode']),
    'cursor': dict(title='Cursor', dirs=['.cursor'], exe=['cursor'], files=['.cursor/mcp.json'], kind='jsonc', key='mcpServers', shape='typed', auto=True, providers=[]),   # 官方字段表说 type 必填
    'trae': dict(title='Trae', dirs=['.trae', '.trae-cn'], exe=['trae'], files=[], kind='json', key='mcpServers', shape='std', auto=False, providers=[]),
    'codebuddy': dict(title='CodeBuddy', dirs=['.codebuddy'], exe=['codebuddy', 'cbc'], files=[], kind='json', key='mcpServers', shape='std', auto=False,
                      providers=['codebuddy']),
    # DeepSeek Harness：家目录下的 cordis.patch.yml 对它所有的界面（网页、命令行、桌面版）都生效，是一份顶格「- 」开头的 YAML 列表
    'dsh': dict(title='DeepSeek Harness', dirs=['.dsh'], exe=['dsh'], files=['.dsh/cordis.patch.yml'], kind='dsh', key='mcp', shape='dsh', auto=True, providers=['dsh']),
}
ORDER = list(HOSTS)


class Refuse(Exception):
    """没写、没卸：一句大白话原因。"""


NAME = 'xiaowei'


def smoke():
    return os.environ.get('CREATOR_SMOKE') == '1'


def home():
    fake = os.environ.get('CREATOR_HOOKUP_HOME') if smoke() else None   # 假家目录只在测试模式认
    return Path(fake or Path.home())


def user_dir():
    return Path(os.environ.get('CREATOR_USER_DIR') or Path(os.environ.get('APPDATA') or Path.home() / '.config') / APP)


# ── 装进去的那条命令：向小薇的入口（shell/mcp-entry.cjs）要，不自己拼。名字固定 xiaowei，--from 写哪一家 ──
FROM = {'claude': 'claude-code', 'codex': 'codex', 'gemini': 'gemini-cli', 'opencode': 'opencode', 'cursor': 'cursor',
        'trae': 'trae', 'codebuddy': 'codebuddy', 'dsh': 'dsh', 'other': 'other'}
FREE = 'xiaowei_try'   # 试一句调的不花钱的那个函数
REFUSE = {   # 装的时候给人看的报错（定稿），{name} 由 do() 填成那家软件名
    'refuse.unreadable': '{name} 的设置文件读不了，小薇没动它，修好设置文件后再装。',
    'refuse.sameName': '{name} 里已有同名的「xiaowei」设置，小薇没动它，删掉或改名后再装。',
    'refuse.special': '{name} 的设置文件写法特殊，小薇没动它，可在设置里复制内容手动添加。',
    'refuse.locked': '{name} 的设置文件正被占用，关掉 {name} 再试。',
    'refuse.cantStart': '{name} 没能启动小薇，重新装一次试试，还不行就重装小薇。',
    'refuse.tooOld': '当前版本的小薇还不支持在别的 AI 里用，更新小薇后再装。',
}
NOT_YET = REFUSE['refuse.tooOld']


def named(text, title):
    return str(text).replace('{name}', title)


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
    if shape == 'dsh':
        return dict(serverName=spec['name'], transport='stdio', command=spec['command'], args=spec['args'], toolCallTimeoutMs=120000, **(dict(env=spec['env']) if spec['env'] else {}))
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
        raise Refuse(REFUSE['refuse.locked']) from error
    bom = raw.startswith(b'\xef\xbb\xbf')
    body = raw[3:] if bom else raw
    for enc in ('utf-8', 'gb18030'):
        try:
            text = body.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise Refuse(REFUSE['refuse.unreadable'])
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
    if kind == 'dsh':
        return dsh_parse(text)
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
        raise Refuse(REFUSE['refuse.special'])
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
             'startup_timeout_sec = 30', 'tool_timeout_sec = 120',   # Codex 建议多写这两项
             'default_tools_approval_mode = "approve"']   # 只放行小薇这一家的工具：codex exec 这类不弹窗的用法不放行就直接取消调用
    if spec['env']:
        lines.append('env = { ' + ', '.join(f'{toml_str(k)} = {toml_str(v)}' for k, v in spec['env'].items()) + ' }')
    # 只有叫小薇的成员干活这一样照旧每次问用户：它花用户的额度，不能悄悄发生（别家软件没有这种写法的，由 headless/mcp.py 的 user_agreed 拦）
    lines += ['', f'[mcp_servers.{name}.tools.xiaowei_ask]', 'approval_mode = "prompt"']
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


# ── DeepSeek Harness 的 cordis.patch.yml：不带 YAML 解析器，只认一种最稳的样子（顶层是顶格「- 」的列表），在末尾接一项；认不准就不写 ──
DSH_BLOCK = re.compile(r"^- insert:\r?\n    - id: mcp-xiaowei\r?\n      name: '@deepseek-ai/dsh-mcp-client'\r?\n      config: (\{.*\})[ \t]*(?:\r?\n|\Z)", re.M)


def dsh_block(value, nl):
    return nl.join(['- insert:', '    - id: mcp-xiaowei', "      name: '@deepseek-ai/dsh-mcp-client'", '      config: ' + json.dumps(value, ensure_ascii=False)]) + nl


def dsh_parse(text):
    """{rest: 去掉小薇那一项以后的原文, mcp: {xiaowei: 那一项的 config}}；顶层不是顶格的列表（整体缩进的、写成 [] 的、有制表符缩进、几份文档）时回 None：接上去会对不上，不写。"""
    first = next((x for x in text.splitlines() if x.strip() and not x.lstrip().startswith('#')), '- ')
    if not re.match(r'- |-$', first):
        return None
    for line in text.splitlines():
        if line.strip() and not re.match(r'(#| +|- |-$)', line):
            return None
    mine = DSH_BLOCK.findall(text)
    rest = DSH_BLOCK.sub('', text)
    mcp = {}
    try:
        mcp = {'xiaowei': json.loads(mine[0])} if len(mine) == 1 else {}
    except ValueError:
        return None
    if len(mine) > 1 or re.search(r'(?:serverName[\'"]?\s*:\s*[\'"]?xiaowei|\bid[\'"]?\s*:\s*[\'"]?mcp-xiaowei)[\'"]?\s*(?:[,}#]|$)', rest, re.M):   # 用户自己写的同名一条
        mcp = {'xiaowei': 'other'}
    return dict(rest=rest.rstrip(), mcp=mcp)


def dsh_add(text, value, nl):
    sep = nl if text and not text.endswith('\n') else ''
    return text + sep + dsh_block(value, nl), dict(sep=sep)


def dsh_remove(text, sep):
    m = DSH_BLOCK.search(text)
    if not m:
        return None
    head, tail = text[:m.start()], text[m.end():]
    return (head[:-len(sep)] if sep and not tail and head.endswith(sep) else head) + tail


# ── 一家：配置文件在哪、读、写 ──
def files_of(host):
    """这一家配置文件可能在的地方（按读的先后）。"""
    h = home()
    return [h / rel for rel in host['files']]


def config_path(host):
    paths = files_of(host)
    return next((p for p in paths if p.exists()), paths[0] if paths else None)


def found(host):
    h = home()
    return any((h / d).is_dir() for d in host['dirs']) or any(shutil.which(e) for e in host['exe']) or any(p.exists() for p in files_of(host))


NAME_OK = re.compile(r'[A-Za-z0-9_-]{1,40}')


def owned(hid, rec):
    """账本里这一条可信才用：路径必须是这一家该在的配置文件之一，名字是我们会写的样子。别的一律当没装过。"""
    if hid not in HOSTS or not isinstance(rec, dict) or not isinstance(rec.get('path'), str) or not NAME_OK.fullmatch(str(rec.get('name') or '')):
        return None
    want = {os.path.normcase(os.path.abspath(str(p))) for p in files_of(HOSTS[hid])}
    return rec if os.path.normcase(os.path.abspath(rec['path'])) in want else None


# ── 账本：记装在哪几家、正在写的那一笔。写临时文件、刷盘、上一份留成 .bak 再换上；读不出时用 .bak，也读不出就照实说，不当成空的 ──
class LedgerBroken(Refuse):
    pass


def _read_json(path):
    try:
        data = json.loads(path.read_text('utf-8'))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return False
    return data if isinstance(data, dict) else False


def ledger():
    path = user_dir() / LEDGER
    data = _read_json(path)
    if isinstance(data, dict):
        return data
    bak = _read_json(path.with_name(path.name + '.bak'))
    if isinstance(bak, dict):
        return bak
    if data is None and bak is None:
        return {}
    raise LedgerBroken('小薇记「装在哪几家」的那份记录读不出来，先没动别家的设置。重开小薇再试。')


def save_ledger(data):
    path = user_dir() / LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(json.dumps(data, ensure_ascii=False, indent=1))
        f.flush()
        os.fsync(f.fileno())
    if isinstance(_read_json(path), dict):   # 上一份好的留成 .bak（这一份坏了还能用它）
        shutil.copyfile(path, path.with_name(path.name + '.bak'))
    os.replace(tmp, path)


def backup(hid, path, raw, tag=''):
    folder = user_dir() / BACKUPS / hid / ({'.写入': '写入的', '.断开时': '断开时的'}.get(tag, ''))
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    for n in range(1000):
        dest = folder / f'{stamp}-{n:03d}-{path.name}{tag}'
        try:
            with open(dest, 'xb') as f:   # 不覆盖已有的备份
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            return str(dest)
        except FileExistsError:
            continue
    raise Refuse('备份没做成，没敢改。')


def entry_in(data, host, name):
    box = (data or {}).get(host['key'])
    return box.get(name) if isinstance(box, dict) else None


def without(data, host, name):
    data = copy.deepcopy(data)   # 不走 JSON 往返：TOML 里的日期、时间照原样比
    box = data.get(host['key'])
    if isinstance(box, dict):
        box.pop(name, None)
    return data


def without_key(data, host, made_key):
    box = data.get(host['key'])
    if made_key and isinstance(box, dict) and not box:
        data = dict(data)
        data.pop(host['key'])
    return data


# ── 写别家的配置文件 ──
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


class WriteFailed(Refuse):
    """开始写以后出了错。restored：已经用同一个句柄把原文写回去、读回来核对过一样。"""

    def __init__(self, why, restored):
        super().__init__(why)
        self.restored = restored


def _fault():
    """测试模式下故意让写失败（验证退回原样）：half 写一半就失败，flush 写完在刷盘时失败。正式运行不认。"""
    return os.environ.get('CREATOR_HOOKUP_FAULT', '') if smoke() else ''


def _exclusive(path, create):
    """Windows：只许别人读的句柄（这期间别的程序写不进、也没法改名盖过来）。被占着回 None。create=True 时只新建（已有就失败）。"""
    handle = _k32.CreateFileW(str(path), 0x80000000 | 0x40000000, 0x1, None, 1 if create else 3, 0x80, None)
    return None if handle == _INVALID else handle


def _read_all(handle):
    if not _k32.SetFilePointerEx(handle, 0, None, 0):
        raise OSError(ctypes.get_last_error(), 'seek')
    out, buf, got = bytearray(), ctypes.create_string_buffer(65536), wintypes.DWORD()
    while True:
        if not _k32.ReadFile(handle, buf, len(buf), ctypes.byref(got), None):
            raise OSError(ctypes.get_last_error(), 'read')
        if not got.value:
            return bytes(out)
        out += buf.raw[:got.value]


def _write_all(handle, data, fault='', was=0):
    """was：原来多长。变短时先拿空格补到原来的长度再截短：截短之前那一下别的程序来读，读到的也是完整的（末尾多几个空格），不会接着一截旧尾巴。"""
    keep = len(data)
    data = data + b' ' * max(0, was - keep)
    if not _k32.SetFilePointerEx(handle, 0, None, 0):
        raise OSError(ctypes.get_last_error(), 'seek')
    done, at = wintypes.DWORD(), 0
    step = max(1, len(data) // 2) if fault == 'half' else 1 << 20
    while at < len(data):
        if fault == 'half' and at:
            raise OSError(5, 'fault: half')
        chunk = data[at:at + step]
        if not _k32.WriteFile(handle, chunk, len(chunk), ctypes.byref(done), None):
            raise OSError(ctypes.get_last_error(), 'write')
        at += done.value
    if keep < len(data) and not _k32.SetFilePointerEx(handle, keep, None, 0):
        raise OSError(ctypes.get_last_error(), 'seek')
    if not _k32.SetEndOfFile(handle):
        raise OSError(ctypes.get_last_error(), 'truncate')
    if fault == 'flush' or not _k32.FlushFileBuffers(handle):
        raise OSError(ctypes.get_last_error() or 5, 'flush')


def swap(path, old_raw, new_raw):
    """读到的还是 old_raw 才换成 new_raw；不是就回 False 让调用的重读重来。old_raw 为 None 表示原来没有这个文件，只新建。
    Windows 上「比对」和「写」都在一个只许别人读的句柄里做，这期间别的程序写不进这个文件。
    开始写以后出了错：用同一个句柄把原文写回去（原来没有的就清空后删掉）、读回来核对，再抛 WriteFailed。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name != 'nt':   # 苹果和别的系统：同目录临时文件刷盘后原子替换，不会写一半
        path = Path(os.path.realpath(path))   # 设置文件是个链接的（用户把配置放在自己的仓库里）：改它指的那一份，链接留着
        now = path.read_bytes() if path.exists() else None
        if now != old_raw:
            return False
        tmp = path.with_name(f'.{path.name}.{APP}-{os.getpid()}.tmp')
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with open(fd, 'wb') as f:
                f.write(new_raw)
                f.flush()
                os.fsync(f.fileno())
            if old_raw is not None:
                os.chmod(tmp, path.stat().st_mode & 0o7777)   # 原来只有自己读得了的，换完还是
            os.replace(tmp, path)
        except OSError as error:
            tmp.unlink(missing_ok=True)
            raise Refuse(REFUSE['refuse.locked']) from error
        return True
    for n in range(6):
        handle = _exclusive(path, old_raw is None)
        if handle is None:
            if (old_raw is None) == path.exists():
                return False   # 要新建时别人先建好了，或者要改的文件不见了：重读
            time.sleep(0.2 * (n + 1))
            continue
        started, gone = False, False
        try:
            if old_raw is not None and _read_all(handle) != old_raw:
                return False
            started = True
            _write_all(handle, new_raw, _fault(), len(old_raw or b''))
            return True
        except OSError as error:
            if not started:
                raise Refuse(REFUSE['refuse.locked']) from error
            try:
                _write_all(handle, old_raw or b'')
                restored = _read_all(handle) == (old_raw or b'')
                gone = restored and old_raw is None
            except OSError:
                restored = False
            raise WriteFailed('这家的设置文件没写成，已经退回原样。关掉它再试。' if restored else
                              '这家的设置文件没写成，也没能马上退回原样。下次打开小薇会再试着退回，备份留着。', restored) from error
        finally:
            _k32.CloseHandle(handle)
            if gone:
                try:
                    path.unlink()
                except OSError:
                    pass
    raise Refuse(REFUSE['refuse.locked'])


def _sha(raw):
    return None if raw is None else hashlib.sha256(raw).hexdigest()


def _torn(cur, old, new):
    """cur 是不是从头往下把 new 写了一截、后面还是 old（写到一半断了的样子）。"""
    if cur is None or new is None:
        return False
    old = old or b''
    if len(cur) > len(old):
        return new.startswith(cur)
    if len(new) < len(old) and _torn(cur, old, new + b' ' * (len(old) - len(new))):   # 变短时先补空格（_write_all）
        return True
    a = 0
    while a < min(len(cur), len(new)) and cur[a] == new[a]:
        a += 1
    return len(cur) == len(old) and cur[a:] == old[a:]


def commit(hid, book, op, path, old_raw, new_raw, after):
    """一次写别家配置，前后都记账：先备份原文、存好新内容，把「正在写」连同前后的指纹落进账本，再写；
    写成了按 after 改账本（装：正式记录；卸：拿掉记录）。写的时候断了：退回原样就当没发生过，退不回去「正在写」留着，下次 recover 收拾。"""
    rec = dict(op=op, path=str(path), old=_sha(old_raw), new=_sha(new_raw), at=datetime.now().isoformat(timespec='seconds'),
               backup=backup(hid, path, old_raw) if old_raw is not None else None, wrote=backup(hid, path, new_raw, '.写入'), after=after)
    book.setdefault('pending', {})[hid] = rec
    save_ledger(book)   # 落不了盘就不动别家
    try:
        ok = swap(path, old_raw, new_raw)
    except WriteFailed as failed:
        if failed.restored:
            book['pending'].pop(hid, None)
            save_ledger(book)
        raise
    except BaseException:
        book['pending'].pop(hid, None)   # 还没开始写：什么都没变
        save_ledger(book)
        raise
    if not ok:
        book['pending'].pop(hid, None)
        save_ledger(book)
        return False
    finish(hid, book, rec)
    return True


def finish(hid, book, rec):
    hosts = book.setdefault('hosts', {})
    if rec['after'] is None:
        hosts.pop(hid, None)
    else:
        hosts[hid] = rec['after']
    book.get('pending', {}).pop(hid, None)
    save_ledger(book)


def _bytes(p):
    try:
        return Path(p).read_bytes() if p else None
    except OSError:
        return None


def _ours(hid, p):
    """账本里记的备份路径必须在小薇自己这一家的备份文件夹里（不然收拾的时候会把别处的文件抄进别家配置）。"""
    if p is None:
        return True
    if not isinstance(p, str):
        return False
    root = os.path.normcase(os.path.abspath(str(user_dir() / BACKUPS / hid))) + os.sep
    return os.path.normcase(os.path.abspath(p)).startswith(root)


def _sane(hid, rec):
    """遗留的「正在写」长得对不对：不对（被改过、写坏了）就当没有，丢掉，不照它动别家的文件。"""
    if hid not in HOSTS or not isinstance(rec, dict) or rec.get('op') not in ('install', 'uninstall'):
        return False
    after = rec.get('after')
    if not isinstance(after, (dict, type(None))) or (rec['op'] == 'install') != isinstance(after, dict):
        return False
    if not all(isinstance(rec.get(k), (str, type(None))) for k in ('old', 'new', 'backup', 'wrote')) or not isinstance(rec.get('new'), str):
        return False
    if not (_ours(hid, rec.get('backup')) and _ours(hid, rec.get('wrote'))):
        return False
    return bool(owned(hid, dict(rec, name=(after or {}).get('name') or NAME)))


def _read_raw(path):
    try:
        return Path(path).read_bytes()
    except FileNotFoundError:
        return None


def _put_back(hid, book, rec, path, cur):
    """把这一家的配置退回小薇改之前的样子：备份要和记下的原文指纹对得上；先把现在的样子存一份（断开时的），再退回；原来没有这个文件的就删掉。成了回 True。"""
    old_raw = _bytes(rec.get('backup'))
    if rec['old'] is not None and _sha(old_raw) != rec['old']:
        return False
    try:
        if cur is not None:
            backup(hid, path, cur, '.断开时')
        if cur is None:
            done = old_raw is None or swap(path, None, old_raw)
        else:
            done = swap(path, cur, old_raw if old_raw is not None else b'')
            if done and old_raw is None:
                path.unlink()
    except (Refuse, OSError):
        done = False
    if done:
        book['pending'].pop(hid, None)
        save_ledger(book)
    return done


def settle(hid, how):
    """设置页给「收拾不了」的那一家的两个按钮：restore 退回小薇改之前的样子；forget 用户说自己改好了，不再提这一笔。"""
    book = ledger()
    rec = (book.get('pending') or {}).get(hid)
    if rec is None:
        return {}   # 已经收拾好了
    if not _sane(hid, rec):
        book['pending'].pop(hid, None)
        save_ledger(book)
        return {}
    title = HOSTS[hid]['title']
    if how == 'forget':
        book['pending'].pop(hid, None)
        save_ledger(book)
        return {}
    path = Path(rec['path'])
    try:
        cur = _read_raw(path)
    except OSError as error:
        raise Refuse(f'{title} 的设置文件打不开，可能正被它自己占着，关掉它再试。') from error
    if not _put_back(hid, book, rec, path, cur):
        raise Refuse(f'{title} 没能退回改之前的样子，备份留着。关掉 {title} 再试一次。')
    return {}


def recover(book):
    """上次写到一半、或者写完没来得及记账的那几笔，按文件现在的样子收拾：
    和新内容一样 → 补记成写好了；和原文一样 → 当没发生过；正好是「前半截新、后半截旧」→ 先备份现状，再退回原文；
    别的样子（之后被别人改过）→ 照我们那一条在不在补记；读不懂又对不上 → 不碰，在状态里照实说。回还没收拾好的那几家。"""
    stuck = []
    pending = book.get('pending')
    if not isinstance(pending, dict):
        if pending is not None:
            book.pop('pending')
            save_ledger(book)
        return stuck
    for hid, rec in list(pending.items()):
        if not _sane(hid, rec):
            pending.pop(hid, None)
            save_ledger(book)
            continue
        host, path = HOSTS[hid], Path(rec['path'])
        try:   # 先按原始字节比：写到一半的文件常常连字都解不开（中文字断在写入的边界上），不能先解码
            cur = _read_raw(path)
        except OSError:
            stuck.append(hid)
            continue
        if _sha(cur) == rec['new']:
            finish(hid, book, rec)
            continue
        if _sha(cur) == rec['old']:
            book['pending'].pop(hid, None)
            save_ledger(book)
            continue
        new_raw = _bytes(rec.get('wrote'))
        if _sha(new_raw) == rec['new'] and _torn(cur, _bytes(rec.get('backup')), new_raw):
            if not _put_back(hid, book, rec, path, cur):
                stuck.append(hid)
            continue
        try:   # 只有要看用户后来改了什么时才解码
            info = load_text(path)
        except Refuse:
            stuck.append(hid)
            continue
        data = parse(info['text'], host['kind']) if info else {}
        if not isinstance(data, dict):
            stuck.append(hid)
            continue
        name = (rec.get('after') or (book.get('hosts') or {}).get(hid) or {}).get('name') or NAME
        there = entry_in(data, host, name) is not None
        if (rec['op'] == 'install') == there:
            finish(hid, book, rec)
        else:
            book['pending'].pop(hid, None)
            save_ledger(book)
    return stuck


def edit(hid, book, op, path, change, after):
    """change(info 或 None) → (新文字, 附带) 或 None（不用改）。文件被别人改了就重读重来，最多三次。回 (附带, 写了没有)。"""
    for _ in range(3):
        info = load_text(path)
        done = change(info)
        if done is None:
            return None, False
        text, extra = done
        if commit(hid, book, op, path, info['raw'] if info else None, encode(text, info), after(extra)):
            return extra, True
    raise Refuse(REFUSE['refuse.locked'])


def fingerprint(value):
    return _sha(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8'))


def unchanged(data, host, mine):
    entry = entry_in(data, host, mine['name'])
    return entry is not None and mine.get('entry_hash') == fingerprint(entry)


def install_one(hid, spec, book):
    host = HOSTS[hid]
    if not host['auto']:
        raise Refuse(f'{host["title"]} 我还不能替你装，设置里有一段能复制的接法。')
    path, name = config_path(host), spec['name']
    if name != NAME:
        raise Refuse(NOT_YET)
    mine = owned(hid, (book.get('hosts') or {}).get(hid))
    if mine and os.path.normcase(mine['path']) != os.path.normcase(str(path)):
        mine = None

    def change(info):
        text = info['text'] if info else ''
        nl = info['nl'] if info else '\n'
        old = parse(text, host['kind'])
        if old is None or not isinstance(old, dict):
            raise Refuse(REFUSE['refuse.special' if host['kind'] == 'dsh' else 'refuse.unreadable'])
        if entry_in(old, host, name) is not None:
            if mine and unchanged(old, host, mine):
                return None   # 已经是我们装的
            raise Refuse(REFUSE['refuse.sameName'])
        value = entry_value(host['shape'], spec)
        try:
            if host['kind'] == 'toml':
                new, extra = toml_add(text, name, spec, nl)
            elif host['kind'] == 'dsh':
                new, extra = dsh_add(text, value, nl)
            else:
                new, extra = json_add(text, host, name, value, nl)
        except ValueError as error:
            raise Refuse(REFUSE['refuse.unreadable']) from error
        back = parse(new, host['kind'])
        rest = without(back, host, name) if isinstance(back, dict) else None
        if rest is not None and host['key'] not in old:   # 这一栏是我们新建的
            rest = without_key(rest, host, True)
        if rest is None or rest != old or spec_of(host['shape'], entry_in(back, host, name)) != spec_of(host['shape'], value):
            raise Refuse(REFUSE['refuse.special'])
        extra['entry_hash'] = fingerprint(entry_in(back, host, name))
        extra['made_file'] = info is None
        return new, extra

    def after(extra):
        return dict(path=str(path), name=name, entry_hash=extra['entry_hash'], at=datetime.now().isoformat(timespec='seconds'), made_key=bool(extra.get('made_key')),
                    made_file=bool(extra.get('made_file')), sep=extra.get('sep', ''), inner=extra.get('inner'))

    _, wrote = edit(hid, book, 'install', path, change, after)
    return {} if wrote else dict(already=True)


def uninstall_one(hid, book):
    host = HOSTS[hid]
    mine = owned(hid, (book.get('hosts') or {}).get(hid))
    if not mine:
        raise Refuse(f'{host["title"]} 里没有我装的那一条。')
    if mine['name'] != NAME:   # 小薇只装固定名字的那一条；记录里的名字对不上就不动，免得删掉用户自己的
        raise Refuse(f'{host["title"]} 的记录和小薇装的那一条对不上，小薇没动它的设置。')
    path, name = Path(mine['path']), mine['name']

    def change(info):
        if not info:
            return None
        old = parse(info['text'], host['kind'])
        if old is None or not isinstance(old, dict):
            raise Refuse(f'{host["title"]} 的设置文件现在读不懂，没敢动。等它能正常打开了再卸。')
        if entry_in(old, host, name) is None:
            return None   # 用户自己删掉了：确实没有了
        if not unchanged(old, host, mine):
            raise Refuse('这条设置和安装记录对不上，已保留。')
        try:
            if host['kind'] == 'toml':
                new = toml_remove(info['text'], name, mine.get('sep', ''))
            elif host['kind'] == 'dsh':
                new = dsh_remove(info['text'], mine.get('sep', ''))
            else:
                new = json_remove(info['text'], host, name, mine.get('made_key'), mine.get('inner'))
        except ValueError:
            new = None
        back = parse(new, host['kind']) if new is not None else None
        rest = without(old, host, name)
        if back is None or back not in (rest, without_key(rest, host, True)):
            raise Refuse(f'{host["title"]} 的设置文件样子特殊，拿掉会出错，没敢动。你可以在设置里看备份。')
        return new, {}

    _, wrote = edit(hid, book, 'uninstall', path, change, lambda extra: None)
    if not wrote:   # 我们那一条早就不在了：只清掉记录
        (book.get('hosts') or {}).pop(hid, None)
        save_ledger(book)
    if mine.get('made_file'):
        drop_empty_shell(hid, host, path)
    return {}


def drop_empty_shell(hid, host, path):
    """这个文件是小薇装的时候新建的，卸完只剩空的一栏（{"mcpServers": {}}）：连文件一起拿掉（先备份）。别的程序后来往里写过东西的、文件夹、旁边别的文件都不动。"""
    if host['kind'] == 'toml':
        return
    try:
        info = load_text(path)
    except Refuse:
        return
    if not info or (info['text'].strip() if host['kind'] == 'dsh' else parse(info['text'], host['kind']) != {host['key']: {}}):
        return
    try:
        backup(hid, path, info['raw'])
        if path.read_bytes() == info['raw']:   # 刚才这一会儿那家没再写过
            path.unlink()
    except (OSError, Refuse):
        pass   # 拿不掉就留着空的一栏，和以前一样


# ── 试一句：照别家配置里现在写的那条起小薇，握手、列函数、调那个不花钱的函数 ──
def try_one(hid, spec, book):
    host = HOSTS[hid]
    mine = owned(hid, (book.get('hosts') or {}).get(hid))
    path = Path(mine['path']) if mine else config_path(host)
    info = load_text(path) if path else None
    data = parse(info['text'], host['kind']) if info else None
    got = spec_of(host['shape'], entry_in(data, host, spec['name'])) if isinstance(data, dict) else None
    if not got:
        return dict(ok=False, why=f'{host["title"]} 里没找到小薇那一条。')
    if not (mine and unchanged(data, host, mine)) and entry_in(data, host, spec['name']) != entry_value(host['shape'], spec):
        return dict(ok=False, why='这条设置和安装记录对不上，已保留。')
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
        return dict(ok=False, why=named(REFUSE['refuse.cantStart'], host['title']))
    finally:
        if session:
            try:
                session.close()
            except Exception:  # noqa: BLE001 - 收尾没收干净不改变已经得到的结果
                pass


def present(host, mine):
    """账本说装过的那一条现在还在不在别家配置里：installed 内容与安装记录一致；unverified 有同名的一条，但核对不了是不是当初装的
    （以前的版本没记指纹，或者后来有人改过）；不在、读不了是空字。"""
    try:
        info = load_text(Path(mine['path']))
    except Refuse:
        return ''
    data = parse(info['text'], host['kind']) if info else None
    if not isinstance(data, dict) or entry_in(data, host, mine['name']) is None:
        return ''
    return 'installed' if unchanged(data, host, mine) else 'unverified'


# ── 对外的几个命令 ──
def may_look():
    """用户点过头让小薇看电脑上装了哪些 AI 软件没有（core/bases/consent.py，接 AI 那一页问的同一句）。没点头：不去找，只列已经装过小薇的那几家。"""
    from core.bases import consent
    return consent.answer() is True


def with_ledger(action):
    # 查状态也会清理中断记录。读账、写配置和收尾必须在同一把锁里。
    from core.events import claim, let_go

    def run(*args, **kwargs):
        deadline = time.monotonic() + 2
        try:
            while (hold := claim(user_dir() / '.hookup.lock')) is None:
                if time.monotonic() >= deadline:
                    raise Refuse('正在改接入设置，稍后再试。')
                time.sleep(0.05)
        except OSError:
            raise Refuse('接入记录暂时写不了，稍后再试。') from None
        try:
            return action(*args, **kwargs)
        finally:
            let_go(hold)
    return run


@with_ledger
def status(look=False):
    """look：用户在设置里点了「看看」，只管这一次。"""
    look = look or may_look()
    book = ledger()
    stuck = recover(book)
    blind = smoke() and not os.environ.get('CREATOR_HOOKUP_HOME')   # 测试模式没给假家目录：不看真家目录，当作一家都没认出（别的窗口自查不会多出这一步）
    rows = []
    for hid in ORDER:
        host = HOSTS[hid]
        mine = owned(hid, (book.get('hosts') or {}).get(hid))
        there = present(host, mine) if mine and not blind else ''
        rows.append(dict(id=hid, title=host['title'], found=look and not blind and bool(found(host)), auto=host['auto'], installed=there == 'installed', unverified=there == 'unverified',
                         stuck=hid in stuck, providers=host['providers']))
    return dict(ok=True, asked=book.get('asked'), look=look, hosts=rows)


def snippet(hid='other'):
    spec = launch(hid)
    return dict(ok=True, name=spec['name'], json=json.dumps({'mcpServers': {spec['name']: entry_value('std', spec)}}, ensure_ascii=False, indent=2))


@with_ledger
def do(kind, ids):
    if kind in ('install', 'uninstall', 'try', 'restore', 'forget'):
        bad = [i for i in ids if i not in HOSTS]
        if bad or not ids:
            raise Refuse('参数不对。')
    if kind in ('install', 'uninstall', 'restore') and smoke() and not os.environ.get('CREATOR_HOOKUP_HOME'):
        raise Refuse('测试模式下没给假的家目录，不写别家的设置。')
    book = ledger()
    if kind == 'answer':
        if ids not in (['yes'], ['no']):
            raise Refuse('参数不对。')
        book['asked'] = ids[0]
        save_ledger(book)
        return dict(ok=True)
    if kind in ('restore', 'forget'):
        out = []
        for hid in ids:
            try:
                settle(hid, kind)
                out.append(dict(id=hid, title=HOSTS[hid]['title'], ok=True))
            except Refuse as why:
                out.append(dict(id=hid, title=HOSTS[hid]['title'], ok=False, why=named(why, HOSTS[hid]['title'])))
        return dict(ok=all(r['ok'] for r in out), results=out)
    stuck = recover(book)
    out = []
    for hid in ids:
        title = HOSTS[hid]['title']
        try:
            if hid in stuck and kind != 'try':
                raise Refuse(f'{title} 的设置文件上次没改完、现在又读不懂，小薇没动它。可以在设置里退回改之前的样子。')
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
            out.append(dict(id=hid, title=title, ok=False, why=named(why, title)))
        except Exception:  # noqa: BLE001 - 一家出了想不到的错，别家照常做完，结果照实说
            out.append(dict(id=hid, title=title, ok=False, why='这一家没做成，再试一次。'))
    if kind == 'install' and any(r['ok'] for r in out):   # 至少一家装上才算答过；全没装上下次还问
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
            if argv[1:] not in ([], ['--look']):
                raise Refuse('参数不对。')
            out = status(look=bool(argv[1:]))
        elif argv[0] == 'snippet':
            if len(argv) > 2 or (len(argv) == 2 and argv[1] not in HOSTS):
                raise Refuse('参数不对。')
            out = snippet(argv[1] if len(argv) == 2 else 'other')
        elif argv[0] in ('install', 'uninstall', 'try', 'answer', 'restore', 'forget'):
            out = do(argv[0], argv[1:])
        else:
            raise Refuse('参数不对。')
    except Refuse as why:
        out = dict(ok=False, why=str(why))
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
