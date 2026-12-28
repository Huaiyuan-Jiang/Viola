"""要点卡片对讲话：--says 集名@起-止，照成片那几秒讲的话填卡片的字，成员不用自己听、不用自己抄。

那几秒说了什么由 cut 算（cut said，和 cut words 同一套：口播的逐词时间换到时间线秒数，没转写过用字幕轨），
anim 不读 cut 的文件，走 plugin.json 的 hands（anim_said）：请求文件放在 动画/ 下，cut 把结果写回同一个文件。
填好的字记在这一场的 text 里，和成员自己写的一样，要改就 anim set 名字 场号 --items …；场里另记 says（集名、起、止、填了什么），
分镜顶层记 at：整段动画放进时间线从第几秒开始，每张照讲话填的卡片才对得上它那几秒（叠加层 anim put 没写 --at 就用它）。"""
import json
import re

from . import card_lines
from . import work as W
from .card_lines import bare, clauses_of, match
from .work import Bad

SAYS = re.compile(r'^(?P<ep>.+?)\s*[@＠]\s*(?P<a>\d+(?:\.\d+)?)\s*[sS秒]?\s*[-–—~～到至]\s*(?P<b>\d+(?:\.\d+)?)\s*[sS秒]?$')
CUT = re.compile(r'[，,；;、：:]')   # 一句太长时在这些地方断开
END = '。.！!…～~'   # 句末去掉的标点；问号留着，不然问话会变成断言
LIMIT = dict(title=20, item=24, quote=40)
KINDS = ('要点', '金句', '标题')
FIELDS = ('title', 'items', 'quote')
WORD = re.compile(r'[A-Za-z0-9]+|[\u3400-\u9fff]')
NAMES = dict(title='标题', items='要点', quote='金句', sub='副标题')
LONGEST = 30.0   # 一张卡片最长放这么多秒
SAME = 0.05      # 几张卡片算出来的起点差这么多秒以内算一样
HOW = '--says 集名@起-止（成片的第几秒到第几秒，比如 --says 第1集@3-8.5）：照那几秒讲的话填卡片的字（要点、金句、标题），不用自己抄；填好以后照样能 anim set 改字。'


def parse(raw):
    m = SAYS.match(str(raw or '').strip())
    if not m:
        raise Bad(f'--says 写成 集名@起-止，比如 --says 第1集@3-8.5（成片的第 3 到 8.5 秒）。你写的是 {raw!r}。')
    a, b = float(m['a']), float(m['b'])
    if b <= a:
        raise Bad(f'--says 的止（{b:g}）要比起（{a:g}）大。')
    if b - a > LONGEST:
        raise Bad(f'一张卡片最长对 {LONGEST:g} 秒的话，你写的是 {b - a:g} 秒。分成几张卡片，每张写它那几秒。')
    return W.episode_name(m['ep']), a, b


def q(text):
    """回话里给成员照抄的一个参数：有空格、引号、| 之类的加英文双引号（字里的英文双引号已在 pieces 换成中文的）。"""
    text = str(text).replace('"', '\\"')
    return f'"{text}"' if not text or re.search(r'[\s"\'|;&<>()$`\\]', text) else text


def name_arg(ctx, name):
    return '动画名' if name.startswith('-') else (ctx or {}).get('quote_path', q)(name)   # 横线开头的要写在 -- 后面，这几句后面还要接别的


def inputs(ctx, name):
    root = W.Path(ctx['work']).resolve()
    folder, rel = W.anim_dir(root, name)
    files = [f'{rel}/{W.PLAN}']
    for source in (folder / W.SCENES, folder / W.ASSETS):
        files.extend(p.relative_to(root).as_posix() for p in source.rglob('*') if p.is_file())
    return files


def action(ctx, sub, name, *opts):
    return ' '.join(('anim', sub, *opts, '--', q(name)) if name.startswith('-') else ('anim', sub, name_arg(ctx, name), *opts))


def put_again(ctx, name, episode, *opts, original=None):
    """再放一次的整条命令。时间线本来就会变（放别的卡、加字幕、用户自己动一下），放的时候照最新的再对一遍，所以不登记成不许变的编号。"""
    if original:
        return 'anim ' + ' '.join(map(q, original))
    return ' '.join(('anim', 'put', *opts, '--', q(name), q(episode)) if name.startswith('-') else ('anim', 'put', q(name), q(episode), *opts))


def after_save(ctx, a, told):
    if hasattr(a, 'placement'):
        ep, opts, note = a.placement
        return '\n'.join(filter(None, (told, '放进时间线对着那几秒：' + put_again(ctx, a.name, ep, *opts) + note)))
    return told


