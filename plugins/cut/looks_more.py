"""预设库补充：文字和画面的入场、出场、循环各补到 30 种以上，画面另有蒙版擦入擦出；花字补到 50 种以上；文字模板补到 30 套以上并分组。
每一种都只用时间线里已有的属性（x、y、scale、rotation、opacity 关键帧，渐显渐隐，文字样式和 fx，画面的蒙版关键帧），剪辑页能逐项改，预览和导出算同一份。
做不出来的（逐字打字机、模糊、扫光、翻转、变色）不起这些名字。
每种带 mood（适合的调子，pick 按它挑）和一句写给 AI 的说明；模板和花字带 group（分组，list 和搜索按它分）。"""

# ---------- 调子：已有的那批补上 mood，新加的自己带 ----------
OLD_MOOD = {
    'in-fade': ('正式', '温柔', '复古'), 'in-rise': ('正式', '温柔', '科技'), 'in-drop': ('正式', '复古'), 'in-left': ('正式', '科技'),
    'in-right': ('正式', '科技'), 'in-pop': ('综艺',), 'in-slam': ('综艺', '紧张'), 'in-zoom': ('正式', '温柔', '复古'),
    'in-spin': ('综艺',), 'in-swing': ('复古', '综艺'), 'in-bounce': ('综艺', '温柔'), 'in-elastic': ('综艺', '温柔'),
    'in-shake': ('紧张',), 'in-tilt': ('温柔', '综艺'), 'in-settle': ('正式', '温柔', '科技'),
    'out-fade': ('正式', '温柔', '复古'), 'out-sink': ('正式', '温柔'), 'out-float': ('温柔',), 'out-left': ('正式', '科技'),
    'out-right': ('正式', '科技'), 'out-shrink': ('综艺',), 'out-zoom': ('正式', '科技', '综艺'), 'out-spin': ('综艺',),
    'out-drop': ('综艺', '紧张'), 'out-blink': ('科技', '紧张'),
    'loop-pulse': ('正式', '温柔', '科技'), 'loop-float': ('温柔',), 'loop-sway': ('综艺', '温柔'), 'loop-shake': ('紧张',),
    'loop-heartbeat': ('综艺', '紧张'), 'loop-blink': ('科技', '紧张'), 'loop-hop': ('综艺',), 'loop-tick': ('综艺', '科技'),
    'loop-drift': ('正式', '温柔', '复古'), 'loop-spin': ('综艺',),
}
OLD_PAIR = {'in-rise': 'out-sink', 'in-pop': 'out-shrink', 'in-spin': 'out-spin', 'in-left': 'out-left', 'in-right': 'out-right',
            'in-zoom': 'out-zoom', 'in-fade': 'out-fade', 'in-drop': 'out-float', 'in-slam': 'out-zoom', 'in-shake': 'out-blink',
            'in-bounce': 'out-drop', 'in-elastic': 'out-shrink', 'in-swing': 'out-fade', 'in-tilt': 'out-tilt', 'in-settle': 'out-zoom'}

S = dict(综=('综艺',), 正=('正式',), 温=('温柔',), 科=('科技',), 紧=('紧张',), 复=('复古',))


def m(*keys):
    return tuple(x for k in keys for x in S[k])


def j(*pts):
    """抖动一类：(几成, 值) 全用直线。"""
    return [(f, v, '') for f, v in pts]


# ---------- 入场 ----------
ENTER = {
    'in-overshoot': dict(label='冲上回弹', len=0.5, alpha=0.3, energy=3, mood=m('综', '科'), pair='out-shoot',
                         props=dict(y=[(0, -0.15, 'out'), (0.65, 0.02, 'in_out'), (1, 0, '')]),
                         desc='从下面冲上来、略过头再落回，有弹性。数据、结论、「来了」这类有劲的短句；0.4 到 0.6 秒。'),
    'in-whip-left': dict(label='从左甩入', len=0.35, alpha=0.2, energy=4, mood=m('综', '紧'), dist=True, pair='out-whip-left',
                         props=dict(x=[(0, -1, 'out'), (0.7, 0.06, 'in_out'), (1, 0, '')]),
                         desc='从左边很快甩进来、冲过一点再弹回，比从左滑入猛。快节奏剪辑、卡点、清单一条接一条；0.25 到 0.4 秒。'),
    'in-whip-right': dict(label='从右甩入', len=0.35, alpha=0.2, energy=4, mood=m('综', '紧'), dist=True, pair='out-whip-right',
                          props=dict(x=[(0, 1, 'out'), (0.7, -0.06, 'in_out'), (1, 0, '')]),
                          desc='从右边很快甩进来再弹回。和从左甩入成对，用在对比、你一句我一句；0.25 到 0.4 秒。'),
    'in-diag': dict(label='斜着飞入', len=0.5, alpha=0.4, energy=2, mood=m('综', '温'), dist=True, pair='out-diag',
                    props=dict(x=[(0, -0.8, 'out'), (1, 0, '')], y=[(0, -0.12, 'out'), (1, 0, '')], rotation=[(0, -8, 'out'), (1, 0, '')]),
                    desc='从左下角斜着飞进来、边飞边摆正。vlog 小标题、旅行地名、轻快的转折；0.4 到 0.6 秒。'),
    'in-roll': dict(label='滚入', len=0.7, alpha=0.3, energy=3, mood=m('综'), dist=True, pair='out-roll',
                    props=dict(x=[(0, -1, 'out'), (1, 0, '')], rotation=[(0, -360, 'out'), (1, 0, '')]),
                    desc='像轮子一样从左边滚进来停住。圆形贴纸、徽章、球、表情最合适；字也行，但要是一两个字的短字；0.5 到 0.8 秒。'),
    'in-flicker': dict(label='通电闪亮', len=0.5, alpha=0, energy=3, mood=m('科', '紧'), pair='out-blink',
                       props=dict(opacity=j((0, 0), (0.15, 1), (0.25, 0.1), (0.4, 0.9), (0.5, 0.2), (0.7, 1), (0.8, 0.6), (1, 1))),
                       desc='像霓虹灯通电一样闪几下才亮稳。夜景、霓虹、科技、悬疑、恐怖片的字；0.4 到 0.6 秒。'),
    'in-glitch': dict(label='故障闪入', len=0.4, alpha=0, energy=4, mood=m('科', '紧'), pair='out-glitch',
                      props=dict(x=j((0, 0.04), (0.15, -0.03), (0.3, 0.02), (0.45, -0.015), (0.6, 0.008), (1, 0)),
                                 opacity=j((0, 0), (0.1, 1), (0.2, 0.3), (0.35, 1), (0.5, 0.5), (0.65, 1), (1, 1))),
                      desc='左右乱跳加忽明忽暗，像信号故障。赛博、游戏、AI、科技测评、反转；0.3 到 0.45 秒。'),
    'in-stamp': dict(label='盖章', len=0.45, alpha=0.15, energy=4, mood=m('综', '复'), pair='out-zoom',
                     props=dict(scale=[(0, 1.9, 'in'), (0.55, 0.92, 'out'), (0.75, 1.03, 'in_out'), (1, 1, '')],
                                rotation=[(0, 14, 'in'), (0.55, -3, 'out'), (1, 0, '')]),
                     desc='歪着从大往下一盖，像盖章。「已认证」「推荐」、价格、评分、印章标签；配一声「咚」；0.35 到 0.5 秒。'),
    'in-unfold': dict(label='从一点长出', len=0.5, alpha=0.3, energy=2, mood=m('正', '科'), pair='out-unfold',
                      props=dict(scale=[(0, 0.02, 'in_out'), (1, 1, '')]),
                      desc='从中间一个点匀匀地长到原大，不过头，干净利落。数据卡、图标、科技说明、极简标题；0.4 到 0.6 秒。'),
    'in-hang': dict(label='挂牌荡下', len=0.9, alpha=0.2, energy=2, mood=m('复', '温'), pair='out-hang',
                    props=dict(y=[(0, 0.15, 'out'), (0.3, 0, '')],
                               rotation=[(0, 24, 'out'), (0.3, -14, 'in_out'), (0.55, 8, 'in_out'), (0.78, -3, 'in_out'), (1, 0, '')]),
                    desc='像挂在钉子上的木牌掉下来荡几下停住，比摆入幅度大。店名、菜名、手账标签、营业中；0.8 到 1 秒。'),
    'in-jump': dict(label='跳上来', len=0.6, alpha=0.2, energy=3, mood=m('综'), pair='out-jump',
                    props=dict(y=[(0, -0.12, 'out'), (0.45, 0.05, 'in'), (0.8, 0, 'out'), (0.9, 0.01, 'in'), (1, 0, '')]),
                    desc='从下面跳起来再落稳，像蹦上台。萌宠、儿童、开心的反应字、「到我了」；0.5 到 0.7 秒。'),
    'in-drift-left': dict(label='从左漂入', len=1.0, alpha=1.0, energy=1, mood=m('正', '温'), pair='out-drift-right',
                          props=dict(x=[(0, -0.06, 'out'), (1, 0, '')]),
                          desc='一边慢慢显出来一边往右挪一小段，像电影片头的字。纪录片、情绪句、片名、引文；0.8 到 1.2 秒。'),
    'in-drift-right': dict(label='从右漂入', len=1.0, alpha=1.0, energy=1, mood=m('正', '温'), pair='out-drift-left',
                           props=dict(x=[(0, 0.06, 'out'), (1, 0, '')]),
                           desc='一边慢慢显出来一边往左挪一小段。和从左漂入成对，右对齐的字、画面右边空着时用；0.8 到 1.2 秒。'),
    'in-deep': dict(label='从深处飞来', len=0.6, alpha=0.5, energy=3, mood=m('科', '综'), pair='out-far',
                    props=dict(scale=[(0, 0.05, 'out'), (0.8, 1.08, 'in_out'), (1, 1, '')], y=[(0, 0.06, 'out'), (1, 0, '')]),
                    desc='从画面深处一个小点飞到眼前，冲一点再停。大数字、排名、开箱揭晓、游戏标题；0.5 到 0.7 秒。'),
    'in-tumble': dict(label='翻滚落下', len=0.7, alpha=0.3, energy=3, mood=m('综'), pair='out-tumble',
                      props=dict(y=[(0, 0.35, 'in'), (0.7, 0, 'out'), (0.85, 0.02, 'in'), (1, 0, '')], rotation=[(0, -200, 'out'), (0.7, 0, '')]),
                      desc='翻着跟头从上面掉下来落地。搞笑、整活、游戏、表情贴纸；短字用；0.6 到 0.8 秒。'),
    'in-leaf': dict(label='落叶飘下', len=1.1, alpha=0.5, energy=1, mood=m('温', '复'), pair='out-leaf',
                    props=dict(y=[(0, 0.16, 'in_out'), (1, 0, '')],
                               x=[(0, -0.03, 'in_out'), (0.35, 0.025, 'in_out'), (0.7, -0.012, 'in_out'), (1, 0, '')],
                               rotation=[(0, -10, 'in_out'), (0.35, 7, 'in_out'), (0.7, -3, 'in_out'), (1, 0, '')]),
                    desc='像一片叶子左右飘着落下来。秋天、诗句、温柔的旁白、古风；1 秒左右，别配快音乐。'),
    'in-swoop-left': dict(label='弧线划入（左）', len=0.6, alpha=0.3, energy=2, mood=m('综', '温'), dist=True, pair='out-swoop-right',
                          props=dict(x=[(0, -0.9, 'out'), (1, 0, '')], y=[(0, -0.2, 'in'), (1, 0, '')]),
                          desc='从左下划一道弧线进来，比直线滑入灵动。旅行、运动、vlog 标题；0.5 到 0.7 秒。'),
    'in-swoop-right': dict(label='弧线划入（右）', len=0.6, alpha=0.3, energy=2, mood=m('综', '温'), dist=True, pair='out-swoop-left',
                           props=dict(x=[(0, 0.9, 'out'), (1, 0, '')], y=[(0, -0.2, 'in'), (1, 0, '')]),
                           desc='从右下划弧线进来。和弧线划入（左）成对，画面右边空着时用；0.5 到 0.7 秒。'),
    'in-bubble': dict(label='气泡浮起', len=0.6, alpha=0.4, energy=2, mood=m('温', '综'), pair='out-bubble',
                      props=dict(y=[(0, -0.1, 'out'), (1, 0, '')], scale=[(0, 0.3, 'out'), (0.7, 1.08, 'in_out'), (1, 1, '')]),
                      desc='像泡泡一样一边变大一边浮上来。对话框、心里话、可爱提示、美妆种草；0.5 到 0.7 秒。'),
    'in-quake': dict(label='重砸震地', len=0.55, alpha=0.2, energy=4, mood=m('紧', '综'), pair='out-shake',
                     props=dict(y=[(0, 0.25, 'in'), (0.45, 0, '')],
                                x=j((0, 0), (0.45, 0), (0.55, 0.02), (0.65, -0.016), (0.75, 0.01), (0.85, -0.005), (1, 0))),
                     desc='重重砸下来、落地震几下。「重磅」「炸了」、警告、大反转；配低音鼓；0.45 到 0.6 秒。'),
}

