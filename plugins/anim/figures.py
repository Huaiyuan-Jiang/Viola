"""把话里的数字写成一样的，好拿来比：讲的「一百二」「九块九」「三万份」「八百多万」，卡上写成「120」「9.9」「3 万」「800 万」，都是一个数。

只管常见的说法；看不懂的照原样留着，不猜。"""
import re

DIGITS = '零一二三四五六七八九'
UNIT = {'十': 10, '百': 100, '千': 1000, '万': 10000, '亿': 100000000}
RUN = re.compile('[零〇一二两三四五六七八九十百千万亿]+(?:点[零〇一二两三四五六七八九]+(?!十))?')
WORDS = re.compile('双十[一二]|十分(?![钟之])|十足|千万(?=别|不|要|记|小心|注意)|万一')   # 里面有数字的字，说的不是数
EACH = '斤公克千米个件份盒瓶只条张次天位人杯本套双箱袋支台年月'   # 「五块一斤」：后一个数是另一样
BIG = re.compile(r'(\d+(?:\.\d+)?)\s*(?:多|来|几)?\s*(万|亿|千(?![克米瓦])|百(?!分之))(?:\s*([1-9])(?!\s*[\d.万千百亿%' + EACH + ']))?')
MIXED = re.compile(r'(?<![\d.])(\d+)\s*万\s*(\d)\s*千(?![克米瓦])(?:\s*(\d)\s*百(?!分之))?')   # 1 万 2 千
ABOUT = re.compile('(?<![零一二两三四五六七八九十百千万亿点])([一二两三四五六七八])([二两三四五六七八九])(?:([十百千万亿])|(?=[^零一二两三四五六七八九十百千万亿点折]))')   # 两三千、七八年：说的是一段。八五折不是
TEENS = re.compile('([二三四五六七八九]?十)([一二三四五六七八])([二三四五六七八九])(?=[^零一二两三四五六七八九十百千万亿点折])')   # 十七八块
HALF = re.compile(r'(?<![\d.])(\d+)(个?(?:年|月|天|小时|斤|公斤|倍|度|米|公里|块|万|岁|成))半(?![年价天路夜月])')   # 两年半是 2.5 年
UNITS = '块折年天倍点%度月周斤'   # 同一个单位的数字不一样，就是写错了


