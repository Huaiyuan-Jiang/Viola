"""算一个预设这次用的参数：预设给默认值，记忆（用户记下的偏好）盖过预设，这件活里用户亲口说的再盖过记忆；底线谁都盖不了。

给「记忆」那条线的接口就是 resolve() 和 memory_for()：
- 记忆写成 {"全部": {参数: 值}, "预设名或编号": {参数: 值}}，参数写 key（loudness_lufs）或界面上的叫法（整片响度）都认；
- memory_for(preset, data) 取出对这个预设生效的那一份（「全部」先放，预设自己的后放、盖过「全部」）；
- resolve(preset, layers) 按 layers 的先后一层层盖（后面的赢），返回每个参数的值、来源，和没被采用的原因。"""

ALL = ('全部', '*')


def _plain(text):
    return str(text).replace(' ', '').replace('档', '').casefold()


def find_param(params, name):
    """参数按 key 或叫法找，空格和「档」字不算。"""
    want = _plain(name)
    return next((p for p in params if _plain(p['key']) == want or _plain(p['label']) == want), None)


def memory_for(preset, data):
    """记忆文件里对这个预设生效的部分：「全部」那一节先放，写着这个预设名字、编号或英文名的那一节后放。"""
    if not isinstance(data, dict):
        return {}
    names = {_plain(preset['id']), _plain(preset['name']), _plain(preset.get('en', '')), str(preset.get('number', ''))}
    out = {}
    for section, values in data.items():
        if isinstance(values, dict) and str(section) in ALL:
            out.update(values)
    for section, values in data.items():
        if isinstance(values, dict) and str(section) not in ALL and _plain(section) in names:
            out.update(values)
    return out


def check_value(param, value):
    """(用的值, 不采用的原因)。原因不为空就不采用，照旧用上一层的值。"""
    if param['kind'] == '底线':
        return None, f'「{param["label"]}」是底线，不能改'
    if 'range' in param:
        try:
            number = float(str(value).strip().lower().removesuffix(param.get('unit', '').lower()).strip())
        except ValueError:
            return None, f'「{param["label"]}」要写数，写的是「{value}」'
        low, high = param['range']
        if not low <= number <= high:
            return None, f'「{param["label"]}」要在 {low} 到 {high} 之间，写的是 {value}'
        return (int(number) if number == int(number) and isinstance(param['value'], int) else number), ''
    if 'choices' in param:
        hit = next((c for c in param['choices'] if _plain(c) == _plain(value)), None)
        if hit is None:
            hit = next((c for c in param['choices'] if _plain(value) and _plain(value) in _plain(c)), None)
        if hit is None:
            return None, f'「{param["label"]}」只能选：{"、".join(param["choices"])}；写的是「{value}」'
        return hit, ''
    text = str(value).strip()
    return (text, '') if text else (None, f'「{param["label"]}」写的是空的')


def resolve(preset, layers):
    """layers：[(来源, {参数: 值}), …]，越往后越优先（比如 [('记忆', …), ('这次说的', …)]）。
    返回 (rows, notes)：rows 每项是参数加 value 和 source；notes 是没被采用的说法，一条一句。"""
    rows = [dict(p, source='预设') for p in preset['params']]
    notes = []
    for source, values in layers:
        for name, value in (values or {}).items():
            row = find_param(rows, name)
            if row is None:
                notes.append(f'{source}里的「{name}」预设里没有这一项，照原话交给你自己判断：{value}')
                continue
            used, why = check_value(row, value)
            if why:
                notes.append(f'{source}里的说法没采用：{why}')
                continue
            row.update(value=used, source=source)
    return rows, notes


def values_of(rows, tiers):
    """填进规矩文字的值：每个参数的 key，再加上气口档推出来的 pause、longest、tier_say。"""
    values = {r['key']: r['value'] for r in rows}
    tier = tiers.get(values.get('pause_tier')) if 'pause_tier' in values else None
    if tier:
        values.update(pause=tier['pause'], longest=tier['longest'], tier_say=tier['say'])
    return values
