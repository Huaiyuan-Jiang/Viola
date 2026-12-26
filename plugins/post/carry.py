"""做过的遮挡（打码、去水印、消除）自动跟着走：拿没遮过的那份做防抖、降噪、抠像、追踪拼贴这些，软件换成带着码的那份来做，用户不用知道有这回事。

次序是先在没遮的画面上把要量的量完（抖动、噪点、头在哪），动手做以前才换：打了码的画面上量，马赛克块自己在动，会把防抖带偏，脸也认不出来。
- 有一件遮挡盖满这几秒、该遮的它都遮着：直接拿它的成片当素材。
- 只遮了其中几秒，或者几件各遮各的：照每一件每一帧的位置，把遮好的那几块贴到一份底上，拿这份底去做（活.json 里记 auto，后期页不列它）。
- 对不上的（底下挪过画面、改过时长，位置读不出又压在一起，帧数、大小不一样）不硬合：照原来的素材做，回话里说清哪一件没带上。
- 没做满的不带（short）：以前的版本碰到停住不动的录屏、丢了帧的监控，只做出前面一小截。带上它，后面那几秒照样露着，看起来却像都遮好了。先把它重做满。
- 素材是从打过码的那份另外做出来的（through）、码打在调过颜色的那份上的（colours），位置或颜色没有把握，也不带，说清怎么办。
- 软件检查没过的照样带（不带露得更多），回话第一句说遮没遮住说不准。
- 打码、去水印、消除自己不带别的遮挡：两处遮挡谁接着谁做，由成员写明（拿上一件的成片当素材，或者一次写几个框），软件不替他合。替他合过一次，重做其中一件时几件会互相套住，越做越多。

别的工具要接：照 easy.py 的 start_job、run_script 走的什么都不用写，run_script 自己会带。自己跑脚本的，在建好活、量完、动手做以前写一句
carry.bring(host, work, out)（out 是 cmd_new 填好的那个 dict）。换了素材的，没遮的那份记在 活.json 的 carried.source、carried.range，脚本里用 job.raw 读。
"""
import json
import math
import re
from pathlib import Path
from types import SimpleNamespace

from . import checker, masked, tile_cover
from .tile_cover import BROKEN, hides

OUT_OF_STEP = 0.1   # 两边的帧差出一帧的一成以上，就是没对齐
WHY_NOT = {
    '挪过': '这份素材底下已经做过防抖、抠像、变速这类会挪动画面的后期，码的位置对不上了',
    '叠过': '{0}是在另一件挪动过画面的后期上打的，位置对不到这份素材上',
    '看不出': '{0}每一帧遮在哪儿看不出来，又和别的遮挡压在一起',
    '调色': '{0}是在调过颜色的那份上打的，搬过来会是一块颜色不一样的方块',
    '切过': '{0}是在原来那份素材上做的，这份素材是后来从它另外做出来的，里面没有',
    '重做': '{0}是打在以前那一份上的，这份素材后来用同一个名字重新做过，对不上了',
    '没满': '{0}当时没做满，有几秒放出来还是原来的画面',
    '改过': '{0}的 做.py 后来改过、还没重跑，说不准遮的是哪儿',
    '错开': '{0}的帧和这份素材对不齐',
    '大小': '{0}的画面大小或者声音和这份素材不一样',
    '没合成': '几件遮挡没能合到一份画面里（{0}）',
}


def flat(host, work, names):
    """这几件都没有挪动画面、没改时长：遮挡、只调颜色的。"""
    for name in names:
        spec = host.job_of(Path(work), name)
        if spec['intent']['time']['mode'] != '不变' or not (hides(spec) or spec['intent'].get('what') == '颜色'):
            return False
    return True


def colours(host, work, names):
    """这几件里只调颜色的是哪几件：两边不一样，画面的颜色就不一样，码搬过去是一块色块。"""
    return [x for x in names if host.job_of(Path(work), x)['intent'].get('what') == '颜色']


