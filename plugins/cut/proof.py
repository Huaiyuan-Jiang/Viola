"""交片自查：成片出好以后，软件自己再量几样审片员常漏、程序量得出来的毛病，每样一句话：第几秒、什么毛病、怎么改。

审片员容易漏的几样：
- 字卡全程不动（字卡全是静止图时，审片员可能只在回话末尾提一句）；
- 字卡上的字和同时出的字幕几乎是同一句（比如字卡写「今天先讲三件事」，字幕同时也是这一句）；
- 开头留着重录：同一句连说两遍；
- 画面角上一直挂着原片的台标、水印。

快的两样（still、echo）照出片用的时间线算，出片回话里当场说；慢的两样（retake 要听整片，mark 要看整片）在后台做，
结果写进出片草稿区的 proof.json。后台查出来的（SLOW 里那三样）全部只提醒，不标 must，交活时不退回：排比听着像重说，配乐进来像人声变响，
画面的边框像台标，软件分不出来，逼着成员改会把对的片子改坏。
没查成的照实说：哪一样没核、为什么，写进 notes，名字记进 unchecked。`cut proof 编号` 随时看这一份。
其中本来能查、是没跑成的（没启动、出错、中途没了）另记进 broke，交片时由软件对用户说一句（handover.py）；一开始就写满，查成一样去掉一样。
因为没装本机转写而没听的不算这几样，broke 里只记一个 asr：同一个项目只对用户说一次。

proof.json：{"state": "listening" | "done", "film": 成片相对路径, "length": 秒, "findings": [{kind, at, to, say, must, where}], "notes": [...], "unchecked": [没核成的几样], "broke": [没跑成的几样],
"frames": {素材: 看台标时真读到了几格画面}}。
where：一共是哪几处，[{spans: [[起, 止]…], media, corners}]，后两样只有台标那种有；say 里只列前几处，noticed.py 照 where 对用户说全。
proof.pid：后台那个进程的进程号，看它还在不在用。
"""
import difflib
from collections import Counter
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

if __name__ == '__main__' and not __package__:
    # 后台那一半是把本文件当脚本起的（begin），补上包名，下面用到时才引的 audible 才导得进来。
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = Path(__file__).resolve().parent.name

HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
IMAGE = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff'}
MOVE_KEYS = ('scale', 'x', 'y', 'rotation')
STILL_SHARE, STILL_MIN = 0.6, 15.0   # 成片至少这么长、不动的图占到这么多才说
ECHO_LEN, ECHO_SAME, ECHO_BACK = 6, 0.85, 0.7   # 字卡至少几个字；字卡有几成字在字幕里、字幕有几成字在字卡上，两样都够才算同一句
RETAKE_GAP, RETAKE_SAME, RETAKE_LEN = 4.0, 0.8, 5   # 两句隔多少秒以内（隔得开的自问自答不算）、像到几成、多长以上算重录
LISTEN_MOST = 1800    # 成片超过这么长（秒）不在后台听
SMALL = 100_000   # 比这还小的成片文件不起后台
SLOW = dict(retake='有没有同一句话说了两遍', level='前后声音大小差得多不多', mark='四个角有没有台标水印')   # 后台查的三样，没核成时这样说
TALK = '第{}到{}秒，主画面上的人在说话，这些话后台没听。'   # 没有单独口播轨、主画面上有人说话的几秒：没有听
NO_ASR = '这台电脑没装本机转写工具。'
NO_PID = 60   # 记录写着在听、却没有进程号，过了这么多秒就当后台没起来


class Missed(Exception):
    """这一样没查成，带着一句为什么。"""


def missed(names, why, word='这次没查'):
    return f'{"、".join(SLOW[n] for n in names)}，{word}。{why}'


def num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float('inf') else None


def short(v):
    return f'{v:.1f}'.rstrip('0').rstrip('.')


def flat(text):
    """比字用：去掉标点、空白、箭头，英文小写；gfx 命令里写的 \\n 也去掉。"""
    return re.sub(r'[\W_]+', '', str(text or '').replace('\\n', '').lower())


def weight(text):
    """一句话有多长：汉字一个算一，英文、数字一个词算一个半。"""
    return len(re.findall(r'[㐀-鿿]', text)) + 1.5 * len(re.findall(r'[A-Za-z0-9]+', text))


def visible(c):
    return isinstance(c, dict) and c.get('hidden') is not True and (num(c.get('opacity')) is None or num(c.get('opacity')) > 0.02)


def span(c):
    start, dur = num(c.get('start')) or 0.0, num(c.get('duration'))
    return (start, start + dur) if dur and dur > 0 else None


def moves(c):
    """这一段画面自己在动：有大小、位置、角度的关键帧，前后值不一样。"""
    keys = c.get('keys') if isinstance(c.get('keys'), dict) else {}
    for k in MOVE_KEYS:
        vals = {round(num(p[1]) or 0, 4) for p in keys.get(k) or [] if isinstance(p, (list, tuple)) and len(p) >= 2}
        if len(vals) > 1:
            return True
    return False


def still_clip(c):
    media = str(c.get('media') or '')
    return (Path(media).suffix.lower() in IMAGE or c.get('freeze') is True) and not moves(c)


def ep_of(doc, ep):
    return ep or str((doc or {}).get('name') or '集名')


# ---------- 快的两样：照时间线算 ----------

def still(doc, total, ep=''):
    """画面一直是不动的图（字卡、照片没有推拉）：每 0.5 秒看一次，这一刻看得见的画面片段都是不动的图就算不动。"""
    if not total or total < STILL_MIN or not isinstance(doc, dict):
        return []
    pics = [(t, c, span(c)) for t in doc.get('tracks') or [] if isinstance(t, dict) and t.get('kind') == 'video' and t.get('hidden') is not True
            for c in t.get('clips') or [] if visible(c) and span(c)]
    if not pics:
        return []
    n, still_n, tracks, runs, run = int(total / 0.5), 0, [], [], None
    for i in range(n):
        t = i * 0.5 + 0.25
        here = [(tr, c) for tr, c, (a, b) in pics if a <= t < b]
        quiet = bool(here) and all(still_clip(c) for _, c in here)
        if quiet:
            still_n += 1
            tracks += [tr.get('id') for tr, _ in here if tr.get('id') not in tracks]
            run = [run[0], t + 0.25] if run else [t - 0.25, t + 0.25]
        elif run:
            runs.append(run)
            run = None
    if run:
        runs.append(run)
    share = still_n * 0.5 / total
    if share < STILL_SHARE:
        return []
    longest = max(runs, key=lambda r: r[1] - r[0])
    fix = '；'.join(f'cut motion {ep_of(doc, ep)} --track {tid}' for tid in tracks[:3] if tid)
    return [dict(kind='still', at=round(longest[0], 1), to=round(longest[1], 1), must=False,
                 say=f'成片 {short(total)} 秒里有 {short(still_n * 0.5)} 秒画面是一动不动的图（字卡、照片没有推拉），最长一段第 {short(longest[0])} 到 {short(longest[1])} 秒，'
                     f'看着像放幻灯片，审片的人会说「字卡全程静止」。给这些图加缓慢推拉：{fix or "cut motion 集名 --track 画面轨"}，再出一版；故意要静的，回话里说一句。')]


