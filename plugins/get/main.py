"""get：成员用到、软件不随包带的程序、模型和提示词 skill，没装时由软件自己从官方地址下好装上。登记在 shell/installables.json，加一样只在那里加一项。

    get                  列出能装的、装好没有、多大
    get 名字             没装就回一句给成员原样去问用户的话，什么都不下；已经在装就等它装好（最多 WAIT 秒）
    get 名字 --yes       用户在对话里同意了（软件自己核对）：在后台开始装

装的是软件自己的安装器（python -m shell.get_install 编号），只认登记的官方地址，核对 SHA256；成员碰不到地址和参数。
安装器在后台跑，不跟着这一轮收：这一轮结束、换人接手都不打断它；进度写在这件活的草稿文件夹 get/ 里。
"""
import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import macproc

SOFTWARE = Path(__file__).resolve().parents[2]
LIST = SOFTWARE / 'shell' / 'installables.json'
INSTALLER = 'shell.get_install'
COMMAND = None   # 测试换成假的安装器：一个命令列表，后面接编号
WAIT = 90   # 一条命令最多等这么久（秒），插件一次调用要在两分钟内回
STALE = 3 * 3600   # 记下的安装器是这么久以前起的就不再认（进程号可能已经给了别的程序）
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
BREAKAWAY = 0x01000000   # CREATE_BREAKAWAY_FROM_JOB：装一两百兆不能跟着这一轮一起收
HANDS_OFF = '不要自己用 pip、winget 或别的地址去装，也不要叫用户自己去找、去下。'
SAYS = {   # 安装器的失败代码 -> 给成员的话（{t} 是那一样的名字，{n} 是 get 后面写的名字）
    'offline': '电脑连不上网，装不了{t}（已下部分会保留）。请用户联网后说一声，再运行 get {n} 接着下。',
    'download': '{t}没下全（网络慢或对方暂时连不上）。{why}已下部分会保留，过几分钟再运行 get {n} 接着下；连着两次都不行，就照实告诉用户网络不好，这一步暂时做不了。',
    'mismatch': '{t}下载下来的文件和官方公布的对不上，软件已经丢掉、没有用它。过几分钟再运行 get {n} 重新下；连着两次都这样，就照实告诉用户这一步暂时做不了。',
    'disk': '{why}请用户腾出空间后说一声，再运行 get {n}。',
    'blocked': '装{t}时被系统或杀毒软件拦住了。请用户放行小薇后说一声，再运行 get {n}。',
    'cancelled': '装{t}中途停了，已下部分会保留。再运行 get {n} 接着下。',
    'unknown': '{t}没装上。{why}照实告诉用户这一步暂时做不了。',
    'unsupported': '{why}照实告诉用户这一步在这台电脑上暂时用不了。',
}
if macproc.IS_MAC:
    SAYS['blocked'] = '装{t}没成功，可能是文件夹写不进去、程序没跑起来，或被系统拦了。请用户打开「系统设置」，点「隐私与安全性」往下看，有「仍要打开」就点，点好后说一声，再运行 get {n}；没有就退出小薇重新打开再试，还不行就把这句话发给我们，或先不用这个功能。'


def catalog():
    try:
        data = json.loads(LIST.read_text(encoding='utf-8'))
        items = {k: v for k, v in (data.get('items') or {}).items() if isinstance(v, dict) and v.get('title')}
    except (OSError, ValueError, AttributeError):
        return {}
    return {k: for_mac(v) for k, v in items.items()} if macproc.IS_MAC else items


def for_mac(spec):
    """苹果电脑上的这一项：登记里写了 mac（和这一项同样的字段，只写不一样的）就用它盖上去；没写、而文件是 Windows 专用的，标成装不了，一个字节都不下。"""
    if isinstance(spec.get('mac'), dict):
        got = {**spec, **spec['mac']}
        return dict(got, no_mac='目前只有苹果芯片的版本，这台电脑是英特尔芯片') if got.get('chip') == 'arm64' and platform.machine() != 'arm64' else got
    names = [str(f.get('name') or '') for f in spec.get('files') or () if isinstance(f, dict)]
    return dict(spec, no_mac='还没有苹果电脑能用的版本') if any(n.lower().endswith(('.exe', '.dll', '.msi')) or 'win_' in n.lower() or 'win32' in n.lower() for n in names) else spec


