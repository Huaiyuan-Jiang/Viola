"""补的时间线命令：纯色片段、合并字幕、撤销和重做、贴边对齐、颜色标签、字体清单、找回素材。

写法和 ops.py 里的命令一样：拿这一集的锁、查、改、原子写回、记现场记录，查不过就照实说、文件一个字不动。
ops.py 末尾把这里的 COMMANDS 并进去，cut add 遇到「纯色:#颜色」交给 add_solid。
"""
import json
import math
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import history, live, new_files, ops, unmasked, wrap
from .ops import Bad, EPS, r6, sec
from .temp_folder import TempFolder

# 现场记录里的短词
ops.WORDS.update({'attr.keep_pitch': '变速不变调', 'attr.pitch': '变调', 'attr.label': '颜色标签'})
# 没改成时给用户看的那句借 op.set、op.add（用 WORDS 里现成的 op.* 那几句，不另起）
ops.OP_WORDS.update(merge='set', undo='set', redo='set', align='set', label='set', relink='set', fonts='set', compound='add')
ops.WORDS.update({'attr.underline': '下划线', 'attr.vertical': '竖排', 'attr.letter_spacing': '字间距', 'attr.line_spacing': '行间距',
                  'attr.shadow_color': '阴影颜色', 'attr.shadow_angle': '阴影角度', 'attr.shadow_distance': '阴影距离', 'attr.shadow_blur': '阴影模糊'})

SOLID = re.compile(r'(?:solid|纯色)[:：]\s*#?([0-9a-fA-F]{6})')
SAFE = 0.05   # 安全区：四边各留画布的 5%


def solid_color(media):
    m = SOLID.fullmatch(str(media or '').strip())
    return '#' + m[1].lower() if m else None


# ---------- 纯色片段 ----------

def add_solid(work, me, a, sets, batch=None):
    """cut add 集名 纯色:#ff0000 --dur 3 [--track v2] [--at 秒|end] [键=值 …]：整块画布一个颜色的片段，没有声音。"""
    color = solid_color(a.media)
    name, _, _ = ops.episode(work, a.episode)
    if a.inn.strip() not in ('0', '0.0', ''):
        raise Bad('纯色片段没有素材，不用写 --in。')
    dur = ops.number(a.dur, '--dur') if a.dur else 3.0
    if dur <= EPS:
        raise Bad('--dur 要大于 0。')
    bad = [k for k, _ in sets if k not in ('x', 'y', 'scale', 'rotation', 'opacity', 'alpha_in', 'alpha_out', 'alpha_in_curve', 'alpha_out_curve',
                                           'keys', 'hidden', 'group', 'shot', 'label', 'transition', 'mask', 'brightness', 'contrast', 'saturation')]
    if bad:
        raise Bad(f'纯色片段没有 {"、".join(bad)}（它没有素材和声音）。能写的是位置、缩放、不透明度、渐显渐隐、蒙版、转场这些画面属性。')

    def plan(doc):
        t = ops.track_of(doc, a.track) if a.track else ops.first(doc, 'video', main=True)
        if t is None or t['kind'] != 'video':
            raise Bad(f'纯色片段要放在画面轨上（cut show {name} 看编号，比如 v1）。')
        start = ops.where(t, a.at)
        cid = ops.new_id(doc)
        clip = dict(id=cid, start=start, duration=r6(dur), media='', solid=color, **{'in': 0})
        clip = ops.apply_sets('video', clip, sets)
        ops.free(t, start, clip['duration'])
        cv = doc.get('canvas') or {}
        what = f'往{ops.lane(t)}放纯色画面 {color}，用 {ops.s1(clip["duration"])} 秒'
        return dict(what=what, track=t['id'], at=start, dur=clip['duration'], tracks=[t['id']], new=cid,
                    apply=lambda d: ops.place(ops.track_of(d, t['id']), clip),
                    say=lambda d: '放好了：' + ops.placed(d, cid, f'（纯色 {color}，原大是整块画布 {cv.get("width")}×{cv.get("height")}，没有声音）')
                    + ops.rev(d) + f'换颜色先 cut rm {name} {cid}，再放一段新的。')
    return ops.step(work, me, name, 'add', plan, a.why, a.force, batch=batch, near=dict(track=a.track, at=a.at))


# ---------- 合并字幕 ----------

def _cjk(ch):
    return bool(ch) and (ord(ch) >= 0x2E80 or 0xFF00 <= ord(ch) <= 0xFFEF)


def cmd_merge(work, me, argv):
    p = ops.parser('merge')
    p.add_argument('ids', nargs='+')
    p.add_argument('--newline', action='store_true')
    a = p.parse_args(argv)
    name, _, _ = ops.episode(work, a.episode)
    ids = list(dict.fromkeys(a.ids))
    if len(ids) < 2:
        raise Bad(f'至少写两条字幕的编号，比如 cut merge {name} c_ab12 c_ab13。先用 cut show {name} t1 查编号。')

    def plan(doc):
        found = [ops.clip_of(doc, cid) for cid in ids]
        t = found[0][0]
        if any(tt is not t for tt, _ in found):
            raise Bad('要合并的字幕不在同一条轨上，没有改。合并只做同一条文字轨上挨着的几条。')
        if t['kind'] != 'text':
            raise Bad(f'{ops.label(t)} 不是文字轨。合并只给字幕和文字用；画面要连起来用 cut trim 或 cut rm。')
        clips = sorted((c for _, c in found), key=lambda c: c['start'])
        order = [c['id'] for c in t['clips']]
        at = sorted(order.index(c['id']) for c in clips)
        if at != list(range(at[0], at[0] + len(at))):
            between = [cid for cid in order[at[0]:at[-1] + 1] if cid not in ids]
            raise Bad(f'这几条中间还夹着 {"、".join(between)}，没有改。把它也写进来一起合，或者只合挨着的。')
        keyed = [c['id'] for c in clips[1:] if c.get('keys')]
        if keyed:
            raise Bad(f'{"、".join(keyed)} 打了关键帧，合进第一条会丢掉，没有改。先 cut set {name} {keyed[0]} keys=none 去掉再合。')
        text = clips[0]['text']
        for c in clips[1:]:
            joiner = '\n' if a.newline else '' if _cjk(text.rstrip()[-1:]) or _cjk(c['text'].lstrip()[:1]) else ' '
            text = text.rstrip() + joiner + c['text'].lstrip()
        first, last = clips[0], clips[-1]
        merged = dict(first, text=text, duration=r6(last['start'] + last['duration'] - first['start']))
        for k in ('alpha_out', 'alpha_out_to', 'alpha_out_curve', 'alpha_out_part'):
            merged.pop(k, None)
            if k in last:
                merged[k] = last[k]
        gone = [c['id'] for c in clips[1:]]
        lines = wrap.line_count(doc, merged)
        chars = len(re.sub(r'\s', '', text))
        short = text.replace('\n', ' ')
        what = f'把 {len(clips)} 条字幕合成一条「{short[:12]}{"…" if len(short) > 12 else ""}」'

        def apply(d):
            tt = ops.track_of(d, t['id'])
            tt['clips'] = [merged if c['id'] == first['id'] else c for c in tt['clips'] if c['id'] not in gone]

        def say(d):
            warn = (f'按画面宽估要折成 {lines} 行，超过两行：要分开就 cut split {name} {first["id"]} --at 秒，'
                    f'或者把字改小（size=）、加宽（line_width=）。') if lines > wrap.MOST else ''
            return (f'合好了：{first["id"]}「{short[:40]}{"…" if len(short) > 40 else ""}」在 {t["id"]} 的 {sec(first["start"])} 到 '
                    f'{sec(first["start"] + merged["duration"])} 秒，共 {chars} 个字，按画面宽估折成 {lines} 行；{"、".join(gone)} 已并进去，样式照 {first["id"]}。'
                    + warn + ops.rev(d))
        return dict(what=what, track=t['id'], clip=first['id'], at=first['start'], dur=merged['duration'], tracks=[t['id']], apply=apply, say=say)
    return ops.step(work, me, name, 'merge', plan, a.why, a.force, near=dict(clip=ids[0]))


