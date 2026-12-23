"""按关键词搜预设和转场，按字的内容挑文字模板（给 pick 和 pack 用）。只有数据和纯计算，不读文件。"""
import re

from . import looks

# 搜索时互相认的近义词：搜左边任何一个，右边的也算搜到
SYN = [
    ('可爱', '萌', '卡通', '甜', '少女', '撒娇', '害羞'), ('科技', 'AI', '数码', '赛博', '电竞', '游戏'), ('高级', '奢侈', '品牌', '极简', '颁奖', '黑金'),
    ('复古', '怀旧', '港风', '老歌', '胶片', '八九十年代'), ('美食', '菜', '店', '探店', '吃', '咖啡', '火锅', '甜品'), ('旅行', '旅游', '海边', '城市', '自驾', '地名'),
    ('标题', '片名', '大标题', '片头'), ('字幕', '口播', '整条字幕'), ('人名', '嘉宾', '名字', '身份', '职务'), ('恐怖', '惊悚', '悬疑', '血', '吓', '灵异'),
    ('价格', '折扣', '促销', '电商', '限时', '秒杀'), ('搞笑', '吐槽', '笑点', '整活', '梗', '表情包'), ('温柔', '治愈', '情绪', '温馨'),
    ('节日', '春节', '过年', '喜庆', '红包', '生日', '开业'), ('运动', '比赛', '健身', '体育'), ('知识', '科普', '教程', '上课', '知识点', '名词解释'),
    ('综艺', '爆点', '夸张', '大字'), ('标签', '小标签', '贴纸', '徽章'), ('章节', '分段', '第一章', '排行', '第几步'), ('警告', '注意', '提醒', '风险'),
    ('霓虹', '夜景', '发光', '灯'), ('古风', '诗句', '书法', '楷体'), ('电影', '纪录片', '电影感'), ('vlog', 'Vlog', '生活记录', '日常', '手账', '记录'),
    ('慢', '安静', '克制'), ('快', '卡点', '快节奏', '节奏'), ('擦', '擦出', '擦掉', '蒙版', '拉开', '合上'), ('推', '翻页', '滑'),
]
KIND_OF = {'text-in': ('in', False), 'text-out': ('out', False), 'text-loop': ('loop', False), 'clip-in': ('in', True), 'clip-out': ('out', True),
           'clip-loop': ('loop', True), 'in': ('in', True), 'out': ('out', True), 'loop': ('loop', True), 'art': ('art', True), 'key': ('key', True),
           'tpl': ('tpl', True), 'transition': ('transition', True)}
PART_WORD = dict(transition='转场', **{'in': '入场', 'out': '出场', 'loop': '循环', 'art': '花字', 'key': '关键词高亮', 'tpl': '文字模板'})


def expand(word):
    w = word.lower()
    out = {w}
    for group in SYN:
        if any(w == g.lower() or (len(w) >= 2 and w in g.lower()) for g in group):
            out |= {g.lower() for g in group}
    return out


def rows():
    """每一条可搜的：(类, 名字, 中文名, 分组, 全文)。"""
    for n, s in looks.LIB.items():
        part = s['part']
        hay = ' '.join([n, s['label'], s.get('group', ''), ' '.join(s.get('mood', ())), s['desc'], PART_WORD[part]])
        if part == 'tpl':
            hay += ' ' + ' '.join(looks.LIB[x]['label'] for p in s['parts'] for x in p['names'])
        yield part, n, s['label'], s.get('group', ''), hay.lower(), s
    for n, (label, _, desc) in looks.TRANSITION_DESC.items():
        yield 'transition', n, label, '', f'{n} {label} {desc} 转场'.lower(), None


