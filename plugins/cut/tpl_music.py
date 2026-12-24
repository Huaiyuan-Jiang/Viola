"""成片模板和一键成片用的配乐。

两件事：
1. 软件自己合成的配乐（不用任何别家的歌和采样）：几种风格，速度写死，所以每一拍落在第几秒是算出来的，卡点一帧不差。
   做出来放进项目的 素材/配乐/，名字里带风格、速度、长度，同样的参数再要一次直接用已有的那份。
2. 用户自己的歌：解码成单声道小采样率，按能量起伏估速度和拍点（不联网、不调模型）；估不准时照实说，退回按秒剪。
只用标准库和可选的 numpy；缺 numpy 时自带配乐做不了，回话说清楚，用户的歌也只能按秒剪。
"""
import math
import os
import subprocess
import uuid
import wave
from pathlib import Path

try:
    import numpy as np
except ImportError:   # 插件约定：第三方库都是可选的
    np = None

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SR = 44100
FOLDER = '素材/配乐'

# 风格：速度、调（MIDI 根音）、和弦进行（相对根音的半音，每小节一个）、鼓、主奏音色、旋律走不走、摇摆
STYLES = {
    '轻快': dict(bpm=104, root=57, prog=((0, 4, 7), (7, 11, 14), (9, 12, 16), (5, 9, 12)), drums='pop', lead='pluck', melody=True, swing=0.0,
               desc='清脆跳跃的轻快鼓点，适合日常Vlog和探店漫步'),
    '动感': dict(bpm=126, root=53, prog=((0, 3, 7), (8, 12, 15), (3, 7, 10), (10, 14, 17)), drums='edm', lead='saw', melody=True, swing=0.0,
               desc='鼓点有力、节奏很燃，适合快闪卡点和运动变装'),
    '温柔': dict(bpm=76, root=60, prog=((0, 4, 7, 11), (9, 12, 16), (5, 9, 12, 16), (7, 11, 14)), drums='soft', lead='piano', melody=True, swing=0.0,
               desc='轻柔舒缓的钢琴旋律，适合情侣回忆和清晨治愈画面'),
    '复古': dict(bpm=84, root=55, prog=((0, 4, 7, 11), (2, 5, 9, 12), (7, 11, 14, 17), (0, 4, 7, 9)), drums='lofi', lead='epiano', melody=False, swing=0.18,
               desc='慵懒微醺的怀旧鼓点配电钢琴，适合港风和毕业回忆'),
    '喜庆': dict(bpm=120, root=62, prog=((0, 4, 7), (5, 9, 12), (7, 11, 14), (0, 4, 7)), drums='festive', lead='pluck', melody=True, swing=0.0, scale=(0, 2, 4, 7, 9),
               desc='热闹的国风旋律配锣鼓点，适合过年拜年和庆典开业'),
    '史诗': dict(bpm=92, root=50, prog=((0, 3, 7), (8, 12, 15), (5, 8, 12), (7, 10, 14)), drums='epic', lead='pad', melody=False, swing=0.0,
               desc='低沉大鼓配开阔磅礴的旋律，适合旅行大片和风景开场'),
    '可爱': dict(bpm=116, root=65, prog=((0, 4, 7), (5, 9, 12), (2, 5, 9), (7, 11, 14)), drums='bounce', lead='bell', melody=True, swing=0.1,
               desc='清脆铃声配欢快蹦跳鼓点，适合萌宠、宝宝和生日记录'),
    '科技': dict(bpm=122, root=52, prog=((0, 3, 7), (0, 3, 7), (8, 12, 15), (10, 14, 17)), drums='edm', lead='arp', melody=False, swing=0.0,
               desc='利落跳动的电子节拍，适合数码开箱和干货测评'),
}

PATTERNS = {   # 十六步一小节：k 底鼓、s 军鼓或拍手、h 踩镲；大写是重
    'pop': dict(k='K.....k.K.......', s='....S.......S...', h='h.h.h.h.h.h.h.h.'),
    'edm': dict(k='K...K...K...K...', s='....S.......S...', h='..h...h...h...h.'),
    'soft': dict(k='K...............', s='................', h='........h.......'),
    'lofi': dict(k='K......k..K.....', s='....S.......S...', h='h.h.h.h.h.h.h.h.'),
    'festive': dict(k='K...K...K...K.k.', s='..s...s...s.S.s.', h='h.h.h.h.h.h.h.h.'),
    'epic': dict(k='K.....K...K.....', s='........S.......', h='................'),
    'bounce': dict(k='K.....K...K.....', s='....S.......S...', h='hhh.hhh.hhh.hhh.'),
}