def chinese(m):
    """一串中文数字：三十 30，二零二六 2026，三点五 3.5，一百二 120，两万三 23000。"""
    whole, _, tail = m[0].replace('〇', '零').replace('两', '二').partition('点')
    if not set(whole) & set(UNIT):
        out = ''.join(str(DIGITS.index(c)) for c in whole)
    else:
        out = ''
        total = part = last = 0
        digit, zero, began = None, False, False

        def value():
            if digit is None:
                return total + part
            return total + part + (digit * last // 10 if last >= 100 and not zero else digit)   # 一百二：后面那个数省了「十」

        for c in whole + '|':
            if c in DIGITS[1:] and digit is None:
                digit, began = DIGITS.index(c), True
            elif c == '零':
                zero = True
            elif c in UNIT and (began or c == '十'):
                step = UNIT[c]
                if step >= 10000:
                    low = part + (digit or 0)
                    total, part = total + low * step if total > step else (total + low) * step, 0   # 三亿五千万
                else:
                    part += (1 if digit is None else digit) * step
                digit, last, zero, began = None, step, False, True
            else:   # 又来一个数（三十五一斤、两三万），或者完了
                if began:
                    lone = digit is not None and not last and not (total or part)
                    out += DIGITS[digit] if lone and c != '|' or lone and out[-1:].isdigit() else ('至' if out[-1:].isdigit() else '') + str(value())
                total = part = last = 0
                digit, zero, began = None, False, False
                if c in DIGITS[1:]:
                    digit, began = DIGITS.index(c), True
                elif c in UNIT:   # 千万、百分之：不是数
                    out += c
    return out + ('.' + ''.join(str(DIGITS.index(c)) for c in tail) if tail else '')


def big(m):
    """12 万、800 多万、1 万 2、3 千 8。"""
    step = UNIT[m[2]]
    value = float(m[1]) * step + (int(m[3]) * step / 10 if m[3] else 0)
    return f'{value:.4f}'.rstrip('0').rstrip('.')


def span(m):
    """两三天、七八年、三五块：挨着的两个数说的是一段，2 至 3 天。别的（一五一十、编号）不动。"""
    a, b = (DIGITS.index(x.replace('两', '二')) for x in m.group(1, 2))
    return f'{m[1]}{m[3] or ""}至{m[2]}{m[3] or ""}' if b - a == 1 or (a, b) == (3, 5) else m[0]


def plain(text):
    """数字、价钱、折扣、百分数写成一样的，别的字不动。"""
    text = re.sub(r'(?<=\d)[,，](?=\d{3}(?!\d))', '', str(text).lower().replace('％', '%'))
    text = re.sub(r'双\s*(?=1[12](?!\d))', '双', text).replace('双11', '双十一').replace('双12', '双十二')
    held = []
    text = WORDS.sub(lambda m: held.append(m[0]) or f'{chr(0xe100 + len(held) - 1)}', text)
    text = text.replace('百分之百', '100%').replace('点一刻', '点15分').replace('点三刻', '点45分')
    text = re.sub('([块毛][一二三四五六七八九])(?=[一二两三四五六七八九])', r'\1 ', text)   # 九块九一斤：九和一是两个数；五块三十根不拆
    text = ABOUT.sub(span, TEENS.sub(lambda m: f'{m[1]}{m[2]}至{m[1]}{m[3]}' if DIGITS.index(m[3]) - DIGITS.index(m[2]) == 1 else m[0], text))
    text = RUN.sub(chinese, text)
    text = MIXED.sub(lambda m: str(int(m[1]) * 10000 + int(m[2]) * 1000 + int(m[3] or 0) * 100), text)
    text = re.sub(r'(?<=\d)([万千百])至(\d+(?:\.\d+)?)\s*\1', r'\1至\2\1', text)
    text = re.sub(r'(?<=\d)\s*w(?![a-z])', '万', text)
    while (new := BIG.sub(big, text)) != text:
        text = new
    text = re.sub(r'(?<=\d)\s*(?:块钱|元|块)', '块', text)
    text = re.sub(r'(?<![\d.])(\d+)块\s*(\d)(?:毛(\d)?)?(?!\d|\s*(?:[' + EACH + ']|包(?!邮)))', lambda m: f'{m[1]}.{m[2]}{m[3] or ""}块', text)   # 九块九
    text = re.sub(r'(?<![\d.块])(\d)\s*毛(?:钱|(\d)(?!\d))?', lambda m: f'0.{m[1]}{m[2] or ""}块', text)   # 四毛钱、四毛五
    text = re.sub(r'(\d+(?:\.\d+)?)\s*k(?![a-z\d])', lambda m: canon(f'{float(m[1]) * 1000:.4f}'), text)   # 8.5k
    text = re.sub(r'(?<![\d.])(\d{3,})\s*(?:cm|厘米|公分)', lambda m: canon(f'{int(m[1]) / 100:.4f}') + '米', text)   # 240cm
    text = re.sub(r'(?<![\d.])([1-9])([1-9])\s*折(?!扣)', r'\1.\2折', text)   # 八五折
    text = re.sub(r'百分之\s*(\d+(?:\.\d+)?)', r'\1%', text)
    text = re.sub(r'(?<![\d.])(\d)\s*成\s*(\d)?(?![\d功本立为了员年绩果交])', lambda m: f'{m[1]}{m[2] or 0}%', text)   # 三成五是 35%
    text = re.sub(r'(?<![\d.])(\d+)(公斤|斤|米|公里)(\d|(?<=米)\d\d)(?!\d|\s*[' + EACH + r'厘毫])', r'\1.\3\2', text)   # 一米八、两公斤六
    text = re.sub(r'(?<!\d)(\d{1,2})\s*[:：]\s*(\d{2})(?!\d)', lambda m: f'{int(m[1])}点' + (f'{int(m[2])}分' if int(m[2]) else ''), text)   # 20:00
    text = re.sub(r'(?<![\d.])(1[3-9]|2[0-3])\s*点', lambda m: f'{int(m[1]) - 12}点', text)
    text = re.sub(r'(?<=\d)点半', '点30分', re.sub(r'(?<=\d点)(\d{2})(?![\d分%])', r'\1分', text))
    text = HALF.sub(r'\1.5\2', text)
    text = re.sub(r'(?<=\d)\s*个(?=小时|钟头)', '', re.sub(r'(月\s*\d{1,2})\s*号', r'\1日', text))
    return re.sub('(.)', lambda m: held[ord(m[1]) - 0xe100], text)


def canon(n):
    return n.rstrip('0').rstrip('.') if '.' in n else n.lstrip('0') or '0'


def numbers(text):
    return {canon(n) for n in re.findall(r'\d+(?:\.\d+)?', text)}


def shown(n):
    """写给人看：120000 写成 12 万。"""
    if n.startswith('-'):
        return '-' + shown(n[1:])
    if n.isdigit() and int(n) >= 100000000 and not int(n) % 1000000:
        return f'{int(n) / 100000000:g} 亿'
    return f'{int(n) / 10000:g} 万' if n.isdigit() and int(n) >= 10000 and not int(n) % 100 else n


def worked_out(n, told):
    """这个数是讲到的两个数加出来、减出来的：原价 399、现价 199，立省 200。"""
    values = [float(x) for x in told]
    return any(abs(abs(x - y) - float(n)) < 1e-6 or abs(x + y - float(n)) < 1e-6 for x in values for y in values if x != y)


def with_unit(said, unit):
    """讲到的数里，后面跟着这个单位的。"""
    return list(dict.fromkeys(canon(x) for x in re.findall(r'(?<![\d.])(\d+(?:\.\d+)?)' + re.escape(unit), said))) if unit else []


def reachable(n, told):
    """讲到了这个数，或者是讲到的两个数算出来的。"""
    return n in told or worked_out(n, [x for x in told if len(x) > 1])


def same(line, said):
    """这一行的数字那几秒都讲到了没有（line、said 都先过 plain、只留字）。两位以上、带小数点或百分号的，讲到这个数就算；
    只有一位的，单位也要对得上：原价 8 元对得上「卖 8 块」，3 个学员对得上「3 个徒弟」。一行里没有像样的数字回 False。"""
    told, good = numbers(said), False
    for m in re.finditer(r'\d+(?:\.\d+)?', line):
        n, unit = canon(m[0]), line[m.end():m.end() + 1]
        if len(m[0]) > 1 or unit == '%':
            if not reachable(n, told):
                return False
            good = True
        elif n in with_unit(said, unit or '块') or not unit and n != '1' and n in told or unit in UNITS and worked_out(n, with_unit(said, unit)):
            good = good or n != '1' or unit in '块折倍'
        elif n != '1':   # 「一」到处都是，不拿它认数
            return False
    return good


def other_unit(n, unit, said):
    """这个数那几秒讲到了，可每一次后面跟的都是别的单位：讲「用了 100 天」，卡上写 100 块。没带单位的（卖两百）算讲到了。"""
    after = [said[m.end():m.end() + 1] for m in re.finditer(r'(?<![\d.])\d+(?:\.\d+)?', said) if canon(m[0]) == n]
    return bool(after) and all(x and x in UNITS and x != unit for x in after)


def clash(line, said):
    """这一行里的数字，那几秒讲了同一个单位的别的数、又没讲过这个数：[(卡上写的, 那几秒讲的)]。讲的是 8 块、5 块，卡上写 9 元；打 8 折写成 7 折。
    讲的是一段（两三天、八年多）、写的在这一段里的，不下结论。"""
    told, out = numbers(said), []
    for m in re.finditer(r'(\d+(?:\.\d+)?)([' + UNITS + '])', line):
        n, unit = canon(m[1]), m[2]
        others = with_unit(said, unit)
        if n in told and not other_unit(n, unit, said) or n == '1' and unit not in '块折倍%' or worked_out(n, others) or re.search('[一二两三四五六七八九几]' + unit, said):
            continue
        spans = re.findall(r'(\d+(?:\.\d+)?)至(\d+(?:\.\d+)?)' + unit, said) + [(x, float(x) + 1) for x in re.findall(r'(?<![\d.])(\d+)个?' + unit + '[半多几]', said)]
        spans += [(x, float(x) * 1.5 + 1) for x in re.findall(r'(\d+)[多来几]个?' + unit, said)]   # 两百多块、十来天
        if any(float(a) <= float(n) <= float(b) for a, b in spans):
            continue
        if others:
            out.append((shown(n) + unit, '、'.join(shown(x) + unit for x in others[:4])))
    return out


def odd(line, said):
    """这一行里两位以上、带百分号的数字，那几秒没讲到、而那几秒讲了别的数字：[数字]。"""
    told = numbers(said)
    if not any(len(n) > 1 for n in told):
        return []
    return [shown(canon(m[1])) for m in re.finditer(r'(\d+(?:\.\d+)?)(%?)', line) if (len(m[1]) > 1 or m[2]) and not reachable(canon(m[1]), told)]


# ---- 数字卡、柱状图上的数，和那几秒讲的比 ----

KINDS = [(re.compile(x), k) for x, k in (   # 数后面跟的是什么单位；写在前面的先认
    ('%', '%'), ('块', '块'), ('折', '折'), ('倍', '倍'), ('度', '度'), ('岁', '岁'), ('个?月', '月'), ('年', '年'), ('个?(?:周|星期|礼拜)', '周'), ('个?(?:小时|钟头)', '时'),
    ('分钟|分(?!之)|min', '分'), ('秒', '秒'), ('[天日]', '天'), ('点', '点'), ('公斤|千克|kg', '公斤'), ('斤', '斤'), ('克|g(?![a-z])', '克'), ('公里|千米|km', '公里'), ('厘米|公分|cm', '厘米'), ('毫米|mm', '毫米'),
    ('平', '平'), ('米', '米'), ('毫升|ml', '毫升'), ('升', '升'), ('[次遍回]', '次'), ('[集期章节课页层楼级号届版步]', '第'), ('个?[人位名口]', '人'), ('[件只条张份台盒瓶袋箱单套本款户家辆部支杯双场项种句字]', '件'), ('个', '个'))]
WHEN = {'年', '年份', '月', '周', '天', '时', '分', '秒', '点', '第', '岁', '%', '折', '倍', '度'}   # 时间、编号、比例：没写单位的数不跟它们比
ROUGH = re.compile('(?:将近|接近|差不多|大概|大约|约|快|近|超过|不到|左右|上下)$')
SIZES = {k: (what, size) for what, units in (('时间', {'秒': 1, '分': 60, '时': 3600, '天': 86400, '周': 604800, '月': 2592000, '年': 31536000}),   # 同一样东西的几种写法，折成最小的那个比
                                             ('重量', {'克': 1, '斤': 500, '公斤': 1000}), ('长短', {'毫米': 1, '厘米': 10, '米': 1000, '公里': 1000000}),
                                             ('多少水', {'毫升': 1, '升': 1000})) for k, size in units.items()}
HALVES = [(re.compile(x), y) for x, y in (   # plain 之后还剩的「半」和「过千万」。只在卡和话比数的时候换，别处照旧
    (r'(?<![\d.])(\d+)个半(小时|钟头|月|星期|礼拜)', r'\1.5\2'), (r'(?<![\d上下前后])半年(?!级)', '6个月'), (r'(?<!\d)半个月', '15天'), (r'(?<!\d)半个?(?:小时|钟头)', '30分钟'),
    (r'(?<!\d)半分钟', '30秒'), (r'(?<!\d)半(?=[天秒斤]|公斤)', '0.5'), (r'(?<!\d)(?:半价|对折)', '5折'))]
PAST = re.compile(r'(?<=[过破上近])(千亿|百亿|十亿|千万|百万|十万|亿|万|千|百)(?![\d山])')
SPELT = {'百': 100, '千': 1000, '万': 10000, '十万': 100000, '百万': 1000000, '千万': 10000000, '亿': 100000000, '十亿': 1000000000, '百亿': 10000000000, '千亿': 100000000000}


MINUS = re.compile(r'(?:(?<![\w.%])[-－−]|(?<![正胜])负|[零0]下)\s*$')   # 数前面的负号：-100、负 100、零下 15。3-5 天、A-100 里的不是
LOSS = re.compile('[亏赔欠跌降减少低缩掉退负]')   # 名字里说了是往下的：亏损 100 和讲的负一百是一回事
RISE = re.compile(r'(?:(?<=至少)|(?<![没不少未难别负输]))(?:赚|挣|涨|增|盈|赢|多了)(?:了|到|出|利|余|加|长|幅|收|钱|是|为|有|整整|足足|大概|大约|差不多|将近|超过|快|近|约|\s)*$')   # 数前面明说是往上的
RANGE = re.compile(r'(\d+(?:\.\d+)?)\s*([^\d\s]{0,3}?)\s*(?:至|到|~|～|—|-)\s*(负|[零0]下)?\s*(\d+(?:\.\d+)?)')   # 3 至 5 天、3 天到 5 天


def talked(text):
    """卡上的数和那几秒讲的比以前：plain 以外，再把一个半小时、半年、半价、过千万也换成数。"""
    text = plain(text)
    for x, y in HALVES:
        text = x.sub(y, text)
    return PAST.sub(lambda m: str(SPELT[m[1]]), text)


def unit_of(after):
    """数后面写着的单位，原样：小时、分钟、个月。认不出的不写。"""
    return next((m[0] for x, _ in KINDS if (m := x.match(after))), '')


def as_much(n, k, m, u):
    """单位写法不同，说的是不是一样多：1.5 小时和 90 分钟、一斤和 500 克、半年和 180 天。"""
    a, b = SIZES.get(k), SIZES.get(u)
    return bool(a and b) and a[0] == b[0] and k != u and abs(float(n) * a[1] - float(m) * b[1]) <= float(n) * a[1] * (0.03 if {k, u} & {'月', '年'} else 1e-6)


def kind(after):
    return next((k for x, k in KINDS if x.match(after)), '')


def counted(text):
    """话里的每个数：[(数, 单位, 从第几个字起, 到第几个字, 是不是约数)]。text 先过 plain。"""
    out = []
    for m in re.finditer(r'(?<![\d.])\d+(?:\.\d+)?', text):
        n, unit = canon(m[0]), kind(text[m.end():m.end() + 3])
        unit = '第' if text[:m.start()].endswith('第') else '年份' if unit == '年' and len(n) == 4 and n[:2] in ('19', '20') else unit
        n = f'-{n}' if n != '0' and MINUS.search(text[:m.start()]) else n
        out.append((n, unit, m.start(), m.end(), bool(ROUGH.search(text[:m.start()]) or re.match(r'\D{0,2}(?:左右|上下|多|几|来)', text[m.end():m.end() + 4]))))
    return out


def alike(a, b):
    """这两样单位的数能不能放在一起比。"""
    return a == b or {a, b} <= {'个', '件', ''} or {a, b} <= {'个', '人', ''} or '' in (a, b) and not {a, b} & WHEN


def reckoned(n, unit, values, others=()):
    """讲到的几个数算得出这个数：同一种单位的（values）两个数加减、几个数加起来；百分数和倍数还可以是别的数（others）两个比出来的（两百涨到两百五，涨 25%），不拿别的数的差来凑。正负号不看。"""
    n, values = n.lstrip('-'), [v.lstrip('-') for v in values]
    x, given = float(n), [float(v) for v in dict.fromkeys(values)]
    if worked_out(n, values) or len(given) > 2 and abs(sum(given) - x) < 1e-6:
        return True
    given = [abs(float(v)) for v in dict.fromkeys(others)]
    pairs = [(a, b) for a in given for b in given if a != b and a]
    if unit == '%':
        return any(abs(r - x) <= max(1, x * 0.02) for a, b in pairs for r in (abs(b - a) / a * 100, b / a * 100))
    return unit == '倍' and any(abs(b / a - x) <= max(0.1, x * 0.05) or abs((b - a) / a - x) <= max(0.1, x * 0.05) for a, b in pairs)


def ranges(text):
    """话里的一段一段：[(从几, 到几, 单位, 是不是「从几到几」)]。中间只能夹单位，「120 做到 310」不是一段；「从 120 到 310」分不清是一段还是变了。"""
    for m in RANGE.finditer(text):
        if m[2] and unit_of(m[2]) != m[2]:
            continue
        a, b, first, unit = float(m[1]), float(m[4]), kind(m[2]), kind(text[m.end():m.end() + 3]) or kind(m[2])
        x, y = SIZES.get(first), SIZES.get(unit)
        if x and y and x[0] == y[0]:   # 30 分钟到 1 小时
            a *= x[1] / y[1]
        down, before = bool(MINUS.search(text[:m.start()])), text[max(0, m.start() - 5):m.start()]
        if down or m[3]:   # 零下三到五度，两头都是零下；零下五度到五度，只有前一头是
            a, b = sorted((-a if down else a, -b if m[3] or down and not m[2] else b))
        yield a, b, unit, bool(re.search(r'[从由]\D*$', before))


def within(n, k, a, b, u):
    """这个数在不在这一段里：单位能放在一起比的才算；4 天在 72 至 120 小时里，先折成一样的。"""
    x, y = SIZES.get(k), SIZES.get(u)
    return alike(k, u) and a <= float(n) <= b or bool(x and y) and x[0] == y[0] and a * y[1] <= float(n) * x[1] <= b * y[1]


def off_talk(cards, near, wide=''):
    """卡上的数 [(数, 单位, 名字)] 和那几秒讲的比：(对不上的 [(卡上写的, 那几秒讲的几个)], 没讲到的 [卡上写的])。
    near 是卡在画面上那几秒讲的，wide 还带上刚讲完的几秒：讲过这个数就算对上。讲的是一段（两三百）、约数、两个数加减得出来的，都不算错。
    对不上：那几秒讲了能比的别的数，偏偏没讲这个。没讲到能比的数的，不下结论。柱子的名字讲到了，就跟紧接着名字的那个数比。"""
    near, wide = talked(near), talked(wide or near)
    heard, all_ = counted(near), counted(wide)
    for x in re.finditer(r'(\d+)(?:分钟?(\d+)秒|小时(\d+)分)', wide):   # 六分四十八秒、一小时二十分：合起来是多少
        all_.append((str(int(x[1]) * 60 + int(x[2] or x[3])), '秒' if x[2] else '分', x.start(), x.end(), False))
    mine = []
    for value, unit, name in cards:
        text = talked(f'{value}{unit}')
        n, k, *_ = (counted(text) or [(canon(str(value)), '')])[0]
        mine.append((n, k, f'{value}{unit}', re.sub(r'\W', '', plain(name or '')), str(name or '').strip()))

    def said(n, k, label):
        """讲过这个数没有。卡上是负的，话里明说往上（赚了、涨了）才不算；瘦了八斤、便宜三成这些往下的说法列不完，不当成写错。
        卡上没写负号，话里明说是负的，不算，除非名字里说了是往下的。"""
        for x, u, at, *_ in all_:
            p, q = n.lstrip('-'), x.lstrip('-')
            if (p == q and (alike(k, u) or not k or not u) or as_much(p, k, q, u)) and (
                    (n == p) == (x == q) or (LOSS.search(label) if n == p else not RISE.search(wide[max(0, at - 12):at]))):
                return True
        return False
    shown_ = lambda h: shown(h[0]) + unit_of(near[h[3]:])   # noqa: E731

    def after(name, room=14):
        """讲完这根柱子的名字，接着讲的那几个数；讲到别的柱子为止。名字没讲到回 None。"""
        at = near.find(name) if name else -1
        if at < 0:
            return None
        ends = [near.find(x[3], at + len(name)) for x in mine if x[3] and x[3] != name]
        stop = min([e for e in ends if e >= 0] + [at + len(name) + room])
        return [h for h in heard if at + len(name) <= h[2] < stop and h[1] not in ('第', '点', '年份')]
    wrong, unsaid = [], []
    follow = [after(x[3]) for x in mine]
    if len(mine) > 1 and all(follow) and {h[0][0] for h in follow} == {x[0] for x in mine}:   # 每根柱子的名字后面都讲了数，数也都是那几个：看有没有张冠李戴
        return [(f'{x[4]} {x[2]}', [shown_(h[0])]) for x, h in zip(mine, follow) if x[0] not in [y[0] for y in after(x[3], 40)]], []   # 甲店去年两百万，今年三百万：名字后面几个数里有就算对
    for n, k, card, name, _ in mine:
        if said(n, k, name + card):
            continue
        same_kind = [x for x, u, *_ in all_ if alike(k, u) and (len(x.lstrip('-')) > 1 or u == k)]
        about = [sorted((float(x) * 0.9, float(x) * (1.5 if len(x.lstrip('-')) > 1 else 2))) for x, u, _, _, rough in all_ if rough and alike(k, u)]
        spans, ratio = list(ranges(wide)), k in ('%', '倍')
        if (reckoned(n, k, () if ratio else same_kind, [x for x, u, *_ in all_ if u not in WHEN] if ratio else ())
                or any(within(n, k, a, b, u) for a, b, u, moved in spans if not moved) or any(a <= float(n) <= b for a, b in about)):
            continue
        if ratio and reckoned(n, k, same_kind) or any(within(n, k, a, b, u) for a, b, u, moved in spans if moved):
            unsaid.append(card)   # 三成和八成差出来的五成、从 120 到 310 中间的 300：说不准，不退，说一句没核对
            continue
        count = [float(x) for x, u, *_ in all_ if u != k and 2 <= float(x) <= 100]
        pairs = [(float(x), y) for x, u, *_ in all_ if k and u == k for y in count]
        if (n == '50' and k == '%' and re.search(r'(?<![\d.])1半(?![年天月小])', wide)   # 一半的人
                or re.search('[每各均]', wide) and any(abs(x * y - float(n)) < 1e-6 for x, y in pairs)   # 每个人省两百，一家三口：六百
                or re.search('[每各均/]|^1\\D', name + card) and any(abs(x / y - float(n)) < 1e-6 for x, y in pairs)):   # 两百块两斤，卡上写一斤一百
            unsaid.append(card)   # 算得出来，可是没讲过这个数：不退，说一句没核对
            continue
        one = after(name)
        if one is not None:
            found = [h for h in one[:1] if alike(k, h[1])]   # 保修半年，三万多用户：后面那个数是另一样东西，不拿来比
        else:
            found = [h for h in heard if h[0] != '1' and alike(k, h[1]) and not any(h[0] == x[0] for x in mine) and h[1] not in ('第', '点')
                     and (k and k == h[1] and k not in ('个', '件', '人') or len(h[0].lstrip('-')) > 1 and len(n.lstrip('-')) > 1 and 1 / 20 <= abs(float(h[0])) / max(abs(float(n)), 1e-9) <= 20)]
        if found and found[0][0] != n:
            wrong.append((card, list(dict.fromkeys(shown_(h) for h in found))[:4]))
        else:
            unsaid.append(card)
    return wrong, unsaid
