"""本机配音：在这台电脑上念，不花钱、不联网、不要 Key。程序和模型软件不随包带，第一次用时成员运行 get 本机配音，
软件从官方地址下好装在代装程序文件夹的 voice-local 里（登记在 shell/installables.json）。念的是 tts_local.py，在子进程里跑，
一批句子只载入一次模型；一次最多念 BUDGET 秒，没念完的下次用同一条命令接着念（念好的有缓存）。"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .net import Bad

NAME = 'local'
KEY_FILE = None
LOCAL = True
DEFAULT_MODEL = 'kokoro-v1.1-zh'
MAX_TEXT = 400
BUDGET = 75   # 一条命令最多念这么久（秒）；念完还要转码、量时长、接整段，插件一次调用要在两分钟内回
CONVERT_BY = 95   # 从开念算起，过了这么久没转完的句子下次再念
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
SCRIPT = Path(__file__).with_name('tts_local.py')
FILES = (*(('libsherpa-onnx-c-' + 'ap' + 'i.dylib', 'libonnxruntime.dylib') if sys.platform == 'darwin' else ('sherpa-onnx-c-' + 'ap' + 'i.dll', 'onnxruntime.dll')), 'c-' + 'ap' + 'i.h', 'kokoro/model.int8.onnx', 'kokoro/voices.bin', 'kokoro/tokens.txt', 'kokoro/lexicon-zh.txt')
# Kokoro v1.1-zh 的说话人编号（sherpa-onnx 文档 kokoro-multi-lang-v1_1）：0、1 美式英语女声，2 英式英语女声，3 到 57 中文女声，58 到 102 中文男声
ZF = ('001 002 003 004 005 006 007 008 017 018 019 021 022 023 024 026 027 028 032 036 038 039 040 042 043 044 046 047 048 049 051 059 '
      '060 067 070 071 072 073 074 075 076 077 078 079 083 084 085 086 087 088 090 092 093 094 099').split()
ZM = ('009 010 011 012 013 014 015 016 020 025 029 030 031 033 034 035 037 041 045 050 052 053 054 055 056 057 058 061 062 063 064 065 '
      '066 068 069 080 081 082 089 091 095 096 097 098 100').split()
SPEAKERS = {'af_maple': 0, 'af_sol': 1, 'bf_vale': 2, **{f'zf_{n}': 3 + i for i, n in enumerate(ZF)}, **{f'zm_{n}': 58 + i for i, n in enumerate(ZM)}}
PLAIN = {'女声': 'zf_001', '女': 'zf_001', '女生': 'zf_001', '中文女声': 'zf_001', '男声': 'zm_009', '男': 'zm_009', '男生': 'zm_009', '中文男声': 'zm_009', '英文女声': 'af_maple'}
NOT_READY = '还没装本机配音（约 165 MB，只装一次，不花钱）。先运行小工具命令 get 本机配音，装好后再运行这条命令。'


def folder(env=None):
    env = os.environ if env is None else env
    if env.get('CREATOR_LOCAL_TTS_DIR'):
        return Path(env['CREATOR_LOCAL_TTS_DIR'])
    return Path(env['CREATOR_PROGRAMS_DIR']) / 'voice-local' if env.get('CREATOR_PROGRAMS_DIR') else None


def ready(env=None):
    top = folder(env)
    return top is not None and all((top / f).is_file() for f in FILES)


def speaker(voice):
    """音色写法：女声、男声，或者 zf_001、zm_009 这样的名字，或者 0 到 102 的编号。回 (名字, 编号)。"""
    name = PLAIN.get(voice, voice)
    if name in SPEAKERS:
        return name, SPEAKERS[name]
    if voice.isdigit() and int(voice) < len(SPEAKERS):
        return next(n for n, i in SPEAKERS.items() if i == int(voice)), int(voice)
    raise Bad(f'本机配音没有「{voice}」这个音色。改用「女声」「男声」或 zf_001 这类名字，运行 voice 音色 可看全部。')


def estimate(text):
    return 0


def voices(key, call):
    rows = [dict(id=n, name='中文女声' if n.startswith('zf') else '中文男声' if n.startswith('zm') else '英文女声', kind='本机') for n in SPEAKERS]
    return rows


def quota(key, call):
    raise Bad('本机配音不花钱，没有额度。')


def synth(key, call, voice, text, model):
    raise Bad('本机配音一次念一批，走 batch。')


def batch(items, sounds, voice, convert, stopping=None):
    """念 items（每项有 spoken、file）：先念成 24 kHz 的暂存 wav，再用 convert 转成 48 kHz 放到 file。回 (念好了几句, 没念完的原因或空串)。"""
    if not ready():
        raise Bad(NOT_READY)
    sid = speaker(voice)[1]
    if not items:
        return 0, ''
    job = dict(sid=sid, speed=1.0, threads=max(1, min(8, (os.cpu_count() or 4) // 2)),
               items=[dict(text=it['spoken'], out=str(sounds / f'.{it["key"]}.24k.wav')) for it in items])
    handle, name = tempfile.mkstemp(prefix='.本机配音任务-', suffix='.json', dir=sounds)   # 每次一份新的，不和别的命令共用
    task = Path(name)
    with os.fdopen(handle, 'w', encoding='utf-8') as f:
        json.dump(job, f, ensure_ascii=False)
    proc = subprocess.Popen([sys.executable, '-B', str(SCRIPT), str(folder()), str(task)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            stdin=subprocess.DEVNULL, creationflags=HIDE)   # 它打印的内容带完整路径，不给成员；只看退出码和念出的文件
    start = time.monotonic()
    end, made, why = start + BUDGET, 0, ''
    try:
        while proc.poll() is None and time.monotonic() < end and not (stopping and stopping()):
            time.sleep(0.3)
        if proc.poll() is None:
            proc.kill()
            proc.wait(10)
            why = '这件活被停下了。' if stopping and stopping() else f'单次最多念 {BUDGET} 秒，还有句子没念到。'
        elif proc.returncode:
            why = '本机配音的程序出错退出了（模型文件可能坏了，或者被系统拦了）。' if sys.platform == 'darwin' else '本机配音的程序出错退出了（模型文件可能坏了，或者被杀毒软件拦了）。'
    finally:
        task.unlink(missing_ok=True)
    try:
        for it in items:
            raw = sounds / f'.{it["key"]}.24k.wav'
            if not raw.is_file():
                why = why or '本机配音的程序跑完了，但有句子没出声音。'
                continue
            if stopping and stopping():
                why = '这件活被停下了。'
                break
            if time.monotonic() > start + CONVERT_BY:
                why = why or f'单次最多念 {BUDGET} 秒，还有句子没念到。'
                continue
            try:
                convert(raw, sounds / f'.{it["key"]}.wav')
            except Bad as error:   # 前面念好的照样算数，说清停在哪
                why = str(error)
                break
            os.replace(sounds / f'.{it["key"]}.wav', it['file'])
            made += 1
    finally:   # 转不了的、来不及转的暂存都不留
        for it in items:
            (sounds / f'.{it["key"]}.24k.wav').unlink(missing_ok=True)
            (sounds / f'.{it["key"]}.wav').unlink(missing_ok=True)
    return made, why
