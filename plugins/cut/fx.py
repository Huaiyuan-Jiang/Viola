"""转场、画面特效、特效模板：给 AI 看的名字、适用说明和挑选办法。
做法（怎么展开成关键帧、蒙版、纯色层）在 shell/cut/fx.js，预览和导出都走 model.js 的 flatten；这里只有数据和纯计算。
种类名单和 fx.js 对得上（有测试用 node 读 fx.js 核对）。"""

# ---------- 转场 ----------
# 名字: (中文名, 会动的属性（片段自己打了这几样关键帧时会被盖住）, 给 AI 的说明)
TRANSITION_DESC = {
    'wipe-left': ('向左擦除', (), '一条线从右往左扫过去，扫过的地方换成下一段，两段画面都不动。干净利落，换话题、换地点、讲解类、正式片都行；0.4 到 0.7 秒。'),
    'wipe-right': ('向右擦除', (), '线从左往右扫。时间往后、下一步、进度往前；0.4 到 0.7 秒。'),
    'wipe-up': ('向上擦除', (), '线从下往上扫。升起、揭晓、竖屏一条接一条；0.4 到 0.7 秒。'),
    'wipe-down': ('向下擦除', (), '线从上往下扫。落下、收尾、从天空到地面；0.4 到 0.7 秒。'),
    'wipe-diag': ('斜向擦除', (), '斜线从左上扫到右下，比横竖擦除活泼。旅行、vlog、换场；0.5 到 0.8 秒。'),
    'soft-wipe': ('柔边擦除', (), '边缘很虚的一大片从右下角抹过去，像光扫过。温柔、回忆、风景、慢节奏；0.8 到 1.5 秒。'),
    'iris-open': ('圆形展开', (), '下一段从画面中心一个圆扩开。聚焦到一个人或一件事、开始讲故事、童趣；0.5 到 0.9 秒。'),
    'iris-close': ('圆形收拢', (), '这一段缩成中心一个圆消失、露出下一段，老动画片的收尾味道。结束一段、搞笑、复古；0.5 到 0.9 秒。'),
    'box-open': ('方形展开', (), '下一段从中心一个小方框放大到全屏。科技、产品、揭晓答案、画中画感；0.4 到 0.7 秒。'),
    'barn-h': ('上下拉开', (), '下一段从中间一条横缝上下撑开，像拉开眼皮或幕布。醒来、开场、电影感；0.5 到 0.9 秒。'),
    'barn-v': ('左右拉开', (), '下一段从中间一条竖缝左右撑开，像开门。进门、揭幕、新章节；0.5 到 0.9 秒。'),
    'cover-left': ('向左覆盖', ('x',), '下一段从右边滑进来盖住这一段，这一段不动。翻页、下一张、清单一条接一条；0.3 到 0.6 秒。'),
    'cover-right': ('向右覆盖', ('x',), '下一段从左边滑进来盖住。回到上一个、对比另一方；0.3 到 0.6 秒。'),
    'cover-up': ('向上覆盖', ('y',), '下一段从下面滑上来盖住，像刷手机。竖屏短视频、一条接一条；0.3 到 0.5 秒。'),
    'cover-down': ('向下覆盖', ('y',), '下一段从上面落下来盖住。揭晓、通知弹下来、落地；0.3 到 0.6 秒。'),
    'uncover-left': ('向左揭开', ('x',), '这一段往左滑走，露出下面不动的下一段，像揭掉一张纸。前后对比、揭晓真相；0.4 到 0.7 秒。'),
    'uncover-right': ('向右揭开', ('x',), '这一段往右滑走露出下一段。对比、翻回去；0.4 到 0.7 秒。'),
    'pop-in': ('小窗弹出', ('scale',), '下一段从中心一个小窗弹大到全屏，带一点回弹。综艺、搞笑、反应镜头、弹出重点；0.4 到 0.6 秒。正式片别用。'),
    'whip-left': ('向左甩', ('x',), '像快速甩镜头，画面带模糊往左飞走、下一段甩进来。快节奏、卡点、动作、旅行转场；0.25 到 0.45 秒。'),
    'whip-right': ('向右甩', ('x',), '方向相反的甩镜头。和向左甩交替用更有节奏；0.25 到 0.45 秒。'),
    'flash-zoom': ('闪光推近', ('scale',), '冲向镜头、同时亮成一片白，下一段从亮光里落回来。燃、高能、爆点、卡点重拍；0.3 到 0.6 秒。'),
    'burn': ('曝光叠化', (), '两段叠化的同时整体过曝变亮再恢复，像胶片烧光。回忆、梦境、高光时刻、情绪片；0.6 到 1.2 秒。'),
    'blur': ('模糊叠化', (), '这一段变糊、下一段从糊变清，比叠化更柔。时间流逝、回忆、走神、温柔；0.5 到 1 秒。'),
    'zoom-blur': ('模糊推近', ('scale',), '推近同时变糊冲过去，速度感强。运动、游戏、紧张、进入一个新场景；0.3 到 0.6 秒。'),
}

