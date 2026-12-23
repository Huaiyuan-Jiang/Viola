"""按时间取图和拼图，不做整片扫描；overview 从头解一遍码出整段的总览图。"""
import os
import math
import re
from . import media as ff
from .media import LookError, fmt_t, tc
DEFAULTS = dict(black_y=24.0, black_high=40.0, flat_spread=3.0, freeze_eps=0.3, cut_ydif=18.0, scan_w=256, scan_h=144)
RESERVE = 8.0   # 总时限里留给拼图和写结果的秒数：逐格取到这里就停，已取到的照样拼成图交回去；overview 的 ffmpeg 也到这里停
OVERVIEW = dict(cols=6, per_sheet=48, tile_w=320)


def _stat_facts(s, prev, nxt, t_cut):
    """一帧的确定事实：亮度、是否黑/平、和前后帧的差。"""
    if not s:
        return {}
    spread = s.get("YHIGH", 0) - s.get("YLOW", 0)
    d_prev = s.get("YDIF") if prev is not None else None
    d_next = nxt.get("YDIF") if nxt else None
    f = {"luma_mean": round(s.get("YAVG", 0), 2), "luma_min": s.get("YMIN"), "luma_max": s.get("YMAX"),
         "luma_spread_p10_p90": round(spread, 2), "saturation_mean": round(s.get("SATAVG", 0), 2),
         "is_black": s.get("YAVG", 255) <= DEFAULTS["black_y"] and s.get("YHIGH", 255) <= DEFAULTS["black_high"],
         "is_flat": spread <= DEFAULTS["flat_spread"],
         "diff_from_prev": None if d_prev is None else round(d_prev, 3),
         "diff_to_next": None if d_next is None else round(d_next, 3)}
    f["rgb_mean_hex"] = yuv_hex(s)
    big = [d for d in (d_prev, d_next) if d is not None and d >= t_cut]
    f["hard_cut_adjacent"] = bool(big)
    quiet = [d for d in (d_prev, d_next) if d is not None]
    f["still_vs_neighbors"] = bool(quiet) and all(d <= DEFAULTS["freeze_eps"] for d in quiet)
    return f


def yuv_hex(s):
    y, u, v = s.get("YAVG", 0), s.get("UAVG", 128), s.get("VAVG", 128)
    r = y + 1.402 * (v - 128)
    g = y - 0.344136 * (u - 128) - 0.714136 * (v - 128)
    b = y + 1.772 * (u - 128)
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(c))) for c in (r, g, b))


def parse_box(spec, info):
    """--box x,y,w,h（像素）或 角名[,占比]：tl tr bl br，占比默认 0.25。返回 (x,y,w,h)。"""
    if not spec:
        return None
    W, H = info["video"]["width"], info["video"]["height"]
    parts = [p.strip() for p in str(spec).split(",")]
    if parts[0] in ("tl", "tr", "bl", "br", "top", "bottom", "left", "right", "center"):
        fr = float(parts[1]) if len(parts) > 1 else 0.25
        if len(parts) > 2 or not 0 < fr <= 1:
            raise LookError("角落占比要在 0 到 1 之间，例如 br,0.2。")
        w, h = max(2, round(W * fr / 2) * 2), max(2, round(H * fr / 2) * 2)
        pos = {"tl": (0, 0), "tr": (W - w, 0), "bl": (0, H - h), "br": (W - w, H - h)}
        if parts[0] in pos:
            return (*pos[parts[0]], w, h)
        if parts[0] == "top":
            return (0, 0, W, round(H * fr / 2) * 2)
        if parts[0] == "bottom":
            hh = round(H * fr / 2) * 2
            return (0, H - hh, W, hh)
        if parts[0] == "left":
            return (0, 0, round(W * fr / 2) * 2, H)
        if parts[0] == "right":
            ww = round(W * fr / 2) * 2
            return (W - ww, 0, ww, H)
        return (round((W - w) / 4) * 2, round((H - h) / 4) * 2, w, h)
    try:
        nums = [float(p) for p in parts]
        if len(nums) != 4 or not all(math.isfinite(n) for n in nums):
            raise ValueError
        if all(0 <= n <= 1 for n in nums):   # 四个数都不超过 1：按画面比例算
            nums = [nums[0] * W, nums[1] * H, nums[2] * W, nums[3] * H]
        x, y, w, h = [int(n) for n in nums]
    except ValueError:   # 无穷大、非数在上面 isfinite 就拦了，到不了 int()
        raise LookError(f"看不懂的区域「{spec}」。写 x,y,w,h（像素，例如 1500,900,400,150；四个数都不超过 1 时按画面比例，例如 0.6,0.7,0.3,0.2）或 br、tl、tr、bl，可带占比如 br,0.2。")
    if w < 2 or h < 2 or x < 0 or y < 0 or x + w > W or y + h > H:
        raise LookError(f"区域 {x},{y},{w},{h} 超出了画面 {W}x{H}。")
    return (x, y, w - w % 2, h - h % 2)


