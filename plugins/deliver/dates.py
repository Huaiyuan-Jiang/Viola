"""交付文稿第一屏写的「今天」的日期和这件活运行的日期对账。只看文稿自己的日期（「日期：」那行、日报这类标题里的日期、紧挨着今天今日的日期）
不看正文里引用的材料日期。比运行那天（本机和北京时间都算）早两天以上、文里又没说明是有意写成材料日期的，点名。"""
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

FULL = re.compile(r'(?<!\d)(20\d\d)\s*(?:[-/.]|年)\s*(\d{1,2})\s*(?:[-/.]|月)\s*(\d{1,2})(?!\d)')
SHORT = re.compile(r'(?<![\d\-/.])(\d{1,2})\s*(?:(-)|月)\s*(\d{1,2})(日|号)?(?![\d:])')
COUNTED = re.compile(r'\s*(?:款|个|项|条|台|部|集|页|期|次|位|种|天|周|年|岁|人|名|张|%|分|秒|级|月|万|千|百)')   # 「3-5 款」「1-3 月」：一段数，不是月日
SPAN = re.compile(r'\s*(?:[-~～—–至到])\s*\d')   # 「12月1日-12月7日」：一段日子，不是这份文稿的日期
PERIOD = re.compile(r'纪要|会议|周报|月报|季报|年报|回顾|复盘|记录|总结|历史|汇总|合集|往期')   # 写的是那一段日子或那一天发生的事
OWN = re.compile(r'^\s*(?:[-*]\s*)?(?:\*\*)?(?:报告|生成|编写|整理|交付|出具|更新)?日期(?:\*\*)?\s*[:：]')
DAILY = re.compile(r'日报|今日|今天|当日|每日|晨报|晚报|简报|周报')
TODAY = re.compile(r'今日|今天|当日|本日')
REPORT = re.compile(r'日报|今日|每日|当日|晨报|晚报')   # a report of the day: its date line and title say what today is
NAMED_BEFORE = re.compile(r'(?:今日|今天|当日|本日)\s*(?:是|为)?\s*[（(:：]?\s*$')   # 「今天（3-16）」「今天是 3 月 16 日」
NAMED_AFTER = re.compile(r'\s*[（(]?\s*(?:今日|今天|当日|本日)')   # 「3-16（今天）」
ON_PURPOSE = re.compile(r'(?:标题|日期|这份|本报|日报)[^。\n]{0,20}(?:按|用|取|写的是|是)[^。\n]{0,10}(?:材料|数据)的?(?:日期|时间|更新)')
SCREEN = 12
NAMES = re.compile(r'今日(?:头条|说法|关注|看点|视点|美国|中国|俄罗斯)')   # 栏目名、平台名里的「今日」不是在说今天
BACK = re.compile(r'补写|补一份|补做|补发|补交|往期|那天的|那一天的|当天的日报|合集')   # 用户明说要往期的、合集的、某一天的；光有汇总、历史不算
BJ = timezone(timedelta(hours=8))


def own_dates(lines, year):
    """(line number, the date, as written, how: 'today' next to 今天, 'line' a 日期： line, 'title') of the dates the first screen gives
    the document itself."""
    out, seen = [], 0
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        seen += 1
        if seen > SCREEN:
            break
        title = line.lstrip().startswith('#') and DAILY.search(line)
        if not (OWN.match(line) or title or TODAY.search(line)):
            continue
        found = [(m.start(), date(int(m[1]), int(m[2]), int(m[3])), m[0]) for m in FULL.finditer(line) if valid(int(m[1]), int(m[2]), int(m[3]))
                 and not SPAN.match(line[m.end():]) and not re.search(r'[-~～—–至到]\s*$', line[:m.start()])]
        if not found:   # 「09-15」「9 月 15 日」：横杠写的要两位数，或在「日期：」那行
            found = [(m.start(), date(year, int(m[1]), int(m[3])), m[0]) for m in SHORT.finditer(line) if valid(year, int(m[1]), int(m[3]))
                     and not COUNTED.match(line[m.end():]) and not SPAN.match(line[m.end():]) and not re.search(r'[-~～—–至到]\s*$', line[:m.start()])
                     and (not m[2] or m[4] or OWN.match(line) or len(m[1]) == 2 or len(m[3]) == 2)]
        if TODAY.search(line) and not (OWN.match(line) or title):   # 「今天」：只认紧挨着的
            found = [f for f in found if NAMED_BEFORE.search(line[:f[0]]) or NAMED_AFTER.match(line[f[0] + len(f[2]):])]
        how = 'line' if OWN.match(line) else 'title' if title else 'today'
        out += [(n, d, raw.strip(), how) for _, d, raw in found[:1]]
    return out


def valid(y, m, d):
    try:
        date(y, m, d)
        return True
    except ValueError:
        return False


def checked(rel, text, started, task=''):
    """[(sentence, hard)] for a document's own date two days or more before the day the job ran. hard: the document calls that day
    今天 or puts it in a daily report's date line or title, and nothing says that day was wanted: the user's words name it
    or ask for a back issue, a collection or a roundup, or the first screen gives more than one old day (a collection). Any other is only told."""
    ran = [datetime.fromtimestamp(started).date(), datetime.fromtimestamp(started, BJ).date()]
    text = NAMES.sub(lambda m: '\u3000' * len(m.group(0)), text)   # 「今日头条」照位置留空，行号不变
    head = next((x for x in text.splitlines() if x.strip()), '')
    if ON_PURPOSE.search(text) or PERIOD.search(head) and not TODAY.search(head):   # 「今日工作总结」仍是今天的
        return []
    report = bool(REPORT.search(NAMES.sub('', Path(rel).stem)) or REPORT.search(head) and not re.search(r'说明|方案|计划|规则|设计', head))   # 「日报的自动化说明」不是日报
    days = own_dates(text.splitlines(), ran[0].year)
    wanted = BACK.search(task or '') or len({d for _, d, _, _ in days}) > 1   # 补写那天的、合集：那天就是要的
    out = []
    for n, day, raw, how in days:
        late = min((r - day).days for r in ran)
        if late >= 2:
            named = wanted or asked_for(day, task)
            out.append((f'{rel} 第 {n} 行把「{raw}」当成这份文稿的日期（今天），这件活是 {ran[0].month} 月 {ran[0].day} 日做的，早了 {late} 天。'
                        f'照实写：写的是今天就写今天的日期；写的是那一天的事，就写明是那一天的，材料只更新到哪天另起一句说明。',
                        not named and (how == 'today' or report and how in ('line', 'title'))))
    return out


def asked_for(day, task):
    """Whether the user's words name that day (9月15日, 9.15)."""
    said = re.sub(r'\s+', '', task or '')
    return any(f in said for f in (f'{day.month}月{day.day}日', f'{day.month}月{day.day}号', f'{day.month}-{day.day}', f'{day.month:02d}-{day.day:02d}',
                                   f'{day.month}.{day.day}', f'{day.month:02d}.{day.day:02d}', f'{day.month}/{day.day}'))


def findings(rel, text, started):
    """Sentences naming a document's own date two days or more before the day the job ran (hard or not)."""
    return [said for said, _ in checked(rel, text, started)]
