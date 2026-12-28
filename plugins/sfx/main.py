"""sfx：先给自带的合成音效（不联网、不要密钥），有 Freesound 密钥时再多搜实录音效（只收 CC0 和 CC-BY，按下载量排）。都放进工作目录的 素材/音效/。"""
import argparse
import math
import os
import re
import time
from pathlib import Path

from . import freesound as fs
from . import synth

USAGE = ('用法：sfx search 关键词 [--license cc0|by] [-n 8]；sfx list [类别]；'
         'sfx get sfx:编号 或 fs:编号…[--ep 集名] [--at 秒] [--dur 秒]（先搜再取；--dur 只给铺底、心跳、时钟，照要的长度现做）。'
         '例如 sfx search 转场，然后 sfx get sfx:whoosh-mid --ep 精华30秒 --at 12.5')
BUDGET = 100   # 一次调用最多花这么多秒下载 Freesound 的，剩下的交给后台
NO_KEY = '没配密钥，只有自带的这些，不用再去别处找。'
HONEST = '这些是软件用代码合成的音效，不是实录；交付说明里照实写「自带合成音效」，不要说成实录。'
KEEP = '素材/音效/ 是软件替你放的，不算客户给的原素材（原素材只读的规矩不管它）；放进时间线以后，出片、打包剪映草稿都要从 素材/音效/ 读这些文件，不是临时文件：交片前后都别删，也别叫别人删。'
NO_NUMPY = '这台电脑的 Python 没装 numpy，自带的合成音效现在做不出来。请用户装好 numpy（pip install numpy）后再取；搜索和列表不受影响。'


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise fs.Bad(f'不认识这些参数或写法不对（{message}）。{USAGE}')


def parser():
    p = Parser(prog='sfx', add_help=False)
    sub = p.add_subparsers(dest='cmd', required=True, parser_class=Parser)
    s = sub.add_parser('search', add_help=False)
    s.add_argument('words', nargs='+')
    s.add_argument('--license', choices=tuple(fs.LICENSES), default='by')
    s.add_argument('-n', type=int, default=8)
    sub.add_parser('list', add_help=False).add_argument('category', nargs='?')
    g = sub.add_parser('get', add_help=False)
    g.add_argument('keys', nargs='+')
    g.add_argument('--ep', default='集名')
    g.add_argument('--at', type=float)
    g.add_argument('--dur', type=float)
    return p


def bigrams(word):
    return {word[i:i + 2] for i in range(len(word) - 1)}


def find(words, count):
    """在自带的里面找：每个词整个出现在编号、中文名、类别、关键词里得 2 分；长一点的中文词（没空格的一整句）按两字一组的命中比例给分。"""
    rows = []
    for sound_id in synth.IDS:
        row = synth.lookup(sound_id)
        hay = f'{row["id"]} {row["name"]} {row["cat"]} {row["words"]}'.lower()
        score = 0.0
        for word in words.lower().split():
            if word in hay:
                score += 2 + (word in f'{row["name"]} {row["cat"]}'.lower())   # 中文名、类别里就有这个词的排前面（搜「恐怖」先出恐怖那一类）
            elif len(word) > 2 and not word.isascii():
                parts = bigrams(word)
                score += 1.5 * sum(1 for g in parts if g in hay) / len(parts)
        if score >= 1:
            rows.append((-score, synth.IDS.index(sound_id), row))
    rows.sort(key=lambda r: r[:2])
    return [r[2] for r in rows[:count]]


def line(row):
    return f'sfx:{row["id"]}\t{row["name"]}\t{row["seconds"]:g} 秒\t自带合成\t{row["cat"]}：{row["words"]}'


def categories():
    seen = {}
    for sound_id in synth.IDS:
        row = synth.lookup(sound_id)
        seen.setdefault(row['cat'], []).append(row['name'])
    return seen


def key_ready(user_dir):
    try:
        fs.read_key(user_dir)
        return True
    except fs.Bad:
        return False


def search(a, work):
    words = ' '.join(a.words)
    if not 0 < a.n <= 30:
        raise fs.Bad('-n 写 1 到 30。')
    mine = find(words, a.n)
    user_dir = os.environ.get('CREATOR_USER_DIR', '').strip()
    out = []
    if mine:
        out += ['自带的合成音效（不联网，sfx get sfx:编号 就能取）：'] + [line(r) for r in mine]
    if not key_ready(user_dir):
        if not mine:
            out.append(f'自带的音效里没有「{words}」。自带的类别有：' + '；'.join(f'{c}（{"、".join(n)}）' for c, n in categories().items()) + '。')
        out.append(NO_KEY)
        return '\n'.join(out), 0 if mine else 1
    if not words.isascii():
        out.append('Freesound 上的音效几乎都是英文描述，这次没去搜；要搜它请写英文关键词，例如 wood door slam。')
        return '\n'.join(out), 0 if mine else 1
    try:
        rows = fs.search(words, a.license, a.n, user_dir)
    except fs.Bad as error:
        if not mine:
            raise
        return '\n'.join(out + [f'Freesound 这次没搜成：{error}']), 0
    if rows:
        fs.save_index(work, rows)
        out += ['Freesound 的实录音效，按下载量从多到少（听过的人越多越可信；评分人数比评分高低更要紧，描述里的录音设备和声源最接近「听」）：'] + [
            f'{r["key"]}\t{r["title"]}\t{r["seconds"]:.1f} 秒\t下载 {r["downloads"]}\t评分 {r["rating"]:.1f}（{r["votes"]} 人）\t{r["license"]}\t{r["about"]}' for r in rows]
        out.append('下载：sfx get fs:编号…（一次写全，Freesound 每个连接很慢）。BY 的要署名，下载时会记进 素材/音效/署名.txt。')
    elif not mine:
        return f'自带的和 Freesound 上都没有搜到「{words}」的 CC0 / CC-BY 音效。换个说法（更具体的声源，或更常见的词）再搜。', 1
    return '\n'.join(out), 0


