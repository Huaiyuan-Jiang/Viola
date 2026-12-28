"""小薇自己的样式预设库：文字入场、出场、循环动画，花字，画面和贴纸的入场、出场、循环动画。
每一种都展开成时间线文件里已有的属性（关键帧、渐显渐隐、文字样式），所以剪辑页里还能逐项改，预览和导出算的是同一份。
每一种带一段写给 AI 看的说明和几个机器能读的标签，cut style 量了画面以后按标签挑，回话里说为什么。
这里只有数据和纯计算，不读文件、不碰时间线锁；命令在 looks_cmd.py。"""
from copy import deepcopy
from math import ceil, isfinite

USAGE = ('cut style list [text-in|text-out|text-loop|art|clip-in|clip-out|clip-loop|transition|all]（看全部预设和适用说明）；'
         'cut style 集名 pick 片段编号 [--mood 综艺|正式|温柔|科技|紧张|复古]（量这一段底下的画面，按画面挑花字和进出场，只说不改）；'
         'cut style 集名 auto 片段编号 [更多编号 …] [--mood …]（量完直接套上挑中的）；'
         'cut style 集名 预设名 [更多预设名 …] 片段编号 [更多编号 …] [--len 秒] [--replace] [--why 为什么]（套指定的，入场、循环、出场、花字可以一起写）；'
         'cut style search 关键词 [更多关键词 …] [--kind 类]（按用途、样子、分组搜预设和转场，比如 cut style search 价格、cut style search 科技 标题 --kind tpl）；'
         'cut style fav add|remove|list 名字（收藏常用的转场、动画、花字、模板、特效，和 cut fav 是同一份、换项目还在；搜索和列表里排最前面带 ★）；'
         'cut style 集名 pack [--mood 调子] [--why 为什么]（一条命令按画面和字给整集包装：标题套模板、字幕统一花字、贴纸加进出场，没有贴纸会按调子补一个表情贴纸）')
EXAMPLE = 'cut style 第1集 art-candy in-pop out-fade c_ab12'

KINDS = {'text-in': '文字入场', 'text-out': '文字出场', 'text-loop': '文字循环', 'art': '花字', 'key': '关键词高亮（要加 --words 词1,词2）', 'tpl': '文字模板（第一个片段当主字，第二个当副字）',
         'clip-in': '画面和贴纸入场', 'clip-out': '画面和贴纸出场', 'clip-loop': '画面和贴纸循环'}
BASE = dict(x=0.0, y=0.0, scale=1.0, rotation=0.0, opacity=1.0)
RANGE = dict(x=(-50, 50), y=(-50, 50), scale=(0.01, 20), rotation=(-36000, 36000), opacity=(0, 1),
             **{'mask.x': (0, 1), 'mask.y': (0, 1), 'mask.w': (0.01, 1), 'mask.h': (0.01, 1), 'mask.feather': (0, 1)})
FULL_MASK = dict(shape='rect', x=0.5, y=0.5, w=1, h=1, feather=0)   # 擦入擦出用的蒙版：整幅都留着，动画只动它的关键帧
EPS = 1e-6
MAX_KEYS = 240   # 一条属性上循环动画最多打这么多颗关键帧，再多剪辑页拖起来就卡了


class Conflict(ValueError):
    """这一段已经有同一时间段的关键帧，要用户明确同意才覆盖。"""


class NoRoom(ValueError):
    """扣掉入场和出场，中间放不下循环。和入场、出场一起套时只是不加循环；单独套循环时照样拒绝。"""


GAP = 0.06   # 入场最后一颗关键帧和出场第一颗之间至少留这么长，两边不挤在同一刻


# ---------- 动画：每个点是 (占这段动画的几成, 相对值, 到下一点的曲线) ----------
# 相对值：x、y 是加在原位置上的偏移（单位同时间线，1 是半个画布），scale 是乘在原大小上的倍数，rotation 是加的度数，opacity 是乘的倍数。
# 文字和画面共用一套，画面滑出画布时偏移按画面大小另算（slide）。

def slide(kind, s):
    """滑进滑出要走多远：文字挪小半个画布就够看出方向；画面和贴纸要整个出画布。"""
    return 0.34 if kind == 'text' else 1.0 + s + 0.05


ENTER = {
    'in-fade': dict(label='渐显', len=0.4, alpha=1.0, energy=1, props={},
                    desc='只是慢慢显出来，最安静。口播字幕、正式片、情绪片都不会出错；深浅底都能用；0.3 到 0.6 秒。'),
    'in-rise': dict(label='上浮', len=0.45, alpha=0.6, energy=1, props=dict(y=[(0, -0.07, 'out'), (1, 0, '')]),
                    desc='从下面轻轻浮上来。口播字幕、知识讲解、vlog 旁白最常用，不抢画面；0.3 到 0.5 秒。'),
    'in-drop': dict(label='落下', len=0.45, alpha=0.5, energy=2, props=dict(y=[(0, 0.12, 'out'), (1, 0, '')]),
                    desc='从上面落到位置上。标题、章节名、地点名；比上浮有分量；0.4 到 0.6 秒。'),
    'in-left': dict(label='从左滑入', len=0.45, alpha=0.4, energy=2, props=dict(x=[(0, -1, 'out'), (1, 0, '')]), dist=True,
                    desc='从左边滑进来，带方向感。人名条、地点、列表一条条出来、时间线往后推进；画面左边是空的时候最合适；0.3 到 0.5 秒。'),
    'in-right': dict(label='从右滑入', len=0.45, alpha=0.4, energy=2, props=dict(x=[(0, 1, 'out'), (1, 0, '')]), dist=True,
                     desc='从右边滑进来。和从左滑入配对用（问答、对比的另一方）；画面右边是空的时候最合适；0.3 到 0.5 秒。'),
    'in-pop': dict(label='弹出', len=0.35, alpha=0.3, energy=3,
                   props=dict(scale=[(0, 0.55, 'out'), (0.62, 1.1, 'in_out'), (1, 1, '')]),
                   desc='从小弹到稍大再回来，活泼。综艺字、重点词、贴纸、弹幕式吐槽；短句最好；0.25 到 0.4 秒。正式片别用。'),
    'in-slam': dict(label='砸下', len=0.3, alpha=0.25, energy=4,
                    props=dict(scale=[(0, 2.2, 'in'), (0.75, 0.94, 'out'), (1, 1, '')]),
                    desc='从很大一下砸到位置上，冲击感最强。爆点、反转、数字、「绝了」这类一两个字的大字；配重音或鼓点；0.2 到 0.35 秒。长句不要用。'),
    'in-zoom': dict(label='放大显现', len=0.6, alpha=0.8, energy=1,
                    props=dict(scale=[(0, 0.82, 'out'), (1, 1, '')]),
                    desc='从略小慢慢放大到位，沉稳。片名、章节卡、电影感标题、温柔的情绪句；0.5 到 0.8 秒。'),
    'in-spin': dict(label='旋入', len=0.5, alpha=0.4, energy=3,
                    props=dict(rotation=[(0, -90, 'out'), (1, 0, '')], scale=[(0, 0.4, 'out'), (1, 1, '')]),
                    desc='转着放大进来。游戏、搞笑、贴纸、表情类的短字；0.4 到 0.6 秒。正式片别用。'),
    'in-swing': dict(label='摆入', len=0.6, alpha=0.3, energy=2,
                     props=dict(rotation=[(0, -14, 'out'), (0.45, 6, 'in_out'), (0.75, -2, 'in_out'), (1, 0, '')]),
                     desc='像挂牌一样摆两下停住。招牌、标签、店名、美食和探店的字；0.5 到 0.7 秒。'),
    'in-bounce': dict(label='弹跳落地', len=0.7, alpha=0.2, energy=3,
                      props=dict(y=[(0, 0.2, 'in'), (0.45, 0, 'out'), (0.65, 0.05, 'in'), (0.82, 0, 'out'), (0.92, 0.012, 'in'), (1, 0, '')]),
                      desc='掉下来弹两下，俏皮。萌宠、儿童、美食、好物推荐的短字；0.6 到 0.8 秒。'),
    'in-elastic': dict(label='果冻', len=0.6, alpha=0.2, energy=3,
                       props=dict(scale=[(0, 0.2, 'out'), (0.4, 1.2, 'in_out'), (0.65, 0.92, 'in_out'), (0.85, 1.04, 'in_out'), (1, 1, '')]),
                       desc='像果冻一样晃着长出来。可爱风、表情、贴纸、甜品；0.5 到 0.7 秒。'),
    'in-shake': dict(label='抖入', len=0.4, alpha=0.15, energy=4,
                     props=dict(x=[(0, -0.03, ''), (0.2, 0.025, ''), (0.4, -0.018, ''), (0.6, 0.012, ''), (0.8, -0.005, ''), (1, 0, '')]),
                     desc='一出来就抖，紧张、惊讶、警告。「注意」「不要」「出事了」这类；配撞击声；0.3 到 0.45 秒。'),
    'in-tilt': dict(label='斜着升起', len=0.5, alpha=0.5, energy=2,
                    props=dict(y=[(0, -0.06, 'out'), (1, 0, '')], rotation=[(0, 8, 'out'), (1, 0, '')]),
                    desc='带一点倾斜升上来，比上浮轻快。vlog、旅行、日常记录的标题和小标签；0.4 到 0.6 秒。'),
}

