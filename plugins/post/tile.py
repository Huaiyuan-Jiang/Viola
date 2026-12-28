"""post 追踪拼贴：镜头自己跟着人的头走，画面挪开露出来的地方用镜像翻过去的画面接上，不用打关键帧，也没有黑边。

跟头在 tile_track.py，看素材在 tile_look.py，画在 tile_draw.py（建活时复制进这件活的草稿文件夹，做.py 从那里引用，参数想调就改了再跑），
回话怎么说在 tile_say.py，和打码凑在一起时的提醒在 tile_cover.py。建活、跑、查、回话照 easy.py 的路子。
跟过一次的头记在项目草稿区 .creator/scratch/追踪拼贴/，同一段素材换模板、改力度时不用再跟一遍。
"""
import hashlib
import json
import re
import shutil
import time
from copy import copy
from pathlib import Path

from . import beat_table, carry, easy, faces, tile_cover, tile_draw, tile_look, tile_say, tile_track
from .checker import hear_from

NAMES = ('追踪拼贴', '跟拍拼贴', 'tracktile')
STYLES = {   # 命令里写的模板名 -> tile_draw.STYLES 里的名字
    '锁头跟拍': '锁头跟拍', '锁头': '锁头跟拍', '咬住': '锁头跟拍', 'lock': '锁头跟拍', '卡点翻镜': '卡点翻镜', '翻镜': '卡点翻镜', '甩镜': '卡点翻镜', 'whip': '卡点翻镜',
    '万花筒': '万花筒', 'kaleido': '万花筒', '分身旋进': '分身旋进', '旋进': '分身旋进', 'dive': '分身旋进', '原样': '原样', 'plain': '原样'}
LONGEST = 45        # 前台一次大约最多做多少秒，再多交给后台
HARD = 90           # 头快跟完的时候放宽到这么多：一次调用最多两分钟，留出余量
MS_READ, MS_REST = (25.0, 9.7), (1.0, 21.5)   # 还没量过这台电脑时先这么估，毫秒：跟头、出片各是每帧固定的一份，加每百万像素的一份（24 线程、有独显的机器，720p、1080p、4K 各量过）
SECOND = 0.4        # 跟头要读两遍：第一遍认脸，第二遍看花纹往哪走。第二遍一帧的活量到是第一遍的三成，往多里算
KEPT = 20           # 跟过的头最多记几份


# ---- 命令行 ----
def number(host, text, what, low, high):
    try:
        value = float(str(text).strip())
    except ValueError:
        value = None
    if value is None or not low <= value <= high:
        raise host.Bad(f'{what} 写 {low:g} 到 {high:g} 的数，你写的是「{text}」。')
    return value


def style_of(host, text, what='--style'):
    style = STYLES.get(str(text).strip().lower())
    if not style:
        raise host.Bad(f'没有「{text}」这个模板。{what} 写 锁头跟拍、卡点翻镜、万花筒 或 分身旋进。')
    return style


