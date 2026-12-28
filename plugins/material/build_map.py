"""用实际片段映射录音时间。起点属于右段，终点属于左段。"""
import json
import math

from . import collate, convert, sheet, word_break

EPS = .0011  # 单子把入点和长度分别舍入到毫秒


def interval(a, b):
    return [round(a, 3), round(b, 3)]


def pieces(spans, a, b):
    result = []
    for n, (lo, hi, at, speed) in enumerate(spans, 1):
        left, right = max(lo, a), min(hi, b)
        if right - left > EPS:
            result.append((n, left, right, at + (left-lo)/speed, at + (right-lo)/speed))
    return result


def map_rows(rows, by, labels, starts, ends, spans):
    result, errors, warnings = {}, [], []
    latest = 0
    for n, (a, b, at, speed) in enumerate(spans, 1):
        if at < latest - EPS:
            errors.append(f'口播第 {n} 段从 {at:.3f} 秒起，和前段重叠，应从 {latest:.3f} 秒或以后开始。')
        latest = max(latest, at + (b-a)/speed)
    for i in sorted(by):
        e = by[i]
        a, b = starts[i], ends[i]
        original = rows[i].get('text', '')
        note = f'表第 {e["line"]} 行，第 {labels[i]} 句「{original}」原录音 {a:g} 到 {b:g} 秒'
        rec = result[i] = dict(句=labels[i], 行=e['line'], 原文=original, 保留=e['keep'],
                               原录音=interval(a, b), 修订=e['text'], 配图=e['pic'], 片段=[], 逐词=[])
        if not e['keep']:
            continue
        parts = pieces(spans, a, b)
        rec['片段'] = [dict(段=n, 来源=interval(l, r), 成片=interval(x, y)) for n,l,r,x,y in parts]
        problems = []
        if 'caption_row' in e:
            rec['字幕接续'] = labels[e['caption_row']]
        elif not e['text'].strip(sheet.TAIL_PUNCT):
            problems.append('字幕缺口，请填字幕格')
        if not parts:
            problems.append('整句丢失，未放在时间线上')
        elif any(v[1] < u[2]-EPS for u,v in zip(parts, parts[1:])):
            problems.append('录音重复或倒序，无法唯一定位')
        else:
            rec['成片'] = interval(parts[0][3], parts[-1][4])
            words = []
            for word in rows[i].get('words') or []:
                try:
                    l, r = float(word['s']), float(word['e'])
                    text = str(word['w'])
                except (TypeError, KeyError, ValueError):
                    continue
                if math.isfinite(l) and math.isfinite(r) and r > l and min(r,b)-max(l,a) > EPS and collate.norm(text):
                    words.append((max(l,a), min(r,b), text))
            for l,r,text in words:
                hits = pieces([spans[p[0]-1] for p in parts], l, r)
                if abs(sum(h[2]-h[1] for h in hits) - (r-l)) > EPS:
                    problems.append(f'丢失或切进「{text}」({l:g} 到 {r:g} 秒)')
                elif hits:
                    rec['逐词'].append(dict(词=text, 来源=interval(l,r), 成片=interval(hits[0][3],hits[-1][4])))
            if not words:
                warnings.append(note + '未核，缺逐词时间。')
                if sum(p[2]-p[1] for p in parts) < b-a-EPS:
                    problems.append('保留范围不全，缺逐词时间')
        if problems:
            rec['问题'] = problems
            errors.append(note + '，' + '，'.join(problems) + '。')
    return result, errors, warnings


def caption_groups(records):
    """只合并字幕的计时输入，来源、画面、声音仍逐截列出。"""
    captions, owners = {}, {}
    for i, rec in records.items():
        if '成片' not in rec:
            continue
        if '字幕接续' in rec:
            first = owners.get(rec['字幕接续'])
            if first is not None:
                first['成片'][1] = rec['成片'][1]
                first['逐词'].extend(rec['逐词'])
        elif rec['修订'].strip(sheet.TAIL_PUNCT):
            owners[rec['句']] = captions[i] = dict(rec, 成片=rec['成片'][:], 逐词=rec['逐词'][:])
    return captions


