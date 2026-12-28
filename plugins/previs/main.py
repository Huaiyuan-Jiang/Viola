"""previs：白模预演台。成员用几条命令在 白模/场景名.json 里摆布景、放人、架镜头、定运动，出静帧和预演小片；
用户在窗口的三维编辑页里打开同一个文件接着改。格式见 README。"""
import copy
import errno
import json
import os
from pathlib import Path

from . import cmds
from . import geom as g
from . import presets as pr
from . import scene as sc
from .scene import Bad

HELP = '''previs：白模预演台。场景存在 白模/场景名.json，用户在编辑页里也能打开改。距离、角度、谁挡谁都由工具算，不用自己算。
最快的路子：一条命令出整场白模和预演小片，搭场、走位、架镜头、核对、出片一口气做完：
- previs quick 场景名 --where 办公室 --cast 主管,小陈 --sit 主管 --enter 小陈 --shots 4 --timeline
  （--where 布景，--cast 谁，--sit 谁坐着，--enter 谁从门口走进来，--shots 几个镜头；要放进剪辑加 --timeline，交片前看联系表）
不满意再单改：previs set 场景 镜2 rig=特写 / dur=2 / on=小李，再 previs film 场景。想看图才 previs look 场景。
摆东西：
- previs pair 场景 甲 乙 [--sit 沙发#2,单人沙发] [--shot 镜1]   （让两人对视。可指定座位和要改成双人全景的固定镜头）
- previs add 场景 人 甲 [--at x,y | --near 东西 --side 左|右|前|后 | --sit 椅子] [--face 乙|镜头|x,y] [--pose 坐] [--height 1.7]
- previs search 关键词 [--category 分类]   （可搜中文名、别名、分类或英文编号，多词取交集）
- previs add 场景 人物预设名 [自己起的名] [--at x,y | --sit 椅子]   （previs presets 人物 看有哪些）
- previs add 场景 道具名 [自己起的名] [--at x,y | --near 东西 --side 左 | --on 桌子] [--face …]   （previs presets 道具 看有哪些）
- previs add 场景 方块|圆柱|球|圆锥|平面|台阶|斜坡|门洞|圆环|半圆柱 名字 --size 宽,深,高 [--steps 级数] [--opening 宽,高] [--at x,y] [--color 红]；previs add 场景 模型 [名字] --file 白模/模型/x.glb|x.obj [--size …] [--up z]；previs add 场景 灯 名字 --at x,y,z [--look 甲] [--type 太阳|点光|聚光]
- previs walk 场景 甲 --to x,y|东西 [--at 秒|镜2|下一镜] [--dur 秒] [--end 坐]   （走位，姿势自动一步一换）
- previs act 场景 甲 --at 镜2 --turn 乙 --pose 站着说话 --dur 0.3
镜头：
- previs shot 场景 --rig 过肩 --on 乙 --with 甲 [--dur 3] [--move 缓推] [--angle 20] [--lens 50] [--side 另一侧] [--name 镜名] [--at 第几镜]
- previs shot 场景 --coverage 正反打 --on 甲 --with 乙   （一条命令出一组；群像加近景 用 --on 甲,乙,丙）
- previs shot 场景 --from x,y,z --look 甲|x,y,z [--lens 35]   （自己写机位）
改和删：
- previs set 场景 名字 键=值 …   （人：at、near、face 或 turn（直接定朝向：turn=乙、turn=左；turn=30 是面朝镜头再转 30 度；在现在的朝向上再转写 turn+=30）、pose、look（只转头）、sit、height、color、hidden；镜：rig、on、angle 重新架机位，dur、move、lens、from、look、order）
- previs del 场景 名字…；previs undo 场景（退回上一步，最多 20 步）
批量：previs do 场景 "add 人 甲 --at 0,0; add 人 乙 --at 1.2,0 --face 甲; shot --coverage 正反打 --on 甲 --with 乙"（或写进一个文件，一行一条），一条错整批不写。
查看出片任务用 previs status 场景名。
其他：previs list（项目里有哪些场景）；previs presets [布景|道具|人物|姿势|机位|运动|成套|套镜]；previs show 场景（列出全部东西和坐标）；previs show 场景 镜头（每镜几行参数，不用读场景文件）。
坐标：米，Z 朝上，地面 z=0；从正面看左是 -X、右是 +X、离观众近是 -Y、往里是 +Y。每条命令后面跟 help 看它的全部写法，比如 previs shot help。'''

