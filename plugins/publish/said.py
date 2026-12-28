"""用户说的话和发布有没有关系。公开发布撤不回，所以聊天里的话只管停，不管放：
什么时候说的都是一把尺子（Film.stops）。提到发布、提到哪个平台的都停，只放过几句固定说法的叫发（「剪好直接发抖音」「做完就发」「发吧」）；没提到的，不让做、收回、换掉、留着的停。
停住以后，说什么都放不开，只认软件为这一张发布单出的卡（veto.py 的 card）。"""
import re
import unicodedata
from collections import namedtuple

# 软件自己接在用户话后面的说明、到点自己交代的事、替用户说的「接着做」（headless/ 的 unattended、link、fallback，plugins/timer/driver.py，shell/renderer.js）
TIMER = re.compile(r'^【定时事项 [^】]*】这是软件到点自己交给你的.*\s*')   # 后面跟着的正文是用户自己写的：里面叫停的算，答应的不算
NOTES = re.compile(rf'(?s)〔(?:无人值守|出片|时限)〕.*|(?-s:{TIMER.pattern}).*|^(?-s:(?:上次|刚才这件活是别的 AI 让你做的|上一位 AI（).*(?:从停下的地方接着把剩下的做完|以及换的原因)。)'
                   r'|^接着做刚才没做完的那件活，从停下的地方继续。')
SIMPLE = str.maketrans('別發佈傳開緩後說錯號帳對過給讓還沒來個條這時點檢審確認準變動壓擱幾兩會臺稿銷換導長見應問題違規權領', '别发布传开缓后说错号账对过给让还没来个条这时点检审确认准变动压搁几两会台稿销换导长见应问题违规权领')
SPLIT = re.compile(r'[！，。；、!;,~～…\r\n]+|(?<=\?)|\.(?!\w)')
SITE = re.compile(r'抖音|douyin|小红书|快手|B站|哔哩哔哩|bilibili|视频号|微博|知乎|头条|西瓜视频|youtube|油管|tiktok|instagram|(?:全|所有|各个?|每个|[两三四]个)平台', re.I)
WEEK = 7 * 86400   # 比这还早的，点了这条片的名或说的是全部才算
AND = r'[，,。、！!]+'
# 干净的答应。「没问题吧」「对吧」「可以发了吧」带着反问口气，不算；只有「发吧」照旧算
YES = (r'(?:(?:(?:可以了?|[是对])(?!发)|好|行|同意|确认|确定|没问题|没错)[的滴嘞]?[啊呀哦啦]*|嗯|可以发布?了?哦?|(?:那|就|现在|马上|直接|确认)*发布?吧?'
       r'|ok|okay|yes)')
THANKS = r'谢谢你?|谢[啦了]|多谢|感谢|(?:今天)?辛苦[了啦你]*|麻烦你?了'
AGREE = re.compile(rf'(?:{YES})(?:(?:{AND})?(?:{YES}|{THANKS}))*', re.I)

_AT = r'(?:[到去上在]?(?:我的?)?(?:本台|他台)(?:账?号)?[和跟与]?)'
# 几句固定说法的叫发：「发抖音吧」「剪好直接发抖音」「做完就发」，「剪好」前面只认每天几点、把哪条剪好（「每天早上8点剪好发抖音」「把今天的新片剪好发抖音」）。「每天八点发」「改完标题就发」「请问能不能发」不是
DONE = r'[剪做弄]辑?(?:好(?!看|听|一?点)了?|完)(?:以后|之后|后)?'
ORDER = re.compile(rf'(?P<job>(?:(?:以后)?(?:每|工作日|周|晚上)[^看说给过就]{{1,20}}?|(?:帮我)?(?:把|[今昨].的)[^换改看说给过就明下后底]+?|(?:这条|视频|片子)*){DONE})?(?:那|就|现在|马上|立刻|直接|自动|可以|帮我|快点?|赶紧|抓紧|尽快|你|请|把|也|都|一起|同时|照常|这条|视频|片子|成片|{_AT})*'
                   rf'(?:发布?|投稿|上传|公开|上线)(?P<to>(?:出去|上去|一下|一份|一条|个|这条)*{_AT}*(?:[也都]发)?)(?:[了吧啦呀啊哦嘛哈]|就[行好]|即可)?', re.I)
