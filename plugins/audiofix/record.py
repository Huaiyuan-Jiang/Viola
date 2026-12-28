"""audiofix record：对着麦克风录一段旁白，存成项目里的 素材/录音/旁白_n.wav。
用 ffmpeg 的 dshow 读麦克风，边录边量：听到人声才开始算，说完停够 --stop-after 秒自动停，最长 --seconds 秒；开头的空白剪掉、留 0.3 秒。
录完量峰值和响度：整段几乎是静音（虚拟声卡、麦克风被关、系统没给权限）就照实说、不留文件。"""
import re
import subprocess
import sys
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


def mac_devices():
    """苹果上 ffmpeg 用 avfoundation 列：「AVFoundation audio devices:」这一行往后的才是麦克风，每行末尾是 [序号] 名字。"""
    done = ff.call([ff.find_tool('ffmpeg'), '-hide_banner', '-f', 'avfoundation', '-list_devices', 'true', '-i', ''], 20)
    out, sound = [], False
    for raw in done.stderr.decode('utf-8', 'replace').splitlines():
        if 'AVFoundation' in raw and 'devices:' in raw:
            sound = 'audio devices:' in raw
        elif sound and (m := re.search(r'\] \[(\d+)\] (.+?)\s*$', raw)):
            out.append((m[2], m[1]))
    return out


def devices():
    """[(名字, 备用名)]：DirectShow 里的音频输入设备。"""
    if sys.platform == 'darwin':
        return mac_devices()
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
if sys.platform == 'darwin':
    NO_MIC = ('没有麦克风就请用户用手机录好，把文件拖进对话，或者插上耳机麦克风、USB 麦克风再录。'
              '如果是笔记本自带的麦克风，打开「系统设置」，点「隐私与安全性」，再点「麦克风」，把「小薇」右边的开关打开，然后退出小薇，重新打开再录。')


# 苹果上让不让用麦克风是系统记着的：0 还没问过，1、2 不让，3 让。每次另起一个进程去问，同一个进程里问到的可能是旧的
_MIC = ('import ctypes as c;c.CDLL("/System/Library/Frameworks/AVFoundation.framework/AVFoundation");o=c.CDLL("/usr/lib/libobjc.A.dylib")\n'
        'for f in (o.objc_getClass,o.sel_registerName):f.restype,f.argtypes=c.c_void_p,[c.c_char_p]\n'
        'def send(back,*kinds):return c.CFUNCTYPE(back,c.c_void_p,c.c_void_p,*kinds)(("objc_msgSend",o))\n'
        'w=send(c.c_void_p,c.c_char_p)(o.objc_getClass(b"NSString"),o.sel_registerName(b"stringWithUTF8String:"),b"soun")\n'
        'print(send(c.c_long,c.c_void_p)(o.objc_getClass(b"AVCaptureDevice"),o.sel_registerName(b"authorizationStatusForMediaType:"),w))')
# 系统「声音」设置里选的那个麦克风叫什么
_MAIN = _MIC.rsplit('\n', 1)[0] + ('\nd=send(c.c_void_p,c.c_void_p)(o.objc_getClass(b"AVCaptureDevice"),o.sel_registerName(b"defaultDeviceWithMediaType:"),w)\n'
                                   'n=d and send(c.c_void_p)(d,o.sel_registerName(b"localizedName"))\n'
                                   'import sys;sys.stdout.buffer.write((n and send(c.c_char_p)(n,o.sel_registerName(b"UTF8String"))) or b"")')
MIC_ASK = 60   # 系统弹框问的时候，最多等用户这么多秒
MIC_NO = ('系统没让小薇用麦克风，录不了。请用户打开「系统设置」，点「隐私与安全性」，再点「麦克风」，把「小薇」右边的开关打开，然后退出小薇，重新打开再录。'
          '不想打开也行：用手机录好，把文件拖进对话。')
MIC_AGAIN = '系统让小薇用麦克风了，不过等用户点那个框花了些时间，还没开始录。告诉用户要开始了，再运行一次刚才的命令。'
MIC_WAIT = f'系统弹了一个框，问让不让小薇用麦克风，等了 {MIC_ASK} 秒没有人点，还没开始录。请用户在那个框里点「允许」，再录一次。'


