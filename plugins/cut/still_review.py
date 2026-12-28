"""只对照改过的区间。旧版也从时间线重画，不读写审片结论。"""
import math
import os
import re
import zlib

try:
    from PIL import Image, ImageChops, ImageOps, ImageStat
except ImportError:
    from .main import Bad as MissingImageLibrary
    raise MissingImageLibrary('取图未核，请检查软件自带的 Pillow。') from None

from . import history, main, still, still_sheet, word_files
from .main import Bad

PAGE = 8


def directory(work, rel):
    try:
        return word_files.checked(work, rel, True)[0]
    except FileNotFoundError:
        return None


def version(work, name, token):
    hint = f'用 cut history list "{name}" 查存档编号。'
    missing = f'这一集没有备份，先 cut keep "{name}"，再修改时间线。'
    folder = history._id(os.path.normcase(name).encode())[:24]
    rel = f'.creator/cut/history/{folder}'
    box = directory(work, rel)
    backup = directory(work, main.BACKUP)
    try:
        if history.ID.fullmatch(token):
            if box is None:
                raise Bad(missing if not backup else hint)
            word_files.checked(work, f'{rel}/{token}.snap')
            return history._version(work, name, token)
        keep = re.fullmatch(re.escape(name)+r'_(?:第(\d{1,12})版|改之前)(?:_\d+)?\.json',
                            token.replace('\\','/').removeprefix(main.BACKUP+'/'))
        if keep:
            if not backup:
                raise Bad(missing if not box else hint)
            data = word_files.read(work, f'{main.BACKUP}/{keep[0]}', history.LIMIT)
            doc = history._doc(data,name)
            if keep[1] and doc['revision'] != int(keep[1]):
                raise Bad('备份内的版本号与文件名不一致。'+hint)
            return doc
        if not re.fullmatch(r'[0-9]{1,12}',token):
            raise Bad('请写数字版本号、完整存档编号或 cut keep 返回的备份名。'+hint)
        revision = int(token)
        rows = history._versions(work,name,'') if box else dict(versions=[],skipped=0)
        if rows['skipped']:
            raise Bad('有存档损坏或包含链接，无法确定版本号。'+hint)
        ids = {r['id'] for r in rows['versions'] if r['revision']==revision}
        kept, candidate = [], None
        if backup:
            for entry in backup.iterdir():
                if re.fullmatch(re.escape(name)+r'_第\d+版(?:_\d+)?\.json',entry.name):
                    kept.append(entry.name)
                    if re.fullmatch(re.escape(name)+f'_第{revision}版'+r'(?:_\d+)?\.json',entry.name):
                        raw = word_files.read(work,f'{main.BACKUP}/{entry.name}',history.LIMIT)
                        ids.add(history._id(raw))
                        candidate = raw
        if not ids:
            if not rows['versions'] and not kept:
                raise Bad(missing)
            raise Bad(f'找不到第 {revision} 版。'+hint)
        if len(ids)>1:
            raise Bad(f'第 {revision} 版有多份，请改用完整存档编号或具体备份名。'+hint)
        digest = ids.pop()
        if any(r['id']==digest for r in rows['versions']):
            doc = version(work,name,digest)
        elif candidate is not None:
            doc = history._doc(candidate,name)
        else:
            raise Bad(hint)
        if doc['revision'] != revision:
            raise Bad('存档内外的版本号不一致。'+hint)
        return doc
    except (ValueError, zlib.error, OSError):
        raise Bad('存档缺失、损坏或含链接。'+hint) from None