ENTER['in-settle'] = dict(label='放大回落', len=0.6, alpha=0.25, energy=2, props=dict(scale=[(0, 1.3, 'out'), (1, 1, '')]),
                         desc='从放大的样子慢慢退回原位。整屏画面也不会露黑边，开场、换场景、揭晓；文字用起来像镜头对焦；0.5 到 0.8 秒。')

EXIT = {
    'out-fade': dict(label='渐隐', len=0.4, alpha=1.0, energy=1, props={},
                     desc='慢慢消失，最安静，和任何入场都搭；深浅底都行；0.3 到 0.6 秒。'),
    'out-sink': dict(label='下沉', len=0.4, alpha=0.7, energy=1, props=dict(y=[(0, 0, 'in'), (1, -0.07, '')]),
                     desc='往下沉着消失，和上浮入场配对。字幕、旁白；0.3 到 0.5 秒。'),
    'out-float': dict(label='飘走', len=0.5, alpha=0.8, energy=1, props=dict(y=[(0, 0, 'in'), (1, 0.1, '')]),
                      desc='往上飘走，轻、像结束一个想法。温柔句、vlog 结尾；0.4 到 0.6 秒。'),
    'out-left': dict(label='向左滑出', len=0.4, alpha=0.5, energy=2, props=dict(x=[(0, 0, 'in'), (1, -1, '')]), dist=True,
                     desc='向左滑走，像翻到下一页。列表、步骤、人名条退场；0.3 到 0.45 秒。'),
    'out-right': dict(label='向右滑出', len=0.4, alpha=0.5, energy=2, props=dict(x=[(0, 0, 'in'), (1, 1, '')]), dist=True,
                      desc='向右滑走。和从右滑入或向左滑出配对；0.3 到 0.45 秒。'),
    'out-shrink': dict(label='缩小消失', len=0.3, alpha=0.6, energy=3, props=dict(scale=[(0, 1, 'in_out'), (0.3, 1.08, 'in'), (1, 0.2, '')]),
                       desc='先鼓一下再缩没，和弹出入场配对。综艺字、贴纸；0.25 到 0.35 秒。'),
    'out-zoom': dict(label='放大淡出', len=0.45, alpha=1.0, energy=2, props=dict(scale=[(0, 1, 'in'), (1, 1.35, '')]),
                     desc='一边放大一边变透明，像冲向镜头散开。标题收尾、转到下一段之前；0.35 到 0.5 秒。'),
    'out-spin': dict(label='旋出', len=0.45, alpha=0.6, energy=3,
                     props=dict(rotation=[(0, 0, 'in'), (1, 90, '')], scale=[(0, 1, 'in'), (1, 0.4, '')]),
                     desc='转着缩没，和旋入配对。搞笑、游戏、贴纸；0.35 到 0.5 秒。'),
    'out-drop': dict(label='掉落', len=0.45, alpha=0.5, energy=3, props=dict(y=[(0, 0, 'in'), (1, -0.25, '')], rotation=[(0, 0, 'in'), (1, -10, '')]),
                     desc='像被碰掉一样往下掉，带点歪。吐槽、失败、「没了」这类；0.35 到 0.5 秒。'),
    'out-blink': dict(label='闪没', len=0.35, alpha=0.0, energy=3,
                      props=dict(opacity=[(0, 1, ''), (0.25, 0.15, ''), (0.45, 1, ''), (0.7, 0.1, ''), (0.85, 0.6, ''), (1, 0, '')]),
                      desc='闪两下没了，像信号断掉。科技、游戏、悬疑；0.3 到 0.4 秒。'),
}

LOOP = {
    'loop-pulse': dict(label='呼吸', period=1.4, energy=1, props=dict(scale=[(0, 1, 'in_out'), (0.5, 1.06, 'in_out'), (1, 1, '')]),
                       desc='轻轻放大缩小，像呼吸。让一直挂在画面上的标题、按钮字、提示别显得死；任何底都行；片段 2 秒以上。'),
    'loop-float': dict(label='漂浮', period=2.4, energy=1, props=dict(y=[(0, 0, 'in_out'), (0.5, 0.025, 'in_out'), (1, 0, '')]),
                       desc='慢慢上下漂。梦幻、温柔、vlog、贴纸常驻；片段 2 秒以上。'),
    'loop-sway': dict(label='摇摆', period=1.6, energy=2, props=dict(rotation=[(0, 0, 'in_out'), (0.25, 4, 'in_out'), (0.75, -4, 'in_out'), (1, 0, '')]),
                      desc='左右轻轻摆，俏皮。标签、贴纸、萌宠和美食的字；片段 1.6 秒以上。'),
    'loop-shake': dict(label='抖动', period=0.24, energy=4,
                       props=dict(x=[(0, 0, ''), (0.25, 0.006, ''), (0.5, -0.005, ''), (0.75, 0.004, ''), (1, 0, '')],
                                  y=[(0, 0, ''), (0.25, -0.004, ''), (0.5, 0.005, ''), (0.75, -0.003, ''), (1, 0, '')]),
                       desc='一直小幅乱抖。紧张、生气、警报、恐怖；挂太久会累，建议 3 秒以内。'),
    'loop-heartbeat': dict(label='心跳', period=1.0, energy=3,
                           props=dict(scale=[(0, 1, 'out'), (0.12, 1.12, 'in'), (0.24, 1, 'out'), (0.36, 1.08, 'in'), (0.5, 1, '')]),
                           desc='咚咚两下一组，像心跳。表白、紧张、心动、倒计时的重点字；片段 1 秒以上。'),
    'loop-blink': dict(label='闪烁', period=0.8, energy=3, props=dict(opacity=[(0, 1, 'in_out'), (0.5, 0.35, 'in_out'), (1, 1, '')]),
                       desc='忽明忽暗。提醒、「直播中」、警示、霓虹招牌；片段 1 秒以上，别用在要细读的长句上。'),
    'loop-hop': dict(label='蹦跳', period=0.7, energy=3, props=dict(y=[(0, 0, 'out'), (0.4, 0.04, 'in'), (0.8, 0, ''), (1, 0, '')]),
                     desc='原地一蹦一蹦。儿童、萌宠、欢快音乐跟拍的字和贴纸；片段 1 秒以上。'),
    'loop-tick': dict(label='点头', period=1.0, energy=2, props=dict(rotation=[(0, 0, 'out'), (0.15, -6, 'in_out'), (0.3, 0, ''), (1, 0, '')]),
                      desc='每秒歪一下头，像在打拍子。配有节奏的音乐、口播里的提示标签；片段 1 秒以上。'),
    'loop-drift': dict(label='慢推', period=0, energy=1, props=dict(scale=[(0, 1, 'linear'), (1, 1.08, '')]),
                       desc='整段慢慢放大一点，电影片名、引文、要慢慢往里带的画面；片段越长越自然。'),
    'loop-spin': dict(label='转圈', period=3.0, energy=2, props=dict(rotation=[(0, 0, 'linear'), (1, 360, '')]),
                      desc='一直匀速转。圆形贴纸、徽章、唱片、加载图标；字不要用（转起来读不了）。', clip_only=True),
}

