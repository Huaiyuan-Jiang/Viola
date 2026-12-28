"""分镜表：xlsx，每行一个镜头（编号、时间、缩略图、画面说明、台词或口播、备注）。
可以从软件的时间线文件生成，也可以从一份清单生成（图或视频帧）。"""
import io
import json
from pathlib import Path

from . import clock
from .common import IMAGE_EXTS, VIDEO_EXTS, Bad, grab_frame, inside, missing_lib, out_path, probe_video, stamp, timeline_rel
from .mended import Held, mended, noted

try:
    import openpyxl
    from openpyxl.drawing.image import Image as XlImage
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
except ImportError:
    openpyxl = None
try:
    from PIL import Image
except ImportError:
    Image = None

HEADS = ('编号', '时间', '缩略图', '画面说明', '台词或口播', '备注')
WIDTHS = (8, 17, 28, 38, 46, 30)
THUMB_W = 192
CLIP_KEYS = ('x', 'y', 'scale', 'rotation', 'opacity', 'crop', 'flip_h', 'flip_v', 'keys', 'brightness', 'contrast', 'saturation')


def _need():
    if openpyxl is None:
        raise missing_lib('openpyxl', '做 xlsx')
    if Image is None:
        raise missing_lib('Pillow', '做缩略图')


def picture(look, start, media, at):
    """软件给这一行备好的小图。它按「开头|素材|入点」认，两个数写到千分之一；正好落在半个数上时两边舍入不一样，所以比数值取最近的，不比写出来的字。"""
    best, far = {}, 0.0011
    for key, got in look.items():
        a, rest = key.split('|', 1)
        name, b = rest.rsplit('|', 1)
        off = max(abs(float(a) - start), abs(float(b) - at))
        if name == str(media) and off < 0.00051 and off < far:
            best, far = got, off
    return best


def rows_from_timeline(work, rel, why=''):
    """时间线 -> (集名, 行列表, 换过画面的那一份)。每个画面片段一行；同一时刻压在下面的文字轨文字放进台词栏。"""
    norm, path = inside(work, timeline_rel(work, rel), what='时间线文件', example='时间线/第1集.json')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError) as e:   # 几千层套着的也算读不出来
        raise Bad(f'时间线 {norm} 读不出来或不是 JSON：{e}。')
    if not isinstance(data, dict) or data.get('format') != 'creator-timeline' or not isinstance(data.get('tracks'), list):
        raise Bad(f'{norm} 不是软件的时间线文件（format 要写 creator-timeline，要有 tracks）。格式见时间线格式说明。')
    try:   # 后期页处理过的几段，小图也取处理好的画面
        swap = mended(work, data, Path(norm).stem, 'board', why)
    except Held as e:
        raise Bad(str(e)) from None
    vids, texts = [], []
    for ti, tr in enumerate(data['tracks']):
        if not isinstance(tr, dict):
            continue
        for c in tr.get('clips') or []:
            if not isinstance(c, dict) or c.get('hidden'):
                continue
            try:
                s, d = float(c['start']), float(c['duration'])
            except (KeyError, TypeError, ValueError):
                raise Bad(f'{norm} 里轨道「{tr.get("name", ti)}」有片段缺 start 或 duration，先把时间线修好再出分镜表。')
            if tr.get('hidden'):
                continue
            if tr.get('kind') == 'video':
                vids.append((s, ti, d, c))
            elif tr.get('kind') == 'text' and str(c.get('text') or '').strip():
                texts.append((s, s + d, str(c['text']).strip()))
    if not vids:
        raise Bad(f'{norm} 的画面轨上没有片段，没有可列的镜头。')
    vids.sort(key=lambda v: (v[0], v[1]))
    rows = []
    for n, (s, _, d, c) in enumerate(vids, 1):
        said = []
        for a, b, t in texts:
            if min(b, s + d) - max(a, s) > 0.05 and t not in said:
                said.append(t)
        media = c.get('media')
        notes = []
        if c.get('solid'):
            desc = f'纯色 {c["solid"]}'
        else:
            desc = Path(str(media or '（没写素材）')).name
            if media and Path(media).suffix.lower() in VIDEO_EXTS:
                desc += f'，素材第 {stamp(c.get("in", 0))} 起'
        if c.get('freeze') and not (media and Path(media).suffix.lower() in IMAGE_EXTS):
            notes.append('定格')
        if float(c.get('speed') or 1) != 1:
            notes.append(f'变速 ×{c["speed"]}')
        if c.get('reverse'):
            notes.append('倒放')
        if c.get('volume') is not None and float(c['volume']) != 1:
            notes.append(f'原声音量 {c["volume"]}')
        if c.get('transition'):
            notes.append(f'转场 {c["transition"].get("kind", "")}')
        if any(k in c for k in CLIP_KEYS):
            notes.append('有位置、缩放或调色处理')
        rows.append({'no': f'S{n:02d}', 'start': s, 'end': s + d, 'desc': desc, 'line': '\n'.join(said), 'note': '，'.join(notes),
                     'media': media if media and not c.get('solid') else None,
                     'at': float(c.get('in', 0)) + d * float(c.get('speed') or 1) / 2 if not c.get('freeze') else float(c.get('in', 0))})
        rows[-1]['used'] = (rows[-1]['media'], float(c.get('in') or 0) + (.002 if c.get('freeze') else d * float(c.get('speed') or 1)))   # 这一行用到素材的第几秒。小图换成备好的那一张以后也照它查
        rows[-1].update(picture(swap.look, s, media, float(c.get('in') or 0)))
    return Path(norm).stem, rows, swap


