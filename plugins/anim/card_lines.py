"""卡上一行字和那几秒讲的话对不对得上；哪几行是用户自己要写的。只比字，不碰文件，says.py 用它。

拿不准的放行。只有两种说得准：那几秒没讲到（别的时候讲的，或者哪儿都没讲过）；原话里的「不」「没」抄丢了，意思反了。
缩短了的、个别字不同的、换了语序的、数字单位英文换了写法的、前面加了「第一步」「优点：」的，都不拦。"""
import re

from . import figures

STOPS = r'(?:[，,、；;：:。.！!？?…]|(?<=[^\x00-\x7f])\s|\s(?=[^\x00-\x7f]))+'   # 英文词中间的空格不断开
CLOSE = 0.6     # 一行里有这么多成的字依次出现在那几秒的话里，就当是缩短了、改了个别字
WEAK = 1 / 3    # 不到 CLOSE、有这么多成的：换了说法，拿不准
COMMON = set('的了是就在也都很一1个我你他她它这那有和跟把被给让要会能可以吗呢啊吧着过到上下来去说')   # 哪句话里都有的字，不拿来认是不是在讲这件事
PLAIN = {'the', 'and', 'you', 'your', 'this', 'that', 'for', 'with', 'are', 'can', 'not', 'have', 'has', 'was', 'its', 'but', 'they', 'will'}
LABEL = re.compile(r'^\s*(?:第\s*[\d一二三四五六七八九十]+\s*[步条点招个件种式]?|步骤\s*[\d一二三四五六七八九十]+|[\d一二三四五六七八九十]{1,2}\s*[.、)）]|[（(]\s*[\d一二三四五六七八九十]+\s*[)）]|[①-⑳]|[^\s：:，,。]{1,6}(?=[：:]))\s*[：:、.，,]?\s*(?=\S)')   # 行首的「第一步」「1.」「优点：」
CROSS = re.compile(r'^\s*(?:[❌✖✗✘✕×🚫⛔⚠]|误区|误解|错误|谣言|假象|千万别|别|不要|禁止|避免)')   # 行首写着是别这样做的、说的不对的
WARN = re.compile('(?<![特区级性分个类差辨鉴识告])别(?![人的])|不[要能可该许准]|不建议|不推荐|勿|禁|忌|坑|雷|误区|误解|谣言|错误|犯错|出错|注意|千万|小心|当心|警惕|危险|坏习惯|伤|慎|避')   # 标题写着是别这样做的
NEG = re.compile(r'(?:不(?:要|能|用|会|可以|可|该|应该|许|是|再|想|必|让|给|建议|推荐|需要|适合|值得|准|允许|敢|太|怎么|一定要?|那么)?|没(?:有|必要)?|别(?:再|去)?|未|无需?|勿|甭|禁止|严禁)(?:去|再|把|用)?$')
NOT_BIE = '特区级性分个类差辨鉴识告派道'   # 特别、区别、级别、性别……里的「别」
TWICE = re.compile(r'(?:不得|不能|不会|不可|不是|没有|没|无)$')   # 不得不、不能不：两个否定是肯定
WRITE = re.compile('写|字|标题|金句|要点|卡|文案|标语|口号|叫|改|换|放')
REFUSED = re.compile(r'(?:不要|别|不用|不想|不许|不能|去掉|删掉|去除|拿掉)(?:再|在|把)?(?:写|放|出现|上|用|提|有|叫)?(?:上|到|着)?$')
PLEASED = re.compile('没有?(?:什么|啥)?(?:问题|意见|毛病)|没问题|没毛病|没意见|没啥问题|没什么问题|不错|不赖|不用改|不用动|不改|别改|不变|没事')
YES = re.compile(r'^\W*(?:好|行|可以|可|ok|okay|嗯|对|是|要|同意|就这|就用|就写|用|写|yes)', re.I)
NO = re.compile('不行|不要|不好|不对|不可|不写|不用|用不着|不是|别写|别用|别放|算了|重写|重新|改成|改为|换成|换一|换个|换掉|删掉|去掉|拿掉')


def bare(text):
    """只留字：标点、空格、大小写不算，数字写成一样的（figures.plain）。"""
    text = re.sub(r'(?<=\d)[^\w%.]+(?=\d)', '至', figures.plain(text))   # 2000~3000、300-400：不并成一个数
    return re.sub(r'(?<!\d)\.|\.(?!\d)|[^\w%.]|_', '', text)


