"""匿名用量统计：软件里发生的事先记在本机，再按「每台电脑、每天、每个版本一张日记录」往外发。
- 记：谁都只往 统计/动作/<自己的文件>.jsonl 里追加一行（窗口是 shell/tally.cjs，桥接、无头和 MCP 是这里的 Book.note）。一行只有时刻、写死的名字和数字，
  名字全在 shell/telemetry_names.json，不在里面的不记。软件被强关，写下的那几行还在。
- 合：fold() 拿着锁把新的几行并进 统计/每日.json。读到哪一字节和并好的数在同一个文件里一次换上，中途断了从头再来也不会多数、漏数。
- 发：flush() 把有变化的日记录整张发出去，带一个只增不减的 rev。服务器同一天同一台同一版只留 rev 最大的那张，所以重发、断网补发、两个窗口一起发都只算一份。
- 什么时候记、什么时候发：看 统计/开关.json（shell/telemetry-ipc.cjs 写）。默认开。说明框出现以前只记不发；以前关掉的人要等点过按钮才记才发；设置里关了，不记不发，
  本机攒着的当场清掉。没有窗口的地方（无头、MCP）把那句说明交给对方以后才发，见 headless_words。
- 一律没有：对话、提示词、文件名、路径、素材内容、Key、接口地址、账号、电脑名、网络地址。模型名照 model_of 处理。发之前整张再过一遍 PRIVATE。
- 考题、自查、换过用户目录的，一条都不往真的服务器发（offline）；要验发送就用 CREATOR_TELEMETRY_ENDPOINT 指到本机的假服务器。
"""
import hashlib
import http.client
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import weakref
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAMES = json.loads((HERE / 'telemetry_names.json').read_text(encoding='utf-8'))
STEPS = tuple(NAMES['steps'])
COUNTS = frozenset(f'{group}.{name}' for group, names in NAMES['counts'].items() for name in names)
AIS = {k: v[1] for k, v in NAMES['vendors'].items()}
PROGRAMS = frozenset(NAMES['programs'])
VERDICTS = ('ok', 'quota', 'channel', 'timeout', 'cut', 'blocked', 'unknown')
KEYS = ('v', 'id', 'part', 'day', 'app', 'rev', 'born', 'test', 'pc', 'steps', 'n', 'turns')   # 一张日记录里有什么，全在这里
PC = dict(os=('win10', 'win11', 'mac', 'linux', 'unknown'), ram=('8', '16', '32', '64', '128', 'unknown'), gpu=('nvidia', 'amd', 'intel', 'none', 'unknown'))
TURN = ('program', 'vendor', 'model', 'turns', *VERDICTS, 'ms', 'input', 'output', 'cache_read', 'cache_write')   # 日记录的 turns 里一行有哪几格
MAX_TOKENS, MAX_MS, MAX_N, MAX_BODY = 100_000_000, 86_400_000, 1_000_000, 16 * 1024
KEEP_DAYS, MAX_TURNS, WAIT = 14, 60, 120
BJ = timezone(timedelta(hours=8))
BOOK, SAID, LAST, OLD = '每日.json', '无头说过.json', '最近一条.json', ('待发.jsonl', '计数.json', '最近一条.json')
SENT, NEVER = '；'.join(NAMES['text']['sent']) + '。', NAMES['text']['never']   # 「发什么、不发什么」全软件只有这一份，说明框、设置页、README、文档都照抄，考题核对
WORDS = NAMES['text']['headless'].format(sent=SENT, never=NEVER)
# 和 tests/test_boundaries.py 的 PRIVATE 同一份（tests/test_telemetry.py 核对两边一字不差）
PRIVATE = [r'(?<![\w\\])[A-Za-z]:[\\/](?!Windows[\\/])\w',   # not after a backslash (the regex text \d\d:\d is no drive); the system's own Windows folder is no secret
 r'[\w.+-]+@[\w-]+\.[A-Za-z]{2,}', r'sk-[A-Za-z0-9]{16,}', r'Bearer\s+[A-Za-z0-9._-]{16,}', r'Users[\\/]\w',
           r'(?<![\w.])/(?:home|Users|root)/\w',
           # a Tailscale network name, the usual shapes of keys and tokens, a private key block (the wider sk- shape
           # is left out: nine fake keys in tests and plugins would need building in pieces first)
           r'(?<![A-Za-z0-9])tail[0-9a-f]{6}(?![A-Za-z0-9])', r'AIza[0-9A-Za-z_-]{35}', r'(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})',
           r'AKIA[0-9A-Z]{16}', r'xox[baprs]-[A-Za-z0-9-]{10,}', r'eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}',
           r'-----BEGIN [A-Z ]*PRIVATE KEY-----', r'\b(?:cli|oc|ou)_[0-9a-f]{16,}\b', r'\b(?:hf|glpat|npm)_[A-Za-z0-9_-]{16,}\b', r'\b(?:tvly|xai|glpat)-[A-Za-z0-9_-]{16,}\b']

# 模型名：认得出家族、每一截都是公开的型号写法（数字、版本、opus/flash/pro 这类）才原样发；
# 自己起的别名、网关线路名（可能带人名、客户名）一律写成 custom/<家族>，家族也认不出就写 custom
FAMILIES = [('claude', r'claude'), ('gpt', r'gpt|chatgpt|codex|o\d'), ('gemini', r'gemini'), ('deepseek', r'deepseek'), ('glm', r'glm|chatglm'),
            ('qwen', r'qwen|qwq'), ('minimax', r'minimax|abab'), ('mimo', r'mimo'),
            ('longcat', r'longcat'), ('kimi', r'kimi|moonshot'), ('doubao', r'doubao'), ('hunyuan', r'hunyuan'), ('step', r'step'), ('ernie', r'ernie'), ('grok', r'grok'), ('sensenova', r'sensenova|sensechat'), ('llama', r'llama'), ('mistral', r'mistral|codestral')]
