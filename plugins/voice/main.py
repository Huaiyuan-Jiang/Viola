"""voice：照文稿逐句配音。命令：合成、音色、额度。服务商是 p_*.py 小文件，加一家就加一个文件。"""
import argparse
import contextlib
import filecmp
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import wave
from pathlib import Path

from . import allow, net
from .net import Bad

USAGE = ('用法：voice 合成 文稿 --voice 女声 [--provider local|elevenlabs|minimax] [--max-chars 最多字符] [--model 模型] [--project 项目名] [--out 文件夹]；'
         'voice 音色 [--provider 服务商]；voice 额度 --provider 服务商。不写 --provider 就用本机配音（不花钱，音色写 女声、男声 或 zf_001 这类）；'
         '用 elevenlabs、minimax 要带 --max-chars（花钱的上限），例如 voice 合成 稿.txt --provider elevenlabs --voice abc123 --max-chars 3000')
ALIASES = {'本机': 'local', '本机配音': 'local'}
HIDE = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
VOICE_TABLE = Path('配音') / '音色表.json'
LEXICON = Path('配音') / '读法.json'
VOICE_ID = re.compile(r'[\w.\-]{1,100}')   # 音色编号拼进服务商的网址，不许带斜杠、问号、空格这类能改写网址的字
UNREADABLE = (ValueError, KeyError, TypeError, AttributeError, RecursionError, OverflowError)   # 服务商回的内容形状不对（不是 JSON、缺字段、不是对象、数大到 int() 变不了）
SAMPLE_RATE = '48000'
ctx_stopping = None   # 这件活被停下时回 True 的函数（ctx 里的 stopping），本机配音念的时候隔一会儿看一次


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Bad(f'不认识这些参数或写法不对（{message}）。{USAGE}')


def providers():
    """p_*.py 一个文件一家服务商，按文件里的 NAME 登记。"""
    found = {}
    for path in sorted(Path(__file__).parent.glob('p_*.py')):
        module = importlib.import_module(f'{__package__}.{path.stem}')
        found[module.NAME] = module
    return found


def parser():
    p = Parser(prog='voice', add_help=False)
    sub = p.add_subparsers(dest='cmd', required=True, parser_class=Parser)
    for name in ('合成', '音色', '额度'):
        s = sub.add_parser(name, add_help=False)
        s.add_argument('--provider', default='local')
        if name == '合成':
            s.add_argument('script')
            s.add_argument('--voice', required=True)
            s.add_argument('--max-chars', type=int)
            s.add_argument('--model', default='')
            s.add_argument('--project', default='')
            s.add_argument('--out', default='')
            s.add_argument('--lexicon', default='')
    return p


def load_script(path):
    try:
        raw = path.read_text(encoding='utf-8-sig')
    except OSError as error:
        raise Bad(f'读不了文稿 {path.name}（{error.strerror}）。')
    except UnicodeDecodeError:   # Windows 记事本老存法（GBK）的稿子，原来落到「服务商回的内容读不懂」那句，引导和实因相反
        raise Bad(f'文稿 {path.name} 不是 UTF-8 编码，读不出来，什么都没发给服务商。用记事本打开它，「另存为」时编码选 UTF-8，再跑一次。')
    if path.suffix.lower() == '.json':
        try:
            items = json.loads(raw)
        except (ValueError, RecursionError):
            raise Bad('文稿的 JSON 读不出来。要写成字符串列表，例如 ["第一句", "第二句"]。')
        if not isinstance(items, list):
            raise Bad('文稿的 JSON 要是一个列表，例如 ["第一句", "第二句"]。')
        lines = [i.get('text') if isinstance(i, dict) else i for i in items]
        if any(not isinstance(t, str) for t in lines):
            raise Bad('文稿的 JSON 列表里每项要是字符串，或带 text 的对象。')
    else:
        lines = raw.splitlines()
    lines = [t.strip() for t in lines if t.strip()]
    if not lines:
        raise Bad('文稿里一句话都没有。')
    return lines


def load_lexicon(path, required):
    """读法表：{"词": "读成的词"}。没有就不替换；指定了却读不出来要说。"""
    if not path.is_file():
        if required:
            raise Bad(f'找不到读法表 {path.name}。')
        return {}
    try:
        table = json.loads(path.read_text(encoding='utf-8-sig'))
    except (ValueError, RecursionError):
        table = None
    if not isinstance(table, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not k for k, v in table.items()):
        raise Bad(f'读法表 {path.name} 要写成 {{"词": "读成的词"}}，现在读不出来或写法不对。')
    return table


