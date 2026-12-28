"""cover 插件共用的：路径检查、PSD 拒绝、尺寸与主体框解析、字体查找、子进程调用。"""
import math
import os
import re
import stat
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
WAIT = int(os.environ.get('COVER_WAIT') or 110)

IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff'}
VIDEO_EXTS = {'.mp4', '.mov', '.mkv', '.avi', '.webm', '.ts', '.m4v', '.flv', '.wmv', '.mpg', '.mpeg'}
FONT_EXTS = {'.ttf', '.otf', '.ttc'}
PSD_EXTS = {'.psd', '.psb'}

RATIO_PRESETS = {
    '16:9': (1920, 1080),
    '9:16': (1080, 1920),
    '4:3': (1440, 1080),
    '3:4': (1080, 1440),
    '1:1': (1080, 1080),
}

BOLD_ZH_FONTS = (
    'Noto Sans SC Bold (TrueType).otf',
    'NotoSansCJK-Bold.ttc',
    'SourceHanSansSC-Bold.otf',
    'SourceHanSansCN-Bold.otf',
    'msyhbd.ttc',
    'simhei.ttf',
    'Dengb.ttf',
    'PingFang.ttc',
    'Hiragino Sans GB.ttc',
)
if sys.platform == 'darwin':   # 冬青黑体每台都有、打得开；苹方在新系统上不一定有，排在后面
    BOLD_ZH_FONTS = (*BOLD_ZH_FONTS[:-2], 'Hiragino Sans GB.ttc', 'STHeiti Medium.ttc', 'PingFang.ttc', 'Songti.ttc')


class Bad(Exception):
    """照实告诉 AI 哪里不对、下一步怎么办。"""


def call(cmd, timeout=None, data=None):
    """跑一条外部命令（不弹窗口），把找不到程序和超时翻成中文说明。"""
    timeout = timeout or WAIT
    try:
        return subprocess.run(
            cmd,
            input=data,
            capture_output=True,
            timeout=timeout,
            creationflags=HIDE,
            stdin=None if data is not None else subprocess.DEVNULL,
        )
    except FileNotFoundError:
        raise Bad(f'这台电脑找不到 {cmd[0]}。处理视频帧需要 ffmpeg 和 ffprobe，装好并放进 PATH 再试。')
    except subprocess.TimeoutExpired:
        raise Bad(f'{cmd[0]} 超过 {timeout} 秒没做完，停下了。换一个时间点或确认文件没有损坏再试。')


def tail(raw):
    text = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else str(raw or '')
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    return lines[-1][:300] if lines else '（没有输出）'


def is_link(path):
    try:
        info = Path(path).lstat()
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003   # 联接看「挂载点」标记；不看 0x400 那一位，OneDrive 占位文件也有它


def internal(work_root, path):
    """落在 .creator 里（.creator/scratch 除外）：软件自己的内部文件，成员给的路径不读不写。path 是已经解析过的真实路径。"""
    try:
        parts = Path(path).relative_to(work_root).parts
    except ValueError:
        return False
    return bool(parts) and parts[0].lower() == '.creator' and not (len(parts) > 1 and parts[1].lower() == 'scratch')


def stream_name(parts):
    """路径里有冒号（盘符以外）：NTFS 的流名，不认。"""
    return any(':' in p for p in parts)


def inside(work, rel, must=True, what='文件', guess=True):
    """工作目录里的相对路径（不跟出工作目录的符号链接或目录联接）。返回 (规整相对路径, 绝对路径)。
    图片是遮挡以前取的、认不出来历的，记一句放进回话（traced），照样用。guess=False：模板、标志，认不出来历的不提。None：只核对，不问。"""
    raw = str(rel).replace('\\', '/').strip()
    parts = [p for p in raw.split('/') if p not in ('', '.')]
    if not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts:
        raise Bad(f'{what}要写项目文件夹里的相对路径，比如 素材/底图.jpg。你写的是 {rel!r}。项目外面的文件请先复制进项目。')
    norm = '/'.join(parts)
    if stream_name(parts):
        raise Bad(f'{norm} 里有冒号，不是普通的文件名。项目里的文件请写相对路径，比如 素材/底图.jpg。')
    root = Path(work).resolve()
    raw_path = root / norm
    if any(is_link(p) for p in (raw_path, *raw_path.parents) if p == root or root in p.parents):
        raise Bad(f'{norm} 包含符号链接或目录联接，请放真实文件或普通目录。')
    path = raw_path.resolve()
    if path != root and root not in path.parents:   # 别的命令正好在建这几层文件夹时，Windows 会多回一个前缀，看着像在外面：再认一次
        path = raw_path.resolve()
    if path != root and root not in path.parents:
        raise Bad(f'{norm} 指到了项目文件夹外面，不读也不写。')
    if internal(root, path):
        raise Bad(f'{norm} 在 .creator 里，是软件自己的内部文件，不读也不写（.creator/scratch 除外）。')
    if must and not path.is_file():
        raise Bad(f'项目里找不到 {norm}。确认路径是相对工作目录写的，文件名没有写错。')
    if must and guess is not None:
        from . import traced
        traced.mind(work, path, guess)
    return norm, path


