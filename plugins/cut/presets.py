"""剪辑页和 cut 命令共用的片段操作。只收选中的片段，不接触工程文件。"""
from copy import deepcopy
from math import isfinite
import re

LABELS = dict(push='慢推', pull='慢拉', pop='弹入', punch='强调', rise='上浮', fade='渐显渐隐',
              clicks='短淡化', music='音乐收尾', soft='淡入淡出', outline='白字黑边',
              gold='黄字黑边', panel='黑底白字', linear='匀速', ease='两头慢', accelerate='先慢后快', decelerate='先快后慢')
CURVES = dict(linear='linear', ease='in_out', accelerate='in', decelerate='out')
GROUPS = dict(transform='位置、大小和旋转', opacity='不透明度和渐隐渐显', color='调色', sound='音量和淡入淡出', text='文字样式')


class Conflict(ValueError):
    """已有关键帧需要用户明确同意覆盖。"""


def number(v):
    if type(v) not in (int, float) or not isfinite(v):
        raise ValueError('片段的时间或数值不对。')
    return v


def animate(c, prop, points, replace):
    keys = c.setdefault('keys', {})
    if keys.get(prop) and not replace:
        raise Conflict('这个预设会替换已有的关键帧。')
    rows = []
    for at, value, curve in points:
        if not (0.01 <= value <= 20 if prop == 'scale' else -50 <= value <= 50):
            raise ValueError('应用后会超出缩放或位置范围，请先调小数值。')
        if rows and round(at, 6) <= rows[-1][0]:
            raise ValueError('片段太短，放不下这些关键帧。')
        rows.append([round(at, 6), round(value, 6)] + ([curve] if curve else []))
    keys[prop] = rows


def ramps(c, prefix, head, tail):
    for side, length in [('in', head), ('out', tail)]:
        if length is None:
            continue
        key = prefix + '_' + side
        for suffix in ('_from', '_to', '_curve', '_part'):
            c.pop(key + suffix, None)
        c[key] = round(length, 6)


def preset(kind, clip, style, replace=False):
    c = deepcopy(clip)
    dur = number(c['duration'])
    if dur <= 0 or style not in LABELS:
        raise ValueError('预设名或片段时长不对。')
    if style in CURVES:
        for rows in (c.get('keys') or {}).values():
            for i, row in enumerate(rows[:-1]):
                rows[i] = row[:2] + ([] if style == 'linear' else [CURVES[style]])
        return c
    if style in ('clicks', 'soft', 'music'):
        if kind not in ('audio', 'video') or c.get('solid') or c.get('freeze'):
            raise ValueError('声音预设只能用在音频或带声音的视频上。')
        if style == 'music':
            ramps(c, 'fade', None, min(1.5, max(0, dur - number(c.get('fade_in', 0)))))
            if c['fade_out'] <= 0:
                raise ValueError('淡入已经占满这段音乐，先缩短淡入。')
        else:
            t = min(dur / 2, .01 if style == 'clicks' else .3)
            ramps(c, 'fade', t, t)
    elif style in ('outline', 'gold', 'panel'):
        if kind != 'text':
            raise ValueError('请选中字幕或文字。')
        c.update(color='#ffda45' if style == 'gold' else '#ffffff', stroke_color='#000000',
                 stroke_width=0 if style == 'panel' else .08, bg_color='#000000',
                 bg_alpha=.72 if style == 'panel' else 0, bold=True, shadow=0)
    elif kind not in ('video', 'text'):
        raise ValueError('请选中画面或文字。')
    elif style == 'fade':
        ramps(c, 'alpha', min(dur / 2, .3), min(dur / 2, .3))
    elif style == 'rise':
        y = number(c.get('y', -.8 if kind == 'text' else 0))
        animate(c, 'y', [(0, y - .12, 'out'), (min(.35, dur), y, '')], replace)
    else:
        s = number(c.get('scale', 1))
        if style == 'pop':
            t = min(.32, dur)
            points = [(0, .72*s, 'out'), (.65*t, 1.08*s, 'in_out'), (t, s, '')]
        elif style == 'punch':
            t = min(.48, dur)
            points = [(0, s, 'out'), (.35*t, 1.14*s, 'in_out'), (t, s, '')]
        else:
            a, b = (s, s*1.06) if style == 'push' else (s*1.06, s)
            points = [(0, a, 'in_out'), (dur, b, '')]
        animate(c, 'scale', points, replace)
    return c


def navigate(items, at, direction):
    number(at)
    points = {}
    for item in items:
        c = item['clip']
        for prop, keys in (c.get('keys') or {}).items():
            for key in keys:
                t = round(number(c['start']) + number(key[0]), 6)
                if (t-at)*direction > .000001:
                    points.setdefault(t, []).append([c['id'], prop, key[1]])
    if not points:
        return dict(message='后面没有关键帧了。' if direction > 0 else '前面没有关键帧了。')
    t = min(points) if direction > 0 else max(points)
    return dict(time=t, values=points[t])