# ---------- 花字：只用时间线已有的文字属性，字体只用系统常见的，没有就退回黑体 ----------
# fill/stroke/plate 给挑的时候算对比度用（plate 是底块颜色和不透明度）。

def _art(label, desc, mood, **f):
    f.setdefault('stroke_color', '#000000')
    f.setdefault('stroke_width', 0)
    f.setdefault('bg_color', '#000000')
    f.setdefault('bg_alpha', 0)
    f.setdefault('shadow', 0)
    f.setdefault('bold', True)
    f.setdefault('italic', False)
    return dict(label=label, desc=desc, mood=mood, fields=f)


ART = {
    'art-clean': _art('白字细黑边', '白字加一圈细黑边和淡阴影，最通用的字幕样式。口播字幕、访谈、教程；中等亮度和偏暗的底都清楚，很亮很花的底换 art-bar。',
                      ('正式', '温柔', '科技'), color='#ffffff', stroke_width=0.06, shadow=0.35, bold=False),
    'art-punch': _art('亮黄粗黑边', '亮黄字配粗黑边和重阴影，综艺大字的样子。笑点、爆点、重点词；几乎任何底都跳得出来，正式片和长字幕别用。',
                      ('综艺', '紧张'), color='#ffe14d', stroke_width=0.16, shadow=0.6),
    'art-bar': _art('黑条白字', '半透明黑色圆角条上写白字，底多花都看得清。画面很亮、很花、有字的地方放字幕；新闻、教程、口播都行。',
                    ('正式', '科技'), color='#ffffff', bg_color='#101010', bg_alpha=0.72, bold=False),
    'art-news': _art('深蓝条白字', '深蓝底条白粗字，像新闻、纪录片的说明条。人名职务、地点时间、数据出处；配正式内容。',
                     ('正式',), color='#ffffff', bg_color='#0d2a5c', bg_alpha=0.92),
    'art-tag': _art('红底白字', '大红底白字的小标签，最醒目。「重点」「必看」「第一步」、价格、促销；短字用，别放长句。',
                    ('综艺', '紧张'), color='#ffffff', bg_color='#e5322d', bg_alpha=1.0),
    'art-paper': _art('白底黑字', '白色底块黑字，像贴在画面上的纸条。暗底上特别干净；知识点、引用、清单；亮底上底块和画面连成一片看不出边，换 art-bar。',
                      ('正式', '温柔'), color='#161616', bg_color='#ffffff', bg_alpha=0.94),
    'art-warning': _art('黄底黑字', '警示黄底黑字，像路牌。注意事项、风险提示、「别这么做」；任何底都醒目。',
                        ('紧张', '正式'), color='#111111', bg_color='#ffd400', bg_alpha=1.0),
    'art-candy': _art('粉字白粗边', '糖果粉字配白色粗边，甜、可爱。美妆、穿搭、萌宠、甜品、女生向 vlog；暗底和中等亮度最好看，纯白底上边会看不见。',
                      ('综艺', '温柔'), color='#ff4f9a', stroke_color='#ffffff', stroke_width=0.14, shadow=0.35),
    'art-mint': _art('薄荷字深绿边', '浅薄荷绿字深绿边，清爽。夏天、户外、健康、植物、清新 vlog；暗底到中等亮度都行。',
                     ('温柔',), color='#b6ffd8', stroke_color='#0b4a37', stroke_width=0.1, shadow=0.25),
    'art-tech': _art('青蓝科技', '亮青色斜体字配深蓝边，冷、有速度感。科技、数码、AI、游戏、数据；暗底上最好，暖色亮底上不协调。',
                     ('科技',), color='#5ee7ff', stroke_color='#05213f', stroke_width=0.1, italic=True, shadow=0.4),
    'art-fire': _art('橙字白边', '橙色字配白边，热烈。美食、运动、促销、「火了」；冷色、暗色的底上最跳。',
                     ('综艺', '紧张'), color='#ff7a1a', stroke_color='#ffffff', stroke_width=0.12, shadow=0.45),
    'art-dream': _art('淡紫字紫边', '淡紫字深紫边，梦幻。情绪片、夜景、星空、爱情；暗底和蓝紫色调的底最好看。',
                      ('温柔',), color='#e6d4ff', stroke_color='#4b1f8f', stroke_width=0.1, shadow=0.3),
    'art-brush': _art('楷体白字', '楷体白字加阴影，有书卷气。古风、诗句、文化、旅行风景、温柔的旁白；暗底到中等亮度。系统没有楷体时退回黑体。',
                      ('复古', '温柔'), color='#fffaf0', font='KaiTi', shadow=0.55, bold=False),
    'art-serif': _art('宋体米色字', '宋体米色字细深边，像电影字幕和书。纪录片、电影感、引文、文艺 vlog；暗底最好。系统没有宋体时退回黑体。',
                      ('复古', '正式'), color='#f3e6c8', font='SimSun', stroke_color='#2a1d0e', stroke_width=0.05, shadow=0.4),
    # 下面几种用到文字片段的 fx（渐变、第二圈描边、立体厚度、发光），画法在 shell/cut/text.js 的 fxUnder
    'art-gold3d': _art('金色立体', '亮金到橙的渐变字，深棕边加往右下的立体厚度，像综艺片头和颁奖字。大标题、成就、「第一名」、开箱高光；暗底和中等亮度最好。',
                       ('综艺', '复古'), color='#fff4a3', stroke_color='#6b3300', stroke_width=0.08,
                       fx=dict(fill2='#ffae00', depth=0.55, depth_color='#4a2200')),
    'art-neon': _art('粉色霓虹', '白字芯、粉色细边加粉色光晕，像夜里的霓虹灯牌。夜景、酒吧、音乐、潮流、直播；只在暗底上好看，亮底上光晕会脏。',
                     ('综艺', '科技'), color='#ffffff', stroke_color='#ff2bd6', stroke_width=0.05, bold=False,
                     fx=dict(glow='#ff2bd6', glow_size=0.55)),
    'art-laser': _art('青色霓虹', '白字芯、青色细边加青色光晕，冷的霓虹。科技、AI、赛博、游戏、数据；只在暗底上用。',
                      ('科技',), color='#ffffff', stroke_color='#00e5ff', stroke_width=0.05, bold=False,
                      fx=dict(glow='#00b8ff', glow_size=0.5)),
    'art-sticker': _art('贴纸双描边', '白字、粉色描边外面再包一圈白边，像剪下来贴在画面上的贴纸。可爱、日常、vlog、好物、萌宠；任何底都跳得出来。',
                        ('综艺', '温柔'), color='#ffffff', stroke_color='#ff5c8a', stroke_width=0.12, shadow=0.3,
                        fx=dict(stroke2='#ffffff', stroke2_width=0.18)),
    'art-sunset': _art('日落渐变', '黄到珊瑚红的渐变字配深紫边，暖、有氛围。旅行、海边、傍晚、vlog 标题、情绪句；暗底和冷色底最好。',
                       ('温柔', '综艺'), color='#ffe259', stroke_color='#3a0d2e', stroke_width=0.08, shadow=0.3,
                       fx=dict(fill2='#ff5e62')),
    'art-ocean': _art('海蓝渐变', '浅青到亮蓝的渐变字配深海蓝边，清凉。夏天、海、运动、科技发布、清爽的知识点；暖色和中等亮度的底上最好。',
                      ('科技', '温柔'), color='#c4f7ff', stroke_color='#0a2258', stroke_width=0.1, shadow=0.35,
                      fx=dict(fill2='#3d8bff')),
    'art-comic': _art('漫画厚字', '白字粗黑边加黑色立体厚度，像漫画书的拟声字。「砰」「哇」、搞笑、反转、游戏；任何底都清楚，短字用。',
                      ('综艺', '紧张'), color='#ffffff', stroke_color='#000000', stroke_width=0.12,
                      fx=dict(depth=0.7, depth_color='#000000')),
    'art-retro': _art('复古撞色', '暖黄字配玫红立体厚度和深色边，七八十年代海报的样子。复古、怀旧、老歌、美食店招；中等亮度和暗底。',
                      ('复古', '综艺'), color='#ffd166', stroke_color='#2b1b17', stroke_width=0.06,
                      fx=dict(depth=0.5, depth_color='#ef476f', stroke2='#2b1b17', stroke2_width=0.04)),
    'art-ink': _art('黑字白边', '黑字白边，反着来的字幕。很亮的底（白墙、雪地、天空）上比白字清楚；暗底上别用。',
                    ('正式', '综艺'), color='#111111', stroke_color='#ffffff', stroke_width=0.12),
}

