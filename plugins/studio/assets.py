"""给成员和桌面显示同一份可选草稿文件清单。"""
import os
import stat
import sys

from . import workspace as w

EXTENSIONS = set((
    'wmv ssa mp4 mkv mov avi webm mxf mts mpg mpeg m4v flv ts wav wave mp3 m4a aac flac ogg opus aif aiff wma '
    'png jpg jpeg bmp tiff tif gif webp avif heic exr svg txt md srt vtt ass csv json pdf docx xlsx pptx '
    'psd blend glb gltf obj fbx xml fcpxml edl otio'
).split())


def stamp(file):
    st = file.stat()
    return w.digest([st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns])


def visible(rel):
    if not isinstance(rel, str) or len(rel) > 400 or ':' in rel or '\\' in rel:
        return False
    return all(p and not p.startswith('.') and p == p.rstrip(' .') and '\0' not in p for p in rel.split('/'))


def imported_media(folder):
    # 外接片源是用户已接入的只读素材。只核对项目里的文件及标识，不追随清单中的源路径。
    book = w.safe(folder, '.creator', '外接片源.json')
    if not book.is_file():
        return {}
    rows = w.read(book, 32*1024*1024).get('files', [])
    return {r['rel']: (r['dev'], r['ino']) for r in rows if isinstance(r, dict)
            and r.get('how') == 'link' and isinstance(r.get('rel'),str) and 'dev' in r and 'ino' in r}


def imported(path, identity):
    st = path.stat()
    readonly = (bool(getattr(st,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_READONLY) if os.name == 'nt'
                else not st.st_mode & stat.S_IWUSR)
    return readonly and path.suffix.lower()[1:] in set(
        'mp4 mov mkv webm avi m4v mts ts flv wmv mp3 wav m4a aac flac ogg opus wma '
        'png jpg jpeg webp bmp gif tif tiff srt ass ssa vtt heic mxf'.split()
    ) and ((st.st_dev, st.st_ino) == identity or sys.platform == 'darwin' and bool(identity) and st.st_ino == identity[1])   # 苹果的卷号每次开机都可能换


def walk(folder, inputs=None, media=None):
    wanted = None
    if inputs is not None:
        if not isinstance(inputs, list) or len(inputs) > 1000 or not all(visible(r) for r in inputs):
            raise ValueError
        wanted = set(inputs)
        for rel in wanted:
            if not w.safe(folder, rel).exists():
                raise ValueError
    stack = [folder]
    while stack:
        here = stack.pop()
        if w.safe(folder, here.relative_to(folder)) != here:
            raise ValueError
        for path in here.iterdir():
            rel = path.relative_to(folder).as_posix()
            if not visible(rel) or sys.platform == 'darwin' and rel == '原片备份' or path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
                continue
            if wanted is not None and not any(rel == r or rel.startswith(r+'/') or r.startswith(rel+'/') for r in wanted):
                continue
            if path.is_dir():
                if path.name not in ('node_modules', '__pycache__') and not (path/'.creator').exists():
                    stack.append(path)
                continue
            if not path.is_file() or path.suffix.lower()[1:] not in EXTENSIONS:
                continue
            if path.stat().st_nlink != 1 and not (media and imported(path, media.get(rel))):
                continue
            if not w.show(path.name) or path.name.lower() in {'credentials.json', 'secrets.json', 'cookies.txt', 'cookies.json', 'token.json'}:
                continue
            yield rel, w.safe(folder, rel)


def changes(work, key, folder):
    before = w.read(w.private(work, 'base', key+'.json'), 64*1024*1024)
    for rel, path in walk(folder):
        version = stamp(path)
        if before.get(rel) != version:
            yield dict(path=rel, size=path.stat().st_size, version=version)
