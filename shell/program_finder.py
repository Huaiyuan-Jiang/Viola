"""电脑上有没有某个程序：AI 程序、Node.js、ffmpeg、uv 共用的一套找法。

原来 shell/onboard_programs.py 的 locate 只看四处（用户指定的路径变量、软件进程继承的 PATH、几处写死的官方位置、软件代装的文件夹），
DeepSeek Harness 和 OpenCode 只看 PATH：用户装在别处、软件进程看不到的 PATH 上、换了命令名的都认不到，于是引导又下载一份。
现在按这个顺序找，前面找到就停：

  own        用户指定的路径变量（CREATOR_CLAUDE 这类，核心底座也认）
  remembered 用户在软件里指过一次的位置（核心用户目录里的 程序位置.json）
  path       软件进程的 PATH（只收绝对路径的文件夹，不找当前文件夹）
  login      用户登录后的 PATH（注册表里用户和系统的 Path，用户装完程序、软件没重开时进程的 PATH 里还没有）
  places     这个程序自己的官方安装位置
  carried    桌面应用自己带的命令行（商店版 ChatGPT 里的 codex.exe、Claude 桌面版下载的 Claude Code，core/bases/base.py 的 CARRIED）：
             路径里带版本号，不进软件的 PATH，核心用的时候自己再找（carried_exe）
  managers   常见的包管理器和版本管理器装出来的位置（npm、pnpm、yarn、bun、Volta、nvm-windows、fnm、Scoop、Chocolatey、winget、uv 和 pipx、cargo）
  registry   系统登记的已装软件（App Paths、卸载项的安装位置和图标指向的程序）
  start-menu 开始菜单里快捷方式指向的程序（只读快捷方式本身记的路径，不起它）
  bundled    软件自己代装的文件夹（programs 下面）

每一处只看文件在不在，不打开别人的设置和登录文件。verify=True 时对找到的逐个跑一次查版本，起不来的记下原因再看下一个。
每次 record() 把找到什么、没找到什么、在哪找过写进 找程序记录.json：设置里能看，用户发反馈时跟着带上（路径先脱敏）。
主进程启动和每次认完程序后把找到的 AI 程序所在的文件夹追加进软件自己的 PATH（onboard-ipc.cjs 的 extendPath），排在软件代装的那几个文件夹后面，
核心各底座照旧 shutil.which 就能找到。ffmpeg、ffprobe、Node.js、uv 只记下来给设置看，不加进 PATH，也不因为别处有一份就不装软件自带的。
这两份记录放在核心的用户目录（user_dir，和 core/bases/base.py 同一个算法），那里是核心围起来、成员改不了的地方（base.user_places）。

测试（CREATOR_FAKE_ONLY=1）里不看这台电脑真的注册表、系统级文件夹（Program Files、ProgramData）和登录 PATH，免得测试认到真装的程序；
要测这几处的，直接换掉 _reg_* 和 _system_roots 这几个函数。

命令行：python -B -m shell.program_finder find <编号>   回一行 JSON（path、via、version、looked）
"""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time

APP = '小薇'   # 和 core/bases/base.py 的 USER_DIR_NAME、onboard_programs.APP 同一个名字
REMEMBERED = '程序位置.json'
RECORD = '找程序记录.json'
POSIX = os.name != 'nt'   # 苹果版（Linux 上跑检查也走这一支）：命令没有后缀，看的是能不能执行；没有注册表、开始菜单，位置都在用户目录、Homebrew 和 /Applications 里
EXTS = ('',) if POSIX else ('.exe', '.cmd', '.bat')
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SOURCES = ('own', 'remembered', 'path', 'login', 'places', 'carried', 'managers', 'registry', 'start-menu', 'bundled')

# 软件自己要用的工具（AI 程序在 onboard_programs.PROGRAMS）：标题、命令名、官方位置、查版本的参数、软件代装的位置（programs 下面）
TOOLS = {
    'node': dict(title='Node.js', names=('node',), places=('{ProgramFiles}/nodejs/node.exe', '{LOCALAPPDATA}/Programs/nodejs/node.exe'),
                 version='--version', bundled=('node', 'node.exe')),
    'ffmpeg': dict(title='ffmpeg', names=('ffmpeg',), places=('{ProgramFiles}/ffmpeg/bin/ffmpeg.exe', 'C:/ffmpeg/bin/ffmpeg.exe'),
                   version='-version', bundled=('ffmpeg', 'ffmpeg.exe')),
    'ffprobe': dict(title='ffprobe', names=('ffprobe',), places=('{ProgramFiles}/ffmpeg/bin/ffprobe.exe', 'C:/ffmpeg/bin/ffprobe.exe'),
                    version='-version', bundled=('ffmpeg', 'ffprobe.exe')),
    'uv': dict(title='uv', names=('uv',), places=('{USERPROFILE}/.local/bin/uv.exe', '{USERPROFILE}/.cargo/bin/uv.exe'), version='--version'),
    # 外部工具常用这两个起：npx 跟着 Node.js 装、uvx 跟着 uv 装，各自单列一个编号，找法同上
    'npx': dict(title='npx', names=('npx',), places=('{ProgramFiles}/nodejs/npx.cmd', '{LOCALAPPDATA}/Programs/nodejs/npx.cmd'), version='--version',
                bundled=('node', 'npx.cmd')),
    'uvx': dict(title='uvx', names=('uvx',), places=('{USERPROFILE}/.local/bin/uvx.exe', '{USERPROFILE}/.cargo/bin/uvx.exe'), version='--version'),
}