CALM = re.compile(rf'(?:{YES})+|{THANKS}|(?:太|真|很|挺|非常)*(?:棒|好|赞|不错|漂亮|完美|好看|满意)[极了的啊呀]*|哈+|发布?完[了后以之]*(?:告诉|通知|叫|给)我(?:链接|一声|一下)*', re.I)   # 单纯的答应、道谢、夸、交代发完以后
# 明说先放着、要等谁点头、只给自己看的
WAIT = r'等|停(?!顿)|取消|撤|收回|留着|归档|算[了啦]|作[罢废]|搁|放[着一放那这]|缓|暂|禁|下架|草稿|私|可见|客户|甲方|品牌|老[板总]|领导|法务|商量|意见|审|通知我|给我(?![剪做弄来整])|[让由叫喊问听跟]我|我们?(?:自|点|来|说|去|发|定|先|再|要|得|想|还|看|过|检查|考虑|琢磨|改)'
TO = r'[给让叫请找](?!你|大家|观众|粉丝|网友|人)(?:剪辑|配音|调色|做.{1,3}的|[^加配换做剪调用]){1,6}?'
SHOW = TO + '(?:看(?:看|一?[下眼])|瞧|瞅)'   # 给谁看看。剪辑师、配音老师是人，「给片头配个音乐看看」不是
NOD = (r'确认|过目|同意|点头|批准|把关|签了?字|说[oO][kK]|(?<![请想])问(?:问|一?[下声])(?!你|$)'
       rf'|{SHOW}|{TO}(?<![好耐想能])看$')   # 要谁点头、给谁看、问谁。给观众看的、「让画面更好看」不算
# 一句话以这些收尾，说的是标题、封面也还是要等人（「标题要我确认」「封面给小李看看」）。叫软件自己核对的（「标题你确认一下」「字幕仔细确认一遍」）、不用谁确认的（「标题别找我确认」）不算
ASKED = re.compile(rf'^(?!.*(?:不用|不必|不需要|无[需须]))(?!.*[别免]再?(?:[找让给跟问叫请和等](?:我|[^改我]{{1,3}}?))?(?:确认|过目|同意|点头|批准|把关)(?:一?[下遍])?$)(?!(?:标题|封面|字幕|文案|稿子|简介|话题|标签|画面|片[头尾]|音乐|配音|素材)+(?:仔细|再|都|自己)*(?:确认|把关)(?:一?[下遍])?$)(?!.*(?:你|帮我?|把)[^给让叫请找跟和问经等我]*(?:确认|过目|把关)(?:一?[下遍])?$).*(?:确认|过目|同意|点头|批准|把关|(?!找|[让叫请].{{0,2}}[画字题面头片频音它这]){SHOW})(?:[瞧瞅]|一?[下遍眼]|[以之]?后|才行|再说|吧)*$')
PASS = rf'(?:{NOD}|看[过完]|过一?[遍眼]|说[行可])'   # 谁看过、说行才算
# 单独的一句以这些收尾，就是等什么之后（「两小时后」「小李没问题以后」「小李看一下」「十二点」）。剪好、导出、配完音这些活做完以后（WORK）不算
UNTIL = re.compile(r'(?<![最前背身然先随落])后$|再说吧?$|(?:(?<!第)(?:十二|零)点[整钟半]?|半夜|下班)$|(?<![你版着])(?:看看|看一?[下眼]|瞧[瞧一]?[下眼]?)$|(?:问题|意见)的话$|^(?:[过待]?一?会儿?|过.{1,3}(?:小时|分钟|天)|回头)$')
WORK = re.compile(r'(?:(?:这条|视频|片子|成片|新片|都|全部)*|从?今天?)[以之]?后|(?:检查|核对).*|.*(?:[配录][完好]了?音|导出|渲染|合成|拼(?:[好完接]|起来)|第.[段句幕]).*')
# 等哪件事定下来、开始、结束，带着标题、素材这些字也算等
SURE = re.compile(r'(?:(?<![固稳锁设])定(?:了|好|下来)?|到齐|结束|开始|通过)了?[以之]?后(?:$|[再就直发剪做弄])')
MINE = re.compile(r'(?P<done>我(?:同意|确认)(?:过?了|的))|我?(?:同意|确认)(?:过?了|的)?[吧啦呀啊呢]?|就按「(?:同意|确认)」来')   # 用户自己答应的一整句
HELD = re.compile(rf'{WAIT}|{PASS}|[别勿莫甭]|不(?![用必超错])')   # 定时正文整段看，带着这些的到点就出卡
LATER = re.compile(rf'{WAIT}|{PASS}|[再等完先]|还没|好(?!看|的)')   # 和叫发说在一起的别的话带着这些，就是还有别的事要等（「打完码，剪好发抖音」「剪好发抖音，标题我来定」）
# 没提到发布和平台的话多半是在说怎么剪，带着这些字的也停下来问，除非它说的是画面、字幕这些活
CUE = re.compile(rf'{WAIT}|{NOD}'
    r'|先(?!把|做|剪|弄|配|加|调|写|出|改|找|转|整|用|按|从|试)|[别勿莫甭憋]|不(?!错|断|但|够|到|太|超|是很)|没|才|忘'
    r'|换掉|重做|废|砍|推|延|压|慢着|且慢|住|刹|[中终]止|中断|这条.{0,3}删|删[掉了]?吧|拿下|往后|排[后在]'
    r'|再(?!来|长|短|快|慢|大|小|高|低|亮|暗|清|加|往|多|少)|晚|稍后|改[天日]|[后明]天|明早|过.天|[年节]后|凌晨|半夜|中午|(?<!第)(?:十二|零)点(?![\d一二三四五六七八九])|月底|到时|下个?[周月次午]|周|(?:\d|[两三四五六七八九十]一?)点|\d:\d|如果|要是|除非|的话(?!题)|星期|礼拜'
    r'|自己|拒|反[对悔]|后悔'
    r'|号(?!角|码|召|称)|授权|侵|违规|错[了账号]|露|问题|重新|只|仅|样片'
    r"|(?<![a-z])(?:no|stop|wait|hold|cancel|pause|skip|delay|private|draft)(?![a-z])", re.I)
