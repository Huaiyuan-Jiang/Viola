"""打苹果包时要用的几条规则：哪些东西不随包、哪些文件按文字查、什么样的字像密钥。

检出里没有 tools/release_check.py 时，tools/make_release_mac.py 用这一份。名字和用法跟它一样，随包不随包的几条要一字不差，
不然苹果包和 Windows 包带的东西不一样。
"""
import fnmatch
import os
from pathlib import Path

RUNTIME = 'runtime/python'
LOCAL_TERMS = '词表'
# ReportLab 轮子自带的 16 个 Type1 字体，查不到能再分发，不带
UNSHIPPED = tuple(f'{RUNTIME}/Lib/site-packages/reportlab/fonts/{name}.pfb' for name in (
    '_a______', '_ab_____', '_abi____', '_ai_____', '_eb_____', '_ebi____', '_ei_____', '_er_____',
    'cob_____', 'cobo____', 'com_____', 'coo_____', 'sy______', 'zd______', 'zx______', 'zy______'))
INTERNAL_PATHS = ('.git', '.git/*', '*/__pycache__/*', '*.pyc', '*.log', '*.local.json', '*.pem', 'HANDOFF*', '*/HANDOFF*', 'tests/*')
DEV_PLACES = ()
KEY_PATTERNS = (r'sk-(?:ant-|proj-|cp-|api-)?[A-Za-z0-9_-]{24,}', r'AIza[0-9A-Za-z_-]{35}', r'gh[pousr]_[A-Za-z0-9]{36}', r'github_pat_[A-Za-z0-9_]{22,}',
                r'AKIA[0-9A-Z]{16}', r'xox[baprs]-[A-Za-z0-9-]{10,}', r'-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----')
SKIP_SUFFIX = {'.pyc', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.mp4', '.wav', '.mp3', '.zip', '.ico', '.icns', '.pdf', '.exe', '.dll', '.pak',
               '.woff', '.woff2', '.ttf', '.otf', '.onnx', '.bin', '.dat', '.node', '.so', '.dylib', '.wasm'}


def walk(root):
    """root 下的每个文件：(相对路径, 位置)。链接不跟进去。"""
    root = Path(root)
    for folder, dirs, names in os.walk(root):
        dirs.sort()
        for name in sorted(names):
            path = Path(folder) / name
            yield path.relative_to(root).as_posix(), path


def runtime_extra(rel):
    """自带 Python 里用不到、不随包的：NumPy 的自测文件（许可文件照带）。"""
    site = RUNTIME + '/Lib/site-packages/'
    if not rel.startswith(site):
        return False
    path = Path(rel[len(site):])
    return path.parts[0] == 'numpy' and 'tests' in path.parts[1:-1] and not path.name.lower().startswith(('license', 'copying', 'notice'))


def scannable(rel, path):
    """要按文字查的文件：图片、字体、程序这类二进制不查。"""
    return path.suffix.lower() not in SKIP_SUFFIX and '/node_modules/' not in '/' + rel and not rel.startswith(RUNTIME + '/')


def internal(root):
    """放进包的源码里不该有的文件，一条一句。"""
    return [f'不该带：{rel}' for rel, _ in walk(root) if any(fnmatch.fnmatchcase(rel, p) for p in INTERNAL_PATHS)]


def private(root, terms=None, notes=None):
    raise RuntimeError('按词表查要用 tools/release_check.py，这个检出里没有它。')


def load_terms(path=None, root=None):
    """词表是可选的一道，没有 tools/release_check.py 就不查：回 False。"""
    return private(root) if path else False
