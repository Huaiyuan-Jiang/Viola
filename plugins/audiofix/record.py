"""audiofix record：对着麦克风录一段旁白，存成项目里的 素材/录音/旁白_n.wav。
用 ffmpeg 的 dshow 读麦克风，边录边量：听到人声才开始算，说完停够 --stop-after 秒自动停，最长 --seconds 秒；开头的空白剪掉、留 0.3 秒。
录完量峰值和响度：整段几乎是静音（虚拟声卡、麦克风被关、系统没给权限）就照实说、不留文件。"""
import re
import subprocess
import time
import wave
from pathlib import Path

from . import ff
from .ff import Bad, np

SR = 48000
OUT = '素材/录音'
AUDIO_CLASS = '33D9A762-90C8-11D0-BD43-00A0C911CE86'   # DirectShow 里「音频输入设备」这一类的编号；视频设备是 860BB310…
FOREGROUND = 100   # 一次调用要在两分钟内回话：前台最多录这么久
SPEECH_DB = -42    # 一小段（0.1 秒）比这个响算有人在说话
SILENT_DB = -60    # 整段峰值比这个还轻：录到的是静音
HOW = ('录旁白：先用 tell owner 跟用户说一声「要开始录了，对着麦克风说，说完停 3 秒会自己停」，再运行 audiofix record [--seconds 最长秒数] [--stop-after 3] [--wait 15] [--name 旁白] [--device 麦克风名]。'
       '听到人声才开始算，说完停够 --stop-after 秒自动停；--wait 秒内没听到声音就停下、不留文件。audiofix record --list 看这台电脑有哪些麦克风。'
       '录好的放 素材/录音/，回话给长度、响度、峰值和放进时间线的命令；录到的是静音（虚拟声卡、麦克风被关、系统没给权限）会照实说。')


def devices():
    """[(名字, 备用名)]：DirectShow 里的音频输入设备。"""
    done = ff.call([ff.find_tool('ffmpeg'), '-hide_banner', '-list_devices', 'true', '-f', 'dshow', '-i', 'dummy'], 20)
    text = done.stderr.decode('utf-8', 'replace')
    out, last = [], None
    for raw in text.splitlines():
        m = re.search(r'"([^"]+)"\s*(\((audio|video|none)\))?\s*$', raw)
        alt = re.search(r'Alternative name\s+"([^"]+)"', raw)
        if alt and last is not None:
            name, kind = last
            if kind == 'audio' or AUDIO_CLASS.lower() in alt[1].lower():
                out.append((name, alt[1]))
            last = None
        elif m and 'Alternative name' not in raw:
            last = (m[1], m[3] or '')
    return out