def rows_from_list(work, rel):
    norm, path = inside(work, rel, what='清单', example='清单/分镜.json')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError) as e:   # 几千层套着的也算读不出来
        raise Bad(f'清单 {norm} 读不出来或不是 JSON：{e}。')
    items = data.get('items') if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise Bad(f'清单 {norm} 里要有 items 列表，每项一个镜头：{{"image": 图或视频, "frame": 帧号, "desc": 画面说明, "line": 台词, "note": 备注, "start": 秒, "end": 秒}}。')
    rows, cur = [], 0.0
    for i, it in enumerate(items, 1):
        if not isinstance(it, dict):
            raise Bad(f'清单第 {i} 项要是对象。')
        src = it.get('image') or it.get('video')
        if src is not None and not isinstance(src, str):
            raise Bad(f'清单第 {i} 项的 image 要写相对路径。')
        s = it.get('start')
        e = it.get('end')
        for name, v in (('start', s), ('end', e), ('at', it.get('at')), ('frame', it.get('frame'))):
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
                raise Bad(f'清单第 {i} 项的 {name} 要写不小于 0 的数字。')
        if s is None:
            s = cur
        if e is None:
            e = s + float(it.get('duration', 0) or 0)
        if e < s:
            raise Bad(f'清单第 {i} 项的结束时间 {e} 比开始时间 {s} 还早。')
        cur = e
        rows.append({'no': str(it.get('no') or f'S{i:02d}'), 'start': float(s), 'end': float(e), 'desc': str(it.get('desc') or ''),
                     'line': str(it.get('line') or ''), 'note': str(it.get('note') or ''), 'media': src,
                     'at': it.get('at'), 'frame': it.get('frame')})
    return Path(norm).stem, rows


def unsure(work, media, end, row, probes):
    """这一行用到了时刻往回跳过的 ts、mpg 里说不准的那一截没有：取出来的小图可能不是预览里的那一处，这一行就不放。一份素材只问一次，查不成的照放。"""
    if ('时刻', media) not in probes:
        try:
            probes['时刻', media] = clock.jump(inside(work, media, what='素材', example='素材/a.mp4')[1], work, 15) if Path(media).suffix.lower() in VIDEO_EXTS else None
        except (clock.Unread, Bad):
            probes['时刻', media] = None
    since = probes['时刻', media]
    if since is None:
        return False
    if end is None:   # 照清单做的：只取一帧
        end = float(row['frame']) / (probe_video(Path(work) / media)['fps'] or 30) if row.get('frame') is not None else float(row.get('at') or 0)
    return end > since + 1e-3


