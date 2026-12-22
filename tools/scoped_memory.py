"""把已确认的条目留在用户本机的记忆池。作用范围由项目身份、已绑定的客户和确认卡共同决定。"""
import os
import re
from pathlib import Path

from core.gate import facts
from plugins.studio import workspace

LOCAL = re.compile(r'这(?:[档部套期条支场集次回]|个(?:节目|项目|客户|片|系列|品牌|专题|专栏|频道|素材|视频))|本(?:期|集|片|项目|次|栏目)|节目|客户|甲方|系列|栏目|频道|品牌方|素材里|仅限|只在|this (?:client|series|episode|project|show)', re.I)
PAY = re.compile(r'(?:免|不用|无需|默认|自动|直接|一直|跳过).{0,12}(?:确认|授权|同意|支付|付费|花钱|扣款|扣费|扣积分|充值)|(?:付费|花钱|扣款|扣积分|付款).{0,8}(?:同意|确认|授权|随便|不限|不用问)')
RANK = {'客户': 1, '系列': 2, '项目': 3, '素材': 4}


def identity(work):
    """客户与项目沿用工作室的绑定。旧环境缺少绑定时，不能跨项目套客户偏好。"""
    work = Path(work).resolve()
    token = workspace.token(work)
    client = workspace.client_of(work) if os.environ.get('CREATOR_USER_DIR') else ''
    return token, client


def stamp(work, asset):
    if not asset or Path(asset).is_absolute() or '..' in Path(asset).parts or ':' in asset:
        return None
    p = Path(work).resolve()
    if not (p / asset).resolve().is_relative_to(p) or not (p / asset).is_file():
        return None
    version = facts.ident(p, asset)
    return version if isinstance(version, list) else None


def scope_for(work, row, check_text):
    """已限定的说法缺少客户或系列时留在本项目，不推成个人习惯。"""
    kind = row.get('scope')
    category = row.get('kind') or '偏好'
    if not kind and (LOCAL.search(row['text']) or row.get('measured') or category != '偏好'):
        kind = '项目'
    if not kind or kind == '个人' and category == '偏好' and not row.get('measured') and not LOCAL.search(row['text']):
        return None
    if category not in ('偏好', '事实', '选择'):
        raise ValueError('记忆类型不正确。')
    project, client = identity(work)
    if kind == '素材':
        asset = check_text(row.get('asset'))
        version = stamp(work, asset)
        if not version:
            raise ValueError('没有可核对版本的素材。')
        return dict(kind=kind, key=project, client=client, asset=asset, version=version, label='素材 ' + Path(asset).name)
    if kind == '系列' and row.get('series'):
        name = check_text(row['series'])
        if len(name) > 60:
            raise ValueError('系列名过长。')
        return dict(kind=kind, key=name, client=client, label='系列 ' + name)
    if kind == '客户' and client:
        current = workspace.memory(Path(work).resolve())
        return dict(kind=kind, key=client, client=client, label='客户 ' + current['name'])
    return dict(kind='项目', key=project, client=client, label='项目 ' + Path(work).name)


def needs_binding(pool, work, scope):
    return (scope['kind'] == '系列'
            and pool.get('series', {}).get(identity(work)[0]) != [scope['client'], scope['key']])


def bind(pool, work, item):
    s = item['scope']
    project, client = identity(work)
    if (client != s['client'] or s['kind'] in ('项目', '素材') and s['key'] != project
            or item.get('origin') and item['origin'] != project
            or s['kind'] == '素材' and stamp(work, s['asset']) != s['version']):
        raise ValueError('项目、客户或素材已经变化，不能沿用这张确认卡。')
    if s['kind'] == '系列':
        pool.setdefault('series', {})[project] = [client, s['key']]


def applicable(pool, work, assets=()):
    if not any(i.get('scope') and i['status'] == 'approved' for i in pool['items']):
        return []
    try:
        project, client = identity(work)
        series = pool.get('series', {}).get(project)
        requested = {Path(f) for f in assets}
        found = []
        for it in pool['items']:
            s = it.get('scope')
            if it['status'] != 'approved' or not s or s['client'] != client:
                continue
            kind, key = s['kind'], s['key']
            if (kind == '项目' and key == project
                    or kind == '客户' and client and client == key
                    or kind == '系列' and series == [client, key]
                    or kind == '素材' and key == project and Path(s['asset']) in requested
                    and stamp(work, s['asset']) == s['version']):
                found.append(it)
        return sorted(found, key=lambda i: (RANK[i['scope']['kind']], i['id']))
    except (KeyError, ValueError, OSError, TypeError, RecursionError):
        return []


def approved(pool):
    return [dict(id=i['id'], topic=i['topic'], text=i['text'], scope=i['scope']['label'], kind=i.get('kind', '偏好'), clash=[])
            for i in pool['items'] if i.get('scope') and i['status'] == 'approved']


def conflict(items, scope, skip=None):
    return [i for i in items if i.get('scope') == scope and i.get('kind', '偏好') == '偏好'
            and i['status'] == 'approved' and i['id'] != skip]
