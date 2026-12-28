"""Freesound 搜索和下载（只用标准库）。搜索走官方接口 apiv2，要用户自己的密钥；下载的是公开的高质量 MP3 试听版，不要密钥。

只收 CC0 和 CC-BY（署名）；BY-NC 之类不能商用的一律不收，接口给了也在本地再筛一遍。"""
import json
import os
import re
import stat
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = 'https://freesound.org/apiv2/search/text/'
UA = {'User-Agent': 'creator-sfx-plugin'}
FIELDS = 'id,name,duration,license,username,num_downloads,avg_rating,num_ratings,previews,description'
LICENSES = {'cc0': '"Creative Commons 0"', 'by': '("Creative Commons 0" OR "Attribution")'}
OUT = Path('素材') / '音效'
INDEX = '.freesound.json'           # 搜过的结果，get 凭编号找下载地址；放在 素材/音效/ 里
KEY_FILE = Path('插件密钥') / 'freesound.txt'
POOL = 45                           # 按相关度取这么多条，再按下载量排（直接按下载量排会让无关的热门音效挤上来）
BIG = 30 * 1024 * 1024              # 单个试听文件最大这么大


class Bad(Exception):
    pass


def official(url):
    """只许 Freesound 自己的 https 地址（freesound.org 和它的子域名）：别的协议（file://）、别的主机一律不取，密钥也不会带过去。"""
    try:
        parts = urllib.parse.urlsplit(str(url))
        host = (parts.hostname or '').lower()
    except ValueError:
        return False
    return parts.scheme == 'https' and (host == 'freesound.org' or host.endswith('.freesound.org'))


class _Hop(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not official(newurl):
            raise urllib.error.URLError('跳到了 Freesound 以外的地址，没有跟过去')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, timeout=30, key=None):
    """GET 一个地址，回字节。密钥放请求头，不放地址里。测试把它换掉。"""
    if not official(url):
        raise Bad('这个地址不是 Freesound 自己的 https 地址，没有取。')
    headers = dict(UA, **({'Authorization': 'Token ' + key} if key else {}))
    opener = urllib.request.build_opener(_Hop())
    with opener.open(urllib.request.Request(url, headers=headers), timeout=timeout) as answer:
        data = answer.read(BIG + 1)
    if len(data) > BIG:
        raise Bad('文件超过 30 MB，不像一条音效试听，没有下。')
    return data


def license_of(url):
    """接口给的许可地址 → CC0 / BY / None（别的都不收）。"""
    url = str(url or '')
    if 'publicdomain/zero' in url:
        return 'CC0'
    if re.search(r'/licenses/by/\d', url):
        return 'BY'
    return None


def explain(error):
    """网络错误说成人话和下一步。"""
    code = getattr(error, 'code', None)
    if code in (401, 403):
        return 'Freesound 不认这个密钥（401/403）。在 freesound.org 的 API 页面看看密钥对不对，改好用户文件夹里的 插件密钥/freesound.txt 再试。'
    if code == 429:
        return 'Freesound 说请求太频繁（429），等几分钟再试，一次多下几个，不要一个一个地搜。'
    if code:
        return f'Freesound 回了错误 {code}，稍后再试。'
    return f'连不上 Freesound（{getattr(error, "reason", error)}）。检查网络或代理后再试。'


def key_text(path):
    """A key file the user wrote, as text: UTF-8 with or without a BOM, or UTF-16 with its BOM, which PowerShell's `echo … > file` writes
    (that one threw a bare UnicodeDecodeError). Bad, said plainly, for anything else."""
    raw = path.read_bytes()
    try:
        return raw.decode('utf-16') if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        if sys.platform == 'darwin':
            at = f'~/Library/Application Support/小薇/{path.parent.name}/{path.name}'   # 用户文件夹在苹果上的位置（core/onmac.py）
            raise Bad(f'密钥文件 {at} 读不出来（编码不对，或存成了带格式的文档）。这个位置在访达里平时看不见，请用户在访达里按 Shift（⇧）+ Command（⌘）+ G，把路径粘进去按回车找到它，用「文本编辑」打开。如果顶部菜单「格式」里有「制作纯文本」就先点一下，清空内容后把密钥重新粘贴进去；再点顶部菜单「文件」，按住 Option（⌥）就会出现「存储为…」，点它，把「纯文本编码」选成「Unicode (UTF-8)」，存储并替换原文件，再试一次。') from None
        raise Bad(f'用户文件夹里的 {path.parent.name}/{path.name} 不是能读的文字（编码不对）。请用户用记事本打开它，'
                  '把密钥重新粘贴进去，另存时编码选 UTF-8，再试一次。') from None