# ---------- 关键词高亮：要突出的词用 --words 给，写进文字片段 fx 的 hl（画法在 text.js 的 fxOver），字幕里没有这个词的那条不动 ----------
KEYWORD = {
    'key-yellow': dict(label='黄色重点词', fields=dict(hl_color='#ffe14d'), desc='重点词换成亮黄。白字字幕里最常用，口播知识点、数字、结论；深色和中等亮度的底。'),
    'key-red': dict(label='红色重点词', fields=dict(hl_color='#ff3b30'), desc='重点词换成红色，警示、否定、价格、「千万别」；配粗描边的字幕才看得清。'),
    'key-blue': dict(label='蓝色重点词', fields=dict(hl_color='#47c8ff'), desc='重点词换成亮蓝，冷静、专业。科技、数据、名词解释；暖色底上最跳。'),
    'key-green': dict(label='绿色重点词', fields=dict(hl_color='#5dff9a'), desc='重点词换成亮绿，正面、通过、推荐、「对」；暗底上用。'),
    'key-pen': dict(label='黄色荧光笔', fields=dict(hl_bg='#ffe14d', hl_color='#111111'), desc='重点词后面垫满一块亮黄、字变黑，像在书上划重点。教程、知识、读书、考试类口播；深底、浅底、字幕带不带底条都读得清，画面本身是大片亮黄时别用。'),
    'key-pink-pen': dict(label='粉色荧光笔', fields=dict(hl_bg='#ff8ac4', hl_color='#1a0010'), desc='重点词后面垫满一块粉色、字变深，更可爱。美妆、穿搭、生活方式、女生向 vlog；深底、浅底都读得清，画面本身是大片粉色时别用。'),
    'key-orange': dict(label='橙色重点词', fields=dict(hl_color='#ff9f1a'), desc='重点词换成橙色，热、有食欲。美食、促销、运动、「爆款」；冷色和暗色底上最跳。'),
    'key-white-pen': dict(label='白色马克笔', fields=dict(hl_bg='#ffffff', hl_color='#111111'), desc='重点词后面一块白、字变黑，反白最醒目。深色画面、夜景、黑底字幕里点关键数字和结论；亮底上别用。'),
    'key-red-underline': dict(label='红色下划线', fields=dict(hl_line=True, hl_bg='#ff3b30'), desc='重点词下面画一道红线，像老师批改。纠错、「这里错了」、对比前后、考试和学习类；任何底都行。'),
    'key-underline': dict(label='黄色下划线', fields=dict(hl_line=True, hl_bg='#ffd400'), desc='重点词下面画一道黄线，字的颜色不变，最克制。正式片、访谈、纪录片里想点一下又不想太花时用。'),
}

# ---------- 文字模板：成套的位置、字号、花字和进出场。第一个片段当主字，第二个（有的话）当副字 ----------
# 位置是横屏的；竖屏（高是宽的 1.5 倍以上）上压到画面中间 75% 的高度里，避开平台顶上的标题和底下的按钮。

def _part(names, **f):
    return dict(names=names, fields=f)


TEMPLATE = {
    'tpl-title': dict(label='片头大标题', mood=('综艺', '复古'), desc='金色立体大字砸下、轻轻呼吸、放大淡出。片头、开箱、盘点的总标题；2 到 4 秒，字越少越好。',
                      parts=[_part(['art-gold3d', 'in-slam', 'loop-pulse', 'out-zoom'], size=15, x=0, y=0.12, align='center')]),
    'tpl-chapter': dict(label='章节卡', mood=('正式', '复古'), desc='宋体米色大字慢慢放大显现，下面一行小字上浮。分段标题「第一章」「Part 2」+ 一句小标题；2 到 3 秒。',
                        parts=[_part(['art-serif', 'in-zoom', 'out-fade'], size=12, x=0, y=0.08, align='center'),
                               _part(['art-clean', 'in-rise', 'out-fade'], size=6, x=0, y=-0.14, align='center')]),
    'tpl-lower-third': dict(label='人名条', mood=('正式',), desc='左下角深蓝条写名字、下面黑条写身份，一起从左滑入滑出。采访、嘉宾、专家出场；3 到 5 秒。',
                            parts=[_part(['art-news', 'in-left', 'out-left'], size=8, x=-0.5, y=-0.52, align='left', line_width=0.6),
                                   _part(['art-bar', 'in-left', 'out-left'], size=5.5, x=-0.5, y=-0.68, align='left', line_width=0.6)]),
    'tpl-subtitle': dict(label='口播字幕', mood=('正式', '温柔', '科技'), desc='白字细黑边在下方，短渐显渐隐。整条口播字幕一起套（写字幕轨编号）；每句 1 到 5 秒。',
                         parts=[_part(['art-clean', 'in-fade', 'out-fade'], size=7.2, x=0, y=-0.8, align='center')], length=0.12),
    'tpl-variety': dict(label='综艺吐槽', mood=('综艺',), desc='亮黄粗边大字歪着砸进来、一直心跳、缩没。笑点、反应、「啊这」「绝了」；1 到 2 秒，一两个词。',
                        parts=[_part(['art-punch', 'in-slam', 'loop-heartbeat', 'out-shrink'], size=12, x=0.35, y=0.4, rotation=-8, align='center')]),
    'tpl-tag': dict(label='重点小标签', mood=('综艺', '紧张'), desc='右上红底小标签弹出、摇摆。「必看」「重点」「新品」「第一步」；2 到 4 秒。',
                    parts=[_part(['art-tag', 'in-pop', 'loop-sway', 'out-shrink'], size=6, x=0.55, y=0.62, align='center')]),
    'tpl-location': dict(label='地点日期', mood=('温柔', '复古'), desc='左上角黑条上写地点、下面小字写日期，斜着升起。vlog、旅行、探店的开头；2 到 4 秒。',
                         parts=[_part(['art-bar', 'in-tilt', 'out-fade'], size=6.5, x=-0.62, y=0.72, align='left', line_width=0.5),
                                _part(['art-clean', 'in-rise', 'out-fade'], size=4.5, x=-0.62, y=0.6, align='left', line_width=0.5)]),
    'tpl-quote': dict(label='引文', mood=('温柔', '复古', '正式'), desc='楷体白字慢慢显现、往上飘走，下面一行宋体出处。名言、诗句、书里的一句、情绪句；3 到 6 秒。',
                      parts=[_part(['art-brush', 'in-zoom', 'out-float'], size=8.5, x=0, y=0.1, align='center', line_width=0.7),
                             _part(['art-serif', 'in-fade', 'out-fade'], size=5, x=0.3, y=-0.12, align='right')]),
    'tpl-food': dict(label='美食招牌', mood=('综艺', '复古'), desc='复古撞色大字像招牌一样摆进来、轻轻摇。菜名、店名、价格；2 到 4 秒。',
                     parts=[_part(['art-retro', 'in-swing', 'loop-sway', 'out-drop'], size=11, x=0, y=0.5, align='center')]),
    'tpl-warning': dict(label='注意提示', mood=('紧张', '正式'), desc='黄底黑字一出来就抖。注意事项、风险、「别这么做」；2 到 4 秒。',
                        parts=[_part(['art-warning', 'in-shake', 'out-fade'], size=7, x=0, y=0.62, align='center')]),
    'tpl-neon': dict(label='夜景霓虹', mood=('科技', '综艺'), desc='粉色霓虹字慢慢亮起、忽明忽暗、闪没。夜景、音乐、酒吧、潮流；暗底 3 到 5 秒。',
                     parts=[_part(['art-neon', 'in-fade', 'loop-blink', 'out-blink'], size=12, x=0, y=0.2, align='center')], length=0.8),
    'tpl-cute': dict(label='可爱贴纸字', mood=('综艺', '温柔'), desc='双描边贴纸字像果冻一样冒出来、一蹦一蹦。萌宠、儿童、好物、甜品；2 到 4 秒。',
                     parts=[_part(['art-sticker', 'in-elastic', 'loop-hop', 'out-shrink'], size=10, x=0, y=0.35, align='center')]),
    'tpl-tech': dict(label='科技标题', mood=('科技',), desc='青色霓虹字从左滑入、闪烁着闪没，下面一行小字。科技、AI、数码发布、数据；暗底 2 到 4 秒。',
                     parts=[_part(['art-laser', 'in-left', 'out-blink'], size=11, x=0, y=0.12, align='center'),
                            _part(['art-tech', 'in-right', 'out-blink'], size=5.5, x=0, y=-0.06, align='center')]),
}

