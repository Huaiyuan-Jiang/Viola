"""剪映草稿交付前的提示。命令由核心交给 draftcheck，窗口由桥接调用同一条命令。"""
import re
from pathlib import Path

from . import saved_review as safe

_UNCHECKED = '剪映草稿的剪辑点未核。请先运行 draftcheck --ep 集名，按用户要求核对长段。'
_DRAFT = re.compile(r'剪映(?:的|可编辑的?)?(?:草稿|工程|项目)|(?:草稿|工程)(?:包|文件)?(?:用|给|交给)剪映')
_DECLINE = re.compile(r'不(?:用|需要|要|交|做|出|给|必|带|含)|别(?:做|交|给|导出)|取消|只(?:交|给|要|出)成片')


def requested(ctx):
    heard = ctx.get('heard')
    if not callable(heard):
        return False
    wanted = False
    for said, _ in heard():
        for clause in re.split(r'[，。；！？,\n]', said or ''):
            if _DRAFT.search(clause):
                wanted = not _DECLINE.search(clause)
            elif re.search(r'只(?:交|给|要|出)成片', clause):
                wanted = False
    return wanted


def inspect(file, hand):
    """只传一个直接位于时间线目录下的文件。不能把页面传来的参数转成任意命令。"""
    safe.relative(file, '时间线', '.json')
    name = file.split('/')[1]
    if not callable(hand) or not name.endswith('.json'):
        return _UNCHECKED
    try:
        result = hand(name, file)
    except (ImportError, OSError, ValueError, TypeError, RuntimeError):
        return _UNCHECKED
    if (not isinstance(result, tuple) or len(result) != 2 or type(result[1]) is not int
            or not isinstance(result[0], str) or not result[0].strip()):
        return _UNCHECKED
    text, code = result
    return ('剪映草稿的剪辑点还要核对。\n' if code else '剪映草稿的剪辑点检查结果如下。\n') + text.strip()


def window(folder, edit, check):
    try:
        if set(edit) != {'style', 'file', 'hash'} or edit['style'] != 'draftPoints':
            return dict(message=_UNCHECKED)
        root = Path(folder)
        file = edit['file']
        safe.timeline(root, file, edit['hash'])

        def hand(_name, rel):
            result = check(['--ep', rel], {'work': str(root)})
            return (result, 0) if isinstance(result, str) else result

        text = inspect(file, hand)
        safe.timeline(root, file, edit['hash'])
        return dict(message=text)
    except safe.ERRORS:
        return dict(message='剪辑点未核。请重新打开已保存的这一集，确认时间线文件和上层文件夹都不是链接。')
