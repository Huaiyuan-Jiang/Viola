"""示例检查：成片要在手机、电脑和各个平台上都能直接打开播放。

量得出来的：
- 文件的封装，核对实际格式和扩展名：mp4、m4v、mov 都行；mkv、webm、avi、flv 这些很多手机和一些平台打不开。
- 画面的格式：H.264 或 H.265（ffprobe 叫 h264、hevc）；ProRes、VP9、AV1、MPEG-4 这些很多手机放不出来。
- 画面存颜色的方式：8 位 4:2:0（yuv420p；手机、相机常写成的 yuvj420p 也算）。10 位、4:2:2、4:4:4 很多手机放不顺或放不出来。
- 是不是 HDR 画面（传输特性 arib-std-b67 也就是 HLG，或 smpte2084 也就是 PQ；手机常默认这样拍）：不支持 HDR 的手机、电脑和平台放出来发灰发淡。
  这时只说 HDR、不另说 10 位：只把 10 位改成 8 位或只改颜色标签，画面里存的还是 HDR 的数值，照样发灰发淡，要先转成普通画面。
- H.265 存进 mp4、mov 时的标记：标成 hev1 时苹果手机和 Mac 自带的播放器放不出来，要标成 hvc1。
- 声音的格式：AAC，MP3 也行；PCM、Opus、FLAC、AC-3 这些很多手机放不出声。没有声音不算错，写进证据里。
封面图不算画面。只看第一条真正的画面和第一条声音，播放器默认放的就是它们。
剪映草稿文件夹里保留的原始素材不是成片，不查。
量不出来的：某一台手机、某一个平台到底放不放得出来，要真放一遍才知道；这里只认最通用的那几种。
文件是空的、没写完或损坏，打回给成员；量的程序自己出错才算检查坏了。
给用户看的只说各处能不能直接放（检查页上的「画面 H.264（yuv420p），声音 AAC」用户看不懂）；
现在是哪种格式写进证据的 measured，只发给成员。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ff as ff  # noqa: E402

BOXES = ('.mp4', '.m4v', '.mov')                  # 手机、电脑、平台都认的封装
PICTURES = dict(h264='H.264', hevc='H.265')      # 都认的画面格式
COLOURS = ('yuv420p', 'yuvj420p', 'nv12')        # 8 位 4:2:0
SOUNDS = dict(aac='AAC', mp3='MP3')              # 都认的声音格式
HDR = ('arib-std-b67', 'smpte2084')              # HLG、PQ：手机拍的 HDR
given, out = ff.start()
if not ff.pieces(given):   # 只做了剪映草稿：交来的都是草稿里的素材，记成已跳过
    ff.skip(out)
problems, evidence = [], []


def streams(path):
    """文件里每一条流（dict）；文件本身读不了（没写完、损坏）是 None。"""
    done = ff.tool(['ffprobe', '-v', 'error', '-show_entries',
                    'stream=index,codec_type,codec_name,codec_tag_string,pix_fmt,color_transfer:stream_disposition=attached_pic:format=format_name', '-of', 'json', path], 120)
    said = ff.words(done.stderr)
    if done.returncode:
        if ff.unreadable(said):
            return None
        sys.exit(f'{os.path.basename(path)} 的格式量不出来：{said[-300:]}')
    try:
        data = json.loads(ff.words(done.stdout) or '{}')
        found = data.get('streams') or []
        formats = str((data.get('format') or {}).get('format_name') or '').split(',')
    except (ValueError, AttributeError):
        sys.exit(f'{os.path.basename(path)} 的格式读不懂：{ff.words(done.stdout)[:200]}')
    return [s for s in found if isinstance(s, dict)], formats


def cover(stream):
    """封面图：mp4 里的封面也记成一条画面流，不算成片的画面。"""
    return isinstance(stream.get('disposition'), dict) and bool(stream['disposition'].get('attached_pic'))


kept = [p for p in given['files'] if ff.in_draft(p, given['work'])]
readings = ff.Readings()
readings.failed = 0
for path in given['files']:
    if path in kept:
        continue
    name, box = os.path.basename(path), os.path.splitext(path)[1].lower()
    broken = ff.bad_file(path)
    if broken:
        readings.checked += 1
        readings.failed += 1
        problems.append(broken)
        continue
    try:
        found = streams(path)
    except (SystemExit, OSError, ValueError, TypeError):
        readings.miss(f'{name} 没读出播放格式')
        continue
    readings.checked += 1
    if found is None:
        readings.failed += 1
        problems.append(f'{name} 读不了，文件可能没写完或已经损坏')
        continue
    found, formats = found
    picture = next((s for s in found if s.get('codec_type') == 'video' and not cover(s)), None)
    sound = next((s for s in found if s.get('codec_type') == 'audio'), None)
    shown, before = [box[1:]], len(problems)
    if box not in BOXES:
        problems.append(f'{name} 是 {box[1:]} 文件，很多手机和一些平台打不开，要存成 mp4')
    elif not any(formats):
        readings.miss(f'{name} 没读出实际封装格式')
    elif not set(formats).intersection(('mov', 'mp4', 'm4v')):
        problems.append(f'{name} 的内容和文件后缀不符，请重新封装成 mp4。')
        shown.append(formats[0])
    if picture is None:
        problems.append(f'{name} 里没有画面，只有声音')
    else:
        codec, colour, mark = (str(picture.get(k) or '') for k in ('codec_name', 'pix_fmt', 'codec_tag_string'))
        hdr = str(picture.get('color_transfer') or '') in HDR
        shown.append(f'画面 {PICTURES.get(codec, codec or "认不出")}（{colour or "认不出"}' + (f'，标记 {mark}' if codec == 'hevc' else '') + (f'，HDR {picture["color_transfer"]}' if hdr else '') + '）')
        if codec not in PICTURES:
            problems.append(f'{name} 的画面格式很多手机和平台放不出来')   # 现在是什么、要什么在证据和改法里：用户读的原因不摆格式名
        if hdr:
            problems.append(f'{name} 是 HDR 画面（手机常这样拍），不支持 HDR 的手机、电脑和平台放出来会发灰发淡，要先转成普通画面')
        elif colour not in COLOURS:
            problems.append(f'{name} 的画面存颜色的方式比较少见，很多手机放不顺或放不出来')
        if codec == 'hevc' and box in BOXES and mark.lower() == 'hev1':
            problems.append(f'{name} 在苹果手机和 Mac 上可能放不出来')
    if sound is None:
        shown.append('没有声音')
    else:
        heard = str(sound.get('codec_name') or '')
        shown.append(f'声音 {SOUNDS.get(heard, heard or "认不出")}')
        if heard not in SOUNDS:
            problems.append(f'{name} 的声音格式很多手机放不出声')
    readings.failed += int(len(problems) > before)
    evidence.append(dict(label=f'{name} 的格式', value=('有的手机、电脑或平台放不了' if len(problems) > before else '手机、电脑和各平台都能直接放' if any(formats) else '没读出封装格式')
                         + ('，这个文件没有声音' if sound is None else ''), measured='，'.join(shown)))
evidence.append(dict(label='没量的', text='某一台手机、某一个平台到底放不放得出来，要真放一遍才知道；这里只认最通用的几种格式。'))
ff.finish(out, problems, evidence, readings)
