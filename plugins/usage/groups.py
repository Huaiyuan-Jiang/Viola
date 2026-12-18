"""底座、模型、订阅档位的名字 -> 额度家，以及「零成本」的标注。只做名字对应，不读任何文件，不联网，不写死任何人的账号。

额度家（status 里的 provider）是固定的几个名字：claude、codex、kimi-code、deepseek-official……调用方手里的名字五花八门：
软件里的成员底座叫 claude，订阅档位叫 claude-max，别的工具里可能写成 Claude-Code。名字对不上就会把明明有读数的家
说成「没有该通道的额度快照」，所以先在这里统一。

规则（写死，测试逐条查）：
- 大小写、连字符、下划线、空格不分：claude-code、Claude_Code、claudecode 是同一家。
- 以 claude 开头的名字都是 claude 这一家：Claude Code 一次只登一个账号，软件读到的就是它报的额度。
- anthropic-api 是 API Key 线路，不是 Claude 订阅，不并进来。
- OpenCode：opencode（底座名）、opencode-go 都是 opencode-go。
"""
import re

CLAUDE = 'claude'
FREE_LABEL = '[免费]'
_ALIASES = {'opencode': 'opencode-go', 'opencodego': 'opencode-go'}


def _key(name):
    return re.sub(r'[^0-9a-z一-鿿]', '', str(name or '').lower())


def resolve(name, known=()):
    """名字 -> 额度家名单（总是一家）。以 claude 开头的是 claude；认得的别名返回那一家；已知额度家只差大小写和连字符的返回它本名；
    都不认得就原样返回（调用方照旧说「没有这家」，不猜）。"""
    key = _key(name)
    if key.startswith('claude'):
        return [CLAUDE]
    if key in _ALIASES:
        return [_ALIASES[key]]
    for provider in known:
        if _key(provider) == key:
            return [provider]
    return [str(name)]


def cost_tier(provider, model):
    """零成本标注：只对 OpenCode Go 线路。模型名带 [免费] 或以 -free 结尾，标 free，依据只是名字，不是服务端的账单结论；
    别的模型 unknown，不推断是收费还是免费。别的额度家返回 None（不适用）。"""
    if provider != 'opencode-go':
        return None
    text = str(model or '')
    free = FREE_LABEL in text or bool(re.search(r'(?i)[-_:/ ]free\b\s*$', text.strip()))
    return {'tier': 'free' if free else 'unknown', 'label': FREE_LABEL if free else None, 'basis': 'model_name',
            'note': '按模型名标注，不是服务端的账单结论；没有额度读数，不代表没有限流。'}
