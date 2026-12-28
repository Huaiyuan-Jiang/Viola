"""放上去的画面自己带着原声，又被解说盖着：回话里说一句哪几段一起响、要静用哪条命令。这里只说，不改音量，要静由成员或用户定；
reel edit build 自己建的集，画面一放上去就是静的。没静掉、交片时还一起响的，由 under_voice 退回，reel edit check 也会列。
这里另管一句：reel edit check 核过以后时间线又改了，出片时提醒再核。"""
import hashlib
import json

SHORT = .3        # 一起响不到这么久的不提


def heard(doc, t, c):
    """这个片段在时间线上听得见的时段。音量关键帧压到 0 的那几段不算。"""
    from . import ops
    if not ops.audible(doc, t, c):
        return []
    a, d = c['start'], c['duration']
    keys = sorted((float(k[0]), float(k[1])) for k in (c.get('keys') or {}).get('volume') or ())
    if not keys:
        return [(a, a + d)]
    keys = [(min(0., keys[0][0]), keys[0][1]), *keys, (max(d, keys[-1][0]), keys[-1][1])]
    return [(a + max(0., x), a + min(d, y)) for (x, v), (y, w) in zip(keys, keys[1:]) if (v > 0 or w > 0) and min(d, y) > max(0., x)]


def join(spans, gap):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(b, out[-1][1])
        else:
            out.append([a, b])
    return out


def together(doc, ids=None):
    """[(片段, 轨, 从第几秒, 到第几秒)]：原片自己的声音和说话声一起响的地方，没人写过音量的才算。ids 是这一步新放的片段，只说和它们有关的。"""
    from . import ops
    from .under_voice import original
    tracks = [t for t in doc.get('tracks') or () if isinstance(t, dict) and isinstance(t.get('clips'), list)]
    voice = [t for t in tracks if t.get('kind') != 'text' and not t.get('main') and ops.VOICE.search(str(t.get('name') or '')) and not ops.MUSIC.search(str(t.get('name') or ''))]
    said = [(a, b, c.get('id')) for t in voice for c in t['clips'] for a, b in heard(doc, t, c)]
    out = []
    for t in tracks:
        if any(t is v for v in voice):
            continue
        for c in t['clips']:
            if 'volume' in c or (c.get('keys') or {}).get('volume') or not original(doc, t, c):
                continue
            a, b = c['start'], c['start'] + c['duration']
            over = [(max(a, x), min(b, y)) for x, y, i in said if min(b, y) > max(a, x) and (ids is None or c.get('id') in ids or i in ids)]
            spans = join(over, 0)
            if sum(y - x for x, y in spans) >= SHORT:
                out.extend((c, t, x, y) for x, y in spans)
    return sorted(out, key=lambda r: r[2])


def told(name, rows):
    if not rows:
        return ''
    covered = {}
    for c, _, a, b in rows:
        covered[c['id']] = covered.get(c['id'], 0) + b - a
    whole = list(dict.fromkeys(c['id'] for c, _, _, _ in rows if covered[c['id']] > c['duration'] - SHORT))
    part = list(dict.fromkeys(t['id'] for c, t, a, b in rows if c['id'] not in whole))
    where = '、'.join(f'{c["id"]}（{a:.1f} 到 {b:.1f} 秒）' for c, _, a, b in rows[:8]) + (f' 等 {len(rows)} 段' if len(rows) > 8 else '')
    how = ([f'整段都盖着的：cut set "{name}" {whole[0]} volume=0' + ('，别的几段同样写' if len(whole) > 1 else '')] if whole else []) + (
        [f'只盖住一部分的：cut duck "{name}" {part[0]} --db -60，只静解说开口的那几秒'] if part else [])
    return f'\n原片自己的声音和解说一起响：{where}。没有替你改。解说盖着时原声一般要静掉，用户点名要一起听的才留。{"；".join(how)}。'


def written(c):
    """人写过的音量，没写过回空。"""
    return '一串音量关键帧' if (c.get('keys') or {}).get('volume') else f'{float(c["volume"]):g}' if 'volume' in c else ''


def reset(name, before, after, lanes):
    """照单子换轨以后，原来写过音量、换上来的没有照写的段，一段段说清楚。先找同一素材同一处，找不到就看同一个位置。"""
    rows = []
    for t in before.get('tracks') or ():
        now = next((x['clips'] for x in after['tracks'] if x['id'] == t.get('id')), []) if t.get('id') in lanes else []
        for c in t['clips'] if now else ():
            was = written(c)
            if not was:
                continue
            a, i, d = c['start'], c.get('in') or 0., c['duration']
            same = [n for n in now if n.get('media') == c.get('media') and min(i+d, (n.get('in') or 0.)+n['duration'])-max(i, n.get('in') or 0.) > .05]
            here = [n for n in now if min(a+d, n['start']+n['duration'])-max(a, n['start']) > .05]
            rows += [(n, was) for n in [x for x in same if x in here] or same or here if written(n) != was]
    found = {}
    for n, was in rows:
        found.setdefault(n['id'], (n, []))[1].append(was)
    if not found:
        return ''
    each = [f'{i}（{n["start"]:.1f} 到 {n["start"]+n["duration"]:.1f} 秒，原来写的是 {"、".join(dict.fromkeys(was))}，现在是 {written(n) or "默认的 1"}）' for i, (n, was) in sorted(found.items(), key=lambda r: r[1][0]['start'])]
    return (f'\n换单子把原来写过的音量还原了，共 {len(each)} 段：' + '、'.join(each[:40]) + (' 等' if len(each) > 40 else '')
            + '。'+('原来写 0 的现在会出声。' if any('0' in w for _, w in found.values()) else '')+f'要照旧就重新写：cut set "{name}" 片段编号 volume=原来的数。')


def recheck(work, scratch, name, doc):
    """reel edit check 核过的一集，时间线后来又改过、还没再核，提一句。不拦出片。"""
    try:
        path = work / scratch / 'reel' / ('check-' + hashlib.sha256(name.encode()).hexdigest()[:14] + '.json')
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 8 << 20:
            return []
        known = json.loads(path.read_text('utf-8'))
        size = [(doc.get('canvas') or {}).get(k) for k in ('fps', 'width', 'height')]
        now = hashlib.sha256(json.dumps([doc.get('tracks'), size], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        again = f'reel edit check {known["key"]} --episode "{name}"'
        if known.get('stamp') != now:
            return [f'这一集改过以后还没再核。跑 {again}，把画面、切口和字幕对着原片和录音再查一遍；没核就交，要告诉用户。']
        left = [f'{known[k]} {word}' for k, word in (('left', '段画面没查'), ('wrong', '处要改'), ('unsure', '处说不准')) if known.get(k)]
        left += [str(x) for x in known.get('missed') or ()]
        return [f'上次核对还剩 {"、".join(left)}，没改的要逐条告诉用户。看清单跑 {again}。'] if left else []
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
