"""Only contradict explicit, measurable assertions. Do not guess the year or a counting convention."""
import re
from datetime import date
from itertools import chain

from .card_window import check_path
from .main import Bad
from .delivery_facts import chars


DATE = r'(?<![\d./-])(?:(\d{4})[年./-])?(\d{1,2})[月./-](\d{1,2})日?(?!\d)'
DAY = r'(?:周|星期|礼拜)([一二三四五六日天])'
JOIN = r'\s*(?:是|为|应为|应该是|应是|实际是|应改为|应改成|才是|正是|就是|[（(])?\s*'
FORWARD = re.compile(DATE + JOIN + DAY)
REVERSE = re.compile(DAY + JOIN + DATE)
WEEK = '一二三四五六日'
QUOTED = re.compile(r'「[^」]*」|“[^”]*”|‘[^’]*’|"[^"]*"')
COUNT = re.compile(r'(本行|该行|这行|全文|本行正文|「[^」]+」|“[^”]+”)\s*(?:实际|一共|共计|共|有|为|长|是)*\s*(\d+)\s*(个字符|个字|字|字符)')
DURATION = re.compile(r'(?:片长|总长|时长|全长)\s*(?:实测|实际|共|长|为|是|[:：])?\s*(\d+(?:\.\d+)?)\s*(秒|分钟)(?!左右|上下|以内|以上|以下)')
EXISTS = re.compile(r'(?:文件\s*)?[「“\x60"]([^「」“”\x60"\r\n]+?\.[a-zA-Z0-9]{1,8})[」”\x60"]\s*(不存在|缺失|已存在|存在|找不到)')


PLAIN_FILE = re.compile(r'(?:^|文件\s*|[\s，。])([\w/-]+(?:\.[\w-]+)*\.[a-zA-Z0-9]{1,8})\s*(不存在|缺失|已存在|存在|找不到)')


def target_or_quote(match):
    before = re.split('[，。；,;]', match.string[:match.start()])[-1]
    return re.search(r'要求|规定|上限|目标|希望|需保证|改成|应该|应当|至少|最多|期望|误写|原文|写成|写着|标成|标为|并非|不是', before)


def calendar_errors(text, rows):
    # Quoted copy can be precisely the error the reviewer is reporting.
    plain = QUOTED.sub(' ', text)
    years = None
    for rx in (FORWARD, REVERSE):
        for m in rx.finditer(plain):
            prefix = plain[max(0, m.start()-12):m.start()].strip()
            if re.search(r'写成|写着|写的是|误写|原文|错写|标成|标为|显示|误称|不是|并非', prefix):
                continue
            if re.match(r'\s*[）)]?\s*(?:不对|有误|写错|是错|错误|算错|错了|不成立)', plain[m.end():]):
                continue
            y, month, day, weekday = m.groups() if rx is FORWARD else (*m.groups()[1:], m[1])
            if not y:
                if years is None:
                    years = {v[1] for row in rows for v in re.finditer(DATE, row) if v[1]}
                if len(years) != 1:
                    yield '未核。日期缺明确年份，请在星期判断里写完整年月日。'
                    continue
                y = next(iter(years))
            try:
                d = date(int(y), int(month), int(day))
            except ValueError:
                yield f'日历中不存在 {y} 年 {month} 月 {day} 日。'
                continue
            if WEEK[d.weekday()] != weekday.replace('天', '日'):
                yield f'日历核得 {d.isoformat()} 是周{WEEK[d.weekday()]}，与「{m[0]}」不符。'


def errors(root, item, rows, length):
    text = item['say']
    yield from calendar_errors(text, rows)
    if item.get('line') and re.match(r'^(?:实测|共|有|实际|共计|一共)?\s*\d+\s*(?:个?字|字符)', text):
        text = '本行' + text
    for m in COUNT.finditer(text):
        if target_or_quote(m):
            continue
        target, n, unit = m.groups()
        if target == '全文' and rows:
            value = ''.join(rows)
        elif target.startswith(('「', '“')):
            value = target[1:-1]
        elif item.get('line') and not item.get('lines'):
            value = rows[item['line']-1]
        else:
            continue
        count = chars(value) if unit.endswith('字') else len(value)
        if count != int(n):
            yield f'{target}实测 {count} {unit}，与「{m[0]}」不符。'
    if length is not None:
        for m in DURATION.finditer(QUOTED.sub(' ', text)):
            if target_or_quote(m):
                continue
            number, unit = m.groups()
            scale = 60 if unit == '分钟' else 1
            precision = len(number.partition('.')[2])
            if abs(length / scale - float(number)) > 0.5 * 10 ** -precision:
                yield f'文件实测 {length:g} 秒，与「{m[0]}」不符。'
    for m in chain(EXISTS.finditer(text), PLAIN_FILE.finditer(text)):
        if target_or_quote(m):
            continue
        name, claim = m.groups()
        try:
            if name.startswith('.'):
                raise ValueError()
            exists = check_path(root, name, missing_ok=True).is_file()
        except (Bad, ValueError, OSError):
            yield '未核。请用项目内普通文件的相对路径核对是否存在。'
            continue
        if exists != (claim in ('存在', '已存在')):
            yield f'项目内「{name}」{"存在" if exists else "不存在"}，与意见不符。'
