"""post 追踪拼贴说的话：用法、先看素材的回话、做完的回话。数都是 tile_track.py、tile_look.py、tile_draw.py 算好的，这里只管说清楚。"""
import math
import re

from . import easy, tile_look

FEEL = {'锁头跟拍': '头稳稳钉在画面上，背景跟着跑，带一点手持的晃', '卡点翻镜': '跟着音乐的重拍，一下一下翻到镜子里的另一个自己身上',
        '万花筒': '人在正中间，四周是慢慢转的镜面花纹', '分身旋进': '从整面都是自己的墙，转着冲到跟前，最后再退回去', '原样': '这一段不加效果'}
HELP = f'''post 追踪拼贴 素材 --look：先看素材。回话直接给出几个人、人在哪、动得多不多、亮不亮、声音有没有重拍、前后分得出哪几段、四个模板各合不合适、大约要多久。不用自己抽帧看。
post 追踪拼贴 素材 [--style 模板 | --parts "秒 模板, 秒 模板"] [--power 0-10] [--pace 0-10] [--face 左|右|中间|第几个] [--zoom 倍数] [--from 秒] [--to 秒]
镜头自动跟着人的头走，画面挪开露出来的边用镜像翻过去的画面接上：没有黑边，不用打关键帧，声音、时长、画幅都不变。
先 --look，再照素材定用哪种、哪几段用、多重，跟用户说一句为什么和大约多久，然后做。用户指定了模板，就用用户指定的。四个模板：
  锁头跟拍：{FEEL['锁头跟拍']}。最百搭。
  卡点翻镜：{FEEL['卡点翻镜']}。要有清楚的重拍。
  万花筒：{FEEL['万花筒']}。人不怎么动也好看。
  分身旋进：{FEEL['分身旋进']}。放开头、副歌第一下，5 秒以上。
分段换模板：--parts "0 锁头跟拍, 12.4 卡点翻镜/8, 20 锁头跟拍"。秒按原片算，软件自己贴到最近的重拍或动作上，接过去的那半秒也管好。模板后面的 /力度/快慢 只管那一段；「原样」是那一段不加效果。整条最多三四段、两三种。
改一处只动一个数，别的照抄上次的命令（跟过的头记着，改了再做不用重跟）：
  再猛一点，--power 加 2 或 3（平常是 5），轻一点就减；快一点，--pace 加 2（平常是 5），慢一点就减；只要副歌，--parts "0 原样, 副歌起 卡点翻镜, 副歌止 原样"；
  跟左边那个人，--face 左（或者 --face 2，从左数第几个）；人大一点，--zoom 1.2。
跟的不是人脸（宠物、玩偶、戴面具的、一直背对镜头的）：--box x,y,w,h 按原尺寸的像素框住它，--at 写量框的那一秒（按原片的秒，不写就是开头）。量坐标用 look frames 素材 --at 秒 --ruler。
要打码、去水印的先在原片上做好，再拿那份 成片.mp4 来拼：拼完再打，镜子里倒着的脸盖不全。
整段没有人时不做、直接说；人走出画面的那几秒镜头慢慢退回整幅画面。做完自动跑软件检查，回话给放进时间线的命令。原片不动。'''
BOX = '就用 --box x,y,w,h 框住它、--at 写量框的那一秒再做一次（量坐标用 look frames 素材 --at 秒 --ruler）。'
NO_FACE = ('这一段从头到尾都没认出人脸，没有做。画面里要是有人（一直背对镜头、戴着面具、脸太小太暗），或者想跟着宠物、玩偶、车走，' + BOX
           + '真没有人（风景、空镜、录屏），就跟用户直说这个效果不合适：它靠跟着一个主角走才好看。请他换一段有人的，或者改做转场、慢放。')
NO_FACE_HIDDEN = '这份是遮过的成片，脸盖住了认不出来，没遮的那一份又找不到了（被删掉、挪走或者换过），没有做。要跟里面的人，' + BOX.replace('它', '他的头')


