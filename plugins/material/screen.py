"""屏上文字对出处。只判有共同谓语或数量对象的限定词变化，找不到证据不能算通过。"""
import re
import unicodedata
from decimal import Decimal


# 型号里的短横不是负号：GPT-4 就是 GPT4，歼-20 就是歼20。后面带百分号、钱、度数这类单位的仍是负数。
# 汉字后面只认这些常见型号的叫法，「利润-5」这种说不准的照旧当负数。
MODEL = re.compile(r'(?:(?<=[a-z])|(?<=[歼轰运直苏米图])|(?<=东风)|(?<=巨浪)|(?<=红旗)|(?<=长征)|(?<=嫦娥)|(?<=神舟)|(?<=天宫)|(?<=天问))'
                   r'-(?=\d)(?!\d+(?:\.\d+)?(?:%|°|度|元|美元|块|万|亿|千|百|倍|个百分点|个点))')


def clean(s):
    s = unicodedata.normalize('NFKC', s).lower()
    for sign, word in (('≠', '不等于'), ('>=', '至少'), ('<=', '最多'), ('≥', '至少'), ('≤', '最多'),
                       ('=', '等于'), ('>', '超过'), ('<', '少于')):
        s = s.replace(sign, word)
    s = MODEL.sub('', s.replace('−', '-'))
    s = re.sub(r'([+-])\s*[$¥£€]?\s*(?=\d)', r'\1', s)
    s = re.sub(r'(?<=\d)-(?=\d)', '', s)
    s = re.sub(r'[+-](?!\d)', '', s)
    return re.sub(r'[^\w%+.\-]|(?<!\d)\.|\.(?!\d)', '', s)


# 先认完整短语。「不一定」里的「不」不能单拿出来判断。
GROUPS = (
    ('不一定', '未必', '不见得', '不必然'), ('一定', '必定', '必然', '肯定', '绝对'),
    ('可能', '也许', '或许', '有可能', '或许是', '也许是', '可能是'), ('不可能', '绝不可能'), ('几乎', '差不多'),
    ('通常', '往往', '一般会'), ('有时', '有时候'), ('总是', '始终'), ('全部', '所有'),
    ('部分', '有些', '一部分'), ('仅', '仅仅', '只', '才'), ('并非', '不是', '并不是'),
    ('不', '并不', '绝不'), ('没有', '没', '并没有'), ('尚未', '还没', '还没有', '未'),
    ('最好', '建议', '不妨'), ('不能', '不可以'), ('禁止', '不得'), ('必须', '务必'),
)
MOD = {v: group[0] for group in GROUPS for v in group}
QUAL = re.compile('|'.join(sorted(MOD, key=len, reverse=True)))
BOUND = {'近': '<~', '将近': '<~', '接近': '<~', '不到': '<', '不足': '<', '少于': '<',
         '上': '>=', '至少': '>=', '不低于': '>=', '超过': '>', '多于': '>', '高于': '>',
         '最多': '<=', '至多': '<=', '不超过': '<=', '约': '~', '差不多': '~', '大约': '~', '约有': '~',
         '左右': '~', '以上': '>=', '以下': '<=', '多': '>', '余': '>'}
NUMBER = re.compile(
    r'(?P<pre>差不多|不超过|不低于|将近|接近|不到|不足|少于|至少|超过|多于|高于|最多|至多|大约|约有|近|约|上(?=[百千万亿]))?'
    r'(?P<num>[+-]?\d{1,16}(?:\.\d{1,8})?[百千万亿]?|[零〇一二两三四五六七八九十百千万亿]{1,16})'
    r'(?P<post>多|余)?(?P<unit>小时|分钟|公里|千米|公斤|个人|[发人只件个台位名家次天年月日秒岁元米吨倍份张条座套辆本%]|(?<=[百千万亿])(?=$|以上|以下|左右))'
    r'(?P<tail>左右|以上|以下)?')
