"""小薇自己做的成片模板和片头片尾模板。只有数据，不读文件。

成片模板：一套坑位（几段、每段几拍或几秒）、转场、画面动法、滤镜、特效、模板字（用 cut style 的文字模板画）、贴纸、配乐风格。
  n 默认坑位数，lo、hi 能改到的范围；beats 每个坑几拍（跟着配乐的拍子剪，卡点一帧不差），没有 beats 的用 each 秒；
  first 第一个坑多几拍（开场留给标题）；music 配乐风格（tpl_music.STYLES），lock=True 的换歌会对不上，要换得写 --force。
  texts：role 是给用户换字用的名字（cut template text 集名 标题=新字），at 秒数（负数是离片尾几秒），dur 几秒。
  stickers：贴纸名（sticker_draw.LIB）、在第几秒（负数离片尾）、几秒、位置、大小、动画。
片头片尾：mode 是 before（放在片子前面，后面整体往后挪）、after（接在片尾后面）、over（叠在开头或结尾几秒的画面上）；
  bg 是底（纯色或两色渐变图）；texts、stickers 同上，at 从这段片头片尾自己的开头算。
"""

FX_SAFE = {'flash', 'zoom-punch', 'shake', 'glow', 'light-leak', 'bokeh', 'film', 'letterbox', 'blur-in', 'split2', 'split3', 'split4', 'glitch', 'mirror',
           'tpl-beat', 'tpl-hype', 'tpl-vlog', 'tpl-dream'}   # 「悬疑」「复古录像」两套出片整段黑，含黑白、暗角、老录像的都不进模板


def T(name, label, cat, tags, desc, **k):
    k.setdefault('n', 6)
    k.setdefault('lo', 3)
    k.setdefault('hi', 16)
    k.setdefault('trans', [('dissolve', 0.4)])
    k.setdefault('motion', ['push', 'pull'])
    k.setdefault('texts', [])
    k.setdefault('stickers', [])
    k.setdefault('fx', {})
    k.setdefault('lock', False)
    return name, dict(name=name, label=label, cat=cat, tags=tags, desc=desc, kind='film', **k)


