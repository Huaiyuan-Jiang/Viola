"""cut fx：画面特效和特效模板。数据和说明在 fx.py，展开做法在 shell/cut/fx.js（剪辑页预览、导出都走 model.js 的 flatten）。
写进时间线的是画面片段上的 effects 列表，剪辑页「特效」里能逐个改强度、删。"""
import difflib
import re

from . import fx, looks
from .looks_cmd import expand, measure, describe, role_of, MOODS, PICK_WORDS
from .main import Bad


def args_of(argv):
    o = dict(amount=None, frm=None, len=None, mood='', replace=False, why='', force=False)
    rest, i = [], 0
    while i < len(argv):
        a = argv[i]
        if a in ('--replace', '--force'):
            o[a[2:]] = True
        elif a in ('--amount', '--from', '--len', '--mood', '--why'):
            if i + 1 >= len(argv):
                raise Bad(f'{a} 后面要写值。写法：{fx.FX_USAGE}')
            v = argv[i + 1]
            if a in ('--amount', '--from', '--len'):
                try:
                    v = float(v)
                except ValueError:
                    raise Bad(f'{a} 要写数字，你写的是 {v!r}。')
                if a == '--amount' and not 0 <= v <= 1 or a != '--amount' and v < 0:
                    raise Bad('--amount 写 0 到 1；--from、--len 写秒数。')
            o['frm' if a == '--from' else a[2:]] = v
            i += 1
        elif a.startswith('--'):
            raise Bad(f'cut fx 没有 {a} 这个选项。写法：{fx.FX_USAGE}')
        else:
            rest.append(a)
        i += 1
    if not rest:
        raise Bad(f'写法：{fx.FX_USAGE}')
    if o['mood'] and o['mood'] not in MOODS:
        raise Bad(f'--mood 写 {"、".join(MOODS)} 之一。不写就按画面猜。')
    episode, words = rest[0], rest[1:]
    action = words[0] if words and words[0] in PICK_WORDS else 'apply'
    if action != 'apply':
        words = words[1:]
    known = set(fx.EFFECT_DESC) | set(fx.TEMPLATE_DESC) | {'none'}
    names = [w for w in words if w in known]
    ids = [w for w in words if w not in known]
    if not ids:
        raise Bad('请写要加特效的画面片段编号（c_ 开头，用 cut show 集名 查），或者画面轨编号（比如 v1，整条轨一起加）。')
    if action == 'apply' and not names:
        odd = next((w for w in ids if not w.startswith('c_') and not re.fullmatch(r'[vt]\d+', w)), None)
        close = difflib.get_close_matches(odd, list(known), 3, 0.5) if odd else []
        raise Bad((f'没有叫 {odd} 的特效。' + (f'你要的可能是 {"、".join(close)}。' if close else '') if odd else '请写特效名或模板名，或者写 pick（只量不改）、auto（量完直接加）。')
                  + '用 cut fx list 看全部名字。')
    if action != 'apply' and names:
        raise Bad(f'{action} 是让软件自己挑，不用再写名字；要指定就去掉 {action}。')
    if 'none' in names and len(names) > 1:
        raise Bad('none 是去掉全部特效，单独写。')
    return episode, action, names, ids, o


