"""第一次打开时的引导：电脑上缺的 AI 程序，由软件从官方来源下载、核对、装好。

一个程序起一个这样的进程：python -B -m shell.onboard_install <程序编号> [--cli]（--cli：从命令行直接装，不盯标准输入）
- 标准输出一行一个 JSON：{"stage": "download", "received": 字节, "total": 字节或 null}、{"stage": "install"}、
  {"stage": "done", "version": ...}、{"stage": "failed", "code": ..., "why": 一句中文}。code 是 offline、download、disk、blocked、cancelled、unknown。
- 标准输入收到一行 cancel，或者被关掉（主进程没了），就停下、删掉下了一半的东西，报 cancelled。

做法（照各家官方安装脚本，不跑任何没核对过的东西）：
- CodeBuddy Code：官方版本号和 checksums.txt（腾讯 COS），核对 SHA256，解开放进 programs/codebuddy。不跑它的 install（会改用户的 PATH）。
- OpenCode：固定 1.x 的最后一版。官方 npm 包 opencode-windows-x64 里的 opencode.exe，先从 npmmirror（国内）下，不通再从 npmjs.org；
  包的 sha512 写死在下面（两边核过一致），放成 programs/opencode/opencode.exe。
- DeepSeek Harness、MiniMax Code：要 Node。先装一份便携 Node（固定版本，SHA256 写死，npmmirror 优先），再用它自带的 npm 从 npmmirror
  装（主包自己下、按写死的 sha512 核对，依赖由 npm 按镜像给的 sha512 核对），--ignore-scripts 不跑任何包的安装脚本。
  MiniMax Code 要的 SQLite 原生文件照它官方安装器的办法，从 MiniMax 自己的 CDN 下，SHA256 写死核对。
- ffmpeg、ffprobe（处理视频要用，电脑上没有时主进程自己叫它装）：ffmpeg-static 项目发布的 Windows 版，npmmirror 优先，SHA256 写死。
- asr（本机转写，约 240 MB）：sherpa-onnx 的运行库（PyPI 上 sherpa_onnx_core 的 Windows 轮子，清华和阿里云镜像优先）、SenseVoice int8 模型
  （ModelScope 优先，再 hf-mirror、HuggingFace）、silero 停顿检测（GitHub 发布页，国内代理优先）。每个文件的 SHA256 写死，下完核对；
  大的模型文件断了能接着下，连进程重开也接着下（半截文件放 programs/.partial/asr）。装完先拿一小段声音（shell/onboard_probe.wav）真转一次，
  转得出才换名到 programs/asr。命令行入口同上：python -B -m shell.onboard_install asr（无头模式也用这一条）。
都装在 shell/onboard_programs.py 的 programs_dir() 下面，不要管理员，不改用户的 PATH、配置和已经装好的程序。
发布包里随带的几样（runtime/downloads，发布脚本放的：ffmpeg、ffprobe 的压缩包和许可说明，停顿检测模型）先用，按同一个 SHA256 核对，
对得上就不联网：新电脑第一次打开时没网、公司网络拦着、GitHub 打不开，也照样有 ffmpeg；包里没有或对不上再照上面的地址下。
先装进同一个盘上的 .staging 临时文件夹，全部核对、试跑通过才换名到正式位置；中途失败或取消，临时文件夹整个删掉。
"""
import base64
import errno
import gzip
import hashlib
import http.client
import inspect
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile

# 窗口回执的钥匙：进程一起来就从环境里拿掉，npm、转写试转和 ffmpeg 都拿不到；装好以后要记下装在哪，那时才交给核心（go）
WINDOW_KEY = os.environ.pop('CREATOR_WINDOW_KEY', '')
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from shell.onboard_programs import programs_dir, HIDE  # noqa: E402

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'
NPMMIRROR = 'https://registry.npmmirror.com/'
REGISTRIES = (NPMMIRROR, 'https://registry.npmjs.org/')   # 主包先从国内镜像下，不通再从 npm 官方
NODE = dict(version='24.23.0', name='node-v24.23.0-win-x64.zip', size=37837704, abi='137',
            sha256='7f8cb5585b380e593928948c25f94dedea987f5f5a8d51fbbf3b2a1511cc8772',
            urls=('https://registry.npmmirror.com/-/binary/node/v24.23.0/node-v24.23.0-win-x64.zip',
                  'https://nodejs.org/dist/v24.23.0/node-v24.23.0-win-x64.zip'))
OPENCODE = dict(package='opencode-windows-x64', version='1.19.6', size=79835475,
                integrity='sha512-qCh34hNhX4yaNmOfXZXjxbai5Y/HXgTgWKaTk/5TfDEAs+0QWr9OFiebJU/J3tvZnCLktjsEMAXJsoYwKI2mxg==')
DSH = dict(package='@deepseek-ai/dsh', version='0.2.1-rc.2', size=None,
           integrity='sha512-tvY+yhfKRifthbqPe/OK0AYxM5ZkvqfYq/jMYgJcEUxiRRL1Vwra3Ti5TB6AXgSWQdiPHYh/Vp6SJa9yHwMNuw==')
MCODE = dict(package='@minimax-ai/code', version='0.8.5', size=101069685,
             integrity='sha512-gfQ65UZExEyujoBoQ9i+vtSChVm5xMY1+oGa7uavw+8V5EIHPddIODh2bqM9IZsMgb3oNs/+F9a3Hf/zZprxqA==')
SQLITE = dict(version='12.11.1', size=1039428, sha256='4ee5e653174d6ddd301605d351798cdae2613da06c4f37ecdce263021fcf1255',
              url='https://filecdn.minimax.chat/public/minimax-code/external/native/better-sqlite3/12.11.1/better-sqlite3-v12.11.1-node-v137-win32-x64.tar.gz')
CODEBUDDY = dict(base='https://acc-1258344699.cos.accelerate.myqcloud.com/@tencent-ai/codebuddy-code/releases/', archive='codebuddy-code_Windows_x86_64.zip')

# ffmpeg、ffprobe：电脑上没有时代装（软件不随包带它）。用 ffmpeg-static 项目发布的 Windows 版（gyan.dev 的 6.1.1 essentials 构建，GPL v3，
# 带 NVENC、QSV、AMF 硬件编码和 libass 字幕），国内从 npmmirror 的镜像下，不通再从它在 GitHub 的原发布页；压缩包和解开后的程序 SHA256 都写死（两边核过一致）。
# 它的许可和说明（源码在哪）一起放在程序旁边。
FFMPEG_BASES = ('https://registry.npmmirror.com/-/binary/ffmpeg-static/b6.1.1/', 'https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/')
FFMPEG = {   # 放成的名字: (发布页上的文件名, 文件的 SHA256, 大小, 解开以后的 SHA256 或 None)
    'ffmpeg.exe': ('ffmpeg-win32-x64.gz', '8883a3dffbd0a16cf4ef95206ea05283f78908dbfb118f73c83f4951dcc06d77', 29581307,
                   '04e1307997530f9cf2fe35cba2ca7e8875ca91da02f89d6c7243df819c94ad00'),
    'ffprobe.exe': ('ffprobe-win32-x64.gz', 'f309e6223ad89d2fe54bccd420a7709b66fd27540674e92309578ed491a43c8d', 29521644,
                    '3a7e2dc003dc2cd1472827e4c7c4f056ae1ae0ae7c5bbc580c99b49827351ba4'),
    'LICENSE.txt': ('win32-x64.LICENSE', '8ceb4b9ee5adedde47b31e975c1d90c73ad27b6b165a1dcd80c7c545eb65b903', 35147, None),
    'README.txt': ('win32-x64.README', 'a636a7183c58006351acbaf35303c0ed85c6e1320fd4e80de453ba6157de6311', 39494, None),
}

