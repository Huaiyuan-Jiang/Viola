"""MiniMax 套餐的语音转写（asr-1.0），按 material 的转写命令约定出结果。只用标准库和 ffmpeg。

    python -B asr_minimax.py 录音或视频 输出前缀 --endpoint 地址 [--model asr-1.0] [--chunk 480] [--timeout 300] [--workers 3]

- Key 只从环境变量 CREATOR_MINIMAX_KEY 读（hear.py 起这个脚本时放进它自己的环境），不写文件、不打出来。
- 先用 ffmpeg 只抽声音（-vn）成 16 kHz 单声道 wav；接口一次最多收 500 秒，所以超过 --chunk 秒的录音在停顿处切片，
  每片的时间加上片头的位置再拼回去。
- timed（环境变量 CREATOR_TRANSCRIBE_MODE 不是 text 时）：写 输出前缀.json，[{start, end, text}]，按标点断句。
  另写 输出前缀.notes.json：{"tight": [秒...], "chunks": 片数, "seams": [切点秒...]}。tight 是前后两句连着说、
  刀口附近找不到静处的分界（下一句的开始时间），在那里下刀会切到字。找得到静处的，两句的分界挪到最静的那一点上。
- text：写 输出前缀.txt，一句一行。
- 出错时 stderr 写一句不带 Key 的话，退出码说明是哪一种（见 EXIT），hear.py 按退出码告诉用户。
- 录音还没开始送就断的（连不上）和对方说请求太多的（对方明确没收，不扣费；见 PASSING）：这一片隔几秒再送，最多再送 --retries 次（默认 2），
  每次多等一些（--retry-wait 秒乘第几次）；同时送的别的片不受影响，只再送失败的那一片。
- 录音开始送以后断了、没等到回话、对方报错的，不再送：对方可能已经收到，也可能已经扣费，要不要再转由用户定。
"""
import argparse
import array
import concurrent.futures
import contextlib
import http.client
import importlib.util
import io
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from pathlib import Path

NOWIN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
KEY_ENV = 'CREATOR_MINIMAX_KEY'
EXIT = dict(usage=2, media=3, no_key=20, refused=21, quota=22, offline=23, timeout=24, busy=25, odd=26, server=27, stopped=28, unknown=29, empty=32)
PASSING = ('offline', 'busy')   # 隔几秒再送这一片的毛病：没送出去的，和对方明确没收的（请求太多）。开始送以后断了、没等到回话、对方报错，说不准做没做，只送一次
SR = 16000
FRAME = 0.01            # 量音量的步长（秒）
WIN = 0.02              # 每一步量多宽
SNAP = 0.15             # 连着说的分界，在前后多少秒里找最静的点
QUIET = 0.25            # 比讲话音量中位数的多少倍算静
TIGHT_GAP = 0.12        # 两句之间的空隙不到这么多秒算连着说
MOST_QUIET = 600        # 中间断过的 ts、mpg 要补的静音，加起来超过这么多秒就不送出去：静音也按时长收费
EMPTY = '没有送去转写：这份素材能正常看，只是中间断开的时间加起来超过 10 分钟，空着的也会按时长收费。请先跟小薇说「把这份素材转成 mp4，换掉时间线上原来的」，转好后空着的时间没了，就可以转写了。'
MAX_CHARS = 24          # 一句最多多少个字，超过就在字间空隙最大处断开
BREAK = re.compile(r'[。？！?!，,；;：:]$')


class Fail(Exception):
    def __init__(self, kind, text, detail=''):
        super().__init__(text)
        self.kind, self.detail, self.tries, self.where = kind, detail, [], ''   # detail：底下的异常或对方的原话；tries：每次的 detail


