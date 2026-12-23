"""只索引软件自带的做法。检索、借用和完整流程取同一份步骤，均不启动工具。"""
import re
import unicodedata

MODES = ('mix', 'cut', 'anim', 'gen')
LIMIT = 3
# 屏蔽被用户排除的动作，保留「不要剪口播，只改标题」里肯定的半句。
CUT = re.compile(r'[，,。！!？?；;\n]|但是|改为|(?=只[要改做换修写])|\b(?:but|instead)\b')
NO = re.compile(r'不(?:要|用|改|动|做|加|剪|出|重|需要)|别|无需|禁止|去掉|取消|保留原样|不变|锁定|\b(?:without|no|do not)\b')
REFUSE = re.compile(r'(?:不(?:要|用|必|需|套|启用|选|使用)|别|无需|取消|拒绝)[^!?，,。！？]{0,10}预设|不套模板')
BORROW = re.compile(r'(?:只|仅)(?:想|要)?(?:参考|借用|借鉴)(?:这[份个张]|[^!?，,。！？]{1,16}的)?(?:预设|做法|步骤)|(?:不|别)(?:启动|启用|套用)(?:这[份个张])?(?:预设|做法)|不套参数|不套整套')
SCOPE = '只借相关步骤，不套参数、交付清单或固定风格，不改项目预设。与本次要求不符就跳过，可以一项都不用。'
COMMON = ('先看现有资料和已确认的版本，按任务决定是否需要理解人物、对象、事件或故事。'
          '分清已核实的事实、偏好和猜测。先查局部，复用仍有效的结果。短任务不默认全片扫描或重算。'
          '额外模型分析先估范围、耗时、用量和费用，说明轻量选项，获确认后再调。历史授权不沿用。'
          '完工以实际产物和工具回执为准，未核实的地方说清楚。')
DEEPSEEK = ('先对照用户要的结果、保留不动的部分和验收办法。只选有依据的步骤，有现成命令先查它的用法。'
            '缺关键事实先局部核对，冲突影响结果再问。不要把计划或预览说成已交付。')


def normalize(text):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', str(text)).casefold()).strip()


def excluded(text):
    text = normalize(text)
    return bool(REFUSE.search(text))


def declined(text):
    return excluded(text) or bool(BORROW.search(normalize(text)))


def named(p, text):
    """兼容旧界面的可见开工句和明确的点名命令。其余自由描述只提供参考。"""
    if declined(text):
        return False
    names = '|'.join(re.escape(normalize(p[k])) for k in ('name', 'id', 'en') if p.get(k))
    name = rf'[「“"]?\s*(?:{names})\s*[」”"]?'
    command = rf'(?:(?:用|照|按|使用|启用|启动|套用)\s*(?:预设\s*{name}|{name}\s*预设)|preset start\s+{name})'
    text = re.sub(r'(?m)^>.*$|@「[^」]*」|[“「"]([^”」"\n]*[，,。][^”」"\n]*)[”」"]', '', text)
    # Only an instruction at a clause boundary, never inside a quotation or a question.
    for sentence in re.split(r'[。！!；;\n]', normalize(text)):
        if '?' in sentence or '？' in sentence:
            continue
        if re.search(rf'(?:^|,)\s*(?:请|帮我|这次)?\s*{command}(?=$|[ ,、]|开工|开始|执行|来做|做|剪|处理|给|帮|把|生成|写)', sentence):
            return True
    return False


def pieces(text):
    # 召回宁缺毋滥，不解析完整语义。模型根据当前请求决定是否采用。
    for clause in CUT.split(normalize(text)):
        if clause.strip() and not NO.search(clause):
            yield clause.strip()


def match(term, phrase):
    term = normalize(term)
    if not term:
        return False
    if term.isascii():
        return bool(re.search(r'(?<![a-z0-9])' + re.escape(term) + r'(?![a-z0-9])', phrase))
    return term in phrase


def weight(words, phrases):
    return sum(min(len(w), 6) for w in words if any(match(w, line) for line in phrases))


def search(presets, query, mode='mix', limit=LIMIT):
    """返回局部候选，分区只用于同分优先。没有证据时不补位，不拿文件名猜需求。"""
    text = normalize(re.sub(r'@「[^」]*」', ' ', query))
    if excluded(text):
        return []
    phrases = list(pieces(text))
    ranked = []
    for p in presets:
        practice = p.get('practice')
        if not practice or p.get('foreign'):
            continue
        if any(match(term, text) for term in practice.get('avoid', ())):
            continue
        needs = practice.get('needs')   # 话里要真提到其中一个才给，光有牌子名不算
        if needs and not weight(needs, phrases):
            continue
        direct = weight([p['name'], p['id']], phrases)
        hits = []
        for step in practice['steps']:
            score = weight(step['when'], phrases)
            if score:
                hits.append((score, step))
        if not hits and not direct:
            continue
        hits.sort(key=lambda row: -row[0])
        selected = [s for _, s in hits] or practice['steps'][:1]
        score = (8 if direct else 0) + sum(s for s, _ in hits[:2])
        ranked.append((score, mode != 'mix' and practice['mode'] == mode, p, selected))
    ranked.sort(key=lambda row: (-row[0], -row[1], row[2].get('number', 99)))
    # 多种任务并存时，先给每个命中的分区留一个位置，再按相关性补足。
    first, rest, seen = [], [], set()
    for _, _, p, steps in ranked:
        field = p['practice']['mode']
        (rest if field in seen else first).append((p, steps))
        seen.add(field)
    return (first + rest)[:max(0, min(limit, LIMIT))]


def guide(modes, mode):
    row = modes[mode]
    return f'【{row["name"]}】{row["guide"]}'


def reference(p, steps=None, *, full=False):
    practice = p['practice']
    rows = steps if steps is not None else practice['steps']
    lines = [f'「{p["name"]}」' + ('' if full else f'（preset reference {p["id"]}）')]
    lines.extend(f'{s["name"]}。{s["how"]}' for s in rows)
    if not full:
        lines.append('适用边界。' + practice['boundary'])
    return '\n'.join(lines)


def results(hits):
    if not hits:
        return '没有合适的内置步骤。按当前需求判断，不必套用预设。'
    return SCOPE + '\n' + '\n'.join(reference(p, steps[:2]) for p, steps in hits)
