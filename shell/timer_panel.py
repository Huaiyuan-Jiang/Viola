"""窗口里「定时」一页的后台（plugins/timer 的用户那一头）。

读：把这个项目的定时事项和最近的记录整理成页面要的样子，只给结构化的字段，不给成句的话（页面上的字由页面自己的模板出）。
写（同意、拒绝、暂停、恢复、删掉）：一律经 timer 插件自己的命令（approve、remove、pause、resume）和它的闸门，这里不另开一条改文件的路。
这些命令以用户自己的身份跑（没有成员身份）：整个桥接只有用户自己的窗口能说话，AI 成员碰不到这里。
每一步都带页面上看到的那一版（version）：事项在页面画出来以后被改过、删过，就不做，让页面重读，免得用户点的同意落在一件和眼前不一样的事上。
"""
import hashlib
import importlib
import importlib.util
import json
import shlex
import sys
import time
from pathlib import Path

PACKAGE = '_creator_timer_panel'
HERE = Path(__file__).resolve().parent.parent / 'plugins' / 'timer'
RECENT = 10
WIDE = 60   # 找「上一次是不是补做」时往回看的记录条数
OPS = {'approve': 'approve', 'reject': 'remove', 'pause': 'pause', 'resume': 'resume', 'remove': 'remove'}


def modules():
    """timer 插件的 main、book、driver、spec；第一次用时才读进来。"""
    if PACKAGE + '.main' not in sys.modules:
        spec = importlib.util.spec_from_file_location(PACKAGE, HERE / '__init__.py', submodule_search_locations=[str(HERE)])
        package = importlib.util.module_from_spec(spec)
        sys.modules[PACKAGE] = package
        try:
            spec.loader.exec_module(package)
            importlib.import_module(PACKAGE + '.main')
        except BaseException:
            for name in [n for n in sys.modules if n == PACKAGE or n.startswith(PACKAGE + '.')]:
                sys.modules.pop(name, None)
            raise
    return tuple(sys.modules[PACKAGE + '.' + n] for n in ('main', 'book', 'driver', 'spec'))


