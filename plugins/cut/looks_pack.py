"""cut style 集名 pack：一条命令按视频内容把整集包装好（智能包装）。
先量主画面定调子，标题按字的内容和底下画面挑模板，字幕量几条挑一种花字统一套上，贴纸加进出场和循环；没有贴纸时在第一个标题旁边补一个按调子挑的表情贴纸。
全部在一步里改完（一次 cut undo 就能撤），回话逐条说套了什么、为什么。"""
from . import looks, looks_find
from .looks_cmd import MOODS, measure, placed, role_of
from .main import Bad

SUB_ARTS = ('art-clean', 'art-bar', 'art-sub-yellow', 'art-film-sub', 'art-glass', 'art-ink')
EMOJI_BY_CLASS = {'价格': '💰', '节日': '🧧', '惊吓': '👻', '警告': '⚠️', '推荐': '👍', '重点': '📌', '地点': '📍', '美食': '😋', '提问': '❓',
                  '害羞': '💗', '爆点': '💥', '章节': '📖', '步骤': '👉', '引文': '💬', '人名': '🎤'}
EMOJI_BY_MOOD = {'综艺': '🔥', '温柔': '✨', '科技': '⚡', '正式': '📌', '紧张': '❗', '复古': '🎞️'}
USAGE = 'cut style 集名 pack [--mood 综艺|正式|温柔|科技|紧张|复古] [--replace] [--no-sticker] [--why 为什么]'


def opts_of(argv):
    o = dict(mood='', why='', replace=False, force=False, sticker=True)
    i = 2
    while i < len(argv):
        a = argv[i]
        if a in ('--replace', '--force'):
            o[a[2:]] = True
        elif a == '--no-sticker':
            o['sticker'] = False
        elif a in ('--mood', '--why'):
            if i + 1 >= len(argv):
                raise Bad(f'{a} 后面要写值。写法：{USAGE}')
            o[a[2:]] = argv[i + 1]
            i += 1
        else:
            raise Bad(f'pack 不用写片段编号或预设名，它自己看整集；{a} 认不出。写法：{USAGE}')
        i += 1
    if o['mood'] and o['mood'] not in MOODS:
        raise Bad(f'--mood 写 {"、".join(MOODS)} 之一，你写的是 {o["mood"]!r}。不写就按主画面猜。')
    return argv[0], o


def role(tr, c):
    if '贴纸' in str(tr.get('name') or ''):
        return 'sticker'
    return role_of(tr, c)


def overlap(a, b):
    lo, hi = max(a['start'], b['start']), min(a['start'] + a['duration'], b['start'] + b['duration'])
    return max(0.0, hi - lo) / max(1e-6, min(a['duration'], b['duration']))


def groups_of(titles):
    """同一时间、不同轨上的两条字当主字加副字（字大的、靠上的当主字），其余单独一条。"""
    used, out = set(), []
    for tr, c in sorted(titles, key=lambda x: x[1]['start']):
        if c['id'] in used:
            continue
        mate = next(((t2, c2) for t2, c2 in titles if c2['id'] not in used and c2['id'] != c['id'] and t2['id'] != tr['id'] and overlap(c, c2) >= 0.5), None)
        used.add(c['id'])
        if mate:
            used.add(mate[1]['id'])
            big = lambda x: (float(x[1].get('size') or 8) * float(x[1].get('scale') or 1), float(x[1].get('y') or 0))
            main, sub = sorted([(tr, c), mate], key=big, reverse=True)
            out.append([main, sub])
        else:
            out.append([(tr, c)])
    return out


# 文字片段不写时的样子（和 shell/cut/model.js 读文件时补的默认值一致）。和它不一样的，算用户自己设过的
TEXT_DEFAULT = dict(x=0, y=-0.8, size=8, rotation=0, color='#ffffff', font='', bold=False, italic=False, stroke_color='#000000', stroke_width=0,
                    bg_color='#000000', bg_alpha=0, shadow=0)
PLACE_KEYS = ('x', 'y', 'size', 'rotation')
STYLE_KEYS = ('color', 'font', 'bold', 'italic', 'stroke_color', 'stroke_width', 'bg_color', 'bg_alpha', 'shadow')


def own_look(c):
    """用户自己摆过的位置字号（哪几样）、自己设过的样子（有没有）。"""
    place = [k for k in PLACE_KEYS if k in c and c[k] != TEXT_DEFAULT[k]]
    style = any(k in c and c[k] != TEXT_DEFAULT[k] for k in STYLE_KEYS) or any(not k.startswith('hl') for k in (c.get('fx') or {}))
    return place, style