# 苹果上各家的官方位置（TOOLS、onboard_programs.PROGRAMS 里写的是 Windows 的，苹果不看那些）。官方安装脚本多半放 ~/.local/bin。
# Claude 桌面版、ChatGPT（Codex）桌面版自带的命令行归 core/bases/base.py 的 CARRIED
_BREW = ('/opt/homebrew/bin/', '/usr/local/bin/')
MAC_PLACES = {
    'claude': ('{HOME}/.local/bin/claude', '{HOME}/.claude/local/claude', '{HOME}/.claude/local/node_modules/.bin/claude', '{HOME}/.claude/bin/claude'),
    # 新版 ChatGPT 桌面版把整套 Codex 命令行放在 codex-cli 里，bin/codex 是入口（原来直接放在 Resources 下面的那种归 CARRIED）
    'codex': ('{HOME}/.local/bin/codex', '{HOME}/.codex/bin/codex', '{HOME}/.codex/packages/standalone/current/bin/codex',
              *(d + a + '.app/Contents/Resources/codex-cli/bin/codex' for d in ('/Applications/', '{HOME}/Applications/') for a in ('ChatGPT', 'Codex'))),
    'agy': ('{HOME}/.local/bin/agy', '{HOME}/.antigravity/bin/agy', '{HOME}/.antigravity/antigravity/bin/agy', '{HOME}/.gemini/antigravity-cli/bin/agy',
            '/Applications/Antigravity.app/Contents/Resources/app/bin/agy', '/Applications/Antigravity.app/Contents/Resources/bin/agy'),
    'mcode': ('{MCODE_INSTALL_DIR}/mcode', '{MCODE_INSTALL_DIR}/bin/mcode', '{HOME}/.minimax-code/mcode', '{HOME}/.minimax-code/bin/mcode', '{HOME}/.local/bin/mcode'),
    'dsh': ('/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh', '{HOME}/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh'),
    'opencode': ('{HOME}/.opencode/bin/opencode', '{HOME}/.local/bin/opencode'),
    'codebuddy': ('{HOME}/.local/bin/codebuddy', '{HOME}/.codebuddy/bin/codebuddy'),
    'gemini': ('{HOME}/.local/bin/gemini',),
    'uv': ('{HOME}/.local/bin/uv', '{HOME}/.cargo/bin/uv'),
    'uvx': ('{HOME}/.local/bin/uvx', '{HOME}/.cargo/bin/uvx'),
}
# 软件代装的摆法在苹果上：npm 装的在 <程序>/bin 下面，Node.js 照它官方压缩包的样子（bin、lib）；别的一个程序一个文件
MAC_BUNDLED = {'node': ('node', 'bin/node'), 'npx': ('node', 'bin/npx'), 'ffmpeg': ('ffmpeg', 'ffmpeg'), 'ffprobe': ('ffmpeg', 'ffprobe')}


def fake_only():
    return os.environ.get('CREATOR_FAKE_ONLY') == '1'


def user_dir(env=None):
    """核心的用户目录：CREATOR_USER_DIR，没有就 %APPDATA%\\小薇（core/bases/base.py 的 user_dir 同一个算法；onboard-ipc.cjs 的 coreUserDir 也是）。
    找程序的两份记录放这里：成员改不了（base.user_places 围着它）。"""
    env = os.environ if env is None else env
    if env.get('CREATOR_USER_DIR'):
        return Path(env['CREATOR_USER_DIR'])
    return Path(env.get('APPDATA') or Path.home() / '.config') / APP


def programs_dir(env=None):
    """和 onboard_programs.programs_dir 同一个算法（那边调这里）。"""
    env = os.environ if env is None else env
    given = env.get('CREATOR_PROGRAMS_DIR')
    if given:
        return Path(given)
    base = env.get('LOCALAPPDATA') or str(Path.home() / 'AppData' / 'Local')
    return Path(base) / APP / 'programs'


def expand(place):
    """把开头的 {环境变量} 换成它的值；没有这个变量回 None（不猜位置）。"""
    def sub(m):
        value = os.environ.get(m[1])
        if not value:
            raise KeyError(m[1])
        return value
    try:
        return Path(re.sub(r'\{(\w+)\}', sub, place))
    except KeyError:
        return None


# ACP 接入单里程序的官方位置（不在 PATH 上、也不在管理器那几处时）：本机核过的才写
ACP_PLACES = {'cursor-agent': ('{LOCALAPPDATA}/cursor-agent/cursor-agent.cmd',)}


def acp_ids():
    """ACP 接入单（presets/acp 和用户自己加的，core/bases/acp.py 的 sheets）里写的程序：{'acp-<编号>': (程序名, 标题)}。
    写了完整路径的、有毛病的接入单不用找。起引导用同一套找法找它们，原来核心只在 PATH 上找（acp.find）。"""
    try:
        from core.bases import acp
        rows = acp.sheets().items()
    except Exception:   # noqa: BLE001  核心读不出接入单：只是少认几个
        return {}
    return {f'acp-{i}': (s['program'], s.get('title') or i) for i, (s, problem, _) in rows
            if not problem and isinstance(s.get('program'), str) and s['program'] and not os.path.isabs(s['program'])}


def spec_of(pid):
    spec = _spec_of(pid)
    if not POSIX:
        return spec
    first = tuple(b + n for n in spec['names'] for b in _BREW)
    return dict(spec, places=(*MAC_PLACES.get(pid, ()), *first), carrier=None, bundled=MAC_BUNDLED.get(pid, spec.get('bundled')))


