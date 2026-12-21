"""anim render：检查、装配，然后交给软件带的渲染程序（shell/anim_engine.py）把 index.html 渲成 mp4。
渲染在一个不弹窗口的后台进程里跑（job），状态写在 动画/<名字>/.渲染.json；前台最多等 WAIT 秒，没渲完就给一条 later 命令让软件接着等。
第一次用要先下渲染组件时，不加 --download 就不开始，回话写明要下什么、多大，让成员先告诉用户。anim prepare 单独下（只缺 3D 建模工具、或 Edge 起不来要备用浏览器时）。
用户看得见：渲到哪、下到哪写进成员状态那一行（前台用 emit('progress')，later 里写软件给的 CREATOR_LATER_PROGRESS 文件）；开始下载时对话里说一句要下什么、多大。
停得下：later 里等着的进程号记在 .等着的；软件停掉它（用户点了停）时，后台那一步看到它没了，叫渲染程序连浏览器一起停。"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import build
from . import engine
from . import work as W

WAIT = 90
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
STATE = '.渲染.json'
STOP = '.停下'
WATCHER = '.等着的'
HANDED = '.交给later'   # 前台不等了、交给 later 的时刻：之后这么久还没人接着等（用户停了、关了），后台渲染自己停
GRACE = 300
PREP = '.下载组件'   # 动画/.下载组件/：anim prepare 的状态，和渲染同一套文件
LATER = "python .creator/kit/tool.py later '@anim' wait {name}"
LATER_PREP = "python .creator/kit/tool.py later '@anim' prepare --wait"
RUNNING = []
SAY_DOWNLOAD, SAY_RENDER, SAY_START = '在下载动画工具 {got}/{total} MB', '在导出动画视频 {pct}%', '在准备导出动画视频'   # 成员状态那一行
NAMES = {'hyperframes': '动画生成组件', 'sculta': '3D 图形组件', 'browser': '备用画面组件'}   # 给用户看的叫法


def state_file(folder):
    return folder / STATE


def read_state(folder):
    try:
        got = json.loads(state_file(folder).read_text(encoding='utf-8'))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def write_state(folder, **fields):
    W.write_text(state_file(folder), json.dumps(fields, ensure_ascii=False))


def alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == 'nt':
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259   # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def kill(pid, tree=False):
    """按进程号停；tree=True 连它起的子进程（渲染程序、浏览器、ffmpeg）一起停。"""
    if not alive(pid):
        return
    if os.name == 'nt':
        if tree:
            subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True, creationflags=HIDE, timeout=30)
            if not alive(pid):
                return
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x0001, False, pid)   # PROCESS_TERMINATE
        if h:
            k.TerminateProcess(h, 1)
            k.CloseHandle(h)
    else:
        import signal
        os.kill(pid, signal.SIGTERM)


def nobody_waits(folder):
    """前台交给 later 已经超过 GRACE 秒，later 里还没人登记等着：这件活多半被停了或软件关了，后台渲染不再占着显卡。"""
    if (folder / WATCHER).exists():
        return False
    try:
        return time.time() - float((folder / HANDED).read_text(encoding='utf-8')) > GRACE
    except (OSError, ValueError):
        return False


def watcher_gone(folder):
    """later 里等着的那个进程登记过、现在没了：软件把那件后台活停了。"""
    try:
        pid = int((folder / WATCHER).read_text(encoding='utf-8').strip())
    except (OSError, ValueError):
        return False
    return not alive(pid)


def clear(folder, *names):
    for n in names:
        try:
            (folder / n).unlink()
        except OSError:
            pass


def latest(work, name):
    """最新一版渲好的成品（相对项目的路径），没有就 None。"""
    folder, _ = W.anim_dir(work, name)
    st = read_state(folder)
    out = st.get('out')
    if st.get('state') == 'done' and isinstance(out, str) and (Path(work) / out).is_file():
        return out
    base = Path(work) / W.OUT
    have = sorted(base.glob(f'{name}_v*.mp4'), key=lambda p: p.stat().st_mtime) if base.is_dir() else []
    return W.rel_of(work, have[-1]) if have else None


def length(work, name):
    """这个动画多长（秒）。"""
    folder, _ = W.anim_dir(work, name)
    try:
        return W.total(W.load_plan(folder))
    except W.Bad:
        return 0


def said_state(work, name):
    folder, _ = W.anim_dir(work, name)
    st = read_state(folder)
    s = st.get('state')
    if not s:
        return '还没渲过。'
    if s == 'running':
        if not alive(st.get('pid')):
            return '上一次渲染没跑完就停了（程序退出了）。重新 anim render ' + name + '。'
        return f'正在渲：{progress_words(st)}。等它用 {LATER.format(name=name)}。'
    if s == 'done':
        return f'渲好了：{st.get("out")}（{st.get("seconds", "?")} 秒渲完）。放进时间线用 anim put {name} 集名。'
    return f'上一次没渲成：{st.get("why") or "原因没拿到"}'


def progress_words(st):
    stage, pct = st.get('stage') or '渲染', st.get('percent')
    return f'{stage}' + (f' {int(pct)}%' if isinstance(pct, (int, float)) else '')


def line_of(stage, percent=None, got=None, total=None, **_):
    """成员状态那一行：下到哪、渲到哪。"""
    if total:
        return SAY_DOWNLOAD.format(got=round((got or 0) / 1e6), total=max(1, round(total / 1e6)))
    if str(stage).startswith(('下载', '核对')):   # 还没有字节数（刚开始、在核对）
        return SAY_DOWNLOAD.split(' {')[0]
    if stage in ('画画面', '编码') and isinstance(percent, (int, float)):
        return SAY_RENDER.format(pct=int(percent))
    return SAY_START


def parts_said(missing):
    """[{what, mb}] → '动画渲染工具 约 21.2 MB、3D 建模工具 约 0.8 MB'。"""
    return '、'.join(f'{NAMES.get(x.get("what"), x.get("what"))} {x.get("mb")} MB' if x.get('mb') else str(NAMES.get(x.get('what'), x.get('what')))
                    for x in missing if isinstance(x, dict))


def render(work, name, ctx, download=False, wait_only=False):
    folder, _ = W.anim_dir(work, name)
    st = read_state(folder)
    if st.get('state') == 'running' and alive(st.get('pid')):
        return wait(work, name, folder, ctx)
    if wait_only:
        return said_state(work, name), 0 if st.get('state') == 'done' else 1
    from .main import three, refresh
    problems, notes = refresh(work, name)   # 改过的 3d-场景 JSON 照新的重新生成
    folder, plan, bad, warn = build.check(work, name, three)
    bad, warn = problems + bad, notes + warn
    lost = ''.join(f'\n提醒：{x}' for x in notes)   # 重新生成时冲掉了手改的地方：没渲成也要说，不然成员不知道
    if bad:
        return '还渲不了，先改这些（只改点到的那几场，别的场不用动）：\n' + '\n'.join(f'- {x}' for x in bad) + lost, 1
    build.assemble(folder, plan)
    ready = engine.ready()
    if not ready.get('ok'):
        if ready.get('download') and not download:
            took = f'，大概 {ready["minutes"]} 分钟' if ready.get('minutes') else ''
            return (f'这台电脑第一次做动画，要先下载渲染组件：{ready["download"]}{took}。下载在后台进行，用户不用动手，下好会核对文件。'
                    f'先用 tell owner 跟用户说一句要下什么、多大、大概多久，然后运行 anim render {name} --download。' + lost), 1
        if not ready.get('download'):
            return f'这台电脑现在渲不了动画：{str(ready.get("why") or "渲染组件不可用").rstrip("。")}。照实告诉用户，这一版先不加这段动画，别的照常做。' + lost, 1
        emit(ctx, 'downloading', what=parts_said(ready.get('missing') or []) or ready['download'], mb=ready.get('mb'))
    else:
        download = False
    clear(folder, STOP, WATCHER, HANDED)   # 上一次留下的「停下」「等着的」不算这一次的
    out, out_rel = W.next_version(work, name)
    secs = W.total(plan)
    write_state(folder, state='starting', out=out_rel, started=time.time(), seconds_of_video=secs)
    me = Path(__file__).resolve().parent / 'later.py'
    try:
        proc = subprocess.Popen([sys.executable, '-B', str(me), str(Path(work).resolve()), 'job', name, out_rel] + (['--download'] if download else []),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDE, cwd=str(me.parent))   # 不把项目文件夹当工作目录，免得它在渲染期间删不掉、改不了名
    except OSError as error:
        write_state(folder, state='failed', why=f'渲染程序起不来（{error.__class__.__name__}）')
        return f'渲染程序起不来（{error.__class__.__name__}）。照实告诉用户，这次没渲成。' + lost, 1
    RUNNING[:] = [p for p in RUNNING if p.poll() is None] + [proc]   # 留着它，不让 Python 以为没人管
    if read_state(folder).get('state') == 'starting':   # 后台那一步还没写过状态（它写的都带进程号，渲完了的不盖掉）
        write_state(folder, state='running', pid=proc.pid, out=out_rel, started=time.time(), stage='准备', percent=0, seconds_of_video=secs)
    emit(ctx, 'render', name=name, out=out_rel)
    guess = engine.estimate(plan)
    text, code = wait(work, name, folder, ctx)
    if code == 2:   # 还在渲
        W.write_text(folder / HANDED, str(time.time()))
        return (f'在渲 {name}（{secs:g} 秒的动画，估计要 {guess}）。前台不等了，运行这一条让软件接着等，渲好会把结果交给你：\n{LATER.format(name=name)}'
                + ''.join(f'\n提醒：{x}' for x in warn)), 0
    return text + ''.join(f'\n提醒：{x}' for x in warn), code


def told(ctx, line, seen):
    """把那一行交给界面：前台走 emit，later 里写软件给的文件。只在变了时写。"""
    if not line or line == seen[0]:
        return
    seen[0] = line
    note = os.environ.get('CREATOR_LATER_PROGRESS') if ctx.get('background') else None
    if note:
        try:
            Path(note).write_text(line, encoding='utf-8')
        except OSError:
            pass
    else:
        emit(ctx, 'progress', text=line)


def wait(work, name, folder, ctx, limit=None, prep=False):
    """等渲染（prep=True 是等 anim prepare 的下载）结束。回 (话, 码)：0 好了、1 失败、2 还在跑（前台等够了）。"""
    given = ctx.get('foreground_s')
    limit = limit if limit is not None else 6 * 3600 if ctx.get('background') else WAIT if not given else max(10, min(WAIT, given - 5))
    end = time.monotonic() + limit
    stopping, seen = ctx.get('stopping'), [None]
    if ctx.get('background'):   # later 里等着：记下自己，被软件停掉时后台那一步跟着停
        W.write_text(folder / WATCHER, str(os.getpid()))
    while True:
        st = read_state(folder)
        if st.get('state') == 'done':
            if prep:
                return (st.get('note') or '动画工具下好了，也核对过了。') + '接着做动画就行。', 0
            out = st.get('out')
            emit(ctx, 'made', file=out)
            return (f'{name} 渲好了：{out}（{st.get("seconds", "?")} 秒渲完，{st.get("encoder") or "显卡编码"}）。'
                    f'\n放进时间线：anim put {name} 集名 --at 秒（不写 --at 就接在最后）。'), 0
        if st.get('state') == 'failed':
            return (f'动画工具没下成：' if prep else f'{name} 没渲成：') + str(st.get('why') or '原因没拿到'), 1
        told(ctx, st.get('line'), seen)
        if st.get('state') == 'running' and not alive(st.get('pid')):
            time.sleep(0.5)
            st = read_state(folder)
            if st.get('state') in ('done', 'failed'):
                continue
            write_state(folder, state='failed', why='渲染程序中途退出了，没留下原因')
            return f'{name} 没渲成：渲染程序中途退出了，没留下原因。可以再 anim render {name} 试一次；再不行照实告诉用户。', 1
        if callable(stopping) and stopping():
            (folder / STOP).write_text('停', encoding='utf-8')   # 后台那一步看到它会叫渲染程序停下、连浏览器一起收掉
            for _ in range(20):
                if not alive(st.get('pid')):
                    break
                time.sleep(0.5)
            kill(st.get('pid'), tree=True)
            write_state(folder, state='failed', why='这件活被停下了，渲染也一起停了')
            return '这件活被停下了，渲染也一起停了。', 1
        if time.monotonic() > end:
            return f'还在{"下载" if prep else "渲"}：{progress_words(st)}', 2
        time.sleep(1)


def job(work, name, out_rel, download):
    """后台进程里真正去渲的那一步（要下载就先下载）。先渲到 动画/<名字>/.出片/，成了再挪到成品文件夹，半截的文件不会出现在素材里。"""
    folder, _ = W.anim_dir(work, name)
    plan = W.load_plan(folder)
    t0 = time.time()
    base = dict(pid=os.getpid(), out=out_rel, started=t0, seconds_of_video=W.total(plan))
    stop_flag = folder / STOP

    def stopping():
        return stop_flag.exists() or watcher_gone(folder) or nobody_waits(folder)

    def progress(stage, percent=None, **more):
        write_state(folder, state='running', stage=stage, percent=percent, line=line_of(stage, percent, **more), **base)

    final = Path(work) / out_rel
    temp = W.folder(work, f'{W.HOME}/{name}/.出片') / final.name
    try:
        if download:
            progress('下载渲染组件')
            engine.prepare(progress, stopping)
        try:
            got = engine.render(folder, temp, plan, progress, stopping)
        except engine.Failed:
            if nobody_waits(folder):
                raise engine.Failed(f'前台交给 later 以后 {GRACE // 60} 分钟没人接着等（多半是这件活被停了），渲染就停了。要的话再 anim render {name}')
            raise
        if not temp.is_file() or temp.stat().st_size < 1000:
            raise engine.Failed('渲染程序说渲完了，可是没出视频文件')
        W.folder(work, W.OUT)
        os.replace(temp, final)
    except engine.Failed as error:
        write_state(folder, state='failed', why=str(error), **base)
        return 1
    except Exception as error:   # 意外：只留错的种类，不把本机路径带进话里
        write_state(folder, state='failed', why=f'渲染出了意外（{error.__class__.__name__}），这次没渲成', **base)
        return 1
    finally:
        clear(folder, STOP, WATCHER, HANDED)
    write_state(folder, state='done', seconds=round(time.time() - t0), encoder=(got or {}).get('encoder'), **base)
    return 0


def prepare_folder(work):
    return W.folder(work, f'{W.HOME}/{PREP}')


def prepare(work, ctx, download=False, browser=False, wait_only=False):
    """anim prepare：单独下动画工具。缺什么、多大先说；--download 才下（后台进程，和渲染一样能交给 later、能停）。"""
    folder = prepare_folder(work)
    st = read_state(folder)
    if st.get('state') == 'running' and alive(st.get('pid')):
        return wait(work, '', folder, ctx, prep=True)
    if wait_only:
        return ('动画工具下好了。' if st.get('state') == 'done' else f'没在下载动画工具。{st.get("why") or ""}'.strip()), 0 if st.get('state') == 'done' else 1
    ready = engine.ready()
    missing = [x for x in ready.get('missing') or [] if isinstance(x, dict)]
    if browser:
        missing = [x for x in missing if x.get('what') == 'browser'] or [{'what': 'browser', 'mb': ready.get('browser_mb')}]
    if not missing:
        if not ready.get('ok') and ready.get('why'):
            return f'动画工具都下好了，可是这台电脑现在渲不了动画：{str(ready["why"]).rstrip("。")}。', 1
        return '动画工具都下好了，核对过没问题。', 0
    said = parts_said(missing)
    mb = round(sum(float(x.get('mb') or 0) for x in missing), 1)
    if not download:
        return (f'要下载：{said}' + (f'，共约 {mb:g} MB' if mb else '') + '。下载在后台进行，用户不用动手，下好会核对文件。'
                f'先用 tell owner 跟用户说一句要下什么、多大，然后运行 anim prepare{" --browser" if browser else ""} --download。'), 1
    clear(folder, STOP, WATCHER)
    write_state(folder, state='starting', started=time.time())
    me = Path(__file__).resolve().parent / 'later.py'
    try:
        proc = subprocess.Popen([sys.executable, '-B', str(me), str(Path(work).resolve()), 'fetch'] + (['--browser'] if browser else []),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDE, cwd=str(me.parent))
    except OSError as error:
        write_state(folder, state='failed', why=f'下载程序起不来（{error.__class__.__name__}）')
        return f'下载程序起不来（{error.__class__.__name__}）。照实告诉用户，这次没下成。', 1
    RUNNING[:] = [p for p in RUNNING if p.poll() is None] + [proc]
    if read_state(folder).get('state') == 'starting':
        write_state(folder, state='running', pid=proc.pid, started=time.time(), stage='下载', percent=0, line=SAY_DOWNLOAD.format(got=0, total=max(1, round(mb))))
    emit(ctx, 'downloading', what=said, mb=mb)
    text, code = wait(work, '', folder, ctx, prep=True)
    if code == 2:
        return f'在下载动画工具（{said}）。前台不等了，运行这一条让软件接着等，下好会把结果交给你：\n{LATER_PREP}', 0
    return text, code


def fetch(work, browser=False):
    """后台进程里真正去下载的那一步（anim prepare --download 起的）。"""
    folder = prepare_folder(work)
    base = dict(pid=os.getpid(), started=time.time())
    stop_flag = folder / STOP

    def stopping():
        return stop_flag.exists() or watcher_gone(folder)

    def progress(stage, percent=None, **more):
        write_state(folder, state='running', stage=stage, percent=percent, line=line_of(stage, percent, **more), **base)
    try:
        got = engine.prepare(progress, stopping, only='browser' if browser else None) or {}
    except engine.Failed as error:
        write_state(folder, state='failed', why=str(error), **base)
        return 1
    except Exception as error:
        write_state(folder, state='failed', why=f'下载出了意外（{error.__class__.__name__}），这次没下成', **base)
        return 1
    finally:
        clear(folder, STOP, WATCHER)
    write_state(folder, state='done', note=str(got.get('why') or '') if got.get('skipped') else '', **base)
    return 0


def emit(ctx, kind, **fields):
    if callable(ctx.get('emit')):
        try:
            ctx['emit'](kind, **fields)
        except Exception:
            pass
