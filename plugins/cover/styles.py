"""封面文字样式定义、内置样式预设、项目样式自动发现与校验。"""
import copy
import json
import re
from pathlib import Path

from .common import Bad, color_hex, inside

PROJECT_STYLE_FILES = ('封面样式.json', '时间线/封面样式.json', '素材/封面样式.json')

BASE_STYLE = {
    'font': '',
    'font_size': '11%',
    'min_font_size': '4%',
    'color': '#f0c40b',
    'highlight_color': '#ff3b30',
    'stroke_color': '#111111',
    'stroke_width': '10%',
    'shadow': {
        'color': '#000000',
        'alpha': 0.72,
        'offset_x': 0,
        'offset_y': '5%',
        'blur': '8%',
    },
    'position': {
        'vertical': 'bottom',
        'horizontal': 'center',
        'margin_x': '6%',
        'margin_y': '7%',
    },
    'line_spacing': 0.08,
    'auto_wrap': True,
    'auto_shrink': True,
    'max_lines': 0,
    'box': {
        'enabled': False,
        'color': '#0c1018',
        'alpha': 0.76,
        'padding_x': '5%',
        'padding_y': '3%',
        'radius': 20,
        'full_width': False,
    },
}

PRESETS = {
    'gold': copy.deepcopy(BASE_STYLE),
    'white': {
        **copy.deepcopy(BASE_STYLE),
        'color': '#ffffff',
        'highlight_color': '#ffd814',
        'stroke_color': '#000000',
        'stroke_width': '9%',
    },
    'bar': {
        **copy.deepcopy(BASE_STYLE),
        'font_size': '9.5%',
        'color': '#ffffff',
        'highlight_color': '#ffd814',
        'stroke_color': '#000000',
        'stroke_width': '4%',
        'shadow': {
            'color': '#000000',
            'alpha': 0.35,
            'offset_x': 0,
            'offset_y': '3%',
            'blur': '4%',
        },
        'position': {
            'vertical': 'bottom',
            'horizontal': 'center',
            'margin_x': '5%',
            'margin_y': '6%',
        },
        'box': {
            'enabled': True,
            'color': '#0c1018',
            'alpha': 0.76,
            'padding_x': '5%',
            'padding_y': '3%',
            'radius': 20,
            'full_width': True,
        },
    },
}

PRESET_ALIASES = {
    'gold': 'gold',
    '金黄': 'gold',
    '金黄大字': 'gold',
    '金黄粗黑描边': 'gold',
    'white': 'white',
    '白字': 'white',
    '白字黑描边': 'white',
    'bar': 'bar',
    '底条': 'bar',
    '半透明底条': 'bar',
}

PRESET_DESC = {
    'gold': '金黄大字配粗黑描边和柔和投影（默认）',
    'white': '纯白大字配粗黑描边和柔和投影，强调字改金黄',
    'bar': '白字配深色半透明圆角底条，底图杂乱时字也清楚',
}

V_MAP = {'top': 'top', '上': 'top', 'center': 'center', 'middle': 'center', '中': 'center', 'bottom': 'bottom', '下': 'bottom'}
H_MAP = {'left': 'left', '左': 'left', 'center': 'center', 'middle': 'center', '中': 'center', 'right': 'right', '右': 'right'}


def parse_len(val, ref_px, what='长度', allow_zero=True, allow_neg=False):
    """解析百分比字符串（如 '12%'）、0..1 比例或像素值。"""
    if isinstance(val, bool):
        raise Bad(f'{what}不能写布尔值，请写百分比（如 "10%"）或像素数。')
    if isinstance(val, str):
        s = val.strip()
        m = re.fullmatch(r'(-?\d+(?:\.\d+)?)%', s)
        if m:
            num = float(m.group(1))
            out = ref_px * num / 100.0
        else:
            try:
                num = float(s)
            except ValueError:
                raise Bad(f'{what}「{val}」格式不对，写成 "10%" 或像素数。')
            out = ref_px * num if (0 < abs(num) < 1.0) else num
    elif isinstance(val, (int, float)):
        num = float(val)
        out = ref_px * num if (0 < abs(num) < 1.0) else num
    else:
        raise Bad(f'{what}格式不对，请写百分比（如 "10%"）或像素数。')
    if not allow_neg and out < 0:
        raise Bad(f'{what}不能是负数（当前为 {val!r}）。')
    if not allow_zero and out == 0:
        raise Bad(f'{what}必须大于 0。')
    return out


