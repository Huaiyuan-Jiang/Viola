"""DeepSeek 官方的语音识别（POST /v1/tools/asr），按 material 的转写命令约定出结果。只用标准库和 ffmpeg。

    python -B asr_deepseek.py 录音或视频 输出前缀 --endpoint 地址 [--workers 3] [--timeout 120] [--retries 2] [--busy-retries 6] [--retry-wait 3]

这个接口一次只收 120 秒以内的声音（8 MiB 以内），只回整段的文字和时长，没有任何时间。所以：
- 先用 ffmpeg 只抽声音成 16 kHz 单声道 wav，量每 10 毫秒的音量，找出所有停顿。
- 在停顿里把录音切成一片一片（每片至少 6 秒、最多 40 秒，从第 6 秒起碰到的第一个 0.4 秒以上的停顿就切；40 秒内没有就切在最长的停顿里，
  再没有才硬切在最静的点上）。每一片的起止时间是自己量出来的，不是接口给的；一片里几乎没有声音的不送（不花钱，也不会被凭空写出话来）。
- 一片的文字按标点断成一句一句，每句的起止按「字数占这一片有声时间的比例」估，再吸到离估计点最近的停顿上：句子的结束放在停顿开头，
  下一句的开始放在停顿结尾，下刀点放在停顿正中。附近没有停顿的分界不给下刀点，记进 tight，和 MiniMax 那条路一样。
- 所以它比本机转写少的是逐词时间：没有 words，只有句和每个分界的下刀点；分界落在停顿里的才可靠，句中间说错重来要自己量秒数。
- 请求同时最多 --workers 个；对方说请求太多（429）、繁忙（503）就把同时的个数减一，隔几秒再送，最多再送 --busy-retries 次；
  一时的毛病（连不上、等太久、408、504）再送 --retries 次。送成的每一片的文字先存在输出前缀旁边的 deepseek_cache 文件夹里（按这一片声音的指纹），
  这次整条没成功时，下一次不再为这些片付第二次钱；整条成功后删掉。
- Key 只从环境变量 CREATOR_DEEPSEEK_KEY 读（tools/transcribe_key.py 起这个脚本时放进它自己的环境），不写文件、不打出来、报错里抹掉。
- 出错时 stderr 写一句不带 Key 的话，退出码见 EXIT（和 asr_minimax.py 同一套），hear.py 按退出码告诉用户。
- timed 写 输出前缀.json：[{start, end, text, cut: {at, db}}]，另写 输出前缀.notes.json：{"tight": [...], "chunks": 片数, "seams": [...],
  "requests": 真送了几次, "sent_seconds": 送出去的声音有多少秒, "estimated": true}。text 只写 输出前缀.txt，一句一行。
"""
import argparse
import concurrent.futures
import hashlib
import importlib.util
import json
import math
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def _siblings():
    """asr_minimax.py：同一个文件夹里，这个脚本被隔离模式（-I）起来时不能靠 import 找它，按路径载入。"""
    try:
        from . import asr_minimax as module
        return module
    except ImportError:
        path = Path(__file__).with_name('asr_minimax.py')
        spec = importlib.util.spec_from_file_location('creator_asr_minimax', path)
        module = importlib.util.module_from_spec(spec)
        sys.modules['creator_asr_minimax'] = module
        spec.loader.exec_module(module)
        return module


mm = _siblings()
Fail, EXIT, PASSING = mm.Fail, mm.EXIT, mm.PASSING
KEY_ENV = 'CREATOR_DEEPSEEK_KEY'
NAME = 'DeepSeek'
PIECE_MIN = 6.0         # 一片至少多少秒
PIECE_MAX = 40.0        # 一片最多多少秒（接口的上限是 120）
GOOD_GAP = 0.4          # 够得上在这里切片的停顿
INNER_GAP = 0.12        # 一片里面，断句可以吸到的停顿
EDGE = 0.3             # 送出去的声音比最早、最晚有声的地方各多留这么多秒
PAD = 0.05              # 一句的头尾比最早、最晚有声的地方各多留一点
MIN_VOICED = 0.3        # 一片里有声的时间不到这么多秒就不送
SNAP = 0.7              # 断句的估计点前后多少秒里找停顿
BREAK = re.compile(r'(?<=[。！？!?；;，,：:])|(?<=…)')
SKIP_CHARS = r'''[\s，。、；：？！,.;:?!…「」『』“”‘’"'()（）《》【】\-—]'''   # 数字数、不数的字符


