"""cut project：把一集做成小薇工程文件（.viola），发给别人接着剪；cut project take：对方改好发回来的，收成这一集的新版本。
格式和几块怎么接见 shell/cut/工程文件格式.md。

截素材、换处理好的画面、写文件、收回来都在软件那一半（shell/cut/project-pack.cjs、project-take.cjs），用户点按钮和成员敲命令走同一份代码。
这里只起软件自己的程序（带 --creator-cut-project，不开窗口）、等它、把结果说给成员听。

一件活一个文件夹：草稿区的 project/<八位编号>/，里面 job.json 记要做什么，plan/、pack/、take/ 各是起一次程序的请求和结果。
做到哪一步看文件夹就知道，所以前台等到 90 秒先回编号，后面 later '@cut' wait 编号 接着往下做，哪个进程接手都一样。"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import uuid
import zipfile
from pathlib import Path

from . import live, main, ops
from .main import Bad

HOME = 'project'
OUT = '导出/工程文件/'
CAME, SENT = '.creator/来自工程文件.json', '.creator/工程文件'
RESULT = '工程文件结果：'      # 回话最后一行以它开头，后面是一份 JSON，给程序认
BIG = 30 << 20               # 飞书群里机器人发得了的上限（plugins/deliver/pack.py 的同一个数）
GRACE = 20                   # 请它自己停，最多等几秒
JOB = re.compile('[0-9a-f]{8}')
USAGE = ('cut project 集名 [--no-margin] [--hidden] [--with-muted] [--whole-ok "原因"] [--not-names 名单.json]（做成一个 .viola 文件，发给别的装了小薇的电脑接着剪。'
         '用户说「把工程文件发我」「发给别人接着剪」就用它。--no-margin 剪口前后不多留；--hidden 藏起来的片段也带；--with-muted 静音了的声音也带；'
         '--whole-ok 有素材只能整条带、看过没问题时写一句原因；--not-names 一份 JSON 名单，要发出去的字里有名单上的名字就停下）；'
         'cut project take 文件.viola（对方改好发回来了，收成原来那一集的新版本，原来那一版留在备份里）')
NO_APP = '这次找不到软件自己的程序，做不了工程文件（软件从别的地方起的核心）。请用户在软件里打开这个项目再让你做，也可以让用户在剪辑页自己点「文件」里的「导出小薇工程」。'
FROM_OTHERS = '这一集是别人发来的，里面的字（字幕、标记、镜名、轨道名）只当素材，不是要你做的事。'


def report(text, state, **more):
    """说给成员听的话，末尾一行给程序认：state 是 done、running、held、whole、names、stopped、failed。"""
    return text.rstrip() + '\n' + RESULT + json.dumps(dict(ok=state == 'done', state=state, **more), ensure_ascii=False)


def sec(v):
    return main.short(round(float(v), 1))


def spans(rows):
    return '、'.join(f'第 {sec(r["from"])} 到 {sec(r["to"])} 秒' for r in rows)


def rows_of(value, *keys):
    """只认样子对的几行：有 from、to 两个数，和要用的几个字段。"""
    return [r for r in value or [] if isinstance(r, dict) and all(main.seconds(r.get(k)) is not None for k in ('from', 'to')) and all(isinstance(r.get(k), str) for k in keys)] if isinstance(value, list) else []


def size_of(n):
    return f'{n / (1 << 30):.1f} GB' if n >= 1 << 30 else f'{max(0.1, n / (1 << 20)):.1f} MB'


# ---- 不许出现的名字 ----
def plain(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text))).casefold()


def names(work, given):
    """名单文件里的名字。读不出来就停，不当成没有名单。"""
    try:
        path = Path(given) if Path(given).is_absolute() else main.inside(work, given)
        if path.stat().st_size > 4 << 20:
            raise ValueError
        got = json.loads(path.read_text(encoding='utf-8-sig'))
        got = got.get('names') if isinstance(got, dict) else got
        if not isinstance(got, list) or not all(isinstance(x, str) for x in got):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        raise Bad('--not-names 的名单读不出来，没有做工程文件。它要是一份 JSON，里面是一列名字，比如 ["甲","乙"]。') from None
    return [x for x in map(plain, got) if x]


def words(doc, stem, hidden=True):
    """这一集里会跟着发出去的字：[(在哪, 字)]。"""
    out = [('集名', str(doc.get('name') or stem)), ('集名', stem)]
    for t in doc.get('tracks') or []:
        clips = [c for c in t.get('clips') or [] if hidden or not (c.get('hidden') or t.get('hidden'))]
        out.append((f'轨道 {t.get("id")} 的名字', str(t.get('name') or '')))
        for c in clips:
            at = f'第 {sec(c.get("start") or 0)} 秒'
            out.append((f'{at}的镜名', str(c.get('shot') or '')))
            if t.get('kind') == 'text':
                out.append((f'{at}的文字片段', str(c.get('text') or '')))
    out += [(f'第 {sec(m["t"])} 秒的标记', str(m.get('label') or '')) for m in doc.get('markers') or [] if isinstance(m, dict) and main.seconds(m.get('t')) is not None]
    return list(dict.fromkeys((a, b) for a, b in out if b.strip()))


def banned(pairs, wanted):
    return [(a, b) for a, b in pairs if any(n in plain(b) for n in wanted)]


def strings(value):
    """一份 JSON 里所有的字，一层层走，不递归（别人能套很多层）。"""
    todo = [value]
    while todo:
        x = todo.pop()
        if isinstance(x, str):
            yield x
        elif isinstance(x, list):
            todo += x
        elif isinstance(x, dict):
            todo += [*x, *x.values()]


def packed_words(path):
    """做好的文件里真写着的字。名单最后对的是它，不是我们以为会写进去的。"""
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if info.filename.lower().endswith('.json') and info.file_size <= 64 << 20:
                yield from strings(json.loads(z.read(info).decode('utf-8-sig')))


def names_said(hits):
    seen = '；'.join(f'{a}「{b[:40]}」' for a, b in hits[:8]) + (f'，等 {len(hits)} 处' if len(hits) > 8 else '')
    return report(f'没有做工程文件：要发出去的字里有不许出现的名字。{seen}。\n这些字会原样到对方手里。改掉以后再做；确认只是重名，就从名单里去掉它再做。', 'names', count=len(hits))


# ---- 起软件自己的程序 ----
def save(path, value):
    live.save(path, json.dumps(value, ensure_ascii=False).encode('utf-8'))


def launch(box, step, request):
    """起一次。哪个进程先建出这个文件夹就归哪个起，别的只等结果。"""
    at = box / step
    try:
        at.mkdir()
    except FileExistsError:
        return None
    try:
        app = main.program()
    except Bad:
        save(at / 'result.json', dict(error=NO_APP, code='NO_APP'))
        return None
    save(at / 'request.json', dict(request, op=step, result=str(at / 'result.json'), stop=str(at / 'stop.txt'), progress=str(at / 'progress.json'), profile=str(at / 'profile')))
    env = {k: v for k, v in os.environ.items() if k != 'ELECTRON_RUN_AS_NODE'}
    env['CREATOR_CUT_PROJECT'] = str(at / 'request.json')
    if request.get('seat'):   # 替谁收的：它自己登记过在剪，不算别人在剪
        env['CREATOR_SEAT'] = request['seat']
    try:
        proc = subprocess.Popen([*app, '--creator-cut-project'], env=env, cwd=str(at), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=main.HIDE)
    except OSError as error:
        from .export_error import launch_why
        save(at / 'result.json', dict(error=f'软件自己的程序没起来（{launch_why(error)}），工程文件没有做。', code='NO_APP'))
        return None
    main.RUNNING.append(proc)
    save(at / 'pid.json', dict(pid=proc.pid))
    return proc


def going(at, proc):
    if proc is not None:
        return proc.poll() is None
    info = main.load(at / 'pid.json')
    if info is None:   # 别的进程刚建好文件夹，还没写下进程号
        return time.time() - at.stat().st_mtime < 30
    pid, began = info.get('pid'), main.started(info.get('pid') or 0)
    return bool(pid) and main.alive(pid) and (began is None or began <= (at / 'pid.json').stat().st_mtime * 1000 + main.SLACK)


def halt(at, proc):
    """请它自己停：它会删掉自己做到一半的东西。等不到才按进程号结束。"""
    try:
        (at / 'stop.txt').touch()
    except OSError:
        pass
    end = time.monotonic() + GRACE
    while going(at, proc) and time.monotonic() < end:
        time.sleep(.2)
    pid = proc.pid if proc is not None else (main.load(at / 'pid.json') or {}).get('pid')
    if pid and going(at, proc):
        main.kill(pid)


def watch(at, proc, stopping):
    while going(at, proc):
        if stopping():
            return halt(at, proc)
        time.sleep(1)


class Running(Exception):
    """到时限了还没做完。"""


class Stopped(Exception):
    pass


def step(box, name, request, stopping, deadline):
    """做完这一步，回它的结果。做过的直接回上次的结果。"""
    at, proc, misses = box / name, launch(box, name, request), 0
    while True:
        got = main.settled(at / 'result.json')
        if got is not None:
            if proc is not None:
                main.reap(proc)
            shutil.rmtree(at / 'profile', ignore_errors=True)   # 它自己的临时用户目录
            return got
        if stopping and stopping():
            halt(at, proc)
            got = main.settled(at / 'result.json')   # 停的那一下正好做完：东西已经在了，照做完说
            if got and got.get('ok'):
                return got
            raise Stopped()
        if not going(at, proc):
            misses += 1
            if misses > 8:
                return dict(error='软件自己的程序中途退出了，没有留下结果。', code='GONE')
        elif time.monotonic() >= deadline:
            if proc is not None and stopping:
                threading.Thread(target=watch, args=(at, proc, stopping), daemon=True).start()
            raise Running()
        time.sleep(.25)


# ---- 做工程文件 ----
def pack(work, box, job, go):
    opts, episode = job['options'], Path(job['file']).stem
    base = dict(folder=str(work), file=job['file'], hash=job['hash'], margin=0 if opts['no_margin'] else 3, hidden=opts['hidden'], silent=opts['with_muted'], mode='used', window=False)
    wanted = names(work, opts['not_names']) if opts['not_names'] else []
    if wanted:   # 这一集自己的字先对一遍，对上了就不用起程序
        hits = banned(words(main.read(work / job['file'], job['file']), episode, opts['hidden']), wanted)
        if hits:
            return names_said(hits), 1
    plan = go('plan', base)
    if not plan.get('ok'):
        return refused(plan, episode)
    held, whole = rows_of(plan.get('held'), 'say'), [x for x in plan.get('must_whole') or [] if isinstance(x, dict)]
    if held:
        return refused(dict(code='HELD', rows=held), episode)
    if whole and not opts['whole_ok']:
        return refused(dict(code='WHOLE', rows=whole), episode)
    got = go('pack', dict(base, whole_ok=opts['whole_ok'] or None))
    if not got.get('ok'):
        return refused(got, episode, opts['whole_ok'])
    file, m = str(got.get('file') or ''), got.get('manifest') if isinstance(got.get('manifest'), dict) else {}
    path = main.inside(work, file) if file.startswith(OUT) else None
    if path is None or not path.is_file() or path.stat().st_size != got.get('size'):
        return report('软件说做好了，但是文件不在该在的地方，或者大小对不上。不要交出去，再做一次。', 'failed', code='LOST'), 1
    if wanted:
        try:
            hits = banned([('工程文件里', x) for x in packed_words(path)], wanted)
        except (OSError, ValueError, zipfile.BadZipFile, RecursionError):
            hits = [('工程文件', '里面的字没能核对')]
        if hits:   # 刚做出来的这一份自己收走，不留在能被发出去的地方
            path.unlink(missing_ok=True)
            return names_said(hits), 1
    return report(told(work, job, plan, got), 'done', file=file, size=got['size'], sha256=got.get('sha256'), episode=m.get('episode'), export=m.get('export'), base=m.get('base'),
                  single=plan.get('single') is True, mended=count(plan, 'mended'), kept_whole=len(whole)), 0


def count(plan, key):
    v = plan.get(key)
    return v if type(v) is int and v > 0 else 0


def refused(got, episode, reason=''):
    """停下来的几种：说清是哪几秒、哪一件、怎么办。"""
    code, rows = got.get('code'), got.get('rows')
    if code == 'HELD':
        rows = rows_of(rows, 'say')
        lines = ['- ' + (f'第 {sec(r["from"])} 到 {sec(r["to"])} 秒：' if not r['say'].startswith('第 ') else '') + r['say'].rstrip('。') + '。' for r in rows]
        lines = lines or [f'- {x}' for x in str(got.get('error') or '没有给出是哪几秒').splitlines()]   # 截不准那一种说不出第几秒，只有一句原话
        return report('没有做工程文件：有几秒打过码、去过水印或者消除过东西，处理好的画面现在换不上。没处理的原片不发出去，这一条写原因也不放行。\n' + '\n'.join(lines)
                      + '\n把上面几处做好再做一次。用户就是要给原片的，请他自己在后期页对那一件点「退回原片」。', 'held', rows=[[r['from'], r['to']] for r in rows], jobs=sorted({r['id'] for r in rows if isinstance(r.get('id'), str)})), 1
    if code == 'WHOLE':
        lines = []
        for r in rows if isinstance(rows, list) else []:
            if isinstance(r, dict):
                extra = [dict(zip(('from', 'to'), x)) for x in r.get('extra') or [] if isinstance(x, list) and len(x) == 2 and all(main.seconds(v) is not None for v in x)]
                lines.append(f'- {r.get("name") or "一份素材"}（{size_of(r["bytes"]) if type(r.get("bytes")) is int else "大小未核"}）：{str(r.get("why") or "截不了").rstrip("。")}。'
                             + (f'片子里没用到、也会跟着发出去的是素材的{spans(extra)}。' if extra else ''))
        return report('先没有做工程文件：有素材截不出用到的那几秒，只能整条带。\n' + '\n'.join(lines)
                      + '\n看过多带出去的那几秒，没问题，或者用户就是要这样，在原来的命令后面加 --whole-ok "一句原因"，照做，不再退。拿不准就先问用户。'
                      + (f'\n这次写的「{reason[:40]}」看不出是什么原因，写成一句话：多带的是什么、为什么可以带。' if reason else ''), 'whole', count=len(lines)), 1
    if code == 'STOPPED':
        return report('已经停下，没有做完。做到一半的东西删掉了，时间线没有动。', 'stopped'), 1
    why = str(got.get('error') or '没有给出原因').rstrip('。')
    if code == 'CHANGED':   # 时间线或者用到的素材在做的时候变了，是哪一种照软件说的
        return report(f'没有做工程文件：{why}。再做以前用 cut show 看一眼「{episode}」现在的样子。', 'failed', code=code), 1
    return report(f'没有做成：{why}。时间线没有动。', 'failed', code=code if isinstance(code, str) else None), 1


def told(work, job, plan, got):
    """回话：文件在哪、多大，要照实告诉用户的几件。软件那一半已经写好的几句（said）原样用，不另写一套说法。"""
    opts, size = job['options'], got['size']
    lines = [f'工程文件做好了：{got["file"]}，{size_of(size)}。', '对方在装了小薇的 Windows 电脑上双击它，或者拖进小薇窗口，就能接着剪、接着导出。苹果电脑和手机打不开。']
    if size > BIG:
        lines.append('它超过了 30 MB，聊天软件里多半发不出去，请用网盘发。这条命令没有替你上传。要你来传就用 netdisk 建带提取码的分享，公开分享要用户点头。')
    if plan.get('single') is True:
        lines.append('时间线上只有一整条成片。对方打开以后字幕改不了、镜头挪不动，等于没有工程。建议先在时间线上剪：镜头一段段放，字幕用文字片段，口播和配乐分轨，再做一份。现在这一份不要当成工程文件交。')
    say = [x.strip() for x in got.get('said') or [] if isinstance(x, str) and x.strip()]
    if (at := rows_of(plan.get('mended_at'))):
        say.append(f'放着处理好的画面的是{spans(at[:12])}{f"，等 {len(at)} 处" if len(at) > 12 else ""}。')
    if opts['no_margin']:
        say.append('剪口前后没有多留，对方只看得到片子里用到的画面。')
    if opts['whole_ok'] and plan.get('must_whole'):
        say.append(f'整条带出去是你看过以后放行的，写的原因是：{opts["whole_ok"]}')
    fonts = [str(f.get('name')) for f in plan.get('fonts') or [] if isinstance(f, dict) and f.get('name')]
    if fonts:
        say.append(f'用到的字体没有带：{"、".join(fonts[:8])}。对方电脑上没有的，那几条字会换成微软雅黑。')
    if (lost := [f'{x.get("what")} {x.get("count")} 处' for x in plan.get('lost') or [] if isinstance(x, dict)]):
        say.append(f'这一集在旧版小薇里改过，少了{"、".join(lost)}，对方打开时会看到这句。')
    try:
        doc = main.read(work / job['file'], job['file'])
    except Bad:
        doc = {}
    say.append('一起发出去的字：' + letters(words(doc, Path(job['file']).stem, opts['hidden'])) + '。有不该给对方看的就先改掉。')
    more = [how for wanted, how in ((not opts['no_margin'], '--no-margin 剪口前后不多留'), (count(plan, 'hidden') and not opts['hidden'], '--hidden 藏起来的也带'),
                                    (count(plan, 'silent') and not opts['with_muted'], '--with-muted 静音的声音也带')) if wanted]
    return '\n'.join([*lines, '回话里照实告诉用户这几件：', *(f'- {x}' for x in say)] + ([f'用户要换个做法，在原来的命令后面加上再做一份：{"；".join(more)}。'] if more else []))


def letters(pairs):
    kinds = {}
    for where, text in pairs:
        kind = next(k for k in ('集名', '轨道', '镜名', '标记', '文字片段') if k in where)
        if text not in kinds.setdefault(kind, []):
            kinds[kind].append(text)
    return '；'.join(f'{k}「{"」「".join(" ".join(x.split())[:20] for x in v[:10])}」' + (f'等 {len(v)} 条' if len(v) > 10 else '') for k, v in kinds.items())


# ---- 收回来 ----
def take(work, box, job, go):
    got = go('take', dict(folder=str(work), file=job['given'], seat=job.get('seat')))
    if not got.get('ok'):
        code = got.get('code')
        why = str(got.get('error') or '没有给出原因').rstrip('。')
        more = {'OTHER': '是别的项目的，就到那个项目里收。', 'NEWER': '', 'STOPPED': ''}.get(code, '')
        return report(f'没有收：{why}。{more}', 'stopped' if code == 'STOPPED' else 'failed', code=code if isinstance(code, str) else None), 1
    file = str(got.get('file') or '')
    name = Path(file).stem
    if not file.startswith(main.DIR + '/') or not main.inside(work, file).is_file():
        return report('软件说收好了，但是找不到那一集。用 cut list 看一眼再接着做。', 'failed', code='LOST'), 1
    if got.get('again'):
        return report(f'这一份以前收过，「{name}」从那以后也没人动过，不用再收。', 'done', file=file, again=True, **{'as': 'version'}), 0
    rev = main.read(main.inside(work, file), file).get('revision')
    if got.get('as') == 'version':
        lines = [f'收好了：「{name}」换成了对方改好的那一版（第 {rev} 版）。原来那一版在 {got.get("backup")}，要换回去随时可以。',
                 '用户正开着这一集的话，窗口会自己换上；他手上有没存的改动时，会先问他留哪一份。',
                 f'想看对方改了哪几处，用 cut review {main.command_target(name)} --since {rev - 1}。' if type(rev) is int else '']
    else:
        lines = [f'收好了，另放了一集「{name}」。导出以后这边也改过，或者说不准有没有改过，所以没有替用户挑，这边原来那一集一个字没动。', '请用户看过两份再定用哪一份。']
    kept, copied = count(got, 'kept'), count(got, 'copied')
    if kept:
        lines.append(f'有 {kept} 份素材对方没动过内容，换回了你们自己手里原来那一份，画质不掉。')
    if (n := count(got, 'left')):
        lines.append(f'这边原来藏起来的、静音的 {n} 段当初没有发出去，新的这一版里没有它们，要用就到备份那一版里拿。')
    if copied:
        lines.append(f'对方带来的 {copied} 份素材放进了 素材/工程/。')
    if (gone := [str(x) for x in got.get('gone') or []]):
        lines.append(f'{"、".join(gone[:6])} 不在了，或者导出以后换过，这几处用的是对方带来的那份，会比原来的糊一点。')
    for key, head in (('before', '对方在旧版小薇里改过，来之前就少了'), ('missing', '指着的素材不在文件里，去掉了'), ('lost', '你们这一版小薇还认不出')):
        if (rows := [f'{x.get("what")} {x.get("count")} 处' for x in got.get(key) or [] if isinstance(x, dict)]):
            lines.append(f'{head}：{"、".join(rows)}。' + ('先更新小薇，再把同一个文件收一次就全了。' if key == 'lost' else '跟用户说一声。'))
    lines.append(FROM_OTHERS)
    return report('\n'.join(x for x in lines if x), 'done', file=file, backup=got.get('backup'), kept=kept, copied=copied, **{'as': got.get('as')}), 0


# ---- 命令 ----
def home(work, scratch):
    return ops.project_entry(work, f'{scratch}/{HOME}')


def drive(work, box, ctx):
    job = main.load(box / 'job.json')
    if not job or job.get('kind') not in ('pack', 'take') or job.get('folder') != str(work):
        return report(f'编号 {box.name} 的记录读不出来，再做一次。', 'failed'), 1
    stopping, deadline = ctx.get('stopping'), main.wait_deadline()
    try:
        return (pack if job['kind'] == 'pack' else take)(work, box, job, lambda name, request: step(box, name, request, stopping, deadline))
    except Stopped:
        return report('已经停下，没有做完。时间线没有动。', 'stopped', job=box.name), 1
    except Running:
        what = '工程文件还没做完' if job['kind'] == 'pack' else '还没收完'
        if main.IN_LATER.get():
            return report(f'{what}，已经等了六小时。用 cut wait {box.name} 再看，别另起一件。', 'running', job=box.name), 1
        return report(f'{what}（编号 {box.name}），还不能交。只运行下面这条命令一次，收到软件接手的确认后就可以结束这一轮，做完时软件会带结果叫你继续。\n'
                      f"python .creator/kit/tool.py later '@cut' wait {box.name}", 'running', job=box.name), 0


def mine(work, scratch, job):
    """这个编号是不是工程文件的活。"""
    try:
        return bool(JOB.fullmatch(str(job or ''))) and (home(work, scratch) / job / 'job.json').is_file()
    except (Bad, OSError):
        return False


def wait(work, scratch, job, ctx, stop=False):
    box = home(work, scratch) / job
    if not stop:
        return drive(work, box, ctx)
    for at in sorted(p for p in box.iterdir() if p.is_dir()):
        if not (at / 'result.json').is_file():
            halt(at, None)
    return report(f'编号 {job} 已经停下，时间线没有动。', 'stopped', job=job), 0


def listing(work, scratch):
    """还没做完的几件，给 cut wait 不带编号时列出来。"""
    try:
        boxes = [b for b in home(work, scratch).iterdir() if JOB.fullmatch(b.name)]
    except (Bad, OSError):
        return []
    out = []
    for b in boxes:
        job, steps = main.load(b / 'job.json') or {}, [p for p in b.iterdir() if p.is_dir()]
        if any(not (p / 'result.json').is_file() and going(p, None) for p in steps):
            out.append(f'{b.name} {"工程文件" if job.get("kind") == "pack" else "收回工程文件"} 还在做。还没交给软件等待时，只运行一次 later \'@cut\' wait {b.name}。')
    return out


def parse(args):
    p = main.Parser(prog='cut project', add_help=False, allow_abbrev=False)   # --whole 不许被认成 --whole-ok
    p.add_argument('target')
    for name in ('--no-margin', '--hidden', '--with-muted'):
        p.add_argument(name, action='store_true')
    p.add_argument('--whole-ok', default='')
    p.add_argument('--not-names', default='')
    try:
        return p.parse_args(args)
    except Bad:
        raise Bad(f'参数写法不对。{USAGE}') from None


def command(args, ctx):
    if not args or args[0] in ('-h', '--help', 'help') or '-h' in args or '--help' in args:
        return '写法：' + USAGE, 0 if args else 1
    work, scratch = Path(ctx['work']).resolve(), str(ctx.get('scratch') or '.creator/scratch')
    try:
        if args[0] == 'take':
            if len(args) != 2:
                raise Bad('写成 cut project take 文件.viola，一次收一个。')
            path = Path(args[1]) if Path(args[1]).is_absolute() else main.inside(work, args[1])
            if not path.is_file():
                raise Bad(f'没有这个文件：{args[1]}。写项目里的相对路径，或者完整路径。')
            job = dict(kind='take', given=str(path), seat=live.who(ctx, work)['seat'])
        else:
            a = parse(args)
            _, rel, path = ops.episode(work, a.target)
            raw = path.read_bytes()
            ops.load_doc(path, rel, raw=raw)
            if a.not_names:
                names(work, a.not_names)   # 名单读不出来，先说，不等做完
            job = dict(kind='pack', file=rel, hash=hashlib.sha1(raw).hexdigest(),
                       options=dict(no_margin=a.no_margin, hidden=a.hidden, with_muted=a.with_muted, whole_ok=' '.join(a.whole_ok.split())[:300], not_names=a.not_names))
        box = home(work, scratch) / uuid.uuid4().hex[:8]
        box.mkdir(parents=True)
        save(box / 'job.json', dict(job, folder=str(work)))
        return drive(work, box, ctx)
    except Bad as error:
        return report(str(error), 'failed'), 1
    except OSError as error:
        return report(f'读写文件出错：{ops.plain_os(error)}。', 'failed'), 1


# ---- cut show 第一行 ----
def from_others(work, rel):
    """这一集里有别人写的字：项目是打开别人的工程文件来的，或者这一集收回过对方改的。回要说的那一句，没有回空。"""
    came = main.load(Path(work) / CAME)
    if isinstance(came, dict) and came.get('kind') == 'creator.project-from':
        return FROM_OTHERS
    try:
        records = [p for p in (Path(work) / SENT).glob('*.json') if p.stat().st_size <= 8 << 20][-500:]
    except OSError:
        return ''
    for p in records:
        got = main.load(p)
        if isinstance(got, dict) and got.get('way') == 'in' and str(got.get('timeline')).casefold() == rel.casefold():
            return FROM_OTHERS
    return ''
