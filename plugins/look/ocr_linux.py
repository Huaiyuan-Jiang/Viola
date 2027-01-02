"""Linux 离线文字识别引擎（PP-OCRv5 ONNX）：复用与 scene / skypath 相同的三件套模型。

命令行约定（与 ocr.ps1 / find.ps1 保持一致的输出 JSON 与退出码）：
  批量目录（look ocr）：python -B ocr_linux.py --dir <目录> --out <输出.json> [--lang ...]
  单图定位（gfx find）：python -B ocr_linux.py --img <图片> --out <输出.json> [--lang ...]
  手动下载模型：        python -B ocr_linux.py --download [--model-dir <目录>]

退出码：
  0  识别成功
  3  缺少模型文件（可通过 --download 或 CREATOR_OCR_MODEL_DIR 提供）
  4  运行环境不支持（缺少 onnxruntime / cv2 / numpy 等）
"""
import argparse
import hashlib
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

MODELS = (
    (
        'det',
        'ch_PP-OCRv5_det_mobile.onnx',
        'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx',
        '4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae',
    ),
    (
        'cls',
        'ch_ppocr_mobile_v2.0_cls_mobile.onnx',
        'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx',
        'e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c',
    ),
    (
        'rec',
        'ch_PP-OCRv5_rec_mobile.onnx',
        'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/ch_PP-OCRv5_rec_mobile.onnx',
        '5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5',
    ),
)
MAX_MODEL_BYTES = 64 * 1024 * 1024
USER_DIR_NAME = '小薇'
ASCII_WORD = re.compile(r"[A-Za-z0-9']+|[A-Za-z0-9]")


def _data_base(env=None):
    env = os.environ if env is None else env
    xdg = env.get('XDG_DATA_HOME')
    if xdg and os.path.isabs(xdg):
        return Path(xdg)
    home = env.get('HOME')
    if home and os.path.isabs(home):
        return Path(home) / '.local' / 'share'
    return Path.home() / '.local' / 'share'


def _is_valid_file(path):
    try:
        st = os.lstat(path)
        return os.path.isfile(path) and st.st_size > 0
    except OSError:
        return False


def _models_in(directory):
    d = Path(directory)
    return {key: d / fname for key, fname, _, _ in MODELS}


def _all_present(paths):
    return all(_is_valid_file(p) for p in paths.values())


def candidate_dirs(model_dir=None, env=None):
    """按优先级返回 OCR 模型搜索目录：
    1. 显式参数 / 环境变量（CREATOR_OCR_MODEL_DIR / VIOLA_OCR_MODEL_DIR / SCENE_OCR_MODEL_DIR）
    2. ~/.local/share/小薇/programs/ocr（或 CREATOR_PROGRAMS_DIR/ocr）
    3. ~/.local/share/scene/models/ocr
    4. ~/.local/share/skypath/models/ocr
    """
    env = os.environ if env is None else env
    dirs = []
    if model_dir:
        dirs.append(Path(os.path.expanduser(str(model_dir))))
    for var in ('CREATOR_OCR_MODEL_DIR', 'VIOLA_OCR_MODEL_DIR', 'SCENE_OCR_MODEL_DIR'):
        val = (env.get(var) or '').strip()
        if val:
            dirs.append(Path(os.path.expanduser(val)))
    base = _data_base(env)
    prog = (env.get('CREATOR_PROGRAMS_DIR') or '').strip()
    if prog and os.path.isabs(prog):
        dirs.append(Path(prog) / 'ocr')
    dirs.append(base / USER_DIR_NAME / 'programs' / 'ocr')
    dirs.append(base / 'scene' / 'models' / 'ocr')
    dirs.append(base / 'skypath' / 'models' / 'ocr')
    seen, out = set(), []
    for d in dirs:
        key = str(d)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def resolve_models(model_dir=None, env=None):
    """返回 (paths_dict, ready, target_dir)。找到完整模型时 ready=True；否则返回默认下载目标目录。"""
    env = os.environ if env is None else env
    candidates = candidate_dirs(model_dir=model_dir, env=env)
    for d in candidates:
        paths = _models_in(d)
        if _all_present(paths):
            return paths, True, d
    # 默认下载目标：显式指定目录，或 ~/.local/share/小薇/programs/ocr（或 CREATOR_PROGRAMS_DIR/ocr）
    if model_dir:
        target = Path(os.path.expanduser(str(model_dir)))
    elif (env.get('CREATOR_OCR_MODEL_DIR') or '').strip():
        target = Path(os.path.expanduser(env['CREATOR_OCR_MODEL_DIR'].strip()))
    elif (env.get('CREATOR_PROGRAMS_DIR') or '').strip() and os.path.isabs(env['CREATOR_PROGRAMS_DIR'].strip()):
        target = Path(env['CREATOR_PROGRAMS_DIR'].strip()) / 'ocr'
    else:
        target = _data_base(env) / USER_DIR_NAME / 'programs' / 'ocr'
    return _models_in(target), False, target