# 本机转写（plugins/material/local_asr.py 要的文件，装在 programs/asr）。哈希和大小是从清华镜像、ModelScope、GitHub 发布页逐个下下来核过的
WHEEL_PATH = '86/60/267823e104a5856b38601784ae6ca388cd00f219b49c8e78de380ceb63b0/sherpa_onnx_core-2.0.3-py3-none-win_amd64.whl'
ASR_SENSE = 'https://modelscope.cn/api/v1/models/pengzhendong/sherpa-onnx-sense-voice-zh-en-ja-ko-yue/repo?Revision=master&FilePath='
ASR_HF = 'csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/main/'
ASR_VAD = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx'
ASR = dict(
    version='2.0.3',
    wheel=dict(name='sherpa_onnx_core-2.0.3-py3-none-win_amd64.whl', size=17216593,
               sha256='798ba3803b6461bac9eca5a7f3927f04e7a54173155e3f0479e6abd89bb4bc59',
               urls=('https://mirrors.aliyun.com/pypi/packages/' + WHEEL_PATH, 'https://mirrors.cloud.tencent.com/pypi/packages/' + WHEEL_PATH,
                     'https://pypi.tuna.tsinghua.edu.cn/packages/' + WHEEL_PATH, 'https://files.pythonhosted.org/packages/' + WHEEL_PATH)),   # 清华镜像对这里的请求回 403
    inner={   # 放成的名字: (轮子里的路径, 解开以后的 SHA256)
        'c-api.h': ('sherpa_onnx/include/sherpa-onnx/c-api/c-api.h', 'eb381cae3813f7eed54fef71f853eacaf214b84682e445519f3853500747bb6d'),
        'onnxruntime.dll': ('sherpa_onnx/lib/onnxruntime.dll', '7f66f939a881baf4f46a2216496798edf4a1429878b646d12674aa62f27d8a25'),
        'sherpa-onnx-c-api.dll': ('sherpa_onnx/lib/sherpa-onnx-c-api.dll', '7e68a48e07aec932f19193e9a6e11edf3b7de6ee80b5275c61ae2e1a59df99f6'),
    },
    files={   # 放成的相对路径: (大小, SHA256, 地址)
        'sense-voice/model.int8.onnx': (239233841, 'c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51',
                                        (ASR_SENSE + 'model.int8.onnx', 'https://hf-mirror.com/' + ASR_HF + 'model.int8.onnx', 'https://huggingface.co/' + ASR_HF + 'model.int8.onnx')),
        'sense-voice/tokens.txt': (315894, 'f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc',
                                   (ASR_SENSE + 'tokens.txt', 'https://hf-mirror.com/' + ASR_HF + 'tokens.txt', 'https://huggingface.co/' + ASR_HF + 'tokens.txt')),
        'silero_vad.onnx': (643854, '9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6',
                            ('https://gh-proxy.com/' + ASR_VAD, ASR_VAD)),
    },
    # ARM 处理器的 Windows 用的那一份（dict(wheel=..., inner=...)，和上面同样的写法）：没有核实过能装的就留 None，这时不下载、明说装不了
    arm64=None,
    big='sense-voice/model.int8.onnx',   # 断了要接着下、重开进程也接着下的那一个
    probe=('今天', '天气', '公园'),       # 探针声音里说的是「今天天气很好，我们一起去公园玩。」，转出来至少带上其中一个词才算真转成了
    notice="""sherpa-onnx runtime: Apache License 2.0, https://github.com/k2-fsa/sherpa-onnx
ONNX Runtime: MIT License, https://github.com/microsoft/onnxruntime
SenseVoice model: FunASR Model Open Source License, https://github.com/modelscope/FunASR (credit: FunASR / Alibaba Tongyi Lab)
Silero VAD: MIT License, https://github.com/snakers4/silero-vad
""")
PROBE_WAV = ROOT / 'shell' / 'onboard_probe.wav'
SHIPPED = ROOT / 'runtime' / 'downloads'   # 发布包随带的那几样（文件名和下载地址的最后一截一样），从源码跑时没有这个文件夹
# 装完试转时出的三种毛病，给用户看的话
# 试转没过的几种原因各说各的（原来抽不出声音、程序起不来、转出来的字对不上都说成「下载的文件可能坏了」，文件明明按 SHA256 校过，
# 重装也没用）。字照原样用；同一台电脑上已经没过两次以上就换成 again，不再催重装
ASR_WORDS = dict(incomplete=lambda t: f'{t}没装上，因为软件本身缺了东西，请重新安装小薇。',
                 blocked=lambda t: f'{t}试转时被系统或杀毒软件拦下了，起不来，请先到杀毒软件里放行，再重新装。',
                 probeMedia=lambda t: f'用{t}试转时，软件没能从试音片段里取出声音。',
                 probeStart=lambda t: f'{t}在这台电脑上启动不了。可能是被杀毒软件或系统拦下了，也可能是处理器不支持。',
                 probeMismatch=lambda t: f'{t}试转出了字，但和试音里的原话对不上。',
                 probeEmpty=lambda t: f'{t}试转后没有转出任何字。',
                 # 剩下的两种：杀毒软件拦了它要用的文件、ARM 处理器的 Windows
                 antivirus=lambda t, where: "{title}试转时被拦下了，多半是杀毒软件挡住或删掉了需要的文件。请在杀毒软件里放行 {where} 这个文件夹，之后再装一次就行，已经下好的大文件不用重下。".replace('{title}', t).replace('{where}', where),
                 arm=lambda t: "这台电脑是 ARM 处理器，{title}目前没有对应版本，所以没有下载。不装也能开工，软件会另找办法转文字，找不到时 AI 会请你发文稿。".replace('{title}', t),
                 again=lambda t: f'这台电脑已反复失败，再装多半没用，不装也能开工，软件会另找办法转文字，找不到时 AI 会请你发文稿。以后在设置「通用」的「转写」还能装，愿意帮我们排查可从右下角「反馈」发来，反馈附带的试转记录只有程序输出，不含密钥和文件内容。')
# 试转记录：每次试转一段（时间、退出码、用的哪个 ffmpeg、程序输出的最后一截、转出来的字），只记这些，不记 Key、不记别的文件内容。
# 在代装程序文件夹的 logs 下，最多留 64 KB；反馈（shell/feedback.cjs 的 pack）勾了「最近的报错」时一起带上
PROBE_LOG = 'asr-probe.log'
PROBE_LOG_MAX = 64 * 1024
PARTIAL_DAYS = 3   # 半截的下载放多久不要了

# 苹果版：同样几样东西的苹果那一份，摆法换成苹果的（命令没有 .exe；npm 装的在 <程序>/bin 下面）。校验值都写死：
# OpenCode、DeepSeek Harness、MiniMax Code 取自 npm 官方和 npmmirror 两边登记的 integrity（一致）；Node.js 取自官网的 SHASUMS256.txt；
# SQLite 是 better-sqlite3 官方发布页的那份，发布页和 npmmirror 两边下下来核过一致（MiniMax 给 Windows 用的也是同一批文件）；
# ffmpeg 和安装包里自带的是同一批文件（tools/make_release_mac.py）；转写的运行库取自 PyPI。CodeBuddy 照旧现取官网的 checksums.txt 核对
MAC = sys.platform == 'darwin'
POSIX = os.name != 'nt'
MAC_ARM = MAC and platform.machine() == 'arm64'   # 别的系统不问：Windows 上问一次要几十毫秒
if MAC:
    UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)'
    _arch = 'arm64' if MAC_ARM else 'x64'
    _node = f'node-v24.23.0-darwin-{_arch}.tar.gz'
    NODE = dict(version='24.23.0', name=_node, abi='137', size=53173205 if MAC_ARM else 54567909,
                sha256='fceeebf57c1f4f18aa6aa92114e60e3a55fa8a31210fffac52a2886b24a957c6' if MAC_ARM else 'fea7684ed898b204119a840a8283e7062eb61c5a185c1965996d2ebfc36ef666',
                urls=('https://registry.npmmirror.com/-/binary/node/v24.23.0/' + _node, 'https://nodejs.org/dist/v24.23.0/' + _node))
    OPENCODE = dict(package='opencode-darwin-' + _arch, version='1.19.6', size=64025014 if MAC_ARM else 68832741,
                    integrity='sha512-GZjEsOTlr/e8fUF+lsFtTJGNIyHfUZcN9+iN6uXAbsH6t1PJABZrWE+5Lu2raX7g/EUXXCCB9NJ9L0AyMcWkKA==' if MAC_ARM else
                    'sha512-70AIcsjh9ywsh+cuRmSkMziKm/doJ0u9J/5BvU/ZCBpRYPWlKupGNWFRNua3xfjMqSjGuAmbQI2HjFpN+1OPyg==')
    _sqlite = f'v12.11.1/better-sqlite3-v12.11.1-node-v137-darwin-{_arch}.tar.gz'
    SQLITE = dict(version='12.11.1', size=977042 if MAC_ARM else 1022094,
                  sha256='6eaefc8a9c088fea873365f7db2c0f89be6ea021ede62f6a71832f5130826a93' if MAC_ARM else 'f9fe570a2ef7d6069196dd595f49bc8592574963dd1f249dcaa8878626773fc9',
                  url=('https://registry.npmmirror.com/-/binary/better-sqlite3/' + _sqlite, 'https://github.com/WiseLibs/better-sqlite3/releases/download/' + _sqlite))
    CODEBUDDY = dict(CODEBUDDY, archive='codebuddy-code_Darwin_' + ('arm64' if MAC_ARM else 'x86_64') + '.tar.gz')
    # 一个压缩包里两个程序。原先 ffmpeg-static 的苹果版编译时带了 --enable-nonfree，不用
    FFMPEG_BASES = ('https://github.com/jellyfin/jellyfin-ffmpeg/releases/download/v8.1.3-2/',)
    FFMPEG = {'ffmpeg.tar.xz': ('jellyfin-ffmpeg_8.1.3-2_portable_macarm64-gpl.tar.xz', 'd898cc819e7c4e9219d6410ddbdaada0838f14bec6ff89e283639915394cb43f', 32904768, None)
              if MAC_ARM else ('jellyfin-ffmpeg_8.1.3-2_portable_mac64-gpl.tar.xz', 'd394180f1155f84857544a48a99869f5741ccc50c5a1f73d2797429a2b326448', 38099916, None)}
    FFMPEG_NOTES = ('licenses/GPL-3.0.txt', 'licenses/ffmpeg-苹果版说明.txt')   # 和程序放在一起
    _wheel = 'f1/36/0c887684a033f6de0a5e3c0e7a244330fd1fb1a89a9917da70aff4ff6e59/sherpa_onnx_core-2.0.3-py3-none-macosx_11_0_arm64.whl'
    ASR = dict(ASR, wheel=dict(name=_wheel.rsplit('/', 1)[1], size=9871853, sha256='ca19ab0ae8c78b9a0a987ebd1aa69b73e3b7490733646e831db46260dab85316',
                               urls=tuple(m + _wheel for m in ('https://mirrors.aliyun.com/pypi/packages/', 'https://mirrors.cloud.tencent.com/pypi/packages/',
                                                               'https://pypi.tuna.tsinghua.edu.cn/packages/', 'https://files.pythonhosted.org/packages/'))),
               inner={'c-api.h': ('sherpa_onnx/include/sherpa-onnx/c-api/c-api.h', '1f738de63a206328253ff471edda96b011fa1bd6f2a028f82967a7761abc2edd'),
                      'libonnxruntime.dylib': ('sherpa_onnx/lib/libonnxruntime.dylib', 'b0613d0ae53199a83b05fa48e169211498e9d40d54beaa372068ebe5ec5b0929'),
                      'libsherpa-onnx-c-api.dylib': ('sherpa_onnx/lib/libsherpa-onnx-c-api.dylib', '0a7562cab532282d3dda62d36fdb42b3fc472ac842b97a05e5f068d3fa8ee8fd')})