def _font():
    return ff.font_option()


def _label_filter(label, width):
    size = max(10, int(width / 22))
    return (f"drawtext={_font()}text='{ff.esc_filter_text(label)}':x=4:y=4:fontsize={size}:fontcolor=white:box=1:boxcolor=black@0.7:boxborderw=3")


def grab(src, info, times, t, work, name, width, box=None, label=None, fmt="jpg", zoom_to=None, base=None, save_raw=False):
    """取 t 时刻屏幕上的那一帧。返回 (文件, 事实)。一次 ffmpeg，约 0.4 秒。"""
    v = info["video"]
    origin = info["start_time"]
    i = ff.frame_index_at(times, t)
    actual = times[i]
    s0 = max(i - 1, 0)
    K = i - s0
    ss = max(times[s0] - 0.0005, 0)  # times 已经是相对起点的时间，-ss 也以起点为 0
    crop = f"crop={box[2]}:{box[3]}:{box[0]}:{box[1]}," if box else ""
    out_w = zoom_to if (box and zoom_to) else width
    scale = f"scale={out_w}:-2:flags=lanczos"
    lab = _label_filter(f"{label} t {actual:.3f}" if label is not None else f"t {actual:.3f} f {i}", out_w) if label != "" else None
    img = f"[i]select='eq(n,{K})',{crop}{scale}"
    if save_raw:
        img += ',split=2[raw][mark];[mark]' + (lab or 'null') + '[img]'
    else:
        img += (f",{lab}" if lab else "") + "[img]"
    stats = f"[s]scale={DEFAULTS['scan_w']}:{DEFAULTS['scan_h']}:flags=fast_bilinear,signalstats,metadata=print:file=_st_{name}.txt[st]"
    idx = v.get("index")   # 选中的真正画面流，不让封面图混进来
    fg = f"[0:{idx if type(idx) is int else 'v'}]split=2[s][i];{img};{stats}"
    out = os.path.join(work, f"{name}.{fmt}")
    q = ["-q:v", "3"] if fmt == "jpg" else []
    args = ["-ss", f"{ss:.4f}", "-i", src, "-filter_complex", fg, "-map", "[img]", "-frames:v", "1", *q, "-y", os.path.basename(out),
            "-map", "[st]", "-frames:v", "3", "-f", "null", "-"]
    if save_raw:
        raw = 'raw' + name + '.jpg'
        args += ['-map', '[raw]', '-frames:v', '1', '-q:v', '2', raw]
    code, _, err = ff.ffmpeg(args, cwd=work, timeout=100)
    if code != 0 or not os.path.isfile(out):
        raise LookError(f"原帧未核，取帧失败（t={t}）：{err.strip()[:300]}。请检查片长后用 look frames 单取该秒。")
    stf = os.path.join(work, f"_st_{name}.txt")
    frames = ff.parse_metadata_print(ff.read_text(stf)) if os.path.isfile(stf) else []
    if os.path.isfile(stf):
        os.remove(stf)
    cur = frames[K] if K < len(frames) else None
    prev = frames[K - 1] if K >= 1 and K - 1 < len(frames) else None
    nxt = frames[K + 1] if K + 1 < len(frames) else None
    facts = {"requested_time": fmt_t(t), "actual_time": fmt_t(actual), "timecode": tc(actual), "frame_index": None if base is None else base + i,
             "frame_duration": fmt_t(times[i + 1] - times[i]) if i + 1 < len(times) else None,
             "is_first_frame": i == 0 if base == 0 else None, "is_last_frame": i == len(times) - 1 and _is_end(info, actual)}
    facts.update(_stat_facts(cur, prev if K >= 1 else None, nxt, DEFAULTS["cut_ydif"]))
    if save_raw:
        if os.path.isfile(os.path.join(work,raw)):
            facts['raw'] = raw
        else:
            facts['unchecked'] = f'第 {actual:.3f} 秒未核。没有生成无标注原帧，请用 look frames 单取这一秒。'
    return out, facts