HELP_WORDS = ('-h', '--help', '/?')
USAGE = {
    'quick': None,   # 在 quick.py 里
    'remove': '写法：previs remove 场景 名字 …（东西、人、灯或分镜，比如 镜2）。批量里也写 remove（del 在有的环境里会被当成删文件拦下）。',
    'new': '写法：previs new 场景名 [--preset 布景或成套] [--cast 小王,小李] [--aspect 16:9|9:16|1:1] [--force]。成套有：两人对话、两人对坐、多人围坐、三人站谈、街头走来、舞台演讲（布景加人加一组镜头）；只要布景写 客厅、街道 这类，previs presets 布景 看全部。',
    'add': '写法：previs add 场景 人 名字 [--at x,y | --near 东西 --side 左|右|前|后 | --sit 椅子] [--face 人名|镜头|角度|x,y] [--pose 坐] [--height 1.7]；previs add 场景 道具名 [自己起的名] [--at|--near|--on 桌子]；previs add 场景 方块|圆柱|球|圆锥|平面 名字 --size 宽,深,高；previs add 场景 灯 名字 --at x,y,z [--look 甲] [--type 太阳|点光|聚光]。',
    'shot': '写法：previs shot 场景 --rig 机位 --on 主体 [--with 陪体] [--dur 秒] [--move 运动] [--angle 度] [--lens 毫米] [--side 另一侧] [--handheld 无|呼吸|轻|中|重] [--name 镜名] [--at 第几镜]；默认只有一点呼吸感，要手持感的镜头才写 轻 或 中。跟两人可用 --rig 两人中景 --on 甲,乙 --move 双人跟拍。一组：previs shot 场景 --coverage 正反打 --on 甲 --with 乙；自己写机位：--from x,y,z --look 甲。previs presets 机位、运动、套镜 看有哪些。',
    'act': '写法是 previs act 场景 人名 --at 秒或镜号 [--pose 站着说话] [--turn 对方] [--look 对方] [--dur 0.3]。镜2+0.5 表示开镜后半秒，镜2-0.5 表示收镜前半秒。转身用指定秒数，姿势在结束时切换。',
    'walk': '写法：previs walk 场景 人名 --to x,y|东西 [--at 秒|镜2|下一镜] [--dur 秒|--speed 米每秒] [--pose 走|跑] [--end 站]。跟拍先用 --at 下一镜 排走位，再架镜头。',
    'pair': '写法是 previs pair 场景 甲 乙 [--sit 沙发#2,单人沙发] [--shot 镜1]。让两人对视。座位从 1 开始数，不写编号就选空座。省略 --sit 保留原位。省略 --shot 不改镜头。',
    'set': '写法：previs set 场景 名字 键=值 …。人和东西：at、near、side、face、turn（直接定朝向，同 face；写数字是面朝镜头再往左手边转几度）、turn+=、turn-=（在现在的朝向上再转）、look（人只转头看谁）、rot、pose、sit、height、size、color、hidden、name、关节名；镜：rig、on、with、angle、elev、side（原地重新架机位），dur、move、lens、from、look、roll、order、name、note、handheld。',
    'del': '写法：previs del 场景 名字 …（东西、人、灯或分镜，比如 镜2）。',
    'undo': '写法：previs undo 场景（退回上一步，最多 20 步）。',
    'do': '写法：previs do 场景 "add 人 甲 --at 0,0; shot --coverage 正反打 --on 甲 --with 乙"，或 previs do 场景 单子.txt（一行一条，不写 previs 和场景名）；一条错整批不写。',
    'look': '写法：previs look 场景 [镜2 或 --shot 镜2 [--at 秒]] [--size 1280x720] [--motion] [--style 糙|细|方块]。出每镜静帧和联系表（带站位俯视图），回话说每镜谁在哪、多大、有没有被挡和越轴。',
    'status': '写法是 previs status 场景名。查看这个场景的出片任务是否还在运行以及最近一次的状态。尚未进入插件的队列请查软件后台。',
    'film': '写法：previs film 场景 [镜号] [--size 960x540] [--clean 不烧镜号] [--twos 人物一拍二] [--style 糙|细|方块] [--timeline 或 --update] [--name 文件名]。只看一镜用 previs film 场景 镜2，不动整场剪辑表。要拿去给视频模型当运镜参考就加 --clean --style 方块（画面里没有字，人是色块）；加 --timeline 按镜头放进剪辑。更新已有镜头加 --update，保留剪辑里原有的其他片段。没出完先用 previs status 场景名 查原任务，不要连续重试。',
    'list': '写法：previs list（项目里有哪些白模场景）。',
    'search': '写法是 previs search 关键词 [--category 分类]。可以搜名字、别名和分类。例如 previs search 客厅 沙发 或 previs search 街灯。用 previs add 场景名 路灯 放进场景。',
    'presets': '写法：previs presets [布景|道具|人物|姿势|机位|运动|成套|套镜]。',
    'show': '写法：previs show 场景（列出全部东西、人、镜头和坐标）；用 previs show 场景 动作 [人名] 查看动作，也可分开看人物、布景。previs show 场景 镜2 或 previs show 场景 镜头（只看镜头参数，几行一镜，不用去读场景文件）。',
}
PENDING = '.quick没做完'   # quick 出片被机器忙打断时留在出图文件夹里的记号
SUBS = ('status', 'pair', 'quick', 'search', 'new', 'add', 'shot', 'walk', 'act', 'set', 'remove', 'del', 'undo', 'do', 'look', 'film', 'list', 'presets', 'show')
ALIAS = {'搜索': 'search', '搜': 'search', '删': 'remove', '删掉': 'remove', 'rm': 'remove', 'del': 'remove'}   # 有的运行环境把命令行里的 del 当成删文件拦下，做法里写 remove
FLAGS = ('turn-back', 'hesitate', 'update', 'still', 'clean', 'run', 'force', 'twos', 'no-film', 'motion', 'timeline', 'argue')


