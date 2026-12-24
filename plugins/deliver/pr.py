"""PR 工程：把一条时间线出成 FCP7 XML（Premiere 和达芬奇都能导入），素材复制进同一个文件夹，路径是相对的；文字轨另出 srt。"""
import hashlib
import json
import os
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote, unquote

from .common import IMAGE_EXTS, VIDEO_EXTS, Bad, inside, out_path, probe_video, stamp, timeline_rel
from .mended import Held, mended, named, noted, records

MAX_LEVEL = 3.98109   # 音频电平上限（+12 dB）
SAMPLE_RATE = 48000
KEEP_DOC = '怎么打开.txt'


def seq_rate(fps):
    """画布帧率 -> (整数时基, 是不是 NTSC, 真实帧率)。23.976、29.97、59.94 走 NTSC 分数帧。"""
    try:
        fps = float(fps)
    except (TypeError, ValueError):
        raise Bad(f'画布帧率 {fps!r} 不是数字。先把时间线的 canvas.fps 改对。')
    if fps <= 0 or fps > 240:
        raise Bad(f'画布帧率 {fps} 不合理（要大于 0、不超过 240）。')
    for tb in (24, 30, 60, 120):
        if abs(fps - tb * 1000 / 1001) < 0.02:
            return tb, True, tb * 1000 / 1001
    if abs(fps - round(fps)) > 0.001:
        raise Bad(f'帧率 {fps} 不是整数帧也不是 23.976、29.97、59.94 这种常见的分数帧，FCP7 XML 表示不了。把画布帧率改成 24、25、30 之类再出。')
    return int(round(fps)), False, float(round(fps))


def load_timeline(work, rel):
    norm, path = inside(work, timeline_rel(work, rel), what='时间线文件', example='时间线/第1集.json')
    try:
        data = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, RecursionError) as e:   # 几千层套着的也算读不出来
        raise Bad(f'时间线 {norm} 读不出来或不是 JSON：{e}。')
    if not isinstance(data, dict) or data.get('format') != 'creator-timeline' or not isinstance(data.get('tracks'), list):
        raise Bad(f'{norm} 不是软件的时间线文件（format 要写 creator-timeline，要有 tracks）。')
    canvas = data.get('canvas')
    if not isinstance(canvas, dict) or not all(isinstance(canvas.get(k), (int, float)) for k in ('width', 'height', 'fps')):
        raise Bad(f'{norm} 的 canvas 里要有 width、height、fps 三个数。')
    return norm, path.stem, data


def safe_name(name):
    bad = '\\/:*?"<>|'
    out = ''.join('_' if ch in bad or ord(ch) < 32 else ch for ch in str(name)).strip(' .')
    return out or '未命名'


def srt_time(sec):
    ms = int(round(max(0.0, sec) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def write_srt(path, clips):
    lines = []
    for n, (s, d, text) in enumerate(sorted(clips), 1):
        lines += [str(n), f'{srt_time(s)} --> {srt_time(s + d)}', text.replace('\r', '').strip(), '']
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(('\n'.join(lines)).encode('utf-8'))


class Sub:
    """小助手：往 XML 节点里加子节点。"""

    @staticmethod
    def add(parent, tag, text=None, **attrs):
        e = ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})
        if text is not None:
            e.text = str(text)
        return e


def rate_node(parent, tb, ntsc):
    r = Sub.add(parent, 'rate')
    Sub.add(r, 'timebase', tb)
    Sub.add(r, 'ntsc', 'TRUE' if ntsc else 'FALSE')


def tc_node(parent, tb, ntsc):
    t = Sub.add(parent, 'timecode')
    rate_node(t, tb, ntsc)
    Sub.add(t, 'string', '00:00:00:00')
    Sub.add(t, 'frame', 0)
    Sub.add(t, 'displayformat', 'NDF')


