"""人声美化、变声、声音效果：都是 ffmpeg 自带的滤镜，加上几段用 numpy 现算的混响冲激和唱片噪声。
出的文件和原来一样长（回声、混响的尾巴截在原来的结尾），响度调回和原来一样，换进时间线以后口型、字幕、转写时间都不用动。
回话给软件自己量的数：音高（中位数，赫兹和半音）、声音亮不亮（频谱重心）、几段频带各占几成、停顿处的电平、响度。"""
import functools
import math
import os
import re
import subprocess
from pathlib import Path

from . import ff
from .ff import Bad, np

SR = 48000

def tremble(f, d):
    """发颤。ffmpeg 的 vibrato 开头 5 毫秒会放出没清干净的内存（各版都有，碰运气）：轻的爆一声，后面再接别的滤镜时能把左声道顶死将近一秒。
    先垫 10 毫秒静音让它放在静音里，再截掉。"""
    return f'adelay=10:all=1,vibrato=f={f:g}:d={d:g},atrim=start=0.01,asetpts=PTS-STARTPTS'


# ---------- 变声：音高（半音）、共振峰（倍数，大于 1 像小个子、小于 1 像大个子），再加一段滤镜 ----------
VOICES = {
    'uncle': dict(name='大叔', pitch=-4, formant=0.88, extra='equalizer=f=140:t=q:w=1:g=2.5', desc='低沉的中年男声，男声女声都能变'),
    'loli': dict(name='萝莉', pitch=7, formant=1.18, extra='equalizer=f=600:t=q:w=1:g=1.5,equalizer=f=5500:t=q:w=1.5:g=-3,lowpass=f=8000', desc='又甜又软的小女孩声'),
    'girl': dict(name='青年女声', pitch=5, formant=1.13, extra='equalizer=f=1500:t=q:w=1:g=-2,equalizer=f=5500:t=q:w=1.5:g=-2.5,lowpass=f=8500', desc='男声变成年轻女声，音色比萝莉成熟'),
    'boy': dict(name='青年男声', pitch=-5, formant=0.87, extra='', adapt=True, desc='女声变成年轻男声（原声本来就是男声时只降一点，不会变成大叔）'),
    'kid': dict(name='小孩', pitch=4, formant=1.28, extra='', desc='五六岁小孩，音高不太高但嗓子小'),
    'elder': dict(name='老人', pitch=-1, formant=0.96, extra=tremble(6.5, 0.35) + ',tremolo=f=4.5:d=0.25,highpass=f=170,lowpass=f=5000,equalizer=f=2500:t=q:w=1:g=2', desc='发颤、发干的老人声'),
    'robot': dict(name='机器人', pitch=0, formant=1.0, extra='afftfilt=real=\'hypot(re,im)\':imag=\'0\':win_size=512:overlap=0.75,aecho=0.8:0.6:7:0.35,equalizer=f=3500:t=q:w=1:g=-4,lowpass=f=5500',
                  desc='平平的电子音，像老式机器人'),
    'announcer': dict(name='广告男声', pitch=-2, formant=0.95,
                      extra='equalizer=f=100:t=q:w=1:g=2.5,equalizer=f=220:t=q:w=1:g=-3,equalizer=f=4500:t=q:w=1.2:g=3,acompressor=threshold=-22dB:ratio=4:attack=6:release=120:makeup=3',
                      desc='浑厚、贴耳、很满的广告配音腔'),
    'giant': dict(name='怪兽', pitch=-9, formant=0.74, extra='highpass=f=60,equalizer=f=3000:t=q:w=1.2:g=3', desc='巨大的怪兽、反派、恶魔'),
    'chipmunk': dict(name='花栗鼠', pitch=9, formant=None, extra='equalizer=f=6500:t=q:w=1.5:g=-2.5', desc='花栗鼠一样又快又尖的卡通声（共振峰跟着一起升）'),
    'alien': dict(name='外星人', pitch=3, formant=1.05, extra=tremble(11, 0.28) + ',aphaser=type=t:speed=0.8:decay=0.5,lowpass=f=7000', desc='发抖、发飘、不像地球人'),
    'host': dict(name='女主播', pitch=4, formant=1.1, extra='equalizer=f=300:t=q:w=1:g=2,equalizer=f=4500:t=q:w=1.5:g=-2.5,acompressor=threshold=-20dB:ratio=3:attack=8:release=120:makeup=2', desc='稳、清楚、有厚度的播音腔女声'),
}

