"""拼出苹果版：苹果芯片和 Intel 各打一份。两种出法：

    python3 -B tools/make_release_mac.py --arch arm64 --stage 输出文件夹        在苹果机器上直接摆成 输出文件夹/小薇.app（tools/mac/build.sh 调它，之后签名、做 dmg）
    python -B tools/make_release_mac.py --arch arm64 --out 输出文件夹           在哪台机器上都行，拼成压缩包（没有整体签名，只用来自己看结构）
    可加 --commit 提交号（默认 HEAD）或 --tree（用当前检出的文件，不看提交历史）、--cache 下载缓存文件夹、
        --terms 词表 或 --no-terms（不按词表查）、--seq 第几个更新（版本号写成 0.1.N，和 Windows 包一样）
    python3 -B tools/make_release_mac.py --check 小薇.app                       只查一个做好的包能不能发给别人（签完名再查一遍用它，也认上面第二种压缩包）

做的事：
1. Electron 官方发布的 Mac 版（版本和 shell/package.json 一样，SHA256 写死）原样搬进来，Electron.app 改名 小薇.app，
   只改 Info.plist（名字、标识、版本号、图标、问用户要权限时说的话），图标放进 Contents/Resources。里面的程序名不改：Electron 按它找自己的几个帮手程序。
2. 源码（和 Windows 包一样去掉 发布不带.txt 列的）放进 Contents/Resources/app，再放一个 package.json 指到 shell/mac-boot.cjs
   （名字和 shell/package.json 一样，窗口自己的数据位置不变）。更新源.json 换成空的：苹果版不自动更新，不能去下 Windows 的更新。
3. 自带的 Python：python-build-standalone 项目发布的 Mac 版可搬动运行时（python.org 的 Mac 版是要装进系统目录的安装包，搬不进 .app），
   放在 Contents/Resources/app/runtime/python，带 pip；插件要的几样库放 PyPI 上的 Mac 版 wheel（版本和 Windows 包一样，SHA256 写死）。
   pip 的设置照 Windows 包（阿里云镜像优先），多一条：.app 里不能写东西（签名会坏），pip 装的库放到用户目录（见 SITECUSTOMIZE）。
4. ffmpeg、ffprobe：jellyfin-ffmpeg 项目发布的 Mac 版（GPL，没有编进不许再分发的库），放在 runtime/bin，许可和源码地址在 runtime/bin/licenses。
   停顿检测模型和 Windows 包一样放在 runtime/downloads。
5. 源码里有没有不该带的文件先查一遍，拼好以后用 tools/macho_check.py 查每个程序文件：
   芯片对不对、签名逐页核得上、动态库没有写死开发机路径、最低要哪个 macOS。
6. 查能不能发给别人（audit）：有没有不许再分发的 ffmpeg，带进来的动态库、字体、模型是不是都登记在 第三方许可.md 里，许可原文齐不齐，
   有没有打包机器上的路径和密钥。查到一样就停，不出包。

下载只从各项目的官方发布地址，按写死的 SHA256 核对；输出文件夹所在的盘剩余不到 3 GB 不做。不上传、不发布。
"""
import argparse
import fnmatch
import hashlib
import io
import json
import os
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import release_check   # noqa: E402
except ModuleNotFoundError:   # 这个检出里没有它：用 tools/mac/pack_rules.py 那几条，python_runtime 也认
    sys.path.insert(0, str(Path(__file__).resolve().parent / 'mac'))
    import pack_rules as release_check   # noqa: E402
    sys.modules['release_check'] = release_check
import macho_check     # noqa: E402
import python_runtime  # noqa: E402
import release_tree    # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
VERSION = json.loads((ROOT / 'shell' / 'package.json').read_text(encoding='utf-8'))['version']   # 版本号只写在那一处
NAME = '小薇'
APP = f'{NAME}.app'
BUNDLE_ID = 'com.xiaowei.desktop'   # 定了就别再改：系统按它记「允许用麦克风」这类选择，换了要重新问一遍
MAIN = 'shell/mac-boot.cjs'
SOURCES, NO_SOURCES = '更新源.json', b'{\n "sources": []\n}\n'   # 仓库里那份写的是 Windows 的更新地址，苹果版带空的
ICON = 'shell/icon/viola.icns'
FLOOR_GB = 3
WINDOWS = os.name == 'nt'
DEFAULT_CACHE = os.environ.get('CREATOR_MAC_CACHE') or str(Path.home() / 'xiaowei-mac-cache')
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
GH = 'https://github.com/'
PYPI = python_runtime.PYPI if WINDOWS else (python_runtime.PYPI[-1], *python_runtime.PYPI[:-1])   # 自动任务的苹果机器在国外，先问官方

ELECTRON_VERSION = '44.10.0'
ELECTRON = {arch: (f'electron-v{ELECTRON_VERSION}-darwin-{arch}.zip', sha) for arch, sha in (   # Electron 官方发布页 SHASUMS256.txt 里的值
    ('arm64', '8e9f6041d3aa62229332b033d0390fd213a9b10cd078163f3f5fe988ee91baf7'),
    ('x64', '0d52465c24865981a9a68621c7068f124ef9f2a4caf5119afde62b04fffea66d'))}
PYTHON_RELEASE, PYTHON_VERSION = '20261208', '3.13.18'   # Windows 包是 python.org 的 3.13.17；standalone 这一期起是 3.13.18，同一个小版本
PYTHON = {arch: (f'cpython-{PYTHON_VERSION}+{PYTHON_RELEASE}-{chip}-apple-darwin-install_only.tar.gz', sha) for arch, chip, sha in (   # python-build-standalone 发布页 SHA256SUMS 里的值
    ('arm64', 'aarch64', 'fedfd1f2c307105634469cb1985812d54a23341b9a12d363f8877174b0e8cd92'),
    ('x64', 'x86_64', 'd9d4fddea493d03df960400330dd1df8525b0e6c951ad2adf1b3e9dcaeb63bf7'))}