def search(words, kind=''):
    """回 [(分数, 类, 名字, 中文名, 分组, 说明)]，每个词（或它的近义词）都要搜到才算；名字、中文名里搜到的排前面。"""
    if kind and kind not in KIND_OF:
        raise ValueError(f'--kind 写 {"、".join(KIND_OF)} 之一，你写的是 {kind!r}。')
    words = [w.strip() for w in words if w.strip()]
    if not words:
        raise ValueError('写要搜的词，比如 cut style search 价格、cut style search 科技 标题。')
    part_want, clip_ok = KIND_OF.get(kind, ('', True))
    found = []
    for part, n, label, group, hay, s in rows():
        if part_want and part != part_want:
            continue
        if not clip_ok and s is not None and s.get('clip_only'):
            continue
        score = 0.0
        for w in words:
            alts = expand(w)
            best = 0.0
            for a in alts:
                exact = 1.0 if a == w.lower() else 0.6
                if a in n.lower() or a in label.lower():
                    best = max(best, 3 * exact)
                elif a and a in group.lower():
                    best = max(best, 2 * exact)
                elif a in hay:
                    best = max(best, 1 * exact)
            if not best:
                break
            score += best
        else:
            desc = s['desc'] if s is not None else looks.TRANSITION_DESC[n][2]
            found.append((score, part, n, label, group, desc))
    order = {p: i for i, p in enumerate(('tpl', 'art', 'in', 'out', 'loop', 'key', 'transition'))}
    found.sort(key=lambda r: (-r[0], order[r[1]], r[2]))
    return found


def say_search(words, kind='', limit=20, starred=()):
    from . import three_hint
    three = three_hint.say(words, kind=kind)   # 搜三维的：先指到 anim 的三维模板（加了 --kind 入场、转场这些时不提）
    found = search(words, kind)
    if starred:   # 收藏的（favs.py）排最前面、带 ★
        star = set(starred)
        found.sort(key=lambda r: r[2] not in star)
        found = [(sc, p, ('★ ' if n in star else '') + n, *rest) for sc, p, n, *rest in found]
    what = ' '.join(words) + (f'（只看 {kind}）' if kind else '')
    if not found:
        return (three + '\n' if three else '') + (f'没搜到「{what}」的花字和转场。换个说法（比如用途：价格、人名、片头；样子：发光、立体、霓虹；调子：综艺、温柔、科技），'
                                                    '或者 cut style list 看各类全表。')
    out = ([three, ''] if three else []) + [f'搜「{what}」找到 {len(found)} 种{"平面的花字和转场" if three else ""}，最贴的排前面：']
    for score, part, n, label, group, desc in found[:limit]:
        where = PART_WORD[part] + (f'·{group}' if group else '')
        out.append(f'- {n} {label}（{where}）：{desc}')
    if len(found) > limit:
        out.append(f'另外还有 {len(found) - limit} 种，多写一个词缩小范围，或加 --kind 类。')
    out.append('套用：cut style 集名 名字 片段编号（模板单独写，第一个片段当主字）；转场：cut set 集名 片段 transition=名字:秒。')
    return '\n'.join(out)


# ---------- 按字的内容挑模板 ----------
# 每类：(认法, 能用的模板按顺序)。认法是正则；pair=True 只在有主字加副字两行时用。
CLASSES = [
    ('步骤', re.compile(r'^(第[一二三四五六七八九十\d]+步|步骤|方法[一二三四五六七八九十\d]|step\s*\d)', re.I), ['tpl-steps']),
    ('章节', re.compile(r'^(第[一二三四五六七八九十百\d]+[章节集部篇回]|part\s*\d+|chapter|top\s*\d+|no\.?\s*\d+|\d{1,2}$|[一二三四五六七八九十][、.])', re.I),
     ['tpl-chapter-num', 'tpl-chapter', 'tpl-chapter-chalk', 'tpl-chapter-minimal']),
    ('价格', re.compile(r'[¥￥$]|\d+(\.\d+)?\s*(元|块|折)|折扣|优惠|特价|秒杀|包邮|到手'), ['tpl-price']),
    ('节日', re.compile(r'新年|春节|过年|快乐|恭喜|生日|开业|元旦|中秋|圣诞|红包'), ['tpl-festive']),
    ('惊吓', re.compile(r'救命|恐怖|吓死|鬼|诡异|惊悚|毛骨悚然'), ['tpl-scare']),
    ('警告', re.compile(r'注意|警告|千万|不要|危险|小心|别再|禁止'), ['tpl-warning']),
    ('推荐', re.compile(r'推荐|好评|正确|必买|已完成|满分|✓|✔|👍'), ['tpl-good', 'tpl-tag']),
    ('重点', re.compile(r'重点|必看|新品|划重点|关键|核心'), ['tpl-tag', 'tpl-good']),
    ('引文', re.compile(r'^[「“"『].+[」”"』]$|——'), ['tpl-quote']),
    ('地点', re.compile(r'\d{4}\s*[./年-]\s*\d{1,2}|\d{1,2}月\d{1,2}日|📍|[一-龥]{1,8}(市|省|县|区|路|街|镇|村|岛|山|湖|站|机场)$'),
     ['tpl-travel', 'tpl-location', 'tpl-diary']),
    ('美食', re.compile(r'好吃|美食|菜|面$|饭|店|咖啡|奶茶|火锅|烧烤|甜品|小吃|探店'), ['tpl-wood', 'tpl-food']),
    ('提问', re.compile(r'什么是|为什么|怎么|如何|[?？]$'), ['tpl-know-card', 'tpl-bubble']),
    ('害羞', re.compile(r'害羞|可爱|心动|喜欢|好萌|宝宝|撒娇'), ['tpl-shy', 'tpl-cute']),
    ('爆点', re.compile(r'绝了|炸了|砰|哇|啊+|离谱|笑死|破防|[!！]{1,3}$'), ['tpl-boom', 'tpl-variety', 'tpl-glitch']),
]
NAME_PAIR = ['tpl-lower-third', 'tpl-name-gold', 'tpl-name-minimal', 'tpl-name-variety']
TITLE_BY_MOOD = {'综艺': ['tpl-title', 'tpl-variety', 'tpl-cute'], '科技': ['tpl-cyber', 'tpl-tech', 'tpl-neon'], '正式': ['tpl-cinema', 'tpl-luxury', 'tpl-chapter'],
                 '温柔': ['tpl-warm', 'tpl-travel', 'tpl-cinema'], '复古': ['tpl-hk', 'tpl-luxury', 'tpl-diary'], '紧张': ['tpl-boom', 'tpl-glitch', 'tpl-warning']}