# ---------- 转场：做法在 shell/cut/model.js 的 MOVES（预览和导出都走 flatten），这里是名字、要动的属性和给 AI 的说明 ----------
TRANSITION_DESC = {
    'dissolve': ('叠化', (), '前一段慢慢变成后一段。最安全，什么内容都行；情绪片、时间流逝、同一场景换角度；0.4 到 1 秒。'),
    'black': ('闪黑', (), '先暗到黑再亮出下一段。换场、换天、段落结束、悬疑；0.4 到 0.8 秒。'),
    'white': ('闪白', (), '闪一下白光进下一段。回忆、高光时刻、拍照、卡点；前后亮度差很大时也能遮住跳变；0.2 到 0.5 秒。'),
    'push-left': ('向左推', ('x',), '下一段从右边把这一段推出去。时间、步骤往后走，旅行一站接一站，列表翻页；0.4 到 0.7 秒。前后两段亮度差不多时最顺。'),
    'push-right': ('向右推', ('x',), '下一段从左边推进来，像往回翻。回到前面、对比上一个、倒叙；0.4 到 0.7 秒。'),
    'push-up': ('向上推', ('y',), '下一段从下面顶上来，像刷手机。竖屏、短视频节奏、一条接一条的清单；0.3 到 0.6 秒。'),
    'push-down': ('向下推', ('y',), '下一段从上面压下来。揭晓、落地、从天空摇到地面的场景；0.4 到 0.7 秒。'),
    'zoom-in': ('推近', ('scale',), '这一段放大冲向镜头淡掉，下一段从小长大。进入细节、走进一个地方、越来越激动；0.4 到 0.7 秒。'),
    'zoom-out': ('拉远', ('scale',), '这一段缩小退远，下一段从大落回原样。离开、总结、看全貌；0.4 到 0.8 秒。'),
    'spin': ('旋转', ('rotation', 'scale'), '这一段转着缩没，下一段转着长出来。搞笑、游戏、天翻地覆的反转；0.5 到 0.9 秒。正式片别用。'),
    'swing': ('摇晃', ('rotation', 'scale'), '轻轻歪一下放大着叠过去，比叠化有劲、比旋转克制。vlog、日常、轻快音乐的卡点；0.3 到 0.6 秒。'),
}
from .fx import TRANSITION_DESC as _FX_TRANS, ONLY_BETWEEN as _ONLY_BETWEEN   # noqa: E402  fx 的转场（做法在 shell/cut/fx.js）
TRANSITION_DESC.update(_FX_TRANS)
TRANSITION_LABELS = {k: v[0] for k, v in TRANSITION_DESC.items() if k not in ('dissolve', 'black', 'white')}
TRANSITION_PROPS = {k: v[1] for k, v in TRANSITION_DESC.items()}

from . import looks_more   # noqa: E402  补充的入场、出场、循环、花字、模板，和每种的调子、分组
looks_more.extend(ENTER, EXIT, LOOP, ART, TEMPLATE, _art, _part)
ART_KEYS = {k for s in ART.values() for k in s['fields']} - {'color', 'bold', 'italic', 'stroke_color', 'stroke_width', 'bg_color', 'bg_alpha', 'shadow', 'fx'}
ART_FONTS = {s['fields']['font'] for s in ART.values() if s['fields'].get('font')}

LIB = {}
for _kind, _table in (('in', ENTER), ('out', EXIT), ('loop', LOOP)):
    for _name, _spec in _table.items():
        LIB[_name] = dict(_spec, part=_kind)
for _name, _spec in ART.items():
    LIB[_name] = dict(_spec, part='art')
for _name, _spec in KEYWORD.items():
    LIB[_name] = dict(_spec, part='key')
for _name, _spec in TEMPLATE.items():
    LIB[_name] = dict(_spec, part='tpl')


def category(name, kind):
    """这个预设在对照表里算哪一类（文字的还是画面的）。"""
    part = LIB[name]['part']
    if part in ('art', 'key', 'tpl'):
        return part
    return ('text-' if kind == 'text' else 'clip-') + part


GROUP_ORDER = {g: i for i, g in enumerate(looks_more.ART_GROUPS + looks_more.TPL_GROUPS)}


def count(key):
    """KINDS 里这一类有几种（文字那几类不算只给画面用的）。"""
    part = key.split('-')[-1]
    return sum(1 for s in LIB.values() if s['part'] == part and not (key.startswith('text') and s.get('clip_only')))


def overview():
    """不带类名时的总览：每类几种、分组，怎么看全表、怎么搜。全表太长（几百条），不一次全给。"""
    rows = ['小薇的样式预设（都是普通关键帧和文字样式，剪辑页能逐项改）：']
    for key, title in KINDS.items():
        groups = ''
        part = key.split('-')[-1]
        if part in ('art', 'tpl'):
            gs = sorted({s.get('group') for s in LIB.values() if s['part'] == part}, key=lambda g: GROUP_ORDER.get(g, 99))
            groups = '，分组：' + '、'.join(f'{g} {sum(1 for s in LIB.values() if s["part"] == part and s.get("group") == g)}' for g in gs)
        rows.append(f'- {key} {title}：{count(key)} 种{groups}。')
    rows.append(f'- transition 转场：{len(TRANSITION_DESC)} 种。')
    rows.append('看某一类的全部名字和适用说明：cut style list 类名（比如 cut style list tpl）；全部一起看：cut style list all（很长）。')
    rows.append('整集一次包装（按画面和字自动给标题套模板、字幕统一花字、贴纸加动画，一步能撤）：cut style 集名 pack。')
    rows.append('按用途或样子找：cut style search 关键词（比如 cut style search 价格、cut style search 恐怖、cut style search 港风 --kind art、cut style search 推 --kind transition）。')
    return '\n'.join(rows)


def listing(which='all'):
    """给 AI 看的预设清单：名字、中文名、说明。which 是 KINDS 里的一类或 all。"""
    if which not in (*KINDS, 'transition', 'all'):
        raise ValueError(f'没有 {which} 这一类。可选：{"、".join(KINDS)}、transition、all。')
    rows = []
    if which in ('transition', 'all'):
        rows.append(f'【转场】{len(TRANSITION_DESC)} 种（用 cut transition 集名 名字 --dur 秒 整轨加，或 cut set 集名 片段 transition=名字:秒 只加一处）。' + _ONLY_BETWEEN)
        rows += [f'- {n} {lab}：{d}' for n, (lab, _, d) in TRANSITION_DESC.items()]
        if which == 'transition':
            return '\n'.join(rows)
    for key, title in KINDS.items():
        if which not in ('all', key):
            continue
        part = key.split('-')[-1]
        names = [n for n, s in LIB.items() if s['part'] == part and not (key.startswith('text') and s.get('clip_only'))]
        rows.append(f'【{title}】{len(names)} 种' + ('（和文字共用一套名字：画面上滑入滑出走整幅画面、上下挪的距离放大，适合的场合照下面说明里「标题、贴纸」那一类理解）' if key.startswith('clip') else ''))
        last = None
        for n in sorted(names, key=lambda n: GROUP_ORDER.get(LIB[n].get('group'), 99)) if part in ('art', 'tpl') else names:
            s = LIB[n]
            if part in ('art', 'tpl') and s.get('group') != last:
                last = s.get('group')
                rows.append(f'〔{last}〕')
            extra = f'（默认 {s["len"]:g} 秒）' if 'len' in s else ''
            edge = '（整屏画面用会露出角上或边上的黑边，适合贴纸、小画面）' if key.startswith('clip') and shows_edge(s) else ''
            rows.append(f'- {n} {s["label"]}{extra}：{s["desc"]}{edge}')
    return '\n'.join(rows)