def _spec_of(pid):
    """这个编号要找什么：{title, names, places, own, version, bundled}。AI 程序取 onboard_programs.PROGRAMS 和 OWN，acp-<编号> 取接入单。"""
    if pid in TOOLS:
        return dict(own=None, **TOOLS[pid])
    if pid.startswith('acp-'):
        program, title = acp_ids()[pid]
        return dict(title=title, names=(program,), places=ACP_PLACES.get(program, ()), own=None, version='--version', bundled=None)
    from shell import onboard_programs as programs
    info = programs.PROGRAMS.get(pid)
    if info is None:
        raise KeyError(pid)
    return dict(title=info['title'], names=info['names'], places=info.get('places', ()), own=info.get('own'), version='--version',
                bundled=programs.OWN.get(pid), carrier=info.get('carrier'))


# ---- 各处的原始读法（测试里换掉这几个）----

def _reg_values(hive_name, key, value_names=None, subkeys=False, wow=(0,)):
    """读注册表（只读）：subkeys=False 回 {值名: 值}；subkeys=True 回 [{子键的值}]。读不到回空。"""
    if os.name != 'nt' or fake_only():
        return [] if subkeys else {}
    import winreg
    hive = getattr(winreg, hive_name)
    out = [] if subkeys else {}
    for flags in wow:
        try:
            root = winreg.OpenKey(hive, key, 0, winreg.KEY_READ | flags)
        except OSError:
            continue
        with root:
            if not subkeys:
                for i in range(1024):
                    try:
                        name, value, _ = winreg.EnumValue(root, i)
                    except OSError:
                        break
                    if value_names is None or name in value_names:
                        out[name] = value
                continue
            for i in range(8192):
                try:
                    sub = winreg.EnumKey(root, i)
                except OSError:
                    break
                try:
                    with winreg.OpenKey(root, sub) as one:
                        row = dict(_key=sub)
                        for j in range(64):
                            try:
                                name, value, _ = winreg.EnumValue(one, j)
                            except OSError:
                                break
                            if isinstance(value, str):
                                row[name] = value
                        out.append(row)
                except OSError:
                    continue
    return out


def _wow():
    if os.name != 'nt':
        return (0,)
    import winreg
    return (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY)


def _system_roots():
    """系统级的几个文件夹（Program Files、ProgramData、Chocolatey、Scoop 全局）：测试里不看。"""
    if fake_only():
        return {}
    env = os.environ
    return {k: env[k] for k in ('ProgramFiles', 'ProgramFiles(x86)', 'ProgramData', 'ChocolateyInstall', 'SCOOP_GLOBAL') if env.get(k)}


# ---- 各处 ----

def login_path():
    return list(_login_path(_env_key()))


