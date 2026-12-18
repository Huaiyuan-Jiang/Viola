"""字幕样式：能写什么、默认值、几套现成的，以及怎么叠起来（默认 < 预设 < 项目里的 时间线/字幕样式.json < --style 文件）。
`captions style` 把这些说给 AI 听，--write 把默认值写进项目。"""
import json
import re
from pathlib import Path

from .common import Bad, STYLE_FILE, inside, own_folder

USAGE = 'captions style [--write] [--preset 名]'

# 键：(种类, 默认值, 下限, 上限, 说明)。像素都按 1080 高的画布写，别的画布按高度等比换算。
SPEC = {
    'font': ('str', '', 0, 0, '字体文件：项目里的相对路径，或系统字体文件夹里的文件名；空着用系统中文黑体。字体文件不放进软件'),
    'font_bold': ('str', '', 0, 0, '粗体用的字体文件，空着用 font；bold 为真时用它'),
    'bold': ('bool', False, 0, 0, '用粗体'),
    'size': ('num', 56, 10, 400, '字号，像素'),
    'color': ('color', '#ffffff', 0, 0, '字的颜色'),
    'stroke_color': ('color', '#000000', 0, 0, '描边颜色'),
    'stroke_width': ('num', 6, 0, 40, '描边粗细，像素（默认粗描边，浅色画面上也看得清）'),
    'shadow': ('num', 0.45, 0, 1, '阴影浓淡 0 到 1，0 是没有'),
    'box': ('choice', 'none', ['none', 'block', 'line', 'bar'], 0, '底条：none 没有；block 整段字后面一块；line 每行各一条；bar 横贯整个画面宽的一条'),
    'box_color': ('color', '#000000', 0, 0, '底条颜色'),
    'box_alpha': ('num', 0.55, 0, 1, '底条不透明度 0 到 1'),
    'box_pad': ('num', 18, 0, 200, '底条比字多出来的边，像素'),
    'box_radius': ('num', 12, 0, 100, '底条圆角，像素'),
    'position': ('choice', 'bottom', ['bottom', 'middle', 'top'], 0, '放在画面的下、中、上'),
    'margin': ('num', 64, 0, 2000, '离上边或下边多少像素（position 是 middle 时不用）'),
    'safe': ('num', 96, 0, 2000, '左右安全边距，像素：字不会越过它，放不下就自动分行、再不行就缩小字'),
    'align': ('choice', 'center', ['center', 'left', 'right'], 0, '多行字的对齐'),
    'max_lines': ('int', 2, 1, 6, '一段字最多几行（逐字字幕按它分页；固定样式字幕超了会缩小字）'),
    'line_gap': ('num', 0.12, 0, 1, '行距，占字高的几成'),
    'hi_color': ('color', '#ffd23f', 0, 0, '逐字字幕里当前词的颜色，点睛文字的划线颜色'),
    'pop_amp': ('num', 0.15, 0, 1, '逐字字幕「弹一下」放大几成'),
    'pop_dur': ('num', 0.22, 0.05, 2, '逐字字幕「弹一下」持续几秒'),
    'pair_gap': ('num', 10, 0, 200, '双语字幕上下两行之间的空隙，像素'),
    'tone_threshold': ('num', 0.62, 0.2, 0.95, '按底下画面自动选深浅字时，亮度（0 到 1）超过它就用深色字'),
    'second': ('dict', {'size': 42, 'color': '#f2f2f2'}, 0, 0, '双语字幕下面那一行覆盖的项（只认 font、font_bold、bold、size、color、stroke_color、stroke_width、shadow）'),
    'on_light': ('dict', {}, 0, 0, '底下画面太亮时覆盖的项（只认 color、stroke_color、stroke_width、shadow、box_color、box_alpha、hi_color），不写就用深色字加白描边'),
}
SECOND_KEYS = ('font', 'font_bold', 'bold', 'size', 'color', 'stroke_color', 'stroke_width', 'shadow')
LIGHT_KEYS = ('color', 'stroke_color', 'stroke_width', 'shadow', 'box_color', 'box_alpha', 'hi_color')
ON_LIGHT = {'color': '#141414', 'stroke_color': '#ffffff', 'hi_color': '#c2410c', 'box_color': '#ffffff'}

