"""插件交给 AI 的话里，凡是缺东西、转不了、能重做的地方都要守的一句，以及查「有没有引 AI 自己动手」的办法。

试过：模型看到「补法二选一：装上组件……」这类话，会自己 pip 装库、联网下模型；拿到转写后还会另转一遍
去「核对」。往用户电脑上装东西、把材料发到网上、重做花时间，都要用户先同意，所以这些话一律改成「告诉用户」。

回话里的字有三种来路：插件自己写的（测试逐句查过，本来就干净）、用户的东西（文件名、网址、成员名、表名，要照原样
交出去，AI 才找得到）、别的程序写的（异常说明、系统报错、对方网站给的原因和类型）。只有第三种要在进来的地方过 theirs。
"""
import re

KEEP_OFF = '不要自己装库、下模型、用在线服务、找账号和密钥，也不要自己另转一遍。'
HANDS_OFF = '这件事告诉用户，由用户决定怎么补；' + KEEP_OFF
CHECK = '拿不准的字词问用户，不要自己另转一遍或另下模型核对。'

# 凡是提到装、下载、重做的地方都算「动手」的说法；只有前后十几个字里带着下面这些拦着或交给用户的话才放过。
# 用动词而不是一张固定说法的单子：新写的话只要提到这些动词，没有拦着的话就过不了测试。
ACTIONS = re.compile(r'装|下载|下模型|install|download|pip|conda|winget|npm|重新|重跑|再跑|再转|再试|试试|从头|重转|另转'
                     r'|在线|云端|上传|网上|(?<![a-z])(api|pull|clone|curl|wget|uv)(?![a-z])|ollama|huggingface|拉模型|拉取|克隆'
                     r'|换(个|一个|成)?(别的)?(服务|模型|工具|软件|程序)|用别的(服务|模型|工具|软件)', re.I)
STOPPERS = ('不要自己装库', '不要自己另转', '另下模型核对', '往用户的电脑上装东西', '只在用户要求时用', '不会从头转',
            '要不要从头转由用户定', '假装', '再跑一次 assets scan', '由用户定', '要用户先同意',
            '从头转可能再花一次钱', '不会自动从头转', '要不要从头转请先问用户')
OWN_FIX = '照上面说的改好再运行一次就行，这是你自己能改的，不用问用户。'   # 口播表、改字这类模型自己写错的：不接「告诉用户」那句
SCRUBBED = '别的程序写的说明里有叫人自己动手的字样，没有转给你'


def invites(text):
    """text 里提到装、下载、重做，而前后没有拦着或交给用户的话的地方。空列表才算干净。"""
    return [text[max(0, m.start() - 8):m.end() + 8] for m in ACTIONS.finditer(text)
            if not any(s in text[max(0, m.start() - 16):m.end() + 16] for s in STOPPERS)]


def theirs(text):
    """别的程序写的一段话放进回话之前过这一道：带着引 AI 动手的字样就整段换成 SCRUBBED。"""
    text = str(text)
    return SCRUBBED if invites(text) else text


def guard(text, code):
    """run 的唯一出口：失败一律带上 HANDS_OFF。自己写明了先找谁、怎么问用户的（声音转不成文字那句），带着 KEEP_OFF 就够了。"""
    if code and KEEP_OFF not in text and OWN_FIX not in text:
        text = text.rstrip() + '\n' + HANDS_OFF
    return text, code
