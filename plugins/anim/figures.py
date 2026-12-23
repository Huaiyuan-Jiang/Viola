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


def clash(line, said):
    """这一行里的数字，那几秒讲了同一个单位的别的数、又没讲过这个数：[(卡上写的, 那几秒讲的)]。讲的是 8 块、5 块，卡上写 9 元；打 8 折写成 7 折。
    讲的是一段（两三天、八年多）、写的在这一段里的，不下结论。"""
    told, out = numbers(said), []
    for m in re.finditer(r'(\d+(?:\.\d+)?)([' + UNITS + '])', line):
        n, unit = canon(m[1]), m[2]
        others = with_unit(said, unit)
        if n in told or n == '1' and unit not in '块折倍%' or worked_out(n, others) or re.search('[一二两三四五六七八九几]' + unit, said):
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