def heard(work, ctx, name, episode, a, b):
    """cut 说的那几秒的原话，前后各多带一句：[{start, end, text, share, head, use}]、照的是口播还是字幕。use 是上不上卡片。"""
    hand = ctx.get('anim_said')
    ask = f'cut said {q(episode)} --from {a:g} --to {b:g}'
    if not callable(hand):
        raise Bad(f'这里接不上剪辑那边，取不到讲话。先用 {ask} 看那几秒说了什么，再用 --items、--title 写进去。')
    home = W.folder(work, W.HOME)
    request = W.handoff(home, '讲话')
    W.write_text(request, json.dumps({'from': a, 'to': b}, ensure_ascii=False))
    try:
        text, code = hand(episode, W.rel_of(work, request))
        got = json.loads(request.read_text(encoding='utf-8')) if not code else {}
    except (OSError, ValueError):
        got, text, code = {}, '结果读不出来', 1
    finally:
        try:
            request.unlink()
        except OSError:
            pass
    found = [dict(s) for s in got.get('sentences') or [] if isinstance(s, dict) and clean(s.get('text') or '')]   # 只有标点的句子不算
    if code or not any(s.get('share') for s in found):
        raise Bad(f'取不到 {episode} 第 {a:g} 到 {b:g} 秒讲的话：{text}')
    for s in found:   # 一多半落在这几秒里的用整句，只擦到一点的不用（正好一半的归开头那边）；不到两个字的不用
        s['use'] = (s['share'] > 0.5 or s['share'] == 0.5 and bool(s.get('head'))) and len(''.join(WORD.findall(s['text']))) > 1
    return found, got.get('source') or '口播'


def faces(work, ctx, name, episode, a, b):
    """成片那几秒，下面的画面里脸在哪：[(左, 上, 右, 下)]，都是占画面的几成。接不上剪辑、看不了的回 None。"""
    hand = ctx.get('anim_said')
    if not callable(hand):
        return None
    request = W.handoff(W.folder(work, W.HOME), '讲话')
    W.write_text(request, json.dumps({'from': a, 'to': b, 'faces': True}, ensure_ascii=False))
    try:
        hand(episode, W.rel_of(work, request))
        got = json.loads(request.read_text(encoding='utf-8')).get('faces')
        return None if not isinstance(got, list) else [tuple(float(v) for v in f) for f in got if len(f) == 4]
    except (OSError, ValueError, TypeError, AttributeError):
        return None
    finally:
        try:
            request.unlink()
        except OSError:
            pass


def rows(found, used=None, rest=''):
    """原话一句一行：第几到第几秒、说了什么、是前一句后一句还是放在卡上哪里（used 是 {第几句: 放在哪里}，没有的写 rest）。改没改口、差没差字，看的人自己定。"""
    on = [i for i, s in enumerate(found) if s['share']]
    out = []
    for i, s in enumerate(found):
        tags = ['前一句' if i < on[0] else '后一句' if i > on[-1] else (used or {}).get(i, rest), '只有字幕，没核实真说了' if s.get('by') else '']
        tag = '，'.join(t for t in tags if t)
        out.append(f'- 第 {round(s["start"], 2):g} 到 {round(s["end"], 2):g} 秒：{s["text"]}' + (f'（{tag}）' if tag else ''))
    return '\n'.join(out)


def named(found):
    """那几秒一句录音都没有、全是照字幕来的，不叫原话。"""
    return '字幕上写的' if all(s.get('by') for s in found if s['share']) else '讲的原话'


def written(a, skip=()):
    """成员自己写的字，列在原话下面对着看。"""
    out = [NAMES[k] + ''.join(f'「{x.strip()}」' for x in re.split(r'[|｜\n]', str(getattr(a, k))) if x.strip()) for k in FIELDS + ('sub',) if getattr(a, k, None) and k not in skip]
    return f'\n卡上你自己写的：{"；".join(out)}。' if out else ''


def clean(text):
    """一句里的换行去掉、英文双引号换成中文的（回话里给的命令才能照抄），句末的标点去掉。"""
    text = re.sub(r'\s*\n\s*', '', str(text)).strip()
    n = iter(range(10 ** 6))
    text = re.sub('"', lambda m: '“' if next(n) % 2 == 0 else '”', text)
    return text.rstrip(END).strip()


def pieces(sentences, limit, cut=None):
    """一句一条；太长的在逗号处断开，再长的截到 limit 字（cut 里记下截掉的原话）。"""
    out = []
    for s in sentences:
        text = clean(s['text'])
        parts = [text] if len(text) <= limit else [p.strip() for p in CUT.split(text) if p.strip()]
        for p in parts:
            if len(p) > limit and cut is not None:
                cut.append(p)
            out.append(p if len(p) <= limit else p[:limit])
    return [p for p in out if p]


def start_of(scenes, scene):
    """这一场在整段动画里第几秒出现：前面不是叠层的场的时长加起来；叠层和底下那场同时出现。"""
    sid = str(scene.get('over') or scene['id'])
    at = 0.0
    for s in scenes:
        if str(s['id']) == sid:
            return at
        if not s.get('over'):
            at += float(s.get('dur') or 0)
    return at


def over(plan):
    """叠在实拍上的动画：叫成员另做一个时，命令里带上 --overlay，不然铺满底色。"""
    return ' --overlay' if plan.get('overlay') and not plan.get('plate') else ''