def out_dir_inside(work, rel):
    """确保输出路径在工作目录内（允许尚不存在的目录或文件），返回 (规整相对路径, 绝对路径)。"""
    raw = str(rel).replace('\\', '/').strip().rstrip('/')
    parts = [p for p in raw.split('/') if p not in ('', '.')]
    if not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts:
        raise Bad(f'输出位置要写工作目录里的相对路径，比如 封面/ 或 封面/第1集。你写的是 {rel!r}。')
    norm = '/'.join(parts)
    if stream_name(parts):
        raise Bad(f'输出位置 {norm} 里有冒号，不是普通的文件名。写工作目录里的相对路径，比如 封面/第1集。')
    root = Path(work).resolve()
    raw_path = root / norm
    for p in (raw_path, *raw_path.parents):
        if p == root or root in p.parents:
            if is_link(p):
                raise Bad(f'输出路径 {norm} 经过符号链接或目录联接，请改用普通目录。')
    path = raw_path.resolve()
    if path != root and root not in path.parents:
        raise Bad(f'输出位置 {norm} 指到了工作目录外面，不能写。')
    if internal(root, path):
        raise Bad(f'输出位置 {norm} 在 .creator 里，是软件自己的内部文件夹，不能写（.creator/scratch 除外）。')
    return norm, path


def scratch_path(ctx):
    rel = Path(ctx.get('scratch') or '.creator/scratch')
    if rel != Path('.creator/headless/scratch'):
        return inside(ctx['work'], (rel / 'cover').as_posix(), must=False)[1]
    root = Path(ctx['work']).resolve()
    path = root
    for part in ('.creator', 'headless', 'scratch', 'cover'):
        path = path / part
        if is_link(path) or not path.resolve().is_relative_to(root):
            raise Bad('草稿目录含有链接，请检查路径。')
    return path


def scratch_dir(ctx):
    folder = scratch_path(ctx)
    folder.mkdir(parents=True, exist_ok=True)
    return folder


