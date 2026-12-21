"""Compare proposed member saves and final claims with the timeline, never with the edit log."""
import hashlib
import json
import re
import stat
from pathlib import Path

KINDS = {'text': '字幕|文字|台词|文案|花字|标题', 'audio': '音频|声音|音乐|配乐|音效|录音|旁白|人声|口播',
         'video': '视频|镜头|画面|主轨|片段|口播|素材'}
NEGATIVE = r'不要|不许|不能|不用|不动|(?<![分特])别(?:再|动|改|删|加|做|挪)|勿|保留|保持|照旧|不变|原样|没(?:有)?(?:做|改|动|加|删|能|淡|挪)|未(?:做|改|动|加|删|能|淡|挪)|无需|不改'
INTRO = r'片头|开场|开头.{0,6}(?:加|插|放)'
FADE = r'淡出|渐隐|渐暗|淡到黑|淡黑|渐弱|慢慢变黑|fade[ _-]?out'
MUSIC = r'音乐|配乐|伴奏|bgm'
AUDIO = r'声音|音频|音量|人声|原声|音效|' + MUSIC
VISUAL = r'画面|视频|镜头|影像|变黑|渐暗|淡黑|淡到黑'
END = r'结尾|片尾|最后|末尾|收尾|尾部|尾段'
REMOVE = r'删|去掉|移除|拿掉|换掉|替换|重做|清空|重剪|剪掉'
TRIM = r'剪掉|裁掉|粗剪|精剪|重剪|剪短|剪成|剪去|删掉|去掉停顿|去停顿|剪辑掉'
SYNC = '插片头请用 cut move 集名 片段编号 … --at 秒，把原画面和对应字幕、声音一起后移同样的秒数，再单独加片头。'
LIMIT = 64 * 1024 * 1024
INVALID = (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError)


def clauses(text):
    return [s for s in re.split(r'[，,。！!;；\n]', text.lower()) if s and not re.search(NEGATIVE, s)]


def fades(text):
    for s in clauses(text):
        if not re.search(FADE, s) or re.search(r'失败|没能|没有|没做|没加|能否|打算|计划|建议|可以|如果|尚未|准备|待做|[?？]', s):
            continue
        audio = bool(re.search(AUDIO, s))
        picture = bool(re.search(VISUAL, s))
        place = 'end' if re.search(END, s) else 'intro' if re.search(INTRO, s) else 'any'
        if picture or not audio and not re.search(r'字幕|文字|标题', s):
            yield 'alpha_out', place
        if audio:
            yield 'music' if re.search(MUSIC, s) else 'fade_out', place


def fill_ids(doc):
    """Use the same stable identities for hand-written clips at load, save and handover."""
    for n, t in enumerate(doc['tracks'], 1):
        if not isinstance(t.get('id'), str) or not t['id']:
            t['id'] = f'{t["kind"][0]}{n}x'
    used = {c.get('id') for t in doc['tracks'] for c in t['clips']} | {t.get('id') for t in doc['tracks']}
    for t in doc['tracks']:
        for m, c in enumerate(t['clips'], 1):
            if not isinstance(c.get('id'), str) or not c['id']:
                seed = hashlib.sha1(f'{t["id"]}|{m}|{c["start"]}|{c["duration"]}'.encode('utf-8')).hexdigest()
                n = 4
                while f'c_{seed[:n]}' in used:
                    n += 1
                c['id'] = f'c_{seed[:n]}'
                used.add(c['id'])


def index(doc):
    clips = {}
    for t in doc['tracks']:
        for c in t['clips']:
            if c['id'] in clips or not isinstance(c['start'], (int, float)):
                raise ValueError
            clips[c['id']] = (t, c)
    return clips


def targets(doc, key, place):
    clips = []
    for t in doc['tracks']:
        if t.get('hidden'):
            continue
        for c in t['clips']:
            if c.get('hidden'):
                continue
            if key == 'music' and not re.search(MUSIC, f"{t.get('name', '')} {c.get('media', '')}", re.I):
                continue
            if key == 'alpha_out':
                if t['kind'] == 'video' and c.get('opacity', 1) > 0:
                    clips.append(c)
            elif not t.get('muted') and c.get('volume', 1) > 0 and c.get('media'):
                media = doc.get('media', {}).get(c['media'], {})
                if t['kind'] == 'audio' or (key != 'music' and t['kind'] == 'video' and media.get('has_audio')):
                    clips.append(c)
    if not clips or place == 'any':
        return clips
    if place == 'intro':
        first = min(c['start'] for c in clips)
        return [c for c in clips if c['start'] == first]
    end = max(c['start'] + c['duration'] for c in clips)
    return [c for c in clips if c['start'] + c['duration'] >= end - 0.001]