# ---------- 展开成关键帧 ----------

def num(v):
    if type(v) not in (int, float) or not isfinite(v):
        raise ValueError('片段的时间或数值不对。')
    return float(v)


def base_at(c, prop, t, skip=None):
    """这一刻这条属性原本是多少：有关键帧按直线估，没有就用片段上的数。skip=(起, 止)：这一段里的关键帧要被换掉，不算。"""
    rows = [r for r in (c.get('keys') or {}).get(prop) or [] if not (skip and skip[0] - EPS <= r[0] <= skip[1] + EPS)]
    if not rows:
        return num(c.get(prop, BASE[prop]))
    if t <= rows[0][0]:
        return num(rows[0][1])
    for a, b in zip(rows, rows[1:]):
        if a[0] <= t <= b[0]:
            return num(a[1]) + (num(b[1]) - num(a[1])) * ((t - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 1)
    return num(rows[-1][1])


def value(prop, base, rel):
    if prop in ('scale', 'opacity'):
        return base * rel
    return base + rel


def put(c, prop, rows, a, z, replace, why):
    """把 rows（片段里的秒，值，曲线）写进 keys[prop]：只换 a 到 z 这一段里的关键帧，前后别的关键帧原样留着。"""
    keys = c.setdefault('keys', {})
    old = keys.get(prop) or []
    inside = [r for r in old if a - EPS <= r[0] <= z + EPS]
    if inside and not replace:
        raise Conflict(f'{c.get("id", "这一段")} 在第 {a:g} 到 {z:g} 秒已经有 {prop} 关键帧（{why}会换掉它们）。')
    lo, hi = RANGE[prop]
    out = []
    for t, v, curve in rows:
        if prop == 'scale' and 0 < v < lo:   # 小贴纸「从一点长出」：缩到最小值就是那一点（贴纸缩到 0.3 倍时被拒）
            v = lo
        if not lo <= v <= hi:
            raise ValueError(f'{why}会让 {prop} 变成 {v:g}，超出 {lo:g} 到 {hi:g}。先把片段的 {prop} 调回正常范围。')
        out.append([round(t, 6), round(v, 6)] + ([curve] if curve else []))
    kept = [r for r in old if not (a - EPS <= r[0] <= z + EPS)]
    merged = sorted(kept + out, key=lambda r: r[0])
    for r1, r2 in zip(merged, merged[1:]):
        if r2[0] - r1[0] < 1e-4:
            raise ValueError(f'{why}和这一段已有的 {prop} 关键帧挤在同一刻了。加 --replace 换掉，或者先 cut key … --remove 去掉那几颗。')
    keys[prop] = merged


def ramp(c, side, length, curve):
    key = 'alpha_' + side
    for suffix in ('_from', '_to', '_curve', '_part'):
        c.pop(key + suffix, None)
    c[key] = round(length, 6)
    if length > 0 and curve:
        c[key + '_curve'] = curve


def free_middle(c, props, dur):
    """循环动画放在哪一段：入场的关键帧之后、出场的关键帧之前。按前半段最后一颗、后半段第一颗关键帧和渐显渐隐的长度算。"""
    a, z = num(c.get('alpha_in', 0) or 0), dur - num(c.get('alpha_out', 0) or 0)
    for p in props:
        for r in (c.get('keys') or {}).get(p) or []:
            if r[0] <= dur / 2:
                a = max(a, r[0])
            else:
                z = min(z, r[0])
    return min(a, dur), max(z, 0)


def apply_motion(kind, clip, name, length=None, replace=False, window=None):
    """把一种入场、出场或循环动画展开进片段。回新的片段（不改传进来的那份）。"""
    spec = LIB[name]
    if spec['part'] == 'art':
        raise ValueError(f'{name} 是花字，只能用在文字上。')
    if kind not in ('text', 'video'):
        raise ValueError('动画只能用在文字或画面（含贴纸、图片）上。')
    if kind == 'text' and spec.get('clip_only'):
        if spec.get('mask'):
            raise ValueError(f'{name}（{spec["label"]}）是用蒙版擦出擦掉的，只给画面、贴纸和图片用（文字没有蒙版）。文字换 in-left、out-left 这类滑动，或 in-unfold、out-unfold。')
        raise ValueError(f'{name}（{spec["label"]}）会让字一直转着读不了，只给贴纸和图片用。文字换 loop-sway 或 loop-pulse。')
    c = deepcopy(clip)
    dur = num(c['duration'])
    why = f'「{spec["label"]}」'
    part = spec['part']
    if part == 'loop':
        props = list(spec['props'])
        a, z = window or free_middle(c, props, dur)
        if a > EPS:
            a += 0.02   # 紧挨着入场的最后一颗关键帧，不和它挤在同一刻
        if z < dur - EPS:
            z -= 0.02
        span = z - a
        if span < 0.3:
            raise NoRoom(f'这一段扣掉入场和出场只剩 {max(span, 0):.2f} 秒，放不下循环动画。加长片段，或者入场、出场写短一点（--len 0.2）。')
        period = spec['period'] or span
        if length:
            period = length
        period = min(period, span)   # 片段比一圈还短：把一圈压进去，不让关键帧跑到片段外面
        n = max(1, int(span / period + 1e-6))
        if spec['period'] == 0:
            n, period = 1, span
        notes = []
        if name == 'loop-spin':
            base = base_at(c, 'rotation', a)
            # 平移整圈不改变朝向。超过可表示的两百圈时，匀速转满整段。
            turns = min(span / period, 199)
            if turns < span / period:
                notes.append('片段太长，已放慢到整段转 199 圈')
            offset = max(0, ceil((base + 360 * turns - 36000) / 360))
            rows = [(a + i * span / turns, base + 360 * (i - offset), 'linear')
                    for i in range(ceil(turns - EPS))]
            rows.append((z, base + 360 * (turns - offset), ''))
            put(c, 'rotation', rows, a + EPS * 10, z, replace, why)
            return c, notes
        for prop, pts in spec['props'].items():
            per = len(pts) - 1
            if n * per + 1 > MAX_KEYS:
                n = max(1, (MAX_KEYS - 1) // per)
                notes.append(f'循环太密，只做了前 {n * period:.1f} 秒')
            rows = []
            for i in range(n):
                for j, (f, rel, curve) in enumerate(pts):
                    if i and j == 0:
                        continue
                    t = a + (i + f) * period
                    base = base_at(c, prop, t)
                    rows.append((t, value(prop, base, rel), curve))
            put(c, prop, rows, a + EPS * 10, rows[-1][0], replace, why)
        return c, notes
    T = num(length if length else spec['len'])
    if not 0.05 <= T <= 10:
        raise ValueError('--len 写 0.05 到 10 秒。')
    if T > dur - 0.02:
        if dur < 0.15:
            raise ValueError(f'这一段只有 {dur:.2f} 秒，太短了，放不下{why}。先把片段加长到 0.3 秒以上。')
        T = round(dur * (0.45 if part == 'in' else 0.45), 3)
    a, z = (0.0, T) if part == 'in' else (dur - T, dur)
    if spec.get('mask'):
        old = c.get('mask')
        if old and (old.get('shape') != 'rect' or old.get('invert') or any(abs(float(old.get(k, FULL_MASK[k])) - FULL_MASK[k]) > 1e-3 for k in ('x', 'y', 'w', 'h'))):
            raise ValueError(f'{c.get("id", "这一段")} 已经有自己的蒙版（{old.get("shape")}），{why}要用蒙版擦，会把它冲掉。'
                             '先 cut set 集名 片段 mask=none 去掉蒙版，或者换一种不用蒙版的入场出场（比如 in-settle、out-zoom）。')
        c['mask'] = dict(FULL_MASK, **{k: v for k, v in (old or {}).items() if k in ('angle',)})
    for prop, pts in spec['props'].items():
        if prop.startswith('mask.'):   # 蒙版的值是绝对位置，不按片段原来的数算
            put(c, prop, [(a + f * T, rel, curve) for f, rel, curve in pts], a, z, replace, why)
            continue
        edge = z if part == 'in' else a
        base = base_at(c, prop, edge, (a, z))
        rows = []
        for f, rel, curve in pts:
            if spec.get('dist') and prop == 'x':
                rel = rel * slide(kind, abs(base_at(c, 'scale', edge, (a, z))))
            elif kind == 'video' and prop == 'y' and abs(rel) >= 0.05:
                rel = rel * 2.2   # 画面上下挪的距离按整幅画面算，文字的那点距离在画面上看不出来
            rows.append((a + f * T, value(prop, base, rel), curve))
        put(c, prop, rows, a, z, replace, why)
    if spec['alpha'] > 0:
        ramp(c, part, round(T * spec['alpha'], 6), 'out' if part == 'in' else 'in')
    return c, []


def apply_art(kind, clip, name):
    if kind != 'text':
        raise ValueError(f'{name}（花字）只能用在文字片段上。画面和贴纸用 clip 开头那几类动画。')
    c = deepcopy(clip)
    marks = {k: v for k, v in (c.pop('fx', None) or {}).items() if k.startswith('hl')}   # 换花字时上一种的渐变、立体、发光不留，关键词高亮留着
    fields = LIB[name]['fields']
    for k in ART_KEYS - set(fields):   # 上一种花字带的字距、下划线、投影方向、圆角不留；字体只在是上一种花字换上去的时候才换回默认
        if k != 'font' or c.get('font') in ART_FONTS:
            c.pop(k, None)
    c.update(deepcopy(fields))
    fx = dict(c.get('fx') or {}, **marks)
    if fx:
        c['fx'] = fx
    return c


def apply_key(kind, clip, name, words):
    """把 words 里在这条字里出现的词标上高亮。回 (新片段, 标上的词)；一个都没出现回 (原片段, [])。"""
    if kind != 'text':
        raise ValueError(f'{name}（关键词高亮）只能用在文字片段上。')
    if not words:
        raise ValueError(f'{name} 要用 --words 写出要突出的词，几个用英文逗号分开，比如 --words 三倍,免费。')
    hit = [w for w in words if w in str(clip.get('text') or '')]
    if not hit:
        return clip, []
    c = deepcopy(clip)
    fx = {k: v for k, v in (c.get('fx') or {}).items() if not k.startswith('hl')}
    fx.update(LIB[name]['fields'], hl='|'.join(hit))
    c['fx'] = fx
    return c, hit


RESET = ('keys', 'alpha_in', 'alpha_out', 'alpha_in_from', 'alpha_out_to', 'alpha_in_curve', 'alpha_out_curve', 'alpha_in_part', 'alpha_out_part')


def apply_template(name, clips, canvas, keep=()):
    """把模板套到几个文字片段上：第 i 个片段当第 i 层。模板是一整套样子，原来的关键帧和渐显渐隐换掉。回 (新片段列表, 提示)。
    keep：第 i 层要留的用户位置（{'x':…, 'y':…}），先放回去再生成进出场，播放时的关键帧才按用户的位置算。"""
    spec = LIB[name]
    notes = []
    if len(clips) > len(spec['parts']):
        raise ValueError(f'{name}（{spec["label"]}）只有 {len(spec["parts"])} 层，你给了 {len(clips)} 个片段。多出来的另套别的，或者用 {name} 分几次套。')
    if len(clips) < len(spec['parts']):
        notes.append(f'{spec["label"]}还有一层副字没给片段，只套了主字（要副字就先 cut text 放一条，再把两个编号一起写）')
    W, H = float(canvas.get('width') or 1920), float(canvas.get('height') or 1080)
    tall = H >= 1.5 * W
    out = []
    for i, (kind_clip, part) in enumerate(zip(clips, spec['parts'])):
        kind, clip = kind_clip
        if kind != 'text':
            raise ValueError(f'{name} 是文字模板，{clip.get("id")} 不是文字片段。')
        c = deepcopy(clip)
        for k in RESET:
            c.pop(k, None)
        f = dict(part['fields'])
        if tall:   # 竖屏：上下按比例往中间收（不截断，两层字的先后和间距照样留着）
            f['y'] = round(f['y'] * 0.62, 4)
            if f.get('align') == 'left':
                f['x'] = max(f['x'], -0.85)
        c.update(f)
        c.update(keep[i] if i < len(keep) else {})
        c, more = apply('text', c, part['names'], spec.get('length'), soft_len=True)
        notes += more
        out.append(c)
    return out, notes


ORDER = dict(art=0, key=0.5, **{'in': 1, 'out': 2, 'loop': 3})


def apply(kind, clip, names, length=None, replace=False, words=(), soft_len=False):
    """按 花字 → 入场 → 出场 → 循环 的顺序套一串预设（循环最后放，才知道入场、出场各占多长）。回 (新片段, 提示)。
    soft_len：length 是模板里写的建议长度，放不下就和默认长度一样按比例缩，不拒绝。"""
    unknown = [n for n in names if n not in LIB]
    if unknown:
        raise ValueError(f'没有这个预设：{"、".join(unknown)}。用 cut style list 看全部名字。')
    if any(LIB[n]['part'] == 'tpl' for n in names):
        raise ValueError('文字模板要单独写（cut style 集名 模板名 主字片段 [副字片段]），不和别的预设写在一起。')
    parts = [LIB[n]['part'] for n in names]
    for p in ('art', 'key', 'in', 'out', 'loop'):
        if parts.count(p) > 1:
            raise ValueError(f'一次只能套一种{dict(art="花字", key="关键词高亮", **{"in": "入场", "out": "出场", "loop": "循环"})[p]}，你写了 {parts.count(p)} 种。')
    dur = num(clip['duration'])
    ins = [n for n in names if LIB[n]['part'] == 'in']
    outs = [n for n in names if LIB[n]['part'] == 'out']
    lens = {}
    if ins and outs and dur >= 0.3:
        # 入场加出场放不下（含刚好等于片段长、中间不留空的）：两段按比例一起缩短，中间留 GAP
        li, lo = length or LIB[ins[0]]['len'], length or LIB[outs[0]]['len']
        room = dur - GAP
        if li + lo > room:
            if length and not soft_len:
                raise ValueError(f'入场 {length:g} 秒加出场 {length:g} 秒放不进这一段（{dur:g} 秒）。--len 写 {room / 2:.2f} 以下，或者加长片段。')
            k = room / (li + lo)
            li, lo = round(li * k, 3), round(lo * k, 3)
        lens = {ins[0]: li, outs[0]: lo}
    c, notes = deepcopy(clip), []
    for n in sorted(names, key=lambda n: ORDER[LIB[n]['part']]):
        if LIB[n]['part'] == 'art':
            c = apply_art(kind, c, n)
        elif LIB[n]['part'] == 'key':
            c, hit = apply_key(kind, c, n, list(words))
            if not hit:
                notes.append('字里没有要突出的词，没标高亮')
        elif LIB[n]['part'] == 'loop':
            try:
                c, more = apply_motion(kind, c, n, None, replace)
            except NoRoom:
                if not (ins or outs):
                    raise
                more = [f'片段只有 {dur:g} 秒，扣掉入场和出场放不下{LIB[n]["label"]}，循环没加']
            notes += more
        else:
            c, more = apply_motion(kind, c, n, lens.get(n, length), replace)
            notes += more
    return c, notes


# ---------- 挑：拿量出来的数和预设的标签对 ----------

def lin(v):
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def rel_lum(rgb):
    r, g, b = (lin(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def hex_rgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def ratio(l1, l2):
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def art_contrast(name, under_rgb):
    """套上这种花字以后，字的边缘和紧挨着它的东西的对比度（WCAG 算法，1 到 21）。
    有底块的：字和底块（底块按不透明度盖在画面上）；有描边的：字和描边、描边和画面里取大的那个；都没有：字和画面。"""
    f = LIB[name]['fields']
    fill = rel_lum(hex_rgb(f['color']))
    under = rel_lum(under_rgb)
    if f['bg_alpha'] >= 0.5:
        pr = hex_rgb(f['bg_color'])
        mix = tuple(p * f['bg_alpha'] + u * (1 - f['bg_alpha']) for p, u in zip(pr, under_rgb))
        return ratio(fill, rel_lum(mix)), '字和底块'
    direct = ratio(fill, under)
    fx = f.get('fx') or {}
    if fx.get('fill2'):   # 渐变字按两头里差的那头算
        direct = min(direct, ratio(rel_lum(hex_rgb(fx['fill2'])), under))
    edge_color = fx.get('stroke2') if fx.get('stroke2_width', 0) >= 0.05 else fx.get('glow') or (f['stroke_color'] if f['stroke_width'] >= 0.05 else None)
    if edge_color:
        # 描边越细越帮不上忙：外圈总宽（描边、第二圈、发光按六成、立体按三成）到 0.15 才算描边完全撑得住（和 reply_measure 的核对同一个门槛），细的按比例折
        width = f['stroke_width'] + fx.get('stroke2_width', 0) + (0.6 * fx.get('glow_size', 0.3) if fx.get('glow') else 0) + 0.3 * fx.get('depth', 0)
        inner = rel_lum(hex_rgb(f['stroke_color'] if f['stroke_width'] >= 0.05 else edge_color))
        edge = max(ratio(fill, inner), ratio(rel_lum(hex_rgb(edge_color)), under), direct)   # 字的轮廓靠字和描边、或者外圈和画面之间任一道分得开
        return direct + (edge - direct) * min(1.0, width / 0.15), '字、描边和底'
    return direct, '字和底'


def shows_edge(s):
    """整屏画面用了会露出底下黑边的：缩到比原来小、挪动或转动。"""
    return bool(s.get('dist')) or any(prop in ('x', 'y', 'rotation') and abs(v) > 1e-9 or prop == 'scale' and v < 0.999
                                      for prop, pts in s['props'].items() for _, v, _ in pts)


def fits(s, pre, role):
    """这一种能不能用在这类片段上：字不用只给画面的；整屏画面不用会露黑边的、不用会整幅变暗的循环。"""
    if pre == 'text' and s.get('clip_only'):
        return False
    if role == 'video' and (shows_edge(s) or ('period' in s and 'opacity' in s['props'])):
        return False
    return True


def spread(seed, n):
    """同样合适的几种里按片段编号轮着挑，一集里的标题不会全是同一种；同一段每次挑的一样。"""
    return sum(ord(ch) * (i + 1) for i, ch in enumerate(f'{seed}|{n}')) % 97


def pick(m, mood='', clip_kind='text', role='title', dur=2.0, seed=''):
    """m 是量出来的：luma（0 到 1）、rgb、sat（0 到 1）、busy（0 到 1，细碎程度）、warm（偏暖为正）、faces（人脸压在字上的个数）。
    回 {类: (名字, 为什么)}，外加每种花字的对比度表。"""
    under = m['rgb']
    mood = mood or ('综艺' if m['sat'] > 0.45 and m['luma'] > 0.45 else '科技' if m['warm'] < -0.08 and m['luma'] < 0.45
                    else '温柔' if m['warm'] > 0.06 and m['busy'] < 0.25 else '正式')
    out = {}
    table = []
    if clip_kind == 'text':
        for n, s in ART.items():
            cr, what = art_contrast(n, under)
            score = min(cr, 9) / 9 * 3
            if mood in s['mood']:
                score += 1.2
            if m['busy'] > 0.32 and LIB[n]['fields']['bg_alpha'] < 0.5:
                score -= 1.0   # 底很花：没有底块的字容易被纹理吃掉
            if role == 'subtitle' and n in ('art-punch', 'art-tag', 'art-warning', 'art-candy', 'art-fire'):
                score -= 1.0   # 整句字幕不用大花字，看久了累
            table.append((score, n, cr, what))
        table.sort(reverse=True)
        best = table[0]
        out['art'] = (best[1], f'底下画面亮度 {m["luma"]:.2f}、{"很花" if m["busy"] > 0.32 else "不花"}、调子按{mood}，'
                               f'{LIB[best[1]]["label"]}的{best[3]}对比度 {best[2]:.1f}:1（4.5 以上手机上看得清）')
    energy = {'综艺': 3, '紧张': 4, '科技': 2, '温柔': 1, '正式': 1, '复古': 1}.get(mood, 2)
    if role == 'subtitle':
        energy = min(energy, 1)
    pre = 'text' if clip_kind == 'text' else 'clip'

    def best_of(table_):
        # 调子对得上加分、劲头差得越多扣得越多；字幕只用 0.5 秒以内的短动画；分数一样的按片段编号轮着挑
        cands = []
        for n, s in table_.items():
            if not fits(s, pre, role) or (role == 'subtitle' and s.get('len', 0) > 0.5):
                continue
            score = -abs(s['energy'] - energy) + (0.8 if mood in s.get('mood', ()) else 0)
            cands.append((-round(score, 3), spread(seed, n) if seed else 0, s.get('len', 0), n))
        cands.sort()
        return cands[0][3]
    i, o = best_of(ENTER), best_of(EXIT)
    paired = ENTER[i].get('pair')
    if paired in EXIT and fits(EXIT[paired], pre, role):
        o = paired
    if dur < 1.0:
        i, o = 'in-fade', 'out-fade'
    out[pre + '-in'] = (i, f'调子{mood}要{"安静" if energy <= 1 else "有劲"}的入场，{LIB[i]["label"]}' + ('；这一段不到 1 秒，只做渐显渐隐' if dur < 1.0 else ''))
    out[pre + '-out'] = (o, f'和{LIB[i]["label"]}配对的出场')
    used = min(ENTER[i]['len'] + EXIT[o]['len'], dur - GAP)
    if dur >= 2.5 and role != 'subtitle' and dur - used >= 0.6:   # 中间至少留 0.6 秒才加循环
        if role == 'video':   # 整屏画面只用往大里走的循环，挪、转都会露出角上的黑边
            loop = 'loop-drift' if energy <= 1 else 'loop-pulse' if energy == 2 else 'loop-heartbeat'
        else:   # 半秒一圈以内的急促循环（频闪、警报摇、抖动等）只在点名时套，自动挑不挂满整段
            loop = best_of({n: s for n, s in LOOP.items() if s['period'] == 0 or 0.5 <= s['period'] <= (dur - used) / 2})
        out[pre + '-loop'] = (loop, f'片段有 {dur:g} 秒，中间加{LIB[loop]["label"]}不显得死')
    return mood, out, table


def pick_transition(a, b, mood):
    """a、b 是切点前一帧、后一帧量出来的数（luma、rgb）。回 (转场名, 秒数, 为什么)。"""
    jump = b['luma'] - a['luma']
    dist = sum((x - y) ** 2 for x, y in zip(a['rgb'], b['rgb'])) ** 0.5
    if abs(jump) > 0.35:
        kind = 'white' if jump > 0 else 'black'
        return kind, 0.4, f'切点前后亮度从 {a["luma"]:.2f} 跳到 {b["luma"]:.2f}，直接切会闪眼，用{TRANSITION_DESC[kind][0]}把跳变藏起来'
    if dist < 0.12:
        return 'dissolve', 0.5, f'前后两帧颜色很接近（差 {dist:.2f}），像同一场景，叠化最顺'
    kind = {'综艺': 'zoom-in', '紧张': 'zoom-in', '科技': 'push-left', '温柔': 'dissolve', '正式': 'dissolve', '复古': 'black'}.get(mood, 'dissolve')
    return kind, 0.5, f'前后亮度差 {abs(jump):.2f}、颜色差 {dist:.2f}，不用遮跳变；调子{mood}，用{TRANSITION_DESC[kind][0]}'

