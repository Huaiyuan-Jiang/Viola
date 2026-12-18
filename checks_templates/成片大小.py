"""示例检查：成片文件不比原素材大太多。

量得出来的：每份成片和项目里的素材各自「每分钟大约多少 MB」（文件大小除以时长；MB 和电脑里显示的一样，按 1024×1024 字节算）。
按每分钟比，剪短了的成片也能和整段素材比。成片每分钟超过素材的 3 倍、又超过这个清晰度平常大小的一半以上（读不出画面大小时
按每分钟 20 MB），才算太大：
- 3 倍：成片的画质不会比素材好。重新导出时换成更通用的画面格式（比如手机拍的 H.265 转成 H.264），同样的画质大约要大一倍，
  加了字幕、特效也会再大一些，3 倍以内都说得通；再大多半是导出时码率设得太高，要抓到。
- 这个清晰度平常的大小：按成片自己的画面大小和帧率，用平常导出的码率算（720p 约 5 Mbps，1080p 约 8，4K 约 35，中间按像素数插，
  每秒 40 帧以上的多一半），多出一半以内都不算大。素材本来就压得很小（电脑录屏，在聊天软件里传过，每分钟只有两三 MB）时，
  照素材的码率导出竖屏、推近这类成片会糊得看不清字，按平常的码率导出又是素材的十几倍，这时不算大。
  用照片做的相册片也一样：照片不算素材，唯一的一段小视频不能把正常的成片判成太大。
- 每分钟 20 MB（约 2.8 Mbps）：画面很小、或读不出画面大小时的底线。
素材怎么认：项目文件夹里这次没改到的视频（名字以点开头的文件夹不进，比如 .creator），有画面、至少 3 秒长。这个项目以前的活做出来的文件
不当素材，不管名字像不像：软件在输入里给的 earlier 就是它们（以前的活做出来、现在还在的文件的完整路径，这件活自己做的不在里面）。不然上一件活
拿别的素材做的成片会被当成素材来比，用户看不懂为什么拿它比。再按名字认以前交过的成片，老版本的软件不给 earlier、
或者以前的成片被挪过、改过名字时靠它兜底：和这份成片同名（在别的文件夹里）的；名字里带单独的版本号（_v1、_v2，放在中间也算，
比如「码头_短版_v2_手机版」），名字的第一段又和这份成片的一样的（「码头_短版_手机版_v1」「码头_短版_白字_v3」对「码头_短版_v4」）。名字里没有版本号的是用户放进来的
素材，名字再像也当素材（「码头」对「码头_短版_v1」）；第一段要整段一样（「码头7_v1」不是「码头_v3」以前的成片）。
几份素材里，名字的第一段和成片的一样的先拿来比（「灯塔」对「灯塔_手机版_白字_降噪_v2」）：成片多半是它做的，用户一看就明白为什么
拿它比；换成每分钟最大的另一份素材，用户就看不懂为什么拿它比。名字对得上的有几份时，按其中每分钟最大的那份比；一份都对不上时，
按所有素材里每分钟最大的那份比：宁可放过，也不误判。一份可比的素材都没有时不查，在证据里写明。剪映草稿文件夹里保留的原始素材不按成片查；用户自己放进来的草稿里的素材
可以拿来当素材比，以前的活做草稿时复制进去的在 earlier 里，不当素材（原来那份还在项目里）。
给用户看的（原因和证据的 value）只说成片多大、按一样长算素材和同样清晰度的视频平常多大，用户一眼看得懂；每分钟多少 MB、几倍、
画面大小和帧率写进证据的 measured，只发给成员。哪些文件没当素材、草稿里的素材没查，用户用不上，不写。
量不出来的：哪个文件真是素材，项目里没有记。软件不知道是以前的活做出来的成片（用户从别处拷进来的，老版本的软件，被挪过、改过名字的），
名字又认不出来时（「集市_白字_v1」对「码头_白字_v2」），会被当成素材。成片名字的第一段和它用的素材对不上时（素材叫「原片」，成片叫「精华」），
不知道成片是哪份素材做的，只能按每分钟最大的那份比，用户可能看不出为什么拿它比。画质好不好要人看。"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ff as ff  # noqa: E402

RATIO = 3.0          # 成片每分钟最多是素材的几倍
FLOOR = 20.0         # 每分钟多少 MB 以内的成片都不算大
USUAL = ((1280 * 720, 5.0), (1920 * 1080, 8.0), (3840 * 2160, 35.0))   # 这么多像素的画面（每秒 40 帧以内）平常导出的码率，Mbps
ROOM = 1.5           # 比这个清晰度平常的大多少以内不算大
SHORTEST = 3.0       # 素材至少几秒长才拿来比
MOST = 60            # 最多看几份素材，从文件大的看起
WALK_MOST = 20000    # 项目里最多翻多少个文件
MB = 1024 * 1024
VIDEOS = ('.mp4', '.m4v', '.mov', '.mkv', '.avi', '.webm', '.flv', '.wmv', '.mts', '.m2ts', '.ts', '.3gp', '.mpg', '.mpeg')
VERSION = re.compile(r'(?<![A-Za-z0-9])v\d+(?![A-Za-z0-9])', re.IGNORECASE)   # 单独的版本号：「码头_v2」「clip v3」「短版v1」「_v2_手机版」；「rev2」「1v1」「v2a」不算
given, out = ff.start()
if not ff.pieces(given):   # 只做了剪映草稿：交来的都是草稿里的素材，记成已跳过
    ff.skip(out)
problems, evidence = [], []


def facts(path):
    """(时长秒数或 None, 有没有画面, ffprobe 跑完的结果, 第一条画面的 (宽, 高, 帧率)，读不出来的是 None)。封面图不算画面。"""
    done = ff.tool(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,width,height,avg_frame_rate:stream_disposition=attached_pic',
                    '-of', 'json', path], 120)
    try:
        said = json.loads(ff.words(done.stdout) or '{}') if not done.returncode else {}
        streams = [s for s in said.get('streams') or [] if isinstance(s, dict)]
        seconds = ff._number((said.get('format') or {}).get('duration'))
    except (ValueError, AttributeError, TypeError):
        streams, seconds = [], None
    pictures = [s for s in streams if s.get('codec_type') == 'video' and not (isinstance(s.get('disposition'), dict) and s['disposition'].get('attached_pic'))]
    first = pictures[0] if pictures else {}
    return seconds, bool(pictures), done, tuple(ff._number(first.get(k)) for k in ('width', 'height', 'avg_frame_rate'))


def usual(width, height, fps):
    """这样清晰度、帧率的视频平常导出每分钟大约多少 MB；读不出画面大小是 None。像素数在 USUAL 两档之间按直线插，
    比 720p 小的按像素数等比往下，比 4K 大的按像素数等比往上；每秒 40 帧以上的多一半。"""
    if not (width and height):
        return None
    pixels, points = width * height, ((0, 0.0), *USUAL)
    found = next((r0 + (r1 - r0) * (pixels - p0) / (p1 - p0) for (p0, r0), (p1, r1) in zip(points, points[1:]) if pixels <= p1), None)
    mbps = (found if found is not None else USUAL[-1][1] * pixels / USUAL[-1][0]) * (1.5 if fps and fps > 40 else 1.0)
    return mbps * 1e6 / 8 * 60 / MB


def show(mb):
    return f'{mb:.1f}' if mb < 10 else f'{mb:.0f}'


def parts(stem):
    """名字去掉版本号以后，按空格、_、.、- 切开的几段，统一大小写：「灯塔_短版_v3_白字」是 灯塔、短版、白字。"""
    return [p for p in re.split(r'[ _.\-]+', VERSION.sub(' ', stem).casefold()) if p]


def earlier(other, film):
    """other 是不是以前交过的成片：和 film 同名（在别的文件夹里）；或者名字里带版本号、第一段和 film 的一样。见最上面的「素材怎么认」。"""
    a, b = (os.path.splitext(os.path.basename(p))[0] for p in (other, film))
    if a.casefold() == b.casefold():
        return True
    if not VERSION.search(a):   # 没有版本号：用户放进来的素材
        return False
    x, y = parts(a), parts(b)
    return bool(x and y) and x[0] == y[0]


def first(path):
    """名字去掉版本号以后的第一段（见 parts），没有是空串：「灯塔_手机版_v2.mp4」是 灯塔。"""
    found = parts(os.path.splitext(os.path.basename(path))[0])
    return found[0] if found else ''


def linked(path):
    if os.path.islink(path):
        return True
    isjunction = getattr(os.path, 'isjunction', None)   # Python 3.11 没有：联接就看有没有「挂载点」这种重解析标记
    if isjunction:
        return bool(isjunction(path))
    try:
        return getattr(os.lstat(path), 'st_reparse_tag', 0) == 0xA0000003
    except OSError:
        return False


def candidates(work, mine):
    """项目里的视频，mine 里的（这件活交的、以前的活做出来的）不算，文件大的在前。不进名字以点开头的文件夹，不跟链接。"""
    found, seen = [], 0
    for here, dirs, files in os.walk(work):
        dirs[:] = sorted(d for d in dirs if not d.startswith('.') and d != '__pycache__' and not linked(os.path.join(here, d)))
        for f in files:
            seen += 1
            full = os.path.join(here, f)
            if f.lower().endswith(VIDEOS) and os.path.normcase(os.path.abspath(full)) not in mine:
                try:
                    found.append((os.path.getsize(full), full))
                except OSError:
                    continue
        if seen > WALK_MOST:
            break
    return [p for _, p in sorted(found, key=lambda x: -x[0])], seen > WALK_MOST


kept = [p for p in given['files'] if ff.in_draft(p, given['work'])]
mine = {os.path.normcase(os.path.abspath(p)) for p in given['files']}
before = {os.path.normcase(os.path.abspath(os.path.join(given['work'], p))) for p in given.get('earlier') or [] if isinstance(p, str)}   # 以前的活做出来的；老版本的软件不给
measured = []   # (成片, 每分钟 MB, 共多少 MB, 秒, 画面的 (宽, 高, 帧率))
for path in given['files']:
    if path in kept:
        continue
    name = os.path.basename(path)
    broken = ff.bad_file(path)
    if broken:
        problems.append(broken)
        continue
    seconds, _, done, picture = facts(path)
    if seconds is None:
        said = ff.words(done.stderr)
        if done.returncode and not ff.unreadable(said):
            sys.exit(f'{name} 的长度量不出来：{said[-300:]}')
        problems.append(f'{name} 读不出长度，文件可能没写完或已经损坏')
        continue
    size = os.path.getsize(path) / MB
    measured.append((path, size / (seconds / 60), size, seconds, picture))

references, more, cut_short = [], 0, False
if measured:
    pool, cut_short = candidates(given['work'], mine | before)
    more = max(0, len(pool) - MOST)
    for path in pool[:MOST]:
        seconds, picture, _, _ = facts(path)
        size = os.path.getsize(path) / MB if os.path.isfile(path) else 0
        if seconds and picture and seconds >= SHORTEST and size:
            references.append((path, size / (seconds / 60)))

for path, rate, size, seconds, (width, height, fps) in measured:
    name = os.path.basename(path)
    usable = [(p, r) for p, r in references if not earlier(p, path)]
    normal = usual(width, height, fps)
    as_long = lambda per_minute: show(per_minute * seconds / 60)   # noqa: E731  每分钟这么多 MB 的视频，和这份成片一样长时有多大
    rated = (f'{width:.0f}×{height:.0f}、每秒 {fps or 0:.0f} 帧的视频平常每分钟约 {show(normal)} MB（超过它的 {ROOM:g} 倍算大）' if normal
             else f'读不出画面大小，每分钟 {FLOOR:g} MB 以内不算大')
    if not usable:
        evidence.append(dict(label=f'{name} 的大小', value=f'{show(size)} MB，项目里没找到能拿来比的素材，这次没查',
                             measured=f'每分钟约 {show(rate)} MB（{seconds:.1f} 秒）；没有可比的素材（这次没改到、有画面、至少 {SHORTEST:g} 秒长的视频）'))
        continue
    same = [(p, r) for p, r in usable if first(p) and first(p) == first(path)]   # 名字第一段和成片一样的素材：成片多半是它做的，先和它比
    source, source_rate = max(same or usable, key=lambda x: x[1])
    shown = os.path.basename(source)
    compared = f'按一样长算，素材 {shown} 约 {as_long(source_rate)} MB' + (f'，同样清晰度的视频平常约 {as_long(normal)} MB' if normal else '')
    big = rate > max(RATIO * source_rate, FLOOR, ROOM * normal if normal else 0)
    evidence.append(dict(label=f'{name} 的大小', value=f'{show(size)} MB，' + ('太大了' if big else f'不算大（{compared}）'),
                         measured=f'每分钟约 {show(rate)} MB（{seconds:.1f} 秒），是素材 {shown} 每分钟约 {show(source_rate)} MB 的 {rate / source_rate:.1f} 倍'
                                  f'（超过 {RATIO:g} 倍算大）；{rated}'))
    if big:
        problems.append(f'{name} 文件比该有的大很多，上传、发送都会慢，画质也不会因此更好（成片 {show(size)} MB，{compared}）')
if more or cut_short:
    evidence.append(dict(label='素材太多', text=f'项目里的视频太多，只看了文件最大的 {MOST} 份' + ('，文件夹也没有翻完' if cut_short else '') + '。'))
evidence.append(dict(label='没量的', text='画质好不好，要人看。'))
ff.finish(out, problems, evidence)
