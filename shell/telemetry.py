"""同意统计后，每轮发送十项用量和一个随机安装编号。旧记录可以缺少编号。
不发送用户名、设备信息、位置、项目内容和路径。
- 什么时候组装：首次启动弹窗选过（asked）而且开着（on）才组装；没选过、关着，什么都不组装、不发。重新打开只算打开以后的新回合，
  关掉以前排着没发的也不再发，最近一条要是还写着待发送，就改记成清掉了。
- 无头模式不经这里的开关：headless 的桥接只在写了 --telemetry on-with-id 时叫 kick_headless，队列放在 统计/无头/；没写就什么都不做。
  开关由窗口写进用户目录 统计/开关.json（shell/telemetry-ipc.cjs 照 prefs.json 同步），这里每次扫之前读一遍。
- 从哪来：项目 .creator/jobs/<编号>/events.jsonl 里核心记的 job.start（底座、模型）、round.start、usage、turn.end（结果）。
  持有项目锁的桥接在 poll() 时登记项目和锁，真正的读、组装、发送都在后台线程，不挡桥接和界面。
- 隐私兜底：组装完整条再过一遍和 tests/test_boundaries.py 一样的 PRIVATE 规则，命中就整条丢掉、计数（隐私页会说「有几条没发」）。
- 队列：用户目录 统计/待发.jsonl，最多 maxQueue 条，满了丢最旧的；最近一条记录（隐藏编号）和发送状态写 统计/最近一条.json。几个项目的桥接共用，靠锁文件排队。
- 自查、测试（CREATOR_SMOKE、CREATOR_HIDDEN、CREATOR_CHECK_DIR、CREATOR_FAKE_ONLY）不连真的统计服务器：只排队不发；
  测试要验发送时用 CREATOR_TELEMETRY_ENDPOINT 指到本机（127.0.0.1 / localhost）的假服务器。
"""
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
from pathlib import Path

HERE = Path(__file__).resolve().parent
LEGACY_FIELDS = ('model', 'input_tokens', 'output_tokens', 'provider', 'cache_read_tokens', 'cache_write_tokens', 'verdict', 'duration_ms', 'app_version', 'os')
FIELDS = LEGACY_FIELDS + ('install_id',)
VERDICTS = ('ok', 'quota', 'channel', 'timeout', 'cut', 'blocked', 'unknown')
MAX_TOKENS, MAX_MS, MAX_BODY = 100_000_000, 86_400_000, 16 * 1024
# 和 tests/test_boundaries.py 的 PRIVATE 同一份（tests/test_telemetry.py 核对两边一字不差）
PRIVATE = [r'(?<![\w\\])[A-Za-z]:[\\/](?!Windows[\\/])\w',   # not after a backslash (the regex text \d\d:\d is no drive); the system's own Windows folder is no secret
 r'[\w.+-]+@[\w-]+\.[A-Za-z]{2,}', r'sk-[A-Za-z0-9]{16,}', r'Bearer\s+[A-Za-z0-9._-]{16,}', r'Users[\\/]\w',
           r'(?<![\w.])/(?:home|Users|root)/\w',
           # a Tailscale network name, the usual shapes of keys and tokens, a private key block (the wider sk- shape
           # is left out: nine fake keys in tests and plugins would need building in pieces first)
           r'(?<![A-Za-z0-9])tail[0-9a-f]{6}(?![A-Za-z0-9])', r'AIza[0-9A-Za-z_-]{35}', r'(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})',
           r'AKIA[0-9A-Z]{16}', r'xox[baprs]-[A-Za-z0-9-]{10,}', r'eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}',
           r'-----BEGIN [A-Z ]*PRIVATE KEY-----', r'\b(?:cli|oc|ou)_[0-9a-f]{16,}\b', r'\b(?:hf|glpat|npm)_[A-Za-z0-9_-]{16,}\b', r'\b(?:tvly|xai|glpat)-[A-Za-z0-9_-]{16,}\b']