def through(work, spec, without, near):
    """素材是从别的素材另外做出来的（切片段、补帧、逐帧演示），那一份的这几秒打过码、它没带着：回 (哪几份新文件, 哪几件码)。
    位置隔着一层，不替他搬，请他先把那份新文件重新做一次。near 是直接打在这份素材上的，照常带。"""
    src, rng = spec['source'], spec['range']
    try:
        at = float(rng['first']) - float(src.get('start') or 0)
        roots = [r for r in masked._roots(work, src['file'], at, at + int(rng['frames']) * float(rng['frame_dur']), src.get('sha256') or '', src.get('size') or 0, src.get('quick') or '') if r['made']]
        masks = masked._masks(work) if roots else []
        rows = [(r['made'][-1], m['name']) for r in roots for m in masked._lost(work, r, masks, without) if m['name'] not in near and m['name'] != spec.get('id')]
        return list(dict.fromkeys(x for x, _ in rows)), list(dict.fromkeys(x for _, x in rows))
    except BROKEN:
        return [], []


def parted(work, spec, without):
    """打在素材以前那一份上的码：素材是另外做出来的，后来用同一个名字重新做过。回是哪几件。"""
    src, rng = spec['source'], spec['range']
    try:
        at = float(rng['first']) - float(src.get('start') or 0)
        masks = [m for m in masked._masks(work) if m['name'] != spec.get('id')]
        roots = masked._roots(work, src['file'], at, at + int(rng['frames']) * float(rng['frame_dur'])) if masks else []
        return list(dict.fromkeys(m['name'] for r in roots for m in masked._lost(work, r, masks, without) if masked._remade(work, r, m)))
    except BROKEN:
        return []


def kinds(host, work, names):
    return '、'.join(f'{x}（{hides(host.job_of(Path(work), x)) or "遮挡"}）' for x in names)


def plan(host, work, spec, without=()):
    """这件活该带上哪几件遮挡、怎么带：dict(way='不用'|'换'|'合'|'带不了', names, why, …)。只读活.json 和几份指纹，不碰画面。"""
    top, none = Path(work).resolve(), dict(way='不用', names=[], why='')
    if spec.get('auto') or spec.get('carried') or hides(spec):
        return none
    lost, bases, mine = tile_cover.missing(host, top, spec, skip=without)
    cut, deep = through(top, spec, without, {x['name'] for x in lost})
    if deep:
        return dict(way='带不了', names=deep, why=WHY_NOT['切过'].format(kinds(host, top, deep)), cut=cut)
    if old := parted(top, spec, without):
        return dict(way='带不了', names=old, why=WHY_NOT['重做'].format(kinds(host, top, old)))
    if not lost:
        return none
    names = [x['name'] for x in lost]
    fail = lambda why, *who: dict(way='带不了', names=names, why=WHY_NOT[why].format(kinds(host, top, who) if who else ''))   # noqa: E731
    try:
        if not mine['exact'] or not flat(host, top, mine['below']):
            return fail('挪过')
        n, step = int(spec['range']['frames']), float(spec['range']['frame_dur'])
        size = spec['source']['width'], spec['source']['height']
        want, whole, tint = {*names, *mine['held']}, [], colours(host, top, mine['below'])
        if thin := [x['name'] for x in lost if short(host, top, x, mine, lost)]:
            return dict(fail('没满', *thin), short=thin)
        for x in [*lost, *bases]:
            x['shift'], even = aligned((mine['lo'] - x['lo']) / step, step, bottom(host, top, spec, mine['below']), bottom(host, top, x['spec'], x['under']))
            x['even'] = x['exact'] and even and abs(x['step'] - step) < 1e-6
            x['size'] = (x['spec']['source']['width'], x['spec']['source']['height'])
            extra = [y for y in [x['name'], *x['under']] if y not in mine['below']]
            if (x['even'] and x['size'] == size and 0 <= x['shift'] <= x['frames'] - n and want <= x['has']
                    and x['spec']['intent']['sound']['mode'] == '不变' and all(hides(host.job_of(top, y)) for y in extra) and flat(host, top, extra)
                    and not any(tile_cover.given_back(host, top, y) for y in {*x['has'], *x['under']} if y not in mine['below'])):   # 里面还留着用户退回了的那处，不整份拿来用，只贴它自己遮的那块
                whole.append(x)
        if whole:
            x = max(whole, key=lambda x: (not x['spec'].get('auto'), len(x['has']), x['name']))
            return dict(way='换', names=names, why='', base=x['name'], shift=x['shift'])
        for x in lost:
            if not x['even']:
                return fail('错开' if x['exact'] and flat(host, top, x['under']) else '叠过', x['name'])
            if x['size'] != size:
                return fail('大小', x['name'])
            if not flat(host, top, [x['name'], *x['under']]):
                return fail('叠过', x['name'])
            if colours(host, top, x['under']) != tint:
                return fail('调色', x['name'])
            if host.edited(top, x['name']):
                return fail('改过', x['name'])
            x['rects'] = host.places(top, x['name'], x['spec'])
            box = x['spec']['intent'].get('where') == 'box'
            # 位置是软件自己写的，框里每个点都遮着；自己写的脚本，框里可能只遮了一部分
            x['solid'] = bool(x['rects']) and box and solid(host, top, x)
            if x['rects'] is False or not box:
                x['rects'], x['solid'] = [[[0, 0, *size]] * x['frames']] if not box else None, False
            elif x['rects'] is None:
                x['rects'] = [[b] * x['frames'] for b in x['spec']['intent']['boxes']]
            if x['rects'] is None:
                x['rects'] = [[b] * x['frames'] for b in x['spec']['intent']['boxes']]
        loose = [x for x in lost if not x['solid']]
        for i, x in enumerate(loose):
            for y in loose[i + 1:]:
                if x['name'] not in y['has'] and y['name'] not in x['has'] and touch(x, y, n):
                    return fail('看不出', x['name'], y['name'])
        return dict(way='合', names=names, why='', films=lost)
    except BROKEN:
        return fail('没合成', *names)