SITE = 'runtime/python/lib/python3.13/site-packages'
PYTHON_NOTES = 'licenses/python-苹果版附带库许可.txt'   # 这一种包里只有 CPython 自己的许可，OpenSSL、SQLite 这些编进去的库要另外带上
# ffmpeg：jellyfin-ffmpeg 项目 v8.1.3-2 的 Mac 版。编译时带 --enable-nonfree 的不许再分发，换版本时先看这一项。
# 这一份：--enable-gpl --enable-version3，没有 nonfree 也没有 fdk-aac；静态，只连系统自带的库，要 macOS 12；libx264、libx265、libass、drawtext、zscale、
# opus、mp3lame、VideoToolbox 都有；没有 rubberband（变声里「只改音高」会改用另一种做法并说明，见 plugins/audiofix/voicefx.py）。SHA256 是发布页写的，下载后算过一样
FFMPEG_VERSION = '8.1.3-2'
FFMPEG_BASE = f'{GH}jellyfin/jellyfin-ffmpeg/releases/download/v{FFMPEG_VERSION}/'
FFMPEG = {
    'arm64': (f'jellyfin-ffmpeg_{FFMPEG_VERSION}_portable_macarm64-gpl.tar.xz', 'd898cc819e7c4e9219d6410ddbdaada0838f14bec6ff89e283639915394cb43f'),
    'x64': (f'jellyfin-ffmpeg_{FFMPEG_VERSION}_portable_mac64-gpl.tar.xz', 'd394180f1155f84857544a48a99869f5741ccc50c5a1f73d2797429a2b326448'),
}
FFMPEG_NOTES = ('licenses/GPL-3.0.txt', 'licenses/ffmpeg-苹果版说明.txt')   # 和程序放在一起，用户在同一个文件夹里看得到
# 停顿检测模型：和 Windows 包一样随包带（shell/onboard_install.py 的 ASR 里写着同一个地址和 SHA256）
VAD = ('silero_vad.onnx', '9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6', f'{GH}k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx')
# 插件要的几样库的 Mac 版 wheel（版本和 tools/python_runtime.py 的 Windows 版一样，路径和 SHA256 取自 PyPI）。
# numpy 取 macOS 11 / 10.13 起的那份，不取要 macOS 14 的；OpenCV 的 Intel 版 PyPI 上只有要 macOS 14 的。
MAC_WHEELS = {
    'arm64': (
        ('pillow-13.0.0-cp313-cp313-macosx_11_0_arm64.whl', '98/c8/ccede3dcc4f274b80fb49199eed1ef34ba05566c8b71976b9d1f111da2e3/pillow-13.0.0-cp313-cp313-macosx_11_0_arm64.whl',
         'f11a3c1358bb3c68012a7b1f41b223c3db9f7bfde90b481df028cfe1c3363313'),
        ('numpy-2.5.4-cp313-cp313-macosx_11_0_arm64.whl', '83/8c/b0ea9477fb1f0d4484bbc5cba21678cc9969704d8d7f3f158d1db35f8e14/numpy-2.5.4-cp313-cp313-macosx_11_0_arm64.whl',
         '7415db95818b39ec475a5eea54d9e3b6bc83e3912158e46da3438cdce399804d'),
        ('opencv_python_headless-4.13.0.90-cp37-abi3-macosx_13_0_arm64.whl',
         'ed/76/38c4cbb5ccfce7aaf36fd9be9fc74a15c85a48ef90bfaca2049b486e10c5/opencv_python_headless-4.13.0.90-cp37-abi3-macosx_13_0_arm64.whl',
         '12a28674f215542c9bf93338de1b5bffd76996d32da9acb9e739fdb9c8bbd738'),
        ('lxml-6.0.2-cp313-cp313-macosx_10_13_universal2.whl', '53/fd/4e8f0540608977aea078bf6d79f128e0e2c2bba8af1acf775c30baa70460/lxml-6.0.2-cp313-cp313-macosx_10_13_universal2.whl',
         '9b33d21594afab46f37ae58dfadd06636f154923c4e8a4d754b0127554eb2e77'),
    ),
    'x64': (
        ('pillow-13.0.0-cp313-cp313-macosx_10_13_x86_64.whl', '08/bc/578ab2eaa04705a8978bd9be0fe15c3d43a8fc95097c4f7e39540e79e4fa/pillow-13.0.0-cp313-cp313-macosx_10_13_x86_64.whl',
         'ef5fe6b7db3f501c56000ba8fe7c7e1a35ca1d45824fbeb95a67daa85cff4dbe'),
        ('numpy-2.5.4-cp313-cp313-macosx_10_13_x86_64.whl', '67/14/1c3ee0118a8fce08565a5d8482631608426a33af10a01077fada5dc7c119/numpy-2.5.4-cp313-cp313-macosx_10_13_x86_64.whl',
         '2377da2dd3ba2c1200956acbab2a358c83b8e1f8531191672d1cd6ad83250d53'),
        ('opencv_python_headless-4.13.0.90-cp37-abi3-macosx_14_0_x86_64.whl',
         '93/c5/4b40daa5003b45aa8397f160324a091ed323733e2446dc0bdf3655e77b84/opencv_python_headless-4.13.0.90-cp37-abi3-macosx_14_0_x86_64.whl',
         '32255203040dc98803be96362e13f9e4bce20146898222d2e5c242f80de50da5'),
        ('lxml-6.0.2-cp313-cp313-macosx_10_13_x86_64.whl', '5d/f4/2a94a3d3dfd6c6b433501b8d470a1960a20ecce93245cf2db1706adf6c19/lxml-6.0.2-cp313-cp313-macosx_10_13_x86_64.whl',
         '6c8963287d7a4c5c9a432ff487c52e9c5618667179c18a204bdedb27310f022f'),
    ),
}
# 轮子里有、苹果版不带的：ReportLab 测试用的高棉文字体，OFL 要求附许可原文，轮子里没附，软件也用不到（别的不带的和 Windows 包同一份名单，见 unpack_wheel）
WHEEL_SKIP = ('reportlab/fonts/hb-test.ttf',)
PURE_WHEELS = tuple(w for w in python_runtime.WHEELS if w[0].endswith('-none-any.whl') and not w[0].startswith('pip-'))   # 包里的 Python 自带 pip
ARCH_NAME = {'arm64': 'arm64', 'x64': 'x86_64'}
PIP_CONF = python_runtime.PIP_INI + """
[install]
user = true
"""
# 包里的 Python 一起动就读它。Windows 上 pip 把库装进包里那份 Python 自己的文件夹；苹果上 .app 里不能写东西，改放用户目录。
# core 给它起的每个 Python 都关掉了用户目录（不让那里的 .pth 自己跑），所以这里只把文件夹接在查找顺序的最后：盖不住标准库和随包的库，.pth 也不会执行
SITECUSTOMIZE = '''"""苹果版：.app 里的文件不能动（签名会坏，从 dmg 直接打开时还是只读的），pip 装的库放到用户目录，这份 Python 从那里也找得到。"""
import os
import site
import sys


if not sys.pycache_prefix:   # 不是软件自己起的 Python 也不往 .app 里写编译缓存
    sys.pycache_prefix = os.path.join(os.path.expanduser('~'), 'Library', 'Caches', '小薇', 'pycache')


def _user_packages():
    if sys.flags.isolated:
        return
    old = site.getusersitepackages()   # 没指定时是 ~/.local，那是用户自己的 Python 用的，不混
    base = os.environ.get('PYTHONUSERBASE')
    if not base:
        home = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~/Library/Application Support/小薇/本机')
        base = os.environ['PYTHONUSERBASE'] = os.path.join(home, '小薇', 'python')   # pip 按这个变量定装到哪
    site.USER_BASE = site.USER_SITE = None
    mine = site.getusersitepackages()
    site.ENABLE_USER_SITE = True   # pip 看它决定能不能往用户目录装
    sys.path[:] = [p for p in sys.path if p not in (old, mine)] + [mine]


try:
    _user_packages()
except Exception:   # 接不上只是找不到后装的库，不能让 Python 起不来
    pass
'''
# 系统问用户「允许吗」时显示的话，不写就直接拒绝或者崩掉
ASKS = {
    'NSMicrophoneUsageDescription': '让小薇帮你录旁白时，要用麦克风。',
    'NSCameraUsageDescription': '在内置浏览器里打开的网页要拍照或录像时才会用到摄像头。',
    'NSAudioCaptureUsageDescription': '在内置浏览器里打开的网页要录电脑里的声音时才会用到。',
    'NSBluetoothAlwaysUsageDescription': '在内置浏览器里打开的网页要连蓝牙设备时才会用到。',
    'NSBluetoothPeripheralUsageDescription': '在内置浏览器里打开的网页要连蓝牙设备时才会用到。',
    'NSDesktopFolderUsageDescription': '你的项目或素材放在桌面上时，小薇要读写这里的文件。',
    'NSDocumentsFolderUsageDescription': '你的项目或素材放在「文稿」里时，小薇要读写这里的文件。',
    'NSDownloadsFolderUsageDescription': '你的项目或素材放在「下载」里时，小薇要读写这里的文件。',
    'NSRemovableVolumesUsageDescription': '你的项目或素材放在移动硬盘、存储卡上时，小薇要读写这里的文件。',
    'NSNetworkVolumesUsageDescription': '你的项目或素材放在网络硬盘上时，小薇要读写这里的文件。',
    'NSLocalNetworkUsageDescription': '用手机遥控小薇、连接局域网里的服务时，要访问同一个网络里的设备。',
    'NSAppleEventsUsageDescription': '在访达里显示文件、把文件移到废纸篓时，要请访达帮忙。',
}