PHASES = {'prepare': '正在准备出片', 'render': '正在渲染', 'write': '正在写入视频', 'join': '正在拼接各镜',
          'done': '小片已写出', 'stopped': '已停止', 'failed': '出片失败', 'timeout': '已超时退出',
          'unknown': '未能确认编码器退出，请先核查原任务，暂勿重试'}


def try_lock(handle):
    # 锁第一个字节。进程退出后系统自动释放，文件是否存在不能说明任务还在。
    try:
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            raise
        return False
    return True


def film_status(handle, active):
    # 锁后面的一行只存固定代号和镜号，不存命令、错误原文或项目路径。
    handle.seek(1)
    parts = handle.read(64).decode('ascii', 'ignore').split()
    phase, shot, total, stage = parts if len(parts) == 4 else ('', '', '', '')
    if not (shot.isdecimal() and total.isdecimal() and phase in PHASES):
        phase = ''
    current = phase in ('prepare', 'render', 'write', 'join')
    if active and not current:
        return '本场出片任务正在运行，请等原任务返回。'
    if not active and current:
        return '本场插件任务已退出，未收到完成记录。请先核查后台任务和输出文件。'
    if not phase:
        return '插件没有本场出片记录。请另查软件后台是否在排队。'
    where = f'（第 {shot} 镜，共 {total} 镜）' if shot != '0' else ''
    if active:
        return '本场' + PHASES[phase] + where + '。'
    previous = {'prepare': '准备出片', 'render': '渲染', 'write': '写入视频', 'join': '拼接各镜'}
    if phase in ('failed', 'timeout', 'unknown', 'stopped') and stage in previous:
        where += f'。最后一步是{previous[stage]}'
    return '本场插件任务已退出。上次' + PHASES[phase] + where + '。'


def film_task(sub, rest, ctx):
    name = sc.scene_name(rest[0])
    query = sub == 'status'
    folder = sc.safe_dir(ctx['work'], f'{sc.DIR}/.出片任务', make=not query)
    path = folder / (name + '.lock')
    if sc._is_link(path):
        raise Bad('出片任务文件是链接，不能读写。')
    if query and not path.exists():
        return '插件没有本场出片记录。请另查软件后台是否在排队。'
    flags = os.O_RDWR | getattr(os, 'O_BINARY', 0) | getattr(os, 'O_NOFOLLOW', 0)
    if not query:
        flags |= os.O_CREAT
    with os.fdopen(os.open(path, flags, 0o600), 'r+b', buffering=0) as handle:
        if os.fstat(handle.fileno()).st_nlink != 1:
            raise Bad('出片任务文件有硬链接，不能读写。')
        acquired = try_lock(handle)
        if query:
            return film_status(handle, not acquired)
        emit = ctx.get('emit')
        if not acquired:
            if callable(emit):
                emit('progress', phase='running', shot=0, total=0)
            raise sc.FilmRunning(film_status(handle, True) + '没有重复启动。')
        shot = total = 0
        stage = 'prepare'
        saved = False

        def report(phase, number=0, count=0):
            nonlocal shot, total, stage
            if phase in ('prepare', 'render', 'write', 'join'):
                stage = phase
            shot, total = number, count
            handle.seek(1)
            handle.write(f'{phase} {shot} {total} {stage}'.ljust(64).encode('ascii'))
            if callable(emit):
                emit('progress', phase='failed' if phase in ('timeout', 'unknown') else phase, shot=number, total=count)

        def event(kind, **data):
            nonlocal saved
            if kind == 'made' and str(data.get('file')).lower().endswith('.mp4'):
                saved = True
            if callable(emit):
                emit(kind, **data)

        report('prepare')
        try:
            result = dispatch(sub, rest, dict(ctx, emit=event, film_progress=report))
        except BaseException as exc:
            phase = 'failed'
            if saved:
                phase = 'done'  # 小片已落盘，后续导入剪辑可能被拒绝。
            elif isinstance(exc, sc.FilmStopped):
                phase = 'stopped'
            elif isinstance(exc, sc.FilmTimeout):
                phase = 'timeout'
            elif isinstance(exc, sc.EncoderUnconfirmed):
                phase = 'unknown'
            report(phase, shot, total)
            raise
        report('done', shot, total)
        return result


