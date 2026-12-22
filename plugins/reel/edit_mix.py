"""Compile source selections to ordinary, editable clips. Do not cut at every caption."""
import bisect
import json
import math
import re

from . import edit_brief, edit_frames


def numbers(text, allowed):
    seq = []
    available = list(allowed)
    positions = {k:i for i,k in enumerate(available)}
    for part in text.replace('，',',').split(','):
        m = re.fullmatch(r'([1-9]\d{0,6})(?:-([1-9]\d{0,6}))?',part.strip())
        if not m:
            raise ValueError('编号按顺序用半角逗号隔开，连号用 3-5。')
        start,end = int(m[1]),int(m[2] or m[1])
        if start not in positions or end not in positions or positions[end]<positions[start]:
            raise ValueError('请按录音行号指定范围，首尾都要是有声音的行。')
        seq.extend(available[positions[start]:positions[end]+1])
        if len(seq)>len(allowed):
            raise ValueError('所选编号重复。')
    if not seq or len(set(seq)) != len(seq) or any(k not in allowed for k in seq):
        raise ValueError('请核对要保留的录音行号，不要重复同一句。')
    return seq


def choice(text,info):
    if text=='skip':
        return dict(kind='skip')
    if '..' in text:
        a,b = text.split('..')
        return dict(kind='fixed',times=[[float(a),float(b)]])
    a,_,b = text.partition('-')
    return dict(kind='voice',cues=[[int(a),int(b or a)]])


def select(info,choices,args):
    lines = info['lines']
    loc = {r['id']:i for i,r in enumerate(lines)}
    ids = numbers(args.keep,loc) if args.keep else list(loc)
    chosen = [loc[i] for i in ids]
    after = {row['id']:row['after'] for row in info['slots']}
    items = list(choices['inserts'])
    for word in args.insert:
        key,sep,value = word.partition('=')
        if not sep or not key.strip().isdigit() or not value.strip():
            raise ValueError('请写 --insert 组号=字幕号，例如 --insert 3=5。')
        items.append(dict(id=int(key),**choice(value.strip(),info)))
    used = set()
    at = {}
    skipped = []
    for row in items:
        k = row['id']
        if k in used or k not in after:
            raise ValueError(f'另插组号 {k} 重复或不在文稿里。')
        used.add(k)
        spans = edit_brief.cue_windows(row,info)
        if not spans:
            skipped.append(k)
            continue
        if after[k] is not None and after[k] not in ids:
            raise ValueError(f'第 {k} 组前面的录音被删了，请确认原声的位置或显式 skip。')
        if not info.get('sound_duration'):
            raise ValueError('这份片源未读到原声，不能插入现场声。')
        at[after[k]] = (row,spans)
    missing = sorted(set(after)-used)
    if missing:
        raise ValueError('以下组还没选原声，确实不用时明确写 --insert 组号=skip。'+str(missing[:30]))
    if len(at)>300 or sum(len(v[1]) for v in at.values())>700:
        raise ValueError('请将现场声分段处理。')
    return chosen,at,skipped


def measured(ctx,save,info,log,source,points):
    """No candidate is allowed to reach into the adjacent spoken words."""
    if not points:
        return []
    use_voice = source=='voice'
    duration = info['voice_duration'] if use_voice else info['duration']
    center = info.get('voice_center' if use_voice else 'center',False)
    call = ctx.get('edit_edges')
    selections = []
    for start in range(0,len(points),350):
        batch = points[start:start+350]
        raw = []
        reason = '波形检查未启用。'
        if call:
            name = save(f'-{source}-{start}.json',{'duration':duration,'center':center,'points':batch})
            result,code = call(info[source],name)
            reason = str(result)[:150] if code else '波形检查没有返回完整结果。'
            if not code:
                try:
                    raw = json.loads(result)
                except (ValueError,TypeError):
                    raw = []
        if not isinstance(raw,list) or len(raw)!=len(batch):
            info.setdefault('wave_warnings',set()).add(reason)
            raw = [[t,None] for lo,hi,t in batch]
        for (lo,hi,goal),(t,db) in zip(batch,raw):
            if not lo<=t<=hi or db is not None and not math.isfinite(db):
                raise ValueError('声音切口超出相邻词的允许范围，请检查。')
            log.append(dict(source=source,target=goal,chosen=t,low=lo,high=hi,db=db))
            selections.append(t)
    return selections


