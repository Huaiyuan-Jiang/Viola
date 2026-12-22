"""到点做事。宿主（无头的服务、窗口的桥接）每隔一阵叫一次 tick_all：看用户文件夹里每一项定时事项该不该做了，该做的就做。
这里不起任何模型：一句话的交给宿主给的 ask（交给Viola），一条命令的在子进程里跑那个插件的 run。"""
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import spec, book

NAME = re.compile(r'[A-Za-z0-9_-]{1,40}')   # 插件名只许这样写：项目设置里的名字写成路径，不能让定时去别处执行
LATE = 600   # 迟到不到 10 分钟算准时；更晚说明这中间软件没开或宿主停了
GRACE_HOURS = 24
RUNS = Path('.creator') / 'timers' / 'runs.jsonl'
SHORT = 1500   # 记录里每条结果文字最多留这么多字
RUNS_MAX_BYTES = 400_000   # 记录文件超过这么大，只留最近的 RUNS_KEEP 行：每 5 分钟一次的事项一年攒二十多 MB，timer log 和窗口里那一页每次都要整个读
RUNS_KEEP = 1500
CMD_SECONDS = 300
NOT_FROM_HERE = ('CREATOR_SEAT', 'CREATOR_SEAT_TITLE', 'CREATOR_KIT_TOKEN', 'CREATOR_KIT_PASS', 'CREATOR_JOB')
# 外部 API Key、OAuth 令牌与网关环境变量：定时起的子进程不带这些变量，防止它们落到成员写的代码手里
PAID = frozenset((
    'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL', 'ANTHROPIC_CUSTOM_HEADERS',
    'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY',
    'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN', 'AWS_BEARER_TOKEN_BEDROCK',
    'OPENAI_API_KEY', 'CODEX_API_KEY', 'OPENAI_BASE_URL', 'OPENAI_ORG_ID', 'OPENAI_ORGANIZATION', 'OPENAI_PROJECT',
    'GEMINI_API_KEY', 'GOOGLE_API_KEY', 'GOOGLE_GENAI_USE_VERTEXAI', 'GOOGLE_GENAI_USE_GCA',
    'GOOGLE_APPLICATION_CREDENTIALS', 'GOOGLE_CLOUD_PROJECT', 'GOOGLE_CLOUD_LOCATION',
    'GOOGLE_GEMINI_BASE_URL', 'GOOGLE_VERTEX_BASE_URL', 'CODE_ASSIST_ENDPOINT',
    'CLOUD_SHELL', 'GEMINI_CLI_USE_COMPUTE_ADC', 'GEMINI_CLI_AUTH_OVERRIDE', 'AGY_ADC_AUTH',
))
SECRET_ENV = re.compile(r'KEY|TOKEN|SECRET|AUTH|COOKIE|PASSWORD|PASSWD|CREDENTIAL', re.I)


def _codex_env_keys():
    import tomllib
    try:
        path = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex') / 'config.toml'
        cfg = tomllib.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, UnicodeError, RuntimeError):
        return frozenset()
    providers = cfg.get('model_providers') if isinstance(cfg.get('model_providers'), dict) else {}
    return frozenset(p['env_key'].upper() for p in providers.values() if isinstance(p, dict) and isinstance(p.get('env_key'), str) and p['env_key'])
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
BOOT = r'''
import importlib.util, json, sys
p = json.loads(sys.stdin.read())
real_out = sys.stdout.buffer
sys.stdout = sys.stderr
events = []
def emit(kind, **fields):
    events.append(dict(fields, kind=kind))
try:
    from pathlib import Path
    folder = Path(p['plugins']) / p['name']
    spec = importlib.util.spec_from_file_location('creator_plugin_' + p['name'], folder / 'main.py', submodule_search_locations=[str(folder)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    out = module.run(p['args'], dict(p['ctx'], emit=emit, stopping=lambda: False))
    text, code = out if isinstance(out, tuple) else (str(out), 0)
    result = dict(text=str(text), code=int(code))
except BaseException as error:
    result = dict(error=type(error).__name__)
real_out.write(json.dumps(result, ensure_ascii=False, default=str).encode('utf-8'))
'''
NOTE = ('【定时事项 {id}】这是软件到点自己交给你的，不是用户刚说的，用户这会儿不一定在旁边。照下面这件事做；要对外发的东西、要花钱的事，'
        '没有预先同意照旧先问用户，问题留在项目里等用户，不要自己当成同意。\n\n{text}')