def place(plan, a, told, firm=True, scenes=None):
    """照各场的 says 重算分镜顶层的 at（整段放进时间线从第几秒开始），在 add、set、rm 之后调。
    几张卡片算出来不一样（讲话的间隔和动画里场的间隔对不上）：firm 时报错不存，否则去掉 at 并在回话里说。
    scenes 是存之前的各场（add 时含新加的一场、set 时含改过的那一场），没给就是分镜里现在的。回给成员的话（told 后面接「放进时间线」那句或对不上那句）。"""
    scenes = plan['scenes'] if scenes is None else scenes
    marks = [(s, float(s['says']['start']) - start_of(scenes, s)) for s in scenes if isinstance(s.get('says'), dict)]
    if not marks:
        plan.pop('at', None)
        return told
    other = next((s for s, _ in marks if s['says'].get('episode') != marks[0][0]['says'].get('episode')), None)
    if other:   # 一段动画只能放进一集：两集的卡片算出来的秒数碰巧一样也不能混
        raise Bad(f'第 {marks[0][0]["id"]} 场的字取自 {marks[0][0]["says"]["episode"]}，第 {other["id"]} 场取自 {other["says"]["episode"]}，不能放在同一个动画里。'
                  f'每一集的卡片各做一个动画：anim make 新名字 {other.get("template") or "要点"}{over(plan)} --says {q(other["says"]["episode"] + "@" + format(float(other["says"]["start"]), "g") + "-" + format(float(other["says"]["end"]), "g"))}。')
    first = marks[0][1]
    odd = [(s, at) for s, at in marks if abs(at - first) > SAME]
    if not odd and first < -SAME:   # 前面的场比讲话还长：放在第 0 秒也比讲话晚，不说对得上
        s = marks[0][0]
        raise Bad(f'第 {s["id"]} 场对的是 {s["says"]["start"]:g} 秒的话，可它在动画里第 {start_of(scenes, s):g} 秒才出现，整段动画放在第 0 秒也晚了 {-first:g} 秒。'
                  f'这张卡片单独做一个动画：anim make 新名字 {s.get("template") or "要点"}{over(plan)} --says {q(s["says"]["episode"] + "@" + format(float(s["says"]["start"]), "g") + "-" + format(float(s["says"]["end"]), "g"))}。')
    if not odd:
        at = round(max(first, 0.0), 3)
        plan['at'] = at
        ep = marks[0][0]['says']['episode']
        opts = ['--no-plate'] if plan.get('plate') else [] if plan.get('overlay') else ['--at', f'{at:g}']
        a.placement = ep, opts, f'（整段动画从第 {at:g} 秒开始，每张照讲话填的卡片正好在它那几秒出现）。'
        return told
    plan.pop('at', None)
    s, at = odd[0]
    head = marks[0][0]
    why = (f'第 {head["id"]} 场对的是 {head["says"]["start"]:g} 秒的话、在动画里第 {start_of(scenes, head):g} 秒出现，'
           f'第 {s["id"]} 场对的是 {s["says"]["start"]:g} 秒的话、在动画里第 {start_of(scenes, s):g} 秒出现：'
           f'讲话相隔 {float(s["says"]["start"]) - float(head["says"]["start"]):g} 秒，动画里相隔 {start_of(scenes, s) - start_of(scenes, head):g} 秒，整段放进时间线只能对上一张。')
    fix = f'每张卡片做成一个动画、各放各的：anim make 新名字 {s.get("template") or "要点"}{over(plan)} --says {q(s["says"]["episode"] + "@" + format(float(s["says"]["start"]), "g") + "-" + format(float(s["says"]["end"]), "g"))}。'
    if firm:
        raise Bad(why + fix)
    return '\n'.join(x for x in (told, why + fix) if x)


NUDGE = '这张卡片的字和出现的秒数要对着讲话'
UNCHECKED = '没有和讲话对'   # 带着这几个字的那句，anim make 也要说出来


def nudge(plan, a, template, scene_id):
    """要点、金句卡没写 --says：多半是自己抄字、自己掐秒（两张卡做进同一个动画，掐出场秒数能掐很久）。回一句指向 --says，写了就不说。
    在新的一场存进分镜之前调：plan 里还没有这一场。"""
    if getattr(a, 'says', '') or template not in ('要点', '金句'):
        return ''
    cards = 1 + sum(s.get('template') in ('要点', '金句') for s in plan['scenes'])
    more = (f'这是这个动画里的第 {cards} 张卡片，已经加进来了。几张卡片要各自对着不同那几秒的讲话，就一张做一个动画、各放各的；'
            f'另做好以后从这里删掉这一张（anim rm {q(a.name)} {scene_id}），再重渲这个动画，不然成片里会放两遍。' if cards > 1 else '')
    return (f'{NUDGE}的，用 --says 集名@起-止：anim make 新名字 {template} --says 集名@2-6{" --overlay" if plan.get("overlay") else ""}'
            '（2-6 换成这句话在成片里的起止秒数；要点得拆得出两条以上，只有一句短话就用金句），'
            '软件照成片那几秒的口播填字、定好放进时间线的秒数，不用自己抄、自己掐。口播还没放上时间线就先放口播，再做卡片。' + more)


