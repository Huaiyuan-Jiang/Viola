"""material：把录音、视频、Word、PPT、Excel、PDF、网页、压缩包、长文字转成分好段、标好位置、一段一次读得完的文字。"""
import base64
import codecs
import contextlib
import hashlib
import ipaddress
import itertools
import json
import math
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import build_map, collate, consent, convert, cover, edges, hear, keep, lint, sheet, spread, timing
from .bridge_common import pin_dir
from .words import CHECK, HANDS_OFF, OWN_FIX, SCRUBBED, guard, theirs

VERSION = 3   # 2：录音文稿的时间从整秒改成毫秒，旧的整秒结果不再沿用；3：录音、视频分 timed 和 text 两条轨道，旧结果没写轨道，不再沿用
SEGMENT = 6000      # 一段的字数上限：dsh 一次读 50KB，中文 6000 字一次读得完
LINE = 200          # 一行的字数上限：dsh 每行超过 2000 字会截掉，翻页也拿不回来
WAIT = 90           # 转写最多当场等这么久，再久就给编号
NAT64 = ipaddress.ip_network('64:ff9b::/96')
FAKE_IP = ipaddress.ip_network('198.18.0.0/15')   # 开着代理时，公网域名会被解析成这一段的假地址，真正的目的地由代理去解析
LOCAL_SUFFIX = ('.localhost', '.local', '.internal', '.lan', '.home.arpa', '.intranet', '.corp', '.home', '.localdomain')
URL_TIME, URL_FRESH = 60, 600   # 取一个网址最多花多少秒；取过的网页多久内直接用上次的
LIST_ALL = 60       # 段数不超过这么多时把每段都列出来，再多只列头尾，其余照编号读
NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
ACTIVE = {}   # 本进程起的转写进程：领到结果时收掉，免得留下僵尸
JOB_ID = re.compile(r'[\w一-鿿.-]{1,80}-[0-9a-f]{10}')
AV = ('audio', 'video')
USAGE = ('中英文口播都先用 material 转写。用法：material 文件或网页链接（文件写相对工作目录的路径；项目外的文件要先用 sources add 接进项目）。\n'
         '  material job 编号 [--wait 秒]   领转写结果；录音加 --no-wait 就不当场等、回编号和大约多久，later @material job 编号 让它好了自己送来\n'
         '  material edges 文件 --range 起秒..止秒 [--center]   只看两个切点附近的波形，找不侵入原句的低谷；有中置声道才加 --center\n'
         '  material sources               看这台电脑上能用哪些转写来源\n'
         '  material fix 录音 错=对 [错=对 …] [--all]   修改转写及未编辑的字幕。多处命中先看原句，确认全改才加 --all\n'
         '  material sheet 录音 [--script 逐字稿]   出口播表，有稿时按稿拆重录、选遍并列出差异\n'
         '  material compare 口播表.tsv 交付字幕.srt   对照逐字稿查成稿漏句、多句和异读\n'
         '  material build 口播表.tsv --ep 集名 [--put 空声音轨号] [--chars 每条字数]   首次加 --put 放口播，改后重算字幕、画面和来源映射.json\n'
         '  material time 文案.txt或.md [--section 标题] [--rate 3.6] [--range 75,85]   每句按每秒几字算多长、起止和合计，不用自己写脚本数字数\n'
         '  material set 口播表.tsv 列 句=值 …   一条命令批量改口播表的几格（留 14,16,21-23=删、画面 1-3=00_001_01、字幕 7="新字幕"），不用自己写脚本改表\n'
         '  material keep 口播表.tsv --keep "4.8-60.4,66.3-72.4"（或 --drop）   想好了留哪几秒时用：照原录音秒段定留删，边界吸到词缝，半句自动拆行\n'
         '  material spread 口播表.tsv 分格文件夹   漫画分格照读的顺序、按口播长短先铺进「画面」格，回话列出每格落在哪几句，你只改配得不对的几句\n'
         '  录音和视频加 --mode timed（默认，每句带毫秒时间，能按它定刀口）或 --mode text（只出文字，没有逐句时间，不能定刀口）。\n'
         '  加 --again 不用上次转好的结果、从头再转：只在用户要求时用。\n'
         '  加 --same 接着用老版的转写：老版只检查了长录音的开头和结尾，用户说录音没换过才用，直接用旧稿，不花钱。\n'
         '  加 --encoding 编码名 按用户说的编码读纯文字和网页（例如 big5、shift_jis、cp1251）。')


def run(args, ctx):
    try:
        return guard(*_run(args, ctx))
    except Exception as error:   # 最后一道：插件自己出了没想到的错，也要变成一句人话，不能让整次调用崩掉
        return guard(f'material 插件出错了（{theirs(f"{type(error).__name__}: {error}")}），这份材料没有转成。', 1)


def split_mode(args):
    """从参数里取出 --mode：(轨道, 剩下的参数)。写法 --mode text 或 --mode=text；写错抛 ValueError，文字是给 AI 和用户看的。
    写了 --mode 就以它为准，环境变量 CREATOR_TRANSCRIBE_MODE 只在没写时起作用。"""
    rest, mode, i = [], None, 0
    while i < len(args):
        a = args[i]
        if a == '--mode':
            if i + 1 >= len(args):
                raise ValueError('--mode 后面要写 timed 或 text：timed 每句带毫秒时间，text 只出文字。')
            mode, i = args[i + 1], i + 2
            hear.check_mode(mode)
            continue
        if a.startswith('--mode='):
            mode = hear.check_mode(a[len('--mode='):])
        else:
            rest.append(a)
        i += 1
    return mode or hear.default_mode(), rest   # 没写 --mode：照调用方环境里的 CREATOR_TRANSCRIBE_MODE，没有就是 timed


def _run(args, ctx):
    work = Path(ctx['work']).resolve()
    root = work / ctx.get('data', Path(ctx.get('scratch', 'scratch')) / 'material')
    if not args or args[0] in ('-h', '--help', 'help') or any(x in ('-h', '--help') for x in args[1:]):   # material job --help 也是在问写法
        return USAGE, 0 if args else 1
    if len(args) in (2, 3) and args[0] == '--card-check':
        from . import handover
        return handover.card_check(work, work / ctx.get('scratch', '.creator/scratch'), args[1], ctx, args[2] if len(args) == 3 else '')
    if args[0] == 'edges':
        if len(args) == 4 and args[2] == '--batch':
            try:
                src = own_file(work, args[1], root)
                points = own_file(work, args[3], root)
                if not src.is_file() or not points.is_file():
                    return '缺少素材或切口清单。', 1
                return edges.batch(src, points, ctx.get('stopping') or (lambda: False)), 0
            except (ValueError, TypeError, KeyError, OSError, convert.Refuse):
                return '请核对素材和切口表。', 1
        if len(args) not in (4, 5) or args[2] != '--range' or (len(args) == 5 and args[4] != '--center'):
            return '写法是 material edges 文件 --range 12.3..17.8 [--center]。', 1
        try:
            src = own_file(work, args[1], root)
            if not src.is_file():
                return '找不到要查的音视频文件。', 1
            start, end = map(float, args[3].split('..'))
            return edges.describe(src, start, end, len(args) == 5), 0
        except (ValueError, convert.Refuse) as error:
            return str(error), 1
        except (OSError, subprocess.TimeoutExpired):
            return '读取波形失败或超时。请检查本地音轨。', 1
    if args[0] == 'sources':
        found, missing = hear.available_tracks()
        lines = [f'能用：{n}。{d}' for n, d in found] or ['没有能用的转写来源，录音和视频里的声音转不成文字。']
        return '\n'.join(lines + [f'缺：{m}' for m in missing] + ([HANDS_OFF] if missing else [])), 0
    if args[0] == 'time':
        try:
            text, code = time_cmd(work, root, args[1:])
        except (timing.Bad, convert.Refuse) as error:
            text, code = str(error.args[0]), 1
        return (text + '\n' + OWN_FIX if code else text), code
    if args[0] in ('sheet', 'build', 'set', 'spread', 'compare', 'keep'):
        try:
            text, code = {'compare': compare_cmd, 'sheet': sheet_cmd, 'build': lambda w, r, a: build_cmd(w, r, a, ctx.get('put_voice')), 'set': set_cmd, 'spread': spread_cmd, 'keep': keep_cmd}[args[0]](work, root, args[1:])
        except Ask as error:
            return str(error.args[0]), 1
        except (sheet.Bad, convert.Refuse, spread.Bad, keep.Bad) as error:
            text, code = str(error.args[0]), 1
        return (text + '\n' + OWN_FIX if code else text), code
    if args[0] == 'fix':
        try:
            text, code = fix(work, root, args[1:])
        except Ask as error:
            return str(error.args[0]), 1
        except (convert.Refuse, sheet.Bad) as error:
            text, code = str(error.args[0]), 1
        return (text + '\n' + OWN_FIX if code else text), code
    if args[0] == 'job':
        if len(args) < 2 or not JOB_ID.fullmatch(args[1]):
            return '任务编号不对，复制开始转写时给的那个编号。', 1
        try:
            wait = float(args[args.index('--wait') + 1]) if '--wait' in args else 0
        except (ValueError, IndexError):
            wait = math.nan
        if not math.isfinite(wait):
            return '--wait 后面要写秒数，例如 --wait 60（最多 100）。', 1
        try:   # 交给 later 的一直等到出结果；当场最多等 100 秒
            return fetch(convert._fenced(work, root / args[1], root), LONG if ctx.get('later') else min(max(wait, 0), 100), ctx=ctx)
        except convert.Refuse as error:
            return str(error.args[0]), 1
    try:
        mode, args = split_mode(args)
    except ValueError as error:
        return str(error), 1
    if not args:
        return USAGE, 1
    if args[-1] == '--encoding':
        return '--encoding 后面要写编码名，例如 --encoding big5。', 1
    chosen = args[args.index('--encoding') + 1] if '--encoding' in args else None
    if chosen:
        try:
            info = codecs.lookup(chosen)
        except LookupError:
            return f'没有叫 {chosen} 的编码。常见的写法：utf-8、gbk、big5、shift_jis、euc-kr、cp1251、cp1252。', 1
        if not getattr(info, '_is_text_encoding', True):   # base64、rot13 这类 codecs 认得，但不是文字编码
            return f'{chosen} 不是文字编码。常见的写法：utf-8、gbk、big5、shift_jis、euc-kr、cp1251、cp1252。', 1
    again, same = '--again' in args, '--same' in args
    if again and same:
        return '--same 是接着用旧转写，--again 是不用旧转写，只能写一个。', 1
    if '--no-wait' in args:   # 录音、视频发起转写就回编号，不当场等
        ctx = dict(ctx, wait=0)
    target = next((a for a in args if a not in ('--again', '--same', '--encoding', '--no-wait', chosen)), '')
    try:
        convert._fenced(work, root)
        if re.match(r'https?://', target, re.I):
            return from_url(target, root, ctx, again, chosen)
        return from_file(work, target, root, ctx, again, chosen, mode, same)
    except (convert.Refuse, hear.Deaf) as error:
        return str(error.args[0]), 1


# ---- 文件和链接

def fingerprint(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 ** 2), b''):
            h.update(block)
    return h.hexdigest()


def _recording(work, root, src, sha, mode):
    key, shown = hear.cache_key(sha, mode), src.relative_to(work).as_posix()
    mine = [t for t in _traces(root, sha, mode) if t['info'].get('source') == shown and matches(t['info'], sha)]
    if mine:   # 按清单认：挪过位置认回来的、用户说过没换过的老录音，文件夹名和现在的位置对不上也算
        return max(mine, key=lambda t: t['text'])['out']
    legacy = convert._fenced(work, folder_for(root, src.name, key), root)
    # 旧项目中同一来源、完整指纹一致的结果仍可用。
    old = _load(legacy / 'manifest.json') or {}
    if not isinstance(old, dict):
        old = {}
    if (not old and src.parent == work) or (old.get('source') == shown and old.get('fingerprint', sha) == sha):
        return legacy
    return folder_for(root, src.name, hashlib.sha256((key + '/' + shown).encode()).hexdigest())


class Ask(sheet.Bad):
    """要用户答一句才能接着做的，回话后面不接「不用问用户」。"""


def matches(info, sha):
    """这份转写是不是 sha 这份内容的。confirmed_sha256 是用户说过没换过以后记下的整份指纹。"""
    return isinstance(info, dict) and bool(sha) and sha in (info.get('fingerprint'), info.get('confirmed_sha256'))


def _old_trace(root, src, mode):
    """老版给大文件转写时只量头尾，这样认得出的那一份（见 _traces），有稿子的优先。没有回 None。"""
    size = src.stat().st_size
    if size <= 64 * 1024**2:
        return None
    h = hashlib.sha256(str(size).encode())
    with src.open('rb') as f:
        h.update(f.read(4 * 1024**2))
        f.seek(-4 * 1024**2, 2)
        h.update(f.read())
    return max(_traces(root, h.hexdigest(), mode), key=lambda t: t['text'], default=None)


def _old_recording(work, root, src, mode):
    # 不能凭头尾认定中间没换过。保留旧目录，说清在哪，问用户一句就能接着用。
    old = _old_trace(root, src, mode)
    if not old:
        return ''
    if not old['text']:
        return (f'旧版已经把这份录音送去转写过，没有拿到稿子，外面可能已经扣费，记录在 {_rel(old["out"], work)}。旧版只检查了录音的开头和结尾，'
                f'不能确定中间有没有变。{NOT_AGAIN}')
    target = old['out'] / '口播表.tsv'
    return (f'旧版转写在 {_rel(target if target.is_file() else old["out"], work)}。旧版只检查了录音的开头和结尾，不能确定中间有没有变。'
            f'请问用户：转写以后，这份录音换过没有？没换过，就运行 material {_given(src.relative_to(work).as_posix(), mode)} --same，接着用旧转写，不花钱。'
            f'换过了，就在转写命令后加 --again，要不要从头转由用户定。')


def _keep_old(work, root, src, sha, mode):
    """用户说录音没换过（--same）：在旧转写的清单上记下整份指纹，以后改字、开口播表、交片核对都直接认它。这里绝不起转写。"""
    said = ''
    if not any(t['text'] for t in _traces(root, sha, mode)):
        old = _old_trace(root, src, mode)
        if not old or not old['text']:
            return f'没有找到 {src.relative_to(work).as_posix()} 的旧转写，--same 用不上。要转写就去掉 --same 再运行。', 1
        path = convert._fenced(work, old['out'] / 'manifest.json', root)
        _put(path, json.dumps(dict(_load(path) or {}, fingerprint=old['sha'], confirmed_sha256=sha, mode=mode), ensure_ascii=False, indent=1))
        said = '记下了，这份录音没换过，旧转写接着用。\n'
    try:
        got = _reuse(work, root, src, sha, mode)
    except convert.Refuse as error:
        return said + str(error.args[0]), 1
    return said + got[0], got[1]


# ---- 送录音只有一道门：同一份录音（按内容和轨道认，不看名字和位置）送出去过，或者稿子还在，谁来都不再送，除非用户这一次说了 --again

SENT = '送过的录音'   # 结果文件夹里的一格：每份录音一个文件，交给外面的转写命令以前先占上，占得上才送
NOT_AGAIN = '所以软件不会从头转。要不要从头转由用户定：用户同意后，在同一条 material 命令后面加 --again。'
OUTPUTS = ('.json', '.srt', '.vtt', '.txt')


def _given(shown, mode):
    """照抄的命令里 material 后面那一截。这条轨道不是平常用的那一条时写上 --mode，不然照做会去转另一条轨道。
    material 这个词写在各句话里：软件照源码认哪句是命令，整条都从这里拼就认不出，名字里带 $ 的照抄会出错。"""
    try:
        usual = hear.default_mode()
    except ValueError:
        usual = ''
    return (f'"{shown}"' if ' ' in shown else shown) + ('' if mode == usual else f' --mode {mode}')


def _whole_segments(out, info):
    """清单里的分段一份不少（一个字都没听出来的，零份也算）。"""
    rows = info.get('segments')
    return info.get('status') in ('ok', 'empty') and isinstance(rows, list) and all(_own_segment(out, row) for row in rows)


def _traces(root, sha, mode):
    """这份录音在哪些文件夹里留下过东西：[dict(out, sha, info 清单, asked 当时的请求, held 有没有还没换上的新稿, text 有没有稿子, running 正在转, sent 送出去过)]。"""
    found = []
    for out in sorted(root.iterdir()) if root.is_dir() and not convert.linked(root) else ():
        job = out / '_job'
        if out.name == SENT or not out.is_dir() or convert.linked(out) or convert.linked(job):
            continue
        info, asked = (got if isinstance(got, dict) else {} for got in (_load(out / 'manifest.json'), _load(job / 'request.json')))
        mine = matches(info, sha) and (info.get('mode') or hear.DEFAULT_MODE) == mode
        if not mine and not (asked.get('sha') == sha and (asked.get('mode') or hear.DEFAULT_MODE) == mode):
            continue
        held, state = _held(root, out), _state(job)
        spoken = any((job / ('transcript' + ext)).is_file() and not convert.linked(job / ('transcript' + ext)) for ext in OUTPUTS)
        found.append(dict(out=out, sha=sha, info=info, asked=asked, held=bool(held and held['request']['sha'] == sha),
                          text=spoken or mine and _whole_segments(out, info), spoken=spoken,
                          running=bool(state and _alive(state) and not (job / 'response.json').is_file()),
                          sent=(job / 'uncertain.json').is_file()
                          or mine and info.get('status') in ('ok', 'empty') and not str(info.get('made_by', '')).startswith(hear.LOCAL_USED)))
    return found


def _ticket(root, sha, mode):
    return convert._fenced(root, root / SENT / (hashlib.sha256(f'{sha}:{mode}'.encode()).hexdigest() + '.json'), root)


def _blocked(root, out, request):
    """能不能把这份录音送出去：能就回空，不能就回原因。发起、重起、真正交出去以前都问这里。
    request 里的 again 是用户这一次说的 --again，只管一次：照它送出去过，再来问就不算了。"""
    job, sha, mode = out / '_job', request.get('sha'), request.get('mode') or hear.DEFAULT_MODE
    if (job / 'uncertain.json').is_file():
        return UNSURE
    if not sha:
        return ''
    ticket = _load(_ticket(root, sha, mode))
    if request.get('again'):
        return UNSURE if isinstance(ticket, dict) and ticket.get('id') and ticket['id'] == request.get('id') else ''
    found = _traces(root, sha, mode)
    for t in found:
        if t['held'] or t['text']:
            return f'这份录音以前转过，稿子在 {t["out"].name}，没有另外送出去。运行 material {_given(str(request.get("shown") or t["info"].get("source") or "录音"), mode)} 就能接着用，不花钱。'
    for t in found:
        if t['running'] and t['out'] != out:
            return f'同一份录音正在转写（编号 {t["out"].name}），没有另外送出去。'
    if any(t['sent'] and (t['out'] / '_job/uncertain.json').is_file() for t in found):
        return UNSURE
    if ticket or any(t['sent'] for t in found):
        return ('这份录音以前已经送去转写过，现在找不到当时的稿子；从头转可能再花一次钱，所以软件不会自动从头转。'
                '要不要从头转请先问用户，用户同意后，在同一条 material 命令后面加 --again。')
    return ''


def _take_ticket(root, out, request):
    """真正交出去以前占上这份录音的那一格，占不上就不送。交回原来那一格写着什么，没送成时照它还回去。"""
    if why := _blocked(root, out, request):
        raise hear.Deaf(why, pre_call=True)
    place = _ticket(root, request.get('sha', ''), request.get('mode') or hear.DEFAULT_MODE)
    place.parent.mkdir(exist_ok=True)
    said = json.dumps(dict(id=request.get('id'), out=out.name, sha=request.get('sha', ''), mode=request.get('mode') or hear.DEFAULT_MODE, at=time.time()), ensure_ascii=False)
    try:
        _put(place, said, create=True)
        return None
    except FileExistsError:
        before = _load(place)
        if not request.get('again'):   # 查的时候还没有，占的时候有了：同一份录音刚被另一处送出去
            raise hear.Deaf('同一份录音刚从另一处送去转写，没有另外送出去。等那一份转好，运行同一条命令就能接着用。', pre_call=True) from None
    _put(place, said)
    return before or {}


def _give_back(root, request, before):
    """一个字节都没送出去：那一格恢复原样。"""
    place = _ticket(root, request.get('sha', ''), request.get('mode') or hear.DEFAULT_MODE)
    if before is None:
        place.unlink(missing_ok=True)
    else:
        _save(place, before)


def _compose(work, out, shown, sha, mode, info):
    """照还在的逐词稿把分段、附表和清单重新写出来，不送录音。调用的人拿着这个文件夹的锁。"""
    base = out / '_job' / 'transcript'
    lines, notes, coarse = hear.parse_output_full(base)
    has_ms, grain = hear.judge(lines, coarse, mode)
    if 'has_ms_timestamps' in info:
        has_ms, grain = info['has_ms_timestamps'], info.get('timestamp_granularity', grain)
    track = dict(mode=mode, has_ms=has_ms, granularity=grain, via=info.get('command_source', ''), own=info.get('command_is_own'),
                 extras=hear.word_extras(base, lines) if mode == 'timed' and has_ms else {})
    write(out, shown, info.get('kind') or '录音', hear.as_pieces(lines, has_ms, grain == 'segment'), info.get('not_covered') if info.get('status') in ('ok', 'empty') else notes,
          {}, work, source=info.get('made_by') or '以前的转写', sha=info['fingerprint'] if matches(info, sha) else sha, track=track)
    kept = {k: info[k] for k in ('confirmed_sha256', 'fixes') if k in info}
    if kept:
        _put(out / 'manifest.json', json.dumps(dict(_load(out / 'manifest.json'), **kept), ensure_ascii=False, indent=1))


