"""示例检查（加固版）：口播里的停顿不超过 0.2 秒。

量得出来的：单独的口播音频里，开头和结尾以外，比人声轻 30 分贝以上、连着超过 0.2 秒的地方（ffmpeg 的 silencedetect）。
「轻 30 分贝」按这条音频自己的响度算（先量整体响度），录得轻的、重的都一样判。
量不出来的：混了 BGM 的成片。音乐把句子之间的空当填满了，从混音里量不出人声停了多久，所以只查单独的口播文件
（名字里有「口播」或「配音」的音频）。混音成片要查，得先有人声单独的一轨。

和原版相比修了：
1. 结尾的静音不再算句间停顿。ffmpeg 8 对一直静到文件末尾的那段也会给出 silence_end，原版把它当成一次停顿，
   所以结尾留了半秒房间声的口播会被误打回。现在按文件总长去掉「一直静到结尾」的那一段。
2. 几乎没有声音（整体响度低于 -50 LUFS）的口播原版会通过，现在打回。
3. 空文件、没写完或损坏的文件打回给成员，不再算检查自己坏了。
4. 停顿检测（silencedetect）本身失败（退出码不是 0、量不出总长或没有输出）时算检查自己坏了，不当成 0 处停顿通过。
剪映草稿里保留的原始录音不查：草稿要用原始录音按剪开的地方切段，录音里句子之间的停顿本来就在。
给用户看的只说几处停顿、最长几秒；按多少 LUFS 算的写进证据的 measured，只发给成员（检查页上不出现 LUFS）。"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ff as ff  # noqa: E402

LONGEST, BELOW, SILENT = 0.2, 30, -50.0   # 秒；比整体响度轻多少分贝算停了；低于这个响度算没有声音
given, out = ff.start()
if not ff.pieces(given):   # 只做了剪映草稿：交来的都是草稿里的素材，记成已跳过
    ff.skip(out, what='口播音频', kept='原始录音')
problems, evidence = [], []

for path in given['files']:
    if ff.in_draft(path, given['work']):   # 剪映草稿里复制的原片、原始录音是草稿的素材，不是成片（草稿旁边的成片照样查）
        continue
    name = os.path.basename(path)
    broken = ff.bad_file(path)
    if broken:
        problems.append(broken)
        continue
    lufs, said, code = ff.loudness(path)
    if lufs is None:
        if ff.unreadable(said) or 'does not contain any stream' in said or 'matches no streams' in said:
            problems.append(f'{name} 读不了或者没有声音轨，文件可能没写完、已经损坏，或者不是音频')
            continue
        sys.exit(f'{name} 量不出响度：{said[-300:]}')
    if lufs < SILENT:
        evidence.append(dict(label=f'{name} 的声音', value='几乎没有声音', measured=f'整体响度 {lufs:.1f} LUFS（低于 {SILENT:.0f} 算几乎没有声音）'))
        problems.append(f'{name} 几乎没有声音，量不了停顿')   # 数值在证据里：用户读的原因不摆单位
        continue
    total = ff.duration(path)
    floor = lufs - BELOW
    done = ff.tool(['ffmpeg', '-hide_banner', '-nostats', '-i', path, '-vn', '-af', f'silencedetect=noise={floor:.1f}dB:d=0.05', '-f', 'null', '-'])
    heard = ff.words(done.stderr)
    if done.returncode or total is None or 'Output' not in heard and 'size=' not in heard and 'silence' not in heard:   # 量失败了不能当成 0 处停顿
        sys.exit(f'{name} 的停顿量失败了（ffmpeg 退出码 {done.returncode}）：{heard[-300:]}')
    starts = [float(x) for x in re.findall(r'silence_start: (-?[\d.]+)', heard)]
    ends = [(float(e), float(d)) for e, d in re.findall(r'silence_end: ([\d.]+) \| silence_duration: ([\d.]+)', heard)]
    gaps = [(s, d) for s, (e, d) in zip(starts, ends)
            if s > 0.05                                    # 从头开始的那段是开头，不算句间停顿
            and not (total is not None and e >= total - 0.05)]   # 一直静到文件末尾的是结尾
    long = [(s, d) for s, d in gaps if d > LONGEST + 0.01]
    pauses = f'{len(gaps)} 处，最长 {max((d for _, d in gaps), default=0):.2f} 秒'
    evidence.append(dict(label=f'{name} 的停顿', value=pauses, measured=f'{pauses}（按比整体响度 {lufs:.1f} LUFS 轻 {BELOW} 分贝算）'))
    problems += [f'{name} 在 {s:.2f} 秒处停了 {d:.2f} 秒，超过 {LONGEST} 秒' for s, d in long[:10]]
    if len(long) > 10:
        problems.append(f'{name} 还有 {len(long) - 10} 处超过 {LONGEST} 秒')
ff.finish(out, problems, evidence)