# 苹果上还装不了的两种情形，给用户看的话
MAC_WORDS = dict(intel='{title}目前只有苹果芯片的版本，这台电脑是英特尔芯片，所以没有下载。不装也能开工，小薇会另找办法转文字。',
                 notyet='苹果版还不能在这里装{title}，所以没有下载。不装也能开工，小薇会另找办法转文字。')
# 苹果上没装成时接在原因后面：各家官网写的那一条，粘到「终端」里就能自己装，装好回来点「再找一次」就认得到
MAC_SELF = '也可以自己装：打开「终端」，粘贴 {command} 按回车，装好后回来再找一次。'
# 没装过 Node.js 的苹果电脑上没有 npm：有官方安装脚本的都写脚本（三家的脚本都不要 Node.js），DeepSeek Harness 只有 npm 一种，多说一句先装 Node.js
MAC_COMMANDS = {'opencode': 'curl -fsSL https://opencode.ai/install | bash', 'codebuddy': 'curl -fsSL https://www.codebuddy.cn/cli/install.sh | bash',
                'dsh': 'npm install -g @deepseek-ai/dsh', 'mcode': 'curl -fsSL https://filecdn.minimax.chat/public/install.sh | bash'}
MAC_NODE = '这条命令要先有 Node.js，没有就先到 nodejs.org 下载安装。'
# 上面几句话里提杀毒软件的，苹果上换成系统（和 shell/ui/os-mac.js 的说法一样；新界面拿到原因就直接显示，不再过那一层）
MAC_SAY = (('被系统或杀毒软件', '被系统'), ('被杀毒软件或者系统', '被系统'), ('被杀毒软件或系统', '被系统'), ('可能被杀毒软件', '可能被系统'),
           ('请先到杀毒软件里放行', '也可能是文件夹写不进去或程序没跑起来；可以打开「系统设置」，点「隐私与安全性」往下看，有「仍要打开」就点，没有就退出小薇重新打开'))
# 新界面只显示这里给的原因，不给就只剩「没做成：」。苹果上没有别的话可说时用完整界面（shell/ui/onboard.js 的 INSTALL_WHY）的那几句
MAC_WHY = dict(offline='连不上网，下载停了。', download='下载断了。', blocked='被系统拦下了。', busy='软件正在后台装它，过几分钟再回来看。', unknown='没装上，原因不明。')
MAC_LOCKED = '小薇自己的文件夹写不进去，装不了{title}。文件夹在 {where}。'
FF, FP = ('ffmpeg', 'ffprobe') if POSIX else ('ffmpeg.exe', 'ffprobe.exe')

TITLES = {'opencode': 'OpenCode', 'codebuddy': 'CodeBuddy Code', 'dsh': 'DeepSeek Harness', 'mcode': 'MiniMax Code',
          'ffmpeg': '视频处理工具 ffmpeg', 'asr': '本地转写工具'}
# 大约要占多少空间（兆，下载加解开，留了余量）：不够时一开始就说，不下到一半才发现
NEEDS_MB = {'opencode': 500, 'codebuddy': 450, 'dsh': 450, 'mcode': 1200, 'ffmpeg': 300, 'asr': 450}
# 大约要下载多少（兆），给引导页「约多少兆」
SIZE_MB = {'opencode': 77, 'codebuddy': 99, 'dsh': 60, 'mcode': 180, 'ffmpeg': 57, 'asr': 240}
if MAC:
    SIZE_MB = {'opencode': 62, 'codebuddy': 84, 'dsh': 75, 'mcode': 195, 'ffmpeg': 32 if MAC_ARM else 37, 'asr': 240}
NPM_WAIT = 20 * 60
TRIES = 5   # 一个地址断了接着下最多试几次
SLOW_BPS, SLOW_SECONDS, SLOW_MIN = 100 * 1024, 20, 8 * 1024 * 1024   # 大文件有备用地址时，连着 20 秒平均每秒不到 100 KB 就换下一个地址（连得上但一直爬的镜像）；下到的半截带着接着下


class TooSlow(Exception):
    pass
EXTENDED = '\\\\?\\'   # Windows 的长路径前缀 \\?\
ONLINE_PROBES = ('https://registry.npmmirror.com/', 'https://www.baidu.com/')


def pause(seconds):
    """等一会儿（重试之间）。单独一个函数，测试里换掉它不影响别处。"""
    time.sleep(seconds)


class Failed(Exception):
    def __init__(self, code, why=''):
        super().__init__(code)
        self.code, self.why = code, why


class Cancelled(Exception):
    pass


def online(wait=4):
    """连得上网吗：几处国内常用地址有一处回了（不管回什么）就算连得上。"""
    result, done = [False], threading.Event()

    def one(url):
        try:
            urllib.request.urlopen(urllib.request.Request(url, method='HEAD', headers={'User-Agent': UA}), timeout=wait).close()
            result[0] = True
        except urllib.error.HTTPError:
            result[0] = True
        except (OSError, ValueError):
            return
        done.set()
    threads = [threading.Thread(target=one, args=(u,), daemon=True) for u in ONLINE_PROBES]
    for t in threads:
        t.start()
    done.wait(wait + 0.5)
    return result[0]


def disk_full(error):
    return isinstance(error, OSError) and (error.errno == errno.ENOSPC or getattr(error, 'winerror', None) in (112, 39))


# 试转起不来时，输出里这几种说明是系统拦下或文件被占用、被删：拒绝访问（5）、被占用（32）、系统说有病毒（225）、组策略不许跑（1260）
AV_TEXT = re.compile(r'WinError (?:5|32|225|1260)\b|Access is denied|拒绝访问|being used by another process|另一个程序正在使用|PermissionError|contains a virus|包含病毒|潜在的垃圾软件', re.I)


def native_arm64():
    """这台电脑的处理器是不是 ARM64（x64 的 Python 在 ARM 的 Windows 上是转译跑的，platform.machine() 会说 AMD64，所以先问系统本身）。"""
    if POSIX:   # 只管 Windows：苹果芯片有自己的那一份（asr 里另判）
        return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        proc, native = ctypes.c_ushort(), ctypes.c_ushort()
        if k.IsWow64Process2(k.GetCurrentProcess(), ctypes.byref(proc), ctypes.byref(native)):
            return native.value == 0xAA64
    except (AttributeError, OSError, ValueError):
        pass
    arch = os.environ.get('PROCESSOR_ARCHITEW6432') or os.environ.get('PROCESSOR_ARCHITECTURE') or platform.machine()
    return str(arch).upper() == 'ARM64'


