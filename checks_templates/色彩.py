"""示例检查：交付视频的 BT.709 色彩标签和 TV 范围。

量得出来的：画面流有没有写色彩空间、传输特性、原色（都要 bt709）和范围（要 tv）；没写的播放器和平台会自己猜，同一条片子
在手机、电脑、剪映里颜色不一样。另外抽前 120 秒的关键帧量亮度（signalstats），超出 TV 范围（8 位 16 到 235）的关键帧
超过一成时报出来：全范围的画面标成 TV 范围，暗部会死黑、亮部会死白。
画面标着 HDR（传输特性 arib-std-b67 也就是 HLG，或 smpte2084 也就是 PQ；手机常默认这样拍）时单独说：要先转成普通画面，
不能只把标签改成 bt709，那样画面里存的还是 HDR 的数值，普通屏幕上发灰发淡。
量不出来的：颜色好不好看、调色对不对，要人看。
给用户看的只说颜色格式写没写明、是不是常见的那种，明暗在不在标准范围里（检查页上的「色彩空间 bt709，传输特性 bt709」
「关键帧亮度 3 帧，最暗 14，最亮 237，超出 16 到 235 的 0 帧」用户看不懂）；标签原样和亮度的数写进证据的 measured，只发给成员。
剪映草稿里复制的原片是草稿的素材，不查（手机原片常是 HDR、没写颜色格式，那是素材本来的样子）。"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ff as ff  # noqa: E402

WANT = dict(color_space='bt709', color_transfer='bt709', color_primaries='bt709', color_range='tv')
NAMES = dict(color_space='色彩空间', color_transfer='传输特性', color_primaries='原色', color_range='范围')
LOW, HIGH, SLACK = 16, 235, 4     # 8 位的 TV 范围和容差；10 位按 4 倍算
OUT_SHARE = 0.10                  # 超出范围的关键帧占多少算有问题
HDR = ('arib-std-b67', 'smpte2084')   # HLG、PQ
given, out = ff.start()
if not ff.pieces(given):   # 只做了剪映草稿：交来的都是草稿里的素材，记成已跳过
    ff.skip(out)
problems, evidence = [], []
readings = ff.Readings()
for path in given['files']:
    if ff.in_draft(path, given['work']):   # 剪映草稿里复制的原片、原始录音是草稿的素材，不是成片（草稿旁边的成片照样查）
        continue
    name = os.path.basename(path)
    broken = ff.bad_file(path)
    if broken:
        problems.append(broken)
        continue
    info = readings.attempt(f'{name} 读不出画面', ff.video_stream, path)
    if info is None:
        continue
    done = readings.attempt(f'{name} 读不出画面信息', ff.tool, ['ffprobe', '-v', 'error', '-select_streams', info['pick'], '-show_entries',
                    'stream=color_space,color_transfer,color_primaries,color_range,pix_fmt', '-of', 'json', path], 120)
    if done is None:
        continue
    said = ff.words(done.stderr)
    if done.returncode:
        if ff.unreadable(said):
            problems.append(f'{name} 读不了，文件可能没写完或已经损坏')
            continue
        readings.miss(f'{name} 读不出画面信息')
        continue
    try:
        stream = (json.loads(ff.words(done.stdout) or '{}').get('streams') or [{}])[0]
    except (ValueError, AttributeError, IndexError):
        readings.miss(f'{name} 读不出画面信息')
        continue
    if not stream:
        problems.append(f'{name} 里没有画面')
        continue
    readings.checked += 1
    tags = {k: str(stream.get(k) or 'unknown') for k in WANT}
    missing = [NAMES[k] for k, v in tags.items() if v == 'unknown']
    wrong = [f'{NAMES[k]}是 {v}，要 {WANT[k]}' for k, v in tags.items() if v not in ('unknown', WANT[k])]
    if tags['color_transfer'] in HDR:   # 只改标签会发灰：这时不说「标的不是最常见的那种」，免得照着只改标签
        problems.append(f'{name} 是 HDR 画面（手机常这样拍），不支持 HDR 的屏幕上放出来会发灰发淡，要先把画面转成普通画面再导出，只改颜色标签不行')
        missing = wrong = []
    told = '；'.join(['是 HDR 画面'] * (tags['color_transfer'] in HDR) + ['没写明'] * bool(missing) + ['不是常见的那种'] * bool(wrong)) or '写明了常见的那种'
    evidence.append(dict(label=f'{name} 的颜色格式', value=told, measured='，'.join(f'{NAMES[k]} {v}' for k, v in tags.items())))
    if missing:
        problems.append(f'{name} 没标明颜色格式，换手机、电脑或平台播放，颜色可能不一样')   # 缺哪几项在证据里：用户读的原因不摆标签名
    if wrong:
        problems.append(f'{name} 标的颜色格式不是最常见的那种，有的手机、平台放出来颜色会偏')
    bits = re.search(r'(?:p|gray|gbrap?|p0)(9|10|12|14|16)(?:le|be)?$', str(stream.get('pix_fmt') or ''))
    scale = 1 << (int(bits[1]) - 8) if bits else 1
    done = readings.attempt(f'{name} 没量出亮度范围', ff.tool, ['ffmpeg', '-hide_banner', '-nostats', '-skip_frame', 'nokey', '-t', '120', '-i', path, '-map', f'0:{info["pick"]}',
                    '-vf', 'signalstats,metadata=print', '-f', 'null', '-'], 300)
    if done is None:
        continue
    said = ff.words(done.stderr)
    lows = [int(v) for v in re.findall(r'lavfi\.signalstats\.YMIN=(\d+)', said)]
    highs = [int(v) for v in re.findall(r'lavfi\.signalstats\.YMAX=(\d+)', said)]
    if done.returncode or not lows or len(lows) != len(highs):
        readings.miss(f'{name} 没量出亮度范围')
        continue
    readings.checked += len(lows)
    lo, hi = (LOW - SLACK) * scale, (HIGH + SLACK) * scale
    outside = sum(a < lo or b > hi for a, b in zip(lows, highs))
    bright = f'抽看了 {len(lows)} 个画面，' + ('都在标准范围里' if not outside else f'{outside} 个超出标准范围' + ('' if outside > OUT_SHARE * len(lows) else '，不多，不算问题'))
    evidence.append(dict(label=f'{name} 的明暗', value=bright, measured=f'关键帧 {len(lows)} 帧，最暗 {min(lows)}，最亮 {max(highs)}，超出 {LOW * scale} 到 {HIGH * scale} 的 {outside} 帧'
                                                                       + ('（超过一成，多半是全范围的画面没转换）' if outside > OUT_SHARE * len(lows) else '')))
    if outside > OUT_SHARE * len(lows):
        problems.append(f'{name} 的画面明暗超出了标准范围，放出来暗处会一片死黑、亮处一片死白')
evidence.append(dict(label='没量的', text='颜色好不好看、调色对不对，要人看。明暗只抽看了前两分钟里的一些画面。'))
ff.finish(out, problems, evidence, readings)
