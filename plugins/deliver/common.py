"""deliver 共用：错误类型、路径检查、字体查找、外部命令、时间格式。"""
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

from .new_files import publish, save_new
from .temp_folder import TempFolder

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
WAIT = int(os.environ.get('DELIVER_WAIT') or 110)
IMAGE_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tif', '.tiff'}
VIDEO_EXTS = {'.mp4', '.mov', '.mkv', '.avi', '.webm', '.ts', '.m4v', '.flv', '.wmv', '.mpg', '.mpeg'}
FONT_EXTS = {'.ttf', '.otf', '.ttc'}


class Bad(Exception):
    """照实告诉 AI 哪里不对、下一步怎么办。"""


def copy_new(src, path):
    with TempFolder(dir=path.parent) as stage:
        tmp = Path(stage) / path.name
        if src.is_dir():
            shutil.copytree(src, tmp, ignore=lambda here, names: [n for n in names if _is_link(Path(here) / n)])
        else:
            shutil.copy2(src, tmp)
        return publish(tmp, path)


def missing_lib(name, what):
    return Bad(f'这台电脑没装 Python 库 {name}，{what}做不了。装上 {name} 再试；没有它之前别的 deliver 命令照常能用。')


def call(cmd, timeout=None):
    """跑一条外部命令（不弹窗口），把找不到程序和超时翻成中文说明。"""
    timeout = timeout or WAIT
    try:
        return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=HIDE, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise Bad(f'这台电脑找不到 {cmd[0]}。装好 ffmpeg（含 ffprobe）并放进 PATH 再试。')
    except subprocess.TimeoutExpired:
        raise Bad(f'{cmd[0]} 超过 {timeout} 秒没做完，停下了。换小一点的文件，或确认文件没有损坏再试。')


def loose(path):
    """是不是 ts、mpg 这一类：里面没有跳转用的目录，跳过去靠估。看内容认，不看名字，下载来的常有内容是 ts、名字叫 .mp4 的；读不到内容才看名字。"""
    try:
        with open(path, 'rb') as f:
            head = f.read(2048)
    except OSError:
        head = b''
    if len(head) < 1024:
        return str(path).lower().endswith(('.ts', '.mts', '.m2ts', '.m2t', '.mpg', '.mpeg', '.vob'))
    return head[:3] == b'\0\0\1' or any(all(head[k + n * i] == 0x47 for i in range(5)) for n in (188, 192, 204) for k in range(n))


def hear_from(path, at, length=None):
    """从第 at 秒起读声音（给了 length 就只读这么多秒）：(写在 -i 前面的参数, 接在滤镜最前面的一截)，出来第 0 秒就是 at。
    新版 ffmpeg（9.0.2 量过）跳过去以后，解出来的第一包声音是丢掉的（AAC 最多二十几毫秒），起点正好落在那一包里，读到的就从后面开始。
    所以早跳 1 秒再按样本截准；不到 1.2 秒的从头读，不写 -ss（连 -ss 0 都会丢）。多出来的 0.2 秒是给带 B 帧的 flv 留的：跳到离开头太近的地方，ffmpeg 会错跳到一两秒以后。
    1 秒在什么采样率下都是整数个样本，截出来和直接跳落在同一个样本上。"""
    at = max(0.0, round(at, 6))
    if loose(path):   # 这一类照旧直接跳：不丢第一包；从头读的话，ffmpeg 会把第一声当成第 0 秒
        seek, skip = ['-ss', f'{at:.6f}'], 0.0
    else:
        seek, skip = (['-ss', f'{at - 1:.6f}'], 1.0) if at > 1.2 else ([], at)
    until = '' if length is None else f':end={skip + length:.6f}'
    return seek, f'atrim=start={skip:.6f}{until},asetpts=PTS-round({skip:.6f}*SR)'


def tail(raw):
    text = raw.decode('utf-8', 'replace') if isinstance(raw, bytes) else str(raw or '')
    lines = [x.strip() for x in text.strip().splitlines() if x.strip()]
    return lines[-1][:300] if lines else '（没有输出）'