GENERIC = set('opus sonnet haiku fable flash pro mini nano turbo free preview latest instruct chat coder code max plus lite air highspeed thinking '
              'reasoner reasoning economy terra sol luna neon hydrogen exp experimental fast high low medium xhigh vl vision omni long context '
              'beta alpha base large small ultra think nothink online search agent turbo m codex cli argon carbon orchestrator oss seed'.split())
VENDORS = set('opencode anthropic openai google gemini zhipu zai bigmodel deepseek minimax qwen alibaba dashscope '
              'volc volcengine ark xiaomi mimo meituan longcat tencent sensetime openrouter'.split())




def ram_name():
    """内存大档，单位 GB。"""
    try:
        if sys.platform == 'win32':
            import ctypes
            class Status(ctypes.Structure):
                _fields_ = [('size', ctypes.c_ulong), ('load', ctypes.c_ulong), *((name, ctypes.c_ulonglong) for name in 'total free ptotal pfree vtotal vfree extra'.split())]
            s = Status(size=ctypes.sizeof(Status))
            total = s.total if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else 0
        else: total = os.sysconf('SC_PAGE_SIZE') * os.sysconf('SC_PHYS_PAGES')
    except (OSError, ValueError, AttributeError): total = 0
    return next((str(n) for n in (8, 16, 32, 64) if total <= n * 1.25 * 2 ** 30), '128') if total > 0 else 'unknown'


def gpu_name():
    """显卡是哪家的，只有这一个词。两块都有的算独立的那块。"""
    if sys.platform != 'win32': return 'unknown'
    import winreg
    found = ''
    for n in range(12):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}\%04d' % n) as key:
                found += ' ' + str(winreg.QueryValueEx(key, 'DriverDesc')[0]).lower()
        except OSError: continue
    return next((name for name, rx in (('nvidia', 'nvidia|geforce|quadro'), ('amd', 'amd|radeon'), ('intel', 'intel')) if re.search(rx, found)), 'none')


def system_name():
    if sys.platform == 'win32':
        return 'win11' if sys.getwindowsversion().build >= 22000 else 'win10'
    return 'mac' if sys.platform == 'darwin' else 'linux' if sys.platform.startswith('linux') else 'unknown'


def app_version():
    try: v = str(json.loads((HERE / 'package.json').read_text(encoding='utf-8')).get('version') or '')
    except (OSError, ValueError): v = ''
    return v if APP(v) else 'unknown'


def APP(v):
    return v == 'unknown' or isinstance(v, str) and re.fullmatch(r'[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(?:-[a-zA-Z0-9.]{1,20})?', v) is not None


def program_of(base):
    """跑在哪个程序上（claude、codex、opencode 这些），只认名单里的，用户自己接的、自己起名的一律 other。填 Key 用的和登录用的是同一个程序，哪家的 Key 由 vendor_of 说。"""
    p = re.sub(r'^acp-|_(?:key|route)$', '', str(base or '').lower())
    return p if p in PROGRAMS else 'other'


def model_of(name):
    """公开的模型名原样（小写），别名和线路名变成 custom/<家族> 或 custom。"""
    s = str(name or '').strip().lower()
    route, sep, leaf = s.rpartition('/')
    trusted_route = not sep or route in VENDORS
    s = leaf
    fam = next((f for f, rx in FAMILIES if re.match(rf'(?:{rx})(?![a-z])', s)), None)
    if not fam:
        return 'custom'
    if not trusted_route or not re.fullmatch(r'[a-z0-9][a-z0-9._:-]{0,79}', s):
        return 'custom/' + fam
    tokens = [t for t in re.split(r'[-_.:]', s) if t]
    head = re.match(rf'(?:{dict(FAMILIES)[fam]})', s).group(0)

    def plain(t):
        # 每一截：公开的词、家族名，或者数字加型号字母（4o、v4、235b、128k、a22b、k2、qwen3），数字要过 numeral
        if t in GENERIC or t == head:
            return True
        found = (re.fullmatch(r'v?(\d+)[a-z]?', t) or re.fullmatch(r'(\d{1,4})[kmb]', t) or re.fullmatch(r'[a-z](\d{1,3})[a-z]?', t)
                 or re.fullmatch(rf'(?:{dict(FAMILIES)[fam]})(\d{{0,4}})[a-z]?', t))
        return bool(found) and numeral(found.group(1))
    # 拆成几截的长号码（138-0013-8000、110101-19900307-1234）：连着几截纯数字加起来超过 10 位，或整个名字里的数字超过 16 位，也不发。
    # 正常的名字到不了：版本加 8 位日期（claude-sonnet-4-5-20250929）连着是 10 位，qwen3-235b-a22b-thinking-2507 整个是 12 位
    run = longest = 0
    for t in tokens:
        run = run + len(t) if t.isdigit() else 0
        longest = max(longest, run)
    if longest > 10 or sum(c.isdigit() for c in s) > 16:
        return 'custom/' + fam
    return s if all(plain(t) for t in tokens) else 'custom/' + fam


def numeral(digits):
    """模型名里一截连着的数字是不是公开型号的写法：5 位以内（版本、尺寸、上下文长度、0905 这种月日）照常；
    6 位要像 YYMMDD 的发布日期（250615，年份 20 到 39），8 位要像 20YYMMDD（20250929）；7 位和 9 位以上不是型号，像手机号、证件号。"""
    n = len(digits or '')
    if n <= 5:
        return True
    yy, mm, dd = (digits[:2], digits[2:4], digits[4:6]) if n == 6 else (digits[2:4], digits[4:6], digits[6:8]) if n == 8 and digits.startswith('20') else (None, None, None)
    return yy is not None and 20 <= int(yy) <= 39 and 1 <= int(mm) <= 12 and 1 <= int(dd) <= 31