def move_key(clip, old, new):
    """时间线上一颗菱形可能同时代表几条曲线。成组移动，不能越过同属性的相邻点。"""
    start = number(clip['start'])
    old, new = round(number(old)-start, 6), round(number(new)-start, 6)
    duration = number(clip.get('duration'))
    if duration <= 0 or new < 0 or new > duration:
        raise ValueError('新位置必须在这个片段里。')
    c = deepcopy(clip)
    moved = False
    for keys in (c.get('keys') or {}).values():
        for i, row in enumerate(keys):
            if round(row[0], 6) != old:
                continue
            if (i and keys[i-1][0] >= new) or (i+1 < len(keys) and keys[i+1][0] <= new):
                raise ValueError('不能越过或盖住同一属性的另一颗关键帧。')
            row[0] = new
            moved = True
            break
    if not moved:
        raise ValueError('原位置没有关键帧。')
    return c


def search_text(items, query, replacement=None):
    """普通文字匹配，不把字幕当表达式。只回有命中的片段。"""
    if not isinstance(query, str) or not query or len(query) > 500:
        raise ValueError('请输入 1 到 500 个字。')
    if replacement is not None and (not isinstance(replacement, str) or len(replacement) > 500):
        raise ValueError('替换文字最多 500 个字。')
    matches = []
    total = 0
    for item in items:
        c = item['clip']
        if item['kind'] != 'text' or query not in c['text']:
            continue
        text = c['text']
        count = text.count(query)
        if replacement is not None:
            if item.get('locked'):
                raise ValueError('有匹配的字幕在锁定轨道上。请先解锁，或只选要改的片段。')
            total += len(text) + count * (len(replacement) - len(query))
            if total > 1000000:
                raise ValueError('替换后的字太多，请分批选择片段。')
            text = text.replace(query, replacement)
            if not text.strip():
                raise ValueError('替换后会有整条字幕变空。要删整条，请选中那一条删除。')
        matches.append(dict(id=c['id'], at=c['start'], text=text, count=count, locked=bool(item.get('locked'))))
    matches.sort(key=lambda m: m['at'])
    return dict(matches=matches, count=sum(m['count'] for m in matches))


TRANSITIONS = {'dissolve': '叠化', 'black': '闪黑', 'white': '闪白', 'none': '清除转场'}
from .looks import TRANSITION_LABELS, TRANSITION_PROPS   # noqa: E402  运动转场（推、缩放、旋转），做法在 model.js 的 MOVES
TRANSITIONS.update(TRANSITION_LABELS)
# 说明和报错里写的是一类转场的统称（擦除、覆盖、甩镜头……），直接写统称就用这一类的向左那种
FAMILY = {'擦除': 'wipe-left', '覆盖': 'cover-left', '揭开': 'uncover-left', '甩镜头': 'whip-left', '甩': 'whip-left', '推': 'push-left',
          '清除': 'none', '无': 'none', '不要转场': 'none'}


def transition_kind(word):
    """转场种类：英文名（dissolve）、中文名（叠化、向左擦除）或统称（擦除、甩镜头）都认，回英文名；认不出回 None。"""
    w = str(word or '').strip()
    if w in TRANSITIONS:
        return w
    return next((k for k, v in TRANSITIONS.items() if v == w), None) or FAMILY.get(w)


def transition_names():
    """报错里列的名字：每种的中文名（英文名），这些都能直接写。"""
    return '、'.join(f'{v}（{k}）' for k, v in TRANSITIONS.items() if k != 'none')