def gfx_texts(work):
    """gfx 做的图上写了什么：时间线/处理过的素材/图形来源.jsonl 里每个文件的整条命令，取出引号里的正文、--label、--source。"""
    book = Path(work) / '时间线' / '处理过的素材' / '图形来源.jsonl'
    out = {}
    try:
        lines = book.read_text(encoding='utf-8', errors='replace').splitlines() if book.is_file() else []
    except OSError:
        return out
    for line in lines:
        try:
            row = json.loads(line)
            words = shlex.split(str(row.get('命令') or '').replace('\\n', ' '), posix=True)   # 卡上的换行写成反斜杠加 n：先换成空格，不让 shlex 吃成字母 n
        except (ValueError, AttributeError):
            continue
        if len(words) < 3 or words[0] != 'gfx':
            continue
        main, small, i = [], [], 2
        while i < len(words):
            w = words[i]
            if w.startswith('--'):
                if w in ('--label', '--source', '--caption') and i + 1 < len(words):
                    small.append(words[i + 1])
                i += 2
                continue
            main.append(w)
            i += 1
        if words[1] == 'card' and main and main[0] in ('说明', '引文', '章节'):
            main = main[1:]
        out[Path(str(row.get('文件') or '')).stem] = (' '.join(main), ' '.join(main + small))   # (大字, 连小标、出处一起)
    return out


def card_text(c, books):
    """画面片段是 gfx 做的图：它上面的字。名字带后缀（卡1_标题_窄）的，按最长的同名前缀认。"""
    stem = Path(str(c.get('media') or '')).stem
    if stem in books:
        return books[stem]   # (大字, 连小标一起)
    best = max((k for k in books if k and stem.startswith(k + '_')), key=len, default=None)
    return books.get(best, ('', ''))


def echo(doc, work, total, ep=''):
    """字卡上的字和同时出的字幕几乎同一句：观众同一句话要读两遍。只看六个字以上的字卡；字幕轨以外、不贯穿全片的字也算字卡。"""
    if not isinstance(doc, dict):
        return []
    subs = []
    for t in doc.get('tracks') or []:
        if isinstance(t, dict) and t.get('kind') == 'text' and '字幕' in str(t.get('name') or '') and t.get('hidden') is not True:
            subs += [(span(c), flat(c.get('text'))) for c in t.get('clips') or [] if visible(c) and span(c)]
    if not subs:
        return []
    books, cards = gfx_texts(work), []
    for t in doc.get('tracks') or []:
        if not isinstance(t, dict) or t.get('hidden') is True:
            continue
        for c in t.get('clips') or []:
            if not visible(c) or not span(c):
                continue
            a, b = span(c)
            if t.get('kind') == 'text' and '字幕' not in str(t.get('name') or '') and (not total or b - a < total * 0.5):
                cards.append((a, b, str(c.get('text') or ''), str(c.get('text') or '')))
            elif t.get('kind') == 'video' and Path(str(c.get('media') or '')).suffix.lower() in IMAGE and (said := card_text(c, books))[1]:
                cards.append((a, b, *said))
    hits = []
    for a, b, big, whole in cards:   # 大字自己，或者连小标一起，和同时的一条字幕（或相邻两条连起来）互相几乎都包含，才算同一句
        near = [s for (x, y), s in sorted(subs) if x < b and y > a and s]
        pieces = near + [near[i] + near[i + 1] for i in range(len(near) - 1)]
        for text in dict.fromkeys((big, whole)):
            mine = flat(text)
            if len(mine) < ECHO_LEN:
                continue
            for cue in pieces:
                same = sum((Counter(mine) & Counter(cue)).values())   # 按字数，不看先后：前后两半调换了位置也算同一句
                if same / len(mine) >= ECHO_SAME and same / len(cue) >= ECHO_BACK:   # 关键词卡（字幕的一小截）不算
                    hits.append((a, b, re.sub(r'\s+', ' ', whole.replace('\\n', ' ')).strip()))
                    break
            if hits and hits[-1][0] == a:
                break
    if not hits:
        return []
    where = '；'.join(f'第 {short(a)} 秒「{t[:24]}」' for a, _, t in hits[:5]) + (f' 等 {len(hits)} 处' if len(hits) > 5 else '')
    return [dict(kind='echo', at=round(hits[0][0], 1), to=round(hits[0][1], 1), must=False, where=[dict(spans=[[round(a, 1), round(b, 1)] for a, b, _ in hits])],
                 say=f'这些字卡和同时出的字幕几乎是同一句话，观众同一句要读两遍：{where}。优先把字卡缩成关键词或数字，保留原意。'
                     '用户要求全程烧录字幕时，保留每句字幕。有意重复强调的，回话里说一句。')]


REVIEW = re.compile(r'审片|审核|核对|review|check|verif', re.I)


def reviewers(mates):
    """团队里管看片的（行当或称呼带审片、核对）：[(seat, title, asked)]。mates 是核心给的 ctx['mates']（函数或列表）。"""
    try:
        got = mates() if callable(mates) else mates or []
    except Exception:
        return []
    return [(str(m.get('seat')), str(m.get('title') or m.get('seat')), bool(m.get('asked'))) for m in got
            if isinstance(m, dict) and REVIEW.search(f'{m.get("trade") or ""} {m.get("title") or ""}')]


def nudge(mates):
    """出片时：审片员这件活还没被问过，就说一句现在请它看（不提醒时，常有出了整片一次没问的，
    也有出了整片很久才头一回问的）。"""
    idle = [(s, t) for s, t, asked in reviewers(mates) if not asked]
    if not idle:
        return ''
    seat, title = idle[0]
    return (f'\n这件活的{title}（{seat}）还一版都没看过。这一版出好就请它看，不用等做到最满意：python .creator/kit/tool.py ask {seat} '
            f'"看 导出/成片名.mp4，对着用户的原话核对时长、字幕和画面上的字、开头结尾、剪开的地方，只说必须改的"，它看的时候你接着做不靠成片的收尾；它看完请它用 cut review 记下结论和要用户本人听的位置（cut review -h 看写法），用户在成片卡片旁边能看到、能点开听。')


BOX_PAD = 1.0   # 标注图出现前后各放宽这么多秒找口播说的词（图常比那句话早一点或晚一点出）
CJK_RUN = re.compile(r'[㐀-鿿]')


