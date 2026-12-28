"""发布包自带的 Python：启动器一律用包里这一份，用户装没装过 Python 都一样，不用自己装、不用碰 PATH。
只有用户设了 CREATOR_PYTHON（只认那一份）、从源码跑（没有这一份）、或者这一份起不来而用户点了「先用我自己的」时，才用用户电脑上的，要 3.11 或以上。

    python -B tools/python_runtime.py 放到哪个文件夹 [--cache 下载缓存文件夹]

做的事（发布脚本打包时调 build()，放在发布包的 runtime/python）：
1. python.org 的 Windows 嵌入版 3.13（固定版本，SHA256 写死；国内先从 npmmirror 的 python.org 镜像下，不通再从 python.org）。
2. 标准库从 python313.zip 解到 Lib/，删掉 python313.zip 和 python313._pth。这样它和普通装好的 Python 一样：
   脚本所在的文件夹、当前文件夹照常进 sys.path（插件、干活的 AI 敲的 python {kit}/tool.py 都要），
   又因为找得到 Lib/os.pyc，不去读注册表里别的 3.13 的 Lib（不留 ._pth 时嵌入版会去读）。
3. 放进 pip（AI 缺库时能 python -m pip install 装进这一份自己的 site-packages）和 pypdf（读 PDF 的插件要用），都是 PyPI 上的 wheel，SHA256 写死，
   国内先从阿里云的 PyPI 镜像下。pip 的设置文件（这一份 Python 自己的 pip.ini）默认用阿里云镜像。
4. 放进插件要用的几样库：Pillow（画字幕、图形动画、封面）、numpy、OpenCV 无界面版（量字幕底下的亮度、漫画分格）、python-docx 和 lxml
   （交付的 Word）、openpyxl（交付的表格）、reportlab（交付的 PDF 对照）和它们要的几个小库。原来没带：新电脑上没有这些库，成员一画字幕、
   一做图形动画就报「没装 Pillow」，要么停下来叫用户装，要么自己 pip 装（国外网络慢、公司网络不通时装不上）。带上以后约多 64 MB 下载。
5. ReportLab 轮子自带的 16 个 Type1 字体查不到能再分发，轮子照原样按 SHA256 核对，解开后删掉（包里出现就算问题）。
许可：Python 是 PSF License，pip 是 MIT，pypdf 是 BSD-3-Clause；第 4 条那几样是 MIT、BSD、Apache 2.0、HPND 这类允许随软件再分发的许可，
许可文本都在各自的 .dist-info 里，随包放在 runtime/python 里（见 第三方许可.md）。
"""
import argparse
import hashlib
import io
import os
from pathlib import Path, PureWindowsPath
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile

import release_check

VERSION = '3.13.17'
EMBED = dict(name=f'python-{VERSION}-embed-amd64.zip', size=11441267, sha256='9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38',
             urls=(f'https://registry.npmmirror.com/-/binary/python/{VERSION}/python-{VERSION}-embed-amd64.zip',
                   f'https://www.python.org/ftp/python/{VERSION}/python-{VERSION}-embed-amd64.zip'))
PYPI = ('https://mirrors.aliyun.com/pypi/packages/', 'https://mirrors.cloud.tencent.com/pypi/packages/', 'https://pypi.tuna.tsinghua.edu.cn/packages/',
        'https://files.pythonhosted.org/packages/')