class Exporter:
    def __init__(self, work, data, name, dest, copy_media, theirs=()):
        self.theirs = theirs   # 同一个文件夹里别的工程正指着的文件名
        self.work, self.data, self.name, self.dest, self.copy = work, data, name, dest, copy_media
        cv = data['canvas']
        self.w, self.h = int(cv['width']), int(cv['height'])
        self.tb, self.ntsc, self.fps = seq_rate(cv['fps'])
        self.files = {}      # 素材相对路径 -> {id, name, url, kind, dur(帧), fps, has_audio, dst}
        self.used_names = {}
        self.taken = set()   # 这次已经给出去的文件名
        self.dropped = {}
        self.missing = []
        self.vclips = []
        self.n_item = 0

    def drop(self, what, n=1):
        self.dropped[what] = self.dropped.get(what, 0) + n

    def F(self, sec):
        return int(round(float(sec) * self.fps))

    def media_info(self, rel):
        """每份素材只查一次：种类、帧数、帧率、有没有声音、复制到哪。"""
        if rel in self.files:
            return self.files[rel]
        ext = Path(rel).suffix.lower()
        kind = 'video' if ext in VIDEO_EXTS else 'image' if ext in IMAGE_EXTS else 'audio'
        try:
            _, src = inside(self.work, rel, what='素材', example='素材/a.mp4')
        except Bad:
            src = None
        if src is None:
            self.missing.append(rel)
        meta = (self.data.get('media') or {}).get(rel) or {}
        fps, dur = self.fps, float(meta.get('duration') or 0)
        if kind == 'video' and src is not None:
            try:
                p = probe_video(src)
                if p['fps']:
                    fps = p['fps']
                dur = dur or p['duration']
            except Bad:
                pass
        base = safe_name(named(rel))
        n = self.used_names.get(base.lower(), 0)
        while True:
            n += 1
            dst = base if n == 1 else f'{Path(base).stem}_{n}{Path(base).suffix}'
            if dst.lower() in self.taken:
                continue   # 避让出来的名字，正好是另一份素材自己的名字
            there = self.dest / '素材' / dst
            if src is None or dst.lower() not in self.theirs or not there.is_file() or _mark(there) == _mark(src):
                break   # 别的工程指着的、内容又不一样的不能盖：另起一个名字
        self.used_names[base.lower()] = n
        self.taken.add(dst.lower())
        fid = len(self.files) + 1
        info = {'id': f'file-{fid}', 'name': named(rel), 'src': src, 'dst': dst, 'kind': kind, 'fps': fps, 'sec': dur,
                'has_audio': bool(meta.get('has_audio', kind != 'image')) and kind != 'image',
                'w': int(meta.get('width') or self.w) or self.w, 'h': int(meta.get('height') or self.h) or self.h, 'used': False}
        self.files[rel] = info
        return info

    def file_node(self, parent, info):
        if info['used']:
            Sub.add(parent, 'file', id=info['id'])
            return
        info['used'] = True
        f = Sub.add(parent, 'file', id=info['id'])
        Sub.add(f, 'name', info['name'])
        Sub.add(f, 'pathurl', quote(f'素材/{info["dst"]}'))
        rate_node(f, self.tb, self.ntsc)
        Sub.add(f, 'duration', max(1, self.F(info['sec'])) if info['kind'] != 'image' else self.tb * 3600)
        tc_node(f, self.tb, self.ntsc)
        m = Sub.add(f, 'media')
        if info['kind'] != 'audio':
            v = Sub.add(m, 'video')
            sc = Sub.add(v, 'samplecharacteristics')
            rate_node(sc, self.tb, self.ntsc)
            Sub.add(sc, 'width', info['w'])
            Sub.add(sc, 'height', info['h'])
            Sub.add(sc, 'anamorphic', 'FALSE')
            Sub.add(sc, 'pixelaspectratio', 'square')
        if info['has_audio']:
            a = Sub.add(m, 'audio')
            sc = Sub.add(a, 'samplecharacteristics')
            Sub.add(sc, 'depth', 16)
            Sub.add(sc, 'samplerate', SAMPLE_RATE)
            Sub.add(a, 'channelcount', 2)

    def item(self, track, clip, kind, info, enabled, volume=None):
        """往轨道里放一个片段，返回 (节点, 起止帧)；短于一帧的返回 None。"""
        start, end = self.F(clip['start']), self.F(float(clip['start']) + float(clip['duration']))
        if end <= start:
            self.drop('短于一帧的片段（已跳过）')
            return None
        self.n_item += 1
        it = Sub.add(track, 'clipitem', id=f'clipitem-{self.n_item}')
        Sub.add(it, 'masterclipid', f'masterclip-{info["id"][5:]}')
        Sub.add(it, 'name', info['name'])
        Sub.add(it, 'enabled', 'TRUE' if enabled else 'FALSE')
        Sub.add(it, 'duration', max(self.F(info['sec']), end - start) if info['kind'] != 'image' else self.tb * 3600)
        rate_node(it, self.tb, self.ntsc)
        Sub.add(it, 'start', start)
        Sub.add(it, 'end', end)
        src_in = 0 if info['kind'] == 'image' else self.F(clip.get('in') or 0)
        Sub.add(it, 'in', src_in)
        Sub.add(it, 'out', src_in + (end - start))
        self.file_node(it, info)
        if kind == 'audio':
            st = Sub.add(it, 'sourcetrack')
            Sub.add(st, 'mediatype', 'audio')
            Sub.add(st, 'trackindex', 1)
            if volume is not None and abs(volume - 1) > 1e-9:
                fl = Sub.add(it, 'filter')
                ef = Sub.add(fl, 'effect')
                Sub.add(ef, 'name', 'Audio Levels')
                Sub.add(ef, 'effectid', 'audiolevels')
                Sub.add(ef, 'effectcategory', 'audiolevels')
                Sub.add(ef, 'effecttype', 'audiolevels')
                Sub.add(ef, 'mediatype', 'audio')
                p = Sub.add(ef, 'parameter', authoringApp='PremierePro')
                Sub.add(p, 'parameterid', 'level')
                Sub.add(p, 'name', 'Level')
                Sub.add(p, 'valuemin', 0)
                Sub.add(p, 'valuemax', MAX_LEVEL)
                Sub.add(p, 'value', f'{min(MAX_LEVEL, max(0.0, volume)):.5f}')
        return it, (start, end)

    def note_clip(self, c, kind):
        hit = set()
        if abs(float(c.get('speed') or 1) - 1) > 1e-9:
            self.drop('变速（按原速放，入出点按时间线长度算）')
        for k, label in (('reverse', '倒放'), ('transition', '转场'), ('keys', '关键帧'), ('crop', '裁剪'), ('flip_h', '镜像'), ('flip_v', '镜像'),
                         ('alpha_in', '画面渐显渐隐'), ('alpha_out', '画面渐显渐隐'), ('brightness', '亮度对比度饱和度'),
                         ('contrast', '亮度对比度饱和度'), ('saturation', '亮度对比度饱和度'), ('opacity', '不透明度'),
                         ('x', '位置'), ('y', '位置'), ('scale', '缩放'), ('rotation', '旋转'), ('fade_in', '声音淡入淡出'), ('fade_out', '声音淡入淡出')):
            if c.get(k) not in (None, 0, 0.0, False, 1, 1.0, {}):
                hit.add(label)
        for label in sorted(hit):
            self.drop(label)

    def run(self):
        d = self.data
        root = ET.Element('xmeml', version='4')
        seq = Sub.add(root, 'sequence', id='sequence-1')
        Sub.add(seq, 'name', self.name)
        dur_node = Sub.add(seq, 'duration', 0)
        rate_node(seq, self.tb, self.ntsc)
        tc_node(seq, self.tb, self.ntsc)
        media = Sub.add(seq, 'media')
        vid = Sub.add(media, 'video')
        fmt = Sub.add(Sub.add(vid, 'format'), 'samplecharacteristics')
        rate_node(fmt, self.tb, self.ntsc)
        Sub.add(fmt, 'width', self.w)
        Sub.add(fmt, 'height', self.h)
        Sub.add(fmt, 'anamorphic', 'FALSE')
        Sub.add(fmt, 'pixelaspectratio', 'square')
        Sub.add(fmt, 'fielddominance', 'none')
        aud = Sub.add(media, 'audio')
        Sub.add(aud, 'numOutputChannels', 2)
        af = Sub.add(Sub.add(aud, 'format'), 'samplecharacteristics')
        Sub.add(af, 'depth', 16)
        Sub.add(af, 'samplerate', SAMPLE_RATE)
        vtracks, atracks, srts, last = [], [], [], 0
        tracks = [t for t in d['tracks'] if isinstance(t, dict)]
        pending_audio = []   # (视频片段节点, 音频轨节点, ...) 先建视频，再建视频自带声音轨
        for tr in tracks:
            kind, clips = tr.get('kind'), [c for c in tr.get('clips') or [] if isinstance(c, dict)]
            if kind == 'text':
                rows = [(float(c['start']), float(c['duration']), str(c['text'])) for c in clips if str(c.get('text') or '').strip() and not c.get('hidden')]
                if rows:
                    srts.append((tr.get('name') or '字幕', rows))
                if rows:
                    self.drop('文字的字体、位置、描边（文字只在 srt 里，没进 xml）', 0)
                continue
            if kind not in ('video', 'audio'):
                continue
            node = ET.Element('track')
            Sub.add(node, 'enabled', 'FALSE' if (tr.get('hidden') and kind == 'video') or (tr.get('muted') and kind == 'audio') else 'TRUE')
            Sub.add(node, 'locked', 'TRUE' if tr.get('locked') else 'FALSE')
            for c in sorted(clips, key=lambda c: float(c.get('start', 0))):
                if c.get('solid'):
                    self.drop('纯色片段（没有素材，已跳过）')
                    continue
                if not c.get('media'):
                    continue
                self.note_clip(c, kind)
                info = self.media_info(c['media'])
                on = not c.get('hidden')
                if kind == 'video':
                    if info['kind'] == 'audio':
                        raise Bad(f'画面轨「{tr.get("name", "")}」里放了音频文件 {c["media"]}，时间线文件有问题，先修好再出 PR 工程。')
                    got = self.item(node, c, 'video', info, on)
                    if got:
                        last = max(last, got[1][1])
                        pending_audio.append((tr, c, info, got[0], on, len(vtracks) + 1, len(node.findall('clipitem'))))
                else:
                    got = self.item(node, c, 'audio', info, on and not tr.get('muted'), volume=float(c.get('volume') if c.get('volume') is not None else 1))
                    if got:
                        last = max(last, got[1][1])
            (vtracks if kind == 'video' else atracks).append(node)
        # 画面自带的声音：每条有声画面轨配一条声音轨，并和画面片段互相链接
        own_tracks = {}
        for tr, c, info, vnode, on, vt, vc in pending_audio:
            if not info['has_audio'] or tr.get('muted'):
                continue
            vol = float(c.get('volume') if c.get('volume') is not None else 1)
            if vol <= 0:
                continue
            tn = own_tracks.get(id(tr))
            if tn is None:
                tn = ET.Element('track')
                Sub.add(tn, 'enabled', 'TRUE')
                Sub.add(tn, 'locked', 'FALSE')
                own_tracks[id(tr)] = tn
            got = self.item(tn, c, 'audio', info, on, volume=vol)
            if got:
                self.link(vnode, vt, vc, got[0], list(own_tracks.values()).index(tn) + 1, len(tn.findall('clipitem')))
        vtracks = [t for t in vtracks if t.find('clipitem') is not None]
        atracks = [t for t in atracks if t.find('clipitem') is not None]
        for t in vtracks:
            vid.append(t)
        own = list(own_tracks.values())
        for t in own + atracks:
            aud.append(t)
        self.n_video, self.n_audio = len(vtracks), len(own) + len(atracks)
        dur_node.text = str(last)
        for m in d.get('markers') or []:
            if isinstance(m, dict) and isinstance(m.get('t'), (int, float)):
                mk = Sub.add(seq, 'marker')
                Sub.add(mk, 'name', m.get('label') or '')
                Sub.add(mk, 'in', self.F(m['t']))
                Sub.add(mk, 'out', -1)
        self.last = last
        return root, srts, len(own)

    def link(self, vnode, vt, vc, anode, at, ac):
        """画面片段和它自带声音互相写 link（Premiere 导入后保持音画联动）。"""
        pair = (('video', vnode.get('id'), vt, vc), ('audio', anode.get('id'), at, ac))
        for node in (vnode, anode):
            for kind, ref, tno, cno in pair:
                lk = Sub.add(node, 'link')
                Sub.add(lk, 'linkclipref', ref)
                Sub.add(lk, 'mediatype', kind)
                Sub.add(lk, 'trackindex', tno)
                Sub.add(lk, 'clipindex', cno)