def blocked_error(error):
    # 5 拒绝访问、32 被占用（多半是杀毒软件正在扫）、225 系统说这个文件有病毒、1260 组策略不许跑
    return isinstance(error, PermissionError) or getattr(error, 'winerror', None) in (5, 32, 225, 1260)


class Job:
    def __init__(self, program, out=None, root=None, wait=None):
        self.program, self.title = program, TITLES[program]
        self.out = out or sys.stdout
        self.root = Path(root) if root else programs_dir()
        self.stop = threading.Event()
        self.staging = None
        self.child = None
        self.received, self.total, self.last = 0, 0, 0.0
        self.made_node = False
        self.wait = wait or 30
        self.shipped = SHIPPED

    # ---- 报给主进程 ----
    def say(self, **event):
        self.out.write(json.dumps(event, ensure_ascii=False) + '\n')
        self.out.flush()

    def progress(self, force=False):
        now = time.monotonic()
        if force or now - self.last >= 0.25:   # 每秒最多四次
            self.last = now
            self.say(stage='download', received=self.received, total=self.total or None)

    def check_stop(self):
        if self.stop.is_set():
            raise Cancelled()

    # ---- 下载 ----
    def fetch(self, urls, dest, size=None, small=False, resume=False):
        """下到 dest，断了带 Range 接着下，最多试 5 次；每个地址都不行再换下一个。small 的不计进度（版本号、清单）。
        resume：dest 里已经有的半截（上一次进程没下完留下的）接着用，换地址也接着下（各地址是同一份文件，下完由调用的人核对哈希）；要给 size。"""
        urls = [urls] if isinstance(urls, str) else list(urls)
        last = None
        for url in urls:
            got = 0
            if resume and size is not None and dest.is_file() and dest.stat().st_size <= size:
                got = dest.stat().st_size
                if not small:
                    self.received += got
                if got == size:
                    self.progress(force=True)
                    return dest
            else:
                dest.unlink(missing_ok=True)
            for attempt in range(TRIES):
                self.check_stop()
                try:
                    headers = {'User-Agent': UA}
                    if got:
                        headers['Range'] = f'bytes={got}-'
                    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=self.wait) as r:
                        if got and r.status != 206:   # 服务器不认续传：从头来
                            if not small:
                                self.received -= got
                            got = 0
                            dest.unlink(missing_ok=True)
                        length = r.headers.get('Content-Length')
                        if not small and not got and length and length.isdigit() and size is None:
                            self.total += int(length)
                            size = int(length)
                            self.progress(force=True)
                        spare = url != urls[-1] and (size or 0) >= SLOW_MIN   # 后面还有地址可换的大文件才这样查
                        mark, mark_got = time.monotonic(), got
                        with open(dest, 'ab') as f:
                            while True:
                                self.check_stop()
                                chunk = r.read(256 * 1024)
                                if not chunk:
                                    break
                                f.write(chunk)
                                got += len(chunk)
                                if not small:
                                    self.received += len(chunk)
                                    self.progress()
                                if spare and time.monotonic() - mark >= SLOW_SECONDS:
                                    if got - mark_got < SLOW_BPS * SLOW_SECONDS:
                                        raise TooSlow()
                                    mark, mark_got = time.monotonic(), got
                    if size is not None and got < size:
                        raise ConnectionError('short read')
                    if not small:
                        self.progress(force=True)
                    return dest
                except TooSlow:
                    last = ConnectionError('too slow')
                    break   # 这个地址太慢：换下一个，已经下到的留着接着下
                except urllib.error.HTTPError as e:
                    last = e
                    if e.code in (404, 403, 410):
                        break   # 这个地址没有这个文件：换下一个地址，不重试
                except (OSError, http.client.HTTPException) as e:
                    if disk_full(e):
                        raise Failed('disk', self.no_space()) from None
                    last = e
                self.check_stop()
                pause(min(8, 1 + attempt * 2))
            if not small:
                self.received -= got   # 换地址从头下：这个地址下过的不算
        raise self.net_failure(last)

    def shipped_copy(self, name, dest, size, sha256):
        """发布包里随带的那一份（runtime/downloads/<name>）：大小和 SHA256 都对得上就拷到 dest，算进进度，回 dest；没有或对不上回 None，照常去下。"""
        src = self.shipped / name if self.shipped else None
        if src is None or not src.is_file() or (size is not None and src.stat().st_size != size):
            return None
        if self.digest(src, 'sha256').hexdigest() != sha256.lower():
            return None
        self.check_stop()
        try:
            shutil.copyfile(src, dest)
        except OSError as e:
            if disk_full(e):
                raise Failed('disk', self.no_space()) from None
            drop(dest)
            return None
        self.received += dest.stat().st_size
        self.progress(force=True)
        return dest

    def net_failure(self, error):
        if isinstance(error, Cancelled):
            return error
        if not online():
            return Failed('offline')
        if isinstance(error, urllib.error.HTTPError):
            return Failed('download', f'{self.title} 的下载地址暂时下不了。')
        return Failed('download', f'连不上 {self.title} 的下载服务器。')

    def text(self, url):
        path = self.staging / ('.t-' + uuid.uuid4().hex)
        self.fetch(url, path, small=True)
        try:
            return path.read_text(encoding='utf-8-sig').strip()
        finally:
            drop(path)

    @staticmethod
    def digest(path, algo):
        h = hashlib.new(algo)
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                h.update(chunk)
        return h

    def verify(self, path, sha256=None, integrity=None):
        """核对：SHA256（十六进制）或 npm 的 integrity（sha512-base64）。对不上就删掉，不用它。"""
        if sha256:
            ok = self.digest(path, 'sha256').hexdigest() == sha256.lower()
        else:
            algo, _, want = integrity.partition('-')
            ok = algo == 'sha512' and base64.b64encode(self.digest(path, 'sha512').digest()).decode() == want
        if not ok:
            drop(path)
            raise Failed('download', '下载下来的文件和官方公布的对不上，软件没有用它。')

    # ---- 空间、临时文件夹、换名 ----
    def no_space(self):
        if POSIX:
            return f'硬盘空间不够，装 {self.title} 要大约 {NEEDS_MB[self.program]} 兆。'
        drive = (Path(self.root).drive or str(self.root)).rstrip(':')
        return f'{drive} 盘空间不够，装 {self.title} 要大约 {NEEDS_MB[self.program]} 兆。'

    def room(self):
        probe = self.root
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        try:
            free = shutil.disk_usage(probe).free
        except OSError:
            return
        if free < NEEDS_MB[self.program] * 1024 * 1024:
            raise Failed('disk', self.no_space())

    def begin(self):
        base = self.root / '.staging'
        base.mkdir(parents=True, exist_ok=True)
        # 只在持有本程序的锁时收拾它的目录。两种共用 Node 的安装也共用锁。
        names = ('mcode', 'dsh', 'node') if self.program in ('mcode', 'dsh') else (self.program,)
        for name in names:
            kept, final = self.left(name, 'old'), self.root / name
            if kept and not final.exists():
                # 正式的那份不在，就是换到一半断了，最后挪开的那份一定是完整的。更早的可能是以前的版本删到一半留下的，不能拿来用
                settle(lambda: os.replace(max(kept, key=born), final), self.stop)
            for item in self.left(name, 'gone') + (self.left(name) if name == self.program else []):
                remove(item)
        self.staging = base / f'{self.program}-{uuid.uuid4().hex[:8]}'
        self.staging.mkdir()

    def left(self, name, kind=''):
        """.staging 里以前留下的：装到一半的（不带 kind）、挪开的旧程序（old，都是完整的）、正在删的旧程序（gone）。不认链接。"""
        shape = re.compile(name + (f'-{kind}' if kind else '') + r'-[0-9a-f]{8}')
        base = self.root / '.staging'
        return [p for p in (base.iterdir() if base.is_dir() else ()) if shape.fullmatch(p.name) and p.is_dir()
                and not p.is_symlink() and getattr(p.lstat(), 'st_reparse_tag', 0) != 0xA0000003]

    def retire(self, name):
        """正式的那份能用了，挪开过的旧程序（这一次的，还有以前没删掉的）都收掉。先改名成 gone 再删：删到一半断了，也不会被当成完整的找回来。"""
        for old in self.left(name, 'old'):
            gone = old.with_name(f'{name}-gone-{uuid.uuid4().hex[:8]}')
            try:
                settle(lambda: os.replace(old, gone), self.stop, tries=6)
            except OSError:
                continue   # 被别的程序占着，整份留着，下次装的时候再收
            remove(gone)

    def place(self, built, name):
        """把核对、试跑过的 built 换名成正式的 programs/<name>。原来有一份（重装）先挪开，换好再删。"""
        self.check_stop()  # 最后一次检查。开始换目录后必须换完或恢复旧目录。
        final = self.root / name
        old = None   # 叫 old 的都是完整的一份（见 retire），断了能照着找回来
        if final.exists():
            old = self.root / '.staging' / f'{name}-old-{uuid.uuid4().hex[:8]}'
            settle(lambda: os.replace(final, old), self.stop)
        try:
            settle(lambda: os.replace(built, final), self.stop)
        except OSError:
            if old is not None:
                os.replace(old, final)
            raise
        self.retire(name)
        return final

    # ---- 跑命令 ----
    def run(self, argv, wait=120, env=None, cwd=None):
        """起一个子进程（不弹窗口），能被取消打断；回 (退出码, 输出)。"""
        try:
            from core.bases.base import spawn, kill_tree, release
        except ImportError:   # 核心不在：用普通的 Popen
            spawn = lambda a, **kw: subprocess.Popen(a, creationflags=HIDE, **kw)  # noqa: E731
            kill_tree = lambda p: p.kill()  # noqa: E731
            release = lambda p: None  # noqa: E731
        try:
            proc = spawn(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=cwd, creationflags=HIDE)
        except OSError as e:
            if blocked_error(e):
                raise Failed('blocked', f'{self.title} 被杀毒软件或者系统拦下了，起不来。') from None
            raise
        self.child = proc
        chunks = []
        reader = threading.Thread(target=lambda: chunks.append(proc.stdout.read()), daemon=True)
        reader.start()
        deadline = time.monotonic() + wait
        try:
            while proc.poll() is None:
                if self.stop.is_set() or time.monotonic() > deadline:
                    kill_tree(proc)
                    proc.wait(15)
                    self.check_stop()
                    raise Failed('unknown', f'装 {self.title} 的时间太长，停下了。')
                pause(0.2)
            reader.join(10)
            out = (chunks[0] if chunks else b'').decode('utf-8', 'replace')
            debug = os.environ.get('CREATOR_INSTALL_DEBUG')   # 开发时看子进程原文用；平时不设，原文不给用户看
            if debug:
                with open(debug, 'a', encoding='utf-8') as f:
                    f.write(f'$ {argv[1:]}\n[{proc.returncode}]\n{out[-6000:]}\n')
            return proc.returncode, out
        finally:
            self.child = None
            release(proc)

    def try_run(self, argv, flag='--version'):
        """装好的程序试跑一次 --version，证明能起来（没被杀毒软件拦）。回版本号。"""
        code, out = self.run([*argv, flag], wait=90)
        if code != 0:
            raise Failed('blocked', f'{self.title} 装好了，但起不来，可能被杀毒软件拦下了。')
        found = re.search(r'\d+\.\d+(?:\.\d+)?(?:-[0-9A-Za-z.]+)?', out)
        return found[0] if found else None

    # ---- 各家 ----
    def codebuddy(self):
        version = self.text(CODEBUDDY['base'] + 'latest')
        if not re.fullmatch(r'\d+\.\d+\.\d+', version):
            raise Failed('download', 'CodeBuddy Code 官网给的版本号不对，没法装。')
        base = CODEBUDDY['base'] + 'download/' + version + '/'
        sums = self.text(base + 'checksums.txt')
        want = next((line.split()[0] for line in sums.splitlines() if line.split()[1:] == [CODEBUDDY['archive']]), '')
        if not re.fullmatch(r'[0-9a-f]{64}', want):
            raise Failed('download', 'CodeBuddy Code 官网没有给这个文件的校验码，没法核对，没有装。')
        archive = self.fetch(base + CODEBUDDY['archive'], self.staging / CODEBUDDY['archive'])
        self.say(stage='install')
        self.verify(archive, sha256=want)
        built = self.staging / 'codebuddy'
        (untar if POSIX else unzip)(archive, built, self.stop)
        drop(archive)
        exe = built / ('codebuddy' if POSIX else 'codebuddy.exe')
        if POSIX and not exe.is_file():   # 包里套了一层文件夹，或者放在 bin 里：在最外面放一个指过去的链接，软件只认这一处
            inner = next((p for p in sorted(built.glob('**/codebuddy'), key=lambda p: len(p.parts)) if p.is_file()), None)
            if inner:
                exe.symlink_to(inner.relative_to(built))
        if not exe.is_file():
            raise Failed('download', 'CodeBuddy Code 的安装包里少了程序，没有装。')
        if POSIX:
            os.chmod(exe, 0o755)
        got = self.try_run([str(exe)])
        self.place(built, 'codebuddy')
        return got or version

    def npm_tarball(self, spec):
        name = spec['package']
        file = name.split('/')[-1] + '-' + spec['version'] + '.tgz'
        path = name + '/-/' + file
        urls = [base + path for base in REGISTRIES]
        dest = self.fetch(urls, self.staging / file, size=spec['size'])
        self.verify(dest, integrity=spec['integrity'])
        return dest

    def opencode(self):
        self.total += OPENCODE['size']
        self.progress(force=True)
        tgz = self.npm_tarball(OPENCODE)
        self.say(stage='install')
        built = self.staging / 'opencode'
        built.mkdir()
        with tarfile.open(tgz, 'r:gz') as t:
            exe = 'opencode' if POSIX else 'opencode.exe'
            member = t.getmember('package/bin/' + exe)
            with t.extractfile(member) as src, open(built / exe, 'wb') as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)
        if POSIX:
            os.chmod(built / exe, 0o755)
        drop(tgz)
        got = self.try_run([str(built / exe)])
        self.place(built, 'opencode')
        return got or OPENCODE['version']

    def node_ready(self):
        """programs/node 里已经是这个版本的 Node 了吗（上一个要 Node 的程序装过）。"""
        have = self.root / 'node' / NODE_EXE
        if not have.is_file() or not npm_cli(have).is_file():
            return False
        try:
            code, out = self.run([str(have), '-v'], wait=60)
        except Failed:
            return False
        return code == 0 and out.strip() == 'v' + NODE['version']

    def node(self):
        """便携 Node：没有就下（固定版本、哈希写死），装到 programs/node。回 node.exe 的路径。"""
        have = self.root / 'node' / NODE_EXE
        archive = self.fetch(NODE['urls'], self.staging / NODE['name'], size=NODE['size'])
        self.verify(archive, sha256=NODE['sha256'])
        unpacked = self.staging / 'node-unpacked'
        (untar if POSIX else unzip)(archive, unpacked, self.stop)
        drop(archive)
        inner = unpacked / NODE['name'].removesuffix('.tar.gz').removesuffix('.zip')
        if not (inner / NODE_EXE).is_file() or not npm_cli(inner / NODE_EXE).is_file():
            raise Failed('download', f'{self.title} 要用的一个组件缺了东西，没有装。')
        self.place(inner, 'node')
        remove(unpacked)
        self.made_node = True
        return have

    def npm_env(self):
        env = {k: v for k, v in os.environ.items() if not k.lower().startswith('npm_')}
        user, glob = self.staging / '.npmrc-user', self.staging / '.npmrc-global'   # 两份空的：不读用户自己的 npm 设置（npm 不许两样指同一个文件）
        user.write_text('', encoding='utf-8')
        glob.write_text('', encoding='utf-8')
        env.update(NPM_CONFIG_USERCONFIG=str(user), NPM_CONFIG_GLOBALCONFIG=str(glob), NPM_CONFIG_CACHE=str(self.staging / '.npm-cache'),
                   NPM_CONFIG_UPDATE_NOTIFIER='false', NPM_CONFIG_FUND='false', NPM_CONFIG_AUDIT='false')
        return env

    def npm_install(self, node, tgz, prefix, *more):
        npm = npm_cli(node)
        argv = [str(node), str(npm), 'install', '--global', '--prefix', str(prefix), str(tgz), '--registry', NPMMIRROR,
                '--ignore-scripts', '--no-audit', '--no-fund', '--loglevel', 'error', *more]
        code, out = self.run(argv, wait=NPM_WAIT, env=self.npm_env(), cwd=str(self.staging))
        if code != 0:
            if re.search(r'ENOSPC|no space left', out, re.I):
                raise Failed('disk', self.no_space())
            if re.search(r'EPERM|EACCES|EBUSY', out):
                raise Failed('blocked', f'装 {self.title} 的文件被杀毒软件或者系统拦下了。')
            if not online():
                raise Failed('offline')
            raise Failed('download', f'{self.title} 要的组件有一部分没下载下来。')

    def with_node(self, spec, name, extra=None):
        """dsh、mcode：便携 Node 加 npm 装进 programs/<name>（npm 的全局目录摆法），node.exe 放一份在旁边，包装脚本就用它。"""
        have = self.node_ready()
        self.total += (0 if have else NODE['size']) + (spec['size'] or 0) + (SQLITE['size'] if extra else 0)   # 要下的都先算进总数，进度条不往回跳
        self.progress(force=True)
        node = self.root / 'node' / NODE_EXE if have else self.node()
        tgz = self.npm_tarball(spec)
        native = self.sqlite_archive() if extra else None   # 自己要下的都在「正在安装」之前下完
        self.say(stage='install')
        built = self.staging / name
        built.mkdir()
        self.npm_install(node, tgz, built, *(['--include=optional'] if extra else []))
        drop(tgz)
        beside = built / ('bin/node' if POSIX else 'node.exe')
        beside.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(node, beside)
        except OSError:
            shutil.copy2(node, beside)
        if extra:
            extra(built, node, native)
        shim = built / (name + '.cmd')
        if POSIX:
            shim = self.wrap(built, spec['package'], name)
        if not shim.is_file():
            raise Failed('unknown', f'{self.title} 没装完整。')
        from core.bases.base import command, Stop
        try:
            argv = command(str(shim))
        except Stop:
            raise Failed('unknown', f'{self.title} 没装完整。') from None
        got = self.try_run(argv)
        if got != spec['version']:
            raise Failed('unknown', f'{self.title} 没装完整。')
        remove(self.staging / '.npm-cache')
        self.place(built, name)
        self.retire('node')   # 用现在这份 Node 装成了，以前挪开的 Node 也用不着了
        return got

    def wrap(self, built, package, name):
        """苹果：npm 放的命令是个链接，指到「#!/usr/bin/env node」的脚本，会用上 PATH 里排在前面的、可能太旧的 Node.js。换成一小段脚本，只用旁边这一份。"""
        shim, folder = built / 'bin' / name, built / 'lib' / 'node_modules' / package
        try:
            bins = json.loads((folder / 'package.json').read_text(encoding='utf-8')).get('bin')
            script = bins if isinstance(bins, str) else bins[name]
        except (OSError, ValueError, KeyError, TypeError):
            raise Failed('unknown', f'{self.title} 没装完整。') from None
        shim.unlink(missing_ok=True)
        shim.write_text(f'#!/bin/sh\nhere=$(cd "$(dirname "$0")" && pwd)\nexec "$here/node" "$here/../lib/node_modules/{package}/{script}" "$@"\n', encoding='utf-8', newline='\n')
        os.chmod(shim, 0o755)
        return shim

    def sqlite_archive(self):
        """MiniMax Code 的 SQLite 原生文件：照它官方安装器，从 MiniMax 的 CDN 下对应这个 Node 版本的那一份，按写死的 SHA256 核对。"""
        archive = self.fetch(SQLITE['url'], self.staging / 'sqlite.tgz', size=SQLITE['size'])
        self.verify(archive, sha256=SQLITE['sha256'])
        return archive

    def sqlite(self, built, node, archive):
        """把核对过的 SQLite 原生文件解进装好的 better-sqlite3（包里只许有那一个 .node），再在这个 Node 里真打开一次。"""
        code, out = self.run([str(node), '-p', 'process.versions.modules'], wait=60)
        if code != 0 or out.strip() != NODE['abi']:
            raise Failed('unknown', 'MiniMax Code 要的一个组件和这台电脑对不上，没有装。')
        top = built / 'lib' if POSIX else built
        found = [top / 'node_modules' / '@minimax-ai' / 'code' / 'node_modules' / 'better-sqlite3', top / 'node_modules' / 'better-sqlite3']
        target = next((p for p in found if (p / 'package.json').is_file() and json.loads((p / 'package.json').read_text(encoding='utf-8')).get('version') == SQLITE['version']), None)
        if target is None:
            raise Failed('unknown', 'MiniMax Code 要的一个组件和这台电脑对不上，没有装。')
        with tarfile.open(archive, 'r:gz') as t:
            natives = [m for m in t.getmembers() if m.name.endswith('.node')]
            if [m.name for m in natives] != ['build/Release/better_sqlite3.node'] or not natives[0].isfile():
                raise Failed('download', '下载下来的文件和官方公布的对不上，软件没有用它。')
            dest = target / 'build' / 'Release'
            dest.mkdir(parents=True, exist_ok=True)
            with t.extractfile(natives[0]) as src, open(dest / 'better_sqlite3.node', 'wb') as dst:
                shutil.copyfileobj(src, dst)
        drop(archive)
        probe = "const D=require(process.argv[1]);const d=new D(':memory:');d.prepare('select 1').get();d.close();"
        code, _ = self.run([str(node), '-e', probe, str(target)], wait=60)
        if code != 0:
            raise Failed('blocked', 'MiniMax Code 的一个组件起不来，可能被杀毒软件拦下了。')

    def ffmpeg(self):
        """ffmpeg、ffprobe 和它们的许可、说明：一个一个下（国内镜像优先），压缩包和解开后的程序都按写死的 SHA256 核对。"""
        self.total += sum(spec[2] for spec in FFMPEG.values())
        self.progress(force=True)
        built = self.staging / 'ffmpeg'
        built.mkdir()
        got = {}
        for name, (remote, sha, size, inner) in FFMPEG.items():
            got[name] = (self.shipped_copy(remote, self.staging / remote, size, sha)
                         or self.fetch([base + remote for base in FFMPEG_BASES], self.staging / remote, size=size))
            self.verify(got[name], sha256=sha)
        self.say(stage='install')
        for name, (remote, sha, size, inner) in FFMPEG.items():
            if remote.endswith('.tar.xz'):   # 苹果的：压缩包对过校验值，只取里面那两个程序
                with tarfile.open(got[name], 'r:xz') as pack:
                    for member in pack:
                        tool = Path(member.name).name
                        if member.isfile() and tool in (FF, FP):
                            with pack.extractfile(member) as src, open(built / tool, 'wb') as dst:
                                shutil.copyfileobj(src, dst, 1024 * 1024)
                            os.chmod(built / tool, 0o755)
                for note in FFMPEG_NOTES:
                    if (ROOT / note).is_file():
                        shutil.copyfile(ROOT / note, built / Path(note).name)
            elif inner:
                with gzip.open(got[name], 'rb') as src, open(built / name, 'wb') as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                self.verify(built / name, sha256=inner)
            else:
                shutil.copyfile(got[name], built / name)
            drop(got[name])
        version = self.try_run([str(built / FF)], flag='-version')
        self.try_run([str(built / FP)], flag='-version')
        self.place(built, 'ffmpeg')
        return version

    # ---- 本机转写 ----
    def asr(self):
        """本机转写：运行库从 PyPI 的轮子里取三个文件，模型和停顿检测各下各的，全部按写死的 SHA256 核对；装好前拿一小段声音真转一次。"""
        spec = ASR
        partial = self.root / '.partial' / 'asr'
        if POSIX:
            script = ROOT / 'plugins' / 'material' / 'local_asr.py'
            if not MAC or not script.is_file() or 'dylib' not in script.read_text(encoding='utf-8'):   # 转写那一头还只认 Windows 的运行库：不白下 240 兆
                raise Failed('unsupported', MAC_WORDS['notyet'].replace('{title}', self.title))
            if not MAC_ARM:
                raise Failed('unsupported', MAC_WORDS['intel'].replace('{title}', self.title))
        # ARM 处理器的 Windows：有 ARM64 那一份就装那一份；没有就一个字节都不下，明说这台装不了、不装也能开工
        if native_arm64():
            if not spec.get('arm64'):
                raise Failed('unsupported', ASR_WORDS['arm'](self.title))
            spec = dict(spec, wheel=spec['arm64']['wheel'], inner=spec['arm64']['inner'])
        self.total += spec['wheel']['size'] + sum(v[0] for v in spec['files'].values())
        self.progress(force=True)
        try:
            built = self.staging / 'asr'
            (built / 'sense-voice').mkdir(parents=True)
            wheel = (self.shipped_copy(spec['wheel']['name'], self.staging / spec['wheel']['name'], spec['wheel']['size'], spec['wheel']['sha256'])
                     or self.fetch(spec['wheel']['urls'], self.staging / spec['wheel']['name'], size=spec['wheel']['size']))
            self.verify(wheel, sha256=spec['wheel']['sha256'])
            for rel, (size, sha, urls) in spec['files'].items():
                dest = built / rel
                if self.shipped_copy(Path(rel).name, dest, size, sha):
                    continue
                if rel == spec['big']:   # 大的这个：半截文件放在临时文件夹外面，进程重开也接着下
                    self.old_partial(partial)
                    partial.mkdir(parents=True, exist_ok=True)
                    part = self.fetch(urls, partial / (Path(rel).name + '.part'), size=size, resume=True)
                    self.verify(part, sha256=sha)
                    os.replace(part, dest)
                else:
                    self.verify(self.fetch(urls, dest, size=size), sha256=sha)
            self.say(stage='install')
            with zipfile.ZipFile(wheel) as z:
                for name, (inside, sha) in spec['inner'].items():
                    with z.open(inside) as src, open(built / name, 'wb') as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
                    self.verify(built / name, sha256=sha)
            drop(wheel)
            (built / 'NOTICE.txt').write_text(spec['notice'], encoding='utf-8', newline='\n')
            got = self.probe(built)
            self.place(built, 'asr')
        except Cancelled:
            remove(partial.parent)   # 用户自己叫停的：半截的也不留
            raise
        except Failed as e:
            if e.code == 'disk':
                remove(partial.parent)
            elif getattr(e, 'keep', False):   # 杀毒软件拦了：下好的大模型挪回半截文件那里，放行以后再装一次不用重下
                try:
                    partial.mkdir(parents=True, exist_ok=True)
                    os.replace(built / spec['big'], partial / (Path(spec['big']).name + '.part'))
                except OSError:
                    pass
            raise
        remove(partial.parent)
        return got

    @staticmethod
    def old_partial(partial):
        """上一次留下的半截下载放了好几天就不要了（那份文件可能已经对不上现在要的版本）。"""
        try:
            if partial.is_dir() and time.time() - partial.stat().st_mtime > PARTIAL_DAYS * 86400:
                remove(partial)
        except OSError:
            pass

    def probe(self, built):
        """装好前验一遍：拿一小段声音真转一次，转得出话才算数。电脑上找不到 ffmpeg 时转不了，退一步只验程序和模型读得进来。回版本说明。"""
        script = ROOT / 'plugins' / 'material' / 'local_asr.py'
        if not script.is_file() or not PROBE_WAV.is_file():
            raise Failed('unknown', ASR_WORDS['incomplete'](self.title))
        env = dict(os.environ)
        key = next((k for k in env if k.upper() == 'PATH'), 'PATH')
        env[key] = os.pathsep.join([env.get(key, ''), str(self.root / 'ffmpeg')])
        env.pop('CREATOR_TRANSCRIBE_MODE', None)
        have_ffmpeg = shutil.which('ffmpeg', path=env[key]) is not None
        out = self.staging / 'probe-out'
        if have_ffmpeg:
            argv = [sys.executable, '-B', str(script), str(PROBE_WAV), str(out), '--dir', str(built), '--threads', '2']
        else:
            code = ('import sys; sys.path.insert(0, sys.argv[1]); import local_asr; from pathlib import Path;'
                    'e = local_asr.Engine(Path(sys.argv[2]), 1); e.close()')
            argv = [sys.executable, '-B', '-c', code, str(script.parent), str(built)]
        self.guard = {name: built / name for name in ASR['inner'] if (built / name).is_file()}   # 试转前已经在的运行库（被杀毒软件删了就看得出）
        kind, ffmpeg = self.probe_once(argv, env, key, out, have_ffmpeg)
        # 用的不是软件自己装的 ffmpeg（用户电脑上另有一份排在 PATH 前面），而且抽不出声音或转出来的字不对：换软件自己那一份再试一次
        mine = self.root / 'ffmpeg'
        if kind in ('probeMedia', 'probeMismatch', 'probeEmpty') and (mine / FF).is_file() and ffmpeg and Path(ffmpeg).parent != mine:
            env[key] = os.pathsep.join([str(mine), env.get(key, '')])
            kind, ffmpeg = self.probe_once(argv, env, key, out, have_ffmpeg)
        if kind:
            self.probe_failed(kind)
        self.probe_note(ok=True)
        return 'sherpa-onnx ' + ASR['version']

    def probe_once(self, argv, env, key, out, have_ffmpeg):
        """跑一次试转，回 (没过的原因或 None, 用的 ffmpeg)；每次都记进试转记录。"""
        ffmpeg = shutil.which('ffmpeg', path=env[key]) if have_ffmpeg else None
        for suffix in ('.json', '.notes.json'):
            try:
                Path(str(out) + suffix).unlink()
            except OSError:
                pass
        code, text = self.run(argv, wait=240, env=env)
        heard = None
        if code != 0:
            # 试转程序自己的退出码（plugins/material/local_asr.py 的 EXIT）：30 缺文件，3 抽不出声音，31 转写程序或模型起不来，别的（起不来、被杀掉）多半是被拦
            kind = 'incomplete' if code == 30 else 'probeMedia' if code == 3 else 'probeStart' if code == 31 else 'blocked'
            # 起不来的那两种里，系统报拒绝访问、文件被占用、有病毒，或者试转前还在的运行库没了：单独认成杀毒软件拦了
            gone = [n for n, p in (getattr(self, 'guard', None) or {}).items() if not p.is_file()]
            if kind in ('probeStart', 'blocked') and (gone or AV_TEXT.search(str(text or ''))):
                kind = 'antivirus'
        elif have_ffmpeg:
            try:
                heard = ''.join(r.get('text', '') for r in json.loads(Path(str(out) + '.json').read_text(encoding='utf-8')))
            except (OSError, ValueError):
                heard = ''
            kind = None if any(w in heard for w in ASR['probe']) else 'probeMismatch' if heard.strip() else 'probeEmpty'
        else:
            kind = None
        self.probe_log(code=code, ffmpeg=ffmpeg, output=text, heard=heard, kind=kind)
        return kind, ffmpeg

    def probe_log(self, **got):
        """试转记录追加一段：时间、处理器、退出码、用的 ffmpeg、程序输出最后一截、转出来的字、算成哪一种。只有这些。"""
        try:
            logs = self.root / 'logs'
            logs.mkdir(parents=True, exist_ok=True)
            path = logs / PROBE_LOG
            out = str(got.get('output') or '').strip()
            entry = json.dumps(dict(at=time.strftime('%Y-%m-%d %H:%M:%S'), machine=platform.machine(), cpu=os.environ.get('PROCESSOR_IDENTIFIER', ''),
                                    windows=platform.version(), code=got.get('code'), ffmpeg=got.get('ffmpeg'), heard=got.get('heard'),
                                    kind=got.get('kind') or 'ok', output=out[-3000:]), ensure_ascii=False)
            old = path.read_text(encoding='utf-8', errors='replace') if path.is_file() else ''
            text = old + entry + '\n'
            if len(text) > PROBE_LOG_MAX:   # 只留最后 64 KB，从一整行开头算起
                text = text[-PROBE_LOG_MAX:]
                text = text[text.find('\n') + 1:]
            path.write_text(text, encoding='utf-8')
        except OSError:
            pass   # 记不下来不挡安装

    def probe_note(self, ok):
        """这台电脑上试转连着没过几次（logs/asr-probe.json）：过了清零。"""
        path = self.root / 'logs' / 'asr-probe.json'
        try:
            prev = int(json.loads(path.read_text(encoding='utf-8')).get('failed', 0)) if path.is_file() else 0
        except (OSError, ValueError, AttributeError, TypeError):
            prev = 0
        n = 0 if ok else prev + 1
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(dict(failed=n)), encoding='utf-8')
        except OSError:
            pass
        return n

    def probe_failed(self, kind):
        n = self.probe_note(ok=False)
        if kind == 'antivirus':   # 放行就能好的事，每次都照这句说（不换成「已反复失败」）；写软件自己的程序文件夹的真实路径
            e = Failed('unknown', ASR_WORDS['antivirus'](self.title, str(self.root)))
            e.keep = True
            raise e
        if kind in ('incomplete', 'blocked'):
            raise Failed('unknown', ASR_WORDS[kind](self.title))   # 下一步已经写在话里，不用 blocked（界面会再接一句去官网下载）
        # 同一台电脑上第二次起还是没过：不再催重装，告诉用户别的办法和怎么把记录发给我们
        raise Failed('unknown', ASR_WORDS['again' if n >= 2 else kind](self.title))

    def dsh(self):
        return self.with_node(DSH, 'dsh')

    def mcode(self):
        return self.with_node(MCODE, 'mcode', extra=self.sqlite)

    # ---- 总流程 ----
    def only_one(self):
        """同一个程序同一时刻只装一份（系统持有的锁，进程没了锁就放开）：软件自己在后台准备本机转写，和引导页点「装」同时来时，
        两份往同一个半截文件里写会写坏它。拿不到回 False。"""
        if POSIX:
            import fcntl
            try:
                self.root.mkdir(parents=True, exist_ok=True)
                self.lock = open(self.root / f'.lock-{self.program}', 'a+b')
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except OSError as e:
                self.free()
                self.shut = not isinstance(e, BlockingIOError)   # 不是别人正拿着锁，是这个文件夹根本写不进去
                return False
        import msvcrt
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            owner = 'node' if self.program in ('dsh', 'mcode') else self.program
            self.lock = open(self.root / f'.lock-{owner}', 'a+b')
            self.lock.seek(0)
            msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            self.free()
            return False

    def free(self):
        lock, self.lock = getattr(self, 'lock', None), None
        if lock is not None:
            lock.close()   # 关掉就放开（同一个进程里接着装下一个也行）

    def go(self):
        if not self.only_one():
            shut = MAC and getattr(self, 'shut', False)
            self.say(stage='failed', code='blocked' if shut else 'busy', why=MAC_LOCKED.replace('{title}', ' ' + self.title).replace('{where}', str(self.root).replace(str(Path.home()), '~')) if shut else self.by_hand('busy', ''))
            return 1
        try:
            self.say(stage='download', received=0, total=None)
            self.begin()
            self.room()
            version = getattr(self, self.program)()
            try:
                from shell import onboard_host, onboard_programs
                onboard_host.WINDOW_KEY = onboard_host.WINDOW_KEY or WINDOW_KEY
                onboard_host.hand_key()
                onboard_programs.keep_bundled(self.program)
            except Exception:   # noqa: BLE001  记不下来不算没装好：接这一家时还会再记一次
                pass
            self.say(stage='done', version=version)
            return 0
        except Cancelled:
            self.say(stage='failed', code='cancelled', why='')
            return 1
        except Failed as e:
            if self.stop.is_set():
                self.say(stage='failed', code='cancelled', why='')
            else:
                self.say(stage='failed', code=e.code, why=self.by_hand(e.code, e.why))
            return 1
        except OSError as e:
            code = 'disk' if disk_full(e) else 'blocked' if blocked_error(e) else 'unknown'
            self.say(stage='failed', code=code, why=self.by_hand(code, self.no_space() if code == 'disk' else ''))
            return 1
        except Exception:   # noqa: BLE001  别的都算原因不明；不把程序原文交给用户
            self.say(stage='failed', code='unknown', why=self.by_hand('unknown', ''))
            return 1
        finally:
            self.clean()

    def by_hand(self, code, why):
        """苹果：代装没成的那几家，原因后面接上自己装的那一条命令（没网、没空间时自己装也一样不成，不说）。"""
        command = MAC_COMMANDS.get(self.program) if MAC and code not in ('offline', 'disk', 'busy') else None
        for a, b in MAC_SAY if MAC else ():
            why = why.replace(a, b)
        why = why or (MAC_WHY.get(code, '') if MAC else '')
        return why + MAC_SELF.replace('{command}', command) + (MAC_NODE if command.startswith('npm ') else '') if command else why

    def clean(self):
        if self.staging is not None:
            remove(self.staging)
        if self.made_node and not any((self.root / n).exists() for n in ('dsh', 'mcode')):
            # 这次为它装的 Node 没有别人用（装失败或取消了）：一起删，不留半截
            remove(self.root / 'node')
        self.free()


