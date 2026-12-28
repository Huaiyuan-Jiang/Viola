"""audiofix beauty（人声美化）、voice（变声）、effect（声音效果）三条命令。原文件不动，结果放 素材/录音处理/，
一样长、响度和原来一样（美化默认调到 -16 LUFS），回话给前后量出来的数和换进时间线的照抄命令。"""
import json
import os
from pathlib import Path

from . import ff, voicefx as fx
from .ff import Bad

NL = chr(10)
LIMIT = 600   # 前台最多处理几秒的声音，更长的交给 later
HOW = ('人声美化：audiofix beauty 文件 [--level light|mid|strong]（去低频轰鸣、轻降噪、削掉发闷的中低频、提清晰度和空气感、去齿音、轻压缩，调到 -16 LUFS）；'
       '变声：audiofix voice 文件 名字（大叔、萝莉、青年女声、青年男声、小孩、老人、机器人、广告男声、怪兽、花栗鼠、外星人、女主播；audiofix voice list 看说明）；'
       '声音效果：audiofix effect 文件 名字（回声、电话、扩音器、收音机、对讲机、水下、小房间、大厅、教堂、山谷、隔墙、老唱片、左右环绕、多人齐声；audiofix effect list 看说明）。'
       '文件可以是录音或带声音的视频；加 --ep 集名 --clip 片段 会照时间线上那一段给出换进去的照抄命令。出的文件和原来一样长，换进时间线口型、字幕都不用动。')


def later(ctx, rel, seconds):
    return (f'{rel} 有 {seconds / 60:.1f} 分钟，前台一次只处理 {LIMIT // 60} 分钟以内的。在后台做（不设期限，做完回话里有结果）：\n'
            + ctx['to_background']())


