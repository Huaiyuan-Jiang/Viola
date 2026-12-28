"""软件自己准备的 AI 模型：智能抠像、人声分离、消除笔要用的模型文件，和跑这些模型的运行库。用户不用去找、不用自己放。

一样东西起一个这样的进程：python -B -m shell.model_install <matte|separate|erase|runtime> [--cli]
标准输出一行一个 JSON，和 shell/onboard_install.py 一样：{"stage": "download", "received", "total"}、{"stage": "install"}、
{"stage": "done", "version"}、{"stage": "failed", "code", "why"}。code 是 offline、download、disk、blocked、busy、cancelled、unknown。
装模型之前先看运行库在不在，不在就先装运行库（同一个进程里接着装）。

装在哪：代装程序文件夹（shell/onboard_programs.py 的 programs_dir()）下的 ai：
  ai/runtime/onnxruntime/…   ONNX Runtime 的 DirectML 版（PyPI 上的 onnxruntime-directml 轮子解开，只取 onnxruntime 这个包），
                             有能用的显卡（N 卡、A 卡、核显都行）就用显卡算，没有就用处理器
  ai/<名字>/model.onnx        模型文件；同一个文件夹里放 许可.txt（来源、作者、许可）和 版本.json（装好的标记，插件看它）
每个文件的大小和 SHA256 写死在下面（从下面的地址下下来逐个核过），对不上不用。国内镜像（hf-mirror、阿里云、腾讯云的 PyPI 镜像）在前，
断了接着下，进程重开也接着下（半截文件放 ai/.partial）。全部核对、试载入通过才换名到正式位置；中途失败或取消，临时文件夹整个删掉。
许可都能商用：MODNet（Apache-2.0）、HTDemucs（MIT）、MI-GAN（MIT）、ONNX Runtime（MIT），写在 第三方许可.md。
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from shell import onboard_install as base  # noqa: E402
from shell.onboard_programs import programs_dir, HIDE  # noqa: E402

PYPI_PATH = '60/53/2bd2696fac19cf8ca55496a0bcfe431f3aff9579eabbb0e231dc238acf6f/onnxruntime_directml-1.24.4-cp313-cp313-win_amd64.whl'
RUNTIME = dict(version='onnxruntime-directml 1.24.4', size=25112253, sha256='2f1031cb2281e5b27cca9efe0b9399317c7286e4d226f7a79d4ab79bbd94d19e',
               urls=tuple(m + PYPI_PATH for m in ('https://mirrors.aliyun.com/pypi/packages/', 'https://mirrors.cloud.tencent.com/pypi/packages/',
                                                  'https://files.pythonhosted.org/packages/')),
               notice='ONNX Runtime (DirectML build) 1.24.4: MIT License, https://github.com/microsoft/onnxruntime\n')
if base.MAC:   # 苹果：普通版的 ONNX Runtime（带 CoreML），PyPI 官方登记的校验值；只有苹果芯片的
    PYPI_PATH = 'e9/f0/8a21ec0a97e40abb7d8da1e8b20fb9e1af509cc6d191f6faa75f73622fb2/onnxruntime-1.24.4-cp313-cp313-macosx_14_0_arm64.whl'
    RUNTIME = dict(version='onnxruntime 1.24.4', size=17341922, sha256='e99a48078baaefa2b50fe5836c319499f71f13f76ed32d0211f39109147a49e0',
                   urls=tuple(m + PYPI_PATH for m in ('https://mirrors.aliyun.com/pypi/packages/', 'https://mirrors.cloud.tencent.com/pypi/packages/',
                                                      'https://files.pythonhosted.org/packages/')),
                   notice='ONNX Runtime 1.24.4: MIT License, https://github.com/microsoft/onnxruntime\n')
RUNTIME_PY = 'cp313'   # 轮子只给这一版 Python；发布包自带的就是 3.13


def hf(repo, path):
    return (f'https://hf-mirror.com/{repo}/resolve/main/{path}', f'https://huggingface.co/{repo}/resolve/main/{path}')


MODELS = {
    'matte': dict(title='智能抠像模型', size=25888640, sha256='07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9',
                  urls=hf('Xenova/modnet', 'onnx/model.onnx'), version='MODNet (photographic portrait matting), ONNX',
                  notice='MODNet: Apache License 2.0. Authors: Zhanghan Ke et al. https://github.com/ZHKKKe/MODNet\n'
                         'ONNX export: https://huggingface.co/Xenova/modnet (Apache License 2.0)\n'),
    'separate': dict(title='人声分离模型', size=304321552, sha256='d2b401f322558cd57d67a752ed7be3fa55178a0626011eda8ac7bb74e17280c0',
                     urls=hf('smank/htdemucs-onnx', 'htdemucs.onnx'), version='HTDemucs (Demucs v4), ONNX',
                     notice='Demucs / HTDemucs code and pretrained weights: MIT License, (c) Meta Platforms, Inc. https://github.com/facebookresearch/demucs\n'
                            'ONNX-exportable HTDemucs (conv STFT): Mixxx Development Team demucs fork, MIT. https://github.com/mixxxdj/demucs\n'
                            'ONNX conversion: https://huggingface.co/smank/htdemucs-onnx (MIT)\n'),
    'erase': dict(title='消除笔模型', size=28079181, sha256='6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b',
                  urls=hf('andraniksargsyan/migan', 'migan_pipeline_v2.onnx'), version='MI-GAN pipeline v2, ONNX',
                  notice='MI-GAN: MIT License, (c) 2024 Picsart AI Research (PAIR). https://github.com/Picsart-AI-Research/MI-GAN\n'
                         'ONNX: https://huggingface.co/andraniksargsyan/migan (MIT)\n'),
}
TITLES = dict(runtime='AI 模型运行库', **{k: v['title'] for k, v in MODELS.items()})
MARK = '版本.json'


def ai_dir(root=None):
    return Path(root) if root else programs_dir() / 'ai'


def ready(name, root=None):
    """装好了没有：标记在、文件大小对。插件那边用同样的看法（plugins/post/ai_models.py、plugins/audiofix/ai_models.py）。"""
    folder = ai_dir(root) / name
    if name == 'runtime':
        return (folder / MARK).is_file() and (folder / 'onnxruntime' / '__init__.py').is_file()
    model = folder / 'model.onnx'
    return (folder / MARK).is_file() and model.is_file() and model.stat().st_size == MODELS[name]['size']


RUNTIME_THREADS = threading.Lock()
MAC_ONLY = '{title}要苹果芯片和 macOS 14 或更新的系统，这台电脑装不了，所以没有下载。'


class Job(base.Job):
    """照 onboard_install.Job 的下载、核对、换名，装进 programs/ai。"""

    def __init__(self, program, out=None, root=None, wait=None):   # noqa: D107  不调父类：父类按它自己的程序表查名字和空间
        self.program, self.title = program, TITLES[program]
        self.out = out or sys.stdout
        self.root = ai_dir(root)
        self.stop = threading.Event()
        self.staging, self.child, self.lock = None, None, None
        self.received, self.total, self.last = 0, 0, 0.0
        self.made_node = False
        self.wait = wait or 30
        self.shipped = base.SHIPPED

    def need_mb(self):
        mb = 0 if ready('runtime', self.root) else 80
        return mb + (0 if self.program == 'runtime' else MODELS[self.program]['size'] * 2 // (1024 * 1024) + 20)

    def no_space(self):
        if sys.platform == 'darwin':   # 苹果没有盘符，写出来是一整条带用户名的路径
            return f'硬盘空间不够，准备{self.title}要大约 {self.need_mb()} 兆。'
        drive = (Path(self.root).drive or str(self.root)).rstrip(':')
        return f'{drive} 盘空间不够，准备{self.title}要大约 {self.need_mb()} 兆。'

    def room(self):
        probe = self.root
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        try:
            free = shutil.disk_usage(probe).free
        except OSError:
            return
        if free < self.need_mb() * 1024 * 1024:
            raise base.Failed('disk', self.no_space())

    def begin(self):
        """临时文件夹放在 ai/.staging 下，只收拾这里面自己这一样留下的，不碰 onboard_install 正在用的 programs/.staging。"""
        folder = self.root / '.staging'
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob(f'{self.program}-*'):
            base.remove(old)
        self.staging = folder / f'{self.program}-{uuid.uuid4().hex[:8]}'
        self.staging.mkdir()

    def partial(self, name):
        folder = self.root / '.partial'
        folder.mkdir(parents=True, exist_ok=True)
        return folder / name

    def get(self, name, size, sha256, urls):
        """下一个文件到 ai/.partial（断了接着下，进程重开也接着下），核对 SHA256，回它的路径。"""
        dest = self.partial(name)
        if dest.is_file() and dest.stat().st_size == size and self.digest(dest, 'sha256').hexdigest() == sha256:
            self.received += size
            self.progress(force=True)
            return dest
        self.total += size
        self.fetch(urls, dest, size=size, resume=True)
        self.say(stage='install')
        self.verify(dest, sha256=sha256)
        return dest

    def probe(self, runtime_dir, model=None):
        """在另一个进程里载入运行库（和模型）试一次：载不进就不算装好。回 (能用的计算设备列表)。"""
        code = ('import json,sys;sys.path.insert(0,sys.argv[1]);import onnxruntime as o;o.set_default_logger_severity(3);'
                'm=sys.argv[2] if len(sys.argv)>2 else None;'
                's=o.InferenceSession(m,providers=["CPUExecutionProvider"]) if m else None;'
                'print(json.dumps(o.get_available_providers()))')
        argv = [sys.executable, '-I', '-B', '-c', code, str(runtime_dir)] + ([str(model)] if model else [])
        try:
            done = subprocess.run(argv, capture_output=True, timeout=180, creationflags=HIDE, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise base.Failed('unknown', f'{self.title}装好以后试载入超时了。') from None
        lines = done.stdout.decode('utf-8', 'replace').strip().splitlines()
        if done.returncode != 0 or not lines:
            err = done.stderr.decode('utf-8', 'replace')
            if 'DLL load failed' in err or 'Access is denied' in err or '拒绝访问' in err:
                raise base.Failed('blocked', f'{self.title}载入时被系统或杀毒软件拦下了。')
            raise base.Failed('unknown', f'{self.title}下好了，但在这台电脑上载入不了。')
        try:
            return json.loads(lines[-1])
        except ValueError:
            return []

    def runtime(self):
        """运行库三样模型共用：另拿一把「运行库」的锁，拿到以后再看一次装没装好。两样模型同时第一次准备时，
        后来的那个等前一个装完直接用，不两边同时往同一个半截文件里写。"""
        if ready('runtime', self.root):
            return RUNTIME['version']
        with self.runtime_lock():
            if ready('runtime', self.root):
                return RUNTIME['version']
            return self.install_runtime()

    def runtime_lock(self):
        import contextlib

        @contextlib.contextmanager
        def held():
            if self.program == 'runtime' or os.name != 'nt' and not base.MAC:   # 单独装运行库时，自己那把锁就是这一把
                yield
                return
            if base.MAC:
                import fcntl
            else:
                import msvcrt
            self.root.mkdir(parents=True, exist_ok=True)
            if not RUNTIME_THREADS.acquire(timeout=max(30, self.wait * 10)):   # 同一个进程里的两份也排队
                raise base.Failed('busy', f'另一条命令正在准备{TITLES["runtime"]}，等了一会儿还没好。过一会儿再试。')
            f = open(self.root / '.lock-runtime', 'a+b')
            try:
                end = time.monotonic() + max(30, self.wait * 10)
                while True:
                    try:
                        f.seek(0)
                        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB) if base.MAC else msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        self.check_stop()
                        if time.monotonic() > end:
                            raise base.Failed('busy', f'另一条命令正在准备{TITLES["runtime"]}，等了一会儿还没好。过一会儿再试。') from None
                        time.sleep(0.5)
                yield
            finally:
                f.close()   # 关掉就放开
                RUNTIME_THREADS.release()
        return held()

    def install_runtime(self):
        if base.MAC and not (base.MAC_ARM and sys.version_info[:2] == (3, 13) and int((base.platform.mac_ver()[0] or '0').split('.')[0]) >= 14):
            raise base.Failed('unsupported', MAC_ONLY.replace('{title}', TITLES['runtime']))
        if sys.version_info[:2] != (3, 13) or os.name != 'nt' and not base.MAC:
            raise base.Failed('unknown', f'这一版的{TITLES["runtime"]}只配 Windows 上的 Python 3.13，这台电脑上的不是。')
        wheel = self.get('onnxruntime-directml.whl', RUNTIME['size'], RUNTIME['sha256'], RUNTIME['urls'])
        built = self.staging / 'runtime'
        top = built.resolve()
        with zipfile.ZipFile(wheel) as z:
            for info in z.infolist():
                if not info.filename.startswith('onnxruntime/'):
                    continue
                out = (built / info.filename).resolve()
                if top not in out.parents:
                    raise base.Failed('download', '下载下来的文件和官方公布的对不上，软件没有用它。')
                self.check_stop()
                z.extract(info, base.long(built))
        providers = self.probe(built)
        (built / '许可.txt').write_text(RUNTIME['notice'], encoding='utf-8')
        (built / MARK).write_text(json.dumps(dict(version=RUNTIME['version'], providers=providers, at=time.strftime('%Y-%m-%d %H:%M')), ensure_ascii=False), encoding='utf-8')
        self.place(built, 'runtime')
        base.drop(wheel)
        return RUNTIME['version']

    def model(self):
        spec = MODELS[self.program]
        if not ready('runtime', self.root):
            self.runtime()
        if ready(self.program, self.root):
            return spec['version']
        got = self.get(self.program + '.onnx', spec['size'], spec['sha256'], spec['urls'])
        built = self.staging / self.program
        built.mkdir()
        shutil.copyfile(got, built / 'model.onnx')
        self.probe(self.root / 'runtime', built / 'model.onnx')
        (built / '许可.txt').write_text(spec['notice'], encoding='utf-8')
        (built / MARK).write_text(json.dumps(dict(version=spec['version'], sha256=spec['sha256'], at=time.strftime('%Y-%m-%d %H:%M')), ensure_ascii=False), encoding='utf-8')
        self.place(built, self.program)
        base.drop(got)
        return spec['version']

    matte = separate = erase = model


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    cli = '--cli' in argv
    argv = [a for a in argv if a != '--cli']
    if len(argv) != 1 or argv[0] not in TITLES:
        print(json.dumps(dict(stage='failed', code='unknown', why='要写 matte、separate、erase 或 runtime 之一。'), ensure_ascii=False))
        return 2
    sys.stdout.reconfigure(encoding='utf-8')
    job = Job(argv[0])

    def watch():
        for line in sys.stdin:
            if line.strip() == 'cancel':
                break
        job.stop.set()
    if not cli:
        threading.Thread(target=watch, daemon=True).start()
    try:
        return job.go()
    except KeyboardInterrupt:
        job.stop.set()
        return 1


if __name__ == '__main__':
    sys.exit(main())