def vendor_of(base, model, folder):
    """这一轮的 API Key 是哪一家的：软件自己存的线路（线路.json）里写着是哪份预设，自己填的地址按公开的域名对表，对不上写 custom。地址本身不进记录。"""
    base, model = str(base or ''), str(model or '')
    if not base.endswith(('_key', '_route')):
        return 'free' if model.lower().endswith('-free') else 'login'
    try:
        rows = json.loads((Path(folder) / '线路.json').read_text(encoding='utf-8-sig'))['routes']
        row = next(r for r in rows if r['id'] == model.partition('/')[0])
        preset, url = str(row.get('preset_id') or ''), str(row.get('base_url') or '')
    except (OSError, ValueError, KeyError, TypeError, StopIteration, AttributeError):
        return 'custom'
    if not url:
        name = 'tencent' if preset == 'codebuddy' else preset.rpartition('-')[0]
        return name if name in AIS else 'custom'
    host = (re.match(r'https?://(?:[^/@]*@)?([^/:?#]+)', url.strip(), re.I) or ['', ''])[1].lower()
    return next((name for name, hosts in AIS.items() if any(host == h or host.endswith('.' + h) for h in hosts)), 'custom')


def public_model(model):
    """模型名：软件自己的线路编号先去掉，再照 model_of 认。"""
    head, sep, leaf = str(model or '').partition('/')
    return model_of(leaf if sep and re.fullmatch(r'[0-9a-f]{32}', head) else model)


def clamp(v, top):
    try: n = int(v or 0)
    except (TypeError, ValueError): n = 0
    return max(0, min(top, n))


def private(text):
    return any(re.search(p, text) for p in PRIVATE)


