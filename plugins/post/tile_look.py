"""post 追踪拼贴 --look：先看素材。跟头时顺手量到的东西（人动得多不多、在哪、多大、亮不亮、几个人、哪几秒不在），加上声音里的重拍和轻重，
收成几行事实报给成员，用哪个模板、分几段、多重由成员自己定。分段换模板时，换的地方也在这里贴到最近的重拍或动作上。

量是这里量，定是成员定：这里只说哪一种在这份素材上做出来没意思、为什么。只用 numpy。
"""
import math

from . import beatgrid, tile_draw

STILL, SLOW, FAST = 0.35, 1.2, 2.0   # 头每秒挪几个自己那么大：说话坐着约 0.2，慢慢摆姿势 0.5 到 0.8，走路 1.5，跳舞 2 以上
EVEN = 0.15          # 拍子多齐才算有节奏：真歌 0.35，鼓点清楚的 0.7 以上，说话 0
DARK = 30            # 头那里的亮度（0 到 255）低于这个就太暗，做出来也看不清
SMALL_HEAD = 0.035   # 脸不到画面高的这么多，拼成一墙以后认不出是谁
CELL = 0.5           # 分段时每半秒看一格
MOST_PARTS = 6
LONG = 6.0           # 至少要听这么多秒才定得准拍子落在哪
ON = 0.06            # 离拍子这么近（秒）的声音算踩在拍上
NEAR = 0.45          # 换模板的时刻往前往后多少秒以内有重拍就贴过去


def grid(np, sound, rate):
    """这段音乐的每一拍在第几秒，和 look beats 用同一套办法。听不准（没把握）回空的。"""
    n = int(len(sound) / rate * beatgrid.RATE)
    if n < LONG * beatgrid.RATE:   # 太短：一样的几拍撞上了也显得很齐
        return []
    run = np.concatenate([[0.0], np.cumsum(sound, dtype=np.float64)])   # 每个新采样取那一小段的平均
    at = np.interp(np.arange(n + 1) * (rate / beatgrid.RATE), np.arange(len(run)), run)
    samples = np.clip(np.diff(at) * (beatgrid.RATE / rate) * 32767, -32767, 32767).astype('<i2')
    loud, flux = beatgrid.envelopes(samples)
    line, kick = beatgrid.hits(samples, flux)
    got = beatgrid.pace(line, loud, None, flux, kick)
    if got['grade'] == '低' or got['other'] or got['apart']:
        return []
    return [(got['phase'] + k * got['period'] + .5) / beatgrid.FPS for k in range(int((len(flux) - got['phase']) / got['period']) + 1)]


