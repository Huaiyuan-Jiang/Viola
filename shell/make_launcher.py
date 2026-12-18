"""做双击打开软件的入口：用 Windows 自带的 C# 编译器（.NET Framework 4 的 csc.exe）把 launcher/打开.cs 编成 exe。

用法：python -B make_launcher.py [放 exe 的文件夹]（不写就放仓库根目录，也就是 shell 的上一层）
- 编两个名字：「打开小薇.exe」（给用户双击的入口）和「小薇.exe」（旧名字留着，启动测试和习惯旧入口的人还认它）。
  名字里不写版本号（0.1.0）：以后每出一版不用改名，用户桌面上指向它的快捷方式也不会失效；版本号写在 版本.txt 和设置的「关于」里。
  两个是同一份源码编出来的，谁在都能用；exe 不进仓库（.gitignore 排除 *.exe），测试发现没有会自动编。
- exe 按自己所在的位置找 shell 文件夹，不写死任何一台电脑的路径；整个文件夹挪走、换电脑都照样能用。
- 它是图形程序，双击不会多出黑色命令行窗口；起 Electron 时不带「隐藏」的启动信息（见 launcher/打开.cs）。
- 不改系统设置、不装任何东西、不写注册表。编译时不开窗口。
"""
from pathlib import Path
import os
import subprocess
import sys

SHELL = Path(__file__).resolve().parent
SOURCE = SHELL / 'launcher' / '打开.cs'
ICON = SHELL / 'icon' / 'viola.ico'   # 启动器 exe 的图标，也带进程序里给「正在打开」的小窗画（launcher/打开.cs 的 Mark）；没有这个文件就用系统默认图标（图标属于不随仓库发布的形象素材）
# 公开版入口在前；旧名字照编，launch.test.cjs 找的就是它
NAMES = ('打开小薇.exe', '小薇.exe')
NO_WINDOW = 0x08000000


def compiler():
    """The C# compiler that ships with Windows (.NET Framework 4), or None."""
    root = Path(os.environ.get('WINDIR', r'C:\Windows')) / 'Microsoft.NET'
    for sub in ('Framework64', 'Framework'):
        csc = root / sub / 'v4.0.30319' / 'csc.exe'
        if csc.exists(): return csc
    return None


def build(source, out, extra=(), more=()):
    """Compile one C# file into a windowed (no console) exe. Returns the compiler's output."""
    csc = compiler()
    if not csc: raise SystemExit('这台电脑上没找到 Windows 自带的 C# 编译器（.NET Framework 4），做不了 exe。')
    out = Path(out); out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([str(csc), '/nologo', '/target:winexe', '/codepage:65001', '/optimize+', '/r:System.Windows.Forms.dll', '/r:System.Drawing.dll', *(('/win32icon:' + str(ICON), '/resource:' + str(ICON) + ',viola.ico') if ICON.is_file() else ()), *extra,
                        '/out:' + str(out), str(source), *map(str, more)], capture_output=True, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL)   # more: other source files, after the main one (csc names the program after the first)
    text = (r.stdout or b'').decode('utf-8', 'replace') + (r.stderr or b'').decode('utf-8', 'replace')
    if r.returncode != 0 or not out.exists(): raise SystemExit('编译失败：\n' + text)
    return text


def make(folder=None, app_dir=''):
    """Compile both launcher names into folder (repo root by default). Returns the path of the first name (the one users double-click).
    app_dir：发布包里软件文件夹的名字（程序文件-版本-提交号），编进启动器，它只认这一个；不给就照旧认「程序文件」。"""
    folder = Path(folder).resolve() if folder else SHELL.parent
    extra, made = (), None
    if app_dir:
        if not all(c.isalnum() or c in '-._' for c in app_dir.replace('程序文件', '')):
            raise SystemExit(f'软件文件夹的名字只能有字母、数字和 - . _：{app_dir}')
        import tempfile
        made = Path(tempfile.mkdtemp(prefix='launcher_')) / 'build.cs'
        made.write_text('static class Build { public const string AppDir = "' + app_dir + '"; }\n', encoding='utf-8')
        extra = ('/define:RELEASE_BUILD',)
    outs = []
    try:
        for name in NAMES:
            out = folder / name
            build(SOURCE, out, extra, (made,) if made else ())
            outs.append(out)
    finally:
        if made:
            made.unlink(missing_ok=True)
            made.parent.rmdir()
    return outs[0]


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='backslashreplace')   # the launcher's name is Chinese: a pipe on an English Windows is cp1252 (make_release reads it as UTF-8)
    args = [a for a in sys.argv[1:] if not a.startswith('--app-dir=')]
    app_dir = next((a.split('=', 1)[1] for a in sys.argv[1:] if a.startswith('--app-dir=')), '')
    print(make(args[0] if args else None, app_dir))