class Stop(Exception):
    pass


def say(text):
    print(text, flush=True)


def fetch(urls, sha, cache, name):
    try:
        return python_runtime.fetch(urls, sha, cache, name)
    except python_runtime.Stop as e:
        raise Stop(str(e)) from None


def zinfo(name, mode, when=(2026, 12, 14, 0, 0, 0)):
    """压缩包里的一项，带 Unix 权限（访达的解压按它给可执行权限、认符号链接）。"""
    info = zipfile.ZipInfo(name, when)
    info.create_system = 3
    info.external_attr = mode << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


class Folder:
    """直接摆成文件夹：符号链接和可执行权限照原样建。只在能建符号链接的机器上用（苹果、Linux）。"""

    def __init__(self, top):
        self.top = Path(top)

    def put(self, name, data, mode):
        target = self.top / name.rstrip('/')
        if stat.S_ISDIR(mode) or name.endswith('/'):
            target.mkdir(parents=True, exist_ok=True)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        if stat.S_ISLNK(mode):
            os.symlink(data.decode('utf-8'), target)
            return
        target.write_bytes(data)
        target.chmod(0o755 if mode & 0o111 else 0o644)


def put(z, name, data, mode=0o100644):
    """z 是压缩包（ZipFile）或文件夹（Folder）。"""
    if isinstance(z, Folder):
        z.put(name, data, mode)
    else:
        z.writestr(zinfo(name, mode), data)


