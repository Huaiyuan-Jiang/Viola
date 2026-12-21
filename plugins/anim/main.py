"""anim：一句话做一段 MG 动画（3D 也从这里进），渲成视频，放进时间线。
做法：先排分镜（每场用模板，几个参数就出；要特别的才手写一场），一场一个小文件，装配和检查交给软件，渲染用软件带的 HyperFrames。"""
import argparse
import hashlib
import json
import re

from . import build
from . import templates as T
from . import work as W
from .work import Bad

try:
    from . import three   # 3D 的子目录：模板、建模（见 README「3D 怎么接进来」）
except ImportError:
    three = None

HELP = '''anim：做一段动画（MG 文字、数字、图表动画；3D 见 anim 3d help），渲成视频放进时间线。
最快：anim make 名字 模板 --title "大标题" [--sub "副标题"] [--like 集名]：建好、渲好，回话给放进时间线的命令。
一步步：
- anim list：有哪些模板、每个要写什么。
- anim new 名字 [--like 集名 | --size 1080x1920] [--fps 30]：建一个动画（画面大小照那一集）。
- anim add 名字 模板 [--dur 秒] [--title 字] [--sub 字] [--items "a|b|c"] [--value 数] [--unit 字] [--label 字] [--quote 字] [--source 字] [--bars "甲=1,乙=2"] [--text 键=值] [--color 8b6cff] [--bg 11131f] [--over 场号 [--place 左|右|上|下|中]]：加一场。模板写「手写」就给你一个空的场景文件自己写。
- anim set 名字 场号 [同上的参数，--over 除外]：改一场；anim rm 名字 场号：删一场；anim status 名字：每场写好没有、渲到哪了。
- 叠层：anim add 名字 模板 … --over 场号：这一场和第几场同时放、叠在它上面（底透明），最长和底下那场一样长；图形字默认放左边、垫半透明深色，--place 右/上/下/中 换位置，别挡住 3D 主体（3D 模板的主体多半在中间偏右，字放左边最稳）。3D 场上叠图形字（要点、数字、标题），或图形场上叠 3D 物体，都这样做；讲原理、做科普时常用：3D 演过程，上面叠要点。
- anim check 名字：装配并检查，不渲。
- anim render 名字：渲成视频（第一次用要先下渲染组件，命令会先告诉你多大）。渲得久会给你一条 later 命令。
- anim put 名字 集名 [--at 秒|end] [--track 轨]：把渲好的最新一版放进时间线。
- anim prepare [--download]：单独下动画工具（3D 建模说要先下载、或者说渲染用的浏览器起不来时用；--browser 只下备用浏览器）。不加 --download 只说要下什么、多大。
手写一场时一场一个文件、写短一点（场景/场号.html），动画最后写 scene(tl, "场号")，写完 anim check；断了只重写那一场。'''

COMMANDS = ('list', 'new', 'add', 'set', 'rm', 'status', 'check', 'render', 'wait', 'put', 'make', 'prepare', '3d')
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
    if sub in ('add', 'make'):
        p.add_argument('--over', default='')
    if sub in ('add', 'set', 'make'):
        p.add_argument('--place', default=None)
    if sub in ('render', 'make'):
        p.add_argument('--download', action='store_true')
    if sub == 'put':
        p.add_argument('episode')
        p.add_argument('--at', default='end')
        p.add_argument('--track', default='')
    return p


def run(args, ctx):
    if not args or args[0] in ('help', '-h', '--help'):
        return HELP, 0
    sub, rest = args[0], list(args[1:])
    if sub not in COMMANDS:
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
            return (usage[0] if usage else HELP), 0 if rest else 1
        a = parser(sub).parse_args(rest)
        work = ctx['work']
        if sub == 'new':
            return new(work, a, ctx), 0
        if sub == 'add':
            return add(work, a, ctx), 0
        if sub == 'set':
            return change(work, a, ctx), 0
        if sub == 'rm':
            return remove(work, a), 0
        if sub == 'status':
            return status(work, a.name, refresh(work, a.name, write=False)[0]), 0
        if sub == 'check':
            return checked(work, a.name, *refresh(work, a.name))
        if sub in ('render', 'wait'):
            from . import render
            return render.render(work, a.name, ctx, download=getattr(a, 'download', False), wait_only=sub == 'wait')
        if sub == 'put':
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
    if three is not None and getattr(three, 'TEMPLATES', None):
        lines.append('3D 模板（字段用 --text 键=值，anim 3d help 看每个要什么）：')
        lines += [f'- {k}：{v}' for k, v in three.TEMPLATES.items()]
    lines.append('一段动画可以有几场：先 anim new 名字，再一场一场 anim add 名字 模板 …，加完 anim render 名字（只要一场就用 anim make 一条做完）。')
    lines.append('图形和 3D 可以混着用：一场一场接着放，或者用 --over 场号 把一场叠在另一场上面同时放（叠的那一场底是透明的）。'
                 '比如 3D 场演水怎么结冰，上面叠一场「要点」写三步；渲好 anim put 放进时间线，再 cut export 导出。')
    return '\n'.join(lines)