# ---------- 停顿 ----------

def thresholds(sound):
    """(安静线, 有声线)：一小段一小段的音量里，低的当底噪，高的当讲话。"""
    levels = sorted(sound.level)
    if not levels:
        return 0.0, 0.0
    floor, loud = levels[len(levels) // 10], levels[min(len(levels) - 1, len(levels) * 9 // 10)]
    quiet = max(floor * 2.5, loud * 0.05)
    return quiet, quiet


def pauses(sound, quiet, shortest):
    """所有不短于 shortest 秒的停顿：[(起, 止)]。"""
    out, begin = [], None
    for i, v in enumerate(sound.level + [quiet * 10]):
        if v <= quiet and begin is None:
            begin = i
        elif v > quiet and begin is not None:
            a, b = begin * mm.FRAME, i * mm.FRAME + mm.WIN / 2
            if b - a >= shortest:
                out.append((round(a, 3), round(min(b, sound.seconds), 3)))
            begin = None
    return out


def plan(sound, gaps):
    """切点 [秒]，和其中硬切的（附近一个停顿都没有）：每片 PIECE_MIN 到 PIECE_MAX 秒，从 PIECE_MIN 起碰到的第一个够长的停顿就切。"""
    cuts, hard, start, total = [], set(), 0.0, sound.seconds
    mid = lambda g: (g[0] + g[1]) / 2
    good = [g for g in gaps if g[1] - g[0] >= GOOD_GAP]
    while total - start >= PIECE_MIN * 2:
        top = min(start + PIECE_MAX - 0.5, total - PIECE_MIN)
        pick = next((mid(g) for g in good if start + PIECE_MIN <= mid(g) <= top), None)
        if pick is None:
            if total - start <= PIECE_MAX:
                break
            loose = [g for g in gaps if start + PIECE_MIN <= mid(g) <= top]
            if loose:
                pick = mid(max(loose, key=lambda g: g[1] - g[0]))
            else:
                pick, _ = sound.quietest(start + PIECE_MAX * 0.75, start + PIECE_MAX - 0.5, smooth=3)
                hard.add(round(pick, 3))
        cuts.append(round(pick, 3))
        start = pick
    return cuts, hard


# ---------- 接口 ----------

def classify(status, raw):
    """接口的回话 -> Fail 或 None（成功）。"""
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError, AttributeError):
        data = None
    said = ''
    if isinstance(data, dict):
        err = data.get('error')
        said = str(err.get('message', '') if isinstance(err, dict) else err or data.get('message', ''))
    if status in (401, 403):
        return Fail('refused', f'{NAME} 不收这把 Key 做语音识别（HTTP {status}）。')
    if status == 402 or re.search(r'(?i)insufficient|balance|quota|余额|额度', said):
        return Fail('quota', f'{NAME} 说余额不够（HTTP {status}）。')
    if status == 429:
        return Fail('busy', f'{NAME} 说同时的请求太多（HTTP 429）。')
    if status == 503:
        return Fail('busy', f'{NAME} 说服务繁忙（HTTP 503）。')
    if status in (408, 504):
        return Fail('timeout', f'一片录音{"发送" if status == 408 else "识别"}超时，{NAME} 回了 HTTP {status}。')
    if status in (400, 413, 415, 422):
        return Fail('odd', f'{NAME} 不收这一片录音的格式或大小（HTTP {status}）。')
    if status >= 500:
        return Fail('server', f'{NAME} 那边出错（HTTP {status}）。')
    if status != 200:
        return Fail('odd', f'{NAME} 回了没见过的结果（HTTP {status}）。')
    if not isinstance(data, dict) or not isinstance(data.get('text'), str):
        return Fail('odd', f'{NAME} 回的结果里没有文字，认不出来。')
    return None


