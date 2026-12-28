"""自带音效：全部用 numpy 现场合成，不带任何现成的音效文件，不联网。

每个音效是一个小函数（噪声加滤波和包络、正弦扫频、敲击的衰减谐波）。随机数用固定种子，同一个编号每次生成出来逐样本相同。
合成的东西归这个软件自己，不涉及任何第三方录音，版权没有疑问。它们是合成声，不是实录，交付时要照实说。
没装 numpy 时 np 是 None，上层会说明。"""
import io
import wave
import zlib

try:
    import numpy as np
except ImportError:   # 没装 numpy：search 照常能搜，get 会说明缺什么
    np = None

SR = 48000


def _t(d):
    return np.arange(int(round(d * SR))) / SR


def _smooth(u):
    u = np.clip(u, 0.0, 1.0)
    return u * u * (3 - 2 * u)


def _bump(t, d, peak):
    """先升后降的包络：peak 是最高点占总长的比例。"""
    x = t / d
    up = np.sin(0.5 * np.pi * np.clip(x / peak, 0, 1)) ** 2
    down = np.sin(0.5 * np.pi * np.clip((1 - x) / (1 - peak), 0, 1)) ** 2
    return np.where(x < peak, up, down)


def _filt(x, lo=None, hi=None, order=4):
    """频域里的高通（lo）和低通（hi），巴特沃斯形状的幅度。"""
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1 / SR)
    gain = np.ones_like(f)
    if hi:
        gain /= np.sqrt(1 + (f / hi) ** (2 * order))
    if lo:
        gain /= np.sqrt(1 + (lo / np.maximum(f, 1e-3)) ** (2 * order))
    return np.fft.irfft(spec * gain, len(x))