def download_models(target_dir=None, env=None):
    """按 scene 的 ModelScope 地址与 SHA256 原子下载缺失的 PP-OCRv5 模型。"""
    paths, ready, target = resolve_models(model_dir=target_dir, env=env)
    if ready:
        return paths
    target.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(target, 0o700)
    except OSError:
        pass
    for key, fname, url, expected_sha in MODELS:
        dest = paths[key]
        if _is_valid_file(dest):
            continue
        tmp = target / f'.{fname}.tmp.{os.getpid()}'
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Viola-OCR/1.0'})
            h = hashlib.sha256()
            total = 0
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0), 0o600)
            with os.fdopen(fd, 'wb') as out, urllib.request.urlopen(req, timeout=60) as resp:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_MODEL_BYTES:
                        raise RuntimeError(f'{fname} 超过最大允许大小')
                    h.update(chunk)
                    out.write(chunk)
            actual = h.hexdigest()
            if actual.lower() != expected_sha.lower():
                raise RuntimeError(f'{fname} SHA256 不匹配：期望 {expected_sha}，实际 {actual}')
            os.replace(tmp, dest)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    return paths


def _import_runtime():
    try:
        import cv2
        import numpy as np
        import onnxruntime as ort
        return cv2, np, ort
    except ImportError as exc:
        raise RuntimeError(f'缺少 OCR 运行库（需要 onnxruntime、opencv-python、numpy）：{exc}') from exc


def _order_points_clockwise(pts, np):
    """按顺时针排列四边形顶点：[tl, tr, br, bl]。"""
    pts = np.asarray(pts, dtype=np.float32)
    x_sorted = pts[np.argsort(pts[:, 0]), :]
    left = x_sorted[:2, :]
    right = x_sorted[2:, :]
    left = left[np.argsort(left[:, 1]), :]
    tl, bl = left[0], left[1]
    right = right[np.argsort(right[:, 1]), :]
    tr, br = right[0], right[1]
    return np.array([tl, tr, br, bl], dtype=np.float32)


def _unclip_box(box, unclip_ratio, cv2, np):
    """对检测得到的旋转矩形做解析外扩（与 DBNet Vatti 偏移等价，无需 pyclipper）。"""
    rect = cv2.minAreaRect(box.astype(np.float32))
    (cx, cy), (rw, rh), angle = rect
    if rw <= 0 or rh <= 0:
        return None
    area = rw * rh
    perimeter = 2.0 * (rw + rh)
    if perimeter <= 0:
        return None
    dist = area * unclip_ratio / perimeter
    expanded = ((cx, cy), (rw + 2.0 * dist, rh + 2.0 * dist), angle)
    pts = cv2.boxPoints(expanded)
    return _order_points_clockwise(pts, np)


