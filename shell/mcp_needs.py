"""外部工具（MCP）起之前要先有的程序：npx 要 Node.js，uvx 要 uv。

接入常用工具、点「测试」时先查这台电脑上有没有、版本够不够，有就说有和版本，没有就说去哪装，不再起一个注定起不来的程序等 20 秒。
找程序用统一的找法 shell/program_finder.py（find(编号, verify=True) 回 {path, via, version, looked, failed}）：
PATH、登录后的 PATH、官方位置、包管理器和版本管理器、系统登记的已装软件、开始菜单、软件代装的文件夹都看，找到了起一次查版本。
program_finder 还没合进主线时退回只看软件进程的 PATH（plugins/mcp/rpc.locate，不找当前文件夹）再查一次版本，合进来以后自动用它，这里不另写一套找法。

npx、uvx 各自单独找（npx、uvx 各有编号：有 uv 不等于有 uvx），起外部工具时直接用找到的那个文件（check 回的 exe），不靠 PATH 去认。
版本看 Node.js、uv 本身（npx 报的是 npm 的版本）。Node.js 的文件夹另外加到这个外部工具子进程 PATH 的最后（put_on_path），
npx 起的工具包里还有要找 node 的小脚本；只改这一个子进程，软件自己的 PATH 不动，放在最后也不盖住原有的同名程序。

    python -B -m shell.mcp_needs 命令 [预设编号]      回一行 JSON（check 的结果，给自查用）
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from shell import program_finder
except ImportError:   # 还没合进来
    program_finder = None

CATALOG = ROOT / 'presets' / 'mcp_catalog.json'
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
# 命令名 -> 要先装好的程序（program_finder 的编号，看版本、给下载页）
NEEDS = {'npx': 'node', 'npm': 'node', 'node': 'node', 'pnpx': 'node', 'uvx': 'uv', 'uv': 'uv'}
# 命令名 -> 起的那个程序自己的编号（单列了 npx、uvx）：找到就直接用它的路径起
RUNS = {'npx': 'npx', 'uvx': 'uvx', 'node': 'node', 'uv': 'uv'}
TITLES = {'node': 'Node.js', 'uv': 'uv'}
# 没装时去哪装：官方的下载页。设置页的「去下载」按钮只开这两个，渲染进程给不了别的网址（shell/mcp-ipc.cjs 的 open-page）
PAGES = {'node': 'https://nodejs.org/zh-cn/download', 'uv': 'https://docs.astral.sh/uv/getting-started/installation/'}
# 第一次下载用的国内源：常用工具目录 presets/mcp_catalog.json 的 mirrors 照这里写；从别的软件导入的 npx、uvx 工具也加上
# 存进那个工具的环境变量，「编辑」里看得到、改得了。用户自己已经写了下载源的，不加（KEEP 里任何一个键在就算写了）
MIRRORS = {'node': {'npm_config_registry': 'https://registry.npmmirror.com'},
           'uv': {'UV_DEFAULT_INDEX': 'https://pypi.tuna.tsinghua.edu.cn/simple',
                  'UV_PYTHON_INSTALL_MIRROR': 'https://registry.npmmirror.com/-/binary/python-build-standalone/'}}
KEEP = {'npm_config_registry': ('npm_config_registry', 'NPM_CONFIG_REGISTRY'),
        'UV_DEFAULT_INDEX': ('UV_DEFAULT_INDEX', 'UV_INDEX_URL', 'UV_INDEX', 'PIP_INDEX_URL'),
        'UV_PYTHON_INSTALL_MIRROR': ('UV_PYTHON_INSTALL_MIRROR',)}
VERSION = re.compile(r'(\d+(?:\.\d+){0,3})')
# 下面几句原样给用户看
SAY_MISSING = '这台电脑上没找到 {title}，{tool}需要它才能用。装好后点「重新检查」。'
SAY_OLD = '电脑上的 {title} 版本是 {version}，{tool}至少需要 {minimum}。更新后点「重新检查」。'
SAY_BROKEN = '找到了 {title}，但运行出错。建议重新安装后再点「重新检查」。'


def command_name(command):
    name = os.path.basename(str(command or '')).lower()
    for ext in ('.cmd', '.exe', '.bat', '.ps1'):
        name = name.removesuffix(ext)
    return name


def catalog():
    try:
        data = json.loads(CATALOG.read_text(encoding='utf-8'))
        return [p for p in data if isinstance(p, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def preset_of(pid):
    return next((p for p in catalog() if p.get('id') == pid), None) if pid else None


def version_tuple(text):
    found = VERSION.search(str(text or ''))
    return tuple(int(x) for x in found[1].split('.')) if found else None


def _fallback_find(pid):
    """program_finder 没合进来时：只看软件进程的 PATH，起一次查版本。"""
    from plugins.mcp import rpc
    path = rpc.locate(pid)   # 不找当前文件夹
    if not path:
        return dict(path=None, via=None, version=None, looked=['path'], failed=[])
    try:
        try:
            from core.bases.base import clean_vendor_env
            env = clean_vendor_env(os.environ)
        except ImportError:
            env = None
        done = subprocess.run([path, '--version'], capture_output=True, stdin=subprocess.DEVNULL, timeout=20, creationflags=HIDE, env=env)
        said = (done.stdout or b'').decode('utf-8', 'replace')
    except (OSError, subprocess.SubprocessError) as error:
        return dict(path=None, via=None, version=None, looked=['path'], failed=[dict(path=path, via='path', why=type(error).__name__)])
    if done.returncode != 0:
        return dict(path=None, via=None, version=None, looked=['path'], failed=[dict(path=path, via='path', why=f'退出码 {done.returncode}')])
    found = VERSION.search(said)
    return dict(path=path, via='path', version=found[1] if found else None, looked=['path'], failed=[])


def find(pid, verify=True):
    if program_finder is not None:
        try:
            return program_finder.find(pid, verify=verify)
        except KeyError:   # 旧版核心还不认这个编号（npx、uvx 是后来才加的）
            pass
    return _fallback_find(pid)


def check(command, preset=None, verify=True):
    """这个命令要的程序在不在：None 是不用先装什么（不是 npx、uvx 这类）；否则
    {program, title, ok, found, version, minimum, why, page, looked, exe, dir}。exe 是起工具用的那个文件（npx、uvx 自己），
    dir 是 Node.js、uv 所在的文件夹；这两样只给后台用，不交给页面。verify=False 只看文件不起程序（中继每次起工具前用，快）。"""
    name = command_name(command)
    pid = NEEDS.get(name)
    if not pid:
        return None
    entry = preset_of(preset) if isinstance(preset, str) else preset
    minimum = str(((entry or {}).get('requires') or {}).get(pid) or '') or None
    tool = (entry or {}).get('title')
    tool = re.sub(r'\s*(官方\s*)?MCP$', '', str(tool)).strip() if tool else '这个外部工具'
    got = find(pid, verify)
    run_id = RUNS.get(name)
    run = got if run_id == pid else find(run_id, verify) if run_id else None
    # Node.js 在、npx 不在（或 uv 在、uvx 不在）：说缺的是 npx、uvx 本身
    lost = got if not got.get('path') else run if run is not None and not run.get('path') else None
    title = run_id if lost is not None and lost is run and run is not got else TITLES[pid]
    out = dict(program=pid, title=title, found=lost is None, version=got.get('version'), minimum=minimum,
               page=PAGES[pid], looked=list(got.get('looked') or []),
               exe=run['path'] if run is not None and run.get('path') else None, dir=str(Path(got['path']).parent) if got.get('path') else None)
    fill = dict(title=title, tool=tool, version=got.get('version'), minimum=minimum)
    if lost is not None:
        out.update(ok=False, why=(SAY_BROKEN if lost.get('failed') else SAY_MISSING).format(**fill))
    elif minimum and version_tuple(got.get('version')) and version_tuple(got['version']) < version_tuple(minimum):
        out.update(ok=False, why=SAY_OLD.format(**fill))
    else:
        out.update(ok=True, why='')
    return out


def mirrors_for(command, env=None):
    """这个命令第一次下载该加的下载源：{键: 值}，env 里已经有同类键的不加。不是 npx、uvx 这类回 {}。"""
    pid = NEEDS.get(command_name(command))
    have = {str(k).lower() for k in (env or {})}
    return {k: v for k, v in MIRRORS.get(pid, {}).items() if not any(x.lower() in have for x in KEEP[k])} if pid else {}


def shown(result):
    """交给页面的那份：不带本机路径。"""
    return {k: v for k, v in (result or {}).items() if k not in ('dir', 'exe')} if result else None


def put_on_path(result, env):
    """Node.js、uv 的文件夹不在 env 的 PATH 上：加到最后（就地改 env，回 env）。env 是外部工具子进程的，不是软件自己的。"""
    folder = (result or {}).get('dir')
    if not folder:
        return env
    parts = [p for p in str(env.get('PATH') or '').split(os.pathsep) if p]
    if os.path.normcase(os.path.abspath(folder)) not in {os.path.normcase(os.path.abspath(p)) for p in parts}:
        env['PATH'] = os.pathsep.join([*parts, folder])
    return env


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(encoding='utf-8')
    if not argv or len(argv) > 2:
        print(__doc__)
        return 2
    print(json.dumps(shown(check(argv[0], argv[1] if len(argv) == 2 else None)), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