ONLY_BETWEEN = ('转场只放在同一条画面轨上首尾相接的两段之间（写在前一段上）；片头第一段前面没有上一段，'
                '「开头加个转场」要用片头入场：cut style 集名 in-fade/in-zoom 片段（画面渐显、放大显现），或 cut fx 集名 blur-in/flash 片段（由糊变清、闪光）。')

# 按调子挑转场：每个调子几种，同一集里按切点前后画面的差别轮着用，不会一集全是同一种
MOOD_TRANS = {'综艺': ('pop-in', 'zoom-in', 'whip-left', 'cover-up'), '紧张': ('whip-left', 'zoom-blur', 'flash-zoom', 'black'),
              '科技': ('wipe-left', 'box-open', 'push-left', 'barn-v'), '温柔': ('dissolve', 'blur', 'soft-wipe', 'burn'),
              '正式': ('dissolve', 'wipe-right', 'wipe-left', 'black'), '复古': ('black', 'iris-close', 'burn', 'barn-h')}
LABEL = {'dissolve': '叠化', 'black': '闪黑', 'white': '闪白', 'push-left': '向左推', 'zoom-in': '推近'}


def pick_transition(a, b, mood):
    """a、b 是切点前一帧、后一帧量出来的数（luma、rgb）。回 (转场名, 秒数, 为什么)。"""
    jump = b['luma'] - a['luma']
    dist = sum((x - y) ** 2 for x, y in zip(a['rgb'], b['rgb'])) ** 0.5
    name = lambda k: TRANSITION_DESC[k][0] if k in TRANSITION_DESC else LABEL.get(k, k)
    if abs(jump) > 0.35:
        kind = ('flash-zoom' if mood in ('综艺', '紧张') else 'white') if jump > 0 else 'black'
        secs = 0.4
        return kind, secs, f'切点前后亮度从 {a["luma"]:.2f} 跳到 {b["luma"]:.2f}，直接切会闪眼，用{name(kind)}把跳变藏起来'
    if dist < 0.12:
        kind = 'blur' if mood == '温柔' else 'dissolve'
        return kind, 0.5, f'前后两帧颜色很接近（差 {dist:.2f}），像同一场景，{name(kind)}最顺'
    options = MOOD_TRANS.get(mood, ('dissolve', 'wipe-left', 'cover-left', 'iris-open'))
    kind = options[int(dist * 10 + abs(jump) * 20) % len(options)]
    secs = 0.35 if kind in ('whip-left', 'whip-right', 'cover-up', 'flash-zoom') else 0.8 if kind in ('soft-wipe', 'burn') else 0.5
    return kind, secs, f'前后亮度差 {abs(jump):.2f}、颜色差 {dist:.2f}，不用遮跳变；调子{mood}，用{name(kind)}'


