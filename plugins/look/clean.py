"""挑段后复查候选的角标、字幕、横幅和字卡。抽帧只表示采样位置。"""

import math
import os
import uuid
from collections import Counter

from . import media, traced

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = np = None


def sample(film, second, w, h):
    cmd = [
        media.find_tool('ffmpeg'),
        '-hide_banner',
        '-nostdin',
        '-v',
        'error',
        '-dts_delta_threshold',
        '1000000',
        '-ss',
        f'{second:.4f}',
        '-i',
        str(film),
        '-frames:v',
        '1',
        '-vf',
        f'scale={w}:{h}',
        '-an',
        '-pix_fmt',
        'bgr24',
        '-f',
        'rawvideo',
        '-',
    ]
    code, raw, _ = media.run(cmd, timeout=30, binary=True)
    if code or len(raw) != w * h * 3:
        raise media.LookError(f'未核，第 {second:g} 秒取图失败。请用 look frames 核对。')
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3)


def lettering(gray):
    """成排且有多次明暗交替的短笔画。只作疑似文字提示，不声称读出内容。"""
    h, w = gray.shape
    gradient = cv2.Sobel(gray, cv2.CV_16S, 1, 0)
    strokes = (np.abs(gradient) > 190).astype('uint8')
    joined = cv2.morphologyEx(strokes, cv2.MORPH_CLOSE, np.ones((3, max(5, w // 52)), np.uint8))
    rows = []
    for x, y, a, b, area in cv2.connectedComponentsWithStats(joined)[2][1:]:
        if a < 0.12 * w or b < 5 or b > 0.22 * h or a < 2 * b or area < 0.45 * a * b:
            continue
        patch = gray[y : y + b, x : x + a]
        ink = strokes[y : y + b, x : x + a]
        if (
            np.percentile(patch, 95) - np.percentile(patch, 5) > 90
            and np.count_nonzero(ink.sum(axis=1) > 0.15 * a) >= 0.45 * b
        ):
            rows.append(tuple(map(int, (x, y, x + a, y + b))))
    # 大字的字符间距可能大于笔画连接核。用同高、同基线的轮廓再找一遍。
    for polarity in (cv2.THRESH_BINARY, cv2.THRESH_BINARY_INV):
        mask = cv2.threshold(gray, 0, 255, polarity | cv2.THRESH_OTSU)[1]
        letters = [
            (int(x), int(y), int(a), int(b))
            for x, y, a, b, area in cv2.connectedComponentsWithStats(mask)[2][1:]
            if 0.06 * h < b < 0.35 * h and 0.12 * b < a < 1.7 * b and 0.08 * a * b < area < 0.9 * a * b
        ]
        for x, y, a, b in letters[:60]:
            aligned = [
                (u, v, c, d) for u, v, c, d in letters if abs(v - y) < 0.18 * b and abs(d - b) < 0.23 * b
            ]
            if len(aligned) >= 4:
                rows.append((min(z[0] for z in aligned), y, max(z[0] + z[2] for z in aligned), y + b))
                break
    return rows


def analyze(images):
    """返回疑点与需避开的底边比例。重复的角上笔画和运动中的单帧字块分开核。"""
    gray = np.stack([cv2.cvtColor(im, cv2.COLOR_BGR2GRAY) for im in images])
    n, h, w = gray.shape
    flags = set()
    crop = 0
    if n < 3 or min(h, w) < 96 or np.max(gray.std(axis=0)) < 5:
        return ['未核，画面太小或变化不足，不能判角标'], 0
    if any(g.mean() < 6 or g.std() < 3 for g in gray):
        flags.add('黑场或纯色帧')
    edges = np.stack([cv2.Canny(g, 75, 165) > 0 for g in gray])
    fixed = (edges.sum(axis=0) >= max(2, math.ceil(0.75 * n))) & (gray.std(axis=0) < 15)
    cw, ch = w // 4, h // 5
    for y, vert in [(0, '上'), (h - ch, '下')]:
        band = fixed[y : y + ch]
        middle = band[:, cw:-cw].mean()
        for x, side in [(0, '左'), (w - cw, '右')]:
            tile = band[:, x : x + cw]
            if tile.mean() > max(0.015, middle * 1.5) and np.count_nonzero(tile.sum(axis=1) >= 4) >= 4:
                flags.add(side + vert + '角疑似台标或水印')
    for g in gray:
        # 横贯画面的直线及其下成排的高反差笔画，是新闻条的常见组合。
        lines = lettering(g)
        delta = np.abs(np.diff(g.astype('int16'), axis=0))
        breaks = np.where((delta > 23).mean(axis=1) > 0.42)[0]
        bars = [int(y) for y in breaks if 0.62 * h < y < 0.955 * h]
        bottom = [r for r in lines if r[1] > 0.60 * h and r[2] - r[0] > 0.17 * w]
        if bars and (
            bottom or (max(bars) - min(bars) > 0.035 * h) or max((delta[y] > 23).mean() for y in bars) > 0.68
        ):
            flags.add('下方横幅或字幕条')
            crop = max(crop, math.ceil(100 * (h - min([*bars, *[r[1] for r in bottom]]) + 2) / h))
        elif bottom:
            flags.add('下方疑似字幕条')
            crop = max(crop, math.ceil(100 * (h - min(r[1] for r in bottom) + 2) / h))
        if (
            any(0.22 * h < y < 0.7 * h and b - y > 0.065 * h and a - x > 0.32 * w for x, y, a, b in lines)
            or len(lines) >= 5
        ):
            flags.add('疑似字卡或密集文字')
        if any(y < h * 0.22 and a - x > w * 0.47 for x, y, a, b in lines):
            flags.add('上方疑似横幅')
    return sorted(flags), crop


FACE_MODELS = {}   # 模型文件路径对载好的模型（载不进来是 None）


def read_face_model(cv2, xml):
    """载 OpenCV 的级联模型文件，载不进来回 None。软件装在带中文的目录里时 OpenCV 按路径打不开模型文件
    （载出来是空的，一用就抛 cv2.error），所以先按字节读出来从内存里载，老版本不认内存再按路径载（和 cut 插件 ops.py 里载人脸模型的做法一样）。"""
    try:
        with open(xml, 'rb') as f:
            store = cv2.FileStorage(f.read().decode('utf-8'), cv2.FILE_STORAGE_READ | cv2.FILE_STORAGE_MEMORY)
        model = cv2.CascadeClassifier()
        if model.read(store.getFirstTopLevelNode()) and not model.empty():
            return model
    except (cv2.error, AttributeError, OSError, UnicodeDecodeError, SystemError):   # 坏模型文件抛的是 SystemError
        pass
    try:
        model = cv2.CascadeClassifier(xml)
    except (cv2.error, SystemError):
        return None
    return None if model.empty() else model


def face_model():
    """OpenCV 自带的正脸模型，按字节读进内存再载：软件装在「程序文件-…」这种中文路径下时，OpenCV 按路径打不开文件。载不进来回 None。"""
    try:
        source = os.path.join(cv2.data.haarcascades, 'haarcascade_frontalface_default.xml')
    except AttributeError:   # 没装 OpenCV，或这版不带模型文件
        return None
    if source not in FACE_MODELS:
        FACE_MODELS[source] = read_face_model(cv2, source)
    return FACE_MODELS[source]


def crop_risk(images, crop):
    try:
        detector = face_model()
        if detector is None:
            return '未核裁边是否碰到主体，未取得可靠人脸框'
        seen = False
        for image in images:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            for _, y, _, h in detector.detectMultiScale(gray, 1.1, 5, minSize=(24, 24)):
                seen = True
                if y + 1.25 * h > gray.shape[0] * (1 - crop / 100):
                    return '裁边会碰到疑似人脸，请换片段'
        if seen:
            return '采样中检测到的人脸在裁边以内，仍需复核其他主体'
    except (cv2.error, OSError, AttributeError):
        pass
    return '未核裁边是否碰到主体，未取得可靠人脸框'


def preview(images, times, folder):
    indices = sorted({0, len(images) // 2, len(images) - 1})
    tiles = []
    for i in indices:
        tile = cv2.copyMakeBorder(images[i], 25, 0, 0, 0, cv2.BORDER_CONSTANT)
        cv2.putText(
            tile, f'{times[i]:.3f}s', (5, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (245, 245, 245), 1, cv2.LINE_AA
        )
        tiles.append(tile)
    path = folder / (uuid.uuid4().hex + '.jpg')
    ok, data = cv2.imencode('.jpg', np.hstack(tiles))
    if not ok:
        raise media.LookError('未核，缩略图写入失败。请检查草稿目录。')
    path.write_bytes(data.tobytes())
    return path


def screen(work, folder, film, video, got, dur, limit):
    """逐段抽取首中尾，长段加密。跳过有疑点的窗口，继续查下一段。"""
    if cv2 is None or np is None:
        return [], '未核，缺少 OpenCV 或 NumPy。请用 look sheet 查看四角和字幕区。', []
    w, h = video.get('width'), video.get('height')
    if not w or not h:
        return [], '未核，缺画面尺寸。请先用 look probe 检查素材。', []
    scale = min(1, 480 / max(w, h))
    w, h = max(1, round(w * scale)), max(1, round(h * scale))
    folder.mkdir(parents=True, exist_ok=False)
    keep, details, blocked, files = [], [], Counter(), []
    count = max(3, math.ceil(dur / 2) * 2 + 1)
    for item in got:
        start = item[1]
        edge = min(0.08, dur / 6)
        times = np.linspace(start + edge, start + dur - edge, count)
        try:
            from pathlib import Path
            from . import masked
            picked, at, _ = masked.safe(work, film, start, dur, '筛片', media.LookError)
            images = [sample(Path(work) / picked, at + (t - start), w, h) for t in times]
            flags, crop = analyze(images)
            if flags:
                blocked.update(flags)
            if not flags or not files:
                pic = preview(images, times, folder)
                traced.keep(work, pic, [(picked, at + (times[i] - start)) for i in sorted({0, len(images) // 2, len(images) - 1})], '筛片预览')
                pic = pic.relative_to(work).as_posix()
                files.append(pic)
                result = '、'.join(flags) if flags else '抽查未见角标、横幅或字幕字卡'
                if crop:
                    risk = crop_risk(images, crop)
                    result += f'，底部边界 {crop}%，{risk}'
                    if '会碰到' not in risk:
                        result += f'（试裁用 cut set 集名 片段 crop=b{crop/100:.2f}）'
                details.append(f'{start:.3f} 至 {start+dur:.3f} 秒，抽查 {count} 格，{result}。预览 {pic}')
            if not flags:
                keep.append(item)
            if len(keep) >= limit:
                break
        except media.TimeUp:
            details.append('未核，时限到了。请缩短 --from 到 --to 的范围。')
            break
        except (media.LookError, OSError, cv2.error) as exc:
            details.append(f'{start:.3f} 秒未核，取图或分析失败。请用 look frames 重看。{str(exc)[:90]}')
    if blocked:
        details.append(
            '排除的疑点（按窗口计）：' + '、'.join(f'{k} {v} 段' for k, v in blocked.items()) + '。'
        )
        if not keep and any('台标' in k and v == len(got) for k, v in blocked.items()):
            details.append('抽查的每段都疑似带台标，建议换素材，或用 cut set 裁边后复核。')
    details.append('只查采样帧。被遮挡的标识、短暂文字和裁后主体是否完整未核，请打开预览确认。')
    return keep, '\n'.join(details), files