def programs(env=None):
    base = (os.environ if env is None else env).get('CREATOR_PROGRAMS_DIR', '').strip()
    return Path(base) if base else None


def ready(spec, env=None):
    """和 shell/get_install.py 的 ready 同一个看法：ready 列的文件都在，或者 on_path 列的命令都在 PATH 上。"""
    env = os.environ if env is None else env
    top = programs(env)
    if top is not None and spec.get('ready') and all((top / f).is_file() for f in spec['ready']):
        return True
    return bool(spec.get('on_path')) and all(shutil.which(c, path=env.get('PATH')) for c in spec['on_path'])


def find(name, items):
    want = name.strip().lower()
    for key, spec in items.items():
        if want == key.lower() or want in (str(n).lower() for n in spec.get('names') or ()) or want == spec['title'].lower():
            return key, spec
    return None, None


def listing(items):
    rows = [f'- {spec["title"]}（get {(spec.get("names") or [key])[0]}）：{spec.get("for", "")}；'
            + ('已经装好' if ready(spec) else spec['no_mac'] + '，装不了' if spec.get('no_mac') else f'没装，约 {spec.get("mb", "?")} MB') for key, spec in items.items()]
    return '这些都能从官方装好。缺哪样就运行 get 名字，照它给的话问过用户再装，装好接着做：\n' + '\n'.join(rows) + '\n' + HANDS_OFF


def folder(ctx):
    out = Path(ctx['work']) / (ctx.get('scratch') or '.creator/scratch') / 'get'
    out.mkdir(parents=True, exist_ok=True)
    return out


def alive(pid):
    if not pid:
        return False
    if os.name == 'nt':
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259   # STILL_ACTIVE
    if macproc.IS_MAC:
        return macproc.alive(pid)
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def last(log):
    """安装器写下的最后一行进度：{stage, received, total, code, why}；没有就是空的。"""
    try:
        lines = log.read_text(encoding='utf-8', errors='replace').strip().splitlines()
    except OSError:
        return {}
    for line in reversed(lines):
        try:
            got = json.loads(line)
            if isinstance(got, dict) and got.get('stage'):
                return got
        except ValueError:
            continue
    return {}


