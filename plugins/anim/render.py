"""anim render：检查、装配，然后交给软件带的渲染程序（shell/anim_engine.py）把 index.html 渲成 mp4。
渲染在一个不弹窗口的后台进程里跑（job），状态写在 动画/<名字>/.渲染.json；前台最多等 WAIT 秒，没渲完就给一条 later 命令让软件接着等。
第一次用要先下渲染组件时，不加 --download 就不开始，回话写明要下什么、多大，让成员先告诉用户。anim prepare 单独下（只缺 3D 建模工具、或 Edge 起不来要备用浏览器时）。
用户看得见：渲到哪、下到哪写进成员状态那一行（前台用 emit('progress')，later 里写软件给的 CREATOR_LATER_PROGRESS 文件）；开始下载时对话里说一句要下什么、多大。
停得下：later 里等着的进程号记在 .等着的；软件停掉它（用户点了停）时，后台那一步看到它没了，叫渲染程序连浏览器一起停。"""
import json
import os
import re
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import build, masked
from . import engine
from . import pieces
from . import work as W
from .says import action, inputs, name_arg

WAIT = 90
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
STATE = '.渲染.json'
STOP = '.停下'
WATCHER = '.等着的'
HANDED = '.交给later'   # 前台不等了、交给 later 的时刻：之后这么久还没人接着等（用户停了、关了），后台渲染自己停
GRACE = 300
PREP = '.下载组件'   # 动画/.下载组件/：anim prepare 的状态，和渲染同一套文件
LATER_PREP = "python .creator/kit/tool.py later anim prepare --wait"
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


def process_start(pid):
    """Windows 的进程创建时间在同一进程的整个生命周期内不变。"""
    if sys.platform == 'darwin' and isinstance(pid, int) and pid > 0:
        from .macproc import born
        return born(pid)
    if os.name != 'nt' or not isinstance(pid, int) or not 0 < pid <= 0xffffffff:
        return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32')
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        stamps = [wintypes.FILETIME() for _ in range(4)]
        if kernel.GetProcessTimes(wintypes.HANDLE(handle), *(ctypes.byref(x) for x in stamps)):
            return (stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))
    return None


def running(st):
    pid = st.get('pid')
    if not alive(pid):
        return False
    return os.name != 'nt' and sys.platform != 'darwin' or bool(st.get('created') and process_start(pid) == st['created'])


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
    if sys.platform == 'darwin':
        return process_start(pid) is not None
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def offspring(known):
    """known 是 {进程号: 创建时间}，把它们起的、还在跑的子孙补进去（渲染程序、浏览器、ffmpeg）。
    进程号会被复用：比上一级出生还早的不是它起的，不算。"""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('usage', wintypes.DWORD), ('pid', wintypes.DWORD), ('heap', ctypes.c_size_t), ('module', wintypes.DWORD),
                    ('threads', wintypes.DWORD), ('parent', wintypes.DWORD), ('priority', wintypes.LONG), ('flags', wintypes.DWORD), ('name', wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL('kernel32')
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = kernel.CreateToolhelp32Snapshot(2, 0)   # TH32CS_SNAPPROCESS
    if snap in (None, wintypes.HANDLE(-1).value):
        return
    rows, entry = [], Entry(size=ctypes.sizeof(Entry))
    try:
        more = kernel.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            rows.append((entry.pid, entry.parent))
            more = kernel.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snap)
    grew = True
    while grew:
        grew = False
        for pid, parent in rows:
            if parent in known and pid not in known and known[parent]:
                born = process_start(pid)
                if born and born >= known[parent]:
                    known[pid], grew = born, True


def kill(pid, tree=False):
    """按进程号停；tree=True 连它起的子进程（渲染程序、浏览器、ffmpeg）一起停。"""
    if not alive(pid):
        return
    if sys.platform == 'darwin' and tree:
        from .macproc import kill_tree
        return kill_tree(pid)
    if os.name == 'nt':
        if tree:
            known = {pid: process_start(pid)}
            for _ in range(10):   # 停的那一下它可能又起了新的：再找一遍，找不到新的才算完
                size = len(known)
                offspring(known)
                left = [p for p, born in known.items() if born and alive(p) and process_start(p) == born]
                for p in left:
                    kill(p)
                if not left and len(known) == size:
                    return
                time.sleep(0.1)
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


SHEET = '.看样'   # 动画/<名字>/.看样/<版本>.jpg：透明叠加层叠在底下画面上的几个时刻，拼成一张图（只放软件做的，不碰成员自己的文件）
SHEET_AT = (0.04, 0.15, 0.35, 0.6, 0.85, 0.97)
ENCODERS = {'prores': '带透明的 ProRes'}


