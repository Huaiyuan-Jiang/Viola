"""按截图或视频帧的识字结果定位原文，按行返回框和上下文。"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from . import masked, traced
from .common import masked_along, select_cmd, HIDE, Bad, arg_error, inside, own_folder, probe

SCRIPT = Path(__file__).with_name('find.ps1')
LINUX_SCRIPT = Path(__file__).resolve().parents[1] / 'look' / 'ocr_linux.py'
MACOS_SCRIPT = Path(__file__).resolve().parents[1] / 'look' / 'ocr_macos.py'
STILL = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff')
USAGE = ('gfx find 素材 ["要找的字" …] [--frame 帧号，图片不用写]：认出图上的字，按标点补全所在短语，给出原文、前后文和比例框（x,y,w,h），给一条能照抄的 gfx mark；'
         '不写字就列出整张图认出的每一行和位置。画红框时也可以直接写 gfx mark 素材 --find "原文短句"，跨行也连写。'
         '同一段字出现几次写 "字@2" 指第 2 处。')


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(arg_error(message, USAGE))


def parser():
    p = Parser(prog='gfx find', add_help=False, allow_abbrev=False)
    p.add_argument('media')
    p.add_argument('phrases', nargs='*')
    p.add_argument('--frame', default=None)
    return p


def powershell():
    """系统自带的 Windows PowerShell：先认系统目录里那一个，不照 PATH 找。"""
    root = os.environ.get('SystemRoot') or os.environ.get('windir') or 'C:/Windows/'
    fixed = Path(root) / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'
    if fixed.is_file():
        return str(fixed)
    return shutil.which('powershell.exe') if os.name == 'nt' else None


def norm(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', str(text)).lower() if not c.isspace())


def showing(path, info, frame):
    """帧不匀的录屏，画面不动的时候没有新的一帧，第 frame 格上取不到东西。回那一刻正显示着的画面在第几格（前面最近的一帧），
    超出片长的、读不出的回 None。"""
    fps, t0 = info['fps'], info['t0']
    if not 0 <= frame / fps < (info.get('duration') or 0):
        return None
    at = t0 + float((frame + .5) / fps)
    try:
        done = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'packet=pts_time',
                               '-read_intervals', f'{max(0., at - 1):.6f}%{at + 1:.6f}', '-of', 'json', str(path)],
                              capture_output=True, timeout=60, creationflags=HIDE)   # 从前一个关键帧读起，前面最近的一帧一定在里面
        times = [float(p['pts_time']) for p in json.loads(done.stdout)['packets'] if 'pts_time' in p]
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return None
    before = [t for t in times if t <= at]
    return Fraction(round((max(before) - t0) * 10**6), 10**6) * fps if before else None


def read(work, rel, path, info, frame):
    """认这一帧上的字：{width, height, lines: [{text, words: [{text, x, y, w, h}]}], told 遮挡没做满、没过检查时要先说的话}，坐标是素材画面的像素。认过的同一帧不再认。"""
    if os.name == 'nt':
        shell = powershell()
        if not shell:
            raise Bad('位置未核，认字要用 Windows 自带的文字识别，这台电脑上没有。照旧用 gfx mark 素材 --grid 出坐标格子图读坐标。')
    elif sys.platform == 'darwin':
        shell = None
        if not MACOS_SCRIPT.is_file() and not LINUX_SCRIPT.is_file():
            raise Bad('位置未核，找不到 macOS 文字识别脚本（ocr_macos.py）。照旧用 gfx mark 素材 --grid 出坐标格子图读坐标。')
    else:
        shell = None
        if not LINUX_SCRIPT.is_file():
            raise Bad('位置未核，找不到 Linux 离线文字识别脚本（ocr_linux.py）。照旧用 gfx mark 素材 --grid 出坐标格子图读坐标。')
    folder = own_folder(work, '.creator/scratch/gfx/认字')
    rel, path, info, frame, _, _, told = masked_along(work, rel, path, info, frame, 1, '认字')
    key = hashlib.sha1(f'遮后按帧|{rel}|{masked._sha(path)}|{frame}'.encode('utf-8')).hexdigest()[:16]
    cached = folder / f'{key}.json'
    if cached.is_file():
        try:
            got = json.loads(cached.read_text(encoding='utf-8'))
            if isinstance(got, dict) and isinstance(got.get('lines'), list) and all(isinstance(got.get(k), (int, float)) for k in ('width', 'height')):
                return dict(got, told=told)   # 缓存被改成别的样子就当没认过，重认
        except (OSError, ValueError, RecursionError):
            pass
    w, h = info['width'], info['height']
    up = 2 if max(w, h) < 1600 else 1   # 小图放大一倍再认，小字认得准些
    png = folder / f'{key}.png'
    scale = f'scale={w * up}:{h * up}:flags=lanczos'
    if Path(rel).suffix.lower() in STILL:
        cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-frames:v', '1',
               '-vf', scale, '-update', '1', '-y', str(png)]
    else:
        cmd = select_cmd(path, info, frame, frame, scale, 'rgb24', png=png)
    try:
        done = subprocess.run(cmd,
                              capture_output=True, timeout=60, creationflags=HIDE)
        if not done.returncode and not png.is_file() and Path(rel).suffix.lower() not in STILL and (now := showing(path, info, frame)) is not None:
            done = subprocess.run(select_cmd(path, info, now, now, scale, 'rgb24', png=png),
                                  capture_output=True, timeout=60, creationflags=HIDE)
    except (OSError, subprocess.SubprocessError):
        raise Bad('取这一帧没成功（ffmpeg 没装好或超时）。') from None
    if done.returncode or not png.is_file():
        raise Bad('取这一帧没成功，看看 --frame 写对没有。')
    out = folder / f'{key}.raw.json'
    try:
        if os.name == 'nt':
            ocr_cmd = [shell, '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(SCRIPT), '-Img', str(png), '-Out', str(out)]
        elif sys.platform == 'darwin' and MACOS_SCRIPT.is_file():
            ocr_cmd = [sys.executable, '-B', str(MACOS_SCRIPT), '--img', str(png), '--out', str(out), '--cache-dir', str(folder / '.vision_ocr_cache')]
        else:
            ocr_cmd = [sys.executable, '-B', str(LINUX_SCRIPT), '--img', str(png), '--out', str(out)]
        done = subprocess.run(ocr_cmd,
                              capture_output=True, timeout=90, creationflags=HIDE)
        raw = json.loads(out.read_text(encoding='utf-8-sig')) if out.is_file() else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        raw = {}
    finally:
        for p in (png, out):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
    if raw.get('error') == 'nolang':
        raise Bad('这台电脑的 Windows 没装能认字的语言包（设置 → 时间和语言 → 语言，装中文的「光学字符识别」）。先用 gfx mark 素材 --grid 读坐标。')
    if raw.get('error') == 'models_missing':
        raise Bad(f'位置未核，{raw.get("detail") or "缺少离线 OCR 模型（PP-OCRv5 ONNX）"}。先用 gfx mark 素材 --grid 出坐标格子图读坐标。')
    if raw.get('error') or 'lines' not in raw:
        detail = f'（{raw.get("detail")}）' if raw.get('detail') else ''
        engine_name = 'Windows 自带的文字识别' if os.name == 'nt' else ('macOS Apple Vision 文字识别' if sys.platform == 'darwin' else 'Linux 离线文字识别')
        raise Bad(f'位置未核，{engine_name}这次没认出来{detail}。先用 gfx mark 素材 --grid 出坐标格子图读坐标。')
    lines = []
    for ln in raw.get('lines') or []:
        words = [dict(text=str(wd.get('text', '')), x=wd['x'] / up, y=wd['y'] / up, w=wd['w'] / up, h=wd['h'] / up,
                      **({'confidence': wd['confidence']} if isinstance(wd.get('confidence'), (int, float)) else {}))
                 for wd in (ln.get('words') or []) if isinstance(wd, dict) and all(isinstance(wd.get(k), (int, float)) for k in 'xywh')]
        if words:
            entry = dict(text=str(ln.get('text', '')), words=words)
            if isinstance(ln.get('confidence'), (int, float)):
                entry['confidence'] = ln['confidence']
            lines.append(entry)
    data = dict(width=w, height=h, lang=raw.get('lang', ''), lines=lines)
    cached.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
    return dict(data, told=told)


def span(words):
    x0 = min(wd['x'] for wd in words)
    y0 = min(wd['y'] for wd in words)
    x1 = max(wd['x'] + wd['w'] for wd in words)
    y1 = max(wd['y'] + wd['h'] for wd in words)
    return x0, y0, x1 - x0, y1 - y0


def places(data, phrase):
    """phrase 在图上出现的每一处：[(x, y, w, h) 像素]，从上到下、从左到右。同一行里找，字之间的空格不算。"""
    want = norm(phrase)
    if not want:
        return []
    found = []
    for ln in data['lines']:
        text, owner = '', []
        for i, wd in enumerate(ln['words']):
            t = norm(wd['text'])
            text += t
            owner += [i] * len(t)
        start = text.find(want)
        while start >= 0:
            idx = sorted(set(owner[start:start + len(want)]))
            found.append(span([ln['words'][i] for i in idx]))
            start = text.find(want, start + 1)
    return sorted(found, key=lambda b: (round(b[1] / max(1, b[3])), b[0]))


def near_miss(data, phrase):
    """仅提示相似的识别结果，不凭相似度自动出图。"""
    want = norm(phrase)
    if len(want) < 4:
        return None
    best = None
    for ln in data['lines']:
        text, owner = '', []
        for i, wd in enumerate(ln['words']):
            t = norm(wd['text'])
            text += t
            owner += [i] * len(t)
        for start in range(0, max(0, len(text) - len(want)) + 1):
            piece = text[start:start + len(want)]
            same = sum(a == b for a, b in zip(piece, want))
            if len(piece) == len(want) and same >= 0.8 * len(want) and (best is None or same > best[0]):
                # 数字不同的候选不作提示。
                if any(a != b and (a.isdigit() or b.isdigit())
                       for a, b in zip(piece, want)):
                    continue
                idx = sorted(set(owner[start:start + len(want)]))
                raw, offsets = indexed_line(ln)
                best = (same, span([ln['words'][i] for i in idx]), raw[offsets[idx[0]][0]:offsets[idx[-1]][1]])
    return (best[1], best[2]) if best else None


def others(data, box):
    """图上别的字（不在这个框里的词）的框，留边距时躲开它们。"""
    x, y, w, h = box
    return [(wd['x'], wd['y'], wd['w'], wd['h']) for ln in data['lines'] for wd in ln['words']
            if not (wd['x'] >= x - 1 and wd['y'] >= y - 1 and wd['x'] + wd['w'] <= x + w + 1 and wd['y'] + wd['h'] <= y + h + 1)]


def padded(box, W, H, near=()):
    """框比字大一圈（字高的三成），不出画面；旁边有别的字时，边距不超过到那行字空隙的一半，免得框线压到邻行的字。"""
    x, y, w, h = box
    p = h * 0.3
    top = bottom = left = right = p
    for ox, oy, ow, oh in near:
        if ox < x + w and ox + ow > x:   # 横着有重叠：在上面或下面
            if oy + oh <= y + 1:
                top = min(top, max(0, (y - oy - oh) / 2))
            elif oy >= y + h - 1:
                bottom = min(bottom, max(0, (oy - y - h) / 2))
        if oy < y + h and oy + oh > y:   # 竖着有重叠：在左边或右边
            if ox + ow <= x + 1:
                left = min(left, max(0, (x - ox - ow) / 2))
            elif ox >= x + w - 1:
                right = min(right, max(0, (ox - x - w) / 2))
    x0, y0, x1, y1 = max(0, x - left), max(0, y - top), min(W, x + w + right), min(H, y + h + bottom)
    return x0, y0, x1 - x0, y1 - y0


def ratio_text(box, W, H):
    x, y, w, h = box
    return f'{x / W:.3f},{y / H:.3f},{w / W:.3f},{h / H:.3f}'


def shown(text):
    """识别器在中文字之间加了空格，给人看时去掉（英文词之间的留着）。"""
    return re.sub(r'(?<=[　-鿿＀-￯]) (?=[　-鿿＀-￯])', '', text)


def lines_text(data, limit=40):
    W, H = data['width'], data['height']
    out = []
    for ln in data['lines'][:limit]:
        if not ln['words']:
            continue
        x, y, w, h = span(ln['words'])
        out.append(f'  「{shown(ln["text"])}」 x {x / W:.3f} y {y / H:.3f} 宽 {w / W:.3f} 高 {h / H:.3f}')
    if len(data['lines']) > limit:
        out.append(f'  ……还有 {len(data["lines"]) - limit} 行')
    return out


GUIDE = ('竖屏 gfx mark 加 --bake 会自动分图。按口播顺序每句一个 --find "完整短语"，跨行也连写。保留否定、日期范围和动作对象。'
         '别加 --text 或混用 --box，否则无法分图。换句就换合成图。')


CHECK = '有口播时，请对照这一秒核对框内原文和上下文。否定词和它否定的对象不能拆开，日期和数量要保留完整范围。'


@dataclass
class Selection:
    boxes: list
    before: str
    inside: str
    after: str

    def report(self):
        return f'按识别结果，框内「{self.inside}」，前文「{self.before}」，后文「{self.after}」。'


def passages(data):
    """只拼上下相邻、水平有交集的行。"""
    prev = None
    rows = []
    for i, line in enumerate(data['lines']):
        words = line['words']
        if not words:
            if rows:
                yield rows
            rows, prev = [], None
            continue
        x, y, w, h = span(words)
        if prev:
            a, b, c, d = prev
            if not (x < a + c and a < x + w and b + d * .5 <= y <= b + d + max(d, h)):
                yield rows
                rows = []
        rows.append(i)
        prev = x, y, w, h
    if rows:
        yield rows


def delimiters(text):
    """按小句断开，但保留数字中的小数点、分组符、时分和日期分隔符。"""
    cuts = set()
    for m in re.finditer(r'[。.!?;:,|…؛؟،]', text):
        k = m.start()
        if (m[0] in '.,:' and k and text[k-1].isdigit() and text[k+1:k+2].isdigit()):
            continue
        cuts.add(k)
    return cuts


def indexed_line(line):
    """位置取自词框，回话按词框的首尾截取识别原文，不用归一化后的检索串。"""
    raw = line.get('text', '')
    offsets = []
    cursor = 0
    for wd in line['words']:
        token = wd['text']
        left = raw.find(token, cursor)
        if left < 0:
            # 个别识别结果的行文字和词表不同，以实际画框的词为准。
            return indexed_line(dict(line, text=' '.join(w['text'] for w in line['words'])))
        cursor = left + len(token)
        offsets.append((left, cursor))
    return raw, offsets


def selections(data, phrase, *, expand=True):
    """命中点向两边取完整短语。跨行仍是一组，框和回话共享同一组词的首尾。"""
    want = norm(phrase).replace("’", "'")
    if not want:
        return []
    lines = data['lines']
    hits = []
    for rows in passages(data):
        owner, parts, gaps = [], [], set()
        for i in rows:
            words = lines[i]['words']
            for j, wd in enumerate(words):
                if j and wd['x'] - words[j-1]['x'] - words[j-1]['w'] > 1.5 * max(wd['h'], words[j-1]['h']):
                    gaps.add(len(owner))  # 同行相距很远的表格单元、按钮等不能连框。
                token = norm(wd['text']).replace("’", "'")
                parts.append(token)
                owner.extend([(i, j)] * len(token))
        text = ''.join(parts)
        # 识别器偶尔把英文缩写的撇号认成独立的逗号，后面只有一个字母。
        for m in re.finditer(r"(?<=[a-z]),(?=[a-z])", text):
            k = m.start()
            if (owner[k-1] != owner[k] != owner[k+1]
                    and (k+2 == len(owner) or owner[k+1] != owner[k+2])):
                text = text[:k] + "'" + text[k+1:]
        cuts = delimiters(text)
        pos = text.find(want)
        while pos >= 0:
            start, end = pos, pos + len(want)
            pos = text.find(want, pos + 1)
            if any(start < gap < end for gap in gaps):
                continue
            if expand:
                while start and start not in cuts and start not in gaps and start - 1 not in cuts:
                    start -= 1
                while end < len(owner) and end - 1 not in cuts and end not in gaps and end not in cuts:
                    end += 1
            elif any(start <= cut < end for cut in cuts):
                continue
            first, left = owner[start]
            last, right = owner[end-1]
            boxes, inside = [], []
            before = [lines[first-1].get('text', '')] if first else []
            after = []
            for i in range(first, last+1):
                raw, offsets = indexed_line(lines[i])
                lo = left if i == first else 0
                hi = right if i == last else len(offsets)-1
                boxes.append(span(lines[i]['words'][lo:hi+1]))
                inside.append(raw[offsets[lo][0]:offsets[hi][1]])
                if i == first and lo:
                    before.append(raw[:offsets[lo][0]])
                if i == last and hi+1 < len(offsets):
                    after.append(raw[offsets[hi][1]:])
            if last+1 < len(lines):
                after.append(lines[last+1].get('text', ''))
            hits.append(Selection(boxes, '\n'.join(before), '\n'.join(inside), '\n'.join(after)))
    return hits


def quote_hits(data, phrase):
    return [hit.boxes for hit in selections(data, phrase)]


def join_wrapped(data, items):
    """旧命令把换行的原句写成相邻两项。只合并在同一段恰好首尾相接、位置唯一的原文。"""
    merged = []
    for item in items:
        if merged and not any(c in merged[-1] + item for c in '@='):
            joined = merged[-1] + ' ' + item
            hits = selections(data, joined, expand=False)
            if len(hits) == 1 and len(hits[0].boxes) > 1:
                merged[-1] = joined
                continue
        merged.append(item)
    return merged


def similar(data, phrase):
    """逐行比较等长窗口，数字变化只列候选，不自动替换。"""
    want = norm(phrase)
    if len(want) < 2:
        return []
    found = []
    for ln in data['lines']:
        owner = [i for i, wd in enumerate(ln['words']) for _ in norm(wd['text'])]
        text = ''.join(norm(wd['text']) for wd in ln['words'])
        if len(text) < len(want):
            continue
        score, start = max((sum(a == b for a, b in zip(text[i:i+len(want)], want))/len(want), i)
                           for i in range(len(text)-len(want)+1))
        if score >= .5:
            lo, hi = owner[start], owner[start+len(want)-1]
            raw, offsets = indexed_line(ln)
            found.append((score, Selection([span(ln['words'][lo:hi+1])], '', raw[offsets[lo][0]:offsets[hi][1]], '')))
    return sorted(found, key=lambda row: -row[0])[:5]


def preview(work, path, data, choices):
    if not choices:
        return ''
    if path.suffix.lower() not in STILL:
        return '视频预览未核，请用 gfx mark 素材 --frame 帧号 --grid。'
    try:
        from PIL import Image, ImageDraw
    except ImportError:   # 插件约定：第三方库可选，没装时照实说
        return '没装 Pillow，静图预览未核。'
    import uuid
    out = own_folder(work, '.creator/scratch/gfx/认字') / f'候选_{uuid.uuid4().hex}.png'
    try:
        with Image.open(path) as source:
            image = source.convert('RGB')
        d = ImageDraw.Draw(image)
        for n, hit in enumerate(choices, 1):
            for x, y, w, h in hit.boxes:
                d.rectangle((x,y,x+w,y+h), outline='#ec2448', width=3)
                d.text((max(0,x-22),max(0,y-14)), str(n), fill='white', stroke_width=2, stroke_fill='black')
        image.save(out)
        traced.made(work, out, '认字预览')
    except OSError:
        return '候选预览未核，请检查图片能否打开。'
    return '候选预览：' + out.relative_to(Path(work).resolve()).as_posix()


def boxes_for(data, items, pixels=False, *, reports=None, source=None, query=False, insides=None):
    """insides 给一个列表时，每个框好的项追加识别出的框内原文（记进图形来源，交片自查拿它和口播比）。"""
    W, H = data['width'], data['height']
    specs, errors, choices, details = [], [], [], []
    for index, item in enumerate(items, 1):
        words, eq, label = item.partition('=')
        phrase, at, nth = words.rpartition('@') if '@' in words else (words, '', '')
        try:
            n = int(nth) if at else 1
        except ValueError:
            phrase, n, at = words, 1, ''
        hits = selections(data, phrase)
        candidates = [(1., hit) for hit in hits] or similar(data, phrase)
        low = False
        for j, (score, hit) in enumerate(candidates, 1):
            choices.append(hit)
            coords = '/'.join(ratio_text(padded(b,W,H,others(data,b)),W,H) for b in hit.boxes)
            kind = '识别原文' if hits else '相似文字'
            details.append(f'候选 {len(choices)}「{phrase}」第 {j} 处，{kind}「{hit.inside}」，相似度 {score:.1%}，比例框 {coords}。')
            if j == n:
                low = bool(re.search(r'[a-zA-Z]0[a-zA-Z]|�', hit.inside))
                for line in data['lines']:
                    for wd in line['words']:
                        if any(x <= wd['x'] < x+w and y <= wd['y'] < y+h for x,y,w,h in hit.boxes):
                            score_hint = wd.get('confidence', line.get('confidence'))
                            if isinstance(score_hint, (float, int)):
                                low |= not .8 <= score_hint <= 1
        prefix = f'第 {index} 项「{item}」'
        if n < 1:
            errors.append(prefix + f'的 @ 从 1 数，写成「{phrase}@1」。')
        elif not hits:
            errors.append(f'第 {index} 项「{phrase}」没找到，核图后改用原文或 --box。')
        elif n > len(hits):
            errors.append(prefix + f'只找到 {len(hits)} 处，@ 写 1 到 {len(hits)}。')
        elif len(hits) > 1 and not at:
            errors.append(prefix + f'找到 {len(hits)} 处，请核图后指定 1 到 {len(hits)}，例如 --find "{phrase}@2"。')
        elif low:
            errors.append(prefix + '疑似错字或识别分数低，请核图后改用 --box。')
        else:
            hit = hits[n-1]
            parts = []
            for b in hit.boxes:
                rect = padded(b, W, H, others(data, b))
                parts.append(','.join(str(round(v)) for v in rect) if pixels else ratio_text(rect,W,H))
            specs.append('/'.join(parts) + (eq+label if eq else ''))
            if reports is not None:
                reports.append(hit.report() + ' 关键词相似度 100%。')
            if insides is not None:
                insides.append(shown(hit.inside).replace('\n', ''))
    sheet = preview(*source, data, choices) if source else ''
    if errors:
        raise Bad('\n'.join(['位置未核，未自动标注。', *errors, *details, sheet, '这张图认出来的行：', *lines_text(data),
                             '看原图后可手写比例框，例如 --box 0.1,0.2,0.5,0.06。']))
    if sheet and not errors and not query and reports:
        reports[0] += ' ' + sheet
    if query:
        reports.extend([*details, sheet])
    return specs


def run(args, ctx):
    work = ctx['work']
    a = parser().parse_args(args)
    media, phrases, frame = a.media, a.phrases, a.frame
    rel, path = inside(work, media, what='素材')
    info = probe(path)
    if frame is None:
        if Path(rel).suffix.lower() not in STILL:
            raise Bad('视频要写 --frame 帧号（素材里第几帧，从 0 数）。图片不用写。')
        frame = '0'
    try:
        frame = int(frame)
    except ValueError:
        raise Bad(f'--frame 要写整数，你写的是 {frame!r}。') from None
    if frame < 0 or (info.get('frames') and frame >= info['frames']):
        raise Bad('帧号超出素材范围，请从第 0 帧开始数。')
    data = read(work, rel, path, info, frame)
    W, H = data['width'], data['height']
    first = f'先看这个：{data["told"]}\n' if data.get('told') else ''
    if not data['lines']:
        return f'{first}{rel} 上没认出字，位置未核。先用 gfx mark {rel} --grid 出坐标格子图读坐标。', 1
    if not phrases:
        return first + '\n'.join([f'{rel}（{W}×{H}）认出 {len(data["lines"])} 行字，位置是画面的比例：'] + lines_text(data, 60)
                         + [GUIDE, f'要框哪几个字就写 gfx mark {rel} --find "那几个字"，或者 gfx find {rel} "那几个字" 先看位置。']), 0
    out = [f'{rel}（{W}×{H}）：']
    specs = boxes_for(data, phrases, reports=out, source=(work,path), query=True)
    out.append(CHECK)
    for phrase, coords in zip(phrases,specs):
        out.append(f'「{phrase}」框住它写 --box {coords}')
        out.append(f'照抄：gfx mark {rel}' + (f' --frame {frame}' if Path(rel).suffix.lower() not in STILL else '') + f' --find "{phrase}" --bake')
    return first + '\n'.join(out), 0
