"""Software gate that blocks completion claims when delivery checks are incomplete, have unchecked items, or export status is unknown."""
import json
import re
import sys

WHOLE_CLAIM = re.compile(
    r'(?:完整|全部|全都|完全|圆满|顺利|完美)(?:的)?(?:交付|完成|做好|搞定|弄好|出完|导出|出片|通过|核对通过|核查通过|检查通过|无误)'
    r'|(?:交付|任务|工作)(?:已|已经)?(?:完整|全部|全都)?完成'
    r'|(?:都|均|全|全都)(?:已|已经)?(?:完成|做好|弄好|出完)'
    r'|(?:都|均|全|全都|已|已经)?(?:是|均为|都是)完整的'
    r'|交付完整|完整出片|全部做好了|全都做好了|都做好了|都弄好了|一切就绪|一切正常|很完美|完美完成|没毛病|全过了|确认无误|无任何问题|零问题'
    r'|可直接发布|可以直接发|直接发就行|放心发布|放心发'
    r'|\b(?:full(?:y)?|complete(?:d|ly)?)\s+deliver(?:ed|y)\b|\ball\s+checks?\s+passed\b',
    re.I,
)
PARTIAL_CLAIM = re.compile(r'(?:核对|核查|检查|验证|审片)(?:已|已经)?(?:都|均)?(?:通过|无误)|(?:都|均)通过|没有问题|没问题')
NEG_BEFORE = re.compile(r'(?:不是|不算|并非|还没|还没有|并未|尚未|未曾|不能|无法|没法|没有|未|没|不|非|not|no)\s*$', re.I)
S_SEP = r'!！;；?？。\n'
C_SEP = r',，' + S_SEP
PARTIAL_BEFORE = re.compile(rf'(?:其他|其余|其它|别的|另外|除此之外|此外|剩下|余下|局部|部分|片段|画面|声音|音量|字幕|配乐|封面|节奏|画质|色彩|转场)[^{C_SEP}]{{0,8}}$')
UNCHECKED_TEXT = re.compile(r'未核|没核|没有找到独立的原稿或原声能印证|没有能唯一对到的口播时间|数量依据不足|没有读到本版对应的文字|缺能对上字幕的实留原词|没有能对应的剪辑工程')
LOOK_INCOMPLETE = re.compile(r'无法完整读取本版审片记录|审片记录未能写入草稿目录')
REVIEW_ADVISORY = re.compile(r'审片员第\s*\d+\s*号任务的记录不足以证明|审片回复第\s*\d+\s*行未按表登记|cut review --|旧结论失效，请重新打开当前版审片|审片记录不完整，请检查项目的任务记录并重新审片')
COUNT_IN_TEXT = re.compile(r'(?:未核|没核)\s*(\d+)\s*[条处项]')
UNVERIFIED = r'(?:没(?:有|能)?|未(?:能)?)(?:核[成完对实查]?|检查完?|查完|查(?!出|到)|验)'
CHECK_WORD = re.compile(r'核对|核查|检查|自查')
INCOMPLETE_WORD = re.compile(r'没(?:有|能)?(?:跑完|查完|核完|完成|做完|走完)|未(?:能)?(?:跑完|查完|核完|完成|做完|走完)|超时|出错|失败|中断')
RESOLVED_STEP = re.compile(rf'已(?:经)?(?:跑完|查完|完成|补完|恢复)|重跑通过|重新[^{C_SEP}]{{0,6}}通过')
RESOLVED_NUM = re.compile(r'(?:不是|并非|不再有|已解决|已消除|消除了|清零)\s*$')
EXPORT_UNKNOWN_CLAUSE = re.compile(
    rf'(?:(?:导出|出片)[^{C_SEP}]{{0,16}}状态[^{C_SEP}]{{0,6}}(?:未知|没核|未核|没确认|未确认|没查清|未查清|不清楚|不知道|不明)'
    rf'|(?:导出|出片)[^{C_SEP}]{{0,16}}(?:状态)?(?:没核实|未核实|没核成|未核成|没确认出完|未确认出完|还没出完|没出完|未出完|还在出片|没查清)'
    rf'|状态(?:未知|没核实|未核实|没核|未核|不清楚|没确认|未确认)[^{C_SEP}]{{0,12}}(?:导出|出片))'
)
DISMISSED = re.compile(r'已(?:经)?(?:核实|确认|核对)(?:过)?(?:全部|全都|都)?(?:完成|完整|出完|正常)|已经出完|全部出完|出片完成')
CN_SMALL = {1: '一', 2: '两|二', 3: '三', 4: '四', 5: '五', 6: '六', 7: '七', 8: '八', 9: '九', 10: '十'}

PUSHBACK = ('这是软件发回来的，不是新任务。交片前检查没过，不能直接报完成：\n{facts}\n'
            '你刚才的回话存在这些问题：{reasons}。\n'
            '能补的先补上再交（比如查清导出状态、补齐漏掉的文件或凭据）；现在交的话，请重写完整回话：'
            '如实写明有几处没检查完、哪一步没查完或哪次导出状态不清楚，不能说「完整交付」「全部通过」「是完整的」这类话。')