def bring_back(root):
    """上次重装换到一半就退出了：旧的一份已经挪进 .staging，正式位置空着。把它挪回去，没有网也能照常用旧的。
    正在装的那一份不碰（锁被占着）。挪不动的留着，下次再试。"""
    for name in (*TITLES, 'node'):
        final = Path(root) / name
        job = Job('dsh' if name == 'node' else name, root=root)   # Node 是 dsh 和 MiniMax Code 共用的，这两个程序装的时候拿的是同一把锁（only_one），拿一把就够
        try:
            if not os.path.lexists(final) and job.left(name, 'old') and job.only_one() and not os.path.lexists(final):
                os.replace(max(job.left(name, 'old'), key=born), final)   # 留了几份就挪最近装的那一份
        except (OSError, ValueError):   # ValueError：刚才那一份等锁的工夫被收走了
            pass
        finally:
            job.free()


def long(path):
    """Windows 上加长路径前缀，超过 260 个字的深路径（node_modules 里常有）也能解开、删掉。"""
    path = str(Path(path).resolve())
    return EXTENDED + path if os.name == 'nt' and not path.startswith('\\\\') else path


NODE_EXE = 'bin/node' if POSIX else 'node.exe'


def npm_cli(node):
    """便携 Node 自带的 npm：Windows 的压缩包在 node.exe 旁边，苹果的在上一层的 lib 里。"""
    top = Path(node).parent.parent / 'lib' if POSIX else Path(node).parent
    return top / 'node_modules' / 'npm' / 'bin' / 'npm-cli.js'


