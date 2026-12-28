"""draftout：把 时间线/集名.json 导出成剪映专业版能打开的草稿文件夹，默认放在 导出/剪映草稿/集名/。

素材复制进草稿文件夹自己里面（写 --link 才改成同盘硬链接），整个文件夹复制进剪映的草稿目录就能打开。
只写工作目录里的东西，不碰剪映自己的草稿目录。"""
import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import time
import uuid
from pathlib import Path

from .compat import CPU_SECONDS, compat, cpu_said, trim_sensitive
from . import moved
from .draft import Bad, Exposed, build, self_check, which
from .mended import RAW_HERE, Held, mended, noted
from .seen import Look
from .temp_folder import TempFolder

USAGE = ('用法：draftout 集名 [--to 放哪（相对工作目录，默认 导出/剪映草稿/集名）] [--pack] [--replace] [--link] [--keep-raw "一句原因"]。同名时自动另存，带 --replace 也保留旧稿。素材默认复制进草稿；--link 改成硬链接（同盘不占地方，但之后 cut 会拒绝读这些素材，导出和自动裁黑边都会被挡住，只在不再改片时用）。'
         '例如 draftout 第1集，或 draftout 第1集 --to 交付/第1集_剪映草稿 --replace，或给客户用的免路径包 draftout 第1集 --pack')
MARK = '剪映草稿说明.txt'
PACK_DIR = Path(__file__).resolve().parent / 'pack'
PACK_BAT = '双击安装剪映草稿.bat'
BUSY = '正在导出'   # 临时文件夹里的占用标记：导的人一直锁着它，锁得上就是那一次已经断了
MAC = sys.platform == 'darwin'
# 苹果上草稿的默认位置（相对用户的「影片」文件夹）：国内的剪映专业版，和国外的 CapCut
MAC_DRAFTS = (('剪映', 'JianyingPro/User Data/Projects/com.lveditor.draft'), ('CapCut', 'CapCut/User Data/Projects/com.lveditor.draft'))


def mac_drafts():
    """这台苹果电脑上真有的草稿位置：[(哪个软件, 给人看的路径)]。在软件里改过位置的，照设置文件里写的。路径里的家写成 ~，不带用户名。"""
    movies, found = os.environ.get('CREATOR_MOVIES_DIR'), []   # 「影片」在哪由核心告诉（core/onmac.py 的 for_plugins），插件不自己找
    if not movies:
        return found
    home = Path(movies).parent
    for app, rel in MAC_DRAFTS:
        at = Path(movies) / rel
        try:
            said = (at.parents[1] / 'Config' / 'globalSetting').read_text(encoding='utf-8', errors='replace')
            own = re.search(r'(?m)^\s*currentCustomDraftPath\s*=\s*"?(/.+?)"?\s*$', said)
            if own and Path(own[1]).is_dir():
                at = Path(own[1])
        except OSError:
            pass
        if at.is_dir():
            found.append((app, '~/' + at.relative_to(home).as_posix() if home in at.parents else at.as_posix()))
    return found


def mac_where(here=False):
    """苹果上告诉人放哪、怎么走到那儿。here：说给这台电脑的用户听，照这台上真有的说；写进文件的会跟着草稿发给别人，只说默认位置。"""
    places = here and mac_drafts() or [(app, '~/Movies/' + rel) for app, rel in MAC_DRAFTS]
    return '苹果电脑（Mac）上的草稿位置：' + '；'.join(f'{app}{" " if app.isascii() else ""}在 {at}' for app, at in places) + '。在访达里按 Shift（⇧）+ Command（⌘）+ G，把路径粘进去就到了。'