def parts_of(host, text, start, dur, power, pace):
    """--parts 写的几段：[dict(at, style, power, pace)]，at 从这一段素材的开头数，还没贴到拍子上。"""
    out = []
    for item in [x for x in re.split(r'[,，;；、\n]+', text) if x.strip()]:
        hit = re.fullmatch(r'\s*([\d.:]+?)\s*(?:秒|s)?\s*[:：=\-]?\s*([^\s\d/.:：]+)\s*(?:/\s*([\d.]+)\s*)?(?:/\s*([\d.]+)\s*)?', item)
        if not hit:
            raise host.Bad(f'--parts 里「{item.strip()}」看不懂。写成 --parts "0 锁头跟拍, 12.4 卡点翻镜/8"：先写从第几秒起，再写模板名，要的话后面加 /力度，再加 /快慢（都是 0 到 10，平常是 5）。')
        out.append(dict(at=host.seconds(hit[1].rstrip(':'), '--parts 里的秒') - start, style=style_of(host, hit[2], '--parts 里的模板'),
                        power=number(host, hit[3], '力度', 0, 10) if hit[3] else power, pace=number(host, hit[4], '快慢', 0, 10) if hit[4] else pace))
    if not out:
        raise host.Bad('--parts 是空的。写成 --parts "0 锁头跟拍, 12.4 卡点翻镜"。')
    out.sort(key=lambda p: p['at'])
    out = [p for k, p in enumerate(out) if k + 1 == len(out) or out[k + 1]['at'] > 0.02]   # 都在这一段开头以前的，只有最后一个管用
    if out[0]['at'] >= dur - 0.05:
        raise host.Bad(f'--parts 里的秒都在这一段（{start:.2f} 到 {start + dur:.2f} 秒）以外。秒按原片算。')
    if out[0]['at'] > 0.3:   # 从中间才开始的：前面不加效果
        out.insert(0, dict(at=0.0, style='原样', power=power, pace=pace))
    out[0]['at'] = 0.0
    return [p for p in out if p['at'] < dur - 0.05]


def settle(host, parts, beats, moves, start, dur):
    """每一段的起点贴到最近的重拍或动作上，太短的说清楚。回说的话。"""
    least = [3.0 if p['style'] == '分身旋进' else 1.2 for p in parts]
    ends = lambda k: parts[k + 1]['at'] if k + 1 < len(parts) else dur   # noqa: E731
    for k, p in enumerate(parts):
        if len(parts) > 1 and ends(k) - p['at'] < least[k] - 0.02:
            raise host.Bad(f'--parts 里从第 {start + p["at"]:.2f} 秒起的{p["style"]}只有 {max(0.0, ends(k) - p["at"]):.1f} 秒，看不清就换了，没有做。'
                           f'这一种至少要 {least[k]:g} 秒，把起止错开一点，或者并到旁边那一段。')
    said = []
    for k, p in enumerate(parts[1:], 1):
        at, what = tile_look.snap(p['at'], beats, moves)
        if at - parts[k - 1]['at'] < least[k - 1] or ends(k) - at < least[k]:   # 贴过去就有一段太短了：照写的那一秒
            at, what = p['at'], ''
        p['at'] = at
        said.append(f'第 {start + at:.2f} 秒换成{p["style"]}' + (f'（贴着{what}）' if what else ''))
    return said


def factor(p):
    """0 到 10 的力度、快慢换成画的时候用的倍数：5 是 1 倍；力度 10 是两倍、0 是没有，快慢每差 5 是两倍半。"""
    return dict(at=round(p['at'], 3), style=p['style'], power=round(p['power'] / 5, 3), pace=round(2.5 ** ((p['pace'] - 5) / 5), 3))


# ---- 素材 ----
def see_through(host, source, info, start, dur, every=False):
    """带透明的素材：抠掉的背景其实还在画面里，只是标着「透明」，镜头一挪开会整个露出来。是就说清楚怎么办，不做。
    只看要做的这一段。先看头、中、尾三帧，明摆着透明的马上就说；every：动手之前整段一帧一帧看过，只透明一阵的也认得出。"""
    clear = re.match(r'(yuva|rgba|bgra|argb|abgr|gbrap|ya8|ya16|ayuv|vuya|pal8)', str(info.get('pix_fmt')))
    code, out, _ = host.media().run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream_tags=alpha_mode', '-of', 'csv=p=0', source], timeout=60)
    if not clear and (code or out.strip() != b'1'):
        return
    if clear:   # 写着能带透明，不等于真有透明的地方（有的录屏就这样）：量每一小块透不透
        looks = [(max(0.0, start - 0.1), ['-t', f'{dur + 0.2:.3f}'])] if every else [(start + dur * at, ['-frames:v', '1']) for at in (0.0, 0.5, 0.95)]
        for at, much in looks:
            _, got, _ = easy.ff(host, ['-ss', f'{at:.3f}', '-i', str(source), *much, '-vf', 'format=rgba,alphaextract,scale=64:36', '-f', 'rawvideo', '-pix_fmt', 'gray', '-'], timeout=1800)
            if got and min(got) < 250:   # 一帧都读不出来的是坏片，后面读原片的时候会说
                break
        else:
            return
    raise host.Bad(f'{Path(source).name} 带透明（抠掉过背景的那种），这个效果做不了，没有做：抠掉的背景其实还藏在画面里，镜头一挪开会整个露出来。'
                   '下一步：把它叠在想要的背景上（背景放下面一条轨，它放上面一条），用 cut export 出成一段普通的视频，再拿那一段来做；背景本来就能给人看的，直接用抠之前的原片做。')