# ---------- 画面特效 ----------
# 挂在画面片段上（effects 列表），作用在这一段画面上，转场时跟着一起走。名字: (中文名, 分类, 一下子的还是持续的, 给 AI 的说明)
EFFECT_DESC = {
    'shake': ('抖动', '动感', '持续', '画面快速乱抖，像镜头被撞或地震。爆点、打斗、尖叫、紧张、重音；常配 --len 0.5 只抖一下，整段抖会累。'),
    'heartbeat': ('心跳', '动感', '持续', '画面一下一下放大回弹，像心跳。紧张、心动、倒计时、悬疑等待；1 秒以上的镜头。'),
    'zoom-punch': ('冲击放大', '动感', '一下子', '开头猛地放大再落回，冲击感。卡点重拍、爆点、反转、亮出结果；默认 0.5 秒，配鼓点。'),
    'flash': ('闪光', '动感', '一下子', '开头闪一下白光。拍照、卡点、高光、回忆进来那一下；默认 0.45 秒。'),
    'strobe': ('频闪', '动感', '持续', '画面一明一暗地快速闪，像蹦迪灯光。音乐、舞蹈、派对、燃；别超过 2 秒，正式片别用。'),
    'glitch': ('信号故障', '动感', '持续', '画面横条错位、跳动，像信号坏了。科技、游戏、赛博、出错、反转；1 到 3 秒。'),
    'glow': ('柔光', '光影', '持续', '亮的地方发出柔和光晕，画面变梦幻。人像、婚礼、回忆、美食、温柔的情绪；亮一点的画面效果最明显。'),
    'light-leak': ('漏光', '光影', '持续', '一团暖橙色的光从左边漫过画面，像胶片漏光。vlog、旅行、日落、青春、温暖；2 秒以上。'),
    'bokeh': ('光斑', '光影', '持续', '几个虚化的光点在画面上慢慢飘。夜景、节日、浪漫、梦幻、氛围空镜。'),
    'film': ('胶片', '复古', '持续', '褪色、偏暖、有颗粒、轻微闪烁，像老胶片。回忆、复古、文艺、年代感。'),
    'bw': ('黑白', '复古', '持续', '变成黑白，对比稍强。回忆、过去、悲伤、严肃、纪实。'),
    'vhs': ('老录像', '复古', '持续', '偏色、颗粒、轻微抖，像老录像带。家庭录像、怀旧、搞笑复古、90 年代。'),
    'vignette': ('暗角', '复古', '持续', '四角压暗，把视线收到中间。电影感、人像、悬疑、情绪；暗的画面强度调低。'),
    'blur': ('模糊', '模糊', '持续', '整段画面变糊。当背景垫字、打码感、醉酒、梦境、看不清；配文字时强度 0.3 到 0.5。'),
    'blur-in': ('由糊变清', '模糊', '一下子', '开头从糊慢慢对焦变清楚。片头、醒来、揭晓、进入回忆；默认 0.9 秒。「开头加个好看的转场」可以用它。'),
    'split2': ('二分屏', '分屏', '持续', '同一画面左右各显示中间那一块。对比感、节奏感、音乐卡点；主体在画面中间时好看。'),
    'split3': ('三分屏', '分屏', '持续', '同一画面左中右三条。竖构图的主体、舞蹈、卡点、潮流感。'),
    'split4': ('四分屏', '分屏', '持续', '同一画面缩小排成田字格四份。卡点、综艺、热闹、监控感。'),
    'mirror': ('对称镜像', '分屏', '持续', '左半边照镜子翻到右半边，画面左右对称。建筑、风景、奇幻、魔性搞笑。'),
    'letterbox': ('宽银幕', '电影', '持续', '上下加黑边，像电影。电影感、片头、旅拍、情绪片；横屏用。'),
    # 补的 15 种（画面特效补到 30 种以上）
    'slow-zoom': ('缓慢推近', '动感', '持续', '整段慢慢放大，把视线往里带。风景空镜、照片、讲故事、情绪积累；图片配它就不是死图了，3 秒以上效果最好。'),
    'pull-back': ('缓慢拉远', '动感', '持续', '从放大的样子慢慢退回原样，像镜头往后撤。揭晓全貌、结尾、交代环境；3 秒以上。'),
    'swing': ('摇摆', '动感', '持续', '画面左右轻轻摆动，像船上或者喝醉。搞笑、眩晕、欢快的音乐、可爱的小动物；别用在正式片。'),
    'bounce': ('弹跳', '动感', '持续', '画面一蹦一蹦地上下跳。欢快、可爱、儿童、卡点、开心的反应镜头。'),
    'flicker': ('忽明忽暗', '动感', '持续', '画面像接触不良的灯一样突然变暗又亮回来。恐怖、悬疑、停电、诡异、紧张；和频闪不同，它是往暗里闪。'),
    'scan-line': ('扫描线', '动感', '持续', '一条亮线从上往下一遍遍扫过画面，像扫描仪、监控。科技、AI、数据、安检、赛博；1 秒以上。'),
    'ghost': ('重影', '光影', '持续', '画面旁边叠两层半透明的影子，像眼花、醉酒、回忆闪回。迷幻、梦境、音乐、晕眩；配快节奏会很乱，慢镜头最好看。'),
    'spotlight': ('聚光灯', '光影', '持续', '四周压暗，只留一圈亮的慢慢移动，像舞台追光。介绍人物、亮出重点、颁奖、悬念；主体在画面中间偏左右时用。'),
    'neon': ('霓虹光', '光影', '持续', '左上一团品红、右下一团青色的光在呼吸。夜景、赛博、酒吧、潮流、电竞；暗的画面最明显。'),
    'fade-black': ('渐暗', '光影', '持续', '画面慢慢暗下去直到几乎全黑。一段结束、片尾、情绪落下、时间过去；配 --from 秒 --len 秒 只在结尾那一两秒暗。'),
    'old-photo': ('老照片', '复古', '持续', '泛黄褪色、颗粒、暗角，像压箱底的老照片。爷爷奶奶、老家、历史、怀旧；比胶片更旧更黄。'),
    'split9': ('九宫格', '分屏', '持续', '同一画面缩小排成三行三列九份。卡点、热闹、潮流感、表情包；画面主体要大，太小的看不清。'),
    'split-v': ('上下分屏', '分屏', '持续', '画面中间那一条横着的部分上下各显示一份。竖屏、对比、节奏感；主体在画面中间时好看。'),
    'snow': ('飘雪', '自然', '持续', '白色的雪花从上往下慢慢飘。冬天、圣诞、新年、浪漫、安静的夜景；暗一点的画面雪更清楚。'),
    'frame-white': ('白边框', '边框', '持续', '画面四周加一圈白边，像相框、拍立得。照片墙、vlog、回忆、作品展示；强度越大边越粗。'),
}
TEMPLATE_DESC = {
    'tpl-hype': ('震撼冲击', '动感', ('zoom-punch', 'flash', 'shake'), '冲击放大、闪光、抖动一起来。高能片段、进球、爆点、燃的音乐重拍；放在 0.5 到 2 秒的镜头开头。'),
    'tpl-beat': ('卡点', '动感', ('flash', 'zoom-punch'), '闪光加冲击放大，干脆。音乐卡点、一镜一拍的快剪、变装。'),
    'tpl-game': ('游戏故障', '动感', ('glitch', 'shake', 'strobe'), '故障、抖动、频闪。游戏、电竞、赛博、科技翻车、搞笑出错。'),
    'tpl-memory': ('回忆', '情绪', ('film', 'glow', 'vignette'), '胶片、柔光、暗角。回忆、过去的照片、怀念、毕业、家人。'),
    'tpl-suspense': ('悬疑', '情绪', ('bw', 'vignette', 'heartbeat'), '黑白、重暗角、心跳。悬疑、恐怖、真相揭晓前、紧张等待。'),
    'tpl-dream': ('梦幻', '情绪', ('glow', 'bokeh', 'blur-in'), '柔光、光斑、由糊变清。梦境、浪漫、婚礼、童话、美好瞬间。'),
    'tpl-cinema': ('电影感', '电影', ('letterbox', 'vignette', 'film'), '宽银幕黑边、暗角、轻胶片。片头、旅拍、风景空镜、想要大片感。'),
    'tpl-retro': ('复古录像', '电影', ('vhs', 'vignette'), '老录像加暗角。家庭录像、怀旧、年代梗、搞笑回放。'),
    'tpl-vlog': ('清新日常', '日常', ('light-leak', 'glow'), '漏光加淡淡柔光，暖暖的。vlog、旅行、日常、美食、阳光天。'),
}
FX_USAGE = ('cut fx list [effect|tpl|all]（看全部特效、特效模板和适用说明）；'
            'cut fx 集名 pick 片段编号 [更多编号 …] [--mood 综艺|正式|温柔|科技|紧张|复古]（量这一段的画面，按画面和调子挑特效，只说不改）；'
            'cut fx 集名 auto 片段编号 … [--mood …]（量完直接加上挑中的）；'
            'cut fx 集名 特效名或模板名 [更多 …] 片段编号 [更多编号 …] [--amount 0到1] [--from 秒] [--len 秒] [--replace] [--why 为什么]（加指定的；none 去掉这几段的全部特效）')