def short(host, work, x, mine, lost):
    """这件遮挡在这一段里有没有哪几秒该遮、却没做出来（和 post check 的「没做满」、出片前那一道同一套）。
    重做它的那几件（lost 里写明重做它的）补上了的不算。接着没做满的那件做的，底下缺的几秒它也缺。"""
    holes = []
    for name in [x['name'], *x['under']]:
        spec = host.job_of(work, name) if name != x['name'] else x['spec']
        at, rng = tile_cover.reach(host, work, spec), spec['range']
        step, first, n = float(rng['frame_dur']), float(rng['first']), int(rng['frames'])
        near = step * 1.5
        for a, b in checker.uncovered(SimpleNamespace(spec=spec, fps=1 / step, first=first, n=n)):
            a, b = a - first + at['lo'], b - first + at['lo']
            if name == x['name'] or (x['lo'] <= at['lo'] + near if b <= at['lo'] + near else x['hi'] >= at['hi'] - near):
                holes.append((a, b))
    for z in lost:
        if z['name'] != x['name'] and x['name'] in z['has'] and x['name'] not in z['under']:
            holes = [(p, q) for a, b in holes for p, q in ((a, min(b, z['lo'])), (max(a, z['hi']), b)) if q > p]
    return any(min(b, mine['hi']) - max(a, mine['lo']) > x['step'] / 2 for a, b in holes)


def bottom(host, work, spec, below):
    """最底下那一件（直接拿原片做的）取的是原片哪几帧。"""
    return (host.job_of(work, below[-1]) if below else spec)['range']


def aligned(at, step, mine, his):
    """这一段的第 0 帧是遮好那份的第几帧：(第几帧, 对不对得上)。at 是两边开头差几帧。
    有补帧的那种（range.fill：帧不匀，或者画面比声音晚开始），每一格放的是那一刻正显示着的那一帧；没有的，每一格就是原片那一帧自己。
    两边不一样时差的不到一帧是正常的：找放着同一帧的那一格。"""
    slack = 0.0012 / step   # 和 postkit 排帧用的余量一样（时间戳按毫秒存的）
    near, a, b = round(at), mine.get('fill') is not None, his.get('fill') is not None
    if abs(at - near) <= OUT_OF_STEP:
        return near, True
    if b and not a:
        return math.ceil(at - slack), True
    if a and not b:   # 遮好那份从原片的头一帧做起、这一段的开头还停着等这一帧的：停着的那几格它那边没有
        return math.floor(at + slack), not (at < 0 and abs(float(his['first']) - float(mine['fill'])) < step / 2)
    return near, False


def solid(host, work, x):
    """这件是软件自己的打码（一条命令做的），RECTS 里每个框整块都是码。"""
    if hides(x['spec']) != '打码' or not re.fullmatch(r'打码 (马赛克|模糊)', str(x['spec'].get('note') or '')):
        return False
    try:
        return bool(re.search(r"^RECTS = json\.loads\('", (work / host.layout.script_rel(work, x['name'])).read_text(encoding='utf-8'), re.M))
    except OSError:
        return False


