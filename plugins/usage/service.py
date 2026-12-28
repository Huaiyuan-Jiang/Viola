import time
from pathlib import Path
from . import dsh, extra, subscriptions, groups
from .common import account, number, clean, secret_values, secrets, stop, times, timestamp, whole

ADAPTERS = {provider: module for module in (extra, subscriptions) for provider in module.PROVIDERS}

def snapshot(options):
    options = dict(options)
    if options.get('offline'):
        options['live'] = False
    env = secrets(options.get('env_file'), options.pop('_key', None), options.get('_may'))
    selected = options.get('provider')
    wanted = groups.resolve(selected, ADAPTERS) if selected else []   # claude-code、opencode 这类名字先对到额度家
    accounts = []
    for provider, adapter in sorted(ADAPTERS.items()):
        if selected and provider not in wanted:
            continue
        mine = adapter.configured(provider, env, options)
        if not selected and not mine:   # 只列这位用户自己装了、登了、配了凭据的家
            continue
        a = account(provider)
        if not mine:
            a['reason'] = '这台电脑上没找到这一家的登录或凭据。'
        elif hasattr(adapter, 'query_account'):
            a.update(adapter.query_account(env, dict(options, _provider=provider)))
        else:
            a['source'] = 'readonly_api' if options.get('live') else 'not_queried'
            if not options.get('live'):
                a['reason'] = '未联网查询。传 --live 才读取只读用量接口。'
            else:
                try:
                    windows = adapter.query(env, options)
                    a.update(windows=windows, observed_at=times(time.time()))
                    a['status'] = 'known' if windows else 'unknown'
                    a['reason'] = '已取得套餐额度。' if windows else '接口没有返回可识别额度，可能登录失效、未订阅或格式改变。'
                except Exception as exc:
                    # HTTP 异常不带请求头，其他异常也不回传配置或响应原文。
                    a['reason'] = str(exc) if isinstance(exc, (ValueError,FileNotFoundError)) else f'只读查询失败（{type(exc).__name__}）。请检查登录、只读权限或网络。'
                    a['source'] = None
        accounts.append(a)
    if selected and not accounts:
        accounts.append(account(selected))
    return clean({'schema_version': 1, 'kind': 'status', 'generated_at': times(time.time()), 'accounts': accounts}, secret_values(env))

def session(provider, path, env_file=None, may=None):
    p = Path(path)
    if p.is_dir():
        files = sorted(p.rglob('session.v4.jsonl*'))
        if not files:
            raise ValueError('会话目录没有可识别的记录。')
    else:
        files = [p]
    if len(files) != 1:
        raise ValueError('请传单个 dsh 会话目录，不能把多个会话相加。')
    adapter = dsh
    summaries = []
    for f in files:
        rows = dsh.read_rows(f)
        usage, turns, error, ended, keys, retry = adapter.parse_session(rows)
        tokens = {k: whole([number(u.get(key)) for u in usage]) for k,key in keys.items()}   # "12" and 12 count the same
        if 'total' not in tokens:
            parts = [tokens.get(k) for k in ('input','output','cache_read','cache_write')]
            tokens['total'] = sum(parts) if all(v is not None for v in parts) else None
        stamp = [timestamp(r.get('time') or r.get('created_at') or r.get('createdAt')) for r in rows]
        stamp = [v for v in stamp if v is not None]
        terminal = stop(error) if ended else {'category':'uncertain', 'raw':None, 'reset_at':None, 'quota_or_rate_stop':None}
        summaries.append({'tokens': tokens, 'turns': turns, 'model_calls': len(usage), 'ended': ended,
                          'stop': terminal, 'last_retry': stop(retry) if retry else None,
                          'started_at': times(min(stamp)) if stamp else None, 'ended_at': times(max(stamp)) if stamp else None})
    total = {k: sum(s['tokens'].get(k) or 0 for s in summaries) if all(s['tokens'].get(k) is not None for s in summaries) else None for k in ('input','output','cache_read','cache_write','total')}
    result = {'schema_version':1, 'kind':'session', 'provider':provider, 'agents':len(files), 'tokens':total,
              'turns':sum(s['turns'] for s in summaries), 'model_calls':sum(s['model_calls'] for s in summaries),
              'cost':None, 'quota_percent':None, 'reason':'记录没有可靠单价或套餐换算规则，不从 token 推算花费或套餐百分比。',
              'complete':all(s['ended'] for s in summaries), 'details':summaries}
    return clean(result, secret_values(secrets(env_file, may=may)))

def advice(data, provider, model, now=None, min_remaining=1):
    """provider 可以写额度家的本名，也可以写底座、档位的名字（见 groups.py）。输出的 provider 照调用方写的，quota_group 写对到的额度家。"""
    now = now or time.time()
    known = [a.get('provider') for a in data.get('accounts', []) if isinstance(a, dict)]
    group = groups.resolve(provider, known)[0]
    out = _advice_one(data, group, model, now, min_remaining)
    out.update(provider=provider, quota_group=group)
    cost = groups.cost_tier(group, model)
    if cost:
        out['cost'] = cost
        if cost['tier'] == 'free' and out['decision'] == 'unknown':
            out['reason'] += ' 模型名标着 [免费]，不消耗付费额度；但没有额度读数能证明服务端不限流，所以不自动放行。'
    return out

def _advice_one(data, provider, model, now, min_remaining):
    a = next((a for a in data.get('accounts', []) if isinstance(a, dict) and groups.resolve(a.get('provider')) == [provider]), None)
    out = {'schema_version':1, 'kind':'advice', 'provider':provider, 'model':model, 'suitable':None, 'decision':'unknown', 'reason':'没有该通道的额度快照。', 'earliest_at':None, 'checked_at':times(now)}
    if not a:
        return out
    stamp = a.get('observed_at')
    observed = stamp.get('unix') if isinstance(stamp, dict) else None
    if type(observed) not in (int, float) or not observed or not 0 <= now-observed <= 300:
        return dict(out, reason='额度快照缺失、超过五分钟或来自未来，不能放行。请重新查询。')
    windows = a.get('windows')
    if not isinstance(windows, list) or not windows:
        return out
    for w in windows:
        if not isinstance(w, dict):
            return out
        reset = w.get('reset_at')
        if reset is not None and (not isinstance(reset, dict) or type(reset.get('unix')) not in (int, float)):
            return out
        left = w.get('remaining_percent')
        if left is not None and (type(left) not in (int,float) or not 0 <= left <= 100):
            return out
    blocked = [w for w in windows if w.get('remaining_percent') is not None and w['remaining_percent'] < min_remaining or w.get('remaining_percent') == 0]
    if blocked:
        resets = [(w.get('reset_at') or {}).get('unix') for w in blocked]
        earliest = times(max(resets)) if all(t and t>now for t in resets) else None
        reason = f'至少一个共享套餐窗口已耗尽或低于派活保留线 {min_remaining}%。'
        return dict(out, suitable=False, decision='blocked', reason=reason+' 这是派活策略，不是服务端的耗尽判定。到重置时间仍须重新查询。', earliest_at=earliest)
    if a.get('status') == 'known' and all(w.get('remaining_percent') is not None and (not w.get('reset_at') or w['reset_at']['unix'] > now) for w in a['windows']):
        return dict(out, suitable=True, decision='allow', reason='新鲜快照显示已知套餐窗口均有剩余；不能保证任务时长或并发限流。', earliest_at=times(now))
    return dict(out, reason=a.get('reason','套餐状态不完整。'))