def read_key(user_dir):
    if not user_dir:
        raise Bad('不知道用户文件夹在哪（没有 CREATOR_USER_DIR），找不到 Freesound 密钥。请从软件里打开项目再用。')
    path = Path(user_dir) / KEY_FILE
    try:
        key = key_text(path).strip().splitlines()[0].strip() if path.is_file() else ''
    except (OSError, IndexError):
        key = ''
    if not key:
        raise Bad('还没有 Freesound 密钥。请用户在 freesound.org 免费申请 API 密钥，写进用户文件夹的 插件密钥/freesound.txt（只写一行）。')
    return key


def search(words, license, count, user_dir):
    """[dict(key, title, seconds, downloads, rating, votes, license, author, url, about)]，按下载量从多到少。"""
    query = dict(query=words, filter=f'license:{LICENSES[license]}', sort='score', fields=FIELDS, page_size=POOL)
    key = read_key(user_dir)
    try:
        said = json.loads(fetch(API + '?' + urllib.parse.urlencode(query), key=key).decode('utf-8'))
    except (urllib.error.URLError, OSError) as error:
        raise Bad(explain(error)) from None
    except ValueError:
        raise Bad('Freesound 回的不是能读的结果，稍后再试。') from None
    rows = []
    for r in said.get('results') or []:
        lic, url = license_of(r.get('license')), (r.get('previews') or {}).get('preview-hq-mp3')
        if not lic or not url or (license == 'cc0' and lic != 'CC0'):
            continue
        rows.append(dict(key=f'fs:{int(r["id"])}', title=str(r.get('name') or ''), seconds=float(r.get('duration') or 0),
                         downloads=int(r.get('num_downloads') or 0), rating=float(r.get('avg_rating') or 0), votes=int(r.get('num_ratings') or 0),
                         license=lic, author=str(r.get('username') or ''), url=url,
                         about=' '.join(re.sub(r'<[^>]+>', ' ', str(r.get('description') or '')).split())[:80]))
    rows.sort(key=lambda r: -r['downloads'])
    return rows[:count]


def checked_folder(work, relative, create=True):
    root = Path(os.path.abspath(work))
    folder = Path(os.path.abspath(root / relative))
    if not folder.is_relative_to(root):
        raise Bad('只能写入工作目录。')
    for part in [*reversed(folder.parents), folder]:
        if create and part != root and part.is_relative_to(root) and not os.path.lexists(part):
            part.mkdir(exist_ok=True)
        if part != root and not part.is_relative_to(root):
            continue   # 项目文件夹本身和它上面的各层不归这里管（项目可以在目录联接或 OneDrive 后面）；只查项目里面的
        info = part.lstat()
        if not stat.S_ISDIR(info.st_mode) or (part != root and (stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003)):   # 联接看「挂载点」标记；不看 0x400 那一位，OneDrive 占位文件也有它
            raise Bad('素材目录包含链接或目录联接。')
    if Path(os.path.realpath(folder)) != Path(os.path.realpath(root)) / folder.relative_to(root):
        raise Bad('素材目录不在工作目录内。')
    return folder


def regular(target):
    try:
        info = target.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or target.resolve() != Path(os.path.realpath(target.parent)) / target.name
            or stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003):   # 项目在联接后面时，看它自己这一层，不看上面各层
        raise Bad('音效或记录必须是项目内的普通文件。')
    return True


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