def voice_spans(info,chosen,at,ctx,save,log):
    lines = info['lines']
    groups = []
    for i in chosen:
        if groups and groups[-1][-1]+1==i and lines[i-1]['id'] not in at:
            groups[-1].append(i)
        else:
            groups.append([i])
    requests = {}
    for sub in groups:
        for i in [sub[0],sub[-1]+1]:
            if i in requests or i in (0,len(lines)):
                continue
            previous,following = lines[i-1],lines[i]
            end = previous.get('speech_end',previous['end'])
            start = following.get('speech_start',following['start'])
            if start < end-.015:
                raise ValueError(f"录音行 {lines[i-1]['id']} 和 {lines[i]['id']} 共用或重叠一段时间。请给逐词时间，不要按字数切声音。")
            target = (end+start)/2
            radius = min(.18,max(0.,(start-end)/2-.012))
            requests[i] = [target-radius,target+radius,target]
    actual = measured(ctx,save,info,log,'voice',list(requests.values()))
    cuts = {0:0.,len(lines):info['voice_duration'],**dict(zip(requests,actual))}
    return [(g,cuts[g[0]],cuts[g[-1]+1]) for g in groups]


def ambient_spans(info,at,ctx,save,log):
    cues = info['cues']
    starts,ends = [r[0] for r in cues],sorted(r[1] for r in cues)
    requests = []
    slots = {}
    limit = min(info['duration'],info.get('sound_duration') or info['duration'])
    for key,(dec,spans) in at.items():
        slots[key] = []
        for i,(a,b) in enumerate(spans):
            if b>limit+.04 or b-a<.06:
                raise ValueError(f"第 {dec['id']} 组超出声音范围或太短。")
            b = min(b,limit)
            tag = dec.get('kind','voice')
            if tag=='reaction' and not dec.get('times') and b-a>1.8:
                a,b = (a+b)/2-.9,(a+b)/2+.9
            j = bisect.bisect_right(ends,a)
            h = bisect.bisect_left(starts,b)
            left = max(0.,ends[j-1] if j else 0.,spans[i-1][1] if i and spans[i-1][1]<=a else 0.)
            right = min(limit,starts[h] if h<len(starts) else limit,
                        spans[i+1][0] if i+1<len(spans) and spans[i+1][0]>=b else limit)
            # A scripted time is binding. For a subtitle we can add a little room in an actual gap.
            l = min(.18,(a-left)*.5) if tag=='voice' and not dec.get('times') else 0.
            r = min(.22,(right-b)*.5) if tag=='voice' and not dec.get('times') else 0.
            l,r = max(0.,l),max(0.,r)
            slots[key].append((dec,len(requests),i))
            requests.extend([[a-l,a,a-min(.07,l)],[b,b+r,b+min(.10,r)]])
    values = measured(ctx,save,info,log,'film',requests)
    return {k:[(d,values[j],values[j+1],i) for d,j,i in rows] for k,rows in slots.items()}


def source_windows(info,choices,a,chosen,cache):
    """A cue is a precise interval. A sampled shot is a visual anchor with approximate boundaries."""
    keys = [info['lines'][i]['id'] for i in chosen]
    if a.use:
        if choices['p']:
            raise ValueError('画面只需用 --use 或选镜表 p 其中一种。')
        seq = a.use.replace('，',',').split(',')
        if len(seq)!=len(keys):
            raise ValueError(f'保留 {len(keys)} 行录音，--use 也请给 {len(keys)} 个画面编号。连续同画面可重复编号。')
        result = {}
        for k,s in zip(keys,seq):
            windows = edit_brief.cue_windows(choice(s.strip(),info),info)
            if not windows:
                raise ValueError('画面请给原片字幕号或秒数范围。')
            result[k] = [(s.strip(),*windows[0])]
        return result
    with cache() as db:
        shots = edit_frames.scenes(db,info['duration'])
    result = {}
    wanted = set(keys)
    for p in choices['p']:
        if not isinstance(p,list) or not 2<=len(p)<=16 or any(type(n) is not int for n in p):
            raise ValueError('选镜每项为 [录音行号,镜号,可选次镜号]。')
        k,*seq = p
        if k not in wanted or k in result or not all(n in shots for n in seq):
            raise ValueError(f'请核对选镜行 {k}，行号只能用一次，镜号来自已取样的原片。')
        result[k] = [(n,*shots[n]) for n in dict.fromkeys(seq)]
    if set(result)!=wanted:
        raise ValueError('这些录音行还没选画面，请给 --use 或选镜表。'+str(sorted(wanted-set(result))[:25]))
    return result


def captions(rows,at,end,text):
    text = re.sub(r'\s+',' ',str(text)).strip().lstrip('-')
    text = text.replace('=','＝')
    if not text or end-at<.08:
        return
    n = max(1,math.ceil(len(text)/21))
    n = min(n,max(1,int((end-at)/.7)),30)
    for i in range(n):
        a,b = round(len(text)*i/n),round(len(text)*(i+1)/n)
        start,stop = at+(end-at)*a/len(text),at+(end-at)*b/len(text)
        words = text[a:b].strip().lstrip('-')
        if words:
            rows.append(dict(at=start,dur=stop-start,text=words))


