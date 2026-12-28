"""netdisk：列百度网盘目录、下载、上传、核对大小、建分享、列出待清理文件。授权过期只报告，不续期。"""
import argparse
import os
import time
from pathlib import Path

from . import baidu

USAGE = ('用法：netdisk list [/网盘目录]；netdisk get /网盘文件… [--into 工作目录里的文件夹]；'
         'netdisk put 本机文件或文件夹… --to /网盘目录 [--overwrite]；netdisk check 本机文件或文件夹… --to /网盘目录；'
         'netdisk share /网盘路径… [--days 0|1|7|30] [--pwd 四位提取码] --confirm-public；netdisk rm /网盘路径… --list-only（只列清单）。'
         '例如 netdisk list /客户素材，然后 netdisk get /客户素材/录音.wav')
COMMANDS = ('list', 'get', 'put', 'check', 'share', 'rm')
BUDGET = 100   # 一次调用最多下这么多秒，没下完的交给后台


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise baidu.Bad(f'参数写法不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='netdisk', add_help=False)
    sub = p.add_subparsers(dest='cmd', required=True, parser_class=Parser)
    sub.add_parser('list', add_help=False).add_argument('where', nargs='?', default='/')
    g = sub.add_parser('get', add_help=False)
    g.add_argument('paths', nargs='+')
    g.add_argument('--into')
    for name in ('put', 'check'):
        c = sub.add_parser(name, add_help=False)
        c.add_argument('paths', nargs='+')
        c.add_argument('--to', required=True)
        if name == 'put':
            c.add_argument('--overwrite', action='store_true')
    s = sub.add_parser('share', add_help=False)
    s.add_argument('paths', nargs='+')
    s.add_argument('--days', type=int, default=0)
    s.add_argument('--pwd')
    s.add_argument('--confirm-public', action='store_true')
    r = sub.add_parser('rm', add_help=False)
    r.add_argument('paths', nargs='+')
    r.add_argument('--list-only', '--confirm-delete', action='store_true')
    return p


def size_text(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.0f} {unit}' if unit == 'B' else f'{n:.1f} {unit}'
        n /= 1024


def one(rows):
    return '\n'.join(rows)


def run(args, ctx):
    """每条命令回话的末尾，令牌剩不到七天就提一句还剩几天。"""
    out = work(args, ctx)
    text, code = out if isinstance(out, tuple) else (out, 0)
    note = baidu.expiry_note(os.environ.get('CREATOR_USER_DIR', '').strip()) if args and args[0] in COMMANDS and text != baidu.EXPIRED else ''
    text = text + ('\n' + note if note else '')
    return (text, code) if isinstance(out, tuple) else text


def work(args, ctx):
    if args and args[0] in ('help', '--help', '-h'):
        return USAGE, 0
    if not args or args[0] not in COMMANDS:
        return USAGE, 1
    user_dir = os.environ.get('CREATOR_USER_DIR', '').strip()
    try:
        a = parser().parse_args(args)
        if a.cmd == 'share' and not a.confirm_public:
            return ('没有建分享：分享链接是对外公开的，拿到链接和提取码的人都能下载。请先让用户确认要公开，再在命令里加 --confirm-public 重发。', 1)
        if a.cmd == 'rm' and not a.list_only:
            return ('加 --list-only 查看清单。旧参数 --confirm-delete 也只列清单，小薇不会删除网盘文件。', 1)
        if a.cmd == 'list':
            where = baidu.remote(a.where)
            rows = baidu.listing(where, baidu.read_token(user_dir))
            if not rows:
                return f'网盘的 {where} 是空的。'
            return f'网盘 {where}：\n' + '\n'.join(f'{"[文件夹] " if r["folder"] else ""}{r["path"]}' + ('' if r['folder'] else f'\t{size_text(r["size"])}')
                                                 for r in rows)
        if a.cmd == 'put':
            token = baidu.read_token(user_dir)
            until = time.monotonic() + BUDGET
            plan = baidu.upload_plan(ctx['work'], a.paths, a.to, ctx.get('stopping'))
            done, kept, failed, left = baidu.upload(ctx['work'], ctx.get('scratch'), plan, a.to, token,
                                                    overwrite=a.overwrite, until=until, stopping=ctx.get('stopping'))
            emit = ctx.get('emit')
            if emit:
                emit('uploaded', count=len(done), failed=len(failed), left=len(left[0]) if left else 0)
            lines = [f'传好了 {p}，{size_text(n)}（{n} 字节）' for p, n in done] + kept + [f'没传成 {p}：{why}' for p, why in failed]
            if left:
                command = baidu.handoff(ctx['work'], token, 'put', left=left, to=a.to, overwrite=a.overwrite,
                                        scratch=str(ctx.get('scratch') or ''))
                lines.append('还有文件没传完，已传好的分片记下了。在后台接着传（用小工具的 later 命令）：' + command)
            return one(lines) or '没有要传的。', 1 if failed and not done else 0
        if a.cmd == 'check':
            rows = baidu.compare(ctx['work'], a.paths, a.to, baidu.read_token(user_dir))
            lines, bad = [], 0
            for local, path, mine, there in rows:
                if there is None:
                    bad += 1
                    lines.append(f'网盘上没有 {path}（本机 {mine} 字节）')
                elif there != mine:
                    bad += 1
                    lines.append(f'大小不一样 {path}：本机 {mine} 字节，网盘 {there} 字节')
                else:
                    lines.append(f'一致 {path}（{mine} 字节）')
            lines.append(f'核对了 {len(rows)} 个文件，{bad} 个有问题。' if bad else f'核对了 {len(rows)} 个文件，大小都一致（只比大小，没比内容）。')
            return one(lines), 1 if bad else 0
        if a.cmd == 'share':
            link, pwd = baidu.share(a.paths, baidu.read_token(user_dir), days=a.days, pwd=a.pwd)
            life = '永久' if a.days == 0 else f'{a.days} 天'
            return f'分享建好了：{link}\n提取码：{pwd}\n有效期：{life}。这个链接是公开的，只发给该收的人。', 0
        if a.cmd == 'rm':
            _, refused = baidu.remove(ctx['work'], ctx.get('scratch'), [baidu.remote(p) for p in a.paths], baidu.read_token(user_dir))
            lines = ['网盘只能按名字删，可能误删同名的新文件。小薇只列清单，不代删。']
            lines.extend(f'{p}：{why}' for p, why in refused)
            return one(lines), 1
        paths = [baidu.remote(p) for p in a.paths]
        token = baidu.read_token(user_dir)
        done, failed, left = baidu.download(ctx['work'], paths, token, into=a.into, until=time.monotonic() + BUDGET)
        if left:
            command = baidu.handoff(ctx['work'], token, 'get', paths=left, into=a.into)
    except baidu.Bad as error:
        return str(error), 1
    except OSError as error:   # 存放位置只读、被别的软件占着、没有权限
        return busy(error, ctx), 1
    except (AttributeError, TypeError, KeyError, ValueError, RecursionError):   # 接口回的东西形状不对、没想到的：说一句，不抛调用栈
        return baidu.UNREADABLE, 1
    emit = ctx.get('emit')
    if emit:
        emit('downloaded', count=len(done), failed=len(failed), left=len(left))
    lines = [f'下好了 {p}' for p in done] + [f'没下成 {p}：{why}' for p, why in failed]
    if left:
        lines.append(f'两分钟内没下完，还剩 {len(left)} 个（半截的已删掉）。在后台接着下（用小工具的 later 命令）：' + command)
    return '\n'.join(lines) or '没有要下的。', 1 if failed and not done else 0


def busy(error, ctx):
    """读写文件出错时给 AI 和用户的一句话：只写项目里的相对位置（项目外的只写文件名），不带本机的完整路径和原始报错。"""
    where = ''
    if getattr(error, 'filename', None):
        path, work = Path(os.path.abspath(error.filename)), Path(os.path.abspath(ctx.get('work') or '.'))
        where = path.relative_to(work).as_posix() if path.is_relative_to(work) else path.name
    why = '没有权限，或者被别的软件占着' if isinstance(error, PermissionError) else '读写出错'
    return f'{where or "要用的文件"} 打不开（{why}），这次没有做成。请用户关掉占着它的软件、看一下权限后再试。'