def timeline_lines(work, ep, clip_id, out_rel, seconds, quote, ctx=None):
    """照时间线上那一段给换进去的命令（只读时间线文件）。"""
    if ctx and (ctx.get('resume') or ctx.get('later')):
        if not ctx.get('resume') or not ep or ep == '集名' or not clip_id:
            return ['原来是音频片段就用 cut swap 换入这份录音，入点不变。原来是视频就把原声静音，再用 cut add 放到新音轨，对齐原片段。']
        def cut(op, *words):
            return ctx['resume']('cut', op, ep, *words, files=[out_rel])
    else:
        cut = None
    out_rel = quote(out_rel)
    if not ep or ep == '集名' or not clip_id:
        return [f'换进时间线：原来那段是音频片段就 cut swap 集名 片段 {out_rel} --in 原来的入点（两份一样长，时间对得上）；'
                f'原来是带声音的视频，就 cut set 集名 片段 volume=0 让它不出声，再 cut add 集名 {out_rel} --at 片段开始的秒 --in 入点 --dur 片段长 --new-track。'
                '加 --ep 集名 --clip 片段 我会直接写好。']
    try:
        doc = json.loads((Path(work) / '时间线' / f'{ep}.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        if cut:
            return ['时间线没读到，请用 cut show 核对集名。']
        return [f'没读到 时间线/{ep}.json，换进去的命令自己照 cut show {quote(ep)} 写：cut swap {quote(ep)} {quote(clip_id)} {out_rel} --in 原来的入点。']
    for t in doc.get('tracks') or []:
        for c in t.get('clips') or []:
            if c.get('id') == clip_id:
                start, dur, inp, sp = c.get('start', 0), c.get('duration', 0), c.get('in', 0), c.get('speed', 1)
                if cut and t.get('kind') == 'audio':
                    return ['换进时间线，入点不变：' + cut('swap', clip_id, out_rel, '--in', f'{inp:g}')]
                if cut and t.get('kind') == 'video':
                    add = cut('add', out_rel, '--at', f'{start:g}', '--in', f'{inp:g}', '--dur', f'{dur:g}', '--new-track', *([f'speed={sp:g}'] if sp != 1 else []))
                    return ['先关掉原声：' + cut('set', clip_id, 'volume=0'), '再把新声音放到同一位置：' + add]
                if t.get('kind') == 'audio':
                    return [f'换进时间线（一样长，入点不变）：cut swap {quote(ep)} {quote(clip_id)} {out_rel} --in {inp:g}']
                if t.get('kind') == 'video':
                    tail = f' speed={sp:g}' if sp != 1 else ''
                    return [f'{clip_id} 是带声音的画面，换声音分两步：cut set {quote(ep)} {quote(clip_id)} volume=0（原声不出），'
                            f'cut add {quote(ep)} {out_rel} --at {start:g} --in {inp:g} --dur {dur:g} --new-track{tail}（处理过的声音放到新的一条音轨，和画面对齐）']
                return [f'{clip_id} 是文字片段，没有声音。']
    if cut:
        return ['时间线上没有这个片段，请用 cut show 核对编号。']
    return [f'时间线/{ep}.json 里没有 {clip_id}，用 cut show {quote(ep)} 查编号。']


def prepare(a, work, ctx):
    rel, path = ff.inside(work, a.file)
    info = ff.probe(path)
    if info['seconds'] > LIMIT and not ctx.get('later'):
        return rel, path, info, later(ctx, rel, info['seconds'])
    if a.out:
        ff.out_given(work, a.out, path)
    return rel, path, info, None


def scratch(work, tag):
    folder = ff.own_folder(work, '.creator/scratch/audiofix')
    return folder / f'{tag}_{os.getpid()}.wav'


def finish(a, work, ctx, rel, path, info, tmp, tag, target, head, extra=(), pitch=True):
    """tmp 调到目标响度存成正式文件、量、写回话。"""
    from .main import remember
    t = None if ctx.get('later') else ff.WAIT
    out_rel, out = ff.out_given(work, a.out, path) if a.out else ff.out_path(work, path.stem, tag)
    try:
        gain = fx.match_level(tmp, out, target, info['seconds'], t)
    finally:
        tmp.unlink(missing_ok=True)
    remember(work, out, out_rel, rel, info['seconds'])
    before = fx.analyze(path)
    after = fx.analyze(out)
    gap = fx.gap_after(out, before['gap_frames'])
    try:
        la = ff.loudness(path, None, t)['lufs']
        lz = ff.loudness(out, None, t)['lufs']
    except Bad:
        la = lz = None
    lines = [head + f'：{out_rel}，48 kHz 24 位 wav，和原来一样长（{info["seconds"]:.2f} 秒），原文件没动。',
             '量了处理前→处理后：' + fx.report(before, after, gap, la, lz, pitch), *extra]
    return lines, before, after, out_rel, out


def voice(a, work, ctx):
    if a.name in ('list', '列表', None, ''):
        return fx.menu(fx.VOICES, '变声') + ' 用法：audiofix voice 文件 名字。', 0
    key = fx.find(fx.VOICES, a.name)
    if key is None:
        raise Bad(f'没有叫「{a.name}」的变声。' + fx.menu(fx.VOICES, '能用的变声'))
    v = fx.VOICES[key]
    rel, path, info, hint = prepare(a, work, ctx)
    if hint:
        return hint, 0
    t = None if ctx.get('later') else ff.WAIT
    pitch, formant = v['pitch'], v['formant']
    if v.get('adapt'):   # 青年男声：原声本来就低（男声）时只降一点，不然和大叔撞
        f0 = fx.analyze(path)['f0']
        if f0 is not None and f0 < 200:   # 成年男声说话的中位数多在 100 到 200 赫兹，女声多在 200 以上
            pitch, formant = -2, 0.94
    shift, how = fx.shift_chain(pitch, formant)
    chain = ','.join(shift + ([v['extra']] if v['extra'] else []))
    try:
        target = ff.loudness(path, None, t)['lufs']
    except Bad:
        target = None
    tmp = scratch(work, '变声')
    fx.render(path, tmp, chain, info['seconds'], t)
    note = [f'做法：音高 {pitch:+d} 个半音' + (f'、共振峰 ×{formant:g}（{"嗓子变小" if formant > 1 else "嗓子变大" if formant < 1 else "不变"}）' if formant else '、共振峰跟着音高走')
            + ('（原声本来就是低嗓音，只降了一点）' if pitch != v['pitch'] else '')
            + ('，再加 ' + next(x for x in v['extra'].split(',') if not x.startswith('adelay')).split('=')[0] + ' 等滤镜' if v['extra'] else '') + '；响度调回和原来一样。' + (how + '。' if how else '')]
    lines, before, after, out_rel, _ = finish(a, work, ctx, rel, path, info, tmp, f'变声{v["name"]}', target, f'变成「{v["name"]}」了', note)
    if before['f0'] and after['f0'] and pitch and abs(fx.semis(before['f0'], after['f0']) - pitch) > 2.5:
        lines.append(f'注意：量出来音高变了 {fx.semis(before["f0"], after["f0"]):+.1f} 个半音，和设定的 {pitch:+d} 差得多，'
                     '多半是原声音高本身量不准（杂音多、几个人一起说），由小薇申请、用户本人在听音卡上点「只发这一次」后，才由听写帮手复听这段，成员自己不能听。')
    return NL.join(lines + timeline_lines(work, a.ep, a.clip, out_rel, info['seconds'], ctx.get('quote_path', str), ctx)), 0


def effect(a, work, ctx):
    if a.name in ('list', '列表', None, ''):
        return fx.menu(fx.EFFECTS, '声音效果') + ' 用法：audiofix effect 文件 名字。', 0
    key = fx.find(fx.EFFECTS, a.name)
    if key is None:
        raise Bad(f'没有叫「{a.name}」的声音效果。' + fx.menu(fx.EFFECTS, '能用的效果'))
    e = fx.EFFECTS[key]
    rel, path, info, hint = prepare(a, work, ctx)
    if hint:
        return hint, 0
    t = None if ctx.get('later') else ff.WAIT
    try:
        target = ff.loudness(path, None, t)['lufs']
    except Bad:
        target = None
    tmp = scratch(work, '效果')
    made = []
    try:
        pre = e.get('chain', '')
        if e.get('ir') or e.get('noise') or e.get('crackle'):
            side = scratch(work, '效果素材')
            made.append(side)
            if e.get('ir'):
                fx.impulse(side, *e['ir'])
                w = e.get('wet', 0.4)
                graph = (f'[0:a]aresample={fx.SR},aformat=channel_layouts=stereo' + (f',{pre}' if pre else '') + ',apad=pad_dur=1[d];'   # 垫一秒：6.1 上两路在最后几十毫秒对不齐，会把人声丢掉，丢在垫的这截里，存的时候截掉
                         f'[d]asplit[a][b];[b]highpass=f=200[bh];[bh][1:a]{fx.reverb()}[w];[a][w]amix=inputs=2:weights=\'{1 - w * 0.5:.3f} {w:.3f}\':normalize=0')
            elif e.get('crackle'):
                fx.crackle(side, info['seconds'] + 1)
                graph = f'[0:a]aresample={fx.SR},aformat=channel_layouts=stereo,{pre}[d];[d][1:a]amix=inputs=2:weights=\'1 1\':normalize=0:duration=first'
            else:
                fx.hiss(side, info['seconds'] + 1, e['noise'])
                graph = f'[0:a]aresample={fx.SR},aformat=channel_layouts=stereo,{pre}[d];[d][1:a]amix=inputs=2:weights=\'1 1\':normalize=0:duration=first'
            fx.render(path, tmp, '', info['seconds'], t, extra_inputs=[side], complex_tail=graph)
        else:
            fx.render(path, tmp, pre, info['seconds'], t)
    finally:
        for f in made:
            f.unlink(missing_ok=True)
    how = [e['desc']] + ([f'混响用现算的冲激（{e["ir"][0]:g} 秒衰减）'] if e.get('ir') else [])         + (['叠了一层很轻的底噪'] if e.get('noise') else []) + (['叠了唱片噪声和噼啪声'] if e.get('crackle') else [])
    note = ['做法：' + '；'.join(how) + '；回声和混响的尾巴截在原来的结尾；响度调回和原来一样。']
    lines, _, _, out_rel, out = finish(a, work, ctx, rel, path, info, tmp, f'效果{e["name"]}', target, f'加好「{e["name"]}」效果了', note, pitch=key == 'chorus')
    if e.get('stereo'):
        lr = fx.sway(out)
        if lr:
            lines.insert(2, f'左右声道音量差在 {lr[0]:+.0f} 到 {lr[1]:+.0f} dB 之间来回摆（正的是左边响），声音在两耳之间绕；成品是双声道。')
    return NL.join(lines + timeline_lines(work, a.ep, a.clip, out_rel, info['seconds'], ctx.get('quote_path', str), ctx)), 0


def beauty(a, work, ctx):
    rel, path, info, hint = prepare(a, work, ctx)
    if hint:
        return hint, 0
    t = None if ctx.get('later') else ff.WAIT
    k = fx.LEVELS[a.level]
    before = fx.analyze(path)
    low_voice = before['f0'] is not None and before['f0'] < 165
    mud = 220 if low_voice else 320
    gap = before['gap_db']
    denoise = gap is not None and gap > -55   # 停顿处本来就很静就不降噪：afftdn 在很干净的录音上反而会把停顿抬响好几 dB
    chain = ','.join(['highpass=f=75'] + ([f'afftdn=nr={6 * k:.1f}:nf={max(-80, min(-20, gap + 3)):.0f}'] if denoise else []) + [
        f'equalizer=f={mud}:t=q:w=1:g={-3 * k:.1f}', f'equalizer=f=3500:t=q:w=1.2:g={2.5 * k:.1f}', f'treble=g={1.2 * k:.1f}:f=9000',
        f'deesser=i={min(0.8, 0.5 * k):.2f}:m=0.5:f=0.5', f'acompressor=threshold=-21dB:ratio={2 + k:.1f}:attack=10:release=150:makeup=1'])
    target = a.target if a.target is not None else -16.0
    if not -30 <= target <= -5:
        raise Bad('--target 写 -30 到 -5 之间的响度（LUFS），常用 -16。')
    tmp = scratch(work, '美化')
    fx.render(path, tmp, chain, info['seconds'], t)
    note = [f'做法（{ {"light": "轻", "mid": "中", "strong": "强"}[a.level]}档，按{"低" if low_voice else "高"}嗓音定的中低频）：去 75 赫兹以下的轰鸣、'
            + ('轻降噪、' if denoise else '停顿处已经很静所以没降噪、')
            + f'{mud} 赫兹附近削 {3 * k:.1f} dB（发闷的地方）、3500 赫兹提 {2.5 * k:.1f} dB（清晰）、9000 赫兹以上提 {1.2 * k:.1f} dB（空气感）、去齿音、轻压缩，调到 {target:g} LUFS。']
    lines, b, z, out_rel, out = finish(a, work, ctx, rel, path, info, tmp, '人声美化', target, '人声美化好了', note)
    lines.insert(2, f'发闷的中低频（200 到 450 赫兹）占比 {b["mud"] * 100:.1f}%→{z["mud"] * 100:.1f}%，清晰度频段（2000 到 5000 赫兹）{b["presence"] * 100:.1f}%→{z["presence"] * 100:.1f}%，'
                    f'齿音频段（5000 赫兹以上）{b["sib"] * 100:.1f}%→{z["sib"] * 100:.1f}%。')
    if a.level == 'strong':
        lines.append('强档改得多，可能发薄、发尖，由小薇申请、用户本人在听音卡上点「只发这一次」后，才由听写帮手复听这段，成员自己不能听；能用中档就用中档。')
    return NL.join(lines + timeline_lines(work, a.ep, a.clip, out_rel, info['seconds'], ctx.get('quote_path', str), ctx)), 0
