"""人声和配乐分离：用本机已有的 ONNX 分离模型（认 UVR-MDX-NET-Inst_HQ_3 这一类，输入 4×3072×256），onnxruntime 推理，只用 numpy 做短时傅里叶变换。

模型放哪由用户决定，软件不下载：环境变量 AUDIOFIX_MODEL，用户文件夹里 插件设置/audiofix.json 的「分离模型」，或者本插件文件夹和软件 models 文件夹里的 .onnx。"""
import json
import os
import re
import subprocess
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None
try:
    import onnxruntime
except ImportError:
    onnxruntime = None

from .ff import Bad, HIDE, find_tool

RATE = 44100            # 这类模型按 44.1 kHz 训练
N_FFT, HOP, DIM_F, DIM_T = 6144, 1024, 3072, 256
SZ = HOP * (DIM_T - 1)  # 一片的样本数
TRIM = N_FFT // 2
GEN = SZ - 2 * TRIM     # 一片真正取用的样本数
BIAS = 1.022            # 伴奏估计的系数（这个模型的惯例），人声 = 原信号 - 系数 × 伴奏
MAX_SECONDS = 20 * 60   # 一次最多分离这么长（内存）
HERE = Path(__file__).resolve().parent
PREF = Path('插件设置') / 'audiofix.json'


def search_places():
    """[(来源说明, 目录或文件)]，按优先顺序。"""
    places = []
    env = os.environ.get('AUDIOFIX_MODEL', '').strip()
    if env:
        places.append(('环境变量 AUDIOFIX_MODEL', Path(env)))
    user = os.environ.get('CREATOR_USER_DIR', '').strip()
    if user:
        try:
            given = json.loads((Path(user) / PREF).read_text(encoding='utf-8-sig')).get('分离模型')
        except (OSError, ValueError, AttributeError):
            given = None
        if given:
            places.append((f'用户文件夹里 {PREF.as_posix()} 的「分离模型」', Path(str(given))))
    places += [('插件自己的 models 文件夹', HERE / 'models'), ('软件的 models 文件夹', HERE.parent.parent / 'models')]
    return places


def find_model():
    """(模型文件, 说明) 或 None。给的是文件就直接用，给的是文件夹就找里面名字带 Inst 的 .onnx，没有就取第一个 .onnx。"""
    for why, place in search_places():
        if place.is_file():
            return place, why
        if place.is_dir():
            found = sorted(place.glob('*.onnx'))
            found.sort(key=lambda p: 'inst' not in p.name.lower())
            if found:
                return found[0], why
    return None


def missing_text():
    return ('这台电脑上找不到能用的分离模型，没有分离。需要一个 ONNX 格式的 UVR-MDX-NET-Inst_HQ_3 模型文件（约 66 MB，软件不会自己下载）。'
            '放法三选一：把文件放进软件的 models 文件夹；或者请用户在用户文件夹的 插件设置/audiofix.json 里写 {"分离模型": "模型文件的完整路径"}；'
            '或者设环境变量 AUDIOFIX_MODEL。放好以后再敲同一条命令。'
            '成员自己装不了模型：如实告诉用户这台电脑还没有分离模型、去不掉配乐，把上面的放法给他，等他放好；别反复重试。check、clean、loudness 不受影响，可以先做。')


# 发布包自带的 Python 不带 onnxruntime（在发布包上验到）：装不了它，也找不到 66 MB 的模型，所以先说这一版做不了
# 不叫用户去装、去放模型
NO_RUNTIME = ('这台电脑上的软件没带人声和配乐分离要用的组件（onnxruntime），这一版做不了分离，用户自己也不用去装。'
              '如实告诉用户这一版还去不掉配乐，别反复重试；check、clean、loudness 不受影响，可以先做。')


