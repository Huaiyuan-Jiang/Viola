"""本机配音：sherpa-onnx 的 C 接口加 Kokoro v1.1-zh（中文男女声 100 种，英文 3 种），只用标准库和 ctypes。p_local.py 起它，一次念完一批句子：

    python -B tts_local.py 配音程序文件夹 任务.json

任务.json：{"sid": 说话人编号, "speed": 语速, "threads": 线程数, "items": [{"text": 要念的字, "out": 存成的 wav}]}。
每念好一句写好那个 wav（24 kHz 单声道 16 位），标准输出打一行 {"done": 序号, "seconds": 时长}；出错时标准错误写一句话，退出码 30 缺文件、31 起不来、32 念不出。
配音程序文件夹（软件代装在 <代装程序>/voice-local，登记在 shell/installables.json）里要有 sherpa-onnx-c-api.dll、onnxruntime.dll、
c-api.h（和 dll 同一版的头文件，结构体照它现生成）、kokoro/ 下的 model.int8.onnx、voices.bin、tokens.txt、lexicon-zh.txt、lexicon-us-en.txt。
"""
import array
import ctypes
import json
import os
import re
import sys
import wave
from pathlib import Path

MAC = sys.platform == 'darwin'   # 苹果版的运行库是 .dylib，同一家、同一版
C_LIB, C_HEADER = ('libsherpa-onnx-c-' + 'ap' + 'i.dylib' if MAC else 'sherpa-onnx-c-' + 'ap' + 'i.dll'), 'c-' + 'ap' + 'i.h'
FILES = (C_LIB, 'libonnxruntime.dylib' if MAC else 'onnxruntime.dll', C_HEADER, 'kokoro/model.int8.onnx', 'kokoro/voices.bin', 'kokoro/tokens.txt', 'kokoro/lexicon-zh.txt')
SCALARS = {'int32_t': ctypes.c_int32, 'int64_t': ctypes.c_int64, 'float': ctypes.c_float, 'double': ctypes.c_double}


def parse_header(text):
    """c-api.h 里所有 typedef struct X {...} X; 的字段：{名字: [(类型文字, 字段名)]}（和 material 的本机转写同一个做法）。"""
    text = re.sub(r'//[^\n]*', '', re.sub(r'/\*.*?\*/', '', text, flags=re.S))
    out = {}
    for m in re.finditer(r'typedef\s+struct\s+(\w+)\s*\{(.*?)\}\s*(\w+)\s*;', text, flags=re.S):
        fields = [re.match(r'(.*?)(\w+)$', d) for d in (' '.join(x.split()) for x in m.group(2).split(';')) if d]
        out[m.group(3)] = [(f.group(1).strip(), f.group(2)) for f in fields]
    return out


class Structs:
    def __init__(self, header):
        self.raw, self.made = parse_header(header), {}

    def __getitem__(self, name):
        if name not in self.made:
            if name not in self.raw:
                raise SystemExit(fail(31, f'头文件里没有 {name}，和配音程序不是同一版。'))
            cls = type(name, (ctypes.Structure,), {})
            self.made[name] = cls
            cls._fields_ = [(field, self.ctype(kind)) for kind, field in self.raw[name]]
        return self.made[name]

    def ctype(self, kind):
        k = kind.replace('const', '').strip()
        stars, base = k.count('*'), k.replace('*', '').strip()
        if stars == 0:
            return SCALARS[base] if base in SCALARS else self[base]
        if base == 'char' and stars == 1:
            return ctypes.c_char_p
        if base in SCALARS and stars == 1:
            return ctypes.POINTER(SCALARS[base])
        return ctypes.c_void_p


def fail(code, text):
    sys.stderr.write(text + '\n')
    return code


def setf(obj, path, value, keep):
    parts = path.split('.')
    for p in parts[:-1]:
        obj = getattr(obj, p)
    if isinstance(value, str):
        value = value.encode('utf-8')
        keep.append(value)
    setattr(obj, parts[-1], value)