def run(args, ctx):
    args = list(args or [])
    if not args or args[0] in ('help', '-h', '--help', '帮助'):
        return HELP, 0
    sub, rest = ALIAS.get(args[0], args[0]), args[1:]
    if sub not in SUBS:
        return f'previs 没有 {sub} 这条命令。\n{HELP}', 1
    if any(x in HELP_WORDS for x in rest) or rest[:1] in (['help'], ['帮助'], ['用法'], ['?'], ['？']):   # 「previs new -h」「previs walk help」是在看写法，不是场景名
        if sub == 'quick':
            from .quick import USAGE as QUICK_USAGE
            return QUICK_USAGE, 0
        return USAGE[sub], 0
    try:
        if sub == 'status' and len(rest) != 1:
            raise Bad(USAGE['status'])
        if rest and (sub in ('film', 'status') or sub == 'quick' and not cmds.parse(rest[1:], FLAGS)[1].get('no-film')):
            return film_task(sub, rest, ctx), 0
        return dispatch(sub, rest, ctx), 0
    except Bad as e:
        code = getattr(e, 'editor_code', e.code) if ctx.get('seat') == 'user' else e.code
        if ctx.get('seat') != 'user' and isinstance(e, (sc.FilmTimeout, sc.EncodingFailed)):
            return (f'{e}\n只说明本次能核实的情况。若只知道失败或超时，就说原因还不清楚。'
                    '不要让用户停别的程序，也不要承诺重试会成功。长时间重试前先说明条件有何变化，让用户选择是否继续。'), code
        return str(e), code
    except OSError as e:
        return f'白模文件读写失败。{e.strerror or e}。请检查项目的可用空间和读写权限。', 73 if ctx.get('seat') == 'user' else 1


def who(ctx):
    return str(ctx.get('seat') or 'owner')


def history_dir(ctx, name):
    base = str(ctx.get('scratch') or '.creator/scratch').replace('\\', '/').strip('/')
    return sc.safe_dir(ctx['work'], f'{base}/previs/{name}')


def keep_history(ctx, name):
    """存之前把磁盘上的那一份留进草稿区，undo 用。最多 20 份。"""
    p = sc.scene_path(ctx['work'], name)
    if not p.is_file():
        return
    folder = history_dir(ctx, name)
    olds = sorted(folder.glob('*.json'), key=lambda x: int(x.stem) if x.stem.isdigit() else 0)
    n = int(olds[-1].stem) + 1 if olds and olds[-1].stem.isdigit() else 1
    new = folder / f'{n}.json'
    f = new.open('xb')
    try:
        with f:
            f.write(p.read_bytes())
    except OSError:
        new.unlink(missing_ok=True)
        raise
    return new


def prune_history(ctx, name):
    folder = history_dir(ctx, name)
    olds = sorted((p for p in folder.glob('*.json') if p.stem.isdigit()), key=lambda p: int(p.stem))
    for old in olds[:max(0, len(olds) - 20)]:
        try:
            old.unlink()
        except OSError:
            pass


def commit(ctx, name, doc):
    with sc.editing(ctx['work'], name):
        sc.save_locked(ctx['work'], name, doc, who(ctx), lambda: keep_history(ctx, name))
        try:
            prune_history(ctx, name)
        except OSError:
            pass
    if callable(ctx.get('emit')):
        ctx['emit']('scene', scene=f'{sc.DIR}/{name}.json', rev=doc['rev'])


