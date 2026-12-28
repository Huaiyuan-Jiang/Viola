"""anim：一句话做一段 MG 动画（3D 也从这里进），渲成视频，放进时间线。
做法：先排分镜（每场用模板，几个参数就出；要特别的才手写一场），一场一个小文件，装配和检查交给软件，渲染用软件带的 HyperFrames。"""
import argparse
import hashlib
import json
import math
import re
import time

from . import build, lands
from . import lottie as LOT
from . import pieces
from . import plate as PL
from . import card_size, says
from . import templates as T
from . import work as W
from .work import Bad

try:
    from . import three   # 3D 的子目录：模板、建模（见 README「3D 怎么接进来」）
except ImportError:
    three = None

HELP = '''anim：做一段动画（MG 文字、数字、图表动画；3D 见 anim 3d help），渲成视频放进时间线。
最快，一条命令建好、渲好，回话给放进时间线的命令：
- 口播里讲的意思弹成字卡（要点卡、重点）：anim make 名字 要点 --says 集名@起-止 --overlay，那几秒只有一句就用 金句。
- 用户给定的字、片名、章节名：anim make 名字 标题 --title "大标题" [--sub "副标题"] [--like 集名]。
一步步：
- anim list：有哪些模板、每个要写什么。
- anim new 名字 [--like 集名 | --size 1080x1920] [--fps 30] [--overlay]：建一个动画（画面大小照那一集）。--overlay 是叠在实拍上的透明叠加层：每场不铺底色，要点卡、标题卡、图表、人名条按 --place 摆在画面一角或正中（图形动画的底也是透明的），全规格出带透明的 .mov，anim put 放到实拍上面一条轨，底下的实拍照常看得见。
- anim new 名字 --plate 素材 [--from 秒] [--to 秒]：拿一段实拍当参照做叠加层（实拍上加标题卡、图表用它）：画面大小、帧率照那一集（没有集就照这段实拍），第一场不写 --dur 就和这段一样长。
- anim add 名字 模板 [--dur 秒] [--title 字] [--sub 字] [--items "a|b|c"] [--value 数] [--unit 字] [--label 字] [--quote 字] [--source 字] [--bars "甲=1,乙=2"] [--text 键=值] [--color 8b6cff] [--bg 11131f] [--over 场号] [--place 左|右|上|下|中|左上|右上|左下|右下]：加一场。模板写「手写」就给你一个空的场景文件自己写；写「图形动画」是线条一笔画出来、框和圈、字一个一个出来（--text graphic=图形/01.json，图形说明没写就先放一份例子给你改）。
- 卡片的字照讲话填：要点、金句、标题加 --says 集名@起-止（成片第几秒到第几秒），软件照那几秒讲的话填字，不用自己抄；填好照样能 anim set 改。叠在实拍上的要点、金句卡都要写 --says；自己写的字软件逐行和那几秒的话对，不是那几秒讲的退回来一次；没写错就加 --why "一句原因"，照做。
- anim set 名字 场号 [同上的参数，--over 除外]：改一场；anim rm 名字 场号：删一场；anim status 名字：每场写好没有、渲到哪了。
- 叠层：anim add 名字 模板 … --over 场号：这一场和第几场同时放、叠在它上面（底透明），最长和底下那场一样长；图形字默认放左边、垫半透明深色，--place 右/上/下/中 换位置，别挡住 3D 主体（3D 模板的主体多半在中间偏右，字放左边最稳）。3D 场上叠图形字（要点、数字、标题），或图形场上叠 3D 物体，都这样做；讲原理、做科普时常用：3D 演过程，上面叠要点。
- anim check 名字：装配并检查，不渲。
- anim render 名字：先出草稿看效果（动画/名字/草稿.mp4，15 帧/秒，只渲改过的场，快）；12 秒以内的叠加层直接出全规格，另给一张叠好的看样图，看好了 anim put 不再渲。改好几处再一起渲，别改一处渲一次；渲得久会给你一条 later 命令，等着别重渲。第一次用要先下渲染组件，命令会先告诉你多大。
- anim render 名字 --full：出全规格（照分镜的帧率，放进时间线的就是它；也只渲改过的场）。一般不用单独跑，anim put 会自己出。
- anim put 名字 集名 [--at 秒|end] [--track 轨] [--x 数 --y 数 --scale 数] [--push 倍数] [--no-plate] [--why "一句原因"]：把全规格放进时间线；数字卡、柱状图上的数和那几秒讲的对不上退回来一次，没写错就加 --why 写一句原因，照放；全规格和现在的样子对不上就先补渲改过的场。草稿别拿去 cut add。叠加层不写 --at 就从第 0 秒放，自己找实拍上面空着的一条轨（都占着就新开一条）；--x、--y、--scale 和 cut set 的一样，整层挪动、缩放。--plate 做的：实拍那段一起放进主轨（不写 --at 接在主轨末尾，已经自己放好了加 --no-plate），叠加层放它上面；--push 1.08 整幅画面连叠加层一起缓缓推近，不错位。
- anim landed 集名：放好的数字卡、柱状图照现在的口播再算一遍，挪过卡、剪过口播、变过速的重渲换上。cut export 出片以前自己会跑，一般不用单独跑。
- anim prepare [--download]：单独下动画工具（3D 建模说要先下载、或者说渲染用的浏览器起不来时用；--browser 只下备用浏览器）。不加 --download 只说要下什么、多大。
手写一场时一场一个文件、写短一点（场景/场号.html），动画最后写 scene(tl, "场号")，写完 anim check；断了只重写那一场。'''

COMMANDS = ('list', 'new', 'add', 'set', 'rm', 'status', 'check', 'render', 'wait', 'put', 'landed', 'make', 'prepare', '3d')
FIELDS = ('title', 'sub', 'items', 'value', 'unit', 'label', 'quote', 'source', 'bars')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        message = message.replace('the following arguments are required', '少了参数').replace('unrecognized arguments', '不认识的参数')
        raise Bad(f'{message}。看写法：anim {self.prog.split()[-1]} --help，或者 anim help。')


def parser(sub):
    p = Parser(prog=f'anim {sub}', add_help=False, allow_abbrev=False)
    p.add_argument('name')
    if sub in ('new', 'make'):
        p.add_argument('--like', default='')
        p.add_argument('--size', default='')
        p.add_argument('--fps', default='')
        p.add_argument('--overlay', action='store_true')
        p.add_argument('--plate', default='')   # 拿来当参照的实拍（plate.py）
        p.add_argument('--from', dest='plate_from', default=None)
        p.add_argument('--to', dest='plate_to', default=None)
    if sub in ('add', 'make'):
        p.add_argument('template')
    if sub in ('set', 'rm'):
        p.add_argument('scene')
    if sub in ('add', 'set', 'make'):
        p.add_argument('--dur', default='')
        for f in FIELDS:
            p.add_argument(f'--{f}', default=None)
        p.add_argument('--text', action='append', default=[])
        p.add_argument('--color', default=None)
        p.add_argument('--bg', default=None)
        p.add_argument('--says', default='')   # 集名@起-止：照成片那几秒讲的话填字（says.py）
    if sub in ('add', 'set', 'make', 'put'):
        p.add_argument('--why', default='')   # 退回过一次、成员认为没写错的，写一句原因就放（says.sort_out）
    if sub in ('add', 'make'):
        p.add_argument('--over', default='')
    if sub in ('add', 'set', 'make'):
        p.add_argument('--place', default=None)
    if sub in ('render', 'make'):
        p.add_argument('--download', action='store_true')
    if sub == 'render':
        p.add_argument('--full', action='store_true')
    if sub == 'put':
        p.add_argument('episode')
        p.add_argument('--at', default='')
        p.add_argument('--track', default='')
        for k in ('x', 'y', 'scale'):
            p.add_argument(f'--{k}', default=None)
        p.add_argument('--push', default=None)   # 实拍和叠加层一起推近到几倍（plate.py 交给 cut motion --from --to）
        p.add_argument('--no-plate', dest='no_plate', action='store_true')
    return p


def run(args, ctx):
    if not args or args[0] in ('help', '-h', '--help'):
        return HELP, 0
    sub, rest = args[0], list(args[1:])
    if sub not in COMMANDS:
        if sub == '3d-标题' and three is not None:
            return three.TITLE_HELP, 0   # 立体标题有自己一段说明
        if sub in T.MG or sub == T.HAND or sub == LOT.TEMPLATE or (three is not None and sub in (getattr(three, 'TEMPLATES', None) or {})):
            # 把模板名当成了命令：直接说怎么用这个模板，不然会改去手写
            how = (f'anim add 名字 {sub} --text graphic=图形/01.json（图形说明没写就先放一份例子给你改）' if sub == LOT.TEMPLATE
                   else f'anim add 名字 {sub} …（要写的字段见 anim list）')
            return f'{sub} 是模板，不是命令。先 anim new 名字，再 {how}，加完 anim render 名字。', 1
        return f'anim 没有 {sub} 这条命令。\n{HELP}', 1
    try:
        if sub == '3d':
            if three is None or not hasattr(three, 'run'):
                return '这一版还没装 3D 的部分。先用 MG 模板（anim list）。', 1
            return three.run(rest, ctx)
        if sub == 'list':
            return listing(), 0
        if sub == 'prepare':
            unknown = [x for x in rest if x not in ('--download', '--browser', '--wait')]
            if unknown:
                raise Bad(f'anim prepare 不认识 {" ".join(unknown)}。写法：anim prepare [--browser] [--download]。')
            from . import render
            return render.prepare(ctx['work'], ctx, download='--download' in rest, browser='--browser' in rest, wait_only='--wait' in rest)
        if rest[:1] in (['help'], ['-h'], ['--help']) or not rest:
            usage = [x for x in HELP.splitlines() if x.startswith((f'- anim {sub} ', f'最快：anim {sub} ', f'- anim {sub}：'))]
            return ('\n'.join(usage) if usage else HELP), 0 if rest else 1   # anim new 有两行（--plate 那一行别藏掉）
        if sub == 'landed':
            return landed(ctx['work'], argparse.Namespace(episode=rest[0]), ctx)
        a = parser(sub).parse_args(rest)
        if a.name.startswith('./-'):   # 照抄的名字不能让 argparse 当成选项
            a.name = a.name[2:]
        work = ctx['work']
        if sub == 'new':
            return new(work, a, ctx), 0
        if sub == 'add':
            return add(work, a, ctx), 0
        if sub == 'set':
            return change(work, a, ctx), 0
        if sub == 'rm':
            return remove(work, a, ctx), 0
        if sub == 'status':
            return status(work, a.name, ctx, refresh(work, a.name, write=False)[0]), 0
        if sub == 'check':
            return checked(work, a.name, *refresh(work, a.name), ctx=ctx)
        if sub in ('render', 'wait'):
            from . import render
            return render.render(work, a.name, ctx, download=getattr(a, 'download', False), wait_only=sub == 'wait', full=getattr(a, 'full', False))
        if sub == 'put':
            a.original = list(args)
            return put(work, a, ctx)
        return make(work, a, ctx)
    except Bad as error:
        return str(error), 1
    except OSError as error:
        return f'读写文件出错（{error.__class__.__name__}），这次没做成。文件可能被别的软件占着，关掉再试。', 1