def plugins_dir():
    return Path(__file__).resolve().parent.parent


def enabled(work):
    """这个项目开着的插件（.creator/project.json 里写的，加上每个项目都有的）。"""
    here = plugins_dir()
    names = set()
    try:
        got = json.loads((Path(work) / '.creator' / 'project.json').read_text(encoding='utf-8-sig'))
        listed = got.get('plugins') if isinstance(got, dict) else None
        names = {n for n in listed if isinstance(n, str)} if isinstance(listed, list) else set()
    except (OSError, ValueError, RecursionError):   # 套几千层的 project.json 当没写
        pass
    for folder in here.iterdir() if here.is_dir() else ():
        try:
            if json.loads((folder / 'plugin.json').read_text(encoding='utf-8')).get('always') is True:
                names.add(folder.name)
        except (OSError, ValueError, AttributeError, RecursionError):
            pass
    return {n for n in names if NAME.fullmatch(n)} - {'timer'}


RUNS_LOCK = threading.Lock()   # 同一个进程里的几条线程（窗口里的、无头服务里的）同时记，不能一边裁剪一边写


def record(work, base=None, **fields):
    """追加一行到项目里的 .creator/timers/runs.jsonl；写不进去（项目文件夹不在了）就算了，事项文件里照样有 last。"""
    line = json.dumps(dict(t=round(time.time(), 3), **fields), ensure_ascii=False)
    path = Path(work) / RUNS
    try:
        if not (Path(work) / '.creator').is_dir() or book.link(Path(work) / '.creator'):
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        if book.link(path.parent) or book.link(path):
            return False
        with RUNS_LOCK, book.locked(work, 'runs', base) as held:   # 再加一把用户文件夹里的锁：窗口和无头服务是两个进程；拿不到锁（用户文件夹不明）就只写不裁
            book.append_line(path, line)
            if held or book.folder(work, base) is None:   # 用户文件夹在、锁却拿不到（别的宿主正占着）就这次不裁，下次再说
                trim(path)
        return True
    except OSError:
        return False


def trim(path):
    """记录太长就只留最近的。写到旁边的临时文件再换上；换不上（被别的程序占着）就算了，下次再试。"""
    try:
        if os.path.getsize(path) <= RUNS_MAX_BYTES:
            return
        lines = Path(path).read_bytes().splitlines(keepends=True)[-RUNS_KEEP:]
        tmp = Path(path).with_name(f'.runs.{os.getpid()}.{secrets.token_hex(3)}.tmp')   # 每次裁剪各用各的临时文件
        try:
            tmp.write_bytes(b''.join(lines))
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    except OSError:
        pass


def recent(work, n=5):
    """记录里最近 n 条能读的：写坏的行、不是对象的行、时间不是正常数的行都跳过，不让 timer log 因为一行崩掉。"""
    try:
        lines = (Path(work) / RUNS).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-max(n * 4, 50):]:
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        stamp = row.get('t') if isinstance(row, dict) else None
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) and 0 <= stamp < 32503680000:
            out.append(row)
    return out[-n:]


def decide(item, now):
    """None（还没到点），或 (做不做、错过几次、该做的时刻)。做不做：run 照常做；catch 补做一次；skip 不做。"""
    if item.get('status') != 'active' or not isinstance(item.get('next_due'), (int, float)) or now < item['next_due']:
        return None
    count, latest = spec.due(item['sched'], item['next_due'], now)
    if not count:
        return None
    if now - latest <= LATE:
        return 'run', count - 1, latest
    if item.get('missed') == 'skip' or now - latest > float(item.get('grace', GRACE_HOURS)) * 3600:
        return 'skip', count, latest
    return 'catch', count, latest


FORBIDDEN_FLAGS = ('--user-said', '--confirm')   # 开头是这些的参数一律不许