def transitions(track, kind, duration=.5, replace=False):
    """仅处理同轨、紧邻的画面。删除时也能清掉因挪动片段而暂时失效的转场。"""
    if track.get('kind') != 'video':
        raise ValueError('请选一条画面轨。')
    if track.get('locked'):
        raise ValueError('这条画面轨锁住了，请先解锁。')
    kind = transition_kind(kind) or kind
    if kind not in TRANSITIONS or not .1 <= number(duration) <= 5:
        raise ValueError('转场写 ' + transition_names() + ' 之一（中文名、英文名都行），时长从 0.1 到 5 秒。cut style list transition 看每种适合什么。')
    clips = sorted(track['clips'], key=lambda c: number(c['start']))
    edits, kept, replaced = [], 0, 0
    for i, c in enumerate(clips):
        old = c.get('transition')
        end = c['start'] + number(c['duration'])
        if kind == 'none':
            if old:
                edits.append(dict(id=c['id'], at=end, value=None))
            continue
        if i + 1 == len(clips) or abs(clips[i+1]['start'] - end) > 1e-3:
            continue
        if c.get('hidden') or clips[i+1].get('hidden'):
            continue
        if c.get('speed_curve') and clips[i+1].get('speed_curve') and c.get('group') and c.get('group') == clips[i+1].get('group'):
            continue   # cut ramp 拆出来的同一组变速，组里的切点不是镜头切换，不放转场
        busy = [p for p in TRANSITION_PROPS.get(kind, ()) if any((x.get('keys') or {}).get(p) for x in (c, clips[i+1]))]
        if busy:
            raise ValueError(f'{c["id"]} 或 {clips[i+1]["id"]} 自己打了 {"、".join(busy)} 关键帧，{TRANSITIONS[kind]}要动同一样属性，会被它盖住。换 dissolve，或者先去掉那几颗关键帧。')
        value = dict(kind=kind, duration=round(duration, 6))
        if old and (not replace or old == value):
            kept += 1
            continue
        if old:
            replaced += 1
        edits.append(dict(id=c['id'], at=end, value=value))
    if not edits:
        if kind == 'none':
            raise ValueError('这条轨上没有可清除的转场。')
        if kept:
            raise ValueError('切点已有转场。' if not replace else '这些切点已经是这个转场和时长。')
        raise ValueError('这条画面轨上没有首尾相接的可见片段。')
    return dict(edits=edits, kept=kept, replaced=replaced, label=TRANSITIONS[kind])


# 两个控制柄的横坐标固定在三分之一、三分之二，时间轴匀速前进。
_HANDLE = r'(0(?:\.[0-9]{1,6})?|1(?:\.0{1,6})?)'
_CUSTOM = re.compile('bezier:' + _HANDLE + ':' + _HANDLE)


def handles(name):
    match = isinstance(name, str) and _CUSTOM.fullmatch(name)
    if match:
        return tuple(map(float, match.groups()))


def set_curve(clip, prop, at, values):
    if not isinstance(values, list) or len(values) != 2 or not all(0 <= number(v) <= 1 for v in values):
        raise ValueError('请给两个控制柄各填一个 0 到 1 之间的数。')
    c = deepcopy(clip)
    u = number(at) - number(c['start'])
    rows = c.get('keys', {}).get(prop, [])
    for row, right in zip(rows, rows[1:]):
        if row[0] - 1e-6 <= u < right[0] - 1e-6:
            # 拆分出来的自定义曲线只改控制柄，保留当前片段在原曲线上的区间。
            interval = row[3:] if len(row) == 5 and handles(row[2]) else []
            row[2:] = ['bezier:' + ':'.join(f'{max(0, v):.6f}'.rstrip('0').rstrip('.') for v in values), *interval]
            return c
    raise ValueError(f'这个位置没有 {prop} 的两颗相邻关键帧。请用 cut show 查看关键帧，再指定它们之间的全片秒数。')


def saved_preset(request):
    """时间线只保存勾选的属性。套用不再需要找到原片段。"""
    from .attributes import paste
    saved, action = request.get('saved', []), request['action']
    if not isinstance(saved, list):
        raise ValueError('这一集保存的预设读不出来，没有改动。')
    entries = {}
    for entry in saved:
        if (not isinstance(entry, dict) or not isinstance(entry.get('name'), str)
                or entry['name'].casefold() in entries or not isinstance(entry.get('groups'), list)
                or not entry['groups'] or not all(isinstance(g, str) and g in GROUPS for g in entry['groups'])):
            raise ValueError('这一集保存的预设读不出来，没有改动。')
        entries[entry['name'].casefold()] = entry
    if action == 'list':
        return dict(saved=saved)
    name = request['name'].strip()
    if not 1 <= len(name) <= 40 or name.startswith('-') or re.search(r'[\x00-\x1f"\x7f]', name):
        raise ValueError('预设名请写 1 到 40 个字，开头不能是减号，不能用换行或英文双引号。')
    entry = entries.get(name.casefold())
    if action == 'remove':
        if not entry:
            raise ValueError('这一集没有这个预设。')
        return dict(saved=[e for e in saved if e is not entry], label=f'删除了预设「{name}」')
    items = request['items']
    if not items or any(item.get('locked') for item in items):
        raise ValueError('请选中未锁定的片段。')
    if action == 'save':
        if entry:
            raise ValueError('已有同名预设，请换个名字。')
        if len(items) != 1:
            raise ValueError('保存预设时请只选一个片段。')
        source = items[0]
        kind, clip, groups = source['kind'], source['clip'], request['groups']
        data = paste(kind, clip, kind, dict(duration=clip['duration']), groups)
        entry = dict(name=name, kind=kind, groups=list(dict.fromkeys(groups)), clip=data)
        if 'color' in groups:
            entry['color'] = 'all'   # 存的是全部调色；没有这一项的是修复前存的，只带亮度、对比度、饱和度
        return dict(saved=[*saved, entry], label=f'保存了预设「{name}」')
    if action != 'apply' or not entry:
        raise ValueError('这一集没有这个预设。')
    result = run(dict(style='paste', source=entry, items=items, groups=entry['groups'], work=request.get('work'),
                      legacy_color='color' in entry['groups'] and entry.get('color') != 'all'))
    if result.get('clips'):
        result['label'] = entry['name']
    return result