def plate_print(work, plan, problems=None):
    """底下那段实拍是哪一份、从第几秒起：换过文件、改过起点，看样图就要重做。没有 --plate 回空。"""
    plate = plan.get('plate') if isinstance(plan.get('plate'), dict) else None
    try:
        start = float(plate['from'])
        span = float(plate['to']) - start
        film, at, _ = masked.safe(work, plate['media'], start, span, '动画看样')
        return [film, at, at + span, masked._sha(Path(work) / film), plan.get('size')]
    except (OSError, TypeError, KeyError, ValueError) as exc:
        if problems is not None:
            problems.append(str(exc) if type(exc) is ValueError else
                            f'请检查实拍文件 {plate.get("media", "") if plate else ""} 和取用时间，再生成看样图。')
        return []


def sheet(work, folder, plan, mov):
    """把刚渲好的透明叠加层叠在底下的画面上（有 --plate 就是那段实拍，照时间线的摆法整张放进画布、不裁；没有就垫一块灰底）取六个时刻拼成一张图，
    成员读一张图就看完。看的只是样子，做不出来不算渲染失败。回做没做成。"""
    size, fps = plan['size'], float(plan.get('fps') or 30)
    secs, tall = W.total(plan), size[1] > size[0]
    frames = max(1, round(secs * fps))
    picks = sorted({min(frames - 1, max(0, round(frames * k))) for k in SHEET_AT})
    stamp = plate_print(work, plan)
    under = (['-dts_delta_threshold', '1000000', '-ss', f'{stamp[1]:.6f}', '-t', f'{min(secs, stamp[2] - stamp[1]):.6f}', '-i', str(Path(work) / stamp[0])] if stamp   # 只放截出来的那一段：后面动画还没完的，底下就是空的
             else ['-f', 'lavfi', '-i', f'color=c=0x6b7280:s={size[0]}x{size[1]}:r={fps:g}:d={secs:g}'])
    pick = '+'.join(f'eq(n,{n})' for n in picks)   # 带逗号的式子要用引号包起来，下面 select 那里包了
    graph = (f'[0:v]scale={size[0]}:{size[1]}:force_original_aspect_ratio=decrease,pad={size[0]}:{size[1]}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:g},tpad=stop_mode=add:stop_duration={secs:g}:color=black,trim=duration={secs:g}[u];'
             f'[1:v]fps={fps:g}[o];[u][o]overlay=eof_action=pass:format=auto,'
             f"select='{pick}',"
             f'scale={"270:-2" if tall else "560:-2"},tile={"6x1" if tall else "3x2"}:padding=4')
    tmp = None
    try:
        box = W.folder(work, f'{W.HOME}/{folder.name}/{SHEET}')
        out, tmp = box / f'{Path(mov).stem}.jpg', box / f'.{uuid.uuid4().hex}.jpg'
        done = subprocess.run(['ffmpeg', '-hide_banner', '-nostdin', '-loglevel', 'error', '-n', *under, '-i', str(mov), '-filter_complex', graph,
                               '-frames:v', '1', '-c:v', 'mjpeg', '-q:v', '3', str(tmp)], capture_output=True, timeout=120, creationflags=HIDE, stdin=subprocess.DEVNULL)
        if done.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 500 and plate_print(work, plan) == stamp:
            pieces.store(tmp, out)
            pieces.save_json(out.with_suffix('.json'), {'at': [round(n / fps, 2) for n in picks], 'plate': stamp})
            mine = [p for p in box.glob(f'{folder.name}_v*.json') if re.fullmatch(re.escape(folder.name) + r'_v\d+', p.stem)]   # 只清自己做的那几张，最近三版留着
            for old in sorted(mine, key=lambda p: p.stat().st_mtime, reverse=True)[3:]:
                pieces.drop(old.with_suffix('.jpg'))
                pieces.drop(old)
            return True
    except (OSError, subprocess.SubprocessError, W.Bad):
        pass
    return False


def now_plan(folder):
    try:
        return W.load_plan(folder)
    except (W.Bad, OSError, ValueError):
        return None