# 线上收集服务的 FIELDS 规则照抄一份：组装出来的每条先在这里验过，验不过不排队
RULES = {
    'install_id': lambda v: isinstance(v, str) and re.fullmatch(r'[0-9a-f]{32}', v) is not None,
    'model': lambda v: isinstance(v, str) and re.fullmatch(r'[a-zA-Z0-9._:/@-]{1,80}', v) is not None,
    'provider': lambda v: isinstance(v, str) and re.fullmatch(r'[a-z0-9_-]{1,32}', v) is not None,
    'verdict': lambda v: v in VERDICTS,
    'duration_ms': lambda v: type(v) is int and 0 <= v <= MAX_MS,
    'app_version': lambda v: v == 'unknown' or isinstance(v, str) and re.fullmatch(r'[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(?:-[a-zA-Z0-9.]{1,20})?', v) is not None,
    'os': lambda v: v in ('win32', 'darwin', 'linux', 'unknown'),
}
for _k in ('input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens'):
    RULES[_k] = lambda v: type(v) is int and 0 <= v <= MAX_TOKENS

# 模型名：认得出家族、每一截都是公开的型号写法（数字、版本、opus/flash/pro 这类）才原样发；
# 自己起的别名、网关线路名（可能带人名、客户名）一律写成 custom/<家族>，家族也认不出就写 custom
FAMILIES = [('claude', r'claude'), ('gpt', r'gpt|chatgpt|codex|o\d'), ('gemini', r'gemini'), ('deepseek', r'deepseek'), ('glm', r'glm|chatglm'),
            ('kimi', r'kimi|moonshot|k\d'), ('qwen', r'qwen|qwq'), ('minimax', r'minimax|abab'), ('doubao', r'doubao'), ('mimo', r'mimo'),
            ('longcat', r'longcat'), ('grok', r'grok'), ('sensenova', r'sensenova|sensechat'), ('llama', r'llama'), ('mistral', r'mistral|codestral')]
GENERIC = set('opus sonnet haiku fable flash pro mini nano turbo free preview latest instruct chat coder code max plus lite air highspeed thinking '
              'reasoner reasoning economy terra sol luna neon hydrogen exp experimental fast high low medium xhigh vl vision omni long context '
              'beta alpha base large small ultra think nothink online search agent turbo m codex cli argon carbon orchestrator oss seed'.split())   # seed：doubao-seed-1-6
VENDORS = set('opencode anthropic openai google gemini zhipu zai bigmodel deepseek moonshot moonshotai kimi kimi-code minimax qwen alibaba dashscope '
              'volc volcengine ark doubao xiaomi mimo meituan longcat tencent sensetime openrouter'.split())


def platform_name(p=None):
    p = p or sys.platform
    return 'win32' if p == 'win32' else 'darwin' if p == 'darwin' else 'linux' if p.startswith('linux') else 'unknown'


def app_version():
    try: v = str(json.loads((HERE / 'package.json').read_text(encoding='utf-8')).get('version') or '')
    except (OSError, ValueError): v = ''
    return v if RULES['app_version'](v) else 'unknown'


def provider_of(base):
    p = re.sub(r'[^a-z0-9_-]', '', str(base or '').lower())[:32]
    return p or 'unknown'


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


def verdict_of(v):
    return v if v in VERDICTS else 'unknown'   # 核心的 empty（没回话也没动作）这里算 unknown


def clamp(v, top):
    try: n = int(v or 0)
    except (TypeError, ValueError): n = 0
    return max(0, min(top, n))


def valid(event):
    return isinstance(event, dict) and tuple(event) in (FIELDS, LEGACY_FIELDS) and all(RULES[k](v) for k, v in event.items())


def private(text):
    return any(re.search(p, text) for p in PRIVATE)


def line_of(event):
    """队列和请求使用同一行紧凑 JSON。给窗口的副本另行隐藏编号。"""
    return json.dumps(event, ensure_ascii=False, separators=(',', ':'))


def assemble(raw, version=None, platform=None):
    """一轮的原始数（base、model、input、output、cache_read、cache_write、verdict、duration_ms）组装为用量记录；
    带了像路径、邮箱、密钥的值回 None（整条不要）。"""
    event = dict(model=model_of(raw.get('model')), input_tokens=clamp(raw.get('input'), MAX_TOKENS), output_tokens=clamp(raw.get('output'), MAX_TOKENS),
                 provider=provider_of(raw.get('base')), cache_read_tokens=clamp(raw.get('cache_read'), MAX_TOKENS),
                 cache_write_tokens=clamp(raw.get('cache_write'), MAX_TOKENS), verdict=verdict_of(raw.get('verdict')),
                 duration_ms=clamp(raw.get('duration_ms'), MAX_MS), app_version=version or app_version(), os=platform_name(platform))
    if private(line_of(event)):
        return None
    if not RULES['app_version'](event['app_version']):
        event['app_version'] = 'unknown'
    return event if valid(event) else None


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


