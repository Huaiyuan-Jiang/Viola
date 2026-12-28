"""把分镜和每场的小文件装配成一个 HyperFrames 工程（index.html），装之前逐场检查。
一场一个小文件：成员写到一半断了，只有那一场是坏的，检查会点名是哪一场、缺什么，重写那一场就行，别的场不动。"""
import html
import re
import hashlib
from pathlib import Path

from . import work as W

VENDOR = Path(__file__).resolve().parent / 'vendor'
LIBS = ('anime.umd.min.js',)
SRC = re.compile(r'''<script\b[^>]*\bsrc\s*=\s*["']([^"']+)["'][^>]*>\s*</script>''', re.I)
REF = re.compile(r'''\b(?:src|href)\s*=\s*["']([^"']+)["']''', re.I)
URL = re.compile(r'''(?:https?:)?//[^\s"'<>)]+''', re.I)
FINE_URL = re.compile(r'^https?://www\.w3\.org/', re.I)   # svg 的命名空间，不是联网
BANNED = [
    (re.compile(r'\bgsap\b|ScrollTrigger', re.I), '用了 GSAP。这里只用 anime.js v4（随软件带着），改成 anime.createTimeline / anime.animate。'),
    (re.compile(r'\banime\s*\(\s*\{'), '用了 anime.js v3 的写法 anime({...})。v4 是 anime.animate(目标, {...}) 或 anime.createTimeline({autoplay:false}).add(目标, {...}, 时间)。'),
    (re.compile(r'\banime\.timeline\s*\('), '用了 v3 的 anime.timeline()。v4 写 anime.createTimeline({autoplay:false})。'),
    (re.compile(r'\beasing\s*:'), '用了 v3 的 easing:。v4 写 ease:，名字去掉 ease 前缀，比如 ease:"outCubic"。'),
    # v3 的描边写法：页面脚本一出错，渲染停在准备阶段一帧不截
    (re.compile(r'''\bease\s*:\s*["']ease(?:In|Out)'''), '缓动名是 v3 的（easeOutBack 这种）。v4 去掉 ease 前缀、首字母小写：ease:"outBack"、"inOutQuad"。'),
    (re.compile(r'\banime\.setDashoffset\b'), '用了 v3 的 anime.setDashoffset。v4 画描边：tl.add(anime.svg.createDrawable("#s场号 path"), {draw:["0 0","0 1"], duration:1000}, 时间)。'),
    (re.compile(r'function\s*\(\s*\)\s*\{\s*return[^{}]*\bthis\s*\.'), '函数值里用 this 取元素是 v3 写法，v4 的函数值拿不到 this，页面会报错、整段渲不出来。写成 (el) => el.getTotalLength() 这样，元素是第一个参数。'),
    (re.compile(r'\bMath\.random\s*\('), '用了 Math.random()，每次渲出来不一样。要随机就写死几个数，或用 anime.createSeededRandom(数)。'),
    (re.compile(r'\bDate\.now\s*\(|\bnew\s+Date\s*\(|\bperformance\.now\s*\('), '用了当前时间。动画只能跟着本场时间走（scene 给的毫秒数）。'),
    (re.compile(r'\b(?:setTimeout|setInterval|requestAnimationFrame)\s*\('), '用了定时器或 requestAnimationFrame。渲染是一帧一帧跳着取的，动画要写成 anime 时间线或 scene({seek(ms){…}})。'),
    (re.compile(r'\bfetch\s*\(|XMLHttpRequest|\bimport\s*\(\s*["\']https?:'), '在联网取东西。渲染时不联网，要用的文件先放进这个动画的 素材/ 文件夹。'),
    (re.compile(r'\bautoplay\s*:\s*true'), '写了 autoplay:true。要写 autoplay:false，由渲染来推时间。'),
    (re.compile(r'<\s*(?:html|head|body)\b', re.I), '写了 html、head 或 body。场景文件只写这一场的片段，外壳由软件装配。'),
]
LONG = 9000        # 一场超过这么多字就建议拆
HUGE = 40000       # 再长就不收：长文件正是写到一半断的根源


def scene_path(folder, sid):
    return folder / W.SCENES / f'{sid}.html'