def _said(item):
    return str(item.get('said') or item.get('text') or '') if isinstance(item, dict) else str(item)


def _count(item, text):
    if isinstance(item, dict) and isinstance(item.get('count'), int) and not isinstance(item.get('count'), bool) and item['count'] > 0:
        return item['count']
    m = COUNT_IN_TEXT.search(text)
    return int(m.group(1)) if m and int(m.group(1)) > 0 else 1


def _is_unchecked(item, text):
    if isinstance(item, dict):
        if item.get('kind') == 'unchecked' or item.get('run'):
            return True
    return bool(UNCHECKED_TEXT.search(text))


def summarize(filmed, *, timeline=''):
    """Split raw handover findings into incomplete checks, unknown exports, and genuinely unchecked items."""
    incomplete, export_unknown, unchecked_beyond, unchecked_all = [], [], [], []
    seen_inc, seen_exp = set(), set()
    unchecked_count = 0
    for item in filmed or ():
        text = _said(item)
        if isinstance(item, dict):
            kind = item.get('kind')
            if kind == 'disclosed':
                continue
            if kind == 'incomplete':
                step = str(item.get('step') or '交片核对')
                if (step, text) not in seen_inc:
                    seen_inc.add((step, text))
                    incomplete.append(dict(step=step, said=text))
                continue
            if kind == 'export_unknown':
                eid = str(item.get('export_id') or '')
                if (eid, text) not in seen_exp:
                    seen_exp.add((eid, text))
                    export_unknown.append(dict(export_id=eid, said=text))
                continue
            if item.get('fixable') is False:
                unchecked_beyond.append(text)
                if LOOK_INCOMPLETE.search(text):
                    if ('审片记录核对', text) not in seen_inc:
                        seen_inc.add(('审片记录核对', text))
                        incomplete.append(dict(step='审片记录核对', said=text))
                    continue
                if REVIEW_ADVISORY.search(text):
                    continue
                if _is_unchecked(item, text):
                    unchecked_all.append(text)
                    unchecked_count += _count(item, text)
                continue
        if LOOK_INCOMPLETE.search(text):
            if ('审片记录核对', text) not in seen_inc:
                seen_inc.add(('审片记录核对', text))
                incomplete.append(dict(step='审片记录核对', said=text))
            continue
        if _is_unchecked(item, text):
            unchecked_all.append(text)
            unchecked_count += _count(item, text)
    return dict(
        incomplete=incomplete,
        export_unknown=export_unknown,
        unchecked=unchecked_all,
        unchecked_beyond=unchecked_beyond,
        unchecked_count=unchecked_count,
        timeline=timeline,
        has_gap=bool(timeline or incomplete or export_unknown or unchecked_count > 0),
    )


def false_claims(reply):
    """Return non-negated completion claims found in `reply` (partial honest clauses exempted for partial phrases)."""
    text, hits = reply or '', []
    for rx, allow_partial in ((WHOLE_CLAIM, False), (PARTIAL_CLAIM, True)):
        for m in rx.finditer(text):
            clause = re.split(rf'[{C_SEP}]', text[:m.start()])[-1]
            if NEG_BEFORE.search(clause) or text[m.end():m.end() + 2].lstrip().startswith(('吗', '？', '?')):
                continue
            if allow_partial and PARTIAL_BEFORE.search(clause):
                continue
            word = m.group(0)
            if word not in hits:
                hits.append(word)
    return hits


def _num_expr(n):
    return rf'(?:(?<!\d){n}(?!\d)|(?:{CN_SMALL[n]})(?=\s*[处条项个件]))' if n in CN_SMALL else rf'(?<!\d){n}(?!\d)'


def _has_unchecked_count(clauses, n):
    num = _num_expr(n)
    after = re.compile(rf'({num})\s*[处条项个件][^{C_SEP}]{{0,6}}{UNVERIFIED}')
    before = re.compile(rf'{UNVERIFIED}(?:的)?(?:还有|有|共)?\s*({num})\s*[处条项个件]')
    for s in clauses:
        for rx in (after, before):
            for m in rx.finditer(s):
                if not RESOLVED_NUM.search(s[max(0, m.start(1) - 8):m.start(1)]):
                    return True
    return False


def _has_incomplete_step(sentences, step):
    stem = re.sub(r'(?:核对|核查|检查|自查)$', '', step)
    parts = [p for p in re.split(r'[与和、]', stem) if len(p) >= 2]
    for s in sentences:
        if not INCOMPLETE_WORD.search(s) or RESOLVED_STEP.search(s):
            continue
        if step in s:
            return True
        if '自查' in step and '自查' in s:
            return True
        if CHECK_WORD.search(s) and (not parts or step == '交片核对' or any(p in s for p in parts)):
            return True
    return False


def _clause_unknown_export(clause, eid=''):
    if DISMISSED.search(clause):
        return False
    if EXPORT_UNKNOWN_CLAUSE.search(clause):
        return True
    if eid and eid.lower() in clause.lower() and re.search(rf'状态[^{C_SEP}]{{0,6}}(?:未知|没核|未核|不清楚|没确认|未确认|不明)|(?:没核实|未核实|还没出完|没出完|未出完|还在出片)', clause):
        return True
    return False