def to_bytes(root):
    ET.indent(root, space='  ')
    body = ET.tostring(root, encoding='unicode')
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n' + body + '\n').encode('utf-8')


def self_check(dest, xml_name, files_here=True):
    """把刚写出的 XML 读回来：能解析、路径相对且文件在、起止帧合理。"""
    from urllib.parse import unquote
    out = []
    try:
        root = ET.parse(dest / xml_name).getroot()
    except ET.ParseError as e:
        return [f'不是合法 XML：{e}']
    total = int(root.findtext('sequence/duration') or 0)
    for pu in root.iter('pathurl'):
        raw = unquote(pu.text or '')
        if raw.startswith(('file:', '/')) or ':' in raw[:3] or '..' in raw.split('/'):
            out.append(f'路径不是相对的：{raw}')
        elif files_here and not (dest / raw).is_file():
            out.append(f'文件夹里没有 {raw}')
    for it in root.iter('clipitem'):
        a, b = int(it.findtext('start')), int(it.findtext('end'))
        if not 0 <= a < b <= total:
            out.append(f'{it.findtext("name")} 的起止帧 {a}-{b} 不在 0-{total} 里')
    return out


def howto(name, dest_xml, srts, dropped, notes):
    lines = [f'「{name}」的 PR / 达芬奇工程包', '',
             f'这个文件夹里：{dest_xml}（时间线）、素材 文件夹（用到的全部素材）' + ('、字幕 文件夹（srt）' if srts else '') + '。路径都是相对的，整个文件夹一起搬走就行，别单独拿走 xml。', '',
             'Premiere：文件，导入，选 ' + dest_xml + '。导入后项目面板里会出现一个同名序列。如果提示素材离线，在项目面板选中离线素材，右键「链接媒体」，指到本文件夹的 素材 文件夹，只按文件名匹配。',
             '达芬奇：文件，导入，时间线，选 ' + dest_xml + '，导入窗口里保持「自动将源片段导入媒体池」打开。如果片段显示离线，在媒体池选中它们，右键「重新链接所选片段」，指到本文件夹的 素材 文件夹。', '']
    if srts:
        lines += ['字幕：文字轨没有放进 xml（两个软件对文字的写法不同），每条文字轨出了一份 srt，放在 字幕 文件夹。Premiere 用 文件，导入；达芬奇用 文件，导入，字幕。', '']
    if dropped:
        lines += ['没带过来的东西（xml 里表示不了，或没有做）：'] + [f'- {k}：{v} 处' if v else f'- {k}' for k, v in dropped.items()] + ['']
    lines += notes
    return '\n'.join(lines) + '\n'


