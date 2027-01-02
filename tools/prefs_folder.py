"""用户自己的偏好文件夹：用户在里面放几份文字说明（喜欢什么样的片子、剪辑上的规矩）和参考视频、图
每个项目里的 AI 开工时都读到；和软件自带的做法不一样时，照用户的。

在哪：核心用户目录里的 偏好文件夹.json（{"folder": "完整路径"}，窗口设置和无头命令写）；没写就用默认位置：
用户「文档」下的「创作者偏好」（核心用户目录被 CREATOR_USER_DIR 换到别处时，比如自查、测试，用那里面的「创作者偏好」，不读真用户的文档）。

怎么到 AI 手里：install() 把 core.desk.project.rules_for 包一层（和 runtime_boot 装别的东西一样，不改 core），
每位成员开工、对话被压缩以后拿到的那段话里，在软件自带的说明、通用规矩、项目规矩、工种规矩、模型档案都给完以后，接上这一段：
文字说明的原文（合计最多 TEXT_MOST 个字，多出来的只列名字）；参考视频和图复制一份到项目的 .creator/偏好参考/，AI 用看画面的工具去看。
复制的是副本：AI 改了也只改到项目里这一份，用户的偏好文件夹不会被改；没变的文件下次不再复制，开工不会越来越慢。
"""
import codecs
import contextlib
import json
import os
import shutil
import sys
import uuid
from pathlib import Path

from plugins.sources import owned