def apply_pos_override(style, pos_str):
    """把 --pos（如 top、bottom-left、右上、中下）写进样式的 position。"""
    if not pos_str:
        return style
    style['_position_given'] = True
    raw = str(pos_str).strip().lower()
    zh_combos = {
        '上': ('top', None), '中': ('center', None), '下': ('bottom', None),
        '左': (None, 'left'), '右': (None, 'right'),
        '左上': ('top', 'left'), '中上': ('top', 'center'), '上中': ('top', 'center'), '右上': ('top', 'right'),
        '左中': ('center', 'left'), '中左': ('center', 'left'), '正中': ('center', 'center'), '右中': ('center', 'right'), '中右': ('center', 'right'),
        '左下': ('bottom', 'left'), '中下': ('bottom', 'center'), '下中': ('bottom', 'center'), '右下': ('bottom', 'right'),
    }
    if raw in zh_combos:
        v, h = zh_combos[raw]
        if v:
            style['position']['vertical'] = v
        if h:
            style['position']['horizontal'] = h
        return style
    parts = [p for p in re.split(r'[-_,\s]+', raw) if p]
    if not parts or len(parts) > 2:
        raise Bad(f'看不懂位置「{pos_str}」。写成 top、center、bottom、left、right 或组合如 top-left、右下。')
    v_set, h_set = False, False
    for part in parts:
        if part in V_MAP and not v_set and (part not in H_MAP or len(parts) == 1 or parts.index(part) == 0):
            style['position']['vertical'] = V_MAP[part]
            v_set = True
        elif part in H_MAP and not h_set:
            style['position']['horizontal'] = H_MAP[part]
            h_set = True
        else:
            raise Bad(f'看不懂位置「{pos_str}」。写成 top、center、bottom、left、right 或组合如 top-left、右下。')
    return style


def validate_style(raw, where='样式'):
    """检查并规范化一份样式字典。"""
    if not isinstance(raw, dict):
        raise Bad(f'{where}必须是一个 JSON 对象。')
    base_key = PRESET_ALIASES.get(str(raw.get('base', '')).strip().lower()) if 'base' in raw else None
    if 'base' in raw and not base_key:
        raise Bad(f'{where}里的 base「{raw["base"]}」不认识，可选 gold、white、bar。')
    style = copy.deepcopy(PRESETS[base_key or 'gold'])
    style['_position_given'] = 'position' in raw   # 位置是用户写明的：排版时先守住它
    allowed = set(BASE_STYLE) | {'base', 'about'}
    for k, v in raw.items():
        if k.startswith('_') or k in ('base', 'about'):
            continue
        if k not in allowed:
            raise Bad(f'{where}里的字段「{k}」不认识。可用字段：{"、".join(sorted(BASE_STYLE))}。')
        if k == 'font':
            if not isinstance(v, str):
                raise Bad(f'{where}的 font 要写字体文件路径或系统字体文件名。')
            style['font'] = v.strip()
        elif k in ('font_size', 'min_font_size', 'stroke_width'):
            parse_len(v, 1000.0, what=f'{where}的 {k}', allow_zero=(k == 'stroke_width'))
            style[k] = v
        elif k in ('color', 'highlight_color', 'stroke_color'):
            style[k] = color_hex(v, what=f'{where}的 {k}')
        elif k == 'line_spacing':
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not (-0.2 <= float(v) <= 2.0):
                raise Bad(f'{where}的 line_spacing 要写 -0.2 到 2.0 之间的数。')
            style['line_spacing'] = float(v)
        elif k in ('auto_wrap', 'auto_shrink'):
            if not isinstance(v, bool):
                raise Bad(f'{where}的 {k} 要写 true 或 false。')
            style[k] = v
        elif k == 'max_lines':
            if isinstance(v, bool) or not isinstance(v, int) or v < 0 or v > 20:
                raise Bad(f'{where}的 max_lines 要写 0 到 20 的整数（0 表示不限）。')
            style['max_lines'] = v
        elif k == 'shadow':
            if isinstance(v, bool):
                style['shadow']['alpha'] = style['shadow']['alpha'] if v else 0.0
            elif isinstance(v, dict):
                sh = style['shadow']
                for sk, sv in v.items():
                    if sk not in sh:
                        raise Bad(f'{where}的 shadow.{sk} 不认识。可用：color、alpha、offset_x、offset_y、blur。')
                    if sk == 'color':
                        sh['color'] = color_hex(sv, what=f'{where}的 shadow.color')
                    elif sk == 'alpha':
                        if isinstance(sv, bool) or not isinstance(sv, (int, float)) or not (0 <= float(sv) <= 1):
                            raise Bad(f'{where}的 shadow.alpha 要在 0 到 1 之间。')
                        sh['alpha'] = float(sv)
                    else:
                        parse_len(sv, 100.0, what=f'{where}的 shadow.{sk}', allow_zero=True, allow_neg=(sk != 'blur'))
                        sh[sk] = sv
            else:
                raise Bad(f'{where}的 shadow 要写对象（如 {{"alpha": 0.7}}）或 false。')
        elif k == 'position':
            if not isinstance(v, dict):
                raise Bad(f'{where}的 position 要写对象，如 {{"vertical": "bottom", "horizontal": "center"}}。')
            pos = style['position']
            for pk, pv in v.items():
                if pk not in pos:
                    raise Bad(f'{where}的 position.{pk} 不认识。可用：vertical、horizontal、margin_x、margin_y。')
                if pk == 'vertical':
                    mapped = V_MAP.get(str(pv).strip().lower())
                    if not mapped:
                        raise Bad(f'{where}的 position.vertical 只能写 top/center/bottom（或 上/中/下）。')
                    pos['vertical'] = mapped
                elif pk == 'horizontal':
                    mapped = H_MAP.get(str(pv).strip().lower())
                    if not mapped:
                        raise Bad(f'{where}的 position.horizontal 只能写 left/center/right（或 左/中/右）。')
                    pos['horizontal'] = mapped
                else:
                    parse_len(pv, 1000.0, what=f'{where}的 position.{pk}', allow_zero=True)
                    pos[pk] = pv
        elif k == 'box':
            if isinstance(v, bool):
                style['box']['enabled'] = v
            elif isinstance(v, dict):
                bx = style['box']
                for bk, bv in v.items():
                    if bk not in bx:
                        raise Bad(f'{where}的 box.{bk} 不认识。可用：enabled、color、alpha、padding_x、padding_y、radius、full_width。')
                    if bk in ('enabled', 'full_width'):
                        if not isinstance(bv, bool):
                            raise Bad(f'{where}的 box.{bk} 要写 true 或 false。')
                        bx[bk] = bv
                    elif bk == 'color':
                        bx['color'] = color_hex(bv, what=f'{where}的 box.color')
                    elif bk == 'alpha':
                        if isinstance(bv, bool) or not isinstance(bv, (int, float)) or not (0 <= float(bv) <= 1):
                            raise Bad(f'{where}的 box.alpha 要在 0 到 1 之间。')
                        bx['alpha'] = float(bv)
                    elif bk == 'radius':
                        if isinstance(bv, bool) or not isinstance(bv, (int, float)) or float(bv) < 0:
                            raise Bad(f'{where}的 box.radius 要是非负数。')
                        bx['radius'] = float(bv)
                    else:
                        parse_len(bv, 1000.0, what=f'{where}的 box.{bk}', allow_zero=True)
                        bx[bk] = bv
            else:
                raise Bad(f'{where}的 box 要写对象或 true/false。')
    return style