def thumb_bytes(work, row, scratch, probes, problems):
    """取这一行的缩略图（JPEG 字节）；取不到返回 None 并记一句原因。"""
    media = row.get('media')
    if not media:
        return None
    try:
        rel, path = inside(work, media, what='素材', example='素材/a.mp4')
    except Bad as exc:
        problems.append(f'{row["no"]}：{exc}')
        return None
    try:
        used, end = row.get('used') or (media, None)
        if used and unsure(work, used, end, row, probes):
            raise Bad(f'「{Path(used).name}」' + clock.LOOK.rstrip('。'))
        if path.suffix.lower() in IMAGE_EXTS:
            im = Image.open(path)
        elif path.suffix.lower() in VIDEO_EXTS:
            at = row.get('at') or 0.0
            if row.get('frame') is not None:
                if rel not in probes:
                    probes[rel] = probe_video(path)
                if not probes[rel]['fps']:
                    raise Bad('读不出帧率，没法按帧号取帧')
                at = float(row['frame']) / probes[rel]['fps']
            from . import masked
            rel, at, _ = masked.still(work, rel, at, '分镜图', Bad)
            path = Path(work) / rel
            tmp = scratch / f'{abs(hash((rel, round(at, 3))))}.jpg'
            grab_frame(path, at, tmp)
            im = Image.open(tmp)
            im.load()
        else:
            problems.append(f'{row["no"]}：{Path(rel).name} 既不是图片也不是视频')
            return None
        rgba = im.convert('RGBA')
        im = Image.new('RGB', rgba.size, '#202020')
        im.paste(rgba, mask=rgba.getchannel('A'))
        im.thumbnail((THUMB_W, THUMB_W * 3))
        buf = io.BytesIO()
        im.save(buf, 'JPEG', quality=85)
        return buf.getvalue(), im.size
    except Bad as e:
        problems.append(f'{row["no"]}：{e}')
    except OSError as e:
        problems.append(f'{row["no"]}：{Path(rel).name} 打不开（{e}）')
    return None


def plain(cell):
    """表格库把等号开头的字当成公式存：描述、台词、备注常从转写和网页里来，给客户的表格一打开就会算、会去连网。一律存成文字。"""
    if isinstance(cell.value, str) and cell.value.startswith('='):
        cell.data_type = 's'
    return cell


def build(work, scratch, source, out, as_list, title, why=''):
    _need()
    name, rows, swap = (*rows_from_list(work, source), None) if as_list else rows_from_timeline(work, source, why)
    rel, path = out_path(work, out, f'交付/分镜表/{name}_分镜表.xlsx')
    scratch.mkdir(parents=True, exist_ok=True)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '分镜表'
    plain(ws.cell(1, 1, title or f'{name} 分镜表')).font = Font(bold=True, size=14)
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(HEADS))
    thin = Side(style='thin', color='BBBBBB')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for j, h in enumerate(HEADS, 1):
        c = ws.cell(2, j, h)
        c.font = Font(bold=True, color='FFFFFF')
        c.fill = PatternFill('solid', fgColor='2F4570')
        c.alignment = Alignment(horizontal='center', vertical='center')
        c.border = border
        ws.column_dimensions[get_column_letter(j)].width = WIDTHS[j - 1]
    ws.row_dimensions[2].height = 22
    ws.freeze_panes = 'A3'
    problems, probes, made = [], {}, 0
    for i, r in enumerate(rows):
        row = 3 + i
        got = thumb_bytes(work, r, scratch, probes, problems)
        vals = (r['no'], f'{stamp(r["start"])}–{stamp(r["end"])}', None, r['desc'], r['line'], r['note'])
        for j, v in enumerate(vals, 1):
            c = plain(ws.cell(row, j, v))
            c.alignment = Alignment(wrap_text=True, vertical='top', horizontal='center' if j <= 2 else 'left')
            c.border = border
        h = 40
        if got:
            data, (w, hh) = got
            img = XlImage(io.BytesIO(data))
            img.width, img.height = w, hh
            ws.add_image(img, f'C{row}')
            h = max(h, hh * 0.75 + 6)
            made += 1
        else:
            ws.cell(row, 3, '（没有缩略图）' if r.get('media') else '').alignment = Alignment(vertical='center', horizontal='center')
        lines = max(len(r['line'].split('\n')) + len(r['line']) // 22, len(r['desc']) // 18 + 1)
        ws.row_dimensions[row].height = min(409, max(h, 15 * lines))
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(path))
    text = f'已出 {rel}：{len(rows)} 个镜头，{made} 张缩略图，时间从 {stamp(rows[0]["start"])} 到 {stamp(rows[-1]["end"])}。'
    if swap:
        noted(work, name, rel, 'board', swap)
        text += ''.join('\n' + s for s in swap.said())
    if problems:
        text += f'\n有 {len(problems)} 行没取到缩略图：' + '；'.join(problems[:8]) + ('……' if len(problems) > 8 else '') + chr(10) + '素材补上后重新出一遍。'
    return text, bool(problems)
