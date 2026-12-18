"""captions：字幕和文字的几种做法。每条命令出一份带透明底的字幕片（ProRes 4444 的 mov）或图（PNG），放进 时间线/处理过的素材/，
回话里写好放进时间线的 cut 命令。字体、颜色、描边、底条、位置、安全边距都写在样式文件里（captions style 看写法）。"""
import os
from pathlib import Path

from .common import Bad

HELP = '''captions：做字幕和文字。做好的透明字幕片放在 时间线/处理过的素材/，回话里有放进时间线的 cut 命令（只出文件，不改时间线）。
普通的口播字幕不走 captions：带口播表的活 material build 口播表 --ep 集名 出 字幕.srt，再 cut subs 集名 字幕.srt 放上；没有口播表的（现成配音、竖屏资讯）cut words 集名 --lines 1 --put。那样放上的是时间线上的文字轨，剪映草稿里能改字，换画幅自动重排。captions 只做这几样：逐字高亮（words）、上下两行双语（bilingual）、要烧死固定样式的一层（srt）、点睛字（focus）。
- captions words 逐词时间.tsv [--from 秒] [--to 秒] [--look highlight|fill|pop] [--tone-from 底下的视频]：逐字字幕，说到哪个词哪个词亮起来、填色或弹一下；一行放不下自动分行、一页放不下自动翻页。逐词时间表是 material hear 出的 逐词时间.tsv。
- captions bilingual 上面那行.srt 下面那行.srt：双语字幕，上下两行各有各的样式，同时出一份合并的 srt。
- captions srt 字幕.srt [--preset 名] [--style 样式.json]：固定样式的整段字幕（烧录用的那一层）。条数多时 --format png 一条一张图。
- captions focus "字" --kind pop|rise|type|underline|zoom：点睛文字，一个词或一句话的出场动作：弹出、淡入上移、打字机、划线强调、放大。
- captions tone 视频 --from 秒 --to 秒：量底下画面有多亮，告诉你用深色字还是浅色字。words、bilingual、srt、focus 里写 --tone-from 视频 就每段自己量自己选。
- captions style [--write] [--preset 名]：样式文件怎么写（字体、字号、颜色、描边、底条、位置、安全边距），和现成的几套预设。
每条命令只敲 captions 子命令 看它自己的写法。'''

ROUTE = '普通的口播字幕不走 captions：带口播表的活 material build 口播表 --ep 集名 出 字幕.srt，再 cut subs 集名 字幕.srt 放上；没有口播表的（现成配音、竖屏资讯）cut words 集名 --lines 1 --put。那样放上的是时间线上的文字轨，剪映草稿里能改字，换画幅自动重排。captions 只做这几样：逐字高亮（words）、上下两行双语（bilingual）、要烧死固定样式的一层（srt）、点睛字（focus）。'   # 字幕走哪条路替成员定掉

COMMANDS = ('words', 'bilingual', 'srt', 'focus', 'tone', 'style')


def run(args, ctx):
    if not args or args[0] in ('help', '-h', '--help'):
        return HELP, 0
    sub, rest = args[0], list(args[1:])
    if sub not in COMMANDS:
        return f'captions 没有 {sub} 这条命令。\n{HELP}', 1
    try:
        if sub == 'words':
            from . import words as mod
            usage, call = mod.USAGE, mod.run
        elif sub == 'bilingual':
            from . import subs as mod
            usage, call = mod.USAGE_BI, mod.run_bilingual
        elif sub == 'srt':
            from . import subs as mod
            usage, call = mod.USAGE_SRT, mod.run_srt
        elif sub == 'focus':
            from . import focus as mod
            usage, call = mod.USAGE, mod.run
        elif sub == 'tone':
            from . import tone as mod
            usage, call = mod.USAGE, mod.run
        else:
            from . import style as mod
            usage, call = mod.USAGE, mod.run
        if (not rest and sub != 'style') or (rest and rest[0] in ('help', '-h', '--help')):   # 只敲子命令、或者带 --help，都是在问写法
            return f'写法：{usage}', 0
        got = call(rest, ctx)
        if sub == 'srt' and isinstance(got, tuple) and got[1] == 0:   # 做成了也提一句：普通口播字幕走 cut subs，两样别叠成两层
            return f'{got[0]}\n这一层是烧死样式的透明字幕片。{ROUTE}时间线上已经有 cut subs 或 cut words 放的字幕轨，就别再叠这一层。', 0
        return got
    except Bad as error:
        return str(error), 1
    except OSError as error:   # 目标文件只读、被别的软件占着、没有权限
        return busy(error, ctx), 1
    except ImportError as error:
        return f'captions {sub} 还没装好（{error.name}）。', 1


def busy(error, ctx):
    """读写文件出错时给 AI 和用户的一句话：只写项目里的相对位置（项目外的只写文件名），不带本机的完整路径和原始报错。"""
    where = ''
    if getattr(error, 'filename', None):
        path, work = Path(os.path.abspath(error.filename)), Path(os.path.abspath(ctx.get('work') or '.'))
        where = path.relative_to(work).as_posix() if path.is_relative_to(work) else path.name
    why = '没有权限，或者被别的软件（比如看图软件、播放器）占着' if isinstance(error, PermissionError) else '读写出错'
    return f'{where or "要用的文件"} 打不开（{why}），这次没有做成。请用户关掉占着它的软件、看一下权限后再试。'
