"""cut outside：别的 AI 软件（Claude Code、Codex 等，经 headless/mcp.py 的工具）直接读、改时间线的那一头。不经过小薇的成员。

要做什么不写在命令行里，放在 ctx['outside']（headless/direct.py 给），成员发的命令没有它，这条命令对成员等于不存在。
规则一条都不另写：改动换成 cut add --rows 的编辑清单（mixed_rows.py），撤销、新建、取图各走原来那条命令，锁、守轨、口播保护、存档、现场记录都跟着生效。
身份是用户自己发的（ctx 的 seat 是 owner），署名是那家软件的名字：有成员正在剪这一集时不改；撤销只撤这个署名的上一步。
回话是 JSON（成了）或一句话（没成，退出码 1）；写给成员看的命令名在 told() 里换成对方手上的工具名。"""
import hashlib
import json
import re
import time
import uuid

from . import live, ops, voice_guard
from .main import Bad, DIR

BUDGET = 24000        # 一次读最多回多少个字：别家软件给一次工具回话的上限一般是 25000 个 token
CHANGED = 40          # 改完最多列多少段改后的样子
BOX = '.creator/scratch'
ID = re.compile(r'[^\W-][\w.\-]{0,79}')
REF = re.compile(r'@[1-9][0-9]{0,2}')
PLAIN = {'id', 'start', 'duration', 'media', 'text', 'in', 'fx', 'shot_source', 'speed_curve', 'group', 'freeze', 'solid', 'adjust'}
USUAL = {'speed': 1, 'volume': 1, 'scale': 1, 'opacity': 1, **dict.fromkeys(('x', 'y', 'rotation', 'fade_in', 'fade_out', 'alpha_in', 'alpha_out', 'brightness', 'contrast', 'saturation', 'pitch'), 0)}   # 等于这些就是没改过，不列
ACTIONS = ('set', 'add', 'text', 'move', 'trim', 'remove', 'split', 'swap', 'add_track')
# 每个动作认哪几样（clip、clips 以外的），换成命令的哪个选项：值是 '' 的是开关
OPTIONS = {
    'set': {}, 'split': {'at': '--at'}, 'add_track': {},
    'add': {'track': '--track', 'above': '--above', 'in': '--in', 'dur': '--dur', 'at': '--at'},
    'text': {'track': '--track', 'at': '--at', 'dur': '--dur'},
    'move': {'at': '--at', 'track': '--track', 'magnet': '', 'linked': '', 'auto_track': ''},
    'trim': {'dur': '--dur', 'head': '--head', 'tail': '--tail', 'ripple': '', 'sync': ''},
    'remove': {'ripple': '', 'magnet': '', 'linked': ''},
    'swap': {'in': '--in'},
}
OWN = {'set': ('clip', 'text', 'props'), 'add': ('media', 'props'), 'text': ('text', 'props'), 'move': ('clip', 'clips'), 'trim': ('clip',),
       'remove': ('clip', 'clips'), 'split': ('clip',), 'swap': ('clip', 'media'), 'add_track': ('kind', 'name')}
VOICED = ('set', 'trim', 'remove', 'swap')   # 命令自己会查口播的几样：confirm_voice 要交给它；别的动作（挪到静音的轨）由 VoiceKept 查
COMMAND = {'set': 'set', 'add': 'add', 'text': 'text', 'move': 'move', 'trim': 'trim', 'remove': 'rm', 'split': 'split', 'swap': 'swap', 'add_track': 'track'}


# ---------- 读 ----------

def _round(v):
    return round(v, 3) if isinstance(v, float) else v


def row_of(track, n, c):
    """一段给对方看的样子：编号、这条轨上第几段、起止秒，和不是默认的那几样。"""
    out = dict(id=c['id'], n=n, start=_round(float(c['start'])), end=_round(float(c['start'] + c['duration'])))
    if track['kind'] == 'text':
        out['text'] = str(c.get('text') or '')
    elif c.get('media'):
        out.update(media=c['media'], **{'in': _round(float(c.get('in') or 0))})
    for k in ('solid', 'adjust', 'freeze', 'group'):
        if c.get(k):
            out[k] = c[k]
    props = {}
    for k, v in c.items():
        if k in PLAIN or v is None or v is False or v in ('', {}, []) or k.endswith('_part') or k in USUAL and v == USUAL[k]:   # 0 不算没写：音量 0 是关了声音
            continue
        if k == 'keys':
            props['关键帧'] = [p for p, points in v.items() if points] if isinstance(v, dict) else True
        elif k == 'effects':
            props['特效'] = [e.get('kind') for e in v if isinstance(e, dict)] if isinstance(v, list) else True
        elif isinstance(v, (dict, list)) and len(json.dumps(v, ensure_ascii=False)) > 200:
            props[k] = '（内容较长，用 clips 单看这一段）'
        else:
            props[k] = _round(v)
    if props:
        out['props'] = props
    return out