def report(folder, ep, shown, records, errors, warnings, put, cuts):
    path = folder / '来源映射.json'
    previous = {}
    if path.is_file() and not convert.linked(path) and path.stat().st_size < 32 << 20:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if data['集'] == ep and data['来源'] == shown:
                previous = {row['句']: row for row in data['句子']}
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            warnings.append('未核，上次的来源映射读不出来。')
    current = {r['句']: r for r in records.values()}
    changed = [k for k in dict.fromkeys([*current, *previous]) if previous and previous.get(k) != current.get(k)]
    if errors:
        path = folder / '待确认.json'
    doc = dict(切入词内=cuts, 集=ep, 来源=shown, 句子=list(records.values()), 变动=changed, 待确认=errors, 未核=warnings)
    put(path, json.dumps(doc, ensure_ascii=False, indent=2))
    return (f'与上次相比变动 {len(changed)} 句' + ('，第 ' + '、'.join(changed) + ' 句' if changed else '') + '。'
            if previous else '首次生成来源映射。')


def timeline(work, ep):
    import re
    if not re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]{1,80}', ep) or ep.startswith('-'):
        raise sheet.Bad('集名不能带路径或以短横线开头。请写 cut new 时用的集名。')
    rel = f'时间线/{ep}.json'
    if sheet._linked(work, rel):
        raise sheet.Bad('未核，时间线不能经过链接。请用项目内的时间线。')
    if not (work / rel).is_file():
        raise sheet.Bad(f'找不到 {rel}。先运行 cut new "{ep}"。')
    try:
        doc = json.loads((work / rel).read_text(encoding='utf8'))
        if isinstance(doc['tracks'], list) and all(isinstance(t, dict) and isinstance(t.get('clips', []), list)
                                                  and all(isinstance(c, dict) for c in t.get('clips', []))
                                                  for t in doc['tracks']):
            return doc['tracks']
    except (ValueError, OSError, KeyError, TypeError, RecursionError):
        pass
    raise sheet.Bad(f'未核，{rel} 轨道读不出来。请用 cut show "{ep}" 查看时间线。')


def packed(tracks, track, lines, work, shown):
    available = [t.get('id') for t in tracks if t.get('kind') == 'audio' and not t.get('clips')
                 and not t.get('locked') and sheet.sync.audible(t) and t.get('id')]
    if track not in available or any(ch in track for ch in '\t\r\n'):
        raise sheet.Bad(f'要放到空的、未锁定的声音轨。可用轨号为 {"、".join(available) or "无，请先用 cut track 集名 add audio"}。')
    if any(sheet.same_voice(work, c.get('media'), shown) for t in tracks if t.get('kind') == 'audio' and sheet.sync.audible(t, track=True)   # 隐藏的声音轨照样出声
           for c in t.get('clips', []) if sheet.sync.audible(c)):
        raise sheet.Bad('已有这份口播。请去掉 --put，按现有口播重算，避免重复放置。')
    spans, at = [], 0.0
    for k in range(1, len(lines)):
        if k > 1:
            media, inn, dur, *_ = lines[k].split('\t')
            if inn:
                spans.append((float(inn), float(inn)+float(dur), at, 1.0))
            at += float(dur)
        lines[k] += '\t' + ('轨' if k == 1 else track)
    return spans


def active(tracks, kind):
    return [t for t in tracks if t.get('kind') == kind and t.get('clips')
            and not t.get('hidden') and t.get('visible') is not False]


def ranges(track):
    out = []
    for c in track.get('clips', []):
        if c.get('hidden') or c.get('visible') is False:
            continue
        try:
            a, length = float(c['start']), float(c['duration'])
            if not (a >= 0 and length > 0 and math.isfinite(a+length)):
                raise ValueError
        except (TypeError, ValueError, KeyError):
            raise sheet.Bad(f'未核，轨 {track.get("id")} 的片段 {c.get("id")} 起止无效，请检查时间线。')
        out.append((a, a+length, c))
    return sorted(out, key=lambda x: x[0])


