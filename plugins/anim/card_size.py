"""要点、金句这两张「讲话内容」的字卡：字多大、框多宽、摆在哪，照画面大小和字数算。手机上一眼能读，不压字幕，也尽量不压人脸。

尺寸都按成片的像素算，竖屏以宽为准，横屏以高为准。字从大到小试，挑第一档高度放得下的；到最小一档还放不下就用最小一档，框长高一点，字不再缩。
字幕默认的位置：竖屏在画面高 66% 到 76%，横屏在 83% 到 97%（cut 的 SUB_Y_PORTRAIT 和剪辑页的默认高度，最多两行）。
摆在下面时，卡都放在字幕上面，竖屏的离两行字幕至少 65 像素，两块深底才分得开。横屏的左右两栏窄一点，不压中间的人。竖屏放不下左右两栏，写左、右就靠那一边放在下面。
竖屏的片子多半发到抖音、视频号、小红书，画面底下、右边一列、最上面会被平台的界面盖住，卡整张落在 SAFE 里面（各家的数和来源见 README）。
竖屏先放胸口那一段（字幕上面、下巴下面）；那几秒脸低、胸口放不下，就放到头顶上面（room、seats）。
标题、数字、柱状三种不是讲话内容的，竖屏放在上面、下面时也落在同一段里（small）。
只管新做的（分镜里有 fit 的）；以前做的照以前的样子出，3:4、4:5、1:1、4:3 的画面也照以前的样子出（suits）。"""
import math
import re

TEMPLATES = ('要点', '金句')
TALL = 1.5            # 高是宽的这么多倍以上算竖屏（和 templates.frame 一样）
SUBS = {True: (0.663, 0.757), False: (0.83, 0.97)}   # 字幕占的高度：竖屏、横屏
SAFE = dict(top=0.15, bottom=0.371, left=0.1, right=0.185)   # 竖屏四边各让开画面的几成。没有一家公布过普通视频的数，取能查到的几家说法里最靠里的（2026-12-24 查）
CHEST = 0.182         # 竖屏的卡最高占画面高的几成：胸口那一段就这么高，放得下一个标题三条
WIDTH, LEAST = 0.6, 0.56   # 竖屏的卡最宽、最窄占画面宽的几成：摆在正中，右边沿让开平台那一列按钮；差不多宽，一张接一张看不跳
TITLE = {True: (9.4, 8.6, 7.9, 7.2, 6.1), False: (9.2, 8.6, 8, 7.4, 6.8)}   # 要点卡标题字号，占短边的百分之几，从大到小
ITEM = {True: (6.8, 6.2, 5.8, 5.4, 5.4), False: (6.8, 6.3, 5.8, 5.4, 5)}      # 要点卡每一条的字号；和上面一档对一档
QUOTE = {True: (7.4, 7, 6.6, 6.2, 5.8, 5.6), False: (9.4, 8.6, 7.8, 7, 6.2, 5.6)}   # 金句的字号
SPACE, TIGHT = (1.18, 1.28, 0.22), (1.12, 1.17, 0.13)   # 标题的行高、每一条的行高、两条之间空多少；字缩到最小一档还差一点的，再收一点行距
HANG = '，。、；：！？'   # 占一个字宽、右半边是空的标点：一行最后是它，看着右边多空一块

PIECE = re.compile(r"[“‘《（「『【]*(?:[A-Za-z0-9][A-Za-z0-9_.%'’+-]*|.)[，。！？；：、）》」』”’】…,.!?;:]*", re.S)


def pieces(text):
    """一个字一段，标点跟着前一个字（引号的前一半跟着后一个字），英文一个词一段：折行时标点不落在行首，英文词不从中间断。"""
    return PIECE.findall(str(text))


def em(text):
    """这几个字有几个字宽：中文算一个，英文数字算大半个。"""
    return sum(1 if ord(c) > 0x2E7F or c in '“”‘’…—' else 0.32 if c in " .,:;'|!il" else 0.62 for c in str(text))


def lines(text, px, room):
    """这么大的字、这么宽的地方，折成几行：一段一段往里放，放不下就换行。"""
    n, used = 1, 0.0
    for x in pieces(text):
        w = em(x) * px * 1.02
        if used and used + w > room:
            n, used = n + 1, 0.0
        used += w
        if used > room:   # 一段比一行还长（很长的英文词）
            n, used = n + math.ceil(used / room) - 1, used % room
    return n


def clauses(text):
    """在标点后面断开的几小句，好让一行正好是一小句。"""
    return re.findall(r'[^，。！？；：,!?;]+[，。！？；：,!?;”’」』）)]*', str(text)) or [str(text)]