def find_project_style(work):
    root = Path(work).resolve()
    for rel in PROJECT_STYLE_FILES:
        cand = root / rel
        if cand.is_file():
            return rel
    return None


def load_style(work, given='', font_override='', pos_override=''):
    """加载样式：指定了预设名就用预设，指定了 JSON 文件就读文件，没指定就优先读项目里的 封面样式.json，否则用默认 gold。"""
    note = ''
    if given:
        key = PRESET_ALIASES.get(given.strip().lower())
        if key:
            style = copy.deepcopy(PRESETS[key])
            note = f'内置样式 {key}'
        else:
            norm, path = inside(work, given, what='样式文件')
            try:
                raw = json.loads(path.read_text(encoding='utf-8-sig'))
                style = validate_style(raw, where=norm)
            except RecursionError:   # 一层套一层几千层的 JSON，读或查的时候递归太深
                raise Bad(f'样式文件 {norm} 一层套一层太深，读不了。样式文件只有一两层，先用 cover style show 看标准写法。') from None
            except (OSError, ValueError) as error:
                raise Bad(f'样式文件 {norm} 读不出来（{error}）。先用 cover style show 看标准写法。')
            note = f'样式文件 {norm}'
    else:
        proj_rel = find_project_style(work)
        if proj_rel:
            norm, path = inside(work, proj_rel, what='项目样式文件')
            try:
                raw = json.loads(path.read_text(encoding='utf-8-sig'))
                style = validate_style(raw, where=norm)
            except RecursionError:
                raise Bad(f'项目样式文件 {norm} 一层套一层太深，读不了。样式文件只有一两层，检查是不是写错了。') from None
            except (OSError, ValueError) as error:
                raise Bad(f'项目样式文件 {norm} 读不出来（{error}）。检查 JSON 格式有没有写错。')
            note = f'项目样式 {norm}'
        else:
            style = copy.deepcopy(PRESETS['gold'])
            note = '默认样式 gold'

    if font_override:
        style['font'] = font_override.strip()
    if pos_override:
        apply_pos_override(style, pos_override)
    return style, note