def mac_mic():
    """'yes' 让用，'no' 不让，'ask' 还没问过，'' 查不出来（照原来的录）。"""
    try:
        done = ff.call([sys.executable, '-I', '-B', '-c', _MIC], 15)
    except (OSError, Bad):
        return ''
    return {'0': 'ask', '1': 'no', '2': 'no', '3': 'yes'}.get(done.stdout.decode('ascii', 'replace').strip(), '')


def first_choice(good):
    """没指定用哪个时用哪个：苹果上是系统「声音」里选的那个，列表里排第一的常是虚拟声卡，打得开、录到的全是静音；问不出来就照旧用第一个。"""
    if sys.platform == 'darwin' and len(good) > 1:
        try:
            name = ff.call([sys.executable, '-I', '-B', '-c', _MAIN], 15).stdout.decode('utf-8', 'replace').strip()
        except (OSError, Bad):
            name = ''
        if name in good:
            return name
    return good[0]


def mac_allowed(room):
    """苹果上录以前先看系统让不让。没问过就先碰一下麦克风，系统会弹框，等用户点完再开始，不把等的这一会儿当成没听到说话。
    让录回空，不然回给用户的话。room：等框最多能占几秒，等得更久这一次调用就录不完了，请 AI 再来一次（None 是在后台录，不限）。"""
    state, began, asked = mac_mic(), time.monotonic(), False
    if state == 'ask' and (found := devices()):
        asked = True
        touch = subprocess.Popen([ff.find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'quiet', *source_args(found[0][0]), '-t', '0.3', '-f', 'null', '-'],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        try:
            while (state := mac_mic()) == 'ask' and time.monotonic() - began < MIC_ASK:
                time.sleep(0.5)
        finally:
            touch.kill()
            touch.wait()
    if state == 'yes' and asked and room is not None and time.monotonic() - began > room:
        return MIC_AGAIN
    return {'no': MIC_NO, 'ask': MIC_WAIT if asked else ''}.get(state, '')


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
    return text + f'录的时候不写 --device 就用「{first_choice(good)}」，指定写 --device "名字"。', 0


def unique(work, stem):
    folder = ff.own_folder(work, OUT)
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', '_', stem).strip(' ._')[:40] or '旁白'
    n = 1
    while (folder / f'{stem}_{n}.wav').exists():
        n += 1
    return f'{OUT}/{stem}_{n}.wav', folder / f'{stem}_{n}.wav'


def source_args(device):
    """ffmpeg 读麦克风的输入参数（测试里换成假的声音）。"""
    if sys.platform == 'darwin':   # 名字里可能有冒号，照序号给；设备拔了、换了，就照名字
        at = next((n for name, n in devices() if name == device), device)
        return ['-f', 'avfoundation', '-i', f':{at}']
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
    if sys.platform == 'darwin':
        if 'audio device not found' in low or 'invalid audio device' in low:
            return f'找不到叫「{device}」的麦克风。用 audiofix record --list 看这台电脑有哪些。'
        return f'麦克风打不开（{ff.tail(err)}）。' + NO_MIC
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
    if sys.platform == 'darwin' and (no := mac_allowed(None if a.list or ctx.get('later') else max(5, FOREGROUND + 10 - a.seconds))):
        return no, 1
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
        device = first_choice(good)
    x, why, started = capture(device, a.seconds, a.stop_after, a.wait)
    total = len(x) / SR
    peak = 20 * np.log10(max(float(np.abs(x.astype(np.int32)).max(initial=0)) / 32768, 1e-9))
    if started is None or peak < SILENT_DB:
        return (f'用「{device}」录了 {total:.1f} 秒，{why or "停了"}，录到的几乎是静音（峰值 {peak:.0f} dBFS），没有留文件。'
                '常见原因：这是虚拟声卡不是真麦克风；麦克风静音了或音量调到 0；' + ('「系统设置」的「隐私与安全性」里，没打开小薇的「麦克风」权限。' if sys.platform == 'darwin' else 'Windows 隐私设置没允许桌面应用用麦克风。') +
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