def tall(size):
    return size[1] >= size[0] * TALL


def suits(size):
    """这套字号和位置管不管这种画面：只管竖屏（9:16 上下）和宽屏（16:9 上下）。3:4、4:5、1:1、4:3 两边的栏太窄，字会一个词折成两行、长的出画，
    字幕也不在横屏那个高度，先照以前的样子出，等单独排过再说。"""
    return tall(size) or size[0] >= size[1] * 1.6


def spot(size, place, clear):
    """框摆在哪：(css, 框最宽几像素, 最高几像素)。"""
    w, h = size
    up = tall(size)
    if not clear:   # 整屏的卡：居中，地方大
        wide = w * (0.86 if up else 0.78)
        return f'left:50%;right:auto;width:max-content;max-width:{wide:.0f}px;top:{45 if up else 50}%;transform:translate(-50%,-50%)', wide, h * (0.5 if up else 0.7)
    side = 'left' if 'left' in place else 'right' if 'right' in place else ''
    low = SAFE['bottom'] if up else 1 - SUBS[False][0] + 0.02   # 下面留多少：都在字幕上面
    high = CHEST if up else 0.36
    wide = w * (WIDTH if up else 0.345 if side else 0.7)
    x = f'{side}:{w * (SAFE[side] if up else 0.03):.0f}px;{"right" if side == "left" else "left"}:auto;' if side else 'left:50%;right:auto;'
    move = '0' if side else '-50%'
    if place in ('top', 'top-left', 'top-right'):
        y, dy = f'top:{h * (SAFE["top"] if up else 0.055):.0f}px;', '0'
    elif place == 'center' or side and place == side and not up:   # 横屏的左右两栏：竖着居中，偏上一点让开字幕
        y, dy, high = f'top:{45 if up else 44}%;', '-50%', 0.4 if up else 0.7
    else:
        y, dy = f'top:auto;bottom:{h * low:.0f}px;', '0'
    least = w * LEAST if up and not side else 0
    return f'{x}width:max-content;min-width:{least:.0f}px;max-width:{wide:.0f}px;{y}transform:translate({move},{dy})', wide, h * high


def pad(size):
    short = min(size)
    return (short * 0.017, short * 0.028) if tall(size) else (short * 0.023, short * 0.045)   # 上下、左右


def bullet(size):
    """每条前面的圆点：(直径, 和字隔多少, 左边空多少)，占字号的几成。"""
    return (0.42, 0.4, 0.06) if tall(size) else (0.5, 0.5, 0.08)


def room(place, faces):
    """竖屏这个位置不压脸，卡最高能占画面高的几成。faces 是那几秒的脸 [(左, 上, 右, 下)]，都是占画面的几成；
    认脸的框只到额头，头发再往上让半张脸的六成。"""
    side = 'left' if 'left' in place else 'right' if 'right' in place else ''
    a = SAFE['left'] if side == 'left' else 1 - SAFE['right'] - WIDTH if side == 'right' else 0.5 - WIDTH / 2
    near = [f for f in faces or [] if f[0] < a + WIDTH and f[2] > a]
    if 'top' in place:
        return max(0, min([CHEST] + [f[1] - (f[3] - f[1]) * 0.3 - SAFE['top'] - 0.008 for f in near]))
    return max(0, min([CHEST] + [1 - SAFE['bottom'] - f[3] - 0.008 for f in near]))


def seats(template, text, size, faces):
    """没写放哪的竖屏卡：先胸口，再头顶上面，挑第一个放得下的。回 (放哪, 最高占几成, 放不放得下)；都放不下的回差得最少的那处。"""
    tries = []
    for place in ('bottom', 'top'):
        have = room(place, faces)
        deep = depth(template, text, size, place, have) / size[1]
        if deep <= have + 0.001:
            return place, have, True
        tries.append((deep - have, place, have))
    return *min(tries)[1:], False


OTHERS = ('标题', '数字', '柱状')   # 不是讲话内容的几张：竖屏放在上面、下面的，也落在同一段里


def unit(size):
    """老版式里的一格是多少像素（templates.frame 的 u）。"""
    return min(size) / 100 * (1.3 if tall(size) else 1)


def least(k):
    """副标题、说明最小几格：卡画小了，这几行也不小于画面宽的 4%。"""
    return 4 / 1.3 / k


CHART = dict(title=5.5, row=1.2)   # 柱状图的标题几格、行高


