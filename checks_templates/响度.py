"""示例检查（加固版）：成片整体的声音大小适中。用 ffmpeg 的 ebur128 量整段的综合响度，在 -18 到 -12 LUFS 之间才过。

为什么是这个范围：各个平台和手机播放时，把声音大小往 -14 到 -16 LUFS 附近拉，有的平台只把太响的往下压，不把太轻的往上提，
所以成片做到 -15 左右最稳。低于 -18 时，在手机上要把音量开得很大才听得清；高于 -12 时听着吵，传到平台后还会被压小。
上下各留 3，是为了口播、音乐、环境声这些不同的内容和不同人的习惯都能用，不是只认一个数。
最响的地方会不会破音、低音重不重，归「交付响度」那条管，这里不查。

交的文件是空的、没写完或损坏，打回给成员；找不到量声音的程序才算检查自己坏了。
剪映草稿文件夹里保留的原始录音、干声（草稿要引用原始素材）不是交付的成品，不按成片的响度量：
把它们也按成片来量，成片的响度明明合格，也会因为一段偏响的原始录音被判没做成。
给用户看的只说声音大小合不合适、差多少分贝（带 LUFS 的读数用户看不懂）；LUFS 的数写进证据的 measured，只发给成员。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ff as ff  # noqa: E402

LOW, HIGH = -18.0, -12.0     # 综合响度（LUFS）合适的范围，目标 -15 左右
given, out = ff.start()
if not ff.pieces(given):   # 只做了剪映草稿：交来的都是草稿里的素材，记成已跳过
    ff.skip(out)
problems, evidence, silent = [], [], []
kept = [p for p in given['files'] if ff.in_draft(p, given['work'])]
fit = f'合适的是 {LOW:.0f} 到 {HIGH:.0f}'


def short(gap):
    """差多少分贝，用户读的说法：不到 1 分贝时不写成「约 0」。"""
    return '不到 1' if gap < 1 else f'约 {gap:.0f}'


for path in given['files']:
    if path in kept:
        continue
    name = os.path.basename(path)
    broken = ff.bad_file(path)
    if broken:
        problems.append(broken)
        continue
    lufs, said, code = ff.loudness(path)
    if 'does not contain any stream' in said or 'matches no streams' in said or lufs is not None and lufs <= ff.SILENT_LUFS:   # 做成无声的：不量
        silent.append(name)
        continue
    if code or lufs is None:
        if ff.unreadable(said):
            problems.append(f'{name} 读不了，文件可能没写完或已经损坏')
            continue
        sys.exit(f'{name} 量不出声音大小：{said[-300:]}')   # 没写结果就退出：软件会说这条检查坏了，不算成员没过
    level = (f'偏小，要再大{short(LOW - lufs)} 分贝才合适' if lufs < LOW else f'偏大，要再小{short(lufs - HIGH)} 分贝才合适' if lufs > HIGH else '合适')
    evidence.append(dict(label=f'{name} 的声音大小', value=level, measured=f'{lufs:.1f} LUFS（{fit}）'))
    if lufs < LOW:
        problems.append(f'{name} 声音偏小，在手机上要把音量开得很大才听得清')   # 数值在证据里：用户读的原因不摆单位，AI 打回时连证据一起收到
    elif lufs > HIGH:
        problems.append(f'{name} 声音偏大，听着吵，传到平台后还会被压小')
ff.finish_silent(out, problems, evidence, silent)