DIGITS = {c: i for i, c in enumerate('零一二三四五六七八九')}
HANZI_NUMBER = tuple('零〇一二两三四五六七八九十百千万亿半')
NOT_NUMBER = ('千万', '万一', '唯一', '统一', '一一')   # 「千万只能」「万一只有」：不是数，「只」是「只有」
ONLY_NEXT = tuple('能有是看要好会')   # 「只能、只有、只是」：后面跟这些的「只」是「只有」
NEGATIVE = frozenset(('不一定', '不可能', '并非', '不', '没有', '尚未', '不能', '禁止'))   # 说「不」的限定词（各组的头一个）
DIGITS.update({'两': 2, '〇': 0})
SCALE = dict(十=10, 百=100, 千=1000, 万=10000, 亿=100000000)


def value(s):
    if s[0].isdigit() or s[0] in '+-':
        return Decimal(s[:-1]) * SCALE[s[-1]] if s[-1] in SCALE else Decimal(s)
    total = group = digit = 0
    for char in s:
        if char in DIGITS:
            digit = digit * 10 + DIGITS[char]
        elif SCALE[char] < 10000:
            group += (digit or 1) * SCALE[char]
            digit = 0
        else:
            total += (group + digit or 1) * SCALE[char]
            group = digit = 0
    return total + group + digit


def quantities(text):
    for m in NUMBER.finditer(text):
        num, unit = m['num'], m['unit']
        if len(num) > 20 or (num in ('一', '两') and not m['pre'] and unit in ('个', '个人', '位')):
            continue
        key = BOUND.get(m['pre'] or m['post'] or m['tail'], '=')
        yield m, (value(num), unit, key)


def modifiers(text):
    for m in QUAL.finditer(text):
        if m[0] == '才' and not NUMBER.search(text[m.end():m.end()+12]):
            continue
        if m[0] == '差不多' and NUMBER.match(text, m.start()):
            continue
        if m[0] == '只' and measure(text, m.start()):   # 「六十只旧怀表」的「只」是量词，不是「只有」
            continue
        if m[0] in ('只', '不', '未') and (text[m.start()-1:m.start()].isdigit()
                or text[m.start():].startswith(('不过', '不同', '不论', '不管', '未来', '能力', '能源', '只是'))):
            continue
        yield m


def measure(text, at):
    """Whether the 只 at `at` counts things (六十只怀表, 两只手): right after a numeral, not before 能、有、是 (只能 is only), not in 千万、万一."""
    before = text[max(0, at - 2):at]
    return (at > 0 and (text[at - 1].isdigit() or text[at - 1] in HANZI_NUMBER) and not before.endswith(NOT_NUMBER)
            and not text[at + 1:at + 2].startswith(ONLY_NEXT))


class Found(tuple):
    """A verdict as (status, where, source words), with the two qualifiers that clashed when there was a change (source side, shown side)."""
    pair = ('', '')


def flipped(verdict):
    """Whether a qualifier change turns no into yes or yes into no (不可能 to 一定, 没有 to nothing), not only how sure or how much."""
    src, shown = getattr(verdict, 'pair', ('', ''))
    return (MOD.get(src, src) in NEGATIVE) != (MOD.get(shown, shown) in NEGATIVE)


def common(a, b):
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return i
    return min(len(a), len(b))


def context(text, start, end):
    return text[max(0, start-14):end+18]