# 画面专用：蒙版擦入擦出（只动蒙版，画面本身不挪不缩，整屏画面用也不露黑边）。值是蒙版的绝对位置，不按片段原来的数算。
def wipe(side, show):
    """side 是从哪边擦（left、right、up、down、h、v、box、soft）；show=True 擦出画面（入场），False 擦掉画面（出场）。
    蒙版 y 是 0 顶、1 底。擦出时露出的那条从起点那边长出来；擦掉时剩下的那条往名字说的方向收（向上擦掉最后剩在顶上）。"""
    edge = {'left': 0.005, 'soft': 0.005, 'right': 0.995, 'down': 0.005, 'up': 0.995}
    if not show:
        edge.update(up=0.005, down=0.995)
    a, z = (edge[side], 0.5) if side in edge else (None, None)
    c0 = 'out' if show else 'in'
    p = {}
    small, full = 0.01, 1.0

    def rows(lo, hi):
        return [(0, lo, c0), (1, hi, '')] if show else [(0, hi, c0), (1, lo, '')]
    if side in ('left', 'right', 'soft'):
        p['mask.x'], p['mask.w'] = rows(a, z), rows(small, full)
    elif side in ('up', 'down'):
        p['mask.y'], p['mask.h'] = rows(a, z), rows(small, full)
    elif side == 'h':
        p['mask.w'] = rows(small, full)
    elif side == 'v':
        p['mask.h'] = rows(small, full)
    else:
        p['mask.w'], p['mask.h'] = rows(small, full), rows(small, full)
    if side == 'soft':
        p['mask.feather'] = [(0, 0.5, c0), (1, 0, '')] if show else [(0, 0, c0), (1, 0.5, '')]
    return p


WIPE_WORDS = dict(left=('从左擦出', '从左往右擦出来，像拉开一张纸。换场景、前后对比、地图路线；整屏画面也不露黑边；0.4 到 0.7 秒。',
                        '向左擦掉', '从右往左擦掉，露出下面的画面或底色。和从左擦出成对；整屏画面也不露黑边；0.4 到 0.7 秒。'),
                  right=('从右擦出', '从右往左擦出来。倒叙、回到前面、右边先有东西；整屏画面也不露黑边；0.4 到 0.7 秒。',
                         '向右擦掉', '从左往右擦掉。和从右擦出成对；整屏画面也不露黑边；0.4 到 0.7 秒。'),
                  up=('从下往上擦出', '从下往上擦出来，像幕布升起。揭晓、开场、从地面到天空的镜头；整屏画面也不露黑边；0.4 到 0.7 秒。',
                      '向上擦掉', '从下往上收掉，像幕布落下的反方向。段落结束、切到下一段；整屏画面也不露黑边；0.4 到 0.7 秒。'),
                  down=('从上往下擦出', '从上往下擦出来，像卷帘放下。新闻、清单、从天空摇到地面；整屏画面也不露黑边；0.4 到 0.7 秒。',
                        '向下擦掉', '从上往下收掉。和从上往下擦出成对；整屏画面也不露黑边；0.4 到 0.7 秒。'),
                  h=('左右拉开', '从中间一条竖线向左右拉开，像开门。开场、揭晓、产品亮相；整屏画面也不露黑边；0.5 到 0.8 秒。',
                     '左右合上', '从两边往中间合上，像关门。结尾、谢幕、段落结束；整屏画面也不露黑边；0.5 到 0.8 秒。'),
                  v=('上下拉开', '从中间一条横线向上下拉开，像睁眼、宽银幕。电影感开场、回忆、梦醒；整屏画面也不露黑边；0.5 到 0.8 秒。',
                     '上下合上', '从上下往中间合上，像闭眼。回忆结束、睡着、电影感收尾；整屏画面也不露黑边；0.5 到 0.8 秒。'),
                  box=('方框展开', '从中间一个小方块向四周放大露出整幅画面。画中画出现、开箱、聚焦到一个画面；整屏画面也不露黑边；0.4 到 0.7 秒。',
                       '方框收起', '缩成中间一个小方块消失。画中画退场、收尾；整屏画面也不露黑边；0.4 到 0.7 秒。'),
                  soft=('柔边擦出', '带一圈虚边从左往右擦出来，比硬边擦柔和。情绪片、回忆、风景换场；整屏画面也不露黑边；0.6 到 1 秒。',
                        '柔边擦掉', '带虚边擦掉。和柔边擦出成对，情绪片、回忆、风景收尾；整屏画面也不露黑边；0.6 到 1 秒。'))
