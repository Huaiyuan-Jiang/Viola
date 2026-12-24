"""draftout：把 时间线/集名.json 导出成剪映专业版能打开的草稿文件夹，默认放在 导出/剪映草稿/集名/。

素材复制进草稿文件夹自己里面（写 --link 才改成同盘硬链接），整个文件夹复制进剪映的草稿目录就能打开。
只写工作目录里的东西，不碰剪映自己的草稿目录。"""
import argparse
import json
import os
import re
import shutil
import stat
import uuid
from pathlib import Path

from .compat import CPU_SECONDS, compat, cpu_said
from .draft import Bad, build, self_check, which
from .mended import Held, mended, noted

USAGE = ('用法：draftout 集名 [--to 放哪（相对工作目录，默认 导出/剪映草稿/集名）] [--pack] [--replace] [--link] [--keep-raw "一句原因"]。素材默认复制进草稿；--link 改成硬链接（同盘不占地方，但之后 cut 会拒绝读这些素材，导出和自动裁黑边都会被挡住，只在不再改片时用）。'
         '例如 draftout 第1集，或 draftout 第1集 --to 交付/第1集_剪映草稿 --replace，或给客户用的免路径包 draftout 第1集 --pack')
MARK = '剪映草稿说明.txt'
PACK_DIR = Path(__file__).resolve().parent / 'pack'
PACK_BAT = '双击安装剪映草稿.bat'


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


def clear_old(out, replace, pack=False):
    if not out.exists():
        return
    if not out.is_dir():
        raise Bad(f'{out.name} 已经是一个文件，换个位置（--to）。')
    if not any(out.iterdir()):
        return
    if not replace:
        raise Bad(f'{out.name} 已经有东西了。要用新导出的盖掉，加 --replace；想留着旧的，用 --to 换个位置。')
    if pack:
        ours = (out / '_setup' / 'install.ps1').is_file() and (out / PACK_BAT).is_file()
    else:
        ours = (out / 'draft_meta_info.json').is_file() and (out / MARK).is_file()
    if not ours:
        raise Bad(f'{out.name} 里的东西不是这个命令导出的剪映草稿{"安装包" if pack else ""}，不替你删。换个位置（--to）。')
    # 先整个换名挪开再删：里面有文件正被别的程序打开着时换名就不成，旧草稿原样留着；直接删的话会删掉一半，
    # 认它是不是我们导出的那几个文件没了，以后再 --replace 也不认它，只能用户手动删
    gone = out.with_name(f'.{out.name}.删除中-{uuid.uuid4().hex[:6]}')
    try:
        os.rename(out, gone)
    except OSError:
        raise Bad(f'{out.name} 里有文件正被别的程序打开着（播放器、剪映、资源管理器的预览这类），旧的草稿没删，原样留着。关掉占着它的程序再导一次。')
    for f in gone.rglob('*'):   # 旧草稿里有只读文件（以前硬链接来的）时，Windows 删不掉
        if f.is_file() and not os.access(f, os.W_OK):
            os.chmod(f, stat.S_IWRITE | stat.S_IREAD)
    shutil.rmtree(gone, ignore_errors=True)


def pack_readme(name):
    return '\n'.join([f'【剪映草稿安装包：{name}】', '',
                      '1. 先把剪映完全关掉（窗口关了还不行的话，右下角托盘里右键剪映选「退出」）。',
                      f'2. 双击本文件夹里的「{PACK_BAT}」，等它显示「安装成功」，再按任意键关窗口。',
                      f'3. 重新打开剪映，首页第一个草稿就是《{name}》，双击打开。',
                      '4. 草稿里的素材都在草稿文件夹自己里面，不依赖原来的电脑和盘符；装的时候会把草稿文件夹从这里「搬」进剪映的草稿位置，搬完这里就空了。'
                      '剪映的草稿位置在 C 盘的话，C 盘要有放得下素材的空位。装到一半断了，重新双击就能接着装。',
                      '5. 剪映打开一次就会把草稿改成它自己的加密格式，所以请先装好再打开，别拿打开过的草稿去重装。', '',
                      '只做了 Windows 版。Mac 版的剪映草稿位置和装法没做，Mac 上请自己把草稿文件夹复制进剪映的草稿位置（剪映「设置 → 草稿位置」里写着在哪）。', '',
                      '装不上时，把窗口里红色的字截图发给我。', ''])


def make_pack(root, name):
    (root / '_setup').mkdir(parents=True, exist_ok=True)
    shutil.copyfile(PACK_DIR / 'install.ps1', root / '_setup' / 'install.ps1')
    shutil.copyfile(PACK_DIR / PACK_BAT, root / PACK_BAT)
    (root / '先看这里.txt').write_bytes(b'\xef\xbb\xbf' + pack_readme(name).replace('\n', '\r\n').encode('utf-8'))


def guide(name, notes, raw=()):
    lines = [f'这份剪映草稿由小薇从时间线「{name}」导出。',
             '',
             '怎么打开：先关掉剪映，把整个文件夹复制进剪映的草稿目录（剪映「设置 → 草稿位置」里写着在哪），再打开剪映，首页就有它。',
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
        doc = swap.doc
        clear_old(root, o.replace, o.pack)
        turned, unturned = [], []
        if o.pack:   # 给客户的包：剪映 11.5 及以前读不出的 mkv、10 位 HEVC，用到的那几段先转成 h264 mp4（compat.py）
            CPU_SECONDS.clear()
            doc, turned, unturned = compat(doc, work, which('ffmpeg'), which('ffprobe'))
        try:
            content, wr = build(doc, work, out, name=stem, mode='link' if o.link and not o.copy else 'copy', ffmpeg=which('ffmpeg'), ffprobe=which('ffprobe'))
        except Bad:
            if out.exists() and not (out / 'draft_meta_info.json').exists():
                shutil.rmtree(root if o.pack else out, ignore_errors=True)
            raise
        (out / MARK).write_bytes(guide(stem, wr.notes, swap.written()).encode('utf-8'))
        if o.pack:
            make_pack(root, stem)
        problems = self_check(out)
    except Held as e:
        return str(e), 1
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
    noted(work, stem, rel, 'jianying', swap)
    lines += swap.said()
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
                 '交付前用 draftcheck 查一遍这个文件夹。' + ('草稿里有硬链接的素材（--link）：别对这些文件用 ffmpeg -y 原地重写，会连项目里的原素材一起改掉；项目里这几份素材 cut 也不会再读，要接着改片就去掉 --link 重新导出（加 --replace）。' if p['link'] else ''))
    if callable(ctx.get('emit')):
        try:
            ctx['emit']('exported', path=rel, tracks=len(content['tracks']), segments=segs)
        except Exception:
            pass
    return '\n'.join(lines), (1 if problems else 0)