def compare(records, tracks, rows, spans, errors, warnings):
    """按字幕文字找句子，允许一句分多条或一条跨多句。相同文字用声音位置消歧。"""
    text_tracks = active(tracks, 'text')
    subs = [t for t in text_tracks if '字幕' in str(t.get('name') or '') or t.get('id') == 't1']
    cues = ranges(subs[0]) if len(subs) == 1 else []
    if not cues:
        warnings.append('未核，未找到唯一的已放字幕轨。请先放字幕再重算。')
    raw, index = [], []
    for k, (_, _, c) in enumerate(cues):
        text = collate.norm(str(c.get('text') or ''))
        raw.append(text)
        index.extend([k]*len(text))
    body = ''.join(raw)
    cursor = 0
    ordered = sorted(records.items(), key=lambda item: item[1].get('成片', [math.inf])[0])
    cuts = sheet.inside([(0,0,a,b) for a,b,_,_ in spans], rows)
    for n,edge,(a,b) in cuts:
        start,end,at,speed = spans[n-1]
        t = at if edge == '入点' else at+(end-start)/speed
        warnings.append(f'未核，第 {n} 段{edge}在成片 {t:.3f} 秒，切入原录音 {a:g} 到 {b:g} 秒的词，请核对词的起止时间。')
    for i, rec in ordered:
        label = f'表第 {rec["行"]} 行，第 {rec["句"]} 句「{rec["原文"]}」'
        rec['剪前'] = interval(float(rows[i]['start']), float(rows[i]['end']))
        if not rec['保留']:
            a,b = rec['原录音']
            hits = pieces(spans,a,b)
            if any(r-l > .02 for _,l,r,_,_ in hits):
                rec['删句仍在'] = [interval(x,y) for _,_,_,x,y in hits]
                warnings.append(f'未核，{label}已标删，时间线仍有 {rec["删句仍在"]} 秒，请核对是否接入邻句。')
            continue
        if not cues or '成片' not in rec:
            continue
        text = collate.norm(rec['修订'])
        if not text:
            continue
        start, end = rec['成片']
        pos = body.find(text, cursor)
        options = []
        while pos >= 0:
            a,b = cues[index[pos]][0], cues[index[pos+len(text)-1]][1]
            options.append((abs(start-a)+abs(end-b),pos,a,b))
            if a > end:
                break
            pos = body.find(text, pos+1)
        options.sort()
        if not options:
            rec['字幕缺口'] = rec['成片']
            warnings.append(f'未核，{label}在现有字幕轨有缺口或文字不同（{start:g} 到 {end:g} 秒），请核对新字幕。')
        elif len(options)>1 and abs(options[0][0]-options[1][0]) < EPS:
            errors.append(f'{label}在字幕轨上有两处等距匹配，请删去重复字幕后重算。')
        else:
            _,pos,a,b = options[0]
            rec['已放字幕'] = interval(a,b)
            cursor = pos+len(text)
    return [dict(段=n, 刀口=edge, 原词=interval(a,b)) for n,edge,(a,b) in cuts]


def offsets(records, tracks, shots, cues, warnings):
    videos = active(tracks, 'video')
    main = [t for t in videos if t.get('id') == 'v1' or t.get('main')]
    selected = main or videos
    frames = ranges(selected[0]) if len(selected) == 1 else []
    if not frames:
        warnings.append('未核，缺唯一的已放主画面轨。')
    for rec in records.values():
        if '成片' not in rec:
            continue
        a,b = rec['成片']
        words = rec['逐词']
        voice = [words[0]['成片'][0], words[-1]['成片'][1]] if words else None
        rec['声音'] = voice
        rec['新字幕'] = [[x,y,text] for x,y,text in cues if x < b-EPS and y > a+EPS]
        expected = [(x,y,name,where) for x,y,name,where in shots if x < b-EPS and y > a+EPS]
        rec['画面单'] = [list(x) for x in expected]
        matched, reasons = [], []
        if expected:
            for x,y,name,where in expected:
                candidates = [(abs(u-x),u,v) for u,v,c in frames if str(c.get('media','')).replace('\\','/') == name]
                candidates.sort()
                if candidates and (len(candidates)==1 or candidates[1][0]-candidates[0][0] > EPS):
                    _,u,v = candidates[0]
                    matched.append((u,v))
                    # 共用一张图时，只比较计划换图的那一刻。第一张从零起，停顿期间可以一直留着。
                    if where == rec['句'] and abs(u-x) > EPS:
                        reasons.append(f'画面切点相对计划偏差 {u-x:+.3f} 秒')
                elif frames:
                    reasons.append(f'未找到唯一画面「{name}」')
        else:
            matched = [(u,v) for u,v,_ in frames if v>a+EPS and u<b-EPS]
        picture = interval(matched[0][0], matched[-1][1]) if matched and (not expected or len(matched)==len(expected)) else None
        if frames:
            cursor, gaps = a, []
            for u, v in sorted(matched):
                if v <= a or u >= b:
                    continue
                if u > cursor + EPS:
                    gaps.append(interval(cursor, u))
                cursor = max(cursor, v)
            if cursor < b - EPS:
                gaps.append(interval(cursor, b))
            if gaps:
                rec['画面空档'] = gaps
                reasons.append('画面未覆盖整句，缺少' + '、'.join(f'{x:g} 到 {y:g} 秒' for x,y in gaps))
                if any(a < x and y < b for x,y in gaps):
                    picture = None
        rec['已放画面'] = picture
        if not voice:
            reasons.append('句内词边界未知')
        for name,span in [('字幕',rec.get('已放字幕')),('画面',picture)]:
            delta = interval(span[0]-voice[0],span[1]-voice[1]) if span and voice else None
            rec[name+'偏差'] = delta
            if not delta:
                continue
            if name == '字幕' and max(map(abs,delta)) > EPS:
                reasons.append(f'字幕相对声音起止偏差 {delta[0]:+.3f}、{delta[1]:+.3f} 秒')
            if name == '画面' and (delta[0] > EPS or delta[1] < -EPS):
                reasons.append('画面未覆盖整句')
        rec['原因'] = reasons
        if reasons:
            warnings.append(f'未核，表第 {rec["行"]} 行，第 {rec["句"]} 句「{rec["修订"]}」' + '，'.join(reasons) + '。')