def canvas(work, a):
    if a.size:
        size, fps, said = W.size_of(a.size), 30.0, ''
    else:
        ep = a.like or W.only_episode(work)
        if ep:
            w, h, fps = W.episode_canvas(work, ep)
            size, said = [w, h], f'画面照 {ep}：{w}×{h}'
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
        raise Bad(f'已经有叫 {a.name} 的动画了。接着加场用 anim add {a.name} …，看现状用 anim status {a.name}；要重来换个名字。')
    size, fps, said = canvas(work, a)
    W.folder(work, f'{rel}/{W.SCENES}')
    W.save_plan(folder, {'kind': 'mg', 'size': size, 'fps': fps, 'scenes': []})
    emit(ctx, 'new', name=a.name, size=size, fps=fps)
    return f'建好了 {rel}/（{said or f"{size[0]}×{size[1]}"}，{fps:g} 帧/秒）。下一步 anim add {a.name} 模板 …（anim list 看模板）。'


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


def write_scene(work, folder, plan, scene, a):
    """按模板生成这一场的文件（手写场只在文件不在时放一个起头）。回给成员看的一句。"""
    path = build.scene_path(folder, scene['id'])
    W.folder(work, f'{W.HOME}/{folder.name}/{W.SCENES}')
    tpl = scene.get('template')
    if tpl == T.HAND:
        if not path.is_file():
            W.write_text(path, T.hand_skeleton(scene['id'], scene['dur']))
        return (f'第 {scene["id"]} 场是手写场：把这一场写进 {W.HOME}/{folder.name}/{W.SCENES}/{scene["id"]}.html（只这一场，写短一点），写完 anim check {folder.name}。'
                + (f'这一场叠在第 {scene["over"]} 场上，别铺满屏的背景色，不然盖住底下那场。' if scene.get('over') else ''))
    if tpl in T.MG:
        W.write_text(path, T.make(tpl, scene['id'], plan['size'], scene['dur'], scene.get('text') or {}, scene.get('bg'), scene.get('color'),
                                  clear=bool(scene.get('over')), place=scene.get('place')))
        return ''
    if str(tpl).startswith('3d-') and three is not None and hasattr(three, 'scene_files'):
        assets = W.folder(work, f'{W.HOME}/{folder.name}/{W.ASSETS}')
        try:
            text = dict(scene.get('text') or {})
            for k in ('color', 'bg'):   # 颜色也交给 3D（它的字段都在 text 里）
                if scene.get(k):
                    text.setdefault(k, scene[k])
            if scene.get('over'):   # 叠层：底透明，露出下面那一场
                text['bg'] = '透明'
            hand = hand_edited(folder, scene) if tpl == '3d-场景' else False
            said = three.scene_files(tpl, text, tuple(plan['size']), scene['dur'], path, assets)
        except ValueError as error:
            raise Bad(str(error))
        if tpl == '3d-场景':
            remember(work, folder, plan, scene)
            if hand:
                said = f'{said}。{W.SCENES}/{scene["id"]}.html 你手改过，这次照场景说明 JSON 重新生成了，手改的部分没留下（要改样子就改 JSON）'
        return str(said or '')
    raise Bad(f'没有叫 {tpl} 的模板。用 anim list 看有哪些。')


def refresh(work, name, write=True):
    """3d-场景 那一场是照场景说明 JSON 生成的。加完又改了 JSON（或直接改了分镜里这一场的时长、颜色）的，检查、渲染前照现在的样子重新生成，渲出来才是改过的样子；
    都没变就不重写，成员手改过的生成文件留着，只查一遍（模型删了之类照样报）。
    回 (有问题的那几场「第 xx 场：…」, 要告诉成员的话)。看状态时 write=False：只查不写，渲染进行中也不动正在渲的文件，JSON 坏了照样看得到进度。"""
    folder, _ = W.anim_dir(work, name)
    plan = W.load_plan(folder)
    problems, notes = [], []
    for s in plan['scenes']:
        if s.get('template') != '3d-场景':
            continue
        try:
            if write and stale(folder, plan, s):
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