def frame_times_near(src, info, t, span=3.0):
    """只读附近帧时间，窗口起点不早于 0 秒（片头的窗口从文件头读起）。要的时间早于这段片子的第一帧（画面比声音晚开始）时，
    改读第一帧附近，取到的就是第一帧。查询包含片头时能确定序号从 0 开始，否则返回 None。"""
    origin = info["start_time"]
    v = info.get("video") or {}
    lo = max(0.0, t - span)
    ts = [x - origin for x in ff.video_frame_times(src, lo + origin if lo > 0 else 0.0, t + origin + span, v.get("index"))]
    first = (origin if v.get("start_time") is None else v["start_time"]) - origin   # 画面流自己从第几秒开始
    if not ts and t < first:
        lo = 0.0
        ts = [x - origin for x in ff.video_frame_times(src, 0.0, first + origin + span, v.get("index"))]
    if not ts:
        raise LookError(f"时间 {t:.3f} 秒超出了视频范围（片长约 {info.get('duration')} 秒）。")
    return ts, 0 if lo == 0 or ts[0] <= 0.001 else None


def _is_end(info, actual):
    d = info.get("duration") or 0
    return d - actual < 0.5 / ((info.get("video") or {}).get("fps") or 25) * 2 + 0.02


def _each(items, one, missed, when):
    """逐个取。missed 是列表时，总时限快到就停下（留 RESERVE 秒拼图），没取的时间（when 取出）记进去；不是列表时到时限照旧报错。"""
    if missed is None:
        return [one(item) for item in items]
    deadline = ff.DEADLINE.get()
    token = ff.DEADLINE.set(deadline - RESERVE) if deadline is not None else None
    done = []
    try:
        for k, item in enumerate(items):
            try:
                done.append(one(item))
            except ff.TimeUp:
                missed.extend(when(x) for x in items[k:])
                break
    finally:
        if token is not None:
            ff.DEADLINE.reset(token)
    return done


def frames_cmd(src, info, tlist, work, width, box, fmt, jobs, zoom_to=None, with_label=False, missed=None):
    """逐个时间取单帧图。missed 是列表时到时限交回已取到的，没取到的时间记进 missed。"""
    v = info["video"]
    dur = info["duration"] or 0
    files, jobs_list = [], []
    for k, t in enumerate(tlist):
        if t > dur + 1e-3:
            raise LookError(f"时间 {t:.3f} 秒超过片长 {dur:.3f} 秒。")
        jobs_list.append((k, t))

    def one(arg):
        k, t = arg
        ts, base = frame_times_near(src, info, t)
        return grab(src, info, ts, t, work, f"frame_{k + 1:02d}_{int(t * 1000):07d}", width, box, None if with_label else "", fmt, zoom_to, base)

    return _each(jobs_list, one, missed, lambda item: item[1])



def sheet_from_tiles(tile_files, work, name, cols, fmt, max_width, tile_w, pad=4):
    """把一组等大的图拼成一张。用 image2 序列输入，一次 -frames:v 1。"""
    n = len(tile_files)
    rows = (n + cols - 1) // cols
    seq_dir = os.path.join(work, f"_seq_{name}")
    os.makedirs(seq_dir, exist_ok=True)
    for k, f in enumerate(tile_files):
        dst = os.path.join(seq_dir, f"t{k:03d}{os.path.splitext(f)[1]}")
        if os.path.exists(dst):
            os.remove(dst)
        try:
            os.link(f, dst)
        except OSError:
            import shutil
            shutil.copyfile(f, dst)
    ext = os.path.splitext(tile_files[0])[1]
    out = os.path.join(work, f"{name}.{fmt}")
    q = ["-q:v", "3"] if fmt == "jpg" else []
    vf = f"tile={cols}x{rows}:padding={pad}:color=0x202020"
    code, _, err = ff.ffmpeg(["-framerate", "1", "-i", f"_seq_{name}/t%03d{ext}", "-vf", vf, "-frames:v", "1", *q, "-y", os.path.basename(out)], cwd=work)
    for f in os.listdir(seq_dir):
        os.remove(os.path.join(seq_dir, f))
    os.rmdir(seq_dir)
    if code != 0 or not os.path.isfile(out):
        raise LookError(f"拼图失败：{err.strip()[:300]}")
    return out, rows


