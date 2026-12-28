"""示例检查（加固版）：交付的成片旁边要有一份能在别的电脑上直接打开的剪映草稿。

量得出来的：成片所在文件夹或下一层里有没有草稿文件夹（里面有 draft_content.json 或 draft_info.json）；草稿是不是明文；
素材路径是不是剪映的占位符写法、文件在不在草稿文件夹里、有没有写死盘符；素材有没有登记（local_material_id、draft_meta_info.json）；
三处时间线编号是不是同一个；结构是不是剪映 11.x 的原生写法；有没有按剪辑点切段；时间线总长和成片差不差 1 秒以上。
每份成片只拿它自己的那份草稿来比：草稿文件夹的名字以成片的名字开头（「灯塔_手机版_v2_剪映草稿」对「灯塔_手机版_v2.mp4」），或者名字里和成片
一样的段最多；这次交的另一份成片名字更像的那份草稿是那份成片的，不算这份的，一份都不剩时说这份成片旁边没有它自己的草稿。名字都对不上时，
有一份合格就算有，证据里写清是哪份成片。不这样配对的话，几份成片和几份草稿会交叉比一遍，证据里出现一份成片对着别的成片的草稿的时间线；
一份成片自己的草稿不合格时，也会因为另一份成片的草稿合格而通过。
量不出来的：剪映真打开以后素材红不红、主轨灰不灰，要在剪映里打开才知道；名字都对不上时哪份草稿是哪份成片的，只能按时间线长短猜。

草稿本身的口径（下面「口径开始」到「口径结束」那一段）和 draftcheck 插件的 rules.py 逐字相同，测试守着：
两边各写一套，就会有一边放过另一边不收的草稿（比如 Resources 路径、时间线编号不一致、图像没登记）。

和原版相比修了：
1. 草稿的 JSON 不是预期的样子时，原版直接崩溃、算「检查自己坏了」，现在说成「不是剪映草稿的格式」，打回给成员。
2. 记事本、PowerShell 存的明文草稿带 BOM，原版读成「加密格式」，现在照常读。
3. 成片是空文件或读不出长度，打回给成员；列文件夹出错（没权限）当成没找到草稿，不再崩溃。
4. 素材写成本机绝对路径、文件也在时原版算过，现在和 draftcheck 插件一样不收：换一台电脑就找不到了。

口径那一段的每一句是写给 AI 的（哪个文件、哪个字段、怎么改），里面的 draft_content.json、local_material_id 这些字
用户看不懂，所以不直接给用户看：按问题的种类（KINDS）给用户各说一句打开草稿时会怎样，
口径的原话按种类放进证据的 measured，只发给成员；同一句话出在几个文件里只写一遍，超过 200 个字时写还有几处没列出，
要看全每一处，成员用 draftcheck 插件查草稿文件夹（tell 里写了）。"""
import json
import os
import re
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ff as ff  # noqa: E402

given, out = ff.start()
if not ff.pieces(given):   # 只做了剪映草稿：交来的都是草稿里的素材，记成已跳过
    ff.skip(out)
problems, evidence = [], []

# ==== 剪映草稿口径开始 ====
PLACEHOLDER_RE = re.compile(r'^##_draftpath_placeholder_[0-9A-Fa-f-]{36}_##/(video|audio|image)/[^/\\]+$')
DRIVE_RE = re.compile(rb'(?<![A-Za-z0-9])[A-Za-z]:(?:/|\\)')
DRAFT_NAMES = ('draft_content.json', 'draft_info.json')
CONTENT_COPIES = DRAFT_NAMES + ('draft_content.json.bak', 'template.json', 'template-2.tmp')
NEED_REFS = ('speeds', 'canvases', 'sound_channel_mappings', 'vocal_separations', 'placeholder_infos')
LONG_SEGMENT_US = 60_000_000
SHOW = 3   # 同一类问题最多举几个例子


def draft_bases(names):
    """names（相对路径，用 / 分隔）里每个草稿文件夹的前缀（带结尾的 /，草稿就在最外层时是空串）。Timelines 里的副本不算单独的草稿。"""
    found = set()
    for n in names:
        for b in DRAFT_NAMES:
            if (n == b or n.endswith('/' + b)) and '/Timelines/' not in '/' + n:
                found.add(n[:-len(b)])
    return sorted(found)