# ---------- 声音效果：滤镜链，ir 是要现算的混响冲激（秒、预延迟），noise 是要叠的底噪 ----------
EFFECTS = {
    'echo': dict(name='回声', chain='aecho=0.9:0.8:380|760:0.3|0.12', desc='一句话后面跟两下回声，喊话、空旷处'),
    'phone': dict(name='电话', chain='highpass=f=320,highpass=f=320,lowpass=f=3300,lowpass=f=3300,acompressor=threshold=-24dB:ratio=5:attack=5:release=80:makeup=4,acrusher=bits=11:mix=0.25',
                  desc='电话那头的声音，只留 300 到 3400 赫兹'),
    'megaphone': dict(name='扩音器', chain='highpass=f=550,lowpass=f=4200,volume=8dB,asoftclip=type=tanh,equalizer=f=1800:t=q:w=1:g=5,aecho=0.6:0.4:45:0.25',
                      desc='喇叭喊话，破一点、尖一点'),
    'radio': dict(name='收音机', chain='highpass=f=250,lowpass=f=5000,equalizer=f=1200:t=q:w=1:g=3,acompressor=threshold=-20dB:ratio=3:makeup=2', noise=0.002,
                  desc='老式收音机、广播，频带窄、带一点沙沙声'),
    'walkie': dict(name='对讲机', chain='highpass=f=500,lowpass=f=2400,acrusher=bits=7:mode=log:aa=1:mix=0.6,acompressor=threshold=-24dB:ratio=6:makeup=4,asoftclip=type=atan', noise=0.0035,
                   desc='对讲机、无线电，很窄、带噪声和失真'),
    'underwater': dict(name='水下', chain='lowpass=f=750,lowpass=f=750,chorus=0.6:0.9:50|60:0.4|0.32:0.25|0.4:2|1.3,' + tremble(1.2, 0.12),
                       desc='闷闷的、晃动的水下声音'),
    'room': dict(name='小房间', ir=(0.45, 0.004), wet=0.35, desc='在小屋子里说话，有一点点回响'),
    'hall': dict(name='大厅', ir=(1.8, 0.028), wet=0.45, desc='礼堂、大厅的混响'),
    'church': dict(name='教堂', ir=(3.5, 0.045), wet=0.45, desc='教堂、山洞那种又长又空的混响'),
    'canyon': dict(name='山谷', chain='aecho=0.9:0.6:700|1400|2100:0.3|0.15|0.07,lowpass=f=9000', desc='山谷里喊话，回声一下一下远去'),
    'wall': dict(name='隔墙', chain='lowpass=f=650,lowpass=f=650,equalizer=f=1000:t=q:w=1:g=2', ir=(0.35, 0.003), wet=0.3, desc='隔着一堵墙、门外听到的声音'),
    'vinyl': dict(name='老唱片', chain='highpass=f=280,lowpass=f=5200,equalizer=f=900:t=q:w=1:g=2', crackle=True, desc='黑胶唱片、老电影的声音，带噼啪声'),
    'surround': dict(name='左右环绕', chain='aformat=channel_layouts=stereo,apulsator=hz=0.12:amount=0.5,aecho=0.8:0.5:23|31:0.2|0.18', stereo=True, desc='声音在左右耳之间慢慢绕，耳机里最明显'),
    'chorus': dict(name='多人齐声', chain='chorus=0.5:0.9:50|60|40:0.4|0.32|0.3:0.25|0.4|0.3:2|2.3|1.3', desc='好几个人一起说，声音变厚'),
}

LEVELS = dict(light=0.6, mid=1.0, strong=1.4)   # 人声美化三档：每一步加多少


OLD = {'女声': 'girl', '男声': 'boy', '卡通': 'chipmunk', '环绕': 'surround', '合唱': 'chorus'}   # 旧叫法照样认


def find(table, word):
    w = str(word).strip()
    if w in table:
        return w
    if w in OLD and OLD[w] in table:
        return OLD[w]
    low = w.lower()
    return next((k for k, v in table.items() if low in (k, v['name'].lower())), None)


def menu(table, what):
    return f'{what}有 {len(table)} 种：' + '；'.join(f'{v["name"]}（{k}）{v["desc"]}' for k, v in table.items()) + '。'


_FILTERS = {}


