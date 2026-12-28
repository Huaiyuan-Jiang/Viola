"""audiofix align：拿两段录音（比如摄像机收的和另外拿麦收的）按声音对齐，报谁比谁晚几秒、有多大把握。
做法：两段各解成 8 kHz 单声道，取前 SPAN 秒，在频域里把两边的幅度抹平只比相位（GCC-PHAT），
这样两支话筒音色不同、一边有底噪也找得到同一句话。把握 = 最高的那个峰比别处最高的峰高几倍。"""
from . import ff
from .ff import Bad

np = ff.np

RATE = 8000
SPAN = 180            # 每段最多取前这么多秒来比
MAX_SHIFT = 30.0      # 默认只找 ±30 秒以内的错位
LOW, HIGH = 100, 3500  # 只看人声主要在的频段
GAP = 0.05            # 算「别处最高的峰」时，跳过主峰前后这么多秒


def decode(path, seconds=SPAN):
    quiet = ff.fill(path).rstrip(',')
    cmd = [ff.find_tool('ffmpeg'), '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', '-i', str(path), '-map', '0:a:0', '-vn', '-t', f'{seconds:g}',
           *(['-af', quiet] if quiet else []), '-ac', '1', '-ar', str(RATE), '-f', 'f32le', '-']
    done = ff.call(cmd, ff.WAIT)
    if done.returncode != 0:
        raise Bad(f'ffmpeg 解不开这个文件：{ff.tail(done.stderr)}。确认文件没坏。')
    x = np.frombuffer(done.stdout, dtype='<f4').astype(np.float64)
    return x


def offset(a, b, max_shift=MAX_SHIFT):
    """a 里的声音比 b 里晚 d 秒时 d 为正。返回 (d, 把握倍数, 重合时长)。"""
    n = len(a) + len(b)
    size = 1 << (n - 1).bit_length()
    fa, fb = np.fft.rfft(a - a.mean(), size), np.fft.rfft(b - b.mean(), size)
    cross = fa * np.conj(fb)
    freq = np.fft.rfftfreq(size, 1 / RATE)
    band = (freq >= LOW) & (freq <= HIGH)
    cross = np.where(band, cross / (np.abs(cross) + 1e-9 * (np.abs(cross).max() + 1e-30)), 0)
    corr = np.fft.irfft(cross, size)
    reach = int(max_shift * RATE)
    lags = np.concatenate([np.arange(-reach, 0), np.arange(0, reach + 1)])
    vals = np.concatenate([corr[-reach:], corr[:reach + 1]]) if reach else corr[:1]
    best = int(np.argmax(vals))
    peak = float(vals[best])
    gap = int(GAP * RATE)
    keep = np.ones(len(vals), bool)
    keep[max(0, best - gap):best + gap + 1] = False
    other = float(np.max(np.abs(vals[keep]))) if keep.any() else 0.0
    ratio = peak / (other + 1e-12)
    lag = float(lags[best])
    if 0 < best < len(vals) - 1:   # 峰顶附近抛物线插值，比一个采样点（0.125 毫秒）更准
        y0, y1, y2 = vals[best - 1], vals[best], vals[best + 1]
        denom = y0 - 2 * y1 + y2
        if denom:
            lag += 0.5 * (y0 - y2) / denom
    delay = lag / RATE
    overlap = max(0.0, min(len(a) / RATE, len(b) / RATE + delay) - max(0.0, delay))
    return delay, ratio, overlap


def grade(ratio, overlap):
    if overlap < 3:
        return '低', f'两段重合的声音不到 {overlap:.1f} 秒，太短对不准'
    if ratio >= 2.5:
        return '高', ''
    if ratio >= 1.6:
        return '中', ''
    return '低', '最高的峰和别处的峰差不多高，像是没有同一段声音可以对'


def align(a, work, ctx):
    """audiofix align 甲 乙 [--max 秒]"""
    if np is None:
        raise Bad('这台电脑的 Python 没装 numpy，对不了声音。请用户装好（pip install numpy）后再试。')
    if not 1 <= a.max <= 120:
        raise Bad(f'--max 写 1 到 120 之间的秒数（只找这么大的错位），你写的是 {a.max:g}。')
    first, p1 = ff.inside(work, a.file)
    second, p2 = ff.inside(work, a.other)
    if first == second:
        raise Bad('要写两个不同的文件，一个是基准、一个是要对齐的。')
    for rel, path in ((first, p1), (second, p2)):
        info = ff.probe(path)
        if info['seconds'] < 3:
            raise Bad(f'{rel} 不到 3 秒，太短对不准。')
    x, y = decode(p1), decode(p2)
    if np.abs(x).max() < 1e-4 or np.abs(y).max() < 1e-4:
        raise Bad('其中一段几乎是静音，对不了。先 audiofix check 看一下声音是不是真的录进去了。')
    delay, ratio, overlap = offset(x, y, a.max)
    sure, why = grade(ratio, overlap)
    shown = round(delay, 3) + 0.0   # 加 0.0 让 -0.0 变成 0.0
    if sure == '低':
        return (f'对不准：{first} 和 {second} 在 ±{a.max:g} 秒内找不到可靠的对应（把握低：{why}；最好的候选是 {first} 比 {second} {"晚" if delay > 0 else "早"} {abs(shown):.3f} 秒，不要用）。'
                '可能不是同一场录音、重合太短、一边几乎只有噪声，或错位超过 --max（可以加大，最多 120）。'), 1
    if abs(delay) < 0.0005:
        move = f'两段同时开始，不用挪。'
    elif delay > 0:
        move = (f'{first} 里的声音比 {second} 里晚 {abs(shown):.3f} 秒出现：把 {second} 放在时间线上比 {first} 晚 {abs(shown):.3f} 秒开始（cut add 时给 {second} 的 --at 加上这个数），'
                f'或者把 {first} 开头的 {abs(shown):.3f} 秒剪掉（--in {abs(shown):.3f}）。')
    else:
        move = (f'{first} 里的声音比 {second} 里早 {abs(shown):.3f} 秒出现：把 {first} 放在时间线上比 {second} 晚 {abs(shown):.3f} 秒开始（--at），'
                f'或者把 {second} 开头的 {abs(shown):.3f} 秒剪掉（--in {abs(shown):.3f}）。')
    said = '同时出现' if abs(delay) < 0.0005 else f'比 {second} {"晚" if delay > 0 else "早"} {abs(shown):.3f} 秒'
    lines = [f'对齐结果：{first} 的声音{said}。把握：{sure}（最高的峰是别处最高峰的 {ratio:.1f} 倍，重合 {overlap:.0f} 秒）。',
             move,
             f'只比了每段前 {SPAN // 60} 分钟、±{a.max:g} 秒的错位；两台设备时钟不一样时越往后越对不上，长片子对完要在片尾再抽一句话核一次。']
    return '\n'.join(lines), 0