def _beside(name):
    """同一个文件夹里的 consent.py、edges.py：这个脚本被隔离模式（-I）起来时不能靠 import 找它们，按路径载入。"""
    try:
        return importlib.import_module('.' + name, __package__ or '')
    except (ImportError, TypeError, ValueError):
        spec = importlib.util.spec_from_file_location('creator_asr_' + name, Path(__file__).with_name(name + '.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


holes = _beside('edges').holes
permitted = _beside('consent').permitted   # 每送一片以前问一次：用户改成不发就立刻停；一时读不出来就等，不停


def _why(e):
    """底下的异常写成一行：类型、原因（URLError 里包着的那一层也写出来）。"""
    inner = getattr(e, 'reason', None)
    text = f'{type(e).__name__}: {e}'
    if inner is not None and not isinstance(inner, str):
        text += f'（底下是 {type(inner).__name__}: {inner}）'
    return text[:400]


def _net(endpoint):
    """连不上、等太久时再写两样，好分清是哪一段路出的事：走没走代理（只写代理的主机和端口，不写账号密码）、主机名解析到了哪些地址。"""
    host = urllib.parse.urlsplit(endpoint).hostname or ''
    try:
        proxy = urllib.request.getproxies().get(urllib.parse.urlsplit(endpoint).scheme)
        way = f'经代理 {urllib.parse.urlsplit(proxy).hostname}:{urllib.parse.urlsplit(proxy).port}' if proxy and not urllib.request.proxy_bypass(host) else '不经代理'
    except Exception as e:   # 读代理设置本身出错也照实写，不挡住报错
        way = f'代理设置读不出（{type(e).__name__}）'
    try:
        ips = sorted({a[4][0] for a in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)})
        dns = '、'.join(ips[:6])
    except OSError as e:
        dns = f'解析不出（{type(e).__name__}: {e}）'
    return f'；{way}；{host} 解析到 {dns}'[:300]


# ---------- 声音 ----------

def extract(src, dst):
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-dts_delta_threshold', '1000000', '-i', str(src), '-vn', '-ac', '1', '-ar', str(SR), '-c:a', 'pcm_s16le', str(dst)]
    env = {k: v for k, v in os.environ.items()
           if k.upper() in ('PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'PATHEXT', 'LANG', 'LC_ALL')}
    empty = holes(src, env)
    if sum(long for _, long in empty) > MOST_QUIET:
        raise Fail('empty', EMPTY)
    try:
        done = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NOWIN, timeout=1800, env=env)
    except FileNotFoundError:
        raise Fail('media', '找不到 ffmpeg，抽不出声音。')
    except subprocess.TimeoutExpired:
        raise Fail('media', '抽声音超过 30 分钟没完成。')
    if done.returncode or not dst.is_file() or dst.stat().st_size <= 44:
        said = ' '.join((done.stderr or b'').decode('utf-8', 'replace').split())
        raise Fail('media', '这份文件抽不出声音（ffmpeg 报错或者没有声音轨）。', f'抽声音这一步，ffmpeg 退出码 {done.returncode}：{said[-300:]}')
    if empty:
        still(dst, empty)


def still(path, empty):
    """中间断过的地方补上那么长的静音（edges.holes 量出来的），后面的字才落在画面那一刻。"""
    more = path.with_name(path.stem + '_补.wav')
    with wave.open(str(path), 'rb') as r, wave.open(str(more), 'wb') as w:
        w.setparams(r.getparams())

        def copy(count):
            while count > 0 and (raw := r.readframes(min(SR, count))):
                w.writeframesraw(raw)
                count -= SR
        done = 0
        for at, long in empty:
            here = min(r.getnframes(), round(at * SR))
            copy(here - done)
            done = here
            for left in range(round(long * SR), 0, -SR):
                w.writeframesraw(bytes(2 * min(SR, left)))
        copy(r.getnframes() - done)
    more.replace(path)


class Sound:
    """16 kHz 单声道 16 位 wav：按 10 毫秒一步的音量，切片写出。"""

    def __init__(self, path):
        self.path = path
        step = int(FRAME * SR)
        dot = getattr(math, 'sumprod', None)
        blocks = []
        with wave.open(str(path), 'rb') as w:
            self.n = w.getnframes()
            for pos in range(0, self.n, SR):
                raw = w.readframes(min(SR, self.n - pos))
                samples = array.array('h', raw)
                if sys.byteorder == 'big':
                    samples.byteswap()
                for i in range(0, len(samples), step):
                    seg = samples[i:i + step]
                    blocks.append(dot(seg, seg) if dot else sum(x * x for x in seg))
        self.seconds = self.n / SR
        width = max(1, int(round(WIN / FRAME)))
        self.level = [math.sqrt(sum(blocks[i:i + width]) / (width * step)) for i in range(max(1, len(blocks) - width + 1))]

    def at(self, t):
        i = int(round(t / FRAME))
        return self.level[min(max(i, 0), len(self.level) - 1)] if self.level else 0.0

    def quietest(self, a, b, smooth=1):
        """[a, b] 里最静的一点（秒）和它的音量；smooth 是左右各取几步一起平均（找长一点的停顿）。"""
        lo, hi = max(0, int(a / FRAME)), min(len(self.level) - 1, int(b / FRAME))
        best, at = None, a
        for i in range(lo, hi + 1):
            part = self.level[max(0, i - smooth):i + smooth + 1]
            v = sum(part) / len(part)
            if best is None or v < best:
                best, at = v, i * FRAME + WIN / 2
        return at, (best if best is not None else 0.0)

    def write(self, a, b, dst):
        i, j = int(a * SR), min(self.n, int(b * SR))
        with wave.open(str(self.path), 'rb') as source, wave.open(str(dst), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            source.setpos(i)
            for pos in range(i, j, SR):
                w.writeframesraw(source.readframes(min(SR, j - pos)))


def plan(sound, chunk):
    """切点：每片不超过 chunk 秒，切在这一片后四分之一里最长、最静的停顿上。"""
    cuts, start = [], 0.0
    while sound.seconds - start > chunk:
        at, _ = sound.quietest(start + chunk * 0.75, start + chunk - 0.5, smooth=15)
        cuts.append(round(at, 3))
        start = at
    return cuts


# ---------- 接口 ----------

def form(fields, file_path):
    edge = uuid.uuid4().hex
    body = []
    for k, v in fields.items():
        body.append(f'--{edge}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode('utf-8'))
    body.append(f'--{edge}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode('utf-8'))
    body.append(Path(file_path).read_bytes())
    body.append(f'\r\n--{edge}--\r\n'.encode('utf-8'))
    return b''.join(body), f'multipart/form-data; boundary={edge}'


def classify(status, data):
    """接口的回话 -> Fail 或 None（成功）。status 是 HTTP 状态码，data 是解析出来的 json（可能是 None）。"""
    base = data.get('base_resp') if isinstance(data, dict) else None
    code = base.get('status_code') if isinstance(base, dict) else None
    msg = str(base.get('status_msg', '')) if isinstance(base, dict) else ''
    if status in (401, 403) or code in (1004, 2049, 1000004):
        return Fail('refused', f'MiniMax 不收这把 Key 做转写（HTTP {status}，状态 {code}）。')
    if status == 402 or code in (1008, 2056) or re.search(r'(?i)balance|quota|余额|额度', msg):
        return Fail('quota', f'MiniMax 说额度或余额不够（HTTP {status}，状态 {code}）。')
    if status == 429 or code in (1002, 1039):
        return Fail('busy', f'MiniMax 说请求太多（HTTP {status}，状态 {code}）。')
    if status == 413 or status == 400:
        return Fail('odd', f'MiniMax 不收这一片录音（HTTP {status}，状态 {code}）。')
    if status >= 500:
        return Fail('server', f'MiniMax 那边出错（HTTP {status}）。')
    if status != 200 or (code not in (None, 0)):
        return Fail('odd', f'MiniMax 回了没见过的结果（HTTP {status}，状态 {code}）。')
    return None


class _Sound(io.BytesIO):
    """要送出去的一片录音。连接建好、开始往外送的时候才会来读它，读过就算开始送了。"""
    began = False

    def read(self, *size):
        self.began = True
        return super().read(*size)


def post(name, endpoint, key, body, kind, timeout):
    """把一片录音送给 name，交回 (HTTP 状态码, 回话)。两家都走这里。
    录音还没开始送就断的是 offline，可以再试。开始送以后断的是 unknown，没等到回话的是 timeout：对方可能收到了，也可能扣了费。"""
    sound = _Sound(body)
    req = urllib.request.Request(endpoint, data=sound, method='POST',
                                 headers={'Authorization': f'Bearer {key}', 'Content-Type': kind, 'Content-Length': str(len(body))})
    if not permitted(name):
        raise Fail('stopped', '未获准发送声音，已停止转写。')
    check_batch()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read() or b''
        except (OSError, http.client.HTTPException):
            return e.code, b''  # 已经拿到状态码，读说明时断线也照拒收处理。
    except urllib.error.URLError as e:   # 建连接、往外送这一段出的错
        if not sound.began:
            raise Fail('offline', f'连不上 {name}（没有网络，或者网络不通）。', _why(e) + _net(endpoint))
        error = e.reason
    except (OSError, http.client.HTTPException) as e:   # 送完以后，等回话、读回话时出的错
        error = e
    if isinstance(error, TimeoutError):
        raise Fail('timeout', f'一片录音 {timeout:g} 秒内没等到 {name} 的回话。', _why(error) + _net(endpoint))
    raise Fail('unknown', '连接中断，录音可能已经送达。已停止重试，请核对账单。', _why(error))


def ask(endpoint, key, model, wav, timeout):
    body, kind = form(dict(model=model, response_format='verbose_json', timestamp_level='word'), wav)
    status, raw = post('MiniMax', endpoint, key, body, kind, timeout)
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError):
        data = None
    bad = classify(status, data)
    if bad:
        base = data.get('base_resp') if isinstance(data, dict) else None
        bad.detail = f'HTTP {status}' + (f'，对方说：{str(base)[:300]}' if base else f'，回了 {len(raw)} 字节')
        raise bad
    segs = data.get('segments') if isinstance(data, dict) else None
    if not isinstance(segs, list) or not all(isinstance(s, dict) and isinstance(s.get('text'), str) for s in segs):
        if isinstance(data, dict) and isinstance(data.get('text'), str) and not data['text'].strip():
            return []   # 这一片没人说话
        raise Fail('odd', 'MiniMax 回的结果里没有带时间的字，认不出来。')
    out = []
    for s in segs:
        try:
            a, b = float(s['start']), float(s['end'])
        except (KeyError, TypeError, ValueError):
            raise Fail('odd', 'MiniMax 回的结果里有字没带时间，认不出来。')
        if not (math.isfinite(a) and math.isfinite(b)) or a < 0 or b < a:
            raise Fail('odd', 'MiniMax 回的时间不对（负数或者结束早于开始）。')
        out.append((s['text'].strip(), a, b))
    return out


# 每个线程池共享一次转写的拒收状态。工作线程在交还名额之前就关掉后续请求。
_batch = threading.local()


@contextlib.contextmanager
def pool_for(workers, out):
    stop, outcomes = threading.Event(), []

    def init():
        _batch.stop, _batch.outcomes = stop, outcomes

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers), initializer=init) as pool:
            yield pool, outcomes
    finally:
        # 等在途的也结束再统计。失败时没有转写正文，也要能查清交出去几次。
        record = Path(str(out) + '.requests.json')
        temp = record.with_name(record.name + '.' + uuid.uuid4().hex)
        with temp.open('x', encoding='utf-8') as file:
            json.dump(totals(outcomes), file)
        temp.replace(record)


def totals(outcomes):
    return dict(requests=len(outcomes), confirmed=outcomes.count('ok'),
                rejected=sum(x in ('quota', 'refused', 'busy') for x in outcomes))


def check_batch():
    stop = getattr(_batch, 'stop', None)
    if stop and stop.is_set():
        raise concurrent.futures.CancelledError()


def guarded(send, *args):
    check_batch()
    try:
        result = send(*args)
        if hasattr(_batch, 'outcomes'):
            _batch.outcomes.append('ok')
        return result
    except Fail as error:
        if hasattr(_batch, 'outcomes') and error.kind not in ('stopped', 'offline'):   # 没送出去的不是一次请求，不会扣费
            _batch.outcomes.append(error.kind)
        if error.kind not in PASSING and hasattr(_batch, 'stop'):
            _batch.stop.set()
        raise


def ask_again(endpoint, key, model, wav, timeout, retries=2, wait=3.0, sleep=time.sleep, log=None):
    return resend(ask, (endpoint, key, model, wav, timeout), wav, retries, wait, sleep, log)


def resend(send, args, wav, retries, wait, sleep, log, gate=None, busy_retries=None):
    """送一片，一时的毛病隔几秒再送，最多再送 retries 次，等的时间一次比一次长；最后一次的毛病原样抛出。两家都走这里。
    gate 是管同时送几片的（请求太多就少送一片）；busy_retries 给了，请求太多的另算次数。"""
    tries, spent = [], dict(busy=0, other=0)
    while True:
        started = time.monotonic()
        try:
            with gate or contextlib.nullcontext():
                got = guarded(send, *args)
            if gate:
                gate.ok()
            if tries and log is not None:
                log.append(f'{Path(wav).stem}：' + '；'.join(tries) + f'；第 {len(tries) + 1} 次成了')
            return got
        except Fail as e:
            tries.append(f'第 {len(tries) + 1} 次（用了 {time.monotonic() - started:.1f} 秒）：{e.kind}，{e.detail or e}')
            if gate and e.kind == 'busy':
                gate.slow()
            count = 'busy' if e.kind == 'busy' and busy_retries is not None else 'other'
            spent[count] += 1
            if e.kind not in PASSING or spent[count] > (busy_retries if count == 'busy' else retries):
                if hasattr(_batch, 'stop'):
                    _batch.stop.set()   # 这一片用尽重试仍没成，整条已经不成了，后面的片段不再送
                e.tries = tries
                raise
            sleep(min(20.0, wait * spent[count]))


# ---------- 断句、靠静处 ----------

def sentences(units):
    """units: [(字, 起, 止)]（整段录音的时间）。按句末和句中标点断开，太长的在字间空隙最大处断开。"""
    out, cur = [], []
    for u in units:
        if not u[0]:
            continue
        cur.append(u)
        if BREAK.search(u[0]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    done = []
    for s in out:
        while sum(len(re.sub(r'[^\w]', '', u[0])) or 1 for u in s) > MAX_CHARS and len(s) > 2:
            gaps = [(s[k + 1][1] - s[k][2], k) for k in range(len(s) // 3, len(s) - 1 - len(s) // 3)]
            k = max(gaps)[1] if gaps else len(s) // 2
            done.append(s[:k + 1])
            s = s[k + 1:]
        done.append(s)
    return done


def join_text(s):
    t = ''
    for u, _, _ in s:
        if t and re.match(r'[A-Za-z0-9]', u) and re.search(r'[A-Za-z0-9.%]$', t):
            t += ' '
        t += u
    return t


def settle(groups, sound):
    """每句 {start, end, text}；连着说的分界挪到最静的点上，找不到静处的记进 tight。"""
    rows = [dict(start=g[0][1], end=g[-1][2], text=join_text(g), first_end=g[0][2], last_start=g[-1][1]) for g in groups]
    inside = sorted(sound.at(t) for r in rows for t in _spread(r['start'], r['end']))
    speech = inside[len(inside) // 2] if inside else 0.0
    tight = []
    for a, b in zip(rows, rows[1:]):
        if b['start'] - a['end'] >= TIGHT_GAP:
            continue
        lo = max(a['last_start'] + 0.03, min(a['end'], b['start']) - SNAP)
        hi = min(b['first_end'] - 0.03, max(a['end'], b['start']) + SNAP)
        if hi > lo:
            at, v = sound.quietest(lo, hi)
            if speech > 0 and v <= QUIET * speech:
                a['end'] = b['start'] = round(at, 3)
                continue
        tight.append(round(b['start'], 3))
    for r in rows:
        r['start'], r['end'] = round(r['start'], 3), round(max(r['end'], r['start']), 3)
    return [dict(start=r['start'], end=r['end'], text=r['text']) for r in rows], tight


def _spread(a, b, n=5):
    return [a + (b - a) * (k + 0.5) / n for k in range(n)] if b > a else []


# ---------- 主流程 ----------

def run(args):
    key = os.environ.get(KEY_ENV, '').strip()
    if not key:
        raise Fail('no_key', '没有拿到 MiniMax 套餐的 Key。')
    out = Path(args.output)
    with tempfile.TemporaryDirectory(prefix='mm_', dir=str(out.parent)) as tmp:   # 不挪出去：切开的声音只在这里用，字另写到外面
        tmp = Path(tmp)
        whole = tmp / 'whole.wav'
        extract(args.input, whole)
        sound = Sound(whole)
        cuts = plan(sound, args.chunk)
        edges = [0.0] + cuts + [sound.seconds]
        pieces = []
        for k, (a, b) in enumerate(zip(edges, edges[1:])):
            p = tmp / f'part{k:03d}.wav'
            sound.write(a, b, p)
            pieces.append((a, p))
        results, retried = [None] * len(pieces), []
        with pool_for(args.workers, out) as (pool, outcomes):
            futs = {pool.submit(ask_again, args.endpoint, key, args.model, p, args.timeout, args.retries, args.retry_wait, time.sleep, retried): k
                    for k, (_, p) in enumerate(pieces)}
            first = None
            for f in concurrent.futures.as_completed(futs):
                k = futs[f]
                try:
                    results[k] = f.result()
                except concurrent.futures.CancelledError:
                    continue
                except Fail as e:
                    e.where = f'第 {k + 1} 片（共 {len(pieces)} 片，从 {pieces[k][0]:.1f} 秒起，{pieces[k][1].stat().st_size} 字节）'
                    first = first or e
            if first:
                raise first
        units = []
        for (offset, _), got in zip(pieces, results):
            units += [(t, round(a + offset, 3), round(b + offset, 3)) for t, a, b in got]
        rows, tight = settle(sentences(units), sound)
    if os.environ.get('CREATOR_TRANSCRIBE_MODE', 'timed') == 'text':
        Path(str(out) + '.txt').write_text(''.join(r['text'] + '\n' for r in rows), encoding='utf-8')
    else:
        Path(str(out) + '.json').write_text(json.dumps(rows, ensure_ascii=False), encoding='utf-8')
    notes = dict(chunks=len(pieces), seams=cuts, retried=retried, **totals(outcomes))   # retried：哪一片先没成、后来成了（给修的人看）
    if os.environ.get('CREATOR_TRANSCRIBE_MODE', 'timed') != 'text':
        notes['tight'] = tight
    Path(str(out) + '.notes.json').write_text(json.dumps(notes, ensure_ascii=False), encoding='utf-8')


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):   # the plugin reads what this prints as UTF-8, whatever the console's own code page is
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument('input')
    ap.add_argument('output')
    ap.add_argument('--endpoint', required=True)
    ap.add_argument('--model', default='asr-1.0')
    ap.add_argument('--chunk', type=float, default=480.0)
    ap.add_argument('--timeout', type=float, default=300.0)
    ap.add_argument('--workers', type=int, default=3)
    ap.add_argument('--retries', type=int, default=2)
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
    except Fail as e:   # 第一行是大白话；下面几行给用户和修的人看：地址、哪一片、每次怎么没成（hear.py 存进 转写命令的报错.txt，不交给 AI）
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