def has_filter(name):
    if not _FILTERS:
        done = ff.call([ff.find_tool('ffmpeg'), '-hide_banner', '-filters'], 30)
        text = done.stdout.decode('utf-8', 'replace')
        _FILTERS.update({m[1]: True for m in re.finditer(r'^\s*\S+\s+(\w+)\s', text, re.M)})
        _FILTERS['_'] = True
    return name in _FILTERS


@functools.lru_cache(maxsize=4)
def _afir_level(ffmpeg):
    done = ff.call([ffmpeg, '-hide_banner', '-h', 'filter=afir'], 30)
    return 'irnorm=2' if re.search(rb'^\s*irnorm\s', done.stdout, re.M) else 'gtype=none'


def reverb():
    """混响那个滤镜的写法。冲激在 impulse 里已经调好大小，不要它再动音量（它默认会动，混响就轻了）：
    新版 ffmpeg 写 irnorm=2；软件自带的 6.1 不认这个参数，写 gtype=none，听着一样。看这一份自己的说明认，不看版本号。"""
    return 'afir=' + _afir_level(ff.find_tool('ffmpeg'))


def shift_chain(pitch, formant):
    """升降音高 pitch 半音、共振峰乘 formant（None 是跟着音高走）。回 (滤镜链, 说明)。
    有 rubberband 时：先 rubberband 只改音高（保共振峰）到 P/F，再 asetrate 把音高和共振峰一起乘 F、atempo 把快慢拉回，最后音高 P、共振峰 F。"""
    p = 2 ** (pitch / 12)
    f = p if formant is None else formant
    parts = []
    if abs(f - 1) > 1e-6 and formant is not None and not has_filter('rubberband'):
        f = p   # 没有 rubberband：只能音高和共振峰一起变
        how = '这台电脑的 ffmpeg 没有 rubberband，音高和共振峰只能一起变，声音会更像卡通'
    else:
        how = ''
    rest = p / f
    if abs(rest - 1) > 1e-6:
        if has_filter('rubberband'):
            parts.append(f'rubberband=pitch={rest:.6f}:formant=preserved:pitchq=quality')
        else:
            parts += [f'asetrate={SR * rest:.3f}', f'aresample={SR}', *tempo(1 / rest)]
    if abs(f - 1) > 1e-6:
        parts += [f'asetrate={SR * f:.3f}', f'aresample={SR}', *tempo(1 / f)]
    if any(p.startswith('asetrate') for p in parts):   # asetrate 按 48 kHz 算，录音先转成 48 kHz（16 kHz 的后半段成了静音）
        parts.insert(0, f'aresample={SR}')
    return parts, how


def tempo(k):
    """atempo 一级只收 0.5 到 2。"""
    out = []
    while k > 2:
        out.append('atempo=2')
        k /= 2
    while k < 0.5:
        out.append('atempo=0.5')
        k /= 0.5
    out.append(f'atempo={k:.6f}')
    return out


# ---------- 现算的素材：混响冲激、唱片噪声 ----------

def impulse(path, decay, pre):
    """指数衰减的噪声当混响冲激（双声道略有不同），decay 秒内衰减 60 dB。"""
    rng = np.random.default_rng(7)
    n = int(SR * (decay + pre + 0.05))
    t = np.arange(n) / SR
    env = np.where(t < pre, 0, np.exp(-6.9 * np.maximum(t - pre, 0) / decay))
    ir = rng.standard_normal((n, 2)) * env[:, None]
    ir[int(pre * SR)] = 1.0
    ir /= np.sqrt((ir ** 2).sum(0, keepdims=True))
    write_wav(path, ir.astype(np.float32))


def crackle(path, seconds):
    def make(rng, n):
        x = rng.standard_normal(n) * 0.0025
        pops = rng.random(n) < 2 / SR   # 每秒约 2 下噼啪（再密就像炒豆子）
        x[pops] += rng.choice([-1, 1], pops.sum()) * rng.uniform(0.02, 0.1, pops.sum())
        return x
    write_chunks(path, seconds, 11, make)


def hiss(path, seconds, level):
    write_chunks(path, seconds, 13, lambda rng, n: rng.standard_normal(n) * level)


def write_chunks(path, seconds, seed, make):
    """底噪一段一段（每段 10 秒）现算现写成双声道，一小时的素材也只占一段的内存（整条一起算要好几 GB）。"""
    import wave
    rng = np.random.default_rng(seed)
    left = int(SR * seconds)
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        while left > 0:
            n = min(left, SR * 10)
            w.writeframes(pcm16(np.repeat(make(rng, n)[:, None], 2, 1)))
            left -= n


