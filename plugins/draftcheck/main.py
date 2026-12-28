"""draftcheck：出片前查时间线剪辑点，交剪映草稿前，查草稿文件夹或草稿包（.zip）能不能在别的电脑上直接打开。只读，不改任何文件。

草稿本身的口径在 rules.py（和内置检查「剪映草稿」逐字同一段）；包才有的几条（导入指南、片源或种子、整条混音、mkv）在这里。"""
import argparse
import json
import os
import stat
import sys
from collections import Counter
import re
import zipfile
import zlib
from pathlib import Path

from .rules import DRAFT_NAMES, draft_bases, draft_problems, soft_split
from .timeline import LONG_NOTICE, locate_long, preflight

USAGE = ('用法：draftcheck --ep 集名 [--keep 轨号] [--split 轨号[=切点秒数]] 在出片前查剪辑点，'
         '或 draftcheck 草稿文件夹或草稿包.zip [片源文件…] 查交付文件。')
MAX_MEMBER = 64 * 1024 * 1024   # 包里单个要读的文件最多这么大，再大不读（防止解压炸弹）
STEM_RE = re.compile(r'stem|混音|mix', re.I)
GUIDE_RE = re.compile(r'指南|导入|说明|readme', re.I)


class Bad(Exception):
    pass


def plain(message):
    """argparse 的英文报错换成一句人话（比如 look gallery --format jpg 回 unrecognized arguments，cut export 回 the following arguments are required）。"""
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
    p = Parser(prog='draftcheck', add_help=False, allow_abbrev=False)
    p.add_argument('target', nargs='?')
    p.add_argument('--ep')
    p.add_argument('--keep', action='append', default=[])
    p.add_argument('--split', action='append', default=[])
    p.add_argument('sources', nargs='*')
    return p


def inside(work, given):
    """工作目录里的一个位置（不跟出工作目录的链接）。"""
    target = Path(os.path.abspath(work / given))
    if target != work and work not in target.parents:
        raise Bad(f'{given} 在工作目录外面，这里只查工作目录里的东西。')
    if any(is_link(p) for p in (target, *target.parents) if p.is_relative_to(work)):
        raise Bad(f'{given} 包含链接或目录联接。放真文件，再检查。')
    if target != work:
        here = target.resolve().relative_to(work.resolve()).parts if work.resolve() in target.resolve().parents else ()
        if here and here[0].lower() == '.creator' and not (len(here) > 1 and here[1].lower() == 'scratch'):
            raise Bad(f'{given} 在 .creator 里，是软件自己的内部文件夹，不查（.creator/scratch 除外）。')
    if not target.exists():
        raise Bad(f'找不到 {given}。检查路径是不是相对工作目录写的。')
    return target


def is_link(path):
    try:
        info = Path(path).lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def regular_file(root, name):
    path = root / name
    if (not path.resolve().is_relative_to(root.resolve() if MAC else root)   # 苹果上 /tmp、/var 是系统自己的链接，两边都换成真的再比
            or any(is_link(p) for p in (path, *path.parents) if p.is_relative_to(root))
            or not stat.S_ISREG(path.lstat().st_mode)):
        raise Bad(f'{name} 不是草稿里的普通文件。')
    return path


def read_regular(root, name):
    path = regular_file(root, name)
    fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_BINARY', 0))
    with os.fdopen(fd, 'rb') as stream:
        if not os.path.samestat(os.fstat(stream.fileno()), regular_file(root, name).lstat()):
            raise Bad(f'{name} 刚被换过，请重新检查。')
        return stream.read()


def folder_names(root):
    """草稿文件夹里每个文件的相对路径（用 /）。链接不跟、不读，单独报出来。"""
    names, links = [], []
    for here, dirs, files in os.walk(root):
        for d in list(dirs):
            if is_link(Path(here) / d):
                links.append(os.path.relpath(os.path.join(here, d), root).replace(os.sep, '/'))
                dirs.remove(d)
        for f in files:
            rel = os.path.relpath(os.path.join(here, f), root).replace(os.sep, '/')
            try:
                regular_file(root, rel)
            except (OSError, Bad):
                links.append(rel)
            else:
                names.append(rel)
    return names, links