def _rename_source(out, info, shown):
    """录音挪了位置：清单和口播单子草稿改成现在的位置，别的都不动。用户改过的草稿也只换素材那一格。"""
    was, draft = str(info.get('source') or ''), out / _draft_of(info)
    info = dict(info, source=shown)
    if was and draft.is_file() and not convert.linked(draft):
        before = fingerprint(draft)
        _put(draft, ''.join('\t'.join(shown if cell == was else cell for cell in line.split('\t')) for line in draft.read_bytes().decode('utf-8').splitlines(keepends=True)))
        if info.get('draft_digest') == before:
            info['draft_digest'] = fingerprint(draft)
        held = _load(out / '_job' / HELD)
        if isinstance(held, dict) and isinstance(held.get('old'), dict) and held['old'].get(draft.name) == before:
            _save(out / '_job' / HELD, dict(held, old=dict(held['old'], **{draft.name: fingerprint(draft)})))
    _put(out / 'manifest.json', json.dumps(info, ensure_ascii=False, indent=1))


def _kept_folder(work, root, src, sha, mode):
    """稿子还在的，交回能接着用的文件夹，不送录音；没有稿子回 None。
    自己的文件夹少了分段，照逐词稿重写；录音挪了位置，原来的文件夹认过来；内容一样的两份录音都在，照搬一份。"""
    shown, out = src.relative_to(work).as_posix(), convert._fenced(work, _recording(work, root, src, sha, mode), root)
    texts = [t for t in _traces(root, sha, mode) if t['text']]
    t = next((t for t in texts if t['out'] == out), texts[0] if texts else None)
    if not t:
        return None
    folder, was = _whole(work, t['out']), t['info'].get('source') or t['asked'].get('shown')
    (folder / '_job').mkdir(exist_ok=True)
    if was and was != shown and _still_there(work, was, sha) and t['spoken']:
        job = out / '_job'
        job.mkdir(parents=True, exist_ok=True)
        with _admit(job):
            for ext in ('.notes.json', '.orig.json', *reversed(OUTPUTS)):
                given = folder / '_job' / ('transcript' + ext)
                if given.is_file() and not convert.linked(given):
                    shutil.copyfile(given, job / f'transcript{ext}.part')
                    (job / f'transcript{ext}.part').replace(convert._fenced(work, job / ('transcript' + ext), job))
            _compose(work, out, shown, sha, mode, {k: v for k, v in t['info'].items() if k not in ('fingerprint', 'confirmed_sha256')})
        return out
    with _admit(folder / '_job'):
        info = _load(folder / 'manifest.json')
        info = info if isinstance(info, dict) else {}
        if t['spoken'] and not (_whole_segments(folder, info) and info.get('version') == VERSION):
            _compose(work, folder, shown, sha, mode, info or dict(kind=t['asked'].get('kind')))
        elif info.get('source') != shown and not t['running'] and not (was and _still_there(work, was, sha)):
            _rename_source(folder, info, shown)
    return folder


def _still_there(work, shown, sha):
    """原来那个位置上现在还是不是这份录音。读不了就当还在。"""
    try:
        path = convert._fenced(work, work / shown)
        return path.is_file() and fingerprint(path) == sha
    except convert.Refuse:
        return False
    except OSError:
        return True


def _reuse(work, root, src, sha, mode):
    """稿子还在：(回话, 代码)。没有回 None。"""
    folder = _kept_folder(work, root, src, sha, mode)
    return tell(folder, _load(folder / 'manifest.json'), work) if folder else None


def folder_for(root, name, sha):
    stem = re.sub(r'[^\w一-鿿.-]+', '_', name)[:60].strip('._') or 'material'
    return root / f'{stem}-{sha[:10]}'


OUTSIDE = ('{0} 不在工作目录里，material 只转项目里的文件。项目外的文件请先用 sources add 接进项目（或请用户把它放进项目），'
           '再写它在项目里的路径。')
LINKED_IN = '{0} 的路径上有链接或目录联接，material 不跟过去读。请用户把真文件放进项目，或者用 sources add 接进来。'
INTERNAL = '{0} 是软件自己的内部文件（.creator 里面），material 不转。只有 .creator/scratch 下面的中间文件可以转。'


def jumps(path):
    """这一层本身（不跟过去）是符号链接或 Windows 目录联接（「挂载点」重解析标记，Python 3.11 也认得）。不看 0x400 那一位：
    OneDrive 按需下载的占位文件和文件夹也有它，放在 OneDrive 里的项目会被整个误拦。"""
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(st.st_mode) or getattr(st, 'st_reparse_tag', 0) == 0xA0000003   # IO_REPARSE_TAG_MOUNT_POINT


def own_file(work, target, root):
    """成员给的文件只认工作目录里的真实文件：路径（含 ..、绝对路径）落到工作目录外、路上任何一层是符号链接或目录联接、
    真实位置跑出工作目录、落进 .creator（scratch 和 material 自己的结果文件夹除外）都不转。交回解析后的路径；不行抛 Refuse。"""
    given = Path(target)
    if '\x00' in target or sys.platform != 'darwin' and any(':' in part for part in given.parts[1 if given.drive else 0:]):   # 盘符以外的冒号是 NTFS 的流名；苹果上文件名里可以有冒号
        raise convert.Refuse(OUTSIDE.format(target))
    joined = Path(os.path.normpath(work / given))
    if not joined.is_relative_to(work):
        raise convert.Refuse(OUTSIDE.format(target))
    here = work
    for part in joined.relative_to(work).parts:
        here = here / part
        if not os.path.lexists(here):
            break
        if jumps(here):
            raise convert.Refuse(LINKED_IN.format(target))
    src = joined.resolve()
    if not src.is_relative_to(work):
        raise convert.Refuse(LINKED_IN.format(target))
    rel = src.relative_to(work)
    if rel.parts and rel.parts[0].lower() == '.creator' and not any(
            src.is_relative_to(Path(mine).resolve()) for mine in (work / '.creator' / 'scratch', root)):
        raise convert.Refuse(INTERNAL.format(target))
    return src


def from_file(work, target, root, ctx, again, chosen=None, mode=hear.DEFAULT_MODE, same=False):
    if not target:
        return USAGE, 1
    src = own_file(work, target, root)
    if not src.is_file():
        return f'找不到 {target}。路径相对工作目录写；文件夹要一个个文件给。', 1
    try:
        if src.stat().st_size == 0:
            return f'{target} 是空文件，里面什么都没有。', 1
        sha = fingerprint(src)
    except OSError as error:   # 没权限、被别的软件锁着
        why = '没有权限读' if isinstance(error, PermissionError) else theirs(type(error).__name__)
        return f'{target} 打不开（{why}），没有转。请用户看一下这个文件的权限，或者是不是被别的软件占着。', 1
    what = convert.kind(src, convert.head_of(src))
    if chosen and what not in ('text', 'html'):   # 先拦：录音、视频不能拿 --encoding 当 --again 用
        return '--encoding 只对纯文字和网页有用，这份是别的格式，不用指定编码。', 1
    track = mode if what in AV else None   # 只有录音和视频分轨；别的材料不管 --mode
    if same and track:
        return _keep_old(work, root, src, sha, mode)
    out = convert._fenced(work, _recording(work, root, src, sha, mode) if track else folder_for(root, src.name, sha), root)   # 两条轨道的结果各占一个文件夹
    if track:
        for place in [out] + [t['out'] for t in _traces(root, sha, mode) if t['held'] and t['out'] != out]:   # 写了 --again 也先换上：那一次的钱已经花过
            if (done := _take_held(work, place, src.relative_to(work).as_posix() if place == out else None, sha, src if again else None)):
                return done if place == out or done[1] else (NEW_IN + _reuse(work, root, src, sha, mode)[0], 0)
    old = cached(out, again or bool(chosen), work, mode=track, expected=(src.relative_to(work).as_posix(), sha) if track else None)   # 指定了编码就不用上次按别的编码读的结果
    if old:
        return ((REUSED + old[0], old[1]) if track else old)
    shown = src.relative_to(work).as_posix()
    if what == 'image':
        return (f'{shown} 是图片，不用转：用读图工具直接打开它。如果你读不了图，请能看图的同伴看。图里的字也要看了图才算看过。'), 0
    if what in ('audio', 'video'):
        if not again and (got := _reuse(work, root, src, sha, mode)):
            return REUSED + got[0], got[1]
        busy = next((t['out'] for t in _traces(root, sha, mode) if t['running'] and t['out'] != out), None)
        if busy:   # 内容一样的另一份正在转：等它，不另送
            return fetch(busy, waited(ctx), how='attach', ctx=ctx)
        if not again and (legacy := _old_recording(work, root, src, mode)):
            why = _blocked(root, out, dict(sha=sha, mode=mode))
            return legacy + (f'\n{why}' if why else ''), 1
        return start(src, out, shown, what, ctx, work, sha, mode, again)
    if what in ('zip', 'tar'):
        return from_archive(src, out, shown, what, ctx, work, sha)
    pieces, gaps = convert.text_file(src, chosen) if what in ('text', 'html') else convert.DOCS[what](src)
    return write(out, shown, dict(docx='Word 文档', pptx='幻灯片', xlsx='表格', odf='文档', pdf='PDF', text='文字', html='网页')[what], pieces, gaps, ctx, work, sha=sha)


def from_archive(src, out, shown, what, ctx, work, sha):
    """压缩包：安全解开，里面的文档逐个转；录音、视频、图片给出解出后的位置，要单独看。"""
    dest = convert._fenced(work, out / '解出的文件', out)
    if dest.exists():
        if any(convert.linked(p) for p in dest.rglob('*')):
            raise convert.Refuse(convert.LINKED)
        dest = out / ('解出的文件_' + secrets.token_hex(6))
    try:
        dest.mkdir(parents=True)
    except FileExistsError:
        dest = out / ('解出的文件_' + secrets.token_hex(6))
        dest.mkdir()
    files, skipped = convert.unpack(src, dest, what)
    pieces, gaps = [], [f'没解：{s}' for s in skipped]
    for f in files:
        inner = f.relative_to(dest).as_posix()
        try:
            kind = convert.kind(f, convert.head_of(f))
            if kind in convert.DOCS:
                got, more = convert.DOCS[kind](f)
                pieces += [(f'{inner} {w}', t) for w, t in got]
                gaps += [f'{inner}：{g}' for g in more]
            else:
                where = dest / inner
                where = where.relative_to(work).as_posix() if where.is_relative_to(work) else where.as_posix()
                gaps.append(f'{inner} 是{dict(audio="录音", video="视频", image="图片").get(kind, "压缩包")}，要单独看：'
                            f'material {chr(34) + where + chr(34) if " " in where else where}')
        except (convert.Refuse, hear.Deaf) as error:
            gaps.append(f'{inner}：{error.args[0]}')
    return write(out, shown, '压缩包', pieces, gaps, ctx, work, sha=sha)


def _public(host, port):
    """这个主机名解析出来的每个地址都在公网上才算。本机、内网、链路本地、保留地址一律不算。
    例外：写的是域名、解析出来落在 198.18.0.0/15（代理的假地址）时放行，代理会去连真正的目的地。
    网址里直接写这一段的数字地址不放行；localhost、没有点的内网名、.local 这类名字也不放行（代理可能把它们也变成假地址）。"""
    name = host.strip('[]').rstrip('.').lower()
    try:
        literal = ipaddress.ip_address(name)
    except ValueError:
        literal = None
    if literal is None and ('.' not in name or name == 'localhost' or name.endswith(LOCAL_SUFFIX)):
        return False
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return None   # 找不到这个主机
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split('%')[0])
        ip = ip.ipv4_mapped or ip if ip.version == 6 else ip
        if ip.version == 6 and ip in NAT64:   # 64:ff9b::7f00:1 这种会被转成里面那个 IPv4 去连
            ip = ipaddress.IPv4Address(ip.packed[-4:])
        if literal is None and ip.version == 4 and ip in FAKE_IP:
            continue
        if not ip.is_global or ip.is_multicast:
            return False
    return True


def _check(url, say=str):
    """say：跳转时网址是对方网站给的，过 theirs；用户自己给的网址照原样说。"""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ('http', 'https') or not parts.hostname:
        raise convert.Refuse(f'只取 http 和 https 的网页，这个网址取不了：{say(url)}')
    public = _public(parts.hostname, parts.port or (443 if parts.scheme.lower() == 'https' else 80))
    if public is None:
        raise convert.Refuse(f'找不到这个网址的主机（{say(parts.hostname)}），可能写错了或者这台电脑没联网。')
    if not public:
        raise convert.Refuse(f'这个网址指向本机或内网地址（{say(parts.hostname)}），不去取。'
                             '要看的话请用户把内容另存成文件放进项目。')


class _Hops(urllib.request.HTTPRedirectHandler):
    """跟着跳转之前，每一跳都查一次落在哪，也查总时限有没有到。"""
    end = math.inf

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if time.monotonic() > self.end:
            raise convert.Refuse(f'这个链接 {URL_TIME} 秒内没取完（跳转太多或对方太慢），没有转。请用户把内容另存成文件放进项目。')
        _check(newurl, lambda u: theirs(safe_url(u)))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def safe_url(url):
    """网址可以写下来、交回去的样子：去掉账号密码、问号后面的参数和 # 后面的部分（那里常带访问凭据），只留协议、主机、端口和路径。"""
    parts = urllib.parse.urlsplit(str(url))
    host = parts.hostname or ''
    try:
        port = parts.port
    except ValueError:
        port = None
    host = f'[{host}]' if ':' in host else host
    return urllib.parse.urlunsplit((parts.scheme, host + (f':{port}' if port else ''), parts.path, '', ''))


def from_url(url, root, ctx, again, chosen=None):
    """原网址只用来取网页和算指纹；落进项目的文件夹名、分段、清单、事件和交回去的话，一律用去掉凭据和参数的 safe_url。"""
    parts = urllib.parse.urlsplit(url)
    login = parts.username is not None or parts.password is not None
    if login and parts.scheme.lower() != 'https':   # 明文 http 上的账号密码谁都看得见：不发
        raise convert.Refuse('带账号密码的网页链接只支持 https，不能用明文 http 发送。请改用 https，或请用户把内容另存成文件放进项目。')
    sha = hashlib.sha256(url.encode()).hexdigest()
    shown = safe_url(url)
    work = Path(ctx['work']).resolve()
    out = convert._fenced(work, folder_for(root, re.sub(r'^https?://', '', shown, flags=re.I)[:60], sha), root)
    old = cached(out, again or bool(chosen), work, fresh=URL_FRESH)   # 指定了编码就不用上次按别的编码读的结果
    if old:
        return old
    _check(url, safe_url)
    host = parts.netloc.rpartition('@')[2]
    request = urllib.request.Request(urllib.parse.urlunsplit((parts.scheme, host, parts.path, parts.query, '')) if login else url,
                                     headers={'User-Agent': 'Mozilla/5.0 (material reader)'})
    if login:   # 网址里带的账号密码只用在这一次取网页上，不跟着跳到别的地址
        pair = f'{urllib.parse.unquote(parts.username or "")}:{urllib.parse.unquote(parts.password or "")}'
        request.add_unredirected_header('Authorization', 'Basic ' + base64.b64encode(pair.encode('utf-8')).decode('ascii'))
    end, data, hops = time.monotonic() + URL_TIME, b'', _Hops()
    hops.end = end
    try:
        with urllib.request.build_opener(hops).open(request, timeout=15) as reply:
            kind, declared = reply.headers.get_content_type(), reply.headers.get_content_charset()
            while len(data) <= 20 * 1024 ** 2:
                if time.monotonic() > end:
                    return f'这个链接 {URL_TIME} 秒内没取完（对方太慢），没有转。请用户把内容另存成文件放进项目。', 1
                block = reply.read(256 * 1024)
                if not block:
                    break
                data += block
    except (urllib.error.URLError, OSError, ValueError) as error:
        # 对方或系统给的原话可能带着请求地址、参数、回显的账号密码：只交回状态码或错误的类别，原话一个字都不交
        reason = getattr(error, 'reason', error)
        said = theirs(str(reason))
        if said != SCRUBBED:
            said = theirs(f'HTTP {error.code}' if isinstance(error, urllib.error.HTTPError)
                          else type(reason if isinstance(reason, BaseException) else error).__name__)
        return f'打不开这个链接（{said}）。要登录才能看的页面这里打不开，请用户把内容另存成文件放进项目。', 1
    if len(data) > 20 * 1024 ** 2:
        return '这个链接的内容超过 20MB，太大了。请用户把它存成文件放进项目。', 1
    if not (kind.startswith('text/') or kind in ('application/json', 'application/xhtml+xml', 'application/xml')):
        return f'这个链接是 {theirs(kind)} 类型的文件，不是网页。请用户把文件放进项目，再用 material 文件名 来转。', 1
    pieces, gaps = convert.readable(data, declared, chosen)
    return write(out, shown, '网页', pieces, gaps, ctx, work, sha=sha, note='只取了网页里直接写着的文字，要跑脚本才显示的内容和图片、视频没有取。')


# ---- 分段和交给 AI

