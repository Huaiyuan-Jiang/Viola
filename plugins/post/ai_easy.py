"""要 AI 模型的两条一句话后期：post 智能抠像（不用绿幕把人抠出来换背景）、post 消除（把框里的水印、路人、多余的东西补掉）。
模型由软件自己准备（ai_models.py），逐帧的做法在 ai_frames.py；建活、跑、查、回话照 easy.py 的路子。"""
import json
import re
import shutil
from pathlib import Path

from . import ai_models, easy, layout

NAMES = {'智能抠像': 'matte', '抠人': 'matte', 'matte': 'matte', '消除': 'erase', '消除笔': 'erase', 'erase': 'erase', 'inpaint': 'erase'}
FRONT_CPU = dict(matte=240, erase=120)   # 前台最多做这么多帧（按处理器的速度，两分钟一次调用），更长的交给 later
PREP_BUDGET = 75   # 前台等软件准备模型最多这么多秒
HELPS = {
    'matte': '''post 智能抠像 素材 --bg 颜色或图片或视频或 虚化 [--soft 0-10] [--steady 0-10] [--from 秒] [--to 秒] [--name 短名]
不用绿幕，把画面里的人抠出来换背景（AI 模型，逐帧做）。--bg 写 #223344、黑、素材/背景.png、一段视频，或 虚化（背景糊掉、人清楚，像人像模式）。
--soft 边缘柔化（默认 1），--steady 压边缘闪动（默认 5，画面没动的地方多参考上一帧）。成片是普通 mp4，带不了透明，所以一定要写 --bg。
回话给人物占画面多少、边缘过渡宽几像素、零碎抠出的点、帧间闪动、哪几帧没抠到人。''',
    'erase': '''post 消除 素材 --box x,y,w,h [--box ...] [--from 秒] [--to 秒] [--steady 0-10] [--name 短名]
把框里的东西（水印、角标、台标、路人、杂物）用 AI 补成和四周一样的画面，逐帧做，框外一个像素都不变。
--box 自动 让软件自己找一直不动的角标、水印；--box 自动:右下（左上、右上、左下）只在那个角找。东西会动的（路人）框要盖住它走过的地方。
--steady 压住框里逐帧补出来不一样的闪（默认 5，背景不动时多参考上一帧）。回话给原来图案还剩多少、补出来的纹理和四周比、框里和四周的闪动。''',
}
BG_BLUR = ('虚化', '模糊', 'blur')


def later_hint(ctx, action, argv, why):
    if 'handoff' not in ctx:
        return f'{why}请从软件里重新发起。', 1
    command = ctx['handoff']('post', action, *argv, files=ctx['inputs'])
    return f'{why}在后台做（不设期限，做完回话里有结果）：\n{command}', 0


def ensure(name, action, argv, ctx):
    """模型和运行库准备好回 None；要转到后台或准备失败回 (话, 退出码)。"""
    if ai_models.ready(name) and ai_models.ready('runtime'):
        return None
    if ctx.get('later'):
        ok, text = ai_models.prepare(name)
    else:
        ok, text = ai_models.prepare(name, budget=PREP_BUDGET)
        if text == 'slow':
            return later_hint(ctx, action, argv, ai_models.first_time(name) + f'{PREP_BUDGET} 秒内没下完（已经下到的留着）。')
    return None if ok else (text, 1)


def frames_ok(name, frames, ctx):
    """前台一次做多少帧按处理器的速度定：运行库列出显卡那一种，不等于这台电脑的显卡真跑得起来（跑不起来会退回处理器），
    按显卡的量放行会超过一次调用的时限。多的转去后台。"""
    most = FRONT_CPU[name]
    return ctx.get('later') or frames <= most, most


def fps_of(info):
    from fractions import Fraction
    try:
        return float(Fraction(str(info['fps'])))
    except (ValueError, ZeroDivisionError):
        return 30.0