def listen(np, host, source, info, start, dur):
    """这一段的声音里有什么。没有声音回「没有声音」。"""
    rate = 22050
    if not (info.get('audio') or info.get('audio_streams')):
        return tile_look.hear(np, np.zeros(0, np.float32), rate, dur)
    seek, cut = hear_from(source, start, dur)
    code, raw, _ = easy.ff(host, [*seek, '-i', str(source), '-vn', '-map', '0:a:0', '-af', cut, '-ac', '1', '-ar', str(rate), '-f', 'f32le', '-'])
    return tile_look.hear(np, np.zeros(0, np.float32) if code else np.frombuffer(raw[:len(raw) // 4 * 4], np.float32), rate, dur)


def from_table(host, work, given, start, dur, source=''):
    """用户自己定的拍子：look beats 从同一份素材存的拍点表。回这一段里的 [(时刻, 多重)]，秒从这一段开头数；小节头那一下最重。记着没把握的、别的素材的（source 是这次的素材）、后来又量过的都不收。"""
    path = host.inside(work, given, '拍点表')
    rows = [line.split('\t') for line in path.read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    told = beat_table.wrong(path, given, source)
    if told:
        raise host.Bad(told)
    head = [x.strip() for x in rows[0]] if rows else []
    if '秒' not in head:
        raise host.Bad(f'{given} 不是拍点表（第一行要有「秒」这一列）。用 look beats 素材 --tsv {given} 从这份素材存一份。')
    rows = [dict(zip(head, (x.strip() for x in r))) for r in rows[1:]]
    if any(r.get('把握') == '没把握' for r in rows):
        raise host.Bad(f'{given} 里记着拍子没把握，不能照它甩。{tile_say.OWN}')
    try:
        beats = [(float(r['秒']) - start, 1.0 if r.get('小节头') == '是' else 0.7) for r in rows]
    except (KeyError, ValueError):
        raise host.Bad(f'{given} 里有一行的秒数读不出来。用 look beats 素材 --tsv {given} 重新存一份。') from None
    beats = [(round(t, 3), w) for t, w in beats if 0 <= t < dur]
    if len(beats) < 2:
        raise host.Bad(f'{given} 里落在这一段（第 {start:.2f} 到 {start + dur:.2f} 秒）的拍子不到两下。拍点表要从同一份素材存。')
    return beats


def drop_job(work, out):
    """没做成（没认到人这类）、只是看一看：把刚占的这件空活收掉，不在用户的项目里留一个空文件夹。只删自己这次建的、还没有成片的。"""
    folder, script = Path(out['folder']), Path(out['script'])
    if not (folder / '成片.mp4').exists():
        for path in (folder / '活.json', script):
            try:
                was = out.get('initial_files', {}).get(path)
                if was and not path.is_symlink() and was == (path.stat().st_ino, hashlib.sha256(path.read_bytes()).hexdigest()):
                    path.unlink()
            except OSError:
                pass
        for parent in (folder, script.parent):
            try:
                parent.rmdir()
            except OSError:
                pass


def same_length(frames, n):
    """正好给 n 帧：多的不要，少的拿最后一帧补上。"""
    last, k = None, 0
    for a in frames:
        if k == n:
            return
        last, k = a, k + 1
        yield a
    for _ in range(n - k if last is not None else 0):
        yield last


class Slow(Exception):
    """前台这一次做不完。args[0]：照现在的快慢，连出片一共要多少秒。"""


class Meter:
    """边跟头边按这台电脑真实的快慢往后推，推出来这一次做不完就停下（Slow）。跟完开头几十帧就推得出，几乎不白跟；
    越往后越宽，快跟完了不丢。since：这一次从什么时候开始的，前面读素材、算指纹用掉的也算。"""

    def __init__(self, frames, passes, size, look, since):
        self.total, self.frames, self.size, self.look, self.since, self.done = frames * passes, frames, size, look, since, 0

    def work(self, k):
        """跟到第 k 帧一共做了多少活，第一遍的一帧算一份。"""
        return min(k, self.frames) + max(0, k - self.frames) * SECOND

    def tick(self):
        now, self.done = time.monotonic(), self.done + 1
        if self.done <= 8:   # 头几帧带着开解码、载模型，不拿来量
            self.first = now
        if self.done < 24:
            return
        one = (now - self.first) / (self.work(self.done) - 8)
        rest = 0 if self.look else guess(MS_REST, self.frames, self.size) * min(8.0, max(1.0, one * (1 + SECOND) / guess(MS_READ, 1, self.size)))
        need, limit = now - self.since + (self.work(self.total) - self.work(self.done)) * one + rest, LONGEST + (HARD - LONGEST) * self.done / self.total
        if need > (limit if self.done >= 64 else 2 * limit):   # 刚开头量得不太准：差得远的马上说，差不多的再看几十帧
            raise Slow(need)


def study(np, host, work, a, out, source, info, start, fps, who, box, at, since=None):
    """跟头、听声音。回一份能记下来的：路线、声音、这台电脑一帧要多久、这件活是哪份素材的哪一段。给了 since（前台）的，做不完就停在开头。"""
    kit, spec = easy.kit_module(), out['spec']
    job = kit.Job(out['folder'])
    if box and not 0 <= at < job.n:   # --to 写过了头时，真有的帧比命令里写的少
        raise host.Bad(f'--at {a.at or 0} 不在这一段里：这一段从第 {start:.2f} 秒起，到第 {start + job.n / fps:.2f} 秒就没了。--at 写量框时看的那一秒，按原片的秒。')
    under, twin, seen = tile_cover.bare(host, work, spec), None, job
    masks, over = tile_cover.beneath(host, work, spec)
    try:
        if under and under[0]:   # 素材遮过：头到没遮的那一份上去认
            b = copy(a)
            b.source, b.start, b.end, b.redo = under[0], f'{under[1]:.6f}', f'{under[1] + job.n / fps:.6f}', ''
            twin = easy.start_job(host, work, b, info, Path(work).resolve() / under[0], '全画面', '任意', '认头', '认头')   # 认完就收掉
            seen = kit.Job(twin['folder'])
            if (seen.width, seen.height) != (job.width, job.height) or abs(seen.n - job.n) > 2:
                seen, under = job, ('', 0.0)
        began, size = time.monotonic(), (job.width, job.height)
        meter = Meter(job.n, 1 if box else 2, size, a.look, since) if since is not None else None

        def read():
            frames = seen.read(area='full')
            try:
                for one in same_length((f.array() for f in frames), job.n):
                    if meter:
                        meter.tick()
                    yield one
            finally:
                frames.close()   # 停在半路的，解码程序跟着关掉
        route = tile_track.follow_box(read, job.n, fps, *size, box, at) if box else tile_track.follow(work, read, job.n, fps, *size, who)
        spent = (time.monotonic() - began) / max(1, job.n) * 1000
    except ImportError as error:
        raise host.Bad(f'{error} opencv 和 numpy 发布包自带的 Python 里都有；换回软件自带的 Python 再运行。')
    except kit.PostError as error:
        plain = re.split(r'\s*\[[^\]]* @ |\n', str(error).strip())[0][:200]   # 后面跟着的是 ffmpeg 自己的报错，成员看了用不上
        raise host.Bad(f'这份素材中间读不下去，没有做：{plain} 换一份完好的，或者用 --from --to 避开坏的那几秒。')
    except tile_track.Nobody:
        raise host.Bad(tile_say.NO_FACE_HIDDEN if under and not under[0] else tile_say.under_mask(masks, over) if masks and not under else tile_say.NO_FACE)
    except tile_track.Lost as error:
        raise host.Bad(f'这一段最多同时认到 {error.args[0]} 个人（第 {start + error.args[1] / fps:.2f} 秒），没有你说的那一个，没有做。--face 写 左、右、中间，或者从左数第几个。')
    finally:
        if twin:
            drop_job(work, twin)
    keep = dict(source={k: spec['source'].get(k) for k in ('file', 'sha256', 'start')}, range={k: spec['range'][k] for k in ('first', 'frames', 'frame_dur')})
    return dict(route=route, heard=listen(np, host, source, info, start, job.n / fps), ms=round(spent, 2), spec=keep, under='' if under is None else under[0] or '找不到', masks=[] if under else masks)


def memory(host, work, source, a, start, dur, box, at):
    """跟过的头和听出来的重拍记在哪：素材没变、段落和人没换、跟头和找拍子的代码没换，就是同一份。"""
    stat, here = source.stat(), Path(__file__)
    code = hashlib.sha256(b''.join(here.with_name(n).read_bytes() for n in ('tile_track.py', 'tile_look.py', 'tile_draw.py', 'faces.py', 'beatgrid.py'))).hexdigest()
    what = json.dumps([source.relative_to(Path(work).resolve()).as_posix(), stat.st_size, stat.st_mtime_ns, round(start, 4), round(dur, 4), a.face, box, at, code])
    return host.own(work, '.creator/scratch/追踪拼贴') / f'{hashlib.sha256(what.encode()).hexdigest()[:20]}.json'


def recall(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def remember(path, got):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(got, ensure_ascii=False), encoding='utf-8')
    for old in sorted(path.parent.glob('*.json'), key=lambda p: p.stat().st_mtime)[:-KEPT]:
        old.unlink(missing_ok=True)


# ---- 要多久 ----
def guess(rates, frames, size):
    return frames * (rates[0] + rates[1] * size[0] * size[1] / 1e6) / 1000


def cost(np, got, size, fps, parts, zoom):
    """在这台电脑上出这一条大约多少秒：拿这条的镜头真画几张量一量，再加上读、编码、检查的那一份（按跟头时量到的快慢折）。"""
    W, H = size
    plan = tile_draw.Plan(got['route'], size, fps, [factor(p) for p in parts], zoom=zoom)
    looks = [plan.looks(i) for i in range(plan.n)]
    frame = np.random.default_rng(1).integers(0, 255, (H // 8 + 1, W // 8 + 1, 3), np.uint8).repeat(8, 0).repeat(8, 1)[:H, :W].copy()
    pick = sorted({round(k * (plan.n - 1) / 5) for k in range(6)}, key=lambda i: looks[i])[:4]
    plan.draw(pick[0], frame)   # 头一张带着热身，不算
    began = time.monotonic()
    for i in pick:
        plan.draw(i, frame)
    one = (time.monotonic() - began) / sum(looks[i] for i in pick)
    slow = min(8.0, max(0.5, got['ms'] / guess(MS_READ, 1000, size)))   # 这台电脑比量的那台慢几倍
    return sum(looks) * one + guess(MS_REST, plan.n, size) * slow + 1


# ---- 看、做 ----
def run(action, work, argv, host, ctx):
    if not argv or argv[0] in ('help', '-h', '--help'):
        return tile_say.HELP, 0 if argv else 1

    def add(p):
        for name, plain in (('--style', ''), ('--parts', ''), ('--beats', ''), ('--face', ''), ('--box', ''), ('--at', ''), ('--zoom', '1'), ('--power', '5'), ('--pace', '5')):
            p.add_argument(name, default=plain)
        p.add_argument('--look', action='store_true')
    began, a = time.monotonic(), easy.parse(host, '追踪拼贴', argv, add)
    ctx = dict(ctx, inputs=[a.source])
    np = easy.numpy_or_say(host)
    zoom, power, pace = number(host, a.zoom, '--zoom', 0.5, 2.5), number(host, a.power, '--power', 0, 10), number(host, a.pace, '--pace', 0, 10)
    if a.style and a.parts:
        raise host.Bad('--style 和 --parts 只写一个：整条一种用 --style，分段换用 --parts。')
    who = faces.who_of(a.face) if a.face else None
    if who is False or who == 'all':
        raise host.Bad('--face 写 左、右、中间，或者第几个（从左数，比如 --face 2）。一次只跟一个人。')
    if a.box and a.face:
        raise host.Bad('--box 和 --face 只写一个：跟人脸用 --face，跟别的东西用 --box 框住。')
    source, info = easy.probe_source(host, work, a)
    size, fps = (info['width'], info['height']), float(host.media().fraction(info['fps']))
    start, dur = easy.span(host, a, info)
    dur = min(dur, info['duration'] - start) if info['duration'] > start else dur   # --to 写过头的，只有真有的那几秒
    table = from_table(host, work, a.beats, start, dur, source.relative_to(Path(work).resolve()).as_posix()) if a.beats else []
    loose = [t for t in beat_table.facts(host.inside(work, a.beats, '拍点表'))[1] if start <= t < start + dur] if a.beats else []
    see_through(host, source, info, start, dur)
    parts = parts_of(host, a.parts, start, dur, power, pace) if a.parts else [dict(at=0.0, style=style_of(host, a.style or '锁头跟拍'), power=power, pace=pace)]
    box = easy.boxes_of(host, [a.box], info)[0] if a.box else None
    if box and min(box[2:]) < 16:
        raise host.Bad('--box 太小：宽和高至少 16 像素，把要跟的那个东西整个框住。')
    at = round((host.seconds(a.at, '--at') - start) * fps) if a.at else 0
    if box and at < 0:
        raise host.Bad(f'--at {a.at} 在这一段开头（第 {start:.2f} 秒）以前。--at 写量框时看的那一秒，按原片的秒。')
    frames, later, where = round(dur * fps), ctx.get('later'), memory(host, work, source, a, start, dur, box, at)
    got, out, done = recall(where), None, False
    if not later and (0 if got else guess(MS_READ, frames, size)) + (0 if a.look else guess(MS_REST, frames, size)) > LONGEST:
        return to_later(ctx, argv, f'这一段有 {frames} 帧，一次调用的时间里做不完。')
    job = lambda: easy.start_job(host, work, a, info, source, '全画面', '任意', easy.clean(a.name, '追踪拼贴'), '追踪拼贴')   # noqa: E731
    try:
        if not got:
            see_through(host, source, info, start, dur, every=True)
            out = job()
            try:
                got = study(np, host, work, a, out, source, info, start, fps, who, box, at, None if later else began)
            except Slow as slow:
                return to_later(ctx, argv, f'照刚开头这一小截的快慢算，{"光是看一遍" if a.look else "这一条"}在这台电脑上要{tile_say.long_word(slow.args[0])}，一次调用的时间里做不完（先告诉用户）。')
            remember(where, got)
        if table:
            got['heard'] = dict(got['heard'], kind='有节奏', beat=round((table[-1][0] - table[0][0]) / (len(table) - 1), 3), beats=table, sure=True)
        route, heard = got['route'], got['heard']
        bared = carry.bared(host, work, a.without, a.why) or {}
        spec = dict(got['spec'], source=dict(got['spec']['source'], width=size[0], height=size[1]), intent={})
        way = carry.plan(host, work, spec, bared.get('names') or ())   # 前面打过的码自动带着（carry.py）
        warn = carry.say(host, work, spec, way, None) if way['way'] == '带不了' else ''
        price = lambda parts: cost(np, got, size, fps, parts, zoom) + (guess(MS_REST, frames, size) if way['way'] == '合' else 0)   # noqa: E731   几件码要先合成一份底，多出一遍
        by_ear, moves = len(heard['beats']) >= 2, tile_draw.beats_by_move(route, fps)
        if a.look:
            route['beats'] = heard['beats'] if by_ear else moves   # 甩得多的那种最费时间，报时间要把它算进去
            return '\n'.join(x for x in (warn, tile_say.look(np, got, a, start, fps, size, price), tile_say.blind(len(loose), '拍')) if x), 0
        moved = settle(host, parts, heard['beats'], moves, start, len(route['x']) / fps)
        route['beats'] = heard['beats'] if by_ear else moves if any(p['style'] == '卡点翻镜' for p in parts) else []
        need = price(parts)
        if not later and time.monotonic() - began + need > LONGEST:   # 跟头已经用掉的也算在这一次里
            return to_later(ctx, argv, f'这一条在这台电脑上要{tile_say.long_word(need)}（先告诉用户）。')
        out = out or job()
        plan = tile_draw.Plan(route, size, fps, [factor(p) for p in parts], zoom=zoom)
        write(work, out, route, parts, zoom, 'box' if box else 'face' if a.face else '')
        done = True   # 脚本写好了：往后出错也留着这件活，easy.run_script 会说脚本在哪，改了能接着跑
        easy.run_script(host, work, out, timeout=None if later else 3600)
    finally:
        if out and not done:
            drop_job(work, out)
    lines = tile_say.made(got, parts, plan, a, start, fps, by_ear, moved, loose)
    a.source = out['spec']['source']['file']   # 写了完整路径的，也照项目里的位置说
    lines.append('这次的命令，要改一处就照抄它、只动那一个数：' + tile_say.command(a, parts, power, pace, start))
    text, code = easy.finish(host, work, out, '追踪拼贴', lines, extra=[tile_say.back(out['spec']['source']['file'])])
    return text, code


def to_later(ctx, argv, why):
    from .ai_easy import later_hint
    return later_hint(ctx, '追踪拼贴', argv, why)


def write(work, out, route, parts, zoom, who=''):
    draft = Path(out['script']).parent
    shutil.copyfile(Path(__file__).with_name('tile_draw.py'), draft / '_tile_draw.py')
    (draft / '路线.json').write_text(json.dumps(route, ensure_ascii=False), encoding='utf-8')
    rows = ',\n         '.join(repr(factor(p)) for p in parts)
    body = f'''sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _tile_draw as D

PARTS = [{rows}]   # 一段段：从第几秒起（从这一段的开头数）、哪个模板（{'、'.join(tile_draw.STYLES)}）、力度和快慢（1 是平常，2 是加倍）
ZOOM = {zoom:g}      # 人放大多少
UPRIGHT = 0.5   # 人歪头时画面跟着转正多少（0 不转，1 完全转正）
route = json.loads(pathlib.Path(__file__).with_name('路线.json').read_text(encoding='utf-8'))   # 每一帧头在哪、多大、歪几度；beats 是重拍（秒，多重），想换就改它
plan = D.Plan(route, (job.width, job.height), float(job.fps), PARTS, zoom=ZOOM, upright=UPRIGHT)


def fix(f):
    f.set_array(plan.draw(f.i, f.array()))


report = job.each(fix, area='full')
extra = dict(parts=PARTS, trail=plan.trail(), who={who!r})   # trail 是出片真用的镜头，做完以后 post check 拿它对成片：四条边、头的位置'''
    easy.write_script(work, out, '追踪拼贴（' + '、'.join(p['style'] for p in parts) + '）：镜头跟着头走，露出来的边用镜像接上。', body)