def clean_captions(rows):
    """Group simultaneous titles before splitting. A single text track cannot overlap itself."""
    groups = []
    for row in sorted(rows,key=lambda r:r['at']):
        start,end = row['at'],row['at']+row['dur']
        if groups and start < groups[-1][1] - .000001:
            groups[-1][1] = max(end,groups[-1][1])
            groups[-1][2].append(row['text'])
        else:
            groups.append([start,end,[row['text']]])
    result = []
    for start,end,texts in groups:
        captions(result,start,end,' '.join(texts))
    return result


def picture_run(out,review,info,start,end,selection,lines):
    length = end-start
    if length <= .001:
        raise ValueError('相邻画面的录音时间重叠，请检查时间表。')
    parts = selection[:max(1,int(length/.60))]
    capacities = [b-a for _,a,b in parts]
    whole = sum(capacities)
    # Apportion by available footage, keeping a long cut intact when short lines use the same shot.
    t = start
    for i,(k,lo,hi) in enumerate(parts):
        stop = end if i==len(parts)-1 else t+length*(hi-lo)/whole
        dur = stop-t
        source = (lo+hi-dur)*.5
        if dur>hi-lo+.035:
            review.append(dict(lines=lines,shot=k,extra=round(dur-hi+lo,3)))
        if dur>info['duration']+.001:
            raise ValueError('所选画面比要铺的声音短，请给长句分配多个镜头。')
        source = max(0.,min(info['duration']-dur,source))
        out.append(dict(at=t,src=source,dur=dur,shot=k,lines=lines,kind='picture'))
        t = stop


def arrange(info,groups,originals,picks):
    video,audio,subs,review = [],[],[],[]
    lines = info['lines']
    def insert(k,t):
        for item,a,b,i in originals.get(k,[]):
            duration = b-a
            video.append(dict(at=t,src=a,dur=duration,kind='original',group=item['id']))
            audio.append(dict(at=t,src=a,dur=duration,kind='original',group=item['id']))
            if item.get('caption'):
                labels = item['caption']
                if isinstance(labels,list):
                    if len(labels)!=len(originals[k]) or any(not isinstance(z,str) for z in labels):
                        raise ValueError('分段字幕请按原声段数逐段给出文字。')
                    captions(subs,t,t+duration,labels[i])
                elif not isinstance(labels,str):
                    raise ValueError('现场字幕请用文字或分段文字列表。')
                elif not i:
                    total = sum(end-start for _,start,end,_ in originals[k])
                    captions(subs,t,t+total,labels)
            elif item.get('kind','voice')!='reaction':
                for c,d,text in info['cues']:
                    if c>=b:
                        break
                    if d>a and min(d,b)-max(c,a) >= min(.24,(d-c)*.6):
                        captions(subs,t+max(0.,c-a),t+min(duration,d-a),text)
            t += duration
        return t
    t = insert(None,0.)
    for group,a,b in groups:
        if b-a<=.01:
            raise ValueError('配音片段太短，请核对时间。')
        audio.append(dict(at=t,src=a,dur=b-a,kind='voice',lines=[lines[i]['id'] for i in group]))
        start = t
        ids = []
        for j,i in enumerate(group):
            line = lines[i]
            k = line['id']
            ids.append(k)
            captions(subs,t+max(a,line['start'])-a,t+min(b,line['end'])-a,line['text'])
            if j+1<len(group) and picks[k]==picks[lines[i+1]['id']]:
                continue
            boundary = b if j+1==len(group) else (line['end']+lines[i+1]['start'])/2
            end = t+boundary-a
            picture_run(video,review,info,start,end,picks[k],ids)
            ids = []
            start = end
        t = insert(lines[group[-1]]['id'],t+b-a)
    for track in (video,audio):
        last = 0.
        for c in track:
            if abs(c['at']-last)>.0001 or c['dur']<=0:
                raise ValueError('声画存在空隙或重叠，请核对选择。')
            last += c['dur']
        if abs(last-t)>.0001:
            raise ValueError('画面和录音时长不同，请检查。')
    repeated = []
    used = {}
    for clip in video:
        if clip['kind']!='picture':
            continue
        k = clip['shot']
        if k in used:
            repeated.append(dict(lines=clip['lines'],shot=k,previous=used[k]))
        used[k] = clip['lines']
    return dict(duration=t,video=video,audio=audio,captions=clean_captions(subs),review=review,repeated=repeated)


