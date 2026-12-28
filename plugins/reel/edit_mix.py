"""Compile source selections to ordinary, editable clips. Do not cut at every caption."""
import bisect
import json
import math
import re

from . import edit_brief, edit_frames, edit_source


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
    edges = {i for sub in groups for i in (sub[0],sub[-1]+1)}-{0,len(lines)}
    places = [z for z in info.get('unclear') or () if any(z['after']<=lines[i-1]['id'] and (not z['before'] or lines[i]['id']<=z['before']) for i in edges)]
    if places:   # a cut here could take a word away from the line it belongs to
        raise ValueError(f'有 {len(places)} 处分不清那几个字是哪一段的，旁边不能删句，也不能插原声：'+'；'.join(map(edit_source.doubt,places[:12]))+
                         '。请把这几段和前后各一段连着留下，挨着它的原声组先写 skip。建好集以后对照逐词时间核实，再用 cut 切或插。')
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


def source_windows(info,choices,a,chosen,cache,sample=None):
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
        around(info,result,chosen,cache,sample)
        return result
    with cache() as db:
        shots = edit_frames.scenes(db,info['duration'])
    result = {}
    wanted = set(keys)
    wrong = []
    for p in choices['p']:
        if not isinstance(p,list) or not 2<=len(p)<=16 or any(type(n) is not int for n in p):
            wrong.append(f'选镜每项为 [录音行号,镜号,可选次镜号]，这一项不对：{str(p)[:80]}')
            continue
        k,*seq = p
        lost = [n for n in seq if n not in shots]
        if k not in wanted or k in result:
            wrong.append(f'第 {k} 行'+('写了两次' if k in result else '不在保留的录音里'))
        elif lost:
            wrong.append(f"第 {k} 行的镜号 {'、'.join(map(str,lost))} 不存在")
        else:
            result[k] = [(n,*shots[n]) for n in dict.fromkeys(seq)]
    left = sorted(wanted-set(result)-{p[0] for p in choices['p'] if isinstance(p,list) and p and type(p[0]) is int})
    if wrong and left:
        wrong.append('这些录音行还没选画面 '+str(left[:25]))
    if wrong:
        raise ValueError(f'选镜有 {len(wrong)} 处要改，别的行可以照旧。'+'；'.join(wrong[:60])+'。镜号只用选镜单上列出的。')
    if set(result)!=wanted:
        raise ValueError('这些录音行还没选画面，请给 --use 或选镜表。'+str(sorted(wanted-set(result))[:25]))
    around(info,result,chosen,cache,sample)
    return result


REACH = 6.       # how far past a chosen range a long line may pull its picture


def around(info,picks,chosen,cache,sample=None):
    """Read what lies next to the chosen pictures. Long lines may reach further than that: `reach` is as far as `place` can go."""
    lines = info['lines']
    last,spans,reach = len(lines)-1,set(),set()
    for n,i in enumerate(chosen):
        j = n
        while j+1<len(chosen) and picks[lines[chosen[j+1]]['id']]==picks[lines[i]['id']]:
            j += 1
        k = chosen[j]
        most = sum((lines[x+1]['start'] if x<last else info['voice_duration'])-(lines[x-1]['end'] if x else 0.) for x in chosen[n:j+1])
        for _,a,b in picks[lines[i]['id']]:
            spans.add((max(0.,a-REACH),min(info['duration'],b+REACH)))
            reach.add((max(0.,a-max(REACH,most)),min(info['duration'],b+max(REACH,most))))
    info['reach'] = sorted(reach)
    look(info,sorted(spans),cache,sample)


def look(info,spans,cache,sample=None):
    """What is known of the film, for `place`: the cuts, the black stretches, what was never looked at and where there is no picture any more.
    `sample` reads `spans` first; `late` counts what there was no time for, `unread` lists what would not open or is slower than a whole round."""
    info['late'],info['unread'] = sample(spans) if sample else (0,[])
    with cache() as db:
        info.update(cuts=edit_frames.cuts(db),dark=edit_frames.dark(db,sorted({*info['reach'],*spans})),
                    unseen=edit_frames.unseen(db,info['duration']),ended=edit_frames.ended(db,info['duration']))


