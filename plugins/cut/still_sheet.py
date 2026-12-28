"""核对图只用取图返回的实际时刻标格，不按格号倒推。"""
import json
import math
from pathlib import Path
import re

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except ImportError:
    from .main import Bad as MissingImageLibrary
    raise MissingImageLibrary('取图未核，请检查软件自带的 Pillow。') from None

from . import word_files
from .main import Bad


def film_info(work, given, episode):
    rel = given.replace('\\','/')
    word_files.checked(work, rel)
    if not rel.lower().endswith(('.mp4','.mov','.mkv','.webm','.avi','.m4v')):
        raise Bad('请给出项目内的成片文件，比如 导出/样例.mp4。')
    offset = 0
    note = '按视频轨首帧对应时间线 0 秒换算。片头内容偏移和成片版本未核。'
    match = re.fullmatch(r'(\.creator/scratch/cut/[0-9a-f]{8})/试看/[^/]+', rel)
    if match:
        box = match[1]
        result = json.loads(word_files.read(work, box+'/result.json', 2 << 20))
        request = json.loads(word_files.read(work, box+'/request.json', 2 << 20))
        versions = [v for v in [result, *(result.get('more') or [])]
                    if isinstance(v, dict) and v.get('file') == rel and v.get('ok') is True]
        if len(versions) != 1 or not result.get('ok') or request.get('file') != f'时间线/{episode}.json':
            raise Bad('试看记录与集名或文件不符，请换用这一集的成片。')
        # 多处改动各有一个文件和起点，不能沿用第一份试看的起点。
        offset = (versions[0].get('range') or {}).get('from', None if request.get('ranges') else 0)
        if type(offset) not in (float,int) or not math.isfinite(offset) or offset < 0:
            raise Bad('试看起点未核，请换用完整成片。')
        note = f'按试看记录从时间线 {offset:.9g} 秒起算，当前版本与试看内容是否相同未核。'
    return dict(rel=rel,offset=offset),note


def labels(index, asked, row):
    line = f'第 {index} 格  时间线 {row["time"]:.9g} 秒  请求 {asked:.9g} 秒'
    if 'film' in row:
        line += f'  成片 {row["film"]:.9g} 秒'
    lines = [line]
    for layer in row['layers']:
        name = Path(layer['media'].replace('\\','/')).name
        sec = layer['source']
        source = '无素材秒' if sec is None else f'素材 {sec:.9g} 秒'
        lines.append(f'{layer["track"]} / {layer["id"]}  {name}  {source}')
    if not row['layers']:
        lines.append('此刻没有画面片段，只有背景。')
    return lines


def font():
    for path in ('C:/Windows/Fonts/msyh.ttc','C:/Windows/Fonts/simhei.ttf',
                 '/System/Library/Fonts/PingFang.ttc','/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
                 '/System/Library/Fonts/Hiragino Sans GB.ttc','/System/Library/Fonts/STHeiti Light.ttc'):
        try:
            return ImageFont.truetype(path, 17)
        except OSError:
            continue
    raise Bad('缺少能标中文的字体，请用 cut still 集名 --at 0 看原图。')


def tile(image, lines, face):
    width, height = 600, 336
    wrapped = []
    for line in lines:
        left = ' '.join(line.split())
        while left:
            n = min(64,len(left))
            while n>1 and face.getlength(left[:n]) > width-24:
                n -= 1
            wrapped.append(left[:n])
            left = left[n:]
            if len(wrapped)>40:
                raise Bad('同一帧图层标注过多，请隐藏不用的轨道。')
    result = Image.new('RGB',(width,height+20+26*len(wrapped)),'#171b22')
    pic = ImageOps.contain(image,(width,height))
    result.paste(pic,((width-pic.width)//2,(height-pic.height)//2))
    draw = ImageDraw.Draw(result)
    for i,line in enumerate(wrapped):
        draw.text((12,height+8+26*i),line,font=face,fill='#9edcff' if i==0 else 'white')
    return result


def grid(tiles):
    columns = min(2,len(tiles))
    width = max(t.width for t in tiles)
    rows = [tiles[i:i+columns] for i in range(0,len(tiles),columns)]
    heights = [max(t.height for t in row) for row in rows]
    out = Image.new('RGB',((width+4)*columns-4,sum(heights)+4*(len(rows)-1)),'#303741')
    y = 0
    for row,height in zip(rows,heights):
        for col,item in enumerate(row):
            out.paste(item,(col*(width+4),y))
        y += height+4
    return out


def peek(work, name, doc, points, options, ctx, notes):
    from . import still
    if '--from-film' in options:
        film, note = film_info(work,options['--from-film'],name)
        ctx = dict(ctx,film=film)
        notes.append(note)
    face = font()
    tiles, images = [], []
    for i,(image,row) in enumerate(still.render(work,doc,points,ctx),1):
        if i==1:
            folder = still.output(work)
            if row.get('warn'):
                notes.append(row['warn'])
        lines = labels(i,points[i-1],row)
        notes.append('，'.join(lines))
        tiles.append(tile(image,lines,face))
        if len(tiles)==6 or i==len(points):
            rel = still.save(work,folder,len(images)+1,grid(tiles))
            images.append(rel)
            notes.append(rel)
            tiles.clear()
    return images