def edited(work, a, ctx, scene):
    """anim set 改了照讲话填的那张卡的字、没写 --says：把它对着的那几秒的原话再列一遍，不拦。"""
    was = scene.get('says')
    if not isinstance(was, dict) or a.says or not written(a):
        return ''
    try:
        found, source = heard(work, ctx, a.name, was['episode'], float(was['start']), float(was['end']))
    except Bad as error:
        return str(error)
    except (KeyError, TypeError, ValueError):
        return ''
    return f'照 {was["episode"]} 第 {was["start"]:g} 到 {was["end"]:g} 秒做的卡。{named(found)}（{source}），前后各多列一句：\n{rows(found)}{written(a)}'


CARDS = ('要点', '金句')   # 叠在实拍上时，字要对得上那几秒讲的话
EDGE = (0.3, 0.6)   # 卡出来以前刚说完这么多秒以内、卡收走以后这么多秒以内开口的，也算那几秒讲的
AROUND = 45.0   # 对不上的那一行，往前往后找这么多秒，看是什么时候讲的
BACK = '.核过的字.json'   # 动画/ 下：{动画名: {退过一次的那一行: 成员写的原因}}。同一张卡同一行只退一次，再来就放，原因留在这里和这件活的记录里
ASK = ('{card}卡叠在实拍上，字默认由软件照那几秒的录音取，你只挑哪几秒：anim make 名字 {card} --says 集名@起-止 --overlay。'
       '要自己写字，也一起写上 --says：软件逐行和那几秒的转写对，明摆着不是那几秒讲的退回来一次，写明那几秒讲了什么。那几秒没人说话、或者字是用户点名要的，照样写 --says，软件认得出。')


def timelines(work):
    """这个项目有没有剪辑的集：没有就没有讲话可对。"""
    base = W.Path(work) / W.EPISODES
    return base.is_dir() and any(not p.name.endswith(('.live.json', '.busy.json')) for p in base.glob('*.json'))


def pool(found, source, a=0.0, b=0.0):
    """那几秒说了的：[一小句, …]。碰到 a 到 b 秒的每一句、紧挨着的（EDGE）都算；回话里原样摆出来、说不清是谁说的那些字也算（是漏掉的话成员可以自己写上）。"""
    texts = [x['text'] for x in found if x['share'] or b and x['end'] >= a - EDGE[0] and x['start'] <= b + EDGE[1]]
    if '原样写着' in source or '画面里的人也在说' in source:
        laid = re.findall('「(.*?)」', source)
        texts += [*laid, ''.join(laid)]
    return clauses_of(texts)


def spoken(work, ctx, name, episode, a, b):
    """那几秒说了什么：(heard 的句子, 照的是什么, 那几秒没人说话)。只有说不清是谁说的字幕、和口播叠着的话时，句子是空的，那些话在「照的是什么」里。没转写过的照旧报错。"""
    try:
        return (*heard(work, ctx, name, episode, a, b), False)
    except Bad as error:
        if '没有人说话' in str(error):
            return [], '', True
        if '原样写着' in str(error) or '画面里的人也在说' in str(error):
            return [], str(error), False
        raise


def lines_of(text):
    """卡上的一行行字：[(哪个字段, 那一行)]。没写标题的占位「要点」不算。"""
    got = [(k, x.strip()) for k in FIELDS for x in (re.split(r'[|｜\n]', str(text.get(k) or '')) if k == 'items' else [str(text.get(k) or '')]) if x.strip()]
    return [(k, x) for k, x in got if not (k == 'title' and x == '要点')]


def asked_for(text, ctx, before=()):
    """卡上哪几行是用户自己要写的（只留字的写法）。before：做这张卡时已经认出来、记在 says 里的，换了一轮说别的事也还算。"""
    asked = (ctx or {}).get('heard')
    asked = list(asked()) if callable(asked) else []
    return {bare(x) for _, x in lines_of(text) if bare(x) in set(before or ()) or card_lines.wanted(x, asked)}