def forbidden_word(word):
    """一个参数是不是确认旗（或它的写法缩写）。插件用 argparse，默认认缩写：--conf 就是 --confirm-send，--user-s 就是 --user-said。
    所以不只看开头是不是 --confirm，名字（等号前面）是 --confirm 或 --user-said 的开头一截、或者以它们开头，都不要。"""
    name = str(word).split('=', 1)[0]
    if len(name) < 3 or not name.startswith('--'):
        return False
    return any(flag.startswith(name) or name.startswith(flag) for flag in FORBIDDEN_FLAGS)


def refused(argv):
    """定时命令里不许有的参数：--user-said（冒充用户亲口说的）和 --confirm-…（发布、发消息、公开分享、删网盘文件的最后一道确认）。
    定时事项的文件在用户文件夹里，要是被项目里的人伪造了一份，带确认旗的命令就成了绕过确认的办法；所以建的时候拦，到点做的时候再拦一次。
    要定时发布，发布插件自己的 --at 就是平台那边的定时；要定时发消息，用 --say 交给Viola，它走自己的闸门和问用户的流程。回原因，没问题回空。"""
    for word in argv:
        if forbidden_word(word):
            return (f'定时命令里不能带 {str(word).split("=", 1)[0][:30]} 这类参数（--user-said 或 --confirm-… 确认旗）：对外的动作最后要有人确认，不能事先写进到点自己做的命令里。'
                    '要定时发布，用发布插件自己的 --at（平台那边的定时）；要定时发消息或做要确认的事，用 --say 交给Viola，它走自己的闸门，该问用户会问。')
    return ''


def run_command(work, argv, allowed=None, env=None):
    """用户的环境（不带成员身份）、在子进程里跑一条插件命令，回 (退出码, 文字)。不起 AI 程序。"""
    if not isinstance(argv, list) or not all(isinstance(w, str) for w in argv):
        return 1, '没有做：命令的写法不对。'
    if refused(argv):
        return 1, '没有做：' + refused(argv)
    name = argv[0] if argv else ''
    names = enabled(work)
    if name not in names or (allowed is not None and name not in allowed):
        return 1, f'没有做：项目里没开 {name or "这个"}插件，或者这台电脑上现在不让它跑。'
    folder = plugins_dir() / name
    if not NAME.fullmatch(name) or folder.resolve().parent != plugins_dir().resolve() or book.link(folder) or not (folder / 'main.py').is_file():
        return 1, f'没有做：插件 {name} 不在。'
    payload = dict(plugins=str(plugins_dir()), name=name, args=argv[1:],
                   ctx=dict(work=str(work), scratch='.creator/scratch', max_width=1568, seat='timer', job=None, title='定时'))
    extra_drop = _codex_env_keys()
    env = {k: v for k, v in (os.environ if env is None else env).items()
           if k not in NOT_FROM_HERE and k.upper() not in PAID and k.upper() not in extra_drop
           and not k.startswith('CREATOR_HEADLESS_') and not SECRET_ENV.search(k)}
    env['PYTHONIOENCODING'] = 'utf-8'
    # 子进程不能在项目文件夹里起：python -c 会把当前文件夹放在 sys.path 最前面，项目根目录里成员放的 json.py、re.py 就会先于标准库被导入，
    # 在没有成员身份、带用户完整环境的子进程里跑；Windows 找 ffmpeg 这类程序也先找当前文件夹。所以 -P（不把当前文件夹放进 sys.path），
    # 当前文件夹用软件自己的（plugins 的上一层）；项目的位置只放在 ctx['work'] 里，插件本来就是靠它找项目。
    try:
        done = subprocess.run([sys.executable, '-P', '-B', '-c', BOOT], input=json.dumps(payload, ensure_ascii=False).encode('utf-8'), capture_output=True,
                              timeout=CMD_SECONDS, env=env, cwd=str(plugins_dir().parent), creationflags=HIDE)
        got = json.loads(done.stdout.decode('utf-8'))
    except subprocess.TimeoutExpired:
        return 1, f'没做完：{name} 超过 {CMD_SECONDS} 秒还没结束，已经停掉。'
    except (OSError, ValueError):
        return 1, f'插件 {name} 没有正常回话。'
    if 'error' in got:
        return 1, f'插件 {name} 出错了（{str(got["error"])[:60]}）。'
    return got['code'], got['text']