PAIR_BY_MOOD = {'综艺': ['tpl-name-variety', 'tpl-travel'], '科技': ['tpl-cyber', 'tpl-tech', 'tpl-know-card'], '正式': ['tpl-cinema', 'tpl-luxury', 'tpl-chapter'],
                '温柔': ['tpl-warm', 'tpl-travel', 'tpl-cinema'], '复古': ['tpl-hk', 'tpl-luxury', 'tpl-diary'], '紧张': ['tpl-cyber', 'tpl-know-card']}


def classify(text):
    t = str(text or '').strip()
    for name, rx, tpls in CLASSES:
        if rx.search(t):
            return name, tpls
    return '', []


def looks_like_name(main, sub):
    """主字短（2 到 8 个字）、副字像身份（不超过 16 个字），当人名条。"""
    a, b = str(main or '').strip(), str(sub or '').strip()
    return 1 < len(a) <= 8 and 0 < len(b) <= 16 and not re.search(r'[，。！？,.!?]', a)


def pick_template(text, mood, rgb=None, sub=None):
    """按字的内容和调子挑一套模板。sub 是副字（有的话只挑两层的模板）。rgb 是量到的底下颜色，用来避开在这个底上看不清的花字。
    回 (模板名, 为什么)。"""
    two = sub is not None
    if two and looks_like_name(text, sub):
        kind, cands = '人名', NAME_PAIR
        cands = sorted(cands, key=lambda n: mood not in looks.LIB[n]['mood'])
    else:
        kind, cands = classify(text)
        if two:
            cands = [n for n in cands if len(looks.LIB[n]['parts']) >= 2]
        if not cands:
            kind = ''
            cands = (PAIR_BY_MOOD if two else TITLE_BY_MOOD).get(mood) or TITLE_BY_MOOD['正式']
    best, why_cr = None, ''
    for n in cands:
        art = looks.LIB[n]['parts'][0]['names'][0]
        cr = looks.art_contrast(art, rgb)[0] if rgb is not None else 9
        score = (1 if mood in looks.LIB[n]['mood'] else 0) + (1 if cr >= 4.5 else 0.5 if cr >= 3 else -2) - cands.index(n) * 0.1
        if best is None or score > best[0]:
            best, why_cr = (score, n), (f'，主字的{looks.LIB[art]["label"]}在这个底上对比度 {cr:.1f}:1' if rgb is not None else '')
    n = best[1]
    if kind == '人名':
        why = f'两行字，上面「{str(text)[:8]}」短、下面像身份，当人名条'
    elif kind:
        why = f'字里有{kind}的意思（「{str(text)[:12]}」），用{looks.LIB[n]["group"]}里的这套'
    else:
        why = f'看不出特别的用途，当{"带副字的" if two else ""}标题，按调子「{mood}」挑'
    return n, why + why_cr