WIPE_MOOD = dict(left=m('正', '科'), right=m('正', '科'), up=m('正', '综'), down=m('正', '科'), h=m('综', '科', '正'), v=m('正', '温', '复'),
                 box=m('科', '综'), soft=m('温', '复'))
WIPE_LEN = dict(h=0.6, v=0.6, soft=0.8)

for _side, (_li, _di, _lo, _do) in WIPE_WORDS.items():
    ENTER[f'in-wipe-{_side}'] = dict(label=_li, len=WIPE_LEN.get(_side, 0.5), alpha=0.15, energy=2, mood=WIPE_MOOD[_side], props=wipe(_side, True),
                                     mask=True, clip_only=True, pair=f'out-wipe-{_side}', desc=_di)

# ---------- 出场 ----------
EXIT = {
    'out-shoot': dict(label='弹射飞走', len=0.45, alpha=0.5, energy=3, mood=m('综', '科'),
                      props=dict(y=[(0, 0, 'in_out'), (0.3, -0.03, 'in'), (1, 0.4, '')]),
                      desc='先往下蹲一下再往上射出去。说完结论、「冲」、转到下一个话题；0.35 到 0.5 秒。'),
    'out-whip-left': dict(label='向左甩出', len=0.35, alpha=0.2, energy=4, mood=m('综', '紧'), dist=True,
                          props=dict(x=[(0, 0, 'in_out'), (0.3, 0.06, 'in'), (1, -1, '')]),
                          desc='往右蓄一下力再很快甩出左边。快节奏、卡点、清单翻过去；0.25 到 0.4 秒。'),
    'out-whip-right': dict(label='向右甩出', len=0.35, alpha=0.2, energy=4, mood=m('综', '紧'), dist=True,
                           props=dict(x=[(0, 0, 'in_out'), (0.3, -0.06, 'in'), (1, 1, '')]),
                           desc='往左蓄一下力再甩出右边。和向左甩出成对；0.25 到 0.4 秒。'),
    'out-diag': dict(label='斜着飞出', len=0.5, alpha=0.4, energy=2, mood=m('综', '温'), dist=True,
                     props=dict(x=[(0, 0, 'in'), (1, 0.8, '')], y=[(0, 0, 'in'), (1, 0.12, '')], rotation=[(0, 0, 'in'), (1, 8, '')]),
                     desc='往右上角斜着飞走、边飞边歪。和斜着飞入成对，vlog、轻快的段落收尾；0.4 到 0.6 秒。'),
    'out-roll': dict(label='滚出', len=0.7, alpha=0.3, energy=3, mood=m('综'), dist=True,
                     props=dict(x=[(0, 0, 'in'), (1, 1, '')], rotation=[(0, 0, 'in'), (1, 360, '')]),
                     desc='像轮子一样往右滚出去。圆形贴纸、徽章、表情；和滚入成对；0.5 到 0.8 秒。'),
    'out-glitch': dict(label='故障消失', len=0.4, alpha=0, energy=4, mood=m('科', '紧'),
                       props=dict(x=j((0, 0), (0.3, 0.02), (0.45, -0.03), (0.6, 0.025), (0.75, -0.04), (1, 0.05)),
                                  opacity=j((0, 1), (0.3, 0.5), (0.4, 1), (0.55, 0.3), (0.7, 0.8), (0.85, 0.1), (1, 0))),
                       desc='乱跳加忽明忽暗着没了，像信号断掉，比闪没更乱。赛博、游戏、AI、科技；0.3 到 0.45 秒。'),
    'out-tumble': dict(label='翻滚掉落', len=0.6, alpha=0.4, energy=3, mood=m('综'),
                       props=dict(y=[(0, 0, 'in'), (1, -0.45, '')], rotation=[(0, 0, 'in'), (1, 150, '')]),
                       desc='翻着跟头往下掉出画面。搞笑、失败、「翻车了」、表情贴纸；0.5 到 0.7 秒。'),
    'out-swoop-left': dict(label='弧线划出（左）', len=0.6, alpha=0.3, energy=2, mood=m('综', '温'), dist=True,
                           props=dict(x=[(0, 0, 'in'), (1, -0.9, '')], y=[(0, 0, 'out'), (1, 0.2, '')]),
                           desc='往左上划一道弧线出去。旅行、运动、vlog；和弧线划入（右）接着用像一路穿过画面；0.5 到 0.7 秒。'),
    'out-swoop-right': dict(label='弧线划出（右）', len=0.6, alpha=0.3, energy=2, mood=m('综', '温'), dist=True,
                            props=dict(x=[(0, 0, 'in'), (1, 0.9, '')], y=[(0, 0, 'out'), (1, 0.2, '')]),
                            desc='往右上划弧线出去。和弧线划入（左）接着用；0.5 到 0.7 秒。'),
    'out-pop': dict(label='气球爆掉', len=0.25, alpha=0.4, energy=4, mood=m('综', '紧'),
                    props=dict(scale=[(0, 1, 'in_out'), (0.35, 0.9, 'in'), (1, 1.4, '')]),
                    desc='先缩一下再「噗」地胀开消失，很短。笑点、吐槽、价格、贴纸退场；0.2 到 0.3 秒。'),
    'out-far': dict(label='飞向远处', len=0.6, alpha=0.5, energy=2, mood=m('科', '温'),
                    props=dict(scale=[(0, 1, 'in'), (1, 0.06, '')], y=[(0, 0, 'in'), (1, 0.08, '')]),
                    desc='往画面深处越飞越小直到看不见。和从深处飞来成对；梦想、远方、「下期见」；0.5 到 0.7 秒。'),
    'out-leaf': dict(label='落叶飘走', len=1.1, alpha=0.6, energy=1, mood=m('温', '复'),
                     props=dict(y=[(0, 0, 'in_out'), (1, -0.16, '')],
                                x=[(0, 0, 'in_out'), (0.35, 0.025, 'in_out'), (0.7, -0.02, 'in_out'), (1, 0.03, '')],
                                rotation=[(0, 0, 'in_out'), (0.35, 7, 'in_out'), (0.7, -5, 'in_out'), (1, 10, '')]),
                     desc='像叶子一样左右飘着往下落走。和落叶飘下成对；秋天、诗句、温柔收尾；1 秒左右。'),
    'out-hang': dict(label='挂牌掉落', len=0.7, alpha=0.3, energy=3, mood=m('复', '综'),
                     props=dict(rotation=[(0, 0, 'in_out'), (0.4, 22, 'in'), (1, 40, '')], y=[(0, 0, ''), (0.4, 0, 'in'), (1, -0.4, '')]),
                     desc='像牌子一边的钉子掉了，先歪下来再整个掉下去。和挂牌荡下成对；店名、「打烊」「售罄」；0.6 到 0.8 秒。'),
    'out-shake': dict(label='抖没', len=0.45, alpha=0.4, energy=4, mood=m('紧'),
                      props=dict(x=j((0, 0), (0.1, 0.02), (0.2, -0.02), (0.3, 0.016), (0.4, -0.014), (0.5, 0.01), (0.6, -0.008), (0.7, 0.005), (0.8, -0.003), (1, 0))),
                      desc='抖着抖着淡掉。和抖入、重砸震地成对；紧张、害怕、警告收尾；0.35 到 0.5 秒。'),
    'out-unfold': dict(label='收成一点', len=0.45, alpha=0.3, energy=2, mood=m('正', '科'),
                       props=dict(scale=[(0, 1, 'in_out'), (1, 0.02, '')]),
                       desc='匀匀地缩成中间一个点，不鼓不弹。和从一点长出成对；数据卡、极简标题、科技说明；0.35 到 0.5 秒。'),
    'out-drift-left': dict(label='向左漂走', len=1.0, alpha=1.0, energy=1, mood=m('正', '温'),
                           props=dict(x=[(0, 0, 'in'), (1, -0.06, '')]),
                           desc='一边慢慢淡掉一边往左挪一小段，电影片头的收法。纪录片、情绪句、片名；0.8 到 1.2 秒。'),
    'out-drift-right': dict(label='向右漂走', len=1.0, alpha=1.0, energy=1, mood=m('正', '温'),
                            props=dict(x=[(0, 0, 'in'), (1, 0.06, '')]),
                            desc='一边慢慢淡掉一边往右挪一小段。接在从左漂入后面，字一路往右走不回头；0.8 到 1.2 秒。'),
    'out-jump': dict(label='跳走', len=0.55, alpha=0.4, energy=3, mood=m('综'),
                     props=dict(y=[(0, 0, 'out'), (0.35, 0.06, 'in'), (1, -0.4, '')]),
                     desc='往上一跳再掉出画面。和跳上来成对；萌宠、儿童、开心的收尾；0.45 到 0.6 秒。'),
    'out-tilt': dict(label='歪着沉下', len=0.45, alpha=0.7, energy=2, mood=m('温', '综'),
                     props=dict(y=[(0, 0, 'in'), (1, -0.06, '')], rotation=[(0, 0, 'in'), (1, -8, '')]),
                     desc='一边歪一点一边往下沉着淡掉。和斜着升起成对；vlog、日常小标签收尾；0.35 到 0.5 秒。'),
    'out-bubble': dict(label='气泡飘走', len=0.6, alpha=0.6, energy=2, mood=m('温', '综'),
                       props=dict(y=[(0, 0, 'in'), (1, 0.12, '')], scale=[(0, 1, 'in'), (1, 1.15, '')]),
                       desc='像泡泡一样一边变大一边往上飘淡。和气泡浮起成对；对话框、心里话、可爱提示；0.5 到 0.7 秒。'),
    'out-quake': dict(label='猛抖下坠', len=0.6, alpha=0.4, energy=4, mood=m('紧', '综'),
                      props=dict(x=j((0, 0), (0.08, 0.02), (0.16, -0.02), (0.24, 0.015), (0.32, -0.01), (0.4, 0), (1, 0)),
                                 y=[(0, 0, ''), (0.4, 0, 'in'), (1, -0.4, '')]),
                      desc='先剧烈抖几下再直直掉下去。「崩了」「完蛋」、失败、恐怖；0.5 到 0.7 秒。'),
}

