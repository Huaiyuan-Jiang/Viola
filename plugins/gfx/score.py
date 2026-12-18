"""竖屏口播卡的伴奏素材。只读时间线，铺卡时由剪辑命令决定是否采用。"""
import hashlib
from functools import lru_cache
import wave

from .common import Bad, OUT, inside, own_folder

try:
    import numpy as np
except ImportError:
    np = None

RATE = 24000


def backing():
    """原创八小节，80 拍。电琴分解和弦，低音错开重拍，音尾接回第一小节。"""
    bar = RATE * 3
    out = np.zeros(8 * bar)
    for i, chord in enumerate(((41, 57, 60, 64, 67), (48, 55, 59, 62, 64),
                               (45, 55, 60, 64, 67), (43, 57, 60, 62, 67),
                               (41, 57, 60, 64, 69), (40, 55, 59, 62, 67),
                               (38, 53, 57, 60, 64), (43, 55, 57, 62, 67))):
        notes = [(0, 0, .72), (0, 1, .47), (.04, 2, .38), (.08, 3, .34),
                 (1.5, 4 if i % 2 else 3, .34), (2.5, 2, .28)]
        if i % 4 != 3:
            notes.append((3.5, 1 if i % 2 else 4, .21))
        for beat, n, amp in notes:
            t = np.arange(bar) / RATE
            phase = 2 * np.pi * 440 * 2 ** ((chord[n] - 69) / 12) * t
            tone = np.sin(phase) + .18 * np.sin(2.002 * phase) * np.exp(-5 * t)
            tone *= amp * (1 - np.exp(-60 * t)) * np.exp(-(1.6 if n else 1.2) * t)
            tone[-1200:] *= np.linspace(1, 0, 1200)
            start = i * bar + round(beat * bar / 4)
            take = min(bar, len(out) - start)
            out[start:start + take] += tone[:take]
            out[:bar - take] += tone[take:]
    return out


@lru_cache(maxsize=2)
def samples(kind):
    if kind == '换卡':
        # 和内置 tap-soft 一样用衰减的低音，去掉高频噪声，避开口播齿音。
        t = np.arange(round(.12 * RATE)) / RATE
        x = (np.sin(2 * np.pi * 210 * t) + .4 * np.sin(2 * np.pi * 420 * t)) * np.exp(-38 * t)
        x[-240:] *= np.linspace(1, 0, 240)
    else:
        x = backing()
    pcm = x * (32767 * .1 / np.sqrt(np.mean(x * x)))
    return np.clip(np.rint(pcm), -32767, 32767).astype('<i2').tobytes()


def write_sound(work, kind):
    """按波形命名，只复用完整的内置声音，绝不覆盖已有素材。"""
    if np is None:
        raise Bad('本机缺少 numpy，不能合成声音。')
    folder = own_folder(work, OUT)
    data = samples(kind)
    fingerprint = hashlib.sha256(data).hexdigest()
    path = folder / f'字卡_{kind}_{fingerprint[:16]}.wav'
    rel = f'{OUT}/{path.name}'
    try:
        stream = path.open('xb')
    except FileExistsError:
        _, real = inside(work, rel)
        if real != path or path.is_symlink():
            raise Bad('伴奏路径是链接。')
        with wave.open(str(path), 'rb') as f:
            if f.getparams()[:4] != (1, 2, RATE, len(data) // 2):
                raise Bad('同名伴奏文件格式不符。')
            if f.readframes(f.getnframes()) != data:
                raise Bad('同名伴奏内容已改。')
        return rel
    with stream, wave.open(stream, 'wb') as f:
        f.setparams((1, 2, RATE, 0, 'NONE', ''))
        f.writeframes(data)
    return rel


def cue(ctx, a, files):
    """每张卡的进出位置随单子一起记，逐项出现的中间切点不缩放。"""
    sound = {}
    problem = ''
    try:
        if ctx.get('heard') or a.ep:
            sound = {'垫乐': write_sound(ctx['work'], '垫乐'), '换卡': write_sound(ctx['work'], '换卡')}
    except (Bad, OSError, ValueError, ImportError, wave.Error, EOFError):
        problem = ('这台电脑没装 NumPy，字卡已画好，无法合成垫乐和换卡声。' if np is None else
                   '内置声音文件未备好，请检查输出目录和同名素材。')
    for i, file in enumerate(files):
        ctx.setdefault('cues', {})[file] = dict(入场=i == 0, 出场=i == len(files) - 1, **sound)
    return '- 已为铺卡准备进出位置。' + ('已备好内置电琴垫乐和换卡轻敲声，无需署名。铺完主轨看回话，未上轨的声音不会出现在成片里。' if sound else problem)