def apply_lexicon(text, table):
    if not table:
        return text
    words = sorted(table, key=len, reverse=True)
    return re.sub('|'.join(re.escape(w) for w in words), lambda m: table[m.group(0)], text)


def fenced(work, rel, what):
    """项目文件夹里的真实路径：拒绝项目外（绝对路径、..、指到外面的链接）和 .creator 这类点开头的内部文件夹。"""
    root = Path(os.path.abspath(work)).resolve()
    path = Path(rel)
    path = (path if path.is_absolute() else root / path).resolve()
    if path != root and root not in path.parents:
        raise Bad(f'{what}要在项目文件夹里面，{Path(rel).name} 在外面，没有读也没有发给任何服务。请用户把它复制进项目，再用项目里的相对路径。')
    if any(part.startswith('.') for part in path.relative_to(root).parts):
        raise Bad(f'{what}不能放在 .creator 这类点开头的内部文件夹里。放进项目的普通文件夹再用。')
    return path


def check_voice(work, provider, voice, project, user_dir=''):
    """音色表：回 (是否放行, 说明)。没有音色表就放行但提醒；有表则不在表里或不许这个项目用的不放行。"""
    mine_table = Path(user_dir) / VOICE_TABLE if user_dir else None
    path = mine_table if mine_table and mine_table.is_file() else work / VOICE_TABLE   # 用户文件夹里的表成员改不到，有就只认它
    if not path.is_file():
        return True, f'没有音色表（{VOICE_TABLE.as_posix()}），没做音色归属检查。'
    try:
        rows = json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise ValueError
    except (ValueError, RecursionError):
        return False, f'音色表 {VOICE_TABLE.as_posix()} 读不出来，要写成列表，每项有 provider、voice_id、owner、projects。先修好表再合成。'
    mine = [r for r in rows if r.get('provider') == provider and r.get('voice_id') == voice]
    if not mine:
        return False, f'音色 {voice} 不在音色表里，没有合成。要用它，请用户确认这个音色可以用，再把它登记进 {VOICE_TABLE.as_posix()}。'
    if any(project in (r.get('projects') or []) or '*' in (r.get('projects') or []) for r in mine):
        return True, ''
    owner = mine[0].get('owner') or '别人'
    return False, f'音色 {voice} 属于{owner}，音色表里没有允许项目「{project}」用，没有合成。不要换着用别人的音色。'


def cache_key(provider, model, voice, spoken):
    return hashlib.sha256(json.dumps([provider, model, voice, spoken], ensure_ascii=False).encode('utf-8')).hexdigest()[:20]


NO_FFMPEG = 'ffmpeg 还没装好，这一步暂时没法处理。小薇打开后会在后台自动安装，过几分钟再试；还不行就请用户关掉小薇重新打开。'
CONVERT_S = 90   # 一句转码最多等这么久（秒），卡住了不能把整条命令拖过时限


def convert(raw, target):
    """任何格式转成 48 kHz 的 wav。"""
    exe = shutil.which('ffmpeg')
    if not exe:
        raise Bad(NO_FFMPEG)
    try:
        done = subprocess.run([exe, '-hide_banner', '-nostdin', '-v', 'error', '-y', '-i', str(raw), '-ar', SAMPLE_RATE, '-c:a', 'pcm_s16le', str(target)],
                              capture_output=True, creationflags=HIDE, timeout=CONVERT_S)
    except subprocess.TimeoutExpired:
        raise Bad(f'声音转 wav 超过 {CONVERT_S} 秒没做完，停下了。电脑可能正忙，过一会儿再运行同一条命令。') from None
    if done.returncode or not target.is_file():
        said = done.stderr.decode('utf-8', 'replace')
        for path in sorted({str(raw), str(target), os.path.abspath(raw), os.path.abspath(target)}, key=len, reverse=True):
            said = said.replace(path, Path(path).name)   # ffmpeg 的原话开头是暂存文件的完整本机路径（带用户名），只留文件名
        raise Bad('声音转 wav 失败（服务商回的声音可能坏了）：' + said.strip()[-200:])