def _load(read, name):
    """明文 JSON（记事本存的带 BOM 也行）；读不出来是 None。"""
    try:
        return json.loads(read(name).decode('utf-8-sig'))
    except Exception:
        return None


def _list(value):
    return value if isinstance(value, list) else []


def _dict(value):
    return value if isinstance(value, dict) else {}


def _media(content):
    """草稿里的画面和声音素材（图片也记在 videos 里）。"""
    shelf = _dict(content.get('materials'))
    return [m for kind in ('videos', 'audios') for m in _list(shelf.get(kind)) if isinstance(m, dict)]


def _some(items):
    return '、'.join(items[:SHOW]) + (f' 等 {len(items)} 个' if len(items) > SHOW else '')


def _cuts(doc):
    """按轨核对素材及源区间、落点。忽略缓存、时间戳等无关字段。"""
    files = {m.get('id'): (m.get('path'), m.get('video_id')) for k in ('videos', 'audios')
             for m in doc.get('materials', {}).get(k, [])}
    return [(t.get('type'), [(s.get('material_id'), files.get(s.get('material_id')), s.get('source_timerange'),
                             s.get('target_timerange'), s.get('speed', 1), s.get('reverse', False))
                            for s in t.get('segments', [])]) for t in doc.get('tracks', []) if t.get('type') in ('video', 'audio')]


def _captions(doc):
    """只比对实际使用的文字及其出现时间，忽略排版缓存。"""
    def text(item):
        value = item.get('content', item.get('text', ''))
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return value
        return value.get('text', value) if isinstance(value, dict) else value
    items = {m.get('id'): text(m) for m in doc.get('materials', {}).get('texts', []) if isinstance(m, dict)}
    return [[(s.get('target_timerange'), items.get(s.get('material_id'))) for s in t.get('segments', [])]
            for t in doc.get('tracks', []) if t.get('type') == 'text']


def soft_split(problems):
    """无声片和整段配乐无需人为切开。口播是否按要求切段另由时间线检查核实。"""
    soft = ('字幕不一致', '没有一条按剪辑点切成多段的声音轨', '只有一整段（超过 60 秒），没有剪辑点', '片源只在查草稿包')
    hints = [p for p in problems if any(s in p for s in soft)]
    return [p for p in problems if p not in hints], hints


