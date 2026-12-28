"""look timeline 集名：一集的全貌一张图。上面按时间线每隔几秒取一格缩略图（取的是那一刻最上层那段画面的素材帧，和剪辑页轨道上的缩略图同一个意思），
中间是每条轨的片段块和字，下面是每条声音轨的波形和整集混在一起的波形，切点、标记标在图上。
回话给不看图也能判断的数：黑场和空画面在哪、切点前后亮度跳多少、声音哪里没声、哪里快削波、哪个切点声音突然变大变小、最响最轻的一秒。
只解码，不编码视频。混音是照时间线算的近似：音量、音量关键帧、淡入淡出按直线算，变速只拉伸长短；要和成片一分不差请 look listen 成片。"""
import contextvars
import json
import math
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import media, scope, traced
from .audio import hear_from

np, Image, ImageDraw = scope.np, scope.Image, scope.ImageDraw

USAGE = ('look timeline 集名 [--every 秒] [--from 秒] [--to 秒] [--out 存成.png]：一集的缩略图带、每条轨的片段、声音波形和整集混音波形拼成一张图，'
         '切点和标记标在图上；回话给黑场、切点亮度跳变、没声的段、快削波的地方、切点上声音突变。')
SR = 4000            # 量波形用的采样率：只看起伏，够了
WIN = 0.05           # 波形一格 50 毫秒
MAX_TILES = 60
MIN_EVERY = 0.25
SILENT_DB, SILENT_MIN = -45.0, 0.5
HOT_DB = -1.0
JUMP_DB = 12.0       # 切点前后各半秒响度差这么多才说
FLOOR = -60.0        # 比它轻的都按它算，静音那头不报一百多 dB 的差
BLACK = 4.0          # 平均亮度（满分 100）低于它算黑场
W = 1600
BUDGET = 80          # 整条命令最多花这么多秒取图、解声音（插件 100 秒内回话，留出画图的余量）；到点没做的照实说
PAD = 0.5            # 声音多算到范围两头外各半秒：切点前后各比半秒


class Bad(media.LookError):
    pass


def opts(args):
    keys = {'--every': None, '--from': None, '--to': None, '--out': None}
    name, i = None, 0
    while i < len(args):
        x = args[i]
        k, eq, v = x.partition('=')
        if k in keys:
            if not eq:
                if i + 1 >= len(args):
                    raise Bad(f'{k} 后面要写值。{USAGE}')
                v = args[i + 1]
                i += 1
            keys[k] = v
        elif x.startswith('-'):
            raise Bad(f'look timeline 不认 {x}。{USAGE}')
        elif name is None:
            name = x
        else:
            raise Bad(f'look timeline 一次看一集，多写了「{x}」。')
        i += 1
    if not name:
        raise Bad(f'要写看哪一集。{USAGE}')
    num = {}
    for k in ('--every', '--from', '--to'):
        if keys[k] is not None:
            try:
                num[k] = float(keys[k])
            except ValueError:
                raise Bad(f'{k} 要写秒数，收到「{keys[k]}」。')
            if not math.isfinite(num[k]) or num[k] < 0:
                raise Bad(f'{k} 要写 0 以上的秒数。')
    return name, num.get('--every'), num.get('--from'), num.get('--to'), keys['--out']


def episode(work, name, source_of):
    rel = name if name.endswith('.json') else f'时间线/{name}.json'
    path = source_of(work, rel, '这一集的时间线')
    if not path.is_file():
        names = sorted(p.stem for p in (work / '时间线').glob('*.json')) if (work / '时间线').is_dir() else []
        raise Bad(f'项目里没有「{name}」这一集。' + (f'现有的集：{"、".join(names[:12])}。' if names else '时间线文件夹是空的，先用 cut new 建一集。'))
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as e:
        raise Bad(f'这一集的时间线文件读不了（{e}），先用 cut show {name} 看看。')
    if not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list):
        raise Bad(f'「{name}」不像小薇的时间线文件（没有 tracks）。')
    return doc


def clips(doc, kind):
    for ti, t in enumerate(doc['tracks']):
        if isinstance(t, dict) and t.get('kind') == kind:
            for c in t.get('clips') or []:
                if isinstance(c, dict) and isinstance(c.get('start'), (int, float)) and isinstance(c.get('duration'), (int, float)) and c['duration'] > 0:
                    yield ti, t, c