def command(work, me, argv):
    from .ops import episode, load_doc, clip_of, step, rev
    if argv[:1] == ['search']:   # 按用途搜特效，收藏的排前面
        from .fav_cmd import fx_search
        return fx_search(work, argv[1:])
    if argv[:1] == ['list']:
        try:
            return fx.fx_listing(argv[1] if len(argv) > 1 else 'all') + (
                '\n挑法：先 cut fx 集名 pick 片段编号，软件量这一段的画面（亮度、颜色、有没有人脸）、按调子挑，回话说为什么；想直接加用 auto；要指定就写名字。'
                '\n转场（两段之间）不在这里，用 cut transition 或 cut style list transition 看；' + fx.ONLY_BETWEEN)
        except ValueError as e:
            raise Bad(str(e))
    name, action, names, ids, o = args_of(argv)
    name, rel, path = episode(work, name)
    doc = load_doc(path, rel)
    ids = expand(doc, ids, clip_of)
    found = []
    for cid in ids:
        tr, c = clip_of(doc, cid)
        if tr.get('kind') != 'video':
            raise Bad(f'{cid} 不是画面片段。特效只加在画面轨的片段上（视频、图片、纯色）；字的动画用 cut style。')
        found.append((tr, c))
    if action in PICK_WORDS and len(found) > 12:
        raise Bad(f'{action} 一次最多量 12 段，你选了 {len(found)} 段。先量一段，再把挑中的名字加到别的段上。')
    picks, lines = {}, []
    if action in PICK_WORDS:
        for tr, c in found:
            if c.get('solid'):
                picks[c['id']] = 'tpl-beat'
                lines.append(f'{c["id"]}：纯色片段，没有画面可量，只适合动感的几种；挑卡点（闪光加冲击放大）。')
                continue
            m, where = measure(work, doc, c, 'video')
            mood = o['mood'] or looks.pick(m, '', 'clip', role_of(tr, c), c['duration'])[0]
            k, why = fx.pick_effects(m, mood, c['duration'])
            picks[c['id']] = k
            lab = (fx.TEMPLATE_DESC.get(k) or fx.EFFECT_DESC[k])[0]
            lines.append(f'{c["id"]}：{where}。{describe(m)}。')
            lines.append(f'- 调子按「{mood}」' + ('' if o['mood'] else '（没写 --mood，按画面猜的，不对就加 --mood 重挑）') + f'；挑 {k} {lab}：{why}。')
            lines.append(f'- 照抄加上：cut fx {name} {k} {c["id"]}')
        if action == 'pick':
            return '\n'.join(lines + ['只量了、没改。要换就把名字换掉再加；cut fx list 看全部说明。'])

    def plan(d):
        changed = []
        for cid in ids:
            tr, c = clip_of(d, cid)
            if tr.get('locked'):
                raise Bad(f'{cid} 在锁住的轨 {tr["id"]} 上，先解锁。')
            want = [picks[cid]] if cid in picks else names
            try:
                new = fx.apply(c, want, o['amount'], o['frm'], o['len'], o['replace'])
            except ValueError as e:
                raise Bad(str(e))
            if new != c:
                changed.append((tr, c, new, want))
        if not changed:
            raise Bad('选中的片段已经是这样了，没有改动。')
        labels = sorted({(fx.TEMPLATE_DESC.get(n) or fx.EFFECT_DESC.get(n) or ('去掉特效',))[0] for *_, w in changed for n in w})
        what = f'给 {len(changed)} 个画面片段' + ('去掉了特效' if names == ['none'] else f'加了「{"、".join(labels)}」')

        def apply_(_d):
            for _, clip, new, _ in changed:
                clip.clear()
                clip.update(new)

        def say(d2):
            out = lines + [what + '。' + rev(d2)]
            for _, _, new, _ in changed[:5]:
                es = new.get('effects') or []
                out.append(f'- {new["id"]}：' + ('没有特效了' if not es else '、'.join(
                    f'{e["kind"]} {fx.EFFECT_DESC[e["kind"]][0]}' + (f' 强度{e["amount"]:g}' if 'amount' in e else '')
                    + (f' 从第{e["from"]:g}秒' if (e.get('from') or 0) > 0 else ' 接着切点前的进度' if e.get('from') else '') + (f' {e["len"]:g}秒' if e.get('len') else '') for e in es)) + '。')
            if len(changed) > 5:
                out.append(f'- 另外 {len(changed) - 5} 段同样加好了。')
            out.append(f'写在片段的 effects 里，剪辑页属性栏「特效」能改强度、删。导出前可以 cut export {name} --draft 看效果。')
            return '\n'.join(out)
        first = changed[0]
        return dict(what=what, track=first[0]['id'], clip=first[1]['id'], at=first[1]['start'], dur=first[1]['duration'],
                    tracks=list(dict.fromkeys(t['id'] for t, *_ in changed)), apply=apply_, say=say)
    return step(work, me, name, 'preset', plan, o['why'], o['force'], near=dict(clip=ids[0]))