def seconds_of(path):
    try:   # 出好的都是 wav，直接读文件头，不用每句起一次 ffprobe
        with wave.open(str(path), 'rb') as w:
            return round(w.getnframes() / w.getframerate(), 3)
    except (wave.Error, EOFError, OSError, ZeroDivisionError):
        pass
    exe = shutil.which('ffprobe')
    if not exe:
        raise Bad(NO_FFMPEG)
    done = subprocess.run([exe, '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)], capture_output=True, creationflags=HIDE)
    try:
        return round(float(done.stdout.decode().strip()), 3)
    except ValueError:
        raise Bad(f'量不出 {path.name} 的时长，这个声音文件可能坏了。')


GAP = 0.35   # 整段里句与句之间留的停顿（秒）


def join_all(out, files, stem):
    """每句都出好了：按顺序接成一份 <文稿名>_整段.wav（句间留 GAP 秒），用户要「一个音频文件」时直接给它。格式对不上就不接，回 None。
    那个名字已经有了就一点都不动它（可能是用户修过、放上时间线的，或者他自己放的）：内容一样就用它，不一样，这次的叫 _整段_2、_整段_3。"""
    part, n = None, 1
    try:
        with wave.open(str(files[0]), 'rb') as first:
            params = first.getparams()
        hold, name = tempfile.mkstemp(prefix='.整段_', suffix='.wav', dir=out)   # 自己新建的一个，不碰用户的，也不和别的任务共用
        os.close(hold)
        part = Path(name)
        with wave.open(str(part), 'wb') as w:
            w.setparams(params)
            gap = bytes(int(params.framerate * GAP) * params.sampwidth * params.nchannels)   # 静音
            for i, f in enumerate(files):
                with wave.open(str(f), 'rb') as r:
                    if (r.getframerate(), r.getsampwidth(), r.getnchannels()) != (params.framerate, params.sampwidth, params.nchannels):
                        raise ValueError
                    w.writeframes((gap if i else b'') + r.readframes(r.getnframes()))
        while True:
            target = out / (f'{stem}_整段.wav' if n == 1 else f'{stem}_整段_{n}.wav')
            if target.is_file() and filecmp.cmp(part, target, shallow=False):
                return target
            if not os.path.lexists(target):
                with contextlib.suppress(FileExistsError):
                    os.rename(part, target)   # 不用 replace：刚好这时有人放了同名的，也不盖
                    return target
            n += 1
    except (OSError, ValueError, EOFError, wave.Error):
        return None
    finally:
        if part is not None:
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)


def write_manifest(out, data):
    (out / '清单.json').write_bytes((json.dumps(data, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))


@contextlib.contextmanager
def alone(out):
    """同一个配音文件夹同一时刻只出一份：两个成员给同一份稿子试两个声音，清单和整段会互相盖。进程没了锁就放开。"""
    if os.name != 'nt':
        yield
        return
    import msvcrt
    path = out / '.正在出'
    with open(path, 'a+b') as lock:
        try:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise Bad('这份文稿正在配音（另一条命令还没做完）。等它做完再运行；要同时试别的声音，用 --out 换一个文件夹。') from None
        yield
    with contextlib.suppress(OSError):
        path.unlink()


def synthesize(a, work, user_dir, ctx):
    mod, local = a.mod, getattr(a.mod, 'LOCAL', False)
    if local and not mod.ready():
        raise Bad(mod.NOT_READY)
    if local and not shutil.which('ffmpeg'):   # 念之前先看转码用得上，免得白念一批
        raise Bad(NO_FFMPEG)
    voice_id = mod.speaker(a.voice)[0] if local else a.voice   # 女声和 zf_001 是同一个声音，缓存也认成一个；写错的音色在建文件夹以前就说
    if not local and (not a.max_chars or a.max_chars <= 0):
        raise Bad('必须用 --max-chars 写这次最多用多少字符（正整数），这是花钱的上限。先估一下这份文稿大概多少字符再填。')
    if not VOICE_ID.fullmatch(a.voice):
        raise Bad('音色编号只能是字母、数字、下划线、点和横线（服务商给的 voice_id），不能带斜杠、问号、空格。没有发给任何服务。')
    script = fenced(work, a.script, '文稿')
    lines = load_script(script)
    project = a.project or work.name
    ok, why = (True, '') if local else check_voice(work, mod.NAME, a.voice, project, user_dir)   # 本机的音色是模型自带的，不是谁的克隆声音
    if not ok:
        return why, 1
    lexicon = fenced(work, a.lexicon or LEXICON, '读法表')
    table = load_lexicon(lexicon, bool(a.lexicon))
    model = a.model or mod.DEFAULT_MODEL
    out = fenced(work, a.out or Path('配音') / script.stem, '--out ')
    sounds = out / '声音'
    sounds.mkdir(parents=True, exist_ok=True)
    if fenced(work, sounds, '声音文件夹') != sounds:   # 声音/ 自己是指到别处的链接或目录联接：花了钱出的声音不往那里写
        raise Bad(f'{sounds.relative_to(Path(os.path.abspath(work)).resolve()).as_posix()} 是一个指到别处的链接，没有往里写，也没有发给任何服务。请用户把它删掉再合成。')
    work = Path(os.path.abspath(work)).resolve()   # 输出位置是按真实路径算的；项目在目录联接或 OneDrive 后面时，相对位置也要按真实路径算
    items = []
    for i, text in enumerate(lines, 1):
        spoken = apply_lexicon(text, table)
        if mod.MAX_TEXT and len(spoken) >= mod.MAX_TEXT:
            raise Bad(f'第 {i} 句有 {len(spoken)} 个字符，超过 {mod.NAME} 单次上限 {mod.MAX_TEXT}，请先拆短。')
        key = cache_key(mod.NAME, model, voice_id, spoken)
        items.append(dict(index=i, text=text, spoken=spoken, key=key, file=(sounds / f'{key}.wav')))
    todo, need = {}, 0
    for it in items:
        if not it['file'].is_file() and it['key'] not in todo:
            todo[it['key']] = it
            need += mod.estimate(it['spoken'])
    if not local and need > a.max_chars:
        return (f'这次要用约 {need} 个字符（{len(todo)} 句要新出，其余 {len(items) - len(todo)} 句已有缓存），超过你给的上限 {a.max_chars}，所以一句都没有出。'
                f'确认要这么多就调高 --max-chars，或者先拆文稿。'), 1

    if local:   # 一批念完，只载入一次模型；没念完的下次接着念
        with alone(out):
            for it in items:
                it['cached'] = it['file'].is_file()
            made, why_not = mod.batch(list(todo.values()), sounds, a.voice, convert, ctx_stopping)
            for it in todo.values():
                it['cached'] = False
            return finish(work, out, sounds, items, mod, a, model, project, 0, made, f'还没念完：{why_not}' if why_not else '', why)
    spend, words = allow.check(work, ctx, script.relative_to(work).as_posix(), mod.NAME, a.max_chars, need, [model, voice_id, *(it['spoken'] for it in items)]) if todo else (None, '')   # 项目开着 voice、成员填了上限，都不是用户的准许
    if words:
        return words, 1
    key = net.read_key(user_dir, mod.KEY_FILE, mod.NAME)
    call = lambda action: net.call(mod.NAME, key, action)
    used, made, failure = 0, 0, ''
    for it in items:
        it['cached'] = it['file'].is_file()
        if it['cached']:
            continue
        if not spend(mod.estimate(it['spoken'])):
            failure = f'第 {it["index"]} 句没有送出去：用户准许的字数用完了，或者用掉多少没能记下来。再运行同一条命令看要不要再问他。'
            break
        try:
            audio, ext, chars = mod.synth(key, call, a.voice, it['spoken'], model)
            raw = sounds / f'.{it["key"]}.{ext}'
            raw.write_bytes(audio)
            try:
                convert(raw, sounds / f'.{it["key"]}.wav')
            finally:
                raw.unlink(missing_ok=True)
            os.replace(sounds / f'.{it["key"]}.wav', it['file'])
        except Bad as error:
            failure = f'第 {it["index"]} 句出声失败：{error}'
            break
        except UNREADABLE:   # 服务商回的内容读不懂：当这一句失败，前面出好的照样写进清单
            failure = f'第 {it["index"]} 句出声失败：服务商回的内容读不懂（不是约好的样子），没有出声。'
            break
        except OSError:
            failure = f'第 {it["index"]} 句出声失败：声音文件写不进配音文件夹（只读、被别的程序占着，或磁盘满了）。'
            break
        used += chars
        made += 1
        it['cached'] = False
        # 同一份文稿里重复的句子，前面出好了后面就是缓存
    return finish(work, out, sounds, items, mod, a, model, project, used, made, failure, why)


def finish(work, out, sounds, items, mod, a, model, project, used, made, failure, why):
    local = getattr(mod, 'LOCAL', False)
    rows = []
    for it in items:
        if not it['file'].is_file():
            continue
        rows.append(dict(index=it['index'], text=it['text'], spoken=it['spoken'], file=it['file'].relative_to(work).as_posix(),
                         seconds=seconds_of(it['file']), cached=it['cached']))
    whole = join_all(out, [work / r['file'] for r in rows], Path(a.script).stem) if rows and len(rows) == len(items) and not failure else None
    old = [] if whole else sorted(p.relative_to(work).as_posix() for p in out.glob('*.wav') if p.name.startswith(f'{Path(a.script).stem}_整段'))
    write_manifest(out, dict(provider=mod.NAME, voice=a.voice, model=model, project=project, used_chars=used, items=rows,
                             **({'whole': whole.relative_to(work).as_posix()} if whole else {})))
    manifest = (out / '清单.json').relative_to(work).as_posix()
    note = ('\n' + why) if why else ''
    if old:   # 没拼成新的：以前那份留着，说清楚不是这次的
        note += f'\n{"、".join(old)} 是以前的旧录音，不是这次出的，别当成品交给用户，也别删。'
    spent = '本机配音不花钱。' if local else f'这次实际用了 {used} 个字符（上限 {a.max_chars}）。'
    if failure:
        return (f'{failure}\n已停下，新出了 {made} 句' + ('' if local else f'，这次实际用了 {used} 个字符') +
                f'（进度记在 {manifest}）。再运行同一条命令接着出，已出的不会重出（有报错先修好）。{note}'), 1
    joined = f'拼好的完整音频在 {whole.relative_to(work).as_posix()}（句间留 {GAP} 秒），用户要单个音频文件就给这个。' if whole else '各句的格式对不上，没拼成一整段，只有分句的文件。'
    return (f'配音出好了：共 {len(items)} 句，新出 {made} 句，{len(items) - made} 句用了缓存。{spent}{joined}'
            f'48 kHz wav 在 {sounds.relative_to(work).as_posix()}，清单（每句文字、文件、时长，读法替换前的原文也在里面）是 {manifest}。{note}'), 0


def run(args, ctx):
    if args and args[0] in ('help', '--help', '-h'):
        return USAGE, 0
    if not args or args[0] not in ('合成', '音色', '额度'):
        return USAGE, 1
    global ctx_stopping
    work, user_dir = Path(ctx['work']), os.environ.get('CREATOR_USER_DIR', '').strip()
    ctx_stopping = ctx.get('stopping')
    try:
        a = parser().parse_args(args)
        a.provider = ALIASES.get(a.provider, a.provider)
        found = providers()
        if a.provider not in found:
            raise Bad(f'不认识服务商 {a.provider}。现在有：{"、".join(sorted(found))}。')
        a.mod = mod = found[a.provider]
        if not getattr(mod, 'LOCAL', False) and ctx.get('listed') is False:   # voice 没开的项目也能叫，但只给不花钱的本机配音
            raise Bad('这个项目没开 voice，只能用本机配音（不花钱，不写 --provider 就是它）。云端配音要花用户的钱，项目开着 voice 才能用；照实告诉用户。')
        if a.cmd == '合成':
            return synthesize(a, work, user_dir, ctx)
        key = net.read_key(user_dir, mod.KEY_FILE, mod.NAME) if mod.KEY_FILE else None
        call = lambda action: net.call(mod.NAME, key, action)
        if a.cmd == '音色':
            rows = mod.voices(key, call)
            if not rows:
                return f'{mod.NAME} 账号里没有列出音色。克隆音色要用户自己先在服务商那里做好。', 1
            return f'{mod.NAME} 账号里能用的音色共 {len(rows)} 个：\n' + '\n'.join(f'{r["id"]}\t{r["name"]}\t{r["kind"]}' for r in rows), 0
        used, limit = mod.quota(key, call)
        return f'{mod.NAME} 本期已用 {used} 个字符，上限 {limit}，剩余 {limit - used}。', 0
    except Bad as error:
        return str(error), 1
    except UNREADABLE:
        return '服务商回的内容读不懂（不是约好的样子），没有做成。稍后再试，或请用户查服务商状态。', 1
    except OSError as error:   # 配音文件夹只读、被占着、路上有一层是个文件：只说项目里的位置，不带本机路径和原始报错
        where = ''
        if getattr(error, 'filename', None):
            path, base = Path(os.path.abspath(error.filename)), Path(os.path.abspath(work))
            where = path.relative_to(base).as_posix() if path.is_relative_to(base) else path.name
        return f'{where or "要用的文件"} 读写出错（多半是只读、被别的程序占着，或路上有一层是个文件），这次没有做成。', 1