CODE = re.compile(r'<(script|style)\b([^>]*)>(.*?)</\1\s*>|<[^>]*>', re.S | re.I)
DATA = re.compile(r'\btype\s*=\s*["\']?application/(?:ld\+)?json', re.I)
PLAIN_REF = re.compile(r"""(?:\b(?:src|href|poster|srcset)\s*=\s*["']?\s*|url\(\s*["']?|@import\s+["']?)(//[^\s"'<>)]+)""", re.I)   # 不写 http 的 //网址：只在引用的地方算


def code_of(plain):
    """一场里浏览器当代码跑的部分：标签本身（含属性）、脚本和样式。标签之间给人看的字、数据用的 JSON 不算，标题里写网址、写 gsap 不会被拦。"""
    return '\n'.join('' if m.group(1) and DATA.search(m.group(2) or '') else m.group(0) for m in CODE.finditer(plain))


def problems(folder, scene, text, three=None):
    """(错, 提醒)：一场的片段里会让渲染失败或画面不对的地方。"""
    sid = scene['id']
    bad, warn = [], []
    body = text.strip()
    plain = re.sub(r'<!--.*?-->', '', body, flags=re.S).strip()
    if not plain:
        return [f'第 {sid} 场还没写（{W.SCENES}/{sid}.html 是空的或只有说明）。'], []
    if len(body) > HUGE:
        bad.append(f'第 {sid} 场太长（{len(body)} 字）。拆成几场，一场一个文件，每个不超过 {LONG} 字。')
    elif len(body) > LONG:
        warn.append(f'第 {sid} 场有 {len(body)} 字，偏长。下次拆成两场写，一次写短一点不容易断。')
    for tag in ('script', 'style', 'div', 'svg', 'section'):
        opened = len(re.findall(rf'<{tag}\b', plain, re.I))
        closed = len(re.findall(rf'</{tag}\s*>', plain, re.I))
        if opened != closed:
            bad.append(f'第 {sid} 场的 <{tag}> 开了 {opened} 个、关了 {closed} 个，像是写到一半断了。重写这一场（只这一个文件）。')
    code = code_of(plain)
    for rx, why in BANNED:
        if rx.search(code):
            bad.append(f'第 {sid} 场{why}')
    web = [m.group(0) for m in URL.finditer(code) if not FINE_URL.match(m.group(0)) and not m.group(0).startswith('//')] + [m.group(1) for m in PLAIN_REF.finditer(code)]
    if web:
        bad.append(f'第 {sid} 场引用了网上的地址 {web[0][:60]}。渲染时不联网：脚本用软件带的，图片和字体先放进 素材/。')
    for m in REF.finditer(code):
        ref = m.group(1).strip()
        if ref.startswith(('#', 'data:', 'http://www.w3.org', 'https://www.w3.org')) or URL.match(ref):
            continue
        parts = [x for x in ref.replace('\\', '/').split('/') if x not in ('', '.')]
        if ref.startswith('/') or re.match(r'^[A-Za-z]:', ref) or '..' in parts:
            bad.append(f'第 {sid} 场引用的 {ref} 不在这个动画的文件夹里。写成 素材/文件名，文件先放进 素材/。')
        elif not (folder / '/'.join(parts)).is_file():
            bad.append(f'第 {sid} 场引用的 {ref} 找不到。路径相对这个动画的文件夹写（比如 素材/图.png），文件先放进去。')
    if re.search(r'<script\b(?![^>]*\bsrc=)', plain, re.I) and 'scene(' not in plain:
        bad.append(f'第 {sid} 场有脚本，但没用 scene(...) 登记动画，渲出来会是静止的。最后写 scene(tl, "{sid}");')
    elif len(re.findall(r'\bscene\s*\(', plain)) > len(re.findall(r',\s*["\']s?' + re.escape(str(sid)) + r'["\']\s*\)', plain)):   # 每个 scene( 都要有一个「, "场号")」收尾（对象里有分号也认）
        bad.append(f'第 {sid} 场的 scene(...) 没写场号。渲染时脚本会被挪位置，找不到是哪一场。写成 scene(tl, "{sid}")。')
    if re.search(r'\banime\.(?:animate|createTimeline)\s*\(', plain) and not re.search(r'\bautoplay\s*:\s*false', plain):
        bad.append(f'第 {sid} 场的 anime 动画没写 autoplay:false。')
    if re.search(r'<br\b', plain, re.I):
        warn.append(f'第 {sid} 场用了 <br> 换行，渲出来位置可能跳。分成几个块（div）写更稳。')
    if three and str(scene.get('template', '')).startswith('3d-') and hasattr(three, 'check'):
        try:
            bad += [f'第 {sid} 场：{x}' for x in (three.check(body) or [])]
        except Exception as error:   # 3D 部分的检查自己出错，不挡渲染，照实说
            warn.append(f'第 {sid} 场的 3D 检查没跑成（{error.__class__.__name__}）。')
    return bad, warn


