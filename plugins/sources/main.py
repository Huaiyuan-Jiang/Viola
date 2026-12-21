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
    if done['linked']:
        lines.append(f'{len(done["linked"])} 个做成了硬链接，没占第二份空间。它们和原片是同一份数据，已设只读：'
                     '只能读、看画面、放进时间线和导出；不要往这些文件上写（ffmpeg -y、覆盖、编辑），要处理就另存到 时间线/处理过的素材/。')
    if done['copied']:
        lines.append(f'{len(done["copied"])} 个复制进来了。')
    if done['have']:
        lines.append(f'{len(done["have"])} 个之前已经接过，没动。')
    if done['clash']:
        lines.append(f'{len(done["clash"])} 个没接：项目里同一个位置已经有别的文件（{"、".join(done["clash"][:5])}）。')
    if done['failed']:
        lines.append('没接上的：' + '；'.join(f'{f["rel"]}：{f["why"]}' for f in done['failed'][:5]))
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
    words = {'ok': '在', 'gone': '项目里的这个名字被删了', 'changed': '项目里的这个名字现在是另一个文件，不再是接进来的那份'}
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
            return imp.run_import(work, args[1:], emit)
        if args[0] == 'list' and len(args) == 1:
            return _list(work)
        if args[0] == 'remove' and len(args) == 2:
            done = link.remove(work, args[1])
            emit('unlinked', removed=len(done['removed']))
            return (f'取消了 {len(done["removed"])} 个，只删了项目里的名字，原片还在原来的位置。'
                    + (f'另有 {len(done["kept"])} 个名字已经换成别的文件，没删，只从记录里去掉了。' if done['kept'] else '')
                    + (f'还有 {len(done["busy"])} 个正被别的软件开着（或者有成员正在干活，软件锁着原片，这一轮做完就放开），删不掉，留着只读、还在记录里（{"、".join(done["busy"][:5])}）；请用户关掉开着它的软件、或者等成员这一轮做完再取消一次。' if done['busy'] else ''))
        return f'看不懂这条：sources {" ".join(args)}\n{USAGE}', 1
    except link.Bad as error:
        return str(error), 1
    except OSError as error:
        return f'没做成：{link.why(error)}。看看路径和权限，或者告诉用户。', 1
