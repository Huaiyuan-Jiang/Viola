"""桥接插件：给不能自己挂外部工具（MCP）的成员用。每次调用现启动真实服务、初始化、调一次、关掉，整次两分钟内返回。"""
import base64
import json
import os
import time
from pathlib import Path

from . import config, rpc, spend

USAGE = ('用法：mcp list [工具名] 列出这个项目打开的外部工具和它们的函数；'
         'mcp call 工具名 函数名 \'{"参数": "值"}\' 调一次（参数是一个 JSON 对象，没有参数就不写）。')
CALL = '调一次：mcp call 工具名 函数名 \'{"参数": "值"}\'（参数是一个 JSON 对象，没有参数就不写）。'
OPEN_S, CALL_MAX_S = 20, 95   # 启动和初始化最多 20 秒，调用最多 95 秒：整次不超过两分钟
MAX_PICTURE = 50 * 1024 * 1024   # 外部工具回的一张图最多存这么大
PICTURES = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp', 'image/gif': 'gif'}


def run(args, ctx):
    spend.hold(ctx.get('spend_key'))
    if len(args) == 2 and args[0] == 'question':   # 软件自己来拿：带着这个记号的问话怎么写（plugin.json 的 order_mark）
        said = spend.written(ctx['work'], args[1])
        return (json.dumps(dict(text=said), ensure_ascii=False), 0) if said else ('没有这一单的问话。用同样的参数再调一次，软件会重新写好。', 1)
    if len(args) == 4 and args[0] == 'allow' and 'seat' not in ctx:   # 软件替中继来问（core/desk/desk.py paid）；成员自己不能叫，免得把用户的一次答应白白用掉
        row = spend.paid(config.load()['servers'].get(args[1]) or {})
        why = spend.check(args[1], args[2], ctx['work'], row, json.loads(args[3]), ctx.get('take')) if row is not None else f'软件里没有接 {args[1]}，这次不调。'
        return why or '', 1 if why else 0
    if not args or args[0] not in ('list', 'call') or (args[0] == 'list' and len(args) > 2) or (args[0] == 'call' and len(args) not in (3, 4)):
        return USAGE, 1
    work = Path(ctx['work'])
    try:
        given = config.load()
        names = config.chosen(given, work)
        listed = 0 if args[0] == 'list' else 1   # 列出来是空的不算出错，调用时没有才算
        if not given['servers']:
            return '软件里还没有外部工具。请用户在「设置 → 外部工具（MCP）」里导入或添加。', listed
        if not names:
            return '这个项目没有打开任何外部工具。要用的话请用户在项目的外部工具开关里打开。', listed
        picked = args[1:2] if args[0] == 'list' else [args[1]]
        missing = [n for n in picked if n not in names]
        if missing:
            return f'这个项目没有打开外部工具 {missing[0]}。打开着的：{"、".join(names)}。', 1
        if args[0] == 'list':
            return '\n'.join([*(listing(name, given, work) for name in picked or names), CALL])
        return call(args[1], args[2], args[3] if len(args) == 4 else '{}', given, work, ctx)
    except config.Problem as why:
        return str(why), 1


def session(name, given, work):
    """(连好的会话, 密钥值)；不能启动时抛 Problem。"""
    spec = given['servers'][name]
    if not config.ready(spec):   # 第一次要下载的还没试过：不起它，免得 AI 这一下碰上下载、20 秒超时
        raise config.Problem(config.NOT_READY.format(name=name))
    if config.risky(spec) and not config.approved(name, work):
        raise config.Problem(f'{name} 会写项目文件夹以外的位置或调用别的 AI，用户还没有给这个项目放行它，软件不启动它。要用的话先 ask owner。')
    env, headers, secrets = config.resolve(spec)
    try:   # a member's key to the desk never goes to the tool
        link = rpc.Session(spec, dict({k: v for k, v in os.environ.items() if k not in ('CREATOR_KIT_TOKEN', 'CREATOR_KIT_PASS', 'CREATOR_SEAT', 'CREATOR_JOB')}, **env), headers, str(work))
        try:
            link.open(OPEN_S)
        except rpc.Gone:
            link.close()
            raise
        return link, secrets, float(spec.get('timeout_s') or config.TIMEOUT_S), int(spec.get('max_chars') or config.MAX_CHARS)
    except rpc.Gone as gone:
        if isinstance(gone, rpc.Unauthorized) and config.oauth_enabled(spec):
            raise config.Problem(config.LOGIN_REQUIRED) from None
        raise config.Problem(config.redact(f'外部工具 {name} 连不上：{told(gone).removeprefix("连不上：")}', secrets)) from None


def told(gone):
    """交给模型的出错话：设置页上那句大白话，再带上程序或网络库的原话（用户目录已抹掉），模型照样知道原因。"""
    text, detail = str(gone), getattr(gone, 'detail', '')
    return text + (f'\n原话：{detail[-800:]}' if detail and detail not in text else '')