def info_plist(raw, version=VERSION):
    """Electron 的 Info.plist 改成我们的名字、标识、版本号、图标和问权限时的话；别的（最低系统版本等）照 Electron 的。"""
    plist = plistlib.loads(raw)
    plist.update({'CFBundleDisplayName': NAME, 'CFBundleName': NAME, 'CFBundleIdentifier': BUNDLE_ID,
                  'CFBundleShortVersionString': version, 'CFBundleVersion': version, 'CFBundleIconFile': Path(ICON).name,
                  'CFBundleDevelopmentRegion': 'zh_CN', 'CFBundleLocalizations': ['zh_CN', 'en'],   # 名字照 Electron 里带的 zh_CN.lproj：打开文件的窗口、菜单跟着用中文
                  'LSApplicationCategoryType': 'public.app-category.video', 'NSHighResolutionCapable': True, **ASKS})
    return plistlib.dumps(plist)


def add_electron(z, data, version=VERSION):
    """Electron 官方的 Mac 包原样搬进来（含符号链接和权限），Electron.app 改名，Info.plist 和图标换掉。许可文件放进 .app 里。回搬了几项。"""
    count = 0
    with zipfile.ZipFile(io.BytesIO(data)) as src:
        for info in src.infolist():
            name = info.filename
            if name.startswith('Electron.app/'):
                target = APP + name[len('Electron.app'):]
            elif name in ('LICENSE', 'LICENSES.chromium.html', 'version'):
                target = f'{APP}/Contents/Resources/electron/{name}'
            else:
                raise Stop(f'Electron 的包里有认不出的东西：{name}')
            body = src.read(info)
            if name == 'Electron.app/Contents/Info.plist':
                body = info_plist(body, version)
            if name == 'Electron.app/Contents/Resources/electron.icns':   # 原子图标不要
                continue
            put(z, target, body, info.external_attr >> 16 or (0o40755 if info.is_dir() else 0o100644))
            count += 1
    icon = (ROOT / ICON).read_bytes()
    if icon[:4] != b'icns':
        raise Stop(f'{ICON} 不是苹果的图标文件。')
    put(z, f'{APP}/Contents/Resources/{Path(ICON).name}', icon)
    return count


def copy_tree(dest):
    """当前检出的文件（git 记着的、盘上在的），照 发布不带.txt 去掉不带的，拷到 dest。自动任务里只有最后一个提交，也可能没有 git。回拷了几个。"""
    dest, pats = Path(dest), release_tree.parse((ROOT / release_tree.SKIP).read_text(encoding='utf-8'))
    listed = release_tree.git(ROOT, 'ls-files', '-z', check=False)
    names = [n for n in listed.stdout.decode('utf-8').split(chr(0)) if n] if listed.returncode == 0 else []
    if not names:
        skip = ('.git', 'node_modules', '__pycache__', 'out')
        names = [f.relative_to(ROOT).as_posix() for f in ROOT.rglob('*') if f.is_file() and not any(part in skip for part in f.relative_to(ROOT).parts)]
    count = 0
    for rel in sorted(names):
        source = ROOT / rel
        if release_tree.left_out(rel, pats) or source.is_symlink() or not source.is_file():
            continue
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest / rel)
        count += 1
    for rel, text in release_tree.POINTER.items():
        if (dest / release_tree.GUIDE).is_file() and not (dest / rel).exists():
            (dest / rel).write_bytes(text.encode('utf-8'))
    return count


def add_source(z, commit, app, terms, tree=False, version=VERSION):
    """要带的源码放进 Contents/Resources/app。放之前在临时文件夹里查有没有不该带的：给了词表时查到就不做；
    terms 是 False（不按词表查）时只列出来不拦。回放了几个文件。"""
    with tempfile.TemporaryDirectory(prefix='mac-src-') as tmp:
        count = copy_tree(tmp) if tree else release_tree.export(commit, tmp, ROOT)
        shutil.rmtree(Path(tmp) / '.github', ignore_errors=True)   # 自动任务的设置，软件用不到
        notes = []
        problems = release_check.internal(Path(tmp)) + ([] if terms is False else release_check.private(Path(tmp), terms, notes))   # 没词表就不逐个文件查，那要一两分钟
        if problems and terms is False:
            say(f'  源码检查有 {len(problems)} 处要看（没拦）：\n' + '\n'.join(f'    {p}' for p in problems[:12]))
        elif problems:
            raise Stop('源码检查没过：\n' + '\n'.join(f'  {p}' for p in problems[:12]))
        if not (Path(tmp) / MAIN).is_file():
            raise Stop(f'源码里没有 {MAIN}（苹果版的入口），这一份打不开。')
        name = json.loads((Path(tmp) / 'shell' / 'package.json').read_text(encoding='utf-8'))['name']
        for path in sorted(Path(tmp).rglob('*')):
            if path.is_file():
                rel, data = path.relative_to(tmp).as_posix(), path.read_bytes()
                if rel == 'shell/package.json':   # 设置的「关于」读它
                    data = json.dumps({**json.loads(data), 'version': version}, ensure_ascii=False, indent=2).encode('utf-8')
                if rel == SOURCES:
                    data = NO_SOURCES
                mode = 0o100755 if rel.endswith(('.sh', '.command')) else 0o100644
                put(z, f'{app}/{rel}', data, mode)
    put(z, f'{app}/版本.txt', f'{NAME} {version}\n提交 {commit}\n苹果版 Beta\n'.encode('utf-8'))
    put(z, f'{app}/package.json', json.dumps({'name': name, 'version': version, 'private': True, 'main': MAIN},
                                             ensure_ascii=False, indent=2).encode('utf-8'))
    return count


