"""MG 模板：几个参数直接出一场能渲的动画（不用手写），给 anim add 用。
每个模板回一段场景片段（HTML + style + script），根节点 id 是 s<场号>，动画用 anime.js v4 写、用 scene() 登记，时间从本场 0 秒算。
第一版求能用：朴素、稳，不求花。"""
import html
import json
import re
from decimal import Decimal

from . import card_size
from .work import Bad

# 模板名：(一行说明, 要的字段, 默认时长)
MG = {
    '要点': ('把口播里讲的意思弹成字卡就用它（要点卡、重点、步骤）：一个标题加 2 到 6 条，一条一条弹出来；叠在实拍上写 --says 集名@起-止，软件照那几秒讲的话填字、逐行核对', 'title items', 5.0),
    '金句': ('把口播里的一句话弹成字卡就用它：逐字出现，下面可以带出处；叠在实拍上同样写 --says 集名@起-止', 'quote [source]', 4.0),
    '标题': ('大标题弹出、副标题跟上。只放用户给定的字、片名、章节名；口播里讲的意思别用它，软件不核对，用要点或金句', 'title [sub]', 3.0),
    '数字': ('一个数字从 0 涨到目标值，带单位和说明，讲数据时用；放进时间线时照口播，说到这个数以前就停稳', 'value [unit] [label]', 3.0),
    '柱状': ('1 到 6 根柱子长出来、数字跟着涨，比大小用；写百分号（甲=68%）就按满格 100 算，只有一个占比就写一根', 'bars [title]', 4.5),
}
HAND = '手写'
DEFAULT_BG, DEFAULT_COLOR = '#11131f', '#8b6cff'
COLOR = re.compile(r'^#?[0-9a-fA-F]{6}$')


def color(v, what):
    if v in (None, ''):
        return None
    if not COLOR.match(str(v)):
        raise Bad(f'{what} 写 6 位的颜色，比如 8b6cff（不用写 #）。你写的是 {v!r}。')
    return '#' + str(v).lstrip('#').lower()


def need(text, key, what, limit):
    v = (text.get(key) or '').strip()
    if not v:
        raise Bad(f'这个模板要写 {what}（--{key}）。')
    if len(v) > limit:
        raise Bad(f'{what} 太长了（{len(v)} 个字，最多 {limit} 个）。字多就拆成两场，或者换「要点」模板。')
    return v


def optional(text, key, what, limit):
    return need(text, key, what, limit) if (text.get(key) or '').strip() else ''


def items_of(raw, lo, hi, what, limit=24):
    parts = [x.strip() for x in re.split(r'[|｜\n]', str(raw or '')) if x.strip()]
    if not lo <= len(parts) <= hi:
        raise Bad(f'{what} 要 {lo} 到 {hi} 条，用 | 隔开，比如 --items "第一条|第二条|第三条"。现在是 {len(parts)} 条。')
    for p in parts:
        if len(p) > limit:
            raise Bad(f'「{p[:10]}…」太长（{len(p)} 个字，每条最多 {limit} 个），说短一点。')
    return parts


def bars_of(raw):
    out = []
    for part in [x.strip() for x in re.split(r'[,，|｜\n]', str(raw or '')) if x.strip()]:
        m = re.fullmatch(r'(.{1,12}?)\s*[=＝:：]\s*(-?\d+(?:\.\d+)?)\s*([%％]?)', part)
        if not m:
            raise Bad(f'--bars 每根写成 名字=数，用逗号隔开，比如 --bars "去年=120,今年=310"。这一根看不懂：{part!r}。')
        out.append((m.group(1).strip(), float(m.group(2)), '%' if m.group(3) else ''))
    if not 1 <= len(out) <= 6:
        raise Bad(f'--bars 要 1 到 6 根，现在是 {len(out)} 根。')
    if len({p for _, _, p in out}) > 1:   # 单位混着写：不替成员改数，也没法在一张图里比高矮
        some, none = '、'.join(n for n, _, p in out if p), '、'.join(n for n, _, p in out if not p)
        raise Bad(f'--bars 的单位不一样：{some} 写了百分号，{none} 没写，画在同一张图里高矮没法比。都是百分比就每根都写 %，都是数量就都不写；本来就是两种，分成两张图（两场，或两个动画）。')
    if any(v < 0 for _, v, _ in out):
        raise Bad('--bars 的数不能是负的。')
    return out