class Leftovers:
    """工程文件夹里以前留下的、没处理过的原片（和软件以前截的小片）：不拿走，整个文件夹发出去还是露着。
    只删软件自己放进去的：每次导完在用户文件夹里记下这次复制了哪些、多大、什么时间，下次照着认。没有记录的，名字和内容都一样也不算：可能是用户自己放的。
    项目里正用着的（哪条时间线指着它，或者它就是片源）、同一个文件夹里别的工程指着的，一概不删。这次没复制、工程还指着的（points：文件名 -> (素材, 原来那份)）也不删。认不准的不删，先停下来说清是哪个；成员写了原因就留着照导，记住，不再问。"""

    def __init__(self, work, rel_dir, dest, swap, targets, theirs=(), points=None):
        self.work, self.dest, self.key, self.on = Path(work), dest, rel_dir.lower(), bool(swap.bare)
        self.drop, self.stay = [], []
        own = self.in_use()
        self.used = own | {_real(dest / '素材' / n) for n in theirs}
        for name, src in targets.items():   # 同名的正被项目用着：盖上去就没了
            t = dest / '素材' / name
            if t.is_file() and _real(t) in own and not os.path.samefile(t, src):
                raise Bad(f'{rel_dir}/素材/{name} 是项目里正用着的素材，这次要放进去的另一份和它同名，会把它盖掉。换一个 --out。')
        # 这次不复制，工程指着的名字在文件夹里却是另一份。后期的成片多半是重做以前的，先停一次；别的可能是用户自己换的，照导，说一句
        other = [(name, rel) for name, (rel, src) in (points or {}).items() if name not in targets and not rel.startswith(OWN) and (dest / '素材' / name).is_file() and not alike(dest / '素材' / name, src)]
        self.films = {name: rel for name, rel in other if named(rel) != Path(rel).name}
        self.swapped_in = [dest / '素材' / name for name, rel in other if name not in self.films]
        self.book = self.load()
        was = self.book.get(self.key) or {}
        self.kept = {n: v for n, v in (was.get('kept') or {}).items() if self.same(dest / n, v)}
        if not self.on:
            return
        placed, raws = was.get('files') or {}, {b.get('src') for b in swap.bare}
        for f in self.every():
            rel, top = f.relative_to(dest).as_posix(), f.parent == dest / '素材'
            if top and f.name in targets or rel in self.kept:
                continue
            mark = placed.get(f.name) if top else None
            mine = bool(mark) and self.same(f, mark)
            clip = mine and str(mark.get('rel')).startswith(OWN)
            rel_now, src = (points or {}).get(f.name) or ('', None) if top else ('', None)
            if src and (_mark(f) == _mark(src) or clip and mark.get('rel') == rel_now):
                continue
            raw = self.raw(f, swap.bare)
            if not raw and not clip and not (mine and mark.get('rel') in raws):
                continue
            if _real(f) not in self.used and mine:
                self.drop.append(f)
            elif raw:
                self.stay.append(f)

    def in_use(self):
        """项目里正用着的文件：每条时间线指着的，和每件后期的片源。有一条时间线读不出来，就当里面什么都可能有。"""
        out, self.blind = set(), False
        for p in [*(self.work / '时间线').glob('*.json'), *(self.work / '后期').glob('*/活.json')]:
            try:
                doc = json.loads(p.read_text(encoding='utf-8-sig'))
                rels = [c.get('media') for t in doc.get('tracks') or [] for c in t.get('clips') or []] if p.parent.name == '时间线' else [(doc.get('source') or {}).get('file')]
            except (OSError, ValueError, AttributeError, TypeError, RecursionError):
                self.blind = True
                continue
            out.update(_real(self.work / r) for r in rels if isinstance(r, str) and r)
        return out

    def every(self):
        for folder, dirs, names in os.walk(self.dest):
            dirs[:] = [d for d in dirs if not d.startswith('.')]
            for n in names:
                f = Path(folder, n)
                if f.is_file() and not f.is_symlink():
                    yield f

    @staticmethod
    def same(f, mark):
        try:
            s = f.stat()
            return (s.st_size, s.st_mtime_ns) == (mark.get('size'), mark.get('mtime'))
        except (OSError, AttributeError):
            return False

    @staticmethod
    def raw(f, bare):
        """和哪几份片源内容一样。先比大小，一样大的才读。"""
        size = f.stat().st_size
        near = [b for b in bare if b.get('size') in (None, size)]
        if not near:
            return []
        with f.open('rb') as src:
            sha = hashlib.file_digest(src, 'sha256').hexdigest()
        return [b for b in near if b.get('sha') == sha]

    def names(self, files):
        return '、'.join(f.relative_to(self.dest).as_posix() for f in files)

    def clear(self, rel_dir, good, why):
        """还什么都没写以前调。认不准的先停下；认准了的拿走，占着删不掉的往外抛，由外面说清是哪个。"""
        line, was = ' '.join(why.split()), self.book.get(self.key) or {}
        marks = {n: [_mark(self.dest / '素材' / n), _mark(self.work / rel)] for n, rel in self.films.items()}
        self.why = {n: v['why'] for n, v in (was.get('said') or {}).items() if n in marks and v.get('mark') == marks[n]}   # 同一份以前写过原因、照导过的，不再退
        films = [n for n in marks if n not in self.why]
        fresh = self.unsaid({**{n: marks[n] for n in films}, **{'/' + f.relative_to(self.dest).as_posix(): [_mark(f)] for f in self.stay}})
        out = []
        if films and (not good or any(n in fresh for n in films)):
            out.append(f'这次没有导出剪辑工程。{rel_dir} 里的 {self.names(self.dest / "素材" / n for n in films)} 和后期页现在的成片不是同一份，多半是重做以前的。去掉 --no-copy 再导一次，软件会换成现在的成片，文件夹里那一份会被盖掉；'
                       '如果就是要用文件夹里的这一份，在原来的命令后面加上 --keep-raw "一句原因" 就能照导。这句原因交片时会原样给用户看。')
        if self.stay and (not good or any(n.startswith('/') for n in fresh)):
            ours = [f for f in self.stay if self.blind or _real(f) in self.used]   # 有一条时间线读不出来，就当可能正用着，不叫人挪
            rest = [f for f in self.stay if f not in ours]
            out += [
                *[f'这次没有导出剪辑工程。{rel_dir} 里有没处理过的原片：{self.names(ours)}。这些文件是项目正在用的素材，不要挪走，也不要删。请用 --out 换一个文件夹再导；'
                  '如果确实要导在这个文件夹里，在原来的命令后面加上 --keep-raw "一句原因" 就能照导，这些文件会原样留着。'] * bool(ours),
                *[f'这次没有导出剪辑工程。{rel_dir} 里有没处理过的原片：{self.names(rest)}。软件没法确定是不是自己放进去的，所以没有删，也没有动别的文件。'
                  '请把这些文件挪到别处，或者用 --out 换一个文件夹再导；如果确实要留在里面，在原来的命令后面加上 --keep-raw "一句原因" 就能照导，这些文件会原样留着。'] * bool(rest)]
        if out:
            raise Bad('\n'.join(out))
        self.why.update({n: line for n in films})
        for f in self.drop:
            f.unlink()
        noted = [f'{self.names(self.dest / "素材" / n for n in self.films if self.why[n] == w)} 和后期页现在的成片不是同一份，已按写的原因照用文件夹里的：「{w}」。这句原因会原样给用户看。' for w in dict.fromkeys(self.why.values())]
        noted += [f'这几个文件和项目里的不是同一份，工程用的是文件夹里的：{self.names(self.swapped_in)}。'] if self.swapped_in else []
        said = noted + [f'上次导出时软件放进工程文件夹、这次用不着的文件已经拿走：{self.names(self.drop)}。项目里原来的素材没有动。'] * bool(self.drop)
        if self.on:
            self.kept.update({f.relative_to(self.dest).as_posix(): dict(_mark(f), why=line) for f in self.stay})
            said += [f'{n} 是没处理过的原片，已按你写的原因留在工程文件夹里：「{v.get("why")}」。回话里请告诉用户，发给别人之前先看一眼。' for n, v in self.kept.items()]
        if films or self.stay:   # 原因记住：没换过的，下次不带原因也照导
            self.book[self.key] = dict(self.book.get(self.key) or {}, said={n: dict(mark=marks[n], why=w) for n, w in self.why.items()}, kept=self.kept)
            self.save()
        return said

    def file(self):
        box = records(self.work)
        return box / '导工程放进去的.json' if box else None

    def load(self):
        try:
            d = json.loads(self.file().read_text(encoding='utf-8'))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError, AttributeError):
            return {}

    def unsaid(self, now):
        """这几处还没跟成员说过的，说过的不算。没说过的先停一次再说：它为别的事写的原因，不能连这一处也放行。记不下来的当说过了，不让它来回退。"""
        was = self.book.get(self.key) or {}
        new = {n for n, m in now.items() if (was.get('told') or {}).get(n) != m}
        if new:
            self.book[self.key] = dict(was, told={**(was.get('told') or {}), **now})
        return new if new and self.save() else set()

    def note(self, placed):
        """导好了：记下这次放进去的。别的集也导在这个文件夹里的，它们的照旧留着。记不下来不影响这次导的，下次认不准就会停下来问。"""
        if not self.file():
            return
        was = self.book.get(self.key) or {}   # 没做过后期的也记：以后打了码再导进来，认得出哪些是自己放的
        old = {n: v for n, v in (was.get('files') or {}).items() if self.same(self.dest / '素材' / n, v)}
        self.book[self.key] = dict({k: was[k] for k in ('told', 'said') if k in was}, files={**old, **{n: dict(_mark(self.dest / '素材' / n), rel=rel) for n, rel in placed.items()}}, kept=self.kept)
        self.save()

    def save(self):
        try:
            f = self.file()
            f.parent.mkdir(parents=True, exist_ok=True)
            spare = f.with_name(f.name + '.tmp')
            spare.write_text(json.dumps(self.book, ensure_ascii=False), encoding='utf-8')
            os.replace(spare, f)
            return True
        except (OSError, AttributeError):   # 没设用户文件夹的，没有地方记
            return False