def listing():
    lines = ['MG 模板（anim add 名字 模板 …；字段写成 --字段 值）：']
    for name, (line, fields, dur) in T.MG.items():
        lines.append(f'- {name}：{line}。要写 {fields}，默认 {dur:g} 秒。')
    lines.append(f'- {T.HAND}：给你一个空的场景文件自己写（anime.js v4，一场一个小文件）。')
    lines.append(f'- {LOT.TEMPLATE}：{LOT.LINE}。图形说明没写就先放一份例子，照着改。写法和剪辑页时间线一样：')
    lines.append('  {"items": [片段, ...]}，排在后面的画在上面。每段 start、duration（本场里的秒），x、y（-1 到 1，0 在中间，y 往上），scale、rotation、opacity，'
                 'alpha_in、alpha_out（渐显渐隐秒数），keys（{属性: [[秒, 值, 曲线], ...]}，曲线 linear、in、out、in_out、power_up、power_down 或 bezier:a:b）。')
    lines.append('  文字段：text、size、color、bold、align、stroke_color、stroke_width、line_width，reveal {"by": "char" 或 "word", "from": 秒, "to": 秒}：一个字一个字出来。')
    lines.append('  形状段：shape 写 {"path": [[x, y], ...]}、{"rect": [宽, 高], "round": 圆角} 或 {"ellipse": [宽, 高]}，stroke_color、stroke_width、fill_color；'
                 '线一笔画出来就给 keys 里的 trim_end 从 0 打到 1（trim_start、trim_offset 同理）。')
    if three is not None and getattr(three, 'TEMPLATES', None):
        lines += ['三维（有厚度、有光影，不是平面花字）：', f'- 3d-标题：{three.TEMPLATES["3d-标题"]}']
        lines.append('3D 模板（字段用 --text 键=值，anim 3d help 看每个要什么）：')
        lines += [f'- {k}：{v}' for k, v in three.TEMPLATES.items() if k != '3d-标题']
    lines.append('一段动画可以有几场：先 anim new 名字，再一场一场 anim add 名字 模板 …，加完 anim render 名字（只要一场就用 anim make 一条做完）。')
    lines.append('图形和 3D 可以混着用：一场一场接着放，或者用 --over 场号 把一场叠在另一场上面同时放（叠的那一场底是透明的）。'
                 '比如 3D 场演水怎么结冰，上面叠一场「要点」写三步；渲好 anim put 放进时间线，再 cut export 导出。')
    return '\n'.join(lines)


def says_episode(a):
    try:
        return says.parse(a.says)[0] if getattr(a, 'says', None) else ''
    except Bad:
        return ''


def canvas(work, a, seen=None):
    """seen：--plate 那段实拍量到的大小和帧率（没有集、没写 --size 时照它）。"""
    if a.size:
        size, fps, said = W.size_of(a.size), 30.0, ''
    else:
        ep = a.like or says_episode(a) or W.only_episode(work)   # --says 第1集@… 也说明了照哪一集的画面
        if ep:
            w, h, fps = W.episode_canvas(work, ep)
            size, said = [w, h], f'画面照 {ep}：{w}×{h}'
        elif seen and seen.get('width') and seen.get('height'):
            size, fps, note = PL.canvas_of(seen)
            said = f'画面照参照的实拍：{size[0]}×{size[1]}{note}'
        else:
            size, fps, said = [1920, 1080], 30.0, '项目里还没有集（或有好几集没指定），先按横屏 1920×1080 做；要竖屏写 --size 1080x1920 或 --like 集名'
    if a.fps:
        try:
            fps = float(a.fps)
        except ValueError:
            raise Bad(f'--fps 写一个数，比如 30。你写的是 {a.fps!r}。')
    if not 10 <= fps <= 60:
        raise Bad(f'帧率 {fps:g} 不行，要在 10 到 60 之间。')
    return size, round(fps, 3), said


def new(work, a, ctx):
    folder, rel = W.anim_dir(work, a.name, must=False)
    if (folder / W.PLAN).is_file():
        raise Bad(f'已经有叫 {a.name} 的动画了。接着加场用 anim add {says.name_arg(ctx, a.name)} …，看现状用 {says.action(ctx, "status", a.name)}；要重来换个名字。')
    plate, seen = PL.of(work, a)
    size, fps, said = canvas(work, a, seen)
    W.folder(work, f'{rel}/{W.SCENES}')
    overlay = bool(getattr(a, 'overlay', False) or plate)   # 有参照的实拍：一定是叠在它上面的叠加层
    W.save_plan(folder, {'kind': 'mg', 'size': size, 'fps': fps, 'scenes': [], **({'overlay': True} if overlay else {}), **({'plate': plate} if plate else {})})
    emit(ctx, 'new', name=a.name, size=size, fps=fps)
    lay = PL.said_new(a.name, plate) if plate else ('这是叠加层：每场不铺底色，加场时用 --place 左|右|上|下|中|左上|右上|左下|右下 摆位置，全规格出带透明的 .mov，anim put 放到实拍上面一条轨。' if overlay else '')
    return f'建好了 {rel}/（{said or f"{size[0]}×{size[1]}"}，{fps:g} 帧/秒）。{lay}下一步 anim add {says.name_arg(ctx, a.name)} 模板 …（anim list 看模板）。'


def text_of(a, old=None):
    text = dict(old or {})
    for f in FIELDS:
        v = getattr(a, f, None)
        if v is not None:
            text[f] = v
    for kv in a.text or []:
        k, sep, v = kv.partition('=')
        if not sep or not re.fullmatch(r'[A-Za-z_一-鿿][\w一-鿿]{0,19}', k.strip()):
            raise Bad(f'--text 写成 键=值，比如 --text title=新品发布。这一个看不懂：{kv!r}。')
        text[k.strip()] = v
    return text


def duration(raw, default):
    if raw in ('', None):
        return default
    try:
        d = float(str(raw).rstrip('s秒'))
    except ValueError:
        raise Bad(f'--dur 写秒数，比如 3 或 2.5。你写的是 {raw!r}。')
    if not 0.5 <= d <= 30:
        raise Bad(f'一场 {d:g} 秒不行，要在 0.5 到 30 秒之间。更长的分成几场。')
    return round(d, 3)


def drawn(plan, scene):
    """图形模板照这一场的设置出的场景文件。叠加层：不铺底色，字框按 --place 摆。"""
    return T.make(scene['template'], scene['id'], plan['size'], scene['dur'], scene.get('text') or {}, scene.get('bg'), scene.get('color'),
                  clear=bool(scene.get('over') or plan.get('overlay')), place=scene.get('place'), roll=scene.get('roll'), fit=scene.get('fit'), scaled=scene.get('scaled'))


REDRAWN = '柱子高低按数重画了'


def redrawn(plan, scene):
    """以前画的柱状图，这次重出要照数重画：回要说的那句，不用说的回空。每根都顶满格的，前后一样高，不说。
    以前只有高过格子四分之三（角上三分之二）的被压矮、不到百分之二的被垫高，有这样的才说之前和数对不上；别的只说重画了。"""
    if scene.get('template') != '柱状' or scene.get('scaled'):
        return ''
    bars = T.bars_of((scene.get('text') or {}).get('bars'))
    shares = {v / T.full(bars) for _, v, _ in bars}
    corner = (scene.get('over') or plan.get('overlay')) and T.PLACES.get(scene.get('place') or '左') in T.CORNERS
    wrong = len(shares) > 1 and (max(shares) > (0.66 if corner else 0.76) or min(shares) < 0.02)
    return '' if shares == {1.0} else f'第 {scene["id"]} 场的{REDRAWN}' + ('：之前和数对不上，这版已经对上了。' if wrong else '。')


def to_redraw(plan):
    """还有几场是以前画的柱状图。"""
    return sum(bool(redrawn(plan, s)) for s in plan['scenes'])


THIN = '照比例画细得看不见，只看得到它的数'


def thin(scene):
    """不到满格百分之一的柱子（一根独大，或者几根都是很小的百分数），照数画就看不见。不偷偷画高，跟成员说一声。"""
    text, solid = scene.get('text') or {}, scene.get('template') == '3d-柱状图' and three is not None
    try:
        bars = T.bars_of(text.get('bars')) if scene.get('template') == '柱状' else [(n, v, '') for n, v in three._items(text.get('bars') or text.get('items'))] if solid else []
    except ValueError:   # 三维的写错了：出场景文件那一步会说清楚
        return ''
    lost = [n for n, v, _ in bars if 0 < v < (max(x for _, x, _ in bars) if solid else T.full(bars)) / 100]
    return f'「{"、".join(lost)}」在整张图里太小，{THIN}。软件没偷偷画高，想看清就改用数字卡。' if lost else ''


def by_hand(folder, plan, scene):
    """这一场的场景文件被成员手改过。写它的时候记过指纹的照指纹说（以后模板变了，没人动过的卡不会被说成手改过）；
    没有记录的（以前做的）看和照它现在的设置从模板出的一不一样。读不出来的也当手改过，不去动它。"""
    if str(scene['id']) in _records(folder):
        return not build.scene_path(folder, scene['id']).is_file() or hand_edited(folder, scene)
    try:
        return build.scene_path(folder, scene['id']).read_text(encoding='utf-8') != drawn(plan, scene)
    except (OSError, ValueError, Bad):
        return True