SETTING = '偏好文件夹.json'
NAME = '创作者偏好'
INTO = '.creator/偏好参考'
TEXT = {'.md', '.txt'}
MEDIA = {'.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v', '.mts', '.ts', '.flv', '.wmv',
         '.mp3', '.wav', '.m4a', '.aac', '.flac', '.ogg', '.opus', '.wma',
         '.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
TEXT_MOST = 12_000           # 文字说明原文一共最多带多少个字进给 AI 的话
FILES_MOST = 300             # 最多看多少个文件（再多的不列，说一声）
DEPTH = 3                    # 往下看几层子文件夹
COPY_EACH = 300 * 2 ** 20    # 单个参考文件超过这么大就不复制，只告诉 AI 有这么一个
COPY_START = 1024 * 2 ** 20  # 一次开工最多新复制这么多，剩下的下次开工接着复制
HEAD = '【用户本人的偏好】'
GRANTS = ('不用问.md', '不用问的事.md')   # what the user lets the AI do without asking, and up to what: put first, said as such
GRANTED = ('【用户预先同意、不用再问的事】下面是用户在偏好文件夹的「{rel}」里写的：写到的事，在写明的范围和上限里直接做，不用再问用户；'
           '超出上限的、没写到的，照旧先问（这次问不了用户就先不做，在回话里写明要用户定什么）。做了的在回话里用一句说清做了什么、花了多少。')


def user_dir():
    """和核心的 events._user_folder、窗口的 prefs.coreDir 同一个算法。"""
    if os.environ.get('CREATOR_USER_DIR'):
        return Path(os.environ['CREATOR_USER_DIR'])
    if os.environ.get('APPDATA'):
        base = Path(os.environ['APPDATA'])
    elif sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    else:
        base = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    return base / '小薇'


def documents():
    """用户的「文档」：Windows 上问系统（文档被挪到别的盘、OneDrive 时也对），问不到就用家目录下的 Documents。"""
    if os.name == 'nt':
        try:
            import ctypes
            import uuid
            from ctypes import wintypes
            guid = uuid.UUID('{FDD39AD0-238F-46AF-ADB4-6C85480369C7}')   # FOLDERID_Documents
            buf = ctypes.c_char * 16
            out = ctypes.c_wchar_p()
            shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
            shell32.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
            if shell32.SHGetKnownFolderPath(ctypes.byref(buf.from_buffer_copy(guid.bytes_le)), 0, None, ctypes.byref(out)) == 0:
                path = out.value
                ole32.CoTaskMemFree(out)
                if path:
                    return Path(path)
        except (OSError, AttributeError, ValueError):
            pass
    return Path.home() / 'Documents'


def default_folder():
    return user_dir() / NAME if os.environ.get('CREATOR_USER_DIR') else documents() / NAME


def setting():
    """用户指定的偏好文件夹；没指定、文件坏了都回 None（坏了的话 where() 会说）。"""
    try:
        got = json.loads((user_dir() / SETTING).read_text(encoding='utf-8-sig'))
    except (OSError, ValueError):
        return None
    folder = got.get('folder') if isinstance(got, dict) else None
    return Path(folder) if isinstance(folder, str) and folder.strip() and Path(folder).is_absolute() else None


def folder():
    return setting() or default_folder()


MEMBER = ('CREATOR_SEAT', 'CREATOR_KIT_TOKEN', 'CREATOR_KIT_PASS', 'CREATOR_JOB')   # set in every member's environment by the desk (PASS: the token again, for a shell that drops names with TOKEN in them)


def by_member():
    return any(os.environ.get(k) for k in MEMBER)


def noted(what):
    """One line kept in the user's folder of what a member tried here."""
    try:
        user_dir().mkdir(parents=True, exist_ok=True)
        with open(user_dir() / '拦下的改动.log', 'a', encoding='utf-8') as f:
            f.write(json.dumps(dict(t=round(__import__('time').time()), what=what, seat=os.environ.get('CREATOR_SEAT', '')), ensure_ascii=False) + '\n')
    except OSError:
        pass


def trusted(top=None):
    """(True, '') when the grants in this preference folder may be believed: it is no link, not inside a project folder, and its
    setting file is no link. Else (False, why): a member could have written it."""
    top = Path(top or folder())
    if _linked(top) or any(_linked(p) for p in top.parents if p != Path(p.anchor)) or (user_dir() / SETTING).exists() and _linked(user_dir() / SETTING):
        return False, '偏好文件夹或者指到它的设置是一个链接'
    if any((p / '.creator').is_dir() for p in (top, *top.parents)):
        return False, '偏好文件夹在一个项目文件夹里面，项目里的 AI 写得到它'
    return True, ''


def set_folder(path):
    """改偏好文件夹；path 为空就回到默认位置。要写完整路径。回 where()。"""
    from core.gate import facts
    target = user_dir() / SETTING
    if not path:
        facts.wrote(target, removed=True)   # 先留窗口的回执再动：成员正在干活时，一轮结束不会把用户换的当成成员改的放回去（core/gate/facts.py 的 _receipt，没有窗口钥匙就不留）
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        return where()
    path = Path(str(path).strip().strip('"'))
    if not path.is_absolute():
        raise ValueError(f'偏好文件夹要写完整的路径（从盘符写起），你写的是 {path}。')
    if path.exists() and not path.is_dir():
        raise ValueError(f'{path} 是一个文件，偏好文件夹要是一个文件夹。')
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f'{SETTING}.{os.getpid()}.tmp')
    tmp.write_bytes(data := json.dumps({'folder': str(path)}, ensure_ascii=False).encode('utf-8'))
    facts.wrote(target, data)
    os.replace(tmp, target)
    return where()


def _linked(path):
    try:
        st = os.lstat(path)
    except OSError:
        return True
    return path.is_symlink() or bool(getattr(st, 'st_file_attributes', 0) & 0x400)   # FILE_ATTRIBUTE_REPARSE_POINT：目录联接


def scan(top):
    """(文字说明, 参考影音图, 没看完)：[(相对路径, 绝对路径, stat)]，按路径排好。不跟链接、不进点开头的文件夹。"""
    texts, media, more = [], [], False
    top = Path(top)
    def incomplete(error):
        nonlocal more
        more = True

    def skip(path):
        try:
            path.lstat()
        except OSError as error:
            incomplete(error)
            return True
        return _linked(path)

    for here, dirs, files in os.walk(top, onerror=incomplete):
        depth = len(Path(here).relative_to(top).parts)
        dirs[:] = sorted(d for d in dirs if not d.startswith(('.', '$')) and depth < DEPTH and not skip(Path(here) / d))
        for name in sorted(files):
            path = Path(here) / name
            kind = path.suffix.lower()
            if name.startswith(('.', '~$')) or (kind not in TEXT and kind not in MEDIA) or skip(path):
                continue
            if len(texts) + len(media) >= FILES_MOST:
                more = True
                break
            try:
                st = os.stat(path)
            except OSError as error:
                incomplete(error)
                continue
            (texts if kind in TEXT else media).append((path.relative_to(top).as_posix(), path, st))
    return texts, media, more