def open_session(model):
    """onnxruntime 的推理会话；测试把它换成替身。"""
    if onnxruntime is None:
        raise Bad(NO_RUNTIME)
    have = onnxruntime.get_available_providers()
    order = [p for p in ('CUDAExecutionProvider', 'DmlExecutionProvider', 'CPUExecutionProvider') if p in have]
    opts = onnxruntime.SessionOptions()
    opts.intra_op_num_threads = max(1, min(8, (os.cpu_count() or 4) // 2))
    try:
        return onnxruntime.InferenceSession(str(model), sess_options=opts, providers=order)
    except Exception as error:   # 文件坏了、不是 ONNX、版本不认
        raise Bad(f'模型文件 {model.name} 加载不了（{str(error)[:150]}）。确认它是完整的 ONNX 文件，或换一份重新放。') from None


def check_shape(session):
    try:
        shape = list(session.get_inputs()[0].shape)
    except Exception:
        return
    if shape[1:] != [4, DIM_F, DIM_T]:
        raise Bad(f'这个模型的输入是 {shape}，软件只认输入为 [1, 4, {DIM_F}, {DIM_T}] 的那一类（UVR-MDX-NET-Inst_HQ_3）。换这一款，或者请用户另做适配。')


def window():
    return (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(N_FFT) / N_FFT)).astype(np.float64)


def stft(x):
    """x: (声道, 样本) → (声道, 频点, 帧)，等同 torch.stft(center=True, 反射填充, 周期 hann)。"""
    xp = np.pad(x.astype(np.float64), ((0, 0), (TRIM, TRIM)), mode='reflect')
    frames = 1 + (xp.shape[1] - N_FFT) // HOP
    idx = np.arange(N_FFT)[None, :] + HOP * np.arange(frames)[:, None]
    return np.fft.rfft(xp[:, idx] * window(), axis=-1).transpose(0, 2, 1)


def istft(z):
    seg = np.fft.irfft(z.transpose(0, 2, 1), n=N_FFT, axis=-1) * window()
    frames = seg.shape[1]
    length = N_FFT + HOP * (frames - 1)
    out, env, win2 = np.zeros((seg.shape[0], length)), np.zeros(length), window() ** 2
    for t in range(frames):
        out[:, t * HOP:t * HOP + N_FFT] += seg[:, t]
        env[t * HOP:t * HOP + N_FFT] += win2
    out /= np.maximum(env, 1e-11)
    return out[:, TRIM:length - TRIM]


def estimate_music(session, y, progress=None):
    """y: (2, n) 44.1 kHz → 伴奏估计 (2, n)。按片喂给模型。"""
    n = y.shape[1]
    pad = GEN - n % GEN
    padded = np.pad(y, ((0, 0), (TRIM, pad + TRIM)))
    name = session.get_inputs()[0].name
    pieces = []
    for t in range(0, n + pad, GEN):
        z = stft(padded[:, t:t + SZ])                                         # (2, 3073, 256)
        ri = np.stack([z.real, z.imag], axis=1).reshape(1, 4, N_FFT // 2 + 1, DIM_T)[:, :, :DIM_F, :].astype(np.float32)
        ri[:, :, :3, :] = 0
        out = np.asarray(session.run(None, {name: ri})[0])
        out = np.pad(out, ((0, 0), (0, 0), (0, 1), (0, 0))).reshape(2, 2, N_FFT // 2 + 1, DIM_T)
        pieces.append(istft(out[:, 0] + 1j * out[:, 1])[:, TRIM:-TRIM])
        if progress:
            progress(min(1.0, (t + GEN) / (n + pad)))
    return np.concatenate(pieces, axis=1)[:, :n] * BIAS


def read_audio(path, seconds):
    """用 ffmpeg 解成 44.1 kHz 双声道浮点，(2, 样本)。单声道复制成两边。"""
    cmd = [find_tool('ffmpeg'), '-v', 'error', '-nostdin', '-i', str(path), '-map', '0:a:0', '-vn', '-t', str(seconds), '-ar', str(RATE), '-ac', '2', '-f', 'f32le', '-']
    done = subprocess.run(cmd, capture_output=True, creationflags=HIDE, stdin=subprocess.DEVNULL)
    if done.returncode != 0 or not done.stdout:
        text = done.stderr.decode('utf-8', 'replace').strip().splitlines()
        raise Bad(f'ffmpeg 读不出这个文件的声音：{text[-1][:200] if text else "没有输出"}。确认它有音轨、文件没坏。')
    return np.frombuffer(done.stdout, dtype='<f4').reshape(-1, 2).T.astype(np.float64)


def write_wav(path, x):
    """x: (2, n) 44.1 kHz 浮点 → 48 kHz 24 位 wav。峰值到了满幅就整体压到 -1 dBFS，并回报压了多少 dB（没压回 0）。"""
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    cut = 0.0
    if peak >= 0.999:
        cut = 20 * np.log10(0.891 / peak)
        x = x * (0.891 / peak)
    raw = np.ascontiguousarray(x.T.astype('<f4')).tobytes()
    cmd = [find_tool('ffmpeg'), '-v', 'error', '-nostdin', '-y', '-f', 'f32le', '-ar', str(RATE), '-ac', '2', '-i', '-', '-ar', '48000', '-c:a', 'pcm_s24le', str(path)]
    done = subprocess.run(cmd, input=raw, capture_output=True, creationflags=HIDE)
    if done.returncode != 0:
        raise Bad(f'写 wav 失败：{done.stderr.decode("utf-8", "replace").strip()[-200:]}')
    return cut


def separate(src, voice_path, music_path, model, progress=None):
    """分离 src，写人声和伴奏两个 wav。回 (秒数, 人声压了几 dB, 伴奏压了几 dB)。"""
    if np is None:
        raise Bad('这台电脑的 Python 没装 numpy，分离做不了。请用户装好（pip install numpy）后再试。')
    session = open_session(model)
    check_shape(session)
    y = read_audio(src, MAX_SECONDS)
    music = estimate_music(session, y, progress)
    return y.shape[1] / RATE, write_wav(voice_path, y - music), write_wav(music_path, music)
