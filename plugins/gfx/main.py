"""gfx：解说类视频里常用的几种图形做法。每种一条命令：做出来的是放进 时间线/处理过的素材/ 的图或短片，或者直接给出放进时间线的 cut 命令。
字体、颜色、大小都能用 --style 或项目里的 时间线/图形样式.json 改，软件只给一套朴素的默认值。"""
import os
from pathlib import Path

from . import traced
from .common import Bad

HELP = '''gfx：做视频里的图形。做好的文件都在 时间线/处理过的素材/，回话里写明多长、怎么用 cut 放进时间线。
- gfx frames 素材 --from 帧 --to 帧 [--slow 4] [--region 名:x,y,w,h] [--pattern 2] [--set 帧号=新|同] [--table]
  逐帧演示：先原速放一遍，再慢放一帧一帧停，每帧标「新」「同」，带帧号和 24 格小时间轴。先加 --table 只看判定表。
- gfx card 说明|引文|章节 "第一行\\n第二行" [--source 出处] [--bg 透明|颜色如1d2f9c|底图] [--reveal] [--size 1920x1080]：文字卡（说明卡、引文卡、章节标题卡）；编号单子加 --reveal 出逐项出现的几张，位置不跳。
- gfx board 图 [图 …最多 6 张] [--layout auto|stack|row|grid] [--bg 渐变|模糊] [--caption 说明字]：竖屏公告查正文字高和字幕留白，可填 --min-px 32 --subtitle-top 0.70。
- gfx chart bars|timeline|chain --data 表.json [--title 标题]：柱状图、时间轴、来源链。
- gfx credit 集名 --film 片名 [--match 文件名里的字]：每个电影片段在画面上多久，左下角「*选自电影《片名》」就标多久。
- gfx chapters 集名 --chapters "章名@秒,章名@秒,…"：贴底边的章节进度条，走到哪一章亮到哪一章。
- gfx mark 素材 [--frame 帧] [--circle x,y,r] [--box x,y,w,h] [--find "图上的字"] [--arrow x1,y1,x2,y2] [--text x,y,字] [--grid]：定格加圈、框、箭头、字；要框图上的某几个字直接写 --find "那几个字"（软件认字定位，不用量坐标）；别的不知道坐标先只写 --grid，出一张带坐标格子的图。这是定格的一张图；要圈、箭头、名字跟着视频里走动的人，用 cut text 放「◯」「↙」和名字，再 post 跟住。
- gfx find 素材 ["要找的字" …]：截图找字看原文、相似度和框图，多处命中核图后用 @2 指第二处。
- gfx pair 左素材 右素材 [--left-from 帧] [--right-from 帧] [--frames 帧数] [--titles 左标题|右标题]：左右（或上下）并排对比，按帧对齐。
- gfx overlay 图 集名 --at 秒 --dur 秒 [--pos 右下] [--height 像素] [--in 0.5] [--out 0.5]：叠一张带透明底的图（比如主持人形象），进出场缓动。
- 会动的图文包装叠在实拍上（弹出来的标题卡、柱子慢慢长高的图表）不在 gfx 里：一样东西建一个透明叠加层，anim new 名字 --like 集名 --overlay，anim add 名字 标题|柱状 …（--place 摆位置），anim put 名字 集名 --at 秒 放到实拍上面那几秒；同一个动画里的几场是首尾接着放的，要各自到点出现就分开建。滑进来的人名条用 cut style 集名 tpl-lower-third。
- gfx style：样式文件怎么写（字体、颜色、字号倍数），写一份默认的到 时间线/图形样式.json。
每条命令只敲 gfx 子命令 看它自己的写法。'''

COMMANDS = ('frames', 'card', 'board', 'chart', 'credit', 'chapters', 'mark', 'find', 'pair', 'overlay', 'style')