def compare(line, sources):
    """sources 为 (位置，已清理的原句)。返回核对状态、出处和原句。多种读法有歧义时不判错。"""
    text = clean(line)
    if not text:
        return '未核', '', ''
    exact = None
    for label, src in sources:
        pos = src.find(text)
        if pos >= 0:
            # 「等于画得好」也在「不一定等于画得好」里。不能凭后半截判核过。
            if (not src[:pos].endswith((*MOD, *BOUND)) and
                    not any(n.start() < pos < n.end() or n.start() < pos+len(text) < n.end()
                            for n, _ in quantities(src))):
                exact = ('原文', label, context(src, pos, pos+len(text)))
                break
    if exact:
        return exact
    verified = insufficient = unsure = None
    for m, q in quantities(text):
        matches = {}
        weak = None
        meanings = set()
        for label, src in sources:
            for n, original in quantities(src):
                if original[1] != q[1] and original[1] and q[1]:
                    continue
                if original[0] == q[0]:
                    meanings.add(original[2])
                right = common(text[m.end():], src[n.end():])
                left = common(text[:m.start()][::-1], src[:n.start()][::-1])
                # 单位相同只能定位候选。至少一边有相同的对象或动作，另一边不能有明显冲突。
                if q == original:
                    prefix, before = text[:m.start()], src[:n.start()]
                    suffix, after = text[m.end():], src[n.end():]
                    # 两边都多出不同的主语时，仅共同谓语仍不足以确认是同一件事。
                    left_diff = left < min(len(prefix), len(before))
                    right_diff = right < min(len(suffix), len(after))
                    if max(left, right) < 2 or (left_diff and right < 2) or (right_diff and left < 2):
                        weak = label, context(src, n.start(), n.end())
                        continue
                # 限定词相反时仍检查独特量词，普通的「个、次」本身不是对象。
                if max(left, right) < 2 and (q[0] != original[0] or
                        q[1] in ('个', '次', '年', '月', '日', '人', '只') and q[2] == original[2] == '='):
                    continue
                matches.setdefault((original[0], q[1], original[2]), (label, context(src, n.start(), n.end())))
        if q in matches:
            verified = ('数量相符', *matches[q])
        elif weak:
            insufficient = ('未核', *weak)
        elif len(matches) == 1 and len(meanings) <= 1:
            return '数量改变', *next(iter(matches.values()))
    # 以原稿和屏上两边的限定词为起点。省略主语可以，改变同一谓语前的限定词不行。
    for reverse in (False, True):
        conflicts = {}
        agreements = {}
        for label, src in sources:
            ref, other = (text, src) if reverse else (src, text)
            for m in modifiers(ref):
                following = ref[m.end():m.end()+16]
                if len(following) < 2:
                    continue
                before = ref[:m.start()].rstrip('呢啊呀嘛')
                # “听起来可能合理”缩作“听起来合理”仍由前面的主观判断限定。
                if m[0] in ('也许', '可能', '或许') and before.endswith(('听起来', '看起来', '似乎', '好像', '感觉')):
                    continue
                key = following[:2]
                pos = other.find(key)
                while pos >= 0:
                    head = other[max(0, pos-6):pos+12]
                    qualifier = next((x for x in modifiers(head) if x.end() == min(pos, 6)), None)
                    token = qualifier[0] if qualifier else ''
                    start = pos-len(token)
                    prev = other[:start].rstrip('呢啊呀嘛')
                    right = common(following, other[pos:pos+16])
                    left = common(before[-10:][::-1], prev[-10:][::-1])
                    # 转写从谓语才开始，不能断言上一段没有限定词。两边主语不同也不猜。
                    anchored = left >= 2 or (right >= 4 and (not before or (not prev and not reverse)))
                    if anchored and right >= 2:
                        evidence = context(src, start, pos+right) if reverse else context(src, m.start(), m.end()+right)
                        if MOD.get(token) == MOD[m[0]]:
                            agreements.setdefault(key, (label, evidence))
                        elif not (reverse and token):
                            conflicts.setdefault(key, (label, evidence, (token, m[0]) if reverse else (m[0], token)))
                    pos = other.find(key, pos+1)
        for key, (label, evidence, pair) in conflicts.items():
            if key not in agreements:
                if not reverse and bare_elsewhere(key, text, sources):
                    # 另一句原稿里同样的话前面没有这个限定词，这条字幕可能配的是那一句（比如字幕配到了后文带「不是」的那句）。
                    # 拿不准配哪句，不判限定改变
                    unsure = ('未核', label, evidence)
                    continue
                found = Found(('限定改变', label, evidence))
                found.pair = pair
                return found
        if agreements:
            verified = ('限定相符', *next(iter(agreements.values())))
    return unsure or insufficient or verified or ('未核', '', '')


def bare_elsewhere(key, text, sources):
    """Whether some source has the words of the shown text at `key` with no qualifier right before them: then which sentence the text
    goes with is not settled, and a qualifier one source has before them is no plain change."""
    start = text.find(key)
    for _, src in sources:
        pos = src.find(key)
        while pos >= 0:
            head = src[max(0, pos - 6):pos]
            if not any(x.end() == len(head) for x in modifiers(head)) and common(text[start:], src[pos:]) >= 4:
                return True
            pos = src.find(key, pos + 1)
    return False