def ok():
    return np is not None


def beat_len(bpm):
    return 60.0 / bpm


def bar_len(bpm):
    return 4 * beat_len(bpm)


def _freq(midi):
    return 440.0 * 2 ** ((midi - 69) / 12)


def _env(n, attack, decay):
    t = np.arange(n) / SR
    e = np.exp(-t / max(decay, 1e-3))
    a = max(1, int(attack * SR))
    e[:a] *= np.linspace(0, 1, a)
    return e


def _tone(f, dur, kind):
    n = int(dur * SR)
    t = np.arange(n) / SR
    if kind == 'pluck':   # 拨弦：Karplus-Strong 太慢，用衰减快的几根泛音近似
        w = sum(np.sin(2 * np.pi * f * k * t) * (0.6 ** k) for k in range(1, 6)) * _env(n, 0.003, 0.28)
    elif kind == 'bell':
        w = (np.sin(2 * np.pi * f * t) + 0.5 * np.sin(2 * np.pi * f * 2.76 * t) * np.exp(-t * 6) + 0.25 * np.sin(2 * np.pi * f * 5.4 * t) * np.exp(-t * 10)) * _env(n, 0.002, 0.5)
    elif kind in ('piano', 'epiano'):
        dec = 0.9 if kind == 'piano' else 0.6
        w = sum(np.sin(2 * np.pi * f * k * t + (0.3 * np.sin(2 * np.pi * 5 * t) if kind == 'epiano' else 0)) * (0.5 ** (k - 1)) for k in range(1, 5)) * _env(n, 0.004, dec)
    elif kind in ('saw', 'arp'):
        w = sum(np.sin(2 * np.pi * f * k * t) / k for k in range(1, 9)) * _env(n, 0.004, 0.18 if kind == 'arp' else 0.35)
    elif kind == 'pad':
        w = sum(np.sin(2 * np.pi * f * d * t) for d in (0.995, 1.0, 1.005)) / 3
        a = min(n, int(0.4 * SR))
        env = np.ones(n)
        env[:a] = np.linspace(0, 1, a)
        r = min(n, int(0.3 * SR))
        env[-r:] *= np.linspace(1, 0, r)
        w = w * env
    else:   # bass
        w = (np.sin(2 * np.pi * f * t) + 0.25 * np.sin(2 * np.pi * f * 2 * t)) * _env(n, 0.005, 0.35)
    return w


def _drum(kind, rng):
    if kind == 'k':
        n = int(0.32 * SR)
        t = np.arange(n) / SR
        f = 45 + 90 * np.exp(-t * 28)
        return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 9)
    if kind == 's':
        n = int(0.22 * SR)
        t = np.arange(n) / SR
        noise = rng.standard_normal(n)
        return (0.7 * noise * np.exp(-t * 18) + 0.4 * np.sin(2 * np.pi * 190 * t) * np.exp(-t * 25))
    n = int(0.06 * SR)   # h
    noise = rng.standard_normal(n)
    hp = np.diff(noise, prepend=0)
    return hp * np.exp(-np.arange(n) / SR * 70) * 0.5


def _add(buf, at, w, gain, pan=0.0):
    i = int(at * SR)
    if i >= buf.shape[1]:
        return
    w = w[:buf.shape[1] - i] * gain
    buf[0, i:i + len(w)] += w * (1 - max(0, pan))
    buf[1, i:i + len(w)] += w * (1 + min(0, pan))