def edited(folder, plan, scene):
    """改设置以前看一眼：这一场的场景文件是不是被成员手改过。回 hand（一定是：和软件写它的时候记下的指纹不一样）、
    unsure（没有记录，又和现在画的不一样：手改的，或者旧版本画的，分不清），没动过回空。"""
    path = build.scene_path(folder, scene['id'])
    if scene.get('template') not in T.MG or not path.is_file():
        return ''
    if str(scene['id']) in _records(folder):
        return 'hand' if hand_edited(folder, scene) else ''
    return 'unsure' if by_hand(folder, plan, scene) else ''


def keep_old(folder, scene, how):
    """重画以前，把原来的场景文件留一份（不覆盖已有备份，不进成片）。回给成员的一句。"""
    path = build.scene_path(folder, scene['id'])
    spare = path.with_name(f'{path.stem}.改前.html')
    try:
        if W.linked(spare):
            raise OSError(f'{spare.name} 是链接')
        i = 1
        while True:
            try:
                with spare.open('xb') as fh:
                    fh.write(path.read_bytes())
                break
            except FileExistsError:
                i += 1
                spare = path.with_name(f'{path.stem}.改前{i}.html')
    except OSError:
        raise Bad(f'第 {scene["id"]} 场的场景文件和软件画的不一样，想先把原来的留一份再重画，没留成，这次没有改。看看 {W.HOME}/{folder.name}/{W.SCENES}/{spare.name} 是不是被别的程序占着，或者磁盘满了。')
    where = f'{W.HOME}/{folder.name}/{W.SCENES}/{spare.name}'
    return (f'第 {scene["id"]} 场重画了，你手改的部分没保留，原文件留在 {where}，需要的话照着补回来。' if how == 'hand'
            else f'第 {scene["id"]} 场重画了，和原来的不一样，原文件留在 {where}，需要的话对照看看。')


def write_scene(work, folder, plan, scene, a, how='', revision=None):
    """按模板生成这一场的文件（手写场只在文件不在时放一个起头）。回给成员看的一句。how：重画以前这个文件手改过没有（edited）。"""
    path = build.scene_path(folder, scene['id'])
    W.folder(work, f'{W.HOME}/{folder.name}/{W.SCENES}')
    write = revision.write if revision else W.write_text
    if revision:
        revision.snapshot(path)
    tpl = scene.get('template')
    if tpl == T.HAND:
        if not path.is_file():
            write(path, T.hand_skeleton(scene['id'], scene['dur']))
            todo = f'把这一场写进 {W.HOME}/{folder.name}/{W.SCENES}/{scene["id"]}.html（只这一场，写短一点），写完 anim check {folder.name}。'
        else:
            todo = f'用的是已经写好的 {W.HOME}/{folder.name}/{W.SCENES}/{scene["id"]}.html，内容没有动。接着 anim check {folder.name}。'
        return (f'第 {scene["id"]} 场是手写场：{todo}'
                + (f'这一场叠在第 {scene["over"]} 场上，别铺满屏的背景色，不然盖住底下那场。' if scene.get('over') else ''))
    backup = ''
    if (tpl == LOT.TEMPLATE or str(tpl).startswith('3d-')) and path.is_file():
        if hand_edited(folder, scene) or str(scene['id']) not in _records(folder):
            backup = keep_old(folder, scene, 'hand' if hand_edited(folder, scene) else 'unsure')
    if tpl == LOT.TEMPLATE:
        assets = W.folder(work, f'{W.HOME}/{folder.name}/{W.ASSETS}')
        W.folder(work, f'{W.HOME}/{folder.name}/{W.ASSETS}/thorvg')   # 逐层查链接、目录联接
        bg = None if scene.get('over') or plan.get('overlay') else (T.color(scene.get('bg'), '--bg') or T.DEFAULT_BG)   # 叠层、叠加层底透明；单独一场铺 MG 同款渐变
        css = f'radial-gradient(ellipse at 50% 50%, {bg} 0%, {T.shade(bg, -0.45)} 100%)' if bg else None
        try:   # 加场、改场时图形说明还不在就放一份例子；检查、渲染时（a 是 None）不在就照实说
            said = LOT.scene_files(scene.get('text') or {}, plan['size'], plan.get('fps') or 30, scene['dur'], path, assets, css,
                                   allow_example=a is not None, write=write)
            remember(work, folder, plan, scene, revision)
            return '。'.join(filter(None, (said, backup)))
        except (ValueError, TypeError) as error:
            raise Bad(str(error) if isinstance(error, ValueError) else f'图形说明里有一项写的类型不对（{error}），对照 anim list 里的写法改。')
    if tpl in T.MG:
        told = redrawn(plan, scene)
        if tpl == '柱状' and not scene.get('scaled'):   # 以前画的，趁这次重出照数画对。a 是 None：软件自己来重出的，不算成员改过（looks）
            scene['scaled'] = 'auto' if a is None else True
        page = drawn(plan, scene)
        if how and path.read_bytes() != page.encode('utf-8'):
            told = '\n'.join(x for x in (told, keep_old(folder, scene, how)) if x)
        write(path, page)
        remember(work, folder, plan, scene, revision)
        return told
    if str(tpl).startswith('3d-') and three is not None and hasattr(three, 'scene_files'):
        assets = W.folder(work, f'{W.HOME}/{folder.name}/{W.ASSETS}')
        try:
            text = dict(scene.get('text') or {})
            for k in ('color', 'bg'):   # 颜色也交给 3D（它的字段都在 text 里）
                if scene.get(k):
                    text.setdefault(k, scene[k])
            if scene.get('over') or plan.get('overlay'):   # 叠层、叠加层：底透明，露出下面那一场或实拍（地面只留影子）
                text['bg'] = '透明'
            said = three.scene_files(tpl, text, tuple(plan['size']), scene['dur'], path, assets, write=write)
        except ValueError as error:
            raise Bad(str(error))
        remember(work, folder, plan, scene, revision)
        return '。'.join(filter(None, (str(said or ''), ('你手改过。' + backup) if backup else '')))
    raise Bad(f'没有叫 {tpl} 的模板。用 anim list 看有哪些。')


def refresh(work, name, write=True):
    """3d-场景 那一场是照场景说明 JSON 生成的。加完又改了 JSON（或直接改了分镜里这一场的时长、颜色）的，检查、渲染前照现在的样子重新生成，渲出来才是改过的样子；
    都没变就不重写，成员手改过的生成文件留着，只查一遍（模型删了之类照样报）。
    图形动画 那一场照图形说明 JSON 生成（生成的场景文件只有接线，成员不手改）：检查、渲染前每次都照现在的图形说明重新生成；图形说明丢了照实报。
    回 (有问题的那几场「第 xx 场：…」, 要告诉成员的话)。看状态时 write=False：只查不写，渲染进行中也不动正在渲的文件，JSON 坏了照样看得到进度。"""
    folder, _ = W.anim_dir(work, name)
    plan = W.load_plan(folder)
    problems, notes = [], []
    for s in plan['scenes']:
        if s.get('template') not in ('3d-场景', LOT.TEMPLATE):
            continue
        try:
            if s.get('template') == LOT.TEMPLATE:   # 图形动画：检查、渲染前照现在的图形说明重新生成；只查时只读不写
                if write:
                    said = write_scene(work, folder, plan, s, None)
                    if '原文件留在' in said:
                        notes.append(said)
                else:
                    doc = LOT.read_graphic(s.get('text') or {}, folder)[1]
                    if doc is None:
                        raise ValueError(f'找不到图形说明 {(s.get("text") or {}).get("graphic")}：是不是改名或删掉了？')
                    LOT.validate(doc, float(s['dur']))
            elif write and stale(folder, plan, s):
                said = write_scene(work, folder, plan, s, None)
                notes += [f'第 {s["id"]} 场：{x}' for x in said.split('。')[1:] if x.strip()]   # 第一句是「3D 场 xx：几个物体」，后面的是要成员知道的
            elif three is not None and hasattr(three, 'tpl_custom'):
                three.validate(three.tpl_custom(dict(s.get('text') or {}), s['dur'], folder), s['dur'], folder)
        except (Bad, ValueError) as error:
            problems.append(f'第 {s["id"]} 场：{error}')
    if write:
        restore_players(work, folder, plan)
    return problems, notes


def restore_players(work, folder, plan):
    """有 3D 场而 素材/ 里少了播放器文件（成员照提示删掉改过的，想换回软件带的）：抄回来。不然检查只会说文件不在、叫成员自己放。"""
    if three is None or not hasattr(three, '_put_players'):
        return
    scenes = [s for s in plan['scenes'] if str(s.get('template', '')).startswith('3d-')]
    if not scenes:
        return
    assets = folder / W.ASSETS
    pages = []
    for s in scenes:
        try:
            pages.append(build.scene_path(folder, s['id']).read_text(encoding='utf-8', errors='replace'))
        except OSError:
            pass
    uses_model = any('three-loaders.js' in p for p in pages)
    need = ['three.js', 'three-player.js'] + (['three-loaders.js'] if uses_model else [])
    if any(not (assets / n).is_file() for n in need):
        try:
            three._put_players(W.folder(work, f'{W.HOME}/{folder.name}/{W.ASSETS}'), uses_model)
        except (OSError, ValueError):
            pass   # 抄不回来：检查那一步照实说缺哪个文件


RECORD = '.3d生成记录.json'   # 场景/ 下：每场 3d-场景、标题要点这几种卡生成时的输入指纹（JSON 内容加分镜里这一场的参数）和生成出来的文件指纹


def _sha(data):
    return hashlib.sha1(data).hexdigest()[:20]