def unsaid(work, ctx, name, episode, a, b, text, found, source, fine=(), title=''):
    """卡上哪几行明摆着不是 a 到 b 秒讲的：([(哪个字段, 那一行, 为什么)], [放行了、要提一句的])。fine：不用对的那几行（用户自己要写的、没改过的）。
    标题多半是概括：别的时候原样讲过的才算，不然放行。title：这张卡的标题，写着「别这样做」的，下面的条目不带「不要」也对。"""
    clauses, off, soft, wide = pool(found, source, a, b), [], [], None
    warn = bool(card_lines.WARN.search(str(title or text.get('title') or '')))
    for k, x in lines_of(text):
        if bare(x) in fine:
            continue
        how = match(x, clauses, warn)
        if how == '反了':
            if k != 'title' or not any(bare(x) in c for c in clauses):   # 标题就是「不要」后面那几个字：在说这件事，不是说反了
                off.append((k, x, f'「{x}」原话前面还有「不」「没」这样的字，照抄意思就反了'))
        elif how in ('没讲', '拿不准'):
            if wide is None:   # 看看是什么时候讲的
                try:
                    wide = [y for y in heard(work, ctx, name, episode, max(0.0, a - AROUND), min(b + AROUND, max(0.0, a - AROUND) + 119))[0] if y['end'] <= a + 0.5 or y['start'] >= b - 0.5]
                except Bad:
                    wide = []
            then = [(match(x, pool([dict(y, share=1)], ''), warn), y) for y in wide]
            at = next((y for h, y in then if h == '一样' and (how == '没讲' or len(bare(x)) > 2)), None) or next((y for h, y in then if h == '差不多' and k != 'title' and (how == '没讲' or len(bare(x)) > 5)), None)
            if at:
                off.append((k, x, f'「{x}」是第 {round(at["start"], 2):g} 到 {round(at["end"], 2):g} 秒讲的'))
            elif k != 'title' and how == '没讲':
                off.append((k, x, f'「{x}」那几秒没讲到，前后也没找到'))
            elif k != 'title':
                soft.append(f'「{x}」和那几秒的原话只对上一部分，拿不准，照放了')
        if (bad := card_lines.clashing(x, clauses)) and not (off and off[-1][1] == x):   # 价格、折扣、年限写错一位，看的人就信了：也退一次
            off.append((k, x, f'「{x}」里写的是 {bad[0][0]}，那几秒讲的是 {bad[0][1]}'))
        elif how in ('差不多', '拿不准') and (wrong := card_lines.odd_figures(x, clauses)):
            soft.append(f'「{x}」里的 {"、".join(wrong)} 那几秒没讲到，和原话对一下')
    return off, soft


def told(found, source):
    return f'那几秒{named(found) if found else "说的"}（{source}）' + (f'，前后各多列一句：\n{rows(found)}' if found else '')


def said_there(template, found):
    """那几秒真讲的话写成 --items、--quote，成员照抄。凑不出一张时回空串。"""
    texts = [p for s in found if s.get('share') and len(''.join(WORD.findall(s['text']))) > 1 for p in pieces([s], LIMIT['item'])]
    if template == '要点' and len(texts) > 1:
        return f'--items {q("|".join(texts[:6]))}'
    return f'--quote {q("，".join(texts)[:LIMIT["quote"]])}' if template == '金句' and texts else ''


def sent_back(work, name):
    """这个动画的卡上，哪几行退过一次了：{那一行: 成员写的原因}。以前的记录只有行，没有原因。"""
    try:
        got = json.loads((W.Path(work) / W.HOME / BACK).read_text(encoding='utf-8')).get(name) or {}
        return dict(got) if isinstance(got, dict) else dict.fromkeys(got, '')
    except (OSError, ValueError, AttributeError, TypeError):
        return {}


def sort_out(work, name, off, why='', ctx=None):
    """对不上的几行分开：没退过的（记下来，这回退），退过一次又来的（放行，成员写的原因记下来）。同一行不退第二次。
    原因和退没退过，全软件记在一份里（ctx 的 once，项目的 .creator/照样出.json），卡上那一行没变就一直算数。单独跑这个插件、ctx 里没有它的时候，记在 BACK 里。"""
    known, why = sent_back(work, name), str(why or '').strip()[:200]
    if callable(once := (ctx or {}).get('once')):
        new, again = [], []
        for x in off:
            passed, given = (True, known[bare(x[1])]) if bare(x[1]) in known else once(f'动画/{name}', '卡上写的和口播对不上', bare(x[1]), why)
            (again if passed else new).append((*x[:3], given or why))
        if again and callable(ctx.get('emit')):
            ctx['emit']('kept', name=name, items=[x[2] for x in again], why='；'.join(dict.fromkeys(x[3] for x in again if x[3])) or '没写原因')
        return new, again
    new, again = [x for x in off if bare(x[1]) not in known], [x for x in off if bare(x[1]) in known]
    noted = {bare(x[1]): why for x in again if why and known[bare(x[1])] != why}
    if again and callable((ctx or {}).get('emit')):
        ctx['emit']('kept', name=name, items=[y for _, _, y in again], why=why or '；'.join(dict.fromkeys(known[bare(x[1])] for x in again if known[bare(x[1])])) or '没写原因')
    if new or noted:
        path = W.folder(work, W.HOME) / BACK
        try:
            got = json.loads(path.read_text(encoding='utf-8'))
            got = got if isinstance(got, dict) else {}
        except (OSError, ValueError):
            got = {}
        got[name] = {**known, **noted, **{bare(x[1]): '' for x in new}}
        W.write_text(path, json.dumps(got, ensure_ascii=False))
    return new, again


def reason(work, name, again, why=''):
    """这几行为什么照放：这次写的，或者以前写过、记着的。"""
    known = sent_back(work, name)
    return str(why or '').strip() or '；'.join(dict.fromkeys(x for x in (y[3] if len(y) > 3 else known.get(bare(y[1])) for y in again) if x))