def _box_score_fast(bitmap, box, cv2, np):
    h, w = bitmap.shape[:2]
    xs = box[:, 0]
    ys = box[:, 1]
    xmin = max(0, min(int(math.floor(xs.min())), w - 1))
    xmax = max(0, min(int(math.ceil(xs.max())), w - 1))
    ymin = max(0, min(int(math.floor(ys.min())), h - 1))
    ymax = max(0, min(int(math.ceil(ys.max())), h - 1))
    mask = np.zeros((ymax - ymin + 1, xmax - xmin + 1), dtype=np.uint8)
    shifted = box.copy()
    shifted[:, 0] -= xmin
    shifted[:, 1] -= ymin
    cv2.fillPoly(mask, [shifted.astype(np.int32)], 1)
    return float(cv2.mean(bitmap[ymin:ymax + 1, xmin:xmax + 1], mask)[0])


def _get_rotate_crop_image(img, points, cv2, np):
    pts = np.asarray(points, dtype=np.float32)
    w = int(max(np.linalg.norm(pts[0] - pts[1]), np.linalg.norm(pts[2] - pts[3])))
    h = int(max(np.linalg.norm(pts[0] - pts[3]), np.linalg.norm(pts[1] - pts[2])))
    w = max(w, 1)
    h = max(h, 1)
    dst = np.array([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32)
    m = cv2.getPerspectiveTransform(pts, dst)
    crop = cv2.warpPerspective(img, m, (w, h), borderMode=cv2.BORDER_REPLICATE, flags=cv2.INTER_CUBIC)
    if h >= w * 1.5:
        crop = np.rot90(crop)
        return crop, True
    return crop, False


def _softmax(x, np):
    x = x - np.max(x, axis=-1, keepdims=True)
    e = np.exp(x)
    return e / np.sum(e, axis=-1, keepdims=True)


def _group_words(char_entries, box_xyxy, rotated_vertical):
    """把逐字识别结果与时间步跨度映射成像素坐标词表，并拼出整行文字。

    char_entries: [(ch, prob, frac_start, frac_end)]
    box_xyxy: (x0, y0, x1, y1) 原图像素坐标
    约定与 Windows.Media.Ocr 一致：
    - 中日韩单字各自成词，方便 gfx find 精确定位任意子串；
    - 连续 ASCII 字母/数字/撇号合并成一个词；
    - line['text'] 与 words 顺序严格一致，供 find.py indexed_line 按词截取。
    """
    x0, y0, x1, y1 = box_xyxy
    bw = max(1.0, x1 - x0)
    bh = max(1.0, y1 - y0)

    def span_box(f0, f1):
        f0 = max(0.0, min(1.0, f0))
        f1 = max(f0 + 1e-4, min(1.0, f1))
        if rotated_vertical:
            # 竖排文本按垂直方向映射
            wy0 = y0 + f0 * bh
            wy1 = y0 + f1 * bh
            return dict(x=round(x0, 2), y=round(wy0, 2), w=round(bw, 2), h=round(max(1.0, wy1 - wy0), 2))
        wx0 = x0 + f0 * bw
        wx1 = x0 + f1 * bw
        return dict(x=round(wx0, 2), y=round(y0, 2), w=round(max(1.0, wx1 - wx0), 2), h=round(bh, 2))

    # 拼出原始整行文本，同时构造按词聚合的列表
    words = []
    text_parts = []
    i, n = 0, len(char_entries)
    while i < n:
        ch, prob, f0, f1 = char_entries[i]
        if ch.isspace():
            if text_parts and text_parts[-1] != ' ':
                text_parts.append(' ')
            i += 1
            continue
        # 连续 ASCII 字母数字（如 OpenAI、2026、don't）合并为一个词
        if ch.isascii() and (ch.isalnum() or ch == "'"):
            j = i + 1
            probs = [prob]
            buf = [ch]
            end_f = f1
            while j < n:
                ch2, p2, _, f2 = char_entries[j]
                if ch2.isascii() and (ch2.isalnum() or ch2 in "'._-"):
                    # 点/连字符仅在两侧都是字母或数字时并入同一词
                    if ch2 in '._-':
                        if j + 1 < n and char_entries[j + 1][0].isascii() and char_entries[j + 1][0].isalnum():
                            buf.append(ch2)
                            probs.append(p2)
                            end_f = f2
                            j += 1
                            continue
                        break
                    buf.append(ch2)
                    probs.append(p2)
                    end_f = f2
                    j += 1
                else:
                    break
            word_text = ''.join(buf)
            text_parts.append(word_text)
            box = span_box(f0, end_f)
            words.append(dict(text=word_text, confidence=round(sum(probs) / len(probs), 4), **box))
            i = j
            continue
        # CJK 单字或标点
        text_parts.append(ch)
        box = span_box(f0, f1)
        words.append(dict(text=ch, confidence=round(prob, 4), **box))
        i += 1

    line_text = ''.join(text_parts).strip()
    return line_text, words


def _sort_reading_order(lines):
    """按阅读顺序排序：先按纵坐标分行，再按横坐标从左到右。"""
    if not lines:
        return lines
    enriched = []
    for ln in lines:
        b = ln['_box']
        x0, y0, x1, y1 = b
        cy = (y0 + y1) / 2.0
        h = max(1.0, y1 - y0)
        enriched.append((y0, cy, x0, h, ln))
    enriched.sort(key=lambda item: (item[1], item[2]))
    rows = []
    for item in enriched:
        _, cy, _, h, _ = item
        placed = False
        for row in rows:
            ref_cy = sum(r[1] for r in row) / len(row)
            ref_h = sum(r[3] for r in row) / len(row)
            if abs(cy - ref_cy) <= 0.5 * max(h, ref_h):
                row.append(item)
                placed = True
                break
        if not placed:
            rows.append([item])
    rows.sort(key=lambda r: sum(x[1] for x in r) / len(r))
    out = []
    for row in rows:
        row.sort(key=lambda x: x[2])
        for x in row:
            ln = dict(x[4])
            ln.pop('_box', None)
            out.append(ln)
    return out


class OcrEngine:
    """PP-OCRv5 ONNX 推理封装（det + cls + rec）。"""

    def __init__(self, paths, threads=None):
        cv2, np, ort = _import_runtime()
        self.cv2, self.np, self.ort = cv2, np, ort
        self.paths = paths
        if threads is None:
            threads = max(1, min(4, os.cpu_count() or 2))
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        providers = ['CPUExecutionProvider']
        self.det = ort.InferenceSession(str(paths['det']), sess_options=opts, providers=providers)
        self.cls = ort.InferenceSession(str(paths['cls']), sess_options=opts, providers=providers)
        self.rec = ort.InferenceSession(str(paths['rec']), sess_options=opts, providers=providers)
        self.det_in = self.det.get_inputs()[0].name
        self.cls_in = self.cls.get_inputs()[0].name
        self.rec_in = self.rec.get_inputs()[0].name
        meta = self.rec.get_modelmeta().custom_metadata_map or {}
        raw_chars = meta.get('character')
        if not raw_chars:
            raise RuntimeError('识别模型缺少内嵌字符表（metadata.character）')
        chars = raw_chars.splitlines()
        out_dim = self.rec.get_outputs()[0].shape[-1]
        self.vocab = [''] + chars
        if isinstance(out_dim, int) and len(self.vocab) < out_dim:
            self.vocab.extend([' '] * (out_dim - len(self.vocab)))

    def _load_bgr(self, img_path):
        cv2, np = self.cv2, self.np
        raw = cv2.imread(str(img_path), cv2.IMREAD_UNCHANGED)
        if raw is None:
            raise RuntimeError(f'无法读取图片：{img_path}')
        if raw.ndim == 2:
            return cv2.cvtColor(raw, cv2.COLOR_GRAY2BGR)
        if raw.shape[2] == 4:
            alpha = raw[:, :, 3:4].astype(np.float32) / 255.0
            bgr = raw[:, :, :3].astype(np.float32)
            comp = bgr * alpha + 255.0 * (1.0 - alpha)
            return np.clip(comp + 0.5, 0, 255).astype(np.uint8)
        return raw[:, :, :3]

    def _detect(self, bgr, padding=32, max_side_len=1920, thresh=0.3, box_thresh=0.5, unclip_ratio=1.6):
        cv2, np = self.cv2, self.np
        orig_h, orig_w = bgr.shape[:2]
        if padding > 0:
            padded = cv2.copyMakeBorder(bgr, padding, padding, padding, padding, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        else:
            padded = bgr
        ph, pw = padded.shape[:2]
        ratio = 1.0
        if max(ph, pw) > max_side_len:
            ratio = max_side_len / float(max(ph, pw))
        rh = max(32, int(round(ph * ratio / 32.0)) * 32)
        rw = max(32, int(round(pw * ratio / 32.0)) * 32)
        resized = cv2.resize(padded, (rw, rh), interpolation=cv2.INTER_LINEAR)
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
        std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
        inp = ((rgb - mean) / std).transpose(2, 0, 1)[None, :, :, :]
        pred = self.det.run(None, {self.det_in: inp})[0][0, 0]
        bitmap = (pred > thresh).astype(np.uint8)
        contours, _ = cv2.findContours(bitmap * 255, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        boxes = []
        sx = pw / float(rw)
        sy = ph / float(rh)
        for contour in contours[:1000]:
            rect = cv2.minAreaRect(contour)
            if min(rect[1]) < 3:
                continue
            pts = _order_points_clockwise(cv2.boxPoints(rect), np)
            if _box_score_fast(pred, pts, cv2, np) < box_thresh:
                continue
            unclipped = _unclip_box(pts, unclip_ratio, cv2, np)
            if unclipped is None:
                continue
            unclipped[:, 0] = np.clip(unclipped[:, 0] * sx - padding, 0, orig_w)
            unclipped[:, 1] = np.clip(unclipped[:, 1] * sy - padding, 0, orig_h)
            w_box = max(np.linalg.norm(unclipped[0] - unclipped[1]), np.linalg.norm(unclipped[2] - unclipped[3]))
            h_box = max(np.linalg.norm(unclipped[0] - unclipped[3]), np.linalg.norm(unclipped[1] - unclipped[2]))
            if w_box < 3 or h_box < 3:
                continue
            boxes.append(unclipped)
        return boxes

    def _classify_orientation(self, crops, thresh=0.9):
        cv2, np = self.cv2, self.np
        if not crops:
            return crops
        img_h, img_w = 48, 192
        batch = []
        for crop in crops:
            h, w = crop.shape[:2]
            rw = min(img_w, max(1, int(math.ceil(img_h * (w / float(h))))))
            resized = cv2.resize(crop, (rw, img_h), interpolation=cv2.INTER_LINEAR)
            norm = (resized.astype(np.float32) / 255.0 - 0.5) / 0.5
            padded = np.zeros((3, img_h, img_w), dtype=np.float32)
            padded[:, :, :rw] = norm.transpose(2, 0, 1)
            batch.append(padded)
        out = self.cls.run(None, {self.cls_in: np.stack(batch, axis=0)})[0]
        fixed = []
        for crop, scores in zip(crops, out):
            if int(np.argmax(scores)) == 1 and float(scores[1]) >= thresh:
                fixed.append(cv2.rotate(crop, cv2.ROTATE_180))
            else:
                fixed.append(crop)
        return fixed

    def _recognize_batch(self, crops, batch_size=6):
        cv2, np = self.cv2, self.np
        if not crops:
            return []
        img_h = 48
        indexed = sorted(enumerate(crops), key=lambda kv: kv[1].shape[1] / float(max(1, kv[1].shape[0])))
        results = [None] * len(crops)
        for start in range(0, len(indexed), batch_size):
            chunk = indexed[start:start + batch_size]
            resized_list = []
            max_w = 0
            for _, crop in chunk:
                h, w = crop.shape[:2]
                rw = max(8, min(2048, int(math.ceil(img_h * (w / float(max(1, h)))))))
                resized_list.append((cv2.resize(crop, (rw, img_h), interpolation=cv2.INTER_LINEAR), rw))
                max_w = max(max_w, rw)
            batch = np.zeros((len(chunk), 3, img_h, max_w), dtype=np.float32)
            for bi, (rimg, rw) in enumerate(resized_list):
                norm = (rimg.astype(np.float32) / 255.0 - 0.5) / 0.5
                batch[bi, :, :, :rw] = norm.transpose(2, 0, 1)
            preds = self.rec.run(None, {self.rec_in: batch})[0]
            for bi, (orig_idx, _) in enumerate(chunk):
                seq = preds[bi]  # shape (T, V)
                rw = resized_list[bi][1]
                # 有效时间步按该样本实际宽度占 batch 最大宽度的比例估算
                valid_t = max(1, int(round(seq.shape[0] * (rw / float(max_w)))))
                seq = seq[:valid_t]
                # 判断是否为未归一化的 logits
                row_sum = float(np.sum(seq[0]))
                if float(np.min(seq)) < -1e-4 or abs(row_sum - 1.0) > 0.05:
                    probs_mat = _softmax(seq, np)
                else:
                    probs_mat = seq
                idxs = np.argmax(probs_mat, axis=-1)
                max_probs = probs_mat[np.arange(valid_t), idxs]
                char_entries = []
                t = 0
                while t < valid_t:
                    cid = int(idxs[t])
                    t_end = t + 1
                    while t_end < valid_t and int(idxs[t_end]) == cid:
                        t_end += 1
                    if cid != 0 and cid < len(self.vocab):
                        ch = self.vocab[cid]
                        if ch:
                            prob = float(np.max(max_probs[t:t_end]))
                            char_entries.append((ch, prob, t / float(valid_t), t_end / float(valid_t)))
                    t = t_end
                # CTC 峰值只占 1~2 帧：按相邻字符中心距把每个字符扩展为真实字宽，同时保留真实大空隙（如表格列距）
                if char_entries:
                    centers = [(f0 + f1) * 0.5 for _, _, f0, f1 in char_entries]
                    diffs = [centers[k + 1] - centers[k] for k in range(len(centers) - 1) if centers[k + 1] > centers[k]]
                    if diffs:
                        diffs_sorted = sorted(diffs)
                        med_step = diffs_sorted[len(diffs_sorted) // 2]
                    else:
                        med_step = 1.0 / max(1, len(char_entries))
                    hw = max(med_step * 0.5, 0.01)
                    expanded = []
                    for k, (ch, prob, f0, f1) in enumerate(char_entries):
                        c = centers[k]
                        lo = max(0.0, c - hw) if k == 0 else max(c - hw * 1.4, (centers[k - 1] + c) * 0.5)
                        hi = min(1.0, c + hw) if k + 1 == len(char_entries) else min(c + hw * 1.4, (c + centers[k + 1]) * 0.5)
                        expanded.append((ch, prob, min(lo, f0), max(hi, f1)))
                    char_entries = expanded
                results[orig_idx] = char_entries
        return results

    def recognize_image(self, img_path, use_cls=True, min_score=0.3):
        """识别单张图片，返回 {width, height, lines: [{text, confidence, left, right, words: [...]}]}。"""
        bgr = self._load_bgr(img_path)
        h, w = bgr.shape[:2]
        boxes = self._detect(bgr)
        if not boxes:
            return dict(width=int(w), height=int(h), lines=[])
        crops, rotated_flags = [], []
        for pts in boxes:
            crop, is_rot = _get_rotate_crop_image(bgr, pts, self.cv2, self.np)
            crops.append(crop)
            rotated_flags.append(is_rot)
        if use_cls:
            crops = self._classify_orientation(crops)
        decoded = self._recognize_batch(crops)
        lines = []
        for pts, is_rot, char_entries in zip(boxes, rotated_flags, decoded):
            if not char_entries:
                continue
            avg_score = sum(c[1] for c in char_entries) / len(char_entries)
            if avg_score < min_score:
                continue
            x0 = float(pts[:, 0].min())
            y0 = float(pts[:, 1].min())
            x1 = float(pts[:, 0].max())
            y1 = float(pts[:, 1].max())
            line_text, words = _group_words(char_entries, (x0, y0, x1, y1), is_rot)
            if not line_text or not words:
                continue
            lines.append(dict(
                text=line_text,
                confidence=round(avg_score, 4),
                left=round(min(wd['x'] for wd in words), 2),
                right=round(max(wd['x'] + wd['w'] for wd in words), 2),
                words=words,
                _box=(x0, y0, x1, y1),
            ))
        lines = _sort_reading_order(lines)
        return dict(width=int(w), height=int(h), lines=lines)


def _save_json(out_path, obj):
    Path(out_path).write_text(json.dumps(obj, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


def main(argv=None):
    ap = argparse.ArgumentParser(prog='ocr_linux')
    ap.add_argument('--dir', dest='folder', help='批量识别目录内的 *.png（look ocr 格式）')
    ap.add_argument('--img', dest='image', help='识别单张图片（gfx find 格式）')
    ap.add_argument('--out', dest='out', help='输出 JSON 文件路径')
    ap.add_argument('--lang', default='', help='兼容参数（PP-OCRv5 原生支持中英数字）')
    ap.add_argument('--model-dir', dest='model_dir', default=None, help='指定 OCR 模型目录')
    ap.add_argument('--download', action='store_true', help='若本地缺少模型则从 ModelScope 下载并校验 SHA256')
    a = ap.parse_args(argv)

    def fail(code, obj):
        if a.out:
            try:
                _save_json(a.out, obj)
            except OSError:
                pass
        else:
            sys.stderr.write(json.dumps(obj, ensure_ascii=False) + '\n')
        return code

    if a.download:
        try:
            paths = download_models(target_dir=a.model_dir)
            print(json.dumps({'ok': True, 'dir': str(paths['det'].parent)}, ensure_ascii=False))
            return 0
        except Exception as exc:
            return fail(3, {'error': 'download_failed', 'detail': str(exc)})

    if not a.out or (bool(a.folder) == bool(a.image)):
        sys.stderr.write('用法：ocr_linux.py (--dir 目录 | --img 图片) --out 输出.json\n')
        return 2

    try:
        _import_runtime()
    except RuntimeError as exc:
        return fail(4, {'error': 'unsupported', 'detail': str(exc)})

    paths, ready, target = resolve_models(model_dir=a.model_dir)
    if not ready:
        if os.environ.get('CREATOR_OCR_AUTO_DOWNLOAD') in ('1', 'true', 'yes'):
            try:
                paths = download_models(target_dir=target)
                ready = True
            except Exception as exc:
                return fail(3, {'error': 'models_missing', 'detail': f'自动下载 OCR 模型失败：{exc}', 'target': str(target)})
        if not ready:
            return fail(3, {
                'error': 'models_missing',
                'detail': f'缺少离线 OCR 模型（PP-OCRv5 ONNX），请运行 python -B {Path(__file__).name} --download 安装到 {target}',
                'target': str(target),
            })

    try:
        engine = OcrEngine(paths)
    except Exception as exc:
        return fail(4, {'error': 'unsupported', 'detail': f'OCR 模型加载失败：{exc}'})

    try:
        if a.image:
            res = engine.recognize_image(a.image)
            lines = [
                dict(text=ln['text'], confidence=ln['confidence'], words=ln['words'])
                for ln in res['lines']
            ]
            _save_json(a.out, dict(lang='PP-OCRv5', width=res['width'], height=res['height'], lines=lines))
            return 0

        folder = Path(a.folder)
        rows = []
        for png in sorted(folder.glob('*.png'), key=lambda p: p.name):
            res = engine.recognize_image(png)
            lines = [dict(text=ln['text'], left=ln['left'], right=ln['right']) for ln in res['lines']]
            rows.append(dict(name=png.name, width=res['width'], lines=lines))
        _save_json(a.out, dict(lang='PP-OCRv5', rows=rows))
        return 0
    except Exception as exc:
        return fail(4, {'error': 'inference_failed', 'detail': str(exc)})


if __name__ == '__main__':
    sys.exit(main())
