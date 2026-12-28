"""一条命令的后期：防抖、抠像、打码、去水印、降噪。

每条命令都是同一套走法：照命令建一件后期活（声明意图）、写好 做.py 并跑它、再跑软件检查（post check 同一套）、
回话给量出来的数和能照抄的 cut 命令。做.py 留在草稿区里，是一份读得懂、改得了的普通后期脚本：参数想调就改它再跑，
再用 post check 编号。和 post new 一样，软件只照意图查成片，不看这里的代码。

这个文件只被 main.py 的 run 调用，需要 main 里的 Bad、Parser、cmd_new 等，由 run 把 main 模块传进来（host），不自己再 import 一遍。
"""
import json
import math
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import carry, layout, masked, put_layer
from .checker import Unable, block, check as run_check

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
NAMES = {'stabilize': '防抖', 'chromakey': '抠像', 'mosaic': '打码', 'delogo': '去水印', 'denoise': '降噪'}
IMAGES = ('.png', '.jpg', '.jpeg', '.webp', '.bmp')
COLORS = {'黑': '000000', '白': 'ffffff', '灰': '808080', '红': 'e02020', '绿': '20b040', '蓝': '2040e0', '黄': 'f0d020',
          'black': '000000', 'white': 'ffffff', 'gray': '808080', 'red': 'e02020', 'green': '20b040', 'blue': '2040e0', 'yellow': 'f0d020'}
SAMPLES = (0.2, 0.5, 0.8)   # 量画面时看这一段的 20%、50%、80% 处各一帧
MIN_SHAKE = 0.5             # 抖动（像素，按 1280 宽算）低于它，这一段本来就稳，防抖没有意义
LOST = 0.6                  # 跟踪的相似度低于它，这一帧当跟丢了（和 job.track 说明里一样）
BOX_RE = re.compile(r'\s*(\d+)\s*[,，]\s*(\d+)\s*[,，]\s*(\d+)\s*[,，]\s*(\d+)\s*')

HELPS = {
    '防抖': '''post 防抖 素材 [--from 秒] [--to 秒] [--level 1-10] [--edge 放大|黑边] [--name 短名]
画面抖得厉害时稳住（只纠上下左右的平移，不纠转动）。--level 越大越稳（默认 5，相当于把前后半秒内的晃动抹平），--edge 放大（默认）是放大一点盖住边上的黑边，黑边是不放大、出画的地方留黑。
这一段本来就稳时会直接说不用做。不写 --from --to 就整条素材。做完自动跑 post check，回话给抖动前后的像素数。''',
    '抠像': '''post 抠像 素材 [--over 实拍的片段编号或素材 [--at 秒] [--side 左|中|右] [--tall 百分比] [--put 集名]] [--match 开|关] [--color 自动|#00ff00] [--level 1-10] [--soft 0-10] [--spill 开|关] [--from 秒] [--to 秒] [--name 短名]
post 抠像 素材 --bg 颜色或图片或视频 [--match 开|关] [同上的参数]
绿幕、蓝幕抠掉。不写 --bg：出带透明的人物层 后期/<编号>/人物层.mov（ProRes 4444），当一层叠在实拍上面，下面那条轨上的转场、换背景、调色照常。
--over 写要叠在哪段实拍上（时间线上那一段的片段编号，或它用的素材路径，cut show 集名 看）：做完、检查过了，软件自己把人物层放到那段实拍上面一条轨；--at 写从时间线第几秒起（不写就从那段实拍开头），
--side 左 是人站在画面左边，--tall 60 是人的个头占画面高的 60%（软件量过人在哪、多高再算，脚底照原片落在画面下边）；要自己摆就写 --x、--y、--scale，和 cut set 的一样。下面的实拍换镜头、加转场，人都一直在。
好几集都放着它时加 --put 集名，--put 不放 只出人物层。不写 --over 就只出人物层，回话给放进时间线的命令。成片.mp4 是这一层叠在灰底上，只给检查和看抠得干不干净。
写 --bg（#223344、黑、素材/背景.png 或一段视频，视频从它的第 0 秒起垫）：出换好背景的普通 mp4。
背景是图片或视频、或者写了 --over 时，人物的明暗和颜色默认跟着背景（那段实拍）调，像在那个地方拍的（傍晚、夜景会压暗、偏冷）；不要就 --match 关。
头发、衣服边上的绿边（幕布色反光）--spill 默认就去掉。--color 默认自动：在画面里找最大的一块纯色幕布，找不到会说。--level 越大抠得越狠（默认 5），--soft 是边缘柔化（默认 3）。''',
    '打码': '''post 打码 素材 --face [左|右|中间|第几个|全部] [--box x,y,w,h --at 秒] [--from 秒] [--to 秒] [--style 马赛克|模糊] [--size 像素] [--name 短名]
post 打码 素材 --box x,y,w,h [--box ...] [--from 秒] [--to 秒] [--style 马赛克|模糊] [--size 像素] [--follow [--range 像素]] [--name 短名]
给人打码（给这个人打上马赛克、把脸挡住）一律用 --face，不要用 --box：人会走动、转身、走近走远，框跟不住。--box 只给不怎么动的东西（车牌、招牌、角标）。
--box：把框里（左上角和宽高，按视频原尺寸的像素）打上马赛克或模糊。--follow 让码跟着框里的东西走：框要在第一帧上框住那个东西，
--range 是它最多能走多远（默认 48 像素，开大了会慢）。跟丢的帧（相似度低于 0.6）码停在最后一个跟到的位置，那几帧多半没盖住：回话开头会说「没打全」并列出来。
给人打码用 --face：不用框，软件逐帧认脸、码跟着这个人的脸走，码盖整颗头（头发、耳朵、后脑，侧脸时往后脑那边多盖），人走近走远码跟着变大变小，侧脸、被挡一下按前后接上，背过身、走远认不出脸时按头的样子接着跟；人离开画面的那段没有脸可打，就不打。分不清是不是他的脸宁可一起打上。做完自己逐帧查还有没有露脸，露了开头直说。
画面里不止一个人时要说遮谁：用户只说「把脸打码」、没点名遮谁，就 --face 全部，每张脸都遮；只遮一个写 --face 左、--face 右、--face 中间，或者 --face 第几个（从左数），比如 post 打码 素材/街景.mp4 --face 右；不说软件会停下来问。只遮了一个时回话开头会说还有谁没遮，照实告诉用户；开头说有地方没法确认的，先看那几秒的画面再告诉用户。
也可以 --box 框住要打的那个人（大致就行）、--at 写那一秒（按原片的秒）。量框的位置用 look frames 素材 --at 秒 --ruler：出一张带像素刻度的图，按原尺寸读坐标。
软件认脸会漏：告诉用户打码做完了的时候，一定带上回话里那句请他发出去之前自己从头看一遍。
软件检查保证框外一个像素都没变，并出前后对比图。''',
    '去水印': '''post 去水印 素材 --box x,y,w,h [--box ...] [--how 补|糊] [--size 像素] [--from 秒] [--to 秒] [--follow [--range 像素]] [--name 短名]
角标水印用 --how 补（默认，按四周的颜色补上，框不能贴着画面边缘）；原片烧进去的字幕、复杂的水印用 --how 糊（把框里糊到看不清，--size 是糊的半径，默认 8）。
补和糊只能处理小块、背景不复杂的东西；背景复杂、要补得看不出来，用 post 消除（AI 模型补）。回话给框里细节剩下的比例，软件检查保证框外没变。--follow 只能和 --how 糊一起用。''',
    '降噪': '''post 降噪 素材 [--from 秒] [--to 秒] [--level 1-10] [--how 快|细] [--name 短名]
压掉画面噪点（夜景、高感光的颗粒）。--level 越大压得越狠（默认 4），--how 快（默认）几倍实时，细 更干净但很慢。
回话给降噪前后的噪点量，没压下去会直说。''',
}