def clauses_of(texts):
    """几句话拆成只留字的小句，整句也留一份。"""
    return [c for x in texts for c in [*map(bare, re.split(STOPS, x)), bare(x)] if c]


def common(piece, text):
    """piece 里依次出现在 text 里的那几个字（最长的一种）。"""
    row = [''] * (len(text) + 1)
    for c in piece:
        was = row[:]
        for k, d in enumerate(text):
            row[k + 1] = was[k] + c if c == d else max(was[k + 1], row[k], key=len)
    return row[-1]


def forms(line):
    """这一行去掉行首的「第一步」「1.」「优点：」以后的样子，连原样一起。"""
    out, rest = [bare(line)], str(line)
    while (m := LABEL.match(rest)) and bare(rest[m.end():]):
        rest = rest[m.end():]
        out.append(bare(rest))
    return [x for x in dict.fromkeys(out) if x]


def denied(before, after, whole):
    """after 前面紧挨着的「不」「没」「别」是不是真的在否定它。特别、好不好、有没有、能不能、不得不、反问，都不是。"""
    m = NEG.search(before)
    if not m or whole[-1:] in ('吗', '么'):
        return False
    head, token = before[:m.start()], m[0]
    follows = (token + after)[1:2]
    if token[0] == '别' and head[-1:] and head[-1] in NOT_BIE or head[-1:] and head[-1] == follows or token[0] == '不' and TWICE.search(head):
        return False
    return not (token[0] == '没' and after[:2] in ('这么', '这样', '那么') and '过' in after)   # 从来没有这么便宜过


def dropped(word, clause):
    """整行和原话只差中间一个「不」「没」：隐形眼镜不能过夜戴，写成隐形眼镜能过夜戴。"""
    if len(word) < 3:
        return False
    for m in re.finditer('没有|[不没别未勿甭]', clause):
        for end in {m.end(), m.start() + 1}:
            at = (clause[:m.start()] + clause[end:]).find(word)
            if 0 <= at < m.start() < at + len(word) and denied(clause[:end], clause[end:], clause):
                return True
    return False


def one(word, line, clauses):
    """去掉行首标号以后的一种写法和那几秒的话。"""
    hits = [(c[:i], c[i + len(word):], c) for c in clauses if (i := c.find(word)) >= 0]
    if hits:
        return '反了' if all(denied(before, word + after, c) for before, after, c in hits) else '一样'
    if any(dropped(word, c) for c in clauses):
        return '反了'
    said = ' '.join(dict.fromkeys(clauses))
    rest = re.sub(r'[a-z\d%.]+', '', word)   # 数字、单位、英文名换了写法的：只看剩下的字
    names, latin = [x for x in re.findall('[a-z]{3,}', str(line).lower()) if x not in PLAIN], len(re.findall('[a-z]', said))
    if figures.same(word, said):
        return '差不多'
    if rest != word and len(rest) < 2:
        if names and latin > 0.6 * len(said):   # 讲的就是英文：按词对
            on = sum(x in said for x in names) / len(names)
            return '差不多' if on >= 0.5 else '拿不准' if on else '没讲'
        return '差不多'
    on = common(rest, said)
    if len(on) >= CLOSE * len(rest):
        return '差不多'
    return '拿不准' if len(on) >= WEAK * len(rest) and len(set(on) - COMMON) >= min(2, len(rest) - 1) else '没讲'


def match(line, clauses, warn=False):
    """卡上这一行和那几秒的话：'一样'、'差不多'（缩短了、个别字不同、数字单位英文换了写法）、'拿不准'（换了说法，只对上一部分）、
    '反了'（「不」「没」抄丢了）、'没讲'。warn：这张卡列的就是别这样做的事，原话的「不要」写在标题上，不算抄丢。"""
    got = [one(w, line, clauses) for w in forms(line)]
    parts = [x for x in re.split(STOPS, str(line)) if bare(x)]
    if '一样' not in got and '反了' not in got and len(parts) > 1:   # 一行里几小句：有一小句占了大头、是那几秒讲的就放行
        each = [match(x, clauses, warn) for x in parts]
        got += ['一样'] if set(each) == {'一样'} else ['反了'] if '反了' in each else ['差不多'] if any(h == '一样' and (len(bare(x)) > 3 or 2 * len(bare(x)) >= len(bare(line))) for h, x in zip(each, parts)) else []
    if '反了' in got and '一样' not in got:
        return '差不多' if warn or CROSS.search(str(line)) else '反了'
    return next((x for x in ('一样', '差不多', '拿不准') if x in got), '没讲')