def changes(old, new):
    """按片段编号比较。移动或删除也检查留下的空位，彼此不相交的区间不连起来。"""
    def index(doc):
        clips, tracks = {}, {}
        for track in doc['tracks']:
            key = track['id']
            if key in tracks:
                raise Bad('轨道编号重复，请先改成唯一编号。')
            tracks[key] = {k:v for k,v in track.items() if k not in ('clips','locked','name')}
            for clip in track['clips']:
                if clip['id'] in clips:
                    raise Bad('片段编号重复，请先改成唯一编号。')
                clips[clip['id']] = key,{k:v for k,v in clip.items() if k!='why'}
        return tracks,clips
    a,x = index(old)
    b,y = index(new)
    common = a.keys() & b.keys()
    first = [t for t in a if t in common]
    last = [t for t in b if t in common]
    order = {t for i,t in enumerate(first) if t!=last[i]}
    global_edit = old['canvas']!=new['canvas'] or old['post_off']!=new['post_off']
    # 按表重铺后编号可能全换。只在同轨同位置且内容完全相同时配回去。
    previous = {t['id']:t for t in old['tracks']}
    for t in new['tracks']:
        before = previous.get(t['id'],{}).get('clips',[])
        for left,right in zip(before,t['clips']):
            i,j = left['id'],right['id']
            if i not in y and j not in x and {**x[i][1],'id':j}==y[j][1]:
                x[j] = x.pop(i)[0],y[j][1]
    spans = []
    for key in x.keys() | y.keys():
        left, right = x.get(key),y.get(key)
        if left and right and left[0]==right[0]:
            tr,c = left
            other = right[1]
            media = c.get('media')
            if (not global_edit and tr not in order and a[tr]==b[tr]
                    and old['media'].get(media)==new['media'].get(media)):
                if c==other:
                    continue
                if (not any(c.get(k) for k in ('keys','transition','fade_out','alpha_out','reverse'))
                        and {**c,'duration':other['duration']}==other):
                    ends = [c['start']+v['duration'] for v in (c,other)]
                    spans.append((min(ends),max(ends),tr,key,a[tr]['kind']))
                    continue
        for entry,tracks in ((left,a),(right,b)):
            if not entry:
                continue
            tr,c = entry
            start = c['start']
            end = start+c['duration']
            if c.get('transition'):
                pad = c['transition'].get('duration',.5)
                if type(pad) not in (int,float) or not math.isfinite(pad):
                    raise Bad('转场时长不明确，请检查时间线。')
                end += min(5,max(.1,pad))/2
            spans.append((start,end,tr,key,tracks[tr]['kind']))
    result = []
    for start,end,tr,key,kind in sorted(spans):
        if not result or result[-1]['end'] <= start:
            result.append(dict(start=start,end=end,tracks=set(),clips=set(),kinds=set()))
        row = result[-1]
        row['end'] = max(row['end'],end)
        row['tracks'].add(tr)
        row['clips'].add(key)
        row['kinds'].add(kind)
    return result