def scene_key(folder, plan, s):
    """这一场生成时用到的全部输入：场景说明 JSON 的内容（不看修改时间：复制回旧文件也认得出），加分镜里的模板、时长、颜色、叠层和画幅。"""
    text = dict(s.get('text') or {})
    rel = str(text.get('scene', '')).strip().replace('\\', '/')
    src = folder / rel
    try:   # 只读动画文件夹里的普通小文件；绝对路径、网络路径、越界、设备名（CON 之类）、链接、过大的不读，生成那一步会照实报错
        plain = rel and not rel.startswith('/') and ':' not in rel and '..' not in rel.split('/')
        inside = plain and folder.resolve() in src.resolve().parents
        data = src.read_bytes() if inside and src.is_file() and not src.is_symlink() and src.stat().st_size < 4_000_000 else b'<not read>'
    except (OSError, ValueError, RuntimeError):
        data = b'<not read>'
    meta = json.dumps([s.get('template'), text, s.get('dur'), plan.get('size'), s.get('over'), s.get('color'), s.get('bg')],
                      ensure_ascii=False, sort_keys=True, default=str)
    return _sha(meta.encode('utf-8') + b'\0' + data)


def _records(folder):
    try:
        got = json.loads((folder / W.SCENES / RECORD).read_text(encoding='utf-8'))
        return {str(k): v for k, v in got.items() if isinstance(v, dict)} if isinstance(got, dict) else {}   # 被改坏的条目当没有记录
    except (OSError, ValueError):
        return {}


def remember(work, folder, plan, s, revision=None):
    out = build.scene_path(folder, s['id'])
    path = folder / W.SCENES / RECORD
    if revision:
        revision.snapshot(path)
    rec = json.loads(revision.pending[path]) if revision and path in revision.pending else _records(folder)
    data = revision.pending[out] if revision else out.read_bytes()
    rec[str(s['id'])] = {'in': scene_key(folder, plan, s), 'out': _sha(data)}
    (revision.write if revision else W.write_text)(path, json.dumps(rec, ensure_ascii=False, indent=1))



def hand_edited(folder, s):
    """生成出来的 场景/xx.html 在生成以后被改过（有记录、文件在、指纹对不上）。"""
    out = build.scene_path(folder, s['id'])
    r = _records(folder).get(str(s['id']))
    try:
        return bool(r) and out.is_file() and _sha(out.read_bytes()) != r.get('out')
    except OSError:
        return False


def stale(folder, plan, s):
    """这一场 3d-场景 要不要重新生成：生成的文件不在、没有生成记录（旧版软件生成的），或者输入（JSON 内容、分镜里的参数）和上次生成时不一样。"""
    out = build.scene_path(folder, s['id'])
    r = _records(folder).get(str(s['id']))
    return not out.is_file() or not r or r.get('in') != scene_key(folder, plan, s)


PLACE_ONLY_MG = ('--place 只管图形模板（标题、要点、数字、金句、柱状）的字框放哪，和叠层（--over）。3D 场、图形动画整层用 anim put 名字 集名 --x --y --scale 挪动、缩放，'
                 '3D 物体自己的位置写在场景说明 JSON 里，图形动画写在图形说明里。')


def place_of(a, plan=None, tpl=''):
    """字框放哪。没写的放左边；竖屏的要点、金句卡放下面（胸口那一段，再由 seat 看脸挑）：竖屏左右两栏太窄，中间多半是脸。"""
    v = getattr(a, 'place', None) or ('下' if plan and tpl in card_size.TEMPLATES and card_size.tall(plan['size']) else '左')
    if v not in T.PLACES:
        raise Bad(f'--place 写 左、右、上、下、中、左上、右上、左下、右下 之一（叠层、叠加层的字放哪，默认左边）。你写的是 {v!r}。')
    return v


def template_of(name):
    if name in T.MG or name == T.HAND or name == LOT.TEMPLATE:
        return name
    if str(name).startswith('3d-') and three is not None and name in (getattr(three, 'TEMPLATES', None) or {}):
        return name
    raise Bad(f'没有叫 {name} 的模板。' + listing())


def add(work, a, ctx):
    folder, rel = W.anim_dir(work, a.name)
    revision = W.Revision(folder)
    plan = W.load_plan(folder)
    if len(plan['scenes']) >= W.MAX_SCENES:
        raise Bad(f'{a.name} 已经有 {W.MAX_SCENES} 场了，再多就分成两个动画。')
    tpl = template_of(a.template)
    says.fold(a)
    default = T.MG[tpl][2] if tpl in T.MG else 4.0
    if plan.get('plate') and not plan['scenes'] and not getattr(a, 'over', ''):
        default = min(30.0, PL.length(plan['plate']))   # 第一场和参照的实拍一样长
    card = plan.get('overlay') and not plan.get('plate') and tpl in says.CARDS
    if card and not a.says and says.timelines(work) and callable(ctx.get('anim_said')):
        raise Bad(says.ASK.format(card=tpl))
    if card and a.says and a.dur:   # 卡只放前几秒：字也只照这几秒取
        episode, first, last = says.parse(a.says)
        a.says = f'{episode}@{first:g}-{min(last, first + duration(a.dur, 0)):g}'
    sid = W.next_id(plan, folder, written=tpl == T.HAND)
    revision.snapshot(build.scene_path(folder, sid))
    heard, default, told = says.fill(work, a, ctx, tpl, sid, strict=card) if a.says else (None, default, '')   # 照讲话填字，场长照那几秒
    scene = {'id': sid, 'dur': duration(a.dur, default), 'template': tpl, 'text': text_of(a), **({'says': heard} if heard else {})}
    if tpl in lands.TEMPLATES:   # 新做的：说到这个数以前停稳。放进时间线时再照口播定（lands.settle）
        scene['roll'] = lands.QUIET if tpl == '数字' else [None] * len(lands.numbers_of(scene))
    if tpl == '柱状':
        scene['scaled'] = True   # 柱子高低严格照数。分镜里没有这一项的是以前画的
    if tpl in card_size.TEMPLATES and card_size.suits(plan['size']):   # 新做的：字号和位置照画面大小、字数算
        scene['fit'] = True
        if not getattr(a, 'place', None):
            scene['auto'] = True   # 位置软件挑的：改了字再挑一遍
    if tpl in card_size.OTHERS and card_size.tall(plan['size']) and (plan.get('overlay') or getattr(a, 'over', '')):
        scene['fit'] = True   # 新做的：竖屏放上面、下面时不放到平台界面底下
    over = getattr(a, 'over', '')
    if over:
        under = W.find_scene(plan, over)
        if under.get('over'):
            raise Bad(f'第 {under["id"]} 场自己就是叠层。叠在普通的一场上：--over 写那一场的场号（{says.action(ctx, "status", a.name)} 看）。')
        scene['over'] = under['id']
        scene['place'] = place_of(a, plan, tpl)
        scene['dur'] = min(duration(a.dur, under['dur']), float(under['dur']))   # 和底下那一场一起出现，最长和它一样长
    elif plan.get('overlay') and tpl in T.MG:   # 叠加层的图形场：字框按 --place 摆（默认左边）
        scene['place'] = place_of(a, plan, tpl)
    elif getattr(a, 'place', None) and tpl not in T.MG:
        raise Bad(PLACE_ONLY_MG)
    for k in ('color', 'bg'):
        if getattr(a, k):
            scene[k] = T.color(getattr(a, k), f'--{k}')   # 存成 #小写六位：3D 部分只认带 # 的
    told = says.place(plan, a, told, scenes=plan['scenes'] + [scene])   # 分镜顶层的 at：整段从成片第几秒放，几张卡片对不上就不加（anim put 读它）
    seated = seat(work, ctx, a.name, plan, scene, getattr(a, 'place', None))
    told = '\n'.join(x for x in (told, says.nudge(plan, a, tpl, scene['id']), seated or crowded(plan, scene), thin(scene)) if x)
    said = write_scene(work, folder, plan, scene, a, revision=revision)   # 先出文件：参数不对就不记进分镜
    plan['scenes'].append(scene)
    if tpl.startswith('3d-'):
        plan['kind'] = '3d' if all(str(s.get('template', '')).startswith('3d-') for s in plan['scenes']) else 'mixed'
    revision.commit(plan)
    told = says.after_save(ctx, a, told)
    emit(ctx, 'scene', name=a.name, scene=scene['id'], template=tpl)
    return (f'加好了第 {scene["id"]} 场（{tpl}，{scene["dur"]:g} 秒' + (f'，叠在第 {scene["over"]} 场上面' if scene.get('over') else '') + f'），整段现在 {W.total(plan):g} 秒。'
            + apart(a.name, plan, scene)
            + (f'\n{said}' if said else f'\n要再加场就 anim add {says.name_arg(ctx, a.name)} …；加完 {says.action(ctx, "render", a.name)}。') + (f'\n{told}' if told else ''))


def seat(work, ctx, name, plan, scene, chosen=''):
    """叠在竖屏实拍上的要点、金句卡放哪：成员没写 --place 的，先放胸口那一段（字幕上面），那几秒脸低、放不下就放到头顶上面。
    脸让出来多高，字就照多高定大小。chosen 是成员写了的，位置不动，只让大小。回给成员的一句，没什么要说的回空。"""
    at = scene.get('says') if isinstance(scene.get('says'), dict) else {}
    if scene.get('template') not in card_size.TEMPLATES or not scene.get('fit') or not (plan.get('overlay') or scene.get('over')) or not card_size.tall(plan['size']):
        return ''
    seen = says.faces(work, ctx, name, at['episode'], at['start'], at['end']) if {'episode', 'start', 'end'} <= set(at) else None
    text = T.on_card(scene['template'], scene.get('text') or {})
    if chosen or not scene.get('auto'):
        place = T.PLACES.get(scene.get('place'), 'bottom')
        high = card_size.room(place, seen) if place != 'center' else card_size.CHEST
        fits = card_size.depth(scene['template'], text, plan['size'], place, high) <= plan['size'][1] * (high + 0.001)
    else:
        place, high, fits = card_size.seats(scene['template'], text, plan['size'], seen)
        scene['place'] = '上' if place == 'top' else '下'
    scene['fit'] = True if high >= card_size.CHEST or not fits else round(high, 4)
    if not seen:
        return ''
    where = f'那几秒脸在画面高的 {round(min(f[1] for f in seen) * 100)}% 到 {round(max(f[3] for f in seen) * 100)}%'
    if not fits and high < card_size.CHEST:
        return (f'{where}，' + ('这个位置' if chosen or not scene.get('auto') else '字幕上面和头顶上面') + '都放不下这张卡，会压到脸：少写一行、每条写短一点，或者挑脸不在画面里的几秒放。只认正脸，抽一格看一眼。')
    return f'{where}，字幕上面放不下，放到头顶上面了。' if scene.get('auto') and place == 'top' else ''