def draft_problems(base, read, names, size=None):
    """一份草稿（base 是它在 names 里的前缀）不合格的地方，每条写「在哪：什么问题。修法：怎么改」。read(相对路径) 给字节。"""
    nameset = set(names)
    main = next((base + n for n in DRAFT_NAMES if base + n in nameset), None)
    if main is None:
        return [f'{base or "这个文件夹"}：没有 draft_content.json。修法：交整个剪映草稿文件夹。']
    content = _load(read, main)
    if not isinstance(content, dict):
        return [f'{main}：读不出明文 JSON（多半是剪映打开过、改成了加密格式）。修法：交剪映没打开过的明文备份。']
    out = []
    # 素材路径：一律是剪映的占位符写法，文件真的在草稿文件夹的 video/ audio/ image/ 里；不许写死盘符
    gone = set()
    for copy in sorted(n for n in nameset if n.startswith(base) and n.rsplit('/', 1)[-1] in CONTENT_COPIES):
        data = content if copy == main else _load(read, copy)
        if not isinstance(data, dict):
            out.append(f'{copy}：读不出明文 JSON。修法：用和 {main} 同一次导出的明文副本替换它。')
            continue
        if copy == f"{base}Timelines/{content.get('id')}/draft_content.json" and (data.get('id') != content.get('id') or _cuts(content) != _cuts(data)):
            out.append(f'{copy}：Timelines 主时间线和 {main} 的剪法不一致。修法：请用同一次导出的主时间线副本。')
        if copy == f"{base}Timelines/{content.get('id')}/draft_content.json" and _captions(content) != _captions(data):
            out.append(f'{copy}：主时间线副本和根文件的字幕不一致，请打开剪映确认用的是哪一份。')
        used = {s.get('material_id') for t in _list(data.get('tracks')) if _dict(t).get('type') in ('video', 'audio')
                for s in _list(t.get('segments')) if isinstance(s, dict)}
        media = _media(data)
        used.update(a.get('video_id') for a in media if a.get('id') in used and a.get('type') == 'video_original_sound')
        empty = [str(m.get('id')) for m in media if m.get('id') in used and m.get('type') not in ('video_original_sound', 'solid', 'color')
                 and not (isinstance(m.get('path'), str) and m['path'].strip())]
        if empty:
            out.append(f'{copy}：片段引用的素材缺少素材路径：{_some(empty)}。修法：补上草稿内的素材路径。')
        paths = [m['path'] for m in _media(data) if isinstance(m.get('path'), str) and m['path']]
        loose = [p for p in paths if not PLACEHOLDER_RE.match(p)]
        if loose:
            out.append(f'{copy}：{len(loose)} 个素材路径不是占位符写法，例如 {loose[0]}。修法：写成 ##_draftpath_placeholder_<草稿编号>_##/video|audio|image/文件名，'
                       '并把文件放进草稿文件夹对应的子文件夹。')
        required = [p.split('_##/', 1)[1] for p in paths if PLACEHOLDER_RE.match(p)]
        missing = [p for p in required if base + p not in nameset or (size and not size(base + p))]
        missing = [m for m in missing if m not in gone]
        gone.update(missing)
        if missing:
            out.append(f'{copy}：引用的素材不在草稿文件夹里或文件是空的：{_some(missing)}。修法：把这些文件放进草稿文件夹对应的子文件夹。')
        mixed = [p for p in paths if '/' in p and '\\' in p]
        if mixed:
            out.append(f'{copy}：素材路径混用 / 和 \\：{mixed[0]}。修法：统一用 /。')
    for n in sorted(nameset):
        if n.startswith(base) and (n.endswith(('.json', '.bak', '.tmp')) or n.endswith('draft.extra')):
            hit = DRIVE_RE.search(read(n))
            if hit:
                out.append(f'{n}：写死了盘符路径。修法：素材路径改成占位符，并把素材放进草稿文件夹。')
    # 媒体登记：没有 local_material_id、没登记进 draft_meta_info 的素材，换了位置在「链接媒体」里根本不出现
    unlinked = sorted({str(m['path']).replace('\\', '/').rsplit('/', 1)[-1] for m in _media(content) if m.get('path') and not m.get('local_material_id')})
    if unlinked:
        out.append(f'{main}：素材没有 local_material_id：{_some(unlinked)}。修法：重新导出草稿，给每条素材写上 local_material_id，并按文件位置登记到媒体面板。')
    meta_name = base + 'draft_meta_info.json'
    meta = _load(read, meta_name) if meta_name in nameset else None
    if meta_name not in nameset:
        out.append(f'{meta_name}：没有这个文件，素材没登记进媒体面板。修法：一起交剪映导出的 draft_meta_info.json。')
    elif not isinstance(meta, dict):
        out.append(f'{meta_name}：读不出明文 JSON。修法：交剪映没打开过的明文备份。')
    else:
        groups = [g for g in _list(meta.get('draft_materials')) if isinstance(g, dict)]
        if not any(_list(g.get('value')) for g in groups):
            out.append(f'{meta_name}：draft_materials 全是空的，素材没登记进媒体面板。修法：把草稿用到的每个素材登记进 draft_materials。')
        else:
            def media_key(path):
                rel = path.replace('\\', '/').removeprefix('./')
                return rel.split('_##/', 1)[1] if PLACEHOLDER_RE.match(rel) else rel

            registered = {media_key(v['file_Path']).casefold() for g in groups for v in _list(g.get('value'))
                          if isinstance(v, dict) and isinstance(v.get('file_Path'), str)}
            paths = {media_key(m['path']) for m in _media(content) if isinstance(m.get('path'), str) and m['path']}
            missing = sorted(p for p in paths if p.casefold() not in registered)
            if missing:
                out.append(f'{meta_name}：素材没登记进媒体面板：{_some(missing)}。修法：在 draft_materials 中补上这些素材的路径。')
        bad = [v.get('file_Path') for g in groups for v in _list(g.get('value')) if isinstance(v, dict) and v.get('file_Path')
               and not (PLACEHOLDER_RE.match(str(v['file_Path'])) or str(v['file_Path']).startswith('./'))]
        if bad:
            out.append(f'{meta_name}：file_Path 不是占位符或 ./ 开头的相对写法，例如 {bad[0]}。修法：和 draft_content.json 用同一个占位符写法。')
    # 结构（剪映 11.x 原生写法）
    shelf = _dict(content.get('materials'))
    kinds = {x['id']: k for k, v in shelf.items() for x in _list(v) if isinstance(x, dict) and 'id' in x}
    mkv = sorted({str(m['path']).replace('\\', '/').rsplit('/', 1)[-1] for m in _media(content) if str(m.get('path') or '').lower().endswith('.mkv')})
    if mkv:
        out.append(f'{main}：引用了 mkv 片源 {_some(mkv)}（剪映 11.5 读不出画面，主轨发灰）。修法：转封装成 mp4 再引用。')
    tracks = [t for t in _list(content.get('tracks')) if isinstance(t, dict)]
    segments = [s for t in tracks for s in _list(t.get('segments')) if isinstance(s, dict)]
    video_segments = [s for t in tracks if t.get('type') == 'video' for s in _list(t.get('segments')) if isinstance(s, dict)]
    shared = sum(n for n in Counter(s.get('material_id') for s in video_segments).values() if n > 1)
    if shared:
        out.append(f'{main}：{shared} 个画面片段和别的片段共用同一条素材。修法：一段一条 video 素材（剪映原生写法）。')
    lacking = Counter(k for s in video_segments for k in NEED_REFS if k not in {kinds.get(r) for r in _list(s.get('extra_material_refs'))})
    if lacking:
        out.append(f'{main}：画面片段缺 extra_material_refs：' + '，'.join(f'{k} {n} 段' for k, n in sorted(lacking.items())) + '。修法：每段补齐这几类附属素材。')
    dangling = sum(r not in kinds for s in segments for r in [s.get('material_id')] + _list(s.get('extra_material_refs')))
    if dangling:
        out.append(f'{main}：{dangling} 个片段引用的编号不在 materials 里。修法：补上对应素材，或删掉这些引用。')
    video_ids = {m.get('id') for m in _list(shelf.get('videos')) if isinstance(m, dict)}
    orphan = sum(isinstance(a, dict) and a.get('type') == 'video_original_sound' and a.get('video_id') not in video_ids for a in _list(shelf.get('audios')))
    if orphan:
        out.append(f'{main}：{orphan} 条原声的 video_id 指不到画面素材。修法：改成对应画面素材的 id。')
    # 时间线编号：content.id、Timelines/project.json 的 main_timeline_id、timeline_layout.json 的 activeTimeline 要是同一个
    project = _load(read, base + 'Timelines/project.json') if base + 'Timelines/project.json' in nameset else None
    if not isinstance(project, dict):
        out.append(f'{base}Timelines/project.json：没有或读不出来（剪映 11.x 的时间线结构）。修法：一起交剪映导出的 Timelines 文件夹。')
    else:
        layout = _load(read, base + 'timeline_layout.json') if base + 'timeline_layout.json' in nameset else None
        tid, active = project.get('main_timeline_id'), _dict(layout).get('activeTimeline')
        if not (content.get('id') == tid == active):
            out.append(f'{main}：content.id / main_timeline_id / activeTimeline 不一致：{content.get("id")} / {tid} / {active}。'
                       '修法：三处写同一个编号（timeline_layout.json 缺了就补上）。')
        if f'{base}Timelines/{tid}/draft_content.json' not in nameset:
            out.append(f'{base}Timelines/{tid}/draft_content.json：没有这个文件。修法：把主时间线的 draft_content.json 放进 Timelines/{tid}/。')
    # 轨道和剪辑点：要有画面；原始录音按剪辑点切段，不拿一整条处理好的音频代替
    if not any(t.get('type') == 'video' and _list(t.get('segments')) for t in tracks):
        out.append(f'{main}：没有带片段的画面轨。修法：把画面放进时间线。')
    for t in tracks:
        only = _list(t.get('segments'))
        if t.get('type') in ('audio', 'video') and len(only) == 1 and isinstance(only[0], dict) and \
                (_dict(only[0].get('target_timerange')).get('duration') or 0) > LONG_SEGMENT_US:
            out.append(f'{main}：有一条{"声音" if t["type"] == "audio" else "画面"}轨只有一整段（超过 60 秒），没有剪辑点。修法：按剪辑点把原始素材切成多段。')
    if not any(t.get('type') == 'audio' and len(_list(t.get('segments'))) > 1 for t in tracks):
        out.append(f'{main}：没有一条按剪辑点切成多段的声音轨。修法：口播用原始录音，按保留的区间切段。')
    return out