def sheet_said(work, folder, out, plan=None):
    """回话里点名这一版的看样图。plan 给了：底下的实拍换过，先照现在的重做一张（透明层不用重渲）。没有、做不出来就不提。"""
    pic = folder / SHEET / f'{Path(str(out)).stem}.jpg'

    def info():
        try:
            got = json.loads(pic.with_suffix('.json').read_text(encoding='utf-8'))
            return got if isinstance(got, dict) and pic.is_file() else None
        except (OSError, ValueError):
            return None
    got = info()
    if plan and pieces.alpha(plan, True) and (not got or got.get('plate') != plate_print(work, plan)):   # 上次没做成、老项目没有这张图的，也补一张
        got = info() if sheet(work, folder, plan, Path(work) / out) else None
    if not got:
        return ''
    at = '、'.join(f'{t:g}' for t in got.get('at') or [])
    stamp = got.get('plate') or []
    short = W.total(plan) - (stamp[2] - stamp[1]) if plan and len(stamp) > 2 else 0
    gap = f'（这一层比参照的那段实拍长 {short:.1f} 秒，最后这截底下没有画面：把场改短，或者 anim new 时 --to 多截一点）' if short > 0.05 else ''
    if plan and plan.get('plate') and not stamp:
        problems = []
        plate_print(work, plan, problems)
        gap += '。实拍或遮挡无法核对，已垫灰底。' + ''.join(problems)
    return (f'\n先看这一张：{W.rel_of(work, pic)}（{"已经照时间线的摆法叠在那段实拍上" if got.get("plate") else "垫了灰底，放进时间线后底下是实拍"}，从左到右、从上到下是第 {at} 秒）{gap}。'
            '要改就改好再 anim render；看好了直接放，不会再渲。')


def put_hint(folder, name):
    """渲好以后教怎么放进时间线：叠加层放到实拍上面、不写 --at 从第 0 秒；普通动画不写 --at 接在最后。"""
    try:
        plan = W.load_plan(folder)
    except (W.Bad, OSError, ValueError):
        plan = {}
    overlay = bool(plan.get('overlay'))
    if overlay and plan.get('plate'):
        first = float((plan['plate'] or {}).get('from') or 0)
        return (f'\n放进时间线：anim put {name} 集名（那段实拍和这一层一起放，不写 --at 就接在主轨末尾；要整幅画面一起缓缓推近加 --push 1.08；这一层的旧版已经在时间线上，就原位换成新的，位置和推近照旧）。'
                f'那段实拍已经自己放在时间线上了，就只放这一层：anim put {name} 集名 --no-plate --at 秒，写素材第 {first:g} 秒在时间线上的位置。')
    if overlay:
        start = float(plan['at']) if isinstance(plan.get('at'), (int, float)) and plan['at'] >= 0 else 0.0
        return f'\n放进时间线：anim put {name} 集名 --at 秒（叠加层，放到实拍上面一条轨；不写 --at 从第 {start:g} 秒；--x、--y、--scale 整层挪动、缩放）。'
    return f'\n放进时间线：anim put {name} 集名 --at 秒（不写 --at 就接在最后）。'


def current(work, name):
    """全规格就是现在这个样子（分镜、场景、素材照现在算的指纹都对得上）：回成品的相对路径，不是回 None。等渲的那一会儿成员可能又改过。"""
    folder, _ = W.anim_dir(work, name)
    return pieces.full_is_current(work, folder, pieces.segments(folder, W.load_plan(folder), True))


def latest(work, name):
    """最新一版渲好的全规格成品（相对项目的路径），没有就 None。草稿不算。"""
    folder, _ = W.anim_dir(work, name)
    out = pieces.full_record(folder).get('out')
    if isinstance(out, str) and (Path(work) / out).is_file():
        return out
    st = read_state(folder)
    out = st.get('out')
    if st.get('state') == 'done' and st.get('kind') != 'draft' and isinstance(out, str) and (Path(work) / out).is_file():
        return out
    base = Path(work) / W.OUT
    have = sorted([*base.glob(f'{name}_v*.mp4'), *base.glob(f'{name}_v*.mov')], key=lambda p: p.stat().st_mtime) if base.is_dir() else []
    return W.rel_of(work, have[-1]) if have else None


def length(work, name):
    """这个动画多长（秒）。"""
    folder, _ = W.anim_dir(work, name)
    try:
        return W.total(W.load_plan(folder))
    except W.Bad:
        return 0


def wait_command(name, ctx):
    if not ctx.get('handoff'):
        return '请在软件里查询动画状态'
    return 'python .creator/kit/tool.py ' + ctx['handoff']('anim', 'wait', '--', name, files=inputs(ctx, name))


