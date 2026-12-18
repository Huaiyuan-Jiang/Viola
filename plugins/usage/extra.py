"""DeepSeek 官方的账户余额。只用固定的只读余额接口。"""
import time
from .common import account, number, request, times, window

# Claude、Codex 的读数在 subscriptions.py，Kimi 在 kimi.py；只配了推理线路、没有只读额度接口的家不列（列出来也只有一句「读不到」）
PROVIDERS = ('deepseek-official',)


def configured(provider, env, options):
    """这位用户有没有配这一家：只看有没有 DeepSeek 的 Key，不联网。"""
    return bool(env.get('DEEPSEEK_API_KEY'))

def balance(name, value, currency):
    amount = number(value)
    if amount is None:
        raise ValueError('余额接口缺少有效数值，不能当成零。')
    return window(name, remaining=amount, unit=currency)

def query_account(env, options):
    provider = options['_provider']
    a = account(provider)
    if not options.get('live'):
        return dict(a, reason='未联网查询。传 --live 才读取只读额度接口。')
    try:
        windows = query(provider, env, options)
        return dict(a, windows=windows, status='known' if windows else 'unknown', source='readonly_api',
                    observed_at=times(time.time()), reason='已取得只读余额。' if windows else '接口没有返回可识别额度。')
    except Exception as exc:
        code = getattr(exc, 'code', None)
        reason = str(exc) if isinstance(exc, ValueError) else f'只读额度查询失败（HTTP {code}）。' if code else f'只读额度查询失败（{type(exc).__name__}）。'
        return dict(a, reason=reason)

def query(provider, env, options):
    key = env.get('DEEPSEEK_API_KEY')
    if not key:
        raise ValueError('没有 DEEPSEEK_API_KEY；只从环境变量或 DeepSeek Harness 的 .env（--env-file 可换位置）里取。')
    r = request('https://api.deepseek.com/user/balance', {'Authorization':'Bearer '+key})
    if not isinstance(r.get('is_available'), bool):
        raise ValueError('DeepSeek 余额响应缺少账号可用状态。')
    return [balance('balance', w.get('total_balance'), w.get('currency') or 'unknown') for w in r.get('balance_infos', [])]
