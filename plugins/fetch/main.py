"""fetch：把网上的素材取进工作目录的 素材/：yt-dlp 认得的公开视频站、图片视频音频压缩包的直链、一批网址。"""
import argparse
import json
import re
import uuid
import time
from pathlib import Path

from . import net, ytdlp
from .common import Bad, checked_folder, human_size, safe_url

USAGE = ('用法：fetch 网址 [--audio] [--max-mb 数] [--approved]；fetch probe 网址（只看能不能取、是什么，不下）；'
         'fetch batch 清单文件或几个网址（一批，逐个报成没成）。--audio 只要声音；--max-mb 直链文件的大小上限（默认 1024）；'
         '--approved 是用户已经同意下整部影视作品时才加。例如 fetch https://www.bilibili.com/video/BV1xx411c7mD')
BUDGET = 100   # 一次调用最多等这么多秒，没下完的交给后台
BATCH_MOST = 50
PENDING = '.creator/scratch/fetch'
TTL = 24 * 3600


def pending(work, urls=None, ident=None):
    folder = checked_folder(work, PENDING)
    for f in folder.glob('*.json'):
        if re.fullmatch('[0-9a-f]{32}', f.stem) and f.lstat().st_mtime < time.time() - TTL:
            f.unlink(missing_ok=True)
    if urls is not None:
        ident = uuid.uuid4().hex
        path = folder / (ident + '.json')
        with path.open('x', encoding='utf8') as stream:
            json.dump(urls, stream)
        return ident
    if re.fullmatch('[0-9a-f]{32}', ident):
        path = folder / (ident + '.json')
        try:
            if not path.is_symlink() and path.stat().st_nlink == 1 and path.stat().st_mtime >= time.time() - TTL:
                data = json.loads(path.read_bytes())
                if (isinstance(data, list) and 0 < len(data) <= BATCH_MOST and
                        all(isinstance(u, str) and u.lower().startswith(('https://', 'http://')) for u in data)):
                    return path, data
        except (OSError, ValueError, RecursionError):
            pass
    raise Bad('待取记录不存在、已过期或读不出来，请重新提交网址。')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'参数写法不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='fetch', add_help=False)
    p.add_argument('items', nargs='+')
    p.add_argument('--audio', action='store_true')
    p.add_argument('--approved', action='store_true')
    p.add_argument('--max-mb', type=int, default=net.DEFAULT_MB)
    return p


def flags(a):
    return ''.join([' --audio' if a.audio else '', ' --approved' if a.approved else '',
                    f' --max-mb {a.max_mb}' if a.max_mb != net.DEFAULT_MB else ''])


def fetch_one(url, work, a, deadline):
    """取一个网址。返回 (状态, 文件列表, 说明)：状态是 ok、have（本来就有）、later（没取完，下回接着）、fail。"""
    try:
        url = ytdlp.checked_url(url)
        kind = ytdlp.kind(url)
        if kind == 'file':
            return from_file(url, work, a, deadline)
        timeout = None if deadline is None else max(1.0, deadline - time.monotonic())
        code, files, said = ytdlp.download(url, work, audio=a.audio, timeout=timeout, approved=a.approved)
        if code is None:
            return 'later', [], ''
        if code == 0 and files:
            return 'ok', files, ''
        if kind == 'page' and ytdlp.unsupported(said):   # 不是 yt-dlp 认得的视频页：也许是没写扩展名的文件地址
            try:
                return from_file(url, work, a, deadline)
            except Bad as error:
                if str(error) == net.PAGE_TEXT:
                    return 'fail', [], 'yt-dlp 不认这个网址，直接当文件取也不行。' + net.PAGE_TEXT
                raise
        return 'fail', [], ytdlp.explain(said, url)
    except Bad as error:
        return 'fail', [], str(error)
    except OSError as error:
        return 'fail', [], f'yt-dlp 起不来：{error.strerror or error}。确认它装好了、能在命令行里运行。'