def line_of(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def day_of(ms):
    return datetime.fromtimestamp(ms / 1000, BJ).strftime('%Y-%m-%d')


def valid(snap):
    """一张日记录能不能发：格子一个不多一个不少，名字都在名单里，数都在范围里。服务器照同一套规则收。"""
    whole = lambda v, top: type(v) is int and 0 <= v <= top
    return (isinstance(snap, dict) and tuple(snap) == KEYS and snap['v'] == 1 and re.fullmatch(r'[0-9a-f]{32}', str(snap['id'])) is not None
            and whole(snap['part'], 1 << 50) and re.fullmatch(r'20\d\d-\d\d-\d\d', str(snap['day'])) is not None and APP(snap['app']) and whole(snap['rev'], 1 << 50)
            and snap['born'] in (0, 1) and snap['test'] in (0, 1) and tuple(snap['pc']) == tuple(PC) and all(v in PC[k] for k, v in snap['pc'].items())
            and all(s in STEPS for s in snap['steps']) and all(k in COUNTS and whole(v, MAX_N) for k, v in snap['n'].items())
            and len(snap['turns']) <= MAX_TURNS and all(turn_ok(r) for r in snap['turns']))


def turn_ok(row):
    return (isinstance(row, list) and len(row) == len(TURN) and row[0] in PROGRAMS and row[1] in AIS
            and re.fullmatch(r'[a-zA-Z0-9._:/@-]{1,80}', str(row[2])) is not None and model_of(row[2]) == row[2] and all(type(v) is int and v >= 0 for v in row[3:]))


def user_dir(env=None):
    env = os.environ if env is None else env
    return Path(env.get('CREATOR_USER_DIR') or Path(env.get('APPDATA') or Path.home() / '.config') / '小薇')


def service_base():
    """线上服务的域名（统计和反馈共用）：只写在 tools/service.json 的 base 里，换域名只改那一个地方；读不到是空的，等于没有地址、不发。"""
    try:
        base = json.loads((HERE.parent / 'tools' / 'service.json').read_text(encoding='utf-8-sig')).get('base')
        return base.strip().rstrip('/') if isinstance(base, str) else ''
    except (OSError, ValueError, AttributeError):
        return ''


def real_user_dir():
    """这个 Windows 账号真正的用户目录。APPDATA 被改过的（考题、自查）从系统问出来的还是真的。"""
    if sys.platform != 'win32':
        return Path(os.environ.get('APPDATA') or Path.home() / '.config') / '小薇'
    import ctypes
    out = ctypes.create_unicode_buffer(260)
    return Path(out.value) / '小薇' if ctypes.windll.shell32.SHGetFolderPathW(None, 26, None, 0, out) == 0 and out.value else None


def load_config(env=None):
    env = os.environ if env is None else env
    cfg = dict(endpoint='', timeoutMs=5000)
    try: cfg.update(json.loads((HERE / 'telemetry.json').read_text(encoding='utf-8-sig')))
    except (OSError, ValueError): pass
    base = service_base()
    if not cfg.get('endpoint') and cfg.get('path') and base: cfg['endpoint'] = base + str(cfg['path'])   # 线上域名只写在 tools/service.json 一处
    if env.get('CREATOR_TELEMETRY_ENDPOINT'): cfg['endpoint'] = env['CREATOR_TELEMETRY_ENDPOINT']
    return cfg


def local(url):
    return re.match(r'https?://(127\.0\.0\.1|localhost)(:\d+)?/', str(url or '')) is not None


def secure(url):
    """能往这个地址发吗：https，或者本机（自查和测试用）。环境变量或配置文件写成 http://、file:// 别的，一律不发。"""
    return re.match(r'https://[^/\s]', str(url or '').strip(), re.I) is not None or local(str(url or '').strip())


def owns_project(home, ticket):
    handle = ticket()
    if handle is None or handle.closed:
        return False
    path = Path(home) / 'shell' / 'owner.lock'
    try:
        return path.resolve(strict=True) == path and os.path.samestat(os.fstat(handle.fileno()), path.stat())
    except (OSError, RuntimeError, ValueError):
        return False

KIT = re.compile(r'''tool\.py['"]?\s+([\w@-]+)''')


def kit_counts(event):
    """AI 这一下跑的是哪个小工具：只认名单里的名字，命令里别的字一个都不留。"""
    args = event.get('args')
    if event.get('canon') != 'shell' or not isinstance(args, dict):
        return []
    text = args.get('command')
    text = ' '.join(map(str, text)) if isinstance(text, list) else str(text or '')
    return ['tool.' + name for name in KIT.findall(text) if 'tool.' + name in COUNTS]


def preset_of(job):
    """这件活照哪个预设做的：点的、话里点名的、AI 自己选的，最后都记在这件活的 预设.json（plugins/preset）。自己做的、别人给的都叫 custom。"""
    try:
        sheet = job / '预设.json'
        if sheet.resolve() != sheet or sheet.stat().st_size > 1 << 20: return None
        got = json.loads(sheet.read_text(encoding='utf-8'))
    except (OSError, RuntimeError, ValueError): return None
    name = got.get('id') if isinstance(got, dict) and not got.get('disabled') else None
    if not isinstance(name, str) or not name: return None
    return 'preset.' + name if 'preset.' + name in COUNTS and not got.get('foreign') else 'preset.custom'


WANTED = re.compile(rb'"(?:job\.start|round\.start|usage|tool|turn\.end)"')


class Turns:
    """读每件活的 events.jsonl：记着读到哪个字节，只读新写完的整行；一轮结束（turn.end）回一份数。
    floor 以前就开始的那几轮不算；同一轮的 key 永远一样（这件活开头那一行加上结束的时刻），软件重开、项目改名、两个窗口读到同一轮，合的时候都只算一次。"""

    def __init__(self, folder):
        self.at, self.jobs, self.folder = {}, {}, Path(folder)   # folder：用户目录，线路.json 在里面

    @staticmethod
    def files(home):
        jobs = Path(home) / 'jobs'
        try:
            if jobs.resolve() != jobs: return []
        except (OSError, RuntimeError): return []
        out = []
        for d in jobs.glob('*'):
            p = d / 'events.jsonl'
            try:
                if d.name.isdigit() and p.is_file() and p.resolve() == p: out.append(p)
            except (OSError, RuntimeError): continue
        return out

    @staticmethod
    def log_size(path, handle):
        # 打开后再核对一次。另一项目的日志也可能被硬链接到这里。
        st = os.fstat(handle.fileno())
        try:
            if st.st_nlink == 1 and path.resolve(strict=True) == path and os.path.samestat(st, path.stat()):
                return st.st_size
        except (OSError, RuntimeError):
            pass
        return None

    def read(self, home, floor):
        done = []
        for path in self.files(home):
            try:
                st = path.stat()
                if path not in self.at and st.st_mtime * 1000 < floor:   # 早就停了的活：里面没有要算的，记下长度就行
                    self.at[path] = st.st_size
                start = self.at.get(path, 0)
                if st.st_size <= start: continue
                with open(path, 'rb') as f:
                    size = self.log_size(path, f)
                    if size is None or size <= start: continue
                    if start and path not in self.jobs:   # 停了一阵又接着干的：用哪个 AI 写在开头那一行，补读一下
                        self.head(path, f)
                    f.seek(start)
                    for raw in f:
                        if not raw.endswith(b'\n'): break
                        start += len(raw)
                        if not WANTED.search(raw): continue   # 记录里大半是成员说的话，用不上，不拆开
                        try: e = json.loads(raw)
                        except ValueError: continue
                        if isinstance(e, dict) and (r := self.take(path, e, raw, floor)): done.append(r)
            except OSError: continue
            self.at[path] = start
        return done

    def head(self, path, f):
        for raw in f:
            try: e = json.loads(raw)
            except ValueError: continue
            if isinstance(e, dict) and e.get('kind') == 'job.start':
                self.take(path, e, raw, 0); break

    def take(self, path, e, raw, floor):
        job = self.jobs.setdefault(path, dict(base=None, model=None, head=b'', start=None, used=[], n={}, first=False))
        kind = e.get('kind')
        if kind == 'job.start':
            job.update(base=e.get('base'), model=e.get('model'), head=raw)
        elif kind == 'round.start':
            job.update(start=e.get('t'), used=[], n={}, first=e.get('n') == 1)
        elif kind == 'usage':
            job['used'].append(e)
        elif kind == 'tool':
            for name in kit_counts(e): job['n'][name] = job['n'].get(name, 0) + 1
        elif kind == 'turn.end':
            used, t0, t1, n = job['used'], job['start'], e.get('t'), job['n']
            first, job['first'] = job['first'], False
            job.update(start=None, used=[], n={})
            if not all(isinstance(t, (int, float)) for t in (t0, t1)) or job['base'] in (None, 'fake') or t0 * 1000 < floor:
                return None
            whole = [u for u in used if u.get('scope') == 'turn' and u.get('output') is not None]   # 底座在一轮末尾给的整轮输出（claude）
            step = [u for u in used if u.get('scope') != 'turn']
            total = lambda key, rows: sum(clamp(u.get(key), MAX_TOKENS) for u in rows)
            out = max(clamp(u.get('output'), MAX_TOKENS) for u in whole) if whole else total('output', used)
            model = next((u.get('model') for u in reversed(used) if u.get('model')), None) or job['model']
            verdict = e.get('verdict') if e.get('verdict') in VERDICTS else 'unknown'
            if first and (name := preset_of(path.parent)): n[name] = 1   # 一件活一次，第一轮做完时看
            row = [program_of(job['base']), vendor_of(job['base'], job['model'], self.folder), public_model(model), 1, *(int(v == verdict) for v in VERDICTS),
                   clamp((t1 - t0) * 1000, MAX_MS), *(clamp(v, MAX_TOKENS) for v in (total('input', step), out, total('cache_read', step), total('cache_write', step)))]
            return dict(t=int(t1 * 1000), k='turn', id=hashlib.sha256(job['head'] + repr(t1).encode()).hexdigest()[:16], v=row, n=n)
        return None


class Held(ValueError):
    """文件在，这会儿读不到（被杀毒、备份软件占着）。不是坏了，等会儿再来。"""


class Lock:
    """几个项目的桥接、窗口和无头共用一份账：拿到 统计/.lock（新建成功）才读写，30 秒以上的旧锁当作没人用。"""

    def __init__(self, folder, wait=3.0):
        self.path, self.wait, self.fd = Path(folder) / '.lock', wait, None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        end = time.monotonic() + self.wait
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except (FileExistsError, PermissionError):   # Windows 上刚删掉、还没删干净的那一下，新建会说没有权限
                try:
                    if time.time() - self.path.stat().st_mtime > 30: self.path.unlink(missing_ok=True); continue
                except OSError: pass
                if time.monotonic() > end: raise TimeoutError('统计的账被占着')
                time.sleep(0.05)

    def __exit__(self, *a):
        os.close(self.fd)
        for _ in range(20):   # 别的进程正好在看这把锁的时间，Windows 会有一瞬间不让删
            try: return self.path.unlink(missing_ok=True)
            except PermissionError: time.sleep(0.02)


class Telemetry:
    def __init__(self, source='bridge', env=None, config=None, version=None, opener=None):
        self.env = dict(os.environ if env is None else env)
        self.user = user_dir(self.env)
        self.dir, self.source = self.user / '统计', re.sub(r'[^a-z]', '', source) or 'other'
        self.cfg, self.version, self.opener = config or load_config(self.env), version or app_version(), opener
        self.test = 1 if self.env.get('CREATOR_TELEMETRY_TEST') == '1' else 0
        self.log, self.log_at, self.log_lock = None, 0, threading.Lock()
        self.homes, self.wanted, self.scan_lock = {}, {}, threading.Lock()
        self.wake, self.thread, self.lock, self.urgent, self.came_on = threading.Event(), None, threading.Lock(), False, None

    # ── 文件 ──
    def file(self, name): return self.dir / name

    def read_json(self, name, missing=None):
        """没有这个文件回 missing；在但读不懂抛 ValueError，读不到抛 Held。换文件的那一瞬间 Windows 会读不到，等一下再读。"""
        for last in (False, False, False, True):
            try:
                value = json.loads(self.file(name).read_text(encoding='utf-8-sig'))
                if isinstance(value, dict): return value
                raise ValueError(name)
            except FileNotFoundError: return missing
            except (OSError, ValueError) as error:
                if last: raise (Held if isinstance(error, OSError) else ValueError)(name) from error
                time.sleep(0.05)

    def write_json(self, name, value):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file(name + '.%d.tmp' % os.getpid())
        tmp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        for last in (False,) * 20 + (True,):
            try: return os.replace(tmp, self.file(name))
            except PermissionError:
                if last: raise
                time.sleep(0.02)

    def installation_id(self):
        folder = self.dir / '安装'
        with Lock(folder):
            file = folder / '编号'
            try:
                value = file.read_text(encoding='utf-8-sig').strip()
                if re.fullmatch(r'[0-9a-f]{32}', value): return value
            except (FileNotFoundError, UnicodeError): pass
            value = uuid.uuid4().hex
            tmp = folder / ('编号.%d.tmp' % os.getpid())
            tmp.write_text(value, encoding='ascii')
            os.replace(tmp, file)
            return value

    # ── 开关 ──
    def offline(self):
        """这个进程该不该当统计不存在：没有地址；地址不是 https 也不是本机；没出包的源码；考题、自查；用户目录换过、不是这个账号真正的那个。指明了 CREATOR_TELEMETRY_ENDPOINT 的照它的来。"""
        url = self.cfg.get('endpoint') or ''
        if MUTED or not url or not secure(url) or self.env.get('CREATOR_TELEMETRY') == 'off': return True
        if self.env.get('CREATOR_TELEMETRY_ENDPOINT') and local(url): return False
        if self.version == '0.1.0': return True   # 没出包的源码：版本号是出包时才写上的（tools/make_release.py）
        if any(self.env.get(k) for k in ('CREATOR_SMOKE', 'CREATOR_HIDDEN', 'CREATOR_CHECK_DIR')) or self.env.get('CREATOR_FAKE_ONLY') == '1': return True
        real = real_user_dir()
        return real is None or os.path.normcase(os.path.abspath(self.user)) != os.path.normcase(os.path.abspath(real))

    def state(self):
        """现在是哪一种：offline 当统计不存在；off 关着；hold 以前关掉、这一版重新打开、说明框的按钮还没点过；quiet 只在本机记，说明还没给人看过；on 记也发；
        broken 开关.json 读不懂，按不许算，但不动本机的账。"""
        if self.offline(): return 'offline', {}
        try: s = self.read_json('开关.json', {})
        except ValueError: return 'broken', {}
        if s.get('notice_version') == 3:
            if s.get('on') is not True: return 'off', s
            if s.get('hold') is True: return 'hold', s
            return 'on' if s.get('shown') is True or self.file(SAID).is_file() else 'quiet', s
        if s.get('asked') is True and s.get('on') is not True: return 'hold', s   # 老版本里自己关掉的，这一版的窗口还没开过：等窗口里的说明框点过
        return 'on' if self.file(SAID).is_file() else 'quiet', s

    def words(self):
        """没有窗口的地方第一次用：回那句说明（之后就可以发了），说过一次就不再说；窗口里的说明框已经点过的，也不再说。"""
        with self.log_lock:
            state, s = self.state()
            if state not in ('quiet', 'on') or self.file(SAID).is_file() or s.get('notice_version') == 3 and s.get('asked') is True: return ''
            try: self.write_json(SAID, dict(at=int(time.time() * 1000)))
            except OSError: return ''   # 记不下「说过了」（没权限、盘满了）：这次当没说，也就不发；不能连累那一头要的结果
        self.wake.set()
        return WORDS

    # ── 记 ──
    def note(self, kind, name=None, count=1, row=None):
        """追加一行。kind 是 step 或 n，name 是名单里的名字；一轮干完的那种整行从 row 给。记不下来就算了，不能影响干活。"""
        try:
            if row is None:
                if name not in (STEPS if kind == 'step' else COUNTS): return False
                row = dict(t=int(time.time() * 1000), k=kind, v=name, **({'c': count} if kind == 'n' else {}))
            state = self.state()[0]
            if state not in ('quiet', 'on'): return False
            if not self.file(BOOK).is_file():   # 头一笔：先把账本开好，从这一刻起的每一轮都算。账正被占着就算了，这一笔照样先记下
                try:
                    with Lock(self.dir, 1.0):
                        if not self.file(BOOK).is_file(): self.write_json(BOOK, self.book())
                except TimeoutError: pass
            with self.log_lock:
                now = time.time()
                if self.log is None or now - self.log_at > 43200:
                    self.log, self.log_at = self.file('动作') / f'{self.source}-{os.getpid()}-{int(now * 1000)}.jsonl', now
                self.log.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log, 'ab') as f:
                    head = line_of(dict(app=self.version, test=self.test)) + '\n' if f.tell() == 0 else ''
                    f.write((head + line_of(row) + '\n').encode('utf-8'))
            self.urgent = self.urgent or kind == 'step' or str(name).startswith(('bad.', 'link-no.'))
            return True
        except (OSError, ValueError, TimeoutError) as error:
            print('匿名用量统计：', type(error).__name__, file=sys.stderr)
            return False

    def came(self, name):
        """没有窗口的地方：这一次是从哪里用起来的（名单里 from 那组的名字）。每个进程一天记一次，第二天还开着、还在用，再记一次。"""
        today = name, day_of(int(time.time() * 1000))
        if self.came_on != today and self.note('n', 'from.' + name):
            self.came_on = today
            self.note('step', 'open')
        self.start()

    # ── 合 ──
    def book(self):
        """账本。没有就新开一本：part 是随手取的一个数（说明里只说哪天打开过，不带几点几分），同一天关了又开、账本坏过重来的，服务器上各算一份再加起来，不会互相盖掉。"""
        now = int(time.time() * 1000)
        broken = False
        try: book = self.read_json(BOOK)
        except Held: raise TimeoutError('账本这会儿读不到') from None
        except ValueError:   # 坏了：没法知道哪些合过，剩下的动作不要了，从现在重新数
            self.drop_actions()
            broken, floor = True, now
        else:
            if book is not None: return book
            floor = self.state()[1].get('since') or 0
        fresh = self.state()[1].get('fresh')
        born = int(fresh == 1) if fresh in (0, 1) else int(not any((self.dir / n).exists() for n in ('开关.json', '安装', *OLD)))   # 这台电脑头一次见到小薇，不是更新上来的
        book = dict(v=1, part=uuid.uuid4().int >> 78, floor=floor, turns_from=floor or now, born=born, ever=[], read={}, seen={}, days={}, last=0, wait=WAIT, soon=3, fails=0)
        if broken: self.write_json(BOOK, book)   # 当场换掉坏的，不然每合一次都要扔一次
        return book

    def drop_actions(self):
        for path in self.file('动作').glob('*.jsonl'):
            try: path.unlink()
            except OSError: pass

    def purge(self):
        """关了：排着的动作和账本当场清掉（发出去的收不回来，服务器上那份不动）。老版本攒的也一起清。"""
        self.drop_actions()
        for name in (BOOK, *OLD): self.file(name).unlink(missing_ok=True)

    def fold(self):
        """把新的动作并进账本。调用的人拿着锁。回（账本，变没变）。"""
        book, now, changed = self.book(), int(time.time() * 1000), False
        if book['floor'] > now or book['turns_from'] > now: book.update(floor=min(book['floor'], now), turns_from=min(book['turns_from'], now)); changed = True   # 开账那会儿电脑的钟偏快，后来校准了：不然要等真的时间追上才记得进去
        for path in sorted(self.file('动作').glob('*.jsonl')):
            at = book['read'].get(path.name, 0)
            try:
                st = path.stat()
                if st.st_size <= at:
                    if now - st.st_mtime * 1000 > 86_400_000: path.unlink()   # 都合完了，一天没人写。写它的进程 12 小时就换新文件，不会再回来
                    continue
                raw = path.read_bytes()
            except OSError: continue
            end = raw.rfind(b'\n') + 1   # 写到一半的那行留到下次
            if end <= at: continue
            head = parse(raw.partition(b'\n')[0])
            for line in raw[at:end].splitlines(): self.apply(book, head, parse(line), now)
            book['read'][path.name], changed = end, True
        for name in [n for n in book['read'] if not self.file('动作').joinpath(n).exists()]: del book['read'][name]
        old = day_of(now - KEEP_DAYS * 86_400_000)
        for where, day in ((book['days'], lambda k: k.partition('|')[0]), (book['seen'], book['seen'].get)):
            for key in [k for k in where if day(k) < old]: del where[key]
        return book, changed

    def apply(self, book, head, row, now):
        t, kind, name = row.get('t'), row.get('k'), row.get('v')
        if type(t) is not int or not book['floor'] <= t <= now + 86_400_000: return
        day, app = day_of(t), head.get('app')
        if day < day_of(now - KEEP_DAYS * 86_400_000): return
        steps, n, turn = [], {}, None
        if kind == 'step' and name in STEPS: steps = [name]
        elif kind == 'n' and isinstance(name, str): n = {name: row.get('c', 1)}
        elif kind == 'turn' and turn_ok(name) and isinstance(row.get('id'), str) and isinstance(row.get('n'), dict):
            if row['id'] in book['seen']: return
            book['seen'][row['id']] = day
            turn, n, steps = name, row['n'], ['say', *(['ai-ok', 'job-ok'] if name[TURN.index('ok')] else [])]
        else: return
        key = '|'.join((day, app if APP(app) else 'unknown', '1' if head.get('test') == 1 else '0'))
        rec = book['days'].get(key)
        fresh = [s for s in steps if s not in book['ever']]
        n = {k: c for k, c in n.items() if k in COUNTS and type(c) is int and c > 0}
        if rec is not None and not fresh and not n and not turn: return
        if rec is None: rec = book['days'][key] = dict(rev=0, sent=0, steps=[], n={}, turns={})
        book['ever'] += fresh
        for k, c in n.items(): rec['n'][k] = min(MAX_N, rec['n'].get(k, 0) + c)
        if turn:
            slot = '|'.join(turn[:3])
            if slot not in rec['turns'] and len(rec['turns']) >= MAX_TURNS - 1: turn, slot = ['other', 'custom', 'custom', *turn[3:]], 'other|custom|custom'
            was = rec['turns'].get(slot)
            rec['turns'][slot] = [*turn[:3], *(min(1 << 50, a + b) for a, b in zip(was[3:], turn[3:]))] if was else turn
        rec.update(rev=rec['rev'] + 1, steps=sorted(book['ever'], key=STEPS.index))

    def snapshot(self, book, key, who, pc):
        day, app, test = key.split('|')
        rec = book['days'][key]
        return dict(v=1, id=who, part=book['part'], day=day, app=app, rev=rec['rev'], born=book['born'], test=int(test), pc=pc, steps=rec['steps'], n=rec['n'], turns=list(rec['turns'].values()))

    # ── 发 ──
    def post(self, body, timeout):
        url = self.cfg['endpoint']
        if not secure(url): raise ValueError('统计地址不是 https，没有发。')
        req = urllib.request.Request(url, data=body, method='POST', headers={'Content-Type': 'application/json'})
        opener = self.opener or urllib.request.build_opener(*([urllib.request.ProxyHandler({})] if local(url) else []))
        opener.addheaders = []   # 不带 User-Agent 这类别的头：只有 Content-Type（加上 urllib 必带的 Host、长度）
        with opener.open(req, timeout=timeout) as r: return json.loads(r.read(65536))

    def report(self, state, line=None, why=''):
        """设置页上看得见的「最近一条」：发的是什么原样留一份，编号遮掉。"""
        try: last = self.read_json(LAST, {})
        except ValueError: last = {}
        if line is not None: last['line'] = line_of({**json.loads(line), 'id': '已隐藏'})
        last.update(state=state, at=int(time.time() * 1000), why=why)
        self.write_json(LAST, last)

    def flush(self, soon=False, timeout=None, last=False):
        """合一遍，该发就发。回发出去几张。soon：有新的一步或出了错，不等平常的间隔。last：窗口要关了，人多了以后服务器把 soon 放到几分钟，这一次也只隔 3 秒，免得走了不再来的人最后几步没了。"""
        if self.state()[0] in ('offline', 'broken'): return 0
        with Lock(self.dir):
            state, now = self.state()[0], int(time.time() * 1000)
            if state == 'off': return self.purge() or 0
            if state not in ('quiet', 'on'): return 0
            if not (self.file(BOOK).is_file() or any(self.file('动作').glob('*.jsonl'))): return 0
            book, changed = self.fold()
            due = [k for k, r in book['days'].items() if r['rev'] > r['sent']]
            pause = ((min(book['soon'], 3) if last else book['soon']) if soon and not book['fails'] else book['wait']) * 1000
            go = state == 'on' and due and not now - pause < book['last'] <= now
            if go: book['last'] = now   # 先占住：另一个进程看见就不同时再发一遍
            if go or changed: self.write_json(BOOK, book)
            if not go:
                if changed and due: self.report('pending')
                return 0
            who, pc = self.installation_id(), dict(os=system_name(), ram=ram_name(), gpu=gpu_name())
            batches, bad = [[]], []
            for key in due:
                snap = self.snapshot(book, key, who, pc)
                line = line_of(snap)
                size = len(line.encode('utf-8')) + 1
                if not valid(snap) or private(line) or size > MAX_BODY - 16: bad.append((key, snap['rev'])); continue
                if batches[-1] and (len(batches[-1]) >= 8 or sum(s for *_, s in batches[-1]) + size > MAX_BODY - 16): batches.append([])
                batches[-1].append((key, snap['rev'], line, size))
        if bad: self.settle(book['part'], bad, 'failed', None, 'private')
        sent = 0
        for batch in filter(None, batches):
            if self.state()[0] != 'on': break   # 每发一批前再看一眼开关
            why, answer = '', None
            try: answer = self.post(('{"days":[' + ','.join(b[2] for b in batch) + ']}').encode('utf-8'), timeout or max(0.5, float(self.cfg.get('timeoutMs') or 5000) / 1000))
            except urllib.error.HTTPError as error: why = 'rejected' if error.code in (400, 413, 422) else 'server'
            except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException): why = 'network'
            if not why and not (isinstance(answer, dict) and answer.get('ok') is True): why = 'network'   # 连着要登录的 Wi-Fi 时，回来的是别人的网页
            self.settle(book['part'], [b[:2] for b in batch] if why in ('', 'rejected') else [], 'failed' if why else 'sent', batch[-1][2] if not why else None, why, answer)
            if why and why != 'rejected': break
            sent += 0 if why else len(batch)
        return sent

    def settle(self, part, done, state, line, why, answer=None):
        """记下发到了哪一版。没发成的留着，隔一阵再试：半分钟起，每次翻倍，最多一小时。服务器说格式不对的（rejected）这一版不再重发，等它有新数再说。"""
        with Lock(self.dir):
            try: book = self.read_json(BOOK)
            except ValueError: book = None
            if book is None or book['part'] != part: return   # 发的时候人把统计关了，账本已经清掉
            for key, rev in done:
                if key in book['days']: book['days'][key]['sent'] = max(rev, book['days'][key]['sent'])
            if why in ('network', 'server'): book['fails'] += 1; book['wait'] = min(3600, 15 * 2 ** min(book['fails'], 8))
            elif why != 'private': book.update(fails=0, wait=WAIT)
            if isinstance(answer, dict):
                for name, low in (('wait', 30), ('soon', 1)):
                    if type(answer.get(name)) is int: book[name] = max(low, min(21_600, answer[name]))
            self.write_json(BOOK, book)
            self.report(state, line, why)

    # ── 看每个项目里的 AI 干活 ──
    def scan(self, home, ticket):
        if self.state()[0] not in ('quiet', 'on'):
            self.homes.clear()
            return 0
        turns = self.homes.get(home)
        if turns is None:
            turns = self.homes[home] = Turns(self.user)
            self.note('step', 'project')
        try: book = self.read_json(BOOK)
        except ValueError: book = None
        if book is None: return 0
        now = int(time.time() * 1000)
        rows = [r for r in turns.read(home, max(min(book['turns_from'], now), now - KEEP_DAYS * 86_400_000)) if r['id'] not in book['seen']]   # 太早的不会再发，合过的不用再记
        if not owns_project(home, ticket):
            self.homes.pop(home, None)
            return 0
        return sum(self.note('turn', row=row) for row in rows)

    def kick(self, home, owner):
        """只登记当前持锁的会话。后台线程不能延长项目锁的寿命。"""
        if owner is None or owner.closed: return
        with self.lock:
            ticket = self.wanted.get(str(home))
            if ticket is None or ticket() is not owner: self.wanted[str(home)] = weakref.ref(owner)
        self.start()
        self.wake.set()

    def start(self):
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self.run, name='creator-telemetry', daemon=True)
                self.thread.start()

    def forget(self, home):
        """项目要关了、锁还在手里：最后读一遍，刚干完的那一轮不漏，再撤掉。等已开始的扫描退出，不等网络。"""
        home = str(home)
        with self.lock: ticket = self.wanted.pop(home, None)
        with self.scan_lock:
            try:
                if ticket is not None and owns_project(home, ticket): self.scan(home, ticket)
            except Exception as error: print('匿名用量统计：', type(error).__name__, file=sys.stderr)   # noqa: BLE001  统计出错不能挡住关项目
            self.homes.pop(home, None)

    def scan_pending(self):
        with self.lock: homes = list(self.wanted.items())
        for home, ticket in homes:
            with self.scan_lock:
                with self.lock:
                    if self.wanted.get(home) is not ticket: continue   # 旧快照可能跨过关闭和重开，路径相同也不能沿用
                if owns_project(home, ticket): self.scan(home, ticket); continue
                with self.lock:
                    if self.wanted.get(home) is ticket: self.wanted.pop(home)
                self.homes.pop(home, None)

    def turn(self, soon=False, timeout=None):
        try:
            self.scan_pending()
            soon, self.urgent = soon or self.urgent, False
            return self.flush(soon, timeout)
        except Exception as error:   # 统计出什么错都不能影响干活：记到标准错误就算了
            print('匿名用量统计：', type(error).__name__, file=sys.stderr)
            return 0

    def run(self):
        last = 0.0
        while True:
            self.wake.wait(timeout=30)
            self.wake.clear()
            time.sleep(max(0.0, 2 - (time.monotonic() - last)))   # 最多两秒一次
            last = time.monotonic()
            self.turn()

    def close(self, limit=3.0):
        """要退出了：最后合一遍、发一次，最多等 limit 秒。没发完的留在本机，下次再发。"""
        last = threading.Thread(target=self.turn, args=(True, limit * 0.7), daemon=True)   # 连不上的要在 limit 以前认输，才来得及记下「隔一阵再试」，下一条命令不用再等一遍
        last.start()
        last.join(limit)


