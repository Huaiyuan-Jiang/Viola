"""sources import：把项目外一个文件夹里的素材复制进项目的 素材/分组名/。

和 sources add 的区别：add 给片源做硬链接、不占第二份空间（只读），导入是真复制，复制出来的是项目自己的一份，能改能删能重命名，
和 assets group / rename / delete 配合。默认只预览：先告诉 AI 一共多少个文件、多大、盘上还剩多少，加 --go 才复制。
单次太大（超过 3 GB）或者复制完盘上留不够 2 GB 时拒绝并说清怎么办。不登记项目外的位置：复制完项目就不再需要那个文件夹。
"""
import os
import shutil
import time
from pathlib import Path

from . import link

ROOT = '素材'
RESERVED = '片源'          # 素材/片源/ 是 sources add 接片源用的位置
ONE_CALL_MOST = 3 * 2 ** 30   # 一条命令最多复制多少：一条命令要在两分钟内回话，再大的请分几次或请用户在软件里接


def _kinds(files):
    names = dict(video=('视频', link.VIDEO), audio=('声音', link.AUDIO), image=('图片', link.IMAGE), subs=('字幕', link.SUBS))
    count = {}
    for path, _rel, _st in files:
        for _k, (word, exts) in names.items():
            if path.suffix.lower() in exts:
                count[word] = count.get(word, 0) + 1
    return '、'.join(f'{word} {n} 个' for word, n in count.items())


def _check_place(work, group):
    for part in (ROOT, f'{ROOT}/{group}'):
        here = Path(work) / part
        if os.path.lexists(here) and link._jump(here):
            raise link.Bad(f'项目里的 {part} 是链接或目录联接，指到了别处，不往里复制。请用户把它换成普通文件夹。')
        if os.path.lexists(here) and not here.is_dir():
            raise link.Bad(f'项目里的 {part} 是一个文件，不是文件夹，不能往里复制。换个 --group 名字。')
    if os.path.lexists(Path(work) / ROOT) and not link._within(link._real(work), link._real(Path(work) / ROOT)):
        raise link.Bad(f'项目里的 {ROOT} 真实位置在项目外面，不往里复制。请用户把它换成普通文件夹。')


def plan(work, given, group=None):
    """预览只查属性，同名同大小的文件等确认后再逐块核对。"""
    work = link._project(work)
    src = link._source(work, given)
    name = link._folder_name(src, group)
    if name.casefold() == RESERVED:
        raise link.Bad(f'分组名不能叫 {RESERVED}：素材/{RESERVED}/ 是 sources add 接片源用的位置。用 --group 换一个名字。')
    _check_place(work, name)
    found, skipped = link.scan(src)
    if not found:
        raise link.Bad(f'{src.name} 里没有找到视频、音频、图片或字幕文件（没下完的文件不算），没有可复制的。')
    into, files, taken = f'{ROOT}/{name}', [], set()
    for path, rel, st in found:
        target = work / into / rel
        if rel.casefold() in taken:   # 来源里两个名字只差大小写，Windows 上会落在同一个位置
            how = 'clash'
        elif target.exists():
            how = 'clash'
            if target.is_file() and not link._jump(target) and target.stat().st_size == st.st_size:
                how = 'have' if link._same(path, target) else 'compare'
        else:
            how = 'copy'
        taken.add(rel.casefold())
        files.append(dict(rel=f'{into}/{rel}', src=str(path), size=st.st_size, how=how))
    copy_bytes = sum(f['size'] for f in files if f['how'] == 'copy')
    free = shutil.disk_usage(work).free
    return dict(source=str(src), into=into, files=files, skipped=skipped, found=found, copy=sum(f['how'] == 'copy' for f in files),
                have=sum(f['how'] == 'have' for f in files), clash=[f['rel'] for f in files if f['how'] == 'clash'],
                copy_bytes=copy_bytes, copy_seconds=round(copy_bytes / link.RATE), free=free)


def _refuse(p):
    """太大或盘不够：回拒绝的话，不拒绝回 None。"""
    if p['copy_bytes'] > ONE_CALL_MOST:
        return (f'要复制 {p["copy"]} 个文件、共 {link.size_words(p["copy_bytes"])}，一次最多复制 {link.size_words(ONE_CALL_MOST)}，没有复制。'
                '请把来源拆成几个小一点的子文件夹，分别 sources import（每个子文件夹用同一个 --group 名字就进同一个分组）；'
                '整份电影片源不用复制，用 sources add 做硬链接；实在要整份复制，请用户在软件文件栏的「添加片源文件夹」里接。')
    if p['copy_bytes'] + link.KEEP_FREE > p['free']:
        short = p['copy_bytes'] + link.KEEP_FREE - p['free']
        return (f'要复制 {link.size_words(p["copy_bytes"])}，项目所在的盘只剩 {link.size_words(p["free"])}，复制完要至少留 {link.size_words(link.KEEP_FREE)}，'
                f'还差 {link.size_words(short)}，没有复制。先腾出地方（告诉用户），或者只复制其中一部分子文件夹。')
    return None