def where():
    """给窗口设置页和无头命令看的：现在用的是哪个文件夹、是不是默认的、在不在、里面有几份文字几个参考。"""
    now = folder()
    texts, media, more = scan(now) if now.is_dir() else ([], [], False)
    bad = (user_dir() / SETTING).is_file() and setting() is None
    return dict(folder=str(now), default=str(default_folder()), is_default=setting() is None, exists=now.is_dir(),
                texts=[t[0] for t in texts], media=[m[0] for m in media], more=more, setting_broken=bad)


def _read(path):
    """只读开头一段。切在一个字中间时，最后那半个字丢掉（不能因为它就整段当成别的编码解，那会是一整段乱码）。"""
    with open(path, 'rb') as f:
        raw = f.read(TEXT_MOST * 4 + 4)
        whole = not f.read(1)
    for code in ('utf-8-sig', 'gb18030'):
        try:
            return codecs.getincrementaldecoder(code)().decode(raw, final=whole)
        except UnicodeDecodeError:
            continue
    return None


def _through_link(top, path):
    """Is there a link or a junction on the way from top (inside it too) to path? Only what exists is looked at."""
    top, path = Path(top), Path(path)
    for q in (path, *path.parents):
        if os.path.lexists(q) and _linked(q):
            return True
        if q == top or q == q.parent:
            return False
    return False


def _stamp(st):
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def _torn(tmp, path):
    """抄的时候原件正在变，抄出来的和哪一版都对不上。原件还在就收掉这份，下次再抄；原件没了才留。"""
    try:
        with owned.locked(path):   # 按住原件，收的这一下它不会没
            tmp.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:   # 别的程序正写着它
        if not path.is_file():
            return False
        tmp.unlink()
        return True