def small(template, text, size):
    """标题、数字、柱状在竖屏那一段里画多大：(比原来的几成, 柱子那一块多高)，后一个是像素，只有柱状有。
    标题、数字从原来的大小往下试，第一档宽、高都放得下的，能不折行就不折行；柱状的字留得大一点，只把柱子压矮。"""
    u, wide, high = unit(size), size[0] * WIDTH, size[1] * CHEST
    if template == '柱状':
        k = 0.55 if text.get('title') else 0.6
        return k, high - (6 + (CHART['title'] * CHART['row'] + 2 if text.get('title') else 0)) * u * k   # 里面数、柱子、名字怎么分由格子自己排
    fits = {}
    for step in range(20, 5, -1):
        k = step / 20
        room, aside = wide - 8 * u * k, max(least(k), 3.6 if template == '标题' else 4) * u * k
        if template == '标题':
            px = text['px'] * u * k
            rows = lines(text['title'], px * 1.04, room)
            deep = (6 + 6.9) * u * k + rows * px * 1.2 + (lines(text['sub'], aside, room) * aside * 1.35 if text.get('sub') else 0)
        else:
            rows = 1
            across = (sum(0.34 if c in '.,' else 0.68 for c in text['value']) * 16 + em(text.get('unit') or '') * 6 + 1) * u * k
            deep = (6 + 16) * u * k + (lines(text['label'], aside, room) * aside * 1.35 + 3 * u * k if text.get('label') else 0)
            if across > room:
                continue
        if deep <= high and rows not in fits:
            fits[rows] = k
    if not fits:
        return 0.3, 0
    most = max(fits.values())
    return next(k for n, k in sorted(fits.items()) if k >= most * 0.8), 0   # 一行的不比两行的小太多，就用一行的


def depth(template, text, size, place, high=None):
    """这张卡摆在这里大约多高（像素）。"""
    if template == '要点':
        return points(text['title'], text['items'], size, True, place, high)[3]
    return quote(text['quote'], text.get('source') or '', size, True, place, high)[2]


def points(title, items, size, clear, place, room=None):
    """要点卡：回 (css, 标题字号, 每条字号, 框大约多高, 行距)。"""
    up, short, (py, px) = tall(size), min(size), pad(size)
    where, wide, high = spot(size, place, clear)
    high = high if room is None else min(high, size[1] * room)   # 那几秒的脸让出来多高
    for big, small, space in [*((*x, SPACE) for x in zip(TITLE[up], ITEM[up])), (TITLE[up][-1], ITEM[up][-1], TIGHT)]:
        lead, row, gap = space
        t, s = big * short / 100, small * short / 100
        inside = wide - 2 * px
        t = max(s * 1.12, min(t, inside / max(1, em(title)) / 1.02)) if em(title) * s * 1.12 <= inside else t   # 标题先缩一点保一行，缩到和每条差不多大还放不下才折行
        rows = [lines(x, s, inside - (sum(bullet(size)) + 0.07 * (not up)) * s) for x in items]
        deep = 2 * py + lines(title, t, inside) * t * lead + s * 0.3 + sum(rows) * s * row + (len(items) - 1) * s * gap
        if deep <= high:
            break
    return where, t, s, deep, space


def hang(rows):
    """这几行里最宽的那行，最后的标点右边空着多少个字宽：框照看得见的字算宽窄，两边才一样空。"""
    ends = lambda x: 0.5 if x[-1:] in HANG else 0   # noqa: E731
    return round(max(map(em, rows)) - max(em(x) - ends(x) for x in rows), 3) if rows else 0


def quote(text, source, size, clear, place, room=None):
    """金句卡：回 (css, 字号, 框大约多高, 分成哪几行)。先挑每行正好是一小句的一档，都不行才由着它在字中间折（行回 None）。"""
    up, short, (py, px) = tall(size), min(size), pad(size)
    where, wide, high = spot(size, place, clear)
    high = high if room is None else min(high, size[1] * room)
    inside, some = wide - 2 * px, clauses(text)
    seen = lambda x: em(x) - (0.5 if up and x[-1:] in HANG else 0)   # noqa: E731
    rest = lambda s, n: 2 * py + s * 0.72 + n * s * 1.3 + (short * 0.05 * 1.5 if source else 0)   # noqa: E731
    for big in QUOTE[up][:4]:
        s = big * short / 100
        if len(some) > 1 and all(seen(x) * s * 1.02 <= inside for x in some) and rest(s, len(some)) <= high:
            return where, s, rest(s, len(some)), some
    for big in QUOTE[up]:
        s = big * short / 100
        deep = rest(s, lines(text, s, inside))
        if deep <= high:
            break
    return where, s, deep, None