def ask(endpoint, key, wav, timeout):
    body, kind = mm.form({}, wav)
    req = urllib.request.Request(endpoint, data=body, method='POST', headers={'Authorization': f'Bearer {key}', 'Content-Type': kind})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read() or b''
    except (socket.timeout, TimeoutError) as e:
        raise Fail('timeout', f'一片录音 {timeout:g} 秒内没等到 {NAME} 的回话。', mm._why(e) + mm._net(endpoint))
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)):
            raise Fail('timeout', f'一片录音 {timeout:g} 秒内没等到 {NAME} 的回话。', mm._why(e) + mm._net(endpoint))
        raise Fail('offline', f'连不上 {NAME}（没有网络，或者网络不通）。', mm._why(e) + mm._net(endpoint))
    except (ConnectionError, OSError) as e:
        raise Fail('offline', f'连不上 {NAME}（没有网络，或者网络不通）。', mm._why(e) + mm._net(endpoint))
    bad = classify(status, raw)
    if bad:
        bad.detail = f'HTTP {status}，回了 {len(raw)} 字节'
        try:   # 对方说的原话留给修的人看（Key 在 main 里统一抹掉）
            bad.detail += '：' + json.dumps(json.loads(raw.decode('utf-8')), ensure_ascii=False)[:300]
        except (ValueError, UnicodeDecodeError):
            pass
        raise bad
    return json.loads(raw.decode('utf-8'))['text'].strip()


class Gate:
    """同时在送的请求数：对方说太多就减一，连着成功几次再加回来，最少留一个。"""

    def __init__(self, limit):
        self.start = self.limit = max(1, limit)
        self.busy, self.good = 0, 0
        self.cond = threading.Condition()

    def __enter__(self):
        with self.cond:
            while self.busy >= self.limit:
                self.cond.wait()
            self.busy += 1

    def __exit__(self, *_):
        with self.cond:
            self.busy -= 1
            self.cond.notify_all()

    def slow(self):
        with self.cond:
            self.limit, self.good = max(1, self.limit - 1), 0

    def ok(self):
        with self.cond:
            self.good += 1
            if self.good >= 6 and self.limit < self.start:
                self.limit, self.good = self.limit + 1, 0
                self.cond.notify_all()


def ask_again(endpoint, key, wav, timeout, gate, retries=2, busy_retries=6, wait=3.0, sleep=time.sleep, log=None):
    """送一片。一时的毛病隔几秒再送（最多 retries 次，请求太多的最多 busy_retries 次，等的时间一次比一次长，最长 20 秒）；
    对方说请求太多就让同时的个数减一。Key 不收、余额不够、格式不收不再送。最后一次的毛病原样抛出。"""
    tries, used, busy_used = [], 0, 0
    while True:
        started = time.monotonic()
        try:
            with gate:
                got = ask(endpoint, key, wav, timeout)
            gate.ok()
            if tries and log is not None:
                log.append(f'{Path(wav).stem}：' + '；'.join(tries) + f'；第 {len(tries) + 1} 次成了')
            return got
        except Fail as e:
            tries.append(f'第 {len(tries) + 1} 次（用了 {time.monotonic() - started:.1f} 秒）：{e.kind}，{e.detail or e}')
            if e.kind == 'busy':
                gate.slow()
                busy_used += 1
                again = busy_used <= busy_retries
            else:
                used += 1
                again = e.kind in PASSING and used <= retries
            if not again:
                e.tries = tries
                raise
            sleep(min(20.0, wait * (busy_used if e.kind == 'busy' else used)))


# ---------- 一片的文字 -> 一句一句、每句的时间 ----------

def weight(clause):
    """一句话占多少「说话的时间」：汉字、数字一个算 1，英文字母一个算 0.4（一个英文词约两三个音节），至少 1。"""
    total = 0.0
    for ch in re.sub(SKIP_CHARS, '', clause):
        total += 0.4 if ch.isascii() and ch.isalpha() else 1.0
    return max(total, 1.0)


def clauses(text):
    return [c.strip() for c in BREAK.split(text) if c.strip()]


def voiced_clock(sound, a, b, quiet):
    """[a, b] 里有声的 10 毫秒格子（秒）的列表，用来把「说了多少比例」换成时间。"""
    lo, hi = int(a / mm.FRAME), min(len(sound.level), int(b / mm.FRAME) + 1)
    return [i * mm.FRAME for i in range(lo, hi) if sound.level[i] > quiet]


def db_at(sound, t):
    v = sound.at(t)
    return round(20 * math.log10(v / 32768.0), 1) if v > 0 else -96.0


SKIP_COST, LIMIT_COST = 0.15, 0.25   # 一个分界没找到停顿的代价；停顿的位置比例和估的比例差这么多以上，就不当成这个分界