def crowded(plan, scene):
    """字缩到最小一档还是太高的要点、金句卡：说清占多高、怎么改。字不再往小缩，小了手机上看不清。"""
    clear = bool(scene.get('over') or plan.get('overlay'))
    much = T.crowded(scene['template'], plan['size'], scene.get('text') or {}, clear, scene.get('place')) if scene.get('fit') and clear and scene['template'] in card_size.TEMPLATES else 0
    return f'这张卡的字已经缩到最小，还占画面高的 {much}%，容易压到字幕或人脸：每条写短一点、留三条以内，多的分成两张卡，或者用 --place 换个位置。' if much else ''


def apart(name, plan, scene):
    """叠加层里加第二场起：说清这一场几秒到几秒。几样东西要各自到点进出（有空档、有重叠）时，放在同一个动画里时刻一定不对。"""
    if not plan.get('overlay') or scene.get('over') or sum(1 for s in plan['scenes'] if not s.get('over')) < 2:
        return ''
    a, b = W.spans(plan)[str(scene['id'])]
    return (f'\n这一场在这个动画的第 {a:g} 到 {b:g} 秒：同一个动画里几场首尾接着放，中间没有空档，也不会同时在。要它在别的时刻出现、或者和别的同时在，就单独建一个：'
            f'anim new 另一个名字 --like 集名 --overlay、anim add 加这一样，放的时候 anim put 那个名字 集名 --at 秒，几个各放各的；另一个做好了，再 anim rm {name} {scene["id"]} 把这一场拿掉。')


def change(work, a, ctx):
    folder, rel = W.anim_dir(work, a.name)
    revision = W.Revision(folder)
    plan = W.load_plan(folder)
    scene = W.find_scene(plan, a.scene)
    how = edited(folder, plan, scene)   # 照改以前的设置看
    says.fold(a)
    card = plan.get('overlay') and not plan.get('plate') and scene.get('template') in says.CARDS
    if scene.get('template') in lands.TEMPLATES and 'put_figures' not in plan:
        plan['put_figures'] = lands.figures_on(plan)   # 改以前卡上的数：已经在时间线上的，放的时候只对改过的那几个
    if card and 'put_lines' not in plan:
        plan['put_lines'] = says.card_words(plan)   # 改以前卡上的字：已经在时间线上的，放的时候只对改过的那几行
    if a.says:
        heard, default, told = says.fill(work, a, ctx, scene.get('template'), scene['id'], scene, strict=card)
    else:   # 没写 --says：只对这次写的那几行，没写的字段一个字不动
        (heard, told), default = says.recheck(work, a, ctx, scene) if card else (None, says.edited(work, a, ctx, scene)), scene['dur']
    new_scene = dict(scene, text=text_of(a, scene.get('text')), dur=duration(a.dur, default), **({'says': heard} if heard else {}))
    told = says.place(plan, a, told, bool(a.says), [new_scene if s is scene else s for s in plan['scenes']])   # 改了时长，后面的卡片也跟着挪
    if getattr(a, 'place', None):
        if scene.get('template') not in T.MG and not scene.get('over'):
            raise Bad(PLACE_ONLY_MG)
        new_scene['place'] = place_of(a)
        new_scene.pop('auto', None)
    if scene.get('over'):   # 叠层最长和底下那场一样长
        new_scene['dur'] = min(new_scene['dur'], float(W.find_scene(plan, scene['over'])['dur']))
    for k in ('color', 'bg'):
        if getattr(a, k):
            new_scene[k] = T.color(getattr(a, k), f'--{k}')
    told = chr(10).join(x for x in (told, thin(new_scene)) if x)
    seated = seat(work, ctx, a.name, plan, new_scene, getattr(a, 'place', None))
    said = write_scene(work, folder, plan, new_scene, a, how, revision) if new_scene.get('template') != T.HAND else ''
    scene.clear()
    scene.update(new_scene)
    for top in [s for s in plan['scenes'] if str(s.get('over')) == str(scene['id']) and float(s['dur']) > float(scene['dur'])]:
        how = edited(folder, plan, top)
        top['dur'] = float(scene['dur'])   # 底下那场改短了：叠在上面的跟着改短，按新时长重出，淡出照常在末尾
        more = write_scene(work, folder, plan, top, a, how, revision) if top.get('template') != T.HAND else ''
        more = '。'.join(x for x in str(more or '').split('。')[0 if top.get('template') in T.MG else 1:] if x.strip())   # 3D 的第一句是「3D 场 xx：几个物体」；后面是手改被冲掉之类要成员知道的
        said += (chr(10) if said else '') + f'叠在上面的第 {top["id"]} 场跟着改成 {top["dur"]:g} 秒。' + ('（手写场，里面的动画时间自己对一下。）' if top.get('template') == T.HAND else '') + (f'{more}。' if more else '')
    revision.commit(plan)
    told = says.after_save(ctx, a, told)
    emit(ctx, 'scene', name=a.name, scene=scene['id'], template=scene.get('template'))
    return f'改好了第 {scene["id"]} 场（{scene["dur"]:g} 秒），整段 {W.total(plan):g} 秒。' + (f'\n{said}' if said else '') + ''.join(f'\n{x}' for x in (told, seated or crowded(plan, scene)) if x)


def remove(work, a, ctx=None):
    folder, rel = W.anim_dir(work, a.name)
    revision = W.Revision(folder)
    plan = W.load_plan(folder)
    scene = W.find_scene(plan, a.scene)
    tops = [s for s in plan['scenes'] if s is not scene and str(s.get('over')) == str(scene['id'])]
    for s in [scene] + tops:   # 底下那一场删了，叠在它上面的也一起删
        plan['scenes'].remove(s)
    told = says.place(plan, a, '', False)
    record = folder / W.SCENES / RECORD
    revision.snapshot(record)
    rec = _records(folder)
    removed = {str(s['id']) for s in [scene] + tops}
    plan['removed'] = sorted(removed.union(map(str, plan.get('removed') or [])))   # 文件留着：这些号以后不给新的一场用
    if removed.intersection(rec):
        revision.write(record, json.dumps({k: v for k, v in rec.items() if k not in removed}, ensure_ascii=False, indent=1))
    revision.commit(plan)
    told = says.after_save(ctx, a, told)
    return (f'删掉了第 {scene["id"]} 场' + (f'和叠在它上面的第 {"、".join(s["id"] for s in tops)} 场' if tops else '')
            + f'（文件留着没删）。整段现在 {W.total(plan):g} 秒。' + (f'\n{told}' if told else ''))


def status(work, name, ctx, problems=()):
    from . import render
    folder, plan, bad, warn = build.check(work, name, three)
    bad = list(problems) + bad
    lines = [f'{name}：{plan["size"][0]}×{plan["size"][1]}，{plan["fps"]:g} 帧/秒，{len(plan["scenes"])} 场，共 {W.total(plan):g} 秒。']
    for s in plan['scenes']:
        mine = [x for x in bad if x.startswith(f'第 {s["id"]} 场')]
        state = '有问题' if mine else '好了'
        lines.append(f'- 第 {s["id"]} 场 {s.get("template", "")} {s["dur"]:g} 秒' + (f'（叠在第 {s["over"]} 场上）' if s.get('over') else '') + f'：{state}')
    lines += [f'  · {x}' for x in bad]
    lines += [f'  提醒：{x}' for x in warn]
    lines.append(render.said_state(work, name, ctx))
    return '\n'.join(lines)


def checked(work, name, problems=(), notes=(), ctx=None):
    folder, plan, bad, warn = build.check(work, name, three)
    bad, warn = list(problems) + bad, list(notes) + warn + LOT.warnings(folder, plan)   # 图形动画：缺字、被截掉的片段、WebGL 的场太多
    if bad:
        return '还渲不了，先改这些（只改点到的那几场）：\n' + '\n'.join(f'- {x}' for x in bad) + ''.join(f'\n提醒：{x}' for x in warn), 1
    build.assemble(folder, plan)
    from . import pagecheck
    broken = pagecheck.check(work, name)   # 有手写场时在浏览器里真加载一遍：脚本报错当场拦下
    if broken is None:
        return f'{name} 只完成静态检查，浏览器未能检查页面。请稍后再试。' + ''.join(f'\n提醒：{x}' for x in warn), 0
    if broken:
        return '页面在浏览器里一加载就出错，渲不出来，先改这些：\n' + '\n'.join(f'- {x}' for x in broken) + ''.join(f'\n提醒：{x}' for x in warn), 1
    timed = f'各场出现的时刻：{W.when(plan)}（放进时间线时再加上 --at 的秒数）。' if plan.get('overlay') and len(plan['scenes']) > 1 else ''
    return f'{name} 检查过了，{len(plan["scenes"])} 场共 {W.total(plan):g} 秒，可以 {says.action(ctx, "render", name)}。{timed}' + ''.join(f'\n提醒：{x}' for x in warn), 0


def make(work, a, ctx):
    """一条命令：没有就建、加这一场、渲。"""
    W.check_name(a.name)
    where = W.Path(work) / W.HOME / a.name
    fresh = not where.exists() or not any(where.iterdir())   # 下一行就会把文件夹建出来，先看里面有没有东西
    folder, _ = W.anim_dir(work, a.name, must=False)
    said = []
    if getattr(a, 'overlay', False) and (folder / W.PLAN).is_file() and not W.load_plan(folder).get('overlay'):
        raise Bad(f'已经有叫 {a.name} 的动画了，它不是叠加层（铺底色、出 .mp4）。要叠在实拍上换个名字：anim make 新名字 … --overlay。')
    original = None
    try:
        if not (folder / W.PLAN).is_file():
            said.append(new(work, a, ctx).split('下一步')[0].strip())
            original = (folder / W.PLAN).read_bytes()
        head, _, card = add(work, a, ctx).partition('\n照 ')
    except Exception:
        if fresh:   # 这一次才建的，没建成或者这一场没加成：不留一个空动画占着名字
            try:
                path = folder / W.PLAN
                if original and not W.linked(path) and path.read_bytes() == original and not W.load_plan(folder)['scenes']:
                    path.unlink()
                for child in (folder / W.SCENES, folder / W.ASSETS, folder):
                    if child.is_dir() and not W.linked(child):
                        child.rmdir()
            except (OSError, Bad):
                pass
        raise
    head = head.split('\n')
    said += head[:1] + [x for x in head[1:] if x.startswith(('放进时间线', '这一场在这个动画的第', says.NUDGE)) or says.UNCHECKED in x or THIN in x] + (['照 ' + card] if card else [])   # --says 填了什么、那几秒的原话、整段从第几秒放
    from . import render
    text, code = render.render(work, a.name, ctx, download=a.download, full=True)   # 一条命令做到能放进时间线：直接出全规格
    return '\n'.join(said + [text]), code