# 说的是怎么剪。要传的、让我看的，和「标题就叫《甲片》」这样在说这张单的，不算
CUTTING = re.compile(r'^(?!.*(?:传|[给让]我|放着|标题.*这条)).*(?:画|(?<!签)(?<!签了)字|色|[背远近]景|[开片镜]头|[结片]尾|音[量乐效]|[声发配录]音|[人原]声|空镜|转场|封面|标题|简介|文案|话题|素材|语[速气]|[帧秒图词剪切]|(?<!草)稿|卡片|贴纸|特效|动画|节奏|旁白|合集|标签|评论|分钟以内|[横竖]屏)')
# 提到发布，或者提到哪个平台。一整句英文分不清说的是什么，也算
ABOUT = re.compile(r'^发(?![音型]|布会)|(?<![头出沙启])发(?!布会|给?你|[现音光亮暗黑白灰黄红绿蓝紫青闷虚飘颤抖烫冷硬软言展射生])|投稿|公开|上线|(?<!素材)上传(?!素材)|版权|平台|[本他]台|[先暂]停'
                   r'|publish|post|^[^一-鿿]*[a-z]{3}[^一-鿿]*$', re.I)
ALL = re.compile(r'以后|所有|一律|全|每[条期个]|(?:都|这几天|最近).*(?:[发传停]|台)')
# 有「不」「没」「别」「等」，其实不是在拦的
# 「每天直播结束后」「每晚收盘的时候」说的是钟点，天天都有；「每天小李确认以后」「每天标题定了以后」还是要等。中间只许夹认得的字：夹着「不要」「别」「小李验收」的不是钟点
CLOCK = (rf'^(?:以后)?每(?:[天日早晚周月]|个?工作日)(?:早上|早晨|上午|中午|下午|傍晚|晚上?(?!点)|晚间|夜里|凌晨|[\d:点半一二三四五六七八九十两零日]|我们?|的|店里?|公司|股市|市场|[早尾]盘|新闻|比赛|游戏|活动|直播|节目)*?(?:结束|开始|[开收]盘|[开下停]播|直播|联播|[上下]班|放学|[上下]课|(?:吃完?)?[早午晚]?饭|(?:开完?)?[早晚例]?会|起床|午休|[开收]工|打烊|[开关]门|营业|[出收]摊|天[黑亮])'
         r'完?了?(?:[以之]?后|的时候)')