def faded(doc, key, place, evidence=None):
    clips = targets(doc, key, place)
    # Fading in a full-frame black overlay also fades the picture to black.
    if key == 'alpha_out' and clips and place != 'intro':
        top = clips[-1]
        if (top.get('solid') == '#000000' and 0 < top.get('alpha_in', 0) <= top['duration']
                and top.get('alpha_in_from', 0) == 0 and top.get('opacity', 1) == 1
                and not any(top.get(k) for k in ('x', 'y', 'rotation', 'mask', 'alpha_out', 'keys', 'keyframes'))
                and top.get('scale', 1) >= 1 and (evidence is None or (top['id'], 'alpha_in', top['alpha_in']) in evidence)):
            return True
    field = 'fade_out' if key == 'music' else key
    def matches(c):
        return (c.get(field, 0) > 0 and c.get(field + '_to', 0) == 0
                and (evidence is None or (c['id'], field, c[field]) in evidence))
    return bool(clips) and (all if place == 'end' else any)(matches(c) for c in clips)


def together(doc):
    def end(key):
        return max((c['start'] + c['duration'] for c in targets(doc, key, 'end')), default=None)
    picture, music = end('alpha_out'), end('music')
    return picture is not None and music is not None and abs(picture - music) <= 1 / (doc['canvas'].get('fps') or 30)


def changes(old, doc):
    """Evidence includes clip identity and the resulting value, so undo and later edits invalidate it."""
    previous = index(old) if old else {}
    current = index(doc)
    names = {t['id']: t.get('name') for t in old['tracks']} if old else {}
    for t in doc['tracks']:
        if t['id'] in names and names[t['id']] != t.get('name'):
            yield t['id'], 'rename', (t['kind'], t.get('name'))
    for cid, (track, clip) in current.items():
        if track.get('hidden') or clip.get('hidden') or track['kind'] == 'audio' and track.get('muted'):
            continue
        kind = track['kind']
        prior_track, prior = previous.get(cid, ({}, {}))
        if cid not in previous:
            yield cid, 'add', kind
        else:
            if prior.get('start') != clip['start'] or prior_track['id'] != track['id']:
                yield cid, 'move', (kind, track['id'], clip['start'])
            if prior.get('text') != clip.get('text'):
                yield cid, 'rewrite', (kind, clip.get('text'))
            if clip.get('duration', 0) < prior.get('duration', 0):
                yield cid, 'trim', (kind, clip['duration'])
        if prior.get('volume', 1) > clip.get('volume', 1):
            yield cid, 'lower', (kind, clip.get('volume'))
        for field in ('alpha_out', 'fade_out', 'alpha_in'):
            if clip.get(field, 0) > 0 and (prior.get(field) != clip[field] or prior.get(field + '_to', 0) != 0):
                yield cid, field, clip[field]
    for cid in previous.keys() - current.keys():
        yield cid, 'remove', previous[cid][0]['kind']


def allowed(kind, fields, words, clip, first, last):
    for s in words:
        if re.search(r'恢复.*(?:版本|存档|时间线)|撤销|重做整集', s):
            return True
        if (re.search(INTRO, s) and not first) or (re.search(END, s) and not last):
            continue
        if re.search(r'c_[a-z0-9]+', s) and clip['id'] not in s:
            continue
        if re.search(TRIM, s) and not re.search('字幕|配乐|音乐', s):
            if kind == 'text':
                if fields == {'start'}:
                    return True
            elif fields is None:
                if re.search(REMOVE, s) and not re.search('剪短', s):
                    return True
            elif fields <= {'start', 'duration', 'in', 'fade_in', 'fade_out', 'speed'}:
                return True
        if not (re.search(KINDS.get(kind, '(?!)'), s) or clip['id'] in s):
            continue
        if kind == 'text' and re.search('[「“"].+?[」”"]', re.split('改成|改为|换成', s)[0]) and clip.get('text', '').lower() not in s:
            continue
        if fields is None:
            if re.search(REMOVE, s):
                return True
            continue
        scope = set()
        for pattern, keys in (
                ('音量|调低|调高|响度|小声|大声|静音', {'volume', 'keys.volume', 'visibility'}),
                ('位置|移动|挪|平移|居中|对齐|往.{0,3}移|重排', {'start', 'track', 'x', 'y', 'keys.x', 'keys.y'}),
                ('加速|减速|变速|速度', {'speed', 'duration', 'start'}),
                ('缩短|延长|时长', {'duration', 'in'}),
                ('放大|缩小', {'scale', 'keys.scale', 'size'}),
                ('隐藏', {'visibility'})):
            if re.search(pattern, s):
                scope.update(keys)
        if scope:
            if fields <= scope:
                return True
            continue
        if kind == 'text' and re.search('字幕|文字|标题', s):
            if not re.search('挪|移动|重排|对齐|位置|平移|居中|往.{0,3}移|提前|推迟|延后|时间|时长|延长|缩短', s) and fields & {'start', 'duration', 'track', 'x', 'y'}:
                continue
            if re.search('大小|字号|颜色|字体|字色|样式|粗细', s) and not fields <= {'color', 'font', 'size', 'bold', 'scale', 'stroke_color', 'stroke_width'}:
                continue
        if re.search(r'修改|改成|改为|调整|重排|挪|往.{0,3}移|移动|换成|平移|缩短|延长|放大|缩小|居中|对齐|调色|裁剪|变速|加速|减速|调低|调高|静音|隐藏|修正|校对|纠正|翻译|改.{0,5}字幕|字幕.{0,5}改', s):
            return True
    return False