def plain(message):
    """argparse 的英文报错换成一句人话（补法照常见的几种报错：look gallery --format jpg 回 unrecognized arguments，cut export 回 the following arguments are required）。"""
    m = re.search(r'the following arguments are required: (.*)', message)
    if m:
        return '少写了 ' + '、'.join(x.strip() for x in m[1].split(','))
    m = re.search(r'unrecognized arguments: (.*)', message)
    if m:
        return f'不认识 {m[1].strip()}'
    m = re.search(r'argument (\S+): invalid choice: (\S+)', message)
    if m:
        return f'{m[1].split("/")[0]} 写的 {m[2]} 不是能用的那几种'
    m = re.search(r'argument (\S+): expected one argument', message)
    if m:
        return f'{m[1].split("/")[0]} 后面要跟一个值（以 - 开头的值写成 {m[1].split("/")[0]}=-…）'
    m = re.search(r'argument (\S+): invalid (\w+) value: (\S+)', message)
    if m:
        return f'{m[1].split("/")[0]} 写的 {m[3]} 不是{"整数" if m[2] == "int" else "数"}'
    return '写法不对'


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'参数写法不对：{plain(message)}。{USAGE}')


def parser():
    p = Parser(prog='draftout', add_help=False)
    p.add_argument('episode')
    p.add_argument('--to')
    p.add_argument('--pack', action='store_true')
    p.add_argument('--copy', action='store_true')   # 旧写法，现在默认就是复制
    p.add_argument('--link', action='store_true')
    p.add_argument('--replace', action='store_true')
    p.add_argument('--keep-raw', default='')   # 有几秒换不上处理过的画面，看过没问题：写一句原因照导，和 cut export 的同一个
    return p


def is_link(path):
    try:
        info = Path(path).lstat()
    except OSError:
        return False
    return stat.S_ISLNK(info.st_mode) or getattr(info, 'st_reparse_tag', 0) == 0xA0000003   # 联接看「挂载点」标记；不看 0x400 那一位，OneDrive 占位文件也有它


def inside(work, rel, what):
    rel = rel.replace('\\', '/').strip()
    if '\x00' in rel or any(':' in part for part in Path(rel).parts[1 if Path(rel).drive else 0:]):
        raise Bad(f'{what} {rel} 里有冒号，不是普通的文件夹名。写相对工作目录的路径。')
    target = Path(os.path.abspath(work / rel))
    if target == work or work not in target.parents:
        raise Bad(f'{what} {rel} 不在工作目录里面。写相对工作目录的路径。')
    if any(is_link(p) for p in (target, *target.parents) if p != work and work in p.parents):
        raise Bad(f'{what} {rel} 经过链接或目录联接，换一个真文件夹。')
    real, home = target.resolve(), work.resolve()
    if home not in real.parents:
        raise Bad(f'{what} {rel} 真实位置在工作目录外面。写相对工作目录的路径。')
    inner = real.relative_to(home).parts
    if inner and inner[0].lower() == '.creator' and not (len(inner) > 1 and inner[1].lower() == 'scratch'):
        raise Bad(f'{what} {rel} 在 .creator 里，是软件自己的内部文件夹，不写（.creator/scratch 除外）。')
    return target