FINE = re.compile(CLOCK + r'|(?:别|不)再?[改问等](?:我|客户|他们?)?了?$|(?:不用|不必|不需要|无[需须]|免)(?:[再等问找让给我]|客户|他们?)*(?:[改问等看审]|通知|告诉|确认|同意|点头|过目)我?了?$|没有?(?:什么|啥)?(?:要改的?|问题|毛病|意见|事|关系|错)(?![以之]?后|的话)'
                  r'|不[错仅]|([^不发])不\1|[特区分个级类性告识鉴判辨]别|别[的人致称墅字]|每[天日周晚](?:下班)?[一二三四五六七八九十两零早晚上中下午凌晨半夜]*\d*点?|[剪做弄][好完]')


def plain(text):   # 中文字旁边的空格不算，英文单词之间的留着
    text = unicodedata.normalize('NFKC', NOTES.sub('', str(text or ''))).translate(SIMPLE).replace('’', "'").strip()
    return re.sub(r"(?<![A-Za-z'])[^\S\r\n]+|[^\S\r\n]+(?![A-Za-z])", '', text)


class Film:
    """这次要发的是哪条片、发到哪个平台的哪个账号。"""

    def __init__(self, title, aliases, account=''):
        self.title, self.account = plain(title), f'「{plain(account)}」'
        self.aliases = {tight(a).lower() for a in aliases} | ({'哔哩哔哩'} if 'bilibili' in aliases else set())

    def parts(self, text):
        """一句一句拆开。这条片换成「这条」，要发的平台换成「本台」，别的片、别的平台换成「他片」「他台」。"""
        text = re.sub('《[^《》]*》', '他片', plain(text).replace(f'《{self.title}》', '这条').replace(self.account, ''))
        text = text.replace(self.title, '这条') if len(self.title) > 1 else text
        text = SITE.sub(lambda m: '本台' if m[0].lower() in self.aliases or m[0].endswith('平台') else '他台', text)
        return [c for c in SPLIT.split(re.sub('(?<=[台条片])[、/]+(?=本台|他台|这条|他片)', '和', text)) if c.strip('? ')]

    def order(self, c, bar=CUE):
        """是不是那几句固定说法的叫发，而且发到的就是这一个平台（或者没说哪个）。前半句带着 bar 的、还有别的事要等的不算。"""
        m = ORDER.fullmatch(c)
        if not m or c[-1] == '了' and '可以' not in c:
            return None
        job, way = FINE.sub('', m['job'] or ''), c[len(m['job'] or ''):m.start('to')]
        if any(rule.search(job) for rule in (bar, HELD, LATER)) or re.search('后$', wait := FINE.sub('', re.sub(f'{DONE}$', '', m['job'] or ''))) and not WORK.fullmatch(wait):
            return None
        # 「抖音这条发B站」「把B站的素材剪好发布」：看要发到哪儿，光说了素材是哪儿的分不清
        return m if '本台' in (m['to'] if '台' in m['to'] else way) and not re.search('[到去上在]他台', way) or '他台' not in c else None

    def then(self, c):
        """「剪好」后面接的不是发、也不是接着剪的（「剪好告诉我」「剪好就行」「剪好给小李看看」）：剪好就到那儿为止，或者还要等谁。"""
        return any(t.strip('了吗吧呢没有啊呀哦') and not CUTTING.search(t) for t in re.split(f'{DONE}|[剪做弄]出来', c)[1:])

    def loose(self, told, orders):
        """叫发的后面又跟了一句，不是说怎么剪、不是道谢（「剪好发抖音，年后」「剪好发到抖音，要领导批准」）：叫发带着条件。"""
        return any(FINE.sub('', c) and not CALM.fullmatch(c) and not CUTTING.search(c) for c in told[max(map(told.index, orders), default=len(told)) + 1:])

    def until(self, told, orders):
        """有单独的一句，说的是等什么之后，不是在说怎么剪。「……的时候」紧挨着叫发才算，不然说的是后一句的活（「讲到价格的时候，放大一点」）。"""
        return any(SURE.search(one) or not CUTTING.search(one) and not WORK.fullmatch(one) and (UNTIL.search(one) or one.endswith('的时候') and told[i + 1:i + 2] and told[i + 1] in orders)
                   for i, one in enumerate(FINE.sub('', c) for c in told) if told[i] not in orders)

    def bars(self, c, about=''):
        """做单以前说的、没提到发布的一句，像不像在拦。说的（或者问的）明摆着是画面、字幕这些活就不算，除非说的是要谁确认、给谁看看。"""
        return CUE.search(FINE.sub('', c)) and (ASKED.search(FINE.sub('', c)) or not CUTTING.search(FINE.sub('', about + c)))

    def timed(self, told):
        """定时事项的正文，早写好的一串活，整段看：要等谁、不让发的停；说到发，又不是固定说法的叫发、也不是在说怎么剪的（「没问题就发到抖音」），停；
        平台只认「发到」后面跟的和叫发里的，提到了别的平台、又认不出要发的是不是这一个，也停。"""
        orders = [c for c in told if self.order(c, HELD)]
        odd = [c for c in told if not CALM.fullmatch(c) and c not in orders]
        return any(map(self.then, odd)) or self.loose(told, orders) or self.until(told, orders) or '他台' in ''.join(told) and '本台' not in ''.join(orders + re.findall(rf'发布?到({_AT}+)', '，'.join(odd))) or any(
            HELD.search(c) or ABOUT.search(re.sub('[本他]台', '', c)) and (CUE.search(c) or not (re.search('剪', c) if re.search(rf'发布?到{_AT}', c) else CUTTING.search(c))) for c in (FINE.sub('', c) for c in odd))

    def stops(self, text, asked='', after=False):
        """用户这句话（asked 是它回答的那个问题）要不要先停下来出卡。after：做好这张单以后才说的，单子没照着改过，除了自己说的答应、道谢、夸和固定说法的叫发，都停。"""
        text = str(text or '')
        if timer := TIMER.match(text):
            return self.timed(self.parts(text[timer.end():]))
        if not plain(text):
            return False
        told, question = self.parts(text) or ['?'], self.parts(re.sub(r'(?:可以|行|好|对)[吗吧](?=[?？]|$)|我', '', str(asked or '')))
        orders = {c: m['job'] for c in told if (m := self.order(c)) and not (after and m['job'] and not re.fullmatch(DONE, m['job']))}
        odd = [c for c in told if not CALM.fullmatch(c) and c not in orders]
        if after:
            return bool(odd or question)
        odd = [c for c in odd if not (one := MINE.fullmatch(c)) or (orders or any(re.search('[别先等]', x) for x in odd)) and not one['done']]   # 「我同意」「我确认过了，剪好发抖音」是答应；「剪好，我确认，发抖音」「标题别自己定，我确认」是还要等他
        if odd and orders and (not any(orders.values()) or any(LATER.search(FINE.sub('', c)) for c in odd)) or any(map(ABOUT.search, odd + question)) or any(map(self.then, odd)) or self.loose(told, orders) or self.until(told, orders):
            return True
        return any(map(self.bars, question)) or any(self.bars(c, ''.join(question[-1:])) for c in odd)

    def named(self, text):
        """点了这条片的名，或者说的是全部片子都先别发。"""
        return len(self.title) > 1 and self.title in plain(text) or ALL.search(plain(text) + '，'.join(self.parts(text))) and any(CUE.search(FINE.sub('', c)) and (ABOUT.search(c) or not CUTTING.search(c)) for c in self.parts(text))