PRESETS = {
    '白字黑边': ({}, '默认：白字、粗黑描边、轻阴影，放在下方，深浅画面都看得清'),
    '黑体60': ({'size': 60, 'stroke_width': 3, 'shadow': 0, 'margin': 60}, '黑体 60 像素白字、3 像素黑描边、没有阴影'),
    '底条': ({'stroke_width': 0, 'shadow': 0, 'box': 'block', 'box_alpha': 0.6, 'box_pad': 20}, '白字，后面一块半透明深色底条'),
    '通栏底条': ({'stroke_width': 0, 'shadow': 0, 'box': 'bar', 'box_alpha': 0.5, 'box_pad': 22, 'margin': 40}, '白字，后面横贯画面的半透明深色条'),
    '黄字': ({'color': '#ffe14d', 'stroke_width': 7, 'shadow': 0.3, 'bold': True}, '黄色粗体字、粗黑描边'),
    '影院': ({'size': 46, 'stroke_width': 0, 'shadow': 0.7, 'margin': 90, 'bold': False}, '小一点的白字、只有阴影，电影字幕的样子'),
}


def blank():
    return {k: (dict(v[1]) if v[0] == 'dict' else v[1]) for k, v in SPEC.items()}


def check(key, value, where):
    if key not in SPEC:
        raise Bad(f'{where} 里的 {key} 不认识。能写的：{"、".join(SPEC)}、preset（captions style 看说明）。')
    kind, _, lo, hi, _ = SPEC[key]
    if kind == 'str':
        if not isinstance(value, str):
            raise Bad(f'{where} 的 {key} 要写字体文件名。')
        return value
    if kind == 'bool':
        if not isinstance(value, bool):
            raise Bad(f'{where} 的 {key} 要写 true 或 false。')
        return value
    if kind == 'color':
        if not isinstance(value, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', value.strip()):
            raise Bad(f'{where} 的 {key} 要写成 #ffffff 这样的颜色，你写的是 {value!r}。')
        return value.strip().lower()
    if kind == 'choice':
        if value not in lo:
            raise Bad(f'{where} 的 {key} 要在 {"、".join(lo)} 里选一个，你写的是 {value!r}。')
        return value
    if kind in ('num', 'int'):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi or (kind == 'int' and int(value) != value):
            raise Bad(f'{where} 的 {key} 要写 {lo:g} 到 {hi:g} 之间的{"整数" if kind == "int" else "数"}，你写的是 {value!r}。')
        return int(value) if kind == 'int' else float(value)
    if kind == 'dict':
        allowed = SECOND_KEYS if key == 'second' else LIGHT_KEYS
        if not isinstance(value, dict):
            raise Bad(f'{where} 的 {key} 要写成一个对象，比如 {{"color": "#ffffff"}}。')
        out = {}
        for k, v in value.items():
            if k not in allowed:
                raise Bad(f'{where} 的 {key} 里 {k} 不认识。能写的：{"、".join(allowed)}。')
            out[k] = check(k, v, f'{where} 的 {key}')
        return out
    return value


def apply(style, data, where):
    for k, v in data.items():
        if k.startswith('_') or k == 'about' or k == 'preset':
            continue
        style[k] = check(k, v, where)


def preset_of(name, where):
    if name not in PRESETS:
        raise Bad(f'{where} 的 preset {name!r} 不认识。现成的：{"、".join(PRESETS)}。')
    return PRESETS[name][0]


def load_style(work, preset='', given=''):
    """默认 < 预设 < 项目里的 时间线/字幕样式.json < --style 文件。回 (样式, 说明)。"""
    style, used = blank(), []
    files = ([STYLE_FILE] if (Path(work) / STYLE_FILE).is_file() else []) + ([given] if given else [])
    datas = []
    for rel in files:
        norm, path = inside(work, rel, what='样式文件')
        try:
            data = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, RecursionError):   # 几千层套着的也算不能读
            raise Bad(f'{norm} 不是能读的 JSON。用 captions style 看样式文件怎么写。')
        if not isinstance(data, dict):
            raise Bad(f'{norm} 要是一个对象，比如 {{"size": 60, "color": "#ffffff"}}。')
        datas.append((norm, data))
    name = preset
    for norm, data in datas:
        if not preset and isinstance(data.get('preset'), str):
            name = data['preset']
    if name:
        apply(style, preset_of(name, '--preset' if preset else '样式文件'), '预设')
        used.append(f'预设「{name}」')
    for norm, data in datas:
        apply(style, data, norm)
        used.append(norm)
    return style, ('样式：' + '、'.join(used)) if used else '样式用默认的（白字、粗黑描边）'


