"""最小的 ACP 程序：不调任何模型，只说明一个会说 ACP（Agent Client Protocol，协议版本 1）的程序最少要回答什么。

小薇用一张接入单就能把它当成员（见 docs/接入新的AI.md）：
  {"version": 1, "id": "echo", "title": "回声", "program": "python", "args": ["-B", "<这个文件的完整路径>"]}

它做的事：把用户的话原样说回去；话里有「写文件 名字 内容」时，请软件替它把内容写进项目里的这个文件（fs/write_text_file）。
一行一个 JSON，走标准输入输出。只用 Python 标准库。tests/test_acp_example.py 用软件自己的通用 ACP 接入把它从头到尾跑一遍。
"""
import json
import sys
import uuid
from pathlib import Path


def send(**msg):
    sys.stdout.write(json.dumps(dict(jsonrpc='2.0', **msg), ensure_ascii=False) + '\n')
    sys.stdout.flush()


def ask(mid, method, params):
    """向软件提一个请求（这里只用到写文件），等它的回答。"""
    send(id=mid, method=method, params=params)
    for line in sys.stdin:
        msg = json.loads(line)
        if msg.get('id') == mid and 'method' not in msg:
            return msg
    sys.exit(0)


def main():
    folders = {}   # 对话编号 -> 项目文件夹（session/new 给的 cwd）
    for line in sys.stdin:
        msg = json.loads(line)
        method, params, mid = msg.get('method'), msg.get('params') or {}, msg.get('id')
        if method == 'initialize':   # 第一问：协议版本和各自会什么
            send(id=mid, result=dict(protocolVersion=1, agentCapabilities=dict(loadSession=False), authMethods=[], agentInfo=dict(name='echo', version='1')))
        elif method == 'session/new':   # 第二问：开一段对话
            sid = 'echo_' + uuid.uuid4().hex[:8]
            folders[sid] = params['cwd']
            send(id=mid, result=dict(sessionId=sid))
        elif method == 'session/prompt':   # 第三问：用户的话来了；边做边用 session/update 报，做完回一个停下的原因
            sid = params['sessionId']
            words = ''.join(block.get('text', '') for block in params.get('prompt') or [] if block.get('type') == 'text')
            parts = words.split(maxsplit=2)
            if len(parts) == 3 and parts[0] == '写文件':
                path = str(Path(folders[sid]) / parts[1])
                send(method='session/update', params=dict(sessionId=sid, update=dict(sessionUpdate='tool_call', toolCallId='w1', title=f'写 {parts[1]}', kind='edit',
                                                                                     status='in_progress', locations=[dict(path=path)])))
                answer = ask(9001, 'fs/write_text_file', dict(sessionId=sid, path=path, content=parts[2]))
                send(method='session/update', params=dict(sessionId=sid, update=dict(sessionUpdate='tool_call_update', toolCallId='w1',
                                                                                     status='failed' if 'error' in answer else 'completed')))
            send(method='session/update', params=dict(sessionId=sid, update=dict(sessionUpdate='agent_message_chunk', content=dict(type='text', text=f'你说的是：{words}'))))
            send(id=mid, result=dict(stopReason='end_turn'))
        elif mid is not None:   # 不会的请求照 JSON-RPC 说「没有这个方法」
            send(id=mid, error=dict(code=-32601, message='method not found'))


if __name__ == '__main__':
    main()