def total_of(doc):
    return max((c['start'] + c['duration'] for k in ('video', 'audio', 'text') for _, t, c in clips(doc, k) if not c.get('hidden')), default=0.0)


def src_time(c, t):
    sp = c.get('speed') or 1
    if c.get('freeze'):
        return float(c.get('in') or 0)
    if c.get('reverse'):
        return float(c.get('in') or 0) + (c['start'] + c['duration'] - t) * sp
    return float(c.get('in') or 0) + (t - c['start']) * sp


def top_clip(doc, t):
    """这一刻最上层看得见的画面片段（数组里越靠后越在上）。调节片段不是画面，跳过。"""
    best = None
    for _, tr, c in clips(doc, 'video'):
        if tr.get('hidden') or c.get('hidden') or c.get('adjust') or (c.get('opacity') is not None and c['opacity'] <= 0.05):
            continue
        if c['start'] <= t < c['start'] + c['duration']:
            best = (tr, c)
    return best


class Media:
    """每个素材只量一次：在不在、有没有声音。"""
    def __init__(self, work, source_of):
        self.work, self.source_of, self.info = work, source_of, {}

    def get(self, rel):
        if rel not in self.info:
            try:
                p = self.source_of(self.work, rel)
                pic = p.suffix.lower() in scope.PICTURES
                self.info[rel] = (p, None if pic or not p.is_file() else media.probe(str(p))) if p.is_file() else (None, None)
            except media.LookError:
                self.info[rel] = (None, None)
        return self.info[rel]