def add_python(z, arch, cache, app):
    """python-build-standalone 的 Mac 版运行时放进 runtime/python（含符号链接），再放进插件要的库和 pip 设置。回放了几项。"""
    name, sha = PYTHON[arch]
    data = fetch([f'{GH}astral-sh/python-build-standalone/releases/download/{PYTHON_RELEASE}/{name.replace("+", "%2B")}'], sha, cache, f'python/{name}')
    count = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
        for member in tar:
            if not member.name.startswith('python/') or '..' in member.name.split('/'):
                raise Stop(f'Python 包里有认不出的路径：{member.name}')
            target = f'{app}/runtime/{member.name}'
            if member.name.lower().endswith('.exe'):   # pip 带的几个 Windows 小启动器，苹果上用不到
                continue
            if '__pycache__' in member.name.split('/'):   # 包里不带编译缓存
                continue
            if member.issym():
                put(z, target, member.linkname.encode('utf-8'), stat.S_IFLNK | 0o755)
            elif member.isfile():
                put(z, target, tar.extractfile(member).read(), stat.S_IFREG | (member.mode & 0o777 or 0o644))
            elif member.isdir():
                continue
            else:
                raise Stop(f'Python 包里有不支持的项（硬链接或设备文件）：{member.name}')
            count += 1
    for whl, rel, sha in MAC_WHEELS[arch] + tuple((w[0], w[1], w[2]) for w in PURE_WHEELS):
        wheel = fetch([base + rel for base in PYPI], sha, cache, f'wheels/{whl}')
        count += unpack_wheel(z, wheel, f'{app}/{SITE}', whl)
    put(z, f'{app}/runtime/python/pip.conf', PIP_CONF.encode('utf-8'))
    put(z, f'{app}/runtime/python/{Path(PYTHON_NOTES).name}', (ROOT / PYTHON_NOTES).read_bytes())
    put(z, f'{app}/{SITE}/sitecustomize.py', SITECUSTOMIZE.encode('utf-8'))
    return count


def unpack_wheel(z, data, site, name):
    """wheel 就是压缩包：照 wheel 的规矩放进 site-packages（.data 里 purelib、platlib 的放进去，scripts、headers 不要）。"""
    count = 0
    with zipfile.ZipFile(io.BytesIO(data)) as w:
        for info in w.infolist():
            rel = info.filename
            if info.is_dir() or rel.startswith('/') or '..' in rel.split('/'):
                continue
            parts = rel.split('/')
            if parts[0].endswith('.data'):
                if len(parts) < 3 or parts[1] not in ('purelib', 'platlib'):
                    continue
                rel = '/'.join(parts[2:])
            on_windows = f'{release_check.RUNTIME}/Lib/site-packages/{rel}'   # 不随包的几样（没有许可的字体、numpy 的测试）和 Windows 包同一份名单
            if rel in WHEEL_SKIP or on_windows in release_check.UNSHIPPED or release_check.runtime_extra(on_windows):
                continue
            mode = (info.external_attr >> 16) & 0o777 or 0o644
            put(z, f'{site}/{rel}', w.read(info), stat.S_IFREG | mode)
            count += 1
    if not count:
        raise Stop(f'{name} 里什么都没有。')
    return count


def add_ffmpeg(z, arch, cache, app):
    """ffmpeg、ffprobe 放进 runtime/bin，许可全文和来源说明放在旁边。回放了几个文件。"""
    name, sha = FFMPEG[arch]
    data, count = fetch([FFMPEG_BASE + name], sha, cache, f'ffmpeg/{name}'), 0
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:xz') as tar:
        tools = {Path(m.name).name: tar.extractfile(m).read() for m in tar if m.isfile()}
    if set(tools) != {'ffmpeg', 'ffprobe'}:
        raise Stop(f'{name} 里该是 ffmpeg 和 ffprobe 两个程序，实际是 {sorted(tools)}。')
    for tool, body in sorted(tools.items()):
        if b'--enable-nonfree' in body or b'--enable-gpl' not in body:   # 换版本时守住：带 nonfree 的不许再分发
            raise Stop(f'{name} 里的 {tool} 不是能再分发的 GPL 构建，不放。')
        put(z, f'{app}/runtime/bin/{tool}', body, 0o100755)
        count += 1
    for rel in FFMPEG_NOTES:
        put(z, f'{app}/runtime/bin/licenses/{Path(rel).name}', (ROOT / rel).read_bytes())
        count += 1
    return count


def add_downloads(z, cache, app):
    """停顿检测模型和它的许可原文放进 runtime/downloads，和 Windows 包同一个位置。"""
    name, sha, url = VAD
    put(z, f'{app}/runtime/downloads/{name}', fetch([url], sha, cache, f'downloads/{name}'))
    put(z, f'{app}/runtime/downloads/silero-vad-LICENSE.txt', (ROOT / 'licenses/silero-vad-LICENSE.txt').read_bytes())
    return 2