def assign(targets, fracs):
    """几个分界各配哪一个停顿：targets 是每个分界估的位置（占这一片有声时间的比例），fracs 是这一片里各停顿的位置比例（从小到大）。
    停顿只能按顺序用一次，位置差得越多代价越大，差到 LIMIT_COST 以上不配；没配上的回 None。回 [停顿序号或 None]。"""
    n, m = len(targets), len(fracs)
    inf = float('inf')
    # best[i][j]：前 i 个分界配完，最后一个用到的停顿是 j（-1 是还没用过）的最小代价
    best = [[inf] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    best[0][0] = 0.0   # 下标 j + 1
    for i in range(1, n + 1):
        for last in range(m + 1):
            if best[i - 1][last] == inf:
                continue
            if best[i - 1][last] + SKIP_COST < best[i][last]:
                best[i][last], back[i][last] = best[i - 1][last] + SKIP_COST, (last, None)
            for j in range(last, m):   # 停顿 j（下标 j + 1）必须在上一个用过的（下标 last）后面
                gap = abs(fracs[j] - targets[i - 1])
                if gap < LIMIT_COST and best[i - 1][last] + gap < best[i][j + 1]:
                    best[i][j + 1], back[i][j + 1] = best[i - 1][last] + gap, (last, j)
    at = min(range(m + 1), key=lambda k: best[n][k])
    out = []
    for i in range(n, 0, -1):
        last, used = back[i][at]
        out.append(used)
        at = last
    return out[::-1]


def place(sound, a, b, texts, gaps, quiet, floor_start):
    """一片 [a, b] 里的几句话 -> ([[起, 止, 句, 后面的下刀点或 None]], 没找到停顿的分界时间点)。"""
    grid = voiced_clock(sound, a, b, quiet)
    if not grid or not texts:
        return [], []
    first, last = max(a, grid[0] - PAD, floor_start), min(b, grid[-1] + mm.FRAME + PAD)
    weights = [weight(t) for t in texts]
    whole, run, targets = sum(weights), 0.0, []
    for w in weights[:-1]:
        run += w
        targets.append(run / whole)
    inner = [g for g in gaps if a < (g[0] + g[1]) / 2 < b and g[0] > grid[0] and g[1] < grid[-1]]   # 头尾的静音不是句子之间的停顿
    import bisect
    fracs = [bisect.bisect_left(grid, (g[0] + g[1]) / 2) / len(grid) for g in inner]
    picked = assign(targets, fracs) if targets else []
    rows, tight, begin = [], [], first
    for k, text in enumerate(texts):
        if k == len(texts) - 1:
            end, nxt, at = last, None, None
        elif picked[k] is not None:
            g = inner[picked[k]]
            end, nxt, at = g[0], g[1], round((g[0] + g[1]) / 2, 3)
        else:
            end = nxt = grid[min(len(grid) - 1, int(len(grid) * targets[k]))]
            at = None
            tight.append(round(end, 3))
        end = max(end, begin)
        rows.append([round(begin, 3), round(end, 3), text, at])
        begin = max(nxt, end) if nxt is not None else end
    return rows, tight


# ---------- 主流程 ----------

def run(args):
    key = os.environ.get(KEY_ENV, '').strip()
    if not key:
        raise Fail('no_key', f'没有拿到 {NAME} 的 Key。')
    out = Path(args.output)
    cache = out.parent / 'deepseek_cache'
    with tempfile.TemporaryDirectory(prefix='ds_', dir=str(out.parent)) as tmp:
        tmp = Path(tmp)
        whole = tmp / 'whole.wav'
        mm.extract(args.input, whole)
        sound = mm.Sound(whole)
        quiet, _ = thresholds(sound)
        gaps = pauses(sound, quiet, INNER_GAP)
        cuts, hard = plan(sound, gaps)
        edges = [0.0] + cuts + [sound.seconds]
        pieces = []
        for k, (a, b) in enumerate(zip(edges, edges[1:])):
            voiced = voiced_clock(sound, a, b, quiet)
            if len(voiced) * mm.FRAME < MIN_VOICED:
                continue   # 一片里几乎没有声音：不送，不花钱
            p = tmp / f'part{k:03d}.wav'
            ta, tb = max(a, voiced[0] - EDGE), min(b, voiced[-1] + mm.FRAME + EDGE)   # 头尾的静音也是按秒收费的：不送
            sound.write(ta, tb, p)
            pieces.append((k, a, b, p, tb - ta))
        gate = Gate(args.workers)
        retried, sent = [], [0, 0.0]
        lock = threading.Lock()
        cache.mkdir(parents=True, exist_ok=True)

        def one(piece):
            _, a, b, p, dur = piece
            tag = hashlib.sha256(p.read_bytes()).hexdigest()[:32]
            saved = cache / (tag + '.txt')
            if saved.is_file():
                return saved.read_text(encoding='utf-8')
            text = ask_again(args.endpoint, key, p, args.timeout, gate, args.retries, args.busy_retries, args.retry_wait, time.sleep, retried)
            with lock:
                sent[0] += 1
                sent[1] += dur
            saved.write_text(text, encoding='utf-8')
            return text

        texts, first = {}, None
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futs = {pool.submit(one, pc): pc for pc in pieces}
            for f in concurrent.futures.as_completed(futs):
                pc = futs[f]
                try:
                    texts[pc[0]] = f.result()
                except Fail as e:
                    e.where = f'第 {pieces.index(pc) + 1} 片（共 {len(pieces)} 片，从 {pc[1]:.1f} 秒起，{pc[3].stat().st_size} 字节）'
                    first = first or e
                    pool.shutdown(wait=False, cancel_futures=True)   # 已经坏了就不再往外送新的，免得白花钱
                    break
            if first:
                raise first
        rows, tight, last_end = [], [], 0.0
        for k, a, b, _, _ in pieces:
            text = texts.get(k, '')
            sentences = clauses(text)
            got, loose = place(sound, a, b, sentences, gaps, quiet, last_end)
            if not got:
                continue
            tight += loose
            for n, (s, e, t, at) in enumerate(got):
                row = dict(start=s, end=e, text=t)
                if at is not None:
                    row['cut'] = dict(at=at, db=db_at(sound, at))
                rows.append(row)
            seam = round(b, 3)
            if b < sound.seconds and seam not in hard:   # 片与片之间是整条里挑出来的真停顿：这一片最后一句也有下刀点
                rows[-1]['cut'] = dict(at=seam, db=db_at(sound, seam))
            elif b < sound.seconds:
                tight.append(seam)
            last_end = rows[-1]['end']
        for i, r in enumerate(rows):   # 句子之间不许倒着走
            if i and r['start'] < rows[i - 1]['end']:
                r['start'] = rows[i - 1]['end']
                r['end'] = max(r['end'], r['start'])
    if os.environ.get('CREATOR_TRANSCRIBE_MODE', 'timed') == 'text':
        Path(str(out) + '.txt').write_text(''.join(r['text'] + '\n' for r in rows), encoding='utf-8')
    else:
        Path(str(out) + '.json').write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    notes = dict(chunks=len(pieces), seams=cuts, retried=retried, requests=sent[0], sent_seconds=round(sent[1], 1),
                 estimated=True, seconds=round(sound.seconds, 3))
    if os.environ.get('CREATOR_TRANSCRIBE_MODE', 'timed') != 'text':
        notes['tight'] = sorted(set(tight))
    Path(str(out) + '.notes.json').write_text(json.dumps(notes, ensure_ascii=False), encoding='utf-8')
    shutil.rmtree(cache, ignore_errors=True)   # 整条成功了：片的缓存不留


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument('input')
    ap.add_argument('output')
    ap.add_argument('--endpoint', required=True)
    ap.add_argument('--timeout', type=float, default=120.0)
    ap.add_argument('--workers', type=int, default=3)
    ap.add_argument('--retries', type=int, default=2)
    ap.add_argument('--busy-retries', type=int, default=6)
    ap.add_argument('--retry-wait', type=float, default=3.0)
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        return EXIT['usage']
    if not args.endpoint.startswith(('https://', 'http://127.0.0.1:', 'http://localhost:')):
        sys.stderr.write('地址只收 https（本机测试除外）。\n')
        return EXIT['usage']
    try:
        run(args)
    except Fail as e:
        lines = [str(e), f'地址：{urllib.parse.urlsplit(args.endpoint).netloc}{urllib.parse.urlsplit(args.endpoint).path}']
        lines += [e.where] if e.where else []
        lines += e.tries or ([e.detail] if e.detail else [])
        text = '\n'.join(lines) + '\n'
        key = os.environ.get(KEY_ENV, '').strip()
        sys.stderr.write(text.replace(key, '***') if key else text)
        return EXIT[e.kind]
    return 0


if __name__ == '__main__':
    sys.exit(main())