def put(work, a, ctx, tries=0):
    """a.only：出片以前软件自己来换（landed）。只换时间线上这几个文件，只改停稳的时刻：字和数上次放的时候对过，不再对，也不算成员又放了一次。"""
    from . import render
    only = getattr(a, 'only', None)
    base = W.Path(work) / W.EPISODES / f'{W.episode_name(a.episode)}.json'
    began = hashlib.sha256(base.read_bytes()).hexdigest() if base.is_file() else ''   # 渲染要几十秒：渲好以后时间线变了，照新的再对一遍
    a.episode = W.episode_name(a.episode)
    PL.check(a, W.load_plan(W.anim_dir(work, a.name)[0]))   # --push、--at 写错了先说，别等全规格渲完
    plan = W.load_plan(W.anim_dir(work, a.name)[0])
    overlay = bool(plan.get('overlay'))
    for s in plan['scenes']:   # 字取自哪一集的讲话，就只能放进哪一集
        if isinstance(s.get('says'), dict) and s['says'].get('episode') not in (None, a.episode):
            raise Bad(f'{a.name} 第 {s["id"]} 场的字取自 {s["says"]["episode"]} 的讲话，放进 {a.episode} 对不上。放进 {s["says"]["episode"]}，或者照 {a.episode} 另做一个动画。')
    sets = []
    for k in ('x', 'y', 'scale'):   # 整层挪动、缩放：和 cut set 的同名属性一样（范围由 cut 核），渲之前先核是不是个能用的数
        v = getattr(a, k, None)
        if v not in (None, ''):
            try:
                f = float(v)
            except ValueError:
                raise Bad(f'--{k} 写一个数，比如 --{k} 0.5。你写的是 {v!r}。')
            if not math.isfinite(f) or k == 'scale' and f <= 0:
                raise Bad(f'--{k} 写一个' + ('大于 0 的数，比如 --scale 0.5' if k == 'scale' else f'有限的数，比如 --{k} 0.3') + f'。你写的是 {v!r}。')
            sets.append(f'{k}={v}')
    use_plate = bool(plan.get('plate') and not a.no_plate or a.push not in (None, ''))   # 带实拍那段一起放、一起推近
    if use_plate:   # 带实拍那段一起放：秒数由 PL.rows 定（不写 --at 接在主轨末尾），这里不改写 --at
        if a.at == 'end':
            raise Bad(f'{a.name} 带着参照的实拍一起放：不写 --at 就接在主轨末尾，--at 写秒数（比如 --at 4）放在那一秒。')
        at = PL.num(PL.seconds(a.at, '--at')) if a.at else ''
    elif overlay:   # 叠加层不写 --at：分镜里记了从成片第几秒起（照讲话取字的卡片会记）就放那一秒，没记就从第 0 秒
        if a.at == 'end':
            raise Bad(f'{a.name} 是叠加层，叠在实拍的某几秒上，--at 写秒数（比如 --at 4），不能接在最后；不写 --at 从第 0 秒。')
        at = PL.num(PL.seconds(a.at, '--at')) if a.at else (f'{float(plan["at"]):g}' if isinstance(plan.get('at'), (int, float)) and plan['at'] >= 0 else '0')
    else:
        at = PL.num(PL.seconds(a.at, '--at')) if a.at and a.at != 'end' else 'end'
    if only is not None and looks(W.anim_dir(work, a.name)[0], plan)[0] != a.seen:   # 扫描以后、轮到它以前又改过：还没放上去的改动不替成员换上
        return f'刚才又有人改过 {a.name}，还没放进时间线，软件没有换', 1
    aside, redone, there = '', '', [] if a.at or a.track else placed_before(work, a.episode, a.name, f'{W.OUT}/{a.name}')   # 早就在片子里的：字没改过的那几行不再对
    if only is not None:
        there = [x for x in there if x[3] in only]
        if not there:
            return GONE, 0
    if overlay and not use_plate and only is None:   # 要点、金句卡：照它真出现的那几秒逐行对，对不上的不放。先对再渲，不白等
        if not moved_on(plan, there):   # 取词的秒数改过的，下面会说怎么放到新的那一秒，那时照新的那几秒对
            aside = says.gate(work, ctx, plan, a.name, a.episode, there[0][1] - there[0][2] / there[0][4] if there else float(at), plan.get('put_lines', says.card_words(plan)) if there else (), there[0][4] if there else 1.0, a.why)
    # 这一次放在（或者已经在）成片哪几处：[(第几秒, 从动画第几秒开始放, 速度)]。连实拍一起放、没写秒数的不知道
    places = [(x[1], x[2], x[4]) for x in there] or ([(tail_of(work, a.episode, a.track), 0.0, 1.0)] if at == 'end' else [(float(at), 0.0, 1.0)] if at != '' else [])
    if places:   # 数字卡、柱状图：先对写的数和讲的是不是一个，再定说到那个数以前什么时候停稳
        if only is None:
            aside += figures_checked(work, ctx, plan, a, places, plan.get('put_figures', lands.figures_on(plan)) if there else ())
        redo, landed = lands.settle(work, ctx, plan, a.name, a.episode, places, lambda s: by_hand(W.anim_dir(work, a.name)[0], plan, s))
        for s in redo:
            more = write_scene(work, W.anim_dir(work, a.name)[0], plan, s, None)
            redone += chr(10) + more if more else ''
        aside += redone
        if redo or landed:
            W.save_plan(W.anim_dir(work, a.name)[0], plan)
        aside += f'\n{landed}' if landed else ''
    made = looks(W.anim_dir(work, a.name)[0], plan)[0]
    # 放进时间线的是全规格，而且必须是现在这一版：刚才等的可能是正在渲的草稿，或者开渲以后又被改过的旧版，等完再照现在的样子核，对不上就补渲（只渲改过的场）
    done = None
    for _ in range(3):
        text, code = render.render(work, a.name, ctx, full=True)
        if code or render.read_state(W.anim_dir(work, a.name)[0]).get('state') in ('running', 'starting'):
            break
        done = render.current(work, a.name)
        if done:
            break
    if code == 1:
        return f'{a.name} 放不进去，全规格没渲成：{text}', 1
    if render.read_state(W.anim_dir(work, a.name)[0]).get('state') in ('running', 'starting'):
        again = says.put_again(ctx, a.name, a.episode, original=getattr(a, 'original', None))
        return f'{a.name} 要先出全规格才能放进时间线，正在渲：\n{text}\n渲好以后再运行一次 {again}。{redone}', 0
    if not done:
        return f'{a.name} 这次没放：渲的时候一直有人在改，补渲了几次都赶不上最新的样子。等改完，再运行一次 anim put。', 1
    if only is not None and looks(W.anim_dir(work, a.name)[0], W.load_plan(W.anim_dir(work, a.name)[0]))[0] != made:
        return f'渲的时候 {a.name} 又有人改过，没有换', 1
    why = f'放{"叠加层" if overlay else "动画"} {a.name}'
    placed = None
    episode_file = W.Path(work) / W.EPISODES / f'{a.episode}.json'
    seen = hashlib.sha256(episode_file.read_bytes()).hexdigest() if episode_file.is_file() else ''   # 下面放哪条轨、哪一秒都照这一刻算，存之前 cut 再核一次没人改过
    if seen != began and tries < 2:   # 渲的时候别人改了时间线：口播、卡都可能挪了，从头再对一遍（渲好的不用重渲）
        return put(work, a, ctx, tries + 1)
    old = [] if a.at or a.track else placed_before(work, a.episode, a.name, done)
    if only is not None:   # 渲的时候被人删掉的、换成别的了的，不加回去
        old = [x for x in old if x[3] in only]
        if not old:
            return GONE, 0
    if behind := moved_on(plan, old):
        cid, start = behind
        ep = episode_arg(a.episode)
        again = says.put_again(ctx, a.name, a.episode, *(['--no-plate'] if plan.get('plate') else []), '--at', f'{plan["at"]:g}')
        raise Bad(f'{a.name} 现在的字对着成片第 {plan["at"]:g} 秒起的讲话，时间线上那一段（片段 {cid}）还在第 {start:g} 秒。'
                  f'先把新的放上去：{again}；放成了，再 cut rm {ep} {cid} 拿掉旧的。要留在原处就 cut swap {ep} {cid} {done}。')
    if old:   # 重渲以后再 put：换掉时间线上那段旧版，别在主轨末尾再接一份
        rows, command = swap_rows(work, a, done, old, render.length(work, a.name), ctx)
        if rows is None:   # 时间线上已经是最新这一版
            here = W.anim_dir(work, a.name)[0]
            if lands.mine(plan) and (plan.get('put_as') or {}).get(done) != (now := list(looks(here, W.load_plan(here)))):
                W.save_plan(here, dict(W.load_plan(here), put_as=dict(plan.get('put_as') or {}, **{done: now})))
            return command, 0
    elif use_plate:
        rows, command, *placed = PL.rows(work, a, plan, done, sets, episode_arg)
    elif overlay and not a.track:
        # 叠加层放到实拍上面：那几秒有画面的轨里最上面那条再往上，第一条没锁、没隐藏的画面轨；没有就在最上面新加一条（同一次保存里加轨再放）
        lane, fresh = overlay_lane(work, a.episode, float(at), render.length(work, a.name))
        rows = (([['track', 'add', 'video', '--name', '叠加层', '--why', f'叠加层 {a.name} 放在实拍上面']] if fresh else [])
                + [['add', done, '--at', at] + (['--track', lane] if lane else []) + sets + ['--why', why]])
        command = ((f'cut track {episode_arg(a.episode)} add video --name 叠加层，再 ' if fresh else '')
                   + f'cut add {episode_arg(a.episode)} {done} --at {at}' + (f' --track {lane}' if lane else '') + (' ' + ' '.join(sets) if sets else ''))
    else:
        track = a.track or ('' if overlay else free_track(work, a.episode, a.name, at, render.length(work, a.name)))
        rows = [['add', done, '--at', at] + (['--track', track] if track else []) + sets + ['--why', why]]
        command = f'cut add {episode_arg(a.episode)} {done} --at {at}' + (f' --track {track}' if track else '') + (' ' + ' '.join(sets) if sets else '')
    hand = ctx.get('anim_put')
    if not callable(hand):
        return f'渲好的在 {done}。用这条放进时间线：{command}', 0
    folder = W.folder(work, W.OUT)
    sheet = W.handoff(folder, '放入')
    W.write_text(sheet, json.dumps(dict(timeline=seen, rows=rows) if seen else rows, ensure_ascii=False))
    try:
        text, code = hand(a.episode, W.rel_of(work, sheet))
    finally:
        try:
            sheet.unlink()
        except OSError:
            pass
    if code:
        return f'没放进去：{text}\n也可以自己用：{command}', code
    emit(ctx, 'put', name=a.name, episode=a.episode, file=done)
    marks = dict(put_at=plan['at']) if isinstance(plan.get('at'), (int, float)) and plan.get('put_at') != plan['at'] else {}   # 记下放的时候取词对着第几秒：以后改了秒数才认得出
    if overlay and not use_plate and says.card_words(plan) and plan.get('put_lines') != says.card_words(plan):   # 也记下放上去的是哪几行字：以后只对改过的
        marks['put_lines'] = says.card_words(plan)
    if (now_on := lands.figures_on(plan)) and plan.get('put_figures') != now_on:   # 数字卡、柱状图放上去的是哪几个数，也记下
        marks['put_figures'] = now_on
    folder = W.anim_dir(work, a.name)[0]
    if lands.mine(plan):   # 这个文件是照什么样子、什么时刻停稳渲的：出片以前拿来比
        marks['put_as'] = dict(list((plan.get('put_as') or {}).items())[-11:], **{done: list(looks(folder, W.load_plan(folder)))})
    if marks:
        W.save_plan(folder, {k: v for k, v in dict(W.load_plan(folder), **marks).items() if k != 'waited'})
    if old:
        unused = [f'--{k}' for k in ('x', 'y', 'scale', 'push') if getattr(a, k, None) not in (None, '')]
        return (f'{a.name} 换成了新渲的一版（{done}）：{a.episode} 里原来那段的位置、大小、推近都照旧。\n{text}{aside}'
                + (f'\n这次写的 {"、".join(unused)} 没用上：已经放过的只换素材。要改位置先 cut set 改那段，推近过的再 cut motion … --replace 重推；'
                   f'要整段重放，先用 anim put 指定秒数把新的放上去，放成了再 cut rm 旧的那段。' if unused else '')), 0
    now = ''
    if overlay and not placed and len(plan['scenes']) > 1:   # 几场的叠加层：时间线上各在第几秒，和用户说的对一对
        try:
            now = f'\n在时间线上：{W.when(plan, float(at))}。和用户说的时刻对一对：差了、或者该同时在的没同时在，就拆成几个动画各放各的（一样东西一个，anim put 写各自的 --at）。'
        except ValueError:
            pass
    return f'{a.name} 放进了 {a.episode}。\n{text}{now}{aside}' +(f'\n{PL.look(a, episode_arg, *placed)}' if placed else ''), 0