def timeline_seconds(content):
    """时间线上最晚结束的片段在第几秒（剪映的时间单位是微秒）。"""
    end = 0
    for t in _list(_dict(content).get('tracks')):
        for s in _list(_dict(t).get('segments')):
            rng = _dict(_dict(s).get('target_timerange'))
            if isinstance(rng.get('start'), (int, float)) and isinstance(rng.get('duration'), (int, float)):
                end = max(end, rng['start'] + rng['duration'])
    return end / 1e6
# ==== 剪映草稿口径结束 ====


# 口径原话按里面的字认种类，先对上的算。口径那一段加了新的一句，要在这里给它一个字：tests/test_rules.py 守着每一句都认得出
KINDS = (
    ('读不出明文 JSON', 'locked'),
    ('素材路径', 'where'), ('引用的素材不在草稿文件夹里', 'where'), ('写死了盘符', 'where'), ('file_Path', 'where'),
    ('local_material_id', 'register'), ('素材没登记进媒体面板', 'register'),
    ('没有带片段的画面轨', 'picture'),
    ('剪辑点', 'cuts'),
    ('没有 draft_content.json', 'shape'), ('mkv', 'shape'), ('共用同一条素材', 'shape'), ('extra_material_refs', 'shape'),
    ('不在 materials 里', 'shape'), ('video_id', 'shape'), ('Timelines', 'shape'), ('不一致', 'shape'),
)
# 每种问题：(证据里叫什么, 证据里怎么说, 没通过的原因里「草稿 某某」后面接的那句)。用户只读这几句
WORDS = dict(
    locked=('文件', '有读不出来的', '里有文件读不出来，多半是剪映打开过、存成了只有剪映自己读得了的样子，这条检查没法核对它'),
    where=('素材位置', '换一台电脑可能找不到', '换一台电脑打开可能找不到素材：素材没放进草稿文件夹，或者位置的写法不对'),
    register=('素材登记', '没登记好', '里的素材没登记好，素材的位置一变，在剪映里就没法重新找回来'),
    picture=('画面', '时间线上没有', '的时间线上没有画面'),
    cuts=('分段', '有一整段没剪开的', '的画面或声音是一整段没剪开的，在剪映里没法顺着剪开的地方接着改'),
    shape=('内部格式', '和新版剪映要的对不上', '的内部格式和新版剪映要的对不上，打开时可能缺东西、画面发灰或者打不开'),
    other=('别的地方', '还有不对的', '还有别的地方不对，剪映打开时可能出问题'),
)
MEASURED_MOST = 200   # 证据里 measured 最多多少个字（检查约定.md）