def bdecode(data, i=0, depth=0):
    """种子文件的 bencode。嵌套太深或写坏了抛 ValueError。"""
    if depth > 64:
        raise ValueError('nested too deep')
    c = data[i:i + 1]
    if c == b'i':
        j = data.index(b'e', i)
        return int(data[i + 1:j]), j + 1
    if c in (b'l', b'd'):
        i += 1
        out = [] if c == b'l' else {}
        while data[i:i + 1] != b'e':
            if not data[i:i + 1]:
                raise ValueError('truncated')
            if c == b'l':
                value, i = bdecode(data, i, depth + 1)
                out.append(value)
            else:
                key, i = bdecode(data, i, depth + 1)
                out[key], i = bdecode(data, i, depth + 1)
        return out, i + 1
    j = data.index(b':', i)
    n = int(data[i:j])
    return data[j + 1:j + 1 + n], j + 1 + n


def torrent_sizes(raw):
    meta, _ = bdecode(raw)
    info = meta[b'info']
    return [info[b'length']] if b'length' in info else [f[b'length'] for f in info[b'files']]


def installer(names, bases, size, read):
    """普通外挂片源包回 None，安装包必须在同一层找到入口、安装脚本和一份草稿。"""
    roots = {n[:-len(PACK_BAT)] for n in names if n.rsplit('/', 1)[-1] == PACK_BAT}
    roots.update(n.split('_setup/', 1)[0] for n in names if '/_setup/' in '/' + n)
    if not roots:
        return None
    problems = []
    for root in sorted(roots):
        script = root + '_setup/install.ps1'
        for n in (root + PACK_BAT, script):
            if n not in names or not size(n):
                problems.append(f'安装包缺少 {n} 或文件是空的，请重新打包。')
        drafts = [b for b in bases if b.startswith(root) and b[len(root):].count('/') == 1]
        if len(drafts) != 1:
            problems.append(f'{root or "安装包"} 里要和安装程序并排放一份草稿。')
        plan = root + '_setup/files.json'
        if plan in names or script in names and size(script) <= MAX_MEMBER and b'files.json' in read(script):
            if plan not in names or not size(plan):
                problems.append(f'安装包缺少 {plan}，请用小薇重新导一份安装包。')
                continue
            if len(drafts) != 1:
                continue
            base = drafts[0]
            try:
                manifest = json.loads(read(plan)) if size(plan) <= MAX_MEMBER else {}
                files = manifest.get('files')
                if manifest.get('draft') != base[len(root):].rstrip('/') or not isinstance(files, dict):
                    raise ValueError
                for path in names:
                    if not path.startswith(base) or path.rsplit('/', 1)[-1] != 'draft_content.json':
                        continue
                    if size(path) > MAX_MEMBER:
                        raise ValueError
                    materials = json.loads(read(path)).get('materials', {})
                    for kind in ('videos', 'audios'):
                        for item in materials.get(kind, []):
                            rel = str(item.get('path') or '').partition('_##/')[2]
                            if rel and (rel not in files or base + rel not in names or size(base + rel) != files[rel]):
                                problems.append(f'安装清单缺少草稿引用的素材或大小不符：{rel}。请用小薇重新导一份安装包。')
                for rel, length in files.items():
                    if base + rel not in names or size(base + rel) != length:
                        problems.append(f'安装清单中的 {rel} 不在包内或大小不符。')
            except (ValueError, AttributeError, TypeError, RecursionError):
                problems.append(f'安装清单 {plan} 和草稿对不上，请用小薇重新导一份安装包。')
    return problems