def shared(rows):
    """这条轨上每一段都一样的几样（整条字幕轨同一个样式）只说一次：从各段里拿出来。"""
    if len(rows) < 2:
        return {}
    first = rows[0].get('props') or {}
    same = {k: v for k, v in first.items() if all((r.get('props') or {}).get(k) == v for r in rows)}
    for r in rows if same else ():
        left = {k: v for k, v in r['props'].items() if k not in same}
        r.pop('props')
        r.update(dict(props=left) if left else {})
    return same


def length(doc):
    return _round(float(max((ops.tail(t) for t in doc['tracks']), default=0)))


def cutting(work, name):
    """正在剪这一集的小薇成员的称呼。"""
    seats = (live.load(live.folder(work) / f'{name}.busy.json') or {}).get('seats') or {}
    return [str(i.get('title') or s) for s, i in seats.items() if isinstance(i, dict) and live.running(work, i.get('job'), s)]


def _open(work, given):
    if not isinstance(given, str) or not given.strip():
        raise Bad('要写时间线的名字（episode），用 xiaowei_timelines 看有哪些。')
    name, rel, path = ops.episode(work, given.strip())
    raw = ops.read_bytes(path)
    return name, rel, raw, ops.load_doc(path, rel, raw=raw)


def listing(work):
    folder, rows = ops.project_entry(work, DIR), []
    for path in folder.glob('*.json') if folder.is_dir() else ():
        if path.name.startswith('.'):
            continue
        try:
            name, _, _, doc = _open(work, path.name)
            last = (doc['changes'] or [{}])[-1]
            rows.append((path.stat().st_mtime, dict(episode=name, version=doc['revision'], length=length(doc), clips=sum(len(t['clips']) for t in doc['tracks']),
                                                    changed_at=str(doc.get('updated_at') or ''), changed_by=str(doc.get('updated_by') or ''),
                                                    last_change=str(last.get('what') or '')[:120] if isinstance(last, dict) else '',
                                                    members_editing=cutting(work, name))))
        except (Bad, OSError, ValueError, TypeError, RecursionError):
            continue
    return dict(timelines=[r for _, r in sorted(rows, key=lambda x: -x[0])][:100])


