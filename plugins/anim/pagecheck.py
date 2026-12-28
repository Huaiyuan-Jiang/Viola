"""anim check、anim render 前把页面在渲染用的浏览器里真加载一遍（有手写场时）：脚本报错当场拦下，说清是第几场、场景文件第几行、该怎么写。
手写场常见的错（比如用了 anime.js v3 的写法）只看文字拦不全：渲染时页面脚本一出错，HyperFrames 停在准备阶段一帧不截，要等很久才失败。
查一次要起一次浏览器（几秒），结果按页面内容记在 动画/<名字>/.页面检查.json，页面没变就不再查。工具还没下、浏览器起不来时不查，不挡检查。"""
import hashlib
import json
import re

from . import build
from . import engine
from . import pieces
from . import templates as T
from . import work as W

RECORD = '.页面检查.json'
MODEL = '模型出不来：'   # 播放器（three/player.js）读不出 glb 时在 console 里说的
SECTION = re.compile(r'<section id="s([^"]+)"')
AT = re.compile(r'index\.html:(\d+):(\d+)')

HINTS = [   # (报错里有什么, 该怎么写)
    (re.compile(r'\bthis\.'), '函数值里用 this 取元素是 v3 写法，v4 拿不到 this。写成 (el) => el.getTotalLength()，元素是第一个参数。'),
    (re.compile(r'setDashoffset'), 'anime.setDashoffset 是 v3 的。v4 画描边：tl.add(anime.svg.createDrawable("#s场号 path"), {draw:["0 0","0 1"], duration:1000}, 时间)。'),
    (re.compile(r'anime\.\w+ is not a function|anime\.\w+ is undefined|is not a constructor'), '用到的 anime 接口在 v4 里没有（多半是 v3 的写法）。v4：anime.createTimeline、anime.animate、anime.svg.createDrawable、anime.stagger。'),
    (re.compile(r'Cannot read propert\w* of (?:null|undefined)'), '要动的元素没找到：选择器要写这一场里有的元素，以 #s场号 开头。'),
    (re.compile(r'is not defined'), '用到了没定义的名字（拼错了，或是别的库的写法）。这里只有 anime.js v4。'),
]


def _sha(data):
    return hashlib.sha1(data).hexdigest()


def hint(message, line):
    text = f'{message} {line}'
    for rx, how in HINTS:
        if rx.search(text):
            return how
    return '照这一行改（动画用 anime.js v4 的写法，anim help 里手写那一段有例子）。'


def where(index_lines, stack, line=None, url=None):
    """报错在 index.html 的第几行（1 起）→ (场号, 场景文件里第几行)；对不上回 (None, None)。"""
    n = None
    m = AT.search(stack or '')
    if m:
        n = int(m.group(1))
    elif isinstance(line, int) and line >= 0 and (not url or str(url).split('?')[0].endswith('index.html')):
        n = line + 1   # 浏览器 console 的位置从 0 数；报在别的文件（库、素材里的脚本）的行号不往场上套
    if not n or n > len(index_lines):
        return None, None
    sid, start = None, 0
    for i, text in enumerate(index_lines[:n], 1):
        m = SECTION.search(text)
        if m:
            sid, start = m.group(1), i
    if sid is None or n <= start:
        return None, None
    return sid, n - start


