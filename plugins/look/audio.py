"""试听片段、波形、声道和响度。不识别内容。"""
import math
import os
import re
import statistics
import struct
from . import media as ff
from .media import LookError, fmt_t
FLOOR = -120.0


def _db(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return FLOOR
    if math.isnan(v) or v < FLOOR:
        return FLOOR
    return min(v, 60.0)


def audio_stream(info, stream=0):
    if not info["audio"]:
        raise LookError("这个文件没有音轨。")
    if stream < 0 or stream >= len(info["audio"]):
        raise LookError(f"只有 {len(info['audio'])} 条音轨，没有第 {stream} 条（从 0 数）。")
    return info["audio"][stream]


def loose(path):
    """是不是 ts、mpg 这一类：里面没有跳转用的目录，跳过去靠估。看内容认，不看名字，下载来的常有内容是 ts、名字叫 .mp4 的；读不到内容才看名字。"""
    try:
        with open(path, 'rb') as f:
            head = f.read(2048)
    except OSError:
        head = b''
    if len(head) < 1024:
        return str(path).lower().endswith(('.ts', '.mts', '.m2ts', '.m2t', '.mpg', '.mpeg', '.vob'))
    return head[:3] == b'\0\0\1' or any(all(head[k + n * i] == 0x47 for i in range(5)) for n in (188, 192, 204) for k in range(n))


def hear_from(path, at, length=None):
    """从第 at 秒起读声音（给了 length 就只读这么多秒）：(写在 -i 前面的参数, 接在滤镜最前面的一截)，出来第 0 秒就是 at。
    新版 ffmpeg（9.0.2 量过）跳过去以后，解出来的第一包声音是丢掉的（AAC 最多二十几毫秒），起点正好落在那一包里，读到的就从后面开始。
    所以早跳 1 秒再按样本截准；不到 1.2 秒的从头读，不写 -ss（连 -ss 0 都会丢）。多出来的 0.2 秒是给带 B 帧的 flv 留的：跳到离开头太近的地方，ffmpeg 会错跳到一两秒以后。
    1 秒在什么采样率下都是整数个样本，截出来和直接跳落在同一个样本上。"""
    at = max(0.0, round(at, 6))
    if loose(path):   # 这一类照旧直接跳：不丢第一包；从头读的话，ffmpeg 会把第一声当成第 0 秒
        seek, skip = ['-ss', f'{at:.6f}'], 0.0
    else:
        seek, skip = (['-ss', f'{at - 1:.6f}'], 1.0) if at > 1.2 else ([], at)
    until = '' if length is None else f':end={skip + length:.6f}'
    return seek, f'atrim=start={skip:.6f}{until},asetpts=PTS-round({skip:.6f}*SR)'


def windows(src, info, start, dur, win, work, stream=0):
    """每个窗口每个声道的 RMS、峰值、峰值点数。一遍 -vn 解码，声音解码不重。"""
    a = audio_stream(info, stream)
    sr = a["sample_rate"] or 48000
    n = max(int(sr * win), 16)
    stf = f"_aw_{os.getpid()}.txt"
    seek, cut = hear_from(info["path"], round(start, 4), round(dur, 4))
    af = (f"{cut},asetnsamples=n={n}:p=0,astats=metadata=1:reset=1:measure_overall=none:measure_perchannel=Peak_level+RMS_level+Peak_count+Flat_factor,"
          f"ametadata=print:file={stf}")
    args = ["-vn", *seek, "-i", info["path"], "-map", f"0:a:{stream}", "-af", af, "-f", "null", "-"]
    code, _, err = ff.ffmpeg(args, cwd=work, timeout=900)
    path = os.path.join(work, stf)
    if code != 0 or not os.path.isfile(path):
        raise LookError(f"读声音失败：{err.strip()[:300]}")
    raw = ff.parse_metadata_print(ff.read_text(path))
    os.remove(path)
    ch = a["channels"] or 1
    rows = []
    for f in raw:
        t = f.get("t")
        if t is None:
            continue
        rows.append({"t": start + t, "rms": [_db(f.get(f"astats.{c}.RMS_level")) for c in range(1, ch + 1)],
                     "peak": [_db(f.get(f"astats.{c}.Peak_level")) for c in range(1, ch + 1)],
                     "pcount": [float(f.get(f"astats.{c}.Peak_count", 0) or 0) for c in range(1, ch + 1)],
                     "flat": [float(f.get(f"astats.{c}.Flat_factor", 0) or 0) for c in range(1, ch + 1)]})
    return rows, ch


def loudness(src, info, start, dur, work, stream=0):
    """整段的综合响度和真峰（对这个文件解码后的声音量，所以过完 AAC 之后的真峰是准的）。"""
    seek, cut = hear_from(info["path"], round(start, 4), round(dur, 4))
    args = ["-vn", *seek, "-i", info["path"], "-map", f"0:a:{stream}", "-af", cut + ",ebur128=peak=true", "-f", "null", "-"]
    code, _, err = ff.ffmpeg(args, cwd=work, timeout=900, loglevel="info")
    if code != 0:
        raise LookError(f"量响度失败：{err.strip()[-300:]}")
    tail = err[err.rfind("Summary:"):] if "Summary:" in err else ""

    def grab(label, unit):
        m = re.search(rf"{label}:\s*(-?[\d.]+|-inf)\s*{unit}", tail)
        return None if not m or m.group(1) == "-inf" else float(m.group(1))

    return {"integrated_lufs": grab("I", "LUFS"), "loudness_range_lu": grab("LRA", "LU"), "true_peak_dbtp": grab("Peak", "dBFS")}


def _runs(flags, rows, min_dur, win):
    res, a = [], None
    for i, f in enumerate(flags + [False]):
        if f and a is None:
            a = i
        if not f and a is not None:
            t0, t1 = rows[a]["t"], rows[i - 1]["t"] + win
            if t1 - t0 >= min_dur - 1e-9:
                res.append((a, i - 1, t0, t1))
            a = None
    return res


def analyse(rows, ch, win, silence_db=-50.0, silence_min=0.3, clip_db=-0.1, tp=None):
    """从窗口数据得出事实：声道活动、静音、削波。"""
    f = {}
    per = []
    for c in range(ch):
        r = [x["rms"][c] for x in rows]
        pk = [x["peak"][c] for x in rows]
        active = [v > silence_db for v in r]
        per.append({"channel": c + 1, "peak_dbfs": round(max(pk), 2) if pk else None,
                    "rms_median_dbfs": round(statistics.median(r), 2) if r else None,
                    "active_share_pct": round(100 * sum(active) / len(active), 1) if active else 0.0,
                    "silent_whole_segment": not any(active)})
    f["channels"] = per
    f["one_sided"] = None
    if ch == 2 and rows:
        # 两边都安静的窗口不参与声道比较，避免长留白稀释相同的两路声音。
        active = [x["rms"] for x in rows if max(x["rms"]) > silence_db]
        # 比平常的响度低 25 分贝以上算没声音。两个人各占一个声道轮流说，每一边都有说话的时候，不算只有一边。
        floor = max(silence_db, statistics.median(map(max, active)) - 25) if active else 0
        counts = [sum(pair[i] > floor for pair in active) for i in (0, 1)]
        quiet_side = counts.index(min(counts))
        if min(counts) < .1 * len(active):
            loud, quiet = per[1 - quiet_side], per[quiet_side]
            f["one_sided"] = {"sound_on_channel": loud["channel"], "quiet_channel": quiet["channel"],
                              "meaning": f"几乎只有第 {loud['channel']} 声道有声音，第 {quiet['channel']} 声道几乎是静的"}
    allsil = [all(v <= silence_db for v in x["rms"]) for x in rows]
    f["silence"] = {"threshold_dbfs": silence_db, "min_seconds": silence_min,
                    "intervals": [{"start": fmt_t(t0), "end": fmt_t(t1), "duration": fmt_t(t1 - t0)} for a, b, t0, t1 in _runs(allsil, rows, silence_min, win)]}
    if ch == 2:
        per_sil = {}
        for c in range(2):
            fl = [x["rms"][c] <= silence_db for x in rows]
            per_sil[f"channel_{c + 1}"] = [{"start": fmt_t(t0), "end": fmt_t(t1)} for a, b, t0, t1 in _runs(fl, rows, silence_min, win)]
        if per_sil["channel_1"] != per_sil["channel_2"]:
            f["silence"]["per_channel_differs"] = per_sil
    # 削波：峰值贴顶且同一峰值点数 >= 3；或解码后的浮点峰值超过 0 dBFS（有损编码后的削波不再是整齐的平顶，会冲过 0）
    clipf = [any((x["peak"][c] >= clip_db and x["pcount"][c] >= 3) or x["peak"][c] > 0.0 for c in range(ch)) for x in rows]
    over = [any(x["peak"][c] > 0.0 for c in range(ch)) for x in rows]
    clips = [{"start": fmt_t(t0), "end": fmt_t(t1), "peak_dbfs": round(max(max(r["peak"]) for r in rows[a:b + 1]), 2),
              "samples_at_peak": int(sum(sum(r["pcount"]) for r in rows[a:b + 1]))} for a, b, t0, t1 in _runs(clipf, rows, 0, win)]
    merged = []   # 隔不到 1 秒的几处并成一处，最多列 30 处：整首削波的流行乐原来吐出一大串，回话撑得很长
    for c in clips:
        if merged and c["start"] - merged[-1]["end"] < 1.0:
            m = merged[-1]
            m.update(end=c["end"], peak_dbfs=max(m["peak_dbfs"], c["peak_dbfs"]), samples_at_peak=m["samples_at_peak"] + c["samples_at_peak"])
        else:
            merged.append(dict(c))
    f["clipping"] = {"rule": f"窗口峰值 >= {clip_db} dBFS 且同一峰值点数 >= 3，或峰值超过 0 dBFS；隔不到 1 秒的并成一处", "intervals": merged[:30],
                     "interval_count": len(merged), "over_range_windows": int(sum(over)), "any_clipping": bool(clips)}
    if len(merged) > 30:
        f["clipping"]["more"] = f"只列了前 30 处，一共 {len(merged)} 处；整段都在削波时多半是素材本来就这样（混音做得很响），不是剪出来的。"
    f["sample_peak_dbfs"] = round(max((max(x["peak"]) for x in rows), default=FLOOR), 2)
    return f


def waveform_png(src, info, start, dur, work, name, w, h, stream=0, fmt="png", max_width=1568):
    lab = f"drawtext={ff.font_option()}text='{ff.esc_filter_text(f'{start:.2f}s')}':x=4:y=4:fontsize=16:fontcolor=white:box=1:boxcolor=black@0.6," \
          f"drawtext={ff.font_option()}text='{ff.esc_filter_text(f'{start + dur:.2f}s')}':x=w-tw-4:y=4:fontsize=16:fontcolor=white:box=1:boxcolor=black@0.6"
    out = f"{name}.{fmt}"
    seek, cut = hear_from(info["path"], round(start, 4), round(dur, 4))
    fg = f"[0:a:{stream}]{cut},aformat=channel_layouts=stereo|mono,showwavespic=s={w}x{h}:split_channels=1:colors=cyan|orange,{lab},scale='min({max_width},iw)':-2[v]"
    args = [*seek, "-i", info["path"], "-filter_complex", fg, "-map", "[v]", "-frames:v", "1", "-y", out]
    code, _, err = ff.ffmpeg(args, cwd=work, timeout=300)
    if code != 0 or not os.path.isfile(os.path.join(work, out)):
        raise LookError(f"画波形失败：{err.strip()[:300]}")
    return os.path.join(work, out)


def export_wav(src, info, start, dur, work, name, stream=0):
    out = f"{name}.wav"
    seek, cut = hear_from(info["path"], round(start, 4), round(dur, 4))
    args = ["-vn", *seek, "-i", info["path"], "-map", f"0:a:{stream}", "-af", cut, "-c:a", "pcm_s16le", "-y", out]
    code, _, err = ff.ffmpeg(args, cwd=work, timeout=300)
    if code != 0 or not os.path.isfile(os.path.join(work, out)):
        raise LookError(f"导出声音失败：{err.strip()[:300]}")
    return os.path.join(work, out)


# 声音的性格：给听不了声音的模型挑「砰」这类音效用的客观数字。都是线索，不代表好不好听。
LOW_HZ = 150
BANDS = [round(50 * (6000 / 50) ** (k / 15)) for k in range(16)]   # 50 Hz 到 6 kHz，16 个对数间隔的频点
SIMILAR_SECONDS = 10.0


def _overall(src, info, start, dur, work, stream, chain):
    """整段（混成单声道）的 (RMS dBFS, 峰值 dBFS)；量不出抛 LookError。"""
    seek, cut = hear_from(info["path"], round(start, 4), round(dur, 4))
    args = ["-vn", *seek, "-i", info["path"], "-map", f"0:a:{stream}",
            "-af", cut + ",aformat=channel_layouts=mono," + chain + "astats=measure_perchannel=none:measure_overall=RMS_level+Peak_level", "-f", "null", "-"]
    code, _, err = ff.ffmpeg(args, cwd=work, timeout=300, loglevel="info")
    tail = err[err.rfind("Overall"):] if "Overall" in err else ""
    rms, peak = (re.search(rf"{k} level dB:\s*(-?[\d.]+|-inf)", tail) for k in ("RMS", "Peak"))
    if code != 0 or not rms or not peak:
        raise LookError(f"量低频失败：{err.strip()[-300:]}")
    return _db(rms.group(1).replace("-inf", "-1000")), _db(peak.group(1).replace("-inf", "-1000"))


def _centroid(src, info, start, dur, work, stream):
    """频谱重心（Hz），按每帧的平均幅度加权；量不出是 None。"""
    stf = f"_as_{os.getpid()}.txt"
    seek, cut = hear_from(info["path"], round(start, 4), round(dur, 4))
    args = ["-vn", *seek, "-i", info["path"], "-map", f"0:a:{stream}",
            "-af", f"{cut},aformat=channel_layouts=mono,aspectralstats=win_size=2048:measure=centroid+mean,ametadata=print:file={stf}", "-f", "null", "-"]
    code, _, _ = ff.ffmpeg(args, cwd=work, timeout=300)
    path = os.path.join(work, stf)
    if code != 0 or not os.path.isfile(path):
        return None
    frames = ff.parse_metadata_print(ff.read_text(path))
    os.remove(path)
    pairs = []
    for f in frames:
        try:
            c, w = float(f.get("aspectralstats.1.centroid", "nan")), float(f.get("aspectralstats.1.mean", "nan"))
        except ValueError:
            continue
        if math.isfinite(c) and math.isfinite(w) and w > 0:
            pairs.append((c, w))
    total = sum(w for _, w in pairs)
    return round(sum(c * w for c, w in pairs) / total, 1) if total else None


def attack(rows, win):
    """起音：第一次响到离最响不到 3 dB 的 10 毫秒窗口在哪、从比它低 20 dB 到它用了多久、平均每 10 毫秒升多少 dB。
    （用「第一次到顶」而不是最响的那一格：持续的声音后面可能还有略响一点的地方，那不是起音。）"""
    env = [max(r["rms"]) for r in rows]
    if not env or max(env) <= -50.0:
        return {"peak_at": None, "rise_ms": None, "db_per_10ms": None, "meaning": "整段几乎是静的，没有起音"}
    loudest = max(env)
    top = next(i for i, v in enumerate(env) if v >= loudest - 3)
    start = top
    while start > 0 and env[start] > env[top] - 20:
        start -= 1
    rise = (top - start) * win * 1000
    if env[start] > env[top] - 20:   # 一开头就很响：起音在这段之前，或者就在第一个窗口里
        return {"peak_at": fmt_t(rows[top]["t"]), "rise_ms": 0.0, "db_per_10ms": None,
                "meaning": "从这段一开头就很响，起音在这段之前或不到 10 毫秒；要量起音请把区间往前放一点"}
    steep = (env[top] - env[start]) / max(rise / 10, 1)
    return {"peak_at": fmt_t(rows[top]["t"]), "rise_ms": round(rise, 1), "db_per_10ms": round(steep, 1),
            "meaning": "起音很陡（像敲击、爆裂）" if rise <= 20 else "起音中等" if rise <= 80 else "起音缓（像涌起、推近）"}


def _pcm(path, start, dur, stream):
    """单声道 16 kHz 的样本（最多 SIMILAR_SECONDS 秒），用来比两段声音。"""
    seek, cut = hear_from(path, round(start, 4), round(min(dur, SIMILAR_SECONDS), 4))
    cmd = [ff.find_tool("ffmpeg"), "-hide_banner", "-nostdin", "-v", "error", "-dts_delta_threshold", "1000000", *seek,
           "-i", path, "-map", f"0:a:{stream}", "-af", cut, "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    code, out, err = ff.run(cmd, timeout=120, binary=True)
    if code != 0 or len(out) < 3200:
        raise LookError(f"取声音样本失败（要至少 0.1 秒）：{err.decode('utf-8', 'replace').strip()[:300]}")
    n = len(out) // 2
    return list(struct.unpack(f"<{n}h", out[:n * 2]))


def _profile(samples):
    """BANDS 每个频点的能量（dB，Goertzel），减去平均值，只看形状不看音量。"""
    out = []
    for f in BANDS:
        k = 2 * math.cos(2 * math.pi * f / 16000)
        s1 = s2 = 0.0
        for x in samples:
            s1, s2 = x + k * s1 - s2, s1
        power = s1 * s1 + s2 * s2 - k * s1 * s2
        out.append(10 * math.log10(power / len(samples) + 1e-9))
    mean = sum(out) / len(out)
    return [v - mean for v in out]


def _envelope(samples, hop=160):
    """10 毫秒一格的 RMS 包络，从第一次超过最响 -30 dB 处开始（对齐起音）。"""
    env = [math.sqrt(sum(x * x for x in samples[i:i + hop]) / hop) for i in range(0, len(samples) - hop + 1, hop)]
    top = max(env, default=0)
    first = next((i for i, v in enumerate(env) if v >= top * 0.0316), 0)
    return env[first:]


def _pearson(a, b):
    n = min(len(a), len(b))
    if n < 3:
        return None
    a, b = a[:n], b[:n]
    ma, mb = sum(a) / n, sum(b) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va, vb = math.sqrt(sum((x - ma) ** 2 for x in a)), math.sqrt(sum((y - mb) ** 2 for y in b))
    return cov / (va * vb) if va and vb else None


def similarity(src, start, dur, ref, ref_start, ref_dur, stream=0):
    """和参考声音像不像：频谱形状（16 个频点的能量曲线）和音量包络（对齐起音）各给 0 到 1，再取平均。只比前 10 秒。"""
    mine, theirs = _pcm(src, start, dur, stream), _pcm(ref, ref_start, ref_dur, 0)
    shape = _pearson(_profile(mine), _profile(theirs))
    env = _pearson(_envelope(mine), _envelope(theirs))
    parts = [max(0.0, v) for v in (shape, env) if v is not None]
    return {"spectrum": None if shape is None else round(max(0.0, shape), 3), "envelope": None if env is None else round(max(0.0, env), 3),
            "overall": round(sum(parts) / len(parts), 3) if parts else None, "compared_seconds": round(min(dur, ref_dur, SIMILAR_SECONDS), 3),
            "meaning": "1 是形状完全一样，0 是毫无关系；只说明像不像参考，不说明好不好听"}


def character(src, info, start, dur, work, rows, win, stream=0):
    """低频占比、频谱重心、起音。"""
    full_rms, _ = _overall(src, info, start, dur, work, stream, "")
    low_rms, low_peak = _overall(src, info, start, dur, work, stream, f"lowpass=f={LOW_HZ},lowpass=f={LOW_HZ},")
    share = 0.0 if full_rms <= FLOOR else min(100.0, 100 * 10 ** ((low_rms - full_rms) / 10))
    centroid = _centroid(src, info, start, dur, work, stream)
    return {"low_below_hz": LOW_HZ, "low_energy_share_pct": round(share, 1), "low_peak_dbfs": round(low_peak, 2),
            "spectral_centroid_hz": centroid, "attack": attack(rows, win),
            "meaning": "低频占比高、重心低是闷的「砰」；重心高是脆的、亮的；起音陡是敲击感。这些只是数字线索，要实际听才算听过。"}