def track_changes(original, prior, doc, words):
    if not original or not prior or any(re.search('恢复.*(?:版本|存档|时间线)|撤销|重做整集', s) for s in words):
        return ''
    existing = {t['id'] for t in original['tracks']}
    after = {t['id']: t for t in doc['tracks']}
    for track in prior['tracks']:
        tid = track['id']
        if tid not in existing:
            continue
        name = track.get('name') or tid
        now = after.get(tid)
        if not now:
            action = REMOVE
        elif track.get('name') != now.get('name'):
            action = '改名|改称|更名|重命名|命名|名字|叫做|改叫|改成'
        else:
            action = ''
        allowed_words = [s for s in words if tid in s or name in s or '所有轨' in s or '全部轨' in s]
        if action and not any(re.search(action, s) for s in allowed_words):
            return f'请保留原轨道「{name}」及其名称。核对片段请用轨道编号 {tid}。'
        if now and bool(track.get('locked')) != bool(now.get('locked')) and not any('锁' in s for s in allowed_words):
            return f'用户没有要求改变轨道「{name}」的锁定状态。'
    return ''


def protect(old, doc, text, exporting=False):
    """An introduction can shift existing clips as a group, never re-purpose a subtitle."""
    after = index(doc)
    if not old:
        return ''
    if old.get('canvas') != doc.get('canvas') and not any(re.search('画幅|画布|竖屏|横屏|尺寸|分辨率|帧率|背景色|恢复|撤销', s) for s in clauses(text)):
        return '用户没有要求改画布，请保留原来的画布设置。'
    words = clauses(text)
    before = index(old)
    intro = any(re.search(INTRO, s) and re.search('加|插|放|做|添', s) for s in words)
    if intro and not re.search('叠加|盖在|覆盖|压在', text):
        starts = [after[cid][1]['start'] for cid, (t, _) in before.items()
                  if t.get('main') and t['kind'] == 'video' and cid in after]
        if starts and any(t['kind'] == 'video' and not t.get('hidden') and c.get('solid')
                          and c['start'] == 0 and c['duration'] > min(starts) + .001
                          for cid, (t, c) in after.items() if cid not in before):
            return '片头会盖住原画面的开头。' + SYNC
    shifts = set()
    bounds = {t['id']: (min(x['start'] for x in t['clips']), max(x['start'] for x in t['clips']))
              for t in old['tracks'] if t['clips']}
    requested = set(fades(text))
    for cid, (track, c) in before.items():
        kind = track['kind']
        now, item = after.get(cid, (None, None))
        fields = None
        if item is not None:
            fields = {k for k in c.keys() | item.keys() if c.get(k) != item.get(k)}
            if 'keys' in fields:
                fields.remove('keys')
                left, right = c.get('keys') or {}, item.get('keys') or {}
                fields.update('keys.' + k for k in left.keys() | right.keys() if left.get(k) != right.get(k))
            if any(track.get(k) != now.get(k) for k in ('id', 'kind', 'main')):
                fields.add('track')
            if any(track.get(k) != now.get(k) for k in ('hidden', 'muted')):
                omit = r'(?:无|不要|去掉|不带|不含|不加)(?:原有的?)?(?:' + KINDS.get(kind, '(?!)') + ')'
                if not (exporting and re.search(omit, text)):
                    fields.add('visibility')
            if intro:
                shifts.add(round(item['start'] - c['start'], 5))
                fields.discard('start')
            if not fields:
                continue
        start, end = bounds[track['id']]
        first, last = c['start'] == start, c['start'] == end
        if fields:
            for key, place in requested:
                if place == 'end' and not last or place == 'intro' and not first:
                    continue
                if key == 'alpha_out' and kind == 'video':
                    fields.discard('alpha_out')
                    if not re.search(VISUAL, text):
                        fields.discard('fade_out')
                if key == 'music' and kind == 'audio' or key == 'fade_out' and kind in ('audio', 'video'):
                    fields.discard('fade_out')
            if any(re.search('淡入|渐显', s) for s in words) and kind != 'text':
                fields.difference_update(('alpha_in', 'fade_in'))
            if not fields:
                continue
        if not allowed(kind, fields, words, c, first, last):
            return f'用户没有要求改动原轨道「{track.get("name", kind)}」上的 {cid}，请保留这段。' + (SYNC if intro else '')
    if intro and (len(shifts) > 1 or any(d < 0 for d in shifts)):
        return '原来的片段会错位。' + SYNC
    return ''