def copy_helpers(out):
    """把逐帧做法和载入模型的两份文件复制到这件活的草稿文件夹，做.py 从那里引用。"""
    folder = Path(out['script']).parent
    here = Path(__file__).resolve().parent
    for src, dst in (('ai_frames.py', '_ai_frames.py'), ('ai_models.py', '_ai_models.py')):
        shutil.copyfile(here / src, folder / dst)


HEAD = '''sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import numpy as np
import _ai_models as M
import _ai_frames as F

ort = M.onnxruntime()
if ort is None:
    raise SystemExit('载入不了 AI 模型运行库：软件准备的那份不在了。用原来那条 post 命令再做一次，软件会重新准备。')
'''


def do_matte(host, work, argv, ctx):
    def add(p):
        p.add_argument('--bg', default='')
        p.add_argument('--soft', default='1')
        p.add_argument('--steady', default='5')
    a = easy.parse(host, '智能抠像', argv, add)
    easy.numpy_or_say(host)
    if not a.bg.strip():
        raise host.Bad('抠完以后成片是普通 mp4（带不了透明），要说背景换成什么：--bg 颜色（#223344、黑）、图片、视频，或 虚化（背景糊掉、人清楚）。'
                       '比如 --bg 虚化、--bg 素材/背景.png。')
    soft, steady = easy.level_of(host, a.soft, '--soft', 0, 10, '越大边缘越柔'), easy.level_of(host, a.steady, '--steady', 0, 10, '越大越不闪')
    source, info = easy.probe_source(host, work, a)
    start, dur = easy.span(host, a, info)
    top = Path(work).resolve()
    bg = a.bg.strip()
    hexa = re.fullmatch(r'#?([0-9a-fA-F]{6})', bg)
    if hexa or bg in easy.COLORS:
        code = hexa.group(1) if hexa else easy.COLORS[bg]
        kind, val = 'color', [int(code[i:i + 2], 16) for i in (0, 2, 4)]
    elif bg in BG_BLUR:
        kind, val = 'blur', max(8, round(info['height'] / 25))
    else:
        path = host.inside(work, bg, '背景')
        kind, val = ('image' if path.suffix.lower() in easy.IMAGES else 'video'), path.relative_to(top).as_posix()
    ctx = dict(ctx, inputs=[a.source] + ([val] if kind in ('image', 'video') else []))
    frames = round(dur * fps_of(info))
    ok, most = frames_ok('matte', frames, ctx)
    if not ok:
        return later_hint(ctx, '智能抠像', argv, f'这一段有 {frames} 帧，逐帧抠像前台一次只做 {most} 帧以内（两分钟一次调用）。')
    need = ensure('matte', '智能抠像', argv, ctx)
    if need:
        return need
    out = easy.start_job(host, work, a, info, source, '全画面', '任意', easy.clean(a.name, '抠像'), f'智能抠像 背景{bg}')
    if kind in ('image', 'video'):
        val = easy.background(host, top, out, val, dur)
    copy_helpers(out)
    body = HEAD + f'''session, device = M.session(ort, M.model_path('matte'))
KIND, VAL, SOFT, STEADY = {kind!r}, {json.dumps(val, ensure_ascii=False)}, {soft}, {steady / 10:.2f}   # 背景、边缘柔化、压闪动
W, H = job.width, job.height
SRC = str(job.project / VAL) if KIND in ('image', 'video') else VAL   # 做.py 在草稿文件夹里跑：背景按项目里的路径找
if KIND == 'image':
    pic = postkit.image(SRC)
    rgba = np.frombuffer(bytearray(pic.data), np.uint8).reshape(pic.h, pic.w, pic.ch)
    alpha = rgba[..., 3:4].astype(np.uint16)
    img = ((rgba[..., :3] * alpha + 32 * (255 - alpha) + 127) // 255).astype(np.uint8)
    k = max(W / pic.w, H / pic.h)   # 等比放大到盖满再从中间裁，不拉变形（和 post 抠像一样）
    nw, nh = max(W, round(pic.w * k)), max(H, round(pic.h * k))
    img = F.resize(img, nw, nh)
    x0, y0 = (nw - W) // 2, (nh - H) // 2
    bg = ('image', np.ascontiguousarray(img[y0:y0 + H, x0:x0 + W]))
elif KIND == 'video':
    import subprocess
    def reader():
        while True:
            p = subprocess.Popen([postkit.media.tool('ffmpeg'), '-v', 'error', '-nostdin', '-i', SRC, '-vf',
                                  f'scale={{W}}:{{H}}:force_original_aspect_ratio=increase,crop={{W}}:{{H}},fps={{job.fps.numerator}}/{{job.fps.denominator}}',
                                  '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], stdout=subprocess.PIPE, stdin=subprocess.DEVNULL,
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            got = False
            try:
                while True:
                    raw = p.stdout.read(W * H * 3)
                    if len(raw) < W * H * 3:
                        break
                    got = True
                    yield np.frombuffer(raw, np.uint8).reshape(H, W, 3)
            finally:   # 抠完了（或出错）背景视频还没读完：把读它的 ffmpeg 收掉，不留在后台
                if p.poll() is None:
                    p.kill()
                p.wait()
            if not got:
                raise SystemExit('背景视频读不出画面。换一段视频或图片。')
    frames_bg = reader()
    bg = ('video', lambda: next(frames_bg))
elif KIND == 'blur':
    bg = ('blur', VAL)
else:
    bg = ('color', VAL)
matte = F.Matte(session, bg, soft=SOFT, steady=STEADY, ref=768 if device == '显卡' else 512)   # 有显卡就在大一点的图上算，边缘更细

seen = getattr(job, 'raw', job)   # 前面打过码的：人的形状照没遮的那份抠
seen = seen.read(area='full') if seen is not job else None


def fix(f):
    matte.frame(f.array(), next(seen).array() if seen else None)
report = job.each(fix, area='full')
words, nums = F.matte_report(matte.rows, H)
extra = dict(device=device, words=words, nums=nums)'''
    easy.write_script(work, out, f'智能抠像：MODNet 逐帧抠人，背景换成 {bg}。', body)
    got = easy.run_script(host, work, out, timeout=None if ctx.get('later') else 3600)   # 后台的不设期限（回话也是这么说的）
    extra = got.get('extra') or {}
    lines = [f'用{extra.get("device", "处理器")}逐帧抠了 {extra.get("nums", {}).get("frames", frames)} 帧。' + str(extra.get('words', ''))]
    return easy.finish(host, work, out, '智能抠像', lines)


