"""桌面总管。项目清单由主进程提供。成员写入的提议只有在收件箱重新核实后才能执行。"""
import itertools
from pathlib import Path

from core.desk import project
from core.desk.rules import _held
from plugins.studio import library, workspace as w
from . import studio_lanes as drafts
from . import timer_panel

BAD = (OSError, ValueError, KeyError, TypeError, RecursionError, AttributeError)


def checked(work, expected):
    if w.token(work) != expected:
        raise ValueError


def clients():
    for key, c in w.records(w.store('clients')):
        yield dict(id=key, name=c['name'], text=c['text'], version=w.digest(c))


def bind(work, key):
    file = w.private(work, 'client.json')
    if key == '':
        file.unlink(missing_ok=True)
    else:
        w.read(w.store('clients', w.ident(key)+'.json'))
        w.write(file, dict(id=key))


def summary(work, cached=None):
    st = cached if cached else project.state(work, ask_desk=False)
    return dict(code=st.get('project',{}).get('code','idle'), active=sum(
        s.get('code') not in ('idle','waiting') for s in st.get('seats',[])),
        questions=len(st.get('for_owner',[])))


def directory(work, recents, publish=False):
    projects = []
    seen = set()
    for recent in recents:
        try:
            folder = Path(recent['folder'])
            key = w.token(folder)
            if key in seen or w.private(folder,'draft.json').exists():
                continue
            seen.add(key)
            projects.append(dict(id=key, name=w.show(recent.get('name') or folder.name,120),folder=str(folder),
                                 current=folder==work, client=w.client_of(folder), **summary(folder, recent.get('state'))))
        except BAD:
            continue
    if publish:
        file = w.store('directory.json')
        safe = dict(projects=[{k:v for k,v in p.items() if k not in ('folder','current')} for p in projects])
        if not file.exists() or w.read(file) != safe:
            w.write(file, safe)
    return projects


def prompts(folder):
    if not w.safe(folder,'.creator','project.json').exists():
        return []
    questions = project.state(folder,ask_desk=False).get('for_owner',[])
    return [dict(id=q['id'],sender=q['sender'],text=w.show(q.get('text'),16000)) for q in questions
            if type(q.get('id')) is int and isinstance(q.get('sender'),str)]


def lane(work, key, detail=False):
    row, folder = drafts.get(work,key)
    qs = prompts(folder)
    item = library.lane_info(work,key,row,detail,prompts=qs)
    result = dict(lane=item,folder=str(folder),questions=qs,identity=row['identity'])
    if detail:
        result.update(messages=item.pop('messages'),files=list(drafts.changes(work,key,folder)))
    return result


def lane_rows(work):
    for key,_ in w.records(w.private(work,'lanes')):
        try:
            yield lane(work,key)
        except BAD:
            continue


def review(work, body):
    row = dict(body)
    op = body['action']
    if op in ('speak','collect'):
        lane, _ = drafts.get(work, body['id'])
        row['targetName'] = lane['name']
    if op == 'flowRun':
        flow = w.read(w.store('flows', body['id']+'.json'))
        if not flow.get('shared') and flow['source'] != w.token(work):
            raise ValueError
        row.update(targetName=flow['name'], flowText=flow['text'])
    if op == 'clientSave' and body.get('id'):
        previous = w.memory(work)
        if not previous or previous['id'] != body['id']:
            raise ValueError
        row.update(targetName=previous['name'], previous=previous['text'],
                   version=w.digest(dict(name=previous['name'], text=previous['text'])))
    return row


def pending(p):
    folder = Path(p['folder'])
    for q in prompts(folder):
        if p.get('parent'):
            yield dict(kind='laneQuestion',sender=q['sender'],text=q['text'],question=q['id'],lane=p['lane'])
        else:
            yield dict(kind='question',sender=q['sender'],text=q['text'],question=q['id'])
    for item in timer_panel.view(folder).get('items',[]):
        if not item.get('broken') and item.get('status')=='pending':
            text = item.get('text') or item.get('command','')
            spec = timer_panel.modules()[3]
            schedule = spec.words(item['sched'])
            if item['sched']['type']=='once':
                schedule += ' ' + spec.show(item['nextDue'],item['sched'].get('tz'))
            if w.show(text, 4000):
                yield dict(kind='timer',sender='viola',text=text,timer=item['id'],version=item['version'],
                           detail=dict(schedule=schedule,kind=item['kind']))
    for key, marker, body in w.proposals(folder):
        try:
            yield dict(kind='request',sender='viola',text=body.get('text',''),detail=review(folder,body),marker=marker)
        except BAD:
            continue


def draft_projects(projects):
    for p in projects:
        work = Path(p['folder'])
        for key, _ in w.records(w.private(work,'lanes')):
            try:
                lane, folder = drafts.get(work,key)
                yield dict(id=lane['identity'],parent=p['id'],lane=key,folder=str(folder),
                           name=p['name']+' / '+lane['name'])
            except BAD:
                continue


def claim(work, marker, preview=None):
    # 先取走同意的这一份，防止双击或崩溃后自动投递第二次。校验内容后才信任。
    for key, current, body in w.proposals(work):
        if current != marker:
            continue
        shown = review(work,body)
        if preview is not None and shown != preview:
            raise ValueError
        inbox = w.safe(work,'.creator','studio','requests')
        file = w.safe(inbox,key+'.json')
        receipt = w.new_id()
        held = w.safe(inbox,receipt+'.claimed')
        file.rename(held)
        if w.read(held) != body:
            raise ValueError
        if 'version' in shown:
            body['version'] = shown['version']
        return dict(detail=body, receipt=receipt)
    raise ValueError