@lru_cache(maxsize=4)
def _login_path(key):
    """用户登录后的 PATH：注册表里用户的 Path 和系统的 Path（带 %变量% 的展开）。回文件夹列表。"""
    if POSIX:
        return tuple(shell_path())
    dirs = []
    for hive, key in (('HKEY_CURRENT_USER', 'Environment'), ('HKEY_LOCAL_MACHINE', r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment')):
        value = _reg_values(hive, key, ('Path', 'PATH')).get('Path') or _reg_values(hive, key, ('Path', 'PATH')).get('PATH')
        if isinstance(value, str):
            dirs += [os.path.expandvars(d.strip().strip('"')) for d in value.split(';') if d.strip()]
    return tuple(dirs)


def shell_path(wait=5):
    """苹果：用户在终端里的 PATH。软件打开时问过一次、已经在进程的 PATH 里（shell/mac-runtime.cjs）；软件开着的时候才装好的，这里现问一次登录 shell，
    再加上系统登记的几处（/etc/paths）。交互加登录两样都要：Homebrew 写在 .zprofile，nvm 这类写在 .zshrc。读不出来只是少这一处。"""
    if fake_only():
        return []
    dirs, mark = [], '__XIAOWEI_PATH__'
    shell = os.environ.get('SHELL') or ''
    shell = shell if re.fullmatch(r'/[\w./-]+', shell) and os.access(shell, os.X_OK) else next((s for s in ('/bin/zsh', '/bin/bash', '/bin/sh') if os.access(s, os.X_OK)), '')
    if shell:
        try:   # 单独一组进程：等太久时连它起的一起停，不会因为谁还占着输出就一直等
            proc = subprocess.Popen([shell, '-ilc', f'printf %s%s%s {mark} "$PATH" {mark}'], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    env=dict(os.environ, TERM='dumb'), start_new_session=True)
        except OSError:
            proc = None
        if proc is not None:
            try:
                said = proc.communicate(timeout=wait)[0].decode('utf-8', 'replace').split(mark)
                dirs += said[1].split(':') if len(said) >= 3 else []
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, 9)
                except OSError:
                    pass
                try:
                    proc.communicate(timeout=2)
                except (subprocess.TimeoutExpired, OSError, ValueError):
                    pass
    listed = [Path('/etc/paths')]
    try:
        listed += sorted(Path('/etc/paths.d').iterdir())
    except OSError:
        pass
    for f in listed:
        try:
            dirs += f.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            continue
    return list(dict.fromkeys(d.strip() for d in dirs if d.strip().startswith('/')))


def _mac_manager_dirs():
    """苹果：Homebrew、npm 全局、nvm、Volta、fnm、bun、pnpm、yarn、mise、asdf、n、MacPorts、cargo 装出来的命令所在的文件夹（只列存在的，不读它们的设置）。"""
    env, home = os.environ, Path.home()
    found = []

    def add(*parts):
        if all(parts):
            found.append(Path(*parts))

    def newest(root, pattern):   # 每个版本一个文件夹的：新版本在前（v22 排在 v9 前面，照数字比）
        if root and Path(root).is_dir():
            found.extend(sorted(Path(root).glob(pattern), key=lambda p: [int(n) for n in re.findall(r'\d+', str(p.relative_to(root)))], reverse=True))

    add(home, '.local', 'bin')
    add(home, '.npm-global', 'bin')
    add(home, '.npm-packages', 'bin')
    add(env.get('NPM_CONFIG_PREFIX'), 'bin')
    add(env.get('PNPM_HOME'))
    add(home, 'Library', 'pnpm')
    add(home, '.yarn', 'bin')
    add(home, '.config', 'yarn', 'global', 'node_modules', '.bin')
    add(env.get('BUN_INSTALL'), 'bin')
    add(home, '.bun', 'bin')
    add(env.get('VOLTA_HOME'), 'bin')
    add(home, '.volta', 'bin')
    add(env.get('NVM_BIN'))
    for root in dict.fromkeys((env.get('NVM_DIR'), str(home / '.nvm'))):
        newest(root and Path(root) / 'versions' / 'node', 'v*/bin')
    for root in dict.fromkeys((env.get('FNM_DIR'), str(home / 'Library' / 'Application Support' / 'fnm'), str(home / '.local' / 'share' / 'fnm'), str(home / '.fnm'))):
        newest(root and Path(root) / 'node-versions', 'v*/installation/bin')
    add(env.get('N_PREFIX'), 'bin')
    add(home, 'n', 'bin')
    add(home, '.local', 'share', 'mise', 'shims')
    newest(home / '.local' / 'share' / 'mise' / 'installs' / 'node', '*/bin')
    add(home, '.asdf', 'shims')
    add(home, '.nodenv', 'shims')
    add(home, '.cargo', 'bin')
    add(home, '.deno', 'bin')
    add(home, 'bin')
    if not fake_only():   # 系统级的几处测试里不看
        for d in ('/opt/homebrew/bin', '/usr/local/bin', '/opt/local/bin', '/run/current-system/sw/bin'):
            add(d)
        newest(Path('/opt/homebrew/opt'), 'node*/bin')
        newest(Path('/usr/local/opt'), 'node*/bin')
    out = {}
    for d in found:
        if d.is_dir():
            out.setdefault(str(d), d)
    return tuple(out.values())


def manager_dirs():
    return list(_manager_dirs(_env_key()))


@lru_cache(maxsize=4)
def _manager_dirs(key):
    """包管理器和版本管理器装出来的命令所在的文件夹（只列存在的）。不认识的管理器不猜。"""
    if POSIX:
        return _mac_manager_dirs()
    env, home = os.environ, Path(os.environ.get('USERPROFILE') or Path.home())
    roaming, local = env.get('APPDATA'), env.get('LOCALAPPDATA')
    found = []

    def add(*parts):
        if all(parts):
            found.append(Path(*parts))

    add(roaming, 'npm')                                   # npm 全局
    add(env.get('PNPM_HOME'))
    add(local, 'pnpm')
    add(local, 'Yarn', 'bin')
    add(str(home), '.bun', 'bin')
    add(env.get('VOLTA_HOME'), 'bin')
    add(local, 'Volta', 'bin')
    add(str(home), '.volta', 'bin')
    add(env.get('NVM_SYMLINK'))                           # nvm-windows：当前版本的联接
    for root in (env.get('NVM_HOME'), roaming and str(Path(roaming) / 'nvm')):
        if root and Path(root).is_dir():
            found += sorted((p for p in Path(root).glob('v*') if p.is_dir()), reverse=True)
    for root in (env.get('FNM_DIR'), roaming and str(Path(roaming) / 'fnm'), local and str(Path(local) / 'fnm')):
        if root and Path(root).is_dir():
            found += sorted((p / 'installation' for p in Path(root).glob('node-versions/*')), reverse=True)
    add(env.get('SCOOP'), 'shims')
    add(str(home), 'scoop', 'shims')
    add(local, 'Microsoft', 'WinGet', 'Links')
    if local and (Path(local) / 'Microsoft' / 'WinGet' / 'Packages').is_dir():   # winget 不建联接时：包文件夹下面一两层
        pk = Path(local) / 'Microsoft' / 'WinGet' / 'Packages'
        found += [p for pat in ('*', '*/*', '*/*/bin', '*/bin') for p in pk.glob(pat) if p.is_dir()]
    add(str(home), '.local', 'bin')                       # uv tool、pipx
    add(str(home), '.cargo', 'bin')
    add(local, 'Programs')
    if local and (Path(local) / 'Programs').is_dir():     # 装给当前用户的程序：Programs 下面一层和它的 bin
        found += [p for pat in ('*', '*/bin') for p in (Path(local) / 'Programs').glob(pat) if p.is_dir()]
    sysroots = _system_roots()
    add(sysroots.get('ChocolateyInstall'), 'bin')
    add(sysroots.get('ProgramData'), 'chocolatey', 'bin')
    add(sysroots.get('SCOOP_GLOBAL'), 'shims')
    add(sysroots.get('ProgramData'), 'scoop', 'shims')
    for key in ('ProgramFiles', 'ProgramFiles(x86)'):     # Program Files 下面一层和它的 bin（nodejs、ffmpeg 这类）
        if sysroots.get(key) and Path(sysroots[key]).is_dir():
            found += [p for pat in ('*', '*/bin') for p in Path(sysroots[key]).glob(pat) if p.is_dir()]
    seen, out = set(), []
    for d in found:
        k = os.path.normcase(str(d))
        if k not in seen and d.is_dir():
            seen.add(k)
            out.append(d)
    return tuple(out)


def lnk_target(data):
    """Windows 快捷方式（.lnk）里记的目标路径：只读 LinkInfo 的本机路径（有 Unicode 的用 Unicode）。认不出回 None。"""
    try:
        if len(data) < 0x4C or struct.unpack_from('<I', data, 0)[0] != 0x4C:
            return None
        flags = struct.unpack_from('<I', data, 0x14)[0]
        at = 0x4C
        if flags & 0x1:   # HasLinkTargetIDList
            at += 2 + struct.unpack_from('<H', data, at)[0]
        if not flags & 0x2:   # HasLinkInfo
            return None
        size, head, info_flags, _vol, local, _net, suffix = struct.unpack_from('<7I', data, at)
        if not info_flags & 0x1:
            return None
        if head >= 0x24:
            local_u = struct.unpack_from('<I', data, at + 0x1C)[0]
            if local_u:
                raw = data[at + local_u:at + size]
                end = next((i for i in range(0, len(raw) - 1, 2) if raw[i] == 0 and raw[i + 1] == 0), len(raw))
                return raw[:end].decode('utf-16-le', 'replace') or None
        raw = data[at + local:at + size]
        text = raw.split(b'\0', 1)[0]
        return text.decode('mbcs' if os.name == 'nt' else 'latin-1', 'replace') or None
    except (struct.error, IndexError, LookupError):
        return None


def start_menus():
    env = os.environ
    out = []
    if env.get('APPDATA'):
        out.append(Path(env['APPDATA']) / 'Microsoft' / 'Windows' / 'Start Menu' / 'Programs')
    if _system_roots().get('ProgramData'):
        out.append(Path(_system_roots()['ProgramData']) / 'Microsoft' / 'Windows' / 'Start Menu' / 'Programs')
    return out


@lru_cache(maxsize=4)
def _start_menu_index(key):
    """{程序文件名（小写）: [路径]}：开始菜单里所有快捷方式指向的程序。key 只用来在环境变了时重读（测试换了用户目录）。"""
    index = {}
    for root in start_menus():
        if not root.is_dir():
            continue
        for n, link in enumerate(root.rglob('*.lnk')):
            if n > 3000:
                break
            try:
                target = lnk_target(link.read_bytes()[:65536])
            except OSError:
                continue
            if target and target.lower().endswith(EXTS):
                index.setdefault(Path(target).name.lower(), []).append(Path(target))
    return index


@lru_cache(maxsize=4)
def _registry_index(key):
    """{程序文件名（小写）: [路径]}：App Paths 登记的程序，加上卸载项的安装位置（和它的 bin）、图标指向的程序。"""
    index = {}

    def put(path):
        if path and str(path).lower().endswith(EXTS):
            index.setdefault(Path(path).name.lower(), []).append(Path(path))

    for hive in ('HKEY_CURRENT_USER', 'HKEY_LOCAL_MACHINE'):
        for row in _reg_values(hive, r'Software\Microsoft\Windows\CurrentVersion\App Paths', subkeys=True, wow=_wow() if hive.endswith('MACHINE') else (0,)):
            put(os.path.expandvars((row.get('') or '').strip().strip('"')))
        for row in _reg_values(hive, r'Software\Microsoft\Windows\CurrentVersion\Uninstall', subkeys=True, wow=_wow() if hive.endswith('MACHINE') else (0,)):
            icon = (row.get('DisplayIcon') or '').split(',')[0].strip().strip('"')
            put(os.path.expandvars(icon))
            where = os.path.expandvars((row.get('InstallLocation') or '').strip().strip('"'))
            if where:
                index.setdefault('\0dirs', []).extend([Path(where), Path(where) / 'bin'])
    return index


MANAGER_VARS = ('PNPM_HOME', 'VOLTA_HOME', 'NVM_SYMLINK', 'NVM_HOME', 'FNM_DIR', 'SCOOP', 'SCOOP_GLOBAL', 'ChocolateyInstall')
if POSIX:
    MANAGER_VARS += ('HOME', 'NVM_DIR', 'NVM_BIN', 'BUN_INSTALL', 'N_PREFIX', 'NPM_CONFIG_PREFIX')


def _env_key():   # the slow places are read once per process, again only when these change (tests move the home folders)
    env = os.environ
    return '|'.join(env.get(k, '') for k in ('APPDATA', 'LOCALAPPDATA', 'USERPROFILE', 'ProgramData', 'ProgramFiles', 'CREATOR_FAKE_ONLY', *MANAGER_VARS))


def forget_cache():
    """重读注册表、开始菜单和各管理器的文件夹（用户指了位置、装好了一个程序以后；测试换了替身以后）。"""
    for f in (_login_path, _manager_dirs, _registry_index, _start_menu_index):
        f.cache_clear()


def windowed(path):
    """True：带窗口的桌面软件，或者读不了的 .exe（商店应用的别名）：不算找到，也不起它。
    规矩在 core/bases/base.py 的 windowed（核心起程序时也挡），这里只是转一下。"""
    from core.bases.base import windowed as core_windowed
    return core_windowed(path)


def ai_names():
    from shell import onboard_programs as programs
    return sorted({n for info in programs.PROGRAMS.values() for n in info['names']})


def has_windowed(folder):
    """这个文件夹里有没有和 AI 程序同名的桌面软件：有就不进软件的 PATH。
    旧版的 找程序记录.json 可能已经记了这种文件夹，读记录时也挡（onboard_programs.path_dirs、onboard-ipc.cjs 的 foundDirs 同一个算法）。"""
    return any(windowed(Path(folder) / (n + '.exe')) for n in ai_names() if (Path(folder) / (n + '.exe')).is_file())


def usable(p):
    """这个文件在，苹果上还要能执行（没有后缀可看，同名的文件夹、说明文件不算）。"""
    return p.is_file() and (not POSIX or os.access(p, os.X_OK))


def place_files(place):
    """官方位置展开成文件：带 * 的（Codex 桌面版把命令行放在 %LOCALAPPDATA%\\OpenAI\\Codex\\bin\\<一串编号>\\codex.exe，编号随版本变）按修改时间新的在前。"""
    p = expand(place)
    if p is None:
        return []
    if '*' not in str(p):
        return [p] if usable(p) else []
    parts = Path(p).parts
    first = next(i for i, s in enumerate(parts) if '*' in s)
    base = Path(*parts[:first])
    try:
        found = [q for q in base.glob(str(Path(*parts[first:]))) if usable(q)]
        return sorted(found, key=lambda q: q.stat().st_mtime, reverse=True)
    except OSError:
        return []


def remembered():
    try:
        data = json.loads((user_dir() / REMEMBERED).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(data, dict) else {}


def _in_dirs(names, dirs):
    for d in dirs:
        for name in names:
            for ext in EXTS:
                p = Path(d) / (name + ext)
                if usable(p):
                    yield p


def absolute_dirs(value):
    """PATH 那样的一串文件夹里能用的：只收绝对路径，不收空的、「.」这类相对的，也不收当前文件夹（shutil.which 在
    Windows 上会先找当前文件夹、PATH 里的相对项也照当前文件夹解，成员在项目根放一个同名的 .cmd 就可能被认成程序）。"""
    try:
        here = os.path.normcase(os.path.abspath(os.getcwd()))
    except OSError:
        here = None
    out = []
    for d in str(value or '').split(os.pathsep):
        d = d.strip().strip('"')
        if not d or not os.path.isabs(d) or (here and os.path.normcase(os.path.abspath(d)) == here):
            continue
        out.append(d)
    return out


def on_path(names, value):
    """像 shutil.which 那样找（一个名字一个名字来，每个名字照文件夹的先后），但只在 absolute_dirs 里找，后缀只认 EXTS。"""
    dirs = absolute_dirs(value)
    for name in names:
        for d in dirs:
            for ext in EXTS:
                p = Path(d) / (name + ext)
                if usable(p):
                    yield p
                    break


def candidates(pid, spec=None, sources=SOURCES):
    """按 SOURCES 的顺序给出 (哪一处, 路径)，同一个文件只给一次。只看文件在不在；sources 以外的地方（PATH、注册表、开始菜单……）一眼都不看。"""
    spec = spec or spec_of(pid)
    names = tuple(spec['names'])
    files = {n + e for n in names for e in EXTS}
    seen = set()

    def fresh(path):   # 同一个文件只给一次；带窗口的桌面软件（windowed）不给：认程序时不能把用户的桌面软件打开
        k = os.path.normcase(os.path.abspath(str(path)))
        if k in seen:
            return False
        seen.add(k)
        return not windowed(path)

    given = os.environ.get(spec.get('own') or '')
    if given and Path(given).is_file() and fresh(given):
        yield 'own', Path(given)
    mine = remembered().get(pid)
    if mine and Path(mine).is_file() and not member_reachable(mine) and fresh(mine):   # 读的时候也挡：以后多了别的写法也不会把成员能写的地方当成用户指的
        yield 'remembered', Path(mine)
    elsewhere = not set(sources) <= {'own', 'remembered', 'bundled'}
    for p in on_path(names, os.environ.get('PATH', '')) if elsewhere else ():
        if fresh(p):
            yield 'path', p
    for p in on_path(names, os.pathsep.join(login_path())) if elsewhere else ():
        if fresh(p):
            yield 'login', p
    for place in spec.get('places', ()) if elsewhere else ():
        if fake_only() and not re.match(r'\{(USERPROFILE|LOCALAPPDATA|APPDATA|MCODE_\w+)\}' if not POSIX else r'\{(HOME|MCODE_\w+)\}', place):
            continue   # 测试里不看系统级的官方位置（Program Files、C:/ffmpeg 这类），免得认到这台电脑真装的
        for p in place_files(place):
            if fresh(p):
                yield 'places', p
    try:
        from core.bases.base import carried
        for _, p in carried(pid) if elsewhere and not pid.startswith('acp-') and pid not in TOOLS else ():
            if fresh(p):
                yield 'carried', p
    except ImportError:   # 核心不在时（单独测这个文件）：少这一处
        pass
    for p in _in_dirs(names, manager_dirs()) if elsewhere else ():
        if fresh(p):
            yield 'managers', p
    reg = _registry_index(_env_key()) if elsewhere else {}
    for f in files:
        for p in reg.get(f, ()):
            if p.is_file() and fresh(p):
                yield 'registry', p
    for p in _in_dirs(names, reg.get('\0dirs', ())):
        if fresh(p):
            yield 'registry', p
    app, sub = spec.get('carrier') or (None, None)   # a desktop app that carries the command inside its own folder (DeepSeek Harness 桌面版)
    if app:
        roots = [p.parent for p in reg.get(app.lower(), ())] + [d for d in reg.get('\0dirs', ()) if (Path(d) / app).is_file()]
        for p in _in_dirs(names, [Path(r) / sub for r in roots]):
            if fresh(p):
                yield 'registry', p
    menu = _start_menu_index(_env_key()) if elsewhere else {}
    for f in files:
        for p in menu.get(f, ()):
            if p.is_file() and fresh(p):
                yield 'start-menu', p
    if app:
        for p in _in_dirs(names, [p.parent / sub for p in menu.get(app.lower(), ())]):
            if fresh(p):
                yield 'start-menu', p
    if spec.get('bundled'):
        folder, name = spec['bundled']
        first = programs_dir() / folder / name
        for p in (first, *(first.with_suffix(e) for e in EXTS)):
            if p.is_file() and fresh(p):
                yield 'bundled', p
                break


def npm_own(path):
    """Node.js 自己带的 npx.cmd、npm.cmd 是好几行的批处理，核心的包装脚本解法认不出（core/bases/base.py command）：照它的写法直接起旁边的 node.exe
    和 node_modules/npm/bin 下面的那个 js。不是这种摆法回 None。"""
    p = Path(path)
    cli = {'npx.cmd': 'npx-cli.js', 'npm.cmd': 'npm-cli.js'}.get(p.name.lower())
    node, js = p.parent / 'node.exe', p.parent / 'node_modules' / 'npm' / 'bin' / (cli or '')
    return [str(node), str(js)] if cli and node.is_file() and js.is_file() else None


def runs(path, flag='--version', wait=20):
    """起一次查版本：回 (起得来, 版本或原因)。不弹窗口，不读标准输入。包装脚本照核心底座的解法直接起背后的程序。"""
    from shell import onboard_programs as programs
    if windowed(path):
        return False, '这是带窗口的桌面软件，不是命令行程序，软件不打开它'
    argv = programs.argv_of(path) or npm_own(path)
    if argv is None:
        return False, '起不来（包装脚本认不出它背后的程序）'
    done = programs.ask([*argv, flag], wait=wait)
    if done is None:
        return False, f'{wait} 秒内没回话'
    if done[0] != 0:
        return False, f'退出码 {done[0]}'
    found = programs.VERSION.search(done[1])
    return True, found[1] if found else None


def find(pid, verify=False, spec=None, sources=SOURCES):
    """这个程序在哪：{path, via, version, looked, failed}。path 为 None 是没找到。
    verify=False 只看文件（快，选程序、存 Key 时用）；verify=True 逐个起一次查版本，起得来的第一个算数，起不来的记进 failed。"""
    spec = spec or spec_of(pid)
    failed = []
    for via, path in candidates(pid, spec, sources):
        if via not in sources:
            continue
        if not verify:
            return dict(path=str(path), via=via, version=None, looked=list(SOURCES[:SOURCES.index(via) + 1]), failed=failed)
        ok, said = runs(path, spec.get('version') or '--version')
        if ok:
            return dict(path=str(path), via=via, version=said, looked=list(SOURCES[:SOURCES.index(via) + 1]), failed=failed)
        failed.append(dict(path=str(path), via=via, why=said))
    return dict(path=None, via=None, version=None, looked=list(SOURCES), failed=failed)


def locate(pid, spec=None):
    """只看文件的快版本：Path 或 None。"""
    got = find(pid, spec=spec)
    return Path(got['path']) if got['path'] else None


# 用户指错时回的话，原样给用户看
WORDS = {
    'missing': '这个文件找不到了，可能被删掉或移走了，再选一次试试。',
    'wrong': '选的不是【程序名】，文件名对不上，再选一次试试。',
    'failed': '程序启动不了，【原因】。再选一次试试。',
    'unsafe': '这个文件在项目文件夹里，AI 成员干活时能改里面的内容，软件不能用。请改选装在别处的那一份，比如程序原本的安装位置。',
}


def vouch(path, data):
    """程序位置.json、找程序记录.json 只有用户能改（core/gate/facts.py 的 USER_ONLY）：窗口起的进程写之前留回执（facts.wrote）
    成员干活时一轮结束不被改回。没有钥匙的进程（成员的、测试的）这一步什么都不做。"""
    try:
        from core.gate import facts
        facts.wrote(path, data)
    except Exception:   # noqa: BLE001  留不下回执只是可能被改回，照样写
        pass


def member_reachable(path):
    """成员能写的地方：在项目文件夹里面（往上哪一层有 .creator/project.json），或者低完整性的进程能写它或它所在的文件夹
    （core/bases/lowbox.py 的 low_may_write）。这种地方的程序不记成用户指过的、所在文件夹不进软件的 PATH，免得成员放一个程序骗软件去起。"""
    try:
        p = Path(path).resolve()
    except (OSError, ValueError):
        return True
    for at in (p, *p.parents):
        if (at / '.creator' / 'project.json').is_file():
            return True
    if os.name == 'nt':
        try:
            from core.bases import lowbox
            return any(q.exists() and lowbox.low_may_write(str(q)) for q in (p, p.parent))
        except Exception:   # noqa: BLE001  看不出来不当成可写：项目文件夹那一条照样拦
            return False
    return False


def in_app(app, names):
    """苹果：一个 .app 里面自带的命令行（Codex.app 的 Contents/Resources/codex 这种）；没有回 None。大小写要一模一样：苹果的盘默认不分大小写，
    Claude.app 里 Contents/MacOS/Claude 是带窗口的主程序，当成 claude 去问版本会把它打开。"""
    for d in ('Resources', 'Resources/bin', 'Resources/codex-cli/bin', 'Resources/app/bin', 'Resources/runtime/cli/bin', 'MacOS'):
        folder = Path(app) / 'Contents' / d
        try:
            there = set(os.listdir(folder))
        except OSError:
            continue
        for n in names:
            if n in there and usable(folder / n):
                return folder / n
    return None


def remember(pid, path):
    """用户指了一次位置：名字对得上、起得来才记，回 {ok, version} 或 {ok: False, why}。记在 programs/程序位置.json，以后先用它。"""
    spec = spec_of(pid)
    p = Path(str(path or ''))
    if POSIX and p.is_dir():   # 选的是一个 App：用它里面自带的命令行
        p = in_app(p, spec['names']) or p
        if p.is_dir():
            return dict(ok=False, why=WORDS['wrong'].replace('【程序名】', spec['title']))
    if not p.is_file():
        return dict(ok=False, why=WORDS['missing'])
    if member_reachable(p):
        return dict(ok=False, why=WORDS['unsafe'])
    if (p.name.lower() not in {n.lower() for n in spec['names']} or not os.access(p, os.X_OK)) if POSIX else (p.suffix.lower() not in EXTS or p.stem.lower() not in {n.lower() for n in spec['names']}):
        return dict(ok=False, why=WORDS['wrong'].replace('【程序名】', spec['title']))
    ok, said = runs(p, spec.get('version') or '--version')
    if not ok:
        return dict(ok=False, why=WORDS['failed'].replace('【原因】', str(said)))
    return _update_position(pid, str(p)) or dict(ok=True, version=said)


def forget(pid):
    return _update_position(pid, None) or dict(ok=True)


def _kept(raw):
    """(程序位置.json 里读得出的项, 整份是不是好的)。坏了的（写了一半、格式不对、有一项不是文字）把还完整的「编号: 位置」挑出来，别的几家不用跟着重选。"""
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        part, data = r'("(?:[^"\\\r\n]|\\.)*")', {}
        for k, v in re.findall(part + r'\s*:\s*' + part, raw.decode('utf-8-sig', 'replace')):
            try:
                data[json.loads(k)] = json.loads(v)
            except ValueError:
                pass
        return {k: v for k, v in data.items() if '\ufffd' not in k + v}, False
    good = {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}
    return good, isinstance(data, dict) and len(good) == len(data)


def _set_aside(path, raw):
    """坏掉的那份原样另存在旁边（<名字>.bad-时间，和窗口那边的 safe-json.cjs 同一个叫法），不盖掉以前留的。存不下就抛 OSError，原来那份不动。"""
    if any(p.read_bytes() == raw for p in path.parent.glob(path.name + '.bad-*')):
        return   # 上一次另存过、后面没存成的，不再存一份
    base, n = f'{path.name}.bad-{time.strftime("%Y%m%d-%H%M%S")}', 0
    while (spare := path.with_name(base + (f'-{n}' if n else ''))).exists():
        n += 1
    try:
        with open(spare, 'xb') as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        spare.unlink(missing_ok=True)
        raise


def _update_position(pid, value):
    from core.events import claim, let_go, patiently
    folder = user_dir()
    path = folder / REMEMBERED
    hold = None
    try:
        deadline = time.monotonic() + 5
        while (hold := claim(folder / (REMEMBERED + '.lock'))) is None:
            if time.monotonic() >= deadline:
                return dict(ok=False, why='正在保存程序位置，稍后再试。')
            time.sleep(0.05)
        try:
            was = patiently(path.read_bytes)   # 读不到（被别的程序占着）就不存：看不见里面有什么，不能盖
        except FileNotFoundError:
            was = b'{}'
        data, whole = _kept(was)
        if value is None:
            if data.pop(pid, None) is None:
                return
        else:
            data[pid] = value
        if not whole:
            _set_aside(path, was)
        raw = json.dumps(data, ensure_ascii=False, indent=1).encode('utf-8')
        fd, tmp = tempfile.mkstemp(dir=folder, suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            vouch(path, raw)
            patiently(lambda: os.replace(tmp, path))
        finally:
            Path(tmp).unlink(missing_ok=True)
    except OSError:
        return dict(ok=False, why='程序位置没能保存，请稍后再试。')
    finally:
        if hold is not None:
            let_go(hold)


def record(results):
    """把这一遍找的结果写进核心用户目录的 找程序记录.json：{programs: {编号: {title, path, via, version, looked, failed}}, dirs: [找到的文件夹]}。
    dirs 是软件进程 PATH 上还没有的、找到的 AI 程序所在的文件夹（TOOLS 里的不算），主进程追加进自己的 PATH（onboard-ipc.cjs 的 extendPath）。"""
    have = {os.path.normcase(os.path.abspath(d)) for d in os.environ.get('PATH', '').split(os.pathsep) if d}
    bundled = os.path.normcase(os.path.abspath(str(programs_dir())))
    dirs = []
    for pid, got in results.items():
        if pid not in TOOLS and got.get('path') and got.get('via') not in ('path', 'bundled', 'carried'):
            d = str(Path(got['path']).parent)
            k = os.path.normcase(os.path.abspath(d))
            if k not in have and not k.startswith(bundled) and d not in dirs and not member_reachable(d) and not has_windowed(d):   # 成员能写的地方不进 PATH
                dirs.append(d)
    data = dict(programs=results, dirs=dirs)
    try:
        folder = user_dir()
        folder.mkdir(parents=True, exist_ok=True)
        tmp, raw = folder / (RECORD + '.tmp'), json.dumps(data, ensure_ascii=False, indent=1).encode('utf-8')
        vouch(folder / RECORD, raw)
        tmp.write_bytes(raw)
        tmp.replace(folder / RECORD)
    except OSError:
        pass   # 记不下来只是设置里看不到、下次启动 PATH 少几个文件夹
    return data


def last_record():
    try:
        data = json.loads((user_dir() / RECORD).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def report(pids=None, verify=True):
    """一遍找完、记下来：{编号: find 的结果加 title}。pids 不给时是 AI 程序加 TOOLS 全部。"""
    from shell import onboard_programs as programs
    pids = list(pids or [*programs.PROGRAMS, *TOOLS])
    with ThreadPoolExecutor(min(8, len(pids)) or 1) as pool:
        got = dict(zip(pids, pool.map(lambda p: dict(find(p, verify=verify), title=spec_of(p)['title']), pids)))
    record(got)
    return got


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    sys.stdout.reconfigure(encoding='utf-8')
    if len(argv) == 2 and argv[0] == 'find':
        try:
            print(json.dumps(find(argv[1], verify=True), ensure_ascii=False))
        except KeyError:
            print(json.dumps(dict(path=None, why='不认识这个程序编号。'), ensure_ascii=False))
            return 2
        return 0
    if argv == ['report']:
        print(json.dumps(report(), ensure_ascii=False))
        return 0
    print(__doc__)
    return 2


if __name__ == '__main__':
    root = Path(__file__).resolve().parent.parent
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    sys.exit(main())
