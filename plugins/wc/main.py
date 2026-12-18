"""样例插件：数一个文本文件有多少行、多少个字。照着它改，不要把它当成真能力。"""
from pathlib import Path


def run(args, ctx):
    if len(args) != 1:
        return '用法：wc 文件路径（相对工作目录），一次数一个文件。例如 wc 稿子/旁白.txt', 1
    work = Path(ctx['work']).resolve()
    target = (work / args[0]).resolve()
    if work not in target.parents:
        return f'{args[0]} 在工作目录外面，这里只数工作目录里的文件。', 1
    inner = target.relative_to(work).parts
    if inner[0].lower() == '.creator' and not (len(inner) > 1 and inner[1].lower() == 'scratch'):
        return f'{args[0]} 在 .creator 里，是软件自己的内部文件，不数（.creator/scratch 除外）。', 1
    if not target.is_file():
        return f'找不到 {args[0]}。检查路径是不是相对工作目录写的，文件名有没有写错。', 1
    try:
        text = target.read_text(encoding='utf-8', errors='replace')
    except OSError as error:   # 被别的软件独占打开、没有权限：说一句人话，不带本机的完整路径
        why = '没有权限，或者被别的软件（比如 Word、记事本）占着' if isinstance(error, PermissionError) else '读不出来'
        return f'{args[0]} 打不开（{why}）。请用户关掉占着它的软件再试。', 1
    lines, chars = len(text.splitlines()), len(''.join(text.split()))
    ctx['emit']('counted', path=args[0], lines=lines, chars=chars)
    return f'{args[0]}：{lines} 行，{chars} 个字（不算空白）。'
