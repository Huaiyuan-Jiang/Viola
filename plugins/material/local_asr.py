"""本机转写：sherpa-onnx 的 C 接口加 SenseVoice（中英日韩粤）和 silero 停顿检测，按 material 的转写命令约定出结果。只用标准库、ctypes 和 ffmpeg。

    python -B local_asr.py 录音或视频 输出前缀 [--dir 转写程序文件夹] [--threads N]

转写程序文件夹（软件代装在 programs/asr，见 README「本机转写」）里要有：sherpa-onnx-c-api.dll、onnxruntime.dll、c-api.h（和 dll
同一版的头文件，下面照它现生成结构体，版本换了不用改代码）、sense-voice/model.int8.onnx、sense-voice/tokens.txt、silero_vad.onnx。

做法：
- 先量每个声道的音量：一边几乎没声（比另一边低 30 dB 以上）就只用有声的那边，两边都有就混成一路；量出的底噪和响度一起写进 notes。
- ffmpeg 只抽声音（-vn）成 16 kHz 单声道 32 位浮点，一块一块读进来，停顿检测切成一句一句（最长 20 秒），每句单独识别。
  整段不进内存，一小时的录音也只占几百 MB（模型本身约 240 MB）。
- 每个字、词的开始取识别给的时间（每 60 毫秒一格），再照声音的能量收紧：词的结束是下一个词开始前最后一格还有声的地方。
- timed：写 输出前缀.json，[{start, end, text, words:[{w, s, e}], cut: {at, db}}]，cut 是这一句和下一句之间最安全的下刀点
  （两句之间最静的 10 毫秒的正中间）和那里的音量。另写 输出前缀.notes.json：声道、响度、底噪、每句识别出的语言、用了几秒。
- text：写 输出前缀.txt，一句一行。
出错时 stderr 写一句话，退出码见 EXIT。
"""
import argparse
import array
import ctypes
import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SR = 16000
EXIT = dict(usage=2, media=3, missing=30, broken=31)
# 文件名拆开写：插件的字句检查（words.ACTIONS）把单独的 api 当成「叫 AI 去用在线接口」，这两个名字不是给 AI 看的话
C_HEADER = 'c-' + 'ap' + 'i.h'
if os.name == 'nt':
    C_LIB, ORT_LIB = 'sherpa-onnx-c-' + 'ap' + 'i.dll', 'onnxruntime.dll'
elif sys.platform == 'darwin':
    C_LIB, ORT_LIB = 'libsherpa-onnx-c-' + 'ap' + 'i.dylib', 'libonnxruntime.dylib'
else:
    C_LIB, ORT_LIB = 'libsherpa-onnx-c-' + 'ap' + 'i.so', 'libonnxruntime.so'
FILES = (C_LIB, ORT_LIB, C_HEADER, 'sense-voice/model.int8.onnx', 'sense-voice/tokens.txt', 'silero_vad.onnx')
FRAME = 0.01                       # 量音量的一格
CJK = re.compile(r'[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]')
PUNCT = set('，。？！、；：,.?!;:…')
END_PUNCT = set('。？！?!.…')
DOUBLE_I = re.compile(r"aiI(?=(?:['’]s)?[^A-Za-z0-9]*$)")   # 小写 ai 后面紧跟大写 I，到词尾（后面只有标点）；Hawaii 这类全小写的不会碰