def tile_width_for(cols, max_width, want):
    return max(2, min(want, (max_width - 4 * (cols - 1)) // cols // 2 * 2))


def fit_height(rows, tile_w, w, h, max_height):
    """格子缩到拼成 rows 行也不高过 max_height：竖屏片子只限宽时拼出比宽高出一大截的图，有的模型读这种图一步慢好几倍。
    回 (格宽, 格高)；缩到不足 2 像素就报拼图过高。"""
    tall = lambda tw: rows * max(2, math.ceil(tw * h / w / 2) * 2) + 4 * (rows - 1)   # noqa: E731
    if tall(tile_w) > max_height:
        tile_w = int((max_height - 4 * (rows - 1)) // rows * w / h) // 2 * 2
        while tile_w > 2 and tall(tile_w) > max_height:
            tile_w -= 2
    if tile_w < 2 or tall(tile_w) > max_height:
        raise LookError(f'拼图过高：{rows} 行放不进 {max_height} 像素高。请减少格数（--n）或分段取。')
    return tile_w, max(2, math.ceil(tile_w * h / w / 2) * 2)


def contact_sheet(src, info, items, work, name, cols, tile_w, max_width, fmt, jobs, box=None, missed=None, max_height=None, ruler=False):
    """items: [(时间, 格号)]。逐格取帧并烧上标签，再拼成一张。返回 (拼图路径, 各格事实, 行数)。
    missed 是列表时，到时限就把已取到的格子拼成图交回，没取到的时间记进 missed；一格也没取到时交回 None。
    给了 max_height 时格子缩到整张不高过它；没给时高过 max_width 两倍就报错。"""
    tile_w = tile_width_for(cols, max_width, tile_w)
    rows = (len(items) + cols - 1) // cols
    w,h = box[2:] if box else (info['video']['width'],info['video']['height'])
    tile_h = math.ceil(tile_w * h / w / 2) * 2
    if max_height:
        tile_w, tile_h = fit_height(rows, tile_w, w, h, max_height)
    elif rows * tile_h + 4 * (rows - 1) > 2 * max_width:
        raise LookError('拼图过高，上限为 max_width 的两倍。请减小 --width、减少格数或增加 --cols 后重试。')

    def one(arg):
        k, (t, label) = arg
        ts, base = frame_times_near(src, info, t)
        path, facts = grab(src, info, ts, t, work, f"_tile_{name}_{k:03d}", tile_w, box, "" if ruler else label, "jpg", zoom_to=tile_w, base=base, save_raw=True)
        if ruler:
            from . import guides
            facts['composition'] = guides.inspect(path, box or (0, 0, w, h), path, f"{label} t {facts['actual_time']}")
        return path, facts

    res = _each(list(enumerate(items)), one, missed, lambda item: item[1][0])
    if not res:
        return None
    files = [r[0] for r in res]
    out, rows = sheet_from_tiles(files, work, name, cols, fmt, max_width, tile_w)
    for _, facts in res:
        facts["review"] = os.path.basename(out)
    for f in files:
        os.remove(f)
    return out, [r[1] for r in res], rows, tile_w


def _made(work):
    """overview 已写出的总览图，按第几张排好。"""
    names = [f for f in os.listdir(work) if re.fullmatch(r"overview_\d+\.jpg", f)]
    return [os.path.join(work, f) for f in sorted(names, key=lambda f: int(re.sub(r"\D", "", f)))]


KEYFRAMES_FROM = 900   # 片长超过这么多秒，总览只解关键帧（-skip_frame nokey）：两小时的 10 位 HEVC 整片解码在后台时限里解不完，只解关键帧快得多


def overview(src, info, work, every, max_width, max_height=None):
    """整段片子每 every 秒一格：一条 ffmpeg 从头解一遍码（能用显卡就用显卡解，不行退回普通解码），fps 取格、缩小、印秒数、拼成 6 列，
    每张最多 48 格，多的出第二张。只解码，不编码视频。印字失败（常见于字体）就不印，回话里按格子顺序说秒数。
    返回 dict(files, times, per_sheet, labelled, decoder, cut_short)；cut_short 是总时限到了、只交回已拼好的几张。"""
    v = info["video"]
    w, h = v.get("width"), v.get("height")
    dur = info.get("duration") or 0
    if not w or not h or dur <= 0:
        raise LookError("读不到画面尺寸或片长，没法出总览图。请先用 look probe 看看这个文件。")
    count = max(1, math.ceil(dur / every))   # 只算片长以内的格子：60 秒每 15 秒是 0、15、30、45 四格，ffmpeg 不出第 60 秒那格
    per = math.ceil(count / math.ceil(count / OVERVIEW["per_sheet"]))   # 几张图平分格子，最后一张不至于只有一两格
    cols = min(OVERVIEW["cols"], per)
    rows = math.ceil(per / cols)
    tile_w = tile_width_for(cols, max_width, OVERVIEW["tile_w"])
    tile_h = max(2, math.ceil(tile_w * h / w / 2) * 2)
    if max_height:   # 竖拍的片子：一张少放几行（格子最多缩到四分之三），多出几张，每张不高过 max_height
        fit = max(1, (max_height + 4) // (max(2, tile_h * 3 // 4) + 4))
        if fit < rows:
            per = math.ceil(count / math.ceil(count / (cols * fit)))
            cols = min(OVERVIEW["cols"], per)
            rows = math.ceil(per / cols)
        tile_w, tile_h = fit_height(rows, tile_w, w, h, max_height)
    while tile_w > 2 and rows * tile_h + 4 * (rows - 1) > 2 * max_width:   # 竖拍的片子格子缩小，整张不高过 max_width 的两倍
        tile_w = max(2, tile_w * 3 // 4 // 2 * 2)
        tile_h = max(2, math.ceil(tile_w * h / w / 2) * 2)
    idx = v.get("index")
    pick = f"0:{idx}" if type(idx) is int else "0:v:0"
    step = f"fps=1/{every}:start_time=0:round=up"   # round=up：第 k 格就是第 k×every 秒那一帧（默认的取法会晚半格）
    font = _font()
    size = max(10, tile_w // 16)
    lay = f"showinfo,tile={cols}x{rows}:padding=4:color=0x202020"
    keys = ["-skip_frame", "nokey"] if dur > KEYFRAMES_FROM else []   # 只解关键帧：每格是那一秒前最近的关键帧
    ways = [] if v.get("rotation") else [("cuda", [*keys, "-hwaccel", "cuda", "-hwaccel_output_format", "cuda"],
                                          f"{step},scale_cuda={tile_w}:{tile_h}:format=nv12,hwdownload,format=nv12")]
    ways += [("cuda", [*keys, "-hwaccel", "cuda"], f"{step},scale={tile_w}:{tile_h}"), ("cpu", keys, f"{step},scale={tile_w}:{tile_h}")]
    if v.get("codec") == "av1":   # 只用处理器解，缘由见 main.py 的 cut_times
        ways = ways[-1:]
    last = ""
    for decoder, head, chain in ways:
        for labelled in ((True, False) if font else (False,)):
            for old in _made(work):
                os.remove(old)
            mark = (f"drawtext={font}text='%{{eif\\:n*{every}\\:d}}':x=4:y=4:fontsize={size}:fontcolor=white:box=1:boxcolor=black@0.7:boxborderw=3,"
                    if labelled else "")
            args = ["-nostats", *head, "-i", src, "-map", pick, "-vf", f"{chain},{mark}{lay}", "-q:v", "3", "-y", "overview_%d.jpg"]
            deadline = ff.DEADLINE.get()
            token = ff.DEADLINE.set(deadline - RESERVE) if deadline is not None else None   # ffmpeg 到这里就停，留几秒给读图的宽高和写结果
            try:
                code, _, err = ff.ffmpeg(args, cwd=work, timeout=3600, loglevel="info")
            except ff.TimeUp:
                files = _made(work)
                if not files:
                    raise
                return dict(files=files, times=[k * every for k in range(len(files) * cols * rows)], per_sheet=cols * rows,
                            labelled=labelled, decoder=decoder, cut_short=True, keyframes=bool(keys))
            finally:
                if token is not None:
                    ff.DEADLINE.reset(token)
            files = _made(work)
            if code == 0 and files:
                got = [float(x) for x in re.findall(r"Parsed_showinfo[^\]]*\]\s*n:[\s]*\d+\s+pts:\s*\S+\s+pts_time:([-\d.eE+]+)", err)]
                return dict(files=files, times=got or [k * every for k in range(count)], per_sheet=cols * rows,
                            labelled=labelled, decoder=decoder, cut_short=False, keyframes=bool(keys))
            last = err
    raise LookError(f"出总览图失败：{last.strip()[-300:]}")