for _side, (_li, _di, _lo, _do) in WIPE_WORDS.items():
    EXIT[f'out-wipe-{_side}'] = dict(label=_lo, len=WIPE_LEN.get(_side, 0.5), alpha=0.15, energy=2, mood=WIPE_MOOD[_side], props=wipe(_side, False),
                                     mask=True, clip_only=True, desc=_do)


# ---------- 循环 ----------
def sine(r, phase='x'):
    """一圈正弦（x）或 1-cos（y，从 0 到 2r 再回来），曲线用 power_up / power_down 拼，接近真圆。"""
    if phase == 'x':
        return [(0, 0, 'power_up'), (0.25, r, 'power_down'), (0.5, 0, 'power_up'), (0.75, -r, 'power_down'), (1, 0, '')]
    return [(0, 0, 'power_down'), (0.25, r, 'power_up'), (0.5, 2 * r, 'power_down'), (0.75, r, 'power_up'), (1, 0, '')]


LOOP = {
    'loop-wobble': dict(label='小幅快晃', period=0.8, energy=2, mood=m('综'),
                        props=dict(rotation=[(0, 0, 'in_out'), (0.2, 3, 'in_out'), (0.4, -2, 'in_out'), (0.6, 2.5, 'in_out'), (0.8, -1.5, 'in_out'), (1, 0, '')]),
                        desc='很快地小幅乱晃几下，像在发笑或憋不住，比摇摆碎。吐槽、表情、「哈哈哈」、得意；片段 1 秒以上。'),
    'loop-pendulum': dict(label='钟摆慢荡', period=2.0, energy=2, mood=m('复', '温'),
                          props=dict(rotation=[(0, 0, 'out'), (0.25, 12, 'in'), (0.5, 0, 'out'), (0.75, -12, 'in'), (1, 0, '')]),
                          desc='像钟摆一样大幅慢慢摆，比摇摆幅度大、节奏慢。挂牌、招牌、时间相关、催眠感；片段 2 秒以上。'),
    'loop-orbit': dict(label='绕小圈', period=2.0, energy=1, mood=m('温', '科'),
                       props=dict(x=sine(0.012), y=sine(0.012, 'y')),
                       desc='沿一个小圆慢慢绕，像悬在空中。常驻的标题、贴纸、按钮字，比漂浮更灵；片段 2 秒以上。'),
    'loop-figure8': dict(label='八字慢漂', period=3.0, energy=1, mood=m('温'),
                         props=dict(x=sine(0.014),
                                    y=[(0, 0, 'power_up'), (0.125, 0.007, 'power_down'), (0.25, 0, 'power_up'), (0.375, -0.007, 'power_down'), (0.5, 0, 'power_up'),
                                       (0.625, 0.007, 'power_down'), (0.75, 0, 'power_up'), (0.875, -0.007, 'power_down'), (1, 0, '')]),
                         desc='沿横着的 8 字慢慢漂，像在水里。梦幻、温柔、ASMR、治愈系；片段 3 秒以上。'),
    'loop-flicker': dict(label='霓虹闪', period=1.6, energy=3, mood=m('科', '紧'),
                         props=dict(opacity=j((0, 1), (0.08, 0.35), (0.12, 1), (0.5, 1), (0.54, 0.5), (0.57, 1), (0.62, 0.4), (0.66, 1), (1, 1))),
                         desc='大部分时间亮着，隔一会儿不规则地闪两下，像接触不良的霓虹灯。夜景、酒吧、赛博、悬疑；片段 2 秒以上。'),
    'loop-strobe': dict(label='明暗快闪', period=0.3, energy=4, mood=m('紧'),
                        props=dict(opacity=j((0, 1), (0.49, 1), (0.5, 0.15), (0.99, 0.15), (1, 1))),
                        desc='亮暗快速交替，很刺激。警报、倒计时最后几秒、蹦迪；挂 2 秒以内，别用在要细读的字上。'),
    'loop-jelly': dict(label='果冻抖', period=1.2, energy=3, mood=m('综', '温'),
                       props=dict(scale=[(0, 1, 'in_out'), (0.15, 1.06, 'in_out'), (0.3, 0.96, 'in_out'), (0.45, 1.03, 'in_out'), (0.6, 0.99, 'in_out'), (0.75, 1, ''), (1, 1, '')]),
                       desc='每隔一会儿像果冻一样颤几下。可爱、甜品、萌宠、害羞的字和贴纸；片段 1.5 秒以上。'),
    'loop-sidestep': dict(label='左右挪', period=1.6, energy=1, mood=m('综', '温'),
                          props=dict(x=[(0, 0, 'in_out'), (0.25, 0.012, 'in_out'), (0.75, -0.012, 'in_out'), (1, 0, '')]),
                          desc='轻轻左右平移，不转不歪，比摇摆规矩。正式一点的常驻标题、价格、提示；片段 2 秒以上。'),
    'loop-boat': dict(label='摇船', period=2.4, energy=1, mood=m('温', '复'),
                      props=dict(rotation=[(0, 0, 'power_up'), (0.25, 3, 'power_down'), (0.5, 0, 'power_up'), (0.75, -3, 'power_down'), (1, 0, '')],
                                 y=sine(0.008, 'y')),
                      desc='一边轻轻歪一边上下起伏，像小船在水上。海边、旅行、夏天、悠闲的 vlog；片段 2.5 秒以上。'),
    'loop-glitch': dict(label='故障闪', period=1.5, energy=3, mood=m('科', '紧'),
                        props=dict(x=j((0, 0), (0.8, 0), (0.83, 0.02), (0.86, -0.015), (0.9, 0.008), (0.94, 0), (1, 0)),
                                   opacity=j((0, 1), (0.8, 1), (0.83, 0.4), (0.87, 1), (0.9, 0.6), (0.94, 1), (1, 1))),
                        desc='大部分时间不动，隔一会儿乱跳闪一下，像信号干扰。赛博、AI、游戏、科技测评；片段 2 秒以上。'),
    'loop-ping': dict(label='雷达扩散', period=1.2, energy=2, mood=m('科', '正'),
                      props=dict(scale=[(0, 1, 'out'), (0.85, 1.12, 'in_out'), (1, 1, '')], opacity=[(0, 1, 'out'), (0.85, 0.55, 'in_out'), (1, 1, '')]),
                      desc='慢慢胀大变淡再收回，像雷达一圈圈往外扩。定位、提醒、「点这里」、直播中；片段 1.5 秒以上。'),
    'loop-alarm': dict(label='警报摇', period=0.3, energy=4, mood=m('紧'),
                       props=dict(rotation=j((0, 0), (0.25, 8), (0.75, -8), (1, 0))),
                       desc='快速大幅左右歪，像响铃的闹钟。警告、「来不及了」、着急、倒计时；挂 2 秒以内。'),
    'loop-beat': dict(label='踩点弹', period=0.5, energy=3, mood=m('综'),
                      props=dict(scale=[(0, 1, ''), (0.04, 1.1, 'out'), (0.6, 1, ''), (1, 1, '')]),
                      desc='每半秒猛地放大一下再回落，正好踩 120 拍的鼓点。卡点视频、音乐、舞蹈的字；用 --len 写一拍的秒数对上自己的音乐。'),
    'loop-shrink': dict(label='慢慢缩小', period=0, energy=1, mood=m('正', '温'),
                        props=dict(scale=[(0, 1, 'linear'), (1, 0.94, '')]),
                        desc='整段慢慢缩小一点，和慢推反过来，有远离、回忆的感觉。结尾字、引文、回忆旁白；片段越长越自然。'),
    'loop-pan-left': dict(label='慢慢左移', period=0, energy=1, mood=m('正', '温'),
                          props=dict(x=[(0, 0, 'linear'), (1, -0.03, '')]),
                          desc='整段匀速往左挪一点，像镜头在平移。纪录片字幕条、片尾字、静止的贴纸；片段 3 秒以上。'),
    'loop-pan-right': dict(label='慢慢右移', period=0, energy=1, mood=m('正', '温'),
                           props=dict(x=[(0, 0, 'linear'), (1, 0.03, '')]),
                           desc='整段匀速往右挪一点。和从左漂入接着用最顺；片段 3 秒以上。'),
    'loop-rise': dict(label='慢慢上移', period=0, energy=1, mood=m('温', '正'),
                      props=dict(y=[(0, 0, 'linear'), (1, 0.02, '')]),
                      desc='整段匀速往上挪一点，有上升、希望的感觉。励志句、结尾祝福、片尾名单；片段 3 秒以上。'),
    'loop-twinkle': dict(label='星光闪', period=1.3, energy=2, mood=m('温', '综'),
                         props=dict(scale=j((0, 1), (0.1, 1.08), (0.2, 1), (0.55, 1), (0.62, 1.05), (0.7, 1), (1, 1)),
                                    opacity=j((0, 1), (0.1, 0.6), (0.2, 1), (0.55, 1), (0.62, 0.7), (0.7, 1), (1, 1))),
                         desc='隔一会儿轻轻一闪一胀，像星星眨眼。节日、生日、美妆、闪亮的好物、「惊喜」；片段 1.5 秒以上。'),
    'loop-tilt-switch': dict(label='左右歪头', period=1.2, energy=2, mood=m('综'),
                             props=dict(rotation=[(0, 0, 'out'), (0.08, -5, ''), (0.42, -5, 'out'), (0.58, 5, ''), (0.92, 5, 'out'), (1, 0, '')]),
                             desc='往左歪一下停住、再往右歪一下停住，像在歪头卖萌。萌宠、可爱、提问「你猜」；片段 1.5 秒以上。'),
    'loop-buzz': dict(label='嗡嗡震动', period=0.16, energy=3, mood=m('紧', '综'),
                      props=dict(scale=j((0, 1), (0.25, 1.015), (0.5, 0.99), (0.75, 1.01), (1, 1))),
                      desc='原地嗡嗡地小幅胀缩，像手机在震。来电、提醒、「叮」、着急；挂 3 秒以内。'),
    'loop-breathe': dict(label='明暗呼吸', period=2.0, energy=1, mood=m('温', '正'),
                         props=dict(opacity=[(0, 1, 'in_out'), (0.4, 0.5, ''), (0.6, 0.5, 'in_out'), (1, 1, '')]),
                         desc='很慢地变淡、在最淡处停一停再变亮，像睡眠呼吸灯，比闪烁柔和得多。氛围字、背景上的水印、等待提示；片段 2 秒以上。'),
    'loop-shake-burst': dict(label='间歇抖', period=1.6, energy=3, mood=m('紧', '综'),
                             props=dict(x=j((0, 0), (0.75, 0), (0.8, 0.01), (0.85, -0.01), (0.9, 0.008), (0.95, -0.005), (1, 0)),
                                        rotation=j((0, 0), (0.75, 0), (0.8, 3), (0.85, -3), (0.9, 2), (0.95, -1), (1, 0))),
                             desc='大部分时间不动，隔一会儿猛抖一下，抓人眼又不累。「重点」「看这里」、常驻的提醒；片段 2 秒以上。'),
    'loop-pop-burst': dict(label='间歇弹', period=2.0, energy=2, mood=m('综', '温'),
                           props=dict(scale=[(0, 1, ''), (0.8, 1, 'out'), (0.88, 1.15, 'in_out'), (0.94, 0.97, 'in_out'), (1, 1, '')]),
                           desc='隔两秒弹一下，平时安静。购物车、关注按钮、价格、「点我」；片段 2.5 秒以上。'),
}