def _matches(item, target, emit, stopping):
    with open(item['src'], 'rb') as a, open(target, 'rb') as b:
        while True:
            if stopping and stopping():
                raise link.Bad('已停止核对，没有继续导入。')
            data = a.read(link.CHUNK)
            if data != b.read(link.CHUNK):
                return False
            if not data:
                return a.tell() == item['size']
            emit('comparing', file=item['rel'], checked=a.tell(), total=item['size'])


def run_import(work, args, emit, stopping=None):
    rest, group, go, it = [], None, False, iter(args)
    for a in it:
        if a == '--go':
            go = True
        elif a == '--group':
            group = next(it, None)
            if not group:
                raise link.Bad('--group 后面要写分组名，比如 --group 采访。')
        elif a.startswith('--'):
            raise link.Bad(f'不认识 {a}。写法：sources import "文件夹完整路径" [--group 分组名] [--go]')
        else:
            rest.append(a)
    if len(rest) != 1:
        raise link.Bad('import 后面写一个文件夹的完整路径，有空格要加引号。写法：sources import "文件夹完整路径" [--group 分组名] [--go]')
    p = plan(work, rest[0], group)
    refused = _refuse(p)
    if refused:
        return refused, 1
    kinds = _kinds(p['found'])
    head = f'{p["source"]} → {p["into"]}/：' + (f'要复制 {p["copy"]} 个文件（{kinds}），共 {link.size_words(p["copy_bytes"])}' if p['copy'] else '没有要复制的')
    tail = ''.join([f'；已有一模一样的 {p["have"]} 个，跳过' if p['have'] else '',
                    f'；{len(p["clash"])} 个名字被不同内容的文件占着，不会覆盖（{"、".join(p["clash"][:3])}）' if p['clash'] else '',
                    f'；另有 {p["skipped"]} 个不是视频、音频、图片、字幕的文件不复制' if p['skipped'] else ''])
    pending = [f for f in p['files'] if f['how'] == 'compare']
    if not go:
        if pending:
            amount = link.size_words(sum(f['size'] for f in pending))
            tail += f'；还有 {len(pending)} 个同名文件要核对，来源和项目各读 {amount}，时间另计'
        return (head + tail + f'。复制粗估{link.time_words(p["copy_seconds"])}，项目所在的盘现在剩 {link.size_words(p["free"])}。'
                + ('这是预览，什么都没复制。' if p['copy'] or pending else '') + ('确认后在同一条命令后面加 --go。' if p['copy'] or pending else '')), 0
    for item in pending:
        _check_place(work, Path(p['into']).name)
        target = Path(work) / item['rel']
        if not link._within(link._real(work), link._real(target)) or link._jump(target):
            raise link.Bad('核对时目标位置变了，请重新预览。')
        if _matches(item, target, emit, stopping):
            p['have'] += 1
        else:
            p['clash'].append(item['rel'])
    root, copied, failed, saved = link._project(work), [], [], []
    for f in p['files']:
        if f['how'] != 'copy':
            continue
        target = root / f['rel']
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            link._copy(f['src'], target, lambda n: None)
            copied.append(f['rel'])
        except link.SavedCopy as error:
            saved.append(f'{f["rel"]}：{error.message(root)}')
        except FileExistsError:
            failed.append(f'{f["rel"]}：复制期间出现同名文件，已保留，请换个分组')
        except OSError as error:
            failed.append(f'{f["rel"]}：{link.why(error)}')
    emit('imported', into=p['into'], copied=len(copied), failed=len(failed) + len(saved))
    lines = [f'复制了 {len(copied)} 个文件（共 {link.size_words(sum(f["size"] for f in p["files"] if f["rel"] in copied))}）到 {p["into"]}/，是项目自己的一份，能改名、挪分组、删（assets rename / group / delete）。'
             + (f'已有一模一样的 {p["have"]} 个没动。' if p['have'] else '')]
    if p['clash']:
        lines.append(f'{len(p["clash"])} 个名字被不同内容的文件占着，没复制：{"、".join(p["clash"][:5])}。想要就先把 {p["into"]}/ 里同名的改名，或换个 --group 再导。')
    if saved:
        lines.extend(saved)
    if failed:
        lines.append(f'{len(failed)} 个没复制成：' + '；'.join(failed[:5]) + '。关掉开着它们的软件，同一条命令再跑一次就只补这几个。')
    lines.append('接着可以 assets scan 给新素材建索引。')
    return '\n'.join(lines), 1 if failed or saved else 0
