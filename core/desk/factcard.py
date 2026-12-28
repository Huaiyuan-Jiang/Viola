"""the facts of a job the software keeps itself, never the model's summary of them, given again when its conversation was
condensed (job.py, with the opening words) and saved as the job's handover package (交接包.json beside its record).

Four things on the card, each from where the software keeps it: the user's own words in this job, as they were written, with the
numbers in them; what was delivered (the lines of 导出/交付记录.md, or 「交付回执 0」 when there are none: a summary that says it was
delivered with no receipt is not believed); what still has to be mended (the handover check's last list); background commands
with no result yet. A thing it cannot read says so (没取到), never filled in: a model's own summary can claim a delivery
with no receipt behind it, or drop what the user asked for.
"""
import json
import re
from pathlib import Path

from .. import events

NUMBER = re.compile(r'[^，。；！？、\s]{0,8}\d+(?:\.\d+)?\s*(?:到|至|-|~)?\s*(?:\d+(?:\.\d+)?)?\s*(?:秒|分钟|小时|字|张|段|帧|fps|[pP](?![a-z])|[kK](?![a-z])|MB|GB|像素|px|%|倍|行|条|句)(?![a-zA-Z])')   # a limit: a number and its unit
HEAD = '事实卡（软件照记录列的，不是摘要；和你记得的、摘要里写的不一样时，以这张卡为准）：'


def facts(work, home, record, number, seat):
    """The card's facts as data: user (their words), numbers, receipts, saved, owed, waiting. A part that could not be read is None."""
    work, home, record = Path(work), Path(home), Path(record)
    out = dict(user=None, numbers=[], receipts=None, saved=None, owed=None, waiting=None)
    try:
        log = events.read(home)
        mine = {e.get('id') for e in log if e['kind'] == 'msg.got' and e.get('job') == number and e.get('via') != 'stop'}
        out['user'] = [str(e.get('text') or '') for e in log if e['kind'] == 'msg' and e.get('sender') == 'owner' and e.get('id') in mine][-6:]
        out['numbers'] = list(dict.fromkeys(m.group(0).strip() for said in out['user'] for m in NUMBER.finditer(said)))[:12]
        answered = {e.get('re') for e in log if e['kind'] == 'msg' and e.get('re') is not None}
        out['waiting'] = [f'第 {e.get("id")} 号 `{str(e.get("text") or "")[:60]}`' for e in log if e['kind'] == 'msg' and e.get('to') == 'desk' and e.get('ask')
                          and e.get('sender') == seat and e.get('id') not in answered][-5:]
    except (OSError, ValueError, KeyError):
        pass
    kept = work / '导出' / '交付记录.md'
    try:
        lines = kept.read_bytes().decode('utf-8-sig', 'replace').splitlines() if kept.is_file() else []
        out['receipts'] = [x.strip() for x in lines if x.strip().startswith('|') and not re.fullmatch(r'[|\s:-]+', x.strip()) and '日期' not in x][-6:]
    except OSError:
        pass
    try:
        out['saved'] = sorted((p.relative_to(work).as_posix() for top in ('导出', '交付') if (work / top).is_dir() for p in (work / top).iterdir()
                               if not p.name.startswith('.') and p.name != '交付记录.md'), key=str)[:15]
    except OSError:
        pass
    try:
        rounds = json.loads((record / '交片核对.json').read_text(encoding='utf-8')) if (record / '交片核对.json').is_file() else []
        out['owed'] = [str(x.get('said')) for x in (rounds[-1].get('owed') or [])] if rounds else []
    except (OSError, ValueError, AttributeError, IndexError):
        pass
    return out


def card(f):
    """The card's words for the model."""
    missing = '没取到'
    lines = [HEAD]
    lines.append('- 用户说过的原话（最近的在后）：' + (missing if f['user'] is None else '\n' + '\n'.join(f'  「{x[:600]}」' for x in f['user']) if f['user'] else '没有'))
    f['numbers'] and lines.append('- 原话里的数字：' + '；'.join(f'「{x}」' for x in f['numbers']))
    lines.append('- 交付回执（导出/交付记录.md）：' + (missing if f['receipts'] is None else '交付回执 0，还没有交付过' if not f['receipts'] else '\n' + '\n'.join(f'  {x}' for x in f['receipts'])))
    lines.append('- 存给用户的东西（导出/、交付/）：' + (missing if f['saved'] is None else '、'.join(f['saved']) or '没有'))
    lines.append('- 交片核对还没改好的：' + (missing if f['owed'] is None else '；'.join(f['owed']) or '没有'))
    lines.append('- 还没有结果的后台任务：' + (missing if f['waiting'] is None else '；'.join(f['waiting']) or '没有'))
    return '\n'.join(lines)


def keep(record, f, pitfalls=()):
    """The handover package: the facts and what went wrong on the way (loops, pushbacks), for a member who takes over."""
    try:
        events.save(Path(record) / '交接包.json', dict(facts=f, pitfalls=list(pitfalls)[-10:]))
    except OSError:
        pass