def kit_module():
    """软件自带的那份工具包，按文件载入（不动 sys.modules 里别人的 postkit）。只用来跟踪和读事实。"""
    import importlib.util
    if 'creator_post_easy_kit' not in sys.modules:
        top = Path(__file__).resolve().parent / 'kit' / 'postkit'
        spec = importlib.util.spec_from_file_location('creator_post_easy_kit', top / '__init__.py', submodule_search_locations=[str(top)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return sys.modules['creator_post_easy_kit']


def numpy_or_say(host):
    try:
        import numpy
        return numpy
    except ImportError:
        raise host.Bad('这台电脑的 Python 没装 numpy，这条命令要用它量画面。装好 numpy 再运行，或者换成 post new 自己写 做.py。')


# ---- 命令行 ----
def parse(host, action, argv, add):
    p = host.Parser(prog=f'post {action}', add_help=False)
    p.add_argument('source')
    p.add_argument('--from', dest='start', default='')
    p.add_argument('--to', dest='end', default='')
    p.add_argument('--name', default='')
    p.add_argument('--redo', default='')   # 重做哪一件（没做满的）
    p.add_argument('--without', default='')   # 前面打过的码、去过的水印哪几件不带（平常自动带着，见 carry.py），要配 --why 写一句原因
    p.add_argument('--why', default='')
    add(p)
    return p.parse_args(argv)


def level_of(host, text, what='--level', low=1, high=10, more='越大越强'):
    try:
        value = int(str(text).strip())
    except ValueError:
        value = None
    if value is None or not low <= value <= high:
        raise host.Bad(f'{what} 写 {low} 到 {high} 的整数（{more}），你写的是「{text}」。比如 {what} {(low + high) // 2}。')
    return value


def boxes_of(host, texts, info, what='--box'):
    if not texts:
        raise host.Bad(f'要写 {what} x,y,w,h：框哪一块（左上角的横纵坐标、宽、高，按视频原尺寸 {info["width"]}x{info["height"]} 的像素）。比如 {what} 100,80,200,120。')
    out = []
    for text in texts:
        m = BOX_RE.fullmatch(text)
        if not m:
            raise host.Bad(f'{what} 「{text}」看不懂：写 x,y,w,h 四个整数，比如 {what} 100,80,200,120。')
        x, y, w, h = map(int, m.groups())
        if w < 2 or h < 2:
            raise host.Bad(f'框「{text}」太小：宽和高至少 2 像素。')
        if x >= info['width'] or y >= info['height'] or x + w > info['width'] or y + h > info['height']:
            raise host.Bad(f'框「{text}」超出了画面（画面是 {info["width"]}x{info["height"]}，框的右下角到了 {x + w},{y + h}）。'
                           f'改成不出画的：比如宽最多 {max(0, info["width"] - x)}、高最多 {max(0, info["height"] - y)}。')
        out.append([x, y, w, h])
    return out


def snap(box, info):
    """和 post new 一样按 2 像素对齐（4:2:0 的颜色两个像素一组），不出画。"""
    x, y, w, h = box
    x0, y0 = x // 2 * 2, y // 2 * 2
    x1, y1 = min(info['width'], -(-(x + w) // 2) * 2), min(info['height'], -(-(y + h) // 2) * 2)
    return [x0, y0, x1 - x0, y1 - y0]


def sample_times(start, dur):
    return [start + dur * k for k in SAMPLES]


# ---- 量画面（只读原片和成片，不写） ----
def ff(host, args, timeout=300, cwd=None):
    m = host.media()
    try:
        # 两帧隔 10 秒以上的 ts，ffmpeg 自己会把后面的往前接，取出来的就不是那一刻的画面：关掉（见 shell/cut/export.cjs 的 GAP）
        done = subprocess.run([m.tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', *map(str, args)], capture_output=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, creationflags=HIDE, cwd=cwd)
    except subprocess.TimeoutExpired:
        raise host.Bad(f'量画面跑了 {timeout} 秒还没完，停掉了。把这一段切短再做。')
    return done.returncode, done.stdout, done.stderr.decode('utf-8', 'replace')


def last_shown(read, at):
    """取某一刻的一帧。画面已经放完、声音还没完的那一截里没有新的帧，放着的是最后一帧：取不到就往前挪，越挪越多，直到取着。"""
    got = read(max(at, 0))
    back = 0.1
    while not got[0] and not got[1] and back < 2 * at + 0.1:   # 最后一次总是退到第 0 秒：整份只有一帧的，画面就在那里
        got, back = read(max(at - back, 0)), back * 2
    return got


def grab(host, path, at, w, h, fmt='rgb24', scale=None, fill=False, crop=None):
    """一帧原始像素：(宽, 高, 字节)。at 从文件开头数。scale=(w, h) 时缩小再取；fill 时先按比例铺满再裁掉多的；
    crop=(左, 上, 右, 下) 时先裁掉每边这几成（时间线上那一段的裁剪）。"""
    vf = f'scale={scale[0]}:{scale[1]}:flags=area,' if scale else ''
    if scale and fill:
        vf = f'scale={scale[0]}:{scale[1]}:flags=area:force_original_aspect_ratio=increase,crop={scale[0]}:{scale[1]},'
    if crop and any(crop):
        l, t, r, b = crop
        vf = f'crop=iw*{1 - l - r:.4f}:ih*{1 - t - b:.4f}:iw*{l:.4f}:ih*{t:.4f},{vf}'
    ow, oh = scale or (w, h)
    code, raw, err = last_shown(lambda t: ff(host, ['-ss', f'{t:.4f}', '-i', path, '-frames:v', '1', '-vf', f'{vf}format={fmt}', '-f', 'rawvideo', '-']), at)
    size = ow * oh * (3 if fmt == 'rgb24' else 1)
    if code or len(raw) != size:
        raise host.Bad(f'量画面时读不出 {Path(path).name} 在 {at:.2f} 秒的一帧：{err.strip()[:160]}')
    return ow, oh, raw


# ---- 建活、跑、查、回话 ----
def project_file(host, work, rel, what):
    return host.inside(work, rel, what)


def start_job(host, work, a, info, source, where, what, name, note, time_mode='不变', sound='不变'):
    """建一件活：回 cmd_new 填好的 out。where 是框的列表或 '全画面'。"""
    start = a.start if a.start != '' else '0'   # 都从文件开头数，post new 自己换成帧的时间
    end = a.end if a.end != '' else f'{info["duration"]:.6f}'
    # --to 是「到第几秒为止」：post new 会收下正好在 --to 那一刻开始的一帧（--to 6 收 145 帧，带进第 6 秒起的下一个镜头），往前让一点。
    # 让多少看 --to 写得多细：写到毫秒（三位小数以上）的是准的，只让出 post new 自己放宽的那半毫秒再多半毫秒（四舍五入），--to 1.005 要留第 1.000 秒那帧；
    # 只写到两位小数的可能是把切点四舍五入了（6.006 写成 6.01），让 6 毫秒，免得带进下一个镜头的第一帧
    step = host.media().fraction(info.get('fps'))
    if a.end != '' and step:
        s, e = host.seconds(start, '--from'), host.seconds(end, '--to')
        fine = len(str(a.end).strip().partition('.')[2]) >= 3
        back = min(0.5 / float(step), 0.001 if fine else 0.006)
        if e - s > back:
            end = f'{e - back:.6f}'
    argv = [Path(source).relative_to(Path(work).resolve()).as_posix(), '--from', start, '--to', end, '--what', what, '--name', name, '--note', note,
            '--time', time_mode, '--sound', sound, *(['--redo', a.redo] if getattr(a, 'redo', '') else [])]
    if where == '全画面':
        argv += ['--where', '全画面']
    else:
        for b in where:
            argv += ['--where', ','.join(map(str, b))]
    out = dict(moving=bool(getattr(a, 'face', False) or getattr(a, 'follow', False)),   # 码跟着东西走的，建的时候还不知道走到哪
               without=carry.bared(host, work, vars(a).get('without') or '', vars(a).get('why') or ''))
    # 选帧用让过几毫秒的 end。定格要知道当时填的 --to，不能拿让过的数猜下一镜头从哪开始。
    if note.split(' ')[0] in ('打码', '去水印', '消除') and step:
        out['requested_end'] = host.seconds(a.end, '--to') if a.end != '' else info['duration']
    host.cmd_new(work, argv, out)
    return out


def note_ask(out, ask):
    path = Path(out['folder']) / '活.json'
    out['spec']['ask'] = {k: v for k, v in ask.items() if v not in (None, '', False, [])}
    path.write_text(json.dumps(out['spec'], ensure_ascii=False, indent=1), encoding='utf-8')


def again(host, out, work):
    """没认出来、没跟住的：告诉成员再做时写明是重做哪一件，不然导出时会一直提醒这一件没做成。"""
    try:
        return work()
    except host.Bad as error:
        raise host.Bad(f'{error}再做的时候在命令里加上 --redo {out["number"]}，软件才知道是重做这一件。') from None


def header(work, out):
    top = Path(work).resolve()
    script, kit = Path(out['script']), Path(out['kit'])
    up, kit_path = len(script.relative_to(top).parts) - 1, kit.relative_to(top).as_posix()
    return f'''import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[{up}] / {kit_path!r}))
import postkit

job = postkit.Job(__file__)
job.scratch.mkdir(parents=True, exist_ok=True)
os.chdir(job.scratch)   # 中间文件按相对名字写在这里：中文路径不进 ffmpeg 滤镜参数
'''


def write_script(work, out, intro, body):
    text = f'# {intro}\n# 想调参数就改这里再运行一次，然后用小工具运行 post check {out["number"]}。\n{header(work, out)}\n{body}\n' \
           f'(job.scratch / "结果.json").write_text(json.dumps(dict(report=report, extra=extra), ensure_ascii=False), encoding="utf-8")\n' \
           'print(report)\n'
    Path(out['script']).write_text(text, encoding='utf-8')


def run_script(host, work, out, timeout=3600):
    """跑 做.py。跑以前先把前面打过的码、去过的水印带过来（carry.py）：到这里该在原片上量的都量完了。"""
    import os
    carry.bring(host, work, out)
    spec = out['spec']
    if not masked._hides(spec) and not out.get('carry_first'):   # 带不上、说不准的，回话第一句说清，照做。点过「用」的遮挡不在画面里，导出前照样停（shell/cut/post-guard.cjs）
        src, rng = spec['source'], spec['range']
        at = max(0., float(rng['first']) - float(src.get('start') or 0))
        picked, _, _ = masked.safe(work, src['file'], at, rng['frames'] * rng['frame_dur'], '核对前景', host.Bad)
        if picked != src['file']:
            raise host.Bad(f'前景遮挡没有带全，请改用 {picked} 后再做。')
    script = Path(out['script'])
    try:
        done = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(script)], cwd=work, capture_output=True, timeout=timeout,
                              stdin=subprocess.DEVNULL, creationflags=HIDE, env=dict(os.environ, PYTHONIOENCODING='utf-8'))
    except subprocess.TimeoutExpired:
        raise host.Bad(f'做.py 跑了 {timeout} 秒还没完，停掉了。把这一段切短再做。')
    if done.returncode:
        tail = (done.stderr.decode('utf-8', 'replace').strip().splitlines() or ['（没有错误输出）'])[-3:]
        raise host.Bad('做的时候出错了：' + ' / '.join(tail)[-400:] + f'。活留在 {layout.HOME}/{out["job"]}/，脚本是 {layout.rel(work, script)}。')
    got = script.with_name('结果.json')
    made = json.loads(got.read_text(encoding='utf-8')) if got.is_file() else {}
    out['switched'] = switched(made.get('report'))
    return made


def switched(report):
    """编到一半编码器自己断了、换了一种做完的：回话里说一句。"""
    old = report.get('switched') if isinstance(report, dict) else None
    new = report.get('encoder') if old else ''
    return f'编到一半 {"、".join(old)} 自己出错断了，软件已经换成{"处理器编码" if new == "libx264" else f" {new} "}从头做了一遍。' if old else ''


def finish(host, work, out, label, lines, extra=(), put=None, made=None):
    """跑软件检查，拼回话：做了什么、量到的数、检查结论、对比图、放进时间线的命令（put 给了就用它）。返回 (文字, 退出码)。
    made 给了（人物层这类）：第一句先点它，成片.mp4 只说是给检查看的。"""
    number, job, spec = out['number'], out['job'], out['spec']
    given = spec.get('carried') or spec   # 自动带着码的，素材换成了遮好的那份：回话里说的还是用户给的那份原片
    rng, src, whence = spec['range'], given['source'], given['range']
    told = [out['carry_said']] if out.get('carry_said') else []
    if bg := spec.get('background'):
        names = '、'.join(bg['masks'])
        kind = '图片' if Path(bg['source']).suffix.lower() in IMAGES else '视频'
        lines = [f'背景{kind} {bg["source"]} 用的是 {bg["file"]}。' + (f'带着遮挡 {names}。' if names else '这段没有查到遮挡。'), *lines]
    warn = told if out.get('carry_first') else []   # 遮住的东西会露出来的，放在回话第一句
    lines, seconds = [*([out['apart']] if out.get('apart') else []), *([] if warn else told), *lines, *([out['switched']] if out.get('switched') else [])], rng['duration']   # 写了 --redo 又不是同一处的，说一声没算重做
    try:
        result = run_check(work, number, out.get('coverage'))
    except (Unable, OSError) as error:
        if out.get('coverage'):
            warn = [*warn, out['coverage']]
        return '\n'.join([*warn, f'{label}已生成，成片还没核过：{made or f"{layout.HOME}/{job}/成片.mp4"}。', *lines, f'软件检查没能跑：{host.scrub(error, work)}']), 2
    head = f'{label}{"做好了" if result["passed"] else "还没做好，下面写着哪里没过"}：{made or f"{layout.HOME}/{job}/成片.mp4"}（原片 {src["file"]} 从 {whence["first"] - (src.get("start") or 0):.2f} 秒起，{rng["frames"]} 帧，{seconds:.2f} 秒）。'         + (f'{layout.HOME}/{job}/成片.mp4 是它叠在灰底上，只给检查和看抠得干不干净，别拿去用。' if made else '')
    kept = [f'{i["name"]}：{i["detail"]}' for i in result['items'] if i['name'] in ('框外没变', '画面没变', '框里改了', '画面改了', '只变了颜色', '声音', '对比图')]
    seen = [i for i in result['items'] if i.get('state')]
    if seen:   # 后期页上也是这几行，回话和它说的是同一份
        kept = [k for k in kept if not k.startswith('声音：')]
        lines += ['做完以后把成片又看了一遍，后期页上写的也是这几行。跟用户说结果就照这几行说，没查的说没查：', *(f'- {i["name"]}：{i["detail"]}' + ''.join(n['text'] for n in i.get('notes') or ()) for i in seen)]
    if result['passed']:
        verdict = f'软件检查（post check {number}）过了：' + '；'.join(kept) + '。'
    else:
        verdict = f'软件检查（post check {number}）没过，{len(result["problems"])} 处要改：\n' + '\n'.join(f'{i}. {p}' for i, p in enumerate(result['problems'], 1))
    lines = [*(f'请用户看一眼成片：{x}' for x in result.get('asks') or []), *lines]
    pics = [f'对比图：{layout.HOME}/{job}/{e["image"]}（用读文件工具打开看）' for e in result['evidence']]
    put = put or (f'放进时间线（把「集名」换成你的）：cut add 集名 {layout.HOME}/{job}/成片.mp4 --track v1 --in 0 --dur {seconds:.2f} --at 秒；'
                  f'要换掉时间线上原来那一段：cut swap 集名 片段 {layout.HOME}/{job}/成片.mp4 --in 0。'
                  '换之前先用 post list 看一下这几秒有没有别的后期。有的话它们不会跟到新文件上，要先拿旧那件的 成片.mp4 当素材，在上面接着做这一处，再换上接着做好的那份。')
    return '\n'.join([*warn, head, *lines, verdict, *pics, *extra, put]), 0 if result['passed'] else 1


def probe_source(host, work, a):
    source = host.inside(work, a.source, '原片')
    m = host.media()
    try:
        info = m.probe(source)
    except m.PostError as error:
        raise host.Bad(str(error))
    if not info['fps']:
        raise host.Bad('读不出原片的帧率。')
    info['fps'] = host.pace(m, source, info)
    return source, info


def span(host, a, info):
    """(起点秒, 长度秒)，从文件开头数：不写 --from --to 就是整条。写错的由 post new 那一步拒绝（说得很清楚）。"""
    start = host.seconds(a.start, '--from') if a.start != '' else 0.0
    end = host.seconds(a.end, '--to') if a.end != '' else info['duration']
    if end <= start:
        raise host.Bad(f'--to（{end}）要晚于 --from（{start}）。写成 --from 2 --to 6 这样的秒数。')
    return start, end - start


def clean(name, default):
    return re.sub(r'[\\/:*?"<>|\s.]+', '', name or default)[:12] or default


# ---- 防抖 ----
def motion(numpy, raw, w, h):
    """相邻两帧之间画面整体平移了多少（相位相关，到小数像素）：raw 是 w×h 的灰度帧一帧接一帧，回 [(dx, dy)]，第 k 项是第 k 帧相对第 k-1 帧。"""
    count = len(raw) // (w * h)
    frames = numpy.frombuffer(raw[:count * w * h], dtype='uint8').reshape(count, h, w)
    return _motions(numpy, frames)


def _motions(numpy, frames):
    previous = None
    out = []
    for gray in frames:
        h, w = gray.shape
        if previous is None:
            win = numpy.outer(numpy.hanning(h), numpy.hanning(w)).astype('float32')
        f = gray.astype('float32')
        spec = numpy.fft.rfft2((f - f.mean()) * win)
        if previous is None:
            previous = spec
            continue
        cross = spec * numpy.conj(previous)
        previous = spec
        corr = numpy.fft.irfft2(cross / (numpy.abs(cross) + 1e-6), s=(h, w))
        y, x = numpy.unravel_index(int(corr.argmax()), corr.shape)

        def vertex(l, c, r):
            den = l - 2 * c + r
            return 0.5 * (l - r) / den if den < 0 else 0.0

        sub_x = vertex(corr[y, (x - 1) % w], corr[y, x], corr[y, (x + 1) % w])
        sub_y = vertex(corr[(y - 1) % h, x], corr[y, x], corr[(y + 1) % h, x])
        dx, dy = x + sub_x, y + sub_y
        out.append((dx - w if dx > w / 2 else dx, dy - h if dy > h / 2 else dy))
    return out


def jitter(moves, fps, width):
    """抖动（像素，折成 1280 宽）、最大偏离平稳路径多少（横、纵像素）。
    路径是每帧位移的累加；平稳路径是它前后各 0.5 秒的平均；抖动是两者之差的均方根。"""
    if len(moves) < 3:
        return 0.0, (0.0, 0.0)
    xs, ys, sx, sy = [0.0], [0.0], 0.0, 0.0
    for dx, dy in moves:
        sx, sy = sx + dx, sy + dy
        xs.append(sx)
        ys.append(sy)
    reach = max(2, int(fps / 2))
    dev = []
    for path in (xs, ys):
        n = len(path)
        if n > 2 * reach + 2:   # 够长：只看前后都有整整半秒可平均的那些帧（两头的窗口被截断，会把平移当成抖动）
            run = [0.0]
            for v in path:
                run.append(run[-1] + v)
            d = [path[i] - (run[i + reach + 1] - run[i - reach]) / (2 * reach + 1) for i in range(reach, n - reach)]
        else:   # 太短：扣掉一条直线（匀速平移不算抖）
            mx, my = (n - 1) / 2, sum(path) / n
            slope = sum((i - mx) * (v - my) for i, v in enumerate(path)) / sum((i - mx) ** 2 for i in range(n))
            d = [v - (my + slope * (i - mx)) for i, v in enumerate(path)]
        dev.append(d)
    n = len(dev[0])
    rms = (sum(a * a + b * b for a, b in zip(*dev)) / n) ** 0.5
    scale = 1280 / width
    return rms * scale, (max(abs(v) for v in dev[0]), max(abs(v) for v in dev[1]))


def detect_shake(host, numpy, path, start, dur, fps, width, height):
    """这一段画面的抖动：回 (抖动像素, 最大偏离, 量了几帧)。缩成 320 宽的灰度图，最多量前 600 帧（防抖前后量的是同样的帧）。"""
    sw = min(320, width) // 2 * 2
    sh = max(2, round(height * sw / width / 2) * 2)
    code, raw, err = ff(host, ['-ss', f'{max(start - 0.0005, 0):.4f}', '-t', f'{dur:.4f}', '-i', str(path), '-an', '-frames:v', '600',
                               '-vf', f'scale={sw}:{sh}:flags=area,format=gray', '-f', 'rawvideo', '-'], timeout=900)
    if code or len(raw) < sw * sh * 4:
        raise host.Bad(f'量抖动时读不出 {Path(path).name} 的画面：{err.strip()[:160]}')
    scale = width / sw
    moves = [(dx * scale, dy * scale) for dx, dy in motion(numpy, raw, sw, sh)]
    shake, worst = jitter(moves, fps, width)
    return shake, worst, len(moves)


def scratch_dir(host, work, name):
    folder = host.own(work, f'{layout.WORK}/{name}')
    folder.mkdir(parents=True, exist_ok=True)
    return folder


WARP = '''import numpy as np


def warp(a, dx, dy, zoom, black):
    """把这一帧里的东西往右挪 dx、往下挪 dy（到小数像素，双线性），再以画面中心放大 zoom 倍。black 时出了画的地方填黑，否则取最边上的像素。"""
    h, w = a.shape[:2]
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    sx, sy = (xs - w / 2) / zoom + w / 2 - dx, (ys - h / 2) / zoom + h / 2 - dy
    x0, y0 = np.clip(np.floor(sx), 0, w - 2).astype(np.intp), np.clip(np.floor(sy), 0, h - 2).astype(np.intp)
    fx, fy = np.clip(sx - x0, 0, 1)[..., None], np.clip(sy - y0, 0, 1)[..., None]
    f = a.astype(np.float32)
    out = (f[y0, x0] * (1 - fx) * (1 - fy) + f[y0, x0 + 1] * fx * (1 - fy) + f[y0 + 1, x0] * (1 - fx) * fy + f[y0 + 1, x0 + 1] * fx * fy)
    if black:
        out[(sx < 0) | (sx > w - 1) | (sy < 0) | (sy > h - 1)] = 0
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)
'''


def exact_moves(host, numpy, out, info):
    """这件活每一帧相对前一帧整体平移了多少（用工具包按帧读这一段，和做.py 读到的帧一模一样），折回原片像素。"""
    job = kit_module().Job(out['folder'])
    step = max(1, -(-info['width'] // 320))
    grays = (f.array()[::step, ::step].mean(axis=2).astype('uint8') for f in job.read(area='full'))
    return [(dx * step, dy * step) for dx, dy in _motions(numpy, grays)]


def plan_shifts(numpy, moves, fps, level, width, height, edge):
    """每一帧要挪多少、放大多少：把累加出来的路径用前后各 level×0.1 秒的平均抹平，每帧挪的就是「平稳路径减实际路径」。"""
    reach = max(2, round(fps * 0.1 * level))
    path = numpy.concatenate([[[0.0, 0.0]], numpy.cumsum(numpy.array(moves, dtype='float64'), axis=0)])
    pad = numpy.pad(path, ((reach, reach), (0, 0)), mode='reflect', reflect_type='odd')
    kernel = numpy.ones(2 * reach + 1) / (2 * reach + 1)
    smooth = numpy.stack([numpy.convolve(pad[:, k], kernel, mode='valid') for k in (0, 1)], axis=1)
    shift = smooth - path
    need = 1 + 2 * max(abs(shift[:, 0]).max() / width, abs(shift[:, 1]).max() / height) + 0.01
    return shift, (round(float(need), 4) if edge == '放大' else 1.0)


def do_stabilize(host, work, argv):
    def add(p):
        p.add_argument('--level', default='5')
        p.add_argument('--edge', default='放大')
    a = parse(host, '防抖', argv, add)
    numpy = numpy_or_say(host)
    level = level_of(host, a.level)
    if a.edge not in ('放大', '黑边'):
        raise host.Bad('--edge 写 放大（放大一点盖住边上的黑边）或 黑边（不放大，出画的地方是黑的）。')
    source, info = probe_source(host, work, a)
    start, dur = span(host, a, info)
    fps = float(host.media().fraction(info['fps']))
    before, worst, frames = detect_shake(host, numpy, source, start, dur, fps, info['width'], info['height'])
    if before < MIN_SHAKE:
        raise host.Bad(f'这一段本来就很稳（抖动只有 {before:.2f} 像素，低于 {MIN_SHAKE} 像素），防抖没有可做的。'
                       '要是觉得还在晃，挑一段更抖的时间（--from --to）。')
    out = start_job(host, work, a, info, source, '全画面', '任意', clean(a.name, '防抖'), f'防抖 强度{level} {a.edge}')
    moves = exact_moves(host, numpy, out, info)
    shift, zoom = plan_shifts(numpy, moves, fps, level, info['width'], info['height'], a.edge)
    rows = [[round(float(x), 3), round(float(y), 3)] for x, y in shift]
    body = f'''{WARP}

LEVEL, ZOOM, BLACK = {level}, {zoom}, {a.edge == '黑边'}   # 越大越稳；放大倍数（盖住边上的黑边）；是否留黑边
# 每一帧要把画面往右、往下挪多少像素：软件量出整体平移，路径抹平以后，平稳路径减实际路径
SHIFTS = json.loads({json.dumps(rows)!r})


def fix(f):
    dx, dy = SHIFTS[min(f.i, len(SHIFTS) - 1)]
    f.set_array(warp(f.array(), dx, dy, ZOOM, BLACK))


report = job.each(fix, area='full')
extra = dict(level=LEVEL, zoom=ZOOM)'''
    write_script(work, out, f'防抖：量整体平移、抹平路径、反向挪回，强度 {level}，边上{a.edge}。', body)
    run_script(host, work, out)
    if out['spec'].get('carried'):   # 带着码的成片上量不准：马赛克块自己在动。照每一帧挪了多少算剩下的抖动
        after = jitter([((x + b[0] - a[0]) * zoom, (y + b[1] - a[1]) * zoom) for (x, y), a, b in zip(moves[:599], shift, shift[1:])], fps, info['width'])[0]
    else:
        after, _, _ = detect_shake(host, numpy, Path(out['folder']) / '成片.mp4', 0, out['spec']['range']['duration'], fps, info['width'], info['height'])
    gain = (1 - after / before) * 100 if before else 0
    lines = [f'软件量到的抖动（画面整体位移偏离平稳路径的均方根，折成 1280 宽）：防抖前 {before:.2f} 像素，防抖后 {after:.2f} 像素，' +
             (f'降了 {gain:.0f}%。' if after < before else '没降下来，这一段可能晃得不是整体平移（比如转动、变焦），调大 --level 或换一段试。'),
             (f'为了盖住边上的黑边，画面放大了 {round((zoom - 1) * 100)}%（按最大的纠正量算的）。' if a.edge == '放大' else '没放大，出画的地方是黑的。'),
             '只纠正整体的上下左右平移，不纠转动和镜头前后的晃。']
    return finish(host, work, out, '防抖', lines)


# ---- 抠像 ----
def hue_of(numpy, rgb):
    """rgb（N,3 的 0-255）的色相（0-360）、饱和度、亮度。"""
    c = rgb.astype('float32') / 255
    mx, mn = c.max(axis=1), c.min(axis=1)
    d = mx - mn + 1e-6
    r, g, b = c[:, 0], c[:, 1], c[:, 2]
    h = numpy.where(mx == r, ((g - b) / d) % 6, numpy.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) * 60
    return h, d / (mx + 1e-6), mx


def key_like(numpy, rgb, hue):
    h, s, v = hue_of(numpy, rgb)
    gap = numpy.abs((h - hue + 180) % 360 - 180)
    return (gap < 25) & (s > 0.35) & (v > 0.15)


def key_distance(numpy, rgb, key, full=False):
    """每个像素离幕布色多远，和 ffmpeg chromakey 同一种量法：只比 U、V，0 到 1。chromakey 把幕布色按全范围系数换成 U、V，
    画面的 U、V 是原片里存的样子（窄范围的原片乘 224/255，全范围的不乘）；rgb 是按原片范围读出来的颜色，照原片范围换回去。"""
    def uv(c, k):
        c = numpy.asarray(c, dtype='float64').reshape(-1, 3)
        return (k * (-0.168736 * c[:, 0] - 0.331264 * c[:, 1] + 0.5 * c[:, 2]), k * (0.5 * c[:, 0] - 0.418688 * c[:, 1] - 0.081312 * c[:, 2]))
    (u, v), (ku, kv) = uv(rgb, 1.0 if full else 224 / 255), uv(key, 1.0)
    return numpy.hypot(u - ku[0], v - kv[0]) / (255 * math.sqrt(2))


def grow(numpy, mask, r=2):
    """把一块（布尔图）往外扩 r 个像素。"""
    out = mask.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            out |= numpy.roll(numpy.roll(mask, dy, 0), dx, 1)
    return out


def find_screen(host, numpy, source, times, info):
    """在几帧里找最大的一块纯色幕布：回 (rgb 十六进制, 色相, 幕布占画面的比例)。找不到回 None。"""
    pixels = []
    for t in times:
        _, _, raw = grab(host, str(source), t, info['width'], info['height'], scale=(96, 54))
        pixels.append(numpy.frombuffer(raw, dtype='uint8').reshape(-1, 3))
    rgb = numpy.concatenate(pixels)
    h, s, v = hue_of(numpy, rgb)
    # 自动只认绿到蓝的幕布（色相 70 到 260）：棕色的桌面、肤色的墙也饱和，但它们不是幕布，当成幕布会把画面抠坏；别的颜色的幕布用 --color 自己写
    ok = (s > 0.35) & (v > 0.15) & (h >= 70) & (h <= 260)
    if not ok.any():
        return None
    bins = (h[ok] // 20).astype(int)
    best = numpy.bincount(bins, minlength=18).argmax()
    near = ok & (numpy.abs((h - (best * 20 + 10) + 180) % 360 - 180) < 25)
    share = near.mean()
    if share < 0.08:
        return None
    mean = rgb[near].mean(axis=0)
    hue = float(numpy.median(h[near]))
    return '%02x%02x%02x' % tuple(int(round(c)) for c in mean), hue, float(share)


def match_gains(host, numpy, bg_path, kind, source, times, W, H, hue, bg_at=0.5, crop=None):
    """人物（原片里不是幕布的地方）往背景那边调：回 ((红, 绿, 蓝) 的倍数, 没调时的原因)。
    明暗调一半，限在 0.7 到 1.25，提亮时不让人物最亮的地方冲到 255；颜色只调很少一点，绿色不往上提（免得绿边回来）。"""
    def luma(c):
        return 0.299 * c[..., 0] + 0.587 * c[..., 1] + 0.114 * c[..., 2]
    try:
        person = []
        for ts in times:
            _, _, raw = grab(host, str(source), ts, W, H, scale=(192, 108))
            px = numpy.frombuffer(raw, dtype='uint8').reshape(-1, 3)
            h, sat, val = hue_of(numpy, px)
            screen = (numpy.abs((h - hue + 180) % 360 - 180) <= 30) & (sat >= 0.12) & (sat * val >= 0.08)
            if (~screen).sum() > 50:
                person.append(px[~screen].astype('float64'))
        # 背景和成片一样先铺满画面再裁，量的就是成片里看到的那块
        size = (192, max(2, round(192 * H / W / 2) * 2))
        _, _, raw = grab(host, str(bg_path), bg_at if kind == 'video' else 0, W, H, scale=size, fill=crop is None, crop=crop)
        back = numpy.frombuffer(raw, dtype='uint8').reshape(-1, 3).astype('float64').mean(axis=0)
    except Exception:   # noqa: BLE001  量不出就不调，抠像照做
        return None, '背景读不出来，人物没调色（抠像照做了）。'
    if not person:
        return None, '原片里几乎全是幕布，量不出人物的颜色，人物没调色。'
    px = numpy.concatenate(person)
    mine = px.mean(axis=0)
    lb, lp = float(luma(back)), float(luma(mine))
    bright = min(1.25, max(0.7, ((lb + 8) / (lp + 8)) ** 0.5))
    if bright > 1:   # 提亮时人物最亮的那一小部分不能冲成死白
        bright = max(1.0, min(bright, 250 / max(1.0, float(numpy.percentile(luma(px), 99)))))
    gains = []
    for i, (b, m) in enumerate(zip(back, mine)):
        tint = (((b + 8) / (lb + 8)) / ((m + 8) / (lp + 8))) ** 0.25
        tint = min(1.0 if i == 1 else 1.12, max(0.88, tint))
        gains.append(bright * tint)
    if max(gains) > 1:   # 每个颜色也一样，提完最亮处不过 255
        top = numpy.percentile(px, 99, axis=0)
        gains = [g if g <= 1 else max(1.0, min(g, 250 / max(1.0, float(t)))) for g, t in zip(gains, top)]
    if max(abs(g - 1) for g in gains) <= 0.03:
        return None, '背景和人物的明暗、颜色差不多，人物没调色。'
    return tuple(float(g) for g in gains), ''


def despill_chain(spill):
    """去溢色：把绿（蓝）压到另外两个颜色的平均和较大那个的正中间（两种偏法各去一遍，取留得多的）。
    只压到平均，米白、浅黄的衣服本来绿就比平均高，会被压成粉的；只压到较大那个，反光重的地方还发绿。"""
    one = f'despill=type={spill}:green={-1 if spill == "green" else 0}:blue={0 if spill == "green" else -1}:expand=0:mix='   # 不写明减哪个颜色，蓝幕也会去减绿
    return f',format=gbrap,split[da][db];[da]{one}0.75[dc];[db]{one}0.25[dd];[dc][dd]blend=all_mode=lighten'


def placing(host, a):
    """--at、--side、--tall、--x、--y、--scale：抠之前先核是能用的，别等抠完才说写错。回 (第几秒或 None, ['x=0.3', …], 站哪边, 个头占几成)。"""
    given = {k: str(getattr(a, k, '') or '').strip() for k in ('at', 'x', 'y', 'scale')}
    side, tall = str(getattr(a, 'side', '') or '').strip(), str(getattr(a, 'tall', '') or '').strip().rstrip('%％')
    if (any(given.values()) or side or tall) and not a.over.strip():
        raise host.Bad('--at、--side、--tall、--x、--y、--scale 是说人物层在实拍上从第几秒起、站在哪、多大，要和 --over 实拍的片段编号 一起写。')
    if side and side not in put_layer.SIDES:
        raise host.Bad(f'--side 写人站在画面哪边：左、中、右。你写的是 {side!r}。')
    if tall:
        try:
            tall = float(tall)
        except ValueError:
            tall = 0.0
        if not 5 <= tall <= 300:
            raise host.Bad('--tall 写人的个头占画面高的百分之几，5 到 300，比如 --tall 60。')
    if (side or tall) and any(given[k] for k in ('x', 'y', 'scale')):
        raise host.Bad('--side、--tall 是软件替你算位置，--x、--y、--scale 是自己写位置，只用一种。')
    out = {}
    for k, v in given.items():
        if not v:
            continue
        try:
            out[k] = float(v.rstrip('s秒') if k == 'at' else v)
        except ValueError:
            raise host.Bad(f'--{k} 写一个数，你写的是 {v!r}。') from None
        low, high, say = {'at': (0, 1e6, '不小于 0 的秒数'), 'scale': (0.01, put_layer.MOST, f'0.01 到 {put_layer.MOST:g} 之间的数'), 'x': (-50, 50, '-50 到 50 之间的数'), 'y': (-50, 50, '-50 到 50 之间的数')}[k]   # 和 cut set 收的范围一样
        if not math.isfinite(out[k]) or not low <= out[k] <= high:
            raise host.Bad(f'--{k} 写{say}，你写的是 {v!r}。')
    return out.get('at'), [f'{k}={out[k]:g}' for k in ('x', 'y', 'scale') if k in out], side, (tall or 0) / 100


def background(host, work, out, rel, duration):
    if Path(rel).suffix.lower() in IMAGES:
        return choose_background(host, work, out, rel, .001)
    m = host.media()
    try:
        length = float(m.probe(work / rel)['duration'])
        if not (0 < length < math.inf):
            raise ValueError
    except (ValueError, TypeError, KeyError, m.PostError):
        raise host.Bad('无法确认背景视频的时长，请换一份背景。') from None
    long = (out['spec'].get('range') or {}).get('duration') or 0   # 起止没落在整帧上时，活里收的帧比写的那几秒多出一截，最后那一帧也要查
    return choose_background(host, work, out, rel, min(max(duration, long), length))


def choose_background(host, work, out, rel, span):
    film, at, names = masked.safe(work, rel, 0, span, '换背景', host.Bad)
    if at:
        raise host.Bad('背景遮挡起点对不上，请从头遮好再试。')
    out['spec']['background'] = dict(source=rel, file=film, seconds=span, masks=names,
                                      sha256=host.digest(work / film))
    carry.save(out)
    return film


def do_chromakey(host, work, argv, ctx=None):
    def add(p):
        p.add_argument('--bg', default='')
        p.add_argument('--over', default='')
        p.add_argument('--put', default='')
        p.add_argument('--at', default='')
        for k in ('x', 'y', 'scale', 'side', 'tall'):
            p.add_argument(f'--{k}', default='')
        p.add_argument('--color', default='自动')
        p.add_argument('--level', default='5')
        p.add_argument('--soft', default='3')
        p.add_argument('--spill', default='开')
        p.add_argument('--match', default='开')
    a = parse(host, '抠像', argv, add)
    numpy = numpy_or_say(host)
    if a.bg.strip() and a.over.strip():
        raise host.Bad('--over 是把抠出来的人当一层叠到那段实拍上面，只在不写 --bg 时用；写了 --bg 出的是换好背景的整段画面。'
                       '要叠层就去掉 --bg，要换背景就去掉 --over。')
    if a.put.strip() not in ('', '不放') and not a.over.strip():
        raise host.Bad('--put 集名 配 --over 用：说人物层叠到哪一集的那段实拍上面。不写 --over 就只出人物层，回话给放进时间线的命令。')
    spot = placing(host, a)
    level, soft = level_of(host, a.level), level_of(host, a.soft, '--soft', 0, 10)
    if a.spill not in ('开', '关'):
        raise host.Bad('--spill 写 开 或 关。')
    if a.match not in ('开', '关'):
        raise host.Bad('--match 写 开 或 关。')
    source, info = probe_source(host, work, a)
    start, dur = span(host, a, info)
    top = Path(work).resolve()
    bg = a.bg.strip()
    hexa = re.fullmatch(r'#?([0-9a-fA-F]{6})', bg)
    if not bg:
        kind, rel, color = 'layer', None, None
    elif hexa or bg in COLORS:
        kind, rel, color = 'color', None, (hexa.group(1) if hexa else COLORS[bg])
    else:
        path = host.inside(work, bg, '背景')
        kind, rel, color = ('image' if path.suffix.lower() in IMAGES else 'video'), path.relative_to(top).as_posix(), None
    times = sample_times(start, dur)
    if a.color.strip() in ('自动', 'auto'):
        found = find_screen(host, numpy, source, times, info)
        if not found:
            raise host.Bad('在画面里没找到一大块纯色幕布（占画面不到 8%，或颜色不够纯）。要是有幕布，用 --color #00ff00 直接写它的颜色；没有幕布，这条命令抠不了。')
        key, hue, share = found
        how = f'自动找到幕布色 #{key}，占画面 {share * 100:.0f}%'
    else:
        m = re.fullmatch(r'#?([0-9a-fA-F]{6})', a.color.strip())
        if not m:
            raise host.Bad('--color 写 自动，或 #00ff00 这样的十六进制颜色。')
        key = m.group(1).lower()
        rgb = numpy.array([[int(key[i:i + 2], 16) for i in (0, 2, 4)]], dtype='uint8')
        hue, share = float(hue_of(numpy, rgb)[0][0]), None
        how = f'用你写的幕布色 #{key}'
    r, g, b = (int(key[i:i + 2], 16) for i in (0, 2, 4))
    spill = 'green' if g >= b and g >= r else 'blue' if b >= g and b >= r else None
    similarity, blend = 0.06 + 0.03 * level, soft * 0.015
    # chromakey 只比颜色（U、V）不比亮度：黑、白、灰、米色都在 U、V 的正中间。幕布色离正中间不远（偏淡的绿）时，抠的范围一大就把这些衣服一起抠透
    full = info.get('range') == 'full'
    room = key_distance(numpy, numpy.array([[128, 128, 128]]), (r, g, b), full)[0] - 0.015   # 黑白灰离幕布色多远（留一点余量）：抠的范围连柔边都不能到那里
    if room < 0.03:
        raise host.Bad(f'幕布色 #{key} 几乎是灰的（黑白灰的衣服和它分不开），这条命令抠不了。用 --color 写准幕布那块最艳的颜色，或者换一段幕布更艳的素材。')
    capped = similarity + blend > room
    if capped:
        blend = min(blend, room / 3)
        similarity = max(0.01, room - blend)
    out = start_job(host, work, a, info, source, '全画面', '任意', clean(a.name, '抠像'), f'抠像 幕布#{key} ' + (f'背景{bg}' if bg else '透明人物层'))
    W, H = info['width'], info['height']
    despill = despill_chain(spill) if (a.spill == '开' and spill) else ''
    if kind == 'layer':
        tone = ''
        under = put_layer.under(work, a.over.strip(), a.put.strip(), spot[0], dur) if a.over.strip() and a.match == '开' else []
        graded = put_layer.shots(under)   # 取色照的是哪几份底片（连文件的样子一起记）：放的时候核没被换过
        if under:   # 叠到实拍上：人物的明暗、颜色往底下的实拍调一半，像在那儿拍的；底下换了镜头就几段按时长平均
            got = [(match_gains(host, numpy, path, 'image' if path.suffix.lower() in IMAGES else 'video', source, times, W, H, hue, at, crop), secs) for path, at, secs, crop in under]
            tone = next((x[0][1] for x in got if x[0][1]), '')
            red, green, blue = (sum((g[0] or (1.0, 1.0, 1.0))[i] * secs for g, secs in got) / sum(secs for _, secs in got) for i in range(3))
            gains = (red, min(1.0, max(green, (red + blue) / 2)), blue)   # 绿比红、蓝都低就是发粉
            if max(abs(g - 1) for g in gains) > 0.03:
                despill += ',format=gbrap,colorchannelmixer=rr={:.3f}:gg={:.3f}:bb={:.3f}'.format(*gains)
                tone = '人物的明暗、颜色按底下那段实拍调了（红 ×{:.2f}、绿 ×{:.2f}、蓝 ×{:.2f}）；不要就加 --match 关。'.format(*gains)
        return chroma_layer(host, work, a, out, info, numpy, how, key, hue, similarity, blend, despill, ctx, spot, tone, graded, dur)
    if kind in ('image', 'video'):
        rel = background(host, top, out, rel, dur)
    match, match_line = '', ''
    if kind != 'color' and a.match == '开':   # 人物的明暗、颜色往背景那边调一半（傍晚、夜景压暗偏冷），像在那儿拍的
        gains, match_line = match_gains(host, numpy, work / rel, kind, source, times, W, H, hue)
        if gains:
            match = ',format=gbrap,colorchannelmixer=rr={:.3f}:gg={:.3f}:bb={:.3f}'.format(*gains)
            match_line = ('人物的明暗、颜色按背景调了（红 ×{:.2f}、绿 ×{:.2f}、蓝 ×{:.2f}），像在那个地方拍的；不要就加 --match 关。'.format(*gains))
    if kind == 'color':
        bgchain = f"color=c=0x{color}:s={W}x{H}:r={{fps}}:d={{dur}},setsar=1,settb=AVTB[bgv]"
        inputs = '[]'
    else:
        fit = f'scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1'
        pre = 'loop=loop=-1:size=1,' if kind == 'image' else ''
        post = '' if kind == 'image' else ',tpad=stop_mode=clone:stop_duration={dur}'
        bgchain = f"[1:v]{pre}{fit},fps={{fps}}{post},trim=duration={{dur}},setpts=PTS-STARTPTS,settb=AVTB[bgv]"
        if kind == 'image':
            # 先合到不透明底上，避免透明区隐藏的 RGB 变成背景。
            bgchain = (f'color=c=0x202020:s={W}x{H}:r={{fps}}:d={{dur}}[mat];'
                       f'[1:v]format=rgba,{fit}[plate];[mat][plate]overlay=format=auto,settb=AVTB[bgv]')
        inputs = f'[job.project / {rel!r}]'
    body = f'''FPS, DUR = f'{{job.fps.numerator}}/{{job.fps.denominator}}', float(job.duration)
KEY, SIMILARITY, BLEND = '{key}', {similarity:.3f}, {blend:.3f}   # 幕布色；越大抠得越狠；边缘柔化
BARE = getattr(job, 'raw', job) is not job   # 前面打过码的：人的形状照没遮的那份抠，画面用带着码的，码的边上不留幕布色的方块
person = f'chromakey=color=0x{{KEY}}:similarity={{SIMILARITY}}:blend={{BLEND}}'
person = f'[raw]{{person}},format=yuva444p,alphaextract[shape];[seg]null{despill}{match}[colour];[colour][shape]alphamerge[fg]' if BARE else f'[seg]{{person}}{despill}{match}[fg]'
graph = ('{bgchain};'.format(fps=FPS, dur=DUR)
         + f'{{person}};[bgv][fg]overlay=shortest=1:format=auto,format=yuv420p[v]')
report = job.filter(complex=graph, inputs={inputs})
extra = dict(key=KEY, similarity=SIMILARITY, blend=BLEND)'''
    write_script(work, out, f'抠像：{how}，抠掉后换上 {bg}。', body)
    run_script(host, work, out)
    before, after, lost, left = [], [], [], []
    rel_t = [dur * k for k in SAMPLES]
    for ts, tr in zip(times, rel_t):
        _, _, s_raw = grab(host, str(source), ts, W, H, scale=(192, 108))
        _, _, o_raw = grab(host, str(Path(out['folder']) / '成片.mp4'), tr, W, H, scale=(192, 108))
        src_px, out_px = numpy.frombuffer(s_raw, dtype='uint8').reshape(-1, 3), numpy.frombuffer(o_raw, dtype='uint8').reshape(-1, 3)
        h, sat, val = hue_of(numpy, src_px)
        screen = (numpy.abs((h - hue + 180) % 360 - 180) <= 30) & (sat >= 0.12) & (sat * val >= 0.08)   # 幕布那一族颜色（含阴影、暗处；手写的淡幕布色也认），差不多是黑的不算（深色衣服沾一点绿）
        before.append(screen.mean())
        after.append(key_like(numpy, out_px, hue).mean())
        # 按 chromakey 自己的算法算每个像素抠完还剩多少（不看成片：背景和衣服颜色相近时成片看不出抠透了）
        opaque = numpy.clip((key_distance(numpy, src_px, (r, g, b), full) - similarity) / blend, 0, 1) if blend > 1e-4 else (key_distance(numpy, src_px, (r, g, b), full) > similarity) * 1.0
        person = ~screen
        far_s, far_b = ~grow(numpy, screen.reshape(108, 192)).reshape(-1), ~grow(numpy, person.reshape(108, 192)).reshape(-1)   # 两边交界那一圈是柔边，不算
        if (person & far_s).sum() > 50:
            lost.append(float((opaque[person & far_s] < 0.5).mean()))
        if (screen & far_b).sum() > 50:
            left.append(float((opaque[screen & far_b] > 0.5).mean()))
    lines = [f'幕布色：{how}。抽了第 20%、50%、80% 处三帧量：原片里幕布色的像素占 {sum(before) / 3 * 100:.1f}%，成片里还剩 {sum(after) / 3 * 100:.2f}%'
             + ('（残留很少）。' if sum(after) / 3 < 0.01 else '，还有残留：调大 --level，或打开 --spill。' if not capped else '，还有残留：这块幕布的颜色不够艳（离黑白灰近），再抠狠会把黑白灰的衣服一起抠掉，用 --color 写准幕布色再试。')]
    if match_line:
        lines.append(match_line)
    if capped:
        lines.append(f'按这块幕布的颜色，抠的范围收到了 {similarity:.2f}（--level {a.level} 本来是 {0.06 + 0.03 * level:.2f}），再大黑、白、灰的衣服会跟着抠透。')
    if lost and max(lost) > 0.15:
        lines.append(f'人物也被抠掉了：原片里不是幕布颜色的地方，最多有 {max(lost) * 100:.0f}% 被抠透（衣服、头发的颜色和幕布太近）。调小 --level，或用 --color 写准幕布色再做一次。')
    if left and max(left) > 0.03:
        lines.append(f'幕布里暗一些的地方（阴影、褶子）最多有 {max(left) * 100:.0f}% 没抠掉，还有残留：'
                     + ('调大 --level 再做一次。' if not capped else '这块幕布颜色不够艳，再抠狠会连黑白灰的衣服一起抠掉，补光拍得更匀或换一段幕布更艳的素材。'))
    return finish(host, work, out, '抠像', lines)


LAYER = '人物层.mov'


def layer_facts(host, path):
    """带透明那一层的编码、像素格式、帧数（数包，不解码）。读不出回空 dict。"""
    try:
        done = subprocess.run([host.media().tool('ffprobe'), '-v', 'error', '-count_packets', '-select_streams', 'v:0', '-show_entries',
                               'stream=codec_name,pix_fmt,nb_read_packets', '-of', 'json', str(path)], capture_output=True, timeout=300,
                              stdin=subprocess.DEVNULL, creationflags=HIDE)
        got = (json.loads(done.stdout or b'{}').get('streams') or [{}])[0]
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}
    return got


def person_box(host, numpy, path, dur):
    """人在这一层里占哪一块（0 到 1 的左、上、右、下）：匀着取十几帧（带上量透明那三帧），不透明的地方合起来；零星几个点不算。量不出回 None。"""
    w, h = 192, 108
    seen = numpy.zeros((h, w), dtype='int32')
    for k in sorted({(i + 0.5) / 12 for i in range(12)} | set(SAMPLES)):
        code, raw, _ = ff(host, ['-ss', f'{dur * k:.4f}', '-i', str(path), '-frames:v', '1', '-vf', f'scale={w}:{h}:flags=area,format=rgba', '-f', 'rawvideo', '-'])
        if code or len(raw) != w * h * 4:
            continue
        seen += (numpy.frombuffer(raw, dtype='uint8').reshape(h, w, 4)[:, :, 3] > 128).astype('int32')
    cols, rows = numpy.flatnonzero((seen > 0).sum(axis=0) >= 2), numpy.flatnonzero((seen > 0).sum(axis=1) >= 2)
    if not len(cols) or not len(rows):
        return None
    return float(cols[0] / w), float(rows[0] / h), float((cols[-1] + 1) / w), float((rows[-1] + 1) / h)


def chroma_layer(host, work, a, out, info, numpy, how, key, hue, similarity, blend, despill, ctx, spot=(None, (), '', 0), tone='', graded=(), secs=0.0):
    """抠像不写 --bg：出带透明的人物层（job.layer：ProRes 4444 加一份叠在灰底上的 成片.mp4 给检查），量透明和残留；
    检查过了、写了 --over，就交给 cut 放到那段实拍上面一条轨（put_layer，走插件交接 post_cut_layer）。"""
    body = f'''KEY, SIMILARITY, BLEND = '{key}', {similarity:.3f}, {blend:.3f}   # 幕布色；越大抠得越狠；边缘柔化
if not hasattr(job, 'layer'):
    raise SystemExit('这个项目的后期工具包是改过的旧版，没有 job.layer（出带透明的一层）。用 post reset 换回软件自带的再做。')
BARE = getattr(job, 'raw', job) is not job   # 前面打过码的：人的形状照没遮的那份抠，画面用带着码的，码的边上不留幕布色的方块
person = f'chromakey=color=0x{{KEY}}:similarity={{SIMILARITY}}:blend={{BLEND}}'
graph = f'[raw]{{person}},format=yuva444p,alphaextract[shape];[seg]null{despill}[colour];[colour][shape]alphamerge[v]' if BARE else f'[seg]{{person}}{despill}[v]'
report = job.layer(complex=graph, name={LAYER!r})   # {LAYER} 带透明（ProRes 4444）；成片.mp4 是它叠在灰底上，给检查看
extra = dict(key=KEY, similarity=SIMILARITY, blend=BLEND, layer=report.get('layer'))'''
    write_script(work, out, f'抠像：{how}，抠掉后出带透明的人物层 {LAYER}。', body)
    rng = out['spec']['range']
    run_script(host, work, out, timeout=max(3600, int(rng['frames']) // 5 + 600))   # 处理器编 ProRes 4444 慢：按每秒至少 5 帧给时间
    job = out['job']
    rel = f'{layout.HOME}/{job}/{LAYER}'
    path = Path(out['folder']) / LAYER
    made = put_layer.stamp(path)   # 下面量的、检查的是这一份；放进时间线前后都核它没被换过
    facts = layer_facts(host, path)
    frames, fps = int(rng['frames']), float(host.media().fraction(info['fps']))
    clear, solid, left = [], [], []
    for tr in [rng['duration'] * k for k in SAMPLES]:
        code, raw, err = ff(host, ['-ss', f'{max(tr, 0):.4f}', '-i', str(path), '-frames:v', '1', '-vf', 'scale=192:108:flags=area,format=rgba', '-f', 'rawvideo', '-'])
        if code or len(raw) != 192 * 108 * 4:
            raise host.Bad(f'量人物层时读不出 {rel} 在 {tr:.2f} 秒的一帧：{err.strip()[:160]}')
        px = numpy.frombuffer(raw, dtype='uint8').reshape(-1, 4)
        alpha = px[:, 3]
        opaque = alpha > 200
        clear.append(float((alpha < 16).mean()))
        solid.append(float(opaque.mean()))
        left.append(float(key_like(numpy, px[opaque, :3], hue).mean()) if opaque.any() else 0.0)
    c, o, r = (sum(x) / len(x) for x in (clear, solid, left))
    count = int(facts.get('nb_read_packets') or 0)
    lines = [f'幕布色：{how}。人物层：{rel}（{facts.get("codec_name") or "读不出编码"}、{facts.get("pix_fmt") or "读不出像素格式"}，带透明，{count} 帧，'
             f'这一段 {frames} 帧）。抽第 20%、50%、80% 处三帧量：透明的（幕布抠掉的）占 {c * 100:.1f}%，不透明的（人）占 {o * 100:.1f}%，'
             f'不透明的像素里还带幕布色的占 {r * 100:.2f}%' + ('（残留很少）。' if r < 0.01 else '，还有残留：调大 --level，或打开 --spill。')]
    trouble = []
    if count != frames:
        trouble.append(f'人物层有 {count} 帧，这一段是 {frames} 帧，对不上')
    if not str(facts.get('pix_fmt') or '').startswith('yuva'):
        trouble.append(f'人物层的像素格式是 {facts.get("pix_fmt") or "读不出"}，不带透明')
    if o < 0.005:
        trouble.append('人物层几乎全透明：幕布色可能找错了，或者 --level 太大，把人也抠掉了')
    if c < 0.05:
        trouble.append('人物层几乎没有透明的地方：幕布没抠掉，看看 --color 对不对、--level 调大')
    if tone:
        lines.append(tone)
    at, sets, side, tall = spot
    stand = None
    box = person_box(host, numpy, path, rng['duration'])
    if box:
        lines.append(f'人在这一层里：左右从 {box[0] * 100:.0f}% 到 {box[2] * 100:.0f}%，上下从 {box[1] * 100:.0f}% 到 {box[3] * 100:.0f}%，个头占这一层高的 {(box[3] - box[1]) * 100:.0f}%（走动都算在内）。')
        if side or tall:
            stand = lambda board: put_layer.arrange(board or (info['width'], info['height']), (info['width'], info['height']), box, side, tall)   # noqa: E731
            sets = stand(put_layer.canvas(work, a.over.strip(), a.put.strip()))
            if tall and abs(float(sets[2].partition('=')[2]) - put_layer.MOST) < 1e-6:
                lines.append(f'人在原片里太小，最多放大 {put_layer.MOST:g} 倍，到不了画面高的 {tall * 100:.0f}%。')
            lines.append('照' + '、'.join(([f'站{side}边' if side != '中' else '站中间'] if side else []) + ([f'个头占画面高 {tall * 100:.0f}%'] if tall else []))
                         + f' 算好了位置：{" ".join(sets)}；要微调用 cut set 集名 片段编号 改这几个数。')
    lines += [f'人物层没做好：{t}。' for t in trouble]
    manual = put_layer.manual(rel, a.over.strip() or '实拍的片段编号', at, sets)
    notes = [('人物层带着原片这一段的声音，叠上去会和下面实拍的声音一起响；不要就 cut set 集名 片段 volume=0。' if info.get('audio') or info.get('audio_streams') else '')
             + '剪辑页预览和导出都认它的透明；头一次打开剪辑页时软件要花几秒准备预览。']
    text, code = finish(host, work, out, '抠像', lines, extra=notes, put=manual, made=rel)
    if trouble and code == 0:
        code = 1
    if not a.over.strip() or a.put.strip() == '不放':
        return text, code
    if code:
        return '没放进时间线：人物层没做好或软件检查没过，先照下面改好再做。\n' + text, code
    if r >= 0.01:   # 效果是这条命令自己量的，不够就不自己放
        return ('没放进时间线：人身上还带幕布色（下面量的数），调大 --level 或打开 --spill 再做一次，过了软件会自己放；'
                '用户就要这一版，照下面的命令手动放。\n' + text), 1
    if (side or tall) and not box:
        return ('没放进时间线：量不出人在这一层的哪儿，站哪边、个头多高算不出来。看一眼 ' + rel + '（人是不是只露了一下），要放就照下面的命令手动放、自己写 x、y、scale。\n' + text), 1
    want = a.put.strip()
    put = put_layer.place(work, put_layer.hand_of(ctx), rel, frames, fps, a.over.strip(), want=want, at=at, sets=stand or sets,
                          later=bool((ctx or {}).get('later')), made=made, graded=graded, secs=secs)
    if put.get('sets') and list(put['sets']) != list(sets):   # 软件检查的这会儿画幅被改过：位置照放的那一刻重算过，回话里的数跟着换
        text = text.replace(' '.join(sets), ' '.join(put['sets']))
    body = text.split('\n')
    if put.get('ok') or put.get('nohand') or put.get('changed') or put.get('again'):   # 放好了、已经改了时间线、或者原样照抄会放错的，都不再给那条手动命令
        body = [x for x in body if not x.startswith('放进时间线（')]
    return '\n'.join([put_layer.first_line(put), *body]), (0 if put.get('ok') and not put.get('changed') and not put.get('again') else 1)


# ---- 打码、去水印 ----
EFFECTS = '''import numpy as np


def pixelate(sub, size):
    """马赛克：每 size×size 的小块换成它的平均色（格子从框的左上角起算，码跟着框走时格子也跟着走）。"""
    for y in range(0, sub.shape[0], size):
        for x in range(0, sub.shape[1], size):
            block = sub[y:y + size, x:x + size]
            block[...] = np.round(block.reshape(-1, 3).mean(axis=0)).astype(np.uint8)


def _line(a, r, axis):
    n = a.shape[axis]
    pad = [(0, 0)] * a.ndim
    pad[axis] = (r + 1, r)
    c = np.cumsum(np.pad(a, pad, mode='edge'), axis=axis, dtype=np.float64)
    hi = np.take(c, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
    lo = np.take(c, np.arange(0, n), axis=axis)
    return (hi - lo) / (2 * r + 1)


def blur(sub, r):
    """模糊：半径 r 的方框模糊做三遍（很接近高斯）。"""
    out = sub.astype(np.float64)
    for _ in range(3):
        out = _line(_line(out, r, 0), r, 1)
    sub[...] = np.clip(out + 0.5, 0, 255).astype(np.uint8)
'''


def track_boxes(host, work, out, boxes, rng, info):
    """每个框在每一帧上的位置：回 (每个框一串 [x, y, w, h]（每帧一项）, 跟丢的帧号列表, 跟踪花的秒数)。
    参考区域取框中间的一块（最大 120 像素）：框边上多半是背景，会让跟踪被背景带跑。相似度低于 LOST 的帧，码停在最后一个跟到的位置。"""
    kit = kit_module()
    job = kit.Job(out['folder'])
    W, H = info['width'], info['height']
    rects, lost, started = [], set(), time.time()
    refs = []
    for x, y, w, h in boxes:
        rw, rh = min(120, max(8, int(w * 0.6))), min(120, max(8, int(h * 0.6)))
        rw, rh = min(rw, w), min(rh, h)
        refs.append([x + (w - rw) // 2, y + (h - rh) // 2, rw, rh])
    paths = job.track_many(refs, rng) if len(refs) > 1 else [job.track(ref, at=0, search=rng) for ref in refs]
    for (x, y, w, h), moves in zip(boxes, paths):
        good, per = (0.0, 0.0), []
        for k, mv in enumerate(moves):
            if mv['score'] >= LOST or k == 0:
                good = (mv['dx'], mv['dy'])
            else:
                lost.add(k)
            nx = min(max(0, round(x + good[0])), W - w)
            ny = min(max(0, round(y + good[1])), H - h)
            per.append([nx, ny, w, h])
        rects.append(per)
    return rects, sorted(lost), time.time() - started


def frames_text(lost, fps):
    if not lost:
        return ''
    runs, start = [], lost[0]
    for i, k in enumerate(lost):
        if i + 1 == len(lost) or lost[i + 1] != k + 1:
            runs.append((start, k))
            if i + 1 < len(lost):
                start = lost[i + 1]
    show = '、'.join(f'{x}' if x == y else f'{x} 到 {y}' for x, y in runs[:12]) + (f' 等 {len(runs)} 段' if len(runs) > 12 else '')
    return f'第 {show} 帧（约 {lost[0] / fps:.2f} 秒起）'


def seconds_text(frames, start, fps, most=0, join=0.5):
    """帧号换成原片的秒：「0.50–2.00、7.10 秒」。隔不到 join 秒的并成一段。most：超过这么多段就只说从几秒到几秒、断断续续几段（全的另列）。"""
    runs = []
    for k in sorted(frames):
        if runs and k - runs[-1][1] <= max(1, fps * join):
            runs[-1][1] = k
        else:
            runs.append([k, k])
    if most and len(runs) > most:
        return f'{start + runs[0][0] / fps:.2f}–{start + (runs[-1][1] + 1) / fps:.2f} 秒断断续续 {len(runs)} 段'
    return '、'.join(f'{start + a / fps:.2f}' if a == b else f'{start + a / fps:.2f}–{start + (b + 1) / fps:.2f}' for a, b in runs) + ' 秒'


def detail(numpy, raw, w, h):
    """一块画面（灰度字节）里的细节量：相邻像素差的平均。糊掉、补平了就会降下来。"""
    a = numpy.frombuffer(raw, dtype='uint8').reshape(h, w).astype('float32')
    return float((numpy.abs(numpy.diff(a, axis=0)).mean() + numpy.abs(numpy.diff(a, axis=1)).mean()) / 2)


def measure_detail(host, numpy, source, folder_out, times, rel_t, rects, info):
    """框里的细节量：(原片, 成片)，抽 SAMPLES 那三帧，每一帧在 rects 里对应的那个框（码跟着走时框在动）里取灰度。"""
    before, after = [], []
    for ts, tr, (x, y, w, h) in zip(times, rel_t, rects):
        for path, at, into in ((str(source), ts, before), (str(Path(folder_out) / '成片.mp4'), tr, after)):
            code, raw, err = last_shown(lambda t: ff(host, ['-ss', f'{t:.4f}', '-i', path, '-frames:v', '1', '-vf', f'crop={w}:{h}:{x}:{y},format=gray', '-f', 'rawvideo', '-']), at)
            if code or len(raw) != w * h:
                raise host.Bad(f'量框里的细节时读不出一帧：{err.strip()[:160]}')
            into.append(detail(numpy, raw, w, h))
    return sum(before) / len(before), sum(after) / len(after)


def nearest(per, k):
    """这一串框里离第 k 帧最近的、有框的那一帧的框（--face 时人不在画面里的帧没有框）。"""
    return min(((abs(i - k), r) for i, r in enumerate(per) if r), key=lambda x: x[0])[1]


def face_rects(host, work, out, a, boxes, info, start, fps, size, method):
    """--face：逐帧认脸，接上同一个人，回 ([几串每帧码框], [几串每帧块大小], 回话几行, 开头要说的话, 要查的脸 {帧号: [脸]}, 没遮的别人的脸 {帧号: [脸]})。"""
    from . import faces
    kit = kit_module()
    job = kit.Job(out['folder'])
    started = time.time()
    try:
        det = faces.Detector(work)
    except ImportError as error:   # faces.libs 说缺的是哪一个
        raise host.Bad(f'{error} opencv 和 numpy 发布包自带的 Python 里都有；换回软件自带的 Python 再运行。')
    if det.det is None and (det.haar is None or det.haar.empty()):
        raise host.Bad('人脸模型没下载成，这台电脑上也没有 OpenCV 自带的正脸模型，认不了脸。' + (det.note or '') + '连上网再做一次。')
    found, wholes, looks = [], [], {}
    for f in job.read(area='full'):
        rgb = f.array()
        found.append(det.faces(rgb))
        whole, each = faces.look(rgb, found[-1])
        wholes.append(whole)
        looks.update(each)
    scene = faces.Scene(wholes, looks, fps)
    n = len(found)
    hint = boxes[0] if boxes else None
    lines_all = faces.tracks_by_shot(found, scene)
    if not lines_all:
        raise host.Bad(f'整段 {n} 帧都没认出人脸（用的{det.kind}）。脸太小、太暗或者一直背对镜头时认不出：'
                       '用 --box 框住要打的那块、加 --follow 让码跟着走。')
    when = lambda i: f'{start + i / fps:.2f}'
    left_right = lambda i: sorted(found[i], key=lambda f: faces._center(f)[0])
    in_box = lambda i: [f for f in found[i] if hint[0] <= faces._center(f)[0] <= hint[0] + hint[2] and hint[1] <= faces._center(f)[1] <= hint[1] + hint[3]]
    most = max(range(n), key=lambda i: len(found[i]))   # 同时认到的脸最多的那一帧
    k0 = None
    if a.at and a.who != 'all':
        k0 = int((host.seconds(a.at, '--at') - start) * fps + 1e-3)   # 那一刻正在显示的那一帧，和 look frames 看到的是同一张
        if not 0 <= k0 < n:
            raise host.Bad(f'--at {a.at} 不在这一段里（{start:.2f} 秒起 {n / fps:.2f} 秒）。--at 按原片的秒写。')
    everyone = a.who == 'all'
    if hint:   # 框住的那个人
        if k0 is None:   # 只给了框：从头找第一帧框里认到脸的
            k0 = next((i for i in range(n) if in_box(i)), None)
            if k0 is None:
                raise host.Bad('--box 框里整段都没认出脸。框大一点，或者加 --at 写你框他时看的那一秒（按原片的秒）。')
        inside = in_box(k0)
        if not inside:
            raise host.Bad(f'第 {k0} 帧（{when(k0)} 秒）--box 框里没认出脸。框大一点，或者 --at 换一个他脸看得清的时刻。')
        if len(inside) > 1:
            raise host.Bad(f'第 {when(k0)} 秒 --box 框里有 {len(inside)} 张脸，不知道要遮谁，还没做。框小一点只框住一个人；都要遮就写 --face 全部。')
    elif not a.who:   # 没说遮谁：不止一个人就停下来问；只闪了一下的也一起遮，不会漏掉谁
        many = sum(len(x) > 1 for x in found)
        if many >= max(3, fps / 2):
            raise host.Bad(f'这一段画面里不止一个人（第 {when(most)} 秒认到 {len(found[most])} 张脸），不知道要遮谁，还没做。'
                           '用户没点名遮谁（只说「把脸打码」）就写 --face 全部，每张脸都遮；只遮一个写 --face 左、--face 右，或者 --face 第几个（从左数）。'
                           f'看清是谁用 look frames 素材 --at {when(most)}。')
        everyone = True
    elif a.who != 'all':   # 说了左右、第几个：要在一帧里看得到几个人才分得出来，分不出来就问，不拿别人顶
        if k0 is None:
            group = faces.crowd(lines_all, fps)
            k0 = group[0] if group else most
            lr = group[1] if group else left_right(most)
        else:
            lr = left_right(k0)
        if len(lr) < 2 and not (lr and a.who in ('biggest', 1)):
            raise host.Bad(f'{"第 " + when(k0) + " 秒" if a.at else "整段"}画面里没有同时认到两张脸，分不出你说的是哪一个，还没做。画面里只有一个人就只写 --face；'
                           '有别的人而软件没认出来的，用 --box 框住要遮的那个人、--at 写那一秒。')
        if a.who == 'center' and len(lr) % 2 == 0:
            raise host.Bad(f'第 {when(k0)} 秒画面里认到 {len(lr)} 张脸，没有正中间的那一个，不知道要遮谁，还没做。写 --face 左、--face 右，或者 --face 第几个（从左数）。')
        f = faces.by_side(lr, a.who, info['width'])
        if f is None:
            raise host.Bad(f'第 {when(k0)} 秒画面里只认出 {len(lr)} 张脸，没有从左数第 {a.who} 个。')
        if a.at:   # 那一帧可能刚好漏认了一张：前后半秒里人更多的时候，那样说的还得是这个人
            s, e = scene.shot(k0)
            w = max(3, round(fps / 2))
            mine = next(t for t in lines_all if any(f is g for g in t.values()))
            for i in range(max(s, k0 - w), min(e, k0 + w + 1)):
                if len(found[i]) > len(lr) and not any(faces.by_side(left_right(i), a.who, info['width']) is g for g in mine.values()):
                    raise host.Bad(f'第 {when(k0)} 秒认到 {len(lr)} 张脸，前后半秒里有 {len(found[i])} 张，说不准你指的是哪一个，还没做。'
                                   '用 --box 框住要遮的那个人、--at 写那一秒；都要遮就写 --face 全部。')
        if not a.at and len(found[most]) > len(lr):   # 有一刻人更多：那一刻说的左右要还是这个人才算数
            mine = next(t for t in lines_all if any(f is g for g in t.values()))
            if not any(faces.by_side(left_right(most), a.who, info['width']) is g for g in mine.values()):
                raise host.Bad(f'第 {when(most)} 秒画面里有 {len(found[most])} 张脸，第 {when(k0)} 秒只有 {len(lr)} 张，两处按你说的挑出来不是同一个人，还没做。'
                               '加 --at 写你说左右时看的那一秒（按原片的秒）；都要遮就写 --face 全部。')
        hint = f[:4]
    taken, extra, maybe, lo, hi = lines_all, [], [], 0, n - 1
    if not everyone:
        him = faces.main_track(lines_all, k0, hint)
        if him is None:
            raise host.Bad(f'第 {k0} 帧（{when(k0)} 秒）没认出脸。--at 换一个他脸看得清的时刻（按原片的秒）。')
        shot = scene.shot(k0)
        him = next(one for _, _, one in faces.people(lines_all, scene) if one.get(k0) is him[k0])   # 他断开的几段接回来
        rest = [t for t in lines_all if shot[0] <= min(t) < shot[1] and not any(t[k] is him.get(k) for k in t)]
        maybe = [t for t in rest if not any(k in him for k in range(min(t), max(t) + 1))]   # 和他不同时在的那几段分不清是不是他，一起遮
        taken = [him, *maybe]
        lo, hi = faces.sure_span(him, rest, k0, scene)
        extra = [{k: f for k, f in t.items() if not lo <= k <= hi} for t in lines_all if not any(t is g for g in maybe) and not any(f is him.get(k) for k, f in t.items())]   # 换了镜头、两人交叉以后分不清谁是谁：那些地方认到的脸都遮
        extra = [t for t in extra if t]
    persons = faces.people([*taken, *extra], scene)   # 一个人在一个镜头里一串码：不跨镜头插补，也不和别人接在一起
    series = [[one.get(i) for i in range(n)] for _, _, one in persons]
    rects, sizes, total = [], [], dict(认到=0, 插出=0, 停着=0, 跟着头=0)
    for (s, e, _), one in zip(persons, series):
        r, counts = faces.cover_boxes(one[s:e], fps, info['width'], info['height'])
        rects.append(r)
        for k in counts:
            total[k] += counts[k]
    want = set().union(*({s + k for k in faces.follow_wanted(one[s:e], r, fps)} for (s, e, _), one, r in zip(persons, series, rects)))
    small = {}
    if want:   # 开头结尾认不出脸（背过身、走远）的帧：再读一遍这几帧（缩小的灰度图），按头的样子接着跟
        cv2, _ = faces.libs()   # 认脸那一步已经载过
        last, long_side = max(want), max(info['width'], info['height'])
        kk = min(1.0, faces.SIDE / long_side, (600 / len(want)) ** 0.5 * faces.SIDE / long_side)   # 按长边缩；要存的帧多时再缩，存下的小图总共不超过约 600 张 960 宽的量
        for i, f in enumerate(job.read(area='full')):
            if i > last:
                break
            if i in want:
                g = cv2.cvtColor(f.array()[..., :3], cv2.COLOR_RGB2GRAY)
                small[i] = cv2.resize(g, (max(1, round(g.shape[1] * kk)), max(1, round(g.shape[0] * kk))), interpolation=cv2.INTER_AREA) if kk < 1 else g
    for x, ((s, e, _), one) in enumerate(zip(persons, series)):
        r, got, held = faces.follow_heads(one[s:e], rects[x], {i - s: g for i, g in small.items() if s <= i < e}, fps, info['width'], info['height'])
        rects[x] = [None] * s + r + [None] * (n - e)
        total['跟着头'] += got
        total['停着'] += held
    small.clear()
    for r in rects:
        sizes.append([(size or max(6, min(60, round(min(b[2], b[3]) / (5 if method == '马赛克' else 4))))) if b else 0 for b in r])
    first = min(i for one in series for i, f in enumerate(one) if f)
    empty = [i for i in range(n) if not any(r[i] for r in rects)]
    must = {}
    for one in series:
        for i, f in enumerate(one):
            if f:
                must.setdefault(i, []).append(f)
    mine = {id(f) for fs in must.values() for f in fs}
    bare = lambda i, f: id(f) not in mine and not any(faces.inside(f, r[i]) for r in rects)   # 真露着：没挑中，也没被别的码顺带盖住
    other = {i: here for i, fs in enumerate(found) if (here := [f for f in fs if bare(i, f)])}
    head = [f'注意：人脸模型没下载成，用的是{det.kind}。'] if det.det is None else []
    full = []   # 开头放不下的时间，全的列在后面

    def times_of(ks, what, join=0.5):
        text = seconds_text(ks, start, fps, 4, join)
        if '断断续续' in text:
            full.append(f'{what}：原片 {seconds_text(ks, start, fps, 0, join)}。')
        return text
    short = max(3, round(fps / 4))
    blink = sorted(k for _, _, one in persons if len(one) < short for k in one)
    late = {id(f) for t in [*maybe, *extra] for f in t.values()}
    side = lambda f: (lambda x: '左边' if x < 1 / 3 else '右边' if x > 2 / 3 else '中间')(faces._center(f)[0] / info['width'])

    def place(one):   # 这个人在画面哪边
        x, y = side(one[min(one)]), side(one[max(one)])
        return f'画面{x}的' if x == y else f'从画面{x}走到{y}的'
    empty_shot, less = faces.fewer(lines_all, scene)
    blind, lost, who_lost = set(empty_shot), {}, []
    for (s, e, one), got in zip(persons, series):
        if len(one) >= short:
            own = not any(id(f) in late for f in one.values())   # 别人在分不清谁是谁以前本来就没遮，那段不算
            gone = {k for x, y in faces.blind_spans(got[s:e], fps, info['width'], info['height']) for k in range(s + x, s + y + 1) if own or not lo <= k <= hi}
            blind |= gone
            if gone:
                who_lost.append((place(one) + '人' if everyone and len(persons) > 1 else '要遮的人', gone))
    if not everyone and who_lost:
        who_lost = [('要遮的人', set().union(*(g for _, g in who_lost)))]
    for name, gone in who_lost:
        lost.setdefault(times_of(gone, name + '没认到脸的时间', 0), []).append(name)
    if empty_shot:
        lost[times_of(empty_shot, '整个镜头没认到脸的时间', 0)] = ['整个镜头里的人']
    lost = [f'{"、".join(dict.fromkeys(p))}，原片 {t}' for t, p in lost.items()]
    if len(lost) > 4:
        full.append('没认到脸的人：' + '；'.join(lost) + '。')
    less -= blind | (set() if everyone else set(range(*scene.shot(k0))))
    if less:
        head.insert(0, f'注意：有的镜头认到的脸比别的镜头少（原片 {times_of(less, "认到的脸比别的镜头少的时间", 0)}）。少的那个人可能不在这个镜头里，也可能侧着脸正露着。'
                       '先看成片这几处（look frames 成片 --at 秒，成片从 0 秒算起）再告诉用户，没看过不能说都遮好了。')
    if blind or blink:   # 说不准盖没盖住的地方：开头就说，看过才能说遮好了
        head.insert(0, '注意：有的地方没法确认盖住了。' + (f'没认到脸的：{"；".join(lost[:4])}{f"；一共 {len(lost)} 处，后面列全了" if len(lost) > 4 else ""}。可能转过身、走开了，也可能正露着。' if blind else '')
                    + (f'原片 {times_of(blink, "有脸一闪而过的时间")}有脸一闪而过，认到的那一下遮了，前后没认到。' if blink else '')
                    + '先看成片这几处（look frames 成片 --at 秒，成片从 0 秒算起），看过再告诉用户；没看过就照实说这几处没确认，不能说都遮好了。')
    unsure = {k for t in [*maybe, *extra] for k in t} | ({k for k in him if not lo <= k <= hi} if not everyone else set())
    if unsure:
        head.insert(0, f'注意：原片 {times_of(unsure, "分不清谁是谁的时间")}换了镜头、两个人挨得太近，或者他没认到脸的时候认到了别的脸，分不清谁是谁，这几处认到的脸都遮了。只想遮一个人，就按镜头用 --from --to 分开做。')
    if other:   # 只遮了一个：开头就说谁没遮，免得回用户时说成都遮好了
        who = {}
        for _, _, one in faces.people([{k: f for k, f in t.items() if bare(k, f)} for t in lines_all], scene):
            who.setdefault(times_of(one, place(one) + '露着的时间'), []).append(place(one))
        said = [f'{"、".join(dict.fromkeys(p))}，原片 {t}' for t, p in who.items()]
        if len(said) > 4:
            full.append('露着的人：' + '；'.join(said) + '。')
        head.insert(0, f'注意：只遮了一个人，画面里还有别人的脸露着：{"；".join(said[:4])}{f"；一共 {len(said)} 处，后面列全了" if len(said) > 4 else ""}（这是认到的时候，没认到的时候也可能露着）。'
                       '回用户时说清遮了谁、谁没遮，不能说都遮好了；用户要都遮，就对原片用 --face 全部 再做一次。')
    said = {'left': '左边', 'right': '右边', 'center': '中间', 'biggest': '脸最大'}.get(a.who, f'从左数第 {a.who} 个')
    lines = [f'整段里同时最多认到 {len(found[most])} 张脸。画面里的人要是比这多，就是有人没认出来、没遮，自己看一眼再说。',
             f'认脸用的{det.kind}。' + (det.note or ''),
             f'逐帧认脸 {time.time() - started:.1f} 秒，共 {n} 帧：要打的脸认到 {total["认到"]} 次；认不出、按前后插出位置的 {total["插出"]} 次；'
             f'开头结尾或人走开以后、码按最近的位置停着的 {total["停着"]} 次；脸认不出（背过身、走远）、按头的样子接着跟上的 {total["跟着头"]} 次。第一次认到是第 {first} 帧（{when(first)} 秒）；'
             + (f'认到的每一张脸都打了（共 {len(series)} 串码）。' if everyone else f'挑的是{"你说的" + said + "那个人" if a.who else "你框的那个人"}。')
             + (f'别的脸没打（{len(other)} 帧里有）。' if other else ''),
             (f'没打码的帧：{frames_text(empty, fps)}，共 {len(empty)} 帧：这几帧前后一秒都没认到脸，按头的样子也没跟上。' if empty else '每一帧都放了码（盖没盖住看下面逐帧查的结果）。'),
             f'码盖整颗头（比脸宽 {faces.GROW[0]} 倍、高 {faces.GROW[1]} 倍，往上盖到头顶，侧脸时往后脑那边多盖），{"块" if method == "马赛克" else "模糊半径"}跟着脸的大小走'
             f'（{min(v for one in sizes for v in one if v)} 到 {max(v for one in sizes for v in one)} 像素）。'
             + ('' if everyone else '要打的不是这个人，用 --face 左、--face 右，或者 --box 框住他、--at 写那一秒（按原片的秒），再做一次。'), *dict.fromkeys(full)]
    return rects, sizes, lines, head, must, other


def showing_after(out, must, n):
    """--face 做完以后逐帧查：原片认到的、该盖住的每一张脸，成片那块还看得清的帧号。成片帧数和原片对不上也算没查成。回 (露脸帧号, 比不出来的帧号, 问题或 '')。"""
    from . import faces
    cv2, _ = faces.libs()   # 认脸那一步已经载过
    job = kit_module().Job(out['folder'])
    job = getattr(job, 'raw', job)   # 和没遮过的比：素材上已经带着别的码时，那几块和素材一样，会当成还看得清
    cap = cv2.VideoCapture(str(Path(out['folder']) / '成片.mp4'))
    def outs():
        while True:
            ok, img = cap.read()
            if not ok:
                return
            yield cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    srcs = (cv2.cvtColor(f.array()[..., :3], cv2.COLOR_RGB2GRAY) for f in job.read(area='full'))
    try:
        unsure = []
        bad, count = faces.still_showing(srcs, outs(), must, unsure=unsure)
    finally:
        cap.release()
    return bad, unsure, ('' if count == n else '成片画面大小和原片对不上，没法逐帧查露脸' if count < 0 else f'成片读出来 {count} 帧，原片这一段 {n} 帧，对不上，没法逐帧查露脸')


def do_cover(host, work, argv, action):
    """打码和去水印共用：框里换成码（马赛克、模糊）或用 delogo 补。"""
    mosaic = action == '打码'

    def add(p):
        p.add_argument('--box', action='append', default=[])
        p.add_argument('--follow', action='store_true')
        p.add_argument('--face', nargs='?', const='', default=None)
        p.add_argument('--at', default='')
        p.add_argument('--range', default='48')
        p.add_argument('--size', default='')
        p.add_argument('--style' if mosaic else '--how', default='马赛克' if mosaic else '补')
    a = parse(host, action, argv, add)
    numpy = numpy_or_say(host)
    style = a.style if mosaic else a.how
    allowed = ('马赛克', '模糊') if mosaic else ('补', '糊')
    if style not in allowed:
        raise host.Bad(f'{"--style" if mosaic else "--how"} 写 {" 或 ".join(allowed)}，你写的是「{style}」。')
    method = 'delogo' if style == '补' else '模糊' if style in ('糊', '模糊') else '马赛克'
    from . import faces
    a.who, a.face = faces.who_of(a.face), a.face is not None
    if a.who is False:
        raise host.Bad('--face 后面写 左、右、中间、最大，或者第几个（从左数，比如 --face 2）；每个人都打写 全部；画面里只有一个人时不用写。')
    if a.who and a.box:
        raise host.Bad('--face 左、右 和 --box 二选一：用左右（或全部）说是谁，或者用 --box 框住他。')
    source, info = probe_source(host, work, a)
    start, dur = span(host, a, info)
    if a.face and not mosaic:
        raise host.Bad('--face 是给人脸打码用的，只在 post 打码 里有。')
    if a.face and a.follow:
        raise host.Bad('--face 自己会认脸、跟着脸走，不用再写 --follow。')
    if a.at and not a.face:
        raise host.Bad('--at 只和 --face 一起用：写你用 --box 框住那个人时看的那一秒。')
    if a.face and len(a.box) > 1:
        raise host.Bad('--face 一次只打一个人：--box 只写一个，框住那个人（大致就行），配 --at 写那一秒。画面里每个人都要打就写 --face 全部。')
    boxes = boxes_of(host, a.box, info) if a.box or not a.face else []
    fps = float(host.media().fraction(info['fps']))
    if a.follow and method == 'delogo':
        raise host.Bad('--how 补 是按四周补上固定的一块，没法跟着走。要跟着动的东西用 --how 糊。')
    if method == 'delogo':
        bad = [b for b in boxes if b[0] < 1 or b[1] < 1 or b[0] + b[2] > info['width'] - 1 or b[1] + b[3] > info['height'] - 1]
        if bad:
            raise host.Bad(f'--how 补 要框离画面边缘至少 1 像素（补的时候要看四周）：框 {",".join(map(str, bad[0]))} 贴着边了。'
                           '把框往里缩一点，或者改用 --how 糊。')
    rng = level_of(host, a.range, '--range', 4, 400, '最多能走多远，像素') if a.follow else 0
    size = level_of(host, a.size, '--size', 2, 200, '块或半径的像素数') if a.size else (8 if method == '模糊' and not a.face else None)
    each = [size or block(b) for b in boxes] if method == '马赛克' and not a.face else [size] * len(boxes)   # 每个框用多大：没写的按自己的大小算，不跟着旁边的小框变细
    if mosaic and method == '模糊' and not a.size and not a.face:   # 固定糊 8 像素，1080p 的车牌、电话糊完还读得出：跟着框的大小走，框贴着字、4K 里的大字也糊没
        each = [max(8, min(200, round(min(b[2], b[3]) / 3))) for b in boxes]
    light = bool(a.size) and mosaic and not a.face and any(k * (4 if method == '模糊' else 5) < min(b[2], b[3]) for k, b in zip(each, boxes))   # 用户自己写的力度照用，太轻的回话里说一句
    where = [snap(b, info) for b in boxes] if not a.face else [[0, 0, info['width'], info['height']]]
    label = '打码' if mosaic else '去水印'
    what = '去掉' if method == 'delogo' else '任意'
    out = start_job(host, work, a, info, source, where, what, clean(a.name, label), f'{label} {method}')
    top = Path(work).resolve()
    lost, took, track_text, sizes, face_text, face_head, face_must, bare = [], 0.0, '', None, [], [], None, {}
    if a.face or a.follow:   # 要遮的是谁、在哪：认脸、跟踪时就停了的，后来再做，软件靠它认出是不是同一处（main.py 的 meant）
        at = host.seconds(a.at, '--at') if a.at else None
        note_ask(out, dict(face=a.face, who=a.who or '', boxes=boxes, at=at, after=round(max(0.0, at - out['first']), 3) if at is not None else 0))
    if a.face:
        rects, sizes, face_text, face_head, face_must, bare = again(host, out, lambda: face_rects(host, work, out, a, boxes, info, out['first'], fps, size, method))
        boxes = [next(r for one in rects for r in one if r)]
        allr = [r for one in rects for r in one if r]
        x0, y0 = min(r[0] for r in allr), min(r[1] for r in allr)
        x1, y1 = max(r[0] + r[2] for r in allr), max(r[1] + r[3] for r in allr)
        tight = snap([x0, y0, x1 - x0, y1 - y0], info)
        spec_path = Path(out['folder']) / '活.json'
        spec = json.loads(spec_path.read_text(encoding='utf-8'))
        spec['intent']['boxes'] = [tight]
        spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding='utf-8')
        out['spec'] = spec
        host.still_redo(top, out, rects)
        call = 'pixelate(sub, size)' if method == '马赛克' else 'blur(sub, size)'
        body = f'''{EFFECTS}

RECTS = json.loads({json.dumps(rects)!r})   # 几串码框，每串每一帧的位置 [x, y, w, h]，跟着认到的脸走；null 是这一帧不打（人不在画面里）
SIZES = json.loads({json.dumps(sizes)!r})   # 和 RECTS 一一对应：每一帧{'马赛克块的边长' if method == '马赛克' else '模糊半径'}（像素），跟着脸的大小走


def fix(f):
    a = f.array()
    for rects, sizes in zip(RECTS, SIZES):
        r = rects[f.i]
        if not r:
            continue
        x, y, w, h = r
        size = sizes[f.i]
        sub = a[y - f.y0:y - f.y0 + h, x - f.x0:x - f.x0 + w]
        {{call}}


report = job.each(fix)
extra = dict(style={method!r}, face=True)'''.replace('{call}', call)
    elif method == 'delogo':
        chain = ','.join(f'delogo=x={b[0]}:y={b[1]}:w={b[2]}:h={b[3]}' for b in boxes)
        body = f'''report = job.filter(vf={chain!r})   # 按四周的颜色把框里补上
extra = dict(how='补', boxes={boxes})'''
    else:
        if a.follow:
            rects, lost, took = again(host, out, lambda: track_boxes(host, work, out, boxes, rng, info))
            allr = [r for per in rects for r in per]
            x0, y0 = min(r[0] for r in allr), min(r[1] for r in allr)
            x1, y1 = max(r[0] + r[2] for r in allr), max(r[1] + r[3] for r in allr)
            tight = snap([x0, y0, x1 - x0, y1 - y0], info)
            spec_path = Path(out['folder']) / '活.json'
            spec = json.loads(spec_path.read_text(encoding='utf-8'))
            spec['intent']['boxes'] = [tight]
            spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding='utf-8')
            out['spec'] = spec
            host.still_redo(top, out, rects)
            where = [tight]
            track_text = f'跟踪了 {len(boxes)} 个框，{took:.1f} 秒；码走过的范围收成一个框 {tight}（软件检查按它查框外）。'
        else:
            rects = [[b] * int(out['spec']['range']['frames']) for b in boxes]
        call = 'pixelate(sub, size)' if method == '马赛克' else 'blur(sub, size)'
        body = f'''{EFFECTS}

SIZES = {each}   # 每个框的{'马赛克块的边长' if method == '马赛克' else '模糊半径'}（像素），和 RECTS 一一对应
RECTS = json.loads({json.dumps(rects)!r})   # 每个框每一帧的位置 [x, y, w, h]；跟丢的帧停在最后一个跟到的位置


def fix(f):
    a = f.array()
    for rects, size in zip(RECTS, SIZES):
        x, y, w, h = rects[f.i]
        sub = a[y - f.y0:y - f.y0 + h, x - f.x0:x - f.x0 + w]
        {call}


report = job.each(fix)
extra = dict(style={method!r}, size=SIZES, lost={lost})'''
    write_script(work, out, f'{label}：{method}，{len(boxes)} 个框' + ('，码跟着走' if a.follow else '') + '。', body)
    run_script(host, work, out)
    times = sample_times(out['first'], out['spec']['range']['duration'])
    rel_t = [out['spec']['range']['duration'] * k for k in SAMPLES]
    frames = int(out['spec']['range']['frames'])
    at = [min(frames - 1, int(t * fps)) for t in rel_t]
    shown = [nearest(rects[0], k) for k in at] if method != 'delogo' else [boxes[0]] * 3
    d0, d1 = measure_detail(host, numpy, source, out['folder'], times, rel_t, shown, info)
    lines = []
    if a.face:
        lines += face_text
    elif method == '模糊' or method == '马赛克':
        lines.append(f'{label}用的是{method}（{"块" if method == "马赛克" else "半径"} {"、".join(map(str, dict.fromkeys(each)))} 像素），共 {len(boxes)} 个框。')
    else:
        lines.append(f'用 delogo 补了 {len(boxes)} 个框（按四周颜色补，不是 AI 消除；背景复杂时会留痕迹）。')
    ratio = d1 / d0 if d0 else 0
    lines.append(f'软件量到的框里细节（相邻像素差，抽 3 帧取平均，第一个框{"在这三帧上的位置" if a.follow or a.face else " " + ",".join(map(str, boxes[0]))}）：原片 {d0:.2f}，成片 {d1:.2f}，剩 {ratio * 100:.0f}%'
                 + (f'。{"马赛克块" if method == "马赛克" else "模糊半径"} {size} 像素对{"这个框" if len(boxes) == 1 else "大一点的框"}偏小，字可能还读得出。先看成片，没看过不能说遮好了；遮得不够就去掉 --size 重做，软件会按框的大小自动调。' if light
                    else '（看不清了）。' if ratio < 0.5 else '（还剩不少，字或脸可能还认得出：调大 --size 或 --level）。'))
    if track_text:
        lines.append(track_text)
    if a.follow:
        lines.append(f'跟丢的帧：' + (f'{frames_text(lost, fps)}，共 {len(lost)} 帧，这几帧码停在最后一个跟到的位置，要不要换位置你看对比图再定。' if lost
                                      else '没有，每一帧都跟到了（相似度都不低于 0.6）。'))
    if face_must is not None:
        showing, unsure, broken = showing_after(out, face_must, frames)
        checked = ('没查成。' if broken else f'成片还看得清的有 {len(showing)} 帧：{frames_text(showing, fps)}。' if showing
                   else '认出来的脸都盖住了（脸那块的细纹理和原片对不上了）。' if not unsure else '没发现露着的。')
        if unsure and not broken:
            checked += f'有 {len(unsure)} 帧脸太小或者太糊，比不出盖没盖住：{frames_text(unsure, fps)}。'
        out['coverage'] = f'露脸检查没查成：{broken}' if broken else checked if showing else (
            f'有 {len(unsure)} 帧脸太小或太糊，无法判断是否遮住，请人工查看原片 {seconds_text(unsure, out["first"], fps)}。' if unsure else '')
        text, code = finish(host, work, out, label, lines + [
            f'做完逐帧查过露脸：原片认到该盖住的脸的 {len(face_must)} 帧里，' + checked + '认不出脸的帧（侧过去太多、背过身）和没认出来的人，软件查不了，看对比图。'])
        text = text.replace(chr(10) + '整段里同时最多认到', '软件认脸有时会漏，而且查不出来，视频发出去之前请自己从头看一遍。整段里同时最多认到', 1)   # 提醒和认到几个人跟「做好了」放在同一行，每次都带，不会被略过
        if len(unsure) >= max(3, round(0.3 * fps)):
            face_head.append(f'注意：原片 {seconds_text(unsure, out["first"], fps)}有脸太小或者太糊，软件比不出盖没盖住，看过成片再说遮好了。')
        if broken:
            return chr(10).join([f'没查成：{broken}。这一版先别用，再做一次。', *face_head]) + chr(10) + text.replace(f'{label}做好了', f'{label}做完了', 1), 1
        if face_head:
            text = text.replace(f'{label}做好了', f'{label}做完了，' + ('只遮了一个人' if bare else '有地方要看一眼'), 1)
            text = chr(10).join(face_head) + chr(10) + text
        if showing:
            text = text.replace(f'{label}做好了', f'{label}做完了', 1)
            text = f'没打全：有 {len(showing)} 帧脸还看得清（原片 {seconds_text(showing, out["first"], fps)}），这一版不能用。码调大（--size）或者用 --box 框住他、--at 写那一秒再做一次。' + chr(10) + text
            code = 1
        return text, code
    if a.follow:
        out['coverage'] = f'跟丢了 {len(lost)} 帧（{frames_text(lost, fps)}），可能没盖住。' if lost else ''
    text, code = finish(host, work, out, label, lines)
    return not_all_covered(text, code, lost if a.follow else [], fps, mosaic)


def not_all_covered(text, code, lost, fps, mosaic):
    """跟丢的帧码停在原地，东西多半已经走开了：不能说做好了。有跟丢的帧时回话开头说没打全、列出哪几帧，退出码 1。"""
    if not lost:
        return text, code
    text = text.replace('做好了：', '做完了：', 1)
    return (f'没打全：跟丢了 {len(lost)} 帧（{frames_text(lost, fps)}），这几帧码停在最后一个跟到的位置，东西多半已经走开、没盖住。'
            + ('给人打码改用 --face（逐帧认脸跟着走）；' if mosaic else '') + '东西不怎么动的话把框画大一点、--range 开大再做一次。' + chr(10) + text), 1


# ---- 降噪 ----
def sigma(numpy, raw, w, h):
    a = numpy.frombuffer(raw, dtype='uint8').reshape(h, w).astype('float32')
    c = (a[:-2, :-2] - 2 * a[:-2, 1:-1] + a[:-2, 2:] - 2 * a[1:-1, :-2] + 4 * a[1:-1, 1:-1] - 2 * a[1:-1, 2:] + a[2:, :-2] - 2 * a[2:, 1:-1] + a[2:, 2:])
    return float(numpy.sqrt(numpy.pi / 2) * numpy.abs(c).sum() / (6 * (w - 2) * (h - 2)))


def do_denoise(host, work, argv):
    def add(p):
        p.add_argument('--level', default='4')
        p.add_argument('--how', default='快')
    a = parse(host, '降噪', argv, add)
    numpy = numpy_or_say(host)
    level = level_of(host, a.level)
    if a.how not in ('快', '细'):
        raise host.Bad('--how 写 快（hqdn3d，几倍实时）或 细（nlmeans，更干净但很慢）。')
    source, info = probe_source(host, work, a)
    start, dur = span(host, a, info)
    W, H = info['width'], info['height']
    if a.how == '细' and W * H * dur * float(host.media().fraction(info['fps'])) > 8e8:
        raise host.Bad('--how 细 用的 nlmeans 很慢，这一段太长或画面太大（超过 8 亿像素）。先用 --how 快，或者切短一段再做。')
    times = sample_times(start, dur)
    seen = []
    for t in times:
        _, _, raw = grab(host, str(source), t, W, H, fmt='gray')
        seen.append(sigma(numpy, raw, W, H))
    before = sum(seen) / len(seen)
    if before < 0.8:
        raise host.Bad(f'这一段本来就很干净（噪点只有 {before:.2f} 级，低于 0.8），降噪只会把细节抹掉。要是觉得有噪点，挑一段暗的、颗粒重的（--from --to）。')
    out = start_job(host, work, a, info, source, '全画面', '颜色', clean(a.name, '降噪'), f'降噪 强度{level} {a.how}')
    if a.how == '快':
        vf = f'hqdn3d={level * 1.2:.1f}:{level * 0.9:.1f}:{level * 1.8:.1f}:{level * 1.35:.1f}'
    else:
        vf = f'nlmeans=s={level * 0.8:.1f}:p=5:r=9'
    body = f'''once = dict(still=True) if 'still' in job.filter.__code__.co_varnames else dict()   # 画面停住的那几秒，一直放降好噪的那一帧
report = job.filter(vf={vf!r}, **once)   # {'hqdn3d：时间上和空间上一起平滑，参数依次是亮度空间、色度空间、亮度时间、色度时间' if a.how == '快' else 'nlmeans：找相似的小块平均，慢但细'}
extra = dict(level={level}, how={a.how!r})'''
    write_script(work, out, f'降噪：{a.how}，强度 {level}。', body)
    run_script(host, work, out, timeout=7200)
    rel_t = [out['spec']['range']['duration'] * k for k in SAMPLES]
    got = []
    for t in rel_t:
        _, _, raw = grab(host, str(Path(out['folder']) / '成片.mp4'), t, W, H, fmt='gray')
        got.append(sigma(numpy, raw, W, H))
    after = sum(got) / len(got)
    drop = (1 - after / before) * 100
    lines = [f'软件量到的噪点（亮度的噪声标准差，抽 3 帧取平均）：降噪前 {before:.2f} 级，降噪后 {after:.2f} 级，' +
             (f'降了 {drop:.0f}%。' if drop >= 10 else f'只降了 {drop:.0f}%，几乎没压下去：调大 --level 再做一次。')]
    return finish(host, work, out, '降噪', lines)


# ---- 入口 ----
def run(action, work, argv, host, ctx=None):
    """main.run 转来：action 是中文或英文命令名，返回 (回话, 退出码)。"""
    action = NAMES.get(action, action)
    if argv[:1] in (['help'], ['-h'], ['--help']) or not argv:
        return HELPS[action], 0
    work = Path(work).resolve()
    if action == '防抖':
        return do_stabilize(host, work, argv)
    if action == '抠像':
        return do_chromakey(host, work, argv, ctx)
    if action in ('打码', '去水印'):
        from . import tile_cover
        said = tile_cover.say_tiled(host, work, argv) if action == '打码' else ''   # 拿拼好的画面来打码：镜子里的脸盖不全，第一句就说
        try:
            text, code = do_cover(host, work, argv, action)
        except host.Bad as error:
            raise host.Bad(said + str(error))
        return said + ('\n' if said else '') + text, code
    return do_denoise(host, work, argv)