def package_problems(z, names, sources, bases):
    """草稿包才有的几条：导入指南和警告、片源或种子、片源大小写进指南、种子对得上片源、没有整条混音、没有 mkv。
    草稿自己 video/ 里的素材不算片源。"""
    out = []
    setup = installer(names, bases, lambda n: z.getinfo(n).file_size, z.read)
    if setup is not None:
        return setup   # draftout --pack 打的免路径安装包：素材都在草稿自己的文件夹里，不靠外面的片源，外挂片源包那几条不适用
    own = tuple(b + sub for b in bases for sub in ('video/', 'audio/', 'image/'))
    lower = [n.lower() for n in names]
    torrents = [n for n, low in zip(names, lower) if low.endswith('.torrent')]
    videos = [n for n, low in zip(names, lower) if low.endswith(('.mp4', '.mov', '.mkv')) and not n.startswith(own)]
    if not torrents and not videos:
        out.append('包里：没有片源视频，也没有 .torrent 种子。修法：把片源视频或种子一起放进包里（客户那边没有片源就链接不上）。')
    guides = [n for n in names if GUIDE_RE.search(n.rsplit('/', 1)[-1]) and n.lower().endswith(('.md', '.txt'))]
    text = ''.join(z.read(g).decode('utf-8', 'ignore') for g in guides if z.getinfo(g).file_size <= MAX_MEMBER)
    if not guides:
        out.append('包里：没有导入指南（名字带「指南」「导入」「说明」或 readme 的 .md / .txt）。修法：写一份，说清解压到哪里能直接打开。')
    elif not (re.search('跳帧', text) and re.search('对不齐|不同步|错位', text)):
        out.append('导入指南：没写「不用这份片源可能跳帧、对不齐」的警告。修法：在指南里加上这句。')
    for path in sources:
        size = path.stat().st_size
        if path.name not in text or str(size) not in text:
            out.append(f'导入指南：没写片源 {path.name} 的文件名和字节大小（{size}）。修法：写进指南，客户好核对是不是同一份片源。')
    if sources and (videos or not torrents):
        wanted = Counter((p.name.casefold(), p.stat().st_size) for p in sources)
        packed = Counter((n.rsplit('/', 1)[-1].casefold(), z.getinfo(n).file_size) for n in videos)
        for (name, size), count in (wanted - packed).items():
            out.append(f'包里：缺少与片源 {name}（{size} 字节）同名同大小的视频 {count} 份。')
        for (name, size), count in (packed - wanted).items():
            out.append(f'包里：视频 {name}（{size} 字节）与指定片源对不上，共 {count} 份。')
    if sources and torrents:
        sizes, bad = {}, []
        for t in torrents:
            try:
                sizes[t] = torrent_sizes(z.read(t)) if z.getinfo(t).file_size <= MAX_MEMBER else []
            except (ValueError, KeyError, IndexError, TypeError):
                bad.append(t)
        out += [f'{t}：种子读不出来。修法：换一份完整的种子。' for t in bad]
        for path in sources:
            if not any(path.stat().st_size in v for v in sizes.values()):
                out.append(f'包里：没有哪个种子含大小等于片源 {path.name}（{path.stat().st_size} 字节）的文件。修法：换成这份片源对应的种子。')
        for t, v in sizes.items():
            if not any(p.stat().st_size in v for p in sources):
                out.append(f'{t}：对不上任何一个给出的片源。修法：删掉它，或换成对应的片源。')
    stems = [n for n in names if STEM_RE.search(n.rsplit('/', 1)[-1]) and n.lower().endswith(('.wav', '.mp3', '.m4a', '.aac', '.flac'))]
    if stems:
        out.append(f'包里：有处理好的整条音频（stem / 混音）：{"、".join(stems[:3])}。修法：草稿直接引用原始录音并按剪辑点切段，不放整条混音。')
    mkvs = [n for n in names if n.lower().endswith('.mkv')]
    if mkvs:
        out.append(f'包里：有 mkv 片源（剪映 11.5 读不出画面）：{"、".join(mkvs[:3])}。修法：转封装成 mp4。')
    return out


PACK_BAT = '双击安装剪映草稿.bat'   # draftout --pack 打的免路径安装包里一定有它和 _setup/ 文件夹（plugins/draftout/main.py 同名常量）