def figures_checked(work, ctx, plan, a, places, settled):
    """数字卡、柱状图上的数和那几秒讲的对不上：退回来一次，写明讲的是几；再放就放，写了原因的记下来，回话里留一句。那几秒没讲到这个数的不拦，说一句。"""
    wrong, unsaid, done = lands.check(work, ctx, plan, a.name, a.episode, places, settled)
    new, again = says.sort_out(work, a.name, wrong, a.why, ctx)
    if new:
        raise Bad(f'{a.name} 这次先没放进时间线，时间线上原来的都没动：卡上的数和它出现的那几秒讲的对不上。{"；".join(x[2] for x in new)}。\n'
                  f'写错了就改：anim set {says.name_arg(ctx, a.name)} {new[0][0]} --value 数（柱状图是 --bars "名字=数,…"），再放一次；转写听错的先 material fix 改。{says.ONCE}')
    out = [f'{says.insisted(again, says.reason(work, a.name, again, a.why))}：画面上的数和讲的不一样。'] if again else []
    if unsaid:
        out.append(f'{"、".join(unsaid)}，{"那几秒没讲到这个数" if done else "那几秒没有转写过的讲话"}，没有核对，你自己对一眼。')
    return ''.join('\n' + x for x in out)


def tail_of(work, episode, track=''):
    """接在最后是接在成片第几秒：写了轨的看那条轨，没写的看主轨。读不出来当第 0 秒。"""
    try:
        tracks = [t for t in json.loads((W.Path(work) / W.EPISODES / f'{episode}.json').read_text(encoding='utf-8-sig'))['tracks'] if t.get('kind') == 'video']
        one = next((t for t in tracks if track and t.get('id') == track), None) or next((t for t in tracks if t.get('main')), tracks[0])
        return max((float(c['start']) + float(c['duration']) for c in one.get('clips') or []), default=0.0)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        return 0.0


def looks(folder, plan):
    """这段动画现在的样子：(指纹, {场号: 停稳的时刻})。指纹算的是分镜里成员写的、每一场的场景文件、成员放进 素材/ 的图，软件自己定的停稳时刻、自己照数重画的柱子、自己记的几样不算；
    放上去、换上去的时候记下（put_as），出片以前认得出放过以后改没改过、片子里那一版是什么时候停稳的。"""
    hand = {str(s['id']) for s in lands.mine(plan) if by_hand(folder, plan, s)}
    timed = {str(s['id']): s['roll'] for s in lands.mine(plan) if str(s['id']) not in hand}
    kept = {k: v for k, v in plan.items() if k != 'waited' and not k.startswith('put_')}
    kept['scenes'] = [{k: v for k, v in s.items() if k not in ('said', 'roll') and (k, v) != ('scaled', 'auto')} for s in plan['scenes']]
    parts = [json.dumps(kept, ensure_ascii=False, sort_keys=True, default=str).encode('utf-8'), pieces.assets_print(folder, theirs=True).encode('utf-8')]
    for s in plan['scenes']:
        try:
            parts.append(b'' if str(s['id']) in timed else build.scene_path(folder, s['id']).read_bytes())
        except OSError:
            parts.append(b'')
    return _sha(b'\0'.join(parts)), timed


GONE = '时间线上已经没有这张卡了，没有新放。'
SWAP_WAIT = 55   # 出片以前换卡，前台一共最多等这么多秒，剩下的时间留给出片


def to_land(work, episode, folder, ctx, out, there=None):
    """出片以前，这个动画要不要重定停稳的时刻：要就回 {名字, 时间线上的哪几个文件, 记号, 等过没有}，不用回 None。要告诉成员的写进 out。只读，不改分镜。"""
    from . import render
    name, plan = folder.name, W.load_plan(folder)
    if there is None:
        there = placed_before(work, episode, name, f'{W.OUT}/{name}')
    if not there or not lands.mine(plan):
        return None
    (now, timed), known = looks(folder, plan), dict(plan.get('put_as') or {})
    was = [dict(s) for s in lands.mine(plan)]
    if any(x[3] not in known for x in there):   # 以前版本放的，没记下：照现在的样子渲出来的正是片子里那一版，才算没改过
        same = render.current(work, name)
        known.update({same: [now, timed]} if same and same not in known else {})
    fresh = [x for x in there if (known.get(x[3]) or [''])[0] == now]
    lands.settle(work, ctx, plan, name, episode, [(x[1], x[2], x[4]) for x in fresh or there], lambda s: str(s['id']) not in timed)
    want = {str(s['id']): s['roll'] for s in lands.mine(plan) if str(s['id']) in timed}
    late = [str(s['id']) for s, o in zip(lands.mine(plan), was) if str(s['id']) not in timed and lands.earlier(s.get('said'), o.get('said'))]
    if late:
        out.append(f'「{name}」第 {"、".join(late)} 场的数字卡你手改过，软件没动它；现在口播说到那个数比上次放的时候早了，请自己对一下那一刻画面上是不是已经是这个数。')
    elif not fresh and want != timed and not any(x[3] in known for x in there):   # 以前版本放的，又对不上现在的样子：可能改过，也可能只是软件更新了
        out.append(f'「{name}」的数字卡按现在的口播该重新定停稳的时刻，可是软件认不出片子里那张和现在的是不是同一张，没动它。要重新定，先 {says.put_again(ctx, name, episode)}，再出一版。')
    elif any(x[3] in known for x in there if x not in fresh):
        out.append(f'「{name}」改过以后还没放进时间线，软件没动它，这一版片子里还是原来那张。要用改过的，先 {says.put_again(ctx, name, episode)}，再出一版；不用就不用管。')
    files = sorted({x[3] for x in fresh if known[x[3]][1] != want})
    if not files:
        return None
    return dict(name=name, folder=folder, files=files, mark=[now, want], tried=plan.get('waited') == [now, want])