def tool_line(t):
    """一个函数列成一行。外部工具是别人写的程序，说明可能是空白、一个数，参数表可能不是对象：都不能让整张表崩。"""
    said = str(t.get('description') or '').strip().splitlines()
    schema = t.get('inputSchema')
    props = schema.get('properties') if isinstance(schema, dict) else None
    return f'- {t["name"]}：{said[0][:80] if said else "（没有说明）"}' + (f'  参数：{json.dumps([str(k) for k in props], ensure_ascii=False)}' if isinstance(props, dict) and props else '')


def listing(name, given, work):
    words = config.deny_words(given)
    try:
        link, secrets, _, limit = session(name, given, work)
    except config.Problem as why:
        return f'{name}：{why}'
    try:
        tools = [t for t in link.tools(OPEN_S) if not config.denied(t['name'], words)]
        lines = [tool_line(t) for t in tools]
        return config.clip(config.redact(f'{name}（{len(tools)} 个函数）：\n' + '\n'.join(lines), secrets), limit)
    except rpc.Gone as gone:
        if isinstance(gone, rpc.Unauthorized) and config.oauth_enabled(given['servers'][name]):
            return config.LOGIN_REQUIRED
        return config.redact(f'{name}：列函数时出错：{told(gone)}', secrets)
    finally:
        link.close()


def call(name, function, raw, given, work, ctx):
    if config.denied(function, config.deny_words(given)):
        return f'函数 {function} 会另开 AI、定时运行或给别处发消息，软件不给用。', 1
    try:
        arguments = json.loads(raw)
    except (ValueError, RecursionError):
        return '参数要写成一个 JSON 对象，例如 \'{"keyword": "猫"}\'，整个用单引号包起来。', 1
    if not isinstance(arguments, dict):
        return '参数要写成一个 JSON 对象（花括号包起来的键和值），不是列表或单个值。', 1
    started = time.monotonic()
    link, secrets, timeout, limit = session(name, given, work)
    try:
        row = spend.paid(given['servers'][name])
        if row is not None and (why := spend.check(name, function, work, row, arguments, ctx.get('take'))):   # 会扣钱的：用户这次答应了才调
            return why, 1
        result = link.call(function, arguments, min(timeout, CALL_MAX_S) if timeout <= config.TIMEOUT_S else timeout)
        if row is not None:
            spend.heard(name, function, work, arguments)
    except rpc.Gone as gone:
        if isinstance(gone, rpc.Unauthorized):   # 对方没让进门：没做，也没扣
            spend.heard(name, function, work, arguments)
        ctx['emit']('call', server=name, tool=function, ok=False)
        if isinstance(gone, rpc.Unauthorized) and config.oauth_enabled(given['servers'][name]):
            return config.LOGIN_REQUIRED, 1
        return config.redact(f'调用 {name} 的 {function} 失败：{told(gone)}', secrets), 1
    finally:
        link.close()
    text, failed = shown(result, name, work, ctx), bool(result.get('isError'))
    ctx['emit']('call', server=name, tool=function, ok=not failed, seconds=round(time.monotonic() - started, 1))
    return config.clip(config.redact(text or '（调用成功，没有返回文字）', secrets), limit), 1 if failed else 0


def shown(result, name, work, ctx):
    """结果里的文字照给；图片存进这件活的中间文件夹，回相对路径，让模型用读图工具看。"""
    parts, folder = [], Path(work) / ctx.get('scratch', 'frames') / 'mcp'
    content = result.get('content')
    for n, part in enumerate(content if isinstance(content, list) else []):   # 别人写的程序：content 不是列表就当没有
        if not isinstance(part, dict):
            continue
        if part.get('type') == 'text':
            parts.append(str(part.get('text') or ''))
        elif part.get('type') == 'image' and isinstance(part.get('mimeType'), str) and part['mimeType'] in PICTURES:
            path = folder / f'{name}_{int(time.time() * 1000)}_{n}.{PICTURES[part["mimeType"]]}'
            try:
                if len(str(part.get('data') or '')) > MAX_PICTURE * 4 // 3 + 4:
                    raise ValueError
                picture = base64.b64decode(str(part.get('data') or ''), validate=True)
            except ValueError:
                parts.append('（返回了一张图，但内容坏了或大得不像一张图，没能存下）')
                continue
            try:
                folder.mkdir(parents=True, exist_ok=True)
                if Path(os.path.realpath(folder)) != Path(os.path.realpath(work)) / folder.relative_to(work):   # 路上有一层是指到别处的链接或目录联接：不跟着写到项目外
                    raise OSError
                path.write_bytes(picture)
            except (OSError, ValueError):   # 中间文件夹路上有一层是文件、只读、被占着、指到别处：说一句，文字结果照给
                parts.append('（返回了一张图，但项目里的中间文件夹写不进去，没能存下）')
                continue
            parts.append(f'（返回了一张图，存在 {path.relative_to(work).as_posix()}，用读图工具打开看）')
        elif part.get('type') == 'resource' and isinstance(part.get('resource'), dict):
            parts.append(str(part['resource'].get('text') or part['resource'].get('uri') or ''))
        else:
            parts.append(f'（返回了一段 {part.get("type")} 内容，这里显示不了）')
    if isinstance(result.get('structuredContent'), dict) and not parts:
        parts.append(json.dumps(result['structuredContent'], ensure_ascii=False))
    return '\n'.join(p for p in parts if p)
