"""回给 AI 的 cut 命令：像素位置换成时间线的写法（x、y 是中心偏离画布中心多少，向右、向上为正，1 是半个画布；字号按剪映的数）。"""
import json


def tl_xy(cx, cy, W, H):
    return round((cx - W / 2) / (W / 2), 4), round((H / 2 - cy) / (H / 2), 4)


def size_units(px, W, H):
    """像素字号换成时间线文字片段的 size（1080 高的画布上 7.2 约 54 像素，按短边换算）。"""
    return round(px / (7.5 * min(W, H) / 1080), 2)


def arg(v):
    """命令行里的一个值：有空格、引号、换行的加上双引号（换行写成 \n 交给 cut）。"""
    s = str(v)
    if any(c in s for c in ' "\'\n\t') or not s:
        return json.dumps(s, ensure_ascii=False)
    return s


def text_cmd(text, cx, cy, px, col, bold, align, line_px, W, H, family='', track='那条文字轨', at='秒', dur='秒'):
    x, y = tl_xy(cx, cy, W, H)
    parts = ['cut text 集名', arg(text), f'--track {track}', f'--at {at}', f'--dur {dur}', f'size={size_units(px, W, H)}',
             f'x={x}', f'y={y}', f'color={col}']
    if bold:
        parts.append('bold=true')
    if align and align != 'center':
        parts.append(f'align={align}')
    parts.append(f'line_width={min(1.0, round(line_px / W + 0.06, 3))}')   # 留点余量，字体不同时不被换行
    if family:
        parts.append(f'font={arg(family)}')
    return ' '.join(parts)


def track_hint():
    return '先 cut track 集名 add video --name 图形 加一条叠在主轨上面的画面轨（已经有就不用加），cut show 集名 看它的编号（比如 v2）：'
