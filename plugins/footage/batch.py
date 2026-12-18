"""同一片源的相邻取图共享解码，按源文件版本和毫秒复用已完成的帧。"""

import hashlib
import os
import subprocess
import tempfile
import time


def extract(r, movie, outputs, timeout):
    """一批最多十二个输出。只解码每组首尾之间的短窗口，远处另起输入定位。"""
    groups = []
    for ms in sorted(outputs):
        if not groups or ms - groups[-1][0] > 5000 or ms - groups[-1][-1] > 2000:
            groups.append([])
        groups[-1].append(ms)
    cmd = [r.tools()[0], '-nostdin', '-v', 'error', '-filter_complex_threads', '1']
    filters = []
    for i, group in enumerate(groups):
        start = group[0]
        cmd += [
            '-threads',
            '1',
            '-ss',
            f'{start/1000:.3f}',
            '-t',
            f'{(group[-1]-start)/1000+2:.3f}',
            '-i',
            str(movie),
        ]
        tags = ''.join(f'[s{ms}]' for ms in group)
        filters.append(f'[{i}:v:0]split={len(group)}{tags}')
        for ms in group:
            filters.append(f'[s{ms}]trim=start={(ms-start)/1000:.3f},scale=480:-2[o{ms}]')
    cmd += ['-filter_complex', ';'.join(filters)]
    for ms, out in outputs.items():
        cmd += [
            '-map',
            f'[o{ms}]',
            '-threads',
            '1',
            '-fps_mode',
            'passthrough',
            '-frames:v',
            '1',
            '-q:v',
            '4',
            str(out),
        ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=r.HIDE)
    except subprocess.TimeoutExpired:
        raise r.Bad(f'未核 {movie.name}，这批取图超时。重跑原命令会复用前面已完成的批次。') from None
    if result.returncode:
        raise r.Bad(f'未核 {movie.name}，从 {min(outputs)/1000:g} 秒起的取图失败。请核对片源和解码器。')


def version(movie):
    st = movie.stat()
    return movie, st.st_ino, st.st_size, st.st_mtime_ns


def basename(key, ms):
    return hashlib.sha256(repr((key, ms)).encode()).hexdigest()[:32]


def valid(r, path):
    if r.is_link(path) or not path.is_file() or path.stat().st_size > 8_000_000:
        return False
    try:
        with r.Image.open(path, formats=('JPEG',)) as im:
            if im.width * im.height > 4_000_000:
                return False
            im.load()
        return True
    except (OSError, ValueError, r.Image.DecompressionBombError):
        return False


def frames(r, folder, requests):
    """输出放在本次独立目录，缓存损坏、换源、原样重跑都不改上次的证据。"""
    start = time.monotonic()
    cache = folder.parent / 'footage_frames'
    if r.is_link(cache):
        raise r.Bad('取图缓存目录是链接，未核。请先移走链接。')
    cache.mkdir(exist_ok=True)
    # 每轮只列一次缓存，避免按每个时间点重复遍历整个目录。
    cached = {}
    for path in cache.glob('*_*.jpg'):
        cached.setdefault(path.stem.split('_', 1)[0], []).append(path)
    result, movies = {}, {}
    for movie, t in requests:
        ms = int(round(t * 1000))
        movies.setdefault(movie, {}).setdefault(ms, []).append(t)
    for movie, times in movies.items():
        key = version(movie)
        todo = {}
        for ms, seconds in times.items():
            name = basename(key, ms)
            out = folder / (name + '.jpg')
            for t in seconds:
                result[movie, t] = out
            for hit in cached.get(name, ()):
                if valid(r, hit):
                    data = hit.read_bytes()
                    if hit.stem == name + '_' + hashlib.sha256(data).hexdigest():
                        out.write_bytes(data)
                        break
            else:
                todo[ms] = out
        keys = sorted(todo)
        for i in range(0, len(keys), 12):
            chunk = {ms: todo[ms] for ms in keys[i : i + 12]}
            remaining = 90 - (time.monotonic() - start)
            if remaining <= 0:
                raise r.Bad('取图超过 90 秒，未核完。重跑原命令会复用已完成的批次。')
            extract(r, movie, chunk, min(60, remaining))
            if version(movie) != key:
                raise r.Bad('取图期间片源已变，未核。请重跑。')
            for ms, out in chunk.items():
                if not valid(r, out):
                    raise r.Bad(f'{movie.name} 第 {ms/1000:g} 秒取图失败，未核。请核对秒数。')
                data = out.read_bytes()
                target = cache / (out.stem + '_' + hashlib.sha256(data).hexdigest() + '.jpg')
                with tempfile.NamedTemporaryFile(dir=cache, delete=False) as tmp:
                    tmp.write(data)
                os.replace(tmp.name, target)
        if version(movie) != key:
            raise r.Bad('取图期间片源已变，未核。请重跑。')
    return result