def main(argv):
    folder, job = Path(argv[0]).absolute(), json.loads(Path(argv[1]).read_text(encoding='utf-8'))
    missing = [f for f in FILES if not (folder / f).is_file()]
    if missing:
        return fail(30, '本机配音没装全，缺 ' + '、'.join(missing))
    if hasattr(os, 'add_dll_directory'):
        os.add_dll_directory(str(folder))
    try:
        lib = ctypes.CDLL(str(folder / C_LIB))
    except OSError as error:
        return fail(31, f'本机配音的程序起不来（{type(error).__name__}）。')
    S, vp, keep = Structs((folder / C_HEADER).read_text(encoding='utf-8', errors='replace')), ctypes.c_void_p, []
    lib.SherpaOnnxCreateOfflineTts.restype, lib.SherpaOnnxCreateOfflineTts.argtypes = vp, [ctypes.POINTER(S['SherpaOnnxOfflineTtsConfig'])]
    gen = lib.SherpaOnnxOfflineTtsGenerateWithConfig
    gen.restype, gen.argtypes = ctypes.POINTER(S['SherpaOnnxGeneratedAudio']), [vp, ctypes.c_char_p, ctypes.POINTER(S['SherpaOnnxGenerationConfig']), vp, vp]
    lib.SherpaOnnxDestroyOfflineTtsGeneratedAudio.argtypes = [vp]
    lib.SherpaOnnxDestroyOfflineTts.argtypes = [vp]
    os.chdir(folder)   # 模型文件用相对路径给：sherpa 里读 .fst 的那段按系统代码页开文件，程序文件夹的路径里有中文（比如「小薇」）就打不开
    k = Path('kokoro')
    cfg = S['SherpaOnnxOfflineTtsConfig']()
    lexicons = ','.join(str(k / f) for f in ('lexicon-us-en.txt', 'lexicon-zh.txt') if (k / f).is_file())
    fsts = ','.join(str(k / f) for f in ('date-zh.fst', 'phone-zh.fst', 'number-zh.fst') if (k / f).is_file())
    for path, value in (('model.kokoro.model', str(k / 'model.int8.onnx')), ('model.kokoro.voices', str(k / 'voices.bin')),
                        ('model.kokoro.tokens', str(k / 'tokens.txt')), ('model.kokoro.lexicon', lexicons), ('model.kokoro.length_scale', 1.0),
                        ('model.num_threads', int(job.get('threads') or 4)), ('model.provider', 'cpu'), ('model.debug', 0),
                        ('rule_fsts', fsts), ('max_num_sentences', 1)):
        setf(cfg, path, value, keep)
    tts = lib.SherpaOnnxCreateOfflineTts(ctypes.byref(cfg))
    if not tts:
        return fail(31, '本机配音的模型读不进来（文件坏了，或者和程序不配）。')
    g = S['SherpaOnnxGenerationConfig']()
    g.silence_scale, g.speed, g.sid = 0.2, float(job.get('speed') or 1.0), int(job.get('sid') or 0)
    for i, item in enumerate(job['items']):
        audio = gen(tts, item['text'].encode('utf-8'), ctypes.byref(g), None, None)
        if not audio or audio.contents.n <= 0:
            return fail(32, f'第 {i + 1} 句念不出声音（这句里可能全是模型不认识的字）。')
        n, rate = audio.contents.n, audio.contents.sample_rate
        samples = audio.contents.samples
        pcm = array.array('h', (max(-32768, min(32767, int(samples[j] * 32767))) for j in range(n)))
        lib.SherpaOnnxDestroyOfflineTtsGeneratedAudio(audio)
        tmp = Path(item['out'] + '.part')
        with wave.open(str(tmp), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(pcm.tobytes())
        os.replace(tmp, item['out'])
        print(json.dumps(dict(done=i, seconds=round(n / rate, 3))), flush=True)
    lib.SherpaOnnxDestroyOfflineTts(tts)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