def hear(np, sound, rate, seconds):
    """声音里有什么：有没有节奏、几秒一拍、重拍、每半秒多响。sound 是单声道 float，没有声音给空的。
    拍子听得准时（sure），重拍只在拍上挑：两下底鼓中间的镲、反拍的贝斯再响也不算。听不准就挑声音最重的那几下，回话里照实说。"""
    if not len(sound) or float(np.abs(sound).max()) < 1e-3:
        return dict(kind='没有声音', beats=[], loud=[])
    flux = tile_draw.rises(sound, rate)
    short = len(flux) < tile_draw.LEAST   # 有没有节奏要听上几拍才知道：太短的不说成没有
    even, beat = tile_draw.pulse(flux)
    size = max(1, round(rate * CELL))
    loud = [20 * math.log10(float(np.sqrt((sound[k:k + size] ** 2).mean())) + 1e-5) for k in range(0, max(1, len(sound) - size // 2), size)]
    if even < EVEN:
        return dict(kind='太短' if short else '没有节奏', beats=[], loud=[round(v, 1) for v in loud])
    beats = grid(np, sound, rate)
    if beats:
        beat = (beats[-1] - beats[0]) / (len(beats) - 1)
        when = (np.arange(len(flux)) * max(1, round(rate / tile_draw.STEP)) + tile_draw.SIZE / 2) / rate   # 每一小格看的那一段，正中间在第几秒
        flux = np.where(np.abs((when - beats[0] + beat / 2) % beat - beat / 2) <= ON, flux, 0)
    return dict(kind='有节奏', beat=round(beat, 3), beats=tile_draw.beats_of(flux, rate, seconds), loud=[round(v, 1) for v in loud], sure=bool(beats))


def cells(np, route, heard, fps):
    """每半秒一格：[多响, 动得多快, 多亮]，按「差多少算得上不一样」折过，分段用。"""
    n = len(route['x'])
    step = max(1, round(CELL * fps))
    fast, count = tile_draw.speed_of(route, fps), max(1, round(n / step))
    pick = lambda line, k: float(np.mean(line[k * step:(k + 1) * step])) if len(line[k * step:(k + 1) * step]) else float(line[-1])   # noqa: E731
    loud = heard['loud'] or [0.0]
    top = max(loud)
    return np.array([[max(-14.0, loud[min(k, len(loud) - 1)] - top) / 6, min(4.0, pick(fast, k)) / 1.8, pick(route['light'], k) / 70] for k in range(count)])


def split(np, table, least):
    """前后样子不一样的地方分开：回每段从第几格起。每段至少 least 格；差别不够大就不分。"""
    n = len(table)
    a = np.vstack([np.zeros(table.shape[1]), np.cumsum(table, axis=0)])
    b = np.concatenate([[0.0], np.cumsum((table ** 2).sum(axis=1))])
    cost = lambda i, j: float(b[j] - b[i] - ((a[j] - a[i]) ** 2).sum() / (j - i))   # noqa: E731
    best, back = [0.0] + [math.inf] * n, [0] * (n + 1)
    for j in range(least, n + 1):
        for i in range(0, j - least + 1):
            if best[i] < math.inf and best[i] + cost(i, j) + 2.5 < best[j]:
                best[j], back[j] = best[i] + cost(i, j) + 2.5, i
    if best[n] == math.inf:
        return [0]
    out, j = [], n
    while j > 0:
        j = back[j]
        out.append(j)
    return out[::-1]


def sections(np, route, heard, fps):
    """按响不响、动得多不多、亮不亮分成几段：[dict(at, to, loud, move, light, here)]，秒从这一段开头算。"""
    table, whole = cells(np, route, heard, fps), len(route['x']) / fps
    least = 6
    cuts = split(np, table, least)
    while len(cuts) > MOST_PARTS:   # 太碎：最短的那段并到前一段
        size = [b - a for a, b in zip(cuts, [*cuts[1:], len(table)])]
        cuts.pop(max(1, 1 + int(np.argmin(size[1:]))))
    marks = [0.0, *(snap(c * CELL, heard['beats'], [], 0.8)[0] for c in cuts[1:]), whole]
    fast, loud, out = tile_draw.speed_of(route, fps), heard['loud'], []
    for a, b in zip(marks, marks[1:]):
        i, j = round(a * fps), max(round(a * fps) + 1, round(b * fps))
        part = loud[int(a / CELL):max(int(a / CELL) + 1, int(b / CELL))]
        here = np.array(route['here'][i:j])
        there = here > 0.5
        out.append(dict(at=round(a, 2), to=round(b, 2), loud=float(np.mean(part)) if part else None, move=float(np.median(fast[i:j][there])) if there.any() else 0.0,
                        light=float(np.median(route['light'][i:j])), head=float(np.median(np.array(route['head'][i:j])[there])) if there.any() else 0.0, here=float(here.mean())))
    return out


def snap(at, beats, moves, near=NEAR):
    """换模板的时刻贴到附近最重的一拍上；没有拍子就贴到人动得最猛的那一下：回 (时刻, 贴到了什么)。"""
    for marks, what in ((beats, '重拍'), (moves, '动作')):
        fit = [(w * (1 - 0.5 * abs(t - at) / near), t) for t, w in marks if abs(t - at) <= near]
        if fit:
            return round(float(max(fit)[1]), 3), what   # 要写进脚本里：留成普通的数
    return at, ''


def pace_word(v):
    return '几乎不动' if v < STILL else '动得慢' if v < SLOW else '动得不少' if v < FAST else '动得很快'


def place_word(x, y):
    return ('左边' if x < 0.38 else '右边' if x > 0.62 else '中间') + ('偏上' if y < 0.38 else '偏下' if y > 0.62 else '')


def facts(np, route, heard, fps, width, height):
    """收成一份数：给话用，也给测试看。"""
    here = np.array(route['here']) > 0.5
    pick = lambda key: np.array(route[key], float)[here] if here.any() else np.zeros(1)   # noqa: E731
    fast = tile_draw.speed_of(route, fps)
    size = float(np.median(pick('size'))) / height
    return dict(seconds=len(here) / fps, here=float(here.mean()), seen=route['how'].count('f') / max(1, len(here)), move=float(np.median(fast[here])) if here.any() else 0.0,
                x=float(np.median(pick('x'))) / width, y=float(np.median(pick('y'))) / height, size=size,
                light=float(np.median(route['light'])), head=float(np.median(pick('head'))), shots=len(route['shots']), people=route['said']['people'],
                beats=len(heard['beats']), music=heard['kind'] == '有节奏', short=heard['kind'] == '太短', parts=sections(np, route, heard, fps))


def troubles(f, box=False):
    """这份素材哪里不合适，和更合适的做法。没有就回空的。"""
    out = []
    if f['here'] < 0.5:
        out.append(f'要跟的只有 {f["here"]:.0%} 的时间在画面里，别的时候镜头没有东西可跟。换一段人一直在的，或者用 --from --to 只做他在的那几秒。')
    if f['head'] < DARK:
        out.append(f'人那里太暗（亮度 {f["head"]:.0f}，满分 255），拼满一墙以后只看得见一团黑。放进时间线先用 cut color 集名 auto 片段 调亮、出成一段新的再做，或者换亮一点的素材。')
    if f['size'] < SMALL_HEAD:
        out.append(f'人太小（脸只有画面高的 {f["size"]:.1%}），拼起来认不出是谁。换近一点的镜头；一定要用就 --zoom 1.6 拉近，画面会糊一点。')
    if not box and f['seen'] < 0.3 and f['here'] >= 0.5:
        out.append('多半时间看不到正脸（背对镜头、被挡住），是靠头上的花纹跟的，容易飘。先看成片再交；飘得厉害就换正面的素材。')
    if f['shots'] > 1 and f['seconds'] / f['shots'] < 1.5:
        out.append(f'这一段切了 {f["shots"]} 个镜头，平均 {f["seconds"] / f["shots"]:.1f} 秒一个，跟头的感觉还没出来就换了。用一镜到底的原素材做，剪辑放在后面。')
    if f['seconds'] < 2.5:
        out.append(f'只有 {f["seconds"]:.1f} 秒，刚看出是什么就没了。3 秒以上才好看。')
    return out


def fits(f):
    """每个模板在这份素材上合不合适：[(模板, 合适不合适的一句话)]。"""
    long = f['seconds']
    if f['head'] < DARK:
        return [('四个都一样', '人那里太暗，先调亮再做。')]
    return [
        ('锁头跟拍', '人几乎不动，看不出镜头在跟，单用会像没做。' if f['move'] < STILL else '合适。' if f['move'] >= SLOW else '能用，动得慢，感觉会比较轻。'),
        ('卡点翻镜', '合适，有清楚的重拍。' if f['music'] and f['beats'] >= 3 else
         ('拿不准：这一段太短，听不准有没有节奏' if f['short'] else '不合适：没有音乐' if not f['music'] else '不合适：重拍太少') + ('，只能对着动作甩，不如别的。' if f['move'] >= SLOW else '，人也没有大动作，没有东西可卡。')),
        ('万花筒', '合适，人不怎么动也好看。' if f['move'] < SLOW else '能用，人动得快时花纹会乱，放在动得慢的那几段。'),
        ('分身旋进', '不合适：太短，转进来就没了，要 5 秒以上。' if long < 4.5 else '合适，人不怎么动也有戏，放开头或副歌第一下。')]


def words(f, heard, start, box=False):
    """报给成员的几行。start 是这一段在原片里从第几秒起，报的秒都按原片算。"""
    lines = [f'{f["seconds"]:.1f} 秒，' + (f'{f["shots"]} 个镜头' if f['shots'] > 1 else '一镜到底') + '。'
             + ('跟的是框住的那一块，' if box else f'同时最多 {f["people"]} 个人，跟的那一个' if f['people'] > 1 else '一个人，') + f'在画面{place_word(f["x"], f["y"])}，'
             + ('' if box else f'脸占画面高 {f["size"]:.0%}，') + f'{pace_word(f["move"])}，{f["here"]:.0%} 的时间在画面里。'
             + ('人那里太暗。' if f['head'] < DARK else '画面偏暗，人看得清。' if f['light'] < 45 else '够亮。')]
    if heard['kind'] == '有节奏':
        gaps = f'约 {heard["beat"]:.2f} 秒一拍' if heard.get('beat') else ''
        lines.append(f'声音：有节奏，{gaps}，听得出 {f["beats"]} 下重拍。' + ('' if heard.get('sure', True) else '拍子落在哪听不准，重拍挑的是声音最重的那几下，不一定在拍子上。'))
    else:
        lines.append('声音：' + ('没有。' if heard['kind'] == '没有声音' else '太短，听不准有没有节奏，不能拿来卡点。要卡点就放长到 5 秒以上。' if heard['kind'] == '太短' else '有声音但没有节奏（说话、环境声这类），不能拿来卡点。'))
    if len(f['parts']) > 1:
        level = [p['loud'] for p in f['parts'] if p['loud'] is not None]
        top, flat = max(level, default=0), not level or max(level) - min(level) < 2 or heard['kind'] == '没有声音'   # 一样响的不提声音

        def loud(p):
            return '' if flat or p['loud'] is None else '，声音' + ('最响' if p['loud'] > top - 2 else '中等' if p['loud'] > top - 7 else '轻')
        lines.append('前后不一样，分得出这几段：\n' + '\n'.join(
            f'  {start + p["at"]:.2f} 到 {start + p["to"]:.2f} 秒：{pace_word(p["move"]) if p["here"] > 0.3 else "人不在"}{loud(p)}{"，很暗" if p["head"] < DARK and p["here"] > 0.3 else ""}' for p in f['parts']))
    else:
        lines.append('从头到尾差不多，没有明显的主歌副歌，整条用一种就行；想分段就自己定时刻。')
    return lines