def landed(work, a, ctx):
    """出片以前（cut export 叫它，成员也能自己跑）：这一集上的数字卡、柱状图挨个再算一遍。卡挪过、变过速、口播又剪过的，照现在说到的时刻重渲、换上；没变的一声不响。
    只改停稳的时刻，只换时间线上原来那几段：放过以后又改过的不碰，说一句；渲的时候被人删掉的，不再加回去。
    同一张卡同一个时刻只请成员等一次（回 2，先别出片）；等过还没渲好、渲不成的，照原来那一版出片，说清是哪张、为什么。"""
    from . import render
    a.episode = W.episode_name(a.episode)
    home, out, todo, began = W.Path(work) / W.HOME, [], [], time.monotonic()
    index = placed_index(work, a.episode)
    for folder in sorted(x for x in (home.iterdir() if home.is_dir() else ()) if x.is_dir() and (x / W.PLAN).is_file()):
        there = index.get((W.OUT, folder.name))
        if not there:
            continue
        try:
            todo.append(to_land(work, a.episode, folder, ctx, out, there))
        except (Bad, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            if there:
                out.append(f'「{folder.name}」的数字卡这次没能照口播再对一遍（{first_line(error)}），照原来那一版出片。')
    todo = [x for x in todo if x]
    for k, job in enumerate(todo):
        name, folder = job['name'], job['folder']
        as_was = f'「{name}」的数字卡没换成，照原来那一版出片，说到那个数的时候画面上可能还没停稳'
        def redo():
            return f'要换就先 {says.put_again(ctx, name, a.episode)}，再出一版。'
        st = render.read_state(folder)
        if job['tried'] and st.get('state') == 'failed' and st.get('kind') != 'draft':   # 上次就没渲成：不再从头渲一遍
            out.append(f'{as_was}：上次没渲成，{str(st.get("why") or "原因没拿到").rstrip("。")}。{redo()}')
            continue
        was = to_redraw(W.load_plan(folder))
        left = max(10, min(SWAP_WAIT, (ctx.get('foreground_s') or SWAP_WAIT * 2) / 2) - (time.monotonic() - began))
        try:
            text, code = put(work, argparse.Namespace(name=name, episode=a.episode, at='', track='', x=None, y=None, scale=None, push=None, no_plate=True, download=False, why='',
                                                      only=job['files'], seen=job['mark'][0]), dict(ctx, foreground_s=left + 5))
        except (Bad, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            text, code = first_line(error), 1
        if text == GONE:
            continue
        bars = f'{REDRAWN}。' if to_redraw(W.load_plan(folder)) < was else ''
        busy = not code and render.read_state(folder).get('state') in ('running', 'starting')
        if not code and not busy:
            out.append(f'「{name}」的数字卡照现在的口播重新定了停稳的时刻，换上了。{bars}')
            continue
        plan = W.load_plan(folder)
        W.save_plan(folder, dict(plan, waited=job['mark']))
        if code:
            out.append(f'{as_was}：{first_line(text)}。' + ('照这句做完，再出一版。' if 'anim put' in first_line(text) else redo()))
            continue
        later, rest = render.wait_command(name, ctx), [x['name'] for x in todo[k + 1:]]
        more = f'\n{"".join(f"「{x}」" for x in rest)}的数字卡也要重新定，等这一张渲好再换。' if rest else ''
        if job['tried']:
            out.append(f'{as_was}：还在渲。渲好以后再出一版就换上，运行这一条让软件接着等：\n{later}{more}')
            break
        out.append(f'「{name}」的数字卡照现在的口播重新定了停稳的时刻，正在渲，渲好再出片。{bars}运行这一条让软件接着等：\n{later}{more}')
        return '\n'.join(out), 2
    return '\n'.join(out), 0


def first_line(error):
    """一句话里说得完的原因，结尾不带句号。"""
    text = str(error).strip()
    return text.splitlines()[0][:300].rstrip('。') if text else type(error).__name__


def placed_before(work, episode, name, done):
    """这一集里已经放着的这个动画的成品（和 done 同一个文件夹里的 名字_v几.mov/.mp4）：[(片段编号, 起点秒, 入点秒, 素材, 速度), …]。一集读不出回 []。"""
    home = str(done).replace('\\', '/').rsplit('/', 1)[0]
    return placed_index(work, episode).get((home, name), [])


def placed_index(work, episode):
    path = W.Path(work) / W.EPISODES / f'{episode}.json'
    try:
        doc = json.loads(path.read_text(encoding='utf-8-sig'))
        clips = [c for t in doc.get('tracks') or [] if isinstance(t, dict) for c in t.get('clips') or [] if isinstance(c, dict)]
    except (OSError, ValueError, AttributeError, TypeError):
        return {}
    found = {}
    for c in clips:
        media = str(c.get('media') or '').replace('\\', '/')
        folder, _, file = media.rpartition('/')
        match = re.fullmatch(r'(.+)_v[0-9]+\.(mov|mp4)', file)
        if match and c.get('id'):
            try:
                row = (str(c['id']), float(c.get('start') or 0), float(c.get('in') or 0), media, max(float(c.get('speed') or 1), 0.01))
                found.setdefault((folder, match[1]), []).append(row)
            except (TypeError, ValueError):
                continue
    return found


MOVED = 0.05   # 上次放的秒数和现在照讲话算出来的差这么多以上，算取词的秒数改过


def moved_on(plan, old):
    """上次放好以后取词的秒数又改过：只换素材会把新字留在旧位置。回 (片段编号, 还在第几秒)，没有就 None。成员自己挪过的不算，照旧换在原处。"""
    if not isinstance(plan.get('at'), (int, float)) or not any(isinstance(s.get('says'), dict) for s in plan['scenes']):
        return None
    return next(((cid, start) for cid, start, *_ in old if abs((plan.get('put_at') if isinstance(plan.get('put_at'), (int, float)) else start) - plan['at']) > MOVED), None)


def swap_rows(work, a, done, old, length, ctx=None):
    """时间线上已经有这个动画的旧版：换成 done（位置、长短、入点、关键帧、推近都留着）。回 (清单, 备用命令)；最新这版已经在了回 (None, 回话)。
    新渲的和旧的那一版长度不一样就不换（换上去会截短或不够长）：说清先把新的放在哪一秒、放成了再删哪段。比的是两版成品自己的长度，时间线上剪短、变过速的不算。"""
    ep = episode_arg(a.episode)
    fresh = [c for c in old if c[3] != done]
    if not fresh:
        return None, f'{a.name} 最新这一版（{done}）已经在 {a.episode} 里了，不用再放。要再放一份，写 --at 秒。'
    for cid, start, _, media, _ in fresh:
        before = (PL.probe(W.Path(work) / media) or {}).get('duration')
        if length and before and abs(float(before) - length) > 0.05:
            again = says.put_again(ctx, a.name, a.episode, *(['--no-plate'] if W.load_plan(W.anim_dir(work, a.name)[0]).get('plate') else []), '--at', f'{start:g}')
            raise Bad(f'{a.episode} 里已经有 {a.name} 的旧版（片段 {cid}，从第 {start:g} 秒起），旧版 {float(before):g} 秒、这一版 {length:g} 秒，长度变了换不了。'
                      f'先把新的放上去：{again}（当初连实拍一起放的，那段实拍不用动）；放成了，再 cut rm {ep} {cid} 拿掉旧的。')
    rows = [['swap', cid, done, '--in', f'{inn:g}', '--why', f'{a.name} 重渲了，换成新的一版'] for cid, _, inn, *_ in fresh]
    return rows, '；'.join(f'cut swap {ep} {cid} {done} --in {inn:g}' for cid, _, inn, *_ in fresh)


def overlay_lane(work, episode, start, dur):
    """叠加层放哪条画面轨：(轨号, 要不要新加一条)。那几秒有画面的轨（隐藏的不算）里最上面那条再往上（一集里画面轨越靠后越在上面，至少在主轨上面），
    第一条没锁、没隐藏的画面轨就是；没有就新加一条，轨号照 cut 加轨的规矩（v 加最小没用过的数）。一集读不出回 ('', False)，交给 cut add 自己说。"""
    path = W.Path(work) / W.EPISODES / f'{episode}.json'
    try:
        doc = json.loads(path.read_text(encoding='utf-8-sig'))
        tracks = [(i, t) for i, t in enumerate(doc.get('tracks') or []) if isinstance(t, dict) and t.get('kind') == 'video']
    except (OSError, ValueError, AttributeError):
        return '', False
    end = start + (dur or 0.1)

    def busy(t):
        return any(isinstance(c, dict) and float(c.get('start') or 0) < end - 1e-3 and start < float(c.get('start') or 0) + float(c.get('duration') or 0) - 1e-3
                   for c in t.get('clips') or [])
    floor = max([i for i, t in tracks if not t.get('hidden') and busy(t)] + [i for i, t in tracks if t.get('main')], default=-1)
    for i, t in tracks:
        if i > floor and not t.get('locked') and not t.get('hidden') and not busy(t):
            return str(t.get('id')), False
    n = 1
    while any(isinstance(t, dict) and t.get('id') == f'v{n}' for t in doc.get('tracks') or []):
        n += 1
    return f'v{n}', True


def episode_arg(ep):
    return f'"{ep}"' if re.search(r'\s', ep) else ep   # 带空格的集名在备用命令里加引号


def free_track(work, episode, name, at, dur):
    """没写 --track、又给了 --at 秒时：找一条那几秒空着的画面轨（主轨以外的优先），动画当插画面盖在上面，口播照常。
    都占着就说清怎么加一条。--at end 接在主轨后面，不用找。"""
    if not at or at == 'end':
        return ''
    try:
        start = float(at)
    except ValueError:
        return ''
    path = W.Path(work) / W.EPISODES / f'{episode}.json'
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return ''   # 集不在或读不出：交给 cut add 自己说
    tracks = [t for t in doc.get('tracks') or [] if isinstance(t, dict) and t.get('kind') == 'video' and not t.get('locked') and not t.get('hidden')]
    end = start + (dur or 0.1)
    for t in sorted(tracks, key=lambda t: bool(t.get('main'))):
        busy = any(float(c.get('start') or 0) < end - 1e-3 and start < float(c.get('start') or 0) + float(c.get('duration') or 0) - 1e-3
                   for c in t.get('clips') or [] if isinstance(c, dict))
        if not busy:
            return str(t.get('id'))
    raise Bad(f'{episode} 在 {start:g} 到 {end:g} 秒每条画面轨都有东西。先加一条：cut track {episode} add video --name 动画，'
              f'再 anim put {name} {episode} --at {at} --track 新轨的编号（cut show {episode} 看编号）。')


def emit(ctx, kind, **fields):
    if callable(ctx.get('emit')):
        try:
            ctx['emit'](kind, **fields)
        except Exception:
            pass