def captions(rows,at,end,text):
    text = re.sub(r'\s+',' ',str(text)).strip()
    text = re.sub(r'^-\s+(?!\d)', '', text).replace('=','＝')
    if not text or end-at<.08:
        return
    n = max(1,math.ceil(len(text)/21))
    n = min(n,max(1,int((end-at)/.7)),30)
    for i in range(n):
        a,b = round(len(text)*i/n),round(len(text)*(i+1)/n)
        start,stop = at+(end-at)*a/len(text),at+(end-at)*b/len(text)
        words = text[a:b].strip()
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


SLIVER = .5      # 一段画面的头尾带进别的镜头，短于这个就是闪一下
JUMP = 2.        # 同一个镜头里只跳过这么一点，看着像卡了一下


def black(dark,a,b):
    return sum(max(0.,min(b,y)-max(a,x)) for x,y in dark)


def place(info,lo,hi,dur,follow=None,cue=False):
    """Where in the source a picture of `dur` seconds starts, for the chosen range lo..hi: near the middle, but not where a few frames of the
    neighbouring shot would flash at its head or tail. A cut lies up to one sample before the recorded time, so a spot is judged first by the least the
    neighbour could show and then by the most: where a short shot leaves no safe spot, the milder one still wins. `follow` is where the picture
    before it stopped: inside the same take the next one goes on from there instead of skipping a moment. A range given by subtitle number (`cue`)
    that is long enough is never left: beside it are lines nobody chose."""
    hi = min(hi,info['duration'])
    last = max(0.,info['duration']-dur)
    middle = max(0.,min(last,(lo+hi-dur)*.5))
    marks,dark,unseen = info.get('cuts') or (),[*(info.get('dark') or ()),*(info.get('ended') or ())],info.get('unseen') or ()
    if not marks and not dark and not unseen:
        return middle
    room = 1/edit_frames.RATE

    def crossed(s):
        return marks[bisect.bisect_right(marks,s+.001):bisect.bisect_left(marks,s+dur+room-.001)]

    def flashes(s):
        e = s+dur
        near = crossed(s)
        return (round(black(dark,s,e),4),   # in this order, never added up: known black, never looked at, a flash
                round(black(unseen,s,e),4),
                sum(c-s<SLIVER for c in near)+sum(e-(c-room)<SLIVER for c in near),
                sum(c-room-s<SLIVER for c in near)+sum(e-c<SLIVER for c in near))

    def kept(s):
        return min(hi,s+dur)-max(lo,s)
    enough = min(dur,hi-lo)*.5
    inside = cue and dur<=hi-lo+.000001
    low,high = (lo,max(lo,hi-dur)) if inside else (max(0.,lo-dur),min(last,hi))
    first,final = math.ceil(low*24),math.floor(high*24)
    def pick(spots):
        return min((x for x in spots if low<=x<=high and (inside or kept(x)>=enough)),key=lambda s:(flashes(s),abs(s-middle)),default=middle)
    best = pick([middle,*(x/24 for x in range(first,final+1,max(1,(final-first)//2000)))])
    if any(flashes(best)[:2]):   # a clean spot, if there is one, touches the edge of what has to be kept out or of the range itself
        best = pick([best,low,high,lo,hi-dur,*(t for x,y in (*dark,*unseen) for t in (y,x-dur))])
    if follow is not None and 0<abs(best-follow)<JUMP and follow<=last and (not inside or low<=follow<=high) and kept(follow)>=kept(best)-.035 and len(crossed(follow))<=len(crossed(best)) and all(
            x<=y for x,y in zip(flashes(follow),flashes(best))):
        a,b = sorted((best,follow))
        if bisect.bisect_right(marks,a+.001)==bisect.bisect_left(marks,b+room-.001):
            return follow
    return best


def audit(info,plan):
    """Every stretch of film the finished plan really uses, against what is known of it. Nothing is left unsaid."""
    for c in plan['video']:
        a,b = c['src'],c['src']+c['dur']
        for what,key in (('black','dark'),('unseen','unseen'),('ended','ended')):
            for x,y in info.get(key) or ():
                if min(b,y)-max(a,x)>.0001:
                    plan['review'].append({what:[round(max(a,x),4),round(min(b,y),4)],'at':round(c['at'],2),
                                           **(dict(lines=c['lines'],shot=c['shot']) if c['kind']=='picture' else dict(group=c['group']))})


def told(plan,what):
    """'第 7、9 行（原片 24.00 到 25.00 秒）' for each stretch found by `audit`."""
    return '、'.join((f"第 {'、'.join(map(str,r['lines'][:8]))} 行" if 'lines' in r else f"第 {r['group']} 组原声")+
                    f"（原片 {math.floor(r[what][0]*100)/100:.2f} 到 {math.ceil(r[what][1]*100)/100:.2f} 秒，时间线 {r['at']:.1f} 秒起）" for r in plan['review'] if what in r)


def takes(info,selection):
    """Neighbouring numbers cut out of one long take are one picture: cropping each to its middle would skip a moment inside the take."""
    marks,out = info.get('cuts') or (),[]
    for k,lo,hi in selection:
        i = bisect.bisect_left(marks,lo-.001)
        if marks and out and abs(out[-1][2]-lo)<.001 and not (i<len(marks) and abs(marks[i]-lo)<.001):
            out[-1] = (out[-1][0],out[-1][1],hi)
        else:
            out.append((k,lo,hi))
    return out


def picture_run(out,review,info,start,end,selection,lines):
    length = end-start
    if length <= .001:
        raise ValueError('相邻画面的录音时间重叠，请检查时间表。')
    parts = takes(info,selection)[:max(1,int(length/.60))]
    whole = sum(b-a for _,a,b in parts)
    while len(parts)>1 and min(b-a for _,a,b in parts)*length<SLIVER*whole:   # its share would be gone before anyone sees it
        parts.remove(min(parts,key=lambda p:p[2]-p[1]))
        whole = sum(b-a for _,a,b in parts)
    # Apportion by available footage, keeping a long cut intact when short lines use the same shot.
    t = start
    for i,(k,lo,hi) in enumerate(parts):
        stop = end if i==len(parts)-1 else t+length*(hi-lo)/whole
        dur = stop-t
        if dur>hi-lo+.035:
            review.append(dict(lines=lines,shot=k,extra=round(dur-hi+lo,3)))
        if dur>info['duration']+.001:
            raise ValueError('所选画面比要铺的声音短，请给长句分配多个镜头。')
        before = out[-1] if out and out[-1]['kind']=='picture' else None
        source = place(info,lo,hi,dur,before and before['src']+before['dur'],isinstance(k,str) and '..' not in k)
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
            if not line.get('unclear'):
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
    rows = [['track','add','audio','--name',name] for name,kind in (('口播','voice'),('现场原声','original')) if any(c['kind']==kind for c in plan['audio'])]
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


def asked(info,plan,picks,chosen,at):
    """What this episode was meant to hold, for the check that follows."""
    range_of = {k:(lo,hi) for rows in picks.values() for k,lo,hi in rows}
    put = {}
    for c in plan['audio']:
        if c['kind']=='original':
            put.setdefault(c['group'],[]).append(round(c['at'],4))
    sounds = [[round(a,4),round(b,4),row['id'],'fixed' if row.get('times') else row.get('kind','voice'),t] for row,spans in at.values() for (a,b),t in zip(spans,put[row['id']])]
    return dict(lines=[info['lines'][i]['id'] for i in chosen],sounds=sounds,
                pictures=[dict(at=round(c['at'],4),src=round(c['src'],4),lines=c['lines'],lo=range_of[c['shot']][0],hi=range_of[c['shot']][1],
                               exact=isinstance(c['shot'],str) and '..' not in c['shot']) for c in plan['video'] if c['kind']=='picture'])


def build(info,choices,args,ctx,save,cache,sample=None,verify=None):
    name = args.episode or ''
    if not args.plan and not re.fullmatch(r'[\w一-鿿][\w一-鿿 .（）()\-]{0,79}',name):
        raise ValueError('用 --episode 给新集起一个简单名称，或用 --plan 只生成排布表。')
    chosen,at,skipped = select(info,choices,args)
    picks = source_windows(info,choices,args,chosen,cache,sample)
    if len(chosen)>5000:
        raise ValueError('旁白太多。请先按句整理时间表，长稿可分集。')
    edges = []
    groups = voice_spans(info,chosen,at,ctx,save,edges)
    originals = ambient_spans(info,at,ctx,save,edges)
    plan = arrange(info,groups,originals,picks)
    used = sorted({(c['src'],c['src']+c['dur']) for c in plan['video']})
    if sample and not info['late'] and any(black(info['unseen'],a,b)>.0001 for a,b in used):   # it reached further than what was read: read that too, once
        look(info,used,cache,sample)
        plan = arrange(info,groups,originals,picks)
    audit(info,plan)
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
    longer = [r for r in plan['review'] if 'extra' in r]
    if longer:
        worst = sorted(longer,key=lambda r:-r['extra'])[:12]
        details.append(f"{len(longer)} 处画面长于所选范围，多出来的用了相邻的画面。多得最厉害的："+
                       '、'.join(f"第 {r['lines'][0]} 行多 {r['extra']:.1f} 秒" for r in worst)+'。这几行请多选一两个镜头。')
    if info.get('unread'):
        details.append('原片 '+'、'.join(f'{a:.0f} 到 {b:.0f} 秒' for a,b in info['unread'])+' 读不出来或读得太慢，没查这里有没有黑场和换镜。')
    if info.get('late'):
        details.append(f"还有 {info['late']} 处选中的画面没来得及看前后有没有黑场和换镜，原样再跑一次会接着看。")
    if any('black' in r for r in plan['review']):
        details.append('这些画面里有黑场，请换画面：'+told(plan,'black')+'。')
    if any('ended' in r for r in plan['review']):
        details.append('这些画面用到了片源没有画面的地方，请换画面：'+told(plan,'ended')+'。')
    blind = sorted((math.floor(r['unseen'][0]),math.ceil(r['unseen'][1])) for r in plan['review'] if 'unseen' in r)
    if blind:
        merged = []
        for a,b in blind:
            if merged and a<=merged[-1][1]:
                merged[-1][1] = max(b,merged[-1][1])
            else:
                merged.append([a,b])
        details.append('这些画面没查过有没有黑场，照放了，请看一眼：'+told(plan,'unseen')+'。要补查就先跑 '+
                       '；'.join(f"reel edit index {info['key']} --from {a} --to {b} --seconds 60" for a,b in merged)+'，再重新 build。')
    places = [z for z in info.get('unclear') or () if set(z['ids'])&{info['lines'][i]['id'] for i in chosen}]
    if places:
        details.append(('这几段的字幕没写，' if args.captions else '这几段')+'分不清念没念，请对照逐词时间核清再补：'+'；'.join(map(edit_source.doubt,places))+'。')
    if plan['repeated']:
        details.append(f"有 {len(plan['repeated'])} 处再次用到同一候选。请核对是有意回看还是需要换镜。")
    if args.plan or not all(ctx.get(k) for k in ('edit_new','edit_rows')):
        return '\n'.join(details+['仅生成排布表，未写入。按片源建新集，再依次用 cut add 集名 --rows 文件，声音轨在第一份里加。',*files]),0
    stop = ctx.get('stopping') or (lambda:False)
    if stop():
        return '已叫停，未新建集。',1
    if info.get('late'):   # an episode built now could keep a black stretch nobody has looked at, and the same command would then find the name taken
        return f"选中的画面还有 {info['late']} 处没来得及看前后有没有黑场和换镜，先没建集。原样再跑一次会接着看，看完就建。",1
    result,code = ctx['edit_new'](name,info['film'])
    if code:
        return '\n'.join(details+['未建新集。'+result]),1
    details.append(result.partition('，四条空轨')[0].rstrip('。') + '。')
    for i,file in enumerate(files):
        result,code = ('已叫停。',1) if stop() else ctx['edit_rows'](name,file)
        if code:
            return '\n'.join(details+[f'新集 {name} 已写入 {i}/{len(files)} 批，尚未完成。'+result,
                                      '剩余清单请核实后依次用 cut add 集名 --rows 文件。',*files[i:]]),1
    ctx.get('emit',lambda *args,**kw:None)('evidence',command='edit',files=[manifest])
    if verify:
        try:
            text,whole = verify(asked(info,plan,picks,chosen,at))
            if whole:      # every picture has now been read, what the samples said about black no longer matters
                details = [x for x in details if not x.startswith(('这些画面里有黑场','这些画面用到了片源没有画面','这些画面没查过'))]
        except Exception as error:   # the episode is there. Say that nobody looked at it
            text = f'核对没做成（{type(error).__name__}），画面、切口和字幕都没查。跑 reel edit check {info["key"]} --episode "{name}" 再核。'
        details.append(text)
    return '\n'.join([f'已新建 {name} 并排好时间线。',*details,
                      f'请核实人物、动作、切口及声音，再用 cut export "{name}" 导出。']),0