def points(change, old, new):
    start = change['start']
    end = min(change['end'],max(still.total(old),still.total(new)))
    if start>=end:
        return []
    fps = max(doc['canvas'].get('fps') or 30 for doc in (old,new))
    # 取区间内首个帧格、中间和末格，短段不重复取同一帧。
    first = math.ceil(start*fps-1e-7)
    last = math.ceil(end*fps-1e-7)-1
    if last<first:
        return []
    return [n/fps for n in sorted({first,(first+last)//2,last})]


def frames(work, doc, wanted, ctx):
    length = still.total(doc)
    valid = [t for t in wanted if t<length]
    if not valid:
        return {}
    result = {}
    try:
        for i,(image,row) in enumerate(still.render(work,doc,valid,ctx)):
            result[valid[i]] = ImageOps.contain(image,(600,336)),row['time']
    except Bad as e:
        return dict.fromkeys(valid,str(e))
    return result


def flags(left, right):
    issues = []
    for side,pic in (('改前',left),('改后',right)):
        if pic is None:
            continue
        hist = pic.convert('L').histogram()
        if sum(hist[:17])>=sum(hist)*.98:
            issues.append(side+'疑似黑屏')
    if left is not None and right is not None and left.size==right.size:
        diff = ImageStat.Stat(ImageChops.difference(left,right)).mean
        if sum(diff)/3 <= 2:
            issues.append('几乎没变')
    return issues


def review(work, name, doc, options, ctx):
    token = options['--since']
    old = version(work,name,token)
    edits = changes(old,doc)
    pages = max(1,math.ceil(len(edits)/PAGE))
    given = options.get('--page','1')
    if not re.fullmatch('[1-9][0-9]{0,6}',given) or int(given)>pages:
        raise Bad(f'第 {given} 页不存在，页码范围为 1 到 {pages}。')
    page = int(given)
    start = (page-1)*PAGE
    batch = edits[start:start+PAGE]
    notes = [f'与第 {old["revision"]} 版相比，改了 {len(edits)} 处。第 {page}/{pages} 页。',
             '左图是改前，右图是改后。两版都用当前素材重画，历史素材、声音和正式渲染未核。']
    if old['canvas'].get('fps',30)!=doc['canvas'].get('fps',30):
        notes.append('两版帧率不同，左右图请按各自标注的时间复查。')
    notes += list(dict.fromkeys(still.warnings(work,old)+still.warnings(work,doc,name)))
    if not edits:
        notes.append('未发现片段、轨道属性或画布差异。')
    if page<pages:
        notes.append(f'后续改动未核。用 cut review "{name}" --since "{token}" --page {page+1} 查看。')
    for item in batch:
        item['points'] = points(item,old,doc) if item['kinds']!={'audio'} else []
    wanted = sorted({t for item in batch for t in item['points']})
    left,right = (frames(work,d,wanted,ctx) for d in (old,doc))
    if wanted and not any(isinstance(v,tuple) for table in (left,right) for v in table.values()):
        reason = '。'.join(dict.fromkeys([*left.values(),*right.values()]))
        raise Bad(f'改了 {len(edits)} 处，两版都取不到画面。'+reason)
    images = []
    face = still_sheet.font() if wanted else None
    for i,item in enumerate(batch,start+1):
        if isinstance(ctx.get('review_spans'), list):
            stop = min(item['end'], still.total(doc))
            if item['start'] < stop:
                ctx['review_spans'].append(dict(index=i, start=item['start'], end=stop))
        title = f'第 {i} 处，{item["start"]:.6g} 到 {item["end"]:.6g} 秒，轨道 '+ '、'.join(sorted(item['tracks']))
        title += '，片段 '+ '、'.join(sorted(item['clips'])[:10])
        tiles,issues = [],[]
        if 'audio' in item['kinds']:
            issues.append('声音未核，只有小薇申请、用户本人在听音卡上点「只发这一次」后，才由听写帮手复听那一段，成员自己不能打开录音')
        if 'text' in item['kinds']:
            issues.append('请复查文字位置和遮挡')
        if 'video' in item['kinds']:
            issues.append('请复查切点和画面衔接')
        if not item['points'] and item['kinds']!={'audio'}:
            issues.append('区间内没有可取帧格，画面未核')
        for at in item['points']:
            pair = []
            for label,table in (('改前',left),('改后',right)):
                entry = table.get(at)
                if isinstance(entry,tuple):
                    pic,actual = entry
                    pair.append(pic)
                    line = f'{label}  {actual:.9g} 秒'
                else:
                    pair.append(None)
                    pic = Image.new('RGB',(600,336),'#323943')
                    line = label+'未核，'+(entry or '超出该版时长')
                    issues.append(line)
                tiles.append(still_sheet.tile(pic,[f'第 {i} 处  '+line],face))
            issues.extend(f'{at:.6g} 秒{issue}' for issue in flags(*pair))
        if tiles:
            if not images:
                folder = still.output(work)
            rel = still.save(work,folder,i,still_sheet.grid(tiles))
            images.append(rel)
            issues.append(rel)
        notes.append(title+'。'+'。'.join(dict.fromkeys(issues)))
    return '\n'.join(notes),images