def dispatch(sub, rest, ctx):
    work = ctx['work']
    if sub == 'list':
        have = sc.list_scenes(work)
        return ('项目里的白模：' + '、'.join(have) + '。') if have else '项目里还没有白模。previs new 场景名 --preset 两人对话 建一个。'
    if sub == 'presets' and len(rest) <= 1:
        if not rest:
            return pr.listing() + '\n加类别看每一样是什么：previs presets 道具。'
        if rest[0] in pr.KINDS or rest[0] in pr.KINDS.values() or not pr.search(rest[0]):
            return pr.listing(rest[0])
    if sub in ('search', 'presets'):
        if rest and rest[0] in ('search', '搜', '搜索'):
            rest = rest[1:]
        terms, filters = cmds.parse(rest)
        category = filters.pop('category', None)
        query = filters.pop('search', None)
        if filters:
            raise Bad(USAGE['search'])
        group = {'道具': 'props', '物件': 'props', '人物': 'actors', 'props': 'props', 'actors': 'actors'}
        kind = group.get(terms[0]) if terms and sub == 'presets' else None
        if kind:
            terms = terms[1:]
        if query:
            terms.append(query)
        if not (terms or category or kind):
            return USAGE['search']
        return pr.search_text(' '.join(terms), kind, category)
    if not rest:
        raise Bad(f'previs {sub} 后面先写场景名。现有的：{"、".join(sc.list_scenes(work)) or "还没有"}。')
    name = sc.scene_name(rest[0])
    pos, opts = cmds.parse(rest[1:], FLAGS)
    if sub == 'new':
        return new(ctx, name, opts)
    if sub == 'quick':
        from . import out
        from . import quick as qk

        def save(doc):
            commit(ctx, name, doc)
        film_opts = {k: opts[k] for k in ('size', 'clean', 'twos', 'style', 'timeline') if opts.get(k)}
        def sheet(doc):
            out.look(ctx, doc, name, dict(opts, size='640x360', motion=True), checked=True)
            return f'{sc.OUT}/{name}/联系表.png'

        def film(doc):
            mark = out.out_dir(ctx, name) / PENDING
            if sc._is_link(mark):
                raise Bad('出片记号是链接，不能写入。')
            try:
                made = out.film(ctx, doc, name, film_opts, quick=True)
            except Bad:   # 机器忙没出成：记一笔，下回 previs film 把联系表、静帧和进时间线的表一起补上
                mark.write_text(json.dumps(film_opts), encoding='utf-8')
                raise
            if mark.is_file():
                mark.unlink()
            return made
        if pos:
            raise Bad(f'多出的参数有{"、".join(pos)}。--timeline 不用另写集名。')
        style = out.style_of(opts)
        out.size_of({}, opts.get('size'), 960)
        return qk.quick(ctx, name, opts, save, film, lambda d: out.review(d, style=style), None if opts.get('no-film') else sheet)
    if sub == 'undo':
        return undo(ctx, name)
    doc = sc.load(work, name)
    if sub == 'look':
        from . import out
        if pos:
            if len(pos) != 1 or opts.get('shot'):
                raise Bad('一次只看一镜，请写 previs look 场景 镜2 --motion。')
            opts['shot'] = pos[0]
        return out.look(ctx, doc, name, opts)
    if sub == 'film':
        from . import out
        mark = out.out_dir(ctx, name) / PENDING
        if pos:
            if len(pos) != 1 or 'shot' in opts or 'shots' in opts:
                raise Bad('一次只试一镜，请写 previs film 场景 镜2。')
            opts['shot'] = pos[0]
        if not mark.is_file() or 'shot' in opts or 'shots' in opts:
            return out.film(ctx, doc, name, opts)
        # 旧版本的中断记号是纯文字。新版本保留画幅和画法，不能靠记号授权改剪辑。
        if not sc._is_link(mark) and mark.stat().st_size < 1024:
            try:
                saved = json.loads(mark.read_bytes())
            except (ValueError, UnicodeError):
                saved = {}
            if isinstance(saved, dict):
                for k in ('size', 'clean', 'twos', 'style'):
                    if isinstance(saved.get(k), (str, bool)):
                        opts.setdefault(k, saved[k])
        # 从编辑页续做时保留编辑页识别的预演文件名。
        made = out.film(ctx, doc, name, opts, quick=ctx.get('seat') != 'user')
        mark.unlink()
        try:
            out.look(ctx, doc, name, dict(opts, size='640x360', motion=True))
            sheet = f'联系表和每镜静帧也补上了，交片前请看联系表：{sc.OUT}/{name}/联系表.png。'
        except Bad:
            sheet = ''
        return f'这次把 quick 上回没做完的补齐了。{sheet}\n{made}'
    if sub == 'show':
        if pos and pos[0] in ('人物', '动作', '布景'):
            if pos[0] == '布景':
                return show(dict(doc, objects=[o for o in doc['objects'] if o['kind'] != 'person'], shots=[]), name)
            return show_people(doc, pos[0] == '动作', pos[1:])
        if pos:
            return show_shots(doc, name, pos)
        return show(doc, name)
    if sub == 'do':
        return batch(ctx, doc, name, pos, opts)
    msg = apply(doc, sub, pos, opts)
    commit(ctx, name, doc)
    return f'{msg}。\n{cmds.summary(doc)}{tip(sub, name)}'