def insisted(again, why=''):
    """退过一次、成员又放的那几行，回话里留的一句。"""
    kept = f'你写的原因是「{str(why).strip()[:200]}」，照放了' if str(why or '').strip() else '你又放了一次，没写原因，照放了'
    heard_otherwise = [y for _, _, y, *_ in again if not y.endswith(('秒讲的', '前后也没找到'))]   # 意思反了的、数字不一样的：听到了，是和写的不一样
    unheard = [x for _, x, y, *_ in again if y not in heard_otherwise]
    return '；'.join(x for x in ((''.join(f'「{x}」' for x in unheard) + f'那几秒没听到，{kept}') if unheard else '', *(f'{y}，{kept}' for y in heard_otherwise)) if x) + '。真不一样的，交片时跟用户说一声' * bool(heard_otherwise)


ONCE = ('只改真写错的。没写错、或者用户就是要这样，在刚才那条命令后面加 --why "一句原因"，照样放，这几处不会再退。'
        '不许为了让它不响去挪卡片、挪字幕、加动画、改时长。')


def refill(name, scene_id, template, episode, a, b, found):
    """照那几秒真讲的话改这张卡的命令：字写在命令里，场号、颜色、位置都不动。凑不出一张时回空串。"""
    words = said_there(template, found)
    return f'anim set {q(name)} {scene_id} --says {q(f"{episode}@{a:g}-{b:g}")} {words}' if words else ''


def fit(work, ctx, a, episode, start, end, template, found, source, fine=(), title=''):
    """做卡、改卡时：成员这次写的字（a 里的）逐行对。有明摆着不是那几秒讲的，退回来一次，写明是哪一行、那几秒讲了什么；成员再来就照做，写了原因的记下来，回一句说明（没有就是空串）。"""
    text = {k: getattr(a, k) for k in FIELDS if getattr(a, k, None)}
    off, soft = unsaid(work, ctx, a.name, episode, start, end, text, found, source, fine, a.title or title)
    new, again = sort_out(work, a.name, off, getattr(a, 'why', ''), ctx)
    if new:
        words, body = said_there(template, found), 'items' if template == '要点' else 'quote'
        raise Bad(f'这次先没做，卡上有 {len(new)} 行和成片第 {start:g} 到 {end:g} 秒讲的对不上：{"，".join(y for _, _, y, *_ in new)}。{told(found, source)}\n'
                  + (f'要照那几秒真讲的写，就把 --{body} 换成 {words}；' if words else '') + f'转写听错的先 material fix 改。{ONCE}')
    return '；'.join(x for x in (insisted(again, reason(work, a.name, again, getattr(a, 'why', ''))), *soft) if x)


def recheck(work, a, ctx, scene):
    """anim set 改了叠在实拍上的卡、没写 --says：成员这次写的那几行照它对着的那几秒再对，没写的字段一个字不动。回 (says 记录, 给成员的话)。
    没有 says 的旧卡这里不对，放的时候照它真出现的那几秒对。"""
    was, old = scene.get('says'), scene.get('text') or {}
    mine = {k: getattr(a, k) for k in FIELDS if getattr(a, k, None)}
    if not isinstance(was, dict) or not mine:
        return None, edited(work, a, ctx, scene)
    try:
        episode, start, end = was['episode'], float(was['start']), float(was['end'])
    except (KeyError, TypeError, ValueError):
        return None, ''
    owner = asked_for(mine, ctx, was.get('owner'))
    try:
        found, source, quiet = spoken(work, ctx, a.name, episode, start, end)
    except Bad as error:   # 没转写过、接不上剪辑那边：没法对，照写的改
        return dict(was, **({'owner': sorted(owner)} if owner else {})), str(error)
    note = '' if quiet else fit(work, ctx, a, episode, start, end, scene.get('template'), found, source, owner | {bare(x) for _, x in lines_of(old)}, old.get('title') or '')
    told_ = '' if quiet else f'照 {episode} 第 {start:g} 到 {end:g} 秒做的卡。' + (f'{note}。' if note else '') + f'{told(found, source)}{written(a)}'
    return dict(was, **({'owner': sorted(owner | set(was.get('owner') or ()))} if owner or was.get('owner') else {})), told_


def card_words(plan):
    """这段动画里要点、金句卡现在的每一行（只留字的写法）。"""
    return sorted({bare(x) for s in plan['scenes'] if s.get('template') in CARDS for _, x in lines_of(s.get('text') or {})})