def _is_link(path):
    try:
        info = Path(path).lstat()
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0))


def _split(rel, what, example):
    raw = str(rel).replace(chr(92), '/').strip()
    parts = [p for p in raw.split('/') if p not in ('', '.')]
    if not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts:
        raise Bad(f'{what}要写项目文件夹里的相对路径，比如 {example}。你写的是 {rel!r}。项目外面的文件请先复制进项目。')
    return '/'.join(parts)


def plain_files(top):
    """文件夹里的普通文件（排序）：不进符号链接和目录联接，也不收链接文件，免得把项目外的东西静默打进包里。"""
    top = Path(top)
    found = []
    for folder, dirs, files in os.walk(top):
        dirs[:] = sorted(d for d in dirs if not _is_link(Path(folder) / d))
        found += [Path(folder) / n for n in sorted(files) if not _is_link(Path(folder) / n)]
    return found


def timeline_rel(work, rel):
    """成员常只写集名（第1集），这里补成 时间线/第1集.json；写了路径或后缀的原样用。"""
    text = str(rel or '').strip()
    if text and '/' not in text and chr(92) not in text and not text.lower().endswith('.json') and (Path(work) / '时间线' / f'{text}.json').is_file():
        return f'时间线/{text}.json'
    return rel


def _internal(parts):
    """落在 .creator 里（.creator/scratch 除外）：软件自己的内部文件，成员给的路径不读不写。"""
    return bool(parts) and parts[0].lower() == '.creator' and not (len(parts) > 1 and parts[1].lower() == 'scratch')


def inside(work, rel, must=True, what='文件', example='素材/图.jpg', folder=False):
    """项目文件夹里的相对路径（不跟出文件夹的链接）。返回 (规整相对路径, 绝对路径)。"""
    norm = _split(rel, what, example)
    root = Path(work).resolve()
    raw_path = root / norm
    if any(_is_link(p) for p in (raw_path, *raw_path.parents) if p == root or root in p.parents):
        raise Bad(f'{norm} 经过符号链接或目录联接，请放真实文件或普通目录。')
    path = raw_path.resolve()
    if path != root and root not in path.parents:
        raise Bad(f'{norm} 指到了项目文件夹外面，不读也不写。')
    if path != root and _internal(path.relative_to(root).parts):
        raise Bad(f'{norm} 在 .creator 里，是软件自己的内部文件，不读也不写（.creator/scratch 除外）。')
    if must and not (path.is_dir() if folder else path.is_file()):
        raise Bad(f'项目里找不到{"文件夹" if folder else "文件"} {norm}。确认路径是相对项目文件夹写的，名字没有写错。')
    if must and path.suffix.lower() in IMAGE_EXTS:
        from . import masked
        masked.safe(work, path, 0, .001, what, Bad)
    return norm, path


def out_path(work, out, default_rel):
    """没指定输出就用 default_rel；指定了就必须是项目里的相对路径。"""
    return inside(work, out or default_rel, must=False, what='输出位置', example='交付/文稿.docx')