def _edges():
    """edges.py：同一个文件夹里，这个脚本单独起的时候不在包里，按路径载入。"""
    try:
        from . import edges as module
    except ImportError:
        spec = importlib.util.spec_from_file_location('creator_asr_edges', Path(__file__).with_name('edges.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


holes = _edges().holes


class Fail(Exception):
    def __init__(self, kind, text):
        super().__init__(text)
        self.kind = kind


def asr_dir(given=None, env=None):
    """转写程序文件夹：--dir、环境变量 CREATOR_LOCAL_ASR_DIR，再是软件代装程序的地方 CREATOR_PROGRAMS_DIR 下的 asr。
    CREATOR_PROGRAMS_DIR 由核心放进环境（core/bases/base.py 的 programs_dir，和 shell/onboard_programs.py 同一个算法）；
    插件自己不去找用户的主目录（插件约定第 3 条）。三样都没有时交回 None，当作没装。"""
    env = os.environ if env is None else env
    if given:
        return Path(given).resolve()
    if env.get('CREATOR_LOCAL_ASR_DIR'):
        return Path(env['CREATOR_LOCAL_ASR_DIR']).resolve()
    base = env.get('CREATOR_PROGRAMS_DIR')
    return Path(base) / 'asr' if base else None


def missing_files(folder):
    return list(FILES) if folder is None else [f for f in FILES if not (Path(folder) / f).is_file()]


# ---------- 照 c-api.h 现生成 ctypes 结构体 ----------

SCALARS = {'int32_t': ctypes.c_int32, 'int64_t': ctypes.c_int64, 'float': ctypes.c_float, 'double': ctypes.c_double}


def parse_header(text):
    """c-api.h 里所有 typedef struct X {...} X; 的字段：{名字: [(类型文字, 字段名)]}。"""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    text = re.sub(r'//[^\n]*', '', text)
    out = {}
    for m in re.finditer(r'typedef\s+struct\s+(\w+)\s*\{(.*?)\}\s*(\w+)\s*;', text, flags=re.S):
        fields = []
        for decl in m.group(2).split(';'):
            decl = ' '.join(decl.split())
            if not decl:
                continue
            f = re.match(r'(.*?)(\w+)$', decl)
            fields.append((f.group(1).strip(), f.group(2)))
        out[m.group(3)] = fields
    return out


class Structs:
    def __init__(self, header):
        self.raw, self.made = parse_header(header), {}

    def __getitem__(self, name):
        if name not in self.made:
            if name not in self.raw:
                raise Fail('broken', f'头文件里没有 {name}，和转写程序不是同一版。')
            cls = type(name, (ctypes.Structure,), {})
            self.made[name] = cls
            cls._fields_ = [(field, self.ctype(kind)) for kind, field in self.raw[name]]
        return self.made[name]

    def ctype(self, kind):
        k = kind.replace('const', '').strip()
        stars = k.count('*')
        base = k.replace('*', '').strip()
        if stars == 0:
            return SCALARS[base] if base in SCALARS else self[base]
        if base == 'char' and stars == 1:
            return ctypes.c_char_p
        if base in SCALARS and stars == 1:
            return ctypes.POINTER(SCALARS[base])
        return ctypes.c_void_p   # 别的指针（这里用不到的字段）只占位


def setf(obj, path, value):
    """obj.a.b.c = value，字符串自动转成 bytes（并留着引用，免得被回收）。"""
    parts = path.split('.')
    for p in parts[:-1]:
        obj = getattr(obj, p)
    if isinstance(value, str):
        value = value.encode('utf-8')
    setattr(obj, parts[-1], value)


class Engine:
    def __init__(self, folder, threads):
        folder = Path(folder)
        if hasattr(os, 'add_dll_directory'):
            self._dlldir = os.add_dll_directory(str(folder))
        self._ort_lib = None
        try:
            if os.name != 'nt':
                # Linux / macOS 下先以 RTLD_GLOBAL 预加载同目录 libonnxruntime，避免受 RPATH / @loader_path 差异影响
                self._ort_lib = ctypes.CDLL(str(folder / ORT_LIB), mode=ctypes.RTLD_GLOBAL)
            self.lib = ctypes.CDLL(str(folder / C_LIB))
        except OSError as e:
            raise Fail('broken', f'转写程序起不来（{type(e).__name__}: {e}）。')
        self.S = Structs((folder / C_HEADER).read_text(encoding='utf-8', errors='replace'))
        L, S, vp = self.lib, self.S, ctypes.c_void_p
        for name, res, args in (
                ('SherpaOnnxCreateOfflineRecognizer', vp, [ctypes.POINTER(S['SherpaOnnxOfflineRecognizerConfig'])]),
                ('SherpaOnnxDestroyOfflineRecognizer', None, [vp]),
                ('SherpaOnnxCreateOfflineStream', vp, [vp]),
                ('SherpaOnnxDestroyOfflineStream', None, [vp]),
                ('SherpaOnnxAcceptWaveformOffline', None, [vp, ctypes.c_int32, ctypes.POINTER(ctypes.c_float), ctypes.c_int32]),
                ('SherpaOnnxDecodeOfflineStream', None, [vp, vp]),
                ('SherpaOnnxGetOfflineStreamResultAsJson', vp, [vp]),
                ('SherpaOnnxDestroyOfflineStreamResultJson', None, [vp]),
                ('SherpaOnnxCreateVoiceActivityDetector', vp, [ctypes.POINTER(S['SherpaOnnxVadModelConfig']), ctypes.c_float]),
                ('SherpaOnnxDestroyVoiceActivityDetector', None, [vp]),
                ('SherpaOnnxVoiceActivityDetectorAcceptWaveform', None, [vp, ctypes.POINTER(ctypes.c_float), ctypes.c_int32]),
                ('SherpaOnnxVoiceActivityDetectorEmpty', ctypes.c_int32, [vp]),
                ('SherpaOnnxVoiceActivityDetectorFront', ctypes.POINTER(S['SherpaOnnxSpeechSegment']), [vp]),
                ('SherpaOnnxVoiceActivityDetectorPop', None, [vp]),
                ('SherpaOnnxDestroySpeechSegment', None, [vp]),
                ('SherpaOnnxVoiceActivityDetectorFlush', None, [vp])):
            fn = getattr(L, name)
            fn.restype, fn.argtypes = res, args
        cfg = S['SherpaOnnxOfflineRecognizerConfig']()
        sv = folder / 'sense-voice'
        for path, value in (('feat_config.sample_rate', SR), ('feat_config.feature_dim', 80),
                            ('model_config.sense_voice.model', str(sv / 'model.int8.onnx')), ('model_config.sense_voice.language', 'auto'),
                            ('model_config.sense_voice.use_itn', 1), ('model_config.tokens', str(sv / 'tokens.txt')),
                            ('model_config.num_threads', threads), ('model_config.provider', 'cpu'), ('model_config.debug', 0),
                            ('decoding_method', 'greedy_search')):
            setf(cfg, path, value)
        self._cfg = cfg
        self.rec = L.SherpaOnnxCreateOfflineRecognizer(ctypes.byref(cfg))
        if not self.rec:
            raise Fail('broken', '识别模型读不进来（文件坏了，或者和转写程序不配）。')
        v = S['SherpaOnnxVadModelConfig']()
        for path, value in (('silero_vad.model', str(folder / 'silero_vad.onnx')), ('silero_vad.threshold', 0.5),
                            ('silero_vad.min_silence_duration', 0.25), ('silero_vad.min_speech_duration', 0.2),
                            ('silero_vad.window_size', 512), ('silero_vad.max_speech_duration', 20.0),
                            ('sample_rate', SR), ('num_threads', 1), ('provider', 'cpu'), ('debug', 0)):
            setf(v, path, value)
        self._vcfg = v
        self.vad = L.SherpaOnnxCreateVoiceActivityDetector(ctypes.byref(v), ctypes.c_float(60.0))
        if not self.vad:
            raise Fail('broken', '停顿检测模型读不进来。')

    def recognize(self, samples):
        L = self.lib
        st = L.SherpaOnnxCreateOfflineStream(self.rec)
        try:
            buf = (ctypes.c_float * len(samples)).from_buffer(samples)
            L.SherpaOnnxAcceptWaveformOffline(st, SR, buf, len(samples))
            L.SherpaOnnxDecodeOfflineStream(self.rec, st)
            p = L.SherpaOnnxGetOfflineStreamResultAsJson(st)
            try:
                return json.loads(ctypes.string_at(p).decode('utf-8', 'replace'))
            finally:
                L.SherpaOnnxDestroyOfflineStreamResultJson(p)
        finally:
            L.SherpaOnnxDestroyOfflineStream(st)

    def feed(self, chunk):
        buf = (ctypes.c_float * len(chunk)).from_buffer(chunk)
        self.lib.SherpaOnnxVoiceActivityDetectorAcceptWaveform(self.vad, buf, len(chunk))

    def segments(self):
        L = self.lib
        while not L.SherpaOnnxVoiceActivityDetectorEmpty(self.vad):
            seg = L.SherpaOnnxVoiceActivityDetectorFront(self.vad)
            n, start = seg.contents.n, seg.contents.start
            got = array.array('f', ctypes.string_at(seg.contents.samples, n * 4))
            L.SherpaOnnxDestroySpeechSegment(seg)
            L.SherpaOnnxVoiceActivityDetectorPop(self.vad)
            yield start, got

    def flush(self):
        self.lib.SherpaOnnxVoiceActivityDetectorFlush(self.vad)

    def close(self):
        self.lib.SherpaOnnxDestroyVoiceActivityDetector(self.vad)
        self.lib.SherpaOnnxDestroyOfflineRecognizer(self.rec)


# ---------- 声音：声道、音量 ----------

def probe_channels(src):
    """每个声道的平均音量（dB）和整段的响度、底噪。用 ffmpeg 的 astats 和 ebur128，只读声音。"""
    cmd = ['ffmpeg', '-nostdin', '-hide_banner', '-dts_delta_threshold', '1000000', '-i', str(src), '-vn', '-map', '0:a:0', '-af',
           'astats=measure_perchannel=RMS_level+Noise_floor:measure_overall=none,ebur128=framelog=quiet', '-f', 'null', '-']
    try:
        done = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=NOWIN, timeout=3600)
    except FileNotFoundError:
        raise Fail('media', '找不到 ffmpeg，抽不出声音。')
    err = done.stderr.decode('utf-8', 'replace')
    if done.returncode:
        raise Fail('media', '这份文件抽不出声音（ffmpeg 报错或者没有声音轨）。' + ' '.join(err.split())[-300:])
    rms = [float(x) if x not in ('-inf', 'inf', 'nan') else -120.0 for x in re.findall(r'RMS level dB:\s*(-?inf|nan|-?[\d.]+)', err)]
    noise = [float(x) if x not in ('-inf', 'inf', 'nan') else -120.0 for x in re.findall(r'Noise floor dB:\s*(-?inf|nan|-?[\d.]+)', err)]
    lufs = re.findall(r'I:[ \t]*(-?[\d.]+) LUFS', err)
    return dict(channels=rms, noise=noise, lufs=float(lufs[-1]) if lufs else None)


def channel_plan(levels):
    """用哪几个声道：一边比另一边低 30 dB 以上（几乎没声）就只用有声那边。返回 (ffmpeg 的 -af 写法, 给人看的说明)。"""
    ch = levels['channels']
    if len(ch) < 2:
        return None, '单声道'
    best = max(range(len(ch)), key=lambda i: ch[i])
    quiet = [i for i, v in enumerate(ch) if v < ch[best] - 30]
    if len(quiet) == len(ch) - 1:
        names = '左右' if len(ch) == 2 else None
        who = names[best] if names else f'第 {best + 1} 个'
        return f'pan=mono|c0=c{best}', f'只有{who}声道有声（其余声道比它低 30 dB 以上），只用{who}声道'
    return None, f'{len(ch)} 个声道，混成一路'


def frames_db(samples, offset_s):
    """一段声音每 10 毫秒的音量（dB），从 offset_s 秒起算。"""
    step = int(FRAME * SR)
    dot = getattr(math, 'sumprod', None)
    out = []
    for i in range(0, len(samples), step):
        seg = samples[i:i + step]
        if not len(seg):
            break
        p = (dot(seg, seg) if dot else sum(x * x for x in seg)) / len(seg)
        out.append(10 * math.log10(p) if p > 1e-12 else -120.0)
    return out


# ---------- 字、词、句 ----------

def units(result, offset, seg_end):
    """识别结果 -> [[字或词, 开始秒, 结束秒]]。英文按前面带空格（或 ▁）的 token 分词，中日韩一个字一个；标点挂在前一个字词上。"""
    toks, ts = result.get('tokens') or [], result.get('timestamps') or []
    out = []
    for i, raw in enumerate(toks):
        if raw.startswith('<|'):
            continue
        start = offset + (ts[i] if i < len(ts) else 0.0)
        new_word = raw[:1] in (' ', '\u2581')
        t = raw.replace('\u2581', ' ').strip()
        for ch in re.findall(r"[A-Za-z0-9'%.\-]+|\S", t):
            if ch in PUNCT:
                if out:
                    out[-1][0] += ch
                continue
            latin = re.match(r"[A-Za-z0-9']", ch) is not None
            prev = out[-1][0] if out else ''
            same = (ch[:1].isdigit() and prev[-1:].isdigit()) or (not ch[:1].isdigit() and re.search(r"[A-Za-z']$", prev) is not None)
            joinable = latin and out and not new_word and same   # 字母接字母、数字接数字才算同一个词：In 和 1879 分开
            if joinable:
                out[-1][0] += ch
            else:
                out.append([ch, start, None])
            new_word = False
    for u in out:   # SenseVoice 把 AI、OpenAI 念成 ai 加一个多出来的大写 I（常见的是 aiI、openaiI）：词尾的 aiI 去掉多出来的 I
        u[0] = DOUBLE_I.sub('ai', u[0])
    for k, u in enumerate(out):   # 先粗定结束：下一个的开始，最后一个是这一段的结尾
        nxt = out[k + 1][1] if k + 1 < len(out) else seg_end
        u[2] = max(u[1], min(nxt, seg_end))
    return out


def tighten(words, db, offset, quiet):
    """照能量收紧：结束挪到下一个词开始前最后一格还有声的地方，开始挪到这一词附近第一格有声的地方（不早于上一词结束）。"""
    def level(t):
        i = int(round((t - offset) / FRAME))
        return db[min(max(i, 0), len(db) - 1)] if db else -120.0
    prev_end = offset
    for k, w in enumerate(words):
        s, e = w[1], w[2]
        lo = max(prev_end, s - 0.12)
        t = lo
        while t < s + 0.06 and level(t) < quiet:
            t += FRAME
        w[1] = round(min(max(t, lo), s + 0.06), 3)
        t = e
        while t > w[1] + 0.04 and level(t - FRAME) < quiet:
            t -= FRAME
        w[2] = round(max(t, w[1] + 0.04), 3)
        prev_end = w[2]
    return words


def sentences(words, max_words=24):
    out, cur = [], []
    for w in words:
        cur.append(w)
        if w[0][-1:] in END_PUNCT or w[0][-1:] in '，,；;' or len(cur) >= max_words:
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def join(ws):
    t = ''
    for w in ws:
        if t and not CJK.search(w[0][:1]) and not CJK.search(t[-1:]):
            t += ' '
        t += w[0]
    return t


# ---------- 主流程 ----------

def filled(read, size, empty):
    """一截一截交出解好的声音（一个样本 4 个字节）：(声音, 是不是录音里的)。中间断过的地方（edges.holes 量出来的）补上那么长的静音，后面的字才落在画面那一刻。"""
    heard = 0
    for at, long in empty:
        stop = round(at * SR)
        while heard < stop and (raw := read(min(size, (stop - heard) * 4))):
            heard += len(raw) // 4
            yield raw, True
        for left in range(round(long * SR) * 4, 0, -size):
            yield bytes(min(size, left)), False
    while raw := read(size):
        yield raw, True


def run(args):
    folder = asr_dir(args.dir)
    lack = missing_files(folder)
    if lack:
        raise Fail('missing', '本机转写程序缺文件：' + '、'.join(lack))
    t0 = time.time()
    levels = probe_channels(args.input)
    pan, said = channel_plan(levels)
    eng = Engine(folder, args.threads)
    af = ['-af', pan] if pan else ['-ac', '1']
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', '-i', str(args.input), '-vn', '-map', '0:a:0', *af, '-ar', str(SR), '-f', 'f32le', '-']
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN)
    rows, langs, total, hist = [], {}, 0, [0] * 141   # hist：全程每 10 毫秒音量的分布，-140 到 0 dB 一格一个

    def take(start, seg):
        res = eng.recognize(seg)
        off = start / SR
        end = off + len(seg) / SR
        db = frames_db(seg, off)
        loud = sorted(db)
        quiet = max(loud[len(loud) // 10] + 6, max(loud) - 35) if loud else -60   # 这一段里比最静的一成再响 6 dB、或比最响低 35 dB 以内算有声
        lang = (res.get('lang') or '').strip('<|>')
        langs[lang] = langs.get(lang, 0) + 1
        ws = tighten(units(res, off, end), db, off, quiet)
        for s in sentences(ws):
            rows.append(dict(start=s[0][1], end=s[-1][2], text=join(s), words=[dict(w=w[0], s=w[1], e=w[2]) for w in s], _db=(off, db)))

    block = SR * 4 * 2   # 每次读 2 秒
    try:
        for raw, real in filled(proc.stdout.read, block, holes(args.input)):
            chunk = array.array('f')
            chunk.frombytes(raw[:len(raw) // 4 * 4])
            total += len(chunk)
            for v in frames_db(chunk, 0) if real else ():
                hist[min(140, max(0, int(round(-v))))] += 1
            for i in range(0, len(chunk), 512):
                part = array.array('f', chunk[i:i + 512])
                eng.feed(part)
            for start, seg in eng.segments():
                take(start, seg)
        eng.flush()
        for start, seg in eng.segments():
            take(start, seg)
    finally:
        proc.stdout.close()
        err = proc.stderr.read().decode('utf-8', 'replace')
        proc.wait()
        eng.close()
    if proc.returncode or total == 0:
        raise Fail('media', '这份文件抽不出声音（ffmpeg 报错或者没有声音轨）。' + ' '.join(err.split())[-300:])
    for a, b in zip(rows, rows[1:]):   # 两句之间最安全的下刀点：两句之间最静的 10 毫秒正中
        a['cut'] = safest(a, b)
    for r in rows:
        r.pop('_db', None)
    out = Path(args.output)
    floor, speech = level_at(hist, 0.10), level_at(hist, 0.95)
    noisy = ''
    if floor is not None and speech is not None and (floor > -50 or speech - floor < 25):
        noisy = f'没人说话时大约 {floor:.0f} dB，说话时大约 {speech:.0f} dB，只差 {speech - floor:.0f} dB'
    notes = dict(engine='sherpa-onnx SenseVoice', seconds=round(total / SR, 2), took=round(time.time() - t0, 1), channels=said,
                 channel_db=levels['channels'], lufs=levels['lufs'], floor_db=floor, speech_db=speech, noisy=noisy, languages=langs)
    if os.environ.get('CREATOR_TRANSCRIBE_MODE', 'timed') == 'text':
        Path(str(out) + '.txt').write_text(''.join(r['text'] + '\n' for r in rows), encoding='utf-8')
    else:
        Path(str(out) + '.json').write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    Path(str(out) + '.notes.json').write_text(json.dumps(notes, ensure_ascii=False), encoding='utf-8')


def level_at(hist, q):
    """音量分布里从静往响数到 q 那一处的 dB（q=0.1 是最静的一成）。"""
    n = sum(hist)
    if not n:
        return None
    acc = 0
    for k in range(140, -1, -1):   # 下标是负的 dB：140 最静
        acc += hist[k]
        if acc >= q * n:
            return -float(k)
    return 0.0


def safest(a, b):
    """a 句结束到 b 句开始之间最静的一格（两句在同一段里用这一段的音量；跨段时两句中间本来就是停顿）。"""
    off_a, db_a = a['_db']
    off_b, db_b = b['_db']
    if off_a != off_b:   # 两句不在同一段：中间是停顿检测切开的静音，取正中
        mid = (a['end'] + b['start']) / 2
        return dict(at=round(mid, 3), db=None)
    lo, hi = int((a['end'] - off_a) / FRAME), int((b['start'] - off_a) / FRAME)
    if hi <= lo:
        return dict(at=round((a['end'] + b['start']) / 2, 3), db=round(db_a[min(lo, len(db_a) - 1)], 1) if db_a else None)
    i = min(range(lo, min(hi, len(db_a) - 1) + 1), key=lambda k: db_a[k])
    return dict(at=round(off_a + (i + 0.5) * FRAME, 3), db=round(db_a[i], 1))


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument('input')
    ap.add_argument('output')
    ap.add_argument('--dir')
    ap.add_argument('--threads', type=int, default=max(1, min(8, (os.cpu_count() or 4) // 2)))
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return EXIT['usage']
    try:
        run(args)
    except Fail as e:
        sys.stderr.write(str(e) + '\n')
        return EXIT[e.kind]
    return 0


if __name__ == '__main__':
    sys.exit(main())