def prefetch(arch, cache):
    """要下的几样先一起下到缓存（一样一样下太慢）。哪样没下到，后面放它的时候会再试并报清楚。"""
    jobs = [([f'{GH}electron/electron/releases/download/v{ELECTRON_VERSION}/{ELECTRON[arch][0]}'], ELECTRON[arch][1], f'electron/{ELECTRON[arch][0]}'),
            ([f'{GH}astral-sh/python-build-standalone/releases/download/{PYTHON_RELEASE}/{PYTHON[arch][0].replace("+", "%2B")}'], PYTHON[arch][1], f'python/{PYTHON[arch][0]}'),
            ([FFMPEG_BASE + FFMPEG[arch][0]], FFMPEG[arch][1], f'ffmpeg/{FFMPEG[arch][0]}'), ([VAD[2]], VAD[1], f'downloads/{VAD[0]}')]
    jobs += [([base + w[1] for base in PYPI], w[2], f'wheels/{w[0]}') for w in (*MAC_WHEELS[arch], *PURE_WHEELS)]

    def one(job):
        try:
            fetch(job[0], job[1], cache, job[2])
        except Stop as e:
            say(f'  先下没下到：{e}')
    for _, _, name in jobs:
        (Path(cache) / name).parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(one, jobs))


# ---- 能不能发给别人 ----
APP_IN = 'Contents/Resources/app/'
EXTRA_NOTES = 'licenses/苹果版补充许可.txt'   # 动态库一个一个写清是谁的、源码在哪；各家自己的许可文件没写到的原文也在里面
MUST = (*(APP_IN + n for n in ('LICENSE', '许可.md', '第三方许可.md', '不开源的部分.md', 'licenses/GPL-3.0.txt', 'licenses/LGPL-2.1.txt', EXTRA_NOTES,
                               'runtime/bin/licenses/GPL-3.0.txt', f'runtime/bin/licenses/{Path(FFMPEG_NOTES[1]).name}', f'runtime/python/{Path(PYTHON_NOTES).name}',
                               'runtime/python/lib/python3.13/LICENSE.txt', f'{SITE}/cv2/LICENSE.txt', f'{SITE}/cv2/LICENSE-3RD-PARTY.txt',
                               'runtime/downloads/silero-vad-LICENSE.txt', 'shell/ui4a-src/LICENSES.md', 'shell/ui4a-dist/fonts/OFL-KaTeX-fonts.txt',
                               'shell/anim_licenses/HyperFrames-LICENSE.txt', 'shell/anim_licenses/Sculta-LICENSE-GPL-3.0.txt')),
        'Contents/Resources/electron/LICENSE', 'Contents/Resources/electron/LICENSES.chromium.html')
NO_SHARE = (b'--enable-nonfree', b'nonfree and unredistributable', b'--enable-libfdk-aac', b'--enable-libfdk_aac')   # ffmpeg 自己写着不许再分发（--disable-libfdk-aac 不算）
GPL_FFMPEG = (APP_IN + 'runtime/bin/', APP_IN + SITE + '/cv2/.dylibs/')   # GPL 的 ffmpeg 只该在这两处，源码地址写的就是这两份；别处冒出来的先查清再说
# 从别人那里来的东西常见的样子：每一个都要在 第三方许可.md「随包」的某一行里认得出来
FOREIGN = ('.dylib', '.so', '.node', '.wasm', '.onnx', '.ttf', '.otf', '.ttc', '.woff', '.woff2', '.pfb', '.whl', '.exe', '.dll', '.mp3', '.m4a', '.ogg', '.flac', '.wav', '.mp4', '.mov')
UNLICENSED_FONTS = tuple('/reportlab/fonts/' + Path(n).name for n in release_check.UNSHIPPED)
OURS = (APP_IN + 'shell/onboard_probe.wav',)   # 装好本机转写后试转用的那一小段声音
NOT_FREE = re.compile(r'(?i)cc[- ]by[- ](?:nc|nd)|non-?commercial (?:use )?only|proprietary|all rights reserved\s*$|noassertion')
DYLIB_NAME = re.compile(r'(?:[-.]\d[\d.]*)?\.dylib$')
HOME_PLACE = re.compile(rb'/(?:Users|home)/[A-Za-z0-9._-]+/')
BUILD_PLACE = re.compile(rb'/(?:Users|home)/[^\0\n]{1,200}?/' + re.escape(APP.encode()) + rb'/')   # 谁的用户文件夹里的 小薇.app，也就是打包那台机器
SECRET_NAMES = ('.env', '.env.*', '*.env', 'id_rsa*', 'id_ed25519*', '*.p12', '*.pfx', '*.key', '*.mobileprovision', 'auth.json', 'credentials*.json', 'cookies*', '*.sqlite', '*.log', '.DS_Store')


def entries(path):
    """做好的包里每个文件：(相对 小薇.app 的位置, 内容)。符号链接不算。path 是 小薇.app 或者压缩包。"""
    path = Path(path)
    if path.is_dir():
        for folder, dirs, names in os.walk(path):
            dirs.sort()
            for name in sorted(names):
                f = Path(folder) / name
                if not f.is_symlink():
                    yield f.relative_to(path).as_posix(), f.read_bytes()
        return
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if not info.is_dir() and not stat.S_ISLNK(info.external_attr >> 16) and info.filename.startswith(APP + '/'):
                yield info.filename[len(APP) + 1:], z.read(info)


def shipped_globs(text):
    """第三方许可.md 里「随包」的每一行写的 path:，做成认文件用的式子（* 不过 /，** 过）。"""
    out = []
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip('|').split(' | ')]
        if line.startswith('|') and len(cells) == 8 and cells[4] == '随包':
            for part in cells[5].split(';'):
                if part.strip().startswith('path:'):
                    glob = re.escape(part.strip()[5:]).replace(r'\*\*', '.*').replace(r'\*', '[^/]*')
                    out.append(re.compile(glob + r'\Z'))
    return out


