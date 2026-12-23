"""The app supplies this callable only to the film library. No command-line key transport."""

import http.client
import json
import socket
import ssl
import time


class Direct(http.client.HTTPSConnection):
    def connect(self):
        # On a dual-stack host the first address may accept TCP then reset TLS.
        # Retry only before the HTTP request, never replay a billed request.
        last = None
        deadline = time.monotonic() + 12
        for family, kind, proto, _, addr in sorted(
            socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM),
            key=lambda row: row[0] != socket.AF_INET,
        ):
            if time.monotonic() >= deadline:
                break
            sock = socket.socket(family, kind, proto)
            try:
                sock.settimeout(max(0.1, deadline - time.monotonic()))
                sock.connect(addr)
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                self.sock.settimeout(self.timeout)
                return
            except OSError as e:
                sock.close()
                last = e
        raise last or OSError('No route to the service')


def request(key, messages, maximum, timeout=180):
    """Exactly one request, to the official host. Never follow redirects or return raw errors."""
    connection = Direct('api.deepseek.com', timeout=timeout, context=ssl.create_default_context())
    data = json.dumps(
        {
            'model': 'deepseek-flash',
            'messages': messages,
            'response_format': {'type': 'json_object'},
            'max_tokens': maximum,
            'thinking': {'type': 'enabled'},
            'reasoning_effort': 'low',
        },
        ensure_ascii=False,
    ).encode('utf-8')
    try:
        connection.request(
            'POST',
            '/chat/completions',
            data,
            headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + key},
        )
        r = connection.getresponse()
        if r.status != 200:
            raise ValueError(f'DeepSeek 官方接口返回 {r.status}，未自动重发。')
        body = json.loads(r.read(4 << 20))
        choice = body['choices'][0]
        return choice['message']['content'], body['usage'], choice.get('finish_reason')
    except (OSError, http.client.HTTPException, KeyError, TypeError, IndexError, json.JSONDecodeError):
        raise ValueError('服务连接中断或回包不完整，已保留本次预算。') from None
    finally:
        connection.close()


def ready():
    """Bind an enabled, approved first-party account before reserving a single batch."""
    from tools import onboard

    try:
        routes = onboard.store()
        for row in onboard.rows_of(routes, 'deepseek-api'):
            if not row.get('enabled') or not row.get('has_key'):
                continue
            try:
                route = routes.resolve(row['harness'], row['selector'])
                if route['preset_id'] != 'deepseek-api' or not routes.at_vendor(
                    route['preset_id'], row['harness'], route['endpoint']
                ):
                    continue
                key = routes.vault.read(route['slot'])
                if key and key.startswith('sk-'):
                    return lambda prompt, maximum: request(
                        key, [{'role': 'user', 'content': prompt}], maximum
                    )
            except (OSError, ValueError, KeyError):
                continue
    except (OSError, ValueError, ImportError):
        pass
    raise ValueError('没有可用的 DeepSeek 官方订阅，请检查启用与按量授权。仍可做本地查询。')