def mark_phrases(work):
    """gfx mark 做的标注图框的是哪几句：{文件名不带后缀: [短语]}。记录里有「框内」（识别出的框内原文）就用它，没有就用 --find 后面的短语；
    只用 --box、--text 画的框不知道框里是什么字，值是空列表。"""
    book = Path(work) / '时间线' / '处理过的素材' / '图形来源.jsonl'
    out = {}
    try:
        lines = book.read_text(encoding='utf-8', errors='replace').splitlines() if book.is_file() else []
    except OSError:
        return out
    for line in lines:
        try:
            row = json.loads(line)
            words = shlex.split(str(row.get('命令') or ''), posix=True)
        except (ValueError, AttributeError):
            continue
        if words[:2] != ['gfx', 'mark']:
            continue
        inside = row.get('框内')
        found = [str(x) for x in inside if str(x).strip()] if isinstance(inside, list) else [words[i + 1] for i, w in enumerate(words[:-1]) if w == '--find']
        out[Path(str(row.get('文件') or '')).stem] = found
    return out


CN_DIGITS = str.maketrans('零〇一二两三四五六七八九', '001223456789')


def same_form(text):
    """比之前先归一写法：全角半角统一，单个的中文数字换成阿拉伯数字（「二零二七年」和「2027年」一样）。"""
    import unicodedata
    return unicodedata.normalize('NFKC', str(text or '')).translate(CN_DIGITS)


def grams(text):
    """比「沾不沾」用：相邻两个汉字一组，英文和数字三个字母以上的整词。写法先归一。"""
    text = same_form(text)
    t = flat(text)
    out = {t[i:i + 2] for i in range(len(t) - 1) if CJK_RUN.fullmatch(t[i]) and CJK_RUN.fullmatch(t[i + 1])}
    return out | set(re.findall(r'[a-z0-9]{3,}', str(text or '').lower()))


def heard(doc, work):
    """时间线上说的话：[(起, 止, 字)]。口播录音转写过就用逐词时间，没有就用字幕轨的字和起止。都没有回空。"""
    try:
        from . import ops
        clips = [c for t in doc.get('tracks') or [] if isinstance(t, dict) and t.get('kind') == 'audio' and ops.VOICE.search(str(t.get('name') or ''))
                 for c in t.get('clips') or [] if isinstance(c, dict) and c.get('media')]
        table, _, _ = ops.word_table(work, clips) if clips else ({}, {}, [])
        words = ops.spoken(doc, table) if table else []
    except Exception:   # 自查是提醒，读不到转写就退到字幕
        words = []
    if words:
        return words
    return sorted((*span(c), str(c.get('text') or '')) for t in doc.get('tracks') or [] if isinstance(t, dict) and t.get('kind') == 'text'
                  and '字幕' in str(t.get('name') or '') and t.get('hidden') is not True for c in t.get('clips') or [] if visible(c) and span(c))


def boxed(doc, work, total, ep=''):
    """标注图框住的字，和这张图出现时口播说的话一个词都不沾，多半框错了句或图排错了位置；图排在口播说完以后也点出来。
    换了配图以后红框常常没人再核一遍，审片员说过框错也可能留到终稿。
    框里的字取 gfx mark 的记录，口播取逐词时间（没有就取字幕）。框和口播不是一种文字（中文口播配英文原页）的比不了，记个数不算错。"""
    if not isinstance(doc, dict):
        return []
    phrases = mark_phrases(work)
    if not phrases:
        return []
    words = heard(doc, work)
    if not words:
        return []
    said_cjk = any(CJK_RUN.search(w) for _, _, w in words)
    last = max(b for _, b, _ in words)
    hits, skipped = [], 0
    for t in doc.get('tracks') or []:
        if not isinstance(t, dict) or t.get('kind') != 'video' or t.get('hidden') is True:
            continue
        for c in t.get('clips') or []:
            stem = Path(str(c.get('media') or '')).stem
            if not visible(c) or not span(c) or stem not in phrases or Path(str(c.get('media'))).suffix.lower() not in IMAGE:
                continue
            a, b = span(c)
            if any(x[0] == a and x[2] == stem for x in hits):
                continue
            mine = [p for p in phrases[stem] if grams(p)]
            if not mine:
                skipped += 1
                continue
            if any(bool(CJK_RUN.search(p)) != said_cjk for p in mine):
                skipped += 1
                continue
            near = ''.join(w for x, y, w in words if a - BOX_PAD <= (x + y) / 2 <= b + BOX_PAD)
            if not near:
                if a >= last - 0.05:
                    hits.append((a, b, stem, mine[0], '', None))
                continue
            if any(grams(p) & grams(near) for p in mine):
                continue
            if any(re.search(r'[A-Za-z]', p) for p in mine):   # 中英混写的框（转写常把英文名写成同音字），对不上算没核，不点名
                skipped += 1
                continue
            best = None
            for p in mine:
                want = grams(p)
                for i in range(len(words)):
                    if not want & grams(words[i][2] + (words[i + 1][2][:1] if i + 1 < len(words) else '')):
                        continue   # 从沾到这句的那个词（或那条字幕）起算
                    chunk, j = '', i
                    while j < len(words) and len(flat(chunk)) < len(flat(p)) + 4:
                        chunk += words[j][2]
                        j += 1
                    score = len(want & grams(chunk))
                    if score >= 2 and (best is None or score > best[0]):
                        best = (score, words[i][0], chunk)
            if best is None:   # 整段口播里都找不到这句（中文口播意译了原文，这种时候框往往是对的）：拿不准，算没核，不报
                skipped += 1
                continue
            hits.append((a, b, stem, mine[0], near, best))
    if not hits:
        return []
    hits.sort(key=lambda h: h[0])

    def one(a, b, stem, phrase, near, best):
        if not near:
            return f'第 {short(a)} 秒的「{stem}」框着「{phrase[:20]}」，排在口播说完以后，这时没有人在说话'
        return (f'第 {short(a)} 秒的「{stem}」框着「{phrase[:20]}」，这时口播在说「{near[:16]}」'
                + (f'，这句在口播第 {short(best[1])} 秒「{best[2][:16]}」' if best else ''))
    shown = '；'.join(one(*h) for h in hits[:5]) + (f' 等 {len(hits)} 处' if len(hits) > 5 else '')
    return [dict(kind='boxed', at=round(hits[0][0], 1), to=round(hits[0][1], 1), must=False, where=[dict(spans=[[round(h[0], 1), round(h[1], 1)] for h in hits])],
                 say=f'这些标注图框住的字和图出现时口播说的话一个词都不沾，多半框错了句或图排错了位置：{shown}。'
                     '把图挪到说这句的时候，或照此刻说的话重新框（gfx mark 原图 --find "此刻说的那句"）；确实要这样配的，回话里说一句。'
                     + (f'另有 {skipped} 张是按坐标框的、框的是另一种文字或口播里找不到这句，没核。' if skipped else ''))]