def read(path):
    if not path.parent.exists() or getattr(path.parent.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or info.st_size > LIMIT:
        raise ValueError
    doc = json.loads(path.read_bytes())
    if doc.get('format') != 'creator-timeline':
        raise ValueError
    fill_ids(doc)
    index(doc)
    return doc


class Edits:
    """Only load episodes a member uses. Saves run under the episode lock."""
    def __init__(self, work, text, peers=None):
        self.folder = Path(work) / '时间线'
        self.text = text
        self.before = {}
        self.exports = {}
        self.saved = {}
        self.expected = {}
        self.peers = peers
        self.versions = set()
        if self.folder.is_symlink() or (hasattr(self.folder, 'is_junction') and self.folder.is_junction()):
            return
        for path in self.folder.glob('*.json'):
            self.versions.add(path)

    def update(self, heard):
        for words, _ in heard:
            if words and words not in self.text:
                self.text += '\n' + words

    def committed(self, path, prior, doc, delta):
        self.saved[path].update(delta)
        self.expected[path] = doc
        # A peer may accept a verified save, never an unexplained replacement on disk.
        for peer in list((self.peers or {}).values()):
            if peer and peer is not self and path in peer.expected and peer.expected[path] == prior:
                peer.expected[path] = doc

    def preflight(self, command, env, kit):
        if command[0].lstrip('@') == 'cut' and command[1:2] == ['export']:
            digest, code = kit.run_plugin('cut', command[1:], dict(work=str(self.folder.parent), check_timeline=self.check,
                                                                  export_preflight=True))
            if code:
                raise kit.Bad(digest)
            env['CREATOR_CUT_PREFLIGHT'] = digest

    def check(self, path, doc, export=False, fork=None, on_saved=None):
        path = self.folder / Path(path).name
        try:
            if path not in self.before:
                if fork:
                    self.before[path] = read(self.folder / (fork + '.json'))
                elif path.exists():
                    self.before[path] = read(path)
                elif len(self.versions) == 1 and re.search('接着|继续|原来|已有|上一版', self.text) and not re.search('新建|另做|从头做', self.text):
                    # A continuation saved under another name must still include the source edits.
                    self.before[path] = read(next(iter(self.versions)))
                else:
                    self.before[path] = None
            old = self.before[path]
            prior = read(path) if path.exists() else old
            if self.expected.setdefault(path, prior) != prior:
                return '时间线有未核对的改动，不能继续保存或导出。请先确认原片段。'
            receipts = self.saved.setdefault(path, set())
            # The member may freely adjust its own additions, but not clips added by another editor.
            if prior:
                mine = {cid for cid, action, _ in receipts if action == 'add'}
                old = dict(prior, tracks=[dict(t, clips=[c for c in t['clips'] if c['id'] not in mine])
                                          for t in prior['tracks']])
            problem = track_changes(self.before[path], prior, doc, clauses(self.text)) or protect(old, doc, self.text, export)
            if problem:
                return problem
            if export:
                if ('alpha_out', 'end') in fades(self.text) and not faded(doc, 'alpha_out', 'end'):
                    return '片尾画面还没有淡出。请对最后的画面片段用 cut set 集名 片段编号 alpha_out=1。fade_out 只改声音。'
                self.exports[path] = doc
            if on_saved is not None:
                delta = set(changes(prior, doc))
                on_saved.append(lambda: self.committed(path, prior, doc, delta))
            return ''
        except INVALID:
            return '没能核对原片段，请先检查时间线的轨道、片段编号和起点。'

    def audit(self, reply):
        try:
            if not self.before and re.search('封面|海报|缩略图', self.text) and not re.search('剪辑|时间线', self.text):
                return ''
            paths = set(self.before)
            for path in self.versions:
                if not path.exists():
                    if any(re.search('删除|删掉|改名|重命名', s) and (path.stem in s or '集' in s) for s in clauses(self.text)):
                        paths.discard(path)
                        continue
                    if path in paths or re.search('接着|继续|原来|已有|上一版', self.text):
                        return '原时间线已不在，无法核对这次剪辑。'
            if not paths and not re.search(r'剪辑|片头|片尾|时间线|口播|视频|配乐|淡出', self.text):
                return ''
            pairs = {}
            for p in paths & self.before.keys():
                doc = read(p)
                if doc != self.expected.get(p):
                    return '时间线有未核对的改动，请先确认原片段。'
                pairs[p] = doc, self.saved[p].intersection(changes(self.before[p], doc))
            for sentence in re.split(r'[。！!；;\n]', reply):
                named = {p for p in self.versions | paths if p.stem in sentence}
                groups = [{p: pairs[p]} if p in pairs else {} for p in named] if named else [pairs]
                for group in groups:
                    if problem := self.claims(sentence, group):
                        return problem
        except INVALID:
            return '时间线读取失败，没能核实本轮剪辑改动。'
        return ''

    def claims(self, reply, pairs):
        if any(re.search(r'(?:轨道|主轨|音轨|字幕轨).{0,8}(?:改名|重命名|更名)|(?:改名|重命名|更名).{0,6}轨道', s) for s in clauses(reply)):
            if not any(action == 'rename' for _, evidence in pairs.values() for _, action, _ in evidence):
                return '没有核到原轨道名称的变化，请照实说明。'
        sentence = reply.lower()
        if (re.search(MUSIC, sentence) and re.search(r'(?:同时|一起|同步)(?:收住|结束|收尾)|(?:配乐|音乐|bgm)[^，,]{0,12}(?:一起|同时)淡出', sentence)
                and not re.search(NEGATIVE + '|没有|并非|不是|未能|没和|没跟|没在|没有和|不同步', sentence)):
            if not any(together(doc) and (p not in self.exports or together(self.exports[p]))
                       for p, (doc, _) in pairs.items()):
                return '配乐与画面的结束时间不一致，请按时间线说明。'
        for key, place in set(fades(reply)):
            if place == 'any' and (key, 'end') in fades(self.text):
                place = 'end'
            if not any(faded(doc, key, place, evidence) and
                       (p not in self.exports or faded(self.exports[p], key, place, evidence))
                       for p, (doc, evidence) in pairs.items()):
                what = {'alpha_out': '画面', 'music': '配乐', 'fade_out': '声音'}[key]
                return f'没有核到本轮{what}淡出的改动。请核对相应片段，改好后重新导出，或照实说明。'
        changed = {(action, value[0] if isinstance(value, tuple) else value)
                   for _, evidence in pairs.values() for _, action, value in evidence}
        actions = {'add': '加了|加上了|添加了|新增了|插入了|放了|配上了|铺了|已加上|已添加|已新增',
                   'remove': '删除了|删了|去掉了|移除了|已删除|已去掉', 'move': '移动了|挪动了|已移动|已挪到',
                   'lower': '调低了|降低了|已调低', 'rewrite': '改写了|重写了|已改写|修改了|改了',
                   'trim': '剪短了|缩短了|已剪短'}
        for s in clauses(reply):
            if re.search(r'(?:加了|加上了|已加|插入了|做了|新增了).{0,6}片头', s):
                if not any(action == 'add' and kind in ('video', 'text') and index(doc)[cid][1]['start'] == 0
                           for doc, evidence in pairs.values() for cid, action, kind in evidence):
                    return '时间线开头没有新增画面或文字。请核对片头再答复。'
            for action, pattern in actions.items():
                if action == 'rewrite' and not re.search('字幕|文字|文案|标题', s):
                    continue
                if action == 'lower' and not re.search(AUDIO, s):
                    continue
                if re.search('口播', s) and any((action, k) in changed for k in ('audio', 'video')):
                    continue
                for kind, names in KINDS.items():
                    if (re.search(f'(?:{pattern}).{{0,5}}?(?:{names})|(?:{names})(?:已经|都)?(?:{pattern})', s)
                            and (action, kind) not in changed):
                        return '回话提到的改动和时间线对不上，请按实际改动说明。'
        return ''
