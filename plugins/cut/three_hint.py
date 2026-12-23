"""搜花字、成片模板时，搜的是三维（3D、三维、立体字）的，先指到 anim 的三维模板：cut 的花字是平面画出来的厚度，不会转、没有光影。

插件之间不互相引用，这里照 plugins/anim/three/__init__.py 的立体标题写一份要点；名字和写法以 anim 3d-标题 为准（测试会核）。只有数据和纯计算。"""
import re

# 明说要三维的：3D（含 3-D、３Ｄ、三D）、三维、C4D、Blender；后面跟着打印、天这类的不算（3D 打印、3days、3dB）
STRONG = re.compile(r'(?<![a-z0-9])3\s*-?\s*d(?![a-z])(?!\s*打印)|三\s*[d维]|3\s*维|c4d|blender')
# 只说了立体、旋转字的：可能要三维，也可能就是平面花字的「立体」样子，只提一句
WEAK = re.compile(r'立体(?!声|环绕|停车|车库|几何)|旋转(?:立体|大)?字|字.{0,4}转(?:进来|入|正)')

NAME, SHORT = '3d-标题', '立体标题'   # anim 的模板名、动画名里用的短名
MOTIONS = (('升起', '从下面升起'), ('转入', '从侧面慢慢转到正面，反光扫过字面'), ('环绕', '镜头绕到正面，字是亮面金属，影子落在背后的墙上'))
KINDS = ('', 'art', 'tpl')   # 花字搜索加了 --kind 入场、转场这些时不提三维


def _plain(words):
    return ' '.join(w or '' for w in words).translate(str.maketrans('０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ',
                                                                     '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz')).lower()


def wanted(words):
    """这次搜的是不是三维：'strong' 明说了，'weak' 只说了立体或旋转字，'' 不是。"""
    text = _plain(words)
    return 'strong' if STRONG.search(text) else 'weak' if WEAK.search(text) else ''


def say(words, episode='集名', kind=''):
    """搜的是三维时回一段话（放在搜索结果最前面），给照抄就能用的两条命令；不是回空串。"""
    level = wanted(words) if kind in KINDS else ''
    if not level:
        return ''
    anim = f'{episode}_{SHORT}'
    how = (f'照抄：anim make {anim} {NAME} --title "片头字" --dur 秒数 --text motion=转入 --like {episode}（建好、渲好），再 anim put {anim} {episode} --at 0（放进第 0 秒，要放别处改 --at）。'
           f'motion 写怎么出场：{"；".join(f"{m}（{look}）" for m, look in MOTIONS)}。字最多 16 个，横竖屏都放得下；颜色、背景、副标题怎么写看 anim {NAME}。'
           '同名的动画已经有了时 anim make 会接着加一场，重做就换个名字。')
    if level == 'weak':
        return f'这里的「立体」是平面画出来的厚度，不会转；要真三维（能转、有光影）的大字用 anim 的 {NAME}。{how}'
    return (f'要真三维（有厚度、能转、有光影）的大字，用 anim 的 {NAME}，不在 cut 的花字里（花字的「立体」是平面画出来的厚度，不会转）。'
            f'{chr(10)}{how}')