def edit_rows(info,plan,with_titles):
    def seconds(t):
        return str(round(t,6))
    def span(c):
        start = round(c['at'],6)
        return ['--at',seconds(start),'--dur',seconds(round(c['at']+c['dur'],6)-start)]
    rows = []
    for c in plan['video']:
        rows.append(['add',info['film'],'--track','v1','--in',seconds(c['src']),*span(c),'volume=0'])
    for c in plan['audio']:
        key = 'voice' if c['kind']=='voice' else 'film'
        edge = min(c['dur']*.12,.006 if key=='voice' else .025)
        track = '口播' if key=='voice' else '现场原声'
        rows.append(['add',info[key],'--track',track,'--in',seconds(c['src']),*span(c),
                     'fade_in='+seconds(edge),'fade_out='+seconds(edge)])
    if with_titles:
        for c in plan['captions']:
            rows.append(['text',c['text'],*span(c),'bg_alpha=0'])
    return rows


def build(info,choices,args,ctx,save,cache):
    name = args.episode or ''
    if not args.plan and not re.fullmatch(r'[\w一-鿿][\w一-鿿 .（）()\-]{0,79}',name):
        raise ValueError('用 --episode 给新集起一个简单名称，或用 --plan 只生成排布表。')
    chosen,at,skipped = select(info,choices,args)
    picks = source_windows(info,choices,args,chosen,cache)
    if len(chosen)>5000:
        raise ValueError('旁白太多。请先按句整理时间表，长稿可分集。')
    edges = []
    groups = voice_spans(info,chosen,at,ctx,save,edges)
    originals = ambient_spans(info,at,ctx,save,edges)
    plan = arrange(info,groups,originals,picks)
    plan.update(edges=edges,skipped=skipped,source=info['key'])
    narration = sum(c['dur'] for c in plan['audio'] if c['kind']=='voice')
    if not args.keep and abs(narration-info['voice_duration'])>.00001:
        raise ValueError('配音没有完整保留，未写入。')
    rows = edit_rows(info,plan,args.captions)
    manifest = save('-layout.json',plan)
    files = [save(f'-clips-{i//400+1}.json',rows[i:i+400]) for i in range(0,len(rows),400)]
    details = [f"总长 {plan['duration']:.3f} 秒。录音保留 {narration:.3f} 秒，现场声 {len(at)} 组，"
               f"{len(plan['video'])} 段画面。排布与切口记录 {manifest}。"]
    if info.get('wave_warnings'):
        details.append('波形未核实，保留原定切点。'+' '.join(sorted(info['wave_warnings']))[:300])
    if skipped:
        details.append('未插入组号 '+str(skipped)+'。请说明原因。')
    if edges:
        n = sum(1 for s in edges if s['db'] is not None)
        details.append(f'确认波形低谷 {n}/{len(edges)} 处。'+
                       ('其余按词间或指定边界，需核对说话头尾。' if n<len(edges) else '仍须对照说话头尾。'))
    if plan['review']:
        details.append(f"{len(plan['review'])} 处画面长于所选范围，已在表中标明，请核对相邻镜头。")
    tracks = [('edit_voice_track','口播')]
    if at:
        tracks.append(('edit_original_track','现场原声'))
    if plan['repeated']:
        details.append(f"有 {len(plan['repeated'])} 处再次用到同一候选。请核对是有意回看还是需要换镜。")
    if args.plan or not all(ctx.get(k) for k in ['edit_new','edit_rows']+[t[0] for t in tracks]):
        names = '、'.join(t[1] for t in tracks)
        return '\n'.join(details+[f"仅生成排布表，未写入。按片源建新集并添加名为 {names} 的音频轨，"
                                 "再依次用 cut add 集名 --rows 文件。",*files]),0
    stop = ctx.get('stopping') or (lambda:False)
    if stop():
        return '已叫停，未新建集。',1
    result,code = ctx['edit_new'](name,info['film'])
    if code:
        return '\n'.join(details+['未建新集。'+result]),1
    details.append(result.partition('，四条空轨')[0].rstrip('。') + '。')
    for hand,title in tracks:
        result,code = ('已叫停。',1) if stop() else ctx[hand](name,files[0])
        if code:
            return '\n'.join(details+[f'新集 {name} 未能添加{title}轨，尚未排入片段。'+result,*files]),1
    for i,file in enumerate(files):
        result,code = ('已叫停。',1) if stop() else ctx['edit_rows'](name,file)
        if code:
            return '\n'.join(details+[f'新集 {name} 已写入 {i}/{len(files)} 批，尚未完成。'+result,
                                      '剩余清单请核实后依次用 cut add 集名 --rows 文件。',*files[i:]]),1
    ctx.get('emit',lambda *args,**kw:None)('evidence',command='edit',files=[manifest])
    return '\n'.join([f'已新建 {name} 并排好时间线。',*details,
                      f'请核实人物、动作、切口及声音，再用 cut export "{name}" 导出。']),0