def apply(doc, sub, pos, opts):
    if sub == 'add':
        return cmds.add(doc, pos, opts)
    if sub == 'shot':
        return shot(doc, pos, opts)
    if sub == 'act':
        return cmds.act(doc, pos, opts)
    if sub == 'walk':
        return cmds.walk(doc, pos, opts)
    if sub == 'pair':
        return cmds.pair(doc, pos, opts)
    if sub == 'set':
        return cmds.set_(doc, pos, opts)
    if ALIAS.get(sub, sub) == 'remove':
        return cmds.delete(doc, pos)
    raise Bad(f'{sub} 不能放进批量里。批量里能写 add、shot、walk、act、pair、set、remove。')


def shot(doc, pos, opts):
    at = None
    if opts.get('at'):
        at = int(cmds.num(opts['at'], '--at', 1, len(doc['shots']) + 1)) - 1
    if opts.get('coverage'):
        cast = [x.strip() for x in str(opts.get('on') or '').replace('，', ',').replace('、', ',').split(',') if x.strip()]
        if opts.get('with'):
            cast += [x.strip() for x in str(opts['with']).replace('，', ',').split(',') if x.strip()]
        if not cast:
            cast = [o['name'] for o in doc['objects'] if o.get('kind') == 'person']
        extra = {k: opts[k] for k in ('side', 'lens') if opts.get(k)}
        made = cmds.coverage(doc, opts['coverage'], cast, extra)
        notes = [f'{s["name"]}{s.pop("_note")}' for s in doc['shots'] if s.get('_note')]
        return f'套了「{opts["coverage"]}」，加了 {len(made)} 镜：{"、".join(made)}' + (f'（{"；".join(notes)}）' if notes else '')
    rig = opts.get('rig') or ('过肩' if opts.get('over') else '中景')
    if opts.get('over'):
        opts['with'] = opts['over']
    s = cmds.make_shot(doc, rig, opts.get('on'), opts.get('with'), opts, at)
    cam = next(c for c in doc['cameras'] if c['id'] == s['camera'])
    idx = doc['shots'].index(s) + 1
    note = s.pop('_note', '')
    return (f'第 {idx} 镜「{s["name"]}」：{cam["name"]} 在 {cmds.fmt(cam["pos"])}，看向 {cmds.fmt(cam["look_at"])}，{cam["lens"]:g}mm，{s["duration"]:g} 秒'
            + (f'，{s["move"]}' if s.get('move') else '') + (f'（{note}）' if note else ''))


def tip(sub, name):
    if sub in ('add', 'walk', 'set', 'del'):
        return f'\n下一步：previs shot {name} --rig 中景 --on 人名 架镜头，或 previs look {name} 看一眼。'
    if sub == 'shot':
        return f'\n下一步：previs look {name} 看每镜拍到什么、有没有挡住和越轴；没问题就 previs film {name}。'
    return ''


def new(ctx, name, opts):
    p = sc.scene_path(ctx['work'], name)
    existing = p.is_file()
    if existing and not opts.get('force'):
        raise Bad(f'白模/{name}.json 已经有了，不盖。接着改用 add、shot、set；真要重来加 --force（旧的留在草稿区，undo 能找回）。')
    doc = sc.blank(name)
    if opts.get('aspect'):
        if opts['aspect'] not in sc.ASPECTS:
            raise Bad(f'--aspect 写 {"、".join(sc.ASPECTS)} 之一。')
        doc['aspect'] = opts['aspect']
    if opts.get('fps'):
        doc['fps'] = int(cmds.num(opts['fps'], '--fps', 1, 60))
    msg, cast = ('空场景（只有地面）。', None)
    if opts.get('preset'):
        names = [x.strip() for x in str(opts.get('cast') or '').replace('，', ',').replace('、', ',').split(',') if x.strip()]
        msg, cast = cmds.new_scene(doc, opts['preset'], names)
    if existing:
        doc['_rev_read'] = doc['rev'] = sc.rev_of(sc.read_scene(p))
    commit(ctx, name, doc)
    nxt = (f'下一步：previs look {name} 看联系表；改站位 previs set {name} {cast[0]} near=东西 side=左；出片 previs film {name}。' if cast else
           f'下一步：previs add {name} 人 甲 --at 0,0 放人，previs add {name} 椅子 --near 桌子 --side 左 放道具；放好人再 previs shot {name} --coverage 正反打 --on 甲 --with 乙。')
    if not cast:   # 手搭刚开头：两三个人说话的常见戏 quick 一条就出完，提醒一句，省得一条条搭十几分钟
        where = ''
        if opts.get('preset'):
            try:
                where = f' --where {pr.find("scenes", opts["preset"])["name"]}'
            except Bad:
                where = ''
        nxt += (f'\n这一场要是两三个人说话（对话、进门找人、围坐、车里），quick 能直接出：previs quick 另一个场景名{where} --cast 甲,乙'
                '（坐着的加 --sit，进门的加 --enter），一条命令摆人、架镜头、核对、出片。')
    return f'建好了 白模/{name}.json：{msg}\n{cmds.summary(doc)}\n{nxt}'


