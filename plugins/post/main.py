"""post：做视频后期和特效。软件管每次都一样的那部分（准帧、合回、编码、配声音、跟踪、放大对比），也管查成片；这一处怎么改由干活的 AI 自己写。

命令：kit（这个项目的工具包在哪、原样还是改过）、reset（换回软件自带的工具包）、new（建一件后期活并声明意图）、check（软件查成片）、list。
"""
import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sys
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import clock, layout, masked
from .checker import COVERS, Unable, asked_of, check as run_check, digest

KIT = Path(__file__).resolve().parent / 'kit'   # 软件自带的那份；只复制出去，从不改它，也不把它的位置告诉别人
HOME, KIT_DIR, STAMP = layout.HOME, layout.KIT_DIR, '版本.json'
WHERE = {'全画面': 'full', 'full': 'full', '不动': 'none', 'none': 'none'}
WHAT = ('去掉', '换成', '加上', '颜色', '任意')
MOST_FRAMES = 9000
EASY = ('防抖', '抠像', '打码', '去水印', '降噪', 'stabilize', 'chromakey', 'mosaic', 'delogo', 'denoise')   # 一条命令做完整件活，见 easy.py
FOLLOW = ('跟住', 'follow')
TILE = ('追踪拼贴', '跟拍拼贴', 'tracktile')   # 镜头跟着头走、边上镜像接上（tile.py）
AI_EASY = ('智能抠像', '抠人', 'matte', '消除', '消除笔', 'erase', 'inpaint')   # 要 AI 模型的一条命令（ai_easy.py）
HELP = '''post：视频后期和特效。先看下面有没有一条命令能做完这件事：能做就直接用，不用写代码、不用读工具包；每条加 -h 看写法。
一条命令做完整件活（建活、做、软件检查、回话给放进时间线的命令，不用自己写 做.py）：
- post 防抖 素材 [--from 秒 --to 秒] [--level 1-10]：画面抖得厉害时稳住，回话给抖动前后的像素数。
- post 抠像 素材 [--over 实拍的片段编号] [--color 自动|#00ff00]：绿幕蓝幕抠掉。不写 --bg 出带透明的人物层，--over 时软件把它放到那段实拍上面一条轨（--at 秒从第几秒起、--side 左|中|右 站哪边、--tall 60 个头占画面高百分之几），人一直在、下面照常换镜头；写 --bg 颜色或图片或视频就换好背景出整段画面（绿边默认去掉，人物的明暗、颜色默认跟着背景调）。
- post 打码 素材 --face：给人打码（给这个人打上马赛克、全程跟着他）一律用它，逐帧认脸跟着走；画面里不止一个人时，都遮写 --face 全部，只遮一个写 --face 左、--face 右。post 打码 素材 --box x,y,w,h [--follow]：只给不怎么动的东西（车牌、招牌）打码，跟丢的帧会说没打全。
- post 去水印 素材 --box x,y,w,h [--how 补|糊]：补掉角标水印，或把烧录的字幕糊到看不清。
- post 降噪 素材 [--level 1-10]：压掉画面噪点，回话给噪点前后的量。
- post 跟住 集名 视频片段 --face 左 --put 名字@右,圈@身上,箭头@右上：给画面里的人挂名字、套圈、加箭头，一直跟着他走，镜头晃也跟得住；人在哪不用自己量。也能跟一块东西（--box）、借用跟好的路线（--like）。post 跟住 -h 看细节。
- post 追踪拼贴 素材 --look：镜头自动跟着人的头走，画面挪开露出来的边用镜像翻过去的画面接上，没有黑边、不用打关键帧。--look 先报这份素材的事实，照着定用哪种、分不分段，再做。写法看 post 追踪拼贴 -h。
要 AI 模型的（第一次用时软件自己准备模型，用户不用做什么）：
- post 智能抠像 素材 --bg 颜色或图片或视频或 虚化：不用绿幕把人抠出来换背景，回话给边缘过渡宽度、零碎、闪动。
- post 消除 素材 --box x,y,w,h 或 --box 自动[:右下]：把水印、角标、路人补成四周的画面，回话给原图案还剩多少、闪不闪。
上面的命令都做不到，才自己写（软件管按帧读原片、只把改动合回去、配声音、编码、跟踪、查成片；这一处怎么改你自己写）：
- post kit：看这个项目的后期工具包（它放在哪、先读哪份说明，命令会告诉你）。能直接用，也能改，改了只影响这个项目。
- post new 原片 --from 秒 --to 秒 --where 意图 [--what 去掉|换成|加上|颜色|任意] [--sound 不变|静音|任意|换成:文件@秒] [--time 不变|变速:倍数|任意] [--name 短名] [--redo 编号]
  抠像会分别核对前景、背景视频和有来历的背景图片。背景从第 0 秒用起，短片循环或停在末帧。背景只遮了部分、几处遮挡不在同一版、记录读不出，先停下，请把用到的整段遮进同一份再抠。前景的遮挡带不上、当时没做满、软件检查没过，照做，回话第一句说清是哪一件、怎么补。背景换版或后来加码要重新抠像。追踪拼贴和自写后期也要看回话里的遮挡说明。再打一处码不会带着前一处，两处都要的一次写几个 --box，或者拿前一件的 成片.mp4 当素材。用户说不要哪一件，请他在后期页把它点退回；或者加 --without 编号 --why 原因。上面每条命令都一样。
  --where 写 x,y,w,h（只动这个框，可以写几次）、全画面 或 不动。软件按你声明的意图查成片，说多大就查多大。
- post check 编号：软件查成片（原片没被改、时长和声音照意图、画面只在说的地方变、去掉的东西没留残），出放大对比图。
- post list：这个项目的后期活和各自的状态。post reset：工具包换回软件自带的那份（改过的那份挪到旁边留着）。'''


class Bad(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'命令写得不对：{message}。只敲 post 看用法。')


def files(top):
    return sorted(p for p in Path(top).rglob('*') if p.is_file() and '__pycache__' not in p.parts and p.name != STAMP)


def fingerprint(top):
    return {p.relative_to(top).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in files(top)}


def builtin():
    prints = fingerprint(KIT)
    return prints, hashlib.sha256(json.dumps(prints, sort_keys=True).encode()).hexdigest()[:12]


def own(work, rel):
    """项目里的一个位置（按真实路径）：后期/、工具包/、草稿区是链接或目录联接、指到项目外面时不认，软件不往那里复制、挪、删。"""
    path = layout.inside(work, rel)
    if not path:
        raise Bad(f'{Path(rel).as_posix()} 指到了项目文件夹外面（链接或目录联接），软件不往那里写。把它换成项目里真的文件夹。')
    return path