def kind_of(line):
    return next((kind for word, kind in KINDS if word in line), 'other')


def fit(lines):
    """口径原话合成一段给成员：同一句话出在几个文件里只写一遍，点名字最短的那个、再说另有几个；放不下的写还有几处，一句就太长的截断。"""
    merged = {}
    for line in lines:
        where, sep, what = line.partition('：')
        merged.setdefault(what if sep else line, []).append(where if sep else '')
    texts = [f'{min(wheres, key=len)}' + f'（另有 {len(wheres) - 1} 个文件也是这样）' * (len(wheres) > 1) + f'：{what}' if wheres[0] else what
             for what, wheres in merged.items()]
    left = lambda n: f'（还有 {n} 处没列出）' if n else ''   # noqa: E731
    kept = []
    for i, text in enumerate(texts):
        if len(' '.join(kept + [text]) + left(len(texts) - i - 1)) > MEASURED_MOST:
            break
        kept.append(text)
    if not kept:
        tail = left(len(texts) - 1)
        return texts[0][:MEASURED_MOST - len(tail) - 1] + '…' + tail
    return ' '.join(kept) + left(len(texts) - len(kept))


def told(name, found):
    """(给用户看的原因, 给成员的证据)。found 是 look 给的 [(种类, 原话)]，种类是 None 的原话本来就是给用户看的。"""
    said, shown = [], []
    for kind, (topic, short, sentence) in WORDS.items():
        lines = [line for k, line in found if k == kind]
        if lines:
            said.append(f'草稿 {name} {sentence}')
            shown.append(dict(label=f'草稿 {name} 的{topic}', value=short, measured=fit(lines)))
    return said + [line for k, line in found if k is None], shown