def number(value, what, low=0.0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= ops.LONGEST:
        raise Bad(f'{what} 要写秒数（数字，不小于 {low:g}）。')
    return float(value)


def reading(work, ask):
    name, _, _, doc = _open(work, ask.get('episode'))
    begin = number(ask['from'], 'from') if ask.get('from') is not None else 0.0
    end = number(ask['to'], 'to') if ask.get('to') is not None else ops.LONGEST
    only, one = ask.get('tracks') or [], ask.get('clips') or []
    if not all(isinstance(x, list) and all(isinstance(i, str) for i in x) for x in (only, one)):
        raise Bad('tracks、clips 要写成编号的列表，比如 ["t1"]。')
    unknown = [x for x in only if not any(x in (t['id'], t.get('name')) for t in doc['tracks'])]
    if unknown:
        raise Bad(f'没有叫 {"、".join(unknown)} 的轨。有的是：{"、".join(ops.label(t) for t in doc["tracks"])}。')
    tracks, rows, full = [], [], []
    for t in doc['tracks']:
        clips = sorted(t['clips'], key=lambda c: c['start'])
        full += [dict(c, track=t['id'], n=n) for n, c in enumerate(clips, 1) if c['id'] in one]
        if only and t['id'] not in only and t.get('name') not in only:
            continue
        shown = dict(id=t['id'], kind=t['kind'], name=t.get('name') or '', count=len(clips), clips=[])
        shown.update({k: True for k in ('main', 'locked', 'hidden', 'muted') if t.get(k)})
        tracks.append(shown)
        listed = [row_of(t, n, c) for n, c in enumerate(clips, 1) if c['start'] + c['duration'] > begin and c['start'] < end]
        same = shared(listed)
        if same:
            shown['every_clip'] = same
        rows += [(r['start'], shown, r) for r in listed]
    head = dict(episode=name, version=doc['revision'], length=length(doc), changed_by=str(doc.get('updated_by') or ''),
                canvas={k: doc['canvas'].get(k) for k in ('width', 'height', 'fps', 'background') if doc['canvas'].get(k) is not None})
    busy = cutting(work, name)
    if busy:
        head['members_editing'] = busy
    if one:
        missing = [x for x in one if not any(c['id'] == x for c in full)]
        if missing:
            raise Bad(f'这一集没有编号 {"、".join(missing[:5])} 的片段（可能已经删了）。重新读一遍看现在的编号。')
        text = json.dumps(full, ensure_ascii=False)
        if len(text) > BUDGET * 2:
            raise Bad('这几段的内容太长，一次少看几段。')
        return dict(head, clips=full)
    rows.sort(key=lambda r: r[0])
    used, more = 0, None
    for i, (start, _, row) in enumerate(rows):
        used += len(json.dumps(row, ensure_ascii=False)) + 1
        if used > BUDGET and start > max(begin, rows[0][0]):   # 下一页一定比这一页往后
            more, rows = start, [r for r in rows if r[0] < start]
            break
    for _, shown, row in rows:
        shown['clips'].append(row)
    out = dict(head, tracks=tracks)
    markers = [dict(at=_round(m['t']), label=str(m.get('label') or '')) for m in doc['markers'] if isinstance(m, dict) and ops.finite(m.get('t'))]
    if markers:
        out['markers'] = markers[:100]
    if more is not None:
        out.update(more=True, next_from=_round(float(more)))
    return out


# ---------- 改 ----------

def measurable():
    """量不了素材（没有 ffprobe）时不放：照样放会收下打不开的文件，长度也只能信对方写的。"""
    if not ops.ffprobe_here():
        raise Bad('小薇读视频用的组件还没装好，这会儿放不了素材，时间线没动。请用户打开一次小薇，等它自己装好（几分钟）再试；改字、挪动、剪短这些不受影响。')


def _value(v):
    if isinstance(v, bool):
        return 'true' if v else 'false'
    if v is None:
        return ''
    if isinstance(v, (int, float)):
        if not ops.finite(v):
            raise Bad('数字要是有限的数。')
        return repr(v)
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def _id(v, what='clip'):
    if not isinstance(v, str) or not (ID.fullmatch(v) or REF.fullmatch(v)):
        raise Bad(f'{what} 要写片段编号（比如 c_ab12），或者 @1 这样指前面第 1 步新放的那一段。')
    return v


def edit_row(edit):
    """一步改动 → 编辑清单里的一行。只收 OPTIONS、OWN 里列的，别的都拒。"""
    if not isinstance(edit, dict) or edit.get('action') not in ACTIONS:
        raise Bad(f'action 要写 {"、".join(ACTIONS)} 之一。')
    action = edit['action']
    options, own = OPTIONS[action], OWN[action]
    extra = sorted(set(edit) - {'action', 'confirm_voice', *options, *own})
    if extra:
        raise Bad(f'{action} 不认 {"、".join(extra)}。它能写：{"、".join([*own, *options])}。')
    args = []
    if 'clips' in own:
        given = edit.get('clips')
        if (given is None) == (edit.get('clip') is None):
            raise Bad('写 clip（一段）或 clips（几段），两样只写一样。')
        if given is not None and (not isinstance(given, list) or not 1 <= len(given) <= 200):
            raise Bad('clips 要写成 1 到 200 个片段编号的列表。')
        ids = [_id(x) for x in given] if given is not None else [_id(edit['clip'])]
        if len(ids) > 1 and any(REF.fullmatch(x) for x in ids[1:]):
            raise Bad('clips 里不能写 @ 编号，那几段分开写。')
        args += ids
    elif 'clip' in own:
        args.append(_id(edit.get('clip')))
    if 'media' in own:
        media = edit.get('media')
        if not isinstance(media, str) or not media.strip() or len(media) > 1000:
            raise Bad('media 要写项目里素材的相对路径，比如 素材/风景.mp4。项目外面的文件先用 xiaowei_add_files 放进来。')
        media = media.strip()
        args.append('./' + media if media[0] not in '/@' and not re.match('纯色:|[A-Za-z]:', media) else media)   # ./ 在前：文件名像选项、像 键=值 也只当文件名
    props = edit.get('props') if 'props' in own else None
    if props is not None and (not isinstance(props, dict) or not all(isinstance(k, str) and re.fullmatch('[a-z_]{1,40}', k) for k in props)):
        raise Bad('props 要写成 {"属性": 值}，比如 {"volume": 0.5}。')
    if action == 'set' and edit.get('text') is not None:   # 改字常被直接写成 text
        if not isinstance(edit['text'], str):
            raise Bad('text 要写成字符串，数字也加引号。')
        if 'text' in (props or {}):
            raise Bad('字只写一处：text 或 props 里的 text。')
        props = {**(props or {}), 'text': edit['text']}
    if action == 'set' and not props:
        raise Bad('set 要写 props：改哪几样，比如 {"text": "新的字"} 或 {"volume": 0.5}。')
    if action == 'text':
        words = edit.get('text')
        if not isinstance(words, str) or not words.strip():
            raise Bad('text 要写放什么字。')
        plain = not re.match(r'^(-|@|[A-Za-z_]+=)', words)
        args.append(words if plain else '字')   # words that look like an option or key=value go in as text=…: words only
        if not plain:
            props = {'text': words, **(props or {})}
    if action == 'add_track':
        kind, name = edit.get('kind'), edit.get('name')
        if kind not in ('video', 'audio', 'text') or name is not None and not isinstance(name, str):
            raise Bad('add_track 要写 kind（video、audio、text 之一），name 可不写。')
        args += ['add', kind] + ([f'--name={name[:40]}'] if name else [])
    for key, flag in options.items():
        v = edit.get(key)
        if v is None or v is False and not flag:
            continue
        if not flag:
            if v is not True:
                raise Bad(f'{key} 写 true 或 false。')
            args.append('--' + key.replace('_', '-'))
        elif isinstance(v, bool) or not isinstance(v, (int, float, str)) or isinstance(v, str) and (len(v) > 200 or not v.strip()):
            raise Bad(f'{key} 写的不对：写秒数' + ('、轨号' if key in ('track', 'above') else '或者 "end"' if key == 'at' else '') + '。')
        else:
            args.append(f'{flag}={_value(v)}')
    if edit.get('confirm_voice') not in (None, True, False):
        raise Bad('confirm_voice 写 true 或 false。')
    if edit.get('confirm_voice') is True and action in VOICED:
        args.append('--confirm-voice')
    args += [f'{k}={_value(v)}' for k, v in (props or {}).items()]
    return [COMMAND[action], *args]


def _spans(doc, t, c):
    """这一段在成片里听得到的，是素材的哪几截（素材秒）。"""
    speed, first, length_ = float(c.get('speed', 1) or 1), float(c.get('in') or 0), float(c['duration'])
    for a, b in voice_guard.intervals(doc, t, c):
        a, b = a - c['start'], b - c['start']
        if c.get('reverse'):   # 倒着放：结尾那一刻是素材的开头
            a, b = length_ - b, length_ - a
        yield first + a * speed, first + b * speed


def _merged(spans):
    rows = []
    for a, b in sorted(spans):
        if rows and a <= rows[-1][1] + 0.001:
            rows[-1] = (rows[-1][0], max(rows[-1][1], b))
        else:
            rows.append((a, b))
    return rows


class VoiceKept:
    """一步步看口播有没有少。命令自己会查删、剪短这几样，挪轨不查；这里每一步做完都拿素材的秒数比一次，没写 confirm_voice 的那一步
    不许让口播听不到，也不许把它挪到认不出是口播的轨上（配乐、音效、没起名字的：下一次删它就不会再问）。确认只管写了它的那一步，
    这一批里当过口播的素材挪到哪儿都还算口播。"""

    def __init__(self, edits, doc):
        self.edits, self.voice = edits, set()
        self.now = self.look(doc)

    def look(self, doc):
        """({片段: (素材, 在不在口播轨上, 听得到的几截)}, {素材: 听得到的几截})。"""
        clips, heard = {}, {}
        for t in doc['tracks']:
            for c in t['clips'] if t['kind'] != 'text' else ():
                if c.get('media'):
                    spans = list(_spans(doc, t, c))
                    voice = voice_guard.role(t, c, doc) == 'voice'
                    self.voice |= {c['media']} if voice else set()
                    clips[c['id']] = c['media'], voice, spans
                    heard.setdefault(c['media'], []).extend(spans)
        return clips, {m: _merged(x) for m, x in heard.items()}

    def __call__(self, index, doc):
        (before, _), (after, heard) = self.now, self.look(doc)
        self.now = after, heard
        if self.edits[index - 1].get('confirm_voice') is True:
            return
        ask = '用户确实要这样，就给这一步加 "confirm_voice": true。'
        spoken = {}
        for cid, (media, voice, spans) in before.items():
            if not spans or not voice and media not in self.voice:
                continue
            new = after.get(cid)
            if voice and new and new[2] and new[0] == media and not new[1]:
                raise Bad(f'口播 {cid} 挪到的那条轨，名字看不出是放口播的，小薇以后就认不出它是口播。挪到名字带「口播」或「配音」的轨上；没有就先 add_track 加一条，name 写上这两个字。{ask}')
            if new and new[2] and new[0] != media:   # 同一段换了音源（比如降噪过的）：还听得到，不算少
                continue
            spoken.setdefault(media, []).extend(spans)
        for media, spans in spoken.items():
            lost = [(a, b) for a, b in voice_guard.minus(_merged(spans), heard.get(media, [])) if b - a > 0.05]
            if lost:
                raise Bad(f'这一步会让口播 {media} 的第 {ops.sec(lost[0][0])} 到 {ops.sec(lost[0][1])} 秒听不到。{ask}')


def editing(work, me, ask, ctx):
    from . import word_files
    edits, version = ask.get('edits'), ask.get('version')
    if not isinstance(edits, list) or not 1 <= len(edits) <= 500:
        raise Bad('edits 要写成 1 到 500 步改动的列表。')
    name, relative, raw, doc = _open(work, ask.get('episode'))
    if isinstance(version, str) and re.fullmatch('[0-9]{1,9}', version.strip()) or isinstance(version, float) and version.is_integer():
        version = int(version)   # "3"、3.0 就是 3
    if type(version) is not int:
        raise Bad('version 要写刚读到的版本号，是一个数字，比如 3。')
    if version != doc['revision']:
        last = (doc['changes'] or [{}])[-1]
        raise Bad(f'你照着改的是第 {version} 版，现在已经是第 {doc["revision"]} 版（最后是「{doc.get("updated_by") or "不明"}」改的'
                  + (f'：{str(last.get("what") or "")[:80]}' if isinstance(last, dict) and last.get('what') else '')
                  + '），一步都没改。先用 xiaowei_timeline 重新读一遍，照现在的样子再改。')
    rows, wrong = [], []
    for i, e in enumerate(edits, 1):
        try:
            rows.append(edit_row(e))
        except Bad as error:
            wrong.append(f'第 {i} 步：{error}')
    if wrong:
        raise Bad(f'{len(wrong)} 步写得不对，一步都没改。\n' + '\n'.join(wrong[:8]))
    if any(e.get('media') and not e['media'].strip().startswith('纯色:') for e in edits):
        measurable()
    before = {c['id']: (t, dict(c)) for t in doc['tracks'] for c in t['clips']}
    folder = work
    for part in BOX.split('/'):   # 不跟着链接走到项目外面写
        folder = folder / part
        folder.mkdir(exist_ok=True)
        word_files.checked(work, folder.relative_to(work), True)
    for old in folder.glob('outside-*.json'):   # 上次做到一半被停掉留下的
        try:
            if time.time() - old.lstat().st_mtime > 600:
                old.unlink()
        except OSError:
            pass
    ctx = dict(ctx, step_check=VoiceKept(edits, doc))
    rel = f'{BOX}/outside-{uuid.uuid4().hex}.json'
    table = work / rel
    try:
        with table.open('xb') as f:
            f.write(json.dumps(dict(timeline=hashlib.sha256(raw).hexdigest(), rows=rows), ensure_ascii=False).encode('utf-8'))
        why = ' '.join(str(ask.get('why') or '').split())[:200]
        text, code = ops.run(['add', relative, f'--rows={rel}', '--producer-exit=0', f'--why={why}'], ctx)
    finally:
        table.unlink(missing_ok=True)
    if code:
        return text, code
    _, _, _, now = _open(work, name)
    if now['revision'] <= doc['revision']:
        raise Bad('这几步没有存进时间线。重新读一遍现在的样子再试。')
    after = {c['id']: (t, c) for t in now['tracks'] for c in t['clips']}
    changed = []
    for t in now['tracks']:
        for n, c in enumerate(sorted(t['clips'], key=lambda x: x['start']), 1):
            was, old = before.get(c['id'], (None, None))
            if old == c and was['id'] == t['id']:
                continue
            row = dict(row_of(t, n, c), track=t['id'])
            if old:   # 只说这次动了的几样
                had = row_of(was, n, old).get('props') or {}
                props = {k: v for k, v in (row.pop('props', None) or {}).items() if had.get(k) != v}
                props.update({k: None for k in had if k not in (row_of(t, n, c).get('props') or {})})
                row.update(dict(props=props) if props else {})
            changed.append(row)
    new = {f'@{i}': cid for i, cid in re.findall(r'@(\d+) 是 (c_\w+)', text)}
    out = dict(episode=name, version=now['revision'], length=length(now), changed=changed[:CHANGED], removed=[x for x in before if x not in after][:200])
    lanes = {t['id'] for t in doc['tracks']}
    lanes = [dict(id=t['id'], kind=t['kind'], name=t.get('name') or '') for t in now['tracks'] if t['id'] not in lanes]
    if lanes:
        out['new_tracks'] = lanes
    if len(changed) > CHANGED:
        out['changed_total'] = len(changed)
    if new:
        out['new_clips'] = new
    notes = [x for x in text.splitlines()[1:] if x and not x.startswith('新片段：')]
    if notes:
        out['notes'] = told(' '.join(notes), name)[:600]
    return out


# ---------- 撤销、新建、取图 ----------

def undoing(work, me, ask, ctx):
    name, relative, _, doc = _open(work, ask.get('episode'))
    redo = ask.get('redo') is True
    last = next((c for c in reversed(doc['changes']) if isinstance(c, dict)), {})
    if not redo and str(last.get('by') or '') != me['title']:
        raise Bad(f'最后一步是「{last.get("by") or "不明"}」做的「{str(last.get("what") or "")[:80]}」，不是你做的，没有撤。'
                  '要改回来，读一遍现在的样子再用 xiaowei_edit 改。')
    text, code = ops.run(['undo', relative] + (['--redo'] if redo else []), ctx)
    if code:
        return text, code
    now = _open(work, name)[3]
    said = text.split('，改回')[0] if redo else '撤掉了：' + str(last.get('what') or '')[:120]
    return dict(episode=name, version=now['revision'], length=length(now), said=told(said, name))


def creating(work, me, ask, ctx):
    name = ask.get('episode')
    if not isinstance(name, str) or not name.strip():
        raise Bad('要写新时间线的名字（episode）。')
    args = ['new', name.strip()]
    if name.strip().startswith('-') or name.strip() == 'help':
        raise Bad('换个名字：不要以 - 开头，也不要叫 help。')
    if ask.get('from'):
        measurable()
    for key, flag in (('from', '--from'), ('size', '--size'), ('fps', '--fps')):
        if ask.get(key) not in (None, ''):
            args.append(f'{flag}={_value(ask[key])}')
    text, code = ops.run(args, ctx)
    return (text, code) if code else reading(work, dict(episode=name))


def picturing(work, ask, ctx):
    from . import still
    at = ask.get('at')
    points = at if isinstance(at, list) else [at]
    if not 1 <= len(points) <= 4:
        raise Bad('at 一次写 1 到 4 个秒数。')
    points = [number(p, 'at') for p in points]
    name = _open(work, ask.get('episode'))[0]
    text, images, code = still.request('still', name, {'--at': ','.join(repr(p) for p in points)}, ctx)
    if code:
        return re.sub(r'\ncut still .*', '', text, flags=re.S), code
    notes = [x for x in text.splitlines() if not x.startswith('第 ')]
    return dict(episode=name, at=points, images=images, notes=told(' '.join(notes))[:400])


# ---------- 回话 ----------

TOOL = {'show': 'xiaowei_timeline', 'list': 'xiaowei_timelines', 'history': 'xiaowei_undo', 'undo': 'xiaowei_undo', 'export': 'xiaowei_export', 'wait': 'xiaowei_export',
        'new': 'xiaowei_new_timeline', 'still': 'xiaowei_frame', 'peek': 'xiaowei_frame', 'rm': 'xiaowei_edit 的 remove', 'track': 'xiaowei_edit 的 add_track'}
TOOL.update({k: f'xiaowei_edit 的 {k}' for k in ('set', 'add', 'text', 'move', 'trim', 'split', 'swap')})


STOPS = ''.join(map(chr, (0x3002, 0xff1b)))   # the Chinese full stop and semicolon, inside [ ] of a pattern
MARKS = r'\s' + STOPS + ''.join(map(chr, (0xff0c, 0x3001, 0xff1a, 0xff08, 0xff09, 0x300c, 0x300d)))   # with blanks and the other marks a sentence has


def _called(m, name):
    """一条命令 → 对方的工具名，后面括号里留着它要写的那几样（编号、键=值、选项的值）。"""
    words = [x.replace('--', '').replace('-', '_', 1) if x.startswith('--') else x for x in re.findall(r'"[^"]*"|\S+', m[2] or '')]
    words = [x for x in words if x.strip('"') not in ('集名', '片段', name) and x not in ('add', '...', '…')]
    return TOOL[m[1]] + (chr(0xff08) + ' '.join(words) + chr(0xff09) if words else '')


def told(text, name=''):
    """命令写给小薇成员看的话，换成对方看得懂、照着能改的：命令名换成工具名，内部文件路径和「找谁说」去掉。"""
    text = re.sub(rf'{re.escape(BOX)}/outside-[0-9a-f]+\.json 共', '共', str(text))
    if '整批没有保存' in text:
        text = re.sub(r'第 (\d+) 项。', r'第 \1 步：', text).replace('项出错', '步出错').replace('项引用', '步引用')
    text = text.replace('请改好清单再运行原命令，保留版本核对参数。', '改好这几步，整批再交一次。')
    text = re.sub(r'在本项参数末尾加 "--confirm-voice"|在原命令末尾加 --confirm-voice', '给这一步加 "confirm_voice": true（先确认用户就是要剪这句话）', text)
    text = re.sub(r'(\S+\.json) 不是时间线文件：[^\n]*', r'时间线文件「\1」的内容不对，没法读取。请让用户在小薇里打开这一集看一眼。', text)
    text = re.sub(r'(例如|例：|写法：)\s*(\[\[|cut )[^。\n]*。?', '', text)
    words = '|'.join(['集名', '片段', '"[^"]*"', rf'[A-Za-z0-9@<\-][^{MARKS}]*', *([re.escape(name)] if name else [])])   # 命令后面跟着的参数；中文说明不算
    text = re.sub(rf'[^{STOPS}\n]*cut (?!(?:{"|".join(TOOL)})\b)\w+[^{STOPS}\n]*[{STOPS}]?', '', text)   # 对方手上没有的命令：整句不说，不留半句
    text = re.sub(rf'cut (\w+)((?:\s+(?:{words})(?![^{MARKS}]))*)', lambda m: _called(m, name), text)
    text = re.sub(r'--([a-z]+(?:-[a-z]+)*)', lambda m: m[1].replace('-', '_'), text)
    text = re.sub(r'（\.creator/scratch[^）]*）', '', text)
    text = re.sub(rf'[^{STOPS}\n]*(?:用 tell|sources add|tool\.py)[^{STOPS}\n]*[{STOPS}]?', '', text)
    return text.strip()


def command(args, ctx):
    ask = ctx.get('outside')
    if not isinstance(ask, dict) or len(args) != 1:
        return ops.lost('outside'), 1
    try:
        from . import word_files
        from pathlib import Path
        work = word_files.root(Path(ctx['work']).absolute())
        me = live.who(ctx, work)
        do = ask.get('do')
        out = (listing(work) if do == 'list' else reading(work, ask) if do == 'read' else editing(work, me, ask, ctx) if do == 'edit'
               else undoing(work, me, ask, ctx) if do == 'undo' else creating(work, me, ask, ctx) if do == 'new'
               else picturing(work, ask, ctx) if do == 'frame' else (ops.lost('outside'), 1))
    except live.Busy:
        out = '这一集一直有别人在改，没改成。过一会儿再试一次。', 1
    except Bad as error:
        out = str(error), 1
    except OSError as error:
        out = f'读写文件出错：{ops.plain_os(error)}。再试一次。', 1
    if isinstance(out, tuple):
        return told(out[0], str(ask.get('episode') or '')), out[1] or 1
    return json.dumps(out, ensure_ascii=False, allow_nan=False), 0
