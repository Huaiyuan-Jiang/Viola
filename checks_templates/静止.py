"""示例检查（加固版）：不许有 2 秒以上完全静止的画面。用 ffmpeg 的 freezedetect 找，找到的话截一张那里的画面当证据。

和原版相比多处理了：空文件、没写完或损坏的文件、只有声音没有画面的文件，原版都会让检查崩掉、算「检查自己坏了」，
现在打回给成员，并说清是哪一种；找不到 ffmpeg 才算检查自己坏了。
剪映草稿里复制的原片是草稿的素材，不查（原片里本来就有的静止画面不是成片的）。"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ff as ff  # noqa: E402

LONGEST = 2.0
given, out = ff.start()
if not ff.pieces(given):   # 只做了剪映草稿：交来的都是草稿里的素材，记成已跳过
    ff.skip(out)
problems, evidence = [], []
for n, path in enumerate(given['files']):
    if ff.in_draft(path, given['work']):   # 剪映草稿里复制的原片、原始录音是草稿的素材，不是成片（草稿旁边的成片照样查）
        continue
    name = os.path.basename(path)
    broken = ff.bad_file(path)
    if broken:
        problems.append(broken)
        continue
    picture_here = ff.has_stream(path, 'video')
    if picture_here is None:
        problems.append(f'{name} 读不了，文件可能没写完或已经损坏')
        continue
    if not picture_here:
        problems.append(f'{name} 里没有画面，只有声音')
        continue
    # 门槛按真实帧率放低一帧多一点：恰好 2 秒的全静止片子最后一帧落在 2 秒减一帧处（25 帧是 1.96 秒，5 帧是 1.8 秒），按 d=2 找不到；
    # 找到以后再按 2 秒筛。帧率读不出来时放低 0.1 秒；帧率很低（1 帧一秒）时照样放低一帧多一点，不封顶。片尾的静止按画面流自己的时长算，不按更长的音轨或整个文件算
    # 封面图（attached_pic）不算画面：量时长、找静止、截图都用同一条真正的画面流
    info = ff.video_stream(path)
    total, fps = info['total'], info['fps']
    step = min(LONGEST - 0.1, max(0.1, 1.0 / fps + 0.02)) if fps else 0.1
    d = max(0.1, LONGEST - step)
    done = ff.tool(['ffmpeg', '-hide_banner', '-nostats', '-i', path, '-map', info['map'], '-an', '-vf', f'freezedetect=n=0.001:d={d:.2f}', '-f', 'null', '-'])
    said = ff.words(done.stderr)
    if done.returncode:
        if ff.unreadable(said):
            problems.append(f'{name} 读不了画面，文件可能没写完或已经损坏')
            continue
        sys.exit(f'{name} 读不了画面：{said[-300:]}')
    starts, lengths = re.findall(r'freeze_start: ([\d.]+)', said), re.findall(r'freeze_duration: ([\d.]+)', said)
    if len(starts) > len(lengths):   # 一直静止到最后：ffmpeg 只给起点没有长度，静止到画面结束（画面流开始的时间加它自己的时长）
        if total is not None:
            lengths.append(str(info['start'] + total - float(starts[-1])))
        else:
            starts.pop()
    still = [(float(a), float(b)) for a, b in zip(starts, lengths) if float(b) >= LONGEST]
    if not still and info['frames'] == 1 and total is not None and total >= LONGEST:   # 只有一帧（比如 0.5 帧一秒放 2 秒）：freezedetect 一帧找不出静止，整段都是静止
        still = [(info['start'], total)]
    longest = max(still, key=lambda s: s[1], default=None)
    evidence.append(dict(label=f'{name} 最长的静止', value=f'{longest[1]:.1f} 秒（从第 {longest[0]:.1f} 秒起）' if longest else '没有'))
    if longest:
        problems.append(f'{name} 从第 {longest[0]:.1f} 秒起有 {longest[1]:.1f} 秒完全静止的画面')
        picture = f'静止_{n}.png'
        at = longest[0] + (0.5 if info['frames'] != 1 else 0.0)   # 只有一帧时就截那一帧
        ff.tool(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-ss', str(at), '-i', path, '-map', info['map'], '-frames:v', '1',
                 os.path.join(out, picture)], 120)
        if os.path.exists(os.path.join(out, picture)):
            evidence.append(dict(label=f'{name} 静止处的画面', image=picture))
ff.finish(out, problems, evidence)