def drafts(folder):
    """草稿文件夹：成片所在文件夹本身、或它下面一层，里面有剪映的草稿文件。"""
    try:
        places = [folder] + [os.path.join(folder, n) for n in sorted(os.listdir(folder)) if os.path.isdir(os.path.join(folder, n))]
    except OSError:
        return []
    return [p for p in places if any(os.path.isfile(os.path.join(p, n)) for n in DRAFT_NAMES)]


def names_in(draft):
    """草稿文件夹里每个文件的相对路径（用 /），不跟链接。"""
    found = []
    for here, dirs, files in os.walk(draft):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(here, d))]
        found += [os.path.relpath(os.path.join(here, f), draft).replace(os.sep, '/') for f in files if not os.path.islink(os.path.join(here, f))]
    return found


def _words(name):
    """名字按空格、_、.、- 切开的几段，统一大小写；版本号也是一段。"""
    return [w for w in re.split(r'[ _.\-]+', name.casefold()) if w]


def likeness(video, draft):
    """草稿文件夹的名字有多像这份成片的：(是不是以成片的名字开头, 成片名字里有几段它也有, 它多出几段取负)，越大越像；
    一点不沾边的都是 (0, 0, 0)。「灯塔_手机版_v2_剪映草稿」对「灯塔_手机版_v2.mp4」是 (1, 3, -1)。"""
    film, name = os.path.splitext(os.path.basename(video))[0].casefold(), os.path.basename(draft).casefold()
    mine, its = _words(film), _words(name)
    starts, shared = name.startswith(film), sum(w in its for w in mine)
    return (int(starts), shared, -sum(w not in mine for w in its)) if starts or shared else (0, 0, 0)


def look(draft, video, film, named=False):
    """(这份草稿不合格的地方 [(种类, 原话)], 给用户看的素材数和时间线)；成片读不出长度、时间线和成片对不上这两句是给用户看的，种类是 None。
    named：时间线那两句点出成片的名字（这次交了几份成片，草稿的名字又不是以这份成片的名字开头时，用户看不出是哪份）。"""
    name = os.path.basename(draft)

    def read(rel):
        with open(os.path.join(draft, rel), 'rb') as f:
            return f.read()
    notices = []
    try:
        errors, notices = soft_split(draft_problems('', read, names_in(draft), lambda n: os.path.getsize(os.path.join(draft, n))))
        found = [(kind_of(p), p) for p in errors]
    except OSError as error:
        sys.exit(f'草稿 {name} 打不开：{error}')
    except (TypeError, ValueError, KeyError, AttributeError):   # 编号写成列表、时长写成字这类剪映不会写的值：口径那段抛错，照插件的 checked 接住
        found = [('shape', 'draft_content.json：里面有编号或时长不是剪映的写法（编号写成了列表、时长写成了字这类），没法逐条查。'
                           '修法：用剪映或 draftout 重新导出这份草稿。')]
    content = _load(read, next(n for n in DRAFT_NAMES if os.path.isfile(os.path.join(draft, n))))
    if not isinstance(content, dict):
        return found, []
    shown = [dict(label=f'草稿 {name} 的素材', value=f'{len(_media(content))} 个')]
    if any('字幕不一致' in note for note in notices):
        shown.append(dict(label=f'草稿 {name} 的字幕', value='主时间线副本和根文件的字幕不一致，请在剪映里确认。'))
    span = timeline_seconds(content)
    which = f'成片 {os.path.basename(video)}' if named else '成片'
    shown.append(dict(label=f'草稿 {name} 的时间线', value=f'{span:.1f} 秒（{which} {film:.1f} 秒）'))
    if abs(span - film) > 1:
        found.append((None, f'草稿 {name} 的时间线是 {span:.1f} 秒，{which}{" 是" if named else "是"} {film:.1f} 秒，对不上'))
    return found, shown