def pcm16(data):
    return (np.clip(data, -1, 1) * 32767).astype('<i2').tobytes()


def write_wav(path, data):
    import wave
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(data.shape[1])
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm16(data))


# ---------- 跑 ----------

def render(src, dest, chain, seconds, timeout, extra_inputs=(), complex_tail='', mono=True):
    """src 过 chain（-af 那种，或 complex_tail 给的整段 filter_complex），出 48 kHz 24 位 wav，长度截成 seconds。"""
    cmd = [ff.find_tool('ffmpeg'), '-v', 'error', '-nostdin', '-y', '-dts_delta_threshold', '1000000', '-i', str(src)]
    for x in extra_inputs:
        cmd += ['-i', str(x)]
    pad = f'apad,atrim=end={seconds:.6f},asetpts=N/SR/TB'
    quiet = ff.fill(src)
    if complex_tail:
        graph = complex_tail.replace('[0:a]', '[0:a]' + quiet, 1) + f',{pad}[out]'
        cmd += ['-filter_complex', graph, '-map', '[out]']
    else:
        cmd += ['-map', '0:a:0', '-vn', '-af', quiet + (chain + ',' if chain else '') + f'aresample={SR},' + pad]
    cmd += ['-ar', str(SR), '-c:a', 'pcm_s24le', str(dest)]
    done = ff.call(cmd, timeout)
    if done.returncode != 0:
        Path(dest).unlink(missing_ok=True)
        raise Bad(f'ffmpeg 处理失败：{ff.tail(done.stderr)}。确认文件没坏，或换一种格式再试。')


def match_level(tmp, dest, target, seconds, timeout):
    """把 tmp 的响度调到 target LUFS（和原来一样），峰值不过 -1 dB，写成 dest。"""
    try:
        now = ff.loudness(tmp, None, timeout)['lufs']
    except Bad:
        now = None
    gain = 0.0 if now is None or target is None else max(-24.0, min(24.0, target - now))
    render(tmp, dest, f'volume={gain:.2f}dB,alimiter=limit=0.89:attack=5:release=50:level=false', seconds, timeout)
    return gain


# ---------- 量 ----------