def quick(doc, work, total, ep=''):
    out = []
    for f in (lambda: still(doc, total, ep), lambda: echo(doc, work, total, ep), lambda: boxed(doc, work, total, ep)):
        try:
            out += f()
        except Exception:   # 自查是提醒，算不出来不能拖垮出片的回话
            pass
    return out


# ---------- 慢的两样：后台听、看成片 ----------

def voice_spans(doc):
    """交片核对和重录检测沿用同一套可出声区间。"""
    from . import audible
    try:
        return audible.scan(doc)[1]
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
        return []


RESTART_RUN = 6   # 两句连着有这么多个字一模一样、又占短的那句一半以上，算半句重来（5 个字会把「本期视频的」这类正常的话算进去）


def restarted(a, b):
    """半句重来：相邻两句里有一大截一字不差（比如后一句把前一句的后半截原样又说了一遍，
    或者把前一句的开头重说了一遍，整句并不像八成）。"""
    m = difflib.SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    head = len(os.path.commonprefix([a, b]))   # 从头重来：「小明今天早上」「小明今天早上去了公园」
    return (m.size >= RESTART_RUN and m.size * 2 >= min(len(a), len(b))) or (head >= 4 and head * 2 >= min(len(a), len(b)))


def retake_pairs(sentences, spans):
    """同一句话隔几秒又说一遍（重录没剪净）：相邻三句以内、隔 4 秒以内、去掉标点后像到八成、够长（五个字或三四个英文词以上）。
    回 [(前一遍, 后一遍)]，句子是传进来的那几个 dict。cut words 剪前查和这里交片前听整片用同一套。"""
    def voiced(s):
        mid = (s['start'] + s['end']) / 2
        return any(a - 0.3 <= mid <= b + 0.3 for a, b in spans)
    said = [s for s in sentences if isinstance(s, dict) and num(s.get('start')) is not None and num(s.get('end')) is not None and voiced(s)]
    hits, used = [], set()
    for i, s in enumerate(said):
        if i in used or weight(s.get('text') or '') < RETAKE_LEN:
            continue
        for j in range(i + 1, min(i + 4, len(said))):
            o = said[j]
            if o['start'] - s['end'] > RETAKE_GAP:
                break
            a, b = flat(s.get('text')), flat(o.get('text'))
            if not a or not b or weight(o.get('text') or '') < RETAKE_LEN:
                continue
            if difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= RETAKE_SAME or restarted(a, b):
                hits.append((s, o))
                used.add(j)
                break
    return hits


def retakes(sentences, spans):
    """同一句话隔几秒又说一遍（重录没剪净），连着重说了几遍的并成一处，给审片的一条。"""
    hits = retake_pairs(sentences, spans)
    groups = []   # 连着重说了几遍的并成一处
    for s, o in hits:
        if groups and s['start'] <= groups[-1][1]['end'] + 0.5:
            groups[-1] = (groups[-1][0], o if o['end'] > groups[-1][1]['end'] else groups[-1][1], groups[-1][2] + 1)
        else:
            groups.append((s, o, 1))
    def words(s, most):
        return f'「{str(s.get("text") or "").strip()[:most]}」'
    return [dict(kind='retake', at=round(s['start'], 1), to=round(o['end'], 1), must=False,
                 say=f'第 {short(s["start"])} 到 {short(o["end"])} 秒' + (
                     f'听着像同一句话说了两遍（{words(s, 30)}{"" if flat(s.get("text")) == flat(o.get("text")) else words(o, 30)}）' if n == 1 else
                     f'听着像有几句话各说了不止一遍（从{words(s, 20)}起）')
                     + '。请听一下这几秒，是重录没剪干净，还是有意重复（比如排比）。听出来确实是重录，再剪掉多余的，保留符合原稿的完整一遍。有意重复的、拿不准的都留着，不用改。')
            for s, o, n in groups]


LEVEL_JUMP, LEVEL_SIDE = 10.0, 3   # 前后各三句的说话电平差到这么多分贝算突然变响或变小
LEVEL_RATE = 8000


