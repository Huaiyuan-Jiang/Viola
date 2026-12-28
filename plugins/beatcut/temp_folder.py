"""成品先在旁边的临时夹里写好，再挪到用户看得到的地方。那个夹用这里的 TempFolder 建，用法和 tempfile.TemporaryDirectory 一样，有两处不同：

- 权限和上一层文件夹一样。在 Windows 上，Python 自带的 TemporaryDirectory 和 mkdtemp 建的夹只有系统、管理员和文件的所有者打得开，
  在里面写的文件挪出来以后还是这样：共享文件夹里的同事打不开成品，用管理员身份开过软件的，自己平常也可能打不开。
- 收尾时删不掉就先留着，不报错。刚结束的程序、杀毒软件还占着里面的文件时，东西已经做好了，不能让整条命令跟着垮。

用到的插件各有这一份，内容一字不差（tests/test_moved_files.py 核对）：插件之间不能互相引用。"""
import os
import shutil
import uuid


class TempFolder:
    def __init__(self, dir, prefix='tmp'):
        self.name = os.path.join(os.path.abspath(dir), prefix + uuid.uuid4().hex[:8])   # 后面 8 个字，和 tempfile 一样：断在半路留下的，有的插件照名字收

    def __enter__(self):
        os.mkdir(self.name)   # 不写权限。写成 0o700 就又是那一套
        return self.name

    def __exit__(self, *_):
        shutil.rmtree(self.name, onerror=_again)


def _again(do, path, why):
    """只读的去掉只读再删一次，还不行就留着。"""
    if isinstance(why[1], PermissionError):
        try:
            os.chmod(path, 0o700)
            do(path)
        except OSError:
            pass