def untar(archive, dest, stop):
    """解开 .tar.gz（苹果版的包）：filter='data' 挡住写到外面去的路径和链接，留着能不能执行。"""
    dest.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive, 'r:gz') as t:
            for member in t:
                if stop.is_set():
                    raise Cancelled()
                t.extract(member, dest, filter='data')
    except tarfile.TarError:
        raise Failed('download', '下载下来的文件和官方公布的对不上，软件没有用它。') from None


def unzip(archive, dest, stop):
    """解开 zip，每一项都要落在 dest 里面（防止包里写 ../ 跑到外面）。"""
    dest.mkdir(parents=True, exist_ok=True)
    top = dest.resolve()
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            if stop.is_set():
                raise Cancelled()
            out = (dest / info.filename).resolve()
            if out != top and top not in out.parents:
                raise Failed('download', '下载下来的文件和官方公布的对不上，软件没有用它。')
            z.extract(info, long(dest))


def rmtree(path):
    """整个删掉：3.12 起用 onexc，3.11 只有 onerror（用户自己的 Python 是 3.11 时也要能删）。删不掉的只读文件先改成可写再删。"""
    if 'onexc' in inspect.signature(shutil.rmtree).parameters:
        shutil.rmtree(path, onexc=_writable)
    else:
        shutil.rmtree(path, onerror=_writable)


