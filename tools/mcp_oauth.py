"""MCP OAuth discovery, loopback login and credential renewal for the desktop and launcher."""
import argparse
import base64
import hashlib
import http.client
import json
import math
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse as urls
import urllib.request
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plugins.mcp import config, rpc  # noqa: E402
from tools import mcp_launch  # noqa: E402

PUBLIC_FIELDS = ('resource', 'issuer', 'authorization_endpoint', 'token_endpoint', 'registration_endpoint')
REF_FIELDS = ('token_ref', 'refresh_ref', 'client_secret_ref')
SUFFIXES = ('oauth_access', 'oauth_refresh', 'oauth_client_secret')
AUTH_METHODS = ('none', 'client_secret_post', 'client_secret_basic')
NETWORK_S = 5


def checked_url(url):
    """Production OAuth uses HTTPS. Offline checks may reach only loopback mocks."""
    try:
        if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 or c == '\\' for c in url):
            raise ValueError
        parts = urls.urlsplit(url)
        scheme, host, _ = rpc.origin(url)
        local = host in ('127.0.0.1', 'localhost')
        offline = os.environ.get('CREATOR_FAKE_ONLY') == '1'
        if parts.query or parts.fragment or '?' in url or '#' in url or (offline and not local):
            raise ValueError
        if scheme == 'https' or (local and offline):
            return parts
    except ValueError:
        pass
    raise config.Problem('OAuth 网址必须使用 HTTPS，且不能带账号、查询参数或片段。')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request(url, *, data=None, headers=None, challenge=False):
    parts = checked_url(url)
    handlers = [NoRedirect()]
    if parts.hostname in ('127.0.0.1', 'localhost'):
        handlers.append(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, data=data, headers=headers or {})
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=NETWORK_S) as response:
            if challenge:
                return ''
            found = json.loads(response.read(1024 * 1024 + 1))
            if not isinstance(found, dict):
                raise ValueError
            return found
    except urllib.error.HTTPError as error:
        with error:
            if challenge and error.code == 401:
                return ', '.join(error.headers.get_all('WWW-Authenticate', []))
        raise config.Problem(f'OAuth 服务返回 HTTP {error.code}。') from None
    except (OSError, ValueError, RecursionError, http.client.HTTPException) as error:   # HTTPException: an answer that is not HTTP; RecursionError: JSON nested thousands deep
        raise config.Problem(f'读不到 OAuth 服务的回应（{type(error).__name__}）。') from None


def metadata(candidates, validate, message):
    for url in dict.fromkeys(candidates):
        try:
            found = request(url)
            if validate(found):
                return found
        except config.Problem:
            continue
    raise config.Problem(message)


