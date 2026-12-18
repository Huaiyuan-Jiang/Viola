"""内置浏览器：成员经这里操作软件窗口里的那个浏览器（用户在里面登录过的网站，这里直接接着用）。

动作只有固定几种（打开、看、点、填、传文件、按键、翻页、等字、截图、后退），没有跑脚本、读 Cookie、读存储的动作。
请求经本机命名管道交给窗口，带窗口给的钥匙签名；管道名和钥匙在 ctx['browser'] 里，成员自己的进程拿不到。
点到「公开发布」的按钮由窗口那边认、那边拦：用户没在卡上点「发出去」、也没在这次对话里明确说要发，就停在发布前。
成员带 --user-said 引用用户的原话时，这里拿 ctx['heard']() 核对，对得上才让窗口点。
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

USAGE = ('用法：browser open 网址 | look | click 编号 [--user-said "用户原话"] | type 编号 文字 | upload 编号 文件 | '
         'key Enter|Tab|Esc|Up|Down | scroll up|down | wait 文字 [秒] | shot | back | status')
WAIT_S = 100   # 窗口那边每个动作自己最多等 60 秒，这里多给一点；一次调用要在两分钟内返回

# 用户明确要发的词组。单字「发」不算：「发现标题有错字」「发给我看看」都不是要发布
SAY_SEND = ('发布', '发出去', '发上去', '直接发', '可以发', '发吧', '投稿')
# 「发布」当名词、定语用的说法先去掉再认：「发布页」「发布前」「发布的标题」不是要发
NOUN = re.compile(r'发布(?:页面|页|界面|按钮|时间|设置|会|前|后|的|区|栏|框|流程|规则|记录)')
# 用户回答「要发布吗」这类问题时，很短的肯定回答
YES = re.compile(r'^(好|好的|好啊|可以|行|发|发吧|嗯|嗯嗯|是|是的|对|没问题|ok|OK|Ok|确定|发布|发出去)[。！!.~～\s]*$')
# 否定、带条件、要人先看的话，和「以后再发」这类不是现在的话：有一个就不算同意（大半照 plugins/publish/grant.py 的 DENY）
DENY = ('不能', '不要', '不许', '禁止', '不可', '不得', '不准', '先问', '除外', '暂不', '别', '不发', '严禁', '暂停', '审核', '草稿', '手动',
        '勿', '停止', '停在', '停下', '未经', '等我', '先让', '先给我', '不行', '取消', '撤', '算了', '仅限', '只限', '除了', '除非', '但是', '前提', '必须', '须先', '得先', '条件', '才能',
        '如果', '要是', '若是', '只要', '假如', '倘若', '万一', '的话', '看过', '先看', '看一眼', '看一下', '检查', '以后', '之后', '明天', '等会', '待会', '回头', '改天', '先不', '准备',
        '吗', '？', '?')

MSG = {
    'hold': '这一步是公开发布，用户还没说要发。已停在发布前，浏览器里出了确认卡。用 ask owner 问用户，或等用户回复',
    'said': '未点发布：你引用的原话在这次对话里找不到，或带有「先别、等我、如果」这类保留意思。请核对原话，或先问用户确认',
    'gone': '浏览器要在软件窗口开着时才能用。先照常把其余工作做完，汇报时说明这一点',
    'user': '用户正在用浏览器，等用户点「还给 AI」后再继续',
    'busy': '{who}正在用浏览器，等对方用完再试',
    'stale': '页面变了，编号对不上了。先 look 一次再点',
    'outside': '只能上传当前工作目录里的文件，先把文件放进项目目录再试',
    'password': '密码要用户自己填。请用户打开浏览器登录',
    'login': '这个网站需要登录。浏览器窗口已经弹到用户面前了，请通知用户在里面登录 {host}，登好后再继续',
    'blocked': '这类地址打不开，只能打开 http 或 https 开头的普通网页地址。',
    'checkonly': '自查时只能打开本机地址。',
    'failed': '这个网页打不开（网络不通，或者地址不对）。检查地址再试一次。',
    'empty': '浏览器里还没打开网页，先 open 一个网址。',
    'covered': '这一项被别的东西挡住了（比如弹窗、浮层），先 look 看看页面上现在有什么。',
    'not-input': '这一项不是能填字的地方。先 look，找输入框或文本框的编号。',
    'not-file': '这一项里没有选文件的地方。先 look，找类型是「选文件」的那一项。',
    'nofile': '找不到要上传的文件。',
    'key': '只能按 Enter、Tab、Esc、Up、Down、Left、Right、PageUp、PageDown。',
    'auth': '浏览器用不了（软件窗口可能重开过）。先照常把其余工作做完，汇报时说明这一点',
    'error': '浏览器这一步没做成（页面在变，或者网页出了错）。先 look 看看再试。',
    'pending': '已停在发布前，浏览器里的确认卡还在等用户决定。卡挂着时不能改页面，只能 look、shot、wait、scroll。用 ask owner 问用户，或等用户回复',
    'private': '浏览器不给开这台电脑或局域网里的地址（127.0.0.1、192.168.x.x、localhost 这一类），也不能在这种页面上操作。',
    'creator': '.creator 里是软件自己的记录，不能传到网上。'
}
KIND = {'button': '按钮', 'link': '链接', 'input': '输入框', 'password': '密码框', 'select': '下拉框', 'checkbox': '勾选框', 'radio': '单选',
        'file': '选文件', 'tab': '标签页', 'option': '选项', 'menuitem': '菜单项', 'combobox': '下拉框', 'switch': '开关', 'clickable': '可点'}


def sends(text):
    """这句话里有没有「要发出去」的意思（去掉「发布页」这类名词用法以后，还有要发的词组）。"""
    return any(p in NOUN.sub('', str(text or '')) for p in SAY_SEND)


def heard_ok(quote, heard):
    """用户在这次对话里是不是明确说了要发：回对得上的那几句一共几句（0 是不算）。窗口那边同一句只放行这么多次。
    算的两种：用户自己说的一句，成员带的原话一字不差在里面、原话本身就是要发的意思（四个字以上，或者就是整句）；
    用户回答一个问要不要发布的问题，整句就是很短的肯定。两种都要这句里没有否定、条件、要先看的话；
    这句之后用户又说过否定或改口的话（「算了先别发」），前面的都不算。"""
    q = (quote or '').strip()
    said_all = [(str(s or ''), str(a or '')) for s, a in heard or []]
    hits = 0
    for i, (said, asked) in enumerate(said_all):
        whole = q == said.strip()
        own = q in said and sends(q) and (len(q) >= 4 or whole)
        answer = whole and YES.match(said.strip()) and sends(asked)
        if not q or not (own or answer) or any(w in said for w in DENY):
            continue
        if any(any(w in later for w in DENY) for later, _ in said_all[i + 1:]):
            continue
        hits += 1
    return hits


def ask(line, req, timeout=WAIT_S):
    """经管道交给窗口，回窗口的答复（dict）；连不上、没回音回 None。"""
    try:
        pipe, key = line.split('|', 1)
    except ValueError:
        return None
    body = json.dumps(dict(req, t=int(time.time() * 1000), nonce=secrets.token_hex(12)), ensure_ascii=False)
    mac = hmac.new(key.encode('utf-8'), body.encode('utf-8'), hashlib.sha256).hexdigest()
    got = {}

    def talk():
        try:
            with open(pipe, 'r+b', buffering=0) as f:
                f.write((json.dumps({'body': body, 'mac': mac}) + '\n').encode('utf-8'))
                buf = b''
                while not buf.endswith(b'\n'):
                    part = f.read(65536)
                    if not part:
                        break
                    buf += part
            got['reply'] = json.loads(buf.decode('utf-8'))
        except (OSError, ValueError):
            pass
    t = threading.Thread(target=talk, daemon=True)
    t.start()
    t.join(timeout)
    return got.get('reply')


def inside(work, name):
    """工作目录里的文件（按真实路径，链接指到外面的不算）：回 (绝对路径, None)，不行回 (None, 'outside' 或 'nofile')。"""
    root = Path(work).resolve()
    target = (root / name).resolve()
    if root not in target.parents:
        return None, 'outside'
    if target.relative_to(root).parts[0].lower() == '.creator':   # 软件自己的记录
        return None, 'creator'
    return (str(target), None) if target.is_file() else (None, 'nofile')


def look_text(r):
    lines = [f'标题：{r.get("title") or "（没有标题）"}', f'网址：{r.get("url") or ""}', '', '能点能填的（编号只在下一次 look 之前有效）：']
    for i, it in enumerate(r.get('items') or [], 1):
        row = f'[{i}] {KIND.get(it.get("kind"), "可点")}「{it.get("name") or ""}」'
        if it.get('value'):
            row += f' 现在是：{it["value"]}'
        if 'checked' in it:
            row += ' 已选' if it['checked'] else ' 没选'
        if it.get('disabled'):
            row += ' 点不了'
        lines.append(row)
    if not r.get('items'):
        lines.append('（没有）')
    lines += ['', '页面上的字：', r.get('text') or '（没有字）']
    if r.get('login'):
        lines += ['', MSG['login'].format(host=r.get('host') or '这个网站')]
    return '\n'.join(lines)


def run(args, ctx):
    if not args:
        return USAGE, 1
    op, rest = args[0].lower(), list(args[1:])
    line = ctx.get('browser') or ''
    if not line:
        return MSG['gone'], 1
    emit = ctx.get('emit') or (lambda *a, **k: None)
    req = dict(op=op, args=rest, seat=str(ctx.get('seat') or ''), title=str(ctx.get('title') or '成员'))
    said = None
    if op == 'click' and '--user-said' in rest:
        i = rest.index('--user-said')
        said = rest[i + 1] if i + 1 < len(rest) else ''
        rest = rest[:i] + rest[i + 2:]
        heard = ctx.get('heard')
        hits = heard_ok(said, heard() if callable(heard) else [])
        if not hits:
            return MSG['said'], 1
        req.update(args=rest, allow=True, said=dict(key=hashlib.sha256(said.strip().encode('utf-8')).hexdigest()[:32], n=hits))
    need = {'open': 1, 'click': 1, 'type': 1, 'upload': 2, 'key': 1, 'wait': 1}
    if op not in ('open', 'look', 'click', 'type', 'upload', 'key', 'scroll', 'wait', 'shot', 'back', 'status') or len(rest) < need.get(op, 0):
        return USAGE, 1
    if op == 'type':
        req['args'] = [rest[0], ' '.join(rest[1:])]
    if op == 'upload':
        full, why = inside(ctx['work'], rest[1])
        if not full:
            return MSG[why], 1
        req['args'] = [rest[0], full]
    r = ask(line, req)
    if r is None:
        return MSG['gone'], 1
    if not r.get('ok'):
        code = r.get('code') or 'error'
        if code == 'hold':
            emit('hold', button=r.get('button', ''))
            acct = f'（页面上的账号：{r["account"]}）' if r.get('account') else ''
            return MSG['hold'] + acct, 2
        if code in ('user', 'busy'):
            return MSG[code].format(who=r.get('who') or '别的成员'), 2
        return MSG.get(code, MSG['error']), 1
    if op == 'open':
        emit('open', site=r.get('host', ''))
        return f'打开了 {r.get("url", "")}。用 look 看页面上有什么。'
    if op == 'look':
        return look_text(r)
    if op == 'click':
        if r.get('published'):
            emit('published', button=r.get('button', ''))
            return f'点了「{r.get("button", "")}」（发布）。用 look 或 shot 看结果；页面要二次确认的话，紧接着点确认按钮。'
        return '点好了。页面可能变了，先 look 再做下一步。'
    if op == 'type':
        emit('typed', chars=len(req['args'][1]))
        return f'填好了（{len(req["args"][1])} 个字）。'
    if op == 'upload':
        emit('upload', name=Path(rest[1]).name)
        return f'放进去了：{Path(rest[1]).name}。网页要传一会儿，用 wait 等「上传完成」这类字，或者过一会儿 look。'
    if op == 'key':
        if r.get('published'):
            emit('published', button=r.get('button', ''))
        return '按好了。'
    if op == 'scroll':
        return '翻好了。'
    if op == 'wait':
        return '等到了。' if r.get('found') else '等满了也没看到这几个字，先 look 看看页面上现在是什么。'
    if op == 'shot':
        folder = Path(ctx['work']) / ctx.get('scratch', '.creator/scratch') / 'browser'
        folder.mkdir(parents=True, exist_ok=True)
        name = f'网页截图_{time.strftime("%H%M%S")}_{secrets.token_hex(2)}.png'
        (folder / name).write_bytes(base64.b64decode(r.get('png') or ''))
        return f'截好了：{(folder / name).relative_to(Path(ctx["work"])).as_posix()}（用你看图的工具打开）'
    if op == 'back':
        return f'后退了，现在在 {r.get("url", "")}。'
    card = r.get('card') or {}
    words = {'sent': '用户在卡上点了「发出去」，已经替用户点了发布', 'held': '用户在卡上点了「先不发」', 'gone': '用户点了「发出去」，但页面变了没点成，请用户自己点'}
    return f'浏览器开着，现在在 {r.get("url") or "空白页"}。' + (f'最近一张发布卡：{words.get(card.get("state"), "")}。' if card.get('state') else '')