TEMPLATES = dict([
    T('kd-fast', '快闪卡点', '卡点', '卡点 快剪 节奏 踩点 变装 混剪 动感', '闪白放大快速切镜，节奏极快，适合变装和多素材混剪',
      n=12, lo=6, hi=32, beats=2, first=2, music='动感', lock=True, trans=[], motion=['push', 'pull'],
      fx=dict(every=['tpl-beat']), texts=[dict(role='标题', text='今日份快乐', tpl='tpl-boom', at=0.0, dur=1.9)]),
    T('kd-heavy', '重拍卡点', '卡点', '卡点 重拍 燃 运动 炫酷 踩点', '跟着重鼓点闪白抖动切换，适合舞蹈和动作大的画面',
      n=8, lo=4, hi=20, beats=4, music='动感', lock=True, trans=[('white', 0.2)], motion=['pull', 'push'],
      fx=dict(every=['zoom-punch'], down=['shake']), texts=[dict(role='标题', text='燃起来', tpl='tpl-title', at=0.1, dur=1.8)]),
    T('kd-split', '分屏卡点', '卡点', '卡点 分屏 潮流 舞蹈 变装 九宫格', '多格分屏踩着快节奏轮流切换，适合居中拍摄的舞蹈和变装',
      n=10, lo=6, hi=24, beats=2, music='科技', lock=True, trans=[], motion=[None],
      fx=dict(cycle=[['split2'], ['split3'], ['split4'], []]), texts=[dict(role='标题', text='一起来跳', tpl='tpl-glitch', at=0.0, dur=1.9)]),
    T('vlog-daily', '日常Vlog', 'vlog', 'vlog 日常 生活记录 手账 一天 周末 治愈', '清新滤镜配手账日期和「明天见」结尾，适合记录生活日常',
      n=6, lo=3, hi=16, beats=4, first=4, music='轻快', filter=('j_airy', 0.7), fx=dict(first=['tpl-vlog']),
      texts=[dict(role='标题', text='我的一天', sub=('日期', '5月20日 晴'), tpl='tpl-diary', at=0.3, dur=3.4),
             dict(role='结尾', text='明天见', tpl='tpl-warm', at=-2.6, dur=2.4)],
      stickers=[dict(name='pop-sparkle', at=0.6, dur=2.6, pos='右上', size=0.16, anim=['in-pop', 'loop-twinkle', 'out-fade'])]),
    T('vlog-morning', '清晨治愈', 'vlog', 'vlog 清晨 早安 治愈 慢生活 安静 咖啡', '奶油柔光配轻缓钢琴，画面干净字很少，适合清晨和慢生活',
      n=5, lo=3, hi=10, beats=8, music='温柔', trans=[('soft-wipe', 0.8)], filter=('j_cream', 0.75), fx=dict(every=['glow']),
      texts=[dict(role='标题', text='早安', sub=('副标题', '今天也要慢慢来'), tpl='tpl-warm', at=0.5, dur=4.0)]),
    T('travel-epic', '旅行大片', '旅行', '旅行 旅拍 大片 风景 自驾 航拍 电影感 地名', '宽银幕胶片感配大气配乐和大地名，适合风景和自驾航拍',
      n=7, lo=4, hi=16, beats=4, first=4, music='史诗', trans=[('whip-left', 0.35), ('whip-right', 0.35), ('dissolve', 0.6)], filter=('c_tealorange', 0.7),
      fx=dict(every=['letterbox']), texts=[dict(role='地名', text='大理', sub=('副标题', '风花雪月的第七天'), tpl='tpl-travel', at=0.4, dur=3.6)]),
    T('travel-city', '城市漫步', '旅行', '旅行 城市 citywalk 街拍 打卡 探索 地点', '轻快配乐加左上角地点日期条，适合拍城市街景和打卡小店',
      n=8, lo=4, hi=16, beats=4, music='轻快', trans=[('push-left', 0.4)], filter=('l_vivid', 0.6),
      texts=[dict(role='地点', text='上海·武康路', sub=('日期', '2026.05.20'), tpl='tpl-location', at=0.3, dur=3.6)],
      stickers=[dict(name='mark-pin', at=0.5, dur=3.2, pos='左上', size=0.13, anim=['in-drop', 'loop-hop', 'out-fade'])]),
    T('love-sweet', '甜蜜情侣', '情侣', '情侣 恋爱 告白 甜 约会 纪念日 情人节 七夕', '粉色柔光光斑配飘浮爱心贴纸，适合情侣约会和表白记录',
      n=6, lo=3, hi=14, beats=4, music='可爱', trans=[('iris-open', 0.5), ('dissolve', 0.5)], filter=('p_rosy', 0.7), fx=dict(every=['glow'], first=['bokeh']),
      texts=[dict(role='标题', text='和你的第100天', tpl='tpl-shy', at=0.3, dur=3.0)],
      stickers=[dict(name='pop-heart', at=0.4, dur=3.0, pos='右上', size=0.15, anim=['in-bubble', 'loop-heartbeat', 'out-bubble']),
                dict(name='fest-balloon', at=-3.2, dur=3.0, pos='左下', size=0.18, anim=['in-rise', 'loop-float', 'out-float'])]),
    T('love-memory', '回忆相册', '情侣', '回忆 相册 纪念日 老照片 怀念 家人 情侣 毕业', '胶片柔光让照片缓缓缩放过渡，适合整理老照片和纪念日',
      n=8, lo=4, hi=24, beats=4, music='温柔', trans=[('dissolve', 0.9)], filter=('r_faded', 0.6), fx=dict(every=['film']),
      texts=[dict(role='标题', text='那些日子', sub=('副标题', '谢谢你一直都在'), tpl='tpl-quote', at=0.5, dur=4.0)]),
    T('fest-spring', '新春拜年', '节日', '春节 过年 新年 拜年 喜庆 红色 团圆 除夕', '大红标题配灯笼福字和喜庆民乐，适合春节拜年和团圆记录',
      n=6, lo=3, hi=14, beats=4, music='喜庆', trans=[('zoom-in', 0.4)], filter=('f_warm', 0.5), fx=dict(first=['flash']),
      texts=[dict(role='标题', text='新年快乐', tpl='tpl-festive', at=0.2, dur=3.0), dict(role='祝福', text='万事如意 阖家幸福', tpl='tpl-festive', at=-3.0, dur=2.8)],
      stickers=[dict(name='fest-fu', at=0.3, dur=3.0, pos='左上', size=0.17, anim=['in-spin', 'loop-sway', 'out-fade']),
                dict(name='fest-lantern', at=0.3, dur=3.0, pos='右上', size=0.2, anim=['in-hang', 'loop-pendulum', 'out-fade'])]),
    T('fest-birthday', '生日快乐', '节日', '生日 庆祝 蛋糕 礼物 派对 祝福', '欢快铃声配可爱大字与蛋糕礼物贴纸，适合生日派对和祝福',
      n=6, lo=3, hi=14, beats=4, music='可爱', trans=[('pop-in', 0.35)], filter=('j_summer', 0.5),
      texts=[dict(role='标题', text='生日快乐', tpl='tpl-cute', at=0.2, dur=3.0), dict(role='祝福', text='愿你天天开心', tpl='tpl-shy', at=-2.8, dur=2.6)],
      stickers=[dict(name='fest-cake', at=0.4, dur=2.8, pos='右下', size=0.2, anim=['in-bounce', 'loop-hop', 'out-shrink']),
                dict(name='fest-gift', at=-2.8, dur=2.6, pos='左下', size=0.18, anim=['in-pop', 'loop-sway', 'out-shrink'])]),
    T('food-explore', '探店美食', '美食', '美食 探店 吃 餐厅 小吃 推荐 打卡 好吃', '暖色滤镜配招牌店名和爆款贴纸，适合餐厅探店和小吃打卡',
      n=7, lo=4, hi=16, beats=4, music='轻快', trans=[('push-up', 0.35)], filter=('f_fresh', 0.7), fx=dict(first=['flash']),
      texts=[dict(role='店名', text='巷子里的面馆', tpl='tpl-food', at=0.2, dur=3.0), dict(role='推荐', text='必点 招牌牛肉面', tpl='tpl-good', at=-3.0, dur=2.8)],
      stickers=[dict(name='pop-fire', at=0.5, dur=2.6, pos='右上', size=0.15, anim=['in-pop', 'loop-pulse', 'out-fade']),
                dict(name='pop-hot', at=-2.8, dur=2.6, pos='右下', size=0.17, anim=['in-stamp', 'out-fade'])]),
    T('pet-cute', '萌宠日常', '萌宠', '萌宠 猫 狗 宠物 可爱 日常 搞笑', '欢快配乐加可爱贴纸和「笑死」结尾，适合晒猫狗搞怪日常',
      n=7, lo=3, hi=16, beats=4, music='可爱', trans=[('pop-in', 0.35), ('swing', 0.4)], filter=('j_summer', 0.5),
      texts=[dict(role='标题', text='我家主子', tpl='tpl-cute', at=0.2, dur=2.8)],
      stickers=[dict(name='face-love', at=0.3, dur=2.6, pos='右上', size=0.15, anim=['in-elastic', 'loop-hop', 'out-shrink']),
                dict(name='word-lmao', at=-2.6, dur=2.4, pos='右下', size=0.2, anim=['in-pop', 'loop-shake', 'out-pop'])]),
    T('sport-fire', '运动燃剪', '运动', '运动 健身 篮球 足球 跑步 比赛 燃 励志', '重鼓点配震动放大和漫画爆字标题，适合健身和球赛高燃片段',
      n=8, lo=4, hi=20, beats=4, music='动感', lock=True, trans=[('whip-left', 0.25), ('zoom-blur', 0.3)], filter=('c_epic', 0.6),
      fx=dict(every=['tpl-hype']), texts=[dict(role='标题', text='永不放弃', tpl='tpl-boom', at=0.1, dur=2.0)],
      stickers=[dict(name='pop-bolt', at=0.2, dur=1.8, pos='右上', size=0.15, anim=['in-slam', 'loop-shake', 'out-fade'])]),
    T('grad-summer', '毕业季', '回忆', '毕业 青春 校园 同学 夏天 回忆 告别', '拍立得暖光滤镜配章节标题和怀旧配乐，适合校园毕业留念',
      n=8, lo=4, hi=20, beats=4, music='复古', trans=[('dissolve', 0.6)], filter=('r_instant', 0.6), fx=dict(every=['light-leak']),
      texts=[dict(role='标题', text='那年夏天', sub=('副标题', '我们毕业了'), tpl='tpl-chapter', at=0.4, dur=3.8)]),
    T('tech-unbox', '开箱测评', '数码', '开箱 测评 数码 科技 产品 评测 新品 好物', '故障闪现开场配电音节拍和新品标签，适合数码开箱与测评',
      n=8, lo=4, hi=20, beats=4, music='科技', trans=[('zoom-blur', 0.3), ('push-left', 0.3)], filter=('c_digital', 0.6), fx=dict(first=['glitch']),
      texts=[dict(role='标题', text='开箱', sub=('产品', '新款耳机'), tpl='tpl-tech', at=0.2, dur=3.2)],
      stickers=[dict(name='pop-new', at=0.4, dur=2.8, pos='右上', size=0.15, anim=['in-stamp', 'loop-pulse', 'out-fade'])]),
    T('retro-hk', '港风复古', '复古', '港风 复古 怀旧 胶片 老电影 八九十年代 氛围', '复古胶片质感配港风片名和电影黄字幕，适合氛围人像与街拍',
      n=6, lo=3, hi=14, beats=8, music='复古', trans=[('dissolve', 0.7)], filter=('r_hk', 0.75), fx=dict(every=['film']),
      texts=[dict(role='片名', text='旺角夜色', sub=('副标题', '一九九七年 夏'), tpl='tpl-hk', at=0.5, dur=4.0)]),
    T('know-tips', '干货步骤', '知识', '知识 教程 干货 步骤 方法 科普 攻略 技巧', '每段自带「第1步」等步骤标和知识标题，适合教程和攻略',
      n=5, lo=3, hi=10, beats=8, music='轻快', trans=[('push-left', 0.35)],
      texts=[dict(role='标题', text='三分钟学会', sub=('副标题', '超实用小技巧'), tpl='tpl-know-card', at=0.2, dur=3.0)], steps='第{n}步'),
    T('baby-grow', '宝宝成长', '亲子', '宝宝 成长 亲子 孩子 家庭 记录 可爱', '暖柔光线配手账标题和星星贴纸，适合记录宝宝成长点滴',
      n=8, lo=4, hi=24, beats=4, music='可爱', trans=[('dissolve', 0.6)], filter=('p_soft', 0.6), fx=dict(every=['glow']),
      texts=[dict(role='标题', text='小宝的第一年', sub=('副标题', '慢慢长大'), tpl='tpl-diary', at=0.3, dur=3.6)],
      stickers=[dict(name='pop-sparkle', at=0.5, dur=3.0, pos='右上', size=0.15, anim=['in-pop', 'loop-twinkle', 'out-fade'])]),
    T('dream-wedding', '梦幻婚礼', '情侣', '婚礼 求婚 浪漫 梦幻 婚纱 订婚', '由糊变清开场配柔光光斑和电影片名，适合婚礼和求婚记录',
      n=6, lo=3, hi=14, beats=8, music='温柔', trans=[('dissolve', 1.0)], filter=('p_clear', 0.6), fx=dict(every=['tpl-dream']),
      texts=[dict(role='标题', text='余生请多指教', sub=('副标题', '2026.05.20'), tpl='tpl-cinema', at=0.6, dur=4.0)]),
])