WHEELS = (   # (文件名, PyPI 上的路径, SHA256, 许可文件在 wheel 里的位置)
    ('pip-26.3-py3-none-any.whl', '07/25/ee8c38ae72d66b844ce8eb9711ba905dba21ca1a8a0c960057c41cd23337/pip-26.3-py3-none-any.whl',
     'f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13'),
    ('pypdf-7.3.1-py3-none-any.whl', '0c/27/855f823c6d03844599493065fe6128070150f623bd009eb1cb6c5aa9f7b3/pypdf-7.3.1-py3-none-any.whl',
     '2068a8b29c28e498eb1c1fe531c53ef8f9be323252cb42fb9b3d1d3190ea91c3'),
    # 插件要的库，版本和 SHA256 取自 PyPI 并逐个核对过，都是 cp313 win_amd64 或纯 Python 的轮子
    ('pillow-13.0.0-cp313-cp313-win_amd64.whl', 'd7/ed/1b16fb66a37e1b9e41370b93b2c614c7da761a5b2a41dc333f7af4639962/pillow-13.0.0-cp313-cp313-win_amd64.whl',
     '9dda0788a9932776a75d8bcc020076edc308ce2508b51f6739a45e3158b3fc42'),
    ('numpy-2.5.4-cp313-cp313-win_amd64.whl', '90/8c/140a40398a66b4471211be1affdb6ed24c486d581bd28d07b7f2fcb69540/numpy-2.5.4-cp313-cp313-win_amd64.whl',
     '8b4d2fd2d34e5f8c9235ee787de5631a37a28402b15cb80814df973d2be54129'),
    ('opencv_python_headless-4.13.0.90-cp37-abi3-win_amd64.whl',
     'a0/09/0a4d832448dccd03b2b1bdee70b9fc2e02c147cc7e06975e9cd729569d90/opencv_python_headless-4.13.0.90-cp37-abi3-win_amd64.whl',
     '0e0c8c9f620802fddc4fa7f471a1d263c7b0dca16cd9e7e2f996bb8bd2128c0c'),
    ('lxml-6.0.2-cp313-cp313-win_amd64.whl', 'fe/0a/4643ccc6bb8b143e9f9640aa54e38255f9d3b45feb2cbe7ae2ca47e8782e/lxml-6.0.2-cp313-cp313-win_amd64.whl',
     'b30d46379644fbfc3ab81f8f82ae4de55179414651f110a1514f0b1f8f6cb2d7'),
    ('typing_extensions-4.15.0-py3-none-any.whl', '18/67/36e9267722cc04a6b9f15c7f3441c2363321a3ea07da7ae0c0707beb2a9c/typing_extensions-4.15.0-py3-none-any.whl',
     'f0fa19c6845758ab08074a0cfa8b7aecb71c999ca73d62883bc25cc018c4e548'),
    ('python_docx-1.2.0-py3-none-any.whl', 'd0/00/1e03a4989fa5795da308cd774f05b704ace555a70f9bf9d3be057b680bcf/python_docx-1.2.0-py3-none-any.whl',
     '3fd478f3250fbbbfd3b94fe1e985955737c145627498896a8a6bf81f4baf66c7'),
    ('et_xmlfile-2.0.0-py3-none-any.whl', 'c1/8b/5fe2cc11fee489817272089c4203e679c63b570a5aaeb18d852ae3cbba6a/et_xmlfile-2.0.0-py3-none-any.whl',
     '7a91720bc756843502c3b7504c77b8fe44217c85c537d85037f0f536151b2caa'),
    ('openpyxl-3.1.5-py2.py3-none-any.whl', 'c0/da/977ded879c29cbd04de313843e76868e6e13408a94ed6b987245dc7c8506/openpyxl-3.1.5-py2.py3-none-any.whl',
     '5282c12b107bffeef825f4617dc029afaf41d0ea60823bbb665ef3079dc79de2'),
    ('charset_normalizer-3.4.2-py3-none-any.whl', '20/94/c5790835a017658cbfabd07f3bfb549140c3ac458cfc196323996b10095a/charset_normalizer-3.4.2-py3-none-any.whl',
     '7f56930ab0abd1c45cd15be65cc741c28b1c9a34876ce8c17a2fa107810c0af0'),
    ('reportlab-5.0.0-py3-none-any.whl', 'a3/07/70085c17a369605f15e301d10ab902115019b1126c7253d964afc230c7d6/reportlab-5.0.0-py3-none-any.whl',
     '9d5a3affa84919e1111ede580031266a570e93b1ce388219621347965ff1d93c'),
)
PIP_INI = """[global]
index-url = https://mirrors.aliyun.com/pypi/simple/
extra-index-url = https://mirrors.cloud.tencent.com/pypi/simple/ https://pypi.org/simple/
timeout = 20
retries = 2
disable-pip-version-check = true
"""# 一个源回 403 或连不上，pip 记一句接着看下一个
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'


class Stop(Exception):
    pass


def fetch(urls, sha256, cache=None, name=None):
    """先看缓存，再按顺序从各个地址下；每份都按写死的 SHA256 核对，对不上的不用。回字节。"""
    if cache and name and (Path(cache) / name).is_file():
        data = (Path(cache) / name).read_bytes()
        if hashlib.sha256(data).hexdigest() == sha256:
            return data
    last = None
    for url in urls:
        for attempt in range(4):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=60) as r:
                    data = r.read()
            except (OSError, urllib.error.URLError) as e:
                last = e
                time.sleep(1 + attempt)
                continue
            if hashlib.sha256(data).hexdigest() != sha256:
                last = Stop(f'{url} 下下来的和写死的 SHA256 对不上')
                break
            if cache and name:
                Path(cache).mkdir(parents=True, exist_ok=True)
                (Path(cache) / name).write_bytes(data)
            return data
    raise Stop(f'{name or urls[0]} 没下到：{last}')


def unpack(z, into, what):
    """Unpack every entry of the zip into `into`, after looking at each name: none may start at a drive or a root, climb out with ..,
    or land outside `into` once joined (the downloads are pinned by SHA256, this keeps a bad pin from writing elsewhere)."""
    top = Path(into).resolve()
    for item in z.namelist():
        name = PureWindowsPath(item)
        if name.drive or name.root or '..' in name.parts or not (top / item).resolve().is_relative_to(top):
            raise Stop(f'{what} 里有往外写的路径，不用。')
    z.extractall(into)