def load_config(env=None):
    env = os.environ if env is None else env
    cfg = dict(endpoint='', batchSize=20, timeoutMs=5000, maxQueue=200)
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


class Turns:
    """读每件活的 events.jsonl：记着读到哪个字节，只读新写完的整行；一轮结束（turn.end）回一份原始数。"""

    def __init__(self):
        self.at, self.jobs = {}, {}

    def skip(self, home):
        """全都跳到末尾（刚打开统计开关、刚开始看这个项目：以前的回合不算）。这件活用哪个 AI 程序、哪个模型只在开头的 job.start 里，先从头上读出来。"""
        for path in self.files(home):
            try:
                with open(path, 'rb') as f:
                    size = self.log_size(path, f)
                    if size is None: continue
                    for raw in f:
                        try: e = json.loads(raw)
                        except ValueError: continue
                        if isinstance(e, dict) and e.get('kind') == 'job.start':
                            self.jobs[path] = dict(base=e.get('base'), model=e.get('model'), start=None, used=[]); break
                self.at[path] = size
            except OSError: pass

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

    def read(self, home):
        done = []
        for path in self.files(home):
            start = self.at.get(path)
            if start is None:   # 这次才出现的活：从头读（它是开关开着以后才开工的）
                start = 0
            try:
                if path.stat().st_size <= start: continue
                with open(path, 'rb') as f:
                    size = self.log_size(path, f)
                    if size is None or size <= start: continue
                    f.seek(start)
                    for raw in f:
                        if not raw.endswith(b'\n'): break
                        start += len(raw)
                        try: e = json.loads(raw)
                        except ValueError: continue
                        if isinstance(e, dict):
                            r = self.take(path, e)
                            if r: done.append(r)
            except OSError: continue
            self.at[path] = start
        return done

    def take(self, path, e):
        job = self.jobs.setdefault(path, dict(base=None, model=None, start=None, used=[]))
        kind = e.get('kind')
        if kind == 'job.start':
            job.update(base=e.get('base'), model=e.get('model'))
        elif kind == 'round.start':
            job.update(start=e.get('t'), used=[])
        elif kind == 'usage':
            job['used'].append(e)
        elif kind == 'turn.end':
            used, t0 = job['used'], job['start']
            if t0 is None or job['base'] is None:   # 这一轮的开头没读到（打开开关时它正干到一半）：数不全，不算
                job.update(start=None, used=[])
                return None
            whole = [u for u in used if u.get('scope') == 'turn' and u.get('output') is not None]   # 底座在一轮末尾给的整轮输出（claude）
            out = max(clamp(u.get('output'), MAX_TOKENS) for u in whole) if whole else sum(clamp(u.get('output'), MAX_TOKENS) for u in used)
            step = [u for u in used if u.get('scope') != 'turn']
            model = next((u.get('model') for u in reversed(used) if u.get('model')), None) or job['model']
            dur = (float(e.get('t') or 0) - float(t0)) * 1000 if isinstance(t0, (int, float)) and isinstance(e.get('t'), (int, float)) else 0
            job.update(start=None, used=[])
            return dict(base=job['base'], model=model, input=sum(clamp(u.get('input'), MAX_TOKENS) for u in step), output=out,
                        cache_read=sum(clamp(u.get('cache_read'), MAX_TOKENS) for u in step), cache_write=sum(clamp(u.get('cache_write'), MAX_TOKENS) for u in step),
                        verdict=e.get('verdict'), duration_ms=int(max(0, dur)), ended_at=e.get('t'), started_at=t0)
        return None


class Lock:
    """几个项目的桥接和窗口共用一份队列：拿到 统计/.lock（新建成功）才读写，30 秒以上的旧锁当作没人用。"""

    def __init__(self, folder, wait=3.0):
        self.path, self.wait, self.fd = Path(folder) / '.lock', wait, None

    def __enter__(self):
        end = time.monotonic() + self.wait
        while True:
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 30: self.path.unlink(missing_ok=True); continue
                except OSError: pass
                if time.monotonic() > end: raise TimeoutError('统计队列被占着')
                time.sleep(0.05)

    def __exit__(self, *a):
        os.close(self.fd)
        self.path.unlink(missing_ok=True)