def touch(x, y, n):
    """两件在这一段里有没有哪一帧压在一起。"""
    for k in range(n):
        a, b = ([one[k + z['shift']] for one in z['rects'] if one[k + z['shift']]] if 0 <= k + z['shift'] < z['frames'] else [] for z in (x, y))
        if any(p[0] < q[0] + q[2] and q[0] < p[0] + p[2] and p[1] < q[1] + q[3] and q[1] < p[1] + p[3] for p in a for q in b):
            return True
    return False


def bring(host, work, out):
    """把这件活的素材换成带着遮挡的那份。换了的、带不了的都写在 out['carry']（plan 的那份），要说的话在 out['carry_said']。"""
    top, spec = Path(work).resolve(), out['spec']
    ask = out.get('without') or {}
    got = plan(host, top, spec, ask.get('names') or ())
    bare = [x['name'] for x in tile_cover.missing(host, top, spec)[0] if x['name'] in ask['names']] if ask and not hides(spec) else []   # 真会露出来的才说
    if ask:
        spec['bared'] = dict(names=ask['names'], why=ask['why'])
        save(out)
    if got['way'] == '合':
        try:
            got['base'], got['shift'] = fuse(host, top, out, got['films']), 0
        except (host.Bad, *BROKEN) as error:
            got = dict(way='带不了', names=got['names'], why=WHY_NOT['没合成'].format(host.scrub(error, top)[:200]))
    if got['way'] in ('换', '合') and (bad := swap(host, top, out, got)):
        got = dict(way='带不了', names=got['names'], why=WHY_NOT[bad].format(kinds(host, top, [got['base']])))
    if got['way'] == '带不了':   # 换上时间线时照它说：照原样重做一次还是带不上（cut 的 unmasked.py）
        spec['uncarried'] = dict(names=got['names'], why=got['why'], **({'short': got['short']} if got.get('short') else {}))
        save(out)
    if got['way'] in ('换', '合'):   # 照样带（不带露得更多），可遮没遮住说不准的要说清
        got['unsure'] = {x: why for x in got['names'] if (why := host.status(top, top / host.HOME / x)).startswith(('检查没过', '成片还没查', '成片查过以后又改了'))}
    out['carry'], out['carry_said'] = got, say(host, top, spec, got, dict(ask, names=bare) if bare else {})
    out['carry_first'] = got['way'] == '带不了' or bool(out.get('without')) or bool(got.get('unsure'))   # 遮住的东西会露出来、说不准的，放在回话第一句
    if got['way'] in ('换', '合') and out.get('apart'):   # 「旧的照样留着」那几句：旧的已经一起带在这一件里了
        out['apart'] = '\n'.join(x for x in out['apart'].split('\n') if not any(x.startswith(f'{y} 遮的不是这一处') for y in got['names']))
    return got


def save(out):
    (Path(out['folder']) / '活.json').write_text(json.dumps(out['spec'], ensure_ascii=False, indent=1), encoding='utf-8')


def swap(host, top, out, got):
    """活.json 的素材、起止换成带着遮挡的那份成片里的同样几帧。换好了回空的；对不上什么都不改，回为什么（WHY_NOT 里的）。"""
    spec, m, name = out['spec'], host.media(), got['base']
    film, src, rng = top / host.HOME / name / '成片.mp4', spec['source'], spec['range']
    info, step, n = m.probe(film), rng['frame_dur'], rng['frames']
    times = m.frame_times(film, info['start'] + (got['shift'] - 1.5) * step, info['start'] + got['shift'] * step + 1)   # 往后多读一秒：有 B 帧的片子，包不是按显示的先后放的，卡得太紧会漏
    want = info['start'] + got['shift'] * step
    near = min(times, key=lambda t: abs(t - want), default=None)
    if near is None or abs(near - want) > step * 0.25:
        return '错开'
    if (info['width'], info['height']) != (src['width'], src['height']) or bool(info['audio']) != bool(src['audio']):
        return '大小'
    base = host.job_of(top, name)
    took = {x: host.took_of(top, [x])[x] for x in dict.fromkeys([name, *got['names'], *tile_cover.covered(host, top, [name])])}
    spec['carried'] = dict(names=got['names'], base=name, took=took, source=src, range=rng)
    spec['source'] = {**{k: v for k, v in src.items() if k != 'quick'}, 'file': base['output'], 'sha256': took[name]['out'], 'size': film.stat().st_size, 'rotation': 0, 'audio': bool(info['audio']),
                      'audio_streams': info.get('audio_streams', 1 if info['audio'] else 0), **{k: info[k] for k in ('pix_fmt', 'matrix', 'range', 'tags', 'start', 'duration')}}
    spec['range'] = {**{k: v for k, v in rng.items() if k not in ('fill', 'from_head')}, 'first': round(near, 6), 'asked': [round(near, 6), round(near + (n - 1) * step, 6)]}
    save(out)
    return ''