def undo(ctx, name):
    with sc.editing(ctx['work'], name):
        return undo_locked(ctx, name)


def undo_locked(ctx, name):
    folder = history_dir(ctx, name)
    olds = sorted(folder.glob('*.json'), key=lambda x: int(x.stem) if x.stem.isdigit() else 0)
    if not olds:
        raise Bad('没有能退回的上一步了（只记最近 20 步）。')
    doc = sc.load(ctx['work'], name)
    try:
        back = sc.tame(sc.read_scene(olds[-1]))
    except Bad as e:
        raise Bad(f'草稿区里上一步的文件无法恢复。{e}') from e
    rev = doc.get('rev', 0)
    back['_rev_read'] = doc['_rev_read']
    back['rev'] = rev
    sc.save_locked(ctx['work'], name, back, who(ctx))
    olds[-1].unlink()
    return f'退回了上一步。{cmds.summary(back)}'


def batch(ctx, doc, name, pos, opts):
    if not pos:
        raise Bad('previs do 场景 后面写命令（用分号隔开），或者一个文件（一行一条）。')
    text = ' '.join(pos)
    if len(pos) == 1 and '\n' not in pos[0] and ';' not in pos[0] and '；' not in pos[0] and ' ' not in pos[0].strip():
        f = sc.inside(ctx['work'], pos[0], '命令文件')
        if f.stat().st_size > 256 * 1024:
            raise Bad('命令文件超过 256 KB，不像是一张命令单子。一次最多 300 条，分几批做。')
        try:
            text = f.read_bytes().decode('utf-8-sig')
        except UnicodeDecodeError:
            raise Bad('命令文件不是 UTF-8 的文字，存成 UTF-8 再试。')
    lines = cmds.lines_of(text)
    if not lines:
        raise Bad('里面一条命令都没有。')
    if len(lines) > 300:
        raise Bad('一次最多 300 条。分几批做。')
    work = copy.deepcopy(doc)
    done, pending = [], []
    for n, line in enumerate(lines, 1):
        parts = cmds.split_line(line)
        if not parts:
            continue
        sub = parts[0]
        if parts[1:2] == [name]:
            parts = [sub] + parts[2:]
        try:
            p2, o2 = cmds.parse(parts[1:], FLAGS)
            if sub == 'add' and p2[:1] == ['人'] and len(p2) > 1 and o2.get('face'):
                target = o2['face']
                if target not in cmds.FACE_WORDS and not any(x['name'] == target for x in work['objects']):
                    if any(cmds.split_line(l)[:3] == ['add', '人', target] for l in lines[n:]):
                        pending.append((p2[1], o2.pop('face')))
            done.append(f'{n}. {apply(work, sub, p2, o2)}')
            for who, target in pending[:]:
                if any(x['name'] == target for x in work['objects']):
                    cmds.set_(work, [who], {'face': target})
                    pending.remove((who, target))
        except Bad as e:
            raise Bad(f'第 {n} 条「{line}」没做成：{e}\n整批都没写进去（前面 {n - 1} 条也没写）。改好这一条再整批敲一遍。')
    if pending:
        raise Bad('批量里有人要面向尚未建好的人，整批没写。')
    work['_rev_read'] = doc['_rev_read']
    commit(ctx, name, work)
    return '\n'.join(done) + f'\n{cmds.summary(work)}\n下一步：previs look {name}。'


def show_people(doc, actions, names):
    people = ([sc.find(doc, name, ('person',)) for name in names] if names else
              [o for o in doc['objects'] if o['kind'] == 'person'])
    rows = []
    for o in people:
        st = sc.state_at(o, 0)
        rows.append(f'{o["name"]}在 {cmds.fmt(st["pos"])}，朝向 {st["rot"][2]:g} 度，起始姿势是「{pr.pose_label(st["pose"])}」。')
        if actions:
            if not o.get('keys'):
                rows.append('全程保持原姿势。')
            for k in o.get('keys', []):
                joints = k.get('joints') or {}
                head = joints.get('head', (0, 0, 0))
                pose = pr.pose_label(k.get('pose', '保持姿势'))
                if pose == '跑' and 'thigh_l' in joints and 'thigh_r' in joints:
                    left, right = (g.angles(joints['thigh_' + side])[0] for side in 'lr')
                    pose += f'（左大腿 {left:g} 度，右大腿 {right:g} 度）'
                rows.append(f'第 {k["t"]:g} 秒，{pose}，位置 {cmds.fmt(k.get("pos", st["pos"]))}，头部角度 {cmds.fmt(head)}。')
    return '\n'.join(rows) or '场景里没有人物。'