films = [v for v in given['files'] if not ff.in_draft(v, given['work']) and not ff.bad_file(v)]   # 这次交的成片，各要配一份自己的草稿
around = {v: drafts(os.path.dirname(v)) for v in films}
readings, pairs = ff.Readings(), {}
owners = {}


def assign(video, seen):
    # 同分的草稿先试空着的。已有匹配时，只在先前的成片也有另一份可用时才换。
    choices = [d for d, (trouble, _) in pairs[video].items() if not trouble]
    for draft in sorted(choices, key=lambda d: d in owners):
        if draft in seen:
            continue
        seen.add(draft)
        if draft not in owners or assign(owners[draft], seen):
            owners[draft] = video
            return True
    return False


for video in given['files']:
    if ff.in_draft(video, given['work']):   # 草稿自己带着的素材，不用再配一份草稿
        continue
    broken = ff.bad_file(video)
    if broken:
        problems.append(broken)
        continue
    found = around[video]
    if not found:
        problems.append(f'{os.path.basename(video)} 旁边（同一个文件夹或下一层）没有剪映草稿')
        continue
    rivals = {d: max((o for o in films if o != video and d in around[o]), key=lambda o: likeness(o, d), default=None) for d in found}
    taken = {d: o for d, o in rivals.items() if o and likeness(o, d) > likeness(video, d)}   # 名字更像这次交的另一份成片：是那份的草稿
    own = [d for d in found if d not in taken]
    if not own:
        problems.append(f'{os.path.basename(video)} 旁边（同一个文件夹或下一层）没有它自己的剪映草稿：'
                        + '，'.join(f'{os.path.basename(d)} 是 {os.path.basename(o)} 的' for d, o in taken.items()))
        continue
    best = max(likeness(video, d) for d in own)
    own = [d for d in own if likeness(video, d) == best]   # 名字最像的那份；都不沾边时几份都算
    try:
        film = ff.duration(video)
        if film is None:
            readings.miss(f'{os.path.basename(video)} 读不出长度')
            continue
        pairs[video] = {d: look(d, video, film, named=len(films) > 1 and not likeness(video, d)[0]) for d in own}
    except (SystemExit, OSError):
        readings.miss(f'{os.path.basename(video)} 没法核对剪映草稿')
        continue
    assign(video, set())

assigned = {v: d for d, v in owners.items()}
readings.checked = len(ff.pieces(given)) - readings.unchecked
readings.failed = readings.checked - len(assigned)
for video, choices in pairs.items():
    if video not in assigned and any(not trouble for trouble, _ in choices.values()):
        problems.append(f'{os.path.basename(video)} 缺少单独的剪映草稿，请按成片名分别命名。')
        continue
    draft = assigned.get(video, next(iter(choices)))
    trouble, shown = choices[draft]
    evidence += shown
    if trouble:   # 用户读后果，口径原话进证据的 measured 给成员
        said, shown = told(os.path.basename(draft), trouble)
        problems += said
        evidence += shown
evidence.append(dict(label='没量的', text='剪映真打开后素材红不红、主轨灰不灰：要在剪映里打开才知道，这条检查只看文件。'))
ff.finish(out, problems, evidence, readings)
