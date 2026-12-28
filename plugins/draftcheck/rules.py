"""剪映草稿的口径：草稿文件夹、素材路径、时间线编号、媒体登记、结构和剪辑点。只读，不改任何文件。

下面「口径开始」到「口径结束」之间的文字和 checks_templates/剪映草稿.py 里的那一段逐字相同（tests/test_rules.py 守着），
所以插件和内置检查对同一份草稿说的是同一套话。改一边就要把另一边一起改。"""
import json
import re
from collections import Counter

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