# ---------- 花字 ----------
def arts(_art):
    A = {}

    def add(name, group, label, desc, mood, **f):
        A[name] = dict(_art(label, desc, mood, **f), group=group)
    add('art-blackgold', '文艺复古', '黑金宋体', '亮金到暗金的渐变宋体字、深色细边、字距拉开，高级、贵。奢侈品、颁奖、年度总结、品牌片名；暗底最好。',
        ('正式', '复古'), color='#fff1b8', font='SimSun', stroke_color='#1a1205', stroke_width=0.05, shadow=0.4, letter_spacing=0.12,
        fx=dict(fill2='#c8961e'))
    add('art-silver', '渐变立体', '银色金属', '白到灰蓝的金属渐变字配深灰边，冷、硬。汽车、数码、机械、发布会；暗底和中等亮度。',
        ('科技', '正式'), color='#ffffff', stroke_color='#2b3440', stroke_width=0.08, shadow=0.35, fx=dict(fill2='#8e9aa8'))
    add('art-ice', '发光', '冰霜', '白到冰蓝的渐变字配蓝细边和淡蓝光晕，冷、清。冬天、冰饮、滑雪、薄荷、冷知识；暗底和蓝色调的底。',
        ('科技', '温柔'), color='#f2fbff', stroke_color='#1d5f9e', stroke_width=0.05, fx=dict(fill2='#9ad8ff', glow='#bfefff', glow_size=0.35))
    add('art-lava', '发光', '熔岩', '黄到火红的渐变字、深红边、红色光晕，像烧着。热血、燃、火锅、辣、比赛高潮；暗底最好。',
        ('综艺', '紧张'), color='#ffde59', stroke_color='#3a0000', stroke_width=0.07, fx=dict(fill2='#ff2a00', glow='#ff4500', glow_size=0.4))
    add('art-toxic', '综艺', '荧光绿', '荧光黄绿字、墨绿粗边加墨绿立体厚度，刺眼、潮。游戏、潮流、电竞、「上头」；暗底和中等亮度。',
        ('综艺', '科技'), color='#b6ff00', stroke_color='#0d2b00', stroke_width=0.12, fx=dict(depth=0.45, depth_color='#0d2b00'))
    add('art-longshadow', '渐变立体', '错位投影', '白字配一块往右下错开的硬边玫红投影，扁平设计感。潮流海报、知识卡片标题、年轻向 vlog；中等亮度和暗底。',
        ('综艺', '温柔'), color='#ffffff', shadow=0.95, shadow_color='#ff3d6e', shadow_angle=45, shadow_distance=0.1, shadow_blur=0)
    add('art-glitch', '综艺', '故障撞色', '白字左上错一道青色、右下错一道红色，像短视频 App 图标那样的故障风。潮流、音乐、科技、反转；暗底最好。',
        ('科技', '综艺'), color='#ffffff', shadow=1.0, shadow_color='#00f0ff', shadow_angle=-135, shadow_distance=0.06, shadow_blur=0,
        fx=dict(depth=0.35, depth_color='#ff0050'))
    add('art-fangsong', '文艺复古', '仿宋文艺', '仿宋米白字、字距拉开、淡阴影，安静文气。读书、诗句、手账、文艺 vlog、引文出处；暗底到中等亮度。系统没有仿宋时退回黑体。',
        ('温柔', '复古'), color='#f5f0e6', font='FangSong', shadow=0.5, bold=False, letter_spacing=0.15)
    add('art-oldpaper', '底条标签', '旧纸片', '米黄方角底块配宋体黑字，像旧书页、便签。手账、日记、复古清单、老照片说明；任何底都清楚。',
        ('复古', '温柔'), color='#2a2117', font='SimSun', bg_color='#f1e4c6', bg_alpha=0.96, bg_radius=0.02)
    add('art-bubble', '底条标签', '对话气泡', '白色全圆角胶囊底块配深色字，像聊天气泡。心里话、对话、弹幕式提问、「你知道吗」；任何底都清楚。',
        ('温柔', '综艺'), color='#222222', bg_color='#ffffff', bg_alpha=1.0, bg_radius=0.5)
    add('art-pill', '底条标签', '黑色胶囊', '黑色全圆角胶囊底配亮黄字，像 App 里的标签。步骤、分类、话题标签、「第 1 步」；任何底都清楚。',
        ('科技', '综艺'), color='#ffe14d', bg_color='#111111', bg_alpha=0.88, bg_radius=0.5)
    add('art-tag-green', '底条标签', '绿底白字', '鲜绿方圆角底白粗字，正面、通过。「推荐」「好评」「正确做法」「已完成」；短字用，和红底白字成对比。',
        ('综艺', '正式'), color='#ffffff', bg_color='#18a957', bg_alpha=1.0, bg_radius=0.15)
    add('art-underline', '字幕', '杂志下划线', '白字下面一道同色下划线、字距拉开，干净有设计感。杂志风标题、人名、作品名、品牌；暗底到中等亮度。',
        ('正式', '温柔'), color='#ffffff', underline=True, letter_spacing=0.08, shadow=0.3)
    add('art-minimal', '字幕', '极简细字', '微软雅黑细体白字、字距拉得很开、淡阴影，克制高级。品牌片、设计、建筑、副标题、英文小字；暗底到中等亮度。',
        ('正式', '温柔'), color='#ffffff', font='Microsoft YaHei Light', bold=False, letter_spacing=0.3, shadow=0.25)
    add('art-cartoon', '综艺', '橙边卡通', '白字配粗橙边、外面再包一圈深棕细边，像动画片标题。儿童、萌宠、搞笑、游戏；任何底都跳得出来。',
        ('综艺',), color='#ffffff', stroke_color='#ff8a00', stroke_width=0.16, fx=dict(stroke2='#5a2d00', stroke2_width=0.06))
    add('art-chalk', '底条标签', '黑板粉笔', '墨绿方角底块上写楷体米白字，像黑板。上课、知识点、公式、「划重点」、校园；任何底都清楚。系统没有楷体时退回黑体。',
        ('正式', '复古'), color='#f0f0e8', font='KaiTi', bg_color='#1f3a2a', bg_alpha=0.94, bg_radius=0.03, shadow=0.3, bold=False)
    add('art-film-sub', '字幕', '电影黄字幕', '淡黄细字配很细的黑边、不加粗，像老电影和外语片字幕。电影解说、纪录片、外语翻译、港片风；中等亮度和暗底。',
        ('复古', '正式'), color='#f2e9a0', stroke_width=0.03, bold=False, letter_spacing=0.04)
    add('art-horror', '发光', '血字', '暗红到黑红的渐变字、黑边、红色光晕，阴森。恐怖、悬疑、惊悚解说、万圣节；只在暗底上用。',
        ('紧张',), color='#c00000', stroke_color='#000000', stroke_width=0.05, fx=dict(fill2='#4a0000', glow='#ff0000', glow_size=0.3))
    add('art-candy-grad', '渐变立体', '糖果渐变', '粉到紫的渐变字、白粗边、深紫立体厚度，甜又有分量。少女综艺、美妆、甜品、生日；暗底和中等亮度。',
        ('综艺', '温柔'), color='#ff8ad8', stroke_color='#ffffff', stroke_width=0.1, fx=dict(fill2='#9b5cff', depth=0.4, depth_color='#4a1670'))
    add('art-festive', '底条标签', '喜庆红底金字', '大红底块配金黄粗字，过年、喜庆。春节、红包、婚礼、开业、「恭喜发财」；任何底都醒目。',
        ('综艺', '复古'), color='#ffe08a', bg_color='#c8102e', bg_alpha=1.0, bg_radius=0.12, letter_spacing=0.08)
    add('art-inkbrush', '文艺复古', '水墨黑字', '楷体黑字配一圈白色柔光，像宣纸上的毛笔字。古风、书法、茶、亮底上的诗句；只在亮底和中等亮度上用。系统没有楷体时退回黑体。',
        ('复古', '温柔'), color='#1a1a1a', font='KaiTi', bold=False, fx=dict(glow='#ffffff', glow_size=0.45))
    add('art-cyber', '发光', '赛博黄', '电光黄字、黑边、青色立体厚度，赛博朋克海报的样子。赛博、游戏、潮流、夜城；暗底最好。',
        ('科技', '综艺'), color='#fcee0a', stroke_color='#000000', stroke_width=0.07, fx=dict(depth=0.45, depth_color='#00f0ff'))
    add('art-softshadow', '文艺复古', '柔影海报', '白粗字、没有描边、一大片往下的柔和阴影，像电影海报的片名。片名、大标题、情绪句；画面不太花的时候最好看。',
        ('正式', '温柔'), color='#ffffff', shadow=0.85, shadow_angle=90, shadow_distance=0.08, shadow_blur=0.6, letter_spacing=0.06)
    add('art-sport', '综艺', '体育斜体', '白色粗斜体、红色粗边、黑色立体厚度，像赛事转播的比分字。运动、比赛、健身、「进球」；任何底都清楚。',
        ('综艺', '紧张'), color='#ffffff', italic=True, stroke_color='#d00000', stroke_width=0.12, fx=dict(depth=0.35, depth_color='#000000'))
    add('art-price', '综艺', '价格大字', '红到橙的渐变字、白粗边、深红立体厚度，电商价格的样子。价格、折扣、「¥9.9」、限时、开箱；任何底都跳。',
        ('综艺', '紧张'), color='#ff2d2d', stroke_color='#ffffff', stroke_width=0.12, fx=dict(fill2='#ff8a00', depth=0.4, depth_color='#7a0000'))
    add('art-warmglow', '发光', '暖灯柔光', '奶油色字配橙黄柔光晕，像暖色灯泡。咖啡馆、夜晚、家、冬天、温馨的 vlog；暗底最好。',
        ('温柔',), color='#fff3c4', bold=False, fx=dict(glow='#ffb347', glow_size=0.5))
    add('art-seal', '底条标签', '红印章', '暗红方角底块配宋体白字、字距拉开，像盖上去的红印。认证、推荐、「必吃」「已阅」、古风落款；任何底都醒目。',
        ('复古', '正式'), color='#fff6ea', font='SimSun', bg_color='#b22222', bg_alpha=1.0, bg_radius=0.0, letter_spacing=0.12)
    add('art-hk', '文艺复古', '港风片名', '正黑体金黄粗字配一道往右下错开的硬边红投影，像八九十年代港片片名。港风、怀旧、老歌、复古夜景；中等亮度和暗底。',
        ('复古', '综艺'), color='#ffd24d', font='Microsoft JhengHei', shadow=1.0, shadow_color='#c81d25', shadow_angle=45, shadow_distance=0.07, shadow_blur=0)
    add('art-meme', '综艺', '表情包字', 'Impact 白字配粗黑边、不加阴影，梗图和表情包的标准样子。英文和数字最像，中文退回黑体照样清楚；吐槽、梗、配图字；任何底都清楚。',
        ('综艺',), color='#ffffff', font='Impact', stroke_width=0.18, bold=False)
    add('art-glass', '字幕', '毛玻璃条', '半透明白色圆角条上写白字、带阴影，像手机上的毛玻璃卡片。苹果风、生活方式、柔和的字幕；中等亮度和暗底，很亮的底换黑条白字。',
        ('温柔', '科技'), color='#ffffff', bg_color='#ffffff', bg_alpha=0.28, bg_radius=0.35, shadow=0.5)
    add('art-goldbar', '底条标签', '哑金底条', '哑光金底块配深棕字，低调的高级感。人名职务、品牌、会员、颁奖嘉宾；任何底都清楚。',
        ('正式', '复古'), color='#2b1a00', bg_color='#e6b84c', bg_alpha=0.96, bg_radius=0.06)
    add('art-sub-yellow', '字幕', '综艺黄字幕', '明黄字配细黑边和淡阴影，比亮黄粗黑边克制，整句字幕看久了不累。综艺、游戏、生活 vlog 的整条字幕；任何底都清楚。',
        ('综艺', '温柔'), color='#ffe600', stroke_width=0.07, shadow=0.35)
    add('art-wood', '底条标签', '木牌', '深棕木色圆角底块配奶白字，像店门口的木头招牌。美食、咖啡、手作、田园、民宿；任何底都清楚。',
        ('复古', '温柔'), color='#fff2d6', bg_color='#6b4226', bg_alpha=0.97, bg_radius=0.18, letter_spacing=0.05)
    add('art-infoblue', '底条标签', '知识蓝卡', '亮蓝圆角底块配白粗字，干净可信。知识点、名词解释、步骤标题、科普；任何底都清楚。',
        ('正式', '科技'), color='#ffffff', bg_color='#2f6fed', bg_alpha=1.0, bg_radius=0.3)
    return A