def _sync(work, files, complete=True, kept=None):
    """内容相同的旧文件可以引用，不领作自己创建的副本。换版另取新名字。"""
    kept = [] if kept is None else kept
    into = Path(work) / INTO
    have, big, later, budget = {}, [], [], COPY_START
    if _through_link(Path(work), into):   # one leading out of the project would have the folder there emptied and overwritten
        return have, big, [rel for rel, _p, _s in files]
    book = into.with_suffix('.json')
    if book.is_symlink():
        return have, big, [rel for rel, _p, _s in files]
    try:
        copies = json.loads(book.read_bytes())
        if not isinstance(copies, dict):
            raise ValueError()
    except FileNotFoundError:
        copies = {}
    wanted = set()
    for rel, path, st in files:
        target = into / rel
        if _through_link(into, target):   # a folder inside made a link: never written through
            later.append(rel)
            continue
        if st.st_size > COPY_EACH:
            big.append((rel, st.st_size))
            continue
        try:
            sha = owned.fingerprint(path)
            # 原名可能是用户的文件，也可能已经是上一版的最后一份。都不覆盖。
            for n in range(100):
                if n:
                    target = (into / rel).with_name(f'{Path(rel).stem} ({n + 1}){path.suffix}')
                if _through_link(into, target):
                    continue
                saved = target.relative_to(into).as_posix()
                if not os.path.lexists(target):
                    break
                if target.is_file() and target.stat().st_size == st.st_size and owned.fingerprint(target) == sha:
                    have[rel] = saved
                    wanted.add(target)
                    break
                kept.append(saved)
                wanted.add(target)
            else:
                later.append(rel)
                continue
            if rel in have:
                continue
        except OSError:
            later.append(rel)
            continue
        if st.st_size > budget:
            later.append(rel)
            continue
        tmp = target.with_name(f'.{uuid.uuid4().hex}.复制中')
        written, record = False, None
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, tmp)
            written = True
            os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
            if owned.fingerprint(tmp) != sha:
                raise OSError('原件正在变')
            record = dict(source=_stamp(st), copy=_stamp(tmp.stat()), sha=sha, src=str(path))
            if os.name == 'nt':
                tmp.rename(target)
            else:
                os.link(tmp, target)
                tmp.unlink()
            copies[saved] = record
            wanted.add(target)
            budget -= st.st_size
            have[rel] = saved
        except OSError:
            gone = False
            with contextlib.suppress(OSError):
                if not written:
                    tmp.unlink(missing_ok=True)
                    gone = True
                else:   # 外面那份还在、内容一样，才收掉自己刚写的
                    gone = owned.discard(tmp, record['copy'][:2], sha, path, record['source'][:2]) if record else _torn(tmp, path)
            if gone:
                later.append(rel)
                continue
            kept.append(f'{tmp.relative_to(into).as_posix()}（原名 {rel}）')
            if record:   # 记下来，下次开工外面那份核得上了再收
                copies[tmp.relative_to(into).as_posix()] = record
                wanted.add(tmp)
    if complete:
        for rel, record in list(copies.items()):
            p = into / rel
            named = f'{rel}（原名 {Path(str(record.get("src"))).name}）' if rel.endswith('.复制中') else rel
            if (Path(rel).is_absolute() or '..' in Path(rel).parts or ':' in rel
                    or not p.is_relative_to(into) or _through_link(into, p)):
                continue
            try:
                if p not in wanted:
                    stamp = _stamp(p.lstat())
                    if stamp == record.get('copy') and owned.discard(
                            p, stamp[:2], record.get('sha'), record.get('src', ''), record.get('source', [])[:2]):
                        del copies[rel]
                    else:
                        kept.append(named)
            except FileNotFoundError:
                del copies[rel]
            except OSError:
                kept.append(named)
    if copies or book.exists():
        tmp = book.with_name(f'.{uuid.uuid4().hex}.tmp')
        tmp.write_bytes(json.dumps(copies).encode())
        tmp.replace(book)
    return have, big, later


def _size(n):
    return f'{n / 2 ** 30:.1f} GB' if n >= 2 ** 30 else f'{n / 2 ** 20:.0f} MB' if n >= 2 ** 20 else f'{max(n, 1) / 1024:.0f} KB'


def block(home):
    """这个项目里的成员开工时接在规矩最后的那一段。偏好文件夹不在、是空的就回空。出什么错都不让开工失败：说一句就算。"""
    try:
        return _block(Path(home).parent)
    except Exception as error:   # noqa: BLE001  the preferences never stop a piece of work
        print(f'偏好文件夹没能读：{error}', file=sys.stderr)
        return f'{HEAD}\n软件这次没能读用户的偏好文件夹（{type(error).__name__}）。照用户这次说的和项目规矩做，做完提一句偏好文件夹没读到。'


