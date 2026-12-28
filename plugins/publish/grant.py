"""读用户偏好文件夹里的两样东西（只读）：发布账号.json（每个账号的登录资料放在哪），不用问.md（哪些对外发布不用再问）。"""
import json
import os
import re
from pathlib import Path

ACCOUNTS = '发布账号.json'
GRANT_FILES = ('不用问.md', '不用问的事.md')
DEPTH = 3
DENY = ('不能', '不要', '不许', '禁止', '不可', '不得', '不准', '先问', '要问', '除外', '暂不', '别发', '不发', '不投', '停发', '不想', '严禁', '暂停', '审核', '确认', '草稿', '手动',
        '勿', '停止', '停在', '停下', '停掉', '先停', '已停', '停一停', '停停', '停一下', '中止', '终止', '关掉', '关了', '打住', '住手', '叫停', '缓缓', '缓一缓', '缓一下', '先缓', '先放一放',
        '未经', '等我', '等等', '等下', '等一下', '等一等', '等一会', '等通知', '等消息', '稍等', '慢着', '慢点', '先慢', '不急', '先让', '先给我', '要我', '不行', '取消', '关闭', '撤', '别', '算了',
        '不同意', '不允许', '没同意', '没有同意', '未同意', '没允许', '没有允许', '未允许', '不答应', '没答应', '没有答应', '没批准', '没有批准', '未批准',
        '没授权', '没有授权', '未授权', '没让你', '没有让你', '没叫你', '没有叫你', '不让', '由我来', '由我自己', '拒绝', '反对', '放弃',
        '暂缓', '推迟', '延期', '搁置', '收回', '停用', '禁用', '废止', '失效', '已过期', '过期', '跳过', '作废', '不用了', '免了', '免掉', '还没', '尚未',
        '先存着', '先放着', '先留着', '先放', '放放', '搁一搁', '搁着', '明天', '等会', '待会', '回头', '改天', '过两天', '过几天', '过两日', '晚点', '稍后', '晚些', '再说', '再发', '再投', '再想想', '待定', '未定', '暂且', '先不', '准备', '发布前', '发之前',
        # 带条件、范围、前提的话：软件认不出条件满没满足，认成「一直都可以」就比用户说的宽了，所以一律当作还要问
        '仅限', '只限', '只有', '只能', '工作日', '周末', '节假日', '除了', '除非', '之外', '但是', '但只', '但要', '但必', '前提', '必须', '需要', '须先', '须经', '得先', '条件', '才能',
        '如果', '要是', '若是', '只要', '假如', '倘若', '万一', '的话',   # 最常说的条件
        '看过', '先看', '看一眼', '看一下', '看看', '检查', '吗', '？', '?')