def check(work, name, three=None):
    """(folder, plan, 错, 提醒)：整个动画能不能装配、能不能渲。"""
    folder, _ = W.anim_dir(work, name)
    plan = W.load_plan(folder)
    bad, warn = [], []
    if not plan['scenes']:
        bad.append(f'{name} 还没有场。用 anim add {name} 模板名 … 加一场（anim list 看模板）。')
    if W.total(plan) > W.MAX_TOTAL:
        bad.append(f'整段 {W.total(plan):g} 秒，太长了（最多 {W.MAX_TOTAL:g} 秒）。拆成几个动画分别做。')
    ids = {str(s.get('id')): s for s in plan['scenes']}
    for s in plan['scenes']:
        if s.get('over'):
            under = ids.get(str(s['over']))
            if under is None:
                bad.append(f'第 {s["id"]} 场叠在第 {s["over"]} 场上，可第 {s["over"]} 场已经没了。删掉这一场（anim rm {name} {s["id"]}），或重新加：anim add {name} 模板 … --over 场号。')
            elif under.get('over'):
                bad.append(f'第 {s["id"]} 场叠在第 {s["over"]} 场上，可第 {s["over"]} 场自己也是叠层。叠层要叠在普通的一场上。')
        path = scene_path(folder, s['id'])
        if not path.is_file():
            bad.append(f'第 {s["id"]} 场的文件 {W.SCENES}/{s["id"]}.html 不在。' + ('用 anim set 重新生成。' if s.get('template') else '把这一场写进这个文件。'))
            continue
        if W.linked(path):
            bad.append(f'第 {s["id"]} 场的文件是链接，不读。')
            continue
        b, w = problems(folder, s, path.read_text(encoding='utf-8', errors='replace'), three)
        bad += b
        warn += w
    return folder, plan, bad, warn