CLIPS = '时间线/处理过的素材/导工程用/'
OWN = (CLIPS, '时间线/倒放/')   # 软件自己截的、倒好的小片：文件名里带着指纹，内容变了名字就变


def pointed(dest, mine):
    """这个文件夹里别的工程（几集导在一起的）指着哪些素材：文件名，小写。读不出来的那份不猜。"""
    out = set()
    for f in dest.glob('*.xml') if dest.is_dir() else []:
        if f.name.lower() == mine.lower():
            continue
        try:
            urls = [unquote(p.text or '') for p in ET.parse(f).getroot().iter('pathurl')]
        except (OSError, ET.ParseError):
            continue
        out.update(u.split('/', 1)[1].lower() for u in urls if u.startswith('素材/'))
    return out


def _real(p):
    return os.path.normcase(os.path.realpath(p))


def _mark(f):
    s = f.stat()
    return dict(size=s.st_size, mtime=s.st_mtime_ns)


def older(data, films, whys):
    rels, out = {rel: name for name, rel in films.items()}, []
    for t in data.get('tracks') or []:
        for c in t.get('clips') or [] if t.get('kind') == 'video' and not t.get('hidden') else []:
            if c.get('media') in rels and not c.get('hidden'):
                a = float(c['start'])
                out.append(dict([('from', round(a, 1)), ('to', round(a + float(c['duration']), 1))], file=rels[c['media']], why=whys[rels[c['media']]], older=True))
    return out