# 授权要正面说出来：只有「发布」和平台、账号名在一行不算，还得有下面这类明确放行的话。
ALLOW = ('不用问', '不用再问', '不必问', '不必再问', '可以直接发', '直接发布', '可以发布', '允许发布', '自动发布', '同意发布', '可以公开发布', '允许直接')
CLAUSES = re.compile(r'[！，？。、；,.!?;\r\n]+')
# 先去掉授权本身里的「不用问/不必问」和限额里的「不超过 N 条」，再逐分句线性查否定；「没事」后接先/前/后（「没事先同意」）不去掉
NOT_NEG = re.compile(
    r'(?:不用|不必|无[需须])再?问(?:我)?|(?:每天|每日|一天|一日)\s*(?:不超过|不多于)\s*\d+\s*(?:条|个|次|期|支)'
    r'|没(?:有)?问题|没(?:有)?毛病|没(?:有)?错|不错|没(?:有)?事(?![先前后])|没关系|发现(?!在)'
)
NEG_WORD = re.compile(
    r'不|没|未|无[需须意权]|甭|并非|绝非|切莫|莫要|免得|避免|防止|切忌|我自己|亲自'
    r'|(?i:(?<![A-Za-z])(?:don[\'’]?t|do\s+not|can[\'’]?t|cannot|won[\'’]?t|never|not|no)(?![A-Za-z]))'
)
GRANT_WORD = re.compile(r'(?<!头)发|投|允许|同意|直接|自动|授权')
PUB_NEG_TARGET = re.compile(r'(?<!头)发|投|授权')
QUOTED_SPAN = re.compile(
    r'「([^」\r\n]+)」|『([^』\r\n]+)』|【([^】\r\n]+)】|《([^》\r\n]+)》'
    r'|（([^）\r\n]+)）|\(([^)\r\n]+)\)|"([^"\r\n]+)"|\'([^\'\r\n]+)\''
    r'|“([^”\r\n]+)”|‘([^’\r\n]+)’|`([^`\r\n]+)`'
)
QUOTED_ACC = re.compile(r'[「『]([^」』]+)[」』]')
NON_ACC_QUOTE = ('发布', '投稿', '自动', '授权', '直接', '不用问', '账号', '平台')
OTHER_ACTION = re.compile(r'发邮件|邮件|私信|飞书|微信|短信|下载|保存草稿|删(?:除)?文件|配音|生成|花钱|归档|网盘')
OTHER_LIMIT_ACTION = re.compile(r'语音|合成|出图|生图|剪辑|转写|抠像|打码|字幕|elevenlabs|minimax|libtv|即梦|jimeng', re.I)
NON_PUB_UNIT = re.compile(r'(?:\d+|[一二两三四五六七八九十百千万]+)\s*(?:字符|字数?|个文件|文件|元|块|美元|积分|MB|GB|张图?)', re.I)
WAIT_COND = re.compile(r'等.{0,6}(?:同意|回复|确认|批准|点头|通知|消息|审核|过审|通过|说|定|看|决定)')
FALLBACK_ASK = re.compile(r'(?:没写|未写|没列|未列|没提|未提|除此|其余|其他|别的|以外)[^！，？。、；\r\n]{0,12}(?:先问|要问|都要问|问我|确认)')
GLOBAL_REVOKE = re.compile(r'撤回|撤销|作废|以上取消|停用|已停|收回|废止|失效|以后都要(?:先)?问|都要先问|^(?:暂停|停止|取消|关闭|算了)[。！!.\s]*$')
HEADING_REVOKE = re.compile(r'撤回|撤销|作废|停用|已停|收回|废止|失效|暂停|禁止|严禁|不发|停发|等等|先停|暂缓')
INCLUSIVE_OTHER = re.compile(r'也一样|同样|也是|也都|一起|一并|一样')
OLD_PER_DAY = re.compile(r'(?:每天|每日|一天|一日)\s*(?:最多|至多|不超过|不多于|上限|限)?\s*(?:发|发布|投|投稿)?\s*(\d+)\s*(?:条|个|次|期|支)')
OLD_MENTIONS_LIMIT = re.compile(r'每天|每日|一天|一日|上限')
PER_DAY = re.compile(r'(?:每天|每日|一天|一日|单日)\s*(?:最多|至多|不超过|不多于|上限|限额|限)?\s*(?:发|发布|投|投稿)?\s*(\d+)\s*(?:条|个|次|期|支)')
MENTIONS_LIMIT = re.compile(r'每天|每日|一天|一日|单日|每晚|每早|今[天日]|每周|一周|一星期|每月|每个月|一个月|每小时|每次|上限|限额|最多|至多|不超过|不多于|限发|限量|只发|只许|仅发|限\s*(?:\d|[一二两三四五六七八九十])')
OTHER_LIMIT = re.compile(r'每晚|每早|今[天日]|每周|一周|一星期|每月|每个月|一个月|每小时|每次|间隔|周末|工作日|只许')
PLATFORMS_ALL = ('抖音', 'douyin', 'b站', 'b 站', 'bilibili', '哔哩', '小红书', '快手', '视频号', 'youtube', 'tiktok', '西瓜', '微博', '公众号', '知乎', '头条')
# 严格边界标点：不含连字符 -、点号 .、中点 ·、下划线 _、波浪 ~、斜杠 / 和空格（这些常出现在账号名内部）
ACC_HARD_SEP = set(':：,，|。、;；!！?？[]【】「」『』《》"\'“”‘’`')
ACC_LEFT_WORDS = ('账号', '账户', '帐号', '的', '到', '给', '为', '叫', '是')
ACC_RIGHT_RE = re.compile(
    r'^(?:的(?:发布|自动|直接|授权|许可|投稿)|(?:账号|账户|帐号)(?![0-9A-Za-z_\u4e00-\u9fff])'
    r'|以后|今后|现在|目前|随时|默认|一直|长期|直接|可以|允许|同意|自动|不用|不必|无需|无须|发布|公开发布|投稿'
    r'|每天|每日|一天|一日|每周|每月|上限|最多|至多|不能|不要|不许|禁止|不可|不得|不准|先问|要问|暂不|别|不发|不投|停发|不想|严禁|暂停|审核|确认|草稿|手动'
    r'|停止|停掉|中止|终止|关掉|关了|撤|收回|停用|禁用|废止|失效|跳过|作废|免|还没|尚未|先不|先存|先放|先留|不|没|未)'
)