def find_episode(work, name):
    folder = work / '时间线'
    stem = name[:-5] if name.endswith('.json') else name
    if (not stem or stem != stem.strip() or '/' in stem or chr(92) in stem or ':' in stem or stem.startswith('.') or stem.endswith('.')
            or re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?', stem)):
        raise Bad(f'集名「{stem}」不能带斜杠、冒号，不能以点开头或结尾，也不能是 CON、NUL 这类系统保留名。只写 cut show 里看到的集名。')
    path = folder / f'{stem}.json'
    if is_link(path):
        raise Bad(f'时间线/{stem}.json 是链接，不读。')
    if path.is_file():
        return stem, path
    have = sorted(p.stem for p in folder.glob('*.json')) if folder.is_dir() else []
    raise Bad(f'找不到 时间线/{stem}.json。' + (f'这个项目里有：{"、".join(have[:20])}。' if have else '这个项目还没有时间线，先用 cut 剪出一集。'))


def listing(top):
    """({文件的相对路径: 它现在的样子}, [文件夹的相对路径])。链接算文件，不往里走。"""
    files, folders, todo = {}, [], [Path(top)]
    while todo:
        for p in todo.pop().iterdir():
            rel, info = p.relative_to(top).as_posix(), p.lstat()
            if stat.S_ISDIR(info.st_mode) and not is_link(p):
                folders.append(rel)
                todo.append(p)
            else:
                files[rel] = info
    return files, folders


def digest(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def lock(f):
    try:
        if os.name == 'nt':
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def sweep(parent):
    """上次导到一半被关掉的，临时文件夹还在，里面可能有没遮的画面。确认那一次已经断了才收。"""
    for p in parent.iterdir():
        try:
            if not re.fullmatch(r'\.draft-[a-z0-9_]{8}', p.name) or is_link(p) or not p.is_dir():
                continue
            if any(x.name not in ('ready', BUSY) and not re.fullmatch(r'片段_\d+_\d+(\.part)?\.(mp4|m4a)|\.片段-[a-z0-9_]{8}', x.name) for x in p.iterdir()):
                continue
            if (p / BUSY).is_file():
                with (p / BUSY).open('r+b') as f:
                    if not lock(f):
                        continue
            elif time.time() - p.stat().st_mtime < 86400:   # 以前的版本不留标记，分不清是不是还在导
                continue
        except OSError:
            continue
        clear(p)


@contextlib.contextmanager
def bench(parent):
    """在旁边开一个临时文件夹写新的。"""
    sweep(parent)
    with TempFolder(prefix='.draft-', dir=parent) as temp:
        with open(Path(temp) / BUSY, 'w+b') as f:
            lock(f)
            yield Path(temp)


def clear(top):
    """删掉自己写的一整份，只读的先去掉只读。硬链接的只读文件不动，那是项目里的原件。"""
    try:
        files, _ = listing(top)
        for rel, info in files.items():
            if not info.st_mode & stat.S_IWRITE and info.st_nlink == 1 and not is_link(top / rel):
                os.chmod(top / rel, stat.S_IWRITE | stat.S_IREAD)
        shutil.rmtree(top, ignore_errors=True)
    except OSError:
        pass


def rename(src, dst):
    """刚写好的文件常被杀毒软件看一眼，过一会儿就放开：等一等再试，一共约 3 秒。"""
    for wait in (.2, .4, .8, 1.6, 0):
        try:
            return os.rename(src, dst)
        except PermissionError:
            if not wait:
                raise
            time.sleep(wait)


def publish(staged, root):
    """放到要的位置。那里已经有东西的，原来的一样不动，新的带编号另存。回真正放到了哪儿。"""
    taken = {p.name.rstrip(' .　').casefold() for p in root.parent.iterdir()}
    for n in range(1, 10001):
        dst = root if n == 1 else root.with_name(f'{root.name}_{n}')
        if dst.name.rstrip(' .　').casefold() in taken or os.path.lexists(dst):
            continue
        try:
            rename(staged, dst)  # Windows 上目标已存在时不会替换。
            return dst
        except FileExistsError:
            continue
        except PermissionError:
            if not os.path.lexists(dst):
                raise
    raise FileExistsError(root.name)


def pack_readme(name):
    return '\n'.join([f'【剪映草稿安装包：{name}】', '',
                      '1. 先把剪映完全关掉（窗口关了还不行的话，右下角托盘里右键剪映选「退出」）。',
                      f'2. 双击本文件夹里的「{PACK_BAT}」，等它显示「安装成功」，再按任意键关窗口。',
                      f'3. 重新打开剪映，首页第一个草稿就是《{name}》，双击打开。',
                      '4. 草稿里的素材都在草稿文件夹自己里面，不依赖原来的电脑和盘符；装的时候会把草稿文件夹从这里「搬」进剪映的草稿位置。你后来放进去的、改过的文件不会搬，会留在这里，删安装包之前先看一眼。'
                      '剪映的草稿位置在 C 盘的话，C 盘要有放得下素材的空位。装到一半断了，重新双击就能接着装。',
                      '5. 剪映打开一次就会把草稿改成它自己的加密格式，所以请先装好再打开，别拿打开过的草稿去重装。', '',
                      f'那个 bat 只能在 Windows 上用。苹果电脑（Mac）上请自己把草稿文件夹「{name}」整个复制进剪映的草稿位置。' + mac_where() if MAC else
                      '只做了 Windows 版。Mac 版的剪映草稿位置和装法没做，Mac 上请自己把草稿文件夹复制进剪映的草稿位置（剪映「设置 → 草稿位置」里写着在哪）。', '',
                      '装不上时，把窗口里红色的字截图发给我。', ''])


def make_pack(root, name):
    (root / '_setup').mkdir(parents=True, exist_ok=True)
    draft = root / name
    files = {p.relative_to(draft).as_posix(): p.stat().st_size for p in draft.rglob('*') if p.is_file()}
    digests = {rel: digest(draft / rel) for rel in files}
    manifest = dict(id=uuid.uuid4().hex, draft=name, files=files, sha256=digests)
    (root / '_setup' / 'files.json').write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
    shutil.copyfile(PACK_DIR / 'install.ps1', root / '_setup' / 'install.ps1')
    shutil.copyfile(PACK_DIR / PACK_BAT, root / PACK_BAT)
    (root / '先看这里.txt').write_bytes(b'\xef\xbb\xbf' + pack_readme(name).replace('\n', '\r\n').encode('utf-8'))


def rate(doc):
    """这一集每秒几帧。写坏了的先按 25 算，后面 build() 会说。"""
    canvas = doc.get('canvas') if isinstance(doc.get('canvas'), dict) else {}
    fps = canvas.get('fps')
    return fps if isinstance(fps, (int, float)) and 1 <= fps <= 1000 else 25


def guide(name, notes, raw=(), bare=()):
    raw = [*raw[:-1], *(f'- {x}，后期页做过遮挡，这里放的不是遮好的那一版' for x in bare), ''] if bare else raw
    lines = [f'这份剪映草稿由小薇从时间线「{name}」导出。',
             '',
             '怎么打开：先关掉剪映，把整个文件夹复制进剪映的草稿目录（剪映「设置 → 草稿位置」里写着在哪），再打开剪映，首页就有它。',
             *([mac_where()] if MAC else []),
             '素材在这个文件夹自己的 video、audio、image 里，草稿里写的是剪映的占位路径，不依赖原来的位置，换电脑也能开。',
             '剪映打开一次就会把草稿改成加密格式。要改时间线请回软件里改了重新导出，不要拿剪映打开过的那份再导。',
             '', *raw]
    if notes:
        lines.append('和软件里不完全一样的地方：')
        lines += [f'- {w}（{n} 处）' for w, n in sorted(notes.items())]
    return '\n'.join(lines) + '\n'


def os_said(work, e):
    """读写文件出错说成人话：只说项目里的哪个文件，不带本机的完整路径。"""
    name = ''
    for f in (getattr(e, 'filename', None), getattr(e, 'filename2', None)):
        if f:
            try:
                name = Path(os.path.abspath(f)).relative_to(work).as_posix()
            except ValueError:
                name = Path(str(f)).name
            break
    where = f'{name} ' if name else '文件'
    if isinstance(e, PermissionError) or getattr(e, 'winerror', None) in (5, 32, 33):
        return f'{where}正被别的程序打开着，或者是只读的，读写不了。关掉占着它的程序（播放器、剪映、资源管理器的预览）再导一次。'
    if getattr(e, 'winerror', None) in (39, 112) or getattr(e, 'errno', None) == 28:
        return f'写{where}时磁盘满了。腾出地方再导一次。'
    return f'读写{where}出错了。再导一次；一直这样就告诉用户。'


def run(args, ctx):
    work = Path(os.path.abspath(ctx['work']))
    moved.jobs.cache_clear()
    if not args or args[0] in ('-h', '--help') or args[0] == 'help' and not (work / '时间线' / 'help.json').exists():   # 问写法：照实打出（看到 help 被当成集名或文件名，回「找不到」）
        return USAGE, 1 if not args else 0
    try:
        o = parser().parse_args(list(args))
        stem, path = find_episode(work, o.episode)
        root = inside(work, o.to or (f'导出/剪映草稿包/{stem}_剪映草稿安装包' if o.pack else f'导出/剪映草稿/{stem}'), '草稿放的位置')
        out = root / stem if o.pack else root
        inside(work, os.path.relpath(out, work), '草稿放的位置')
        try:
            doc = json.loads(path.read_text(encoding='utf-8-sig'))
        except (ValueError, RecursionError) as e:   # 读不了（被占着）的走下面 OSError 那条，不把本机路径带出去；几千层套着的也算读不出来
            raise Bad(f'时间线/{stem}.json 读不出来（{e}）。先用 cut 看一眼这一集能不能打开。')
        swap = mended(work, doc, stem, 'jianying', o.keep_raw)   # 选过「用这一版」的几段换成处理好的画面；换不上的先退一次，旧草稿也不动
        permissions = [*swap.raw, *swap.kept]
        look = Look(doc, swap.doc, work, permissions, 1 / rate(doc), swap.seams)   # 露没露只由这一处判
        if o.pack:
            look.stop()
        doc = swap.doc
        turned, unturned, bare, fix = [], [], look.lines(), look.fixes()
        CPU_SECONDS.clear()
        root.parent.mkdir(parents=True, exist_ok=True)
        with bench(root.parent) as temp:
            doc, risky = trim_sensitive(doc, work, temp, which('ffmpeg'), permissions if o.pack else None, look.spots)
            if o.pack:
                doc, turned, unturned = compat(doc, work, which('ffmpeg'), which('ffprobe'))
            ready = temp / 'ready'
            out = ready / stem if o.pack else ready
            content, wr = build(doc, work, out, name=stem, mode='link' if o.link and not o.copy else 'copy', ffmpeg=which('ffmpeg'), ffprobe=which('ffprobe'), pack=o.pack)
            (out / MARK).write_bytes(guide(stem, wr.notes, swap.written() or [RAW_HERE, ''] * bool(bare), bare).encode('utf-8'))
            if o.pack:
                make_pack(ready, stem)
            notices = []
            problems = self_check(out, notices)
            if problems:
                raise Bad('新稿自查没通过，原目录没动。' + '；'.join(problems[:5]).replace(str(out), stem))
            wanted = root
            root = publish(ready, wanted)
    except Held as e:
        return str(e), 1
    except Exposed as e:
        return f'没导出剪映草稿：{look.inside(e.rel, str(e))}', 1
    except Bad as e:
        return f'没导出剪映草稿：{e}', 1
    except OSError as e:
        return f'没导出剪映草稿：{os_said(work, e)}', 1
    rel = root.relative_to(work).as_posix()
    segs = sum(len(t['segments']) for t in content['tracks'])
    kinds = {'video': '画面', 'audio': '声音', 'text': '文字'}
    per = '，'.join(f'{kinds[t["type"]]}轨「{t["name"] or kinds[t["type"]]}」{len(t["segments"])} 段' for t in content['tracks'])
    p = wr.placed
    lines = [f'剪映草稿做好了：{rel}/（{len(content["tracks"])} 条轨、{segs} 个片段，总长 {content["duration"] / 1e6:.2f} 秒，画布 {wr.W}×{wr.H}、{wr.fps:g} 帧）。',
             f'轨道：{per}。',
             f'素材 {len(wr.files)} 个放进了草稿文件夹的 video/ audio/ image/：硬链接 {p["link"]} 个、复制 {p["copy"]} 个、软件生成 {p["made"]} 个（原素材合计 {wr.bytes / 1048576:.1f} MB）。']
    if root != wanted:
        lines.append(f'原位置已有内容，保留原件，新稿另存为 {rel}。原来那份里可能是旧画面，不要和新的一起发给别人。')
    noted(work, stem, rel, 'jianying', swap)
    lines += swap.said() + notices
    if bare:
        lines.append(f'告诉用户：成片里这几处看得见没打码的原画面：{"、".join(bare[:6])}' + (f'，一共 {len(bare)} 处，全部写在草稿文件夹的 {MARK} 里' if len(bare) > 6 else '')
                     + '。' + ''.join(fix) + '要换成打好码的，请用户在后期页对那一件点「用这一版」，再导一次。')
    if bare or any(reg['rel'] in risky | look.files for reg in wr.files.values()):
        lines.append('这份草稿里有没打码的原片。发给别人请导出安装包，不要直接发送草稿文件夹。')
    if wr.notes:
        lines.append('和软件里不完全一样的地方（也写在草稿文件夹的 剪映草稿说明.txt 里）：')
        lines += [f'- {w}（{n} 处）' for w, n in sorted(wr.notes.items())]
    if CPU_SECONDS:   # 显卡编码都起不来，改用处理器转的
        lines.append(cpu_said(round(sum(CPU_SECONDS) * 30), 1920, 1080))
    if turned:
        lines.append(f'剪映 11.5 及以前读不出 mkv 和 10 位 HEVC：用到的 {len(turned)} 段先转成了 h264 mp4 放进包里（片源没动，转好的在 时间线/处理过的素材/剪映用/）：'
                     + '、'.join(turned[:6]) + ('等' if len(turned) > 6 else '') + '。')
    if unturned:
        lines.append('这几段是剪映认不了的片源，没转成（这台电脑没有能用的显卡编码，或者 ffmpeg 不在）：' + '、'.join(unturned[:6])
                     + '。客户的剪映可能打不开这几段，交付前告诉用户。')
    if wr.tl['dropped']:
        lines.append(f'时间线里有 {wr.tl["dropped"]} 个认不出的片段或轨道没导出（剪辑页打开时也会丢掉它们）。')
    if o.pack:
        # 先查再压：查过「通过」后又自己压成 zip 再查，撞上别的规则又白耗一轮
        lines.append(f'免路径安装包：检查就运行 draftcheck {rel}，只写这个文件夹，不加片源参数，也不要先自己压成 zip 再查；'
                     f'查过以后整个 {rel}/ 文件夹压缩发给客户就行，压缩是交出去之前最后一步。里面有 {PACK_BAT}、_setup/、先看这里.txt 和草稿文件夹「{stem}」；客户解压后先关剪映，再双击那个 bat，草稿会被放进剪映的草稿位置。'
                     '只做了 Windows 版，Mac 没做，说明里写明了。安装脚本在这台电脑上没有在真剪映里装过，装完能不能在剪映里打开也没验。' + ('素材是硬链接，压缩时会按真实大小打进去。' if p['link'] else '素材是复制进去的独立文件。'))
    lines.append('自查：' + ('编号、引用、素材文件、占位路径都对得上。' if not problems else '有问题：' + '；'.join(problems[:5])))
    lines.append('交给用户时说清楚：把整个文件夹复制进剪映的草稿目录再打开剪映；还没在剪映里打开过的就照实说没打开过。'
                 '交付前用 draftcheck 查一遍这个文件夹。' + ('草稿里有硬链接的素材（--link）：别对这些文件用 ffmpeg -y 原地重写，会连项目里的原素材一起改掉；项目里这几份素材 cut 也不会再读，重新导出也不会解除旧稿里的硬链接。要接着改片，请用独立副本替换旧稿里的硬链接。' if p['link'] else ''))
    if MAC:
        lines.append(mac_where(here=True) + '把这句告诉用户。这份草稿还没有在苹果版的剪映里打开过。')
    if callable(ctx.get('emit')):
        try:
            ctx['emit']('exported', path=rel, tracks=len(content['tracks']), segments=segs)
        except Exception:
            pass
    return '\n'.join(lines), (1 if problems else 0)