def clashing(line, clauses):
    """卡上的数字和那几秒讲的明摆着不一样：[(卡上写的, 那几秒讲的)]（figures.clash）。"""
    return figures.clash(bare(line), ' '.join(dict.fromkeys(clauses)))


def odd_figures(line, clauses):
    """这一行里两位以上、带百分号的数字，那几秒没讲到、而那几秒讲了别的数字：[数字]。只提一句，不拦。"""
    return figures.odd(bare(line), ' '.join(dict.fromkeys(clauses)))


def agreed(answer):
    """成员拿着字去问，用户这句答话算不算点头。「没问题」「不错」「不用改」是点头。"""
    text = PLEASED.sub('好', str(answer))
    if YES.search(text):
        return not NO.search(text)
    return not re.search('[不别没]', text) and not NO.search(text)


PICK = r'(?<![我们你先就，,。；;\s])还是|或者|或是|或选'   # 「我还是写……」不是叫人二选一
WHICH = r'哪(?:一)?(?:个|项|条|句|种|版|张|款)|[二两三四]选一'
NTH = re.compile(r'(?:我|就|还是|选|用|要|写|那)*(?:第?(?P<n>[一二三四五六七八九1-9])(?:个|项|条|句|种|版|张|款)?|(?P<first>前面?那?一?[个条句种版者]|上面那?一?[个条句种版])'
                 r'|(?P<last>最?后面?那?一?[个条句种版者]|下面那?一?[个条句种版]))(?:吧|就行|就好|好了|好|可以|了|的)*')


def pointed(answer, question):
    """用户答「第二个」「前面那个」时，回他指的那一项；指不清回空。没有这样答回 None。"""
    m = NTH.fullmatch(bare(re.split(r'[，,。；;！!？?\n]', str(answer).strip())[0]))
    if not m:
        return None
    listed = re.split(r'(?:^|\s|[：:])[1-9][.、](?!\d)', question)[1:]   # 1. 甲 2. 乙
    quoted = re.findall(r'[「“"《]([^」”"》]+)[」”"》]', question)
    options = next((x for x in (listed, quoted, [x for x in re.split(PICK + r'|[、/]', question) if bare(x)]) if len(x) > 1), [])
    at = 0 if m['first'] else len(options) - 1 if m['last'] else int(m['n']) - 1 if m['n'].isdigit() else '一二三四五六七八九'.find(m['n'])
    return options[at] if 0 <= at < len(options) else ''


def approved(answer, question):
    """用户这句答话点了头的那部分问句。叫人挑一个的，只答「好」不算挑了；说「都要」「都行」的，几样都算。"""
    question = str(question or '')
    if (one := pointed(answer, question)) is not None:
        return bare(one)
    if re.search(r'都(?:要|写|行|可以|好|放|加|上)|全都|一起', str(answer)):
        return bare(question)
    if re.search(WHICH, question):
        return ''
    return bare('。'.join(x for x in re.split(r'[。！!？?\n]', question) if not re.search(PICK, x)))


def wanted(line, asked):
    """这一行是不是用户自己要写上去的。asked 是 [(用户的话, 问用户的那句)]：话里叫写这几个字的算，拿这一行问过、用户点了头的也算。
    加了编号、单位的认得出。用户贴了整篇稿子的不算点名：前面不远处要有「写」「标题」「卡」这样的字，或者整句话本来就很短。"""
    looks = {x for w in forms(line) for x in (w, re.sub(r'(?<=\d)块$', '', w)) if len(x) > 1}
    for answer, question in asked:
        said, question = bare(answer), approved(answer, question)
        for x in looks:
            if x in question and agreed(answer):
                return True
            for m in re.finditer(re.escape(x), said):
                before, after = said[:m.start()], said[m.end():]
                if not REFUSED.search(before) and (len(said) <= 40 or WRITE.search(before[-120:] if len(x) > 2 else before[-40:]) or WRITE.search(after[:8])):
                    return True
    return False
