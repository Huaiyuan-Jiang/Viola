"""只从已保存的项目消息、目标卡和任务结果取出有用的内容。绝不回放原命令。"""
import json
import re
from collections import deque

from . import workspace as w


def lines(file):
    if not file.is_file() or file.stat().st_nlink != 1:
        return
    with file.open('rb') as stream:
        while raw := stream.readline(1024 * 1024):
            if not raw.endswith(b'\n'):
                while raw and not raw.endswith(b'\n'):
                    raw = stream.readline(1024 * 1024)
                continue
            try:
                event = json.loads(raw)
                if isinstance(event, dict):
                    yield event
            except (ValueError, RecursionError):
                continue


def messages(work):
    for event in lines(w.safe(work, '.creator', 'events.jsonl')):
        if event.get('kind') != 'msg':
            continue
        text = w.show(event.get('text'), 16000)
        if text:
            yield dict(sender=w.show(event.get('sender'), 80), to=w.show(event.get('to'), 80), text=text,
                       message=event.get('id'), time=event.get('t'))


def job_dirs(work):
    home = w.safe(work, '.creator', 'jobs')
    for d in sorted((p for p in home.glob('*') if re.fullmatch(r'[1-9][0-9]{0,8}',p.name)),
                    key=lambda p: int(p.name), reverse=True):
        try:
            if d.is_dir() and w.safe(home, d.name) == d:
                yield d
        except (OSError, ValueError):
            continue


def field(folder, name):
    try:
        return w.read(w.safe(folder, name+'.json'))
    except (OSError, ValueError, RecursionError):
        return {}


def job_info(d):
    result, card = field(d, 'result'), field(d, 'card')
    return dict(job=int(d.name), seat=w.show(result.get('seat'), 80), status=result.get('status'),
                task=w.show(card.get('task'), 2400), reply=w.show(result.get('reply'), 2400))


def jobs(work):
    for d in job_dirs(work):
        info = job_info(d)
        if info['status'] == 'done' and info['task']:
            yield info


def search(work, term, limit=100):
    term = w.clean(term, 120).casefold()
    def match(text, sender, job, kind, **extra):
        index = text.casefold().find(term)
        if index >= 0:
            return dict(text=text[max(0,index-80):index+len(term)+120], sender=sender, kind=kind, job=job, **extra)
    recent = deque(maxlen=limit)
    for row in messages(work):
        if hit := match(row['text'], row['sender'], None, 'message', message=row['message']):
            recent.append(hit)
    hits = list(reversed(recent))
    for d in job_dirs(work):
        if len(hits) >= limit:
            break
        result = field(d, 'result')
        card = field(d, 'card')
        seat, number = w.show(result.get('seat'), 80), int(d.name)
        for k in ('task','reply','why','checks','goal','acceptance'):
            text = w.show(result.get(k) or card.get(k), 16000)
            if hit := match(text, seat, number, k):
                hits.append(hit)
        changed = result.get('changed')
        for file in changed if isinstance(changed,list) else ():
            if hit := match(w.show(file), seat, number, 'file'):
                hits.append(hit)
            if len(hits) >= limit:
                break
    return hits[:limit]


def tool_name(event):
    # 成员用了哪一项工具可以复用。原命令和文件名、密钥、路径都不放进做法。
    name = event.get('canon') or event.get('name')
    if not isinstance(name, str) or not re.fullmatch('[A-Za-z0-9_.-]{1,60}', name):
        return ''
    args = event.get('args')
    cmd = args.get('command') if isinstance(args, dict) else None
    if isinstance(cmd, list) and all(isinstance(p,str) for p in cmd):
        cmd = ' '.join(cmd)
    if isinstance(cmd, str) and (m := re.search(r'\btool\.py["\x27]?\s+([a-z][a-z0-9_-]{0,30})\b(?:\s+([a-z][a-z0-9_-]{0,30})\b)?', cmd)):
        op, sub = m.groups()
        if sub and op in ('cut','material','previs','studio','ask','tell','check','spawn'):
            return op+' '+sub
        return op
    return name


def draft(work, number):
    number = w.job_number(number)
    d = w.safe(work, '.creator', 'jobs', str(number))
    info = job_info(d)
    if info['status'] != 'done' or not info['task']:
        raise ValueError
    card = field(d, 'card')
    steps, tools = [], {}
    for e in lines(w.safe(d, 'events.jsonl')):
        if e.get('kind') == 'tool' and isinstance(e.get('id'), (int,str)):
            tools[e['id']] = tool_name(e)
        if e.get('kind') == 'tool_end' and e.get('ok') is not False and isinstance(e.get('id'), (int,str)):
            name = tools.pop(e['id'], None)
            if name and (not steps or steps[-1] != name):
                steps.append(name)
        if len(steps) >= 40:
            break
    text = ['本次要做的事是'+info['task'], '由'+(info['seat'] or 'Viola')+'负责。']
    if steps:
        text.append('按这次成功使用的工具顺序安排工作。'+'、'.join(steps)+'。')
    for k in ('acceptance','checks','done','criteria','goal'):
        values = card.get(k)
        for item in values if isinstance(values, list) else [values]:
            if item := w.show(item,400):
                text.append('验收时核对'+item)
    if info['reply']:
        text.append('上次的交付说明供核对。'+info['reply'][:800])
    return dict(name=info['task'].splitlines()[0][:60], text=w.clean('\n'.join(text)[:8000],8000), steps=steps, job=number)


def pending(folder):
    # 插件不加载核心，按项目消息里的有效提问和答复计数。读不全时不报零。
    try:
        seats = w.read(w.safe(folder,'.creator','project.json'))['seats']
        log = w.safe(folder,'.creator','events.jsonl')
        if log.stat().st_nlink != 1:
            return None
        asks, answered, seen = {}, set(), set()
        with log.open('rb') as stream:
            while line := stream.readline(1024 * 1024):
                if not line.endswith(b'\n'):
                    return None
                event = json.loads(line)
                if event.get('kind') != 'msg':
                    continue
                key = event['id']
                if key in seen:
                    continue
                seen.add(key)
                if event.get('re'):
                    answered.add(event['re'])
                if event.get('ask') and event.get('to') == 'owner':
                    asks[key] = event['sender']
        open_ids = asks.keys() - answered
        if any(asks[k] not in seats for k in open_ids):
            return None
        return len(open_ids)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return None


def lane_info(work, key, row, detail=False, prompts=None):
    folder = w.safe(work.parent, '创作草稿-'+w.ident(key))
    if row.get('dir') != folder.name or row['identity'] != w.token(folder):
        raise ValueError
    d = next(job_dirs(folder), None)
    job = job_info(d) if d else {}
    status = job.get('status')
    status = ('done' if status == 'done' else 'waiting' if status == 'waiting' else
              'failed' if status else 'uncertain')
    count = pending(folder) if prompts is None else len(prompts)
    if count:
        status = 'waiting'
    elif count is None:
        status = 'uncertain'
    value = dict(id=key, name=row['name'], text=row['text'], status=status, last=job.get('reply','')[:800],
                 questions=count, collected=row.get('collected',[]), at=row.get('at',0))
    if detail:
        value['messages'] = list(deque(messages(folder), maxlen=80))
    return value


def lanes(work):
    for key, row in w.records(w.private(work,'lanes')):
        try:
            yield lane_info(work, key, row)
        except (ValueError, KeyError, OSError):
            continue