def drop(path):
    """删掉一个用完的中间文件；删不掉（多半是杀毒软件正在扫）就算了，最后整个临时文件夹一起删。"""
    try:
        Path(path).unlink(missing_ok=True)
    except OSError:
        pass


def settle(step, stop, tries=40):
    """换名这一步：刚试跑过的程序，杀毒软件常常还在扫、占着文件，等一会儿再试（最多二十来秒）。"""
    for i in range(tries):
        try:
            return step()
        except PermissionError:
            if i == tries - 1 or stop.is_set():
                raise
            pause(0.5)


def born(path):
    """文件夹是什么时候建的，改名不会变：同一个程序的几份旧的，最晚建的就是最后在用的那一份。"""
    s = path.stat()
    return getattr(s, 'st_birthtime', s.st_ctime)


def remove(path):
    """删掉一个文件夹或文件。杀毒软件刚扫过的文件可能还占着，等一下再试几次。"""
    path = Path(path)
    for _ in range(6):
        if not path.exists() and not path.is_symlink():
            return True
        try:
            if path.is_dir() and not path.is_symlink():
                rmtree(long(path))
            else:
                path.unlink()
        except OSError:
            pause(0.5)
    return not path.exists()


def _writable(func, path, _error):
    try:
        os.chmod(path, 0o666)
        func(path)
    except OSError:
        pass


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    cli = '--cli' in argv   # 从命令行直接装（无头模式）：不盯标准输入，输入关着也不当成主进程没了；Ctrl+C 停
    argv = [a for a in argv if a != '--cli']
    if len(argv) != 1 or argv[0] not in TITLES:
        print(json.dumps(dict(stage='failed', code='unknown', why='')))
        return 2
    try:
        from shell.process_support import contain_process
        contain_process()   # 这个进程被结束时，它起的 npm、node 一起结束
    except Exception:   # noqa: BLE001
        pass
    sys.stdout.reconfigure(encoding='utf-8')
    job = Job(argv[0])

    def watch():
        for line in sys.stdin:
            if line.strip() == 'cancel':
                break
        job.stop.set()   # 收到 cancel，或者主进程没了（标准输入被关掉）
    if not cli:
        threading.Thread(target=watch, daemon=True).start()
    try:
        return job.go()
    except KeyboardInterrupt:
        job.stop.set()
        return 1


if __name__ == '__main__':
    sys.exit(main())
