"""按次扣用户账号积分、软件又报不了价的外部工具（目录里标了 ask_each_call 的，比如即梦）：每次调会花钱的函数前，都要用户在窗口里答应一句带标记的问话。

只认软件记在用户文件夹 答复/ 里的用户答复（core/events.py 的 append_answer 写，项目里的 AI 写不到，成员转述的不算），
而且只看带这个标记的最近一句：最近一句是答应、还没用过，才放这一次；一次答应只管一次调用，用过的记在用户文件夹的 外部工具_用掉的同意.json。
桥接插件（main.py）和本机启动器的中继（tools/mcp_launch.py）调用前都先问这里。
"""
import hashlib
import json
import os
import re
from pathlib import Path

from . import config

USED = '外部工具_用掉的同意.json'
TAG = '（{name} 扣积分 {function}）'
FREE = re.compile(r'^(get|list|query|search|describe|check|fetch|read|find)(_|$)|_(status|info|list)$', re.I)   # 只查不做的函数，不问
ASK = ('{name} 的 {function} 会扣用户账号里的积分，软件报不了价，软件不让它直接调。先用 ask owner 问用户要出什么、会扣积分，'
       '问话末尾原样写「{tag}」；用户在窗口里答应了再调。一次答应只管一次调用。')


# 插件可以单独安装。扣费前对肯定、拒绝和追问的判断与生成工具保持一致。
YES = re.compile(r'可以|行|好|同意|确认|没问题|出吧|做吧|就这样|再出|再来|再试|继续|提交|交吧|发吧|出一|ok\b|okay|yes\b|sure|go\b|嗯', re.I)
NO = re.compile(r'不|别|没同意|否|取消|算了|等等|等一|等下|稍等|先停|再说|晚点|晚些|回头|改天|明天|以后再|想想|考虑|吗|[?？]|贵|'
                r'no\b|not\b|nope|don\'?t|stop|cancel|wait|later|hold', re.I)   # putting it off or asking back is not a yes: asking again costs nothing


def yes(said):
    said = ' '.join(str(said).split())
    return bool(YES.search(said)) and not NO.search(said)


def each_call(spec):
    """这个工具要不要每次问。从常用工具目录装的按目录里现在的标记算；目录读不到时，从目录装的一律要问（宁可多问一次）。"""
    preset = spec.get('preset')
    if not preset:
        return False
    listed = config.read_json(config.CATALOG, None)
    if not isinstance(listed, list):
        return True
    return any(isinstance(p, dict) and p.get('id') == preset and p.get('ask_each_call') for p in listed)


def answers(work):
    """用户对这个项目里的问话怎么答的：[{id, asked, said, t}]，读不到就是空的。"""
    path = config.user_dir() / '答复' / (hashlib.sha256(str(Path(work).resolve()).casefold().encode('utf-8')).hexdigest()[:24] + '.jsonl')
    rows = []
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').split('\n')[:-1]   # 最后一行可能还没写完
    except OSError:
        return []
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if isinstance(r, dict) and isinstance(r.get('asked'), str) and isinstance(r.get('said'), str) and isinstance(r.get('t'), (int, float)):
            rows.append(r)
    return rows


def check(name, function, work):
    """None：这次可以调（用掉了一个答应）；不然是给成员的那句话。"""
    if FREE.search(str(function)):
        return None
    tag = TAG.format(name=name, function=function)
    rows = [r for r in answers(work) if tag in r['asked']]
    path = config.user_dir() / USED
    book = config.read_json(path, {})
    book = book if isinstance(book, dict) else {}
    key = config.project_key(work)
    used = [u for u in book.get(key) or [] if isinstance(u, str)]
    last = rows[-1] if rows else None
    mark = f'{last.get("id")}@{last["t"]}' if last else ''
    if not last or mark in used or not yes(last['said']):
        return ASK.format(name=name, function=function, tag=tag)
    book[key] = (used + [mark])[-200:]
    try:   # 记不下这次用掉了，就不放：不然同一个答应能用好几次
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_text(json.dumps(book, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, path)
    except OSError:
        return f'软件没能在用户文件夹里记下这次答应，这次不调 {name} 的 {function}。'
    return None