FX_EXAMPLE = 'cut fx 第1集 tpl-hype c_ab12'


def fx_listing(which='all'):
    rows = []
    if which in ('effect', 'all'):
        rows.append(f'【画面特效】{len(EFFECT_DESC)} 种（加在画面片段上，作用在这一段画面上；强度 --amount 0 到 1，不写 0.5；'
                    '「一下子」的那几种默认只在片段开头做一下，--from 秒 挪到片段里别的时刻；同一段可以叠几种；'
                    '黑白、暗角、胶片、老录像改的是整段颜色，不认 --from、--len）')
        rows += [f'- {n} {lab}（{grp}，{kind}）：{d}' for n, (lab, grp, kind, d) in EFFECT_DESC.items()]
    if which in ('tpl', 'all'):
        rows.append(f'【特效模板】{len(TEMPLATE_DESC)} 套（几种特效配好的一套，加上以后剪辑页里还能一个个改、删；--amount 让整套一起变强变弱，0.5 是原样）')
        rows += [f'- {n} {lab}（{grp}，含 {"、".join(EFFECT_DESC[e][0] for e in parts)}）：{d}' for n, (lab, grp, parts, d) in TEMPLATE_DESC.items()]
    if not rows:
        raise ValueError('cut fx list 后面写 effect、tpl 或 all。')
    return '\n'.join(rows)