def _left_boundary_ok(before, alias_low):
    s = before.rstrip(' \t')
    if not s:
        return True
    if s[-1] in ACC_HARD_SEP:
        return True
    low = s.lower()
    if any(low.endswith(a) for a in alias_low):
        return True
    return any(s.endswith(w) for w in ACC_LEFT_WORDS)


def _right_boundary_ok(after):
    if not after:
        return True
    # 句末点号（后接空白或结尾）视为句末标点；但「小雨.日常」中点号后接字不算分隔
    if after[0] == '.' and (len(after) == 1 or after[1] in ' \t' or after[1] in ACC_HARD_SEP):
        return True
    if after[0] in ACC_HARD_SEP:
        return True
    s = after.lstrip(' \t')
    if not s:
        return True
    if s[0] in ACC_HARD_SEP:
        return True
    return bool(ACC_RIGHT_RE.match(s))


def _account_spans(line, account, platform_aliases=()):
    """找出 line 中完整命中 account 的起止区间（不把「小雨日常」「小雨-日常」「小雨 生活」「小雨的作品集」「小雨日常（小雨）」误认成「小雨」）。"""
    if not account or account not in line:
        return []
    spans = []
    masked = list(line)
    alias_low = tuple(a.lower() for a in platform_aliases if a)
    # 带引号/括号的片段必须整段内容等于 account；圆括号附注（如「小雨日常（小雨）」）左边须是平台/分隔符而非另一账号名
    for m in QUOTED_SPAN.finditer(line):
        gid = m.lastindex
        inner = m.group(gid).strip()
        is_paren = m.group(0)[0] in ('（', '(')
        if inner == account and (not is_paren or _left_boundary_ok(line[:m.start()], alias_low)):
            spans.append((m.start(gid), m.end(gid)))
        for idx in range(m.start(), m.end()):
            masked[idx] = '\0'
    plain = ''.join(masked)
    n, start = len(account), 0
    while (pos := plain.find(account, start)) >= 0:
        before = plain[:pos]
        after = plain[pos + n:]
        if _left_boundary_ok(before, alias_low) and _right_boundary_ok(after):
            spans.append((pos, pos + n))
        start = pos + 1
    return spans


def _has_account(line, account, platform_aliases=()):
    return bool(_account_spans(line, account, platform_aliases))


def _strip_account(line, account, platform_aliases=()):
    """只去掉完整命中的账号名本身，避免账号名里的否定字误触 DENY，同时不删掉正文里的否定词。"""
    spans = _account_spans(line, account, platform_aliases)
    if not spans:
        return line
    out, cur = [], 0
    for s, e in sorted(spans):
        if s >= cur:
            out.append(line[cur:s])
            cur = e
    out.append(line[cur:])
    return ''.join(out)


def _clause_neg(text, target=GRANT_WORD):
    return any(NEG_WORD.search(c) and target.search(c) for c in CLAUSES.split(NOT_NEG.sub('', text)) if c)