def full(bars):
    """满格是多少：最大的那个数。一根、或者每根都写了百分号：是占比，按满格 100 长（68 长到 68%），不是一下子顶满。"""
    top = max(v for _, v, _ in bars) or 1
    return max(top, 100) if len(bars) == 1 or all(p for _, _, p in bars) and top <= 100 else top


def number_of(raw):
    m = re.fullmatch(r'\s*(-?\d+(?:\.\d+)?)\s*', str(raw or ''))
    if not m:
        raise Bad(f'--value 写一个数，比如 --value 3.5 或 --value 12000。你写的是 {raw!r}。')
    return m.group(1)


def esc(s):
    return html.escape(str(s), quote=True)


def pieces(text):
    """和 chars 一样一个个出来，标点跟着前一个字走，英文一个词一段（折行时不拆开）。"""
    return ''.join('<span class="ch">' + ('&nbsp;' if c == ' ' else esc(c)) + '</span>' for c in card_size.pieces(text))


def chars(text):
    """一个字一个 span，好让它们一个个出来（空格保留宽度）。"""
    return ''.join('<span class="ch">' + ('&nbsp;' if c == ' ' else esc(c)) + '</span>' for c in text)


PLACES = {'左': 'left', '右': 'right', '上': 'top', '下': 'bottom', '中': 'center',
          '左上': 'top-left', '右上': 'top-right', '左下': 'bottom-left', '右下': 'bottom-right'}   # 四个角：叠在实拍上的小图表、人名条常放角上


CORNERS = ('top-left', 'top-right', 'bottom-left', 'bottom-right')
CORNER_SCALE = 0.55   # 角上的叠层是小图表、人名条：字、柱子、框整体按这个比例缩小，不压到画面里的人


def place_css(root, u, place, center, inner=None):
    """叠层的字放哪：左右各占三成多宽，上、下、中按内容宽窄居中，四个角按内容宽窄、贴着角。字下面垫一块半透明深色，底下是浅色、深色画面都看得清。"""
    corner = '48%' if center != 50 else '34%'   # 竖屏（中心放在 45% 高的那种）角上的框宽一些，不然数字、几根柱子挤出框
    inner = inner or u   # 框里的留白跟着字的大小走（角上缩小了，留白也缩）
    snug = f'left:50%;right:auto;width:max-content;max-width:calc(100% - {12 * u:.0f}px);box-sizing:border-box'   # 上、下、中：框跟着字的宽窄走，不横贯整个画面
    pos = {'left': f'left:{5 * u:.0f}px;right:auto;width:34%;top:50%;transform:translateY(-50%)',
           'right': f'left:auto;right:{5 * u:.0f}px;width:34%;top:50%;transform:translateY(-50%)',
           'top': f'{snug};top:{6 * u:.0f}px;transform:translateX(-50%)',
           'bottom': f'{snug};top:auto;bottom:{8 * u:.0f}px;transform:translateX(-50%)',
           'center': f'{snug};top:{center}%;transform:translate(-50%,-50%)',
           'top-left': f'left:{5 * u:.0f}px;right:auto;width:max-content;max-width:{corner};box-sizing:border-box;top:{6 * u:.0f}px;transform:none',
           'top-right': f'left:auto;right:{5 * u:.0f}px;width:max-content;max-width:{corner};box-sizing:border-box;top:{6 * u:.0f}px;transform:none',
           'bottom-left': f'left:{5 * u:.0f}px;right:auto;width:max-content;max-width:{corner};box-sizing:border-box;top:auto;bottom:{8 * u:.0f}px;transform:none',
           'bottom-right': f'left:auto;right:{5 * u:.0f}px;width:max-content;max-width:{corner};box-sizing:border-box;top:auto;bottom:{8 * u:.0f}px;transform:none'}[place]
    return (f'{root} .box{{{pos};background:rgba(8,10,18,.55);padding:{3 * inner:.0f}px {4 * inner:.0f}px;border-radius:{2 * inner:.0f}px;'
            f'text-shadow:0 {0.3 * u:.1f}px {1.2 * u:.1f}px rgba(0,0,0,.7)}}')


