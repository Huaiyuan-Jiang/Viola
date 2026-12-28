"""示例检查：交付的成片里最响的地方不破音，低音不盖过别的声音。只量交付的成品（mp4、mov），不量剪映草稿文件夹里保留的原始素材。

量得出来的：
- 真峰（ebur128 的 peak=true），不能超过 -1 dBTP：超过时，传到平台再压缩一次，最响的地方就容易破音。
- 150 Hz 以下的样本峰值，不冲到 -1 dBFS：手机外放和小音箱上「砰」一下就破音、压缩器抽吸。
- 150 Hz 以下占整体能量的比例，不超过一半：超过时人声和别的声音会被低音压住。
整体声音大小（综合响度）归「响度」那条管，这里不判也不写，两条都开着时不会为同一件事打回两次。
量不出来的：好不好听、低频是不是该有的设计，要人听。

为什么草稿分开：剪映草稿要引用原始素材，里面原样保留的原始录音本来就不该被处理；
把它也按成片来量，成片明明合格，也会因为一段偏响的原始录音被判没做成。
给用户看的只说最响的地方冲不冲、低音重不重、差多少分贝（带 dBTP、dBFS、Hz 的读数用户看不懂）；
这些数写进证据的 measured，只发给成员。"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ff as ff  # noqa: E402

PEAK_MAX = -1.0                 # 真峰 dBTP
LOW_HZ = 150                    # 低频的分界
LOW_PEAK_MAX = -1.0             # 低频样本峰值 dBFS
LOW_SHARE_MAX = 50.0            # 低频能量占整体的百分比
given, out = ff.start()
if not ff.pieces(given):   # 只做了剪映草稿：交来的都是草稿里的素材，记成已跳过
    ff.skip(out)
problems, evidence, silent = [], [], []


def over(gap):
    """高出多少分贝，用户读的说法：不到 1 分贝时不写成「约 0」。"""
    return '不到 1' if gap < 1 else f'约 {gap:.0f}'


readings = ff.Readings()
for path in given['files']:
    name = os.path.basename(path)
    if ff.in_draft(path, given['work']):
        continue
    broken = ff.bad_file(path)
    if broken:
        problems.append(broken)
        continue
    sound = readings.attempt(f'{name} 的声音没读完', ff.loudness, path, peak=True)
    if sound is None:
        continue
    whole_lufs, said, code = sound   # 为真峰；综合响度只用来认出整片没有声音
    state = ff.sound_state(whole_lufs, said, code)
    if state == 'silent':
        silent.append(name)
        continue
    if state == 'unchecked':
        readings.miss(f'{name} 的声音没读完')
        continue
    peak = ff.true_peak(said)
    if peak is None:
        readings.miss(f'{name} 没量出最响的地方')
    else:
        readings.checked += 1
    evidence.append(dict(label=f'{name} 最响的地方', value='没量出峰值') if peak is None else
                    dict(label=f'{name} 最响的地方', value=f'太冲，比稳妥的上限高{over(peak - PEAK_MAX)} 分贝' if peak > PEAK_MAX else '没有太冲',
                         measured=f'真峰 {peak:.1f} dBTP（不能超过 {PEAK_MAX:.0f}）'))
    if peak is not None and peak > PEAK_MAX:
        problems.append(f'{name} 最响的地方太冲，传到平台再压缩一次就容易破音')   # 数值在证据里：用户读的原因不摆单位，AI 打回时连证据一起收到
    levels = readings.attempt(f'{name} 没量出低音', lambda: (ff.band_levels(path), ff.band_levels(path, LOW_HZ)))
    if levels is None:
        continue
    (_, whole, _, code_all), (low_peak, low, _, code_low) = levels
    if code_all or code_low or whole is None or low is None or low_peak is None:
        readings.miss(f'{name} 没量出低音')
        continue
    readings.checked += 2  # 低音峰值和能量占比
    share = 0.0 if math.isinf(low) or math.isinf(whole) else min(100.0, 100 * 10 ** ((low - whole) / 10))
    heavy = [f'有地方冲得太猛，比稳妥的上限高{over(low_peak - LOW_PEAK_MAX)} 分贝'] * (low_peak > LOW_PEAK_MAX) + \
            [f'太重，占了整个声音的 {share:.0f}%（一半以内才合适）'] * (share > LOW_SHARE_MAX)
    evidence.append(dict(label=f'{name} 的低音', value='；'.join(heavy) or '不过重',
                         measured=f'{LOW_HZ} Hz 以下峰值 {low_peak:.1f} dBFS（不能超过 {LOW_PEAK_MAX:.0f}），占整体能量 {share:.0f}%（不能超过 {LOW_SHARE_MAX:.0f}%）'))
    if low_peak > LOW_PEAK_MAX:
        problems.append(f'{name} 的低音有地方冲得太猛，手机外放会破音')
    if share > LOW_SHARE_MAX:
        problems.append(f'{name} 的低音太重，盖住了人声和别的声音')
if evidence or problems:
    evidence.append(dict(label='没量的', text='好不好听、低音是不是故意做重的，要人听。整体声音大小归「响度」那条检查管。'))
ff.finish_silent(out, problems, evidence, silent, readings)