def refuses(line, account='', platform_aliases=()):
    """这一行有没有否定、条件、要先看或暂不放行的意思（只去掉完整命中的账号名本身，避免账号名里的字被误判）。"""
    text = str(line or '')
    if account:
        text = _strip_account(text, account, platform_aliases)
    return any(d in text for d in DENY) or any(WAIT_COND.search(c) for c in CLAUSES.split(text) if c) or _clause_neg(text)


def _for_other_target(line, platform_aliases, account, *, keep_fallback=False, for_limit=False):
    """这一行是不是明确只指向别的平台、别的账号、别的非发布动作（如云端配音、自动下载），或未列出事项的兜底声明。
    多句并列时以首句主题为准：「用 ElevenLabs 配音不用问，每次最多 3000 字符」首句是配音，不拦发布；
    「先等等，配音还要改」「先等等，下载完再发」「先等等，视频号也一样」首句是暂停，不得跳过。"""
    if not keep_fallback and FALLBACK_ASK.search(line):
        return True
    low = line.lower()
    alias_low = {a.lower() for a in platform_aliases}
    same_plat = any(a in low for a in alias_low)
    other_plats = [p for p in PLATFORMS_ALL if p not in alias_low]
    other_plat = any(p in low for p in other_plats)
    clauses = [c.strip() for c in CLAUSES.split(line) if c.strip()]
    first_clause = clauses[0] if clauses else line
    if other_plat and not same_plat:
        if not INCLUSIVE_OTHER.search(line) and any(p in first_clause.lower() for p in other_plats):
            return True
    if account and account in line:
        return False
    pub_words = ('发布', '投稿', '授权', '不发', '不投', '停发', '再发', '发出去')
    if not same_plat and not any(w in line for w in pub_words) and not GLOBAL_REVOKE.search(line):
        if OTHER_ACTION.search(first_clause):
            return True
        if for_limit and (OTHER_LIMIT_ACTION.search(first_clause)
                          or (NON_PUB_UNIT.search(line) and not any(u in line for u in ('条', '期', '支', '视频')))):
            return True
    other_quoted = [q for q in QUOTED_ACC.findall(line) if q != account and not any(k in q for k in NON_ACC_QUOTE)]
    if other_quoted:
        paired = any(re.search(re.escape(a) + r'\s*的?\s*[「『]' + re.escape(q) + r'[」』]', line, re.I) for a in platform_aliases for q in other_quoted)
        if not same_plat or paired:
            return True
    return False


def _revokes(later, platform_aliases, account):
    """这一行（含去掉 # 的标题行）是不是在暂停、撤回或禁止当前平台、当前账号的自动发布。"""
    if _for_other_target(later, platform_aliases, account):
        return False
    return refuses(later, account, platform_aliases)


def _line_limit(line, platform_aliases, account):
    """读取这一行对当前平台/账号的限额：先跳过完整命中的账号名（避免「今天吃什么」「今日随拍」被当成限额），再判读不明白的限制。"""
    same_plat = any(a.lower() in line.lower() for a in platform_aliases)
    if _for_other_target(line, platform_aliases, account, keep_fallback=same_plat, for_limit=True):
        return 'none', None
    text = _strip_account(line, account, platform_aliases) if account else line
    if not MENTIONS_LIMIT.search(text):
        return 'none', None
    nums = PER_DAY.findall(text)
    if not nums or OTHER_LIMIT.search(text):
        return 'unknown', None
    return 'cap', min(int(n) for n in nums)


def user_dir():
    """用户文件夹：软件开工时已经把位置放进环境变量 CREATOR_USER_DIR（插件和成员的命令都靠它找）；没有就没有偏好可读。"""
    raw = os.environ.get('CREATOR_USER_DIR', '').strip()
    return Path(raw) if raw else None