@traced.told
def run(args, ctx):
    if not args or args[0] in ('help', '-h', '--help'):
        return HELP, 0
    sub, rest = args[0], list(args[1:])
    if sub not in COMMANDS:
        return f'gfx 没有 {sub} 这条命令。\n{HELP}', 1
    try:
        if sub == 'frames':
            from . import frames as mod
        elif sub == 'card':
            from . import card as mod
        elif sub == 'board':
            from . import board as mod
        elif sub == 'chart':
            from . import chart as mod
        elif sub == 'credit':
            from . import credit as mod
        elif sub == 'chapters':
            from . import chapters as mod
        elif sub == 'mark':
            from . import mark as mod
        elif sub == 'find':
            from . import find as mod
        elif sub == 'pair':
            from . import pair as mod
        elif sub == 'overlay':
            from . import overlay as mod
        else:
            from . import style as mod
        if rest[:1] in (['help'], ['-h'], ['--help']):   # 「gfx card --help」是在看写法，不是写错了
            return f'写法：{mod.USAGE}', 0
        if not rest and sub != 'style':
            return f'写法：{mod.USAGE}', 1
        made, emit = [], ctx.get('emit')

        def keep(kind, **fields):   # 记下这条命令做出的文件，交回前写进 图形来源.jsonl
            if kind == 'made' and fields.get('file'):
                made.append(fields['file'])
                if fields.get('what') == '定格标注':   # 透明的标注层，里面没有素材的画面
                    traced.keep(ctx['work'], fields['file'], [], '图形')
                elif fields.get('what') != '定格标注合成图' and Path(fields['file']).suffix.lower() in traced.KINDS:   # 合成图交出来的时候已经记过
                    traced.made(ctx['work'], fields['file'], '图形')
            if callable(emit):
                emit(kind, **fields)
        cues, kept, inside = {}, {}, {}
        reply, code = mod.run(rest, dict(ctx, emit=keep, cues=cues, kept_card=kept, inside=inside))
        if code == 0 and made:
            note = kept.pop('note', '')
            notice = kept.pop('notice', None)
            if notice and (not ctx.get('job') or mod.first_warning(ctx, notice[0])):
                note = notice[1]
            reply = remember(ctx, made, ['gfx', sub, *rest], reply, cues, kept, inside)
            if note:
                reply += '\n- ' + note
        return reply, code
    except Bad as error:
        return str(error), 1
    except OSError as error:   # 目标文件只读、被别的软件占着、没有权限
        return busy(error, ctx), 1
    except ImportError as error:
        return f'gfx {sub} 还没装好（{error.name}）。', 1


def remember(ctx, made, argv, reply, cues, kept=None, read_in=None):
    """每做出一个文件，在 时间线/处理过的素材/图形来源.jsonl 末尾记一行：文件、做它的整条命令、时间。
    交付后想核对「某一秒那张合成图是哪张原图做的」，软件没记，模型写了好几版比对像素的脚本。写不进去只少这一条记录，不耽误命令本身。"""
    import json
    import shlex
    import time
    from .common import OUT, own_folder, inside
    try:
        book = own_folder(ctx['work'], OUT) / '图形来源.jsonl'
        command = ' '.join(shlex.quote(str(x)) if '\n' in str(x) or '\\' in str(x) or any(c in str(x) for c in ' \'"') else str(x) for x in argv)
        if book.is_symlink() or book.resolve() != book or book.exists() and book.stat().st_nlink > 1:
            raise Bad('图形来源记录是链接。')
        with open(book, 'a', encoding='utf-8') as f:
            for file in made:
                receipt = {}
                if kept and ctx.get('job') and callable(ctx.get('emit')):
                    import hashlib
                    _, path = inside(ctx['work'], file)
                    with path.open('rb') as image:
                        digest = hashlib.file_digest(image, 'sha1').hexdigest()
                    ctx['emit']('card_kept', path_id=hashlib.sha256(file.encode()).hexdigest(), digest=digest, **kept)
                    receipt['核对任务'] = ctx['job']
                f.write(json.dumps({'文件': file, '命令': command, **receipt, **({'口播卡': cues[file]} if file in cues else {}), **({'框内': read_in[file]} if read_in and file in read_in else {}), '时间': time.strftime('%Y-%m-%d %H:%M:%S')}, ensure_ascii=False) + '\n')
    except (OSError, Bad):
        return reply
    return reply + f'\n- 做了哪个文件、用的哪条命令，都记在 {OUT}/图形来源.jsonl（每行一个文件），以后要查哪张图怎么做的看它，不用比对像素。'


def busy(error, ctx):
    """读写文件出错时给 AI 和用户的一句话：只写项目里的相对位置（项目外的只写文件名），不带本机的完整路径和原始报错。"""
    where = ''
    if getattr(error, 'filename', None):
        path, work = Path(os.path.abspath(error.filename)), Path(os.path.abspath(ctx.get('work') or '.'))
        where = path.relative_to(work).as_posix() if path.is_relative_to(work) else path.name
    why = '没有权限，或者被别的软件（比如看图软件、播放器）占着' if isinstance(error, PermissionError) else '读写出错'
    return f'{where or "要用的文件"} 打不开（{why}），这次没有做成。请用户关掉占着它的软件、看一下权限后再试。'