def from_file(url, work, a, deadline):
    done = net.fetch_file(url, work, max_mb=a.max_mb, deadline=deadline)
    if done['state'] == 'later':
        total = f'，共 {done["total"] >> 20} MB' if done.get('total') else ''
        return 'later', [], f'{done["why"]}，已存 {done["got"] >> 20} MB{total}'
    return done['state'], [done['file']], ''


def source_note(files):
    return '来源记录（网址、时间、标题、许可）在每个文件旁边：文件名后面加 .来源.json，交付写出处时用。'


def listed(item, work):
    """批量清单文件里的网址（一行一个，空行和 # 开头的行跳过）。清单文件必须在工作目录里。"""
    root = Path(work).resolve()
    path = (root / item).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise Bad(f'找不到清单文件 {item}（要放在工作目录里，一行一个网址）。也可以直接把几个网址写在 batch 后面。')
    urls = []
    for line in path.read_bytes().decode('utf-8-sig', 'replace').splitlines():
        line = line.strip()
        if line and not line.startswith('#'):
            urls.append(line.split()[0])
    return urls


def batch(items, work, a, deadline, resume=None):
    urls = []
    for item in items:
        for url in ([item] if item.lower().startswith(('http://', 'https://')) else listed(item, work)):
            if url not in urls:
                urls.append(url)
    if not urls:
        raise Bad('清单里没有网址。一行写一个，空行和 # 开头的行不算。')
    if len(urls) > BATCH_MOST:
        raise Bad(f'一批最多 {BATCH_MOST} 个网址，这次有 {len(urls)} 个。分成几批。')
    rows, files, waiting = [], [], []
    for index, url in enumerate(urls):
        if deadline is not None and time.monotonic() >= deadline:
            waiting = urls[index:]
            break
        status, got, said = fetch_one(url, work, a, deadline)
        if status == 'later':
            rows.append((url, status, got, said))
            waiting = urls[index:]
            break
        rows.append((url, status, got, said))
        files += got
    count = {s: sum(1 for r in rows if r[1] == s) for s in ('ok', 'have', 'fail')}
    head = (f'一共 {len(urls)} 个：下好 {count["ok"]}，本来就有 {count["have"]}，没成 {count["fail"]}' +
            (f'，没取完或没轮到 {len(waiting)}。' if waiting else '。'))
    lines = [head]
    for number, (url, status, got, said) in enumerate(rows, 1):
        shown = safe_url(url)[:140]
        if status == 'ok':
            lines.append(f'{number}. 下好了 {"、".join(got)}（{shown}）')
        elif status == 'have':
            lines.append(f'{number}. 本来就有 {"、".join(got)}（{shown}）')
        elif status == 'later':
            lines.append(f'{number}. 没取完（{shown}）{said}。已下的部分留着，会续上。')
        else:
            lines.append(f'{number}. 没成（{shown}）：{said}')
    if resume:
        if not waiting and not count['fail']:
            resume.unlink(missing_ok=True)
        else:
            remaining = [url for url, status, _, _ in rows if status == 'fail'] + waiting
            if len(remaining) < len(urls):
                tmp = resume.with_suffix(f'.{uuid.uuid4().hex}.tmp')
                try:
                    with tmp.open('x', encoding='utf8') as stream:
                        json.dump(remaining, stream)
                    tmp.replace(resume)
                finally:
                    tmp.unlink(missing_ok=True)
            lines.append('还有网址没取到，请在一天内用同一条后台命令重试。')
    elif waiting:
        ident = pending(work, waiting)
        lines.append(f'剩下的 {len(waiting)} 个请在一天内接着取：later @fetch resume {ident}{flags(a)}')
    if count['ok']:
        lines.append(source_note(files))
    ok = count['ok'] + count['have']
    return '\n'.join(lines), files, (not waiting and not count['fail']) if resume else (ok > 0 or bool(waiting) and not count['fail'])


