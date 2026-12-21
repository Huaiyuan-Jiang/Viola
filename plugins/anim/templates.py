"""MG 模板：几个参数直接出一场能渲的动画（不用手写），给 anim add 用。
每个模板回一段场景片段（HTML + style + script），根节点 id 是 s<场号>，动画用 anime.js v4 写、用 scene() 登记，时间从本场 0 秒算。
第一版求能用：朴素、稳，不求花。"""
import html
import json
import re

from .work import Bad

# 模板名：(一行说明, 要的字段, 默认时长)
MG = {
    '标题': ('大标题弹出、副标题跟上，开场或段落标题用', 'title [sub]', 3.0),
    '要点': ('一个标题加 2 到 6 条要点，一条一条出现', 'title items', 5.0),
    '数字': ('一个数字从 0 涨到目标值，带单位和说明，讲数据时用', 'value [unit] [label]', 3.0),
    '金句': ('一句话逐字出现，下面带出处，引用、观点用', 'quote [source]', 4.0),
    '柱状': ('2 到 6 根柱子长出来、数字跟着涨，比大小用', 'bars [title]', 4.5),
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
        m = re.fullmatch(r'(.{1,12}?)\s*[=＝:：]\s*(-?\d+(?:\.\d+)?)', part)
        if not m:
            raise Bad(f'--bars 每根写成 名字=数，用逗号隔开，比如 --bars "去年=120,今年=310"。这一根看不懂：{part!r}。')
        out.append((m.group(1).strip(), float(m.group(2))))
    if not 2 <= len(out) <= 6:
        raise Bad(f'--bars 要 2 到 6 根，现在是 {len(out)} 根。')
    if any(v < 0 for _, v in out):
        raise Bad('--bars 的数不能是负的。')
    return out


def number_of(raw):
    m = re.fullmatch(r'\s*(-?\d+(?:\.\d+)?)\s*', str(raw or ''))
    if not m:
        raise Bad(f'--value 写一个数，比如 --value 3.5 或 --value 12000。你写的是 {raw!r}。')
    return m.group(1)


def esc(s):
    return html.escape(str(s), quote=True)


def chars(text):
    """一个字一个 span，好让它们一个个出来（空格保留宽度）。"""
    return ''.join('<span class="ch">' + ('&nbsp;' if c == ' ' else esc(c)) + '</span>' for c in text)


PLACES = {'左': 'left', '右': 'right', '上': 'top', '下': 'bottom', '中': 'center'}


def place_css(root, u, place, center):
    """叠层的字放哪：左右各占四成宽、上下各一条，中间照普通场。字下面垫一块半透明深色，底下是浅色、深色画面都看得清。"""
    pos = {'left': f'left:{5 * u:.0f}px;right:auto;width:34%;top:50%;transform:translateY(-50%)',
           'right': f'left:auto;right:{5 * u:.0f}px;width:34%;top:50%;transform:translateY(-50%)',
           'top': f'top:{6 * u:.0f}px;transform:none',
           'bottom': f'top:auto;bottom:{8 * u:.0f}px;transform:none',
           'center': f'top:{center}%;transform:translateY(-50%)'}[place]
    return (f'{root} .box{{{pos};background:rgba(8,10,18,.55);padding:{3 * u:.0f}px {4 * u:.0f}px;border-radius:{2 * u:.0f}px;'
            f'text-shadow:0 {0.3 * u:.1f}px {1.2 * u:.1f}px rgba(0,0,0,.7)}}')


def frame(sid, size, body, style, script, bg, dur, clear=False, place='left'):
    """一场的外壳：底色、居中的内容框、最后 0.35 秒淡出。clear：叠在别的场上（--over），不铺底色，字带阴影看得清。"""
    w, h = size
    portrait = h >= w * 1.5
    u = min(w, h) / 100 * (1.3 if portrait else 1)   # 1u = 短边的 1%；竖屏在手机上看，字放大一些
    center = 45 if portrait else 50   # 竖屏中心放在 45% 高，下面留给平台的按钮和字幕
    root = f'#s{sid}'
    css = (f'{root} .bg{{position:absolute;inset:0;background:radial-gradient(ellipse at 50% {center}%, {bg} 0%, {shade(bg, -0.45)} 100%)}}'
           f'{root} .box{{position:absolute;left:{6 * u:.0f}px;right:{6 * u:.0f}px;top:{center}%;transform:translateY(-50%);color:#fff;text-align:center}}'
           f'{root} .ch{{display:inline-block}}' + style.replace('ROOT', root).replace('Upx', f'{u:.3f}px')
           + (place_css(root, u, place, center) if clear else ''))
    out_at = max(0, int(dur * 1000) - 350)
    js = ('(function(){var R="' + root + '";var tl=anime.createTimeline({autoplay:false,defaults:{ease:"outCubic"}});'
          + script.replace('ROOT', root) +
          (f'tl.add(R+" .box",{{opacity:[1,0],duration:350,ease:"inQuad"}},{out_at});' if dur >= 1.5 else '') +
          f'scene(tl,"{sid}");}})();')
    return (('' if clear else '<div class="bg"></div>') + f'<div class="box">{body}</div>\n<style>{css}</style>\n<script>{js}</script>\n')


def shade(hexcolor, k):
    r, g, b = (int(hexcolor[i:i + 2], 16) for i in (1, 3, 5))
    f = (lambda c: round(c * (1 + k))) if k < 0 else (lambda c: round(c + (255 - c) * k))
    return '#' + ''.join(f'{max(0, min(255, f(c))):02x}' for c in (r, g, b))


def make(template, sid, size, dur, text, bg=None, accent=None, clear=False, place='左'):
    """模板名 → 场景片段文字。text 是字段字典（title、sub、items、value、unit、label、quote、source、bars）。"""
    bg, accent = color(bg, '--bg') or DEFAULT_BG, color(accent, '--color') or DEFAULT_COLOR
    ms = int(dur * 1000)
    if template == '标题':
        title, sub = need(text, 'title', '标题', 24), (text.get('sub') or '').strip()[:40]
        body = f'<div class="t">{chars(title)}</div><div class="bar"></div>' + (f'<div class="s">{esc(sub)}</div>' if sub else '')
        size_t = 9 if len(title) <= 8 else 7 if len(title) <= 14 else 5.2
        style = (f'ROOT .t{{font-size:calc({size_t}*Upx);font-weight:800;letter-spacing:calc(0.3*Upx);line-height:1.2}}'
                 f'ROOT .bar{{width:calc(18*Upx);height:calc(0.9*Upx);margin:calc(3*Upx) auto;background:{accent};border-radius:99px;transform-origin:50% 50%}}'
                 f'ROOT .s{{font-size:calc(3.6*Upx);opacity:.85}}')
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
        gap = max(180, min(600, int((ms - 1400) / max(1, len(items)))))
        script = ('tl.add(R+" .t",{x:[-40,0],opacity:[0,1],duration:500},0);'
                  f'tl.add(R+" li",{{x:[60,0],opacity:[0,1],duration:450,delay:anime.stagger({gap})}},350);'
                  f'tl.add(R+" li i",{{scale:[0,1],duration:400,delay:anime.stagger({gap}),ease:"outBack(2)"}},350);')
    elif template == '数字':
        value, unit, label = number_of(text.get('value')), (text.get('unit') or '').strip()[:6], (text.get('label') or '').strip()[:30]
        places = len(value.split('.')[1]) if '.' in value else 0
        body = f'<div class="n"><span class="v">0</span><span class="u">{esc(unit)}</span></div>' + (f'<div class="l">{esc(label)}</div>' if label else '')
        style = (f'ROOT .n{{font-size:calc(16*Upx);font-weight:900;font-variant-numeric:tabular-nums;color:{accent};line-height:1}}'
                 f'ROOT .u{{font-size:calc(6*Upx);margin-left:calc(1*Upx);color:#fff}}ROOT .l{{font-size:calc(4*Upx);margin-top:calc(3*Upx);opacity:.85}}')
        run = max(min(ms - 600, 1800), int(ms * 0.6), 1)   # 涨多久（毫秒）：一般 1.8 秒；很短的场（0.5 秒起）也留出时间，不会除以 0 或负数
        script = ('tl.add(R+" .n",{scale:[0.7,1],opacity:[0,1],duration:450,ease:"outBack(1.8)"},0);'
                  + ('tl.add(R+" .l",{y:[20,0],opacity:[0,0.85],duration:450},350);' if label else '') +
                  # 数字自己按时间算，不靠回调：每一帧都一样
                  f'var v=document.querySelector(R+" .v"),T={json.dumps(float(value))},P={places};'
                  f'scene({{seek:function(ms){{var k=Math.max(0,Math.min(1,ms/{run}));k=1-Math.pow(1-k,3);'
                  f'v.textContent=(T*k).toLocaleString("zh-CN",{{minimumFractionDigits:P,maximumFractionDigits:P}})}},pause:function(){{}}}},"{sid}");')
    elif template == '金句':
        quote, source = need(text, 'quote', '金句', 40), (text.get('source') or '').strip()[:30]
        body = f'<div class="m">“</div><div class="q">{chars(quote)}</div>' + (f'<div class="src">—— {esc(source)}</div>' if source else '')
        size_q = 6.5 if len(quote) <= 14 else 5 if len(quote) <= 26 else 4.2
        style = (f'ROOT .m{{font-size:calc(18*Upx);line-height:.6;color:{accent};font-family:serif}}'
                 f'ROOT .q{{font-size:calc({size_q}*Upx);font-weight:700;line-height:1.45}}ROOT .src{{font-size:calc(3.4*Upx);margin-top:calc(4*Upx);opacity:.8}}')
        per = max(20, min(70, int((ms - 1500) / max(1, len(quote)))))
        script = ('tl.add(R+" .m",{scale:[0,1],opacity:[0,1],duration:500,ease:"outBack(2)"},0);'
                  f'tl.add(R+" .ch",{{opacity:[0,1],y:[12,0],duration:300,delay:anime.stagger({per})}},250);'
                  + (f'tl.add(R+" .src",{{opacity:[0,0.8],x:[30,0],duration:450}},{250 + per * len(quote)});' if source else ''))
    elif template == '柱状':
        bars, title = bars_of(text.get('bars')), (text.get('title') or '').strip()[:20]
        top = max(v for _, v in bars) or 1
        cols = ''.join(f'<div class="c"><div class="num">{esc(fmt(v))}</div><div class="b" style="height:{max(2, v / top * 100):.1f}%"></div><div class="lb">{esc(n)}</div></div>'
                       for n, v in bars)
        body = (f'<div class="t">{esc(title)}</div>' if title else '') + f'<div class="g">{cols}</div>'
        style = (f'ROOT .t{{font-size:calc(5.5*Upx);font-weight:800;margin-bottom:calc(4*Upx)}}'
                 f'ROOT .g{{display:flex;align-items:flex-end;justify-content:center;gap:calc(4*Upx);height:calc(48*Upx)}}'
                 f'ROOT .c{{display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;width:calc(12*Upx)}}'
                 f'ROOT .b{{width:100%;background:{accent};border-radius:calc(1*Upx) calc(1*Upx) 0 0;transform-origin:50% 100%}}'
                 f'ROOT .num{{font-size:calc(3.6*Upx);font-weight:700;margin-bottom:calc(1.2*Upx)}}ROOT .lb{{font-size:calc(3.4*Upx);margin-top:calc(1.6*Upx);opacity:.9}}')
        script = (('tl.add(R+" .t",{y:[-30,0],opacity:[0,1],duration:450},0);' if title else '') +
                  'tl.add(R+" .b",{scaleY:[0,1],duration:900,delay:anime.stagger(140),ease:"outExpo"},250);'
                  'tl.add(R+" .num",{opacity:[0,1],y:[16,0],duration:400,delay:anime.stagger(140)},700);'
                  'tl.add(R+" .lb",{opacity:[0,0.9],duration:400,delay:anime.stagger(140)},250);')
    else:
        raise Bad(f'没有叫 {template} 的模板。用 anim list 看有哪些。')
    return frame(sid, size, body, style, script, bg, dur, clear, PLACES.get(place or '左', 'left'))


def fmt(v):
    return str(int(v)) if float(v).is_integer() else f'{v:g}'


def hand_skeleton(sid, dur):
    """手写场的起头：成员照着在这个文件里写这一场（一场一个小文件，写到一半断了只重写这一场）。"""
    return (f'<!-- 第 {sid} 场，{dur:g} 秒。只写这一场的片段（不要 html、head、body），根节点 id 是 s{sid}，选择器都以 #s{sid} 开头。\n'
            f'     动画用 anime.js v4：var tl=anime.createTimeline({{autoplay:false}}); tl.add("#s{sid} .x",{{opacity:[0,1],duration:500}},0); scene(tl, "{sid}");（场号一定要写）\n'
            f'     时间从本场 0 秒算，单位毫秒。不联网、不用 gsap、不用 Math.random 和定时器。写完运行 anim check 名字。 -->\n')