def O(name, label, kind, mode, dur, tags, desc, **k):
    k.setdefault('texts', [])
    k.setdefault('stickers', [])
    return name, dict(name=name, label=label, cat='片头' if kind == 'intro' else '片尾', kind=kind, mode=mode, dur=dur, tags=tags, desc=desc, **k)


OPENERS = dict([
    O('intro-title', '大标题开场', 'intro', 'before', 3.0, '片头 开场 大标题 标题', '深色渐变底上金色立体大字落下，自然切入正片，百搭开场',
      bg=('#1b2440', '#3a1f4d'), texts=[dict(role='标题', text='这期讲点不一样的', tpl='tpl-title', at=0.1, dur=2.8)]),
    O('intro-count', '倒计时', 'intro', 'before', 3.0, '片头 倒计时 321 开始 准备', '3、2、1 一个个弹出，最后一下闪白进正片',
      bg=('#101010', '#2b2b2b'), count=3, texts=[]),
    O('intro-cinema', '电影片名', 'intro', 'before', 3.5, '片头 电影 片名 电影感 黑场', '黑屏上慢慢放大浮出片名和一行小字，像电影开头',
      bg=('#000000', '#000000'), texts=[dict(role='片名', text='远方', sub=('副标题', '一部关于出发的短片'), tpl='tpl-cinema', at=0.3, dur=3.0)]),
    O('intro-diary', '手账开场', 'intro', 'before', 3.0, '片头 vlog 手账 日记 日期', '奶油色底上挂下一张手账标签，写标题和日期',
      bg=('#fbf1de', '#f3d9c4'), texts=[dict(role='标题', text='周末记录', sub=('日期', '6月6日 周六'), tpl='tpl-diary', at=0.2, dur=2.7)],
      stickers=[dict(name='pop-sparkle', at=0.5, dur=2.3, pos='右上', size=0.16, anim=['in-pop', 'loop-twinkle', 'out-fade'])]),
    O('intro-boom', '综艺爆炸开场', 'intro', 'before', 2.5, '片头 综艺 搞笑 爆炸 夸张', '黄色爆炸底上漫画大字砸下，带「名场面」贴纸',
      bg=('#ffcf3a', '#ff7a2f'), texts=[dict(role='标题', text='这也太离谱了', tpl='tpl-boom', at=0.1, dur=2.3)],
      stickers=[dict(name='word-epic', at=0.4, dur=2.0, pos='右下', size=0.22, anim=['in-slam', 'loop-shake-burst', 'out-pop'])]),
    O('intro-tech', '科技开场', 'intro', 'before', 3.0, '片头 科技 数码 赛博 未来', '深蓝底上霓虹字左右划入，开场故障闪一下',
      bg=('#06122b', '#0b3a5c'), texts=[dict(role='标题', text='AI 新消息', sub=('副标题', '三分钟看懂'), tpl='tpl-tech', at=0.2, dur=2.7)]),
    O('intro-place', '地名开场', 'intro', 'over', 3.5, '片头 旅行 地名 地点 叠在画面上', '不加底，直接叠在开头画面上：大地名划入，下面一行小字',
      texts=[dict(role='地名', text='大理', sub=('副标题', '苍山洱海'), tpl='tpl-travel', at=0.2, dur=3.2)]),
    O('intro-festive', '喜庆开场', 'intro', 'before', 3.0, '片头 春节 过年 喜庆 节日', '大红渐变底、喜庆金字，左右两盏灯笼',
      bg=('#c4161c', '#7d0a0f'), texts=[dict(role='标题', text='新春快乐', tpl='tpl-festive', at=0.2, dur=2.7)],
      stickers=[dict(name='fest-lantern', at=0.0, dur=3.0, pos='左上', size=0.2, anim=['in-hang', 'loop-pendulum']),
                dict(name='fest-lantern', at=0.0, dur=3.0, pos='右上', size=0.2, anim=['in-hang', 'loop-pendulum'])]),
    O('intro-know', '知识卡开场', 'intro', 'before', 3.0, '片头 知识 科普 教程 干货', '蓝色知识卡标题加一行副标题，干净利落',
      bg=('#eef4fb', '#d6e6f7'), texts=[dict(role='标题', text='今天聊聊', sub=('副标题', '为什么天是蓝的'), tpl='tpl-know-card', at=0.2, dur=2.7)]),
    O('outro-follow', '关注提示', 'outro', 'over', 3.5, '片尾 关注 订阅 关注我 下期见', '结尾画面叠出「+关注」按钮和指引箭头，引导观众关注',
      texts=[dict(role='提示', text='关注我，下期更精彩', art='art-sticker', anim=['in-rise', 'out-fade'], at=0.4, dur=3.0, y=-0.62, size=7)],
      stickers=[dict(name='pop-follow', at=0.2, dur=3.3, pos=(0, -0.3), size=0.3, anim=['in-elastic', 'loop-pulse', 'out-shrink']),
                dict(name='arrow-curve', at=0.6, dur=2.9, pos=(0.32, -0.12), size=0.17, anim=['in-pop', 'loop-tick', 'out-fade'])]),
    O('outro-triple', '一键三连', 'outro', 'over', 3.5, '片尾 点赞 收藏 转发 三连', '点赞、收藏、转发三个圆按钮依次弹出，叠在最后几秒画面上',
      texts=[dict(role='提示', text='喜欢就三连支持一下', art='art-sticker', anim=['in-rise', 'out-fade'], at=0.9, dur=2.5, y=-0.62, size=7)],
      stickers=[dict(name='pop-like', at=0.1, dur=3.3, pos=(-0.4, -0.3), size=0.2, anim=['in-pop', 'loop-heartbeat', 'out-shrink']),
                dict(name='pop-fav', at=0.35, dur=3.05, pos=(0, -0.3), size=0.2, anim=['in-pop', 'loop-pulse', 'out-shrink']),
                dict(name='pop-share', at=0.6, dur=2.8, pos=(0.4, -0.3), size=0.2, anim=['in-pop', 'loop-hop', 'out-shrink'])]),
    O('outro-next', '下期预告', 'outro', 'after', 3.0, '片尾 下期 预告 下期见 再见', '片尾接一张深色卡：「下期见」大字和一行预告',
      bg=('#141821', '#2a2f3d'), texts=[dict(role='标题', text='下期见', sub=('预告', '下期：一个人的旅行'), tpl='tpl-chapter', at=0.2, dur=2.7)]),
    O('outro-thanks', '谢谢观看', 'outro', 'after', 3.0, '片尾 谢谢 感谢观看 结束', '暖色渐变卡上「谢谢观看」柔光字',
      bg=('#2b1a12', '#5a3424'), texts=[dict(role='标题', text='谢谢观看', sub=('副标题', '我们下次见'), tpl='tpl-warm', at=0.2, dur=2.7)]),
    O('outro-black', '黑屏淡出', 'outro', 'over', 2.0, '片尾 黑场 淡出 结束 收尾', '最后 2 秒画面慢慢暗到全黑，声音一起淡掉', fade='#000000'),
    O('outro-white', '白屏淡出', 'outro', 'over', 2.0, '片尾 白场 淡出 梦幻 回忆', '最后 2 秒画面慢慢亮到全白，声音一起淡掉', fade='#ffffff'),
    O('outro-credits', '滚动字幕', 'outro', 'after', 6.0, '片尾 滚动字幕 演职员 鸣谢 字幕', '黑底上一列字从下往上慢慢滚过，像电影片尾',
      bg=('#000000', '#000000'), roll=['出品  小薇工作室', '剪辑  小薇', '拍摄  我和朋友们', '音乐  小薇配乐', '', '谢谢观看']),
    O('outro-bell', '打开小铃铛', 'outro', 'over', 3.0, '片尾 订阅 提醒 小铃铛 更新', '铃铛摇起来，提示「打开提醒，更新不错过」',
      texts=[dict(role='提示', text='打开提醒，更新不错过', art='art-sticker', anim=['in-rise', 'out-fade'], at=0.4, dur=2.5, y=-0.62, size=7)],
      stickers=[dict(name='pop-bell', at=0.1, dur=2.9, pos=(0, -0.28), size=0.22, anim=['in-drop', 'loop-alarm', 'out-shrink'])]),
])

ALL = {**TEMPLATES, **OPENERS}
CATS = sorted({t['cat'] for t in TEMPLATES.values()}, key=lambda c: list(t['cat'] for t in TEMPLATES.values()).index(c))