def timed_cues(rec, limit, warnings, errors):
    text = rec['修订'].strip(sheet.TAIL_PUNCT)
    words = rec['逐词']
    label = f'表第 {rec["行"]} 行「{text}」'
    positions = [i for i,c in enumerate(text) if c.isalnum()] + [len(text)]
    if not words or collate.norm(''.join(w['词'] for w in words)) != collate.norm(text):
        why = f'与逐词内容「{"".join(w["词"] for w in words)}」不同' if words else '缺逐词时间'
        warnings.append(f'未核，{label}{why}，这段按字数折行。')
        parts = sheet.pieces(text, limit)
        a,b = rec['成片']
        step = (b-a)/sum(map(len,parts))
        out = []
        for part in parts:
            end = a + step*len(part)
            out.append((a,end,part))
            a = end
        return out
    groups = list(word_break.groups([w['词'] for w in words]))
    if any(not ok for _,_,ok in groups):
        warnings.append(f'未核，{label}按字给时间，系统词界不可用，折行可能拆词。')
    words = [dict(词=''.join(w['词'] for w in words[i:j]), 成片=[words[i]['成片'][0],words[j-1]['成片'][1]])
             for i,j,_ in groups]
    edges, n = [0], 0
    for w in words:
        n += sum(c.isalnum() for c in w['词'])
        edges.append(positions[n])
    # 每个候选行只含完整的词。先求最少行数，再让各行接近等长，优先在标点和停顿处断。
    best = {len(words): (0, 0, None)}
    for i in range(len(words)-1, -1, -1):
        for j in range(i+1, len(words)+1):
            line = text[edges[i]:edges[j]].strip(sheet.TAIL_PUNCT)
            if len(line) > limit:
                break
            if j not in best:
                continue
            k = edges[j]
            if j < len(words) and all(c.isascii() and c.isalnum() for c in text[k-1:k+1]):
                continue
            pause = words[j]['成片'][0]-words[j-1]['成片'][1] if j < len(words) else 0
            score = (best[j][0]+1, best[j][1]+(limit-len(line))**2 -
                     (limit if text[k-1] in sheet.TAIL_PUNCT or pause > .18 else 0), j)
            if i not in best or score < best[i]:
                best[i] = score
    if 0 not in best:
        errors.append(f'{label}有整词超过 {limit} 字，请增大 --chars（4 到 60）或核对逐词表。')
        return []
    out, i = [], 0
    while i < len(words):
        j = best[i][2]
        out.append((words[i]['成片'][0],words[j-1]['成片'][1],text[edges[i]:edges[j]].strip(sheet.TAIL_PUNCT)))
        i = j
    return out
