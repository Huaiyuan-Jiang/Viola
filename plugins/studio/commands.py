"""成员与窗口共用的项目操作。读取限于授权范围，写入和向其他项目传话要由人确认。"""
import json

from . import library
from . import workspace as w
from .assets import changes

HELP = """studio start "精剪" "剪正片" "预告" "剪竖版" "封面" "写文案" 一次提议一至三条独立任务。
studio lanes 看本项目各线进度，studio lane 编号 看对话和可收文件。
studio speak 编号 "补充要求" 提议插话，studio collect 编号 "成品/片名.mp4" 提议选收文件。
studio projects 看项目编号和进度，studio create "项目名" 提议新建。
studio dispatch "项目名或编号" "任务" 提议派活，studio relay "项目名或编号" "消息" 提议传话。
studio inbox 看待办数量和本项目提议，不能替用户同意。
studio jobs 查最近完成的任务，studio draft 任务号 查看建议做法。
studio save-flow 任务号 "名称" [修改后的做法] 提议保存，studio flows 查看可用流程。
studio use-flow 流程编号 "这次的要求" 提议复用。studio search "关键词" 搜本项目。
studio memory 读本项目绑定的客户要求，studio remember "客户名" "要求" 提议记录。
studio search-all "关键词" 请用户核对跨项目片段，studio results 读取最近一次同意交回的片段。项目编号和流程编号都必须照抄，不要猜。"""


def reply(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False), 0


def directory(work):
    mine = w.token(work)
    client = w.client_of(work)
    # 项目编号只供提议派活。默认不向其他项目透露客户名、项目名和路径。
    file = w.store('directory.json')
    if not file.exists():
        return []
    projects = w.read(file)['projects']
    return [dict(id=row['id'], current=mine == row['id'], code=row['code'], questions=row['questions'],
                 active=row['active'], name=row['name'] if mine == row['id'] or client and client == row['client'] else '')
            for row in projects]


def run(work, args):
    cmd, rest = args[0], args[1:]
    if not rest:
        if cmd == 'projects':
            if not (rows := directory(work)):
                w.safe(work,'.creator','studio').mkdir(exist_ok=True)
                return '请保持桌面打开，等看板同步后再运行 studio projects。', 1
            return reply(rows)
        if cmd == 'lanes':
            return reply(list(library.lanes(work)))
        if cmd == 'inbox':
            f = w.store('pending.json')
            return reply(dict(counts=w.read(f) if f.exists() else {}, requests=[r for _,_,r in w.proposals(work)]))
        if cmd == 'memory':
            return reply(w.memory(work))
        if cmd == 'jobs':
            return reply(list(library.jobs(work))[:30])
        if cmd == 'flows':
            return reply([dict(id=key,name=r['name']) for key,r in w.records(w.store('flows'))
                          if r.get('source') == w.token(work) or r.get('shared')])
    if cmd == 'start' and len(rest) in (2,4,6):
        return w.submit(work, dict(action='start',tasks=[dict(name=n,text=t) for n,t in zip(rest[::2],rest[1::2])]))
    if cmd in ('lane','collect') and rest:
        key = w.ident(rest[0])
        row = w.read(w.private(work, 'lanes', key+'.json'))
        info = library.lane_info(work,key,row,True)
        files = list(changes(work,key,w.safe(work.parent, row['dir'])))
        if cmd == 'lane' and len(rest) == 1:
            return reply(dict(lane=info,files=files))
        if cmd == 'collect' and len(rest) > 1:
            found = [dict(path=f['path'], version=f['version']) for f in files if f['path'] in rest[1:]]
            if len(found) == len(rest)-1:
                return w.submit(work, dict(action='collect',id=key,files=found))
    if cmd == 'speak' and len(rest)==2:
        return w.submit(work, dict(action='speak',id=rest[0],text=rest[1]))
    if cmd in ('dispatch','relay') and len(rest)==2:
        # 用户说出项目名就能派活，不要求复制编号。只匹配唯一的完整名称，写入提议前固定目标身份。
        query = w.clean(rest[0],120)
        projects = w.read(w.store('directory.json'))['projects']
        targets = [p for p in projects if p['id'] == query] or [p for p in projects if p['name'] == query]
        if len(targets) != 1 or targets[0]['id'] == w.token(work):
            raise ValueError
        return w.submit(work, dict(action='dispatch',mode='tell' if cmd=='relay' else 'task',
                                   target=targets[0]['id'],text=rest[1]))
    if cmd == 'create' and len(rest)==1:
        return w.submit(work, dict(action='create',name=rest[0]))
    if cmd == 'draft' and len(rest)==1:
        return reply(library.draft(work, rest[0]))
    if cmd == 'save-flow' and len(rest) in (2,3):
        value = library.draft(work, rest[0])
        return w.submit(work,dict(action='flowSave',job=value['job'],name=rest[1],
                                   text=rest[2] if len(rest)==3 else value['text']))
    if cmd == 'use-flow' and len(rest) in (1,2):
        return w.submit(work, dict(action='flowRun',id=rest[0],text=rest[1] if len(rest)==2 else ''))
    if cmd == 'search-all' and len(rest)==1:
        return w.submit(work,dict(action='search',text=rest[0]))
    if cmd == 'results' and not rest:
        file = w.private(work,'search.json')
        return reply(w.read(file) if file.exists() else {})
    if cmd == 'search' and len(rest)==1:
        return reply(library.search(work, rest[0]))
    if cmd == 'remember' and len(rest)==2:
        old = w.memory(work)
        if old and old['name'] != rest[0]:
            raise ValueError
        text = (old.get('text','')+'\n'+rest[1]).strip()
        return w.submit(work,dict(action='clientSave',id=old.get('id'),name=rest[0],text=text))
    raise ValueError