def gate(work, ctx, plan, name, episode, at, settled=(), speed=1.0, why=''):
    """anim put：叠在实拍上的要点、金句卡，照它真出现的那几秒再逐行对一遍。明摆着对不上的退回来一次，写明是哪一行、那几秒讲了什么、怎么改；再放就放，写了原因的记下来，回话里留一句。
    settled：已经在时间线上、字没改过的那几行（换颜色重渲、用户自己挪过），不再对。
    标题模板做的字（人名条、片头大字也用它）不拦：写的是别的时候原样讲过的话，回一句给成员看。"""
    spans, bad, soft, cards = W.spans(plan), [], [], sum(s.get('template') in CARDS for s in plan['scenes'])
    for s in plan['scenes'] if callable(ctx.get('anim_said')) else ():
        text, head = s.get('text') or {}, s.get('template') == '标题'
        if not head and s.get('template') not in CARDS:
            continue
        a, b = (round(x / speed + at, 3) for x in spans[str(s['id'])])
        fine = asked_for(text, ctx, (s.get('says') or {}).get('owner')) | set(settled)
        if not head and all(bare(x) in fine for _, x in lines_of(text)):   # 都是用户点名要的、或者早就在片子里的：不用对
            continue
        try:
            found, source, quiet = spoken(work, ctx, name, episode, a, b)
        except Bad as error:   # 没转写过：没法对，不拦
            soft += [] if head else [f'第 {s["id"]} 场的字没有对：{error}']
            continue
        if quiet:
            continue
        if head:
            off = [y for k in ('title', 'sub') if text.get(k) for y in unsaid(work, ctx, name, episode, a, b, dict(title=text[k]), found, source, fine)[0]]
            if off:
                soft.append(f'第 {s["id"]} 场在成片第 {a:g} 到 {b:g} 秒：{"，".join(y for _, _, y in off)}。照放了，要不要改你定。{told(found, source)}')
            continue
        off, more = unsaid(work, ctx, name, episode, a, b, text, found, source, fine)
        off, again = sort_out(work, name, off, why, ctx)
        off = [x[:3] for x in off]
        more = [x for x in (insisted(again, reason(work, name, again, why)), *more) if x]
        if off:
            fix = refill(name, s['id'], s['template'], episode, a, b, found) if cards < 2 else ''
            bad.append(f'第 {s["id"]} 场在成片第 {a:g} 到 {b:g} 秒：{"，".join(y for _, _, y in off)}。{told(found, source)}\n'
                       + (f'照那几秒真讲的改：{fix}；或者' if fix else f'一个动画里有几张卡，间隔要对得上讲话：每张另做一个动画，anim make 新名字 {s["template"]} --overlay --says {q(f"{episode}@{a:g}-{b:g}")}，或者' if cards > 1 else '那几秒的话凑不出这张卡：换成金句卡，或者') + '放到讲这几行的那几秒。')
        elif more:
            soft.append(f'第 {s["id"]} 场：{"；".join(more)}。')
    if bad:
        raise Bad(f'{name} 这次先没放进时间线，时间线上原来的都没动：卡上的字和它出现的那几秒对不上。\n' + '\n'.join(bad) + f'\n{ONCE}')
    return ''.join('\n' + x for x in soft)


def fold(a):
    """--text title=… 这种写法写的卡片字段，先挪进 --title 这些参数里：核对、记录、回话和画面用的是同一份字。"""
    rest = []
    for kv in getattr(a, 'text', None) or []:
        k, sep, v = str(kv).partition('=')
        if sep and k.strip() in FIELDS + ('sub',):
            setattr(a, k.strip(), v)
        else:
            rest.append(kv)
    a.text = rest