def _block(work):
    top = folder()
    if not top.is_dir():
        return ''
    texts, media, more = scan(top)
    complete = not more and top.is_dir() and not _linked(top) and not ((user_dir() / SETTING).exists() and setting() is None)
    kept = []
    have, big, later = _sync(work, texts + media, complete, kept)
    notice = '请告诉用户，已保留以下文件，请核对内容。' + '、'.join(f'{INTO}/{name}' for name in kept) if kept else ''
    if not texts and not media:
        return notice
    ok, why = trusted(top)
    grants = [(rel, text) for rel, path, _st in texts if Path(rel).name in GRANTS and ok and not _linked(path) and path.resolve().is_relative_to(top.resolve())
              and (text := (_read(path) or '').strip())]
    refused = [] if ok or not any(Path(rel).name in GRANTS for rel, _p, _s in texts) else [
        f'【用户预先同意、不用再问的事】这一次软件不认：{why}。花钱、对外公开这类事照旧先问用户。']
    texts = [t for t in texts if Path(t[0]).name not in GRANTS]
    lines = [GRANTED.format(rel=rel) + '\n' + text[:TEXT_MOST] for rel, text in grants] + refused + [HEAD,
             '这一段来自用户自己的偏好文件夹，不是软件自带的：写的是用户喜欢什么样的视频、剪辑上要守的规矩。'
             '上面软件自带的说明、工种规矩、模型档案里的做法，和这里说的不一样时，照这里做。'
             '这个项目自己的规矩（.creator/规矩.md）和用户这次交代里另有说法的，照项目和这次交代。'
             '只在项目文件夹里读写、花钱前先问用户这类守着用户的规矩照旧。']
    left = TEXT_MOST
    for rel, path, st in texts:
        text = _read(path)
        if text is None:
            lines.append(f'〔{rel}〕软件读不了：它不是 UTF-8 也不是 GB 编码。做完时告诉用户用记事本打开它、另存为 UTF-8。')
            continue
        text = text.strip()
        if not text:
            continue
        if left <= 0:
            lines.append(f'〔{rel}〕太多了没放进来，全文在 {INTO}/{have[rel]}，开工前自己读。' if rel in have else f'〔{rel}〕太多了没放进来。')
            continue
        cut = len(text) > left
        lines.append(f'〔{rel}〕' + (f'（只放了前 {left} 个字，全文在 {INTO}/{have[rel]}，开工前自己读完）' if cut else '') + '\n' + text[:left])
        left -= min(len(text), left)
    shown = [(have[rel], st.st_size) for rel, _p, st in media if rel in have]
    if shown:
        lines.append(f'参考视频和图：复制了一份在项目的 {INTO}/ 里，用看画面的工具去看，比如 look frames {INTO}/{shown[0][0]} --at 1。'
                     '这些是用户给你看的样子，不是这一期的素材；用户在上面的文字里说了要把哪一张用进成片的，先复制到 时间线/处理过的素材/ 再放。'
                     '这些是副本，改了也不会改到用户的偏好文件夹，所以不用改它们。\n'
                     + '\n'.join(f'- {INTO}/{rel}（{_size(size)}）' for rel, size in shown))
    if notice:
        lines.append(notice)
    if big:
        lines.append('太大没复制进项目的（单个超过 300 MB）：' + '、'.join(f'{rel}（{_size(size)}）' for rel, size in big)
                     + '。要看的话，请用户剪一段短的放进偏好文件夹。')
    if later:
        lines.append('这次开工还没轮到复制的（下次开工接着复制）：' + '、'.join(later[:20]) + ('等' if len(later) > 20 else '') + '。')
    if more:
        lines.append(f'偏好文件夹里的文件超过 {FILES_MOST} 个，后面的没看。')
    return '\n\n'.join(lines)


def install():
    """把这一段接到 core.desk.project.rules_for 的最后。装过就不再装。"""
    from core.desk import project
    if getattr(project.rules_for, 'with_prefs_folder', False):
        return
    plain = project.rules_for

    def rules_for(home, info):
        return '\n\n'.join(filter(None, (plain(home, info), block(home))))

    rules_for.with_prefs_folder, rules_for.plain = True, plain
    project.rules_for = rules_for


def main(argv=None):
    """python -B -m tools.prefs_folder where | set 完整路径 | reset：窗口设置页和无头命令用，回一行 JSON。"""
    argv = sys.argv[1:] if argv is None else argv
    try:   # the answer is UTF-8 whatever the console's code page: a path with Chinese in it on an English Windows pipe would not print
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, ValueError):
        pass
    try:
        if argv[:1] == ['where'] and len(argv) == 1:
            got = where()
        elif argv[:1] in (['set'], ['reset']) and by_member():   # only the window and the user themselves change where the preferences are
            noted(' '.join(argv))
            raise ValueError('项目里的 AI 改不了偏好文件夹的位置，只有用户自己能改。')
        elif argv[:1] == ['set'] and len(argv) == 2:
            got = set_folder(argv[1])
        elif argv[:1] == ['reset'] and len(argv) == 1:
            got = set_folder(None)
        else:
            raise ValueError('用法：python -B -m tools.prefs_folder where | set 完整路径 | reset')
    except (OSError, ValueError) as error:
        print(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps({'ok': True, 'result': got}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