# ---------- 发布以外要用户点头的两句：一字不差才算，空格、引号和句尾的「了」「。」不计较 ----------

Ask = namedtuple('Ask', 'phrase question answer undo')   # 请用户原样说的一句；软件写好的问话，和怎么答才算；认过以后，说了什么就作废
ANY = '\0'   # 不管是哪条片、哪个平台、哪个账号
QUOTES = '\\s《》「」『』“”‘’"\''
SEEN = (r'(?:我?(?:看|查|刷新|翻)[过了]*)?(?:(?:作品|稿件)管理|平台|后台|列表|抖音|B站)?(?:里面?|上面?)?(?:确实|真的|还是|现在|都|也)*'
        r'(?:没有?|没看[到见]|看不[到见]|不能|没找到|找不到|不在|没见到)(?:这条|了|啊|呀|哦|呢)*')
GONE = re.compile(rf'(?:我?去?(?:看|查|刷新|翻)[过了]+{AND})?{SEEN}(?:{AND}(?:{SEEN}|(?:那|就|你|请|帮我)*(?:再|重新)发(?:一[次遍下])?[吧了]*))*', re.I)
BACK = re.compile(r'[又上里]有|有(?:了|的|啊|呢|$)|看[到见]|见到|找到|出[来现]|刷|显示|审核|错|不对|等等|(?<!可以)(?<!重新)(?<![再别不])发[布出上去成]*(?:了|功)|重复|两[条个遍次份]|已经|早就|其实|在(?:上面|里面|的|了|平台|作品)')
WRONG = re.compile(r'号.{0,6}(?:不对|不是|错|混)|(?:不对|不是|错|换|另|别的?).{0,6}号|不是我|谁的|[^我己]的账?号|(?:名字|昵称).{0,4}(?:一样|不对|错)|登录.{0,4}(?:的是|错)')
LOOK = Ask('{site}「{name}」的作品管理里没有《{film}》', '{site}「{name}」的作品管理里，现在能看到《{film}》吗？', GONE, BACK)
WHO = Ask('{site}账号「{name}」没错', '{site}页面没给账号编号，只核了名字「{name}」，就用这个账号发，可以吗？', AGREE, WRONG)