# 模板里每一种的强度（和 shell/cut/fx.js 的 TEMPLATES 一样，test_fx.py 核对）
TEMPLATE_AMOUNT = {'tpl-hype': (0.7, 0.6, 0.45), 'tpl-beat': (0.7, 0.5), 'tpl-game': (0.6, 0.3, 0.3), 'tpl-memory': (0.55, 0.4, 0.5),
                   'tpl-suspense': (0.6, 0.75, 0.4), 'tpl-dream': (0.65, 0.5, 0.6), 'tpl-cinema': (0.5, 0.4, 0.25), 'tpl-retro': (0.6, 0.45),
                   'tpl-vlog': (0.45, 0.25)}
TEMPLATE_LEN = {'tpl-hype': {'shake': 0.6}}   # 燃向里的抖动只抖开头一下


# 调色类：改的是整段的颜色（shell/cut/fx.js 里写进片段的调色字段），--from/--len 管不到
GRADE_ONLY = ('bw', 'vignette', 'film', 'vhs')


def expand(names, amount=None, frm=None, ln=None):
    """特效名、模板名 → effects 列表（模板展开成它那几种）。
    模板写了 amount：按 amount/0.5 放大或缩小模板里每一种的强度（0.5 照模板原样，0.3 整体弱一些）。"""
    out = []
    for n in names:
        if n in TEMPLATE_DESC:
            k_amt = 1 if amount is None else amount / 0.5
            out += [dict(kind=k, amount=round(min(1.0, a * k_amt), 3), **({'len': TEMPLATE_LEN[n][k]} if k in TEMPLATE_LEN.get(n, {}) else {})) for k, a in zip(TEMPLATE_DESC[n][2], TEMPLATE_AMOUNT[n])]
        elif n in EFFECT_DESC:
            e = dict(kind=n)
            if amount is not None:
                e['amount'] = amount
            out.append(e)
        else:
            raise ValueError(f'没有叫 {n} 的特效或模板。用 cut fx list 看全部名字。')
    if frm or ln:
        whole = sorted({EFFECT_DESC[e['kind']][0] for e in out if e['kind'] in GRADE_ONLY})
        if whole:
            raise ValueError(f'{"、".join(whole)}改的是整段的颜色，--from、--len 管不到。只要加在一截上，先用 cut split 在那一截两头切开，再对切出来的那段加（不写 --from、--len）。')
    for e in out:
        if frm:
            e['from'] = frm
        if ln:
            e['len'] = ln
        if e.get('amount') == 0.5:
            e.pop('amount')
    return out


def apply(clip, names, amount=None, frm=None, ln=None, replace=False):
    """回加好特效的新片段。replace：换掉原有的；不然接在后面（同一种已有的换成新的）。"""
    new = dict(clip)
    if names == ['none']:
        new.pop('effects', None)
        return new
    add = expand(names, amount, frm, ln)
    old = [] if replace else [e for e in clip.get('effects') or [] if e.get('kind') not in {x['kind'] for x in add}]
    effects = (old + add)[-8:]
    new['effects'] = effects
    return new