def said_state(work, name, ctx):
    folder, _ = W.anim_dir(work, name)
    st = read_state(folder)
    s = st.get('state')
    if not s:
        return '还没渲过。'
    if s == 'running':
        if not running(st):
            return '上一次渲染没跑完就停了（程序退出了）。重新 ' + action(ctx, 'render', name) + '。'
        return f'正在渲：{progress_words(st)}。等它用 {wait_command(name, ctx)}。'
    if s == 'done':
        if st.get('kind') == 'draft':
            return f'草稿渲好了：{st.get("out")}（{st.get("seconds", "?")} 秒渲完，只给你看）。放进时间线用 anim put {name_arg(ctx, name)} 集名（会出全规格）。'
        return f'渲好了：{st.get("out")}（{st.get("seconds", "?")} 秒渲完）。放进时间线用 anim put {name_arg(ctx, name)} 集名。'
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
    if str(stage).startswith(('画画面', '编码')) and isinstance(percent, (int, float)):
        return SAY_RENDER.format(pct=int(percent))
    return SAY_START


def parts_said(missing):
    """[{what, mb}] → '动画渲染工具 约 21.2 MB、3D 建模工具 约 0.8 MB'。"""
    return '、'.join(f'{NAMES.get(x.get("what"), x.get("what"))} {x.get("mb")} MB' if x.get('mb') else str(NAMES.get(x.get('what'), x.get('what')))
                    for x in missing if isinstance(x, dict))


def render(work, name, ctx, download=False, wait_only=False, full=False):
    """full=False 出草稿（试看：低帧率、只渲改过的场）；full=True 出全规格（放进时间线的那一版，anim put、anim make 用）。"""
    folder, _ = W.anim_dir(work, name)
    st = read_state(folder)
    if st.get('state') == 'running' and running(st):
        result = wait(work, name, folder, ctx)
        if wait_only or not full or result[1]:
            return result
        # 刚等完的可能是草稿或旧分镜。走下面同一次全规格校验，命中才复用。
    if wait_only:
        return said_state(work, name, ctx), 0 if st.get('state') == 'done' else 1
    from .main import three, refresh
    if not full and pieces.one_go(W.load_plan(folder)):
        full = True
    t_fg = time.monotonic()
    problems, notes = refresh(work, name)   # 改过的 3d-场景 JSON 照新的重新生成
    folder, plan, bad, warn = build.check(work, name, three)
    bad, warn = problems + bad, notes + warn
    lost = ''.join(f'\n提醒：{x}' for x in notes)   # 重新生成时冲掉了手改的地方：没渲成也要说，不然成员不知道
    if bad:
        return '还渲不了，先改这些（只改点到的那几场，别的场不用动）：\n' + '\n'.join(f'- {x}' for x in bad) + lost, 1
    build.assemble(folder, plan)
    t_ready = time.monotonic()
    ready = engine.ready()
    fg = {'检查装配': round(t_ready - t_fg, 1), '问渲染程序': round(time.monotonic() - t_ready, 1)}   # 前台在起后台渲染之前各花几秒（量开销用）
    if not ready.get('ok'):
        if ready.get('download') and not download:
            took = f'，大概 {ready["minutes"]} 分钟' if ready.get('minutes') else ''
            return (f'这台电脑第一次做动画，要先下载渲染组件：{ready["download"]}{took}。下载在后台进行，用户不用动手，下好会核对文件。'
                    f'先用 tell owner 跟用户说一句要下什么、多大、大概多久，然后运行 {action(ctx, "render", name, "--download")}。' + lost), 1
        if not ready.get('download'):
            return f'这台电脑现在渲不了动画：{str(ready.get("why") or "渲染组件不可用").rstrip("。")}。照实告诉用户，这一版先不加这段动画，别的照常做。' + lost, 1
        emit(ctx, 'downloading', what=parts_said(ready.get('missing') or []) or ready['download'], mb=ready.get('mb'))
    else:
        download = False
        from . import pagecheck
        broken = pagecheck.check(work, name)   # 有手写场时先在浏览器里加载一遍：脚本一报错，渲染会卡在准备阶段一帧不截
        if broken:
            return '还渲不了，页面在浏览器里一加载就出错，先改这些：\n' + '\n'.join(f'- {x}' for x in broken) + lost, 1
    fg['页面检查'] = round(time.monotonic() - t_fg - fg['检查装配'] - fg['问渲染程序'], 1)
    segs = pieces.segments(folder, plan, full)
    if full:
        same = pieces.full_is_current(work, folder, segs)
        if same:
            return (f'{name} 的全规格已经是现在的样子：{same}（上次渲好以后没改过，不用重渲）。' + sheet_said(work, folder, same, plan)
                    + put_hint(folder, name_arg(ctx, name)) + ''.join(f'\n提醒：{x}' for x in warn)), 0
    left = pieces.todo(segs)
    plan_said = plan_words(work, segs, left, full, plan)
    clear(folder, STOP, WATCHER, HANDED)   # 上一次留下的「停下」「等着的」不算这一次的
    if full:
        out, out_rel = W.next_version(work, name, pieces.ext(plan, full))
    else:
        out = pieces.slot(folder / pieces.DRAFT)
        out_rel = W.rel_of(work, out)
    secs = W.total(plan)
    kind = 'full' if full else 'draft'
    write_state(folder, state='starting', out=out_rel, started=time.time(), seconds_of_video=secs, kind=kind, plan=plan_said, fg=fg)
    me = Path(__file__).resolve().parent / 'later.py'
    try:
        proc = subprocess.Popen([sys.executable, '-B', str(me), str(Path(work).resolve()), 'job', name, out_rel] + (['--download'] if download else []) + (['--full'] if full else []),
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDE, cwd=str(me.parent))   # 不把项目文件夹当工作目录，免得它在渲染期间删不掉、改不了名
    except OSError as error:
        write_state(folder, state='failed', why=f'渲染程序起不来（{error.__class__.__name__}）')
        return f'渲染程序起不来（{error.__class__.__name__}）。照实告诉用户，这次没渲成。' + lost, 1
    RUNNING[:] = [p for p in RUNNING if p.poll() is None] + [proc]   # 留着它，不让 Python 以为没人管
    # 「渲染中」由后台那一步自己一开始就写（带它的进程号）。前台不再补写：段都存着时后台几十毫秒就渲完写了「好了」，前台再写会把它盖回「渲染中」
    emit(ctx, 'render', name=name, out=out_rel)
    text, code = wait(work, name, folder, ctx, proc=proc)
    if code == 2:   # 还在渲
        W.write_text(folder / HANDED, str(time.time()))
        return (f'在渲 {name}：{plan_said}。前台不等了，运行这一条让软件接着等，渲好会把结果交给你（等的时候别再 anim render，会从头再来）：'
                f'\n{wait_command(name, ctx)}' + ''.join(f'\n提醒：{x}' for x in warn)), 0
    return text + ''.join(f'\n提醒：{x}' for x in warn), code