def kit_dir(work):
    """这个项目的工具包文件夹：旧项目里已经有 后期/工具包 就接着用，其余在隐藏的草稿区（用户的项目文件夹最外层不多出东西）。"""
    return own(work, layout.kit_rel(work))


def kit_state(work):
    """('没有'|'原样'|'改过', 改过的文件, 自带的是不是更新了)。"""
    mine = kit_dir(work)
    if not (mine / STAMP).is_file():
        return ('没有' if not mine.exists() else '改过'), [], False
    try:
        stamp = json.loads((mine / STAMP).read_text(encoding='utf-8'))
        was = stamp['文件']
        if not isinstance(was, dict):   # 版本.json 被改坏（不是字典、套了几千层）就当改过，不崩
            raise TypeError
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return '改过', [STAMP], False
    now = fingerprint(mine)
    changed = sorted(k for k in set(was) | set(now) if was.get(k) != now.get(k))
    return ('改过' if changed else '原样'), changed, stamp.get('自带') != builtin()[1]


def place_kit(work):
    """把软件自带的工具包原样复制进项目，记下每个文件的指纹。先装进旁边的「装到一半」，装齐了才换上去：
    中途断了，项目里要么是原来那份，要么还没有，不会留下半份被当成「改过」。"""
    mine = kit_dir(work)
    mine.parent.mkdir(parents=True, exist_ok=True)
    stage = mine.parent / f'.后期升级_{uuid.uuid4().hex[:8]}'
    stage.mkdir()   # 不用 mkdtemp：它建的夹别人打不开，挪出去的文件也跟着打不开
    temp, old = stage / '新版', stage / '原版'
    temp.mkdir()
    prints, version = builtin()
    for rel in prints:
        target = temp / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(KIT / rel, target)
    (temp / STAMP).write_text(json.dumps({'自带': version, '文件': prints}, ensure_ascii=False, indent=1), encoding='utf-8')
    if mine.exists():
        if kit_state(work)[0] != '原样':
            raise Bad('升级期间工具包被修改，请先核对。')
        mine.rename(old)
    try:
        temp.rename(mine)
    except OSError:
        if old.exists() and not mine.exists():
            old.rename(mine)
        raise
    # 原版里可能同时放进用户文件，不按目录名清空。
    if not old.exists():
        try:
            stage.rmdir()
        except OSError:   # 新版已经换上了，空夹删不掉就先留着
            pass


def ensure_kit(work):
    """项目里还没有就放一份；原样的那份跟着软件自带的更新；改过的不动。返回一句给 AI 的话（没什么要说时为空）。"""
    state, changed, newer = kit_state(work)
    if state == '没有':
        place_kit(work)
        return f'这个项目的后期工具包放在 {where(work)}/（先读 说明.md）。'
    if state == '原样' and newer:
        place_kit(work)
        return '后期工具包换成了软件自带的新版（这个项目没改过它）。'
    if state == '改过' and newer:
        return '软件自带的后期工具包有新版；这个项目用的是改过的那份，没动它。要换回自带的：post reset。'
    return ''


def where(work):
    return layout.rel(work, kit_dir(work))


def cmd_kit(work):
    said = ensure_kit(work)
    state, changed, _ = kit_state(work)
    lines = [said] if said else []
    lines.append(f'工具包在 {where(work)}/：' + ('和软件自带的一样。' if state == '原样' else '这个项目改过：' + '、'.join(changed[:8]) + ('等' if len(changed) > 8 else '') + '。'))
    lines.append(f'说明在 {where(work)}/说明.md，先读它：一件活怎么走（post new 声明意图、在 做.py 里写怎么改、post check 让软件查）、代码里有什么、常见的几种活怎么写。'
                 '代码就在 postkit/ 里，能照原样用，也能照这个项目的需要改；改了只影响这个项目，post reset 换回自带的。只敲 post 看全部命令。')
    return '\n'.join(lines)


def cmd_reset(work):
    mine = kit_dir(work)
    state, changed, _ = kit_state(work)
    if state == '改过':
        stamp = time.strftime('%Y%m%d_%H%M%S')
        aside, k = mine.with_name(f'{KIT_DIR}_改过的_{stamp}'), 2
        while aside.exists():   # 同一秒里换回两次：第二份另起名字，不撞上第一份
            aside, k = mine.with_name(f'{KIT_DIR}_改过的_{stamp}_{k}'), k + 1
        mine.rename(aside)
        place_kit(work)
        return f'工具包换回了软件自带的那份。改过的那份挪到了 {layout.rel(work, aside)}/，要找回里面的改动就去那里看。'
    if state == '没有':
        place_kit(work)
        return f'放了一份软件自带的工具包在 {where(work)}/。'
    return '工具包本来就和软件自带的一样，没动。'


def inside(work, rel, what):
    work = Path(work).resolve()
    path = (work / rel).resolve()
    if path != work and work not in path.parents:
        raise Bad(f'{what} {rel} 在项目文件夹外面。只用项目里的文件，写相对项目文件夹的路径。')
    inner = path.relative_to(work).parts
    if inner and inner[0].lower() == '.creator' and not (len(inner) > 1 and inner[1].lower() == 'scratch'):
        raise Bad(f'{what} {rel} 在 .creator 里，是软件自己的内部文件，不读（.creator/scratch 除外）。')
    if not path.is_file():
        raise Bad(f'找不到{what} {rel}。路径相对项目文件夹写。')
    return path




def seconds(text, what):
    m = re.fullmatch(r'(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)', str(text).strip())
    if not m:
        raise Bad(f'{what}「{text}」看不懂：写秒数（12.5），或 分:秒（1:02.5）。')
    total = 0.0
    for part in [g for g in m.groups() if g is not None]:
        total = total * 60 + float(part)
    return total