def publish(work, target, data, *, exclusive=False):
    folder = checked_folder(work, OUT, create=False)
    fd, name = tempfile.mkstemp(prefix='.freesound-', dir=folder)
    temp = Path(name)
    written = None
    try:
        with os.fdopen(fd, 'wb') as stream:
            if not regular(temp) or not os.path.samestat(os.fstat(stream.fileno()), temp.lstat()):
                raise Bad('音效暂存文件刚被换过。')
            stream.write(data)
            stream.flush()
            written = os.fstat(stream.fileno())
        checked_folder(work, OUT, create=False)
        regular(target)
        if not regular(temp) or not os.path.samestat(written, temp.lstat()) or temp.read_bytes() != data:
            raise Bad('音效暂存文件有变动，已保留。')
        if exclusive:
            # Windows 的 rename 遇到同名文件会失败，其他平台用硬链接独占创建。
            (os.rename if os.name == 'nt' else link_new)(temp, target)
        else:
            os.replace(temp, target)
    finally:
        if (written and checked_folder(work, OUT, create=False) == temp.parent and temp.is_file()
                and os.path.samestat(written, temp.lstat()) and temp.read_bytes() == data):
            temp.unlink(missing_ok=True)


def save_index(work, rows):
    folder = checked_folder(work, OUT)
    known = load_index(work)
    known.update({r['key']: r for r in rows})
    publish(work, folder / INDEX, json.dumps(known, ensure_ascii=False).encode('utf-8'))


def load_index(work):
    try:
        index = checked_folder(work, OUT, create=False) / INDEX
        return json.loads(index.read_text(encoding='utf-8')) if regular(index) else {}
    except (OSError, ValueError):
        return {}


def file_name(row):
    slug = re.sub(r'[^\w]+', '-', row['title']).strip('-')[:40]
    return f'{row["key"].replace(":", "_")}{"_" + slug if slug else ""}.mp3'


def download(work, keys, until=None):
    """把搜过的音效下进 素材/音效/。until 是 time.monotonic() 的期限，到了就停（没下完的原样回给调用的人）。
    回 (下好的 [(编号, 相对路径, 署名或 None)], 失败的 [(编号, 原因)], 没轮到的 [编号])。"""
    folder = checked_folder(work, OUT)
    known = load_index(work)
    done, failed, left = [], [], []
    for i, key in enumerate(keys):
        if until is not None and time.monotonic() >= until:
            left = list(keys[i:])
            break
        row = known.get(key)
        if not row or row.get('key') != key or not re.fullmatch(r'fs:\d+', key):
            failed.append((key, '没搜到过这个编号，先用 sfx search 搜'))
            continue
        target = folder / file_name(row)
        credit = f'"{row["title"]}" by {row["author"]} (freesound.org, CC-BY)' if row['license'] == 'BY' else None
        if not regular(target):
            credits = folder / '署名.txt'
            previous = credits.read_bytes() if credit and regular(credits) else b''
            try:
                if not official(row.get('url')):
                    raise Bad('索引里记的下载地址不是 Freesound 自己的 https 地址，没有下载。重新 sfx search 一遍再取。')
                data = fetch(row['url'], timeout=max(5, min(120, (until - time.monotonic()) if until else 120)))
            except Bad as error:
                failed.append((key, str(error)))
                continue
            except (urllib.error.URLError, OSError) as error:
                failed.append((key, explain(error)))
                continue
            publish(work, target, data)
            if credit:
                publish(work, credits, previous + f'{target.name}\t{credit}\n'.encode('utf-8'))
        done.append((key, (OUT / target.name).as_posix(), credit))
    return done, failed, left


def report(done, failed):
    lines = [f'下好了 {path}' + (f'（要署名：{credit}，已记进 素材/音效/署名.txt）' if credit else '') for _, path, credit in done]
    return lines + [f'没下成 {key}：{why}' for key, why in failed]


def later_main(argv):
    """later.py 用：WORK get 编号…，不设期限一直下完。"""
    if len(argv) < 3 or argv[1] != 'get':
        print('用法：later.py 工作目录 get fs:编号…')
        return 1
    done, failed, _ = download(argv[0], argv[2:])
    print('\n'.join(report(done, failed)) or '没有要下的。')
    return 1 if failed else 0