def audit(items):
    """这个包能不能发给别人：不许再分发的、没登记的、缺许可原文的、带着打包机器的路径或密钥的，逐条列出来，空的才算过。items 是 entries() 给的。"""
    problems, names, foreign, dylibs, metas, texts, traced = [], set(), [], [], {}, {}, []
    for rel, data in items:
        names.add(rel)
        macho = macho_check.is_macho(data[:4])
        mine = rel.startswith(APP_IN) and not rel.startswith(APP_IN + 'runtime/')
        if rel == APP_IN + SOURCES and data != NO_SOURCES:
            problems.append(f'{SOURCES} 里还写着更新地址：那是 Windows 的更新，苹果版不能去下')
        if rel in (APP_IN + '第三方许可.md', APP_IN + EXTRA_NOTES):
            texts[rel] = data.decode('utf-8', 'replace')
        if macho:
            bad = [w.decode() for w in NO_SHARE if w in data]
            if bad:
                problems.append(f'不许再分发：{rel} 编译时带了 {"、".join(bad)}')
            if b'--enable-gpl' in data and not rel.startswith(GPL_FFMPEG):
                problems.append(f'多了一份 GPL 的 ffmpeg：{rel}，第三方许可.md 里没写它的源码在哪')
        if (macho or rel.lower().endswith(FOREIGN)) and rel not in OURS:
            foreign.append(rel)
        if rel.endswith(tuple('/' + n for n in WHEEL_SKIP) + UNLICENSED_FONTS):
            problems.append(f'不许带：{rel}（查不到能再分发，或者少了要附的许可原文）')
        if '/cv2/.dylibs/' in rel:
            dylibs.append(rel)
        if '.dist-info/' in rel:
            metas.setdefault(rel.split('.dist-info/')[0], {})[rel.split('.dist-info/')[1]] = data if rel.endswith('/METADATA') else b''
        if rel.endswith('.pyc'):
            problems.append(f'不该带：{rel}（编译缓存）')
            if BUILD_PLACE.search(data) or (mine and HOME_PLACE.search(data)):   # 别家轮子里举例写的路径不管，我们打包时编进去的才查
                traced.append(rel)
        elif mine:
            name = Path(rel).name
            if any(fnmatch.fnmatchcase(name, p) for p in SECRET_NAMES) or any(fnmatch.fnmatchcase(rel[len(APP_IN):], p) for p in release_check.INTERNAL_PATHS):
                problems.append(f'不该带：{rel}（开发时留下的，或者放密钥、登录的文件）')
            if release_check.scannable(rel, Path(rel)):
                text = data.decode('utf-8', 'replace')
                if name != '发布不带.txt':
                    problems += [f'开发机路径：{rel} 里有{kind}' for kind, p in release_check.DEV_PLACES if re.search(p, text)]
                if HOME_PLACE.search(data):
                    problems.append(f'别人电脑上的路径：{rel} 里有用户文件夹的位置')
                if not rel.startswith(APP_IN + 'shell/ui4a-dist/') and any(re.search(p, text) for p in release_check.KEY_PATTERNS):   # 不写是什么：输出会被贴进记录
                    problems.append(f'像密钥的字：{rel}')
    problems += [f'缺许可或说明：{n}' for n in MUST if n not in names]
    globs = shipped_globs(texts.get(APP_IN + '第三方许可.md', ''))
    for rel in foreign:
        name = rel[len(APP_IN):] if rel.startswith(APP_IN) else rel
        if not any(g.match(name) for g in globs):
            problems.append(f'没登记：{rel} 在 第三方许可.md「随包」的那些行里认不出来')
    listed = {w for line in texts.get(APP_IN + EXTRA_NOTES, '').splitlines() if line.startswith('lib') and line.count(' | ') == 4 for w in line.split(' | ')[0].split()}
    unlisted = [Path(rel).name for rel in dylibs if DYLIB_NAME.sub('', Path(rel).name) not in listed]
    if unlisted:
        problems.append(f'没写许可：OpenCV 带的 {len(unlisted)} 个动态库不在 {EXTRA_NOTES} 的清单里：{"、".join(unlisted[:12])}')
    for lib, files in sorted(metas.items()):
        head = files.get('METADATA', b'').decode('utf-8', 'replace').split('\n\n')[0]
        said = [line for line in head.splitlines() if re.match(r'License(?:-Expression)?:|Classifier: License', line)]
        if any(NOT_FREE.search(line) for line in said):
            problems.append(f'许可不让随便发：{lib} 自己写着 {said[0][:80]}')
        if not any(re.search(r'(?i)licen[cs]e|copying', n) for n in files):
            problems.append(f'缺许可原文：{lib}.dist-info 里没有许可文件')
    if traced:
        problems.append(f'打包机器上的路径：{len(traced)} 份 Python 缓存（.pyc）里写着，比如 {traced[0]}。compileall 要加 -s 和 -p')
    return problems


def free_gb(where):
    probe = Path(where)
    while not probe.exists():
        probe = probe.parent
    return shutil.disk_usage(probe).free / 2**30


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def the_commit(ref, tree):
    """这一份从哪个提交来。--tree 时认不出来也做（没有 git 的机器）。"""
    try:
        return release_tree.commit_of('HEAD' if tree else ref, ROOT)
    except (ValueError, OSError) as e:
        if tree:
            return os.environ.get('GITHUB_SHA') or '没有记'
        raise Stop(str(e)) from None