def thumb(mm, tr_c, t, w, deadline=None):
    if deadline is not None and time.monotonic() > deadline:
        return None, '超时'
    if not tr_c:
        return None, '空'
    tr, c = tr_c
    if c.get('solid'):
        col = str(c['solid']).lstrip('#')
        try:
            rgb = [int(col[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        except ValueError:
            rgb = [0, 0, 0]
        return np.ones((9, 16, 3), np.float32) * np.array(rgb, np.float32), '纯色'
    path, info = mm.get(str(c.get('media') or ''))
    if path is None:
        return None, '缺素材'
    st = src_time(c, t)
    if info and info.get('duration'):
        st = min(max(0.0, st), max(0.0, info['duration'] - 0.05))
    try:
        return scope.safe_grab(mm.work, path, info, st, width=w), ''
    except media.LookError as exc:
        if '遮挡' in str(exc):
            raise
        return None, '取不出'


def decode(path, lo, length, timeout=60, by_sample=False, blocks=None):
    """这一段声音，单声道 4000 Hz 浮点。"""
    if by_sample:
        # 时间线按从头解出的样本编号取值。时间戳有延迟或缺口时不能用跳转秒数代替样本数。
        seek, cut = hear_from(path, 0)
        cut += (f',aformat=sample_fmts=flt:sample_rates={SR}:channel_layouts=mono,'
                f'atrim=start_sample={round(lo * SR)}:end_sample={round((lo + length) * SR)}')
        if blocks:
            # 按连续样本号切整秒块，不拿可能断开的时间戳当数组下标。
            keep = '+'.join(f'between(n,{a},{b - 1})' for a, b in blocks)
            cut += f",asetnsamples=n={SR}:p=0,aselect='{keep}',asetpts=N/SR/TB"
    else:
        seek, cut = hear_from(path, round(lo, 3), round(max(0.01, length), 3))
    code, out, err = media.run([media.find_tool('ffmpeg'), '-hide_banner', '-nostdin', '-v', 'error', '-dts_delta_threshold', '1000000', *seek,
                                '-i', str(path), '-af', cut, '-vn', '-ac', '1', '-ar', str(SR), '-f', 'f32le', '-'], binary=True, timeout=max(1, timeout))
    if code != 0 or len(out) % 4:
        return None
    return np.frombuffer(out, np.float32).copy()


def gain_curve(c, n, offset=0.0):
    """这一段从片段里第 offset 秒起、n 个样本的音量。"""
    t = (round(offset * SR) + np.arange(n)) / SR
    g = np.full(n, float(c.get('volume', 1) if c.get('volume') is not None else 1), np.float32)
    keys = (c.get('keys') or {}).get('volume') if isinstance(c.get('keys'), dict) else None
    if isinstance(keys, list) and keys:
        kt = [float(k[0]) for k in keys if isinstance(k, list) and len(k) >= 2]
        kv = [float(k[1]) for k in keys if isinstance(k, list) and len(k) >= 2]
        if kt:
            g = np.interp(t, kt, kv).astype(np.float32)
    fi, fo, d = float(c.get('fade_in') or 0), float(c.get('fade_out') or 0), c['duration']
    if fi > 0:
        a = float(c.get('fade_in_from') or 0)
        g *= np.clip(a + (1 - a) * t / fi, 0, 1)
    if fo > 0:
        b = float(c.get('fade_out_to') or 0)
        g *= np.clip(b + (1 - b) * (d - t) / fo, 0, 1)
    return g


def _first_bin(lo):
    # 波形格子仍按时间线零点对齐，给切点比较留足前半秒。
    return max(0, int(lo / WIN) - int(PAD / WIN))


def sound(doc, mm, total, lo=0.0, hi=None, deadline=None):
    """每条有声音的轨一条波形，再加一条混音。只算和 [lo-0.5, hi+0.5] 重叠的那几段；同一份素材被好几段用到时合并相邻区间；
    几份素材并着解，到 deadline 还没解的不解，回 late（没算的段数）。隐藏的画面轨照样出声（隐藏只藏画面，和预览、导出一样），关了声音（muted）的轨不算。"""
    hi = total if hi is None else hi
    a1 = min(total, hi + PAD)
    origin = _first_bin(lo) * int(SR * WIN)
    n = int(math.ceil(a1 * SR)) + 1 - origin
    parts, by = [], defaultdict(list)
    for ti, tr in enumerate(doc['tracks']):
        if not isinstance(tr, dict) or tr.get('kind') not in ('video', 'audio') or tr.get('muted'):
            continue
        for c in tr.get('clips') or []:
            if not isinstance(c, dict) or c.get('hidden') or c.get('adjust') or c.get('solid') or c.get('freeze') or not c.get('media') or (c.get('volume') == 0 and not (c.get('keys') or {}).get('volume')):   # 定格、分离过音频（volume=0）的画面片段不出声
                continue
            if not isinstance(c.get('start'), (int, float)) or not isinstance(c.get('duration'), (int, float)) or c['duration'] <= 0:
                continue
            first = round(c['start'] * SR)
            duration = round(c['duration'] * SR)
            x0, x1 = max(0, origin - first), min(duration, n - 1 + origin - first)
            if x1 <= x0:
                continue
            rel = str(c['media'])
            path, info = mm.get(rel)
            if path is None or not info or not info.get('audio'):
                continue
            # 先固定整段的采样网格，再取窗口。倒放和变速都不能在窗口边上重新起算。
            inn = float(c.get('in') or 0)
            length = c['duration'] * (c.get('speed') or 1)
            count = round(length * SR)
            if count <= 0:
                continue
            scale = (count - 1) / max(1, duration - 1)
            left, right = math.floor(x0 * scale), math.ceil((x1 - 1) * scale) + 1
            start = round(inn * SR)
            stop = min(start + count, round((inn + length) * SR))
            a, b = (count - right, count - left) if c.get('reverse') else (left, right)
            item = (ti, c, first, x0, x1, scale, left, start + a, start + b, stop)
            parts.append(item)
            by[rel].append(item)

    units = []
    for rel, items in by.items():
        path, _ = mm.get(rel)
        # 相邻片段只读一次。相隔很远的段分开，避免保留中间大片不用的采样。
        groups = []
        for it in sorted(items, key=lambda row: row[7]):
            a, b = it[7:9]
            if not groups or a > groups[-1][1] + SR:
                groups.append([a, b, []])
            groups[-1][1] = max(groups[-1][1], b)
            groups[-1][2].append(it)
        # 把同源的分散窗口交给一次解码。限制每条命令的表达式长度。
        for i in range(0, len(groups), 64):
            units.append((path, groups[i:i + 64]))
    got, late = {}, 0

    def work(unit):
        path, groups = unit
        if deadline is not None and time.monotonic() > deadline:
            return [(items, a, None) for a, _, items in groups]
        left = 60 if deadline is None else min(60, deadline - time.monotonic())
        try:
            if len(groups) == 1:
                a, b, items = groups[0]
                return [(items, a, decode(path, a / SR, (b - a) / SR, left, True))]
            blocks = [(a // SR, (b + SR - 1) // SR) for a, b, _ in groups]
            data = decode(path, 0, blocks[-1][1], left, True, blocks)
            offset, result = 0, []
            for (start, end), (_, _, items) in zip(blocks, groups):
                size = (end - start) * SR
                result.append((items, start * SR, None if data is None else data[offset:offset + size]))
                offset += size
            return result
        except media.LookError:
            return [(items, a, None) for a, _, items in groups]

    with ThreadPoolExecutor(4) as pool:
        for group, base, seg in (row for batch in pool.map(work, units) for row in batch):
            for it in group:
                a, b, stop = it[7:]
                got[id(it)] = None if seg is None else seg[a - base:max(a, min(b, stop)) - base]
    bufs = {}
    for it in parts:
        ti, c, first, x0, x1, scale, left, a, b, _ = it
        seg = got[id(it)]
        if seg is None:
            if ti not in bufs:
                bufs[ti] = np.zeros(n, np.float32)
            bufs[ti][first + x0 - origin:first + x1 - origin] = np.nan
            late += 1
            continue
        if len(seg) < b - a:
            seg = np.pad(seg, (0, b - a - len(seg)))
        if c.get('reverse'):
            seg = seg[::-1]
        if scale != 1:
            pos = np.arange(x0, x1) * scale - left
            seg = np.interp(pos, np.arange(len(seg)), seg).astype(np.float32)
        if ti not in bufs:
            bufs[ti] = np.zeros(n, np.float32)
        buf = bufs[ti]
        buf[first + x0 - origin:first + x1 - origin] += seg * gain_curve(c, x1 - x0, x0 / SR)
    lanes = [dict(track=tr.get('id') or f'轨{ti + 1}', name=tr.get('name') or '', kind=tr['kind'], wave=bufs[ti])
             for ti, tr in enumerate(doc['tracks']) if ti in bufs]
    mix = np.sum([l['wave'] for l in lanes], axis=0) if lanes else np.zeros(n, np.float32)
    return lanes, mix, late


def env(wave):
    """每 50 毫秒一格：均方根和峰值，dBFS。"""
    k = int(SR * WIN)
    m = len(wave) // k
    x = wave[:m * k].reshape(m, k) if m else np.zeros((0, k), np.float32)
    rms = np.sqrt((x ** 2).mean(axis=1)) if m else np.zeros(0)
    peak = np.abs(x).max(axis=1) if m else np.zeros(0)
    db = lambda v: 20 * np.log10(np.maximum(v, 1e-6))
    return db(rms), db(peak), x.min(axis=1) if m else np.zeros(0), x.max(axis=1) if m else np.zeros(0)


def runs(mask, step, min_len):
    out, start = [], None
    for i, v in enumerate(list(mask) + [False]):
        if v and start is None:
            start = i
        elif not v and start is not None:
            if (i - start) * step >= min_len:
                out.append((round(start * step, 2), round(i * step, 2)))
            start = None
    return out


def cut_points(doc):
    pts = set()
    for _, tr, c in clips(doc, 'video'):
        if tr.get('main') and not c.get('hidden'):
            pts.add(round(c['start'], 3))
            pts.add(round(c['start'] + c['duration'], 3))
    return sorted(pts)


def some(items, n=8):
    """列前 n 条，多了说一共几处，逐条都在 .tsv 和图上。"""
    return '、'.join(items[:n]) + (f' 等 {len(items)} 处' if len(items) > n else '')


def fmt(t):
    return f'{t:.2f}'.rstrip('0').rstrip('.')


# ---------- 画图 ----------

def draw(doc, name, lo, hi, samples, lanes, mix_env, cuts, marks, silent, hot):
    f, fs = scope.font(15), scope.font(12)
    span = max(hi - lo, 1e-6)
    X = lambda t: 60 + (t - lo) / span * (W - 80)
    cw, ch = doc.get('canvas', {}).get('width') or 16, doc.get('canvas', {}).get('height') or 9
    tile_w = max(16, int((W - 80) / max(1, len(samples))))
    tile_h = max(24, min(140, int(tile_w * ch / cw)))
    vtracks = [tr for tr in doc['tracks'] if isinstance(tr, dict) and tr.get('kind') in ('video', 'text', 'audio')]
    lane_h, wave_h, mix_h = 20, 46, 120
    H = 40 + 22 + tile_h + 12 + len(vtracks) * (lane_h + 4) + 10 + len(lanes) * (wave_h + 18) + mix_h + 40
    im = Image.new('RGB', (W, H), (22, 22, 24))
    d = ImageDraw.Draw(im, 'RGBA')
    d.text((12, 8), f'{name}  第 {fmt(lo)} 到 {fmt(hi)} 秒  每格 {fmt(samples[1]["t"] - samples[0]["t"]) if len(samples) > 1 else "-"} 秒', fill=(240, 240, 240), font=f)
    y = 40
    step = 10 ** math.floor(math.log10(span / 8)) if span > 0 else 1
    step *= 5 if span / step > 40 else 2 if span / step > 16 else 1
    t = math.ceil(lo / step) * step
    while t <= hi + 1e-9:
        d.line([(X(t), y + 12), (X(t), y + 20)], fill=(150, 150, 150))
        d.text((X(t) + 2, y), fmt(t), fill=(160, 160, 160), font=fs)
        t += step
    y += 22
    for s in samples:
        x = int(X(s['t'] - s['step'] / 2))
        if s['img'] is not None:
            tile = Image.fromarray((s['img'] * 255).astype(np.uint8)).resize((tile_w - 1, tile_h), Image.BILINEAR)
            im.paste(tile, (x, y))
        else:
            d.rectangle([x, y, x + tile_w - 2, y + tile_h - 1], fill=(50, 20, 20) if s['note'] in ('缺素材', '取不出') else (10, 10, 10))
            d.text((x + 3, y + 3), s['note'], fill=(220, 120, 120), font=fs)
        if s['luma'] is not None and s['luma'] < BLACK:
            d.rectangle([x, y, x + tile_w - 2, y + tile_h - 1], outline=(255, 70, 70), width=2)
    y += tile_h + 12
    palette = {'video': (70, 120, 200), 'text': (190, 140, 60), 'audio': (70, 170, 110)}
    for tr in vtracks:
        d.text((6, y + 3), (tr.get('id') or '')[:6], fill=(170, 170, 170), font=fs)
        for c in tr.get('clips') or []:
            if not isinstance(c, dict) or not isinstance(c.get('start'), (int, float)) or not isinstance(c.get('duration'), (int, float)):
                continue
            a, b = max(lo, c['start']), min(hi, c['start'] + c['duration'])
            if b <= a:
                continue
            col = palette[tr['kind']] if not c.get('adjust') else (150, 90, 170)
            d.rectangle([X(a), y, max(X(a), X(b) - 1), y + lane_h], fill=col + ((90,) if c.get('hidden') or tr.get('hidden') else (200,)))
            label = str(c.get('text') or c.get('shot') or Path(str(c.get('media') or '')).name or ('调节' if c.get('adjust') else c.get('solid') or ''))
            room = int((X(b) - X(a)) / 12)
            if room >= 2:
                d.text((X(a) + 3, y + 3), label.replace('\n', ' ')[:room], fill=(255, 255, 255), font=fs)
        y += lane_h + 4
    y += 10
    k = int(SR * WIN)

    def wave(lane_y, h, mn, mx, rmsdb, color):
        mid = lane_y + h / 2
        n = len(mn)
        for px in range(60, W - 20):
            t0 = lo + (px - 60) / (W - 80) * span
            t1 = lo + (px + 1 - 60) / (W - 80) * span
            i0, i1 = int(t0 / WIN), max(int(t0 / WIN) + 1, int(t1 / WIN))
            i0, i1 = i0 - _first_bin(lo), i1 - _first_bin(lo)
            if i0 >= n:
                break
            if not np.isfinite(mn[i0:i1]).all():
                d.line([(px, lane_y), (px, lane_y + h)], fill=(180, 110, 35, 170))
                continue
            a, b = max(-1.0, float(mn[i0:i1].min())), min(1.0, float(mx[i0:i1].max()))   # 几条轨叠起来会超过满幅，画到栏边为止
            d.line([(px, mid - b * h / 2), (px, mid - a * h / 2)], fill=color)
        d.line([(60, mid), (W - 20, mid)], fill=(90, 90, 90, 120))
    for lane in lanes:
        _, _, mn, mx = env(lane['wave'])
        d.text((6, y), f'{lane["track"]} {lane["name"]}'.strip()[:24], fill=(170, 200, 170), font=fs)
        wave(y + 16, wave_h, mn, mx, None, (90, 200, 130))
        y += wave_h + 18
    rmsdb, pkdb, mn, mx = mix_env
    d.text((6, y), '混音（照时间线算）  灰底没声  红色快削波' + ('  棕色未核' if np.isnan(rmsdb).any() else ''), fill=(220, 220, 220), font=fs)
    for a, b in silent:
        if b > lo and a < hi:
            d.rectangle([X(max(a, lo)), y + 16, X(min(b, hi)), y + 16 + mix_h], fill=(120, 120, 120, 60))
    wave(y + 16, mix_h, mn, mx, rmsdb, (120, 190, 255))
    for a, b in hot:
        d.rectangle([X(a), y + 16, X(b) + 1, y + 16 + mix_h], fill=(255, 40, 40, 110))
    bottom = y + 16 + mix_h
    for c in cuts:
        if lo <= c <= hi:
            d.line([(X(c), 62), (X(c), bottom)], fill=(255, 255, 255, 70))
    for m in marks:
        if lo <= m['t'] <= hi:
            x = X(m['t'])
            d.polygon([(x - 6, 40), (x + 6, 40), (x, 52)], fill=(255, 170, 40))
            d.line([(x, 52), (x, bottom)], fill=(255, 170, 40, 120))
            d.text((x + 8, 40), str(m.get('label') or '')[:16], fill=(255, 190, 80), font=fs)
    return im


# ---------- 命令 ----------

@traced.told
def run(args, ctx, source_of, own_folder):
    if np is None:
        return '看时间线全貌要 numpy 和 Pillow，这台电脑没装。请用户装上（pip install numpy pillow）。', 1
    if not args or args[0] in ('help', '-h', '--help'):
        return USAGE, 0
    name, every, lo, hi, out = opts(args)
    deadline = time.monotonic() + BUDGET
    work = Path(ctx['work']).resolve()
    doc = episode(work, name, source_of)
    total = total_of(doc)
    if total <= 0:
        raise Bad(f'「{name}」还是空的，没有片段可看。先用 cut add 放素材。')
    lo = 0.0 if lo is None else lo
    hi = total if hi is None else min(hi, total)
    if hi <= lo:
        raise Bad(f'--from 要小于 --to，而且在片长 {fmt(total)} 秒以内。')
    span = hi - lo
    if every is None:
        every = max(MIN_EVERY, span / 24)   # 一张 1600 宽的图 24 格，每格六七十像素还认得出画面
        every = float(f'{every:.2g}')
    if every < MIN_EVERY:
        raise Bad(f'--every 最小 {MIN_EVERY} 秒。')
    n = int(math.floor(span / every + 1e-9))
    if n > MAX_TILES:
        raise Bad(f'第 {fmt(lo)} 到 {fmt(hi)} 秒每 {fmt(every)} 秒一格要 {n} 格，一张图最多 {MAX_TILES} 格。把 --every 调到 {fmt(math.ceil(span / MAX_TILES * 100) / 100)} 以上，或用 --from --to 只看一段。')
    n = max(1, n)
    mm = Media(work, source_of)
    times = [lo + (i + 0.5) * span / n for i in range(n)]
    tops = [top_clip(doc, t) for t in times]
    for tc in tops:
        if tc and tc[1].get('media'):
            mm.get(str(tc[1]['media']))
    tile_px = max(96, min(320, int((W - 80) / n)))
    with ThreadPoolExecutor(4) as pool:
        got = [x.result() for x in [pool.submit(contextvars.copy_context().run, thumb, mm, tc, t, tile_px, deadline) for tc, t in zip(tops, times)]]
    samples = []
    for t, tc, (img, note) in zip(times, tops, got):
        y = float(scope.luma(img).mean() * 100) if img is not None else None   # 空画布单说，不算黑场
        samples.append(dict(t=round(t, 3), at=t, step=span / n, img=img, note=note, luma=None if y is None else round(y, 1),   # at 是没取整的采样时刻，比切点、算素材秒都用它
                            clip=tc[1].get('id') if tc else '', media=str(tc[1].get('media') or '') if tc else '',
                            src=src_time(tc[1], t) if tc else None))
    lanes, mix, _ = sound(doc, mm, total, lo, hi, deadline)
    rmsdb, pkdb, mn, mx = env(mix)
    offset = _first_bin(lo)
    origin = offset * int(SR * WIN)
    a0, a1 = int(lo / WIN) - offset, int(math.ceil(hi / WIN)) - offset
    silent = [(a + lo, b + lo) for a, b in runs(rmsdb[a0:a1] < SILENT_DB, WIN, SILENT_MIN)]
    hot = [(a + lo, b + lo) for a, b in runs(pkdb[a0:a1] > HOT_DB, WIN, WIN)]
    cuts = [c for c in cut_points(doc) if lo < c < hi]
    marks = [m for m in doc.get('markers') or [] if isinstance(m, dict) and isinstance(m.get('t'), (int, float)) and lo <= m['t'] <= hi]   # 只说看的这一段里的
    lines = []
    blacks = runs([s['luma'] is not None and s['luma'] < BLACK for s in samples], span / n, span / n)
    empty = [s['t'] for s in samples if s['note'] == '空']
    missing = sorted({s['media'] for s in samples if s['note'] in ('缺素材', '取不出')})
    lumas = [s['luma'] for s in samples if s['luma'] is not None]
    lines.append(f'画面：{n} 格，每格 {fmt(span / n)} 秒，平均亮度 {fmt(min(lumas)) if lumas else "-"} 到 {fmt(max(lumas)) if lumas else "-"}（满分 100）。'
                 + (f'黑场（平均亮度低于 {BLACK:g}）：' + some([f'第 {fmt(a + lo)} 到 {fmt(b + lo)} 秒' for a, b in blacks]) + '。' if blacks else '没有黑场。')
                 + (f'没有画面的地方（空画布）：{some([f"第 {fmt(t)} 秒" for t in empty])} 附近。' if empty else '')
                 + (f'这些素材取不出画面：{"、".join(missing[:6])}。' if missing else ''))
    jumps, unseen = [], 0
    mains = [c for _, tr, c in clips(doc, 'video') if tr.get('main') and not c.get('hidden')]
    for c in cuts:   # 只拿落在切点两边那两段里的格来比；格子稀、那一段一格都没取到就不比
        ends = {m.get('id') for m in mains if abs(m['start'] + m['duration'] - c) < 1e-3}
        starts = {m.get('id') for m in mains if abs(m['start'] - c) < 1e-3}
        before = [s for s in samples if s['at'] < c and s['clip'] in ends and s['luma'] is not None]
        after = [s for s in samples if s['at'] > c and s['clip'] in starts and s['luma'] is not None]
        if not before or not after:
            unseen += 1
            continue
        if abs(after[0]['luma'] - before[-1]['luma']) >= 30:
            jumps.append(f'第 {fmt(c)} 秒（{fmt(before[-1]["luma"])}→{fmt(after[0]["luma"])}）')
    lines.append(f'切点（主轨）{len(cuts)} 个' + (f'，前后亮度跳 30 以上的：{some(jumps)}' if jumps else '，量到的没有亮度大跳的') + '。'
                 + (f'有 {unseen} 个切点两边没都取到格，没比亮度，要细看用 --from --to 缩小范围。' if unseen else '')
                 + (f'标记 {len(marks)} 个：' + some([f'{fmt(m["t"])} 秒「{str(m.get("label") or "")[:12]}」' for m in marks]) + '。' if marks else ''))
    unknown = runs(np.isnan(rmsdb[a0:a1]), WIN, WIN)
    if unknown:
        lines.append('声音未核：' + some([f'第 {fmt(max(lo, (a0 + offset) * WIN + a))} 到 {fmt(min(hi, (a0 + offset) * WIN + b))} 秒' for a, b in unknown])
                     + '。音频解码失败或超时，图中标棕色。')
    if not lanes:
        lines.append('声音：这一段没有出声的片段（声音轨、画面里的原声都没有）。')
    elif np.isfinite(rmsdb[a0:a1]).any():
        seg = rmsdb[a0:a1]
        whole = 10 * math.log10(max(1e-12, float((mix[int(lo * SR) - origin:int(hi * SR) - origin] ** 2).mean()))) if not unknown else None
        per_s = [(lo + i, float(10 * np.log10(max(1e-12, (10 ** (seg[int(i / WIN):int((i + 1) / WIN)] / 10)).mean())))) for i in range(int(span)) if len(seg[int(i / WIN):int((i + 1) / WIN)]) and np.isfinite(seg[int(i / WIN):int((i + 1) / WIN)]).all()]
        loud = max(per_s, key=lambda x: x[1]) if per_s else None
        quiet = min((p for p in per_s if p[1] > SILENT_DB), key=lambda x: x[1], default=None)
        sj = []
        half = int(0.5 / WIN)
        for c in cuts:
            i = int(c / WIN) - offset
            if i - half >= 0 and i + half <= len(rmsdb) and np.isfinite(rmsdb[i - half:i + half]).all():
                b4 = max(FLOOR, 10 * math.log10(max(1e-12, float((10 ** (rmsdb[i - half:i] / 10)).mean()))))
                af = max(FLOOR, 10 * math.log10(max(1e-12, float((10 ** (rmsdb[i:i + half] / 10)).mean()))))
                if abs(af - b4) >= JUMP_DB and max(af, b4) > SILENT_DB:
                    gone = '（后面没声了）' if af < SILENT_DB else '（前面没声）' if b4 < SILENT_DB else ''
                    sj.append(f'第 {fmt(c)} 秒{"突然变大" if af > b4 else "突然变小"} {abs(af - b4):.0f} dB{gone}')
        lines.append(('声音：只统计已核的部分' if unknown else f'声音：{len(lanes)} 条轨出声，整段均方根 {whole:.1f} dBFS（照时间线算的近似，不是 LUFS）')
                     + (f'，最响的一秒是第 {fmt(loud[0])} 秒（{loud[1]:.0f} dBFS）' if loud else '')
                     + (f'，有声的里最轻的一秒是第 {fmt(quiet[0])} 秒（{quiet[1]:.0f} dBFS）' if quiet else '') + '。'
                     + (f'没声（低于 {SILENT_DB:g} dBFS 超过 {SILENT_MIN:g} 秒）：' + some([f'第 {fmt(a)} 到 {fmt(b)} 秒' for a, b in silent]) + '。' if silent else '没有超过半秒的没声段。')
                     + (f'快削波（峰值高于 {HOT_DB:g} dBFS）：' + some([f'第 {fmt(a)} 秒' for a, _ in hot]) + '，把那段音量调低。' if hot else '')
                     + (f'切点上声音突变：{some(sj)}。' if sj else ''))
    slow = sum(s['note'] == '超时' for s in samples)
    if slow:
        lines.append(f'没在 {BUDGET} 秒里量完：{slow} 格缩略图没取。用 --from --to 分段看。')
    folder = own_folder(work, ctx.get('scratch', '.creator/scratch')) / 'look' / 'timeline'
    folder.mkdir(parents=True, exist_ok=True)
    if out and Path(out).suffix.lower() not in ('.png', '.jpg', '.jpeg'):
        out = out + '.png'   # 没写扩展名就存 PNG
    dest = source_of(work, out, '输出位置', '写') if out else folder / (f'全貌_{Path(name).stem}' + ('' if (lo, hi) == (0.0, total) else f'_{fmt(lo)}-{fmt(hi)}秒') + '.png')
    from .outputs import kept, publish
    asked = dest.relative_to(work).as_posix()
    image = draw(doc, name, lo, hi, samples, lanes, (rmsdb, pkdb, mn, mx), cuts, marks, silent, hot)
    rows = ['秒\t片段\t素材\t素材第几秒\t平均亮度\t混音均方根dBFS']
    for s in samples:
        i = int(s['t'] / WIN) - offset
        rows.append(f'{fmt(s["t"])}\t{s["clip"]}\t{s["media"]}\t{"" if s["src"] is None else fmt(s["src"])}\t'
                    f'{"" if s["luma"] is None else fmt(s["luma"])}\t{f"{rmsdb[i]:.1f}" if i < len(rmsdb) and lanes and np.isfinite(rmsdb[i]) else ""}')
    dest = publish(dest, image.save, (lambda p: p.with_suffix('.tsv'), '\n'.join(rows) + '\n'))
    traced.made(work, dest, '时间线全貌')
    tsv = dest.with_suffix('.tsv')
    rel = dest.relative_to(work).as_posix()   # --out 经 source_of 查过，一定在项目里
    return (f'「{name}」第 {fmt(lo)} 到 {fmt(hi)} 秒的全貌（只解码，没出视频）：\n' + '\n'.join(lines)
            + f'\n图 {rel}（缩略图带、每条轨的片段、每条声音轨和混音的波形，白线是切点、橙色是标记、红框是黑场）；逐格数字在 {tsv.relative_to(work).as_posix()}。' + (kept(asked, rel) if out else ''), 0)