OLD_ART_GROUP = {'art-clean': '字幕', 'art-punch': '综艺', 'art-bar': '字幕', 'art-news': '底条标签', 'art-tag': '底条标签', 'art-paper': '底条标签',
                 'art-warning': '底条标签', 'art-candy': '综艺', 'art-mint': '渐变立体', 'art-tech': '渐变立体', 'art-fire': '综艺', 'art-dream': '发光',
                 'art-brush': '文艺复古', 'art-serif': '文艺复古', 'art-gold3d': '渐变立体', 'art-neon': '发光', 'art-laser': '发光',
                 'art-sticker': '综艺', 'art-sunset': '渐变立体', 'art-ocean': '渐变立体', 'art-comic': '综艺', 'art-retro': '渐变立体', 'art-ink': '字幕'}
ART_GROUPS = ('字幕', '底条标签', '综艺', '发光', '渐变立体', '文艺复古')


# ---------- 文字模板 ----------
OLD_TPL_GROUP = {'tpl-title': '标题', 'tpl-chapter': '章节卡', 'tpl-lower-third': '人名条', 'tpl-subtitle': '字幕条', 'tpl-variety': '综艺',
                 'tpl-tag': '标签', 'tpl-location': '生活记录', 'tpl-quote': '知识', 'tpl-food': '美食', 'tpl-warning': '标签', 'tpl-neon': '标题',
                 'tpl-cute': '综艺', 'tpl-tech': '标题'}