def pick_effects(m, mood, dur):
    """m 是量出来的画面（luma 亮度、sat 饱和度等），mood 调子，dur 片段长。回 (模板名或特效名, 为什么)。"""
    luma, sat = m.get('luma', 0.5), m.get('sat', 0.3)
    if mood in ('综艺',):
        k = 'tpl-beat' if dur < 1.5 else 'tpl-hype'
        why = f'调子综艺，片段 {dur:g} 秒，' + ('短镜头用卡点的闪光加冲击放大' if dur < 1.5 else '用震撼冲击，冲击放大加闪光加一下抖动')
    elif mood == '紧张':
        k, why = 'tpl-suspense', '调子紧张，用黑白、重暗角加心跳'
    elif mood == '科技':
        k, why = 'tpl-game', '调子科技，用故障加轻微抖动'
    elif mood == '复古':
        k, why = ('film', '调子复古、画面本来颜色就淡，只加胶片') if sat < 0.15 else ('tpl-retro', '调子复古，用老录像加暗角')
    elif mood == '温柔':
        k, why = ('tpl-dream', f'调子温柔、画面偏亮（亮度 {luma:.2f}），柔光加光斑更梦幻') if luma > 0.45 else ('tpl-memory', f'调子温柔、画面偏暗（亮度 {luma:.2f}），用回忆：胶片、柔光、暗角')
    else:   # 正式或没猜出来
        k, why = ('tpl-cinema', '调子正式，用电影感：上下黑边、暗角、轻胶片') if dur >= 2 else ('vignette', '调子正式、镜头短，只加一点暗角')
    if luma < 0.22 and k in ('tpl-suspense', 'tpl-cinema', 'tpl-memory', 'vignette'):
        why += f'；画面已经很暗（亮度 {luma:.2f}），暗角会把四角压黑，可以加 --amount 0.3 减弱'
    return k, why


# ---------- 剪辑页的小预览（shell/cut/fx-thumb.js）要的演示片段 ----------
# 每种动画套到一个样例片段上，交回套好的片段（关键帧、渐显渐隐、文字样式）；剪辑页拿去用真播放器画会动的小方块。
# 动画名单从 looks.LIB 现读，别处新加的入场、出场、循环、花字也会自动有预览。
DEMO_VIDEO = dict(id='demo', start=0, media='a.png', x=0, y=0, scale=0.62, rotation=0, opacity=1, speed=1, volume=0, **{'in': 0})
DEMO_TEXT = dict(id='demo', start=0, text='小薇', size=26, color='#ffffff', stroke_color='#000000', stroke_width=0.3, bold=True, x=0, y=0, scale=1, rotation=0, opacity=1)
QUICK = (('push', '慢推'), ('pull', '慢拉'), ('pop', '弹入'), ('punch', '强调'), ('rise', '上浮'), ('fade', '渐显渐隐'))


def demos():
    from . import looks, presets
    out = dict(anim={}, quick={})
    for kind, base in (('video', DEMO_VIDEO), ('text', DEMO_TEXT)):
        for n, s in looks.LIB.items():
            part = s['part']
            if part not in ('in', 'out', 'loop', 'art') or (part == 'art' and kind == 'video') or (kind == 'text' and s.get('clip_only')):
                continue
            dur = 2.4 if part in ('loop', 'art') else 1.4
            try:
                clip, _ = looks.apply(kind, dict(base, duration=dur), [n])
            except (ValueError, KeyError, TypeError):
                continue
            out['anim'][f'{kind}:{n}'] = dict(name=n, label=s['label'], part=part, kind=kind, clip=clip)
    # 文字模板（主字加副字几层）和关键词高亮，只给文字
    for n, s in looks.LIB.items():
        try:
            if s['part'] == 'tpl':
                layers = [('text', dict(DEMO_TEXT, id=f'demo{i}', text=t, duration=2.4)) for i, t in enumerate(('小薇', '剪辑小助手')[:len(s['parts'])])]
                clips, _ = looks.apply_template(n, layers, dict(width=256, height=160))
                out['anim'][f'text:{n}'] = dict(name=n, label=s['label'], part='tpl', kind='text', clips=clips)
            elif s['part'] == 'key':
                clip, hit = looks.apply_key('text', dict(DEMO_TEXT, text='小薇剪辑', duration=1.6), n, ['剪辑'])
                if hit:
                    out['anim'][f'text:{n}'] = dict(name=n, label=s['label'], part='key', kind='text', clip=clip)
        except (ValueError, KeyError, TypeError):
            continue
    for style, label in QUICK:
        try:
            out['quick'][style] = dict(label=label, clip=presets.preset('video', dict(DEMO_VIDEO, duration=1.6), style))
        except (ValueError, KeyError, TypeError):
            pass
    return out
