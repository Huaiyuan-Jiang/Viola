"""记忆和知识沉淀确认。不改核心：install() 由 tools/runtime_boot.py 在开工前装上，给核心的几处换上新做法。

存在哪：都在用户目录（core.bases.base.user_dir），不进项目。
- 用户偏好.md：正式记忆，按「## 画幅」这样的小标题分组，每条一行「- 」开头，记事本能改。老档案没有小标题，读出来算「其他」。
- 待确认偏好.json：核心原来的待确认池，多了 topic、said、card、replaces、measured 几个字段和 cards（每张确认卡的项目名、总结、状态）。
- 记忆设置.json：{"auto": true}，做完视频自动总结开不开（默认开）。
项目里只有 .creator/记忆/：提议/（成员用 memory remember 交的条目，下一件活结束时收走）、上次总结.json（只有消息编号）。记忆原文不进项目记录。

什么时候总结：Viola 做完一件用户派的活、交了成片或交付文件；或者用户在剪辑页自己导出了整片（窗口调 wrap）。上次总结以后用户没再说话就不总结。
谁总结：软件给 Viola 派一件内部活，它用 memory remember 交条目、回一两句总结；软件另外从这件活的导出记录读出画幅和响度，挂在卡上（默认不勾）。
用户说过「记住」「以后都」这类话的条目直接记住，卡上标「你说过」，可以撤；和已记的说法相反的不直接记，卡上问用户留哪条；其余的等用户在卡上勾了才记。

给其他模块用的接口：recall(topic) 返回用户对这一类最新的几条记忆原文（新的在前），没有就是空列表。预设插件（plugins/preset）填默认值前调一下，有就以记忆为准。
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import types
import unicodedata
from pathlib import Path

from core import events
from tools import scoped_memory as scoped

TOPICS = ('画幅', '字幕', '声音', '节奏', '交付', '其他')
SETTING = '记忆设置.json'
PARAMS, PRESET_FILE = '记忆参数.json', '预设记忆.json'   # 能对上预设参数的记忆：{原文: {参数: 值}}；给预设插件读的 {"全部": {参数: 值}}
PRESET_ENV = 'CREATOR_PRESET_MEMORY'
PROPOSED = ('记忆', '提议')
LAST = ('记忆', '上次总结.json')
MOST_CHARS = 1500
CHECKING = ('CREATOR_SMOKE', 'CREATOR_HIDDEN', 'CREATOR_CHECK_DIR', 'CREATOR_FAKE_ONLY')
DELIVERED = {'.mp4', '.mov', '.mkv', '.webm', '.m4v', '.wav', '.mp3', '.m4a', '.aac', '.flac', '.srt', '.docx', '.pdf', '.zip', '.xml', '.xlsx'}
SECRET = re.compile(
    r'(?i)\b(?:sk|ark|pk|rk|ghp|gho|ghs|glpat|xox[abp])[-_][A-Za-z0-9_-]{8,}'
    r'|\bAKIA[0-9A-Z]{12,}|\bAIza[0-9A-Za-z_-]{20,}|bearer\s+[A-Za-z0-9._~+/=-]{8,}'
    r'|(?:api[_-]?key|access[_-]?key|token|secret|password|passwd|pwd|cookie|session|auth)\s*[:=：]\s*\S{4,}'
    r'|[?&](?:token|key|sig|signature|auth|code|access_token)=[^&\s]{6,}'
    r'|(?<![A-Za-z0-9])[A-Za-z0-9_\-]{40,}(?![A-Za-z0-9])'
    r'|(?:密码|口令|密钥|验证码|授权码|登录码|账号|帐号|账户|cookie|令牌)\s*(?:是|为|[:=：])\s*\S{3,}'
    r'|(?<!\d)1[3-9]\d{9}(?!\d)'
    r'|[\w.+-]+@[\w-]+\.[\w.]+\S*\s*(?:密码|口令|/|:)')
SECRET_SAID = '这条里像有账号、密码或授权码这类私密信息，记忆里不存这些。删掉后再保存。'
HEAD = ('【用户确认过的记忆】下面是用户确认过的习惯，对所有项目都算：和软件自带的做法、预设的默认值不一样时照这里；'
        '和这个项目的规矩、客户要求、用户这次说的不一样时照后者。照着做就行，不用问，也不用在回话里提。')
WRAP = ('【软件请你做的事，不是用户的话】这一单做完了。区分个人习惯和只在当前范围生效的要求。可记的有画幅、时长、字幕、声音、节奏、交付格式，'
        '用户纠正过你们什么，说过哪些「以后都这样」。别把一次选择当成习惯，不记授权、密钥或账号。'
        '每条运行一次 python {kit}/tool.py memory remember "要记住的话" --topic 类别（类别是 画幅、字幕、声音、节奏、交付、其他 之一）；'
        '限本项目、客户、系列、素材的加 --scope 项目、客户、系列或素材，系列加 --series 名称，素材加 --asset 项目内路径。事实、选择加 --kind 事实或选择。仅明确的个人习惯加 --said。能对上预设参数的再加 --set 参数=值（参数照 preset show 里的叫法，比如 --set 整片响度=-14）；和你开工时那段【用户确认过的记忆】里某条冲突的加 --replaces "旧的那条原文"。已经在记忆里的不要再交，没有值得记的就一条也不交。'
        '最后只用一两句话回这一单做了什么，不提这次总结。')
FAILED = 'Viola 这次没总结出来，下面只列了成片参数，需要的可以直接勾上。'


def memory_mod():
    from core.desk import memory
    return memory


def profile():
    return memory_mod().UserProfile()


def _now():
    return time.strftime('%Y-%m-%d %H:%M:%S')


def _topic(value):
    value = str(value or '').strip()
    return value if value in TOPICS else '其他'


def check_text(text):
    """一条记忆的字：去掉多余空白，空的、太长的、像带了私密信息的都不收。"""
    text = ' '.join(str(text or '').split())
    if not text:
        raise ValueError('这条是空的。')
    most = memory_mod().MOST_TEXT
    if len(text) > most:
        raise ValueError(f'一条最多 {most} 字，这条 {len(text)} 字。拆成几条，或者只写要点。')
    if SECRET.search(text):
        raise ValueError(SECRET_SAID)
    return text


# ---- 正式记忆：按类分组的 用户偏好.md

def groups(p=None, sure=False):
    """[(类别, 原样一行去掉「- 」)]，按文件里的先后。没有小标题的算「其他」。sure：读了还要写回去的用，文件在却读不到就报错，不当成一条也没有（不然一写就把原来的全盖掉）。"""
    p = p or profile()
    try:
        text = events.patiently(lambda: p.file.read_text(encoding='utf-8-sig')) if sure else p.file.read_text(encoding='utf-8-sig')
    except OSError as error:
        if sure and not isinstance(error, FileNotFoundError):
            raise ValueError('记忆文件正被别的程序占着，这次没有改。关掉它再试。') from None
        return []
    topic, out = '其他', []
    for line in text.splitlines():
        if (m := re.match(r'^\s*#{2,}\s*(.+?)\s*$', line)):
            topic = _topic(m.group(1))
        elif (m := re.match(r'^\s*[-*]\s+(.+)$', line)) and m.group(1).strip():
            out.append((topic, m.group(1).strip()))
    return out


def _put(path, text, sync=True):
    """整份换上：先写到旁边、落了盘再换名字，断在哪一步原来那份都完整；别的窗口正开着就多等几秒。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f'{path.name}.{os.getpid()}.{threading.get_ident()}.part')
    try:
        with open(part, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
            if sync:
                f.flush()
                os.fsync(f.fileno())
        events.patiently(lambda: os.replace(part, path))
    finally:
        part.unlink(missing_ok=True)


def _save(p, pool):
    _put(p.pool_file, json.dumps(pool, ensure_ascii=False, indent=1))


def _write(p, rows):
    body = ['# 用户偏好', '这份档案存在本机用户目录里，不属于任何项目。只有用户点过头的条目才会写进来，也可以直接用记事本改。', '']
    for topic in TOPICS:
        mine = [t for k, t in rows if k == topic]
        if mine:
            body += [f'## {topic}', *(f'- {t}' for t in mine), '']
    _put(p.file, '\n'.join(body).rstrip('\n') + '\n')
    _sync_params(p, rows)


def _params(p):
    try:
        got = json.loads(events.patiently(lambda: (p.dir / PARAMS).read_text(encoding='utf-8')))
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _sync_params(p, rows, extra=None):
    """预设记忆.json 跟着正式记忆走：只留还在记忆里的条目的参数，按记忆的先后合起来（后记的盖先记的）。"""
    canon = memory_mod()._canon
    have = _params(p)
    have.update(extra or {})
    alive = [canon(t) for _, t in rows]
    have = {k: v for k, v in have.items() if k in alive and isinstance(v, dict)}
    merged = {}
    for text in alive:
        merged.update(have.get(text) or {})
    for a, b in _pairs(rows, have):   # 两条相反的记忆都带的参数：用户还没定留哪条，预设照它自己的默认值，不随便挑一条
        for k in set(have.get(a) or {}) | set(have.get(b) or {}):
            merged.pop(k, None)
    _put(p.dir / PARAMS, json.dumps(have, ensure_ascii=False, indent=1) + '\n')
    _put(p.dir / PRESET_FILE, json.dumps({'全部': merged}, ensure_ascii=False, indent=1) + '\n', sync=False)   # 从上面两份算出来的，丢了能重算


def _set_param(p, text, values, rows):
    if isinstance(values, dict) and values:
        _sync_params(p, rows, {memory_mod()._canon(text): values})


def _same(a, b):
    canon = memory_mod()._canon
    return canon(a) == canon(b)


def _add(p, rows, topic, text, where='', replaces=None):
    rows = [r for r in rows if not (replaces and _same(r[1], replaces)) and not _same(r[1], text)]
    stamp = f'（来自 {where}，{_now()[:10]}）' if where else f'（{_now()[:10]}）'
    rows.append((_topic(topic), text + stamp))
    return rows


def _norm(text):
    """判类别、判矛盾、判「你说过」前先过这一道：全角转半角、英文小写，「−」当减号。"""
    return unicodedata.normalize('NFKC', str(text or '')).lower().replace('−', '-')


def _has(t, word):   # 英文词、数字要整词对上（16:9 不撞 116:90，1:1 不撞 1:15）；中文照子串
    return bool(re.search(rf'(?<![a-z0-9.:]){re.escape(word)}(?![a-z0-9:])', t)) if re.match(r'[a-z0-9]', word) else word in t


KEYWORDS = {'画幅': ('画幅', '横屏', '竖屏', '横版', '竖版', '比例', '分辨率', '16:9', '9:16', '1:1', '4:3', '1080p', '4k', 'landscape', 'portrait', 'vertical', 'aspect'),
            '字幕': ('字幕', '字体', '字号', '大字', '描边', 'subtitle', 'subtitles', 'caption', 'captions', 'font'),
            '声音': ('响度', '音量', 'lufs', '配乐', 'bgm', '降噪', '音效', '人声', '混音', 'loudness', 'volume', 'music'),
            '节奏': ('节奏', '停顿', '气口', '转场', '镜头', '片头', '片尾', '黑场', '时长', 'transition'),
            '交付': ('导出', '交付', '格式', '文件名', '码率', '剪映', '草稿', 'mp4', 'mov', 'export', 'bitrate')}


def guess_topic(text, now):
    """设置里只改了文字、没动类别：哪一类的词最多、而且比现在这一类多，就换到那一类；一样多、一个词也没有，留原类别。"""
    t = _norm(text)
    hits = {k: sum(_has(t, w) for w in v) for k, v in KEYWORDS.items()}
    top = max(hits.values())
    best = [k for k, n in hits.items() if n == top]
    return best[0] if top and len(best) == 1 and top > hits.get(now, 0) else now


# ---- 两条记忆说法相反（矛盾）：同一件事各说各的（横竖、字幕上下、分辨率、响度、帧率），或者一条只比另一条多个「不」
SIDES = (('方向', (('横', r'横屏|横版|横向|landscape|horizontal|(?<![\d.:])(?:16:9|4:3|21:9)(?![\d:])'),
                   ('竖', r'竖屏|竖版|竖向|portrait|vertical|(?<![\d.:])(?:9:16|3:4|4:5)(?![\d:])'),
                   ('方', r'方形|正方|square|(?<![\d.:])1:1(?![\d:])'))),
         ('字幕位置', (('上', r'字幕[^,;。]{0,12}?(?:上方|顶部|顶端|上面|顶上)'), ('下', r'字幕[^,;。]{0,12}?(?:下方|底部|底边|下面|底下)'),
                      ('中', r'字幕[^,;。]{0,12}?(?:正中|中间|居中)'))),
         ('分辨率', (('720', r'720p'), ('1080', r'1080p'), ('2k', r'(?<![a-z0-9])2k(?![a-z0-9])'), ('4k', r'(?<![a-z0-9])4k(?![a-z0-9])'))))
NUMBERS = (('响度', r'(-\d+(?:\.\d+)?)\s*(?:lufs|lu)\b|响度[^\d,;。-]{0,6}(-\d+(?:\.\d+)?)'), ('帧率', r'(?<![\d.])(\d{2,3})\s*(?:fps|帧)'))
NEG = re.compile(r"不|别|没|无|勿|禁止|don'?t|never|(?<![a-z])(?:no|not)(?![a-z])")


# 成员常把「取代之前的 16:9 横屏」写进新的一条里：括号里那半句说的是旧的，判两边各说什么时不算它
REPLACED = re.compile(r'[（(][^（）()]*?(?:取代|代替|替换|换掉|替掉)[^（）()]*[)）]|(?:取代|代替|替换|换掉|替掉)(?:之前|原来|以前|先前)?的?[^,;，；。]*')


def _facets(text):
    t, out = REPLACED.sub(' ', _norm(text)), {}
    for slot, sides in SIDES:
        got = {v for v, pat in sides if re.search(pat, t)}
        if got:
            out[slot] = got
    for c in re.split(r'[,;。!?\n]', t):   # 按小句认说的是哪段：配乐、片尾片头的响度和整片响度是几件事（「成片 -14，片尾 -20」各归各）
        scope = '配乐' if re.search(r'bgm|配乐|音乐|music', c) else '片段' if PART.search(c) else ''
        for slot, pat in NUMBERS:
            got = {float(next(g for g in m.groups() if g)) for m in re.finditer(pat, c)}
            if got:
                out[slot + scope] = out.get(slot + scope, set()) | got
    return out


PART = re.compile(r'片尾|片头|开头|结尾|开场|收尾|片中|中段|这一?段|某段|outro|intro')


def clash(a, b, set_a=None, set_b=None):
    """a、b 两条说法相反吗。拿不准算不矛盾（矛盾才拦着用户选，误拦比漏拦烦人）。"""
    if _same(a, b):
        return False
    fa, fb = _facets(a), _facets(b)
    if any(not fa[k] & fb[k] for k in fa.keys() & fb.keys()):
        return True
    if isinstance(set_a, dict) and isinstance(set_b, dict) and any(k in set_b and str(set_a[k]) != str(set_b[k]) for k in set_a):
        return True
    if bool(NEG.search(_norm(a))) != bool(NEG.search(_norm(b))):   # 「片尾留黑场」和「片尾不留黑场」
        ta, tb = _tokens(a), _tokens(b)
        return len(ta) >= 4 and len(ta & tb) / len(ta | tb) >= 0.6
    return False


def _clashes(text, rows, params, set_=None, replaces=None):
    """正式记忆里和这一条相反的（原文，去掉来源），成员标了 --replaces 的那条也算。"""
    canon = memory_mod()._canon
    out = []
    for _, t in rows:
        c = canon(t)
        if c not in out and (replaces and _same(c, replaces) or clash(text, c, set_, params.get(c))):
            out.append(c)
    return out


def _pairs(rows, params):
    """正式记忆里已经互相矛盾的：[(先记的, 后记的)]。用户用记事本改出来的、老档案里的都可能有。"""
    canon = memory_mod()._canon
    texts = [canon(t) for _, t in rows]
    return [(a, b) for j, b in enumerate(texts) for a in texts[:j] if clash(a, b, params.get(a), params.get(b))]


CLASH_SAID = '有 {n} 条和原来记的冲突，先选留哪条。'


RATIO = re.compile(r'(?<![\d.:])(\d{1,2}:\d{1,2})(?![\d:])')
ASPECTS = {'16:9', '9:16', '4:3', '3:4', '1:1', '21:9', '9:21', '4:5', '5:4', '3:2', '2:3', '2:1', '1:2'}   # 01:30、2:30 这种是时长，不是画幅
REREAD = {'整片响度': lambda t: _facets(t).get('响度'), 'loudness_lufs': lambda t: _facets(t).get('响度'),
          '画幅': lambda t: {r for r in RATIO.findall(t) if r in ASPECTS}}


def _written(t, v):
    """值 v 在（_norm 过的）字 t 里整个写着：-14 不算写在 -14.8、14 里，16:9 不算写在 116:90 里。"""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        n = f'{v:g}'
        before = r'(?<![\d.])' if n.startswith('-') else r'(?<![\d.-])'
        return bool(re.search(before + re.escape(n) + r'(?!\.?\d)', t))
    return _has(t, _norm(v))


def _kept_params(values, text):
    """改了字以后预设参数跟着新字走（设置里改、卡上改、判「你说过」都用这一套）：响度、画幅从新字里重新读，读出一个就用它，读出几个拿不准就不留；
    别的参数新字里还整个写着那个值才留。都不成就清掉，不然预设会照着用户已经改掉的值做。"""
    if not isinstance(values, dict):
        return None
    t = '。'.join(_new_side(c) for c in re.split(r'[,;。!?\n]', _norm(text)) if not NEG.search(c))   # 「别用 -14」这种带「不」的小句里的数不算，「从 -16 改成 -14」只认 -14
    out = {}
    for k, v in values.items():
        if k in REREAD:   # 响度、画幅：新字里读得出整片的、只有一个才用；读不出（比如改成了片尾响度）不拿旧值顶
            got = REREAD[k](t)
            if got and len(got) == 1:
                new = next(iter(got))
                out[k] = int(new) if isinstance(new, float) and new.is_integer() else new
        elif _written(t, v):
            out[k] = v
    return out or None


# 「把响度从 -16 改成 -14」「把横屏改成竖屏」「把黄色字幕改成白色」：被换掉的旧值。「从现在开始」的「从」不算
FROM = re.compile(r'从(?!现在|今往后|今以后|今天|此)')
OLDVAL = re.compile(r'(?<![\d.])-?\d+(?:\.\d+)?(?::\d+)?\s*(?:lufs|lu|fps|帧|db|%)?|横屏|横版|横向|竖屏|竖版|竖向|方形|正方|landscape|horizontal|portrait|vertical|square')
COLOR = re.compile(r'[红橙黄绿青蓝紫白灰粉金银棕]|黑(?!场)')


def _new_side(c):
    """一小句改成了什么：有「改成」时去掉被换掉的旧值（「从」到「改成」整段；没有「从」就去掉「改成」前面的数和横竖），话题词留着。"""
    change = list(CHANGE.finditer(c))
    if not change:
        return c
    before, after = c[:change[-1].start()], c[change[-1].end():]
    m = FROM.search(before)
    return (before[:m.start()] if m else OLDVAL.sub(' ', before)) + ' ' + after


def edit(old, new, topic=None, keep=None, seen=None):
    """用户在设置里改一条：按去掉来源后的原文认。topic 是用户手选的类别，不给就照新字猜。
    改完和别的条相反：keep 不给就不存，回 {clash: [相反的那几条]} 让用户选；keep='new' 存下、删掉相反的；keep='old' 不改。"""
    new = check_text(new)
    p = profile()
    with p._locked():
        rows, params = groups(p, True), _params(p)
        for i, (k, t) in enumerate(rows):
            if _same(t, old):
                moved = _kept_params(params.get(memory_mod()._canon(t)), new)
                others = [r for j, r in enumerate(rows) if j != i and not _same(r[1], new)]   # 改成和别的条一样：并成一条
                hit = _clashes(new, others, params, moved)
                if hit and (keep != 'new' or seen is not None and hit != seen):
                    return dict(ok=True, kept='old') if keep == 'old' else dict(clash=hit)
                row = (_topic(topic) if topic else guess_topic(new, k), new + (re.search(r'（[^（）]*\d{4}-\d\d-\d\d）$', t) or [''])[0])
                rows = [row if j == i else r for j, r in enumerate(rows) if j == i or r in others and not any(_same(r[1], h) for h in hit)]
                _write(p, rows)
                _set_param(p, new, moved, rows)
                return dict(ok=True)
    raise KeyError('没找到这一条，可能已经删了。')


def remove(text):
    p = profile()
    with p._locked():
        rows = groups(p, True)
        kept = [r for r in rows if not _same(r[1], text)]
        if len(kept) == len(rows):
            raise KeyError('没找到这一条，可能已经删了。')
        _write(p, kept)


def clear():
    """全部清空：记忆和待确认、拒绝过的记录一起清掉。"""
    p = profile()
    with p._locked():
        p.file.unlink(missing_ok=True)
        _save(p, dict(next_id=p._pool(strict=True)['next_id'], items=[], cards={}))
        _sync_params(p, [])


def recall(topic=None):
    """给预设插件和其他模块用：用户对这一类（画幅、字幕、声音、节奏、交付、其他）确认过的记忆原文，新的在前；不写 topic 是全部。"""
    canon = memory_mod()._canon
    return [canon(t) for k, t in reversed(groups()) if topic is None or k == topic]


def preset_memory():
    """给预设插件（plugins/preset）的那份：{"全部": {参数: 值}}，和 CREATOR_PRESET_MEMORY 指的文件内容一样。"""
    try:
        got = json.loads((profile().dir / PRESET_FILE).read_text(encoding='utf-8'))
        return got if isinstance(got, dict) else {'全部': {}}
    except (OSError, ValueError):
        return {'全部': {}}


def render(max_chars=MOST_CHARS):
    """开场里那段记忆：按类分组，放不下时每类先丢最旧的。没有就是空字符串。"""
    canon = memory_mod()._canon
    rows = [(k, canon(t)) for k, t in groups()]
    if not rows:
        return ''
    params = _params(profile())
    drop = 0
    while True:
        keep = rows[drop:]
        lines = [HEAD]
        for topic in TOPICS:
            mine = [t for k, t in keep if k == topic]
            if mine:
                lines.append(f'{topic}：' + ''.join(f'\n- {t}' for t in mine))
        if drop:
            lines.append(f'（还有 {drop} 条旧的没放进来）')
        lines += [f'「{a}」和「{b}」说法相反，用户还没定留哪条：碰到这件事先问用户，别自己挑一条。' for a, b in _pairs(keep, params)]
        text = '\n'.join(lines)
        if len(text) <= max_chars or drop >= len(rows) - 1:
            return text if len(text) <= max_chars else ''
        drop += 1


def fingerprint():
    try:
        return profile().file.read_bytes()
    except OSError:
        return b''


# ---- 设置

def auto():
    from core.bases.base import user_file
    got = user_file(SETTING, {})
    return not (isinstance(got, dict) and got.get('auto') is False)


def set_auto(on):
    memory_mod()._atomic(profile().dir / SETTING, json.dumps(dict(auto=bool(on)), ensure_ascii=False) + '\n')
    return bool(on)


# ---- 确认卡

def _pool(p, strict=True):
    pool = p._pool(strict=strict)
    pool['cards'] = pool.get('cards') if isinstance(pool.get('cards'), dict) else {}
    return pool


def new_card(project, folder, items, summary='', trigger='done', failed=False):
    """建一张确认卡。items: [{text, topic, said, replaces, measured}]。说过的直接记住（可撤），其余待确认；说过的和已记的相反，也等用户选留哪条。
    同一项目还没处理完的旧卡，待确认的条目并进新卡；别的项目的卡上等着的同一条也挪过来。回卡号；一条都没有就不建，回 None。"""
    p = profile()
    with p._locked(30):   # 几个项目同时记就排队，没有人在窗口前等它
        pool, rows, params = _pool(p), groups(p, True), _params(p)
        cid = f'c{pool["next_id"]}'
        moved = 0
        for old_id, card in pool['cards'].items():
            if card.get('folder') == folder and card.get('state') in ('open', 'later'):
                for it in pool['items']:
                    if it.get('card') == old_id and (it['status'] == 'pending' or it.get('kept')):   # 说过、已记住的也跟过去，照样能撤
                        it['card'] = cid
                        moved += 1
                card['state'] = 'merged'
        have = [r[1] for r in rows]
        made = 0
        for raw in items:
            try:
                text = check_text(raw.get('text'))
                if scoped.PAY.search(text):
                    continue
                scope = scoped.scope_for(folder, raw, check_text)
            except (ValueError, OSError, KeyError, TypeError):
                continue
            if scope:
                category = raw.get('kind') or ('事实' if raw.get('measured') else '偏好')
                if not raw.get('requested') and any(i.get('scope') == scope and i.get('kind') == category
                       and i['status'] == 'rejected' and _same(text, i['text']) for i in pool['items']):
                    continue
                prior = next((i for i in pool['items'] if i.get('scope') == scope and i.get('kind') == category
                              and _same(text, i['text']) and i['status'] == 'approved'), None)
                if prior and not scoped.needs_binding(pool, folder, scope):
                    continue
                if any(i.get('scope') == scope and i.get('kind') == category and i.get('card') == cid
                       and _same(text, i['text']) and i['status'] == 'pending' for i in pool['items']):
                    continue
                pool['items'].append(dict(id=pool['next_id'], card=cid, topic=_topic(raw.get('topic')), text=text,
                    source_project=project, proposed_at=_now(), status='pending', said=False, scope=scope,
                    kind=category, measured=bool(raw.get('measured')), origin=scoped.identity(folder)[0],
                    set=_kept_params(raw.get('set'), text) if category == '偏好' else None))
                pool['next_id'] += 1
                made += 1
                continue
            same = next((i for i in pool['items'] if not i.get('scope') and i.get('card') == cid and i['status'] == 'pending' and _same(text, i['text'])), None)
            if same is None:   # 别的项目的卡上还等着确认的同一条：挪到这张新卡上，不两张卡各等一遍、设置里列两遍
                same = next((i for i in pool['items'] if not i.get('scope') and i['status'] == 'pending' and i.get('card') != cid and _same(text, i['text'])
                             and pool['cards'].get(i.get('card'), {}).get('state') in ('open', 'later')), None)
                if same:
                    same['card'] = cid
                    moved += 1
            if same and raw.get('said'):   # 并过来的那条这回知道是用户亲口说的：直接记住，照样能撤；和已记的相反就等用户选
                same['said'] = True
                if not _clashes(same['text'], rows, params, same.get('set'), same.get('replaces')):
                    rows = _add(p, rows, same['topic'], same['text'], project)
                    same.update(status='approved', kept=True)
                made += 1
                continue
            if same or any(_same(text, h) for h in have) or not raw.get('said') and any(_same(text, i['text']) and not i.get('scope') and i['status'] == 'rejected' for i in pool['items']):
                continue   # 不记过的不再提；用户后来亲口说要记，照样提
            item = dict(id=pool['next_id'], text=text, topic=_topic(raw.get('topic')), said=bool(raw.get('said')), card=cid,
                        replaces=str(raw['replaces']) if raw.get('replaces') else None, measured=bool(raw.get('measured')),
                        set=raw['set'] if isinstance(raw.get('set'), dict) and raw['set'] else None,
                        source_project=project, proposed_at=_now(), status='pending')
            pool['next_id'] += 1
            if item['said'] and not _clashes(text, rows, params, item['set'], item['replaces']):
                rows = _add(p, rows, item['topic'], text, project)
                item.update(status='approved', kept=True)
                have.append(text)   # 同一批里成员又交了一遍同一条：不再出第二行
            pool['items'].append(item)
            made += 1
        if not made and not moved:
            _save(p, pool)
            return None
        pool['next_id'] += 1
        pool['cards'][cid] = dict(project=project, folder=folder, at=_now(), trigger=trigger, summary=str(summary or '').strip()[:300],
                                  failed=bool(failed), state='open')
        if any(i.get('card') == cid and i.get('kept') for i in pool['items']):
            _write(p, rows)
            for i in pool['items']:
                if i.get('card') == cid and i.get('kept'):
                    _set_param(p, i['text'], i.get('set'), rows)
        _save(p, pool)
        return cid


def _conflicts(pool, it, rows, params, text=None):
    text = text or it['text']
    if not it.get('scope'):
        return _clashes(text, rows, params, it.get('set'), it.get('replaces'))
    if it.get('kind') != '偏好':
        return []
    return [old['text'] for old in scoped.conflict(pool['items'], it['scope'], it['id'])
            if clash(text, old['text'], it.get('set'), old.get('set'))]


def scope_items(work, assets=()):
    return scoped.applicable(_pool(profile(), strict=False), work, assets)


def scoped_layers(work, assets=()):
    layers = []
    # 多份素材各自的要求只作有标注的提示，不让一份文件的参数统管整件活。
    for item in scope_items(work, assets if len(set(assets)) == 1 else ()):
        if item.get('kind') == '偏好' and item.get('set'):
            layers.append((item['scope']['kind'] + '记下的偏好', {'全部': item['set']}))
    return layers


def scoped_rules(home, info, assets=(), *, asset_only=False):
    """只向当前项目提供有效记忆，和全局用户偏好一样不写进用户发言。"""
    items = scope_items(Path(home).parent, assets)
    if asset_only:
        items = [i for i in items if i['scope']['kind'] == '素材']
    if not items:
        return ''
    lines = ['【范围记忆】只采用与当前任务相关的条目。项目优先于系列，系列优先于客户，本次要求优先。素材条目只适用对应文件。事实需核对版本，以前的选择仅供参考，任何记忆均不代表授权。']
    for item in reversed(items):
        line = f'{item["scope"]["label"]} · {item["kind"]}。{item["text"]}'
        if sum(map(len, lines)) + len(line) > MOST_CHARS:
            break
        lines.append(line)
    return '\n'.join(lines)


def change_scoped(item_id, old, text=None, topic=None):
    p = profile()
    with p._locked():
        pool = _pool(p)
        it = next((i for i in pool['items'] if i.get('scope') and i['status'] == 'approved'
                   and i['id'] == item_id and i['text'] == old), None)
        if not it:
            raise ValueError('这条记忆已经变了，请刷新后再操作。')
        if text is None:
            pool['items'].remove(it)
        else:
            value = check_text(text)
            if scoped.PAY.search(value):
                raise ValueError('不能把付款授权保存为习惯。')
            new = dict(it, text=value, topic=_topic(topic or it['topic']), set=_kept_params(it.get('set'), value))
            if _conflicts(pool, new, [], {}):
                raise ValueError('和同一范围里已有的偏好冲突，请先修改原来的偏好。')
            it.update(new)
        _save(p, pool)
    return dict(ok=True)


def cards(folder=None, states=('open', 'later')):
    """窗口要画的卡：[{id, project, at, summary, failed, state, items:[{id, text, topic, said, measured, replaces, status, clash}]}]，新的在后。
    clash：还没记的条目和已记的哪几条说法相反（原文），用户要在卡上选留哪条。"""
    p = profile()
    pool = _pool(p, strict=False)
    rows, params, out = None, None, []
    for cid, card in pool['cards'].items():
        if card.get('state') not in states or folder and card.get('folder') != folder:
            continue
        items = [{k: i.get(k) for k in ('id', 'text', 'topic', 'said', 'measured', 'replaces', 'status', 'set', 'kind', 'scope')}
                 for i in pool['items'] if i.get('card') == cid and (i['status'] == 'pending' or i.get('kept'))]
        for i in items:
            if rows is None:
                rows, params = groups(p), _params(p)
            i['clash'] = [] if i['status'] != 'pending' else _conflicts(pool, i, rows, params)
            if i.get('scope'):
                i['scope'] = i['scope']['label']
        if items:
            out.append(dict(id=cid, **{k: card.get(k) for k in ('project', 'at', 'summary', 'failed', 'state')}, items=items))
    return out


def confirm(cid, keep, replace=(), seen=None):
    """用户在卡上按「记住勾上的」。keep: {条目编号: 改过的字或 None}，没在 keep 里的都不记。回 {kept, dropped}。
    replace：和已记的相反、用户选了「留这条」的条目编号，记它时删掉相反的旧条；勾了但没选的不存，回一句让用户先选。"""
    keep = {int(k): v for k, v in (keep or {}).items()}
    replace = {int(k) for k in replace or ()}
    for v in keep.values():
        if v is not None:
            check_text(v)
    p = profile()
    with p._locked():
        pool, rows, params = _pool(p), groups(p, True), _params(p)
        card = pool['cards'].get(cid)
        if not card:
            raise KeyError('这张卡已经没有了。')
        mine = [it for it in pool['items'] if it.get('card') == cid and (it['status'] == 'pending' or it.get('kept'))]
        for it in mine:   # 卡上改了字：参数照新字重算（和设置里改一样），别再用成员原来交的值
            if keep.get(it['id']) and check_text(keep[it['id']]) != it['text']:
                it['set'] = _kept_params(it.get('set'), keep[it['id']])
        open_ = sum(1 for it in mine if it['id'] in keep and not it.get('kept') and it['id'] not in replace
                    and _conflicts(pool, it, rows, params, keep[it['id']] or it['text']))
        if open_:
            raise ValueError(CLASH_SAID.format(n=open_))
        kept = dropped = 0
        for it in mine:
            if it['id'] in keep:
                text = check_text(keep[it['id']]) if keep[it['id']] else it['text']
                topic = it['topic'] if text == it['text'] else guess_topic(text, it['topic'])   # 卡上改了字，类别跟着新字走（和设置里一样）
                if scoped.PAY.search(text):
                    raise ValueError('不能把付款授权保存为习惯。')
                if it.get('scope'):
                    scoped.bind(pool, card['folder'], it)
                    if any(i['status'] == 'approved' and i.get('scope') == it['scope'] and i.get('kind') == it['kind']
                           and _same(i['text'], text) for i in pool['items']):
                        it.update(status='merged', kept=False)
                        kept += 1
                        continue
                    hit = _conflicts(pool, it, rows, params, text)
                    if hit and (it['id'] not in replace or seen is not None and hit != seen.get(str(it['id']))):
                        raise ValueError(CLASH_SAID.format(n=1))
                    for old in scoped.conflict(pool['items'], it['scope'], it['id']):
                        if old['text'] in hit:
                            old.update(status='rejected', kept=False)
                elif it.get('kept'):
                    if text != it['text']:
                        rows = [r for r in rows if not _same(r[1], it['text'])]
                        rows = _add(p, rows, topic, text, it.get('source_project'))
                else:
                    hit = _clashes(text, rows, params, it.get('set'), it.get('replaces'))
                    if hit and (it['id'] not in replace or seen is not None and hit != seen.get(str(it['id']))):   # 同一张卡上前一条刚记下、和这条相反
                        raise ValueError(CLASH_SAID.format(n=1))
                    rows = _add(p, [r for r in rows if not any(_same(r[1], h) for h in hit)], topic, text, it.get('source_project'))
                it.update(text=text, topic=topic, status='approved', kept=False)
                kept += 1
            else:
                if it.get('kept'):
                    rows = [r for r in rows if not _same(r[1], it['text'])]
                it.update(status='rejected', kept=False)
                dropped += 1
        card['state'] = 'done'
        _write(p, rows)
        for it in pool['items']:
            if not it.get('scope') and it.get('card') == cid and it['status'] == 'approved':
                _set_param(p, it['text'], it.get('set'), rows)
        _save(p, pool)
        return dict(kept=kept, dropped=dropped)


def later(cid):
    p = profile()
    with p._locked():
        pool = _pool(p)
        if cid in pool['cards'] and pool['cards'][cid].get('state') == 'open':
            pool['cards'][cid]['state'] = 'later'
            _save(p, pool)
    return waiting()   # 和左栏的数同一个算法：只数待确认的，说过已记住的不算


def single(op, item_id, replace=False, seen=None):
    """设置里不属于卡的单条（老的 propose 交的）：记住或不记。和已记的相反时，replace=True（用户选了「留这条」）才记，同时删掉相反的。"""
    p = profile()
    if op == 'approve':
        with p._locked():
            pool, rows = _pool(p), groups(p, True)
            it = next((i for i in pool['items'] if i['id'] == item_id and i['status'] == 'pending'), None)
            if not it:
                raise KeyError('这条已经处理过了。')
            if it.get('scope'):
                raise ValueError('请在原来的确认卡上核对范围。')
            hit = _clashes(it['text'], rows, _params(p), it.get('set'), it.get('replaces'))
            if hit and (not replace or seen is not None and hit != seen):
                raise ValueError(CLASH_SAID.format(n=1))
            rows = _add(p, [r for r in rows if not any(_same(r[1], h) for h in hit)], it.get('topic'), check_text(it['text']), it.get('source_project'))
            it['status'] = 'approved'
            _write(p, rows)
            _set_param(p, it['text'], it.get('set'), rows)
            _save(p, pool)
    else:
        p.reject_preference(item_id)


def listing():
    """设置页要的全部：已记住的（按类；clash 是比它先记、和它相反的几条）、待确认的卡、不属于卡的单条、拒绝过几条、自动总结开没开。"""
    p = profile()
    pool, rows, params = _pool(p, strict=False), groups(p), _params(p)
    canon = memory_mod()._canon
    pairs = _pairs(rows, params)
    return dict(auto=auto(), approved=[dict(topic=k, text=canon(t), clash=[a for a, b in pairs if b == canon(t)]) for k, t in rows] + scoped.approved(pool), cards=cards(),
                single=[dict({k: i.get(k) for k in ('id', 'text', 'topic', 'source_project', 'proposed_at')}, clash=_clashes(i['text'], rows, params, i.get('set'), i.get('replaces')))
                        for i in pool['items'] if i['status'] == 'pending' and not i.get('card')],
                rejected_count=sum(1 for i in pool['items'] if i['status'] == 'rejected'), topics=list(TOPICS))


def waiting():
    return sum(1 for c in cards() for i in c['items'] if i['status'] == 'pending') + len(listing()['single'])


# ---- 项目这一头：成员交的提议、上次总结到哪

def _home(work):
    return Path(work) / '.creator'


def _quarantine(f):
    try:
        f.rename(f.with_suffix(f'.{time.time_ns()}.bad'))
    except OSError:
        pass


def take_proposals(work, seat=None, pending=None, fault=None):
    """收走成员用 memory remember 交在项目里的条目（确认卡写好后再清理），回 [{text, topic, said, replaces, set}]。seat：只收这一位交的（别人的活结束时不抢走它的）。"""
    folder = _home(work).joinpath(*PROPOSED)
    out = []
    try:
        files = sorted(folder.glob('*.json'))
    except OSError:
        return out
    for f in files:
        try:
            row = json.loads(f.read_text(encoding='utf-8'))
            if seat is not None and isinstance(row, dict) and row.get('seat') not in (seat, None):
                continue
            if not isinstance(row, dict) or not isinstance(row.get('text'), str):
                raise ValueError()
        except (OSError, ValueError, RecursionError) as exc:
            if not isinstance(exc, OSError):
                _quarantine(f)
            if fault:
                fault(type(exc).__name__)
            continue
        out.append({k: row[k] for k in ('text', 'topic', 'said', 'replaces', 'set', 'scope', 'series', 'asset', 'kind') if k in row})
        if pending is not None:
            pending.append(f)
    return out


def _received(pending):
    while pending:
        pending.pop().unlink(missing_ok=True)


def _last(work):
    try:
        return int(json.loads(_home(work).joinpath(*LAST).read_text(encoding='utf-8')).get('msg') or 0)
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def _mark(work, msg):
    memory_mod()._atomic(_home(work).joinpath(*LAST), json.dumps(dict(msg=msg, t=_now())) + '\n')


def measured(work, number=None, fields=None):
    """这件活（或窗口导出时给的 fields）里成片的画幅和响度，各成一条「来自成片」的条目。"""
    found = dict(fields or {})
    if not found and number is not None:
        latest = 0
        for box in _home(work).joinpath('scratch').glob('**/cut/*'):
            if not re.fullmatch('[0-9a-f]{8}', box.name):
                continue
            try:
                req = json.loads((box / 'request.json').read_text(encoding='utf-8'))
                res = json.loads((box / 'result.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if not isinstance(req, dict) or not isinstance(res, dict) or req.get('piece') != number or res.get('state') != 'done' or req.get('draft') or req.get('sound'):
                continue
            at = (box / 'result.json').stat().st_mtime
            if at >= latest:
                latest = at
                found = dict(width=res.get('width'), height=res.get('height'), loudness=(res.get('loudness') or {}).get('to') if isinstance(res.get('loudness'), dict) else None)
    out = []
    w, h = found.get('width'), found.get('height')
    if isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0:
        from math import gcd
        g = gcd(w, h)
        shape = '横屏' if w > h else '竖屏' if h > w else '方形'
        out.append(dict(text=f'成片 {w}×{h} {shape}（{w // g}:{h // g}）', topic='画幅', measured=True, set={'画幅': f'{w // g}:{h // g}'}))
    loud = found.get('loudness')
    if isinstance(loud, (int, float)) and -70 < loud < 0:
        out.append(dict(text=f'成片响度 {loud:g} LUFS', topic='声音', measured=True, set={'整片响度': loud}))
    return out


# ---- 台子这一头（装在 Desk 上）

def _owner_ids(desk):
    return [m['id'] for m in desk.msgs if m['sender'] == 'owner']


# 「你说过」：用户原话里，说的是长期要这样（以后都、每次、默认、记住、from now on…），不是这一次、不是问句、不是否定、不是转述别人的话，
# 而且条目的意思大半能在那一小句里找到，才算。成员自己标的 --said 不作数，成员量出来的永远不算。拿不准就不标（不标只是等用户勾，标错会直接记进所有项目）。
LONG = re.compile(r'记住|记下|每一?次|每回|每个(?:视频|片子|项目)|每条|所有的?(?:视频|片子|项目|成片)|一律|统一|永远|始终|总是|一直都?(?:要|用|是|放|加|做)|默认|今后|往后|从今往后'
                  r'|从现在(?:开始|起)|下次(?:也|都|还|开始)|always|from now on|every time|each time|by default|remember|going forward|in the future'
                  r'|^(?:我|我们|咱们|那|那么|然后|另外|还有|对了|嗯|好|好的|ok)?\s*(?:以后|之后)|(?:以后|之后)[^,]{0,12}?(?:都|也|一律|统一|默认|每次|总是|一直|必须|全)')
ONCE = re.compile(r'这次|这一次|这回|本次|这一单|这条视频|这个视频|这个片子|今天|暂时|先这样|只这|仅此|this time|for now|just this once')
HEDGE = re.compile(r'也许|可能|或许|看看|再说|考虑|试试|maybe|perhaps')
ASK = re.compile(r'\?|吗|要不要|是不是|能不能|可不可以|行不行|好不好|对不对|用不用')
REPORT = re.compile(r'(?:客户|甲方|上司|领导|他们|别人|有人|朋友|同事|对方|网友|文档|原文|网上|群里|(?<!其)他|她)[^,]{0,4}?(?:说|讲|写|要求|觉得|提|让|想要)')
QUOTED = re.compile(r'(?:说|讲|写着?|要求)\s*:?\s*["「『“][^"」』”]*["」』”]?')
NOT_LONG = re.compile(r'(?:不|别|不用|不要|不必|不需要|无需|没必要|没)(?:再|要|用)?(?:记住|记下|记|每一?次|每回|一直|总是|都)')
STOP = re.compile(r'从今往后|从现在(?:开始|起)|以后|今后|往后|之后|每一?次|每回|都要|都用|都是|都|也|一律|统一|永远|始终|总是|一直|默认|记住|记下|下次|所有|全部'
                  r'|我们|我的|我|你们|你|咱们|帮我|请|麻烦|一下|不要|不用|不|别|没有|要|用|的|了|把|给|在|成片|视频|片子|就|还|再|吧|呢|啊|这样|做到|做|放|改成|设成|设为|调到|导出|加')
WORD = re.compile(r'-?\d+(?:\.\d+)?(?::\d+)?[a-z%]*|[a-z]+')
EN_STOP = {'and', 'the', 'a', 'an', 'to', 'of', 'use', 'all', 'my', 'i', 'please', 'always', 'from', 'now', 'on', 'every', 'each', 'time', 'by', 'default',
           'remember', 'video', 'videos', 'want', 'going', 'forward', 'in', 'future', 'make', 'be', 'should', 'with'}


def _tokens(text):
    """一句话里有意思的部分：英文词和数字整个算一个，中文按字和相邻两个字算；「以后都要」「成片」这类谁都会说的词不算。"""
    t, out = _norm(text), set()
    for side, pat in SIDES[0][1]:   # 横屏、16:9 说的是一回事：都记成「横」，用户说「以后都用 16:9」，条目写「默认横屏」也对得上
        if re.search(pat, t):
            out.add('§' + side)
            t = re.sub(r'横屏|横版|横向|竖屏|竖版|竖向|方形|正方|landscape|horizontal|portrait|vertical|square', ' ', t)
    out |= {w for w in WORD.findall(t) if w not in EN_STOP}
    for run in re.findall(r'[\u4e00-\u9fff]+', STOP.sub(' ', WORD.sub(' ', t))):
        out.update(run)
        out.update(run[i:i + 2] for i in range(len(run) - 1))
    return out


def _spoken(texts):
    """用户原话里说「以后都这样」的那些小句：[(意思, 有没有「不」)]。句号问号分句，逗号分小句；只有「以后，」这样不带内容的，管到下一小句。"""
    out = []
    for text in texts:
        t = QUOTED.sub(' ', _norm(text))
        t = re.sub(r'(?<!\d)\.|\.(?!\d)', '。', t)   # 半角句号也分句，0.2 这样的小数不算
        for sentence in re.findall(r'[^。!?;\n]+[。!?;\n]*', t):
            if ASK.search(sentence):
                continue
            carry = reported = False
            for c in sentence.split(','):
                c = c.strip(' 。!?;\n')
                if not c:
                    continue
                reported = reported or bool(REPORT.search(c))   # 先点明是谁讲的、再接逗号的转述（比如「某某讲过，以后都用横屏」）：转述人后面这一句剩下的都是别人的话
                long = not (ONCE.search(c) or HEDGE.search(c) or reported or NOT_LONG.search(c)) and bool(carry or LONG.search(c))
                said, old = _tokens(c), set()
                change = list(CHANGE.finditer(c))
                if change:   # 被换掉的旧值不算用户要的，数和横竖只认改成的那个（见 _new_side）
                    before, keep = c[:change[-1].start()], _tokens(c[change[-1].end():])
                    m = FROM.search(before)
                    if m:
                        old = _tokens(before[m.end():]) - keep
                    else:   # 「把响度改成」的响度是说哪件事，不是旧值；只有数、横竖、颜色算旧值
                        old = {w for w in _tokens(before.split('把', 1)[-1]) - keep if w.startswith('§') or NUM.fullmatch(w) or COLOR.search(w)}
                    said = (said | keep) - old
                new = _new_side(c)
                if long and said:
                    out.append((said, bool(NEG.search(c)), _facets(new), set(NUM.findall(new)), old))
                carry = long and not said
    return out


NUM = re.compile(r'(?<![\d.])-?\d+(?:\.\d+)?(?::\d+)?')
CHANGE = re.compile(r'改成|改为|改到|换成|换为|变成|变为|调成|调为|调到|->|→')


def mark_said(items, texts):
    """用户亲口说过的条目标 said，以软件看到的用户原话为准（见上面）。先对数：条目里的数（响度、帧率、秒数…）、横竖都要在用户那一小句里原样有，
    带的参数也要和条目的字对得上；再看意思至少六成在那一小句里，「要」「不要」也对得上，才算。"""
    texts = [str(t) for t in texts]
    spoken = _spoken(texts)
    # 模型可能丢掉输入里的限定词，不能仅凭概括把范围扩大到所有项目。
    local = [s for t in texts for s in re.split(r'[。！？!?；;\n]|[,，]\s*(?=(?:以后|今后|所有|每个|一律|往后))', t) if scoped.LOCAL.search(s)]
    out = []
    for i in items:
        text = _norm(i.get('text'))
        mine, neg, facets, nums = _tokens(text), bool(NEG.search(text)), _facets(text), set(NUM.findall(text))
        ok = (not i.get('measured') and bool(mine) and (not i.get('set') or _kept_params(i['set'], text) == i['set'])
              and any(n == neg and nums <= said_nums and all(k in said_facets and facets[k] <= said_facets[k] for k in facets) and not mine & old
                      and len(mine & said) >= 0.6 * len(mine) for said, n, said_facets, said_nums, old in spoken))
        local_source = any(mine and len(_tokens(line) & mine) >= .5 * len(mine) for line in local)
        scope = i.get('scope')
        if (local_source or scoped.LOCAL.search(text) or i.get('kind') in ('选择', '事实')) and scope in (None, '个人'):
            scope = '项目'
        if scope and scope != '个人':
            # A verified request may reopen a declined suggestion. Scope still requires confirmation.
            out.append(dict(i, scope=scope, said=False, requested=ok))
        else:
            out.append(dict(i, said=ok and not scoped.PAY.search(text)))
    return out


def delivered(result):
    for path in list(result.get('changed') or []) + list(result.get('delivered') or []):
        p = Path(str(path).replace('\\', '/'))
        if p.parts and p.parts[0] == '.creator':   # 草稿区里的试看片（cut export --draft）和中间文件不算交了东西
            continue
        if p.suffix.lower() in DELIVERED or (p.parts and p.parts[0] in ('导出', '交付')):
            return True
    return False


def start_wrap(desk, trigger='done', fields=None):
    """派 Viola 总结这一单。上次总结以后用户没再说话、关了自动总结、自查模式、正在总结：都不派。回是否派了。"""
    if not auto() or any(os.environ.get(k) for k in CHECKING) and not os.environ.get('CREATOR_MEMORY_TEST'):
        return False
    owner = _owner_ids(desk)
    since = _last(desk.work)
    if not owner or owner[-1] <= since or getattr(desk, 'memory_wrap', None):
        return False
    _mark(desk.work, owner[-1])
    text = WRAP.format(kit=desk.kit)   # 已有的记忆它开工时那段里就有：原文不写进项目记录
    desk.memory_wrap = dict(trigger=trigger, fields=fields or {}, since=since, msg=None, project=desk.work.name)
    try:
        m = desk.post('desk', desk.viola, text, ask=True)
    except Exception:
        desk.memory_wrap = None
        raise
    desk.memory_wrap['msg'] = m['id']
    return True


def on_end(desk, seat, number, result):
    """一件活结束以后：收成员交的条目；是总结活就出卡；是用户派的、交了东西的活就派总结。出错不影响活本身。"""
    pending = []
    try:
        wrap = getattr(desk, 'memory_wrap', None)
        taken = take_proposals(desk.work, seat, pending, lambda why: desk.emit(desk.home, 'memory.fault', error=why))
        if wrap and wrap.get('msg') and seat == desk.viola and desk.msgs[wrap['msg'] - 1].get('got') == number:
            desk.memory_wrap = None
            failed = result.get('status') != 'done'
            facts = measured(desk.work, None, wrap['fields']) if wrap['fields'] else []
            for n in sorted({m['got'] for m in desk.msgs if m['sender'] == 'owner' and m['id'] > wrap['since'] and m.get('got')}, reverse=True)[:5]:
                if facts:
                    break
                facts = measured(desk.work, n)   # 这一单最近一次整片导出的画幅和响度
            items = mark_said(taken, [m['text'] for m in desk.msgs if m['sender'] == 'owner' and m['id'] > wrap['since']]) + facts
            cid = new_card(wrap['project'], str(desk.work), items, '' if failed else str(result.get('reply') or '').strip(), wrap['trigger'], failed)
            _received(pending)
            if cid:
                desk.emit(desk.home, 'memory.card', card=cid, count=len(items))   # 只有卡号和条数，原文在用户目录
            return
        if taken:   # 主活里交的：用户在这件活里亲口说了「记住」「以后都」，标了 --said 的照样直接记住（可撤）
            since = _last(desk.work)   # 上次总结以后用户说的都算（「以后都要…」可能是上一轮说的）
            said = [m['text'] for m in desk.msgs if m['sender'] == 'owner' and (m.get('got') == number or m['id'] > since)]
            new_card(desk.work.name, str(desk.work), mark_said(taken, said), '', 'note')
            _received(pending)
        asked = any(m['sender'] == 'owner' and m.get('got') == number for m in desk.msgs)
        if seat == desk.viola and asked and result.get('status') == 'done' and delivered(result):
            start_wrap(desk, 'done')
    except Exception as error:   # 记忆出错不挡活：记一笔给修的人看
        try:
            desk.emit(desk.home, 'memory.fault', error=type(error).__name__)
            if isinstance(error, (TypeError, UnicodeEncodeError)):
                for f in pending:
                    _quarantine(f)
        except Exception:
            pass


class _Memory(types.ModuleType):
    """台子和活用的 core.desk.memory：开场里的记忆换成分组的那段，记忆一变常驻卡的指纹跟着变（下一轮重发），
    成员 propose 的先过更宽的私密信息检查。别的照原样转给 core.desk.memory。"""

    def __getattr__(self, name):
        return getattr(memory_mod(), name)

    @staticmethod
    def card_hash(card):
        return memory_mod().card_hash(card + '\n' + fingerprint().decode('utf-8', 'replace'))

    @staticmethod
    def propose_preference(text, source_project='', target_dir=None):
        text = check_text(text)
        if scoped.PAY.search(text):
            raise ValueError('不能把付款授权保存为习惯。')
        if scoped.LOCAL.search(text):
            raise ValueError('propose 只收跨项目的个人偏好。有限定范围时用 memory remember 并写明 --scope。')
        return memory_mod().propose_preference(text, source_project=source_project, target_dir=target_dir)

    @property
    def UserProfile(self):
        global PROFILE
        if PROFILE is None:
            class Profile(memory_mod().UserProfile):
                def render_profile_snippet(self, max_chars=MOST_CHARS):
                    return render(max(max_chars, MOST_CHARS))
            PROFILE = Profile
        return PROFILE


PROFILE = None


def install():
    """装上：开场里的记忆、记忆变了重发、更宽的私密信息检查、活结束后的总结、窗口的 memory_wrap 请求。装过就不再装。"""
    from core.desk import desk as desk_mod, job as job_mod
    if isinstance(desk_mod.memory, _Memory):
        return
    desk_mod.memory = job_mod.memory = _Memory('core.desk.memory')   # 只换台子和活看到的那份，core.desk.memory 本身不动
    os.environ.setdefault(PRESET_ENV, str(profile().dir / PRESET_FILE))   # 预设插件（plugins/preset）读用户记下的偏好：记忆盖过预设默认值
    Desk = desk_mod.Desk
    ended, made = Desk.end, Desk.__init__

    def end(self, seat, number, result):
        ended(self, seat, number, result)
        on_end(self, seat, number, result)

    def init(self, *args, **kwargs):
        made(self, *args, **kwargs)
        self.memory_wrap = None
        self.owner_calls['memory_wrap'] = lambda fields='{}': start_wrap(self, 'export', json.loads(fields) if fields else {})

    Desk.end, Desk.__init__ = end, init


# ---- 窗口桥接调的口子：python -m tools.memory_line 操作 JSON参数，回一行 JSON

def call(op, a):
    if op == 'list':
        return listing()
    if op == 'cards':
        return dict(cards=cards(a.get('folder') or None), waiting=waiting())
    if op == 'confirm':
        return confirm(str(a.get('card')), a.get('keep') or {}, a.get('replace') or (), a.get('seen') or {})
    if op == 'later':
        return dict(waiting=later(str(a.get('card'))))
    if op in ('edit', 'remove') and a.get('itemId') is not None:
        return change_scoped(a['itemId'], a.get('old'), a.get('text', '') if op == 'edit' else None, a.get('topic'))
    if op == 'edit':
        return edit(a.get('old'), a.get('text'), a.get('topic'), a.get('keep'), a.get('seen') or [])
    if op == 'remove':
        remove(a.get('old'))
        return dict(ok=True)
    if op == 'clear':
        clear()
        return dict(ok=True)
    if op == 'auto':
        return dict(auto=set_auto(a.get('on')))
    if op in ('approve', 'reject'):
        single(op, int(a.get('itemId')), bool(a.get('replace')), a.get('seen') or [])
        return dict(ok=True)
    if op == 'wrap':   # 剪辑页导出了整片：后台起一个进程，交给正在跑的台子，没有就自己当台子，派 Viola 总结
        folder = Path(str(a.get('folder') or ''))
        if not auto() or not (folder / '.creator').is_dir():
            return dict(started=False)
        fields = {k: a.get(k) for k in ('width', 'height', 'loudness') if isinstance(a.get(k), (int, float)) and not isinstance(a.get(k), bool)}
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)   # 不开黑窗口
        subprocess.Popen([sys.executable, '-B', '-X', 'utf8', '-m', 'tools.memory_line', 'desk', str(folder), json.dumps(fields)], cwd=Path(__file__).resolve().parents[1],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, start_new_session=os.name != 'nt')
        return dict(started=True)
    raise ValueError('不认识的操作。')


def desk_main(folder, fields):
    """wrap 起的后台进程：台子在跑就交给它；没有就自己开台子派总结，等这件活做完再走。"""
    from tools import runtime_boot
    runtime_boot.install()
    from core.desk import project
    answer, hold = project.take_over(folder, ['memory_wrap', fields])
    if answer:
        return
    desk = project.open_desk(folder, hold)
    with desk.lock:   # 上次意外退出时停在半路的活，等用户说一句才接着做：用户自己导出一次不能把它带起来。这次不总结，台子开了就关，什么都不派
        left = not desk.running and any(desk.wakes(seat, desk.pending(seat)) for seat in desk.seats)
        desk.open = not left
    try:
        if not left:
            start_wrap(desk, 'export', json.loads(fields) if fields else {})
    finally:
        desk.run()


def main(argv):
    if argv[:1] == ['desk'] and len(argv) == 3:
        return desk_main(argv[1], argv[2])
    try:
        out = call(argv[0], json.loads(argv[1]) if len(argv) > 1 else {})
    except KeyError as e:
        out = dict(error=str(e.args[0]) if e.args else '没找到。')
    except Exception as e:
        out = dict(error=str(e) or type(e).__name__)
    sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode('utf-8'))


if __name__ == '__main__':
    main(sys.argv[1:])