def keep_own(old, new):
    """模板套完以后，把用户摆过的位置字号、设过的颜色字体放回去，只留模板的进出场和循环。回说了什么。"""
    place, style = own_look(old)
    for k in place:
        new[k] = old[k]
    if style:
        for k in set(STYLE_KEYS) | looks.ART_KEYS | {'fx'}:
            if k in old:
                new[k] = old[k]
            else:
                new.pop(k, None)
    bits = (['位置' if {'x', 'y'} & set(place) else '', '字号' if 'size' in place else '', '角度' if 'rotation' in place else '', '颜色字体' if style else ''])
    return '、'.join(b for b in bits if b)


def sticker_like(doc, c, W, H):
    """副轨上的画面算不算贴纸：调节片段不算；没缩小的视频（scale 0.9 以上，整屏空镜、竖着的素材放在横屏上也是）和铺了画布八成以上的都不算，
    套贴纸动画会缩、挪着露出底下。图片照旧按占多大算。"""
    if c.get('adjust'):
        return False
    image = str(c.get('media') or '').lower().endswith(('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'))
    if not image and float(c.get('scale') or 1) >= 0.9:
        return False
    l, t, r, b = placed(doc, c, W, H)
    cover = max(0.0, min(r, W) - max(l, 0)) * max(0.0, min(b, H) - max(t, 0)) / (W * H)
    return cover < 0.8


def styled(c):
    """已经有进出场或关键帧的（用户或上一次 pack 弄的）：不加 --replace 就不动，免得叠两层。"""
    return bool(c.get('keys') or c.get('alpha_in') or c.get('alpha_out'))


def width_units(c, W, H):
    """字大约多宽（单位：半个画布宽），按字号和字数估。"""
    rows = str(c.get('text') or ' ').split('\n')
    px = max(len(r) for r in rows) * float(c.get('size') or 8) * float(c.get('scale') or 1) * 7.5 * min(W, H) / 1080
    return min(px, float(c.get('line_width') or 0.82) * W) / (W / 2)