def redone(films, x, k):
    """这一段的第 k 帧，x 遮的那一处有重做它的那件来贴（建活时逐帧核过遮的是同一处），不用再贴它自己。
    接着它做、遮的是另一处的不算：那一件只贴自己遮的那块，x 的这块还得贴。"""
    return any(y['name'] > x['name'] and x['name'] in y['redone'] and 0 <= k + y['shift'] < y['frames'] for y in films)


def fuse(host, top, out, films):
    """几件各遮各的、只遮了几秒的：照每一件每一帧的位置，把遮好的那几块贴到同一份底上。回合好的那一件的名字。"""
    from . import easy
    spec = out['spec']
    src, rng, m = spec['source'], spec['range'], host.media()
    boxes = [b for x in films for b in x['spec']['intent'].get('boxes') or []] if all(x['spec']['intent'].get('where') == 'box' for x in films) else '全画面'
    begin = src.get('start') or 0
    # 起止照这件活自己的那几帧写，停在最后一帧上：建出来的帧数要和它一样
    a = SimpleNamespace(start=f'{(rng["asked"][0] if rng.get("fill") is not None else rng["first"]) - begin:.6f}', end=f'{rng["asked"][1] - begin:.6f}', redo='', face=True)
    base = easy.start_job(host, top, a, dict(fps=None, duration=src['duration']), top / src['file'], boxes, '任意', '遮好的底', '打码 合在一起')
    made = base['spec']
    names = [x['name'] for x in films]
    made.update(auto=True, redo=names, took=host.took_of(top, names))
    save(base)
    if made['range']['frames'] != rng['frames'] or abs(made['range']['first'] - rng['first']) > rng['frame_dur'] * OUT_OF_STEP:
        raise host.Bad(f'帧数对不上：{made["range"]["frames"]} 和 {rng["frames"]}')
    rows = []
    # 自己写脚本遮的先贴，软件打的码后贴：码整块都是实的，盖在最上面不会把别人的脸又带出来；叠着做的，上面那件后贴
    for x in films:
        x['redone'] = tile_cover.covered(host, top, [x['name']]) - {x['name']}
    for x in sorted(films, key=lambda x: (x['solid'], hides(x['spec']) == '打码', len(x['under']), x['name'])):
        info = m.probe(top / x['spec']['output'])
        rects = [[None if r and redone(films, x, k - x['shift']) else r for k, r in enumerate(one)] for one in x['rects']]
        rows.append(dict(film=x['spec']['output'], shift=x['shift'], frames=x['frames'], rects=rects, matrix=info['matrix'], full=info['range'] == 'full'))
    body = f'''import subprocess
import numpy as np

FILMS = json.loads(pathlib.Path(__file__).with_name('遮好的.json').read_text(encoding='utf-8'))   # 哪几份成片、每一帧贴哪几块


def reader(x):
    """这份遮好的成片，从这一段用得到的第一帧读起。"""
    first = max(0, x['shift'])
    vf = f"select='gte(n,{{first}})',scale=in_color_matrix={{x['matrix']}}:in_range={{'pc' if x['full'] else 'tv'}},format=rgb24"
    p = subprocess.Popen([postkit.media.tool('ffmpeg'), '-v', 'error', '-nostdin', '-i', str(job.project / x['film']), '-map', '0:v:0', '-vf', vf,
                          '-fps_mode', 'passthrough', '-f', 'rawvideo', '-'], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    size = job.width * job.height * 3
    try:
        while len(raw := p.stdout.read(size)) == size:
            yield np.frombuffer(raw, np.uint8).reshape(job.height, job.width, 3)
    finally:
        p.kill()
        p.wait()


for x in FILMS:
    x['read'] = reader(x)


def fix(f):
    a = f.array()
    for x in FILMS:
        k = f.i + x['shift']
        if not 0 <= k < x['frames']:
            continue
        pic = next(x['read'], None)
        if pic is None:
            raise SystemExit(f"{{x['film']}} 第 {{k}} 帧读不出来")
        for one in x['rects']:
            if one[k]:
                X, Y, W, H = one[k]
                a[Y - f.y0:Y - f.y0 + H, X - f.x0:X - f.x0 + W] = pic[Y:Y + H, X:X + W]


report = job.each(fix{", area='full'" if boxes == '全画面' else ''})
extra = dict()'''
    Path(base['script']).with_name('遮好的.json').write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    easy.write_script(top, base, '把前面打过的码、去过的水印合到一份画面里，给后面的后期当素材。软件自己做的。', body)
    easy.run_script(host, top, base)
    return base['job']