def checked(base, read, names, size=None):
    """一份草稿的问题（rules.draft_problems）。编号写成列表、时长写成字这类剪映自己不会写的值，口径那段（和内置检查逐字相同，
    不在这里改）会抛 TypeError：接住说成一条问题，不让整次检查从插件里崩出去。"""
    try:
        # 复用同一次读取的主文件，给共用口径的长段提醒补上位置。
        main = next(base + n for n in DRAFT_NAMES if base + n in names)
        raw = read(main)
        issues = draft_problems(base, lambda n: raw if n == main else read(n), names, size)
        if any(LONG_NOTICE in p for p in issues):
            locate_long(issues, json.loads(raw.decode('utf-8-sig')))
        return issues
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        return [f'{base}draft_content.json：里面有编号或时长不是剪映的写法（编号写成了列表、时长写成了字这类），没法逐条查。'
                '修法：用剪映或 draftout 重新导出这份草稿。']


def check_zip(path, sources):
    """包打得开、里面的文件却读不出来（没传完、中间坏了、带密码、用了不认的压缩法）时说清楚，不把 Python 的错抛出去。"""
    try:
        return read_zip(path, sources)
    except RuntimeError as error:
        if 'encrypted' not in str(error):
            raise
        raise Bad(f'{path.name} 是带密码的 zip，读不了里面的文件。不带密码重新打包再查（客户那边解压也要密码，剪映不会问）。')
    except (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error) as error:
        raise Bad(f'{path.name} 里有文件读不出来（{error}），包可能没传完或者中间坏了。重新打包再查。')


MAC = sys.platform == 'darwin'


def open_zip(path):
    """访达压的包，中文名不带编码标记，照老规矩读出来是乱码，和草稿里写的对不上：苹果上先当 UTF-8 读，读不通的再照老规矩。"""
    if MAC:
        try:
            return zipfile.ZipFile(path, metadata_encoding='utf-8')
        except (TypeError, UnicodeDecodeError):   # TypeError：3.11 以前没有这个参数
            pass
    return zipfile.ZipFile(path)


def read_zip(path, sources):
    try:
        z = open_zip(path)
    except zipfile.BadZipFile as error:
        raise Bad(f'{path.name} 不是能打开的 zip：{error}。重新打包再查。')
    with z:
        entries = [i for i in z.infolist() if not (MAC and (i.filename.startswith('__MACOSX/') or i.filename.rsplit('/', 1)[-1] == '.DS_Store'))]   # 访达自己塞的，不算草稿里的东西
        counts = Counter(i.filename for i in entries)
        names, invalid = [], []
        for info in entries:
            mode = stat.S_IFMT(info.external_attr >> 16)
            if mode == stat.S_IFLNK or counts[info.filename] > 1 or (not info.is_dir() and mode not in (0, stat.S_IFREG)):
                invalid.append(f'{info.filename}：是链接、重复条目或非常规文件。修法：重新打包普通文件。')
            elif not info.is_dir():
                names.append(info.filename)

        def read(name):
            if z.getinfo(name).file_size > MAX_MEMBER:
                return b''
            return z.read(name)
        bases = draft_bases(names)
        out = [p for b in bases for p in checked(b, read, names, lambda n: z.getinfo(n).file_size)]
        if not bases:
            out.append('包里：找不到 draft_content.json。修法：把整个剪映草稿文件夹打进包里。')
        return invalid + out + package_problems(z, names, sources, bases), len(bases), len(names)


def check_folder(path):
    names, links = folder_names(path)
    bases = draft_bases(names)
    if not bases:
        raise Bad(f'{path.name} 里找不到 draft_content.json，不像剪映草稿文件夹。给草稿文件夹本身，或它的上一层。')
    out = [f'{link}：是链接，没有跟进去读。修法：放真文件，不放链接。' for link in links]
    out += [p for b in bases for p in checked(b, lambda n: read_regular(path, n), names, lambda n: regular_file(path, n).stat().st_size)]
    out += installer(names, bases, lambda n: regular_file(path, n).stat().st_size, lambda n: read_regular(path, n)) or []
    return out, len(bases), len(names)


