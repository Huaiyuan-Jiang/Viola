"""假的小薇对外服务（into_others 的测试用）：一行一条 JSON，认 initialize、tools/list、tools/call ping。不起模型、不花钱。
FAKE_VIOLA_LOG 指一个文件时，把收到的每个方法名记一行。"""
import json
import os
import sys

log = os.environ.get('FAKE_VIOLA_LOG')
for line in sys.stdin:
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    if log:
        with open(log, 'a', encoding='utf-8') as f:
            f.write(msg.get('method', '') + '\n')
    if 'id' not in msg:
        continue
    method = msg.get('method')
    if method == 'initialize':
        result = {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'fake-viola', 'version': '0'}}
    elif method == 'tools/list':
        result = {'tools': [{'name': n, 'description': 'free check', 'inputSchema': {'type': 'object'}} for n in ('ping', 'xiaowei_try')]}
    elif method == 'tools/call':
        result = {'content': [{'type': 'text', 'text': 'pong'}], **({'isError': True} if os.environ.get('FAKE_VIOLA_TOOL_ERROR') else {})}
    else:
        print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'error': {'code': -32601, 'message': 'no'}}), flush=True)
        continue
    print(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': result}), flush=True)