def find_font(work, wanted='', bold=False):
    """项目的 字体/ 或 素材/字体/ 先找，再找系统字体目录。找不到返回 None，由调用方照实说。"""
    names = (('msyhbd.ttc', 'NotoSansCJK-Bold.ttc', 'simhei.ttf', 'Dengb.ttf', 'NotoSansSC-VF.ttf', 'Noto Sans SC Bold (TrueType).otf', 'PingFang.ttc', 'Hiragino Sans GB.ttc', 'STHeiti Medium.ttc', 'Songti.ttc', 'Arial Unicode.ttf')
             if bold else ('msyh.ttc', 'NotoSansCJK-Regular.ttc', 'simsun.ttc', 'simhei.ttf', 'Deng.ttf', 'NotoSansSC-VF.ttf', 'Noto Sans SC (TrueType).otf', 'PingFang.ttc', 'Hiragino Sans GB.ttc', 'STHeiti Medium.ttc', 'Songti.ttc', 'Arial Unicode.ttf'))
    dirs = [Path(work) / 'fonts', Path(work) / '字体', Path(work) / '素材' / '字体']
    for var in ('WINDIR', 'SystemRoot'):
        if os.environ.get(var):
            dirs.append(Path(os.environ[var]) / 'Fonts')
    dirs += [Path('/System/Library/Fonts'), Path('/System/Library/Fonts/Supplemental'), Path('/Library/Fonts'), Path.home() / 'Library' / 'Fonts', Path('/usr/share/fonts'), Path('/usr/local/share/fonts'), Path.home() / '.local' / 'share' / 'fonts']
    if wanted:   # 只认一个文件名，在上面这几个字体文件夹里找：写路径的（绝对路径、..、斜杠）不去读，免得借它读项目外面和 .creator 里的文件
        if wanted != Path(wanted).name or '\\' in wanted or '/' in wanted or wanted in ('.', '..') or ':' in wanted:
            return None
        for d in dirs:
            p = d / wanted
            if p.is_file() and not _is_link(p):
                return p
            if os.name != 'nt' and d.is_dir():
                hit = next((q for q in d.rglob(wanted) if q.is_file() and not _is_link(q)), None)
                if hit:
                    return hit
        return None
    for n in names:
        for d in dirs:
            if d.is_dir() and (d / n).is_file():
                return d / n
    if os.name != 'nt':
        for n in names:
            for d in dirs:
                if d.is_dir():
                    hit = next((q for q in d.rglob(n) if q.is_file()), None)
                    if hit:
                        return hit
        try:
            pat = 'sans-serif:lang=zh:weight=bold' if bold else 'sans-serif:lang=zh'
            r = subprocess.run(['fc-match', '-f', '%{file}', pat], capture_output=True, text=True, timeout=5)
            cand = Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None
            if cand and cand.is_file():
                return cand
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def stamp(sec):
    """秒 -> 0:02.56 这样的写法。"""
    sec = max(0.0, float(sec))
    m, s = divmod(round(sec * 100) / 100, 60)
    return f'{int(m)}:{s:05.2f}'


def probe_video(path):
    """用 ffprobe 读宽、高、帧率（数）、时长（秒）。读不出就抛 Bad。"""
    import json
    done = call(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height,sample_aspect_ratio,r_frame_rate,duration:format=duration', '-of', 'json', str(path)], timeout=30)
    if done.returncode:
        raise Bad(f'ffprobe 读不出「{Path(path).name}」：{tail(done.stderr)}')
    try:
        info = json.loads(done.stdout.decode('utf-8', 'replace'))
    except ValueError:
        info = {}
    st = (info.get('streams') or [{}])[0]
    if not st.get('width'):
        raise Bad(f'「{Path(path).name}」里没有可读的视频画面。')
    a, _, b = str(st.get('r_frame_rate') or '0/1').partition('/')
    fps = float(a) / float(b or 1) if float(b or 1) else 0.0
    dur = float(st.get('duration') or (info.get('format') or {}).get('duration') or 0)
    return {'width': int(st['width']), 'height': int(st['height']), 'fps': fps, 'duration': dur,
            'sample_aspect_ratio': st.get('sample_aspect_ratio')}


def grab_frame(video, sec, dest):
    """取视频里 sec 秒处的一帧存成图（只解一帧，不编码视频）。"""
    done = call(['ffmpeg', '-v', 'error', '-y', '-dts_delta_threshold', '1000000', '-ss', f'{max(0.0, sec):.3f}', '-i', str(video), '-frames:v', '1', '-q:v', '2', str(dest)], timeout=60)
    if done.returncode or not Path(dest).is_file():
        raise Bad(f'从「{Path(video).name}」取 {sec:.2f} 秒处的画面失败：{tail(done.stderr)}。时间可能超过了视频长度。')


def scratch_dir(ctx):
    root = Path(ctx['work']).resolve()
    rel = str(ctx.get('scratch') or '.creator/scratch').replace(chr(92), '/').strip('/')
    folder = (root / rel / 'deliver').resolve()
    if root not in folder.parents:
        folder = root / '.creator' / 'scratch' / 'deliver'
    folder.mkdir(parents=True, exist_ok=True)
    return folder