def check_episode(work, a, ctx):
    stem = a.ep.removesuffix('.json')
    if (not stem or stem.strip() != stem or stem.startswith('.') or stem.endswith('.')
            or re.search(r'[\\/:*?"<>|\x00-\x1f]', stem)
            or re.fullmatch(r'(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?', stem)):
        raise Bad('集名不合法。用 cut show 查集名，只写集名，不带目录。')
    rel = f'时间线/{stem}.json'
    inside(work, rel)
    raw = read_regular(work, rel)
    try:
        source = raw.decode('utf-8-sig')
        doc = json.loads(source)
    except json.JSONDecodeError as e:
        raise Bad(f'{rel} 第 {e.lineno} 行第 {e.colno} 列不是合法 JSON。请修正该处或恢复时间线备份。')
    except (ValueError, RecursionError):
        raise Bad(f'{rel} 读不出 UTF-8 JSON。请恢复能打开的时间线备份。')
    text, count = preflight(stem, doc, source, a.keep, a.split)
    if ctx.get('emit'):
        ctx['emit']('checked', path=rel, what='时间线剪辑点', problems=count)
    return (text, 1) if count else text


def run(args, ctx):
    work = Path(ctx['work']).resolve()
    if not args or args[0] in ('-h', '--help') or args[0] == 'help' and not (work / 'help').exists():   # 问写法：照实打出（看到 help 被当成集名或文件名，回「找不到」）
        return USAGE, 1 if not args else 0
    try:
        # 核心的文件交接只传项目相对路径。只收时间线目录里的一层文件，集名仍交原校验。
        if len(args) == 2 and args[0] == '--ep' and re.fullmatch(r'时间线/[^/\\]+\.json', args[1]):
            args = ['--ep=' + args[1].split('/')[1]]
        a = parser().parse_args(args)
        if a.ep is not None:
            if a.target or a.sources:
                raise Bad('查时间线不带草稿或片源路径。' + USAGE)
            return check_episode(work, a, ctx)
        if not a.target or a.keep or a.split:
            raise Bad('保留或切段要求只用于 --ep。' + USAGE)
        target = inside(work, a.target)
        sources = [inside(work, s) for s in a.sources]
        if [s for s in sources if not s.is_file()]:
            raise Bad('片源要写文件，不写文件夹。')
        if target.is_dir():
            problems, drafts, files = check_folder(target)
            kind = '草稿文件夹'
            if sources:
                problems.append('片源只在查草稿包（.zip）时核对，查文件夹时没用上；文件夹照样查过了，这一条不影响结果，下回查文件夹不用带片源。')
        elif target.suffix.lower() == '.zip':
            problems, drafts, files = check_zip(target, sources)
            kind = '草稿包'
        else:
            raise Bad(f'{args[0]} 既不是文件夹也不是 .zip。给剪映草稿文件夹，或打好的草稿包。')
    except Bad as error:
        return ('未核。' if '--ep' in args or any(x.startswith('--ep=') for x in args) else '') + str(error), 1
    except OSError as error:
        return f'未核。读不了 {args[0]}：{error.strerror or error}。确认文件没被别的程序占着再查。', 1
    emit = ctx.get('emit')
    if emit:
        emit('checked', path=args[0], what=kind, drafts=drafts, problems=len(problems))
    head = f'{args[0]}（{kind}，{drafts} 份草稿，{files} 个文件）'
    problems, soft = soft_split(problems)
    cuts = [p for p in soft if '剪辑点' in p]
    note = ('\n提醒（不算不通过）：' + '；'.join(p.split('修法：')[0].rstrip('。') for p in cuts) +
            '。剪的是口播就照原始录音按剪辑点切段；无声的片子、整段配乐、客户要的没剪口播不用管。') if cuts else ''
    note += ''.join(f'\n提醒（不算不通过）：{p}' for p in soft if p not in cuts)
    if problems:
        return head + f'：不通过，{len(problems)} 处。\n' + '\n'.join(f'- {p}' for p in problems) + note + \
            '\n剪映真打开后素材红不红、主轨灰不灰，只看文件看不出来，改完还要在剪映里打开一次。', 1
    return head + '：通过（草稿文件夹、素材路径、时间线编号、媒体登记、结构、剪辑点' + ('、导入指南和片源' if kind == '草稿包' else '') + \
        '）。剪映真打开后素材红不红、主轨灰不灰，只看文件看不出来，还要在剪映里打开一次。' + note
