"""补的命令接进 cut：template（成片模板、片头片尾、存成模板）、quick（一键成片）、sticker（贴纸库）、fav（收藏）。
ops.py 末尾调一次 register；cut fx search 在 fx_cmd.py 开头转给 fav_cmd。"""
from . import fav_cmd, sticker_cmd, tpl_cmd


def _template(work, me, argv):
    return tpl_cmd.command(work, me, argv)


def _quick(work, me, argv):
    if not argv or argv[0] in ('-h', '--help', 'help'):
        return f'写法：{tpl_cmd.QUICK_USAGE}\n{tpl_cmd.QUICK_HOW}'
    return tpl_cmd.cmd_quick(work, me, argv)


_PENDING = []


def register(*tables):
    """ops.py 末尾调。先 import 的是 tpl_cmd、sticker_cmd、fav_cmd 里的一个时，ops 跑到这里那个文件还没跑完、
    拿不到它的命令和说明：先记着，等它跑完在文件末尾调 retry() 再接上。"""
    _PENDING[:] = [tables]
    retry()


def retry():
    if not _PENDING:
        return
    try:
        _register(*_PENDING[0])
    except AttributeError:
        return
    _PENDING.clear()


def _register(COMMANDS, USAGE, EXAMPLE, HOW, HOW_OF, ALIAS, OP_WORDS):
    COMMANDS.update(template=_template, quick=_quick, sticker=sticker_cmd.command, fav=fav_cmd.command)
    USAGE.update(template=tpl_cmd.USAGE, quick=tpl_cmd.QUICK_USAGE, sticker=sticker_cmd.USAGE,
                 fav='cut fav [list]；cut fav add 名字 [名字 …] [--kind 种类]；cut fav rm 名字（模板、片头片尾、贴纸、特效、转场、花字、滤镜都能收藏）')
    EXAMPLE.update(template=tpl_cmd.EXAMPLE, quick=tpl_cmd.QUICK_EXAMPLE, sticker=sticker_cmd.EXAMPLE, fav='cut fav add vlog-daily face-lol tpl-hype')
    HOW.update(template=tpl_cmd.HOW, quick=tpl_cmd.QUICK_HOW, sticker=sticker_cmd.HOW,
               fav='收藏跟着人走：存在用户自己的文件夹里，换项目也在；cut template search、cut sticker search、cut fx search 里收藏的排前面、带★。')
    HOW_OF.update(template='template', quick=('quick', 'template'), sticker='sticker', fav='fav')
    for words, to in ((('templates', 'tpl', 'tmpl', 'intro', 'outro', 'opener', 'ending', 'title_card', 'jiantong', '模板', '剪同款', '片头', '片尾', '套模板'), 'template'),
                      (('oneclick', 'one_click', 'autocut', 'auto_cut', 'auto_edit', 'autoedit', 'easy', '一键成片', '一键'), 'quick'),
                      (('stickers', 'emoji', 'emote', 'decal', '贴纸', '表情'), 'sticker'),
                      (('favorite', 'favourite', 'favorites', 'star', 'bookmark', 'collect', '收藏'), 'fav')):
        for w in words:
            ALIAS.setdefault(w, to)
    OP_WORDS.update(template='add', quick='new', sticker='add')   # fav 不改时间线，没有没改成那一句