def boxes_auto(host, work, source, info, start, dur, where):
    """在这一段里均匀取 12 帧（缩到 640 宽），找一直不动的角标、水印。回原尺寸的框。"""
    try:
        import numpy
    except ImportError:
        raise host.Bad('这台电脑的 Python 没有 numpy，找不了角标。用 --box x,y,w,h 直接框住要去掉的地方。') from None
    from . import ai_frames
    W, H = info['width'], info['height']
    k = min(1.0, 640 / W)
    w, h = max(2, round(W * k)), max(2, round(H * k))
    frames = []
    for i in range(12):
        _, _, raw = easy.grab(host, str(source), start + dur * (i + 0.5) / 12, W, H, scale=(w, h))
        frames.append(numpy.frombuffer(raw, numpy.uint8).reshape(h, w, 3))
    got = ai_frames.find_static_box(frames, where)
    if not got:
        raise host.Bad(f'在这一段里没找到一直不动的角标、水印（{where}）。看一眼画面，用 --box x,y,w,h 直接框（按原尺寸 {W}x{H} 的像素）。')
    x, y, bw, bh = (round(v / k) for v in got)
    return [[x, y, min(bw, W - x), min(bh, H - y)]]


def do_erase(host, work, argv, ctx):
    def add(p):
        p.add_argument('--box', action='append', default=[])
        p.add_argument('--steady', default='5')
    a = easy.parse(host, '消除', argv, add)
    numpy = easy.numpy_or_say(host)
    steady = easy.level_of(host, a.steady, '--steady', 0, 10, '越大越不闪')
    source, info = easy.probe_source(host, work, a)
    start, dur = easy.span(host, a, info)
    auto = [b for b in a.box if b.strip().startswith('自动')]
    manual = [b for b in a.box if b not in auto]
    boxes = easy.boxes_of(host, manual, info) if manual or not auto else []
    found = ''
    for request in auto:
        where = request.strip().partition(':')[2].strip() or '任意'
        if where not in ('任意', '左上', '右上', '左下', '右下'):
            raise host.Bad(f'--box 自动 后面写 :左上、:右上、:左下、:右下，或者不写（整张画面找）。你写的是「{request}」。')
        extra = boxes_auto(host, work, source, info, start, dur, where)
        boxes.extend(extra)
        found += f'自动找到的框 {",".join(map(str, extra[0]))}（{where}）。'
    boxes = [easy.snap(b, info) for b in boxes]
    W, H = info['width'], info['height']
    if sum(b[2] * b[3] for b in boxes) > W * H * 0.3:
        raise host.Bad(f'框加起来占了画面的 {sum(b[2] * b[3] for b in boxes) * 100 // (W * H)}%，消除只适合小块（水印、角标、路人），超过三成补出来会很假。把框缩小到只盖住要去掉的东西。')
    frames = round(dur * fps_of(info))
    ctx = dict(ctx, inputs=[a.source])
    ok, most = frames_ok('erase', frames, ctx)
    if not ok:
        return later_hint(ctx, '消除', argv, f'这一段有 {frames} 帧，逐帧消除前台一次只做 {most} 帧以内（两分钟一次调用）。')
    need = ensure('erase', '消除', argv, ctx)
    if need:
        return need
    margin = max(24, min(96, max(max(b[2], b[3]) for b in boxes) // 2))   # 框四周带一圈原画面给模型看
    out = easy.start_job(host, work, a, info, source, boxes, '去掉', easy.clean(a.name, '消除'), f'消除 {len(boxes)} 个框')
    copy_helpers(out)
    body = HEAD + f'''session, device = M.session(ort, M.model_path('erase'))
BOXES, MARGIN, STEADY = {json.dumps(boxes)}, {margin}, {steady / 10:.2f}   # 要补掉的框（原尺寸像素）、框外带多少原画面、压闪动
eraser = F.Eraser(session, BOXES, steady=STEADY)
x0, y0, _, _ = job.area('box', MARGIN)

def fix(f):
    eraser.frame(f.array(), (x0, y0))
report = job.each(fix, area='box', margin=MARGIN)
words, nums = F.erase_report(eraser.rows)
extra = dict(device=device, words=words, nums=nums)'''
    easy.write_script(work, out, f'消除：MI-GAN 逐帧补掉 {len(boxes)} 个框里的东西。', body)
    got = easy.run_script(host, work, out, timeout=None if ctx.get('later') else 3600)   # 后台的不设期限（回话也是这么说的）
    extra = got.get('extra') or {}
    lines = [(found + '。' if found else '') + f'用{extra.get("device", "处理器")}逐帧补了 {extra.get("nums", {}).get("frames", frames)} 帧。' + str(extra.get('words', ''))]
    return easy.finish(host, work, out, '消除', lines)


def run(action, work, argv, host, ctx):
    name = NAMES[action]
    if argv[:1] in (['help'], ['-h'], ['--help']) or not argv:
        return HELPS[name], 0 if argv else 1
    try:
        return (do_matte if name == 'matte' else do_erase)(host, work, argv, ctx)
    except easy.Unable as error:
        raise host.Bad(str(error))