def _swept(x, fc, width=1.1, floor=0.12):
    """扫动的带通：fc 是每个样本处的中心频率（Hz）。用短时傅里叶分帧，每帧乘一个以 fc 为中心的对数高斯，再叠加回来。"""
    n, hop = 2048, 512
    pad = np.concatenate([np.zeros(n), x, np.zeros(n)])
    out = np.zeros_like(pad)
    win = np.hanning(n + 1)[:-1]
    f = np.fft.rfftfreq(n, 1 / SR)
    logf = np.log2(np.maximum(f, 20.0))
    for start in range(0, len(pad) - n, hop):
        centre = min(max(start + n // 2 - n, 0), len(fc) - 1)
        gain = floor + (1 - floor) * np.exp(-0.5 * ((logf - np.log2(fc[centre])) / width) ** 2)
        out[start:start + n] += np.fft.irfft(np.fft.rfft(pad[start:start + n] * win) * gain, n)
    return out[n:n + len(x)] / 2.0


def _sweep_freq(u, f0, f1):
    """u 从 0 到 1 的进度上，从 f0 指数滑到 f1。"""
    return f0 * (f1 / f0) ** u


def _sine_sweep(fc):
    return np.sin(2 * np.pi * np.cumsum(fc) / SR)


def _decay(t, tau):
    return np.exp(-t / tau)


def _place(buf, piece, at):
    i = int(round(at * SR))
    j = min(len(buf), i + len(piece))
    if i < len(buf):
        buf[i:j] += piece[:j - i]


def _partials(t, f, ratios, amps, taus):
    return sum(a * np.sin(2 * np.pi * f * r * t) * _decay(t, tau) for r, a, tau in zip(ratios, amps, taus))


# ---------------------------------------------------------------- 转场的呼啸

def _whoosh(rng, d, f0, f1, peak, width=0.9):
    t = _t(d)
    x = rng.standard_normal(len(t))
    fc = _sweep_freq(_smooth(t / d), f0, f1)
    return _swept(x, fc, width, floor=0.05) * _bump(t, d, peak) ** 1.3


def whoosh_short(rng):
    return _whoosh(rng, 0.35, 700, 7000, 0.45)


def whoosh_mid(rng):
    return _whoosh(rng, 0.8, 350, 6000, 0.5, 1.0)


def whoosh_long(rng):
    return _whoosh(rng, 1.6, 220, 5000, 0.6, 1.0)


def whoosh_up(rng):
    return _whoosh(rng, 1.0, 300, 9000, 0.85, 1.0)


def whoosh_down(rng):
    return _whoosh(rng, 1.0, 7000, 260, 0.15, 1.0)


# ---------------------------------------------------------------- 撞击和重击

def hit_boom(rng):
    t = _t(1.5)
    body = np.tanh(2.2 * np.sin(2 * np.pi * np.cumsum(_sweep_freq(np.minimum(t / 0.4, 1), 95, 42)) / SR)) * _decay(t, 0.45)
    thump = _filt(rng.standard_normal(len(t)), hi=250) * _decay(t, 0.12)
    punch = _filt(rng.standard_normal(len(t)), lo=90, hi=3500) * _decay(t, 0.08)
    return 0.7 * body + 0.8 * thump + 2.6 * punch


def hit_punch(rng):
    t = _t(0.4)
    body = np.sin(2 * np.pi * np.cumsum(_sweep_freq(np.minimum(t / 0.06, 1), 170, 65)) / SR) * _decay(t, 0.09)
    snap = _filt(rng.standard_normal(len(t)), lo=300, hi=5000) * _decay(t, 0.025)
    return 0.6 * np.tanh(1.8 * body) + 1.6 * snap


def hit_metal(rng):
    t = _t(1.5)
    ring = _partials(t, 420, [1, 2.76, 5.40, 8.93, 13.34], [1, 0.55, 0.35, 0.2, 0.1], [0.55, 0.3, 0.2, 0.13, 0.08])
    clank = _filt(rng.standard_normal(len(t)), lo=2500) * _decay(t, 0.01)
    return ring + 0.5 * clank


def hit_wood(rng):
    t = _t(0.35)
    knock = _partials(t, 260, [1, 2.2, 3.9], [1, 0.6, 0.3], [0.1, 0.07, 0.04])
    return knock + 0.25 * _filt(rng.standard_normal(len(t)), lo=1500, hi=6000) * _decay(t, 0.005)


def impact_cinematic(rng):
    t = _t(2.2)
    sub = np.tanh(2.0 * np.sin(2 * np.pi * np.cumsum(_sweep_freq(np.minimum(t / 0.6, 1), 80, 32)) / SR)) * _decay(t, 0.8)
    burst = _filt(rng.standard_normal(len(t)), lo=60, hi=3000) * _decay(t, 0.25)
    tail = _filt(rng.standard_normal(len(t)), lo=100, hi=1500) * _decay(t, 0.9) * (1 - np.exp(-t / 0.05))
    return sub + 2.0 * burst + 0.5 * tail


# ---------------------------------------------------------------- 弹出和点击

def pop(rng):
    t = _t(0.15)
    return np.sin(2 * np.pi * np.cumsum(_sweep_freq(np.minimum(t / 0.05, 1), 380, 1300)) / SR) * _decay(t, 0.025)


def click(rng):
    t = _t(0.08)
    return _filt(rng.standard_normal(len(t)), lo=2500) * _decay(t, 0.003) + 0.12 * np.sin(2 * np.pi * 1800 * t) * _decay(t, 0.012)


def tap_soft(rng):
    t = _t(0.12)
    return np.sin(2 * np.pi * 210 * t) * _decay(t, 0.03) + 0.8 * _filt(rng.standard_normal(len(t)), lo=200, hi=3000) * _decay(t, 0.015)


def ui_switch(rng):
    t = _t(0.2)
    out = np.zeros_like(t)
    for at, f in ((0.0, 1500), (0.07, 2100)):
        part = _t(0.08)
        _place(out, np.sin(2 * np.pi * f * part) * _decay(part, 0.012) + 0.5 * _filt(rng.standard_normal(len(part)), lo=2500) * _decay(part, 0.003), at)
    return out


# ---------------------------------------------------------------- 翻页

def _page(rng, d, peak):
    t = _t(d)
    grain = _filt(rng.standard_normal(len(t)), lo=900, hi=9000)
    flutter = 0.55 + 0.45 * np.abs(_filt(rng.standard_normal(len(t)), hi=180))
    flutter /= flutter.max()
    return grain * _bump(t, d, peak) ** 1.2 * flutter


def page_flip(rng):
    out = _page(rng, 0.5, 0.25)
    t = _t(0.05)
    _place(out, 0.25 * _filt(rng.standard_normal(len(t)), lo=300, hi=2500) * _decay(t, 0.012), 0.42)
    return out


def page_flip_fast(rng):
    return _page(rng, 0.25, 0.3)


# ---------------------------------------------------------------- 提示音

def ding(rng):
    t = _t(1.4)
    return _partials(t, 880, [1, 2.756, 5.404], [1, 0.4, 0.2], [0.55, 0.35, 0.18]) + 0.15 * np.sin(2 * np.pi * 1760 * t) * _decay(t, 0.25)


def notify_two_tone(rng):
    out = np.zeros(int(0.7 * SR))
    for at, f, d in ((0.0, 660, 0.25), (0.16, 880, 0.5)):
        t = _t(d)
        _place(out, (np.sin(2 * np.pi * f * t) + 0.25 * np.sin(2 * np.pi * 2 * f * t)) * _decay(t, 0.12), at)
    return out


def success_chime(rng):
    out = np.zeros(int(1.0 * SR))
    for i, f in enumerate((523.25, 659.25, 783.99, 1046.5)):
        t = _t(0.6)
        _place(out, (np.sin(2 * np.pi * f * t) + 0.3 * np.sin(2 * np.pi * 2 * f * t)) * _decay(t, 0.15), 0.09 * i)
    return out


def error_buzz(rng):
    out = np.zeros(int(0.5 * SR))
    for at in (0.0, 0.2):
        t = _t(0.16)
        saw = 2 * ((140 * t) % 1.0) - 1
        _place(out, _filt(saw, hi=1200, order=2) * np.minimum(1, (0.16 - t) / 0.02), at)
    return out


# ---------------------------------------------------------------- 打字

def _key(rng, loud=1.0):
    t = _t(0.07)
    top = _filt(rng.standard_normal(len(t)), lo=1400, hi=6000) * _decay(t, 0.005)
    body = np.sin(2 * np.pi * rng.uniform(150, 230) * t) * _decay(t, 0.012)
    return loud * (1.0 * top + 0.2 * body)


def typing(rng):
    out = np.zeros(int(2.5 * SR))
    at = 0.05
    while at < 2.3:
        _place(out, _key(rng, rng.uniform(0.6, 1.0)), at)
        at += rng.choice([0.09, 0.11, 0.14, 0.2, 0.32])
    return out


def key_single(rng):
    return np.concatenate([_key(rng), np.zeros(int(0.12 * SR))])[:int(0.12 * SR)]


# ---------------------------------------------------------------- 上升和下坠

def riser(rng):
    d = 3.0
    t = _t(d)
    u = t / d
    hiss = _swept(rng.standard_normal(len(t)), _sweep_freq(u ** 1.5, 250, 9000), 1.2) * u ** 2
    tone = np.sin(2 * np.pi * np.cumsum(_sweep_freq(u, 110, 1100)) / SR) * u ** 2.5
    return hiss + 0.5 * tone


def fall_drop(rng):
    d = 1.5
    t = _t(d)
    u = t / d
    tone = np.sin(2 * np.pi * np.cumsum(_sweep_freq(u ** 0.7, 900, 60)) / SR) * (1 - u) ** 1.5
    air = _swept(rng.standard_normal(len(t)), _sweep_freq(u, 4000, 200), 1.2) * (1 - u) ** 2
    return tone + 0.4 * air


# ---------------------------------------------------------------- 铺底、心跳、时钟

def _ends(t, d, edge=2.0):
    """拉长的铺底用：头尾各 edge 秒缓缓起落，中间一直是满的（默认长度的仍按原来的包络，逐样本不变）。"""
    return _smooth(np.minimum(t / edge, (d - t) / edge))


def drone_low(rng, d=6.0):
    t = _t(d)
    body = sum(a * np.sin(2 * np.pi * f * t + p) for f, a, p in ((55, 1, 0), (55.45, 0.8, 1), (82.4, 0.4, 2), (110.3, 0.25, 3)))
    rumble = _filt(rng.standard_normal(len(t)), hi=180) * 0.3
    swell = 0.7 + 0.3 * np.sin(2 * np.pi * t / 5.0)
    return np.tanh(3.0 * (body + rumble)) * swell * (_bump(t, d, 0.5) ** 0.5 if d == 6.0 else _ends(t, d))


def tension_pad(rng, d=6.0):
    t = _t(d)
    saw = lambda f: 2 * ((f * t) % 1.0) - 1
    pad = saw(110) + saw(110.6) + 0.8 * saw(116.5) + 0.8 * saw(165)
    return _filt(pad, hi=700, order=2) * (_bump(t, d, 0.55) ** 0.5 if d == 6.0 else _ends(t, d))


def heartbeat(rng, d=3.9):
    out = np.zeros(int(round(d * SR)))
    for i in range(int((d - 0.6) / 0.85) + 1):
        base = 0.1 + 0.85 * i
        lub, dub = _t(0.25), _t(0.25)
        _place(out, np.tanh(4.0 * np.sin(2 * np.pi * 58 * lub)) * _decay(lub, 0.06) * (1 - np.exp(-lub / 0.004)), base)
        _place(out, 0.65 * np.tanh(4.0 * np.sin(2 * np.pi * 66 * dub)) * _decay(dub, 0.05) * (1 - np.exp(-dub / 0.004)), base + 0.28)
    return out


def clock_tick(rng, d=3.0):
    out = np.zeros(int(round(d * SR)))
    for i in range(int((d - 0.17) / 0.5) + 1):
        t = _t(0.12)
        f = 2600 if i % 2 == 0 else 1900
        _place(out, np.sin(2 * np.pi * f * t) * _decay(t, 0.008) + 0.6 * np.sin(2 * np.pi * 700 * t) * _decay(t, 0.02)
               + 0.4 * _filt(rng.standard_normal(len(t)), lo=2000) * _decay(t, 0.003), 0.05 + 0.5 * i)
    return out


# ---------------------------------------------------------------- 恐怖

def stinger(rng):
    """惊吓刺音：几根挨得很近的高音一起猛地拉响（不协和），带一下噪声，很快压下去拖个尾。跳脸用。"""
    d = 1.6
    t = _t(d)
    saw = lambda f: 2 * ((f * t + rng.uniform()) % 1.0) - 1
    vib = 1 + 0.006 * np.sin(2 * np.pi * 6.5 * t)
    cluster = sum(a * saw(f * vib) for f, a in ((1046.5, 1.0), (1108.7, 0.9), (1174.7, 0.8), (1479.98, 0.6), (523.25, 0.5)))
    body = _filt(cluster, lo=300, hi=6000, order=2)
    hit = _filt(rng.standard_normal(len(t)), lo=500, hi=8000) * _decay(t, 0.04)
    env = (1 - np.exp(-t / 0.003)) * (0.35 + 0.65 * _decay(t, 0.18)) * np.clip((d - t) / 0.9, 0, 1) ** 2
    return body * env + 1.5 * hit


def screech(rng):
    """刺耳尖啸：一声又尖又糙的高音往上拧再落下来，像东西刮玻璃或者怪叫。"""
    d = 1.2
    t = _t(d)
    u = t / d
    fc = 1700 + 1500 * np.sin(np.pi * np.clip(u / 0.7, 0, 1)) ** 2 * (1 + 0.04 * np.sin(2 * np.pi * 23 * t))
    phase = 2 * np.pi * np.cumsum(fc) / SR
    tone = np.tanh(2.5 * (np.sin(phase) + 0.6 * np.sin(2.01 * phase + 1.3 * np.sin(0.5 * phase))))
    rough = _filt(rng.standard_normal(len(t)), lo=2000, hi=9000) * 0.25
    env = (1 - np.exp(-t / 0.01)) * np.clip((d - t) / 0.4, 0, 1) ** 1.5
    return (tone + rough) * env


def creak(rng):
    """门轴吱呀：一串摩擦的小脉冲先慢后快再慢，过一个木头共鸣，像老门慢慢推开。"""
    d = 1.8
    n = int(d * SR)
    out = np.zeros(n)
    at = 0.05
    while at < d - 0.12:
        u = at / d
        rate = 35 + 70 * np.sin(np.pi * u) ** 1.5
        k = int(at * SR)
        out[k] += rng.uniform(0.6, 1.0)
        at += 1 / rate * rng.uniform(0.9, 1.1)
    t = _t(0.02)
    ring = sum(a * np.sin(2 * np.pi * f * t) for f, a in ((620, 1.0), (1240, 0.6), (1900, 0.35))) * _decay(t, 0.006)
    out = np.convolve(out, ring)[:n]
    tt = _t(d)
    return _filt(out, lo=250, hi=4000, order=2) * _bump(tt, d, 0.45) ** 0.4


# 类别写在 CATS 里；rule 是这一类声音应当满足的数（时长之外的），test_main.py 逐个核对。
# 每个音效：编号、中文名、类别、关键词、函数、峰值（dBFS）、起音渐入毫秒
CATALOG = [
    ('whoosh-short', '转场呼啸·短', '转场', 'whoosh swoosh swish transition 呼啸 嗖 过渡 快切 短', whoosh_short, -3, 3),
    ('whoosh-mid', '转场呼啸·中', '转场', 'whoosh swoosh transition 呼啸 嗖 过渡 镜头切换 中', whoosh_mid, -3, 4),
    ('whoosh-long', '转场呼啸·长', '转场', 'whoosh swoosh long transition 呼啸 长 大转场 段落切换', whoosh_long, -3, 6),
    ('whoosh-up', '上扫呼啸', '转场', 'whoosh rise swell up 上升 上扫 渐强 入场', whoosh_up, -3, 6),
    ('whoosh-down', '下扫呼啸', '转场', 'whoosh down sweep 下坠 下扫 渐弱 出场', whoosh_down, -3, 3),
    ('hit-boom', '重击·低沉', '撞击', 'boom hit impact thud 重击 撞击 低沉 轰 砸', hit_boom, -2, 2),
    ('hit-punch', '撞击·短促', '撞击', 'punch hit impact slam 撞击 短促 拳 砰 打击', hit_punch, -2, 1),
    ('hit-metal', '金属撞击', '撞击', 'metal clang hit bang 金属 撞击 铛 敲击 钢', hit_metal, -3, 1),
    ('hit-wood', '木头敲击', '撞击', 'wood knock tap hit 木 敲击 叩 敲门', hit_wood, -3, 1),
    ('impact-cinematic', '电影重击', '撞击', 'cinematic impact boom trailer drop 电影 重击 预告片 轰 标题 惊吓 恐怖', impact_cinematic, -2, 2),
    ('pop', '弹出', '弹出点击', 'pop bubble blip 弹出 气泡 出现 冒出', pop, -5, 1),
    ('click', '点击', '弹出点击', 'click tick ui button 点击 按钮 咔哒', click, -6, 0.5),
    ('tap-soft', '轻点', '弹出点击', 'tap soft touch thud 轻点 轻触 点按', tap_soft, -6, 1),
    ('ui-switch', '开关切换', '弹出点击', 'switch toggle ui double click 开关 切换 双击 选中', ui_switch, -6, 0.5),
    ('page-flip', '翻页', '翻页', 'page flip turn paper rustle 翻页 纸 翻书 漫画 书页', page_flip, -4, 3),
    ('page-flip-fast', '快翻页', '翻页', 'page flip fast riffle paper 快翻 翻页 纸 连翻', page_flip_fast, -4, 2),
    ('ding', '叮', '提示音', 'ding bell chime notification 叮 铃 提示 钟', ding, -4, 1),
    ('notify-two-tone', '双音提示', '提示音', 'notify notification two tone alert 提示 双音 消息 通知', notify_two_tone, -4, 2),
    ('success-chime', '成功音', '提示音', 'success chime arpeggio win level up 成功 完成 达成 上行 叮咚', success_chime, -4, 2),
    ('error-buzz', '错误嗡鸣', '提示音', 'error buzz wrong fail alert 错误 嗡 失败 不对 警告', error_buzz, -4, 2),
    ('typing', '打字声', '打字', 'typing keyboard keys type 打字 键盘 敲字 输入', typing, -5, 1),
    ('key-single', '单键', '打字', 'key keypress keyboard single 单键 按键 敲一下', key_single, -5, 0.5),
    ('riser', '上升铺垫', '上升下坠', 'riser build up tension swell 上升 铺垫 蓄势 蓄力 渐强 紧张 预告 恐怖', riser, -3, 10),
    ('fall-drop', '下坠', '上升下坠', 'fall drop down descend 下坠 掉落 下落 失重', fall_drop, -3, 3),
    ('drone-low', '低沉铺底', '铺底', 'drone low ambience dark bed horror 低沉 铺底 氛围 暗 嗡 恐怖 阴森', drone_low, -6, 100),
    ('tension-pad', '紧张铺底', '铺底', 'pad tension suspense dissonant bed horror creepy 紧张 悬疑 铺底 不安 氛围 恐怖 诡异 惊悚', tension_pad, -6, 100),
    ('heartbeat', '心跳', '心跳时钟', 'heartbeat heart beat pulse 心跳 心脏 紧张 脉搏 恐怖 惊悚', heartbeat, -4, 3),
    ('clock-tick', '时钟滴答', '心跳时钟', 'clock tick tock watch timer 时钟 滴答 钟表 倒计时 秒针', clock_tick, -5, 1),
    ('stinger', '惊吓刺音', '恐怖', 'stinger jump scare horror shock 恐怖 惊吓 跳脸 吓人 突然 刺音 弦乐 不协和 高能', stinger, -2, 2),
    ('screech', '刺耳尖啸', '恐怖', 'screech scream shriek horror 恐怖 刺耳 尖啸 尖叫 怪叫 刮玻璃 鬼叫', screech, -5, 8),
    ('creak', '门轴吱呀', '恐怖', 'creak door squeak hinge horror 恐怖 吱呀 门 开门 老门 木门 阴森 鬼屋', creak, -4, 6),
]
IDS = [row[0] for row in CATALOG]
LONG = ('drone-low', 'tension-pad', 'heartbeat', 'clock-tick')   # 这几个能照要的长度现做（sfx get --dur 秒），一条铺满整片，不用一段段接
LONGEST = 600.0
# 目录里写明的时长（秒），search 不用合成就能列出来；测试核对它和合成出来的一致
SECONDS = {'whoosh-short': 0.35, 'whoosh-mid': 0.8, 'whoosh-long': 1.6, 'whoosh-up': 1.0, 'whoosh-down': 1.0, 'hit-boom': 1.5, 'hit-punch': 0.4,
           'hit-metal': 1.5, 'hit-wood': 0.35, 'impact-cinematic': 2.2, 'pop': 0.15, 'click': 0.08, 'tap-soft': 0.12, 'ui-switch': 0.2,
           'page-flip': 0.5, 'page-flip-fast': 0.25, 'ding': 1.4, 'notify-two-tone': 0.7, 'success-chime': 1.0, 'error-buzz': 0.5,
           'typing': 2.5, 'key-single': 0.12, 'riser': 3.0, 'fall-drop': 1.5, 'drone-low': 6.0, 'tension-pad': 6.0, 'heartbeat': 3.9, 'clock-tick': 3.0,
           'stinger': 1.6, 'screech': 1.2, 'creak': 1.8}


def problems(sound_id, m):
    """拿 analyze 量出的数对照这个音效类型该有的样子，回没过的几条（空表示都过了）。范围按类型定，不是照着每个音效的结果凑的。"""
    cat = _entry(sound_id)[2]
    bad = []

    def need(ok, text):
        if not ok:
            bad.append(text)

    need(abs(m['seconds'] - SECONDS[sound_id]) <= 0.01, f'时长 {m["seconds"]:.3f} 秒和目录写的 {SECONDS[sound_id]} 不一致')
    need(-12 <= m['peak_db'] <= -1.5, f'峰值 {m["peak_db"]:.1f} dB 不在 -12 到 -1.5 之间（要求不过 -1 dB）')
    need(-32 <= m['loud_db'] <= -8, f'近似响度 {m["loud_db"]:.1f} dB 不在 -32 到 -8 之间')
    need(m['edge_start'] < 1e-3 and m['edge_end'] < 1e-3, '第一个或最后一个样本不是 0，头尾会咔哒')
    need(m['start_level'] <= 0.2 and m['end_level'] <= 0.05, f'开头 {m["start_level"]:.3f} 或结尾 {m["end_level"]:.3f} 渐入渐出不够')
    if cat == '转场':
        need(m['centroid_hz'] >= 2000 and m['band_hi_hz'] - m['band_lo_hz'] >= 6000, '呼啸声应当是宽带噪声：频谱重心 2 kHz 以上，能量带宽 6 kHz 以上')
        need(m['low_ratio'] <= 0.05, '呼啸声不该有大块低频')
        need(m['attack_ms'] >= 50 and 0.1 <= m['peak_pos'] <= 0.95, '呼啸声应当是渐强渐弱，不是一下子打满')
    elif cat == '撞击':
        need(m['attack_ms'] <= 15 and m['peak_pos'] <= 0.05, '撞击起音要很快（15 毫秒内到顶，峰值在开头）')
        need(m['tail_db'] <= -20, '撞击后面要衰减下去（最后四分之一比峰值低 20 dB 以上）')
        if sound_id in ('hit-boom', 'hit-punch', 'impact-cinematic'):
            need(m['low_ratio'] >= 0.8 and m['high_db'] >= -30, '重击要以低频为主，同时留够中高频让小音箱也听得见')
        else:
            need(250 <= m['centroid_hz'] <= 2500, '金属和木头的敲击重心应在 250 Hz 到 2.5 kHz')
    elif cat == '弹出点击':
        need(m['attack_ms'] <= 5 and m['seconds'] <= 0.25, '弹出和点击要又快又短')
    elif cat == '翻页':
        need(m['centroid_hz'] >= 2500 and m['low_ratio'] <= 0.05 and m['seconds'] <= 0.6, '翻页是短的高频沙沙声')
    elif cat == '提示音':
        need(200 <= m['centroid_hz'] <= 2500 and m['peak_pos'] <= 0.5, '提示音应在中频，响度前半就到顶')
    elif cat == '打字':
        need(m['centroid_hz'] >= 400 and m['attack_ms'] <= 5, '打字是尖的敲击声')
        if sound_id == 'typing':
            need(m['seconds'] >= 2 and m['centroid_hz'] >= 1500, '连续打字要有一串敲击（2 秒以上，重心 1.5 kHz 以上）')
    elif sound_id == 'riser':
        need(m['attack_ms'] >= 1000 and m['peak_pos'] >= 0.9, '上升铺垫要一路涨到最后')
    elif sound_id == 'fall-drop':
        need(m['peak_pos'] <= 0.1 and m['centroid_hz'] <= 1500, '下坠要从开头往下掉，重心在低中频')
    elif cat == '铺底':
        need(m['centroid_hz'] <= 400 and m['seconds'] >= 5 and m['attack_ms'] >= 1000 and 0.2 <= m['peak_pos'] <= 0.8, '铺底要低、要长、要缓缓起来')
    elif sound_id == 'heartbeat':
        need(0.8 <= m['period_s'] <= 0.9 and m['low_ratio'] >= 0.8, '心跳每 0.8 到 0.9 秒一下，以低频为主')
    elif sound_id == 'clock-tick':
        need(0.45 <= m['period_s'] <= 0.55 and m['centroid_hz'] >= 1000, '时钟每 0.5 秒一下，声音偏高')
    elif sound_id == 'stinger':
        need(m['attack_ms'] <= 20 and m['peak_pos'] <= 0.1 and m['centroid_hz'] >= 800 and m['low_ratio'] <= 0.05, '惊吓刺音要一下子拉响、偏高，没有大块低频')
    elif sound_id == 'screech':
        need(m['centroid_hz'] >= 1500 and m['low_ratio'] <= 0.05 and m['attack_ms'] <= 300, '尖啸要尖，起得快，没有大块低频')
    elif sound_id == 'creak':
        need(300 <= m['centroid_hz'] <= 3000 and m['attack_ms'] >= 200 and m['seconds'] >= 1, '吱呀声在中频，慢慢起来，一秒以上')
    return bad


def _entry(sound_id):
    for row in CATALOG:
        if row[0] == sound_id:
            return row
    return None


def render(sound_id, seconds=None):
    """合成一个音效，回 float 数组（单声道，48 kHz，峰值已按目录里的值对齐，头尾已渐入渐出）。种子来自编号，每次相同。
    seconds 只给 LONG 里那几个：照这个长度现做（铺底头尾各两秒起落，心跳、时钟一直敲到结尾）。"""
    _id, _name, _cat, _words, fn, peak_db, fade_in_ms = _entry(sound_id)
    rng = np.random.default_rng(zlib.crc32(sound_id.encode('utf-8')))
    x = np.asarray(fn(rng) if seconds is None else fn(rng, float(seconds)), dtype=np.float64)
    x = x - x.mean()
    n_in = max(2, int(fade_in_ms * SR / 1000))
    n_out = max(int(0.012 * SR), int(0.004 * SR))
    x[:n_in] *= np.sin(0.5 * np.pi * np.arange(n_in) / n_in) ** 2
    x[-n_out:] *= np.cos(0.5 * np.pi * np.arange(n_out) / n_out) ** 2
    x[0] = x[-1] = 0.0
    return x * (10 ** (peak_db / 20) / np.max(np.abs(x)))


def wav_bytes(x):
    """16 位单声道 48 kHz wav 的字节。"""
    buf = io.BytesIO()
    write_wav(buf, x)
    return buf.getvalue()


def write_wav(path, x):
    """16 位单声道 48 kHz wav；path 是路径或打开的文件。"""
    data = np.clip(np.round(x * 32767), -32768, 32767).astype('<i2').tobytes()
    with wave.open(path if hasattr(path, 'write') else str(path), 'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SR)
        out.writeframes(data)


def read_wav(path):
    with wave.open(str(path), 'rb') as src:
        raw = src.readframes(src.getnframes())
        return np.frombuffer(raw, dtype='<i2').astype(np.float64) / 32768.0, src.getframerate()


def analyze(x):
    """量出这个音效的几个数：时长、峰值、近似响度、频谱重心、能量带宽、低频占比、起音、峰值位置、头尾是否有咔哒。"""
    n = len(x)
    peak = float(np.max(np.abs(x)))
    frame = int(0.02 * SR)
    frames = n // frame
    rms = np.sqrt(np.mean(x[:frames * frame].reshape(frames, frame) ** 2, axis=1)) if frames else np.array([0.0])
    active = rms > rms.max() * 10 ** (-30 / 20)
    loud = float(np.sqrt(np.mean(np.repeat(active, frame) * x[:frames * frame] ** 2) * len(active) / max(active.sum(), 1)))
    power = np.abs(np.fft.rfft(x * np.hanning(n))) ** 2
    f = np.fft.rfftfreq(n, 1 / SR)
    total = power.sum()
    cum = np.cumsum(power) / total
    win = max(1, int(0.002 * SR))
    env = np.sqrt(np.convolve(x ** 2, np.ones(win) / win, mode='same'))
    top = env.max()
    edge = int(0.002 * SR)
    hop = int(0.005 * SR)
    coarse = np.sqrt(np.mean(x[:n // hop * hop].reshape(-1, hop) ** 2, axis=1))
    coarse = coarse - coarse.mean()
    auto = np.fft.irfft(np.abs(np.fft.rfft(coarse, 2 * len(coarse))) ** 2)[:len(coarse)]
    lo, hi = int(0.3 / 0.005), min(int(1.5 / 0.005), len(coarse) - 1)
    period = float((lo + np.argmax(auto[lo:hi])) * 0.005) if hi > lo and auto[0] > 0 else 0.0
    return dict(
        seconds=n / SR,
        peak_db=20 * np.log10(peak),
        loud_db=20 * np.log10(max(loud, 1e-9)),
        centroid_hz=float((f * power).sum() / total),
        band_lo_hz=float(f[np.searchsorted(cum, 0.05)]),
        band_hi_hz=float(f[np.searchsorted(cum, 0.95)]),
        low_ratio=float(power[f < 250].sum() / total),
        high_db=float(10 * np.log10(max(power[f >= 250].sum() / total, 1e-12))),   # 250 Hz 以上的能量占总能量多少分贝：低频类的音效也要有中高频才听得见
        attack_ms=float((np.argmax(env >= 0.9 * top) - np.argmax(env >= 0.1 * top)) * 1000 / SR),
        peak_pos=float(np.argmax(env) / n),
        tail_db=float(20 * np.log10(max(np.sqrt(np.mean(x[-n // 4:] ** 2)) / peak, 1e-9))),   # 最后四分之一的响度比峰值低多少
        period_s=period,                                                                         # 包络的重复周期（心跳、时钟、打字这类才有意义）
        edge_start=float(abs(x[0])),
        edge_end=float(abs(x[-1])),
        start_level=float(np.abs(x[:max(2, edge // 8)]).max()),   # 开头 0.25 毫秒内的最大幅度：渐入够快但不是一下跳满
        end_level=float(np.abs(x[-edge:]).max()),                 # 结尾 2 毫秒内的最大幅度：已经渐出到很小
    )


def _weight(n):
    f = np.fft.rfftfreq(n, 1 / SR)
    z = np.exp(-2j * np.pi * f / SR)
    h = np.ones_like(z)
    for b, a in (((1.53512485958697, -2.69169618940638, 1.19839281085285), (1.0, -1.69065929318241, 0.73248077421585)),
                 ((1.0, -2.0, 1.0), (1.0, -1.99004745483398, 0.99007225036621))):
        h = h * (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)
    return h


def lufs(x):
    """整段响度（LUFS）：K 计权、400 毫秒一块、-70 和 -10 两道门。没有声音回 None。"""
    n = len(x)
    if not n:
        return None
    hop = SR // 10
    if n <= SR:
        y = np.fft.irfft(np.fft.rfft(x) * _weight(n), n)
        if n <= 4 * hop:
            power = np.array([np.mean(y ** 2)])
        else:
            sq = np.concatenate([[0.0], np.cumsum(y ** 2)])
            starts = np.arange(0, n - 4 * hop + 1, hop)
            power = (sq[starts + 4 * hop] - sq[starts]) / (4 * hop)
    else:
        # 沿用整段 FFT 的首尾循环。两边各留 100 毫秒，滤波器尾音衰减后只取中间八格。
        h = _weight(SR)
        energy = []
        for i in range(0, n, 8 * hop):
            part = np.take(x, np.arange(i - hop, i + 9 * hop), mode='wrap')
            y = np.fft.irfft(np.fft.rfft(part) * h, SR)[hop:-hop]
            energy.extend(np.mean(y.reshape(8, hop) ** 2, axis=1))
        power = np.convolve(energy[:n // hop], np.full(4, 0.25), mode='valid')
    power = power[power > 10 ** ((-70 + 0.691) / 10)]
    if not len(power):
        return None
    power = power[power > np.mean(power) * 10 ** (-10 / 10)]
    return float(-0.691 + 10 * np.log10(np.mean(power)))


def under_voice(sound_id, loudness):
    """垫在口播（约 -15 LUFS）下面的建议音量倍数：铺底和心跳时钟压到约 -33 LUFS（比口播低十八分贝左右），
    撞击、刺音这类点缀到约 -21 LUFS（比口播低六分贝左右）。只是起点，听着不对再调。"""
    target = -33.0 if _entry(sound_id)[2] in ('铺底', '心跳时钟') else -21.0
    return min(2.0, max(0.01, round(10 ** ((target - loudness) / 20), 2)))


def lookup(sound_id):
    """目录里的一项：dict(id, name, cat, words, seconds)；没有这个编号回 None。"""
    row = _entry(sound_id)
    return row and dict(id=row[0], name=row[1], cat=row[2], words=row[3], seconds=SECONDS[row[0]])