TALL_MARGIN, TALL_SAFE = 500, 160   # 竖屏（1080 宽）字离上下边、左右边至少这么远：平台的标题、按钮、进度条盖住上下两条


def scaled(style, canvas_h, canvas_w=None):
    """像素量按画布高度换算（样式里按 1080 高写）。竖屏画布上，上下边距和左右安全边距还用默认值的，
    至少留到离边 500 像素、左右 160 像素（按 1080 宽算），字落在中间，不被平台盖住；样式里自己写了的照写的。"""
    k = canvas_h / 1080
    out = dict(style)
    for key in ('size', 'stroke_width', 'box_pad', 'box_radius', 'margin', 'safe', 'pair_gap'):
        out[key] = style[key] * k
    if canvas_w and canvas_h > canvas_w * 1.2:
        kw = canvas_w / 1080
        if style.get('margin') == SPEC['margin'][1]:
            out['margin'] = max(out['margin'], TALL_MARGIN * kw)
        if style.get('safe') == SPEC['safe'][1]:
            out['safe'] = max(out['safe'], TALL_SAFE * kw)
    return out


def variant(style, which):
    """第二行的样式，或者浅色画面上的样式：在 style 上盖 style[which]。"""
    out = dict(style)
    over = dict(ON_LIGHT) if which == 'on_light' else {}
    over.update(style.get(which) or {})
    if which == 'second':
        over = dict(style.get('second') or {})
        if 'stroke_width' not in over and 'size' in over:   # 没单独写描边：按字号比例缩，小一号的字不用同样粗的边
            over['stroke_width'] = style['stroke_width'] * over['size'] / style['size']
    out.update(over)
    return out


def run(args, ctx):
    write = '--write' in args
    rest = [a for a in args if a != '--write']
    preset = ''
    if rest[:1] == ['--preset'] and len(rest) == 2:
        preset = rest[1]
    elif rest:
        raise Bad('只认 captions style、--write、--preset 名。写法：' + USAGE)
    work = Path(ctx['work'])
    path = work / STYLE_FILE
    lines = ['字幕样式：所有 captions 命令都读项目里的 时间线/字幕样式.json（有的话），再被命令的 --preset、--style 文件盖过。只写要改的几项，没写的用默认值。',
             '像素都按 1080 高的画布写，别的画布按高度等比换算。能写的项和默认值：']
    for k, (kind, default, lo, hi, text) in SPEC.items():
        lines.append(f'- {k}：{json.dumps(default, ensure_ascii=False)}  {text}')
    lines.append('现成的预设（--preset 名，或样式文件里写 "preset": "名"）：')
    lines += [f'- {k}：{v[1]}' for k, v in PRESETS.items()]
    if write:
        if path.exists():
            raise Bad(f'{STYLE_FILE} 已经有了，没有覆盖。要改就直接改这个文件。')
        data = blank()
        if preset:
            apply(data, preset_of(preset, '--preset'), '预设')
        own_folder(work, Path(STYLE_FILE).parent.as_posix())   # 时间线/ 是指到项目外的联接时不写
        path.write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
        lines.append(f'已把{"「" + preset + "」预设的" if preset else "默认"}值写到 {STYLE_FILE}，按用户的偏好改里面的值（字体写项目里的相对路径，比如 素材/字体/某字体.ttf）。')
    else:
        now, note = load_style(work, preset)
        lines.append(f'这个项目现在：{note}。')
    return '\n'.join(lines), 0
