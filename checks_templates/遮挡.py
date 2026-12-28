"""示例检查：字幕压没压住人脸。

字幕的时刻：有这条成片的 .srt 时按它每一句的中间（先找成片旁边 字幕/ 里同名的，烧进画面的成片字幕文件放在那里；再找成片旁边同名的）；没有时按整片都有底部字幕算，均匀抽。每个时刻抽一帧（宽 640），用 OpenCV
自带的正脸模型找脸；脸有三成以上的高度落进画面底部的字幕区（默认下 25%），就报那一秒。没装 OpenCV 时这条检查量不了。
量不出来的：侧脸、背影、很小的脸认不出；字幕实际在哪、多高，不读画面上的字，只按字幕区算。
剪映草稿里复制的原片是草稿的素材，不查（它旁边没有字幕文件，会被当成整片都有字幕）。"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ff as ff  # noqa: E402

BAND = 0.25          # 底部字幕区占画面高度的比例
COVER = 0.30         # 脸有多少高度落进字幕区算被压住
SAMPLES = 24         # 每条片子最多抽几帧
WIDTH = 640
given, out = ff.start()
if not ff.pieces(given):   # 只做了剪映草稿：交来的都是草稿里的素材，记成已跳过
    ff.skip(out)
problems, evidence = [], []
CUE = re.compile(r'(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)')


def seconds(h, m, s, ms):
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 10 ** len(ms)


def moments(video, total):
    """(要看的时刻, 字幕从哪来)。"""
    folder, stem = os.path.split(os.path.splitext(video)[0])
    srt = next((p for p in (os.path.join(folder, '字幕', stem + '.srt'), os.path.join(folder, stem + '.srt')) if os.path.isfile(p)), None)
    if srt:
        with open(srt, encoding='utf-8-sig', errors='replace') as f:
            cues = [(seconds(*m.groups()[:4]) + seconds(*m.groups()[4:])) / 2 for m in CUE.finditer(f.read())]
        cues = [t for t in cues if 0 <= t < total]
        if cues:
            step = max(1, (len(cues) + SAMPLES - 1) // SAMPLES)
            return cues[::step][:SAMPLES], os.path.basename(srt)
    count = max(1, min(SAMPLES, int(total // 2)))
    return [total * (i + 0.5) / count for i in range(count)], '' if srt else None


readings = ff.Readings()
readings.failed = 0
for video in given['files']:
    if ff.in_draft(video, given['work']):   # 剪映草稿里复制的原片、原始录音是草稿的素材，不是成片（草稿旁边的成片照样查）
        continue
    name = os.path.basename(video)
    broken = ff.bad_file(video)
    if broken:
        problems.append(broken)
        readings.checked += 1
        readings.failed += 1
        continue
    info = readings.attempt(f'{name} 没读出画面', ff.video_stream, video)
    if info is None:
        continue
    if not info['total']:
        readings.miss(f'{name} 读不出画面长度')
        continue
    found = readings.attempt(f'{name} 读不出字幕时间', moments, video, info['total'])
    if found is None:
        continue
    times, srt = found
    evidence.append(dict(label=f'{name} 抽看的时刻', value=f'{len(times)} 个，' + (f'按字幕文件 {srt} 里每句的时间' if srt else '字幕里没有片内时刻，按整片抽查' if srt == '' else '旁边没有同名的字幕文件（.srt），按整片都有字幕算')))
    hits = []
    for i, at in enumerate(times):
        frame = os.path.join(out, f'{os.path.splitext(name)[0]}_{i:02d}.png')
        done = readings.attempt(f'{name} 有画面抽不出来', ff.tool, ['ffmpeg', '-hide_banner', '-nostats', '-ss', f'{info["start"] + at:.3f}', '-i', video, '-map', info['map'],
                        '-frames:v', '1', '-vf', f'scale={WIDTH}:-2', '-y', frame], 60)
        if done is None or done.returncode or not os.path.isfile(frame):
            readings.miss(f'{name} 有画面抽不出来', len(times) - i - int(done is None))
            break
        try:
            boxes = ff.faces(frame)
        except (OSError, SystemExit, ValueError):
            boxes = None
        if boxes is None:
            readings.miss(f'{name} 有画面读不出来', len(times) - i)
            break
        readings.checked += 1
        for left, top, width, height in boxes:
            inside = max(0.0, top + height - (1 - BAND))
            if height and inside / height >= COVER:
                hits.append(at)
                break
    if hits:
        readings.failed += len(hits)
        problems.append(f'{name} 有 {len(hits)} 个时刻字幕区压住了人脸：' + '、'.join(f'{t:.1f} 秒' for t in hits[:8]) +
                        f'（字幕区按画面底部 {BAND:.0%} 算）')
evidence.append(dict(label='没量的', text='侧脸、背影、很小的脸认不出；不读画面上的字，字幕位置按底部字幕区算。'))
ff.finish(out, problems, evidence, readings)