def plan_words(work, segs, left, full, plan):
    """这次要渲什么、复用什么、大概多久（回给成员，让它心里有数、别反复渲）。"""
    fps, _ = pieces.spec(plan, full)
    what = f'全规格（{fps:g} 帧/秒）' if full else f'草稿（{fps:g} 帧/秒，只给你看）'
    if not left:
        return f'{what}，{len(segs)} 段都没改，直接接上次渲好的，几秒就好'
    ids = '、'.join('+'.join(s['ids']) for s in left)
    reuse = len(segs) - len(left)
    secs = round(sum(s['end'] - s['start'] for s in left), 2)
    guess = pieces.said_time(pieces.guess_seconds(work, segs))
    return (f'{what}，要渲第 {ids} 场（共 {secs:g} 秒）' + (f'，另外 {reuse} 段没改，直接用上次渲好的' if reuse else '') + f'，估计{guess}')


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


def wait(work, name, folder, ctx, limit=None, prep=False, proc=None):
    """等渲染（prep=True 是等 anim prepare 的下载）结束。回 (话, 码)：0 好了、1 失败、2 还在跑（前台等够了）。"""
    given = ctx.get('foreground_s')
    limit = limit if limit is not None else ctx['wait_s'] if ctx.get('wait_s') else 6 * 3600 if ctx.get('background') else WAIT if not given else max(10, min(WAIT, given - 5))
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
            did = f'，{st["did"]}' if st.get('did') else ''
            if st.get('kind') == 'draft':
                return (f'{name} 的草稿渲好了：{out}（{st.get("seconds", "?")} 秒渲完{did}）。草稿是 {pieces.DRAFT_FPS} 帧/秒、压得比较狠，只给你自己看效果，别拿它 cut add。'
                        f'\n改的话改好几处再一起 anim render（只重渲改过的场）；看好了放进时间线：anim put {name_arg(ctx, name)} 集名 --at 秒（会出全规格，也只补渲改过的场）。'), 0
            emit(ctx, 'made', file=out)
            return (f'{name} 渲好了：{out}（{st.get("seconds", "?")} 秒渲完{did}，{ENCODERS.get(st.get("encoder"), st.get("encoder")) or "显卡编码"}）。'
                    + sheet_said(work, folder, out, now_plan(folder)) + put_hint(folder, name_arg(ctx, name))), 0
        if st.get('state') == 'failed':
            return (f'动画工具没下成：' if prep else f'{name} 没渲成：') + str(st.get('why') or '原因没拿到'), 1
        told(ctx, st.get('line'), seen)
        if st.get('state') == 'starting' and proc is not None and proc.poll() is not None:   # 后台那一步一个字没写就退了
            time.sleep(0.5)
            if read_state(folder).get('state') != 'starting':
                continue
            write_state(folder, state='failed', why='渲染程序起来就退出了，没留下原因')
            return f'{name} 没渲成：渲染程序起来就退出了，没留下原因。可以再 {action(ctx, "render", name)} 试一次；再不行照实告诉用户。', 1
        if st.get('state') == 'running' and not running(st):
            time.sleep(0.5)
            st = read_state(folder)
            if st.get('state') in ('done', 'failed'):
                continue
            write_state(folder, state='failed', why='渲染程序中途退出了，没留下原因')
            return f'{name} 没渲成：渲染程序中途退出了，没留下原因。可以再 {action(ctx, "render", name)} 试一次；再不行照实告诉用户。', 1
        if callable(stopping) and stopping():
            (folder / STOP).write_text('停', encoding='utf-8')   # 后台那一步看到它会叫渲染程序停下、连浏览器一起收掉
            for _ in range(20):
                if not running(st):
                    break
                time.sleep(0.5)
            # 项目记录可能来自断电前，进程号已经复用。只停自己手上的子进程，或者创建时间和记录对得上的那一个，连它起的渲染程序和浏览器一起。
            ours = proc is not None and proc.pid == st.get('pid') and proc.poll() is None
            if (os.name == 'nt' or sys.platform == 'darwin') and (ours or running(st)):
                kill(st['pid'], tree=True)
            elif ours:
                proc.kill()
            write_state(folder, state='failed', why='这件活被停下了，渲染也一起停了')
            return '这件活被停下了，渲染也一起停了。', 1
        if time.monotonic() > end:
            return f'还在{"下载" if prep else "渲"}：{progress_words(st)}', 2
        time.sleep(1)