def _has_unknown_exports(clauses, items):
    if len(items) == 1:
        eid = items[0].get('export_id') or ''
        return any(_clause_unknown_export(c, eid) for c in clauses)
    eids = [x['export_id'] for x in items if x.get('export_id')]
    if eids and all(any(_clause_unknown_export(c, eid) for c in clauses) for eid in eids):
        return True
    pat = re.compile(_num_expr(len(items)))
    return any(_clause_unknown_export(c) and pat.search(c) for c in clauses)


def check_reply(reply, gap):
    """Return reasons why `reply` cannot pass the delivery gate; empty when honest or no gap."""
    if not gap or not gap.get('has_gap'):
        return []
    text = re.sub(r'(?<=\d),(?=\d{3}\b)', '', reply or '')
    sentences = [s.strip() for s in re.split(rf'[{S_SEP}]+', text) if s.strip()]
    clauses = [c.strip() for c in re.split(rf'[{C_SEP}]+', text) if c.strip()]
    reasons = [gap['timeline']] if gap.get('timeline') else []
    if claims := false_claims(text):
        reasons.append(f'回话里说了「{"」「".join(claims[:3])}」')
    n = gap['unchecked_count']
    if n > 0 and not _has_unchecked_count(clauses, n):
        reasons.append(f'没写明还有 {n} 处没检查完')
    for step in dict.fromkeys(x['step'] for x in gap['incomplete']):
        if not _has_incomplete_step(sentences, step):
            reasons.append(f'没写明「{step}」没查完')
    if gap['export_unknown'] and not _has_unknown_exports(clauses, gap['export_unknown']):
        ids = [x['export_id'] for x in gap['export_unknown'] if x.get('export_id')]
        tag = f'（{"、".join(ids[:3])}）' if ids else ''
        reasons.append(f'没写明有 {len(gap["export_unknown"])} 次导出{tag}状态不清楚')
    return reasons


def summary_text(gap):
    """Short plain-Chinese summary for users."""
    parts = [gap['timeline'].split('。')[0]] if gap.get('timeline') else []
    if gap['incomplete']:
        parts.append('、'.join(dict.fromkeys(x['step'] for x in gap['incomplete'])) + '没查完')
    if gap['unchecked_count'] > 0:
        parts.append(f'还有 {gap["unchecked_count"]} 处没检查完')
    if gap['export_unknown']:
        parts.append(f'有 {len(gap["export_unknown"])} 次导出状态不清楚')
    return '；'.join(parts)


def pushback_text(gap, reasons):
    if gap.get('timeline') and reasons == [gap['timeline']]:
        return gap['timeline'] + ' 请核对时间线后再答复，没做的改动不能说做过。'
    lines = [f'- 没查完：{x["said"]}' for x in gap['incomplete']]
    if gap['unchecked_count'] > 0:
        sample = gap['unchecked'][0][:80] if gap['unchecked'] else ''
        lines.append(f'- 没检查完：{gap["unchecked_count"]} 处' + (f'（例如：{sample}）' if sample else ''))
    lines += [f'- 导出状态不清楚：{x["said"]}' for x in gap['export_unknown']]
    return PUSHBACK.format(facts='\n'.join(lines), reasons='；'.join(reasons))


def blocked_why(gap):
    if gap.get('timeline'):
        return f"{summary_text(gap)}。这次剪辑还没核对好。"
    return f'{summary_text(gap)}，这次不算做完。片子还在文件夹里，发出去前自己看一眼，或让它再查一遍。'


def sendback_note(gap):
    return f'交片前检查没过（{summary_text(gap)}），已让它重新说清楚。'


def done_note(gap):
    return f'提醒：{summary_text(gap)}。发出去前自己看一眼。'


def evaluate(items, reply='', do_check=True, timeline=''):
    gap = summarize(items, timeline=timeline)
    reasons = check_reply(reply, gap) if do_check and gap['has_gap'] else []
    return dict(
        has_gap=gap['has_gap'], timeline=timeline,
        blocked=bool(reasons),
        incomplete=gap['incomplete'],
        export_unknown=gap['export_unknown'],
        unchecked_count=gap['unchecked_count'],
        unchecked_beyond=gap['unchecked_beyond'],
        pushback=pushback_text(gap, reasons) if reasons else '',
        blocked_why=blocked_why(gap) if gap['has_gap'] else '',
        sendback_note=sendback_note(gap) if gap['has_gap'] else '',
        done_note=done_note(gap) if gap['has_gap'] else '',
    )


if __name__ == '__main__':
    data = json.loads(sys.stdin.buffer.read().decode('utf-8') or '{}')
    res = evaluate(data.get('items') or [], data.get('reply') or '', data.get('check_reply', True) is not False, data.get('timeline', ''))
    sys.stdout.buffer.write(json.dumps(res, ensure_ascii=False).encode('utf-8'))