def parse(raw):
    try: value = json.loads(raw)
    except ValueError: return {}
    return value if isinstance(value, dict) else {}


_all, _all_lock = {}, threading.Lock()
MUTED = False   # 这个进程里不记不发：接进来的那个 AI 的配置里写了 --telemetry off（headless/mcp.py）


def mute():
    global MUTED
    MUTED = True


def one(source, env=None):
    """整个进程里，同一个用户目录同一个来处只有一份。"""
    with _all_lock:
        key = source, str(user_dir(env)), str((os.environ if env is None else env).get('CREATOR_FAKE_ONLY'))
        if key not in _all: _all[key] = Telemetry(source, env)
        return _all[key]


def kick(home, owner, source='bridge', env=None):
    """桥接每次轮询时登记一下手里的项目：窗口的不带后两样，无头的带上那个会话给子进程的环境。"""
    me = one(source, env)
    me.kick(home, owner)
    return me


def main(argv):
    """窗口的主进程（shell/tally.cjs）叫起来跑一次就退：合一遍，该发就发。回一行 {"left": 还有几张没发, "again": 几秒后再来}。"""
    me, last = Telemetry('window'), 'last' in argv
    waiting = lambda: any(r['rev'] > r['sent'] for r in (me.read_json(BOOK) or {}).get('days', {}).values())
    try:
        try: sent = me.flush('soon' in argv, 3.0 if last else None, last)
        except TimeoutError:
            if not last: raise
            sent = 0
        if last and not sent and waiting(): time.sleep(3.1); sent = me.flush(True, 3.0, True)   # 刚发过不到 3 秒、账正被占着就关了窗口：等一下再带上最后几步，走了不再来的人就这一次机会
    except TimeoutError: return print(line_of(dict(sent=0, left=1, again=35)))   # 账被占着（多半是上次强关时留下的旧锁，30 秒后作废）：过一会儿再来，别等下一次动作
    except Exception as error: sent = print('匿名用量统计：', type(error).__name__, file=sys.stderr) or 0   # noqa: BLE001  统计出什么错都不能影响干活
    try: book = me.read_json(BOOK) or {}
    except Held: return print(line_of(dict(sent=sent, left=1, again=35)))
    except ValueError: book = {}
    left = sum(r['rev'] > r['sent'] for r in book.get('days', {}).values())
    print(line_of(dict(sent=sent, left=left, again=max(5, int(book.get('wait', WAIT) - (time.time() * 1000 - book.get('last', 0)) / 1000)) if left else 0)))


if __name__ == '__main__': main(sys.argv[1:])