def fill(work, a, ctx, template, scene_id='', old=None, strict=False):
    """照 --says 把字写进参数 a（成员这次写了的、上次填过以后成员改过的都不盖），回 (says 记录, 时长, 给成员的话)。
    old 是 anim set 改的那一场（add 时没有）。strict：叠在实拍上的要点、金句卡，成员自己写的字逐行和那几秒对（fit）。"""
    if template not in KINDS:
        raise Bad(f'--says 只给 {"、".join(KINDS)} 这几种卡片填字；{template} 要自己写字段（anim list 看）。')
    episode, start, end = parse(a.says)
    old = old or {}
    before, text = (old.get('says') or {}).get('filled') or {}, old.get('text') or {}
    own = text.get('title') if text.get('title') != before.get('title') else None   # 上次软件自己填的标题不算成员写的，换了几秒就不能再用
    kept = [k for k in FIELDS if old.get('says') and k in text and text[k] != before.get(k, object()) and getattr(a, k, None) is None]   # 上次照讲话填过以后成员写的、改的
    for k in kept:
        setattr(a, k, text[k])
    given = {k for k in FIELDS if getattr(a, k, None) is not None}
    notes, cut, used = [], [], {}
    body = dict(zip(KINDS, ('items', 'quote', 'title')))[template]
    mine = {k: getattr(a, k) for k in given}
    owner = asked_for(mine, ctx, (old.get('says') or {}).get('owner')) if strict else set()   # 用户自己要写的那几行：记下来，以后改颜色、换位置都不再问
    keep = dict(owner=sorted(owner)) if owner else {}
    length = round(min(max(end - start, 0.5), LONGEST), 3)
    if strict and body in given and all(bare(x) in owner for _, x in lines_of(mine)):
        a.title = a.title if template != '要点' or a.title is not None else own or '要点'
        return dict(episode=episode, start=start, end=end, filled={}, **keep), length, f'卡上的字用户自己说过要写，照写的放，{UNCHECKED}。'
    try:
        found, source, quiet = spoken(work, ctx, a.name, episode, start, end) if strict else (*heard(work, ctx, a.name, episode, start, end), False)
    except Bad as error:
        if not strict or body not in given or not callable(ctx.get('anim_said')) or not (W.Path(work) / W.EPISODES / f'{episode}.json').is_file():   # 集名写错了照旧说清
            raise
        a.title = a.title if template != '要点' or a.title is not None else own or '要点'   # 没转写过：没有东西可对，成员写的照放，说清没对过
        return dict(episode=episode, start=start, end=end, filled={}, **keep), length, f'卡上的字照你写的放，{UNCHECKED}。{error}'
    if strict and not quiet and (off := fit(work, ctx, a, episode, start, end, template, found, source, owner, text.get('title') or '')):
        notes.append(off)
    if not found and body not in given:
        raise Bad(f'{episode} 第 {start:g} 到 {end:g} 秒' + (f'没有人说话，软件取不到字。要在这几秒放字就自己写 --{body}。' if quiet else f'没有能直接填的原话：{source}'))
    if body not in given and not any(x['use'] for x in found):   # 卡上的字成员写了就照做
        raise Bad(f'{episode} 第 {start:g} 到 {end:g} 秒没有说完整的一句能上卡片。把秒数往前后放宽，盖住一整句。{named(found)}（{source}）：\n{rows(found)}')
    lines = [(x, i) for i, one in enumerate(found) if one['use'] for x in pieces([one], LIMIT['item'], cut if body not in given else None)]   # 太长的一句拆成几条，记着是第几句的
    if template == '要点':
        if a.title is None:
            first, at = lines[0] if lines else ('', 0)
            if len(lines) > 2 and lines[1][1] != at and len(first) <= LIMIT['title']:   # 第一句整句当得了标题才拿它当标题，不然后半句会丢；只够两条也不拿，标题和第一条会是同一句
                a.title, used[at], lines = first, '标题', lines[1:]
            else:
                a.title = (own or '要点')[:LIMIT['title']]
                notes.append(f'标题先用「{a.title}」')
        if a.items is None:
            if len(lines) < 2:
                raise Bad(f'{episode} 第 {start:g} 到 {end:g} 秒只说了一句，凑不出 2 条要点。换金句模板（anim add {q(a.name)} 金句 --says {q(a.says)}），或者把秒数放宽。{named(found)}（{source}）：\n{rows(found)}')
            if len(lines) > 6:
                notes.append(f'拆出来 {len(lines)} 条，卡片最多 6 条，放了前 6 条')
            a.items = '|'.join(x for x, _ in lines[:6])
            used.update({at: '要点' for _, at in lines[:6]})
    elif template == '金句' and a.quote is None:
        quote, at = '', {}   # at：每一句从第几个字开始
        for i, x in enumerate(found):
            if x['use']:
                quote += '，' if quote and quote[-1] not in '？?' else ''
                at[i] = len(quote)
                quote += clean(x['text'])
        cut = [quote] if len(quote) > LIMIT['quote'] else []
        a.quote = quote[:LIMIT['quote'] - 1] + '…' if cut else quote
        used = {i: '金句' for i, n in at.items() if not cut or n < LIMIT['quote'] - 1}   # 截短以后一个字都没留下的那句不算
    elif template == '标题' and a.title is None:
        a.title, at = lines[0]
        used[at], cut = '标题', [x for x in cut if x.startswith(a.title)]
    filled = {k: getattr(a, k) for k in FIELDS if getattr(a, k, None) is not None and k not in given}
    shown = {k: getattr(a, k) for k in FIELDS if getattr(a, k, None)}
    if kept:
        notes.append(f'{"、".join(NAMES[k] for k in kept)}是你自己写的，没动（要照讲话重填，写上 --items、--quote、--title 就换成你写的）')
    if cut:
        notes.append('太长截短了：' + '；'.join(f'「{x}」' for x in cut[:3]))
    more = source.partition('，')[2]   # 哪段没转写过、哪几条字幕没填：全是照字幕填的也要说
    if quiet or not found:
        note = f'{episode} 第 {start:g} 到 {end:g} 秒' + ('没有人说话，卡上的字没有东西可对，照你写的放。' if quiet else f'的字对过了（{source}）。') + ''.join(f'{x}。' for x in notes)
        return dict(episode=episode, start=start, end=end, filled={}, **keep), length, note
    what = '的字幕' + (f'（{more}）' if more else '') if all(x.get('by') for x in found if x['share']) else f'讲的话（{source}）'
    note = (f'照 {episode} 第 {start:g} 到 {end:g} 秒{what}' + (f'填了字：{"；".join(f"{NAMES[k]}：{v}" for k, v in filled.items())}。' if filled else '做的卡，字都是你自己写的。') + ''.join(f'{x}。' for x in notes)
            + f'\n那几秒{named(found)}，前后各多列一句：\n{rows(found, used, "" if body in given else "没上卡")}{written(a, filled)}'
            + f'\n字要改就 anim set {q(a.name)} {scene_id or "场号"} ' + ' '.join(f'--{k} {q(v)}' for k, v in shown.items()) + '（只改要改的那一样）。')
    record = dict(episode=episode, start=start, end=end, filled={**{k: before[k] for k in kept if k in before}, **filled}, **keep)
    return record, length, note