class Telemetry:
    def __init__(self, folder=None, env=None, config=None, version=None, platform=None, opener=None, forced=False):
        self.env = dict(os.environ if env is None else env)
        # forced：无头模式写了 --telemetry on-with-id。那里没有窗口能问，不看窗口的开关，从这个实例建起来算；队列另放一个文件夹（kick_headless）
        self.forced, self.started = forced is True, int(time.time() * 1000)
        self.dir = Path(folder) if folder else user_dir(self.env) / '统计'
        self.cfg = config or load_config(self.env)
        self.version, self.platform = version or app_version(), platform
        self.opener = opener
        self.homes, self.wanted = {}, {}
        self.scan_lock = threading.Lock()
        self.fails, self.next_try = 0, 0.0
        self.wake, self.thread, self.lock = threading.Event(), None, threading.Lock()

    # ── 文件 ──
    def file(self, name): return self.dir / name

    def read_json(self, name, default):
        try: v = json.loads(self.file(name).read_text(encoding='utf-8-sig'))
        except (OSError, ValueError): return default
        return v if isinstance(v, type(default)) else default

    def write_json(self, name, value):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file(name + '.%d.tmp' % os.getpid())
        tmp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, self.file(name))

    def installation_id(self):
        # 窗口和无头的队列锁各自独立，编号另用同一把锁。
        folder = (self.dir.parent if self.forced else self.dir) / '安装'
        folder.mkdir(parents=True, exist_ok=True)
        with Lock(folder):
            file = folder / '编号'
            try:
                value = file.read_text(encoding='utf-8-sig').strip()
                if RULES['install_id'](value):
                    return value
            except (FileNotFoundError, UnicodeError):
                pass
            value = uuid.uuid4().hex
            tmp = folder / ('编号.%d.tmp' % os.getpid())
            tmp.write_text(value, encoding='ascii')
            os.replace(tmp, file)
            return value

    def switch(self):
        """开关.json：{on, asked, notice_version, since}。没选过（asked 不是 true）或关着都不算开。"""
        if self.forced:
            return True, dict(asked=True, on=True, since=self.started, enabled_since=self.started, consent_version='headless')
        s = self.read_json('开关.json', {})
        return s.get('notice_version') == 2 and s.get('asked') is True and s.get('on') is True, s

    def queue(self):
        try: lines = self.file('待发.jsonl').read_text(encoding='utf-8').splitlines()
        except OSError: return []
        out = []
        for raw in lines:
            try: item = json.loads(raw)
            except ValueError: continue
            if isinstance(item, dict) and isinstance(item.get('line'), str): out.append(item)
        return out

    def save_queue(self, items):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.file('待发.jsonl.%d.tmp' % os.getpid())
        tmp.write_text(''.join(json.dumps(i, ensure_ascii=False) + '\n' for i in items), encoding='utf-8')
        os.replace(tmp, self.file('待发.jsonl'))

    def note(self, state, line=None, why=''):
        last = self.read_json('最近一条.json', {})
        if line is not None:
            event = json.loads(line)
            if 'install_id' in event:
                event['install_id'] = '已隐藏'
            last['line'] = line_of(event)
        last.update(state=state, at=int(time.time() * 1000), why=why)
        self.write_json('最近一条.json', last)

    # ── 一轮结束 ──
    def consent(self):
        on, state = self.switch()
        version = state.get('consent_version', 0)
        since = state.get('enabled_since', state.get('since', 0))
        return on, version, since

    def add(self, raw, consent=None):
        """组装一条并在写入队列前复核同意状态。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        with Lock(self.dir):
            current = self.consent()
            if not current[0] or (consent is not None and consent != current):
                return 'off'
            since = current[2]
            if consent is not None and any(type(raw.get(k)) not in (int, float) or not raw[k] * 1000 >= since
                                           for k in ('started_at', 'ended_at')):
                return 'off'
            if raw.get('base') == 'fake':
                return 'fake'
            event = assemble(raw, self.version, self.platform)
            if event is None:
                counts = self.read_json('计数.json', {})
                counts['dropped_privacy'] = int(counts.get('dropped_privacy') or 0) + 1
                self.write_json('计数.json', counts)
                return 'private'
            try:
                event['install_id'] = self.installation_id()
            except (OSError, TimeoutError):
                # 暂时读不到时保留用量，不另造编号。
                pass
            line = line_of(event)
            items = self.queue() + [dict(at=int(time.time() * 1000), line=line, consent_version=current[1])]
            cap = int(self.cfg.get('maxQueue') or 200)
            while len(items) > cap and (index := next((i for i, item in enumerate(items) if not self.leased(item)), None)) is not None:
                items.pop(index)
            self.save_queue(items)
            self.note('pending', line)
            return 'queued'

    def scan(self, home, ticket):
        """只排队在本次同意期间开始和结束的回合。"""
        self.dir.mkdir(parents=True, exist_ok=True)
        with Lock(self.dir):
            consent = self.consent()
            last = self.read_json('最近一条.json', {})
            if consent[0] and last.get('state') == 'pending' and type(last.get('at')) is int and last['at'] < consent[2]:
                # 排在统计关掉以前、又打开的：打开以后不会再发（claim 只认这次打开以后的），隐私页不能一直写「待发送」
                self.note('failed', None, 'cleared')
        if not consent[0]:
            self.homes.clear()
            return []
        previous, turns = self.homes.get(home, (None, None))
        if previous is not ticket:
            turns = Turns()
            turns.skip(home)
            self.homes[home] = ticket, turns
            return []
        records = turns.read(home)
        if not owns_project(home, ticket):
            self.homes.pop(home, None)
            return []
        return [result for raw in records if (result := self.add(raw, consent)) != 'off']

    # ── 发送 ──
    def offline(self):
        url = self.cfg.get('endpoint') or ''
        if not url or not secure(url): return True   # 没有地址、不是 https 也不是本机：不发
        checking = any(self.env.get(k) for k in ('CREATOR_SMOKE', 'CREATOR_HIDDEN', 'CREATOR_CHECK_DIR')) or self.env.get('CREATOR_FAKE_ONLY') == '1'
        return checking and not local(url)

    def post(self, body):
        url = self.cfg['endpoint']
        if not secure(url): raise ValueError('统计地址不是 https，没有发。')
        req = urllib.request.Request(url, data=body, method='POST', headers={'Content-Type': 'application/json'})
        opener = self.opener or urllib.request.build_opener(*([urllib.request.ProxyHandler({})] if local(url) else []))
        opener.addheaders = []   # 不带 User-Agent 这类别的头：只有 Content-Type（加上 urllib 必带的 Host、长度）
        with opener.open(req, timeout=max(0.5, float(self.cfg.get('timeoutMs') or 5000) / 1000)) as r:
            return r.status

    @staticmethod
    def leased(item):
        until = item.get('lease_until')
        return bool(item.get('lease_owner')) and type(until) in (int, float) and until > time.time()

    @staticmethod
    def checked_line(item):
        try:
            event = json.loads(item['line'])
        except ValueError:
            return None
        if not valid(event):
            return None
        line = line_of(event)
        if private(line) or model_of(event['model']) != event['model']:
            return None
        return line

    def claim(self, owner):
        consent = self.consent()
        if not consent[0]:
            return consent, []
        items, batch = [], []
        size, cap = len('{"events":[]}'), min(50, int(self.cfg.get('batchSize') or 20))
        for item in self.queue():
            at = item.get('at')
            if (type(at) is not int or at < consent[2]
                    or item.get('consent_version', consent[1]) != consent[1]):
                continue
            line = self.checked_line(item)
            if line is None:
                continue
            item['line'] = line
            items.append(item)
            cost = len(line.encode('utf-8')) + 1
            if len(batch) < cap and size + cost <= MAX_BODY and not self.leased(item):
                size += cost
                item.update(lease_owner=owner, lease_until=time.time() + 30)
                batch.append(item)
        self.save_queue(items)
        return consent, batch

    def sending(self, owner, consent):
        """Authorize one request and refresh its lease immediately before starting network I/O."""
        with Lock(self.dir):
            if self.consent() != consent:
                return None
            items = self.queue()
            lines = []
            until = time.time() + max(30, float(self.cfg.get('timeoutMs') or 5000) / 1000 + 30)
            for item in items:
                if item.get('lease_owner') == owner and self.leased(item):
                    line = self.checked_line(item)
                    if line is not None:
                        lines.append(line)
                    item['lease_until'] = until
            if not lines:
                return None
            body = ('{"events":[' + ','.join(lines) + ']}').encode('utf-8')
            if len(lines) > 50 or len(body) > MAX_BODY:
                return None
            self.save_queue(items)
            return body

    def finish_batch(self, owner, consent, status, why, last):
        with Lock(self.dir):
            items = self.queue()
            if self.consent() != consent:
                return
            remaining = []
            for item in items:
                if item.get('lease_owner') == owner:
                    if status in ('sent', 'rejected'):
                        continue
                    item.pop('lease_owner')
                    item.pop('lease_until', None)
                remaining.append(item)
            self.save_queue(remaining)
            if status:
                self.note('sent' if status == 'sent' else 'failed', last, why)

    def flush(self, retries=3):
        """认领一批，每次请求前复核同意状态和记录。退避和联网期间释放队列锁。"""
        if self.offline() or time.monotonic() < self.next_try or not self.file('待发.jsonl').is_file():
            return 0
        owner = uuid.uuid4().hex
        with Lock(self.dir):
            consent, batch = self.claim(owner)
        if not batch:
            return 0
        final, why, last = '', '', None
        try:
            for n in range(retries):
                body = self.sending(owner, consent)
                if body is None:
                    return 0
                try:
                    status = self.post(body)
                except urllib.error.HTTPError as error:
                    status, why = error.code, 'server'
                except (urllib.error.URLError, OSError, ValueError):
                    status, why = 0, 'network'
                if 200 <= status < 300:
                    final, last = 'sent', batch[-1]['line']
                    self.fails, self.next_try = 0, 0.0
                    return len(json.loads(body)['events'])
                if 400 <= status < 500 and status not in (408, 429):
                    final, why, last = 'rejected', 'rejected', batch[-1]['line']
                    return 0
                if n < retries - 1:
                    time.sleep(0.5 * 2 ** n)
            final = 'failed'
            self.fails += 1
            self.next_try = time.monotonic() + min(600, 5 * 2 ** min(self.fails, 7))
            return 0
        finally:
            self.finish_batch(owner, consent, final, why or ('network' if final == 'failed' else ''), last)

    # ── 后台 ──
    def kick(self, home, owner):
        """只登记当前持锁的会话。后台线程不能延长项目锁的寿命。"""
        if owner is None or owner.closed:
            return
        with self.lock:
            key = str(home)
            ticket = self.wanted.get(key)
            if ticket is None or ticket() is not owner:
                self.wanted[key] = weakref.ref(owner)
            if self.thread is None:
                self.thread = threading.Thread(target=self.run, name='creator-telemetry', daemon=True)
                self.thread.start()
        self.wake.set()

    def forget(self, home):
        home = str(home)
        with self.lock:
            self.wanted.pop(home, None)
        # 等已开始的扫描退出，不等网络；重开时从新的日志末尾开始。
        with self.scan_lock:
            self.homes.pop(home, None)

    def scan_pending(self):
        with self.lock:
            homes = list(self.wanted.items())
        for home, ticket in homes:
            with self.scan_lock:
                # 旧快照可能跨过关闭和重开，路径相同也不能沿用。
                with self.lock:
                    if self.wanted.get(home) is not ticket:
                        continue
                if not owns_project(home, ticket):
                    with self.lock:
                        if self.wanted.get(home) is ticket:
                            self.wanted.pop(home)
                    self.homes.pop(home, None)
                    continue
                self.scan(home, ticket)

    def run(self):
        last = 0.0
        while True:
            self.wake.wait(timeout=600)
            self.wake.clear()
            if time.monotonic() - last < 2: time.sleep(2 - (time.monotonic() - last))   # 最多两秒扫一次
            last = time.monotonic()
            try:
                self.scan_pending()
                self.flush()
            except Exception as error:   # 统计出什么错都不能影响干活：记到标准错误就算了
                print('匿名用量统计：', type(error).__name__, error, file=sys.stderr)


_one = None
_registry_lock = threading.Lock()


def kick(home, owner):
    """桥接用：整个进程一个后台统计。"""
    global _one
    with _registry_lock:
        if _one is None: _one = Telemetry()
    _one.kick(home, owner)
    return _one


_headless = {}


def kick_headless(home, env, owner):
    """无头模式写了 --telemetry on-with-id 时它的桥接用（env 是那个会话给子进程的环境）：不看窗口的开关，从第一次看到项目以后的回合算起。
    队列和最近一条放在用户目录 统计/无头/，不和窗口那份混：两边各认各的同意，放在一起会互相把对方的当成过期的丢掉。"""
    folder = user_dir(env) / '统计' / '无头'
    with _registry_lock:
        one = _headless.get(str(folder))
        if one is None:
            one = _headless[str(folder)] = Telemetry(folder, env=env, forced=True)
    one.kick(home, owner)
    return one
