"""gfx card：文字卡。说明卡（标题加几句说明）、引文卡（原文加出处）、章节标题卡（第几章加章名）。
底可以是纯色、项目里的一张图（比如宣纸底），或者透明（叠在视频上，字下面垫一块半透明底板）。
默认做成一张 PNG；加 --editable 时字不画进图里，回给 AI 放文字片段的 cut 命令，用户之后能在剪辑页里改字。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
import time
from functools import lru_cache
from threading import Lock

from . import draw
from .common import arg_error, DEFAULT_STYLE, Bad, color, load_style, out_path, pick_canvas, secs
from .place import text_cmd, size_units, track_hint

KINDS = {'说明': 'note', '引文': 'quote', '章节': 'chapter', 'note': 'note', 'quote': 'quote', 'chapter': 'chapter'}
USAGE = ('gfx card 说明|引文|章节 "第一行\\n第二行" [--title 标题] [--source 出处] [--label 第几章] [--bg 透明|颜色如1d2f9c|底图] [--pos center|top|bottom] '
         '[--align center|left] [--width 0.7] [--reveal] [--prompt 题干或已有输入] [--pick 项号] [--badge 标注|--next 下一组选项] [--ep 集名|--size 1920x1080] [--editable] [--name 文件名] [--style 样式.json]')

# 常见的毛病是小标签写成口播里的一句话头或语气词（「你看」「其实呢」「这个东西会」），
# 下面字幕又念一遍，观众上下读同一句话；小标签「这个东西会」配大字「① 第一步」，拆开读不成一个动作。这两种小标签不画，回话里说怎么写。
CONNECTIVE = re.compile(r'(那么|所以|所以说|因为|但是|可是|不过|其实|比如|比如说|例如|举个例子|打个比方|换句话说|换句话来说|也就是说|说白了|简单来说|简单说|'
                        r'总之|总的来说|首先|其次|然后|最后|接下来|另外|还有|而且|为什么|所以为什么|怎么办|你看|我们来看|来看看|跟这个一样|就像这样|下期再见|'
                        r'简化一下|先说现象|办法就是这个|这种情况叫|跟\S{1,5}一样)'
                        r'[呢吧啊呀嘛]?')
SPOKEN = re.compile(r'(它|它们|我们|我|你|你们|他|她|这|那)\S*')   # 「我们这次要说的」「它们会这样」「这一步」
HALF = re.compile(r'.*(是|会|能|要|接|就|在|把|被|给|让|叫|叫做|等于|可以|地|后面)')
# 「注意看这里」「当时间到了」「那么问题来了」「天冷的时候」，都是口播一句话的开头
OPENER = re.compile(r'(那么|所以|因为|但是|可是|不过|其实|比如|例如|严格说|严格来说|也就是|就是|就跟|从而|注意|尤其|然后|而且|另外|'
                    r'有什么办法|办法就是|换句话|说白了|简单说|简单来说|打个比方|举个例子|当|在).*|.*的时候')
ITEM = re.compile(r'\s*([①-⑳❶-❿]|\d{1,2}[.、)）\s]|[-•·])')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(arg_error(message, USAGE))


def parser():
    p = Parser(prog='gfx card', add_help=False, allow_abbrev=False)
    p.add_argument('kind')
    p.add_argument('words')
    p.add_argument('--title', default='')
    p.add_argument('--source', default='')
    p.add_argument('--label', default='')
    p.add_argument('--bg', default='')
    p.add_argument('--pos', default='center', choices=['center', 'top', 'bottom'])
    p.add_argument('--align', default='', choices=['', 'center', 'left'])
    p.add_argument('--width', default='')
    p.add_argument('--ep', default='')
    p.add_argument('--size', default='')
    p.add_argument('--editable', action='store_true')
    p.add_argument('--reveal', action='store_true')
    p.add_argument('--prompt', default='')
    p.add_argument('--pick', type=int)
    p.add_argument('--badge', default='')
    p.add_argument('--next', dest='following')
    p.add_argument('--name', default='')
    p.add_argument('--style', default='')
    return p


def canvas_size(work, a):
    if a.size:
        m = re.fullmatch(r'(\d{2,5})[x×*](\d{2,5})', a.size.strip())
        if not m:
            raise Bad(f'--size 写成 1920x1080，你写的是 {a.size!r}。')
        w, h = int(m[1]), int(m[2])
        if not (16 <= min(w, h) and max(w, h) <= 8192 and w * h <= 16777216):
            raise Bad("画布每边要在 16 到 8192 像素之间，面积最多 16777216 像素。")
        return w, h, f'画面 {m[1]}×{m[2]}'
    w, h, _, note = pick_canvas(work, a.ep, (1920, 1080, 30, '画面 1920×1080（没写 --ep 集名，也可以写 --size）'))
    return w, h, note


def gradient(W, H, top, bottom):
    """上下渐变的底（竖屏默认版式）。"""
    a, b = draw.rgb(top), draw.rgb(bottom)
    strip = draw.Image.new('RGBA', (1, H))
    strip.putdata([tuple(round(a[i] + (b[i] - a[i]) * y / max(1, H - 1)) for i in range(3)) + (255,) for y in range(H)])
    return strip.resize((W, H), draw.Image.NEAREST)


def tall(W, H):
    """竖屏（9:16 这一类，高至少是宽的 1.5 倍）。"""
    return H >= 1.5 * W


def unit(W, H, style):
    """字号的倍数：照画面高算（1080 高是 1 倍）；又扁又长的条（宽是高的 3 倍以上，比如 1080×160 的标题条）照宽算，不然字只有十几像素。"""
    return (W / 1920 if W >= 3 * H else H / 1080) * style['scale']


def fitted(work, style, text, px, bold, max_w, floor=0.6):
    """大字：自己断好的每一行放得下就照原字号；放不下先把字号缩小（最多缩到 6 成），还放不下才按宽度断行。
    不然自己断好的一行会被按宽度再断一次，词拆在两行。回 (断好的字, 字体, 字号)。"""
    f = draw.font(work, style, px, bold=bold)
    widest = max(f.getlength(line) for line in text.split('\n'))
    if widest > max_w:
        px = max(px * floor, px * max_w / widest * 0.99)
        f = draw.font(work, style, px, bold=bold)
    return draw.wrap_soft(f, text, max_w), f, px


def blocks(work, style, kind, a, W, H):
    """卡上的几块字，从上往下：[(字, 字体, 颜色, 对齐, 字号像素, 粗体, 下面留的空)]。"""
    u = unit(W, H, style)
    try:
        # 竖屏默认字宽 0.72：左右各留约 150 像素。原来 0.85 只留 81 像素，长一点的行末字
        # 落在抖音右侧点赞、评论那一列按钮下面
        frac = float(a.width) if a.width else (0.72 if tall(W, H) else 0.7)
    except ValueError:
        raise Bad('--width 写字最宽占画面宽的几成，比如 0.7。')
    if not 0.2 <= frac <= 0.95:
        raise Bad('--width 在 0.2 到 0.95 之间。')
    max_w = W * frac
    words = a.words
    out = []
    if kind == 'note':
        align = a.align or 'center'
        if a.title:
            text, f, px = fitted(work, style, a.title, 72 * u, True, max_w)
            out.append([text, f, style['text'], align, px, True, 36 * u, 'bar'])
        f = draw.font(work, style, 44 * u)
        out.append([draw.wrap_soft(f, words, max_w), f, style['text'], align, 44 * u, False, 0, ''])
    elif kind == 'quote':
        align = a.align or 'left'
        f = draw.font(work, style, 54 * u)
        out.append([draw.wrap_soft(f, words, max_w), f, style['text'], align, 54 * u, False, 34 * u, 'quote'])
        if a.source:
            f = draw.font(work, style, 34 * u)
            src = a.source if a.source.startswith(('—', '-')) else '—— ' + a.source
            text, f, px = fitted(work, style, src, 34 * u, False, max_w, floor=0.7)   # 出处先缩字号，不把一个词拆到两行
            out.append([text, f, style['muted'], 'right' if align == 'left' else 'center', px, False, 0, ''])
    else:
        align = a.align or 'center'
        if a.label:
            f = draw.font(work, style, 40 * u)
            label_px = 40 * u
            if tall(W, H):
                label_px = min(label_px, label_px * max_w / (f.getlength(a.label) + 52 * u))
                if label_px < 24 * u or '\n' in a.label:
                    raise Bad('小标签太长，会挤到画面边上。请缩成短语或移到正文。')
                f = draw.font(work, style, label_px)
            out.append([a.label, f, style['accent'], align, label_px, False, 22 * u, ''])
        text, f, px = fitted(work, style, words, 96 * u, True, max_w, floor=0.4 if is_list(words) else (0.47 if tall(W, H) else 0.6))   # 单子的一项不断成两行
        if tall(W, H) and a.pos == 'center':   # 竖屏：大字连小标签、出处要放在标题下面、字幕上面（画面高 15% 到 68%）
            room = H * 0.53 - (40 * u * 1.4 + 22 * u if a.label else 0) - (34 * u * 1.4 + 30 * u if a.source else 0)
            high = draw.text_size(f, text, spacing=0.4)[1]
            if high > room:
                px = px * room / high * 0.98
                f = draw.font(work, style, px, bold=True)
                text = draw.wrap_soft(f, words, max_w)
        out.append([text, f, style['text'], align, px, True, 0, 'list' if is_list(words) else ''])
    if kind != 'quote' and a.source:   # 说明卡、章节卡的出处画在最下面一行小字
        out[-1][6] = 30 * u
        # 出处小字按宽度断行会把一个词拆成两行：先缩字号放进一行，放不下再断
        text, f, px = fitted(work, style, a.source, 34 * u, False, max_w, floor=0.7)
        out.append([text, f, style['muted'], align, px, False, 0, ''])
    return out


def is_list(words):
    """大字是一张编号单子（两行以上、每行以 ①、1.、1、、- 这类开头）。"""
    lines = [x for x in words.split('\n') if x.strip()]
    return len(lines) >= 2 and all(ITEM.match(x) for x in lines)


def label_problem(label):
    """小标签是口播里的语气词或半句话时回一句为什么不画；能画回空。"""
    bare = re.sub(r'[\s，,。.！!？?：:…、]+', '', label)
    if not bare:
        return ''
    last = [x for x in re.split(r'[\s，,。.！!？?：:…、]+', label) if x][-1]
    if CONNECTIVE.fullmatch(bare) or CONNECTIVE.fullmatch(last):
        return f'小标签「{label}」是口播里的语气词或连接词，字幕里已经有，画在卡上就是上下两处读同一句话，没画'
    if OPENER.fullmatch(bare):
        return f'小标签「{label}」是口播里一句话的开头（连接词起头，或者「……的时候」），字幕里已经有，上下两处读同一句话，没画'
    if len(bare) <= 12 and HALF.fullmatch(bare) and not re.search(r'(链接|连接|直接|衔接|拼接|机会|社会|开会|学会|协会|现在|实在|存在)$', bare):
        return f'小标签「{label}」是口播一句话的前半句，和下面的大字连起来就是字幕那句，上下两处读同一句话，没画'
    if SPOKEN.fullmatch(bare):
        return f'小标签「{label}」是口播里的一句话（「它」「我们」「这」起头），字幕里已经有，上下两处读同一句话，没画'
    return ''


def hide_after(layer, f, lines_shown, spacing):
    """一块多行字只留前 lines_shown 行，后面的行擦成透明，图的大小和每行的位置不变（逐项出现用）。"""
    asc, desc = f.getmetrics()
    lh = asc + desc
    cut = int(lh * (lines_shown * (1 + spacing) - spacing / 2))
    out = layer.copy()
    if cut < out.height:
        out.paste(draw.Image.new('RGBA', (out.width, out.height - cut), (0, 0, 0, 0)), (0, cut))
    return out


def spoken_lines(work):
    """项目里 material 转写出的口播句子（.creator/scratch/material/<素材>/01.md 这类，每行「[起–止] 句子」）。
    只读项目里面的，每个文件都用 inside 校验，读不了的跳过；最多 20 份。"""
    import glob
    import os
    from .common import inside
    out = []
    pattern = os.path.join(str(work), '.creator', 'scratch', 'material', '*', '[0-9][0-9].md')
    for path in sorted(glob.glob(pattern))[:20]:
        rel = os.path.relpath(path, str(work)).replace('\\', '/')
        try:
            _, real = inside(work, rel, what='转写')
            text = real.read_text(encoding='utf-8')
        except (Bad, OSError, UnicodeDecodeError, ValueError):
            continue
        out += [m.group(1) for m in re.finditer(r'^\[[^\]]*\]\s*(.+)$', text, re.M)]
    return out


def bare_words(text):
    return re.sub(r'[\s，,。.！!？?：:…、“”"\'‘’「」（）()·\-—~～]+', '', str(text)).lower()


def said_in(label, lines):
    """小标签是不是口播里的一句话：每个字按顺序出现在某一句（或相邻两句连起来）里，而且中间夹的字不多。
    比如小标签「每天喝够八杯水」（口播是相邻两句「成年人每天」「最好喝够八杯水」），下面字幕又念一遍。"""
    want = bare_words(label)
    if len(want) < 4 or re.search(r'\d', want):   # 带数字的多是栏目名、日期（「第 12 期」），不算
        return ''
    texts = [bare_words(x) for x in lines]
    for i, line in enumerate(texts):
        for hay in (line, line + (texts[i + 1] if i + 1 < len(texts) else '')):
            start = 0
            while True:
                first = hay.find(want[0], start)
                if first < 0:
                    break
                pos, ok = first, True
                for ch in want[1:]:
                    pos = hay.find(ch, pos + 1)
                    if pos < 0 or pos - first > len(want) * 1.6:
                        ok = False
                        break
                if ok:
                    return lines[i]
                start = first + 1
    return ''


def earlier_part(work, words):
    """图形来源.jsonl 里最近做过的章节卡，大字正好是这张单子的前几项时回那张图的文件名。"""
    import shlex
    from .common import OUT, inside
    now = [x.strip() for x in words.replace('\\n', '\n').split('\n') if x.strip()]
    try:
        _, book = inside(work, f'{OUT}/图形来源.jsonl')
        if book.stat().st_size > 5 * 1024 * 1024:
            return ''
        rows = book.read_text(encoding='utf-8').splitlines()[-40:]
    except (Bad, OSError, UnicodeDecodeError):
        return ''
    for row in reversed(rows):
        try:
            got = json.loads(row)
            if not isinstance(got, dict) or not isinstance(got.get('命令'), str):
                continue
            argv = shlex.split(got['命令'], posix=True)
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
        if argv[:2] != ['gfx', 'card'] or len(argv) < 4 or KINDS.get(argv[2]) != 'chapter' or '--reveal' in argv:
            continue
        old = [x.strip() for x in argv[3].replace('\\n', '\n').split('\n') if x.strip()]
        if 1 <= len(old) < len(now) and old == now[:len(old)]:
            return str(got.get('文件', ''))
    return ''


def unused(kind, a):
    """这种卡不用的参数：写了就在回话里说一句，不让模型去量像素找字去哪了。"""
    used = {'note': ('title',), 'quote': (), 'chapter': ('label',)}[kind]
    return [f'--{k}' for k in ('title', 'label') if getattr(a, k) and k not in used]


_warning_lock = Lock()


@lru_cache(maxsize=64)
def warned_here(root, job):
    """同一件活只读一次以往的提醒。没有任务编号的手动制卡只在当前进程认重发。"""
    keys = {}
    if not job or not str(job).isascii() or not str(job).isdigit():
        return keys
    path = root/'.creator/jobs'/str(job)/'events.jsonl'
    try:
        if path.resolve() != path:
            return keys
        with path.open('rb') as stream:
            for line in stream:
                if b'gfx.card_warning' not in line:
                    continue
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(event, dict) and event.get('kind') == 'gfx.card_warning' and isinstance(event.get('key'), str):
                    keys[event['key']] = 0
    except (OSError, RuntimeError):
        pass
    return keys


def first_warning(ctx, key, *, began=None):
    job = ctx.get('job')
    with _warning_lock:
        seen = warned_here(Path(ctx['work']).resolve(), job)
        if key in seen:
            # 同时发出的两条命令还没看到彼此的提醒，不能算有意原样重发。
            return began is not None and began <= seen[key]
        if job and callable(ctx.get('emit')):
            ctx['emit']('card_warning', key=key)
        seen[key] = time.monotonic_ns()
        return True


def check_card(ctx, a, fields, notes):
    """用插件交接接口把待画文字送去对稿。临时文件只在本次调用期间存在。"""
    from .common import OUT, own_folder
    check = ctx.get('check_card')
    if not check:
        ctx['kept_card']['notice'] = ('disabled', '字卡未核。素材核对插件未启用。')
        return
    path = None
    try:
        folder = own_folder(ctx['work'], OUT)
        stream = tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=folder, prefix='.card-',
                                             suffix='.json', delete=False)
        path = Path(stream.name)
        with stream:
            json.dump(fields, stream, ensure_ascii=False)
        identity = json.dumps([KINDS[a.kind], a.ep, a.name, a.editable, a.reveal], ensure_ascii=False)
        message, code = check(hashlib.sha256(identity.encode()).hexdigest(), f'{OUT}/{path.name}')
        if message.startswith('{'):
            result = json.loads(message)
            if code == 2:
                if first_warning(ctx, result['key'], began=ctx['card_began']):
                    message = result['reject']
                else:
                    ctx['kept_card'].update(key=result['key'], issues=result['issues'], note=result['note'])
                    return
            elif not code:
                ctx['kept_card']['notice'] = (result['notice'], result['message'])
                return
    except Exception:  # 可选插件缺失或无法读取时，仍允许出图。
        notes.append('- 字卡未核。核对工具未能读取本次排版或素材。')
        return
    finally:
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                notes.append(f'- 临时排版文件 {path.name} 未能清理。')
    if code == 2:
        raise Bad(message)
    if code:
        notes.append('- 字卡未核。素材核对工具没有返回结果。')
    elif message:
        notes.append('- ' + message)


def choices(ctx, a, items, notes):
    """逐步输入。两轮按相同的文字尺寸和行距排，选中时只变颜色。"""
    from .score import cue
    work = ctx['work']
    W, H, _ = canvas_size(work, a)
    if not tall(W, H) or not a.pick or a.badge or a.reveal or a.pos != 'center' or a.bg or a.style:
        raise Bad('--next 用竖屏默认章节卡，--pick 写要接上的项号。不要同时写 --reveal、--badge、自定底图或样式。')
    following = [x.strip() for x in a.following.splitlines() if x.strip()]
    rows = max(len(items), len(following))
    if not following or rows > 5 or '\n' in a.label:
        raise Bad('题干写一行，每组选项最多五行，下一组至少一项。')
    result = a.label + items[a.pick - 1]
    check_card(ctx, a, {'题干': a.label, '选中后': result, '选项': ' '.join(items),
                     '下一组': ' '.join(following)}, notes)
    style, _ = load_style(work, '')
    row_h = min(.085 * H, .315 * H / rows)
    px = min(W * .082, row_h * .51)
    font = draw.font(work, style, px, bold=True)
    scale = max(font.getlength(x) for x in [result, a.label, *items, *following]) / (.62 * W)
    if scale > 1:
        px *= .99 / scale
        if px < .043 * W:
            raise Bad('题干接上选项后字太小。请缩短文字或拆成两张卡。')
        font = draw.font(work, style, px, bold=True)
    start = H * .43 - (rows + 1.32) * row_h / 2
    files = []
    for k, (prompt, options, selected) in enumerate(((a.label, items, 0), (a.label, items, a.pick),
                                                        (result, following, 0)), 1):
        base = gradient(W, H, '#1d2f9c', '#14113f')
        for i, text in enumerate([prompt, *options]):
            y = start + (i + .32 if i else 0) * row_h
            picked = i > 0 and i == selected
            fill = '#ffd23f' if picked else '#f3f6ff' if not i else '#0c1552'
            draw.rounded(base, .15 * W, y, .85 * W, y + row_h * .91, row_h * .15, fill)
            layer = draw.text_layer(font, text, '#131b45' if picked or not i else '#ffffff')
            x = W * .19 if not i else (W - layer.width) / 2
            draw.put(base, layer, x, y + (.91 * row_h - layer.height) / 2)
            if not i:
                cursor = x + layer.width + W * .008
                draw.rounded(base, cursor, y + row_h * .2, cursor + W * .005, y + row_h * .71, 1, '#3b5fcc')
        rel, path = out_path(work, f'{a.name or "选项"}_{k}', '.png')
        draw.save_png(base, path)
        ctx['emit']('made', what='选项卡', file=rel)
        files.append(rel)
    return '\n'.join([f'按顺序放三张图，分别是待选、选中第 {a.pick} 项、接成「{result}」后换下一组。', *files,
                      *notes, cue(ctx, a, files)]), 0


def run(args, ctx):
    ctx['card_began'] = time.monotonic_ns()
    a = parser().parse_args(args)
    # 参数里的反斜杠加 n 和终端传来的真实换行，都按手动分段排。
    for field in ('words', 'following'):
        value = getattr(a, field)
        if value:
            setattr(a, field, value.replace('\r\n', '\n').replace('\r', '\n').replace('\\n', '\n'))
    kind = KINDS.get(a.kind)
    if a.prompt and a.label:
        raise Bad('题干和小标签只留一个。')
    if not kind:
        raise Bad(f'卡的种类写 说明、引文、章节 之一，你写的是 {a.kind!r}。写法：{USAGE}')
    if not a.words.strip():
        raise Bad('卡上的字不能是空的。')
    if kind == 'quote' and not a.source:
        raise Bad('引文卡要写出处：--source "作者《书名》" 这样。真没有出处就用说明卡。')
    draw.need()
    work = ctx['work']
    notes = []
    if kind == 'chapter' and a.label and label_problem(a.label):
        notes.append(f'- {label_problem(a.label)}。小标签只写这一段讲的是什么（比如 原理、例子、办法、结论），多数卡不用写；'
                     '要这几个字就写进大字里。')
        a.label = ''
    if kind == 'chapter' and a.label:
        heard = said_in(a.label, spoken_lines(work))
        if heard:
            notes.append(f'- 小标签「{a.label}」就是口播里「{heard.strip()[:24]}」这句话，字幕会念，画在卡上就是上下两处读同一句，没画。'
                         '小标签只写这一段讲的是什么（比如 原理、例子、办法、结论），多数卡不用写。')
            a.label = ''
    if a.following is not None or a.pick is not None or a.badge or a.prompt:
        if not a.prompt.strip() or kind != 'chapter' or a.editable or a.label:
            raise Bad('候选项用章节卡，--prompt 写题干或已有输入。不要另加 --label 或 --editable。')
        items = [x.strip() for x in a.words.splitlines() if x.strip()]
        if len(items) < 2 or len(items) > 10 or (a.pick is not None and not 1 <= a.pick <= len(items)):
            raise Bad('候选项一行一个，写 2 到 10 行。--pick 从 1 开始，不能超过项数。')
        if a.badge and (a.pick is None or '\n' in a.badge):
            raise Bad('--badge 写一行短标注，并用 --pick 指定标在哪一项。')
        a.label = a.prompt.strip()
        for i, item in enumerate(items):
            repeat = next((n for n in range(min(len(item), len(a.label)), 1, -1) if a.label.endswith(item[:n])), 0)
            if repeat:
                notes.append(f'- 题干末尾和第 {i+1} 项开头都写了「{item[:repeat]}」。如果是接着输入，请核对重复的字。')
        if a.following is not None:
            return choices(ctx, a, items, notes)
        if not is_list('\n'.join(items)):
            items = [f'{chr(0x2460+i)} {x}' for i, x in enumerate(items)]
        if a.badge:
            items[a.pick - 1] += '  ' + a.badge
        a.words = '\n'.join(items)
    if a.reveal and a.editable:
        raise Bad('--reveal 和 --editable 不能一起用：逐项出现是几张画好字的图。要能改字就不写 --reveal，每项放一个文字片段。')
    if a.reveal and (kind != 'chapter' or len([x for x in a.words.split('\n') if x.strip()]) < 2):
        raise Bad('--reveal 用在两行以上的章节卡（比如编号单子），一行出一张、位置不变。这张卡用不上，去掉 --reveal。')
    style, style_note = load_style(work, a.style)
    W, H, size_note = canvas_size(work, a)
    if tall(W, H) and a.pos == 'center':
        # 竖屏卡上小标签、大字、灰色「原文：…」出处，再加顶部标题和字幕，一屏读四五层字（
        # 好几条都是照做法里的示例写的）。竖屏的说明卡、章节卡不画出处小字
        if kind != 'quote' and a.source:
            notes.append(f'- 出处「{a.source[:20]}」没画：竖屏卡上再加一行出处，连顶部标题和字幕一屏就有四五层字。'
                         '原文在截图那一段给观众看，出处写进交付说明；真要标就放进截图那张的说明字里。')
            a.source = ''
        # --width 1.0、0.95 时两行大字从左顶到右，推近后只剩一线边
        try:
            if a.width and float(a.width) > 0.72:
                notes.append(f'- --width {a.width} 在竖屏上会让字贴到两边、右边落进平台按钮那一列，按默认的 0.72 排了。')
                a.width = '0.72'
        except ValueError:
            pass
        # 标题或标签重复正文时，保留完整正文。
        for field in ('title', 'label'):
            heading = getattr(a, field)
            if heading and bare_words(heading) in {bare_words(line) for line in a.words.splitlines()}:
                setattr(a, field, '')
                notes.append(f'- 「{heading[:24]}」和正文一行相同，只画正文。')
    fields = {'正文': a.words}
    if kind == 'chapter' and a.label:
        fields['小标签'] = a.label
    if kind == 'note' and a.title:
        fields['标题'] = a.title
    if a.source:
        fields['出处'] = a.source
    check_card(ctx, a, {k: ' '.join(v.splitlines()) for k, v in fields.items() if v.strip()}, notes)
    u = unit(W, H, style)
    bg = a.bg.strip()
    clear = bg in ('透明', 'none', 'transparent')
    if bg.startswith('#'):
        color(bg, '--bg')
    look = tall(W, H) and not bg and not a.style and style == load_style(work, '')[0] and style['background'] == DEFAULT_STYLE['background']
    if look:   # 竖屏、没指定底和样式时用同一套默认版式：深蓝上下渐变底、小标签是深色胶囊黄字
        style = dict(style, accent='#ffd23f')
        base, bg_note = gradient(W, H, '#1d2f9c', '#14113f'), '竖屏默认版式：深蓝渐变底，小标签是深色胶囊黄字（要别的样子写 --bg 或 --style）'
    else:
        base, bg_note = draw.background(work, W, H, bg, style)
    parts = blocks(work, style, kind, a, W, H)
    if look:
        for part in parts:
            if part[0] == a.label and a.label and part[7] == '':
                part[7] = 'pill'
    layers = []
    for text, f, col, align, px, bold, gap, extra in parts:
        # 编号单子：各行左边对齐、整块居中，编号在同一列
        inner = 'left' if extra == 'list' else align
        image = draw.text_layer(f, text, col, align=inner, spacing=0.4)
        if a.prompt and extra == 'list':
            if len(text.splitlines()) != len(items):
                raise Bad('候选项太长，编号会错行。请缩短选项或标注。')
            if a.pick:
                selected = draw.text_layer(f, items[a.pick - 1], style['accent'])
                image.paste(selected, (0, round((a.pick - 1) * sum(f.getmetrics()) * 1.4)))
        layers.append((image, gap, align, extra, text, f, col, px, bold))
    block_w = max(l[0].width for l in layers)
    quote_pad = 0
    if any(l[3] == 'quote' for l in layers):
        qf = draw.font(work, style, 150 * u, bold=True)
        mark = draw.text_layer(qf, '“', style['accent'])
        quote_pad = mark.width * 0.6
    block_h = sum(l[0].height + l[1] for l in layers) + (16 * u if any(l[3] == 'bar' for l in layers) else 0)
    left = (W - block_w) / 2 + quote_pad / 2
    # 竖屏：字块中心在画面高 45% 处，下面留给字幕，平台盖住的底边那一块不放要紧的东西
    top = {'center': (H * 0.45 if tall(W, H) else H / 2) - block_h / 2, 'top': H * 0.14, 'bottom': H * 0.86 - block_h}[a.pos]
    band = not tall(W, H) and a.pos == 'center' and top + block_h > H * 0.83   # 横屏：下沿约 17% 留给字幕
    if band:
        top = max(H * 0.06, H * 0.83 - block_h)
    low = tall(W, H) and a.pos == 'center' and top + block_h > H * 0.68   # 竖屏：字块下沿不过画面高 68%，下面是字幕（y=-0.44 上下）
    if low:
        top = max(H * 0.15, H * 0.68 - block_h)
    if low and top + block_h > H * .69:
        raise Bad('字块放不进标题和字幕之间。请把正文拆成两张卡再排。')
    pad = 48 * u
    if clear and tall(W, H) and a.pos == 'center':   # 竖屏透明底：底板左右占满安全区、高到画面的四成以上，不是一小块浮在上面
        safe = max(80, W * 0.075)
        half = max(block_h / 2 + pad, H * 0.21)
        draw.rounded(base, safe, H * 0.45 - half, W - safe, H * 0.45 + half, 18 * u, style['panel'], style['panel_alpha'])
    elif clear:
        draw.rounded(base, left - pad - quote_pad, top - pad, left + block_w + pad, top + block_h + pad, 18 * u, style['panel'], style['panel_alpha'])
    big_i = next((i for i, l in enumerate(layers) if l[8]), len(layers) - 1) if kind == 'chapter' else -1
    steps = [None]
    if a.reveal:   # 逐项出现：照整张单子排好位置，第 k 张只画到第 k 项，位置都一样
        f_big, total, steps = layers[big_i][5], 0, []
        for item in [x for x in a.words.split('\n') if x.strip()]:
            total += len(draw.wrap_soft(f_big, item, layers[big_i][0].width + 1).split('\n'))   # 这一项断成了几行
            steps.append(total)
    clean = base
    files = []
    for k, shown in enumerate(steps, 1):
        base = clean.copy()
        y = top
        placed = []
        lettering = []
        spots = []   # (字, 字号, 左, 上, 右, 下)
        for i, (layer, gap, align, extra, text, f, col, px, bold) in enumerate(layers):
            x = left + (block_w - layer.width) / 2 if align == 'center' else left + block_w - layer.width if align == 'right' else left
            if extra == 'quote':
                draw.put(base, mark, left - quote_pad - mark.width * 0.15, y - mark.height * 0.35)
            if extra == 'pill' and not a.editable:
                pp = px * 0.45
                draw.rounded(base, x - pp * 1.4, y - pp * 0.5, x + layer.width + pp * 1.4, y + layer.height + pp * 0.5, layer.height / 2 + pp * 0.5, '#0b1030', 0.85)
            if not a.editable:
                visible = hide_after(layer, f, shown, 0.4) if shown and i == big_i else layer
                draw.put(base, visible, x, y)
                box = visible.getbbox()
                if box:
                    words = '\n'.join(text.split('\n')[:shown]) if shown and i == big_i else text
                    lettering.append([words, px, round(x)+box[0], round(y)+box[1], round(x)+box[2], round(y)+box[3]])
            placed.append((text, x + layer.width / 2, y + layer.height / 2, px, col, bold, align, layer.width))
            spots.append((text, px, x, y, x + layer.width, y + layer.height))
            y += layer.height
            if extra == 'bar':
                bx = left + (block_w - 80 * u) / 2 if align == 'center' else left
                draw.rounded(base, bx, y + 10 * u, bx + 80 * u, y + 16 * u, 3 * u, style['accent'], 1.0)
                y += 16 * u
            y += gap
        label = {'note': '说明卡', 'quote': '引文卡', 'chapter': '章节卡'}[kind]
        first = re.sub(r'\s+', '', (a.title or a.label or a.words))[:12]
        stem = a.name or f'{label}_{first}' + ('_底' if a.editable else '')
        out_rel, out_abs = out_path(work, stem + (f'_{k}' if shown else ''), '.png')
        draw.save_png(base, out_abs, lettering)
        ctx['emit']('made', what=label, file=out_rel)
        files.append(out_rel)
    dur = '1' if kind == 'note' and not a.title else '3'
    lines = [f'做好了{label}：{out_rel}（{W}×{H} 的 PNG，{bg_note}{"，字下面垫了半透明底板" if clear else ""}）。{size_note}。{style_note}。']
    if not tall(W, H) and a.pos == 'center':
        lines.append(f'- 下沿留给字幕：画面最下面约 {round(H * 0.17)} 像素不放字' + ('，字多，字块往上挪了。' if band else '。'))
    if tall(W, H) and a.pos == 'center':
        lines.append(f'- 竖屏：字块中心在画面高 45% 处（第 {round(H * 0.45)} 像素），字幕放在卡片下面（y=-0.44 上下，离底边不少于 480 像素），'
                     '底边那一块平台的标题和按钮会盖住，不放要紧的字。')
    def preview(t):
        rows = t.split('\n')
        if len(rows) == 1:
            return f'「{t[:12]}」'
        visible = r'\n'.join(rows)
        return f'{len(rows)} 行「{visible[:100]}{"…" if len(visible) > 100 else ""}」'

    lines.append('- 每块字（从上往下）：' + '；'.join(
        f'{preview(t)}字号 {round(px)} 像素，在画面 x {round(l)} 到 {round(r)}、y {round(tp)} 到 {round(bt)}'
        for t, px, l, tp, r, bt in spots) + '。')
    main = max(spots, key=lambda s: s[1])
    if main[1] < min(W, H) / 20:
        lines.append(f'- 最大的字只有 {round(main[1])} 像素，在 {W}×{H} 的画面上偏小，手机上不好认；'
                     f'在样式里把 scale 调大（比如 --style 文件里写 "scale": 1.6），或者换章节卡（大字）。')
    for t, px, l, tp, r, bt in spots:
        if l < 0 or tp < 0 or r > W or bt > H:
            lines.append(f'- 「{t[:12]}」超出了画面，字太多或太大；减字、换行，或者把 --width 调小。')
    if low:
        lines.append(f'- 字多，字块往上挪了，下沿在第 {round(top + block_h)} 像素，不压字幕（字幕在第 {round(H * 0.72)} 像素上下）。')
    if top + block_h > H * 0.69:
        lines.append(f'- 字块下沿到了第 {round(top + block_h)} 像素，会压到字幕；减字或拆成两张卡。')
    lines += notes
    if a.reveal:
        lines.append(f'- 逐项出现：做了 {len(files)} 张，位置一样，第 k 张画到第 k 项：' + '、'.join(files) +
                     '。画面单子里一张一行，每张从口播讲到这一项的那句开头放到下一项开头，最后一张放到这段讲完。')
    elif kind == 'chapter' and is_list(a.words):
        before = earlier_part(work, a.words)
        if before:
            lines.append(f'- 之前做的 {before} 是这张单子的前几项。两张前后放，加一项时整块字会上下跳、编号也对不齐；'
                         f'改用这一条加 --reveal 重出几张，替换掉那两张。')
        lines.append('- 这是编号单子，各行左边对齐、编号在一列。要讲到哪项出哪项，同一条命令加 --reveal 一次出齐几张，'
                     '不要分几张卡各做一份（各做一份时字块会随行数上下跳）。每项写成单独读得懂的短语，写清动作和对象。')
    if unused(kind, a):
        lines.append(f'- {"、".join(unused(kind, a))} 这种卡没用上，图里没有画（--title 只有说明卡画，--label 只有章节卡画）。')
    if not a.editable:
        lines += ['- 字画在图里了，剪辑页里改不了字；要能改字，加 --editable 重做一份（字放成文字片段）。']
    if clear:
        lines += ['- 放进时间线（叠在视频上面）：' + track_hint(),
                  f'  cut add 集名 {out_rel} --track 那条画面轨 --at 秒 --dur {dur} alpha_in=0.3 alpha_out=0.3 alpha_in_curve=in_out alpha_out_curve=in_out']
    else:
        lines += [f'- 放进时间线：cut add 集名 {out_rel} --at 秒 --dur {dur}（不透明，整个盖住画面；放主轨或叠在主轨上面都行）。',
                  '  要渐显渐隐就在后面加 alpha_in=0.3 alpha_out=0.3 alpha_in_curve=in_out alpha_out_curve=in_out。']
    if a.editable:
        lines += [f'- 字没画进图里，要放成文字片段（位置、字号照这张卡排好的；--at 和 --dur 和底图那段一样）。同一条文字轨上的片段不能重叠，所以每一块字放在各自的一条文字轨上：先 cut track 集名 add text 加 {len(placed)} 条文字轨，cut show 集名 看编号，命令里的 --track 照顺序写：']
        family = draw.family(work, style)
        for n, (text, cx, cy, px, col, bold, align, lw) in enumerate(placed, 1):
            lines.append('  ' + text_cmd(text, cx, cy, px, col, bold, align, lw, W, H, family, track=f'第{n}条文字轨'))
    if tall(W, H) and not clear and not a.editable and a.pos == 'center':
        from .score import cue
        lines.append(cue(ctx, a, files))
    return '\n'.join(lines), 0