def pcm(film):
    """成片的声音，8 kHz 单声道 16 位（处理器解码，只抽声音）；抽不出抛 Missed。"""
    exe = shutil.which('ffmpeg')
    if not exe:
        raise Missed('没找到视频处理工具，读不了成片的声音。')
    try:
        done = subprocess.run([exe, '-v', 'error', '-nostdin', '-i', str(film), '-vn', '-ac', '1', '-ar', str(LEVEL_RATE), '-f', 's16le', '-'],
                              capture_output=True, timeout=300, creationflags=HIDE, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise Missed('读成片的声音超时了。') from None
    except (OSError, subprocess.SubprocessError):
        raise Missed('读声音的程序启动不了。') from None
    if done.returncode or not done.stdout:
        raise Missed('成片的声音读不出来，文件可能正被别的程序占着。')
    return done.stdout


def speech_level(raw, a, b):
    """a 到 b 秒说话时的电平（dB）：切成 50 毫秒一格，取最响的两成格子的均方根（停顿、换气不算进去）；太短回 None。"""
    import array
    import math
    seg = array.array('h', raw[int(a * LEVEL_RATE) * 2:int(b * LEVEL_RATE) * 2])
    step = LEVEL_RATE // 20
    cells = sorted((sum(x * x for x in seg[i:i + step]) / step for i in range(0, len(seg) - step + 1, step)), reverse=True)
    if len(cells) < 4:
        return None
    top = cells[:max(2, len(cells) // 5)]
    power = sum(top) / len(top)
    return 10 * math.log10(power / 32768 ** 2) if power > 0 else None


def levels(raw, sentences, spans):
    """有口播的地方，前后几句的电平突然差 10 分贝以上。可能是接句时两段录音没配平，也可能只是配乐进来了：量的是混好的整条声音，分不开。
    前后各取三句比，单独一句情绪起伏不算。"""
    def voiced(x):
        mid = (x['start'] + x['end']) / 2
        return any(a - 0.3 <= mid <= b + 0.3 for a, b in spans)
    said = [(x, speech_level(raw, x['start'], x['end'])) for x in sentences if isinstance(x, dict) and num(x.get('start')) is not None
            and num(x.get('end')) is not None and x['end'] - x['start'] >= 0.4 and voiced(x)]
    said = [(x, v) for x, v in said if v is not None]
    hits = []
    for i in range(LEVEL_SIDE, len(said) - LEVEL_SIDE + 1):
        before = sorted(v for _, v in said[i - LEVEL_SIDE:i])[LEVEL_SIDE // 2]
        after = sorted(v for _, v in said[i:i + LEVEL_SIDE])[LEVEL_SIDE // 2]
        if abs(after - before) >= LEVEL_JUMP:   # 跳在哪一句：这一带相邻两句差得最多的那一处
            j = max(range(max(1, i - 1), min(len(said), i + LEVEL_SIDE)), key=lambda k: (said[k][1] - said[k - 1][1]) * (1 if after > before else -1))
            if not hits or said[j][0]['start'] - hits[-1][0] > 5:
                hits.append((said[j][0]['start'], after - before, str(said[j][0].get('text') or '').strip()[:16]))
    return [dict(kind='level', at=round(t, 1), to=round(t + 1, 1), must=False,
                 say=f'第 {short(t)} 秒（「{w}」）前后，声音突然{"变响" if d > 0 else "变小"}了约 {short(abs(d))} 分贝。这是连配乐、音效一起量的，不一定是人声。'
                     '请听一下，要是说话声自己忽大忽小，再把小的那几段调响一点（口播轨用 cut set 片段 volume=…）；要是配乐或音效进来或停下引起的，不用改。')
            for t, d, w in hits]


def asr_dir():
    if os.environ.get('CREATOR_LOCAL_ASR_DIR'):
        return Path(os.environ['CREATOR_LOCAL_ASR_DIR'])
    base = os.environ.get('CREATOR_PROGRAMS_DIR')
    return Path(base) / 'asr' if base else None


def listen(film, box):
    """本机转写整片（material 的 local_asr.py，录音不出这台电脑）；没装或出错抛 Missed。"""
    script, folder = Path(__file__).resolve().parents[1] / 'material' / 'local_asr.py', asr_dir()
    if not script.is_file() or not folder or not (folder / 'silero_vad.onnx').is_file():
        raise Missed(NO_ASR)
    why = '转写没完成，可能是转写工具没装全，或者成片正被别的程序占着。'
    prefix = Path(box) / 'proof_asr'
    try:
        done = subprocess.run([sys.executable, '-B', '-I', str(script), str(film), str(prefix), '--dir', str(folder)], capture_output=True,
                              timeout=LISTEN_MOST, creationflags=HIDE, stdin=subprocess.DEVNULL)
        got = json.loads(Path(str(prefix) + '.json').read_text(encoding='utf-8')) if done.returncode == 0 else None
    except subprocess.TimeoutExpired:
        got, why = None, '转写超时了。'
    except (OSError, ValueError, subprocess.SubprocessError):
        got = None
    for p in (Path(str(prefix) + '.json'), Path(str(prefix) + '.notes.json')):
        try:
            p.unlink()
        except OSError:
            pass
    if not isinstance(got, list):
        raise Missed(why)
    return got


MW, MH, MARK_PER, FRAMES_LEAST = 192, 108, 6, 4   # 看台标时每帧缩到多大、每份素材取几格、少于几格就看不准


def frame_at(film, t):
    """成片第 t 秒那一帧，缩成 MW×MH 的灰度；取不到抛 Missed。"""
    exe = shutil.which('ffmpeg')
    if not exe:
        raise Missed('没找到视频处理工具，读不了画面。')
    try:
        done = subprocess.run([exe, '-v', 'error', '-nostdin', '-ss', f'{max(0.0, t):.3f}', '-i', str(film), '-frames:v', '1', '-vf',
                               f'scale={MW}:{MH},format=gray', '-f', 'rawvideo', '-'], capture_output=True, timeout=60, creationflags=HIDE, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise Missed('读画面超时了。') from None
    except (OSError, subprocess.SubprocessError):
        raise Missed('读画面的程序启动不了。') from None
    if done.returncode or len(done.stdout) != MW * MH:
        raise Missed('画面读不出来，文件可能正被别的程序占着。')
    return done.stdout


def corner_marks(frames):
    """几格画面（同一份素材）里，画面内容四个角上一直在、几乎不变的清楚边缘：台标、水印。先找出画面内容的范围（去掉黑边），
    角是内容宽的四分之一、高的五分之一。画面本身几乎不动的（静止镜头）分不出哪是台标，不报。回 [角的名字]。"""
    k = len(frames)
    if k < FRAMES_LEAST:
        return []
    col = [sum(f[y * MW + x] for f in frames for y in range(0, MH, 2)) for x in range(MW)]
    row = [sum(f[y * MW + x] for f in frames for x in range(0, MW, 2)) for y in range(MH)]
    xs = [x for x in range(MW) if col[x] / (k * (MH // 2)) > 18]
    ys = [y for y in range(MH) if row[y] / (k * (MW // 2)) > 18]
    if len(xs) < MW // 4 or len(ys) < MH // 4:
        return []
    x0, x1, y0, y1 = xs[0], xs[-1], ys[0], ys[-1]

    def spread(x, y):
        v = [f[y * MW + x] for f in frames]
        m = sum(v) / k
        return (sum((q - m) ** 2 for q in v) / k) ** 0.5
    moving = sorted(spread(x, y) for y in range(y0, y1, 3) for x in range(x0, x1, 3))
    if not moving or moving[len(moving) // 2] < 5:
        return []
    cw, ch = max(6, (x1 - x0) // 4), max(4, (y1 - y0) // 5)
    def hits(cx, cy):
        n = 0
        for y in range(cy, min(cy + ch, MH - 1)):
            for x in range(cx, min(cx + cw, MW - 1)):
                edge = min(max(abs(f[y * MW + x] - f[y * MW + x + 1]), abs(f[y * MW + x] - f[(y + 1) * MW + x])) for f in frames)
                if edge >= 25 and spread(x, y) < 12:
                    n += 1
        return n
    # 中间、同一条边的正中，同样大一块也一直不变（整面墙、天花板这类不动的景）：角上的不是台标
    middle = hits((x0 + x1 - cw) // 2, (y0 + y1 - ch) // 2)
    top, bottom = hits((x0 + x1 - cw) // 2, y0 + 1), hits((x0 + x1 - cw) // 2, y1 - ch - 1)
    corners = {'左上角': (x0 + 1, y0 + 1, top), '右上角': (x1 - cw - 1, y0 + 1, top), '左下角': (x0 + 1, y1 - ch - 1, bottom), '右下角': (x1 - cw - 1, y1 - ch - 1, bottom)}
    return [name for name, (cx, cy, side) in corners.items() if (n := hits(cx, cy)) >= 6 and n >= 3 * max(middle, side)]


def joined(spans):
    """挨着的、叠着的几段并成一段。"""
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 0.05:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


def marks(film, doc, most=30, lost=None, read=None, failed=None):
    """哪几段画面角上挂着原片的台标、水印：按时间线上的画面片段，同一份视频素材的几段合起来取 6 格看（台标跟着素材走）。
    图片、定格（不动的画面分不出台标）和不到 1 秒的片段不取格。最多看 30 份素材，先看用得最长的。
    lost 给一个列表，没看成的、没取格的那几份素材各记一句：哪一份、哪几秒、为什么。read 给一个字典，记每份素材真读到了几格。
    failed 给一个列表，记去读了、画面却读不出来的那几份（图片、定格、短片段本来就不读，不算）。"""
    lost, read, failed = [] if lost is None else lost, {} if read is None else read, [] if failed is None else failed
    by, skipped = {}, {}
    image = lambda media: Path(media).suffix.lower() in IMAGE
    for t in (doc or {}).get('tracks') or []:
        if not isinstance(t, dict) or t.get('kind') != 'video' or t.get('hidden') is True:
            continue
        for c in t.get('clips') or []:
            media = str(c.get('media') or '') if isinstance(c, dict) else ''
            if visible(c) and span(c) and media:
                look = not image(media) and c.get('freeze') is not True and span(c)[1] - span(c)[0] >= 1.0
                (by if look else skipped).setdefault(media, []).append(span(c))
    hits, seen = [], sorted(by.items(), key=lambda kv: -sum(b - a for a, b in kv[1]))
    if len(seen) > most:
        lost.append(f'只看了用得最长的 {most} 份素材，还有 {len(seen) - most} 份没看。')
    for media, spans in seen[:most]:
        times = []
        for a, b in spans[:3]:
            times += [a + 0.1 + (b - a - 0.2) * (i + 0.5) / (MARK_PER // min(3, len(spans))) for i in range(MARK_PER // min(3, len(spans)))]
        frames, why = [], ''
        for t in times:
            try:
                frames.append(frame_at(film, t))
            except Missed as e:
                why = str(e)
        read[media] = len(frames)
        failed += [media] * bool(why)
        if len(frames) < FRAMES_LEAST:
            lost.append(f'第 {short(spans[0][0])} 到 {short(spans[0][1])} 秒（素材 {Path(media).name[:30]}）' + (f'只读到 {len(frames)} 格画面，看不准。' if frames else '一格画面都没读到。') + why)
        elif corners := corner_marks(frames):
            hits.append((spans, Path(media).name, corners))
    looked = joined(s for _, spans in seen[:most] for s in spans)
    for media, spans in skipped.items():
        if media in by:   # 同一份素材有别的段取过格
            continue
        for a, b in joined(spans):
            if not image(media) or not any(x - 0.05 <= a and b <= y + 0.05 for x, y in looked):   # 图片叠在取过格的画面上面的不算漏看
                read[media] = 0
                lost.append(f'第 {short(a)} 到 {short(b)} 秒（素材 {Path(media).name[:30]}）一格画面都没读到。')
    if not hits:
        return []
    where = '；'.join(f'{"、".join(f"第 {short(a)} 到 {short(b)} 秒" for a, b in spans[:3])}（素材 {name[:30]}）{"、".join(corners)}'
                      for spans, name, corners in hits[:5]) + (f' 等 {len(hits)} 份素材' if len(hits) > 5 else '')
    first = hits[0][0][0]
    return [dict(kind='mark', at=round(first[0], 1), to=round(first[1], 1), must=False,
                 where=[dict(spans=[[round(a, 1), round(b, 1)] for a, b in joined(spans[:3])], media=name, corners=corners) for spans, name, corners in hits],   # 只写真取过格的那几段
                 say=f'这几段画面的角上一直有不动的东西：{where}。请看一眼是什么。可能是原片的台标、水印，也可能是边框，或者自己加的标志。'
                     '确实是台标、水印，用户又要求去掉的，再把这几段放大、挪开那个角（cut set 片段 scale=1.2，再用 x、y 往反方向挪），或者换一段素材。别的不用改。')]


def work_of(box):
    """出片草稿区 <项目>/<scratch>/cut/<编号>：往上找到有 时间线 文件夹的那一层。"""
    for p in Path(box).resolve().parents:
        if (p / '时间线').is_dir():
            return p
    return None


def save(box, data):
    tmp = Path(box) / 'proof.json.tmp'
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
    os.replace(tmp, Path(box) / 'proof.json')


def burned(doc):
    """出片用的那一版时间线上，名字带「字幕」的文字轨有没有看得见的字（有就是烧进了画面）；读不了回 None。"""
    if not isinstance(doc, dict) or not isinstance(doc.get('tracks'), list):
        return None
    return any(isinstance(t, dict) and t.get('kind') == 'text' and '字幕' in str(t.get('name') or '') and t.get('hidden') is not True
               and any(visible(c) and str(c.get('text') or '').strip() for c in t.get('clips') or []) for t in doc['tracks'])


def specs(film, doc):
    """成片卡片上列的规格（剪辑页要的）：画面编码、声音编码、字幕烧没烧进画面；没量的写 None（窗口写「未核验」）。"""
    out = dict(video=None, audio=None, burned_subs=burned(doc))
    exe = shutil.which('ffprobe')
    if not exe or not Path(film).is_file():
        return out
    try:
        done = subprocess.run([exe, '-v', 'error', '-show_entries', 'stream=codec_type,codec_name', '-of', 'json', str(film)], capture_output=True,
                              timeout=30, creationflags=HIDE, stdin=subprocess.DEVNULL)
        for st in json.loads(done.stdout.decode('utf-8', 'replace') or '{}').get('streams') or []:
            kind = {'video': 'video', 'audio': 'audio'}.get(st.get('codec_type'))
            if kind and out[kind] is None and st.get('codec_name'):
                out[kind] = str(st['codec_name'])
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return out


def begin(work, box, film_rel, doc, total, size, ep=''):
    """出片回话写好以前调：快的两样当场算好写进 proof.json，慢的两样交给后台。回 (要加进出片回话的几行, 快的结果)。"""
    found = quick(doc, work, total, ep)
    data = dict(state='listening', film=film_rel, length=round(total or 0, 2), size=list(size), findings=found, notes=[], unchecked=list(SLOW), broke=list(SLOW), started=time.time(),
                specs=specs(Path(work) / film_rel, doc))
    from . import saved_review
    data['exportIdentity'] = saved_review.capture(work, box, film_rel)
    lines = [f'- {x["say"]}' for x in found]
    why = '后台自查没启动。'
    try:
        film = Path(work) / film_rel
        if not film.is_file() or film.stat().st_size < SMALL:   # 不像一条真成片（出错的半截、测试里的假成片）：不起后台
            why = '成片文件太小，后台没有听、没有看。' if film.is_file() else '成片不在原来的位置了。'
            raise OSError('no film')
        save(box, data)
        child = subprocess.Popen([sys.executable, '-B', str(Path(__file__).resolve()), str(Path(box).resolve())],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=HIDE)
        try:
            (Path(box) / 'proof.pid').write_text(str(child.pid), encoding='ascii')
        except OSError:
            pass
        tail = ('软件还在后台听一遍、看一遍成片，找同一句说了两遍的、前后声音大小差很多的、角上的台标水印。查到的只是提醒，交活时不会退回来。交之前运行 cut proof '
                + Path(box).name + ' 看一眼。')
    except OSError:
        data.update(state='done', notes=[missed(SLOW, why)])
        tail = missed(SLOW, why) + '请自己听一下、看一眼。'
        try:
            save(box, data)
        except OSError:
            pass
    head = ['交片自查（软件照时间线量的，交之前改好，或在回话里照实说是第几秒、为什么）：'] if found else []
    return head + lines + ([tail] if tail else []), found


def talk_on_picture(work, doc):
    """没有单独口播轨时，主画面轨上自己出声、转写过而且转写里有话的几段：[(起, 止)]。没转写过的、转写里没话的不算。"""
    from . import audible, ops
    out = []
    try:
        main = [t for t in doc['tracks'] if t.get('kind') == 'video' and t.get('main') and not t.get('hidden')]
        table = ops.word_table(work, [c for t in main for c in t['clips'] if c.get('media')])[0]
        for t in main if table else []:
            for c in t['clips']:   # 当成口播轨来问：出不出声、说了哪些词，和真口播轨同一套算法
                one = dict(doc, tracks=[dict(t, kind='audio', name='口播', clips=[c])])
                _, spans, unknown, _ = audible.scan(one)
                if (spans or unknown) and ops.spoken(one, table):
                    out.append((spans or unknown)[0][:2])
    except Exception:   # 只是提醒：转写读不出来当没转写过
        return []
    return joined(out)


def finish_slow(box):
    """后台那一半：听口播找重录，看画面找台标；写回 proof.json。"""
    box = Path(box)
    data = json.loads((box / 'proof.json').read_text(encoding='utf-8'))
    work = work_of(box)
    film = (work / data['film']).resolve() if work and data.get('film') else None
    if film is not None and not film.is_relative_to(work.resolve()):   # 只量项目里的成片：写成绝对路径、往上跳出、链接指出去的都不碰
        film = None
    found, notes, left, broke, read = list(data.get('findings') or []), [], [], [], {}

    def lost(names, why, word='这次没查', ran=False):   # ran：不是没跑成，是本来就不查、或者只没查全，不用专门对用户说
        notes.append(missed(names, why, word))
        left.extend(names)
        broke.extend([] if ran else names)
    sound = ('retake', 'level')
    try:
        doc = json.loads((box / 'timeline.json').read_text(encoding='utf-8-sig'))
        if not isinstance(doc['tracks'], list):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        doc = None
    if not film or not film.is_file():
        lost(SLOW, '成片不在原来的位置了。')
    elif doc is None:
        lost(SLOW, '出这条成片的时间线读不出来。')
    else:
        from . import audible
        try:
            voiced, spans, unknown, _ = audible.scan(doc)
            if not voiced and (talk := talk_on_picture(work, doc)):
                lost(sound, ''.join(TALK.format(short(a), short(b)) for a, b in talk[:5]) + (f'另外还有 {len(talk) - 5} 处。' if len(talk) > 5 else ''), ran=True)
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            spans = unknown = []
            lost(sound, '没认出口播在哪几秒。')
        if spans and (data.get('length') or 0) > LISTEN_MOST:
            lost(sound, f'成片超过 {LISTEN_MOST // 60} 分钟，后台不听。', ran=True)
        elif spans:
            try:
                heard = listen(film, box)
            except Missed as e:
                lost(sound, str(e), ran=str(e) == NO_ASR)
                broke += ['asr'] * (str(e) == NO_ASR)
            else:
                found += retakes(heard, spans)
                try:
                    found += levels(pcm(film), heard, spans)
                except Missed as e:
                    lost(('level',), str(e))
        if unknown and (rest := [n for n in sound if n not in left]):   # 算不出能不能出声的几段没有听；能听的听过了就是没查全
            lost(rest, ''.join(audible.unclear(*u) for u in unknown[:5]) + (f'另外还有 {len(unknown) - 5} 处。' if len(unknown) > 5 else ''), '这次没查全' if spans else '这次没查', ran=True)
        dark, failed, whole = [], [], True
        try:
            found += marks(film, doc, lost=dark, read=read, failed=failed)
        except Exception as error:
            dark.append(f'中途出错了（{type(error).__name__}）。')
            whole = False
        if not dark and not any(read.values()):   # 不管为什么，一格都没取到就不能说没量出毛病
            dark.append('一格画面都没读到。')
        if dark:
            lost(('mark',), ''.join(dark[:5]) + (f'另外还有 {len(dark) - 5} 处。' if len(dark) > 5 else ''),
                 '这次没查全' if any(read.values()) else '这次没查',   # 一格画面都没读到，不能说成只是没查全
                 ran=whole and (any(read.values()) or not failed))
    try:   # 这期间审片员可能用 cut review 记了结论：照最新那份留着，不盖掉
        latest = json.loads((box / 'proof.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        latest = data
    save(box, dict(latest, state='done', findings=found, notes=notes, unchecked=left, broke=broke, frames=read, finished=time.time()))


VERDICTS = {'pass': '审片通过', 'fix': '要改', 'unsure': '拿不准'}
ITEM = re.compile(r'^\s*(\d+(?::\d+(?:\.\d+)?)?(?:\.\d+)?)(?:\s*(?:-|~|～|到|至)\s*(\d+(?::\d+(?:\.\d+)?)?(?:\.\d+)?))?\s*秒?\s+(.+?)\s*$', re.S)
REVIEW_USAGE = ('写法：cut review [编号或集名] --verdict pass|fix|unsure [--must "秒 一句话"]… [--suggest "秒 一句话"]… [--confirm "秒 一句话"]…\n'
                '秒写 68、1:08，一段写 68-71 或 1:08-1:11，不带秒数的直接写话。must 是必须改的，suggest 是建议，confirm 是软件和 AI 都拿不准、'
                '要用户本人听一下或看一下的位置（比如转写没认出、按文稿位置切的那一刀），话里写清为什么拿不准。话写给用户看，用大白话。\n'
                '例：cut review --verdict pass --suggest "30-33 字卡和字幕说的是同一句" --confirm "1:08 转写没认出「先打开设置页」，是按文稿位置切的，请听一下"')


def clock_s(text):
    """68、68.5、1:08、1:08.5 -> 秒。"""
    if ':' in text:
        m, _, s = text.partition(':')
        return int(m) * 60 + float(s)
    return float(text)


def review_items(given, length):
    """--must/--suggest/--confirm 的几条 -> [{at, to, say}]；秒数写错或过了片长退回一句。"""
    out = []
    for raw in given or []:
        m = ITEM.match(raw)
        if not m:
            say = str(raw).strip()
            if say:
                out.append(dict(say=say))
            continue
        at = clock_s(m.group(1))
        to = clock_s(m.group(2)) if m.group(2) else at
        if to < at or (length and at > length + 0.5):
            raise ValueError(f'「{raw}」的秒数不对：成片长 {short(length)} 秒，一段要前小后大。')
        out.append(dict(at=round(at, 2), to=round(min(to, length) if length else to, 2), say=m.group(3).strip()))
    return out


def review(box, verdict, must, suggest, confirm, by):
    """审片结论记进 proof.json 的 review（窗口照它在成片卡片旁边列必须改、建议、要本人确认的位置）。回 (话, 退出码)。"""
    from . import saved_review
    try:
        with saved_review.exclusive(Path(box)):
            path = Path(box) / 'proof.json'
            raw = saved_review.read(path)
            data = saved_review.obj(raw)
            error = set_review(data, verdict, must, suggest, confirm, by)
            if error:
                return error, 1

            def verify():
                saved_review.require(saved_review.read(path) == raw)
            saved_review.write(Path(box), data, verify)
    except (OSError, ValueError) as error:
        return str(error) if isinstance(error, ValueError) else '读取或保存审片记录失败。', 1
    return (f'记下了 {data.get("film")} 的审片结论：{headline(data)}。用户在「剪辑」里成片卡片旁边会看到这一行，带秒数的每处能点开听前后几秒。'
            '回话里说给用户的话照这一行说，不写「必须改 0 条」这种内部说法。'), 0


def set_review(data, verdict, must, suggest, confirm, by):
    """命令行和剪辑页用同一套时间格式与结论校验。"""
    if verdict not in VERDICTS:
        return f'--verdict 只能写 pass（通过）、fix（要改）、unsure（拿不准）。\n{REVIEW_USAGE}'
    try:
        got = {k: review_items(v, data.get('length') or 0) for k, v in (('must', must), ('suggest', suggest), ('confirm', confirm))}
    except ValueError as error:
        return f'{error}\n{REVIEW_USAGE}'
    if verdict == 'pass' and got['must']:
        return '写了必须改的，结论就不是 pass：改成 --verdict fix，或者把那几条放进 --suggest。'
    if 'review' in data:
        history = data.setdefault('reviewHistory', [])
        if not isinstance(history, list):
            return '历史记录不完整，未更新结论。'
        history.append(data['review'])
    data['review'] = dict(verdict=verdict, by=by, at_time=time.time(), **got)
    return None


def headline(data):
    """成片卡片旁那一行和回话用的同一句：审片通过，没有必须改的，有 3 条建议，2 处请你自己听。"""
    rv = data.get('review') if isinstance(data.get('review'), dict) else {}
    must = len(rv.get('must') or [])
    hint = len(rv.get('suggest') or []) + sum(isinstance(f, dict) for f in data.get('findings') or [])   # 软件量到的都只是提醒，以前的记录标着 must 的也一样
    ask = len(rv.get('confirm') or [])
    head = VERDICTS.get(rv.get('verdict'), '还没审片') if rv else '还没审片'
    parts = [head, f'有 {must} 处必须改' if must else '没有必须改的']
    parts += [f'有 {hint} 条建议'] * bool(hint) + [f'{ask} 处请你自己听或看'] * bool(ask)
    return '，'.join(parts)


def gone(box, data):
    """后台那个进程是不是已经不在了。进程号给了后来的程序（起得比记它的文件还晚）也算不在；没记下进程号的，过一分钟就算没起来。"""
    from . import main
    note = Path(box) / 'proof.pid'
    try:
        pid, noted = int(note.read_text(encoding='ascii')), note.stat().st_mtime * 1000
    except (OSError, ValueError):
        began = num(data.get('started'))
        return began is not None and time.time() - began > NO_PID
    born = main.started(pid)
    return not main.alive(pid) or born is not None and born > noted + main.SLACK


def settled(box, data):
    """记录还写着在听、后台进程却已经不在了：照没查完算，不能一直说还在看。只改读到的这一份，不写回文件。"""
    if data.get('state') != 'listening' or not gone(box, data):
        return data
    from .delivery_facts import box_data
    try:
        data = box_data(box, 'proof.json')   # 也可能是它刚好写完才退的：再读一次
    except (OSError, ValueError, RecursionError):
        pass
    if data.get('state') != 'listening':
        return data
    notes = data.get('notes')
    return dict(data, state='done', unchecked=list(SLOW), broke=list(SLOW), notes=[*(notes if isinstance(notes, list) else []), missed(SLOW, '后台没查完就停了。')])


def show(box, wait_s=0):
    """cut proof 编号：读 proof.json 说给成员听；后台还没做完就等一会儿。"""
    from .delivery_facts import box_data
    end = time.time() + wait_s
    invalid = '这次交片自查的记录不完整，无法判断成片是否有问题。请核对编号或重新导出整片。'
    while True:
        try:
            data = settled(box, box_data(box, 'proof.json'))
        except FileNotFoundError:
            return '这次出片没有交片自查的记录（试看片、只导一段、只出声音的都不查）。', 1
        except (OSError, ValueError, RecursionError):
            return invalid, 1
        length = data.get('length')
        found, notes = data.get('findings'), data.get('notes', [])
        if (not isinstance(data.get('film'), str) or not data['film'].strip()
                or not isinstance(data.get('state'), str)
                or type(length) not in (int, float) or not 0 <= length <= 1e6
                or not isinstance(found, list) or not isinstance(notes, list)
                or not all(isinstance(n, str) for n in notes)
                or not all(isinstance(x, dict) and isinstance(x.get('say'), str) and x['say'].strip() for x in found)):
            return invalid, 1
        if data.get('state') == 'done' or time.time() >= end:
            break
        time.sleep(1)
    head = f'交片自查 {data.get("film")}（长 {short(data.get("length") or 0)} 秒）：'
    if data.get('state') != 'done':
        head += '后台还在听、看成片，下面只是照时间线量的；过一会儿再运行一次。'
    lines = [head] + [f'- {x["say"]}' for x in found] + notes
    if notes and data.get('state') == 'done':   # 有没核成的：不说整片没毛病
        lines.append('没查的部分，请自己听一下、看一眼。')
    elif not found:
        lines.append('没量出毛病。' if data.get('state') == 'done' else '照时间线量的没有毛病。')
    return '\n'.join(lines), 0


if __name__ == '__main__':
    try:
        finish_slow(sys.argv[1])
    except Exception as error:   # 后台的：出错也要把 state 写成 done，交活时不白等
        try:
            p = Path(sys.argv[1]) / 'proof.json'
            d = json.loads(p.read_text(encoding='utf-8'))
            save(sys.argv[1], dict(d, state='done', notes=[*(d.get('notes') or []), missed(SLOW, f'后台中途出错了（{type(error).__name__}）。')]))
        except Exception:
            pass
