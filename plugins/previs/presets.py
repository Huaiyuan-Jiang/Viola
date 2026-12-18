"""预设库：插件文件夹里的 presets.json（编辑页读同一份）。按中文名、英文 id 或常见说法找。"""
import json
from pathlib import Path

from .scene import Bad

KINDS = {'scenes': '布景', 'props': '道具', 'actors': '人物', 'poses': '姿势', 'rigs': '机位', 'moves': '运动', 'setups': '成套', 'coverage': '套镜'}
ALIAS = {'过肩镜头': '过肩', 'ots': '过肩', '正反打镜头': '正反打', '推': '缓推', '推镜头': '缓推', '拉': '缓拉', '拉镜头': '缓拉',
         '摇': '右摇', '移': '右移', '横移': '右移', '环拍': '环绕', '绕': '环绕', '升降': '升', '固定机位': '固定', '定镜': '固定',
         '站立': '站', '站着': '站', '坐下': '坐', '坐着': '坐', '躺下': '躺', '跪下': '跪', '走路': '走', '跑步': '跑',
         '双人中景': '两人中景', '双人': '两人中景', '两人': '两人中景', '全身': '全景', '半身': '中景', '大全景': '远景',
         '会议': '会议室', '房间': '客厅', '室内': '客厅', '家': '客厅', '马路': '街道', '街': '街道', '店': '小店铺', '商店': '小店铺',
         '对话': '两人对话', '对坐': '两人对坐', '围坐': '多人围坐', '桌子': '方桌', '车': '汽车', '轿车': '汽车', '椅': '椅子'}
_CACHE = {}


def lib():
    if 'doc' not in _CACHE:
        p = Path(__file__).with_name('presets.json')
        _CACHE['doc'] = json.loads(p.read_bytes().decode('utf-8'))
    return _CACHE['doc']


def is_actor(preset):
    return len(preset['objects']) == 1 and preset['objects'][0]['kind'] == 'person'


def items(kind):
    d = lib()
    if kind == 'actors':
        return [p for p in d['props'] if is_actor(p)]
    if kind == 'coverage':
        return [{'id': k, 'name': k} for k in d['coverage']]
    return d[kind]


def visible_items(kind):
    """循环中的辅助帧保留在库里供关键帧使用，不单列为可选姿势。"""
    return (it for it in items(kind) if not it.get('cycle'))


def pose_label(name):
    for it in items('poses'):
        if it.get('cycle') and name in (it['name'], it['id']):
            return it['cycle']
    return name


def search(query, kind=None, category=None):
    """与编辑页一样，各词都匹配才列出。全名、别名和编号排在局部匹配之前。"""
    words = query.casefold().split()
    needle = ' '.join(words)
    matches = []
    for p in items('props'):
        if kind in ('props', 'actors') and is_actor(p) != (kind == 'actors'):
            continue
        if category and p.get('category') != category:
            continue
        names = [p['name'], p['id'], *p.get('aliases', [])]
        hay = ' '.join([*names, p.get('category', ''), p.get('about', '')]).casefold()
        if all(word in hay for word in words):
            rank = 0 if needle in (n.casefold() for n in names) else 1 if needle == p.get('category') else 2
            matches.append((rank, p))
    return [p for _, p in sorted(matches, key=lambda pair: pair[0])]


def search_text(query, kind=None, category=None):
    rows = search(query, kind, category)
    if not rows:
        return '没找到匹配的预设。用 previs presets 道具 或 previs presets 人物 看全名。'
    lines = [f'找到 {len(rows)} 项。用 previs add 场景名 {rows[0]["name"]} 放入第一项，也可以写别名。']
    for p in rows:
        more = '，'.join(filter(None, (p.get('category'), '、'.join(p.get('aliases', [])))))
        label = f'（{more}）' if more else ''
        about = p.get('about', '').rstrip('。')
        lines.append(f'{p["name"]}{label}。{about}。' if about else p['name'] + label)
    return '\n'.join(lines)


def find(kind, name):
    raw = str(name).strip()
    want = ALIAS.get(raw, raw)
    for it in items(kind):
        if it['name'] == want or it['id'] == want:
            return it
    if kind in ('props', 'actors'):
        for it in items(kind):
            if raw.casefold() == it['id'].casefold() or raw.casefold() in (s.casefold() for s in it.get('aliases', [])):
                return it
        matches = search(raw, kind if kind == 'actors' else None)
        if len(matches) == 1:
            return matches[0]
        if matches:
            choices = '、'.join(p['name'] for p in matches[:10])
            raise Bad(f'「{raw}」能找到多项，请写完整名称。可选 {choices}。')
        raise Bad(f'没有叫「{raw}」的预设。用 previs search 关键词 搜索物件和人物。')
    have = '、'.join(it['name'] for it in visible_items(kind))
    raise Bad(f'没有叫「{name}」的{KINDS[kind]}预设。有：{have}。')


def find_any(name, kinds):
    for k in kinds:
        try:
            return k, find(k, name)
        except Bad:
            pass
    raise Bad(f'没有叫「{name}」的预设。布景有：{"、".join(x["name"] for x in items("scenes"))}；成套（布景加人加镜头）有：{"、".join(x["name"] for x in items("setups"))}。')


def pose(name):
    if name == '站着说话':
        joints = {k: v for k, v in find('poses', '坐着说话')['joints'].items() if k.startswith(('arm_', 'forearm_'))}
        return dict(id='speak', name=name, joints=joints)
    return find('poses', name)


def coverage(name):
    d = lib()['coverage']
    want = ALIAS.get(str(name).strip(), str(name).strip())
    if want not in d:
        raise Bad(f'没有叫「{name}」的套镜。有：{"、".join(d)}。')
    return d[want]


def listing(kind=None):
    names = {v: k for k, v in KINDS.items()}
    kinds = [names.get(kind, kind)] if kind else list(KINDS)
    out = []
    for k in kinds:
        if k not in KINDS:
            raise Bad(f'预设分这几类：{"、".join(KINDS.values())}。')
        if k == 'coverage':
            rows = [f'{n}（{len(v)} 步：{"、".join(s["rig"] for s in v)}）' for n, v in lib()['coverage'].items()]
        else:
            rows = [f'{it["name"]}' + (f'：{it["about"]}' if kind and it.get('about') else '') for it in visible_items(k)
                    if k != 'props' or not is_actor(it)]
        out.append(f'{KINDS[k]}：' + ('\n  ' if kind else '') + ('\n  ' if kind else '、').join(rows))
    return '\n'.join(out)