def check(work, name):
    """回要拦下的话（[「第 xx 场：…」]）；查不了回 None，无需检查或通过回 []。在 build.assemble 之后调。"""
    folder, _ = W.anim_dir(work, name)
    plan = W.load_plan(folder)
    hand = any(s.get('template') == T.HAND for s in plan['scenes'])
    if not hand and not any(_model(folder, s) for s in plan['scenes']):
        return []
    index = folder / 'index.html'
    try:
        page = index.read_bytes()
    except OSError:
        return None
    key = _sha(b'settled-v2\0' + page + pieces.assets_print(folder).encode())
    try:
        rec = json.loads((folder / RECORD).read_text(encoding='utf-8'))
        if rec.get('key') == key:
            return list(rec.get('bad') or [])
    except (OSError, ValueError, AttributeError):
        pass
    got = engine.probe(folder)
    if got is None:   # 查不了（工具没下、浏览器起不来）：不挡，也不记
        return None
    if not got.get('loaded') and not any(isinstance(e, dict) and e.get('kind') in ('pageerror', 'console') for e in got.get('errors') or []):
        return None   # 页面没加载完、也没报错（浏览器的事，或加载时死循环：渲染的看门狗会停）；加载时已经报了脚本错的照样拦
    if not hand:
        got['errors'] = [e for e in got.get('errors') or [] if isinstance(e, dict) and str(e.get('message') or '').startswith(MODEL)]
    bad = said(folder, plan, page.decode('utf-8', 'replace').splitlines(), got)
    if got.get('walked') and not got.get('fatal') and got.get('settled') is True:   # 查完整了才记（模型 15 秒没读完的也不记，正式渲染时还会听）（超时、走动画卡住的那次下回再查，不把半截的结论留下）
        try:
            W.write_text(folder / RECORD, json.dumps({'key': key, 'bad': bad}, ensure_ascii=False))
        except OSError:
            pass
    elif not bad:
        return None
    return bad


def _model(folder, scene):
    """这一场是不是用了 glb 模型（three 写的场景片段这时才载入读模型的那份脚本）。"""
    if not str(scene.get('template') or '').startswith('3d-'):
        return False
    try:
        return 'three-loaders.js' in build.scene_path(folder, str(scene['id'])).read_text(encoding='utf-8', errors='replace')
    except OSError:
        return False


def said(folder, plan, index_lines, got):
    out, seen, hit = [], set(), set()
    for e in got.get('errors') or []:
        if not isinstance(e, dict):
            continue
        msg = str(e.get('message') or '').strip()[:240]
        if e.get('kind') == 'missing':
            url = str(e.get('url') or '')
            words = f'页面要的文件找不到：{url.split("/" + W.HOME + "/")[-1] if "/" + W.HOME + "/" in url else url}。文件先放进这个动画的 素材/，路径写成 素材/文件名。'
            if words not in seen:
                seen.add(words)
                out.append(words)
            continue
        if msg.startswith(MODEL):
            words = f'{msg}。换一份完好的 glb，或者用建模软件把贴图打包进去重新导出，再加一次。'
            if words not in seen:
                seen.add(words)
                out.append(words)
            continue
        sid, n = where(index_lines, e.get('stack'), e.get('line'), e.get('url'))
        code = ''
        if sid:
            try:
                lines = build.scene_path(folder, sid).read_text(encoding='utf-8', errors='replace').splitlines()
                code = lines[n - 1].strip()[:120] if 0 < n <= len(lines) else ''
            except OSError:
                pass
        key = (sid, msg)
        if key in seen:
            continue
        seen.add(key)
        if sid:
            hit.add(sid)
            out.append(f'第 {sid} 场：页面脚本出错（场景/{sid}.html 第 {n} 行' + (f'「{code}」' if code else '') + f'），浏览器报的是：{msg}。{hint(msg, code)}')
        else:
            out.append(f'页面脚本出错，浏览器报的是：{msg}。{hint(msg, "")}')
    registered = {str(x) for x in got.get('registered') or []}
    for s in plan['scenes']:
        sid = str(s['id'])
        if sid in hit or s.get('template') != T.HAND:
            continue
        try:
            body = build.scene_path(folder, sid).read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        if got.get('walked') and not got.get('fatal') and 'scene(' in body and sid not in registered:   # 动画真走完了才算数：超时时 registered 是空的
            out.append(f'第 {sid} 场：动画没登记上（scene(…, "{sid}") 之前的脚本出错了，或没走到那一句），渲出来这一场是静止的。')
    return out
