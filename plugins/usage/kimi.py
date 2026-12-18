import json
import time
from pathlib import Path
from .common import request, window, number, times

PROVIDERS = ('kimi-code',)

def credentials(options):
    return Path(options.get('kimi_credentials') or Path.home()/'.kimi-code/credentials/kimi-code.json')

def configured(provider, env, options):
    """登过 Kimi Code（有登录文件），或者指了一份用量快照。"""
    return credentials(options).is_file() or bool(options.get('kimi_cache')) and Path(options['kimi_cache']).is_file()

def query(env, options):
    d = json.loads(credentials(options).read_text(encoding='utf-8-sig'))
    if (number(d.get('expires_at')) or 0) < time.time()+60:
        raise ValueError('Kimi 访问令牌已过期或即将过期，这不等于退出登录。本工具不续期、不写凭据。')
    r = request('https://api.kimi.com/coding/v1/usages', {'Authorization': 'Bearer '+d['access_token']})
    return parse(r)

def query_account(env, options):
    """只读 GET 或本地快照。任何情况下都不触碰 refresh_token。"""
    problem = '已选择离线读取。'
    if not options.get('offline'):
        try:
            windows = query(env, options)
            if not windows:
                raise ValueError('用量接口没有返回可识别窗口。')
            return {'windows':windows, 'status':'known', 'source':'readonly_api',
                    'observed_at':times(time.time()), 'timestamp_basis':'response_received',
                    'reason':'已只读查询 Kimi 用量，没有刷新或修改登录凭据。'}
        except Exception as exc:
            # 不把响应、令牌或文件路径塞进错误信息。
            problem = str(exc) if isinstance(exc, ValueError) else 'Kimi 只读查询失败（'+type(exc).__name__+'）。'
    cache_path = options.get('kimi_cache')
    if not cache_path:
        # 自定义登录位置不能悄悄搭配另一个账号的默认快照。
        if options.get('kimi_credentials'):
            return unavailable(problem+' 自定义凭据需同时用 --kimi-cache 指定配套快照。')
        cache_path = Path(options.get('dsh_home') or env.get('DSH_HOME', Path.home()/'.dsh'))/'kimi_usage_cache.json'
    try:
        p = Path(cache_path)
        with p.open(encoding='utf-8-sig') as stream:
            import os
            before = os.fstat(stream.fileno())
            data = json.load(stream)
            after = os.fstat(stream.fileno())
        if (before.st_mtime_ns,before.st_size) != (after.st_mtime_ns,after.st_size):
            raise ValueError('快照正在写入，请稍后重查。')
        windows = parse_cache(data)
        if not windows:
            raise ValueError('快照没有可识别的 Kimi 额度窗口。')
        observed = times(after.st_mtime)
        age = time.time()-after.st_mtime
        fresh = 0 <= age <= 300
        return {'windows':windows, 'status':'known' if fresh else 'stale', 'source':'cache',
                'observed_at':observed, 'timestamp_basis':'cache_file_mtime',
                'reason':problem+' 已只读加载既有 Kimi 快照；时间取文件修改时间，不是本次查到的时间。'+(' 快照超过五分钟或时间在未来，不能据此放行。' if not fresh else '')}
    except Exception as exc:
        problem += ' '+(str(exc) if isinstance(exc,ValueError) else '既有快照读取失败（'+type(exc).__name__+'）。')
        return unavailable(problem)

def unavailable(reason):
    return {'windows':[], 'status':'unknown', 'source':None, 'observed_at':None,
            'timestamp_basis':None, 'reason':reason+' 下一步：等待官方客户端自行续期，或提供同账号近期成功查询的快照；本工具不会启动会话、执行登录或刷新令牌。'}

def parse_cache(data):
    if not isinstance(data,dict):
        raise ValueError('Kimi 快照应为 JSON 对象。')
    out = []
    for name, key in (('5小时','limit_5h'), ('周','limit_7d'), ('月','limit_month_total')):
        value = data.get(name)
        if value is None:
            continue
        if not isinstance(value,dict) or number(value.get('已用%')) is None:
            raise ValueError('Kimi 快照的用量字段损坏。')
        out.append(window(key, number(value['已用%']), value.get('重置ts')))
    return out

def parse(r):
    out = []
    for key in ('limit_5h', 'limit_7d', 'limit_month_total'):
        w = (r.get('usages') or {}).get(key)
        if w and w.get('used_ratio') is not None:
            ratio = number(w['used_ratio'])
            if ratio is None or not 0 <= ratio <= 1:
                raise ValueError('Kimi 用量比例不合法。')
            out.append(window(key, ratio*100, w.get('reset_time')))
    return out

def parse_session(rows):
    usage = [r['usage'] for r in rows if r.get('type') == 'usage.record' and isinstance(r.get('usage'), dict)]
    end = [r for r in rows if r.get('type') == 'turn.ended']
    errors = [r for r in rows if r.get('type') in ('error', 'turn.failed')]
    last = end[-1] if end else None
    starts = [i for i,r in enumerate(rows) if r.get('type') == 'turn.started']
    terminals = [i for i,r in enumerate(rows) if r.get('type') == 'turn.ended']
    if starts and (not terminals or starts[-1] > terminals[-1]):
        last = None
    raw = last if last and last.get('reason') not in ('completed','done','stop') else errors[-1] if errors and not last else None
    retry = [r for r in rows if 'retry' in r.get('type','').lower()]
    return usage, len(end), raw, bool(last), {'input': 'inputOther', 'output': 'output', 'cache_read': 'inputCacheRead', 'cache_write': 'inputCacheCreation'}, retry[-1] if retry else None