def assemble(folder, plan, only=None, name='index.html', total=None):
    """写 index.html，并把要用的库拷进 素材/。回写好的那一页的路径。
    only：只装这几场（分场渲的一段：一场普通的场加叠在它上面的），这一段从 0 秒起，写成 name 这一页单独渲。
    不用 HyperFrames 的 --start/--end 截一段：截段时它不再边抓帧边编码，每段多花 5 到 16 秒；单独一页还只载这一段要用的库。"""
    w, h = plan['size']
    assets = W.folder(folder.parent.parent, f'{W.HOME}/{folder.name}/{W.ASSETS}')
    head_scripts, sections, at, starts, layers = [], [], 0.0, {}, []
    for lib in LIBS:
        data = (VENDOR / lib).read_bytes()
        dst = assets / lib
        if W.linked(dst) or (dst.exists() and (not dst.is_file() or dst.read_bytes() != data)):
            root = W.folder(folder.parent.parent, f'{W.HOME}/{folder.name}/{W.ASSETS}/自带')
            dst = root / f'{hashlib.sha256(data).hexdigest()[:16]}-{lib}'
        if not dst.exists() and not W.linked(dst):
            try:
                with dst.open('xb') as stream:
                    stream.write(data)
            except FileExistsError:
                pass
        if W.linked(dst) or not dst.is_file() or dst.read_bytes() != data:
            raise W.Bad(f'{dst.name} 与自带脚本不同，请另存后再检查。')
        head_scripts.append(dst.relative_to(folder).as_posix())
    for s in plan['scenes']:   # 普通的场一场接一场；叠层（--over）放在它底下那一场的同一段时间，画在上面
        if not s.get('over'):
            starts[str(s['id'])] = (at, float(s['dur']))
            at = round(at + float(s['dur']), 3)
    keep = {str(x) for x in only} if only else None
    if keep:   # 这一段挪到 0 秒起，整页就是这一段那么长
        base = next(str(s['id']) for s in plan['scenes'] if str(s['id']) in keep and not s.get('over'))
        shift, at = starts[base][0], (total if total else starts[base][1])   # total：这一段在成片里对齐到帧以后的长度，单独渲出来的帧数和整页切开的那段一样
        starts = {k: (round(v[0] - shift, 3), v[1]) for k, v in starts.items()}
    for s in sorted(plan['scenes'], key=lambda s: bool(s.get('over'))):
        if keep and str(s['id']) not in keep:
            continue
        body = scene_path(folder, s['id']).read_text(encoding='utf-8', errors='replace')
        for m in SRC.finditer(body):   # 场景里引的库挪到最前面载入一次（几场 3D 都引 three.js 时只载一次）
            if m.group(1) not in head_scripts:
                head_scripts.append(m.group(1))
        body = SRC.sub('', body)
        if s.get('over'):
            start, room = starts[str(s['over'])]
            layers.append(s['over'])
            dur, track = min(float(s['dur']), room), layers.count(s['over'])   # 同一场上叠几层：按加的先后一层压一层
        else:
            (start, dur), track = starts[str(s['id'])], 0
        sections.append(f'<section id="s{s["id"]}" class="clip" data-start="{start:g}" data-duration="{dur:g}" data-track-index="{track}" style="z-index:{track + 1}">\n{body}\n</section>')
    page = PAGE.format(w=w, h=h, total=f'{at:.9g}' if keep else f'{at:g}', title=html.escape(folder.name),   # 单独一段：时长多留几位，帧率 29.97 时帧数和切开的段对得上
                       scripts=''.join(f'<script src="{html.escape(x)}"></script>\n' for x in head_scripts),
                       sections='\n'.join(sections))
    W.write_text(folder / name, page)
    return folder / name


# scene(对象[, 场号])：把一场里能按时间寻帧的东西（anime 时间线，或者任何有 seek(毫秒) 的对象）登记给 HyperFrames。
# 时间换成本场内的（减去本场起点，夹在 0 到本场时长），所以每场都从 0 秒写起。一定要写场号：HyperFrames 装配时会挪动内联脚本，currentScript 靠不住。
PAGE = '''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width={w}, height={h}">
<title>{title}</title>
<style>
html, body {{ margin: 0; background: #000; }}
#root {{ position: relative; width: 100%; height: 100%; overflow: hidden; font-family: sans-serif; }}
#root .clip {{ position: absolute; inset: 0; overflow: hidden; }}
</style>
<script>
window.__hfAnime = window.__hfAnime || [];
window.scene = function (obj, id) {{
  var el = id != null ? document.getElementById('s' + String(id).replace(/^s/, '')) : null;   // 渲染时内联脚本会被挪位置，只认写明的场号
  if (!el) throw new Error('scene(): 找不到是哪一场，要写成 scene(对象, "场号")。');
  var start = parseFloat(el.dataset.start) * 1000, dur = parseFloat(el.dataset.duration) * 1000;
  window.__violaScenes = (window.__violaScenes || []).concat([String(id).replace(/^s/, '')]);   // anim check 加载页面时看哪几场登记上了
  window.__hfAnime.push({{
    seek: function (ms) {{ obj.seek(Math.max(0, Math.min(dur, ms - start))); }},
    pause: function () {{ if (obj.pause) obj.pause(); }},
    play: function () {{}}
  }});
  // 先走到末尾再退回 0：还没开始的那几段也先摆到起始样子（不然头几帧里它们是最终样子）
  if (obj.seek) {{ if (obj.duration) obj.seek(obj.duration); obj.seek(0); }}
  return obj;
}};
</script>
{scripts}</head>
<body>
<div id="root" data-composition-id="main" data-start="0" data-width="{w}" data-height="{h}" data-duration="{total}">
{sections}
</div>
</body>
</html>
'''