def command(work, me, argv):
    from .ops import episode, load_doc, step, rev, new_id, place, track_edit, clip_of, face_covered
    ep, o = opts_of(argv)
    name, rel, path = episode(work, ep)
    doc = load_doc(path, rel)
    cv = doc.get('canvas') or {}
    W, H = float(cv.get('width') or 1920), float(cv.get('height') or 1080)
    lines, notes = [], []
    vis = [(t, c) for t in doc['tracks'] if not t.get('hidden') for c in t.get('clips') or [] if not c.get('hidden')]
    texts = [(t, c) for t, c in vis if t.get('kind') == 'text']
    subs = [(t, c) for t, c in texts if role(t, c) == 'subtitle']
    titles = [(t, c) for t, c in texts if role(t, c) == 'title']
    stickers = [(t, c) for t, c in vis if role(t, c) == 'sticker' and t.get('kind') != 'audio' and (t.get('kind') == 'text' or sticker_like(doc, c, W, H))]
    broll = [c for t, c in vis if t.get('kind') == 'video' and role(t, c) == 'sticker' and not c.get('adjust') and not sticker_like(doc, c, W, H)]
    mains = [(t, c) for t, c in vis if t.get('kind') == 'video' and role(t, c) == 'video' and not c.get('adjust')]
    if not texts and not stickers:
        raise Bad(f'这一集还没有字和贴纸，没东西可包装。先放标题和字幕（cut text {name} 标题字 --at 0 --dur 3；cut subs {name} 字幕.srt），再 pack。')

    # 1. 调子：没写 --mood 就量主画面（整集三分之一处那一段）
    mood, base_m = o['mood'], None
    if mains:
        total = max(c['start'] + c['duration'] for _, c in mains)
        tr0, c0 = min(mains, key=lambda x: abs(x[1]['start'] + x[1]['duration'] / 2 - total / 3))
        try:
            base_m, where = measure(work, doc, c0, 'video')
        except Bad as e:
            notes.append(f'主画面量不了（{e}）')
    if not mood:
        mood = looks.pick(base_m, '', 'clip', 'video', 3)[0] if base_m else '正式'
        lines.append(f'调子按「{mood}」：' + (f'量了主画面 {c0["id"]}（亮度 {base_m["luma"]:.2f}、饱和度 {base_m["sat"]:.2f}、'
                                            f'{"偏暖" if base_m["warm"] > 0.06 else "偏冷" if base_m["warm"] < -0.08 else "不冷不暖"}、{"很花" if base_m["busy"] > 0.32 else "不花"}）猜的，'
                                            '不对就加 --mood 重来。' if base_m else '没有主画面可量，按正式。'))
    else:
        lines.append(f'调子按你写的「{mood}」。')

    # 2. 标题：按内容挑模板，在模板放字的位置量底下画面，看不清就换同类的下一套
    plan_titles = []
    for grp in groups_of(titles)[:8]:
        (tm, main), sub = grp[0], (grp[1] if len(grp) > 1 else None)
        text = main.get('text')
        tpl, why = looks_find.pick_template(text, mood, None, sub[1].get('text') if sub else None)
        try:
            spot = dict(main, **{k: v for k, v in looks.LIB[tpl]['parts'][0]['fields'].items() if k in ('x', 'y', 'size', 'align', 'line_width')})
            m, _ = measure(work, doc, spot, 'text')
            tpl, why = looks_find.pick_template(text, mood, m['rgb'], sub[1].get('text') if sub else None)
        except Bad:
            m = None
        plan_titles.append((grp, tpl, why, m))
    if len(groups_of(titles)) > 8:
        notes.append(f'标题多于 8 组，只包装了前 8 组（其余用 cut style {name} 模板名 片段 单独套）')

    # 3. 字幕：量最多 3 条，挑在最差那条上也看得清的一种，整条统一
    sub_art, sub_why = None, ''
    if subs:
        sample = [subs[int(i * (len(subs) - 1) / 2)] for i in range(min(3, len(subs)))] if len(subs) > 1 else subs
        ms = []
        for _, c in dict(((c['id'], (t, c)) for t, c in sample)).values():
            try:
                ms.append(measure(work, doc, c, 'text')[0])
            except Bad:
                pass
        best = None
        lums = [x['luma'] for x in ms]
        swing = (max(lums) - min(lums)) if lums else 0
        for a in SUB_ARTS:
            worst = min((looks.art_contrast(a, x['rgb'])[0] for x in ms), default=7)
            plate = looks.LIB[a]['fields']['bg_alpha'] >= 0.5
            score = (min(worst, 9) / 9 * 3 + (1.2 if mood in looks.LIB[a]['mood'] else 0) - (1 if any(x['busy'] > 0.32 for x in ms) and not plate else 0)
                     + (1.5 if plate and swing > 0.15 else 0))   # 一条条字幕底下忽亮忽暗：带底条的哪条都看得清
            if best is None or score > best[0]:
                best = (score, a, worst)
        sub_art = best[1]
        lum = [x['luma'] for x in ms]
        sub_why = (f'量了 {len(ms)} 条底下的画面（亮度 {min(lum):.2f} 到 {max(lum):.2f}' + ('，忽亮忽暗，用带底条的稳' if swing > 0.15 and looks.LIB[sub_art]['fields']['bg_alpha'] >= 0.5 else '')
                   + f'），{looks.LIB[sub_art]["label"]}在最差那条上对比度 {best[2]:.1f}:1'
                   if ms else '底下画面量不了，按调子挑')

    # 4. 贴纸：量了按调子挑进出场和循环
    plan_stk, held, unsure = [], [], []
    if len(stickers) > 12:
        notes.append(f'贴纸多于 12 个，只给前 12 个加了动画（其余用 cut style {name} 预设名 片段 单独套）')
    if broll:
        notes.append(f'副轨上 {len(broll)} 段铺满画面的空镜没当贴纸，没动')
    for t, c in stickers[:12]:
        kind = 'text' if t.get('kind') == 'text' else 'clip'
        if o['replace'] or not styled(c):   # 拿来挡脸、挡字的不能淡、不能闪：一变淡，挡着的就露出来
            face = bool(c.get('solid')) or face_covered(work, doc, c)
            if face:
                held.append(f'- {c["id"]} 像在挡东西（{"纯色块" if c.get("solid") else "底下有一张脸被它盖住"}），没加动画，免得变淡露出底下。要是装饰，想加就用 cut style {name} in-fade out-fade {c["id"]}。')
                continue
            if face is None:
                unsure.append(c['id'])
        m = None
        if len(plan_stk) < 6 and kind == 'clip':
            try:
                m = measure(work, doc, c, 'video')[0]
            except Bad:
                pass
        mm = m or base_m or dict(luma=0.5, rgb=(0.5, 0.5, 0.5), sat=0.3, warm=0, busy=0.1)
        _, chosen, _ = looks.pick(mm, mood, kind, 'sticker', c['duration'], seed=c['id'])
        plan_stk.append((t, c, [n for k, (n, _) in chosen.items() if k != 'art']))

    def plan(d):
        changed, said = [], []
        n_titles = n_stk = 0
        # 标题
        for grp, tpl, why, m in plan_titles:
            pairs = [clip_of(d, c['id']) for _, c in grp]
            if any(t.get('locked') for t, _ in pairs):
                said.append(f'- {grp[0][1]["id"]} 在锁住的轨上，没动。')
                continue
            if not o['replace'] and any(styled(c) for _, c in pairs):
                said.append(f'- 标题 {grp[0][1]["id"]} 已经有自己的进出场，没动（要整套换成 {tpl} 加 --replace）。')
                continue
            try:
                use = pairs[:len(looks.LIB[tpl]['parts'])]
                keep = [{} if o['replace'] else {k: c[k] for k in own_look(c)[0]} for _, c in use]   # 先放回用户摆的位置，关键帧才按它算
                news, _ = looks.apply_template(tpl, [(t['kind'], c) for t, c in use], cv, keep)
            except ValueError as e:
                said.append(f'- {grp[0][1]["id"]}：{e}')
                continue
            kept = []
            for (t, c), new in zip(pairs, news):
                if not o['replace']:
                    k = keep_own(c, new)
                    if k:
                        kept.append(f'{c["id"]} 的{k}')
                changed.append((c, new))
            ids = '+'.join(c['id'] for _, c in pairs)
            n_titles += 1
            said.append(f'- 标题 {ids}「{str(grp[0][1].get("text"))[:12]}」→ {tpl} {looks.LIB[tpl]["label"]}（{looks.LIB[tpl]["group"]}）：{why}。'
                        + (f'保留了你设的 {"，".join(kept)}，只加了这套的进出场（要整套换加 --replace）。' if kept else ''))
        # 字幕
        if sub_art:
            n, skip, tiny = 0, 0, []
            for t, c in subs:
                t, c = clip_of(d, c['id'])
                if t.get('locked') or (styled(c) and not o['replace']):
                    skip += 1
                    continue
                try:
                    new, _ = looks.apply('text', c, [sub_art, 'in-fade', 'out-fade'], 0.12, o['replace'])
                except looks.Conflict:
                    skip += 1
                    continue
                except ValueError:   # 短得放不下渐显渐隐的碎条：只换花字
                    new = looks.apply('text', c, [sub_art])[0]
                    tiny.append(c['id'])
                changed.append((c, new))
                n += 1
            if n:
                said.append(f'- 字幕 {n} 条 → {sub_art} {looks.LIB[sub_art]["label"]}，每条渐显渐隐 0.12 秒，位置不动：{sub_why}。'
                            + (f'另有 {skip} 条已经有自己的进出场或在锁住的轨上，没动（要一起换加 --replace）。' if skip else '')
                            + (f'{"、".join(tiny[:5])}{"等" if len(tiny) > 5 else ""} 太短（不到 0.15 秒），只换了花字、没加渐显渐隐。' if tiny else ''))
            else:
                said.append(f'- 字幕 {skip} 条都已经有自己的进出场或在锁住的轨上，没动（要统一换成 {sub_art} 加 --replace）。')
        # 贴纸
        for t, c, names in plan_stk:
            t, c = clip_of(d, c['id'])
            if t.get('locked'):
                continue
            if styled(c) and not o['replace']:
                said.append(f'- 贴纸 {c["id"]} 已经有自己的进出场，没动（要换加 --replace）。')
                continue
            try:
                new, _ = looks.apply('text' if t['kind'] == 'text' else 'video', c, names, None, o['replace'])
            except looks.Conflict:
                said.append(f'- 贴纸 {c["id"]} 已经有自己的进出场，没动（要换加 --replace）。')
                continue
            except ValueError as e:
                said.append(f'- 贴纸 {c["id"]}：{e}')
                continue
            changed.append((c, new))
            n_stk += 1
            said.append(f'- 贴纸 {c["id"]} → ' + '、'.join(f'{x} {looks.LIB[x]["label"]}' for x in names) + f'（调子{mood}，按片段 {c["duration"]:g} 秒挑的）。')
        said.extend(held)
        if n_stk and unsure:
            said.append(f'- {"、".join(unsure[:6])} 底下是什么没看成。要是拿来挡脸、挡字的，加了动画会露出来，就用 cut undo {name} 撤掉。')
        # 没有贴纸：在第一个标题旁边补一个表情
        add = None
        if not stickers and n_titles and o['sticker']:
            grp, tpl, _, m = plan_titles[0]
            main = next((new for c, new in changed if c['id'] == grp[0][1]['id']), grp[0][1])
            kind_, _ = looks_find.classify(main.get('text'))
            if len(grp) > 1 and looks_find.looks_like_name(grp[0][1].get('text'), grp[1][1].get('text')):
                kind_ = '人名'
            emoji = EMOJI_BY_CLASS.get(kind_) or EMOJI_BY_MOOD.get(mood, '✨')
            w = width_units(main, W, H)
            left = float(main.get('x') or 0) - (0 if main.get('align') == 'left' else w if main.get('align') == 'right' else w / 2)
            right = left + w
            x = right + 0.09 if right + 0.09 <= 0.88 else max(-0.88, left - 0.09)
            y = min(0.85, float(main.get('y') or 0) + 0.1)
            sticker = dict(id=new_id(d), start=main['start'], duration=main['duration'], text=emoji, font='Segoe UI Emoji', size=11, color='#ffffff',
                           bold=False, italic=False, align='center', x=round(x, 4), y=round(y, 4), scale=1, rotation=0, opacity=1, line_width=0.3,
                           stroke_width=0, bg_alpha=0, shadow=0.3)
            _, chosen, _ = looks.pick(m or base_m or dict(luma=0.5, rgb=(0.5, 0.5, 0.5), sat=0.3, warm=0, busy=0.1), mood, 'text', 'sticker', sticker['duration'], seed=sticker['id'])
            names = [n for k, (n, _) in chosen.items() if k != 'art']
            for want in (names, ['in-fade', 'out-fade'], []):   # 标题很短时退到渐显渐隐，再短就不加动画
                try:
                    sticker, _ = looks.apply('text', sticker, want)
                    names = want
                    break
                except ValueError:
                    continue
            add = sticker
            said.append(f'- 没有贴纸，在 {main["id"]} 旁边补了一个表情贴纸 {emoji}（{"按标题的意思「" + kind_ + "」" if kind_ else "按调子「" + mood + "」"}挑的），'
                        + ('、'.join(f'{x} {looks.LIB[x]["label"]}' for x in names) or '标题太短没加动画') + f'，放在新的文字轨「贴纸」上（{sticker["id"]}）。不要就 --no-sticker 或删掉这一段。')
        elif not stickers and o['sticker'] and not plan_titles:
            said.append(f'- 没有标题也没有贴纸，贴纸没补（先 cut text {name} 标题字 --at 0 --dur 3 放标题再 pack）。')
        if not changed and not add:
            raise Bad('看了一遍，没有能改的（字都在锁住的轨上，或者都有自己的进出场；要一起换加 --replace）。' + ''.join('\n' + x for x in held))
        what = '整集包装：' + '、'.join(x for x in (f'{n_titles} 组标题套模板' if n_titles else '', f'字幕统一 {looks.LIB[sub_art]["label"]}' if sub_art else '',
                                                    f'{n_stk} 个贴纸加动画' if n_stk else '', '补一个表情贴纸' if add else '') if x)
        news = {c['id']: new for c, new in changed}

        def apply(dd):
            for t in dd['tracks']:
                for c in t.get('clips') or []:
                    if c.get('id') in news:
                        new = news[c['id']]
                        c.clear()
                        c.update(new)
            if add:
                tr = track_edit(dd, 'add', 'text', '贴纸')
                dd['tracks'].append(tr)
                place(tr, add)

        def say(d2):
            return '\n'.join([what + '。' + rev(d2)] + lines + said + (['- ' + '；'.join(notes) + '。'] if notes else [])
                             + [f'都是普通的模板、花字和关键帧，剪辑页里能逐项改；不满意一次 cut undo {name} 全撤。要换哪一处：cut style {name} 模板名或预设名 片段编号。'
                                f'导出前可以 cut export {name} --draft 看效果。'])
        first = changed[0][0] if changed else add
        tracks = list(dict.fromkeys(t['id'] for t in d['tracks'] for c in t.get('clips') or [] if c.get('id') in news))
        return dict(what=what, track=tracks[0] if tracks else None, clip=first['id'], at=first['start'], dur=first['duration'], tracks=tracks,
                    apply=apply, say=say)
    return step(work, me, name, 'preset', plan, o['why'], o['force'])