def show_shots(doc, name, which):
    """镜头的参数，几行一镜：previs show 场景 镜2，或者 previs show 场景 镜头（全部镜头）。成员不用去读场景文件。"""
    from . import framing as fr
    starts, total = sc.shot_starts(doc)
    shots = doc['shots']
    if which[0] in ('镜头', '全部', 'shots', '分镜', '所有镜头'):
        picked = list(range(len(shots)))
    else:
        picked = []
        for w in which:
            s_ = cmds.find_shot(doc, w)
            picked.append(shots.index(s_))
    if not shots:
        return '还没有分镜。'
    cams = {c['id']: c for c in doc['cameras']}
    rows = []
    for n in picked:
        s_ = shots[n]
        c = cams.get(s_.get('camera'), {})
        f = s_.get('framing') or {}
        how = (f'按「{f.get("rig")}」拍{"、".join(f.get("on") or [])}' + (f'（陪体{"、".join(f["with"])}）' if f.get('with') else '')
               + ''.join(f'，{k}={f[k]:g}' for k in ('angle', 'elev') if isinstance(f.get(k), (int, float)))) if f else '机位是手写的'
        look = c.get('look_at')
        rows.append(f'镜{n + 1}「{s_.get("name")}」{sc.dur(s_):g} 秒（整场 {starts[n]:g}～{starts[n] + sc.dur(s_):g}），{how}；'
                    f'{c.get("name", "")} 在 {cmds.fmt(c.get("pos") or [])}，看向 {cmds.fmt(look) if look is not None else "（用 rot 定朝向）"}，{float(c.get("lens") or 35):g}mm'
                    + (f'，{s_["move"]}（{len(s_.get("keys") or [])} 个关键帧）' if s_.get('move') else '，固定') + f'，手持 {s_.get("handheld") or "none"}。')
        try:
            text, order, _ = fr.inspect(doc, s_, starts[n], sc.dur(s_) / 2, sc.aspect(doc))
            rows.append(f'  画面中间那一刻：{text}')
            if not f and not s_.get('keys') and len(order) < 2:
                people = list(fr.people_at(doc, starts[n]))
                if len(people) == 2:
                    rows.append(f'  如果两人都要入画，可以用 previs set "{name}" 镜{n + 1} rig=全景 "on={",".join(people)}"。')
        except Bad as e:
            rows.append(f'  {e}')
    from .out import review
    rows.extend(review(doc, picked))
    rows.append(f'改一镜：previs set {name} 镜N rig=… / on=… / angle=… / elev=… / dur=… / move=…。不用打开 白模/{name}.json。')
    return '\n'.join(rows)


def show(doc, name):
    rows = [f'白模「{name}」（第 {doc.get("rev", 0)} 次存，{doc.get("aspect", "16:9")}，{doc.get("fps", 24)} 帧）']
    for o in doc['objects']:
        if o.get('parent'):
            continue
        k = o.get('kind')
        extra = ''
        if k == 'person':
            extra = f'，{pr.pose_label(o.get("pose"))}，身高 {o.get("height", 1.75)}' + (f'，有 {len(o["keys"])} 个走位关键帧' if o.get('keys') else '')
        elif k == 'group':
            lo, hi = cmds.world_box(doc, o)
            extra = f'，{o.get("preset") or "组"}，外框从 {cmds.fmt(lo)} 到 {cmds.fmt(hi)}'
            if o.get('seats'):
                extra += f'，有 {len(o["seats"])} 个座位，按 {o["name"]}#1 这样的写法选座'
        elif k == 'light':
            extra = f'，{(o.get("light") or {}).get("type")}'
        else:
            extra = f'，尺寸 {cmds.fmt(o.get("size") or [])}'
        rows.append(f'- {o["name"]}（{k}）在 {cmds.fmt(o.get("pos") or [0, 0, 0])}，朝向 {float((o.get("rot") or [0, 0, 0])[2]):g} 度{extra}' + ('，藏着' if o.get('hidden') else ''))
    starts, total = sc.shot_starts(doc)
    cams = {c['id']: c for c in doc['cameras']}
    for n, s in enumerate(doc['shots']):
        c = cams.get(s.get('camera'), {})
        rows.append(f'镜{n + 1}「{s["name"]}」{sc.dur(s):g} 秒（整场 {starts[n]:g} 起），{c.get("name")} {cmds.fmt(c.get("pos") or [])} {float(c.get("lens") or 35):g}mm'
                    + (f'，{s.get("move")}' if s.get('move') else ''))
    rows.append(f'共 {total:g} 秒。只看镜头参数：previs show {name} 镜头。')
    return '\n'.join(rows)