def probe_text(url, work):
    url = ytdlp.checked_url(url)
    if ytdlp.kind(url) == 'file':
        return probe_file_text(url)
    try:
        return ytdlp.probe(url, work)
    except ytdlp.Unknown:
        try:
            return probe_file_text(url)
        except Bad as error:
            if str(error) == net.PAGE_TEXT:
                raise Bad('yt-dlp 不认这个网址，当文件看也不是。' + net.PAGE_TEXT) from None
            raise


def probe_file_text(url):
    found = net.probe_file(url)
    if not found['family']:
        raise Bad('这个地址能打开，但内容认不出是图片、视频、音频或压缩包，fetch 不会保存它。确认这个地址真的是文件本身。')
    big = found['size'] is not None and found['size'] > net.DEFAULT_MB << 20
    kinds = {'image': '图片', 'video': '视频', 'audio': '音频', 'archive': '压缩包'}
    return (f'能取（文件直链）：{kinds[found["family"]]}（{found["ext"]}），' +
            (f'大小 {human_size(found["size"])}' if found['size'] is not None else '大小对方没说') +
            ('，支持断点续传。' if found['resume'] else '，对方不支持断点续传（断了要从头来）。') +
            (f'超过默认上限 {net.DEFAULT_MB} MB，要取得加 --max-mb。' if big else '') + '\n要取就用 fetch 加这个网址。')


def run(args, ctx):
    return _run(args, ctx, time.monotonic() + BUDGET)


def _run(args, ctx, deadline):
    if args and (args[0] in ('help', '--help', '-h') or any(x in ('--help', '-h') for x in args[1:])):   # fetch probe --help 也是在问写法
        return USAGE, 0
    if not args:
        return USAGE, 1
    emit = ctx.get('emit')
    work = ctx['work']
    try:
        a = parser().parse_args(args)
        mode, items = ('probe', a.items[1:]) if a.items[0] == 'probe' else ('batch', a.items[1:]) if a.items[0] == 'batch' else ('one', a.items)
        resume = None
        if deadline is None and len(items) == 2 and items[0] == 'resume':
            resume, items = pending(work, ident=items[1])
            mode = 'batch'
        if len(items) != 1 and mode != 'batch' or not items:
            raise Bad(f'参数写法不对（网址的个数不对）。{USAGE}')
        if mode == 'probe':
            return probe_text(items[0], work), 0
        if mode == 'batch':
            text, files, ok = batch(items, work, a, deadline, resume)
            if files and emit:
                emit('downloaded', files=files)
            return (text, 0) if ok else (text, 1)
        url = items[0].strip()
        status, files, said = fetch_one(url, work, a, deadline)
        if status == 'later':
            ident = pending(work, [url])
    except Bad as error:
        return str(error), 1
    except OSError as error:
        return f'yt-dlp 起不来：{error.strerror or error}。确认它装好了、能在命令行里运行。', 1
    if status == 'later':
        if emit:
            emit('later', resume=ident)
        return ('两分钟内没下完（已经下的部分留着，接着下会续上）。' + (said + '。' if said else '') +
                '请在一天内接着下：later @fetch resume ' + ident + flags(a)), 0
    if status in ('ok', 'have') and files:
        if emit and status == 'ok':
            emit('downloaded', files=files)
        verb = '下好了' if status == 'ok' else '本来就有（同一个网址取过，没重复下）'
        return '\n'.join(f'{verb} {f}' for f in files) + '\n' + source_note(files) + '\n画面和声音都没看过：要用的话先用 look 抽几帧、查波形。'
    return said, 1


def later_main(argv):
    """later.py 用：工作目录加 fetch 的参数，不设期限一直取完。"""
    if len(argv) < 2:
        print('用法：later.py 工作目录 网址 [--audio]')
        return 1
    text, code = (lambda r: r if isinstance(r, tuple) else (r, 0))(_run(argv[1:], {'work': argv[0]}, None))
    print(text)
    return code