def fire(item, ask, allowed, env=None):
    """做一件事，回 (结果, 一句话)。结果：sent（已交给Viola）、done、waiting（命令要用户做点什么）、failed。"""
    if item['kind'] == 'say':
        ok, why = ask(item['work'], NOTE.format(id=item['id'], text=item['text']))
        return ('sent', '已交给Viola。') if ok else ('failed', why or '交给Viola没成功。')
    code, text = run_command(item['work'], item['argv'], allowed, env)
    text = text.strip()[:SHORT]
    return ('done' if code == 0 else 'waiting' if code == 2 else 'failed'), f'退出码 {code}。{text}'


def tick_item(item, now, ask, allowed=None, base=None, env_for=None):
    """一项事项过一遍：该做就做，做完记下。回这一次的记录（没动静回 None）。先把下次的时刻挪后再做，所以最多做一次。"""
    got = decide(item, now)
    if got is None:
        return None
    action, missed, latest = got
    work = item['work']
    with book.locked(work, item['id'], base) as held:   # 用户正在暂停或删这一项的那几毫秒里不动它，下一轮（30 秒后）再看
        if not held:
            return None
        if not book.claim(work, item['id'], item['next_due'], base):
            return None
        now_item = book.read(work, item['id'], base)   # 认领以后再读一遍盘上的：用户刚删掉、暂停或改过的，这一次不做
        if now_item is None or now_item.get('status') != 'active' or now_item.get('next_due') != item['next_due']:
            return None
        item = now_item
        nxt = spec.after(item['sched'], now)
        new = dict(item, next_due=nxt, status='active' if nxt is not None else 'done')
        runs = action != 'skip' and Path(work).is_dir()
        new['last'] = dict(t=round(now), event='started' if runs else 'skipped')
        if not book.write(work, new, base):   # 先把下次的钟点挪后：做到一半崩了，也不会反复做同一次
            book.unclaim(work, item['id'], item['next_due'], base)   # 写不进去（文件只读或被占着）就不做，还回认领，下一轮再试；不还，这一项会永远卡在这个钟点
            return dict(id=item['id'], event='failed', why='这一项的文件写不进去（只读，或者被别的程序占着），这一次没有做，下一轮再试。')
    row = dict(id=item['id'], due=latest, missed=missed)
    if action == 'skip':
        row.update(event='skipped', why=f'错过 {missed} 次，{"这一项写的是错过不补" if item.get("missed") == "skip" else "最近一次已经过去太久，没有补"}。')
    elif not runs:
        row.update(event='failed', why='项目文件夹不在了，没有做。事项还留着。')
    else:
        try:
            result, say = fire(item, ask, allowed, env_for(work) if env_for else None)
        except Exception as error:   # 交给Viola或起子进程出了没想到的错：照样记一条「没做成」，不让这一次凭空没了记录
            result, say = 'failed', f'做的时候出错：{type(error).__name__}。'
        row.update(event=result, why=say, **({'catch_up': True} if action == 'catch' else {}))
    with book.locked(work, item['id'], base, wait=10) as held:   # 做的时候用户可能删了或暂停了它：只把「上一次」记上去，别的字段照盘上现在的样子，不用旧的盖回去
        after = book.read(work, item['id'], base) if held else None
        if after is not None:
            book.write(work, dict(after, last=dict(t=round(now), event=row['event'], why=row['why'], missed=missed)), base)
    record(work, base, **row)
    return row


def tick_all(ask, now=None, allowed=None, base=None, only=None, env_for=None):
    """所有项目的所有事项过一遍。ask(项目文件夹, 话) 回 (成不成, 原因)；allowed 是这台宿主允许跑的插件（None 是项目里开着的都行）；env_for(项目文件夹) 给命令的子进程用的环境（None 就用本进程的）。"""
    now = time.time() if now is None else now
    done = []
    for work, rows in book.projects(base):
        if only is not None and Path(work).resolve() != Path(only).resolve():
            continue
        for item in rows.values():
            try:
                got = tick_item(item, now, ask, allowed, base, env_for)
            except Exception as error:   # 一项出错不连累别的项
                got = dict(id=item.get('id'), event='failed', why=f'定时驱动出错：{type(error).__name__}')
            if got:
                done.append(got)
    return done