# ---------- 撤销、重做 ----------

def _beijing(at):
    try:
        t = datetime.fromisoformat(str(at).replace('Z', '+00:00'))
        return (t.astimezone(timezone(timedelta(hours=8)))).strftime('%m-%d %H:%M:%S')
    except ValueError:
        return str(at)[:19]


def _why_of(work, name, change):
    """现场记录里做出这一步的那一行 done（同一位、同一句、时间紧跟着改动记录）：回当时写的原因，查不到回空串。"""
    from . import word_files
    try:
        at = datetime.fromisoformat(str(change.get('at')).replace('Z', '+00:00')).timestamp()
    except ValueError:
        return ''
    best = None
    for suffix in ('.live.jsonl', '.live.1.jsonl'):
        try:
            text = word_files.text(work, f'.creator/cut/{name}{suffix}')
        except (Bad, OSError, ValueError):
            continue
        for line in text.splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if (isinstance(row, dict) and row.get('phase') == 'done' and row.get('what') == change.get('what')
                    and row.get('title') == change.get('by') and isinstance(row.get('t'), (int, float)) and -1 <= row['t'] - at <= 60):
                if best is None or row['t'] - at < best[0]:
                    best = (row['t'] - at, str(row.get('why') or ''))
    return best[1] if best else ''


def _redo_file(work, name):
    return history._box(work, name) / 'redo.json'


def _redo_stack(work, name):
    try:
        data = json.loads(_redo_file(work, name).read_text(encoding='utf-8'))
        return [r for r in data if isinstance(r, dict) and history.ID.fullmatch(str(r.get('after'))) and history.ID.fullmatch(str(r.get('before')))]
    except (OSError, ValueError, TypeError):
        return []