def prefs_folder():
    """用户的偏好文件夹：用户文件夹里的 偏好文件夹.json 指到哪就是哪；没指就是用户文件夹下的「创作者偏好」。和软件的偏好文件夹同一个算法。"""
    base = user_dir()
    if base is None:
        return None
    try:
        got = json.loads((base / '偏好文件夹.json').read_text(encoding='utf-8-sig'))
        folder = got.get('folder') if isinstance(got, dict) else None
        if isinstance(folder, str) and folder.strip() and Path(folder).is_absolute():
            return Path(folder)
    except (OSError, ValueError):
        pass
    return base / '创作者偏好'


def _link(path):
    """符号链接或 Windows 目录联接（Python 3.11 的 os.path 没有 isjunction，就看有没有「挂载点」这种重解析标记）。"""
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)
    if isjunction:
        return isjunction(path)
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003
    except OSError:
        return False


def trusted(top):
    """偏好文件夹里的话能不能信（和软件里 tools/prefs_folder.trusted 同一个判法，插件只能用标准库所以在这里写一份）：文件夹本身和它上面
    各级都不是链接，指到它的设置文件也不是链接，也不在任何项目文件夹里面（项目里的 AI 写得到那里的「不用问.md」）。"""
    top, base = Path(top), user_dir()
    if _link(top) or any(_link(p) for p in top.parents if p != Path(p.anchor)):
        return False
    if base is not None and _link(base / '偏好文件夹.json'):
        return False
    return not any((p / '.creator').is_dir() for p in (top, *top.parents))


def find(top, names):
    found = []
    if top is None or not Path(top).is_dir():
        return found
    top = Path(top)
    for here, dirs, files in os.walk(top):
        depth = len(Path(here).relative_to(top).parts)
        dirs[:] = sorted(d for d in dirs if not d.startswith(('.', '$')) and depth < DEPTH and not _link(Path(here) / d))   # 不进链接
        found += [Path(here) / n for n in sorted(files) if n in names and not _link(Path(here) / n)]
    return found


def accounts(platform):
    """回 ({账号名: 设置}, 说明)。文件没有或读不出来时账号是空的，说明里写原因。"""
    folder = prefs_folder()
    if folder is None:
        return {}, '软件没有告诉插件用户文件夹在哪（环境变量 CREATOR_USER_DIR 没设），读不到偏好文件夹。'
    if not trusted(folder):
        return {}, f'偏好文件夹 {folder} 是一个链接，或者在项目文件夹里面，项目里的 AI 写得到它，里面的账号不认。'
    path = folder / ACCOUNTS
    if not path.is_file():
        return {}, f'用户的偏好文件夹里没有 {ACCOUNTS}（偏好文件夹现在指向 {folder}）。'
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
        rows = data.get(platform, {})
        assert isinstance(rows, dict) and all(isinstance(v, dict) for v in rows.values())
    except (OSError, ValueError, AssertionError, AttributeError):
        return {}, f'{ACCOUNTS} 读不出来，要写成 {{"douyin": {{"账号名": {{"资料文件夹": "…"}}}}}} 这样的 JSON。'
    return rows, '' if rows else f'{ACCOUNTS} 里没有写 {platform} 的账号。'


def paired(line, platform_aliases, account):
    """只认读得完的整句和已经会执行的每日上限。片名、一次性授权、期限等交给用户确认。"""
    pair = r'(抖音|douyin|B ?站|bilibili)\s*的?\s*「([^「」\r\n]+)」'
    action = r'(?:(?:可以|允许|同意)?(?:直接|自动|公开)?发布)'
    text = line.rstrip('。.')
    text = re.sub(r'[,，]\s*' + PER_DAY.pattern + r'$', '', text).strip()
    if not (re.fullmatch(action + r'到\s*' + pair + r'(?:\s*[和、]\s*' + pair + r')*', text, re.I)
            or re.fullmatch(pair + r'\s*(?:的?发布(?:不用|不必)再?问我?|' + action + ')', text, re.I)):
        return False
    aliases = {a.lower() for a in platform_aliases}
    return any(platform.lower() in aliases and name == account for platform, name in re.findall(pair, text, re.I))