def search(work, projects, args, limit=500):
    text = w.clean(args['text'],120)
    hits = []
    for p in projects:
        if args.get('client') and args['client'] != p['client'] or args.get('target') and args['target'] != p['id']:
            continue
        home = Path(p['folder'])
        places = [(home, '')]
        for key,_ in w.records(w.private(home,'lanes')):
            try:
                places.append((drafts.get(home,key)[1],key))
            except BAD:
                pass
        for folder, key in places:
            try:
                for hit in library.search(folder,text,100):
                    hits.append(dict(target=p['id'], project=p['name'], folder=str(home), lane=key, **hit))
                    if len(hits) >= limit:
                        return dict(hits=hits, truncated=True)
            except BAD:
                continue
    return dict(hits=hits, truncated=False)


def action(work, args):
    op = args['action']
    if op == 'identify':
        return dict(id=w.token(work))
    if op in ('manager','pending','search'):
        projects = directory(work, args['recents'], op!='search')
        if op == 'search':
            return search(work,projects,args)
        if op == 'manager':
            return dict(projects=projects,clients=[dict(id=c['id'],name=c['name']) for c in clients()])
        items = []
        with_drafts = projects + list(draft_projects(projects))
        for p in with_drafts:
            try:
                for item in pending(p):
                    if item.get('detail',{}).get('action')=='search' and args.get('interactive'):
                        hits = search(work,projects,dict(text=item['text']),10)['hits']
                        item['detail']['hits'] = [{k:h[k] for k in ('project','sender','text')} for h in hits]
                    items.append(dict(project=p['name'],target=p['id'],**item))
            except BAD:
                continue
        return dict(projects=with_drafts,items=items)
    if op == 'counts':
        counts = args['counts']
        file = w.store('pending.json')
        if not file.exists() or w.read(file) != counts:
            w.write(file, counts)
        return {}
    if op == 'flows':
        return dict(flows=[dict(id=k, **row) for k,row in w.records(w.store('flows'))])
    if args.get('expected'):
        checked(work,args['expected'])
    if op == 'plan':
        tasks = w.tasks(args['tasks'])
        return dict(fingerprint=drafts.manifest(work,args.get('inputs'),len(tasks))[2])
    if op == 'prepare':
        return drafts.prepare(work,args['task'],args.get('inputs'),args.get('fingerprint'))
    if op == 'lanes':
        return dict(rows=sorted(lane_rows(work),key=lambda r:r['lane']['at'],reverse=True))
    if op in ('lane','address'):
        return lane(work,args['id'],op=='lane')
    if op == 'collect':
        return drafts.collect(work,args['id'],args['files'])
    if op == 'share':
        hits = args['hits']
        if not isinstance(hits,list) or len(hits)>10:
            raise ValueError
        w.write(w.private(work,'search.json'), dict(text=w.clean(args['text'],120),hits=[
            {key: w.clean(h[key],400,True) for key in ('project','sender','text')} for h in hits]))
        return {}
    if op == 'claim':
        return claim(work,args['marker'],args.get('preview'))
    if op == 'finishClaim':
        inbox = w.safe(work,'.creator','studio','requests')
        held = w.safe(inbox,w.ident(args['receipt'])+'.claimed')
        if args['state'] == 'retry':
            held.rename(w.safe(inbox,w.new_id()+'.json'))
        elif args['state'] == 'done':
            held.unlink()
        # 执行结果不明时只留原文，不放回可执行列表。
        return {}
    if op == 'clients':
        return dict(clients=list(clients()),client=w.client_of(work))
    if op == 'bind':
        bind(work,args['id'])
        return {}
    if op == 'clientSave':
        key = w.ident(args['id']) if args.get('id') else w.new_id()
        file = w.store('clients',key+'.json')
        file.parent.mkdir(parents=True, exist_ok=True)
        with _held(file.with_suffix('.lock')):
            if args.get('id'):
                now = w.read(file)
                if 'version' in args and args['version'] != w.digest(now):
                    raise ValueError
            if args.get('fromRequest') and (w.client_of(work) or '') != (args.get('id') or ''):
                raise ValueError
            w.write(file, dict(name=w.clean(args['name'],80),text=w.clean(args['text'],8000)))
        if args.get('fromRequest'):
            bind(work,key)
        return dict(id=key)
    if op == 'jobs':
        return dict(jobs=list(itertools.islice(library.jobs(work),100)))
    if op == 'flowDraft':
        return library.draft(work,args['job'])
    if op == 'flowSave':
        number = args.get('job')
        if number is not None:
            number = library.draft(work,number)['job']
        key = w.new_id()
        w.write(w.store('flows',key+'.json'), dict(name=w.clean(args['name'],80),text=w.clean(args['text'],8000),
                                                     source=w.token(work),job=number,shared=args.get('shared') is True))
        return dict(id=key)
    if op == 'flowRemove':
        w.store('flows',w.ident(args['id'])+'.json').unlink()
        return {}
    if op == 'flowRun':
        row = w.read(w.store('flows',w.ident(args['id'])+'.json'))
        if args.get('fromRequest') and not row.get('shared') and row['source'] != w.token(work):
            raise ValueError
        return dict(name=row['name'], text=w.clean(row['text']+'\n'+w.clean(args.get('text',''),4000,True),14000))
    raise ValueError


def handle(work,args):
    try:
        return dict(ok=True, **action(work,args))
    except BAD:
        return dict(ok=False,code='invalid')