def synth(style, seconds, seed=7):
    """合成一段配乐：回 (2×N 的数组, 每一拍的秒数列表, 每小节第一拍的秒数列表)。长度取整到整小节，最后一小节渐弱。"""
    s = STYLES[style]
    bpm, bl = s['bpm'], beat_len(s['bpm'])
    bars = max(2, math.ceil(seconds / bar_len(bpm)) + 1)
    total = bars * bar_len(bpm)
    rng = np.random.default_rng(seed)
    buf = np.zeros((2, int(total * SR) + SR))
    step = bl / 4
    pat = PATTERNS.get(s['drums'], PATTERNS['pop'])
    drums = {k: _drum(k, rng) for k in 'ksh'}
    scale = s.get('scale', (0, 2, 4, 5, 7, 9, 11))
    motif = [int(rng.integers(0, len(scale))) for _ in range(8)]
    for b in range(bars):
        chord = s['prog'][b % len(s['prog'])]
        t0 = b * bar_len(bpm)
        last = b == bars - 1
        for i in range(16):
            t = t0 + i * step + (s['swing'] * step if i % 2 else 0)
            for k in 'ksh':
                c = pat[k][i]
                if c != '.' and not (last and i >= 8):
                    _add(buf, t, drums[k], (1.0 if c.isupper() else 0.6) * dict(k=0.9, s=0.45, h=0.18)[k], pan=0.2 if k == 'h' else 0)
        root = s['root'] + chord[0]
        for beat in range(4):   # 低音：每拍一下，第三拍走五度
            note = root - 12 + (7 if beat == 2 else 0)
            _add(buf, t0 + beat * bl, _tone(_freq(note), bl * 0.95, 'bass'), 0.35)
        lead = s['lead']
        if lead == 'pad':
            for iv in chord:
                _add(buf, t0, _tone(_freq(s['root'] + iv), bar_len(bpm), 'pad'), 0.12)
        elif lead == 'arp':
            for i in range(16):
                iv = chord[i % len(chord)] + (12 if (i // len(chord)) % 2 else 0)
                _add(buf, t0 + i * step, _tone(_freq(s['root'] + iv), step * 1.5, 'arp'), 0.10, pan=-0.3 if i % 2 else 0.3)
        else:
            hits = (0, 2) if lead in ('piano', 'epiano') else (0, 1, 2, 3)
            for h in hits:
                for j, iv in enumerate(chord):
                    _add(buf, t0 + h * bl + j * 0.012, _tone(_freq(s['root'] + iv), bl * (2 if lead in ('piano', 'epiano') else 1), lead), 0.09, pan=(j - 1) * 0.2)
        if s['melody'] and not last:
            for i in range(4 if b % 2 else 3):
                deg = motif[(b * 3 + i) % len(motif)]
                note = s['root'] + 12 + scale[deg]
                _add(buf, t0 + i * bl + (bl / 2 if i == 3 else 0), _tone(_freq(note), bl * 0.9, 'bell' if lead == 'bell' else 'pluck'), 0.11)
    buf = buf[:, :int(total * SR)]
    fade = int(min(total / 2, bar_len(bpm)) * SR)
    buf[:, -fade:] *= np.linspace(1, 0, fade) ** 1.5
    peak = float(np.abs(buf).max()) or 1.0
    buf = buf / peak * 0.89   # 约 -1 dBFS
    beats = [round(i * bl, 6) for i in range(int(total / bl + 1e-6))]
    downs = [round(i * bar_len(bpm), 6) for i in range(bars)]
    return buf, beats, downs


def file_name(style, seconds):
    s = STYLES[style]
    bars = max(2, math.ceil(seconds / bar_len(s['bpm'])) + 1)
    return f'{FOLDER}/小薇配乐-{style}-{s["bpm"]}拍-{bars}小节.wav', bars * bar_len(s['bpm'])


def ensure(work, style, seconds):
    """项目里有这首就直接用，没有就合成一份写进去。回 (相对路径, 每一拍的秒数, 每小节第一拍, 总长)。"""
    if not ok():
        raise RuntimeError('这台电脑的 Python 缺 numpy，自带配乐合成不了。用 --music 素材/你的歌.mp3 换成自己的歌，或者 --music none 不要配乐。')
    rel, total = file_name(style, seconds)
    path = Path(work) / rel
    bpm = STYLES[style]['bpm']
    bl = beat_len(bpm)
    beats = [round(i * bl, 6) for i in range(int(total / bl + 1e-6))]
    downs = beats[::4]
    if path.is_file() and path.stat().st_size > 1000:
        return rel, beats, downs, total
    buf, beats, downs = synth(style, seconds)
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = (np.clip(buf.T, -1, 1) * 32767).astype('<i2').tobytes()
    tmp = path.with_name(f'.{path.stem}_{uuid.uuid4().hex}.tmp')
    with wave.open(str(tmp), 'wb') as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm)
    os.replace(tmp, path)
    return rel, beats, downs, total


# ---------- 用户自己的歌：估拍点 ----------

def _pcm_wav(path, sr, most):
    """16 位 PCM 的 wav（软件自己合成的配乐就是）直接读成单声道 sr 采样的浮点数，不起 ffmpeg：机器忙时外部解码会超时。
    别的格式、读不了回 None，交给 ffmpeg。"""
    try:
        with wave.open(str(path), 'rb') as w:
            if w.getsampwidth() != 2 or w.getframerate() < sr:
                return None
            rate, ch = w.getframerate(), w.getnchannels()
            raw = w.readframes(int(min(w.getnframes(), most * rate)))
    except (OSError, EOFError, wave.Error):
        return None
    raw = raw[:len(raw) // (2 * ch) * (2 * ch)]   # 截断的文件最后半帧不要
    if not raw:
        return None   # 读不出数据（头里写的长度是 0 这类没收尾的录音）：交给 ffmpeg 试
    x = np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768
    x = x[:len(x) // ch * ch].reshape(-1, ch).mean(axis=1)
    if rate % sr == 0:   # 44100 → 11025：每 4 个取平均，和 ffmpeg 降采样一样先压掉高频
        k = rate // sr
        return x[:len(x) // k * k].reshape(-1, k).mean(axis=1)
    t = np.arange(int(len(x) * sr / rate)) * (rate / sr)
    return np.interp(t, np.arange(len(x)), x).astype(np.float32)


def track_beats(path, most=240.0):
    """解码前 most 秒（单声道 11025Hz），按能量的突增估速度和拍点。回 dict(bpm, beats, confidence 0到1) 或 None（解不出来、太安静、没有节拍）。
    16 位 wav 自己读；别的格式交给 PATH 上的 ffmpeg，限时按要解的长度放宽（忙机器上解几分钟的歌也够），超时照「解不出来」算。"""
    if np is None:
        return None
    sr, hop = 11025, 128
    x = _pcm_wav(path, sr, most)
    if x is None:
        try:
            done = subprocess.run(['ffmpeg', '-v', 'error', '-t', str(most), '-i', str(path), '-ac', '1', '-ar', str(sr), '-f', 'f32le', '-'],
                                  capture_output=True, timeout=max(60, most), creationflags=HIDE, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return None
        x = np.frombuffer(done.stdout, dtype='<f4')
    if len(x) < sr * 6 or float(np.sqrt(np.mean(x ** 2))) < 1e-3:
        return None
    n = len(x) // hop
    frames = x[:n * hop].reshape(n, hop)
    energy = np.log1p(100 * np.sqrt((frames ** 2).mean(axis=1)))
    flux = np.maximum(0, np.diff(energy, prepend=energy[0]))
    flux = flux - np.convolve(flux, np.ones(16) / 16, mode='same')
    flux = np.maximum(flux, 0)
    fps = sr / hop
    lo, hi = int(fps * 60 / 180), int(fps * 60 / 70)
    ac = np.correlate(flux, flux, mode='full')[len(flux) - 1:]
    if ac[0] <= 0:
        return None
    seg = ac[lo:hi + 1]
    lag = lo + int(np.argmax(seg))
    conf = float(seg.max() / ac[0])
    if lo < lag < hi:   # 峰值两边抛物线插值，拍长不被一帧的格子卡住
        a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
        den = a - 2 * b + c
        lag = lag + (0.5 * (a - c) / den if den else 0)
    bpm = 60 * fps / lag
    while bpm < 70:
        bpm *= 2
    while bpm > 150:
        bpm /= 2
    smooth = np.convolve(flux, np.ones(3) / 3, mode='same')
    best, step, phase = -1.0, 60 / bpm * fps, 0.0
    for scale in np.linspace(0.985, 1.015, 31):   # 在估的速度附近细搜：整首歌上拍点对得最齐的那个速度和起点
        st = 60 / bpm * fps * scale
        for p in np.arange(0, st, 0.5):
            idx = np.round(p + np.arange(0, (n - p) / st) * st).astype(int)
            v = float(smooth[idx[idx < n]].sum())
            if v > best:
                best, step, phase = v, st, p
    beats = [round(float((phase + i * step) / fps), 4) for i in range(int((n - phase) / step))]
    return dict(bpm=round(float(60 * fps / step), 1), beats=beats, confidence=round(min(1.0, conf * 3), 2))