def fill(z, arch, commit, cache, terms, tree, version):
    """把四样东西放进 z（压缩包或文件夹）。"""
    app = f'{APP}/Contents/Resources/app'
    name, sha = ELECTRON[arch]
    say(f'提交 {commit[:10]}，版本 {version}，芯片 {arch}。先把要下的下齐（有缓存就不下）。')
    prefetch(arch, cache)
    say(f'放 Electron {ELECTRON_VERSION}。')
    data = fetch([f'{GH}electron/electron/releases/download/v{ELECTRON_VERSION}/{name}'], sha, cache, f'electron/{name}')
    say(f'  {add_electron(z, data, version)} 项。')
    say('放源码（先查有没有不该带的）。')
    say(f'  {add_source(z, commit, app, terms, tree, version)} 个文件。')
    say(f'放自带的 Python {PYTHON_VERSION} 和插件要的库。')
    say(f'  {add_python(z, arch, cache, app)} 项。')
    say(f'放 ffmpeg、ffprobe {FFMPEG_VERSION} 和停顿检测模型。')
    say(f'  {add_ffmpeg(z, arch, cache, app) + add_downloads(z, cache, app)} 项。')


def checked(path, arch, folder):
    say('查每个程序文件（芯片、签名、动态库、最低系统版本）。')
    problems, stats = (macho_check.check_folder if folder else macho_check.check_zip)(path, ARCH_NAME[arch])
    say(f'  程序文件 {stats["programs"]} 个，最低要 macOS {stats["min_macos"]}（{stats["min_macos_from"]}），'
        f'Intel 程序没签名的 {stats["unsigned_intel"]} 个。')
    if problems:
        raise Stop(f'程序文件检查有 {len(problems)} 个问题：\n' + '\n'.join(f'  {p}' for p in problems[:20]))
    shareable(path)
    return stats


def shareable(path):
    say('查能不能发给别人（许可、不许再分发的、路径和密钥）。')
    problems = audit(entries(path))
    if problems:
        raise Stop(f'这个包还不能发给别人，有 {len(problems)} 个问题：\n' + '\n'.join(f'  {p}' for p in problems[:40]))
    say('  能发。')


def make(out, arch, ref='HEAD', cache=None, terms=None, tree=False, stage=False, version=VERSION):
    """stage 是真：在 out 里摆成 小薇.app；不然拼成压缩包。terms 是 False：不按词表查。"""
    out, cache = Path(out).resolve(), cache or DEFAULT_CACHE
    if terms is None:
        terms = release_check.load_terms(root=ROOT)
        if not terms and terms is not False:
            raise Stop(f'没找到词表（{release_check.LOCAL_TERMS}，或 --terms），不做。不按词表查就写 --no-terms。')
    commit = the_commit(ref, tree)
    if not stage and out.is_relative_to(ROOT.resolve()):
        raise Stop('输出文件夹不能放在仓库里面。')
    if free_gb(out) < FLOOR_GB:
        raise Stop(f'{out} 所在的盘剩余不到 {FLOOR_GB} GB，不做。')
    out.mkdir(parents=True, exist_ok=True)
    target = out / (APP if stage else f'{NAME}-{version}-mac-{arch}-{commit[:8]}.zip')
    if target.exists():
        raise Stop(f'{target} 已经有了，不盖。')
    began = time.time()
    if stage:
        part = out / '_正在摆'   # 摆完、查过再改名，外面看到 小薇.app 就是完整的
        if part.exists():
            shutil.rmtree(part)
        part.mkdir()
        fill(Folder(part), arch, commit, cache, terms, tree, version)
        stats = checked(part / APP, arch, True)
        os.replace(part / APP, target)
        part.rmdir()
        size = sum(f.lstat().st_size for f in target.rglob('*') if not f.is_dir() or f.is_symlink())
        info = {'file': target.name, 'bytes': size}
    else:
        part = target.with_suffix('.zip.part')
        try:
            with zipfile.ZipFile(part, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
                fill(z, arch, commit, cache, terms, tree, version)
            stats = checked(part, arch, False)
            part.replace(target)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        info = {'file': target.name, 'bytes': target.stat().st_size, 'sha256': sha256(target)}
    info.update({'version': version, 'commit': commit, 'arch': arch, 'electron': ELECTRON_VERSION, 'python': PYTHON_VERSION, 'ffmpeg': FFMPEG_VERSION,
                 'min_macos': stats['min_macos'], 'programs': stats['programs'], 'seconds': round(time.time() - began)})
    (out / 'stage.json' if stage else target.with_suffix('.json')).write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')
    say(f'做好了：{target}，{info["bytes"] / 2**20:.1f} MB，用了 {info["seconds"]} 秒。')
    return target, info


def main():
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument('--out', help='拼成压缩包，放到这个文件夹')
    where.add_argument('--stage', help='在这个文件夹里直接摆成 小薇.app（苹果机器上用）')
    where.add_argument('--check', help='只查一个做好的 小薇.app（或压缩包）能不能发给别人，什么都不做')
    parser.add_argument('--arch', choices=('arm64', 'x64'))
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--commit', default='HEAD')
    source.add_argument('--tree', action='store_true', help='用当前检出的文件，不看提交')
    parser.add_argument('--cache', default=DEFAULT_CACHE)
    names = parser.add_mutually_exclusive_group()
    names.add_argument('--terms')
    names.add_argument('--no-terms', action='store_true', help='不按词表查')
    parser.add_argument('--seq', type=int, help='这一版是第几个更新，版本号写成 0.1.N')
    args = parser.parse_args()
    if not args.check and not args.arch:
        parser.error('要写 --arch')
    try:
        if args.check:
            shareable(args.check)
            return 0
        terms = False if args.no_terms else release_check.load_terms(args.terms) if args.terms else None
        version = VERSION if args.seq is None else f'{VERSION.rsplit(".", 1)[0]}.{args.seq}'
        make(args.stage or args.out, args.arch, args.commit, args.cache, terms, args.tree, bool(args.stage), version)
    except (OSError, Stop) as e:
        print(f'没做成：{e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
