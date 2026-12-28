"""panels 的公共部分：库检查、读写图片、路径限制在项目文件夹里。图片库没装时 `need` 照实说缺什么。"""
import json
import re
import stat
from pathlib import Path

try:
    import cv2
except ImportError:
    cv2 = None
try:
    import numpy as np
except ImportError:
    np = None
try:
    from PIL import Image
except ImportError:
    Image = None

EXTS = ('.png', '.jpg', '.jpeg', '.webp', '.bmp')


class Bad(Exception):
    """给 AI 成员看的错误：写清缺什么、下一步怎么办。"""


def need():
    missing = [name for name, mod in (('opencv-python（import cv2）', cv2), ('numpy', np), ('Pillow（import PIL）', Image)) if mod is None]
    if missing:
        raise Bad('这台电脑缺少图片处理库：' + '、'.join(missing) + '。panels 只用本机图像库、不联网，请让用户先安装（pip install opencv-python numpy pillow）再重试。')


def natural_key(text):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r'(\d+)', str(text))]


def _is_link(path):
    try:
        info = Path(path).lstat()
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003   # 联接看「挂载点」标记；不看 0x400 那一位，OneDrive 占位文件也有它


def _internal(root, path):
    """落在 .creator 里（.creator/scratch 除外）：软件自己的内部文件，成员给的路径不读不写。path 是已经解析过的真实路径。"""
    try:
        parts = Path(path).relative_to(root).parts
    except ValueError:
        return False
    return bool(parts) and parts[0].lower() == '.creator' and not (len(parts) > 1 and parts[1].lower() == 'scratch')


def inside(work, rel, what='文件'):
    """项目文件夹里的相对路径，返回 (规整相对路径, 绝对路径)；绝对路径、带 .. 或指到项目外都拒绝。"""
    raw = str(rel).replace('\\', '/').strip()
    parts = [p for p in raw.split('/') if p not in ('', '.')]
    if not parts or raw.startswith('/') or re.match(r'^[A-Za-z]:', raw) or '..' in parts:
        raise Bad(f'{what}要写项目文件夹里的相对路径，比如 素材/漫画/001.jpg。你写的是 {rel!r}。项目外面的文件请先复制进项目。')
    norm = '/'.join(parts)
    if any(':' in p for p in parts):
        raise Bad(f'{norm} 里有冒号，不是普通的文件名。写项目文件夹里的相对路径，比如 素材/漫画/001.jpg。')
    root = Path(work).resolve()
    raw_path = root / norm
    if any(_is_link(p) for p in (raw_path, *raw_path.parents) if p == root or root in p.parents):
        raise Bad(f'{norm} 经过符号链接或目录联接，请放真实文件或普通文件夹。')
    path = raw_path.resolve()
    if path != root and root not in path.parents:
        raise Bad(f'{norm} 指到了项目文件夹外面，不读也不写。')
    if _internal(root, path):
        raise Bad(f'{norm} 在 .creator 里，是软件自己的内部文件，不读也不写（.creator/scratch 除外）。')
    return norm, path


def list_images(work, rel):
    """一个文件或一个文件夹，返回按自然顺序排好的 [(规整相对路径, 绝对路径)]。"""
    from . import masked
    norm, path = inside(work, rel, '图片或文件夹')
    if path.is_file():
        if path.suffix.lower() not in EXTS:
            raise Bad(f'{norm} 不是常见图片格式（支持 {" ".join(EXTS)}）。')
        masked.safe(work, path, 0, .001, '分镜', Bad)
        return [(norm, path)]
    if not path.is_dir():
        raise Bad(f'项目里找不到 {norm}。确认路径是相对项目文件夹写的，没有写错。')
    files = sorted((p for p in path.iterdir() if p.is_file() and p.suffix.lower() in EXTS and not p.name.startswith('.') and not _is_link(p)),
                   key=lambda p: natural_key(p.name))   # Mac 拷来的 ._ 资源文件、文件夹里的链接都不读
    if not files:
        raise Bad(f'{norm} 里没有图片（支持 {" ".join(EXTS)}）。')
    for p in files:
        masked.safe(work, p, 0, .001, '分镜', Bad)
    return [(f'{norm}/{p.name}', p) for p in files]


def read_image(path):
    """读成 BGR 的 uint8 数组（路径可含中文；带透明的垫白底）。读不了抛 Bad。"""
    try:
        Image.MAX_IMAGE_PIXELS = 400_000_000
        with Image.open(path) as im:
            im.load()
            if im.mode in ('RGBA', 'LA', 'PA') or (im.mode == 'P' and 'transparency' in im.info):
                im = im.convert('RGBA')
                back = Image.new('RGBA', im.size, (255, 255, 255, 255))
                back.alpha_composite(im)
                im = back
            rgb = np.asarray(im.convert('RGB'))
    except Exception as error:
        raise Bad(f'读不了图片 {Path(path).name}（{type(error).__name__}）。确认文件没有损坏、是真正的图片。') from error
    return np.ascontiguousarray(rgb[:, :, ::-1])


def write_image(path, bgr, quality=95):
    """按扩展名写图（png 不压画质，jpg 用 quality）。"""
    path = Path(path)
    ext = path.suffix.lower() or '.png'
    if ext not in EXTS:
        raise Bad(f'{path.name} 的扩展名 {path.suffix or "（没写）"} 不是图片格式，写不出来。输出文件请用 {" ".join(EXTS)} 里的一种，比如 拼页/结果.png。')
    path.parent.mkdir(parents=True, exist_ok=True)
    params = [cv2.IMWRITE_JPEG_QUALITY, int(quality)] if ext in ('.jpg', '.jpeg') else []
    try:
        ok, buf = cv2.imencode(ext, bgr, params)
    except cv2.error as error:
        raise Bad(f'写不出 {path.name}：图片库拒绝了这张图（{type(error).__name__}）。换 .png 再试，或确认图片不是空的。') from error
    if not ok:
        raise Bad(f'写不出 {path.name}，扩展名请用 .png 或 .jpg。')
    path.write_bytes(buf.tobytes())


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