def wrap(text):
    """每行不超过 LINE 字，尽量断在标点后面。"""
    out = []
    for line in text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
        start = 0
        while len(line) - start > LINE:
            cut = max(line.rfind(p, start + LINE // 2, start + LINE) for p in '。！？；，、.!?;, ')
            end = cut + 1 if cut >= start else start + LINE
            out.append(line[start:end])
            start = end
        out.append(line[start:])
    return out


def segments(pieces):
    """[(位置描述, 文字)]：每段不超过 SEGMENT 字，太长的一块拆成几段并标「续」。"""
    out, where, buf, size = [], [], [], 0

    def flush():
        nonlocal where, buf, size
        if buf:
            span = where[0] if len(where) == 1 else f'{where[0]} 到 {where[-1]}'
            out.append((span, '\n'.join(buf).strip('\n')))
        where, buf, size = [], [], 0

    for label, text in pieces:
        lines, part, started = wrap(text.strip('\n')), 0, False
        for line in lines:
            if size + len(line) + 1 > SEGMENT and buf:
                flush()
                part += started   # 这一块已经有字落在上一段里，才算「续」
            started = True
            if not where or where[-1] != (label if not part else f'{label}（续）'):
                where.append(label if not part else f'{label}（续）')
            buf.append(line)
            size += len(line) + 1
        buf.append('')
    flush()
    return out


EXTRAS = ('逐词时间.tsv', '下刀点.tsv', '重说.md', '口播单子草稿.tsv')
EXTRAS_SAY = ('剪口播用的原料在同一个文件夹里：{folder}/逐词时间.tsv 是每个词的起止秒数（按词缝下刀、去掉改口用），'
              '{folder}/下刀点.tsv 是每两句之间最安全的下刀点和那里的音量（音量越低越安全），'
              '{folder}/重说.md 是说错重来的候选：同一句说了几遍、一句里紧挨着说了两遍、只有语气词或杂音的句子，'
              '每处写了留后一遍要删原录音哪几秒（删不删、留哪一遍自己对着原话和时间定）；说到一半又说「不是」「不对」的地方只把前后原话摆出来，可能是说错了当场改口，也可能是在回答，逐处定。'
              '{folder}/口播单子草稿.tsv 是照这些排好的口播单子（句间停顿压到 0.2 秒；只预删了同一个人紧接着原样重说的长句，意思相近的几遍、语气词都还留着），'
              '放之前对着原话自己核对、改好以后用 cut add 集名 --rows 这个文件 --track 口播轨 一次放上，不另写脚本排。'
              '一条解说录音配一部片子的不用这份单子，把 {folder}/逐词时间.tsv 交给 reel edit prepare 的 --words。'
              '转写认错的人名、地名，用 material fix 这份录音 错=对 错=对 一次改掉，这几份文件和 cut words 出的字幕都跟着对。')


EXTRAS_SENTENCES = ('剪口播用的原料在同一个文件夹里（这份转写只有每句的起止时间，没有逐词时间，所以没有逐词时间.tsv）：'
                    '{folder}/下刀点.tsv 是每两句之间的下刀点和那里的音量，落在停顿里的才有，前后两句连着说的分界没有，不要在那里下刀；'
                    '{folder}/重说.md 是说错重来的候选：同一句说了几遍、只有语气词或杂音的句子、说到一半又说「不是」「不对」的地方；一句里紧挨着说了两遍的，因为没有逐词时间，'
                    '下刀的秒数要自己量；{folder}/口播单子草稿.tsv 是照这些排好的口播单子，对着原话核对、改好以后用 cut add 集名 --rows 这个文件 --track 口播轨 一次放上。'
                    '一条解说录音配一部片子的不用这份单子，把 {folder}/_job/transcript.json 交给 reel edit prepare 的 --words。'
                    '转写认错的人名、地名，用 material fix 这份录音 错=对 错=对 一次改掉。')


DRAFT = '口播单子草稿.tsv'


DRAFTS = re.compile(r'口播单子草稿(?:_[0-9]+)?\.tsv')


NO_ROOM = '转写结果现在放不进 {folder}（{why}）。这是发出去之前先检查出来的，录音还没有送去转写，没有扣费，也没扣额度。请把这件事告诉用户，{how}，弄好以后你再运行同一条命令。'
SPARE = 20 * 2 ** 20   # 盘上至少还有这么多才开始转：分段、逐词时间和草稿加起来到不了这么大


def _room(out, work):
    """送出录音以前先看结果放不放得下：文件夹写得进、盘没满、里面要写的名字没有一个是链接。放不下就抛 Refuse，什么都还没送。"""
    convert._fenced(work, out, out.parent)
    folder = _rel(out, work)
    try:
        out.mkdir(parents=True, exist_ok=True)
        convert._fenced(work, out, out.parent)
        if any(convert.linked(p) for p in [*out.glob('[0-9]*.md'), out / 'manifest.json', *(out / n for n in EXTRAS)]):
            raise convert.Refuse(convert.LINKED)
        free = shutil.disk_usage(out).free
        probe = out / f'.试写-{secrets.token_hex(4)}'
        probe.write_bytes(b'0')
        probe.unlink()
    except OSError as error:
        raise convert.Refuse(NO_ROOM.format(folder=folder, why=theirs(error.strerror or type(error).__name__), how='看看这个文件夹是不是只读、被占用或者盘拔掉了')) from None
    if free < SPARE:
        raise convert.Refuse(NO_ROOM.format(folder=folder, why=f'这个盘只剩 {free // 2 ** 20} MB', how='在这个盘上腾出一点空间'))


KEPT_SAY = ('录音已经转写好了，结果也存着，只是没能放进 {folder}（{why}）。请把这件事告诉用户，让用户看看那个文件夹是不是设成了只读、正在被别的软件占着，或者磁盘满了。'
            '弄好以后你再运行同一条 material 命令，会直接把存着的结果放进去，不会从头转，也不会再扣一次费或额度。')


def _draft_of(manifest):
    """这份结果的草稿叫什么：平时是 口播单子草稿.tsv，那个名字上放着别人手改过的草稿时是 口播单子草稿_2.tsv 这样的。"""
    name = manifest.get('draft')
    return name if isinstance(name, str) and DRAFTS.fullmatch(name) else DRAFT


def _ours(out, manifest):
    """上一次软件写的、到现在一个字没变的分段和草稿的名字：只有它们能换掉、清掉。没记指纹的（升级以前转的），照留着的转写重排一遍来比。
    手改过的、说不准的都留着，这一次换个名字写，不因为它们停下来。换新稿（_publish_recording）另有更严的一道：改过就不换。"""
    rows = [r for r in manifest.get('segments') or [] if isinstance(r, dict) and re.fullmatch(r'[0-9]+\.md', str(r.get('file')))]
    rows.append(dict(file=_draft_of(manifest), digest=manifest.get('draft_digest')))
    return {r['file'] for r in rows if _own_segment(out, r) and (fingerprint(out / r['file']) == r['digest'] if r.get('digest') else _as_made(out, manifest, r['file']))}


def _names(out, n, ours, width=2):
    """这一次 n 段的文件名。平时两位数；名字上已经有别的文件（用户自己放的、手改过的）就多写一位，那些文件一个不动。"""
    width = max(width, len(str(n)))
    while True:
        names = [f'{i:0{width}d}.md' for i in range(1, n + 1)]
        if all(name in ours or not os.path.lexists(out / name) for name in names):
            return names
        width += 1


def _page(shown, i, n, where, track, text):
    """一段的文件里写什么。"""
    mark = f'{hear.track_line(track["mode"], track["has_ms"])}\n' if track else ''
    return f'# 《{shown}》第 {i} 段，共 {n} 段\n位置：{where}\n{mark}\n{text}\n'


def _as_made(out, manifest, name):
    """老版的清单没记每份的指纹。照留着的转写重新排一遍，字都一样就是没人改过；对不上或排不出来，当作改过。"""
    base = out / '_job' / 'transcript'
    try:
        now = (out / name).read_text(encoding='utf-8')
        if DRAFTS.fullmatch(name):
            made = hear.word_extras(base, [])[DRAFT].replace(hear.MEDIA, str(manifest['source']))
        else:
            rows = json.loads((out / '_job' / 'transcript.json').read_text(encoding='utf-8'))
            lines = [(r.get('start'), r.get('end'), r.get('text', '')) for r in rows]
            parts = segments(hear.as_pieces(lines, manifest['has_ms_timestamps'], manifest['timestamp_granularity'] == 'segment'))
            made, now = parts[int(name[:-3]) - 1][1], now.split('\n\n', 1)[1]   # 开头几行是标题和位置
        return re.sub(r'\s+', '', made) == re.sub(r'\s+', '', now)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
        return False


def _check_segments(out, manifest):
    """只替换上次生成、仍与清单一致的分段和草稿。旧清单没有指纹，不能推定没改。"""
    saved = {row['file']: row.get('digest') for row in manifest.get('segments', [])
             if _own_segment(out, row) and re.fullmatch(r'[0-9]+\.md', row['file'])}
    for name, digest in [*saved.items(), (_draft_of(manifest), manifest.get('draft_digest'))]:
        path = out / name
        if convert.linked(path):
            raise convert.Refuse(convert.LINKED)
        if path.is_file() and (fingerprint(path) != digest if digest else not _as_made(out, manifest, name)):
            raise convert.Refuse(f'{path.name} 可能改过，已保留。请先另存，再移走这份文件。')
    return [out / name for name in saved]


def write(out, shown, what, pieces, gaps, ctx, work, source='', note='', sha='', track=None, home=None, width=2):
    """track：录音、视频才有，hear.transcribe_track 的结果；写进 manifest 和每个分段文件的开头。
    先把新的分段一份份整个写好再换上，再删上一次多出来的旧分段，最后换上 manifest：中途出错，原来的结果不会被清空一半。
    结果文件夹或里面的旧分段、清单是链接的，什么都不写不删。
    home：先写在这里、以后再放进 home 的，分段的名字照 home 里空着的取；width 是名字至少几位数。"""
    convert._fenced(work, out, out.parent)
    out.mkdir(parents=True, exist_ok=True)
    convert._fenced(work, out, out.parent)
    previous = _load(out / 'manifest.json') or dict(source=(_load(out / '_job/request.json') or {}).get('shown') or shown)   # 清单没了，草稿改没改过照当时那份录音的位置比
    if any(convert.linked(p) for p in [out / 'manifest.json', *out.glob('[0-9]*.md')]):
        raise convert.Refuse(convert.LINKED)
    ours = _ours(out, previous)
    parts = segments([(w, t) for w, t in pieces if t and t.strip()])
    gaps = [g for g in gaps if g] + ([note] if note else [])
    files, names = [], _names(home or out, len(parts), ours, width)
    for i, ((where, text), name) in enumerate(zip(parts, names), 1):
        _put(out / name, _page(shown, i, len(parts), where, track, text))
        files.append(dict(file=name, where=where, chars=len(text), digest=fingerprint(out / name)))
    keep = {f['file'] for f in files}
    extras = (track or {}).get('extras') or {}
    for name in EXTRAS[:-1]:   # 口播精剪的原料（逐词时间、下刀点、重说）：这一次有就写，没有就把上一次的清掉
        if name in extras:
            _put(out / name, extras[name])
        elif (out / name).is_file() and not convert.linked(out / name):
            (out / name).unlink()
    if DRAFT in extras:   # 口播单子草稿里素材那一格换成这份录音在项目里的路径，cut add --rows 照它找文件。手改过的那份占着名字就换个名字写
        draft = next(n for n in itertools.chain([DRAFT], (f'口播单子草稿_{i}.tsv' for i in itertools.count(2))) if n in ours or not os.path.lexists(out / n))
        _put(out / draft, extras[DRAFT].replace(hear.MEDIA, shown))
        keep.add(draft)
    for stale in ours - keep:   # 上一次的分段（不管几位数）和草稿里这一次没有的，清掉，免得混进这一次
        (out / stale).unlink(missing_ok=True)
    was = [str(r.get('file')) for r in previous.get('segments') or [] if isinstance(r, dict)] + [_draft_of(previous)]
    left = [n for n in dict.fromkeys([*(previous.get('left') or []), *was]) if isinstance(n, str) and n not in keep and _own_segment(out, dict(file=n))]
    manifest = dict(version=VERSION, source=shown, fingerprint=sha, kind=what, made_by=source or '软件内置的转换', segments=files, not_covered=gaps,
                    status='ok' if files else 'empty', made=time.strftime('%Y-%m-%d %H:%M:%S'))
    if DRAFT in extras:
        manifest.update(draft_digest=fingerprint(out / draft), **({'draft': draft} if draft != DRAFT else {}))
    if left:
        manifest['left'] = left
    if track:   # 轨道、有没有逐句毫秒时间戳、缓存位置的 key、命令从哪里读到的（只写变量名或文件名，不写命令内容）
        manifest.update(mode=track['mode'], has_ms_timestamps=track['has_ms'], timestamp_granularity=track['granularity'],
                        cache_key=out.name, command_source=track.get('via', ''), command_is_own=track.get('own'),
                        extras=[n for n in EXTRAS if n in extras])
    _put(out / 'manifest.json', json.dumps(manifest, ensure_ascii=False, indent=1))
    if callable(ctx.get('emit')):
        ctx['emit']('converted', source=shown, segments=len(files), folder=_rel(out, work), gaps=len(gaps))
    return tell(out, manifest, work)


def _rel(path, work):
    return path.relative_to(work).as_posix() if path.is_relative_to(work) else path.as_posix()


LEFT = '同一个文件夹里的 {names} 是上一次留下的，里面可能有手改过的字，软件没动它们，也不算在这一次的结果里。这一次的结果只看上面列出来的这些；以前手改过的字如果还要用，请对照着改到这一次的结果里。'


def tell(out, manifest, work, when=''):
    """给 AI 看的那段话。段太多时只列头尾，其余照编号读，整张清单在 manifest.json。"""
    folder, n = _rel(out, work), len(manifest['segments'])
    if not n:
        return (f'《{manifest["source"]}》里没取到任何文字。' + ''.join(manifest['not_covered'])
                + ' 不要假装看过它。'), 1
    lines = [f'《{manifest["source"]}》（{manifest["kind"]}）已转成文字，共 {n} 段，用的是{manifest["made_by"]}。',
             f'按顺序用读文件工具把这 {n} 段全部读完再开工，不要只读开头。每段开头写着它在原材料里的位置：']
    if manifest.get('mode'):   # 录音、视频：先说清这是哪条轨道、能不能按时间下刀，免得拿整段文字去剪刀口
        lines.insert(1, hear.track_note(manifest['mode'], manifest.get('has_ms_timestamps', False)))
    show = lambda s: f'- {folder}/{s["file"]}：{s["where"]}'
    segs = manifest['segments']
    if n <= LIST_ALL:
        lines += [show(s) for s in segs]
    else:
        lines += [show(s) for s in segs[:5]]
        lines.append(f'- ……第 6 到第 {n - 5} 段是 {segs[5]["file"]} 到 {segs[-6]["file"]}，照编号读；'
                     f'每段的位置写在它自己开头，也都列在 {folder}/manifest.json 里')
        lines += [show(s) for s in segs[-5:]]
    if manifest.get('extras'):
        lines.append((EXTRAS_SAY if '逐词时间.tsv' in manifest['extras'] else EXTRAS_SENTENCES).format(folder=folder).replace(DRAFT, _draft_of(manifest)))
    if manifest.get('left'):
        lines.append(LEFT.format(names='、'.join(manifest['left'])))
    if when:
        lines.append(when)
    if manifest['not_covered']:
        lines.append('没转成或拿不准的部分（没看过的不要说看过）：' + '；'.join(g.rstrip('。') for g in manifest['not_covered']) + '。')
        lines.append(HANDS_OFF)
    if manifest['kind'] in ('录音', '视频'):
        lines.append('转写可能有错字，人名和专有名词以用户的说法为准。' + CHECK + '视频的画面没有转成文字，要看画面另外抽帧。')
    return '\n'.join(lines), 0


def cached(out, again, work, fresh=None, mode=None, expected=None):
    """同一份内容上次转好的结果。fresh 给了秒数时（网页），过了这么久就不用旧的，用了就说是什么时候取的。
    「听不了」（status 是 deaf，根本没交给转写命令）的结果不算，用户配好转写来源后再给会重转。转写命令跑完、确实一个字都没听出来的
    （status 是 empty）照样算数：不加 --again 不再交第二次。
    mode：录音、视频的轨道；结果里记的轨道对不上就不用，timed 的结果不会顶替 text 的。
    清单或任何一个分段是链接、分段名字带路径、真实位置不在结果文件夹里，都不用。"""
    if convert.linked(out) or convert.linked(out / 'manifest.json'):
        return None
    try:
        manifest = json.loads((out / 'manifest.json').read_text(encoding='utf-8'))
        if expected and (manifest.get('source') != expected[0] or not matches(manifest, expected[1])):
            return None
        if manifest.get('status') == 'deaf':
            return None
        made = time.mktime(time.strptime(manifest['made'], '%Y-%m-%d %H:%M:%S'))
        segments_ok = isinstance(manifest['segments'], list) and all(_own_segment(out, s) for s in manifest['segments'])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    if again or manifest.get('version') != VERSION or not segments_ok:
        return None
    if mode is not None and manifest.get('mode') != mode:
        return None
    if fresh is not None and time.time() - made > fresh:
        return None
    return tell(out, manifest, work, f'这是 {manifest["made"]} 取的结果，那之后网页可能改过。' if fresh is not None else '')


def _own_segment(out, s):
    """清单里的一个分段是不是结果文件夹里自己的一份：只是一个文件名，本身不是链接，真实位置在结果文件夹里。"""
    name = s.get('file') if isinstance(s, dict) else None
    if not isinstance(name, str) or not name or '/' in name or '\\' in name or '..' in name or ':' in name:
        return False
    path = out / name
    return not convert.linked(path) and path.resolve().is_relative_to(out.resolve()) and path.is_file()


# ---- 长录音：先给编号，再领

UNSURE = ('上一次已经把这份材料交给用户配置的转写命令，但没有拿到确定的结果（出错、超时、结果读不懂，或转写进程中途没了），'
          '外面可能已经转过、用掉了额度或产生了费用，所以软件不会从头转。要不要从头转由用户定：用户同意后，'
          '在同一条 material 命令后面加 --again。')


def start(src, out, shown, what, ctx, work, sha, mode=hear.DEFAULT_MODE, again=False):
    """again：用户明确要从头转（--again）。没有它时，上一次已经交给转写命令却结果不明的，不再自己起第二次。"""
    _room(out, work)
    _check_segments(out, _load(out / 'manifest.json') or {})
    found, missing = hear.available(mode=mode)
    preparing_first = False
    if not found and hear.can_prepare(root=out.parent):   # 什么来源都没有、本机转写没装：照常起任务，任务里软件自己准备好再转
        found, preparing_first = [(hear.LOCAL_NAME, '本机转写（还没准备好，软件先自己在后台准备）')], True
    if not found:
        blocked = hear.prepare_blocked(out.parent) if hear.LOCAL is not None and hear.PREPARE is not None else None
        text = (blocked + chr(10) if blocked else '') + hear.deaf_text(missing, mode)
        out.mkdir(parents=True, exist_ok=True)
        if not any(t['out'] == out and t['text'] for t in _traces(out.parent, sha, mode)):   # 旧稿还在的，清单不盖
            _save(out / 'manifest.json', dict(version=VERSION, source=shown, kind='录音' if what == 'audio' else '视频', mode=mode,
                                              status='deaf', segments=[], not_covered=[text]))
        if callable(ctx.get('emit')):
            ctx['emit']('deaf', source=shown, missing=missing)
        return text, 1
    now = _state(out / '_job')
    going = bool(now and _alive(now) and not (out / '_job/response.json').is_file())
    if not again and not going and (why := _blocked(out.parent, out, dict(sha=sha, mode=mode, shown=shown))):   # 送过了的不用再问用户能不能送
        return why, 1
    vendor = {hear.DS_NAME: 'DeepSeek', hear.SERVICE_NAME: 'MiniMax'}.get(found[0][0], '')
    may = consent.answer(vendor) if vendor else True
    if may is False:
        return consent.NO.format(name=vendor), 0
    if may is None and not ctx.get('later'):   # 还没答过：照常起任务，任务自己等用户答，答了接着转；不让成员在这里干等
        ctx = dict(ctx, wait=0)
    job = convert._fenced(work, out / '_job', out)
    job.mkdir(parents=True, exist_ok=True)
    convert._fenced(work, job, out)
    with _admit(job):   # 同一份材料同一条轨道，查有没有在转和起进程是一步：两位同伴同时要也只起一个
        state = _state(job)
        if state and _alive(state) and not (job / 'response.json').is_file():
            started = False
        elif not again and (why := _blocked(out.parent, out, dict(sha=sha, mode=mode, shown=shown))):   # 还在准备本机转写时进程没了（台子收了、软件关了），什么都没交出去的，可以放心重来
            return why, 1
        else:
            if (job / 'uncertain.json').is_file():   # 用户说从头转：上一次说不准的记到那一格里，这一次没送成，下次照样先问
                place = _ticket(out.parent, sha, mode)
                place.parent.mkdir(exist_ok=True)
                with contextlib.suppress(FileExistsError):
                    _put(place, json.dumps(dict(out=out.name, sha=sha, mode=mode, at=time.time()), ensure_ascii=False), create=True)
            (job / 'uncertain.json').unlink(missing_ok=True)
            for stale in ('response.json', 'progress.json', 'prepare.json', 'process.json'):
                (job / stale).unlink(missing_ok=True)
            seconds = length_of(src)
            about, about_how = guess(out.parent, found[0][0], seconds)
            notice = ''
            if found[0][0] == hear.DS_NAME:   # 录音要发给 DeepSeek 且按时长收费：开始前说清，第一次说得更明白
                flag = out.parent / 'DeepSeek转写已告知.json'
                notice = hear.ds_notice(seconds, first=not flag.is_file())
                with contextlib.suppress(OSError, convert.Refuse):
                    _put(convert._fenced(out.parent, flag, out.parent), json.dumps(dict(at=time.time()), ensure_ascii=False))
            request = dict(id=secrets.token_hex(8), again=bool(again), filled=True, old=_prints(out), src=str(src), shown=shown, kind='录音' if what == 'audio' else '视频', work=str(work), sha=sha, mode=mode, started=time.time(),
                           source=found[0][0], length=seconds, guess=about, guess_how=about_how, prepare=preparing_first, notice=notice, vendor=vendor, seat=_seat(ctx), asked=time.time())   # asked：成员什么时候要的，这以后用户按了停就不再送
            if may is None and ctx.get('seat') and not ctx.get('later') and out.is_relative_to(work):
                request['resume_on_answer'] = True
            _save(job / 'request.json', request)   # 起进程之前一次写完整，之后不再改：进程读到的不会是半截
            for name in ('worker.log', '转写出错的原文.txt', '转写命令的报错.txt'):   # 后台进程要写的几份，也不能是指到别处的链接
                if convert.linked(job / name):
                    raise convert.Refuse(convert.LINKED)
            if may is None:   # 先记下这次直接调用，再出卡。later 自己会等到转完。
                if request.get('resume_on_answer'):
                    remember_wait(work, vendor, out)
                consent.want(vendor, work, _seat(ctx), new=True)
            _spawn(job, out)
            if preparing_first:   # 要先准备本机转写：准备的进程这里就起，不等转写进程去起（台子可能在转写进程动手之前就收了）；转写进程没了，它准备好再替转写进程接着转
                with contextlib.suppress(OSError):
                    hear.keeper.add_waiter(out.parent, out)
                hear.start_keeper(os.environ, out.parent)
            started = True
    wait = waited(ctx)
    if not started:
        return fetch(out, wait, how='attach', ctx=ctx)
    if callable(ctx.get('emit')):
        ctx['emit']('transcribing', source=shown, job=out.name)
        if started and preparing_first:   # 第一次转写要先下载本机转写工具：时间线上说一句，不靠成员转述
            ctx['emit']('preparing', source=shown, job=out.name, mb=hear.PREPARE_MB)
    return fetch(out, wait, how='start' if not wait else 'job', ctx=ctx)   # 当场等满 90 秒还没好的，照老样子说「还在转写」


def _seat(ctx):
    return str(ctx.get('seat') or os.environ.get('CREATOR_SEAT') or '')


def _asking(job, request):
    """这份转写是不是正等着用户答能不能发出去：是就回服务名。"""
    vendor = request.get('vendor')
    return vendor if vendor in consent.KEYS and not (job / 'uncertain.json').is_file() and consent.answer(vendor) is None else ''


def _spawn(job, out):
    """起后台转写进程，把它的身份记进 process.json（调用的人已经拿着准入锁）。"""
    with open(job / 'worker.log', 'wb') as log:
        process = subprocess.Popen([sys.executable, '-B', str(Path(__file__).with_name('worker.py')), str(out)], cwd=out,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=NOWIN)
    ACTIVE[out.name] = process
    _save(job / 'process.json', dict(pid=process.pid, born=_born(process.pid)))   # 进程的身份另放一个文件
    return process


def waiting_dir(work, vendor):
    note = consent._note(vendor, work)
    return note.parent / note.stem if note else None


def remember_wait(work, vendor, out):
    """每份直接调用各记一次，只认本用户这个项目的原申请，不从项目里搜旧任务。"""
    folder = waiting_dir(work, vendor)
    if folder:
        folder.mkdir(parents=True, exist_ok=True)
        _save(folder / (secrets.token_hex(12) + '.json'),
              dict(out=out.relative_to(work).as_posix(), request=fingerprint(out / '_job' / 'request.json')))


def after_answer(work, key, answer):
    """台子存好选择后调用。一个选择可对应多份录音，原进程还在的由它自己接着转。"""
    vendor = next((name for name, k in consent.KEYS.items() if k == key), None)
    folder = waiting_dir(work, vendor) if vendor else None
    if not folder or convert.linked(folder):
        return
    for path in folder.glob('*.json'):
        if not re.fullmatch(r'[0-9a-f]{24}\.json', path.name) or convert.linked(path):
            continue
        try:
            note = _load(path)
            path.unlink()   # 先取走。重复点击也只有一次能取到，不发同样收回
            if answer and isinstance(note, dict) and isinstance(note.get('out'), str):
                out = convert._fenced(work, work / note['out'])
                if JOB_ID.fullmatch(out.name):
                    resume(out, consent_for=(work, vendor, note['request']))
        except (OSError, ValueError, KeyError, convert.Refuse):
            continue   # 任务被移走或损坏，不替它再发


RESTARTS = 3   # 一份转写最多这样替它重起几次（进程一起来就没的，不会没完没了）


def resume(out, count=True, *, consent_for=None):
    """这份转写的进程没了（台子收了、软件关了、被杀），而它什么都还没交给转写命令：重起一个，接着做。
    起了回 True；它在转、已经有结果、已经交给转写命令（要用户定，见 UNSURE）、重起太多次了，都回 False。
    count：问进度的人（fetch）替它重起的才计数，防一起来就没的没完没了；准备好以后 keeper 替它接上不计（那是它该有的一次，不是在重试）。"""
    job = out / '_job'
    if any(convert.linked(p) for p in (out.parent, out, job)):
        return False
    with _admit(job):
        state = _state(job)
        if any(convert.linked(job / n) for n in ('worker.log', 'request.json', 'process.json', 'uncertain.json')):   # 和 start 一样：后台进程要写的几份不能是指到别处的链接
            return False
        if not state or _alive(state) or (job / 'response.json').is_file() or _blocked(out.parent, out, state) or (count and int(state.get('restarts') or 0) >= RESTARTS):
            return False
        request = _load(job / 'request.json') or {}
        if consent_for:
            work, vendor, original = consent_for
            # 在和手动取结果相同的锁里复核。自动续转沿用原申请，不能把按停时间抹掉。
            if (not state.get('pid') or request.get('vendor') != vendor or request.get('work') != str(work)
                    or fingerprint(job / 'request.json') != original or (job / HELD).exists()
                    or cached(out, False, work, mode=request['mode']) or consent.answer(vendor) is not True
                    or consent._stopped(work, request['seat'], request['asked'])):
                return False
            src = own_file(work, request['src'], out.parent)
            found, _ = hear.available(mode=request['mode'])
            if not found or found[0][0] != request['source'] or fingerprint(src) != request['sha']:
                return False
        else:
            _save(job / 'request.json', dict(request, restarts=int(request.get('restarts') or 0) + (1 if count else 0), **({'asked': time.time()} if count else {})))   # 又有人要它：前面按过的停不算在这一次头上
        process = _spawn(job, out)
    if consent_for:
        process.wait()   # 转写写结果也要拿这把锁。等到它退出，窗口才可以收掉台子
    return True


REUSED = '这份录音以前转过，内容没变，直接用上次的结果，不用等。\n'
NEW_IN = '上次转好的新稿这次换上了，没有再花钱。\n'
LONG = 3 * 3600   # later 在后台等：和转写进程自己的期限一样长


def waited(ctx):
    """这一次当场等多久：--no-wait 不等；交给 later 的一直等到出结果；平常最多 WAIT 秒（老用法）。"""
    if ctx.get('wait') is not None:
        return ctx['wait']
    return LONG if ctx.get('later') else WAIT


SPEED = '转写用时.json'   # 结果文件夹的上一层：每种来源最近几次「转一秒录音用了几秒」，估下一次要多久
GUESS = {hear.LOCAL_NAME: 0.15, hear.SERVICE_NAME: 0.5, hear.DS_NAME: 0.15}   # 还没转过时的估法：本机转写实测约 0.03 到 0.2 倍（机器忙时更慢），MiniMax 没量过，往长里估


def length_of(src):
    """录音、视频有多长（秒）：wav 直接读，别的用 ffprobe（只读文件头），量不出回 None。"""
    seconds = sheet.seconds_of(src)
    if seconds:
        return seconds
    try:
        done = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=nw=1:nk=1', str(src)],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=20, creationflags=NOWIN)
        value = float(done.stdout.decode('ascii', 'replace').strip() or 'nan')
        return value if math.isfinite(value) and value > 0 else None
    except Exception:   # 量时长只为估要多久：没有 ffprobe、超时、读不懂都只是不估，不能挡住转写
        return None


def speeds(root):
    try:
        data = json.loads((root / SPEED).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def guess(root, source, seconds):
    """(估的秒数, 怎么估的)；说不准回 (None, 原因)。按这台电脑上同一种来源最近几次的速度，没有就按 GUESS。"""
    if not seconds:
        return None, '量不出这份录音多长'
    seen = [r for r in speeds(root).get(source or '', []) if isinstance(r, (int, float)) and r > 0][-5:]
    if seen:
        rate = sorted(seen)[len(seen) // 2]
        return seconds * rate + 3, f'按这台电脑上最近 {len(seen)} 次的速度估的'
    if source in GUESS:
        return seconds * GUESS[source] + 5, '还没在这台电脑上转过，大致估的'
    return None, '用的是用户自己接的转写程序，快慢说不准'


def remaining(request, done, prepared=None):
    """还要多久（秒）和说法：转写在报进度时照进度算，没报时照发起时的估计减去已经过去的。"""
    spent = max(0.0, time.time() - float(request.get('started') or time.time()))
    if (prepared or request.get('prepare')) and (prepared or {}).get('stage') in (hear.SLOW_CODE, hear.STAGE_PUT, 'queued', 'waiting', '', None):
        return None, preparing(prepared or {})
    if done.get('total') and done.get('at'):
        left = spent / done['at'] * max(0.0, done['total'] - done['at'])
        return left, f'已转到 {hear._clock(done["at"])} / {hear._clock(done["total"])}，照现在的速度还要约 {_secs(left)}'
    if request.get('guess'):
        left = float(request['guess']) - spent
        if left > 0:
            return left, f'还要约 {_secs(left)}（{request.get("guess_how", "估的")}）'
        return None, f'已经比估的 {_secs(float(request["guess"]))} 多转了 {_secs(-left)}，快好了也可能录音长、机器忙'
    return None, '还要多久说不准（' + (request.get('guess_how') or '转写程序没报进度') + '）'


def preparing(got):
    """软件自己在后台准备本机转写时的一句话（给 AI 转给用户）：在做什么、多大、到哪了、还要多久。不叫任何人动手。"""
    mb = round(float(got.get('total') or hear.PREPARE_MB * 2**20) / 2**20)
    rec, total = got.get('received'), got.get('total')
    head = (f'这台电脑第一次转录音，软件正在后台把本机转写工具（约 {mb} MB 的文件，只这一次，准备好以后就用它转写，它转写时录音不出这台电脑）拿到这台电脑上；'
            '这一轮对话结束了也不会停，用户不用做任何事，准备好会自己接着转。请先用一句大白话把这件事告诉用户（在准备什么、多大、大概多久）')
    if got.get('stage') == 'waiting':
        if got.get('code') == 'busy':
            return head + '。同一份工具正在别处准备，软件在等它准备好'
        return head + '。现在网络不通，软件在等网络回来再接着拿，已经拿到的部分留着' if got.get('code') in ('offline', hear.SLOW_CODE, 'cancelled') else head + '。上一遍没拿全，软件隔一会儿会再来，已经拿到的部分留着'
    if got.get('stage') == hear.STAGE_PUT:
        return head + '，已经拿全了，正在核对和试转一小段声音，再等一两分钟'
    if rec and total and got.get('t0') and got.get('at') and float(got['at']) > float(got['t0']):
        rate = rec / max(1.0, float(got['at']) - float(got['t0']))
        left = (total - rec) / rate if rate > 0 else None
        return head + f'，已完成 {rec * 100 // total}%' + (f'，照现在的速度还要约 {_secs(left)}' if left is not None else '')
    return head + '，刚开始，还说不准要多久'


def _secs(s):
    s = max(1, round(s))
    return f'{s} 秒' if s < 90 else f'{s / 60:.0f} 分钟'


def fetch(out, wait, how='job', ctx=None):
    job, end = out / '_job', time.monotonic() + wait
    if convert.linked(out) or convert.linked(job) or not job.resolve().is_relative_to(out.resolve()):   # 不读指到别处的任务
        return convert.LINKED, 1
    request = _state(job)
    if not request:
        return '找不到这个转写任务。检查编号；编号丢了就再用 material 文件名，转好的会直接给，不会从头转。', 1
    while True:
        reply = _load(job / 'response.json')
        if reply:
            if out.name in ACTIVE:
                ACTIVE.pop(out.name).wait(timeout=10)
            return reply['text'], reply['code']
        if not _alive(request):
            reply = _load(job / 'response.json')   # 刚写完结果就退出的，结果其实在
            if reply:
                return reply['text'], reply['code']
            if (done := _take_held_now(out, request)):   # 转好以后、换上以前没了的：接着换上，不重新转
                return done
            if not request.get('again') and (done := _ready(out, request)):   # 稿子其实写好了，只差没来得及回话
                return done
            if not (request.get('prepare') and hear.keeper.running(out.parent)):   # 还在准备本机转写的，准备好以后 keeper 替它接上，这里只等、只报进度，不重起（问几次进度就用掉几次重起的机会）
                if resume(out):   # 台子收了、软件关了把它带走了，而它还没把任何东西交出去：替它重起，接着等
                    request = _state(job)
                    continue
                if (why := _blocked(out.parent, out, request)) and why != UNSURE:   # 同一份录音在别处转过或送过了
                    return why, 1
                return (f'转写进程意外退出了，没有结果。这不表示听过了。错误记录在 {job.name}/worker.log，'
                        '要不要从头转由用户定。'), 1
        if time.monotonic() >= end:
            if vendor := _asking(job, request):
                consent.want(vendor, request.get('work') or out.parent, _seat(ctx or {}) or request.get('seat', ''), new=True)
                first = consent.FIRST if (ctx or {}).get('seat') else consent.ASKING if consent.asked(vendor) else consent.UNASKED   # 台子里叫的：问没问、几号，软件接着就说
                return first.format(shown=request['shown'], name=vendor) + JOB_LATER.format(name=out.name), 0
            prepared = _load(job / 'prepare.json')
            if request.get('prepare') and not _alive(request) and (got := hear.keeper.running(out.parent)):   # 转写进程没了、准备还在跑：进度直接读准备进程自己写的
                prepared = dict(stage=str(got.get('stage') or ''), code=got.get('code'), received=got.get('received'), total=got.get('total'), t0=got.get('t0'), at=time.time())
            return pending(out.name, request, _load(job / 'progress.json') or {}, how, prepared), 0
        time.sleep(0.5)
        request = _state(job) or request   # 准备好以后 keeper 替它重起的新进程，身份写在 process.json


JOB_LATER = '\n要用时取结果：later @material job {name}（转好了软件自己把结果送来，你不用守着）；或者 material job {name}（马上回话）。'


def pending(name, request, done, how='job', prepared=None):
    """转写还没好时的回话（不是报错）：编号、还要多久、怎么取。发起就回编号，成员接着干别的。"""
    _left, said = remaining(request, done, prepared)
    head = {'start': f'《{request["shown"]}》开始转写了，编号 {name}',
            'attach': f'《{request["shown"]}》已经在转写（编号 {name}），没有另起一份'}.get(how, f'《{request["shown"]}》还在转写（编号 {name}）')
    long_ = f'，录音约 {_secs(request["length"])}' if request.get('length') else ''
    return ((request.get('notice') + '\n' if request.get('notice') else '') +
            f'{head}{long_}，{said}。现在还没听过它，靠它的部分先别做，不靠它的接着做。\n'
            f'要用时取结果：later @material job {name}（好了软件自己把结果送来，你不用守着）；'
            f'或者 material job {name}（马上回话，没好就说还要多久）。')


HELD = '待换上.json'         # 转好了还没换上的新稿：文字在哪个暂存目录、是哪份录音的
STEPS = '换到一半.json'      # 正在一份份换：换了哪几份，原来有没有
STAGED = re.compile(r'pending_[0-9a-f]{16}')
SWAPPED = re.compile(r'(?:[0-9]+\.md|口播单子草稿(?:_[0-9]+)?\.tsv|manifest\.json|_job/transcript(?:\.notes)?\.json|_job/transcript\.(?:txt|srt|vtt))')
PATIENCE = (0.05, 0.2, 0.5, 1, 2, 0)   # 文件正被别的软件占着：隔一会儿再试，一共等不到四秒


def _patient(act):
    for pause in PATIENCE:
        try:
            return act()
        except PermissionError:
            if not pause:
                raise
            time.sleep(pause)


def _fresh(job, staged, name):
    """要换上的 name 在暂存里是哪一份。"""
    return job / (staged + name[len('_job/transcript'):]) if name.startswith('_job/') else job / staged / (DRAFT if DRAFTS.fullmatch(name) else name)


def _put_back(work, out, staged):
    """换到一半没换完的，把旧稿放回去。新稿仍在暂存里，不动。换过以后又有人改了的那份也不动。"""
    job = out / '_job'
    stage = convert._fenced(work, job / staged, job)
    steps = _load(stage / STEPS)
    if not isinstance(steps, list):
        return
    same = lambda a, b: a.is_file() and b.is_file() and _patient(lambda: fingerprint(a)) == _patient(lambda: fingerprint(b))   # noqa: E731
    for name, had in reversed(steps):
        if not isinstance(name, str) or not (SWAPPED.fullmatch(name) or name in EXTRAS):
            raise convert.Refuse('换稿的记录读不懂，没有动任何文件。')
        dest = convert._fenced(work, out / name, out)
        old, new = stage / '旧稿' / dest.name, _fresh(job, staged, name)
        if not had:
            if same(dest, new):
                _patient(dest.unlink)
        elif not dest.exists() or not same(dest, old) and same(dest, new):
            copy = stage / '换上' / dest.name
            _patient(lambda: shutil.copyfile(old, copy))
            _patient(lambda: copy.replace(dest))
    (stage / STEPS).unlink()


def _forget(work, out, staged):
    """新稿全换上了：先销掉记录，再清自己写的暂存文件。清不掉的留着，不影响结果。"""
    job = out / '_job'
    _patient(lambda: (job / HELD).unlink(missing_ok=True))
    with contextlib.suppress(OSError, convert.Refuse):
        stage = convert._fenced(work, job / staged, job)
        for ext in ('.json', '.notes.json', '.txt', '.srt', '.vtt'):
            (job / (staged + ext)).unlink(missing_ok=True)
        for folder in (stage / '旧稿', stage / '换上', stage):
            for path in folder.iterdir() if folder.is_dir() and not convert.linked(folder) else ():
                if path.is_file() and (SWAPPED.fullmatch(path.name) or path.name in EXTRAS or path.name.startswith('transcript.')):
                    path.unlink()
            folder.rmdir()


def _prints(out):
    """现在这份稿子每个文件的指纹：{名字: 指纹}。转写开始前记一份，换新稿时拿来看这期间改过没有。"""
    info = _load(out / 'manifest.json')
    rows = info.get('segments') if isinstance(info, dict) else None
    names = [row['file'] for row in rows if _own_segment(out, row)] if isinstance(rows, list) else []
    names += [*EXTRAS, _draft_of(info if isinstance(info, dict) else {}), 'manifest.json', *('_job/transcript' + ext for ext in ('.json', '.notes.json', '.txt', '.srt', '.vtt'))]
    return {name: _patient(lambda: fingerprint(out / name)) for name in names if (out / name).is_file() and not convert.linked(out / name)}


def _changed(out, held):
    """旧稿从转写开始到现在改过哪几份。挪走的不算改，已经是新稿的也不算。"""
    old, now, job = held.get('old'), _prints(out), out / '_job'
    if not isinstance(old, dict):
        return []
    new = lambda name: _fresh(job, held['staged'], name)   # noqa: E731
    return [name for name, print_ in now.items() if print_ != old.get(name) and not (new(name).is_file() and print_ == _patient(lambda: fingerprint(new(name))))]


def _publish_recording(work, out, held, shown):
    """换稿只有这一道门。拿到锁以后先再看一遍：新稿还在不在（可能已经被别处换上了），旧稿从转写开始到现在改过没有，改过就不换。
    新稿先整份写在暂存目录里，换的是它的复制件；全部放好、读回来和暂存的一样，才去掉多出来的旧稿和备份。
    中途换不成就把旧稿放回去，新稿还在暂存里，下次接着换。"""
    job = out / '_job'
    with _admit(job):
        now = _held(work, out)
        if not now:
            info = _load(out / 'manifest.json')
            if isinstance(info, dict) and _whole_segments(out, info):
                return tell(out, info, work)
            raise convert.Refuse('没有找到要换上的新稿，没有动任何文件。')
        held, got = now, now['got']
        staged, request = held['staged'], held['request']
        stage = convert._fenced(work, job / staged, job)
        _put_back(work, out, staged)   # 上次换到一半软件被关了：先放回旧稿，再从头换
        manifest, was = _load(stage / 'manifest.json'), _load(out / 'manifest.json') or {}
        old = _check_segments(out, was)
        if (not isinstance(manifest, dict) or manifest.get('cache_key') != out.name or manifest.get('source') != shown
                or not old and any(os.path.lexists(out / row['file']) for row in manifest['segments'])):
            for path in stage.glob('*.md') if stage.is_dir() else ():   # 上次没写完的半份，重写
                path.unlink()
            gaps = list(got['gaps'])
            if not any(t for _, _, t in got['lines']):
                gaps.append('转写没有听出任何话，可能是纯音乐、静音，或者声音太小。')
            write(stage, shown, request['kind'], hear.as_pieces(got['lines'], got['has_ms'], got['granularity'] == 'segment'), gaps, {}, work,
                  source=got['source'], sha=request.get('sha', ''), track=got, **(dict(width=max(len(path.stem) for path in old)) if old else dict(home=out)))   # 没有旧稿的，避开用户自己放的
            manifest = _load(stage / 'manifest.json')
            manifest['cache_key'] = out.name
            if _draft_of(was) != DRAFT and DRAFT in manifest.get('extras', []):
                manifest['draft'] = _draft_of(was)
            if left := [n for n in was.get('left') or [] if _own_segment(out, dict(file=n))]:
                manifest['left'] = left
            _save(stage / 'manifest.json', manifest)
        changed = _changed(out, held)
        shows = [name for name in changed if DRAFTS.fullmatch(name) or re.fullmatch(r'[0-9]+\.md', name)]
        if shows:
            raise convert.Refuse(f'旧稿的 {"、".join(shows)} 在转写开始以后改过，新稿没有换上，两份都留着。要换上新稿，请先另存，再移走{"这份" if len(shows) == 1 else "这几份"}文件。')
        new = [row['file'] for row in manifest['segments']]
        for name in new:
            if (out / name).exists() and out / name not in old:
                raise convert.Refuse(f'{name} 里已有其他内容，请先另存，再移走这份文件。')
        names = sorted({*new, *(path.name for path in old), *EXTRAS[:-1], _draft_of(was)})
        names += ['_job/transcript' + ext for ext in ('.json', '.notes.json', '.txt', '.srt', '.vtt')] + ['manifest.json']
        kept = job / ('换下的旧稿_' + staged[len('pending_'):])
        first = job / 'transcript.orig.json'
        if (first.is_file() or any(name.startswith('_job/') for name in changed)) and not kept.exists():   # 旧稿用 fix 改过字：换下来的逐词稿留一份
            kept.mkdir()
            for name in {*changed, '_job/transcript.json'}:
                if (out / name).is_file():
                    shutil.copyfile(out / name, kept / Path(name).name)
        steps, prints = [], {}
        for folder in (stage / '旧稿', stage / '换上'):
            folder.mkdir(exist_ok=True)
        for name in names:
            source, dest = convert._fenced(work, _fresh(job, staged, name), job), convert._fenced(work, out / name, out)
            if dest.exists():
                if not dest.is_file():
                    raise convert.Refuse(f'{dest.name} 不是普通文件，已停止保存。')
                _patient(lambda: shutil.copyfile(dest, stage / '旧稿' / dest.name))
                prints[name] = _patient(lambda: fingerprint(stage / '旧稿' / dest.name))
            elif not source.is_file():
                continue
            if source.is_file():
                shutil.copyfile(source, stage / '换上' / dest.name)
            steps.append([name, dest.exists()])
        _save(stage / STEPS, steps)

        def untouched(name):
            dest = convert._fenced(work, out / name, out)
            if (_patient(lambda: fingerprint(dest)) if dest.is_file() else None) != prints.get(name):   # 备份以后才改的
                raise convert.Refuse(f'{dest.name} 刚刚改过，新稿没有换上，两份都留着。要换上新稿，请先另存，再移走这份文件。')
            return dest
        try:
            fresh = [name for name, _had in steps if _fresh(job, staged, name).is_file()]
            for name in fresh:
                dest = untouched(name)
                _patient(lambda: (stage / '换上' / dest.name).replace(dest))
            wrong = [name for name in fresh if _patient(lambda: fingerprint(out / name)) != fingerprint(_fresh(job, staged, name))]
            for name in wrong:   # 挪开不删，里面也可能是刚刚有人改的
                _patient(lambda: (out / name).replace(job / f'读回来不对_{secrets.token_hex(4)}_{Path(name).name}'))
            if wrong:
                raise convert.Refuse(f'{"、".join(Path(name).name for name in wrong)} 放好以后读回来不对，已经放回旧稿。')
            for name, _had in steps:
                if name not in fresh:   # 新稿齐了，才去掉这一次没有的旧文件。备份到最后才清
                    _patient(untouched(name).unlink)
        except BaseException:
            _put_back(work, out, staged)
            raise
        (stage / STEPS).unlink()
        text, code = tell(out, manifest, work)
        if first.is_file() and not convert.linked(first):   # 这是旧稿没改字以前的样子，留在原处会被当成新稿的
            with contextlib.suppress(OSError):
                _patient(lambda: first.replace(kept / first.name))
        if kept.is_dir():
            text += f'\n换下来的旧稿改过字，留在 {_rel(kept, work)}。'
        _save(job / 'response.json', dict(text=text, code=code))   # 先记下结果再销掉待换上的记录：在这中间没了，下次也领得到，不会再送
        _forget(work, out, staged)
    return text, code


def _swap_in(work, out, held, shown=None):
    """把转好的新稿换上。换不上时旧稿和改过的内容都不动，新稿留着，说清在哪、怎么办。shown 是录音现在的位置。"""
    job, shown = out / '_job', shown or held['request']['shown']
    try:
        return _publish_recording(work, out, held, shown)
    except (OSError, convert.Refuse) as error:
        why = str(error.args[0]) if isinstance(error, convert.Refuse) else '有文件正被别的软件占着，等了几秒还没放开，请先关掉打开着它的软件。'
        if not isinstance(error, convert.Refuse):
            with contextlib.suppress(OSError, convert.Refuse):
                _put(job / '转写出错的原文.txt', f'{type(error).__name__}: {error}')
        if not (job / held['staged'] / STEPS).is_file() and not _whole_segments(out, _load(out / 'manifest.json') or {}):   # 头一回转，还没有旧稿：说放不进去，不说换不上
            return KEPT_SAY.format(folder=_rel(out, work), why=(why if isinstance(error, convert.Refuse) else theirs(error.strerror or type(error).__name__)).rstrip('。')), 1
        return _held_text(work, out, held, why, '处理好以后，', shown), 1


def _whole(work, out):
    """用这份结果之前：上次换到一半软件被关了的，先把旧稿放回去，免得新旧混着用。"""
    held = _held(work, out)
    if held and (out / '_job' / held['staged'] / STEPS).is_file():
        with _admit(out / '_job'):
            _put_back(work, out, held['staged'])
    return out


def _held_text(work, out, held, why, then, shown=None):
    job, staged, shown = out / '_job', held['staged'], shown or held['request']['shown']
    where = next((p for p in (job / staged / '01.md', job / (staged + '.json'), job / (staged + '.txt')) if p.is_file()), job / HELD)
    safe = (f'原来的稿子有几份还没放回去，备份在 {_rel(job / staged / "旧稿", work)}，下次运行会先放回去。' if (job / staged / STEPS).is_file()
            else '原来的稿子和改过的内容都没动，照常能用。')
    return (f'新转写已经转好，存在 {_rel(where, work)}，还没有换上。{why}{safe}'
            f'{then}再运行一次 material {_given(shown, held["request"].get("mode") or hear.DEFAULT_MODE)} 就会换上，转写不用再做，也不再花钱。')


def _left_behind(job):
    """转写工具把稿子写完了、软件没来得及记下就没了：照盘上的补记一份，花过钱的不用再转。没写完的、还有进程在转的回 None。"""
    unsure, state = _load(job / 'uncertain.json'), _state(job)
    if state and _alive(state) and not (job / 'response.json').is_file():
        return None
    try:
        staged, request = unsure['staged'], _load(job / 'request.json')
        if not STAGED.fullmatch(staged) or unsure['service'] not in (hear.SERVICE_NAME, hear.DS_NAME) or request['sha'] != unsure['sha'] \
                or any(convert.linked(job / (staged + ext)) for ext in OUTPUTS + ('.notes.json',)):
            return None
        got = hear.recovered(job / staged, unsure['service'], unsure['mode'], request['src'])
        _save(job / HELD, dict(staged=staged, request={k: request.get(k, '') for k in ('shown', 'kind', 'sha', 'mode', 'filled')}, got=got, old=unsure['old']))
        (job / 'uncertain.json').unlink(missing_ok=True)
        return _load(job / HELD)
    except (hear.Deaf, OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None


def _held(work, out):
    """上次转好还没换上的新稿。没有、读不懂、文字已经不在的回 None。"""
    job = out / '_job'
    if any(convert.linked(path) for path in (out, job, job / HELD)):
        return None
    held = _load(job / HELD) or _left_behind(job)
    try:
        got, request = held['got'], held['request']
        if (STAGED.fullmatch(held['staged']) and isinstance(got['gaps'], list) and all(len(line) == 3 for line in got['lines'])
                and {'source', 'mode', 'has_ms', 'granularity'} <= set(got) and {'shown', 'kind', 'sha'} <= set(request)
                and any((job / (held['staged'] + ext)).is_file() for ext in ('.json', '.txt', '.srt', '.vtt'))):
            return held
    except (TypeError, KeyError, AttributeError):
        pass
    return None


def _too_early(held, src):
    """更新以前转好、没来得及换上的新稿，录音又是中间断过的 ts、mpg：断开以后的字早了那么多秒。用户要从头转（src 给了录音）时不拿它交差，真的重转；
    没断过的照旧换上，不再花一次钱。filled 是转的时候断开的几秒补过静音。"""
    return src is not None and not held['request'].get('filled') and bool(edges.holes(src))


def _take_held_now(out, request):
    """照任务请求接着换上。请求是成员写得到的文件：结果文件夹要在它说的工作目录里才认。"""
    try:
        real = Path(request['work']).resolve()
        if not out.resolve().is_relative_to(real):
            return None
        held = _held(real, out)
        if not held or held['request']['sha'] != request.get('sha') or _too_early(held, request['src'] if request.get('again') else None):
            return None
        return _swap_in(real, out, held)
    except (OSError, TypeError, KeyError):
        return None


def _ready(out, request):
    """这个任务的稿子其实写好了，只差没来得及回话：直接用它回话。没有回 None。"""
    try:
        work = Path(request['work']).resolve()
        if not out.resolve().is_relative_to(work) or (out / '_job/uncertain.json').is_file():
            return None
        info = _load(_whole(work, out) / 'manifest.json')
        if not matches(info, request.get('sha')) or not _whole_segments(out, info):
            return None
        text, code = tell(out, info, work)
        _save(out / '_job/response.json', dict(text=text, code=code))
        return text, code
    except (OSError, TypeError, KeyError, AttributeError):
        return None


def _take_held(work, out, shown, sha, again=None):
    """这份录音上次转好、没能换上的新稿，这次接着换上，不再转一遍。没有就回 None。shown 是录音现在的位置，不写就照当时的。
    again：用户要从头转时给录音在哪，见 _too_early。"""
    held = _held(work, out)
    if not held or held['request']['sha'] != sha or _too_early(held, again):
        return None
    job = out / '_job'
    state = _state(job)
    if state and _alive(state) and not (job / 'response.json').is_file():   # 后台那个正在换
        return None
    text, code = _swap_in(work, out, held, shown)
    if code == 0:
        text = NEW_IN + text
        with contextlib.suppress(OSError):
            (job / 'uncertain.json').unlink(missing_ok=True)
    _save(job / 'response.json', dict(text=text, code=code))
    return text, code


def finish(out):
    """后台进程里跑：转写、分段、写结果。"""
    job = out / '_job'
    if any(convert.linked(p) for p in (out.parent, out, job, job / 'request.json')):
        return   # 任务文件夹或请求是链接：别处的请求一个字都不读，什么都不写，领结果的一方会说转写进程没了
    try:   # 读请求之前：从结果文件夹的上一层到请求，每一层都不是链接、真实位置都还在里面
        convert._fenced(out.parent, job / 'request.json', out.parent)
        request = _load(job / 'request.json') or {}
        convert._fenced(Path(request.get('work') or out.parent), job, out.parent)
    except (convert.Refuse, TypeError):
        return   # 任务文件夹指到了别处：什么都不写，领结果的一方会说转写进程没了
    unsure, taken = job / 'uncertain.json', []

    def progress(at, total):
        _save(job / 'progress.json', dict(at=at, total=total))

    def prep(got):   # 软件自己在后台准备本机转写时的进度：给 material job 回话用
        _save(job / 'prepare.json', got)
    try:
        if not request.get('src'):
            raise RuntimeError('转写任务的请求文件读不出来')
        work = Path(request['work']).resolve()
        if not out.resolve().is_relative_to(work):   # 请求是成员写得到的文件：它自己的位置要在它说的工作目录里，要转的文件也只认工作目录里的真文件（和 material 文件 一样）
            raise RuntimeError('转写任务的位置不在它说的工作目录里')
        request['src'] = str(own_file(work, request['src'], out.parent))
        mode = request.get('mode') or hear.DEFAULT_MODE
        # 交给外面的转写命令的那一刻先记下「已经交出去」：之后不管怎么没的（出错、超时、进程被杀），下一次都不会悄悄再交一次。
        # 在这之前（还在准备本机转写、找来源）什么都没交出去，进程没了可以重来
        def handed():
            _room(out, work)   # 排队、准备工具、等用户答的工夫里情况可能变了：送出去以前再看一眼

            def mark():
                taken.append(_take_ticket(out.parent, out, request))   # 送录音只有这一道门：占不上就不送
                _save(unsure, dict(started=time.time(), mode=mode, sha=request.get('sha', ''), why='已经交给转写命令，还没有确定的结果',
                                   service=request.get('source'), staged=staged, old=before))   # 后三样：稿子写完了、没来得及记下就没了，照它们收回来
            if not request.get('resume_on_answer'):
                return mark()
            # 就算没认出还活着的旧进程，也只有当前登记的进程能送。换进程和记下外发用同一把锁。
            with _admit(job):
                current = _state(job) or {}
                if (current.get('pid') != os.getpid() or current.get('asked') != request['asked']
                        or unsure.exists() or (job / 'response.json').exists() or (job / HELD).exists()
                        or consent._stopped(work, request['seat'], request['asked'])):
                    raise consent.Unanswered(request['vendor'])
                mark()
        src = Path(request['src'])

        def verify(before=True):
            try:
                if fingerprint(own_file(work, str(src), out.parent)) == request.get('sha'):
                    return
            except (OSError, convert.Refuse):
                pass
            raise hear.Deaf('原片已更换或无法读取，没有保存这次转写。请核对原片。', pre_call=before)

        verify()
        if (done := _take_held_now(out, request)):   # 进程中途没了又被重新起来：转好的那份还在，不再转一遍
            _save(job / 'response.json', dict(text=done[0], code=done[1]))
            return
        if (why := _blocked(out.parent, out, request)):
            done = None if request.get('again') else _ready(out, request)
            _save(job / 'response.json', dict(text=done[0], code=done[1]) if done else dict(text=why, code=1))
            return
        _check_segments(out, _load(out / 'manifest.json') or {})
        before = request['old'] if isinstance(request.get('old'), dict) else _prints(out)
        staged = 'pending_' + secrets.token_hex(8)
        expected = request.get('source')
        got = hear.track_of(hear.transcribe(Path(request['src']), job, time.monotonic() + 3 * 3600, progress=progress, mode=mode, prep=prep, handed=handed, expected=expected or "", output=staged, verify=verify,
                                         cleared=lambda name, instead: consent.settled(name, work, request.get('seat', ''), instead, since=request.get('asked')),
                                         asking=json.dumps([str(work), request.get('seat', '')], ensure_ascii=False)), mode)
        held = dict(staged=staged, request={k: request.get(k, '') for k in ('shown', 'kind', 'sha', 'mode', 'filled')}, got=got, old=before)
        kept = True   # 花过钱的文字，哪怕下面这一句都记不下，也不清
        _save(job / HELD, held)   # 从这一刻起换得上换不上、进程在不在，下次都接着换，不重新转
        with contextlib.suppress(OSError):
            unsure.unlink(missing_ok=True)
        try:
            verify(False)
        except hear.Deaf:
            text, code = _held_text(work, out, held, '转写的时候原录音换过了，或者现在读不了，说不准这些字对应哪一份。',
                                    '要用这些字，先把转写时的那份录音放回原处，'), 1
        else:
            text, code = _swap_in(work, out, held)
        if code == 0 and request.get('notice') and got['source'].startswith(hear.DS_USED):   # 转得快、第一句回话就是结果时：花钱的事也要说在结果前面
            text = request['notice'] + '\n' + text
        with contextlib.suppress(OSError, convert.Refuse, TypeError, ValueError, KeyError, OverflowError):   # 记下这次转一秒录音用了几秒，下一次估得准一点
            spent, length = time.time() - float(request['started']), float(request.get('length') or 0)
            if length > 0 and request.get('source'):
                book = speeds(out.parent)
                book[request['source']] = ([r for r in book.get(request['source'], []) if isinstance(r, (int, float))] + [round(spent / length, 4)])[-10:]
                _put(convert._fenced(out.parent, out.parent / SPEED, out.parent), json.dumps(book, ensure_ascii=False))
    except consent.Unanswered:   # 等了一天用户也没答，或者等的时候用户按了停：什么都没送出去，收工。下次再要这份录音会接着问
        return
    except hear.Skipped as error:
        text, code = str(error), 0
        if error.unsent and taken:   # 要送第一片的时候用户改成了不发：一个字节都没送出去
            unsure.unlink(missing_ok=True)
            with contextlib.suppress(OSError, convert.Refuse):
                _give_back(out.parent, request, taken[0])
    except convert.Refuse as error:   # 送出去以前就知道放不下
        text, code = str(error.args[0]), 1
    except hear.Deaf as error:
        text, code = str(error.args[0]), 1
        if getattr(error, 'pre_call', False):   # 命令根本没起来：外面什么都没收到
            unsure.unlink(missing_ok=True)
            if taken:
                with contextlib.suppress(OSError, convert.Refuse):
                    _give_back(out.parent, request, taken[0])
        else:   # 跑过了：不管交出去那一刻有没有记下，现在一定记上
            _save(unsure, dict(_load(unsure) or dict(started=time.time(), mode=request.get('mode') or hear.DEFAULT_MODE, sha=request.get('sha', '')), why='转写命令跑了，但没有确定的结果'))
    except Exception as error:   # 什么错都要变成一句人话交回去，不能让 AI 一直等
        with contextlib.suppress(OSError, convert.Refuse):   # 原文留给用户看；它的位置是链接就不写
            _put(job / '转写出错的原文.txt', f'{type(error).__name__}: {error}')
        text, code = (f'转写出错了（{theirs(f"{type(error).__name__}: {error}")}）。这不表示听过了。'
                      f'原文存在这次任务文件夹里的 {job.name}/转写出错的原文.txt，请用户自己看。'), 1
    if 'staged' in locals() and 'kept' not in locals() and not unsure.is_file():   # 送出去过的，写回来的东西读不懂也留着
        for ext in ('.json', '.notes.json', '.txt', '.srt', '.vtt'):
            with contextlib.suppress(OSError, convert.Refuse):
                convert._fenced(work, job / (staged + ext), job).unlink(missing_ok=True)
    _save(job / 'response.json', dict(text=text, code=code))


def _save(path, data):
    _put(path, json.dumps(data, ensure_ascii=False))


FIX_HOW = ('写法：material fix 录音文件 错=对 [错=对 …]，例如 material fix 素材/录音.mp3 小名=小明 天器很好=天气很好。'
           '错的那一边照 01.md 里转写的原样写；中文按字找，英文按整词找，只在一句里面找。')


def fix(work, root, args):
    """material fix 录音 错=对 …：转写认错的字一次改掉。改 _job/transcript.json 里的字和逐词时间（第一次改之前原样留一份 transcript.orig.json），
    重出逐词时间.tsv、下刀点.tsv、重说.md、口播单子草稿.tsv，01.md 这些分段文件里照样替换。cut words 读逐词时间.tsv，出的字幕也就跟着对了。"""
    if len(args) < 2:
        return FIX_HOW, 1
    replace_all = '--all' in args[1:]
    pairs = []
    for given in args[1:]:
        if given == '--all':
            continue
        if any(c in given for c in '\r\n\t'):
            return FIX_HOW, 1
        wrong, sep, right = given.partition('=')
        if not sep or not hear._norm(wrong) or not hear._norm(right) or len(given) > 200:
            return f'「{given[:40]}」不是 错=对 的写法。{FIX_HOW}', 1
        pairs.append((wrong.strip(), right.strip()))
    if not pairs:
        return FIX_HOW, 1
    if len(pairs) > 50:
        return f'一次最多改 50 对。{FIX_HOW}', 1
    src = own_file(work, args[0], root)
    if not src.is_file():
        return f'找不到 {args[0]}。写这份录音在项目里的路径，就是转写时 material 后面写的那个。', 1
    _src, out = _result_folder(work, root, args[0])
    job = convert._fenced(work, out / '_job', out)
    if not job.is_dir():
        return f'{args[0]} 还没有带逐词时间的转写结果。先运行 material {args[0]}，转好了再 fix。', 1
    with _admit(job):   # 和换稿用同一把锁：改字和换上新稿不会同时动这份稿子
        return _fix(work, root, args, src, out, job, pairs, replace_all)


def _fix(work, root, args, src, out, job, pairs, replace_all):
    base = job / 'transcript'
    try:
        rows = json.loads((job / 'transcript.json').read_text(encoding='utf-8'))
        manifest = json.loads((out / 'manifest.json').read_text(encoding='utf-8'))
    except (OSError, ValueError, RecursionError):
        return f'{args[0]} 还没有带逐词时间的转写结果。先运行 material {args[0]}，转好了再 fix。', 1
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows) or not isinstance(manifest, dict):
        return f'{args[0]} 的转写结果读不出来，什么都没改。这件事告诉用户，要不要重转由用户定。', 1
    try:
        mine = [row for row in manifest['segments'] if _own_segment(out, row) and re.fullmatch(r'[0-9]+\.md', row['file'])]
        draft, ours = out / _draft_of(manifest), _ours(out, manifest)   # 改字以前比：手改过没有要拿原来的转写重排一份来比
        if any(convert.linked(path) for path in (draft, *(out / str(row.get('file')) for row in manifest['segments']))):
            raise convert.Refuse(convert.LINKED)
        edited = [name for name in (*(row['file'] for row in mine), draft.name) if (out / name).is_file() and name not in ours]
        undated = any(not row.get('digest') for row in mine)
        fixed, hits = hear.fix_rows(rows, pairs, replace_all=replace_all)
    except (ValueError, TypeError, KeyError) as error:
        return f'未修改。{theirs(error)}', 1
    if not any(where for _w, _r, where in hits):
        return '这几处在转写里一处都没找到，什么都没改。错的那一边照 01.md 里转写的原样写（同音的字也要写对是哪个）。', 1
    table = convert._fenced(work, out / '口播表.tsv', root)
    updated = None
    if table.is_file():
        try:
            original = table.read_bytes().decode('utf-8-sig')
            updated = sheet.fixed_captions(table, rows, fixed)
        except (sheet.Bad, UnicodeDecodeError, ValueError, StopIteration) as error:
            return f'口播表无法安全同步，未改转写。{theirs(error)}', 1
    if not (job / 'transcript.orig.json').exists():
        _put(job / 'transcript.orig.json', json.dumps(rows, ensure_ascii=False))
    if updated is not None:
        _save_table(work, root, table, original, updated)
    _put(job / 'transcript.json', json.dumps(fixed, ensure_ascii=False))
    shown = str(manifest.get('source') or src.relative_to(work).as_posix())
    extras = hear.word_extras(base, [])
    # 从校正后的整句重新折行，切口恰好落在姓名中间或分段之间也能同步。
    track = dict(mode=manifest.get('mode', 'timed'), has_ms=manifest.get('has_ms_timestamps', True),
                 granularity=manifest.get('timestamp_granularity', 'word'), via=manifest.get('command_source', ''),
                 own=manifest.get('command_is_own'), extras=extras)
    lines = [(r.get('start'), r.get('end'), r.get('text', '')) for r in fixed]
    pieces = hear.as_pieces(lines, track['has_ms'], track['granularity'] == 'segment')
    if not edited:   # 上面查过没人改过：老版没记指纹的先补上，换上新字以后 write 还要再核一次
        for row in mine:
            row['digest'] = fingerprint(out / row['file'])
        if draft.is_file():
            manifest['draft_digest'] = fingerprint(draft)
        _save(out / 'manifest.json', manifest)
        write(out, shown, manifest.get('kind', '录音'), pieces, manifest.get('not_covered', []), {}, work,
              source=manifest.get('made_by', ''), sha=manifest.get('fingerprint', ''), track=track)
        for key in ('draft', 'draft_digest', 'left'):
            manifest.pop(key, None)
        manifest.update(_load(out / 'manifest.json'))
        if undated:   # 升级以前转的没记指纹，说不准的不冒充成软件原样写的
            manifest.pop('draft_digest', None)
            [row.pop('digest', None) for row in manifest['segments']]
    else:
        def corrected(path):
            text = path.read_bytes().decode('utf-8')
            for wrong, right, where in hits:
                if where:
                    text = hear.correction(wrong).sub(lambda _: right, text)
            _put(path, text)
        for name in EXTRAS[:-1]:
            if name in extras:
                _put(out / name, extras[name])
        if draft.name in edited:
            corrected(draft)
        elif DRAFT in extras:
            _put(draft, extras[DRAFT].replace(hear.MEDIA, shown))
            if manifest.get('draft_digest'):
                manifest['draft_digest'] = fingerprint(draft)
        parts = segments([(w, t) for w, t in pieces if t and t.strip()])
        for i, row in enumerate(manifest['segments']):
            if row not in mine:
                continue
            path = out / row['file']
            if row['file'] in edited or len(parts) != len(manifest['segments']):
                corrected(path)
            else:
                where, text = parts[i]
                _put(path, _page(shown, i + 1, len(parts), where, track, text))
                row.update(where=where, chars=len(text))
            if row.get('digest') and row['file'] not in edited:
                row['digest'] = fingerprint(path)
    manifest['fixes'] = list(manifest.get('fixes') or []) + [f'{w}={r}' for w, r, where in hits if where]
    _put(out / 'manifest.json', json.dumps(manifest, ensure_ascii=False, indent=1))
    done = [f'「{w}」改成「{r}」{len(where)} 句（第 {"、".join(map(str, where[:12]))}{" 等" if len(where) > 12 else ""} 句）' for w, r, where in hits if where]
    miss = [f'「{w}」' for w, r, where in hits if not where]
    touched = {i - 1 for _w, _r, where in hits for i in where}
    slip = '\n'.join(f'{"、".join(was)}旁边说了「{word}」，可能是说错了当场改口，也可能是在回答，对着重说.md 最后一段定。改的只是文字，录音里说的没变：真说错了要剪掉，不是改字。'
                     for a, b, _f, _l, word in hear.slips(rows)
                     if (was := [f'第 {i + 1} 句（转写原来是「{rows[i].get("text", "")}」）' for i in range(a, b + 1) if i in touched]))
    folder = _rel(out, work)
    notice = '口播表中的对应字幕已同步。成片字幕尚未更新，是否用 material build 生成新字幕由用户定。\n' if updated is not None else ''
    return (notice + '改好了：' + '；'.join(done) + '。' + (f'没找到：{"、".join(miss)}（照 01.md 里的原样写）。' if miss else '')
            + f'\n{folder} 里的分段文字、逐词时间.tsv、重说.md、{_draft_of(manifest)} 都换好了，cut words 出的字幕会用改好的字；'
            '原来的转写留在 _job/transcript.orig.json。' + (f'\n{slip}' if slip else '')), 0


SHEET_HOW = ('写法：material sheet 录音文件 [--script 逐字稿] [--replace]；material build 口播表.tsv [--ep 集名 [--bed 铺底音效]] [--pause 0.2] [--chars 16]。'
             '先 sheet 出口播表，填好留、字幕、画面三格，build 出口播单子放上时间线，再 build --ep 集名 出字幕和画面单子。')


def _result_folder(work, root, target):
    src = own_file(work, target, root)
    if not src.is_file():
        raise sheet.Bad(f'找不到 {target}。写这份录音在项目里的路径，就是转写时 material 后面写的那个。')
    sha = fingerprint(src)
    out = convert._fenced(work, _recording(work, root, src, sha, 'timed'), root)
    if not any(t['out'] == out and t['text'] for t in _traces(root, sha, 'timed')):   # 录音挪过位置的，先把原来的稿子认过来
        if (kept := _kept_folder(work, root, src, sha, 'timed')):
            out = kept
        elif (legacy := _old_recording(work, root, src, 'timed')):
            raise Ask(legacy)
    return src, _whole(work, out)


def _reference(work, root, name):
    src = own_file(work, name, root)
    if not src.is_file() or src.suffix.lower() not in ('.docx', '.md', '.txt'):
        raise sheet.Bad('逐字稿写项目里的 docx、md 或 txt 文件，不用提纲。')
    pieces, _ = (convert.docx if src.suffix.lower() == '.docx' else convert.text_file)(src)
    return cover.spoken('\n'.join(t for _, t in pieces))   # 只留要念的字：YAML 头、注释、[画面] 这类标注行不算稿


def _match(work, root, table, folder):
    try:
        with table.open(encoding='utf-8-sig') as f:
            marker = next((line.strip() for line in (next(f, '') for _ in range(4)) if line.startswith('# 对稿编号 ')), '')
    except (OSError, UnicodeError):
        raise sheet.Bad('口播表读不出来，请用 UTF-8 保存。')
    if not marker:
        if (folder / '对稿.json').exists():
            raise sheet.Bad('口播表丢了对稿编号。用原开表命令加 --replace 恢复。')
        return None
    doc = own_file(work, _rel(folder / '对稿.json', work), root)
    try:
        if doc.stat().st_size > 1000000:
            raise ValueError
        raw = doc.read_text(encoding='utf-8')
        if marker != '# 对稿编号 ' + hashlib.sha256(raw.encode()).hexdigest():
            raise ValueError
        data = json.loads(raw)
        if not all(isinstance(data[k], str) and 0 < len(data[k]) <= 60000 for k in ('target', 'chosen')):
            raise ValueError
        if len(data['target'])*len(data['chosen']) > 32000000:
            raise ValueError
        return data['target'], data['chosen']
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        raise sheet.Bad('找不到这张表对应的对稿记录。用 material sheet 录音 --script 逐字稿 --replace 恢复。')


def compare_cmd(work, root, args):
    if len(args) != 2:
        return '写法：material compare 口播表.tsv 交付字幕.srt', 1
    table, sub = [own_file(work, a, root) for a in args]
    folder = sheet.home(work, root, table)
    ref = _match(work, root, table, folder) if folder else None
    if not ref:
        return '这张表没有对过稿。用 material sheet 录音 --script 逐字稿 出表。', 1
    if sub.suffix.lower() != '.srt' or not sub.is_file() or sub.stat().st_size > 4000000:
        return '写交付目录里的成稿 SRT 文件。', 1
    try:
        actual = collate.subtitles(sub.read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeError):
        return '成稿字幕读不出来，请用 UTF-8 保存。', 1
    error = collate.check(*ref, actual, '交付字幕', captions=True)
    if error:
        return error + '核对原词和口播表，修正后再出字幕。', 1
    issues = collate.describe(collate.differences(ref[0], actual))
    return (f'交付字幕没有新增差异。与原稿仍有 {len(issues)} 处用词差异或重复，短缺口见对稿.txt。'
            + ''.join(issues[:8])), 0


def _next_step(found, voice, script, rel):
    """范围不明时下一条能照抄的命令（只说「需要判断」时，模型不知道下一步，会自己去翻逐词时间）。范围定了回空。"""
    why = found.get('why')
    if why == 'part':
        a, b = found['section']
        return (f'下一步：这段录音本来就只录了文稿第 {a} 到第 {b} 句这一节，就直接 material build "{rel}"（表已按这一节选好）；'
                f'要对的是文稿别的一节，把那一节存成单独的文件，再 material sheet {voice} --script 那份文件 --replace。\n')
    if why == 'off':
        return f'下一步：对稿.tsv 里类别是「稿外」的就是稿外的话，表里已经标删；确认不要它们就直接 material build "{rel}"。\n'
    if why == 'none':
        return (f'下一步：先 material {script} 看转出的正文是不是这段录音念的。只念了其中一节，就把那一节存成 .creator/scratch/对稿_这一节.txt，'
                f'再 material sheet {voice} --script .creator/scratch/对稿_这一节.txt --replace；不是这段录音的稿，就不带稿出表：material sheet {voice} --replace。\n')
    return ''


def _publish_table(work, root, table, original, text, records=()):
    convert._fenced(work, table, root)
    with _admit(root):
        if convert.linked(table) or (table.read_bytes() if table.exists() else None) != original:
            raise sheet.Bad('口播表已被修改，请重读后再改。')
        try:
            _put(table, text, create=original is None)
        except FileExistsError:
            raise sheet.Bad('口播表已被修改，请重读后再改。') from None
        for path, data in records:
            _put(path, data)


def sheet_cmd(work, root, args):
    """material sheet 录音：在转写结果的文件夹里出 口播表.tsv（已经有了就不盖，除非 --replace）。"""
    names = [a for a in args if a != '--replace']
    script = None
    if '--script' in names and names.index('--script')+1 < len(names):
        k = names.index('--script')
        script, script_name = _reference(work, root, names[k+1]), names[k+1]
        del names[k:k+2]
    if len(names) != 1:
        return SHEET_HOW, 1
    _src, out = _result_folder(work, root, names[0])
    rows, shown, _seconds = sheet._rows(out)
    table = out / '口播表.tsv'
    convert._fenced(work, table, root)
    original = table.read_bytes() if table.exists() else None
    rel = _rel(table, work)
    found = None
    if script is not None:   # 对稿定位：文稿每句对应录音哪几秒、稿外和重说、没读的句子，写 对稿.tsv，回话开头三行摘要
        found = cover.locate(script, rows)
        comparison = [(convert._fenced(work, out / '对稿.tsv', root), '\n'.join(found['lines']) + '\n')] if found['lines'] else []
        where = (f'逐句对照在 {_rel(out / "对稿.tsv", work)}。' if found['lines'] else '')
        found['say'] = '\n'.join(found['summary']) + '\n' + where + '\n'
        found['next'] = _next_step(found, names[0], script_name, rel)
    if original is not None and '--replace' not in args and script is not None:
        for path, data in comparison:
            _put(path, data)
        return found['say'] + '已有口播表未覆盖。用原命令加 --replace 才会按这份稿选遍。', 1
    if original is not None and '--replace' not in args:
        return (f'口播表已经有了：{rel}。接着改它就行；要照转写重出一份（会盖掉你改过的）写 material sheet {names[0]} --replace。'), 0
    text = f'# 转写结果：{_rel(out, work)}\n' + sheet.make(rows)   # 表另存到别处时 build 照这一行找回转写结果
    if script is not None:
        try:
            text, target, chosen, report = collate.prepare(script, rows, text)
        except ValueError as exc:
            raise sheet.Bad(found['say'] + ('' if found.get('why') == 'none' else str(exc) + '\n') + _next_step(dict(found, why='none'), names[0], script_name, rel))
        meta = json.dumps(dict(target=target, chosen=chosen), ensure_ascii=False)
        record = convert._fenced(work, out / '对稿.json', root)
        review = convert._fenced(work, out / '对稿.txt', root)
        convert._fenced(work, table, root)
        _publish_table(work, root, table, original, '# 对稿编号 ' + hashlib.sha256(meta.encode()).hexdigest() + '\n' + text,
                       [(record, meta), (review, report), *comparison])
        return (found['say'] + found['next'] + f'已按逐字稿和转写选好保留段，口播表在 {rel}。{report.splitlines()[0]}'
                f'不要再整行选遍或另写脚本，直接运行 material build "{rel}"。'
                f'原话和文稿的差异见 {_rel(out / "对稿.txt", work)}。'
                f'交付前运行 material compare "{rel}" 交付字幕.srt。'), 0
    if (out / '对稿.json').exists():
        return '这份录音已按稿选遍。恢复时带上 --script 逐字稿 --replace，避免丢失对稿记录。', 1
    _publish_table(work, root, table, original, text)
    body = [l for l in text.splitlines() if l and not l.startswith('#')][1:]
    dropped = sum(1 for l in body if l.split('\t')[3] == '删')
    docs = sorted(p.relative_to(work).as_posix() for p in (work / '素材').glob('*') if p.suffix.lower() in ('.docx', '.txt', '.md') and p.is_file()) if (work / '素材').is_dir() else []
    hint = (f'素材里有 {"、".join(docs[:3])}：要是这段录音的逐字稿，改用 material sheet {names[0]} --script {docs[0]} --replace，'
            '软件会定死录音对应稿子哪几句、哪些是稿外的话和重说，不用自己估范围。\n') if docs else ''   # 常有没把文稿交给 --script 的
    return (f'口播表在 {rel}：一句一行，共 {len(body)} 句，照重说.md 先填了 {dropped} 句「删」。\n{hint}{sheet.HOW}\n'
            f'填好以后：material build {rel}（出口播单子）。'), 0


def time_cmd(work, root, args):
    """material time 文案 …：每句按每秒几个字算多长、起止、合计（timing.py）。"""
    opts, names, k = {'--section': '', '--rate': '3.6', '--gap': '0', '--range': '', '--out': ''}, [], 0
    while k < len(args):
        if args[k] in opts and k + 1 < len(args):
            opts[args[k]] = args[k + 1]
            k += 2
        elif args[k].startswith('--'):
            return f'不认识 {args[k]}。{timing.HOW}', 1
        else:
            names.append(args[k])
            k += 1
    if len(names) != 1:
        return timing.HOW, 1
    try:
        rate, gap = float(opts['--rate']), float(opts['--gap'])
        span = tuple(float(x) for x in opts['--range'].replace('，', ',').split(',')) if opts['--range'] else None
    except ValueError:
        return f'--rate、--gap 写数，--range 写两个秒数（75,85）。{timing.HOW}', 1
    # inf、nan 和负数都不是秒数（inf 进 timing 会抛 OverflowError，0,inf 会被当成一段放行）
    if span and (len(span) != 2 or not all(math.isfinite(x) and x >= 0 for x in span) or not span[0] <= span[1]):
        return f'--range 写两个不小于 0 的秒数，小的在前，比如 --range 75,85。{timing.HOW}', 1
    src = own_file(work, names[0], root)
    if not src.is_file():
        return f'找不到 {names[0]}。写文案在项目里的路径。', 1
    if src.suffix.lower() in ('.docx', '.doc', '.pdf'):
        return f'{names[0]} 不是纯文字：先 material {names[0]} 转成文字，再对转出来的 01.md 跑 material time。', 1
    try:
        text = src.read_bytes().decode('utf-8-sig')
    except (OSError, UnicodeDecodeError):
        return f'{names[0]} 读不出来（要存成 UTF-8 的文字）。', 1
    shown, tsv = timing.table(text, opts['--section'].strip(), rate, gap, span)
    if opts['--out']:
        out = own_file(work, opts['--out'], root)
        if out.suffix.lower() not in ('.tsv', '.txt'):
            return '--out 存成 .tsv（Tab 隔开的表）。', 1
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            _put(out, tsv, create=True)
        except FileExistsError:
            return '输出文件已存在，请换一个新文件名。', 1
        shown.append(f'全表存在 {_rel(out, work)}（句、字数、秒、起、止、话，Tab 隔开）。')
    return '\n'.join(shown), 0


def set_cmd(work, root, args):
    """material set 口播表.tsv 列 句=值 …：批量改口播表的几格，写回前照 build 的规矩把整张表核一遍，核不过一格都不改。"""
    fix = '--fix' in args
    args = [a for a in args if a != '--fix']
    if not args or args[0].startswith('--'):
        return sheet.SET_HOW, 1
    table = own_file(work, args[0], root)
    if not table.is_file():
        return f'找不到 {args[0]}。写口播表在项目里的路径（material sheet 回话里给的那个）。{sheet.SET_HOW}', 1
    changes, col, k, rest = [], None, 0, args[1:]
    while k < len(rest):
        a = rest[k]
        if a == '--from':
            if k + 1 >= len(rest) or not col:
                return f'--from 前面先写要改哪一列，后面写两列表的路径。{sheet.SET_HOW}', 1
            src = own_file(work, rest[k + 1], root)
            try:
                raw = src.read_bytes().decode('utf-8-sig')
            except (OSError, UnicodeDecodeError):
                return f'{rest[k + 1]} 读不出来（要存成 UTF-8 的文字表）。', 1
            for no, line in enumerate(raw.splitlines(), 1):
                cells = line.split('\t') if '\t' in line else line.split(',', 1)
                if not line.strip() or line.lstrip().startswith('#') or (no == 1 and not cells[0].strip()[:1].isdigit()):
                    continue
                if len(cells) < 2:
                    return f'{rest[k + 1]} 第 {no} 行要两列：句、值（Tab 或逗号隔开）。', 1
                changes.append((col, cells[0], cells[1]))
            k += 2
        elif a.startswith('--'):
            return f'不认识 {a}。{sheet.SET_HOW}', 1
        elif '=' in a and col:
            spec, _eq, value = a.partition('=')
            changes.append((col, spec, value))
            k += 1
        elif '=' not in a:
            if not sheet.SET_COLS.get(a.strip()):
                return f'「{a}」不是口播表能改的列（留、字幕、画面、音效、备注、起、止）；要改的格写成 句=值，比如 字幕 7="{a}"。', 1
            col = a
            k += 1
        else:
            return f'「{a}」前面先写要改哪一列（留、字幕、画面、音效、备注、起、止）。{sheet.SET_HOW}', 1
    if not changes and not fix:
        return f'没写要改什么。{sheet.SET_HOW}', 1
    old = table.read_bytes().decode('utf-8-sig')

    def words_of(n):   # 「拆」按逐词时间分字幕：从口播表开头写的转写结果里取这一句的字
        try:
            folder = sheet.home(work, root, table) or (table.parent if (table.parent / 'manifest.json').is_file() else None)
            rows = sheet._rows(folder)[0] if folder else []
            ws = rows[n - 1].get('words') or [] if 1 <= n <= len(rows) else []
            return [(float(w['s']), float(w['e']), str(w.get('w', ''))) for w in ws if isinstance(w, dict)]
        except (sheet.Bad, KeyError, TypeError, ValueError, OSError):
            return None
    new, said, changed = sheet.set_cells(old, changes, words_of)
    rel = _rel(table, work)
    if not changed and not fix:
        return f'{rel} 里这些格本来就是这样，没改。', 0
    error, new, fixed = _commit(work, root, table, old, new, fix)
    if error:
        return error, 1
    said += [f'--fix 照建议改了第 {lint.labels_of(new).get(p["line"], p["n"])} 句的{p["col"]}（{p["now"]} 改成 {p["fix"]}）' for p in fixed]
    if len(said) > 6:   # 一次改几十句时回话别刷屏
        said = said[:4] + [f'……一共 {len(said)} 处']
    if not changed and not fixed:
        return f'{rel} 照 build 的规矩核过了，没有要改的。', 0
    return (f'改好了 {rel}，{changed + len(fixed)} 格：' + '；'.join(said) + '。' + _lost(table) + f'\n接着 material build {rel}（口播放上时间线以后加 --ep 集名）。'), 0


def _lost(table):
    """所配句子全删后，图也随之移除。需要保留时显式配给仍保留的行。"""
    try:
        gone = spread.lost(sheet.read(table))
    except sheet.Bad:
        return ''
    if not gone:
        return ''
    return ('\n这几张图配的句子全删了，成片里看不到：' + '、'.join(f'第 {n} 句的 {pic}' for n, pic in gone[:8]) + ('……' if len(gone) > 8 else '')
            + '。要留这张图就写到后面留着的句子上（material set 表 画面 句=图），不要就不用管。')


def keep_cmd(work, root, args):
    """material keep 口播表.tsv或录音 --keep 秒段 | --drop 秒段 [--text 句=字幕 …] [--force 秒,秒]（keep.py）：照秒段定留删，写回前照 build 的规矩核一遍。"""
    opts, texts, names, k = {'--keep': None, '--drop': None, '--force': ''}, [], [], 0
    while k < len(args):
        a = args[k]
        if a in opts or a == '--text':
            if k + 1 >= len(args):
                return f'{a} 后面要写东西。{keep.HOW}', 1
            if a == '--text':
                texts.append(args[k + 1])
            else:
                opts[a] = args[k + 1]
            k += 2
        elif a.startswith('--'):
            return f'不认识 {a}。{keep.HOW}', 1
        else:
            names.append(a)
            k += 1
    if len(names) != 1 or (opts['--keep'] is None) == (opts['--drop'] is None):
        return keep.HOW, 1
    try:
        force = [float(x) for x in re.split(r'[,，\s]+', opts['--force']) if x]
    except ValueError:
        return f'--force 写秒数，几个用逗号隔开。{keep.HOW}', 1
    target = own_file(work, names[0], root)
    if target.suffix.lower() == '.tsv':
        table = target
        if not table.is_file():
            return f'找不到 {names[0]}。写口播表在项目里的路径（material sheet 回话里给的那个），或者写录音文件。{keep.HOW}', 1
        folder = sheet.home(work, root, table) or (table.parent if (table.parent / 'manifest.json').is_file() and table.parent.resolve().is_relative_to(root.resolve()) else None)
        if folder is None:
            return f'{names[0]} 不是 material sheet 出的口播表（第一行写着转写结果在哪）。{keep.HOW}', 1
    else:
        _src, folder = _result_folder(work, root, names[0])
        table = folder / '口播表.tsv'
        if not table.is_file():
            if (folder / '对稿.json').exists():
                return '这份录音按稿选过遍，口播表不见了：先用原来的 material sheet 录音 --script 逐字稿 --replace 恢复。', 1
            _publish_table(work, root, table, None, f'# 转写结果：{_rel(folder, work)}\n' + sheet.make(sheet._rows(folder)[0]))
    rows, _shown, seconds = sheet._rows(folder)
    spans, odd = keep.ranges(opts['--keep'] or opts['--drop'])
    old = table.read_bytes().decode('utf-8-sig')
    new, said, changed = keep.plan(old, rows, spans, force, drop=opts['--drop'] is not None)   # --drop 只删这几段，别的句子留删照旧
    for t in texts:   # --text 句=字幕：拆完以后再改，句号照拆完的写（7.2）
        spec, eq, value = t.partition('=')
        if not eq:
            return f'--text 写成 句=字幕，比如 --text 7="新的字幕"。{keep.HOW}', 1
        new = sheet.set_cells(new, [('字幕', spec, value)])[0]
    rel = _rel(table, work)
    error, new, _fixed = _commit(work, root, table, old, new)
    if error:
        return error, 1
    kept = sum(float(e['end']) - float(e['start']) for e in sheet.read(table) if e['keep'])
    out = [f'改好了 {rel}：照秒段定了留删，留下的句子原录音合计约 {kept:.1f} 秒。']
    parts = [f'{what} {len(v)} 句（第 {"、".join(v[:15])}{"……" if len(v) > 15 else ""} 句）' for what, v in
             (('改成留', changed['是']), ('改成删', changed['删']), ('拆成两截以上', changed['拆'])) if v]
    out.append('；'.join(parts) + '。' if parts else '每句的留删本来就是这样，没改。')
    if changed['字幕']:
        whole = changed['字幕']
        out.append(f'这几句的字幕改过，分不清哪些字该跟着删掉，整句字幕一个字没动，放在 {"、".join(whole[:15])}{"……" if len(whole) > 15 else ""}。'
                   f'请照留下的话核对，多出来的字用 material set {rel} 字幕 {whole[0]}="……" 改。')
    moved = [s for s in said if '吸到' in s]
    out.append(f'边界 {len(said)} 处，吸了词缝的 {len(moved)} 处' + ('：' + '；'.join(moved[:12]) + ('……' if len(moved) > 12 else '') if moved else '') + '。')
    if odd:
        out.append('照实说：' + '；'.join(odd[:8]) + '。')
    if _lost(table):
        out.append(_lost(table).strip())
    out.append(f'接着 material build {rel}（拆出来的写 7.1、7.2，要改字幕用 material set {rel} 字幕 7.2="……"）。')
    return '\n'.join(out), 0


def _commit(work, root, table, old, new, fix=False):
    """写回改好的口播表，照 build 的规矩整张核一遍（对过稿的再比一次稿）；核不过就不写回。交回 (要说的错或 None, 存下的全文, --fix 改了哪几条)。"""
    rel = _rel(table, work)
    problem, fixed = None, []
    try:   # 照 build 的规矩把整张表一次核全，所有毛病一起报（原来报一条停一条）
        folder = sheet.home(work, root, table) or (table.parent if (table.parent / 'manifest.json').is_file() and table.parent.resolve().is_relative_to(root.resolve()) else None)
        raw, shown = sheet._rows(folder)[:2] if folder else (None, '')
        checked, problems = lint.check(table, raw, text=new)
        if problems and fix:
            new, fixed = lint.apply(new, problems)
            checked, problems = lint.check(table, raw, text=new)
        if problems:
            problem = lint.report(problems, rel, new)
        elif any(line.startswith('# 对稿编号 ') for line in old.splitlines()[:4]):
            if not folder:
                raise sheet.Bad('表头缺少原转写位置。')
            ref = _match(work, root, table, folder)
            selected = sorted((e for e in checked if e['keep']), key=lambda e: (e['n'], e['start']))
            labels = lint.labels_of(new)
            gone = lint.explain(*ref, raw, checked, [(e['start'], e['end']) for e in selected], labels, rel, shown)
            if gone is None:
                gone = collate.check(*ref, collate.heard(raw, [(e['start'], e['end']) for e in selected]), '保留录音')
            gone = gone or lint.explain_subtitles(*ref, checked, labels, rel)
            if gone:
                return f'{gone}\n保留了原口播表，这次一格都没改。照上面的改法把这次要改的和补的写进同一条 material set 再运行；不要整行重选。', old, []
    except sheet.Bad as error:
        problem = str(error.args[0])   # 插件自己的话
    if problem:
        return f'改完的表 build 读不通，一格都没动。\n{problem}', old, []
    try:
        _save_table(work, root, table, old, new)
    except sheet.Bad as error:
        return str(error), old, []
    return None, new, fixed


def _save_table(work, root, table, old, new):
    convert._fenced(work, root).mkdir(parents=True, exist_ok=True)
    with _admit(root):
        if convert.linked(table) or table.read_bytes().decode('utf-8-sig') != old:
            raise sheet.Bad('口播表已被修改，请重读后再改。')
        _put(table, new)


def spread_cmd(work, root, args):
    """material spread 口播表.tsv 分格文件夹或分格清单.json：分格照读的顺序、按口播长短铺进画面格（见 spread.py）。写回前照 build 的规矩核一遍。"""
    opts, names, k = {'--skip': '', '--from': None, '--to': None}, [], 0
    replace = False
    while k < len(args):
        a = args[k]
        if a == '--replace':
            replace, k = True, k + 1
        elif a in opts:
            if k + 1 >= len(args):
                return f'{a} 后面要写东西。{spread.HOW}', 1
            opts[a], k = args[k + 1], k + 2
        elif a.startswith('--'):
            return f'不认识 {a}。{spread.HOW}', 1
        else:
            names.append(a)
            k += 1
    if len(names) != 2:
        return spread.HOW, 1
    bounds = []
    for key in ('--from', '--to'):
        try:
            bounds.append(None if opts[key] is None else int(opts[key]))
        except ValueError:
            return f'{key} 写句号（比如 12）。{spread.HOW}', 1
    table, src = own_file(work, names[0], root), own_file(work, names[1], root)
    if not table.is_file():
        return f'找不到 {names[0]}。写口播表在项目里的路径（material sheet 回话里给的那个）。{spread.HOW}', 1
    if not src.exists():
        return f'找不到 {names[1]}。写 panels split 出分格的那个文件夹（里面有分格清单.json）。{spread.HOW}', 1
    old = table.read_bytes().decode('utf-8-sig')
    rows = sheet.read(table, text=old)
    found, odd, missing = spread.panels_of(work, src)
    skip = {s.strip().removesuffix('.png') for s in re.split(r'[,，、]', opts['--skip']) if s.strip()}
    panels = [(rel, name) for rel, name in found if Path(rel).stem not in skip and Path(rel).stem not in odd]
    skipped = [f'{Path(rel).stem}（{odd[Path(rel).stem]}）' for rel, _n in found if Path(rel).stem in odd and Path(rel).stem not in skip]
    skipped += [f'{Path(rel).stem}（--skip）' for rel, _n in found if Path(rel).stem in skip]
    if not panels:
        return f'{names[1]} 里没有能铺的分格图。{spread.HOW}', 1
    changes, layout, kept = spread.plan(rows, panels, *bounds, replace=replace)
    extra = [name for _rel, name in panels[len(layout):]]
    rel = _rel(table, work)
    if changes:
        new, _said, _changed = sheet.set_cells(old, changes)
        sheet.read(table, text=new)
        _save_table(work, root, table, old, new)
    anchor = table.parent / '格号表.tsv'   # 每格配在哪几句的表，删句、换格时照它查
    _put(anchor, spread.anchors(sheet.read(table), layout, spread.pages_of(src)))
    return spread.words(rows, layout, kept, skipped, missing, extra, rel, _rel(anchor, work)), 0


def cross_takes(segs, rows, by, lab, start, end, moved):
    """口播单子里两遍录音各取了一半拼在一起：前一段只留了某一句的前半（这句后面那截删了或剪了句尾），后一段只留了另一句的后半
    （那句前面那截删了或剪了句首）。接点前后不是同一遍，常常没有停顿，听着磕绊或多出半个字。拿不准是不是有意的，只提示。
    比如前一句只留了开头两个字、后一句只留了后半句，接点前后零停顿，
    成片上听着像一句说错的话。回 [提示的话]。"""
    def sid(i):
        m = re.match(r'\d+', lab[i])
        return int(m.group()) if m else None

    def text(i):
        return str(rows[i].get('text') or '').strip().rstrip('，。！？、,.!?')[:12]
    out = []
    for k, ((_, b1, _, _), (a2, _, _, _)) in enumerate(zip(segs, segs[1:]), 1):
        if sid(b1) is None or sid(b1) == sid(a2):
            continue
        tail = ((b1 + 1 < len(rows) and sid(b1 + 1) == sid(b1) and not (by.get(b1 + 1) or {}).get('keep'))
                or (b1 in moved and end[b1] < float(rows[b1].get('end', end[b1])) - .05))
        head = ((a2 > 0 and sid(a2 - 1) == sid(a2) and not (by.get(a2 - 1) or {}).get('keep'))
                or (a2 in moved and start[a2] > float(rows[a2].get('start', start[a2])) + .05))
        if tail and head:
            lines = sorted(by[i]['line'] for i in by if sid(i) in (sid(b1), sid(a2)))
            out.append(f'提醒：第 {k}、{k + 1} 段是两遍录音各取一半拼的（第 {sid(b1)} 句前半接第 {sid(a2)} 句后半），先对照上下文和波形；'
                       f'不顺就整句只留一遍（表里第 {"、".join(map(str, lines))} 行）。')
    return out


def build_cmd(work, root, args, put_voice=None):
    """material build 口播表.tsv [--ep 集名]：照表出口播单子；带 --ep 时读时间线，出字幕.srt 和画面单子.tsv。"""
    opts, names, k = {'--put': None, '--ep': None, '--bed': None, '--pause': str(hear.PAUSE), '--chars': '16'}, [], 0
    fix = '--fix' in args
    args = [a for a in args if a != '--fix']
    while k < len(args):
        if args[k] in opts and k + 1 < len(args):
            opts[args[k]] = args[k + 1]
            k += 2
        elif args[k].startswith('--'):
            return f'不认识 {args[k]}。{SHEET_HOW}', 1
        else:
            names.append(args[k])
            k += 1
    try:
        pause, chars = float(opts['--pause']), int(opts['--chars'])
    except ValueError:
        return f'--pause 写秒数（比如 0.2），--chars 写一条字幕最多几个字（比如 16）。{SHEET_HOW}', 1
    if len(names) != 1 or not (math.isfinite(pause) and 0 <= pause <= 2) or not 4 <= chars <= 60:
        return SHEET_HOW, 1
    if opts['--bed'] and not opts['--ep']:
        return f'--bed 要和 --ep 集名 一起写：铺底照口播在时间线上的位置排。{SHEET_HOW}', 1
    table = own_file(work, names[0], root)
    folder = table.parent
    if table.is_file() and not (table.is_relative_to(root.resolve()) and (folder / 'manifest.json').is_file()):
        folder = sheet.home(work, root, table) or folder   # 表另存到了别处：照表头那一行找回转写结果
    if not table.is_file() or not folder.resolve().is_relative_to(root.resolve()) or not (folder / 'manifest.json').is_file():
        return f'{names[0]} 不是 material sheet 出的口播表（表里第一行写着转写结果在哪，或者放在转写结果的文件夹里）。{SHEET_HOW}', 1
    rows, shown, seconds = sheet._rows(folder)
    text0 = table.read_bytes().decode('utf-8-sig')
    entries, problems = lint.check(table, rows, text=text0)   # 格式和起止的规矩一次核全，不在第一条停
    fixed_say = ''
    if problems and fix:
        new, done = lint.apply(text0, problems)
        entries, problems = lint.check(table, rows, text=new)
        _save_table(work, root, table, text0, new)
        fixed_say = f'--fix 照建议改了 {len(done)} 格，已存回 {_rel(table, work)}。'
    if problems:
        return (fixed_say + '\n' if fixed_say else '') + lint.report(problems, _rel(table, work), table.read_bytes().decode('utf-8-sig')), 1
    listed = entries
    ref = _match(work, root, table, folder)
    original = rows
    bad = [e['line'] for e in entries if not 1 <= e['n'] <= len(rows)]
    if bad:
        return f'口播表第 {"、".join(map(str, bad))} 行的「句」超出了转写的句数，照原样留着那一格。', 1
    try:   # 同一句写了几行：照起止拆成几截（原来后一行悄悄盖掉前一行，丢了几段）
        rows, entries, lab = sheet.split_rows(rows, entries)
    except sheet.Bad as error:
        return str(error), 1
    by = {e['n'] - 1: e for e in entries}
    kept = {i for i, e in by.items() if e['keep']}
    stops = {i: e['stop'] for i, e in by.items() if e['keep'] and e['stop'] > 0}
    _g, _i, _n, _t, start, end = hear._finds(rows)
    moved = {}   # 口播表里改过起止的句子（剪掉句首、句尾的半截）
    for i, e in by.items():
        if abs(e['start'] - start[i]) > 1e-3 or abs(e['end'] - end[i]) > 1e-3:
            lo, hi = max(0, i - 2), min(len(rows) - 1, i + 2)   # 前后各两句以内（成员会把一句的止延到后两句里，原来只放宽一句，连撞两次）
            near = start[lo] - 0.5, end[hi] + 0.5
            if not (near[0] <= e['start'] < e['end'] <= near[1]):
                return (f'口播表第 {lab[i]} 句（表里第 {e["line"]} 行）的起止（{e["start"]:g} 到 {e["end"]:g}）跑出了这一句附近，只能在 {near[0]:.1f} 到 {near[1]:.1f} 秒之间改'
                        f'（这句和前后各两句）；要把更远的话接进来，就把那几句的「留」也写成「是」。'), 1
            spans_i = [w for k in range(lo, hi + 1) for w in sheet.word_spans(rows[k])]
            a, b = sheet.snap(e['start'], spans_i, 0), sheet.snap(e['end'], spans_i, 1)   # 改到字中间的吸到最近的词缝，免得切进字里
            if b <= a:
                return f'口播表第 {lab[i]} 句（表里第 {e["line"]} 行）的起止（{e["start"]:g} 到 {e["end"]:g}）吸到词缝以后一个字都不剩，改大一点。', 1
            moved[i] = (a, b)
            start[i], end[i] = a, b
    for i, label in enumerate(lab):
        if not label.isdigit():   # a hand-split row already carries the editor's intentional endpoints
            moved.setdefault(i, (start[i], end[i]))
    segs = sheet.segments(rows, kept, set(stops), pause, seconds, moved)
    waveform_note = ''
    if segs and shown:
        try:
            source = own_file(work, shown, root)
            levels = edges.read(source, min(seconds or math.inf, segs[-1][3] + .4))
            segs, waveform_note = edges.refine(levels, rows, segs, start, end, moved, seconds)
        except (convert.Refuse, ValueError, OSError, OverflowError, edges.subprocess.TimeoutExpired):
            waveform_note = '未能核对本地波形，按转写时间排。请用 look listen 复查接缝。\n'
    if ref:
        trel = _rel(table, work)
        labels = lint.labels_of(table.read_bytes().decode('utf-8-sig'))
        error = lint.explain(*ref, original, listed, [(a, b) for _, _, a, b in segs], labels, trel, shown)   # 漏、多说清在哪一句、怎么补
        if error is None:
            error = collate.check(*ref, collate.heard(original, [(a,b) for _,_,a,b in segs]), '保留录音')
        error = error or lint.explain_subtitles(*ref, listed, labels, trel)
        if error:
            return error + '\n照上面的改法改表再 build；不要只改字幕，也不要整行重选。', 1
    lines = ['# 口播单子（material build 照口播表排的）：放上用 cut add 集名 --rows 这个文件 --track 口播轨 --packed。',
             '素材\t从第几秒\t用几秒\t放在第几秒\t为什么']
    total = 0.0
    for a, b, inn, out_at in segs:
        if a in stops:
            lines.append(f'空\t\t{stops[a]:g}\t\t第 {lab[a]} 句前停 {stops[a]:g} 秒')
            total += stops[a]
        said = ''.join(by[i]['text'] for i in range(a, b + 1) if i in by and by[i]['keep'])[:30].replace('\t', ' ')
        lines.append(f'{shown}\t{inn:.3f}\t{out_at - inn:.3f}\t\t第 {lab[a]}' + (f' 到 {lab[b]}' if b > a else '') + f' 句：{said}')
        total += out_at - inn
    ep, target = opts['--ep'], opts['--put']
    if target is not None and (not ep or not target):
        return '首次放口播请写 material build 口播表.tsv --ep 集名 --put a1。', 1
    if ep:
        tracks = build_map.timeline(work, ep)
        problems = []
        if not shown or any(ch in shown for ch in '\t\r\n') or not own_file(work, shown, root).is_file():
            problems.append(f'未核，找不到录音「{shown}」。请恢复转写时的来源文件。')
        if not kept:
            problems.append('没有保留句，请把要用的句子标为「是」。')
        for i, text in enumerate(_t):
            if text and i not in by:
                problems.append(f'未核，表中缺第 {lab[i]} 句「{rows[i].get("text")}」，请补回该行，不用的句子标删。')
        prev = None
        for i in sorted(kept):
            # 和 sheet.segments 一样接受连着说的原始转写。手动重叠、整句被吞和倒序仍拒绝。
            if (prev is not None and start[i] < end[prev]-build_map.EPS
                    and not (i == prev+1 and prev not in moved and i not in moved
                             and start[prev] < start[i] and end[prev] < end[i])):
                problems.append(f'第 {by[i]["line"]} 行「{rows[i].get("text")}」与第 {by[prev]["line"]} 行重叠，起应不早于 {end[prev]:g} 秒。')
            if prev is None or end[i] > end[prev]:
                prev = i
        if problems:
            return '\n'.join(problems), 1
        if target:
            spans = build_map.packed(tracks, target, lines, work, shown)
    plan = folder / '口播单子.tsv'
    _put(plan, '\n'.join(lines) + '\n')
    drops = ['# 删句清单（material build 照口播表写的）：删掉的句子、剪掉半截的句子、前面留了停顿的句子。写剪辑说明的「口播删了哪些」照这份概括，不用另跑 cut words。',
             '句\t原录音起\t原录音止\t怎么处理\t原话']
    for i in sorted(by):   # 写剪辑说明时照做法跑 cut words --list，看到「切进词里」又自己写脚本量刀口
        e, said = by[i], str(rows[i].get('text', '')).replace('\t', ' ').replace('\n', ' ')
        if not e['keep']:
            how = '删' + (f'（{e["note"]}）' if e.get('note') else '')
        elif i in moved:
            cut_head, cut_tail = moved[i][0] - float(rows[i].get('start', 0)), float(rows[i].get('end', 0)) - moved[i][1]
            how = '、'.join(x for x in ((f'剪掉句首 {cut_head:.1f} 秒' if cut_head > 0.05 else ''), (f'剪掉句尾 {cut_tail:.1f} 秒' if cut_tail > 0.05 else '')) if x) or '改了起止'
        elif i in stops:
            how = f'前面停 {stops[i]:g} 秒'
        else:
            continue
        drops.append(f'{lab[i]}\t{float(rows[i].get("start", 0)):.3f}\t{float(rows[i].get("end", 0)):.3f}\t{how}\t{said}')
    dropped = folder / '删句清单.tsv'
    _put(dropped, '\n'.join(drops) + '\n')
    prel, trel = _rel(plan, work), _rel(table, work)
    cuts = sheet.inside(segs, rows)
    gone = len(by) - len(kept)
    if gone > len(kept):   # 删掉的比留下的还多，多半是表填错了：build 不能照做不吭声
        spoken = sum(max(0.0, end[i] - start[i]) for i in by)
        warn_more = (f'要留意：删掉的句子比留下的多（删 {gone} 句、留 {len(kept)} 句），留下的口播 {total:.0f} 秒，原录音说话部分约 {spoken:.0f} 秒。'
                     '多半删多了：对着 01.md 和 重说.md 核一遍，同一句说了几遍才删前几遍，只说了一遍的不删。\n')
    else:
        warn_more = ''
    try:
        spliced = cross_takes(segs, rows, by, lab, start, end, moved)
    except (KeyError, ValueError, TypeError, IndexError, AttributeError):   # 提示算不出不挡出单子
        spliced = []
    warn_more += waveform_note + ''.join(x + '\n' for x in spliced[:4])
    warn = ('' if not cuts else f'有 {len(cuts)} 处刀口落在字里（两句连着说、中间没停顿，剪开会吞一点字）：'
            + '、'.join(f'第 {k} 段{what}' for k, what, _w in cuts[:8]) + ('等' if len(cuts) > 8 else '')
            + '。要紧的话把那一句的起止往外改一点再 build；不用另外跑 cut words 查。\n')
    if not opts['--ep']:
        return (f'口播单子在 {prel}：{len(segs)} 段，合计 {total:.1f} 秒（留 {len(kept)} 句、删 {len(by) - len(kept)} 句、停顿 {len(stops)} 处）。'
                f'删了哪几句、剪掉哪些半截记在 {_rel(dropped, work)}，写剪辑说明照它。\n' + warn_more + warn +
                f'放上：cut add 集名 --rows {prel} --track 口播轨 --packed（口播轨上已经有东西就加 --replace）。'
                f'放好以后运行 material build {trel} --ep 集名，出字幕和画面单子。字幕和画面的时间照时间线现算，改过口播就再 build --ep。'), 0
    if not target:
        spans = sheet.timeline_map(work, ep, shown)
    records, errors, warnings = build_map.map_rows(rows, by, lab, start, end, spans)
    if waveform_note:
        warnings.append(waveform_note.strip())
    if ref:
        error = collate.check(*ref, collate.heard(original, [(a,b) for a,b,_,_ in spans]), '时间线口播')
        if error:
            errors.append(error)
    cues, shots, lost, last_end, booms, holes = [], [], [], 0.0, [], []
    pictures = {i: e['pic'] for i, e in by.items() if e['keep']}
    skipped = [str(lab[i]) for i, e in by.items() if not e['keep'] and e['pic']]
    if skipped:
        warnings.append(f'删句的配画已搁置（第 {"、".join(skipped[:8])} 句）。要继续用请填到对应的保留句。')
    captions = build_map.caption_groups(records)
    ordered = sorted(pictures, key=lambda i: records[i].get('成片', [float('inf')])[0])
    for i in ordered:
        e = by[i]
        ts, te = records[i].get("成片", (None, None))
        if ts is None or te is None or te <= ts:
            lost.append(lab[i])
            continue
        last_end = max(last_end, te)
        if e['stop'] > 0:   # 「停0.5」：口播在这句前空着，铺底也在这里静下来（不然成员要自己写脚本算这些空档）
            holes.append((max(0.0, ts - e['stop'] - hear.LEAD), ts, lab[i]))
        booms += [(name, shift, ts, lab[i], e['text']) for name, shift in sheet.sounds(e.get('sound', ''))]   # 音效照旧秒数摆，口播剪短 3 秒后没跟着挪
        if i in captions:
            cues.extend(build_map.timed_cues(captions[i], chars, warnings, errors))
        pic = pictures[i]
        if pic:
            name, bar, when = pic.partition('|')   # 图|原录音第几秒：这句说到一半时换图
            # A lead-in before the very first line can use its picture. Never advance a later
            # picture over an earlier retained line or override an explicitly timed change.
            at = 0.0 if not bar and i == ordered[0] and ts <= e['stop'] + .1 else ts
            if bar:
                try:
                    point = float(when)
                    mid = next((at + (point-a)/speed for a,b,at,speed in spans
                                if start[i] <= point < end[i] and a <= point < b), None)
                except ValueError:
                    mid = None
                if mid is None:
                    errors.append(f'表第 {e["line"]} 行「{pic}」切点不在保留范围，写 {name}|{start[i]:g} 或删去竖线和秒数。')
                else:
                    at = mid
            if not (shots and not bar and shots[-1][0] == name.strip()):   # 连着几句写同一张图是接着用，不算又用了一次
                shots.append((name.strip(), at, lab[i], e['text']))
    if shots and shots[0][1] > 0.1:
        warnings.append(f'首张配画按指定位置从 {shots[0][1]:.3f} 秒开始，请核对前面是否有原画。')
    srt = folder / '字幕.srt'
    count = len(cues)
    cues = sheet.tidy(cues)
    if len(cues) < count:
        errors.append(f'字幕缺口，{count-len(cues)} 条重叠或不足 0.05 秒，请合并短句。')
    if ref:
        cues = collate.join_short(cues, chars)
        error = collate.check(*ref, collate.norm(''.join(t for _,_,t in cues)), '成稿字幕', captions=True)
        if error:
            errors.append(error)

    missing, seen, reused, rows_out = [], {}, [], ['# 画面单子（material build 照口播表排的）：放上用 cut add 集名 --rows 这个文件 --track v1（不加 --packed）。',
                                                  '素材\t从第几秒\t用几秒\t放在第几秒\t为什么']
    # 每个画面放到下一个画面开始，最后一个放到放着的录音结束：录音在最后一个字后面还留着 0.15 秒，只放到最后一个字，片尾会黑一小截
    ends = [s[1] for s in shots[1:]] + [max([last_end, *(at + (b - a) / speed for a, b, at, speed in spans)])]
    used, files = set(), None
    planned_shots, picture_index = [], {}
    for k, (given, at, n, text) in enumerate(shots):
        name, inn = sheet.shot(given)
        rel = sheet.picture(work, name, index=picture_index)
        if rel is None:
            files = ([p for hits in picture_index.values() for p in hits] if picture_index else sheet.media_files(work)) if files is None else files
            have = sheet.near(files, name)   # 写了这一页没有的格时，一并列出这一页真有的格名，照着选就行
            missing.append(f'第 {n} 句的「{given}」' + (f'（这一页有 {"、".join(have)}）' if have else ''))
            continue
        used.add(rel)
        dur = ends[k] - at
        if k == len(shots) - 1 and Path(rel).suffix.lower() in sheet.VIDEO:   # 最后一张是视频：用不过它自己剩下的长度，不然 cut add 整张单子都不收
            left = (length_of(work / rel) or math.inf) - inn
            if 0.05 <= left < dur:
                warnings.insert(0, f'最后一张画面「{given}」只剩 {left:.2f} 秒，录音还有 {dur - left:.2f} 秒没有画面。后面接一张图或另一段，或者换一段够长的。')
                dur = left
        if dur < 0.05:
            errors.append(f'第 {n} 句「{given}」画面只有 {dur:g} 秒，请调整到至少 0.05 秒。')
            continue
        planned_shots.append((at, at + dur, rel, n))
        key = (rel, round(inn, 1))
        if key in seen:
            reused.append(f'{Path(rel).name}' + (f'@{inn:g}' if inn else '') + f'（第 {seen[key]}、{n} 句）')
        seen.setdefault(key, n)
        rows_out.append(f'{rel}\t{inn:.3f}\t{dur:.3f}\t{at:.3f}\t从第 {n} 句起：{text[:24]}'.replace('\r', ''))
    vis = folder / '画面单子.tsv'
    errors.extend('找不到的画面：' + item + '。请把画面格改成素材里的文件名。' for item in missing)
    cuts_actual = build_map.compare(records, tracks, rows, spans, errors, warnings)
    build_map.offsets(records, tracks, planned_shots, cues, warnings)
    if target and not errors:
        retry = f'material build "{trel}" --ep "{ep}"'
        if not put_voice:
            return f'未核，当前入口不能调用 cut。请运行 cut add "{ep}" --rows "{prel}" --packed，再运行 {retry}。', 1
        reply, code = put_voice(ep, prel)
        if code:
            return f'口播放置未完成，请先用 cut show "{ep}" 确认已放的段。\n{reply}', code
        # 重新读取 cut 实际写入的入点和速度，不用预排结果冒充成片。
        k = args.index('--put')
        try:
            msg, code = build_cmd(work, root, args[:k] + args[k+2:])
        except (sheet.Bad, convert.Refuse) as error:
            msg, code = str(error), 1
        left = ''.join('\n' + x for x in str(reply).splitlines() if '放了，紧接着的' in x or x.startswith('这样的一共'))   # cut 说的「前句放了、改口以后那句没放」（cut 的 slip_rows.note）：带出来，别吞掉
        return f'口播已放到 {target}。' + (f'重算未完成，修好再运行 {retry}。' if code else '') + left + '\n' + msg, code
    change = build_map.report(folder, ep, shown, records, errors, warnings, _put, cuts_actual)
    if errors:
        say = [f'未核，待确认明细见 {_rel(folder / "待确认.json", work)}。核对「留」和「字幕」两格，再运行 material build "{trel}" --ep "{ep}"。']
    else:
        say = [f'读了时间线/{ep}.json 上放着的口播，{len(cues)} 条字幕写进 {_rel(srt, work)}，{len(rows_out) - 2} 张画面写进 {_rel(vis, work)}；口播在时间线上到第 {last_end:.1f} 秒。']
    if lost:
        say.append(f'第 {"、".join(map(str, lost[:15]))} 句在时间线上没找到（口播单子没照这张表放，或者放完又改过），这几句没出字幕。先照口播单子重放（--replace），再 build。')
    if missing:
        say.append(f'找不到的画面：{"、".join(missing[:15])}。只写项目里真有的文件（素材/ 下面的），改好表再 build --ep。')
    if not shots:   # 画面格空着时提醒去表里填画面，免得按原录音秒数排画面、和剪完的口播错位
        say.append(f'口播表的画面格都空着，这次没有画面单子。要配图或电影片段，就在口播表里从哪句起换写在哪句的画面格（电影片段写 文件@从第几秒，'
                   f'比如 素材/片源/某集.mp4@665），再运行一次这一条，放在第几秒会换算成时间线上的；不要照原录音的秒数自己排画面，口播剪过，两边对不上。')
    if reused:
        say.append(f'用了两次的画面：{"、".join(reused[:10])}。')
    if missing or reused:   # 换哪张，直接给还没用上的：和用上的图在同一个文件夹里、表里还没写过的
        files = sheet.media_files(work) if files is None else files
        dirs = {Path(r).parent.as_posix() for r in used if Path(r).suffix.lower() in sheet.IMAGE}
        rels = [f.relative_to(work).as_posix() for f in files if f.suffix.lower() in sheet.IMAGE]
        spare = sorted(r for r in rels if Path(r).parent.as_posix() in dirs and r not in used)
        if spare:
            say.append(f'还没用上的图（{len(spare)} 张）：{"、".join(Path(r).stem for r in spare[:30])}' + ('……' if len(spare) > 30 else '') + '。')
    twins = [f'第 {k} 和 {k + 1} 条「{t[:12]}」' for k, ((_, _, t), (_, _, u)) in enumerate(zip(cues, cues[1:]), 1) if t.strip() and t.strip() == u.strip()]
    if twins:   # 成员自己写脚本找、删重复的字幕
        say.append(f'字幕里有挨着的两条一模一样：{"；".join(twins[:5])}。多半是同一句拆成几截时每截都写了整句字幕：去口播表把多出来的那截字幕改掉（material set 表 字幕 22.2="……"），再 build --ep。')
    if errors:
        return '\n'.join(['字幕或画面单子不全，时间线没动。先补齐下列缺项再用这张表生成单子。', *errors, *say[1:], say[0], *warnings]), 1
    _put(srt, ''.join(f'{n}\n{sheet.stamp(a)} --> {sheet.stamp(b)}\n{t}\n\n' for n, (a, b, t) in enumerate(cues, 1)))
    _put(vis, '\n'.join(rows_out) + '\n')
    sound_say = _sound_rows(work, folder, ep, booms) if booms else []
    if opts['--bed']:
        sound_say += _bed_rows(work, folder, ep, opts['--bed'], holes, last_end)
    pending = folder / '待确认.json'
    if pending.is_file() and not convert.linked(pending):
        _put(pending, json.dumps(dict(集=ep, 来源=shown, 待确认=[]), ensure_ascii=False))
    say.append(change + f'逐句见 {_rel(folder / "来源映射.json", work)}。')
    say.extend(spliced[:4])
    if warnings:
        say.extend(warnings[:5])
        if len(warnings) > 5:
            say.append(f'共 {len(warnings)} 项未核，逐项见来源映射.json。')
    say.append(f'放上：cut subs {ep} {_rel(srt, work)} --replace bold=true bg_alpha=0。')
    if len(rows_out) > 2:
        say.append(f'放画面用 cut add {ep} --rows {_rel(vis, work)} --track v1（画面轨上已经有东西就加 --replace）。')
    say += sound_say
    return '\n'.join(say), 0


def _bed_rows(work, folder, ep, bed, holes, last_end):
    """--bed 铺底音效：从 0 秒铺到口播结束，口播表里写了「停」的地方（跳脸前的蓄力静默）挖空，写 铺底单子.tsv。回要说的几句。"""
    rel = sheet.picture(work, bed, sheet.AUDIO)
    if rel is None:
        return [f'--bed 写的 {bed} 在项目里没找到（写 素材/ 下面真有的音效文件，比如先 sfx get sfx:drone-low --dur {math.ceil(last_end) + 2} 取的那份）。这次没出铺底单子。']
    length = sheet.seconds_of(work / rel)
    if length is not None and length + 0.05 < last_end:
        return [f'{rel} 只有 {length:.1f} 秒，口播到第 {last_end:.1f} 秒，铺不满。先 sfx get 那个编号 --dur {math.ceil(last_end) + 2} 现做一条够长的，--bed 写它。这次没出铺底单子。']
    pieces, at = [], 0.0
    for a, b, _n in sorted(holes):
        if a - at >= 0.3:
            pieces.append((at, a))
        at = max(at, b)
    if last_end - at >= 0.3:
        pieces.append((at, last_end))
    out = ['# 铺底单子（material build --bed 照口播表排的）：从 0 秒铺到口播结束，口播表写了「停」的地方静下来。放上用 cut add 集名 --rows 这个文件 --replace volume=音量。',
           '素材\t从第几秒\t用几秒\t放在第几秒\t轨\t为什么']
    out += [f'{rel}\t{a:.3f}\t{b - a:.3f}\t{a:.3f}\t铺底\t铺底' for a, b in pieces]
    path = folder / '铺底单子.tsv'
    _put(path, '\n'.join(out) + '\n')
    add = '' if '铺底' in sheet.track_names(work, ep) else f'先加轨：cut track {ep} add audio --name 铺底。'
    quiet = '、'.join(f'第 {a:.1f} 到 {b:.1f} 秒（第 {n} 句前）' for a, b, n in sorted(holes)[:12])
    return [f'铺底分成 {len(pieces)} 段写进 {_rel(path, work)}，从 0 秒铺到第 {last_end:.1f} 秒' + (f'，静下来的地方：{quiet}' if quiet else '，口播表里没写「停」，一整条铺满') + '。'
            f'{add}放上：cut add {ep} --rows {_rel(path, work)} --replace volume=取音效时回话给的音量。口播改过、重放过，再 build --ep --bed 一次照这条重放。']


def _sound_rows(work, folder, ep, booms):
    """口播表「音效」格 → 音效单子.tsv：每个音效放在那句开口的时间线秒数（加上 @ 写的早晚），叠在一起的分到 音效1、音效2…几条轨。回要说的几句。"""
    rows, bad, need = [], [], []
    for name, shift, ts, n, text in booms:
        if shift is None:
            bad.append(f'第 {n} 句的「{name}」')
            continue
        if name.startswith('sfx:'):
            sid = name[4:]
            rel = f'素材/音效/sfx_{sid}.wav' if re.fullmatch(r'[a-z0-9-]+(_[0-9.]+s)?', sid) else None   # sfx:drone-low_300s 指 --dur 现做的那份
            if rel is None:
                bad.append(f'第 {n} 句的「{name}」')
                continue
            if sheet.picture(work, rel, sheet.AUDIO) is None:
                folder_ = work / '素材' / '音效'   # 心跳、铺底这类用 --dur 现做的，文件名带秒数：sfx_heartbeat_10s.wav
                made = sorted(f.name for f in folder_.glob(f'sfx_{sid}_*s.wav') if not f.is_symlink() and f.is_file() and re.fullmatch(rf'sfx_{re.escape(sid)}_[0-9.]+s\.wav', f.name)) \
                    if folder_.is_dir() and not sheet._linked(work, '素材/音效') else []
                if len(made) != 1:
                    (need if not made else bad).append(name if not made else f'第 {n} 句的「{name}」（有好几份：{"、".join(made[:4])}，写文件名）')
                    continue
                rel = f'素材/音效/{made[0]}'
        else:
            rel = sheet.picture(work, name, sheet.AUDIO)
            if rel is None:
                bad.append(f'第 {n} 句的「{name}」')
                continue
        dur = sheet.seconds_of(work / rel)
        rows.append((max(0.0, ts + shift), dur, rel, n, text))
    rows.sort(key=lambda r: r[0])
    lane = sheet.lanes([(at, dur or 2.0) for at, dur, *_ in rows])
    out = ['# 音效单子（material build 照口播表的「音效」格排的，秒数是时间线上的）：放上用 cut add 集名 --rows 这个文件 --replace，不加 --track，轨写在每行里。',
           '素材\t从第几秒\t用几秒\t放在第几秒\t轨\t为什么']
    for (at, dur, rel, n, text), k in zip(rows, lane):
        out.append(f'{rel}\t0.000\t{"" if dur is None else f"{dur:.3f}"}\t{at:.3f}\t音效{k}\t第 {n} 句：{text[:20]}'.replace('\r', ''))
    say = []
    if need:
        say.append(f'口播表里写的音效还没取：{"、".join(dict.fromkeys(need))}。先运行 sfx get {" ".join(dict.fromkeys(need))}（不用写 --at），再运行一次这一条。')
    if bad:
        say.append(f'音效那一格认不出：{"、".join(bad[:10])}。写自带音效的编号（sfx:stinger），或 素材/ 下面真有的音效文件；早晚写 @-0.5 这样的秒数。')
    if rows:
        sheet_path = folder / '音效单子.tsv'
        _put(sheet_path, '\n'.join(out) + '\n')
        have = sheet.track_names(work, ep)
        add = [f'音效{k}' for k in range(1, max(lane) + 1) if f'音效{k}' not in have]
        first = '先加轨：' + '；'.join(f'cut track {ep} add audio --name {t}' for t in add) + '。' if add else ''
        say.append(f'{len(rows)} 个音效写进 {_rel(sheet_path, work)}，按口播在时间线上的位置排好，叠在一起的分在 {max(lane)} 条轨上。{first}'
                   f'放上：cut add {ep} --rows {_rel(sheet_path, work)} --replace。以后改了口播、重放过，再 build --ep 一次，照这条命令重放，音效就跟着口播挪。')
    return say


def _put(path, text, *, create=False):
    """整个写好再换上：读的一方要么读到旧的，要么读到完整的新的。目标或它所在的文件夹是链接就不写。"""
    if convert.linked(path) or convert.linked(path.parent):
        raise convert.Refuse(convert.LINKED)
    temp = path.with_name(f'{path.name}.{secrets.token_hex(6)}.part')   # 随机名字、当场新建：事先放在那里的同名文件或链接不会被写穿
    with pin_dir(path.parent):   # 新建到换上这段时间文件夹攥在手里，换不成别的文件夹
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_BINARY', 0), 0o600)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(text.encode('utf-8'))
            if convert.linked(path.parent) or convert.linked(path):   # 写的工夫文件夹被换成了链接：不换上
                raise convert.Refuse(convert.LINKED)
            for pause in (0.05, 0.2, 0.5, 0):   # Windows 上有人正读着时换不上，等一下再换
                try:
                    if create:
                        if os.name == 'nt':
                            return temp.rename(path)
                        try:
                            os.link(temp, path)
                        except FileExistsError:
                            raise
                        except OSError:   # 苹果上 exFAT 的移动硬盘、网络盘做不了硬链接：先占住名字，再把写好的换上去
                            if sys.platform != 'darwin':
                                raise
                            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
                            return temp.replace(path)
                        return temp.unlink()
                    return temp.replace(path)
                except PermissionError:
                    if not pause:
                        raise
                    time.sleep(pause)
        except BaseException:
            temp.unlink(missing_ok=True)
            raise


def _state(job):
    """这次转写的请求（不变）加上进程的身份（另一个文件）；没有请求就是 None。"""
    request = _load(job / 'request.json')
    return dict(request, **(_load(job / 'process.json') or {})) if request else None


@contextlib.contextmanager
def _admit(job, wait=30.0):
    """同一个任务文件夹的准入锁，由系统持有：进程死了锁就放开。锁文件是链接就不打开。"""
    if convert.linked(job / 'admit.lock') or convert.linked(job):
        raise convert.Refuse(convert.LINKED)
    with open(job / 'admit.lock', 'a+b') as f:
        end = time.monotonic() + wait
        while True:
            try:
                if sys.platform == 'win32':
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise
                time.sleep(0.05)
        try:
            yield
        finally:
            if sys.platform == 'win32':
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f, fcntl.LOCK_UN)


def _load(path):
    if convert.linked(path):   # 指到别处的记录读的是别人的文件
        return None
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _born(pid):
    """进程的创建时间，用来防进程号被别人复用。只查询，不发信号。"""
    if sys.platform == 'darwin':
        from .macproc import born
        return born(pid)
    if sys.platform != 'win32':
        return None
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL('kernel32', use_last_error=True)
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    handle = k.OpenProcess(0x1000, False, pid)   # 只要查询权限
    if not handle:
        return None
    try:
        stamps = [wintypes.FILETIME() for _ in range(4)]
        code = wintypes.DWORD()
        k.GetExitCodeProcess(handle, ctypes.byref(code))
        if code.value != 259 or not k.GetProcessTimes(handle, *(ctypes.byref(s) for s in stamps)):
            return None
        return (stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime
    finally:
        k.CloseHandle(handle)


def _alive(request):
    pid = request.get('pid')
    if not pid:
        return False
    if sys.platform in ('win32', 'darwin'):   # 只问进程号在不在的话，已经退出、没收尸的也算在，等的人会一直等
        return request.get('born') is not None and _born(pid) == request['born']
    try:
        import os
        os.kill(pid, 0)
        return True
    except OSError:
        return False
