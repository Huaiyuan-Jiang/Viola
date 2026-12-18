"""打包：一批文件打成 zip。已经压过的（视频、图片、音频、文档）只存不再压；中文名在 Windows 和 Mac 上解开都不乱码。"""
import unicodedata
import zipfile
from pathlib import Path

from .common import Bad, inside, out_path, plain_files

# 这些格式本身已经压过，再压只会更慢、体积几乎不变。
STORED = {'.mp4', '.mov', '.mkv', '.avi', '.webm', '.m4v', '.flv', '.wmv', '.ts', '.jpg', '.jpeg', '.png', '.webp', '.gif', '.heic',
          '.zip', '.7z', '.rar', '.gz', '.mp3', '.aac', '.m4a', '.flac', '.ogg', '.opus', '.docx', '.xlsx', '.pptx', '.pdf'}
SKIP = {'.ds_store', 'thumbs.db', 'desktop.ini'}


def size_text(n):
    return f'{n / 1048576:.1f} MB' if n >= 1048576 else f'{n / 1024:.0f} KB'


def collect(work, paths, root, out_abs):
    """返回 [(绝对路径, 包里的名字)]。文件放在包的最外层，文件夹带着自己的名字和里面的层级。"""
    found, names, hidden = [], {}, 0
    if root and len(paths) == 1:
        # 只打一个文件夹，而且 --root 起的名字和它一样：不再多套一层同名文件夹。
        only = inside(work, paths[0], must=False, what='要打包的文件或文件夹', example='交付/文稿')[1]
        if only.is_dir() and unicodedata.normalize('NFC', only.name) == unicodedata.normalize('NFC', root):
            root = ''
    for p in paths:
        rel, ab = inside(work, p, must=False, what='要打包的文件或文件夹', example='交付/文稿')
        if ab.is_file():
            todo = [(ab, ab.name)]
        elif ab.is_dir():
            todo = [(f, f'{ab.name}/{f.relative_to(ab).as_posix()}') for f in plain_files(ab)]
            kept = [(f, arc) for f, arc in todo if not any(part.startswith('.') for part in f.relative_to(ab).parts)]
            hidden += len(todo) - len(kept)   # 文件夹里点开头的（生成/.gen 这类软件自己的记录：用户的原话、本机路径）不跟着发出去
            todo = kept
        else:
            raise Bad(f'项目里找不到 {rel}。确认路径是相对项目文件夹写的，名字没有写错。')
        for f, arc in todo:
            if f.resolve() == out_abs or f.name.lower() in SKIP or f.name.startswith('~$'):
                continue
            arc = unicodedata.normalize('NFC', (root + '/' if root else '') + arc)
            if arc in names:
                raise Bad(f'打包后「{arc}」会重名：{names[arc]} 和 {f} 是两个不同的文件。改名或分开打包。')
            names[arc] = f
            found.append((f, arc))
    if not found:
        raise Bad('要打包的位置里一个文件都没有，没有生成 zip。' + (f'（{hidden} 个点开头的隐藏文件没打）' if hidden else ''))
    return found, hidden


def build(work, paths, out, root):
    if not paths:
        raise Bad('用法：deliver pack 文件或文件夹… [--out 交付/名.zip] [--root 包里最外层的文件夹名]。至少写一个要打包的路径。')
    if root and ('/' in root or '\\' in root or root in ('.', '..')):
        raise Bad('--root 只写一个文件夹名，不带斜杠，比如 第1集交付。')
    rel, dest = out_path(work, out, '交付/交付包.zip')
    if dest.suffix.lower() != '.zip':
        raise Bad(f'输出要以 .zip 结尾，你写的是 {rel}。')
    files, hidden = collect(work, paths, root, dest.resolve())
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + '.part')
    stored = deflated = total = 0
    try:
        with zipfile.ZipFile(tmp, 'w', allowZip64=True) as zf:
            for f, arc in files:
                kind = zipfile.ZIP_STORED if f.suffix.lower() in STORED else zipfile.ZIP_DEFLATED
                zf.write(f, arc, compress_type=kind)
                total += f.stat().st_size
                if kind == zipfile.ZIP_STORED:
                    stored += 1
                else:
                    deflated += 1
        tmp.replace(dest)
    finally:
        if tmp.exists():
            tmp.unlink()
    size = dest.stat().st_size
    return (f'已打成 {rel}：{len(files)} 个文件，原始 {size_text(total)}，压缩包 {size_text(size)}。'
            f'其中 {stored} 个（视频、图片、音频、文档这类已压过的）只存不再压，{deflated} 个做了压缩。'
            '包里的文件名按 UTF-8 记，Windows 资源管理器和 Mac 的归档实用工具解开都不会乱码。'
            + (' 超过 30 MB，直接发飞书群发不出去，要走网盘分享。' if size > 30 * 1048576 else '')
            + (f' 文件夹里另有 {hidden} 个点开头的隐藏文件（软件自己的记录这类）没打进去；真要发哪一个，单独写它的路径。' if hidden else ''))
