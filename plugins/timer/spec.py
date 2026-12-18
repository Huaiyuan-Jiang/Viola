"""几点做、多久做一次：把用户写的 --at、--every、--once 变成一份时间规则，并算「下一次是什么时候」和「到现在为止漏了几次」。
钟点都按事项自己的时区算：不写就是这台电脑的钟，写 --tz +8 就是东八区（固定偏移，不管夏令时）。"""
import re
from datetime import datetime, timedelta, timezone

MIN_EVERY = 300   # 最短 5 分钟一次：再密就是在刷
MAX_STEPS = 5000   # 数「错过了几次」最多往前数这么多天
EVERY = re.compile(r'(\d{1,4})\s*(m|min|h|d|分钟|分|小时|时|天|日)', re.I)
UNIT = {'m': 60, 'min': 60, '分钟': 60, '分': 60, 'h': 3600, '小时': 3600, '时': 3600, 'd': 86400, '天': 86400, '日': 86400}
CLOCK = re.compile(r'(\d{1,2})[:：](\d{2})')
STAMP = re.compile(r'(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2})[:：](\d{2})')
TZ = re.compile(r'(?:utc|gmt)?\s*([+-])(\d{1,2})(?::?(\d{2}))?', re.I)


class Bad(ValueError):
    """用户写的时间规则不对；文字直接给人看。"""


def zone(text):
    """'' 是本机的钟（None），'+8'、'UTC+8'、'-05:30' 是固定偏移。"""
    if not text:
        return None
    m = TZ.fullmatch(text.strip())
    if not m or int(m.group(2)) > 14 or int(m.group(3) or 0) > 59:
        raise Bad(f'时区「{text}」写法不对。写 +8、-5 或 +05:30 这样的，不写就按这台电脑的钟。')
    minutes = int(m.group(2)) * 60 + int(m.group(3) or 0)
    return (-minutes if m.group(1) == '-' else minutes)


def _tzinfo(minutes):
    return timezone(timedelta(minutes=minutes)) if minutes is not None else None


def clock(text):
    m = CLOCK.fullmatch(text.strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise Bad(f'钟点「{text}」写法不对。写 20:30 这样的，24 小时制。')
    return int(m.group(1)), int(m.group(2))


def stamp(text, minutes=None):
    m = STAMP.fullmatch(text.strip())
    if not m:
        raise Bad(f'时间「{text}」写法不对。写 "2030-01-01 20:30" 这样的（连日期带钟点）。')
    try:
        when = datetime(*map(int, m.groups()), tzinfo=_tzinfo(minutes))
        if 2000 <= when.year <= 2100:
            return when.timestamp()
    except (OverflowError, OSError):
        raise Bad(f'时间「{text}」超出这台电脑能算的范围，换一个近一点的。') from None
    except ValueError:
        raise Bad(f'时间「{text}」不是一个真有的日子。') from None
    raise Bad(f'时间「{text}」超出范围，只收 2000 年到 2100 年之间的。')


def seconds(text):
    m = EVERY.fullmatch(text.strip())
    if not m:
        raise Bad(f'间隔「{text}」写法不对。写 30m、2h、1d 这样的（分钟、小时、天）。')
    secs = int(m.group(1)) * UNIT[m.group(2).lower()]
    if secs < MIN_EVERY:
        raise Bad('最短 5 分钟一次，再密了不收。')
    return secs


def at_on(day, hh, mm, minutes):
    """某一天的 hh:mm 是哪一刻（秒）。"""
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=_tzinfo(minutes)).timestamp()


def make(at=None, every=None, once=None, tz='', now=0):
    """从命令行的三个写法造一份规则：{'type': 'daily'|'every'|'once', ...}，再给第一次的时刻 first。"""
    given = [x for x in (at, every, once) if x]
    if not given:
        raise Bad('要写几点做：--at 20:30（每天）、--every 2h（每隔多久）或 --once "2030-01-01 20:30"（只做一次）。')
    if once and (at or every):
        raise Bad('--once 是只做一次，不能和 --at、--every 一起写。')
    minutes = zone(tz)
    if once:
        when = stamp(once, minutes)
        if when <= now:
            raise Bad('--once 写的时刻已经过去了。')
        return dict(type='once', at=when, tz=minutes), when
    if every and seconds(every) != 86400:
        secs = seconds(every)
        if at:
            hh, mm = clock(at)
            start = first_clock(now, hh, mm, minutes)
        else:
            start = now + secs
        return dict(type='every', secs=secs, anchor=start, tz=minutes), start
    hh, mm = clock(at) if at else _clock_of(now, minutes)
    rule = dict(type='daily', hh=hh, mm=mm, tz=minutes)
    if at:
        return rule, first_clock(now, hh, mm, minutes)
    return rule, at_on(datetime.fromtimestamp(now, _tzinfo(minutes)).date() + timedelta(days=1), hh, mm, minutes)


def _clock_of(now, minutes):
    d = datetime.fromtimestamp(now, _tzinfo(minutes))
    return d.hour, d.minute


def first_clock(now, hh, mm, minutes):
    day = datetime.fromtimestamp(now, _tzinfo(minutes)).date()
    t = at_on(day, hh, mm, minutes)
    return t if t > now else at_on(day + timedelta(days=1), hh, mm, minutes)


def due(rule, first, now):
    """从 first（还没处理的那一次）到 now 这一刻，该做的次数和最近一次该做的时刻。first 之后还没到点就是 (0, None)。"""
    if now < first:
        return 0, None
    kind = rule['type']
    if kind == 'once':
        return 1, first
    if kind == 'every':
        count = int((now - first) // rule['secs']) + 1
        return count, first + (count - 1) * rule['secs']
    day = datetime.fromtimestamp(first, _tzinfo(rule['tz'])).date()
    count, latest = 0, None
    for step in range(MAX_STEPS):
        t = at_on(day + timedelta(days=step), rule['hh'], rule['mm'], rule['tz'])
        if t > now:
            break
        if t >= first - 1:
            count, latest = count + 1, t
    return count, latest


def after(rule, moment):
    """moment 之后的第一次是什么时候；只做一次的没有下一次（None）。"""
    kind = rule['type']
    if kind == 'once':
        return None
    if kind == 'every':
        if moment < rule['anchor']:
            return rule['anchor']
        return rule['anchor'] + (int((moment - rule['anchor']) // rule['secs']) + 1) * rule['secs']
    return first_clock(moment, rule['hh'], rule['mm'], rule['tz'])


def words(rule):
    """给人看的一句：多久一次、几点。"""
    where = '' if rule.get('tz') is None else f'（{fmt_zone(rule["tz"])}）'
    if rule['type'] == 'once':
        return '只做一次' + where
    if rule['type'] == 'daily':
        return f'每天 {rule["hh"]:02d}:{rule["mm"]:02d}' + where
    secs = rule['secs']
    span = f'{secs // 86400} 天' if secs % 86400 == 0 else f'{secs // 3600} 小时' if secs % 3600 == 0 else f'{secs // 60} 分钟'
    return f'每 {span}一次' + where


def fmt_zone(minutes):
    sign = '+' if minutes >= 0 else '-'
    return f'UTC{sign}{abs(minutes) // 60}' + (f':{abs(minutes) % 60:02d}' if abs(minutes) % 60 else '')


def show(moment, minutes=None):
    if moment is None:
        return '没有下一次'
    try:
        return datetime.fromtimestamp(moment, _tzinfo(minutes)).strftime('%Y-%m-%d %H:%M') + ('' if minutes is None else f' {fmt_zone(minutes)}')
    except (OverflowError, OSError, ValueError):
        return '（时间超出范围）'
