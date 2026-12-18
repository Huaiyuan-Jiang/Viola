"""统一字段、脱敏和时间。"""
import datetime as dt
import json
import math
import os
import re
from pathlib import Path
import urllib.request

UTC = dt.timezone.utc
BEIJING = dt.timezone(dt.timedelta(hours=8))

def number(value):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None

def whole(values):
    """几个数（number 读过的，写成字符串的数字也算）相加：有一个读不出就是 None；加出来是整数就写成整数。"""
    if not values or any(v is None for v in values):
        return None
    total = sum(values)
    return int(total) if float(total).is_integer() else total

def small(path, limit):
    """path 本身，前提是它不超过 limit 字节；超过就在读任何内容之前报 ValueError（不说内容，也不说路径）。"""
    path = Path(path)
    if path.stat().st_size > limit:
        raise ValueError(f'文件超过 {limit // 1_000_000}MB，不像这里要读的文件，没有读。')
    return path

def timestamp(value):
    n = number(value)
    if n is not None:
        return n / 1000 if n > 1e12 else n if n > 0 else None
    if not isinstance(value, str):
        return None
    value = re.sub(r'UTC\+8\b', '+08:00', value.strip()).replace('Z', '+00:00')
    try:
        d = dt.datetime.fromisoformat(value)
        return d.timestamp() if d.tzinfo else None
    except ValueError:
        return None

def times(value):
    ts = timestamp(value)
    if ts is None:
        return None
    try:
        d = dt.datetime.fromtimestamp(ts, UTC)
        return {'unix': ts, 'local': d.astimezone().isoformat(), 'beijing': d.astimezone(BEIJING).isoformat()}
    except (ValueError, OSError, OverflowError):
        return None

# 只认这几个名字：DeepSeek 的 Key（~/.dsh/.env 里也只取它），和找 Claude、Codex、Kimi、软件用户文件夹要用的几个目录变量。
# 别的变量不读进来，也就不会被拿去查任何额度。
KEY_NAME = 'DEEPSEEK_API_KEY'
FOLDER_NAMES = ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'CREATOR_USER_DIR', 'DSH_HOME')

def secrets(env_file=None):
    values = {}
    path = Path(env_file) if env_file else Path(os.environ.get('DSH_HOME', Path.home()/'.dsh'))/'.env'
    try:
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            match = re.match(r'^\s*(?:export\s+)?' + KEY_NAME + r'\s*=\s*(.*)$', line)
            if match:
                values[KEY_NAME] = match[1].strip().strip('"\'')
    except OSError:
        pass
    for name in (KEY_NAME,) + FOLDER_NAMES:
        if os.environ.get(name):
            values[name] = os.environ[name]
    return values

SENSITIVE_NAME = re.compile(r'KEY|TOKEN|SECRET|COOKIE|PASSWORD|PASSWD|AUTH|CREDENTIAL', re.I)

def secret_values(env):
    """输出里要抹掉的密钥原值：DeepSeek 的 Key，加上环境变量里名字像密钥的那些值。后者只拿来从输出里抹掉（比如会话记录里报错原文带着它），
    不拿去查任何额度、不发往任何地方。"""
    found = [env[KEY_NAME]] if env.get(KEY_NAME) else []
    return found + [v for k, v in os.environ.items() if SENSITIVE_NAME.search(k) and v and v not in found]

def redact(text, values=()):
    text = str(text)
    for value in sorted(set(v for v in values if isinstance(v, str) and len(v) >= 6), key=len, reverse=True):
        text = text.replace(value, '[REDACTED]')
    text = re.sub(r'(?i)Bearer\s+[^\s\"\',}]+', 'Bearer [REDACTED]', text)
    text = re.sub(r'(?i)((?:api[_-]?key|access[_-]?token|refresh[_-]?token|secret|authorization|cookie)[\"\']?\s*[:=]\s*)[^\n,}]+', r'\1[REDACTED]', text)
    text = re.sub(r'\b(?:sk-|ark-|ak_)[A-Za-z0-9_-]{24,}', '[REDACTED]', text)
    text = re.sub(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '[EMAIL]', text)
    text = re.sub(r'(?i)[A-Z]:[/\\][^\s\"\']+', '[PATH]', text)
    text = text.replace(str(Path.home()), '[HOME]')
    return text

def clean(value, values=()):
    if isinstance(value, dict):
        return {k: '[REDACTED]' if re.search(r'(?i)^(api_?key|access_token|refresh_token|secret|authorization|cookie)$', k) else clean(v, values) for k,v in value.items()}
    if isinstance(value, list):
        return [clean(v, values) for v in value]
    return redact(value, values) if isinstance(value, str) else value

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def request(url, headers=None, data=None, method=None):
    # 不重试、不跟随重定向，凭据只发送给适配器写明的服务。
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.build_opener(NoRedirect).open(req, timeout=8) as response:
        return json.loads(response.read(2_000_000))

def window(name, used_percent=None, reset=None, remaining=None, limit=None, unit='percent', minutes=None):
    """一格额度。minutes：这一格多久一轮（分钟），只收正的整数，别的（没给、字符串、真假值）一律是 None，不猜。"""
    used = number(used_percent)
    if used is not None and not 0 <= used <= 100:
        raise ValueError('额度百分比超出范围。')
    return {'id': name, 'unit': unit, 'used_percent': used,
            'remaining_percent': 100-used if used is not None else None,
            'remaining': number(remaining), 'limit': number(limit), 'reset_at': times(reset),
            'minutes': minutes if type(minutes) is int and minutes > 0 else None}

def account(provider, models=(), plan=None):
    """appears_after：读不到是因为还没有记录、等它干过活就会有时写 'work'（额度页照这个说什么时候会有），别的情形都是 None。"""
    return {'provider': provider, 'models': sorted(set(models)), 'plan': plan,
            'status': 'unknown', 'reason': '没有已确认的只读额度接口。',
            'source': None, 'observed_at': None, 'windows': [], 'appears_after': None}

def classify(raw):
    s = str(raw).lower()
    patterns = [
        ('content_filter', r'content.?filter|content.?policy|safety.?filter|内容过滤|内容审核'),
        ('insufficient_balance', r'insufficient.?balance|balance.*(?:insufficient|exhausted)|余额不足|欠费'),
        ('quota_exhausted', r'insufficient_quota|quota.*(?:exceed|exhaust|limit)|(?:monthly|weekly|daily|5.hour).*limit|额度.*(?:用尽|耗尽|不足)'),
        ('rate_limited', r'rate.?limit|frequency limit|too many requests|频率限制|限流'),
        ('ordinary_error', r'authentication|unauthorized|invalid.?api.?key|permission|timeout|timed out|connection|invalid.parameter|server.error|未登录'),
    ]
    for kind, pattern in patterns:
        if re.search(pattern, s):
            return kind
    return 'uncertain'

def stop(raw=None):
    if raw is None:
        return {'category': 'none', 'raw': None, 'reset_at': None, 'quota_or_rate_stop': False}
    text = str(raw)
    match = re.search(r'\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(?:\.\d+)?\s*(?:UTC\+8|Z|[+-]\d\d:\d\d)', text)
    kind = classify(text)
    return {'category': kind, 'raw': text, 'reset_at': times(match[0].replace(' UTC', 'UTC')) if match else None,
            'quota_or_rate_stop': True if kind in ('quota_exhausted','rate_limited') else None if kind == 'uncertain' else False}