@contextmanager
def record_lock(lock):
    if is_link(lock):
        raise Bad('封面记录经过链接，请检查草稿目录。')
    with lock.open('a+b') as handle:
        handle.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def link_new(src, dst):
    """用一个还没有的名字放好 src，名字已经有了就不写。苹果上 exFAT 的移动硬盘、网络盘做不了硬链接：先占住名字，再把 src 换上去（src 就不在了）。
    不在正式名字上慢慢抄，抄到一半断了会留半截。"""
    try:
        os.link(src, dst)
    except FileExistsError:
        raise
    except OSError:
        if sys.platform != 'darwin':
            raise
        os.close(os.open(dst, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
        try:
            os.replace(src, dst)
        except BaseException:
            os.unlink(dst)
            raise


def _put(source, dest):
    if os.name == 'nt':
        source.rename(dest)  # Windows 目标已存在就失败。
    else:
        link_new(source, dest)


def kept(asked, got):
    """要的名字已经有了：说清原来那份没动、这次的叫什么。没撞名回空的。"""
    return '' if asked == got else f'{asked} 已经有了，原来那份没动，这次的存成 {got}。'


def new_file(target, writer, metadata=None):
    """先在同目录写完，再独占新名字。底图和它的裁切记录一起避让旧文件。"""
    import uuid
    from .temp_folder import TempFolder

    target.parent.mkdir(parents=True, exist_ok=True)
    with TempFolder(dir=target.parent) as folder:
        draft = Path(folder) / target.name
        result = writer(draft)
        for attempt in range(8):
            dest = target if not attempt else target.with_name(f'{target.stem}_{uuid.uuid4().hex[:8]}{target.suffix}')
            extra = dest.with_suffix('.json') if metadata else None
            if os.path.lexists(dest) or (extra and os.path.lexists(extra)):
                continue
            placed = None
            try:
                if extra:
                    note = draft.with_suffix('.json')
                    body = metadata(dest).encode('utf8')
                    note.write_bytes(body)
                    stamp = note.stat()
                    _put(note, extra)
                    placed = stamp
                _put(draft, dest)
                from . import traced
                traced.made(None, dest, '封面')
                return dest, result
            except OSError as exc:
                if (placed and extra.exists() and os.path.samestat(placed, extra.stat())
                        and extra.read_bytes() == body):
                    extra.unlink()
                if not isinstance(exc, FileExistsError):
                    raise
        raise Bad('同名文件正在写入，请换一个输出名。')


def check_not_psd(path, label='文件'):
    """遇到 PSD/PSB 文件照实说明需要先导出成带透明区域的 PNG。"""
    p = Path(path)
    if p.suffix.lower() in PSD_EXTS:
        raise Bad(f'这台电脑没有读取 PSD 工程的库，读不了「{p.name}」。请先在 Photoshop 或同类软件里把{label}导出成带透明区域的 PNG 文件，再传给本命令。')
    try:
        with open(p, 'rb') as fh:
            head = fh.read(4)
        if head == b'8BPS':
            raise Bad(f'「{p.name}」的真实格式是 PSD 工程，这台电脑读不了。请先导出成带透明区域的 PNG 文件再试。')
    except OSError:
        pass


def clean_stem(name):
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', str(name)).strip(' ._')
    return cleaned[:60] or '封面'


def color_hex(val, what='颜色'):
    if not isinstance(val, str):
        raise Bad(f'{what}要写成 #rrggbb 格式（比如 #ffd814），你写的是 {val!r}。')
    s = val.strip()
    if re.fullmatch(r'#[0-9a-fA-F]{3}', s):
        return '#' + ''.join(ch * 2 for ch in s[1:]).lower()
    if re.fullmatch(r'#[0-9a-fA-F]{6}', s):
        return s.lower()
    raise Bad(f'{what}要写成 #rrggbb 格式（比如 #ffd814），你写的是 {val!r}。')


def rgb(hexcolor, alpha=255):
    c = color_hex(hexcolor)
    n = int(c[1:], 16)
    return (n >> 16 & 255, n >> 8 & 255, n & 255, int(alpha))


def parse_sizes(spec):
    """解析尺寸与比例列表（逗号或空格分隔），返回 [(宽, 高, 标签), ...]。"""
    tokens = [t.strip() for t in re.split(r'[,，\s]+', str(spec or '').strip()) if t.strip()]
    if not tokens:
        raise Bad('--sizes 不能为空，例如 1300x731,1080x1440 或 4:3,3:4。')
    out = []
    seen = set()
    for tok in tokens:
        m_wh = re.fullmatch(r'(\d{2,5})[xX×*](\d{2,5})', tok)
        if m_wh:
            w, h = int(m_wh.group(1)), int(m_wh.group(2))
            if not (64 <= w <= 8192 and 64 <= h <= 8192):
                raise Bad(f'输出尺寸 {w}x{h} 超出范围，宽高都要在 64 到 8192 像素之间。')
            if (w, h) not in seen:
                seen.add((w, h))
                out.append((w, h, f'{w}x{h}'))
            continue
        m_ratio = re.fullmatch(r'(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)', tok)
        if m_ratio:
            rw, rh = float(m_ratio.group(1)), float(m_ratio.group(2))
            if rw <= 0 or rh <= 0:
                raise Bad(f'比例 {tok} 必须大于 0。')
            if not (math.isfinite(rw) and math.isfinite(rh)) or not 1 / 128 <= rw / rh <= 128:   # 太长的数换算出来是无穷大
                raise Bad(f'比例 {tok[:20]} 写不了，宽高比要在 1:128 到 128:1 之间，写成 4:3、9:16 这样，或者直接写 宽x高。')
            key = f'{m_ratio.group(1)}:{m_ratio.group(2)}'
            if key in RATIO_PRESETS:
                w, h = RATIO_PRESETS[key]
            elif rw >= rh:
                h = 1080
                w = max(64, round(1080 * rw / rh / 2) * 2)
            else:
                w = 1080
                h = max(64, round(1080 * rh / rw / 2) * 2)
            if not (64 <= w <= 8192 and 64 <= h <= 8192):
                raise Bad(f'比例 {tok} 换算出的尺寸 {w}x{h} 超出 64 到 8192 像素范围，请直接写 宽x高。')
            if (w, h) not in seen:
                seen.add((w, h))
                out.append((w, h, f'{w}x{h}'))
            continue
        raise Bad(f'看不懂尺寸或比例「{tok}」。写成 宽x高（如 1300x731）或 比例（如 4:3、3:4），多个用逗号隔开。')
    return out


def parse_subject(spec, sw, sh):
    """解析主体位置或框：空返回 None；位置名或 x,y,w,h（像素或 0..1 比例）返回 (x, y, w, h) 像素框。"""
    if spec is None or str(spec).strip() == '':
        return None
    s = str(spec).strip().lower()
    anchors = {
        'center': (0.5, 0.5), '中': (0.5, 0.5),
        'top': (0.5, 0.25), '上': (0.5, 0.25),
        'bottom': (0.5, 0.75), '下': (0.5, 0.75),
        'left': (0.25, 0.5), '左': (0.25, 0.5),
        'right': (0.75, 0.5), '右': (0.75, 0.5),
        'tl': (0.25, 0.25), '左上': (0.25, 0.25),
        'tr': (0.75, 0.25), '右上': (0.75, 0.25),
        'bl': (0.25, 0.75), '左下': (0.25, 0.75),
        'br': (0.75, 0.75), '右下': (0.75, 0.75),
    }
    if s in anchors:
        ax, ay = anchors[s]
        bw, bh = sw * 0.2, sh * 0.2
        return (ax * sw - bw / 2, ay * sh - bh / 2, bw, bh)
    parts = [p.strip() for p in s.split(',') if p.strip()]
    if len(parts) != 4:
        raise Bad(f'看不懂 --subject 「{spec}」。写成 x,y,w,h（像素或 0 到 1 比例），或 center/top/bottom/left/right。')
    try:
        vals = [float(p) for p in parts]
    except ValueError:
        raise Bad(f'--subject 「{spec}」里的坐标必须是数字。')
    x, y, w, h = vals
    if not all(math.isfinite(v) and abs(v) <= 100000 for v in vals):
        raise Bad(f'--subject 「{spec}」里的坐标要写正常的数（像素或 0 到 1 的比例），不能是 nan、inf 或特别大的数。')
    if w <= 0 or h <= 0:
        raise Bad('--subject 的宽和高必须大于 0。')
    has_decimal = any('.' in p for p in parts)
    if (has_decimal or (w <= 1.0 and h <= 1.0)) and 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0 and w <= 1.0 and h <= 1.0:
        x, y, w, h = x * sw, y * sh, w * sw, h * sh
    if x + w <= 0 or y + h <= 0 or x >= sw or y >= sh:
        raise Bad(f'主体框 {x:.0f},{y:.0f},{w:.0f},{h:.0f} 完全落在了原图 {sw}×{sh} 外面。')
    return (x, y, w, h)


def parse_time_sec(val):
    """解析秒数或 HH:MM:SS.ms 字符串为非负浮点数秒。"""
    s = str(val).strip()
    if not s:
        raise Bad('--at 不能为空，请写秒数（如 12.5）或时分秒（如 01:23.4）。')
    if ':' in s:
        parts = s.split(':')
        if len(parts) not in (2, 3):
            raise Bad(f'时间「{val}」格式不对，写成 秒（如 12.5）或 分:秒 / 时:分:秒。')
        try:
            nums = [float(p) for p in parts]
        except ValueError:
            raise Bad(f'时间「{val}」里只能写数字和冒号。')
        if any(not math.isfinite(n) or n < 0 for n in nums):
            raise Bad(f'时间「{val}」不能为负数。')
        if len(nums) == 2:
            return nums[0] * 60 + nums[1]
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    try:
        t = float(s)
    except ValueError:
        raise Bad(f'时间「{val}」格式不对，写成秒数（如 12.5）或 时:分:秒。')
    if not math.isfinite(t) or t < 0:
        raise Bad(f'时间「{val}」不能为负数。')
    return t


def system_fonts():
    """系统字体文件夹（只读）。"""
    out = []
    if sys.platform == 'win32':
        root = os.environ.get('SystemRoot') or os.environ.get('WINDIR') or 'C:/Windows/'
        out.append(Path(root) / 'Fonts')
    elif sys.platform == 'darwin':
        out += [Path('/System/Library/Fonts'), Path('/System/Library/Fonts/Supplemental'), Path('/Library/Fonts'), *([Path(os.environ['CREATOR_USER_FONTS'])] if os.environ.get('CREATOR_USER_FONTS') else [])]   # 用户自己装的字体在哪由核心告诉（core/onmac.py 的 for_plugins）
        out += sorted(Path('/System/Library/AssetsV2').glob('com_apple_MobileAsset_Font*'))   # 苹方、楷体这些系统按需下载的，新系统放在这里，不一定有
    else:
        out += [Path('/', 'usr', 'share', 'fonts'), Path('/', 'usr', 'local', 'share', 'fonts')]
    return [p for p in out if p.is_dir()]


def project_fonts(work):
    """项目里用户自己放的字体文件（字体/ 或 素材/字体/），按粗体优先排序。"""
    root = Path(work).resolve()
    found = []
    for sub in ('字体', '素材/字体'):
        folder = root / sub
        if folder.is_dir() and not is_link(folder):
            for p in sorted(folder.iterdir()):
                if p.is_file() and p.suffix.lower() in FONT_EXTS and not is_link(p):
                    found.append(p)
    found.sort(key=lambda p: (0 if re.search(r'bold|heavy|black|粗|黑', p.stem, re.I) else 1, p.name.lower()))
    return found


def find_font(work, given=''):
    """找字体文件绝对路径：先用指定的（项目相对路径或系统字体文件名），没指定先查项目字体目录，再查系统粗黑体。"""
    if given:
        raw = str(given).replace('\\', '/').strip()
        if not raw.startswith('/') and not re.match(r'^[A-Za-z]:', raw) and '..' not in raw.split('/'):
            _, cand = inside(work, raw, must=False, what='字体文件')
            if cand.is_file():
                return cand
            for p in project_fonts(work):
                if p.name.lower() == Path(raw).name.lower():
                    return p
        target_name = Path(raw).name.lower()
        for folder in system_fonts():
            direct = folder / Path(raw).name
            if direct.is_file():
                return direct
            for p in folder.rglob('*'):
                if p.is_file() and p.name.lower() == target_name:
                    return p
        raise Bad(f'找不到字体文件「{given}」。请把字体复制进项目的 字体/ 目录并写相对路径（如 字体/xxx.ttf），或写系统字体目录里存在的文件名。')

    user_fonts = project_fonts(work)
    if user_fonts:
        return user_fonts[0]

    for name in BOLD_ZH_FONTS:
        for folder in system_fonts():
            cand = folder / name
            if cand.is_file():
                return cand
    raise Bad('这台电脑的系统字体目录里找不到可用的中文粗黑体。请把 .ttf 或 .otf 字体文件放进项目 字体/ 目录，或用 --font / 样式文件指定字体路径。')


def ratio_label(w, h):
    """简化比例显示，并识别常见近似比例。"""
    g = math.gcd(w, h)
    rw, rh = w // g, h // g
    common = ((16, 9), (9, 16), (4, 3), (3, 4), (3, 2), (2, 3), (1, 1), (21, 9))
    actual = w / h
    near = None
    for cw, ch in common:
        if abs(actual - cw / ch) / (cw / ch) < 0.015:
            near = f'{cw}:{ch}'
            break
    orient = '横版' if w > h else ('竖版' if h > w else '方图')
    exact = f'{rw}:{rh}'
    if near and near != exact:
        return f'{near}（精确 {exact}，{orient}）'
    return f'{exact}（{orient}）'
