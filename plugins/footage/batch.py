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
            '-dts_delta_threshold',
            '1000000',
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
    result = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=r.HIDE)
    if result.returncode:
        raise r.Bad(f'未核 {movie.name}，从 {min(outputs)/1000:g} 秒起的取图失败。请核对片源和解码器。')


def version(movie):
    st = movie.stat()
    return movie, st.st_ino, st.st_size, st.st_mtime_ns


def changed(movie):
    # Windows 的 st_ctime 只记创建时间，另读系统记录的文件更改时间。
    if os.name != 'nt':
        return movie.stat().st_ctime_ns
    import ctypes
    import msvcrt
    with movie.open('rb') as f:
        info = (ctypes.c_longlong * 5)()
        handle = ctypes.c_void_p(msvcrt.get_osfhandle(f.fileno()))
        if ctypes.windll.kernel32.GetFileInformationByHandleEx(handle, 0, ctypes.byref(info), ctypes.sizeof(info)) and info[3]:
            return info[3]
        return hashlib.file_digest(f, 'sha256').hexdigest()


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


STILLS = 'footage_stills'


def _save_still(r, pool, data):
    # 证据独立于可清空的解码缓存。按内容命名，已有文件逐字节核实，不覆盖。
    path = pool / (hashlib.sha256(data).hexdigest() + '.jpg')
    if not path.exists():
        with tempfile.NamedTemporaryFile(dir=pool, delete=False) as tmp:
            tmp.write(data)
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            pass
        except OSError:
            # 不支持硬链接的盘仍能保存。独占创建，避免写进已有凭据。
            try:
                with path.open('xb') as out:
                    out.write(data)
            except FileExistsError:
                pass
        finally:
            os.unlink(tmp.name)
    if r.is_link(path) or not path.is_file() or path.stat().st_size != len(data) or path.read_bytes() != data:
        raise r.Bad('核对单帧文件损坏或是链接，未核。请移走该文件再核。')
    return path


def shown(r, work, folder, requests):
    """核对页上的原片帧都从这里取：先按实际会解出来的那一帧核遮挡，打过码的换成遮好的那份。键还是原来问的（原片, 秒）。"""
    ff, picked = r.tools()[0], {}
    for movie, t in dict.fromkeys(requests):
        # 取图按毫秒合并，遮挡也按同一个毫秒核。
        film, at, _ = r.masked.still(work, movie, round(t * 1000) / 1000, '核对素材', r.Bad, ff)
        picked[movie, t] = (work / film, at)
    made = frames(r, folder, picked.values())
    return {key: made[pair] for key, pair in picked.items()}


def frames(r, folder, requests):
    """核对页各自保存，单帧按内容共用。缓存损坏、换源、原样重跑都不改上次的证据。"""
    start = time.monotonic()
    pool = folder.parent / STILLS
    if r.is_link(pool):
        raise r.Bad('核对单帧目录是链接，未核。请移走链接。')
    pool.mkdir(exist_ok=True)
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
        key = version(movie), changed(movie)
        todo = {}
        for ms, seconds in times.items():
            name = basename(key, ms)
            out = folder / (name + '.jpg')
            for hit in cached.get(name, ()):
                if valid(r, hit):
                    data = hit.read_bytes()
                    if hit.stem == name + '_' + hashlib.sha256(data).hexdigest():
                        still = _save_still(r, pool, data)
                        for t in seconds:
                            result[movie, t] = still
                        break
            else:
                todo[ms] = out
        keys = sorted(todo)
        i, size = 0, 12
        while i < len(keys):
            chunk = {ms: todo[ms] for ms in keys[i : i + size]}
            remaining = 90 - (time.monotonic() - start)
            if remaining <= 0:
                raise r.Bad('取图超过 90 秒，未核完。重跑原命令会复用已完成的批次。')
            try:
                extract(r, movie, chunk, min(60, remaining))
            except subprocess.TimeoutExpired:
                if len(chunk) == 1:
                    raise r.Bad(f'未核 {movie.name}，第 {keys[i]/1000:g} 秒单张取图超时。请检查片源，重跑可复用已完成的图。') from None
                for out in chunk.values():
                    out.unlink(missing_ok=True)
                size = 1
                continue
            i += len(chunk)
            if (version(movie), changed(movie)) != key:
                raise r.Bad('取图期间片源已变，未核。请重跑。')
            for ms, out in chunk.items():
                if not valid(r, out):
                    raise r.Bad(f'{movie.name} 第 {ms/1000:g} 秒取图失败，未核。请核对秒数。')
                data = out.read_bytes()
                target = cache / (out.stem + '_' + hashlib.sha256(data).hexdigest() + '.jpg')
                with tempfile.NamedTemporaryFile(dir=cache, delete=False) as tmp:
                    tmp.write(data)
                os.replace(tmp.name, target)
                still = _save_still(r, pool, data)
                for t in times[ms]:
                    result[movie, t] = still
                out.unlink()
        if (version(movie), changed(movie)) != key:
            raise r.Bad('取图期间片源已变，未核。请重跑。')
    return result