def start(key, place):
    """在后台起安装器，输出写进 place 里一份新的 <编号>-<时刻>.log（上一份可能还被没退干净的安装器占着）。回 (进程号, 日志)，起不来回 (None, 日志)。"""
    log = place / f'{key}-{time.time_ns()}.log'
    if macproc.IS_MAC:
        try:
            return macproc.detach([*COMMAND, key] if COMMAND else [sys.executable, '-B', '-m', INSTALLER, key, '--cli'], cwd=str(SOFTWARE), out=log,
                                  env=dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1')), log
        except OSError:
            return None, log
    flags = HIDE | getattr(subprocess, 'DETACHED_PROCESS', 0) | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
    for extra in (BREAKAWAY, 0):   # 外面那一层不许脱离时头一种会被拒：第二种照样起，只是这一轮收的时候会跟着收，下次 get 会接着下
        try:
            with open(log, 'ab') as out:
                proc = subprocess.Popen([*COMMAND, key] if COMMAND else [sys.executable, '-B', '-m', INSTALLER, key, '--cli'], cwd=str(SOFTWARE), stdin=subprocess.DEVNULL,
                                        stdout=out, stderr=subprocess.DEVNULL, creationflags=flags | extra,
                                        env=dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1'))
            return proc.pid, log
        except OSError:
            continue
    return None, log


def mb(n):
    return f'{(n or 0) / 1024 / 1024:.0f}'


YES_CHOICE, NO_CHOICE = '现在下载：自动从官方下好，完成后接着做', '先不下：先跳过这一步，需要时再下'
# 用户怎么答算同意：点了按钮（窗口发的是「就按「现在下载」来。」），或者只回了一句很短的肯定、把主意交给软件。别的话都不算，再问一次
YES = re.compile('(?![吧啊呀的]+$)(?:就按「现在下载」来|现在|可以|下载|下|装|好|行|是|嗯|同意|确定|没问题|ok|yes|你看着办|你来定|你定|你决定|听你的|都行|随便|吧|啊|呀|的)+(?:按你觉得合适的来就行)?', re.I)
NO = re.compile(r'(?:先不|不要|不用|别|不|先别|暂时不)(?:再)?(?:给我)?(?:下|装)')   # 同意以后又说不下、别装了：作废


def question(spec):
    """下之前问用户的那一句（不提小工具的名字，用户没见过它们；写明干什么用、多大、多久、从哪来）。"""
    home = '、'.join(h.strip().removeprefix('https://') for h in str(spec.get('home') or '').split('、') if h.strip())
    return (f'电脑上还没有{spec.get("said") or spec["title"]}，可以{str(spec.get("for") or "").rstrip("。")}。需要从官方下载{f"（{home}）" if home else ""}，'
            f'约 {spec.get("mb", "?")} MB，大概{spec.get("minutes") or "几分钟"}，只下这一次，现在下吗？')


def agreed(spec, ctx):
    """用户同意下这一样了没有。软件自己看对话，不听成员说：只认对这一样那句问话的最近一次答复；同意以后又说了不下的，不算。
    不是成员发的（用户自己在命令行里跑）带 --yes 就算。"""
    if not ctx.get('seat') or ctx['seat'] == 'owner':
        return True
    heard, yes = ctx.get('heard'), False
    history = list(heard() if callable(heard) else [])
    topic = question(spec)
    names = [str(spec[k]) for k in ('said','title','id') if spec.get(k)]
    others = {q.split('电脑上还没有',1)[1].split('，',1)[0] for _,q in history
              if isinstance(q, str) and q.startswith('电脑上还没有') and not q.startswith(topic)}
    for said, asked in history:
        said, asked = str(said or ''), str(asked or '')
        if asked.split('\n', 1)[0].strip().startswith(question(spec)):
            yes = len(said) <= 40 and bool(YES.fullmatch(re.sub(r'[\s，,。.！!~～、]+', '', said)))
        elif NO.search(said) and re.search(r'都|全部|全都|一律|一概|所有|两个|这几[样个]', said):
            yes = False
        elif NO.search(said) and not (
                (any(other and other in said for other in others) or
                 (asked.startswith('电脑上还没有') and '现在下吗？' in asked))
                and not any(name in said for name in names)):
            yes = False
    return yes


def consent(spec, n):
    """用户还没同意时：什么都不下，给成员一句原样去问的话。"""
    return (f'下{spec["title"]}要用户先同意，现在什么都没下。你直接对着用户的话，原样用这一句问他：'
            f'ask owner "{question(spec)}" --choice "{YES_CHOICE}" --choice "{NO_CHOICE}"。'
            f'他同意了再运行 get {n} --yes（软件会核对他的答复）；他不要，就跳过要用它的那一步，在回话里说一句没做什么、为什么，不要再问。'
            f'你不直接对着用户的话，先做不用它的事，在回报里写明这一步要用户同意下载{spec.get("said") or spec["title"]}（约 {spec.get("mb", "?")} MB）。')


class Parser(argparse.ArgumentParser):
    def error(self, message):   # 自带的写法会直接退出，等这条命令的成员就收不到答复
        raise ValueError('写法不对。用 get 名字 看怎么装，用户同意后用 get 名字 --yes；不写名字的 get 列出能装的。')


def run(args, ctx):
    items = catalog()
    if not items:
        return '软件里能自己装的清单读不出来（软件本身缺了文件）。照实告诉用户，请他重新安装小薇；' + HANDS_OFF, 1
    if not args or args[0] in ('list', '清单', 'help', '--help', '-h'):
        return listing(items), 0
    parser = Parser(prog='get', add_help=False, allow_abbrev=False)
    parser.add_argument('name', nargs='+')
    parser.add_argument('--yes', action='store_true')   # 用户在对话里同意了下载
    try:
        parsed = parser.parse_args(args)
    except ValueError as error:
        return str(error), 1
    name = ' '.join(parsed.name).strip()
    key, spec = find(name, items)
    if key is None:
        return f'没有「{name}」这一项，看下面清单。\n' + listing(items), 1
    n = (spec.get('names') or [key])[0]
    then = str(spec.get('then') or '').replace('{dir}', str((programs() or Path('.')) / key))   # {dir}：装好的文件夹（提示词 skill 这类要成员去读的）
    then = f'现在接着做刚才那一步{("：" + then) if then else ""}。'
    if ready(spec):
        return f'{spec["title"]}已经装好了，不用再装。{then}', 0
    if spec.get('no_mac'):
        return f'{spec["title"]}{spec["no_mac"]}{"，装不了" if spec.get("chip") == "arm64" else ""}，什么都没下。跳过要用它的那一步，在回话里照实告诉用户这一步在这台电脑上暂时做不了；' + HANDS_OFF, 1
    if programs() is None:
        return f'软件没告诉这条命令代装程序放在哪，装不了{spec["title"]}。请用户从小薇里重新打开这个项目再试；' + HANDS_OFF, 1
    place = folder(ctx)
    state_file = place / f'{key}.json'
    try:
        state = json.loads(state_file.read_text(encoding='utf-8'))
        log = place / Path(str(state['log'])).name
    except (OSError, ValueError, KeyError, TypeError):
        state, log = {}, None
    if log is None or time.time() - float(state.get('at') or 0) > STALE:   # 没起过、太久以前的；起了却什么都没留下就没了的，下面照失败说
        if not parsed.yes or not agreed(spec, ctx):
            return consent(spec, n) + HANDS_OFF, 0
        pid, log = start(key, place)
        if pid is None:
            return f'软件自己的安装程序起不来，装不了{spec["title"]}。照实告诉用户；' + HANDS_OFF, 1
        state_file.write_text(json.dumps(dict(pid=pid, log=log.name, at=time.time()), ensure_ascii=False), encoding='utf-8')
        emit = ctx.get('emit')
        if callable(emit):
            emit('downloading', lead='第一次用到这一步', tool=spec.get('said') or '要用的程序', what='从官方地址下', mb=spec.get('mb'),
                 took=f'，大概{spec["minutes"]}' if spec.get('minutes') else '')
        return (f'已在后台从官方下载{spec["title"]}（约 {spec.get("mb", "?")} MB，大概{spec.get("minutes") or "几分钟"}），用户不用动手，界面上会显示在下。'
                f'用户已经同意过，不用再问；接着运行 get {n} 等它装好（每次最多等 {WAIT} 秒，没好就再运行一次）。' + HANDS_OFF), 0
    stopping = ctx.get('stopping')
    end = time.monotonic() + WAIT
    while True:
        gone = not alive(state.get('pid'))   # 先看进程再读日志：反过来的话，它在这中间写下原因退出，原因就漏了
        got = last(log)
        if ready(spec):
            state_file.unlink(missing_ok=True)
            return f'{spec["title"]}装好了。{then}', 0
        if got.get('stage') == 'failed' or gone:   # 安装器说没装成，或者没留下结论就没了，照实说
            state_file.unlink(missing_ok=True)
            code = got.get('code') or 'unknown'
            why = str(got.get('why') or '')
            return SAYS.get(code, SAYS['unknown']).format(t=spec['title'], n=f'{n} --yes', why=why + ('' if not why or why.endswith('。') else '。')) + HANDS_OFF, 1
        if time.monotonic() > end or (callable(stopping) and stopping()):
            break
        time.sleep(1)
    got = last(log)
    so_far = (f'已下 {mb(got.get("received"))} / {mb(got.get("total"))} MB' if got.get('stage') == 'download' and got.get('total')
              else '在核对、解开' if got.get('stage') == 'install' else '另一个项目正在装同一样，在等它' if got.get('stage') == 'wait' else '还在准备')
    return (f'{spec["title"]}还在装（{so_far}），用户不用动手。等一会儿再运行 get {n} 接着等；这期间可以先做不用它的事。' + HANDS_OFF), 0
