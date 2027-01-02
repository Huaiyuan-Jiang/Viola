"""成员用到、软件不随包带的程序、模型和提示词 skill：照 shell/installables.json 的登记装好。一样东西起一个这样的进程：

    python -B -m shell.get_install <编号> [--cli]

标准输出一行一个 JSON，和 shell/onboard_install.py 一样：{"stage": "download", "received", "total"}、{"stage": "install"}、
{"stage": "wait"}（别处正在装同一样，在等它）、{"stage": "done", "version"}、{"stage": "failed", "code", "why"}。
code 是 offline、download、mismatch（和官方公布的对不上）、disk、blocked、cancelled、unknown。

- 登记的每个文件只从登记的地址下（只登记官方来源，个别许可允许的在小薇自己的发布页有一份），断了接着下，进程重开也接着下（半截放 <代装程序>/.get/<编号>）；
  大小和 SHA256 对上才用；轮子（.whl）只取 take 列的几个文件，.tar.bz2、.tar.gz、.zip 解进 unpack 写的文件夹（去掉最外面一层，skip 列的不解），
  别的文件按 place 放好（可以带子文件夹，比如 references/a.md）。写了 instead 的，原来那个下不到或对不上就改下 instead 列的
  （同样内容的另一处来源，可以一层接一层），核对一样严。先装进那里的 staging-*，全部核对、试运行（probe）通过才换名到 <代装程序>/<编号>，许可写进 许可.txt。
- 软件里早有的几个安装器（转写、抠像、人声分离、消除笔、ffmpeg）不归这里：它们各自的命令自己会准备。
- ready 和 status 给别处看装好没有，不联网、不起进程。
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import uuid
import zipfile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from shell import onboard_install as base  # noqa: E402
from shell.onboard_programs import programs_dir, HIDE  # noqa: E402

LIST = Path(__file__).with_name('installables.json')
MARK = '版本.json'
LINE_UP = 2 * 3600   # 别处正在装同一样时最多等这么久（秒）


def items(path=None):
    """{编号: 登记的那一项}。读不出就是空的（软件本身坏了，get 会照实说）。"""
    try:
        data = json.loads(Path(path or LIST).read_text(encoding='utf-8'))
        got = data.get('items') if isinstance(data, dict) else None
        return {k: v for k, v in (got or {}).items() if isinstance(v, dict) and v.get('title') and v.get('kind') == 'files'}
    except (OSError, ValueError):
        return {}


def ready(name, root=None, spec=None, env=None):
    """装好了没有：ready 列的文件都在代装程序文件夹里，或者 on_path 列的命令都能在 PATH 上找到。"""
    spec = spec or items().get(name)
    if not spec:
        return False
    top = Path(root) if root else programs_dir(env)
    if spec.get('ready') and all((top / f).is_file() for f in spec['ready']):
        return True
    path = (env or os.environ).get('PATH')
    return bool(spec.get('on_path')) and all(shutil.which(c, path=path) for c in spec['on_path'])


def status(root=None, env=None):
    return {k: dict(title=v['title'], ready=ready(k, root, v, env), mb=v.get('mb')) for k, v in items().items()}


class Job(base.Job):
    """照 onboard_install.Job 的下载、核对、换名装。"""

    def __init__(self, program, spec, out=None, root=None, wait=None):   # noqa: D107  不调父类：父类按它自己的程序表查名字和空间
        self.program, self.spec, self.title = program, spec, spec['title']
        self.out = out or sys.stdout
        self.root = Path(root) if root else programs_dir()
        self.stop = threading.Event()
        self.staging, self.child, self.lock = None, None, None
        self.received, self.total, self.last = 0, 0, 0.0
        self.made_node = False
        self.wait = wait or 30
        self.shipped = None

    def need_mb(self):
        def most(files):   # 每一样按它和它的备用里最大的算
            return sum(max(f['size'], most(f.get('instead') or ())) for f in files)
        return int(most(self.spec['files']) * 2.5 // (1024 * 1024)) + 20   # 下载的加解开的，留点余量

    def no_space(self):
        drive = (Path(self.root).drive or str(self.root)).rstrip(':')
        return f'{drive} 盘空间不够，装{self.title}要大约 {self.need_mb()} 兆。'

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
        """临时文件夹放在自己这一样的 .get/<编号>/ 里，只收拾自己上次留下的。不放 .staging 和 .partial：onboard_install 会把那两处整个清掉。"""
        (self.root / '.staging').mkdir(parents=True, exist_ok=True)   # 重装时父类的 place 把旧的一份挪到这里
        for old in self.partial().glob('staging-*'):
            base.remove(old)
        self.staging = self.partial() / f'staging-{uuid.uuid4().hex[:8]}'
        self.staging.mkdir()

    def partial(self):
        """自己这一样的半截文件夹：按编号分开，两样东西里有同名文件（比如都叫 SKILL.md）也不互相盖。"""
        folder = self.root / '.get' / self.program
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def only_one(self):
        """同一样同一时刻只装一份（进程没了锁就放开）。锁被占着回 False；文件夹写不进去是另一回事，照原样抛出去。"""
        self.lock = open(self.partial() / '.lock', 'a+b')
        try:
            if os.name == 'nt':
                import msvcrt
                self.lock.seek(0)
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.free()
            return False

    def turn(self):
        """轮到自己才往下走：别处（另一个项目）正在装同一样就等它。回 True 表示等过。它没装成，自己接着它下到的地方下，用户看得到真的原因。"""
        end, waited = time.monotonic() + LINE_UP, False
        while not self.only_one():
            if not waited:
                self.say(stage='wait')
            waited = True
            self.check_stop()
            if time.monotonic() > end:
                raise base.Failed('unknown', f'别的项目也在装{self.title}，等了很久还没装完。')
            time.sleep(1)
        return waited

    def get(self, f):
        """下一个文件到自己的半截文件夹（断了接着下，进程重开也接着下），核对大小和 SHA256，回它的路径。"""
        dest = self.partial() / f['name']
        if dest.is_file() and dest.stat().st_size == f['size'] and self.digest(dest, 'sha256').hexdigest() == f['sha256']:
            self.received += f['size']
            self.progress(force=True)
            return dest
        self.fetch(f['urls'], dest, size=f['size'], resume=True)
        try:
            self.verify(dest, sha256=f['sha256'])
        except base.Failed:   # 父类把对不上的删了：和「没下全」不是一回事，不能说已下部分会保留
            raise base.Failed('mismatch') from None
        return dest

    def get_or_instead(self, f):
        """[(登记的那一项, 路径)]。下不到或对不上，而登记了 instead，就改下那几个，每个照样核对；那几个也不行，报原来那个的原因。"""
        before = self.received
        try:
            return [(f, self.get(f))]
        except base.Failed as first:
            if not f.get('instead') or first.code not in ('mismatch', 'download') or self.stop.is_set():
                raise
            self.received = before
            self.total += sum(g['size'] for g in f['instead']) - f['size']
            try:
                return [pair for g in f['instead'] for pair in self.get_or_instead(g)]
            except base.Failed as second:
                raise (first if second.code in ('mismatch', 'download') else second) from None

    def files(self):
        self.total = sum(f['size'] for f in self.spec['files'])
        got = [pair for f in self.spec['files'] for pair in self.get_or_instead(f)]
        self.say(stage='install')
        built = self.staging / self.program
        built.mkdir()
        for f, path in got:
            self.check_stop()
            if f.get('take'):
                take(path, f['take'], built)
            elif f.get('unpack'):
                unpack(path, built / f['unpack'], f.get('skip') or (), self.stop)
            else:
                dest = inside(built.resolve(), f.get('place') or f['name'])   # place 可以带子文件夹（提示词 skill 的 references/ 这类）
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
        if not all(r.startswith(self.program + '/') and (built / r[len(self.program) + 1:]).is_file() for r in self.spec.get('ready') or ()):
            raise base.Failed('mismatch')   # 登记的文件解出来不全：包和登记的不是同一份
        version = self.try_probe(built)
        (built / '许可.txt').write_text(self.spec.get('notice') or self.spec.get('license') or '', encoding='utf-8')
        (built / MARK).write_text(json.dumps(dict(version=version, files={f['name']: f['sha256'] for f, _ in got},
                                                   at=time.strftime('%Y-%m-%d %H:%M')), ensure_ascii=False), encoding='utf-8')
        self.place(built, self.program)
        for _, path in got:
            base.drop(path)
        return version

    def try_probe(self, built):
        """登记了 probe 的试运行一次（不弹窗口），跑不起来就不算装好；回它说的版本，没有 probe 回文件名。"""
        probe = self.spec.get('probe')
        if not probe:
            return ', '.join(f['name'] for f in self.spec['files'])
        try:
            first = sys.executable if probe[0] == '{python}' else str(built / probe[0])   # {python}：纯 Python 的程序（.pyz）用软件自己的 Python 跑
            done = subprocess.run([first, *probe[1:]], capture_output=True, timeout=120, creationflags=HIDE, stdin=subprocess.DEVNULL, cwd=str(built))
        except (OSError, subprocess.TimeoutExpired) as error:
            if base.blocked_error(error):
                raise base.Failed('blocked', f'{self.title}试运行时被系统或杀毒软件拦下了。') from None
            raise base.Failed('unknown', f'{self.title}下好了，但在这台电脑上起不来。') from None
        if done.returncode != 0:
            raise base.Failed('unknown', f'{self.title}下好了，但在这台电脑上起不来。')
        return (done.stdout.decode('utf-8', 'replace').strip().splitlines() or [''])[0][:80]

    def go(self):
        try:
            self.turn()
            if ready(self.program, self.root, self.spec):   # 别的项目刚装好（等过没等过都看一眼），不用再装，也不把好的那份换掉
                self.say(stage='done', version='')
                return 0
            self.say(stage='download', received=0, total=None)
            self.room()
            self.begin()
            version = self.files()
            self.say(stage='done', version=version)
            return 0
        except base.Cancelled:
            self.say(stage='failed', code='cancelled', why='')
            return 1
        except base.Failed as e:
            self.say(stage='failed', code='cancelled' if self.stop.is_set() else e.code, why='' if self.stop.is_set() else e.why)
            return 1
        except OSError as e:
            code = 'disk' if base.disk_full(e) else 'blocked' if base.blocked_error(e) else 'unknown'
            self.say(stage='failed', code=code, why=self.no_space() if code == 'disk' else '')
            return 1
        except Exception:   # noqa: BLE001  别的都算原因不明；不把程序原文交给用户
            self.say(stage='failed', code='unknown', why='')
            return 1
        finally:
            self.clean()


def inside(top, name):
    out = (top / name).resolve()
    if out != top and top not in out.parents:
        raise base.Failed('mismatch')
    return out


def take(wheel, wanted, built):
    """从轮子（zip）里只取 wanted 写的几个文件：{放成的名字: 轮子里的路径}。"""
    top = built.resolve()
    with zipfile.ZipFile(wheel) as z:
        names = set(z.namelist())
        for put, inner in wanted.items():
            if inner not in names:
                raise base.Failed('mismatch')
            out = inside(top, put)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(inner))


def unpack(archive, dest, skip, stop):
    """解开压缩包到 dest，去掉最外面那一层文件夹；skip 开头的不解。每一项都要落在 dest 里，链接、设备文件一律不收。"""
    dest.mkdir(parents=True, exist_ok=True)
    top = dest.resolve()
    if str(archive).endswith('.zip'):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                rel = info.filename.split('/', 1)[1] if '/' in info.filename else ''
                if stop.is_set():
                    raise base.Cancelled()
                if not rel or info.is_dir() or any(rel.startswith(s) for s in skip):
                    continue
                out = inside(top, rel)
                out.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as a, open(out, 'wb') as b:
                    shutil.copyfileobj(a, b)
        return
    with tarfile.open(archive, 'r:*') as t:
        for m in t:
            if stop.is_set():
                raise base.Cancelled()
            rel = m.name.split('/', 1)[1] if '/' in m.name else ''
            if not rel or m.isdir() or any(rel.startswith(s) for s in skip):
                continue
            if not m.isfile():
                raise base.Failed('mismatch')
            out = inside(top, rel)
            out.parent.mkdir(parents=True, exist_ok=True)
            with t.extractfile(m) as a, open(out, 'wb') as b:
                shutil.copyfileobj(a, b)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    cli = '--cli' in argv
    argv = [a for a in argv if a != '--cli']
    known = items()
    sys.stdout.reconfigure(encoding='utf-8')
    if len(argv) != 1 or argv[0] not in known:
        print(json.dumps(dict(stage='failed', code='unknown', why='登记里没有这一样：' + '、'.join(known)), ensure_ascii=False))
        return 2
    spec = known[argv[0]]
    try:
        from shell.process_support import contain_process
        contain_process()
    except Exception:   # noqa: BLE001
        pass
    job = Job(argv[0], spec)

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
