"""调软件带的渲染程序（shell/anim_engine.py：HyperFrames + 浏览器 + 显卡编码）。只用子进程调它的命令行，不 import 它。
命令行约定：
  check                         → stdout 一行 JSON {ready, missing, download_mb, minutes, say, …}；退出码 0 能渲、10 要先下载、11 没有显卡编码、12 浏览器起不来
  prepare                       → 下载并核对（stdout 一行一个 JSON：stage download/verify/done/failed）
  render 工程 输出.mp4 --fps N   → 前台跑完；旁边写 输出.progress.json 和 输出.result.json
入口的位置：环境变量 CREATOR_ANIM_ENGINE（测试用），没设就用程序文件夹里的 shell/anim_engine.py。"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
APP = Path(__file__).resolve().parents[2]   # 软件的程序文件夹（plugins 的上一层）
SHIPPED = ('shell/anim_engine.py',)
NEED, NO_GPU, NO_BROWSER = 10, 11, 12
WHY = {2: '渲染程序没听懂参数', 10: '渲染组件还没下载', 11: '这台电脑没有能用的显卡编码（软件不用处理器编码出动画）', 12: '渲染用的浏览器起不来',
       13: '渲染失败', 14: '渲染被取消了', 15: '下载好的渲染组件校验对不上，没有运行，要重新下载'}


class Failed(Exception):
    """渲染没成，带一句给用户看的中文原因。"""


def entry():
    given = os.environ.get('CREATOR_ANIM_ENGINE')
    if given:
        return Path(given) if Path(given).is_file() else None
    for rel in SHIPPED:
        if (APP / rel).is_file():
            return APP / rel
    return None


def argv(*args):
    e = entry()
    if e is None:
        return None
    return ([sys.executable, '-B', str(e)] if e.suffix == '.py' else [str(e)]) + [str(a) for a in args]


def env():
    out = dict(os.environ)
    out.pop('ELECTRON_RUN_AS_NODE', None)
    out['PYTHONIOENCODING'] = 'utf-8'   # 入口是 Python，中文照 UTF-8 写进管道
    return out


def last_json(raw):
    for line in reversed(raw.decode('utf-8', 'replace').splitlines()):
        try:
            said = json.loads(line)
        except ValueError:
            continue
        if isinstance(said, dict):
            return said
    return {}


def ready():
    """{'ok': True} 能渲；{'ok': False, 'download': '要下什么、多大', 'mb': 数, 'minutes': 数} 要先下载；{'ok': False, 'why': …} 渲不了。
    都带 missing：还缺的（[{what, mb, broken}]，能渲时也可能缺 3D 建模工具），anim prepare 照它单独下；browser_mb 是备用浏览器多大（软件给了才有）。"""
    cmd = argv('check')
    if cmd is None:
        return {'ok': False, 'why': '这一版软件还没带渲染组件'}
    try:
        got = subprocess.run(cmd, capture_output=True, timeout=60, creationflags=HIDE, stdin=subprocess.DEVNULL, env=env())
    except (OSError, subprocess.TimeoutExpired) as error:
        return {'ok': False, 'why': f'渲染组件查不了（{error.__class__.__name__}）'}
    said = last_json(got.stdout)
    more = {'missing': [x for x in said.get('missing') or [] if isinstance(x, dict)], 'browser_mb': (said.get('parts') or {}).get('browser') if isinstance(said.get('parts'), dict) else None}
    if got.returncode == 0 and said.get('ready', True):
        return {'ok': True, 'encoder': said.get('encoder'), **more}
    if got.returncode == NEED:
        parts = [f'{x.get("what")} 约 {x.get("mb")} MB' for x in said.get('missing') or [] if isinstance(x, dict)]
        mb = said.get('download_mb')
        what = '、'.join(parts) or (f'约 {mb} MB' if mb else '渲染组件')
        return {'ok': False, 'download': what + (f'，共约 {mb} MB' if mb and parts else ''), 'mb': mb, 'minutes': said.get('minutes'), 'say': said.get('say'), **more}
    return {'ok': False, 'why': said.get('say') or WHY.get(got.returncode) or f'渲染组件不可用（{got.returncode}）', **more}


def estimate(plan):
    """估一下要多久（给用户的话里用）。实测约每帧 0.3 到 0.8 秒。"""
    frames = sum(float(s['dur']) for s in plan['scenes']) * float(plan.get('fps') or 30)
    lo, hi = frames * 0.3, frames * 0.8
    if hi < 90:
        return '一分钟左右'
    return f'{max(1, round(lo / 60))} 到 {max(2, round(hi / 60))} 分钟'


def prepare(progress, stopping=lambda: False, only=None):
    """下载渲染组件（软件核 sha256，对不上不运行）。progress(阶段, 百分比, got=, total=, what=)。only='browser' 只下备用浏览器。失败抛 Failed。"""
    cmd = argv('prepare', *(['--only', only] if only else []))
    if cmd is None:
        raise Failed('这一版软件还没带渲染组件')
    last = {}
    try:
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.PIPE, creationflags=HIDE, env=env()) as proc:
            for raw in proc.stdout:
                try:
                    said = json.loads(raw.decode('utf-8', 'replace'))
                except ValueError:
                    continue
                if not isinstance(said, dict):
                    continue
                last = said
                if said.get('stage') == 'download':
                    got, total = said.get('received') or 0, said.get('total') or 0
                    progress(f'下载 {said.get("what") or "渲染组件"} {got / 1e6:.0f}/{total / 1e6:.0f} MB' if total else f'下载 {said.get("what") or "渲染组件"}',
                             round(got * 100 / total) if total else None, got=got, total=total, what=said.get('what'))
                elif said.get('stage') == 'verify':
                    progress('核对下载的文件', None)
                if stopping():
                    try:
                        proc.stdin.write(b'cancel\n')
                        proc.stdin.flush()
                    except OSError:
                        pass
            code = proc.wait()
    except OSError as error:
        raise Failed(f'下载程序起不来（{error.__class__.__name__}）')
    if code != 0 or last.get('stage') == 'failed':
        raise Failed(str(last.get('why') or '渲染组件没下载成'))
    return last   # done 那一行；带 skipped 时是 3D 建模组件没下成，别的都好了


def render(folder, out, plan, progress, stopping=lambda: False):
    """前台跑软件的 render，同时把它的进度文件转成 progress(阶段, 百分比)。回 result.json 的内容。"""
    cmd = argv('render', folder, out, '--fps', f'{float(plan.get("fps") or 30):g}')
    if cmd is None:
        raise Failed('这一版软件还没带渲染组件')
    out.parent.mkdir(parents=True, exist_ok=True)
    prog, result = Path(str(out) + '.progress.json'), Path(str(out) + '.result.json')
    for p in (prog, result):
        try:
            p.unlink()
        except OSError:
            pass
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=HIDE, env=env())
    except OSError as error:
        raise Failed(f'渲染程序起不来（{error.__class__.__name__}）')
    # 进度从它的日志（只往后追加、不换名）里读最后一条 @hf-progress：读 progress.json 时 Windows 会挡住它换名写那个文件，渲染程序会因此中途退出
    log, seen = Path(str(out) + '.log'), ''
    while proc.poll() is None:
        try:
            with open(log, 'rb') as f:
                f.seek(max(0, log.stat().st_size - 4096))
                lines = [x for x in f.read().decode('utf-8', 'replace').splitlines() if x.startswith('@hf-progress ')]
            if lines and lines[-1] != seen:
                seen = lines[-1]
                p = json.loads(seen[len('@hf-progress '):])
                stage = {'capture': '画画面', 'encode': '编码', 'assemble': '编码'}.get(p.get('code'), '准备')
                progress(stage, min(99, int(p['pct'])) if isinstance(p.get('pct'), (int, float)) else None)
        except (OSError, ValueError):
            pass
        if stopping():
            subprocess.run(argv('cancel', out), capture_output=True, timeout=30, creationflags=HIDE, env=env())
        time.sleep(1)
    try:
        got = json.loads(result.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        got = {'ok': False, 'code': proc.returncode}
    finally:
        for p in (prog, result, Path(str(out) + '.pid')) + ((Path(str(out) + '.log'),) if proc.returncode == 0 else ()):
            try:
                p.unlink()
            except OSError:
                pass
    if not got.get('ok') or proc.returncode:
        code = got.get('code', proc.returncode)
        raise Failed(str(got.get('why') or WHY.get(code) or f'渲染程序退出了（{code}），没说原因'))
    return got