def under_mask(masks, over):
    """底下打过码、上面又隔着别的后期：认不出头，多半是脸被码盖着，不是没有人。"""
    return (f'没认出人脸，没有做。不一定是没有人：这份素材底下打过码（{"、".join(masks)}），脸可能是被码盖住了；码上面又隔着 {"、".join(over)}，没法到没遮的那一份上去认头。'
            f'怎么做：直接拿打过码的那份来拼（post 追踪拼贴 后期/{masks[0]}/成片.mp4，这样认得出头，码也还在）；{"、".join(over)} 也要留着的，次序换一下，先在没打码的那份上做它，再打码，最后拿打过码的那份来拼。'
            '两样都不行，' + BOX.replace('它', '他的头'))


def back(file):
    """用户不要了怎么退。file 是这次用的那份素材：打过码的就换回打过码的，不能换成没遮的原片。"""
    return (f'声音、时长、画幅和这次用的素材一样，素材没动。用户不要了：是用 cut swap 换上去的，紧接着 cut undo 就行，后面又改过别的就 cut swap 换回这次用的 {quoted([file])}；'
            '用户在后期页点过「用这一版」的，请他在后期页点退回。')


def quoted(words):
    return ' '.join(w if re.fullmatch(r'[^\s"]+', w) else '"' + w + '"' for w in words)


def command(a, parts, power, pace, start):
    """这一次的完整命令：成员照着它改一处再做。"""
    out = ['post', '追踪拼贴', a.source]
    if len(parts) > 1:
        def tail(p):
            return '' if (p['power'], p['pace']) == (power, pace) else f'/{p["power"]:g}' + ('' if p['pace'] == pace else f'/{p["pace"]:g}')
        out += ['--parts', ', '.join(f'{start + p["at"]:.2f} {p["style"]}{tail(p)}' for p in parts)]
    else:
        out += ['--style', parts[0]['style']]
    out += ['--power', f'{power:g}', '--pace', f'{pace:g}']
    for key, value in (('--face', a.face), ('--box', a.box), ('--at', a.at), ('--zoom', a.zoom if a.zoom != '1' else ''), ('--from', a.start), ('--to', a.end)):
        out += [key, value] if value != '' else []
    return quoted(out)


def long_word(sec):
    sec *= 1.25
    return '不到一分钟' if sec < 50 else f' {math.ceil(sec / 60)} 分钟左右'


def who_words(said):
    if said['people'] < 2:
        return ''
    return f'画面里同时有 {said["people"]} 个人，跟的是{said["side"] or "戏份最多的那个"}。不是要跟的人就加 --face 左、--face 右，或者 --face 第几个（从左数）再做一次。'


def look(np, got, a, start, fps, size, price):
    """先看素材的回话。price 算某几段在这台电脑上要多少秒。"""
    route, heard, box = got['route'], got['heard'], bool(a.box)
    f = tile_look.facts(np, route, heard, fps, *size)
    lines, bad = tile_look.words(f, heard, start, box), tile_look.troubles(f, box)
    if bad:
        lines.append('这份素材不太合适，先跟用户直说：' + ''.join(bad))
    lines.append('四个模板在这份素材上：\n' + '\n'.join(f'  {name}：{word}' for name, word in tile_look.fits(f)))
    if who_words(route['said']) and not box:
        lines.append(who_words(route['said']))
    most = max(price([dict(at=0.0, style=s, power=5, pace=5)]) for s in ('锁头跟拍', '卡点翻镜'))
    lines.append(f'这台电脑上做一条{long_word(most)}，动手前先告诉用户。')
    lines.append(('接下来：先把上面那句不合适和更合适的做法告诉用户，用户说还要做再做。' if bad else '接下来：照这些事实定用哪种、分不分段、多重，跟用户说一句为什么这么定，然后直接做。') +
                 f'整条一种：post 追踪拼贴 {quoted([a.source])} --style 模板；分段：--parts "0 锁头跟拍, 秒 卡点翻镜/8"。只在前后不一样的地方换，换得太碎就乱了。')
    return '\n'.join(lines)