def _save_stack(work, name, stack):
    path = _redo_file(work, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    live.save(path, json.dumps(stack[-50:], ensure_ascii=False).encode('utf-8'))


def _commit(work, name, path, me, cur, cur_id, doc, op, what):
    """把 doc 写成这一集的新一版（版号接着当前往上加），和 history 的恢复同一套保存、守轨和现场记录。回写进去的内容摘要。"""
    old = {t['id']: t for t in cur['tracks']}
    new = {t['id']: t for t in doc['tracks']}
    touched = sorted(k for k in old.keys() | new.keys() if old.get(k) != new.get(k))
    for k in touched:
        if k in old:
            ops.open_track(old[k])
    ops.guard(work, name, me, touched, False)
    doc['revision'] = int(cur.get('revision') or 0) + 1
    doc['updated_at'] = datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
    doc['updated_by'] = me['title']
    data = json.dumps(doc, ensure_ascii=False, indent=1, allow_nan=False).encode('utf-8')
    live.register(work, name, me, touched)
    before = live.snapshot(cur, me)
    changes = live.clip_changes(before, doc)
    history.save(path, data, expected=cur_id)
    try:
        live.note(work, name, me, 'done', op, what=what, rev=doc['revision'], **changes)
    except OSError:
        pass
    return history._id(data), touched


def cmd_undo(work, me, argv):
    p = ops.parser('undo')
    p.add_argument('--redo', action='store_true')
    a = p.parse_args(argv)
    name, _, path = ops.episode(work, a.episode)
    with history._lock(work, name):
        raw = history._raw(path)
        cur_id, cur = history._id(raw), history._doc(raw, name)
        stack = _redo_stack(work, name)
        if a.redo:
            if not stack or stack[-1]['after'] != cur_id:
                raise Bad('没有能重做的：上一次撤销以后这一集又改过（或者没撤销过）。用 cut show 看现在的样子。')
            top = stack.pop()
            if top.get('by') and top['by'] != me['title']:
                raise Bad(f'这一步是「{top["by"]}」撤掉的，不是你撤的，没有重做。')
            doc = history._version(work, name, top['before'])
            written, touched = _commit(work, name, path, me, cur, cur_id, doc, 'redo', f'重做「{top.get("what", "")[:40]}」')
            if stack:   # 重做另存了一版：下一步重做从这一版接着走
                stack[-1]['after'] = written
            _save_stack(work, name, stack)
            return (f'重做了「{top.get("what", "")}」，改回撤销前的样子（动到 {"、".join(touched) or "没有轨"}）。'
                    f'现在是第 {doc["revision"]} 版。' + (f'还能再重做 {len(stack)} 步。' if stack else ''))
        changes = [c for c in cur.get('changes') or [] if isinstance(c, dict)]
        if not changes:
            raise Bad('这一集没有改动记录，没有能撤的。')
        last = changes[-1]
        by = str(last.get('by') or '')
        if by != me['title']:
            raise Bad(f'上一步是「{by or "不明"}」在北京时间 {_beijing(last.get("at"))} 做的「{last.get("what", "")}」，不是你做的，没有撤。'
                      f'要撤先跟它说清楚（tell），或者自己用 cut set、cut rm 把要改的地方改回来。')
        if len(changes) < 2:
            raise Bad('上一步是新建这一集，撤了就没有这一集了，没有撤。不要这一集就跟用户说。')
        prev = changes[-2]
        found = [v for v in history._versions(work, name, cur_id)['versions']
                 if v['at'] == str(prev.get('at') or '')[:40] and v['by'] == str(prev.get('by') or '')[:80]]
        target = None
        for v in found:
            doc = history._version(work, name, v['id'])
            if [c for c in doc.get('changes') or [] if isinstance(c, dict)][-1:] == [prev]:
                target = doc
                break
        if target is None:
            raise Bad('找不到这一步之前那一版的存档（可能是在剪辑页存档功能之前改的），没有撤。用 cut history list '
                      f'{name} 看有哪些存档，或者用 cut set、cut rm 把要改的地方改回来。')
        why = _why_of(work, name, last)
        written, touched = _commit(work, name, path, me, cur, cur_id, target, 'undo', f'撤销「{str(last.get("what", ""))[:40]}」')
        stack = (stack if stack and stack[-1]['after'] == cur_id else []) + [dict(after=written, before=cur_id, what=str(last.get('what', '')), by=me['title'])]
        _save_stack(work, name, stack)
        return (f'撤掉了第 {cur["revision"]} 版那一步「{last.get("what", "")}」' + (f'（当时写的原因：{why}）' if why else '（当时没写原因）')
                + f'，动到 {"、".join(touched) or "没有轨"}，内容回到它之前那一版（{_beijing(prev.get("at"))} 「{prev.get("what", "")}」之后的样子）。'
                f'现在是第 {target["revision"]} 版。再撤一步就再发一次 cut undo {name}；撤错了用 cut undo {name} --redo。')


# ---------- 贴边对齐 ----------

SIDES = {'left': 'left', 'right': 'right', 'top': 'top', 'bottom': 'bottom', 'center': 'center', 'middle': 'center',
         '左': 'left', '右': 'right', '上': 'top', '顶': 'top', '下': 'bottom', '底': 'bottom', '中': 'center', '居中': 'center'}


def _sides(text):
    words = [w for w in re.split(r'[\s,，、+\-_/]+', text.lower()) if w]
    out = []
    for w in words:
        if w in SIDES:
            out.append(SIDES[w])
        elif all(ch in SIDES for ch in w):   # 左上、右下、居中 之类连写的中文
            out += [SIDES[ch] for ch in w]
        else:
            raise Bad(f'{text} 看不懂。贴边写 left、right、top、bottom、center（或 左、右、上、下、中），可以两个连用，比如 left,top 或 左上。')
    xs, ys = {s for s in out if s in ('left', 'right')}, {s for s in out if s in ('top', 'bottom')}
    if len(xs) > 1 or len(ys) > 1:
        raise Bad('左右只能挑一边、上下只能挑一边。')
    x = xs.pop() if xs else 'center' if 'center' in out else None
    y = ys.pop() if ys else 'center' if 'center' in out else None
    return x, y


def _margin(text, size):
    t = str(text).strip().lower()
    try:
        if t.endswith('%'):
            v = float(t[:-1]) / 100 * size
        else:
            v = float(t[:-2] if t.endswith('px') else t)
    except ValueError:
        raise Bad(f'--margin {text} 看不懂：写像素数（40 或 40px）或画布的百分比（5%）。') from None
    if not math.isfinite(v) or not 0 <= v <= size / 2:
        raise Bad(f'--margin 要在 0 到画布一半（{int(size / 2)} 像素）之间。')
    return v


def box_of(work, doc, t, c):
    """片段在画布上的大小（像素，未转前的宽高和转过以后外框的宽高）。字是估的（照 wrap.py 的字宽表），画面按素材大小算。"""
    W, H = doc['canvas']['width'], doc['canvas']['height']
    scale = c.get('scale', 1)
    if t['kind'] == 'text':
        px = c.get('size', 8) * 7.5 * min(W, H) / 1080
        lines = wrap.wrap_lines(c.get('text') or '', px, (c.get('line_width') or 0.82) * W, c.get('letter_spacing'))
        w = max(wrap.text_width(ln, px, c.get('letter_spacing')) for ln in lines)
        h = len(lines) * px * 1.25
        if c.get('bg_alpha', 0) > 0:
            w, h = w + px * 0.5, h + px * 0.3
        exact = False
    elif c.get('adjust'):   # 调节片段没有画面，只管这段时间里下面画面的调色
        raise Bad(f'{c["id"]} 是调节片段，没有画面，不用贴边：它管的是这段时间里下面所有画面的调色。要贴边的是有画面的片段或字。')
    elif c.get('solid'):   # 纯色片段原大就是整块画布（和 player.js、export.cjs 一样），缩放以后才有边可贴
        w, h, exact = W, H, True
    else:
        info = ops.known(doc, c.get('media')) or ops.probe(ops.project_entry(work, c['media'])) or {}
        mw, mh = info.get('width'), info.get('height')
        if not mw or not mh:
            raise Bad(f'读不出 {c.get("media")} 的画面大小，没法算贴边的位置。')
        cr = c.get('crop') or {}
        cw, ch = mw * (1 - cr.get('l', 0) - cr.get('r', 0)), mh * (1 - cr.get('t', 0) - cr.get('b', 0))
        fit = min(W / cw, H / ch)
        w, h = cw * fit, ch * fit
        exact = True
    w, h = w * scale, h * scale
    rad = math.radians(c.get('rotation', 0))
    bw, bh = abs(w * math.cos(rad)) + abs(h * math.sin(rad)), abs(w * math.sin(rad)) + abs(h * math.cos(rad))
    return bw, bh, exact


def cmd_align(work, me, argv):
    p = ops.parser('align')
    p.add_argument('ids', nargs='+')
    p.add_argument('--margin', default='0')
    p.add_argument('--safe', action='store_true')
    a = p.parse_args(argv)
    *ids, where_to = a.ids
    name, _, _ = ops.episode(work, a.episode)
    if not ids:
        raise Bad(f'写法：cut align {name} 片段编号 [片段编号 …] left,top [--margin 40] [--safe]。')
    sx, sy = _sides(where_to)
    if a.safe and a.margin.strip() not in ('0', ''):
        raise Bad('--safe 已经是留出 5% 安全区，不用再写 --margin。')

    def plan(doc):
        W, H = doc['canvas']['width'], doc['canvas']['height']
        mx = W * SAFE if a.safe else _margin(a.margin, W)
        my = H * SAFE if a.safe else _margin(a.margin, H)
        done, rows, tracks = [], [], []
        for cid in dict.fromkeys(ids):
            t, c = ops.clip_of(doc, cid)
            if t['kind'] == 'audio':
                raise Bad(f'{cid} 是声音片段，没有画面位置。')
            keyed = [k for k, s in (('x', sx), ('y', sy)) if s and (c.get('keys') or {}).get(k)]
            if keyed:
                raise Bad(f'{cid} 的 {"、".join(keyed)} 打了关键帧，写死的位置不起作用，没有改。要贴边先 cut key 去掉这几颗关键帧，或者改关键帧的值。')
            bw, bh, exact = box_of(work, doc, t, c)
            fresh = dict(c)
            if sx:
                cx = W / 2 if sx == 'center' else mx + bw / 2 if sx == 'left' else W - mx - bw / 2
                fresh['x'] = r6((cx - W / 2) / (W / 2))
            if sy:
                cy = H / 2 if sy == 'center' else my + bh / 2 if sy == 'top' else H - my - bh / 2
                fresh['y'] = r6((H / 2 - cy) / (H / 2))
            cx, cy = W / 2 + fresh.get('x', 0) * W / 2, H / 2 - fresh.get('y', 0) * H / 2
            l, r, top, bot = cx - bw / 2, cx + bw / 2, cy - bh / 2, cy + bh / 2
            safe = [W * SAFE - l, r - W * (1 - SAFE), H * SAFE - top, bot - H * (1 - SAFE)]   # 正数是伸出安全区多少
            out = [n for n, v in zip('左右上下', safe) if v > 0.5]
            spill = [n for n, v in zip('左右上下', (-l, r - W, -top, bot - H)) if v > 0.5]
            rows.append(f'{cid}：x={fresh.get("x", 0):.4g} y={fresh.get("y", 0):.4g}，{"" if exact else "估计"}外框 {l:.0f} 到 {r:.0f} × {top:.0f} 到 {bot:.0f} 像素'
                        f'（{bw:.0f}×{bh:.0f}，画布 {W}×{H}），离边 左 {l:.0f} 右 {W - r:.0f} 上 {top:.0f} 下 {H - bot:.0f}'
                        + (f'；出画：{"、".join(spill)}边' if spill else '')
                        + (f'；伸出 5% 安全区：' + '、'.join(f'{n} {v:.0f}' for n, v in zip('左右上下', safe) if v > 0.5) + ' 像素' if out else '；在 5% 安全区里'))
            done.append((t['id'], cid, fresh))
            tracks.append(t['id'])

        def apply(d):
            for tid, cid, fresh in done:
                tt, cc = ops.clip_of(d, cid)
                tt['clips'][tt['clips'].index(cc)] = fresh
        first = done[0][2]
        side = '、'.join(x for x in ({'left': '左', 'right': '右', 'center': '水平居中'}.get(sx), {'top': '上', 'bottom': '下', 'center': '垂直居中'}.get(sy)) if x)
        return dict(what=f'把 {len(done)} 个片段贴{side}', track=done[0][0], clip=done[0][1], at=first['start'], dur=first['duration'],
                    tracks=list(dict.fromkeys(tracks)), apply=apply,
                    say=lambda d: f'贴好了（{side}，离边 {mx:.0f}×{my:.0f} 像素）：\n' + '\n'.join(rows) + '\n' + ops.rev(d)
                    + ('字的外框是照字宽表估的，差一成以内；要准就导出一帧看。' if any(t['kind'] == 'text' for t in (ops.clip_of(d, i)[0] for _, i, _ in done)) else ''))
    return ops.step(work, me, name, 'align', plan, a.why, a.force, near=dict(clip=ids[0]))


# ---------- 颜色标签 ----------

LABELS = {'red': '红', 'orange': '橙', 'yellow': '黄', 'green': '绿', 'cyan': '青', 'blue': '蓝', 'purple': '紫', 'pink': '粉', 'gray': '灰'}
LABEL_OF = {**{v: k for k, v in LABELS.items()}, **{k: k for k in LABELS}, 'grey': 'gray', '红色': 'red', '橙色': 'orange', '黄色': 'yellow',
            '绿色': 'green', '青色': 'cyan', '蓝色': 'blue', '紫色': 'purple', '粉色': 'pink', '灰色': 'gray'}


def label_value(v):
    key = LABEL_OF.get(str(v).strip().lower()) if isinstance(v, str) else None
    if not key:
        raise Bad(f'颜色标签只有 {"、".join(f"{k}（{z}）" for k, z in LABELS.items())}，你写的是 {v!r}。去掉写 label=none。')
    return key


def cmd_label(work, me, argv):
    p = ops.parser('label')
    p.add_argument('color')
    p.add_argument('ids', nargs='*')
    a = p.parse_args(argv)
    name, rel, path = ops.episode(work, a.episode)
    clear = a.color.strip().lower() in ('none', 'null', '无', '去掉')
    key = None if clear else label_value(a.color)
    if not a.ids:
        if clear:
            raise Bad(f'去掉标签要写片段编号：cut label {name} none c_ab12 c_ab13。')
        doc = ops.load_doc(path, rel)
        hits = [(t, c) for t in doc['tracks'] for c in t['clips'] if c.get('label') == key]
        if not hits:
            return f'这一集没有标成{LABELS[key]}色（{key}）的片段。用 cut label {name} {key} 片段编号 … 标上。'
        return f'标成{LABELS[key]}色的有 {len(hits)} 段：\n' + '\n'.join(
            f'{c["id"]}（{t["id"]}，{sec(c["start"])} 到 {sec(c["start"] + c["duration"])} 秒）{ops.piece_name(t, c)}' for t, c in hits)
    ids = list(dict.fromkeys(a.ids))

    def plan(doc):
        found = [ops.clip_of(doc, cid) for cid in ids]
        tracks = list(dict.fromkeys(t['id'] for t, _ in found))
        what = (f'去掉 {len(ids)} 个片段的颜色标签' if clear else f'把 {len(ids)} 个片段标成{LABELS[key]}色')

        def apply(d):
            for cid in ids:
                _, c = ops.clip_of(d, cid)
                c.pop('label', None) if clear else c.update(label=key)
        t0, c0 = found[0]
        return dict(what=what, track=t0['id'], clip=c0['id'], at=c0['start'], dur=c0['duration'], tracks=tracks, apply=apply,
                    say=lambda d: what + f'（{"、".join(ids)}）。时间线上片段顶上有一道色条，成片里不显示。' + ops.rev(d)
                    + ('' if clear else f'以后用 cut label {name} {key} 列出这些片段。'))
    return ops.step(work, me, name, 'label', plan, a.why, a.force, near=dict(clip=ids[0]))


# ---------- 字体 ----------

ZH_FONTS = {'微软雅黑': 'Microsoft YaHei', '黑体': 'SimHei', '宋体': 'SimSun', '新宋体': 'NSimSun', '楷体': 'KaiTi', '仿宋': 'FangSong',
            '等线': 'DengXian', '隶书': 'LiSu', '幼圆': 'YouYuan', '微软正黑体': 'Microsoft JhengHei', '华文行楷': 'STXingkai', '华文楷体': 'STKaiti',
            '华文宋体': 'STSong', '华文黑体': 'STHeiti', '华文细黑': 'STXihei', '华文仿宋': 'STFangsong', '华文琥珀': 'STHupo', '华文彩云': 'STCaiyun',
            '华文新魏': 'STXinwei', '华文隶书': 'STLiti', '华文中宋': 'STZhongsong', '方正舒体': 'FZShuTi', '方正姚体': 'FZYaoTi'}
if sys.platform == 'darwin':   # 苹果自带的中文字体叫别的名字；这几种说法指的是一类字，照自带的那一种给
    ZH_FONTS.update({'苹方': 'PingFang SC', '冬青黑体': 'Hiragino Sans GB', '黑体': 'Heiti SC', '宋体': 'Songti SC', '楷体': 'Kaiti SC', '仿宋': 'STFangsong',
                     '圆体': 'Yuanti SC', '隶书': 'Libian SC', '行楷': 'Xingkai SC', '魏碑': 'Weibei SC'})
FONT_LOST = '系统的黑体' if sys.platform == 'darwin' else '微软雅黑'   # 缺了的字体，预览和成片会换成什么
FONT_STYLE = re.compile(r'\s+(?:Bold|Italic|Light|Semilight|SemiLight|Semibold|SemiBold|Medium|Regular|Thin|ExtraLight|Oblique|Demibold)\b.*$', re.I)
FONT_USE = (   # 用途：名字里带这些字样的字体适合干什么（按字体名猜，不看字形）
    ('标题', r'Black|Heavy|Impact|Bahnschrift|Poster|Display|ZCOOL|BiaoTi|Biao|Hupo|Agency|Bebas|Ultra|Zongyi|HuaKang|Rockwell Extra'),
    ('正文', r'YaHei|DengXian|SimHei|JhengHei|Sans|Segoe UI$|^Arial$|Helvetica|PingFang|MiSans|HarmonyOS|Calibri|Verdana|Tahoma|LingXiuHei'),
    ('书卷', r'Song|SimSun|Serif|Ming|Fang|Times|Georgia|Cambria|Garamond|Book|Zhongsong'),
    ('手写', r'Kai|Xingkai|Script|Brush|Hand|LiSu|Liti|Xingshu|Shu|Caoshu|\bInk\b|\bPen\b|Mao|Zhi Mang|Long Cang|Liu Jian|Ma Shan|Segoe Print|Xinwei'),
    ('综艺', r'YouYuan|Round|Yuan|Caiyun|Hupo|Comic|Cartoon|Cute|Pop|Kids|Jokerman|Snap|Chiller|Bauhaus|Showcard|Ravie|Jumble'),
)
CJK_FONT = re.compile(r'YaHei|JhengHei|Hei|Song|Kai|Fang|DengXian|LiSu|YouYuan|^ST[A-Z]|^FZ|Han |Noto Sans (?:CJK|SC)|\bSC\b|GB|MiSans|HarmonyOS|Alibaba|ZCOOL|Ma Shan|Zhi Mang|Long Cang|Liu Jian|WenKai|Mao|Ming|Yuan', re.I)
_fonts = None


def _mac_fonts():
    """苹果上问系统的字体服务：这台电脑能用的字体家族名（系统自带的、用户自己装的都在里面）。点开头的是系统自己用的，不列。"""
    import ctypes
    try:
        cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        ct = ctypes.CDLL('/System/Library/Frameworks/CoreText.framework/CoreText')
        ptr, size = ctypes.c_void_p, ctypes.c_long
        ct.CTFontManagerCopyAvailableFontFamilyNames.restype, ct.CTFontManagerCopyAvailableFontFamilyNames.argtypes = ptr, []
        cf.CFArrayGetCount.restype, cf.CFArrayGetCount.argtypes = size, [ptr]
        cf.CFArrayGetValueAtIndex.restype, cf.CFArrayGetValueAtIndex.argtypes = ptr, [ptr, size]
        cf.CFStringGetCString.restype, cf.CFStringGetCString.argtypes = ctypes.c_ubyte, [ptr, ctypes.c_char_p, size, ctypes.c_uint32]
        cf.CFRelease.restype, cf.CFRelease.argtypes = None, [ptr]
        every = ct.CTFontManagerCopyAvailableFontFamilyNames()
        if not every:
            return None
        names, buf = set(), ctypes.create_string_buffer(1024)
        for i in range(cf.CFArrayGetCount(every)):
            if cf.CFStringGetCString(cf.CFArrayGetValueAtIndex(every, i), buf, len(buf), 0x08000100):   # UTF-8
                names.add(buf.value.decode('utf-8', 'replace'))
        cf.CFRelease(every)
        return sorted((n for n in names if n and n[0] != '.'), key=str.casefold) or None
    except (OSError, AttributeError):
        return None


def installed_fonts():
    """这台电脑装了的字体家族名（Windows 读注册表里的字体表，同一家族的粗细斜体并成一个）。读不到（别的系统）回 None：不查。"""
    global _fonts
    if _fonts is None:
        if sys.platform == 'darwin':
            _fonts = _mac_fonts()
            return _fonts
        try:
            import winreg
        except ImportError:
            return None
        names = set()
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                key = winreg.OpenKey(root, r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts')
            except OSError:
                continue
            i = 0
            while True:
                try:
                    raw = winreg.EnumValue(key, i)[0]
                except OSError:
                    break
                i += 1
                for part in re.sub(r'\s*\((?:TrueType|OpenType|All res)\)\s*$', '', raw).split(' & '):
                    fam = FONT_STYLE.sub('', part.strip()).strip()
                    if fam and not re.search(r'\d+,\d+|\.fon$', fam):
                        names.add(fam)
        _fonts = sorted(names, key=str.casefold) or None
    return _fonts


def font_uses(fam):
    return [use for use, pat in FONT_USE if re.search(pat, fam, re.I)]


def font_name(v):
    """font= 写的字体：本机有就照本机的写法存，中文常用名换成字体家族名；没有就拒绝并给最像的几个（剪映写错会悄悄用默认字体）。"""
    fonts = installed_fonts()
    v = v.strip()
    if not v or fonts is None:
        return v
    want = ZH_FONTS.get(v, v)
    hit = next((f for f in fonts if f.casefold() == want.casefold()), None)
    if hit:
        return hit
    import difflib
    near = difflib.get_close_matches(want.casefold(), [f.casefold() for f in fonts], 3, 0.5)
    near = [next(f for f in fonts if f.casefold() == n) for n in near]
    raise Bad(f'这台电脑没有「{v}」这个字体，没有改（不改的话预览和成片会悄悄换成{FONT_LOST}）。'
              + (f'最像的是：{"、".join(near)}。' if near else '') + '用 cut fonts 关键词 或 cut fonts --for 标题 查本机能用的字体。')


def cmd_fonts(work, me, argv):
    use = None
    if '--for' in argv:
        i = argv.index('--for')
        use = argv[i + 1] if i + 1 < len(argv) else ''
        argv = argv[:i] + argv[i + 2:]
        if use not in [u for u, _ in FONT_USE] + ['中文']:
            raise Bad(f'--for 写 {"、".join([u for u, _ in FONT_USE] + ["中文"])} 之一。')
    words = ' '.join(a for a in argv if not a.startswith('-')).strip()
    fonts = installed_fonts()
    if fonts is None:
        return '这台电脑读不到字体清单。字体名照系统里的写，比如 font="Noto Sans CJK SC"。'
    rows = []
    for f in fonts:
        uses = font_uses(f)
        zh = bool(CJK_FONT.search(f))
        if words and words.casefold() not in f.casefold() and ZH_FONTS.get(words, '').casefold() != f.casefold():
            continue
        if use and not (use == '中文' and zh or use in uses):
            continue
        rows.append(f'{f}（{"、".join(uses) or "未分类"}，{"能显示中文" if zh else "只有西文，中文会换成" + FONT_LOST}）')
    head = f'本机有 {len(fonts)} 个字体家族' + (f'，符合的 {len(rows)} 个' if words or use else '') + '。用途是按字体名猜的，挑定以后导出一帧看看。'
    more = f'\n……还有 {len(rows) - 60} 个，加关键词缩小范围。' if len(rows) > 60 else ''
    sample = 'PingFang SC"（中文名 苹方、宋体、楷体' if sys.platform == 'darwin' else 'Microsoft YaHei"（中文名 微软雅黑、黑体、楷体'
    return (head + '\n' + '\n'.join(rows[:60]) + more + f'\n用法：cut set 集名 片段编号 "font={sample} 这些也认）。'
            '要比几种字体：一种一条 cut set 集名 片段编号 "font=字体名"，看过不要就 cut undo 集名 再换下一种；不用脚本直接改时间线文件，那样用户的「剪辑」里没有这一步，也撤不回。'
            + ('' if words or use else '\n按用途挑：cut fonts --for 标题｜正文｜书卷｜手写｜综艺｜中文。'))


# ---------- 素材挪了位置，一键找回 ----------

def _kind_of(rel):
    ext = Path(rel).suffix.lower()
    return 'video' if ext in ops.VIDEO else 'audio' if ext in ops.AUDIO else 'image' if ext in ops.IMAGE else None


def _same(old, new):
    """记下的素材信息和找到的文件对不对得上：回 (对得上吗, 靠什么认的)。记录里没有的项不比。"""
    if not new:
        return False, '读不出这个文件'
    said = []
    if old.get('duration') and new.get('duration') is not None:
        if abs(old['duration'] - new['duration']) > 0.1:
            return False, f'时长不对（记的 {sec(old["duration"])} 秒，这个 {sec(new["duration"])} 秒）'
        said.append(f'时长 {sec(new["duration"])} 秒')
    if old.get('width') and new.get('width'):
        if (old['width'], old.get('height')) != (new['width'], new.get('height')):
            return False, f'画面大小不对（记的 {old["width"]}×{old.get("height")}，这个 {new["width"]}×{new.get("height")}）'
        said.append(f'{new["width"]}×{new["height"]}')
    if old.get('has_audio') is not None and new.get('has_audio') is not None and old['has_audio'] != new['has_audio']:
        return False, '有没有声音对不上'
    return True, '、'.join(said)


COVERED = re.compile(r'(?<![要待未没])打码|打了码|遮|模糊|马赛克|糊|mosaic|blur|mask|censor|redact|pixelat', re.I)


def _bare(lost, found):
    """找不到的那份是处理过的，对得上的这份却可能是没处理过的原片：打码不改时长和大小，原片必然对得上，换上去遮住的又露出来。"""
    if _kind_of(lost) not in ('video', 'image'):
        return False
    if lost.startswith('后期/'):   # 后期做的都叫 成片.mp4，只有连它自己的文件夹一起挪走的才是同一件
        return Path(lost).parent.name != Path(found).parent.name
    was, now = Path(lost).stem.casefold(), Path(found).stem.casefold()
    return bool(COVERED.search(lost) and not COVERED.search(found)) or was != now and len(now) > 1 and now in was


def cmd_relink(work, me, argv):
    p = ops.parser('relink')
    p.add_argument('--from', dest='under', default='')
    a = p.parse_args(argv)
    name, rel, path = ops.episode(work, a.episode)
    doc = ops.load_doc(path, rel)
    used = sorted({c['media'] for t in doc['tracks'] for c in t['clips'] if c.get('media')})
    lost = [m for m in used if not ops.project_entry(work, m).is_file()]
    if not lost:
        return f'这一集用到的 {len(used)} 个素材都在，不用找。'
    root = ops.project_entry(work, a.under) if a.under else work
    if a.under and not root.is_dir():
        raise Bad(f'项目里没有 {a.under} 这个文件夹。素材挪到项目外面了就先用 sources add "那个文件夹的完整路径" 把它接进项目，再找。')
    files = {}
    for folder, dirs, names in os.walk(root):
        relf = Path(folder).relative_to(work).as_posix()
        dirs[:] = [d for d in dirs if not d.startswith('.') and f'{relf}/{d}'.lstrip('./') not in (f'{ops.DIR}/备份', f'{ops.DIR}/倒放')]
        if sys.platform == 'darwin' and relf == '.':
            dirs[:] = [d for d in dirs if d != '原片备份']   # 里面是变了的原片以前的样子（core/gate/originals.py），名字一样内容不一样
        for n in names:
            files.setdefault(_kind_of(n), []).append(f'{relf}/{n}'.lstrip('./') if relf != '.' else n)
    def identity(rel):
        stat = ops.project_entry(work, rel).stat()
        return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns

    occupied = {identity(m)[:2] for m in used if m not in lost}
    found, rows, left, lists, claims, sure, guessed = {}, [], [], {}, {}, {}, []
    checked, probed, shifted = {}, {}, set()

    def probe(rel):
        state = identity(rel)
        if rel in checked and checked[rel] != state:
            shifted.add(rel)   # 正在写的文件，只影响要用它的那个素材
        if rel not in probed:
            checked[rel] = state
            probed[rel] = ops.probe(ops.project_entry(work, rel))
        return probed[rel]

    for m in lost:
        old = ops.known(doc, m) or {}
        # 后期做好的成片和原片一样长、一样大，不能当成找不着的那份原片
        pool = [f for f in files.get(_kind_of(m), []) if f not in used and (m.startswith('后期/') or not f.startswith('后期/'))]
        named = [f for f in pool if Path(f).name.casefold() == Path(m).name.casefold()]
        hits = []
        for f in named:
            ok, why = _same(old, probe(f))
            if ok and why:   # 名字和规格都对得上：比只凭规格认的先认
                sure.setdefault(checked[f][:2], set()).add(m)
            hits.append((f, ok, f'同名{"，" + why + " 都对得上" if ok and why else ""}' if ok else why))
        good = [h for h in hits if h[1]]
        complete = True
        if not good and (old.get('duration') or old.get('width')):
            others = [f for f in pool if f not in named]
            complete = len(others) <= 300
            for f in others[:300]:
                info = probe(f)
                ok, why = _same(old, info)
                if ok and why:
                    good.append((f, bool(old.get('duration') and info.get('duration')), f'改了名，靠{why}认出来'))
        for f, _, _ in good:
            claims.setdefault(checked[f][:2], set()).add(m)
        lists[m] = hits, good, complete
    doubt = False
    for m, (hits, good, complete) in lists.items():
        # 别的素材按名字和规格认走的文件，不算这一个的候选
        mine = [g for g in good if m in sure.get(checked[g[0]][:2], {m})]
        if not complete:
            left.append(f'{m} 只查了前 300 个改名候选，请缩小 --from 的范围再找。')
        elif len(mine) > 1:
            doubt = True
            left.append(f'{m}：有 {len(mine)} 个都对得上（{"、".join(g[0] for g in mine[:4])}），没有替你挑，用 cut swap 一段段换')
        elif not mine:
            left.append(f'{m}：没找到' + (f'（同名的 {hits[0][0]} {hits[0][2]}）' if hits and not hits[0][1] else ''))
        else:
            (f, enough, why), key = mine[0], checked[mine[0][0]][:2]
            named = sure.get(key) == {m}
            if f in shifted:
                doubt = True
                left.append(f'{m}：查找时 {f} 还在变，等它写完再找一次。')
                continue
            if not enough or key in occupied or not named and (len(good) > 1 or claims[key] != {m}):
                doubt = True
                left.append(f'{m} 和 {f} 无法一一确认，请核对后用 cut swap 换。')
                continue
            if _bare(m, f):
                doubt = True
                left.append(f'{m}：没有换。{f} 时长和大小一样，但它可能是没打过码、没处理过的原片，直接换上去遮住的东西会露出来。先告诉用户，看过画面确认是要用的那份，再用 cut swap 一段段换。')
                continue
            if not named and _kind_of(m) in ('video', 'image'):
                guessed.append(f)
            found[m] = f
            rows.append(f'{m} 改用 {f}（{why}）')
    if not found:
        return (f'这一集有 {len(lost)} 个素材找不到，{"有几个要你核对" if doubt else "项目里也没有认得出的"}：\n' + '\n'.join(left)
                + '\n素材挪到项目外面了就先 sources add "那个文件夹的完整路径" 接进项目，再 cut relink 一次。'), 1

    def plan(d):
        current = {c['media'] for t in d['tracks'] for c in t['clips'] if c.get('media')}
        taken = {checked[f][:2] for f in found.values()}

        def clash(m):   # 查找期间新用上的素材：也丢了，或者正是要换上去的那个文件
            return not ops.project_entry(work, m).is_file() or identity(m)[:2] in taken
        if (not set(found) <= current or any(clash(m) for m in current - set(used))
                or any(ops.known(d, m) != ops.known(doc, m) or ops.project_entry(work, m).is_file()
                       or identity(f) != checked[f] for m, f in found.items())):
            raise Bad('查找期间素材变了，请重新查找。')
        touched = set()
        for t in d['tracks']:
            for c in t['clips']:
                if c.get('media') in found:
                    touched.add(t['id'])
        for t in d['tracks']:
            if t['id'] in touched:
                ops.open_track(t)

        # 改之前的那一版另存一份（和 assets rename 一样的名字）：出片时靠它认出哪一段用的是打过码的那份原片，内容一样的另一份不会跟着错换。
        # 这里已经拿着这一集的锁，读到的就是要改的那一版；先存好再改，存不进去就什么都不改，下次还能从头来
        box = path.parent / '备份'
        box.mkdir(parents=True, exist_ok=True)
        backup = box / f'{name}_素材改名前_{time.strftime("%Y%m%d-%H%M%S")}.json'
        with TempFolder(dir=box) as stage:
            tmp = Path(stage) / 'before.json'
            tmp.write_bytes(path.read_bytes())
            saved = new_files.publish(tmp, backup)

        def apply(d2):
            for t in d2['tracks']:
                for c in t['clips']:
                    if c.get('media') in found:
                        new = found[c['media']]
                        if isinstance(c.get('shot_source'), dict) and c['shot_source'].get('media') == c['media']:
                            c['shot_source']['media'] = new
                        c['media'] = new
            media = d2.get('media') if isinstance(d2.get('media'), dict) else {}
            for m, new in found.items():
                if m in media and new not in media:
                    media[new] = media.pop(m)
        return dict(what=f'找回 {len(found)} 个挪了位置的素材', tracks=sorted(touched), apply=apply,
                    say=lambda d2: (f'先看这个：{"、".join(guessed)} 没有同名的，是只凭时长和大小认的，没看画面。原来那份要是打过码，这份可能没有，先看一眼。\n' if guessed else '')
                    + f'找回了 {len(found)} 个素材，片段的入点、长度、效果都没动：\n' + '\n'.join(rows)
                    + (f'\n备份另存为 {saved.name}。' if saved != backup else '')
                    + (f'\n还有 {len(left)} 个没找回：\n' + '\n'.join(left) if left else '') + '\n' + ops.rev(d2) + f'找错了用 cut undo {name} 撤回。')
    said = ops.step(work, me, name, 'relink', plan, a.why, a.force)
    return unmasked.batch(work, doc, ops.load_doc(path, rel), said)   # 换上去的那几秒打过码的，和 cut add、cut swap 一样先提醒


# ---------- 复合片段 ----------
# 里面是一集普通的时间线（时间线/<名>.json），所有 cut 命令都能改；外面是一段普通片段，素材是把里面出成的一条片子，
# 整体加缩放、蒙版、调色、转场都行。改了里面用 --refresh 重出一次；--open 把里面的片段原样放回来。

FILM = re.compile(r'(?<!「)导出/[^/\\\r\n，。；（）()「」]+?\.(?:mp4|mov)')   # 括在「」里点名的是旧版软件出的那一份（main.remade），不是刚出好的


def _render(work, me, sub):
    """用和成片同一个导出器把复合片段里面那一集出成一条片子，复制进 时间线/处理过的素材/复合/。回 (相对路径, None) 或 (None, 没出成的原话)。"""
    from . import main
    ctx = dict(work=str(work), scratch='.creator/scratch', seat=me.get('seat'), job=me.get('job'), title=me.get('title'))
    text, code = main.run(['export', sub, '--name', sub, '--loudness', '原样', '--allow-tail'], ctx)
    m = FILM.search(text or '')
    if code or not m or not (work / m[0]).is_file():
        return None, text
    folder = ops.project_entry(work, f'{ops.PROCESSED}/复合')
    folder.mkdir(parents=True, exist_ok=True)
    n = 1
    while (folder / f'{sub}_{n}{Path(m[0]).suffix}').exists():
        n += 1
    dest = folder / f'{sub}_{n}{Path(m[0]).suffix}'
    import shutil
    with TempFolder(dir=folder) as stage:
        tmp = Path(stage) / dest.name
        shutil.copyfile(work / m[0], tmp)
        dest = new_files.publish(tmp, dest)
    return f'{ops.PROCESSED}/复合/{dest.name}', None


def _same_inside(current, expected):
    # 时间线读入会补空的 post_off，保存会更新历史、版本和时间。
    def content(d):
        return {'post_off': []} | {
            k: v for k, v in d.items() if k not in ('changes', 'revision', 'updated_at', 'updated_by')}
    return content(current) == content(expected)


def _swap(d, cid, fresh):
    t, c = ops.clip_of(d, cid)
    t['clips'][t['clips'].index(c)] = fresh


def cmd_compound(work, me, argv):
    p = ops.parser('compound')
    p.add_argument('ids', nargs='+')
    p.add_argument('--name', default='')
    p.add_argument('--open', action='store_true')
    p.add_argument('--refresh', action='store_true')
    a = p.parse_args(argv)
    name, rel, path = ops.episode(work, a.episode)
    ids = list(dict.fromkeys(a.ids))
    doc = ops.load_doc(path, rel)
    if a.open or a.refresh:
        if len(ids) != 1 or a.open and a.refresh:
            raise Bad(f'解开或重出只写一个复合片段的编号：cut compound {name} c_ab12 --open（或 --refresh）。')
        t, c = ops.clip_of(doc, ids[0])
        if not c.get('compound'):
            raise Bad(f'{ids[0]} 不是复合片段。打包几段用 cut compound {name} 编号 编号 …。')
        sub, srel, spath = ops.episode(work, c['compound'], must=False)
        if not spath.is_file():
            raise Bad(f'复合片段里面那一集 {srel} 不见了，解不开也重出不了。')
        inner = ops.load_doc(spath, srel)
        length = max((ops.tail(x) for x in inner['tracks']), default=0)
        if a.refresh:
            film, why = _render(work, me, sub)
            if not film:
                return f'里面那一集 {sub} 没出成，复合片段没换：\n{why}', 1

            def plan_refresh(d):
                tt, cc = ops.clip_of(d, ids[0])
                if cc != c or ops.load_doc(spath, srel) != inner:
                    raise Bad('重出期间片段变了，请核对后再试。')
                fresh = dict(cc, media=film)
                return dict(what=f'重出复合片段「{sub}」', track=tt['id'], clip=cc['id'], at=cc['start'], dur=cc['duration'], tracks=[tt['id']],
                            apply=lambda d2: _swap(d2, ids[0], fresh),
                            say=lambda d2: f'按 {sub} 现在的样子重出了，{ids[0]} 换成 {film}，外面加的效果都还在。'
                            + (f'里面现在长 {sec(length)} 秒，外面这段是 {sec(cc["duration"])} 秒，要对齐用 cut trim。' if abs(length - cc['duration']) > 0.02 else '') + ops.rev(d2))
            return ops.step(work, me, name, 'compound', plan_refresh, a.why, a.force, near=dict(clip=ids[0]))
        if abs(c.get('in', 0)) > 0.01 or abs(c.get('speed', 1) - 1) > 1e-6 or abs(c['duration'] - length) > 0.05 or c.get('reverse'):
            raise Bad(f'{ids[0]} 被剪过头尾、变过速或倒放了，里面的片段放回去会对不上时间，没有解开。先 cut undo 或把它改回原长（{sec(length)} 秒、从 0 秒起、1 倍速）再解。')

        def plan_open(d):
            tt, cc = ops.clip_of(d, ids[0])
            if cc != c or ops.load_doc(spath, srel) != inner:
                raise Bad('解开期间片段变了，请核对后再试。')
            back = []
            fresh_id = ops.reserve_ids(d)
            for it in inner['tracks']:
                target = next((x for x in d['tracks'] if x['id'] == it['id'] and x['kind'] == it['kind']), None)
                if target is None:
                    raise Bad(f'原来的轨 {it["id"]} 不在了，没有解开。先 cut track {name} add {it["kind"]} 加回这条轨。')
                ops.open_track(target)
                for ic in it['clips']:
                    nc = dict(ic, start=r6(cc['start'] + ic['start']))
                    if any(x.get('id') == nc['id'] for x in d['tracks'] for x in x['clips']) and nc['id'] != cc['id']:
                        nc['id'] = fresh_id('c_')
                    back.append((target, nc))
            for target, nc in back:
                ops.free(target, nc['start'], nc['duration'], skip=cc['id'])

            def apply(d2):
                t2, c2 = ops.clip_of(d2, ids[0])
                t2['clips'].remove(c2)
                for target, nc in back:
                    ops.place(ops.track_of(d2, target['id']), nc)
                for k, v in (inner.get('media') or {}).items():
                    d2.setdefault('media', {}).setdefault(k, v)
            return dict(what=f'解开复合片段「{sub}」', track=tt['id'], clip=cc['id'], at=cc['start'], dur=cc['duration'],
                        tracks=list(dict.fromkeys([tt['id']] + [x['id'] for x, _ in back])), apply=apply,
                        say=lambda d2: f'解开了：{ids[0]} 换回 {len(back)} 段（{"、".join(nc["id"] for _, nc in back[:12])}），时间和样子照 {sub} 里面。'
                        f'外面给 {ids[0]} 加的效果没有带回各段。{srel} 留着没删。' + ops.rev(d2))
        return ops.step(work, me, name, 'compound', plan_open, a.why, a.force, near=dict(clip=ids[0]))

    # 打包
    if len(ids) < 2:
        raise Bad(f'复合片段至少打包两段：cut compound {name} c_ab12 c_ab13 [--name 名]。')
    found = [ops.clip_of(doc, cid) for cid in ids]
    if not any(t['kind'] == 'video' for t, _ in found):
        raise Bad('打包的片段里至少要有一段画面。只有声音、字的就用 cut group 编组。')
    s0 = min(c['start'] for _, c in found)
    s1 = max(c['start'] + c['duration'] for _, c in found)
    home = next(t for t in doc['tracks'] if any(t is x for x, _ in found) and t['kind'] == 'video')
    others = [c['id'] for c in home['clips'] if c['id'] not in ids and c['start'] < s1 - EPS and s0 < c['start'] + c['duration'] - EPS]
    if others:
        raise Bad(f'{home["id"]} 上 {sec(s0)} 到 {sec(s1)} 秒之间还有 {"、".join(others)}，复合片段放不下，没有改。把它也写进来，或者先挪开。')
    for t, _ in found:
        ops.open_track(t)
    sub = a.name.strip() or f'{name}_复合'
    base, n, again = sub, 2, False
    while (old := ops.episode(work, sub, must=False))[2].exists():
        if a.name.strip():
            # 上一次打包建好了里面这一集、片子没出成（出片排队太久等），同一条命令再发一次就接着用它
            again = True
            break
        sub, n = f'{base}{n}', n + 1
    sub, srel, spath = ops.episode(work, sub, must=False)

    def packed(d):
        inner_tracks, main_done = [], False
        for t in d['tracks']:
            mine = [dict(c, start=r6(c['start'] - s0)) for c in t['clips'] if c['id'] in ids]
            if mine:
                nt = {k: v for k, v in t.items() if k not in ('clips', 'main')}
                if t['kind'] == 'video' and not main_done:
                    nt['main'], main_done = True, True
                inner_tracks.append(dict(nt, clips=mine))
        return inner_tracks
    inner_tracks = packed(doc)
    inner = dict(format=doc['format'], version=doc['version'], name=sub, canvas=dict(doc['canvas']), source=None,
                 media={k: v for k, v in (doc.get('media') or {}).items() if any(c.get('media') == k for _, c in found)},
                 tracks=inner_tracks, markers=[], changes=[], revision=0)
    if again and not _same_inside(ops.load_doc(spath, srel), inner):
        raise Bad(f'{sub} 和选中的内容不同，两边都保留了。请换个 --name 打包。')
    if not again:
        ops.step(work, me, sub, 'new', lambda _: dict(what=f'从 {name} 打包 {len(ids)} 段成复合片段', tracks=[], apply=lambda _d: json.loads(json.dumps(inner)),
                                                       say=lambda d2: ''), a.why, create=True, gap=0)
    film, why = _render(work, me, sub)
    if not film:
        return (f'里面那一集 {sub} 已经建好（{ops.DIR}/{sub}.json），可没出成片子，{name} 没动：\n{why}\n'
                f'过一会儿原样再发 cut compound {name} {" ".join(ids)} --name {sub}，会接着用这一集重出、再打包。'), 1

    def plan(d):
        now = [ops.clip_of(d, cid) for cid in ids]
        # 渲染期间别处可以照常改：只看选中的几段、它们的轨、画布和要放的位置
        if packed(d) != inner_tracks or d['canvas'] != doc['canvas'] or not _same_inside(ops.load_doc(spath, srel), inner):
            raise Bad(f'打包的时候有人改了这几段，{name} 没动。{sub} 已经建好，用 cut show {name} 看现在的样子再打包。')
        spot = ops.track_of(d, home['id'])
        ops.free(dict(spot, clips=[c for c in spot['clips'] if c['id'] not in ids]), r6(s0), r6(s1 - s0))
        cid = ops.new_id(d)
        clip = dict(id=cid, start=r6(s0), duration=r6(s1 - s0), media=film, compound=sub, **{'in': 0})
        info = ops.probe(ops.project_entry(work, film))

        def apply(d2):
            for cid0 in ids:
                t2, c2 = ops.clip_of(d2, cid0)
                t2['clips'].remove(c2)
            if info:
                ops.remember(d2, film, info)
            ops.place(ops.track_of(d2, home['id']), clip)
        return dict(what=f'把 {len(ids)} 段打包成复合片段「{sub}」', track=home['id'], at=s0, dur=clip['duration'], new=cid,
                    tracks=list(dict.fromkeys(t['id'] for t, _ in now)), apply=apply,
                    say=lambda d2: f'打包好了：{cid} 在 {home["id"]} 的 {sec(s0)} 到 {sec(s1)} 秒，替下 {len(ids)} 段（{"、".join(ids[:12])}），'
                    f'素材是把 {ops.DIR}/{sub}.json 出成的 {film}。整体加效果直接 cut set {name} {cid} …；'
                    f'改里面就用 cut 命令改 {sub} 这一集，改完 cut compound {name} {cid} --refresh；拆回原来的几段用 cut compound {name} {cid} --open。' + ops.rev(d2))
    return ops.step(work, me, name, 'compound', plan, a.why, a.force, near=dict(clip=ids[0]))


COMMANDS = dict(merge=cmd_merge, undo=cmd_undo, align=cmd_align, label=cmd_label, fonts=cmd_fonts, relink=cmd_relink, compound=cmd_compound)
ops.USAGE.update({
    'compound': 'cut compound 集名 片段编号 片段编号 … [--name 名]（打包成复合片段）；cut compound 集名 复合片段编号 --open（拆回去）| --refresh（里面改了重出）',
    'relink': 'cut relink 集名 [--from 项目里的文件夹]（素材挪了位置或改了名，按名字、时长、画面大小一次全找回）',
    'fonts': 'cut fonts [关键词] [--for 标题|正文|书卷|手写|综艺|中文]（列出本机能用的字体和适合干什么）',
    'label': 'cut label 集名 颜色 片段编号 …（标颜色，颜色写 red/红 等九种，none 去掉）；cut label 集名 颜色（列出标成这个颜色的片段）',
    'merge': 'cut merge 集名 字幕编号 字幕编号 [… 更多] [--newline]（把同一条文字轨上挨着的几条合成一条，样式照第一条）',
    'undo': 'cut undo 集名 [--redo]（撤掉自己刚做的一步，再发一次再往前撤；--redo 把撤掉的改回来）',
    'align': 'cut align 集名 片段编号 [片段编号 …] left|right|top|bottom|center（可连用 left,top 或 左上）[--margin 像素|5%] [--safe]（贴边或居中）',
})
ops.EXAMPLE.update({'compound': 'cut compound 第1集 c_ab12 c_ab13 --name 开场', 'relink': 'cut relink 第1集', 'fonts': 'cut fonts --for 标题', 'label': 'cut label 第1集 红 c_ab12 c_ab13', 'merge': 'cut merge 第1集 c_ab12 c_ab13', 'undo': 'cut undo 第1集', 'align': 'cut align 第1集 c_ab12 右下 --safe'})
ops.HOW.update({
    'compound': '里面是一集普通时间线（时间线/名.json），所有 cut 命令都能改；外面是一段普通片段，整体加缩放、蒙版、调色、转场都行。打包时用成片导出器把里面出一遍（短的几秒钟），改了里面用 --refresh 重出。',
    'relink': '只在项目文件夹里找（点开头的文件夹不找）。先找同名的，再按记下的时长和画面大小认改了名的；对得上的不止一个就不替你挑。挪到项目外面的先用 sources add 接进来。',
    'fonts': '字体写错（本机没有）时 cut set 会拒绝并给最像的几个，不会悄悄换成雅黑。只认这台电脑装了的字体，项目里放的字体文件还用不上。',
    'label': '颜色有 red 红、orange 橙、yellow 黄、green 绿、cyan 青、blue 蓝、purple 紫、pink 粉、gray 灰。也可以 cut set 集名 片段 label=红。标签只在剪辑页的时间线上显示，用来分好坏镜头、待改的地方。',
    'merge': '合并以后第一条的编号留着，后面几条删掉；字中间按语言接（中文直接接，英文加空格），加 --newline 换行接。中间夹着别的字幕、后面几条打了关键帧都不改。',
    'undo': '只撤自己做的那一步；上一步是别的成员或用户做的会拒绝并说是谁。撤销和重做都另存一版，不改历史。',
    'align': '按片段在画布上的实际大小（缩放、裁剪、旋转以后的外框）算 x、y。--margin 是离边多少像素，--safe 是留出画布 5% 的安全区。回话给出外框像素和离安全区多远。',
    'pitch': '变调：cut set 集名 片段 pitch=3 升三个半音（-12 到 12），不改快慢；变速时默认不变调，要像磁带那样跟着变就写 keep_pitch=false。变调目前只在导出的片子里有，剪辑页试听还是原调。',
    'solid': '放纯色片段：cut add 集名 纯色:#ff0000 --dur 3 [--track v2] [--at 秒]。整块画布一个颜色、没有声音，可以再 cut set 缩放、不透明度、渐显。',
})
ops.HOW_OF.update({'compound': 'compound', 'relink': 'relink', 'fonts': 'fonts', 'label': 'label', 'merge': 'merge', 'undo': 'undo', 'align': 'align', 'add': (*ops.HOW_OF['add'], 'solid'), 'set': (*ops.HOW_OF['set'], 'pitch')})