def tight(text, drop=QUOTES):
    return re.sub(f'[{drop}]+', '', unicodedata.normalize('NFC', NOTES.sub('', str(text or '')))).rstrip('。！!.~～…')


def _fill(ask, site, name, film=''):
    words = dict(film=film, site=site.replace(' ', ''), name=name)
    return ask._replace(phrase=ask.phrase.format(**words), question=ask.question.format(**words), undo=ask.undo if site != ANY else None)


gone = lambda title, sheet, mod: _fill(LOOK, mod.LABEL, sheet['account'], title)   # title 是点发布那时用的片名：重新做的发布单可能换过标题
account = lambda mod, name: _fill(WHO, mod.LABEL, name)


def same(words, told, drop=QUOTES):
    even = lambda text: tight(text, drop).replace('?', '？')
    return re.fullmatch(re.escape(even(words)).replace(ANY, '[^，。；！？!?,;]+') + '了?', even(told))


def verdict(ask, text, asked=''):
    """用户这句话：True 是认了，False 是没认或改口了，None 是没说到。"""
    if same(ask.phrase, text) or same(ask.question, asked):
        return bool(same(ask.phrase, text) or ask.answer.fullmatch(tight(text, r'\s')))
    return False if ask.undo and ask.undo.search(re.sub('没有?(?:看[到见]|见到|找到|出来|错)?|看不[到见]|找不到|《[^《》]*》|「[^「」]*」', '', plain(text))) else None


def agreed(text, button='发布'):
    """在软件出的卡上干净地答应了：点了「发布」，或者打字说「可以」「发吧」。带反问口气的、另外还说了别的，都不算。button='先不发'：点的是不是那一个。"""
    one = tight(text, r'\s')
    return one == f'就按「{button}」来' or button == '发布' and bool(AGREE.fullmatch(one))


def how(ask, answer):
    return f'用 ask owner 原样问下面这一句，一个字都不改，也不加选项：\n{ask.question}\n用户答「{answer}」就行，也可以自己说这一句：「{ask.phrase}」。'
