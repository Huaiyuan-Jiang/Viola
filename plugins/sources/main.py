"""sources：把用户点名的项目外片源文件夹接进项目，不用整份复制（干活的 AI 用）。做法在 link.py。"""
from pathlib import Path

from . import imp, link

USAGE = ('用法：\n'
         '  sources add "片源文件夹的完整路径" [--name 文件夹名] [--copy]   接进项目的 素材/片源/ 下\n'
         '  sources list                                                     看接进来的有哪些、还在不在\n'
         '  sources remove 素材/片源/名字[/文件]                              取消接入（只删项目里的名字，原片不动）')
HERE_MOST = 3 * 2 ** 30   # 在这条命令里最多复制多少：一条命令要在两分钟内回话，再大的交给用户在软件里复制


def _flags(args):
    rest, name, copy = [], None, False
    it = iter(args)
    for a in it:
        if a == '--copy':
            copy = True
        elif a == '--name':
            name = next(it, None)
            if not name:
                raise link.Bad('--name 后面要写文件夹名。')
        elif a.startswith('--'):
            raise link.Bad(f'不认识 {a}。\n{USAGE}')
        else:
            rest.append(a)
    return rest, name, copy


def _failures(rows):
    saved = [f for f in rows if f.get('saved')]
    other = [f for f in rows if not f.get('saved')]
    shown = saved + other if len(rows) <= 5 else saved[:5]
    parts = [f'{f["rel"]}：{f["why"]}' for f in shown]
    if len(saved) > 5:
        parts.append(f'另有 {len(saved) - 5} 个文件已保留，请到项目文件夹核对')
    if len(rows) > 5 and other:
        parts.append(f'{"其余" if saved else "共"} {len(other)} 个没接上，例如 {other[0]["rel"]}：{other[0]["why"]}')
    return '；'.join(parts)


def _add(work, args, emit):
    rest, name, copy = _flags(args)
    if len(rest) != 1:
        raise link.Bad(f'add 后面写一个片源文件夹的完整路径，有空格要加引号。\n{USAGE}')
    if copy:
        p = link.plan(work, rest[0], name)
        if p['copy_bytes'] > HERE_MOST:
            return (f'要复制 {p["copy"]} 个文件、共 {link.size_words(p["copy_bytes"])}，超过这条命令能等的时间，没有复制。'
                    f'请用户在软件文件栏的「添加片源文件夹」里接这个文件夹（那里能看进度、能停），接好以后再继续。'), 1
    done = link.add(work, rest[0], name, copy=copy)
    emit('linked', into=done['into'], linked=len(done['linked']), copied=len(done['copied']), need_copy=len(done['need_copy']))
    lines = [f'接到了项目的 {done["into"]}/（来自 {done["source"]}）。']
    if done['failed']:
        lines = ['没接上的：' + _failures(done['failed'])] + (lines if done['linked'] or done['copied'] else [])
    if done['linked']:
        lines.append(f'{len(done["linked"])} 个做成了硬链接，没占第二份空间。它们和原片是同一份数据，已设只读：'
                     '只能读、看画面、放进时间线和导出；不要往这些文件上写（ffmpeg -y、覆盖、编辑），要处理就另存到 时间线/处理过的素材/。')
    if done['copied']:
        lines.append(f'{len(done["copied"])} 个复制进来了。')
    if done['have']:
        lines.append(f'{len(done["have"])} 个之前已经接过，没动。')
    if done['clash']:
        lines.append(f'{len(done["clash"])} 个没接：项目里同一个位置已经有别的文件（{"、".join(done["clash"][:5])}）。')
    if done['skipped']:
        lines.append(f'跳过了 {done["skipped"]} 个不是视频、音频、图片、字幕的文件（含没下完的）。')
    if done['need_copy']:
        lines.append(f'还有 {len(done["need_copy"])} 个和项目不在同一个盘（或者那个盘做不了硬链接），要复制才能用：共 {link.size_words(done["copy_bytes"])}，'
                     f'粗估{link.time_words(done["copy_seconds"])}，项目所在的盘现在剩 {link.size_words(done["free"])}。'
                     '先把这几个数告诉用户、问要不要复制，用户同意了再跑同一条命令加 --copy；不同意就只用已经接上的。')
    return '\n'.join(lines)


def _list(work):
    got = link.listing(work)
    if not got['files']:
        return '这个项目还没有接进来的片源。'
    words = {'ok': '在', 'gone': '项目里的这个名字被删了', 'changed': '项目里的这个名字现在是另一个文件，不再是接进来的那份',
             'legacy_copy': '旧版复制进来的，无法确认现在的文件是否还是当时那份'}
    lines = [f'{f["into"]}/ 来自 {f["from"]}' for f in got['folders']]
    lines += [f'- {e["rel"]}（{"硬链接，只读" if e["how"] == "link" else "复制的"}，{link.size_words(e.get("size", 0))}）：{words[e["state"]]}'
              + ('' if e['origin_there'] else '；原来的位置已经没有这个文件了') for e in got['files'][:200]]
    if len(got['files']) > 200:
        lines.append(f'……一共 {len(got["files"])} 个，只列了前 200 个。')
    return '\n'.join(lines)


def run(args, ctx):
    work = Path(ctx['work'])
    emit = ctx.get('emit') or (lambda *a, **k: None)
    if not args or args[0] in ('-h', '--help', 'help') or any(x in ('-h', '--help') for x in args):   # sources list -h、add --help 也是要写法，退 0
        return USAGE, 0 if args else 1
    try:
        if args[0] == 'add':
            return _add(work, args[1:], emit)
        if args[0] == 'import':
            return imp.run_import(work, args[1:], emit, ctx.get('stopping'))
        if args[0] == 'list' and len(args) == 1:
            return _list(work)
        if args[0] == 'remove' and len(args) == 2:
            done = link.remove(work, args[1])
            emit('unlinked', removed=len(done['removed']))
            old = set(done['legacy_copies'])
            kept = [rel for rel in done['kept'] if rel not in old]
            return ((f'取消了 {len(done["removed"])} 个，原片还在。' if done['removed'] else '取消了 0 个。')
                    + (f'已按旧版记录将 {done["legacy_restored"]} 个原片恢复可写。'
                       '如果你曾自己把原片设为只读，请在文件属性里重新勾选「只读」。' if done['legacy_restored'] else '')
                    + (f'旧版复制进来的文件无法自动核对，已保留{"、".join(done["legacy_copies"])}。'
                       '请先核对原片和项目里的文件。确认原片还在、内容一致且项目不再需要这份副本后，可在项目文件夹里手动删除副本。' if old else '')
                    + (f'没法确认可以安全删除，已保留{"、".join(kept)}。' if kept else '')
                    + (f'暂时读不了或删不掉，已保留{"、".join(done["busy"])}，稍后可再试。' if done['busy'] else '')
                    + (f'这个盘不支持软件替你删，{"、".join(done["stuck"])}还留在项目文件夹里。'
                       '请先确认原文件还在原来的位置，再去手动删除。' if done['stuck'] else ''))
        return f'看不懂这条：sources {" ".join(args)}\n{USAGE}', 1
    except link.Bad as error:
        return str(error), 1
    except OSError as error:
        return f'没做成：{link.why(error)}。看看路径和权限，或者告诉用户。', 1