def frame(sid, size, body, style, script, bg, dur, clear=False, place='left', where='', k=0):
    """一场的外壳：底色、居中的内容框、最后 0.35 秒淡出。clear：叠在别的场上（--over），不铺底色，字带阴影看得清。where：框摆在哪（card_size 算好的）；k：标题、数字、柱状画成原来的几成。"""
    w, h = size
    portrait = h >= w * 1.5
    u = min(w, h) / 100 * (1.3 if portrait else 1)   # 1u = 短边的 1%；竖屏在手机上看，字放大一些
    inner = u * k if k else u * CORNER_SCALE if clear and place in CORNERS else u   # 叠在角上：字和图形按小一号画
    center = 45 if portrait else 50   # 竖屏中心放在 45% 高，下面留给平台的按钮和字幕
    root = f'#s{sid}'
    css = (f'{root} .bg{{position:absolute;inset:0;background:radial-gradient(ellipse at 50% {center}%, {bg} 0%, {shade(bg, -0.45)} 100%)}}'
           f'{root} .box{{position:absolute;left:{6 * u:.0f}px;right:{6 * u:.0f}px;top:{center}%;transform:translateY(-50%);color:#fff;text-align:center}}'
           f'{root} .ch{{display:inline-block}}' + style.replace('ROOT', root).replace('Upx', f'{inner:.3f}px')
           + (low_css(root, u, where, inner) if k else fit_css(root, size, where, clear) if where else place_css(root, u, place, center, inner) if clear else ''))
    out_at = max(0, int(dur * 1000) - 350)
    js = ('(function(){var R="' + root + '";var tl=anime.createTimeline({autoplay:false,defaults:{ease:"outCubic"}});'
          + script.replace('ROOT', root) +
          (f'tl.add(R+" .box",{{opacity:[1,0],duration:350,ease:"inQuad"}},{out_at});' if dur >= 1.5 else '') +
          f'scene(tl,"{sid}");}})();')
    return (('' if clear else '<div class="bg"></div>') + f'<div class="box">{body}</div>\n<style>{css}</style>\n<script>{js}</script>\n')


def low_css(root, u, where, inner):
    """标题、数字、柱状：位置照 card_size，底和留白照这几张自己的。"""
    return (f'{root} .box{{{where};box-sizing:border-box;background:rgba(8,10,18,.55);padding:{3 * inner:.0f}px {4 * inner:.0f}px;border-radius:{2 * inner:.0f}px;'
            f'text-shadow:0 {0.3 * u:.1f}px {1.2 * u:.1f}px rgba(0,0,0,.7)}}{root} .t{{text-wrap:balance}}')


def fit_css(root, size, where, clear):
    """讲话内容的字卡：框照 card_size 算好的摆。叠在画面上的垫深一点的底，亮的桌面、白墙上也看得清。"""
    (py, px), short = card_size.pad(size), min(size)
    base = f'background:rgba(8,10,18,.68);border-radius:{short * 0.022:.0f}px;padding:{py:.0f}px {px:.0f}px;text-shadow:0 {short * 0.003:.1f}px {short * 0.012:.1f}px rgba(0,0,0,.6)' if clear else ''
    return f'{root} .box{{{where};box-sizing:border-box;{base}}}'


def shade(hexcolor, k):
    r, g, b = (int(hexcolor[i:i + 2], 16) for i in (1, 3, 5))
    f = (lambda c: round(c * (1 + k))) if k < 0 else (lambda c: round(c + (255 - c) * k))
    return '#' + ''.join(f'{max(0, min(255, f(c))):02x}' for c in (r, g, b))


def figures_in(roll):
    """柱状图上的数什么时候出来：一根接一根淡入（第 k 根在 1.1 + 0.14k 秒全看得见）。roll 是每根最晚第几毫秒要看得见（口播说到它的那一刻），比这早就提前出；来不及淡入的，一开始就在。"""
    if roll is None:
        return 'tl.add(R+" .num",{opacity:[0,1],y:[16,0],duration:400,delay:anime.stagger(140)},700);'
    out = ''
    for k, last in enumerate(roll):
        ready = 1100 + 140 * k if last is None else min(1100 + 140 * k, max(0, int(last)))
        fade = min(400, ready)
        out += (f'tl.add(R+" .c:nth-child({k + 1}) .num",{{opacity:[0,1],y:[16,0],duration:{fade}}},{ready - fade});' if fade >= 100
                else f'tl.add(R+" .c:nth-child({k + 1}) .num",{{opacity:[1,1],y:[0,0],duration:1}},0);')
    return out