def lanes(work, ep):
    """这一集时间线上的音效轨：[(轨号, 名字, [(起, 止)…])]，名字带「音效」的排前面；口播、音乐那几条不算。读不了回 None（不挑轨，照旧给命令）。"""
    import json
    path = Path(work) / '时间线' / f'{ep}.json'
    if ep == '集名' or not re.fullmatch(r'[^\\/:*?"<>|\x00-\x1f]{1,80}', ep) or not path.is_file():
        return None
    try:
        doc = json.loads(path.read_text(encoding='utf-8'))
        tracks = [t for t in doc.get('tracks') or [] if isinstance(t, dict) and t.get('kind') == 'audio']
    except (OSError, ValueError, RecursionError, AttributeError):
        return None
    out = []
    for t in tracks:
        name = str(t.get('name') or '')
        if re.search(r'口播|旁白|配音|人声|音乐|配乐|BGM', name, re.I):
            continue
        busy = []
        for c in t.get('clips') or []:
            try:
                a = float(c['start'])
                busy.append((a, a + float(c['duration'])))
            except (TypeError, ValueError, KeyError):
                continue
        out.append((str(t.get('id') or ''), name, busy))
    return sorted(out, key=lambda x: '音效' not in x[1])


def free_lane(table, at, seconds):
    """[at, at+seconds] 这段时间空着的第一条音效轨号；都占着回 None。找到了就把这段记进那条轨，同一次取的下一个音效不会再放上去。"""
    for lane, _name, busy in table:
        if all(at + seconds <= a + 1e-6 or b <= at + 1e-6 for a, b in busy):
            busy.append((at, at + seconds))
            return lane
    return None


def made(work, row, dur=None):
    """合成目录里的一个（synth.lookup 的一项），放进 素材/音效/。回 (相对路径, 秒数, 响度, 垫在别的声音下面的建议音量)。已经有一字不差的那份就不重写。
    剪辑页的「自带音效」（window.py）也用它。"""
    folder, key = fs.checked_folder(work, fs.OUT), row['id']
    seconds = row['seconds'] if dur is None else dur
    target = folder / (f'sfx_{key}.wav' if dur is None else f'sfx_{key}_{dur:g}s.wav')
    x = synth.render(key) if dur is None else synth.render(key, dur)
    data = synth.wav_bytes(x)
    stem = target.stem
    for n in range(1, 1001):
        if n > 1:
            target = folder / f'{stem}_{n}.wav'
        if fs.regular(target):
            if target.read_bytes() == data:
                break
            continue
        try:
            fs.publish(work, target, data, exclusive=True)
            break
        except FileExistsError:
            continue
    else:
        raise fs.Bad('同名音效太多，请整理素材/音效后再试。')
    loud = synth.lufs(x)
    return (fs.OUT / target.name).as_posix(), seconds, loud, synth.under_voice(key, loud) if loud is not None else None