RECORD = '.3d生成记录.json'   # 场景/ 下：每场 3d-场景 生成时的输入指纹（JSON 内容加分镜里这一场的参数）和生成出来的文件指纹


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


def remember(work, folder, plan, s):
    out = build.scene_path(folder, s['id'])
    rec = _records(folder)
    rec[str(s['id'])] = {'in': scene_key(folder, plan, s), 'out': _sha(out.read_bytes())}
    W.write_text(folder / W.SCENES / RECORD, json.dumps(rec, ensure_ascii=False, indent=1))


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


def place_of(a):
    v = getattr(a, 'place', None) or '左'
    if v not in T.PLACES:
        raise Bad(f'--place 写 左、右、上、下、中 之一（叠层的字放哪，默认左边）。你写的是 {v!r}。')
    return v


def template_of(name):
    if name in T.MG or name == T.HAND:
        return name
    if str(name).startswith('3d-') and three is not None and name in (getattr(three, 'TEMPLATES', None) or {}):
        return name
    raise Bad(f'没有叫 {name} 的模板。' + listing())


def add(work, a, ctx):
    folder, rel = W.anim_dir(work, a.name)
    plan = W.load_plan(folder)
    if len(plan['scenes']) >= W.MAX_SCENES:
        raise Bad(f'{a.name} 已经有 {W.MAX_SCENES} 场了，再多就分成两个动画。')
    tpl = template_of(a.template)
    default = T.MG[tpl][2] if tpl in T.MG else 4.0
    scene = {'id': W.next_id(plan), 'dur': duration(a.dur, default), 'template': tpl, 'text': text_of(a)}
    over = getattr(a, 'over', '')
    if over:
        under = W.find_scene(plan, over)
        if under.get('over'):
            raise Bad(f'第 {under["id"]} 场自己就是叠层。叠在普通的一场上：--over 写那一场的场号（anim status {a.name} 看）。')
        scene['over'] = under['id']
        scene['place'] = place_of(a)
        scene['dur'] = min(duration(a.dur, under['dur']), float(under['dur']))   # 和底下那一场一起出现，最长和它一样长
    for k in ('color', 'bg'):
        if getattr(a, k):
            scene[k] = T.color(getattr(a, k), f'--{k}')   # 存成 #小写六位：3D 部分只认带 # 的
    said = write_scene(work, folder, plan, scene, a)   # 先出文件：参数不对就不记进分镜
    plan['scenes'].append(scene)
    if tpl.startswith('3d-'):
        plan['kind'] = '3d' if all(str(s.get('template', '')).startswith('3d-') for s in plan['scenes']) else 'mixed'
    W.save_plan(folder, plan)
    emit(ctx, 'scene', name=a.name, scene=scene['id'], template=tpl)
    return (f'加好了第 {scene["id"]} 场（{tpl}，{scene["dur"]:g} 秒' + (f'，叠在第 {scene["over"]} 场上面' if scene.get('over') else '') + f'），整段现在 {W.total(plan):g} 秒。'
            + (f'\n{said}' if said else f'\n要再加场就 anim add {a.name} …；加完 anim render {a.name}。'))


def change(work, a, ctx):
    folder, rel = W.anim_dir(work, a.name)
    plan = W.load_plan(folder)
    scene = W.find_scene(plan, a.scene)
    new_scene = dict(scene, text=text_of(a, scene.get('text')), dur=duration(a.dur, scene['dur']))
    if getattr(a, 'place', None):
        new_scene['place'] = place_of(a)
    if scene.get('over'):   # 叠层最长和底下那场一样长
        new_scene['dur'] = min(new_scene['dur'], float(W.find_scene(plan, scene['over'])['dur']))
    for k in ('color', 'bg'):
        if getattr(a, k):
            new_scene[k] = T.color(getattr(a, k), f'--{k}')
    said = write_scene(work, folder, plan, new_scene, a) if new_scene.get('template') != T.HAND else ''
    scene.clear()
    scene.update(new_scene)
    for top in [s for s in plan['scenes'] if str(s.get('over')) == str(scene['id']) and float(s['dur']) > float(scene['dur'])]:
        top['dur'] = float(scene['dur'])   # 底下那场改短了：叠在上面的跟着改短，按新时长重出，淡出照常在末尾
        more = write_scene(work, folder, plan, top, a) if top.get('template') != T.HAND else ''
        more = '。'.join(x for x in str(more or '').split('。')[1:] if x.strip())   # 第一句是「3D 场 xx：几个物体」；后面是手改被冲掉之类要成员知道的
        said += (chr(10) if said else '') + f'叠在上面的第 {top["id"]} 场跟着改成 {top["dur"]:g} 秒。' + ('（手写场，里面的动画时间自己对一下。）' if top.get('template') == T.HAND else '') + (f'{more}。' if more else '')
    W.save_plan(folder, plan)
    emit(ctx, 'scene', name=a.name, scene=scene['id'], template=scene.get('template'))
    return f'改好了第 {scene["id"]} 场（{scene["dur"]:g} 秒），整段 {W.total(plan):g} 秒。' + (f'\n{said}' if said else '')