def make(template, sid, size, dur, text, bg=None, accent=None, clear=False, place='左', roll=None, fit=None, scaled=None):
    """模板名 → 场景片段文字。text 是字段字典（title、sub、items、value、unit、label、quote、source、bars）。
    roll 见 lands.py：数字卡滚多少毫秒（0 是不滚），柱状图每根柱子的数最晚第几毫秒要看得见；None 是以前做的，照以前的样子出。
    fit：标题、数字、柱状三种竖屏放上面、下面时落在平台界面盖不到的那一段；要点、金句卡照 card_size 定字号和位置，写着数的是最高占画面高的几成（那几秒的脸让出来的）；没有的是以前做的，照以前的样子出。
    scaled：柱状图的柱子高低严格照数。None 是以前画的，高的那几根画矮了（顶上的数和底下的名字占了它的地方）；老画法只留着认以前的场景文件手改过没有，重出就换新的。"""
    where, k, high = '', 0, 0
    if fit and clear and template in card_size.OTHERS and card_size.tall(size) and (spot := PLACES.get(place or '左', 'left')) not in ('left', 'right', 'center'):
        where, (k, high) = card_size.spot(size, spot, clear)[0], card_size.small(template, shown(template, text), size)
    aside = max(4, card_size.least(k)) if k else 4   # 说明那一行几格
    bg, accent = color(bg, '--bg') or DEFAULT_BG, color(accent, '--color') or DEFAULT_COLOR
    ms = int(dur * 1000)
    if template == '标题':
        title, sub = need(text, 'title', '标题', 24), optional(text, 'sub', '副标题', 40)
        body = f'<div class="t">{chars(title)}</div><div class="bar"></div>' + (f'<div class="s">{esc(sub)}</div>' if sub else '')
        size_t = title_px(title)
        style = (f'ROOT .t{{font-size:calc({size_t}*Upx);font-weight:800;letter-spacing:calc(0.3*Upx);line-height:1.2}}'
                 f'ROOT .bar{{width:calc(18*Upx);height:calc(0.9*Upx);margin:calc(3*Upx) auto;background:{accent};border-radius:99px;transform-origin:50% 50%}}'
                 f'ROOT .s{{font-size:calc({max(3.6, card_size.least(k)) if k else 3.6:.3g}*Upx);opacity:.85}}')
        script = ('tl.add(R+" .ch",{y:["60%","0%"],opacity:[0,1],scale:[0.6,1],duration:520,delay:anime.stagger(45),ease:"outBack(1.6)"},0);'
                  'tl.add(R+" .bar",{scaleX:[0,1],duration:480},300);'
                  + ('tl.add(R+" .s",{y:[24,0],opacity:[0,0.85],duration:500},520);' if sub else ''))
    elif template == '要点':
        title, items = need(text, 'title', '标题', 20), items_of(text.get('items'), 2, 6, '要点')
        lis = ''.join(f'<li><i></i><span>{esc(x)}</span></li>' for x in items)
        body = f'<div class="t">{esc(title)}</div><ul>{lis}</ul>'
        style = (f'ROOT .box{{text-align:left}}ROOT .t{{font-size:calc(6*Upx);font-weight:800;margin-bottom:calc(4*Upx)}}'
                 f'ROOT ul{{list-style:none;margin:0;padding:0}}ROOT li{{display:flex;align-items:center;font-size:calc(4.2*Upx);margin:calc(2.4*Upx) 0}}'
                 f'ROOT li i{{flex:none;width:calc(2.2*Upx);height:calc(2.2*Upx);border-radius:50%;background:{accent};margin-right:calc(2.4*Upx)}}')
        if fit:
            where, big, small, _, (lead, row, gap) = card_size.points(title, items, size, clear, PLACES.get(place or '左', 'left'), None if fit is True else fit)
            dot, apart, edge = card_size.bullet(size)
            body = f'<div class="in">{body}</div>'
            style = (f'ROOT .box{{text-align:left;display:grid;justify-content:center}}ROOT .t{{text-wrap:balance;font-size:{big:.1f}px;font-weight:900;line-height:{lead};margin-bottom:{small * 0.3:.1f}px}}'
                     f'ROOT ul{{list-style:none;margin:0;padding:0}}ROOT li{{display:flex;align-items:flex-start;font-size:{small:.1f}px;font-weight:700;line-height:{row}}}'
                     f'ROOT li+li{{margin-top:{small * gap:.1f}px}}ROOT li i{{flex:none;width:{small * dot:.1f}px;height:{small * dot:.1f}px;margin:{small * (row - dot) / 2:.1f}px {small * apart:.1f}px 0 {small * edge:.1f}px;border-radius:50%;background:{accent}}}')
        gap = max(180, min(600, int((ms - 1400) / max(1, len(items)))))
        script = ('tl.add(R+" .t",{x:[-40,0],opacity:[0,1],duration:500},0);'
                  f'tl.add(R+" li",{{x:[60,0],opacity:[0,1],duration:450,delay:anime.stagger({gap})}},350);'
                  f'tl.add(R+" li i",{{scale:[0,1],duration:400,delay:anime.stagger({gap}),ease:"outBack(2)"}},350);')
        available = ms - (350 if dur >= 1.5 else 0)
        if 350 + 450 + gap * (len(items) - 1) + 100 > available:
            script = ''
    elif template == '数字':
        value, unit, label = number_of(text.get('value')), optional(text, 'unit', '单位', 6), optional(text, 'label', '说明', 30)
        places = len(value.split('.')[1]) if '.' in value else 0
        body = f'<div class="n"><span class="v">0</span><span class="u">{esc(unit)}</span></div>' + (f'<div class="l">{esc(label)}</div>' if label else '')
        style = (f'ROOT .n{{font-size:calc(16*Upx);font-weight:900;font-variant-numeric:tabular-nums;color:{accent};line-height:1}}'
                 f'ROOT .u{{font-size:calc(6*Upx);margin-left:calc(1*Upx);color:#fff}}ROOT .l{{font-size:calc({aside:.3g}*Upx);margin-top:calc(3*Upx);opacity:.85}}' + 'ROOT .n{white-space:nowrap}' * bool(k))
        run = max(min(ms - 600, 1800), int(ms * 0.6), 1)   # 涨多久（毫秒）：一般 1.8 秒；很短的场（0.5 秒起）也留出时间，不会除以 0 或负数
        if roll is not None:   # 说到这个数以前就停稳（lands.py）
            run = max(0, min(int(roll), int(ms * 0.6)))
        fade = '[0,1]' if run else '[1,1]'   # 来不及滚的，也来不及淡入：数字和卡一起出来
        script = (f'tl.add(R+" .n",{{scale:[0.7,1],opacity:{fade},duration:450,ease:"outBack(1.8)"}},0);'
                  + ('tl.add(R+" .l",{y:[20,0],opacity:[0,0.85],duration:450},350);' if label else '') +
                  # 数字自己按时间算，不靠回调：每一帧都一样
                  f'var v=document.querySelector(R+" .v"),T={json.dumps(float(value))},P={places};'
                  f'scene({{seek:function(ms){{var k={f"Math.max(0,Math.min(1,ms/{run}))" if run else "1"};k=1-Math.pow(1-k,3);'
                  f'v.textContent=(T*k).toLocaleString("zh-CN",{{minimumFractionDigits:P,maximumFractionDigits:P}})}},pause:function(){{}}}},"{sid}");')
    elif template == '金句':
        quote, source = need(text, 'quote', '金句', 40), optional(text, 'source', '出处', 30)
        body = f'<div class="m">“</div><div class="q">{chars(quote)}</div>' + (f'<div class="src">—— {esc(source)}</div>' if source else '')
        size_q = 6.5 if len(quote) <= 14 else 5 if len(quote) <= 26 else 4.2
        style = (f'ROOT .m{{font-size:calc(18*Upx);line-height:.6;color:{accent};font-family:serif}}'
                 f'ROOT .q{{font-size:calc({size_q}*Upx);font-weight:700;line-height:1.45}}ROOT .src{{font-size:calc(3.4*Upx);margin-top:calc(4*Upx);opacity:.8}}')
        if fit:
            where, big, _, rows = card_size.quote(quote, source, size, clear, PLACES.get(place or '左', 'left'), None if fit is True else fit)
            said = '<br>'.join(pieces(x) for x in rows or [quote])
            body = '<div class="in">' + body.replace(chars(quote), said) + '</div>'
            style = (f'ROOT .box{{text-align:left;display:grid;justify-content:center}}ROOT .m{{font-size:{big * 1.7:.1f}px;line-height:1;height:{big * 0.72:.1f}px;color:{accent};font-family:serif}}'
                     f'ROOT .q{{{f"white-space:nowrap;margin-right:-{card_size.hang(rows) * big:.1f}px" if rows else "text-wrap:balance"};font-size:{big:.1f}px;font-weight:800;line-height:1.3}}ROOT .src{{font-size:{min(size) * 0.05:.1f}px;line-height:1.5;opacity:.85}}')
        per = max(20, min(70, int((ms - 1500) / max(1, len(quote)))))
        script = ('tl.add(R+" .m",{scale:[0,1],opacity:[0,1],duration:500,ease:"outBack(2)"},0);'
                  f'tl.add(R+" .ch",{{opacity:[0,1],y:[12,0],duration:300,delay:anime.stagger({per})}},250);'
                  + (f'tl.add(R+" .src",{{opacity:[0,0.8],x:[30,0],duration:450}},{250 + per * len(quote)});' if source else ''))
    elif template == '柱状':
        bars, title = bars_of(text.get('bars')), optional(text, 'title', '标题', 20)
        top = full(bars)
        num, lab = (5.6, 5.2) if k or clear and PLACES.get(place or '左') in CORNERS else (3.6, 3.4)   # 角上的图整体缩小了，数和名字照旧那么小就看不清
        if scaled:   # 上面一行是数和柱子，下面一行是名字：每根的上面那行一样高，先扣掉数占的，剩下的照数分。名字折几行都只占下面那行，不会把哪一根挤矮
            cols = ''.join(f'<div class="c"><div class="a"><div class="num">{esc(fmt(v) + p)}</div><div class="b" style="--v:{v / top:.6g}"></div></div><div class="lb">{esc(n)}</div></div>' for n, v, p in bars)
            rows = (f'ROOT .g{{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,max-content);grid-template-rows:minmax(calc({14 if k else 24}*Upx),1fr) auto;justify-content:center;column-gap:calc({2 if k and len(bars) > 4 else 4}*Upx);min-height:{f"{high:.0f}px" if k else "calc(48*Upx)"}}}'
                    f'ROOT .c{{display:contents}}ROOT .a{{display:flex;flex-direction:column;align-items:center;justify-content:flex-end;min-width:0}}'
                    f'ROOT .b{{flex:none;height:calc((100% - {num * 1.2 + 1.2:.2f}*Upx)*var(--v))}}ROOT .num{{flex:none;line-height:1.2;white-space:nowrap}}')
        else:
            cols = ''.join(f'<div class="c"><div class="num">{esc(fmt(v, True) + p)}</div><div class="b" style="height:{max(2, v / top * 100):.1f}%"></div><div class="lb">{esc(n)}</div></div>' for n, v, p in bars)
            rows = (f'ROOT .g{{display:flex;align-items:flex-end;justify-content:center;gap:calc(4*Upx);height:calc(48*Upx)}}'
                    f'ROOT .c{{display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;flex:0 1 auto;min-width:0}}')
        body = (f'<div class="t">{esc(title)}</div>' if title else '') + f'<div class="g">{cols}</div>'
        # 每一列按柱子名字的整行宽排（角上的卡片按内容宽窄，「客流高峰」不再拆成两行）；放不下时各列一起缩，名字才折行、柱子跟着变细，不挤出画面
        style = (f'ROOT .t{{font-size:calc(5.5*Upx);font-weight:800;margin-bottom:calc(4*Upx)}}' + rows +
                 f'ROOT .b{{width:calc(12*Upx);max-width:100%;background:{accent};border-radius:calc(1*Upx) calc(1*Upx) 0 0;transform-origin:50% 100%}}'
                 f'ROOT .num{{font-size:calc({num}*Upx);font-weight:700;margin-bottom:calc(1.2*Upx)}}ROOT .lb{{font-size:calc({lab}*Upx);margin-top:calc(1.6*Upx);opacity:.9;text-align:center}}')
        if k:   # 竖屏那一段只有那么高：标题、名字的行距收紧，省下来的给柱子
            style += f'ROOT .t{{line-height:{card_size.CHART["row"]};margin-bottom:calc(2*Upx)}}ROOT .lb{{line-height:{card_size.CHART["row"]}}}'
        script = (('tl.add(R+" .t",{y:[-30,0],opacity:[0,1],duration:450},0);' if title else '') +
                  'tl.add(R+" .b",{scaleY:[0,1],duration:900,delay:anime.stagger(140),ease:"outExpo"},250);'
                  + figures_in(roll) +
                  'tl.add(R+" .lb",{opacity:[0,0.9],duration:400,delay:anime.stagger(140)},250);')
    else:
        raise Bad(f'没有叫 {template} 的模板。用 anim list 看有哪些。')
    return frame(sid, size, body, style, script, bg, dur, clear, PLACES.get(place or '左', 'left'), where, k)