def analyze(path, seconds=60):
    """解成 16 kHz 单声道量：音高中位数、频谱重心、几段频带占比、说话处和停顿处电平。"""
    if np is None:
        raise Bad('这台电脑的 Python 没装 numpy，量不了音高和频带。')
    done = ff.call([ff.find_tool('ffmpeg'), '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', '-i', str(path), '-map', '0:a:0', '-vn', '-t', str(seconds), '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'], 60)
    if done.returncode or not done.stdout:
        raise Bad(f'解不出声音（{ff.tail(done.stderr)}）。')
    x = np.frombuffer(done.stdout[:len(done.stdout) // 4 * 4], '<f4').astype(np.float64)
    return measure_signal(x, 16000)


def frames_of(x, n, hop):
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    k = 1 + (len(x) - n) // hop
    idx = np.arange(n)[None, :] + hop * np.arange(k)[:, None]
    return x[idx]


def measure_signal(x, sr):
    n, hop = 1024, 320
    fr = frames_of(x, n, hop)
    rms = np.sqrt((fr ** 2).mean(1)) + 1e-12
    lv = 20 * np.log10(rms)
    top = np.percentile(lv, 95)
    speech = lv > top - 25
    quiet = lv < top - 40
    win = np.hanning(n)
    spec = np.abs(np.fft.rfft(fr * win, axis=1)) ** 2
    freqs = np.fft.rfftfreq(n, 1 / sr)
    sp = spec[speech] if speech.any() else spec
    total = sp.sum() + 1e-20

    def share(lo, hi):
        m = (freqs >= lo) & (freqs < hi)
        return float(sp[:, m].sum() / total)
    centroid = float((sp * freqs).sum() / total)
    # 音高：说话帧上做自相关，60 到 900 赫兹，峰够明显才算有声
    f0s = []
    lo_lag, hi_lag = int(sr / 900), int(sr / 60)
    for f in fr[speech][:: max(1, int(speech.sum() // 400) or 1)]:
        f = f - f.mean()
        ac = np.fft.irfft(np.abs(np.fft.rfft(f, 2 * n)) ** 2)[:n]
        if ac[0] <= 0:
            continue
        ac = ac / ac[0]
        seg = ac[lo_lag:hi_lag]
        i = int(np.argmax(seg))
        if seg[i] > 0.45:
            lag = i + lo_lag
            if 0 < i < len(seg) - 1:   # 抛物线插值
                a, b, c = seg[i - 1], seg[i], seg[i + 1]
                lag += 0.5 * (a - c) / (a - 2 * b + c) if (a - 2 * b + c) else 0
            f0s.append(sr / lag)
    return dict(f0=float(np.median(f0s)) if len(f0s) >= 5 else None, voiced=len(f0s), centroid=centroid,
                low=share(0, 300), mid=share(300, 3400), high=share(3400, 8000), mud=share(200, 450), presence=share(2000, 5000), sib=share(5000, 8000),
                speech_db=float(np.median(lv[speech])) if speech.any() else None, gap_db=float(np.median(lv[quiet])) if quiet.sum() >= 5 else None,
                gap_frames=quiet)


def gap_after(path, before_gaps, seconds=60):
    """处理以后，原来那些停顿的帧现在多响（回声、混响会把停顿填上）。"""
    done = ff.call([ff.find_tool('ffmpeg'), '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', '-i', str(path), '-map', '0:a:0', '-vn', '-t', str(seconds), '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'], 60)
    x = np.frombuffer(done.stdout[:len(done.stdout) // 4 * 4], '<f4').astype(np.float64)
    fr = frames_of(x, 1024, 320)
    k = min(len(fr), len(before_gaps))
    m = before_gaps[:k]
    if m.sum() < 5:
        return None
    lv = 20 * np.log10(np.sqrt((fr[:k][m] ** 2).mean(1)) + 1e-12)
    return float(np.median(lv))


def semis(a, b):
    return 12 * math.log2(b / a) if a and b else None


def report(a, z, gap_z, la, lz, pitch=True):
    """前后对比的一段话。"""
    bits = []
    if not pitch:   # 效果不改音高；频带一窄自相关会认到泛音上，报出来是误导
        pass
    elif a['f0'] and z['f0']:
        bits.append(f'音高（说话时的中位数）{a["f0"]:.0f}→{z["f0"]:.0f} 赫兹（{semis(a["f0"], z["f0"]):+.1f} 个半音）')
    elif a['f0']:
        bits.append(f'音高 {a["f0"]:.0f} 赫兹→量不出固定音高（声音没有清楚的音调了，机器人、对讲机这类会这样）')
    bits.append(f'声音亮度（频谱重心）{a["centroid"]:.0f}→{z["centroid"]:.0f} 赫兹')
    bits.append(f'频带占比 低频(<300) {a["low"] * 100:.0f}%→{z["low"] * 100:.0f}%、中频(300 到 3400) {a["mid"] * 100:.0f}%→{z["mid"] * 100:.0f}%、高频(>3400) {a["high"] * 100:.1f}%→{z["high"] * 100:.1f}%')
    if a['gap_db'] is not None and gap_z is not None:
        bits.append(f'停顿处电平 {a["gap_db"]:.0f}→{gap_z:.0f} dB')
    if la is not None and lz is not None:
        bits.append(f'响度 {la:.1f}→{lz:.1f} LUFS')
    return '；'.join(bits) + '。'


def sway(path, seconds=60):
    """双声道文件左右音量差（dB）每半秒一个数的起伏：环绕效果看它。单声道回 None。"""
    done = ff.call([ff.find_tool('ffmpeg'), '-v', 'error', '-nostdin', '-dts_delta_threshold', '1000000', '-i', str(path), '-map', '0:a:0', '-t', str(seconds), '-ac', '2', '-ar', '16000', '-f', 'f32le', '-'], 60)
    x = np.frombuffer(done.stdout[:len(done.stdout) // 8 * 8], '<f4').astype(np.float64).reshape(-1, 2)
    n = 8000
    k = len(x) // n
    if k < 4:
        return None
    blk = x[:k * n].reshape(k, n, 2)
    e = (blk ** 2).mean(1) + 1e-12
    loud = e.sum(1) > e.sum(1).max() * 1e-3
    d = 10 * np.log10(e[loud, 0] / e[loud, 1])
    return float(d.min()), float(d.max())