def intent_of(a, work, info):
    boxes, where = [], None
    for item in a.where:
        item = item.strip()
        if item in WHERE:
            where = WHERE[item] if where in (None, WHERE[item]) else 'clash'
            continue
        nums = re.split(r'[,，\s]+', item)
        if len(nums) != 4 or not all(re.fullmatch(r'\d+', n) for n in nums):
            raise Bad(f'--where 的「{item}」看不懂：框写 x,y,w,h（左上角和宽高，按视频原尺寸的像素），或写 全画面、不动。')
        x, y, w, h = map(int, nums)
        x0, y0 = x // 2 * 2, y // 2 * 2
        x1, y1 = min(info['width'], -(-(x + w) // 2) * 2), min(info['height'], -(-(y + h) // 2) * 2)
        if w < 2 or h < 2 or x1 <= x0 or y1 <= y0 or x >= info['width'] or y >= info['height']:
            raise Bad(f'框 {item} 不在画面里（画面是 {info["width"]}x{info["height"]}）。')
        boxes.append([x0, y0, x1 - x0, y1 - y0])
    if where == 'clash' or (boxes and where):
        raise Bad('--where 只能是一种：几个框，或者 全画面，或者 不动。')
    where = 'box' if boxes else where
    if not where:
        raise Bad('要写 --where：这件活画面动哪里（框 x,y,w,h、全画面 或 不动）。软件照它查。')
    what = a.what
    if what not in WHAT:
        raise Bad(f'--what 写 {"、".join(WHAT)} 之一。')
    if where == 'full' and what not in ('颜色', '任意'):
        raise Bad('全画面的活 --what 写 颜色（只变颜色，东西的位置不动）或 任意。去掉、换成、加上东西请框出那一块。')
    if where == 'none' and what != '任意':
        raise Bad('--where 不动 时画面一点都不变，不用写 --what。')
    sound = parse_sound(a.sound, work)
    time_ = parse_time(a.time)
    if time_['mode'] != '不变' and sound['mode'] == '不变':
        raise Bad('时长变了，声音就不可能和原片一样：--sound 写 任意（比如跟着变速）、静音 或 换成。')
    if time_['mode'] != '不变' and where in ('box', 'none'):
        raise Bad('时长变了，画面就没法一帧对一帧只动一块：--where 写 全画面。')
    if what == '颜色' and time_['mode'] == '任意':
        raise Bad('只调颜色时 --time 写 不变 或 变速:倍数：软件要按帧对着查东西的位置没动，时长随意就对不上帧。')
    return dict(where=where, boxes=boxes, what=what, sound=sound, time=time_)


def parse_sound(text, work):
    text = text.strip()
    if text in ('不变', '静音', '任意'):
        return dict(mode=text)
    m = re.fullmatch(r'换成[:：](.+?)(?:@([\d.:]+))?', text)
    if not m:
        raise Bad(f'--sound「{text}」看不懂：写 不变、静音、任意，或 换成:文件@从第几秒（比如 换成:音频/旁白.mp3@0.92）。')
    path = inside(work, m.group(1), '声音文件')
    return dict(mode='换成', file=path.relative_to(Path(work).resolve()).as_posix(), at=seconds(m.group(2) or 0, '声音从第几秒'),
                sha256=digest(path))


def parse_time(text):
    text = text.strip()
    if text in ('不变', '任意'):
        return dict(mode=text)
    m = re.fullmatch(r'变速[:：](\d+(?:\.\d+)?|\.\d+)', text)
    if not m or float(m.group(1)) <= 0:
        raise Bad(f'--time「{text}」看不懂：写 不变、任意，或 变速:倍数（2 是快一倍，0.5 是慢一倍）。')
    return dict(mode='变速', x=float(m.group(1)))


def media():
    """工具包里读原片的那几个函数（只读事实，不编码）。用自带的那份，不用项目里可能被改过的。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location('creator_post_media', KIT / 'postkit' / 'media.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


REDO = ('这一份读不出每一帧的时间，没有建活。先转一份再做：ffmpeg -i 原片 -vf "fps=30,tpad=stop=-1:stop_mode=clone" -shortest 素材/转好的.mp4（30 换成原片的帧率；原片没有声音的，-vf 只写 fps=30，不然停不下来），'
        '再换到时间线上：cut swap 集名 片段 素材/转好的.mp4 --in 原来的入点。位置、长短、字幕、声音都不动。'
        '先用 post list 看一下原来那份有没有做过别的后期；如果有，那些处理不会跟到转好的这份上，要在转好的这份上全部重做一遍，做好再换。')


def pace(m, source, info):
    """按几帧每秒做。有的录屏、手机视频写的帧率是个大数（90000 这种），照它做会多出几百倍的帧：不是真这么密的，按实际的间隔挑一个常用的。"""
    fps = float(m.fraction(info['fps']))
    if fps <= 60.5:
        return info['fps']
    times = m.frame_times(source, info['start'], info['start'] + 5)[:300]
    gaps = sorted(b - a for a, b in zip(times, times[1:]))
    if gaps and gaps[len(gaps) // 2] < 1.5 / fps:
        return info['fps']
    real = 1 / gaps[len(gaps) // 2] if gaps else 30
    return f'{next((f for f in (24, 25, 30, 50, 60) if f >= real * 0.97), 60)}/1'


NEAR_END = 0.5


def near(m, source, at, far, ahead):
    """at 往后（ahead）或往前离得最近的一帧，最远看到 far；没有给 None。录屏十分钟才有一帧、片子又很大时，一步步往外找，不一次把整个文件的包头读完。"""
    reach = 10
    while True:
        edge = min(far, at + reach) if ahead else max(far, at - reach)
        got = [t for t in (m.frame_times(source, at, edge) if ahead else m.frame_times(source, edge, at)) if (t > at + 1e-6 if ahead else t < at - 1e-6)]
        if got or edge == far:
            return (min if ahead else max)(got, default=None)
        reach *= 6


def lay_out(m, source, info, start, end, film=False):
    """这一段做成哪些帧：dict(fps, step, first 第一帧在原片的时间, count 几帧, fill 要不要补帧, shown 开头那一刻放着的是原片哪一帧)。
    平常的视频一帧对一帧。画面停住不动的（录屏不动就不存新的帧）、丢了帧的、帧率会变的、声音比画面早一点或长一截的：没有新帧的时候，放着的一直是前一帧，
    照固定帧率把它补满，做到用户要的那一刻。以前只做有帧的那一小截，其余放回了没处理过的原片。"""
    fps = pace(m, source, info)
    step, begin = float(m.fraction(fps) ** -1), info['start']
    stop = begin + info['duration'] if info['duration'] > 0 else None   # 有的文件读不出总长
    # 超长片先看开头。按实际读到的帧数判断，不按标称帧率拒绝稀疏录屏。
    limit = start + (MOST_FRAMES + 4) * step
    if end > limit:
        sample = m.frame_times(source, start - 1, limit + 1)
        if sum(start + .0005 < t <= end + .0005 for t in sample) > MOST_FRAMES:
            raise Bad(f'这一段超过 {MOST_FRAMES} 帧，请切成几段分别做。')
    times = m.frame_times(source, start - 1, end + 1)
    if not any(t <= start + 0.0005 for t in times) and start - 1 > begin:   # 开头那一刻放着的，可能是早就停在那里的一帧
        still = near(m, source, start + 0.0005, begin, False)
        times = sorted({*([] if still is None else [still]), *times})
    lo = max([t for t in times if t <= start + 0.0005] or times[:1], default=None)
    if lo is None or stop is not None and start >= stop:
        raise Bad(f'原片在 {round(start - begin, 3):g} 到 {round(end - begin, 3):g} 秒这一段读不到画面（原片长 {info["duration"]:.2f} 秒）。')
    hi = max([t for t in times if t <= end + 0.0005] or [lo])
    picked = [t for t in times if lo - 1e-6 <= t <= hi + 1e-6]
    later = min((t for t in times if t > hi + 1e-6), default=None) or near(m, source, hi, max(stop or end, end) + 1, True)
    if later is not None and later <= end + 0.0005:   # 这一帧在要做的那几秒里，刚才却没读到：没读全，照它排只会做出前面一小截
        raise Bad('原片这一段的帧这次没有读全，没有建活。电脑太忙的时候会这样，把同一条命令再发一次就行；再发还是这样，' + REDO.partition('没有建活。')[2])
    earlier = any(t < lo - 1e-6 for t in times) or near(m, source, lo, begin, False) is not None
    covered = picked[0] + len(picked) * step
    # 每一帧离「第一帧加 k 个帧长」不能差太多。时间戳按毫秒存的 60 帧每秒片子帧距是 16、17 毫秒交替，每帧偏不到半毫秒，不算帧率会变
    even = all(abs(t - picked[0] - k * step) <= max(step * 0.02, 0.0011) for k, t in enumerate(picked))
    held = start - lo > step * 1.02 + 0.0016 or later is not None and min(end, stop or end) - covered > step / 2
    tail = stop is not None and stop - end <= NEAR_END   # 做到片尾附近的，最后一帧会一直放到片尾，一起做满；离片尾还远的只做到用户要的那一刻
    ends = later is None and not film and (stop if tail else end) - covered > 1e-4   # 后期的成片声音总比画面长一小截，那不是画面停着
    # 一秒不到 24 帧的，画面只晚 0.1 秒以内才开始：从第一帧做起。从文件开头排格子，后面每一帧都要等到下一格，5 帧每秒的会晚 0.17 秒。
    # 第一帧以前的那一小截，时间线用处理好的第一帧顶上（cut/post.cjs 的 early），取封面、截图照 masked.py 的 _open
    slow = not earlier and step > 0.042 and lo - begin <= min(0.1, step)
    opens = not earlier and not slow and start <= lo + step and lo - begin > 1e-4
    if even and not held and not ends and not opens:
        return dict(fps=fps, step=step, first=picked[0], count=len(picked), fill=False, shown=lo)
    first = start if start - lo > step else lo if earlier or slow else min(lo, begin)
    until = max(stop if tail else end, hi + step) if later is None else later if later - end <= step * 1.5 else end
    count = max(1, math.ceil((until - first) / step - 1e-5))
    # 录屏在最后一格之后换了画面又停住。按 Job._held 的 1.2 毫秒余量还没取到 hi 时，补一格给它，不能盖到下一张。
    if not film and later is not None and later - end > step * 1.5:
        if hi > first + (count - 1) * step + 0.0012 and first + (count + 1) * step <= later:
            count += 1
    return dict(fps=fps, step=step, first=first, count=count, fill=True, shown=lo)


def cmd_new(work, argv, out=None):
    """out 给一条命令做完整件活用（easy.py）：传一个 dict，建好的活的编号、文件夹、活.json 的内容、做.py 的位置放进去。"""
    p = Parser(prog='post new', add_help=False)
    p.add_argument('source')
    p.add_argument('--from', dest='start', required=True)
    p.add_argument('--to', dest='end', required=True)
    p.add_argument('--where', action='append', default=[])
    p.add_argument('--what', default='任意')
    p.add_argument('--sound', default='不变')
    p.add_argument('--time', default='不变')
    p.add_argument('--name', default='')
    p.add_argument('--note', default='')
    p.add_argument('--redo', default='')   # 重做哪一件：用户给新的点了「用」，旧的就让位，不算两件撞了
    p.add_argument('--without', default='')   # 前面打过的码、去过的水印哪几件不带，要配 --why
    p.add_argument('--why', default='')
    a = p.parse_args(argv)
    work = Path(work).resolve()
    alone = out is None   # 自己写 做.py 的：建好就把前面打过的码带过来；一条命令做完的，量完画面、动手做以前才带（easy.run_script）
    out = {} if alone else out
    source = inside(work, a.source, '原片')
    rel_parts = source.relative_to(work).parts
    if (HOME in rel_parts[:1] or Path(layout.WORK).parts == rel_parts[:3]) and source.name != '成片.mp4':
        raise Bad('原片不能是后期的中间文件（后期/ 或草稿区里的）；要在前一件活的成品上接着做，就用它的 成片.mp4。')
    m = media()
    try:
        info = m.probe(source)
    except m.PostError as error:
        raise Bad(str(error))
    if not info['fps']:
        raise Bad('读不出原片的帧率。')
    try:   # 时刻往回跳过的 ts、mpg：预览和打码取的不是同一处，码会盖错地方。整条打的也一样，不留例外
        if clock.jump(source, work) is not None:
            raise Bad(clock.said(clock.MASK, source))
    except clock.Slow:   # 没查完的也不放行，说的是没查完：文件是好的
        raise Bad(clock.said(clock.LATE, source)) from None
    except clock.Unread:   # 查不成的不放行
        raise Bad(f'读不了 {a.source}。确认文件写完了、没坏。') from None
    if info['width'] % 2 or info['height'] % 2:
        raise Bad(f'原片是 {info["width"]}x{info["height"]}，有一边是奇数：成片要和原片一样大，常用的 4:2:0 编码做不出奇数尺寸。'
                  '先把原片转成偶数尺寸（比如裁掉一行或一列）再建活。')
    start, end = seconds(a.start, '--from'), seconds(a.end, '--to')
    if end < start:
        raise Bad(f'--to（{end}）要不早于 --from（{start}）。')
    # 命令行写的秒都从文件开头数，和 look frames、剪辑页一样。帧自己的时间不一定从 0 起（摄像机的 ts 常从 1.4 秒起）：进门换过去，活.json 里记的是帧自己的时间
    begin = float(info['start'])
    start, end = round(start + begin, 6), round(end + begin, 6)
    try:
        got = lay_out(m, source, info, start, end, film=HOME in rel_parts[:1])
    except m.PostError as error:
        raise Bad(f'{error} {REDO}')
    fps, step, first, count = got['fps'], got['step'], got['first'], got['count']
    if count > MOST_FRAMES:
        raise Bad(f'这一段有 {count} 帧，一件后期活最多 {MOST_FRAMES} 帧。切成几段分别做。')
    intent = intent_of(a, work, info)
    rel = source.relative_to(work).as_posix()
    made = dict(source=dict(file=rel, sha256=digest(source)), intent=intent, note=a.note, range=dict(first=first, frames=count, frame_dur=step))
    redo = redo_of(work, a.redo, made, start, end, begin) if a.redo.strip() else []
    redo, apart = (redo, '') if out and out.get('moving') else taken_over(work, made, redo)
    took = took_of(work, redo)
    name = re.sub(r'[\\/:*?"<>|\s.]+', '', a.name)[:12]
    number, job, folder = claim(work, name)
    spec = dict(kind='creator.post', version=1, id=job, name=a.name, note=a.note, created=time.strftime('%Y-%m-%dT%H:%M:%S%z'),
                source=dict(file=rel, sha256=made['source']['sha256'], size=source.stat().st_size, **({'quick': masked._quick(source)} if source.stat().st_size > masked.BIG else {}),
                            width=info['width'], height=info['height'], fps=fps, pix_fmt=info['pix_fmt'], matrix=info['matrix'],
                            range=info['range'], tags=info['tags'], start=info['start'], duration=info['duration'], audio=bool(info['audio']),
                            audio_streams=info.get('audio_streams', 1 if info['audio'] else 0), rotation=info.get('rotation', 0)),
                range=dict(asked=[start, end], **({'from_head': True} if begin else {}), first=round(first, 6), frames=count, frame_dur=round(step, 9), duration=round(count * step, 6),
                           **({'fill': round(got['shown'], 6)} if got['fill'] else {})),   # fill：这一段帧不匀，或者有放着不动的时候，缺的帧照当时放着的那一帧补；数是开头放着的那一帧的时间。from_head：不从 0 起的文件，起止是从文件开头数了换过来的（以前的版本没换）
                intent=intent, output=f'{HOME}/{job}/成片.mp4', **({'redo': redo, 'took': took, 'over': over(work, redo)} if redo else {}))
    if 'requested_end' in out:
        spec['range']['requested_end'] = out['requested_end']   # 从文件头数的秒数，和帧时间 asked 分开存
    if out.get('moving') and (a.note.split() or [''])[0] in COVERS:   # 追踪拼贴也跟着人走，可它不遮东西，没有遮挡可核
        spec['needs_coverage'] = True
    (folder / '活.json').write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding='utf-8')
    said = ensure_kit(work)
    script = own(work, layout.script_rel(work, job))
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(starter(intent, work, script, kit_dir(work)), encoding='utf-8')
    out['initial_files'] = {p: (p.stat().st_ino, digest(p)) for p in (folder / '活.json', script)}
    out.update(number=number, job=job, folder=folder, spec=spec, script=script, kit=kit_dir(work), step=step, first=round(first - begin, 6), apart=apart)   # first：从文件开头数的
    if alone:
        from . import carry
        out['without'] = carry.bared(sys.modules[__name__], work, a.without, a.why)
        if carry.bring(sys.modules[__name__], work, out)['way'] in ('换', '合'):
            said = '\n'.join(x for x in (said, '认脸、跟踪、量位置，用 job.raw（没打码的原片，同样这几帧）：job.raw.read(…)、job.raw.track(…)；改画面照常用 job.each、job.filter，那份带着码。job.raw 的画面不要写进成片。') if x)
    return '\n'.join(x for x in [
        out.get('carry_said') if out.get('carry_first') else '',
        out['apart'],
        f'建好了 {HOME}/{job}/：原片 {rel} 从 {first - begin:.3f} 秒起 {count} 帧（{count * step:.2f} 秒）。',
        '' if out.get('carry_first') else out.get('carry_said'),
        f'意图：{words(intent)}软件按这个查成片。',
        f'下一步：在 {layout.rel(work, script)} 里写这一处怎么改（开头写好了），运行它做出 成片.mp4；再用小工具运行 post check {number}，看检查结果和 检查/对比.jpg。',
        said] if x)


def inside_of(old, new):
    """至少有一个框完整盖住旧框，才算带上。"""
    x, y, w, h = old
    return w > 0 and h > 0 and any(a <= x and b <= y and a + c >= x + w and b + d >= y + h for a, b, c, d in new)


def job_of(work, name):
    return json.loads((work / HOME / name / '活.json').read_text(encoding='utf-8-sig'))


def ground(work, spec):
    """接在别的成片上做的，一层层找到最底下的原片：回 (原片的指纹, 这一件的时间加上多少是原片的时间, 底下是哪几件)。"""
    sha, file, add, below = spec['source']['sha256'], spec['source']['file'], 0.0, []
    while (hit := re.fullmatch(rf'{HOME}/([^/]+)/成片\.mp4', file)) and hit[1] not in below and len(below) < 64:
        low = job_of(work, hit[1])
        below.append(hit[1])
        sha, file, add = low['source']['sha256'], low['source']['file'], add + float(low['range']['first'])
    return sha, add, below


def redo_of(work, text, made, start, end, begin=0.0):
    """--redo 写的是哪几件（逗号隔开）：得是同一份原片、同一样活。旧的少做了几秒的，这次要把那几秒补上；别的只要碰着就行，
    这次没做到的那一截，旧的还接着用。叠着做的按最底下的原片算。回 [文件夹名]，遮的是不是同一处由 taken_over 看。"""
    got = []
    for no in [x for x in re.split(r'[,，、\s]+', text.strip()) if x]:
        found = [d for d in (work / HOME).glob('*') if d.is_dir() and re.match(rf'{re.escape(no)}(_|$)', d.name)]
        try:
            old = job_of(work, found[0].name) if len(found) == 1 else None
            was, now = old['intent'], made['intent']
            asked = asked_of(old) or [float(old['range']['first']), float(old['range']['first']) + float(old['range']['duration'])]
            (sha, add, _), (base, plus, _) = ground(work, old), ground(work, made)
            shift = add - plus
            same = sha == base and (was['where'], was['what'], was['sound']) == (now['where'], now['what'], now['sound']) and kind_of(old) == kind_of(made)
            head = float(old['range']['first'])
            tail = head + float(old['range']['frames']) * float(old['range']['frame_dur'])
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            raise Bad(f'--redo {no}：后期/ 里没有这一件，或者它的 活.json 读不出来。写那件活的编号，比如 --redo 001，几件一起写 --redo 001,002。')
        if not same:
            raise Bad(f'--redo {no}：{found[0].name} 和这次不是同一份原片、同一样活（声音怎么处理也要一样），不能算重做它。不是重做就去掉 --redo。')
        late, early = asked[1] > tail + 0.05, asked[0] < head - 0.05
        lo = (max(asked[0], tail) if late and not early else min(asked[0], head)) + shift
        hi = (min(asked[1], head) if early and not late else max(asked[1], tail)) + shift
        if (late or early) and (start > lo + 0.02 or end < hi - 0.02) or end <= lo or start >= hi:
            raise Bad(f'--redo {no}：{found[0].name} 第 {round(lo - begin, 3):g} 秒到 {round(hi - begin, 3):g} 秒要处理，这次没有都做上。起止写成至少盖住这几秒。')
        if found[0].name not in got:
            got.append(found[0].name)
    return got


def kind_of(spec):
    return str(spec.get('note') or '').split(' ')[0]


EDITED = ('{0} 的 做.py 在做出成片以后又改过、还没重跑，说不准成片里遮的是哪儿，没算重做它，旧的照样留着。先把 {0} 重跑一遍，做 post check，'
          '请用户看过再点一次「用这一版」；然后照原来的命令把这一件重做一次。')
APART = ('{0} 遮的不是这一处，没算重做它，旧的照样留着。同一段画面只能用一件，两处都要遮：先看 {0} 有没有做满，没做满就先用 --redo 把它重做；'
         '再拿它的 成片.mp4 当素材，把这一处也打上，用最后那件。')
SAME = '这一件把 {0} 遮的那一处也遮上了：用户给这一件点了「用这一版」，它盖住的那几秒就用它，不用去退回 {0}。'


def taken_over(work, made, named, rects=None):
    """这一件遮的地方把哪几件旧的也遮上了：写了 --redo 的（named）核一遍，没写的也找一遍（成员常忘了写）。回 ([文件夹名], 要说的话)。"""
    if made['intent'].get('where') != 'box':
        return named, ''
    base, plus, below = ground(work, made)
    keep, apart, more, doubt = [], [], [], []
    first, long = float(made['range']['first']) + plus, float(made['range']['frames']) * float(made['range']['frame_dur'])
    for d in sorted((work / HOME).glob('*')):
        if not d.is_dir() or not re.match(r'\d{3,}(_|$)', d.name) or d.name in below or d.name == made.get('id'):
            continue
        try:
            old = job_of(work, d.name)
            sha, add, _ = ground(work, old)
            if d.name not in named:
                a = float(old['range']['first']) + add
                near = min(first + long, a + float(old['range']['frames']) * float(old['range']['frame_dur'])) - max(first, a) > 0.5 * float(old['range']['frame_dur'])   # 叠过半帧，时间线上就算撞（cut/post.cjs 的 overlap）
                was, now = old['intent'], made['intent']
                if sha != base or not near or not kind_of(old) or kind_of(old) != kind_of(made) or any(was[k] != now[k] for k in ('where', 'what', 'sound', 'time')):
                    continue
            made_it = (work / HOME / d.name / '成片.mp4').is_file()
            if edited(work, d.name):
                doubt += [d.name] if d.name in named else []
                continue
            if not made_it and old.get('ask') and not isinstance(followed(work, d.name), list):   # 还没认出位置的，照当时的要求核
                same = meant(old, made, rects, add - plus)
            else:
                same = same_place(work, d.name, old, made, rects, add - plus)
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            same = False
        if d.name in named:
            (keep if same else apart).append(d.name)
        elif same:
            more.append(d.name)
    said = [EDITED.format(x) for x in doubt] + [APART.format(x) for x in apart] + ([SAME.format('、'.join(more))] if more else [])
    return keep + more, '\n'.join(said)


def took_of(work, names):
    """旧的那几件当时是哪一份（活.json、成片的指纹）：以后旧的又改过、又重跑，这一件就不再替它（shell/cut/post.cjs 的 takes）。"""
    got = {}
    for name in names:
        home = work / HOME / name
        got[name] = dict(spec=digest(home / '活.json'), out=digest(home / '成片.mp4') if (home / '成片.mp4').is_file() else '')
    return got


def over(work, names):
    """旧的那几件当时的要求是哪一版（masked.py 的 _tag，没做成的也有）：以后旧的又要过一次，哪怕一个字没改，这一件说的就不是那一次了（plugins/cut/unmade.py 的 same_ask）。"""
    return {name: masked._tag(work, name) for name in names}


def edited(work, name):
    """做.py 在做出成片以后又改过、还没重跑：脚本里写的位置不是成片里遮着的位置。做成片时记过脚本是哪一份的比指纹，没记过的比文件时间。"""
    try:
        script, film = work / layout.script_rel(work, name), work / HOME / name / '成片.mp4'
        note = json.loads((work / layout.WORK / name / '脚本.json').read_text(encoding='utf-8'))
        if note['film'] == digest(film):
            return note['script'] != digest(script)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:   # 用户点头的就是这份成片，它的时间却比点头还晚：网盘同步、解压弄乱的，不拿时间说事，看脚本里的位置和活.json 的框对不对得上
        chose, spec = json.loads((work / HOME / name / '你的决定.json').read_text(encoding='utf-8')), job_of(work, name)
        said = datetime.fromisoformat(chose['at']).timestamp()
        if chose.get('output_sha256') == digest(film) and film.stat().st_mtime > said + 2:
            good = fits(work, name, spec)
            if good is not None:
                return not good
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        return (work / layout.script_rel(work, name)).stat().st_mtime > (work / HOME / name / '成片.mp4').stat().st_mtime + 1
    except OSError:
        return False


def fits(work, name, spec):
    """脚本里写着的位置，是不是正好就是活.json 里那几个框。给不出的（自己写的脚本，里面没有那几个数）给 None。和 post.cjs 的 fits 同一套。"""
    text, boxes = (work / layout.script_rel(work, name)).read_text(encoding='utf-8'), spec['intent']['boxes']
    if not re.search(r'^RECTS\s*=', text, re.M):
        old = [[int(n) for n in hit] for hit in re.findall(r'delogo=x=(\d+):y=(\d+):w=(\d+):h=(\d+)', text)]   # 活.json 里那份对齐成了双数，差几个像素的算一样
        near = lambda a, b: max(abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[0] + a[2] - b[0] - b[2]), abs(a[1] + a[3] - b[1] - b[3])) <= 4
        return bool(boxes) and all(any(near(o, b) for o in old) for b in boxes) and all(any(near(o, b) for b in boxes) for o in old) if old else None
    now = [b for one in places(work, name, spec) or [] for b in one if b]
    if not now or not boxes:
        return False
    hull = [(min(b[0] for b in group), min(b[1] for b in group), max(b[0] + b[2] for b in group), max(b[1] + b[3] for b in group)) for group in (now, boxes)]
    return all(abs(x - y) <= 4 for x, y in zip(*hull))


def places(work, name, spec):
    """一件活每一帧遮着哪几个框。码跟着走的写在 做.py 的 RECTS 里，别的一直是那几个框。脚本不在了给 None；写着 RECTS 却读不出来的（手改坏了），不知道遮的是哪儿，给 False。"""
    try:
        text = (work / layout.script_rel(work, name)).read_text(encoding='utf-8')
    except OSError:
        return None
    hit = re.search(r"^RECTS = json\.loads\('([^']*)'\)", text, re.M)
    if hit or re.search(r'^RECTS\s*=', text, re.M):
        try:
            got = json.loads(hit[1])
        except (ValueError, TypeError):
            return False
        return got if isinstance(got, list) and all(isinstance(one, list) for one in got) else False
    return [[b] * int(spec['range']['frames']) for b in spec['intent']['boxes']]


def followed(work, name):
    """做.py 里写着的、码每一帧走到哪。还没写到这一步的（认脸、跟踪时就停了）给 None。"""
    try:
        hit = re.search(r"^RECTS = json\.loads\('([^']*)'\)", (work / layout.script_rel(work, name)).read_text(encoding='utf-8'), re.M)
        return json.loads(hit[1]) if hit else None
    except (OSError, ValueError):
        return None


def meant(old, made, rects, shift):
    """old 那件还没认出要遮的在哪就停了，只留着当时是怎么说的（ask）：这一次把它要遮的也遮上了没有。说不准的都当没有，以后导出照样提醒。"""
    ask, now, rng = old['ask'], made.get('ask') or {}, made['range']
    if not ask.get('boxes'):
        return bool(ask.get('face') and now.get('face') and (now.get('who') == 'all' or not now.get('who') and not now.get('boxes')))
    at = float(old['range']['first']) + float(ask.get('after') or 0) + shift
    k = round((at - float(rng['first'])) / float(rng['frame_dur']))
    if not 0 <= k < int(rng['frames']):
        return False
    here = made['intent']['boxes'] if rects is None else [one[k] for one in rects if one[k]]
    return all(inside_of(b, here) for b in ask['boxes'])


def same_place(work, name, old, made, rects, shift):
    """只看两件都做到的那几秒。每一帧都要整块盖住，别的那一截旧的还接着用。"""
    was, a, rng = places(work, name, old), old['range'], made['range']
    if not was or any(len(line) != a['frames'] for line in was):
        return False
    if rects is not None and any(len(line) != rng['frames'] for line in rects):
        return False
    overlap = False
    for k in range(a['frames']):
        i = round((a['first'] + shift + k * a['frame_dur'] - rng['first']) / rng['frame_dur'])
        if 0 <= i < rng['frames']:
            overlap = True
            now = made['intent']['boxes'] if rects is None else [line[i] for line in rects if line[i]]
            if any(line[k] and not inside_of(line[k], now) for line in was):
                return False
    # 只补缺的时间，没有共同帧可以比，就核整块范围。
    return overlap or all(inside_of(r, made['intent']['boxes']) for r in old['intent']['boxes'])


def still_redo(work, out, rects):
    """码跟着走的，认完才知道在哪：这时候再看它把哪几件旧的也遮上了。"""
    spec = out['spec']
    redo, out['apart'] = taken_over(work, spec, spec.pop('redo', []), rects)
    for key in ('took', 'over'):
        spec.pop(key, None)
    if redo:
        spec.update(redo=redo, took=took_of(work, redo), over=over(work, redo))
    (Path(out['folder']) / '活.json').write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding='utf-8')


def claim(work, name):
    """给新活占一个编号，回 (编号, 活的文件夹名, 文件夹)。先建只有编号的 后期/编号（建得成才算占到），再看有没有别人刚建好的同编号的活，
    有就让出来换下一个，最后才换名成 编号_短名：两位成员同时 post new 也不会拿到同一个编号（原来两边各建 001_a、001_b，post check 001 只认第一个）。"""
    for _ in range(50):
        taken = [int(d.name.split('_')[0]) for home in (work / HOME, work / layout.WORK) if home.is_dir() for d in home.glob('*')
                 if d.is_dir() and re.match(r'\d{3,}(_|$)', d.name)]
        number = f'{max(taken, default=0) + 1:03d}'
        held = own(work, f'{HOME}/{number}')   # 后期/ 是指到项目外的链接或目录联接时不往那里写
        held.parent.mkdir(parents=True, exist_ok=True)
        try:
            held.mkdir()
        except FileExistsError:
            continue
        if any(d != held and d.is_dir() for d in held.parent.glob(f'{number}_*')):
            held.rmdir()
            continue
        if not name:
            return number, number, held
        folder = own(work, f'{HOME}/{number}_{name}')
        os.rename(held, folder)
        return number, f'{number}_{name}', folder
    raise Bad('一直有别的活在同时建，没占到编号。过一会儿再建一次。')


def words(intent):
    where = {'box': f'画面只动框 {intent["boxes"]} 里，{intent["what"]}', 'full': f'整张画面，{"只变颜色" if intent["what"] == "颜色" else "怎么动都行"}', 'none': '画面不动'}[intent['where']]
    sound = intent['sound']
    sound = {'不变': '声音不变', '静音': '静音', '任意': '声音随意'}.get(sound['mode']) or f'声音换成 {sound["file"]} 从第 {sound["at"]} 秒起'
    time_ = intent['time']
    time_ = {'不变': '时长不变', '任意': '时长随意'}.get(time_['mode']) or f'变速 {time_["x"]} 倍'
    return f'{where}；{sound}；{time_}。'


def starter(intent, work, script, kit):
    top = Path(work).resolve()
    up, kit_path = len(script.relative_to(top).parts) - 1, kit.relative_to(top).as_posix()
    kit_say = kit_path + '/说明.md'
    if intent['where'] == 'box':
        body = '''def fix(f):
    """f 是框外多留了一圈边的那一块（Frame），坐标按整张画面。原地改它，或返回改好的一块。只有框里的改动会合回原片。
    f.get(x, y) / f.put(x, y, (r, g, b)) / f.mix(x, y, 颜色, 不透明度)；装了 numpy 用 a = f.array() 直接改数组。f.i 是第几帧，f.t 是原片时间。"""
    pass


report = job.each(fix)'''
    elif intent['where'] == 'full' and intent['what'] == '颜色':
        body = '''# 整张画面只调颜色：一条 ffmpeg 滤镜最省事（eq、curves、colorbalance、lut3d……）；要逐帧自己算就用 job.each(fix, area='full')
report = job.filter(vf='eq=saturation=1.1')'''
    else:
        body = '''# 两种做法挑一种：
# 1）ffmpeg 滤镜：report = job.filter(vf='…') 或 job.filter(complex='[seg]…[v]', inputs=['别的素材.png'])
# 2）逐帧改像素：report = job.each(fix, area='full')
report = job.filter(vf='null')'''
    return f'''# 这件活怎么做由你写。软件已经管好的：按帧读原片、只把改动合回去、照意图配声音、编码成 成片.mp4。
# 工具包说明：{kit_say}。工具包能直接用也能改，改了只影响这个项目。
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[{up}] / {kit_path!r}))
import postkit

job = postkit.Job(__file__)

{body}
print(report)
'''


def cmd_check(work, argv):
    if len(argv) != 1:
        raise Bad('写 post check 编号，比如 post check 001。')
    try:
        result = run_check(work, argv[0].strip())
    except Unable as error:
        return f'查不了：{scrub(error, work)}', 2
    lines = [f'{result["job"]}：' + ('过了。' if result['passed'] else f'没过，{len(result["problems"])} 处要改：')]
    lines += [f'{i}. {p}' for i, p in enumerate(result['problems'], 1)]
    lines += [f'请用户看一眼成片：{x}' for x in result.get('asks') or []]
    lines += [f'- {i["name"]}：{i["detail"]}' + ''.join(n['text'] for n in i.get('notes') or ()) for i in result['items'] if i.get('state')]
    lines += [f'- {e["label"]}：{Path(HOME, result["job"], e["image"]).as_posix()}（用读文件工具打开看）' for e in result['evidence']]
    return '\n'.join(lines), 0 if result['passed'] else 1


def status(work, folder):
    if not (folder / '成片.mp4').is_file():
        return '还没有成片'
    try:
        got = json.loads((Path(work) / layout.report_rel(work, folder.name)).read_text(encoding='utf-8'))
        decided = json.loads((folder / '你的决定.json').read_text(encoding='utf-8')) if (folder / '你的决定.json').is_file() else {}
    except (OSError, ValueError, RecursionError):   # 套了几千层的 JSON
        return '成片还没查'
    if not isinstance(got, dict) or not isinstance(decided, dict):   # 检查结果或决定被改成列表这类
        return '成片还没查'
    try:
        now = digest(folder / '成片.mp4')
    except OSError:   # 播放器这类程序锁着它：这一件说一句，别的活照样列
        return '成片正被别的程序占着，读不了，看不出查过没有'
    if got.get('output_sha256') != now:
        return '成片查过以后又改了，要重查'
    if decided.get('output_sha256') == now and decided.get('state') in ('用', '退回'):
        return '用户要用这一版' if decided['state'] == '用' else '用户退回了，照原片用'
    return '检查过了，等用户看' if got.get('passed') else f'检查没过（{len(got.get("problems", []))} 处）'


def auto(work, name):
    """软件自己合出来当素材用的那份（carry.py）。"""
    try:
        return bool(job_of(Path(work), name).get('auto'))
    except (OSError, ValueError, AttributeError, RecursionError):
        return False


def cmd_list(work):
    jobs = sorted(d for d in (Path(work) / HOME).glob('*') if d.is_dir() and (d / '活.json').is_file()) if (Path(work) / HOME).is_dir() else []
    jobs.sort(key=lambda d: int(d.name.split('_')[0]) if d.name.split('_')[0].isdecimal() else 0)
    state, changed, _ = kit_state(work)
    lines = [f'工具包：{"还没放" if state == "没有" else "和软件自带的一样" if state == "原样" else "这个项目改过"}。']
    lines += [f'- {d.name}：{"软件把前面几件码合在一起的底，不用管" if auto(work, d.name) else status(work, d)}' for d in jobs] or ['还没有后期活。']
    return '\n'.join(lines)


def run(args, ctx):
    work = ctx['work']
    if not args or args[0] in ('help', '-h', '--help'):
        return HELP
    if args[0] in ('kit', 'reset', 'new', 'check', 'list') and args[1:2] in (['help'], ['-h'], ['--help']):   # 「post new --help」是在看写法
        return HELP, 0
    try:
        action, rest = args[0], args[1:]
        if action == 'kit':
            return cmd_kit(work)
        if action == 'reset':
            return cmd_reset(work)
        if action == 'new':
            return cmd_new(work, rest)
        if action == 'check':
            return cmd_check(work, rest)
        if action == 'list':
            return cmd_list(work)
        if action in EASY:   # 一条命令的后期（防抖、抠像、打码、去水印、降噪）：在 easy.py
            from . import easy
            return easy.run(action, work, rest, sys.modules[__name__], ctx)
        if action in FOLLOW:   # 跟住：跟到的位置写成叠层片段的关键帧，交给 cut（follow.py）
            from . import follow
            return follow.run(work, rest, sys.modules[__name__], ctx)
        if action in TILE:   # 追踪拼贴：在 tile.py
            from . import tile
            return tile.run(action, work, rest, sys.modules[__name__], ctx)
        if action in AI_EASY:   # 要 AI 模型的（智能抠像、消除）：在 ai_easy.py，模型由软件自己准备
            from . import ai_easy
            return ai_easy.run(action, work, rest, sys.modules[__name__], ctx)
        return f'没有 post {action} 这个命令。\n{HELP}', 1
    except Bad as error:
        return scrub(error, work), 1
    except OSError as error:   # 文件只读、被别的程序占着、没有权限：说项目里的哪个位置，不带本机路径
        where = ''
        if getattr(error, 'filename', None):
            path, top = Path(os.path.abspath(error.filename)), Path(os.path.abspath(work))
            where = path.relative_to(top).as_posix() if path.is_relative_to(top) else path.name
        why = '没有权限，或者被别的程序（比如播放器）占着' if isinstance(error, PermissionError) else '读写出错'
        return f'{where or "要用的文件"} 打不开（{why}），这次没有做成。请用户关掉占着它的程序、看一下权限后再试。', 1


def scrub(text, work):
    """回给 AI 和用户的话里不带本机的完整路径：项目文件夹的前缀去掉、只留项目里的位置，用户目录名也抹掉。"""
    out = str(text)
    if work:
        root = Path(work)
        for base in {str(root), str(root.resolve()), os.path.abspath(root)}:
            for form in {base, base.replace('\\', '/'), base.replace('/', '\\'), base.replace('\\', '\\\\')}:   # 最后一种是报错文字里把路径写成 repr 的样子
                if form:
                    out = re.sub(re.escape(form) + r'[\\/]?', '', out, flags=re.I)
    out = re.sub(r'[A-Za-z]:[\\/]+Users[\\/]+[^\\/\s:*?"<>|]+', '~', out)
    return re.sub(r'(?<![\w.])/(?:Users|home)/[^/\s:*?"<>|]+', '~', out) if sys.platform == 'darwin' else out   # Mac 的用户目录