def title_px(title):
    return 9 if len(title) <= 8 else 7 if len(title) <= 14 else 5.2


def shown(template, text):
    """标题、数字、柱状这张卡上的字，算大小用。"""
    def said(k, n):
        return optional(text, k, {'sub': '副标题', 'unit': '单位', 'label': '说明', 'title': '标题'}[k], n)
    if template == '标题':
        title = need(text, 'title', '标题', 24)
        return dict(title=title, sub=said('sub', 40), px=title_px(title))
    if template == '数字':
        value = float(number_of(text.get('value')))
        return dict(value=f'{value:,.{len(str(number_of(text.get("value"))).partition(".")[2])}f}', unit=said('unit', 6), label=said('label', 30))
    return dict(title=said('title', 20))


def on_card(template, text):
    """这张要点、金句卡上的字，理好了的。"""
    if template == '要点':
        return dict(title=(text.get('title') or '').strip(), items=items_of(text.get('items'), 2, 6, '要点'))
    return dict(quote=(text.get('quote') or '').strip(), source=optional(text, 'source', '出处', 30))


def crowded(template, size, text, clear, place):
    """要点、金句卡字缩到最小一档还放不下：回它占画面高的百分之几，放得下回 0。"""
    place = PLACES.get(place or '左', 'left')
    deep = card_size.depth(template, on_card(template, text), size, place) if clear else 0
    return round(deep / size[1] * 100) if deep > card_size.spot(size, place, clear)[2] + 1 else 0