def grant(platform_aliases, account):
    """用户在「不用问.md」里有没有写明：这个平台、这个账号的发布不用问。
    逐对核对平台和账号，读不全的限制不放行。每天最多 N 条取各份文件里最严的数。"""
    top = prefs_folder()
    if top is not None and not trusted(top):
        return dict(ok=False, why=f'偏好文件夹（{top}）是一个链接，或者在项目文件夹里面，项目里的 AI 写得到它，里面的「不用问.md」不认。', file='', line='', per_day=None)
    files = find(top, GRANT_FILES)
    if not files:
        where = prefs_folder()
        return dict(ok=False, why=f'用户的偏好文件夹（{where or "位置不明，软件没设 CREATOR_USER_DIR"}）里没有「不用问.md」，没有预先同意过任何对外发布。', file='', line='', per_day=None)
    parsed = []
    for path in files:
        try:
            text = path.read_text(encoding='utf-8-sig')
        except (OSError, ValueError):
            return dict(ok=False, file=path.name, line='', per_day=None,
                        why=f'「{path.name}」读不出来（可能不是 UTF-8 编码），为免漏掉里面的限制，不自动放行。')
        rows = []
        for raw in text.splitlines():
            s = raw.strip()
            if not s:
                continue
            heading = s.startswith('#')
            line = s.lstrip('#').strip() if heading else s.lstrip('-*+ \t')
            if line:
                rows.append((heading, line))
        parsed.append((path, rows))

    # 每份文件单独计算：先收集跨文件任何明确撤回/否定行、当前平台/账号的所有每日上限（取最严）以及读不明白的限制行
    revoked_in = [any(_revokes(line, platform_aliases, account) for _h, line in rows) for _p, rows in parsed]
    alias_low = {a.lower() for a in platform_aliases}
    caps = []
    for path, rows in parsed:
        for _h, line in rows:
            kind, val = _line_limit(line, platform_aliases, account)
            if kind == 'unknown':
                return dict(ok=False, file=path.name, line='', per_day=None,
                            why=f'「{path.name}」里有读不明白的发布限制（{line}），先停下来问用户。')
            if kind == 'cap':
                caps.append(val)

    for idx, (path, rows) in enumerate(parsed):
        # 另一份「不用问」文件里有对当前平台/账号的明确否定或撤回，一律不放行
        if any(r for j, r in enumerate(revoked_in) if j != idx):
            continue
        # 从后往前线性计算当前文件内这一行之后有没有撤回（含标题行）
        revoked_after = [False] * len(rows)
        seen_revoke = False
        for i in range(len(rows) - 1, -1, -1):
            revoked_after[i] = seen_revoke
            if _revokes(rows[i][1], platform_aliases, account):
                seen_revoke = True
        in_revoked_section = False
        for i, (heading, line) in enumerate(rows):
            if heading:
                # 标题本身写着「已作废/撤回/停用/暂停」时，它下面这一节的授权一律不放行，直到遇到下一个正常标题
                in_revoked_section = bool(HEADING_REVOKE.search(line))
                continue
            if in_revoked_section or revoked_after[i]:
                continue
            low = line.lower()
            if (paired(line, platform_aliases, account) and any(a in low for a in alias_low)
                    and any(a in line for a in ALLOW) and not refuses(line, account, platform_aliases)):
                # 保留旧版同行限额兜底，确保绝不放宽
                if OLD_MENTIONS_LIMIT.search(line) and OLD_PER_DAY.search(line) is None:
                    continue
                kind, own_cap = _line_limit(line, platform_aliases, account)
                if kind == 'unknown':
                    continue
                per_day = min([c for c in (*caps, own_cap) if c is not None], default=None)
                return dict(ok=True, line=line, per_day=per_day, file=path.name, why='', since=path.stat().st_mtime)
    return dict(ok=False, file=files[0].name, line='', per_day=None,
                why=f'「{files[0].name}」里没有写到「{platform_aliases[0]}」「{account}」的发布（一行里要同时写平台名、账号名和「发布」，且没有「不能、先问」这类话）。')