def build(dest, cache=None):
    """在 dest 做好一份能直接用的 Python。dest 必须还不存在。回 python.exe 的路径。"""
    dest = Path(dest)
    if dest.exists():
        raise Stop(f'{dest} 已经有了，不盖。')
    dest.mkdir(parents=True)
    try:
        embed = fetch(EMBED['urls'], EMBED['sha256'], cache, EMBED['name'])
        with zipfile.ZipFile(io.BytesIO(embed)) as z:
            unpack(z, dest, EMBED['name'])
        stdlib = dest / 'python313.zip'
        with zipfile.ZipFile(stdlib) as z:
            unpack(z, dest / 'Lib', stdlib.name)
        stdlib.unlink()
        (dest / 'python313._pth').unlink()
        shutil.copyfile(dest / 'python.exe', dest / 'python3.exe')   # a member typing python3 got the Microsoft Store stub in WindowsApps
        site = dest / 'Lib' / 'site-packages'
        site.mkdir(exist_ok=True)   # 标准库包里带着一个空的 site-packages
        for name, path, sha in WHEELS:
            wheel = fetch([base + path for base in PYPI], sha, cache, name)
            with zipfile.ZipFile(io.BytesIO(wheel)) as z:
                unpack(z, site, name)
        (dest / 'pip.ini').write_text(PIP_INI, encoding='utf-8')
        drop_unshipped(dest)
        check(dest)
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return dest / 'python.exe'


def drop_unshipped(dest):
    """删掉做好的这一份里不随包的文件（列表里的路径相对发布包，这里换成相对 dest）。"""
    for rel, path in release_check.walk(Path(dest) / 'Lib/site-packages'):
        if release_check.runtime_extra(f'{release_check.RUNTIME}/Lib/site-packages/{rel}'):
            path.unlink()
    for rel in release_check.UNSHIPPED:
        (Path(dest) / rel[len(release_check.RUNTIME) + 1:]).unlink(missing_ok=True)


def check(dest):
    """做好的这一份真跑一次：版本对、标准库和 pip、pypdf、插件要的库都导得进来、不读注册表里别的 Python、脚本所在文件夹进 sys.path。不写 .pyc。"""
    probe = ("import sys, ssl, sqlite3, ctypes, tomllib, zipfile, pip, pypdf, numpy, cv2, docx, openpyxl, reportlab.pdfgen.canvas; "
             "from PIL import Image, ImageDraw, ImageFont; p = [x.lower() for x in sys.path]; "
             "assert sys.version_info[:3] == (%s), sys.version; "
             "assert all(x.startswith(sys.prefix.lower()) or x in ('', '.') or 'appdata' in x for x in p), sys.path; ") % VERSION.replace('.', ', ')
    probe += """
import tempfile, pathlib, numpy.testing
numpy.testing.assert_array_equal(numpy.arange(3) + 1, [1, 2, 3])
xml = pathlib.Path(cv2.data.haarcascades) / 'haarcascade_frontalface_default.xml'
store = cv2.FileStorage(xml.read_text(encoding='utf-8'), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
face = cv2.CascadeClassifier()
assert face.read(store.getFirstTopLevelNode()) and not face.empty()
store.release()
face.detectMultiScale(numpy.zeros((64, 64), numpy.uint8))
with tempfile.TemporaryDirectory() as tmp:
    path = str(pathlib.Path(tmp) / '视频读取.avi')
    out = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*'MJPG'), 5, (64, 64))
    assert out.isOpened()
    out.write(numpy.zeros((64, 64, 3), numpy.uint8))
    out.release()
    video = cv2.VideoCapture(path)
    ok, frame = video.read()
    video.release()
    assert ok and frame.shape == (64, 64, 3)
print('ok')
"""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('PYTHON')}
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    done = subprocess.run([str(Path(dest) / 'python.exe'), '-B', '-c', probe], capture_output=True, stdin=subprocess.DEVNULL, env=env,
                          creationflags=HIDE, timeout=120)
    if done.returncode != 0 or b'ok' not in done.stdout:
        raise Stop('做好的 Python 试跑没过：' + (done.stdout + done.stderr).decode('utf-8', 'replace')[-800:])
    three = subprocess.run([str(Path(dest) / 'python3.exe'), '-B', '-c', "import sys; print('ok', sys.prefix)"], capture_output=True, stdin=subprocess.DEVNULL,
                           env=dict(env, PYTHONIOENCODING='utf-8'), creationflags=HIDE, timeout=60)   # the package's folders have Chinese names: printed in UTF-8 whatever this Windows' code page (英文系统上原来打不出包)
    if three.returncode != 0 or not three.stdout.decode('utf-8', 'replace').startswith('ok ' + str(Path(dest).resolve())[:2]):
        raise Stop('做好的 python3.exe 试跑没过：' + (three.stdout + three.stderr).decode('utf-8', 'replace')[-400:])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('dest')
    parser.add_argument('--cache')
    args = parser.parse_args()
    try:
        print(build(args.dest, args.cache))
    except Stop as e:
        print(f'没做成：{e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