def version_of(item):
    """页面画出来的这一项的指纹：要做的话或命令、几点做、谁定的、什么状态、在哪个项目做、名字、错过了补不补和补多久。变了就不是用户同意时看到的那一件。
    不含下一次的钟点和「上一次」：宿主每做一次都改它们，含进来用户一点就成了「变过了」。"""
    try:
        what = item['text'] if item.get('kind') == 'say' else list(item.get('argv') or [])
        raw = json.dumps([item.get('id'), item.get('kind'), what, item.get('sched'), item.get('created_at'), item.get('created_by'), item.get('status'),
                          item.get('work'), item.get('name'), item.get('missed'), item.get('grace')],
                         ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        raw = repr(item)
    return hashlib.sha256(raw.encode('utf-8', 'replace')).hexdigest()[:16]


def source_of(item):
    """谁定的：self 用户自己、viola_pending Viola提的还在等、viola_approved Viola提的用户同意了、viola_pref 按免确认清单直接生效。
    只认插件自己写得出来的那几种样子（用户定的一定是 created_by、approved_by 都是 owner，而且不在等同意）。对不上的（没写谁定的、写成别的成员、
    写成用户却没有同意的痕迹）是有人直接改过事项文件，不当成用户自己定的，抛 KeyError 让这一项按写坏了的显示。"""
    by, status, approved = item.get('created_by'), item.get('status'), item.get('approved_by')
    if by == 'owner':
        if approved != 'owner' or status == 'pending':
            raise KeyError('approved_by')
        return 'self'
    if by != 'viola':
        raise KeyError('created_by')
    if status == 'pending':
        return 'viola_pending'
    if isinstance(approved, str) and approved.startswith('偏好'):
        return 'viola_pref'
    if approved not in ('owner', '用户的答复'):
        raise KeyError('approved_by')
    return 'viola_approved'


def number(value, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value in (float('inf'), float('-inf')):
        return None
    return value if (low is None or value >= low) and (high is None or value <= high) else None


def sched_of(spec, rule):
    kind = rule.get('type')
    if kind not in ('daily', 'every', 'once'):
        raise KeyError('type')
    tz = rule.get('tz')
    out = dict(type=kind, tz=tz if isinstance(tz, int) and not isinstance(tz, bool) else None)
    out['tzLabel'] = spec.fmt_zone(out['tz']) if out['tz'] is not None else None
    if kind == 'daily':
        out.update(hh=int(rule['hh']), mm=int(rule['mm']))
    elif kind == 'every':
        out.update(secs=int(rule['secs']), at=number(rule.get('anchor')))
    else:
        out.update(at=number(rule.get('at')))   # 只做一次的那个钟点：做完以后 next_due 是空的，页面靠它显示是哪一次
    return out


def one(item, spec, now, home=None):
    """一项事项变成页面要的字段；写坏了的只留编号，标 broken。home 是这个项目在用户文件夹里的位置（book.key）。
    事项里写的项目不是它的也算写坏了：宿主照事项里写的项目去做，显示在这一页、做却做到别的项目上。"""
    ident = item.get('id') if isinstance(item, dict) else None
    try:
        kind = item['kind']
        if home is not None and (not isinstance(item.get('work'), str) or home != modules()[1].key(item['work'])):
            raise KeyError('work')
        if kind not in ('say', 'cmd') or item['status'] not in ('pending', 'active', 'paused', 'done'):
            raise KeyError('kind')
        last = item.get('last') if isinstance(item.get('last'), dict) else {}
        row = dict(id=ident, name=str(item.get('name') or '')[:40], kind=kind, status=item['status'], source=source_of(item),
                   sched=sched_of(spec, item['sched']), nextDue=number(item.get('next_due')), missed=item.get('missed') if item.get('missed') in ('catch', 'skip') else 'catch',
                   grace=number(item.get('grace'), 0, 24 * 366), version=version_of(item), broken=False,
                   last=dict(t=number(last.get('t')), event=str(last.get('event') or '')[:20], why=str(last.get('why') or '')[:1500], missed=int(number(last.get('missed'), 0, 100000) or 0)) if number(last.get('t')) is not None else None)
        if kind == 'say':
            row['text'] = str(item['text'])[:2000]
        else:
            row['command'] = shlex.join(str(w) for w in item['argv'])[:2000]
        row['pastOnce'] = row['sched']['type'] == 'once' and row['status'] in ('pending', 'paused') and (row['nextDue'] or 0) <= now
        return row
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):   # AttributeError：sched、last 这类写成了不是字典的
        return dict(id=ident if isinstance(ident, str) else '?', broken=True, version=version_of(item) if isinstance(item, dict) else '')


def view(folder):
    """这个项目的定时事项（按编号）和最近几条做的记录。用户文件夹不明或不能用时 items 是空的、stored 是 False。"""
    main, book, driver, spec = modules()
    now = time.time()
    place = book.folder(folder)
    rows = book.items(folder) if place is not None else {}
    every = []
    for r in driver.recent(folder, WIDE):
        if isinstance(r, dict) and number(r.get('t')) is not None:
            every.append(dict(t=r['t'], id=str(r.get('id') or '')[:12], event=str(r.get('event') or '')[:20], why=str(r.get('why') or '')[:1500],
                              missed=int(number(r.get('missed'), 0, 100000) or 0), catchUp=bool(r.get('catch_up'))))
    home = book.key(folder)
    items = [one(item, spec, now, home) if book.belongs(folder, item) else
             dict(id=item['id'], broken=True, version=version_of(item)) for item in rows.values()]
    for row in items:   # 事项里记的「上一次」不带补做的标记，到记录里找同一次（同一项、同一结果、钟点差不过一个命令的最长等待）
        last = row.get('last')
        if last:
            last['catchUp'] = any(r['catchUp'] and r['id'] == row['id'] and r['event'] == last['event'] and 0 <= r['t'] - last['t'] <= 900 for r in every)
    return dict(ok=True, now=now, stored=place is not None, items=items, runs=every[-RECENT:][::-1])


def act(op, folder, ident, version):
    """同意、拒绝、暂停、恢复、删掉其中一件。回 ok；做不了时 code 说为什么：gone（已经没有这一项）、changed（和页面上看到的不一样）、past（只做一次的钟点已过）、failed（插件没做成，why 是它回的话）。"""
    if op not in OPS:
        raise ValueError('不认识的操作。')
    main, book, driver, spec = modules()
    if not isinstance(ident, str) or not book.ID.fullmatch(ident) or not isinstance(version, str):
        return dict(ok=False, code='changed')
    item = book.read(folder, ident)
    if item is None:
        return dict(ok=False, code='gone', view=view(folder))
    if version_of(item) != version:
        return dict(ok=False, code='changed', view=view(folder))
    past = isinstance(item.get('sched'), dict) and item['sched'].get('type') == 'once' and (number(item.get('next_due')) or 0) <= time.time() and op in ('approve', 'resume')
    if op == 'approve' and item.get('status') != 'pending':
        return dict(ok=False, code='changed', view=view(folder))
    ctx = dict(work=str(folder), scratch='.creator/scratch', max_width=1568, seat=None, job=None, title='')
    ctx['expected_item'] = item
    out = main.run([OPS[op], ident], ctx)
    text, code = out if isinstance(out, tuple) else (str(out), 0)
    seen = book.read(folder, ident)
    if code == 3:
        return dict(ok=False, code='changed', view=view(folder))
    if (past and op == 'resume') or (code == 4 and seen is None):
        return dict(ok=False, code='past', view=view(folder))
    if code != 0:
        return dict(ok=False, code='failed', why=str(text)[:600], view=view(folder))
    after = one(seen, spec, time.time()) if seen is not None and op in ('approve', 'pause', 'resume') else None
    return dict(ok=True, op=op, id=ident, nextDue=after['nextDue'] if after else None, view=view(folder))