def fmt(v, old=False):
    """图上写的数就是成员写的那个：1234567.5 不写成 1.23457e+06，10000.25 不写成 10000.2。除不尽的一长串才收短，整数部分一位不少。old：以前只留六位。"""
    if float(v).is_integer() or old:
        return str(int(v)) if float(v).is_integer() else f'{v:g}'
    d = Decimal(repr(float(v)))
    return format((d if len(d.as_tuple().digits) <= 10 else round(d, max(2, 5 - d.adjusted()))).normalize(), 'f')


def hand_skeleton(sid, dur):
    """手写场的起头：成员照着在这个文件里写这一场（一场一个小文件，写到一半断了只重写这一场）。"""
    return (f'<!-- 第 {sid} 场，{dur:g} 秒。只写这一场的片段（不要 html、head、body），根节点 id 是 s{sid}，选择器都以 #s{sid} 开头。\n'
            f'     动画用 anime.js v4：var tl=anime.createTimeline({{autoplay:false}}); tl.add("#s{sid} .x",{{opacity:[0,1],duration:500}},0); scene(tl, "{sid}");（场号一定要写）\n'
            f'     时间从本场 0 秒算，单位毫秒。不联网、不用 gsap、不用 Math.random 和定时器。写完运行 anim check 名字。 -->\n')