def discover(mcp_url, www_authenticate=None):
    target = checked_url(mcp_url)
    if www_authenticate is None:
        try:
            www_authenticate = request(mcp_url, data=json.dumps(dict(
                jsonrpc='2.0', id=1, method='initialize',
                params=dict(protocolVersion=rpc.VERSION, clientInfo=rpc.CLIENT, capabilities={}),
            )).encode(), headers={'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}, challenge=True)
        except config.Problem:
            www_authenticate = ''
    resource_hint = re.search(r'\bresource_metadata\s*=\s*"([^"]+)"', www_authenticate, re.I)
    scope_hint = re.search(r'\bscope\s*=\s*"([^"]+)"', www_authenticate, re.I)
    root = target._replace(path='').geturl()
    candidates = []
    if resource_hint:
        hint = resource_hint[1]
        try:
            checked_url(hint)
            if rpc.origin(hint) == rpc.origin(mcp_url):
                candidates.append(hint)
        except config.Problem:
            pass
    well_known = root + '/.well-known/oauth-protected-resource'

    def protected(found):
        resource = found.get('resource')
        checked_url(resource)
        if rpc.origin(resource) != rpc.origin(mcp_url) or urls.urlsplit(resource).path.rstrip('/') not in ('', target.path.rstrip('/')):
            return False
        issuers = found.get('authorization_servers')
        return isinstance(issuers, list) and bool(issuers)

    protected_data = metadata([*candidates, well_known + target.path, well_known], protected,
                              '找不到此工具的 OAuth 资源元数据。')
    issuer = protected_data['authorization_servers'][0]
    parts = checked_url(issuer)
    auth_root = parts._replace(path='').geturl()
    issuer_path = parts.path.rstrip('/')
    auth_path = '/.well-known/oauth-authorization-server'
    oidc_path = '/.well-known/openid-configuration'

    def authorized(found):
        if found.get('issuer') != issuer:
            return False
        for key in ('authorization_endpoint', 'token_endpoint'):
            checked_url(found.get(key))
        if 'registration_endpoint' in found:
            checked_url(found['registration_endpoint'])
        return True

    server = metadata([auth_root + auth_path + issuer_path, auth_root + oidc_path + issuer_path,
                       auth_root + issuer_path + oidc_path, auth_root + auth_path, auth_root + oidc_path],
                      authorized, '找不到与发行方匹配的 OAuth 授权服务元数据。')
    result = {key: server[key] for key in PUBLIC_FIELDS if key in server}
    # The MCP request's URL is the canonical resource indicator, including its path.
    result.update(resource=mcp_url, issuer=issuer)
    scopes = (scope_hint[1].split() if scope_hint else protected_data.get('scopes_supported')
              or server.get('scopes_supported') or [])
    result['scopes_supported'] = [s for s in scopes if isinstance(s, str)] if isinstance(scopes, list) else []
    methods = server.get('token_endpoint_auth_methods_supported', ['client_secret_basic'])
    result['token_endpoint_auth_methods_supported'] = [m for m in AUTH_METHODS if isinstance(methods, list) and m in methods]
    pkce = server.get('code_challenge_methods_supported')
    if pkce is not None and (not isinstance(pkce, list) or 'S256' not in pkce):
        raise config.Problem('此授权服务不支持 PKCE S256。')
    return result


def register(public, redirect_uri):
    if not public.get('registration_endpoint'):
        raise config.Problem('此授权服务没有提供动态客户端注册地址。')
    methods = public['token_endpoint_auth_methods_supported']
    if not methods:
        raise config.Problem('此授权服务不支持可用的客户端认证方式。')
    method = methods[0]
    found = request(public['registration_endpoint'], data=json.dumps(dict(
        client_name='Viola', redirect_uris=[redirect_uri], grant_types=['authorization_code', 'refresh_token'],
        response_types=['code'], token_endpoint_auth_method=method,
    ), ensure_ascii=False).encode(), headers={'Content-Type': 'application/json', 'Accept': 'application/json'})
    client_id, client_secret = found.get('client_id'), found.get('client_secret')
    method = found.get('token_endpoint_auth_method', method)
    if (not isinstance(client_id, str) or not client_id or method not in methods
            or method != 'none' and (not isinstance(client_secret, str) or not client_secret)):
        raise config.Problem('OAuth 客户端注册未返回所需的凭据。')
    return dict(client_id=client_id, token_endpoint_auth_method=method), client_secret if method != 'none' else None


def exchange(oauth, client_secret, **params):
    headers = {'Content-Type': 'application/x-www-form-urlencoded', 'Accept': 'application/json'}
    method, ident = oauth.get('token_endpoint_auth_method', 'none'), oauth['client_id']
    params['resource'] = oauth['resource']
    if method == 'client_secret_basic':
        login = ':'.join(urls.quote_plus(v) for v in (ident, client_secret))
        headers['Authorization'] = 'Basic ' + base64.b64encode(login.encode()).decode()
    else:
        params['client_id'] = ident
        if method == 'client_secret_post':
            params['client_secret'] = client_secret
    found = request(oauth['token_endpoint'], data=urls.urlencode(params).encode(), headers=headers)
    for key in ('access_token', 'refresh_token'):
        if key == 'access_token' or key in found:
            value = found.get(key)
            if not isinstance(value, str) or not value or any(not 33 <= ord(c) <= 126 for c in value):
                raise config.Problem('OAuth 服务没有返回有效令牌。')
    if not re.fullmatch(r'[A-Za-z0-9._~+/-]+=*', found['access_token']):
        raise config.Problem('OAuth 服务返回的访问令牌格式无效。')
    if str(found.get('token_type', 'Bearer')).lower() != 'bearer':
        raise config.Problem('OAuth 服务没有返回 Bearer 令牌。')
    expires = found.get('expires_in')
    if expires is not None:
        try:
            expires = float(expires)
            if not math.isfinite(expires) or expires < 0:
                raise ValueError
        except (TypeError, ValueError):
            raise config.Problem('OAuth 服务返回的令牌有效期无效。') from None
    return found, time.time() + expires if expires is not None else None


def authorization_code(public, timeout, notify):
    state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip('=')
    done = threading.Event()
    guard = threading.Lock()
    received = []

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass  # The URL contains an authorization code.

        def do_GET(self):
            target = urls.urlsplit(self.path)
            values = urls.parse_qs(target.query, keep_blank_values=True)
            states, codes = values.get('state', []), values.get('code', [])
            with guard:
                valid = (target.path == '/callback' and self.headers.get('Host') == f'127.0.0.1:{server.server_port}'
                         and len(states) == 1 and secrets.compare_digest(states[0].encode(), state.encode()) and not received)
                ok = valid and 'error' not in values and len(codes) == 1 and bool(codes[0])
                denied = valid and 'error' in values
                if ok or denied:
                    received.append(codes[0] if ok else None)
                message = ('授权已收到。可以关闭此页面，回到软件查看连接结果。' if ok else
                           '你没有完成授权。可以关闭此页面，回到软件重新登录。' if denied else
                           '此登录回调无效。请返回原来的授权页面重试。')
                body = f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>MCP 登录</title><p>{message}</p></html>'.encode()
                try:
                    self.send_response(200 if ok else 400)
                    self.send_header('Content-Type', 'text/html; charset=utf-8')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Referrer-Policy', 'no-referrer')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                finally:
                    if ok or denied:
                        done.set()

    with ThreadingHTTPServer(('127.0.0.1', 0), Callback) as server:
        redirect_uri = f'http://127.0.0.1:{server.server_port}/callback'
        client, secret = register(public, redirect_uri)
        scope = ' '.join(public['scopes_supported'])
        oauth = {key: public[key] for key in PUBLIC_FIELDS if key in public}
        oauth.update(client, enabled=True, scope=scope)
        params = dict(response_type='code', client_id=client['client_id'], redirect_uri=redirect_uri,
                      code_challenge=challenge, code_challenge_method='S256', state=state, resource=public['resource'])
        if scope:
            params['scope'] = scope
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        try:
            notify(dict(event='authorize', url=public['authorization_endpoint'] + '?' + urls.urlencode(params)))
            if not done.wait(timeout):
                raise config.Problem('等待浏览器授权超时，请重新登录。')
            if not received[0]:
                raise config.Problem('浏览器授权未完成，请重新登录。')
        finally:
            server.shutdown()
            thread.join()
    return oauth, secret, exchange(oauth, secret, grant_type='authorization_code', code=received[0],
                                   redirect_uri=redirect_uri, code_verifier=verifier)


GROUND = {}   # 见 grounded：{文件: 用户自己的内容，没有这份是 None}
UNSURE = '现在有活在干，外部工具的设置里哪些是你改的，软件这会儿分不清，所以这次没有改。等活都干完再来一次。'


@contextmanager
def grounded(change=True, later=False):
    """用户在窗口里看、改外部工具的工夫里，要是有窗口开的活在干：读的都照用户自己的那一份（GROUND，import_mcp.raw_of），不照盘上的，盘上的成员写得了。
    change：要改，先把盘上被成员动过的放回去。于是存下的只比用户原来的多他点的那一处，成员写的带不进来。分不清哪些是用户的，就不改，照实说；
    later：等一会儿（测完、登录完）才改，分不清的先说，别让用户白等。没有这种活在干时什么都不做。"""
    from core.gate import facts
    from shell import put_back
    own = {} if facts.SEALS else facts.users_own()   # SEALS：自己就是干活的那个进程
    if own is None and (change or later):
        raise config.Problem(UNSURE)
    if own and change:
        put_back.back_to(own)
    outer = bool(GROUND)
    GROUND.clear()
    GROUND.update({facts._plain_path(config.user_dir() / name): data for name, data in (own or {}).items()})
    try:
        yield
    finally:
        if not outer:
            GROUND.clear()


@contextmanager
def locked(directory):
    """改外部工具的设置都从这里过：一次一个，改的都是用户自己的那一份（grounded）。"""
    from core.events import claim, let_go
    deadline = time.monotonic() + 25
    while not (hold := claim(directory / '.oauth.lock')):
        if time.monotonic() >= deadline:
            raise config.Problem('外部工具正在更新登录状态，请稍后再试。')
        time.sleep(0.05)
    try:
        with grounded():
            yield
    finally:
        let_go(hold)


def stored_secret(ref):
    try:
        return config.read_chunked_secret(ref) if ref else None
    except (config.Problem, KeyError, ValueError):
        return None


def expiry(oauth):
    value = oauth.get('expires_at')
    return value if type(value) in (int, float) else math.inf


def logged_in(spec):
    if not config.oauth_enabled(spec):
        return False
    oauth = spec['oauth']
    return bool(stored_secret(oauth.get('token_ref'))
                and (expiry(oauth) > time.time() or stored_secret(oauth.get('refresh_ref'))))


def clear_credentials(oauth, used=()):
    """删掉这份登录的几条密钥。used 是还有工具用着的（import_mcp.used_refs），不删。"""
    if not isinstance(oauth, dict):
        return
    for key in REF_FIELDS:
        if oauth.get(key) and oauth[key].lower() not in used:
            mcp_launch.delete_chunked_secret(oauth[key])


def entries(given, name, fresh=False):
    """这个工具的登录存在哪几条里（条目名的前半段）。别的工具用着的、还记着没收拾的避开：Windows 认条目名不分大小写，demo 和 Demo 是两个工具，
    不能写进同一条。fresh：自己现在用着的也避开。"""
    from shell import import_mcp
    taken = import_mcp.used_refs(dict(servers={k: v for k, v in given['servers'].items() if k != name or fresh})) | {ref.lower() for ref in import_mcp.noted_keys()}
    base = target = f'{config.PREFIX}{name}'
    n = 2
    while any(f'{target}/{suffix}'.lower() in taken for suffix in SUFFIXES):
        target, n = f'{base}~{n}', n + 1
    return target


def update_tokens(oauth, target, response, client_secret=None, directory=None):
    from shell import import_mcp
    tokens, expires = response
    # Store a rotated refresh token first so it survives even if saving the access token fails.
    for key, value, suffix in (
        ('refresh_ref', tokens.get('refresh_token'), 'oauth_refresh'),
        ('client_secret_ref', client_secret, 'oauth_client_secret'),
        ('token_ref', tokens['access_token'], 'oauth_access'),
    ):
        if value:
            ref = oauth.get(key) or f'{target}/{suffix}'
            if not oauth.get(key):
                import_mcp.note_keys([ref], directory)
            mcp_launch.write_chunked_secret(ref, value)
            oauth[key] = ref
    oauth['expires_at'] = expires
    if isinstance(tokens.get('scope'), str):
        oauth['scope'] = tokens['scope']


def _current_token(name, expected_url, rejected=None):
    from shell import import_mcp
    directory = config.user_dir()
    with locked(directory):
        given = import_mcp.load(directory, strict=True)
        spec = given['servers'].get(name) or {}
        oauth = spec.get('oauth') or {}
        if (not config.oauth_enabled(spec) or spec.get('url') != expected_url
                or oauth.get('resource') != expected_url or config.has_authorization(spec.get('headers'))):
            raise config.Problem(config.LOGIN_REQUIRED)
        token = stored_secret(oauth.get('token_ref'))
        if token and (token != rejected if rejected is not None else expiry(oauth) >= time.time() + 90):
            return spec, token
        refresh = stored_secret(oauth.get('refresh_ref'))
        if not refresh:
            if token and rejected is None and expiry(oauth) > time.time():
                return spec, token
            raise config.Problem(config.LOGIN_REQUIRED)
        secret = stored_secret(oauth.get('client_secret_ref'))
        if oauth.get('token_endpoint_auth_method', 'none') != 'none' and not secret:
            raise config.Problem(config.LOGIN_REQUIRED)
        try:
            response = exchange(oauth, secret, grant_type='refresh_token', refresh_token=refresh)
        except config.Problem as error:
            raise config.Problem(f'续期失败。{error} {config.LOGIN_REQUIRED}') from None
        update_tokens(oauth, entries(given, name), response, directory=directory)
        import_mcp.atomic(directory / config.TOOLS, given)
        return spec, response[0]['access_token']


def ensure_valid_token(name, url):
    return _current_token(name, url)


def force_refresh(name, url, rejected):
    return _current_token(name, url, rejected)[1]


@grounded(change=False, later=True)
def login(directory, name, url=None, timeout=180, notify=None):
    from shell import import_mcp
    if not config.NAME.fullmatch(name):
        raise config.Problem('外部工具名称无效。')
    original = import_mcp.load(directory)['servers'].get(name)
    if original and original.get('type') not in ('http', 'sse'):
        raise config.Problem('只有网址类型的外部工具可以用 OAuth 登录。')
    url = url or (original or {}).get('url')
    if original and original.get('url') != url:
        raise config.Problem('请先在设置中更新工具网址，再登录。')
    public = discover(url)
    oauth, secret, response = authorization_code(public, timeout, notify or emit)
    with locked(directory):
        given = import_mcp.load(directory, strict=True)
        current = given['servers'].get(name)
        keys = ('type', 'url', 'oauth')
        if ((current is None) != (original is None)
                or any((current or {}).get(key) != (original or {}).get(key) for key in keys)):
            raise config.Problem('登录期间工具设置已有变动，请重新登录。')
        spec = current or dict(type='http', timeout_s=config.TIMEOUT_S, **{'from': '手动添加'})
        old = import_mcp.key_refs(spec)
        try:
            update_tokens(oauth, entries(given, name, import_mcp.facts.at_work()), response, secret, directory)   # 有活在干：原来那份登录一个字不动，设置被放回去还登着
            spec.update(url=url, oauth=oauth)
            spec.pop('probe', None)
            default = given.setdefault('default_on', list(given['servers']))
            if current is None or not config.oauth_enabled(original or {}):
                if name not in default:
                    default.append(name)
                given['strict'] = True
            given['servers'][name] = spec
            import_mcp.let_go_keys(given, old, directory)   # 这次没再用上的几条
            import_mcp.store(given, directory)
        finally:
            import_mcp.drop_keys(directory)
    return dict(ok=True, name=name, logged_in=True)


def logout(directory, name):
    from shell import import_mcp
    with locked(directory):
        given = import_mcp.load(directory, strict=True)
        spec = given['servers'].get(name)
        if spec is None:
            raise config.Problem('找不到这个外部工具。')
        others = {k: v for k, v in given['servers'].items() if k != name}
        clear_credentials(spec.get('oauth') or {}, import_mcp.used_refs(dict(servers=others)))
        if config.oauth_enabled(spec):
            spec['oauth'] = dict(enabled=True)
        spec.pop('probe', None)
        import_mcp.store(given, directory)
    return dict(ok=True, name=name, logged_in=False)


def emit(message):
    print(json.dumps(message, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('discover').add_argument('url')
    for name in ('login', 'logout'):
        command = commands.add_parser(name)
        command.add_argument('--user-dir', type=Path, required=True)
        command.add_argument('--name', required=True)
        if name == 'login':
            command.add_argument('--url')
            command.add_argument('--timeout', type=float, default=180)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    try:
        if args.action == 'discover':
            result = discover(args.url)
        elif args.action == 'login':
            if not math.isfinite(args.timeout) or args.timeout <= 0:
                raise config.Problem('登录超时必须大于 0 秒。')
            result = login(args.user_dir, args.name, args.url, args.timeout)
        else:
            result = logout(args.user_dir, args.name)
    except (config.Problem, OSError, ValueError) as error:
        emit(dict(ok=False, error=str(error) if isinstance(error, config.Problem) else '无法更新 OAuth 登录状态。'))
        return 1
    emit(result)
    return 0


if __name__ == '__main__':
    from tools import mcp_oauth   # 设置页的「登录」是单独跑这一份的：用 import_mcp 认得的那一份，GROUND 只有一处
    sys.exit(mcp_oauth.main())