def run(request):
    if request.get('style') == 'demos':   # 剪辑页小预览要的演示片段
        from .fx import demos
        return demos()
    if request.get('style') == 'look':   # 剪辑页属性栏里点一个入场、出场、循环、花字（cut style 的同一份预设）
        from . import looks
        items, name = request['items'], request['name']
        if name not in looks.LIB:
            raise ValueError('没有这个动画。')
        if any(item.get('locked') for item in items):
            raise ValueError('选中的轨道有锁，请先解锁或取消选中。')
        part = looks.LIB[name]['part']
        if part in ('tpl', 'key') and any(item['kind'] != 'text' for item in items):
            raise ValueError(('文字模板' if part == 'tpl' else '关键词高亮') + '只能用在文字上，请只选中文字片段。')
        words = [w for w in re.split(r'[,，、\s]+', str(request.get('words') or '')) if w]
        if part == 'key' and not words:
            raise ValueError('先在上面写要突出的词，几个用逗号分开。')
        try:
            if part == 'tpl':
                clips = [looks.apply_template(name, [('text', item['clip'])], request.get('canvas') or {})[0][0] for item in items]
            else:
                clips = [looks.apply('text' if item['kind'] == 'text' else 'video', item['clip'], [name], None, request.get('replace') is True, words)[0] for item in items]
        except looks.Conflict as exc:
            raise Conflict(str(exc)) from exc
        changed = sum(c != item['clip'] for c, item in zip(clips, items))
        if not changed:
            return dict(message='选中的字里没有这些词。' if part == 'key' else '选中的片段已经是这个效果了。')
        return dict(clips=clips, label=looks.LIB[name]['label'], count=changed)
    if request.get('style') == 'saved':
        return saved_preset(request)
    if request.get('style') == 'transitions':
        return transitions(request['track'], request['kind'], request['duration'], request.get('replace') is True)
    items = request['items']
    if request.get('style') == 'find':
        return search_text(items, request['query'], request.get('replacement'))
    if not items:
        raise ValueError('先选中片段。')
    style = request['style']
    if style in ('prev', 'next'):
        return navigate(items, request['at'], 1 if style == 'next' else -1)
    if any(item.get('locked') for item in items):
        raise ValueError('选中的轨道有锁，请先解锁或取消选中。')
    if style == 'curve':
        clips = [set_curve(item['clip'], request['prop'], request['at'], request['values']) for item in items]
        label = '自定义'
    elif style == 'keymove':
        if len(items) != 1:
            raise ValueError('一次移动一个片段里的关键帧。')
        clips = [move_key(items[0]['clip'], request['old'], request['new'])]
        label = '移动关键帧'
    elif style == 'paste':
        from .attributes import paste
        source = request['source']
        groups = request['groups']
        clips = [paste(source['kind'], source['clip'], item['kind'], item['clip'], groups, request.get('legacy_color') is True) for item in items]
        luts_there(request.get('work'), clips, items)
        label = '粘贴属性'
    else:
        clips = [preset(item['kind'], item['clip'], style, request.get('replace') is True) for item in items]
        label = LABELS[style]
    changed = sum(c != item['clip'] for c, item in zip(clips, items))
    if not changed:
        return dict(message='请先给片段加两个不同时间的关键帧，或换一种曲线。' if style in CURVES else '选中的片段已经是这个效果了。')
    return dict(clips=clips, label=label, count=changed)


def luts_there(work, clips, items):
    """粘贴、套预设带来的 LUT 文件得在项目里：不在就拒（不然剪辑页这一段不调色，导出整集都出不来）。不知道项目在哪（测试直接调）时不查。"""
    if not work:
        return
    from pathlib import Path
    for c, item in zip(clips, items):
        lut = c.get('lut')
        if lut and lut != item['clip'].get('lut') and not (Path(work) / lut).is_file():
            raise ValueError(f'要套上的调色用的 LUT 文件 {lut} 在项目里找不到了（删了或改了名），没有改动。'
                             '把那个 .cube 放回原处再套，或者在预设里去掉调色这一组重存。')


def reply(request):
    try:
        return run(request)
    except Conflict as exc:
        return dict(message=str(exc), conflict=True)
    except ValueError as exc:
        return dict(message=str(exc))
    except (TypeError, KeyError, IndexError, AttributeError, OverflowError):
        return dict(message='片段数据不完整，没有改动。')