def take(work, ids, ep, at, dur=None, raw_ep=None):
    """把自带的音效合成出来放进 素材/音效/，回每个音效的说明、响度、垫在口播下面的建议音量和能照抄的 cut add 命令。
    dur 只给铺底、心跳、时钟：照这个长度现做一条（文件名带秒数），一条铺满，不用一段段接。"""
    if synth.np is None:
        raise fs.Bad(NO_NUMPY)
    if dur is not None:
        if not (math.isfinite(dur) and 1 <= dur <= synth.LONGEST):
            raise fs.Bad(f'--dur 写要多长（秒），1 到 {synth.LONGEST:g} 之间，例如 --dur 120。{USAGE}')
        dur = round(dur, 1)
        short = [k for k in ids if synth.lookup(k) and k not in synth.LONG]
        if short:
            raise fs.Bad(f'--dur 只给能拉长的几个：{"、".join("sfx:" + k for k in synth.LONG)}；{"、".join("sfx:" + k for k in short)} 有固定长度，去掉 --dur 再取。')
    lines = []
    table = lanes(work, raw_ep) if raw_ep and at is not None else None   # 叠放的音效同轨重叠会被拒，所以一段段挪轨
    for sound_id in ids:
        row = synth.lookup(sound_id)
        if not row:
            raise fs.Bad(f'自带的音效里没有 sfx:{sound_id}。先用 sfx search 或 sfx list 看有哪些编号。')
        rel, seconds, loud, volume = made(work, row, dur)
        where = f' --at {at:g}' if at is not None else ''
        level = f'响度约 {loud:.0f} LUFS，垫在口播下面建议先用 volume={volume:g}；' if volume is not None else ''
        more = '要更长就 --dur 秒数现做一条铺满，不要一段段接；' if dur is None and sound_id in synth.LONG else ''
        lane, first = '', ''
        if table is not None:
            got = free_lane(table, at, seconds)
            if got:
                lane = f' --track {got}'
            else:
                first = (f'第 {at:g} 到 {at + seconds:g} 秒这一集的音效轨都占着，先加一条：cut track {ep} add audio --name 音效{len(table) + 1}，'
                         f'再把下面命令里的 --track 写成它回话给的轨号。\n')
                lane = ' --track 新加的轨号'
                table.append(('新加的轨号', f'音效{len(table) + 1}', [(at, at + seconds)]))
        lines.append(f'已放进项目素材：{rel}（{row["name"]}，{seconds:g} 秒，48 kHz 单声道 wav；{level}{more}'.rstrip('；') + '）\n' + first +
                     f'放进时间线：cut add {ep} {rel}{lane}{where} --dur {seconds:g}{f" volume={volume:g}" if volume is not None else ""} --why "{row["name"]}，自带合成音效"')
    if at is None:
        lines.append('命令里没写 --at，会接在那条轨最后；要放在时间线第几秒就加 --at 秒数（集名也换成真实的集名，或取的时候带 --ep 集名）。')
    lines.append(HONEST)
    lines.append(KEEP)   # 帮手用完就删素材的话，出片时会找不到音效
    return lines


def run(args, ctx):
    if args and (args[0] in ('help', '--help', '-h') or any(x in ('--help', '-h') for x in args[1:])):   # sfx get --help 也是在问写法
        return USAGE, 0
    if not args or args[0] not in ('search', 'get', 'list'):
        return USAGE, 1
    work = ctx['work']
    try:
        a = parser().parse_args(args)
        if a.cmd == 'search':
            return search(a, work)
        if a.cmd == 'list':
            rows = [synth.lookup(i) for i in synth.IDS if not a.category or a.category in synth.lookup(i)['cat']]
            if not rows:
                raise fs.Bad('自带的类别有：' + '、'.join(categories()) + '。')
            return '自带的合成音效（不联网、不要密钥）：\n' + '\n'.join(line(r) for r in rows) + '\n取：sfx get sfx:编号。', 0
        if a.at is not None and not (math.isfinite(a.at) and a.at >= 0):   # nan、inf、负数照抄进 cut add 是一条跑不了的命令
            raise fs.Bad(f'--at 写音效在这一集里从第几秒开始，0 或更大的数字，例如 --at 12.5。{USAGE}')
        if not a.ep.strip() or '"' in a.ep:
            raise fs.Bad(f'--ep 要写集名（不带英文双引号），例如 --ep 精华30秒。{USAGE}')
        raw_ep = a.ep
        a.ep = f'"{a.ep}"' if re.search(r'\s', a.ep) else a.ep   # 带空格的集名加引号，照抄的命令不断成几截
        mine = [k[4:] for k in a.keys if k.startswith('sfx:')]
        theirs = [k for k in a.keys if not k.startswith('sfx:')]
        bad = [k for k in theirs if not k.startswith('fs:') or not k[3:].isdigit()] + [f'sfx:{k}' for k in mine if not re.fullmatch(r'[a-z0-9-]+', k)]
        if bad:
            raise fs.Bad(f'「{"、".join(bad)}」不是音效编号。get 后面写搜索结果里的编号，例如 sfx get sfx:whoosh-mid 或 sfx get fs:123 fs:456；只有关键词时先 sfx search 关键词。')
        if a.dur is not None and theirs:
            raise fs.Bad(f'--dur 只给自带的铺底、心跳、时钟（sfx:编号），Freesound 的音效有固定长度。{USAGE}')
        text = take(work, mine, a.ep, a.at, a.dur, raw_ep) if mine else []
        done, failed, left = [], [], []
        if theirs:
            done, failed, left = fs.download(work, theirs, until=time.monotonic() + BUDGET)
    except fs.Bad as error:
        return str(error), 1
    emit = ctx.get('emit')
    if emit:
        emit('downloaded', count=len(done) + len(mine), failed=len(failed), left=len(left))
    if theirs:
        text = text + fs.report(done, failed)
    if left:
        text.append(f'两分钟内没下完，还剩 {len(left)} 个。在后台接着下（用小工具的 later 命令）：later @sfx get ' + ' '.join(left))
    return '\n'.join(text) or '没有要下的。', 1 if failed and not done and not mine else 0