def say(host, top, spec, got, ask):
    """回话里的话：带上了哪几件；带不了的放第一句，说清楚换上以后会怎样、怎么办。"""
    told = (f'照你写的原因没带 {"、".join(ask["names"])}：{ask["why"]}。交片时要照实告诉用户这几秒遮住的东西露出来了。' if ask else '')
    if got['way'] == '不用':
        return told
    names = kinds(host, top, got['names'])
    if got['way'] == '带不了':
        file = (spec.get('carried') or {}).get('source', spec['source'])['file']
        if got.get('cut'):
            return (told + '\n' if told else '') + (f'先看这个：这几秒做过 {names}，这一件没能带上：{"、".join(got["cut"])} 是从原来那份素材另外做出来的，里面没有带着。换上时间线以后，那里遮住的东西会重新露出来。'
                                                   f'先把 {"、".join(got["cut"])} 照原来的命令重新做一次，软件会自动带上，再照原来的命令重做这一件。用户说过不用遮，才照这样用。')
        if got.get('short'):
            redo = '、'.join(f'--redo {x.split("_")[0]}' for x in got['short'])
            return (told + '\n' if told else '') + (f'先看这个：{file} 这几秒做过 {names}，这一件没能带上：{got["why"]}。换上时间线以后，那里遮住的东西会重新露出来。'
                                                   f'先照原来的要求把没做满的重新做一次，命令里各自加上 {redo}，再照原来的命令重做这一件，软件会自动带上。用户说过不用遮，才照这样用。')
        return (told + '\n' if told else '') + (f'先看这个：{file} 这几秒做过 {names}，这一件没能带上：{got["why"]}。换上时间线以后，那里遮住的东西会重新露出来。'
                                               '把要遮的在这一件的 成片.mp4 上再做一遍，用最后那件；用户说过不用遮，才照这样用。')
    if got.get('unsure'):
        redo = '、'.join(f'--redo {x.split("_")[0]}' for x in got['unsure'])
        return (told + '\n' if told else '') + (f'先看这个：这几秒前面做过的 {names} 已经一起带在这一件里了，可是 {"、".join(f"{x} {why}" for x, why in got["unsure"].items())}，遮没遮住说不准。'
                                               f'先看它的成片，没遮好就先把它重做好（命令里各自加上 {redo}），再照原来的命令重做这一件，软件会自动带上新的。')
    return (told + '\n' if told else '') + f'这几秒前面做过的 {names} 已经一起带在这一件里了，不用重做。用户不要其中哪一件，就请他在后期页把那一件点退回，再做一次这一件。'


def bared(host, work, text, why):
    """--without 写的是哪几件、为什么：不带码是会露脸的事，要写一句原因。没写 --without 回 None。"""
    if not text.strip():
        if why.strip():
            raise host.Bad('--why 是配 --without 用的：不带哪几件遮挡，为什么。')
        return None
    if len(re.sub(r'[\W_]', '', why)) < 3:
        raise host.Bad('--without 是把前面打过的码、去过的水印去掉来做，那里会露出来：要用 --why 写一句原因（比如用户说这一段不用遮）。')
    every = {n: s for n, s in tile_cover.jobs(host, work) if hides(s) and not s.get('auto')}
    if text.strip() == '全部':
        if not every:
            return None
        return dict(names=sorted(every), why=why.strip())
    names = []
    for no in [x for x in re.split(r'[,，、\s]+', text.strip()) if x]:
        hit = [n for n in every if re.match(rf'{re.escape(no)}(_|$)', n)]
        if len(hit) != 1:
            raise host.Bad(f'--without {no}：没有这一件遮挡。写那件活的编号，比如 --without 001，几件一起写 --without 001,002，都不带写 全部。')
        names.append(hit[0])
    return dict(names=names, why=why.strip())
