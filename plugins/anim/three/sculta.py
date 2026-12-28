"""调 Sculta 建模：脚本进、glb 出。Sculta 本身由软件下载并核对校验值，这里只找软件给的入口、起子进程、照实回话。"""
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from ..lottie import put_new

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
TIMEOUT = 100          # 插件一次调用要在两分钟内返回
NOT_READY = '建模工具 Sculta 还没准备好（第一次用要先下载，或者这台电脑连不上下载地址），这次建不了模型。不需要模型的 3D 模板照常能用：3d-标题、3d-柱状图，转台和推进不写 model 用 shape 的几何体。'


def runner():
    """软件给的 Sculta 入口：回 argv 前缀（后面接 脚本 输出.glb），没有就回 None。"""
    from . import runtime
    return runtime.sculta_argv()


def _gone(f):
    """删掉文件；是链接就删链接本身（不跟过去）。干活的进程刚被杀时文件可能还被占着，等一下再删。"""
    for _ in range(25):
        try:
            os.unlink(f)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.2)


def _stop(p):
    """连子孙一起杀：外层是软件的 Python，真正算模型的是它起的 electron.exe，只杀外层会留下它满载 CPU。"""
    if sys.platform == 'darwin':
        from ..macproc import kill_tree
        kill_tree(p.pid)
        p.wait()
        return
    try:
        subprocess.run(['taskkill', '/PID', str(p.pid), '/T', '/F'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=NO_WINDOW, timeout=20)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        p.kill()
    except OSError:
        pass
    p.wait()


def build(script, out, stopping=None):
    """回 (成功与否, 给成员看的话)。成功时 out 已经写好。"""
    argv = runner()
    if not argv:
        return False, ('小薇里还没有苹果电脑用的建模工具，这次建不了模型，照实告诉用户。' if sys.platform == 'darwin' else NOT_READY)
    script, out = Path(script), Path(out)
    uid = uuid.uuid4().hex
    tmp = out.with_name(uid + '.建模中.glb')
    log = out.with_name(uid + '.建模输出.txt')

    def said():
        try:
            return log.read_bytes().decode('utf-8', 'replace').strip()
        except OSError:
            return ''
        finally:
            _gone(log)

    try:
        with open(log, 'xb') as fh:
            p = subprocess.Popen(argv + [str(script), str(tmp), '--scene'], stdout=fh, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, env=dict(os.environ, NO_COLOR='1', PYTHONIOENCODING='utf-8'))
    except OSError as e:
        said()
        return False, f'建模工具起不来（{e.strerror or e}）。{NOT_READY}'
    t0 = time.monotonic()
    while p.poll() is None:
        if stopping and stopping():
            _stop(p)
            said()
            _gone(tmp)
            return False, '建模被停下了，没出模型。'
        if time.monotonic() - t0 > TIMEOUT:
            _stop(p)
            said()
            _gone(tmp)
            return False, f'建模超过 {TIMEOUT} 秒还没完，停了。脚本可能太复杂（细分、布尔运算太多），拆成几个零件分别建。'
        time.sleep(0.2)
    text = said()
    if p.returncode != 0 or not tmp.is_file() or tmp.stat().st_size == 0:
        _gone(tmp)
        if p.returncode == 20:
            return False, NOT_READY + ('\n' + text[-400:] if text else '')
        if p.returncode == 21:
            return False, '建模脚本有错，没出文件。照下面 Sculta 的报错改脚本再建：\n' + text[-1500:]
        if p.returncode == 15:
            return False, '下好的建模工具校验对不上，为了安全没有运行。重新准备一次动画工具再试。不需要模型的 3D 模板照常能用。'
        return False, '建模失败，Sculta 说：\n' + (text[-1500:] or f'（没有输出，退出码 {p.returncode}）')
    try:
        put_new(tmp, out)
    except FileExistsError:
        return False, '已有同名模型，请换个名字再建。'
    finally:
        _gone(tmp)
    return True, ''