TPL_GROUPS = ('标题', '字幕条', '人名条', '标签', '章节卡', '综艺', '生活记录', '美食', '知识')


def templates(_part):
    T = {}

    def add(name, group, label, mood, desc, parts, **more):
        T[name] = dict(label=label, mood=mood, desc=desc, parts=parts, group=group, **more)
    P = _part
    # 标题
    add('tpl-cinema', '标题', '电影片名', ('正式', '温柔'), '柔影白色大字慢慢放大显现、整段慢推，下面一行极简细字。片名、纪录片开头、情绪大标题；3 到 5 秒。',
        [P(['art-softshadow', 'in-zoom', 'loop-drift', 'out-fade'], size=14, x=0, y=0.06, align='center'),
         P(['art-minimal', 'in-fade', 'out-fade'], size=4.8, x=0, y=-0.12, align='center')])
    add('tpl-luxury', '标题', '黑金标题', ('正式', '复古'), '黑金宋体从左漂入、向右漂走，下面一行细字。品牌、颁奖、年度盘点、高端产品；3 到 5 秒，暗底。',
        [P(['art-blackgold', 'in-drift-left', 'out-drift-right'], size=13, x=0, y=0.06, align='center'),
         P(['art-minimal', 'in-fade', 'out-fade'], size=4.5, x=0, y=-0.1, align='center')])
    add('tpl-hk', '标题', '港风片头', ('复古',), '金黄正黑体加红色错位投影，像霓虹通电一样闪现，下面电影黄小字。港风、怀旧、复古夜景、老歌；3 到 5 秒。',
        [P(['art-hk', 'in-flicker', 'out-fade'], size=14, x=-0.1, y=0.3, align='center', rotation=-3),
         P(['art-film-sub', 'in-fade', 'out-fade'], size=5, x=-0.1, y=0.12, align='center')])
    add('tpl-cyber', '标题', '赛博标题', ('科技',), '赛博黄大字故障闪进来、隔一会儿闪一下、故障消失，下面一行青色霓虹小字。赛博、游戏、AI、科技测评；暗底 2 到 4 秒。',
        [P(['art-cyber', 'in-glitch', 'loop-glitch', 'out-glitch'], size=14, x=0, y=0.12, align='center'),
         P(['art-laser', 'in-flicker', 'out-blink'], size=5, x=0, y=-0.06, align='center')])
    add('tpl-festive', '标题', '喜庆标题', ('综艺', '复古'), '红底金字从上落下、一直心跳。春节、开业、婚礼、生日、「恭喜」；2 到 4 秒。',
        [P(['art-festive', 'in-drop', 'loop-heartbeat', 'out-zoom'], size=12, x=0, y=0.3, align='center')])
    # 字幕条
    add('tpl-sub-bar', '字幕条', '黑条字幕', ('正式', '科技'), '半透明黑条白字在下方，短渐显渐隐。底很亮很花、画面里本来就有字时的整条字幕；写字幕轨编号整条套。',
        [P(['art-bar', 'in-fade', 'out-fade'], size=6.5, x=0, y=-0.8, align='center')], length=0.12)
    add('tpl-sub-variety', '字幕条', '综艺字幕', ('综艺', '温柔'), '明黄细边字幕，每句轻轻弹出来。综艺、游戏、生活 vlog 的整条字幕；写字幕轨编号整条套。',
        [P(['art-sub-yellow', 'in-pop', 'out-fade'], size=7.5, x=0, y=-0.78, align='center')], length=0.15)
    add('tpl-sub-film', '字幕条', '电影字幕', ('复古', '正式'), '淡黄细字、贴近底边、慢一点的渐显渐隐。电影解说、纪录片、外语片翻译；写字幕轨编号整条套。',
        [P(['art-film-sub', 'in-fade', 'out-fade'], size=6, x=0, y=-0.84, align='center')], length=0.2)
    add('tpl-sub-glass', '字幕条', '毛玻璃字幕', ('温柔', '科技'), '半透明白色圆角条，每句从下面轻轻浮上来。生活方式、苹果风、柔和的口播；写字幕轨编号整条套。',
        [P(['art-glass', 'in-rise', 'out-sink'], size=6.5, x=0, y=-0.78, align='center')], length=0.15)
    # 人名条
    add('tpl-name-gold', '人名条', '哑金人名', ('正式', '复古'), '左下金色底块写名字、下面细字写身份，一起从左滑入滑出。嘉宾、颁奖、品牌主理人、高端访谈；3 到 5 秒。',
        [P(['art-goldbar', 'in-left', 'out-left'], size=7.5, x=-0.5, y=-0.5, align='left', line_width=0.6),
         P(['art-minimal', 'in-left', 'out-left'], size=5, x=-0.5, y=-0.64, align='left', line_width=0.6)])
    add('tpl-name-minimal', '人名条', '极简人名', ('正式', '温柔'), '带下划线的名字从左漂入、向右漂走，下面一行细字。纪录片、品牌片、设计师和艺术家；3 到 5 秒。',
        [P(['art-underline', 'in-drift-left', 'out-drift-right'], size=7, x=-0.55, y=-0.55, align='left', line_width=0.6),
         P(['art-minimal', 'in-fade', 'out-fade'], size=4.6, x=-0.55, y=-0.67, align='left', line_width=0.6)])
    add('tpl-name-variety', '人名条', '综艺人名卡', ('综艺',), '卡通字名字像气泡一样浮上来、一直漂，下面红色小标签弹出写身份或外号。综艺嘉宾、vlog 出场的朋友、宠物；2 到 4 秒。',
        [P(['art-cartoon', 'in-bubble', 'loop-float', 'out-bubble'], size=8.5, x=-0.5, y=-0.48, align='left', rotation=-4, line_width=0.6),
         P(['art-tag', 'in-pop', 'out-shrink'], size=5, x=-0.5, y=-0.66, align='left', line_width=0.6)])
    # 标签
    add('tpl-price', '标签', '价格标签', ('综艺', '紧张'), '红橙价格大字盖章一样砸下、踩着点弹、爆掉。价格、折扣、「到手 9.9」、限时；2 到 4 秒。',
        [P(['art-price', 'in-stamp', 'loop-beat', 'out-pop'], size=12, x=0.5, y=0.35, align='center', rotation=-6)])
    add('tpl-good', '标签', '推荐标签', ('综艺', '正式'), '右上绿底小标签弹出、轻轻摇。「推荐」「好评」「正确做法」「已完成」；2 到 4 秒，和重点小标签（红）成对。',
        [P(['art-tag-green', 'in-pop', 'loop-sway', 'out-shrink'], size=6, x=0.55, y=0.62, align='center')])
    add('tpl-seal', '标签', '盖章标签', ('复古', '正式'), '右下红印章歪着盖下来。认证、「必吃」「已阅」、古风落款、给评分盖章；1.5 到 3 秒。',
        [P(['art-seal', 'in-stamp', 'out-fade'], size=7, x=0.62, y=-0.45, align='center', rotation=-8)])
    add('tpl-bubble', '标签', '气泡对话框', ('温柔', '综艺'), '白色气泡框像泡泡一样浮起、轻轻漂、飘走。心里话、对话、「你知道吗」、角色吐槽；2 到 4 秒。',
        [P(['art-bubble', 'in-bubble', 'loop-float', 'out-bubble'], size=6.5, x=0.4, y=0.45, align='center')])
    # 章节卡
    add('tpl-chapter-num', '章节卡', '数字章节', ('综艺', '科技'), '一个超大数字从深处飞来，下面一行带下划线的小标题浮上来。「01」「TOP 3」、排行榜、第几步；2 到 3 秒。',
        [P(['art-meme', 'in-deep', 'out-far'], size=24, x=0, y=0.16, align='center'),
         P(['art-underline', 'in-rise', 'out-fade'], size=7, x=0, y=-0.12, align='center')])
    add('tpl-chapter-chalk', '章节卡', '黑板章节', ('正式', '复古'), '黑板粉笔字的章节名从上落下，下面一行白字。课程、知识、教程的分段；2 到 3 秒。',
        [P(['art-chalk', 'in-drop', 'out-fade'], size=10, x=0, y=0.08, align='center'),
         P(['art-clean', 'in-rise', 'out-fade'], size=5.5, x=0, y=-0.1, align='center')])
    add('tpl-chapter-minimal', '章节卡', '极简章节', ('正式', '科技'), '极简细字从中间一点长出来、缩回一点，下面带下划线的小字。设计、建筑、品牌、科技产品的分段；2 到 3 秒。',
        [P(['art-minimal', 'in-unfold', 'out-unfold'], size=11, x=0, y=0.06, align='center'),
         P(['art-underline', 'in-fade', 'out-fade'], size=4.8, x=0, y=-0.1, align='center')])
    # 综艺
    add('tpl-boom', '综艺', '漫画爆字', ('综艺', '紧张'), '漫画厚字重重震落、隔一会儿猛抖一下、爆掉。「砰」「绝了」「炸了」、大反转；1 到 2 秒，一两个字。',
        [P(['art-comic', 'in-quake', 'loop-shake-burst', 'out-pop'], size=16, x=0, y=0.2, align='center', rotation=6)])
    add('tpl-glitch', '综艺', '故障字', ('科技', '综艺'), '青红错位的故障字故障闪进来、隔一会儿闪一下、故障消失。潮流、音乐卡点、反转、「系统错误」；1.5 到 3 秒。',
        [P(['art-glitch', 'in-glitch', 'loop-glitch', 'out-glitch'], size=13, x=0, y=0.25, align='center')])
    add('tpl-scare', '综艺', '惊吓字', ('紧张',), '血字像坏掉的灯一样闪出来、像闹钟一样乱摇、翻滚掉落。恐怖、惊吓、「救命」、悬疑解说；暗底 1.5 到 3 秒。',
        [P(['art-horror', 'in-flicker', 'loop-alarm', 'out-tumble'], size=14, x=0, y=0.15, align='center')])
    add('tpl-shy', '综艺', '害羞粉字', ('综艺', '温柔'), '粉紫糖果字像泡泡一样冒出来、果冻似的颤、飘走。害羞、心动、「好可爱」、撒娇；1.5 到 3 秒。',
        [P(['art-candy-grad', 'in-bubble', 'loop-jelly', 'out-bubble'], size=11, x=0.3, y=0.3, align='center', rotation=-6)])
    # 生活记录
    add('tpl-diary', '生活记录', '手账日记', ('复古', '温柔'), '左上旧纸片像挂牌一样荡下来写主题，下面仿宋小字写日期或心情。日常、手账、读书、周末记录；3 到 5 秒。',
        [P(['art-oldpaper', 'in-hang', 'out-hang'], size=7, x=-0.55, y=0.6, align='left', rotation=-3, line_width=0.5),
         P(['art-fangsong', 'in-fade', 'out-fade'], size=4.6, x=-0.55, y=0.44, align='left', line_width=0.5)])
    add('tpl-warm', '生活记录', '暖灯标题', ('温柔',), '奶油色暖光大字慢慢显现、像呼吸灯一样明暗、飘走，下面仿宋小字。夜晚、咖啡馆、回家、冬天；暗底 3 到 5 秒。',
        [P(['art-warmglow', 'in-zoom', 'loop-breathe', 'out-float'], size=12, x=0, y=0.15, align='center'),
         P(['art-fangsong', 'in-fade', 'out-fade'], size=5, x=0, y=-0.02, align='center')])
    add('tpl-travel', '生活记录', '旅行标题', ('温柔', '综艺'), '日落渐变大字划弧线进来、轻轻漂、划弧线出去，下面一行地名。旅行开头、城市、海边、自驾；3 到 5 秒。',
        [P(['art-sunset', 'in-swoop-left', 'loop-float', 'out-swoop-right'], size=13, x=0, y=0.2, align='center'),
         P(['art-clean', 'in-rise', 'out-fade'], size=5, x=0, y=0.02, align='center')])
    # 美食
    add('tpl-wood', '美食', '木牌菜名', ('复古', '温柔'), '木牌写菜名或店名像挂牌一样荡下来、轻轻摇、掉牌，旁边价格大字盖章。探店、菜单、小吃摊、咖啡；3 到 5 秒。',
        [P(['art-wood', 'in-hang', 'loop-sway', 'out-hang'], size=9, x=0, y=0.5, align='center'),
         P(['art-price', 'in-stamp', 'out-pop'], size=7, x=0.38, y=0.3, align='center', rotation=-8)])
    # 知识
    add('tpl-know-card', '知识', '知识卡', ('正式', '科技'), '蓝色圆角卡写名词或问题浮上来，下面白底卡写一句解释。科普、名词解释、「什么是 XX」；3 到 6 秒。',
        [P(['art-infoblue', 'in-rise', 'out-sink'], size=7.5, x=0, y=0.55, align='center'),
         P(['art-paper', 'in-rise', 'out-sink'], size=5.5, x=0, y=0.38, align='center', line_width=0.7)])
    add('tpl-steps', '知识', '步骤标签', ('科技', '综艺'), '左上黑色胶囊标签从左甩入、向左甩出。教程里的「第 1 步」「方法二」、清单一条条换；1.5 到 3 秒，一步一条。',
        [P(['art-pill', 'in-whip-left', 'out-whip-left'], size=6.5, x=-0.62, y=0.62, align='left', line_width=0.5)])
    return T


def extend(ENTER_, EXIT_, LOOP_, ART_, TEMPLATE_, _art, _part):
    """把这一批并进 looks.py 的表，已有的补上 mood、pair、group。"""
    for table, more in ((ENTER_, ENTER), (EXIT_, EXIT), (LOOP_, LOOP)):
        for n, s in table.items():
            s.setdefault('mood', OLD_MOOD.get(n, ()))
            if n in OLD_PAIR:
                s.setdefault('pair', OLD_PAIR[n])
        table.update(more)
    for n, s in ART_.items():
        s.setdefault('group', OLD_ART_GROUP.get(n, '综艺'))
    ART_.update(arts(_art))
    for n, s in TEMPLATE_.items():
        s.setdefault('group', OLD_TPL_GROUP.get(n, '标题'))
    TEMPLATE_.update(templates(_part))
