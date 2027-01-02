"""内置浏览器：成员经这里操作软件窗口里的那个浏览器（用户在里面登录过的网站，这里直接接着用）。

动作只有固定几种（打开、看、点、填、传文件、按键、翻页、等字、截图、后退），没有跑脚本、读 Cookie、读存储的动作。
请求经本机命名管道交给窗口，带窗口给的钥匙签名；管道名和钥匙在 ctx['browser'] 里，成员自己的进程拿不到。
点到「公开发布」的按钮由窗口那边认、那边拦：用户没在卡上点「发出去」、也没在这次对话里明确说要发，就停在发布前。
成员带 --user-said 引用用户的原话时，这里拿 ctx['heard']() 核对，对得上才让窗口点。
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

USAGE = ('用法：browser open 网址 | look | click 编号 [--user-said "用户原话"] | type 编号 文字 | upload 编号 文件 | '
         'key Enter|Tab|Esc|Up|Down | scroll up|down | wait 文字 [秒] | shot | back | status')
WAIT_S = 100   # 窗口那边每个动作自己最多等 60 秒，这里多给一点；一次调用要在两分钟内返回

# 用户明确要发的词组。单字「发」不算：「发现标题有错字」「发给我看看」都不是要发布
SAY_SEND = ('发布', '发出去', '发上去', '直接发', '可以发', '发吧', '投稿')
# 名词/定语用法和非公开发布的「发」词组先占位去掉再认：「发布页」「投稿链接」「发布状态」「请直接发给我」「可以发现」都不是要发布
NOUN = re.compile(
    r'(?:发布|投稿)(?:页面|页|界面|按钮|时间|设置|会|前|后|的|区|栏|框|流程|规则|记录|状态|链接|地址|入口|管理|中心|列表|详情|日志|通知|说明|规范|指南|平台|账号|渠道|权限|计划|方式|草稿)'
    r'|发现(?!在)|发表|发给我|发我|发给|发来|发过来|发回'
)
# 分句分隔符：逐分句线性检查，避免正则在长文本上回溯
CLAUSES = re.compile(r'[！，？。、；,.!?;\r\n]+')
# 先去掉再查否定的肯定、免问与不用改短语，避免把正面表达误认成否定；
# 只去掉「发现」本身（不去「没发现」），「没事」后接先/前/后时不去掉，避免消掉真正的否定
NOT_NEG = re.compile(
    r'(?:不用|不必|无[需须])再?问(?:我)?|(?:不用|不必|无[需须]|不)再?(?:改|调|修|换|等)(?:了)?'
    r'|没(?:有)?问题|没(?:有)?毛病|没(?:有)?错|不错|没(?:有)?意见|没(?:有)?事(?![先前后])|没关系|发现(?!在)'
)
# 同分句内的否定词和发/投动作词（两样在同一分句同时出现即判否定，线性时间；英文边界用 ASCII 字母避免汉字被 \w 吃掉）
NEG_WORD = re.compile(
    r'不|没|未|无[需须意权]|甭|并非|绝非|切莫|莫要|免得|避免|防止|切忌|我自己|亲自'
    r'|(?i:(?<![A-Za-z])(?:don[\'’]?t|do\s+not|can[\'’]?t|cannot|won[\'’]?t|never|not|no)(?![A-Za-z]))'
)
SEND_CHAR = re.compile(r'(?<!头)发|投|(?i:(?<![A-Za-z])(?:publish|post)(?![A-Za-z]))')
PUB_TOPIC = re.compile(r'发布|投稿|发出去|发上去|直接发|可以发|不发|别发|不投|别投|(?i:(?<![A-Za-z])(?:publish|post)(?![A-Za-z]))')
# 用户回答「要发布吗」这类问题时，很短的肯定回答；YES_FOLLOW 仅用于识别用户对否定发布问句的确认答复（撤回旧授权，不放宽授权）
YES = re.compile(r'^(好|好的|好啊|可以|行|发|发吧|嗯|嗯嗯|是|是的|对|没问题|ok|OK|Ok|确定|发布|发出去)[。！!.~～\s]*$')
YES_FOLLOW = re.compile(r'^(?:好|好的|好啊|好吧|好呀|可以|可以的|行|行吧|行啊|嗯+|是|是的|对|对的|没错|没问题|ok|okay|yes|yeah|sure|嗯[，,\s]*对|对[，,\s]*嗯)[。！!.~～\s]*$', re.I)
# 单分句或整句的短否定/叫停（既用于单句内「直接发布，不用」「投稿这期，不了」，也用于后续改口）
SHORT_NO = re.compile(
    r'^(?:不+|不了|不用了?|不必了?|不要了?|不行了?|不好|不对|不是(?:的)?|不需要|没必要|不合适|免了?|算了|算啦|别|没|没有|停+|停一下|等+|等下|等一下|等一等|打住|住手|缓缓|叫停|中止|终止|先放一放'
    r'|(?i:no(?:\s+thanks?)?|nope|don[\'’]?t|do\s+not|can[\'’]?t|cannot|won[\'’]?t|not\s+now|never|stop|cancel|wait|hold\s+on))[啦了啊呀吧呢哦嘛…\s]*$'
)
# 否定、带条件、要人先看的话，和「以后再发」这类不是现在的话：有一个就不算同意（大半照 plugins/publish/grant.py 的 DENY）
DENY = ('不能', '不要', '不许', '禁止', '不可', '不得', '不准', '先问', '除外', '暂不', '别', '不发', '不投', '不想', '严禁', '暂停', '审核', '草稿', '手动',
        '勿', '停止', '停在', '停下', '停掉', '先停', '停一停', '停一下', '停住', '中止', '终止', '关掉', '打住', '住手', '叫停', '缓缓', '先放一放',
        '未经', '等我', '等你', '等等', '等下', '等一下', '等一等', '稍等', '慢着', '先让', '先给我', '要我', '不行', '取消', '撤', '算了',
        '不同意', '不允许', '没同意', '没有同意', '未同意', '没允许', '没有允许', '未允许', '不答应', '没答应', '没有答应', '没批准', '没有批准', '未批准',
        '没授权', '没有授权', '未授权', '没让你', '没有让你', '没叫你', '没有叫你', '谁让你', '谁叫你', '谁要你', '谁说', '哪有', '何必',
        '由我来', '由我自己', '我来发', '我来投', '拒绝', '反对', '放弃', '暂缓', '推迟', '延期', '搁置', '收回', '停用', '禁用', '跳过',
        '改主意', '反悔', '后悔', '说错了', '当我没说', '作废', '不用了', '免了', '免掉', '不急', '改完再', '看完再',
        '还没', '尚未', '先存着', '先放着', '先留着', '晚点', '稍后', '再说', '下周',
        '仅限', '只限', '除了', '除非', '但是', '前提', '必须', '须先', '得先', '条件', '才能',
        '如果', '要是', '若是', '只要', '假如', '倘若', '万一', '的话', '看过', '看完', '先看', '看一眼', '看一下', '看看', '检查', '以后', '之后', '明天', '等会', '待会', '回头', '改天', '先不', '准备',
        '吗', '？', '?')
# 提问里的中性正反问和已做完/不可撤回提示先去掉再查问句是否带否定或延期，不误拦常见确认问句
ASK_SAFE = re.compile(
    r'要不要|好不好|行不行|可不可以|能不能|不能撤回|无法撤回|没法撤回|不可撤回'
    r'|已经?检查过了?|检查过了?|还没点发布[，,\s]*(?=(?:现在|要|可以|直接)(?:发|投))'
)
ASK_DENY = tuple(w for w in DENY if w not in ('吗', '？', '?', '准备'))

# 上面几样只会拦，下面这几样才放：一句话从头到尾都认得出是在叫现在就公开发布，才算用户说了要发。多出一个认不出的词就出确认卡：多点一次确认不要紧，发出去收不回来
_PLAT = r'(?:抖音|小红书|快手|B站|哔哩哔哩|bilibili|(?:微信)?视频号|微博|知乎|今日头条|西瓜视频|youtube|油管|tiktok|instagram)'
_TO = rf'(?:(?:到|去|上)?{_PLAT}(?:[和跟、]{_PLAT})*(?:上去|上|去)?)'
_NOUN = r'(?:视频|成片|片子|短片|笔记|作品|稿子|帖子|图文)'
_THIS = rf'(?:这一?[条个期篇支段版]{_NOUN}?)'
_ADV = r'(?:现在|马上|立刻|立即|赶紧|赶快|直接|就|可以)'
_VERB = r'(?:发布|投稿|发出去|发上去|发)'
_ASK_ME = r'(?:(?:不用|不必|无需|无须)再?问我?了?)'
_LEAD = rf'(?:好了|可以了|行了|不用改了|不改了|不等了|{_ASK_ME})?(?:那就)?(?:(?:请|麻烦)?你?就?(?:帮我|给我|替我)?|我?同意|我?确认)'
_END = r'(?:一下)?[吧啊呀哦]?'
SEND_NOW = re.compile(
    rf'{_LEAD}{_ADV}*(?:[把将](?:{_THIS}|{_NOUN}))?{_ADV}*{_VERB}{_TO}?{_END}'          # 直接发布吧、帮我把这期视频发上去、把这条直接发布到抖音
    rf'|{_LEAD}{_ADV}*(?:发布|投稿){_THIS}{_END}'                                         # 直接发布这条视频
    rf'|{_LEAD}(?:{_THIS}|{_NOUN}){_ADV}+{_VERB}{_TO}?{_END}|{_THIS}{_VERB}(?:{_TO}|吧)'   # 这条直接发布到抖音、这条发吧
    rf'|(?:{_THIS}|{_NOUN})?(?:现在)?可以(?:直接)?{_VERB}{_TO}?了', re.I)                    # 现在可以发布了
_PART = r'(?:标题|封面|文案|简介|字幕|画面|配乐|音乐|视频|成片|片子|内容)'
# 夹在旁边也不改变意思的分句：「标题没问题」「不用问我」「好的」
BESIDE = re.compile(
    rf'(?:{_PART}(?:[和跟、]{_PART})*|这[条期版个]|全部)?都?(?:没有?(?:问题|毛病)|不错|很好|挺好|可以了?|不用再?[改换调]了?)'
    r'|好[的了]?|行了?|嗯+|ok|没(?:事|关系|意见|错)|不[改等]了|没有?发现错字|没有?错别?字'
    rf'|{_ASK_ME}|就这样吧?|谢谢你?|辛苦了|麻烦你?了', re.I)
# 「没问题就发布」「好了再发」说的是到那时候，「确认可以发布」是要人先核对
UNTIL = re.compile(r'确认[^，,。;；\r\n]*可以|(?:好[的了]?|行了?|可以了?|没有?(?:问题|毛病|意见|事|错)|不错|满意|同意|确认|ok|不用再?[改换调]了?|了)[，,。;；、\r\n]*你?(?:就|再|才)', re.I)
# 光是按钮或步骤的名字：用户在答别的问题（「这一步叫什么」）时，说的不一定是要发
LABEL = re.compile(rf'(?:直接|现在|马上|立即|立刻|确认|可以)*(?:发布|投稿|发出去|发上去){_TO}?', re.I)
SPLIT = re.compile(r'[！，？。,；.!?;~～…\r\n]+')
# 匹配询问是否立即发布的问句；询问写文案、定时或步骤的不算
_WHAT = rf'(?:[把将]?(?:{_THIS}|{_NOUN}|《[^《》]{{1,40}}》))'
_ASKED = r'(?:现在|马上|立刻|立即|直接|就|这就|要不要|要|能不能|可不可以|是否|是不是|需要|帮你|给你|替你|确认|确定)'
_WHERE = rf'(?:{_TO}(?:「[^「」]{{1,20}}」)?)'
_OK = r'(?:好吗|可以吗|行吗|好不好|行不行|可不可以|可以么)'
ASK_NOW = re.compile(
    rf'那?我?{_ASKED}*{_WHAT}?{_ASKED}*点?(?:发布|投稿|发出去|发上去|发){_WHERE}?{_THIS}?(?:[吗么嘛吧]|{_OK})?'
    rf'|那?(?:现在)?{_WHAT}?(?:现在)?(?:可以|能)(?:直接)?点?(?:发布|投稿|发出去|发上去){_WHERE}?了?[吗么嘛]', re.I)
# 问句前对已填项或账号的说明可放行；带前提条件的不算
_DONE = rf'(?:{_PART}|页面|话题|标签|账号|素材|{_PLAT})'
TOLD = re.compile(
    rf'(?:好的)?(?:{_DONE}(?:[和跟、]{_DONE})*)?(?:也|都|已经|全部)*(?:填|写|传|上传|选|设|设置|准备|检查|核对|改|加|放|弄)(?:好|过|完|上去)了?'
    r'|(?:发布)?账号(?:是|用的是)?「?[^「」，]{1,20}」?|标题(?:是|用的是)?[「《][^「」《》]{1,40}[」》]|(?:现在)?还没点?发布?|好的?', re.I)
ASK_LATER = re.compile(r'定时|预约|今[晚夜]|晚上|下午|中午|明[天早晚]|后天|到时|下[个周]|[\d一二两三四五六七八九十]+[点號号]')
# 后来又说到发布的事，或者说要等谁、等到几点：「等客户同意再发布」「周五发」「等甲方回复」「下班后吧」。头发、发暗、「封面发我」这些不是发布
PUB_AGAIN = re.compile(
    rf'发布|投稿|发[出上]去|发[到给](?!我)|发(?=吧|了|{_PLAT}|{_NOUN}|{_THIS}|朋友圈|出来)|(?<![头沙出开理毛染洗长短卷假白黑金银启激爆])发(?=$|[，,。!！~～…\r\n])'
    r'|(?:再|后|才|就|先|点|直接|可以)发(?![现生音光亮暗黑白灰黄闷糊虚型色质际飘抖])|投(?![影射屏])|上线|公开(?!课)|(?<![a-z])(?:publish|post)(?![a-z])'
    r'|(?:^|[，,。!！~～…\r\n])(?:那|先|还是|再|你|得|要|就)*等(?![于级宽高距比分])'
    r'|^(?:还是|那|就|改成|改到|放)*(?:今[晚夜]|晚上|下午|中午|明[早晚]|后天|周[一二三四五六日末]|下班)[\d一二两三四五六七八九十点半以之后吧]*[。!！~～…]*$', re.I)
NO_UNDO = re.compile(r'(?:这一步)?(?:发出去|发布)?(?:了|后|以后)?就?(?:不能|无法|没法|不可|不可以)撤回')

MSG = {
    'unknown': '发布结果不确定。请先去平台查看，不要重复发布。',
    'hold': '这一步是公开发布，用户还没说要发。已停在发布前，浏览器里出了确认卡。用 ask owner 问用户，或等用户回复',
    'said': '未点发布：你引用的原话在这次对话里找不到，或带有「先别、等我、如果」这类保留意思，或不全是叫你现在就公开发布。不带这句原话再点一次，浏览器会出确认卡，由用户自己定',
    'gone': '浏览器要在软件窗口开着时才能用。先照常把其余工作做完，汇报时说明这一点',
    'user': '用户正在用浏览器，等用户点「还给 AI」后再继续',
    'busy': '{who}正在用浏览器，等对方用完再试',
    'stale': '页面变了，编号对不上了。先 look 一次再点',
    'outside': '只能上传当前工作目录里的文件，先把文件放进项目目录再试',
    'password': '密码要用户自己填。请用户打开浏览器登录',
    'login': '这个网站需要登录。浏览器窗口已经弹到用户面前了，请通知用户在里面登录 {host}，登好后再继续',
    'blocked': '这类地址打不开，只能打开 http 或 https 开头的普通网页地址。',
    'checkonly': '自查时只能打开本机地址。',
    'failed': '这个网页打不开（网络不通，或者地址不对）。检查地址再试一次。',
    'empty': '浏览器里还没打开网页，先 open 一个网址。',
    'covered': '这一项被别的东西挡住了（比如弹窗、浮层），先 look 看看页面上现在有什么。',
    'not-input': '这一项不是能填字的地方。先 look，找输入框或文本框的编号。',
    'not-file': '这一项里没有选文件的地方。先 look，找类型是「选文件」的那一项。',
    'nofile': '找不到要上传的文件。',
    'key': '只能按 Enter、Tab、Esc、Up、Down、Left、Right、PageUp、PageDown。',
    'auth': '浏览器用不了（软件窗口可能重开过）。先照常把其余工作做完，汇报时说明这一点',
    'error': '浏览器这一步没做成（页面在变，或者网页出了错）。先 look 看看再试。',
    'pending': '已停在发布前，浏览器里的确认卡还在等用户决定。卡挂着时不能改页面，只能 look、shot、wait、scroll。用 ask owner 问用户，或等用户回复',
    'private': '浏览器不给开这台电脑或局域网里的地址（127.0.0.1、192.168.x.x、localhost 这一类），也不能在这种页面上操作。',
    'creator': '.creator 里是软件自己的记录，不能传到网上。'
}
KIND = {'button': '按钮', 'link': '链接', 'input': '输入框', 'password': '密码框', 'select': '下拉框', 'checkbox': '勾选框', 'radio': '单选',
        'file': '选文件', 'tab': '标签页', 'option': '选项', 'menuitem': '菜单项', 'combobox': '下拉框', 'switch': '开关', 'clickable': '可点'}


def _mask_noun(text):
    """把名词和非发布用法原位替换成等长空字符，保持字符下标和原文一一对应。"""
    return NOUN.sub(lambda m: '\0' * len(m.group(0)), str(text or ''))


def sends(text):
    """这句话里有没有「要发出去」的意思（去掉「发布页」「投稿链接」「发现」这类非发布用法以后，还有要发的词组）。"""
    cleaned = _mask_noun(text)
    return any(p in cleaned for p in SAY_SEND)


def _quote_sends(quote, said):
    """quote 在 said 里按原位出现的那一段本身就是要发的意思，防止从「投稿页面」截断成「投稿」却借同句别处的词蒙混。"""
    cleaned = _mask_noun(said)
    start = 0
    while (pos := said.find(quote, start)) >= 0:
        span = cleaned[pos:pos + len(quote)]
        if any(p in span for p in SAY_SEND):
            return True
        start = pos + 1
    return False


def _clause_neg(text):
    """逐分句线性检查：去掉名词用法与无害短语后，同一分句内同时出现否定词与发/投即判否定。"""
    masked = _mask_noun(NOT_NEG.sub('', text))
    return any(NEG_WORD.search(c) and SEND_CHAR.search(c) for c in CLAUSES.split(masked) if c)


def _short_no_clause(text):
    """整句或任一分句本身就是短否定/叫停（「直接发布，不用」「投稿这期，不了」「不」「no thanks」）。"""
    return any(SHORT_NO.match(c.strip()) for c in CLAUSES.split(text) if c.strip())


def refuses(said):
    """这句话里有没有否定、条件、要先看的意思：DENY 里的词、任一分句短否定，或者同分句里对发布/投稿的否定说法。"""
    text = str(said or '')
    return any(w in text for w in DENY) or _short_no_clause(text) or _clause_neg(text)


def refuses_ask(asked):
    """问句本身是不是在确认不发、存草稿、延期或跳过：这种问句答「好/对」不算同意立即发布。"""
    text = ASK_SAFE.sub('', str(asked or ''))
    return any(w in text for w in ASK_DENY) or _short_no_clause(text) or _clause_neg(text)


def _ask_about_pub(asked):
    """问句本身是否涉及发布/投稿（避免无关问答如「标题用特别的一天可以吗？」撤回已有的发布同意）。"""
    text = str(asked or '')
    return bool(PUB_TOPIC.search(text)) or sends(text)


def asks_now(asked):
    """这个问题问的是不是「现在发布，行不行」：只有一问，问的那一句整句认得出，也没提别的时间。"""
    text = ''.join(str(asked or '').replace('?', '？').split(' ')).strip()
    before, mark, after = text.partition('？')
    if not mark or '？' in after or ASK_LATER.search(text) or any(c and not NO_UNDO.fullmatch(c) for c in SPLIT.split(after)):
        return False
    parts = [c for c in SPLIT.split(before) if c] or ['']
    if len(parts) > 1 and re.fullmatch(_OK, parts[-1]):   # 末尾独立确认语并入前一分句
        parts[-2:] = [''.join(parts[-2:])]
    return len(text) <= 200 and bool(ASK_NOW.fullmatch(parts[-1])) and all(TOLD.fullmatch(c) for c in parts[:-1])


def says_now(said, asked=''):
    """整句话从头到尾是不是都在叫现在就公开发布：每个分句都要认得出，其中至少有一句是要发。"""
    text = ''.join(str(said or '').split(' ')).strip()
    parts = [c for c in SPLIT.split(text) if c]
    if len(text) > 80 or UNTIL.search(text) or not all(SEND_NOW.fullmatch(c) or BESIDE.fullmatch(c) for c in parts):
        return False
    if parts in (['发布'], ['投稿']) and not asks_now(asked):   # 光两个字，也可能是在说一件事的名字
        return False
    return any(SEND_NOW.fullmatch(c) for c in parts) and (not asked.strip() or asks_now(asked) or not all(LABEL.fullmatch(c) for c in parts))


def puts_off(said, asked):
    """这句说到了发布的事，又不是明确叫现在就发：前面说过的「直接发布」就不算了，出确认卡。只说封面、字幕的不算说到发布。"""
    text = ''.join(said.split(' ')).strip()
    if YES_FOLLOW.match(said.strip()) or YES.match(said.strip()):   # 只答了一个「好」：看问的是不是现在发布
        return _ask_about_pub(asked) and not asks_now(asked)
    return bool(PUB_AGAIN.search(text)) and not says_now(said)


def message_keys(messages):
    counts = {}
    for said, asked in messages:
        sig = hashlib.sha256(f'{str(said or "").strip()}\0{str(asked or "").strip()}'.encode('utf-8')).hexdigest()[:32]
        counts[sig] = counts.get(sig, 0) + 1
        yield f'{sig}#{counts[sig]}'


def heard_keys(quote, heard, targets=None, scope=None):
    """返回本次对话中与原话匹配且未被撤回的用户消息唯一编号列表（按整条用户消息与出现序号生成，同一条消息无论怎么截取都得到同一个编号）。"""
    q = (quote or '').strip()
    if not q:
        return []
    said_all = [(str(s or ''), str(a or '')) for s, a in heard or []]
    # 从后往前线性计算每句之后是否发生过否定或撤回
    revoked_after = [False] * len(said_all)
    seen_revoke, first = False, len(said_all)   # first：最早一次叫停是第几句
    for i in range(len(said_all) - 1, -1, -1):
        revoked_after[i] = seen_revoke
        later_said, later_asked = said_all[i]
        stripped = later_said.strip()
        if refuses(later_said) or puts_off(later_said, later_asked) or (YES_FOLLOW.match(stripped) and _ask_about_pub(later_asked) and refuses_ask(later_asked)):
            seen_revoke, first = True, i
    keys = []
    ids = list(message_keys(said_all))
    for i, (said, asked) in enumerate(said_all):
        stripped = said.strip()
        if revoked_after[i] or refuses(said):
            continue
        whole = q == stripped
        own = (len(q) >= 4 or whole) and _quote_sends(q, said) and says_now(said, asked)
        answer = whole and YES.match(stripped) and sends(asked) and not refuses_ask(asked) and asks_now(asked)
        if own or answer:
            keys.append(ids[i])
            if targets is not None:
                words = ''.join((asked if answer else said).split())
                # 只有能完整读出片名、平台和账号的一问一答可以直发。原样保留名字里的空格。叫停过的、答应以后又说了话的，都不直发，由窗口出它自己的确认卡。
                if scope is not None and answer and i < first and i == len(said_all) - 1:
                    pair = re.fullmatch(rf'现在把《([^《》\r\n]+)》发布到({_PLAT}|B 站)「([^「」\r\n]+)」吗[？?]', asked.strip(), re.I)
                    if pair:
                        scope[ids[i]] = dict(title=pair[1], account=pair[3])
                names = re.findall(_PLAT, words, re.I)
                aliases = {'哔哩哔哩':'B站','bilibili':'B站','b站':'B站','微信视频号':'视频号','油管':'YouTube','youtube':'YouTube'}
                targets[keys[-1]] = sorted({aliases.get(s.lower(), s) for s in names})
    return keys


def heard_ok(quote, heard):
    """用户在这次对话里是不是明确说了要发：回对得上的那几句一共几句（0 是不算）。窗口那边同一条用户消息只放行一次。
    算的两种：用户自己说的一句，整句从头到尾都是叫现在就公开发布（says_now），成员带的原话一字不差在里面、对应原文的那一段本身就是要发的意思（四个字以上，或者就是整句）；
    用户回答一个问现在要不要发布的问题（asks_now），整句就是很短的肯定且问句本身不是否定或延期。两种都要这句里没有否定、条件、要先看的话；
    这句之后用户又说过否定、短拒绝（「不」「不用」「不了」）、改口或对否定发布问句答「对/好」，或者说到发布又不是叫现在就发（puts_off），前面的都不算。"""
    return len(heard_keys(quote, heard))


def ask(line, req, timeout=WAIT_S):
    """经管道交给窗口，回窗口的答复（dict）；连不上、没回音回 None。"""
    try:
        pipe, key = line.split('|', 1)
    except ValueError:
        return None
    body = json.dumps(dict(req, t=int(time.time() * 1000), nonce=secrets.token_hex(12)), ensure_ascii=False)
    mac = hmac.new(key.encode('utf-8'), body.encode('utf-8'), hashlib.sha256).hexdigest()
    got = {}

    def talk():
        try:
            payload = (json.dumps({'body': body, 'mac': mac}) + '\n').encode('utf-8')
            buf = b''
            if os.name == 'nt':
                with open(pipe, 'r+b', buffering=0) as f:
                    f.write(payload)
                    while not buf.endswith(b'\n'):
                        part = f.read(65536)
                        if not part:
                            break
                        buf += part
            else:
                import socket
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(timeout)
                    s.connect(pipe)
                    s.sendall(payload)
                    while not buf.endswith(b'\n'):
                        part = s.recv(65536)
                        if not part:
                            break
                        buf += part
            got['reply'] = json.loads(buf.decode('utf-8'))
        except (OSError, ValueError):
            pass
    t = threading.Thread(target=talk, daemon=True)
    t.start()
    t.join(timeout)
    return got.get('reply')


def inside(work, name):
    """工作目录里的文件（按真实路径，链接指到外面的不算）：回 (绝对路径, None)，不行回 (None, 'outside' 或 'nofile')。"""
    root = Path(work).resolve()
    target = (root / name).resolve()
    if root not in target.parents:
        return None, 'outside'
    if target.relative_to(root).parts[0].lower() == '.creator':   # 软件自己的记录
        return None, 'creator'
    return (str(target), None) if target.is_file() else (None, 'nofile')


def look_text(r):
    lines = [f'标题：{r.get("title") or "（没有标题）"}', f'网址：{r.get("url") or ""}', '', '能点能填的（编号只在下一次 look 之前有效）：']
    for i, it in enumerate(r.get('items') or [], 1):
        row = f'[{i}] {KIND.get(it.get("kind"), "可点")}「{it.get("name") or ""}」'
        if it.get('value'):
            row += f' 现在是：{it["value"]}'
        if 'checked' in it:
            row += ' 已选' if it['checked'] else ' 没选'
        if it.get('disabled'):
            row += ' 点不了'
        lines.append(row)
    if not r.get('items'):
        lines.append('（没有）')
    lines += ['', '页面上的字：', r.get('text') or '（没有字）']
    if r.get('login'):
        lines += ['', MSG['login'].format(host=r.get('host') or '这个网站')]
    return '\n'.join(lines)


def run(args, ctx):
    if not args:
        return USAGE, 1
    op, rest = args[0].lower(), list(args[1:])
    line = ctx.get('browser') or ''
    if not line:
        return MSG['gone'], 1
    emit = ctx.get('emit') or (lambda *a, **k: None)
    req = dict(op=op, args=rest, project=str(Path(ctx['work']).resolve()), seat=str(ctx.get('seat') or ''), title=str(ctx.get('title') or '成员'))
    said = None
    if op in ('click', 'key'):
        try:
            req['logSize'] = (Path(ctx['work']) / '.creator' / 'events.jsonl').stat().st_size
        except FileNotFoundError:
            pass
        except OSError:
            return MSG['said'], 1
    if op == 'look':
        heard = ctx.get('heard')
        if callable(heard):
            before = list(message_keys(heard() or []))
            if len(before) <= 1000:
                req['before'] = before
    if op == 'click' and '--user-said' in rest:
        i = rest.index('--user-said')
        said = rest[i + 1] if i + 1 < len(rest) else ''
        rest = rest[:i] + rest[i + 2:]
        heard = ctx.get('heard')
        targets, scope = {}, {}
        history = list(heard() or []) if callable(heard) else []
        keys = heard_keys(said, history, targets, scope)
        if keys:
            req.update(args=rest, allow=True, said=dict(key=keys[0], keys=keys, targets=targets, scope=scope, n=len(keys)))
        elif said and any(said in str(text) for text, _ in history):
            req.update(args=rest, confirmOnly=True)
        else:
            return MSG['said'], 1
    need = {'open': 1, 'click': 1, 'type': 1, 'upload': 2, 'key': 1, 'wait': 1}
    if op not in ('open', 'look', 'click', 'type', 'upload', 'key', 'scroll', 'wait', 'shot', 'back', 'status') or len(rest) < need.get(op, 0):
        return USAGE, 1
    if op == 'type':
        req['args'] = [rest[0], ' '.join(rest[1:])]
    if op == 'upload':
        if len(rest) != 2:
            return '上传只收一个文件。路径里有空格，请用双引号把整个路径括起来。', 1
        full, why = inside(ctx['work'], rest[1])
        if not full:
            return MSG[why], 1
        req['args'] = [rest[0], full]
    r = ask(line, req)
    if r is None:
        return MSG['unknown' if op in ('key','click') else 'gone'], 1
    if not r.get('ok'):
        code = r.get('code') or 'error'
        if code == 'hold':
            emit('hold', button=r.get('button', ''))
            acct = f'（页面上的账号：{r["account"]}）' if r.get('account') else ''
            return MSG['hold'] + acct, 2
        if code in ('user', 'busy'):
            return MSG[code].format(who=r.get('who') or '别的成员'), 2
        return MSG.get(code, MSG['error']), 1
    if op == 'open':
        emit('open', site=r.get('host', ''))
        return f'打开了 {r.get("url", "")}。用 look 看页面上有什么。'
    if op == 'look':
        return look_text(r)
    if op == 'click':
        if r.get('published'):
            emit('published', button=r.get('button', ''))
            return f'点了「{r.get("button", "")}」（发布）。用 look 或 shot 看结果；如果还要确认，请再问用户。'
        return '点好了。页面可能变了，先 look 再做下一步。'
    if op == 'type':
        emit('typed', chars=len(req['args'][1]))
        return f'填好了（{len(req["args"][1])} 个字）。'
    if op == 'upload':
        emit('upload', name=Path(rest[1]).name)
        return f'放进去了：{Path(rest[1]).name}。网页要传一会儿，用 wait 等「上传完成」这类字，或者过一会儿 look。'
    if op == 'key':
        if r.get('published'):
            emit('published', button=r.get('button', ''))
        return '按好了。'
    if op == 'scroll':
        return '翻好了。'
    if op == 'wait':
        return '等到了。' if r.get('found') else '等满了也没看到这几个字，先 look 看看页面上现在是什么。'
    if op == 'shot':
        folder = Path(ctx['work']) / ctx.get('scratch', '.creator/scratch') / 'browser'
        folder.mkdir(parents=True, exist_ok=True)
        name = f'网页截图_{time.strftime("%H%M%S")}_{secrets.token_hex(2)}.png'
        (folder / name).write_bytes(base64.b64decode(r.get('png') or ''))
        return f'截好了：{(folder / name).relative_to(Path(ctx["work"])).as_posix()}（用你看图的工具打开）'
    if op == 'back':
        return f'后退了，现在在 {r.get("url", "")}。'
    card = r.get('card') or {}
    words = {'unknown': MSG['unknown'], 'sent': '用户在卡上点了「发出去」，已经替用户点了发布', 'held': '用户在卡上点了「先不发」', 'gone': '用户点了「发出去」，但页面变了没点成，请重新确认'}
    return f'浏览器开着，现在在 {r.get("url") or "空白页"}。' + (f'最近一张发布卡：{words.get(card.get("state"), "")}。' if card.get('state') else '')