def opens(device):
    """试开 0.3 秒：真能录才算。回 (能不能, ffmpeg 说的最后一句)。"""
    done = ff.call([ff.find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', *source_args(device), '-t', '0.3', '-f', 'null', '-'], 20)
    return done.returncode == 0, ff.tail(done.stderr)


NO_MIC = ('没有麦克风就请用户用手机录好，把文件拖进对话；或者插上耳机麦克风、USB 麦克风再录。'
          '笔记本自带的麦克风要在 Windows 设置 → 隐私和安全性 → 麦克风 里允许桌面应用使用。')


def usable():
    """[(名字, 能不能录)]：列出来的每个音频输入设备都试开一下。"""
    return [(name, opens(name)[0]) for name, _ in devices()]


def listing():
    found = usable()
    if not found:
        return '这台电脑上没找到麦克风（录音设备）。' + NO_MIC, 1
    good = [n for n, ok in found if ok]
    text = '这台电脑列出的录音设备：' + '；'.join(f'「{n}」' + ('能录' if ok else '打不开（不是能用的真麦克风，多半是虚拟声卡，或者驱动、权限有问题）') for n, ok in found) + '。'
    if not good:
        return text + '一个能录的都没有。' + NO_MIC, 1
    return text + f'录的时候不写 --device 就用「{good[0]}」，指定写 --device "名字"。', 0


def unique(work, stem):
    folder = ff.own_folder(work, OUT)
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', stem).strip(' ._')[:40] or '旁白'
    n = 1
    while (folder / f'{stem}_{n}.wav').exists():
        n += 1
    return f'{OUT}/{stem}_{n}.wav', folder / f'{stem}_{n}.wav'


def source_args(device):
    """ffmpeg 读麦克风的输入参数（测试里换成假的声音）。"""
    return ['-f', 'dshow', '-audio_buffer_size', '50', '-i', f'audio={device}']


def capture(device, seconds, stop_after, wait, clock=time.monotonic):
    """边录边量。回 (int16 采样, 停下的原因, 开始说话在第几秒)；起不了就 Bad。"""
    cmd = [ff.find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', *source_args(device), '-ac', '1', '-ar', str(SR), '-f', 's16le', '-']
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, creationflags=ff.HIDE)
    step = SR // 10   # 0.1 秒一块
    chunks, started, quiet, why = [], None, 0.0, ''
    begin = clock()
    try:
        while True:
            raw = proc.stdout.read(step * 2)
            if not raw:
                err = proc.stderr.read().decode('utf-8', 'replace')
                if not chunks:
                    raise Bad(plain_error(err, device))
                why = '麦克风那边断了'
                break
            x = np.frombuffer(raw[:len(raw) // 2 * 2], '<i2')
            chunks.append(x)
            lv = 20 * np.log10(max(float(np.sqrt((x.astype(np.float64) ** 2).mean())) / 32768, 1e-9))
            got = sum(len(c) for c in chunks) / SR
            if started is None:
                if lv > SPEECH_DB:
                    started = got - len(x) / SR
                elif got >= wait:
                    why = f'等了 {wait:g} 秒没听到说话'
                    break
            else:
                quiet = quiet + len(x) / SR if lv <= SPEECH_DB - 6 else 0.0
                if quiet >= stop_after:
                    why = f'说完停了 {stop_after:g} 秒，自动停了'
                    break
            if got >= seconds:
                why = f'到了最长 {seconds:g} 秒'
                break
            if clock() - begin > seconds + 15:   # 读得比实际时间慢太多（设备卡住）
                why = '设备没有按时送声音过来，停了'
                break
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        proc.stdout.close()
        proc.stderr.close()
    return (np.concatenate(chunks) if chunks else np.zeros(0, '<i2')), why, started


def plain_error(err, device):
    low = err.lower()
    if 'could not find audio only device' in low or 'could not find' in low and 'device' in low:
        if any(n == device for n, _ in devices()):
            return f'「{device}」在设备列表里，但打不开，不是能录音的真麦克风（多半是虚拟声卡）。' + NO_MIC
        return f'找不到叫「{device}」的麦克风。用 audiofix record --list 看这台电脑有哪些。'
    if 'access' in low or 'denied' in low or '0x80070005' in low:
        return '系统不让读麦克风：Windows 设置 → 隐私和安全性 → 麦克风，打开「允许桌面应用访问麦克风」再试。'
    if 'busy' in low or 'in use' in low:
        return '麦克风被别的程序占着（会议软件、录音软件），关掉再试。'
    return f'麦克风打不开（{ff.tail(err)}）。插好麦克风、在系统声音设置里把它设成默认录音设备再试。'


def save(path, x):
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(x.astype('<i2').tobytes())


def run(a, work, ctx):
    if np is None:
        raise Bad('这台电脑的 Python 没装 numpy，录不了（要边录边量）。')
    if a.list:
        return listing()
    for k, lo, hi in (('seconds', 2, 3600), ('stop_after', 0.5, 30), ('wait', 2, 120)):
        v = getattr(a, k)
        if not lo <= v <= hi:
            raise Bad(f'--{k.replace("_", "-")} 写 {lo} 到 {hi} 之间的秒数，你写的是 {v:g}。')
    if a.seconds > FOREGROUND and not ctx.get('later'):
        return (f'最长录 {a.seconds:g} 秒超过一次调用能等的 {FOREGROUND} 秒，在后台录（不设期限，录完回话里有结果）：\n'
                + ctx['to_background']()), 0
    device = a.device
    if not device:
        good = [n for n, ok in usable() if ok]
        if not good:
            return listing()[0], 1
        device = good[0]
    x, why, started = capture(device, a.seconds, a.stop_after, a.wait)
    total = len(x) / SR
    peak = 20 * np.log10(max(float(np.abs(x.astype(np.int32)).max(initial=0)) / 32768, 1e-9))
    if started is None or peak < SILENT_DB:
        return (f'用「{device}」录了 {total:.1f} 秒，{why or "停了"}，录到的几乎是静音（峰值 {peak:.0f} dBFS），没有留文件。'
                '常见原因：这是虚拟声卡不是真麦克风；麦克风静音了或音量调到 0；Windows 隐私设置没允许桌面应用用麦克风。'
                '用 audiofix record --list 看有哪些设备，换 --device 再录；没有麦克风就请用户用手机录好，把文件拖进对话。'), 1
    begin = max(0, int((started - 0.3) * SR))
    end = len(x)
    if why.startswith('说完停了'):   # 结尾的停顿只留 0.5 秒
        end = min(len(x), int(len(x) - (a.stop_after - 0.5) * SR))
    clip = x[begin:end]
    rel, path = unique(work, a.name)
    save(path, clip)
    secs = len(clip) / SR
    try:
        lufs = ff.loudness(path)['lufs']
    except Bad:
        lufs = None
    quote = ctx.get('quote_path', str)
    if ctx.get('resume'):
        beauty = ctx['resume']('audiofix', 'beauty', '--', rel, files=[rel])
        put = (ctx['resume']('cut', 'add', a.ep, rel, '--dur', f'{secs:.2f}', '--new-track', '--why', '录的旁白', files=[rel])
               if a.ep != '集名' else '选好集名后用 cut add 把这份旁白放到新音轨。')
    elif ctx.get('later'):
        beauty, put = '用 audiofix beauty 处理这份录音', '用 cut add 把这份旁白放到新音轨。'
    else:
        beauty = 'audiofix beauty ' + quote(rel)
        put = f'cut add {quote(a.ep)} {quote(rel)} --dur {secs:.2f} --new-track --why "录的旁白"'
    lines = [f'录好了：{rel}，{secs:.1f} 秒（{why}；开头的空白剪掉了，留 0.3 秒），48 kHz 单声道 wav。',
             f'峰值 {peak:.1f} dBFS' + ('，有削波（录得太响），请用户把麦克风音量调小一点再录' if peak > -0.3 else '')
             + (f'，响度 {lufs:.1f} LUFS' if lufs is not None else '') + (f'（偏轻，可以 {beauty} 一并调到 -16）' if lufs is not None and lufs < -26 else '') + '。',
             '放进时间线：' + put,
             '想让声音更好听：' + beauty + '。']
    return '\n'.join(lines), 0