def alike(a, b):
    """两份文件内容一样。大小、时间都一样的就当一样（复制时带着时间）；只有时间不同的才读。"""
    x, y = _mark(a), _mark(b)
    if x == y or x['size'] != y['size']:
        return x == y
    with open(a, 'rb') as f, open(b, 'rb') as g:
        return hashlib.file_digest(f, 'sha256').digest() == hashlib.file_digest(g, 'sha256').digest()


def build(work, source, out, copy_media, allow_missing, why=''):
    norm, stem, data = load_timeline(work, source)
    name = str(data.get('name') or stem)
    rel_dir, dest = out_path(work, out, f'交付/PR工程/{safe_name(stem)}')
    if dest.exists() and not dest.is_dir():
        raise Bad(f'{rel_dir} 已经是一个文件了，输出要是一个文件夹。换个 --out。')
    try:   # 选过「用这一版」的几段换成处理好的画面；换不上的先退一次
        swap = mended(work, data, stem, 'pr', why)
        data = swap.doc
    except Held as e:
        raise Bad(str(e)) from None
    xml_name = f'{safe_name(stem)}.xml'
    theirs = pointed(dest, xml_name)
    ex = Exporter(work, data, name, dest, copy_media, theirs)
    root, srts, n_own = ex.run()
    if ex.missing and not allow_missing:
        miss = sorted(set(ex.missing))
        raise Bad(f'时间线用到的 {len(miss)} 个素材在项目里找不到：{"、".join(miss[:6])}{"……" if len(miss) > 6 else ""}。补齐后再出；只想先要 xml 看结构就加 --allow-missing。')
    if not ex.n_item:
        raise Bad(f'{norm} 里没有能导出的片段（画面轨和声音轨上没有带素材的片段）。')
    old = Leftovers(work, rel_dir, dest, swap, {i['dst']: i['src'] for i in ex.files.values() if i['src'] is not None and copy_media}, theirs,
                    {i['dst']: (rel, i['src']) for rel, i in ex.files.items() if i['src'] is not None})
    swept = old.clear(rel_dir, swap.good, why)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / xml_name).write_bytes(to_bytes(root))
    copied = 0
    if copy_media:
        (dest / '素材').mkdir(exist_ok=True)
        for rel, info in ex.files.items():
            if info['src'] is not None:
                target = dest / '素材' / info['dst']
                if not target.exists() or _mark(target) != _mark(info['src']):   # 两份一样大的也分得开：复制时带着修改时间
                    shutil.copy2(info['src'], target)
                copied += 1
        old.note({i['dst']: rel for rel, i in ex.files.items() if i['src'] is not None})
    names = []
    for tname, rows in srts:
        fn = f'{safe_name(stem)}_{safe_name(tname)}.srt'
        write_srt(dest / '字幕' / fn, rows)
        names.append(fn)
    dropped = {k: v for k, v in ex.dropped.items()}
    notes = swap.written()
    aged = older(data, old.films, old.why)   # 照用文件夹里那一份的是哪几秒：写进说明，交片时对用户说
    if aged:
        notes += ['以下片段用的是工程文件夹里原来的那份画面，和后期页现在的不是同一份，发出去之前请先看一眼：', *(f'- 第 {x["from"]:g} 秒到 {x["to"]:g} 秒的「{x["file"]}」，成员写的原因：「{x["why"]}」' for x in aged), '']
    if ex.missing:
        notes.append('注意：有素材在导出时没找到，xml 里按名字留了位置，打开后会显示离线：' + '、'.join(sorted(set(ex.missing))))
    (dest / KEEP_DOC).write_bytes(howto(name, xml_name, names, dropped, notes).encode('utf-8'))
    text = (f'已出 PR 工程文件夹 {rel_dir}：{xml_name}（FCP7 XML，{ex.w}×{ex.h}，{ex.tb}{" NTSC（" + format(ex.fps, ".3f") + " 帧）" if ex.ntsc else " 帧"}，'
            f'共 {ex.last} 帧、{stamp(ex.last / ex.fps)}）、素材 {copied} 份、字幕 srt {len(names)} 份、{KEEP_DOC}。'
            f'画面轨 {ex.n_video} 条，声音轨 {ex.n_audio} 条（其中 {n_own} 条是画面自带的声音）。空轨没有导出。')
    text += ''.join('\n' + s for s in [*swap.said(), *swept])
    swap.kept = [*swap.kept, *aged]
    noted(work, stem, rel_dir, 'pr', swap)
    if dropped:
        text += '\n没带过来的：' + '；'.join(f'{k}{" " + str(v) + " 处" if v else ""}' for k, v in dropped.items()) + '。这些在 Premiere 或达芬奇里要手动补。'
    problems = self_check(dest, xml_name, copy_media and not ex.missing)
    if problems:
        raise Bad('XML 写出来后自检没过，已经出的文件夹先别用：' + '；'.join(problems[:5]))
    text += ('\n自检过了：XML 能解析，素材路径都是相对的' + ('，指向的文件都在文件夹里' if copy_media and not ex.missing else '（有素材没复制进来，没查文件在不在）')
             + '，每个片段的起止帧都在序列长度之内。还没有在 Premiere 或达芬奇里实际导入过，第一次导入时请看一眼时间线是否对得上。')
    return text