def job(work, name, out_rel, download, full=False):
    """后台进程里真正去渲的那一步（要下载就先下载）。分段渲：指纹没变的段直接用 .片段/ 里上次渲好的，只渲变了的段，最后接起来。
    先出到 动画/<名字>/.出片/，成了再挪到位置，半截的文件不会出现在素材里。"""
    folder, _ = W.anim_dir(work, name)
    plan = W.load_plan(folder)
    t0 = time.time()
    kind = 'full' if full else 'draft'
    prior = read_state(folder)
    base = dict(pid=os.getpid(), created=process_start(os.getpid()), out=out_rel, started=t0, seconds_of_video=W.total(plan), kind=kind, fg=prior.get('fg'), plan=prior.get('plan'))
    write_state(folder, state='running', stage='准备', percent=0, **base)   # 一开始就写上自己的进程号，前台和 anim wait 照它判断还在不在
    stop_flag = folder / STOP
    fps, quality = pieces.spec(plan, full)
    segs = pieces.segments(folder, plan, full)
    left = pieces.todo(segs)
    frames_left = sum(s['frames'] for s in left) or 1
    done_frames = [0]
    which = ['']

    def stopping():
        return stop_flag.exists() or watcher_gone(folder) or nobody_waits(folder)

    def progress(stage, percent=None, **more):
        write_state(folder, state='running', stage=stage, percent=percent, line=line_of(stage, percent, **more), **base)

    def seg_progress(stage, percent=None, **more):   # 一段里的百分比折成这次要渲的全部帧里的百分比
        if isinstance(percent, (int, float)) and stage in ('画画面', '编码'):
            seg = current[0]
            percent = min(99, int((done_frames[0] + seg['frames'] * percent / 100) * 100 / frames_left))
        progress(stage + which[0], percent, **more)

    current = [None]
    final = Path(work) / out_rel
    token = uuid.uuid4().hex
    temp = W.folder(work, f'{W.HOME}/{name}/.出片') / (token + final.suffix)
    try:
        if download:
            progress('下载渲染组件')
            engine.prepare(progress, stopping)
        W.folder(work, f'{W.HOME}/{name}/{pieces.CACHE}')
        got = {}
        whole = [pieces.whole_first(segs)]

        def same_as_started(ids=None):   # 装页以后核一遍：开工后成员又改了哪场，这次渲的就和记的指纹对不上，不能存
            now = {s['key'] for s in pieces.segments(folder, W.load_plan(folder), full)}
            changed = [', '.join(s['ids']) for s in segs if (ids is None or s['ids'] == ids) and s['key'] not in now]
            if changed:
                raise engine.Failed(f'渲的时候第 {"、".join(changed)} 场又被改了，这次渲的不算。改好以后再 anim render {name}')

        def render_whole():   # 整页一次渲（每段开头放关键帧），成片就用它；再按段切开存进 .片段/，以后改哪段只渲哪段
            total = sum(s['frames'] for s in segs) or 1
            current[0], done_frames[0], which[0] = {'frames': total}, 0, ''
            piece = temp.with_name(f'{token}.整页.part{pieces.ext(plan, full)}')
            started = time.time()
            build.assemble(folder, plan)
            same_as_started()
            try:
                did = engine.render(folder, piece, plan, whole_progress, stopping, fps=fps, quality=quality,
                                    keyframes_at=pieces.cuts(segs) if len(segs) > 1 else None, alpha=pieces.alpha(plan, full))
            except engine.Failed:
                if nobody_waits(folder):
                    raise engine.Failed(f'前台交给 later 以后 {GRACE // 60} 分钟没人接着等（多半是这件活被停了），渲染就停了。要的话再 anim render {name}')
                raise
            if not piece.is_file() or piece.stat().st_size < 1000:
                raise engine.Failed('渲染程序说渲完了，可是没出视频文件')
            pieces.learn(work, time.time() - started, total)
            try:   # 整页的渲染日志放 .片段/ 里（排查慢在哪），下一次整页渲盖掉
                pieces.store(Path(str(piece) + '.done.log'), folder / pieces.CACHE / '整页.log')
            except (OSError, W.Bad):
                pass
            if not (did or {}).get('keyframes'):   # 这台电脑的显卡编码保证不了切点是 IDR（英特尔、AMD）：不切，每次整页渲
                base['did'] = f'整页一次渲（{len(segs)} 段）；这台电脑的显卡编码不能按段存，改一场也是整页渲'
            else:
                progress('按段存好', 99)
                try:
                    parts = [temp.with_name(f'{token}.{i}{temp.suffix}') for i in range(len(segs))]
                    engine.split(piece, pieces.cuts(segs), parts)
                    for part, seg in zip(parts, segs):
                        pieces.store(part, seg['file'])
                    base['did'] = f'整页一次渲（{len(segs)} 段），已按段存好，以后改哪场只渲那一段'
                except engine.Failed as error:   # 切不开不耽误这次的成片，只是下次改一场还得整页渲
                    base['did'] = f'整页一次渲（{len(segs)} 段）；按段存没成（{error}），下次改一场还会整页渲'
            piece.rename(temp)
            return did

        def whole_progress(stage, percent=None, **more):
            if isinstance(percent, (int, float)) and stage in ('画画面', '编码'):
                percent = min(99, int(percent))
            progress(stage, percent, **more)

        def drop_cache():   # 存的段不能接了（编码参数对不上、单渲的帧数不对）：清掉，改整页渲再切开存
            for s in segs:
                for q in (s['file'], s['file'].with_suffix('.log')):
                    try:
                        pieces.drop(q)
                    except OSError:
                        pass

        if whole[0]:
            left = []
            got = render_whole()
        for i, seg in enumerate(left):
            current[0] = seg
            which[0] = f'（第 {i + 1}/{len(left)} 段）' if len(left) > 1 else ''
            piece = temp.with_name(f'{token}.{seg["key"]}.part{pieces.ext(plan, full)}')
            started = time.time()
            page = None
            if len(segs) > 1:   # 这一段单独装一页、从 0 秒起整页渲（不用 --start/--end：截段时 HyperFrames 不边抓边编，每段多花 5 到 16 秒）
                page = f'段_{token}_{i}.html'
                build.assemble(folder, plan, only=seg['ids'], name=page, total=seg['end'] - seg['start'])
                page_data = (folder / page).read_bytes()
                same_as_started(seg['ids'])
            else:   # 只有一段：照现在的场景重新装整页再核指纹（前台装页后还查了页面，这段时间里场可能又被改了）
                build.assemble(folder, plan)
                same_as_started()
            try:
                got = engine.render(folder, piece, plan, seg_progress, stopping, fps=fps, quality=quality, composition=page, alpha=pieces.alpha(plan, full))
            except engine.Failed:
                if nobody_waits(folder):
                    raise engine.Failed(f'前台交给 later 以后 {GRACE // 60} 分钟没人接着等（多半是这件活被停了），渲染就停了。要的话再 anim render {name}')
                raise
            finally:
                if page:
                    try:
                        if not W.linked(folder / page) and (folder / page).read_bytes() == page_data:
                            (folder / page).unlink()
                    except OSError:
                        pass
            if not piece.is_file() or piece.stat().st_size < 1000:
                raise engine.Failed('渲染程序说渲完了，可是没出视频文件')
            if page and isinstance(got.get('frames'), int) and got['frames'] != seg['frames']:   # 单渲出来的帧数和这一段该有的对不上：接上去成片会差帧，不存，改整页渲
                drop_cache()
                whole[0] = True
                got = render_whole()
                break
            pieces.store(piece, seg['file'])
            try:   # 这一段的渲染日志跟着它放（排查慢在哪；清缓存时一起清）
                pieces.store(Path(str(piece) + '.done.log'), seg['file'].with_suffix('.log'))
            except (OSError, W.Bad):
                pass
            pieces.learn(work, time.time() - started, seg['frames'])
            done_frames[0] += seg['frames']
        if not whole[0] and pieces.todo(segs):
            raise engine.Failed('片段有变动，已保留。请重新出片。')
        if whole[0]:
            pass   # 成片就是整页渲出来的那个，已经在 temp
        elif len(segs) == 1:
            import shutil
            with segs[0]['file'].open('rb') as src, temp.open('xb') as dst:
                shutil.copyfileobj(src, dst)
        else:
            progress('接起来', 99)
            try:
                engine.concat(temp, [s['file'] for s in segs])
            except engine.Mismatch:   # 存的段和这次渲的编码参数对不上（换了电脑、换了显卡编码、升级过）：清掉这几段，整页重渲
                drop_cache()
                whole[0] = True
                got = render_whole()
        if not temp.is_file() or temp.stat().st_size < 1000:
            raise engine.Failed('渲染程序说渲完了，可是没出视频文件')
        if full:
            W.folder(work, W.OUT)
            signature = pieces.full_signature(temp)
            temp.rename(final)
        else:
            pieces.store(temp, final)
        if pieces.alpha(plan, full):
            progress('做看样图', 99)
            sheet(work, folder, plan, final)
        if full:
            pieces.save_json(pieces.slot(folder / pieces.FULL), {'keys': [s['key'] for s in segs], 'out': out_rel, 'signature': signature})
        for s in segs:   # 用过的段摸一下：清理时最近用过的留着
            try:
                if pieces.recorded(s['file']):
                    os.utime(s['file'])
            except OSError:
                pass
        pieces.prune(folder, {s['key'] for s in segs} | set(pieces.full_record(folder).get('keys') or []))
        if not whole[0]:
            base['did'] = (f'渲了 {len(left)} 段' + (f'、{len(segs) - len(left)} 段没改直接用上次的' if len(segs) > len(left) else '')) if left else f'{len(segs)} 段都没改，直接接上次的'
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
    if st.get('state') == 'running' and running(st):
        return wait(work, '', folder, ctx, prep=True)
    if wait_only:
        return ('动画工具下好了。' if st.get('state') == 'done' else f'没在下载动画工具。{st.get("why") or ""}'.strip()), 0 if st.get('state') == 'done' else 1
    ready = engine.ready()
    if sys.platform == 'darwin' and engine.entry() is None:   # 别说成「都下好了」，也不去下 Windows 用的那些
        return f'{engine.NOT_SHIPPED}，什么都没下，这台电脑现在做不了动画。照实告诉用户，这一版先不加动画，别的照常做。', 1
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
        write_state(folder, state='running', pid=proc.pid, created=process_start(proc.pid), started=time.time(), stage='下载', percent=0, line=SAY_DOWNLOAD.format(got=0, total=max(1, round(mb))))
    emit(ctx, 'downloading', what=said, mb=mb)
    text, code = wait(work, '', folder, ctx, prep=True)
    if code == 2:
        return f'在下载动画工具（{said}）。前台不等了，运行这一条让软件接着等，下好会把结果交给你：\n{LATER_PREP}', 0
    return text, code


def fetch(work, browser=False):
    """后台进程里真正去下载的那一步（anim prepare --download 起的）。"""
    folder = prepare_folder(work)
    base = dict(pid=os.getpid(), created=process_start(os.getpid()), started=time.time())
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