def made(got, parts, plan, a, start, fps, by_ear, moved):
    """做成了什么样：哪几段用了什么、跟住多少、哪几秒人不在、甩了几下。"""
    route = got['route']
    how, said = route['how'], route['said']
    times = lambda ks: easy.seconds_text(ks, start, fps, most=6)   # noqa: E731
    feel = FEEL[parts[0]['style']] if by_ear else FEEL[parts[0]['style']].replace('音乐的重拍', '人的动作')
    lines = [f'整条「{parts[0]["style"]}」：{feel}。' if len(parts) == 1 else f'分了 {len(parts)} 段：开头是{parts[0]["style"]}，' + '，'.join(moved) + '。',
             f'跟的是 --box 框住的那一块，{len(how)} 帧里跟住 {len(how) - how.count("n")} 帧。' if a.box else
             f'{len(how)} 帧里 {how.count("f")} 帧直接认到脸，{how.count("c")} 帧（转身、被挡、甩头）按头上的花纹和前后接上。']
    if got['under'] and got['under'] != '找不到':
        lines.append('素材是遮过的那份，画面用的就是它，遮住的地方没动；头是到没遮的那份上认的。')
    if who_words(said) and not a.box:
        lines.append(who_words(said))
    lack = {i for s, e in said.get('lack') or [] for i in range(s, e)}
    if lack:
        lines.append(f'{times(lack)}那{"几" if len(said["lack"]) > 1 else ""}个镜头里没有你说的那个人（--face {a.face}），用的是整幅原画面。')
    gone, back = [i for i, c in enumerate(how) if c == 'n' and i not in lack], how[-1] != 'n'
    if gone and a.box:
        lines.append(f'{times(gone)}没跟住框里那一块（被挡住、出了画面，或者不在同一个镜头里），用的是整幅原画面。'
                     '框着跟的东西跟丢以后不会自己接回来：后面还要跟的，把那几秒分出来另做一件，--at 写它重新露出来以后的那一秒，框重新量。')
    elif gone and got['under'] == '找不到':
        lines.append(f'{times(gone)}没认出脸：素材是遮过的，没遮的那一份找不到了，盖着的脸认不出来。这几秒用的是整幅画面；要跟就用 --box 框住他的头。')
    elif gone and got.get('masks'):
        lines.append(f'{times(gone)}没认出脸：这份素材底下打过码（{"、".join(got["masks"])}），上面又隔着别的后期，脸可能是被码盖住了，这几秒用的是整幅画面。要跟就直接拿打过码的那份来拼。')
    elif gone:
        lines.append(f'{times(gone)}人不在画面里（走出去了，或者完全看不出头在哪），这几秒镜头慢慢退回整幅画面{"，回来再接上" if back else ""}。')
    if any(p['style'] == '卡点翻镜' for p in parts):
        hops = [h[0] for p in plan.parts for h in p['hops']]
        why = '对着音乐的重拍。' if by_ear else {'没有声音': '这段没有声音', '没有节奏': '这段声音听不出节奏（说话、环境声这类）', '太短': '这一段太短，听不准有没有节奏'}.get(got['heard']['kind'], '这段听得出的重拍不到两下') + '，挑的是人动得最猛的那几下。'
        lines.append(f'甩了 {len(hops)} 下：第 {"、".join(f"{start + b:.2f}" for b in hops[:12])}{" 等" if len(hops) > 12 else ""} 秒，{why}' if hops else
                     '卡点翻镜那一段一下也没甩：太短，或者里面没有重拍也没有大动作，看着就是锁住头。换一种，或者把那一段放长一点。')
    if route['note']:
        lines.append(route['note'])
    return lines