def remove(work, a):
    folder, rel = W.anim_dir(work, a.name)
    plan = W.load_plan(folder)
    scene = W.find_scene(plan, a.scene)
    tops = [s for s in plan['scenes'] if s is not scene and str(s.get('over')) == str(scene['id'])]
    for s in [scene] + tops:   # 底下那一场删了，叠在它上面的也一起删
        plan['scenes'].remove(s)
    W.save_plan(folder, plan)
    rec = _records(folder)
    if any(str(s['id']) in rec for s in [scene] + tops):   # 场号以后可能再用：旧记录留着会把新的一场当成手改过
        W.write_text(folder / W.SCENES / RECORD, json.dumps({k: v for k, v in rec.items() if k not in {str(s['id']) for s in [scene] + tops}},
                                                            ensure_ascii=False, indent=1))
    return (f'删掉了第 {scene["id"]} 场' + (f'和叠在它上面的第 {"、".join(s["id"] for s in tops)} 场' if tops else '')
            + f'（文件留着没删）。整段现在 {W.total(plan):g} 秒。')


def status(work, name, problems=()):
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
    lines.append(render.said_state(work, name))
    return '\n'.join(lines)


def checked(work, name, problems=(), notes=()):
    folder, plan, bad, warn = build.check(work, name, three)
    bad, warn = list(problems) + bad, list(notes) + warn
    if bad:
        return '还渲不了，先改这些（只改点到的那几场）：\n' + '\n'.join(f'- {x}' for x in bad) + ''.join(f'\n提醒：{x}' for x in warn), 1
    build.assemble(folder, plan)
    return f'{name} 检查过了，{len(plan["scenes"])} 场共 {W.total(plan):g} 秒，可以 anim render {name}。' + ''.join(f'\n提醒：{x}' for x in warn), 0


def make(work, a, ctx):
    """一条命令：没有就建、加这一场、渲。"""
    folder, _ = W.anim_dir(work, a.name, must=False)
    said = []
    if not (folder / W.PLAN).is_file():
        said.append(new(work, a, ctx).split('下一步')[0].strip())
    said.append(add(work, a, ctx).split('\n')[0])
    from . import render
    text, code = render.render(work, a.name, ctx, download=a.download)
    return '\n'.join(said + [text]), code


def put(work, a, ctx):
    from . import render
    a.episode = W.episode_name(a.episode)
    done = render.latest(work, a.name)
    if not done:
        raise Bad(f'{a.name} 还没渲好。先 anim render {a.name}，渲好再放。')
    track = a.track or free_track(work, a.episode, a.name, a.at, render.length(work, a.name))
    row = ['add', done, '--at', a.at or 'end']
    if track:
        row += ['--track', track]
    row += ['--why', f'放动画 {a.name}']
    hand = ctx.get('anim_put')
    ep = f'"{a.episode}"' if re.search(r'\s', a.episode) else a.episode   # 带空格的集名在备用命令里加引号
    command = f'cut add {ep} {done} --at {a.at or "end"}' + (f' --track {track}' if track else '')
    if not callable(hand):
        return f'渲好的在 {done}。用这条放进时间线：{command}', 0
    folder = W.folder(work, W.OUT)
    rows = folder / f'.放入_{a.name}.json'
    W.write_text(rows, json.dumps([row], ensure_ascii=False))
    try:
        text, code = hand(a.episode, W.rel_of(work, rows))
    finally:
        try:
            rows.unlink()
        except OSError:
            pass
    if code:
        return f'没放进去：{text}\n也可以自己用：{command}', code
    emit(ctx, 'put', name=a.name, episode=a.episode, file=done)
    return f'{a.name} 放进了 {a.episode}。\n{text}', 0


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
